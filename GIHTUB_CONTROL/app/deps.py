"""FastAPI dependencies: DB session, current user (JWT bearer or cookie), per-user GitHub client."""
from __future__ import annotations

from typing import Any, Iterator

import httpx
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import User
from app.github_service import GitHubService
from app.schemas import APIResponse
from app.security import TokenCipher, decode_session_token

bearer_scheme = HTTPBearer(auto_error=False, scheme_name="SessionJWT",
                           description="Paste the `access_token` from /auth/pat or /auth/github/callback")


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_http(request: Request) -> httpx.AsyncClient:
    return request.app.state.http


def get_cipher(request: Request) -> TokenCipher:
    return request.app.state.cipher


def get_db(request: Request) -> Iterator[Session]:
    db = request.app.state.session_factory()
    try:
        yield db
    finally:
        db.close()


def endpoint_name(request: Request) -> str:
    route = request.scope.get("route")
    return f"{request.method} {getattr(route, 'path', request.url.path)}"


def envelope(request: Request, data: Any, gh: GitHubService | None = None) -> APIResponse[Any]:
    return APIResponse[Any](endpoint=endpoint_name(request),
                            rate_limit=gh.rate_limit_info() if gh else None, data=data)


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    token = credentials.credentials if credentials else request.cookies.get(settings.cookie_name)
    if not token:
        raise HTTPException(401, "Not authenticated: log in via /auth/github/login or /auth/pat, "
                                 "then send 'Authorization: Bearer <access_token>'",
                            headers={"WWW-Authenticate": "Bearer"})
    payload = decode_session_token(settings, token)
    if not payload:
        raise HTTPException(401, "Session token is invalid or expired; log in again",
                            headers={"WWW-Authenticate": "Bearer"})
    user = db.get(User, int(payload["sub"]))
    if not user or user.token_version != payload.get("ver"):
        raise HTTPException(401, "Session has been logged out; log in again",
                            headers={"WWW-Authenticate": "Bearer"})
    return user


class GitHubContext:
    """What every GitHub-backed endpoint needs: the user's client + a response builder."""

    def __init__(self, request: Request, user: User, gh: GitHubService):
        self.request = request
        self.user = user
        self.gh = gh

    def ok(self, data: Any) -> APIResponse[Any]:
        return envelope(self.request, data, self.gh)


def get_github(
    request: Request,
    user: User = Depends(get_current_user),
    cipher: TokenCipher = Depends(get_cipher),
    http: httpx.AsyncClient = Depends(get_http),
    settings: Settings = Depends(get_settings),
) -> GitHubContext:
    token = cipher.decrypt(user.token_encrypted) if user.token_encrypted else None
    if not token:
        raise HTTPException(401, "No usable GitHub token stored for this account (it was removed, or "
                                 "FERNET_KEY changed); log in again")
    gh = GitHubService(http, token, settings, request.app.state.rate_limits, user_key=user.id)
    gh._login = user.login
    return GitHubContext(request, user, gh)
