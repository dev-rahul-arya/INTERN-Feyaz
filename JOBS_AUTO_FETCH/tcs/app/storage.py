"""Dev-only JSON dumps of search results to output/{timestamp}.json.

Only active when OUTPUT_MODE=dev. Files older than OUTPUT_TTL_MINUTES are pruned on each write and
at startup, matching the reference rule: save only in dev mode and only within the TTL window.
"""

import logging
import time
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from app.config import Settings

log = logging.getLogger(__name__)


class DevDump:
    def __init__(self, settings: Settings):
        self.enabled = settings.output_mode == "dev"
        self._dir = settings.output_dir
        self._ttl_s = settings.output_ttl_minutes * 60

    def save(self, result: BaseModel) -> str | None:
        """Write the result to output/{timestamp}.json; return the path (or None if disabled)."""
        if not self.enabled:
            return None
        self._dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%dT%H%M%S_%f")
        path = self._dir / f"{ts}.json"
        path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        self.prune()
        log.info("Saved results to %s", path)
        return str(path)

    def prune(self) -> None:
        if not self.enabled or not self._dir.exists():
            return
        now = time.time()
        for path in self._dir.glob("*.json"):
            if now - path.stat().st_mtime > self._ttl_s:
                path.unlink(missing_ok=True)
