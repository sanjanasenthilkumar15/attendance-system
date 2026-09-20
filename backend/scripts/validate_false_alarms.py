"""
False-alarm validation
----------------------
    python -m scripts.validate_false_alarms [--sample 800] [--regions data/false_alarm_regions.csv]

validate_incidents.py answers "does the system catch real industrial fires?" (recall). This answers
the other half a judge will ask: "how often does it cry industrial fire when it isn't?"

For regions/seasons where thermal detections are overwhelmingly NOT industrial (paddy-stubble burning in
Punjab/Haryana, forest-fire season in Uttarakhand / Similipal / central India) it pulls the FIRMS
archive, classifies every detection, and reports the share labelled Industrial Fire or Gas Flare
(the "false-alarm rate"), split by whether the detection lies ON a mapped facility (within its site
radius, where an industrial label is defensible) or in open country.

It is run twice — with the OSM-only facility list and with the merged GEM+OGIM+OSM table — so any
increase in false alarms caused by adding facilities is visible.

Caveat: labels are regional ("this is stubble-burning country in November"), not per-detection ground
truth; a detection inside a real plant in such a region is counted separately ("on facility").
Writes data/false_alarm_results.json.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from config import settings  # noqa: E402

log = logging.getLogger("false_alarms")

INDUSTRIAL = {"Industrial Fire", "Gas Flare"}
EXPECTED_CLASS = {"crop_residue": "Agricultural Burn", "forest_fire": "Wildfire"}


def load_regions(path: Path) -> list[dict]:
    df = pd.read_csv(path)
    out = []
    for r in df.to_dict("records"):
        r["bbox"] = {k: float(r.pop(k)) for k in ("west", "south", "east", "north")}
        r["start_dates"] = [d.strip() for d in str(r.pop("start_dates")).split(";") if d.strip()]
        out.append(r)
    return out


def fetch_region(region: dict, days: int = 5, source: str = "VIIRS_SNPP_SP") -> pd.DataFrame:
    """FIRMS archive detections for every window of a region (5 days per call is the archive cap)."""
    from ingestion.firms_client import fetch_firms_data

    frames = []
    for start in region["start_dates"]:
        try:
            df = fetch_firms_data(bbox=region["bbox"], days=days, source=source, start_date=start)
            if not df.empty:
                frames.append(df)
        except Exception as exc:  # noqa: BLE001
            log.warning("  %s %s failed: %s", region["name"], start, exc)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True).drop_duplicates(
        subset=[c for c in ("latitude", "longitude", "acq_date", "acq_time") if c in frames[0].columns]
    )


def false_alarm_stats(out: pd.DataFrame, category: str) -> dict:
    """Summary of one classified frame. `out` needs classification, nearest_facility_dist_km and
    (optionally) site_on_facility (bool: detection lies within the facility's site radius)."""
    n = len(out)
    if n == 0:
        return {"n": 0}
    cls = out["classification"]
    industrial = cls.isin(INDUSTRIAL)
    on_fac = out["on_facility"] if "on_facility" in out.columns else pd.Series(False, index=out.index)
    expected = EXPECTED_CLASS.get(category)
    return {
        "n": int(n),
        "false_alarms": int(industrial.sum()),
        "false_alarm_rate_pct": round(100 * industrial.mean(), 2),
        "false_alarms_on_facility": int((industrial & on_fac).sum()),
        "false_alarms_open_country": int((industrial & ~on_fac).sum()),
        "open_country_false_alarm_rate_pct": round(100 * (industrial & ~on_fac).sum() / max(int((~on_fac).sum()), 1), 2),
        "detections_on_facility": int(on_fac.sum()),
        "mining_pct": round(100 * (cls == "Mining Thermal Activity").mean(), 2),
        "unclassified_pct": round(100 * cls.str.startswith("Unclassified").mean(), 2),
        "expected_class_pct": round(100 * (cls == expected).mean(), 2) if expected else None,
        "class_breakdown": {k: int(v) for k, v in cls.value_counts().items()},
    }


def classify_arm(det: pd.DataFrame, use_merged: bool, legacy_fac: pd.DataFrame) -> pd.DataFrame:
    from classification.classify import classify_hotspots
    from db.database import get_facilities_v2
    from ingestion.facility_schema import on_site_radius_km

    d = det.copy()
    d["source"] = "false-alarm-validation"
    out = classify_hotspots(d, legacy_fac, use_merged=use_merged)
    # "on facility" = inside the on-site radius the classifier itself uses for that facility
    if use_merged:
        radius = {r["facility_id"]: on_site_radius_km(r.get("capacity_mw"), 1.5, site_radius_km=r.get("site_radius_km"))
                  for r in get_facilities_v2()}
        out["on_facility"] = [
            dist < radius.get(fid, 1.5)
            for dist, fid in zip(out["nearest_facility_dist_km"], out["nearest_facility_id"])
        ]
    else:
        out["on_facility"] = out["nearest_facility_dist_km"] < 1.5
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--regions", default=str(settings.data_dir / "false_alarm_regions.csv"))
    ap.add_argument("--sample", type=int, default=800, help="max detections classified per region (0 = all)")
    ap.add_argument("--merged-only", action="store_true", help="skip the OSM-only comparison arm (half the runtime)")
    ap.add_argument("--dump", default=None, help="write every classified detection (merged arm) to this CSV")
    ap.add_argument("--out", default=None, help="results file (default data/false_alarm_results.json)")
    args = ap.parse_args()
    arms = (("merged", True),) if args.merged_only else (("osm_only", False), ("merged", True))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    from db.database import ensure_facilities_v2, get_facilities, init_db

    init_db()
    ensure_facilities_v2()
    legacy = pd.DataFrame(get_facilities())
    regions = load_regions(Path(args.regions))

    results, offenders, dump = [], [], []
    for reg in regions:
        log.info("• %s (%s)", reg["name"], reg["category"])
        det = fetch_region(reg)
        total = len(det)
        if total == 0:
            results.append({"region": reg["name"], "category": reg["category"], "firms_detections": 0})
            continue
        if args.sample and total > args.sample:
            det = det.sample(args.sample, random_state=0).reset_index(drop=True)
        rec = {"region": reg["name"], "category": reg["category"], "rationale_url": reg["rationale_url"],
               "firms_detections": int(total), "classified": int(len(det))}
        for arm, merged in arms:
            out = classify_arm(det, merged, legacy)
            rec[arm] = false_alarm_stats(out, reg["category"])
            if merged and args.dump:
                keep = ["latitude", "longitude", "frp", "brightness", "nearest_facility_dist_km", "nearest_facility_type",
                        "land_cover", "land_cover_mix", "model_class", "classification", "override_reason", "confidence_score", "on_facility"]
                dump.append(out[[c for c in keep if c in out.columns]].assign(region=reg["name"], category=reg["category"]))
            if merged:
                bad = out[out["classification"].isin(INDUSTRIAL)]
                for r in bad.head(15).to_dict("records"):
                    offenders.append({
                        "region": reg["name"], "lat": round(float(r["latitude"]), 4), "lon": round(float(r["longitude"]), 4),
                        "frp": round(float(r.get("frp") or 0), 1), "classification": r["classification"],
                        "nearest_facility": r.get("nearest_facility_name"), "type": r.get("nearest_facility_type"),
                        "dist_km": r.get("nearest_facility_dist_km"), "reason": (r.get("explanation") or "")[:140],
                    })
        results.append(rec)
        log.info("  n=%d  false-alarm rate: %s  | classes: %s", len(det),
                 "  ".join(f"{a} {rec[a]['false_alarm_rate_pct']:.2f}%" for a, _ in arms), rec["merged"]["class_breakdown"])

    summary = {}
    for arm, _ in arms:
        rows = [r[arm] for r in results if arm in r]
        n = sum(x["n"] for x in rows)
        fa = sum(x["false_alarms"] for x in rows)
        oc_n = sum(x["n"] - x["detections_on_facility"] for x in rows)
        oc_fa = sum(x["false_alarms_open_country"] for x in rows)
        summary[arm] = {
            "detections": n, "false_alarms": fa, "false_alarm_rate_pct": round(100 * fa / max(n, 1), 2),
            "open_country_false_alarm_rate_pct": round(100 * oc_fa / max(oc_n, 1), 2),
            "false_alarms_on_facility": sum(x["false_alarms_on_facility"] for x in rows),
        }
    if dump:
        pd.concat(dump, ignore_index=True).to_csv(args.dump, index=False)
    payload = {"summary": summary, "regions": results, "false_alarm_cases_merged": offenders}
    out_path = Path(args.out) if args.out else settings.data_dir / "false_alarm_results.json"
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print("\n" + "=" * 96)
    print(f"{'REGION':44s}{'N':>6s}  {'OSM-only FA%':>13s}{'merged FA%':>12s}{'  on-facility':>13s}{'  expected-class%':>17s}")
    print("-" * 96)
    for r in results:
        if "merged" not in r:
            print(f"{r['region'][:44]:44s}  (no FIRMS archive data)")
            continue
        osm = f"{r['osm_only']['false_alarm_rate_pct']:>12.1f}%" if "osm_only" in r else f"{'-':>13s}"
        print(f"{r['region'][:44]:44s}{r['merged']['n']:>6d}  {osm}"
              f"{r['merged']['false_alarm_rate_pct']:>11.2f}%{r['merged']['detections_on_facility']:>13d}"
              f"{str(r['merged']['expected_class_pct']) + '%':>17s}")
    print("-" * 96)
    for arm, _ in arms:
        s = summary[arm]
        print(f"{arm:9s} overall: {s['false_alarms']}/{s['detections']} = {s['false_alarm_rate_pct']}% false alarms "
              f"({s['open_country_false_alarm_rate_pct']}% in open country; {s['false_alarms_on_facility']} on a mapped facility)")
    print(f"written: {out_path}")


if __name__ == "__main__":
    main()
