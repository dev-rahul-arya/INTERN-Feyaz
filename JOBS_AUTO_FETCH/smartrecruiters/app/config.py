"""Application settings, loaded from environment / .env.

One service covers every company whose careers site runs on SmartRecruiters. Each company is reached
by its SmartRecruiters *identifier*; this folder exposes a handful of them under short aliases that
match the task list (arista, freshworks, ixigo, phonepe, swiggy, whatfix).
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Alias (task-list id) -> SmartRecruiters company identifier used in the public API path.
COMPANIES: dict[str, str] = {
    "arista": "AristaNetworks",
    "freshworks": "Freshworks",
    "ixigo": "ixigo",
    "phonepe": "PhonePeLimited",
    "swiggy": "swiggy",
    "whatfix": "Whatfix",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # SmartRecruiters public Posting API. {company} is the identifier from COMPANIES.
    smartrecruiters_api_base: str = "https://api.smartrecruiters.com/v1/companies"
    default_company: str = "swiggy"

    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    )
    request_timeout_s: float = Field(30, gt=0)

    # SmartRecruiters caps `limit` at 100 per request; we page under the hood to satisfy larger asks.
    upstream_page_limit: int = Field(100, ge=1, le=100)

    # In-memory cache of a company's full posting list (seconds); 0 disables.
    cache_ttl_s: int = Field(300, ge=0, description="0 disables the cache.")

    # Pagination
    default_page_size: int = Field(20, ge=1, le=200)
    max_page_size: int = Field(200, ge=1, le=1000)

    # Output dumps: only written when output_mode == "dev"; files older than the TTL are pruned.
    output_mode: Literal["dev", "prod"] = "dev"
    output_dir: Path = Path("output")
    output_ttl_minutes: int = Field(30, ge=1)

    log_level: str = "INFO"

    def resolve_company(self, alias: str | None) -> tuple[str, str]:
        """Return (alias, SmartRecruiters identifier). Falls back to the default company."""
        key = (alias or self.default_company).strip().lower()
        if key not in COMPANIES:
            known = ", ".join(sorted(COMPANIES))
            raise KeyError(f"Unknown company '{alias}'. Known: {known}.")
        return key, COMPANIES[key]


@lru_cache
def get_settings() -> Settings:
    return Settings()
