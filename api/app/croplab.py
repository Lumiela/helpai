# -*- coding: utf-8 -*-
"""
카메라 점검 '이미지 처리' (2026-12-04, api 0.9.20).

사용자 결정(2026-12-04): 카메라 점검 페이지에서 동시 촬영 쌍을 골라 이미지 처리(작물 분석 파이프라인)를 돌리고
결과 그림을 돌려준다. 고르는 단위 = 동시 촬영 쌍, Gemini = 돌릴 때 고름, 실행 위치 = 네이버 호스트 실행 서비스
(crop-lab, /data/tools/crop-lab/worker.py), 결과 = 카메라별 생장 그림 · 카메라별 잎 판정 그림 · 칸별 판정 표.

  쌍 목록   SNAPSHOT_DIR/<iid>/<큐브>/<카메라>/<날짜>/<HHMMSS>_pair[-n].json 의 request_id(<쌍 번호>a|b)로 묶는다.
  실행      실행 서비스 POST {LAB_URL}/lab/run (X-Lab-Key = LAB_DIR/.key, 실행 서비스가 처음 켤 때 만듦)
  상태·결과 LAB_DIR/<iid>/<큐브>/<작업 번호>/status.json · out/<시각>/crop_data.json · 그림 (실행 서비스가 씀, 읽기만)

환경변수: CROPLAB_URL(기본 http://172.18.0.1:9011) · CROPLAB_DIR(기본 /data/leafdx/_lab)
"""
import glob
import json
import os
import re
import secrets
import time
from datetime import datetime
from typing import Dict, List, Optional

from . import autoctl, camera

LAB_URL = os.environ.get("CROPLAB_URL", "http://172.18.0.1:9011").rstrip("/")
LAB_DIR = os.environ.get("CROPLAB_DIR", "/data/leafdx/_lab")
JOB_RE = re.compile(r"^lab-\d{8}-\d{6}-[0-9a-f]{6}$")
PAIR_RE = re.compile(r"^[0-9A-Za-z_-]{1,64}$")
SIDE_RE = re.compile(r"^\d{6}_pair(?:-\d+)?\.json$")
PAIR_DAYS = 14                       # 쌍 목록에서 볼 최근 날짜 수
IMAGES = {                           # 그림 이름 → (out/<시각>/ 아래 찾을 곳)
    "growth_CL": "growth/*/vis_CL.jpg", "growth_CR": "growth/*/vis_CR.jpg",
    "disease_CL": "disease/CL_vis.jpg", "disease_CR": "disease/CR_vis.jpg",
}
STATUS_WORD = {"empty": "빈 칸", "ok": "정상", "warning": "주의", "critical": "위험"}   # crop_monitor nodes/report.py STATUS_LABEL 과 같게
stats = {"runs": 0, "last_error": None}


class LabError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


# ──────────────────────────────────────────────── 동시 촬영 쌍

def list_pairs(iid: str, cube: str, limit: int = 20, date: Optional[str] = None) -> List[dict]:
    """두 카메라가 모두 있는 동시 촬영 쌍(최신순). date 를 주면 그날만."""
    root = os.path.join(camera.SNAPSHOT_DIR, iid, cube)
    if not os.path.isdir(root):
        return []
    cams = sorted(c for c in os.listdir(root) if camera.CAM_RE.match(c) and os.path.isdir(os.path.join(root, c)))
    days = sorted({d for c in cams for d in os.listdir(os.path.join(root, c)) if camera.DATE_RE.match(d)}, reverse=True)
    if date:
        days = [d for d in days if d == date]
    out: List[dict] = []
    for day in days[:PAIR_DAYS] if not date else days:
        groups: Dict[str, dict] = {}
        for c in cams:
            ddir = os.path.join(root, c, day)
            if not os.path.isdir(ddir):
                continue
            for name in os.listdir(ddir):
                if not SIDE_RE.match(name):
                    continue
                try:
                    with open(os.path.join(ddir, name), encoding="utf-8") as f:
                        side = json.load(f)
                except Exception:   # noqa: BLE001
                    continue
                rid = str(side.get("request_id") or "")
                if rid[-1:] not in ("a", "b") or not PAIR_RE.match(rid[:-1]):
                    continue
                if not os.path.exists(os.path.join(ddir, name[:-5] + ".jpg")):
                    continue
                g = groups.setdefault(rid[:-1], {})
                g[c] = {"file": name[:-5] + ".jpg", "taken_at": side.get("taken_at")}
        for pid, g in groups.items():
            if len(g) >= 2:
                taken = min((v["taken_at"] or "") for v in g.values())
                out.append({"pair_id": pid, "date": day, "taken_at": taken or None, "cameras": g})
        if len(out) >= limit and not date:
            break
    out.sort(key=lambda p: (p["date"], p["taken_at"] or ""), reverse=True)
    return out[:limit]


def find_pair(iid: str, cube: str, date: str, pair_id: str) -> Optional[dict]:
    for p in list_pairs(iid, cube, limit=1000, date=date):
        if p["pair_id"] == pair_id:
            return p
    return None


