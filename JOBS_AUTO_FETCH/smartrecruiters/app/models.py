"""Request/response schemas for the SmartRecruiters jobs API (JSON in, JSON out)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class JobSearchRequest(BaseModel):
    """Filters for a job search. Sent as a JSON body to POST /get-jobs."""

    company: str | None = Field(
        None, examples=["swiggy"],
        description="Which SmartRecruiters company to search; see GET /companies. "
                    "Omit to use the configured default.")

    keywords: list[str] = Field(default_factory=list, examples=[["engineer"]],
                                description="Terms matched against the job title (all must match).")
    functions: list[str] = Field(default_factory=list, examples=[[]],
                                 description="Job function labels, e.g. 'Engineering'; see GET /facets.")
    job_types: list[str] = Field(default_factory=list, examples=[[]],
                                 description="Employment type labels, e.g. 'Full-time'.")
    locations: list[str] = Field(default_factory=list, examples=[["India"]],
                                 description="Substring match against a job's full location.")
    remote: bool | None = Field(None, description="True = only remote roles, False = only non-remote.")

    page: int = Field(1, ge=1, description="1-based page number.")
    page_size: int = Field(20, ge=1, le=200, description="Results per page.")
    sort: Literal["default", "title", "function", "newest"] = "default"


class Job(BaseModel):
    job_id: str = Field(description="SmartRecruiters posting id.")
    title: str | None = None
    function: str | None = Field(None, description="Job function label.")
    job_type: str | None = Field(None, description="Employment type label.")
    locations: list[str] = Field(default_factory=list)
    remote: bool = False
    released_at: datetime | None = None
    ref_number: str | None = None
    apply_url: str = Field(description="Where a candidate applies (SmartRecruiters hosted page).")
    job_url: str = Field(description="Public posting page.")
    company: str | None = None


class SearchResponse(BaseModel):
    request: JobSearchRequest
    company: str = Field(description="Alias of the company that was searched.")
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
    function: str | None = None
    job_type: str | None = None
    locations: list[str] = Field(default_factory=list)
    remote: bool = False
    released_at: datetime | None = None
    ref_number: str | None = None
    apply_url: str
    job_url: str
    company: str | None = None
    description: str | None = Field(None, description="Full job description (HTML stripped to text).")
    raw: dict = Field(default_factory=dict, description="Raw posting fields from SmartRecruiters.")


class JobDetailResponse(BaseModel):
    job_id: str
    company: str
    source: Literal["live", "cache"] = "live"
    fetched_at: datetime
    detail: JobDetail
