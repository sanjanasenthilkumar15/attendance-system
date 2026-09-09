"""
Thermal-anomaly classifier
--------------------------
Assigns each FIRMS detection one of:
  Industrial Fire · Gas Flare · Agricultural Burn · Wildfire ·
  Mining Thermal Activity · Unclassified Thermal Anomaly

Features (see classification/training_data.py for the literature behind the ranges):
  1. dist_km       — distance to nearest industrial facility (BallTree / haversine)
  2. frp           — Fire Radiative Power (MW), from FIRMS
  3. brightness    — VIIRS I-4 brightness temperature (K), from FIRMS
  4. is_recurring  — thermal detections here on >= 3 unique days
  5. lc_code       — ESA WorldCover land-cover class (enrichment/landcover.py)

The model is a RandomForest trained once and persisted (classification/model_store.py);
every prediction carries a local, per-detection explanation (classification/explain.py).
"""
from __future__ import annotations

import logging
from typing import Optional

import numpy as np
import pandas as pd

from enrichment.landcover import get_land_cover
from classification.model_store import load_bundle
from classification.explain import explain_local

logger = logging.getLogger(__name__)

# Confidence nudges for unambiguous domain signals (applied on top of the model).
INDUSTRIAL_DIST_KM = 1.5
HIGH_FRP_THRESHOLD = 50.0
VERY_HIGH_FRP = 150.0  # sustained megafire — override toward Industrial Fire
AGRI_FRP_CEILING = 120.0  # crop-residue fires do not reach this (literature)
_EARTH_RADIUS_KM = 6371.0088
_RECURRENCE_DEG = 0.01          # ~1.1 km coordinate match for recurrence
_RECURRENCE_MIN_DAYS = 3


