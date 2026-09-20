# Demo runbook — SIH26162

Pair with `PITCH.md` (the story). This file is the operating manual: setup, the run of show, a backup plan, and what not to say.

## Pre-flight (10 minutes before)

- [ ] Disk has at least 5 GB free (a full disk broke background jobs during development).
- [ ] `backend/.env` has `FIRMS_API_KEY` (and `GEMINI_API_KEY` for the plain-language narratives).
- [ ] Backend: `cd backend && python -m uvicorn main:app --port 8000` → http://localhost:8000/api/health is OK.
- [ ] Frontend: `cd frontend && npm run dev` → http://localhost:5173 loads and shows the **Live** badge.
- [ ] A live ingest ran today (`python -m pipeline.run`, several minutes the first time because it downloads INSAT scans; faster afterwards).
- [ ] Open the **Evidence** page once so you know it loads; close it with Esc.
- [ ] Have a terminal ready in `backend/` for the offline beat.
- [ ] Screen-record one clean run as a backup.
- [ ] MOSDAC password changed since it was shared in chat; `MOSDAC_USERNAME` / `MOSDAC_PASSWORD` set if you want INSAT live.

## Run of show (about 4 minutes)

**1. The problem (20 s).** *"NASA FIRMS shows thousands of identical hot dots. Almost all industrial heat is routine, so 'a dot on a plant' is nearly always a false alarm."* Show the map, ~890 detections.

**2. The insight (40 s).** Sidebar → **Alerts**. *"Two alerts. Not forty-three."* Point at the line under the tabs: *"41 routine-heat detections not alerted."* Click an alert card: the badge states why (e.g. FRP rising across passes). *"An alert has to have a reason."*

**3. The thermal fingerprint (40 s).** Click a marker on a steel plant or refinery. Top of the popup: the site baseline badge, e.g. **ROUTINE FOR SITE — active on 200 days in 2024**. Contrast with a **NEW HEAT** / **ABOVE NORMAL** one if present. *"Each of 1,737 plants has a fingerprint learned from a year of NASA data; we judge every detection against its own site."* Scroll the popup: recommended actions, the downwind zone on the map, the same-day satellite image with its caption.

**4. Two clocks (30 s).** Bottom-right **Data source status**: FIRMS, INSAT-3DR, Worldview. *"FIRMS is sharp but sparse; INSAT scans India every 30 minutes but coarsely. We fuse both."* If an INSAT event is present, show its FRP trend chart; otherwise say so and go to the Evidence page (next beat).

**5. Evidence (60 s).** Header → **Evidence**.
- *Accuracy* tab: the six cards, then scroll to the INSAT block (14 Mar 2024 good, quiet days weak) and **What we do not claim**.
- *Real incidents* tab: open **IOC Jaipur (231 MW)** — same-day NASA image, recommended action. Then filter **Weak** and **Not visible**: *"We tell you what we cannot see: cold gas leaks leave no heat."*

**6. Feedback and resilience (30 s).** Open a popup → **✗ False alarm**: the alert leaves the list. Then in the terminal: `python -m pipeline.run --offline` — the full pipeline on a committed snapshot with the network off.

## If something breaks

| Problem | Do this |
|---|---|
| No internet / FIRMS down | `python -m pipeline.run --offline` seeds the DB from the committed snapshot (228 real detections, ~20 s); the Evidence page works fully offline. The snapshot is a routine window, so expect **no alerts** there by design - use the **Demo** toggle for replayed 2024 incidents |
| No live alerts today | Say so (*"a quiet day is the right answer"*), switch to **Demo** (top right) for replayed 2024 events, or use the Evidence incidents |
| No INSAT event | Honest and fine: show the INSAT status card and the Evidence INSAT block |
| Backend not responding | Restart uvicorn; the app shows "API unreachable" rather than a blank map |
| Frontend server stopped (happened during development) | `cd frontend && npm run dev` |

## What not to say

- Do **not** say "16 of 17 incidents flagged". The correct, graded figure is: 26 incidents replayed, **10 left a thermal trace at the site, 4 strong, 6 routine-level**, 16 left none.
- Do **not** call the classifier "pure AI" — it is a hybrid of two real-data models and context rules.
- Do **not** claim gas-leak detection. Say: cold leaks are invisible to thermal satellites; we see explosions through the fire that follows.
- Do **not** call INSAT detections confirmed fires: 4 km pixels, ±8 km location, tentative, and its accuracy varies by day.
- Do **not** say recommendations follow official procedure — they are general good practice, not reviewed against Indian regulations.
- Never call a routine-heat detection "an industrial fire" out loud; the label means "heat on an industrial site".

## Numbers to have ready

| | |
|---|---|
| Facilities cross-referenced | 1,737 (Global Energy Monitor + OGIM + OpenStreetMap, de-duplicated) |
| Real detections trained on | 66k (class model), 74k (persistence model), NASA MODIS 2024 |
| Class model, spatial cross-validation | accuracy 0.79, macro-F1 0.69 (synthetic model it replaced: 0.48 / 0.38) |
| Persistence model | AUC 0.976; on-plant precision 82.7% → 95.9%, keeping 99.1% of true persistent sources |
| Per-site baseline, out-of-time | steady sources flagged 5.9%, transient fires at plants 75.4% |
| False alarms (crop / forest regions) | 2 of 4,008 (0.05%) |
| Nightfire temperature audit | 71.2% of "gas flare" ≥ 1,400 K vs 3.7% of crop / forest fires |
| Real incidents | 26 replayed; 10 visible; 4 strong (IOC Jaipur 231 MW), 6 routine-level; 16 no thermal trace |
| Alerts | 43 noisy "medium" → 2 with stated reasons |
| INSAT-3DR | 30-minute cadence; 14 Mar 2024: 80% of ≥ 100 MW fires, 84-94% hit-rate; quiet days weak |
| Tests | 93 |
