# SmartRecruiters Job Search API (POC)

A proof-of-concept FastAPI service that makes filtering job openings easy for companies whose
careers sites run on **SmartRecruiters**. One service covers all of them — pick the company per
request with the `company` field:

| Alias | SmartRecruiters identifier |
|-------|----------------------------|
| `arista` | AristaNetworks |
| `freshworks` | Freshworks |
| `ixigo` | ixigo |
| `phonepe` | PhonePeLimited |
| `swiggy` | swiggy |
| `whatfix` | Whatfix |

Data is fetched **live** from the SmartRecruiters public Posting API — no browser, no API key:

```
GET https://api.smartrecruiters.com/v1/companies/{company}/postings       (list, paginated)
GET https://api.smartrecruiters.com/v1/companies/{company}/postings/{id}   (one posting + ad)
```

The full posting list for a company is paged into memory and cached for a short TTL, so
filtering, sorting and pagination are served locally and consistently.

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/get-jobs` | Search openings with filters (JSON body). Handles pagination. |
| `GET`  | `/get-details/{job_id}` | Full detail for one opening, including the apply link. |
| `GET`  | `/companies` | List the known company aliases + identifiers. |
| `GET`  | `/facets` | Functions / employment types + opening counts for a company. |
| `GET`  | `/health` | Liveness check. |

Interactive **Swagger UI**: http://127.0.0.1:8000/docs (the root `/` redirects there).

## Quick start

```bash
# Reuse the repo virtualenv, or make one and `pip install -r requirements.txt`.
source ../.venv/bin/activate
uvicorn app.main:app --reload
```

## Example requests

Search (JSON body — paste straight into Swagger's "Request body" box):

```json
{
  "company": "swiggy",
  "keywords": ["engineer"],
  "locations": ["India"],
  "page": 1,
  "page_size": 10,
  "sort": "newest"
}
```

```bash
curl -X POST http://127.0.0.1:8000/get-jobs \
  -H "Content-Type: application/json" \
  -d '{"company":"freshworks","keywords":["engineer"],"locations":["India"],"page_size":5}'

curl "http://127.0.0.1:8000/get-details/6000000001673997?company=swiggy"
```

## Pagination

- `page` is 1-based; `page_size` is capped by `MAX_PAGE_SIZE`.
- The response carries `next_page` — pass it back as `page` to continue, or it's `null` when the
  results are exhausted.

## Output dumps

When `OUTPUT_MODE=dev` (the default), every `/get-jobs` result is also written to
`output/{timestamp}.json`, pruned after `OUTPUT_TTL_MINUTES`. Set `OUTPUT_MODE=prod` to disable.

## Project layout

```
app/
  main.py                   FastAPI app, routes, Swagger UI
  config.py                 Settings + alias→identifier map
  models.py                 Request/response schemas
  smartrecruiters_client.py SmartRecruiters API client (fetch/cache/filter)
  storage.py                Dev-mode JSON dumps (output/{timestamp}.json)
```

## Notes & limits (POC)

- **Applying** requires a SmartRecruiters candidate session; this POC exposes the public
  `apply_url` rather than performing the authenticated apply.
- Filtering/sorting is done locally over the cached list so behaviour is identical across
  companies; the SmartRecruiters API's own server-side filters are not used.
- Adding another SmartRecruiters company is a one-line entry in `COMPANIES` (config.py).
