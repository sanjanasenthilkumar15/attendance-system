"""
Satellite-image cross-check
--------------------------
Does the visible scene support the model's classification?

Pre-captured screenshots live in backend/static/images/<slug>.png, one per
known site (the list handed to the operator). Each image is matched to the
nearest hotspot in the batch (<= MATCH_KM) and sent to Gemini Vision together
with the thermal facts; Gemini returns agree/disagree + a suggested class.

Everything degrades gracefully: no image -> skipped; Gemini down -> agrees=None.
"""
from __future__ import annotations

import logging
import math
from pathlib import Path

from config import settings
from llm.gemini_client import generate_with_image, parse_json

logger = logging.getLogger(__name__)

MATCH_KM = 3.0

VALID_CLASSES = {
    "Industrial Fire", "Gas Flare", "Agricultural Burn", "Wildfire",
    "Mining Thermal Activity", "Unclassified Thermal Anomaly",
}

# filename slug -> (lat, lon). Must match the filenames given to the operator.
IMAGE_SITES: dict[str, tuple[float, float]] = {
    "jamnagar_refinery": (22.3511, 70.0634),
    "hazira_lng": (21.1077, 72.6308),
    "rourkela_steel": (22.2270, 84.8555),
    "bokaro_steel": (23.6693, 86.1511),
    "nalco_angul": (20.8400, 85.0970),
    "vedanta_jharsuguda": (21.8544, 84.0066),
    "paradip_refinery": (20.3167, 86.6125),
    "vizag_steel": (17.6868, 83.2185),
    "bhilai_steel": (21.1938, 81.3509),
    "korba_power": (22.3450, 82.7000),
    "tata_steel_jamshedpur": (22.8046, 86.2029),
    "dhanbad_coal": (23.7957, 86.4304),
    "cropland_up": (25.1000, 82.5000),
    "cropland_mp": (24.2000, 78.8000),
}

_EXTS = (".png", ".jpg", ".jpeg", ".webp")

_PROMPT = (
    "This image shows the ground at the location of a satellite thermal "
    "detection. A model classified the detection as '{cls}'. Thermal facts: "
    "FRP {frp} MW, brightness {bt} K, {dist} km from '{fac}', land cover {lc}, "
    "persistent={persist}. Judging ONLY from what is visible, is the scene "
    "consistent with that classification? Respond as JSON only: "
    '{{"agrees": true or false, "suggested_class": one of '
    '["Industrial Fire","Gas Flare","Agricultural Burn","Wildfire",'
    '"Mining Thermal Activity","Unclassified Thermal Anomaly"], '
    '"note": "max 25 words"}}'
)


_WV_PROMPT = (
    "This is a {sensor} true-colour satellite image ({res} per pixel, ~44 km wide, taken on {date}) centred on the "
    "yellow ring, where a thermal sensor detected heat ({cls}, FRP {frp} MW). At this resolution a fire itself is NOT "
    "visible; look only for a smoke plume rising from or drifting away from the ring, a dark burn scar, and cloud "
    "cover. Respond as JSON only: "
    '{{"smoke_visible": true or false, "burn_scar_visible": true or false, "cloud_covered": true or false, '
    '"note": "max 20 words on what you see"}}'
)


