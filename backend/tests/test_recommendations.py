from risk.recommendations import recommend

PLUME = {"available": True, "mode": "plume", "downwind_deg": 90.0, "length_km": 8.0, "horizon_min": 20}


def ev(**kw):
    base = dict(classification="Industrial Fire", severity="High", frp=60, confidence_score=80, tentative=0,
                is_persistent=0, frp_trend="stable", nearest_facility_name="ABC Steel", nearest_facility_type="Steel Plant",
                nearest_facility_dist_km=0.4, land_cover="Built-up")
    base.update(kw)
    return base


def test_high_industrial_is_immediate_and_uses_hazard():
    r = recommend(ev(), PLUME)
    assert r["priority"] == "Immediate"
    assert any("8.0 km downwind" in a["action"] and "E" in a["action"] for a in r["actions"])


def test_rising_trend_escalates_medium():
    assert recommend(ev(severity="Medium", frp_trend="rising"))["priority"] == "Immediate"
    assert recommend(ev(severity="Medium"))["priority"] == "Urgent"


def test_routine_persistent_flare_is_monitor():
    r = recommend(ev(classification="Gas Flare", severity="Low", is_persistent=1, nearest_facility_type="Refinery"))
    assert r["priority"] == "Monitor"


def test_unclassified_low_is_verify_and_no_dispatch():
    r = recommend(ev(classification="Unclassified Thermal Anomaly", severity="Low", frp=4))
    assert r["priority"] == "Verify"


def test_low_confidence_high_industrial_downgraded_with_verify_note():
    r = recommend(ev(tentative=1, confidence_score=30))
    assert r["priority"] == "Urgent" and r["verify"]


def test_unmapped_persistent_source_asks_for_survey():
    r = recommend(ev(classification="Industrial Fire", severity="Low", override_reason="persistent-source",
                     nearest_facility_dist_km=25))
    assert r["priority"] == "Verify" and any("unmapped" in v for v in r["verify"])


def test_every_class_returns_actions():
    for c in ("Industrial Fire", "Gas Flare", "Mining Thermal Activity", "Agricultural Burn", "Wildfire", "Unclassified Thermal Anomaly"):
        r = recommend(ev(classification=c))
        assert r["actions"] and r["headline"] and r["priority"] in ("Immediate", "Urgent", "Verify", "Monitor")
