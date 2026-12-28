"""Generic, site-agnostic application-form filler.

Enterprise apply forms differ wildly, but their *fields* are near-universal: name, email, phone,
resume upload, a few free-text answers and a consent checkbox. Rather than hand-code every form,
we read every fillable field out of the live DOM, build a text "signature" for each (its label,
name, id, placeholder, aria-label), and match that signature to a key in the applicant profile.

The filler never clicks Submit. It *locates* the submit button and reports it; the engine decides
whether to click, gated by ``submission_status`` and the server master switch.
"""

from __future__ import annotations

import logging
from typing import Any

from playwright.async_api import Frame, Page

from app.models import FilledField, SkippedField

log = logging.getLogger(__name__)

# Ordered (profile_key, keyword) rules — the FIRST rule whose any keyword is a substring of the
# field signature wins. Specific rules come before broad ones (first/last name before "name").
FIELD_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("first_name", ("first name", "firstname", "given name", "givenname", "first_name", "fname")),
    ("last_name", ("last name", "lastname", "surname", "family name", "last_name", "lname")),
    ("full_name", ("full name", "fullname", "your name", "candidate name", "applicant name", "legal name")),
    ("email", ("e-mail", "email")),
    ("phone", ("phone", "mobile", "contact number", "telephone", "tel ", "tel_", "cell")),
    ("linkedin", ("linkedin",)),
    ("github", ("github",)),
    ("portfolio", ("portfolio", "personal website", "website", "web site", "personal site")),
    ("current_company", ("current company", "present company", "current employer", "employer",
                         "current organization", "current organisation", "company name", "company")),
    ("current_title", ("current title", "job title", "current designation", "designation",
                       "current role", "headline", "position title")),
    ("experience_years", ("years of experience", "total experience", "experience in years",
                          "work experience", "years experience")),
    ("address", ("address line", "street address", "address")),
    ("city", ("city", "town")),
    ("state", ("state", "province", "region")),
    ("country", ("country", "nationality")),
    ("postal_code", ("postal code", "post code", "postcode", "zip code", "zip", "pincode", "pin code")),
    ("notice_period", ("notice period", "notice")),
    ("expected_salary", ("expected salary", "expected ctc", "expected compensation", "salary expectation")),
    ("current_salary", ("current salary", "current ctc", "present salary")),
    ("how_did_you_hear", ("how did you hear", "referral source", "source", "how were you referred")),
    ("cover_letter", ("cover letter", "why do you", "why are you", "motivation", "message to",
                      "additional information", "anything else", "comments", "cover_letter")),
]

# Signatures that mean "upload your CV here".
_RESUME_HINTS = ("resume", "cv", "curriculum", "upload your", "attach", "attachment")
_COVER_FILE_HINTS = ("cover letter", "cover_letter")
# Consent / terms checkboxes we may tick when profile.consent is true.
_CONSENT_HINTS = ("consent", "agree", "terms", "privacy", "gdpr", "i confirm", "acknowledge",
                  "authorize", "authorise", "declaration")
# Button text that indicates the final submit (we look for these but gate the click).
SUBMIT_HINTS = ("submit application", "submit your application", "submit", "send application",
                "finish", "apply now", "complete application")

