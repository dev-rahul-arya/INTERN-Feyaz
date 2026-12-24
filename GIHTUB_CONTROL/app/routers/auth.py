"""Authentication: GitHub OAuth web flow (primary), Personal Access Token (fallback), session info, logout."""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import User
from app.deps import envelope, get_cipher, get_current_user, get_db, get_http, get_settings
from app.github_service import GitHubAPIError, GitHubService, default_headers
from app.routers.common import ERRORS
from app.schemas import APIResponse, LogoutRequest, LogoutResult, PATLoginRequest, SessionToken, UserInfo
from app.security import TokenCipher, create_oauth_state, create_session_token, verify_oauth_state

router = APIRouter(prefix="/auth", tags=["Auth"], responses=ERRORS)

NONCE_COOKIE = "gh_oauth_nonce"
# A granted scope also covers these narrower ones.
SCOPE_PARENTS = {"public_repo": "repo", "repo:status": "repo", "read:user": "user", "user:email": "user",
                 "user:follow": "user", "read:org": "admin:org"}


def missing_scopes(required: list[str], granted: list[str]) -> list[str]:
    have = set(granted)
    if "write:org" in have:
        have.add("read:org")
    return [s for s in required if s not in have and SCOPE_PARENTS.get(s) not in have]


def user_info(user: User) -> UserInfo:
    return UserInfo(id=user.id, github_id=user.github_id, login=user.login, name=user.name,
                    avatar_url=user.avatar_url, auth_method=user.token_type,
                    scopes=[s for s in user.scopes.split(",") if s], created_at=user.created_at,
                    last_login_at=user.last_login_at)


def set_session_cookie(response, settings: Settings, token: str):
    response.set_cookie(settings.cookie_name, token, max_age=settings.jwt_expire_minutes * 60,
                        httponly=True, secure=settings.cookie_secure, samesite="lax", path="/")


async def complete_login(token: str, method: str, *, db: Session, cipher: TokenCipher,
                         http: httpx.AsyncClient, settings: Settings) -> SessionToken:
    """Validate a GitHub token, store it encrypted, and issue this API's session JWT."""
    gh = GitHubService(http, token, settings)
    try:
        resp = await gh.request("GET", "/user")
    except GitHubAPIError as e:
        if e.status_code == 401:
            raise HTTPException(401, "GitHub rejected this token (invalid, expired or revoked)") from None
        raise
    profile = resp.json()
    scopes_header = resp.headers.get("x-oauth-scopes")
    granted = [s.strip() for s in (scopes_header or "").split(",") if s.strip()]

    user = db.scalar(select(User).where(User.github_id == profile["id"]))
    if user is None:
        user = User(github_id=profile["id"], login=profile["login"], token_version=0)
        db.add(user)
    user.login = profile["login"]
    user.name = profile.get("name")
    user.avatar_url = profile.get("avatar_url")
    user.token_encrypted = cipher.encrypt(token)
    user.token_type = method
    user.scopes = ",".join(granted)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)

    jwt_token, expires = create_session_token(settings, user.id, user.login, user.token_version)
    return SessionToken(
        access_token=jwt_token, expires_at=expires,
        expires_in=int((expires - datetime.now(timezone.utc)).total_seconds()),
        user=user_info(user),
        # Fine-grained PATs don't report scopes, so only check when GitHub sent the header.
        missing_scopes=missing_scopes(settings.scope_list, granted) if scopes_header is not None else [],
    )


def _safe_redirect(target: str | None, settings: Settings) -> str | None:
    """Only allow redirects to this app (relative paths) or the configured FRONTEND_URL."""
    if not target:
        return None
    if target.startswith("/") and not target.startswith("//"):
        return target
    if settings.frontend_url and target.startswith(settings.frontend_url.rstrip("/")):
        return target
    raise HTTPException(400, "redirect_to must be a relative path or start with FRONTEND_URL")


@router.get(
    "/github/login",
    summary="Login with GitHub (OAuth redirect)",
    description="Redirects to GitHub's consent screen. **Open this URL directly in the browser** "
                "(e.g. http://localhost:8000/auth/github/login) - Swagger's *Try it out* cannot follow "
                "a redirect to github.com. After approval GitHub calls `/auth/github/callback`.",
    status_code=307,
    response_class=RedirectResponse,
    responses={503: {"description": "OAuth app not configured"}},
)
async def github_login(
    redirect_to: str | None = Query(None, description="Where to send the browser after login "
                                                      "(relative path or a FRONTEND_URL page)"),
    settings: Settings = Depends(get_settings),
):
    if not settings.oauth_configured:
        raise HTTPException(503, "GitHub OAuth is not configured: set GITHUB_CLIENT_ID and "
                                 "GITHUB_CLIENT_SECRET in .env, or use POST /auth/pat")
    state, nonce = create_oauth_state(settings, _safe_redirect(redirect_to, settings))
    params = {"client_id": settings.github_client_id, "redirect_uri": settings.github_redirect_uri,
              "scope": " ".join(settings.scope_list), "state": state, "allow_signup": "true"}
    response = RedirectResponse(f"{settings.github_oauth_url}/login/oauth/authorize?{urlencode(params)}",
                                status_code=307)
    response.set_cookie(NONCE_COOKIE, nonce, max_age=600, httponly=True, secure=settings.cookie_secure,
                        samesite="lax", path="/auth/github")
    return response


