"""Fernet token encryption at rest + this API's own session JWTs and OAuth `state` values."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.config import Settings


class TokenCipher:
    """Encrypts GitHub access tokens before they touch the database."""

    def __init__(self, key: str):
        self._fernet = Fernet(key.encode() if isinstance(key, str) else key)

    def encrypt(self, token: str) -> str:
        return self._fernet.encrypt(token.encode()).decode()

    def decrypt(self, value: str) -> str | None:
        try:
            return self._fernet.decrypt(value.encode()).decode()
        except (InvalidToken, ValueError):
            return None


def create_session_token(settings: Settings, user_id: int, login: str, version: int) -> tuple[str, datetime]:
    expires = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes)
    payload = {"sub": str(user_id), "login": login, "ver": version, "typ": "session",
               "exp": expires, "iat": datetime.now(timezone.utc)}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm), expires


def decode_session_token(settings: Settings, token: str) -> dict | None:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        return None
    return payload if payload.get("typ") == "session" else None


def create_oauth_state(settings: Settings, redirect_to: str | None) -> tuple[str, str]:
    """Signed, 10-minute `state` bound to a nonce that is also stored in a cookie (CSRF protection)."""
    nonce = secrets.token_urlsafe(16)
    payload = {"typ": "oauth_state", "nonce": nonce, "redirect_to": redirect_to,
               "exp": datetime.now(timezone.utc) + timedelta(minutes=10)}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm), nonce


def verify_oauth_state(settings: Settings, state: str, nonce_cookie: str | None) -> dict | None:
    try:
        payload = jwt.decode(state, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        return None
    if payload.get("typ") != "oauth_state" or not nonce_cookie:
        return None
    if not secrets.compare_digest(payload.get("nonce", ""), nonce_cookie):
        return None
    return payload
