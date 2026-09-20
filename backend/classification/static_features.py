"""
Features for the persistent-heat-source model
---------------------------------------------
One place builds the features, used identically by training (scripts/train_static_model.py) and by
inference (classification/static_model.py), so the two can never drift apart.

Target: is this detection a persistent, static heat source (industrial flare / furnace / coal fire ...) rather
than a transient vegetation fire? Real labels come from NASA FIRMS's own static-land-source flag (MODIS `type`
== 2, derived from a multi-year static-source mask), which is independent of our facility table and of every
feature below.

Feature groups
  CONTEXT   transfer across sensors (MODIS / VIIRS): land-cover footprint mix, facility context, season
  SENSOR    MODIS-specific measurements: FRP, T21, T31, T21-T31, confidence, pixel size, day/night
  HISTORY   what earlier detections say about the place: how many detections (and FIRMS-static detections)
            fall within ~1 km in OTHER months (in training) / in the 2024 layer (at inference)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ingestion.facility_schema import classifier_group, on_site_radius_km

EARTH_R = 6371.0088
LC_CLASSES = ["Forest", "Shrubland", "Cropland", "Built-up", "Barren/Desert"]
FAC_GROUPS = ["Oil & Gas", "Power Plant", "Steel Plant", "Mining", "Chemical/Cement", "Cement Plant",
              "Industrial Works", "Industrial Zone", "Aluminium Smelter"]
HISTORY_RADIUS_KM = 1.2

CONTEXT = (
    ["lc_forest", "lc_shrub", "lc_crop", "lc_built", "lc_barren", "lc_other", "month_sin", "month_cos",
     "fac_dist_km", "fac_on_site", "fac_radius_km", "fac_capacity_log", "fac_count_5km", "flare_dist_km"]
    + [f"fac_grp_{i}" for i in range(len(FAC_GROUPS) + 1)]
)
SENSOR = ["frp", "t21", "t31", "t21_minus_t31", "confidence", "pixel_km2", "frp_density", "is_night"]
HISTORY = ["hist_nearby", "hist_static_nearby"]


def _mix_cols(mixes: list[dict | None]) -> pd.DataFrame:
    rows = []
    for m in mixes:
        m = m or {}
        forest = m.get("Forest", 0.0) + m.get("Mixed Forest", 0.0)
        known = forest + sum(m.get(c, 0.0) for c in ("Shrubland", "Cropland", "Built-up", "Barren/Desert"))
        rows.append({
            "lc_forest": forest if m else np.nan,
            "lc_shrub": m.get("Shrubland", 0.0) if m else np.nan,
            "lc_crop": m.get("Cropland", 0.0) if m else np.nan,
            "lc_built": m.get("Built-up", 0.0) if m else np.nan,
            "lc_barren": m.get("Barren/Desert", 0.0) if m else np.nan,
            "lc_other": max(0.0, 1.0 - known) if m else np.nan,
        })
    return pd.DataFrame(rows)


def facility_context(lat: np.ndarray, lon: np.ndarray, fac: pd.DataFrame) -> pd.DataFrame:
    """Nearest-facility features for each detection. `fac` needs latitude, longitude, facility_type, capacity_mw,
    site_radius_km, is_flaring_site (biomass plants already removed)."""
    from sklearn.neighbors import BallTree

    pts = np.radians(np.c_[lat, lon])
    fr = np.radians(fac[["latitude", "longitude"]].to_numpy(float))
    tree = BallTree(fr, metric="haversine")
    dist, idx = tree.query(pts, k=1)
    dist_km = dist[:, 0] * EARTH_R
    near = fac.iloc[idx[:, 0]].reset_index(drop=True)
    radius = np.array([on_site_radius_km(c, 1.5, site_radius_km=s) for c, s in zip(near.capacity_mw, near.site_radius_km)])
    groups = near.facility_type.map(classifier_group)
    out = pd.DataFrame({
        "fac_dist_km": np.minimum(dist_km, 100.0),
        "fac_on_site": (dist_km < radius).astype(float),
        "fac_radius_km": radius,
        "fac_capacity_log": np.log1p(pd.to_numeric(near.capacity_mw, errors="coerce").fillna(0.0)),
        "fac_count_5km": [len(x) for x in tree.query_radius(pts, r=5.0 / EARTH_R)],
    })
    gi = groups.map({g: i for i, g in enumerate(FAC_GROUPS)}).fillna(len(FAC_GROUPS)).astype(int).to_numpy()
    for i in range(len(FAC_GROUPS) + 1):
        out[f"fac_grp_{i}"] = (gi == i).astype(float)
    flare = fac[(fac.is_flaring_site.astype(bool)) | (fac.facility_type == "Gas Flare Site")]
    if len(flare):
        ft = BallTree(np.radians(flare[["latitude", "longitude"]].to_numpy(float)), metric="haversine")
        out["flare_dist_km"] = np.minimum(ft.query(pts, k=1)[0][:, 0] * EARTH_R, 200.0)
    else:
        out["flare_dist_km"] = 200.0
    return out


def build_context(det: pd.DataFrame, mixes: list[dict | None], fac: pd.DataFrame) -> pd.DataFrame:
    """CONTEXT features. det needs latitude, longitude, month (1-12)."""
    out = _mix_cols(mixes)
    m = det["month"].to_numpy(float)
    out["month_sin"] = np.sin(2 * np.pi * m / 12.0)
    out["month_cos"] = np.cos(2 * np.pi * m / 12.0)
    fc = facility_context(det["latitude"].to_numpy(float), det["longitude"].to_numpy(float), fac)
    return pd.concat([out.reset_index(drop=True), fc.reset_index(drop=True)], axis=1)[CONTEXT]


def build_sensor(det: pd.DataFrame) -> pd.DataFrame:
    """SENSOR features from MODIS columns (brightness=T21, bright_t31, scan, track, confidence, daynight)."""
    area = pd.to_numeric(det.get("scan"), errors="coerce") * pd.to_numeric(det.get("track"), errors="coerce")
    frp = pd.to_numeric(det["frp"], errors="coerce")
    t21 = pd.to_numeric(det["brightness"], errors="coerce")
    t31 = pd.to_numeric(det.get("bright_t31"), errors="coerce")
    return pd.DataFrame({
        "frp": frp, "t21": t21, "t31": t31, "t21_minus_t31": t21 - t31,
        "confidence": pd.to_numeric(det.get("confidence"), errors="coerce"),
        "pixel_km2": area, "frp_density": frp / area,
        "is_night": (det.get("daynight").astype(str) == "N").astype(float) if "daynight" in det else np.nan,
    }).reset_index(drop=True)[SENSOR]


def history_features(lat: np.ndarray, lon: np.ndarray, layer_lat: np.ndarray, layer_lon: np.ndarray,
                     layer_static: np.ndarray, layer_month: np.ndarray | None = None,
                     month: np.ndarray | None = None) -> pd.DataFrame:
    """Counts of earlier detections (and FIRMS-static ones) within HISTORY_RADIUS_KM.

    Training passes month/layer_month so a row never sees detections of its own month (the layer is the same
    year): that mimics inference, where the layer is a PAST year. Inference omits them."""
    from sklearn.neighbors import BallTree

    tree = BallTree(np.radians(np.c_[layer_lat, layer_lon]), metric="haversine")
    nb = tree.query_radius(np.radians(np.c_[lat, lon]), r=HISTORY_RADIUS_KM / EARTH_R)
    n_all = np.zeros(len(lat)); n_static = np.zeros(len(lat))
    for i, ix in enumerate(nb):
        if month is not None and layer_month is not None:
            ix = ix[layer_month[ix] != month[i]]
        n_all[i] = len(ix)
        n_static[i] = layer_static[ix].sum() if len(ix) else 0
    return pd.DataFrame({"hist_nearby": n_all, "hist_static_nearby": n_static})