@router.get(
    "/github/callback",
    response_model=APIResponse[SessionToken],
    summary="OAuth callback (GitHub redirects here)",
    description="Exchanges the authorization `code` for an access token, stores it **encrypted**, and "
                "returns this API's session JWT (also set as an HttpOnly cookie). The raw GitHub token "
                "never leaves the backend. Redirects to `redirect_to` / FRONTEND_URL when configured.",
)
async def github_callback(
    request: Request,
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
    error_description: str | None = Query(None),
    db: Session = Depends(get_db),
    cipher: TokenCipher = Depends(get_cipher),
    http: httpx.AsyncClient = Depends(get_http),
    settings: Settings = Depends(get_settings),
):
    if error:
        raise HTTPException(400, f"GitHub authorization was not granted: {error_description or error}")
    if not code or not state:
        raise HTTPException(400, "Missing `code` or `state`; start again at /auth/github/login")
    if not settings.oauth_configured:
        raise HTTPException(503, "GitHub OAuth is not configured")
    state_data = verify_oauth_state(settings, state, request.cookies.get(NONCE_COOKIE))
    if not state_data:
        raise HTTPException(400, "Invalid or expired OAuth state; start again at /auth/github/login")

    try:
        resp = await http.post(
            f"{settings.github_oauth_url}/login/oauth/access_token",
            data={"client_id": settings.github_client_id, "client_secret": settings.github_client_secret,
                  "code": code, "redirect_uri": settings.github_redirect_uri},
            headers={**default_headers(), "Accept": "application/json"},
        )
        payload = resp.json()
    except (httpx.HTTPError, ValueError) as e:
        raise HTTPException(502, f"Token exchange with GitHub failed: {e}") from None
    if resp.status_code >= 400 or "access_token" not in payload:
        raise HTTPException(400, "GitHub refused the code: " +
                            str(payload.get("error_description") or payload.get("error") or resp.status_code))

    session = await complete_login(payload["access_token"], "oauth", db=db, cipher=cipher, http=http,
                                   settings=settings)
    target = state_data.get("redirect_to") or settings.frontend_url or None
    if target:
        response = RedirectResponse(target, status_code=303)
    else:
        response = JSONResponse(envelope(request, session).model_dump(mode="json"))
    set_session_cookie(response, settings, session.access_token)
    response.delete_cookie(NONCE_COOKIE, path="/auth/github")
    return response


@router.post(
    "/pat",
    response_model=APIResponse[SessionToken],
    summary="Login with a Personal Access Token",
    description="Fallback for power users: paste a classic PAT (scopes: repo, user, workflow, read:org, "
                "gist; delete_repo optional). It is validated against GitHub, stored encrypted, and a "
                "session JWT is returned. Copy `data.access_token` into **Authorize** above.",
)
async def pat_login(
    request: Request,
    body: PATLoginRequest = Body(...),
    db: Session = Depends(get_db),
    cipher: TokenCipher = Depends(get_cipher),
    http: httpx.AsyncClient = Depends(get_http),
    settings: Settings = Depends(get_settings),
):
    session = await complete_login(body.token.strip(), "pat", db=db, cipher=cipher, http=http, settings=settings)
    response = JSONResponse(envelope(request, session).model_dump(mode="json"))
    set_session_cookie(response, settings, session.access_token)
    return response


@router.get("/me", response_model=APIResponse[UserInfo], summary="Current session user",
            description="Who is logged in, how (oauth / pat), and which GitHub scopes the token has.")
async def me(request: Request, user: User = Depends(get_current_user)):
    return envelope(request, user_info(user))


@router.post(
    "/logout",
    response_model=APIResponse[LogoutResult],
    summary="Logout (invalidate all sessions)",
    description="Invalidates every session JWT of this user. With `forget_github_token: true` the stored "
                "GitHub token is deleted too (and revoked at GitHub for OAuth logins).",
)
async def logout(
    request: Request,
    body: LogoutRequest = Body(default_factory=LogoutRequest),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    cipher: TokenCipher = Depends(get_cipher),
    http: httpx.AsyncClient = Depends(get_http),
    settings: Settings = Depends(get_settings),
):
    if body.forget_github_token:
        token = cipher.decrypt(user.token_encrypted) if user.token_encrypted else None
        if token and user.token_type == "oauth" and settings.oauth_configured:
            try:  # best effort: revoke the OAuth grant at GitHub
                await http.request("DELETE", f"{settings.github_api_url}/applications/{settings.github_client_id}/token",
                                   auth=(settings.github_client_id, settings.github_client_secret),
                                   json={"access_token": token},
                                   headers={**default_headers(), "Accept": "application/vnd.github+json"})
            except httpx.HTTPError:
                pass
        user.token_encrypted = None
    user.token_version += 1
    db.commit()
    response = JSONResponse(envelope(request, LogoutResult(github_token_forgotten=body.forget_github_token))
                            .model_dump(mode="json"))
    response.delete_cookie(settings.cookie_name, path="/")
    return response
