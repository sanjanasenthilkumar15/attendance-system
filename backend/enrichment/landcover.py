"""
Land-cover enrichment — ESA WorldCover 10 m via Microsoft Planetary Computer
--------------------------------------------------------------------------
Runtime resolution order:
    landcover_cache table  ->  STAC + rasterio point sample  ->  lat/lon heuristic

Offline preparation:
    python -m enrichment.landcover --grid --step 0.2
        fills landcover_cache for the whole AOI so runtime needs no network.
    python -m enrichment.landcover --lat 22.35 --lon 70.06
        one-off lookup.
    python -m enrichment.landcover
        runs the 5 sanity-check points.

The classifier consumes the mapped `land_cover` (its 7-value vocabulary);
`esa_class` / `esa_code` are kept for explainability and the UI.
"""
from __future__ import annotations

import argparse
import logging

from config import settings
from common.http import CircuitBreaker
from db.database import (
    init_db,
    landcover_cache_count,
    landcover_cache_get,
    landcover_cache_set,
)

logger = logging.getLogger(__name__)

CACHE_PRECISION = 3  # ~110 m cache grid

ESA_LEGEND = {
    10: "Tree cover", 20: "Shrubland", 30: "Grassland", 40: "Cropland",
    50: "Built-up", 60: "Bare / sparse vegetation", 70: "Snow and ice",
    80: "Permanent water bodies", 90: "Herbaceous wetland",
    95: "Mangroves", 100: "Moss and lichen",
}

# ESA WorldCover class -> classifier land-cover vocabulary
ESA_TO_VOCAB = {
    10: "Forest", 20: "Shrubland", 30: "Shrubland", 40: "Cropland",
    50: "Built-up", 60: "Barren/Desert", 70: "Unknown",
    80: "Unknown", 90: "Unknown", 95: "Forest", 100: "Barren/Desert",
}

_breaker = CircuitBreaker("landcover-stac", fail_threshold=2, reset_after=300.0)

try:
    import planetary_computer as _pc
    import pystac_client as _pystac
    import rasterio as _rio
    from rasterio.windows import Window as _Window

    _STAC_OK = True
except Exception as _imp_err:  # noqa: BLE001
    _STAC_OK = False
    logger.info("[landcover] STAC libraries unavailable (%s) — heuristic only", _imp_err)

_catalog = None


def _get_catalog():
    global _catalog
    if _catalog is None:
        _catalog = _pystac.Client.open(
            "https://planetarycomputer.microsoft.com/api/stac/v1",
            modifier=_pc.sign_inplace,
        )
    return _catalog


def _stac_lookup(lat: float, lon: float) -> tuple[int, str] | None:
    """(esa_code, vocab) from ESA WorldCover, or None on any miss/failure."""
    if settings.offline_mode or not (
        _STAC_OK and settings.enable_live_landcover and _breaker.allow()
    ):
        return None
    try:
        search = _get_catalog().search(
            collections=["esa-worldcover"],
            intersects={"type": "Point", "coordinates": [lon, lat]},
        )
        try:
            items = list(search.items())
        except AttributeError:  # older pystac-client
            items = list(search.get_items())
        if not items:
            _breaker.record_success()
            return None
        items.sort(
            key=lambda it: it.properties.get("start_datetime", ""), reverse=True
        )
        href = items[0].assets["map"].href
        with _rio.Env(
            GDAL_HTTP_TIMEOUT=int(settings.external_timeout), GDAL_HTTP_MAX_RETRY=1
        ):
            with _rio.open(href) as ds:
                row, col = ds.index(lon, lat)
                row, col = int(row), int(col)
                if not (0 <= row < ds.height and 0 <= col < ds.width):
                    _breaker.record_success()
                    return None
                val = int(ds.read(1, window=_Window(col, row, 1, 1))[0, 0])
        _breaker.record_success()
        return val, ESA_TO_VOCAB.get(val, "Unknown")
    except Exception as e:  # noqa: BLE001
        _breaker.record_failure(e)
        logger.warning("[landcover] STAC failed (%.4f,%.4f): %s", lat, lon, e)
        return None


