# -*- coding: utf-8 -*-
"""
합성 Snapshot 생성기 — 실데이터가 적을 때 autoctl 판단이 바뀌는 경계와 이상 상황을 넉넉히 만든다.

  · 결정론: 같은 seed 면 같은 결과. 표준 라이브러리 random 만 쓴다.
  · 값을 고르게 뿌리지 않고 **autoctl 판단이 바뀌는 경계 근처**에 몰아 준다:
      온도 최저·최고·최고−1·±3, 습도 최저·최고·최고−5, 조도 최저·최고, 토양 최저·최고, 급수 대기 60 분
  · 팬 현재 단계(0·33·66·100)와 LED 현재값을 고르게 섞는다 — autoctl 은 "지금 단계에서 한 칸"을 정하기 때문
  · 일정 비율로 이상 시나리오를 섞는다.
"""
import dataclasses
import random
from datetime import datetime, timedelta

from .features import (FAN_STEPS, FAR_C, HEATER_DRY_EXIT_BELOW_MAX, HEATER_HOLD_BAND, HEATER_OFF_MARGIN, HEATER_TEMP_CAP,
                       HUM_BAND, PUMP_MAX_PER_DAY, PUMP_WAIT_MIN, Snapshot, TEMP_BAND, heater_setpoint, humidifier_points,
                       target_band, target_value)
from .profile import is_light_period, normalize_profile, ranges_at

DEFAULTS = {
    "n": 20000,
    "seed": 20261127,
    "edge_frac": 0.6,           # 경계 근처에서 뽑는 비율
    "anomaly_rate": 0.15,
    "missing_rate": 0.03,
    "night_frac": 0.2,          # 밤 비율 (장미 광주기 01~23 시라 실제 밤은 2 시간뿐 — 일부러 늘린다)
    "comfort_frac": 0.15,
    "midnight_frac": 0.04,      # 오늘 급수 0 회 중 자정 직후·어제 급수 대기 중인 비율       # 온도 최저~최고−1, 습도 최저~최고−5 (팬 '한 단계 내림'이 나오는 좁은 구간)
    "year": 2026,
    "boundary_led_lux_n": 0,    # 기본 n 개 뒤에 붙이는 'LED 높음 + 조도 800~3,000' 행 (r2, docs/06 §5-4). 0 이면 r1 과 같다
    "temp_fault_n": 0,          # 그 뒤에 붙이는 규칙 밖 온도 이상 행 (r3, docs/04 §6). 0 이면 r2 와 같은 행
    # r4 (FEATURE_VERSION 5, docs/07 r4) — 모두 따로 된 난수열이라 앞의 행은 그대로
    "range_mix_n": 0,           # C3d: 행마다 작물 범위를 새로 뽑은 행 (seed + 3)
    "sensor_fault_n": 0,        # C3c: 조도계 하나·모두 고장, 온습도계 일부·모두 응답 없음, 정상(개별 값 있음) (seed + 4)
    "extreme_n": 0,             # C3b: LED 높음 + 조도 0 ~ 100, 토양 0/100, 습도 97 ~ 100, 불가능한 온도 (seed + 5)
    # r5 (FEATURE_VERSION 6, docs/12)
    "climate_n": 0,             # 히터 · 가습 · 문이 보고되는 행 (seed + 6). 기본 행은 히터 · 가습 '모름'(지금 실데이터와 같음)
    # r6 (FEATURE_VERSION 7, docs/18 · docs/19)
    "target_n": 0,              # 목표 ± 허용폭 경계 · 습도 하한 · 제습 들어감/나옴 · 가습 목표 경계 · 스위치 끔 (seed + 7)
    "heater_pwm_n": 0,          # 히터 duty 0 ~ 100 (10 % 칸) × sp 세 기준 × sp ± 0.3 · + 1.0 · 28 ℃ 경계 앞뒤 (seed + 8)
}
# LED ≥ 80 % 일 때 조도 경계: 규칙 기준 LUX_LOW_UNDER_LED(1,000) 앞뒤와, 그 위 3,000 까지.
# r1 합성 train 에서 낮 · LED ≥ 80 % · 조도 1,000~1,999 는 13 행뿐(밤 포함 34) → 실데이터(11-04~19, 조도 1,000~2,100)에서 헛경보.
BOUNDARY_LUX_CENTER, BOUNDARY_LUX_SD = 1000.0, 150.0
BOUNDARY_LUX_RANGE = (800.0, 3000.0)
# r3: 규칙 밖 온도 이상 (features.temp_context 의 결과 값을 직접 만든다 — 주입한 고장이 곧 정답)
TEMP_FAULTS = ("temp_spike", "temp_humidity_mismatch", "temp_no_response")
SENSOR_FAULTS = ("sensors_ok", "lux_one_error", "lux_one_none", "lux_one_stuck", "lux_all_failed", "sht_partial",
                 "sht_none")
EXTREMES = ("led_high_lux_dark", "soil_extreme", "humidity_full", "temp_impossible")
LUX_ERROR_VALUE = 54612.5       # BH1750 읽기 실패 (65535 / 1.2) — 12-03 실기록의 값
SHT_N = 3                       # CUBE001 온습도계 수
ANOMALIES = ("stuck_temperature", "no_rise_after_watering", "led_high_lux_low", "stale", "missing_reading",
             "soil_sensor_error")


