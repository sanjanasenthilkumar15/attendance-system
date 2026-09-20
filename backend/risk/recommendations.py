"""
Recommended response actions
----------------------------
`recommend(event, hazard=None)` turns a classified detection into a prioritised action list: who should do
what, what to check first, and what would make it worse. Deterministic and rule-based on purpose - a
response checklist must be auditable and identical on every run; the LLM (Pyro) may only re-phrase it.

Inputs used: class, severity/risk, confidence + tentative flag, persistence, FRP trend, facility type and
distance, land cover, and (optional) the site's downwind hazard zone.

Screening guidance only: it supports a duty officer's decision, it does not replace site procedures.
India emergency numbers: 112 (unified emergency), 101 (fire).
"""
from __future__ import annotations

PRIORITIES = ("Immediate", "Urgent", "Verify", "Monitor")
_COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def _compass(deg: float) -> str:
    return _COMPASS[int((deg % 360) / 22.5 + 0.5) % 16]


def _a(who: str, what: str) -> dict:
    return {"who": who, "action": what}


def _hazard_actions(hz: dict | None, sensitive: bool) -> list[dict]:
    if not hz or not hz.get("available"):
        return []
    km = hz.get("length_km")
    if hz.get("mode") == "plume":
        d = hz.get("downwind_deg")
        return [_a("Local authority", f"Warn settlements, schools and roads within {km} km downwind "
                                       f"(toward {_compass(d)}, {round(d)}°) - smoke / fumes may reach them in ~{hz.get('horizon_min')} min"
                                       + ("; keep windows closed, move sensitive people indoors" if sensitive else ""))]
    if hz.get("mode") == "variable":
        return [_a("Local authority", f"Wind is shifting widely - treat all directions within {km} km as exposed")]
    return [_a("Local authority", f"Wind is calm - smoke will linger; treat the {km} km radius around the site as exposed")]


