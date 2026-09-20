"""
Persistent-heat-source model (inference)
----------------------------------------
P(static) = how likely a detection is a persistent, static heat source (industrial flare / furnace / coal
fire ...) rather than a transient vegetation fire. Trained on a year of real FIRMS MODIS detections labelled by
NASA's own static-source flag (see scripts/train_static_model.py; spatial cross-validated AUC 0.976).

Works for any sensor: it uses land-cover footprint, facility context, season and the history layer only
(FRP / brightness add nothing, measured). If the model or layer file is missing, load() returns None and the
classifier falls back to its previous behaviour.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from classification import static_features as SF
from config import settings

logger = logging.getLogger(__name__)

MODEL_PATH = settings.models_dir / "static_source_v1.joblib"
_lock = threading.Lock()
_instance: "StaticSourceModel | None" = None
_tried = False


class StaticSourceModel:
    def __init__(self, bundle: dict, layer: pd.DataFrame) -> None:
        self.bundle = bundle
        self.model = bundle["model"]
        self.features = bundle["features"]
        self.layer_year = int(bundle.get("layer_year", 0))
        self.on_site_min_p = float(bundle["thresholds"]["on_site_min_p"])
        self.persistent_min_p = float(bundle["thresholds"]["persistent_min_p"])
        self.layer_lat = layer["latitude"].to_numpy(float)
        self.layer_lon = layer["longitude"].to_numpy(float)
        self.layer_month = layer["month"].to_numpy(int)
        self.layer_static = layer["static"].to_numpy(float)
        self.version = bundle.get("version", "static")

    def predict(self, det: pd.DataFrame, mixes: list, fac: pd.DataFrame) -> np.ndarray:
        """det: latitude, longitude, acq_date ('YYYY-MM-DD'); mixes: land-cover class mix per row (or None);
        fac: facility table (biomass plants already removed). Returns P(static) per row."""
        if det.empty:
            return np.array([])
        fac = fac.copy()
        for c, default in (("capacity_mw", np.nan), ("site_radius_km", np.nan), ("is_flaring_site", False)):
            if c not in fac.columns:
                fac[c] = default
        dates = det["acq_date"].astype(str).str[:10]
        month = pd.to_numeric(dates.str[5:7], errors="coerce").fillna(6).astype(int)
        year = pd.to_numeric(dates.str[:4], errors="coerce").fillna(0).astype(int)
        frame = pd.DataFrame({"latitude": det["latitude"].to_numpy(float), "longitude": det["longitude"].to_numpy(float),
                              "month": month.to_numpy()})
        ctx = SF.build_context(frame, mixes, fac)
        lat, lon = frame["latitude"].to_numpy(), frame["longitude"].to_numpy()
        # detections from the layer's own year must not see their own month (they would find themselves)
        same = (year.to_numpy() == self.layer_year)
        hist = SF.history_features(lat, lon, self.layer_lat, self.layer_lon, self.layer_static,
                                   layer_month=self.layer_month, month=np.where(same, month.to_numpy(), -1))
        X = pd.concat([ctx, hist], axis=1)[self.features]
        return self.model.predict_proba(X)[:, 1]


def load() -> "StaticSourceModel | None":
    """Cached singleton; None (with one log line) if the model or layer is unavailable."""
    global _instance, _tried
    if _tried:
        return _instance
    with _lock:
        if _tried:
            return _instance
        _tried = True
        try:
            bundle = joblib.load(MODEL_PATH)
            layer = pd.read_csv(settings.data_dir / "baseline" / bundle["layer_file"])
            _instance = StaticSourceModel(bundle, layer)
            logger.info("[static-model] loaded %s (%d layer detections, layer year %s)", _instance.version, len(layer), _instance.layer_year)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[static-model] unavailable (%s) - persistence gating off", exc)
            _instance = None
    return _instance


def reset() -> None:
    """For tests."""
    global _instance, _tried
    _instance, _tried = None, False
