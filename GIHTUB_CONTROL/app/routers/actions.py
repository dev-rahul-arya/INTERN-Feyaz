"""GitHub Actions: workflows, dispatch, runs (status/history), cancel / re-run, jobs and logs."""
from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query
from fastapi.responses import Response

from app.deps import GitHubContext, get_github
from app.github_service import GitHubService, _json
from app.routers.common import ERRORS, Owner, Repo
from app.routers.repos import page_of
from app.schemas import (APIResponse, DispatchRequest, DispatchResult, JobListQuery, JobLogs, Page,
                         RerunRequest, RunActionRequest, RunActionResult, RunListQuery, RunLogsLink, Workflow,
                         WorkflowJob, WorkflowListQuery, WorkflowRun)

router = APIRouter(prefix="/repos/{owner}/{repo}/actions", tags=["GitHub Actions"], responses=ERRORS)

RunId = Annotated[int, Path(ge=1, description="Workflow run id (from the runs list)")]
JobId = Annotated[int, Path(ge=1, description="Job id (from the run's jobs list)")]

RUN_ACTIONS = {
    "cancel": ("cancel", "Cancellation requested"),
    "force_cancel": ("force-cancel", "Force-cancellation requested"),
    "rerun": ("rerun", "Re-run of all jobs requested"),
    "rerun_failed": ("rerun-failed-jobs", "Re-run of failed jobs requested"),
}


# -- workflows & dispatch --------------------------------------------------- #
@router.get("/workflows", response_model=APIResponse[Page[Workflow]], summary="List workflows")
async def list_workflows(owner: Owner, repo: Repo, q: Annotated[WorkflowListQuery, Query()],
                         ctx: GitHubContext = Depends(get_github)):
    result = await ctx.gh.paginate(f"/repos/{owner}/{repo}/actions/workflows", page=q.page, per_page=q.per_page,
                                   fetch_all=q.fetch_all, items_key="workflows")
    return ctx.ok(page_of(Workflow, result))


@router.post("/dispatch", response_model=APIResponse[DispatchResult], summary="Trigger a workflow (dispatch)",
             description="Starts a workflow that has an `on: workflow_dispatch` trigger, on `ref` (default "
                         "branch if omitted) with optional `inputs`. Needs the `workflow` scope.")
async def dispatch_workflow(owner: Owner, repo: Repo, body: DispatchRequest = Body(...),
                            ctx: GitHubContext = Depends(get_github)):
    gh = ctx.gh
    if len(body.inputs) > 25:
        raise HTTPException(422, "GitHub allows at most 25 workflow_dispatch inputs")
    ref = body.ref or await gh.default_branch(owner, repo)
    workflow = quote(str(body.workflow_id), safe="")
    resp = await gh.request("POST", f"/repos/{owner}/{repo}/actions/workflows/{workflow}/dispatches",
                            json={"ref": ref, "inputs": body.inputs})
    details = _json(resp) or {}
    return ctx.ok(DispatchResult(
        workflow_id=body.workflow_id, ref=ref, inputs=body.inputs,
        workflow_run_id=details.get("workflow_run_id"), run_url=details.get("run_url"),
        html_url=details.get("html_url"),
        note=f"Dispatched. The run appears within a few seconds: GET /repos/{owner}/{repo}/actions/runs"
             f"?event=workflow_dispatch&branch={ref}"))


# -- runs -------------------------------------------------------------------- #
async def list_runs(gh: GitHubService, owner: str, repo: str, q: RunListQuery) -> Page:
    base = f"/repos/{owner}/{repo}/actions"
    path = f"{base}/workflows/{quote(str(q.workflow_id), safe='')}/runs" if q.workflow_id else f"{base}/runs"
    params = {"branch": q.branch, "event": q.event, "status": q.status, "actor": q.actor,
              "head_sha": q.head_sha, "created": q.created}
    result = await gh.paginate(path, params, page=q.page, per_page=q.per_page, fetch_all=q.fetch_all,
                               items_key="workflow_runs")
    return page_of(WorkflowRun, result)


@router.get("/runs", response_model=APIResponse[Page[WorkflowRun]], summary="List runs - status & history (query params)",
            description="Filter by workflow, branch, event, status, actor, commit or date.")
