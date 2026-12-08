# -*- coding: utf-8 -*-
"""
핵심 모듈 시험 (의존성: pyyaml 만). 실행: python -m unittest discover -s tests -t .
교사 라벨 기준 = 서버 api autoctl (docs/05). 장미 crops.json: 온도 낮 22~30 · 밤 20~30 · 습도 60~70 · 토양 70~80 · 조도 6000~12000 · 01:00~23:00 (2026-12-03 서버 변경 반영).
"""
import json
import random
import unittest
from datetime import datetime

from helpai_decide import calibration as cal
from helpai_decide import labeler, synth
from helpai_decide.features import (FEATURE_VERSION, Snapshot, build_state, nearest_step, sensor_stuck,
                                    soil_calibrated_from_status)
from helpai_decide.profile import is_light_period, load_profile
from helpai_decide.questions import load_questions, options_of, questions_sha256, validate_question

P = load_profile()
Q = load_questions()
DAY = datetime(2026, 6, 10, 14, 10)
NIGHT = datetime(2026, 6, 10, 23, 30)


def snap(**kw):
    base = dict(local_time=DAY, temperature=24.0, humidity=66.0, lux=8000, soil_moisture=75.0, soil_calibrated=True,
                led_pct=50, fan_pct=33, irrigations_today=0, minutes_since_irrigation=None,
                temp_trend_30m=0.0, humidity_trend_30m=0.0, max_data_age_s=5)
    base.update(kw)
    return Snapshot(**base)


# r6: 목표 추종 스위치를 끈 행 = 0.9.26 범위 끝 규칙 (+ 0.9.29 습도 하한). 켠 규칙은 tests/test_r6_target.py
OFF = dict(target_temp_on=False, target_humidity_on=False, target_lux_on=False)


def top(probs):
    return labeler.argmax(probs)


def hard(name, **kw):
    return labeler.HARD[name][1](snap(**kw), P)


class ProfileTest(unittest.TestCase):
    def test_crops_json(self):
        self.assertEqual(P["temp_day"], {"min": 22.0, "max": 30.0})
        self.assertEqual(P["humidity_day"], {"min": 60.0, "max": 70.0})
        self.assertEqual(P["temp_night"], {"min": 20.0, "max": 30.0})
        self.assertEqual(P["soil_moisture"], {"min": 70.0, "max": 80.0})
        self.assertEqual((P["photoperiod"]["on_min"], P["photoperiod"]["off_min"]), (60, 1380))

    def test_photoperiod(self):
        self.assertTrue(is_light_period(DAY, P))
        self.assertTrue(is_light_period(datetime(2026, 6, 10, 1, 0), P))
        self.assertFalse(is_light_period(NIGHT, P))
        self.assertFalse(is_light_period(datetime(2026, 6, 10, 0, 59), P))


