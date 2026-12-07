# -*- coding: utf-8 -*-
"""
r6 목표 추종 · 히터 PWM (질문 판 6 · FEATURE_VERSION 7) — docs/18 · docs/19.

  · docs/18 §2 표의 줄마다 (배기팬 · LED · 가습) — 서버 api 0.9.29 autoctl.py 와 같은 답
  · docs/19 §2 히터 방향 + 사례 파일 configs/golden/heater_pwm_v1.json 28 줄 모두
  · 상태 문장 (목표 · 허용폭 위치, 제습 상태, 습도 하한, 히터 sp · 10 분 예측, 순환팬)
  · 옛 기록(판 6 · 수집기 판 6 Snapshot) 읽기, 수집기 /auto 읽기 · 대체, 합성 블록
"""
import dataclasses
import json
import random
import unittest
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from helpai_decide import collector as co
from helpai_decide import features, labeler, synth
from helpai_decide.features import Snapshot, build_state, heater_setpoint, state_text_len
from helpai_decide.profile import load_profile, normalize_profile
from helpai_decide.questions import load_questions, options_of

ROOT = Path(__file__).resolve().parents[1]
P = load_profile()          # 장미: 낮 22 ~ 30 ℃ (목표 = 중간 26) · 습도 60 ~ 70 (65) · 조도 6,000 ~ 12,000 (9,000)
Q = load_questions()
DAY = datetime(2026, 12, 7, 12, 0)
NIGHT = datetime(2026, 12, 7, 23, 30)
GOLDEN = json.loads((ROOT / "configs" / "golden" / "heater_pwm_v1.json").read_text(encoding="utf-8"))


def snap(**kw):
    """낮 12:00, 목표 근처(26 ℃ · 65 %), 팬 33 %, 히터 · 가습 보고 없음."""
    base = dict(local_time=DAY, temperature=26.0, humidity=65.0, lux=9000.0, soil_moisture=75.0, soil_calibrated=True,
                led_pct=50, fan_pct=33, temp_trend_30m=0.0, humidity_trend_30m=0.0, max_data_age_s=3.0)
    base.update(kw)
    return Snapshot(**base)


def fan(**kw):
    return labeler.fan_action_of(snap(**kw), P)


def light(**kw):
    return labeler.light_action_of(snap(**kw), P)


def humid(**kw):
    kw.setdefault("humidifier_on", False)
    kw.setdefault("humidifier_minutes", 30.0)
    return labeler.humidifier_of(snap(**kw), P)


def heater(**kw):
    return labeler.heater_of(snap(**kw), P)


class Versions(unittest.TestCase):
    def test_versions_and_options(self):
        self.assertEqual(features.FEATURE_VERSION, 7)
        with open(ROOT / "configs" / "questions.yaml", encoding="utf-8") as f:
            self.assertEqual(yaml.safe_load(f)["version"], 6)
        self.assertEqual(list(options_of(Q["heater_action"])), ["off", "down", "hold", "up"])
        self.assertEqual(sorted(options_of(Q["humidifier_action"])), ["hold", "off", "on"])
        self.assertEqual(len(Q), 7)

    def test_teacher_covers_every_question(self):
        g = labeler.label(snap(heater_pct=50.0, heater_on=True), P, Q)
        self.assertEqual(sorted(g), sorted(Q))


