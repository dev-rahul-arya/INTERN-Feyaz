"""Application settings, loaded from environment / .env."""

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
    settle_ms: int = Field(6000, ge=0, description="Wait after load for the SPA to fetch/render.")
    request_timeout_s: float = Field(45, gt=0)

    # A site's harvested list is cached in memory for this long (seconds); 0 disables.
    cache_ttl_s: int = Field(300, ge=0, description="0 disables the cache.")
    # Warm this site on startup (empty = warm none; browser still launches lazily).
    warm_site: str = ""

    # Pagination (applied to the harvested/cached list)
    default_page_size: int = Field(20, ge=1, le=200)
    max_page_size: int = Field(200, ge=1, le=1000)

    # Output dumps: only written when output_mode == "dev"; files older than the TTL are pruned.
    output_mode: Literal["dev", "prod"] = "dev"
    output_dir: Path = Path("output")
    output_ttl_minutes: int = Field(30, ge=1)

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
