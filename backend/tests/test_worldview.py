import io

from PIL import Image

from enrichment import worldview
from llm import vision_check
from risk.recommendations import recommend


def _jpg(colour=(90, 120, 80)):
    b = io.BytesIO()
    Image.new("RGB", (64, 64), colour).save(b, "JPEG")
    return b.getvalue()


class _Resp:
    def __init__(self, content): self.content = content
    def raise_for_status(self): pass


def _patch(monkeypatch, tmp_path, responses):
    from types import SimpleNamespace

    monkeypatch.setattr(worldview, "settings", SimpleNamespace(images_dir=tmp_path, offline_mode=False, external_timeout=10))
    calls = []

    class S:
        def get(self, url, params=None, timeout=None):
            calls.append(params["LAYERS"])
            return _Resp(responses.pop(0))
    monkeypatch.setattr(worldview, "get_session", lambda: S())
    return calls


def test_black_tile_falls_through_to_next_sensor_and_result_is_cached(monkeypatch, tmp_path):
    calls = _patch(monkeypatch, tmp_path, [_jpg((0, 0, 0)), _jpg()])
    s = worldview.get_scene(21.1, 72.65, "2026-09-20")
    assert s["ok"] and s["sensor"] == "MODIS Terra" and s["date"] == "2026-09-20"
    assert calls[0].startswith("VIIRS") and calls[1].startswith("MODIS_Terra")
    again = worldview.get_scene(21.1, 72.65, "2026-09-20")          # no more HTTP calls
    assert again["ok"] and again["cached"] and len(calls) == 2


def test_falls_back_to_previous_day_then_gives_up(monkeypatch, tmp_path):
    black = _jpg((0, 0, 0))
    _patch(monkeypatch, tmp_path, [black] * 6)
    assert worldview.get_scene(10.0, 70.0, "2026-09-20") == {"ok": False}


def test_vision_reading_never_contradicts_the_class(monkeypatch):
    scene = {"bytes": b"x", "sensor": "VIIRS", "resolution": "375 m", "date": "2026-09-20", "path": "/static/images/x.jpg"}
    monkeypatch.setattr(vision_check, "generate_with_image", lambda *a, **k: '{"smoke_visible": false, "burn_scar_visible": false, "cloud_covered": false, "note": "clear fields"}')
    r = vision_check.cross_check_worldview({"classification": "Wildfire", "frp": 30}, scene)
    assert r["agrees"] is None and r["suggested_class"] is None and r["image_source"] == "VIIRS 375 m"
    monkeypatch.setattr(vision_check, "generate_with_image", lambda *a, **k: '{"smoke_visible": true, "burn_scar_visible": false, "cloud_covered": false, "note": "plume to the east"}')
    assert vision_check.cross_check_worldview({"classification": "Wildfire", "frp": 30}, scene)["agrees"] is True


def test_recommendation_uses_image_evidence():
    base = dict(classification="Wildfire", severity="High", frp=80, confidence_score=80, image_source="VIIRS 375 m", image_date="2026-09-20")
    r = recommend(dict(base, vision_agrees=1, vision_note="Smoke plume visible. plume to the east"))
    assert any("Smoke plume visible" in b for b in r["basis"])
    r = recommend(dict(base, vision_agrees=None, vision_note="Site under cloud. thick cloud"))
    assert any("under cloud" in v for v in r["verify"])


def test_array_wrapped_model_answer_is_accepted(monkeypatch):
    scene = {"bytes": b"x", "sensor": "VIIRS", "resolution": "375 m", "date": "2026-09-20", "path": "/static/images/x.jpg"}
    monkeypatch.setattr(vision_check, "generate_with_image", lambda *a, **k: '[{"smoke_visible": true, "burn_scar_visible": false, "cloud_covered": false, "note": "plume"}]')
    assert vision_check.cross_check_worldview({"classification": "Wildfire", "frp": 30}, scene)["agrees"] is True
