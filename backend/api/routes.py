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

from fastapi import APIRouter, HTTPException, Query, BackgroundTasks
from fastapi.responses import JSONResponse

from db.database import (
    get_hotspots, get_facilities, get_stats,
    insert_hotspots, insert_facilities, clear_hotspots,
    get_connection,
)

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Health ────────────────────────────────────────────────────────────────────

@router.get("/health")
def health_check():
    return {"status": "ok", "service": "Industrial Fire Detection API"}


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

    features = []
    for r in rows:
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
                "risk_score": r["risk_score"],
                "severity": r["severity"],
                "nearest_facility_name": r["nearest_facility_name"],
                "nearest_facility_dist_km": r["nearest_facility_dist_km"],
                "is_persistent": bool(r["is_persistent"]),
                "source": r["source"],
                "land_cover": r["land_cover"],
                "wind_speed_ms": r["wind_speed_ms"],
                "frp_trend": r["frp_trend"],
                "cluster_id": r["cluster_id"],
                "explanation": r["explanation"],
                "explanation_source": r["explanation_source"],
                "model_version": r["model_version"],
                "image_path": r["image_path"],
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
    rows = get_facilities()

    features = []
    for r in rows:
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [r["longitude"], r["latitude"]],
            },
            "properties": {
                "id": r["id"],
                "name": r["name"],
                "facility_type": r["facility_type"],
                "osm_id": r["osm_id"],
            },
        })

    return {
        "type": "FeatureCollection",
        "features": features,
        "count": len(features),
    }


# ── Clusters ──────────────────────────────────────────────────────────────────

@router.get("/clusters")
def get_clusters_list(limit: int = Query(1000, ge=1, le=5000)):
    """Persistent thermal clusters with FRP trend."""
    from db.database import get_clusters

    rows = get_clusters(limit=limit)
    return {"clusters": rows, "count": len(rows)}


# ── Alerts ────────────────────────────────────────────────────────────────────

@router.get("/alerts")
def get_alerts(limit: int = Query(50, ge=1, le=500)):
    """Return high-risk events sorted by risk score descending."""
    rows = get_hotspots(severity="High", limit=limit)

    alerts = []
    for r in rows:
        alerts.append({
            "id": r["id"],
            "latitude": r["latitude"],
            "longitude": r["longitude"],
            "classification": r["classification"],
            "confidence_score": r["confidence_score"],
            "risk_score": r["risk_score"],
            "severity": r["severity"],
            "frp": r["frp"],
            "acq_date": r["acq_date"],
            "acq_time": r["acq_time"],
            "nearest_facility": r["nearest_facility_name"],
            "nearest_facility_dist_km": r["nearest_facility_dist_km"],
            "is_persistent": bool(r["is_persistent"]),
            "source": r["source"],
        })

    # Also include Medium severity as warnings if less than 10 High alerts
    if len(alerts) < 10:
        medium_rows = get_hotspots(severity="Medium", limit=limit - len(alerts))
        for r in medium_rows:
            alerts.append({
                "id": r["id"],
                "latitude": r["latitude"],
                "longitude": r["longitude"],
                "classification": r["classification"],
                "confidence_score": r["confidence_score"],
                "risk_score": r["risk_score"],
                "severity": r["severity"],
                "frp": r["frp"],
                "acq_date": r["acq_date"],
                "acq_time": r["acq_time"],
                "nearest_facility": r["nearest_facility_name"],
                "nearest_facility_dist_km": r["nearest_facility_dist_km"],
                "is_persistent": bool(r["is_persistent"]),
                "source": r["source"],
            })

    alerts.sort(key=lambda x: x["risk_score"], reverse=True)
    return {"alerts": alerts, "count": len(alerts)}


# ── Stats ─────────────────────────────────────────────────────────────────────

@router.get("/stats")
def get_summary_stats():
    """Return summary KPI statistics."""
    stats = get_stats()
    return stats


# ── Ingest ────────────────────────────────────────────────────────────────────

@router.post("/ingest")
def trigger_ingest(background_tasks: BackgroundTasks, days: int = Query(3, ge=1, le=10)):
    """Trigger a fresh FIRMS + OSM data ingestion pipeline in the background."""
    background_tasks.add_task(_run_ingestion_pipeline, days=days, demo_mode=False)
    return {"status": "ingestion_started", "days": days, "mode": "live"}


@router.post("/ingest/demo")
def trigger_demo_ingest(background_tasks: BackgroundTasks):
    """Load demo seed data into the database."""
    background_tasks.add_task(_run_ingestion_pipeline, days=3, demo_mode=True)
    return {"status": "demo_ingestion_started"}


