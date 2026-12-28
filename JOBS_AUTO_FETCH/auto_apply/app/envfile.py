"""Minimal, dependency-free .env upsert.

Persists settings (e.g. the Groq API key submitted via the API) back to the .env file so they
survive a restart, without disturbing other lines or comments. Values are always single-quoted and
newline-stripped. This writes secrets to disk: the file is gitignored, and callers must never log
or echo the raw value.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)


def _format_line(key: str, value: str) -> str:
    safe = value.replace("\n", " ").replace("\r", " ").replace("'", "")
    return f"{key}='{safe}'"


def upsert_env(path: str | Path, updates: dict[str, str]) -> None:
    """Create or update KEY='value' lines in `path` for each item in `updates` (atomic write)."""
    p = Path(path)
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    remaining = dict(updates)

    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        key = stripped.split("=", 1)[0].strip() if ("=" in stripped and not stripped.startswith("#")) else None
        if key and key in remaining:
            out.append(_format_line(key, remaining.pop(key)))
        else:
            out.append(line)
    for key, value in remaining.items():
        out.append(_format_line(key, value))

    # Atomic replace so a crash can't leave a half-written .env.
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".env.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out) + "\n")
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    log.info("Persisted %d setting(s) to %s", len(updates), p)
