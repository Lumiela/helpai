# -*- coding: utf-8 -*-
"""
숫자 → 판정 문장(state).  기준 = 서버 api 의 autoctl 규칙 (docs/05).

Laya 는 산수·비교에 약하고 문맥이 짧다(typed-decisions 판 1024 토큰). 그래서 autoctl 이 쓰는 비교
(범위 안/밖, 최고 − 1 °C·최고 − 5 %p, 하루 4회·60 분 대기, 30 s 보고 끊김)를 여기서 모두 끝내고,
모델에는 "above max 30.0 by 1.2" 같은 **짧은 영어 판정 문장**만 넘긴다.

  · 학습(synth·replay)과 추론(젯슨 제어기)이 **반드시 이 모듈 하나**로 state 를 만든다.
    문장 하나라도 바뀌면 FEATURE_VERSION 을 올린다 → 묶음 manifest 의 feature_version 과 달라져 모델이 shadow 로 내려간다.
  · 장치에서 온 문자열은 절대 넣지 않는다(입력 문구로 점수를 조종할 수 있다). 숫자 → 이 코드가 만든 문장만.
"""
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Optional

from .profile import is_light_period, ranges_at

FEATURE_VERSION = 7                 # 7: 목표 · 허용폭 위치 · 제습 상태 · 습도 하한 · 히터 PWM(sp · 10 분 예측) · 순환팬 (r6, docs/18 §3 · docs/19 §4)
                                    # 6: 히터 · 가습 · 문 열림 문장 (r5, docs/12 §3)
                                    # 5: 개별 센서 상태(조도계 오류값·응답 없음·멈춤, 온습도계 응답 수)·불가능한 온도 (r4, docs/04 §7)
                                    # 4: 규칙 밖 온도 이상 3 가지 문장 (docs/04 §6) · 3: 자정을 넘는 재급수 대기

# ── autoctl.py 상수 (backend 28aed59) ──
FAN_STEPS = (0, 33, 66, 100)
FAN_NAMES = ("off", "low", "mid", "high")
TEMP_BAND = 1.0                 # 최고 − 1 °C 이하로 내려와야 한 단계 내림
HUM_BAND = 5.0                  # 최고 − 5 %p
PUMP_WAIT_MIN = 60.0            # 재급수 대기
PUMP_MAX_PER_DAY = 4
PUMP_PULSE_S = 5
LED_STEP = 10
STALE_S = 30.0                  # 보고가 이보다 오래되면 "센서 점검 필요"
SOIL_DEFAULT_AIR = 22520        # 토양 센서 공장 기본 보정값
SOIL_DEFAULT_WATER = 11100

# ── 결정 모델 확장 판단 (autoctl 에 없음, labeler 와 공유) ──
WATER_SOAK_MIN = 5.0            # 급수 후 이 시간이 지나야 수분 변화를 본다
WATER_CHECK_MIN = 30.0          # 급수 후 이 시간까지의 수분 변화를 본다
WATER_RISE_MIN = 1.0            # 급수했는데 이보다 덜 오르면 이상
LED_HIGH_PCT = 80
LUX_LOW_UNDER_LED = 1000.0      # LED ≥ 80 % 인데 조도가 이보다 낮으면 조도계가 조명 아래에 없거나 고장
FAR_C = 3.0                     # 온도가 범위 밖으로 이만큼 넘으면 심각
FLAT_EPS = 0.05                 # 30 분 창에서 (최대 − 최소) 가 이보다 작으면 '멈춤'
FLAT_MIN_POINTS = 10

# ── 규칙 밖 온도 이상 (FEATURE_VERSION 4, docs/04 §6 — 실데이터 B·C 자연 변동으로 정함, scripts/c1_candidates.py) ──
SPIKE_C = 4.0                   # 지금 온도와 앞 4~18 분 중앙값의 차 (자연 최대 2.6 °C)
SPIKE_FROM_MIN, SPIKE_TO_MIN, SPIKE_MIN_POINTS = 4, 18, 10
MISMATCH_MIN = 60               # 이 창에서 온도가 MISMATCH_TEMP_C 이상 변했는데
MISMATCH_TEMP_C = 3.0
MISMATCH_HUM_PCT = 1.0          # 상대습도가 반대쪽으로 이보다 더 움직이지 않으면 '반응 없음'
MISMATCH_LONG_MIN = 120         # 또는 이 창에서 MISMATCH_LONG_TEMP_C 이상 (느린 틀어짐 — 60 분 기준만으로는 62/108,
MISMATCH_LONG_TEMP_C = 4.5      #   둘 중 하나면 97/108, 실데이터 헛경보는 그대로 4·0 분. 11-29 결정, docs/04 §6-6)
NO_RESP_LED_PCT, NO_RESP_FAN_PCT = 50.0, 30.0   # 이만큼 바뀌면 온도가 5 분 안에 움직였다 (실데이터 67 건 모두)
NO_RESP_SETTLE_MIN, NO_RESP_LOOK_MIN = 10, 30   # 변화 뒤 10 분부터 30 분 전 변화까지 본다
NO_RESP_SPAN_MIN = 2            # 변화는 2 분 폭으로 본다 (서버 1 분 평균은 한 번의 변화를 두 분에 나눈다)
NO_RESP_BEFORE_MIN = 5          # 변화 전 수준 = 그 앞 5 분의 중앙값 (1 분짜리 깜빡임은 변화로 보지 않는다 — B 11-08 03:00)
CONTEXT_MIN = 121               # 위 판단에 필요한 이력 길이 (replay·collector)

