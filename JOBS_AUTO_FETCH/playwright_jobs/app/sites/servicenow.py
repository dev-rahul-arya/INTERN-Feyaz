"""ServiceNow — DOM strategy.

careers.servicenow.com 403s plain HTTP clients but renders fine in a real browser. The listing
is server-rendered; we read the job-card anchors from the live DOM.
"""

import re

from playwright.async_api import BrowserContext, Page

from app.base import HarvestResult, SiteAdapter, collect_cards, goto_and_settle
from app.models import Job, JobSearchRequest

_BASE = "https://careers.servicenow.com"
_SEARCH_URL = "https://careers.servicenow.com/jobs/"


class ServiceNowAdapter(SiteAdapter):
    name = "servicenow"
    label = "ServiceNow Careers"

    async def harvest(self, page: Page, ctx: BrowserContext, req: JobSearchRequest) -> HarvestResult:
        await goto_and_settle(page, _SEARCH_URL, settle_ms=7000, nav_timeout_s=45)
        # Detail hrefs look like /jobs/jbr0003002/enterprise-account-executive-west/
        rows = await collect_cards(page, r"/jobs/[a-zA-Z]{2,}[0-9]+", base_url=_BASE)
        return HarvestResult(rows, notes=f"DOM job cards ({len(rows)} rows)")

    def map_job(self, raw: dict) -> Job:
        url = raw.get("_url") or ""
        loc = raw.get("_location")
        m = re.search(r"/jobs/([a-zA-Z]{2,}[0-9]+)", url)  # e.g. jbr0003002
        return Job(
            job_id=m.group(1) if m else (url.rstrip("/").split("/")[-1] or raw.get("_title") or ""),
            title=raw.get("_title"),
            location=loc,
            remote=bool(loc and "remote" in loc.lower()),
            apply_url=url,
            job_url=url,
            site=self.name,
        )
