"""Application settings, loaded from environment / .env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Upstream (Atlassian careers). The all-jobs page embeds the full job list as JSON.
    atlassian_url: str = "https://www.atlassian.com/company/careers/all-jobs"
    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    )
    request_timeout_s: float = Field(30, gt=0)

    # The page is ~1.8 MB; cache the parsed jobs in memory so repeated searches don't re-download it.
    cache_ttl_s: int = Field(300, ge=0, description="0 disables the cache.")

    # Pagination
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