# The JS that walks the DOM and returns a descriptor per fillable field. Each element gets a
# stable `data-aaf-idx` attribute so we can address it from Python afterwards.
_SCAN_JS = r"""
() => {
  const out = [];
  let idx = 0;
  // Read a label's wording WITHOUT any controls it wraps, so a <select>'s option labels don't
  // pollute the signature (e.g. "United States" would otherwise match the state rule).
  const cleanText = (node) => {
    if (!node) return '';
    try { const c = node.cloneNode(true); c.querySelectorAll('input,select,textarea').forEach(n => n.remove()); return c.textContent || ''; }
    catch (e) { return node.textContent || ''; }
  };
  const labelFor = (el) => {
    const bits = [];
    try { if (el.labels) for (const l of el.labels) bits.push(cleanText(l)); } catch (e) {}
    const al = el.getAttribute('aria-label'); if (al) bits.push(al);
    const lb = el.getAttribute('aria-labelledby');
    if (lb) for (const id of lb.split(/\s+/)) { const n = document.getElementById(id); if (n) bits.push(cleanText(n)); }
    bits.push(cleanText(el.closest('label')));
    let prev = el.previousElementSibling;
    for (let i = 0; i < 2 && prev; i++) { if (/label|span|div|p/i.test(prev.tagName)) bits.push(prev.textContent || ''); prev = prev.previousElementSibling; }
    return bits.join(' ');
  };
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const s = window.getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && (r.width > 0 || r.height > 0);
  };
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || (tag === 'select' ? 'select' : 'text')).toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'search'].includes(type)) continue;
    if (el.disabled || el.readOnly) continue;
    if (!visible(el)) continue;
    el.setAttribute('data-aaf-idx', String(idx));
    const sig = [el.getAttribute('name'), el.id, el.getAttribute('placeholder'),
                 labelFor(el)].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim().toLowerCase();
    const required = el.required || el.getAttribute('aria-required') === 'true';
    let options = null;
    if (tag === 'select') options = Array.from(el.options).map(o => (o.textContent || '').trim());
    out.push({ idx, tag, type, sig: sig.slice(0, 200), required, options });
    idx++;
  }
  return out;
};
"""

# Text that looks submit-ish but is NOT the application's submit (avoids false positives like the
# "Submit feedback" link on SmartRecruiters' bot-wall page).
_SUBMIT_NEGATIVES = ("feedback", "report", "cookie", "ticket", "question", "search", "subscribe",
                     "newsletter", "contact")

_SUBMIT_JS = r"""
(cfg) => {
  const hints = cfg.hints, neg = cfg.neg;
  // Prefer a real form submit control, then fall back to text-matched buttons.
  const strong = Array.from(document.querySelectorAll("input[type=submit], button[type=submit]"))
    .filter(el => el.offsetParent !== null);
  for (const el of strong) {
    const t = ((el.value || '') + ' ' + (el.textContent || '')).replace(/\s+/g, ' ').trim().toLowerCase();
    if (neg.some(n => t.includes(n))) continue;
    return (t || 'submit').slice(0, 80);
  }
  const cands = Array.from(document.querySelectorAll("button, a[role=button], [role=button]"))
    .filter(el => el.offsetParent !== null);
  for (const el of cands) {
    const t = ((el.value || '') + ' ' + (el.textContent || '') + ' ' +
               (el.getAttribute('aria-label') || '')).replace(/\s+/g, ' ').trim().toLowerCase();
    if (!t || neg.some(n => t.includes(n))) continue;
    for (const h of hints) if (t.includes(h)) return t.slice(0, 80);
  }
  return null;
};
"""


def match_profile_key(sig: str) -> str | None:
    for key, keywords in FIELD_RULES:
        if any(k in sig for k in keywords):
            return key
    return None


