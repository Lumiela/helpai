# -*- coding: utf-8 -*-
"""
칸·높이 설정 — 대시보드 개발자 메뉴 "칸 · 높이 설정" 페이지의 서버 쪽 (2026-12-03, Supabase SQL v11).

사용자 결정(2026-12-02~03)
  · 설정은 api 를 거쳐 Supabase 에 큐브별로 저장한다(네이버·AWS 두 프로젝트). 표 구성·처음 값·이력·높이 보정 결과 모두 Supabase.
  · 계산(밝기로 구멍 찾기·AI 다듬기·체커보드 높이 보정)은 api 가 한다. 계산 코드는 팀원 crop_monitor 의 calc 모듈
    (파일을 읽고 쓰지 않는 계산, main cab16ce)을 api/crop_monitor/ 에 그대로 복사해 쓴다(출처는 api/crop_monitor/README.md).

경로 (모두 /i/{iid}/cubes/{sn}/cells 아래. 조회 = reader, 저장·계산 = owner)
  GET  /cells                       지금 칸 설정 (구멍 위치 CL·CR, 식물 표, 높이 계산 켜기, 지금 보정, 버전)
  PUT  /cells                       저장 {version, holes?{CL?,CR?}, plants?, height_enabled?, note?}
                                    version 이 지금 값과 다르면 409(화면이 읽은 뒤 다른 곳에서 바뀜). 처음 만들 때는 version 0 +
                                    holes(두 카메라)·plants 전부. 저장마다 이력 한 줄.
  GET  /cells/history               저장 이력 (새로운 순)
  POST /cells/autofit               밝기로 구멍 찾기 {cam, photo?{date,file}, holes?} → 작업. 저장하지 않음
  POST /cells/refine                AI 로 다듬기 {cam, photo?, holes?, confirm_cost: true} → 작업(Gemini, 요금). 저장하지 않음
  GET  /cells/jobs/{id}             작업 진행·결과
  GET  /cells/calib                 높이 보정 지금 값·이력
  POST /cells/calib/uploads         체커보드 사진 ZIP 올리기(본문 = ZIP 그대로) → {upload}
  POST /cells/calib/jobs            보정 계산 {source: camera|zip, since?, upload?, square_mm, board, keep_intrinsics,
                                    fit: tape|base|photo, tape_cm?, base_mm?, force?} → 작업. 결과는 이력에만(적용 안 함)
  GET  /cells/calib/{id}/rectified.jpg   보정 확인 그림
  POST /cells/calib/apply           {id} → 지금 보정으로 (되돌리기도 같은 경로에 이전 id)
  GET  /cells/calib/current.npz     지금 보정 파일 (crop_monitor 가 받아 쓰는 것)

사진: 계산에 쓰는 사진은 이 서버의 카메라 사진 폴더(/data/snapshots)에서 바로 읽는다. 카메라 = <큐브>-C1(CL)·-C2(CR).
"""
import asyncio
import importlib.util
import json
import os
import re
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from . import audit, auth, camera, registry, supa

KST = timezone(timedelta(hours=9))
CM_ROOT = Path(os.environ.get("CROP_MONITOR_ROOT", str(Path(__file__).resolve().parents[1] / "crop_monitor")))
if str(CM_ROOT / "src") not in sys.path:          # Dockerfile 의 PYTHONPATH 와 같은 곳(시험에서도 그대로 쓰게)
    sys.path.insert(0, str(CM_ROOT / "src"))
GROWTH_YAML = CM_ROOT / "config" / "rose" / "growth.yaml"

ENABLED = supa.ENABLED
CAMS = ("CL", "CR")
CAM_NO = {"CL": 1, "CR": 2}                       # 화면(CellEditorPage)과 같은 규칙: CL = <큐브>-C1, CR = <큐브>-C2
CELL_RE = re.compile(r"^R([1-9])C([1-9])$")
SN_RE = re.compile(r"^CUBE[0-9]{3}$")
CALIB_ID_RE = re.compile(r"^[0-9]{8}T[0-9]{6}_[A-Za-z0-9_-]{1,20}$")
HOLE_MIN, HOLE_MAX = -0.5, 1.5                    # 사진 가장자리 밖 구멍은 0~1 을 벗어나도 됨(팀원 holes 파일 설명)
GEMINI_MODEL = os.environ.get("CELLCALIB_GEMINI_MODEL", "gemini-4-hydrogen")   # crop_monitor 의 Gemini 대역과 같은 모델
# AI 다듬기 생각 정도. growth.yaml holes_vlm.effort(medium)는 생각에 응답 한도(1500)를 다 써서 답이 비는 일이 있어
# (2026-12-03 실패: 길이 한도 → 본문 없음 → StopIteration) 사용자 판정 "추론을 낮춰" → low (Gemini 대역의 가장 낮은 단계)
GEMINI_EFFORT = "low"
ZIP_MAX_BYTES = int(os.environ.get("CELLCALIB_ZIP_MAX_BYTES", str(300 * 1024 * 1024)))
UPLOAD_KEEP_S = 3600
JOB_KEEP = 50

router = APIRouter()
_cube_locks: Dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
stats = {"enabled": ENABLED, "saves": 0, "jobs": 0, "last_error": None}


def _log(msg: str):
    print("[cellcalib] " + msg, flush=True)


def _cube_lock(iid: str, sn: str) -> threading.Lock:
    with _locks_guard:
        return _cube_locks.setdefault(iid + "/" + sn, threading.Lock())


def _who(user) -> Optional[str]:
    return (getattr(user, "email", None) or getattr(user, "sub", None) or None) if user is not None else None


def _need_enabled():
    if not ENABLED:
        raise HTTPException(503, "Supabase 가 설정되지 않아 칸·높이 설정을 쓸 수 없습니다")


