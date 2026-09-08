# Demo walkthrough — SIH26162

## Setup (once, with internet)

```powershell
.\run.ps1            # installs deps, ingests demo data, starts API + frontend
```
Open **http://localhost:5173**. (Live mode: `.\run.ps1 -Live` — slower, needs recent fires.)

Optional, for the imagery beat: drop Google-Earth screenshots into
`backend/static/images/` as `jamnagar_refinery.png`, `dhanbad_coal.png`, etc.
(slugs in `backend/llm/vision_check.py`), then re-run `python -m pipeline.run --demo`.

---

## The 6-minute run

**1. The problem (30s).** "NASA FIRMS shows thermal dots. It cannot tell an
industrial fire from a crop burn, a gas flare, or a wildfire. We can."

**2. The map (60s).** Colours = classification. Pulsing markers = persistent
sources. Click a **red marker near Rourkela / Jamnagar** — the popup shows:
- classification + model confidence
- **plain-language AI analysis** ("almost certainly operational flaring at the
  adjacent Rourkela Steel Plant, driven by immediate proximity and a persistent
  thermal signature")
- land cover (ESA WorldCover), wind (Open-Meteo), nearest facility + distance
- **FRP trend badge** and cluster id
- model version

**3. "Not just hot — getting hotter" (60s).** Sidebar → **High Risk** tab.
Point out the **Dahej Petrochemical** event with a red *FRP rising* chip — the
risk score is escalated because the cluster's fire-radiative-power is climbing
day over day (linear regression on per-day mean FRP). Contrast with **ONGC
Vadodara**, marked *FRP falling* — a fire being brought under control. This
temporal signal is the early-warning differentiator.

**4. Explainability + vision (45s).** Every call carries a per-detection
feature attribution (proximity 32%, FRP 28%, …). Where a satellite image
exists, **Gemini Vision** cross-checks it against the model's call and flags
disagreement ("imagery suggests Agricultural Burn").

**5. Ask Pyro (45s).** Bottom-right → *Ask Pyro*. Type
"which fires are getting worse?" / "which data sources are live?". Answers are
grounded in the live database — it will say "I don't have that data" rather
than guess.

**6. Runs 24/7, offline (60s).** Bottom-right → **Data Source Status** panel:
live/offline/degraded per source, last-OK timestamps. Then:
```
# pull the network cable
python -m pipeline.run --offline
```
The *same* pipeline runs on a committed real-data snapshot with zero external
calls — classification is byte-identical to live. A scheduled worker
(`pipeline.scheduler`) does this every few hours in production; `docker compose
up` runs the whole system.

**7. Honesty (20s).** *Report* tab → **Download PDF**. "The pipeline is real
and live. The classifier is trained on literature-grounded synthetic data —
disclosed in the model card — and validated against a register of 22 real
news-reported Indian industrial fires (`backend/data/incidents.csv`).
`scripts/validate_incidents.py` pulls the FIRMS archive for each: 13 of 22
were satellite-visible at all, and the system flags the 4 that were
sustained and intense — the 2009 IOC Jaipur depot fire (188 MW, burned 11
days), the 2020 Baghjan blowout (104 MW, burned 5 months), Jamnagar, and the
Digboi depot. The ones it misses are boiler-room and cooling-tower fires
that radiated 6–11 MW — below what any 375 m sensor can act on. That
scoping is the honest answer to 'what can this actually catch?'. Next
milestone: a labelled dataset from verified incidents."

---

## If asked "why not just use FIRMS's own thermal-anomaly mask?"

That mask is **static and historical**. We classify **current** detections in
real time, fuse them with live infrastructure / land-cover / weather context,
track FRP trend, and explain every call.

## Numbers to have ready

| | |
|---|---|
| Live FIRMS pull (today) | 326 VIIRS + 25 MODIS = 351 detections |
| Facilities cross-referenced | ~340 (OSM) + 17 curated |
| Classifier | RandomForest, 5-fold CV ≈ 0.94 |
| Land cover | ESA WorldCover 10 m |
| Offline run | full pipeline, 0 network calls, ~20 s |
