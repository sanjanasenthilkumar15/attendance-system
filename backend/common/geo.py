"""
Geographic clipping helpers
---------------------------
The AOI bounding box (67–97.5°E, 6.5–37.5°N) covers all of mainland India but
also sweeps in Sri Lanka, which produces a cluster of thermal detections and
OSM power stations that are not Indian industrial sites. A rectangle can't
separate the two, so we subtract the few well-defined non-India blocks by hand.
"""
from __future__ import annotations

import pandas as pd

# Blocks fully inside the AOI that contain no Indian land. (south, north, west, east)
_EXCLUDE_BLOCKS = [
    # Sri Lanka + Palk Strait. Rameswaram / Dhanushkodi (India) sit at ~79.4°E,
    # west of this block, so nothing Indian is lost.
    (5.5, 10.0, 79.6, 82.2),
]


def within_india(lat: float, lon: float) -> bool:
    """True unless the point falls in a known non-India block."""
    for s, n, w, e in _EXCLUDE_BLOCKS:
        if s <= lat <= n and w <= lon <= e:
            return False
    return True


def clip_to_india(df: pd.DataFrame, lat_col: str = "latitude", lon_col: str = "longitude") -> pd.DataFrame:
    """Drop rows that land in a non-India exclusion block."""
    if df.empty or lat_col not in df.columns or lon_col not in df.columns:
        return df
    keep = df.apply(lambda r: within_india(r[lat_col], r[lon_col]), axis=1)
    return df[keep].reset_index(drop=True)
