# -*- coding: utf-8 -*-
"""
카메라 점검 '이미지 처리' (2026-12-04, api 0.9.20).

사용자 결정(2026-12-04): 카메라 점검 페이지에서 동시 촬영 쌍을 골라 이미지 처리(작물 분석 파이프라인)를 돌리고
결과 그림을 돌려준다. 고르는 단위 = 동시 촬영 쌍, Gemini = 돌릴 때 고름, 실행 위치 = 네이버 호스트 실행 서비스
(crop-lab, /data/tools/crop-lab/worker.py), 결과 = 카메라별 생장 그림 · 카메라별 잎 판정 그림 · 칸별 판정 표.

  쌍 목록   SNAPSHOT_DIR/<iid>/<큐브>/<카메라>/<날짜>/<HHMMSS>_pair[-n].json 의 request_id(<쌍 번호>a|b)로 묶는다.
  실행      실행 서비스 POST {LAB_URL}/lab/run (X-Lab-Key = LAB_DIR/.key, 실행 서비스가 처음 켤 때 만듦)
  상태·결과 LAB_DIR/<iid>/<큐브>/<작업 번호>/status.json · out/<시각>/crop_data.json · 그림 (실행 서비스가 씀, 읽기만)

매일 자동 실행 · 리포트 (2026-12-04, 사용자 "리포트에도 이미지 처리 결과가 반영되도록" → 넣을 결과 = 작물 분석 파이프라인 결과,
  실행 시점 = 하루 한 번 21시 정기 촬영, Gemini = 켜기):
  매일 CROPLAB_DAILY(21:10)에 그날 CROPLAB_DAILY_PHOTO(21:00) 동시 촬영 쌍(0.9.21 부터 정기 촬영이 동시 촬영)으로
  실행 서비스에 맡긴다(auto=true).
  실행 서비스가 바쁘거나 꺼져 있으면 1분마다 다시 해 보고, CROPLAB_DAILY_UNTIL(23:30)이 지나면 그날은 넘긴다.
  리포트 재료는 그 기간 안의 자동 실행 결과(done)만 [작물 분석] 으로 넣는다(report_runs). 사람이 돌린 결과는 넣지 않는다.

환경변수: CROPLAB_URL(기본 http://172.18.0.1:9011) · CROPLAB_DIR(기본 /data/leafdx/_lab)
          CROPLAB_DAILY(기본 21:10, 비우면 자동 실행 끔) · CROPLAB_DAILY_PHOTO(21:00) · CROPLAB_DAILY_UNTIL(23:30)
          CROPLAB_DAILY_GEMINI(기본 1)
"""
import asyncio
import glob
import json
import os
import re
import secrets
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional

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
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
PHOTO_WINDOW_S = 300                 # 매일 분석할 쌍: CROPLAB_DAILY_PHOTO 시각에서 이만큼 안의 동시 촬영 쌍(가장 가까운 것)
DAILY_AT = os.environ.get("CROPLAB_DAILY", "21:10").strip()
DAILY_PHOTO = os.environ.get("CROPLAB_DAILY_PHOTO", "21:00").strip()
DAILY_UNTIL = os.environ.get("CROPLAB_DAILY_UNTIL", "23:30").strip()
DAILY_GEMINI = os.environ.get("CROPLAB_DAILY_GEMINI", "1").strip() != "0"
STATUS_WORD = {"empty": "빈 칸", "ok": "정상", "warning": "주의", "critical": "위험"}   # crop_monitor nodes/report.py STATUS_LABEL 과 같게
stats = {"runs": 0, "last_error": None, "daily": {}}
_log: Callable = print


def set_logger(fn):
    global _log
    _log = fn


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


def start(iid: str, cube: str, date: str, pair_id: str, gemini: bool, post=None, auto: bool = False) -> dict:
    """쌍이 있는지 본 뒤 실행 서비스에 맡긴다. post(url, body, headers) -> (code, dict) 는 시험용."""
    if not camera.DATE_RE.match(date or "") or not PAIR_RE.match(pair_id or ""):
        raise LabError(400, "날짜 · 쌍 번호 형식이 맞지 않음")
    if find_pair(iid, cube, date, pair_id) is None:
        raise LabError(404, "그 동시 촬영 쌍이 없음")
    job = new_job()
    body = {"job": job, "iid": iid, "cube": cube, "date": date, "pair_id": pair_id, "gemini": bool(gemini), "auto": bool(auto)}
    code, resp = (post or _post)(LAB_URL + "/lab/run", body, {"X-Lab-Key": _key()})
    if code == 202:
        stats["runs"] += 1
        return {"job": job, "state": "running"}
    msg = (resp or {}).get("error") or "실행 서비스 응답 %s" % code
    stats["last_error"] = msg[:200]
    raise LabError(409 if code == 409 else (400 if code == 400 else 502), msg)


