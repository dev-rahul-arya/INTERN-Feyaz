# Custom Handlers — status

Each handler is a self-contained FastAPI POC (POST /get-jobs, GET /get-details/{id}, Swagger UI,
`output/{timestamp}.json` dumps). Sites that share a backend are served by one folder, selected by
a `company`/`site` field. Playwright-only portals live in one engine (`playwright_jobs/`) as
per-site adapters.

Legend:
- ✅ DONE       — built and verified live against the real source.
- 🟡 PARTIAL    — adapter built; harvests but with a caveat (see note).
- 🧭 BLOCKED-BOT — only reachable with a headful/stealth browser; headless is bounced/timed out.
- ⚠️ NO-SOURCE  — no scrapable listing found at the expected URL.

Folders: `smartrecruiters/` (6), `oraclehcm/` (5), `amazon/`, `zerodha/`, `atlassian/`,
`tcs/` + `app/` (TCS), `playwright_jobs/` (browser-driven multi-site engine).

---

## 1. SmartRecruiters (6)  → ✅ all served by `smartrecruiters/`
Public API `api.smartrecruiters.com/v1/companies/{company}/postings`. Resolved identifiers:
- ✅ arista (AristaNetworks) · ✅ freshworks (Freshworks) · ✅ ixigo (ixigo)
- ✅ phonepe (PhonePeLimited) · ✅ swiggy (swiggy) · ✅ whatfix (Whatfix)

## 2. Oracle HCM (5)  → ✅ all served by `oraclehcm/`
Public REST `recruitingCEJobRequisitions`. host / site discovered per company:
- ✅ akamai (fa-extu-saasfaprod1.fa.ocs.oraclecloud.com, CX_1)
- ✅ bny (eofe.fa.us2.oraclecloud.com, CX_1001)
- ✅ emerson (hdjq.fa.us2.oraclecloud.com, CX_1)
- ✅ kpmgindia (ejgk.fa.em2.oraclecloud.com, CX_1)
- ✅ oracle (eeho.fa.us2.oraclecloud.com, CX_45001)

## 3. Direct REST / Playwright Career Portals (23)

### Already done via direct API (no browser)
- ✅ amazon | Amazon Jobs            → `amazon/`     (amazon.jobs search.json)
- ✅ atlassian | Atlassian Careers   → `atlassian/`  (embedded careersGallery JSON)
- ✅ tcs | TCS iBegin Careers        → `tcs/`+`app/` (Playwright → iBegin JSON API)
- ✅ zerodha | Zerodha Careers       → `zerodha/`    (careers.zerodha.com/api/jobs)

### Playwright engine — `playwright_jobs/` (pick with the `site` field)
- ✅ accenture  | Accenture Careers (India) — intercept `/api/accenture/elastic/findjobs` (12 jobs).
      # Locations are city names (New Delhi, Hyderabad…), not "India"; filter by city, not country.
- ✅ cognizant  | Cognizant Careers — DOM cards at careers.cognizant.com/india-en/jobs/ (10 jobs,
      with location). Browser gets past the Phenom WAF that 403s curl.
- ✅ sap        | SAP Careers — DOM rows at jobs.sap.com (12 jobs, with location). Past the
      SuccessFactors WAF that 403s curl.
- ✅ servicenow | ServiceNow Careers — DOM cards at careers.servicenow.com/jobs/ (20 jobs).
      # Title + URL + id captured; the card markup does not expose a location string, so the
      # `locations` filter is a no-op for this site (returns the full list).
- 🟡 fis        | FIS Global Careers — adapter present (DOM) but the Phenom results widget renders
      job cards without plain <a href> links, so harvest currently returns 0. Flagged
      `experimental`. Fix = drive the Phenom CaaS/widget API, or click into the results list.

### Playwright — blocked headless (need a headful / stealth browser; adapters not written yet)
- 🧭 apple      | nav timeout (jobs.apple.com did not settle headless).
- 🧭 capgemini  | nav timeout.
- 🧭 ey         | nav timeout (careers.ey.com).
- 🧭 meta       | nav timeout (metacareers.com).
- 🧭 microsoft  | nav timeout; the Eightfold/gcsservices API host is also unreachable from here.
- 🧭 hcltech    | navigation error (immediate block).
- 🧭 ltimindtree| navigation error.
- 🧭 wipro      | Eightfold bounces headless Chromium to an error page (bot detection).
- 🧭 google_careers | page renders but jobs are router buttons, not <a href> links — needs a
      Google-careers-specific adapter (its list API or clicking cards), not the generic harvester.