def _pick_edge(rng, edges, sd, lo, hi):
    return min(hi, max(lo, rng.gauss(rng.choice(edges), sd)))


def _mix(rng, frac, edges, sd, lo, hi):
    if rng.random() < frac:
        return _pick_edge(rng, edges, sd, lo, hi)
    return rng.uniform(lo, hi)


def _time(rng, profile, want_day, year):
    base = datetime(year, 1, 1) + timedelta(days=rng.randrange(365))
    for _ in range(200):
        t = base + timedelta(minutes=rng.randrange(24 * 60))
        if is_light_period(t, profile) == want_day:
            return t
    return t


def sample_snapshot(rng, profile, cfg):
    ef = cfg["edge_frac"]
    day = rng.random() >= cfg["night_frac"]
    now = _time(rng, profile, day, cfg["year"])
    trng, hrng = ranges_at(now, profile)
    sr, lr = profile["soil_moisture"], profile["lux_day"]

    T = round(_mix(rng, ef, [trng["min"], trng["max"], trng["max"] - TEMP_BAND,
                             trng["min"] - FAR_C, trng["max"] + FAR_C], 0.5, 12.0, 42.0), 1)
    H = round(_mix(rng, ef, [hrng["min"], hrng["max"], hrng["max"] - HUM_BAND], 1.5, 20.0, 99.0), 1)
    fan = rng.choice(FAN_STEPS + FAN_STEPS + (20, 50, 80))
    if rng.random() < cfg["comfort_frac"]:
        T = round(rng.uniform(trng["min"], trng["max"] - TEMP_BAND), 1)
        H = round(rng.uniform(hrng["min"], hrng["max"] - HUM_BAND), 1)
        fan = rng.choice(FAN_STEPS[1:])
    led = rng.choice([0, 10, 20, 30, 40, 50, 50, 60, 70, 80, 90, 100, 100])
    if not day and rng.random() < 0.6:
        led = 0
    if rng.random() < ef * 0.5:
        lux = _pick_edge(rng, [lr["min"], lr["max"]], 250, 0, 20000)
    else:
        lux = (rng.uniform(0, 3000) if day else rng.uniform(0, 50)) + led * rng.uniform(15, 130)
    lux = round(max(0.0, lux))
    M = round(_mix(rng, ef, [sr["min"], sr["max"]], 1.0, 5.0, 95.0), 1)
    count = min(PUMP_MAX_PER_DAY, int(abs(rng.gauss(0, 2))))
    if rng.random() < 0.1:
        count = PUMP_MAX_PER_DAY
    since = None
    if count > 0:
        since = round(_mix(rng, 0.5, [PUMP_WAIT_MIN, 5.0, 30.0], 3.0, 0.5, 900.0), 1)
    if count == 0 and rng.random() < cfg.get("midnight_frac", 0.04):
        # 자정 직후, 어제 늦은 급수의 재급수 대기가 남은 경우 (autoctl 은 날짜와 상관없이 60 분을 센다)
        now = now.replace(hour=0, minute=rng.randrange(60))
        since = round(rng.uniform(now.minute + 0.5, PUMP_WAIT_MIN - 0.1), 1)
    rise = round(rng.uniform(1.5, 10.0), 1) if since is not None and since <= 30 else None
    cal = rng.choices([True, False, None], weights=[0.88, 0.07, 0.05])[0]

    s = dict(
        local_time=now, temperature=T, humidity=H, lux=lux, soil_moisture=M, soil_calibrated=cal,
        soil_sensor_ok=True, led_pct=led, fan_pct=fan, pump_on=rng.random() < 0.03,
        irrigations_today=count, minutes_since_irrigation=since, moisture_change_since_irrigation=rise,
        temp_trend_30m=round(rng.gauss(0, 1.2), 1), humidity_trend_30m=round(rng.gauss(0, 5), 1),
        temp_flat_30m=False, max_data_age_s=float(round(rng.uniform(1, 12))),
    )

    scenario = "normal"
    if rng.random() < cfg["anomaly_rate"]:
        scenario = rng.choice(ANOMALIES)
        if scenario == "stuck_temperature":
            s["temp_flat_30m"], s["temp_trend_30m"] = True, 0.0
        elif scenario == "no_rise_after_watering":
            s["irrigations_today"] = max(1, s["irrigations_today"])
            s["minutes_since_irrigation"] = round(rng.uniform(6, 30), 1)
            s["moisture_change_since_irrigation"] = round(rng.uniform(-0.5, 0.8), 1)
        elif scenario == "led_high_lux_low":
            s["led_pct"] = rng.choice([80, 90, 100])
            s["lux"] = round(rng.uniform(100, 990))
        elif scenario == "stale":
            s["max_data_age_s"] = float(round(rng.uniform(31, 900)))
        elif scenario == "missing_reading":
            s[rng.choice(["temperature", "humidity", "lux"])] = None
        elif scenario == "soil_sensor_error":
            s["soil_sensor_ok"], s["soil_moisture"] = False, None
    for k in ("temperature", "humidity", "lux", "soil_moisture"):
        if rng.random() < cfg["missing_rate"]:
            s[k] = None
    return Snapshot(**s), scenario


