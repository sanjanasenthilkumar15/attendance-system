"""
Train the persistent-heat-source model on a year of real FIRMS detections
-------------------------------------------------------------------------
    python -m scripts.train_static_model [--modis data/raw/modis/modis_2024_India.csv] [--year 2024]

The RandomForest that shipped with the project was trained on 3,000 synthetic samples; on real detections it
left 66-86% of crop/forest fires "Unclassified" and never recognised a flare site. This model learns from
real data instead:

  label     NASA FIRMS's static-land-source flag (MODIS `type` == 2, from a multi-year static-source mask)
            vs `type` == 0 (vegetation fire). Independent of our facility table and of every feature.
  features  land-cover footprint mix, facility context, season, and HISTORY: how many detections (and how
            many FIRMS-static ones) lie within ~1.2 km in OTHER months (a past-year layer at inference)
  test      5-fold spatial cross-validation on 1-degree map tiles, i.e. always scored on places it never saw

Outputs (kept in git so a fresh clone works):
    models/static_source_v1.joblib             the model + thresholds + cross-validated metrics
    data/baseline/firms_modis_<year>_layer.csv.gz   the history layer (also the "historical baseline")
    data/static_model_report.json              metrics, calibration, and the threshold tables
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.ensemble import HistGradientBoostingClassifier  # noqa: E402
from sklearn.metrics import average_precision_score, precision_recall_curve, roc_auc_score  # noqa: E402
from sklearn.model_selection import GroupKFold  # noqa: E402

from classification import static_features as SF  # noqa: E402
from config import settings  # noqa: E402

log = logging.getLogger("train_static")
FEATURES = SF.CONTEXT + SF.HISTORY
ON_SITE_MIN_P = 0.25      # an on-facility detection below this is a transient fire, not the plant's heat
PERSISTENT_MIN_P = 0.80   # off-facility but this likely a persistent source -> possible unmapped industry


def _model() -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(max_iter=300, learning_rate=0.06, max_leaf_nodes=31,
                                          l2_regularization=1.0, random_state=0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--modis", default=str(settings.data_dir / "raw" / "modis" / "modis_2024_India.csv"))
    ap.add_argument("--year", type=int, default=2024)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    from db.database import ensure_facilities_v2, get_connection, get_facilities_v2, init_db
    from enrichment.landcover import refresh_footprints

    init_db()
    ensure_facilities_v2()
    d = pd.read_csv(args.modis, dtype={"acq_time": str})
    d = d[d.type.isin([0, 2])].reset_index(drop=True)          # vegetation fire vs static land source
    d["month"] = d.acq_date.str[5:7].astype(int)
    y = (d.type == 2).astype(int).to_numpy()
    log.info("%d detections, %d FIRMS-static (%.1f%%)", len(d), y.sum(), 100 * y.mean())

    fac = pd.DataFrame(get_facilities_v2())
    fac = fac[fac.facility_type != "Biomass Power Plant"].reset_index(drop=True)

    refresh_footprints(list(zip(d.latitude, d.longitude)), workers=12)   # no-op for cells already cached
    conn = get_connection()
    lc = {(r["lat_r"], r["lon_r"]): r["mix"] for r in conn.execute("SELECT lat_r, lon_r, mix FROM landcover_cache WHERE source='stac-fp'")}
    conn.close()
    mixes = [json.loads(lc[k]) if lc.get(k) else None for k in zip(d.latitude.round(3), d.longitude.round(3))]
    log.info("land-cover mix available for %.1f%% of detections", 100 * np.mean([m is not None for m in mixes]))

    ctx = SF.build_context(d, mixes, fac)
    hist = SF.history_features(d.latitude.to_numpy(), d.longitude.to_numpy(), d.latitude.to_numpy(), d.longitude.to_numpy(),
                               y.astype(float), layer_month=d.month.to_numpy(), month=d.month.to_numpy())
    X = pd.concat([ctx, hist], axis=1)[FEATURES]
    groups = (np.floor(d.latitude) * 1000 + np.floor(d.longitude)).astype(int).to_numpy()

    # ── spatial cross-validation ────────────────────────────────────────────
    oof = np.zeros(len(d))
    for tr, te in GroupKFold(n_splits=5).split(X, y, groups):
        oof[te] = _model().fit(X.iloc[tr], y[tr]).predict_proba(X.iloc[te])[:, 1]
    p, r, t = precision_recall_curve(y, oof)
    f1 = 2 * p * r / np.maximum(p + r, 1e-9)
    k = int(np.nanargmax(f1[:-1]))
    on = ctx.fac_on_site.to_numpy() > 0
    tp = int((on & (y == 1)).sum())
    cv = {
        "auc": round(float(roc_auc_score(y, oof)), 4), "pr_auc": round(float(average_precision_score(y, oof)), 4),
        "best_f1": round(float(f1[k]), 3), "precision_at_best_f1": round(float(p[k]), 3), "recall_at_best_f1": round(float(r[k]), 3),
        "baseline_rule_on_facility": {"precision": round(tp / max(on.sum(), 1), 3), "recall": round(tp / y.sum(), 3)},
    }
    gate = {}
    for th in (0.10, 0.25, 0.50):
        keep = oof[on] >= th
        gate[str(th)] = {"keeps_pct_of_static": round(100 * y[on][keep].sum() / y[on].sum(), 1),
                         "precision_pct": round(100 * y[on][keep].mean(), 1), "rows_set_aside": int((~keep).sum())}
    unmapped = {}
    for th in (0.5, 0.8, 0.9):
        fl = oof[~on] >= th
        unmapped[str(th)] = {"flagged": int(fl.sum()), "precision_pct": round(100 * y[~on][fl].mean(), 1) if fl.sum() else None,
                             "catches_pct_of_unmapped_static": round(100 * y[~on][fl].sum() / max(y[~on].sum(), 1), 1)}
    cal = pd.DataFrame({"b": pd.cut(oof, [0, .05, .15, .3, .5, .7, .85, 1.0], include_lowest=True), "y": y}).groupby("b", observed=True).agg(n=("y", "size"), actual=("y", "mean"))
    calibration = {str(i): {"n": int(v.n), "actual_static_share": round(float(v.actual), 3)} for i, v in cal.iterrows()}
    log.info("spatial CV: AUC %.3f  PR-AUC %.3f  F1 %.3f (P %.2f R %.2f)  vs current rule P %.2f R %.2f",
             cv["auc"], cv["pr_auc"], cv["best_f1"], cv["precision_at_best_f1"], cv["recall_at_best_f1"],
             cv["baseline_rule_on_facility"]["precision"], cv["baseline_rule_on_facility"]["recall"])

    # ── final model on all data + the history layer ─────────────────────────
    model = _model().fit(X, y)
    models_dir = settings.models_dir
    models_dir.mkdir(parents=True, exist_ok=True)
    layer_path = settings.data_dir / "baseline" / f"firms_modis_{args.year}_layer.csv.gz"
    layer_path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"latitude": d.latitude.round(4), "longitude": d.longitude.round(4), "month": d.month,
                  "static": y}).to_csv(layer_path, index=False, compression="gzip")
    bundle = {"model": model, "features": FEATURES, "version": "static-v1", "layer_year": args.year,
              "layer_file": layer_path.name, "trained_rows": int(len(d)), "cv": cv,
              "thresholds": {"on_site_min_p": ON_SITE_MIN_P, "persistent_min_p": PERSISTENT_MIN_P}}
    joblib.dump(bundle, models_dir / "static_source_v1.joblib", compress=3)
    (settings.data_dir / "static_model_report.json").write_text(json.dumps(
        {"version": "static-v1", "label": "FIRMS MODIS type==2 (static land source) vs type==0 (vegetation fire)",
         "data": {"rows": int(len(d)), "static_rows": int(y.sum()), "year": args.year}, "spatial_cv": cv,
         "on_facility_gate": gate, "unmapped_persistent_sources": unmapped, "calibration": calibration,
         "thresholds": bundle["thresholds"]}, indent=2), encoding="utf-8")
    print(json.dumps({"cv": cv, "gate": gate, "unmapped": unmapped}, indent=2))
    print("saved:", models_dir / "static_source_v1.joblib", "|", layer_path)


if __name__ == "__main__":
    main()
