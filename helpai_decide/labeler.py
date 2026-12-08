# -*- coding: utf-8 -*-
"""
교사(teacher) 라벨 — Snapshot + 작물표 → 질문별 정답 확률 분포(gold).

기준은 **서버 api 의 autoctl** (main 브랜치 api/app/autoctl.py — r6 = api 0.9.29, docs/05 §5 · docs/18 §2).
히터는 PWM 방향(off · down · hold · up) — 서버 0.9.30 과 같이 따르는 공통 사양 docs/19 §2 v1. autoctl 의 evaluate() 가
"지금 원하는 출력"을 정하는 부분을 질문 단위로 옮겼다. 옮기지 않은 것(제어기 코드가 맡는다):
  · 앞 단계가 장치에 적용됐는지 확인, 팬 단계 변경 후 120 s 유지, 15 s 재전송 방지, 주간 시작 LED 50 %
  · 연속 실패 5 회 일시 정지, 급수 펄스 끄기

경계(autoctl 의 < · > 비교) 근처는 **부드러운 정답**을 준다: 값을 조금(±δ) 흔들었을 때 답이 바뀌면
정답 0.7 / 바뀐 답들 0.3. 모델이 경계에서 과신하지 않게 하고, 낮은 확신은 PolicyGate 가 기준 제어기로 돌린다.

조도는 **쓸 수 있는 조도계만**으로 본다(features.effective_lux, r4 · 12-03 결정) — 모두 정상이면 autoctl 과 같은 값,
하나가 오류값·응답 없음·멈춤이면 남은 센서 값(autoctl 은 오류값이 섞인 평균을 쓴다 — 조도 튐의 원인).

plant_stress · data_suspect 는 autoctl 에 없는 판단이다 — autoctl 의 범위 이탈(excursion)·"센서 점검 필요"를
바탕으로 넓혔다(docs/04 §3-4, §3-5).

출력 형식은 Laya 학습 데이터의 gold 와 같다:  {"fan_action": {"probabilities": {"off": 0, "down": 0, "hold": 1, "up": 0}}, ...}
"""
from dataclasses import replace

from .features import (FAN_FLOOR_IDX, FAN_STEPS, FAR_C, HEATER_OFF_ABOVE_MIN_C, HUM_BAND, HUMIDIFIER_OFF_ABOVE_MIN,
                       HUMIDITY_TOO_WET, LED_HIGH_PCT, LUX_LOW_UNDER_LED, PUMP_MAX_PER_DAY, PUMP_WAIT_MIN, TEMP_BAND,
                       WATER_RISE_MIN, data_stale, device_hold_active, effective_lux, fan_floor_active, heater_duty,
                       heater_situation, humidifier_points, humidifier_temp_rise, humidity_usable_for_humidifier, in_range,
                       nearest_step, target_band, target_on, target_value, temp_humidity_mismatch, temp_humidity_suspect,
                       temp_impossible, temp_no_response, temp_spike, temperature_usable_for_heater, watering_check_active)
from .profile import is_light_period, ranges_at
from .questions import options_of

SOFT_P = 0.7
PERTURB = {                     # 질문별로 흔들어 볼 값과 폭
    "fan_action": {"temperature": 0.25, "humidity": 1.0},
    "light_action": {"lux": 150.0},
    "irrigate_now": {"soil_moisture": 0.5},
    "plant_stress": {"temperature": 0.25},
    "data_suspect": {},
    "heater_action": {"temperature": 0.1},      # r6: 유지 폭이 ±0.3 ℃ 라 0.25 면 유지 줄 대부분이 부드러워진다
    "humidifier_action": {"humidity": 1.0},
}
FAN_ACTIONS = ["off", "down", "hold", "up"]
LIGHT_ACTIONS = ["off", "decrease", "hold", "increase"]
STRESS = ["none", "mild", "moderate", "severe"]
DEVICE_ACTIONS = ["off", "hold", "on"]
HEATER_ACTIONS = ["off", "down", "hold", "up"]   # r6 · 질문 판 6 (docs/19 §2)