async def get_runs(owner: Owner, repo: Repo, q: Annotated[RunListQuery, Query()],
                   ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(await list_runs(ctx.gh, owner, repo, q))


@router.post("/runs/query", response_model=APIResponse[Page[WorkflowRun]],
             summary="List runs - status & history (JSON body)",
             description="Same as `GET .../actions/runs`, with filters sent as a JSON body.")
async def query_runs(owner: Owner, repo: Repo, q: RunListQuery = Body(default_factory=RunListQuery),
                     ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(await list_runs(ctx.gh, owner, repo, q))


@router.get("/runs/{run_id}", response_model=APIResponse[WorkflowRun], summary="Get run status")
async def get_run(owner: Owner, repo: Repo, run_id: RunId, ctx: GitHubContext = Depends(get_github)):
    return ctx.ok(WorkflowRun.model_validate(await ctx.gh.get(f"/repos/{owner}/{repo}/actions/runs/{run_id}")))


async def run_action(ctx: GitHubContext, owner: str, repo: str, run_id: int, action: str, debug: bool):
    suffix, message = RUN_ACTIONS[action]
    body = {"enable_debug_logging": True} if debug and action.startswith("rerun") else None
    await ctx.gh.request("POST", f"/repos/{owner}/{repo}/actions/runs/{run_id}/{suffix}", json=body)
    return ctx.ok(RunActionResult(run_id=run_id, action=action, message=message))


@router.post("/runs/{run_id}", response_model=APIResponse[RunActionResult], summary="Cancel or re-run a run",
             description="One endpoint for every run control: `action` = cancel, force_cancel, rerun, "
                         "rerun_failed. The dedicated endpoints below do the same thing.")
async def control_run(owner: Owner, repo: Repo, run_id: RunId, body: RunActionRequest = Body(...),
                      ctx: GitHubContext = Depends(get_github)):
    return await run_action(ctx, owner, repo, run_id, body.action, body.enable_debug_logging)


@router.post("/runs/{run_id}/cancel", response_model=APIResponse[RunActionResult], summary="Cancel a run")
async def cancel_run(owner: Owner, repo: Repo, run_id: RunId, ctx: GitHubContext = Depends(get_github)):
    return await run_action(ctx, owner, repo, run_id, "cancel", False)


@router.post("/runs/{run_id}/rerun", response_model=APIResponse[RunActionResult], summary="Re-run all jobs")
async def rerun_run(owner: Owner, repo: Repo, run_id: RunId, body: RerunRequest = Body(default_factory=RerunRequest),
                    ctx: GitHubContext = Depends(get_github)):
    return await run_action(ctx, owner, repo, run_id, "rerun", body.enable_debug_logging)


@router.post("/runs/{run_id}/rerun-failed", response_model=APIResponse[RunActionResult],
             summary="Re-run failed jobs only")
async def rerun_failed(owner: Owner, repo: Repo, run_id: RunId,
                       body: RerunRequest = Body(default_factory=RerunRequest), ctx: GitHubContext = Depends(get_github)):
    return await run_action(ctx, owner, repo, run_id, "rerun_failed", body.enable_debug_logging)


# -- jobs & logs ------------------------------------------------------------ #
@router.get("/runs/{run_id}/jobs", response_model=APIResponse[Page[WorkflowJob]], summary="List a run's jobs & steps")
async def list_jobs(owner: Owner, repo: Repo, run_id: RunId, q: Annotated[JobListQuery, Query()],
                    ctx: GitHubContext = Depends(get_github)):
    result = await ctx.gh.paginate(f"/repos/{owner}/{repo}/actions/runs/{run_id}/jobs", {"filter": q.filter},
                                   page=q.page, per_page=q.per_page, fetch_all=q.fetch_all, items_key="jobs")
    return ctx.ok(page_of(WorkflowJob, result))


@router.get("/runs/{run_id}/logs", summary="Download run logs (.zip)", response_class=Response,
            responses={200: {"content": {"application/zip": {}}, "description": "Zip archive of all job logs"}},
            description="Downloads the complete log archive of a run. Swagger shows a *Download file* link.")
async def download_run_logs(owner: Owner, repo: Repo, run_id: RunId, ctx: GitHubContext = Depends(get_github)):
    url = await ctx.gh.redirect_location(f"/repos/{owner}/{repo}/actions/runs/{run_id}/logs")
    content = await ctx.gh.download(url)
    return Response(content, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{repo}-run-{run_id}-logs.zip"'})


@router.get("/runs/{run_id}/logs/url", response_model=APIResponse[RunLogsLink],
            summary="Get run logs download URL",
            description="Returns GitHub's short-lived (about 1 minute) download URL instead of the file.")
async def run_logs_url(owner: Owner, repo: Repo, run_id: RunId, ctx: GitHubContext = Depends(get_github)):
    url = await ctx.gh.redirect_location(f"/repos/{owner}/{repo}/actions/runs/{run_id}/logs")
    return ctx.ok(RunLogsLink(run_id=run_id, download_url=url))


@router.get("/jobs/{job_id}/logs", response_model=APIResponse[JobLogs], summary="Get a job's log as text",
            description="Plain-text log of one job, returned in JSON. Use `tail` for the last N lines only.")
async def job_logs(owner: Owner, repo: Repo, job_id: JobId,
                   tail: int | None = Query(None, ge=1, le=100000, description="Return only the last N lines"),
                   ctx: GitHubContext = Depends(get_github)):
    url = await ctx.gh.redirect_location(f"/repos/{owner}/{repo}/actions/jobs/{job_id}/logs")
    text = (await ctx.gh.download(url)).decode("utf-8", errors="replace")
    lines = text.splitlines()
    shown = lines[-tail:] if tail else lines
    return ctx.ok(JobLogs(job_id=job_id, total_lines=len(lines), returned_lines=len(shown),
                          truncated=len(shown) < len(lines), log="\n".join(shown)))