def _check_cube(iid: str, sn: str) -> str:
    if not SN_RE.match(sn or ""):
        raise HTTPException(400, "잘못된 일련번호")
    if registry.instance_of(sn) != iid:
        raise HTTPException(404, "이 인스턴스에 등록되지 않은 큐브")
    return sn


def cam_sn(sn: str, cam: str) -> str:
    return "%s-C%d" % (sn, CAM_NO[cam])


# ── 값 검사 ──────────────────────────────────────────────────────
def cells(rows: int, cols: int) -> List[str]:
    return ["R%dC%d" % (r + 1, c + 1) for r in range(rows) for c in range(cols)]


def check_plants(t) -> List[List[str]]:
    """식물 표 [["X","O",…], …]: 1~9 행, 행마다 같은 열 수(1~9), 값은 O 또는 X."""
    if not isinstance(t, list) or not 1 <= len(t) <= 9:
        raise ValueError("식물 표는 1~9 행이어야 합니다")
    cols = None
    out = []
    for row in t:
        if not isinstance(row, list) or not 1 <= len(row) <= 9:
            raise ValueError("식물 표의 행은 1~9 칸이어야 합니다")
        if cols is None:
            cols = len(row)
        elif len(row) != cols:
            raise ValueError("식물 표의 행마다 칸 수가 같아야 합니다")
        vals = []
        for v in row:
            v = str(v).strip().upper()
            if v not in ("O", "X"):
                raise ValueError("식물 표 값은 O 또는 X 여야 합니다: %r" % v)
            vals.append(v)
        out.append(vals)
    return out


def check_holes(cam_holes, rows: int, cols: int) -> Dict[str, List[float]]:
    """한 카메라의 구멍 위치 {"R1C1": [x, y], …}: 칸이 빠짐없이 정확히 rows×cols 개, 좌표는 숫자(정규화)."""
    if not isinstance(cam_holes, dict):
        raise ValueError("구멍 위치는 {칸: [x, y]} 이어야 합니다")
    want = set(cells(rows, cols))
    got = set(cam_holes)
    if got != want:
        miss, extra = sorted(want - got), sorted(got - want)
        raise ValueError("구멍 칸이 표와 다릅니다 (빠짐 %s, 남음 %s)" % (miss or "-", extra or "-"))
    out = {}
    for k in cells(rows, cols):
        v = cam_holes[k]
        if not isinstance(v, (list, tuple)) or len(v) != 2:
            raise ValueError("%s 좌표는 [x, y] 여야 합니다" % k)
        xy = []
        for n in v:
            if isinstance(n, bool) or not isinstance(n, (int, float)) or n != n:
                raise ValueError("%s 좌표가 숫자가 아닙니다" % k)
            if not HOLE_MIN <= float(n) <= HOLE_MAX:
                raise ValueError("%s 좌표가 범위(%.1f~%.1f) 밖입니다" % (k, HOLE_MIN, HOLE_MAX))
            xy.append(round(float(n), 5))
        out[k] = xy
    return out


def table_shape(plants) -> tuple:
    return len(plants), len(plants[0])


# ── Supabase ─────────────────────────────────────────────────────
def _eq(iid: str, sn: str) -> Dict[str, str]:
    return {"instance_id": "eq." + iid, "cube_sn": "eq." + sn}


def load_row(iid: str, sn: str) -> Optional[dict]:
    rows = supa.select("cube_cell_settings", dict(_eq(iid, sn), select="*"))
    return rows[0] if rows else None


def view(row: dict, sn: str) -> dict:
    rows, cols = table_shape(row["plants"])
    return {"sn": sn, "rows": rows, "cols": cols, "cells": cells(rows, cols),
            "cameras": {c: cam_sn(sn, c) for c in CAMS}, "holes": row["holes"], "plants": row["plants"],
            "height_enabled": bool(row["height_enabled"]), "calib_id": row.get("calib_id"),
            "version": int(row["version"]), "updated_at": row.get("updated_at"), "updated_by": row.get("updated_by")}


class Conflict(Exception):
    pass


