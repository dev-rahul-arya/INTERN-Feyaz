"""Issues, pull requests and releases (already available in ghctl.py, exposed here as routes)."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Path, Query

from app.deps import GitHubContext, get_github
from app.routers.common import ERRORS, Owner, Repo
from app.routers.repos import page_of
from app.schemas import (APIResponse, Issue, IssueCreateRequest, IssueListQuery, MergeRequest, MergeResult, Page,
                         PageParams, PullCreateRequest, PullListQuery, PullRequest, Release, ReleaseCreateRequest)

router = APIRouter(prefix="/repos/{owner}/{repo}", responses=ERRORS)
Number = Annotated[int, Path(ge=1, description="Pull request number")]


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


@router.get("/issues", tags=["Issues"], response_model=APIResponse[Page[Issue]], summary="List issues",
            description="Pull requests are filtered out (GitHub's issues API mixes them in).")
async def list_issues(owner: Owner, repo: Repo, q: Annotated[IssueListQuery, Query()],
                      ctx: GitHubContext = Depends(get_github)):
    result = await ctx.gh.paginate(f"/repos/{owner}/{repo}/issues",
                                   {"state": q.state, "labels": q.labels, "assignee": q.assignee},
                                   page=q.page, per_page=q.per_page, fetch_all=q.fetch_all)
    result.items = [i for i in result.items if "pull_request" not in i]
    return ctx.ok(page_of(Issue, result))


@router.post("/issues", tags=["Issues"], response_model=APIResponse[Issue], status_code=201, summary="Create an issue")
async def create_issue(owner: Owner, repo: Repo, body: IssueCreateRequest = Body(...),
                       ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(Issue.model_validate(await ctx.gh.post(f"/repos/{owner}/{repo}/issues", body.model_dump())))


@router.get("/pulls", tags=["Pull Requests"], response_model=APIResponse[Page[PullRequest]], summary="List pull requests")
async def list_pulls(owner: Owner, repo: Repo, q: Annotated[PullListQuery, Query()],
                     ctx: GitHubContext = Depends(get_github)):
    result = await ctx.gh.paginate(f"/repos/{owner}/{repo}/pulls",
                                   {"state": q.state, "base": q.base, "head": q.head},
                                   page=q.page, per_page=q.per_page, fetch_all=q.fetch_all)
    return ctx.ok(page_of(PullRequest, result))


@router.post("/pulls", tags=["Pull Requests"], response_model=APIResponse[PullRequest], status_code=201,
             summary="Open a pull request")
async def create_pull(owner: Owner, repo: Repo, body: PullCreateRequest = Body(...),
                      ctx: GitHubContext = Depends(get_github)):
    data = body.model_dump()
    data["base"] = body.base or await ctx.gh.default_branch(owner, repo)
    return ctx.ok(PullRequest.model_validate(await ctx.gh.post(f"/repos/{owner}/{repo}/pulls", data)))


@router.put("/pulls/{number}/merge", tags=["Pull Requests"], response_model=APIResponse[MergeResult],
            summary="Merge a pull request")
async def merge_pull(owner: Owner, repo: Repo, number: Number, body: MergeRequest = Body(default_factory=MergeRequest),
                     ctx: GitHubContext = Depends(get_github)):
    result = await ctx.gh.put(f"/repos/{owner}/{repo}/pulls/{number}/merge", _clean(body.model_dump()))
    return ctx.ok(MergeResult.model_validate(result))


@router.get("/releases", tags=["Releases"], response_model=APIResponse[Page[Release]], summary="List releases")
async def list_releases(owner: Owner, repo: Repo, q: Annotated[PageParams, Query()],
                        ctx: GitHubContext = Depends(get_github)):
    result = await ctx.gh.paginate(f"/repos/{owner}/{repo}/releases", page=q.page, per_page=q.per_page,
                                   fetch_all=q.fetch_all)
    return ctx.ok(page_of(Release, result))


@router.post("/releases", tags=["Releases"], response_model=APIResponse[Release], status_code=201,
             summary="Create a release")
async def create_release(owner: Owner, repo: Repo, body: ReleaseCreateRequest = Body(...),
                         ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(Release.model_validate(await ctx.gh.post(f"/repos/{owner}/{repo}/releases",
                                                           _clean(body.model_dump()))))
