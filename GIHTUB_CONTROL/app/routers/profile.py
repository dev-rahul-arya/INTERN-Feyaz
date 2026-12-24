"""Profile: details + orgs + activity + GraphQL stats, profile update, and the Profile README ('About')."""
from __future__ import annotations

import asyncio
import base64
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from app.deps import GitHubContext, get_github
from app.github_service import GitHubAPIError, GitHubService
from app.routers.common import ERRORS
from app.schemas import (APIResponse, ActivityEvent, ContributionDay, ContributionSummary, GitHubUser,
                         Organization, PinnedRepository, Profile, ProfileQuery, ProfileReadme, ProfileStatus,
                         ProfileUpdateRequest, ReadmeUpdateRequest, ReadmeUpdateResult)

router = APIRouter(prefix="/profile", tags=["Profile"], responses=ERRORS)

PROFILE_GRAPHQL = """
query($login: String!, $withCalendar: Boolean!) {
  user(login: $login) {
    status { emoji message indicatesLimitedAvailability expiresAt }
    pinnedItems(first: 6, types: [REPOSITORY]) {
      nodes { ... on Repository {
        nameWithOwner description url stargazerCount forkCount primaryLanguage { name }
      } }
    }
    contributionsCollection {
      totalCommitContributions totalIssueContributions totalPullRequestContributions
      totalPullRequestReviewContributions totalRepositoryContributions restrictedContributionsCount
      contributionCalendar {
        totalContributions
        weeks @include(if: $withCalendar) { contributionDays { date contributionCount color } }
      }
    }
  }
}
"""


def describe_event(event: dict) -> str:
    """One-line human summary of a GitHub activity event."""
    t, p = event.get("type", ""), event.get("payload") or {}
    issue = p.get("issue") or p.get("pull_request") or {}
    ref = (p.get("ref") or "").removeprefix("refs/heads/")
    match t:
        case "PushEvent":
            n = p.get("size") or len(p.get("commits") or [])
            return f"Pushed {n} commit(s) to {ref}" if n else f"Pushed to {ref}"
        case "CreateEvent":
            return f"Created {p.get('ref_type', '')} {p.get('ref') or ''}".strip()
        case "DeleteEvent":
            return f"Deleted {p.get('ref_type', '')} {p.get('ref') or ''}".strip()
        case "IssuesEvent":
            return f"{p.get('action', '').capitalize()} issue #{issue.get('number')}: {issue.get('title', '')}"
        case "PullRequestEvent":
            return f"{p.get('action', '').capitalize()} pull request #{issue.get('number')}: {issue.get('title', '')}"
        case "IssueCommentEvent":
            return f"Commented on #{issue.get('number')}: {issue.get('title', '')}"
        case "PullRequestReviewEvent":
            return f"Reviewed pull request #{issue.get('number')}"
        case "WatchEvent":
            return "Starred the repository"
        case "ForkEvent":
            return f"Forked to {(p.get('forkee') or {}).get('full_name', '')}"
        case "ReleaseEvent":
            return f"{p.get('action', '').capitalize()} release {(p.get('release') or {}).get('tag_name', '')}"
        case "PublicEvent":
            return "Made the repository public"
        case "MemberEvent":
            return f"{p.get('action', '').capitalize()} collaborator {(p.get('member') or {}).get('login', '')}"
        case _:
            return t.removesuffix("Event")


async def _graphql_part(gh: GitHubService, login: str, with_calendar: bool) -> dict[str, Any]:
    body = await gh.graphql(PROFILE_GRAPHQL, {"login": login, "withCalendar": with_calendar})
    u = (body.get("data") or {}).get("user") or {}
    status = u.get("status")
    cc = u.get("contributionsCollection") or {}
    cal = cc.get("contributionCalendar") or {}
    days = None
    if with_calendar:
        days = [ContributionDay(date=d["date"], count=d["contributionCount"], color=d.get("color"))
                for w in cal.get("weeks") or [] for d in w.get("contributionDays") or []]
    return {
        "status": ProfileStatus(emoji=status.get("emoji"), message=status.get("message"),
                                busy=bool(status.get("indicatesLimitedAvailability")),
                                expires_at=status.get("expiresAt")) if status else None,
        "pinned_repositories": [
            PinnedRepository(name_with_owner=n["nameWithOwner"], description=n.get("description"), url=n["url"],
                             stars=n.get("stargazerCount", 0), forks=n.get("forkCount", 0),
                             language=(n.get("primaryLanguage") or {}).get("name"))
            for n in (u.get("pinnedItems") or {}).get("nodes") or [] if n],
        "contributions": ContributionSummary(
            total_contributions=cal.get("totalContributions", 0),
            commits=cc.get("totalCommitContributions", 0), issues=cc.get("totalIssueContributions", 0),
            pull_requests=cc.get("totalPullRequestContributions", 0),
            reviews=cc.get("totalPullRequestReviewContributions", 0),
            repositories_created=cc.get("totalRepositoryContributions", 0),
            private_contributions=cc.get("restrictedContributionsCount", 0), calendar=days),
    }


