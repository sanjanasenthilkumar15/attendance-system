"""
SQLite persistence layer
------------------------
Design goals for the production build:

  * Append-only history  — detections are UPSERTed on a natural `dedupe_key`
    (rounded lat/lon + acq_date + satellite), so re-ingesting the same window
    refreshes rows instead of duplicating them, and old rows survive for
    persistence / FRP-trend analysis.
  * Cheap reads          — compound + spatial-ish indexes; the API serves an
    "active" window (last N days) rather than the whole table.
  * Self-migrating       — `init_db()` adds any missing columns/tables in place,
    so an existing fire_monitor.db upgrades without a manual migration.
  * Offline-friendly     — land-cover and wind lookups are cached in tables that
    the pipeline reads first and only fills on a miss.

Backwards-compatible function names (get_hotspots, insert_hotspots,
insert_facilities, clear_hotspots, get_stats, get_connection, init_db) are kept
so existing callers keep working while the pipeline is migrated.
"""
from __future__ import annotations

import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

# Overridable for containers (shared volume) — defaults to backend/fire_monitor.db
DB_PATH = Path(os.getenv("DB_PATH") or (Path(__file__).parent.parent / "fire_monitor.db"))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

# ── Full ordered list of writable hotspot columns (excludes id / created_at) ──
HOTSPOT_COLUMNS: list[str] = [
    "latitude", "longitude", "brightness", "frp", "confidence",
    "acq_date", "acq_time", "satellite", "instrument",
    "classification", "confidence_score", "tentative", "risk_score", "severity",
    "nearest_facility_id", "nearest_facility_name", "nearest_facility_type",
    "nearest_facility_dist_km",
    "is_persistent", "source", "land_cover",
    # ── production additions ──
    "wind_speed_ms", "wind_direction_deg", "wind_score",
    "explanation", "explanation_source",
    "frp_trend", "cluster_id",
    "image_path", "vision_agrees", "vision_suggested_class", "vision_note", "image_source", "image_date",
    "baseline_status", "baseline_note",
    "dedupe_key", "ingested_at", "model_version",
]


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# ── Schema ───────────────────────────────────────────────────────────────────

_SCHEMA = """
CREATE TABLE IF NOT EXISTS hotspots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    brightness REAL,
    frp REAL,
    confidence TEXT,
    acq_date TEXT,
    acq_time TEXT,
    satellite TEXT,
    instrument TEXT,
    classification TEXT DEFAULT 'Unclassified Thermal Anomaly',
    confidence_score REAL DEFAULT 0,
    risk_score REAL DEFAULT 0,
    severity TEXT DEFAULT 'Low',
    nearest_facility_id INTEGER,
    nearest_facility_name TEXT,
    nearest_facility_dist_km REAL,
    is_persistent INTEGER DEFAULT 0,
    source TEXT DEFAULT 'live',
    land_cover TEXT,
    wind_speed_ms REAL,
    wind_direction_deg REAL,
    wind_score REAL,
    explanation TEXT,
    explanation_source TEXT,
    frp_trend TEXT,
    cluster_id INTEGER,
    image_path TEXT,
    vision_agrees INTEGER,
    vision_suggested_class TEXT,
    vision_note TEXT,
    image_source TEXT,
    image_date TEXT,
    baseline_status TEXT,
    baseline_note TEXT,
    dedupe_key TEXT,
    ingested_at TEXT,
    model_version TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS industrial_facilities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    facility_type TEXT,
    latitude REAL,
    longitude REAL,
    osm_id TEXT,
    tags TEXT,
    geom_wkt TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS industrial_facilities_v2 (
    facility_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    facility_type TEXT NOT NULL,
    capacity_mw REAL,
    fuel_type TEXT,
    status TEXT,
    state TEXT,
    district TEXT,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    geom_wkt TEXT NOT NULL,          -- SQLite has no GEOMETRY type; WKT until a PostGIS migration
    source TEXT NOT NULL,            -- canonical record's source: GEM_power | GEM_oilgas | OGIM | OSM
    source_id TEXT,
    sources TEXT,                    -- every source that reported this facility (post-dedupe provenance)
    is_flaring_site INTEGER DEFAULT 0,
    site_radius_km REAL,             -- how far from the point a detection still counts as "on site"
    last_updated TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS clusters (
    cluster_id INTEGER PRIMARY KEY,
    center_lat REAL,
    center_lon REAL,
    first_seen TEXT,
    last_seen TEXT,
    unique_days INTEGER DEFAULT 0,
    n_detections INTEGER DEFAULT 0,
    mean_frp REAL,
    max_frp REAL,
    frp_trend TEXT,
    dominant_classification TEXT,
    nearest_facility_name TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS landcover_cache (
    lat_r REAL NOT NULL,
    lon_r REAL NOT NULL,
    land_cover TEXT,
    esa_code INTEGER,
    source TEXT,
    updated_at TEXT,
    mix TEXT,                        -- JSON {land-cover class: fraction of the ~375 m footprint}
    PRIMARY KEY (lat_r, lon_r)
);

CREATE TABLE IF NOT EXISTS wind_cache (
    lat_r REAL NOT NULL,
    lon_r REAL NOT NULL,
    day TEXT NOT NULL,
    speed_ms REAL,
    direction_deg REAL,
    score REAL,
    source TEXT,
    updated_at TEXT,
    PRIMARY KEY (lat_r, lon_r, day)
);

CREATE TABLE IF NOT EXISTS feedback (
    hotspot_id INTEGER PRIMARY KEY,
    dedupe_key TEXT,
    latitude REAL,
    longitude REAL,
    acq_date TEXT,
    classification TEXT,
    nearest_facility_name TEXT,
    verdict TEXT NOT NULL,          -- confirmed | false_alarm | wrong_class
    correct_class TEXT,
    note TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS source_status (
    source TEXT PRIMARY KEY,
    status TEXT,
    detail TEXT,
    records INTEGER,
    last_ok TEXT,
    last_attempt TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS ingestion_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ingested_at TEXT DEFAULT (datetime('now')),
    source TEXT,
    records_added INTEGER,
    status TEXT
);
"""

_INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hotspots_dedupe ON hotspots(dedupe_key)",
    "CREATE INDEX IF NOT EXISTS idx_hotspots_acqdate ON hotspots(acq_date)",
    "CREATE INDEX IF NOT EXISTS idx_hotspots_src_date_risk ON hotspots(source, acq_date, risk_score)",
    "CREATE INDEX IF NOT EXISTS idx_hotspots_cluster ON hotspots(cluster_id)",
    "CREATE INDEX IF NOT EXISTS idx_hotspots_severity ON hotspots(severity)",
    "CREATE INDEX IF NOT EXISTS idx_facilities_ll ON industrial_facilities(latitude, longitude)",
    "CREATE INDEX IF NOT EXISTS idx_facilities_v2_ll ON industrial_facilities_v2(latitude, longitude)",
    "CREATE INDEX IF NOT EXISTS idx_facilities_v2_state ON industrial_facilities_v2(state)",
]


def _migrate(conn: sqlite3.Connection) -> None:
    """Add any columns introduced after a DB was first created."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(hotspots)")}
    wanted = {
        "wind_speed_ms": "REAL", "wind_direction_deg": "REAL", "wind_score": "REAL",
        "explanation": "TEXT", "explanation_source": "TEXT",
        "frp_trend": "TEXT", "cluster_id": "INTEGER",
        "image_path": "TEXT", "vision_agrees": "INTEGER",
        "vision_suggested_class": "TEXT", "vision_note": "TEXT",
        "image_source": "TEXT", "image_date": "TEXT",
        "baseline_status": "TEXT", "baseline_note": "TEXT",
        "dedupe_key": "TEXT", "ingested_at": "TEXT", "model_version": "TEXT",
        "land_cover": "TEXT",
        "tentative": "INTEGER", "nearest_facility_type": "TEXT",
    }
    for col, decl in wanted.items():
        if col not in existing:
            conn.execute(f"ALTER TABLE hotspots ADD COLUMN {col} {decl}")
            logger.info("[DB] migrated: added hotspots.%s", col)
    lc_existing = {row["name"] for row in conn.execute("PRAGMA table_info(landcover_cache)")}
    if lc_existing and "mix" not in lc_existing:
        conn.execute("ALTER TABLE landcover_cache ADD COLUMN mix TEXT")
        logger.info("[DB] migrated: added landcover_cache.mix")
    v2_existing = {row["name"] for row in conn.execute("PRAGMA table_info(industrial_facilities_v2)")}
    if v2_existing and "site_radius_km" not in v2_existing:
        conn.execute("ALTER TABLE industrial_facilities_v2 ADD COLUMN site_radius_km REAL")
        logger.info("[DB] migrated: added industrial_facilities_v2.site_radius_km")
    wind_existing = {row["name"] for row in conn.execute("PRAGMA table_info(wind_cache)")}
    if "direction_deg" not in wind_existing:
        conn.execute("ALTER TABLE wind_cache ADD COLUMN direction_deg REAL")
        logger.info("[DB] migrated: added wind_cache.direction_deg")


def init_db() -> None:
    conn = get_connection()
    try:
        conn.executescript(_SCHEMA)
        _migrate(conn)
        for stmt in _INDEXES:
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError as e:
                # Unique index can fail if legacy rows share a NULL/blank key;
                # backfill those and retry once.
                if "idx_hotspots_dedupe" in stmt and "not unique" in str(e).lower():
                    _backfill_dedupe_keys(conn)
                    conn.execute(stmt)
                else:
                    logger.warning("[DB] index skipped: %s (%s)", stmt, e)
        conn.commit()
    finally:
        conn.close()
    print(f"[DB] Initialized at {DB_PATH}")


def _backfill_dedupe_keys(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        "SELECT id, latitude, longitude, acq_date, satellite, instrument "
        "FROM hotspots WHERE dedupe_key IS NULL OR dedupe_key = ''"
    ).fetchall()
    for r in rows:
        conn.execute(
            "UPDATE hotspots SET dedupe_key = ? WHERE id = ?",
            (compute_dedupe_key(dict(r)), r["id"]),
        )
    logger.info("[DB] backfilled %d dedupe keys", len(rows))


# ── Keys / helpers ───────────────────────────────────────────────────────────

def compute_dedupe_key(rec: dict) -> str:
    """Natural key for a detection: ~11 m grid + date + platform."""
    try:
        lat = round(float(rec.get("latitude", 0.0)), 4)
        lon = round(float(rec.get("longitude", 0.0)), 4)
    except (TypeError, ValueError):
        lat = lon = 0.0
    date = str(rec.get("acq_date") or "")
    sat = str(rec.get("satellite") or "")
    inst = str(rec.get("instrument") or "")
    return f"{lat:.4f}|{lon:.4f}|{date}|{sat}|{inst}"


# ── Facilities ───────────────────────────────────────────────────────────────

def insert_facilities(records: list[dict]) -> int:
    if not records:
        return 0
    conn = get_connection()
    try:
        cur = conn.executemany(
            """
            INSERT OR IGNORE INTO industrial_facilities
                (name, facility_type, latitude, longitude, osm_id, tags, geom_wkt)
            VALUES
                (:name, :facility_type, :latitude, :longitude, :osm_id, :tags, :geom_wkt)
            """,
            records,
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def get_facilities(limit: int = 5000) -> list[dict]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM industrial_facilities LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _apply_facility_corrections(rows: list[dict]) -> None:
    """Fix known-wrong source coordinates (data/facility_corrections.json) so a rebuild from the raw sources keeps
    the fix. Matched by exact name; each entry records why it was changed."""
    import json

    path = Path(__file__).parent.parent / "data" / "facility_corrections.json"
    try:
        fixes = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    by_name = {f["name"]: f for f in fixes}
    for r in rows:
        f = by_name.get(r["name"])
        if f:
            r["latitude"], r["longitude"] = float(f["latitude"]), float(f["longitude"])
            r["geom_wkt"] = f"POINT({r['longitude']} {r['latitude']})"


def replace_facilities_v2(records: list[dict]) -> int:
    """Atomically replace industrial_facilities_v2 with a freshly merged set."""
    import math

    def _clean(v):
        return None if isinstance(v, float) and math.isnan(v) else v

    rows = []
    for r in records:
        lat, lon = float(r["latitude"]), float(r["longitude"])
        name = (r.get("name") or "").strip() or f"{r['facility_type']} ({r['source']}:{r.get('source_id') or '?'})"
        rows.append({
            "name": name, "facility_type": r["facility_type"],
            "capacity_mw": _clean(r.get("capacity_mw")), "fuel_type": _clean(r.get("fuel_type")),
            "status": _clean(r.get("status")), "state": _clean(r.get("state")),
            "district": _clean(r.get("district")), "latitude": lat, "longitude": lon,
            "geom_wkt": f"POINT({lon} {lat})", "source": r["source"],
            "source_id": None if _clean(r.get("source_id")) is None else str(r["source_id"]),
            "sources": r.get("sources") or r["source"],
            "is_flaring_site": int(bool(r.get("is_flaring_site"))), "last_updated": _utcnow(),
            "site_radius_km": _clean(r.get("site_radius_km")),
        })
    _apply_facility_corrections(rows)
    conn = get_connection()
    try:
        with conn:  # one transaction: readers never see an empty/half-written table
            conn.execute("DELETE FROM industrial_facilities_v2")
            conn.executemany(
                """
                INSERT INTO industrial_facilities_v2
                    (name, facility_type, capacity_mw, fuel_type, status, state, district,
                     latitude, longitude, geom_wkt, source, source_id, sources,
                     is_flaring_site, last_updated, site_radius_km)
                VALUES
                    (:name, :facility_type, :capacity_mw, :fuel_type, :status, :state, :district,
                     :latitude, :longitude, :geom_wkt, :source, :source_id, :sources,
                     :is_flaring_site, :last_updated, :site_radius_km)
                """,
                rows,
            )
        return len(rows)
    finally:
        conn.close()


FACILITIES_V2_SNAPSHOT = Path(__file__).parent.parent / "data" / "offline" / "facilities_v2.json"
_SNAPSHOT_ATTRIBUTION = (
    "Merged from Global Energy Monitor trackers (CC BY 4.0, globalenergymonitor.org), OGIM v2.7 "
    "(Environmental Defense Fund, CC BY 4.0, via Google Earth Engine community catalog), OpenStreetMap "
    "(c) OpenStreetMap contributors, ODbL, and geoBoundaries state boundaries (CC BY 4.0)."
)


def export_facilities_v2_snapshot(path: Path | None = None) -> int:
    """Write industrial_facilities_v2 to a committed JSON snapshot so a fresh clone / container has it."""
    import json

    path = Path(path or FACILITIES_V2_SNAPSHOT)
    drop = {"facility_id", "geom_wkt", "last_updated"}
    rows = [{k: v for k, v in r.items() if k not in drop} for r in get_facilities_v2()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"attribution": _SNAPSHOT_ATTRIBUTION, "built": _utcnow(), "count": len(rows), "facilities": rows},
                   ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return len(rows)


def ensure_facilities_v2(path: Path | None = None) -> int:
    """If industrial_facilities_v2 is empty, load the committed snapshot. Returns rows loaded (0 if
    the table already had data or no snapshot exists)."""
    import json

    init_db()  # idempotent; a brand-new database has no tables yet
    if get_facilities_v2(limit=1):
        return 0
    path = Path(path or FACILITIES_V2_SNAPSHOT)
    if not path.exists():
        return 0
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows = payload["facilities"] if isinstance(payload, dict) else payload
        n = replace_facilities_v2(rows)
        logger.info("[DB] loaded %d merged facilities from snapshot %s", n, path.name)
        return n
    except Exception as exc:  # noqa: BLE001 - never block startup on a bad snapshot
        logger.warning("[DB] could not load facilities snapshot %s: %s", path, exc)
        return 0


def merged_facility_source_counts() -> dict:
    """How many merged facilities each source reported (a facility seen by two sources counts for both),
    plus the total. Drives the dashboard's data-source status and the chatbot's answers."""
    rows = get_facilities_v2()
    out = {"GEM": 0, "OGIM": 0, "OSM": 0, "total": len(rows)}
    for r in rows:
        seen = {s.strip() for s in str(r.get("sources") or r.get("source") or "").split(",")}
        out["GEM"] += any(s.startswith("GEM") for s in seen)
        out["OGIM"] += "OGIM" in seen
        out["OSM"] += "OSM" in seen
    return out


def report_merged_facility_sources() -> dict:
    """Register GEM and OGIM in the source-status panel and describe OSM's role in the merged table,
    so /health/sources (and Pyro) reflect where the facilities really come from."""
    c = merged_facility_source_counts()
    if not c["total"]:
        return c
    set_source_status("GEM trackers", "offline",
                      f"{c['GEM']} plants and mines (power, oil & gas, steel, cement, coal) — merged snapshot",
                      records=c["GEM"])
    set_source_status("OGIM", "offline",
                      f"{c['OGIM']} refineries, LNG terminals and flaring sites — merged snapshot",
                      records=c["OGIM"])
    return c


def get_facilities_merged() -> list[dict]:
    """Rows for the map/API: the merged multi-source table when available, else the OSM-only table
    (normalised to the same keys)."""
    ensure_facilities_v2()
    rows = get_facilities_v2()
    if rows:
        return rows
    return [
        {**r, "facility_id": r["id"], "source": "OSM", "sources": "OSM", "source_id": r.get("osm_id"),
         "is_flaring_site": 0, "capacity_mw": None, "state": None}
        for r in get_facilities()
    ]


def get_facilities_v2(limit: int = 50000) -> list[dict]:
    """Merged facilities; [] if the table is missing or empty (caller falls back to OSM-only)."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM industrial_facilities_v2 LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()


