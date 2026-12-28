"""Shared Playwright plumbing and the per-site adapter interface.

Many enterprise career portals sit behind a WAF / bot check that rejects plain HTTP clients, or
render their listings only after JavaScript runs. A real headless browser gets past both: it earns
the WAF clearance and executes the SPA. Each site then yields its jobs by one of two strategies,
both expressed as an *adapter*:

  * intercept — the SPA fetches a JSON API; we capture those responses and map them.
  * dom       — the listing is rendered as HTML; we read the job cards from the live DOM.

An adapter implements `harvest(page, ctx, req)` and returns a list of raw dicts plus a mapper.
The engine handles the browser lifecycle, caching, filtering, sorting and pagination.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    async_playwright,
)

from app.config import Settings
from app.models import Job, JobDetail, JobSearchRequest

log = logging.getLogger(__name__)

_STEALTH_JS = "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"


class SiteError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass
class HarvestResult:
    rows: list[dict]
    notes: str = ""
    # Some sites report a server-side total distinct from the number of rows we harvested.
    reported_total: int | None = None


class SiteAdapter:
    """Base class for a single career portal. Subclasses set `name`/`label` and implement harvest."""

    name: str = ""
    label: str = ""
    # When True, the engine considers this adapter unverified/likely-blocked and still tries it.
    experimental: bool = False

    async def harvest(self, page: Page, ctx: BrowserContext, req: JobSearchRequest) -> HarvestResult:
        raise NotImplementedError

    def map_job(self, raw: dict) -> Job:
        raise NotImplementedError

    async def detail(self, page: Page, ctx: BrowserContext, raw: dict) -> JobDetail:
        """Default: build a JobDetail from the already-harvested row. Override to fetch more."""
        job = self.map_job(raw)
        return JobDetail(
            job_id=job.job_id, title=job.title, location=job.location, category=job.category,
            remote=job.remote, posted_date=job.posted_date, apply_url=job.apply_url,
            job_url=job.job_url, site=self.name, description=raw.get("_description"), raw=raw,
        )


# ---- JSON-interception helper ------------------------------------------------------------------

JobwordScorer = Callable[[str], int]
_JOBWORDS = ("job", "requisition", "posting", "position", "vacanc", "opening", "hits",
             "totalcount", "results")


def json_score(text: str) -> int:
    low = text.lower()
    return sum(low.count(w) for w in _JOBWORDS)


_TITLE_KEYS = ("title", "jobtitle", "name", "postingtitle", "job_title")
_LOC_KEYS = ("location", "joblocation", "city", "primarylocation", "locations", "fulllocation",
             "location_name", "cityname")
_ID_KEYS = ("id", "jobid", "job_id", "reqid", "requisitionid", "slug", "jobseqno", "positionid")
_URL_KEYS = ("url", "joburl", "applyurl", "apply_url", "detailurl", "jobdetailurl", "canonicalurl",
             "jobpostingurl")
_CAT_KEYS = ("category", "jobcategory", "function", "jobfunction", "department", "businessarea")
_DATE_KEYS = ("posteddate", "postingdate", "date", "createddate", "publisheddate", "postedon")


def _first(d: dict, keys: tuple[str, ...]) -> Any:
    low = {k.lower(): v for k, v in d.items() if isinstance(k, str)}
    for k in keys:
        if k in low and low[k] not in (None, "", []):
            return low[k]
    return None


def _as_text(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, dict):
        for k in ("name", "label", "value", "text", "city"):
            if k in v and isinstance(v[k], str):
                return v[k]
    if isinstance(v, list):
        parts = [_as_text(x) for x in v]
        parts = [p for p in parts if p]
        return ", ".join(parts) if parts else None
    return None


def looks_like_job(d: dict) -> bool:
    return isinstance(d, dict) and _first(d, _TITLE_KEYS) is not None


def find_job_array(obj: Any, _depth: int = 0) -> list[dict]:
    """Walk a decoded JSON blob and return the largest list of job-ish dicts found."""
    best: list[dict] = []
    if _depth > 8:
        return best
    if isinstance(obj, list):
        if obj and sum(1 for x in obj[:10] if looks_like_job(x)) >= max(1, min(len(obj), 5) // 2):
            jobs = [x for x in obj if isinstance(x, dict)]
            if len(jobs) > len(best):
                best = jobs
        for x in obj:
            cand = find_job_array(x, _depth + 1)
            if len(cand) > len(best):
                best = cand
    elif isinstance(obj, dict):
        for v in obj.values():
            cand = find_job_array(v, _depth + 1)
            if len(cand) > len(best):
                best = cand
    return best


def extract_common(d: dict) -> dict:
    """Pull id/title/location/url/category/date from a raw job dict using common key names."""
    return {
        "_id": _as_text(_first(d, _ID_KEYS)),
        "_title": _as_text(_first(d, _TITLE_KEYS)),
        "_location": _as_text(_first(d, _LOC_KEYS)),
        "_url": _as_text(_first(d, _URL_KEYS)),
        "_category": _as_text(_first(d, _CAT_KEYS)),
        "_date": _as_text(_first(d, _DATE_KEYS)),
    }


async def goto_and_settle(page: Page, url: str, settle_ms: int, nav_timeout_s: float) -> bool:
    """Navigate and wait for the SPA to settle. Returns False if navigation timed out (we still
    wait and let the adapter harvest whatever rendered / whatever XHR already arrived)."""
    navigated = True
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=int(nav_timeout_s * 1000))
    except Exception as exc:  # noqa: BLE001
        log.warning("Navigation to %s did not fully settle: %s", url, str(exc)[:120])
        navigated = False
    if settle_ms:
        try:
            await page.wait_for_timeout(settle_ms)
        except Exception:  # noqa: BLE001, S110
            pass
    return navigated


async def collect_cards(page: Page, href_regex: str, base_url: str = "") -> list[dict]:
    """Generic DOM harvest: for each anchor whose href matches `href_regex`, return the link text
    (title), the href, and the surrounding card's text (for a location heuristic / description)."""
    js = """
    (re) => {
      const rx = new RegExp(re, 'i');
      const seen = new Set();
      const out = [];
      for (const a of document.querySelectorAll('a[href]')) {
        const href = a.getAttribute('href');
        if (!href || !rx.test(href)) continue;
        if (seen.has(href)) continue;
        seen.add(href);
        let card = a;
        for (let i = 0; i < 4 && card.parentElement; i++) card = card.parentElement;
        const title = (a.textContent || '').trim().replace(/\\s+/g, ' ');
        const cardText = (card.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 400);
        out.push({ _url: href, _title: title, _cardtext: cardText });
      }
      return out;
    }
    """
    rows = await page.evaluate(js, href_regex)
    import re as _re
    loc_rx = _re.compile(r"([A-Z][A-Za-z.\-]+(?:,\s*[A-Z][A-Za-z.\-]+){1,3})")
    for r in rows:
        href = r.get("_url") or ""
        if href.startswith("/") and base_url:
            r["_url"] = base_url.rstrip("/") + href
        # location heuristic: a "City, Region[, Country]" fragment in the card text minus the title
        tail = (r.get("_cardtext") or "")
        title = r.get("_title") or ""
        if title and tail.startswith(title):
            tail = tail[len(title):]
        m = loc_rx.search(tail)
        loc = m.group(1) if m else None
        if loc:
            # Strip trailing UI words that get concatenated onto the last token (e.g.
            # "Manila, PhilippinesDisplay", "Bengaluru, IndiaSave").
            loc = _re.sub(r"(Display|Save|Saved|Apply|Posted|View|Details|Learn).*$", "", loc).strip()
            loc = loc.rstrip(",").strip() or None
        r["_location"] = loc
        r["_description"] = r.pop("_cardtext", None)
    # keep only rows with a non-trivial title
    return [r for r in rows if (r.get("_title") or "").strip()]


