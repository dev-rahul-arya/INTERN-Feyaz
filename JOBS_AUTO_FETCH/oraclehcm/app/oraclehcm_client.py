"""Fetches and parses job openings from the Oracle Cloud HCM "Candidate Experience" REST API.

Every company whose careers site runs on Oracle HCM exposes a public, unauthenticated REST API:

  list    GET {host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions
            ?onlyData=true&expand=requisitionList.secondaryLocations
            &finder=findReqs;siteNumber={site},limit=...,offset=...,sortBy=POSTING_DATES_DESC
  detail  GET {host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails
            ?onlyData=true&expand=all&finder=ById;Id="{id}",siteNumber={site}

A plain HTTPS GET is enough — no browser, no API key. We page a company's full requisition list
into memory (cached for a short TTL) so filtering, sorting and pagination are served locally.
"""

import html
import logging
import math
import re
import time
from datetime import date, datetime

import httpx

from app.config import Settings, Site
from app.models import Job, JobDetail, JobSearchRequest

log = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")
_API = "/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
_API_DETAIL = "/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
_UI = "/hcmUI/CandidateExperience/en/sites"


class OracleHCMError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


def _strip_html(text: str | None) -> str | None:
    if not text:
        return None
    return html.unescape(_TAG_RE.sub(" ", text)).strip() or None


def _is_remote(req: dict) -> bool:
    code = (req.get("WorkplaceTypeCode") or "").upper()
    wt = (req.get("WorkplaceType") or "").lower()
    return "REMOTE" in code or wt == "remote"


