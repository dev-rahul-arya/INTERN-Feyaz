"""FastAPI app exposing Zerodha job search as a filterable JSON API with Swagger UI.

Run:  uvicorn app.main:app --reload
Docs: http://127.0.0.1:8000/docs
"""

import logging
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Path
from fastapi.responses import JSONResponse, RedirectResponse

from app.config import get_settings
from app.models import JobDetailResponse, JobSearchRequest, SearchResponse
from app.storage import DevDump
from app.zerodha_client import ZerodhaClient, ZerodhaError


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(level=settings.log_level,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    client = ZerodhaClient(settings)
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
    title="Zerodha Job Search API",
    version="0.1.0",
    description=(
        "A proof-of-concept that makes filtering **Zerodha** job openings easy. "
        "Send filters as a JSON body to **POST /get-jobs**, and fetch one opening with "
        "**GET /get-details/{job_id}**. Data is fetched live from Zerodha's careers JSON API."
    ),
    lifespan=lifespan,
)


@app.exception_handler(ZerodhaError)
async def _error_handler(request, exc: ZerodhaError):
    return JSONResponse(status_code=exc.status, content={"detail": exc.message})


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/docs")


@app.get("/health", tags=["meta"])
async def health() -> dict:
    return {"status": "ok"}


@app.post("/get-jobs", response_model=SearchResponse, tags=["jobs"])
async def get_jobs(body: JobSearchRequest) -> SearchResponse:
    """Search Zerodha job openings with filters (JSON body). Paginates via `page` / `page_size`;
    the response carries `next_page` to continue."""
    client: ZerodhaClient = app.state.client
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
    job_id: str = Path(..., examples=["legal-manager-peakst8"], description="Job slug from a result."),
) -> JobDetailResponse:
    """Full record for one opening, including the description."""
    client: ZerodhaClient = app.state.client
    detail = await client.detail(job_id)
    return JobDetailResponse(job_id=detail.job_id, source=client.last_source,
                             fetched_at=datetime.now(), detail=detail)
