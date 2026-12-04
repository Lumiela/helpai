# -*- coding: utf-8 -*-
"""
r5 히터 · 가습 (질문 판 5 · FEATURE_VERSION 6) — docs/12.

규칙 표(docs/12 §2-1 · §2-2)의 줄마다, 상태 문장, '모름 → hold', 다른 다섯 질문이 그대로인지,
수집기 필드, 합성 블록을 본다.
"""
import dataclasses
import random
import unittest
from collections import Counter
from datetime import datetime, timedelta, timezone

from helpai_decide import collector as co
from helpai_decide import features, labeler, synth
from helpai_decide.features import Snapshot, build_state
from helpai_decide.profile import load_profile
from helpai_decide.questions import load_questions, options_of

P = load_profile()          # 장미: 낮 22 ~ 30 ℃ · 밤 20 ~ 30 ℃ · 습도 60 ~ 70 %
Q = load_questions()
OLD5 = ("fan_action", "light_action", "irrigate_now", "plant_stress", "data_suspect")


def snap(**kw):
    """낮 12:00, 범위 안, 히터 · 가습 꺼짐 40 분, 문 닫힘."""
    base = dict(local_time=datetime(2026, 12, 6, 12, 0), temperature=25.0, humidity=63.0, lux=8000.0,
                soil_moisture=75.0, soil_calibrated=True, led_pct=80, fan_pct=0, temp_trend_30m=0.0,
                humidity_trend_30m=0.0, max_data_age_s=3.0,
                heater_on=False, heater_minutes=40.0, humidifier_on=False, humidifier_minutes=40.0, door_open=False)
    base.update(kw)
    return Snapshot(**base)


def heater(s):
    return labeler.heater_of(s, P)


def humid(s):
    return labeler.humidifier_of(s, P)


class Versions(unittest.TestCase):
    def test_versions_and_options(self):
        self.assertEqual(features.FEATURE_VERSION, 6)
        import yaml
        from pathlib import Path
        with open(Path(__file__).resolve().parents[1] / "configs" / "questions.yaml", encoding="utf-8") as f:
            self.assertEqual(yaml.safe_load(f)["version"], 5)
        for q in ("heater_action", "humidifier_action"):
            self.assertEqual(sorted(options_of(Q[q])), ["hold", "off", "on"])
        for q in OLD5:
            self.assertIn(q, Q)


class HeaterRules(unittest.TestCase):
    def test_unknown_is_hold(self):
        for t in (15.0, 25.0, 35.0):
            self.assertEqual(heater(snap(temperature=t, heater_on=None)), "hold")
            self.assertEqual(heater(snap(temperature=t, heater_on=None, door_open=True)), "hold")

    def test_on_below_min_and_off_at_min_plus_one(self):
        self.assertEqual(heater(snap(temperature=21.5)), "on")               # 낮 최저 22
        self.assertEqual(heater(snap(temperature=22.0)), "hold")
        self.assertEqual(heater(snap(temperature=22.5, heater_on=True)), "hold")   # 최저 + 1 = 23 전
        self.assertEqual(heater(snap(temperature=23.0, heater_on=True)), "off")
        self.assertEqual(heater(snap(temperature=21.0, heater_on=True)), "hold")   # 이미 켜짐

    def test_night_min_is_20(self):
        night = datetime(2026, 12, 6, 23, 30)
        self.assertEqual(heater(snap(local_time=night, temperature=21.0)), "hold")
        self.assertEqual(heater(snap(local_time=night, temperature=19.5)), "on")
        self.assertEqual(heater(snap(local_time=night, temperature=21.0, heater_on=True)), "off")

    def test_min_hold(self):
        self.assertEqual(heater(snap(temperature=20.0, heater_minutes=2.0)), "hold")
        self.assertEqual(heater(snap(temperature=20.0, heater_minutes=3.0)), "on")
        self.assertEqual(heater(snap(temperature=25.0, heater_on=True, heater_minutes=1.0)), "hold")
        self.assertEqual(heater(snap(temperature=20.0, heater_minutes=None)), "on")     # 모르면 지난 것으로

    def test_safety_turns_running_heater_off(self):
        cases = [dict(door_open=True), dict(max_data_age_s=120.0), dict(temperature=None),
                 dict(temperature=130.0), dict(temp_flat_30m=True), dict(temp_jump_vs_median=5.0),
                 dict(temp_change_60m=3.5, humidity_change_60m=0.0), dict(temp_no_response_min=15)]
        for c in cases:
            on = snap(**dict(dict(temperature=20.0, heater_on=True, heater_minutes=1.0), **c))
            self.assertEqual(heater(on), "off", c)                                 # 최소 유지보다 먼저
            off = snap(**dict(dict(temperature=20.0), **c))
            self.assertEqual(heater(off), "hold", c)

    def test_door_unknown_is_closed(self):
        self.assertEqual(heater(snap(temperature=20.0, door_open=None)), "on")


