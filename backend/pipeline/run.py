"""
Ingestion pipeline — standalone entrypoint
-----------------------------------------
    fetch facilities -> fetch detections -> classify (+ land cover, explain)
    -> cluster + FRP trend -> risk score -> Gemini enrichment -> persist

Runnable three ways:
    python -m pipeline.run                 # LIVE (env-driven)
    python -m pipeline.run --demo          # demo_hotspots.csv
    python -m pipeline.run --offline       # real pipeline on committed cached data
    python -m pipeline.run --days 7

The API no longer needs to run this on startup; a scheduler (pipeline.scheduler)
or cron drives it. Every run records per-source health in `source_status`
(surfaced at GET /api/health/sources).

LIVE mode is append-only: detections are UPSERTed on their dedupe_key, so
re-ingesting a window refreshes rows and keeps history for persistence/trend.
"""
from __future__ import annotations

import argparse
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from config import settings
from db.database import (
    HOTSPOT_COLUMNS,
    clear_hotspots,
    get_facilities,
    get_hotspot_history,
    init_db,
    insert_facilities,
    landcover_cache_count,
    set_source_status,
    upsert_clusters,
    upsert_hotspots,
)

logger = logging.getLogger(__name__)

_NARRATE_BUDGET = 12  # Gemini free tier ~15 req/min; rest are templated + cached
_SCENE_BUDGET = 8     # same-day Worldview snapshots read per run (highest-risk first; ~1.5 s each, cached)


# ── Offline bundle ──────────────────────────────────────────────────────────

def _load_offline_caches() -> None:
    """Seed landcover_cache / wind_cache from the committed JSON bundle."""
    from db.database import get_connection

    conn = get_connection()
    try:
        for name, table, cols in (
            ("landcover_cache.json", "landcover_cache",
             ("lat_r", "lon_r", "land_cover", "esa_code", "source", "updated_at", "mix")),
            ("wind_cache.json", "wind_cache",
             ("lat_r", "lon_r", "day", "speed_ms", "score", "source", "updated_at")),
        ):
            path = settings.offline_dir / name
            if not path.exists():
                continue
            rows = json.loads(path.read_text(encoding="utf-8"))
            placeholders = ", ".join("?" * len(cols))
            if table == "landcover_cache":
                # footprint rows replace older single-pixel samples already sitting in the table
                conn.executemany(
                    f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders}) "
                    "ON CONFLICT(lat_r, lon_r) DO UPDATE SET land_cover=excluded.land_cover, esa_code=excluded.esa_code, "
                    "source=excluded.source, updated_at=excluded.updated_at, mix=excluded.mix "
                    "WHERE excluded.source = 'stac-fp' AND COALESCE(landcover_cache.source, '') != 'stac-fp'",
                    [tuple(r.get(c) for c in cols) for r in rows],
                )
            else:
                conn.executemany(
                    f"INSERT OR IGNORE INTO {table} ({', '.join(cols)}) VALUES ({placeholders})",
                    [tuple(r.get(c) for c in cols) for r in rows],
                )
            logger.info("[offline] seeded %d rows into %s", len(rows), table)
        conn.commit()
    finally:
        conn.close()


# ── Stages ──────────────────────────────────────────────────────────────────

def _fetch_facilities(offline: bool) -> int:
    from db.database import ensure_facilities_v2
    from ingestion.osm_client import _seed_facilities, fetch_osm_facilities

    ensure_facilities_v2()  # fresh clone / container: load the committed merged-facility snapshot

    if offline:
        bundle = settings.offline_dir / "facilities.json"
        if bundle.exists():
            df = pd.DataFrame(json.loads(bundle.read_text(encoding="utf-8")))
            set_source_status("OSM", "offline",
                              f"{len(df)} facilities from committed bundle",
                              records=len(df))
        else:
            df = _seed_facilities()
            set_source_status("OSM", "offline", "seed facilities (no bundle)",
                              records=len(df))
    else:
        df = fetch_osm_facilities()
        live = len(df) > len(_seed_facilities())
        set_source_status(
            "OSM",
            "live" if live else "fallback",
            f"{len(df)} facilities" if live else "Overpass failed — seed list",
            records=len(df), ok=live,
        )
    if not df.empty:
        insert_facilities(df.to_dict("records"))

    from db.database import report_merged_facility_sources

    merged = report_merged_facility_sources()
    if merged["total"]:
        print(f"[Pipeline] Merged facility table: {merged['total']} facilities "
              f"(GEM {merged['GEM']}, OGIM {merged['OGIM']}, OSM {merged['OSM']})")
    return merged["total"] or len(df)


