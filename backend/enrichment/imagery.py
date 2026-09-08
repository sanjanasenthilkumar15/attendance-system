"""
Sentinel Hub imagery
--------------------
Fetches a true-colour Sentinel-2 L2A chip around a lat/lon (optionally near a
date) via the Sentinel Hub Process API, and caches it under
backend/static/images/ so it is both reused and servable to the dashboard at
/static/images/scene_*.png.

Auth: OAuth2 client-credentials (SH_CLIENT_ID / SH_CLIENT_SECRET), token cached
in-process. Circuit-broken; every failure returns {"ok": False}.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

from config import settings
from common.http import CircuitBreaker, get_session

logger = logging.getLogger(__name__)

_OAUTH_URL = "https://services.sentinel-hub.com/oauth/token"
_PROCESS_URL = "https://services.sentinel-hub.com/api/v1/process"
_CHIP_PAD_DEG = 0.015  # ~1.6 km half-width → ~3 km chip
_breaker = CircuitBreaker("sentinel-hub", fail_threshold=2, reset_after=300.0)

_EVALSCRIPT = (
    "//VERSION=3\n"
    'function setup(){return{input:["B02","B03","B04"],output:{bands:3}};}\n'
    "function evaluatePixel(s){return [2.5*s.B04,2.5*s.B03,2.5*s.B02];}"
)

_token = {"value": None, "exp": 0.0}


def available() -> bool:
    return (
        bool(settings.sh_client_id and settings.sh_client_secret)
        and not settings.offline_mode
        and _breaker.state != "open"
    )


def status() -> dict:
    return {
        "configured": bool(settings.sh_client_id and settings.sh_client_secret),
        "breaker": _breaker.state,
    }


def _get_token() -> str | None:
    if _token["value"] and time.time() < _token["exp"] - 60:
        return _token["value"]
    try:
        r = get_session().post(
            _OAUTH_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": settings.sh_client_id,
                "client_secret": settings.sh_client_secret,
            },
            timeout=settings.external_timeout,
        )
        r.raise_for_status()
        j = r.json()
        _token["value"] = j["access_token"]
        _token["exp"] = time.time() + float(j.get("expires_in", 3600))
        return _token["value"]
    except Exception as e:  # noqa: BLE001
        logger.warning("[sentinel-hub] token failed: %s", e)
        return None


def _slug(lat: float, lon: float, date: str | None) -> str:
    base = f"scene_{round(lat, 4)}_{round(lon, 4)}"
    return f"{base}_{date}" if date else base


def get_scene(lat, lon, date: str | None = None, *, force: bool = False) -> dict:
    """{ok, path '/static/...', file Path, bytes, cached}  — {ok: False} on any failure."""
    try:
        lat = float(lat)
        lon = float(lon)
    except (TypeError, ValueError):
        return {"ok": False}

    date = str(date)[:10] if date else None
    fpath = settings.images_dir / f"{_slug(lat, lon, date)}.png"
    rel = f"/static/images/{fpath.name}"

    if fpath.exists() and not force:
        return {"ok": True, "path": rel, "file": fpath,
                "bytes": fpath.read_bytes(), "cached": True}

    if not available() or not _breaker.allow():
        return {"ok": False}

    tok = _get_token()
    if not tok:
        _breaker.record_failure()
        return {"ok": False}

    if date:
        d0 = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        t_from = (d0 - timedelta(days=45)).strftime("%Y-%m-%dT00:00:00Z")
        t_to = (d0 + timedelta(days=15)).strftime("%Y-%m-%dT23:59:59Z")
    else:
        now = datetime.now(timezone.utc)
        t_from = (now - timedelta(days=75)).strftime("%Y-%m-%dT00:00:00Z")
        t_to = now.strftime("%Y-%m-%dT23:59:59Z")

    body = {
        "input": {
            "bounds": {
                "bbox": [lon - _CHIP_PAD_DEG, lat - _CHIP_PAD_DEG,
                         lon + _CHIP_PAD_DEG, lat + _CHIP_PAD_DEG],
                "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"},
            },
            "data": [{
                "type": "sentinel-2-l2a",
                "dataFilter": {
                    "timeRange": {"from": t_from, "to": t_to},
                    "mosaickingOrder": "leastCC",
                    "maxCloudCoverage": 70,
                },
            }],
        },
        "output": {
            "width": 512, "height": 512,
            "responses": [{"identifier": "default", "format": {"type": "image/png"}}],
        },
        "evalscript": _EVALSCRIPT,
    }
    try:
        r = get_session().post(
            _PROCESS_URL, json=body,
            headers={"Authorization": f"Bearer {tok}", "Accept": "image/png"},
            timeout=settings.external_timeout + 20,
        )
        r.raise_for_status()
        if not r.content.startswith(b"\x89PNG"):
            _breaker.record_failure()
            return {"ok": False}
        settings.images_dir.mkdir(parents=True, exist_ok=True)
        fpath.write_bytes(r.content)
        _breaker.record_success()
        logger.info("[sentinel-hub] chip %s (%d bytes)", fpath.name, len(r.content))
        return {"ok": True, "path": rel, "file": fpath,
                "bytes": r.content, "cached": False}
    except Exception as e:  # noqa: BLE001
        _breaker.record_failure(e)
        logger.warning("[sentinel-hub] process (%.4f,%.4f): %s", lat, lon, e)
        return {"ok": False}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("available:", available(), status())
    print(get_scene(22.3511, 70.0634, "2024-02-10"))