def save(iid: str, sn: str, version: int, holes: Optional[dict], plants: Optional[list],
         height_enabled: Optional[bool], note: Optional[str], who: Optional[str],
         calib_id: Any = ..., kind: Optional[str] = None) -> dict:
    """검사 → 바뀐 항목만 저장(버전 +1) → 이력 한 줄. 반환 {settings, changed}.
    calib_id 는 보정 적용에서만 넘긴다(... = 그대로). kind 는 이력의 바뀐 항목 이름을 바꿔 쓸 때(seed)."""
    with _cube_lock(iid, sn):
        cur = load_row(iid, sn)
        if cur is None:
            if version != 0:
                raise Conflict("칸 설정이 아직 없습니다. 처음 저장은 version 0 으로 하세요")
            if plants is None or holes is None or any(c not in holes for c in CAMS):
                raise ValueError("처음 저장에는 구멍 위치(CL·CR)와 식물 표가 모두 필요합니다")
            plants = check_plants(plants)
            rows, cols = table_shape(plants)
            new = {"holes": {c: check_holes(holes[c], rows, cols) for c in CAMS}, "plants": plants,
                   "height_enabled": bool(height_enabled) if height_enabled is not None else False,
                   "calib_id": None if calib_id is ... else calib_id}
            now = int(time.time())
            row = dict(new, instance_id=iid, cube_sn=sn, version=1, updated_at=now, updated_by=who)
            try:
                supa.insert("cube_cell_settings", row)
            except supa.SupaError as e:
                if "HTTP 409" in str(e):
                    raise Conflict("다른 곳에서 먼저 만들었습니다. 다시 읽으세요") from e
                raise
            changed = [kind] if kind else ["holes:CL", "holes:CR", "plants", "height"] + (["calib"] if new["calib_id"] else [])
            _history(iid, sn, 1, changed, {}, _items(new, changed, kind), note, now, who)
            stats["saves"] += 1
            return {"settings": view(row, sn), "changed": changed}

        if int(cur["version"]) != int(version):
            raise Conflict("칸 설정이 화면을 연 뒤 다른 곳에서 바뀌었습니다(지금 버전 %s). 다시 읽은 뒤 저장하세요" % cur["version"])
        rows, cols = table_shape(cur["plants"])
        patch: Dict[str, Any] = {}
        changed: List[str] = []
        if plants is not None:
            p = check_plants(plants)
            if table_shape(p) != (rows, cols):
                raise ValueError("식물 표 모양(%d×%d)이 지금 표(%d×%d)와 다릅니다" % (len(p), len(p[0]), rows, cols))
            if p != cur["plants"]:
                patch["plants"] = p
                changed.append("plants")
        if holes is not None:
            if not isinstance(holes, dict) or not set(holes) <= set(CAMS) or not holes:
                raise ValueError("구멍 위치는 {CL?, CR?} 이어야 합니다")
            merged = dict(cur["holes"])
            for c in CAMS:
                if c in holes:
                    h = check_holes(holes[c], rows, cols)
                    if h != _norm_holes(cur["holes"].get(c)):
                        merged[c] = h
                        changed.append("holes:" + c)
            if any(x.startswith("holes:") for x in changed):
                patch["holes"] = merged
        if height_enabled is not None and bool(height_enabled) != bool(cur["height_enabled"]):
            patch["height_enabled"] = bool(height_enabled)
            changed.append("height")
        if calib_id is not ... and calib_id != cur.get("calib_id"):
            patch["calib_id"] = calib_id
            changed.append("calib")
        if not changed:
            return {"settings": view(cur, sn), "changed": []}
        now = int(time.time())
        patch.update(version=int(cur["version"]) + 1, updated_at=now, updated_by=who)
        r = supa.request("PATCH", "cube_cell_settings", params=dict(_eq(iid, sn), version="eq.%d" % int(cur["version"])),
                         body=patch, prefer="return=representation")
        got = r.json()
        if not got:
            raise Conflict("칸 설정이 저장 중에 다른 곳에서 바뀌었습니다. 다시 읽은 뒤 저장하세요")
        _history(iid, sn, patch["version"], changed, _items(cur, changed), _items(dict(cur, **patch), changed),
                 note, now, who)
        stats["saves"] += 1
        return {"settings": view(got[0], sn), "changed": changed}


def _norm_holes(h) -> Optional[dict]:
    if not isinstance(h, dict):
        return None
    return {k: [round(float(v[0]), 5), round(float(v[1]), 5)] for k, v in h.items()}


def _items(row: dict, changed: List[str], kind: Optional[str] = None) -> dict:
    """이력에 남길 바뀐 항목의 값."""
    out = {}
    for k in changed:
        if k.startswith("holes:"):
            out[k] = (row.get("holes") or {}).get(k.split(":", 1)[1])
        elif k == "plants":
            out[k] = row.get("plants")
        elif k == "height":
            out[k] = row.get("height_enabled")
        elif k == "calib":
            out[k] = row.get("calib_id")
        elif k == kind:          # seed: 처음 값 전부
            out[k] = {"holes": row.get("holes"), "plants": row.get("plants"), "height": row.get("height_enabled"),
                      "calib": row.get("calib_id")}
    return out


def _history(iid, sn, version, changed, before, after, note, now, who):
    try:
        supa.insert("cube_cell_settings_history", {"instance_id": iid, "cube_sn": sn, "version": version,
                                                   "changed": changed, "before": before, "after": after,
                                                   "note": (note or None) and str(note)[:300], "saved_at": now,
                                                   "saved_by": who})
    except supa.SupaError as e:      # 설정은 이미 저장됨 — 이력만 못 남김(기록만)
        stats["last_error"] = str(e)[:200]
        _log("이력 저장 실패 %s/%s v%s: %s" % (iid, sn, version, str(e)[:160]))


# ── 계산 코드(팀원 crop_monitor.calc, api/crop_monitor) ────────────────
_params_cache: Dict[str, Any] = {}


def params() -> dict:
    """growth.yaml 의 계산 기준값(holes_auto·holes_vlm·presence·radius_ratio). 구멍 위치·식물 표는 여기서 읽지 않는다(Supabase 가 정본)."""
    if "cfg" not in _params_cache:
        import yaml
        cfg = yaml.safe_load(GROWTH_YAML.read_text(encoding="utf-8")) or {}
        _params_cache["cfg"] = {k: cfg.get(k) for k in ("holes_auto", "holes_vlm", "presence", "radius_ratio")}
    return _params_cache["cfg"]


def read_photo(iid: str, sn: str, cam: str, photo: Optional[dict]):
    """사진 JPEG 바이트와 사진 정보. photo = {date, file} (화면이 보고 있는 사진) 또는 None(그 카메라의 최신 사진)."""
    csn = cam_sn(sn, cam)
    if photo:
        day, name = str(photo.get("date") or ""), str(photo.get("file") or "")
    else:
        rows = camera.list_snapshots(iid, sn, csn, 1)
        if not rows:
            raise ValueError("%s(%s) 사진이 없습니다" % (cam, csn))
        day, name = rows[0]["date"], rows[0]["file"]
    path = camera.file_path(iid, sn, csn, day, name)
    if not path or not path.endswith(".jpg") or not os.path.isfile(path):
        raise ValueError("사진이 없습니다: %s %s/%s" % (csn, day, name))
    return Path(path).read_bytes(), {"camera": csn, "date": day, "file": name}


def autofit(img, prior: dict, rows: int, cols: int) -> dict:
    """밝기로 격자 찾기(요금 없음, 저장 안 함) — calc.holes.find_holes."""
    from crop_monitor.calc import holes as ch
    r = ch.find_holes(img, rows, cols, prior=prior, settings=params().get("holes_auto") or {})
    return {"holes": _norm_holes(r["holes"]) if r.get("holes") else None, "ok": r["ok"], "score": r["score"],
            "reason": r["reason"], "shift_ratio": r.get("shift_ratio")}


