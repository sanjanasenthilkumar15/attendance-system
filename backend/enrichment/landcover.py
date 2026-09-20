"""
Land-cover enrichment — ESA WorldCover 10 m via Microsoft Planetary Computer
--------------------------------------------------------------------------
Runtime resolution order:
    landcover_cache table  ->  STAC + rasterio footprint sample  ->  lat/lon heuristic

A VIIRS detection is a ~375 m pixel (~37 x 37 WorldCover pixels). Sampling ONE 10 m pixel at its centre
made the label a coin toss over mixed ground (a steel plant: buildings / bare slag / a tree patch), and
flipped rule-relevant categories for ~1 in 6 detections. We therefore summarise the whole footprint:
the class mix is stored with every cell, and the label is the dominant class (Built-up when >= 25% of the
footprint is built-up, since a mixed industrial site is not "forest" or "barren").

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
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from config import settings
from common.http import CircuitBreaker
from db.database import (
    init_db,
    landcover_cache_bulk_set,
    landcover_cache_cells,
    landcover_cache_count,
    landcover_cache_get,
    landcover_cache_set,
)

logger = logging.getLogger(__name__)

CACHE_PRECISION = 3  # ~110 m cache grid
FOOTPRINT_HALF = 18  # (2*18+1)=37 px x 10 m = 370 m ~ one VIIRS 375 m pixel
BUILT_UP_MIN = 0.25  # a footprint this built-up is a built-up site, whatever else is in it
SRC_FOOTPRINT = "stac-fp"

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


_tile_lock = threading.Lock()
_tile_hrefs: dict[tuple[int, int], tuple[float, str]] = {}
_TILE_TTL = 1500.0  # signed asset URLs expire after ~1 h


def _tile_href(lat: float, lon: float, refresh: bool = False) -> str | None:
    """Signed URL of the WorldCover tile (3 x 3 deg) containing the point; cached per tile."""
    key = (int(lat // 3), int(lon // 3))
    with _tile_lock:
        hit = _tile_hrefs.get(key)
        if hit and not refresh and time.time() - hit[0] < _TILE_TTL:
            return hit[1]
        search = _get_catalog().search(
            collections=["esa-worldcover"],
            intersects={"type": "Point", "coordinates": [lon, lat]},
        )
        try:
            items = list(search.items())
        except AttributeError:  # older pystac-client
            items = list(search.get_items())
        if not items:
            return None
        items.sort(key=lambda it: it.properties.get("start_datetime", ""), reverse=True)
        href = items[0].assets["map"].href
        _tile_hrefs[key] = (time.time(), href)
        return href


def summarise_footprint(frac_by_esa: dict[int, float]) -> tuple[int, str, dict[str, float]]:
    """{ESA code: fraction} -> (dominant ESA code, vocabulary label, {vocabulary class: fraction})."""
    mix: dict[str, float] = {}
    for code, f in frac_by_esa.items():
        k = ESA_TO_VOCAB.get(code, "Unknown")
        mix[k] = mix.get(k, 0.0) + f
    total = sum(mix.values()) or 1.0
    mix = {k: v / total for k, v in mix.items()}
    label = "Built-up" if mix.get("Built-up", 0.0) >= BUILT_UP_MIN else max(mix, key=mix.get)
    in_label = {c: f for c, f in frac_by_esa.items() if ESA_TO_VOCAB.get(c, "Unknown") == label}
    code = max(in_label, key=in_label.get) if in_label else max(frac_by_esa, key=frac_by_esa.get)
    return code, label, {k: round(v, 3) for k, v in sorted(mix.items(), key=lambda kv: -kv[1]) if v >= 0.005}


def _read_mix(ds, lon: float, lat: float) -> dict[int, float] | None:
    """Fractions of each ESA class in the ~375 m window around the point (nodata excluded)."""
    import numpy as np

    row, col = ds.index(lon, lat)
    row, col = int(row), int(col)
    if not (0 <= row < ds.height and 0 <= col < ds.width):
        return None
    r0, c0 = max(row - FOOTPRINT_HALF, 0), max(col - FOOTPRINT_HALF, 0)
    r1, c1 = min(row + FOOTPRINT_HALF + 1, ds.height), min(col + FOOTPRINT_HALF + 1, ds.width)
    a = ds.read(1, window=_Window(c0, r0, c1 - c0, r1 - r0))
    vals, cnt = np.unique(a[a > 0], return_counts=True)
    n = int(cnt.sum())
    if n == 0:
        return None
    return {int(v): float(c) / n for v, c in zip(vals, cnt)}


def _footprint_lookup(lat: float, lon: float) -> tuple[int, str, dict[str, float]] | None:
    """(dominant esa_code, vocab label, class mix) over the detection's footprint, or None on any miss."""
    if settings.offline_mode or not (
        _STAC_OK and settings.enable_live_landcover and _breaker.allow()
    ):
        return None
    for attempt in (0, 1):
        try:
            href = _tile_href(lat, lon, refresh=bool(attempt))
            if href is None:
                _breaker.record_success()
                return None
            with _rio.Env(GDAL_HTTP_TIMEOUT=int(settings.external_timeout), GDAL_HTTP_MAX_RETRY=1):
                with _rio.open(href) as ds:
                    frac = _read_mix(ds, lon, lat)
            _breaker.record_success()
            return summarise_footprint(frac) if frac else None
        except Exception as e:  # noqa: BLE001
            if attempt == 0:
                continue  # expired signed URL etc.: refresh the tile href once
            _breaker.record_failure(e)
            logger.warning("[landcover] STAC failed (%.4f,%.4f): %s", lat, lon, e)
    return None


