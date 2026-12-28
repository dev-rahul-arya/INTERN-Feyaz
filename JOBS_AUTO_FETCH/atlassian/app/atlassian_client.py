"""Fetches and parses Atlassian job openings.

The public all-jobs page embeds the complete job list as JSON inside a `careersGallery` component,
so a plain HTTPS GET is enough — no browser, no WAF handshake. The parsed jobs are cached in memory
for a short TTL so repeated searches don't re-download the ~1.8 MB page.
"""

import json
import logging
import math
import time
from datetime import datetime

import httpx

from app.config import Settings
from app.models import Job, JobDetail, JobSearchRequest

log = logging.getLogger(__name__)

# Marker that precedes the embedded jobs array in the page HTML.
_ANCHOR = '"careersGallery","parameters":{"data":{"type":"json","value":'


class AtlassianError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


def _extract_jobs_array(html: str) -> list[dict]:
    """Pull the JSON array that follows the careersGallery anchor, via bracket matching."""
    k = html.find(_ANCHOR)
    if k < 0:
        raise AtlassianError("Could not locate the jobs data on the Atlassian page "
                             "(layout may have changed).", 502)
    start = html.find("[", k)
    depth = 0
    in_str = esc = False
    for i in range(start, len(html)):
        c = html[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return json.loads(html[start:i + 1])
    raise AtlassianError("Malformed jobs data on the Atlassian page.", 502)


def _is_remote(locations: list[str]) -> bool:
    return any(str(loc).strip().lower().startswith("remote") for loc in locations)


class AtlassianClient:
    def __init__(self, settings: Settings):
        self._s = settings
        self._http: httpx.AsyncClient | None = None
        self._cache: list[dict] | None = None
        self._cache_at: float = 0.0
        self.last_source: str = "live"

    async def start(self) -> None:
        self._http = httpx.AsyncClient(
            headers={"User-Agent": self._s.user_agent, "Accept": "text/html"},
            timeout=self._s.request_timeout_s,
            follow_redirects=True,
        )
        # Warm the cache so the first request is fast and startup fails loudly if the page changed.
        await self._jobs()

    async def stop(self) -> None:
        if self._http:
            await self._http.aclose()

    # ---- fetch + cache ---------------------------------------------------------------------

    async def _jobs(self) -> list[dict]:
        age = time.monotonic() - self._cache_at
        if self._cache is not None and self._s.cache_ttl_s and age < self._s.cache_ttl_s:
            self.last_source = "cache"
            return self._cache
        assert self._http is not None
        try:
            resp = await self._http.get(self._s.atlassian_url)
        except httpx.HTTPError as exc:
            if self._cache is not None:  # serve stale rather than fail outright
                log.warning("Atlassian fetch failed (%s); serving cached jobs.", exc)
                self.last_source = "cache"
                return self._cache
            raise AtlassianError(f"Could not reach Atlassian: {exc}", 502) from exc
        if resp.status_code != 200:
            raise AtlassianError(f"Atlassian returned HTTP {resp.status_code}.", 502)
        jobs = _extract_jobs_array(resp.text)
        self._cache = jobs
        self._cache_at = time.monotonic()
        self.last_source = "live"
        log.info("Fetched %d Atlassian jobs.", len(jobs))
        return jobs

    # ---- mapping ---------------------------------------------------------------------------

    def _map(self, raw_entry: dict) -> Job:
        f = raw_entry.get("fields", {})
        locations = [str(x) for x in (f.get("locations") or [])]
        return Job(
            job_id=str(f.get("id", "")),
            title=f.get("title"),
            category=f.get("category"),
            job_type=f.get("type"),
            locations=locations,
            remote=_is_remote(locations),
            apply_url=f.get("applyUrl", ""),
            job_url=f.get("applyUrl", ""),
            portal_id=str(f["portalId"]) if f.get("portalId") is not None else None,
        )

    # ---- operations ------------------------------------------------------------------------

    def _matches(self, job: Job, req: JobSearchRequest) -> bool:
        title = (job.title or "").lower()
        if any(term.lower() not in title for term in req.keywords):
            return False
        if req.categories and (job.category or "") not in req.categories:
            return False
        if req.job_types and (job.job_type or "") not in req.job_types:
            return False
        if req.locations:
            hay = " | ".join(job.locations).lower()
            if not any(loc.lower() in hay for loc in req.locations):
                return False
        if req.remote is not None and job.remote != req.remote:
            return False
        return True

    async def search(self, req: JobSearchRequest) -> dict:
        raw = await self._jobs()
        source = self.last_source
        jobs = [self._map(e) for e in raw]
        matched = [j for j in jobs if self._matches(j, req)]

        if req.sort == "title":
            matched.sort(key=lambda j: (j.title or "").lower())
        elif req.sort == "category":
            matched.sort(key=lambda j: ((j.category or "").lower(), (j.title or "").lower()))

        size = min(req.page_size, self._s.max_page_size)
        total = len(matched)
        total_pages = max(1, math.ceil(total / size))
        start = (req.page - 1) * size
        page_jobs = matched[start:start + size]
        next_page = req.page + 1 if req.page < total_pages else None
        return {
            "total": total,
            "total_pages": total_pages,
            "page_size": size,
            "next_page": next_page,
            "jobs": page_jobs,
            "source": source,
            "fetched_at": datetime.now(),
        }

    async def detail(self, job_id: str) -> JobDetail:
        raw = await self._jobs()
        job_id = job_id.strip()
        entry = next((e for e in raw if str(e.get("fields", {}).get("id")) == job_id), None)
        if entry is None:
            raise AtlassianError(f"Job '{job_id}' not found.", 404)
        job = self._map(entry)
        return JobDetail(
            job_id=job.job_id,
            title=job.title,
            category=job.category,
            job_type=job.job_type,
            locations=job.locations,
            remote=job.remote,
            apply_url=job.apply_url,
            job_url=job.job_url,
            portal_id=job.portal_id,
            description=None,  # full description lives on iCIMS; not fetched in this POC
            raw=entry.get("fields", {}),
        )

    async def categories(self) -> list[dict]:
        raw = await self._jobs()
        counts: dict[str, int] = {}
        for e in raw:
            cat = e.get("fields", {}).get("category") or "Unknown"
            counts[cat] = counts.get(cat, 0) + 1
        return [{"category": c, "openings": n} for c, n in sorted(counts.items())]
