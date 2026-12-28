"""FastAPI app exposing SmartRecruiters job search as a filterable JSON API with Swagger UI.

Covers every company whose careers site runs on SmartRecruiters (arista, freshworks, ixigo,
phonepe, swiggy, whatfix). Pick one per request via the `company` field, or rely on the default.

Run:  uvicorn app.main:app --reload
Docs: http://127.0.0.1:8000/docs
"""

import logging
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Path, Query
from fastapi.responses import JSONResponse, RedirectResponse

from app.config import COMPANIES, get_settings
from app.models import JobDetailResponse, JobSearchRequest, SearchResponse
from app.smartrecruiters_client import SmartRecruitersClient, SmartRecruitersError
from app.storage import DevDump


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(level=settings.log_level,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    client = SmartRecruitersClient(settings)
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
    title="SmartRecruiters Job Search API",
    version="0.1.0",
    description=(
        "A proof-of-concept that makes filtering job openings easy for companies hosted on "
        "**SmartRecruiters** (arista, freshworks, ixigo, phonepe, swiggy, whatfix). "
        "Send filters as a JSON body to **POST /get-jobs** (set `company`), and fetch one opening "
        "with **GET /get-details/{job_id}**. Data is fetched live from the SmartRecruiters API."
    ),
    lifespan=lifespan,
)


@app.exception_handler(SmartRecruitersError)
async def _error_handler(request, exc: SmartRecruitersError):
    return JSONResponse(status_code=exc.status, content={"detail": exc.message})


@app.exception_handler(KeyError)
async def _key_error_handler(request, exc: KeyError):
    return JSONResponse(status_code=400, content={"detail": str(exc).strip("'\"")})


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/docs")


@app.get("/health", tags=["meta"])
async def health() -> dict:
    return {"status": "ok"}


@app.get("/companies", tags=["helpers"])
async def companies() -> dict:
    """The company aliases this service knows and their SmartRecruiters identifiers."""
    return {"companies": [{"alias": a, "identifier": i} for a, i in sorted(COMPANIES.items())]}


@app.post("/get-jobs", response_model=SearchResponse, tags=["jobs"])
async def get_jobs(body: JobSearchRequest) -> SearchResponse:
    """Search SmartRecruiters job openings with filters (JSON body). Set `company` to pick which
    one. Paginates via `page` / `page_size`; the response carries `next_page` to continue."""
    client: SmartRecruitersClient = app.state.client
    result = await client.search(body)
    resp = SearchResponse(
        request=body,
        company=result["company"],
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
    job_id: str = Path(..., description="Job id from a search result."),
    company: str | None = Query(None, examples=["swiggy"], description="Company alias; see /companies."),
) -> JobDetailResponse:
    """Full record for one opening, including the apply link and description."""
    client: SmartRecruitersClient = app.state.client
    detail = await client.detail(company, job_id)
    return JobDetailResponse(job_id=detail.job_id, company=detail.company or "",
                             source=client.last_source, fetched_at=datetime.now(), detail=detail)


@app.get("/facets", tags=["helpers"])
async def facets(
    company: str | None = Query(None, examples=["swiggy"], description="Company alias; see /companies."),
) -> dict:
    """List functions and employment types with opening counts — use the labels in the filters."""
    client: SmartRecruitersClient = app.state.client
    return await client.facets(company)
