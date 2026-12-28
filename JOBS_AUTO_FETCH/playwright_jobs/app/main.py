"""FastAPI app exposing Playwright-driven job search across many career portals, with Swagger UI.

One service, many sites: each site is a Playwright *adapter* (see app/sites/). Pick the site per
request with the `site` field. Data is fetched live by driving a headless Chromium browser.

Run:  uvicorn app.main:app --reload --loop asyncio   (asyncio loop REQUIRED for Playwright)
Docs: http://127.0.0.1:8000/docs
"""

import logging
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Path, Query
from fastapi.responses import JSONResponse, RedirectResponse

from app.base import BrowserEngine, SiteError
from app.config import get_settings
from app.models import JobDetailResponse, JobSearchRequest, SearchResponse
from app.registry import build_registry
from app.storage import DevDump


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(level=settings.log_level,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    engine = BrowserEngine(settings, build_registry())
    dump = DevDump(settings)
    dump.prune()
    await engine.start()
    app.state.engine = engine
    app.state.dump = dump
    try:
        yield
    finally:
        await engine.stop()


app = FastAPI(
    title="Playwright Multi-Site Job Search API",
    version="0.1.0",
    description=(
        "A proof-of-concept that searches career portals which require a real browser (behind a "
        "WAF/bot check, or JS-rendered). One service, many **sites** — pick one with the `site` "
        "field in **POST /get-jobs**; see **GET /sites**. Data is fetched live via headless "
        "Chromium (Playwright)."
    ),
    lifespan=lifespan,
)


@app.exception_handler(SiteError)
async def _error_handler(request, exc: SiteError):
    return JSONResponse(status_code=exc.status, content={"detail": exc.message})


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/docs")


@app.get("/health", tags=["meta"])
async def health() -> dict:
    return {"status": "ok"}


@app.get("/sites", tags=["helpers"])
async def sites() -> dict:
    """The career portals this service can search. `experimental` = subject to the site's bot
    defences; may return nothing if the site blocks headless browsing."""
    engine: BrowserEngine = app.state.engine
    return {"sites": engine.sites()}


@app.post("/get-jobs", response_model=SearchResponse, tags=["jobs"])
async def get_jobs(body: JobSearchRequest) -> SearchResponse:
    """Search one portal's job openings with filters (JSON body). Set `site` to pick which one.
    Paginates over the harvested list via `page` / `page_size`."""
    engine: BrowserEngine = app.state.engine
    result = await engine.search(body)
    resp = SearchResponse(
        request=body,
        site=result["site"],
        total=result["total"],
        total_pages=result["total_pages"],
        page=body.page,
        page_size=result["page_size"],
        next_page=result["next_page"],
        source=result["source"],
        fetched_at=result["fetched_at"],
        count=len(result["jobs"]),
        jobs=result["jobs"],
        notes=result["notes"],
    )
    resp.output_file = app.state.dump.save(resp)
    return resp


@app.get("/get-details/{job_id}", response_model=JobDetailResponse, tags=["jobs"])
async def get_details(
    job_id: str = Path(..., description="Job id/slug from a search result."),
    site: str = Query(..., examples=["servicenow"], description="Which site; see /sites."),
) -> JobDetailResponse:
    """Full record for one opening, including the apply link (and description where available)."""
    engine: BrowserEngine = app.state.engine
    detail = await engine.detail(site, job_id)
    return JobDetailResponse(job_id=detail.job_id, site=detail.site or site,
                             source=engine.last_source, fetched_at=datetime.now(), detail=detail)