class InterceptCollector:
    """Attach to a page to collect JSON response bodies whose URL matches and that look job-ish."""

    def __init__(self, url_contains: tuple[str, ...], min_score: int = 5):
        self._url_contains = tuple(u.lower() for u in url_contains)
        self._min_score = min_score
        self.captured: list[tuple[int, str, str]] = []  # (score, url, text)

    def attach(self, page: Page) -> None:
        page.on("response", lambda r: asyncio.create_task(self._on(r)))

    async def _on(self, resp) -> None:
        try:
            if resp.request.resource_type not in ("xhr", "fetch"):
                return
            url = resp.url
            if self._url_contains and not any(u in url.lower() for u in self._url_contains):
                return
            if "json" not in resp.headers.get("content-type", ""):
                return
            body = await resp.body()
            if len(body) < 120:
                return
            text = body.decode("utf-8", "ignore")
            score = json_score(text)
            if score >= self._min_score:
                self.captured.append((score, url, text))
        except Exception:  # noqa: BLE001, S110
            pass

    def best(self) -> str | None:
        if not self.captured:
            return None
        return max(self.captured, key=lambda x: x[0])[2]


# ---- the engine --------------------------------------------------------------------------------

@dataclass
class _CacheEntry:
    rows: list[dict]
    notes: str
    reported_total: int | None
    at: float = field(default_factory=lambda: 0.0)