# ───────────────────────────────────────── autoctl 판단 (결정론, 한 개 답)
def autoctl_fan(s, p):
    """autoctl(0.9.29) 의 배기팬 판단 → (지금 단계 번호, 원하는 단계 번호, 이유). 위에서부터 먼저 맞는 줄 (docs/18 §2-1)."""
    idx = nearest_step(s.fan_pct)
    t, h = s.temperature, s.humidity
    if t is None or h is None:
        return idx, idx, "missing"                       # 출력 유지 + 센서 점검
    trng, hrng = ranges_at(s.local_time, p)
    top = len(FAN_STEPS) - 1
    fan_tgt = in_range(t, trng) and in_range(h, hrng)    # 0.9.27 목표 추종: 온도 · 습도가 모두 범위 안
    tt_on, ht_on = fan_tgt and target_on(s, "temp"), fan_tgt and target_on(s, "humidity")
    tgt_t, tgt_h = target_value(s, p, "temp"), target_value(s, p, "humidity")
    band_t, band_h = target_band(s, "temp"), target_band(s, "humidity")
    t_down_ok = t <= tgt_t if tt_on else t <= trng["max"] - TEMP_BAND
    h_down_ok = h <= tgt_h if ht_on else h <= hrng["max"] - HUM_BAND
    h_keep = tgt_h + band_h if ht_on else hrng["max"] - HUM_BAND      # 이 위면 온도 때문에 팬을 내리지 않음 (0.9.28)
    want, why = idx, None
    if t < trng["min"]:
        want, why = 0, "temp_low"
    elif t > trng["max"]:
        want, why = min(idx + 1, top), "temp_high"
    elif h > hrng["max"]:
        want, why = min(idx + 1, top), "humidity_high"
    elif h < hrng["min"]:
        want, why = 0, "humidity_low"
    elif tt_on and t < tgt_t - band_t:
        if idx > 0 and h <= h_keep:
            want, why = idx - 1, "temp_below_target"
        elif idx > 0:
            why = "temp_below_target_keep"
    elif tt_on and t > tgt_t + band_t:
        want, why = min(idx + 1, top), "temp_above_target"
    elif ht_on and h > tgt_h + band_h and t >= trng["min"] + TEMP_BAND:
        want, why = min(idx + 1, top), "humidity_above_target"
    elif idx > 0 and t_down_ok and h_down_ok:
        want, why = idx - 1, "back_to_target" if fan_tgt else "back_in_range"
    if fan_floor_active(s, p) and want < FAN_FLOOR_IDX:   # 0.9.29 습도 하한 — '온도 낮음 → 0' 보다 먼저
        want, why = FAN_FLOOR_IDX, "humidity_floor"
    return idx, want, why


def fan_action_of(s, p):
    # 온도·습도를 믿을 수 없으면 움직이지 않는다 — autoctl 과 다른 유일한 곳 (docs/04 §6-2, docs/06 §1 원칙 4 의 예외).
    # 보고 끊김(stale)은 autoctl 도 판단하지 않는다(autoctl.evaluate 가 그대로 return).
    if temp_humidity_suspect(s):
        return "hold"
    idx, want, why = autoctl_fan(s, p)
    if want == idx:
        return "hold"
    if why in ("temp_low", "humidity_low"):
        return "off"
    return "up" if want > idx else "down"


def light_action_of(s, p):
    """LED (docs/18 §2-2) — 범위 밖은 10 %, 범위 안은 목표 ±15 % 밖이면 5 % (단계 크기 · 60 초는 서버 코드)."""
    if data_stale(s):
        return "hold"                                    # autoctl: 보고 끊김이면 판단하지 않고 출력 유지 (밤에도)
    if not is_light_period(s.local_time, p):
        return "off"
    led = s.led_pct if s.led_pct is not None else 50
    lr = p["lux_day"]
    L = effective_lux(s)
    if L is None:
        return "hold"
    if L < lr["min"] and led < 100:
        return "increase"
    if L > lr["max"] and led > 0:
        return "decrease"
    if in_range(L, lr) and target_on(s, "lux"):
        lt, b = target_value(s, p, "lux"), target_band(s, "lux")
        if L < lt * (1 - b) and led < 100:
            return "increase"
        if L > lt * (1 + b) and led > 0:
            return "decrease"
    return "hold"


