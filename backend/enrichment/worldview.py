"""
NASA Worldview true-colour snapshots
------------------------------------
Same-day imagery of the place of a detection (VIIRS 375 m, MODIS 250 m fallback), free and keyless, available a few
hours after the pass. It replaces Sentinel-2 for live verification: Sentinel-2 revisits every ~5 days (often 10+ with
cloud), so its picture rarely shows the day of the fire. At 250-375 m this imagery cannot show a fire, but it does show
what a big one leaves: a smoke plume, a fresh burn scar, and - just as useful - that the site is under cloud.

Snapshots are cached in backend/static/images/ (served at /static/images/) with the date and sensor in the file name.
Every failure returns {"ok": False}.
"""
from __future__ import annotations

import io
import logging
from datetime import datetime, timedelta

from common.http import CircuitBreaker, get_session
from config import settings

logger = logging.getLogger(__name__)

URL = "https://wvs.earthdata.nasa.gov/api/v1/snapshot"
LAYERS = [
    ("VIIRS_SNPP_CorrectedReflectance_TrueColor", "VIIRS", "375 m"),
    ("MODIS_Terra_CorrectedReflectance_TrueColor", "MODIS Terra", "250 m"),
    ("MODIS_Aqua_CorrectedReflectance_TrueColor", "MODIS Aqua", "250 m"),
]
PAD_DEG = 0.2                 # ~22 km each side: room to see a plume drift away from the site
SIZE = 448
_breaker = CircuitBreaker("worldview", fail_threshold=3, reset_after=300.0)


def available() -> bool:
    return not settings.offline_mode and _breaker.state != "open"


def status() -> dict:
    return {"breaker": _breaker.state}


def _usable(jpg: bytes) -> bool:
    """A missing swath / not-yet-processed day comes back as an (almost) black or empty tile."""
    try:
        from PIL import Image

        im = Image.open(io.BytesIO(jpg)).convert("L").resize((48, 48))
        px = list(im.getdata())
        return sum(1 for p in px if p > 12) / len(px) > 0.35
    except Exception:  # noqa: BLE001
        return len(jpg) > 4000


def _mark(jpg: bytes, label: str) -> bytes:
    """Crosshair ring at the detection and a caption with sensor / date."""
    from PIL import Image, ImageDraw

    im = Image.open(io.BytesIO(jpg)).convert("RGB")
    d = ImageDraw.Draw(im)
    c, r = im.width // 2, 16
    for w, col in ((3, (0, 0, 0)), (1, (255, 214, 10))):
        d.ellipse([c - r, c - r, c + r, c + r], outline=col, width=w)
    d.rectangle([0, im.height - 16, im.width, im.height], fill=(0, 0, 0))
    d.text((5, im.height - 14), label, fill=(235, 235, 235))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


def get_scene(lat: float, lon: float, acq_date: str, allow_previous_day: bool = True) -> dict:
    """Snapshot of the detection's day. Returns {ok, path, bytes, date, sensor, resolution, cached}."""
    day0 = datetime.strptime(str(acq_date)[:10], "%Y-%m-%d")
    days = [day0] + ([day0 - timedelta(days=1)] if allow_previous_day else [])
    settings.images_dir.mkdir(parents=True, exist_ok=True)
    for day in days:
        ds = day.strftime("%Y-%m-%d")
        names = {layer: f"wv_{layer.split('_')[0]}{layer.split('_')[1]}_{lat:.3f}_{lon:.3f}_{ds}.jpg" for layer, _, _ in LAYERS}
        for layer, sensor, res in LAYERS:            # anything already on disk for this day wins, whichever sensor
            fpath = settings.images_dir / names[layer]
            if fpath.exists():
                return {"ok": True, "bytes": fpath.read_bytes(), "cached": True,
                        "path": f"/static/images/{names[layer]}", "date": ds, "sensor": sensor, "resolution": res}
        for layer, sensor, res in LAYERS:
            fname = names[layer]
            fpath = settings.images_dir / fname
            info = {"path": f"/static/images/{fname}", "date": ds, "sensor": sensor, "resolution": res}
            if not available() or not _breaker.allow():
                return {"ok": False}
            try:
                r = get_session().get(URL, params={
                    "REQUEST": "GetSnapshot", "LAYERS": layer, "CRS": "EPSG:4326", "TIME": ds, "FORMAT": "image/jpeg",
                    "BBOX": f"{lat - PAD_DEG},{lon - PAD_DEG},{lat + PAD_DEG},{lon + PAD_DEG}",
                    "WIDTH": SIZE, "HEIGHT": SIZE}, timeout=settings.external_timeout + 20)
                r.raise_for_status()
                _breaker.record_success()
            except Exception as e:  # noqa: BLE001
                _breaker.record_failure(e)
                logger.warning("[worldview] %s %s: %s", layer, ds, e)
                continue
            if not _usable(r.content):
                continue                              # this sensor did not cover the site that day - try the next
            marked = _mark(r.content, f"{sensor} true colour  {ds}  ({res})")
            fpath.write_bytes(marked)
            return {"ok": True, "bytes": marked, "cached": False, **info}
    return {"ok": False}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print({k: v for k, v in get_scene(21.10, 72.65, datetime.utcnow().strftime("%Y-%m-%d")).items() if k != "bytes"})