def gemini_ask():
    """서버에는 Claude 키가 없어 Gemini 대역(Claude 모양 클라이언트)을 팀원 client_ask 로 감싼다."""
    from crop_monitor import anthropic_gemini
    from crop_monitor.modules.rose_growth.rose_pipeline.hole_vlm import client_ask
    vc = dict(params().get("holes_vlm") or {})
    client = anthropic_gemini.Anthropic(api_key=os.environ.get("GEMINI_API_KEY", "").strip())
    return client_ask(client, model=GEMINI_MODEL, effort=GEMINI_EFFORT, max_tokens=vc.get("max_tokens", 1500))


def refine(img, prior: dict, rows: int, cols: int, ask=None, job: Optional[dict] = None) -> dict:
    """AI 로 격자 다듬기(카메라마다 요청 3번, 요금, 저장 안 함) — calc.holes.refine_holes. ask 는 시험용 대체."""
    from crop_monitor.calc import holes as ch
    if job is not None:
        job["message"] = "AI 가 후보를 고르는 중 (3단계)"
    r = ch.refine_holes(img, rows, cols, ask or gemini_ask(), holes=prior, settings=params().get("holes_vlm") or {})
    return {"holes": _norm_holes(r["holes"]), "picks": r["picks"], "hints": r["hints"], "usage": r["usage"]}


# ── 작업(오래 걸리는 계산) ─────────────────────────────────────────
class Busy(Exception):
    pass


class Jobs:
    """작업 = {id, iid, sn, kind, status: running|done|error, message, result, error, started, finished}.
    큐브·종류마다 한 번에 하나. 최근 JOB_KEEP 개만 메모리에(서버를 다시 켜면 사라짐 — 결과는 계산 쪽이 Supabase 에 남김)."""

    def __init__(self):
        self._jobs: Dict[str, dict] = {}
        self._lock = threading.Lock()

    def start(self, iid: str, sn: str, kind: str, fn: Callable[[dict], Any], message: str = "") -> dict:
        with self._lock:
            if any(j["iid"] == iid and j["sn"] == sn and j["kind"] == kind and j["status"] == "running"
                   for j in self._jobs.values()):
                raise Busy("같은 큐브의 %s 작업이 이미 실행 중입니다" % kind)
            job = {"id": uuid.uuid4().hex[:12], "iid": iid, "sn": sn, "kind": kind, "status": "running",
                   "message": message, "result": None, "error": None, "started": time.time(), "finished": None}
            self._jobs[job["id"]] = job
            for old in sorted(self._jobs.values(), key=lambda j: j["started"])[:-JOB_KEEP]:
                if old["status"] != "running":
                    self._jobs.pop(old["id"], None)

        def work():
            try:
                job["result"] = _jsonable(fn(job))
                job["status"] = "done"
            except Exception as e:  # noqa: BLE001 — 이유를 화면에
                job["error"] = "%s: %s" % (type(e).__name__, str(e)[:500])
                job["status"] = "error"
                _log("작업 실패 %s %s/%s: %s" % (kind, iid, sn, job["error"]))
            job["finished"] = time.time()

        stats["jobs"] += 1
        threading.Thread(target=work, name="cellcalib-" + kind, daemon=True).start()
        return self.view(job)

    def get(self, iid: str, sn: str, jid: str) -> Optional[dict]:
        j = self._jobs.get(jid)
        return j if j and j["iid"] == iid and j["sn"] == sn else None

    @staticmethod
    def view(job: dict) -> dict:
        end = job["finished"] or time.time()
        return dict({k: job[k] for k in ("id", "kind", "status", "message", "result", "error")},
                    elapsed=round(end - job["started"], 1))

    def wait(self, jid: str, timeout: float = 600) -> dict:
        """시험용."""
        t = time.time()
        while self._jobs[jid]["status"] == "running" and time.time() - t < timeout:
            time.sleep(0.05)
        return self.view(self._jobs[jid])


jobs = Jobs()


def _jsonable(x):
    try:
        import numpy as np
    except ImportError:   # pragma: no cover
        np = None
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if np is not None and isinstance(x, np.generic):
        return x.item()
    if np is not None and isinstance(x, np.ndarray):
        return x.tolist()
    if isinstance(x, Path):
        return str(x)
    return x


# ── 높이 보정 ───────────────────────────────────────────────────
_uploads: Dict[str, dict] = {}          # id → {path, iid, sn, at, bytes}
_uploads_lock = threading.Lock()
UPLOAD_DIR = Path(os.environ.get("CELLCALIB_UPLOAD_DIR", tempfile.gettempdir())) / "cellcalib-uploads"


def _drop_old_uploads():
    now = time.time()
    with _uploads_lock:
        for uid, u in list(_uploads.items()):
            if now - u["at"] > UPLOAD_KEEP_S:
                Path(u["path"]).unlink(missing_ok=True)
                _uploads.pop(uid, None)


def calib_list(iid: str, sn: str) -> List[dict]:
    rows = supa.select_all("stereo_calibrations", dict(_eq(iid, sn), select="id,meta,created_by", order="id.desc"))
    return rows


def calib_row(iid: str, sn: str, cid: str, cols: str = "*") -> Optional[dict]:
    if not CALIB_ID_RE.match(cid or ""):
        return None
    rows = supa.select("stereo_calibrations", dict(_eq(iid, sn), id="eq." + cid, select=cols))
    return rows[0] if rows else None


def calib_view(iid: str, sn: str) -> dict:
    cur = load_row(iid, sn)
    cid = cur.get("calib_id") if cur else None
    keys = ("source", "baseline_mm", "rect_dy_median_px", "reference_cm", "note", "created", "pairs_used", "method")
    hist = []
    for r in calib_list(iid, sn):
        m = r.get("meta") or {}
        hist.append(dict({k: m.get(k) for k in keys}, id=r["id"], current=r["id"] == cid, created_by=r.get("created_by")))
    return {"current": cid, "version": int(cur["version"]) if cur else None, "history": hist}