def irrigate_of(s, p):
    """autoctl 이 5 s 펄스를 시작할 조건인가."""
    if data_stale(s):
        return "false"                                   # autoctl: 보고 끊김이면 판단하지 않는다
    if s.soil_calibrated is not True or not s.soil_sensor_ok or s.soil_moisture is None:
        return "false"
    if s.pump_on or s.soil_moisture >= p["soil_moisture"]["min"]:
        return "false"
    if s.irrigations_today >= PUMP_MAX_PER_DAY:
        return "false"
    if s.minutes_since_irrigation is not None and s.minutes_since_irrigation < PUMP_WAIT_MIN:
        return "false"
    return "true"


def stress_of(s, p):
    trng, hrng = ranges_at(s.local_time, p)
    lvl = 0
    t = None if temp_impossible(s) else s.temperature      # 센서 오류값으로 '심각'을 매기지 않는다 (data_suspect 가 잡는다)
    if t is not None:
        if t > trng["max"] + FAR_C or t < trng["min"] - FAR_C:
            lvl = 3
        elif t > trng["max"] or t < trng["min"]:
            lvl = 2
    sr = p["soil_moisture"]
    M = s.soil_moisture
    if M is not None and s.soil_calibrated is True and M < sr["min"] and s.irrigations_today >= PUMP_MAX_PER_DAY:
        lvl = max(lvl, 2)                                # 말랐는데 오늘 더 줄 수 없음
    h = s.humidity
    if h is not None and (h > hrng["max"] or h < hrng["min"]):
        lvl = max(lvl, 1)
    if M is not None and s.soil_calibrated is True and M > sr["max"]:
        lvl = max(lvl, 1)                                # 과습
    L = effective_lux(s)
    if is_light_period(s.local_time, p) and L is not None and s.led_pct is not None:
        lr = p["lux_day"]
        if (L < lr["min"] and s.led_pct >= 100) or (L > lr["max"] and s.led_pct <= 0):
            lvl = max(lvl, 1)                            # LED 로 더는 맞출 수 없음
    return STRESS[lvl]


def stress_reasons(s, p):
    """stress_of 의 판단 이유 목록 — 조건은 stress_of 와 같고(정답 라벨은 stress_of 그대로), 이유마다 값을 함께 준다.
    2026-12-04 네이버 서버 사용자 지시 "근거 붙여줘"(식물 상태 알림) — 서버 수집기에만 있던 것을 2026-12-08 r6 교체 때 옮김.
    서버 api alerts.py STRESS_WORDS 가 이 코드로 알림 본문을 만든다.
    항목 = {"code", "level"(STRESS 이름), "value", "limit"(넘은 경계), …}. 가장 높은 level == stress_of(s, p)."""
    trng, hrng = ranges_at(s.local_time, p)
    phase = "day" if is_light_period(s.local_time, p) else "night"
    r = []
    t = None if temp_impossible(s) else s.temperature
    if t is not None:
        if t > trng["max"]:
            r.append({"code": "temp_high", "level": STRESS[3 if t > trng["max"] + FAR_C else 2],
                      "value": t, "limit": trng["max"], "phase": phase})
        elif t < trng["min"]:
            r.append({"code": "temp_low", "level": STRESS[3 if t < trng["min"] - FAR_C else 2],
                      "value": t, "limit": trng["min"], "phase": phase})
    sr = p["soil_moisture"]
    M = s.soil_moisture
    if M is not None and s.soil_calibrated is True and M < sr["min"] and s.irrigations_today >= PUMP_MAX_PER_DAY:
        r.append({"code": "dry_no_water_left", "level": STRESS[2], "value": M, "limit": sr["min"],
                  "irrigations_today": s.irrigations_today})
    h = s.humidity
    if h is not None and h > hrng["max"]:
        r.append({"code": "humidity_high", "level": STRESS[1], "value": h, "limit": hrng["max"], "phase": phase})
    elif h is not None and h < hrng["min"]:
        r.append({"code": "humidity_low", "level": STRESS[1], "value": h, "limit": hrng["min"], "phase": phase})
    if M is not None and s.soil_calibrated is True and M > sr["max"]:
        r.append({"code": "soil_wet", "level": STRESS[1], "value": M, "limit": sr["max"]})
    L = effective_lux(s)
    if phase == "day" and L is not None and s.led_pct is not None:
        lr = p["lux_day"]
        if L < lr["min"] and s.led_pct >= 100:
            r.append({"code": "lux_low_led_max", "level": STRESS[1], "value": L, "limit": lr["min"],
                      "led_pct": s.led_pct})
        elif L > lr["max"] and s.led_pct <= 0:
            r.append({"code": "lux_high_led_off", "level": STRESS[1], "value": L, "limit": lr["max"],
                      "led_pct": s.led_pct})
    return r


