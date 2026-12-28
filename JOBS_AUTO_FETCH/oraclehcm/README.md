# Oracle HCM Job Search API (POC)

A proof-of-concept FastAPI service that makes filtering job openings easy for companies whose
careers sites run on **Oracle Cloud HCM** (the "Candidate Experience" recruiting module). One
service covers all of them — pick the company per request with the `company` field:

| Alias | Oracle pod host | Site |
|-------|-----------------|------|
| `oracle` | eeho.fa.us2.oraclecloud.com | CX_45001 |
| `akamai` | fa-extu-saasfaprod1.fa.ocs.oraclecloud.com | CX_1 |
| `bny` | eofe.fa.us2.oraclecloud.com | CX_1001 |
| `emerson` | hdjq.fa.us2.oraclecloud.com | CX_1 |
| `kpmgindia` | ejgk.fa.em2.oraclecloud.com | CX_1 |

Data is fetched **live** from the Oracle Candidate Experience public REST API — no browser, no key:

```
list    GET {host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions
          ?onlyData=true&expand=requisitionList.secondaryLocations
          &finder=findReqs;siteNumber={site},limit=...,offset=...,sortBy=POSTING_DATES_DESC
detail  GET {host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails
          ?onlyData=true&expand=all&finder=ById;Id="{id}",siteNumber={site}
```

A company's full requisition list is paged into memory and cached for a short TTL, so filtering,
sorting and pagination are served locally and consistently.

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/get-jobs` | Search openings with filters (JSON body). Handles pagination. |
| `GET`  | `/get-details/{job_id}` | Full detail for one opening, including the apply link. |
| `GET`  | `/companies` | List the known company aliases + their host/site. |
| `GET`  | `/facets` | Functions / workplace types + opening counts for a company. |
| `GET`  | `/health` | Liveness check. |

Interactive **Swagger UI**: http://127.0.0.1:8000/docs (the root `/` redirects there).

## Quick start

```bash
source ../.venv/bin/activate
uvicorn app.main:app --reload
```

Startup warms the default company (`emerson`); switch it with `DEFAULT_COMPANY` in `.env`.

## Example requests

```json
{
  "company": "emerson",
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
  -d '{"company":"akamai","locations":["India"],"page_size":5}'

curl "http://127.0.0.1:8000/get-details/4721?company=akamai"
```

## How to add another Oracle HCM company

Open the company's public careers page; the URL looks like
`https://{host}/hcmUI/CandidateExperience/en/sites/{site}/jobs`. Add a one-line entry to
`COMPANIES` in `app/config.py` with that `host` and `site`.

## Output dumps

When `OUTPUT_MODE=dev` (the default), every `/get-jobs` result is also written to
`output/{timestamp}.json`, pruned after `OUTPUT_TTL_MINUTES`. Set `OUTPUT_MODE=prod` to disable.

## Project layout

```
app/
  main.py              FastAPI app, routes, Swagger UI
  config.py            Settings + alias→(host, site) map
  models.py            Request/response schemas
  oraclehcm_client.py  Oracle CE REST client (fetch/cache/filter)
  storage.py           Dev-mode JSON dumps (output/{timestamp}.json)
```

## Notes & limits (POC)

- **Applying** requires an Oracle candidate session; this POC exposes the public job-page URL
  (`apply_url`) rather than performing the authenticated apply.
- Filtering/sorting is done locally over the cached list so behaviour is identical across
  companies; the REST API's own server-side filters/facets are not used.
- KPMG runs several sites on the same pod (`CX_1` India, `CX_3` Global Services, `CX_3001`
  Delivery Network). This POC uses `CX_1` (KPMG India Careers); add the others as new aliases if
  needed.
