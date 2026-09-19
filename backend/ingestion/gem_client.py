"""
Global Energy Monitor (GEM) tracker ingestion
---------------------------------------------
Loads the manually-downloaded GEM trackers from backend/data/raw/ and maps them
onto the unified facility schema (see facility_schema.py):

  * Global Integrated Power Tracker      -> source "GEM_power"
  * Global Oil and Gas Plant Tracker     -> source "GEM_oilgas"

GEM's column names change between releases (e.g. "Country" became
"Country/Area"), so nothing here indexes a column by a hard-coded name: each
field is resolved from an ordered candidate list, the header row and data sheet
are detected, and the columns actually used are logged on every load.

Both loaders are independent — a missing/changed file for one tracker returns an
empty frame (with a loud log line) and never affects the other.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

import pandas as pd

from ingestion.facility_schema import RAW_DIR, empty_frame, finalize, in_india_bbox, pick_column

logger = logging.getLogger(__name__)

_POWER_GLOBS = ["*Integrated*Power*Tracker*", "*Global*Power*Tracker*"]
_OILGAS_GLOBS = ["*Oil*Gas*Plant*Tracker*", "*Oil*and*Gas*Plant*"]

_COL = {
    "country": ["Country/Area", "Country", "Country Area"],
    "name": ["Plant name", "Project name", "Plant / Project name", "Unit name", "Name"],
    "capacity": ["Capacity (MW)", "Capacity(MW)", "Capacity MW", "Capacity"],
    "fuel": ["Fuel", "Fuel(s)", "Type", "Fuel type", "Fuel 1", "Fuel Type"],
    "status": ["Status", "Unit status"],
    "lat": ["Latitude", "Lat"],
    "lon": ["Longitude", "Lon", "Long"],
    "state": ["Subnational unit (province, state)", "Subnational unit", "State/Province", "State", "Province"],
    "district": ["Local area (taluk, district)", "Local area", "District"],
    # plant-level id first (units of one plant share it), unit-level id as fallback
    "id": ["GEM location ID", "GEM plant ID", "Plant ID", "GEM unit/phase ID", "GEM unit ID", "Unit ID", "GEM ID"],
    "ptype": ["Plant type", "Facility type", "Plant Type", "Technology", "Type of plant", "Facility"],
}

# Only fuels that burn something. Solar/wind/hydro/nuclear can't produce a thermal
# anomaly, and tagging them as industrial would trigger the classifier's
# on-facility rule for sites that cannot be the source of a fire.
_THERMAL_FUELS = {
    "coal": "Coal", "lignite": "Coal", "anthracite": "Coal", "bituminous": "Coal",
    "subbituminous": "Coal", "petcoke": "Coal", "coal: ": "Coal",
    "gas": "Gas", "natural gas": "Gas", "fossil gas": "Gas", "lng": "Gas", "methane": "Gas",
    "oil": "Oil", "diesel": "Oil", "fuel oil": "Oil", "heavy fuel oil": "Oil", "naphtha": "Oil",
    "biomass": "Biomass", "bioenergy": "Biomass", "biogas": "Biomass", "waste": "Biomass",
}


def _find_file(globs: list[str], raw_dir: Path) -> Path | None:
    for g in globs:
        hits = sorted(
            p for p in raw_dir.glob(g) if p.suffix.lower() in (".xls", ".xlsx") and not p.name.startswith("~$")
        )
        if hits:
            return hits[-1]  # newest release name sorts last
    return None


def _read_data_sheet(path: Path) -> pd.DataFrame:
    """Return the largest sheet that has latitude+longitude columns, with the header row detected."""
    xl = pd.ExcelFile(path)
    best, best_rows = None, -1
    for sheet in xl.sheet_names:
        probe = xl.parse(sheet, header=None, nrows=20)
        header_row = None
        for i in range(len(probe)):
            cells = {re.sub(r"[^a-z]", "", str(v).lower()) for v in probe.iloc[i].tolist()}
            if "latitude" in cells and "longitude" in cells:
                header_row = i
                break
        if header_row is None:
            continue
        df = xl.parse(sheet, header=header_row)
        if len(df) > best_rows:
            best, best_rows = df, len(df)
            logger.info("[GEM] %s: using sheet %r (header row %d, %d rows)", path.name, sheet, header_row, len(df))
    if best is None:
        raise ValueError(f"no sheet with Latitude/Longitude columns in {path.name}; sheets={xl.sheet_names}")
    return best


def _resolve(df: pd.DataFrame) -> dict[str, str | None]:
    cols = {k: pick_column(df.columns, v) for k, v in _COL.items()}
    logger.info("[GEM] column mapping: %s", {k: v for k, v in cols.items()})
    return cols


def _thermal_fuel(raw) -> str | None:
    """Canonical thermal fuel ('Coal'/'Gas'/'Oil'/'Biomass') or None for non-thermal."""
    s = str(raw or "").strip().lower()
    if not s or s == "nan":
        return None
    for key in sorted(_THERMAL_FUELS, key=len, reverse=True):
        if key.strip(": ") and key.strip(": ") in s:
            return _THERMAL_FUELS[key]
    return None


def _oilgas_type(ptype, name, fuel) -> str:
    text = f"{ptype or ''} {name or ''}".lower()
    if "refiner" in text:
        return "Refinery"
    if "lng" in text or "regasif" in text:
        return "LNG Facility"
    if "gas plant" in text or "gas processing" in text:
        return "Gas Plant"
    f = _thermal_fuel(fuel)
    return f"{f} Power Plant" if f else "Gas Plant"


def _plant_level(df: pd.DataFrame, cols: dict) -> pd.DataFrame:
    """Collapse unit rows to one row per plant (sum capacity; keep first of everything else)."""
    key = cols["id"]
    if key is None or df[key].isna().all():
        key = None
    lat, lon, cap = cols["lat"], cols["lon"], cols["capacity"]
    df = df.copy()
    if cap:
        df[cap] = pd.to_numeric(df[cap], errors="coerce")
    group = df[key] if key else df[cols["name"]].astype(str) + df[lat].astype(str) + df[lon].astype(str)
    agg = {c: "first" for c in df.columns if c != cap}
    if cap:
        agg[cap] = "sum"
    return df.groupby(group, sort=False, dropna=False).agg(agg).reset_index(drop=True)


def _load(globs, source: str, raw_dir: Path, map_rows) -> pd.DataFrame:
    path = _find_file(globs, raw_dir)
    if path is None:
        logger.error(
            "[GEM] %s: no tracker file in %s (looked for %s). Download it from "
            "globalenergymonitor.org and place it there — source SKIPPED.",
            source, raw_dir, globs,
        )
        return empty_frame()
    try:
        raw = _read_data_sheet(path)
        cols = _resolve(raw)
        missing = [k for k in ("name", "lat", "lon", "country") if cols[k] is None]
        if missing:
            raise ValueError(f"required columns not found: {missing}; file has {list(raw.columns)[:40]}")
        india = raw[raw[cols["country"]].astype(str).str.strip().str.lower() == "india"]
        logger.info("[GEM] %s: %d of %d rows are India", source, len(india), len(raw))
        if india.empty:
            return empty_frame()
        return in_india_bbox(finalize(map_rows(india, cols, source)))
    except Exception as exc:  # noqa: BLE001 — isolate this source from the others
        logger.error("[GEM] %s: failed to load %s: %s — source SKIPPED", source, path.name, exc)
        return empty_frame()


def _map_power(df: pd.DataFrame, cols: dict, source: str) -> pd.DataFrame:
    fuel_col = cols["fuel"]
    df = df.assign(_fuel=df[fuel_col].map(_thermal_fuel) if fuel_col else None)
    dropped = int(df["_fuel"].isna().sum())
    df = df[df["_fuel"].notna()]
    logger.info("[GEM] %s: dropped %d non-thermal (solar/wind/hydro/nuclear/...) rows", source, dropped)
    if df.empty:
        return df
    df = _plant_level(df, cols)
    g = lambda k: df[cols[k]] if cols[k] else None  # noqa: E731
    return pd.DataFrame({
        "name": g("name"),
        "facility_type": df["_fuel"] + " Power Plant",
        "capacity_mw": g("capacity"),
        "fuel_type": df[fuel_col],
        "status": g("status"),
        "state": g("state"),
        "district": g("district"),
        "latitude": g("lat"),
        "longitude": g("lon"),
        "source": source,
        "source_id": g("id"),
        "is_flaring_site": False,
    })


def _map_oilgas(df: pd.DataFrame, cols: dict, source: str) -> pd.DataFrame:
    df = _plant_level(df, cols)
    g = lambda k: df[cols[k]] if cols[k] else pd.Series([None] * len(df), index=df.index)  # noqa: E731
    types = [_oilgas_type(p, n, f) for p, n, f in zip(g("ptype"), g("name"), g("fuel"))]
    return pd.DataFrame({
        "name": g("name"),
        "facility_type": types,
        "capacity_mw": g("capacity"),
        "fuel_type": g("fuel"),
        "status": g("status"),
        "state": g("state"),
        "district": g("district"),
        "latitude": g("lat"),
        "longitude": g("lon"),
        "source": source,
        "source_id": g("id"),
        "is_flaring_site": False,
    })


def load_gem_power(raw_dir: Path = RAW_DIR) -> pd.DataFrame:
    return _load(_POWER_GLOBS, "GEM_power", raw_dir, _map_power)


def load_gem_oilgas(raw_dir: Path = RAW_DIR) -> pd.DataFrame:
    return _load(_OILGAS_GLOBS, "GEM_oilgas", raw_dir, _map_oilgas)


def load_gem_facilities(raw_dir: Path = RAW_DIR) -> pd.DataFrame:
    """Both GEM trackers, India only, in the unified schema."""
    parts = [load_gem_power(raw_dir), load_gem_oilgas(raw_dir)]
    parts = [p for p in parts if not p.empty]
    return pd.concat(parts, ignore_index=True) if parts else empty_frame()