def _fetch_hotspots(days: int, demo: bool, offline: bool) -> tuple[pd.DataFrame, str]:
    from ingestion.seed_demo_data import load_demo_hotspots

    if offline:
        path = settings.offline_dir / "firms_archive.csv"
        if path.exists():
            df = pd.read_csv(path)
            df["acq_time"] = df.get("acq_time", "0000").astype(str).str.zfill(4)
            set_source_status("FIRMS", "offline",
                              f"{len(df)} rows from committed archive", records=len(df))
            return df.reset_index(drop=True), "offline"
        df = load_demo_hotspots()
        set_source_status("FIRMS", "offline", "archive missing — demo CSV", records=len(df))
        return df, "demo"

    if demo:
        df = load_demo_hotspots()
        set_source_status("FIRMS", "demo", f"{len(df)} demo rows", records=len(df))
        return df, "demo"

    try:
        from ingestion.firms_client import fetch_multi_source

        df = fetch_multi_source(days=days)
        set_source_status("FIRMS", "live", f"{len(df)} detections ({days}d)",
                          records=len(df), ok=True)
        return df, "live"
    except Exception as e:  # noqa: BLE001
        logger.warning("[pipeline] live FIRMS failed (%s) — demo fallback", e)
        df = load_demo_hotspots()
        set_source_status("FIRMS", "fallback", f"live failed: {e}", records=len(df))
        return df, "demo"


def _fetch_insat(hours: float = 3.0) -> pd.DataFrame:
    """Confirmed live INSAT-3DR detections (30-minute cadence); empty (and status recorded) if unavailable."""
    try:
        from ingestion import insat_live

        df = insat_live.fetch_insat(hours=hours)
        insat_live.prune()
        latest = insat_live.last_scan.strftime("%H:%MZ %d %b") if insat_live.last_scan else "n/a"
        set_source_status("INSAT-3DR", "live",
                          f"geostationary, 30-min scans; latest {latest}; {len(df)} confirmed large-fire detections in {hours:g} h "
                          "(4 km pixels: only large fires, position +-8 km)", records=len(df), ok=True)
        return df
    except Exception as e:  # noqa: BLE001
        logger.warning("[pipeline] INSAT unavailable (%s)", e)
        set_source_status("INSAT-3DR", "fallback", f"unavailable: {e}", records=0, ok=False)
        return pd.DataFrame()


def _record_enrichment_status() -> None:
    from enrichment import landcover, wind
    from llm import gemini_client

    lc_state = landcover._breaker.state
    set_source_status(
        "ESA WorldCover",
        "cache-only" if settings.offline_mode else ("live" if lc_state == "closed" else "degraded"),
        f"{landcover_cache_count()} cells cached; breaker {lc_state}",
        ok=lc_state == "closed" and not settings.offline_mode,
    )
    w_state = wind._breaker.state
    set_source_status(
        "Open-Meteo",
        "cache-only" if settings.offline_mode else ("live" if w_state == "closed" else "degraded"),
        f"breaker {w_state}",
        ok=w_state == "closed" and not settings.offline_mode,
    )
    g = gemini_client.status()
    set_source_status(
        "Gemini",
        "disabled" if not g["ready"] else ("live" if g["breaker"] != "open" else "degraded"),
        f"model {g['model']}; breaker {g['breaker']}; cache {g['cache']['entries']}",
        ok=g["ready"] and g["breaker"] != "open",
    )
    from enrichment import worldview

    wv = worldview.status()
    set_source_status(
        "NASA Worldview",
        "cache-only" if settings.offline_mode else ("live" if wv["breaker"] != "open" else "degraded"),
        f"same-day VIIRS / MODIS true-colour imagery; breaker {wv['breaker']}",
        ok=wv["breaker"] != "open" and not settings.offline_mode,
    )


