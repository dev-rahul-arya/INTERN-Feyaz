# Amazon Jobs Search API (POC)

A proof-of-concept FastAPI service that makes filtering **Amazon** job openings easy.

Data is fetched **live** from the Amazon Jobs public JSON endpoint — no browser, no API key:

```
GET https://www.amazon.jobs/en/search.json?country=IND&result_limit=100&offset=...&sort=recent
```

Each row already carries the full description and qualifications, so there is no separate
detail call. The corpus is scoped to a **country** (default `IND` = India) so startup stays
bounded; it's paged into memory and cached for a short TTL, then filtering/sorting/pagination
are served locally.

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/get-jobs` | Search openings with filters (JSON body). Handles pagination. |
| `GET`  | `/get-details/{job_id}` | Full detail for one opening, including the apply link. |
| `GET`  | `/categories` | List job categories + opening counts. |
| `GET`  | `/health` | Liveness check. |

Interactive **Swagger UI**: http://127.0.0.1:8000/docs (the root `/` redirects there).

## Quick start

```bash
source ../.venv/bin/activate
uvicorn app.main:app --reload
```

## Example requests

```json
{
  "keywords": ["engineer"],
  "locations": ["Bengaluru"],
  "page": 1,
  "page_size": 10
}
```

```bash
curl -X POST http://127.0.0.1:8000/get-jobs \
  -H "Content-Type: application/json" \
  -d '{"keywords":["engineer"],"locations":["Bengaluru"],"page_size":5}'

curl http://127.0.0.1:8000/get-details/10637640
```

## Configuration

- `COUNTRY` — ISO-3166 alpha-3 (default `IND`). Set empty to fetch all countries (heavy).
- `MAX_FETCH` — safety cap on rows pulled per refresh.
- `CACHE_TTL_S`, pagination and output-dump settings match the other scrapers.

## Project layout

```
app/
  main.py          FastAPI app, routes, Swagger UI
  config.py        Settings (env / .env)
  models.py        Request/response schemas
  amazon_client.py Amazon Jobs JSON client (fetch/cache/filter)
  storage.py       Dev-mode JSON dumps (output/{timestamp}.json)
```

## Notes & limits (POC)

- **Applying** goes through `apply_url` (`https://account.amazon.jobs/...`), which needs an
  Amazon candidate account; this POC does not perform the authenticated apply.
- `remote` is inferred from "virtual"/"remote" in the location/title (Amazon has no explicit flag).
