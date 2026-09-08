"""
Gemini client (google-genai)
----------------------------
Thin wrapper with the same resilience contract as the other integrations:
  * disk cache (survives restarts, makes reruns free / offline)
  * circuit breaker (stop calling after repeated failures)
  * every function returns None on failure — callers fall back

Text:   generate_text(prompt, system=..., json_out=...)
Vision: generate_with_image(prompt, image_bytes, mime_type=...)
"""
from __future__ import annotations

import collections
import hashlib
import json
import logging
import re
import threading
import time

from config import settings
from common.cache import JsonCache
from common.http import CircuitBreaker

logger = logging.getLogger(__name__)

_breaker = CircuitBreaker("gemini", fail_threshold=3, reset_after=180.0)

# Shared client-side rate limiter — the Gemini free tier allows ~15 requests
# per minute per model; we stay under that across all threads.
_rate_lock = threading.Lock()
_rate_calls: "collections.deque[float]" = collections.deque()


def _rate_gate() -> None:
    limit = max(1, settings.gemini_rpm)
    with _rate_lock:
        now = time.time()
        while _rate_calls and now - _rate_calls[0] > 60.0:
            _rate_calls.popleft()
        if len(_rate_calls) >= limit:
            wait = 60.0 - (now - _rate_calls[0]) + 0.4
            if wait > 0:
                logger.info("[gemini] rate limit — sleeping %.1fs", wait)
                time.sleep(wait)
            now = time.time()
            while _rate_calls and now - _rate_calls[0] > 60.0:
                _rate_calls.popleft()
        _rate_calls.append(time.time())
_cache = JsonCache(settings.cache_dir / "gemini.json", default_ttl=30 * 24 * 3600)

_client = None
_client_failed = False


def _get_client():
    global _client, _client_failed
    if _client is not None or _client_failed:
        return _client
    if not settings.gemini_ready:
        _client_failed = True
        return None
    try:
        from google import genai
        from google.genai import types

        # Gemini enforces a >= 10s request deadline; give it real headroom
        # (3.6-flash "thinking" responses can take a while) regardless of the
        # tighter EXTERNAL_TIMEOUT_SECONDS used for other services.
        timeout_ms = max(int(settings.external_timeout * 1000), 45000)
        _client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )
    except Exception as e:  # noqa: BLE001
        _client_failed = True
        logger.warning("[gemini] client init failed: %s", e)
    return _client


def available() -> bool:
    return (
        settings.gemini_ready
        and _get_client() is not None
        and _breaker.state != "open"
    )


def status() -> dict:
    return {
        "ready": settings.gemini_ready,
        "model": settings.gemini_model,
        "breaker": _breaker.state,
        "cache": _cache.stats(),
    }


def _key(*parts: str) -> str:
    return hashlib.sha256("||".join(parts).encode("utf-8")).hexdigest()[:32]


def _config(system: str | None, json_out: bool):
    from google.genai import types

    kwargs = {
        "automatic_function_calling": types.AutomaticFunctionCallingConfig(
            disable=True
        ),
    }
    if system:
        kwargs["system_instruction"] = system
    if json_out:
        kwargs["response_mime_type"] = "application/json"
    return types.GenerateContentConfig(**kwargs)


def generate_text(
    prompt: str,
    *,
    system: str | None = None,
    json_out: bool = False,
    cache: bool = True,
) -> str | None:
    if not settings.gemini_ready:
        return None
    ck = _key("text", settings.gemini_model, system or "", str(json_out), prompt)
    if cache:
        hit = _cache.get(ck)
        if hit is not None:
            return hit
    if not _breaker.allow():
        return None
    client = _get_client()
    if client is None:
        return None
    try:
        _rate_gate()
        resp = client.models.generate_content(
            model=settings.gemini_model,
            contents=prompt,
            config=_config(system, json_out),
        )
        text = (getattr(resp, "text", None) or "").strip()
        _breaker.record_success()
        if text and cache:
            _cache.set(ck, text)
        return text or None
    except Exception as e:  # noqa: BLE001
        _breaker.record_failure(e)
        logger.warning("[gemini] generate_text failed: %s", e)
        return None


def generate_with_image(
    prompt: str,
    image_bytes: bytes,
    *,
    mime_type: str = "image/png",
    json_out: bool = True,
    cache: bool = True,
) -> str | None:
    if not settings.gemini_ready:
        return None
    img_hash = hashlib.sha256(image_bytes).hexdigest()[:16]
    ck = _key("img", settings.gemini_model, str(json_out), img_hash, prompt)
    if cache:
        hit = _cache.get(ck)
        if hit is not None:
            return hit
    if not _breaker.allow():
        return None
    client = _get_client()
    if client is None:
        return None
    try:
        from google.genai import types

        _rate_gate()
        resp = client.models.generate_content(
            model=settings.gemini_model,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                prompt,
            ],
            config=_config(None, json_out),
        )
        text = (getattr(resp, "text", None) or "").strip()
        _breaker.record_success()
        if text and cache:
            _cache.set(ck, text)
        return text or None
    except Exception as e:  # noqa: BLE001
        _breaker.record_failure(e)
        logger.warning("[gemini] generate_with_image failed: %s", e)
        return None


def parse_json(text: str | None) -> dict | None:
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?", "", t).rstrip("`").strip()
    try:
        return json.loads(t)
    except Exception:  # noqa: BLE001
        m = re.search(r"\{.*\}", t, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:  # noqa: BLE001
                return None
    return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("status:", status())
    print("text  :", generate_text("Reply with exactly one word: pong", cache=False))
