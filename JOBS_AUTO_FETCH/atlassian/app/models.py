"""Request/response schemas for the Atlassian jobs API (JSON in, JSON out)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class JobSearchRequest(BaseModel):
    """Filters for a job search. Sent as a JSON body to POST /get-jobs."""

    keywords: list[str] = Field(default_factory=list, examples=[["engineer"]],
                                description="Terms matched against the job title (all must match).")
    categories: list[str] = Field(default_factory=list, examples=[["Engineering"]],
                                  description="Job categories; see GET /categories.")
    job_types: list[str] = Field(default_factory=list, examples=[[]],
                                 description="e.g. 'Full-Time'. Many roles have no type set.")
    locations: list[str] = Field(default_factory=list, examples=[["India"]],
                                 description="Substring match against any of a job's locations.")
    remote: bool | None = Field(None, description="True = only remote roles, False = only non-remote.")

    page: int = Field(1, ge=1, description="1-based page number.")
    page_size: int = Field(20, ge=1, le=200, description="Results per page.")
    sort: Literal["default", "title", "category"] = "default"


class Job(BaseModel):
    job_id: str = Field(description="Atlassian/iCIMS job id, e.g. '32555'.")
    title: str | None = None
    category: str | None = None
    job_type: str | None = None
    locations: list[str] = Field(default_factory=list)
    remote: bool = False
    apply_url: str = Field(description="Where a candidate applies (Atlassian/iCIMS).")
    job_url: str = Field(description="Public page for this job.")
    portal_id: str | None = None


class SearchResponse(BaseModel):
    request: JobSearchRequest
    total: int = Field(description="Total jobs matching the filters.")
    total_pages: int
    page: int
    page_size: int
    next_page: int | None = Field(None, description="Pass as `page` to continue; null when exhausted.")
    source: Literal["live", "cache"] = "live"
    fetched_at: datetime
    count: int = Field(description="Number of jobs in this response.")
    jobs: list[Job]
    output_file: str | None = Field(None, description="Path to the saved JSON dump (dev mode only).")


class JobDetail(BaseModel):
    job_id: str
    title: str | None = None
    category: str | None = None
    job_type: str | None = None
    locations: list[str] = Field(default_factory=list)
    remote: bool = False
    apply_url: str
    job_url: str
    portal_id: str | None = None
    description: str | None = Field(None, description="Full description (from iCIMS; null if unavailable).")
    raw: dict = Field(default_factory=dict, description="Raw fields from the Atlassian listing.")


class JobDetailResponse(BaseModel):
    job_id: str
    source: Literal["live", "cache"] = "live"
    fetched_at: datetime
    detail: JobDetail
