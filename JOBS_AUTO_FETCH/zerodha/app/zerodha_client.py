"""Fetches and parses Zerodha job openings from its custom careers JSON API.

    GET https://careers.zerodha.com/api/jobs   ->   {"count": N, "data": [ ... ], "success": true}

Each row carries job_title, location, location_type, a slug `name`, and the full HTML description,
so a plain HTTPS GET is enough and there is no separate detail fetch. Zerodha's careers front end
is a single-page app with no deep-linkable per-job URL, so `job_url`/`apply_url` point at the
careers site itself.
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


class ZerodhaError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


def _strip_html(text: str | None) -> str | None:
    if not text:
        return None
    return html.unescape(_TAG_RE.sub(" ", text)).strip() or None


def _is_remote(location_type: str | None) -> bool:
    lt = (location_type or "").lower()
    return "remote" in lt or "wfh" in lt


class ZerodhaClient:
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

    async def _jobs(self) -> list[dict]:
        age = time.monotonic() - self._cache_at
        if self._cache is not None and self._s.cache_ttl_s and age < self._s.cache_ttl_s:
            self.last_source = "cache"
            return self._cache
        assert self._http is not None
        try:
            resp = await self._http.get(self._s.zerodha_jobs_url)
        except httpx.HTTPError as exc:
            if self._cache is not None:
                log.warning("Zerodha fetch failed (%s); serving cached jobs.", exc)
                self.last_source = "cache"
                return self._cache
            raise ZerodhaError(f"Could not reach Zerodha: {exc}", 502) from exc
        if resp.status_code != 200:
            raise ZerodhaError(f"Zerodha returned HTTP {resp.status_code}.", 502)
        jobs = resp.json().get("data") or []
        self._cache = jobs
        self._cache_at = time.monotonic()
        self.last_source = "live"
        log.info("Fetched %d Zerodha jobs.", len(jobs))
        return jobs

    def _map(self, e: dict) -> Job:
        return Job(
            job_id=str(e.get("name", "")),
            title=e.get("job_title"),
            location=e.get("location"),
            location_type=e.get("location_type"),
            remote=_is_remote(e.get("location_type")),
            apply_url=self._s.careers_site,
            job_url=self._s.careers_site,
        )

    def _matches(self, job: Job, req: JobSearchRequest) -> bool:
        title = (job.title or "").lower()
        if any(term.lower() not in title for term in req.keywords):
            return False
        if req.locations:
            hay = (job.location or "").lower()
            if not any(loc.lower() in hay for loc in req.locations):
                return False
        if req.location_types and (job.location_type or "") not in req.location_types:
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
        entry = next((e for e in raw if str(e.get("name")) == job_id), None)
        if entry is None:
            raise ZerodhaError(f"Job '{job_id}' not found.", 404)
        job = self._map(entry)
        return JobDetail(
            job_id=job.job_id,
            title=job.title,
            location=job.location,
            location_type=job.location_type,
            remote=job.remote,
            apply_url=job.apply_url,
            job_url=job.job_url,
            description=_strip_html(entry.get("description")),
            raw=entry,
        )
