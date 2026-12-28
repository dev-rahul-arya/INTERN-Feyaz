"""Optional LLM answerer for custom screening questions not covered by profile.json.

When the generic filler meets a field it can't map to a profile key (e.g. "How are you using AI
in your current role?", "Why do you want to work here?"), it asks a free Llama model, grounded on
the candidate's résumé + profile, for a concise answer. Pluggable backend:

  * ollama (local, private)  — nothing leaves the machine. Default.
  * groq   (cloud, free tier)— faster/stronger, but the résumé text is sent to Groq.

Hard safety rule: the LLM NEVER answers eligibility / legal / EEO / compensation questions
(work authorization, visa, citizenship, gender, veteran, disability, salary). Those are left to
profile.json or the candidate — fabricating them would be misrepresentation on a real application.
And nothing is ever submitted here regardless: submission_status still gates that.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)

# Questions the LLM must NOT answer (leave to profile / the human).
_SENSITIVE = (
    # work eligibility / legal
    "work authorization", "authorized to work", "authorisation", "right to work", "eligible to work",
    "visa", "sponsorship", "sponsor", "citizen", "citizenship", "immigration", "green card",
    "security clearance",
    # EEO / demographics
    "gender", "race", "ethnicity", "veteran", "disability", "sexual orientation", "lgbt",
    "pregnan", "marital", "religion",
    # compensation (don't invent numbers)
    "salary", "compensation", "ctc", "expected pay", "pay expectation", "desired pay",
)


def is_sensitive(question: str) -> bool:
    q = (question or "").lower()
    return any(term in q for term in _SENSITIVE)


def load_resume_text(profile: dict[str, Any], resume_text_path: str = "", max_chars: int = 6000) -> str:
    """Best-effort résumé text for grounding. Order: inline profile.resume_text > resume_text_path >
    profile.resume_path (.txt/.md read directly; .pdf via pypdf if installed)."""
    inline = profile.get("resume_text")
    if isinstance(inline, str) and inline.strip():
        return inline[:max_chars]
    path = resume_text_path or profile.get("resume_text_path") or profile.get("resume_path") or ""
    if not path:
        return ""
    p = Path(path)
    if not p.exists():
        return ""
    if p.suffix.lower() in (".txt", ".md", ""):
        try:
            return p.read_text(encoding="utf-8", errors="ignore")[:max_chars]
        except Exception:  # noqa: BLE001
            return ""
    if p.suffix.lower() == ".pdf":
        try:
            from pypdf import PdfReader  # optional dependency
            reader = PdfReader(str(p))
            text = "\n".join((pg.extract_text() or "") for pg in reader.pages)
            return text[:max_chars]
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not parse PDF résumé (%s); install pypdf or supply resume_text_path.", exc)
            return ""
    return ""


def _profile_facts(profile: dict[str, Any]) -> str:
    keys = ("full_name", "first_name", "last_name", "current_title", "current_company",
            "experience_years", "city", "country", "linkedin", "github", "notice_period")
    bits = [f"{k}: {profile[k]}" for k in keys if profile.get(k)]
    return "; ".join(bits)


_SYSTEM = (
    "You help a candidate fill a job application form. Answer ONLY using facts in the provided "
    "résumé and profile. Be concise and truthful. NEVER invent employers, dates, degrees, numbers, "
    "or eligibility. If the answer is not supported by the résumé/profile, return an empty string. "
    "For a multiple-choice question, return EXACTLY one of the provided options, verbatim."
)


class Answerer:
    def __init__(self, backend: str, *, ollama_url: str, ollama_model: str,
                 groq_api_key: str, groq_model: str, resume_text: str, timeout_s: float = 30.0):
        self.resume_text = resume_text
        self._ollama_url = ollama_url.rstrip("/")
        self._ollama_model = ollama_model
        self._groq_key = groq_api_key
        self._groq_model = groq_model
        self._timeout = timeout_s
        # Resolve "auto": prefer groq if a key is set, else ollama.
        if backend == "auto":
            backend = "groq" if groq_api_key else "ollama"
        self.backend = backend  # "off" | "ollama" | "groq"

    @property
    def enabled(self) -> bool:
        return self.backend in ("ollama", "groq")

    @property
    def label(self) -> str:
        return {"ollama": f"ollama:{self._ollama_model}",
                "groq": f"groq:{self._groq_model}"}.get(self.backend, "off")

    def _build_prompt(self, question: str, options: list[str] | None, kind: str,
                      profile: dict[str, Any]) -> str:
        parts = []
        if self.resume_text:
            parts.append("RÉSUMÉ:\n" + self.resume_text)
        facts = _profile_facts(profile)
        if facts:
            parts.append("PROFILE: " + facts)
        parts.append(f"QUESTION ({kind}): {question}")
        if options:
            opts = [o for o in options if o and o.strip() and o.strip() not in ("--", "Select...")]
            parts.append("OPTIONS (pick exactly one, verbatim): " + " | ".join(opts))
        parts.append('Return JSON only: {"answer": "<your answer, or empty string>"}')
        return "\n\n".join(parts)

    async def answer(self, question: str, options: list[str] | None, kind: str,
                     profile: dict[str, Any]) -> str | None:
        """Return a grounded answer, or None (unsupported / sensitive / backend error / no résumé)."""
        if not self.enabled:
            return None
        if is_sensitive(question):
            return None
        if not self.resume_text and not _profile_facts(profile):
            return None
        prompt = self._build_prompt(question, options, kind, profile)
        try:
            raw = await (self._ask_groq(prompt) if self.backend == "groq" else self._ask_ollama(prompt))
        except Exception as exc:  # noqa: BLE001
            log.warning("LLM answer failed (%s): %s", self.backend, str(exc)[:120])
            return None
        ans = _parse_answer(raw)
        if not ans:
            return None
        # For a select, snap to a real option (case-insensitive contains); else drop.
        if options:
            valid = [o for o in options if o and o.strip() not in ("--", "Select...")]
            match = next((o for o in valid if ans.strip().lower() == o.strip().lower()), None) \
                or next((o for o in valid if ans.strip().lower() in o.strip().lower()
                         or o.strip().lower() in ans.strip().lower()), None)
            return match
        return ans.strip()[:2000]

    async def _ask_ollama(self, prompt: str) -> str:
        async with httpx.AsyncClient(timeout=self._timeout) as cx:
            r = await cx.post(f"{self._ollama_url}/api/chat", json={
                "model": self._ollama_model, "stream": False, "format": "json",
                "messages": [{"role": "system", "content": _SYSTEM},
                             {"role": "user", "content": prompt}]})
            r.raise_for_status()
            return r.json().get("message", {}).get("content", "")

    async def _ask_groq(self, prompt: str) -> str:
        async with httpx.AsyncClient(timeout=self._timeout) as cx:
            r = await cx.post("https://api.groq.com/openai/v1/chat/completions",
                              headers={"Authorization": f"Bearer {self._groq_key}"},
                              json={"model": self._groq_model, "temperature": 0.2,
                                    "response_format": {"type": "json_object"},
                                    "messages": [{"role": "system", "content": _SYSTEM},
                                                 {"role": "user", "content": prompt}]})
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]


def _parse_answer(raw: str) -> str:
    if not raw:
        return ""
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return str(obj.get("answer", "")).strip()
    except ValueError:
        m = re.search(r'"answer"\s*:\s*"([^"]*)"', raw)
        if m:
            return m.group(1).strip()
        return raw.strip()[:2000]
    return ""
