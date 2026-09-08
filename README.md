# Industrial Fire Detection & Monitoring System

**SIH26162** — AI-enabled geospatial system that ingests NASA FIRMS thermal
anomalies, cross-references them with industrial infrastructure, land cover,
weather and satellite imagery, and **classifies, scores and monitors**
industrial fires and persistent thermal sources — distinguishing them from
wildfires, agricultural burning and mining activity.

---

## What makes it more than "FIRMS with dots"

| Capability | How |
|---|---|
| **Contextual fusion** | every detection is fused with the nearest industrial facility (OSM), ESA WorldCover 10 m land cover, and Open-Meteo wind |
| **Temporal intelligence** | DBSCAN clusters detections across time; each cluster gets a persistence flag *and* an FRP **trend** — rising / falling / stable ("not just hot — getting hotter") |
| **Explainability** | every classification carries a per-detection feature attribution *and* a plain-language analyst note (Gemini, with a deterministic fallback) |
| **Vision cross-check** | Gemini Vision compares a satellite image of the site against the model's call and flags disagreement |
| **Runs 24/7, offline-capable** | ingestion is a scheduled worker decoupled from the API; `OFFLINE_MODE` re-runs the *real* pipeline on a committed data snapshot with zero external calls |
| **Live self-diagnostics** | `GET /api/health/sources` — per-source live/offline/degraded status, surfaced in the UI |

---

## Architecture

```
                 ┌──────────── pipeline (worker / cron / CLI) ─────────────┐
  NASA FIRMS ───▶│ fetch ─▶ classify ─▶ cluster+trend ─▶ risk ─▶ enrich ──▶│──▶ SQLite
  OSM Overpass ─▶│         (land cover, wind, RandomForest, explainability, │    (append-only,
  ESA WorldCover▶│          Gemini narrative, Gemini vision cross-check)    │     dedupe_key,
  Open-Meteo ───▶│                                                          │     WAL, indexed)
  Gemini ───────▶└──────────────────────────────────────────────────────────┘        │
                                                                                    ▼
                            FastAPI (read-only)  ◀── React + Leaflet dashboard
                            /hotspots /clusters /alerts /stats /report.pdf
                            /health/sources /ask (Pyro assistant)
```

Every external integration goes through a shared **circuit breaker** + on-disk
**cache**; any source can fail and the pipeline still completes on cached /
fallback data.

---

## Quickstart — local

```bash
# ── backend ──
cd backend
python -m venv venv && venv\Scripts\activate      # or: source venv/bin/activate
pip install -r requirements.txt
cp ../.env.example ../.env                          # add FIRMS + Gemini keys

python -m pipeline.run --demo                       # populate the DB (offline-safe)
uvicorn main:app --reload                           # API on :8000

# ── frontend ──
cd ../frontend
npm install
npm run dev                                         # dashboard on :5173
```

Get the two keys (both free):
- **FIRMS** — https://firms.modaps.eosdis.nasa.gov/api/map_key
- **Gemini** — https://aistudio.google.com/apikey

Everything else (OSM, ESA WorldCover, Open-Meteo) needs **no key**.

## Quickstart — Docker

```bash
docker compose up -d --build
# api      → http://localhost:8000
# frontend → http://localhost:5173
# worker runs the pipeline every SCHEDULE_HOURS
```

## Run modes (`.env`)

| Mode | Flag | Behaviour |
|---|---|---|
| **Live** | *(default)* | pulls fresh FIRMS/OSM/land cover/wind/Gemini |
| **Demo** | `DEMO_MODE=true` or `pipeline.run --demo` | real pipeline on `data/demo_hotspots.csv` + seed facilities |
| **Offline** | `OFFLINE_MODE=true` or `pipeline.run --offline` | real pipeline on `data/offline/*` (committed snapshot) — **zero network** |
| Startup ingest | `RUN_INGEST_ON_STARTUP` | run the pipeline once when the API boots |
| Scheduler | `SCHEDULE_ENABLED` + `SCHEDULE_HOURS` | in-process periodic ingestion |

Rebuild the offline snapshot: `python scripts/build_offline_bundle.py --days 7`

---

## Data sources

