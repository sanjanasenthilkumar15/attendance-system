"""
Unified facility schema
-----------------------
Shared column contract for every facility source (GEM, OGIM, OSM) plus small
helpers used by the individual clients and by the merge step.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
RAW_DIR = DATA_DIR / "raw"
STATES_GEOJSON = DATA_DIR / "india_states.geojson"

# India AOI used to scope every source (same box the FIRMS pipeline uses).
INDIA_BBOX = {"west": 67.0, "south": 6.5, "east": 97.5, "north": 37.5}

UNIFIED_COLUMNS = [
    "name", "facility_type", "capacity_mw", "fuel_type", "status",
    "state", "district", "latitude", "longitude",
    "source", "source_id", "is_flaring_site", "site_radius_km",
]

# Source priority for picking the canonical record (lower wins).
SOURCE_PRIORITY = {
    "GEM_power": 0, "GEM_oilgas": 0, "GEM_steel": 0, "GEM_cement": 0, "GEM_mines": 0,
    "OGIM": 1, "OSM": 2,
}

# classify.py's on-facility rule was written against the OSM-era type strings.
# Map every unified facility_type onto one of them so the richer GEM/OGIM types
# still trigger it (otherwise a "Coal Power Plant" would silently lose the rule).
_LEGACY_GROUPS = [
    ("flare", "Oil & Gas"),
    ("refiner", "Oil & Gas"),
    ("lng", "Oil & Gas"),
    ("gas plant", "Oil & Gas"),
    ("compressor", "Oil & Gas"),
    ("petroleum", "Oil & Gas"),
    ("mine", "Mining"),
    ("power", "Power Plant"),
]


def classifier_group(facility_type: str | None) -> str:
    """Legacy classifier type ('Oil & Gas', 'Power Plant', ...) for a unified type."""
    t = (facility_type or "").lower()
    for needle, group in _LEGACY_GROUPS:
        if needle in t:
            return group
    return facility_type or "Unknown"


# Kept in the table (for the record / dashboards) but NOT used for nearest-facility matching:
# biomass plants burn crop residue in farmland, so a burn beside one is more likely an
# agricultural fire than an industrial one and would wrongly trigger the on-facility rule.
NON_MATCHING_TYPES = {"Biomass Power Plant"}


def on_site_radius_km(capacity_mw, base: float = 1.5, max_km: float = 4.0, site_radius_km=None) -> float:
    """How far from a facility's point a detection still counts as "on" the site.

    A single lat/lon stands in for a whole complex, and big plants span several km, so the
    radius grows with known capacity: 100 MW -> 1.5 km, 500 MW -> 2.1, 1 GW -> 2.6, capped at 4 km.
    Unknown capacity keeps the original fixed 1.5 km. A per-facility `site_radius_km` (derived at
    load time from mine area / steel capacity) takes precedence, capped at 5 km."""
    try:
        sr = float(site_radius_km)
        if sr > 0:
            return min(5.0, max(base, sr))
    except (TypeError, ValueError):
        pass
    try:
        cap = float(capacity_mw)
    except (TypeError, ValueError):
        return base
    if not cap > 0:
        return base
    return min(max_km, max(base, 1.0 + 0.5 * (cap / 100.0) ** 0.5))


def empty_frame() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype="object") for c in UNIFIED_COLUMNS})


def finalize(df: pd.DataFrame) -> pd.DataFrame:
    """Coerce a source frame to exactly UNIFIED_COLUMNS and drop unusable rows."""
    if df is None or df.empty:
        return empty_frame()
    out = df.copy()
    for c in UNIFIED_COLUMNS:
        if c not in out.columns:
            out[c] = None
    out["latitude"] = pd.to_numeric(out["latitude"], errors="coerce")
    out["longitude"] = pd.to_numeric(out["longitude"], errors="coerce")
    out["capacity_mw"] = pd.to_numeric(out["capacity_mw"], errors="coerce")
    out["site_radius_km"] = pd.to_numeric(out["site_radius_km"], errors="coerce")
    out = out.dropna(subset=["latitude", "longitude"])
    out = out[out["latitude"].between(-90, 90) & out["longitude"].between(-180, 180)]
    out["is_flaring_site"] = out["is_flaring_site"].fillna(False).astype(bool)
    out["name"] = out["name"].fillna("").astype(str).str.strip()
    return out[UNIFIED_COLUMNS].reset_index(drop=True)


def in_india_bbox(df: pd.DataFrame) -> pd.DataFrame:
    b = INDIA_BBOX
    m = df["latitude"].between(b["south"], b["north"]) & df["longitude"].between(b["west"], b["east"])
    return df[m].reset_index(drop=True)


def pick_column(columns, candidates: list[str]) -> str | None:
    """First column whose normalised name equals a candidate (candidates in priority order)."""
    norm = {re.sub(r"[^a-z0-9]", "", str(c).lower()): c for c in columns}
    for cand in candidates:
        key = re.sub(r"[^a-z0-9]", "", cand.lower())
        if key in norm:
            return norm[key]
    return None


# ── State assignment ─────────────────────────────────────────────────────────
_STATE_RENAMES = {"Orissa": "Odisha", "Uttaranchal": "Uttarakhand"}  # GADM-era names


@lru_cache(maxsize=1)
def _state_polygons():
    if not STATES_GEOJSON.exists():
        logger.warning("[facilities] %s missing — state assignment disabled", STATES_GEOJSON)
        return None
    import geopandas as gpd

    gdf = gpd.read_file(STATES_GEOJSON)
    gdf["state"] = gdf["state"].replace(_STATE_RENAMES)
    return gdf[["state", "geometry"]]


def normalize_state(value) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    s = str(value).strip()
    if s.lower() in ("", "n/a", "na", "nan", "none", "null", "unknown"):
        return None
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    if s.isupper():  # OGIM ships states in capitals
        s = s.title().replace(" And ", " and ")
    s = s.replace("&", "and").replace(" Islands", "")
    return _STATE_RENAMES.get(s, s)


def assign_states(df: pd.DataFrame) -> pd.DataFrame:
    """Keep a source-supplied state; otherwise point-in-polygon against India states.

    Points that fall just outside a (simplified) polygon — coastal plants, offshore
    platforms — take the nearest state within ~5 km rather than staying blank.
    """
    df = df.copy()
    df["state"] = df["state"].map(normalize_state)
    polys = _state_polygons()
    if polys is None or df.empty:
        return df
    import geopandas as gpd

    todo = df[df["state"].isna()]
    if todo.empty:
        return df
    pts = gpd.GeoDataFrame(
        {"_i": todo.index},
        geometry=gpd.points_from_xy(todo["longitude"], todo["latitude"]),
        crs="EPSG:4326",
    )
    hit = gpd.sjoin(pts, polys, how="left", predicate="within").drop_duplicates("_i")
    df.loc[hit["_i"].values, "state"] = hit["state"].values

    still = df[df["state"].isna()]
    if not still.empty:
        p = gpd.GeoDataFrame(
            {"_i": still.index},
            geometry=gpd.points_from_xy(still["longitude"], still["latitude"]),
            crs="EPSG:4326",
        ).to_crs(3857)
        near = gpd.sjoin_nearest(p, polys.to_crs(3857), how="left", max_distance=5_000).drop_duplicates("_i")
        near = near.dropna(subset=["state"])
        df.loc[near["_i"].values, "state"] = near["state"].values
    return df


def parse_tags_state(tags_json: str | None) -> str | None:
    try:
        tags = json.loads(tags_json or "{}")
    except (TypeError, ValueError):
        return None
    return tags.get("addr:state") or tags.get("is_in:state")
