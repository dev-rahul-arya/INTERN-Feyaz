"""FastAPI app exposing Atlassian job search as a filterable JSON API with Swagger UI.

Run:  uvicorn app.main:app --reload
Docs: http://127.0.0.1:8000/docs
"""

import logging
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Path
from fastapi.responses import JSONResponse, RedirectResponse

from app.atlassian_client import AtlassianClient, AtlassianError
from app.config import get_settings
from app.models import JobDetailResponse, JobSearchRequest, SearchResponse
from app.storage import DevDump


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(level=settings.log_level,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    client = AtlassianClient(settings)
    dump = DevDump(settings)
    dump.prune()
    await client.start()
    app.state.client = client
    app.state.dump = dump
    try:
        yield
    finally:
        await client.stop()


app = FastAPI(
    title="Atlassian Job Search API",
    version="0.1.0",
    description=(
        "A proof-of-concept that makes filtering **Atlassian** job openings easy. "
        "Send filters as a JSON body to **POST /get-jobs**, and fetch one opening with "
        "**GET /get-details/{job_id}**. Data is fetched live from the Atlassian careers site."
    ),
    lifespan=lifespan,
)


@app.exception_handler(AtlassianError)
async def _error_handler(request, exc: AtlassianError):
    return JSONResponse(status_code=exc.status, content={"detail": exc.message})


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/docs")


@app.get("/health", tags=["meta"])
async def health() -> dict:
    return {"status": "ok"}


@app.post("/get-jobs", response_model=SearchResponse, tags=["jobs"])
async def get_jobs(body: JobSearchRequest) -> SearchResponse:
    """Search Atlassian job openings with filters (JSON body). Paginates via `page` / `page_size`;
    the response carries `next_page` to continue."""
    client: AtlassianClient = app.state.client
    result = await client.search(body)
    resp = SearchResponse(
        request=body,
        total=result["total"],
        total_pages=result["total_pages"],
        page=body.page,
        page_size=result["page_size"],
        next_page=result["next_page"],
        source=result["source"],
        fetched_at=result["fetched_at"],
        count=len(result["jobs"]),
        jobs=result["jobs"],
    )
    resp.output_file = app.state.dump.save(resp)
    return resp


@app.get("/get-details/{job_id}", response_model=JobDetailResponse, tags=["jobs"])
async def get_details(
    job_id: str = Path(..., examples=["32555"], description="Job id from a search result."),
) -> JobDetailResponse:
    """Full record for one opening, including the apply link."""
    client: AtlassianClient = app.state.client
    detail = await client.detail(job_id)
    return JobDetailResponse(job_id=detail.job_id, source=client.last_source,
                             fetched_at=datetime.now(), detail=detail)


@app.get("/categories", tags=["helpers"])
async def categories() -> dict:
    """List job categories with current opening counts — use the names in the `categories` filter."""
    client: AtlassianClient = app.state.client
    return {"categories": await client.categories()}
