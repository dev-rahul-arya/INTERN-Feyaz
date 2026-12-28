"""Application settings, loaded from environment / .env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Amazon Jobs public JSON search endpoint. Each row already carries the full description,
    # so no per-job detail fetch is needed.
    amazon_search_url: str = "https://www.amazon.jobs/en/search.json"
    # Scope the cached corpus to a country so startup stays bounded (Amazon has >100k jobs global).
    # ISO-3166 alpha-3, e.g. IND (India), USA. Empty string = all countries (heavy).
    country: str = "IND"

    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    )
    request_timeout_s: float = Field(30, gt=0)

    # Amazon caps result_limit at 100; we page by offset until the country corpus is in memory.
    upstream_page_limit: int = Field(100, ge=1, le=100)
    max_fetch: int = Field(5000, ge=1, description="Safety cap on rows pulled per refresh.")

    # In-memory cache of the fetched corpus (seconds); 0 disables.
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
