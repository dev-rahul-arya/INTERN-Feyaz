# Playwright Multi-Site Job Search API (POC)

A proof-of-concept FastAPI service for career portals that **need a real browser** — sites behind a
WAF/bot check (that reject plain HTTP clients) or that render their listings only after JavaScript.
It drives a headless Chromium (Playwright), the same technique as the TCS scraper (`../tcs/`).

**One service, many sites.** Each portal is a small *adapter* under `app/sites/`. Pick the portal
per request with the `site` field; list them with `GET /sites`.

## How it works

The engine owns one Chromium instance. For a search it opens a fresh context, runs the site's
adapter, then filters / sorts / paginates the harvested list locally (and caches it for a short
TTL). An adapter harvests jobs by one of two strategies:

- **intercept** — the site's SPA fetches a JSON API; the adapter navigates the listing (so the
  site itself issues the request) and captures the JSON **response** (no need to know the request
  schema). Example: Accenture (`/api/accenture/elastic/findjobs`).
- **dom** — the listing is server-rendered HTML; the adapter reads the job cards from the live
  DOM after the browser gets past the WAF. Example: ServiceNow, SAP (both 403 plain `curl`).

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/get-jobs` | Search one portal (JSON body, `site` + filters). |
| `GET`  | `/get-details/{job_id}?site=` | Full detail for one opening. |
| `GET`  | `/sites` | List the available portals. |
| `GET`  | `/health` | Liveness check. |

Interactive **Swagger UI**: http://127.0.0.1:8000/docs.

## Quick start

```bash
source ../.venv/bin/activate
# --loop asyncio is REQUIRED (Playwright does not run under uvicorn's uvloop).
uvicorn app.main:app --reload --loop asyncio
```

## Example

```bash
curl -X POST http://127.0.0.1:8000/get-jobs \
  -H "Content-Type: application/json" \
  -d '{"site":"accenture","locations":["India"],"page_size":10}'
```

## Adding a site

Create `app/sites/<name>.py` with a `SiteAdapter` subclass that implements `harvest()` and
`map_job()` (use `InterceptCollector` for the intercept strategy, or read the DOM for the dom
strategy), then register it in `app/registry.py`.

## Notes & limits (POC)

- Some portals use aggressive bot detection (e.g. Eightfold-based sites bounce headless Chromium to
  an error page). Those adapters are marked `experimental` and may return nothing headless; they
  typically need a headful/stealthier browser. See `../tasks.md` for the per-site status.
- Harvest depth is bounded (first batch / a few pages) for a POC; deep pagination drives the UI.
- `apply_url` is the public job page; applying still requires the site's own candidate flow.

## Project layout

```
app/
  main.py        FastAPI app, routes, Swagger UI
  config.py      Settings (browser, cache, pagination, output)
  models.py      Request/response schemas
  base.py        Browser engine + SiteAdapter interface + intercept helper
  registry.py    Which adapters are enabled
  sites/         One module per portal (adapter)
  storage.py     Dev-mode JSON dumps (output/{timestamp}.json)
```