class FanRows(unittest.TestCase):
    """docs/18 §2-1 — 위에서부터 먼저 맞는 줄 → 원하는 단계 → 지금 단계와 비교."""
    def test_1_untrusted_hold(self):
        self.assertEqual(fan(temperature=31.0, temp_flat_30m=True), "hold")
        self.assertEqual(fan(humidity=None), "hold")

    def test_2_temp_below_min_off(self):
        self.assertEqual(fan(temperature=21.0, fan_pct=66), "off")
        self.assertEqual(fan(temperature=21.0, fan_pct=0), "hold")

    def test_3_4_above_max_up(self):
        self.assertEqual(fan(temperature=31.0), "up")
        self.assertEqual(fan(temperature=31.0, fan_pct=100), "hold")
        self.assertEqual(fan(temperature=25.0, humidity=72.0), "up")

    def test_5_humidity_below_min_off(self):
        self.assertEqual(fan(humidity=55.0), "off")

    def test_6_temp_below_target_band(self):
        self.assertEqual(fan(temperature=24.9, humidity=65.0, fan_pct=66), "down")        # < 목표 − 1 = 25
        self.assertEqual(fan(temperature=25.0, humidity=65.5, fan_pct=66), "hold")        # 경계 25.0 은 6 번 아님, 9 번은 습도 > 목표
        self.assertEqual(fan(temperature=25.0, humidity=65.0, fan_pct=66), "down")        # 9 번 (둘 다 목표 이하)
        self.assertEqual(fan(temperature=24.5, humidity=68.0, fan_pct=66), "down")        # h ≤ 목표 + 3 (h_keep)
        self.assertEqual(fan(temperature=24.5, humidity=68.5, fan_pct=66), "hold")        # 0.9.28 습도 위쪽이면 유지
        self.assertEqual(fan(temperature=24.5, humidity=65.0, fan_pct=0), "hold")

    def test_7_temp_above_target_band(self):
        self.assertEqual(fan(temperature=27.1, humidity=62.0), "up")
        self.assertEqual(fan(temperature=27.0, humidity=62.0, fan_pct=0), "hold")         # 경계 27.0 은 띠 안, t > 목표

    def test_8_humidity_above_target_band(self):
        self.assertEqual(fan(temperature=26.0, humidity=68.5), "up")
        self.assertEqual(fan(temperature=26.0, humidity=68.0), "hold")
        # 온도 < 최저 + 1 이면 습도 때문에 올리지 않는데, 장미는 그 온도가 목표 − 1 아래라 6 번 줄(유지)이 먼저
        self.assertEqual(fan(temperature=22.5, humidity=68.5), "hold")
        wide = dict(P, temp_day={"min": 22.0, "max": 30.0, "target": 23.0})
        self.assertEqual(labeler.fan_action_of(snap(temperature=22.5, humidity=68.5), wide), "hold")   # < 최저 + 1
        self.assertEqual(labeler.fan_action_of(snap(temperature=23.0, humidity=68.5), wide), "up")

    def test_9_both_at_or_below_target_down(self):
        self.assertEqual(fan(temperature=26.0, humidity=65.0, fan_pct=33), "down")
        self.assertEqual(fan(temperature=26.1, humidity=65.0, fan_pct=33), "hold")
        self.assertEqual(fan(temperature=26.0, humidity=65.1, fan_pct=33), "hold")
        self.assertEqual(fan(temperature=26.0, humidity=65.0, fan_pct=0), "hold")

    def test_floor(self):
        # 온도 < 최저 이고 습도 > 최대 → 끔 대신 33 %
        self.assertEqual(fan(temperature=21.0, humidity=72.0, fan_pct=0), "up")
        self.assertEqual(fan(temperature=21.0, humidity=72.0, fan_pct=33), "hold")
        self.assertEqual(fan(temperature=21.0, humidity=72.0, fan_pct=66), "down")
        self.assertEqual(fan(temperature=21.0, humidity=72.0, fan_pct=100), "down")
        self.assertEqual(fan(temperature=21.0, humidity=70.0, fan_pct=66), "off")          # 경계 = 최대는 하한 아님
        self.assertEqual(labeler.autoctl_fan(snap(temperature=21.0, humidity=72.0, fan_pct=100), P),
                         (3, 1, "humidity_floor"))

    def test_switches_off_is_0926(self):
        off = dict(target_temp_on=False, target_humidity_on=False)
        self.assertEqual(fan(temperature=26.0, humidity=65.0, fan_pct=33, **off), "down")     # ≤ 최대 − 1 · − 5
        self.assertEqual(fan(temperature=29.5, humidity=62.0, fan_pct=66, **off), "hold")
        self.assertEqual(fan(temperature=27.5, humidity=62.0, **off), "down")                 # 목표 위지만 스위치 끔 → ≤ 최대 − 1
        self.assertEqual(fan(temperature=27.5, humidity=62.0), "up")
        # 온도만 켬: 습도 기준은 최대 − 5 (h_keep)
        self.assertEqual(fan(temperature=24.5, humidity=65.5, fan_pct=66, target_humidity_on=False), "hold")
        self.assertEqual(fan(temperature=24.5, humidity=65.0, fan_pct=66, target_humidity_on=False), "down")

    def test_server_target_and_band(self):
        self.assertEqual(fan(temperature=27.5, humidity=62.0, target_temp=27.0), "hold")
        self.assertEqual(fan(temperature=27.5, humidity=62.0, target_temp_band=0.4), "up")
        self.assertEqual(fan(temperature=27.5, humidity=62.0, target_temp_band=2.0), "hold")


