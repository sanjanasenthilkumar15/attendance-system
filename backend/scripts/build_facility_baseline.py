"""
Build the per-facility thermal baseline from a year of real FIRMS MODIS detections and test it.
    python -m scripts.build_facility_baseline [--modis data/raw/modis/modis_2024_India.csv]

Writes data/baseline/facility_baseline_2024.csv.gz (one row per facility, including quiet ones) and
data/facility_baseline_report.json.

Test (honest, out-of-time): build the baseline from January-June only, then read every July-December detection that
falls on a mapped facility against it. FIRMS' own static-source flag (type 2 = persistent source, type 0 =
vegetation / transient fire) is the independent label: a good baseline calls persistent-source detections routine and
flags transient fires that appear at sites with no heat history.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.neighbors import BallTree  # noqa: E402

from classification import facility_baseline as FB  # noqa: E402
from config import settings  # noqa: E402
from ingestion.facility_schema import on_site_radius_km  # noqa: E402

R = 6371.0088


def assign(d: pd.DataFrame, fac: pd.DataFrame, radius: np.ndarray) -> pd.Series:
    tree = BallTree(np.radians(fac[["latitude", "longitude"]].to_numpy(float)), metric="haversine")
    dist, idx = tree.query(np.radians(d[["latitude", "longitude"]].to_numpy(float)), k=1)
    on = dist[:, 0] * R < radius[idx[:, 0]]
    return pd.Series(np.where(on, fac.facility_id.to_numpy()[idx[:, 0]], -1), index=d.index)


def table(d: pd.DataFrame, fac: pd.DataFrame, radius: np.ndarray) -> pd.DataFrame:
    g = d[d.fid >= 0].groupby("fid")
    t = pd.DataFrame({
        "n_detections": g.size(), "days_active": g.acq_date.nunique(), "months_active": g.month.nunique(),
        "frp_p50": g.frp.median(), "frp_p95": g.frp.quantile(0.95), "frp_max": g.frp.max(),
        "static_share": g.type.apply(lambda v: float((v == 2).mean())),
    })
    out = fac[["facility_id", "name", "facility_type", "latitude", "longitude"]].copy()
    out["radius_km"] = radius
    out = out.merge(t, left_on="facility_id", right_index=True, how="left")
    for c in ("n_detections", "days_active", "months_active"):
        out[c] = out[c].fillna(0).astype(int)
    return out.round({"radius_km": 2, "frp_p50": 2, "frp_p95": 2, "frp_max": 2, "static_share": 2})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modis", default=str(settings.data_dir / "raw" / "modis" / "modis_2024_India.csv"))
    a = ap.parse_args()
    from db.database import ensure_facilities_v2, get_facilities_v2, init_db

    init_db(); ensure_facilities_v2()
    fac = pd.DataFrame(get_facilities_v2())
    fac = fac[fac.facility_type != "Biomass Power Plant"].reset_index(drop=True)
    radius = np.array([on_site_radius_km(c, 1.5, site_radius_km=s) for c, s in zip(fac.capacity_mw, fac.site_radius_km)])
    d = pd.read_csv(a.modis)
    d["month"] = d.acq_date.str[5:7].astype(int)
    d["fid"] = assign(d, fac, radius)
    print(f"{len(d)} detections, {int((d.fid >= 0).sum())} on a mapped facility ({(d.fid >= 0).mean():.1%})")

    full = table(d, fac, radius)
    FB.PATH.parent.mkdir(parents=True, exist_ok=True)
    full.to_csv(FB.PATH, index=False, compression="gzip")
    print("facilities with any 2024 heat:", int((full.days_active > 0).sum()), "of", len(full),
          "| established heat sources (>= %d days):" % FB.ROUTINE_MIN_DAYS, int((full.days_active >= FB.ROUTINE_MIN_DAYS).sum()))

    # ---- out-of-time test: baseline = Jan-Jun, test = Jul-Dec
    h1, h2 = d[d.month <= 6], d[(d.month >= 7) & (d.fid >= 0)]
    base = table(h1, fac, radius).set_index("facility_id")
    rows = []
    for r in h2.itertuples():
        b = base.loc[int(r.fid)].to_dict()
        s = FB.assess(b, r.frp, "MODIS")
        rows.append((r.type, s["status"], s["anomalous"]))
    t = pd.DataFrame(rows, columns=["type", "status", "anomalous"])
    rep = {"baseline": "Jan-Jun 2024", "test": "Jul-Dec 2024 detections on a mapped facility", "n_test": int(len(t))}
    for name, tt in (("persistent_source_type2", 2), ("transient_type0", 0)):
        x = t[t.type == tt]
        rep[name] = {"n": int(len(x)), "flagged_anomalous_pct": round(100 * x.anomalous.mean(), 1),
                     "status_mix_pct": (100 * x.status.value_counts(normalize=True)).round(1).to_dict()}
    print(json.dumps(rep, indent=2))
    (settings.data_dir / "facility_baseline_report.json").write_text(json.dumps(rep, indent=2), encoding="utf-8")


main()
