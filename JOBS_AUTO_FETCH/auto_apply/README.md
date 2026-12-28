# auto_apply — application-form auto-fill (FastAPI + Playwright)

Takes a job's **apply_url** (from the scrapers in this repo) and an **applicant profile**, drives a
real headless browser to the application form, and fills every field it can match. The headline
control is **`submission_status`**:

| `submission_status` | What happens |
|---|---|
| `false` *(default)* | Fill the form **to the very end, then STOP**. The Submit button is located but **never clicked**. A screenshot of the completed form is saved to `output/` so you can verify it. |
| `true` | Also click **Submit** — but **only** if the server was started with `ALLOW_REAL_SUBMIT=true`. Otherwise it silently stays fill-only and says so in `notes`. |

This two-key design (per-request flag **and** a server master switch) means a real application is
never sent by accident.

## Where the data lives

Applicant data comes from **`profile.json`** (copy `profile.example.json`). Any field — including
`submission_status` and per-site `credentials` — can be overridden per request via the `profile`
object in the POST body:

```
request override  >  profile.json  >  built-in default
```

## Run

```bash
cd auto_apply
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium          # once
cp profile.example.json profile.json # then edit: your name/email/resume_path/etc.
cp .env.example .env                  # optional

uvicorn app.main:app --reload --loop asyncio   # asyncio loop REQUIRED for Playwright
# Swagger UI: http://127.0.0.1:8000/docs
```

## API auth

Set **`API_TOKEN`** to protect the sensitive endpoints — `/apply`, `/login`, `/config/llm`,
`/sessions`, `/profile`. Callers then send `X-API-Token: <token>` or
`Authorization: Bearer <token>`; missing/wrong → `401` (constant-time compare). `/health` and
`/sites` stay open. When `API_TOKEN` is empty the API is open (local/dev). Always set it before
exposing the service beyond localhost — especially because `/config/llm` writes the Groq key.

## Login sessions (log in once, reuse the token/session)

Account-gated portals don't need a fresh login per application. Call **`POST /login` once** — it
signs in (using `credentials.<site>` from the profile), then saves the session (cookies + tokens)
to `sessions/<site>.json`. Every later **`/apply` loads that session automatically**, so the run is
already authenticated (`used_saved_session: true` in the result). The browser re-fetches any
per-form CSRF token itself, so nothing else is needed.

```json
POST /login
{ "site": "tcs", "login_url": "https://.../candidate/login" }
```

- For a captcha / OTP, add `"headful": true` and `"manual_wait_s": 60` — a visible browser opens,
  credentials are pre-filled, and you finish the sign-in by hand within the window; then the
  session is captured. (Headful needs a desktop/X display on the host.)
- `GET /sessions` shows which sites have a saved session and when. `sessions/` is gitignored
  (it holds auth cookies).

## LLM answerer for custom questions (optional, off by default)

Real forms ask custom screening questions that aren't in `profile.json` ("How are you using AI in
your role?", "Why this company?"). When enabled, the filler asks a **free Llama model**, grounded on
the candidate's **résumé + profile**, for a concise answer to those *soft* questions.

- **Bring your own Groq key** (primary path): send it to **`POST /config/llm`**
  (`{"groq_api_key": "gsk_..."}`) or put it in `profile.json` (`groq_api_key`) / `.env`
  (`GROQ_API_KEY`). It is saved to `.env` (gitignored), used immediately (no restart), and
  **providing a key is itself the enable switch**. `GET /config/llm` shows the config with the key
  masked. No Ollama/LLM server to run — Groq is a hosted API.
- **Pluggable backend** (`LLM_BACKEND`): `groq` (default path, bring your own key), `ollama`
  (optional local, if you happen to run one), `auto`, or `off`.
- **Safety (hard-coded):** it **never** answers eligibility / legal / EEO / compensation questions
  (work authorization, visa, citizenship, gender, veteran, disability, salary) — those stay with
  `profile.json` or you. For `<select>` questions it must pick one of the real options or decline;
  it never fabricates. And it still **never submits** — `submission_status` gates that.
- **Résumé source:** `profile.resume_text` (inline), `RESUME_TEXT_PATH`, or `profile.resume_path`
  (`.txt`/`.md` read directly; `.pdf` needs the optional `pypdf`). LLM-filled fields show
  `profile_key: "llm:<model>"` in the result so you can see exactly what it answered.

## Endpoints

- `GET  /health` — status, real-submit flag, `auth_enabled`, profile-loaded (open, for health checks).
- `GET  /sites` — portals supported; `login_required`/`experimental` flag the account-gated ones.
- `GET  /profile` — the loaded profile (credentials redacted).
- `GET/POST /config/llm` — view / set the LLM config (add your own Groq key; masked in responses).
- `GET  /sessions` — which sites have a saved login session.
- `POST /login` — sign in once and save the session for reuse (see above).
- `POST /apply` — fill one form. Body:

```json
{
  "site": "smartrecruiters",
  "apply_url": "https://jobs.smartrecruiters.com/Company/123-some-role",
  "submission_status": false,
  "profile": { "email": "override@example.com" }
}
```

Response reports `reached_form`, every `filled` field, what was `skipped`, any `missing_required`,
whether a `submit_button_found`, the `screenshot_file` (fill-only), and — on a real submit —
`submitted`, `final_url` and `confirmation`.

## Sites

Generic filler + per-site adapters (`app/sites/`). No account needed for the first step on
**smartrecruiters, atlassian, zerodha, generic** — the best fill-only test targets. Account-gated
(set `credentials.<site>` to let it sign in): **tcs, oraclehcm, amazon, accenture, cognizant, sap,
servicenow**. These are flagged `experimental` because registration/SSO may require email
verification or a captcha that can't be cleared unattended; when login can't complete, the engine
fills whatever renders and reports that a login is needed.

## Testing with real logins

Create your own candidate accounts on the target portals, put them in `profile.json` under
`credentials.<site>`, and run with `submission_status: false` first. The response + screenshot show
whether the real form filled correctly and the site accepted the input. Only set
`ALLOW_REAL_SUBMIT=true` **and** `submission_status: true` when you intend to actually submit.

## Architecture (built to grow)

Layered so each concern stays isolated as form-filling gets more complex:

```
app/
  main.py        FastAPI routes only (thin; delegates to the engine)
  config.py      Settings (pydantic-settings; env/.env), secret masking
  envfile.py     atomic .env upsert (persist the Groq key)
  models.py      request/response schemas (pydantic) — the API contract
  profile.py     applicant profile load + per-request merge
  base.py        ApplyEngine: browser lifecycle, sessions, the apply flow
  filler.py      pure form logic: scan DOM → match fields → fill (no I/O)
  answerer.py    LLM abstraction (Groq/Ollama) + safety gate (soft Qs only)
  storage.py     dev JSON dumps
  sites/         one adapter per portal (login/apply-button/submit wording)
  registry.py    the adapter registry (add a site = one file + one line)
```

Principles: one shared headless browser, per-request contexts serialised behind a lock;
secrets only in `.env`/`sessions/` (gitignored) and masked in responses; real submit double-gated
(`submission_status` **and** `ALLOW_REAL_SUBMIT`); adding a site or an LLM backend is additive, not
a rewrite.

## Adding a site

Drop an adapter in `app/sites/<name>.py` (subclass `ApplyAdapter`; set `name`/`label`, any
apply/submit button wording, and a `prepare()` login if needed) and register it in
`app/registry.py`.
