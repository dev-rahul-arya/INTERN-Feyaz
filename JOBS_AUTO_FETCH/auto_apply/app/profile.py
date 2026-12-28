"""Load the applicant profile (profile.json) and merge per-request overrides.

Precedence for any field (including ``submission_status``):

    request override   >   profile.json value   >   built-in default

``credentials`` is merged one level deep (per-site), so a request can add credentials for one
site without wiping the others stored in profile.json.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# Fields a typical ATS marks required; used to report what's still missing after a fill.
DEFAULT_REQUIRED = ("first_name", "last_name", "email", "phone")


class ProfileStore:
    def __init__(self, path: Path):
        self._path = path
        self._base: dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        if self._path.exists():
            try:
                self._base = json.loads(self._path.read_text(encoding="utf-8"))
                log.info("Loaded applicant profile from %s", self._path)
            except ValueError as exc:
                log.error("profile.json is not valid JSON (%s); using an empty profile.", exc)
                self._base = {}
        else:
            log.warning("No profile at %s; using an empty profile (set PROFILE_PATH or create it).",
                        self._path)
            self._base = {}

    @property
    def loaded(self) -> bool:
        return bool(self._base)

    def merged(self, override: dict[str, Any] | None) -> dict[str, Any]:
        """Return profile.json overlaid with a per-request override dict."""
        out: dict[str, Any] = dict(self._base)
        if override:
            creds = {**(out.get("credentials") or {}), **(override.get("credentials") or {})}
            out.update({k: v for k, v in override.items() if k != "credentials"})
            if creds:
                out["credentials"] = creds
        return out


def effective_submission_status(profile: dict[str, Any], request_value: bool | None) -> bool:
    """request override > profile.json > False."""
    if request_value is not None:
        return bool(request_value)
    if isinstance(profile.get("submission_status"), bool):
        return profile["submission_status"]
    return False
