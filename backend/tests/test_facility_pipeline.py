"""Tests for the GEM + OGIM + OSM facility merge. GEM/OGIM inputs are SYNTHETIC fixtures
shaped like the real files (real downloads/auth aren't available in CI)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingestion.facility_merge import deduplicate_facilities  # noqa: E402
from ingestion.facility_schema import UNIFIED_COLUMNS, classifier_group  # noqa: E402


def _row(name, ftype, lat, lon, source, **kw):
    r = dict(name=name, facility_type=ftype, capacity_mw=None, fuel_type=None, status=None, state=None,
             district=None, latitude=lat, longitude=lon, source=source, source_id=f"{source}-{name}",
             is_flaring_site=False)
    r.update(kw)
    return r


def _df(*rows):
    return pd.DataFrame(rows, columns=UNIFIED_COLUMNS)


# ── dedupe ───────────────────────────────────────────────────────────────────
def test_cross_source_duplicate_keeps_gem_and_provenance():
    df = _df(
        _row("Reliance Jamnagar Refinery", "Oil & Gas", 22.3400, 69.8500, "OSM"),
        _row("Jamnagar Refinery (Reliance)", "Refinery", 22.3450, 69.8520, "GEM_oilgas", capacity_mw=1240.0),
    )
    out = deduplicate_facilities(df)
    assert len(out) == 1
    r = out.iloc[0]
    assert r["source"] == "GEM_oilgas" and r["sources"] == "GEM_oilgas,OSM" and r["n_merged"] == 2


def test_result_independent_of_input_order():
    rows = [
        _row("Vadinar Refinery Nayara", "Oil & Gas", 22.47, 69.71, "OSM"),
        _row("Nayara Vadinar Refinery", "Refinery", 22.47, 69.712, "GEM_oilgas"),
        _row("Nayara Vadinar Refinery", "Refinery", 22.471, 69.711, "OGIM"),
    ]
    a = deduplicate_facilities(_df(*rows))
    b = deduplicate_facilities(_df(*rows[::-1]))
    assert len(a) == len(b) == 1 and a.iloc[0]["source"] == b.iloc[0]["source"] == "GEM_oilgas"


def test_distinct_neighbouring_plants_not_merged():
    # shares only "power station"; ~0.8 km apart
    df = _df(
        _row("Kasaipalli Power Station", "Power Plant", 22.0000, 82.0000, "OSM"),
        _row("Chakabura Power Station", "Power Plant", 22.0070, 82.0000, "OSM"),
    )
    assert len(deduplicate_facilities(df)) == 2


def test_same_name_far_apart_not_merged():
    df = _df(
        _row("Tata Power Plant", "Power Plant", 19.0, 72.8, "OSM"),
        _row("Tata Power Plant", "Power Plant", 22.8, 86.2, "GEM_power"),
    )
    assert len(deduplicate_facilities(df)) == 2


def test_flaring_flag_survives_merge():
    df = _df(
        _row("Hazira Gas Plant", "Gas Plant", 21.11, 72.63, "GEM_oilgas"),
        _row("Hazira Gas Plant", "Gas Flare Site", 21.112, 72.631, "OGIM", is_flaring_site=True),
    )
    out = deduplicate_facilities(df)
    assert len(out) == 1 and bool(out.iloc[0]["is_flaring_site"]) is True


def test_unnamed_flare_merges_only_with_same_group_neighbour():
    df = _df(
        _row("Digboi Refinery", "Refinery", 27.39, 95.62, "GEM_oilgas"),
        _row("", "Gas Flare Site", 27.392, 95.621, "OGIM", is_flaring_site=True),
        _row("Some Coal Plant", "Coal Power Plant", 27.391, 95.622, "GEM_power"),
    )
    out = deduplicate_facilities(df)
    assert set(out["name"]) == {"Digboi Refinery", "Some Coal Plant"}
    assert bool(out.set_index("name").loc["Digboi Refinery", "is_flaring_site"]) is True


def test_non_latin_names_are_not_treated_as_blank():
    df = _df(
        _row("ရေနံတွင်း", "Oil & Gas", 20.0, 95.0, "OSM"),
        _row("Refinery Alpha", "Oil & Gas", 20.001, 95.0, "OSM"),
    )
    assert len(deduplicate_facilities(df)) == 2


def test_classifier_group_maps_new_types():
    assert classifier_group("Coal Power Plant") == "Power Plant"
    assert classifier_group("Refinery") == "Oil & Gas"
    assert classifier_group("Gas Flare Site") == "Oil & Gas"
    assert classifier_group("Steel Plant") == "Steel Plant"


# ── GEM ──────────────────────────────────────────────────────────────────────
def _write_gem(path, rows, header_row=2, sheet="Power facilities"):
    with pd.ExcelWriter(path) as xw:
        pd.DataFrame({"a": ["About"]}).to_excel(xw, sheet_name="About", index=False)
        body = pd.DataFrame(rows)
        pad = pd.DataFrame([[None] * len(body.columns)] * header_row)
        pd.concat([pad, pd.DataFrame([body.columns], columns=body.columns), body]).to_excel(
            xw, sheet_name=sheet, index=False, header=False)


def test_gem_power_column_detection_filters_and_aggregates(tmp_path):
    from ingestion.gem_client import load_gem_power

    _write_gem(tmp_path / "Global-Integrated-Power-Tracker-2026.xlsx", [
        {"Country/Area": "India", "Plant name": "Mundra", "Capacity (MW)": 800, "Type": "coal", "Status": "operating",
         "Latitude": 22.82, "Longitude": 69.53, "GEM location ID": "L1", "GEM unit/phase ID": "U1",
         "Subnational unit (province, state)": "Gujarat"},
        {"Country/Area": "India", "Plant name": "Mundra", "Capacity (MW)": 800, "Type": "coal", "Status": "operating",
         "Latitude": 22.82, "Longitude": 69.53, "GEM location ID": "L1", "GEM unit/phase ID": "U2",
         "Subnational unit (province, state)": "Gujarat"},
        {"Country/Area": "India", "Plant name": "Charanka", "Capacity (MW)": 600, "Type": "solar", "Status": "operating",
         "Latitude": 23.9, "Longitude": 71.2, "GEM location ID": "L2", "GEM unit/phase ID": "U3"},
        {"Country/Area": "Pakistan", "Plant name": "Guddu", "Capacity (MW)": 900, "Type": "oil/gas", "Status": "operating",
         "Latitude": 28.4, "Longitude": 69.7, "GEM location ID": "L3", "GEM unit/phase ID": "U4"},
    ])
    out = load_gem_power(tmp_path)
    assert len(out) == 1  # solar dropped, Pakistan dropped, 2 units -> 1 plant
    r = out.iloc[0]
    assert (r["name"], r["facility_type"], r["capacity_mw"], r["source"], r["source_id"], r["state"]) == \
           ("Mundra", "Coal Power Plant", 1600.0, "GEM_power", "L1", "Gujarat")
    assert list(out.columns) == UNIFIED_COLUMNS


def test_gem_missing_file_returns_empty_and_logs_error(tmp_path, caplog):
    from ingestion.gem_client import load_gem_facilities

    with caplog.at_level("ERROR"):
        out = load_gem_facilities(tmp_path)
    assert out.empty and list(out.columns) == UNIFIED_COLUMNS
    assert "SKIPPED" in caplog.text


def test_gem_oilgas_refinery_type_from_plant_type_column(tmp_path):
    from ingestion.gem_client import load_gem_oilgas

    _write_gem(tmp_path / "Global-Oil-and-Gas-Plant-Tracker-2026.xlsx", [
        {"Country": "India", "Plant name": "Jamnagar", "Plant type": "Refinery", "Capacity (MW)": None, "Fuel": "oil",
         "Status": "operating", "Latitude": 22.34, "Longitude": 69.85, "GEM location ID": "G1"},
    ])
    out = load_gem_oilgas(tmp_path)
    assert out.iloc[0]["facility_type"] == "Refinery" and out.iloc[0]["source"] == "GEM_oilgas"


# ── OGIM ─────────────────────────────────────────────────────────────────────
def test_ogim_maps_flaring_layer_and_drops_foreign():
    from ingestion.ogim_client import _to_frame

    feats = [
        {"geometry": {"type": "Point", "coordinates": [69.8, 22.3]},
         "properties": {"OGIM_ID": 1, "COUNTRY": "India", "STATE_PROV": "GUJARAT", "FAC_NAME": ""}},
        {"geometry": {"type": "Point", "coordinates": [90.4, 23.8]},
         "properties": {"OGIM_ID": 2, "COUNTRY": "Bangladesh"}},
    ]
    out = _to_frame(feats, "flaring", "Gas Flare Site", True)
    assert len(out) == 1
    r = out.iloc[0]
    assert r["facility_type"] == "Gas Flare Site" and bool(r["is_flaring_site"]) and r["source"] == "OGIM"


def test_ogim_auth_failure_is_loud_and_isolated(monkeypatch, caplog):
    import ingestion.ogim_client as og

    def boom():
        raise og.OGIMAuthError("earthengine authenticate needed")

    monkeypatch.setattr(og, "init_earth_engine", boom)
    with caplog.at_level("ERROR"):
        assert og.load_ogim_facilities().empty
    assert "SKIPPED" in caplog.text
    with pytest.raises(og.OGIMAuthError):
        og.load_ogim_facilities(strict=True)


# ── OSM wrapper ──────────────────────────────────────────────────────────────
def test_osm_standardize_shape():
    from ingestion.osm_client import _seed_facilities, standardize_osm

    out = standardize_osm(_seed_facilities())
    assert list(out.columns) == UNIFIED_COLUMNS and (out["source"] == "OSM").all() and len(out) > 50


# ── DB + classify wiring ─────────────────────────────────────────────────────
@pytest.fixture
def tmpdb(tmp_path, monkeypatch):
    from db import database

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "t.db")
    database.init_db()
    return database


def test_v2_roundtrip_and_classify_prefers_merged_with_fallback(tmpdb):
    from classification.classify import _resolve_facilities

    fallback = pd.DataFrame([{"id": 1, "name": "legacy", "facility_type": "Oil & Gas", "latitude": 1.0, "longitude": 1.0}])
    assert _resolve_facilities(fallback, True) is fallback          # v2 empty -> OSM-only fallback
    n = tmpdb.replace_facilities_v2([{**_row("Mundra TPS", "Coal Power Plant", 22.8, 69.5, "GEM_power"),
                                      "state": "Gujarat", "sources": "GEM_power"}])
    assert n == 1
    merged = _resolve_facilities(fallback, True)
    assert merged.iloc[0]["name"] == "Mundra TPS" and "id" in merged.columns
    assert _resolve_facilities(fallback, False) is fallback         # opt-out keeps old path


def test_identical_capacity_merges_despite_different_names():
    df = _df(
        _row("Hazira Power Plant", "Power Plant", 21.1600, 72.6800, "OSM", capacity_mw=515.0),
        _row("Hazira (Essar) power station", "Gas Power Plant", 21.1650, 72.6850, "GEM_power", capacity_mw=515.0),
    )
    out = deduplicate_facilities(df)
    assert len(out) == 1 and out.iloc[0]["source"] == "GEM_power"


def test_same_capacity_but_clashing_names_not_merged():
    df = _df(
        _row("Kasaipalli Power Station", "Power Plant", 22.0, 82.0, "OSM", capacity_mw=500.0),
        _row("Chakabura Power Station", "Power Plant", 22.01, 82.0, "GEM_power", capacity_mw=500.0),
    )
    assert len(deduplicate_facilities(df)) == 2


# ── review-driven improvements ───────────────────────────────────────────────
def test_on_site_radius_scales_with_capacity():
    from ingestion.facility_schema import on_site_radius_km

    assert on_site_radius_km(None) == on_site_radius_km(0) == on_site_radius_km("x") == 1.5
    assert on_site_radius_km(100) == 1.5
    assert 2.0 < on_site_radius_km(500) < 2.2
    assert on_site_radius_km(4760) == 4.0  # capped


def test_biomass_plants_excluded_from_matching_but_kept_in_table(tmpdb):
    from classification.classify import _resolve_facilities

    tmpdb.replace_facilities_v2([
        {**_row("Khajuri Biomass power station", "Biomass Power Plant", 21.7, 82.2, "GEM_power"), "sources": "GEM_power"},
        {**_row("Korba STPS", "Coal Power Plant", 22.37, 82.68, "GEM_power"), "sources": "GEM_power"},
    ])
    assert len(tmpdb.get_facilities_v2()) == 2
    used = _resolve_facilities(pd.DataFrame(), True)
    assert list(used["name"]) == ["Korba STPS"]


def test_operator_aliases_merge_renamed_refinery():
    df = _df(
        _row("Nayara Energy Vadinar Refinery", "Oil & Gas", 22.3822, 69.7189, "OSM"),
        _row("Essar Vadinar Refinery", "Refinery", 22.3830, 69.7195, "OGIM"),
    )
    assert len(deduplicate_facilities(df)) == 1


def test_osm_extra_classification_and_flare_flag():
    from ingestion.osm_client import _classify_extra, standardize_osm

    assert _classify_extra({"man_made": "works", "product": "cement"}) == "Cement Plant"
    assert _classify_extra({"man_made": "works", "product": "urea"}) == "Chemical/Cement"
    assert _classify_extra({"man_made": "works", "product": "sponge_iron"}) == "Steel Plant"
    assert _classify_extra({"man_made": "storage_tank", "content": "oil"}) == "Oil & Gas"
    out = standardize_osm(pd.DataFrame([{"name": "Flare", "facility_type": "Gas Flare Site", "latitude": 22.0,
                                          "longitude": 70.0, "osm_id": "node/1", "tags": "{}"}]))
    assert bool(out.iloc[0]["is_flaring_site"]) is True


# ── steel / cement / coal-mine trackers (synthetic fixtures shaped like the real files) ──
def _write_sheets(path, sheets):
    with pd.ExcelWriter(path) as xw:
        for name, rows in sheets.items():
            pd.DataFrame(rows).to_excel(xw, sheet_name=name, index=False)


def test_gem_cement_splits_coordinates_and_drops_grinding_plants(tmp_path):
    from ingestion.gem_client import load_gem_cement

    _write_sheets(tmp_path / "Plant-level data - Global Cement and Concrete Tracker - X.xlsx", {"Final data": [
        {"GEM plant ID": "P1", "Plant name (English)": "Satna Cement Plant", "Country/area": "India",
         "Subnational unit": "Madhya Pradesh", "Municipality": "Satna", "Coordinates": "24.595585, 80.858324",
         "Operating status": "operating", "Plant type": "integrated"},
        {"GEM plant ID": "P2", "Plant name (English)": "Grinder", "Country/area": "India", "Subnational unit": "Bihar",
         "Municipality": "X", "Coordinates": "25.0, 85.0", "Operating status": "operating", "Plant type": "grinding"},
        {"GEM plant ID": "P3", "Plant name (English)": "Old Kiln", "Country/area": "India", "Subnational unit": "Bihar",
         "Municipality": "Y", "Coordinates": "25.1, 85.1", "Operating status": "cancelled", "Plant type": "integrated"},
        {"GEM plant ID": "P4", "Plant name (English)": "Foreign", "Country/area": "Russia", "Subnational unit": "Z",
         "Municipality": "Z", "Coordinates": "56.8, 62.0", "Operating status": "operating", "Plant type": "integrated"},
    ]})
    out = load_gem_cement(tmp_path)
    assert list(out["name"]) == ["Satna Cement Plant"]
    r = out.iloc[0]
    assert (r["facility_type"], r["source"], r["state"], r["source_id"]) == ("Cement Plant", "GEM_cement", "Madhya Pradesh", "P1")
    assert abs(r["latitude"] - 24.595585) < 1e-6 and abs(r["longitude"] - 80.858324) < 1e-6


def test_gem_steel_joins_status_sheet_and_scales_radius(tmp_path):
    from ingestion.gem_client import load_gem_steel

    _write_sheets(tmp_path / "Plant-level_data_Global_Iron_and_Steel_Tracker_X.xlsx", {
        "Plant data": [
            {"GEM plant ID": "S1", "Plant name (English)": "Bhilai steel plant", "Country/area": "India",
             "Subnational unit": "Chhattisgarh", "Municipality": "Bhilai", "Coordinates": "21.2, 81.38",
             "Main production equipment": "BOF"},
            {"GEM plant ID": "S2", "Plant name (English)": "Dead steel plant", "Country/area": "India",
             "Subnational unit": "Bihar", "Municipality": "Q", "Coordinates": "25.0, 85.0", "Main production equipment": "EAF"},
        ],
        "Plant capacities and status": [
            {"GEM plant ID": "S1", "Country/area": "India", "Status": "operating",
             "Nominal crude steel capacity (ttpa)": 5000},
            {"GEM plant ID": "S2", "Country/area": "India", "Status": "retired",
             "Nominal crude steel capacity (ttpa)": "unknown"},
        ],
    })
    out = load_gem_steel(tmp_path)
    assert list(out["name"]) == ["Bhilai steel plant"]
    r = out.iloc[0]
    assert r["facility_type"] == "Steel Plant" and r["source"] == "GEM_steel" and r["fuel_type"] == "BOF"
    assert 2.2 < r["site_radius_km"] < 2.4  # 5 Mtpa


def test_gem_coal_mines_keep_operating_only_and_scale_radius(tmp_path):
    from ingestion.gem_client import load_gem_mines

    _write_sheets(tmp_path / "Global Coal Mine Tracker, X.xlsx", {"Non-closed mines": [
        {"GEM Mine ID": "M1", "Country / Area": "India", "Mine Name": "Gevra Coal Mine", "Status": "Operating",
         "Coal Type": "Subbituminous", "Mine Size (Km2)": 50.0, "Prefecture, District": "Korba",
         "State, Province": "Chhattisgarh", "Latitude": 22.33, "Longitude": 82.54},
        {"GEM Mine ID": "M2", "Country / Area": "India", "Mine Name": "Future Mine", "Status": "Proposed",
         "Coal Type": "Lignite", "Mine Size (Km2)": 3.0, "Prefecture, District": "X",
         "State, Province": "Odisha", "Latitude": 21.0, "Longitude": 84.0},
    ]})
    out = load_gem_mines(tmp_path)
    assert list(out["name"]) == ["Gevra Coal Mine"]
    r = out.iloc[0]
    assert r["facility_type"] == "Coal Mine" and r["source"] == "GEM_mines" and r["site_radius_km"] == 3.5


def test_site_radius_overrides_capacity_and_mines_map_to_mining_group():
    from ingestion.facility_schema import on_site_radius_km

    assert on_site_radius_km(None, site_radius_km=3.2) == 3.2
    assert on_site_radius_km(None, site_radius_km=99) == 5.0      # capped
    assert on_site_radius_km(500, site_radius_km=None) > 2.0      # falls back to the capacity rule
    assert classifier_group("Coal Mine") == "Mining"
    assert classifier_group("Cement Plant") == "Cement Plant"


# ── wiring into the existing solution ────────────────────────────────────────
def test_snapshot_roundtrip_and_auto_load_on_empty_table(tmpdb, tmp_path):
    rec = {**_row("Mundra TPS", "Coal Power Plant", 22.8, 69.5, "GEM_power", capacity_mw=4620.0),
           "state": "Gujarat", "sources": "GEM_power,OSM", "is_flaring_site": True, "site_radius_km": 4.0}
    tmpdb.replace_facilities_v2([rec])
    snap = tmp_path / "facilities_v2.json"
    assert tmpdb.export_facilities_v2_snapshot(snap) == 1

    tmpdb.replace_facilities_v2([{**rec, "name": "Other"}])
    assert tmpdb.ensure_facilities_v2(snap) == 0          # table already populated: untouched
    assert tmpdb.get_facilities_v2()[0]["name"] == "Other"

    conn = tmpdb.get_connection(); conn.execute("DELETE FROM industrial_facilities_v2"); conn.commit(); conn.close()
    assert tmpdb.ensure_facilities_v2(snap) == 1          # empty table: restored from snapshot
    row = tmpdb.get_facilities_v2()[0]
    assert row["name"] == "Mundra TPS" and row["sources"] == "GEM_power,OSM" and row["is_flaring_site"] == 1
    assert row["site_radius_km"] == 4.0


def test_merged_facilities_for_api_fall_back_to_osm_only(tmpdb, tmp_path, monkeypatch):
    monkeypatch.setattr(tmpdb, "FACILITIES_V2_SNAPSHOT", tmp_path / "missing.json")
    tmpdb.insert_facilities([{"name": "Legacy Refinery", "facility_type": "Oil & Gas", "latitude": 20.0,
                              "longitude": 70.0, "osm_id": "node/1", "tags": "{}", "geom_wkt": "POINT(70 20)"}])
    rows = tmpdb.get_facilities_merged()
    assert [r["name"] for r in rows] == ["Legacy Refinery"] and rows[0]["source"] == "OSM"
    assert rows[0]["facility_id"] and rows[0]["source_id"] == "node/1"
    tmpdb.replace_facilities_v2([{**_row("Merged Plant", "Coal Power Plant", 22.8, 69.5, "GEM_power"),
                                  "sources": "GEM_power"}])
    assert [r["name"] for r in tmpdb.get_facilities_merged()] == ["Merged Plant"]
    assert tmpdb.get_stats()["facilities_indexed"] == 1


# ── false-alarm validation ────────────────────────────────────────────────────
def test_false_alarm_stats_splits_on_facility_and_open_country():
    from scripts.validate_false_alarms import false_alarm_stats

    out = pd.DataFrame({
        "classification": ["Agricultural Burn", "Industrial Fire", "Gas Flare", "Agricultural Burn",
                           "Mining Thermal Activity", "Unclassified Thermal Anomaly"],
        "nearest_facility_dist_km": [30, 0.4, 20, 15, 1.0, 40],
        "on_facility": [False, True, False, False, True, False],
    })
    s = false_alarm_stats(out, "crop_residue")
    assert s["n"] == 6 and s["false_alarms"] == 2
    assert s["false_alarms_on_facility"] == 1 and s["false_alarms_open_country"] == 1
    assert s["detections_on_facility"] == 2
    assert s["open_country_false_alarm_rate_pct"] == 25.0      # 1 of the 4 open-country detections
    assert s["expected_class_pct"] == round(100 * 2 / 6, 2)
    assert false_alarm_stats(out.iloc[0:0], "forest_fire") == {"n": 0}


def test_osm_power_plants_refined_by_fuel_tag():
    from ingestion.osm_client import standardize_osm

    def row(name, src, i):
        import json
        tags = {"power": "plant"}
        if src:
            tags["plant:source"] = src
        return {"name": name, "facility_type": "Power Plant", "latitude": 20.0 + i * 0.5, "longitude": 75.0,
                "osm_id": f"way/{i}", "tags": json.dumps(tags)}

    out = standardize_osm(pd.DataFrame([
        row("Kudankulam", "nuclear", 1), row("BESS", "battery", 2), row("Husk plant", "biomass", 3),
        row("Coal TPS", "coal", 4), row("Unknown", None, 5), row("Shyala Hydroelectric Plant", None, 6),
        row("Mixed", "coal;biomass", 7),
    ]))
    assert set(out["name"]) == {"Husk plant", "Coal TPS", "Unknown", "Mixed"}
    types = dict(zip(out["name"], out["facility_type"]))
    assert types["Husk plant"] == "Biomass Power Plant" and types["Coal TPS"] == "Power Plant"
    assert types["Mixed"] == "Power Plant"  # any thermal fuel keeps it matchable


def test_merged_sources_reported_in_source_status(tmpdb):
    tmpdb.replace_facilities_v2([
        {**_row("Mundra TPS", "Coal Power Plant", 22.8, 69.5, "GEM_power"), "sources": "GEM_power,OSM"},
        {**_row("Digboi Refinery", "Refinery", 27.39, 95.62, "OGIM"), "sources": "OGIM"},
        {**_row("Gevra Coal Mine", "Coal Mine", 22.33, 82.54, "GEM_mines"), "sources": "GEM_mines"},
        {**_row("Local Works", "Industrial Works", 20.0, 75.0, "OSM"), "sources": "OSM"},
    ])
    assert tmpdb.merged_facility_source_counts() == {"GEM": 2, "OGIM": 1, "OSM": 2, "total": 4}
    tmpdb.report_merged_facility_sources()
    st = {r["source"]: r for r in tmpdb.get_source_status()}
    assert st["GEM trackers"]["records"] == 2 and st["OGIM"]["records"] == 1


# ── site-level hazard ─────────────────────────────────────────────────────────
from datetime import datetime, timezone  # noqa: E402


def _fetch(speed_fn, dir_fn):
    """Fake hourly fetcher: speed_fn(day_iso, hour) / dir_fn(day_iso, hour)."""
    def f(lat, lon, day):
        return {"speed": [speed_fn(day, h) for h in range(24)], "dir": [dir_fn(day, h) for h in range(24)],
                "gust": [None] * 24}
    return f


WHEN = datetime(2026, 9, 10, 2, 30, tzinfo=timezone.utc)


def test_vector_mean_handles_wraparound():
    from enrichment.hazard import vector_mean

    d, s, r = vector_mean([(4.0, 350.0), (4.0, 10.0)])
    assert min(d, 360 - d) < 1.0 and 3.9 < s < 4.1 and r > 0.98        # 0 deg, not 180 deg


def test_steady_wind_gives_narrow_plume_pointing_downwind():
    from enrichment.hazard import site_hazard

    z = site_hazard(23.8, 86.4, WHEN, "Low", hourly_fetch=_fetch(lambda d, h: 5.0, lambda d, h: 270.0))
    assert z["available"] and z["quality"] == "hourly" and z["mode"] == "plume"
    assert z["wind_from_deg"] == 270.0 and z["downwind_deg"] == 90.0          # from the west -> drifts east
    assert z["half_angle_deg"] == 15.0 and z["length_km"] == 3.0              # 5 m/s * 10 min
    assert z["sector"]["span_deg"] <= 31 and "dashed" not in z["summary"]


def test_severity_scales_reach_but_is_capped():
    from enrichment.hazard import site_hazard

    f = _fetch(lambda d, h: 8.0, lambda d, h: 200.0)
    low, high = (site_hazard(23.8, 86.4, WHEN, s, hourly_fetch=f) for s in ("Low", "High"))
    assert low["length_km"] == 4.8 and high["length_km"] == 12.0              # 8 m/s: 10 min vs capped 30 min


def test_calm_wind_is_a_circle_not_an_arrow():
    from enrichment.hazard import site_hazard

    z = site_hazard(23.8, 86.4, WHEN, "Medium", hourly_fetch=_fetch(lambda d, h: 0.6, lambda d, h: 90.0))
    assert z["mode"] == "stagnant" and z["length_km"] == 3.0


def test_wildly_shifting_wind_is_marked_variable():
    from enrichment.hazard import site_hazard

    z = site_hazard(23.8, 86.4, WHEN, "Low", hourly_fetch=_fetch(lambda d, h: 3.0, lambda d, h: (h * 15.0) % 360))
    assert z["mode"] == "variable" and z["sector"]["span_deg"] >= 180


def test_moderate_shift_widens_the_sector_but_keeps_a_plume():
    from enrichment.hazard import site_hazard

    z = site_hazard(23.8, 86.4, WHEN, "Low",
                    hourly_fetch=_fetch(lambda d, h: 4.0, lambda d, h: 200.0 + h * 4.2))   # wind veers ~100 deg over the day
    assert z["mode"] == "plume" and z["sector"]["span_deg"] > 31 and "dashed outline" in z["summary"]


def test_daily_fallback_is_flagged_and_wider():
    from enrichment.hazard import site_hazard

    z = site_hazard(23.8, 86.4, WHEN, "Low", hourly_fetch=lambda *a: None,
                    daily_fetch=lambda lat, lon, day: {"speed_ms": 3.0, "direction_deg": 100.0})
    assert z["quality"] == "daily" and z["half_angle_deg"] == 35.0 and z["sector"] is None
    assert "daily-average" in z["note"]
    none = site_hazard(23.8, 86.4, WHEN, "Low", hourly_fetch=lambda *a: None,
                       daily_fetch=lambda lat, lon, day: {"speed_ms": None, "direction_deg": None})
    assert none["available"] is False


def test_same_site_same_time_is_deterministic():
    from enrichment.hazard import site_hazard

    f = _fetch(lambda d, h: 2.0 + h * 0.1, lambda d, h: 40.0 + h * 5.0)
    assert site_hazard(23.8, 86.4, WHEN, "Low", hourly_fetch=f) == site_hazard(23.8, 86.4, WHEN, "Low", hourly_fetch=f)


def test_hazard_zone_is_shared_within_an_episode_but_not_across_months(tmpdb, monkeypatch):
    from fastapi.testclient import TestClient

    conn = tmpdb.get_connection()
    rows = [(1, "2026-06-01", "0405", 23.80, "High"),   # an old, unrelated burn at the same site
            (2, "2026-09-17", "0323", 23.76, "Medium"), (3, "2026-09-18", "1945", 23.78, "Low"),
            (4, "2026-09-19", "1945", 23.79, "Low"), (5, "2026-09-19", "1945", 23.77, "Medium")]
    for i, date, tm, lat, sev in rows:
        conn.execute("INSERT INTO hotspots (id, latitude, longitude, acq_date, acq_time, severity, cluster_id, dedupe_key) "
                     "VALUES (?,?,?,?,?,?,?,?)", (i, lat, 86.4, date, tm, sev, 7, f"k{i}"))
    conn.execute("INSERT INTO clusters (cluster_id, center_lat, center_lon, first_seen, last_seen, n_detections) "
                 "VALUES (7, 23.78, 86.40, '2026-06-01', '2026-09-19', 5)")
    conn.commit(); conn.close()

    import enrichment.wind as wind
    monkeypatch.setattr(wind, "get_wind_hourly", lambda lat, lon, day: {"speed": [3.0] * 24, "dir": [45.0] * 24, "gust": [None] * 24})

    from main import app
    client = TestClient(app)
    z = {i: client.get(f"/api/hazard?hotspot_id={i}").json() for i in (1, 2, 3, 4, 5)}
    assert z[2] == z[3] == z[4] == z[5]                                       # same episode -> identical zone
    assert z[2]["as_of"] == "2026-09-19T19:45Z" and z[2]["severity"] == "Medium"   # worst severity at that moment
    assert z[2]["origin"] == {"lat": 23.78, "lon": 86.4} and z[2]["episode"]["n"] == 4 and z[2]["scope"] == "site"
    assert z[1]["as_of"] == "2026-06-01T04:05Z" and z[1]["severity"] == "High" and z[1]["episode"]["n"] == 1
    assert z[1] != z[2]                                                       # a burn months earlier gets its own zone
    assert client.get("/api/hazard?hotspot_id=999").status_code == 404


# ── footprint land cover ──────────────────────────────────────────────────────
def test_footprint_label_is_dominant_class_but_built_up_at_25_percent():
    from enrichment.landcover import summarise_footprint

    # the JSW Vijayanagar case: a "Forest" point sample inside 64% bare / 26% built-up / 8% tree footprint
    code, label, mix = summarise_footprint({60: 0.64, 50: 0.26, 10: 0.08, 40: 0.02})
    assert label == "Built-up" and code == 50 and mix["Barren/Desert"] == 0.64
    assert summarise_footprint({10: 0.72, 50: 0.18, 60: 0.10})[1] == "Forest"
    assert summarise_footprint({40: 0.9, 10: 0.1}) == (40, "Cropland", {"Cropland": 0.9, "Forest": 0.1})
    assert summarise_footprint({60: 0.8, 50: 0.2})[1] == "Barren/Desert"           # 20% built-up stays barren
    assert summarise_footprint({20: 0.3, 30: 0.3, 60: 0.4})[1] == "Shrubland"       # shrub+grass merge (0.6 > 0.4)


def test_land_cover_cache_prefers_footprints_and_falls_back_offline(tmpdb, monkeypatch):
    import json
    import enrichment.landcover as lc

    monkeypatch.setattr(lc, "_STAC_OK", False)                       # no network path in this test
    tmpdb.landcover_cache_set(20.123, 80.456, "Built-up", 50, source="stac-fp", mix=json.dumps({"Built-up": 0.6, "Barren/Desert": 0.4}))
    tmpdb.landcover_cache_set(21.0, 81.0, "Forest", 10, source="stac")   # legacy single-pixel row
    a = lc.get_land_cover(20.123, 80.456)
    assert a["land_cover"] == "Built-up" and a["source"] == "cache" and a["mix"]["Barren/Desert"] == 0.4
    b = lc.get_land_cover(21.0, 81.0)
    assert b["land_cover"] == "Forest" and b["source"] == "cache-point" and b["mix"] is None
    assert lc.get_land_cover(5.5, 5.5)["source"] == "heuristic"


# ── context rules (pure function) ─────────────────────────────────────────────
def _ctx(cls, frp=2.0, dist=40.0, near=False, group="Power Plant", lc="Forest", forest=0.0, shrub=0.0, crop=0.0):
    from classification.classify import context_override

    return context_override(cls, frp, dist, near, group, lc, forest, shrub, crop)


def test_faint_forest_fire_far_from_industry_is_a_wildfire_at_any_frp():
    assert _ctx("Unclassified Thermal Anomaly", frp=1.2, forest=0.9) == ("Wildfire", "context-forest")
    assert _ctx("Unclassified Thermal Anomaly", frp=1.2, forest=0.3, lc="Forest") == ("Unclassified Thermal Anomaly", None)
    # shrub/grass keeps the old FRP gate
    assert _ctx("Unclassified Thermal Anomaly", frp=1.2, lc="Shrubland", shrub=0.9) == ("Unclassified Thermal Anomaly", None)
    assert _ctx("Unclassified Thermal Anomaly", frp=5.0, lc="Shrubland", shrub=0.9) == ("Wildfire", "context-vegetation")
    # within 10 km of industry the land is not a strong enough prior
    assert _ctx("Unclassified Thermal Anomaly", frp=1.2, dist=6.0, forest=0.9) == ("Unclassified Thermal Anomaly", None)


def test_cropland_far_from_industry_is_crop_burning():
    assert _ctx("Unclassified Thermal Anomaly", frp=3.0, lc="Cropland", crop=0.7) == ("Agricultural Burn", "context-cropland")


def test_wildfire_needs_fuel_and_crop_burning_needs_crops():
    # the model called high-FRP fires on 100% cropland "Wildfire": there is no forest to burn
    assert _ctx("Wildfire", frp=20.0, lc="Cropland", crop=1.0) == ("Agricultural Burn", "fuel-cropland")
    assert _ctx("Wildfire", frp=20.0, lc="Cropland", crop=0.7, forest=0.2) == ("Wildfire", None)      # enough tree cover: keep
    assert _ctx("Agricultural Burn", frp=3.0, forest=0.95, crop=0.0) == ("Wildfire", "fuel-forest")
    assert _ctx("Agricultural Burn", frp=3.0, forest=0.95, crop=0.3) == ("Agricultural Burn", None)   # mixed farmland


def test_industrial_rules_are_untouched_by_land_cover():
    assert _ctx("Agricultural Burn", frp=130.0, lc="Cropland", crop=1.0) == ("Industrial Fire", "frp-ceiling")
    assert _ctx("Wildfire", frp=20.0, dist=0.5, near=True, group="Steel Plant", lc="Cropland", crop=1.0) == ("Industrial Fire", "on-facility")
    assert _ctx("Industrial Fire", frp=20.0, dist=0.5, near=True, group="Steel Plant") == ("Industrial Fire", None)
    assert _ctx("Wildfire", frp=20.0, dist=5.0, lc="Cropland", crop=1.0) == ("Wildfire", None)         # near industry: rule 4 stays off
    assert _ctx("Unclassified Thermal Anomaly", frp=200.0, lc="Barren/Desert") == ("Industrial Fire", "very-high-frp")


# ── VIIRS Nightfire loader + FIRMS matching ───────────────────────────────────
def _vnf_csv(tmp_path):
    rows = [  # lat, lon, temp, rh, scan time
        (22.34, 69.85, 1650, 9.5, "2026/08/26 20:31:10.100"),      # India, hot (Jamnagar flare-like)
        (23.80, 86.40, 980, 3.1, "2026/08/26 20:31:40.000"),       # India, cool
        (23.90, 86.50, 999999, 999999, "2026/08/26 20:32:00.000"), # India, temperature not fitted
        (65.77, 24.19, 957, 4.5, "2026/08/26 00:04:08.605"),       # not India
    ]
    df = pd.DataFrame({
        "Lat_GMTCO": [r[0] for r in rows], "Lon_GMTCO": [r[1] for r in rows], "Temp_BB": [r[2] for r in rows],
        "RH": [r[3] for r in rows], "Area_BB": [50.0] * 4, "Cloud_Mask": [0] * 4, "Date_Mscan": [r[4] for r in rows],
    })
    p = tmp_path / "VNF_npp_d20260826_noaa_v30-ez.csv"
    df.to_csv(p, index=False)
    return p


def test_vnf_loader_filters_to_india_and_marks_unfitted_temperatures(tmp_path):
    from ingestion.vnf_client import load_vnf_csv, temperature_group

    v = load_vnf_csv(_vnf_csv(tmp_path))
    assert len(v) == 3 and set(v["date"]) == {"2026-08-26"}                   # the Finland row is dropped
    assert list(v["has_temp"]) == [True, True, False] and v["temp_k"].isna().sum() == 1
    assert temperature_group(1650) == "hot" and temperature_group(1300) == "warm"
    assert temperature_group(980) == "cool" and temperature_group(None) == "unknown"


def test_vnf_matches_only_the_same_pass_and_place():
    from scripts.validate_vnf import match_to_firms

    vnf = pd.DataFrame({
        "latitude": [22.3400, 23.8000, 10.0000, 20.0000], "longitude": [69.8500, 86.4000, 77.0000, 75.0000],
        "scan_time": pd.to_datetime(["2026-08-26 20:31:10", "2026-08-26 20:31:40", "2026-08-26 20:32:00", "2026-08-26 20:33:00"], utc=True),
    })
    firms = pd.DataFrame({
        "latitude": [22.3420, 23.8300, 10.0002, 20.0000], "longitude": [69.8500, 86.4000, 77.0000, 75.0000],   # 0.2 km / 3.3 km / 0.02 km / 0 km
        "acq_date": ["2026-08-26"] * 4, "acq_time": ["2031", "2031", "0640", "2032"],                           # 3rd is the wrong pass
    })
    m = match_to_firms(vnf, firms)
    assert list(m["firms_idx"].notna()) == [True, False, False, True]         # near+same pass / too far / wrong pass / exact
    assert m.loc[0, "match_km"] < 0.3 and m.loc[1, "match_km"] > 3


def test_vnf_summary_reports_temperature_shares():
    from scripts.validate_vnf import summarise

    s = summarise(pd.DataFrame({"temp_k": [1700.0, 1500.0, 1300.0, 900.0], "rh_mw": [5.0, 4.0, 3.0, 2.0]}))
    assert s["n"] == 4 and s["pct_hot_ge_1400k"] == 50.0 and s["pct_warm_1200_1400k"] == 25.0 and s["pct_cool_lt_1200k"] == 25.0
    assert summarise(pd.DataFrame({"temp_k": [], "rh_mw": []})) == {"n": 0}


# ── persistent-source model features ─────────────────────────────────────────
def test_static_features_context_and_history():
    from classification import static_features as SF

    fac = pd.DataFrame([
        {"latitude": 23.80, "longitude": 86.40, "facility_type": "Coal Mine", "capacity_mw": None, "site_radius_km": 3.0, "is_flaring_site": False},
        {"latitude": 21.11, "longitude": 72.63, "facility_type": "Gas Flare Site", "capacity_mw": None, "site_radius_km": None, "is_flaring_site": True},
    ])
    det = pd.DataFrame({"latitude": [23.801, 10.0], "longitude": [86.401, 77.0], "month": [1, 7]})
    ctx = SF.build_context(det, [{"Built-up": 0.3, "Barren/Desert": 0.6, "Mixed Forest": 0.1}, None], fac)
    assert list(ctx.columns) == SF.CONTEXT
    r0, r1 = ctx.iloc[0], ctx.iloc[1]
    assert r0.fac_on_site == 1.0 and r0.fac_dist_km < 0.5 and r0.fac_radius_km == 3.0
    assert r0.lc_forest == 0.1 and abs(r0.lc_other) < 1e-9                    # Mixed Forest counts as forest; mix sums to 1
    assert r1.fac_on_site == 0.0 and r1.fac_dist_km == 100.0 and np.isnan(r1.lc_crop)   # far away; no land cover known
    assert ctx.iloc[0][[c for c in SF.CONTEXT if c.startswith("fac_grp_")]].sum() == 1.0   # exactly one facility group


def test_history_features_never_see_the_rows_own_month():
    from classification import static_features as SF

    lat = np.array([20.0, 20.0, 20.0, 20.0, 25.0]); lon = np.array([80.0, 80.0, 80.0, 80.0, 85.0])
    month = np.array([1, 2, 2, 3, 1]); static = np.array([1.0, 0.0, 1.0, 1.0, 0.0])
    h = SF.history_features(lat, lon, lat, lon, static, layer_month=month, month=month)
    # row 0 (month 1): sees months 2,2,3 -> 3 neighbours, 2 static; row 1 (month 2): sees months 1,3 -> 2, 2 static
    assert list(h.hist_nearby[:2]) == [3, 2] and list(h.hist_static_nearby[:2]) == [2, 2]
    assert h.hist_nearby[4] == 0                                                # isolated cell
    inf = SF.history_features(np.array([20.0]), np.array([80.0]), lat, lon, static)   # inference: past-year layer, all months
    assert inf.hist_nearby[0] == 4 and inf.hist_static_nearby[0] == 3


def test_static_sensor_features():
    from classification import static_features as SF

    s = SF.build_sensor(pd.DataFrame({"frp": [12.0], "brightness": [330.0], "bright_t31": [300.0], "confidence": [70],
                                      "scan": [2.0], "track": [1.5], "daynight": ["N"]}))
    assert list(s.columns) == SF.SENSOR
    r = s.iloc[0]
    assert r.t21_minus_t31 == 30.0 and r.pixel_km2 == 3.0 and r.frp_density == 4.0 and r.is_night == 1.0


# ── persistent-source gating (classify.context_override + static_model) ───────────────────────────
def _ovr(cls="Industrial Fire", **kw):
    from classification.classify import context_override
    a = dict(frp=5.0, dist_km=0.5, near_facility=True, fac_group="Steel Plant", land_cover="Built-up",
             forest_frac=0.0, shrub_frac=0.0, crop_frac=0.0)
    a.update(kw)
    return context_override(cls, a.pop("frp"), a.pop("dist_km"), a.pop("near_facility"), a.pop("fac_group"),
                            a.pop("land_cover"), a.pop("forest_frac"), a.pop("shrub_frac"), a.pop("crop_frac"), **a)


def test_on_facility_unchanged_without_static_model():
    assert _ovr("Wildfire") == ("Industrial Fire", "on-facility")


def test_on_facility_transient_is_uncertain_not_crop_or_forest_fire():
    # land cover is not trusted inside a plant boundary (WorldCover labels plant ground as cropland / trees)
    assert _ovr("Industrial Fire", p_static=0.05, forest_frac=0.8, land_cover="Forest") == ("Unclassified Thermal Anomaly", "transient-at-facility")
    assert _ovr("Industrial Fire", p_static=0.05, crop_frac=1.0, land_cover="Cropland") == ("Unclassified Thermal Anomaly", "transient-at-facility")
    assert _ovr("Agricultural Burn", p_static=0.05, crop_frac=1.0, land_cover="Cropland")[0] == "Unclassified Thermal Anomaly"


def test_forested_mine_lease_keeps_a_wildfire_label():
    got = _ovr("Industrial Fire", fac_group="Mining", p_static=0.05, forest_frac=0.9, land_cover="Forest", built_frac=0.02)
    assert got == ("Wildfire", "transient-at-facility")
    assert _ovr("Industrial Fire", fac_group="Mining", p_static=0.05, forest_frac=0.9, built_frac=0.3)[0] == "Unclassified Thermal Anomaly"


def test_on_facility_persistent_kept_and_flares_always_persistent():
    assert _ovr("Wildfire", p_static=0.6) == ("Industrial Fire", "on-facility")
    assert _ovr("Wildfire", p_static=0.01, fac_group="Oil & Gas", fac_type="Gas Flare Site")[1] == "on-facility"


def test_unmapped_persistent_source_flagged():
    got = _ovr("Agricultural Burn", near_facility=False, dist_km=30.0, fac_group="", p_static=0.95)
    assert got == ("Industrial Fire", "persistent-source")
    assert _ovr("Agricultural Burn", near_facility=False, dist_km=30.0, fac_group="", p_static=0.4)[1] != "persistent-source"


def test_static_model_predict_shape_and_missing_files(tmp_path, monkeypatch):
    from classification import static_model
    monkeypatch.setattr(static_model, "MODEL_PATH", tmp_path / "nope.joblib")
    static_model.reset()
    assert static_model.load() is None
    static_model.reset()
