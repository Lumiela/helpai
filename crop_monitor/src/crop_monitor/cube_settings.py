"""서버(api)에 큐브별로 저장된 칸·높이 설정 (2026-12-03, 랩탑 ClaudeCode).

대시보드 "칸 · 높이 설정" 페이지에서 고친 값은 api 를 거쳐 Supabase 에 큐브별로 저장된다(설정 파일이 아님).
run.py --from-api 로 서버 사진을 쓸 때 같은 큐브의 설정도 api 에서 받아 이번 실행에 쓴다:

    구멍 위치(CL·CR)        → growth.yaml 의 holes (holes_CL.yaml · holes_CR.yaml 대신)
    식물 위치 표             → growth.yaml 의 layout.plants
    높이 계산 켜기           → crops.yaml 의 height.enabled  (--height / --no-height 가 있으면 그것이 우선)
    지금 높이 보정(npz)      → crops.yaml 의 height.calib     (config/stereo/stereo_calib.npz 대신)

받지 못하면(서버에 값이 없음 · 연결 실패 · 표 모양이 다름) 지금처럼 설정 파일을 쓰고 이유를 돌려준다.
--CL/--CR(이 PC 사진)로 돌릴 때는 아무것도 하지 않는다 — 설정 파일 그대로.
api 경로: GET {camera_api.base}/cubes/{cube}/cells, GET …/cells/calib/current.npz (사진과 같은 토큰).
"""

from __future__ import annotations

import urllib.error
from pathlib import Path

_active: dict | None = None


def active() -> dict | None:
    return _active


def clear() -> None:
    global _active
    _active = None
    _clear_calib_cache()


def _clear_calib_cache() -> None:
    try:
        from crop_monitor.modules.height import height as H
        H._load_calib.cache_clear()
    except Exception:
        pass


def load_from_api(work_dir, get=None) -> dict:
    """api 에서 이 큐브의 칸·높이 설정을 받아 이번 실행에 쓰게 한다. 반환: {source: api|file, reason, ...} (출력용).
    get(path, binary=False) 는 시험용 대체 (기본 camera_api.get)."""
    global _active
    from crop_monitor import camera_api
    clear()
    cube = camera_api._cfg()["cube"]
    get = get or camera_api.get
    try:
        s = get(f"/cubes/{cube}/cells")
    except urllib.error.HTTPError as e:
        why = "서버에 이 큐브의 칸 설정이 아직 없음" if e.code == 404 else f"api 응답 {e.code}"
        return dict(source="file", cube=cube, reason=why)
    except Exception as e:  # 연결 실패 등 — 파일로 계속
        return dict(source="file", cube=cube, reason=f"api 에 닿지 못함 ({type(e).__name__}: {e})")
    holes, plants = s.get("holes") or {}, s.get("plants")
    if not isinstance(plants, list) or not plants or not all(isinstance(holes.get(c), dict) for c in ("CL", "CR")):
        return dict(source="file", cube=cube, reason="api 칸 설정 모양이 맞지 않음")
    calib_path, calib_id, calib_note = None, s.get("calib_id"), ""
    if calib_id:
        try:
            data = get(f"/cubes/{cube}/cells/calib/current.npz", binary=True)
            d = Path(work_dir)
            d.mkdir(parents=True, exist_ok=True)
            calib_path = d / f"stereo_calib_{calib_id}.npz"
            calib_path.write_bytes(data)
        except Exception as e:
            calib_note = f"보정 파일을 받지 못해 설정 파일의 보정을 씀 ({type(e).__name__})"
            calib_id = None
    _active = dict(cube=cube, version=s.get("version"), holes={c: holes[c] for c in ("CL", "CR")}, plants=plants,
                   height_enabled=bool(s.get("height_enabled")), calib=calib_path, calib_id=calib_id)
    _clear_calib_cache()
    return dict(source="api", cube=cube, version=s.get("version"), calib_id=calib_id,
                height_enabled=_active["height_enabled"], reason=calib_note)


def apply_growth(cfg: dict) -> dict:
    """load_config 결과에 api 값(구멍 위치 · 식물 표)을 덮는다. 표 모양(행 · 열)이 설정과 다르면 덮지 않는다."""
    a = _active
    if not a:
        return cfg
    lay = cfg.get("layout") or {}
    rows, cols = lay.get("rows"), lay.get("cols")
    p = a["plants"]
    if rows is not None and cols is not None and (len(p) != rows or any(len(r) != cols for r in p)):
        print(f"[cube_settings] api 식물 표 모양({len(p)}행)이 growth.yaml({rows}×{cols})과 달라 설정 파일 값을 씀")
        return cfg
    cfg["holes"] = {**(cfg.get("holes") or {}), **a["holes"]}
    cfg.setdefault("layout", {})["plants"] = [list(r) for r in p]
    return cfg


def apply_height(h: dict) -> dict:
    """crops.yaml 의 height 값(dict)에 api 값(높이 계산 켜기 · 지금 보정 파일)을 덮는다."""
    a = _active
    if not a:
        return h
    h["enabled"] = a["height_enabled"]
    if a.get("calib"):
        h["calib"] = Path(a["calib"])
    return h