# ── Hotspots: write ──────────────────────────────────────────────────────────

def clear_hotspots(source: str | None = None) -> None:
    """Legacy helper — still used by demo mode. Live pipeline now UPSERTs."""
    conn = get_connection()
    try:
        if source:
            conn.execute("DELETE FROM hotspots WHERE source = ?", (source,))
        else:
            conn.execute("DELETE FROM hotspots")
        conn.commit()
    finally:
        conn.close()


def upsert_hotspots(records: list[dict], model_version: str | None = None) -> dict:
    """
    Insert or refresh detections keyed on `dedupe_key`.
    Returns {"inserted": n, "updated": m}.
    """
    if not records:
        return {"inserted": 0, "updated": 0}

    now = _utcnow()
    prepared: list[dict] = []
    for rec in records:
        row = {col: rec.get(col) for col in HOTSPOT_COLUMNS}
        row["dedupe_key"] = rec.get("dedupe_key") or compute_dedupe_key(rec)
        row["ingested_at"] = now
        if model_version and not row.get("model_version"):
            row["model_version"] = model_version
        prepared.append(row)

    cols = HOTSPOT_COLUMNS
    placeholders = ", ".join(f":{c}" for c in cols)
    update_set = ", ".join(
        f"{c}=excluded.{c}" for c in cols if c not in ("dedupe_key",)
    )
    sql = (
        f"INSERT INTO hotspots ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT(dedupe_key) DO UPDATE SET {update_set}"
    )

    conn = get_connection()
    try:
        before = conn.execute("SELECT COUNT(*) FROM hotspots").fetchone()[0]
        conn.executemany(sql, prepared)
        conn.commit()
        after = conn.execute("SELECT COUNT(*) FROM hotspots").fetchone()[0]
    finally:
        conn.close()

    inserted = after - before
    updated = len(prepared) - inserted
    return {"inserted": inserted, "updated": max(updated, 0)}


