# GitHub Connector — FastAPI backend

A multi-user Python + FastAPI service that lets users sign in with GitHub, then read and update
their profile and Profile README, manage repositories and files, and control GitHub Actions.
Built from `GitHub_Connector_FastAPI_Requirements.pdf`. The original single-user CLI (`ghctl.py`)
is still here, see the end of this file.

## Quick start

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env              # a ready .env with generated secrets is already present locally
.venv/bin/python -m app.config    # prints a fresh FERNET_KEY / JWT_SECRET for .env if you need them
.venv/bin/uvicorn app.main:app --reload
```

Open **http://localhost:8000/docs** (Swagger UI).

### Logging in

| Method | How |
|---|---|
| **GitHub OAuth (primary)** | Create an OAuth App at <https://github.com/settings/developers> with callback URL `http://localhost:8000/auth/github/callback`. Put its Client ID and Secret in `.env`, restart, then open <http://localhost:8000/auth/github/login> **in the browser** (not via *Try it out*). After you approve, the callback returns your session `access_token` and sets an HttpOnly cookie. |
| **Personal Access Token (fallback)** | `POST /auth/pat` with `{"token": "ghp_..."}`. Use a classic PAT with scopes `repo user workflow read:org gist` (plus `delete_repo` if needed). |

Copy `data.access_token`, click **Authorize** in Swagger, and paste it. Every endpoint then runs as you.
`access_token` is this API's own short-lived JWT. The GitHub token is stored **Fernet-encrypted** in
the database and never returned.

## Request & response format

- **Inputs are JSON bodies**, each with defaults and examples in Swagger. List and read endpoints
  have both forms: `GET` with query params, and `POST .../query` with the same fields as JSON.
- Unknown fields are rejected (`422`), so typos are caught instead of silently ignored.
- **Every response uses the same envelope:**

```json
{
  "status": "success",
  "last_run_time": "2026-12-24 23:17:23",
  "endpoint": "GET /repos",
  "rate_limit": {"resource": "core", "limit": 5000, "remaining": 4987, "used": 13, "reset_at": "..."},
  "data": { "count": 30, "page": 1, "per_page": 30, "next_page": 2, "total_count": null, "items": [ ... ] }
}
```

Errors use the same shape: `{"status": "error", ..., "error": {"code": 404, "message": "...", "details": ...}}`.
GitHub's 401/403/404/409/422 errors are passed through with clear messages. A 403 for a missing
scope says which scope is needed. Rate limits become `429` with `Retry-After`, and once a user's
quota is used up, calls stop before they reach GitHub.

## Endpoints

