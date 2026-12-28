"""Amazon Jobs apply (amazon.jobs). Applying requires an Amazon Jobs account; supply
credentials.amazon in profile.json to attempt sign-in."""

from typing import Any

from playwright.async_api import BrowserContext, Page

from app.base import ApplyAdapter, generic_login, site_credentials


class AmazonAdapter(ApplyAdapter):
    name = "amazon"
    label = "Amazon Jobs apply"
    login_required = True
    experimental = True
    apply_button_texts = ("apply now", "apply", "create application")
    note = "Amazon Jobs needs an account. Set credentials.amazon to sign in."

    async def prepare(self, page: Page, ctx: BrowserContext, profile: dict[str, Any]) -> None:
        creds = site_credentials(profile, self.name)
        if creds:
            await generic_login(page, *creds)
            await page.wait_for_timeout(2500)
