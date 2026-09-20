"""
Train the class model on real FIRMS detections instead of synthetic samples
---------------------------------------------------------------------------
    python -m scripts.train_class_model [--modis data/raw/modis/modis_2024_India.csv]

Same five features the classifier already uses (distance to facility, FRP, brightness, recurrence, land cover),
now learned from 74k real MODIS detections over India (2024). Labels are WEAK but come from evidence that is
independent of the features' arithmetic:

  Industrial Fire / Gas Flare /   NASA FIRMS static-land-source flag (type==2) AND the detection lies on a mapped
  Mining Thermal Activity         facility; the class follows the facility type (flare for oil & gas / petrochemical)
  Agricultural Burn               vegetation fire (type==0) whose 375 m footprint is >= 80% cropland (ESA WorldCover)
  Wildfire                        vegetation fire (type==0) whose footprint is >= 80% forest
  Unclassified Thermal Anomaly    vegetation fire (type==0) with no dominant fuel

Static sources far from any mapped facility are left out (could be a flare, a coal fire or an unmapped plant).
Scored with 5-fold spatial cross-validation on 1-degree tiles, and compared to the old synthetic model on the
SAME held-out rows. Writes models/classifier_v2.pkl (same bundle layout as v1, picked up automatically).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402
from sklearn.ensemble import RandomForestClassifier  # noqa: E402
from sklearn.metrics import accuracy_score, f1_score, recall_score  # noqa: E402
from sklearn.model_selection import GroupKFold  # noqa: E402
from sklearn.neighbors import BallTree  # noqa: E402
from sklearn.preprocessing import LabelEncoder  # noqa: E402

from classification.classify import FACILITY_CLASS  # noqa: E402
from classification.static_features import FAC_GROUPS  # noqa: E402
from classification.training_data import LAND_COVER_VOCAB  # noqa: E402
from config import settings  # noqa: E402
from ingestion.facility_schema import classifier_group, on_site_radius_km  # noqa: E402

log = logging.getLogger("train_class")
FEATURES = ["dist_km", "frp", "brightness", "is_recurring", "lc_code", "fac_grp_code", "on_site"]
EARTH_R = 6371.0088
CLEAR = 0.8


def _dominant(mix: dict | None) -> str:
    if not mix:
        return "Unknown"
    if mix.get("Built-up", 0.0) >= 0.25:
        return "Built-up"
    return max(mix, key=mix.get)


def _rf(seed=42):
    return RandomForestClassifier(n_estimators=200, max_depth=12, class_weight="balanced",
                                  min_samples_leaf=5, random_state=seed, n_jobs=-1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--modis", default=str(settings.data_dir / "raw" / "modis" / "modis_2024_India.csv"))
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    from db.database import ensure_facilities_v2, get_connection, get_facilities_v2, init_db

    init_db()
    ensure_facilities_v2()
    d = pd.read_csv(args.modis, dtype={"acq_time": str})
    d = d[d.type.isin([0, 2])].reset_index(drop=True)

    fac = pd.DataFrame(get_facilities_v2())
    fac = fac[fac.facility_type != "Biomass Power Plant"].reset_index(drop=True)
    tree = BallTree(np.radians(fac[["latitude", "longitude"]].to_numpy(float)), metric="haversine")
    dist, idx = tree.query(np.radians(d[["latitude", "longitude"]].to_numpy(float)), k=1)
    d["dist_km"] = dist[:, 0] * EARTH_R
    near = fac.iloc[idx[:, 0]].reset_index(drop=True)
    radius = np.array([on_site_radius_km(c, 1.5, site_radius_km=s) for c, s in zip(near.capacity_mw, near.site_radius_km)])
    d["on_site"] = d.dist_km.to_numpy() < radius
    d["fac_group"] = near.facility_type.map(classifier_group).to_numpy()
    d["fac_grp_code"] = [FAC_GROUPS.index(g) if g in FAC_GROUPS else len(FAC_GROUPS) for g in d.fac_group]
    d["on_site"] = d.on_site.astype(int)

    conn = get_connection()
    lc = {(r["lat_r"], r["lon_r"]): r["mix"] for r in conn.execute("SELECT lat_r, lon_r, mix FROM landcover_cache WHERE source='stac-fp'")}
    conn.close()
    mixes = [json.loads(lc[k]) if lc.get(k) else None for k in zip(d.latitude.round(3), d.longitude.round(3))]
    d["land_cover"] = [_dominant(m) for m in mixes]
    crop = np.array([(m or {}).get("Cropland", 0.0) for m in mixes])
    forest = np.array([(m or {}).get("Forest", 0.0) + (m or {}).get("Mixed Forest", 0.0) for m in mixes])
    have = np.array([m is not None for m in mixes])

    # is_recurring exactly as at inference: >= 3 distinct dates within ~0.01 deg
    kd = cKDTree(d[["latitude", "longitude"]].to_numpy())
    dates = d.acq_date.to_numpy()
    d["is_recurring"] = [int(len(set(dates[ix])) >= 3) for ix in kd.query_ball_point(d[["latitude", "longitude"]].to_numpy(), r=0.01)]

    static = (d.type == 2).to_numpy()
    label = np.full(len(d), None, dtype=object)
    on = d.on_site.to_numpy() > 0
    for i in np.where(static & on)[0]:
        label[i] = FACILITY_CLASS.get(d.fac_group.iat[i])
    veg = ~static & have
    label[veg & (crop >= CLEAR)] = "Agricultural Burn"
    label[veg & (forest >= CLEAR)] = "Wildfire"
    label[veg & (label == None) & (crop < CLEAR) & (forest < CLEAR)] = "Unclassified Thermal Anomaly"  # noqa: E711
    keep = np.array([x is not None for x in label])
    d = d[keep].reset_index(drop=True)
    y_lab = np.array(label[keep], dtype=str)
    log.info("weakly-labelled rows: %d\n%s", len(d), pd.Series(y_lab).value_counts().to_string())

    le_lc = LabelEncoder().fit(LAND_COVER_VOCAB)
    d["lc_code"] = le_lc.transform(d.land_cover.where(d.land_cover.isin(LAND_COVER_VOCAB), "Unknown"))
    d["dist_feat"] = d.dist_km.clip(upper=60.0)
    X = d[["dist_feat", "frp", "brightness", "is_recurring", "lc_code", "fac_grp_code", "on_site"]].to_numpy(float)
    le_t = LabelEncoder().fit(sorted(set(y_lab)))
    y = le_t.transform(y_lab)
    groups = (np.floor(d.latitude) * 1000 + np.floor(d.longitude)).astype(int).to_numpy()

    from classification.model_store import load_bundle
    old = load_bundle()
    old_pred_lab = old["le_target"].inverse_transform(old["model"].predict(X[:, :5]))

    oof = np.zeros(len(d), dtype=int)
    for tr, te in GroupKFold(n_splits=5).split(X, y, groups):
        oof[te] = _rf().fit(X[tr], y[tr]).predict(X[te])
    new_lab = le_t.inverse_transform(oof)
    classes = list(le_t.classes_)

    def score(pred):
        return {"accuracy": round(float(accuracy_score(y_lab, pred)), 3),
                "macro_f1": round(float(f1_score(y_lab, pred, average="macro", labels=classes)), 3),
                "recall": {c: round(float(recall_score(y_lab == c, pred == c)), 3) for c in classes}}
    cv_new, cv_old = score(new_lab), score(old_pred_lab)
    log.info("spatial CV  NEW real-data model: %s", json.dumps(cv_new))
    log.info("same rows   OLD synthetic model: %s", json.dumps(cv_old))

    model = _rf().fit(X, y)
    names = FEATURES
    frame = pd.DataFrame(X, columns=names)
    means = frame.mean().to_dict()
    medians = frame.median().to_dict()
    means["lc_code"] = medians["lc_code"] = float(le_lc.transform(["Unknown"])[0])
    card = {
        "version": "rf-real-v2", "trained_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "algorithm": "RandomForestClassifier(n_estimators=200, max_depth=12, class_weight=balanced)",
        "classes": classes, "features": names, "n_samples": int(len(d)),
        "class_counts": pd.Series(y_lab).value_counts().to_dict(),
        "spatial_cv": cv_new, "old_synthetic_model_same_rows": cv_old,
        "feature_importances": {n: round(float(v), 4) for n, v in zip(names, model.feature_importances_)},
        "data_provenance": (
            "Real FIRMS MODIS detections over India, 2024 (74k). Weak labels: FIRMS static-source flag + mapped "
            "facility type for Industrial Fire / Gas Flare / Mining; ESA WorldCover 375 m footprint (>=80% cropland "
            "or forest) for vegetation fires. Scored with 5-fold spatial CV on 1-degree tiles."),
    }
    bundle = {"model": model, "le_target": le_t, "le_lc": le_lc, "feature_names": names,
              "train_means": means, "train_medians": medians, "version": "rf-real-v2", "card": card}
    joblib.dump(bundle, settings.models_dir / "classifier_v2.pkl", compress=3)
    (settings.models_dir / "model_card.json").write_text(json.dumps(card, indent=2), encoding="utf-8")
    print(json.dumps({"new": cv_new, "old": cv_old, "importances": card["feature_importances"]}, indent=2))


if __name__ == "__main__":
    main()