| Feature | Method & route | JSON body example |
|---|---|---|
| **Auth** | `GET /auth/github/login` → `GET /auth/github/callback` | (browser redirect) |
| | `POST /auth/pat` | `{"token": "ghp_..."}` |
| | `GET /auth/me` | |
| | `POST /auth/logout` | `{"forget_github_token": false}` |
| **Profile** | `GET /profile` · `POST /profile/query` | `{"events_limit": 20, "include_calendar": true}` |
| | `PATCH /profile` | `{"name": "Rahul", "bio": "Backend dev", "location": "Delhi", "blog": "https://..."}` |
| **Profile README ('About')** | `GET /profile/readme` | |
| | `PUT /profile/readme` | `{"content": "# Hi 👋", "create_repo_if_missing": true}` |
| **Repositories** | `GET /repos` · `POST /repos/query` | `{"visibility": "private", "fetch_all": true}` |
| | `GET /repos/{owner}/{repo}` | |
| | `PATCH /repos/{owner}/{repo}` | `{"name": "new-title", "description": "...", "visibility": "public"}` |
| | `GET` / `PUT /repos/{owner}/{repo}/topics` | `{"names": ["fastapi", "python"]}` |
| **Files** | `GET /repos/{o}/{r}/contents` · `POST .../contents/query` | `{"path": "src", "ref": "main"}` |
| | `PUT /repos/{o}/{r}/contents` (create/update) | `{"path": "docs/a.md", "content": "text", "message": "Add a"}` |
| | `DELETE /repos/{o}/{r}/contents` | `{"path": "docs/a.md"}` |
| **Branches** | `GET` / `POST /repos/{o}/{r}/branches` | `{"name": "feature/x", "from_branch": "main"}` |
| **Actions** | `GET /repos/{o}/{r}/actions/workflows` | |
| | `POST /repos/{o}/{r}/actions/dispatch` | `{"workflow_id": "ci.yml", "ref": "main", "inputs": {"env": "staging"}}` |
| | `GET .../actions/runs` · `POST .../actions/runs/query` | `{"workflow_id": "ci.yml", "status": "failure"}` |
| | `GET .../actions/runs/{run_id}` | |
| | `POST .../actions/runs/{run_id}` | `{"action": "cancel" \| "force_cancel" \| "rerun" \| "rerun_failed"}` |
| | `POST .../runs/{id}/cancel` · `/rerun` · `/rerun-failed` | `{"enable_debug_logging": false}` |
| | `GET .../actions/runs/{run_id}/jobs` | |
| | `GET .../actions/runs/{run_id}/logs` (zip) · `/logs/url` | |
| | `GET .../actions/jobs/{job_id}/logs?tail=200` | |
| **Issues / PRs / Releases** | `GET`/`POST .../issues`, `GET`/`POST .../pulls`, `PUT .../pulls/{n}/merge`, `GET`/`POST .../releases` | |

`GET /profile` combines `GET /user` (bio, avatar, followers, private/public repo counts),
`GET /user/orgs`, `GET /users/{login}/events` (with a one-line summary per event) and GraphQL
(status, pinned repos, contribution summary and calendar). If the GraphQL part fails, the rest of
the profile is still returned and `graphql_error` explains why.

## Project structure

```
GIHTUB_CONTROL/
  ghctl.py                 # original CLI & sync GitHub client
  app/
    main.py                # FastAPI app, CORS, error envelope, router registration
    config.py              # OAuth client, Fernet key, JWT secret, DB URL (from .env)
    database.py            # User table with the encrypted token (SQLite; any SQLAlchemy URL)
    security.py            # Fernet encryption, session JWTs, signed OAuth state
    deps.py                # current user (Bearer or cookie) → per-user GitHub client
    github_service.py      # async httpx client: pagination, GraphQL, rate limits, error mapping
    schemas.py             # all JSON request / response models
    routers/
      auth.py  profile.py  repos.py  actions.py  collaboration.py
  tests/                   # 41 tests, GitHub fully mocked (httpx.MockTransport)
  requirements.txt  .env.example
```

## Tests

```bash
.venv/bin/python -m pytest -q
```

## Security notes

- Tokens are encrypted at rest with `FERNET_KEY`. If you lose or change that key, stored tokens can't
  be read and users must log in again. Without one, a temporary key is used and a warning is logged.
- Session JWTs expire after `JWT_EXPIRE_MINUTES`. `POST /auth/logout` ends every session of that user.
- The OAuth `state` is signed and tied to a cookie (CSRF protection). `redirect_to` only accepts
  relative paths or `FRONTEND_URL`.
- Log download URLs are fetched without your GitHub credentials.
- **Deploying:** run behind HTTPS (e.g. nginx or Caddy in front of `uvicorn app.main:app --workers 2`),
  set `COOKIE_SECURE=true`, update the OAuth callback URL and `CORS_ORIGINS`, and use Postgres via
  `DATABASE_URL` for more than one instance. Rate-limit tracking is in memory, per process.

---

## ghctl.py (CLI, single user)

```bash
export GITHUB_TOKEN=ghp_xxx           # or GITHUB_TOKEN=... in .env
python3 ghctl.py whoami
python3 ghctl.py repo list
python3 ghctl.py issue create my-repo -t "Bug" -b "Steps..."
python3 ghctl.py api GET /repos/octocat/Hello-World/languages
python3 ghctl.py --help               # all commands
```