CF_SOIL_KEYS = ("soil_moisture", "irrigations_today", "minutes_since_irrigation",
                "moisture_change_since_irrigation", "pump_on", "soil_calibrated")


def counterfactual_soil(snap, profile, rng):
    """실데이터 반사실 사본 (r4b, docs/11 C7): 토양 · 급수 상태(CF_SOIL_KEYS)만 다시 뽑고 나머지는 실제 그대로.
    r4 는 학습 실데이터에 급수 true 가 거의 없어(2 / 3,328) '실데이터 모양 = 급수 안 함'을 배웠다 — 같은 실제 장면에서
    토양이 하한 아래 · 범위 안 · 위, 급수 0 ~ 4 회, 대기 지남 · 안 지남, 펌프 켜짐을 섞어 보여 주고 정답은 교사가 다시 붙인다.
    토양 값이 없거나 센서가 고장이면 None (보강 안 함). 보정 안 됨 · 모름이면 75 % 를 보정됨으로 — 11-26 · 27 실데이터는
    보정 안 됨이라 늘 급수 false 였고, 보정된 12-02 · 03 을 r4 가 같은 모양으로 보고 틀렸다. 보정됨은 그대로 둔다."""
    if not snap.soil_sensor_ok or snap.soil_moisture is None:
        return None
    lo, hi = float(profile["soil_moisture"]["min"]), float(profile["soil_moisture"]["max"])
    band = rng.choices(("below", "within", "above"), weights=(0.55, 0.25, 0.20))[0]
    if band == "below":
        m = lo - (rng.uniform(0.1, 3.0) if rng.random() < 0.5 else rng.uniform(3.0, 30.0))
    elif band == "within":
        m = rng.uniform(lo, hi)
    else:
        m = hi + (rng.uniform(0.1, 3.0) if rng.random() < 0.5 else rng.uniform(3.0, 15.0))
    m = round(min(95.0, max(5.0, m)), 1)
    count = rng.choices(range(PUMP_MAX_PER_DAY + 1), weights=(0.45, 0.2, 0.12, 0.08, 0.15))[0]
    since = rise = None
    if count > 0:
        since = round(rng.uniform(0.5, PUMP_WAIT_MIN - 0.5) if rng.random() < 0.35
                      else rng.uniform(PUMP_WAIT_MIN + 0.5, 600.0), 1)
        if since <= 30:
            rise = round(rng.uniform(1.5, 10.0), 1)
    cal = snap.soil_calibrated
    if cal is not True and rng.random() < 0.75:
        cal = True
    return dataclasses.replace(snap, soil_moisture=m, irrigations_today=count, minutes_since_irrigation=since,
                               moisture_change_since_irrigation=rise, pump_on=rng.random() < 0.03, soil_calibrated=cal)


def sample_led_lux_boundary(rng, profile, cfg):
    """낮 · 이상 없음 · LED 80~100 % · 조도는 절반이 1,000 근처(정규), 절반이 800~3,000 고르게."""
    c = dict(cfg, night_frac=0.0, anomaly_rate=0.0, missing_rate=0.0, midnight_frac=0.0)   # 자정 급수 분기는 시각을 00 시로 옮긴다
    snap, _ = sample_snapshot(rng, profile, c)
    snap.led_pct = rng.choice([80, 90, 100, 100])
    lo, hi = BOUNDARY_LUX_RANGE
    if rng.random() < 0.5:
        lux = rng.gauss(BOUNDARY_LUX_CENTER, BOUNDARY_LUX_SD)
    else:
        lux = rng.uniform(lo, hi)
    snap.lux = float(round(min(hi, max(lo, lux))))
    return snap, "led_lux_boundary"


def sample_temp_fault(rng, profile, cfg):
    """보통 행 하나에 규칙 밖 온도 이상 하나를 얹는다 (다른 이상·누락 없음). 크기는 고장 주입 평가와 같은 범위."""
    c = dict(cfg, anomaly_rate=0.0, missing_rate=0.0)
    snap, _ = sample_snapshot(rng, profile, c)
    kind = rng.choice(TEMP_FAULTS)
    if kind == "temp_spike":                                   # 3 분 안팎의 순간 튐: 앞 15 분 중앙값과 4~12 °C
        jump = round(rng.choice((1, 1, 1, -1)) * rng.uniform(4.0, 12.0), 1)
        snap.temp_jump_vs_median = jump
        snap.temp_trend_30m = round(jump + rng.gauss(0, 0.5), 1)
    elif kind == "temp_humidity_mismatch":                     # 서서히 틀어짐: 습도는 반대로 안 움직임
        sign = rng.choice((1, 1, 1, -1))
        dH = round(rng.uniform(-1.0, 3.0), 1) * sign
        if rng.random() < 0.5:                                 # 빠른 쪽: 60 분에 3~7 °C
            dT = round(sign * rng.uniform(3.0, 7.0), 1)
            snap.temp_change_60m, snap.humidity_change_60m = dT, round(dH, 1)
            snap.temp_change_120m, snap.humidity_change_120m = round(dT * rng.uniform(1.3, 2.0), 1), round(dH, 1)
            per30 = dT / 2
        else:                                                  # 느린 쪽: 60 분에는 3 °C 가 안 되고 120 분에 4.5~8 °C
            d120 = round(sign * rng.uniform(4.5, 8.0), 1)
            d60 = round(sign * min(2.9, abs(d120) * rng.uniform(0.35, 0.5)), 1)
            snap.temp_change_120m, snap.humidity_change_120m = d120, round(dH, 1)
            snap.temp_change_60m, snap.humidity_change_60m = d60, round(dH / 2, 1)
            per30 = d120 / 4
        snap.temp_trend_30m = round(per30 + rng.gauss(0, 0.3), 1)
        snap.humidity_trend_30m = round(dH / 2, 1)
    else:                                                      # 온도만 멈춤: LED·팬이 크게 바뀐 지 10~30 분, 온도 그대로
        snap.temp_no_response_min = rng.randint(10, 30)
        snap.temp_trend_30m = 0.0
    return snap, kind


