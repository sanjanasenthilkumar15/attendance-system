"""
Site-level downwind hazard screening
------------------------------------
Answers "if this site is burning, which way could smoke / gas drift, and how far?" — as a
*screening* zone (a wedge along the wind), NOT a dispersion model.

Why site-level and hourly (the earlier version used each detection's own daily wind):
  * Detections at one site arrive on different days and passes; each carried its own day's wind, so
    the cone pointed somewhere different for every detection of the same fire.
  * Neighbouring detections were looked up at slightly different coordinates and disagreed by tens
    of degrees on the same day.
  * The daily *dominant* direction was paired with the daily *maximum* speed and matched no
    particular moment.

Now: one hazard per site (cluster centre), computed from the hourly wind at the time of the site's
latest detection. Every detection of a site therefore shows the same zone. Wind variability is
shown honestly (a sector of the previous 24 h), and calm or wildly shifting wind gives a circular
screening radius instead of a misleading arrow. If hourly wind is unavailable (offline demo), it
falls back to the cached daily wind with a wider cone and says so.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

SEVERITY_HORIZON_MIN = {"Low": 10, "Medium": 20, "High": 30}   # how far plume travels (minutes of transport)
SEVERITY_MAX_KM = {"Low": 5.0, "Medium": 8.0, "High": 12.0}
STAGNANT_RADIUS_KM = {"Low": 2.0, "Medium": 3.0, "High": 4.0}
CALM_MS = 1.5              # below this the wind direction is meaningless
MIN_LENGTH_KM = 1.5
BASE_HALF_ANGLE = 15.0
DAILY_HALF_ANGLE = 35.0    # wider cone when only a daily average wind is known
VARIABLE_SPAN_DEG = 180.0  # previous-24h directions spanning this much = "variable"


# ── small maths helpers ──────────────────────────────────────────────────────

def _uv(speed: float, from_deg: float) -> tuple[float, float]:
    """Flow vector (east, north) of wind blowing FROM `from_deg` (meteorological convention)."""
    r = math.radians(from_deg)
    return -speed * math.sin(r), -speed * math.cos(r)


def _from_deg(u: float, v: float) -> float:
    return math.degrees(math.atan2(-u, -v)) % 360.0


def signed_diff(a: float, b: float) -> float:
    """a - b as an angle in (-180, 180]."""
    d = (a - b + 180.0) % 360.0 - 180.0
    return 180.0 if d == -180.0 else d


def vector_mean(samples: list[tuple[float, float]]) -> tuple[float, float, float]:
    """[(speed, from_deg)] -> (mean direction, mean speed, steadiness 0..1).
    Directions are averaged as vectors, so 350° and 10° average to 0°, not 180°."""
    if not samples:
        return 0.0, 0.0, 0.0
    us, vs = zip(*(_uv(s, d) for s, d in samples))
    mu, mv = sum(us) / len(us), sum(vs) / len(vs)
    scalar = sum(s for s, _ in samples) / len(samples)
    steadiness = math.hypot(mu, mv) / scalar if scalar > 0 else 0.0
    return _from_deg(mu, mv), scalar, min(1.0, steadiness)


def spread_deg(steadiness: float) -> float:
    """Circular standard deviation (degrees) from steadiness R; 0 for perfectly steady wind."""
    if steadiness >= 0.999:
        return 0.0
    if steadiness <= 0.05:
        return 90.0
    return min(90.0, math.degrees(math.sqrt(-2.0 * math.log(steadiness))))


def _percentile(values: list[float], q: float) -> float:
    s = sorted(values)
    if not s:
        return 0.0
    k = (len(s) - 1) * q
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def parse_when(acq_date: str, acq_time) -> datetime:
    """FIRMS acq_date 'YYYY-MM-DD' + acq_time 'HHMM' (UTC) -> aware datetime."""
    t = str(acq_time or "0").strip().zfill(4)[-4:]
    hh, mm = min(int(t[:2]), 23), min(int(t[2:]), 59)
    d = datetime.strptime(str(acq_date)[:10], "%Y-%m-%d")
    return d.replace(hour=hh, minute=mm, tzinfo=timezone.utc)


# ── wind series ──────────────────────────────────────────────────────────────

Series = dict  # {datetime (UTC, on the hour): (speed_ms, from_deg, gust_ms | None)}


def build_series(hourly_fetch: Callable, lat: float, lon: float, when: datetime) -> Series:
    """Hourly wind for the 24 h before `when` (needs the calendar day of `when` and the day before)."""
    series: Series = {}
    for day in sorted({(when - timedelta(hours=24)).date(), when.date()}):
        data = hourly_fetch(lat, lon, day.isoformat())
        if not data:
            continue
        for h in range(24):
            sp, dr = data["speed"][h], data["dir"][h]
            if sp is None or dr is None:
                continue
            gust = data.get("gust", [None] * 24)[h]
            series[datetime(day.year, day.month, day.day, h, tzinfo=timezone.utc)] = (float(sp), float(dr), gust)
    return series


def wind_at(series: Series, when: datetime) -> Optional[tuple[float, float, Optional[float]]]:
    """Wind at `when`, linearly interpolated (as vectors) between the surrounding hours."""
    t0 = when.replace(minute=0, second=0, microsecond=0)
    t1 = t0 + timedelta(hours=1)
    a, b = series.get(t0), series.get(t1)
    if a is None and b is None:
        return None
    if a is None or b is None:
        s, d, g = a or b
        return s, d, g
    f = (when - t0).total_seconds() / 3600.0
    ua, va = _uv(a[0], a[1])
    ub, vb = _uv(b[0], b[1])
    u, v = ua + (ub - ua) * f, va + (vb - va) * f
    ga, gb = a[2], b[2]
    gust = ga + (gb - ga) * f if ga is not None and gb is not None else (ga if ga is not None else gb)
    return math.hypot(u, v), _from_deg(u, v), gust


# ── the hazard ───────────────────────────────────────────────────────────────

def site_hazard(
    lat: float,
    lon: float,
    when: datetime,
    severity: str = "Low",
    hourly_fetch: Optional[Callable] = None,
    daily_fetch: Optional[Callable] = None,
) -> dict:
    """Downwind screening zone for a site at time `when` (UTC).

    mode 'plume'    : wedge along the downwind bearing (half_angle_deg, length_km)
    mode 'stagnant' : calm wind — circle of length_km around the site
    mode 'variable' : wind swung through >=180° in the previous 24 h — circle, no single direction
    quality 'hourly' | 'daily' (fallback, wider cone) ; available=False when no wind is known.
    """
    if hourly_fetch is None:
        from enrichment.wind import get_wind_hourly as hourly_fetch  # noqa: PLW0127
    if daily_fetch is None:
        from enrichment.wind import get_wind as daily_fetch  # noqa: PLW0127

    severity = severity if severity in SEVERITY_HORIZON_MIN else "Low"
    horizon = SEVERITY_HORIZON_MIN[severity]
    out = {
        "available": False, "origin": {"lat": round(lat, 5), "lon": round(lon, 5)},
        "as_of": when.strftime("%Y-%m-%dT%H:%MZ"), "severity": severity, "horizon_min": horizon,
        "quality": "none",
    }

    series = build_series(hourly_fetch, lat, lon, when)
    now = wind_at(series, when)

    if now is not None:                                            # ── hourly wind ──
        speed, wfrom, gust = now
        recent = [(s, d) for t, (s, d, _) in series.items() if when - timedelta(hours=3) <= t <= when]
        recent.append((speed, wfrom))
        sp3 = spread_deg(vector_mean(recent)[2])
        half = min(45.0, BASE_HALF_ANGLE + sp3)
        downwind = (wfrom + 180.0) % 360.0

        prior = [(s, d) for t, (s, d, _) in series.items() if when - timedelta(hours=24) < t <= when and s >= CALM_MS]
        devs = [signed_diff((d + 180.0) % 360.0, downwind) for _, d in prior]
        lo = min(_percentile(devs, 0.10), -half) if devs else -half
        hi = max(_percentile(devs, 0.90), half) if devs else half
        span = hi - lo
        out.update(quality="hourly", speed_ms=round(speed, 2), gust_ms=round(gust, 1) if gust is not None else None,
                   wind_from_deg=round(wfrom, 1), downwind_deg=round(downwind, 1),
                   half_angle_deg=round(half, 1),
                   sector={"lo_deg": round((downwind + lo) % 360, 1), "hi_deg": round((downwind + hi) % 360, 1),
                           "span_deg": round(span, 1)},
                   shift_24h_deg=round(max(abs(lo), abs(hi)), 1))
        if speed < CALM_MS:
            mode = "stagnant"
        elif span >= VARIABLE_SPAN_DEG:
            mode = "variable"
        else:
            mode = "plume"
        note = "hourly wind"
    else:                                                          # ── daily fallback ──
        w = daily_fetch(lat, lon, when.date().isoformat())
        if not w or w.get("direction_deg") is None or w.get("speed_ms") is None:
            out["note"] = "no wind data available for this site/time"
            return out
        speed, wfrom = float(w["speed_ms"]), float(w["direction_deg"])
        half = DAILY_HALF_ANGLE
        downwind = (wfrom + 180.0) % 360.0
        out.update(quality="daily", speed_ms=round(speed, 2), gust_ms=None, wind_from_deg=round(wfrom, 1),
                   downwind_deg=round(downwind, 1), half_angle_deg=half, sector=None, shift_24h_deg=None)
        mode = "stagnant" if speed < CALM_MS else "plume"
        note = "daily-average wind (hourly wind unavailable) - wider cone"

    if mode == "plume":
        length = min(SEVERITY_MAX_KM[severity], max(MIN_LENGTH_KM, speed * horizon * 60.0 / 1000.0))
    else:
        length = STAGNANT_RADIUS_KM[severity]
    out.update(available=True, mode=mode, length_km=round(length, 2), note=note)
    out["summary"] = _summary(out)
    return out


def _summary(h: dict) -> str:
    when = h["as_of"][11:16] + "Z on " + h["as_of"][:10]
    if h["mode"] == "stagnant":
        return f"Calm wind ({h['speed_ms']} m/s) at {when}: no clear drift, screening radius {h['length_km']} km ({h['note']})."
    head = f"Wind from {h['wind_from_deg']:.0f}° at {h['speed_ms']} m/s at {when} → drift toward {h['downwind_deg']:.0f}°"
    if h["mode"] == "variable":
        return (f"Wind direction swung widely in the previous 24 h; no single drift direction. "
                f"Screening radius {h['length_km']} km. Latest: {head} ({h['note']}).")
    tail = f", {h['length_km']} km over {h['horizon_min']} min ({h['note']})."
    if h.get("shift_24h_deg") is not None and h["shift_24h_deg"] > h["half_angle_deg"] + 5:
        tail += f" Direction shifted up to {h['shift_24h_deg']:.0f}° in the previous 24 h (dashed outline)."
    return head + tail