class FeatureTest(unittest.TestCase):
    def test_state_keys_fixed(self):
        st = build_state(snap(), P)
        self.assertEqual(list(st), ["crop", "time", "temperature", "humidity", "light", "soil", "irrigation", "fan",
                                    "heater", "humidifier", "circulation", "door", "data"])   # FEATURE_VERSION 7 (r6)
        self.assertEqual(FEATURE_VERSION, 7)                 # r6: 목표 추종 · 히터 PWM · 순환팬 (docs/18 §3 · docs/19 §4)

    def test_sentences(self):
        self.assertIn("above max 30.0 by 1.2", build_state(snap(temperature=31.2), P)["temperature"])
        self.assertIn("close to max (within 1.0 C)", build_state(snap(temperature=29.5, **OFF), P)["temperature"])
        self.assertIn("within 22.0 to 30.0; flat", build_state(snap(temperature=24.0, **OFF), P)["temperature"])
        self.assertIn("below min 60.0 by 13.0", build_state(snap(humidity=47.0), P)["humidity"])
        self.assertIn("close to max (within 5.0 %)", build_state(snap(humidity=66.0, **OFF), P)["humidity"])
        self.assertIn("NOT calibrated", build_state(snap(soil_calibrated=False), P)["soil"])
        self.assertIn("calibration unknown", build_state(snap(soil_calibrated=None), P)["soil"])
        self.assertIn("not used at night", build_state(snap(local_time=NIGHT), P)["light"])
        self.assertIn("night", build_state(snap(local_time=NIGHT), P)["time"])
        self.assertIn("STALE", build_state(snap(max_data_age_s=31), P)["data"])
        self.assertIn("already at max", build_state(snap(fan_pct=100), P)["fan"])

    def test_irrigation_sentence(self):
        s = build_state(snap(irrigations_today=4, minutes_since_irrigation=10), P)["irrigation"]
        self.assertIn("4 of 4", s)
        self.assertIn("daily limit reached", s)
        self.assertIn("60 min wait NOT passed", s)
        s = build_state(snap(irrigations_today=1, minutes_since_irrigation=12, moisture_change_since_irrigation=0.2),
                        P)["irrigation"]
        self.assertIn("did NOT rise", s)

    def test_helpers(self):
        self.assertEqual([nearest_step(v) for v in (None, 0, 20, 50, 80, 100)], [0, 0, 1, 2, 2, 3])
        self.assertIs(soil_calibrated_from_status(22520, 11100), False)
        self.assertIs(soil_calibrated_from_status(21000, 11100), True)
        self.assertIsNone(soil_calibrated_from_status(None, 11100))
        s = snap(temperature=None, soil_calibrated=None)
        self.assertEqual(Snapshot.from_dict(s.to_dict()), s)


class FanTest(unittest.TestCase):
    """autoctl 배기팬: 0→33→66→100, 위에서부터 처음 맞는 조건."""
    def test_rules(self):
        self.assertEqual(hard("fan_action", **OFF, temperature=31.0), "up")
        self.assertEqual(hard("fan_action", **OFF, temperature=31.0, fan_pct=100), "hold")      # 이미 최대
        self.assertEqual(hard("fan_action", **OFF, temperature=21.0, fan_pct=66), "off")
        self.assertEqual(hard("fan_action", **OFF, temperature=21.0, fan_pct=0), "hold")        # 이미 꺼짐
        self.assertEqual(hard("fan_action", **OFF, humidity=72.0), "up")
        self.assertEqual(hard("fan_action", **OFF, humidity=55.0), "off")
        self.assertEqual(hard("fan_action", **OFF, humidity=62.0, fan_pct=66), "down")          # 범위 안으로 돌아옴
        self.assertEqual(hard("fan_action", **OFF, temperature=29.5, humidity=62.0, fan_pct=66), "hold")   # 최고 − 1 안
        self.assertEqual(hard("fan_action", **OFF, humidity=66.0), "hold")                       # 습도 최고 − 5 안
        self.assertEqual(hard("fan_action", **OFF, humidity=62.0, fan_pct=0), "hold")            # 0 에서 더 못 내림
        self.assertEqual(hard("fan_action", **OFF, temperature=31.0, humidity=55.0), "up")       # 온도 우선
        self.assertEqual(hard("fan_action", **OFF, temperature=None), "hold")                    # 값 없음 → 유지

    def test_target(self):
        s = snap(fan_pct=33)
        self.assertEqual([labeler.fan_target(s, a) for a in ("off", "down", "hold", "up")], [0, 0, 33, 66])

    def test_soft_at_boundary(self):
        p = labeler.soft_label("fan_action", snap(temperature=30.1, humidity=62.0, **OFF), P)
        self.assertAlmostEqual(p["up"], 0.7)
        self.assertAlmostEqual(p["hold"], 0.3)
        self.assertEqual(labeler.soft_label("fan_action", snap(temperature=24.0, humidity=67.5, **OFF), P)["hold"], 1.0)


