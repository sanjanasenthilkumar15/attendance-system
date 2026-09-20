# Industrial Fire Monitor

**AI-based detection and classification of industrial fires and persistent thermal sources** using NASA FIRMS, INSAT-3DR, OpenStreetMap / GEM / OGIM facility data, ESA land cover and same-day satellite imagery. Smart India Hackathon 2026, problem statement SIH26162.

> A satellite says *"it is hot here."* This system says **whether that heat is normal for this place** — and what to do about it.

## Why it is different

NASA FIRMS marks thermal dots; it cannot tell an industrial fire from a furnace that burns all year, a gas flare, a crop fire or a wildfire. Most attempts stop at "is it near a plant?". We built four things on top of that:

| | What it does | Evidence (measured, see *Validation*) |
|---|---|---|
| **A thermal fingerprint per facility** | Learns from a year of real NASA detections how often and how intensely each of 1,737 plants is normally hot, then judges every new detection against *its own site's* normal | Out-of-time test: persistent sources flagged abnormal 5.9% of the time, transient fires at plants 75.4% |
| **Free, independent labels** | Trains on NASA's own static-source flag (74k real detections) instead of synthetic or hand-made labels, and audits the result against VIIRS Nightfire source temperatures | Persistence model AUC 0.976; 71% of our "gas flare" detections are ≥ 1,400 K vs 3.7% of crop / forest fires |
| **Two clocks** | FIRMS gives sharp but sparse looks (a few passes a day); INSAT-3DR gives a 4 km look every 30 minutes. Both feed one pipeline, INSAT with its own detector and navigation correction | INSAT detector scored against MODIS on real fire days (see *Limits*) |
| **Alerts as a scarce resource** | An alert needs a reason: abnormal for its site, high risk, or rising and hot. Routine plant heat is deliberately *not* alerted, and the count of what was held back is shown | 43 "medium" alerts → 2, each with a stated reason |

It also finds heat sources that are **on no map**: persistent hot spots away from any mapped facility are flagged as probable unmapped industry (96% precision in testing).

Trust is part of the product: the **Evidence** page in the app shows every accuracy number with how it was measured, replays 26 real Indian industrial incidents (graded by signal strength, including the 16 that left no thermal trace), and lists what we do *not* claim.

## What it delivers against the problem statement

- **(i) Classify and separate industrial fires from forest and other fires.** Industrial Fire, Gas Flare, Mining Thermal Activity, Agricultural Burn, Wildfire, Unclassified. A random forest trained on 66k real detections (spatial cross-validation accuracy 0.79 vs 0.48 for the synthetic model it replaced), a MODIS-trained persistence model, and context rules (facility type and size, 375 m land-cover footprint, FRP, recurrence). Every call carries a plain-language reason.
- **(ii) GIS storage and map visualisation.** SQLite store of detections, facilities, clusters and caches; Leaflet map with heatmap / satellite views, class-and-risk markers, facility layer, downwind hazard zone, FRP trend, per-event recommended actions, PDF report, REST API.

## Architecture

```
NASA FIRMS (VIIRS+MODIS) ─┐
INSAT-3DR via MOSDAC ─────┤   1 DETECT        2 CONTEXT                   3 CLASSIFY            4 JUDGE & ACT              5 SHOW
GEM + OGIM + OSM plants ──┼─► India-only ───► nearest facility, site  ──► real-data RF model ─► per-site baseline ──────► map, alerts,
ESA WorldCover 10 m ──────┤   de-duplicated   radius, 375 m land cover,   + persistence model    risk score, clusters,      popup, PDF,
Open-Meteo wind ──────────┤                   2024 heat history           + context rules        FRP trend, hazard zone,    Evidence page,
NASA Worldview imagery ───┘                                                                       recommended actions       operator feedback
```

Detail: `backend/ingestion` (FIRMS, MOSDAC/INSAT, facility merge with spatial + fuzzy de-duplication), `backend/classification` (models, rules, baseline), `backend/enrichment` (land cover, wind, hazard, imagery), `backend/risk` (scoring, clustering, alert rules, recommendations), `backend/api`, `backend/pipeline`, `frontend/src`.

## Quick start

Requirements: Python 3.11, Node 20+.

```powershell
cp .env.example .env       # add FIRMS_API_KEY (free from NASA FIRMS); GEMINI_API_KEY is optional
.\run.ps1                  # Windows: installs deps, ingests demo data, starts API :8000 + app :5173
./run.sh                   # macOS / Linux equivalent
```

Open http://localhost:5173. Useful variants:

```bash
python -m pipeline.run --offline     # full pipeline on the committed real-data snapshot, no network at all
python -m pipeline.run               # live FIRMS (+ INSAT if MOSDAC credentials are set)
python -m pipeline.run --insat       # only refresh INSAT-3DR detections
docker compose up -d --build         # API + scheduler worker + frontend
```

