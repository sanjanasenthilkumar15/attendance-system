"""
Per-facility thermal baseline - "is this normal for THIS site?"
----------------------------------------------------------------
Furnaces, kilns and flares are hot all year, so "a detection on a steel plant" is not news. What matters is a
detection that is abnormal for that plant. The baseline is built from a full year (2024) of real FIRMS MODIS
detections inside each facility's boundary:

    days_active   how many distinct days the site showed heat (a flare: hundreds; a quiet plant: a handful)
    frp p50/p95   how intense it normally is (MODIS FRP)

and every new detection on a site is read against it:

    new-heat    the site was (almost) never hot in 2024 -> heat that has no history here
    sporadic    seen before, but only as short-lived fires (FIRMS flagged few of them static) - no steady signature
    unassessed  (non-MODIS) too faint for the MODIS baseline to judge
    occasional  seen now and then, no firm baseline
    routine     hot most of the year, and no more intense than its normal range
    elevated    (MODIS) FRP well above the site's own 95th percentile

Sensor caveat: FRP is not comparable across sensors (VIIRS pixels are 375 m, MODIS 1 km, INSAT 4 km), so intensity
is judged only for MODIS detections; for every other sensor the assessment is about activity history.
The baseline file is small and committed (data/baseline/facility_baseline_2024.csv.gz).
"""
from __future__ import annotations

import logging
import threading

import pandas as pd

from config import settings

logger = logging.getLogger(__name__)

PATH = settings.data_dir / "baseline" / "facility_baseline_2024.csv.gz"
NEW_HEAT_MAX_DAYS = 2        # <= this many active days in the baseline year: no history of heat here
ROUTINE_MIN_DAYS = 12        # >= this many: an established heat source
ELEVATED_FACTOR = 1.25       # FRP above p95 x this = well above the site's normal
MIN_DAYS_FOR_INTENSITY = 12  # need this many days to trust a p95
MODIS_DETECTABLE_MW = 20.0   # other sensors: below this the 1 km MODIS baseline may simply not have seen it (VIIRS 375 m sees compact
                             # flares MODIS misses - e.g. the Hazira terminals have no 2024 MODIS detections at all)
SPORADIC_MAX_STATIC = 0.3    # below this share of FIRMS static-source detections the site's past heat was transient fires

_lock = threading.Lock()
_table: pd.DataFrame | None = None
_tried = False


def assess(base: dict | None, frp: float | None, instrument: str = "") -> dict:
    """Pure function. `base` = the facility's baseline row (or None / {} if it had no detections in the baseline
    year). Returns {status, note, anomalous}."""
    days = int((base or {}).get("days_active") or 0)
    modis = str(instrument).upper().startswith("MODIS")
    if not modis and days < ROUTINE_MIN_DAYS and (frp is None or float(frp) < MODIS_DETECTABLE_MW):
        # VIIRS sees heat too compact / faint for the 1 km MODIS baseline to have caught: "no history" means nothing here
        return {"status": "unassessed", "anomalous": False,
                "note": f"below {MODIS_DETECTABLE_MW:.0f} MW - the 2024 MODIS baseline may simply not have seen heat this compact, so it cannot say to say whether it is normal here"}
    if days <= NEW_HEAT_MAX_DAYS:
        return {"status": "new-heat", "anomalous": True,
                "note": (f"only {days} day(s) of thermal activity here in 2024 - heat with no history at this site"
                         if days else "no thermal activity recorded here in 2024 - heat with no history at this site")}
    if modis and days >= MIN_DAYS_FOR_INTENSITY and frp:
        p95 = float((base or {}).get("frp_p95") or 0)
        if p95 > 0 and float(frp) > p95 * ELEVATED_FACTOR:
            return {"status": "elevated", "anomalous": True,
                    "note": (f"FRP {float(frp):.0f} MW is {float(frp) / p95:.1f}x this site's normal upper range "
                             f"({p95:.0f} MW, 95th percentile of {days} active days in 2024)")}
    share = (base or {}).get("static_share")
    if days < ROUTINE_MIN_DAYS and share is not None and not pd.isna(share) and float(share) < SPORADIC_MAX_STATIC:
        return {"status": "sporadic", "anomalous": True,
                "note": (f"the heat seen here in 2024 ({days} day(s)) was short-lived fires, not a persistent source "
                         "- this site has no steady thermal signature")}
    if days >= ROUTINE_MIN_DAYS:
        return {"status": "routine", "anomalous": False,
                "note": f"within this site's normal pattern - active on {days} days in 2024"}
    return {"status": "occasional", "anomalous": False,
            "note": f"active on {days} days in 2024 - no firm baseline"}


def load() -> pd.DataFrame | None:
    """Baseline table indexed by facility_id (None, with one log line, if the file is missing)."""
    global _table, _tried
    if _tried:
        return _table
    with _lock:
        if _tried:
            return _table
        _tried = True
        try:
            b = pd.read_csv(PATH)
            # database ids are reassigned whenever the facility table is rebuilt, so the baseline is keyed by
            # name + coordinates and mapped onto the CURRENT ids here
            from db.database import get_facilities_v2

            cur = pd.DataFrame(get_facilities_v2())
            key = lambda d: d["name"].astype(str) + "|" + d["latitude"].round(4).astype(str) + "|" + d["longitude"].round(4).astype(str)  # noqa: E731
            ids = dict(zip(key(cur), cur["facility_id"]))
            b["facility_id"] = key(b).map(ids)
            _table = b.dropna(subset=["facility_id"]).astype({"facility_id": int}).set_index("facility_id")
            logger.info("[baseline] loaded %d facility baselines (%d of %d matched to the current facility table)",
                        len(_table), len(_table), len(b))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[baseline] unavailable (%s) - no anomaly assessment", exc)
            _table = None
    return _table


def reset() -> None:
    global _table, _tried
    _table, _tried = None, False


def assess_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Adds baseline_status / baseline_note to classified detections that lie on a mapped facility."""
    out = df.copy()
    out["baseline_status"] = None
    out["baseline_note"] = None
    tab = load()
    if tab is None or df.empty or "nearest_facility_id" not in df.columns:
        return out
    from ingestion.facility_schema import on_site_radius_km

    for i, r in out.iterrows():
        if str(r.get("source") or "live") in ("demo", "offline"):
            continue                                  # replayed 2024 events would be judged against their own year
        fid, dist = r.get("nearest_facility_id"), r.get("nearest_facility_dist_km")
        if fid is None or pd.isna(fid) or dist is None or pd.isna(dist):
            continue
        base = tab.loc[int(fid)].to_dict() if int(fid) in tab.index else None
        radius = float((base or {}).get("radius_km") or 1.5)
        if float(dist) > radius:
            continue                                  # not on the site: nothing to compare with
        a = assess(base, r.get("frp"), str(r.get("instrument") or ""))
        out.at[i, "baseline_status"], out.at[i, "baseline_note"] = a["status"], a["note"]
    return out
