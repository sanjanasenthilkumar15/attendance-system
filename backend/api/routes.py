"""
FastAPI Route Handlers
-----------------------
Endpoints:
  GET  /health          — Health check
  GET  /hotspots        — Classified hotspots as GeoJSON (filterable)
  GET  /facilities      — Industrial facilities as GeoJSON
  GET  /alerts          — High-severity events
  GET  /stats           — Summary KPIs
  POST /ingest          — Trigger fresh FIRMS + OSM data pull
  POST /ingest/demo     — Load demo seed data
"""
import logging
import os
from typing import Optional

import requests
from fastapi import APIRouter, Body, HTTPException, Query, BackgroundTasks
from fastapi.responses import JSONResponse

from common.cache import JsonCache
from config import settings
from db.database import (
    get_hotspots, get_facilities, get_facilities_merged, get_stats,
    insert_hotspots, insert_facilities, clear_hotspots,
    get_connection,
)

logger = logging.getLogger(__name__)

_CLASSES = ("Industrial Fire", "Gas Flare", "Mining Thermal Activity", "Agricultural Burn", "Wildfire",
            "Unclassified Thermal Anomaly")
router = APIRouter()
_GEOCODE_CACHE = JsonCache(settings.cache_dir / "geocode.json", default_ttl=30 * 24 * 3600)


# ── Health ────────────────────────────────────────────────────────────────────

@router.get("/health")
def health_check():
    from config import settings

    return {
        "status": "ok",
        "service": "Industrial Fire Detection API",
        "config": settings.summary(),
    }


@router.get("/health/sources")
def source_health():
    """Per-source ingestion health — powers the live Data Source Status panel."""
    from db.database import get_source_status

    rows = get_source_status()
    return {"sources": rows, "count": len(rows)}


@router.get("/geocode/reverse")
def reverse_geocode(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)):
    """Return a human-readable place for a selected detection point."""
    key = f"{lat:.3f},{lon:.3f}"
    cached = _GEOCODE_CACHE.get(key)
    if cached is not None:
        return cached

    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={"lat": lat, "lon": lon, "format": "jsonv2", "zoom": 14},
            headers={"User-Agent": "IndustrialFireMonitor/1.0"},
            timeout=settings.external_timeout,
        )
        response.raise_for_status()
        address = response.json().get("address", {})
    except Exception as exc:  # noqa: BLE001
        logger.warning("[geocode] reverse lookup failed (%.5f,%.5f): %s", lat, lon, exc)
        return {"label": None, "address": None}

    locality = (
        address.get("village") or address.get("town") or address.get("city")
        or address.get("municipality") or address.get("county")
    )
    district = address.get("state_district") or address.get("district")
    state = address.get("state")
    parts = [part for part in (locality, district, state) if part and part not in (locality,)]
    label = ", ".join([part for part in (locality, *parts) if part]) or response.json().get("display_name")
    result = {"label": label, "address": address}
    _GEOCODE_CACHE.set(key, result)
    return result


# ── Hotspots ──────────────────────────────────────────────────────────────────