def random_profile(rng, base):
    """C3d: 작물 범위를 새로 뽑는다 — 범위가 바뀌어도(12-03 서버 변경처럼) 다시 학습하지 않게.
    폭은 실제 작물표에 있을 만한 값. 광주기는 절반은 그대로, 절반은 켜는 시각 0 ~ 8 시 · 끄는 시각 16 ~ 23 시."""
    ri = rng.randint
    td_lo = ri(16, 26)
    td_hi = td_lo + ri(4, 10)
    tn_lo = td_lo - ri(0, 5)
    tn_hi = max(tn_lo + 3, td_hi - ri(0, 3))
    h_lo = ri(40, 70)
    h_hi = min(95, h_lo + ri(8, 25))
    if rng.random() < 0.7:
        hn_lo, hn_hi = h_lo, h_hi
    else:
        hn_lo = max(20, h_lo + ri(-5, 5))
        hn_hi = min(98, max(hn_lo + 5, h_hi + ri(-5, 5)))
    m_lo = ri(20, 75)
    m_hi = min(95, m_lo + ri(8, 40))
    l_lo = ri(30, 100) * 100
    l_hi = l_lo + ri(30, 100) * 100
    pp = dict(base["photoperiod"])
    if rng.random() < 0.5:
        pp = {"on": "%02d:00" % ri(0, 8), "off": "%02d:00" % ri(16, 23)}
    d = {"id": base.get("id"), "name": base.get("name"), "source": "synth range mix",
         "temp_day": {"min": td_lo, "max": td_hi}, "temp_night": {"min": tn_lo, "max": tn_hi},
         "humidity_day": {"min": h_lo, "max": h_hi}, "humidity_night": {"min": hn_lo, "max": hn_hi},
         "soil_moisture": {"min": m_lo, "max": m_hi}, "lux_day": {"min": l_lo, "max": l_hi},
         "photoperiod": {"on": pp["on"], "off": pp["off"]}}
    return normalize_profile(d, base.get("id"))


def sample_sensor_fault(rng, profile, cfg):
    """C3c: 보통 행(다른 이상·누락 없음)에 개별 센서 상태를 얹는다. 펌웨어 평균(lux)은 실제처럼 고장 값까지 섞어 만든다."""
    c = dict(cfg, anomaly_rate=0.0, missing_rate=0.0)
    snap, _ = sample_snapshot(rng, profile, c)
    kind = rng.choice(SENSOR_FAULTS)
    L = snap.lux
    v = [round(L * rng.uniform(0.9, 1.1), 1) for _ in range(2)]
    stuck = [False, False]
    i = rng.randrange(2)
    lux = round((v[0] + v[1]) / 2, 1)
    snap.sht_expected, snap.sht_count = SHT_N, SHT_N
    if kind == "lux_one_error":                              # 12-03 조도 튐: 오류값이 남은 센서와 평균됨
        v[i] = LUX_ERROR_VALUE
        lux = round((v[0] + v[1]) / 2, 1)
    elif kind == "lux_one_none":                             # 펌웨어는 응답한 센서만 평균
        v[i] = None
        lux = v[1 - i]
    elif kind == "lux_one_stuck":                            # 같은 값에 굳음 (≥ 1 lux)
        v[i] = float(round(rng.uniform(50, 20000)))
        stuck[i] = True
        lux = round((v[0] + v[1]) / 2, 1)
    elif kind == "lux_all_failed":
        pat = rng.choice(("none", "error", "mixed"))
        if pat == "none":
            v, lux = [None, None], None
        elif pat == "error":
            v, lux = [LUX_ERROR_VALUE, LUX_ERROR_VALUE], LUX_ERROR_VALUE
        else:
            v = [None, None]
            v[i] = LUX_ERROR_VALUE
            lux = LUX_ERROR_VALUE
    elif kind == "sht_partial":                              # 펌웨어는 응답한 온습도계만 평균 — 값은 그대로
        snap.sht_count = rng.choice((1, 2))
    elif kind == "sht_none":
        snap.sht_count = 0
        snap.temperature = snap.humidity = None
        snap.temp_trend_30m = snap.humidity_trend_30m = None
    snap.lux_sensors, snap.lux_sensors_stuck, snap.lux = v, stuck, lux
    return snap, kind


