"""
Multi-source facility merge
---------------------------
Combines GEM (power + oil/gas), OGIM (via Earth Engine) and OSM into one
deduplicated table and writes it to industrial_facilities_v2.

Two records are the same real facility when they are spatially close AND their
names are similar (a single criterion alone is unreliable: one big complex is
tagged at several points, and naming conventions differ per source). The
highest-priority source (GEM > OGIM > OSM) is kept as the canonical record and
absorbs missing attributes from the records it swallowed, so provenance is
never lost (`sources` lists every source that reported the facility).

Run:  python -m ingestion.facility_merge [--no-db] [--skip osm ogim gem]
"""
from __future__ import annotations

import logging
import re

import numpy as np
import pandas as pd
from rapidfuzz import fuzz
from scipy.spatial import cKDTree

from ingestion.facility_schema import (
    SOURCE_PRIORITY, UNIFIED_COLUMNS, assign_states, classifier_group, empty_frame,
)

logger = logging.getLogger(__name__)

_EARTH_R_KM = 6371.0
# Same company under a different name/acronym (facts, not fuzzy guesses).
_ALIASES = {
    "nayara": "essar", "iocl": "indian oil", "ioc": "indian oil", "bpcl": "bharat petroleum",
    "hpcl": "hindustan petroleum", "cpcl": "chennai petroleum",
}
_STOPWORDS = {"ltd", "limited", "pvt", "private", "the", "of", "and", "co", "corp", "corporation"}
_ABBREV = {"tps": "thermal power station", "stps": "super thermal power station",
           "powerplant": "power plant", "powerstation": "power station"}
# Names that say nothing about identity (OSM falls back to the facility type as the name).
_GENERIC_NAMES = {
    "", "nan", "none", "unnamed", "industrial zone", "industrial works", "works factory",
    "power plant", "power generator", "oil gas", "mining", "steel plant", "chemical cement",
    "petroleum well", "petroleum refinery", "oil refinery", "gas facility", "chemical plant",
    "industrial port", "aluminium smelter",
}
# Words that describe *kind* of facility rather than *which* one. Two names that share
# only these ("Kasaipalli Power Station" / "Chakabura Power Station") are different plants.
_DESCRIPTORS = {
    "power", "station", "plant", "plants", "thermal", "super", "refinery", "complex", "project",
    "unit", "stage", "works", "factory", "industrial", "zone", "terminal", "captive", "cogen",
    "generating", "generation", "gas", "oil", "lng", "steel", "chemical", "chemicals",
    "petrochemical", "petrochemicals", "energy", "facility", "depot",
}
# Names that agree only up to a descriptor difference can be one large complex whose
# points sit further apart, so name-confirmed pairs may be this far apart (see below).
LARGE_SITE_KM = 3.0
LARGE_SITE_SET_SCORE = 90
_FILL_COLS = ["capacity_mw", "fuel_type", "status", "state", "district", "source_id", "site_radius_km"]


def normalize_name(name) -> str:
    s = re.sub(r"[^\w ]+|_", " ", str(name or "").lower())  # \w keeps non-Latin scripts
    tokens = []
    for t in s.split():
        if t in _STOPWORDS:
            continue
        tokens.extend((_ALIASES.get(t) or _ABBREV.get(t, t)).split())
    return " ".join(tokens)


def _is_generic(norm_name: str, facility_type) -> bool:
    return norm_name in _GENERIC_NAMES or norm_name == normalize_name(facility_type)


def _same_capacity(a: float, b: float) -> bool:
    return a > 0 and b > 0 and abs(a - b) / max(a, b) <= 0.02


def _distinctive(norm_name: str) -> str:
    return " ".join(t for t in norm_name.split() if t not in _DESCRIPTORS)


def _names_match(a: str, b: str, threshold: int) -> tuple[bool, float]:
    """(same_name, score). token_sort_ratio >= threshold, and the distinctive parts must agree too."""
    score = fuzz.token_sort_ratio(a, b)
    if score < threshold:
        return False, score
    da, db = _distinctive(a), _distinctive(b)
    if da and db and fuzz.token_sort_ratio(da, db) < 60:
        return False, score
    return True, score