def get_land_cover(lat, lon) -> dict:
    try:
        lat = float(lat)
        lon = float(lon)
    except (TypeError, ValueError):
        return {"land_cover": "Unknown", "esa_class": None, "esa_code": None,
                "source": "invalid"}

    lat_r = round(lat, CACHE_PRECISION)
    lon_r = round(lon, CACHE_PRECISION)

    cached = landcover_cache_get(lat_r, lon_r)
    if cached and cached.get("land_cover"):
        return {
            "land_cover": cached["land_cover"],
            "esa_class": ESA_LEGEND.get(cached.get("esa_code")),
            "esa_code": cached.get("esa_code"),
            "source": "cache",
        }

    hit = _stac_lookup(lat, lon)
    if hit is not None:
        esa_code, vocab = hit
        landcover_cache_set(lat_r, lon_r, vocab, esa_code, source="stac")
        return {
            "land_cover": vocab,
            "esa_class": ESA_LEGEND.get(esa_code),
            "esa_code": esa_code,
            "source": "stac",
        }

    return {"land_cover": _heuristic(lat, lon), "esa_class": None,
            "esa_code": None, "source": "heuristic"}


def _heuristic(lat: float, lon: float) -> str:
    """Coarse lat/lon land-cover proxy (moved from classify._infer_land_cover)."""
    if lon < 73.0 and lat > 24.0:
        return "Barren/Desert"                       # Thar
    if 73.0 < lon < 77.5 and 8.0 < lat < 21.0:
        return "Forest"                              # Western Ghats
    if lon > 89.0 and lat > 22.0:
        return "Forest"                              # NE India
    if lat > 23.0 and 75.0 < lon < 88.0:
        return "Cropland"                            # Indo-Gangetic plain
    if 19.0 < lat < 24.0 and 78.0 < lon < 84.0:
        return "Shrubland"                           # Central India
    if 20.0 < lat < 24.0 and 84.0 < lon < 88.0:
        return "Mixed Forest"                        # Odisha/Jharkhand belt
    if 14.0 < lat < 20.0:
        return "Cropland"                            # Deccan
    return "Unknown"


# ── Offline cache builders ───────────────────────────────────────────────────

def prefill(points, force: bool = False) -> int:
    filled = 0
    for lat, lon in points:
        try:
            lat_r = round(float(lat), CACHE_PRECISION)
            lon_r = round(float(lon), CACHE_PRECISION)
        except (TypeError, ValueError):
            continue
        if not force and landcover_cache_get(lat_r, lon_r):
            continue
        hit = _stac_lookup(float(lat), float(lon))
        if hit is not None:
            landcover_cache_set(lat_r, lon_r, hit[1], hit[0], source="stac")
            filled += 1
    return filled


def _frange(start: float, stop: float, step: float) -> list[float]:
    out, v = [], start
    while v <= stop + 1e-9:
        out.append(round(v, 6))
        v += step
    return out


def build_grid_cache(step_deg: float = 0.2, bbox: dict | None = None) -> int:
    bbox = bbox or settings.bbox
    pts = [
        (la, lo)
        for la in _frange(bbox["south"], bbox["north"], step_deg)
        for lo in _frange(bbox["west"], bbox["east"], step_deg)
    ]
    print(f"[landcover] grid cache: {len(pts)} points @ step {step_deg} deg")
    if not _STAC_OK:
        print("[landcover] STAC libraries not installed — cannot build grid cache.")
        return 0
    filled = 0
    for i, (la, lo) in enumerate(pts, 1):
        filled += prefill([(la, lo)])
        if i % 100 == 0:
            print(f"  {i}/{len(pts)} — cache holds {landcover_cache_count()}")
    print(f"[landcover] done — cache holds {landcover_cache_count()} cells.")
    return filled


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    ap = argparse.ArgumentParser()
    ap.add_argument("--grid", action="store_true", help="build AOI grid cache")
    ap.add_argument("--step", type=float, default=0.2)
    ap.add_argument("--lat", type=float)
    ap.add_argument("--lon", type=float)
    args = ap.parse_args()

    init_db()
    if args.grid:
        build_grid_cache(step_deg=args.step)
    elif args.lat is not None and args.lon is not None:
        print(get_land_cover(args.lat, args.lon))
    else:
        checks = [
            (27.20, 71.00, "Thar"),
            (10.20, 77.00, "W.Ghats"),
            (30.30, 75.60, "Punjab"),
            (22.35, 70.06, "Jamnagar"),
            (21.00, 88.10, "Bay of Bengal"),
        ]
        for la, lo, label in checks:
            print(f"{label:16s} {get_land_cover(la, lo)}")
