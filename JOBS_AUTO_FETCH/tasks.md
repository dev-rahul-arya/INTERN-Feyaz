# Custom Handlers — status

Each handler is a self-contained FastAPI POC like `atlassian/` (POST /get-jobs, GET
/get-details/{id}, Swagger UI, `output/{timestamp}.json` dumps). Sites that share one ATS backend
are served by a single folder, parametrised by a `company` field (see each folder's README).

Legend:
- ✅ DONE   — built this pass and verified live against the real source.
- 🔎 TODO-API — a usable HTTP/JSON source was found; needs a handler written (no browser required).
- 🧭 TODO-browser — only reachable with Playwright (SPA, or the site 403s plain HTTP clients).
- ⚠️ BLOCKED — source unreachable from this environment; revisit elsewhere.

Built this pass: `smartrecruiters/` (6), `oraclehcm/` (5), `amazon/`, `zerodha/`.
Already present: `atlassian/`, `app/` (TCS, Playwright).

---

## 1. SmartRecruiters (6)  → ✅ all served by `smartrecruiters/`
Public API: `GET https://api.smartrecruiters.com/v1/companies/{company}/postings[/{id}]`.
Pick the company per request via the `company` field. Resolved identifiers:
- ✅ arista     | Arista Networks Careers   (identifier: AristaNetworks)
- ✅ freshworks | Freshworks Careers        (identifier: Freshworks)
- ✅ ixigo      | ixigo Careers             (identifier: ixigo)
- ✅ phonepe    | PhonePe Careers           (identifier: PhonePeLimited)
- ✅ swiggy     | Swiggy Careers            (identifier: swiggy)
- ✅ whatfix    | Whatfix Careers           (identifier: Whatfix)

## 2. Oracle HCM (5)  → ✅ all served by `oraclehcm/`
Public REST API: `GET {host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions`
(`finder=findReqs;siteNumber={site},...`). Host + site discovered per company:
- ✅ akamai    | Akamai Careers     (fa-extu-saasfaprod1.fa.ocs.oraclecloud.com, CX_1)
- ✅ bny       | BNY Careers        (eofe.fa.us2.oraclecloud.com, CX_1001)
- ✅ emerson   | Emerson Careers    (hdjq.fa.us2.oraclecloud.com, CX_1)
- ✅ kpmgindia | KPMG India Careers (ejgk.fa.em2.oraclecloud.com, CX_1)
- ✅ oracle    | Oracle Careers     (eeho.fa.us2.oraclecloud.com, CX_45001)

## 3. Direct REST / Playwright Career Portals (23)
- 🧭 accenture | Accenture Careers (India) (playwright)
      # SPA; no public JSON endpoint without a browser session. Needs Playwright.
- ✅ amazon | Amazon Jobs (amazon_json_api)  → `amazon/`
      # GET https://www.amazon.jobs/en/search.json?country=IND — rows include full description.
- 🧭 apple | Apple Jobs (India) (playwright)
      # jobs.apple.com is a JS app behind a token/CSRF; needs Playwright.
- ✅ atlassian | Atlassian Careers (custom_http)  → `atlassian/` (already present)
- 🔎 bajajauto | Bajaj Auto Careers (custom_http)
      # careers page is static HTML with no embedded jobs JSON; /careers/current-openings 404s.
      # Listing endpoint not located from markup — needs deeper reverse-engineering or Playwright.
- 🧭 capgemini | Capgemini Careers (India) (playwright)
- 🔎 cognizant | Cognizant Careers (jsonld_html)
      # Phenom site; careers.cognizant.com/.../search-results returns 403 to plain HTTP.
      # JSON-LD only renders via browser → Playwright, OR find the Phenom widget API with a
      # captured ph_id/x-widget header.
- 🔎 ey | EY Careers (jsonld_html)
      # careers.ey.com/ey/search/ IS reachable (HTTP 200) and carries JSON-LD. Buildable with an
      # HTML + schema.org JobPosting parser + its search pagination (no browser needed). Follow-up.
- 🔎 fis | FIS Global Careers (custom_http)
      # Phenom "CaaS" backend: careers.fisglobal.com/api/content-delivery/caasContentV1.
      # Needs the correct GraphQL-style query payload/headers (the naive /api/apply/v2/jobs returns
      # an error envelope). Feasible without a browser once the payload is captured. Follow-up.
- 🧭 google_careers | Google Careers (playwright)
      # careers.google.com has a list endpoint but it is gated; task specifies Playwright.
- 🧭 hcltech | HCLTech Careers (India) (playwright)
- ⚠️ ibm | IBM Careers (ibm_search_api + playwright)
      # Public search-API path not confirmed (careers.ibm.com/api/v1/search → 404). The real API
      # is discovered by capturing XHRs in a browser session → Playwright + search API.
- 🔎 juspay | Juspay Careers (custom_json)
      # juspay.io/careers is a static page with no __NEXT_DATA__ and no detected ATS/API in markup.
      # The JSON source was not located from the HTML — inspect the page's live XHRs to find it.
- 🧭 ltimindtree | LTIMindtree (LTM) Careers (playwright)
- 🧭 meta | Meta Careers (playwright)
- ⚠️ microsoft | Microsoft Careers (eightfold_pcsx)
      # API host gcsservices.careers.microsoft.com is unreachable from this environment (HTTP 000).
      # The endpoint (…/search/api/v1/search) is a clean JSON API; build + verify where it resolves.
- 🧭 payu | PayU Careers (playwright)
- 🧭 sap | SAP Careers (jsonld_html)
      # jobs.sap.com (SuccessFactors) returns 403 to plain HTTP → needs Playwright.
- 🧭 servicenow | ServiceNow Careers (jsonld_html)
      # careers.servicenow.com (Phenom) returns 403 to plain HTTP → needs Playwright.
- ✅ tcs | TCS iBegin Careers (playwright)  → `app/` (already present at repo root)
- 🧭 techmahindra | Tech Mahindra Careers (playwright_aspnet)
- 🧭 wipro | Wipro Careers (playwright)
- ✅ zerodha | Zerodha Careers (custom_json)  → `zerodha/`
      # GET https://careers.zerodha.com/api/jobs — rows include full description. Note: the
      # careers front end is a SPA with no deep-linkable per-job URL.