def daily_pair(iid: str, cube: str, date: str, hhmm: str) -> Optional[dict]:
    """그날 hhmm 에 가장 가까운 동시 촬영 쌍(PHOTO_WINDOW_S 안, 사진 시각 = 두 장 중 이른 촬영 시각)."""
    target = int(hhmm[:2]) * 3600 + int(hhmm[3:5]) * 60
    best = None
    for p in list_pairs(iid, cube, limit=1000, date=date):
        m = re.search(r"T(\d{2}):(\d{2}):(\d{2})", p.get("taken_at") or "")
        if not m:
            continue
        d = abs(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) - target)
        if d <= PHOTO_WINDOW_S and (best is None or d < best[0]):
            best = (d, p)
    return best[1] if best else None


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


def _disease_counts(c: dict) -> Dict[str, int]:
    """칸의 이상 잎을 병해 이름별로 센다(crop_monitor merge 의 leaves.anomalies[*].label). 2026-12-07 사용자 "병해 이름 넣기"."""
    out: Dict[str, int] = {}
    for a in ((c.get("leaves") or {}).get("anomalies")) or []:
        if not isinstance(a, dict):
            continue
        name = str(a.get("label") or a.get("type") or "").strip()
        if name:
            out[name] = out.get(name, 0) + 1
    return out


def _cells(data: dict, diseases: bool = False) -> List[dict]:
    """칸별 요약. diseases=True(리포트 재료)면 병해 이름별 잎 수도 넣는다(화면 응답은 그대로)."""
    rows = []
    for c in data.get("cells") or []:
        leaves = ((c.get("leaves") or {}).get("counts")) or {}
        row = {
            "cell": c.get("cell"),
            "present": bool(c.get("present")),
            "status": c.get("status"),
            "status_label": STATUS_WORD.get(c.get("status"), c.get("status")),
            "stage": c.get("growth_stage_label"),
            "leaves": {k: int(v) for k, v in leaves.items() if isinstance(v, (int, float))},
            "height_cm": c.get("height"),
        }
        if diseases:
            row["diseases"] = _disease_counts(c)
        rows.append(row)
    return rows