def _from_row(row: dict, source: str) -> dict:
    mix = None
    if row.get("mix"):
        try:
            mix = json.loads(row["mix"])
        except (TypeError, ValueError):
            mix = None
    return {
        "land_cover": row["land_cover"],
        "esa_class": ESA_LEGEND.get(row.get("esa_code")),
        "esa_code": row.get("esa_code"),
        "mix": mix,
        "source": source,
    }


def get_land_cover(lat, lon) -> dict:
    try:
        lat = float(lat)
        lon = float(lon)
    except (TypeError, ValueError):
        return {"land_cover": "Unknown", "esa_class": None, "esa_code": None,
                "mix": None, "source": "invalid"}

    lat_r = round(lat, CACHE_PRECISION)
    lon_r = round(lon, CACHE_PRECISION)

    cached = landcover_cache_get(lat_r, lon_r)
    can_go_live = _STAC_OK and settings.enable_live_landcover and not settings.offline_mode
    if cached and cached.get("land_cover"):
        if cached.get("source") == SRC_FOOTPRINT:
            return _from_row(cached, "cache")
        if not can_go_live:  # legacy single-pixel sample and no network: better than the heuristic
            return _from_row(cached, "cache-point")

    hit = _footprint_lookup(lat, lon)
    if hit is not None:
        esa_code, vocab, mix = hit
        landcover_cache_set(lat_r, lon_r, vocab, esa_code, source=SRC_FOOTPRINT, mix=json.dumps(mix))
        return {"land_cover": vocab, "esa_class": ESA_LEGEND.get(esa_code), "esa_code": esa_code,
                "mix": mix, "source": "stac"}

    if cached and cached.get("land_cover"):  # live lookup failed: keep the legacy value
        return _from_row(cached, "cache-point")
    return {"land_cover": _heuristic(lat, lon), "esa_class": None, "esa_code": None,
            "mix": None, "source": "heuristic"}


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

def _refresh_chunk(cells: list[tuple[float, float]]) -> list[tuple]:
    """Footprints for cells that share a WorldCover tile: open the tile once, read many windows."""
    out: list[tuple] = []
    for attempt in (0, 1):
        try:
            href = _tile_href(cells[0][0], cells[0][1], refresh=bool(attempt))
            if href is None:
                return out
            with _rio.Env(GDAL_HTTP_TIMEOUT=int(settings.external_timeout), GDAL_HTTP_MAX_RETRY=2):
                with _rio.open(href) as ds:
                    for lat_r, lon_r in cells:
                        try:
                            frac = _read_mix(ds, lon_r, lat_r)
                        except Exception as e:  # noqa: BLE001
                            logger.debug("[landcover] window failed at %.3f,%.3f: %s", lat_r, lon_r, e)
                            continue
                        if frac:
                            code, label, mix = summarise_footprint(frac)
                            out.append((lat_r, lon_r, label, code, SRC_FOOTPRINT, json.dumps(mix)))
            return out
        except Exception as e:  # noqa: BLE001
            if attempt == 1:
                logger.warning("[landcover] chunk failed: %s", e)
            out = []
    return out


def refresh_footprints(points, workers: int = 12, force: bool = False, chunk: int = 150) -> int:
    """Compute footprint land cover for many points (network, threaded) and store it in the cache.

    Skips cells already stored as footprints unless force=True. Returns the number of cells written."""
    if not _STAC_OK:
        print("[landcover] STAC libraries not installed - nothing to do.")
        return 0
    todo: dict[tuple[float, float], None] = {}
    for lat, lon in points:
        try:
            cell = (round(float(lat), CACHE_PRECISION), round(float(lon), CACHE_PRECISION))
        except (TypeError, ValueError):
            continue
        if cell in todo:
            continue
        if not force:
            c = landcover_cache_get(*cell)
            if c and c.get("source") == SRC_FOOTPRINT:
                continue
        todo[cell] = None
    cells = list(todo)
    by_tile: dict[tuple[int, int], list] = {}
    for la, lo in cells:
        by_tile.setdefault((int(la // 3), int(lo // 3)), []).append((la, lo))
    chunks = []
    for group in by_tile.values():
        group.sort()
        chunks += [group[i:i + chunk] for i in range(0, len(group), chunk)]
    print(f"[landcover] refreshing {len(cells)} cells in {len(chunks)} chunks over {len(by_tile)} tiles ({workers} workers)")
    written, t0 = 0, time.time()
    with ThreadPoolExecutor(workers) as ex:
        for k, rows in enumerate(ex.map(_refresh_chunk, chunks), 1):
            if rows:
                landcover_cache_bulk_set(rows)
                written += len(rows)
            if k % 10 == 0 or k == len(chunks):
                print(f"  {k}/{len(chunks)} chunks - {written} cells written ({time.time() - t0:.0f}s)")
    return written


def prefill(points, force: bool = False) -> int:
    return refresh_footprints(points, force=force)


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
    filled = refresh_footprints(pts)
    print(f"[landcover] done — cache holds {landcover_cache_count()} cells.")
    return filled


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    ap = argparse.ArgumentParser()
    ap.add_argument("--grid", action="store_true", help="build AOI grid cache")
    ap.add_argument("--step", type=float, default=0.2)
    ap.add_argument("--refresh-db", action="store_true", help="re-sample every cached cell as a footprint")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--lat", type=float)
    ap.add_argument("--lon", type=float)
    args = ap.parse_args()

    init_db()
    if args.refresh_db:
        n = refresh_footprints(landcover_cache_cells(), workers=args.workers)
        print(f"[landcover] {n} cells now footprint-based; cache holds {landcover_cache_count()}")
    elif args.grid:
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
