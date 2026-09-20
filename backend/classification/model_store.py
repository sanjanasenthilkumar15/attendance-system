"""
Model store
-----------
One trained RandomForest bundle, persisted to backend/models/classifier_v1.pkl
with a companion model_card.json. `load_bundle()` returns it, training + saving
on first use if the file is missing, and caching the result in-process so the
per-hotspot classify path never re-trains.

Bundle dict:
    model         : fitted RandomForestClassifier
    le_target     : LabelEncoder for the class labels
    le_lc         : LabelEncoder for the land-cover vocabulary
    feature_names : ["dist_km", "frp", "brightness", "is_recurring", "lc_code"]
    train_means   : dict feature -> mean over the training set (for explain.py)
    train_medians : dict feature -> median over the training set
    version       : e.g. "rf-v1"
    card          : provenance / metrics dict
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone

import joblib

from config import settings
from classification.training_data import LAND_COVER_VOCAB

logger = logging.getLogger(__name__)

MODEL_VERSION = "rf-v1"
MODEL_PATH_V1 = settings.models_dir / "classifier_v1.pkl"
MODEL_PATH_REAL = settings.models_dir / "classifier_v2.pkl"   # trained on real FIRMS detections (scripts/train_class_model.py)
MODEL_PATH = MODEL_PATH_REAL if MODEL_PATH_REAL.exists() else MODEL_PATH_V1
CARD_PATH = settings.models_dir / "model_card.json"
FEATURE_NAMES = ["dist_km", "frp", "brightness", "is_recurring", "lc_code"]

_bundle: dict | None = None
_lock = threading.Lock()


def train_and_save(n_per_class: int = 500, seed: int = 42) -> dict:
    """Build the literature-grounded dataset, fit the model, persist the bundle."""
    import numpy as np  # local imports keep module import cheap
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.model_selection import cross_val_score
    from sklearn.preprocessing import LabelEncoder

    from classification.training_data import build_dataset

    df = build_dataset(n_per_class=n_per_class, seed=seed)

    le_lc = LabelEncoder().fit(LAND_COVER_VOCAB)
    le_target = LabelEncoder().fit(sorted(df["label"].unique()))

    df["lc_code"] = le_lc.transform(df["land_cover"])
    X = df[["dist_km", "frp", "brightness", "is_recurring", "lc_code"]].to_numpy()
    y = le_target.transform(df["label"])

    model = RandomForestClassifier(
        n_estimators=150,
        max_depth=8,
        class_weight="balanced",
        min_samples_leaf=3,
        random_state=seed,
        n_jobs=-1,
    )
    cv = cross_val_score(model, X, y, cv=5)
    model.fit(X, y)

    means = df[["dist_km", "frp", "brightness", "is_recurring"]].mean().to_dict()
    means["lc_code"] = float(le_lc.transform(["Unknown"])[0])
    medians = df[["dist_km", "frp", "brightness", "is_recurring"]].median().to_dict()
    medians["lc_code"] = float(le_lc.transform(["Unknown"])[0])

    importances = dict(
        zip(FEATURE_NAMES, [round(float(v), 4) for v in model.feature_importances_])
    )
    card = {
        "version": MODEL_VERSION,
        "trained_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "algorithm": "RandomForestClassifier(n_estimators=150, max_depth=8, class_weight=balanced)",
        "classes": le_target.classes_.tolist(),
        "features": FEATURE_NAMES,
        "n_samples": int(len(df)),
        "n_per_class": n_per_class,
        "cv_accuracy_mean": round(float(cv.mean()), 4),
        "cv_accuracy_std": round(float(cv.std()), 4),
        "feature_importances": importances,
        "data_provenance": (
            "Synthetic, literature-grounded. Per-class FRP / brightness-temperature / "
            "proximity / recurrence ranges derived from published VIIRS & MODIS "
            "active-fire and VIIRS Nightfire studies — see training_data.REFERENCES. "
            "Not trained on verified fire events; directionally validated against "
            "real historical incidents (see scripts/validate_incidents.py)."
        ),
    }

    settings.models_dir.mkdir(parents=True, exist_ok=True)
    bundle = {
        "model": model,
        "le_target": le_target,
        "le_lc": le_lc,
        "feature_names": FEATURE_NAMES,
        "train_means": means,
        "train_medians": medians,
        "version": MODEL_VERSION,
        "card": card,
    }
    joblib.dump(bundle, MODEL_PATH)
    CARD_PATH.write_text(json.dumps(card, indent=2), encoding="utf-8")
    logger.info(
        "[model] trained %s — CV acc %.3f ± %.3f — saved %s",
        MODEL_VERSION, cv.mean(), cv.std(), MODEL_PATH,
    )
    return bundle


def load_bundle(force_retrain: bool = False) -> dict:
    global _bundle
    if _bundle is not None and not force_retrain:
        return _bundle
    with _lock:
        if _bundle is not None and not force_retrain:
            return _bundle
        if MODEL_PATH.exists() and not force_retrain:
            try:
                _bundle = joblib.load(MODEL_PATH)
                logger.info("[model] loaded %s (%s)", MODEL_PATH.name,
                            _bundle.get("version"))
                _single_threaded(_bundle)
                return _bundle
            except Exception as e:  # noqa: BLE001
                logger.warning("[model] load failed (%s) — retraining", e)
        _bundle = train_and_save()
        _single_threaded(_bundle)
        return _bundle


def _single_threaded(bundle: dict) -> None:
    """Predictions are made one detection at a time. With n_jobs=-1 (right for training) every predict_proba
    call spins up a joblib thread pool, which cost ~75 ms per detection in pure scheduling overhead."""
    try:
        bundle["model"].set_params(n_jobs=1)
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    b = load_bundle(force_retrain=True)
    print(json.dumps(b["card"], indent=2))