def sample_extreme(rng, profile, cfg):
    """C3b: 학습에 없던 극단값 (r3 값만 바꿔 묻기에서 빈 곳)."""
    kind = rng.choice(EXTREMES)
    c = dict(cfg, anomaly_rate=0.0, missing_rate=0.0)
    if kind == "led_high_lux_dark":
        c.update(night_frac=0.0, midnight_frac=0.0)
    snap, _ = sample_snapshot(rng, profile, c)
    if kind == "led_high_lux_dark":                          # r3 약점: 조도계 고장(LED 100 %, 조도 0)
        snap.led_pct = rng.choice((80, 90, 100, 100))
        snap.lux = float(round(rng.uniform(0, 100)))
    elif kind == "soil_extreme":
        snap.soil_moisture = rng.choice((0.0, 100.0, round(rng.uniform(0, 3), 1), round(rng.uniform(97, 100), 1)))
        snap.soil_calibrated, snap.soil_sensor_ok = True, True
    elif kind == "humidity_full":
        snap.humidity = 100.0 if rng.random() < 0.5 else round(rng.uniform(97, 100), 1)
    else:                                                    # SHT45 오류값 −45 · 130 °C 와 그 밖의 불가능한 값
        snap.temperature = rng.choice((-45.0, 130.0, round(rng.uniform(-40, -10.5), 1), round(rng.uniform(60.5, 125), 1)))
    return snap, kind


CLIMATE_FAULTS = ("stale", "temp_missing", "humidity_missing", "stuck", "temp_spike", "temp_humidity_mismatch",
                  "temp_no_response", "temp_impossible")


def _device(rng):
    """(켬 여부, 마지막 켬 · 끔 뒤 분) — 최소 유지(3 분) 앞뒤와 '모름'을 섞는다."""
    if rng.random() < 0.05:
        return None, None
    on = rng.random() < 0.5
    r = rng.random()
    if r < 0.12:
        m = round(rng.uniform(0.0, 2.9), 1)
    elif r < 0.2:
        m = None
    elif r < 0.3:
        m = round(rng.uniform(2.6, 3.6), 1)
    else:
        m = round(rng.uniform(3.0, 120.0), 1)
    return on, m


def sample_climate(rng, profile, cfg):
    """r5: 히터 · 가습 · 문 (docs/12 §2). 온도는 최저 · 최저 + 1, 습도는 최저 · 최저 + 5 · 85 % 경계에 몰고,
    안전 줄(문 열림 · 보고 끊김 · 값 없음 · 온습도 의심 · 60 분 상승 2.5 ℃)을 섞는다. 25 % 는 범위 섞기."""
    prof = random_profile(rng, profile) if rng.random() < 0.25 else profile
    snap, _ = sample_snapshot(rng, prof, dict(cfg, anomaly_rate=0.0, missing_rate=0.0))
    trng, hrng = ranges_at(snap.local_time, prof)
    tlo, hlo = trng["min"], hrng["min"]
    snap.heater_on, snap.heater_minutes = _device(rng)
    snap.humidifier_on, snap.humidifier_minutes = _device(rng)
    # 꺼진 장치는 켜는 점(최저) 근처, 켜진 장치는 끄는 점(최저 + 1 · + 5) 근처에 더 몬다
    if rng.random() < 0.75:
        near_on = (snap.heater_on is not True) == (rng.random() < 0.8)
        snap.temperature = round(_pick_edge(rng, [tlo if near_on else tlo + 1.0], 0.5, -5.0, 45.0), 1)
    else:
        snap.temperature = round(rng.uniform(tlo - 5.0, trng["max"] + 3.0), 1)
    r = rng.random()
    if r < 0.08:
        snap.humidity = round(_pick_edge(rng, [85.0], 1.5, 10.0, 99.0), 1)
    elif r < 0.78:
        near_on = (snap.humidifier_on is not True) == (rng.random() < 0.8)
        snap.humidity = round(_pick_edge(rng, [hlo if near_on else hlo + 5.0], 1.5, 10.0, 99.0), 1)
    else:
        snap.humidity = round(rng.uniform(max(10.0, hlo - 25.0), 95.0), 1)
    r = rng.random()
    snap.door_open = True if r < 0.08 else (None if r < 0.25 else False)
    if rng.random() < 0.15:                                  # M4 앞뒤 — 습도는 같이 내려가 온습도 불일치는 아니게
        snap.temp_change_60m = round(rng.uniform(1.5, 4.0), 1)
        snap.humidity_change_60m = round(rng.uniform(-6.0, -1.5), 1)
    if rng.random() < 0.15:
        kind = rng.choice(CLIMATE_FAULTS)
        if kind == "stale":
            snap.max_data_age_s = float(round(rng.uniform(31, 900)))
        elif kind == "temp_missing":
            snap.temperature = None
        elif kind == "humidity_missing":
            snap.humidity = None
        elif kind == "stuck":
            snap.temp_flat_30m, snap.temp_trend_30m, snap.humidity_trend_30m = True, 0.0, 0.0
        elif kind == "temp_spike":
            snap.temp_jump_vs_median = round(rng.choice((-1, 1)) * rng.uniform(4.0, 8.0), 1)
        elif kind == "temp_humidity_mismatch":
            snap.temp_change_60m = round(rng.choice((-1, 1)) * rng.uniform(3.0, 5.0), 1)
            snap.humidity_change_60m = round(rng.uniform(-0.5, 0.5), 1)
        elif kind == "temp_no_response":
            snap.temp_no_response_min = rng.randint(10, 30)
        else:
            snap.temperature = rng.choice((-45.0, 130.0))
    return snap, "climate", prof


