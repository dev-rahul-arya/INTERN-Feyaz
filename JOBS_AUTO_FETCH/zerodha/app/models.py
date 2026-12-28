"""Request/response schemas for the Zerodha jobs API (JSON in, JSON out)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class JobSearchRequest(BaseModel):
    """Filters for a job search. Sent as a JSON body to POST /get-jobs."""

    keywords: list[str] = Field(default_factory=list, examples=[["manager"]],
                                description="Terms matched against the job title (all must match).")
    locations: list[str] = Field(default_factory=list, examples=[["Bangalore"]],
                                 description="Substring match against the job's location.")
    location_types: list[str] = Field(default_factory=list, examples=[[]],
                                       description="e.g. 'Onsite', 'Remote', 'Hybrid'.")
    remote: bool | None = Field(None, description="True = only remote roles, False = only non-remote.")

    page: int = Field(1, ge=1, description="1-based page number.")
    page_size: int = Field(20, ge=1, le=200, description="Results per page.")
    sort: Literal["default", "title"] = "default"


class Job(BaseModel):
    job_id: str = Field(description="Zerodha job slug, e.g. 'legal-manager-peakst8'.")
    title: str | None = None
    location: str | None = None
    location_type: str | None = None
    remote: bool = False
    apply_url: str = Field(description="Zerodha careers site (SPA; apply via the listing).")
    job_url: str = Field(description="Zerodha careers site.")


class SearchResponse(BaseModel):
    request: JobSearchRequest
    total: int
    total_pages: int
    page: int
    page_size: int
    next_page: int | None = Field(None, description="Pass as `page` to continue; null when exhausted.")
    source: Literal["live", "cache"] = "live"
    fetched_at: datetime
    count: int
    jobs: list[Job]
    output_file: str | None = Field(None, description="Path to the saved JSON dump (dev mode only).")


class JobDetail(BaseModel):
    job_id: str
    title: str | None = None
    location: str | None = None
    location_type: str | None = None
    remote: bool = False
    apply_url: str
    job_url: str
    description: str | None = Field(None, description="Full job description (HTML stripped to text).")
    raw: dict = Field(default_factory=dict)


class JobDetailResponse(BaseModel):
    job_id: str
    source: Literal["live", "cache"] = "live"
    fetched_at: datetime
    detail: JobDetail
