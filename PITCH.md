# Pitch — SIH26162

## The line

> **Every industrial plant has a thermal fingerprint. We learned it from space, and we alert when it breaks.**

Other systems ask *"is there a fire here?"*. We ask **"is this heat normal for this place?"** — because in industry, heat is the normal state. A refinery flare that burns all year is not news. A steel plant that was cold all of last year and is suddenly hot is.

## The insight (say this first, in 20 seconds)

NASA FIRMS gives thousands of thermal dots over India. The hard part of *industrial* fire detection is not finding heat, it is that **most industrial heat is routine**. Furnaces, kilns and flares are hot 365 days a year, so "a detection on a steel plant" is nearly always a false alarm. A system that only asks "is it near a plant?" drowns its users in alerts and gets switched off.

So we changed the question from *fire vs no fire* to **normal vs abnormal for this site**.

## Five ideas nobody hands you

**1. A learned thermal fingerprint for each of 1,737 facilities.**
From a full year of real NASA detections we record how often and how intensely every plant is normally hot, and whether its heat is steady (a furnace) or short-lived (a fire that happened to start there). Every new detection is judged against *its own site*.
*Proof:* out-of-time test (baseline Jan-Jun, tested Jul-Dec): steady sources flagged abnormal **5.9%** of the time, transient fires at plants **75.4%**.

**2. Labels that satellites gave us for free.**
Real industrial-fire labels do not exist. NASA's own static-land-source flag does: it marks places that are hot year after year. We use it as an independent label to train on 74,000 real detections, then *audit* the result with a physical measurement we never trained on — VIIRS Nightfire source temperatures.
*Proof:* persistence model AUC **0.976** on map tiles it never saw; **71%** of what we call a gas flare is ≥ 1,400 K, versus **3.7%** of crop and forest fires. Real flares burn hotter than vegetation, and our labels agree with physics.

**3. Two clocks: sharp eyes and fast eyes.**
FIRMS sees small fires sharply but only a few times a day. ISRO's INSAT-3DR sees all of India every 30 minutes but coarsely (4 km). We fuse both. For INSAT we wrote our own fire detector and found that its geolocation drifts 4-8 km from scan to scan (larger than the fires), so we correct it against the coastline. The 30-minute trend shows whether a fire is growing *between* FIRMS passes.
*Proof:* on 14 Mar 2024, INSAT found 80% of MODIS's ≥ 100 MW fires with an 84-94% hit-rate. We also report the days it did poorly.

**4. Alerts treated as a scarce resource.**
An alert must carry a reason. Routine or too-faint plant heat is deliberately *not* alerted, and the interface says how many detections were held back and why. We went from **43 noisy "medium" alerts to 2**, each explained. Every event gets a prioritised action list (who does what, what to verify, what escalates it) and a downwind smoke zone from hourly wind.

**5. Heat that is on no map.**
Persistent hot spots away from any known facility are flagged as probable **unmapped industry** (96% precision in testing). The system does not only monitor the plants we know about; it points to ones the maps missed.

## Trust as a feature

Most demos hide their weaknesses. Ours has an **Evidence page**:
- every accuracy number, with *how it was measured*;
- **26 real Indian industrial incidents replayed**, each graded honestly: 4 strong signatures (e.g. the 2009 IOC Jaipur depot fire, 231 MW), 6 routine-level heat only, **16 that left no thermal trace** — including cold gas leaks, which no thermal satellite can see;
- a list of what we **do not claim**;
- a review button on every detection: an operator marks correct / false alarm / wrong class; a false-alarm verdict silences that alert and the labelled set exports for retraining.

We found and fixed our own errors on the way (a facility that OpenStreetMap and Wikipedia placed 16 km from where its fire actually burned; a land-cover layer that called cement-plant grounds "cropland"), and each fix is documented in the repository. A judge who probes finds a team that already did.

## Who uses it

State pollution control boards and industrial-safety inspectorates (abnormal events at registered plants, unmapped industry); district disaster-management and fire services (prioritised, located, wind-aware alerts); forest departments (the same feed separates wildfire from plant heat); insurers and ESG analysts (a per-site thermal history).

## 3-minute story for the demo

1. **The problem (20 s).** FIRMS dots, all the same. Show the dashboard: 890 live detections.
2. **The insight (30 s).** Open the Alerts tab: *2 alerts, not 43* — "41 routine-heat detections not alerted". Click one: the badge says why (rising FRP; not the usual heat for this site).
3. **The fingerprint (30 s).** Popup: "ROUTINE FOR SITE — active on 200 days in 2024" vs "NEW HEAT — no history at this site". Show the recommended actions and the downwind zone.
4. **Two clocks (30 s).** Data-source card: INSAT-3DR every 30 minutes. Open the Evidence page, Accuracy tab, INSAT block: the 14 Mar 2024 result, and the weak days.
5. **Real incidents (40 s).** Evidence → Real incidents: IOC Jaipur, 231 MW, same-day NASA image, recommended action. Then a *weak* one and a *not visible* one: "we tell you what we cannot see".
6. **Feedback + resilience (20 s).** Click *False alarm*: the alert disappears. Run `python -m pipeline.run --offline` — the whole pipeline on a committed snapshot with the network off.

## Hard questions, honest answers

- **"Is the classifier just rules?"** It is a hybrid: a random forest on 66k real detections plus a persistence model, with context rules. We say so. The real-data models replaced a synthetic one (accuracy 0.48 → 0.79 on held-out map tiles).
- **"Your labels are weak."** Crop / forest labels come from land cover, so recall there is inflated and we say so on the Evidence page. The industrial signal is checked independently with Nightfire temperatures and NASA's static flag.
- **"Only 4 of 26 incidents strongly detected?"** Yes, and that is the honest ceiling of a 375 m thermal sensor: boiler-room and cooling-tower fires radiate a few MW. We would rather show that than a flattering number.
- **"What about gas leaks and explosions?"** Cold leaks are invisible to thermal satellites; explosions are seen through the fire that follows. Methane and SO₂ screening from Sentinel-5P is the natural next layer.
- **"INSAT looks noisy."** It is coarse, so it only sees large fires, is marked tentative, and needs two consecutive scans. It scored well on one fire-season day and poorly on quieter ones; both results are published.
- **"Why not a deep-learning imagery model?"** Public imagery is 250-375 m and often cloudy; it shows smoke, not fire. Thermal history plus site context is the stronger signal today. Imagery is used as same-day corroboration, never as the classifier.
- **"Does it scale?"** Detections are India-wide; the store is SQLite for the prototype, and the pipeline, scheduler and Docker setup are already separated for a move to PostGIS.

## Roadmap

Sentinel-5P emission screening near oil and gas sites · per-site baselines refreshed monthly · retrain from operator feedback · Telegram / SMS delivery to duty officers · a labelled incident set from regulators to replace weak labels.

## Slide outline

1. The problem: thermal dots that all look alike. 2. The insight: normal vs abnormal for *this* site. 3. The fingerprint (baseline + the 5.9% vs 75.4% test). 4. Free labels + the Nightfire audit. 5. Two clocks (FIRMS + INSAT). 6. Alerts as a scarce resource (43 → 2) and recommended actions. 7. Trust: the Evidence page and real incidents. 8. Impact, users, roadmap.
