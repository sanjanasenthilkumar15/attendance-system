import pytest

from api import evidence
from db import database as D
from risk.alerting import alert_info
from scripts.build_case_studies import annotate


def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "DB_PATH", tmp_path / "t.db")
    D.init_db()
    D.upsert_hotspots([dict(latitude=21.1, longitude=72.65, acq_date="2026-09-20", acq_time="0715", satellite="N",
                            instrument="VIIRS", frp=9.0, classification="Industrial Fire", dedupe_key="k1")])
    conn = D.get_connection()
    hid = conn.execute("SELECT id FROM hotspots").fetchone()[0]
    conn.close()
    return hid


def test_feedback_roundtrip_replace_and_summary(tmp_path, monkeypatch):
    hid = _db(tmp_path, monkeypatch)
    assert D.set_feedback(hid, "confirmed")["verdict"] == "confirmed"
    D.set_feedback(hid, "wrong_class", "Wildfire", "looks like grass")           # replaces, one verdict per detection
    m = D.get_feedback_map()
    assert len(m) == 1 and m[hid]["correct_class"] == "Wildfire"
    s = D.get_feedback_summary()
    assert s["reviewed"] == 1 and s["wrong_class"] == 1 and s["by_class"]["Industrial Fire"]["wrong_class"] == 1
    D.delete_feedback(hid)
    assert D.get_feedback_summary()["reviewed"] == 0


def test_feedback_rejects_bad_verdict_and_unknown_detection(tmp_path, monkeypatch):
    hid = _db(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        D.set_feedback(hid, "maybe")
    assert D.set_feedback(999999, "confirmed") is None


def test_false_alarm_verdict_silences_the_alert():
    hot = dict(severity="High", classification="Wildfire", frp=80.0, risk_score=80)
    assert alert_info(hot)["level"] == "critical"
    assert alert_info(dict(hot, feedback="false_alarm"))["level"] is None
    assert alert_info(dict(hot, feedback="confirmed"))["level"] == "critical"


def test_case_grading_is_honest_about_weak_signals():
    base = dict(outcome="flagged", firms_detections=3, detections=[{"frp": 2.0}], top={"frp": 3.5, "classification": "Industrial Fire"})
    weak = annotate(dict(base))
    assert weak["signal"] == "weak" and "routine" in weak["headline"].lower()
    assert annotate(dict(base, top={"frp": 60.0, "classification": "Industrial Fire"}))["signal"] == "strong"
    assert annotate(dict(base, top={"frp": 20.0, "classification": "Industrial Fire"}))["signal"] == "moderate"
    assert annotate(dict(outcome="not_visible", firms_detections=0))["signal"] == "none"


def test_evidence_payload_always_has_limits_and_sources():
    e = evidence.build()
    assert e["limits"] and e["sources"] and "insat" in e