def recommend(e: dict, hazard: dict | None = None) -> dict:
    cls = e.get("classification") or "Unclassified Thermal Anomaly"
    sev = e.get("severity") or "Low"
    frp = float(e.get("frp") or 0.0)
    conf = float(e.get("confidence_score") or 0.0)
    tentative = bool(e.get("tentative"))
    persistent = bool(e.get("is_persistent"))
    trend = e.get("frp_trend")
    fac = e.get("nearest_facility_name") or "the nearest facility"
    fac_type = (e.get("nearest_facility_type") or "").lower()
    dist = e.get("nearest_facility_dist_km")
    on_site = dist is not None and float(dist) <= 1.5
    lc = e.get("land_cover") or ""
    override = e.get("override_reason")
    rising = trend == "rising"

    actions: list[dict] = []
    verify: list[str] = []
    escalate: list[str] = []
    basis = [f"{cls}, {sev} risk, {conf:.0f}% confidence, FRP {frp:.0f} MW"]

    if cls == "Industrial Fire":
        priority = {"High": "Immediate", "Medium": "Urgent"}.get(sev, "Monitor")
        site = f"{fac}" if on_site else f"the area ~{dist} km from {fac}" if dist is not None else "the site"
        if priority == "Immediate":
            actions.append(_a("Duty officer", f"Call the plant control room at {site} now and confirm whether a fire or process upset is under way; 112 / 101 if unconfirmed"))
            actions.append(_a("Fire services", "Pre-alert the nearest fire station with coordinates and FRP; request a ground check"))
        elif priority == "Urgent":
            actions.append(_a("Duty officer", f"Contact {site} to confirm operating status (planned burn-off, furnace start-up or an incident) within the hour"))
        else:
            actions.append(_a("Duty officer", f"Log against {site}; compare with its normal thermal signature before escalating"))
        if any(k in fac_type for k in ("refiner", "chemical", "petro", "lng", "gas")):
            actions.append(_a("Plant safety", "Ask about flammable inventory and isolation of storage near the heat source"))
        if persistent:
            basis.append("recurs on 3+ days (persistent source)")
            verify.append("Persistent heat is normal for furnaces and flares - check whether intensity is above this site's usual level")
        if rising:
            escalate.append("FRP is rising across passes - escalate one level")
            if priority in ("Urgent", "Monitor"):
                priority = "Immediate" if priority == "Urgent" else "Urgent"
        actions += _hazard_actions(hazard, sensitive=priority in ("Immediate", "Urgent"))
        actions.append(_a("Pollution control board", "Note the event for emission / fire-incident follow-up"))
        escalate.append("Second sensor pass shows FRP doubling, or the footprint grows")

    elif cls == "Gas Flare":
        rou = persistent and sev == "Low" and not rising
        priority = "Monitor" if rou else ("Urgent" if sev in ("High", "Medium") or rising else "Monitor")
        actions.append(_a("Duty officer", f"Match against {fac}'s flaring schedule; flaring at a refinery / gas plant is routine, sudden increase is not"))
        if not rou:
            actions.append(_a("Plant safety", "Ask whether this is an upset flare (sudden release / trip) and whether relief systems were triggered"))
            actions += _hazard_actions(hazard, sensitive=False)
        actions.append(_a("Pollution control board", "Record flare intensity for routine emission-compliance tracking"))
        basis.append("persistent flare-type source" if persistent else "flare-type signature")
        escalate.append("FRP well above the site's recent level, or smoke visible in imagery")

    elif cls == "Mining Thermal Activity":
        priority = {"High": "Urgent", "Medium": "Urgent"}.get(sev, "Monitor")
        actions.append(_a("Mine safety officer", f"Check {fac} for surface / underground fire, spontaneous heating of coal stock or overburden burning"))
        actions.append(_a("Duty officer", "Compare with the mine's known fire areas; a new hotspot outside them is a new event"))
        if persistent:
            basis.append("recurs on 3+ days - typical of a smouldering coal fire")
            actions.append(_a("Regulator", "Coal-fire areas need sustained monitoring and subsidence checks; flag if it is spreading"))
        actions += _hazard_actions(hazard, sensitive=False)
        escalate.append("Detections spread beyond the mine boundary or toward habitation")

    elif cls == "Agricultural Burn":
        priority = {"High": "Urgent", "Medium": "Urgent"}.get(sev, "Monitor")
        actions.append(_a("District agriculture / revenue officer", "Dispatch a field team to the coordinates; verify and record the burn (crop-residue burning is prohibited in many states)"))
        actions.append(_a("State pollution control board", "Add to the daily stubble-burning count and air-quality watch"))
        if "built" in lc.lower() or (dist is not None and float(dist) < 5):
            actions.append(_a("Fire services", "Burn is close to structures / industry - ask for standby to stop spread"))
        actions += _hazard_actions(hazard, sensitive=sev != "Low")
        basis.append(f"cropland footprint ({lc or 'ESA WorldCover'})")
        escalate.append("Clusters of burns in one district on one day - inform the district magistrate")

    elif cls == "Wildfire":
        priority = {"High": "Immediate", "Medium": "Urgent"}.get(sev, "Monitor")
        actions.append(_a("Forest department", "Alert the divisional forest officer / fire control room with coordinates; request ground verification"))
        if priority == "Immediate":
            actions.append(_a("Fire services", "Pre-alert the nearest fire station and forest fire watchers; check access roads"))
        actions += _hazard_actions(hazard, sensitive=priority == "Immediate")
        actions.append(_a("Duty officer", "Check the next satellite pass for growth of the burnt area"))
        basis.append(f"forest / vegetation footprint ({lc or 'ESA WorldCover'})")
        escalate.append("Burn approaching habitation, a protected area or a highway")
        if rising:
            escalate.append("FRP is rising - fire is intensifying")

    else:  # Unclassified
        priority = "Verify"
        actions.append(_a("Duty officer", "Cause is uncertain - do not dispatch resources yet; get a second look first"))
        verify.append("Check the next satellite pass and cloud-free imagery of the location")
        if sev == "High" or frp >= 30:
            priority = "Urgent"
            actions.append(_a("Duty officer", "Intensity is high despite the uncertain class - phone local authorities to confirm"))
        actions += _hazard_actions(hazard, sensitive=False) if sev == "High" else []
        escalate.append("It recurs on another day, or a facility confirms an incident")

    bstat = e.get("baseline_status")
    if bstat and cls in ("Industrial Fire", "Gas Flare", "Mining Thermal Activity"):
        bnote = e.get("baseline_note") or ""
        if bstat in ("new-heat", "sporadic", "elevated"):
            basis.append(f"abnormal for this site: {bnote}")
            actions.insert(0, _a("Duty officer", "Well above this site's usual heat - treat as an abnormal event, not routine furnace / flare activity"
                                 if bstat == "elevated" else
                                 "This is not this site's usual heat - treat as a NEW event, not routine furnace / flare activity"))
            if priority == "Monitor":
                priority = "Urgent"
            elif priority == "Urgent" and bstat != "sporadic":
                priority = "Immediate"
            escalate.append("Confirm with the plant whether a planned start-up or maintenance explains it")
        else:
            basis.append(f"normal for this site: {bnote}")
            if bstat == "routine":
                verify.append("Routine heat source - compare intensity with the site's usual level before escalating")
    if override == "persistent-source":
        priority = "Verify" if priority == "Monitor" else priority
        verify.append("Not on any mapped facility yet burns like a persistent source - possible unmapped industry; survey and add to the facility register")
    if tentative and cls != "Unclassified Thermal Anomaly":
        verify.append("Low-confidence classification - confirm the cause before committing resources")
        if priority == "Immediate" and conf < 40:
            priority = "Urgent"
    if e.get("image_source"):     # same-day Worldview image, read for smoke / burn scar / cloud
        note = str(e.get("vision_note") or "")
        if e.get("vision_agrees"):
            basis.append(f"{e['image_source']} image of {e.get('image_date')}: {note.split('. ')[0].rstrip('.')}")
        elif "cloud" in note.lower():
            verify.append(f"Site was under cloud in the same-day {e['image_source']} image - no visual confirmation possible")
    if e.get("vision_agrees") is False:
        verify.append("Satellite imagery check disagreed with the classification - review before acting")

    order = {"Immediate": 0, "Urgent": 1, "Verify": 2, "Monitor": 3}
    heads = {
        "Immediate": f"Act now: {cls.lower()} - confirm and pre-alert responders",
        "Urgent": f"Respond within the hour: {cls.lower()}",
        "Verify": "Verify first: cause uncertain",
        "Monitor": f"Monitor: {cls.lower()} - routine follow-up",
    }
    return {"priority": priority, "rank": order[priority], "headline": heads[priority], "actions": actions,
            "verify": verify, "escalate_if": escalate, "basis": basis}
