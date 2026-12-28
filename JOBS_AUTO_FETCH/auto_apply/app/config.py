"""Application settings for the auto-apply engine, loaded from environment / .env.

The *applicant data* (name, email, resume, answers) lives in a separate JSON profile
(PROFILE_PATH, default ``profile.json``), not here — see app/profile.py. These settings only
control the browser and the service.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Browser (Playwright) ---
    headless: bool = True
    browser_executable_path: str = ""  # empty = Playwright's cached Chromium
    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    )
    locale: str = "en-US"
    nav_timeout_s: float = Field(45, gt=0, description="Page navigation timeout.")
    settle_ms: int = Field(4000, ge=0, description="Wait after load for the form to render.")
    action_delay_ms: int = Field(60, ge=0, description="Small human-ish pause between field fills.")
    request_timeout_s: float = Field(45, gt=0)

    # --- Applicant profile (the JSON that carries submission_status + applicant data) ---
    profile_path: Path = Path("profile.json")

    # --- Login sessions (cookies + tokens captured once, reused on every apply) ---
    # Saved per site as sessions/<site>.json (Playwright storage_state). Contains auth cookies,
    # so the folder is gitignored. When a session exists it is loaded into the apply context so
    # the run is already logged in — no re-login per request.
    sessions_dir: Path = Path("sessions")
    use_saved_session: bool = True

    # --- LLM answerer for custom screening questions not in profile.json (optional) ---
    # off (default) = never call an LLM. auto = groq if GROQ_API_KEY set, else ollama.
    llm_backend: Literal["off", "auto", "ollama", "groq"] = "off"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2"
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    llm_timeout_s: float = Field(30, gt=0)
    # Optional plain-text résumé for grounding (else derived from profile.resume_path if .txt/.pdf).
    resume_text_path: str = ""
    # Where POST /config/llm persists the submitted Groq key (so it survives a restart).
    env_file_path: str = ".env"

    # --- API auth ---
    # If set, protected endpoints (apply/login/config/sessions/profile) require this token via
    # the `X-API-Token` header or `Authorization: Bearer <token>`. Empty = open (local/dev).
    api_token: str = ""

    # --- Safety ---
    # Hard ceiling. Even if a profile/request asks to submit, real submission is only ever
    # performed when BOTH this is True AND the effective submission_status is True. Keeping this
    # False means the engine can *never* click a real Submit button (fill-only, always).
    allow_real_submit: bool = Field(
        False,
        description="Master switch. Real form submission requires this True AND submission_status True.",
    )

    # --- Screenshot of the completed (un-submitted) form, so you can eyeball the result. ---
    screenshot: bool = True
    screenshot_full_page: bool = True

    # Output dumps: only written when output_mode == "dev"; files older than the TTL are pruned.
    output_mode: Literal["dev", "prod"] = "dev"
    output_dir: Path = Path("output")
    output_ttl_minutes: int = Field(60, ge=1)

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def mask_secret(value: str) -> str:
    """Show only the last 4 chars of a secret, e.g. '…a1b2'. Empty stays empty."""
    if not value:
        return ""
    return "…" + value[-4:] if len(value) > 4 else "…"