# ── 개별 센서 (FEATURE_VERSION 5, r4 C3c · docs/04 §7) ──
LUX_ERROR_MIN = 54000.0         # BH1750 읽기 실패(버스에서 0xFFFF) = 65535 / 1.2 = 54,612.5 lux. 펌웨어가 걸러내지 않는다
LUX_STUCK_MIN_LUX = 1.0         # 조도계 '멈춤'은 30 분 같은 값이면서 이 값 이상이고 (어둠의 0 은 멈춤이 아니다)
LUX_STUCK_LED_PCT = 10.0        # 그 사이 LED 가 이만큼 바뀌었거나
LUX_STUCK_OTHER_LUX = 300.0     # 다른 조도계가 이만큼 넘게 변했을 때만 (LED 0 · 바깥 빛 일정이면 정상도 같은 값 — 11-04 ~ 10 실데이터)
LUX_WORD = {"no_response": "not responding", "error_value": "error value", "stuck": "stuck"}
# ── 물리적으로 불가능한 온도 (r4 C3b) — SHT45 오류값(원시 0 → −45 °C, 0xFFFF → 130 °C) 등. 큐브 실측 최저·최고는 약 15 · 41 °C
TEMP_IMPOSSIBLE_LOW, TEMP_IMPOSSIBLE_HIGH = -10.0, 60.0

# ── 히터 · 가습 (FEATURE_VERSION 6, r5 · docs/12 §1 가정 P1 — 서버 규칙이 정해지면 같은 숫자로) ──
HEATER_OFF_ABOVE_MIN_C = 1.0        # 켬: 온도 < 그때 최저, 끔: 온도 ≥ 최저 + 1 ℃
HUMIDIFIER_OFF_ABOVE_MIN = 5.0      # 켬: 습도 < 최저, 끔: 습도 ≥ 최저 + 5 %p
DEVICE_MIN_HOLD_MIN = 3.0           # 켬 · 끔 뒤 최소 유지
HUMIDITY_TOO_WET = 85.0             # M3 — 이 이상이면 가습 끔 (펌웨어도 끈다)
HUMIDIFIER_STOP_TEMP_RISE_C = 2.5   # M4 — 60 분 온도 상승이 이보다 크면 가습 끔 (온습도 불일치 60 분 3 ℃ 헛경보 막기)

# ── 목표 추종 · 제습 데움 · 습도 하한 (FEATURE_VERSION 7, r6 · docs/18 §2 — api 0.9.25 ~ 0.9.29 autoctl.py 그대로) ──
TARGET_TEMP_BAND = 1.0              # AUTO_TARGET_TEMP_BAND ℃
TARGET_HUM_BAND = 3.0               # AUTO_TARGET_HUM_BAND %p
TARGET_LUX_BAND = 0.15              # AUTO_TARGET_LUX_BAND (목표의 ±15 %)
FAN_FLOOR_IDX = 1                   # 0.9.29 습도 > 최대면 배기팬 FAN_STEPS[1] = 33 % 아래로 안 둠
HEATER_DRY_ON_ABOVE_MIN = 2.0       # 0.9.25 제습 상태: 켬 < 최저 + 2 ℃
HEATER_DRY_OFF_ABOVE_MIN = 3.0      #                  끔 ≥ 최저 + 3 ℃ (≤ 최대 − 1)
HEATER_DRY_EXIT_BELOW_MAX = 3.0     # 습도 > 최대 → 제습 상태, 습도 ≤ 최대 − 3 %p → 나옴
HEATER_TEMP_CAP = 28.0              # HEATER_TEMP_CAP — 이 온도 이상이면 히터 끔, 목표 sp 는 상한 − 1 까지
# ── 히터 PWM 방향 (docs/19 §2 v1 — '방향 문턱', 바꾸면 v2 · 다시 학습) ──
HEATER_HOLD_BAND = 0.3              # 예측 온도가 sp ± 0.3 안이면 유지
HEATER_OFF_MARGIN = 1.0             # 온도 ≥ sp + 1.0 이면 끔
HEATER_FORECAST_MIN = 10            # 예측 창 (분): p = T + (T − 10 분 전 T)
SP_MODES = ("base", "dry", "target")
SP_WORD = {"base": "min + 1", "dry": "dry-heat", "target": "target"}