class BrowserEngine:
    """Owns one Chromium instance shared across sites; runs adapters; caches/filters/paginates."""

    def __init__(self, settings: Settings, registry: dict[str, SiteAdapter]):
        self._s = settings
        self._registry = registry
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._lock = asyncio.Lock()
        self._cache: dict[str, _CacheEntry] = {}
        self.last_source = "live"

    async def start(self) -> None:
        self._pw = await async_playwright().start()
        kwargs: dict[str, Any] = {"headless": self._s.headless,
                                  "args": ["--disable-blink-features=AutomationControlled"]}
        if self._s.browser_executable_path:
            kwargs["executable_path"] = self._s.browser_executable_path
        self._browser = await self._pw.chromium.launch(**kwargs)
        if self._s.warm_site and self._s.warm_site in self._registry:
            try:
                await self._harvest(self._s.warm_site, JobSearchRequest(site=self._s.warm_site))
            except Exception as exc:  # noqa: BLE001
                log.warning("Warm-up of %s failed: %s", self._s.warm_site, exc)

    async def stop(self) -> None:
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()

    def sites(self) -> list[dict]:
        return [{"site": a.name, "label": a.label, "experimental": a.experimental}
                for a in sorted(self._registry.values(), key=lambda a: a.name)]

    def _adapter(self, site: str) -> SiteAdapter:
        a = self._registry.get((site or "").strip().lower())
        if a is None:
            known = ", ".join(sorted(self._registry))
            raise SiteError(f"Unknown site '{site}'. Known: {known}.", 400)
        return a

    async def _new_context(self) -> BrowserContext:
        assert self._browser is not None
        ctx = await self._browser.new_context(
            user_agent=self._s.user_agent, locale=self._s.locale,
            viewport={"width": 1366, "height": 900})
        ctx.set_default_timeout(int(self._s.request_timeout_s * 1000))
        await ctx.add_init_script(_STEALTH_JS)
        return ctx

    async def _harvest(self, site: str, req: JobSearchRequest) -> HarvestResult:
        import time
        adapter = self._adapter(site)
        entry = self._cache.get(site)
        if entry is not None and self._s.cache_ttl_s and time.monotonic() - entry.at < self._s.cache_ttl_s:
            self.last_source = "cache"
            return HarvestResult(entry.rows, entry.notes, entry.reported_total)

        async with self._lock:  # one page/navigation at a time through the shared browser
            ctx = await self._new_context()
            page = await ctx.new_page()
            try:
                result = await adapter.harvest(page, ctx, req)
            finally:
                await page.close()
                await ctx.close()
        self._cache[site] = _CacheEntry(result.rows, result.notes, result.reported_total, time.monotonic())
        self.last_source = "live"
        log.info("Harvested %d rows for '%s'.", len(result.rows), site)
        return result

    async def search(self, req: JobSearchRequest) -> dict:
        import math
        from datetime import datetime
        adapter = self._adapter(req.site)
        result = await self._harvest(adapter.name, req)
        source = self.last_source
        jobs = [adapter.map_job(r) for r in result.rows]
        for j in jobs:
            j.site = adapter.name
        matched = [j for j in jobs if _matches(j, req)]

        if req.sort == "title":
            matched.sort(key=lambda j: (j.title or "").lower())
        elif req.sort == "location":
            matched.sort(key=lambda j: (j.location or "").lower())

        size = min(req.page_size, self._s.max_page_size)
        total = len(matched)
        total_pages = max(1, math.ceil(total / size))
        start = (req.page - 1) * size
        page_jobs = matched[start:start + size]
        next_page = req.page + 1 if req.page < total_pages else None
        return {
            "site": adapter.name,
            "total": total,
            "reported_total": result.reported_total,
            "total_pages": total_pages,
            "page_size": size,
            "next_page": next_page,
            "jobs": page_jobs,
            "source": source,
            "notes": result.notes or None,
            "fetched_at": datetime.now(),
        }

    async def detail(self, site: str, job_id: str) -> JobDetail:
        adapter = self._adapter(site)
        result = await self._harvest(adapter.name, JobSearchRequest(site=adapter.name))
        job_id = job_id.strip()
        raw = next((r for r in result.rows if str(adapter.map_job(r).job_id) == job_id), None)
        if raw is None:
            raise SiteError(f"Job '{job_id}' not found for '{site}'.", 404)
        async with self._lock:
            ctx = await self._new_context()
            page = await ctx.new_page()
            try:
                return await adapter.detail(page, ctx, raw)
            finally:
                await page.close()
                await ctx.close()


def _matches(job: Job, req: JobSearchRequest) -> bool:
    title = (job.title or "").lower()
    if any(term.lower() not in title for term in req.keywords):
        return False
    if req.locations:
        hay = (job.location or "").lower()
        if not any(loc.lower() in hay for loc in req.locations):
            return False
    if req.remote is not None and job.remote != req.remote:
        return False
    return True