### Playwright — render OK but no generic job anchors (need a site-specific adapter)
- 🧭 ibm    | www.ibm.com/careers/search renders; jobs load via its own search XHR (not captured
      by the generic harvester). Build an intercept adapter for the IBM search API.
- 🧭 juspay | juspay.io/careers renders; no /job anchors in DOM — inspect its live XHRs.
- 🧭 payu   | careers.payu.in is a JS app that rendered empty headless.

### No listing found
- ⚠️ bajajauto | Bajaj Auto Careers — careers page is static marketing (redirects to /careers/why-us);
      no job-listing endpoint located. Needs the real openings page/source.

---
Adding a Playwright site: drop an adapter in `playwright_jobs/app/sites/<name>.py` (intercept or
DOM strategy) and register it in `playwright_jobs/app/registry.py`. The blocked sites above will
likely work once run under a headful or stealth-configured browser.

---

## 4. Auto-apply / form-fill  → `auto_apply/`
A separate FastAPI + Playwright service that takes a job's **apply_url** (from the scrapers above)
plus an applicant **profile** and fills the application form in a real browser.

- **`submission_status`** field (in `profile.json` and overridable per `/apply` request):
  - ✅ `false` *(default)* — fills the form to the very end, then STOPS; the Submit button is
    located but NEVER clicked. Saves a screenshot of the completed form to `output/`.
  - `true` — also clicks Submit, but ONLY when the server runs with `ALLOW_REAL_SUBMIT=true`
    (two-key safety so nothing is submitted by accident).
- Applicant data lives in `profile.json` (copy `profile.example.json`); any field — including
  `submission_status` and per-site `credentials` — can be overridden in the POST body
  (precedence: request override > profile.json > default).
- Generic field matcher (label/name/placeholder → profile key) covers name/email/phone/address/
  resume upload/consent/cover-letter across standard hosted forms. Per-site adapters in
  `auto_apply/app/sites/`:
  - ✅ no login needed for step 1 (best fill-only targets): `smartrecruiters` (6 companies),
    `atlassian`, `zerodha`, `generic` (any apply_url).
  - 🧭 account/SSO-gated (set `credentials.<site>`; flagged experimental — registration/captcha
    may block unattended login): `tcs`, `oraclehcm`, `amazon`, `accenture`, `cognizant`, `sap`,
    `servicenow`.
- Testing with real logins: create your own candidate accounts, put them under
  `credentials.<site>` in `profile.json`, run with `submission_status:false` first and check the
  response + screenshot before ever enabling real submit.
- **Login sessions** (`POST /login`): sign in to an account-gated site ONCE; the session (cookies +
  tokens) is saved to `sessions/<site>.json` and auto-loaded by every later `/apply`
  (`used_saved_session:true`) — no re-login per request. For captcha/OTP use `headful:true` +
  `manual_wait_s`. `sessions/` is gitignored (auth cookies). Verified: session save → reuse
  round-trip works (cookie captured on /login, reloaded on /apply).
- **LLM answerer** (`LLM_BACKEND`, off by default): for custom screening questions not in
  profile.json, asks a free Llama model (ollama local / groq cloud, pluggable) grounded on the
  candidate's résumé + profile. Soft questions only — NEVER answers eligibility/EEO/salary; snaps
  `<select>` answers to a real option; never fabricates; still gated by `submission_status`.
  Verified (stubbed LLM, since no Ollama/Groq in the build env): soft text answered, select snapped
  to a valid option, sensitive questions refused, unsupported → empty. Enable with
  `LLM_BACKEND=ollama` + `ollama pull llama3.2`, or `LLM_BACKEND=groq` + `GROQ_API_KEY`.
- **Bring-your-own Groq key** (primary path, no LLM server to run): `POST /config/llm`
  `{"groq_api_key":"gsk_..."}` → saved to `.env` (gitignored), used immediately, masked in all
  responses; providing a key auto-enables Groq. Key can also come from `profile.json`
  (`groq_api_key`). Verified: profile-key enables groq, set→.env persist, masking (`…7890`).
- **API auth guard** (`API_TOKEN`): when set, `/apply`, `/login`, `/config/llm`, `/sessions`,
  `/profile` require `X-API-Token` or `Authorization: Bearer` (constant-time compare); `/health` +
  `/sites` stay open; empty = open (dev). Verified: open when unset; 401 on missing/wrong, 200 on
  correct header (X-API-Token and Bearer). Set it before exposing beyond localhost.
