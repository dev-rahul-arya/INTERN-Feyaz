"""Test fixtures: the app wired to a fake GitHub (httpx.MockTransport), in-memory SQLite."""
import json
import os
import time

os.environ.setdefault("DATABASE_URL", "sqlite://")  # app.main builds a default app on import

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

TOKEN = "ghp_testtoken_0123456789abcdefghijklmnop"
ALL_SCOPES = "repo, user, workflow, read:org, gist"
USER = {"id": 1001, "login": "octo", "name": "Octo Cat", "bio": "hi", "avatar_url": "https://a/1",
        "html_url": "https://github.com/octo", "public_repos": 3, "total_private_repos": 2, "followers": 7}


class FakeGitHub:
    """Routes keyed by (METHOD, path) for api.github.com, or (METHOD, host+path) for other hosts."""

    def __init__(self):
        self.routes: dict = {}
        self.calls: list[httpx.Request] = []
        self.rate = {"x-ratelimit-limit": "5000", "x-ratelimit-remaining": "4999", "x-ratelimit-used": "1",
                     "x-ratelimit-reset": str(int(time.time()) + 3600), "x-ratelimit-resource": "core"}

    def on(self, method, path, status=200, json=None, headers=None, content=None, handler=None):
        self.routes[(method.upper(), path)] = dict(status=status, json=json, headers=headers or {},
                                                   content=content, handler=handler)

    @staticmethod
    def key(request: httpx.Request):
        url = request.url
        return request.method, url.path if url.host == "api.github.com" else f"{url.host}{url.path}"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        api = request.url.host == "api.github.com"
        route = self.routes.get(self.key(request))
        if route is None:
            return httpx.Response(404, json={"message": "Not Found"}, headers=self.rate if api else {})
        if route["handler"]:
            return route["handler"](request)
        headers = {**(self.rate if api else {}), **route["headers"]}
        if route["content"] is not None:
            return httpx.Response(route["status"], content=route["content"], headers=headers)
        if route["json"] is None:
            return httpx.Response(route["status"], headers=headers)
        return httpx.Response(route["status"], json=route["json"], headers=headers)

    def requests(self, method, path):
        return [r for r in self.calls if self.key(r) == (method.upper(), path)]

    def body(self, method, path):
        reqs = self.requests(method, path)
        assert reqs, f"{method} {path} was never called"
        return json.loads(reqs[-1].content)


@pytest.fixture
def settings():
    return Settings(database_url="sqlite://", fernet_key=Fernet.generate_key().decode(),
                    jwt_secret="test-secret-" + "x" * 40, github_client_id="cid", github_client_secret="csecret",
                    github_redirect_uri="http://testserver/auth/github/callback", frontend_url="",
                    cors_origins=[])


@pytest.fixture
def fake():
    f = FakeGitHub()
    f.on("GET", "/user", json=USER, headers={"x-oauth-scopes": ALL_SCOPES})
    return f


@pytest.fixture
def app(settings, fake):
    return create_app(settings, transport=httpx.MockTransport(fake))


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def auth_client(client):
    r = client.post("/auth/pat", json={"token": TOKEN})
    assert r.status_code == 200, r.text
    client.cookies.clear()  # authenticate with the bearer header only
    client.headers["Authorization"] = f"Bearer {r.json()['data']['access_token']}"
    return client
