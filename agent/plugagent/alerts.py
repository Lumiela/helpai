# -*- coding: utf-8 -*-
"""Laya 경보 — decision_model collector 기록을 읽기만 한다. 설계 §6-5.

  · 입력: /collector-logs/shadow-YYYY-MM-DD.jsonl (collector 가 큐브당 1 분에 한 줄, KST 날짜)
    줄의 `model` = {"top": {질문: 답}, "confidence": {질문: 확신}, "mismatch": …},
    `snapshot.max_data_age_s`(마지막 보고 이후 초), `state.data`("fresh …" / "STALE …") (collector.py · features.py)
  · 결과는 **경보뿐**. 명령을 보내지 않는다(decision_model 원칙 — 모델은 판단만).
  · 게이트(결정론): 신선도 · 모델 답 있음 · 판 일치 · 조건 · 확신 · 연속 · 쿨다운.
  · 연속(2026-12-01): 줄 수(consecutive)와 **시간**(min_span_s — 첫 줄부터 지금 줄까지) 둘 다 채워야 한다.
    수집기 주기가 60 s 면 3 줄 = 120 s 로 전과 같고, 15 s 로 바꾸면 9 줄이 필요하다(줄 수만 세면 45 초).
  · 억제(2026-11-28): 아래면 그 큐브는 경보를 내지 않고 연속 횟수도 처음부터 센다.
      power_off      플러그가 꺼져 있다 — 사람이 끄거나 보호 차단. 이미 꺼진 큐브에 권고할 것이 없다
      latched        긴급 정지 중
      power_restored 전원이 돌아온 지 restore_grace_s(300 s) 안 — ESP32 부팅·새 세션·부팅 직후 팬 100 %
      data_restored  (2026-12-01) 데이터가 낡았다가(stale) 다시 들어온 지 restore_grace_s 안 — 플러그째 뽑았다 꽂으면
                     플러그 출력이 꺼진 적이 없어 power_restored 가 안 걸린다. 부팅 직후 토양 값이 비면 Laya 는 맞게
                     data_suspect 를 내는데, 12-01 15:24 보수 뒤 그걸로 3 번 중 2 번까지 셌다
      stale          그 줄의 데이터가 낡았다(보고 30 s 넘게 없음·신선도 모름). 전원이 꺼졌거나 통신이 끊긴 것이지
                     센서 이상 증거가 아니다. 이걸로 권고하면 "통신이 끊겼으니 꺼라"가 된다(설계 C5)
  · 종류: data_suspect(센서·배선 이상) = `stop_suggest`(긴급 정지 버튼과 함께),
          plant_stress severe = `check`(점검 권고만 — 전원을 끊으면 배기팬도 멈춰 과열이 더 나빠질 수 있다)
"""
import json
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

KST = timezone(timedelta(hours=9))
TRUE_WORDS = (True, 1, "true", "yes", "True", "Yes")


KIND = {"data_suspect": "stop_suggest", "plant_stress_severe": "check"}


@dataclass
class GateConfig:
    min_conf: float = 0.8
    consecutive: int = 3
    min_span_s: float = 120.0        # 연속 구간의 첫 줄 ~ 지금 줄 (60 s 주기 3 줄과 같다)
    span_slack_s: float = 5.0        # 기록 시각이 초 단위로 잘려 생기는 오차
    cooldown_s: float = 1800.0
    fresh_s: float = 180.0
    stale_s: float = 30.0            # features.STALE_S 와 같게
    restore_grace_s: float = 300.0


def is_stale(rec: dict, stale_s: float = 30.0) -> bool:
    """그 줄의 센서 데이터가 낡았나. 모양을 모르면(필드 없음) False — 판단할 근거가 없다."""
    snap = rec.get("snapshot")
    if isinstance(snap, dict) and "max_data_age_s" in snap:
        age = snap.get("max_data_age_s")
        return age is None or (isinstance(age, (int, float)) and age > stale_s)
    data = (rec.get("state") or {}).get("data") if isinstance(rec.get("state"), dict) else None
    if isinstance(data, str):
        return data.startswith("STALE") or data.startswith("freshness unknown")
    return False


def suppression(rec: dict, power: Optional[dict], now: float, cfg: GateConfig) -> Optional[str]:
    """억제 이유 하나(없으면 None). power = {"output", "estop", "on_since"} — 모르면 None(전원으로는 억제 안 함)."""
    if power:
        if power.get("estop"):
            return "latched"
        if power.get("output") is False:
            return "power_off"
        on_since = power.get("on_since")
        if isinstance(on_since, (int, float)) and now - on_since < cfg.restore_grace_s:
            return "power_restored"
    if is_stale(rec, cfg.stale_s):
        return "stale"
    return None


def rec_time(rec: dict) -> Optional[float]:
    t = rec.get("t")
    if isinstance(t, (int, float)):
        return float(t)
    if isinstance(t, str):
        try:
            d = datetime.fromisoformat(t.replace("Z", "+00:00"))
        except ValueError:
            return None
        if d.tzinfo is None:
            d = d.replace(tzinfo=KST)        # collector 는 KST
        return d.timestamp()
    return None


def reasons_of(rec: dict, cfg: GateConfig) -> List[str]:
    """이 줄 하나가 조건을 만족하는 이유들(연속·쿨다운 전)."""
    m = rec.get("model")
    if not isinstance(m, dict) or not isinstance(m.get("top"), dict):
        return []
    if m.get("mismatch"):
        return []
    top, conf = m["top"], m.get("confidence") or {}
    out = []
    if top.get("data_suspect") in TRUE_WORDS and (conf.get("data_suspect") or 0) >= cfg.min_conf:
        out.append("data_suspect")
    if top.get("plant_stress") == "severe" and (conf.get("plant_stress") or 0) >= cfg.min_conf:
        out.append("plant_stress_severe")
    return out