def classify_hotspots(
    hotspots_df: pd.DataFrame,
    facilities_df: pd.DataFrame,
    history_df: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """Classify a batch of hotspots; returns the frame with prediction columns added."""
    if hotspots_df is None or hotspots_df.empty:
        logger.warning("[classify] no hotspots to classify")
        return hotspots_df

    bundle = load_bundle()
    fac_tree, fac_meta = _build_facility_index(facilities_df)

    rows = hotspots_df.reset_index(drop=True)
    results = [
        _classify_single(rows.iloc[i], bundle, fac_tree, fac_meta, history_df)
        for i in range(len(rows))
    ]

    result_df = pd.DataFrame(results)
    out = rows.copy()
    for col in result_df.columns:
        out[col] = result_df[col].values
    logger.info(
        "[classify] %d hotspots — %s",
        len(out),
        out["classification"].value_counts().to_dict(),
    )
    return out


def _build_facility_index(facilities_df: Optional[pd.DataFrame]):
    """Return (BallTree | None, list[dict]) for nearest-facility lookups."""
    if facilities_df is None or facilities_df.empty:
        return None, []
    df = facilities_df.dropna(subset=["latitude", "longitude"]).reset_index(drop=True)
    if df.empty:
        return None, []
    try:
        from sklearn.neighbors import BallTree
    except Exception as e:  # noqa: BLE001
        logger.warning("[classify] BallTree unavailable (%s) — distances disabled", e)
        return None, []
    coords = np.radians(df[["latitude", "longitude"]].to_numpy(dtype=float))
    tree = BallTree(coords, metric="haversine")
    meta = df.to_dict("records")
    return tree, meta


def _nearest_facility(tree, meta, lat: float, lon: float) -> dict:
    if tree is None or not meta:
        return {"id": None, "name": "N/A", "type": "Unknown", "dist_km": 9999.0}
    dist, idx = tree.query(np.radians([[lat, lon]]), k=1)
    fac = meta[int(idx[0][0])]
    return {
        "id": int(fac["id"]) if fac.get("id") is not None else None,
        "name": str(fac.get("name") or "Unknown"),
        "type": str(fac.get("facility_type") or "Unknown"),
        "dist_km": float(dist[0][0]) * _EARTH_RADIUS_KM,
    }


def _is_recurring(history_df: Optional[pd.DataFrame], lat: float, lon: float) -> bool:
    if history_df is None or history_df.empty or "acq_date" not in history_df.columns:
        return False
    nearby = history_df[
        (history_df["latitude"].sub(lat).abs() < _RECURRENCE_DEG)
        & (history_df["longitude"].sub(lon).abs() < _RECURRENCE_DEG)
    ]
    return int(nearby["acq_date"].nunique()) >= _RECURRENCE_MIN_DAYS


def _classify_single(row, bundle, fac_tree, fac_meta, history_df) -> dict:
    model = bundle["model"]
    le_target = bundle["le_target"]
    le_lc = bundle["le_lc"]

    frp = float(row.get("frp") or 0.0)
    brightness = float(row.get("brightness") or 300.0)
    lat = float(row.get("latitude"))
    lon = float(row.get("longitude"))

    fac = _nearest_facility(fac_tree, fac_meta, lat, lon)
    dist_km = fac["dist_km"]
    recurring = _is_recurring(history_df, lat, lon)

    lc = get_land_cover(lat, lon)
    land_cover = lc["land_cover"]
    # A detection within ~2 km of a mapped industrial facility is on built-up
    # ground, whatever the coarse fallback heuristic guessed (it returns
    # "Forest"/"Cropland" for whole regions). Don't let a bad land-cover value
    # drive the model there.
    lc_for_model = land_cover
    if dist_km < 2.0 and lc["source"] == "heuristic" and land_cover in (
        "Forest", "Mixed Forest", "Cropland", "Shrubland"
    ):
        lc_for_model = "Built-up"
    try:
        lc_code = int(le_lc.transform([lc_for_model])[0])
    except ValueError:
        lc_code = int(le_lc.transform(["Unknown"])[0])

    # Clamp the distance *feature* to the training range; the true distance is
    # still reported. Keeps far-from-facility detections in-distribution.
    dist_feat = min(dist_km, 60.0)
    feat = [dist_feat, frp, brightness, int(recurring), lc_code]
    x = np.asarray(feat, dtype=float).reshape(1, -1)
    proba = model.predict_proba(x)[0]
    cls_idx = int(np.argmax(proba))
    classification = le_target.inverse_transform([cls_idx])[0]
    confidence = round(float(proba[cls_idx]) * 100, 1)

    if dist_km < INDUSTRIAL_DIST_KM and frp >= HIGH_FRP_THRESHOLD:
        confidence = min(100.0, confidence + 10)
    if recurring:
        confidence = min(100.0, confidence + 5)

    # ── Contextual overrides ──────────────────────────────────────────────
    fac_type = fac["type"]
    near_facility = dist_km < INDUSTRIAL_DIST_KM          # ~1.5 km
    close_facility = dist_km < 3.0
    is_mining_site = fac_type in ("Mining",)
    override_reason = None

    # 1. Very intense sources the model under-flags because the site isn't in
    #    our DB (IOC Jaipur depot 2009, ~190 MW).
    if classification == "Agricultural Burn" and frp >= AGRI_FRP_CEILING:
        classification, override_reason = "Industrial Fire", "frp-ceiling"
    elif (
        frp >= VERY_HIGH_FRP
        and classification not in ("Industrial Fire", "Wildfire")
        and land_cover in ("Built-up", "Barren/Desert", "Unknown", "Shrubland")
    ):
        classification, override_reason = "Industrial Fire", "very-high-frp"

    # 2. "Mining Thermal Activity" is only credible near an actual mine /
    #    quarry / coalfield. Next to a steel plant, refinery or power station
    #    it's the plant's own thermal signature, not mining.
    elif classification == "Mining Thermal Activity" and close_facility and not is_mining_site:
        if recurring or frp >= 12.0:
            classification, override_reason = "Industrial Fire", "mining-near-plant"
        else:
            classification, override_reason = "Unclassified Thermal Anomaly", "weak-near-plant"

    # 3. Crops / forest do not burn on top of a hazardous facility. A
    #    detection within ~1.5 km of a mapped refinery / steel plant / power
    #    station / smelter is not an agricultural or wildland fire.
    elif classification in ("Agricultural Burn", "Wildfire") and near_facility and not is_mining_site:
        if recurring or frp >= 10.0:
            classification, override_reason = "Industrial Fire", "burn-on-site"
        else:
            classification, override_reason = "Unclassified Thermal Anomaly", "weak-on-site"

    expl_override = override_reason is not None
    if expl_override:
        confidence = max(confidence, 55.0)

    try:
        expl = explain_local(feat, bundle)
        explanation, expl_source = expl["text"], "model"
    except Exception as e:  # noqa: BLE001
        logger.debug("[classify] explain failed: %s", e)
        explanation, expl_source = "", "none"

    _OVR_TEXT = {
        "frp-ceiling": "reclassified — FRP far exceeds the physical ceiling for crop-residue fires",
        "very-high-frp": "reclassified — sustained very-high FRP on non-vegetated ground",
        "mining-near-plant": f"reclassified — {dist_km:.1f} km from {fac['name']} ({fac_type}), not a mine",
        "weak-near-plant": f"faint thermal {dist_km:.1f} km from {fac['name']}; too weak to classify",
        "burn-on-site": f"reclassified — on {fac['name']} ({fac_type}); not an agricultural/wildland fire",
        "weak-on-site": f"faint thermal on {fac['name']}; too weak to classify",
    }
    if expl_override:
        explanation = (
            f"{classification}: {_OVR_TEXT.get(override_reason, 'contextual override')}. "
            f"(Model first suggested a different class from FRP {frp:.1f} MW / "
            f"land cover {land_cover}.)"
        )
        expl_source = "override"

    tentative = bool(
        confidence < 50.0
        or (frp < 5.0 and not recurring)
        or override_reason in ("weak-near-plant", "weak-on-site")
    )

    return {
        "classification": classification,
        "confidence_score": confidence,
        "tentative": 1 if tentative else 0,
        "nearest_facility_id": fac["id"],
        "nearest_facility_name": fac["name"],
        "nearest_facility_type": fac_type,
        "nearest_facility_dist_km": round(dist_km, 3),
        "land_cover": land_cover,
        "land_cover_source": lc["source"],
        "is_persistent": 1 if recurring else 0,
        "explanation": explanation,
        "explanation_source": expl_source,
        "model_version": bundle["version"],
    }
