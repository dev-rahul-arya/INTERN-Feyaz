"""Request/response schemas for the API (JSON in, JSON out)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

PAGE_SIZES = (10, 25, 50)  # TCS only accepts these for resultsPerPage


class JobSearchRequest(BaseModel):
    """Filters for a job search. Sent as a JSON body to POST /get-jobs."""

    keywords: list[str] = Field(default_factory=list, examples=[["developer", "python"]],
                                description="Free-text search terms (titles, skills, roles).")
    locations: list[str] = Field(default_factory=list, examples=[["Bengaluru"]],
                                 description="City/location names to filter by.")
    domains: list[int] = Field(default_factory=list, examples=[[]],
                               description="Domain (function) ids; see GET /domains.")
    skills: list[str] = Field(default_factory=list, examples=[[]],
                              description="Skill names to filter by.")
    experience_levels: list[str] = Field(default_factory=list, examples=[[]],
                                          description="Experience-band codes (advanced; usually left empty).")
    include_regular: bool = Field(True, description="Include regular job openings.")
    include_walkin: bool = Field(True, description="Include walk-in openings.")
    sort: Literal["relevance", "date"] = "relevance"

    page: int = Field(1, ge=1, description="1-based page number to start from.")
    page_size: Literal[10, 25, 50] = Field(10, description="Results per page (TCS allows 10, 25 or 50).")
    max_pages: int = Field(1, ge=1,
                           description="How many consecutive pages to fetch and merge (capped by server).")


class Job(BaseModel):
    job_id: str = Field(description="Full id, e.g. '433231J' (J=regular) or '144724W' (W=walk-in).")
    title: str | None = None
    location: str | None = None
    domain: str | None = None
    min_experience_years: int | None = None
    max_experience_years: int | None = None
    skills: list[str] = Field(default_factory=list)
    walk_in: bool = False
    apply_by: datetime | None = None
    job_url: str = Field(description="Public page for this job on the TCS portal.")
    apply_url: str = Field(description="Where a candidate applies (same public page; apply needs login).")


class SearchResponse(BaseModel):
    request: JobSearchRequest
    total: int | None = Field(None, description="Total matching openings reported by TCS.")
    total_pages: int | None = None
    page: int = Field(description="First page included in this response (1-based).")
    pages_fetched: int
    next_page: int | None = Field(None, description="Pass as `page` to continue; null when exhausted.")
    source: Literal["live", "dev_cache"] = "live"
    fetched_at: datetime
    count: int = Field(description="Number of jobs in this response.")
    jobs: list[Job]
    output_file: str | None = Field(None, description="Path to the saved JSON dump (dev mode only).")


class JobDetail(BaseModel):
    job_id: str
    title: str | None = None
    location: str | None = None
    qualifications: str | None = None
    skills_detail: str | None = None
    experience: str | None = None
    role: str | None = None
    description: str | None = None
    country: str | None = None
    function_name: str | None = None
    apply_by: datetime | None = None
    walk_in: bool = False
    job_url: str
    apply_url: str
    raw: dict = Field(default_factory=dict, description="Full raw payload from TCS for anything not mapped above.")


class JobDetailResponse(BaseModel):
    job_id: str
    source: Literal["live"] = "live"
    fetched_at: datetime
    detail: JobDetail
