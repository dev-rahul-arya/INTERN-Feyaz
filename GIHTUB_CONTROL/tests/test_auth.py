from urllib.parse import parse_qs, urlparse

from app.database import User
from tests.conftest import TOKEN


def test_pat_login_returns_session_and_encrypts_token(client, app):
    r = client.post("/auth/pat", json={"token": TOKEN})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "success" and body["endpoint"] == "POST /auth/pat"
    data = body["data"]
    assert data["token_type"] == "bearer" and data["access_token"]
    assert data["user"]["login"] == "octo" and data["user"]["auth_method"] == "pat"
    assert data["missing_scopes"] == []
    assert TOKEN not in r.text  # the GitHub token never leaves the backend

    with app.state.session_factory() as db:
        user = db.query(User).one()
        assert user.token_encrypted != TOKEN
        assert app.state.cipher.decrypt(user.token_encrypted) == TOKEN


def test_pat_login_reports_missing_scopes(client, fake):
    fake.on("GET", "/user", json={"id": 1, "login": "octo"}, headers={"x-oauth-scopes": "public_repo"})
    data = client.post("/auth/pat", json={"token": TOKEN}).json()["data"]
    assert set(data["missing_scopes"]) == {"repo", "user", "workflow", "read:org", "gist"}


def test_invalid_pat_is_rejected(client, fake):
    fake.on("GET", "/user", status=401, json={"message": "Bad credentials"})
    r = client.post("/auth/pat", json={"token": TOKEN})
    assert r.status_code == 401
    assert r.json()["status"] == "error" and "rejected" in r.json()["error"]["message"]


def test_pat_body_validation_uses_error_envelope(client):
    r = client.post("/auth/pat", json={"token": "short"})
    assert r.status_code == 422
    assert r.json()["status"] == "error" and r.json()["error"]["details"]


def test_endpoints_require_login(client):
    r = client.get("/profile")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == 401


def test_me_and_logout_invalidates_session(auth_client):
    assert auth_client.get("/auth/me").json()["data"]["login"] == "octo"
    r = auth_client.post("/auth/logout", json={"forget_github_token": True})
    assert r.json()["data"] == {"logged_out": True, "github_token_forgotten": True}
    assert auth_client.get("/auth/me").status_code == 401


def test_oauth_login_redirects_to_github(client):
    r = client.get("/auth/github/login", follow_redirects=False)
    assert r.status_code == 307
    url = urlparse(r.headers["location"])
    q = parse_qs(url.query)
    assert url.netloc == "github.com" and url.path == "/login/oauth/authorize"
    assert q["client_id"] == ["cid"] and q["scope"] == ["repo user workflow read:org gist"]
    assert q["state"][0] and "gh_oauth_nonce" in r.headers["set-cookie"]


def test_oauth_callback_exchanges_code_and_sets_cookie(client, fake):
    fake.on("POST", "github.com/login/oauth/access_token",
            json={"access_token": "gho_oauthtoken123", "scope": "repo,user", "token_type": "bearer"})
    login = client.get("/auth/github/login", follow_redirects=False)
    state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]

    r = client.get("/auth/github/callback", params={"code": "abc", "state": state})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["user"]["auth_method"] == "oauth"
    assert "gho_oauthtoken123" not in r.text
    assert b"code=abc" in fake.requests("POST", "github.com/login/oauth/access_token")[0].content
    # the HttpOnly session cookie alone authenticates further calls
    assert client.get("/auth/me").json()["data"]["login"] == "octo"


def test_oauth_callback_rejects_bad_state(client):
    client.get("/auth/github/login", follow_redirects=False)
    r = client.get("/auth/github/callback", params={"code": "abc", "state": "forged"})
    assert r.status_code == 400 and "state" in r.json()["error"]["message"]


def test_oauth_not_configured(settings, fake):
    import httpx
    from fastapi.testclient import TestClient
    from app.main import create_app
    settings.github_client_id = ""
    with TestClient(create_app(settings, transport=httpx.MockTransport(fake))) as c:
        r = c.get("/auth/github/login", follow_redirects=False)
        assert r.status_code == 503