def _run_ingestion_pipeline(days: int = 3, demo_mode: bool = False):
    """Full ingestion pipeline: fetch → classify → risk → persist."""
    import pandas as pd
    from ingestion.firms_client import fetch_multi_source
    from ingestion.osm_client import fetch_osm_facilities
    from ingestion.seed_demo_data import load_demo_hotspots
    from classification.classify import classify_hotspots
    from risk.clustering import assign_clusters
    from risk.risk_score import compute_risk_scores
    from db.database import get_hotspot_history, upsert_clusters

    print(f"\n{'='*50}")
    print(f"[Pipeline] Starting {'DEMO' if demo_mode else 'LIVE'} ingestion...")

    # 1. Fetch facilities (always needed for classification)
    facilities_df = fetch_osm_facilities()
    if not facilities_df.empty:
        fac_records = facilities_df.to_dict("records")
        insert_facilities(fac_records)
        print(f"[Pipeline] Facilities stored: {len(fac_records)}")

    # 2. Fetch hotspots
    if demo_mode:
        hotspots_df = load_demo_hotspots()
        source_label = "demo"
        clear_hotspots("demo")
    else:
        try:
            hotspots_df = fetch_multi_source(days=days)
            source_label = "live"
            clear_hotspots("live")
        except Exception as e:
            print(f"[Pipeline] Live fetch failed ({e}), falling back to demo data.")
            hotspots_df = load_demo_hotspots()
            source_label = "demo"
            clear_hotspots("demo")

    if hotspots_df.empty:
        print("[Pipeline] No hotspots to process.")
        return

    hotspots_df["source"] = source_label

    # 3. Classify
    facilities_for_classify = get_facilities()
    fac_df = pd.DataFrame(facilities_for_classify) if facilities_for_classify else pd.DataFrame()
    classified_df = classify_hotspots(hotspots_df, fac_df)
    print(f"[Pipeline] Classified {len(classified_df)} hotspots.")

    # 4. Spatial clustering + persistence + FRP trend
    hist_rows = get_hotspot_history()
    hist_df = pd.DataFrame(hist_rows) if hist_rows else None
    tracked_df, cluster_records = assign_clusters(classified_df, hist_df)
    upsert_clusters(cluster_records)

    # 5. Risk scoring
    scored_df = compute_risk_scores(tracked_df)

    # 5b. LLM enrichment — Gemini analyst note (Med/High, budgeted) + satellite
    #     cross-check where a screenshot exists. Degrades to templates silently.
    scored_df = _llm_enrich(scored_df)

    # 6. Fill defaults for DB insert
    required_cols = [
        "latitude", "longitude", "brightness", "frp", "confidence",
        "acq_date", "acq_time", "satellite", "instrument",
        "classification", "confidence_score", "risk_score", "severity",
        "nearest_facility_id", "nearest_facility_name", "nearest_facility_dist_km",
        "is_persistent", "source", "land_cover",
        "wind_speed_ms", "wind_score",
        "explanation", "explanation_source", "model_version",
        "image_path", "vision_agrees", "vision_suggested_class", "vision_note",
        "cluster_id", "frp_trend",
    ]
    for col in required_cols:
        if col not in scored_df.columns:
            scored_df[col] = None

    scored_df["nearest_facility_id"] = scored_df.get("nearest_facility_id", pd.Series([None]*len(scored_df)))
    scored_df["land_cover"] = scored_df.get("land_cover", "Unknown")

    records = scored_df[required_cols].to_dict("records")
    inserted = insert_hotspots(records)
    print(f"[Pipeline] Stored {inserted} hotspot records.")
    print(f"{'='*50}\n")


# Cap on how many rows get a Gemini narrative per run (highest-risk first).
# Kept small for the Gemini free tier (~15 req/min); the rest are templated,
# and results are cached so reruns fill in more.
_NARRATE_BUDGET = 12


def _llm_enrich(scored_df):
    """Add Gemini analyst notes + satellite cross-check; safe no-op on failure."""
    import pandas as pd
    from config import settings

    if scored_df is None or scored_df.empty:
        return scored_df

    rows = scored_df.to_dict("records")

    # ── Gemini narrative for the highest-risk Med/High rows (parallel) ──────
    if settings.enable_gemini and settings.gemini_ready:
        try:
            from concurrent.futures import ThreadPoolExecutor
            from llm.narrator import narrate

            ranked = sorted(
                range(len(rows)),
                key=lambda i: rows[i].get("risk_score") or 0,
                reverse=True,
            )
            targets = [
                i for i in ranked[:_NARRATE_BUDGET]
                if rows[i].get("severity") in ("High", "Medium")
            ]
            with ThreadPoolExecutor(max_workers=3) as pool:
                for i, note in zip(targets, pool.map(lambda i: narrate(rows[i]), targets)):
                    rows[i]["explanation"] = note["text"]
                    rows[i]["explanation_source"] = note["source"]
            gem = sum(1 for i in targets if rows[i].get("explanation_source") == "gemini")
            print(f"[Pipeline] Gemini narratives: {gem}/{len(targets)} (rest templated)")
        except Exception as e:  # noqa: BLE001
            print(f"[Pipeline] narrative enrichment skipped: {e}")

    # ── Satellite image cross-check where screenshots exist ─────────────────
    if settings.enable_vision_check:
        try:
            from llm.vision_check import cross_check, match_images_to_rows

            matches = match_images_to_rows(rows)
            for i, (_slug, path) in matches.items():
                vc = cross_check(rows[i], path)
                rows[i]["image_path"] = vc["image_path"]
                rows[i]["vision_agrees"] = (
                    None if vc["agrees"] is None else (1 if vc["agrees"] else 0)
                )
                rows[i]["vision_suggested_class"] = vc["suggested_class"]
                rows[i]["vision_note"] = vc["note"]
            if matches:
                print(f"[Pipeline] Vision cross-checks: {len(matches)}")
        except Exception as e:  # noqa: BLE001
            print(f"[Pipeline] vision enrichment skipped: {e}")

    return pd.DataFrame(rows)
