# -*- coding: utf-8 -*-
"""
작물 환경표 읽기 + 주간 판단 — 서버 api 의 crops.json·crops.py·autoctl.is_day 와 같은 의미.

  profiles/crops.json 은 서버 작물표의 복사본이다. 서버 정본은 Supabase crops 표(2026-11-27~, api 가 300 초마다 읽음).
  2026-12-03 서버 값 변경(밤 20 ~ 30 ℃, 토양 70 ~ 80 %)을 반영. 서버 값이 바뀌면 이 파일도 같이 바꾸고 데이터셋부터 다시 만든다.
  수집기는 이 파일 대신 서버 /auto 응답의 crop 을 쓴다(profile_source: server, 2026-12-03) — 이 파일은 그때의 대체값.

  profile 사전 키 (autoctl 이 쓰는 그대로):
      temp_day·temp_night·humidity_day·humidity_night·soil_moisture·lux_day = {"min", "max"(, "target")}
      (target 은 작물표에 있고 범위 안일 때만 — 없으면 목표 추종이 중간값을 쓴다, autoctl.target_of · features.target_value)
      photoperiod = {"on", "off", "on_min", "off_min"}   (KST, off < on 이면 자정을 넘긴다)
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROFILE = ROOT / "profiles" / "crops.json"
DEFAULT_CROP = "rose"
RANGES = ("temp_day", "temp_night", "humidity_day", "humidity_night", "soil_moisture", "lux_day")


def _hhmm(s):
    if not isinstance(s, str) or ":" not in s:
        raise ValueError("시각은 HH:MM (00:00~24:00): %r" % (s,))
    h, m = s.split(":")
    v = int(h) * 60 + int(m)
    if not 0 <= v <= 24 * 60:
        raise ValueError("시각은 HH:MM (00:00~24:00): %r" % s)
    return v


def normalize_profile(d, crop=DEFAULT_CROP):
    """작물 항목(파일의 crops.<id> 또는 서버 /auto 의 crop) → profile 사전. 서버 crops.validate 와 같은 검사.

    잘못되면 ValueError (키 없음·숫자 아님·min ≥ max·습도·토양 0~100 밖·광주기 같은 시각).
    """
    if not isinstance(d, dict):
        raise ValueError("작물 항목이 객체가 아님")
    out = {"id": d.get("id") or crop, "name": d.get("name") or crop, "source": d.get("source")}
    for key in RANGES:
        r = d.get(key)
        if not isinstance(r, dict):
            raise ValueError("%s 가 없음" % key)
        lo, hi = r.get("min"), r.get("max")
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (lo, hi)):
            raise ValueError("%s 의 min·max 는 숫자" % key)
        lo, hi = float(lo), float(hi)
        if not lo < hi:
            raise ValueError("%s: min < max 이어야 함" % key)
        out[key] = {"min": lo, "max": hi}
        tg = r.get("target")                     # 0.9.27 목표값(작물표 target) — 범위 안일 때만, 아니면 중간값(autoctl.target_of)
        if isinstance(tg, (int, float)) and not isinstance(tg, bool) and lo <= float(tg) <= hi:
            out[key]["target"] = float(tg)
    for key in ("humidity_day", "humidity_night", "soil_moisture"):
        if out[key]["min"] < 0 or out[key]["max"] > 100:
            raise ValueError("%s 는 0~100 %%" % key)
    pp = d.get("photoperiod")
    if not isinstance(pp, dict):
        raise ValueError("photoperiod 가 없음")
    on, off = _hhmm(pp.get("on")) % 1440, _hhmm(pp.get("off")) % 1440
    if on == off:
        raise ValueError("광주기 켜는 시각과 끄는 시각이 같음")
    out["photoperiod"] = {"on": pp["on"], "off": pp["off"], "on_min": on, "off_min": off}
    return out


def load_profile(path=None, crop=DEFAULT_CROP):
    with open(Path(path) if path else DEFAULT_PROFILE, encoding="utf-8") as f:
        raw = json.load(f)
    return normalize_profile(raw["crops"][crop], crop)


def summary(profile):
    """기록용 짧은 모양 — {"temp_day": [22.0, 30.0], ..., "photoperiod": "01:00-23:00"}. 범위가 바뀌었는지 비교에도 쓴다."""
    out = {k: [profile[k]["min"], profile[k]["max"]] for k in RANGES}
    out["photoperiod"] = "%s-%s" % (profile["photoperiod"]["on"], profile["photoperiod"]["off"])
    return out


def is_light_period(now, profile):
    """now(현지 KST datetime) 가 주간인가 (autoctl.is_day 와 같음)."""
    minute = now.hour * 60 + now.minute
    on, off = profile["photoperiod"]["on_min"], profile["photoperiod"]["off_min"]
    if on < off:
        return on <= minute < off
    return minute >= on or minute < off


def ranges_at(now, profile):
    """지금 적용되는 (온도 범위, 습도 범위)."""
    if is_light_period(now, profile):
        return profile["temp_day"], profile["humidity_day"]
    return profile["temp_night"], profile["humidity_night"]
