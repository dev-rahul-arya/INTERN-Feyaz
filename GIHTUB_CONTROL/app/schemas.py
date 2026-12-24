"""Request / response schemas (JSON in, JSON out).

Every response uses the same envelope:
    {"status": "success", "last_run_time": "...", "endpoint": "GET /repos",
     "rate_limit": {...}, "data": {...}}
Errors use the same shape with "status": "error" and an "error" object.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import AliasPath, BaseModel, ConfigDict, Field, model_validator

T = TypeVar("T")


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class GitHubModel(BaseModel):
    """Built straight from GitHub JSON: unknown keys are ignored, nested keys use AliasPath."""
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class RequestModel(BaseModel):
    """Request bodies reject unknown keys so typos are reported instead of silently ignored."""
    model_config = ConfigDict(extra="forbid")


class UpdateModel(RequestModel):
    """Partial-update body: at least one field must be provided."""

    @model_validator(mode="after")
    def _at_least_one(self):
        if not self.model_dump(exclude_unset=True):
            raise ValueError("Provide at least one field to update")
        return self

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


# --------------------------------------------------------------------------- #
# Envelope
# --------------------------------------------------------------------------- #
class RateLimitInfo(BaseModel):
    resource: str | None = None
    limit: int | None = None
    remaining: int | None = None
    used: int | None = None
    reset_at: str | None = None


class APIResponse(BaseModel, Generic[T]):
    status: Literal["success"] = "success"
    last_run_time: str = Field(default_factory=now_str)
    endpoint: str
    rate_limit: RateLimitInfo | None = Field(None, description="GitHub quota after this call")
    data: T


class ErrorDetail(BaseModel):
    code: int
    message: str
    details: Any = None
    documentation_url: str | None = None


class ErrorResponse(BaseModel):
    status: Literal["error"] = "error"
    last_run_time: str = Field(default_factory=now_str)
    endpoint: str | None = None
    error: ErrorDetail


class Page(BaseModel, Generic[T]):
    count: int = Field(description="Items in this response")
    page: int
    per_page: int
    next_page: int | None = Field(None, description="Pass as `page` to continue; null when exhausted")
    total_count: int | None = Field(None, description="Total reported by GitHub (when available)")
    items: list[T]


class PageParams(RequestModel):
    page: int = Field(1, ge=1, description="1-based page number")
    per_page: int = Field(30, ge=1, le=100, description="Items per page (max 100)")
    fetch_all: bool = Field(False, description="Follow every page and return all items (ignores `page`)")


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #
class PATLoginRequest(RequestModel):
    token: str = Field(..., min_length=20, examples=["ghp_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"],
                       description="Classic Personal Access Token with scopes repo, user, workflow, read:org, gist")


class LogoutRequest(RequestModel):
    forget_github_token: bool = Field(False, description="Also delete the stored (encrypted) GitHub token")


class UserInfo(BaseModel):
    id: int
    github_id: int
    login: str
    name: str | None = None
    avatar_url: str | None = None
    auth_method: str = Field(description="'oauth' or 'pat'")
    scopes: list[str] = []
    created_at: datetime | None = None
    last_login_at: datetime | None = None


class SessionToken(BaseModel):
    access_token: str = Field(description="Session JWT for this API (NOT the GitHub token). "
                                          "Use it as `Authorization: Bearer <token>`.")
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    expires_in: int = Field(description="Seconds until expiry")
    user: UserInfo
    missing_scopes: list[str] = Field([], description="Recommended scopes the GitHub token does not have")


class LogoutResult(BaseModel):
    logged_out: bool = True
    github_token_forgotten: bool = False


# --------------------------------------------------------------------------- #
# Profile
# --------------------------------------------------------------------------- #
class GitHubUser(GitHubModel):
    id: int
    login: str
    name: str | None = None
    bio: str | None = None
    company: str | None = None
    blog: str | None = None
    location: str | None = None
    email: str | None = None
    hireable: bool | None = None
    twitter_username: str | None = None
    avatar_url: str | None = None
    html_url: str | None = None
    public_repos: int | None = None
    total_private_repos: int | None = None
    owned_private_repos: int | None = None
    public_gists: int | None = None
    private_gists: int | None = None
    followers: int | None = None
    following: int | None = None
    created_at: str | None = None
    updated_at: str | None = None


class Organization(GitHubModel):
    id: int
    login: str
    description: str | None = None
    avatar_url: str | None = None


class ActivityEvent(GitHubModel):
    id: str
    type: str | None = None
    repo: str | None = Field(None, validation_alias=AliasPath("repo", "name"))
    created_at: str | None = None
    summary: str | None = None


class ProfileStatus(BaseModel):
    emoji: str | None = None
    message: str | None = None
    busy: bool = False
    expires_at: str | None = None


class PinnedRepository(BaseModel):
    name_with_owner: str
    description: str | None = None
    url: str
    stars: int = 0
    forks: int = 0
    language: str | None = None


class ContributionDay(BaseModel):
    date: str
    count: int
    color: str | None = None


class ContributionSummary(BaseModel):
    total_contributions: int = 0
    commits: int = 0
    issues: int = 0
    pull_requests: int = 0
    reviews: int = 0
    repositories_created: int = 0
    private_contributions: int = 0
    calendar: list[ContributionDay] | None = Field(None, description="Daily counts (when include_calendar=true)")


class ProfileQuery(RequestModel):
    include_orgs: bool = Field(True, description="Include organizations")
    include_events: bool = Field(True, description="Include recent public/private activity")
    events_limit: int = Field(20, ge=1, le=100, description="How many recent events to return")
    include_graphql: bool = Field(True, description="Include status, pinned repos & contribution summary")
    include_calendar: bool = Field(False, description="Include the day-by-day contribution calendar")


class Profile(BaseModel):
    user: GitHubUser
    organizations: list[Organization] | None = None
    recent_activity: list[ActivityEvent] | None = None
    status: ProfileStatus | None = None
    pinned_repositories: list[PinnedRepository] | None = None
    contributions: ContributionSummary | None = None
    graphql_error: str | None = Field(None, description="Set if the GraphQL part failed (rest still returned)")


class ProfileUpdateRequest(UpdateModel):
    name: str | None = Field(None, examples=["Rahul Arya"])
    bio: str | None = Field(None, max_length=160, description="Profile description (max 160 chars)",
                            examples=["Backend developer | Python & FastAPI"])
    blog: str | None = Field(None, description="Website URL", examples=["https://example.com"])
    company: str | None = Field(None, examples=["@DSEU"])
    location: str | None = Field(None, examples=["New Delhi, India"])
    hireable: bool | None = Field(None, examples=[True])
    twitter_username: str | None = Field(None, examples=[None])

    model_config = ConfigDict(extra="forbid", json_schema_extra={"example": {
        "name": "Rahul Arya", "bio": "Backend developer | Python & FastAPI",
        "location": "New Delhi, India", "blog": "https://example.com"}})


class ProfileReadme(BaseModel):
    repository: str
    repo_exists: bool
    readme_exists: bool
    visible_on_profile: bool = Field(description="The README shows on your profile only if the repo is public")
    path: str = "README.md"
    sha: str | None = None
    content: str | None = None
    html_url: str | None = None
    note: str | None = None


class ReadmeUpdateRequest(RequestModel):
    content: str = Field(..., description="Full Markdown content of the profile README",
                         examples=["# Hi, I'm Rahul 👋\n\n- 🔭 Working on a GitHub connector\n- 🌱 Learning FastAPI\n"])
    message: str = Field("Update profile README", description="Commit message")
    create_repo_if_missing: bool = Field(True, description="Create the public <username>/<username> repo if needed")
    branch: str | None = Field(None, description="Branch to commit to (default: repo default branch)")


class ReadmeUpdateResult(BaseModel):
    repository: str
    repo_created: bool
    readme_created: bool
    commit_sha: str
    html_url: str | None = None
    visible_on_profile: bool
    note: str | None = None


# --------------------------------------------------------------------------- #
# Repositories & contents
# --------------------------------------------------------------------------- #
class Repository(GitHubModel):
    id: int
    name: str
    full_name: str
    owner: str = Field(validation_alias=AliasPath("owner", "login"))
    private: bool
    visibility: str | None = None
    description: str | None = None
    homepage: str | None = None
    html_url: str
    clone_url: str | None = None
    default_branch: str | None = None
    language: str | None = None
    topics: list[str] = []
    fork: bool = False
    archived: bool = False
    stargazers_count: int = 0
    forks_count: int = 0
    open_issues_count: int = 0
    created_at: str | None = None
    updated_at: str | None = None
    pushed_at: str | None = None
    permissions: dict[str, bool] | None = Field(None, description="Your permissions on this repo")


class RepoListQuery(PageParams):
    affiliation: str = Field("owner,collaborator,organization_member",
                             description="Comma list of owner, collaborator, organization_member")
    visibility: Literal["all", "public", "private"] = "all"
    sort: Literal["created", "updated", "pushed", "full_name"] = "pushed"
    direction: Literal["asc", "desc"] | None = None


class RepoUpdateRequest(UpdateModel):
    name: str | None = Field(None, description="New repository name (title)", examples=["my-renamed-repo"])
    description: str | None = Field(None, examples=["A FastAPI GitHub connector"])
    homepage: str | None = Field(None, examples=["https://example.com"])
    visibility: Literal["public", "private"] | None = None
    default_branch: str | None = None
    archived: bool | None = None
    has_issues: bool | None = None
    has_wiki: bool | None = None
    has_projects: bool | None = None

    model_config = ConfigDict(extra="forbid", json_schema_extra={"example": {
        "description": "A FastAPI GitHub connector", "homepage": "https://example.com", "visibility": "private"}})

    def github_body(self) -> dict[str, Any]:
        body = self.changes()
        if "visibility" in body:
            body["private"] = body.pop("visibility") == "private"
        return body


class TopicsRequest(RequestModel):
    names: list[str] = Field(..., max_length=20, examples=[["fastapi", "github-api", "python"]],
                             description="Full topic list (replaces existing). Lowercase, letters/numbers/hyphens.")


class Topics(BaseModel):
    names: list[str]


class ContentQuery(RequestModel):
    path: str = Field("", description="File or directory path; empty = repository root", examples=["README.md"])
    ref: str | None = Field(None, description="Branch, tag or commit SHA (default: default branch)")


class ContentEntry(GitHubModel):
    name: str
    path: str
    type: str
    size: int = 0
    sha: str
    html_url: str | None = None
    download_url: str | None = None


class ContentResult(BaseModel):
    type: Literal["file", "dir", "symlink", "submodule"]
    path: str
    name: str | None = None
    sha: str | None = None
    size: int | None = None
    encoding: Literal["utf-8", "base64"] | None = Field(None, description="How `content` is encoded (files)")
    content: str | None = None
    html_url: str | None = None
    download_url: str | None = None
    entries: list[ContentEntry] | None = Field(None, description="Directory listing (dirs)")


class FileWriteRequest(RequestModel):
    path: str = Field(..., examples=["docs/notes.md"], description="Path of the file inside the repo")
    content: str = Field(..., examples=["# Notes\n\nCreated via GitHub Connector.\n"])
    encoding: Literal["utf-8", "base64"] = Field("utf-8", description="Use base64 for binary files")
    message: str | None = Field(None, description="Commit message (default: 'Add/Update <path>')")
    branch: str | None = Field(None, description="Target branch (default: default branch)")
    sha: str | None = Field(None, description="Current blob SHA when updating; looked up automatically if omitted")


class FileDeleteRequest(RequestModel):
    path: str = Field(..., examples=["docs/notes.md"])
    message: str | None = Field(None, description="Commit message (default: 'Delete <path>')")
    branch: str | None = None
    sha: str | None = Field(None, description="Blob SHA; looked up automatically if omitted")


class FileCommitResult(BaseModel):
    action: Literal["created", "updated", "deleted"]
    path: str
    branch: str | None = None
    commit_sha: str
    commit_url: str | None = None
    content_sha: str | None = None
    html_url: str | None = None


class Branch(GitHubModel):
    name: str
    sha: str = Field(validation_alias=AliasPath("commit", "sha"))
    protected: bool = False


class BranchCreateRequest(RequestModel):
    name: str = Field(..., examples=["feature/new-endpoint"])
    from_branch: str | None = Field(None, description="Source branch (default: default branch)")


class BranchCreated(BaseModel):
    name: str
    sha: str
    from_branch: str


# --------------------------------------------------------------------------- #
# GitHub Actions
# --------------------------------------------------------------------------- #
class Workflow(GitHubModel):
    id: int
    name: str
    path: str
    state: str
    html_url: str | None = None
    badge_url: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class WorkflowListQuery(PageParams):
    pass


class DispatchRequest(RequestModel):
    workflow_id: int | str = Field(..., description="Workflow file name (e.g. 'ci.yml') or numeric id",
                                   examples=["ci.yml"])
    ref: str | None = Field(None, description="Branch or tag to run on (default: repo default branch)",
                            examples=["main"])
    inputs: dict[str, Any] = Field(default_factory=dict, description="workflow_dispatch inputs (max 25)",
                                   examples=[{"environment": "staging", "debug": "false"}])


class DispatchResult(BaseModel):
    dispatched: bool = True
    workflow_id: int | str
    ref: str
    inputs: dict[str, Any]
    workflow_run_id: int | None = Field(None, description="Run id, when GitHub returns it")
    run_url: str | None = None
    html_url: str | None = None
    note: str


class RunListQuery(PageParams):
    workflow_id: int | str | None = Field(None, description="Only runs of this workflow (file name or id)")
    branch: str | None = None
    event: str | None = Field(None, examples=["push"], description="push, pull_request, workflow_dispatch, ...")
    status: Literal["queued", "in_progress", "completed", "success", "failure", "cancelled",
                    "skipped", "timed_out", "action_required", "waiting", "pending", "requested"] | None = None
    actor: str | None = None
    head_sha: str | None = None
    created: str | None = Field(None, description="Date filter, e.g. '>=2026-12-01'")


class WorkflowRun(GitHubModel):
    id: int
    name: str | None = None
    display_title: str | None = None
    run_number: int | None = None
    run_attempt: int | None = None
    event: str | None = None
    status: str | None = None
    conclusion: str | None = None
    workflow_id: int | None = None
    head_branch: str | None = None
    head_sha: str | None = None
    actor: str | None = Field(None, validation_alias=AliasPath("actor", "login"))
    html_url: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    run_started_at: str | None = None


class RunActionRequest(RequestModel):
    action: Literal["cancel", "force_cancel", "rerun", "rerun_failed"] = Field(
        "rerun", description="cancel, force_cancel, rerun (all jobs) or rerun_failed (failed jobs only)")
    enable_debug_logging: bool = Field(False, description="For reruns: enable step debug logging")


class RerunRequest(RequestModel):
    enable_debug_logging: bool = Field(False, description="Enable step debug logging for the re-run")


class RunActionResult(BaseModel):
    run_id: int
    action: str
    accepted: bool = True
    message: str


class JobStep(GitHubModel):
    number: int
    name: str
    status: str | None = None
    conclusion: str | None = None
    started_at: str | None = None
    completed_at: str | None = None


class WorkflowJob(GitHubModel):
    id: int
    run_id: int | None = None
    name: str
    status: str | None = None
    conclusion: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    runner_name: str | None = None
    html_url: str | None = None
    steps: list[JobStep] = []


class JobListQuery(PageParams):
    filter: Literal["latest", "all"] = Field("latest", description="latest attempt only, or all attempts")


class RunLogsLink(BaseModel):
    run_id: int
    download_url: str = Field(description="Short-lived (about 1 minute) URL of the zip archive")


class JobLogs(BaseModel):
    job_id: int
    total_lines: int
    returned_lines: int
    truncated: bool
    log: str


# --------------------------------------------------------------------------- #
# Issues, pull requests, releases
# --------------------------------------------------------------------------- #
class Label(GitHubModel):
    name: str
    color: str | None = None


class Issue(GitHubModel):
    number: int
    title: str
    state: str
    user: str | None = Field(None, validation_alias=AliasPath("user", "login"))
    labels: list[Label] = []
    comments: int = 0
    body: str | None = None
    html_url: str
    created_at: str | None = None
    updated_at: str | None = None


class IssueListQuery(PageParams):
    state: Literal["open", "closed", "all"] = "open"
    labels: str | None = Field(None, description="Comma-separated label names")
    assignee: str | None = None


class IssueCreateRequest(RequestModel):
    title: str = Field(..., examples=["Bug: crash on start"])
    body: str = Field("", examples=["Steps to reproduce..."])
    labels: list[str] = Field(default_factory=list, examples=[["bug"]])
    assignees: list[str] = Field(default_factory=list)


class PullRequest(GitHubModel):
    number: int
    title: str
    state: str
    draft: bool = False
    user: str | None = Field(None, validation_alias=AliasPath("user", "login"))
    head: str = Field(validation_alias=AliasPath("head", "ref"))
    base: str = Field(validation_alias=AliasPath("base", "ref"))
    merged_at: str | None = None
    html_url: str
    created_at: str | None = None
    updated_at: str | None = None


class PullListQuery(PageParams):
    state: Literal["open", "closed", "all"] = "open"
    base: str | None = None
    head: str | None = Field(None, description="user:branch")


class PullCreateRequest(RequestModel):
    title: str = Field(..., examples=["Add notes endpoint"])
    head: str = Field(..., description="Source branch (or user:branch for forks)", examples=["feature/new-endpoint"])
    base: str | None = Field(None, description="Target branch (default: default branch)")
    body: str = ""
    draft: bool = False


class MergeRequest(RequestModel):
    merge_method: Literal["merge", "squash", "rebase"] = "merge"
    commit_title: str | None = None
    commit_message: str | None = None


class MergeResult(GitHubModel):
    merged: bool
    sha: str | None = None
    message: str


class Release(GitHubModel):
    id: int
    tag_name: str
    name: str | None = None
    draft: bool = False
    prerelease: bool = False
    html_url: str
    published_at: str | None = None


class ReleaseCreateRequest(RequestModel):
    tag_name: str = Field(..., examples=["v1.0.0"])
    name: str | None = None
    body: str | None = None
    target_commitish: str | None = Field(None, description="Branch or commit to tag (default: default branch)")
    draft: bool = False
    prerelease: bool = False
    generate_release_notes: bool = False
