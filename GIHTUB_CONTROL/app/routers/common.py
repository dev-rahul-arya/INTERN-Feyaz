"""Shared bits for routers: path parameter types and documented error responses."""
from __future__ import annotations

from typing import Annotated

from fastapi import Path

from app.schemas import ErrorResponse

Owner = Annotated[str, Path(pattern=r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$",
                            description="Repository owner (user or organization)", examples=["octocat"])]
Repo = Annotated[str, Path(pattern=r"^[A-Za-z0-9_.-]{1,100}$", description="Repository name",
                           examples=["Hello-World"])]

ERRORS = {
    401: {"model": ErrorResponse, "description": "Not logged in, or the GitHub token is invalid"},
    403: {"model": ErrorResponse, "description": "Token lacks the required scope / permission"},
    404: {"model": ErrorResponse, "description": "Not found, or no access"},
    422: {"model": ErrorResponse, "description": "Invalid request (from this API or from GitHub)"},
    429: {"model": ErrorResponse, "description": "GitHub rate limit exhausted (see Retry-After)"},
    502: {"model": ErrorResponse, "description": "GitHub error or unreachable"},
}
