"""Request/response schemas for the Amazon Jobs API (JSON in, JSON out)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class JobSearchRequest(BaseModel):
    """Filters for a job search. Sent as a JSON body to POST /get-jobs."""

    keywords: list[str] = Field(default_factory=list, examples=[["engineer"]],
                                description="Terms matched against the job title (all must match).")
    categories: list[str] = Field(default_factory=list, examples=[[]],
                                  description="Job categories; see GET /categories.")
    locations: list[str] = Field(default_factory=list, examples=[["Bengaluru"]],
                                 description="Substring match against any of a job's locations.")
    teams: list[str] = Field(default_factory=list, examples=[[]],
                             description="Substring match against the team / business category.")
    remote: bool | None = Field(None, description="True = only virtual/remote roles.")

    page: int = Field(1, ge=1, description="1-based page number.")
    page_size: int = Field(20, ge=1, le=200, description="Results per page.")
    sort: Literal["default", "title", "category", "newest"] = "default"


class Job(BaseModel):
    job_id: str = Field(description="Amazon iCIMS job id, e.g. '10637640'.")
    title: str | None = None
    category: str | None = None
    team: str | None = None
    locations: list[str] = Field(default_factory=list)
    remote: bool = False
    posted_date: str | None = Field(None, description="As Amazon reports it, e.g. 'December 26, 2026'.")
    company_name: str | None = None
    apply_url: str = Field(description="Where a candidate applies.")
    job_url: str = Field(description="Public job page.")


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
    team: str | None = None
    locations: list[str] = Field(default_factory=list)
    remote: bool = False
    posted_date: str | None = None
    company_name: str | None = None
    apply_url: str
    job_url: str
    description: str | None = None
    basic_qualifications: str | None = None
    preferred_qualifications: str | None = None
    raw: dict = Field(default_factory=dict, description="Raw fields from the Amazon listing.")


class JobDetailResponse(BaseModel):
    job_id: str
    source: Literal["live", "cache"] = "live"
    fetched_at: datetime
    detail: JobDetail
