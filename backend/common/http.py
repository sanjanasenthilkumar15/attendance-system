"""
Resilient HTTP layer
--------------------
One pooled requests.Session with retries, plus a CircuitBreaker so a single
slow or broken dependency (FIRMS, OSM, Open-Meteo, STAC, Gemini) never stalls
a pipeline run — after a couple of failures the breaker opens and callers use
their fallback path without making a network call until it half-opens again.
"""
from __future__ import annotations

import logging
import threading
import time

import requests
from requests.adapters import HTTPAdapter

try:  # urllib3 v1/v2 compatibility
    from urllib3.util.retry import Retry
except Exception:  # pragma: no cover
    from requests.packages.urllib3.util.retry import Retry  # type: ignore

logger = logging.getLogger(__name__)

_session: requests.Session | None = None
_session_lock = threading.Lock()


def get_session() -> requests.Session:
    """Process-wide pooled session with sane retry defaults."""
    global _session
    if _session is None:
        with _session_lock:
            if _session is None:
                s = requests.Session()
                retry = Retry(
                    total=2,
                    connect=2,
                    read=1,
                    backoff_factor=0.4,
                    status_forcelist=(429, 500, 502, 503, 504),
                    allowed_methods=frozenset(["GET", "POST"]),
                    raise_on_status=False,
                )
                adapter = HTTPAdapter(
                    max_retries=retry, pool_connections=10, pool_maxsize=10
                )
                s.mount("https://", adapter)
                s.mount("http://", adapter)
                s.headers.update(
                    {"User-Agent": "IndustrialFireMonitor/1.0 (SIH26162)"}
                )
                _session = s
    return _session


class CircuitBreaker:
    """
    Trips OPEN after `fail_threshold` consecutive failures and stays open for
    `reset_after` seconds. While open, `allow()` returns False. After the
    cooldown it goes HALF-OPEN and permits a single trial call.
    """

    def __init__(
        self,
        name: str,
        fail_threshold: int = 2,
        reset_after: float = 120.0,
    ) -> None:
        self.name = name
        self.fail_threshold = max(1, fail_threshold)
        self.reset_after = reset_after
        self._fails = 0
        self._opened_at = 0.0
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            if self._fails < self.fail_threshold:
                return True
            if time.time() - self._opened_at >= self.reset_after:
                logger.info("[circuit:%s] half-open — allowing trial call", self.name)
                self._fails = self.fail_threshold - 1
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            if self._fails:
                logger.info("[circuit:%s] recovered", self.name)
            self._fails = 0
            self._opened_at = 0.0

    def record_failure(self, exc: BaseException | None = None) -> None:
        with self._lock:
            self._fails += 1
            if self._fails >= self.fail_threshold and self._opened_at == 0.0:
                self._opened_at = time.time()
                logger.warning(
                    "[circuit:%s] OPEN after %d failures (%s)",
                    self.name,
                    self._fails,
                    exc,
                )

    @property
    def state(self) -> str:
        with self._lock:
            if self._fails < self.fail_threshold:
                return "closed"
            if time.time() - self._opened_at >= self.reset_after:
                return "half-open"
            return "open"


def request_json(
    breaker: CircuitBreaker,
    method: str,
    url: str,
    *,
    timeout: float,
    **kwargs,
):
    """
    Perform a GET/POST and return parsed JSON, guarded by `breaker`.
    Returns None on any failure (caller is expected to fall back).
    """
    if not breaker.allow():
        logger.debug("[circuit:%s] open — skipping %s %s", breaker.name, method, url)
        return None
    try:
        resp = get_session().request(method.upper(), url, timeout=timeout, **kwargs)
        resp.raise_for_status()
        data = resp.json()
        breaker.record_success()
        return data
    except Exception as e:  # noqa: BLE001 — broad by design; callers fall back
        breaker.record_failure(e)
        logger.warning("[http] %s %s failed: %s", method, url, e)
        return None


def request_text(
    breaker: CircuitBreaker,
    method: str,
    url: str,
    *,
    timeout: float,
    **kwargs,
) -> str | None:
    """Same as request_json but returns response text (used for FIRMS CSV)."""
    if not breaker.allow():
        logger.debug("[circuit:%s] open — skipping %s %s", breaker.name, method, url)
        return None
    try:
        resp = get_session().request(method.upper(), url, timeout=timeout, **kwargs)
        resp.raise_for_status()
        text = resp.text
        breaker.record_success()
        return text
    except Exception as e:  # noqa: BLE001
        breaker.record_failure(e)
        logger.warning("[http] %s %s failed: %s", method, url, e)
        return None