# ──────────────────────────────────────────────── 실행

def new_job(now: Optional[float] = None) -> str:
    t = datetime.fromtimestamp(now or time.time(), autoctl.KST)
    return "lab-%s-%s" % (t.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3))


def _key() -> str:
    try:
        with open(os.path.join(LAB_DIR, ".key"), encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        raise LabError(503, "이미지 처리 실행 서비스가 아직 설치되지 않음(키 없음)")


def start(iid: str, cube: str, date: str, pair_id: str, gemini: bool, post=None) -> dict:
    """쌍이 있는지 본 뒤 실행 서비스에 맡긴다. post(url, body, headers) -> (code, dict) 는 시험용."""
    if not camera.DATE_RE.match(date or "") or not PAIR_RE.match(pair_id or ""):
        raise LabError(400, "날짜 · 쌍 번호 형식이 맞지 않음")
    if find_pair(iid, cube, date, pair_id) is None:
        raise LabError(404, "그 동시 촬영 쌍이 없음")
    job = new_job()
    body = {"job": job, "iid": iid, "cube": cube, "date": date, "pair_id": pair_id, "gemini": bool(gemini)}
    code, resp = (post or _post)(LAB_URL + "/lab/run", body, {"X-Lab-Key": _key()})
    if code == 202:
        stats["runs"] += 1
        return {"job": job, "state": "running"}
    msg = (resp or {}).get("error") or "실행 서비스 응답 %s" % code
    stats["last_error"] = msg[:200]
    raise LabError(409 if code == 409 else 502, msg)


def _post(url: str, body: dict, headers: dict):
    import httpx
    try:
        r = httpx.post(url, json=body, headers=headers, timeout=10.0)
    except httpx.HTTPError as e:
        raise LabError(503, "이미지 처리 실행 서비스에 닿지 못함: %s" % str(e)[:120])
    try:
        data = r.json()
    except ValueError:
        data = None
    return r.status_code, data


# ──────────────────────────────────────────────── 상태 · 결과

def job_dir(iid: str, cube: str, job: str) -> str:
    if not JOB_RE.match(job or ""):
        raise LabError(400, "작업 번호 형식이 맞지 않음")
    d = os.path.join(LAB_DIR, iid, cube, job)
    if not os.path.isdir(d):
        raise LabError(404, "없는 작업")
    return d


def _result_dir(d: str, st: dict) -> Optional[str]:
    rel = st.get("result")
    if not isinstance(rel, str) or not re.match(r"^out/[0-9_]{8,20}$", rel):
        return None
    p = os.path.join(d, rel)
    return p if os.path.isdir(p) else None


def _cells(data: dict) -> List[dict]:
    rows = []
    for c in data.get("cells") or []:
        leaves = ((c.get("leaves") or {}).get("counts")) or {}
        rows.append({
            "cell": c.get("cell"),
            "present": bool(c.get("present")),
            "status": c.get("status"),
            "status_label": STATUS_WORD.get(c.get("status"), c.get("status")),
            "stage": c.get("growth_stage_label"),
            "leaves": {k: int(v) for k, v in leaves.items() if isinstance(v, (int, float))},
            "height_cm": c.get("height"),
        })
    return rows


def status(iid: str, cube: str, job: str) -> dict:
    d = job_dir(iid, cube, job)
    try:
        with open(os.path.join(d, "status.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {"state": "running"}
    out = {"job": job, "state": st.get("state"), "pair": st.get("pair"), "gemini": st.get("gemini"),
           "started": st.get("started"), "finished": st.get("finished"), "serials": st.get("serials") or {},
           "error": st.get("error"), "log_tail": st.get("log_tail") if st.get("state") == "error" else None}
    rd = _result_dir(d, st) if st.get("state") == "done" else None
    if rd:
        try:
            with open(os.path.join(rd, "crop_data.json"), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        out["result"] = {
            "status": data.get("status"), "status_label": STATUS_WORD.get(data.get("status"), data.get("status")),
            "elapsed_s": data.get("elapsed_s"), "modules": data.get("modules"), "cells": _cells(data),
            "warnings": [str(w) for w in (data.get("warnings") or [])][:20],
            "images": [name for name in IMAGES if image_path(rd, name)],
        }
    return out


def image_path(rd: str, name: str) -> Optional[str]:
    pat = IMAGES.get(name)
    if not pat:
        return None
    hits = sorted(glob.glob(os.path.join(rd, pat)))
    return hits[-1] if hits else None


def image_file(iid: str, cube: str, job: str, name: str) -> str:
    if name not in IMAGES:
        raise LabError(404, "없는 그림")
    d = job_dir(iid, cube, job)
    try:
        with open(os.path.join(d, "status.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        raise LabError(404, "아직 결과 없음")
    rd = _result_dir(d, st)
    p = image_path(rd, name) if rd else None
    if not p:
        raise LabError(404, "없는 그림")
    return p