class HumidifierRules(unittest.TestCase):
    def test_unknown_is_hold(self):
        self.assertEqual(humid(snap(humidity=40.0, humidifier_on=None)), "hold")

    def test_on_below_min_and_off_at_min_plus_five(self):
        self.assertEqual(humid(snap(humidity=59.0)), "on")
        self.assertEqual(humid(snap(humidity=60.0)), "hold")
        self.assertEqual(humid(snap(humidity=64.0, humidifier_on=True)), "hold")
        self.assertEqual(humid(snap(humidity=65.0, humidifier_on=True)), "off")

    def test_min_hold(self):
        self.assertEqual(humid(snap(humidity=50.0, humidifier_minutes=2.5)), "hold")
        self.assertEqual(humid(snap(humidity=70.0, humidifier_on=True, humidifier_minutes=2.5)), "hold")

    def test_safety(self):
        cases = [dict(door_open=True), dict(max_data_age_s=120.0), dict(humidity=None), dict(temp_flat_30m=True),
                 dict(humidity=86.0), dict(temp_change_60m=2.6, humidity_change_60m=-2.0)]
        for c in cases:
            on = snap(**dict(dict(humidity=50.0, humidifier_on=True, humidifier_minutes=1.0), **c))
            self.assertEqual(humid(on), "off", c)
            off = snap(**dict(dict(humidity=50.0), **c))
            self.assertEqual(humid(off), "hold", c)

    def test_m4_boundary(self):
        self.assertEqual(humid(snap(humidity=50.0, temp_change_60m=2.4, humidity_change_60m=-2.0)), "on")
        self.assertEqual(humid(snap(humidity=50.0, humidifier_on=True, temp_change_60m=2.4,
                                    humidity_change_60m=-2.0)), "hold")

    def test_temperature_faults_do_not_stop_humidifier(self):
        # 온도만의 이상(튐)은 습도 판단과 상관없다
        self.assertEqual(humid(snap(humidity=50.0, temp_jump_vs_median=5.0)), "on")


class OtherQuestionsUnchanged(unittest.TestCase):
    def test_five_questions_same_with_or_without_devices(self):
        rng = random.Random(5)
        for _ in range(600):
            s, _ = synth.sample_snapshot(rng, P, dict(synth.DEFAULTS))
            g0 = labeler.label(s, P, Q)
            for kw in (dict(heater_on=True, heater_minutes=1.0, humidifier_on=True, humidifier_minutes=7.0,
                            door_open=True),
                       dict(heater_on=False, heater_minutes=50.0, humidifier_on=False, door_open=False)):
                g1 = labeler.label(dataclasses.replace(s, **kw), P, Q)
                for q in OLD5:
                    self.assertEqual(g0[q], g1[q], q)

    def test_soft_label_near_boundary(self):
        g = labeler.label(snap(temperature=21.9), P, Q)["heater_action"]["probabilities"]
        self.assertAlmostEqual(g["on"], 0.7)
        self.assertAlmostEqual(g["hold"], 0.3)
        g = labeler.label(snap(humidity=59.5), P, Q)["humidifier_action"]["probabilities"]
        self.assertAlmostEqual(g["on"], 0.7)


class StateText(unittest.TestCase):
    def test_key_order_and_unknown(self):
        st = build_state(snap(heater_on=None, heater_minutes=None, humidifier_on=None, humidifier_minutes=None,
                              door_open=None), P)
        self.assertEqual(list(st), ["crop", "time", "temperature", "humidity", "light", "soil", "irrigation", "fan",
                                    "heater", "humidifier", "door", "data"])
        self.assertEqual(st["heater"], "not reported")
        self.assertEqual(st["humidifier"], "not reported")
        self.assertEqual(st["door"], "no door sensor")

    def test_sentences(self):
        st = build_state(snap(temperature=21.0), P)
        self.assertEqual(st["heater"], "off for 40 min; temperature below min 22.0 (turn-on point)")
        self.assertEqual(st["door"], "closed")
        st = build_state(snap(temperature=22.4, heater_on=True, heater_minutes=2.0), P)
        self.assertEqual(st["heater"], "on for 2 min (3 min minimum hold NOT passed); temperature below 23.0 "
                                       "(keep heating)")
        st = build_state(snap(temperature=23.4, heater_on=True, heater_minutes=12.0), P)
        self.assertIn("at or above min + 1 = 23.0 (turn-off point)", st["heater"])
        st = build_state(snap(temperature=None, heater_on=True), P)
        self.assertIn("temperature unusable", st["heater"])
        st = build_state(snap(humidity=66.0, humidifier_on=True, humidifier_minutes=6.0), P)
        self.assertEqual(st["humidifier"], "on for 6 min; humidity at or above min + 5 = 65.0 (turn-off point)")
        st = build_state(snap(humidity=88.0, humidifier_on=True, temp_change_60m=2.7, humidity_change_60m=-1.5), P)
        self.assertIn("humidity at or above 85 (too wet)", st["humidifier"])
        self.assertIn("temperature rose +2.7 C in 60 min (stop humidifying above +2.5)", st["humidifier"])
        self.assertEqual(build_state(snap(door_open=True), P)["door"], "OPEN")

    def test_old_record_reads(self):
        d = snap().to_dict()
        for k in ("heater_on", "heater_minutes", "humidifier_on", "humidifier_minutes", "door_open"):
            d.pop(k)
        s = Snapshot.from_dict(d)
        self.assertIsNone(s.heater_on)
        self.assertEqual(labeler.label(s, P, Q)["heater_action"]["probabilities"]["hold"], 1.0)

    def test_token_budget(self):
        s = snap(temperature=22.4, heater_on=True, heater_minutes=2.0, humidity=88.0, humidifier_on=True,
                 humidifier_minutes=1.0, temp_change_60m=2.7, humidity_change_60m=-1.5, door_open=True,
                 lux_sensors=[None, 8000.0], sht_count=2, sht_expected=3)
        self.assertLess(features.state_text_len(build_state(s, P)), 300)


