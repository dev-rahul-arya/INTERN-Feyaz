"""FastAPI service that auto-fills job application forms with Playwright, with Swagger UI.

Flow: take a job's apply_url (from the scrapers) + an applicant profile, drive a real browser to
the form, and fill every field it can match. The ``submission_status`` flag decides the last step:

    submission_status = false (default)  ->  fill to the end, DO NOT click Submit (safe).
    submission_status = true             ->  also click Submit — but ONLY if the server was started
                                             with ALLOW_REAL_SUBMIT=true. Otherwise it stays fill-only.

Applicant data comes from profile.json (PROFILE_PATH), and any field can be overridden per request
via the `profile` object in the POST body.

Run:  uvicorn app.main:app --reload --loop asyncio   (asyncio loop REQUIRED for Playwright)
Docs: http://127.0.0.1:8000/docs
"""

import logging
import secrets
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.base import ApplyEngine, ApplyError
from app.config import get_settings
from app.models import (
    ApplyRequest,
    ApplyResponse,
    LLMConfigRequest,
    LLMConfigResponse,
    LoginRequest,
    LoginResponse,
    LoginResult,
)
from app.profile import ProfileStore, effective_submission_status
from app.registry import build_registry
from app.storage import DevDump


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(level=settings.log_level,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    engine = ApplyEngine(settings, build_registry())
    await engine.start()
    app.state.engine = engine
    app.state.profiles = ProfileStore(settings.profile_path)
    app.state.dump = DevDump(settings)
    app.state.dump.prune()
    app.state.settings = settings
    try:
        yield
    finally:
        await engine.stop()


app = FastAPI(
    title="Auto-Apply (form-fill) API",
    version="0.1.0",
    description=(
        "Auto-fills job application forms via a headless browser. Give it a job's **apply_url** "
        "and it fills every field it can match from your **profile.json**. The **submission_status** "
        "flag gates the last step: `false` (default) fills to the end but never clicks Submit; "
        "`true` also submits — and only when the server runs with `ALLOW_REAL_SUBMIT=true`. "
        "Pick the portal with `site` (see **GET /sites**)."
    ),
    lifespan=lifespan,
)


@app.exception_handler(ApplyError)
async def _error_handler(request, exc: ApplyError):
    return JSONResponse(status_code=exc.status, content={"detail": exc.message})


async def require_api_token(
    request: Request,
    x_api_token: str | None = Header(None, description="API token (if the server is secured)."),
    authorization: str | None = Header(None),
) -> None:
    """Guard for sensitive endpoints. When API_TOKEN is set, require it via `X-API-Token` or
    `Authorization: Bearer <token>`; when unset, endpoints are open (local/dev)."""
    expected = request.app.state.settings.api_token
    if not expected:
        return
    provided = x_api_token
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=401,
                            detail="Missing/invalid API token (send X-API-Token or Authorization: Bearer).")


# Applied to every state-changing / data-revealing route below.
_auth = [Depends(require_api_token)]


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/docs")


@app.get("/health", tags=["meta"])
async def health() -> dict:
    s = app.state.settings
    return {"status": "ok", "allow_real_submit": s.allow_real_submit,
            "auth_enabled": bool(s.api_token), "profile_loaded": app.state.profiles.loaded}


@app.get("/sites", tags=["helpers"])
async def sites() -> dict:
    """Portals this service can auto-apply to. `login_required`/`experimental` flag the ones that
    need an account (set `credentials.<site>` in the profile)."""
    engine: ApplyEngine = app.state.engine
    return {"sites": engine.sites()}


@app.get("/profile", tags=["helpers"], dependencies=_auth)
async def profile() -> dict:
    """The applicant profile currently loaded (from profile.json), with credentials redacted."""
    store: ProfileStore = app.state.profiles
    data = store.merged(None)
    if "credentials" in data:
        data["credentials"] = {k: "***" for k in (data.get("credentials") or {})}
    return {"loaded": store.loaded, "profile": data}


@app.get("/config/llm", response_model=LLMConfigResponse, tags=["config"], dependencies=_auth)
async def get_llm_config() -> LLMConfigResponse:
    """Current LLM answerer config (Groq key shown masked)."""
    engine: ApplyEngine = app.state.engine
    return LLMConfigResponse(**engine.llm_status())


@app.post("/config/llm", response_model=LLMConfigResponse, tags=["config"], dependencies=_auth)
async def set_llm_config(body: LLMConfigRequest) -> LLMConfigResponse:
    """Add your own Groq API key (and optionally model/backend). It is persisted to `.env`
    (gitignored) and used immediately — no restart. The key is never echoed back in full."""
    engine: ApplyEngine = app.state.engine
    status = engine.set_llm_config(groq_api_key=body.groq_api_key,
                                   groq_model=body.groq_model, backend=body.backend)
    return LLMConfigResponse(**status)


@app.get("/sessions", tags=["session"], dependencies=_auth)
async def sessions() -> dict:
    """Which sites currently have a saved login session (reused automatically on /apply)."""
    engine: ApplyEngine = app.state.engine
    return {"sessions": engine.sessions()}


@app.post("/login", response_model=LoginResponse, tags=["session"], dependencies=_auth)
async def login(body: LoginRequest) -> LoginResponse:
    """Log in to a site ONCE and save the session (cookies + tokens) to `sessions/<site>.json`;
    later `/apply` runs load it automatically so they're already authenticated. Uses
    `credentials.<site>` from the profile; for captcha/OTP, set `headful: true` and a
    `manual_wait_s` window to finish the sign-in by hand before the session is captured."""
    engine: ApplyEngine = app.state.engine
    store: ProfileStore = app.state.profiles
    merged = store.merged(body.profile)
    data = await engine.login(body.site, merged, body.login_url, body.headful, body.manual_wait_s)
    return LoginResponse(request=body, fetched_at=datetime.now(),
                         result=LoginResult(site=body.site, **data))


@app.post("/apply", response_model=ApplyResponse, tags=["apply"], dependencies=_auth)
async def apply(body: ApplyRequest) -> ApplyResponse:
    """Fill one application form. By default (`submission_status` false/omitted) the form is filled
    to the end and the Submit button is located but NOT clicked — a screenshot of the completed
    form is saved so you can verify it. Fields come from profile.json, overridable via `profile`."""
    engine: ApplyEngine = app.state.engine
    store: ProfileStore = app.state.profiles

    merged = store.merged(body.profile)
    status = effective_submission_status(merged, body.submission_status)
    result = await engine.apply(body, merged, status)

    resp = ApplyResponse(request=body, source="live", fetched_at=datetime.now(), result=result)
    resp.output_file = app.state.dump.save(resp)
    return resp