def deduplicate_facilities(
    df: pd.DataFrame,
    distance_threshold_km: float = 1.0,
    name_similarity_threshold: int = 70,
    return_matches: bool = False,
):
    """Collapse records that are within distance_threshold_km AND have similar names.

    A record with a generic/missing name (e.g. an unnamed OSM 'Power Plant') has no
    name evidence either way, so it merges with a spatial neighbour of the same
    facility group instead of being compared by name.

    Canonical = best source priority (GEM > OGIM > OSM), then named over generic,
    then larger capacity. Processing in that order makes the result independent of
    input order, and a record that lost a match never absorbs others (no chaining).

    Adds columns `sources` (comma-joined provenance) and `n_merged`.
    With return_matches=True also returns [(winner_row, loser_row, name_score, dist_km)].
    """
    if df.empty:
        out = df.assign(sources=pd.Series(dtype="object"), n_merged=pd.Series(dtype="int"))
        return (out, []) if return_matches else out

    d = df.reset_index(drop=True).copy()
    d["_norm"] = d["name"].map(normalize_name)
    d["_generic"] = [_is_generic(n, t) for n, t in zip(d["_norm"], d["facility_type"])]
    d["_group"] = d["facility_type"].map(classifier_group)
    d["_prio"] = d["source"].map(SOURCE_PRIORITY).fillna(9).astype(int)
    d["_cap"] = pd.to_numeric(d["capacity_mw"], errors="coerce").fillna(-1)
    d = d.sort_values(["_prio", "_generic", "_cap"], ascending=[True, True, False], kind="stable").reset_index(drop=True)

    lat, lon = d["latitude"].to_numpy(float), d["longitude"].to_numpy(float)
    xy = np.column_stack([
        _EARTH_R_KM * np.radians(lon) * np.cos(np.radians(lat)),
        _EARTH_R_KM * np.radians(lat),
    ])
    tree = cKDTree(xy)

    norms, generic, group = d["_norm"].tolist(), d["_generic"].tolist(), d["_group"].tolist()
    caps = d["_cap"].tolist()
    reach = max(distance_threshold_km, LARGE_SITE_KM)
    keep = np.ones(len(d), dtype=bool)
    absorbed: dict[int, list[int]] = {}
    matches = []
    for i in range(len(d)):
        if not keep[i]:
            continue
        for j in tree.query_ball_point(xy[i], r=reach):
            if j <= i or not keep[j]:
                continue  # j < i is already canonical or absorbed; only sweep lower-ranked records
            dist = float(np.hypot(*(xy[i] - xy[j])))
            near = dist <= distance_threshold_km
            same_name, score = _names_match(norms[i], norms[j], name_similarity_threshold)
            if generic[i] and generic[j] and group[i] != group[j]:
                same_name = False
            # Generic/missing names carry no identity evidence: merge with a same-group neighbour.
            generic_match = near and (generic[i] or generic[j]) and group[i] == group[j]
            # Large complexes (refineries, steel/power works) are tagged at points further apart
            # than distance_threshold_km; allow that only when the names clearly agree.
            large_match = (
                not near and not generic[i] and not generic[j] and group[i] == group[j]
                and fuzz.token_set_ratio(norms[i], norms[j]) >= LARGE_SITE_SET_SCORE
                and _names_match(norms[i], norms[j], 0)[0]
            )
            # Identical capacity (both known, within 2%) on the same kind of facility within reach is
            # strong evidence of one plant even when the names differ ("Hazira Power Plant" 515 MW vs
            # "Hazira (Essar) power station" 515 MW). The distinctive name parts must still not clash.
            capacity_match = (
                group[i] == group[j] and not generic[i] and not generic[j]
                and _same_capacity(caps[i], caps[j]) and _names_match(norms[i], norms[j], 0)[0]
            )
            if (near and same_name) or generic_match or large_match or capacity_match:
                keep[j] = False
                absorbed.setdefault(i, []).append(j)
                if return_matches:
                    matches.append((i, j, score, dist))

    # Enrich canonical records from what they absorbed; keep full provenance.
    d["sources"] = d["source"]
    d["n_merged"] = 1
    for i, losers in absorbed.items():
        for j in losers:
            for c in _FILL_COLS:
                if pd.isna(d.at[i, c]) or d.at[i, c] in ("", None):
                    d.at[i, c] = d.at[j, c]
            d.at[i, "is_flaring_site"] = bool(d.at[i, "is_flaring_site"] or d.at[j, "is_flaring_site"])
        d.at[i, "sources"] = ",".join(sorted({d.at[i, "source"], *(d.at[j, "source"] for j in losers)}))
        d.at[i, "n_merged"] = 1 + len(losers)

    out = d[keep].drop(columns=["_norm", "_generic", "_group", "_prio", "_cap"]).reset_index(drop=True)
    if return_matches:
        cols = ["name", "facility_type", "source", "latitude", "longitude"]
        pairs = [(d.loc[i, cols].to_dict(), d.loc[j, cols].to_dict(), s, dist) for i, j, s, dist in matches]
        return out, pairs
    return out


