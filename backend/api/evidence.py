"""
Evidence payload for the dashboard's "How accurate are we?" page
-----------------------------------------------------------------
Reads the committed validation reports (produced by scripts/validate_*.py, train_*.py, build_*.py) and the live
database, and returns them in one place. Nothing here is computed on the fly from opinions: every number comes from a
report file, and each block says how it was measured. A block whose file is missing is left out, never faked.
"""
from __future__ import annotations

import json
from pathlib import Path

from config import settings

# INSAT was scored interactively (scripts/eval_insat.py against MODIS detections of the same day); the runs are
# recorded here because that script needs a MOSDAC login and a download of ~28 MB per scan to reproduce.
INSAT_EVAL = {
    "method": "Detections from one INSAT-3DR scan compared with MODIS detections within 10 km inside the same 70-minute window (scripts/eval_insat.py).",
    "runs": [
        {"day": "14 Mar 2024", "modis_fires_ge_100mw": 187, "recall_ge_100mw_pct": 80, "hit_rate_pct": "84-94"},
        {"day": "10 Apr 2024", "modis_fires_ge_100mw": 9, "recall_ge_100mw_pct": 33, "hit_rate_pct": 19},
        {"day": "10 Feb 2024", "modis_fires_ge_100mw": 1, "recall_ge_100mw_pct": 0, "hit_rate_pct": 0},
    ],
    "reading": "Strong on a big-fire day, weak on quiet days: INSAT's 4 km pixels only see large fires. Night detection is untested.",
}

LIMITS = [
    "The classifier is a hybrid of two models trained on real FIRMS detections plus context rules, not learning alone.",
    "Crop / forest training labels come from land cover (ESA WorldCover), so they are weak labels; the same land cover is sometimes wrong on plant grounds and is not trusted inside a facility boundary.",
    "\"Flagged\" is a generous measure: any large plant shows some heat on most days. The case studies grade each incident by signal strength; only the strong ones are clearly distinguishable from routine operation.",
    "Unignited gas leaks are invisible to thermal satellites. Explosions are seen only through the fire that follows.",
    "INSAT-3DR sees large fires only (4 km pixels, positions +/- 8 km) and its scores vary a lot from day to day; night detection is untested.",
    "Same-day Worldview imagery (250-375 m) shows smoke and burn scars from large fires, never the fire itself, and is often cloud-covered.",
    "The per-facility baseline covers 2024 only; intensity is judged only for MODIS detections because FRP is not comparable across sensors.",
    "Recommended actions are general good practice written by the team and have not been reviewed against Indian regulatory procedures.",
]

SOURCES = [
    {"name": "NASA FIRMS (VIIRS, MODIS)", "use": "Thermal detections; MODIS static-source flag used as an independent label", "by": "NASA LANCE / FIRMS"},
    {"name": "INSAT-3DR Imager (MOSDAC)", "use": "Live 30-minute geostationary fire detection", "by": "ISRO / MOSDAC"},
    {"name": "Global Energy Monitor trackers", "use": "Power, oil & gas, steel, cement and coal-mine facilities", "by": "Global Energy Monitor (CC BY 4.0)"},
    {"name": "OGIM (Oil & Gas Infrastructure Mapping)", "use": "Refineries, LNG terminals, flaring sites", "by": "Environmental Defense Fund"},
    {"name": "OpenStreetMap", "use": "Additional industrial sites and boundaries", "by": "OpenStreetMap contributors (ODbL)"},
    {"name": "ESA WorldCover 2021", "use": "10 m land cover under each detection footprint", "by": "ESA / Copernicus (CC BY 4.0)"},
    {"name": "VIIRS Nightfire", "use": "Independent temperature check of our classes (validation only)", "by": "Earth Observation Group, Payne Institute"},
    {"name": "Open-Meteo", "use": "Hourly wind for the downwind hazard zone", "by": "Open-Meteo (CC BY 4.0)"},
    {"name": "NASA Worldview / GIBS", "use": "Same-day true-colour imagery", "by": "NASA EOSDIS"},
    {"name": "Google Gemini", "use": "Plain-language narratives and image reading (never the classification)", "by": "Google"},
]


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def build() -> dict:
    d = settings.data_dir
    out: dict = {"limits": LIMITS, "sources": SOURCES, "insat": INSAT_EVAL}

    cs = _load(d / "case_studies.json")
    if cs:
        out["incidents"] = cs["summary"]

    fa = _load(d / "false_alarm_results.json")
    if fa and "merged" in fa.get("summary", {}):
        m = fa["summary"]["merged"]
        out["false_alarms"] = {**m, "regions": [
            {"region": r["region"], "category": r.get("category"), "detections": r["firms_detections"],
             "expected_class_pct": (r.get("merged") or {}).get("expected_class_pct")}
            for r in fa.get("regions", [])
        ]}

    card = _load(settings.models_dir / "model_card.json")
    if card:
        out["class_model"] = {"version": card.get("version"), "samples": card.get("n_samples"),
                              "new": card.get("spatial_cv"), "old_synthetic": card.get("old_synthetic_model_same_rows"),
                              "provenance": card.get("data_provenance")}

    sm = _load(d / "static_model_report.json")
    if sm:
        out["persistence_model"] = {"data": sm.get("data"), "cv": sm.get("spatial_cv"),
                                    "on_facility_gate": (sm.get("on_facility_gate") or {}).get("0.25"),
                                    "unmapped": (sm.get("unmapped_persistent_sources") or {}).get("0.8")}

    bl = _load(d / "facility_baseline_report.json")
    if bl:
        out["baseline"] = bl

    vnf = _load(d / "vnf_validation_results.json")
    if vnf:
        bc = vnf.get("by_class", {})
        out["nightfire"] = {"matched": vnf.get("matched_total"), "agreement": vnf.get("agreement"),
                            "gas_flare": bc.get("Gas Flare"), "method": (vnf.get("method") or {}).get("match")}

    try:
        from db.database import get_connection, get_feedback_summary

        out["feedback"] = get_feedback_summary()
        conn = get_connection()
        try:
            rows = conn.execute("SELECT source, COUNT(*) n, MIN(acq_date) a, MAX(acq_date) b FROM hotspots GROUP BY source").fetchall()
            out["live"] = [{"source": r["source"], "detections": r["n"], "from": r["a"], "to": r["b"]} for r in rows]
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - the page must render without the database
        pass
    return out


def case_studies() -> dict:
    return _load(settings.data_dir / "case_studies.json") or {"summary": {}, "cases": []}
