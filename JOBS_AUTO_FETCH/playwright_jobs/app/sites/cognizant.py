"""Cognizant — DOM strategy.

careers.cognizant.com (Phenom) 403s plain HTTP clients but renders in a real browser. Job detail
links look like /<locale>/jobs/<numeric-id>/<slug>/. We default to the India locale.
"""

from playwright.async_api import BrowserContext, Page

from app.base import HarvestResult, SiteAdapter, collect_cards, goto_and_settle
from app.models import Job, JobSearchRequest

_BASE = "https://careers.cognizant.com"
_SEARCH_URL = "https://careers.cognizant.com/india-en/jobs/"


class CognizantAdapter(SiteAdapter):
    name = "cognizant"
    label = "Cognizant Careers"

    async def harvest(self, page: Page, ctx: BrowserContext, req: JobSearchRequest) -> HarvestResult:
        await goto_and_settle(page, _SEARCH_URL, settle_ms=7000, nav_timeout_s=45)
        rows = await collect_cards(page, r"/jobs/[0-9]{5,}", base_url=_BASE)
        return HarvestResult(rows, notes=f"DOM job cards ({len(rows)} rows)")

    def map_job(self, raw: dict) -> Job:
        url = raw.get("_url") or ""
        parts = [p for p in url.split("/") if p]
        job_id = next((p for p in parts if p.isdigit()), url.rstrip("/").split("/")[-1])
        loc = raw.get("_location")
        return Job(
            job_id=str(job_id),
            title=raw.get("_title"),
            location=loc,
            remote=bool(loc and "remote" in loc.lower()),
            apply_url=url,
            job_url=url,
            site=self.name,
        )