def _load_collect_pairs():
    """팀원 scripts/height/collect_pairs.py 의 함수(왼쪽 판정·체커보드 검사)를 그대로 쓰려고 파일로 불러온다."""
    spec = importlib.util.spec_from_file_location("cellcalib_collect_pairs", CM_ROOT / "scripts" / "height" / "collect_pairs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def collect_camera_pairs(iid: str, sn: str, since: str, board: str = "9x6", width: int = 640,
                         log: Optional[list] = None) -> dict:
    """이 서버의 사진 폴더에서 since 이후 동시 촬영(_pair) 사진을 요청 번호로 짝지어, 체커보드가 양쪽에 잡힌 쌍만
    [(이름, 왼쪽 JPEG, 오른쪽 JPEG)] 로 돌려준다. 팀원 collect_pairs.py 와 같은 규칙(왼쪽 카메라 = 첫 쌍의 SIFT 시차 부호)을
    그 파일의 함수로 따르고, 사진은 HTTP 대신 파일에서 읽는다."""
    cp = _load_collect_pairs()
    log = log if log is not None else []
    cams = (cam_sn(sn, "CL"), cam_sn(sn, "CR"))
    start_day = since[:10]
    today = datetime.now(KST).strftime("%Y-%m-%d")
    groups: Dict[str, dict] = {}
    for csn in cams:
        cdir = Path(camera.SNAPSHOT_DIR) / iid / sn / csn
        days = sorted(d.name for d in cdir.iterdir() if d.is_dir() and camera.DATE_RE.match(d.name)
                      and start_day <= d.name <= today) if cdir.is_dir() else []
        for day in days:
            for row in camera.list_snapshots(iid, sn, csn, 5000, day):
                if row.get("trigger") != "pair" or (row.get("taken_at") or "") < since:
                    continue
                side_p = camera.file_path(iid, sn, csn, row["date"], row["file"][:-4] + ".json")
                try:
                    side = json.loads(Path(side_p).read_text(encoding="utf-8")) if side_p else {}
                except (OSError, ValueError):
                    side = {}
                rid = str(side.get("request_id") or "")
                if rid[-1:] not in ("a", "b"):
                    continue
                groups.setdefault(rid[:-1], {})[csn] = dict(row, cam=csn)
    complete = {k: v for k, v in groups.items() if set(v) == set(cams)}
    log.append("동시 촬영 쌍: 전체 %d, 양쪽 다 있음 %d" % (len(groups), len(complete)))
    if not complete:
        return {"pairs": [], "left": None, "total": len(groups)}

    def first(s):
        return min(r["taken_at"] for r in s.values())

    def data(r):
        return Path(camera.file_path(iid, sn, r["cam"], r["date"], r["file"])).read_bytes()

    order = sorted(complete.items(), key=lambda kv: first(kv[1]))
    bd = tuple(int(v) for v in board.lower().split("x"))
    pid0, s0 = order[0]
    d = cp.median_disparity(cp.decode_small(data(s0[cams[0]]), width), cp.decode_small(data(s0[cams[1]]), width))
    if d is None:
        raise ValueError("왼쪽 카메라를 판정하지 못했습니다(첫 쌍의 매칭점 부족)")
    left = cams[0] if d > 0 else cams[1]
    right = cams[1] if left == cams[0] else cams[0]
    log.append("왼쪽 카메라 판정: %s (첫 쌍 %s 의 시차 중앙값 %+.1f px)" % (left, pid0, d))
    pairs = []
    for pid, s in order:
        la, ra = data(s[left]), data(s[right])
        ok_l = cp.corners_ok(cp.decode_small(la, width), bd)
        ok_r = cp.corners_ok(cp.decode_small(ra, width), bd)
        if ok_l and ok_r:
            pairs.append(("%s %s" % (pid, first(s)[11:19]), la, ra))
        else:
            log.append("%s 제외: 코너 검출 L %s / R %s" % (pid, "OK" if ok_l else "실패", "OK" if ok_r else "실패"))
    log.append("왼쪽 = %s, 오른쪽 = %s | 쓸 쌍: %d" % (left, right, len(pairs)))
    return {"pairs": pairs, "left": left, "total": len(groups)}


def _new_meta(cc, npz: bytes, meta: dict, stamp: datetime, parent: Optional[str], taken: set) -> dict:
    """팀원 calc.calib.history_entry 로 이력 항목을 만들되, 같은 큐브에 같은 id 가 있으면 1초씩 미룬다."""
    while True:
        m = cc.history_entry(npz, meta, stamp=stamp, parent=parent)
        if m["id"] not in taken:
            taken.add(m["id"])
            return m
        stamp = stamp + timedelta(seconds=1)


