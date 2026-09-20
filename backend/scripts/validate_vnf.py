"""
Independent validation against VIIRS Nightfire temperatures
-----------------------------------------------------------
    python -m scripts.validate_vnf [--dir data/raw/vnf] [--out data/vnf_validation_results.json]
                                   [--cases cases.csv]

Every other test of the classifier (real incidents, false-alarm regions) uses labels we chose ourselves. VNF
gives, for the same satellite pass, a *measured* source temperature that none of the classifier's inputs
contain. So for each Nightfire detection we (1) find the FIRMS VIIRS-SNPP detection of the same pass,
(2) run our classifier on it, and (3) ask whether the class agrees with the physics:

    Gas Flare / Industrial Fire  should be hot and persistent      (flares ~1600-2000 K)
    Agricultural Burn / Wildfire should be cooler                 (biomass burning roughly half that)

It also lists hot sources that are far from every mapped facility (candidate unmapped industry).
Raw VNF data is licensed and stays in data/raw/vnf/ (git-ignored); the results file holds aggregates only.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from config import settings  # noqa: E402
from ingestion.vnf_client import load_vnf_csv, temperature_group  # noqa: E402

log = logging.getLogger("vnf")

# what each file was chosen to represent
DATE_CATEGORY = {
    "2021-11-02": "crop_residue", "2021-11-07": "crop_residue",
    "2021-02-22": "forest_fire", "2024-04-24": "forest_fire", "2024-04-29": "forest_fire", "2024-05-04": "forest_fire",
    "2024-11-12": "incident", "2026-06-30": "incident",
    "2026-08-25": "monsoon_baseline", "2026-08-26": "monsoon_baseline",
}
INDIA_BBOX = {"west": 67.0, "south": 6.5, "east": 97.5, "north": 37.5}
MATCH_KM = 0.7      # VNF works on 750 m pixels; FIRMS VIIRS I-band on 375 m
MATCH_MIN = 5.0     # same overpass: scan times within minutes
INDUSTRIAL = ("Industrial Fire", "Gas Flare")
VEGETATION = ("Agricultural Burn", "Wildfire")
EARTH_R = 6371.0088


def fetch_firms_day(day: str) -> pd.DataFrame:
    """FIRMS VIIRS-SNPP detections over India for one UTC day (archive, falling back to NRT)."""
    from ingestion.firms_client import fetch_firms_data

    for src in ("VIIRS_SNPP_SP", "VIIRS_SNPP_NRT"):
        try:
            df = fetch_firms_data(bbox=INDIA_BBOX, days=1, source=src, start_date=day)
        except Exception as exc:  # noqa: BLE001
            log.warning("  %s %s failed: %s", src, day, exc)
            continue
        if not df.empty:
            return df
    return pd.DataFrame()


def match_to_firms(vnf: pd.DataFrame, firms: pd.DataFrame) -> pd.DataFrame:
    """Nearest FIRMS detection for each VNF detection (same pass: <= MATCH_KM and <= MATCH_MIN minutes)."""
    from sklearn.neighbors import BallTree

    if vnf.empty or firms.empty:
        return vnf.assign(firms_idx=np.nan, match_km=np.nan)
    f = firms.reset_index(drop=True)
    ft = pd.to_datetime(f["acq_date"].astype(str).str[:10] + " " + f["acq_time"].astype(str).str.zfill(4).str[:2]
                        + ":" + f["acq_time"].astype(str).str.zfill(4).str[2:], utc=True)
    tree = BallTree(np.radians(f[["latitude", "longitude"]].to_numpy(float)), metric="haversine")
    dist, idx = tree.query(np.radians(vnf[["latitude", "longitude"]].to_numpy(float)), k=1)
    km = dist[:, 0] * EARTH_R
    vt = vnf["scan_time"].dt.tz_convert(None).to_numpy(dtype="datetime64[ns]")
    fts = ft.dt.tz_convert(None).to_numpy(dtype="datetime64[ns]")[idx[:, 0]]
    dt = (vt - fts) / np.timedelta64(1, "m")
    ok = (km <= MATCH_KM) & (np.abs(dt) <= MATCH_MIN)
    out = vnf.copy()
    out["firms_idx"] = np.where(ok, idx[:, 0], np.nan)
    out["match_km"] = km
    return out


def _pct(x: float, n: int) -> float:
    return round(100.0 * x / max(n, 1), 1)


def summarise(df: pd.DataFrame) -> dict:
    """df: matched detections with temp_k, classification, nearest_facility_dist_km."""
    n = len(df)
    if n == 0:
        return {"n": 0}
    t = df["temp_k"]
    return {
        "n": int(n), "median_temp_k": round(float(t.median()), 0), "median_rh_mw": round(float(df["rh_mw"].median()), 2)
        if df["rh_mw"].notna().any() else None,
        "pct_hot_ge_1400k": _pct((t >= 1400).sum(), n), "pct_warm_1200_1400k": _pct(((t >= 1200) & (t < 1400)).sum(), n),
        "pct_cool_lt_1200k": _pct((t < 1200).sum(), n),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(settings.data_dir / "raw" / "vnf"))
    ap.add_argument("--out", default=str(settings.data_dir / "vnf_validation_results.json"))
    ap.add_argument("--dump", default=None, help="write every matched detection (licensed data!) to this CSV")
    ap.add_argument("--cases", default=None, help="write the detailed disagreement lists (licensed data!) to this CSV")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    from db.database import ensure_facilities_v2, get_facilities, init_db
    from enrichment.landcover import refresh_footprints
    from classification.classify import classify_hotspots
    import re

    init_db()
    ensure_facilities_v2()
    legacy = pd.DataFrame(get_facilities())

    frames, per_date = [], []
    for f in sorted(Path(args.dir).glob("VNF_npp_d*_v30-ez.csv*")):
        vnf = load_vnf_csv(f)
        day = vnf["date"].iloc[0] if len(vnf) else re.search(r"_d(\d{8})_", f.name).group(1)
        log.info("• %s  India detections %d (with temperature %d)", day, len(vnf), int(vnf.has_temp.sum()))
        firms = fetch_firms_day(day)
        m = match_to_firms(vnf[vnf.has_temp].reset_index(drop=True), firms)
        matched = m[m.firms_idx.notna()].copy()
        log.info("  FIRMS detections %d | matched %d of %d", len(firms), len(matched), len(m))
        per_date.append({"date": day, "category": DATE_CATEGORY.get(day, "other"), "vnf_india": int(len(vnf)),
                         "vnf_with_temp": int(vnf.has_temp.sum()), "firms_detections": int(len(firms)),
                         "matched": int(len(matched))})
        if len(matched):
            fr = firms.reset_index(drop=True).loc[matched.firms_idx.astype(int)].reset_index(drop=True)
            matched = matched.reset_index(drop=True)
            for c in ("brightness", "frp", "confidence", "acq_date", "acq_time", "satellite", "instrument"):
                if c in fr.columns:
                    matched[f"f_{c}"] = fr[c].values
            matched["category"] = DATE_CATEGORY.get(day, "other")
            frames.append((matched, fr))
        # unmatched too: needed for the "hot and unmapped" list (uses VNF position only)
        per_date[-1]["_vnf"] = vnf

    if not frames:
        log.error("no matched detections - nothing to validate")
        return

    # classify the FIRMS detections behind the matches (footprint land cover warmed in parallel first)
    fr_all = pd.concat([fr for _, fr in frames], ignore_index=True)
    refresh_footprints(list(zip(fr_all.latitude, fr_all.longitude)), workers=12)
    fr_all["source"] = "vnf-validation"
    classified = classify_hotspots(fr_all, legacy)
    matched_all = pd.concat([m for m, _ in frames], ignore_index=True)
    assert len(matched_all) == len(classified)
    keep = ["classification", "model_class", "override_reason", "nearest_facility_name", "nearest_facility_type",
            "nearest_facility_dist_km", "land_cover", "frp"]
    for c in keep:
        matched_all[c] = classified[c].values
    matched_all["group"] = matched_all["temp_k"].map(temperature_group)

    # ── results ─────────────────────────────────────────────────────────────
    by_class = {k: summarise(g) for k, g in matched_all.groupby("classification")}
    by_cat = {}
    for cat, g in matched_all.groupby("category"):
        by_cat[cat] = {"overall": summarise(g), "by_class": {k: summarise(x) for k, x in g.groupby("classification")}}

    ind = matched_all[matched_all.classification.isin(INDUSTRIAL)]
    veg = matched_all[matched_all.classification.isin(VEGETATION)]
    cool_ind = ind[(ind.temp_k < 1100)]
    hot_veg = veg[veg.temp_k >= 1400]
    agree = {
        "industrial_or_flare_n": int(len(ind)),
        "industrial_or_flare_hot_pct": _pct((ind.temp_k >= 1400).sum(), len(ind)),
        "industrial_or_flare_cool_lt_1100k_pct": _pct(len(cool_ind), len(ind)),
        "agri_or_wildfire_n": int(len(veg)),
        "agri_or_wildfire_hot_pct": _pct(len(hot_veg), len(veg)),
        "agri_or_wildfire_cool_lt_1200k_pct": _pct((veg.temp_k < 1200).sum(), len(veg)),
    }
    # hot sources anywhere in India vs our facility table
    allv = pd.concat([d["_vnf"].assign(category=d["category"]) for d in per_date], ignore_index=True)
    allv = allv[allv.has_temp & (allv.temp_k >= 1400)].reset_index(drop=True)
    if len(allv):
        from sklearn.neighbors import BallTree
        from db.database import get_facilities_v2

        fac = pd.DataFrame(get_facilities_v2())
        fac = fac[fac.facility_type != "Biomass Power Plant"]
        tree = BallTree(np.radians(fac[["latitude", "longitude"]].to_numpy(float)), metric="haversine")
        dist, idx = tree.query(np.radians(allv[["latitude", "longitude"]].to_numpy(float)), k=1)
        allv["fac_km"] = dist[:, 0] * EARTH_R
        allv["fac_name"] = fac["name"].values[idx[:, 0]]
        allv["fac_type"] = fac["facility_type"].values[idx[:, 0]]
    unmapped = allv[allv.fac_km > 5.0] if len(allv) else allv
    hot_cov = {
        "hot_sources_ge_1400k": int(len(allv)),
        "within_1p5km_of_a_mapped_facility_pct": _pct((allv.fac_km <= 1.5).sum(), len(allv)) if len(allv) else None,
        "within_5km_pct": _pct((allv.fac_km <= 5).sum(), len(allv)) if len(allv) else None,
        "farther_than_5km": int(len(unmapped)),
    }

    if args.dump:
        matched_all.to_csv(args.dump, index=False)
    payload = {
        "method": {"match": f"nearest FIRMS VIIRS-SNPP detection within {MATCH_KM} km and {MATCH_MIN:g} min",
                   "groups": "hot >=1400 K, warm 1200-1400 K, cool <1200 K"},
        "per_date": [{k: v for k, v in d.items() if k != "_vnf"} for d in per_date],
        "matched_total": int(len(matched_all)),
        "by_class": by_class, "by_category": by_cat, "agreement": agree, "hot_source_coverage": hot_cov,
    }
    Path(args.out).write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.cases:
        cols = ["date", "category", "latitude", "longitude", "temp_k", "rh_mw", "classification", "model_class",
                "override_reason", "nearest_facility_name", "nearest_facility_type", "nearest_facility_dist_km", "land_cover", "frp"]
        parts = [cool_ind.assign(case="industrial_but_cool")[cols + ["case"]], hot_veg.assign(case="vegetation_but_hot")[cols + ["case"]]]
        if len(unmapped):
            u = unmapped.rename(columns={"fac_name": "nearest_facility_name", "fac_type": "nearest_facility_type", "fac_km": "nearest_facility_dist_km"})
            parts.append(u.assign(case="hot_far_from_mapped_facility", classification=None, model_class=None, override_reason=None, land_cover=None, frp=None)[cols + ["case"]])
        pd.concat(parts, ignore_index=True).to_csv(args.cases, index=False)

    print("\\n" + "=" * 100)
    print(f"matched VNF<->FIRMS detections: {len(matched_all)}")
    print(f"{'CLASS':32s}{'n':>6s}{'median K':>10s}{'hot>=1400':>11s}{'cool<1200':>11s}")
    for k, v in sorted(by_class.items(), key=lambda kv: -kv[1]["n"]):
        print(f"{k:32s}{v['n']:>6d}{v['median_temp_k']:>10.0f}{v['pct_hot_ge_1400k']:>10.1f}%{v['pct_cool_lt_1200k']:>10.1f}%")
    print("-" * 100)
    print(json.dumps(agree, indent=2)); print(json.dumps(hot_cov, indent=2)); print("written:", args.out)


if __name__ == "__main__":
    main()
