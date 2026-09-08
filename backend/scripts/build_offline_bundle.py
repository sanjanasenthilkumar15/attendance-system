"""
Build the committed offline bundle
----------------------------------
    python scripts/build_offline_bundle.py [--days 7]

Produces (into backend/data/offline/, which IS committed):
    firms_archive.csv      a real multi-source FIRMS snapshot
    landcover_cache.json   ESA WorldCover classes for every detection cell
    wind_cache.json        Open-Meteo wind for every detection cell/date

After this runs once online, `OFFLINE_MODE=true` executes the real pipeline
end-to-end with zero external calls.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import settings  # noqa: E402
from db.database import get_connection, init_db  # noqa: E402
from enrichment.landcover import get_land_cover  # noqa: E402
from enrichment.wind import get_wind  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("bundle")


def _export_table(table: str, out: Path) -> int:
    conn = get_connection()
    try:
        rows = [dict(r) for r in conn.execute(f"SELECT * FROM {table}")]
    finally:
        conn.close()
    out.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    args = ap.parse_args()

    init_db()
    settings.offline_dir.mkdir(parents=True, exist_ok=True)

    from ingestion.firms_client import fetch_multi_source

    log.info("Fetching FIRMS (%d days, multi-source)…", args.days)
    df = fetch_multi_source(days=args.days)
    if df.empty:
        log.error("FIRMS returned no data — bundle not built.")
        sys.exit(1)

    csv_path = settings.offline_dir / "firms_archive.csv"
    df.to_csv(csv_path, index=False)
    log.info("Wrote %s (%d rows)", csv_path.name, len(df))

    seen: set[tuple] = set()
    for i, r in enumerate(df.itertuples(), 1):
        la, lo, day = float(r.latitude), float(r.longitude), str(r.acq_date)[:10]
        if (round(la, 3), round(lo, 3)) not in seen:
            get_land_cover(la, lo)
        if (round(la, 2), round(lo, 2), day) not in seen:
            get_wind(la, lo, day)
        seen.add((round(la, 3), round(lo, 3)))
        seen.add((round(la, 2), round(lo, 2), day))
        if i % 50 == 0:
            log.info("  warmed %d/%d", i, len(df))

    # Refresh the facility set from OSM so offline classification has the same
    # dense context as a live run (not just the 17-item seed list).
    try:
        from ingestion.osm_client import fetch_osm_facilities
        from db.database import insert_facilities

        fac = fetch_osm_facilities()
        if not fac.empty:
            insert_facilities(fac.to_dict("records"))
            log.info("Refreshed facilities from OSM: %d", len(fac))
    except Exception as e:  # noqa: BLE001
        log.warning("OSM facility refresh skipped: %s", e)

    n_lc = _export_table("landcover_cache", settings.offline_dir / "landcover_cache.json")
    n_w = _export_table("wind_cache", settings.offline_dir / "wind_cache.json")
    n_f = _export_table("industrial_facilities", settings.offline_dir / "facilities.json")
    log.info("Exported landcover_cache=%d  wind_cache=%d  facilities=%d", n_lc, n_w, n_f)
    log.info("Offline bundle ready in %s", settings.offline_dir)


if __name__ == "__main__":
    main()