def _llm_enrich(scored_df: pd.DataFrame) -> pd.DataFrame:
    if scored_df is None or scored_df.empty:
        return scored_df
    rows = scored_df.to_dict("records")

    if settings.enable_gemini and settings.gemini_ready and not settings.offline_mode:
        try:
            from llm.narrator import narrate

            ranked = sorted(range(len(rows)),
                            key=lambda i: rows[i].get("risk_score") or 0, reverse=True)
            targets = [i for i in ranked[:_NARRATE_BUDGET]
                       if rows[i].get("severity") in ("High", "Medium")]
            with ThreadPoolExecutor(max_workers=3) as pool:
                for i, note in zip(targets, pool.map(lambda i: narrate(rows[i]), targets)):
                    rows[i]["explanation"] = note["text"]
                    rows[i]["explanation_source"] = note["source"]
            gem = sum(1 for i in targets if rows[i].get("explanation_source") == "gemini")
            print(f"[Pipeline] Gemini narratives: {gem}/{len(targets)}")
        except Exception as e:  # noqa: BLE001
            print(f"[Pipeline] narrative enrichment skipped: {e}")

    if settings.enable_vision_check and not settings.offline_mode:
        try:
            from enrichment import worldview
            from llm.vision_check import cross_check, cross_check_worldview, match_images_to_rows

            def _apply(i, vc):
                rows[i]["image_path"] = vc.get("image_path")
                rows[i]["vision_agrees"] = (
                    None if vc["agrees"] is None else (1 if vc["agrees"] else 0)
                )
                rows[i]["vision_suggested_class"] = vc["suggested_class"]
                rows[i]["vision_note"] = vc["note"]

            done: set[int] = set()

            # 1. hand-supplied screenshots (highest fidelity)
            local = match_images_to_rows(rows)
            for i, (_slug, path) in local.items():
                _apply(i, cross_check(rows[i], path))
                done.add(i)

            # 2. same-day NASA Worldview imagery (VIIRS / MODIS true colour) for the highest-risk rows. Sentinel-2 is
            #    no longer used here: with a ~5-day revisit its picture rarely shows the day of the fire.
            wv = 0
            if worldview.available():
                ranked = [
                    i for i in sorted(range(len(rows)),
                                      key=lambda i: rows[i].get("risk_score") or 0,
                                      reverse=True)
                    if i not in done and rows[i].get("severity") in ("High", "Medium")
                ][:_SCENE_BUDGET]

                def _scene(i):
                    return i, worldview.get_scene(rows[i]["latitude"], rows[i]["longitude"], rows[i]["acq_date"])

                with ThreadPoolExecutor(max_workers=4) as pool:
                    fetched = list(pool.map(_scene, ranked))
                for i, scene in fetched:
                    if not scene.get("ok"):
                        continue
                    try:
                        vc = cross_check_worldview(rows[i], scene)
                    except Exception as exc:  # noqa: BLE001 - one unreadable answer must not drop the other checks
                        logger.warning("[pipeline] Worldview reading failed for row %s: %s", i, exc)
                        continue
                    _apply(i, vc)
                    rows[i]["image_source"], rows[i]["image_date"] = vc["image_source"], vc["image_date"]
                    done.add(i)
                    wv += 1

            if done:
                print(f"[Pipeline] Vision cross-checks: {len(done)} "
                      f"({len(local)} screenshot, {wv} same-day Worldview)")
        except Exception as e:  # noqa: BLE001
            print(f"[Pipeline] vision enrichment skipped: {e}")

    return pd.DataFrame(rows)


# ── Orchestrator ────────────────────────────────────────────────────────────

