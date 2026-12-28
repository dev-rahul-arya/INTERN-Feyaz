"""Fetches and parses Amazon job openings from the public Amazon Jobs JSON search endpoint.

    GET https://www.amazon.jobs/en/search.json?country=IND&result_limit=100&offset=...&sort=recent

A plain HTTPS GET is enough — no browser, no API key. Each row already carries the full
description and qualifications, so there is no separate detail fetch; we page the corpus for a
country into memory (cached for a short TTL) and serve filtering/sorting/pagination locally.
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


class AmazonError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


def _strip_html(text: str | None) -> str | None:
    if not text:
        return None
    return html.unescape(_TAG_RE.sub(" ", text)).strip() or None


def _is_remote(entry: dict) -> bool:
    hay = " ".join(str(entry.get(k) or "") for k in ("normalized_location", "city", "title")).lower()
    return "virtual" in hay or "remote" in hay


class AmazonClient:
    def __init__(self, settings: Settings):
        self._s = settings
        self._http: httpx.AsyncClient | None = None
        self._cache: list[dict] | None = None
        self._cache_at: float = 0.0
        self.last_source: str = "live"

    async def start(self) -> None:
        self._http = httpx.AsyncClient(
            headers={"User-Agent": self._s.user_agent, "Accept": "application/json"},
            timeout=self._s.request_timeout_s,
            follow_redirects=True,
        )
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
        limit = self._s.upstream_page_limit
        out: list[dict] = []
        offset = 0
        total = None
        while offset < self._s.max_fetch:
            params = {"result_limit": limit, "offset": offset, "sort": "recent"}
            if self._s.country:
                params["country"] = self._s.country
            try:
                resp = await self._http.get(self._s.amazon_search_url, params=params)
            except httpx.HTTPError as exc:
                if self._cache is not None:
                    log.warning("Amazon fetch failed (%s); serving cached jobs.", exc)
                    self.last_source = "cache"
                    return self._cache
                raise AmazonError(f"Could not reach Amazon Jobs: {exc}", 502) from exc
            if resp.status_code != 200:
                raise AmazonError(f"Amazon Jobs returned HTTP {resp.status_code}.", 502)
            data = resp.json()
            batch = data.get("jobs") or []
            out.extend(batch)
            if total is None:
                total = data.get("hits", len(out))
            offset += limit
            if not batch or offset >= total:
                break

        self._cache = out
        self._cache_at = time.monotonic()
        self.last_source = "live"
        log.info("Fetched %d Amazon jobs (country=%s).", len(out), self._s.country or "ALL")
        return out

    # ---- mapping ---------------------------------------------------------------------------

    def _locations(self, e: dict) -> list[str]:
        locs: list[str] = []
        norm = e.get("normalized_location")
        if norm:
            locs.append(str(norm))
        for loc in e.get("locations") or []:
            if isinstance(loc, str) and loc not in locs:
                locs.append(loc)
        return locs

    def _map(self, e: dict) -> Job:
        job_path = e.get("job_path") or ""
        return Job(
            job_id=str(e.get("id_icims") or e.get("id") or ""),
            title=e.get("title"),
            category=e.get("job_category"),
            team=e.get("business_category") or e.get("team"),
            locations=self._locations(e),
            remote=_is_remote(e),
            posted_date=e.get("posted_date"),
            company_name=e.get("company_name"),
            apply_url=e.get("url_next_step") or f"https://www.amazon.jobs{job_path}",
            job_url=f"https://www.amazon.jobs{job_path}" if job_path else "",
        )

    # ---- operations ------------------------------------------------------------------------

    def _matches(self, job: Job, req: JobSearchRequest) -> bool:
        title = (job.title or "").lower()
        if any(term.lower() not in title for term in req.keywords):
            return False
        if req.categories and (job.category or "") not in req.categories:
            return False
        if req.teams:
            team = (job.team or "").lower()
            if not any(t.lower() in team for t in req.teams):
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
        # "newest" is Amazon's native order (sort=recent); the corpus is already newest-first.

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
        entry = next((e for e in raw
                      if str(e.get("id_icims")) == job_id or str(e.get("id")) == job_id), None)
        if entry is None:
            raise AmazonError(f"Job '{job_id}' not found.", 404)
        job = self._map(entry)
        return JobDetail(
            job_id=job.job_id,
            title=job.title,
            category=job.category,
            team=job.team,
            locations=job.locations,
            remote=job.remote,
            posted_date=job.posted_date,
            company_name=job.company_name,
            apply_url=job.apply_url,
            job_url=job.job_url,
            description=_strip_html(entry.get("description")),
            basic_qualifications=_strip_html(entry.get("basic_qualifications")),
            preferred_qualifications=_strip_html(entry.get("preferred_qualifications")),
            raw=entry,
        )

    async def categories(self) -> list[dict]:
        raw = await self._jobs()
        counts: dict[str, int] = {}
        for e in raw:
            cat = e.get("job_category") or "Unknown"
            counts[cat] = counts.get(cat, 0) + 1
        return [{"category": c, "openings": n} for c, n in sorted(counts.items())]