`backend/` commands are run from the `backend` folder. The models, facility snapshot, 2024 baseline layers, case studies and their images are committed, so a fresh clone works offline.

**INSAT (optional):** set `MOSDAC_USERNAME` and `MOSDAC_PASSWORD`, or point `MDAPI_CONFIG` at MOSDAC's own downloader `config.json`. Without credentials the INSAT source is simply skipped.

## API (all under `/api`)

| Endpoint | Purpose |
|---|---|
| `GET /hotspots` | Classified detections as GeoJSON (class, risk, alert level and reason, baseline status, imagery) |
| `GET /alerts` | Events that deserve attention, critical first, each with a reason and first action |
| `GET /recommendation?hotspot_id=` | Prioritised actions for one detection (uses its downwind hazard zone) |
| `GET /hazard?hotspot_id=` | Downwind screening zone for the detection's site |
| `GET /frp_series?hotspot_id=` | FRP through time at the location (INSAT 30-min scans + FIRMS) |
| `GET /evidence`, `GET /case_studies` | Measured validation numbers, limits, credits; replayed real incidents |
| `POST /feedback`, `GET /feedback`, `GET /feedback/export.csv` | Operator verdicts (correct / false alarm / wrong class) and labelled export |
| `GET /facilities`, `GET /clusters`, `GET /stats`, `GET /report.pdf`, `POST /ask` | Facilities, clusters, statistics, PDF report, Pyro assistant |
| `GET /health`, `GET /health/sources` | Service and per-source status |

Interactive docs at http://localhost:8000/docs.

## Validation

Everything below is reproducible from the repository; reports are committed under `backend/data/` and shown in the app's Evidence page.

| Test | Result | Reproduce |
|---|---|---|
| Real incident replay: 26 news-reported Indian industrial incidents, detections within 5 km of the site | 10 left a thermal trace: 4 strong (e.g. IOC Jaipur depot, 231 MW), 6 routine-level only; 16 left none (brief, small, cold gas leaks, cloud) | `python -m scripts.build_case_studies` |
| False alarms in crop-burning and forest regions (Punjab, Haryana, Similipal, Uttarakhand) | 2 of 4,008 detections (0.05%), both on a mapped facility | `python -m scripts.validate_false_alarms --merged-only` |
| Class model, 5-fold spatial cross-validation on 1° tiles | accuracy 0.79, macro-F1 0.69 (synthetic model: 0.48 / 0.38 on the same rows) | `python -m scripts.train_class_model` |
| Persistence model (NASA static-source flag as label) | AUC 0.976; gate lifts "on a plant" precision 82.7% → 95.9% keeping 99.1% of true persistent sources | `python -m scripts.train_static_model` |
| Per-facility baseline, out-of-time (Jan-Jun → Jul-Dec 2024) | persistent sources flagged abnormal 5.9%, transient fires at plants 75.4% | `python -m scripts.build_facility_baseline` |
| VIIRS Nightfire temperature audit (2,006 matched detections) | 71.2% of "gas flare" ≥ 1,400 K vs 3.7% of crop / forest fires | `python -m scripts.validate_vnf` |
| INSAT-3DR vs MODIS, same-day | 14 Mar 2024: 80% of ≥100 MW fires found, 84-94% hit-rate; 10 Apr and 10 Feb: weak | `python -m scripts.eval_insat <date>` (needs MOSDAC login) |

Tests: `cd backend && python -m pytest tests -q` (93 tests).

## Limits — what we do not claim

- The classifier is a **hybrid** of two real-data models and context rules, not learning alone. Crop / forest training labels come from land cover, so they are weak labels; land cover is not trusted inside a facility boundary because it is sometimes wrong on plant grounds.
- "Flagged" is generous — a large plant shows some heat on most days. That is why incidents are graded by signal strength and why routine plant heat is not alerted.
- **Unignited gas leaks are invisible** to thermal satellites; explosions are seen only through the fire that follows.
- **INSAT-3DR** sees large fires only (4 km pixels, position ±8 km) and its scores vary from day to day; night detection is untested.
- Same-day Worldview imagery (250-375 m) shows smoke and burn scars from large fires, never the fire itself, and is often under cloud.
- The facility baseline covers 2024; intensity is compared only for MODIS because FRP is not comparable across sensors.
- Recommended actions are general good practice and have not been reviewed against Indian regulatory procedures.

## Data and credits

NASA FIRMS (VIIRS, MODIS) · ISRO INSAT-3DR via MOSDAC · Global Energy Monitor trackers (CC BY 4.0) · OGIM v2.7, Environmental Defense Fund · OpenStreetMap contributors (ODbL) · ESA WorldCover 2021 (CC BY 4.0) · VIIRS Nightfire, Earth Observation Group / Payne Institute · Open-Meteo (CC BY 4.0) · NASA Worldview / GIBS · geoBoundaries state boundaries (CC BY 4.0) · Google Gemini (narratives and image reading only, never the classification).