class OracleHCMClient:
    def __init__(self, settings: Settings):
        self._s = settings
        self._http: httpx.AsyncClient | None = None
        # alias -> (requisitions list, fetched_at monotonic)
        self._cache: dict[str, tuple[list[dict], float]] = {}
        self.last_source: str = "live"

    async def start(self) -> None:
        self._http = httpx.AsyncClient(
            headers={"User-Agent": self._s.user_agent, "Accept": "application/json"},
            timeout=self._s.request_timeout_s,
            follow_redirects=True,
        )
        alias, _ = self._s.resolve_company(None)
        await self._requisitions(alias)

    async def stop(self) -> None:
        if self._http:
            await self._http.aclose()

    # ---- fetch + cache ---------------------------------------------------------------------

    def _finder(self, site: str, limit: int, offset: int) -> str:
        return (f"findReqs;siteNumber={site},limit={limit},offset={offset},"
                f"sortBy=POSTING_DATES_DESC")

    async def _requisitions(self, alias: str) -> list[dict]:
        _, info = self._s.resolve_company(alias)
        cached = self._cache.get(alias)
        if cached is not None and self._s.cache_ttl_s:
            reqs, at = cached
            if time.monotonic() - at < self._s.cache_ttl_s:
                self.last_source = "cache"
                return reqs

        assert self._http is not None
        url = f"https://{info.host}{_API}"
        limit = self._s.upstream_page_limit
        out: list[dict] = []
        offset = 0
        total = None
        while offset < self._s.max_fetch:
            params = {
                "onlyData": "true",
                "expand": "requisitionList.secondaryLocations",
                "finder": self._finder(info.site, limit, offset),
            }
            try:
                resp = await self._http.get(url, params=params)
            except httpx.HTTPError as exc:
                if cached is not None:
                    log.warning("Oracle fetch failed for %s (%s); serving cached jobs.", alias, exc)
                    self.last_source = "cache"
                    return cached[0]
                raise OracleHCMError(f"Could not reach Oracle HCM for '{alias}': {exc}", 502) from exc
            if resp.status_code != 200:
                raise OracleHCMError(
                    f"Oracle HCM returned HTTP {resp.status_code} for '{alias}'.", 502)
            items = resp.json().get("items") or []
            if not items:
                break
            block = items[0]
            if total is None:
                total = block.get("TotalJobsCount", 0)
            batch = block.get("requisitionList") or []
            out.extend(batch)
            offset += limit
            if not batch or (total is not None and offset >= total):
                break

        self._cache[alias] = (out, time.monotonic())
        self.last_source = "live"
        log.info("Fetched %d requisitions for '%s'.", len(out), alias)
        return out

    # ---- mapping ---------------------------------------------------------------------------

    def _locations(self, req: dict) -> list[str]:
        locs: list[str] = []
        primary = req.get("PrimaryLocation")
        if primary:
            locs.append(str(primary))
        for sec in req.get("secondaryLocations") or []:
            name = sec.get("Name")
            if name and name not in locs:
                locs.append(str(name))
        return locs

    def _job_url(self, info: Site, job_id: str) -> str:
        return f"https://{info.host}{_UI}/{info.site}/job/{job_id}"

    def _map(self, alias: str, info: Site, req: dict) -> Job:
        posted = req.get("PostedDate")
        job_id = str(req.get("Id", ""))
        url = self._job_url(info, job_id)
        return Job(
            job_id=job_id,
            title=req.get("Title"),
            function=req.get("JobFunction") or req.get("JobFamily"),
            job_type=req.get("WorkplaceType"),
            locations=self._locations(req),
            remote=_is_remote(req),
            posted_date=date.fromisoformat(posted) if posted else None,
            short_description=_strip_html(req.get("ShortDescriptionStr")),
            apply_url=url,
            job_url=url,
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
        alias, info = self._s.resolve_company(req.company)
        raw = await self._requisitions(alias)
        source = self.last_source
        jobs = [self._map(alias, info, r) for r in raw]
        matched = [j for j in jobs if self._matches(j, req)]

        if req.sort == "title":
            matched.sort(key=lambda j: (j.title or "").lower())
        elif req.sort == "function":
            matched.sort(key=lambda j: ((j.function or "").lower(), (j.title or "").lower()))
        elif req.sort == "newest":
            matched.sort(key=lambda j: (j.posted_date is not None, j.posted_date), reverse=True)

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
        alias, info = self._s.resolve_company(company)
        job_id = job_id.strip()
        assert self._http is not None
        url = f"https://{info.host}{_API_DETAIL}"
        params = {
            "onlyData": "true",
            "expand": "all",
            "finder": f'ById;Id="{job_id}",siteNumber={info.site}',
        }
        try:
            resp = await self._http.get(url, params=params)
        except httpx.HTTPError as exc:
            raise OracleHCMError(f"Could not reach Oracle HCM: {exc}", 502) from exc
        if resp.status_code != 200:
            raise OracleHCMError(f"Oracle HCM returned HTTP {resp.status_code}.", 502)
        self.last_source = "live"
        items = resp.json().get("items") or []
        if not items:
            raise OracleHCMError(f"Job '{job_id}' not found for '{alias}'.", 404)
        r = items[0]
        posted = r.get("ExternalPostedStartDate") or r.get("PostedDate")
        parts = [r.get("ExternalDescriptionStr"), r.get("ExternalResponsibilitiesStr"),
                 r.get("ExternalQualificationsStr")]
        description = _strip_html(" ".join(p for p in parts if p)) or None
        locs: list[str] = []
        if r.get("PrimaryLocation"):
            locs.append(str(r["PrimaryLocation"]))
        page_url = self._job_url(info, job_id)
        return JobDetail(
            job_id=job_id,
            title=r.get("Title"),
            function=r.get("JobFunction") or r.get("JobFamily"),
            job_type=r.get("WorkplaceType"),
            locations=locs,
            remote=_is_remote(r),
            posted_date=date.fromisoformat(posted[:10]) if posted else None,
            apply_url=page_url,
            job_url=page_url,
            company=alias,
            description=description,
            raw=r,
        )

    async def facets(self, company: str | None) -> dict:
        alias, info = self._s.resolve_company(company)
        raw = await self._requisitions(alias)
        funcs: dict[str, int] = {}
        types: dict[str, int] = {}
        for r in raw:
            f = r.get("JobFunction") or r.get("JobFamily") or "Unknown"
            funcs[f] = funcs.get(f, 0) + 1
            t = r.get("WorkplaceType") or "Unknown"
            types[t] = types.get(t, 0) + 1
        return {
            "company": alias,
            "functions": [{"function": k, "openings": v} for k, v in sorted(funcs.items())],
            "job_types": [{"job_type": k, "openings": v} for k, v in sorted(types.items())],
        }