def insert_hotspots(records: list[dict]) -> int:
    """Backwards-compatible alias — now an UPSERT."""
    result = upsert_hotspots(records)
    return result["inserted"] + result["updated"]


# ── Hotspots: read ───────────────────────────────────────────────────────────

def _query_hotspots(where: str, params: list, limit: int) -> list[dict]:
    conn = get_connection()
    try:
        rows = conn.execute(
            f"SELECT * FROM hotspots WHERE {where} ORDER BY risk_score DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_hotspots(
    classification: str | None = None,
    severity: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    source: str | None = None,
    limit: int = 2000,
) -> list[dict]:
    where = "1=1"
    params: list = []
    if classification:
        where += " AND classification = ?"
        params.append(classification)
    if severity:
        where += " AND severity = ?"
        params.append(severity)
    if date_from:
        where += " AND acq_date >= ?"
        params.append(date_from)
    if date_to:
        where += " AND acq_date <= ?"
        params.append(date_to)
    if source:
        where += " AND source = ?"
        params.append(source)
    return _query_hotspots(where, params, limit)


def get_active_hotspots(
    days: int = 7,
    source: str | None = None,
    classification: str | None = None,
    severity: str | None = None,
    limit: int = 5000,
) -> list[dict]:
    """Detections from the last `days` calendar days (the API's default view)."""
    where = "acq_date >= date('now', ?)"
    params: list = [f"-{int(days)} days"]
    if source:
        where += " AND source = ?"
        params.append(source)
    if classification:
        where += " AND classification = ?"
        params.append(classification)
    if severity:
        where += " AND severity = ?"
        params.append(severity)
    return _query_hotspots(where, params, limit)


