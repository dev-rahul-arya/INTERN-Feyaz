"""Async GitHub REST/GraphQL client (httpx) used per request with the signed-in user's token.

Handles pagination via Link headers, maps GitHub errors to clean HTTP errors, and tracks
X-RateLimit-* headers per user so calls stop early (HTTP 429) once a quota is exhausted.
"""
from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import httpx

from app.config import Settings

JSON_ACCEPT = "application/vnd.github+json"
RAW_ACCEPT = "application/vnd.github.raw"
API_VERSION = "2022-11-28"
MAX_PAGES = 50


class GitHubAPIError(Exception):
    def __init__(self, status_code: int, message: str, details: Any = None,
                 documentation_url: str | None = None, headers: dict[str, str] | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.details = details
        self.documentation_url = documentation_url
        self.headers = headers or {}


@dataclass
class PageResult:
    items: list
    page: int
    per_page: int
    next_page: int | None
    total_count: int | None = None


def default_headers() -> dict[str, str]:
    return {"User-Agent": "github-connector", "X-GitHub-Api-Version": API_VERSION}


def _next_link(link_header: str | None) -> str | None:
    for part in (link_header or "").split(","):
        if 'rel="next"' in part:
            return part[part.find("<") + 1: part.find(">")]
    return None


def _page_of(url: str | None) -> int | None:
    if not url:
        return None
    values = parse_qs(urlparse(url).query).get("page")
    return int(values[0]) if values else None


def _resource_for(path: str) -> str:
    if path.rstrip("/").endswith("/graphql"):
        return "graphql"
    if "/search/" in path:
        return "search"
    return "core"


def quote_path(path: str) -> str:
    return quote(path.strip("/"), safe="/")


class GitHubService:
    def __init__(self, http: httpx.AsyncClient, token: str, settings: Settings,
                 rate_store: dict | None = None, user_key: Any = None):
        self.http = http
        self.token = token
        self.base_url = settings.github_api_url.rstrip("/")
        self.rate_store = rate_store if rate_store is not None else {}
        self.user_key = user_key
        self.last_rate: dict | None = None
        self._login: str | None = None

    # -- rate limit --------------------------------------------------------- #
    def _check_rate_limit(self, resource: str):
        info = self.rate_store.get((self.user_key, resource))
        if info and info["remaining"] == 0 and info["reset"] > time.time():
            wait = int(info["reset"] - time.time()) + 1
            raise GitHubAPIError(429, f"GitHub '{resource}' rate limit exhausted; resets at "
                                      f"{_iso(info['reset'])}", headers={"Retry-After": str(wait)})

    def _record_rate_limit(self, resp: httpx.Response):
        h = resp.headers
        if "x-ratelimit-remaining" not in h:
            return
        info = {
            "resource": h.get("x-ratelimit-resource", "core"),
            "limit": int(h.get("x-ratelimit-limit", 0)),
            "remaining": int(h["x-ratelimit-remaining"]),
            "used": int(h.get("x-ratelimit-used", 0)),
            "reset": int(h.get("x-ratelimit-reset", 0)),
        }
        self.rate_store[(self.user_key, info["resource"])] = info
        self.last_rate = info

    def rate_limit_info(self) -> dict | None:
        if not self.last_rate:
            return None
        r = self.last_rate
        return {"resource": r["resource"], "limit": r["limit"], "remaining": r["remaining"],
                "used": r["used"], "reset_at": _iso(r["reset"])}

    # -- core request ------------------------------------------------------- #
    def _url(self, path: str) -> str:
        return path if path.startswith("http") else f"{self.base_url}/{path.lstrip('/')}"

    async def request(self, method: str, path: str, *, params: dict | None = None, json: Any = None,
                      accept: str = JSON_ACCEPT, follow_redirects: bool = True,
                      allow_status: tuple[int, ...] = ()) -> httpx.Response:
        self._check_rate_limit(_resource_for(path))
        headers = {**default_headers(), "Accept": accept, "Authorization": f"Bearer {self.token}"}
        clean = {k: v for k, v in (params or {}).items() if v is not None} or None
        try:
            resp = await self.http.request(method, self._url(path), params=clean, json=json,
                                           headers=headers, follow_redirects=follow_redirects)
        except httpx.TimeoutException:
            raise GitHubAPIError(504, "GitHub did not respond in time") from None
        except httpx.HTTPError as e:
            raise GitHubAPIError(502, f"Could not reach GitHub: {e}") from None
        self._record_rate_limit(resp)
        if resp.status_code >= 400 and resp.status_code not in allow_status:
            raise error_from_response(resp)
        return resp

    async def get(self, path: str, **params) -> Any:
        return _json(await self.request("GET", path, params=params))

    async def post(self, path: str, body: Any = None) -> Any:
        return _json(await self.request("POST", path, json=body))

    async def patch(self, path: str, body: Any = None) -> Any:
        return _json(await self.request("PATCH", path, json=body))

    async def put(self, path: str, body: Any = None) -> Any:
        return _json(await self.request("PUT", path, json=body))

    async def delete(self, path: str, body: Any = None) -> Any:
        return _json(await self.request("DELETE", path, json=body))

    async def paginate(self, path: str, params: dict | None = None, *, page: int = 1, per_page: int = 30,
                       fetch_all: bool = False, items_key: str | None = None) -> PageResult:
        start = 1 if fetch_all else page
        resp = await self.request("GET", path, params={**(params or {}), "per_page": per_page, "page": start})
        items: list = []
        total = None
        pages = 0
        while True:
            body = resp.json()
            if items_key:
                total = body.get("total_count", total)
                body = body.get(items_key, [])
            items.extend(body)
            pages += 1
            next_url = _next_link(resp.headers.get("link"))
            if not (fetch_all and next_url and pages < MAX_PAGES):
                break
            resp = await self.request("GET", next_url)
        return PageResult(items, start, per_page, _page_of(next_url), total)

    async def graphql(self, query: str, variables: dict | None = None) -> dict:
        body = _json(await self.request("POST", "/graphql", json={"query": query, "variables": variables or {}}))
        if body.get("errors") and not body.get("data"):
            raise GitHubAPIError(502, "GitHub GraphQL error: " +
                                 "; ".join(e.get("message", "") for e in body["errors"]), details=body["errors"])
        return body

    # -- helpers ------------------------------------------------------------ #
    async def login(self) -> str:
        if self._login is None:
            self._login = (await self.get("/user"))["login"]
        return self._login

    async def default_branch(self, owner: str, repo: str) -> str:
        return (await self.get(f"/repos/{owner}/{repo}"))["default_branch"]

    async def file_sha(self, owner: str, repo: str, path: str, ref: str | None) -> str | None:
        """Blob SHA of an existing file, or None if it does not exist."""
        resp = await self.request("GET", f"/repos/{owner}/{repo}/contents/{quote_path(path)}",
                                  params={"ref": ref}, allow_status=(404,))
        if resp.status_code == 404:
            return None
        data = resp.json()
        if isinstance(data, list):
            raise GitHubAPIError(422, f"'{path}' is a directory, not a file")
        return data.get("sha")

    async def read_content(self, owner: str, repo: str, path: str, ref: str | None) -> dict:
        """File (decoded text, or base64 for binary) or directory listing."""
        api_path = f"/repos/{owner}/{repo}/contents/{quote_path(path)}" if path.strip("/") else \
            f"/repos/{owner}/{repo}/contents"
        meta = await self.get(api_path, ref=ref)
        if isinstance(meta, list):
            entries = sorted(meta, key=lambda e: (e["type"] != "dir", e["name"].lower()))
            return {"type": "dir", "path": path.strip("/"), "name": path.strip("/").rsplit("/", 1)[-1] or None,
                    "entries": entries}
        result = {k: meta.get(k) for k in ("type", "path", "name", "sha", "size", "html_url", "download_url")}
        if meta.get("type") != "file":
            result["content"] = meta.get("target") or meta.get("submodule_git_url")
            return result
        if meta.get("content") and meta.get("encoding") == "base64":
            raw = base64.b64decode(meta["content"])
        else:  # files over 1 MB come back without inline content
            raw = (await self.request("GET", api_path, params={"ref": ref}, accept=RAW_ACCEPT)).content
        try:
            result["content"], result["encoding"] = raw.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            result["content"], result["encoding"] = base64.b64encode(raw).decode(), "base64"
        return result

    async def redirect_location(self, path: str) -> str:
        """For log endpoints: GitHub answers 302 with a short-lived download URL."""
        resp = await self.request("GET", path, follow_redirects=False)
        location = resp.headers.get("location")
        if resp.status_code not in (301, 302, 303, 307, 308) or not location:
            raise GitHubAPIError(502, f"Expected a redirect to the log download, got HTTP {resp.status_code}")
        return location

    async def download(self, url: str) -> bytes:
        """Fetch a pre-signed URL (no GitHub credentials are sent to it)."""
        try:
            resp = await self.http.get(url, headers={"User-Agent": "github-connector"}, follow_redirects=True)
        except httpx.HTTPError as e:
            raise GitHubAPIError(502, f"Could not download logs: {e}") from None
        if resp.status_code == 404:
            raise GitHubAPIError(404, "Logs not found (they may have expired)")
        if resp.status_code >= 400:
            raise GitHubAPIError(502, f"Log download failed with HTTP {resp.status_code}")
        return resp.content


def _json(resp: httpx.Response) -> Any:
    if resp.status_code == 204 or not resp.content:
        return None
    try:
        return resp.json()
    except ValueError:
        return {"raw": resp.text}


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def error_from_response(resp: httpx.Response) -> GitHubAPIError:
    try:
        payload = resp.json()
        if not isinstance(payload, dict):
            payload = {"message": str(payload)}
    except ValueError:
        payload = {"message": resp.text[:500] or resp.reason_phrase}
    status = resp.status_code
    message = payload.get("message") or resp.reason_phrase
    h = resp.headers
    docs = payload.get("documentation_url")

    if status in (403, 429) and (h.get("x-ratelimit-remaining") == "0" or "retry-after" in h
                                 or "rate limit" in message.lower()):
        retry = h.get("retry-after")
        if not retry and h.get("x-ratelimit-reset"):
            retry = str(max(1, int(h["x-ratelimit-reset"]) - int(time.time())))
        return GitHubAPIError(429, f"GitHub rate limit exceeded: {message}", documentation_url=docs,
                              headers={"Retry-After": retry or "60"})
    if status == 401:
        message += " - the stored GitHub token is invalid, expired or revoked; log in again"
    elif status == 403 and h.get("x-accepted-oauth-scopes"):
        message += f" (requires scope: {h['x-accepted-oauth-scopes']}; your token has: {h.get('x-oauth-scopes') or 'none'})"
    elif status == 404:
        message += " (it does not exist, or your token cannot access it)"
    elif status >= 500:
        return GitHubAPIError(502, f"GitHub server error {status}: {message}", documentation_url=docs)
    return GitHubAPIError(status, message, details=payload.get("errors"), documentation_url=docs)
