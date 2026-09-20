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

import json
import logging
import os
from typing import Optional

import numpy as np
import pandas as pd

from enrichment.landcover import get_land_cover
from classification import static_model
from classification.static_features import FAC_GROUPS
from classification.model_store import load_bundle
from classification.explain import explain_local
from ingestion.facility_schema import NON_MATCHING_TYPES, classifier_group, on_site_radius_km

logger = logging.getLogger(__name__)

# Confidence nudges for unambiguous domain signals (applied on top of the model).
INDUSTRIAL_DIST_KM = 1.5
ON_SITE_KM = 1.5       # within this of a mapped facility = "on" that facility
HIGH_FRP_THRESHOLD = 50.0
VERY_HIGH_FRP = 150.0  # sustained megafire — override toward Industrial Fire
AGRI_FRP_CEILING = 120.0  # crop-residue fires do not reach this (literature)
_EARTH_RADIUS_KM = 6371.0088
_RECURRENCE_DEG = 0.01          # ~1.1 km coordinate match for recurrence
_RECURRENCE_MIN_DAYS = 3


# What a persistent thermal source ON each kind of facility is:
FACILITY_CLASS = {
    "Oil & Gas": "Gas Flare",          # refineries / LNG / wells flare 24/7
    "Chemical/Cement": "Gas Flare",    # petrochemical complexes flare
    "Steel Plant": "Industrial Fire",
    "Cement Plant": "Industrial Fire",   # kilns: process heat, not flaring
    "Aluminium Smelter": "Industrial Fire",
    "Power Plant": "Industrial Fire",
    "Industrial Works": "Industrial Fire",
    "Industrial Zone": "Industrial Fire",
    "Mining": "Mining Thermal Activity",
}
ALWAYS_PERSISTENT_TYPES = ("Gas Flare Site", "Refinery", "LNG Facility")  # burn continuously by design
PERSISTENT_CLASSES = ("Gas Flare", "Industrial Fire", "Mining Thermal Activity")
STATIC_MODEL_MIN_FRP = 5.0     # MW: fainter non-MODIS heat is outside what the MODIS-trained persistence model can judge
FAR_FROM_INDUSTRY_KM = 10.0   # beyond this, land cover is a strong prior on its own
FOREST_WILDFIRE_MIN = 0.6     # share of the 375 m footprint that is forest -> vegetation fire at ANY FRP
VEGETATION = ("Forest", "Mixed Forest", "Shrubland", "Grassland")


