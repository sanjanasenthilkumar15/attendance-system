"""Score the INSAT fire detector against FIRMS MODIS detections of the same day (independent polar-orbit truth).
    python -m scripts.eval_insat 2024-03-14 [--times 0445 0515 0745 0815 0845]
Recall  = share of MODIS detections (>= min FRP) with an INSAT candidate within 10 km.
Hit rate = share of INSAT candidates with a MODIS detection within 10 km (a floor: MODIS passes twice a day and
           cloud hides fires, so a candidate with no MODIS match is not necessarily false)."""
import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402

from config import settings  # noqa: E402
from ingestion import insat_fire, insat_live, mosdac_client  # noqa: E402

R = 0.09  # ~10 km in degrees: 4 km pixels plus INSAT's 1-2 pixel navigation error


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("date")
    ap.add_argument("--times", nargs="+", default=["0445", "0515", "0745", "0815", "0845"])
    ap.add_argument("--dump", default=None)
    a = ap.parse_args()
    m = pd.read_csv(settings.data_dir / "raw" / "modis" / "modis_2024_India.csv", dtype={"acq_time": str})
    m = m[(m.acq_date == a.date) & (m.type == 0)].copy()
    m["t"] = pd.to_datetime(m.acq_date + " " + m.acq_time.str.zfill(4).str[:2] + ":" + m.acq_time.str.zfill(4).str[2:])
    day = datetime.strptime(a.date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    scans = {s["identifier"]: s for s in mosdac_client.list_scans(day, day.replace(hour=23, minute=59))}
    rows = []
    frames, wins = [], {}
    for tm in a.times:
        s = next((v for k, v in scans.items() if f"_{tm}_" in k), None)
        if not s:
            print("no scan", tm); continue
        fp = mosdac_client.download(s)
        d = insat_fire.detect(fp)
        fp.unlink(missing_ok=True)   # the disk is tight; scans are cheap to re-download
        frames.append(d.assign(scan=tm))
        t0 = pd.Timestamp(s["time"].replace(tzinfo=None))
        mm = m[(m.t >= t0 - pd.Timedelta(minutes=20)) & (m.t <= t0 + pd.Timedelta(minutes=50))]
        wins[tm] = mm
        if mm.empty:
            print(tm, "no MODIS pass in window; candidates", len(d)); continue
        tree_m = cKDTree(mm[["latitude", "longitude"]].to_numpy())
        hit = (tree_m.query(d[["latitude", "longitude"]].to_numpy(), distance_upper_bound=R)[0] < R) if len(d) else np.array([], bool)
        tree_i = cKDTree(d[["latitude", "longitude"]].to_numpy()) if len(d) else None
        found = (tree_i.query(mm[["latitude", "longitude"]].to_numpy(), distance_upper_bound=R)[0] < R) if tree_i else np.zeros(len(mm), bool)
        big = mm.frp.to_numpy() >= 20
        b50, b100 = mm.frp.to_numpy() >= 50, mm.frp.to_numpy() >= 100
        print(f"{tm}: MODIS {len(mm)} ({big.sum()} >=20MW) | INSAT {len(d)} | recall all {found.mean():.1%} "
              f"| recall >=20MW {found[big].mean() if big.any() else float('nan'):.1%} >=50MW {found[b50].mean() if b50.any() else float('nan'):.1%} ({b50.sum()}) >=100MW {found[b100].mean() if b100.any() else float('nan'):.1%} ({b100.sum()}) | INSAT hit-rate {hit.mean() if len(hit) else float('nan'):.1%}")
        rows.append(d.assign(hit=hit, scan=tm))
    if len(frames) >= 2:
        c = insat_live.confirm(frames)
        c = c[(c.frp >= insat_live.MIN_FRP_MW) & (c.confidence >= insat_live.MIN_CONFIDENCE)] if len(c) else c
        for tm, mm in wins.items():
            if mm.empty:
                continue
            cc = c[c.scan == tm] if len(c) else c
            tree_m = cKDTree(mm[["latitude", "longitude"]].to_numpy())
            hit = (tree_m.query(cc[["latitude", "longitude"]].to_numpy(), distance_upper_bound=R)[0] < R) if len(cc) else np.array([], bool)
            found = (cKDTree(cc[["latitude", "longitude"]].to_numpy()).query(mm[["latitude", "longitude"]].to_numpy(), distance_upper_bound=R)[0] < R) if len(cc) else np.zeros(len(mm), bool)
            b100 = mm.frp.to_numpy() >= 100
            print(f"  CONFIRMED+filtered {tm}: {len(cc)} detections | hit-rate {hit.mean() if len(hit) else float('nan'):.1%} | recall >=100MW {found[b100].mean() if b100.any() else float('nan'):.1%} ({b100.sum()})")
    if a.dump and rows:
        pd.concat(rows).to_csv(a.dump, index=False)


main()
