# Zerodha Job Search API (POC)

A proof-of-concept FastAPI service that makes filtering **Zerodha** job openings easy.

Data is fetched **live** from Zerodha's careers JSON API — no browser, no API key:

```
GET https://careers.zerodha.com/api/jobs   ->   {"count": N, "data": [...], "success": true}
```

Each row carries the title, location, location type and the full HTML description, so there is
no separate detail call. The list is cached for a short TTL; filtering/sorting/pagination are
served locally.

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/get-jobs` | Search openings with filters (JSON body). Handles pagination. |
| `GET`  | `/get-details/{job_id}` | Full detail for one opening (by slug). |
| `GET`  | `/health` | Liveness check. |

Interactive **Swagger UI**: http://127.0.0.1:8000/docs (the root `/` redirects there).

## Quick start

```bash
source ../.venv/bin/activate
uvicorn app.main:app --reload
```

## Example

```bash
curl -X POST http://127.0.0.1:8000/get-jobs \
  -H "Content-Type: application/json" \
  -d '{"keywords":["manager"],"locations":["Bangalore"]}'
```

## Notes & limits (POC)

- Zerodha's careers front end is a single-page app with **no deep-linkable per-job URL**, so
  `job_url`/`apply_url` point at the careers site (`https://careers.zerodha.com/`). The `job_id`
  is the posting slug.
- The job count is typically small (Zerodha posts few roles at a time).