class AlertGate:
    def __init__(self, cfg: Optional[GateConfig] = None, clock=time.time, keep: int = 100,
                 on_suppress: Optional[Callable[[str, Optional[str]], None]] = None):
        self.cfg = cfg or GateConfig()
        self.clock = clock
        self._run: Dict[tuple, int] = {}          # (cube, reason) → 연속 횟수
        self._run_from: Dict[tuple, float] = {}   # (cube, reason) → 연속이 시작된 줄의 시각
        self._was_stale: Dict[str, bool] = {}     # cube → 마지막 억제가 stale 이었나
        self._restored_at: Dict[str, float] = {}  # cube → 데이터가 다시 들어온 시각
        self._last_t: Dict[str, float] = {}       # cube → 마지막으로 본 줄 시각(같은 줄 두 번 세지 않게)
        self._fired: Dict[tuple, float] = {}      # (cube, reason) → 마지막 경보 시각
        self.active = deque(maxlen=keep)
        self.suppressed: Dict[str, str] = {}      # cube → 지금 억제 이유 (화면용)
        self.suppressed_count: Dict[str, int] = {}
        self.on_suppress = on_suppress            # (cube, 이유 또는 None) — 이유가 바뀔 때만 불린다

    def feed(self, rec: dict, power: Optional[dict] = None) -> List[dict]:
        cube = rec.get("sn")
        t = rec_time(rec)
        if not cube or t is None:
            return []
        if t <= self._last_t.get(cube, float("-inf")):
            return []
        self._last_t[cube] = t
        now = self.clock()
        why = suppression(rec, power, now, self.cfg)
        if why == "stale":
            self._was_stale[cube] = True
        elif why is None and self._was_stale.pop(cube, False):
            self._restored_at[cube] = now
        if why is None and now - self._restored_at.get(cube, float("-inf")) < self.cfg.restore_grace_s:
            why = "data_restored"
        if why != self.suppressed.get(cube):
            if why is None:
                self.suppressed.pop(cube, None)
            else:
                self.suppressed[cube] = why
            if self.on_suppress is not None:
                self.on_suppress(cube, why)
        if why is not None:
            self.suppressed_count[why] = self.suppressed_count.get(why, 0) + 1
            reasons = []                          # 억제 중에는 세지 않는다 → 풀린 뒤 다시 3 번 연속이어야
        else:
            reasons = reasons_of(rec, self.cfg) if now - t <= self.cfg.fresh_s else []
        fired = []
        for key in [k for k in self._run if k[0] == cube and k[1] not in reasons]:
            self._run.pop(key)                     # 끊기면 연속 횟수 처음부터
            self._run_from.pop(key, None)
        for r in reasons:
            key = (cube, r)
            self._run[key] = self._run.get(key, 0) + 1
            self._run_from.setdefault(key, t)
            if self._run[key] < self.cfg.consecutive:
                continue
            if t - self._run_from[key] < self.cfg.min_span_s - self.cfg.span_slack_s:
                continue                           # 줄은 찼지만 시간이 모자람 (짧은 수집 주기)
            if now - self._fired.get(key, float("-inf")) < self.cfg.cooldown_s:
                continue
            self._fired[key] = now
            m = rec["model"]
            q = "data_suspect" if r == "data_suspect" else "plant_stress"
            a = {"t": now, "cube": cube, "reason": r, "kind": KIND[r], "answer": m["top"].get(q),
                 "confidence": (m.get("confidence") or {}).get(q), "revision": m.get("revision"),
                 "baseline": (rec.get("baseline") or {}).get(q), "record_t": rec.get("t")}
            self.active.append(a)
            fired.append(a)
        return fired


class ShadowTail:
    """오늘(KST) 파일을 이어서 읽는다. 날짜가 바뀌면 새 파일로. 처음 열 때는 끝 tail_bytes 만."""

    def __init__(self, log_dir: Path, clock=time.time, tail_bytes: int = 256 * 1024):
        self.dir = Path(log_dir)
        self.clock = clock
        self.tail_bytes = tail_bytes
        self._path: Optional[Path] = None
        self._pos = 0
        self._buf = b""

    def _today(self) -> Path:
        d = datetime.fromtimestamp(self.clock(), KST).strftime("%Y-%m-%d")
        return self.dir / ("shadow-%s.jsonl" % d)

    def read_new(self) -> List[dict]:
        p = self._today()
        if p != self._path:
            self._path, self._buf = p, b""
            self._pos = max(0, p.stat().st_size - self.tail_bytes) if p.exists() else 0
            first = True
        else:
            first = False
        if not p.exists():
            return []
        size = p.stat().st_size
        if size < self._pos:                       # 잘렸으면 처음부터
            self._pos, self._buf = 0, b""
        with open(p, "rb") as f:
            f.seek(self._pos)
            chunk = f.read()
            self._pos = f.tell()
        data = self._buf + chunk
        lines = data.split(b"\n")
        self._buf = lines.pop()                    # 아직 끝나지 않은 줄
        if first and self._pos > len(chunk) and lines:
            lines = lines[1:]                      # 중간부터 읽었으면 첫 조각은 버린다
        out = []
        for ln in lines:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rec = json.loads(ln.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if isinstance(rec, dict):
                out.append(rec)
        return out