# ───────────────────────────────────────── r6 (FEATURE_VERSION 7)
def _with_targets(rng, prof, frac=0.3):
    """frac 확률로 작물표에 목표값(target)을 중간값이 아닌 곳에 넣는다 (작물표 target, docs/18 §4)."""
    if rng.random() >= frac:
        return prof
    out = dict(prof)
    for key in ("temp_day", "temp_night", "humidity_day", "humidity_night", "lux_day"):
        r = dict(prof[key])
        lo, hi = r["min"], r["max"]
        span = hi - lo
        r["target"] = round(rng.uniform(lo + 0.2 * span, hi - 0.2 * span), 0 if key == "lux_day" else 1)
        out[key] = r
    return out


def _circulation(rng, snap):
    """순환팬 입력 — 켬 · 꺼짐 · 모름 무작위 (docs/18 §2-5, 정답과 상관없음)."""
    r = rng.random()
    if r < 0.5:
        snap.circ_on, snap.circ_minutes = None, None
    else:
        snap.circ_on = r < 0.75
        snap.circ_minutes = None if rng.random() < 0.2 else round(rng.uniform(0.5, 90.0), 1)


def _switches(rng, snap, off_frac=0.1, band_frac=0.1, server_frac=0.2, prof=None):
    """목표 추종 스위치 · 허용폭 · 서버가 알려 준 목표값을 섞는다 (None = 모름 → 서버 기본)."""
    for item, (blo, bhi) in (("temp", (0.5, 1.5)), ("humidity", (2.0, 5.0)), ("lux", (0.10, 0.20))):
        r = rng.random()
        setattr(snap, "target_%s_on" % item, False if r < off_frac else (True if r < 0.5 else None))
        if rng.random() < band_frac:
            setattr(snap, "target_%s_band" % item, round(rng.uniform(blo, bhi), 2 if item == "lux" else 1))
    if prof is not None and rng.random() < server_frac:              # 서버 /auto target.values (그때 범위의 목표)
        trng, hrng = ranges_at(snap.local_time, prof)
        snap.target_temp = round(rng.uniform(trng["min"], trng["max"]), 1)
        snap.target_humidity = round(rng.uniform(hrng["min"], hrng["max"]), 1)
        lr = prof["lux_day"]
        snap.target_lux = float(round(rng.uniform(lr["min"], lr["max"]))) if is_light_period(snap.local_time, prof) else None


def _heater_pwm_state(rng, snap):
    duty = rng.choice(range(0, 101, 10))
    snap.heater_pct = float(duty)
    snap.heater_on = duty > 0
    snap.heater_minutes = None if rng.random() < 0.3 else round(rng.uniform(0.5, 120.0), 1)
    r = rng.random()
    snap.temp_change_10m = None if r < 0.15 else (0.0 if r < 0.4 else round(rng.gauss(0, 0.4), 1))


TARGET_KINDS = ("temp_band", "temp_band", "hum_band", "floor", "dry", "lux_band", "humid_band", "mixed")


