"""
Tiny thread-safe TTL cache backed by one JSON file per namespace.

Used for unstructured lookups that should survive restarts and work offline:
Gemini responses, STAC item hrefs, geocode results, etc. Structured caches
that need querying (land-cover grid, wind-by-date) live in SQLite tables
instead — see db/database.py.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

_YEAR = 365 * 24 * 3600


class JsonCache:
    def __init__(self, path: str | Path, default_ttl: float = 30 * 24 * 3600) -> None:
        self.path = Path(path)
        self.default_ttl = default_ttl
        self._lock = threading.RLock()
        self._data: dict[str, dict] = {}
        self._loaded = False

    # ── internal ─────────────────────────────────────────────────────────
    def _load(self) -> None:
        if self._loaded:
            return
        try:
            if self.path.exists():
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            logger.warning("[cache] unreadable %s: %s — starting empty", self.path, e)
            self._data = {}
        self._loaded = True

    def _flush(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(self._data, ensure_ascii=False), encoding="utf-8"
            )
            tmp.replace(self.path)
        except Exception as e:  # noqa: BLE001
            logger.warning("[cache] could not write %s: %s", self.path, e)

    # ── public ───────────────────────────────────────────────────────────
    def get(self, key: str) -> Any | None:
        with self._lock:
            self._load()
            entry = self._data.get(key)
            if not entry:
                return None
            exp = entry.get("exp", 0)
            if exp and exp < time.time():
                self._data.pop(key, None)
                return None
            return entry.get("val")

    def set(self, key: str, val: Any, ttl: float | None = None) -> None:
        if val is None:
            return
        with self._lock:
            self._load()
            ttl = self.default_ttl if ttl is None else ttl
            exp = 0 if ttl <= 0 else time.time() + ttl
            self._data[key] = {"val": val, "exp": exp}
            self._flush()

    def get_or_set(
        self, key: str, producer: Callable[[], Any], ttl: float | None = None
    ) -> Any:
        hit = self.get(key)
        if hit is not None:
            return hit
        val = producer()
        self.set(key, val, ttl)
        return val

    def stats(self) -> dict:
        with self._lock:
            self._load()
            now = time.time()
            live = sum(
                1 for e in self._data.values() if not e.get("exp") or e["exp"] >= now
            )
            return {"path": str(self.path), "entries": len(self._data), "live": live}