def suspect_reasons(s, p):
    r = []
    L = effective_lux(s)                                 # 조도계 하나 고장은 이유가 아니다 (12-03 결정) — 모두 못 쓰면 결측
    if data_stale(s):
        r.append("stale")                                # autoctl: 30 s 넘게 보고 없음
    if s.temperature is None or s.humidity is None:
        r.append("missing_temp_humidity")                # autoctl: 온습도 값 없음
    if is_light_period(s.local_time, p) and L is None:
        r.append("missing_lux")                          # autoctl: 조도 값 없음
    if not s.soil_sensor_ok or s.soil_moisture is None:
        r.append("soil_sensor")                          # autoctl: 토양 값 없음
    if s.temp_flat_30m:
        r.append("stuck_temperature")                    # 확장
    if watering_check_active(s) and s.moisture_change_since_irrigation < WATER_RISE_MIN:
        r.append("no_rise_after_watering")               # 확장
    if s.led_pct is not None and s.led_pct >= LED_HIGH_PCT and L is not None and L < LUX_LOW_UNDER_LED:
        r.append("led_high_lux_low")                     # 확장
    if temp_spike(s):
        r.append("temp_spike")                           # 확장 (FEATURE_VERSION 4, docs/04 §6)
    if temp_humidity_mismatch(s):
        r.append("temp_humidity_mismatch")
    if temp_no_response(s):
        r.append("temp_no_response")
    if temp_impossible(s):
        r.append("temp_impossible")                      # 확장 (r4 C3b)
    return r


def suspect_of(s, p):
    return "true" if suspect_reasons(s, p) else "false"


def heater_of(s, p):
    """히터 방향 (r6, docs/19 §2 v1) — off · down · hold · up. 표의 줄은 features.heater_situation 이 고른다.
    28 ℃ 상한의 이력 · 최소 유지 · 칸 사이 간격 · 에너지 한도는 서버 코드가 맡는다(정답에 넣지 않음)."""
    sit = heater_situation(s, p)
    if sit == "unknown":
        return "hold"                                    # 1 히터 보고 칸 없음
    duty = heater_duty(s)
    if sit in ("unsafe", "night_off", "cap", "overshoot"):
        return "off" if duty > 0 else "hold"             # 2 ~ 5
    if sit == "above":
        return "down" if duty > 0 else "hold"            # 6
    if sit == "below":
        return "hold" if duty >= 100 else "up"           # 7
    return "hold"                                        # 8


def heater_of_r5(s, p):
    """r5 히터 (질문 판 5, docs/12 §2-1 — 켬 · 끔 3 선택지). r5 묶음 재생 점검(scripts/hw_replay.py)만 쓴다."""
    if s.heater_on is None:
        return "hold"                                    # 모름 (보고 칸 없음)
    if s.door_open is True or not temperature_usable_for_heater(s):
        return "off" if s.heater_on else "hold"          # D1 · H2 · H3 — 최소 유지보다 먼저
    if device_hold_active(s.heater_minutes):
        return "hold"
    lo = ranges_at(s.local_time, p)[0]["min"]
    if s.heater_on:
        return "off" if s.temperature >= lo + HEATER_OFF_ABOVE_MIN_C else "hold"
    return "on" if s.temperature < lo else "hold"


