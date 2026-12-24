"""Repositories: list all accessible repos, metadata/title/visibility/topics, file contents, branches."""
from __future__ import annotations

import base64
import binascii
import re
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from app.deps import GitHubContext, get_github
from app.github_service import GitHubService, quote_path
from app.routers.common import ERRORS, Owner, Repo
from app.schemas import (APIResponse, Branch, BranchCreated, BranchCreateRequest, ContentEntry, ContentQuery,
                         ContentResult, FileCommitResult, FileDeleteRequest, FileWriteRequest, Page, PageParams,
                         Repository, RepoListQuery, RepoUpdateRequest, Topics, TopicsRequest)

router = APIRouter(prefix="/repos", responses=ERRORS)
TOPIC_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")


def page_of(model, result) -> Page:
    return Page(count=len(result.items), page=result.page, per_page=result.per_page, next_page=result.next_page,
                total_count=result.total_count, items=[model.model_validate(i) for i in result.items])


# -- listing & metadata ----------------------------------------------------- #
async def list_repos(gh: GitHubService, q: RepoListQuery) -> Page:
    params = {"affiliation": q.affiliation, "visibility": q.visibility, "sort": q.sort, "direction": q.direction}
    result = await gh.paginate("/user/repos", params, page=q.page, per_page=q.per_page, fetch_all=q.fetch_all)
    return page_of(Repository, result)


@router.get("", tags=["Repositories"], response_model=APIResponse[Page[Repository]],
            summary="List all accessible repos (query params)",
            description="Every public & private repo you own, collaborate on, or can access through an "
                        "organization. Use `fetch_all=true` to follow all pages.")
