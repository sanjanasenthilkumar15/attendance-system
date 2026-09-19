"""
OGIM (Oil & Gas Infrastructure Mapping) ingestion via Google Earth Engine
-------------------------------------------------------------------------
Pulls India-only refineries, LNG facilities, gas compressor stations and gas
flaring detections from the OGIM FeatureCollections in the GEE community
catalog and maps them onto the unified facility schema (source = "OGIM").

Asset IDs verified against https://gee-community-catalog.org/projects/ogim/
(re-check there if a query starts failing with "asset not found").

Flaring detections get facility_type = "Gas Flare Site" and is_flaring_site =
True; everything else is False.

Authentication (one-time, free):
  1. Sign up for Earth Engine (noncommercial is free): https://earthengine.google.com/
  2. Have a Google Cloud project registered for Earth Engine, and put its id in
     the EARTHENGINE_PROJECT (or GEE_PROJECT) environment variable / .env
  3. Run once in a terminal:  earthengine authenticate

If any of that is missing, load_ogim_facilities() logs the exact fix at ERROR
level and returns an empty frame (or raises OGIMAuthError with strict=True) —
the GEM and OSM sources are unaffected.
"""
from __future__ import annotations

import logging
import os

import pandas as pd

from ingestion.facility_schema import INDIA_BBOX, empty_frame, finalize, in_india_bbox, pick_column

logger = logging.getLogger(__name__)

_ASSET_ROOT = "projects/sat-io/open-datasets/OGIM/"

# layer key -> (asset, unified facility_type or None to derive from the record, is_flaring)
OGIM_LAYERS = {
    "refineries": (_ASSET_ROOT + "crude_oil_refineries", "Refinery", False),
    "lng": (_ASSET_ROOT + "lng_facilities", "LNG Facility", False),
    "compressors": (_ASSET_ROOT + "natural_gas_compressor_stations", "Gas Compressor Station", False),
    "flaring": (_ASSET_ROOT + "natural_gas_flaring_detections", "Gas Flare Site", True),
}

# The catalog page doesn't publish property names, so they're resolved at runtime
# (case/punctuation-insensitive) and the keys actually seen are logged.
_PROPS = {
    "name": ["FAC_NAME", "SITE_NAME", "NAME", "FACILITY_NAME", "Name"],
    "status": ["OGIM_STATUS", "FAC_STATUS", "STATUS"],
    "state": ["STATE_PROV", "STATE", "SUBNATIONAL", "ADMIN1"],
    "country": ["COUNTRY", "COUNTRY_NAME", "COUNTRY_CODE"],
    "id": ["OGIM_ID", "FAC_ID", "SRC_REF_ID", "ID"],
    "lat": ["LATITUDE", "LAT"],
    "lon": ["LONGITUDE", "LON", "LONG"],
}

_PAGE = 2000
_BLANKS = {"", "n/a", "na", "nan", "none", "null", "unknown"}


def _clean(v) -> str:
    s = str(v if v is not None else "").strip()
    return "" if s.lower() in _BLANKS else s


def _display_name(raw, facility_type: str, flaring: bool) -> str:
    """OGIM names are bare place/company tags ("JAMNAGAR", "ESSAR", even "GUJARAT"), which
    fuzzy-match badly against "Reliance Jamnagar Refinery". Title-case them and append the
    facility kind. Flaring detections are unnamed points and stay blank (matched by location)."""
    n = _clean(raw)
    if not n or flaring:
        return n.title()
    title = n.title().replace("Lng", "LNG").replace("Fsru", "FSRU")
    kind = facility_type.lower()
    if kind in n.lower() or (kind == "lng facility" and any(k in n.lower() for k in ("lng", "terminal", "fsru"))):
        return title
    return f"{title} {facility_type}"


class OGIMAuthError(RuntimeError):
    """Earth Engine is not installed / authenticated / has no project."""


_AUTH_HELP = (
    "OGIM needs Google Earth Engine access. One-time setup: (1) create a free Earth Engine "
    "account (noncommercial) at https://earthengine.google.com/ and register a Google Cloud "
    "project for it; (2) put that project id in EARTHENGINE_PROJECT in .env; (3) run "
    "`earthengine authenticate` in a terminal. Underlying error: {err}"
)