def sample_target(rng, profile, cfg):
    """r6 목표 추종 (docs/18 §4 synth): 범위 안 목표 ± 허용폭 경계(온도 · 습도 · 조도), 습도 하한 줄(온도 < 최저 ×
    습도 > 최대 × 팬 0 · 33 · 66 · 100), 제습 들어감 · 나옴(서버 값 dry 를 이력과 맞게), 가습 켜는 점 · 끄는 점,
    작물 범위 섞기 · 목표 ≠ 중간값, 스위치 끔 일부, 순환팬 무작위."""
    prof = random_profile(rng, profile) if rng.random() < 0.25 else profile
    prof = _with_targets(rng, prof)
    kind = rng.choice(TARGET_KINDS)
    c = dict(cfg, anomaly_rate=0.0, missing_rate=0.0)
    if kind == "lux_band":
        c.update(night_frac=0.0, midnight_frac=0.0)
    snap, _ = sample_snapshot(rng, prof, c)
    _switches(rng, snap, prof=prof)
    trng, hrng = ranges_at(snap.local_time, prof)
    tt, bt = target_value(snap, prof, "temp"), target_band(snap, "temp")
    ht, bh = target_value(snap, prof, "humidity"), target_band(snap, "humidity")
    snap.fan_pct = rng.choice(FAN_STEPS + FAN_STEPS + (20, 50, 80))
    clamp_t = lambda x: round(min(trng["max"], max(trng["min"], x)), rng.choice((1, 1, 2)))
    clamp_h = lambda x: round(min(hrng["max"], max(hrng["min"], x)), 1)
    if kind in ("temp_band", "mixed"):
        snap.temperature = clamp_t(rng.gauss(rng.choice((tt - bt, tt + bt, tt, trng["min"] + TEMP_BAND)), 0.3))
        snap.humidity = clamp_h(rng.gauss(rng.choice((ht, ht + bh, ht - bh)), 2.0) if rng.random() < 0.6
                                else rng.uniform(hrng["min"], hrng["max"]))
    if kind in ("hum_band", "mixed"):
        snap.humidity = clamp_h(rng.gauss(rng.choice((ht + bh, ht, ht - bh, hrng["max"] - HUM_BAND)), 0.8))
        if kind == "hum_band":
            snap.temperature = clamp_t(rng.uniform(trng["min"], trng["max"]) if rng.random() < 0.6
                                       else rng.gauss(trng["min"] + TEMP_BAND, 0.4))
    if kind == "floor":                                  # 0.9.29 습도 하한 — 온도 < 최저 · 습도 > 최대 를 섞는다
        r = rng.random()
        snap.temperature = round(trng["min"] - rng.uniform(0.1, 4.0), 1) if r < 0.6 else round(
            rng.uniform(trng["min"], trng["max"] + 2.0), 1)
        snap.humidity = round(hrng["max"] + rng.uniform(0.1, 12.0), 1) if rng.random() < 0.75 else round(
            rng.gauss(hrng["max"], 1.0), 1)
        snap.fan_pct = rng.choice(FAN_STEPS)
    if kind == "dry":                                    # 제습 상태: 들어감 > 최대, 나옴 ≤ 최대 − 3, 그 사이는 이력
        snap.humidity = round(rng.uniform(hrng["max"] - HEATER_DRY_EXIT_BELOW_MAX - 1.5, hrng["max"] + 4.0), 1)
        h = snap.humidity
        if h > hrng["max"]:
            snap.dry_mode = True if rng.random() < 0.8 else None
        elif h <= hrng["max"] - HEATER_DRY_EXIT_BELOW_MAX:
            snap.dry_mode = False if rng.random() < 0.8 else None
        else:
            snap.dry_mode = rng.choice((True, False, None))
        snap.temperature = round(rng.uniform(trng["min"] - 1.0, trng["min"] + 5.0), 1)
    if kind == "lux_band":
        lr = prof["lux_day"]
        lt, bl = target_value(snap, prof, "lux"), target_band(snap, "lux")
        snap.lux = float(round(max(0.0, rng.gauss(rng.choice((lt * (1 - bl), lt * (1 + bl), lr["min"], lr["max"])),
                                                   0.03 * lt))))
        snap.led_pct = rng.choice((0, 5, 10, 30, 50, 55, 70, 95, 100))
    if kind == "humid_band":                             # 가습 목표 켜는 점 · 끄는 점
        snap.humidifier_on = rng.random() < 0.5
        snap.humidifier_minutes = None if rng.random() < 0.2 else round(rng.uniform(3.0, 120.0), 1)
        on_below, off_at = humidifier_points(snap, prof)
        snap.humidity = round(rng.gauss(off_at if snap.humidifier_on else on_below, 0.8), 1)
    if rng.random() < 0.4:                               # 히터 PWM 문장이 붙은 행도 섞는다
        _heater_pwm_state(rng, snap)
    if kind != "humid_band" and rng.random() < 0.3:
        snap.humidifier_on = rng.random() < 0.5
        snap.humidifier_minutes = round(rng.uniform(3.0, 120.0), 1)
    if rng.random() < 0.3:
        snap.door_open = rng.random() < 0.1
    _circulation(rng, snap)
    return snap, "target_" + kind, prof


HEATER_SAFETY = ("door", "stale", "temp_missing", "stuck", "night_off", "temp_impossible", "temp_spike")


