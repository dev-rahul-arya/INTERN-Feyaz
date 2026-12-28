"""Accenture (India) — intercept strategy.

The careers search page (accenture.com/in-en/careers/jobsearch) runs a SPA that POSTs to
`/api/accenture/elastic/findjobs` and renders the JSON it gets back. We navigate the page (so
Accenture issues the request with its own valid payload) and capture the JSON *response*.
"""

import json
import logging

from playwright.async_api import BrowserContext, Page

from app.base import (
    HarvestResult,
    InterceptCollector,
    SiteAdapter,
    extract_common,
    find_job_array,
    goto_and_settle,
)
from app.models import Job, JobSearchRequest

log = logging.getLogger(__name__)

_SEARCH_URL = "https://www.accenture.com/in-en/careers/jobsearch"


class AccentureAdapter(SiteAdapter):
    name = "accenture"
    label = "Accenture Careers (India)"

    async def harvest(self, page: Page, ctx: BrowserContext, req: JobSearchRequest) -> HarvestResult:
        collector = InterceptCollector(url_contains=("findjobs",), min_score=10)
        collector.attach(page)
        await goto_and_settle(page, _SEARCH_URL, settle_ms=7000, nav_timeout_s=45)
        best = collector.best()
        if not best:
            return HarvestResult([], notes="No findjobs response captured (layout/bot-check change).")
        try:
            data = json.loads(best)
        except ValueError:
            return HarvestResult([], notes="findjobs response was not valid JSON.")
        rows = find_job_array(data)
        reported = None
        if isinstance(data, dict):
            for k in ("totalCount", "totalHits", "total", "numFound", "count"):
                if isinstance(data.get(k), int):
                    reported = data[k]
                    break
        return HarvestResult(rows, notes=f"intercept /api/accenture/elastic/findjobs ({len(rows)} rows)",
                             reported_total=reported)

    def map_job(self, raw: dict) -> Job:
        c = extract_common(raw)
        job_id = c["_id"] or ""
        url = c["_url"]
        if url:
            url = url.replace("{0}", "in-en")  # Accenture templates the locale into the URL
        if url and url.startswith("/"):
            url = "https://www.accenture.com" + url
        if not url and job_id:
            url = f"https://www.accenture.com/in-en/careers/jobdetails?id={job_id}"
        loc = c["_location"]
        return Job(
            job_id=str(job_id),
            title=c["_title"],
            location=loc,
            category=c["_category"],
            remote=bool(loc and "remote" in loc.lower()),
            posted_date=c["_date"],
            apply_url=url or "",
            job_url=url or "",
            site=self.name,
        )
