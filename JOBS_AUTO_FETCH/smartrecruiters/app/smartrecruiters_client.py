"""Fetches and parses job openings from the SmartRecruiters public Posting API.

Every company whose careers site runs on SmartRecruiters exposes a public, unauthenticated API:

    GET https://api.smartrecruiters.com/v1/companies/{company}/postings      (list, paginated)
    GET https://api.smartrecruiters.com/v1/companies/{company}/postings/{id}  (one posting + ad)

A plain HTTPS GET is enough — no browser, no API key. We page the full list for a company into
memory (cached for a short TTL) so filtering/sorting/pagination are served locally and consistently.
"""

import html
import logging
import math
import re
import time
from datetime import datetime

import httpx

from app.config import Settings
from app.models import Job, JobDetail, JobSearchRequest

log = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")


class SmartRecruitersError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


def _strip_html(text: str | None) -> str | None:
    if not text:
        return None
    return html.unescape(_TAG_RE.sub(" ", text)).strip() or None


def _is_remote(loc: dict) -> bool:
    return bool(loc.get("remote"))


class SmartRecruitersClient:
    def __init__(self, settings: Settings):
        self._s = settings
        self._http: httpx.AsyncClient | None = None
        # company identifier -> (postings list, fetched_at monotonic)
        self._cache: dict[str, tuple[list[dict], float]] = {}
        self.last_source: str = "live"

    async def start(self) -> None:
        self._http = httpx.AsyncClient(
            headers={"User-Agent": self._s.user_agent, "Accept": "application/json"},
            timeout=self._s.request_timeout_s,
            follow_redirects=True,
        )
        # Warm the default company so the first request is fast and startup fails loudly on an outage.
        _, identifier = self._s.resolve_company(None)
        await self._postings(identifier)

    async def stop(self) -> None:
        if self._http:
            await self._http.aclose()

    # ---- fetch + cache ---------------------------------------------------------------------

    async def _postings(self, identifier: str) -> list[dict]:
        cached = self._cache.get(identifier)
        if cached is not None and self._s.cache_ttl_s:
            postings, at = cached
            if time.monotonic() - at < self._s.cache_ttl_s:
                self.last_source = "cache"
                return postings

        assert self._http is not None
        base = f"{self._s.smartrecruiters_api_base}/{identifier}/postings"
        limit = self._s.upstream_page_limit
        out: list[dict] = []
        offset = 0
        total = None
        while True:
            try:
                resp = await self._http.get(base, params={"limit": limit, "offset": offset})
            except httpx.HTTPError as exc:
                if cached is not None:  # serve stale rather than fail outright
                    log.warning("SmartRecruiters fetch failed (%s); serving cached jobs.", exc)
                    self.last_source = "cache"
                    return cached[0]
                raise SmartRecruitersError(f"Could not reach SmartRecruiters: {exc}", 502) from exc
            if resp.status_code == 404:
                raise SmartRecruitersError(f"Company '{identifier}' not found on SmartRecruiters.", 404)
            if resp.status_code != 200:
                raise SmartRecruitersError(
                    f"SmartRecruiters returned HTTP {resp.status_code} for '{identifier}'.", 502)
            data = resp.json()
            batch = data.get("content") or []
            out.extend(batch)
            total = data.get("totalFound", len(out))
            offset += limit
            if offset >= total or not batch:
                break

        self._cache[identifier] = (out, time.monotonic())
        self.last_source = "live"
        log.info("Fetched %d postings for '%s'.", len(out), identifier)
        return out

    # ---- mapping ---------------------------------------------------------------------------

    def _location_str(self, loc: dict) -> str:
        full = loc.get("fullLocation")
        if full:
            return str(full)
        parts = [loc.get("city"), loc.get("region"), loc.get("country")]
        return ", ".join(p for p in parts if p)

    def _map(self, alias: str, p: dict) -> Job:
        loc = p.get("location") or {}
        location = self._location_str(loc)
        released = p.get("releasedDate")
        return Job(
            job_id=str(p.get("id", "")),
            title=p.get("name"),
            function=(p.get("function") or {}).get("label"),
            job_type=(p.get("typeOfEmployment") or {}).get("label"),
            locations=[location] if location else [],
            remote=_is_remote(loc),
            released_at=datetime.fromisoformat(released.replace("Z", "+00:00")) if released else None,
            ref_number=p.get("refNumber"),
            apply_url=p.get("applyUrl") or p.get("postingUrl") or "",
            job_url=p.get("postingUrl") or p.get("applyUrl") or "",
            company=alias,
        )

    # ---- operations ------------------------------------------------------------------------

    def _matches(self, job: Job, req: JobSearchRequest) -> bool:
        title = (job.title or "").lower()
        if any(term.lower() not in title for term in req.keywords):
            return False
        if req.functions and (job.function or "") not in req.functions:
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
        alias, identifier = self._s.resolve_company(req.company)
        raw = await self._postings(identifier)
        source = self.last_source
        jobs = [self._map(alias, p) for p in raw]
        matched = [j for j in jobs if self._matches(j, req)]

        if req.sort == "title":
            matched.sort(key=lambda j: (j.title or "").lower())
        elif req.sort == "function":
            matched.sort(key=lambda j: ((j.function or "").lower(), (j.title or "").lower()))
        elif req.sort == "newest":
            matched.sort(key=lambda j: (j.released_at is not None, j.released_at), reverse=True)

        size = min(req.page_size, self._s.max_page_size)
        total = len(matched)
        total_pages = max(1, math.ceil(total / size))
        start = (req.page - 1) * size
        page_jobs = matched[start:start + size]
        next_page = req.page + 1 if req.page < total_pages else None
        return {
            "company": alias,
            "total": total,
            "total_pages": total_pages,
            "page_size": size,
            "next_page": next_page,
            "jobs": page_jobs,
            "source": source,
            "fetched_at": datetime.now(),
        }

    async def detail(self, company: str | None, job_id: str) -> JobDetail:
        alias, identifier = self._s.resolve_company(company)
        job_id = job_id.strip()
        assert self._http is not None
        url = f"{self._s.smartrecruiters_api_base}/{identifier}/postings/{job_id}"
        try:
            resp = await self._http.get(url)
        except httpx.HTTPError as exc:
            raise SmartRecruitersError(f"Could not reach SmartRecruiters: {exc}", 502) from exc
        if resp.status_code == 404:
            raise SmartRecruitersError(f"Job '{job_id}' not found for '{alias}'.", 404)
        if resp.status_code != 200:
            raise SmartRecruitersError(f"SmartRecruiters returned HTTP {resp.status_code}.", 502)
        self.last_source = "live"
        p = resp.json()
        job = self._map(alias, p)
        sections = (p.get("jobAd") or {}).get("sections") or {}
        desc = (sections.get("jobDescription") or {}).get("text")
        return JobDetail(
            job_id=job.job_id,
            title=job.title,
            function=job.function,
            job_type=job.job_type,
            locations=job.locations,
            remote=job.remote,
            released_at=job.released_at,
            ref_number=job.ref_number,
            apply_url=job.apply_url,
            job_url=job.job_url,
            company=alias,
            description=_strip_html(desc),
            raw=p,
        )

    async def facets(self, company: str | None) -> dict:
        """Distinct functions and employment types with counts, to feed the filters."""
        alias, identifier = self._s.resolve_company(company)
        raw = await self._postings(identifier)
        funcs: dict[str, int] = {}
        types: dict[str, int] = {}
        for p in raw:
            f = (p.get("function") or {}).get("label") or "Unknown"
            funcs[f] = funcs.get(f, 0) + 1
            t = (p.get("typeOfEmployment") or {}).get("label") or "Unknown"
            types[t] = types.get(t, 0) + 1
        return {
            "company": alias,
            "functions": [{"function": k, "openings": v} for k, v in sorted(funcs.items())],
            "job_types": [{"job_type": k, "openings": v} for k, v in sorted(types.items())],
        }