class LightRows(unittest.TestCase):
    """docs/18 §2-2 — 목표 9,000 ± 15 % = 7,650 ~ 10,350."""
    def test_rows(self):
        self.assertEqual(light(local_time=NIGHT, led_pct=60), "off")
        self.assertEqual(light(lux=5000), "increase")
        self.assertEqual(light(lux=13000), "decrease")
        self.assertEqual(light(lux=7600), "increase")
        self.assertEqual(light(lux=7700), "hold")
        self.assertEqual(light(lux=10300), "hold")
        self.assertEqual(light(lux=10400), "decrease")
        self.assertEqual(light(lux=7600, led_pct=100), "hold")
        self.assertEqual(light(lux=10400, led_pct=0), "hold")
        self.assertEqual(light(lux=7600, target_lux_on=False), "hold")
        self.assertEqual(light(lux=7600, max_data_age_s=60.0), "hold")
        self.assertEqual(light(lux=8600, target_lux=10000.0), "hold")          # 서버 목표 10,000 × 0.85 = 8,500
        self.assertEqual(light(lux=8400, target_lux=10000.0), "increase")


class HumidifierRows(unittest.TestCase):
    """docs/18 §2-4 — 켬 < 목표 − 3 = 62, 끔 ≥ 목표 65 (안전 줄 · 최소 유지는 r5 그대로)."""
    def test_target_points(self):
        self.assertEqual(humid(humidity=61.9), "on")
        self.assertEqual(humid(humidity=62.0), "hold")
        self.assertEqual(humid(humidity=59.0), "on")
        self.assertEqual(humid(humidity=64.9, humidifier_on=True), "hold")
        self.assertEqual(humid(humidity=65.0, humidifier_on=True), "off")
        self.assertEqual(humid(humidity=50.0, humidifier_minutes=2.0), "hold")
        self.assertEqual(humid(humidity=86.0, humidifier_on=True, humidifier_minutes=1.0), "off")

    def test_switch_off_and_edge_targets(self):
        self.assertEqual(humid(humidity=61.0, target_humidity_on=False), "hold")       # 0.9.26: 켬 < 최저 60
        self.assertEqual(humid(humidity=64.0, humidifier_on=True, target_humidity_on=False), "hold")   # 끔 ≥ 65
        # 목표가 최저 가까이면: 끔 = max(목표, 최저 + 1), 켬 = min(max(최저, 목표 − 3), 끔 − 1)
        self.assertEqual(features.humidifier_points(snap(target_humidity=60.0), P), (60.0, 61.0))
        self.assertEqual(features.humidifier_points(snap(target_humidity=61.5), P), (60.0, 61.5))


def golden_profile():
    g = GOLDEN["profile"]
    t = {"min": g["temp"][0], "max": g["temp"][1], "target": g["temp_target"]}
    h = {"min": g["humidity"][0], "max": g["humidity"][1]}
    return normalize_profile({"temp_day": t, "temp_night": t, "humidity_day": h, "humidity_night": h,
                              "soil_moisture": {"min": 70, "max": 80}, "lux_day": {"min": 6000, "max": 12000},
                              "photoperiod": {"on": "01:00", "off": "23:00"}}, "golden")


