"""Application settings, loaded from environment / .env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Upstream (TCS iBegin)
    tcs_base_url: str = "https://ibegin.tcsapps.com/candidate/next"
    # Aliased to TCS_LANG so the OS `LANG` locale (e.g. en_IN.UTF-8) doesn't override it.
    lang: str = Field("en-IN", validation_alias=AliasChoices("TCS_LANG"))

    # Browser (Playwright)
    headless: bool = True
    # Leave empty to let Playwright use its cached Chromium. Set to a chrome binary to reuse an
    # already-installed browser (e.g. /usr/bin/google-chrome) and avoid any download.
    browser_executable_path: str = ""
    nav_timeout_s: float = Field(60, gt=0)
    request_timeout_s: float = Field(30, gt=0)

    # Pagination safety cap (how many pages one /get-jobs call may auto-fetch)
    max_pages_per_request: int = Field(10, ge=1, le=100)

    # Output dumps: only written when output_mode == "dev"; files older than the TTL are pruned.
    output_mode: Literal["dev", "prod"] = "dev"
    output_dir: Path = Path("output")
    output_ttl_minutes: int = Field(30, ge=1)

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