def get_hotspot_history(limit: int = 20000) -> list[dict]:
    """Full history (used by clustering / persistence / trend)."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, latitude, longitude, acq_date, frp, classification, "
            "cluster_id, source FROM hotspots ORDER BY acq_date DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ── Clusters ─────────────────────────────────────────────────────────────────

def upsert_clusters(records: list[dict]) -> int:
    if not records:
        return 0
    now = _utcnow()
    cols = [
        "cluster_id", "center_lat", "center_lon", "first_seen", "last_seen",
        "unique_days", "n_detections", "mean_frp", "max_frp", "frp_trend",
        "dominant_classification", "nearest_facility_name", "updated_at",
    ]
    prepared = [{**{c: r.get(c) for c in cols}, "updated_at": now} for r in records]
    placeholders = ", ".join(f":{c}" for c in cols)
    update_set = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "cluster_id")
    conn = get_connection()
    try:
        conn.executemany(
            f"INSERT INTO clusters ({', '.join(cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(cluster_id) DO UPDATE SET {update_set}",
            prepared,
        )
        conn.commit()
        return len(prepared)
    finally:
        conn.close()


def get_clusters(limit: int = 5000) -> list[dict]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM clusters ORDER BY last_seen DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


EPISODE_GAP_HOURS = 72  # detections of one site separated by more than this are different events


VERDICTS = ("confirmed", "false_alarm", "wrong_class")
_FEEDBACK_DDL = (
    "CREATE TABLE IF NOT EXISTS feedback (hotspot_id INTEGER PRIMARY KEY, dedupe_key TEXT, latitude REAL, longitude REAL, "
    "acq_date TEXT, classification TEXT, nearest_facility_name TEXT, verdict TEXT NOT NULL, correct_class TEXT, note TEXT, "
    "created_at TEXT DEFAULT (datetime('now')))"
)


def set_feedback(hotspot_id: int, verdict: str, correct_class: str | None = None, note: str | None = None) -> dict | None:
    """Operator verdict on one detection (one per detection; a new verdict replaces the old one)."""
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}")
    conn = get_connection()
    try:
        conn.execute(_FEEDBACK_DDL)          # a database created before this feature still works
        r = conn.execute("SELECT * FROM hotspots WHERE id = ?", (hotspot_id,)).fetchone()
        if not r:
            return None
        conn.execute(
            "INSERT INTO feedback (hotspot_id, dedupe_key, latitude, longitude, acq_date, classification, "
            "nearest_facility_name, verdict, correct_class, note, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(hotspot_id) DO UPDATE SET verdict=excluded.verdict, correct_class=excluded.correct_class, "
            "note=excluded.note, created_at=excluded.created_at, classification=excluded.classification",
            (hotspot_id, r["dedupe_key"], r["latitude"], r["longitude"], r["acq_date"], r["classification"],
             r["nearest_facility_name"], verdict, correct_class if verdict == "wrong_class" else None,
             (note or "")[:300] or None, _utcnow()),
        )
        conn.commit()
        return dict(conn.execute("SELECT * FROM feedback WHERE hotspot_id = ?", (hotspot_id,)).fetchone())
    finally:
        conn.close()


def delete_feedback(hotspot_id: int) -> None:
    conn = get_connection()
    try:
        conn.execute(_FEEDBACK_DDL)
        conn.execute("DELETE FROM feedback WHERE hotspot_id = ?", (hotspot_id,))
        conn.commit()
    finally:
        conn.close()


def get_feedback_map() -> dict[int, dict]:
    conn = get_connection()
    try:
        return {r["hotspot_id"]: dict(r) for r in conn.execute("SELECT * FROM feedback")}
    except sqlite3.OperationalError:
        return {}
    finally:
        conn.close()


def get_feedback_summary() -> dict:
    """Counts of operator verdicts, overall and per model class."""
    rows = list(get_feedback_map().values())
    per: dict[str, dict] = {}
    for r in rows:
        d = per.setdefault(r["classification"] or "?", {"confirmed": 0, "false_alarm": 0, "wrong_class": 0})
        d[r["verdict"]] += 1
    n = len(rows)
    ok = sum(1 for r in rows if r["verdict"] == "confirmed")
    return {"reviewed": n, "confirmed": ok, "false_alarm": sum(1 for r in rows if r["verdict"] == "false_alarm"),
            "wrong_class": sum(1 for r in rows if r["verdict"] == "wrong_class"),
            "confirmed_pct": round(100 * ok / n, 1) if n else None, "by_class": per}


def get_hotspot(hotspot_id: int) -> dict | None:
    conn = get_connection()
    try:
        r = conn.execute("SELECT * FROM hotspots WHERE id = ?", (hotspot_id,)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def get_frp_series(hotspot_id: int, hours: int = 36, radius_deg: float = 0.12) -> dict | None:
    """FRP over time at one location: every detection within ~13 km of the selected one in the `hours` before its
    acquisition (INSAT scans every 30 min, FIRMS passes as sparser points). Sorted oldest first."""
    from datetime import datetime, timedelta

    conn = get_connection()
    try:
        r = conn.execute("SELECT latitude, longitude, acq_date, acq_time, satellite FROM hotspots WHERE id = ?", (hotspot_id,)).fetchone()
        if not r:
            return None
        t1 = datetime.strptime(f"{r['acq_date']} {str(r['acq_time']).zfill(4)}", "%Y-%m-%d %H%M")
        t0 = t1 - timedelta(hours=hours)
        rows = conn.execute(
            "SELECT id, acq_date, acq_time, frp, satellite FROM hotspots WHERE ABS(latitude-?) <= ? AND ABS(longitude-?) <= ? "
            "AND acq_date >= ? AND acq_date <= ? AND frp IS NOT NULL",
            (r["latitude"], radius_deg, r["longitude"], radius_deg, t0.strftime("%Y-%m-%d"), t1.strftime("%Y-%m-%d")),
        ).fetchall()
    finally:
        conn.close()
    pts = {}
    for x in rows:
        t = datetime.strptime(f"{x['acq_date']} {str(x['acq_time']).zfill(4)}", "%Y-%m-%d %H%M")
        if not (t0 <= t <= t1):
            continue
        key = (t, str(x["satellite"]).startswith("INSAT"))
        cur = pts.get(key)                       # several pixels in one scan: the brightest represents the site
        if cur is None or x["frp"] > cur["frp"]:
            pts[key] = {"t": t.strftime("%Y-%m-%dT%H:%MZ"), "frp": round(float(x["frp"]), 1),
                        "sensor": "INSAT" if key[1] else "FIRMS", "id": x["id"]}
    series = sorted(pts.values(), key=lambda d: d["t"])
    return {"hotspot_id": hotspot_id, "hours": hours, "series": series,
            "insat_points": sum(1 for d in series if d["sensor"] == "INSAT")}


def get_hazard_context(hotspot_id: int) -> dict | None:
    """Everything the site-level hazard needs for a selected detection.

    A site (cluster) can be re-detected for years, so the hazard is shared by the detections of one
    *episode*: the run of the site's detections around the selected one with no gap longer than
    EPISODE_GAP_HOURS. All detections of an episode resolve to the same context (site centre, time of the
    episode's latest detection, worst severity at that moment) and therefore to the same zone, while an
    unrelated detection months later gets its own."""
    from datetime import datetime, timedelta

    rank = {"Low": 0, "Medium": 1, "High": 2}

    def when(date, tm):
        t = str(tm or "0").strip().zfill(4)[-4:]
        return datetime.strptime(str(date)[:10], "%Y-%m-%d") + timedelta(hours=min(int(t[:2]), 23), minutes=min(int(t[2:]), 59))

    conn = get_connection()
    try:
        h = conn.execute(
            "SELECT id, cluster_id, latitude, longitude, acq_date, acq_time, severity FROM hotspots WHERE id = ?",
            (hotspot_id,),
        ).fetchone()
        if not h:
            return None
        ctx = {"hotspot_id": h["id"], "cluster_id": h["cluster_id"], "lat": h["latitude"], "lon": h["longitude"],
               "acq_date": h["acq_date"], "acq_time": h["acq_time"], "severity": h["severity"] or "Low",
               "n_detections": 1, "scope": "detection"}
        cid = h["cluster_id"]
        if cid is None or cid < 0:
            return ctx
        c = conn.execute("SELECT center_lat, center_lon FROM clusters WHERE cluster_id = ?", (cid,)).fetchone()
        rows = conn.execute(
            "SELECT acq_date, acq_time, severity FROM hotspots WHERE cluster_id = ? ORDER BY acq_date, acq_time", (cid,)
        ).fetchall()
        if not c or c["center_lat"] is None or not rows:
            return ctx
        stamps = [(when(r["acq_date"], r["acq_time"]), r) for r in rows]
        me = when(h["acq_date"], h["acq_time"])
        # grow the episode outwards from the selected detection while gaps stay within the limit
        gap = timedelta(hours=EPISODE_GAP_HOURS)
        ts = sorted({t for t, _ in stamps})
        k = ts.index(me)
        lo = hi = k
        while lo > 0 and ts[lo] - ts[lo - 1] <= gap:
            lo -= 1
        while hi < len(ts) - 1 and ts[hi + 1] - ts[hi] <= gap:
            hi += 1
        start, end = ts[lo], ts[hi]
        members = [(t, r) for t, r in stamps if start <= t <= end]
        latest = [r for t, r in members if t == end]
        ctx.update(
            lat=c["center_lat"], lon=c["center_lon"],
            acq_date=end.strftime("%Y-%m-%d"), acq_time=end.strftime("%H%M"),
            severity=max((r["severity"] or "Low" for r in latest), key=lambda s: rank.get(s, 0)),
            n_detections=len(members), scope="site",
            episode={"first": start.strftime("%Y-%m-%dT%H:%MZ"), "last": end.strftime("%Y-%m-%dT%H:%MZ"), "n": len(members)},
        )
        return ctx
    finally:
        conn.close()


# ── Enrichment caches ────────────────────────────────────────────────────────

def landcover_cache_get(lat_r: float, lon_r: float) -> dict | None:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM landcover_cache WHERE lat_r = ? AND lon_r = ?",
            (lat_r, lon_r),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def landcover_cache_set(
    lat_r: float, lon_r: float, land_cover: str,
    esa_code: int | None = None, source: str = "stac", mix: str | None = None,
) -> None:
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO landcover_cache (lat_r, lon_r, land_cover, esa_code, source, updated_at, mix) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(lat_r, lon_r) DO UPDATE SET "
            "land_cover=excluded.land_cover, esa_code=excluded.esa_code, "
            "source=excluded.source, updated_at=excluded.updated_at, mix=excluded.mix",
            (lat_r, lon_r, land_cover, esa_code, source, _utcnow(), mix),
        )
        conn.commit()
    finally:
        conn.close()


def landcover_cache_bulk_set(rows: list[tuple]) -> None:
    """rows: (lat_r, lon_r, land_cover, esa_code, source, mix_json) — one transaction."""
    conn = get_connection()
    try:
        now = _utcnow()
        conn.executemany(
            "INSERT INTO landcover_cache (lat_r, lon_r, land_cover, esa_code, source, updated_at, mix) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(lat_r, lon_r) DO UPDATE SET "
            "land_cover=excluded.land_cover, esa_code=excluded.esa_code, "
            "source=excluded.source, updated_at=excluded.updated_at, mix=excluded.mix",
            [(*r[:5], now, r[5]) for r in rows],
        )
        conn.commit()
    finally:
        conn.close()


def landcover_cache_cells() -> list[tuple[float, float]]:
    conn = get_connection()
    try:
        return [(r["lat_r"], r["lon_r"]) for r in conn.execute("SELECT lat_r, lon_r FROM landcover_cache")]
    finally:
        conn.close()


def landcover_cache_count() -> int:
    conn = get_connection()
    try:
        return conn.execute("SELECT COUNT(*) FROM landcover_cache").fetchone()[0]
    finally:
        conn.close()


def wind_cache_get(lat_r: float, lon_r: float, day: str) -> dict | None:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM wind_cache WHERE lat_r = ? AND lon_r = ? AND day = ?",
            (lat_r, lon_r, day),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def wind_cache_set(
    lat_r: float, lon_r: float, day: str,
    speed_ms: float | None, score: float | None,
    direction_deg: float | None = None, source: str = "open-meteo",
) -> None:
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO wind_cache (lat_r, lon_r, day, speed_ms, score, direction_deg, source, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(lat_r, lon_r, day) DO UPDATE SET "
            "speed_ms=excluded.speed_ms, score=excluded.score, "
            "direction_deg=excluded.direction_deg, source=excluded.source, "
            "updated_at=excluded.updated_at",
            (lat_r, lon_r, day, speed_ms, score, direction_deg, source, _utcnow()),
        )
        conn.commit()
    finally:
        conn.close()


# ── Source status (for /api/health/sources) ─────────────────────────────────

def set_source_status(
    source: str, status: str, detail: str = "",
    records: int | None = None, ok: bool = False,
) -> None:
    now = _utcnow()
    conn = get_connection()
    try:
        existing = conn.execute(
            "SELECT last_ok FROM source_status WHERE source = ?", (source,)
        ).fetchone()
        last_ok = now if ok else (existing["last_ok"] if existing else None)
        conn.execute(
            "INSERT INTO source_status (source, status, detail, records, last_ok, last_attempt, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(source) DO UPDATE SET "
            "status=excluded.status, detail=excluded.detail, records=excluded.records, "
            "last_ok=excluded.last_ok, last_attempt=excluded.last_attempt, updated_at=excluded.updated_at",
            (source, status, detail, records, last_ok, now, now),
        )
        conn.commit()
    finally:
        conn.close()


def get_source_status() -> list[dict]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM source_status ORDER BY source"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ── Stats ────────────────────────────────────────────────────────────────────

def get_stats() -> dict:
    conn = get_connection()
    try:
        def c(sql: str, *p) -> int:
            return conn.execute(sql, p).fetchone()[0]

        total = c("SELECT COUNT(*) FROM hotspots")
        industrial = c("SELECT COUNT(*) FROM hotspots WHERE classification = 'Industrial Fire'")
        gas_flares = c("SELECT COUNT(*) FROM hotspots WHERE classification = 'Gas Flare'")
        persistent = c("SELECT COUNT(*) FROM hotspots WHERE is_persistent = 1")
        high_risk = c("SELECT COUNT(*) FROM hotspots WHERE severity = 'High'")
        rising = c("SELECT COUNT(*) FROM hotspots WHERE frp_trend = 'rising'")
        try:
            facilities_count = c("SELECT COUNT(*) FROM industrial_facilities_v2") or c(
                "SELECT COUNT(*) FROM industrial_facilities")
        except sqlite3.OperationalError:
            facilities_count = c("SELECT COUNT(*) FROM industrial_facilities")
        clusters_count = c("SELECT COUNT(*) FROM clusters")
    finally:
        conn.close()

    classified = industrial + gas_flares
    false_alarm_reduction = round((classified / max(total, 1)) * 100, 1)

    return {
        "total_hotspots": total,
        "industrial_fires": industrial,
        "gas_flares": gas_flares,
        "persistent_sources": persistent,
        "high_risk_events": high_risk,
        "rising_trend_events": rising,
        "facilities_indexed": facilities_count,
        "clusters": clusters_count,
        "false_alarm_reduction_pct": false_alarm_reduction,
    }
