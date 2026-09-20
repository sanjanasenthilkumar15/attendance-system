"""
VIIRS Nightfire (VNF) daily CSV loader
--------------------------------------
Reads the Earth Observation Group's nightly "ezCSV" product (Colorado School of Mines,
https://eogdata.mines.edu/products/vnf/) and returns India-only detections in a tidy frame.

VNF fits a Planck curve to the night-time SWIR/MWIR bands and gives, for each hot source:
    temp_k   source temperature (Kelvin)      gas flares ~1600-2000 K, biomass burning roughly half that
    rh_mw    radiant heat (MW)
    area_m2  emitter area (m2)

That is a measurement independent of everything else this system uses (FIRMS brightness/FRP, land cover,
facility distance), which is what makes it a fair yardstick for the classifier.

The raw files are licensed (VIIRS Nightfire Data Use License): keep them in backend/data/raw/vnf/
(git-ignored) and commit only aggregate results.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

import pandas as pd

from ingestion.facility_schema import assign_states

logger = logging.getLogger(__name__)

NO_VALUE = 999999  # VNF writes this where a quantity could not be fitted


def load_vnf_csv(path: str | Path, india_only: bool = True) -> pd.DataFrame:
    """One day's VNF file -> columns: latitude, longitude, temp_k, rh_mw, area_m2, scan_time (UTC), date,
    cloud, has_temp. Detections without a fitted temperature are kept (has_temp=False) so match rates
    are honest, but callers should filter on has_temp for temperature statistics."""
    path = Path(path)
    d = pd.read_csv(path)  # pandas reads .csv and .csv.gz alike
    m = re.search(r"_d(\d{8})_", path.name)
    day = f"{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:]}" if m else None

    out = pd.DataFrame({
        "latitude": d["Lat_GMTCO"], "longitude": d["Lon_GMTCO"],
        "temp_k": d["Temp_BB"].where(d["Temp_BB"] < NO_VALUE),
        "rh_mw": d["RH"].where(d["RH"] < NO_VALUE),
        "area_m2": d["Area_BB"].where(d["Area_BB"] < NO_VALUE),
        "cloud": d.get("Cloud_Mask"),
        "scan_time": pd.to_datetime(d["Date_Mscan"], utc=True),
    })
    out["date"] = day or out["scan_time"].dt.strftime("%Y-%m-%d")
    out["has_temp"] = out["temp_k"].notna() & (out["temp_k"] > 0)
    if india_only:
        out = out[out.latitude.between(6.5, 37.5) & out.longitude.between(67.0, 97.5)].copy()
        out["state"] = None
        out = assign_states(out)
        out = out[out["state"].notna()].drop(columns=["state"])
    return out.reset_index(drop=True)


def temperature_group(temp_k: float | None) -> str:
    """Coarse physical grouping used for the comparison (thresholds from the Nightfire literature:
    flares 1600-2000 K, biomass burning about half that, industrial process heat in between)."""
    if temp_k is None or pd.isna(temp_k):
        return "unknown"
    if temp_k >= 1400:
        return "hot"        # flare / very hot industrial
    if temp_k >= 1200:
        return "warm"
    return "cool"           # biomass burning range (and cooler industrial: cement kilns, coal fires)