def run_pipeline(days: int | None = None, demo: bool = False,
                 offline: bool = False, insat_only: bool = False) -> dict:
    t0 = time.time()
    days = days or settings.firms_days
    demo = demo or settings.demo_mode
    offline = offline or settings.offline_mode
    mode = "OFFLINE" if offline else ("DEMO" if demo else "LIVE")

    init_db()
    if offline:
        _load_offline_caches()

    print(f"\n{'=' * 54}\n[Pipeline] {mode} ingestion — {days}d window")

    if insat_only:      # the 30-minute geostationary refresh: facilities and FIRMS are left to the slower run
        hotspots_df, source_label = _fetch_insat(hours=3.0), "live"
    else:
        n_fac = _fetch_facilities(offline)
        print(f"[Pipeline] Facilities: {n_fac}")
        hotspots_df, source_label = _fetch_hotspots(days, demo, offline)
        if source_label == "live":
            insat = _fetch_insat(hours=min(float(days) * 24, 12.0))
            if not insat.empty:
                hotspots_df = pd.concat([hotspots_df, insat], ignore_index=True)
                print(f"[Pipeline] + {len(insat)} INSAT-3DR detections")
    if hotspots_df is None or hotspots_df.empty:
        print("[Pipeline] No hotspots — done.")
        return {"mode": mode, "hotspots": 0, "seconds": round(time.time() - t0, 1)}
    hotspots_df = hotspots_df.copy()
    hotspots_df["source"] = source_label

    from classification.classify import classify_hotspots
    from risk.clustering import assign_clusters
    from risk.risk_score import compute_risk_scores

    fac = get_facilities()
    classified = classify_hotspots(hotspots_df, pd.DataFrame(fac) if fac else pd.DataFrame())
    print(f"[Pipeline] Classified {len(classified)}: "
          f"{classified['classification'].value_counts().to_dict()}")

    from classification.facility_baseline import assess_rows

    classified = assess_rows(classified)        # is this heat normal for THIS facility? (2024 baseline)
    hist = get_hotspot_history()
    tracked, clusters = assign_clusters(classified, pd.DataFrame(hist) if hist else None)
    upsert_clusters(clusters)

    scored = compute_risk_scores(tracked)
    if "satellite" in scored.columns:   # a 4 km pixel with +-8 km navigation error: position / class are indicative
        ins = scored["satellite"].astype(str).str.startswith("INSAT")
        if ins.any():
            scored.loc[ins, "tentative"] = 1
            scored.loc[ins, "explanation"] = scored.loc[ins, "explanation"].fillna("").astype(str) +                 " [INSAT-3DR, 4 km pixel: location +-8 km, class indicative; re-observed every 30 min.]"
    scored = _llm_enrich(scored)

    for col in HOTSPOT_COLUMNS:
        if col not in scored.columns:
            scored[col] = None
    records = scored[HOTSPOT_COLUMNS].to_dict("records")

    mv = scored["model_version"].iloc[0] if "model_version" in scored else None
    if source_label in ("demo", "offline"):
        clear_hotspots(source_label)
    result = upsert_hotspots(records, model_version=mv)
    stored = f"{result['inserted']} new, {result['updated']} refreshed"

    _record_enrichment_status()
    secs = round(time.time() - t0, 1)
    print(f"[Pipeline] Stored: {stored}\n[Pipeline] Done in {secs}s\n{'=' * 54}\n")
    return {
        "mode": mode, "source": source_label, "hotspots": len(scored),
        "clusters": len(clusters), "stored": result, "seconds": secs,
    }


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    )
    ap = argparse.ArgumentParser(description="Industrial fire ingestion pipeline")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--insat", action="store_true", help="only refresh live INSAT detections")
    ap.add_argument("--days", type=int, default=None)
    args = ap.parse_args()
    summary = run_pipeline(days=args.days, demo=args.demo, offline=args.offline, insat_only=args.insat)
    print(json.dumps(summary, default=str, indent=2))


if __name__ == "__main__":
    main()
