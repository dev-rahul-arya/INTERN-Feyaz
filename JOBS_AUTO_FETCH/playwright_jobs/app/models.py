"""Request/response schemas for the Playwright multi-site jobs API (JSON in, JSON out)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class JobSearchRequest(BaseModel):
    """Filters for a job search. Sent as a JSON body to POST /get-jobs."""

    site: str = Field(..., examples=["servicenow"],
                      description="Which career portal to search; see GET /sites.")

    keywords: list[str] = Field(default_factory=list, examples=[["engineer"]],
                                description="Terms matched against the job title (all must match).")
    locations: list[str] = Field(default_factory=list, examples=[["India"]],
                                 description="Substring match against any of a job's locations.")
    remote: bool | None = Field(None, description="True = only remote roles, False = only non-remote.")

    page: int = Field(1, ge=1, description="1-based page number.")
    page_size: int = Field(20, ge=1, le=200, description="Results per page.")
    sort: Literal["default", "title", "location"] = "default"


class Job(BaseModel):
    job_id: str = Field(description="Site-specific job id or slug.")
    title: str | None = None
    location: str | None = None
    category: str | None = None
    remote: bool = False
    posted_date: str | None = None
    apply_url: str = Field("", description="Where a candidate applies / the public job page.")
    job_url: str = Field("", description="Public job page.")
    site: str | None = None


class SearchResponse(BaseModel):
    request: JobSearchRequest
    site: str
    total: int = Field(description="Total jobs matching the filters (may be the harvested count).")
    total_pages: int
    page: int
    page_size: int
    next_page: int | None = Field(None, description="Pass as `page` to continue; null when exhausted.")
    source: Literal["live", "cache"] = "live"
    fetched_at: datetime
    count: int
    jobs: list[Job]
    notes: str | None = Field(None, description="Harvest notes (method used, caveats).")
    output_file: str | None = Field(None, description="Path to the saved JSON dump (dev mode only).")


class JobDetail(BaseModel):
    job_id: str
    title: str | None = None
    location: str | None = None
    category: str | None = None
    remote: bool = False
    posted_date: str | None = None
    apply_url: str = ""
    job_url: str = ""
    site: str | None = None
    description: str | None = None
    raw: dict = Field(default_factory=dict)


class JobDetailResponse(BaseModel):
    job_id: str
    site: str
    source: Literal["live", "cache"] = "live"
    fetched_at: datetime
    detail: JobDetail
