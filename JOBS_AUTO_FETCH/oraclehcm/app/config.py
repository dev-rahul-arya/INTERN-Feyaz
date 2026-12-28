"""Application settings, loaded from environment / .env.

One service covers every company whose careers site runs on Oracle Cloud HCM (the
"Candidate Experience" / recruiting module). Each company is reached by two coordinates:

  * host  — the Oracle Fusion pod, e.g. `eeho.fa.us2.oraclecloud.com`
  * site  — the career-site number, e.g. `CX_45001` or `CX_1`

Both are visible in a company's public careers URL:
  https://{host}/hcmUI/CandidateExperience/en/sites/{site}/jobs
and both are used by the public REST API this service calls.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal, NamedTuple

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Site(NamedTuple):
    host: str
    site: str
    label: str


# Alias (task-list id) -> Oracle pod host + career-site number.
# Discovered from each company's public CandidateExperience careers URL.
COMPANIES: dict[str, Site] = {
    "oracle":    Site("eeho.fa.us2.oraclecloud.com", "CX_45001", "Oracle Careers"),
    "akamai":    Site("fa-extu-saasfaprod1.fa.ocs.oraclecloud.com", "CX_1", "Akamai Careers"),
    "bny":       Site("eofe.fa.us2.oraclecloud.com", "CX_1001", "BNY Careers"),
    "emerson":   Site("hdjq.fa.us2.oraclecloud.com", "CX_1", "Emerson Careers"),
    "kpmgindia": Site("ejgk.fa.em2.oraclecloud.com", "CX_1", "KPMG India Careers"),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    default_company: str = "emerson"

    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    )
    request_timeout_s: float = Field(30, gt=0)

    # Oracle CE accepts large `limit` values; we page by offset until the full list is in memory.
    upstream_page_limit: int = Field(200, ge=1, le=500)
    # Safety cap on how many requisitions we pull per company (some pods have thousands).
    max_fetch: int = Field(5000, ge=1)

    # In-memory cache of a company's full requisition list (seconds); 0 disables.
    cache_ttl_s: int = Field(300, ge=0, description="0 disables the cache.")

    # Pagination
    default_page_size: int = Field(20, ge=1, le=200)
    max_page_size: int = Field(200, ge=1, le=1000)

    # Output dumps: only written when output_mode == "dev"; files older than the TTL are pruned.
    output_mode: Literal["dev", "prod"] = "dev"
    output_dir: Path = Path("output")
    output_ttl_minutes: int = Field(30, ge=1)

    log_level: str = "INFO"

    def resolve_company(self, alias: str | None) -> tuple[str, Site]:
        key = (alias or self.default_company).strip().lower()
        if key not in COMPANIES:
            known = ", ".join(sorted(COMPANIES))
            raise KeyError(f"Unknown company '{alias}'. Known: {known}.")
        return key, COMPANIES[key]


@lru_cache
def get_settings() -> Settings:
    return Settings()
