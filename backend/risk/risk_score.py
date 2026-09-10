"""
Risk Score Calculator  (v2)
---------------------------
0–100 risk score per detection, tuned for an *industrial* fire-monitoring
mandate: a genuine on-site industrial event should clear High; a distant
crop-residue burn should stay Low.

    base = 100 * ( W_FRP        * frp_norm       # FIRMS FRP (MW)
                 + W_PROXIMITY  * prox_norm      # distance to nearest facility
                 + W_PERSISTENCE* persist        # cluster spans >= 3 unique days
                 + W_WIND       * wind_norm )    # Open-Meteo daily-max 10 m wind

    risk = clip( base * class_weight * trend_factor , 0, 100 )

  frp_norm   = clip(frp / FRP_CAP_MW, 0, 1)               # linear, cap 150 MW
  prox_norm  = 1 / (1 + (dist_km / PROX_HALF_KM)^2)        # 1.0 @0km, 0.5 @2km
  class_weight : industrial 1.00 … agricultural 0.45       (relevance to mandate)
  trend_factor : rising 1.15 · falling 0.90 · else 1.00    (Phase-6 FRP trend)

Severity:  Low < 40  ·  Medium 40–69  ·  High >= 70
"""
import logging

import numpy as np
import pandas as pd

from config import settings
from enrichment.wind import get_wind

logger = logging.getLogger(__name__)

# ── Tuning knobs ─────────────────────────────────────────────────────────────
W_FRP = 0.45
W_PROXIMITY = 0.30
W_PERSISTENCE = 0.15
W_WIND = 0.10

FRP_CAP_MW = 150.0          # FRP at/above this → full FRP score
PROX_HALF_KM = 3.0          # proximity score = 1 / (1 + (dist/half)^2); 0.5 at 3 km
DIST_FALLBACK_KM = 50.0     # used when no facility distance is available

CLASS_WEIGHT = {
    "Industrial Fire": 1.00,
    "Wildfire": 0.85,
    "Gas Flare": 0.80,
    "Mining Thermal Activity": 0.70,
    "Unclassified Thermal Anomaly": 0.65,
    "Agricultural Burn": 0.45,
}
_CLASS_DEFAULT = 0.65

TREND_FACTOR = {
    "rising": 1.15,
    "falling": 0.90,
    "stable": 1.00,
    "insufficient_data": 1.00,
}

SEVERITY_MEDIUM = 40
SEVERITY_HIGH = 70


def compute_risk_scores(hotspots_df: pd.DataFrame) -> pd.DataFrame:
    """Add `risk_score` (0–100), `severity`, `wind_speed_ms`, `wind_score`."""
    if hotspots_df is None or hotspots_df.empty:
        return hotspots_df

    df = hotspots_df.copy()
    n = len(df)

    # ── FRP ────────────────────────────────────────────────────────────────
    frp = pd.to_numeric(df.get("frp"), errors="coerce").fillna(0.0).to_numpy()
    frp_norm = np.clip(frp / FRP_CAP_MW, 0.0, 1.0)

    # ── Proximity to industrial facility ─────────────────────────────────
    dist = (
        pd.to_numeric(df.get("nearest_facility_dist_km"), errors="coerce")
        .fillna(DIST_FALLBACK_KM)
        .to_numpy()
    )
    prox_norm = 1.0 / (1.0 + (dist / PROX_HALF_KM) ** 2)

    # ── Persistence (Phase-6 cluster flag) ──────────────────────────────
    persist = (
        pd.to_numeric(df.get("is_persistent"), errors="coerce")
        .fillna(0)
        .clip(0, 1)
        .to_numpy()
    )

    # ── Wind (Open-Meteo, cache-first, de-duped to ~1 km grid + date) ────
    lat_col = pd.to_numeric(df.get("latitude"), errors="coerce").to_numpy()
    lon_col = pd.to_numeric(df.get("longitude"), errors="coerce").to_numpy()
    date_col = df.get("acq_date")
    date_arr = date_col.to_numpy() if date_col is not None else np.array([None] * n)

    wind_norm = np.full(n, 0.5)
    wind_ms = np.full(n, np.nan)
    wind_direction = np.full(n, np.nan)
    if settings.enable_live_wind:
        seen: dict = {}
        for i in range(n):
            la, lo, dy = lat_col[i], lon_col[i], date_arr[i]
            if la != la or lo != lo:  # NaN coords
                continue
            key = (round(float(la), 2), round(float(lo), 2), str(dy)[:10])
            w = seen.get(key)
            if w is None:
                w = get_wind(la, lo, dy)
                seen[key] = w
            wind_norm[i] = w["score"]
            if w["speed_ms"] is not None:
                wind_ms[i] = w["speed_ms"]
            if w.get("direction_deg") is not None:
                wind_direction[i] = w["direction_deg"]

    df["wind_speed_ms"] = wind_ms
    df["wind_direction_deg"] = wind_direction
    df["wind_score"] = (wind_norm * 100).round(1)

    # ── Weighted base ──────────────────────────────────────────────────
    base = 100.0 * (
        W_FRP * frp_norm
        + W_PROXIMITY * prox_norm
        + W_PERSISTENCE * persist
        + W_WIND * wind_norm
    )

    # ── Class relevance ───────────────────────────────────────────────
    if "classification" in df.columns:
        class_mult = df["classification"].map(CLASS_WEIGHT).fillna(_CLASS_DEFAULT).to_numpy()
    else:
        class_mult = np.full(n, _CLASS_DEFAULT)

    # ── FRP-trend escalation ─────────────────────────────────────────
    if "frp_trend" in df.columns:
        trend_mult = df["frp_trend"].map(TREND_FACTOR).fillna(1.0).to_numpy()
    else:
        trend_mult = np.ones(n)

    risk = np.clip(base * class_mult * trend_mult, 0.0, 100.0).round(1)
    df["risk_score"] = risk
    df["severity"] = np.where(
        risk >= SEVERITY_HIGH, "High",
        np.where(risk >= SEVERITY_MEDIUM, "Medium", "Low"),
    )

    hi = int((df["severity"] == "High").sum())
    md = int((df["severity"] == "Medium").sum())
    lo = int((df["severity"] == "Low").sum())
    print(f"[Risk] Severity — High: {hi}, Medium: {md}, Low: {lo}")
    return df
