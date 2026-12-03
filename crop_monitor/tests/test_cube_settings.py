"""crop_monitor.cube_settings — run.py --from-api 때 서버(api)의 큐브별 칸 · 높이 설정을 덮어 쓰는지 (2026-12-03).

네트워크 없이 camera_api.get 대신 가짜 함수를 넘긴다.
  - api 값이 있으면: 구멍 위치(CL · CR) · 식물 표 · 높이 계산 켜기 · 지금 보정(npz) 이 설정 파일 대신 쓰임
  - 없거나(404) 닿지 못하면: 설정 파일 그대로, 이유를 돌려줌
  - 표 모양이 growth.yaml 과 다르면 구멍 · 식물 표는 덮지 않음
  - clear() 뒤에는 설정 파일 그대로 (다른 시험에 영향 없음)
"""

import io
import urllib.error

import numpy as np
import pytest

from crop_monitor import cube_settings
from crop_monitor.modules.rose_growth.rose_pipeline.config import load_config
from crop_monitor.registry import height_config

HOLES = {f"R{r}C{c}": [round(0.1 + 0.2 * (c - 1), 4), round(0.2 + 0.25 * (r - 1), 4)] for r in (1, 2, 3) for c in (1, 2, 3, 4)}
PLANTS = [["O", "O", "O", "O"], ["X", "X", "X", "X"], ["O", "X", "O", "X"]]


def _npz() -> bytes:
    buf = io.BytesIO()
    np.savez(buf, K1=np.eye(3), size=np.array([640, 480]))
    return buf.getvalue()


def fake_get(settings=None, npz=None, fail=None):
    def get(path, binary=False):
        if fail is not None:
            raise fail
        if path.endswith("/cells"):
            return settings
        if path.endswith("/cells/calib/current.npz"):
            if npz is None:
                raise urllib.error.HTTPError(path, 404, "없음", {}, None)
            return npz
        raise AssertionError(path)
    return get


@pytest.fixture(autouse=True)
def _clear():
    cube_settings.clear()
    yield
    cube_settings.clear()


def test_api_values_override_files(tmp_path):
    base_cfg, base_h = load_config(), height_config()
    s = {"holes": {"CL": HOLES, "CR": HOLES}, "plants": PLANTS, "height_enabled": not base_h.enabled,
         "calib_id": "20261203T100000_A", "version": 7}
    r = cube_settings.load_from_api(tmp_path, get=fake_get(s, _npz()))
    assert r["source"] == "api" and r["version"] == 7 and r["calib_id"] == "20261203T100000_A"
    cfg = load_config()
    assert cfg["holes"]["CL"] == HOLES and cfg["holes"]["CR"] == HOLES
    assert cfg["layout"]["plants"] == PLANTS
    assert cfg["layout"]["rows"] == base_cfg["layout"]["rows"]       # 다른 값은 그대로
    h = height_config()
    assert h.enabled is (not base_h.enabled)
    assert h.calib == tmp_path / "stereo_calib_20261203T100000_A.npz" and h.calib.read_bytes() == _npz()
    cube_settings.clear()
    assert load_config()["layout"]["plants"] == base_cfg["layout"]["plants"]
    assert height_config().calib == base_h.calib


def test_no_calib_keeps_file_calib(tmp_path):
    base_h = height_config()
    s = {"holes": {"CL": HOLES, "CR": HOLES}, "plants": PLANTS, "height_enabled": True, "calib_id": None, "version": 1}
    assert cube_settings.load_from_api(tmp_path, get=fake_get(s))["calib_id"] is None
    assert height_config().calib == base_h.calib
    assert height_config().enabled is True


@pytest.mark.parametrize("fail, word", [(urllib.error.HTTPError("u", 404, "없음", {}, None), "아직 없음"),
                                        (OSError("연결 거부"), "닿지 못함")])
def test_fallback_to_files(tmp_path, fail, word):
    base = load_config()
    r = cube_settings.load_from_api(tmp_path, get=fake_get(fail=fail))
    assert r["source"] == "file" and word in r["reason"]
    assert cube_settings.active() is None
    assert load_config()["holes"] == base["holes"]


def test_shape_mismatch_keeps_file_holes(tmp_path):
    base = load_config()
    s = {"holes": {"CL": {"R1C1": [0.5, 0.5]}, "CR": {"R1C1": [0.5, 0.5]}}, "plants": [["O"]], "height_enabled": False,
         "calib_id": None, "version": 1}
    assert cube_settings.load_from_api(tmp_path, get=fake_get(s))["source"] == "api"
    cfg = load_config()
    assert cfg["holes"] == base["holes"] and cfg["layout"]["plants"] == base["layout"]["plants"]