def _haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    (la1, lo1), (la2, lo2) = a, b
    r = 6371.0088
    p1, p2 = math.radians(la1), math.radians(la2)
    dp, dl = math.radians(la2 - la1), math.radians(lo2 - lo1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def discover_images() -> dict[str, Path]:
    d = settings.images_dir
    if not d.exists():
        return {}
    found: dict[str, Path] = {}
    for slug in IMAGE_SITES:
        for ext in _EXTS:
            p = d / f"{slug}{ext}"
            if p.exists():
                found[slug] = p
                break
    return found


def match_images_to_rows(rows: list[dict]) -> dict[int, tuple[str, Path]]:
    """row-index -> (slug, path) for the closest hotspot to each available image."""
    out: dict[int, tuple[str, Path]] = {}
    for slug, path in discover_images().items():
        site = IMAGE_SITES[slug]
        best_i, best_d = None, MATCH_KM
        for i, r in enumerate(rows):
            try:
                d = _haversine_km(site, (float(r["latitude"]), float(r["longitude"])))
            except (TypeError, ValueError, KeyError):
                continue
            if d < best_d:
                best_i, best_d = i, d
        if best_i is not None:
            out[best_i] = (slug, path)
    return out


def cross_check_worldview(row: dict, scene: dict) -> dict:
    """Same-day 250-375 m imagery. It cannot confirm or refute a class, only evidence of burning, so this never
    reports a disagreement: `agrees` is True when a plume / burn scar is seen, otherwise None (unknown)."""
    prompt = _WV_PROMPT.format(sensor=scene["sensor"], res=scene["resolution"], date=scene["date"],
                               cls=row.get("classification"), frp=row.get("frp"))
    data = parse_json(generate_with_image(prompt, scene["bytes"], mime_type="image/jpeg", json_out=True))
    if isinstance(data, list):                      # the model sometimes wraps the object in an array
        data = data[0] if data and isinstance(data[0], dict) else None
    base = {"suggested_class": None, "image_path": scene["path"], "image_source": f"{scene['sensor']} {scene['resolution']}",
            "image_date": scene["date"]}
    if not data:
        return {**base, "agrees": None, "note": "same-day image attached; automatic reading unavailable", "source": "fallback"}
    smoke, scar, cloud = (bool(data.get(k)) for k in ("smoke_visible", "burn_scar_visible", "cloud_covered"))
    evidence = "Smoke plume visible. " if smoke else "Burn scar visible. " if scar else "Site under cloud. " if cloud else "No plume or scar visible (normal for small fires at this resolution). "
    return {**base, "agrees": True if (smoke or scar) else None, "source": "gemini",
            "note": (evidence + str(data.get("note", ""))).strip()[:220], "smoke_visible": smoke, "cloud_covered": cloud}


def cross_check(row: dict, image: "bytes | Path", image_rel: str | None = None) -> dict:
    """`image` may be raw bytes (e.g. a Sentinel Hub chip) or a file path."""
    if isinstance(image, (bytes, bytearray)):
        img = bytes(image)
        rel = image_rel or "/static/images/scene.png"
        mime = "image/png"
    else:
        rel = image_rel or f"/static/images/{Path(image).name}"
        try:
            img = Path(image).read_bytes()
        except Exception as e:  # noqa: BLE001
            return {"agrees": None, "suggested_class": None,
                    "note": f"image unreadable: {e}", "source": "error",
                    "image_path": None}
        mime = "image/png" if str(image).lower().endswith(".png") else "image/jpeg"

    prompt = _PROMPT.format(
        cls=row.get("classification"),
        frp=row.get("frp"),
        bt=row.get("brightness"),
        dist=row.get("nearest_facility_dist_km"),
        fac=row.get("nearest_facility_name"),
        lc=row.get("land_cover"),
        persist="yes" if row.get("is_persistent") else "no",
    )
    data = parse_json(generate_with_image(prompt, img, mime_type=mime, json_out=True))
    if not data:
        return {"agrees": None, "suggested_class": None,
                "note": "vision check unavailable", "source": "fallback",
                "image_path": rel}

    sc = data.get("suggested_class")
    if sc not in VALID_CLASSES:
        sc = None
    agrees = data.get("agrees")
    return {
        "agrees": bool(agrees) if isinstance(agrees, bool) else None,
        "suggested_class": sc,
        "note": str(data.get("note", ""))[:200],
        "source": "gemini",
        "image_path": rel,
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    imgs = discover_images()
    print(f"{len(imgs)} screenshots present in {settings.images_dir}:")
    for slug, p in imgs.items():
        print(f"  {slug:26s} {p.name}")
    if not imgs:
        print("  (none yet — drop <slug>.png files there; slugs above)")