def _coerce(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


async def fill_form(frame: Page | Frame, profile: dict[str, Any], answerer: Any = None) -> dict[str, Any]:
    """Fill every matchable field in `frame` from `profile`. Returns a report dict with
    filled/skipped/missing_required and whether a submit button exists. Does NOT submit.

    `answerer` (optional): an app.answerer.Answerer. For fields with no profile value, it is asked
    for a résumé-grounded answer — but only for soft text/select questions (it declines eligibility
    / EEO / compensation questions itself). Still never submits; submission_status gates that."""
    fields = await frame.evaluate(_SCAN_JS)
    filled: list[FilledField] = []
    skipped: list[SkippedField] = []
    missing_required: list[str] = []

    resume_path = profile.get("resume_path") or profile.get("resume")
    cover_path = profile.get("cover_letter_path")
    consent = bool(profile.get("consent", True))

    for f in fields:
        idx, tag, ftype, sig = f["idx"], f["tag"], f["type"], f["sig"]
        loc = frame.locator(f'[data-aaf-idx="{idx}"]')
        hint = sig[:60] or f"{tag}/{ftype}"

        try:
            if ftype == "file":
                target = resume_path if any(h in sig for h in _RESUME_HINTS) or not sig else None
                if any(h in sig for h in _COVER_FILE_HINTS) and cover_path:
                    target = cover_path
                if not target:
                    skipped.append(SkippedField(selector_hint=hint, reason="file field, no matching profile path"))
                    continue
                await loc.set_input_files(target)
                filled.append(FilledField(selector_hint=hint, profile_key="resume_path",
                                          kind="file", value=str(target).split("/")[-1]))
                continue

            if ftype == "checkbox":
                if any(h in sig for h in _CONSENT_HINTS) and consent:
                    await loc.check()
                    filled.append(FilledField(selector_hint=hint, profile_key="consent",
                                              kind="checkbox", value="checked"))
                else:
                    skipped.append(SkippedField(selector_hint=hint, reason="checkbox not a known consent field"))
                continue

            if ftype == "radio":
                skipped.append(SkippedField(selector_hint=hint, reason="radio group (ambiguous) — skipped"))
                continue

            key = match_profile_key(sig)
            value = profile.get(key) if key else None

            # Derive full_name / first / last from each other when possible.
            if key == "full_name" and not value:
                fn, ln = profile.get("first_name"), profile.get("last_name")
                if fn or ln:
                    value = " ".join(p for p in (fn, ln) if p)
            if key in ("first_name", "last_name") and not value and profile.get("full_name"):
                parts = str(profile["full_name"]).split()
                if parts:
                    value = parts[0] if key == "first_name" else " ".join(parts[1:]) or parts[-1]

            if key is None or value in (None, ""):
                # No profile value — try the LLM answerer for soft custom questions (it declines
                # sensitive ones itself). Only for free-text and single-select fields.
                llm_ok = tag == "textarea" or tag == "select" or (tag == "input" and ftype == "text")
                llm_val = None
                if answerer is not None and getattr(answerer, "enabled", False) and llm_ok:
                    opts = f.get("options") if tag == "select" else None
                    llm_val = await answerer.answer(sig, opts, "select" if tag == "select" else "text",
                                                    profile)
                if llm_val:
                    pk = f"llm:{answerer.label}"
                    if tag == "select":
                        await loc.select_option(label=llm_val)
                        filled.append(FilledField(selector_hint=hint, profile_key=pk,
                                                  kind="select", value=str(llm_val)))
                    else:
                        await loc.fill(str(llm_val))
                        filled.append(FilledField(selector_hint=hint, profile_key=pk,
                                                  kind="textarea" if tag == "textarea" else "text",
                                                  value=str(llm_val)[:200]))
                    continue
                if f["required"]:
                    missing_required.append(f"{key or 'unknown'} :: {hint}")
                else:
                    skipped.append(SkippedField(selector_hint=hint,
                                                reason=f"no profile value (matched '{key}')" if key
                                                else "no profile field matched"))
                continue

            if tag == "select":
                opts = f.get("options") or []
                want = _coerce(value).lower()
                choice = next((o for o in opts if want and want in o.lower()), None)
                if choice:
                    await loc.select_option(label=choice)
                    filled.append(FilledField(selector_hint=hint, profile_key=key, kind="select", value=choice))
                else:
                    skipped.append(SkippedField(selector_hint=hint,
                                                reason=f"no option matched '{value}'"))
                continue

            await loc.fill(_coerce(value))
            kind = "textarea" if tag == "textarea" else "text"
            filled.append(FilledField(selector_hint=hint, profile_key=key, kind=kind, value=_coerce(value)))
        except Exception as exc:  # noqa: BLE001
            skipped.append(SkippedField(selector_hint=hint, reason=f"fill error: {str(exc)[:80]}"))

    submit_label = None
    try:
        submit_label = await frame.evaluate(
            _SUBMIT_JS, {"hints": list(SUBMIT_HINTS), "neg": list(_SUBMIT_NEGATIVES)})
    except Exception:  # noqa: BLE001, S110
        pass

    return {
        "filled": filled,
        "skipped": skipped,
        "missing_required": missing_required,
        "submit_button_found": submit_label is not None,
        "submit_label": submit_label,
    }
