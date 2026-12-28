"""Browser lifecycle + the per-site apply adapter interface + the apply engine.

One Chromium instance is shared across sites. Each request gets its own fresh context (so logins
and cookies don't leak between runs) and is serialised behind a lock. A site *adapter* customises
three things on top of the generic filler:

  * ``prepare``            — dismiss cookie walls, log in (if the site needs an account).
  * ``reveal_form``        — click the "Apply" button so the form actually renders.
  * ``apply_button_texts`` / ``submit_button_texts`` — site-specific wording.

Everything else (scan the DOM, match fields to the profile, fill, gate the submit) is generic.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from playwright.async_api import (
    Browser,
    BrowserContext,
    Frame,
    Page,
    Playwright,
    async_playwright,
)

from app.answerer import Answerer, load_resume_text
from app.config import Settings
from app.filler import SUBMIT_HINTS, fill_form
from app.models import ApplyRequest, ApplyResult

log = logging.getLogger(__name__)

_STEALTH_JS = "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
_COOKIE_TEXTS = ("accept all", "accept cookies", "i accept", "accept", "agree", "got it", "allow all")


class ApplyError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


class ApplyAdapter:
    """Base adapter. A plain instance already works for any standard hosted apply form."""

    name: str = "generic"
    label: str = "Generic apply form"
    # Set True when the site needs an account/SSO that this POC cannot create unattended.
    experimental: bool = False
    login_required: bool = False
    note: str = ""
    # Known login page, used by POST /login when the request doesn't supply login_url.
    login_url: str = ""

    apply_button_texts: tuple[str, ...] = ("apply now", "apply for this job", "i'm interested",
                                           "apply to this job", "start application", "apply")
    submit_button_texts: tuple[str, ...] = SUBMIT_HINTS

    def resolve_apply_url(self, req: ApplyRequest) -> str:
        if not req.apply_url:
            raise ApplyError("apply_url is required.", 400)
        return req.apply_url

    async def prepare(self, page: Page, ctx: BrowserContext, profile: dict[str, Any]) -> None:
        """Hook: log in / dismiss site-specific walls. Default: nothing."""
        return None

    async def reveal_form(self, page: Page) -> bool:
        """Click the site's Apply button (if any) to render the form. Default: generic click.
        Returns True if something was clicked (so the engine waits for the form to render)."""
        return await click_by_text(page, self.apply_button_texts)


# ---- small DOM helpers -------------------------------------------------------------------------

async def click_by_text(page: Page, texts: tuple[str, ...], timeout_ms: int = 2500) -> bool:
    """Click the first visible button/link whose text contains one of `texts`. Best effort.

    Uses Playwright's role/text locators (not a hand-built CSS `:has-text('..')`) so texts that
    contain quotes — e.g. "I'm interested" — don't break the selector.
    """
    for t in texts:
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=t, exact=False)
                if await loc.count() and await loc.first.is_visible():
                    await loc.first.click(timeout=timeout_ms)
                    return True
            except Exception:  # noqa: BLE001, S110
                pass
        try:
            loc = page.get_by_text(t, exact=False)
            if await loc.count() and await loc.first.is_visible():
                await loc.first.click(timeout=timeout_ms)
                return True
        except Exception:  # noqa: BLE001, S110
            pass
    return False


async def generic_login(page: Page, username: str, password: str,
                        submit_texts: tuple[str, ...] = ("sign in", "log in", "login", "continue")) -> bool:
    """Best-effort form login: fill the first visible username/email + password fields, submit.
    Returns True if both fields were found and filled. Site adapters call this from prepare()."""
    user_sel = ("input[type=email]", "input[name*=email i]", "input[id*=email i]",
                "input[name*=user i]", "input[id*=user i]", "input[autocomplete=username]")
    pass_sel = ("input[type=password]", "input[name*=pass i]", "input[id*=pass i]")
    filled_user = filled_pass = False
    for sel in user_sel:
        try:
            loc = page.locator(sel)
            if await loc.count() and await loc.first.is_visible():
                await loc.first.fill(username)
                filled_user = True
                break
        except Exception:  # noqa: BLE001, S110
            pass
    for sel in pass_sel:
        try:
            loc = page.locator(sel)
            if await loc.count() and await loc.first.is_visible():
                await loc.first.fill(password)
                filled_pass = True
                break
        except Exception:  # noqa: BLE001, S110
            pass
    if filled_user and filled_pass:
        await click_by_text(page, submit_texts, timeout_ms=4000)
        return True
    return filled_user or filled_pass


def site_credentials(profile: dict[str, Any], site: str) -> tuple[str, str] | None:
    creds = (profile.get("credentials") or {}).get(site) or {}
    user = creds.get("username") or creds.get("email")
    pwd = creds.get("password")
    if user and pwd:
        return str(user), str(pwd)
    return None


async def dismiss_cookies(page: Page) -> None:
    try:
        ot = page.locator("#onetrust-accept-btn-handler")
        if await ot.count() and await ot.first.is_visible():
            await ot.first.click(timeout=2000)
            return
    except Exception:  # noqa: BLE001, S110
        pass
    await click_by_text(page, _COOKIE_TEXTS, timeout_ms=1500)


# ---- the engine --------------------------------------------------------------------------------

class ApplyEngine:
    def __init__(self, settings: Settings, registry: dict[str, ApplyAdapter]):
        self._s = settings
        self._registry = registry
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        self._pw = await async_playwright().start()
        kwargs: dict[str, Any] = {"headless": self._s.headless,
                                  "args": ["--disable-blink-features=AutomationControlled"]}
        if self._s.browser_executable_path:
            kwargs["executable_path"] = self._s.browser_executable_path
        self._browser = await self._pw.chromium.launch(**kwargs)

    async def stop(self) -> None:
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()

    def sites(self) -> list[dict]:
        return [{"site": a.name, "label": a.label, "experimental": a.experimental,
                 "login_required": a.login_required, "note": a.note or None}
                for a in sorted(self._registry.values(), key=lambda a: a.name)]

    def adapter(self, site: str) -> ApplyAdapter:
        a = self._registry.get((site or "").strip().lower())
        if a is None:
            known = ", ".join(sorted(self._registry))
            raise ApplyError(f"Unknown site '{site}'. Known: {known}.", 400)
        return a

    # ---- login sessions (cookies + tokens captured once, reused per apply) --------------------

    def _session_path(self, site: str) -> Path:
        return Path(self._s.sessions_dir) / f"{site}.json"

    def has_session(self, site: str) -> bool:
        return self._session_path(site).exists()

    def sessions(self) -> list[dict]:
        from datetime import datetime
        out = []
        for a in sorted(self._registry.values(), key=lambda a: a.name):
            p = self._session_path(a.name)
            out.append({"site": a.name, "has_session": p.exists(),
                        "saved_at": datetime.fromtimestamp(p.stat().st_mtime) if p.exists() else None})
        return out

    async def _new_context(self, site: str | None = None) -> tuple[BrowserContext, bool]:
        """New context; loads a saved login session for `site` when one exists. Returns
        (context, used_saved_session)."""
        assert self._browser is not None
        kwargs: dict[str, Any] = dict(
            user_agent=self._s.user_agent, locale=self._s.locale,
            accept_downloads=False, viewport={"width": 1366, "height": 950})
        used = False
        if site and self._s.use_saved_session and self._session_path(site).exists():
            kwargs["storage_state"] = str(self._session_path(site))
            used = True
        ctx = await self._browser.new_context(**kwargs)
        ctx.set_default_timeout(int(self._s.request_timeout_s * 1000))
        await ctx.add_init_script(_STEALTH_JS)
        return ctx, used

    async def login(self, site: str, profile: dict[str, Any], login_url: str | None,
                    headful: bool, manual_wait_s: int) -> dict:
        """Open the site's login page, fill credentials (credentials.<site> in the profile), allow
        an optional manual window for captcha/OTP, then SAVE the session (cookies + storage) to
        sessions/<site>.json for later /apply runs to reuse."""
        adapter = self.adapter(site)
        url = login_url or adapter.login_url
        if not url:
            raise ApplyError(
                f"No login_url for '{site}'. Pass login_url in the request (the site's sign-in page).",
                400)
        assert self._pw is not None
        # A headful login needs its own browser (the shared one launched with settings.headless).
        browser = await self._pw.chromium.launch(
            headless=not headful, args=["--disable-blink-features=AutomationControlled"])
        notes: list[str] = []
        try:
            ctx = await browser.new_context(user_agent=self._s.user_agent, locale=self._s.locale,
                                            viewport={"width": 1366, "height": 950})
            await ctx.add_init_script(_STEALTH_JS)
            page = await ctx.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded",
                                timeout=int(self._s.nav_timeout_s * 1000))
            except Exception as exc:  # noqa: BLE001
                notes.append(f"login page did not fully settle: {str(exc)[:100]}")
            await page.wait_for_timeout(self._s.settle_ms)
            await dismiss_cookies(page)

            creds = site_credentials(profile, site)
            submitted = False
            if creds:
                submitted = await generic_login(page, *creds)
                await page.wait_for_timeout(2500)
            else:
                notes.append("No credentials.%s in profile — fill the login by hand "
                             "(use headful + manual_wait_s)." % site)
            if manual_wait_s:
                notes.append(f"Waiting {manual_wait_s}s for manual login/captcha…")
                await page.wait_for_timeout(manual_wait_s * 1000)

            self._session_path(site).parent.mkdir(parents=True, exist_ok=True)
            state = await ctx.storage_state(path=str(self._session_path(site)))
            cookies = state.get("cookies", [])
            auth_like = any(
                any(k in (c.get("name", "").lower()) for k in ("session", "sid", "auth", "token", "jwt"))
                for c in cookies)
            return {
                "credentials_submitted": submitted,
                "cookies_saved": len(cookies),
                "authenticated_guess": auth_like,
                "session_file": str(self._session_path(site)),
                "notes": " | ".join(notes) or None,
            }
        finally:
            await browser.close()

    def _groq_key_for(self, profile: dict[str, Any]) -> str:
        """Resolve the Groq key: per-request profile override > credentials.groq > settings/.env."""
        creds = (profile.get("credentials") or {}).get("groq") or {}
        return (profile.get("groq_api_key") or creds.get("api_key") or self._s.groq_api_key or "")

    def _build_answerer(self, profile: dict[str, Any]) -> Answerer:
        s = self._s
        groq_key = self._groq_key_for(profile)
        backend = s.llm_backend
        # Providing a Groq key is itself the enable switch (default config ships with backend=off).
        if backend == "off" and groq_key:
            backend = "groq"
        resume_text = load_resume_text(profile, s.resume_text_path) if backend != "off" else ""
        return Answerer(
            backend, ollama_url=s.ollama_url, ollama_model=s.ollama_model,
            groq_api_key=groq_key, groq_model=s.groq_model,
            resume_text=resume_text, timeout_s=s.llm_timeout_s)

    # ---- runtime LLM configuration (set/persist the Groq key via the API) ---------------------

    def llm_status(self) -> dict:
        from app.config import mask_secret
        s = self._s
        key = s.groq_api_key
        backend = s.llm_backend if s.llm_backend != "off" or not key else "groq"
        return {"backend": backend, "groq_model": s.groq_model,
                "groq_key_set": bool(key), "groq_key_hint": mask_secret(key),
                "ollama_url": s.ollama_url, "ollama_model": s.ollama_model}

    def set_llm_config(self, *, groq_api_key: str | None = None, groq_model: str | None = None,
                       backend: str | None = None) -> dict:
        """Update the running LLM config and persist it to .env. Returns the masked status."""
        from app.envfile import upsert_env
        updates: dict[str, str] = {}
        if groq_api_key is not None:
            self._s.groq_api_key = groq_api_key
            updates["GROQ_API_KEY"] = groq_api_key
            if self._s.llm_backend == "off" and groq_api_key:
                self._s.llm_backend = "groq"
                updates["LLM_BACKEND"] = "groq"
        if groq_model:
            self._s.groq_model = groq_model
            updates["GROQ_MODEL"] = groq_model
        if backend:
            self._s.llm_backend = backend  # type: ignore[assignment]
            updates["LLM_BACKEND"] = backend
        if updates:
            upsert_env(self._s.env_file_path, updates)
        return self.llm_status()

    async def _pick_form_frame(self, page: Page) -> Page | Frame:
        """Choose the frame with the most fillable inputs (handles iframe-embedded forms)."""
        best: Page | Frame = page
        best_n = -1
        for fr in [page, *page.frames]:
            try:
                n = await fr.evaluate(
                    "() => document.querySelectorAll('input:not([type=hidden]), textarea, select').length")
            except Exception:  # noqa: BLE001
                continue
            if isinstance(n, int) and n > best_n:
                best_n, best = n, fr
        return best

    async def apply(self, req: ApplyRequest, profile: dict[str, Any], submission_status: bool) -> ApplyResult:
        adapter = self.adapter(req.site)
        url = adapter.resolve_apply_url(req)
        result = ApplyResult(site=adapter.name, apply_url=url,
                             submission_status=submission_status, reached_form=False)
        notes: list[str] = []
        if adapter.note:
            notes.append(adapter.note)

        async with self._lock:
            ctx, used_session = await self._new_context(adapter.name)
            result.used_saved_session = used_session
            if used_session:
                notes.append("loaded saved login session")
            page = await ctx.new_page()
            try:
                try:
                    await page.goto(url, wait_until="domcontentloaded",
                                    timeout=int(self._s.nav_timeout_s * 1000))
                except Exception as exc:  # noqa: BLE001
                    notes.append(f"navigation did not fully settle: {str(exc)[:100]}")
                await page.wait_for_timeout(self._s.settle_ms)

                await dismiss_cookies(page)
                try:
                    await adapter.prepare(page, ctx, profile)
                except Exception as exc:  # noqa: BLE001
                    notes.append(f"prepare() failed: {str(exc)[:100]}")

                try:
                    revealed = await adapter.reveal_form(page)
                    if revealed:
                        await page.wait_for_timeout(self._s.settle_ms)
                except Exception as exc:  # noqa: BLE001
                    notes.append(f"reveal_form() failed: {str(exc)[:100]}")

                frame = await self._pick_form_frame(page)
                answerer = self._build_answerer(profile)
                if answerer.enabled:
                    notes.append(f"LLM answerer on ({answerer.label}) for unmapped soft questions")
                report = await fill_form(frame, profile, answerer=answerer)

                result.filled = report["filled"]
                result.skipped = report["skipped"]
                result.missing_required = report["missing_required"]
                result.submit_button_found = report["submit_button_found"]
                result.reached_form = bool(report["filled"]) or report["submit_button_found"]

                if not result.reached_form:
                    notes.append("No fillable application form found — the page may need a login, "
                                 "or the form is behind an 'Apply' step this adapter didn't reach.")

                # ---- the submit gate ----
                can_submit = (submission_status and self._s.allow_real_submit
                              and report["submit_button_found"])
                if submission_status and not self._s.allow_real_submit:
                    notes.append("submission_status=true requested, but server ALLOW_REAL_SUBMIT is "
                                 "false → form filled, Submit NOT clicked (safe mode).")
                if can_submit:
                    await self._click_submit(page, adapter)
                    await page.wait_for_timeout(self._s.settle_ms)
                    result.submitted = True
                    result.final_url = page.url
                    result.confirmation = await self._read_confirmation(page)
                    notes.append("Submit clicked.")
                elif result.reached_form and self._s.screenshot:
                    result.screenshot_file = await self._screenshot(page, adapter.name)

                result.notes = " | ".join(notes) or None
                return result
            finally:
                await page.close()
                await ctx.close()

    async def _click_submit(self, page: Page, adapter: ApplyAdapter) -> None:
        if not await click_by_text(page, adapter.submit_button_texts, timeout_ms=5000):
            # last resort: a real submit input
            try:
                await page.locator("input[type=submit], button[type=submit]").first.click(timeout=5000)
            except Exception as exc:  # noqa: BLE001
                raise ApplyError(f"Submit button not clickable: {str(exc)[:100]}", 502) from exc

    async def _read_confirmation(self, page: Page) -> str | None:
        try:
            txt = await page.evaluate(
                "() => (document.body.innerText || '').replace(/\\s+/g,' ').slice(0, 300)")
            return txt or None
        except Exception:  # noqa: BLE001
            return None

    async def _screenshot(self, page: Page, site: str) -> str | None:
        try:
            out = Path(self._s.output_dir)
            out.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%dT%H%M%S_%f")
            path = out / f"{site}_{ts}.png"
            await page.screenshot(path=str(path), full_page=self._s.screenshot_full_page)
            return str(path)
        except Exception as exc:  # noqa: BLE001
            log.warning("Screenshot failed: %s", exc)
            return None