@dataclass
class Snapshot:
    """큐브 한 대의 한 시점 (autoctl 이 보는 값 + 이력 맥락). 학습과 추론이 같은 형태로 만든다."""
    local_time: datetime                        # KST, tz 없음
    temperature: Optional[float] = None         # °C
    humidity: Optional[float] = None            # %
    lux: Optional[float] = None
    soil_moisture: Optional[float] = None       # % (moisture_pct)
    soil_calibrated: Optional[bool] = True      # status air·water 가 공장 기본값이 아니면 True, 모르면 None
    soil_sensor_ok: bool = True                 # ads1115_ok
    led_pct: Optional[int] = None               # led1 보고값
    fan_pct: Optional[int] = None               # fan1 보고값
    pump_on: bool = False
    irrigations_today: int = 0                  # KST 날짜 기준
    minutes_since_irrigation: Optional[float] = None    # 마지막 급수 뒤 분. 오늘 급수 없고 어제 것도 60 분 넘었으면 None (minutes_since_pulse)
    moisture_change_since_irrigation: Optional[float] = None   # %p
    temp_trend_30m: Optional[float] = None
    humidity_trend_30m: Optional[float] = None
    temp_flat_30m: bool = False                 # 30 분간 온도와 습도가 함께 전혀 안 변함(온습도 센서 멈춤 의심, sensor_stuck)
    max_data_age_s: Optional[float] = None      # 마지막 보고 이후 초
    temp_jump_vs_median: Optional[float] = None     # 지금 온도 − 앞 4~18 분 중앙값 (temp_context)
    temp_change_60m: Optional[float] = None         # 지금 − 60 분 전
    humidity_change_60m: Optional[float] = None
    temp_change_120m: Optional[float] = None        # 지금 − 120 분 전
    humidity_change_120m: Optional[float] = None
    temp_no_response_min: Optional[int] = None      # LED·팬이 크게 바뀐 뒤 온도가 안 움직인 분 (아니면 None)
    # FEATURE_VERSION 5 — 개별 센서. None = 모름(옛 기록·옛 펌웨어) → 펌웨어 평균값만 쓴다
    lux_sensors: Optional[list] = None              # [lux_1, lux_2, …] 지금 값. 칸이 None 이면 그 센서 응답 없음
    lux_sensors_stuck: Optional[list] = None        # 같은 순서 — 30 분 같은 값(≥ 1 lux)
    sht_count: Optional[int] = None                 # 응답한 온습도계 수 (sht45_count)
    sht_expected: Optional[int] = None              # 달린 온습도계 수 (temp_N 칸 수)
    # FEATURE_VERSION 6 — 히터 · 가습 · 문 (r5). None = 모름(보고 칸 없음 · 옛 기록) → 히터 · 가습 답은 hold
    heater_on: Optional[bool] = None
    heater_minutes: Optional[float] = None          # 마지막 켬 · 끔 뒤 분. 모르면 None (최소 유지는 지난 것으로 본다)
    humidifier_on: Optional[bool] = None
    humidifier_minutes: Optional[float] = None
    door_open: Optional[bool] = None                # None = 문 센서 없음 (닫힘으로 본다)
    # FEATURE_VERSION 7 — 목표 추종 · 제습 · 히터 PWM · 순환팬 (r6, docs/18 §3 · docs/19 §4). None = 모름
    target_temp: Optional[float] = None             # 서버 /auto target.values (없으면 작물표 target → 중간값, autoctl.target_of)
    target_humidity: Optional[float] = None
    target_lux: Optional[float] = None
    target_temp_on: Optional[bool] = None           # 서버 스위치 AUTO_TARGET_* (None → 켬, 서버 기본 1)
    target_humidity_on: Optional[bool] = None
    target_lux_on: Optional[bool] = None
    target_temp_band: Optional[float] = None        # None → TARGET_*_BAND
    target_humidity_band: Optional[float] = None
    target_lux_band: Optional[float] = None
    dry_mode: Optional[bool] = None                 # 서버 heater.dry (이력이 있는 값). None → '습도 > 최대' 로 어림
    heater_pct: Optional[float] = None              # 히터 출력 duty 0 ~ 100 %. None 이면 heater_on 으로 0 · 100
    temp_change_10m: Optional[float] = None         # 지금 − 10 분 전 온도 (서버 heater.d10). None → 0
    heater_sp: Optional[float] = None               # 서버 heater.sp · sp_mode (0.9.30~). None → 규칙으로 계산
    heater_sp_mode: Optional[str] = None
    heater_night_off: Optional[bool] = None         # 서버 HEATER_NIGHT=0 (None → 밤에도 제어, 서버 기본)
    circ_on: Optional[bool] = None                  # 내부 순환팬 (입력만, docs/18 §2-5). None = 보고 없음
    circ_minutes: Optional[float] = None

    def to_dict(self):
        d = asdict(self)
        d["local_time"] = self.local_time.isoformat(timespec="minutes")
        return d

    @classmethod
    def from_dict(cls, d):
        d = dict(d)
        d["local_time"] = datetime.fromisoformat(d["local_time"])
        return cls(**d)


def soil_calibrated_from_status(air, water):
    """autoctl.soil_calibrated 와 같음: True 보정됨 · False 공장 기본값 · None 모름."""
    if air is None or water is None:
        return None
    return not (float(air) == SOIL_DEFAULT_AIR and float(water) == SOIL_DEFAULT_WATER)


def nearest_step(v):
    """autoctl.nearest_step — 보고된 팬 값에 가장 가까운 단계 번호. 값이 없으면 0."""
    if v is None:
        return 0
    return min(range(len(FAN_STEPS)), key=lambda i: abs(FAN_STEPS[i] - float(v)))


def minutes_since_pulse(now, last_pulse, count_today):
    """마지막 급수 뒤 분 — autoctl 처럼 자정을 넘어 대기를 센다.
    오늘 급수가 있으면 그대로, 없으면 어제 마지막 급수가 60 분(재급수 대기) 안일 때만 남긴다(그 밖엔 None)."""
    if last_pulse is None:
        return None
    m = (now - last_pulse).total_seconds() / 60.0
    if count_today > 0 or m < PUMP_WAIT_MIN:
        return m
    return None


def watering_check_active(s):
    m = s.minutes_since_irrigation
    return (s.moisture_change_since_irrigation is not None and m is not None
            and WATER_SOAK_MIN <= m <= WATER_CHECK_MIN)


def data_stale(s):
    return s.max_data_age_s is not None and s.max_data_age_s > STALE_S


def window_flat(values):
    """30 분 창의 값들이 '전혀 안 변함'인가. 값이 FLAT_MIN_POINTS 개 미만이면 판단하지 않는다(False)."""
    xs = [v for v in values if v is not None]
    return len(xs) >= FLAT_MIN_POINTS and (max(xs) - min(xs)) < FLAT_EPS