def humidifier_of(s, p):
    """가습 (r6, docs/18 §2-4) — r5 안전 줄 · 최소 유지 다음에 목표 기준(0.9.27: 켬 < 목표 − 3, 끔 ≥ 목표)."""
    if s.humidifier_on is None:
        return "hold"
    if (s.door_open is True or not humidity_usable_for_humidifier(s) or s.humidity >= HUMIDITY_TOO_WET
            or humidifier_temp_rise(s)):
        return "off" if s.humidifier_on else "hold"      # D1 · M3 · M4
    if device_hold_active(s.humidifier_minutes):
        return "hold"
    on_below, off_at = humidifier_points(s, p)
    if s.humidifier_on:
        return "off" if s.humidity >= off_at else "hold"
    return "on" if s.humidity < on_below else "hold"


def humidifier_of_r5(s, p):
    """r5 가습 (docs/12 §2-2 — 최저 · 최저 + 5). r5 묶음 재생 점검만 쓴다."""
    if s.humidifier_on is None:
        return "hold"
    if (s.door_open is True or not humidity_usable_for_humidifier(s) or s.humidity >= HUMIDITY_TOO_WET
            or humidifier_temp_rise(s)):
        return "off" if s.humidifier_on else "hold"
    if device_hold_active(s.humidifier_minutes):
        return "hold"
    lo = ranges_at(s.local_time, p)[1]["min"]
    if s.humidifier_on:
        return "off" if s.humidity >= lo + HUMIDIFIER_OFF_ABOVE_MIN else "hold"
    return "on" if s.humidity < lo else "hold"


HARD = {
    "fan_action": (FAN_ACTIONS, fan_action_of),
    "light_action": (LIGHT_ACTIONS, light_action_of),
    "irrigate_now": (["false", "true"], irrigate_of),
    "plant_stress": (STRESS, stress_of),
    "data_suspect": (["false", "true"], suspect_of),
    "heater_action": (HEATER_ACTIONS, heater_of),
    "humidifier_action": (DEVICE_ACTIONS, humidifier_of),
}


# ───────────────────────────────────────── 부드러운 정답
def soft_label(name, s, p):
    opts, fn = HARD[name]
    base = fn(s, p)
    others = set()
    for field, delta in PERTURB.get(name, {}).items():
        v = getattr(s, field)
        if v is None:
            continue
        for d in (-delta, delta):
            lab = fn(replace(s, **{field: v + d}), p)
            if lab != base:
                others.add(lab)
    probs = {o: 0.0 for o in opts}
    if not others:
        probs[base] = 1.0
        return probs
    probs[base] = SOFT_P
    for o in others:
        probs[o] += (1.0 - SOFT_P) / len(others)
    return probs


def label(s, profile, questions):
    """질문 정의의 모든 질문에 대한 gold. 교사 선택지와 질문 선택지가 다르면 오류(정의가 바뀐 것)."""
    gold = {}
    for name, q in questions.items():
        if name not in HARD:
            raise KeyError("질문 %r 의 교사 함수가 없다 (labeler.HARD 에 추가)" % name)
        probs = soft_label(name, s, profile)
        if sorted(probs) != sorted(options_of(q)):
            raise ValueError("%s: 교사 선택지 %s ≠ 질문 선택지 %s" % (name, sorted(probs), sorted(options_of(q))))
        gold[name] = {"probabilities": probs}
    return gold


def argmax(probs):
    return max(probs.items(), key=lambda kv: kv[1])[0]


def fan_target(s, action):
    """모델 답(fan_action) → 보낼 fan1 값 (제어기가 쓴다)."""
    idx = nearest_step(s.fan_pct)
    if action == "off":
        return 0
    if action == "up":
        return FAN_STEPS[min(idx + 1, len(FAN_STEPS) - 1)]
    if action == "down":
        return FAN_STEPS[max(idx - 1, 0)]
    return FAN_STEPS[idx]