def init_earth_engine():
    """Initialise the EE client or raise OGIMAuthError with instructions."""
    try:
        import ee
    except ImportError as exc:
        raise OGIMAuthError(_AUTH_HELP.format(err=f"earthengine-api not installed ({exc}); pip install earthengine-api")) from exc
    import config  # noqa: F401 — loads the project .env so EARTHENGINE_PROJECT is visible

    project = os.getenv("EARTHENGINE_PROJECT") or os.getenv("GEE_PROJECT")
    try:
        ee.Initialize(project=project) if project else ee.Initialize()
    except Exception as exc:  # noqa: BLE001 — ee raises a mix of EEException / auth errors
        raise OGIMAuthError(_AUTH_HELP.format(err=exc)) from exc
    return ee


def _fetch_layer(ee, asset: str) -> list[dict]:
    """All India-bbox features of one layer as GeoJSON-style dicts (paged)."""
    b = INDIA_BBOX
    box = ee.Geometry.Rectangle([b["west"], b["south"], b["east"], b["north"]])
    fc = ee.FeatureCollection(asset).filterBounds(box)  # spatial filter BEFORE pulling attributes
    n = fc.size().getInfo()
    feats: list[dict] = []
    for offset in range(0, n, _PAGE):
        chunk = ee.FeatureCollection(fc.toList(_PAGE, offset)).getInfo()
        feats.extend(chunk["features"])
    return feats


def _to_frame(features: list[dict], layer: str, facility_type: str, flaring: bool) -> pd.DataFrame:
    if not features:
        return empty_frame()
    from shapely.geometry import shape

    props0 = features[0].get("properties", {})
    logger.info("[OGIM] %s: property keys: %s", layer, sorted(props0))
    cols = {k: pick_column(props0.keys(), v) for k, v in _PROPS.items()}
    rows = []
    for f in features:
        p = f.get("properties", {}) or {}
        geom = f.get("geometry")
        lat = lon = None
        if geom:
            c = shape(geom).centroid  # point -> itself; polygon/line -> centroid
            lon, lat = c.x, c.y
        if lat is None and cols["lat"] and cols["lon"]:
            lat, lon = p.get(cols["lat"]), p.get(cols["lon"])
        country = str(p.get(cols["country"]) or "").strip().lower() if cols["country"] else "india"
        if country and country not in ("india", "ind", "in"):
            continue  # bbox also covers Sri Lanka, Nepal, Bangladesh, Pakistan, ...
        get = lambda k: p.get(cols[k]) if cols[k] else None  # noqa: E731
        rows.append({
            "name": _display_name(get("name"), facility_type, flaring),
            "facility_type": facility_type,
            "capacity_mw": None,  # OGIM reports throughput (bbl/d, MMcf/d), not MW
            "fuel_type": "Natural gas" if flaring or layer in ("lng", "compressors") else "Crude oil",
            "status": _clean(get("status")) or None,
            "state": get("state"),
            "district": None,
            "latitude": lat,
            "longitude": lon,
            "source": "OGIM",
            "source_id": get("id"),
            "is_flaring_site": flaring,
        })
    return pd.DataFrame(rows)


def load_ogim_facilities(strict: bool = False) -> pd.DataFrame:
    """India OGIM refineries + LNG + compressor stations + flaring detections (unified schema).

    strict=False: an auth/setup failure is logged loudly and an empty frame is returned.
    strict=True : the failure is raised as OGIMAuthError.
    """
    try:
        ee = init_earth_engine()
    except OGIMAuthError as exc:
        logger.error("[OGIM] source SKIPPED — %s", exc)
        if strict:
            raise
        return empty_frame()

    parts = []
    for layer, (asset, ftype, flaring) in OGIM_LAYERS.items():
        try:
            feats = _fetch_layer(ee, asset)
            df = _to_frame(feats, layer, ftype, flaring)
            logger.info("[OGIM] %s: %d India features", layer, len(df))
            parts.append(df)
        except Exception as exc:  # noqa: BLE001 — one bad layer shouldn't lose the rest
            logger.error("[OGIM] layer %s (%s) failed: %s", layer, asset, exc)
    parts = [p for p in parts if not p.empty]
    if not parts:
        return empty_frame()
    return in_india_bbox(finalize(pd.concat(parts, ignore_index=True)))
