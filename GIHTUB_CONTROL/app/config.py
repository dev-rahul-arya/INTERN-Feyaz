"""Settings loaded from environment variables / `.env` (OAuth client, Fernet key, JWT secret, DB).

Generate the two secrets with:  python -m app.config
"""
from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

logger = logging.getLogger("github_connector.config")

DEFAULT_SCOPES = "repo user workflow read:org gist"


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in ("1", "true", "yes", "on")


def _list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


@dataclass
class Settings:
    # GitHub OAuth App (https://github.com/settings/developers)
    github_client_id: str = field(default_factory=lambda: os.getenv("GITHUB_CLIENT_ID", ""))
    github_client_secret: str = field(default_factory=lambda: os.getenv("GITHUB_CLIENT_SECRET", ""))
    github_redirect_uri: str = field(default_factory=lambda: os.getenv(
        "GITHUB_OAUTH_REDIRECT_URI", "http://localhost:8000/auth/github/callback"))
    github_scopes: str = field(default_factory=lambda: os.getenv("GITHUB_OAUTH_SCOPES", DEFAULT_SCOPES))
    github_api_url: str = field(default_factory=lambda: os.getenv("GITHUB_API_URL", "https://api.github.com"))
    github_oauth_url: str = field(default_factory=lambda: os.getenv("GITHUB_OAUTH_URL", "https://github.com"))

    # Security
    fernet_key: str = field(default_factory=lambda: os.getenv("FERNET_KEY", ""))
    jwt_secret: str = field(default_factory=lambda: os.getenv("JWT_SECRET", ""))
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = field(default_factory=lambda: int(os.getenv("JWT_EXPIRE_MINUTES", "60")))
    cookie_name: str = field(default_factory=lambda: os.getenv("SESSION_COOKIE_NAME", "gh_connector_session"))
    cookie_secure: bool = field(default_factory=lambda: _bool("COOKIE_SECURE", False))

    # App
    database_url: str = field(default_factory=lambda: os.getenv(
        "DATABASE_URL", f"sqlite:///{PROJECT_ROOT / 'github_connector.db'}"))
    frontend_url: str = field(default_factory=lambda: os.getenv("FRONTEND_URL", ""))
    cors_origins: list[str] = field(default_factory=lambda: _list("CORS_ORIGINS", "http://localhost:3000"))
    request_timeout: float = field(default_factory=lambda: float(os.getenv("GITHUB_TIMEOUT_SECONDS", "30")))

    def __post_init__(self):
        # Missing secrets: generate throwaway ones so the app still starts in development.
        # Stored tokens become unreadable after a restart, so set real values in .env.
        if not self.fernet_key:
            from cryptography.fernet import Fernet
            self.fernet_key = Fernet.generate_key().decode()
            logger.warning("FERNET_KEY not set - using a temporary key. Run `python -m app.config` "
                           "and put the result in .env, or stored tokens are lost on restart.")
        if not self.jwt_secret:
            self.jwt_secret = secrets.token_urlsafe(48)
            logger.warning("JWT_SECRET not set - using a temporary secret; sessions end on restart.")

    @property
    def oauth_configured(self) -> bool:
        return bool(self.github_client_id and self.github_client_secret)

    @property
    def scope_list(self) -> list[str]:
        return self.github_scopes.replace(",", " ").split()


def generate_secrets() -> str:
    from cryptography.fernet import Fernet
    return f"FERNET_KEY={Fernet.generate_key().decode()}\nJWT_SECRET={secrets.token_urlsafe(48)}"


if __name__ == "__main__":
    print(generate_secrets())
