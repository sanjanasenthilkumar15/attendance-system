"""
Build the case-study gallery from real, news-reported industrial incidents
---------------------------------------------------------------------------
    python -m scripts.build_case_studies

For each incident in data/incidents.csv it re-runs what the live system would have done: pull the FIRMS archive
around the site and date, classify with the current models, score, and generate the recommended response. It also
fetches a same-day NASA Worldview snapshot. Result: data/case_studies.json (+ static/images/wv_*.jpg), committed so the
gallery works offline. Every case says plainly whether the system flagged it, missed it, or whether it was invisible
to a thermal satellite.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from classification.classify import classify_hotspots  # noqa: E402
from config import settings  # noqa: E402
from db.database import init_db  # noqa: E402
from enrichment import worldview  # noqa: E402
from risk.clustering import assign_clusters  # noqa: E402
from risk.recommendations import recommend  # noqa: E402
from risk.risk_score import compute_risk_scores  # noqa: E402
from scripts.validate_incidents import INDUSTRIAL, _archive_window  # noqa: E402


SITE_RADIUS_KM = 5.0   # a detection counts for an incident only if it lies this close to the reported location


def _km(lat1, lon1, lat2, lon2):
    import math

    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


def kind_of(name: str) -> str:
    n = name.lower()
    if "gas leak" in n or "leak" in n and "blowout" not in n:
        return "gas leak"
    if "explosion" in n or "blast" in n:
        return "explosion"
    return "fire"


WHY_INVISIBLE = {
    "gas leak": "A cold gas release produces no heat, so a thermal satellite cannot see it.",
    "explosion": "The blast and any fire were too brief or small to register in the satellite passes of that day (or were under cloud).",
    "fire": "The fire was too small, too short-lived, or under cloud when the satellites passed.",
}


STRONG_FRP, MODERATE_FRP = 40.0, 15.0


def annotate(case: dict) -> dict:
    """Grade the evidence honestly. "Flagged" alone is generous - any plant shows some heat on most days - so each
    case also says how strong the signature was: strong (>= 40 MW), moderate (15-40) or weak (< 15 MW, which cannot be
    told from routine operation of a large plant)."""
    if case["outcome"] == "not_visible":
        case["signal"] = "none"
        return case
    peak = (case.get("top") or {}).get("frp") or 0.0
    peak = max([peak] + [d["frp"] for d in case.get("detections", [])])
    case["peak_frp"] = round(peak, 1)
    case["signal"] = "strong" if peak >= STRONG_FRP else "moderate" if peak >= MODERATE_FRP else "weak"
    if case["outcome"] == "flagged":
        case["headline"] = {
            "strong": "Strong thermal signature - flagged",
            "moderate": "Clear thermal signature - flagged",
            "weak": "Heat at the plant, but no different from routine operation",
        }[case["signal"]]
        if case["signal"] == "weak":
            case["why"] = (f"Only {peak:.1f} MW seen near the site. The system marks it, but on this evidence alone it could be ordinary "
                           "furnace or flare heat - it would not raise an alert without the operator's report.")
        cls = (case.get("top") or {}).get("classification", "")
        if cls and cls not in INDUSTRIAL:
            case["why"] = (case.get("why", "") + f" Classified {cls}: near a mapped facility but the signature looked like open burning.").strip()
    return case


def main() -> None:
    init_db()
    inc = pd.read_csv(settings.data_dir / "incidents.csv")
    cases = []
    for row in inc.itertuples():
        kind = kind_of(row.name)
        print("•", row.name, row.date, flush=True)
        det = _archive_window(row.latitude, row.longitude, row.date, 3)
        case = {"name": row.name, "date": row.date, "lat": row.latitude, "lon": row.longitude, "kind": kind,
                "source_url": row.source_url, "firms_detections": int(len(det))}
        if not det.empty:
            # the search box is ~16 km wide: keep only detections at the reported site, not unrelated fires around it
            det = det[[_km(row.latitude, row.longitude, a, b) <= SITE_RADIUS_KM for a, b in zip(det.latitude, det.longitude)]]
            case["firms_detections"] = int(len(det))
        if det.empty:
            case.update(outcome="not_visible", headline="Not visible from space",
                        why=WHY_INVISIBLE[kind] + " (Any fires elsewhere in the surrounding 16 km were ignored.)", detections=[], top=None, recommendation=None)
        else:
            det = det.copy()
            det["source"] = "validation"
            out = classify_hotspots(det, pd.DataFrame())
            out, _ = assign_clusters(out, None)
            out = compute_risk_scores(out)
            near = float(out["nearest_facility_dist_km"].min())
            ind = int(out["classification"].isin(INDUSTRIAL).sum())
            peak = float(out["frp"].max())
            top_sev = "High" if (out["severity"] == "High").any() else ("Medium" if (out["severity"] == "Medium").any() else "Low")
            flagged = bool(ind > 0 or (near <= 5.0 and top_sev in ("High", "Medium")) or (near <= 5.0 and peak >= 40.0))
            top = out.sort_values(["risk_score", "frp"], ascending=False).iloc[0].to_dict()
            rec = recommend({k: (None if pd.isna(v) else v) if not isinstance(v, (list, dict)) else v for k, v in top.items()})
            case.update(
                outcome="flagged" if flagged else "missed",
                headline="Detected and flagged" if flagged else "Detected but not flagged",
                why=("" if flagged else "Detections were near the site but too weak or too far to raise an alert."),
                detections=[{"date": str(r["acq_date"]), "time": str(r.get("acq_time", "")).zfill(4), "frp": round(float(r["frp"]), 1),
                             "sensor": str(r.get("instrument") or r.get("satellite") or "")}
                            for _, r in out.sort_values(["acq_date", "acq_time"]).head(40).iterrows()],
                top={"classification": top["classification"], "severity": top["severity"], "risk_score": round(float(top["risk_score"]), 1),
                     "confidence": round(float(top["confidence_score"]), 1), "frp": round(float(top["frp"]), 1),
                     "facility": top["nearest_facility_name"], "facility_type": top.get("nearest_facility_type"),
                     "distance_km": round(float(top["nearest_facility_dist_km"]), 2), "date": str(top["acq_date"]),
                     "explanation": str(top.get("explanation") or "")},
                class_breakdown={k: int(v) for k, v in out["classification"].value_counts().items()},
                recommendation={"priority": rec["priority"], "headline": rec["headline"],
                                "actions": rec["actions"][:4], "verify": rec["verify"][:2]},
            )
        img = worldview.get_scene(row.latitude, row.longitude, row.date, allow_previous_day=True)
        case["image"] = ({"path": img["path"], "sensor": img["sensor"], "resolution": img["resolution"], "date": img["date"]}
                         if img.get("ok") else None)
        cases.append(annotate(case))

    vis = [c for c in cases if c["firms_detections"] > 0]
    summary = {
        "incidents": len(cases), "visible_from_space": len(vis),
        "flagged": sum(1 for c in vis if c["outcome"] == "flagged"),
        "classified_industrial": sum(1 for c in vis if c["top"] and c["class_breakdown"] and any(k in INDUSTRIAL for k in c["class_breakdown"])),
        "not_visible": len(cases) - len(vis),
        "strong": sum(1 for c in vis if c["signal"] == "strong"), "moderate": sum(1 for c in vis if c["signal"] == "moderate"),
        "weak": sum(1 for c in vis if c["signal"] == "weak"), "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    }
    (settings.data_dir / "case_studies.json").write_text(json.dumps({"summary": summary, "cases": cases}, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))


def reannotate() -> None:
    """Re-grade an existing data/case_studies.json without touching the network."""
    path = settings.data_dir / "case_studies.json"
    d = json.loads(path.read_text(encoding="utf-8"))
    d["cases"] = [annotate(c) for c in d["cases"]]
    vis = [c for c in d["cases"] if c["firms_detections"] > 0]
    d["summary"].update(strong=sum(1 for c in vis if c["signal"] == "strong"), moderate=sum(1 for c in vis if c["signal"] == "moderate"),
                        weak=sum(1 for c in vis if c["signal"] == "weak"))
    path.write_text(json.dumps(d, indent=1), encoding="utf-8")
    print(json.dumps(d["summary"], indent=1))


if __name__ == "__main__":
    reannotate() if "--reannotate" in sys.argv else main()