NOW = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)          # KST 12:00


def hist_rows(field, values_by_min):
    return [{"time": (NOW - timedelta(minutes=m)).isoformat().replace("+00:00", "Z"), "field": field, "value": v}
            for m, v in values_by_min.items()]


class CollectorFields(unittest.TestCase):
    def values(self, **v):
        base = {"temperature": 21.0, "humidity": 55.0, "lux": 8000, "moisture_pct": 75.0, "led1": 80, "fan1": 0}
        base.update(v)
        return {"values": base, "seen": NOW.timestamp() - 3}

    def test_absent_fields_are_unknown(self):
        s = co.build_snapshot(NOW, self.values(), None, None, [])
        self.assertIsNone(s.heater_on)
        self.assertIsNone(s.humidifier_on)
        self.assertIsNone(s.door_open)

    def test_values_and_minutes_since_change(self):
        rows = hist_rows("heater", {m: (1 if m < 5 else 0) for m in range(0, 120)})
        rows += hist_rows("humidifier", {m: 0 for m in range(0, 120)})
        s = co.build_snapshot(NOW, self.values(heater=1, humidifier=False, door_open=0), None, None, rows)
        self.assertIs(s.heater_on, True)
        self.assertAlmostEqual(s.heater_minutes, 5.0, delta=1.0)
        self.assertIs(s.humidifier_on, False)
        self.assertIsNone(s.humidifier_minutes)                   # 창 안에서 바뀐 적 없음
        self.assertIs(s.door_open, False)

    def test_power_value_counts_as_on(self):
        s = co.build_snapshot(NOW, self.values(heater=28.5), None, None, [])
        self.assertIs(s.heater_on, True)

    def test_custom_field_names(self):
        names = {"heater": "ptc", "humidifier": "mist", "door": "door"}
        s = co.build_snapshot(NOW, self.values(ptc=0, mist=1, door=1), None, None, [], device_fields=names)
        self.assertEqual((s.heater_on, s.humidifier_on, s.door_open), (False, True, True))

    def test_env_field_names(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.yaml")
            with open(p, "w", encoding="utf-8") as f:
                f.write("api: {base_url: x}\n")
            cfg = co.load_config(p, env={"COLLECTOR_DEVICE_FIELDS": "heater=ptc, door=door"})
            self.assertEqual(cfg["device_fields"], {"heater": "ptc", "door": "door"})
            with self.assertRaises(ValueError):
                co.load_config(p, env={"COLLECTOR_DEVICE_FIELDS": "fan=x"})

    def test_history_field_limit(self):
        self.assertLessEqual(len(co.history_fields(co.DEVICE_FIELDS)), 12)
        self.assertIn("heater", co.history_fields(co.DEVICE_FIELDS))


class SynthClimate(unittest.TestCase):
    def rows(self, n=3000):
        cfg = {"n": 0, "climate_n": n, "seed": 11}
        return [(s, sc, p) for s, sc, p in synth.generate3(P, cfg)]

    def test_distribution(self):
        rows = self.rows()
        self.assertEqual({sc for _, sc, _ in rows}, {"climate"})
        h, m = Counter(), Counter()
        for s, _, p in rows:
            h[labeler.heater_of(s, p)] += 1
            m[labeler.humidifier_of(s, p)] += 1
        for c in (h, m):
            for opt in ("on", "off", "hold"):
                self.assertGreater(c[opt] / float(len(rows)), 0.10, (c, opt))
        self.assertTrue(any(s.door_open for s, _, _ in rows))
        self.assertTrue(any(s.heater_on is None for s, _, _ in rows))
        self.assertTrue(any(p is not P for _, _, p in rows))       # 범위 섞기 일부

    def test_blocks_independent(self):
        a = [s for s, _, _ in synth.generate3(P, {"n": 50, "seed": 3})]
        b = [s for s, _, _ in synth.generate3(P, {"n": 50, "seed": 3, "climate_n": 20})]
        self.assertEqual(a, b[:50])
        self.assertTrue(all(s.heater_on is None for s in a))       # 기본 행은 히터 모름 (지금 실데이터와 같음)


if __name__ == "__main__":
    unittest.main()
