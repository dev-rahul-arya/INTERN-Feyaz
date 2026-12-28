"""FIS Global — DOM strategy.

careers.fisglobal.com (Phenom) renders its search results in a real browser. Job detail links
look like /us/en/job/<numeric-id>/<slug>. (The page also has /c/<category>-jobs links, which we
exclude by requiring a numeric id after /job/.)
"""

from playwright.async_api import BrowserContext, Page

from app.base import HarvestResult, SiteAdapter, collect_cards, goto_and_settle
from app.models import Job, JobSearchRequest

_BASE = "https://careers.fisglobal.com"
_SEARCH_URL = "https://careers.fisglobal.com/us/en/search-results"


class FISAdapter(SiteAdapter):
    name = "fis"
    label = "FIS Global Careers"
    # The Phenom results widget renders job cards without plain <a href> detail links in the
    # initial DOM, so the generic card harvest may return nothing. Left enabled but flagged.
    experimental = True

    async def harvest(self, page: Page, ctx: BrowserContext, req: JobSearchRequest) -> HarvestResult:
        await goto_and_settle(page, _SEARCH_URL, settle_ms=7000, nav_timeout_s=45)
        rows = await collect_cards(page, r"/job/[0-9]{3,}", base_url=_BASE)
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
