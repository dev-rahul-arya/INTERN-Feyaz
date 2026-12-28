"""SAP — DOM strategy.

jobs.sap.com (SuccessFactors) 403s plain HTTP clients but renders in a real browser. The search
results are server-rendered; we read the job-row anchors from the live DOM.
"""

import re

from playwright.async_api import BrowserContext, Page

from app.base import HarvestResult, SiteAdapter, collect_cards, goto_and_settle
from app.models import Job, JobSearchRequest

_BASE = "https://jobs.sap.com"
_SEARCH_URL = "https://jobs.sap.com/search/?q=&locationsearch=India"


class SAPAdapter(SiteAdapter):
    name = "sap"
    label = "SAP Careers"

    async def harvest(self, page: Page, ctx: BrowserContext, req: JobSearchRequest) -> HarvestResult:
        await goto_and_settle(page, _SEARCH_URL, settle_ms=6000, nav_timeout_s=45)
        # Detail hrefs look like /en/jobs/744000168686858/sap-ixp-intern-.../
        rows = await collect_cards(page, r"/jobs/[0-9]{6,}", base_url=_BASE)
        return HarvestResult(rows, notes=f"DOM job rows ({len(rows)} rows)")

    def map_job(self, raw: dict) -> Job:
        url = raw.get("_url") or ""
        loc = raw.get("_location")
        m = re.search(r"/jobs/([0-9]{6,})", url)
        return Job(
            job_id=m.group(1) if m else (url.rstrip("/").split("/")[-1] or raw.get("_title") or ""),
            title=raw.get("_title"),
            location=loc,
            remote=bool(loc and "remote" in loc.lower()),
            apply_url=url,
            job_url=url,
            site=self.name,
        )