def run_calib(iid: str, sn: str, who: Optional[str], *, source: str, since: Optional[str] = None,
              zip_path: Optional[str] = None, square_mm: float = 24.2, board: str = "9x6", keep_intrinsics: bool = True,
              fit: str = "tape", tape_cm: Optional[float] = None, base_mm: Optional[float] = None, force: bool = False,
              job: Optional[dict] = None) -> dict:
    """체커보드 보정 계산(적용하지 않음) — 팀원 calc.calib(사진 쌍 바이트 → npz 바이트·보고서·확인 그림).
    성공한 보정(줄자 맞춤이면 1차 계산도, 팀원 보정 저장소와 같이)을 Supabase stereo_calibrations 에 넣는다."""
    from crop_monitor.calc import calib as cc
    t0 = time.time()
    cur = load_row(iid, sn)
    cur_id = cur.get("calib_id") if cur else None
    cur_row = calib_row(iid, sn, cur_id, "npz,meta") if cur_id else None
    cur_npz = supa.bytea_bytes(cur_row.get("npz")) if cur_row else None
    prev_baseline = ((cur_row or {}).get("meta") or {}).get("baseline_mm")
    if keep_intrinsics and not cur_npz:
        return {"ok": False, "reason": "지금 보정이 없어 렌즈 값을 고정할 수 없습니다. '렌즈 값 고정'을 끄고 기울인 사진을 섞어 계산하세요"}
    log: List[str] = []
    pairing = ""
    if job is not None:
        job["message"] = "사진 쌍 모으는 중"
    if source == "camera":
        if not since:
            return {"ok": False, "reason": "촬영 시작 시각을 정하세요"}
        got = collect_camera_pairs(iid, sn, since, board=board, log=log)
        pairs, note = got["pairs"], "api since " + since
        if not pairs:
            return {"ok": False, "reason": "%s 이후 체커보드가 양쪽에 잡힌 동시 촬영 쌍이 없습니다 (동시 촬영 %d쌍)" % (since, got["total"]),
                    "log": "\n".join(log)}
    elif source == "zip":
        from crop_monitor.registry import stereo_pair
        left, right = stereo_pair()
        pairs, zinfo = cc.pairs_from_zip(Path(zip_path).read_bytes(), serials={c: cam_sn(sn, c) for c in CAMS},
                                         left=left, right=right)
        pairing, note = zinfo["summary"], "zip"
        log.append(pairing)
        if zinfo["n"] < 6:
            hint = ""
            if zinfo["unknown"]:
                hint = " 카메라를 알 수 없는 사진 %d장 — 파일·폴더 이름에 CL/CR, C1/C2, L/R, left/right 중 하나를 넣으세요" % len(zinfo["unknown"])
            elif zinfo["unmatched"]:
                hint = " 짝을 못 찾은 사진 %d장 — 같은 순간 사진은 카메라 표시만 다르고 나머지 이름이 같거나, 촬영 시각이 2초 안이어야 합니다" % len(zinfo["unmatched"])
            return {"ok": False, "reason": "ZIP 에서 짝지은 사진 쌍이 %d개뿐 (필요 6개).%s" % (zinfo["n"], hint),
                    "pairing": pairing, "log": "\n".join(log)}
    else:
        return {"ok": False, "reason": "사진 출처를 알 수 없습니다: %s" % source}
    if job is not None:
        job["message"] = "보드 찾기 · 보정 계산 중 (1~몇 분)"
    kw = dict(square_mm=float(square_mm), board=board, current=cur_npz, keep_intrinsics=bool(keep_intrinsics),
              prev_baseline_mm=prev_baseline, input_note=note)
    info: dict = {}
    if fit == "tape":
        if not tape_cm:
            return {"ok": False, "reason": "카메라에서 바닥까지 거리(cm)를 넣으세요"}
        r, info = cc.calibrate_checkerboard_tape(pairs, float(tape_cm), **kw)
    else:
        r = cc.calibrate_checkerboard(pairs, baseline_mm=float(base_mm) if fit == "base" and base_mm else None,
                                      max_baseline_change=1e9 if force else 0.10, **kw)
    taken = {x["id"] for x in calib_list(iid, sn)}
    stamp = datetime.now()                     # 컨테이너 시간대(TZ=Asia/Seoul) — 이 PC 보정 이력 id 와 같은 모양
    saved = []
    parent = cur_id
    first_npz = info.pop("first_npz", None) if info else None
    if first_npz:                              # 팀원 보정 저장소처럼 줄자 맞춤 1차 계산도 이력에(쓰지 않음 표시)
        m = _new_meta(cc, first_npz, {"source": "A", "note": "줄자 맞춤 1차 계산 (사진 간격, 사용 안 함)", "input": note,
                                      "square_mm": float(square_mm), "board": board}, stamp, parent, taken)
        supa.insert("stereo_calibrations", {"instance_id": iid, "cube_sn": sn, "id": m["id"], "meta": _jsonable(m),
                                            "report": None, "npz": supa.bytea_hex(first_npz), "rectified_jpg": None,
                                            "created_by": who})
        saved.append(m["id"])
        parent = m["id"]
    cid = None
    if r.ok and r.npz:
        m = _new_meta(cc, r.npz, r.meta, stamp, parent, taken)
        cid = m["id"]
        supa.insert("stereo_calibrations", {"instance_id": iid, "cube_sn": sn, "id": cid, "meta": _jsonable(m),
                                            "report": _jsonable(r.report) if r.report else None,
                                            "npz": supa.bytea_hex(r.npz),
                                            "rectified_jpg": supa.bytea_hex(r.rectified_jpg) if r.rectified_jpg else None,
                                            "created_by": who})
        saved.append(cid)
    rep = r.report or {}
    dist = [[n, d] for n, d in (r.distances or [])]
    return {"ok": bool(r.ok), "reason": r.reason, "id": cid, "saved": saved, "pairing": pairing,
            "log": "\n".join(log + ([r.log] if r.log else []))[-4000:], "info": _jsonable(info), "dist": dist,
            "floor_cm": max((d for _, d in dist), default=None),
            "summary": {"rect_dy_median_px": rep.get("rect_dy_median_px"), "baseline_mm": rep.get("baseline_mm"),
                        "pairs_used": len(rep.get("pairs_used") or []), "fx_left": rep.get("fx_left"),
                        "stereo_rms_px": rep.get("stereo_rms_px"), "swapped_lr": rep.get("swapped_lr")},
            "rectified": bool(cid and r.rectified_jpg), "seconds": round(time.time() - t0, 1), "applied": False}


# ── 경로 ──────────────────────────────────────────────────────────
class PhotoRef(BaseModel):
    date: str = Field(..., max_length=10)
    file: str = Field(..., max_length=80)