@router.get("/hotspots")
def get_hotspots_geojson(
    classification: Optional[str] = Query(None, description="Filter by classification"),
    severity: Optional[str] = Query(None, description="Low | Medium | High"),
    date_from: Optional[str] = Query(None, description="YYYY-MM-DD"),
    date_to: Optional[str] = Query(None, description="YYYY-MM-DD"),
    source: Optional[str] = Query(None, description="live | demo"),
    limit: int = Query(2000, ge=1, le=10000),
):
    """Return classified hotspots as GeoJSON FeatureCollection."""
    rows = get_hotspots(
        classification=classification,
        severity=severity,
        date_from=date_from,
        date_to=date_to,
        source=source,
        limit=limit,
    )

    from db.database import get_feedback_map

    fb = get_feedback_map()
    features = []
    for r in rows:
        r["feedback"] = (fb.get(r["id"]) or {}).get("verdict")
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [r["longitude"], r["latitude"]],
            },
            "properties": {
                "id": r["id"],
                "brightness": r["brightness"],
                "frp": r["frp"],
                "confidence": r["confidence"],
                "acq_date": r["acq_date"],
                "acq_time": r["acq_time"],
                "satellite": r["satellite"],
                "instrument": r["instrument"],
                "classification": r["classification"],
                "confidence_score": r["confidence_score"],
                "tentative": bool(r.get("tentative")),
                "risk_score": r["risk_score"],
                "severity": r["severity"],
                "nearest_facility_name": r["nearest_facility_name"],
                "nearest_facility_type": r.get("nearest_facility_type"),
                "nearest_facility_dist_km": r["nearest_facility_dist_km"],
                "is_persistent": bool(r["is_persistent"]),
                "source": r["source"],
                "land_cover": r["land_cover"],
                "wind_speed_ms": r["wind_speed_ms"],
                "wind_direction_deg": r.get("wind_direction_deg"),
                "frp_trend": r["frp_trend"],
                "cluster_id": r["cluster_id"],
                "explanation": r["explanation"],
                "explanation_source": r["explanation_source"],
                "model_version": r["model_version"],
                "image_path": r["image_path"],
                "image_source": r.get("image_source"),
                "feedback": r["feedback"],
                "alert_level": _alert(r)["level"],
                "alert_reason": _alert(r)["reason"],
                "baseline_status": r.get("baseline_status"),
                "baseline_note": r.get("baseline_note"),
                "image_date": r.get("image_date"),
                "vision_agrees": (
                    None if r["vision_agrees"] is None else bool(r["vision_agrees"])
                ),
                "vision_suggested_class": r["vision_suggested_class"],
                "vision_note": r["vision_note"],
            },
        })

    return {
        "type": "FeatureCollection",
        "features": features,
        "count": len(features),
    }


# ── Facilities ────────────────────────────────────────────────────────────────

@router.get("/facilities")
def get_facilities_geojson():
    """Return industrial facility locations as GeoJSON FeatureCollection."""
    rows = get_facilities_merged()  # merged GEM + OGIM + OSM table; OSM-only if it isn't built

    features = []
    for r in rows:
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [r["longitude"], r["latitude"]],
            },
            "properties": {
                "id": r["facility_id"],
                "name": r["name"],
                "facility_type": r["facility_type"],
                "osm_id": r.get("source_id"),  # kept for older clients
                "source": r.get("source"),
                "sources": r.get("sources"),
                "is_flaring_site": bool(r.get("is_flaring_site")),
                "capacity_mw": r.get("capacity_mw"),
                "state": r.get("state"),
            },
        })

    return {
        "type": "FeatureCollection",
        "features": features,
        "count": len(features),
    }


# ── Hazard ────────────────────────────────────────────────────────────────────

@router.get("/hazard")
def site_hazard_zone(hotspot_id: int = Query(..., ge=0)):
    """Downwind screening zone for the site (cluster) a detection belongs to.

    Computed once per site *episode* (a continuous run of the site's detections, gaps <= 72 h) from the
    hourly wind at the time of the episode's latest detection, so every detection of that burn returns the
    same zone (see enrichment/hazard.py)."""
    from db.database import get_hazard_context
    from enrichment.hazard import parse_when, site_hazard

    ctx = get_hazard_context(hotspot_id)
    if not ctx:
        raise HTTPException(status_code=404, detail="hotspot not found")
    zone = site_hazard(ctx["lat"], ctx["lon"], parse_when(ctx["acq_date"], ctx["acq_time"]), ctx["severity"])
    zone.update(scope=ctx["scope"], cluster_id=ctx["cluster_id"], n_detections=ctx["n_detections"],
                episode=ctx.get("episode"))
    return zone


@router.get("/evidence")
def evidence():
    """Everything the 'How accurate are we?' page shows: measured validation numbers, limits, data sources."""
    from api.evidence import build

    return build()


