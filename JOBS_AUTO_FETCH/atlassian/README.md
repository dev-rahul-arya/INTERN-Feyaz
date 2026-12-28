# Atlassian Job Search API (POC)

A proof-of-concept FastAPI service that makes filtering **Atlassian** job openings easy — the same
idea as the TCS scraper in the parent folder, for a second source.

Data is fetched **live** from `https://www.atlassian.com/company/careers/all-jobs`. That page embeds
the complete job list as JSON, so a plain HTTPS GET is enough — **no browser, no WAF/CSRF handshake**
(unlike TCS). The parsed jobs are cached in memory for a short TTL so repeated searches don't
re-download the ~1.8 MB page.

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/get-jobs` | Search openings with filters (JSON body). Paginated. |
| `GET`  | `/get-details/{job_id}` | Full record for one opening, including the apply link. |
| `GET`  | `/categories` | List job categories + opening counts — use names in the `categories` filter. |
| `GET`  | `/health` | Liveness check. |

Interactive **Swagger UI**: http://127.0.0.1:8000/docs (`/` redirects there).

## Quick start

This project reuses the parent project's virtualenv (`../.venv`) — it already has FastAPI, uvicorn,
pydantic and httpx, and Atlassian needs nothing more (no Playwright). Run from this folder:

```bash
source .venv/bin/activate
uvicorn app.main:app --reload
```

No `--loop asyncio` needed here — that was only required for the Playwright-based TCS app.

## Example requests

Search (JSON body — paste straight into Swagger's "Request body" box):

```json
{
  "keywords": ["engineer"],
  "categories": ["Engineering"],
  "locations": ["India"],
  "remote": true,
  "page": 1,
  "page_size": 20,
  "sort": "title"
}
```

```bash
curl -X POST http://127.0.0.1:8000/get-jobs \
  -H "Content-Type: application/json" \
  -d '{"categories":["Engineering"],"remote":true,"page_size":5}'

curl http://127.0.0.1:8000/get-details/32421
```

### Filters

- `keywords` — all terms must appear in the job title (case-insensitive).
- `categories` — exact category names (see `GET /categories`).
- `job_types` — e.g. `"Full-Time"` (many roles have no type set).
- `locations` — substring match against any of a job's locations (e.g. `"India"`, `"Remote"`).
- `remote` — `true` only remote, `false` only non-remote, omit for both.
- `sort` — `default` (site order), `title`, or `category`.

### Pagination

`page` is 1-based; `page_size` defaults to 20 (max `MAX_PAGE_SIZE`). The response carries
`next_page` — pass it back as `page` to continue, or it's `null` when exhausted.

## Output dumps

With `OUTPUT_MODE=dev` (default), every `/get-jobs` result is written to `output/{timestamp}.json`;
files older than `OUTPUT_TTL_MINUTES` are pruned. Set `OUTPUT_MODE=prod` to disable saving.

## Configuration

Copy `.env.example` to `.env` and adjust (all optional). Notable: `CACHE_TTL_S` (how long parsed
jobs are cached; 0 disables), `DEFAULT_PAGE_SIZE` / `MAX_PAGE_SIZE`, and the `OUTPUT_*` settings.

## Project layout

```
app/
  main.py              FastAPI app, routes, Swagger UI
  config.py            Settings (env / .env)
  models.py            Request/response schemas
  atlassian_client.py  httpx fetch + JSON extraction + in-memory cache
  storage.py           Dev-mode JSON dumps (output/{timestamp}.json)
```

## Notes & limits (POC)

- **Full job descriptions** live on Atlassian's ATS (iCIMS) at each job's `apply_url`. The listing
  gives title, category, type, locations and the apply link; `description` is left `null` in this
  POC. (iCIMS was not reachable from the build environment; wiring up description-fetching is the
  natural next step where it is.)
- The all-jobs page currently lists ~200 roles; all are returned and filtered/paginated server-side.
