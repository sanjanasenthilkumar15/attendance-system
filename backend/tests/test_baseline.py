import pandas as pd

from classification import facility_baseline as FB
from risk.recommendations import recommend


def base(days, share=0.9, p95=20.0):
    return {"days_active": days, "static_share": share, "frp_p95": p95}


def test_no_history_is_new_heat():
    assert FB.assess(None, 30, "VIIRS")["status"] == "new-heat"
    assert FB.assess(None, 1.2, "MODIS")["status"] == "new-heat"
    assert FB.assess(base(2), 30, "VIIRS")["anomalous"]


def test_faint_viirs_heat_is_not_judged_against_a_modis_baseline():
    a = FB.assess(None, 1.4, "VIIRS")
    assert a["status"] == "unassessed" and not a["anomalous"]
    assert FB.assess(base(200), 1.4, "VIIRS")["status"] == "routine"      # an established source stays routine


def test_established_source_is_routine_unless_modis_frp_far_above_normal():
    assert FB.assess(base(200), 15, "MODIS")["status"] == "routine"
    assert FB.assess(base(200), 40, "MODIS")["status"] == "elevated"            # 2x the p95
    assert FB.assess(base(200), 400, "VIIRS")["status"] == "routine"            # FRP not comparable across sensors
    assert FB.assess(base(200), 400, "INSAT-3DR IMAGER")["status"] == "routine"


def test_site_whose_past_heat_was_only_transient_fires_is_sporadic():
    a = FB.assess(base(5, share=0.0), 30, "VIIRS")
    assert a["status"] == "sporadic" and a["anomalous"]
    assert FB.assess(base(5, share=0.8), 30, "VIIRS")["status"] == "occasional"


def test_assess_rows_only_judges_detections_on_the_site(monkeypatch):
    tab = pd.DataFrame({"facility_id": [1, 2], "radius_km": [1.5, 1.5], "days_active": [300, 0],
                        "static_share": [0.9, 0.0], "frp_p95": [20.0, 0.0]}).set_index("facility_id")
    monkeypatch.setattr(FB, "load", lambda: tab)
    df = pd.DataFrame({"nearest_facility_id": [1, 2, 1], "nearest_facility_dist_km": [0.4, 0.3, 6.0],
                       "frp": [30, 30, 30], "instrument": ["VIIRS"] * 3})
    out = FB.assess_rows(df)
    assert list(out.baseline_status) == ["routine", "new-heat", None]


def test_recommendation_escalates_abnormal_and_notes_routine():
    e = dict(classification="Industrial Fire", severity="Medium", frp=30, confidence_score=80,
             nearest_facility_name="X", nearest_facility_dist_km=0.3)
    assert recommend(dict(e, baseline_status="new-heat", baseline_note="no history"))["priority"] == "Immediate"
    routine = recommend(dict(e, baseline_status="routine", baseline_note="active on 200 days"))
    assert routine["priority"] == "Urgent" and any("normal for this site" in b for b in routine["basis"])


def test_baseline_is_mapped_onto_current_facility_ids_not_stale_ones(monkeypatch, tmp_path):
    """Database ids change whenever the facility table is rebuilt; the baseline must follow name + coordinates."""
    import db.database as D

    csv = tmp_path / "b.csv.gz"
    pd.DataFrame({"facility_id": [1, 2], "name": ["A plant", "B plant"], "latitude": [10.1234, 20.0], "longitude": [70.0, 80.5],
                  "radius_km": [1.5, 1.5], "days_active": [100, 0], "static_share": [0.9, 0.0], "frp_p95": [20.0, 0.0]}).to_csv(csv, index=False)
    monkeypatch.setattr(FB, "PATH", csv)
    monkeypatch.setattr(D, "get_facilities_v2", lambda limit=50000: [
        {"facility_id": 501, "name": "A plant", "latitude": 10.1234, "longitude": 70.0},
        {"facility_id": 777, "name": "B plant", "latitude": 20.0, "longitude": 80.5}])
    FB.reset()
    t = FB.load()
    assert list(t.index) == [501, 777] and t.loc[501, "days_active"] == 100
    FB.reset()