async def get_repos(q: Annotated[RepoListQuery, Query()], ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(await list_repos(ctx.gh, q))


@router.post("/query", tags=["Repositories"], response_model=APIResponse[Page[Repository]],
             summary="List all accessible repos (JSON body)",
             description="Same as `GET /repos`, with filters sent as a JSON body.")
async def query_repos(q: RepoListQuery = Body(default_factory=RepoListQuery), ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(await list_repos(ctx.gh, q))


@router.get("/{owner}/{repo}", tags=["Repositories"], response_model=APIResponse[Repository],
            summary="Get repository details")
async def get_repo(owner: Owner, repo: Repo, ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(Repository.model_validate(await ctx.gh.get(f"/repos/{owner}/{repo}")))


@router.patch("/{owner}/{repo}", tags=["Repositories"], response_model=APIResponse[Repository],
              summary="Update repo title, description, visibility ...",
              description="Change `name` (title), `description`, `homepage`, `visibility`, `default_branch`, "
                          "`archived` and feature toggles. Send only the fields to change.")
async def update_repo(owner: Owner, repo: Repo, body: RepoUpdateRequest = Body(...),
                      ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(Repository.model_validate(await ctx.gh.patch(f"/repos/{owner}/{repo}", body.github_body())))


@router.get("/{owner}/{repo}/topics", tags=["Repositories"], response_model=APIResponse[Topics],
            summary="Get repository topics (tags)")
async def get_topics(owner: Owner, repo: Repo, ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(Topics(names=(await ctx.gh.get(f"/repos/{owner}/{repo}/topics"))["names"]))


@router.put("/{owner}/{repo}/topics", tags=["Repositories"], response_model=APIResponse[Topics],
            summary="Replace repository topics (tags)",
            description="Replaces all topics. Names are lower-cased and spaces become hyphens; max 20 topics.")
async def put_topics(owner: Owner, repo: Repo, body: TopicsRequest = Body(...), ctx: GitHubContext = Depends(get_github)):
    names = list(dict.fromkeys(n.strip().lower().replace(" ", "-") for n in body.names if n.strip()))
    bad = [n for n in names if not TOPIC_RE.match(n)]
    if bad:
        raise HTTPException(422, f"Invalid topic(s) {bad}: use lowercase letters, numbers and hyphens "
                                 "(start with a letter or number, max 50 chars)")
    result = await ctx.gh.put(f"/repos/{owner}/{repo}/topics", {"names": names})
    return ctx.ok(Topics(names=result["names"]))


# -- contents (file browser & editor) --------------------------------------- #
async def read_contents(gh: GitHubService, owner: str, repo: str, q: ContentQuery) -> ContentResult:
    data = await gh.read_content(owner, repo, q.path, q.ref)
    if data["type"] == "dir":
        data["entries"] = [ContentEntry.model_validate(e) for e in data["entries"]]
    return ContentResult.model_validate(data)


@router.get("/{owner}/{repo}/contents", tags=["Repository Contents"], response_model=APIResponse[ContentResult],
            summary="Read a file or list a directory (query params)",
            description="Directory → `entries`; file → `content` (UTF-8 text, or base64 for binary files). "
                        "Leave `path` empty for the repository root.")
async def get_contents(owner: Owner, repo: Repo, q: Annotated[ContentQuery, Query()],
                       ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(await read_contents(ctx.gh, owner, repo, q))


@router.post("/{owner}/{repo}/contents/query", tags=["Repository Contents"],
             response_model=APIResponse[ContentResult], summary="Read a file or list a directory (JSON body)",
             description="Same as `GET /repos/{owner}/{repo}/contents`, with `path` and `ref` in a JSON body.")
async def query_contents(owner: Owner, repo: Repo, q: ContentQuery = Body(default_factory=ContentQuery),
                         ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(await read_contents(ctx.gh, owner, repo, q))


@router.put("/{owner}/{repo}/contents", tags=["Repository Contents"], response_model=APIResponse[FileCommitResult],
            summary="Create or update a file (commits)",
            description="Creates the file, or updates it if it exists (the current SHA is looked up "
                        "automatically). Each call is one commit on `branch`.")
async def put_contents(owner: Owner, repo: Repo, body: FileWriteRequest = Body(...),
                       ctx: GitHubContext = Depends(get_github)):
    gh = ctx.gh
    path = body.path.strip("/")
    if not path:
        raise HTTPException(422, "`path` must name a file")
    if body.encoding == "base64":
        try:
            raw = base64.b64decode(body.content, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(422, "`content` is not valid base64") from None
    else:
        raw = body.content.encode()
    sha = body.sha or await gh.file_sha(owner, repo, path, body.branch)
    payload = {"message": body.message or f"{'Update' if sha else 'Add'} {path}",
               "content": base64.b64encode(raw).decode(), "branch": body.branch, "sha": sha}
    r = await gh.put(f"/repos/{owner}/{repo}/contents/{quote_path(path)}",
                     {k: v for k, v in payload.items() if v is not None})
    return ctx.ok(FileCommitResult(action="updated" if sha else "created", path=r["content"]["path"],
                                   branch=body.branch, commit_sha=r["commit"]["sha"],
                                   commit_url=r["commit"].get("html_url"), content_sha=r["content"]["sha"],
                                   html_url=r["content"].get("html_url")))


@router.delete("/{owner}/{repo}/contents", tags=["Repository Contents"],
               response_model=APIResponse[FileCommitResult], summary="Delete a file (commits)")
async def delete_contents(owner: Owner, repo: Repo, body: FileDeleteRequest = Body(...),
                          ctx: GitHubContext = Depends(get_github)):
    gh = ctx.gh
    path = body.path.strip("/")
    sha = body.sha or await gh.file_sha(owner, repo, path, body.branch)
    if not sha:
        raise HTTPException(404, f"File '{path}' not found")
    payload = {"message": body.message or f"Delete {path}", "sha": sha, "branch": body.branch}
    r = await gh.delete(f"/repos/{owner}/{repo}/contents/{quote_path(path)}",
                        {k: v for k, v in payload.items() if v is not None})
    return ctx.ok(FileCommitResult(action="deleted", path=path, branch=body.branch, commit_sha=r["commit"]["sha"],
                                   commit_url=r["commit"].get("html_url")))


# -- branches --------------------------------------------------------------- #
@router.get("/{owner}/{repo}/branches", tags=["Branches"], response_model=APIResponse[Page[Branch]],
            summary="List branches")
async def list_branches(owner: Owner, repo: Repo, q: Annotated[PageParams, Query()],
                        ctx: GitHubContext = Depends(get_github)):
    result = await ctx.gh.paginate(f"/repos/{owner}/{repo}/branches", page=q.page, per_page=q.per_page,
                                   fetch_all=q.fetch_all)
    return ctx.ok(page_of(Branch, result))


@router.post("/{owner}/{repo}/branches", tags=["Branches"], response_model=APIResponse[BranchCreated],
             status_code=201, summary="Create a branch")
async def create_branch(owner: Owner, repo: Repo, body: BranchCreateRequest = Body(...),
                        ctx: GitHubContext = Depends(get_github)):
    gh = ctx.gh
    source = body.from_branch or await gh.default_branch(owner, repo)
    sha = (await gh.get(f"/repos/{owner}/{repo}/git/ref/heads/{quote_path(source)}"))["object"]["sha"]
    await gh.post(f"/repos/{owner}/{repo}/git/refs", {"ref": f"refs/heads/{body.name}", "sha": sha})
    return ctx.ok(BranchCreated(name=body.name, sha=sha, from_branch=source))
