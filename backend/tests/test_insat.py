import h5py
import numpy as np
import pandas as pd
from pyproj import Proj

from ingestion import insat_fire, insat_live


def _fake_scan(path, hot=True, dt_hot=30.0, night=False):
    n = 60
    p = Proj(proj="merc", lat_ts=17.75, lon_0=77.25, ellps="WGS84")
    x0, y0 = p(78.0, 21.0)
    x = x0 + 4000.0 * np.arange(n)
    y = y0 - 4000.0 * np.arange(n)
    counts = np.arange(1024)
    lut = (340.0 - 0.15 * counts).astype("float32")           # count -> K (monotonic decreasing, like the real ones)
    rad = ((lut / 300.0) ** 4).astype("float32")
    mir_t = np.full((n, n), 300.0, "float32")
    tir_t = np.full((n, n), 295.0, "float32")
    rng = np.random.default_rng(0)
    mir_t += rng.normal(0, 0.4, (n, n)).astype("float32")
    tir_t += rng.normal(0, 0.4, (n, n)).astype("float32")
    if hot:
        mir_t[30, 30] = 322.0
        tir_t[30, 30] = 322.0 - dt_hot
    to_count = lambda t: np.abs(lut[None, None, :] - t[..., None]).argmin(axis=2).astype("uint16")  # noqa: E731
    with h5py.File(path, "w") as f:
        f.attrs["Acquisition_Start_Time"] = b"20-SEP-2026T09:15:44"
        f.attrs["Satellite_Name"] = b"INSAT-3DR"
        f.create_dataset("X", data=x)
        f.create_dataset("Y", data=y)
        pi = f.create_dataset("Projection_Information", data=np.array([1], "int32"))
        pi.attrs["standard_parallel"] = np.array([17.75])
        pi.attrs["longitude_of_projection_origin"] = np.array([77.25])
        f.create_dataset("IMG_MIR", data=to_count(mir_t)[None])
        f.create_dataset("IMG_TIR1", data=to_count(tir_t)[None])
        f.create_dataset("IMG_MIR_TEMP", data=lut)
        f.create_dataset("IMG_TIR1_TEMP", data=lut)
        f.create_dataset("IMG_MIR_RADIANCE", data=rad)
        f.create_dataset("Sun_Elevation", data=np.full((1, n, n), -3000 if night else 5000, "int16"))


def test_detects_hot_pixel_and_locates_it(tmp_path):
    _fake_scan(tmp_path / "s.h5")
    d = insat_fire.detect(tmp_path / "s.h5", bbox=(0, 0, 90, 180))
    assert len(d) == 1
    p = Proj(proj="merc", lat_ts=17.75, lon_0=77.25, ellps="WGS84")
    x0, y0 = p(78.0, 21.0)
    lon, lat = p(x0 + 4000.0 * 30, y0 - 4000.0 * 30, inverse=True)
    assert abs(d.latitude[0] - lat) < 0.05 and abs(d.longitude[0] - lon) < 0.05
    assert d.frp[0] > 0 and d.daynight[0] == "D" and d.satellite[0] == "INSAT-3DR"


def test_hot_ground_without_mir_excess_is_not_a_fire(tmp_path):
    _fake_scan(tmp_path / "s.h5", dt_hot=12.0)     # warm surface: both channels rise together
    assert insat_fire.detect(tmp_path / "s.h5", bbox=(0, 0, 90, 180)).empty


def test_clear_scene_has_no_detections(tmp_path):
    _fake_scan(tmp_path / "s.h5", hot=False)
    assert insat_fire.detect(tmp_path / "s.h5", bbox=(0, 0, 90, 180)).empty


def test_confirmation_needs_a_neighbouring_scan():
    a = pd.DataFrame({"latitude": [20.0, 25.0], "longitude": [78.0, 80.0]})
    b = pd.DataFrame({"latitude": [20.03], "longitude": [78.02]})       # ~4 km from the first only
    c = pd.DataFrame({"latitude": [], "longitude": []})
    out = insat_live.confirm([a, b, c])
    assert sorted(out.latitude.round(2)) == [20.0, 20.03]               # the lone (25, 80) is dropped
    assert (out.n_scans == 2).all()


def test_insat_rows_get_time_in_dedupe_key_so_scans_do_not_collapse(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    frame = lambda t: pd.DataFrame({  # noqa: E731
        "latitude": [21.1], "longitude": [72.65], "brightness": [326.0], "tir1": [300.0], "dt": [26.0], "frp": [90.0],
        "confidence": [80.0], "daynight": ["D"], "pixel_km2": [14.0], "satellite": ["INSAT-3DR"],
        "acq_datetime": [datetime(2026, 9, 20, 7, t, tzinfo=timezone.utc)]})
    scans = [{"id": "1", "identifier": "a", "time": datetime(2026, 9, 20, 7, 15, tzinfo=timezone.utc)},
             {"id": "2", "identifier": "b", "time": datetime(2026, 9, 20, 7, 45, tzinfo=timezone.utc)}]
    it = iter([frame(15), frame(45)])
    monkeypatch.setattr(insat_live.mosdac_client, "available", lambda: True)
    monkeypatch.setattr(insat_live.mosdac_client, "list_scans", lambda a, b: scans)
    monkeypatch.setattr(insat_live, "_scan_detections", lambda s: next(it))
    out = insat_live.fetch_insat(hours=3)
    assert len(out) == 2 and out.dedupe_key.nunique() == 2


def test_frp_series_orders_scans_and_marks_sensor(tmp_path, monkeypatch):
    from db import database as D

    monkeypatch.setattr(D, "DB_PATH", tmp_path / "t.db")
    D.init_db()
    base = dict(latitude=21.1, longitude=72.65, acq_date="2026-09-20", instrument="IMAGER")
    recs = [dict(base, acq_time=t, frp=f, satellite="INSAT-3DR", dedupe_key=f"k{t}") for t, f in (("0715", 90.0), ("0745", 120.0), ("0815", 150.0))]
    recs.append(dict(base, acq_time="0800", frp=40.0, satellite="Aqua", instrument="MODIS", dedupe_key="kfirms"))
    D.upsert_hotspots(recs)
    conn = D.get_connection()
    hid = conn.execute("SELECT id FROM hotspots WHERE acq_time='0815'").fetchone()[0]
    conn.close()
    out = D.get_frp_series(hid)
    assert [p["t"][11:16] for p in out["series"]] == ["07:15", "07:45", "08:00", "08:15"]
    assert out["insat_points"] == 3 and out["series"][2]["sensor"] == "FIRMS"


def test_duplicate_scans_of_one_slot_are_collapsed():
    from datetime import datetime, timezone

    t = lambda h, m: datetime(2026, 9, 20, h, m, tzinfo=timezone.utc)  # noqa: E731
    scans = [{"identifier": n, "time": x} for n, x in (("a", t(4, 44)), ("b", t(4, 45)), ("c", t(5, 14)), ("d", t(5, 15)), ("e", t(5, 45)))]
    assert [s["identifier"] for s in insat_live.distinct_scans(scans)] == ["a", "c", "e"]