def context_override(
    classification: str, frp: float, dist_km: float, near_facility: bool, fac_group: str,
    land_cover: str, forest_frac: float, shrub_frac: float, crop_frac: float,
    p_static: Optional[float] = None, fac_type: str = "",
    on_site_min_p: float = 0.25, persistent_min_p: float = 0.80, built_frac: float = 0.0,
) -> tuple[str, Optional[str]]:
    """Contextual rules applied on top of the model's class. Returns (class, reason or None).

    Rules are checked in order and the first that applies ends the chain:
      1. very intense sources the model under-flags (IOC Jaipur depot 2009, ~190 MW)
      2. a source ON a mapped facility is that facility's thermal signature
      3. faint, context-light detections far from industry take their class from the land they sit on
         (forest -> wildfire at any FRP: median forest-fire detection is only ~2 MW, so an FRP gate of 4 MW
         left ~70% of them unlabelled; cropland -> crop burning)
      4. fuel consistency: a "wildfire" needs forest fuel and crop burning needs crops. High-FRP fires on
         100% cropland were coming out as Wildfire because the model keys on FRP; forest fires were
         sometimes called crop burns.
    """
    # 1
    if classification == "Agricultural Burn" and frp >= AGRI_FRP_CEILING:
        return "Industrial Fire", "frp-ceiling"
    if (
        frp >= VERY_HIGH_FRP
        and classification not in ("Industrial Fire", "Wildfire")
        and land_cover in ("Built-up", "Barren/Desert", "Unknown", "Shrubland")
    ):
        return "Industrial Fire", "very-high-frp"
    # 2
    if near_facility and fac_group in FACILITY_CLASS:
        target = FACILITY_CLASS[fac_group]
        persistent = p_static is None or p_static >= on_site_min_p or fac_type in ALWAYS_PERSISTENT_TYPES
        if persistent:
            return (target, "on-facility") if classification != target else (classification, None)
        # the real-data model (FIRMS static-source labels) says this spot has no persistent heat history. That does
        # NOT make it a crop or forest fire: ESA WorldCover often labels a plant's own ground as cropland / trees
        # (seen at UltraTech Pali cement and Jharsuguda steel), so land cover is not trusted inside a boundary and the
        # honest answer is "uncertain". Only a mine lease that is overwhelmingly forest keeps a vegetation label.
        if fac_group == "Mining" and forest_frac >= 0.8 and built_frac < 0.1:
            return "Wildfire", "transient-at-facility"
        if classification in PERSISTENT_CLASSES or classification in ("Agricultural Burn", "Wildfire"):
            return "Unclassified Thermal Anomaly", "transient-at-facility"
        return classification, None
    far = dist_km > FAR_FROM_INDUSTRY_KM
    # 2b unmapped persistent source: not near any mapped facility yet the model is confident it is static
    if (not near_facility and p_static is not None and p_static >= persistent_min_p
            and classification not in PERSISTENT_CLASSES):
        return "Industrial Fire", "persistent-source"
    # 3
    if classification == "Unclassified Thermal Anomaly" and far:
        if crop_frac >= 0.5 or land_cover == "Cropland":
            return "Agricultural Burn", "context-cropland"
        if forest_frac >= FOREST_WILDFIRE_MIN:
            return "Wildfire", "context-forest"
        if land_cover in VEGETATION and frp >= 4.0:
            return "Wildfire", "context-vegetation"
        return classification, None
    # 4
    if far and classification == "Wildfire" and crop_frac >= 0.6 and forest_frac + shrub_frac < 0.2:
        return "Agricultural Burn", "fuel-cropland"
    if far and classification == "Agricultural Burn" and forest_frac >= 0.8 and crop_frac < 0.1:
        return "Wildfire", "fuel-forest"
    return classification, None


def classify_hotspots(
    hotspots_df: pd.DataFrame,
    facilities_df: pd.DataFrame,
    history_df: Optional[pd.DataFrame] = None,
    use_merged: Optional[bool] = None,
) -> pd.DataFrame:
    """Classify a batch of hotspots; returns the frame with prediction columns added.

    Nearest-facility lookups use the merged GEM+OGIM+OSM table
    (industrial_facilities_v2) when it is populated; `facilities_df` (the
    OSM-only list) is the fallback when it is empty or unavailable. Set the environment
    variable USE_MERGED_FACILITIES=0 to force the OSM-only path (e.g. for A/B validation).
    """
    if use_merged is None:
        use_merged = os.getenv("USE_MERGED_FACILITIES", "1").strip().lower() not in ("0", "false", "no", "off")
    if hotspots_df is None or hotspots_df.empty:
        logger.warning("[classify] no hotspots to classify")
        return hotspots_df

    bundle = load_bundle()
    fac_tree, fac_meta = _build_facility_index(_resolve_facilities(facilities_df, use_merged))

    rows = hotspots_df.reset_index(drop=True)
    lcs = [get_land_cover(float(r.latitude), float(r.longitude)) for r in rows.itertuples()]
    sm = static_model.load()
    p_static = [None] * len(rows)
    if sm is not None:
        try:
            fac_all = _resolve_facilities(facilities_df, use_merged)
            fac_all = fac_all[~fac_all["facility_type"].isin(NON_MATCHING_TYPES)] if fac_all is not None and len(fac_all) else fac_all
            if fac_all is not None and len(fac_all):
                p_static = list(sm.predict(rows[["latitude", "longitude", "acq_date"]], [lc.get("mix") for lc in lcs], fac_all))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[classify] static model failed (%s) - persistence gating off", exc)
    results = [
        _classify_single(rows.iloc[i], bundle, fac_tree, fac_meta, history_df, lcs[i], p_static[i], sm)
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


def _resolve_facilities(fallback_df: Optional[pd.DataFrame], use_merged: bool) -> Optional[pd.DataFrame]:
    """Merged facility table if usable, else the OSM-only fallback."""
    if use_merged:
        try:
            from db.database import get_facilities_v2

            rows = get_facilities_v2()
            if rows:
                merged = pd.DataFrame(rows).rename(columns={"facility_id": "id"})
                skip = merged["facility_type"].isin(NON_MATCHING_TYPES)
                merged = merged[~skip].reset_index(drop=True)
                logger.info("[classify] nearest-facility source: merged v2 table (%d facilities, %d biomass excluded)",
                            len(merged), int(skip.sum()))
                return merged
            logger.info("[classify] merged facility table empty — using OSM-only fallback")
        except Exception as e:  # noqa: BLE001
            logger.warning("[classify] merged facility table unavailable (%s) — using OSM-only fallback", e)
    return fallback_df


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
        "capacity_mw": fac.get("capacity_mw"),
        "site_radius_km": fac.get("site_radius_km"),
    }


