"""FastAPI app exposing the TCS job search as a filterable JSON API with Swagger UI.

Run:  uvicorn app.main:app --reload
Docs: http://127.0.0.1:8000/docs
"""

import logging
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, HTTPException, Path
from fastapi.responses import RedirectResponse

from app.config import get_settings
from app.models import (
    JobDetailResponse,
    JobSearchRequest,
    SearchResponse,
)
from app.storage import DevDump
from app.tcs_client import TCSClient, TCSError


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(level=settings.log_level,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    client = TCSClient(settings)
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
    title="TCS iBegin Job Search API",
    version="0.1.0",
    description=(
        "A proof-of-concept that makes filtering TCS iBegin job openings easy. "
        "Send filters as a JSON body to **POST /get-jobs**, and fetch a single opening with "
        "**GET /get-details/{job_id}**. Data is fetched live from the TCS portal."
    ),
    lifespan=lifespan,
)


def _client(app: FastAPI) -> TCSClient:
    return app.state.client


@app.exception_handler(TCSError)
async def _tcs_error_handler(request, exc: TCSError):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=exc.status, content={"detail": exc.message})


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/docs")


@app.get("/health", tags=["meta"])
async def health() -> dict:
    return {"status": "ok"}


@app.post("/get-jobs", response_model=SearchResponse, tags=["jobs"])
async def get_jobs(body: JobSearchRequest) -> SearchResponse:
    """Search TCS job openings with filters (JSON body). Handles pagination via `page`,
    `page_size` (10/25/50) and `max_pages`; the response carries `next_page` to continue."""
    client = _client(app)
    result = await client.search(body)
    resp = SearchResponse(
        request=body,
        total=result["total"],
        total_pages=result["total_pages"],
        page=body.page,
        pages_fetched=result["pages_fetched"],
        next_page=result["next_page"],
        fetched_at=datetime.now(),
        count=len(result["jobs"]),
        jobs=result["jobs"],
    )
    resp.output_file = app.state.dump.save(resp)
    return resp


@app.get("/get-details/{job_id}", response_model=JobDetailResponse, tags=["jobs"])
async def get_details(
    job_id: str = Path(..., examples=["433231J"],
                       description="Full job id from a search result, e.g. '433231J' or '144724W'."),
) -> JobDetailResponse:
    """Full detail for a single opening, including the public apply link."""
    client = _client(app)
    detail = await client.detail(job_id)
    return JobDetailResponse(job_id=job_id, fetched_at=datetime.now(), detail=detail)


@app.get("/domains", tags=["helpers"])
async def domains() -> dict:
    """List TCS job domains (functions) with current opening counts — use the ids in `domains`."""
    client = _client(app)
    return {"domains": await client.domains()}