class CellsIn(BaseModel):
    version: int = Field(..., ge=0)
    holes: Optional[Dict[str, Dict[str, List[float]]]] = None
    plants: Optional[List[List[str]]] = None
    height_enabled: Optional[bool] = None
    note: Optional[str] = Field(None, max_length=300)


class FitIn(BaseModel):
    cam: Literal["CL", "CR"]
    photo: Optional[PhotoRef] = None
    holes: Optional[Dict[str, List[float]]] = None       # 출발 구멍 위치(화면에서 옮긴 값). 없으면 저장된 값
    confirm_cost: bool = False


class CalibIn(BaseModel):
    source: Literal["camera", "zip"]
    since: Optional[str] = Field(None, max_length=32, description="이 시각 이후 동시 촬영(한국 시간, 예 2026-12-03T10:00)")
    upload: Optional[str] = Field(None, max_length=40)
    square_mm: float = Field(24.2, gt=1, lt=200)
    board: str = Field("9x6", pattern=r"^[1-9][0-9]?x[1-9][0-9]?$")
    keep_intrinsics: bool = True
    fit: Literal["tape", "base", "photo"] = "tape"
    tape_cm: Optional[float] = Field(None, gt=1, lt=1000)
    base_mm: Optional[float] = Field(None, gt=1, lt=1000)
    force: bool = False


class ApplyIn(BaseModel):
    id: str = Field(..., max_length=40)
    version: Optional[int] = Field(None, ge=1)


SINCE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$")


async def _call(fn, *a, **kw):
    try:
        return await asyncio.to_thread(fn, *a, **kw)
    except Conflict as e:
        raise HTTPException(409, str(e)) from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except supa.SupaError as e:
        stats["last_error"] = str(e)[:200]
        raise HTTPException(502, "Supabase 오류: %s" % str(e)[:200]) from None


async def _settings_or_404(iid: str, sn: str) -> dict:
    row = await _call(load_row, iid, sn)
    if row is None:
        raise HTTPException(404, "이 큐브의 칸 설정이 아직 없습니다")
    return row


@router.get("/i/{iid}/cubes/{sn}/cells")
async def cells_get(iid: str, sn: str, user: auth.User = Depends(auth.reader)):
    _need_enabled()
    _check_cube(iid, sn)
    return view(await _settings_or_404(iid, sn), sn)


@router.put("/i/{iid}/cubes/{sn}/cells")
async def cells_put(iid: str, sn: str, body: CellsIn, user: auth.User = Depends(auth.owner)):
    _need_enabled()
    _check_cube(iid, sn)
    out = await _call(save, iid, sn, body.version, body.holes, body.plants, body.height_enabled, body.note, _who(user))
    if out["changed"]:
        audit.fire(iid, user, sn, "cell_settings", {"changed": out["changed"], "version": out["settings"]["version"]}, "ok")
    return out


@router.get("/i/{iid}/cubes/{sn}/cells/history")
async def cells_history(iid: str, sn: str, limit: int = Query(50, ge=1, le=500), user: auth.User = Depends(auth.reader)):
    _need_enabled()
    _check_cube(iid, sn)
    rows = await _call(supa.select, "cube_cell_settings_history",
                       dict(_eq(iid, sn), select="version,changed,before,after,note,saved_at,saved_by",
                            order="saved_at.desc,id.desc", limit=str(limit)))
    return {"sn": sn, "history": rows}


def _start_fit(iid: str, sn: str, body: FitIn, kind: str, fn) -> dict:
    row = load_row(iid, sn)
    if row is None:
        raise ValueError("이 큐브의 칸 설정이 아직 없습니다")
    rows, cols = table_shape(row["plants"])
    prior = check_holes(body.holes, rows, cols) if body.holes is not None else row["holes"][body.cam]
    photo = body.photo.model_dump() if body.photo else None
    img, ref = read_photo(iid, sn, body.cam, photo)       # 사진이 없으면 작업을 만들기 전에 400

    def work(job):
        r = fn(img, prior, rows, cols, job)
        return dict(r, cam=body.cam, photo=ref)

    return jobs.start(iid, sn, kind, work, "%s %s" % (body.cam, "밝기로 찾는 중" if kind == "autofit" else "AI 다듬기 시작"))


@router.post("/i/{iid}/cubes/{sn}/cells/autofit")
async def cells_autofit(iid: str, sn: str, body: FitIn, user: auth.User = Depends(auth.owner)):
    _need_enabled()
    _check_cube(iid, sn)
    try:
        return await _call(_start_fit, iid, sn, body, "autofit", lambda img, p, r, c, j: autofit(img, p, r, c))
    except Busy as e:
        raise HTTPException(409, str(e)) from None


@router.post("/i/{iid}/cubes/{sn}/cells/refine")
async def cells_refine(iid: str, sn: str, body: FitIn, user: auth.User = Depends(auth.owner)):
    _need_enabled()
    _check_cube(iid, sn)
    if not body.confirm_cost:
        raise HTTPException(400, "요금이 드는 작업입니다(카메라마다 AI 요청 3번). confirm_cost 를 true 로")
    if not os.environ.get("GEMINI_API_KEY", "").strip():
        raise HTTPException(503, "Gemini API 키가 없습니다(GEMINI_API_KEY)")
    try:
        out = await _call(_start_fit, iid, sn, body, "refine", lambda img, p, r, c, j: refine(img, p, r, c, job=j))
    except Busy as e:
        raise HTTPException(409, str(e)) from None
    audit.fire(iid, user, sn, "cell_refine", {"cam": body.cam, "job": out["id"]}, "started")
    return out


@router.get("/i/{iid}/cubes/{sn}/cells/jobs/{jid}")
async def cells_job(iid: str, sn: str, jid: str, user: auth.User = Depends(auth.reader)):
    _check_cube(iid, sn)
    j = jobs.get(iid, sn, jid)
    if j is None:
        raise HTTPException(404, "작업 없음")
    return jobs.view(j)