@router.get("/case_studies")
def case_studies():
    """Real incidents replayed through the current system (see scripts/build_case_studies.py)."""
    from api.evidence import case_studies as load

    return load()


@router.get("/feedback")
def feedback_summary():
    """Operator verdicts on detections: totals and per-class agreement."""
    from db.database import get_feedback_summary

    return get_feedback_summary()


@router.post("/feedback")
def post_feedback(payload: dict = Body(...)):
    """{hotspot_id, verdict: confirmed | false_alarm | wrong_class, correct_class?, note?}. A verdict replaces the
    previous one for that detection; send verdict "clear" to remove it."""
    from db.database import VERDICTS, delete_feedback, set_feedback

    try:
        hid = int(payload.get("hotspot_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="hotspot_id required")
    verdict = payload.get("verdict")
    if verdict == "clear":
        delete_feedback(hid)
        return {"hotspot_id": hid, "verdict": None}
    if verdict not in VERDICTS:
        raise HTTPException(status_code=422, detail=f"verdict must be one of {list(VERDICTS)} or 'clear'")
    if verdict == "wrong_class" and payload.get("correct_class") not in _CLASSES:
        raise HTTPException(status_code=422, detail=f"correct_class must be one of {list(_CLASSES)}")
    row = set_feedback(hid, verdict, payload.get("correct_class"), payload.get("note"))
    if row is None:
        raise HTTPException(status_code=404, detail="hotspot not found")
    return row


@router.get("/feedback/export.csv")
def feedback_export():
    """Labelled detections for retraining / audit."""
    import csv
    import io

    from fastapi.responses import Response

    from db.database import get_feedback_map

    buf = io.StringIO()
    cols = ["hotspot_id", "latitude", "longitude", "acq_date", "classification", "nearest_facility_name",
            "verdict", "correct_class", "note", "created_at"]
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    w.writerows(get_feedback_map().values())
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=feedback_labels.csv"})


@router.get("/frp_series")
def frp_series(hotspot_id: int = Query(..., ge=0), hours: int = Query(36, ge=1, le=168)):
    """FRP through time at the detection's location (INSAT 30-minute scans plus FIRMS passes)."""
    from db.database import get_frp_series

    out = get_frp_series(hotspot_id, hours=hours)
    if out is None:
        raise HTTPException(status_code=404, detail="hotspot not found")
    return out


# ── Recommendations ───────────────────────────────────────────────────────────

@router.get("/recommendation")
def recommendation(hotspot_id: int = Query(..., ge=0)):
    """Prioritised response actions for one detection (rule-based; uses the site's downwind hazard zone)."""
    from db.database import get_hazard_context, get_hotspot
    from enrichment.hazard import parse_when, site_hazard
    from risk.recommendations import recommend

    row = get_hotspot(hotspot_id)
    if not row:
        raise HTTPException(status_code=404, detail="hotspot not found")
    zone = None
    try:
        ctx = get_hazard_context(hotspot_id)
        if ctx:
            zone = site_hazard(ctx["lat"], ctx["lon"], parse_when(ctx["acq_date"], ctx["acq_time"]), ctx["severity"])
    except Exception as exc:  # noqa: BLE001 - recommendations must not depend on the weather API
        logger.warning("[recommendation] hazard unavailable for %s: %s", hotspot_id, exc)
    rec = recommend(row, zone)
    rec["hotspot_id"] = hotspot_id
    rec["hazard_used"] = bool(zone and zone.get("available"))
    return rec


# ── Clusters ──────────────────────────────────────────────────────────────────

@router.get("/clusters")
def get_clusters_list(limit: int = Query(1000, ge=1, le=5000)):
    """Persistent thermal clusters with FRP trend."""
    from db.database import get_clusters

    rows = get_clusters(limit=limit)
    return {"clusters": rows, "count": len(rows)}


# ── Alerts ────────────────────────────────────────────────────────────────────

def _alert(r: dict) -> dict:
    from risk.alerting import alert_info

    return alert_info(r)


def _alert_advice(r: dict) -> dict:
    from risk.recommendations import recommend

    rec = recommend(r)
    return {"priority": rec["priority"], "headline": rec["headline"],
            "first_action": rec["actions"][0] if rec["actions"] else None}


@router.get("/alerts")
def get_alerts(limit: int = Query(50, ge=1, le=500)):
    """Events that deserve attention, most urgent first (see risk/alerting.py for the rules)."""
    from risk.alerting import alert_info

    from db.database import get_feedback_map

    fb = get_feedback_map()
    alerts = []
    for r in get_hotspots(limit=5000):
        r["feedback"] = (fb.get(r["id"]) or {}).get("verdict")
        a = alert_info(r)
        if not a["level"]:
            continue
        alerts.append({
            "id": r["id"], "latitude": r["latitude"], "longitude": r["longitude"],
            "classification": r["classification"], "confidence_score": r["confidence_score"],
            "risk_score": r["risk_score"], "severity": r["severity"], "frp": r["frp"],
            "acq_date": r["acq_date"], "acq_time": r["acq_time"],
            "nearest_facility": r["nearest_facility_name"], "nearest_facility_dist_km": r["nearest_facility_dist_km"],
            "is_persistent": bool(r["is_persistent"]), "source": r["source"],
            "alert_level": a["level"], "alert_reason": a["reason"], **_alert_advice(r),
        })
    alerts.sort(key=lambda x: (x["alert_level"] != "critical", -x["risk_score"]))
    return {"alerts": alerts[:limit], "count": len(alerts)}


# ── Stats ─────────────────────────────────────────────────────────────────────

@router.get("/stats")
def get_summary_stats():
    """Return summary KPI statistics."""
    stats = get_stats()
    return stats


# ── Reports ───────────────────────────────────────────────────────────────────

@router.get("/report/summary")
def report_summary():
    """Aggregates for the in-app Report panel."""
    from config import settings
    from db.database import get_active_hotspots

    active = get_active_hotspots(days=settings.active_window_days, limit=8000)
    sev = {"High": 0, "Medium": 0, "Low": 0}
    cls: dict = {}
    for r in active:
        s = r.get("severity") or "Low"
        sev[s] = sev.get(s, 0) + 1
        c = r.get("classification") or "Unclassified Thermal Anomaly"
        cls[c] = cls.get(c, 0) + 1
    return {"stats": get_stats(), "severity": sev, "classification": cls,
            "window_days": settings.active_window_days}


@router.get("/report.pdf")
def report_pdf():
    """Downloadable situational report."""
    from fastapi.responses import Response
    from reports.pdf_generator import build_report_pdf

    return Response(
        content=build_report_pdf(),
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="fire-monitor-report.pdf"'
        },
    )


# ── Pyro assistant ────────────────────────────────────────────────────────────

@router.post("/ask")
def ask_pyro(payload: dict = Body(...)):
    """Data-grounded Q&A over the current monitoring picture."""
    from llm.pyro import answer

    question = (payload.get("question") or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question is required")
    history = payload.get("history") or []
    return answer(question, history)


# ── Ingest ────────────────────────────────────────────────────────────────────

@router.post("/ingest")
def trigger_ingest(background_tasks: BackgroundTasks, days: int = Query(3, ge=1, le=10)):
    """Kick off a fresh LIVE ingestion run in the background."""
    from pipeline.run import run_pipeline

    background_tasks.add_task(run_pipeline, days, False, False)
    return {"status": "ingestion_started", "days": days, "mode": "live"}


@router.post("/ingest/demo")
def trigger_demo_ingest(background_tasks: BackgroundTasks):
    """Load the demo seed data (offline-safe)."""
    from pipeline.run import run_pipeline

    background_tasks.add_task(run_pipeline, None, True, False)
    return {"status": "demo_ingestion_started"}


# Back-compat alias (older imports / tests).
def _run_ingestion_pipeline(days: int = 3, demo_mode: bool = False):
    from pipeline.run import run_pipeline

    return run_pipeline(days=days, demo=demo_mode)
