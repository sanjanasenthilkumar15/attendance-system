from risk.alerting import alert_info


def r(**kw):
    base = dict(severity="Medium", classification="Industrial Fire", frp=2.0, baseline_status="routine",
                frp_trend="stable", satellite="N", nearest_facility_name="Jindal Steel", risk_score=45)
    base.update(kw)
    return base


def test_routine_faint_industrial_heat_is_not_an_alert():
    a = alert_info(r())
    assert a["level"] is None and "routine" in a["reason"]
    assert alert_info(r(baseline_status="unassessed"))["level"] is None


def test_abnormal_for_site_is_critical_even_at_medium():
    assert alert_info(r(baseline_status="new-heat"))["level"] == "critical"
    assert alert_info(r(baseline_status="elevated", severity="Low"))["level"] is None      # low risk stays quiet


def test_rising_or_hot_industrial_medium_alerts():
    assert alert_info(r(frp_trend="rising", frp=9.0))["level"] == "warning"
    assert alert_info(r(frp_trend="rising", frp=45.0))["level"] == "critical"
    assert alert_info(r(frp_trend="rising", frp=1.3))["level"] is None      # noise on a tiny pixel
    assert alert_info(r(frp=35.0))["level"] == "warning"
    assert alert_info(r(satellite="INSAT-3DR", frp=90.0))["level"] == "warning"


def test_high_risk_is_critical_unless_plainly_routine_and_faint():
    assert alert_info(r(severity="High", frp=80.0, baseline_status=None))["level"] == "critical"
    assert alert_info(r(severity="High", frp=6.0))["level"] == "warning"


def test_wildfire_and_crop_burn_medium_are_warnings():
    assert alert_info(r(classification="Wildfire", baseline_status=None))["level"] == "warning"
    assert alert_info(r(classification="Agricultural Burn", baseline_status=None))["level"] == "warning"