def sample_heater_pwm(rng, profile, cfg):
    """r6 히터 방향 (docs/19 §4 synth): duty 0 ~ 100 (10 % 칸) 고르게 × sp 세 기준(기본 · 제습 · 목표) ×
    10 분 예측 p 가 sp ± 0.3 · sp + 1.0 · 28 ℃ 경계 앞뒤 0.05 ℃. 안전 줄(문 · 보고 끊김 · 값 없음 · 의심 · 야간 꺼 둠) 일부."""
    prof = random_profile(rng, profile) if rng.random() < 0.2 else profile
    prof = _with_targets(rng, prof, frac=0.2)
    snap, _ = sample_snapshot(rng, prof, dict(cfg, anomaly_rate=0.0, missing_rate=0.0))
    trng, hrng = ranges_at(snap.local_time, prof)
    _switches(rng, snap, off_frac=0.0, band_frac=0.05, server_frac=0.1, prof=prof)
    mode = rng.choice(("base", "dry", "target", "target"))
    snap.target_temp_on = mode == "target" or (mode == "dry" and rng.random() < 0.3)
    if mode == "dry":                                    # 서버 dry 값과 습도가 어긋나지 않게
        snap.humidity = round(rng.uniform(hrng["max"] - HEATER_DRY_EXIT_BELOW_MAX + 0.1, hrng["max"] + 6.0), 1)
        snap.dry_mode = True if rng.random() < 0.85 else None
        if snap.dry_mode is None and snap.humidity <= hrng["max"]:
            snap.dry_mode = True
    else:
        snap.humidity = round(rng.uniform(hrng["min"] - 3.0, hrng["max"]), 1)
        snap.dry_mode = False if rng.random() < 0.7 else None
    _heater_pwm_state(rng, snap)
    sp, _ = heater_setpoint(snap, prof)
    d10 = snap.temp_change_10m or 0.0
    r = rng.random()
    if r < 0.7:                                          # 예측 p 를 경계 앞뒤에
        edge = rng.choice((sp - HEATER_HOLD_BAND, sp - HEATER_HOLD_BAND, sp + HEATER_HOLD_BAND, sp + HEATER_HOLD_BAND,
                           sp + HEATER_OFF_MARGIN, HEATER_TEMP_CAP, sp))
        off = rng.choice((-0.05, 0.0, 0.05)) if rng.random() < 0.6 else round(rng.gauss(0, 0.2), 2)
        if edge in (sp + HEATER_OFF_MARGIN, HEATER_TEMP_CAP):
            snap.temperature = round(edge + off, 2)      # 끔 줄은 지금 온도로 판단
        else:
            snap.temperature = round(edge + off - d10, 2)
    elif r < 0.9:
        snap.temperature = round(rng.uniform(sp - 4.0, sp + 2.0), 1)
    else:
        snap.temperature = round(rng.uniform(trng["min"] - 5.0, HEATER_TEMP_CAP + 2.0), 1)
    if rng.random() < 0.12:
        kind = rng.choice(HEATER_SAFETY)
        if kind == "door":
            snap.door_open = True
        elif kind == "stale":
            snap.max_data_age_s = float(round(rng.uniform(31, 900)))
        elif kind == "temp_missing":
            snap.temperature = None
        elif kind == "stuck":
            snap.temp_flat_30m, snap.temp_trend_30m, snap.humidity_trend_30m = True, 0.0, 0.0
        elif kind == "night_off":
            snap.heater_night_off = True
            if rng.random() < 0.7:
                snap.local_time = _time(rng, prof, False, cfg["year"])
        elif kind == "temp_impossible":
            snap.temperature = rng.choice((-45.0, 130.0))
        else:
            snap.temp_jump_vs_median = round(rng.choice((-1, 1)) * rng.uniform(4.0, 8.0), 1)
    elif rng.random() < 0.05:
        snap.heater_night_off = True                     # 낮이면 상관없음, 밤이면 끔
    if rng.random() < 0.3:
        snap.door_open = False if rng.random() < 0.7 else None
    if rng.random() < 0.3:
        snap.humidifier_on = rng.random() < 0.5
        snap.humidifier_minutes = round(rng.uniform(3.0, 120.0), 1)
    _circulation(rng, snap)
    return snap, "heater_pwm", prof


def generate3(profile, cfg=None):
    """(Snapshot, scenario, 그 행의 작물 범위) 를 내놓는다. 기본 n 개 + 보강 블록(각각 따로 된 난수열 —
    앞의 행은 보강이 있든 없든 똑같다): LED·조도 경계(seed + 1) · 온도 이상(+ 2) · 범위 섞기(+ 3) · 센서 고장(+ 4) · 극단값(+ 5)
    · 히터 · 가습(+ 6, r5) · 목표 추종(+ 7, r6) · 히터 PWM(+ 8, r6)."""
    c = dict(DEFAULTS)
    c.update(cfg or {})
    seed = int(c["seed"])
    rng = random.Random(seed)
    for _ in range(int(c["n"])):
        yield sample_snapshot(rng, profile, c) + (profile,)
    blocks = (("boundary_led_lux_n", 1, sample_led_lux_boundary), ("temp_fault_n", 2, sample_temp_fault),
              ("range_mix_n", 3, None), ("sensor_fault_n", 4, sample_sensor_fault), ("extreme_n", 5, sample_extreme),
              ("climate_n", 6, sample_climate), ("target_n", 7, sample_target), ("heater_pwm_n", 8, sample_heater_pwm))
    for key, off, fn in blocks:
        k = int(c.get(key) or 0)
        if not k:
            continue
        r = random.Random(seed + off)
        for _ in range(k):
            if fn is None:
                var = random_profile(r, profile)
                snap, _ = sample_snapshot(r, var, c)
                yield snap, "range_mix", var
            elif key in ("climate_n", "target_n", "heater_pwm_n"):
                yield fn(r, profile, c)                   # 행마다 범위가 다를 수 있다
            else:
                yield fn(r, profile, c) + (profile,)


def generate(profile, cfg=None):
    """(Snapshot, scenario) — generate3 에서 범위를 뺀 것 (범위 섞기 행의 정답은 generate3 의 범위로 매긴다)."""
    for snap, scenario, _ in generate3(profile, cfg):
        yield snap, scenario
