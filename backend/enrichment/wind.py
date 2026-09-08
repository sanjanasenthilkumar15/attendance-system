"""
Wind enrichment — Open-Meteo (no API key)
----------------------------------------
`get_wind(lat, lon, day)` returns {speed_ms, score, source}, where `score` is
the daily-max 10 m wind speed normalised to 0..1 (>= 10 m/s -> 1.0).

Resolution order:  wind_cache table  ->  Open-Meteo  ->  0.5 fallback.
  * recent dates (<= 5 days old) use the forecast endpoint with past_days
  * older dates use the historical archive endpoint
A circuit breaker means that once Open-Meteo is failing we stop calling it for
the rest of the run and every row just takes the fallback.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from config import settings
from common.http import CircuitBreaker, request_json
from db.database import wind_cache_get, wind_cache_set

logger = logging.getLogger(__name__)

_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
_WIND_FULL_SCALE_MS = 10.0

_breaker = CircuitBreaker("open-meteo", fail_threshold=2, reset_after=120.0)

FALLBACK = {"speed_ms": None, "score": 0.5, "source": "fallback"}


def _norm_day(day) -> str | None:
    if day is None:
        return None
    s = str(day)[:10]
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return s
    except ValueError:
        return None


def _use_forecast(day: str | None) -> bool:
    if not day:
        return True
    d = datetime.strptime(day, "%Y-%m-%d").date()
    today = datetime.now(timezone.utc).date()
    return -1 <= (today - d).days <= 5


def _score(speed_ms: float | None) -> float:
    if speed_ms is None:
        return 0.5
    return max(0.0, min(speed_ms / _WIND_FULL_SCALE_MS, 1.0))


def get_wind(lat, lon, day=None) -> dict:
    try:
        lat = float(lat)
        lon = float(lon)
        if lat != lat or lon != lon:  # NaN
            raise ValueError
    except (TypeError, ValueError):
        return dict(FALLBACK)

    day_norm = _norm_day(day)
    cache_day = day_norm or "recent"
    lat_r, lon_r = round(lat, 2), round(lon, 2)

    cached = wind_cache_get(lat_r, lon_r, cache_day)
    if cached and cached.get("score") is not None:
        return {
            "speed_ms": cached.get("speed_ms"),
            "score": cached["score"],
            "source": "cache",
        }

    if not settings.enable_live_wind or settings.offline_mode:
        return dict(FALLBACK)

    speed = _fetch(lat, lon, day_norm)
    if speed is None:
        return dict(FALLBACK)

    result = {
        "speed_ms": round(speed, 2),
        "score": round(_score(speed), 3),
        "source": "open-meteo",
    }
    wind_cache_set(lat_r, lon_r, cache_day, result["speed_ms"], result["score"])
    return result


def _fetch(lat: float, lon: float, day: str | None) -> float | None:
    common = {
        "latitude": lat,
        "longitude": lon,
        "daily": "wind_speed_10m_max",
        "wind_speed_unit": "ms",
        "timezone": "UTC",
    }
    if _use_forecast(day):
        url = _FORECAST_URL
        params = {**common, "past_days": 7, "forecast_days": 1}
    else:
        url = _ARCHIVE_URL
        params = {**common, "start_date": day, "end_date": day}

    data = request_json(
        _breaker, "GET", url, timeout=settings.external_timeout, params=params
    )
    if not data:
        return None
    daily = data.get("daily") or {}
    times = daily.get("time") or []
    vals = daily.get("wind_speed_10m_max") or []
    if not vals:
        return None
    if day and day in times:
        v = vals[times.index(day)]
        if v is not None:
            return float(v)
    for v in reversed(vals):
        if v is not None:
            return float(v)
    return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    from db.database import init_db

    init_db()
    for la, lo, dy in [
        (22.35, 70.06, None),
        (22.35, 70.06, "2024-02-10"),
        (28.61, 77.20, "2020-05-01"),
    ]:
        print(la, lo, dy, "->", get_wind(la, lo, dy))