@router.get("/i/{iid}/cubes/{sn}/cells/calib")
async def calib_get(iid: str, sn: str, user: auth.User = Depends(auth.reader)):
    _need_enabled()
    _check_cube(iid, sn)
    return await _call(calib_view, iid, sn)


@router.post("/i/{iid}/cubes/{sn}/cells/calib/uploads")
async def calib_upload(iid: str, sn: str, request: Request, user: auth.User = Depends(auth.owner)):
    """본문 = 체커보드 사진 ZIP 그대로(Content-Type 아무거나). 1시간 안에 계산에 써야 한다."""
    _need_enabled()
    _check_cube(iid, sn)
    _drop_old_uploads()
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    uid = uuid.uuid4().hex[:12]
    dst = UPLOAD_DIR / (uid + ".zip")
    size = 0
    with open(dst, "wb") as f:
        async for chunk in request.stream():
            size += len(chunk)
            if size > ZIP_MAX_BYTES:
                f.close()
                dst.unlink(missing_ok=True)
                raise HTTPException(413, "ZIP 이 %dMB 를 넘습니다" % (ZIP_MAX_BYTES // (1024 * 1024)))
            f.write(chunk)
    import zipfile
    if size == 0 or not zipfile.is_zipfile(dst):
        dst.unlink(missing_ok=True)
        raise HTTPException(400, "ZIP 파일이 아닙니다")
    with _uploads_lock:
        _uploads[uid] = {"path": str(dst), "iid": iid, "sn": sn, "at": time.time(), "bytes": size}
    return {"upload": uid, "bytes": size}


@router.post("/i/{iid}/cubes/{sn}/cells/calib/jobs")
async def calib_job(iid: str, sn: str, body: CalibIn, user: auth.User = Depends(auth.owner)):
    _need_enabled()
    _check_cube(iid, sn)
    kw = dict(source=body.source, square_mm=body.square_mm, board=body.board, keep_intrinsics=body.keep_intrinsics,
              fit=body.fit, tape_cm=body.tape_cm, base_mm=body.base_mm, force=body.force)
    up = None
    if body.source == "camera":
        if not body.since or not SINCE_RE.match(body.since):
            raise HTTPException(400, "촬영 시작 시각(since)을 YYYY-MM-DDTHH:MM 으로 정하세요")
        kw["since"] = body.since
    else:
        with _uploads_lock:
            up = _uploads.get(body.upload or "")
            if not up or up["iid"] != iid or up["sn"] != sn:
                raise HTTPException(400, "체커보드 사진 ZIP 을 먼저 올리세요(calib/uploads)")
            _uploads.pop(body.upload, None)
        kw["zip_path"] = up["path"]
    if body.fit == "tape" and not body.tape_cm:
        raise HTTPException(400, "줄자로 잰 카메라→바닥 거리(tape_cm)를 넣으세요")
    if body.fit == "base" and not body.base_mm:
        raise HTTPException(400, "두 카메라 간격(base_mm)을 넣으세요")
    who = _who(user)

    def work(job):
        try:
            r = run_calib(iid, sn, who, job=job, **kw)
        finally:
            if up:
                Path(up["path"]).unlink(missing_ok=True)
        job["message"] = "계산 끝" if r.get("ok") else "계산 실패"
        return r

    try:
        out = jobs.start(iid, sn, "calib", work, "보정 계산 시작")
    except Busy as e:
        raise HTTPException(409, str(e)) from None
    audit.fire(iid, user, sn, "calib_run", {"job": out["id"], "source": body.source, "fit": body.fit}, "started")
    return out


@router.get("/i/{iid}/cubes/{sn}/cells/calib/current.npz")
async def calib_current(iid: str, sn: str, user: auth.User = Depends(auth.reader)):
    _need_enabled()
    _check_cube(iid, sn)
    row = await _settings_or_404(iid, sn)
    cid = row.get("calib_id")
    r = await _call(calib_row, iid, sn, cid, "npz") if cid else None
    data = supa.bytea_bytes(r.get("npz")) if r else None
    if not data:
        raise HTTPException(404, "지금 쓰는 높이 보정이 없습니다")
    return Response(data, media_type="application/octet-stream", headers={"X-Calib-Id": cid, "Cache-Control": "no-store"})


@router.get("/i/{iid}/cubes/{sn}/cells/calib/{cid}/rectified.jpg")
async def calib_rectified(iid: str, sn: str, cid: str, user: auth.User = Depends(auth.reader)):
    _need_enabled()
    _check_cube(iid, sn)
    r = await _call(calib_row, iid, sn, cid, "rectified_jpg")
    data = supa.bytea_bytes(r.get("rectified_jpg")) if r else None
    if not data:
        raise HTTPException(404, "확인 그림이 없습니다")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


def _apply(iid: str, sn: str, cid: str, version: Optional[int], who: Optional[str]) -> dict:
    if calib_row(iid, sn, cid, "id") is None:
        raise LookupError(cid)
    cur = load_row(iid, sn)
    if cur is None:
        raise ValueError("이 큐브의 칸 설정이 아직 없습니다")
    v = int(cur["version"]) if version is None else int(version)
    out = save(iid, sn, v, None, None, None, "보정 적용 %s" % cid, who, calib_id=cid)
    return dict(calib_view(iid, sn), changed=out["changed"])


@router.post("/i/{iid}/cubes/{sn}/cells/calib/apply")
async def calib_apply(iid: str, sn: str, body: ApplyIn, user: auth.User = Depends(auth.owner)):
    _need_enabled()
    _check_cube(iid, sn)
    try:
        out = await _call(_apply, iid, sn, body.id, body.version, _who(user))
    except LookupError:
        raise HTTPException(404, "이 큐브의 보정 이력에 %s 이(가) 없습니다" % body.id) from None
    if out["changed"]:
        audit.fire(iid, user, sn, "calib_apply", {"id": body.id}, "ok")
    return out
