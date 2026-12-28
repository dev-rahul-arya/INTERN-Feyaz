"""Talks to the TCS iBegin API through a real headless browser.

The jobs endpoints are public (no login to browse) but sit behind a WAF + CSRF handshake that
rejects plain HTTP clients with 403. So we drive Playwright Chromium: navigate once to the public
search page to earn the WAF clearance cookies and capture the CSRF token the Angular app sends, then
issue all API calls with the browser context's own request client (which carries those cookies).
"""

import asyncio
import json
import logging
from datetime import datetime
from typing import Any

from playwright.async_api import Browser, BrowserContext, Playwright, async_playwright

from app.config import Settings
from app.models import (
    Job,
    JobDetail,
    JobSearchRequest,
)

log = logging.getLogger(__name__)


class TCSError(Exception):
    """Raised when TCS returns an error we can't recover from."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


def _to_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        # TCS detail uses "YYYY-MM-DD HH:MM:SS"
        try:
            return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None


class TCSClient:
    def __init__(self, settings: Settings):
        self._s = settings
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._ctx: BrowserContext | None = None
        self._xsrf_token: str | None = None
        self._prime_lock = asyncio.Lock()

    @property
    def _api(self) -> str:
        return f"{self._s.tcs_base_url}/api/{self._s.lang}"

    # ---- lifecycle -------------------------------------------------------------------------

    async def start(self) -> None:
        self._pw = await async_playwright().start()
        launch_kwargs: dict[str, Any] = {"headless": self._s.headless}
        if self._s.browser_executable_path:
            launch_kwargs["executable_path"] = self._s.browser_executable_path
        self._browser = await self._pw.chromium.launch(**launch_kwargs)
        self._ctx = await self._browser.new_context(locale=self._s.lang)
        self._ctx.set_default_timeout(self._s.request_timeout_s * 1000)
        await self._prime()

    async def stop(self) -> None:
        if self._ctx:
            await self._ctx.close()
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()

    async def _prime(self) -> None:
        """Load the public search page to earn WAF cookies and grab the CSRF token."""
        assert self._ctx is not None
        async with self._prime_lock:
            page = await self._ctx.new_page()
            token: dict[str, str] = {}

            def on_response(resp):
                # Every API GET returns the current CSRF token in this response header.
                val = resp.headers.get("x-next-xsrf-token")
                if val:
                    token["v"] = val

            page.on("response", on_response)
            try:
                url = f"{self._s.tcs_base_url}/{self._s.lang}/jobs/search?page=1&size=10"
                await page.goto(url, wait_until="networkidle",
                                timeout=int(self._s.nav_timeout_s * 1000))
                # The app auto-fires one search POST; give it a beat to complete.
                for _ in range(20):
                    if "v" in token:
                        break
                    await page.wait_for_timeout(250)
            finally:
                await page.close()

            if "v" not in token:
                raise TCSError("Could not obtain CSRF token from TCS (page layout may have changed).")
            self._xsrf_token = token["v"]
            log.info("TCS session primed (CSRF token acquired).")

    # ---- low-level call --------------------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://ibegin.tcsapps.com",
            "Referer": f"{self._s.tcs_base_url}/{self._s.lang}/jobs/search",
            "next-xsrf-token": self._xsrf_token or "",
        }

    async def _call(self, method: str, url: str, body: dict | None = None) -> Any:
        assert self._ctx is not None
        for attempt in (1, 2):  # one re-prime retry on auth/WAF rejection
            if method == "POST":
                resp = await self._ctx.request.post(url, headers=self._headers(),
                                                    data=json.dumps(body or {}))
            else:
                resp = await self._ctx.request.get(url, headers=self._headers())

            if resp.status in (401, 403) and attempt == 1:
                log.warning("TCS returned %s; re-priming session.", resp.status)
                await self._prime()
                continue

            text = await resp.text()
            try:
                data = json.loads(text)
            except ValueError:
                raise TCSError(f"TCS returned non-JSON (status {resp.status}).", 502)

            if not resp.ok or data.get("result") is False:
                msg = data.get("message", f"TCS error (status {resp.status}).")
                errors = data.get("errors")
                if errors:
                    msg = f"{msg} {errors}"
                raise TCSError(msg, resp.status if resp.status >= 400 else 502)
            return data.get("payload", data)
        raise TCSError("TCS rejected the request after re-priming.", 502)

    # ---- mapping ---------------------------------------------------------------------------

    def _job_url(self, full_id: str) -> str:
        return f"{self._s.tcs_base_url}/{self._s.lang}/jobs/{full_id}"

    def _map_job(self, raw: dict) -> Job:
        full_id = str(raw.get("id", ""))
        return Job(
            job_id=full_id,
            title=raw.get("title"),
            location=raw.get("location"),
            domain=raw.get("domain"),
            min_experience_years=raw.get("minimumExperienceInYears"),
            max_experience_years=raw.get("maximumExperienceInYears"),
            skills=raw.get("skills") or [],
            walk_in=bool(raw.get("walkIn")),
            apply_by=_to_dt(raw.get("applyBy")),
            job_url=self._job_url(full_id),
            apply_url=self._job_url(full_id),
        )

    # ---- public operations -----------------------------------------------------------------

    def _build_body(self, req: JobSearchRequest, page: int) -> dict:
        return {
            "includeRegularJob": req.include_regular,
            "includeWalkIn": req.include_walkin,
            "searchTerms": req.keywords,
            "jobLocationFilters": req.locations,
            "jobDomainFilters": req.domains,
            "experienceLevelFilters": req.experience_levels,
            "skillFilters": req.skills,
            "relevancySortOrder": "desc" if req.sort == "relevance" else None,
            "recentSortOrder": "desc" if req.sort == "date" else None,
            "lastDateToApplySortOrder": None,
            "page": page,
            "resultsPerPage": req.page_size,
        }

    async def search_page(self, req: JobSearchRequest, page: int) -> dict:
        """Fetch one page; returns the raw TCS payload."""
        return await self._call("POST", f"{self._api}/search/jobs", self._build_body(req, page))

    async def search(self, req: JobSearchRequest) -> dict:
        """Fetch up to req.max_pages pages (capped) and merge the jobs."""
        cap = min(req.max_pages, self._s.max_pages_per_request)
        jobs: list[Job] = []
        total = total_pages = None
        pages_fetched = 0

        for offset in range(cap):
            page_num = req.page + offset
            payload = await self.search_page(req, page_num)
            total = payload.get("totalElements", total)
            total_pages = payload.get("totalPages", total_pages)
            content = payload.get("content") or []
            jobs.extend(self._map_job(j) for j in content)
            pages_fetched += 1
            if payload.get("last") or not content:
                break

        last_page = req.page + pages_fetched - 1
        next_page = last_page + 1 if (total_pages and last_page < total_pages) else None
        return {
            "total": total,
            "total_pages": total_pages,
            "pages_fetched": pages_fetched,
            "next_page": next_page,
            "jobs": jobs,
        }

    async def detail(self, job_id: str) -> JobDetail:
        full_id = job_id.strip()
        num = full_id[:-1] if full_id[-1:].upper() in ("J", "W") else full_id
        walk_in = full_id[-1:].upper() == "W"
        path = f"/job/desc/walkin/{num}" if walk_in else f"/job/desc/{num}"
        raw = await self._call("GET", f"{self._api}{path}")
        if not isinstance(raw, dict):
            raise TCSError("Unexpected detail payload from TCS.", 502)
        # TCS does not 404 on an unknown id — it echoes the last job loaded in the session. Guard
        # against that by confirming the returned job matches what was asked for.
        returned_id = raw.get("jobId")
        if returned_id is not None and num.isdigit() and str(returned_id) != num:
            raise TCSError(f"Job '{full_id}' not found.", 404)
        return JobDetail(
            job_id=full_id,
            title=raw.get("title"),
            location=raw.get("location"),
            qualifications=raw.get("qualifications"),
            skills_detail=raw.get("skilldetail"),
            experience=raw.get("experience"),
            role=raw.get("role"),
            description=raw.get("description"),
            country=raw.get("country"),
            function_name=raw.get("functionName"),
            apply_by=_to_dt(raw.get("applyby")),
            walk_in=walk_in,
            job_url=self._job_url(full_id),
            apply_url=self._job_url(full_id),
            raw=raw,
        )

    async def domains(self) -> Any:
        return await self._call("GET", f"{self._api}/domains?openings=true")