def _is_recurring(history_df: Optional[pd.DataFrame], lat: float, lon: float) -> bool:
    if history_df is None or history_df.empty or "acq_date" not in history_df.columns:
        return False
    nearby = history_df[
        (history_df["latitude"].sub(lat).abs() < _RECURRENCE_DEG)
        & (history_df["longitude"].sub(lon).abs() < _RECURRENCE_DEG)
    ]
    return int(nearby["acq_date"].nunique()) >= _RECURRENCE_MIN_DAYS


def _classify_single(row, bundle, fac_tree, fac_meta, history_df, lc=None, p_static=None, sm=None) -> dict:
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

    lc = lc or get_land_cover(lat, lon)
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
    fac_type = fac["type"]
    fac_group = classifier_group(fac_type)
    near_facility = dist_km < on_site_radius_km(          # 1.5 km, larger for big plants/mines
        fac.get("capacity_mw"), ON_SITE_KM, site_radius_km=fac.get("site_radius_km"))
    feat = [dist_feat, frp, brightness, int(recurring), lc_code]
    if len(bundle["feature_names"]) > 5:   # real-data model also sees which kind of facility is nearby
        feat += [FAC_GROUPS.index(fac_group) if fac_group in FAC_GROUPS else len(FAC_GROUPS), int(near_facility)]
    x = np.asarray(feat, dtype=float).reshape(1, -1)
    proba = model.predict_proba(x)[0]
    cls_idx = int(np.argmax(proba))
    classification = le_target.inverse_transform([cls_idx])[0]
    model_class = classification  # before any contextual override (kept for evaluation)
    confidence = round(float(proba[cls_idx]) * 100, 1)

    if dist_km < INDUSTRIAL_DIST_KM and frp >= HIGH_FRP_THRESHOLD:
        confidence = min(100.0, confidence + 10)
    if recurring:
        confidence = min(100.0, confidence + 5)

    # ── Contextual overrides ──────────────────────────────────────────────
    # GEM/OGIM types ("Coal Power Plant", "Refinery", ...) are richer than the
    # OSM-era strings the rules below were written for — rule on the group.
    is_mining_site = fac_group in ("Mining",)
    # footprint composition (shares of the ~375 m VIIRS pixel); label-only fallback if no mix is cached
    mix = lc.get("mix") or {}
    if mix:
        forest_frac = mix.get("Forest", 0.0) + mix.get("Mixed Forest", 0.0)
        shrub_frac = mix.get("Shrubland", 0.0)
        crop_frac = mix.get("Cropland", 0.0)
    else:
        forest_frac = 1.0 if land_cover in ("Forest", "Mixed Forest") else 0.0
        shrub_frac = 1.0 if land_cover in ("Shrubland", "Grassland") else 0.0
        crop_frac = 1.0 if land_cover == "Cropland" else 0.0

    # The persistence model learned from MODIS (1 km, sees ~5 MW and up). Heat fainter than that, from another sensor,
    # was invisible to the history it relies on, so "no persistent history" says nothing about it: do not gate on it.
    modis = str(row.get("instrument") or "").upper().startswith("MODIS")
    p_gate = p_static if (p_static is not None and (modis or frp >= STATIC_MODEL_MIN_FRP)) else None
    built_frac = mix.get("Built-up", 0.0) if mix else (1.0 if land_cover == "Built-up" else 0.0)
    classification, override_reason = context_override(
        classification, frp, dist_km, near_facility, fac_group, land_cover, forest_frac, shrub_frac, crop_frac,
        p_static=p_gate, fac_type=fac_type, built_frac=built_frac,
        **({"on_site_min_p": sm.on_site_min_p, "persistent_min_p": sm.persistent_min_p} if sm else {}),
    )
    if override_reason == "on-facility":
        confidence = max(confidence, 60.0)

    expl_override = override_reason is not None

    try:
        expl = explain_local(feat, bundle)
        explanation, expl_source = expl["text"], "model"
    except Exception as e:  # noqa: BLE001
        logger.debug("[classify] explain failed: %s", e)
        explanation, expl_source = "", "none"

    _OVR_TEXT = {
        "frp-ceiling": "FRP far exceeds the physical ceiling for crop-residue fires",
        "very-high-frp": "sustained very-high FRP on non-vegetated ground",
        "on-facility": (
            f"thermal source at {fac['name']} ({fac_type}), {dist_km:.1f} km — "
            f"{'flare / process heat' if fac_group in ('Oil & Gas', 'Chemical/Cement') else 'furnace / process heat'}"
            f"{'' if (recurring or frp >= 20) else '; faint, likely routine'}"
        ),
        "context-cropland": f"{dist_km:.0f} km from industry on cropland (ESA WorldCover) — crop-residue burning",
        "context-vegetation": f"{dist_km:.0f} km from industry on {land_cover.lower()} — vegetation fire",
        "context-forest": f"{dist_km:.0f} km from industry, {forest_frac:.0%} forest within the 375 m footprint — vegetation fire",
        "transient-at-facility": f"inside {fac['name']}'s boundary but with no persistent heat history (static-source model {p_static if p_static is not None else 0:.0%}) — cause uncertain (brief process upset, waste burning or a fire in the plant grounds)",
        "persistent-source": f"{dist_km:.0f} km from any mapped facility, yet the location repeatedly burns like a static heat source ({p_static if p_static is not None else 0:.0%}) — probable unmapped industrial source",
        "fuel-cropland": f"{crop_frac:.0%} cropland footprint and no forest fuel — crop-residue burning, not a wildfire",
        "fuel-forest": f"{forest_frac:.0%} forest footprint — vegetation fire, not crop burning",
    }
    if expl_override:
        explanation = f"{classification}: {_OVR_TEXT.get(override_reason, 'contextual override')}."
        expl_source = "override"

    # For anything still Unclassified, surface the model's leading real guess
    # so it isn't a dead end.
    if classification == "Unclassified Thermal Anomaly":
        order = np.argsort(proba)[::-1]
        for idx in order:
            alt = le_target.inverse_transform([int(idx)])[0]
            if alt != "Unclassified Thermal Anomaly":
                explanation = (
                    f"Uncharacterised thermal anomaly — FRP {frp:.1f} MW, "
                    f"{dist_km:.0f} km from {fac['name']}. Leading guess: "
                    f"{alt} ({proba[idx] * 100:.0f}%)."
                )
                expl_source = "model"
                break

    tentative = bool(
        classification == "Unclassified Thermal Anomaly"
        or override_reason == "persistent-source"
        or confidence < 50.0
        or (frp < 3.0 and not recurring)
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
        "land_cover_mix": json.dumps(lc.get("mix")) if lc.get("mix") else None,
        "override_reason": override_reason,
        "p_static": round(float(p_static), 3) if p_static is not None else None,
        "model_class": model_class,
        "is_persistent": 1 if recurring else 0,
        "explanation": explanation,
        "explanation_source": expl_source,
        "model_version": bundle["version"],
    }