| Source | Used for | Key | Fallback |
|---|---|---|---|
| NASA FIRMS (VIIRS S-NPP + MODIS) | thermal detections | `FIRMS_API_KEY` | demo CSV / offline archive |
| OpenStreetMap Overpass | industrial facilities (power plants, refineries, wells, steel, chemical) | — | 17 curated major sites |
| ESA WorldCover 10 m (via MS Planetary Computer STAC) | land-cover context | — | lat/lon heuristic |
| Open-Meteo | daily-max 10 m wind | — | 0.5 normalised |
| Google Gemini (`gemini-flash-lite-latest`) | analyst narrative, vision cross-check, Pyro assistant | `GEMINI_API_KEY` | deterministic templates / rules |

---

## Methodology

**Classifier** — `RandomForest` (150 trees, depth 8, balanced), features:
distance-to-facility (BallTree/haversine), FRP, brightness temperature,
recurrence, land-cover code. Trained on a **literature-grounded synthetic
dataset** — per-class FRP / brightness / proximity ranges are cited from
published VIIRS & MODIS active-fire and VIIRS Nightfire studies
(`classification/training_data.py`, `models/model_card.json`). 5-fold CV
accuracy ≈ 0.94. Not trained on verified fire events — directionally
validated against real historical incidents (`scripts/validate_incidents.py`).

**Risk score** (0–100) = `100·(0.45·FRPₙ + 0.30·proximityₙ + 0.15·persistence
+ 0.10·windₙ) · class_weight · trend_factor`, where `FRPₙ` caps at 150 MW,
`proximityₙ = 1/(1+(dist/2km)²)`, `trend_factor` = 1.15 rising / 0.90 falling.
Bands: Low < 40 · Medium 40–69 · High ≥ 70.

**Persistence & trend** — DBSCAN (haversine, 2 km) over all history;
`is_persistent` = cluster spans ≥ 3 unique days; `frp_trend` from
`scipy.stats.linregress` on per-day mean FRP.

---

## API

| Endpoint | Description |
|---|---|
| `GET /api/hotspots` | classified detections as GeoJSON (filter by classification/severity/date/source) |
| `GET /api/clusters` | persistent thermal clusters + FRP trend |
| `GET /api/alerts` | high-severity events |
| `GET /api/stats` | KPI summary |
| `GET /api/health/sources` | per-source ingestion health |
| `GET /api/report.pdf` · `GET /api/report/summary` | situational report |
| `POST /api/ask` | Pyro — data-grounded Q&A `{question, history}` |
| `POST /api/ingest` · `POST /api/ingest/demo` | trigger a pipeline run |

---

## Project layout

```
backend/
  config.py              central env-driven settings
  common/                shared HTTP session, circuit breaker, TTL cache
  ingestion/             FIRMS + OSM clients, demo loader
  enrichment/            wind (Open-Meteo), land cover (ESA WorldCover STAC)
  classification/        training_data, model_store, classify, explain
  risk/                  clustering (DBSCAN), trend (linregress), risk_score
  llm/                   gemini_client, narrator, vision_check, pyro
  pipeline/              run.py (CLI), scheduler.py (APScheduler)
  reports/               pdf_generator
  api/routes.py          FastAPI endpoints
  scripts/               build_offline_bundle, validate_incidents
frontend/src/
  components/            Map, Sidebar, StatsBar, SourceStatus, Chatbot,
                         AlertToast, ReportsPanel, ui (badges)
  hooks/                 useHotspots, useFacilities, useSourceStatus
```

---

## For judges — honest status

The **data engine is real and live end-to-end** — verified against 350+ live
FIRMS detections with real OSM + curated facilities, real ESA land cover, real
Open-Meteo wind, live Sentinel-2 imagery (Sentinel Hub) and real Gemini calls.
The only simulated element is the classifier's **training data**, which is
literature-grounded and disclosed in `models/model_card.json`.

**Validation** (`scripts/validate_incidents.py`, `data/incidents.csv`): against
a register of 22 real news-reported Indian industrial fires, 13 were
FIRMS-visible in the archive at all; of those the system flags the 4 that were
sustained and intense (IOC Jaipur 2009 depot fire — 188 MW / 11 days; Baghjan
2020 blowout — 104 MW / 5 months; Jamnagar; Digboi depot). The misses are 6–11
MW boiler-room / cooling-tower fires — below the actionable floor of a 375 m
thermal sensor.

Demo and offline modes run the *same* pipeline on cached real data. Next
milestone before production: a labelled dataset from verified incidents, and
the PostGIS migration.
