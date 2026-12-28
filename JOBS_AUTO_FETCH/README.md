# TCS iBegin Job Search API (POC)

A proof-of-concept FastAPI service that makes filtering **TCS iBegin** job openings easy, as a
first step toward integrating the capability into the TCS portal itself.

Data is fetched **live** from `https://ibegin.tcsapps.com` — no dummy data. The jobs listing is
public, but its API sits behind a WAF + CSRF handshake that rejects plain HTTP clients, so the
service drives a **headless browser (Playwright)** that earns the WAF clearance and then calls the
real TCS API. (No DOM scraping — the structured JSON API is used directly.)

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/get-jobs` | Search openings with filters (JSON body). Handles pagination. |
| `GET`  | `/get-details/{job_id}` | Full detail for one opening, including the apply link. |
| `GET`  | `/domains` | List job domains (functions) + opening counts — use ids in `domains`. |
| `GET`  | `/health` | Liveness check. |

Interactive **Swagger UI**: http://127.0.0.1:8000/docs (the root `/` redirects there).

## Quick start

```bash
# The virtualenv already exists (.venv). Activate it, or call .venv/bin/... directly.
source .venv/bin/activate

# Run the server. --loop asyncio is REQUIRED (Playwright does not work under uvicorn's uvloop).
uvicorn app.main:app --reload --loop asyncio
```

Then open http://127.0.0.1:8000/docs and try the endpoints. Startup takes ~10–25s the first time
while the browser launches and primes the TCS session.

## Example requests

Search (JSON body — paste straight into Swagger's "Request body" box):

```json
{
  "keywords": ["developer"],
  "locations": ["Bengaluru"],
  "domains": [],
  "skills": [],
  "include_regular": true,
  "include_walkin": true,
  "sort": "relevance",
  "page": 1,
  "page_size": 10,
  "max_pages": 2
}
```

```bash
curl -X POST http://127.0.0.1:8000/get-jobs \
  -H "Content-Type: application/json" \
  -d '{"keywords":["developer"],"locations":["Bengaluru"],"max_pages":2}'

curl http://127.0.0.1:8000/get-details/433231J
```

### Pagination

- `page` is 1-based; `page_size` must be `10`, `25`, or `50` (TCS's allowed values).
- `max_pages` fetches that many consecutive pages in one call and merges the results
  (capped by `MAX_PAGES_PER_REQUEST`).
- The response carries `next_page` — pass it back as `page` to continue, or it's `null` when the
  results are exhausted.

### Job ids

Search results carry a `job_id` like `433231J` (regular) or `144724W` (walk-in). Pass that exact id
to `/get-details/{job_id}`. An unknown id returns **404** (TCS itself does not 404 — the service
detects the mismatch).

## Output dumps

When `OUTPUT_MODE=dev` (the default), every `/get-jobs` result is also written to
`output/{timestamp}.json`. Files older than `OUTPUT_TTL_MINUTES` (default 30) are pruned on each
write and at startup. Set `OUTPUT_MODE=prod` to disable saving entirely.

## Configuration

Copy `.env.example` to `.env` and adjust. All values are optional; defaults work out of the box.
Notable ones:

- `HEADLESS` (default `true`) — set `false` to watch the browser.
- `BROWSER_EXECUTABLE_PATH` — leave empty to use Playwright's cached Chromium, or point at an
  installed browser (e.g. `/usr/bin/google-chrome`) to avoid any download.
- `MAX_PAGES_PER_REQUEST` — safety cap on `max_pages`.
- `OUTPUT_MODE`, `OUTPUT_DIR`, `OUTPUT_TTL_MINUTES` — output-dump behaviour.

## How it works

1. On startup the service launches headless Chromium and navigates to the public search page. This
   earns the WAF clearance cookies and captures the CSRF token (`x-next-xsrf-token`) that the TCS
   Angular app uses.
2. All API calls (`POST /search/jobs`, `GET /job/desc/...`) are made through the browser context's
   request client, which carries those cookies and echoes the CSRF token back. On a `401/403` the
   service re-primes the session once and retries.

## Project layout

```
app/
  main.py        FastAPI app, routes, Swagger UI
  config.py      Settings (env / .env)
  models.py      Request/response schemas
  tcs_client.py  Playwright-driven TCS API client
  storage.py     Dev-mode JSON dumps (output/{timestamp}.json)
reference/        Prior Indeed-scraper architecture used as the design template
```

## Notes & limits (POC)

- **Applying** to a job requires a logged-in TCS candidate account; this POC exposes the public
  apply/view URL (`apply_url`) rather than performing the authenticated apply.
- `experience_levels` is passed through to TCS but left empty by default; use `/domains` to discover
  domain ids for the `domains` filter.
- One browser/session is shared process-wide; requests are served sequentially through it.
