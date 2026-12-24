"""FastAPI app: CORS, error handling, router registration.

Run:   uvicorn app.main:app --reload
Docs:  http://localhost:8000/docs
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings
from app.database import make_session_factory
from app.deps import endpoint_name
from app.github_service import GitHubAPIError, default_headers
from app.routers import actions, auth, collaboration, profile, repos
from app.schemas import ErrorDetail, ErrorResponse
from app.security import TokenCipher

logger = logging.getLogger("github_connector")

DESCRIPTION = """
Multi-user backend to control GitHub profiles, repositories and GitHub Actions.

**How to use from this page**
1. Log in: open [/auth/github/login](/auth/github/login) in a new browser tab (OAuth), **or** call
   `POST /auth/pat` below with a Personal Access Token.
2. Copy `data.access_token` from the response, click **Authorize** (top right) and paste it.
   (After an OAuth login in this browser, the session cookie also works on its own.)
3. Call any endpoint. Inputs are JSON bodies; list endpoints also have a `GET` variant with query params.

Every response has the same envelope: `status`, `last_run_time`, `endpoint`, `rate_limit`, `data`
(or `error` when `status` is `"error"`).
"""

TAGS = [
    {"name": "Auth", "description": "GitHub OAuth login (primary), Personal Access Token login (fallback), session"},
    {"name": "Profile", "description": "Profile details, activity, status, stats, profile update and Profile README"},
    {"name": "Repositories", "description": "All accessible repos, title/description/visibility/topics"},
    {"name": "Repository Contents", "description": "Browse, read, create, update and delete files"},
    {"name": "Branches", "description": "List and create branches"},
    {"name": "GitHub Actions", "description": "Workflows, dispatch, runs, cancel / re-run, jobs and logs"},
    {"name": "Issues", "description": "List and create issues"},
    {"name": "Pull Requests", "description": "List, open and merge pull requests"},
    {"name": "Releases", "description": "List and create releases"},
    {"name": "Meta", "description": "Service status"},
]


def error_response(request: Request, status: int, message: str, details=None, documentation_url=None,
                   headers: dict | None = None) -> JSONResponse:
    body = ErrorResponse(endpoint=endpoint_name(request),
                         error=ErrorDetail(code=status, message=str(message), details=details,
                                           documentation_url=documentation_url))
    return JSONResponse(body.model_dump(mode="json"), status_code=status, headers=headers)


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.http = httpx.AsyncClient(timeout=settings.request_timeout, transport=transport,
                                           headers=default_headers())
        try:
            yield
        finally:
            await app.state.http.aclose()

    app = FastAPI(title="GitHub Connector API", version="1.0.0", description=DESCRIPTION, openapi_tags=TAGS,
                  lifespan=lifespan, swagger_ui_parameters={"persistAuthorization": True})
    app.state.settings = settings
    app.state.session_factory = make_session_factory(settings.database_url)
    app.state.cipher = TokenCipher(settings.fernet_key)
    app.state.rate_limits = {}

    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])

    @app.exception_handler(GitHubAPIError)
    async def _github_error(request: Request, exc: GitHubAPIError):
        return error_response(request, exc.status_code, exc.message, exc.details, exc.documentation_url, exc.headers)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        return error_response(request, exc.status_code, exc.detail, headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        return error_response(request, 422, "Request validation failed", jsonable_encoder(exc.errors()))

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        logger.exception("Unhandled error on %s", request.url.path)
        return error_response(request, 500, "Internal server error")

    for module in (auth, profile, repos, actions, collaboration):
        app.include_router(module.router)

    @app.get("/", tags=["Meta"], summary="Service info")
    async def root():
        return {"service": "GitHub Connector API", "status": "online", "docs": "/docs",
                "oauth_configured": settings.oauth_configured,
                "login": {"oauth": "/auth/github/login", "pat": "POST /auth/pat"}}

    @app.get("/health", tags=["Meta"], summary="Health check")
    async def health():
        return {"status": "healthy"}

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000)