def status(iid: str, cube: str, job: str) -> dict:
    d = job_dir(iid, cube, job)
    try:
        with open(os.path.join(d, "status.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {"state": "running"}
    out = {"job": job, "state": st.get("state"), "pair": st.get("pair"), "auto": bool(st.get("auto")),
           "gemini": st.get("gemini"),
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


# ──────────────────────────────────────────────── 매일 자동 실행 (21:10, 21시 동시 촬영 쌍)

def _jobs(iid: str, cube: str):
    """(작업 폴더, status) — 작업 번호 순."""
    base = os.path.join(LAB_DIR, iid, cube)
    if not os.path.isdir(base):
        return
    for job in sorted(os.listdir(base)):
        if not JOB_RE.match(job):
            continue
        d = os.path.join(base, job)
        try:
            with open(os.path.join(d, "status.json"), encoding="utf-8") as f:
                st = json.load(f)
        except (OSError, ValueError):
            continue
        yield d, st


def daily_done(iid: str, cube: str, date: str) -> bool:
    """그날 자동 실행을 이미 맡겼는가(작업 폴더로 확인 — api 를 다시 켜도 두 번 맡기지 않게)."""
    return any(st.get("auto") and str(st.get("pair") or "").startswith(date + "/") for _d, st in _jobs(iid, cube))


def daily_due(now: datetime, last: Optional[str]) -> Optional[str]:
    """지금 맡길 날짜(YYYY-MM-DD) 또는 None. DAILY_AT ~ DAILY_UNTIL 사이이고 그날 아직 끝내지 않았으면."""
    if not HHMM_RE.match(DAILY_AT) or not HHMM_RE.match(DAILY_UNTIL):
        return None
    hm = now.strftime("%H:%M")
    day = now.strftime("%Y-%m-%d")
    if DAILY_AT <= hm < DAILY_UNTIL and last != day:
        return day
    return None


def daily_tick(cubes: List[tuple], now: Optional[datetime] = None, post=None) -> None:
    """한 번 살핀다. 맡겼거나 더 할 것이 없으면 그날을 끝낸 것으로 적는다."""
    now = now or datetime.now(autoctl.KST)
    for iid, cube in cubes:
        key = "%s/%s" % (iid, cube)
        day = daily_due(now, stats["daily"].get(key, {}).get("day"))
        if not day:
            continue
        if daily_done(iid, cube, day):
            stats["daily"][key] = {"day": day, "result": "이미 맡김"}
            continue
        p = daily_pair(iid, cube, day, DAILY_PHOTO)
        if p is None:
            continue                                   # 쌍이 아직 없거나 한쪽뿐 — DAILY_UNTIL 까지 다시 봄
        try:
            r = start(iid, cube, day, p["pair_id"], DAILY_GEMINI, post=post, auto=True)
        except LabError as e:
            if e.code in (409, 502, 503):              # 바쁨 · 실행 서비스 문제 — 다음 분에 다시
                stats["daily"][key] = {"day": None, "last_error": str(e)[:200]}
                continue
            stats["daily"][key] = {"day": day, "result": "맡기지 못함: %s" % str(e)[:160]}
            _log("[croplab] %s 매일 이미지 처리를 맡기지 못함(%s): %s" % (key, day, str(e)[:160]))
            continue
        stats["daily"][key] = {"day": day, "result": r["job"]}
        _log("[croplab] %s 매일 이미지 처리 맡김 %s (%s %s 동시 촬영 %s, Gemini %s)" % (
            key, r["job"], day, DAILY_PHOTO, p["pair_id"], "켬" if DAILY_GEMINI else "끔"))


async def run_daily(cubes_fn: Callable[[], List[tuple]], every_s: float = 60.0):
    if not HHMM_RE.match(DAILY_AT):
        _log("[croplab] 매일 이미지 처리 끔(CROPLAB_DAILY=%r)" % DAILY_AT)
        return
    _log("[croplab] 매일 이미지 처리: %s 부터 %s 동시 촬영 쌍, Gemini %s, %s 까지 다시 시도" % (
        DAILY_AT, DAILY_PHOTO, "켬" if DAILY_GEMINI else "끔", DAILY_UNTIL))
    try:
        while True:
            try:
                await asyncio.to_thread(daily_tick, cubes_fn())
            except Exception as e:   # noqa: BLE001 — 한 번 실패로 멈추지 않는다
                _log("[croplab] 매일 이미지 처리 살피기 오류: %s" % str(e)[:160])
            await asyncio.sleep(every_s)
    except asyncio.CancelledError:
        return


# ──────────────────────────────────────────────── 리포트 재료

def report_runs(iid: str, cube: str, start_ts: float, end_ts: float) -> List[dict]:
    """리포트 기간 [start, end) 안에 찍은 사진으로 끝난 자동 실행 결과. [{"at", "status", "cells"}] 시각순.
    사진 시각 = 그 쌍의 촬영 시각(사진 폴더의 사이드카)."""
    out = []
    for d, st in _jobs(iid, cube):
        if not st.get("auto") or st.get("state") != "done" or "/" not in str(st.get("pair") or ""):
            continue
        day, pid = str(st["pair"]).split("/", 1)
        p = find_pair(iid, cube, day, pid)
        try:
            at = datetime.fromisoformat(p["taken_at"]) if p and p.get("taken_at") else None
        except ValueError:
            at = None
        if at is None:
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=autoctl.KST)
        if not (start_ts <= at.timestamp() < end_ts):
            continue
        rd = _result_dir(d, st)
        if not rd:
            continue
        try:
            with open(os.path.join(rd, "crop_data.json"), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        out.append({"at": at, "status": data.get("status"), "cells": _cells(data, diseases=True)})
    return sorted(out, key=lambda r: r["at"])


DAILY_MAX_S = 31 * 86400              # 기간별 조회(GET …/lab/daily) 한 번에 볼 수 있는 최대 기간


def daily_runs(iid: str, cube: str, start_ts: float, end_ts: float) -> List[dict]:
    """report_runs 를 화면용(JSON)으로: 시각은 ISO 문자열, 종합 판정 말 붙임. 생육 리포트 화면의 작물 분석 카드 ·
    요약 문장(2026-12-08 사용자 "카드 넣고 위에 요약에도 해당 내용이 들어가게")이 리포트 재료와 같은 값을 보게 한다."""
    if not end_ts > start_ts:
        raise LabError(400, "기간이 맞지 않음(끝 > 시작)")
    if end_ts - start_ts > DAILY_MAX_S:
        raise LabError(400, "기간은 31일까지")
    return [{"at": r["at"].isoformat(), "status": r["status"], "status_label": STATUS_WORD.get(r["status"], r["status"]),
             "cells": r["cells"]} for r in report_runs(iid, cube, start_ts, end_ts)]
