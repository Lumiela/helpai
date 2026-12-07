"""run.py --no-vlm · --pair (2026-12-04, 카메라 점검 페이지 '이미지 처리').

네트워크·모델 없이 확인한다.
  - CROP_MONITOR_VLM=off 면 생장 단계는 키가 없을 때와 같은 길(VLM 끔)로, 경고는 '이번 실행은 끔'
  - 잎 이상은 VLM 재확인을 만들지 않고 경고만
  - camera_api.find_pair 는 그날 쌍 중 하나만 돌려주고 없으면 None
"""

import numpy as np
import pytest

from crop_monitor import camera_api, keys
from crop_monitor.modules.rose_disease import adapter as disease
from crop_monitor.modules.rose_growth import adapter as growth


class Stop(Exception):
    pass


def test_vlm_off_reads_env(monkeypatch):
    monkeypatch.delenv("CROP_MONITOR_VLM", raising=False)
    assert keys.vlm_off() is False
    monkeypatch.setenv("CROP_MONITOR_VLM", "off")
    assert keys.vlm_off() is True
    monkeypatch.setenv("CROP_MONITOR_VLM", "on")
    assert keys.vlm_off() is False


def test_growth_uses_no_key_path_when_off(monkeypatch):
    seen = {}

    def fake_pipeline(config_path, has_key, on_missing_key):
        seen.update(has_key=has_key, on_missing_key=on_missing_key)
        raise Stop

    monkeypatch.setattr(growth, "_pipeline", fake_pipeline)
    monkeypatch.setattr(growth, "read_key", lambda: "k")
    monkeypatch.setenv("CROP_MONITOR_VLM", "off")
    with pytest.raises(Stop):
        growth.run({}, {"config": "config/rose/growth.yaml", "on_missing_key": "error"})
    assert seen == {"has_key": False, "on_missing_key": "disable_vlm"}

    monkeypatch.delenv("CROP_MONITOR_VLM")
    with pytest.raises(Stop):
        growth.run({}, {"config": "config/rose/growth.yaml", "on_missing_key": "error"})
    assert seen == {"has_key": True, "on_missing_key": "error"}


def test_disease_skips_verifier_when_off(monkeypatch):
    class PL:
        cfg = {"cls_weights": "leaf_cls_yolov8m.pt"}

    monkeypatch.setattr(disease, "_pipeline", lambda *a: PL())

    def no_verifier(v):
        raise AssertionError("VLM 을 만들면 안 됨")

    monkeypatch.setattr(disease, "_verifier", no_verifier)
    monkeypatch.setenv("CROP_MONITOR_VLM", "off")
    out, warnings = disease.run({}, {"cameras": [], "vlm": {"enabled": True}})
    assert out["vlm"] is None
    assert "잎 이상: 이번 실행은 VLM 재확인을 끔" in warnings


def test_find_pair(monkeypatch):
    rows = {"CL": {"cam": "CUBE001-C1", "date": "2026-12-04", "file": "a.jpg"},
            "CR": {"cam": "CUBE001-C2", "date": "2026-12-04", "file": "b.jpg"}}
    monkeypatch.setattr(camera_api, "list_pairs", lambda day: [
        {"pair_id": "aaa111", "taken_at": "2026-12-04T01:00:00", "rows": rows},
        {"pair_id": "bbb222", "taken_at": "2026-12-04T02:00:00", "rows": rows},
    ])
    monkeypatch.setattr(camera_api, "fetch_image", lambda row: np.zeros((2, 2, 3), np.uint8) + (1 if row["file"] == "a.jpg" else 2))
    p = camera_api.find_pair("2026-12-04", "bbb222")
    assert p["pair_id"] == "bbb222" and p["taken_at"] == "2026-12-04T02:00:00"
    assert sorted(p["images"]) == ["CL", "CR"]
    assert int(p["images"]["CR"][0, 0, 0]) == 2
    assert camera_api.find_pair("2026-12-04", "zzz") is None