async def build_profile(gh: GitHubService, q: ProfileQuery) -> Profile:
    user = await gh.get("/user")
    login = user["login"]

    async def none():
        return None

    orgs, events, graph = await asyncio.gather(
        gh.paginate("/user/orgs", per_page=100, fetch_all=True) if q.include_orgs else none(),
        gh.get(f"/users/{login}/events", per_page=q.events_limit) if q.include_events else none(),
        _graphql_part(gh, login, q.include_calendar) if q.include_graphql else none(),
        return_exceptions=True,
    )
    for part in (orgs, events):  # REST failures are real errors
        if isinstance(part, Exception):
            raise part
    profile = Profile(
        user=GitHubUser.model_validate(user),
        organizations=[Organization.model_validate(o) for o in orgs.items] if orgs else None,
        recent_activity=[ActivityEvent.model_validate({**e, "summary": describe_event(e)})
                         for e in events[: q.events_limit]] if events is not None else None,
    )
    if isinstance(graph, Exception):  # GraphQL extras are optional: report, don't fail
        profile.graphql_error = getattr(graph, "message", str(graph))
    elif graph:
        for key, value in graph.items():
            setattr(profile, key, value)
    return profile


@router.get("", response_model=APIResponse[Profile], summary="Get full profile (query params)",
            description="Profile details (bio, name, avatar, followers, repo counts), organizations, recent "
                        "activity, status, pinned repos and contribution summary.")
async def get_profile(q: Annotated[ProfileQuery, Query()], ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(await build_profile(ctx.gh, q))


@router.post("/query", response_model=APIResponse[Profile], summary="Get full profile (JSON body)",
             description="Same as `GET /profile`, with the options sent as a JSON body.")
async def query_profile(q: ProfileQuery = Body(default_factory=ProfileQuery), ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(await build_profile(ctx.gh, q))


@router.patch("", response_model=APIResponse[GitHubUser], summary="Update profile details",
              description="Update name, bio (profile description), blog (website), company, location, "
                          "hireable, twitter_username. Send only the fields to change. Needs `user` scope.")
async def update_profile(body: ProfileUpdateRequest = Body(...), ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(GitHubUser.model_validate(await ctx.gh.patch("/user", body.changes())))


PRIVATE_NOTE = ("The {repo} repository is private, so the README is not shown on your profile. Make it "
                "public with PATCH /repos/{repo} {{\"visibility\": \"public\"}}.")


@router.get("/readme", response_model=APIResponse[ProfileReadme], summary="Get Profile README ('About')",
            description="Reads README.md from the special `<username>/<username>` repository, which GitHub "
                        "shows as the 'About' section of your profile. Nothing is created here.")
async def get_profile_readme(ctx: GitHubContext = Depends(get_github)):
    gh = ctx.gh
    login = await gh.login()
    full = f"{login}/{login}"
    resp = await gh.request("GET", f"/repos/{full}", allow_status=(404,))
    if resp.status_code == 404:
        return ctx.ok(ProfileReadme(repository=full, repo_exists=False, readme_exists=False,
                                    visible_on_profile=False,
                                    note=f"{full} does not exist yet; PUT /profile/readme creates it."))
    repo = resp.json()
    visible = not repo.get("private")
    note = None if visible else PRIVATE_NOTE.format(repo=full)
    try:
        f = await gh.read_content(login, login, "README.md", None)
    except GitHubAPIError as e:
        if e.status_code != 404:
            raise
        return ctx.ok(ProfileReadme(repository=full, repo_exists=True, readme_exists=False,
                                    visible_on_profile=False, note="README.md not found; PUT /profile/readme creates it."))
    return ctx.ok(ProfileReadme(repository=full, repo_exists=True, readme_exists=True, visible_on_profile=visible,
                                sha=f.get("sha"), content=f.get("content"), html_url=f.get("html_url"), note=note))


@router.put("/readme", response_model=APIResponse[ReadmeUpdateResult], summary="Create / update Profile README",
            description="Writes README.md in `<username>/<username>`. If that repository is missing it is "
                        "created as public first (when `create_repo_if_missing` is true). Commits directly.")
async def put_profile_readme(body: ReadmeUpdateRequest = Body(...), ctx: GitHubContext = Depends(get_github)):
    gh = ctx.gh
    login = await gh.login()
    full = f"{login}/{login}"
    resp = await gh.request("GET", f"/repos/{full}", allow_status=(404,))
    repo_created = False
    if resp.status_code == 404:
        if not body.create_repo_if_missing:
            raise HTTPException(404, f"{full} does not exist; send create_repo_if_missing: true to create it")
        repo = await gh.post("/user/repos", {"name": login, "private": False, "auto_init": False,
                                             "description": "My GitHub profile README"})
        repo_created = True
    else:
        repo = resp.json()

    sha = None if repo_created else await gh.file_sha(login, login, "README.md", body.branch)
    payload = {"message": body.message, "content": base64.b64encode(body.content.encode()).decode(),
               "branch": body.branch, "sha": sha}
    result = await gh.put(f"/repos/{full}/contents/README.md", {k: v for k, v in payload.items() if v is not None})
    visible = not repo.get("private")
    return ctx.ok(ReadmeUpdateResult(
        repository=full, repo_created=repo_created, readme_created=sha is None,
        commit_sha=result["commit"]["sha"], html_url=(result.get("content") or {}).get("html_url"),
        visible_on_profile=visible, note=None if visible else PRIVATE_NOTE.format(repo=full)))