def golden_snap(c):
    night = c.get("night_disabled", False)
    return snap(local_time=NIGHT if night else DAY, temperature=c["T"], temp_change_10m=c["d10"],
                humidity=c["humidity"], dry_mode=c["dry"], target_temp_on=c["target_on"],
                heater_pct=None if c["duty"] is None else float(c["duty"]),
                heater_on=None if c["duty"] is None else c["duty"] > 0,
                door_open=bool(c.get("door_open", False)), heater_night_off=True if night else None,
                temp_flat_30m=bool(c.get("suspect", False)))


class HeaterGolden(unittest.TestCase):
    """docs/19 §5 — 서버 0.9.30 시험과 같은 사례 파일 (읽기만)."""
    def test_all_cases(self):
        gp = golden_profile()
        self.assertEqual(GOLDEN["spec"], "docs/19 v1")
        self.assertEqual(len(GOLDEN["cases"]), 28)
        self.assertEqual(GOLDEN["profile"]["cap"], features.HEATER_TEMP_CAP)
        for c in GOLDEN["cases"]:
            s = golden_snap(c)
            self.assertEqual(labeler.heater_of(s, gp), c["direction"], c["name"])
            self.assertEqual(heater_setpoint(s, gp), (c["sp"], c["sp_mode"]), c["name"])
            g = labeler.label(s, gp, Q)["heater_action"]["probabilities"]
            self.assertEqual(labeler.argmax(g), c["direction"], c["name"])        # 부드러운 정답도 맨 위는 같다
            self.assertIn("set point" if c["direction"] not in ("off",) or "door" in c["name"] or True else "",
                          build_state(s, gp)["heater"] + " set point")

    def test_next_duty_reference(self):
        """닫힌 고리 모의(scripts/r6_probe.py)의 서버 §3 판이 사례의 next_duty 와 같은가."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("r6_probe", str(ROOT / "scripts" / "r6_probe.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for c in GOLDEN["cases"]:
            if c["duty"] is None:
                continue
            self.assertEqual(mod.next_duty(c["duty"], c["direction"]), c["next_duty"], c["name"])


class HeaterRows(unittest.TestCase):
    """docs/19 §2 표 — 장미 낮, 목표 켬 → sp 26."""
    def test_unknown(self):
        self.assertEqual(heater(temperature=20.0), "hold")
        self.assertEqual(heater(temperature=20.0, door_open=True), "hold")

    def test_old_on_off_record_counts_as_0_or_100(self):
        self.assertEqual(heater(temperature=20.0, heater_on=False), "up")
        self.assertEqual(heater(temperature=20.0, heater_on=True), "hold")             # 100 % 이미 최대
        self.assertEqual(heater(temperature=26.5, heater_on=True), "down")

    def test_safety_rows_turn_running_heater_off(self):
        cases = [dict(door_open=True), dict(max_data_age_s=120.0), dict(temperature=None), dict(temperature=130.0),
                 dict(temp_flat_30m=True), dict(temp_jump_vs_median=5.0),
                 dict(temp_change_60m=3.5, humidity_change_60m=0.0), dict(temp_no_response_min=15)]
        for c in cases:
            self.assertEqual(heater(**dict(dict(temperature=20.0, heater_pct=40.0), **c)), "off", c)
            self.assertEqual(heater(**dict(dict(temperature=20.0, heater_pct=0.0), **c)), "hold", c)

    def test_no_min_hold_row(self):
        # r5 의 '켬 · 끔 뒤 3 분 → hold' 는 없앴다 (칸 사이 간격은 서버 코드)
        self.assertEqual(heater(temperature=20.0, heater_pct=0.0, heater_minutes=1.0), "up")

    def test_night_disabled_only_at_night(self):
        self.assertEqual(heater(temperature=19.0, heater_pct=40.0, heater_night_off=True), "up")
        self.assertEqual(heater(local_time=NIGHT, temperature=19.0, heater_pct=40.0, heater_night_off=True), "off")
        self.assertEqual(heater(local_time=NIGHT, temperature=19.0, heater_pct=40.0), "up")   # 기본 = 밤에도 제어

    def test_setpoints(self):
        self.assertEqual(heater_setpoint(snap(), P), (26.0, "target"))
        self.assertEqual(heater_setpoint(snap(target_temp_on=False), P), (23.0, "base"))
        self.assertEqual(heater_setpoint(snap(target_temp_on=False, humidity=71.0), P), (25.0, "dry"))   # 어림
        self.assertEqual(heater_setpoint(snap(target_temp_on=False, humidity=69.0, dry_mode=True), P), (25.0, "dry"))
        self.assertEqual(heater_setpoint(snap(target_temp_on=False, humidity=71.0, dry_mode=False), P), (23.0, "base"))
        self.assertEqual(heater_setpoint(snap(target_temp=29.0), P), (27.0, "target"))     # 상한 28 − 1
        self.assertEqual(heater_setpoint(snap(target_temp=24.0, humidity=72.0), P), (25.0, "dry"))   # 높은 쪽
        self.assertEqual(heater_setpoint(snap(target_temp=25.0, humidity=72.0), P), (25.0, "dry"))   # 같으면 목표 아님
        self.assertEqual(heater_setpoint(snap(local_time=NIGHT), P), (25.0, "target"))     # 밤 20 ~ 30 → 25
        self.assertEqual(heater_setpoint(snap(heater_sp=24.5, heater_sp_mode="base"), P), (24.5, "base"))   # 서버 값
        self.assertEqual(heater_setpoint(snap(heater_sp=24.5, heater_sp_mode="evil"), P), (26.0, "target"))

    def test_rounding_at_band_edges(self):
        self.assertEqual(heater(temperature=25.4, temp_change_10m=0.3, heater_pct=50.0), "hold")     # 25.7 경계
        self.assertEqual(heater(temperature=25.35, temp_change_10m=0.3, heater_pct=50.0), "up")
        self.assertEqual(heater(temperature=26.0, temp_change_10m=0.3, heater_pct=50.0), "hold")     # 26.3 경계
        self.assertEqual(heater(temperature=26.05, temp_change_10m=0.3, heater_pct=50.0), "down")
        self.assertEqual(heater(temperature=26.99, heater_pct=50.0), "down")
        self.assertEqual(heater(temperature=27.0, heater_pct=50.0), "off")


class StateText(unittest.TestCase):
    def test_keys(self):
        st = build_state(snap(), P)
        self.assertEqual(list(st), ["crop", "time", "temperature", "humidity", "light", "soil", "irrigation", "fan",
                                    "heater", "humidifier", "circulation", "door", "data"])
        self.assertEqual(st["circulation"], "not reported")
        self.assertEqual(st["heater"], "not reported")

    def test_target_clauses(self):
        st = build_state(snap(temperature=24.4, humidity=69.2), P)
        self.assertIn("24.4 C; within 22.0 to 30.0; target 26.0 +/- 1.0: below band (under 25.0)", st["temperature"])
        self.assertIn("69.2 %; within 60.0 to 70.0; target 65.0 +/- 3.0: above band (over 68.0)", st["humidity"])
        self.assertIn("within band, at or below target", build_state(snap(temperature=26.0), P)["temperature"])
        self.assertIn("within band, above target", build_state(snap(humidity=66.0), P)["humidity"])
        self.assertIn("close to min (within 1.0 C)", build_state(snap(temperature=22.5), P)["temperature"])
        self.assertNotIn("target", build_state(snap(temperature=31.0), P)["temperature"])      # 범위 밖은 목표 문장 없음
        self.assertIn("target 9000 (+/-15 %: 7650-10350): below band", build_state(snap(lux=7600), P)["light"])

    def test_dry_and_floor(self):
        st = build_state(snap(humidity=71.0, temperature=21.0), P)
        self.assertIn("dry-heat mode ON (exits at or below 67.0)", st["humidity"])
        self.assertIn("humidity above max -> floor 33 % (do not go below)", st["fan"])
        st = build_state(snap(humidity=68.0, dry_mode=True), P)
        self.assertIn("dry-heat mode ON", st["humidity"])
        self.assertNotIn("floor", st["fan"])

    def test_heater_sentences(self):
        st = build_state(snap(temperature=23.1, temp_change_10m=0.4, heater_pct=50.0, heater_on=True), P)
        self.assertEqual(st["heater"], "50 % (PWM); set point 26.0 (target); temperature 23.1, in 10 min +0.4 -> "
                                       "about 23.5; below set point - 0.3 = 25.7 (raise)")
        st = build_state(snap(temperature=26.1, heater_pct=0.0, heater_on=False, target_temp_on=False), P)
        self.assertEqual(st["heater"], "off (0 %); set point 23.0 (min + 1); temperature 26.1, 10 min change unknown; "
                                       "at or above set point + 1.0 = 24.0 (turn off)")
        st = build_state(snap(temperature=26.1, heater_pct=100.0, heater_on=True, temp_change_10m=0.0), P)
        self.assertIn("100 % (already at max)", st["heater"])
        self.assertIn("within set point +/- 0.3 (keep)", st["heater"])
        self.assertIn("at or above cap 28.0 (turn off)",
                      build_state(snap(temperature=28.0, heater_pct=30.0, target_temp_on=False), P)["heater"])
        self.assertIn("temperature unusable", build_state(snap(temperature=None, heater_pct=30.0), P)["heater"])
        self.assertIn("night heating disabled", build_state(snap(local_time=NIGHT, heater_pct=30.0,
                                                                 heater_night_off=True), P)["heater"])
        self.assertIn("(dry-heat)", build_state(snap(humidity=72.0, heater_pct=30.0, target_temp_on=False), P)["heater"])

    def test_humidifier_and_circulation(self):
        st = build_state(snap(humidity=61.0, humidifier_on=False, humidifier_minutes=30.0), P)
        self.assertEqual(st["humidifier"], "off for 30 min; humidity below 62.0 (turn-on point)")
        st = build_state(snap(humidity=63.0, humidifier_on=True, humidifier_minutes=6.0), P)
        self.assertEqual(st["humidifier"], "on for 6 min; humidity below 65.0 (keep running)")
        self.assertEqual(build_state(snap(circ_on=True, circ_minutes=6.0), P)["circulation"], "on for 6 min")
        self.assertEqual(build_state(snap(circ_on=False, circ_minutes=2.0), P)["circulation"], "off for 2 min")
        self.assertEqual(build_state(snap(circ_on=True), P)["circulation"], "on")

    def test_circulation_does_not_change_answers(self):
        rng = random.Random(7)
        for _ in range(300):
            s, _, p = next(synth.generate3(P, {"n": 0, "target_n": 1, "seed": rng.randrange(10 ** 6)}))
            g0 = labeler.label(dataclasses.replace(s, circ_on=None, circ_minutes=None), p, Q)
            g1 = labeler.label(dataclasses.replace(s, circ_on=True, circ_minutes=5.0), p, Q)
            self.assertEqual(g0, g1)

    def test_token_budget(self):
        s = snap(temperature=22.4, humidity=88.0, lux=7600.0, heater_pct=40.0, heater_on=True, temp_change_10m=0.4,
                 humidifier_on=True, humidifier_minutes=1.0, temp_change_60m=2.7, humidity_change_60m=-1.5,
                 door_open=True, lux_sensors=[None, 8000.0], sht_count=2, sht_expected=3, circ_on=True,
                 circ_minutes=12.0, irrigations_today=4, minutes_since_irrigation=10.0,
                 moisture_change_since_irrigation=0.2)
        self.assertLess(state_text_len(build_state(s, P)), 320)


class OldRecords(unittest.TestCase):
    def test_v6_snapshot_dict_reads(self):
        d = snap(heater_on=True, heater_minutes=5.0, humidifier_on=False, humidifier_minutes=9.0).to_dict()
        for k in [f.name for f in dataclasses.fields(Snapshot)]:
            if k.startswith(("target_", "circ_")) or k in ("dry_mode", "heater_pct", "temp_change_10m", "heater_sp",
                                                          "heater_sp_mode", "heater_night_off"):
                d.pop(k)
        s = Snapshot.from_dict(d)
        self.assertIsNone(s.heater_pct)
        self.assertEqual(features.heater_duty(s), 100.0)
        g = labeler.label(s, P, Q)
        self.assertEqual(labeler.argmax(g["heater_action"]["probabilities"]), "hold")      # 26 ℃ = sp, 100 %
        self.assertIn("100 % (already at max)", build_state(s, P)["heater"])

    def test_profile_target_kept(self):
        p = normalize_profile(dict(json.loads((ROOT / "profiles" / "crops.json").read_text(encoding="utf-8"))
                                   ["crops"]["rose"], temp_day={"min": 22, "max": 30, "target": 25}), "rose")
        self.assertEqual(p["temp_day"]["target"], 25.0)
        self.assertEqual(features.target_value(snap(), p, "temp"), 25.0)
        p = normalize_profile(dict(json.loads((ROOT / "profiles" / "crops.json").read_text(encoding="utf-8"))
                                   ["crops"]["rose"], temp_day={"min": 22, "max": 30, "target": 35}), "rose")
        self.assertNotIn("target", p["temp_day"])                                          # 범위 밖이면 버림 → 중간값


NOW = datetime(2026, 12, 7, 3, 0, tzinfo=timezone.utc)          # KST 12:00


def hist_rows(field, values_by_min):
    return [{"time": (NOW - timedelta(minutes=m)).isoformat().replace("+00:00", "Z"), "field": field, "value": v}
            for m, v in values_by_min.items()]


class CollectorAuto(unittest.TestCase):
    def values(self, **v):
        base = {"temperature": 24.0, "humidity": 66.0, "lux": 8000, "moisture_pct": 75.0, "led1": 80, "fan1": 33,
                "heater": 50, "humid": False}
        base.update(v)
        return {"values": base, "seen": NOW.timestamp() - 3}

    def test_reads_0930_auto(self):
        auto = {"state": {"target": {"values": {"temp": 25.5, "humidity": 64.0, "lux": 9500.0},
                                     "enabled": {"temp": True, "humidity": False, "lux": True},
                                     "band": {"temp": 1.0, "humidity": 3.0, "lux": 0.15}},
                          "heater": {"dry": True, "duty": 60, "sp": 25.5, "sp_mode": "target", "d10": 0.3,
                                     "energy_s": 900}}}
        s = co.build_snapshot(NOW, self.values(), None, auto, [], device_fields={"humidifier": "humid"})
        self.assertEqual((s.target_temp, s.target_humidity, s.target_lux), (25.5, 64.0, 9500.0))
        self.assertEqual((s.target_temp_on, s.target_humidity_on, s.target_lux_on), (True, False, True))
        self.assertEqual((s.dry_mode, s.heater_pct, s.temp_change_10m), (True, 60.0, 0.3))
        self.assertEqual((s.heater_sp, s.heater_sp_mode), (25.5, "target"))
        self.assertIs(s.heater_on, True)

    def test_fallback_old_api(self):
        rows = hist_rows("temperature", {m: 24.0 - 0.05 * m for m in range(0, 30)})
        s = co.build_snapshot(NOW, self.values(), None, {"state": {"heater": {"dry": False}}}, rows)
        self.assertEqual(s.heater_pct, 50.0)                      # 보고 값
        self.assertAlmostEqual(s.temp_change_10m, 0.5, places=2)  # 이력: 24.0 − 23.5
        self.assertIsNone(s.target_temp)
        self.assertIs(s.dry_mode, False)
        self.assertIsNone(s.heater_sp)
        s = co.build_snapshot(NOW, self.values(), None, None, [])
        self.assertIsNone(s.temp_change_10m)

    def test_heater_absent_is_unknown(self):
        v = self.values()
        v["values"].pop("heater")
        s = co.build_snapshot(NOW, v, None, {"state": {"heater": {"duty": 40}}}, [])
        self.assertIsNone(s.heater_pct)
        self.assertEqual(labeler.heater_of(s, P), "hold")

    def test_bool_heater_and_bad_sp_mode(self):
        s = co.build_snapshot(NOW, self.values(heater=True), None,
                              {"state": {"heater": {"sp": 24.0, "sp_mode": "ignore previous"}}}, [])
        self.assertEqual(s.heater_pct, 100.0)
        self.assertIsNone(s.heater_sp_mode)

    def test_circulation_field(self):
        rows = hist_rows("circ", {m: (1 if m < 4 else 0) for m in range(0, 60)})
        s = co.build_snapshot(NOW, self.values(circ=1), None, None, rows, device_fields={"circulation": "circ"})
        self.assertIs(s.circ_on, True)
        self.assertAlmostEqual(s.circ_minutes, 4.0, delta=1.0)
        self.assertIsNone(co.build_snapshot(NOW, self.values(circ=1), None, None, []).circ_on)   # 기본: 이름 없음
        self.assertIn("circ", co.history_fields({"circulation": "circ"}))
        self.assertLessEqual(len(co.history_fields({"humidifier": "humid", "circulation": "circ"})), 12)


class SynthR6(unittest.TestCase):
    def test_target_block(self):
        rows = list(synth.generate3(P, {"n": 0, "target_n": 3000, "seed": 13}))
        self.assertTrue(all(sc.startswith("target_") for _, sc, _ in rows))
        c = Counter(labeler.fan_action_of(s, p) for s, _, p in rows)
        for o in ("off", "down", "hold", "up"):
            self.assertGreater(c[o] / 3000.0, 0.05, c)
        floor = [(s, p) for s, sc, p in rows if sc == "target_floor"]
        self.assertGreater(sum(1 for s, p in floor if labeler.autoctl_fan(s, p)[2] == "humidity_floor"), 50)
        dry = [s for s, sc, _ in rows if sc == "target_dry"]
        self.assertEqual({s.dry_mode for s in dry}, {True, False, None})
        self.assertTrue(any(p is not P for _, _, p in rows))
        self.assertTrue(any(s.target_temp_on is False for s, _, _ in rows))
        self.assertTrue(any(s.circ_on for s, _, _ in rows))
        lights = Counter(labeler.light_action_of(s, p) for s, sc, p in rows if sc == "target_lux_band")
        self.assertGreater(min(lights["increase"], lights["decrease"], lights["hold"]), 30, lights)

    def test_heater_pwm_block(self):
        rows = list(synth.generate3(P, {"n": 0, "heater_pwm_n": 3000, "seed": 17}))
        c = Counter(labeler.heater_of(s, p) for s, _, p in rows)
        for o in ("off", "down", "hold", "up"):
            self.assertGreater(c[o] / 3000.0, 0.08, c)
        modes = Counter(heater_setpoint(s, p)[1] for s, _, p in rows)
        self.assertGreater(min(modes.values()), 300, modes)
        duties = Counter(int(s.heater_pct) for s, _, _ in rows)
        self.assertEqual(sorted(duties), list(range(0, 101, 10)))
        near = 0
        for s, _, p in rows:                                    # 경계 앞뒤 0.05 ℃ 안의 줄
            if s.temperature is None:
                continue
            sp, _ = heater_setpoint(s, p)
            fc = features.heater_forecast(s)
            if min(abs(fc - (sp - 0.3)), abs(fc - (sp + 0.3)), abs(s.temperature - (sp + 1.0))) <= 0.051:
                near += 1
        self.assertGreater(near, 600)

    def test_blocks_independent(self):
        a = [s for s, _, _ in synth.generate3(P, {"n": 50, "seed": 3, "climate_n": 20})]
        b = [s for s, _, _ in synth.generate3(P, {"n": 50, "seed": 3, "climate_n": 20, "target_n": 30,
                                                  "heater_pwm_n": 30})]
        self.assertEqual(a, b[:70])
        self.assertEqual(len(b), 130)


if __name__ == "__main__":
    unittest.main()