def sensor_stuck(temps, hums):
    """온습도 센서 멈춤 — 온도와 습도가 같은 30 분 창에서 **함께** 안 변할 때만 (2026-11-29, docs/06 §5-4).
    온도는 0.1 °C 단위라 조용한 방에서 30 분 같은 값이 흔하다(실데이터 하루의 32 % 가 온도만 고정).
    CUBE001 의 온도·습도는 같은 칩(SHT45)이라 진짜 멈춤이면 둘이 같이 굳는다. 대가: 온도만 굳는 고장은 못 잡는다."""
    return window_flat(temps) and window_flat(hums)


def temp_context(points):
    """규칙 밖 온도 이상에 쓰는 이력 값 (docs/04 §6). replay·collector 가 같이 쓴다.
    points: {분 전(int, 0 = 지금): (온도, 습도, LED %, 팬 %)} — 1 분 간격, 빈 분·None 값은 그냥 없다고 본다.
    → temp_jump_vs_median · temp_change_60m · humidity_change_60m · temp_change_120m · humidity_change_120m ·
      temp_no_response_min (못 구하면 None)."""
    def val(k, i):
        p = points.get(k)
        return None if p is None else p[i]

    out = {"temp_jump_vs_median": None, "temp_change_60m": None, "humidity_change_60m": None,
           "temp_change_120m": None, "humidity_change_120m": None, "temp_no_response_min": None}
    t0 = val(0, 0)
    prev = [x for x in (val(k, 0) for k in range(SPIKE_FROM_MIN, SPIKE_TO_MIN + 1)) if x is not None]
    if t0 is not None and len(prev) >= SPIKE_MIN_POINTS:
        prev.sort()
        n = len(prev)
        med = prev[n // 2] if n % 2 else (prev[n // 2 - 1] + prev[n // 2]) / 2.0
        out["temp_jump_vs_median"] = round(t0 - med, 2)
    h0 = val(0, 1)
    for w, kt, kh in ((MISMATCH_MIN, "temp_change_60m", "humidity_change_60m"),
                      (MISMATCH_LONG_MIN, "temp_change_120m", "humidity_change_120m")):
        tw, hw = val(w, 0), val(w, 1)
        if None not in (t0, h0, tw, hw):
            out[kt], out[kh] = round(t0 - tw, 2), round(h0 - hw, 2)

    def median_of(ks, i, need):
        xs = sorted(x for x in (val(k, i) for k in ks) if x is not None)
        return xs[len(xs) // 2] if len(xs) >= need else None

    for k in range(NO_RESP_SETTLE_MIN, NO_RESP_LOOK_MIN + 1):          # 가장 최근의 큰 변화(10 분 넘게 전) 하나만 본다
        if points.get(k) is None:
            continue
        big = False
        for i, th in ((2, NO_RESP_LED_PCT), (3, NO_RESP_FAN_PCT)):
            after = median_of(range(0, k + 1), i, NO_RESP_SETTLE_MIN)    # 변화 뒤 수준: 지금 ~ k 분 전
            before = median_of(range(k + NO_RESP_SPAN_MIN, k + NO_RESP_SPAN_MIN + NO_RESP_BEFORE_MIN), i, 3)  # 그 앞 5 분
            at_k = val(k, i)                                            # k 분 전에 이미 새 수준이어야 '10 분 넘게 전 변화'
            big = big or (after is not None and before is not None and at_k is not None
                          and abs(at_k - after) < th / 2 and abs(after - before) >= th)
        if big:
            seg = [x for x in (val(j, 0) for j in range(0, k + 1)) if x is not None]
            if len(seg) >= NO_RESP_SETTLE_MIN and max(seg) - min(seg) < FLAT_EPS:
                out["temp_no_response_min"] = k
            break
    return out


def lux_sensor_states(s):
    """조도계마다 ok · no_response · error_value · stuck. 개별 값을 모르면 []."""
    if not s.lux_sensors:
        return []
    stuck = list(s.lux_sensors_stuck or [])
    out = []
    for i, v in enumerate(s.lux_sensors):
        if v is None:
            out.append("no_response")
        elif v >= LUX_ERROR_MIN:
            out.append("error_value")
        elif i < len(stuck) and stuck[i]:
            out.append("stuck")
        else:
            out.append("ok")
    return out


def lux_stuck(window_values, led_window=(), other_windows=()):
    """조도계 멈춤 — 30 분 창(1 분 값)이 전혀 안 변하고 값 ≥ 1 lux 인데, 그 사이 LED 가 10 %p 넘게 바뀌었거나
    다른 조도계가 300 lux 넘게 변함 (DB_ANOMALY_1127-1203 §6 규칙 2). 빛이 실제로 바뀌었는데 이 센서만 그대로라는 뜻."""
    xs = [x for x in window_values if x is not None]
    if not (window_flat(xs) and xs[-1] >= LUX_STUCK_MIN_LUX):
        return False
    rng = lambda w: (max(w) - min(w)) if w else 0.0
    led = [x for x in led_window if x is not None]
    others = [[x for x in w if x is not None and x < LUX_ERROR_MIN] for w in other_windows]
    return rng(led) >= LUX_STUCK_LED_PCT or any(rng(w) > LUX_STUCK_OTHER_LUX for w in others)


def effective_lux(s):
    """판단에 쓰는 조도 — 쓸 수 있는 조도계만 (12-03 결정, docs/07 r4 정할 것 2).
    모두 정상이거나 개별 값을 모르면 펌웨어 lux 그대로(autoctl 과 같은 값). 쓸 수 있는 센서가 없으면 None."""
    st = lux_sensor_states(s)
    if not st or all(x == "ok" for x in st):
        return s.lux
    vals = [v for v, x in zip(s.lux_sensors, st) if x == "ok"]
    return round(sum(vals) / len(vals), 1) if vals else None


def temp_impossible(s):
    return s.temperature is not None and not (TEMP_IMPOSSIBLE_LOW <= s.temperature <= TEMP_IMPOSSIBLE_HIGH)


def temp_spike(s):
    return s.temp_jump_vs_median is not None and abs(s.temp_jump_vs_median) >= SPIKE_C


def _no_humidity_response(dT, dH, need_c):
    if dT is None or dH is None or abs(dT) < need_c:
        return False
    return dH * (1 if dT > 0 else -1) >= -MISMATCH_HUM_PCT


def mismatch_window(s):
    """온습도 불일치가 걸린 창(60 또는 120 분, 60 분 먼저). 안 걸리면 None."""
    if _no_humidity_response(s.temp_change_60m, s.humidity_change_60m, MISMATCH_TEMP_C):
        return MISMATCH_MIN
    if _no_humidity_response(s.temp_change_120m, s.humidity_change_120m, MISMATCH_LONG_TEMP_C):
        return MISMATCH_LONG_MIN
    return None


def temp_humidity_mismatch(s):
    """온도가 60 분에 3 °C 또는 120 분에 4.5 °C 이상 변했는데 상대습도가 반대쪽으로 1 %p 넘게 안 움직임
    (데워지면 상대습도는 내려간다)."""
    return mismatch_window(s) is not None


def temp_no_response(s):
    return s.temp_no_response_min is not None


def temp_humidity_suspect(s):
    """온도·습도 값을 믿을 수 없는가 — 팬 정답을 hold 로 (docs/04 §6-2). 값이 없는 경우는 autoctl 도 hold."""
    return (data_stale(s) or s.temp_flat_30m or temp_spike(s) or temp_humidity_mismatch(s) or temp_no_response(s)
            or temp_impossible(s))


def device_hold_active(minutes):
    """켬 · 끔 뒤 최소 유지 시간 안인가. 모르면(None) 지난 것으로 본다."""
    return minutes is not None and minutes < DEVICE_MIN_HOLD_MIN


def temperature_usable_for_heater(s):
    """히터 판단에 온도를 쓸 수 있는가 — 보고 끊김 · 값 없음 · 불가능 · 온습도 의심(멈춤 · 튐 · 불일치 · 무반응)이면 못 씀."""
    return s.temperature is not None and not temp_humidity_suspect(s)


def humidity_usable_for_humidifier(s):
    """가습 판단에 습도를 쓸 수 있는가 — 보고 끊김 · 값 없음 · 온습도 멈춤이면 못 씀 (온도만의 이상은 상관없다)."""
    return s.humidity is not None and not data_stale(s) and not s.temp_flat_30m


def humidifier_temp_rise(s):
    """M4: 60 분 온도 상승이 2.5 ℃ 넘음."""
    return s.temp_change_60m is not None and s.temp_change_60m > HUMIDIFIER_STOP_TEMP_RISE_C


# ───────────────────────────────────────── 목표 추종 · 제습 · 히터 PWM (FEATURE_VERSION 7)
_TARGET_DEFAULT_BAND = {"temp": TARGET_TEMP_BAND, "humidity": TARGET_HUM_BAND, "lux": TARGET_LUX_BAND}


def _range_of(s, p, item):
    if item == "lux":
        return p["lux_day"]
    trng, hrng = ranges_at(s.local_time, p)
    return trng if item == "temp" else hrng


def target_on(s, item):
    """목표 추종 스위치 (temp · humidity · lux). 모르면 켬 — 서버 기본(AUTO_TARGET_* = 1)."""
    v = getattr(s, "target_%s_on" % item)
    return True if v is None else bool(v)


def target_band(s, item):
    v = getattr(s, "target_%s_band" % item)
    return _TARGET_DEFAULT_BAND[item] if v is None else float(v)


def target_value(s, p, item):
    """그때 범위의 목표값 — 서버가 알려 준 값, 없으면 작물표 target(범위 안일 때), 그것도 없으면 중간값 (autoctl.target_of)."""
    v = getattr(s, "target_%s" % item)
    if v is not None:
        return float(v)
    rng = _range_of(s, p, item)
    t = rng.get("target")
    if isinstance(t, (int, float)) and not isinstance(t, bool) and rng["min"] <= t <= rng["max"]:
        return float(t)
    return (rng["min"] + rng["max"]) / 2.0


def in_range(x, rng):
    return x is not None and rng["min"] <= x <= rng["max"]


def dry_mode(s, p):
    """제습 데움 상태 (0.9.25). 서버 값(이력 있음)이 있으면 그 값, 없으면 '습도 > 최대' 로 어림 (docs/18 §2-3)."""
    if s.dry_mode is not None:
        return bool(s.dry_mode)
    return s.humidity is not None and s.humidity > ranges_at(s.local_time, p)[1]["max"]


def fan_floor_active(s, p):
    """0.9.29 습도 하한 — 습도 > 그때 최대면 배기팬 33 % 아래로 두지 않는다."""
    return s.humidity is not None and s.humidity > ranges_at(s.local_time, p)[1]["max"]


def heater_setpoint(s, p):
    """히터 기준 온도 sp 와 기준 이름 (docs/19 §1 = 0.9.29 `_heater` 의 끄는 점). 서버가 알려 주면 그 값."""
    if s.heater_sp is not None and s.heater_sp_mode in SP_MODES:
        return round(float(s.heater_sp), 2), s.heater_sp_mode
    trng = ranges_at(s.local_time, p)[0]
    lo = trng["min"]
    if dry_mode(s, p):
        sp, mode = min(lo + HEATER_DRY_OFF_ABOVE_MIN, trng["max"] - 1.0), "dry"
    else:
        sp, mode = lo + HEATER_OFF_ABOVE_MIN_C, "base"
    if target_on(s, "temp"):
        tt = min(target_value(s, p, "temp"), HEATER_TEMP_CAP - 1.0)
        if tt > sp:                                    # autoctl: 기본 · 제습보다 높을 때만 목표 기준
            sp, mode = tt, "target"
    return round(sp, 2), mode


def heater_duty(s):
    """히터 출력 % — 보고 값(0 ~ 100), 없으면 켬 · 끔(옛 기록)을 100 · 0 으로. 보고 칸이 없으면 None."""
    if s.heater_pct is not None:
        return max(0.0, min(100.0, float(s.heater_pct)))
    if s.heater_on is not None:
        return 100.0 if s.heater_on else 0.0
    return None


def _r2(x):
    return round(x + 0.0, 2)


def heater_situation(s, p):
    """docs/19 §2 표의 줄 → unknown · unsafe · night_off · cap · overshoot · above · below · within.
    비교는 소수 둘째 자리로 반올림한 값끼리, 경계값은 유지 쪽 (서버와 같게)."""
    if heater_duty(s) is None:
        return "unknown"
    if s.door_open is True or not temperature_usable_for_heater(s):
        return "unsafe"
    if s.heater_night_off and not is_light_period(s.local_time, p):
        return "night_off"
    sp, _ = heater_setpoint(s, p)
    T = s.temperature
    if _r2(T) >= _r2(HEATER_TEMP_CAP):
        return "cap"
    if _r2(T) >= _r2(sp + HEATER_OFF_MARGIN):
        return "overshoot"
    fc = heater_forecast(s)
    if _r2(fc) > _r2(sp + HEATER_HOLD_BAND):
        return "above"
    if _r2(fc) < _r2(sp - HEATER_HOLD_BAND):
        return "below"
    return "within"


def heater_forecast(s):
    """10 분 뒤 어림 온도 p = T + d10 (d10 을 못 구하면 0)."""
    return s.temperature + (s.temp_change_10m or 0.0)


def humidifier_points(s, p):
    """가습 (켜는 점, 끄는 점) — 목표 추종(0.9.27)이 켜져 있으면 목표 기준, 아니면 최저 · 최저 + 5 (autoctl._humid)."""
    lo = ranges_at(s.local_time, p)[1]["min"]
    if target_on(s, "humidity"):
        ht = target_value(s, p, "humidity")
        off_at = max(ht, lo + 1.0)
        return min(max(lo, ht - target_band(s, "humidity")), off_at - 1.0), off_at
    return lo, lo + HUMIDIFIER_OFF_ABOVE_MIN


def _f(x):
    return "%.1f" % x


def _trend(x, unit, fast):
    if x is None:
        return "trend unknown"
    if abs(x) < 0.2 * fast:
        return "flat over 30 min"
    word = "rising" if x > 0 else "falling"
    speed = " fast" if abs(x) >= fast else ""
    return "%s%s (%+.1f %s in 30 min)" % (word, speed, x, unit)


def _range_sentence(v, rng, band, unit, low_band=None):
    """범위 안/밖 + autoctl 의 '최고 − 폭' (목표 추종을 끈 항목만) · '최저 + 폭' 기준을 문장으로."""
    lo, hi = rng["min"], rng["max"]
    if v < lo:
        return "below min %s by %s" % (_f(lo), _f(lo - v))
    if v > hi:
        return "above max %s by %s" % (_f(hi), _f(v - hi))
    out = "within %s to %s" % (_f(lo), _f(hi))
    if low_band is not None and v < lo + low_band:
        out += ", close to min (within %s%s)" % (_f(low_band), unit)
    if band is not None and v > hi - band:
        out += ", close to max (within %s%s)" % (_f(band), unit)
    return out


def _target_clause(v, tgt, band, unit):
    """목표 ± 허용폭 안에서의 위치 (fan 규칙 6 ~ 9 · 가습 · LED 가 쓰는 비교)."""
    if v < tgt - band:
        pos = "below band (under %s)" % _f(tgt - band)
    elif v > tgt + band:
        pos = "above band (over %s)" % _f(tgt + band)
    elif v <= tgt:
        pos = "within band, at or below target"
    else:
        pos = "within band, above target"
    return "target %s +/- %s%s: %s" % (_f(tgt), _f(band), unit, pos)


def _time(s, p):
    pp = p["photoperiod"]
    hhmm = s.local_time.strftime("%H:%M")
    if is_light_period(s.local_time, p):
        return "%s, daytime (light period %s to %s)" % (hhmm, pp["on"], pp["off"])
    return "%s, night (light period %s to %s): lights must be off" % (hhmm, pp["on"], pp["off"])


def _sht_note(s):
    if s.sht_expected and s.sht_count is not None and s.sht_count < s.sht_expected:
        return "; %d of %d temperature sensors responding" % (s.sht_count, s.sht_expected)
    return ""


def _temperature(s, p):
    if s.temperature is None:
        return "missing (no valid reading)" + _sht_note(s)
    if temp_impossible(s):
        return "%s C; physically implausible value (sensor error)%s" % (_f(s.temperature), _sht_note(s))
    trng, _ = ranges_at(s.local_time, p)
    t_on = target_on(s, "temp")
    out = "%s C; %s" % (_f(s.temperature), _range_sentence(s.temperature, trng, None if t_on else TEMP_BAND, " C",
                                                           low_band=TEMP_BAND))
    if t_on and in_range(s.temperature, trng):
        out += "; " + _target_clause(s.temperature, target_value(s, p, "temp"), target_band(s, "temp"), "")
    out += "; " + _trend(s.temp_trend_30m, "C", 1.5)
    if s.temp_flat_30m:
        out += "; value has not changed at all for 30 min"
    if temp_spike(s):                                   # 판정 문장만 — 기준 밖이면 아무것도 붙이지 않는다
        out += "; sudden jump %+.1f C from the last 15 min median" % s.temp_jump_vs_median
    w = mismatch_window(s)
    if w is not None:
        dT, dH = ((s.temp_change_60m, s.humidity_change_60m) if w == MISMATCH_MIN
                  else (s.temp_change_120m, s.humidity_change_120m))
        out += "; changed %+.1f C in %d min but humidity did not respond (%+.1f %%)" % (dT, w, dH)
    if temp_no_response(s):
        out += "; LED or fan changed %d min ago but temperature has not moved" % s.temp_no_response_min
    return out + _sht_note(s)


def _humidity(s, p):
    if s.humidity is None:
        return "missing (no valid reading)"
    _, hrng = ranges_at(s.local_time, p)
    h_on = target_on(s, "humidity")
    out = "%s %%; %s" % (_f(s.humidity), _range_sentence(s.humidity, hrng, None if h_on else HUM_BAND, " %"))
    if h_on and in_range(s.humidity, hrng):
        out += "; " + _target_clause(s.humidity, target_value(s, p, "humidity"), target_band(s, "humidity"), "")
    out += "; " + _trend(s.humidity_trend_30m, "%", 8.0)
    if dry_mode(s, p):
        out += "; dry-heat mode ON (exits at or below %s)" % _f(hrng["max"] - HEATER_DRY_EXIT_BELOW_MAX)
    return out


def _lux_note(s):
    st = lux_sensor_states(s)
    bad = ["%d %s" % (i + 1, LUX_WORD[x]) for i, x in enumerate(st) if x != "ok"]
    if not bad:
        return ""
    if len(bad) == len(st):
        return " (all %d lux sensors failed: %s)" % (len(st), ", ".join(bad))
    return "; lux sensor %s ignored, using the other %s" % (
        ", ".join(bad), "sensor" if len(st) - len(bad) == 1 else "%d sensors" % (len(st) - len(bad)))


def _light(s, p):
    lr = p["lux_day"]
    note = _lux_note(s)
    if s.led_pct is None:
        led = "LED unknown"
    elif s.led_pct >= 100:
        led = "LED 100 % (already at max)"
    elif s.led_pct <= 0:
        led = "LED 0 % (off)"
    else:
        led = "LED %d %%" % s.led_pct
    if not is_light_period(s.local_time, p):
        return "%s; lux target not used at night%s" % (led, note)
    L = effective_lux(s)
    if L is None:
        return "%s; lux missing%s" % (led, note)
    if L < lr["min"]:
        word = "below min %d" % lr["min"]
    elif L > lr["max"]:
        word = "above max %d" % lr["max"]
    else:
        word = "within %d to %d" % (lr["min"], lr["max"])
        if target_on(s, "lux"):
            lt, b = target_value(s, p, "lux"), target_band(s, "lux")
            lo_t, hi_t = lt * (1 - b), lt * (1 + b)
            pos = ("below band" if L < lo_t else "above band" if L > hi_t else "within band")
            word += "; target %d (+/-%d %%: %d-%d): %s" % (round(lt), round(b * 100), round(lo_t), round(hi_t), pos)
    return "%s; %d lux, %s%s" % (led, round(L), word, note)


def _soil(s, p):
    sr = p["soil_moisture"]
    if not s.soil_sensor_ok:
        return "sensor error (no valid reading)"
    if s.soil_moisture is None:
        return "missing (no valid reading)"
    M = s.soil_moisture
    if M < sr["min"]:
        word = "below min %s by %s" % (_f(sr["min"]), _f(sr["min"] - M))
    elif M > sr["max"]:
        word = "above max %s by %s" % (_f(sr["max"]), _f(M - sr["max"]))
    else:
        word = "within %s to %s" % (_f(sr["min"]), _f(sr["max"]))
    cal = {True: "sensor calibrated", False: "sensor NOT calibrated (factory default)",
           None: "calibration unknown"}[s.soil_calibrated]
    return "%s %%; %s; %s" % (_f(M), word, cal)


def _irrigation(s, p):
    parts = ["%d of %d pulses used today" % (s.irrigations_today, PUMP_MAX_PER_DAY)]
    if s.irrigations_today >= PUMP_MAX_PER_DAY:
        parts.append("daily limit reached")
    if s.minutes_since_irrigation is None:
        parts.append("none yet today")
    else:
        m = s.minutes_since_irrigation
        if s.irrigations_today == 0:                       # 어제 마지막 급수 (minutes_since_pulse 로 60 분 안만 남는다)
            parts.append("last pulse before midnight, %d min ago, %d min wait NOT passed" % (round(m), PUMP_WAIT_MIN))
        elif m < PUMP_WAIT_MIN:
            parts.append("last %d min ago, %d min wait NOT passed" % (round(m), PUMP_WAIT_MIN))
        else:
            parts.append("last %d min ago, wait passed" % round(m))
    if watering_check_active(s):
        d = s.moisture_change_since_irrigation
        parts.append("moisture %s after watering (%+.1f)" % ("did NOT rise" if d < WATER_RISE_MIN else "rose", d))
    if s.pump_on:
        parts.append("pump running now")
    return "; ".join(parts)


def _fan(s, p):
    if s.fan_pct is None:
        out = "unknown (treated as off)"
    else:
        i = nearest_step(s.fan_pct)
        edge = " (already at max)" if i == len(FAN_STEPS) - 1 else (" (already off)" if i == 0 else "")
        out = "%d %% (level %s)%s" % (s.fan_pct, FAN_NAMES[i], edge)
    if fan_floor_active(s, p):
        out += "; humidity above max -> floor %d %% (do not go below)" % FAN_STEPS[FAN_FLOOR_IDX]
    return out


def _data(s):
    if s.max_data_age_s is None:
        return "freshness unknown"
    if data_stale(s):
        return "STALE: last report %d s ago" % round(s.max_data_age_s)
    return "fresh (last report %d s ago)" % round(s.max_data_age_s)


def _device_head(on, minutes):
    word = "on" if on else "off"
    if minutes is None:
        return word
    if device_hold_active(minutes):
        return "%s for %d min (%d min minimum hold NOT passed)" % (word, round(minutes), DEVICE_MIN_HOLD_MIN)
    return "%s for %d min" % (word, round(minutes))


def _heater(s, p):
    d = heater_duty(s)
    if d is None:
        return "not reported"
    if d <= 0:
        head = "off (0 %)"
    elif d >= 100:
        head = "100 % (already at max)"
    else:
        head = "%d %% (PWM)" % round(d)
    sit = heater_situation(s, p)
    if sit == "unsafe":
        return head + "; temperature unusable"
    if sit == "night_off":
        return head + "; night heating disabled"
    sp, mode = heater_setpoint(s, p)
    T = s.temperature
    if s.temp_change_10m is None:
        fc = "10 min change unknown"
    else:
        fc = "in 10 min %+.1f -> about %s" % (s.temp_change_10m, _f(heater_forecast(s)))
    verdict = {
        "cap": "at or above cap %s (turn off)" % _f(HEATER_TEMP_CAP),
        "overshoot": "at or above set point + %s = %s (turn off)" % (_f(HEATER_OFF_MARGIN), _f(sp + HEATER_OFF_MARGIN)),
        "above": "above set point + %s = %s (lower)" % (_f(HEATER_HOLD_BAND), _f(sp + HEATER_HOLD_BAND)),
        "below": "below set point - %s = %s (raise)" % (_f(HEATER_HOLD_BAND), _f(sp - HEATER_HOLD_BAND)),
        "within": "within set point +/- %s (keep)" % _f(HEATER_HOLD_BAND),
    }[sit]
    return "%s; set point %s (%s); temperature %s, %s; %s" % (head, _f(sp), SP_WORD[mode], _f(T), fc, verdict)


def _humidifier(s, p):
    if s.humidifier_on is None:
        return "not reported"
    head = _device_head(s.humidifier_on, s.humidifier_minutes)
    if not humidity_usable_for_humidifier(s):
        return head + "; humidity unusable"
    on_below, off_at = humidifier_points(s, p)
    if s.humidifier_on:
        if s.humidity >= off_at:
            out = "%s; humidity at or above %s (turn-off point)" % (head, _f(off_at))
        else:
            out = "%s; humidity below %s (keep running)" % (head, _f(off_at))
    elif s.humidity < on_below:
        out = "%s; humidity below %s (turn-on point)" % (head, _f(on_below))
    else:
        out = "%s; humidity at or above %s (no need)" % (head, _f(on_below))
    if s.humidity >= HUMIDITY_TOO_WET:
        out += "; humidity at or above %d (too wet)" % HUMIDITY_TOO_WET
    if humidifier_temp_rise(s):
        out += "; temperature rose %+.1f C in 60 min (stop humidifying above +%s)" % (
            s.temp_change_60m, _f(HUMIDIFIER_STOP_TEMP_RISE_C))
    return out


def _door(s):
    if s.door_open is None:
        return "no door sensor"
    return "OPEN" if s.door_open else "closed"


def _circulation(s):
    if s.circ_on is None:
        return "not reported"
    return _device_head(s.circ_on, s.circ_minutes).replace(" (%d min minimum hold NOT passed)" % DEVICE_MIN_HOLD_MIN, "")


def build_state(s, profile):
    """Snapshot → state dict (영어 판정 문장). 키 순서도 고정이다."""
    return {
        "crop": profile.get("id", "rose"),
        "time": _time(s, profile),
        "temperature": _temperature(s, profile),
        "humidity": _humidity(s, profile),
        "light": _light(s, profile),
        "soil": _soil(s, profile),
        "irrigation": _irrigation(s, profile),
        "fan": _fan(s, profile),
        "heater": _heater(s, profile),
        "humidifier": _humidifier(s, profile),
        "circulation": _circulation(s),
        "door": _door(s),
        "data": _data(s),
    }


def state_text_len(state):
    """토큰 수의 대략 상한(공백 단어 수 × 1.6). 정확한 토큰 수는 laya_tools.token_count 로 잰다."""
    words = sum(len(str(k).split()) + len(str(v).split()) for k, v in state.items())
    return int(words * 1.6) + 1
