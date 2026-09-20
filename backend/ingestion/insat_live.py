"""
Live INSAT detections
---------------------
Polls MOSDAC for the newest 30-minute INSAT-3DR scans, runs the fire detector on each and returns rows shaped
like FIRMS detections (so the normal classify / cluster / risk / persist pipeline handles them).

What a geostationary source adds: FIRMS sees India only a few times a day; INSAT sees it every 30 minutes, so
big fires are tracked continuously and their FRP trend has real resolution. What it cannot do: a pixel is
~4 km with ~1-2 pixel navigation error, so it only sees large fires and its position is +-8 km. Hence

  * a candidate must persist in two consecutive scans (CONFIRM_KM apart at most) - this removes single-scan
    noise (measured in scripts/eval_insat.py), and
  * every INSAT row is marked tentative: position and class are indicative, not surveyed.

Per-scan detections are cached (data/insat/detections) and the ~28 MB scan is deleted right after processing.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from config import settings
from ingestion import insat_fire, mosdac_client

logger = logging.getLogger(__name__)

DET_DIR = settings.data_dir / "insat" / "detections"
CONFIRM_KM = 12.0
MIN_FRP_MW = 25.0        # below this a 4 km pixel cannot be told from hot ground
MIN_CONFIDENCE = 55.0
SCAN_MINUTES = 30
LATENCY_HOURS = 1.5      # MOSDAC publishes a scan roughly an hour after acquisition


def _scan_detections(scan: dict) -> pd.DataFrame:
    DET_DIR.mkdir(parents=True, exist_ok=True)
    cache = DET_DIR / (scan["identifier"].replace(".h5", ".csv"))
    if cache.exists():
        d = pd.read_csv(cache, parse_dates=["acq_datetime"])
        return d
    path = mosdac_client.download(scan)
    try:
        d = insat_fire.detect(path)
    finally:
        path.unlink(missing_ok=True)
    d.to_csv(cache, index=False)
    return d


_india = None
last_scan: datetime | None = None      # acquisition time of the newest scan processed (for the status card)


def _in_india(df: pd.DataFrame) -> pd.DataFrame:
    """Keep detections inside India's outline (state polygons, 0.08 deg ~ 9 km margin for INSAT's navigation error).
    The AOI box also holds Pakistan's Thar / Sindh, whose hot ground looks like fire at 4 km."""
    global _india
    import json

    from shapely.geometry import Point, shape
    from shapely.ops import unary_union
    from shapely.prepared import prep

    if _india is None:
        gj = json.loads((settings.data_dir / "india_states.geojson").read_text(encoding="utf-8"))
        _india = prep(unary_union([shape(f["geometry"]) for f in gj["features"]]).buffer(0.08))
    keep = [_india.contains(Point(lo, la)) for la, lo in zip(df["latitude"], df["longitude"])]
    return df[keep].reset_index(drop=True)


def distinct_scans(scans: list[dict], min_gap_min: float = 20.0) -> list[dict]:
    """MOSDAC sometimes lists two files a minute apart for one slot (e.g. 0444 and 0445). Confirmation needs
    independent looks, so keep one scan per slot - otherwise a scan would 'confirm' itself."""
    out: list[dict] = []
    for s in sorted(scans, key=lambda s: s["time"]):
        if not out or (s["time"] - out[-1]["time"]).total_seconds() / 60.0 >= min_gap_min:
            out.append(s)
    return out


def confirm(frames: list[pd.DataFrame]) -> pd.DataFrame:
    """Keep candidates that have a candidate within CONFIRM_KM in the previous or next scan (frames = scans in
    time order). Adds `n_scans` = how many consecutive-neighbour scans agree (1 or 2)."""
    r = CONFIRM_KM / 111.0
    out = []
    for k, d in enumerate(frames):
        if d.empty:
            continue
        pts = d[["latitude", "longitude"]].to_numpy()
        seen = np.zeros(len(d), int)
        for j in (k - 1, k + 1):
            if 0 <= j < len(frames) and not frames[j].empty:
                dist, _ = cKDTree(frames[j][["latitude", "longitude"]].to_numpy()).query(pts, distance_upper_bound=r)
                seen += (dist < r).astype(int)
        keep = seen >= 1
        out.append(d[keep].assign(n_scans=seen[keep] + 1))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def fetch_insat(hours: float = 3.0) -> pd.DataFrame:
    """Confirmed INSAT fire detections from the last `hours` hours, as FIRMS-style rows."""
    if not mosdac_client.available():
        raise RuntimeError("no MOSDAC credentials")
    now = datetime.now(timezone.utc)
    scans = mosdac_client.list_scans(now - timedelta(hours=hours + 0.6), now)
    scans = distinct_scans(scans)
    frames = []
    for s in scans:
        try:
            frames.append(_scan_detections(s))
        except Exception as exc:  # noqa: BLE001 - one bad transfer must not lose the other scans
            logger.warning("[insat] scan %s skipped: %s", s["identifier"], exc)
            frames.append(pd.DataFrame())   # keeps neighbours aligned; the next run retries it (not cached)
    global last_scan
    last_scan = max([s['time'] for s in scans], default=None)
    conf = confirm(frames)
    if conf.empty:
        return pd.DataFrame()
    conf = conf[(conf.frp >= MIN_FRP_MW) & (conf.confidence >= MIN_CONFIDENCE)].copy()
    conf = _in_india(conf)
    if conf.empty:
        return pd.DataFrame()
    when = pd.to_datetime(conf["acq_datetime"], utc=True)
    rows = pd.DataFrame({
        "latitude": conf["latitude"], "longitude": conf["longitude"],
        "brightness": conf["brightness"], "frp": conf["frp"], "confidence": conf["confidence"],
        "acq_date": when.dt.strftime("%Y-%m-%d"), "acq_time": when.dt.strftime("%H%M"),
        "satellite": "INSAT-3DR", "instrument": "IMAGER", "daynight": conf["daynight"],
        "scan": np.sqrt(conf["pixel_km2"]), "track": np.sqrt(conf["pixel_km2"]), "n_scans": conf["n_scans"],
    })
    # the DB's default key ignores the time of day; INSAT sees the same pixel every 30 min, so time must be part of it
    rows["dedupe_key"] = (rows.latitude.round(4).map("{:.4f}".format) + "|" + rows.longitude.round(4).map("{:.4f}".format)
                          + "|" + rows.acq_date + "|" + rows.acq_time + "|INSAT-3DR|IMAGER")
    logger.info("[insat] %d scans -> %d confirmed detections", len(scans), len(rows))
    return rows.reset_index(drop=True)


def prune(keep_days: int = 3) -> None:
    import time

    cutoff = time.time() - keep_days * 86400
    for p in DET_DIR.glob("*.csv"):
        if p.stat().st_mtime < cutoff:
            p.unlink(missing_ok=True)
    mosdac_client.prune_cache(48)
