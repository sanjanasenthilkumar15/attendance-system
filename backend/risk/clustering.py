"""
Spatial clustering + persistence + FRP trend
--------------------------------------------
Replaces the old rounded-coordinate groupby. Detections from the current batch
plus all history are grouped with DBSCAN (haversine metric, ~2 km radius) into
persistent thermal *clusters*. Each cluster carries stable identity across runs
(a new cluster reuses an id already present on any of its member points), plus:

  unique_days · n_detections · mean/max FRP · dominant classification ·
  nearest facility · frp_trend (rising | falling | stable | insufficient_data)

Current-batch rows are annotated with cluster_id, frp_trend and is_persistent
(is_persistent := the cluster spans >= 3 unique calendar days).
"""
from __future__ import annotations

import logging
from typing import Optional

import numpy as np
import pandas as pd

from risk.trend import compute_frp_trend

logger = logging.getLogger(__name__)

EPS_KM = 2.0
EARTH_RADIUS_KM = 6371.0088
PERSISTENCE_MIN_DAYS = 3

_KEEP = [
    "latitude", "longitude", "acq_date", "frp", "classification",
    "nearest_facility_name", "cluster_id", "_is_batch", "_batch_pos",
]


def assign_clusters(
    batch_df: pd.DataFrame,
    history_df: Optional[pd.DataFrame] = None,
) -> tuple[pd.DataFrame, list[dict]]:
    if batch_df is None or batch_df.empty:
        return batch_df, []

    batch = batch_df.reset_index(drop=True).copy()
    n_batch = len(batch)

    frames = [batch.assign(_is_batch=True, _batch_pos=np.arange(n_batch))]
    if history_df is not None and not history_df.empty:
        hist = history_df.copy()
        for col in ("frp", "cluster_id", "classification", "nearest_facility_name"):
            if col not in hist.columns:
                hist[col] = np.nan
        frames.append(hist.assign(_is_batch=False, _batch_pos=-1))

    combined = pd.concat(
        [f[[c for c in _KEEP if c in f.columns]] for f in frames],
        ignore_index=True,
    ).dropna(subset=["latitude", "longitude"])

    # A fresh batch (no history) may lack these columns entirely.
    for col in ("cluster_id", "frp", "classification", "nearest_facility_name"):
        if col not in combined.columns:
            combined[col] = np.nan

    # collapse identical (location, day), keeping the batch copy
    combined["_k"] = (
        combined["latitude"].round(4).astype(str)
        + ","
        + combined["longitude"].round(4).astype(str)
        + ","
        + combined["acq_date"].astype(str)
    )
    combined = (
        combined.sort_values("_is_batch", ascending=False)
        .drop_duplicates("_k")
        .drop(columns="_k")
        .reset_index(drop=True)
    )

    combined["_label"] = _dbscan_labels(
        combined[["latitude", "longitude"]].to_numpy(dtype=float)
    )

    existing = pd.to_numeric(combined["cluster_id"], errors="coerce").dropna()
    next_id = int(existing.max()) + 1 if len(existing) else 1

    batch_cluster = np.full(n_batch, -1, dtype=int)
    batch_trend = np.array([None] * n_batch, dtype=object)
    batch_persist = np.zeros(n_batch, dtype=int)
    cluster_records: list[dict] = []

    for _label, grp in combined.groupby("_label"):
        prior = pd.to_numeric(grp["cluster_id"], errors="coerce").dropna().astype(int)
        if len(prior):
            cid = int(prior.mode().iloc[0])
        else:
            cid = next_id
            next_id += 1

        day_str = grp["acq_date"].astype(str)
        days = sorted(d for d in day_str.unique() if d and d != "nan")
        per_day = (
            grp.assign(_d=day_str)
            .dropna(subset=["frp"])
            .groupby("_d")["frp"]
            .mean()
            .reindex(days)
            .to_list()
        )
        trend = compute_frp_trend(days, per_day)
        unique_days = len(days)

        cls = grp["classification"].dropna()
        fac = grp["nearest_facility_name"].dropna()
        frp = pd.to_numeric(grp["frp"], errors="coerce").dropna()

        cluster_records.append(
            {
                "cluster_id": cid,
                "center_lat": round(float(grp["latitude"].mean()), 5),
                "center_lon": round(float(grp["longitude"].mean()), 5),
                "first_seen": days[0] if days else None,
                "last_seen": days[-1] if days else None,
                "unique_days": unique_days,
                "n_detections": int(len(grp)),
                "mean_frp": round(float(frp.mean()), 2) if len(frp) else None,
                "max_frp": round(float(frp.max()), 2) if len(frp) else None,
                "frp_trend": trend,
                "dominant_classification": cls.mode().iloc[0] if len(cls) else None,
                "nearest_facility_name": fac.mode().iloc[0] if len(fac) else None,
            }
        )

        persistent = 1 if unique_days >= PERSISTENCE_MIN_DAYS else 0
        for pos in grp.loc[grp["_is_batch"], "_batch_pos"].astype(int).tolist():
            batch_cluster[pos] = cid
            batch_trend[pos] = trend
            batch_persist[pos] = persistent

    batch["cluster_id"] = batch_cluster
    batch["frp_trend"] = batch_trend
    batch["is_persistent"] = batch_persist

    n_persist = sum(r["unique_days"] >= PERSISTENCE_MIN_DAYS for r in cluster_records)
    logger.info(
        "[cluster] %d clusters (%d persistent) over %d points; trends=%s",
        len(cluster_records), n_persist, len(combined),
        pd.Series([r["frp_trend"] for r in cluster_records]).value_counts().to_dict(),
    )
    print(
        f"[Cluster] {len(cluster_records)} clusters, {n_persist} persistent "
        f"(>= {PERSISTENCE_MIN_DAYS} days)."
    )
    return batch, cluster_records


def _dbscan_labels(coords_deg: np.ndarray) -> np.ndarray:
    if len(coords_deg) <= 1:
        return np.zeros(len(coords_deg), dtype=int)
    try:
        from sklearn.cluster import DBSCAN
    except Exception as e:  # noqa: BLE001
        logger.warning("[cluster] DBSCAN unavailable (%s) — one cluster per point", e)
        return np.arange(len(coords_deg))
    db = DBSCAN(
        eps=EPS_KM / EARTH_RADIUS_KM, min_samples=1, metric="haversine"
    )
    return db.fit_predict(np.radians(coords_deg))


# ── Backwards-compatible helpers (old persistence_tracker API) ──────────────

def track_persistence(hotspots_df, history_df=None):
    out, _ = assign_clusters(hotspots_df, history_df)
    return out


def get_persistent_sources(df):
    if df is None or "is_persistent" not in getattr(df, "columns", []):
        return pd.DataFrame()
    return df[df["is_persistent"] == 1].copy()