def build_unified_facilities(skip: set[str] = frozenset(), **dedupe_kwargs):
    """Load every source independently, merge, assign states, dedupe.

    Returns (deduped_df, report) where report has per-source status/counts and
    before/after totals. A failing source never stops the others.
    """
    from ingestion.gem_client import load_gem_facilities
    from ingestion.ogim_client import load_ogim_facilities
    from ingestion.osm_client import load_osm_facilities

    loaders = {"gem": load_gem_facilities, "ogim": load_ogim_facilities, "osm": load_osm_facilities}
    parts, status = [], {}
    for key, fn in loaders.items():
        if key in skip:
            status[key] = {"status": "skipped (by request)", "rows": 0}
            continue
        try:
            part = fn()
        except Exception as exc:  # noqa: BLE001
            logger.error("[merge] %s loader crashed: %s", key, exc)
            status[key] = {"status": f"FAILED: {exc}", "rows": 0}
            continue
        status[key] = {"status": "ok" if len(part) else "EMPTY (see log above)", "rows": len(part)}
        if len(part):
            status[key]["by_source"] = part["source"].value_counts().to_dict()
            parts.append(part)

    if not parts:
        return empty_frame(), {"sources": status, "before": 0, "after": 0}
    merged = pd.concat(parts, ignore_index=True)
    # OSM's addr:state is sparse/inconsistent (and Bangladeshi divisions etc. would pass for
    # states), so for OSM the boundary polygons are the authority, not the tags.
    merged.loc[merged["source"] == "OSM", "state"] = None
    merged = assign_states(merged)
    # OSM is queried by bounding box, which also sweeps in Bangladesh, Myanmar, Nepal,
    # Pakistan, Bhutan and China. GEM/OGIM are already country-filtered; for OSM a
    # point outside every Indian state polygon is not an Indian facility.
    foreign = merged["state"].isna() & (merged["source"] == "OSM")
    if foreign.any():
        logger.info("[merge] dropped %d OSM records outside India's state boundaries", int(foreign.sum()))
        status["osm"]["dropped_non_india"] = int(foreign.sum())
        merged = merged[~foreign].reset_index(drop=True)
    deduped = deduplicate_facilities(merged, **dedupe_kwargs)
    return deduped, {"sources": status, "before": len(merged), "after": len(deduped)}


def write_to_db(df: pd.DataFrame) -> int:
    from db.database import init_db, replace_facilities_v2

    init_db()
    return replace_facilities_v2(df.to_dict("records"))


def main(argv=None) -> None:
    import argparse

    ap = argparse.ArgumentParser(description="Build the unified industrial_facilities_v2 table")
    ap.add_argument("--no-db", action="store_true", help="dry run: don't write to the database")
    ap.add_argument("--no-snapshot", action="store_true", help="don't refresh data/offline/facilities_v2.json")
    ap.add_argument("--skip", nargs="*", default=[], choices=["gem", "ogim", "osm"])
    ap.add_argument("--distance-km", type=float, default=1.0)
    ap.add_argument("--name-threshold", type=int, default=70)
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    df, report = build_unified_facilities(
        skip=set(args.skip),
        distance_threshold_km=args.distance_km,
        name_similarity_threshold=args.name_threshold,
    )
    print("\n=== Source status ===")
    for k, v in report["sources"].items():
        print(f"  {k:5s} {v['status']:28s} rows={v['rows']} {v.get('by_source', '')}")
    print(f"\nBefore dedupe: {report['before']}   After: {report['after']}")
    if not df.empty and not args.no_db:
        print(f"Wrote {write_to_db(df)} rows to industrial_facilities_v2")
        if not args.no_snapshot:
            from db.database import export_facilities_v2_snapshot

            print(f"Snapshot: {export_facilities_v2_snapshot()} rows -> data/offline/facilities_v2.json")


if __name__ == "__main__":
    main()
