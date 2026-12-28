"""Oracle Cloud HCM "Candidate Experience" apply (oraclecloud.com/hcmUI/CandidateExperience/...).

Oracle CE requires creating/using a candidate account before the application form appears, so this
is login-gated. Supply credentials.oraclehcm in profile.json to attempt a sign-in; otherwise the
engine will fill whatever pre-login fields render and report that a login is needed.
Serves oracle / akamai / bny / emerson / kpmgindia.
"""

from typing import Any

from playwright.async_api import BrowserContext, Page

from app.base import ApplyAdapter, generic_login, site_credentials


class OracleHCMAdapter(ApplyAdapter):
    name = "oraclehcm"
    label = "Oracle HCM Candidate Experience apply"
    login_required = True
    experimental = True
    apply_button_texts = ("apply", "apply now", "continue")
    note = "Oracle CE requires a candidate account. Set credentials.oraclehcm to sign in."

    async def prepare(self, page: Page, ctx: BrowserContext, profile: dict[str, Any]) -> None:
        creds = site_credentials(profile, self.name)
        if creds:
            await generic_login(page, *creds)
            await page.wait_for_timeout(2500)
