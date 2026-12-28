"""SmartRecruiters apply form (jobs.smartrecruiters.com/{Company}/{id}).

SmartRecruiters hosts a uniform application form reached by clicking "I'm interested" / "Apply".
It usually does NOT require an account for the first step, which makes it the best end-to-end
fill-only test target. Serves arista / freshworks / ixigo / phonepe / swiggy / whatfix.
"""

import logging

from playwright.async_api import Page

from app.base import ApplyAdapter, click_by_text

log = logging.getLogger(__name__)

# The posting page's "I'm interested" button is a link to a separate application SPA:
#   https://jobs.smartrecruiters.com/oneclick-ui/company/{Company}/publication/{uuid}
_FIND_ONECLICK_JS = r"""
() => {
  const a = [...document.querySelectorAll('a[href]')].find(
    a => /jobs\.smartrecruiters\.com\/oneclick-ui/.test(a.href));
  return a ? a.href : null;
}
"""


class SmartRecruitersAdapter(ApplyAdapter):
    name = "smartrecruiters"
    label = "SmartRecruiters apply (arista/freshworks/ixigo/phonepe/swiggy/whatfix)"
    apply_button_texts = ("i'm interested", "apply", "apply now", "interested")
    submit_button_texts = ("submit application", "submit", "send application")
    note = "No login needed for the first step on most postings; good fill-only test target."

    async def reveal_form(self, page: Page) -> bool:
        """The application form is on a separate 'oneclick-ui' page linked from the posting. Follow
        that link directly (more reliable than clicking, which opens a share modal variant too)."""
        try:
            href = await page.evaluate(_FIND_ONECLICK_JS)
        except Exception:  # noqa: BLE001
            href = None
        if href:
            await page.goto(href, wait_until="domcontentloaded", timeout=45000)
            return True
        return await click_by_text(page, self.apply_button_texts)
