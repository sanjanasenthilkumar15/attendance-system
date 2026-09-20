"""
Active-fire detection from INSAT-3DR / 3D imager scans
------------------------------------------------------
Contextual hot-pixel test on the 3.9 um (MIR) and 10.8 um (TIR1) channels of a 3RIMG_L1C_ASIA_MER scan
(4 km pixels, one scan per 30 minutes, ~1 h latency). Same idea as the operational geostationary fire
algorithms: a fire heats the 3.9 um channel far more than the 10.8 um one, so a pixel is a candidate when
both MIR and MIR-TIR1 stand out from its neighbours.

  1. counts -> brightness temperature with the file's lookup tables; cloud / invalid pixels masked
  2. background (mean, std of MIR and MIR-TIR1) from valid non-fire pixels in a +-BG_HALF window
  3. candidate if MIR > MIR_MIN, MIR - bg_MIR > max(K*sigma, floor) and dT - bg_dT > max(K*sigma, floor)
     (looser floors at night, when there is no solar reflection in the 3.9 um channel)
  4. FRP from the MIR radiance excess (Wooster et al. 2003 form) - an estimate: 4 km pixels average a
     small fire with a lot of background, so only fires of roughly 10+ MW show up

A 4 km pixel cannot say WHAT is burning; what INSAT adds is time - the same fire seen every 30 minutes.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

INDIA_BBOX = (6.5, 67.0, 37.5, 97.5)   # lat_min, lon_min, lat_max, lon_max
SIGMA_SB = 5.670374e-8                 # W m-2 K-4
A_WOOSTER = 3.0e-9                     # W m-2 sr-1 um-1 K-4 (MIR band)
BG_HALF = 5                            # background window half-size (pixels) -> 11 x 11
CLOUD_TIR1_K = 268.0                   # colder than this at 10.8 um = cloud (or snow) - not a fire
MIN_BG_PIXELS = 25
MIN_SHIFT_GAIN = 1.06                  # coast contrast must improve this much to trust a measured shift


@dataclass
class Params:
    mir_min: float
    k_sigma: float
    mir_floor: float
    dt_floor: float
    dt_abs_min: float   # absolute MIR-TIR1 a real fire must exceed (hot bare ground and salt flats stay below ~21 K by day; measured hit-rate vs MODIS: 0% below 18, 36% 18-22, 73% above 22)


DAY = Params(mir_min=314.0, k_sigma=3.5, mir_floor=6.0, dt_floor=8.0, dt_abs_min=22.0)
NIGHT = Params(mir_min=302.0, k_sigma=3.5, mir_floor=4.0, dt_floor=5.0, dt_abs_min=8.0)


def _txt(v) -> str:
    return v.decode() if isinstance(v, (bytes, np.bytes_)) else str(v)


def _lonlat_grids(f) -> tuple[np.ndarray, np.ndarray]:
    """Latitude / longitude of every pixel (Mercator, standard parallel 17.75, centre lon 77.25, WGS84)."""
    from pyproj import Proj

    a = f["Projection_Information"].attrs
    p = Proj(proj="merc", lat_ts=float(a["standard_parallel"][0]), lon_0=float(a["longitude_of_projection_origin"][0]),
             ellps="WGS84")
    x, y = f["X"][:], f["Y"][:]
    lon, lat = p(*np.meshgrid(x, y), inverse=True)
    return lat, lon


_ring_cache: dict = {}


def _coast_ring(f) -> tuple[np.ndarray, np.ndarray]:
    """Pixels on the edge of India's outline (rasterised once on the scan grid; the grid is the same for every
    scan). Along the coasts this edge is a land/sea thermal contrast in the TIR1 image."""
    key = (f["X"].shape[0], f["Y"].shape[0], float(f["X"][0]), float(f["Y"][0]))
    if key in _ring_cache:
        return _ring_cache[key]
    import json

    from pyproj import Proj
    from rasterio.features import rasterize
    from rasterio.transform import Affine
    from scipy.ndimage import binary_dilation, binary_erosion
    from shapely.geometry import shape
    from shapely.ops import transform as shp_transform

    from config import settings

    a = f["Projection_Information"].attrs
    proj = Proj(proj="merc", lat_ts=float(a["standard_parallel"][0]), lon_0=float(a["longitude_of_projection_origin"][0]), ellps="WGS84")
    x, y = f["X"][:], f["Y"][:]
    dx, dy = float(x[1] - x[0]), float(y[1] - y[0])                   # dy < 0 (north-up)
    aff = Affine(dx, 0, float(x[0]) - dx / 2, 0, dy, float(y[0]) - dy / 2)
    gj = json.loads((settings.data_dir / "india_states.geojson").read_text(encoding="utf-8"))
    geoms = [shp_transform(lambda lo, la, z=None: proj(lo, la), shape(ft["geometry"])) for ft in gj["features"]]
    land = rasterize([(g, 1) for g in geoms], out_shape=(len(y), len(x)), transform=aff, dtype="uint8").astype(bool)
    ring = binary_dilation(land, iterations=1) & ~binary_erosion(land, iterations=1)
    _ring_cache[key] = np.nonzero(ring)
    return _ring_cache[key]


def estimate_shift(f, t1: np.ndarray, valid: np.ndarray, radius: int = 3) -> tuple[int, int, float]:
    """Per-scan navigation error of INSAT-3DR, in pixels: (rows, cols, contrast gain). The image feature that sits
    at geolocated pixel (r, c) really appears at (r + dy, c + dx). Found by sliding the coastline over the smoothed
    10.8 um image and keeping the shift with the strongest gradient along it. Measured on real scans this error is
    1-2 pixels (4-8 km) and changes from scan to scan, more than the size of the fires being searched for."""
    from scipy.ndimage import gaussian_filter

    r, c = _coast_ring(f)
    img = np.where(valid, t1, np.nan)
    fill = np.nanmedian(img)
    g = gaussian_filter(np.nan_to_num(img, nan=fill), 1.0)
    gy, gx = np.gradient(g)
    grad = np.hypot(gy, gx)
    grad[~valid] = 0.0
    h, w = grad.shape
    best, base = (-1.0, 0, 0), 0.0
    for dy in range(-radius, radius + 1):
        rr = np.clip(r + dy, 0, h - 1)
        for dx in range(-radius, radius + 1):
            sc = float(grad[rr, np.clip(c + dx, 0, w - 1)].mean())
            if dy == 0 and dx == 0:
                base = sc
            if sc > best[0]:
                best = (sc, dy, dx)
    gain = best[0] / base if base > 0 else 1.0
    if gain < MIN_SHIFT_GAIN:            # no clear coastline signal (cloud, low contrast): keep nominal geolocation
        return 0, 0, gain
    return best[1], best[2], gain


def _box_mean(a: np.ndarray, w: np.ndarray, half: int) -> tuple[np.ndarray, np.ndarray]:
    from scipy.ndimage import uniform_filter

    size = 2 * half + 1
    cnt = uniform_filter(w.astype(np.float32), size) * size * size
    s1 = uniform_filter(np.where(w, a, 0.0).astype(np.float32), size) * size * size
    s2 = uniform_filter(np.where(w, a * a, 0.0).astype(np.float32), size) * size * size
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = s1 / cnt
        var = np.maximum(s2 / cnt - mean * mean, 0.0)
    mean[cnt < MIN_BG_PIXELS] = np.nan
    return mean, np.sqrt(var)


def detect(path: Path | str, bbox=INDIA_BBOX) -> pd.DataFrame:
    """Fire candidates in one scan -> DataFrame(latitude, longitude, brightness (MIR K), tir1, dt, frp, confidence,
    daynight, acq_datetime, pixel_km2, satellite)."""
    import h5py

    with h5py.File(path, "r") as f:
        start = _txt(f.attrs["Acquisition_Start_Time"])          # e.g. 20-SEP-2026T09:15:44
        sat = _txt(f.attrs["Satellite_Name"])
        c_mir, c_t1 = f["IMG_MIR"][0], f["IMG_TIR1"][0]
        lut_t, lut_1 = f["IMG_MIR_TEMP"][:], f["IMG_TIR1_TEMP"][:]
        lut_rad = f["IMG_MIR_RADIANCE"][:]
        sun = f["Sun_Elevation"][0].astype(np.float32) / 100.0 if f["Sun_Elevation"].dtype.kind == "i" else None
        lat, lon = _lonlat_grids(f)
        valid0 = (c_mir > 0) & (c_t1 > 0) & (lut_1[np.clip(c_t1, 0, 1023)] > CLOUD_TIR1_K)
        try:
            sy, sx, gain = estimate_shift(f, lut_1[np.clip(c_t1, 0, 1023)].astype(np.float32), valid0)
        except Exception as exc:  # noqa: BLE001 - never lose a scan because registration failed
            logger.warning("[insat] registration failed (%s) - using nominal geolocation", exc)
            sy, sx, gain = 0, 0, 1.0

    when = datetime.strptime(start, "%d-%b-%YT%H:%M:%S").replace(tzinfo=timezone.utc)
    mir = lut_t[np.clip(c_mir, 0, 1023)].astype(np.float32)
    t1 = lut_1[np.clip(c_t1, 0, 1023)].astype(np.float32)
    rad = lut_rad[np.clip(c_mir, 0, 1023)].astype(np.float32)       # mW cm-2 sr-1 um-1
    dt = mir - t1

    inbox = (lat >= bbox[0]) & (lat <= bbox[2]) & (lon >= bbox[1]) & (lon <= bbox[3])
    valid = (c_mir > 0) & (c_t1 > 0) & (t1 > CLOUD_TIR1_K) & np.isfinite(mir) & (mir > 200)
    # rough day/night per pixel: the 3.9 um channel is contaminated by sunlight when the sun is up
    is_day = (sun > 0) if sun is not None else np.ones_like(mir, bool)

    out = []
    for day, prm in ((True, DAY), (False, NIGHT)):
        sel = valid & (is_day == day)
        loose = sel & (mir > prm.mir_min) & (dt > prm.dt_floor)          # keep likely fires out of the background
        bgmask = sel & ~loose
        m_mu, m_sd = _box_mean(mir, bgmask, BG_HALF)
        d_mu, d_sd = _box_mean(dt, bgmask, BG_HALF)
        r_mu, _ = _box_mean(rad, bgmask, BG_HALF)
        cand = (sel & inbox & (mir > prm.mir_min)
                & (mir - m_mu > np.maximum(prm.k_sigma * m_sd, prm.mir_floor))
                & (dt > prm.dt_abs_min)
                & (dt - d_mu > np.maximum(prm.k_sigma * d_sd, prm.dt_floor)))
        ii, jj = np.nonzero(cand)
        if not len(ii):
            continue
        la = lat[np.clip(ii - sy, 0, lat.shape[0] - 1), np.clip(jj - sx, 0, lat.shape[1] - 1)]
        lo = lon[np.clip(ii - sy, 0, lat.shape[0] - 1), np.clip(jj - sx, 0, lat.shape[1] - 1)]
        edge = 4.0014 * np.cos(np.radians(la)) / np.cos(np.radians(17.75))       # true pixel edge, km
        area = (edge * 1000.0) ** 2
        d_rad = np.maximum(rad[ii, jj] - r_mu[ii, jj], 0.0) * 10.0                 # -> W m-2 sr-1 um-1
        frp = area * SIGMA_SB / A_WOOSTER * d_rad / 1e6                           # MW
        z = np.minimum((mir[ii, jj] - m_mu[ii, jj]) / np.maximum(m_sd[ii, jj], 1.0), 12.0)
        conf = np.clip(40 + 5 * z + (15 if day is False else 0) + np.where(mir[ii, jj] >= 336, 15, 0), 0, 99)
        out.append(pd.DataFrame({
            "latitude": la.round(4), "longitude": lo.round(4), "brightness": mir[ii, jj].round(1),
            "tir1": t1[ii, jj].round(1), "dt": dt[ii, jj].round(1), "frp": frp.round(1), "confidence": conf.round(0),
            "daynight": "D" if day else "N", "pixel_km2": (edge ** 2).round(1),
        }))
    df = pd.concat(out, ignore_index=True) if out else pd.DataFrame(
        columns=["latitude", "longitude", "brightness", "tir1", "dt", "frp", "confidence", "daynight", "pixel_km2"])
    df["acq_datetime"] = when
    df.attrs["shift_px"] = (sy, sx)
    df["satellite"] = sat
    logger.info("[insat] %s: %d candidates (registration shift %+d rows, %+d cols, coast contrast x%.2f)", Path(path).name, len(df), sy, sx, gain)
    return df