class LightTest(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(hard("light_action", **OFF, local_time=NIGHT, led_pct=60), "off")
        self.assertEqual(hard("light_action", **OFF, local_time=NIGHT, led_pct=0), "off")
        self.assertEqual(hard("light_action", **OFF, lux=3000), "increase")
        self.assertEqual(hard("light_action", **OFF, lux=3000, led_pct=100), "hold")
        self.assertEqual(hard("light_action", **OFF, lux=14000), "decrease")
        self.assertEqual(hard("light_action", **OFF, lux=14000, led_pct=0), "hold")
        self.assertEqual(hard("light_action", **OFF, lux=None), "hold")
        self.assertEqual(hard("light_action", **OFF, lux=9000), "hold")


class IrrigationTest(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(hard("irrigate_now", soil_moisture=25.0), "true")
        self.assertEqual(hard("irrigate_now", soil_moisture=25.0, soil_calibrated=False), "false")
        self.assertEqual(hard("irrigate_now", soil_moisture=25.0, soil_calibrated=None), "false")
        self.assertEqual(hard("irrigate_now", soil_moisture=25.0, soil_sensor_ok=False), "false")
        self.assertEqual(hard("irrigate_now", soil_moisture=25.0, irrigations_today=4), "false")
        self.assertEqual(hard("irrigate_now", soil_moisture=25.0, irrigations_today=1, minutes_since_irrigation=30),
                         "false")
        self.assertEqual(hard("irrigate_now", soil_moisture=25.0, irrigations_today=1, minutes_since_irrigation=61),
                         "true")
        self.assertEqual(hard("irrigate_now", soil_moisture=25.0, pump_on=True), "false")
        self.assertEqual(hard("irrigate_now", soil_moisture=75.0), "false")
        self.assertEqual(hard("irrigate_now", soil_moisture=66.0), "true")      # 12-03 범위: 옛 범위로는 과습, 새 범위로는 건조
        self.assertEqual(hard("irrigate_now", soil_moisture=25.0, local_time=NIGHT), "true")   # 하루 종일


class StressSuspectTest(unittest.TestCase):
    def test_stress(self):
        self.assertEqual(hard("plant_stress"), "none")
        self.assertEqual(hard("plant_stress", humidity=50.0), "mild")
        self.assertEqual(hard("plant_stress", soil_moisture=85.0), "mild")
        self.assertEqual(hard("plant_stress", lux=3000, led_pct=100), "mild")
        self.assertEqual(hard("plant_stress", temperature=31.0), "moderate")
        self.assertEqual(hard("plant_stress", soil_moisture=25.0, irrigations_today=4), "moderate")
        self.assertEqual(hard("plant_stress", temperature=33.5), "severe")
        self.assertEqual(hard("plant_stress", temperature=18.5), "severe")

    def test_stress_reasons(self):
        R = lambda **kw: labeler.stress_reasons(snap(**kw), P)
        self.assertEqual(R(), [])
        self.assertEqual(R(temperature=18.5),
                         [{"code": "temp_low", "level": "severe", "value": 18.5, "limit": 22.0, "phase": "day"}])
        self.assertEqual(R(temperature=31.0)[0]["code"], "temp_high")
        self.assertEqual(R(temperature=31.0)[0]["level"], "moderate")
        self.assertEqual(R(temperature=19.0, local_time=NIGHT)[0]["phase"], "night")
        self.assertEqual([x["code"] for x in R(temperature=18.6, soil_moisture=86.0)], ["temp_low", "soil_wet"])
        self.assertEqual(R(soil_moisture=86.0, soil_calibrated=None), [])         # 보정 모르면 과습으로 안 봄
        self.assertEqual(R(soil_moisture=25.0, irrigations_today=4)[0],
                         {"code": "dry_no_water_left", "level": "moderate", "value": 25.0, "limit": 70.0,
                          "irrigations_today": 4})
        self.assertEqual(R(humidity=75.0)[0]["code"], "humidity_high")
        self.assertEqual(R(humidity=50.0)[0]["code"], "humidity_low")
        self.assertEqual(R(lux=3000, led_pct=100)[0]["code"], "lux_low_led_max")
        self.assertEqual(R(lux=14000, led_pct=0)[0]["code"], "lux_high_led_off")
        self.assertEqual(R(lux=3000, led_pct=100, local_time=NIGHT), [])          # 밤에는 조도를 안 본다
        json.dumps(R(temperature=18.6, humidity=50.0, soil_moisture=86.0, lux=3000, led_pct=100))

    def test_stress_reasons_match_stress_of(self):
        """이유 목록의 가장 높은 단계 == stress_of (정답 라벨과 근거가 어긋나지 않게)."""
        rnd = random.Random(20261204)                      # 2026-12-08: 서버 수집기 시험을 옮김 (r6 교체)
        rank = {v: i for i, v in enumerate(labeler.STRESS)}
        for _ in range(2000):
            s = snap(local_time=rnd.choice([DAY, NIGHT]),
                     temperature=rnd.choice([None, round(rnd.uniform(14, 38), 1), 18.99, 19.0, 22.0, 30.0, 33.0, 33.01]),
                     humidity=rnd.choice([None, round(rnd.uniform(40, 90), 1), 60.0, 70.0]),
                     lux=rnd.choice([None, rnd.uniform(0, 16000), 6000, 12000]),
                     soil_moisture=rnd.choice([None, round(rnd.uniform(10, 95), 1), 30.0, 60.0]),
                     soil_calibrated=rnd.choice([True, False, None]),
                     led_pct=rnd.choice([None, 0, 50, 100]), irrigations_today=rnd.choice([0, 3, 4, 5]))
            rs = labeler.stress_reasons(s, P)
            got = max((rank[x["level"]] for x in rs), default=0)
            self.assertEqual(labeler.STRESS[got], labeler.stress_of(s, P), (s, rs))

    def test_suspect(self):
        R = lambda **kw: labeler.suspect_reasons(snap(**kw), P)
        self.assertEqual(R(), [])
        self.assertIn("stale", R(max_data_age_s=31))
        self.assertIn("missing_temp_humidity", R(humidity=None))
        self.assertIn("missing_lux", R(lux=None))
        self.assertEqual(R(lux=None, local_time=NIGHT), [])             # 밤에는 조도를 안 본다
        self.assertIn("soil_sensor", R(soil_sensor_ok=False, soil_moisture=None))
        self.assertIn("stuck_temperature", R(temp_flat_30m=True))
        self.assertIn("led_high_lux_low", R(led_pct=100, lux=545))
        self.assertIn("no_rise_after_watering", R(irrigations_today=1, minutes_since_irrigation=15,
                                                  moisture_change_since_irrigation=0.3))

    def test_sensor_stuck_needs_both(self):
        same, moving = [21.4] * 30, [45.0 + 0.1 * (i % 3) for i in range(30)]
        self.assertTrue(sensor_stuck(same, [45.0] * 30))
        self.assertFalse(sensor_stuck(same, moving))               # 온도만 고정 → 멈춤 아님 (A안)
        self.assertFalse(sensor_stuck(same[:9], [45.0] * 9))      # 10 개 미만이면 판단 안 함
        self.assertFalse(sensor_stuck(same, []))                   # 습도 없음 → 멈춤으로 보지 않음(누락은 따로 잡힌다)

    def test_label_matches_questions(self):
        g = labeler.label(snap(), P, Q)
        self.assertEqual(set(g), set(Q))
        for q, v in g.items():
            self.assertEqual(sorted(v["probabilities"]), sorted(options_of(Q[q])))
            self.assertAlmostEqual(sum(v["probabilities"].values()), 1.0)


class QuestionsTest(unittest.TestCase):
    def test_hash_stable(self):
        h = questions_sha256(Q)
        self.assertEqual(h, questions_sha256(json.loads(json.dumps(Q))))
        q2 = json.loads(json.dumps(Q))
        q2["fan_action"]["instructions"] += " x"
        self.assertNotEqual(h, questions_sha256(q2))

    def test_validation(self):
        with self.assertRaises(ValueError):
            validate_question("a", {"type": "choice", "instructions": "x", "criteria": {"one": "1"}})
        with self.assertRaises(ValueError):
            validate_question("a", {"type": "noul", "instructions": "x", "criteria": {True: "y", False: "n"}})
        with self.assertRaises(ValueError):
            validate_question("a", {"type": "bool", "instructions": "x"})


class SynthTest(unittest.TestCase):
    def test_deterministic_and_valid(self):
        a = [s.to_dict() for s, _ in synth.generate(P, {"n": 300, "seed": 7})]
        b = [s.to_dict() for s, _ in synth.generate(P, {"n": 300, "seed": 7})]
        self.assertEqual(a, b)
        scen = {sc for _, sc in synth.generate(P, {"n": 3000, "seed": 7})}
        self.assertTrue(set(synth.ANOMALIES) <= scen)

    def test_led_lux_boundary_rows(self):
        base = [s.to_dict() for s, _ in synth.generate(P, {"n": 200, "seed": 5})]
        both = list(synth.generate(P, {"n": 200, "seed": 5, "boundary_led_lux_n": 400}))
        self.assertEqual([s.to_dict() for s, _ in both[:200]], base)      # 기본 행은 보강과 상관없이 같다
        extra = both[200:]
        self.assertEqual(len(extra), 400)
        self.assertTrue(all(sc == "led_lux_boundary" for _, sc in extra))
        self.assertTrue(all(s.led_pct >= 80 and 800 <= s.lux <= 3000 and is_light_period(s.local_time, P) for s, _ in extra))
        sus = [top(labeler.label(s, P, Q)["data_suspect"]["probabilities"]) for s, _ in extra]
        self.assertGreater(sus.count("true"), 50)      # 1,000 아래
        self.assertGreater(sus.count("false"), 200)    # 1,000 이상 — r1 이 헛경보를 낸 쪽

    def test_every_answer_appears(self):
        seen = {q: set() for q in Q}
        rows = [s for s, _ in synth.generate(P, {"n": 4000, "seed": 3})]
        rows += [s for s, _, p in synth.generate3(P, {"n": 0, "climate_n": 600, "seed": 3}) if p is P]   # r5 히터 · 가습
        for s in rows:
            for q, g in labeler.label(s, P, Q).items():
                seen[q].add(top(g["probabilities"]))
        for q in Q:
            self.assertEqual(seen[q], set(options_of(Q[q])), q)


class CalibrationTest(unittest.TestCase):
    def test_identity(self):
        p = {"a": 0.7, "b": 0.3}
        self.assertEqual(cal.apply_temperature(p, 1.0), p)
        q = cal.apply_temperature(p, 2.0)
        self.assertLess(q["a"], 0.7)
        self.assertAlmostEqual(sum(q.values()), 1.0)

    def test_overconfident_gets_T_above_1(self):
        rng = random.Random(0)
        pairs = []
        for _ in range(2000):
            right = rng.random() < 0.75
            gold = {"a": 1.0, "b": 0.0} if right else {"a": 0.0, "b": 1.0}
            pairs.append(({"a": 0.99, "b": 0.01}, gold))
        T = cal.fit_temperature(pairs)
        self.assertGreater(T, 1.5)
        self.assertLess(cal.ece([(cal.apply_temperature(p, T), g) for p, g in pairs]), cal.ece(pairs))
        self.assertAlmostEqual(cal.question_report(pairs, T)["accuracy"], 0.75, delta=0.03)


if __name__ == "__main__":
    unittest.main()
