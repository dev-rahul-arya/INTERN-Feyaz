"""Large-enterprise career portals whose apply flow sits behind account registration / SSO
(Accenture, Cognizant/Phenom, SAP/SuccessFactors, ServiceNow). Each logs in when matching
credentials are present in profile.json, then the generic filler handles the form. Marked
experimental because the account/SSO step may require email verification or a captcha this POC
cannot clear unattended — in that case the engine fills what renders and reports a login is needed.
"""

from typing import Any

from playwright.async_api import BrowserContext, Page

from app.base import ApplyAdapter, generic_login, site_credentials


class _LoginGated(ApplyAdapter):
    login_required = True
    experimental = True

    async def prepare(self, page: Page, ctx: BrowserContext, profile: dict[str, Any]) -> None:
        creds = site_credentials(profile, self.name)
        if creds:
            await generic_login(page, *creds)
            await page.wait_for_timeout(2500)


class AccentureAdapter(_LoginGated):
    name = "accenture"
    label = "Accenture Careers apply"
    apply_button_texts = ("apply", "apply now")
    note = "Accenture apply needs an account. Set credentials.accenture to sign in."


class CognizantAdapter(_LoginGated):
    name = "cognizant"
    label = "Cognizant Careers apply (Phenom)"
    apply_button_texts = ("apply", "apply now", "apply to job")
    note = "Phenom apply needs an account. Set credentials.cognizant to sign in."


class SAPAdapter(_LoginGated):
    name = "sap"
    label = "SAP Careers apply (SuccessFactors)"
    apply_button_texts = ("apply now", "apply")
    note = "SuccessFactors apply needs an account. Set credentials.sap to sign in."


class ServiceNowAdapter(_LoginGated):
    name = "servicenow"
    label = "ServiceNow Careers apply"
    apply_button_texts = ("apply", "apply now")
    note = "ServiceNow apply needs an account. Set credentials.servicenow to sign in."
