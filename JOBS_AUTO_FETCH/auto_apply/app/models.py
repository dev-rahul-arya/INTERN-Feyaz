"""Request/response schemas for the auto-apply API (JSON in, JSON out).

The headline flag is ``submission_status``:
  * ``false`` (default) — fill the application form all the way to the end, then STOP. The Submit
    button is located but never clicked. This is the safe default for testing.
  * ``true``            — also click Submit and report the site's response. Only ever honoured when
    the server-side master switch ALLOW_REAL_SUBMIT is also on (see config.Settings).
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class ApplyRequest(BaseModel):
    """Drive one application. Sent as a JSON body to POST /apply."""

    site: str = Field(..., examples=["smartrecruiters"],
                      description="Which career portal / ATS the apply page belongs to; see GET /sites.")
    apply_url: str = Field(..., examples=["https://jobs.smartrecruiters.com/Company/123-role"],
                           description="The job's application URL (from the scrapers' get-jobs/get-details).")

    # Override any field from profile.json for this one request (e.g. a different email, resume,
    # or per-site credentials). Merged on top of the stored profile.
    profile: dict[str, Any] = Field(
        default_factory=dict,
        description="Per-request overrides merged onto profile.json (applicant fields / credentials).",
    )

    # The headline flag. null = fall back to profile.json's submission_status (which defaults to false).
    submission_status: bool | None = Field(
        None,
        description="true = also click Submit (only if server ALLOW_REAL_SUBMIT); "
                    "false/null = fill to the end but do NOT submit.",
    )


class LLMConfigRequest(BaseModel):
    """Set / update the LLM backend. 'Add your own Groq API key' — it is stored in .env and used
    immediately. Sent to POST /config/llm."""

    groq_api_key: str | None = Field(
        None, examples=["gsk_..."],
        description="Your Groq API key. Persisted to .env (gitignored) and used right away; "
                    "providing it enables the LLM answerer.")
    groq_model: str | None = Field(None, examples=["llama-3.3-70b-versatile"])
    backend: Literal["off", "auto", "ollama", "groq"] | None = Field(
        None, description="Force a backend. Usually unnecessary — a key enables Groq on its own.")


class LLMConfigResponse(BaseModel):
    backend: str
    groq_model: str
    groq_key_set: bool = Field(description="Whether a Groq key is configured.")
    groq_key_hint: str = Field(description="Masked key (last 4 chars only).")
    ollama_url: str
    ollama_model: str


class LoginRequest(BaseModel):
    """Establish and SAVE a login session for a site, so later /apply runs are already authenticated.
    Sent to POST /login."""

    site: str = Field(..., examples=["tcs"], description="Which portal to log in to; see GET /sites.")
    login_url: str | None = Field(
        None, examples=["https://ibegin.tcsapps.com/candidate/login"],
        description="The site's login page. Falls back to the adapter's known login URL if set.")
    headful: bool = Field(
        False, description="Open a visible browser so you can clear a captcha / 2FA by hand, then "
                           "the session is saved. (Requires a desktop / X display on the server.)")
    manual_wait_s: int = Field(
        0, ge=0, le=600,
        description="After auto-filling credentials, wait this many seconds for you to finish login "
                    "manually (captcha/OTP) before the session is captured.")
    profile: dict[str, Any] = Field(
        default_factory=dict,
        description="Per-request overrides (e.g. credentials.<site>) merged onto profile.json.")


class LoginResult(BaseModel):
    site: str
    credentials_submitted: bool = Field(description="Whether username/password were found and filled.")
    cookies_saved: int = Field(description="Number of cookies captured into the session.")
    authenticated_guess: bool = Field(description="Heuristic: a session/auth cookie appears present.")
    session_file: str | None = None
    notes: str | None = None


class LoginResponse(BaseModel):
    request: LoginRequest
    fetched_at: datetime
    result: LoginResult


class SessionInfo(BaseModel):
    site: str
    has_session: bool
    saved_at: datetime | None = None


class FilledField(BaseModel):
    selector_hint: str = Field(description="What the field looked like (label / name / placeholder).")
    profile_key: str = Field(description="Which profile field was used.")
    kind: str = Field(description="text | textarea | select | file | checkbox.")
    value: str = Field(description="What was entered (file name / option / value / 'checked').")


class SkippedField(BaseModel):
    selector_hint: str
    reason: str


class ApplyResult(BaseModel):
    site: str
    apply_url: str
    # The effective flag actually used, after request -> profile -> default resolution.
    submission_status: bool
    # Did we actually click Submit? (submission_status AND server master switch AND a button existed.)
    submitted: bool = False

    used_saved_session: bool = Field(False, description="Whether a saved login session was loaded.")
    reached_form: bool = Field(description="Whether a fillable application form was found.")
    filled: list[FilledField] = Field(default_factory=list)
    skipped: list[SkippedField] = Field(default_factory=list)
    missing_required: list[str] = Field(default_factory=list,
                                         description="Required fields left empty (no profile value).")
    submit_button_found: bool = False
    confirmation: str | None = Field(None, description="Confirmation text / final URL after a real submit.")
    final_url: str | None = None
    screenshot_file: str | None = Field(None, description="Screenshot of the completed form (fill-only).")
    notes: str | None = None


class ApplyResponse(BaseModel):
    request: ApplyRequest
    source: Literal["live"] = "live"
    fetched_at: datetime
    result: ApplyResult
    output_file: str | None = Field(None, description="Path to the saved JSON dump (dev mode only).")
