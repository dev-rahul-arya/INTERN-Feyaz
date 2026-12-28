"""TCS iBegin apply (ibegin.tcsapps.com). Applying requires a candidate account, so this adapter
logs in first when credentials are supplied in the profile (credentials.tcs.{username,password}).
"""

from typing import Any

from playwright.async_api import BrowserContext, Page

from app.base import ApplyAdapter, generic_login, site_credentials


class TCSAdapter(ApplyAdapter):
    name = "tcs"
    label = "TCS iBegin Careers apply"
    login_required = True
    experimental = True
    apply_button_texts = ("apply", "apply now", "apply for this job")
    note = "Needs a candidate login. Set credentials.tcs in profile.json to let it sign in."

    async def prepare(self, page: Page, ctx: BrowserContext, profile: dict[str, Any]) -> None:
        creds = site_credentials(profile, self.name)
        if creds:
            await generic_login(page, *creds)
            await page.wait_for_timeout(2500)
