# -*- coding: utf-8 -*-
"""
제어 뒤 결과 지표 시험 (docs/11 C5 · docs/04 §8, helpai_decide/outcome.py).

교사 규칙과 따로, 실데이터의 '그 뒤'로 판단을 채점한다:
  · need      — 장치가 그대로였는데(조치 없음) 범위 밖이 창의 80 % 이상 이어짐 → 그 방향 조치가 맞다
  · no_need   — 장치가 그대로였고 창 내내 범위 안 → 조치(팬 올림·끔, LED 올림·내림, 급수)가 헛조치
  · event_ok  — 실제 조치(장치 바뀜)가 범위 쪽으로 효과를 냄 → 그 조치를 따라야 한다
  · event_bad / event_other / self_recover — 정보(관문 아님)
"""
import unittest
from datetime import datetime, timedelta

from helpai_decide import outcome
from helpai_decide.features import Snapshot
from helpai_decide.profile import load_profile

P = load_profile()          # 장미: 낮 22~30 ℃ · 습도 60~70 · 토양 70~80 · 조도 6,000~12,000 · 01:00~23:00
T0 = datetime(2026, 11, 10, 12, 0)


def series(n, **cols):
    """분마다 Snapshot. cols: 이름 → 상수 또는 길이 n 목록(또는 함수 i→값)."""
    base = dict(temperature=25.0, humidity=65.0, lux=8000.0, soil_moisture=75.0, soil_calibrated=True,
                led_pct=50, fan_pct=33, max_data_age_s=5, irrigations_today=0)
    base.update(cols)
    out = []
    for i in range(n):
        kw = {}
        for k, v in base.items():
            kw[k] = v(i) if callable(v) else (v[i] if isinstance(v, list) else v)
        out.append(Snapshot(local_time=T0 + timedelta(minutes=i), **kw))
    return out


def kinds(cs, q, i=0):
    return {c["kind"] for c in cs if c["q"] == q and c["i"] == i}


class Fan(unittest.TestCase):
    def test_need_up_when_hot_persists_without_action(self):
        cs, _ = outcome.cases(series(40, temperature=31.5), P)
        c = [c for c in cs if c["q"] == "fan_action" and c["i"] == 0][0]
        self.assertEqual((c["kind"], c["ok"]), ("need", {"up"}))

    def test_no_need_when_in_range_throughout(self):
        cs, _ = outcome.cases(series(40), P)
        c = [c for c in cs if c["q"] == "fan_action" and c["i"] == 0][0]
        self.assertEqual((c["kind"], c["ok"]), ("no_need", {"hold", "down"}))

    def test_self_recover_is_info_only(self):
        temp = [31.0] * 3 + [28.0] * 37                          # 범위 밖이었다가 조치 없이 돌아옴
        cs, _ = outcome.cases(series(40, temperature=temp), P)
        self.assertEqual(kinds(cs, "fan_action"), {"self_recover"})

    def test_top_level_is_not_need(self):
        cs, _ = outcome.cases(series(40, temperature=31.5, fan_pct=100), P)   # 이미 최고 단계 → 더 올릴 수 없음
        self.assertEqual(kinds(cs, "fan_action"), set())

    def test_effective_fan_up_event(self):
        temp = [31.0] + [31.0 - 0.05 * i for i in range(1, 40)]   # 팬을 올린 뒤 30 분에 약 1.5 ℃ 내림
        fan = [33] + [66] * 39
        cs, eff = outcome.cases(series(40, temperature=temp, fan_pct=fan), P)
        c = [c for c in cs if c["q"] == "fan_action" and c["i"] == 0][0]
        self.assertEqual((c["kind"], c["ok"]), ("event_ok", {"up"}))
        self.assertEqual(eff["fan up·temperature"], {"n": 1, "effective": 1})

    def test_ineffective_fan_up_event(self):
        fan = [33] + [66] * 39
        cs, eff = outcome.cases(series(40, temperature=31.0, fan_pct=fan), P)
        self.assertEqual(kinds(cs, "fan_action"), {"event_bad"})
        self.assertEqual(eff["fan up·temperature"], {"n": 1, "effective": 0})

    def test_unexplained_fan_change(self):
        fan = [33] + [66] * 39                                     # 범위 안인데 올림 (사람·다른 제어기)
        cs, _ = outcome.cases(series(40, fan_pct=fan), P)
        self.assertEqual(kinds(cs, "fan_action"), {"event_other"})

    def test_suspect_or_stale_skipped(self):
        cs, _ = outcome.cases(series(40, temperature=31.5, max_data_age_s=120), P)
        self.assertEqual(kinds(cs, "fan_action"), set())
        cs, _ = outcome.cases(series(40, temperature=75.0), P)    # 불가능한 온도
        self.assertEqual(kinds(cs, "fan_action"), set())

    def test_needs_future_coverage(self):
        cs, _ = outcome.cases(series(20, temperature=31.5), P)    # 30 분 창이 안 됨
        self.assertEqual(kinds(cs, "fan_action"), set())


class Light(unittest.TestCase):
    def test_need_increase(self):
        cs, _ = outcome.cases(series(15, lux=3000.0), P)
        c = [c for c in cs if c["q"] == "light_action" and c["i"] == 0][0]
        self.assertEqual((c["kind"], c["ok"]), ("need", {"increase"}))

    def test_no_need_and_night_skipped(self):
        cs, _ = outcome.cases(series(15), P)
        self.assertEqual(kinds(cs, "light_action"), {"no_need"})
        night = [Snapshot(**dict(s.__dict__, local_time=datetime(2026, 11, 10, 23, 30) + timedelta(minutes=i)))
                 for i, s in enumerate(series(15, lux=0.0))]
        cs, _ = outcome.cases(night, P)
        self.assertEqual(kinds(cs, "light_action"), set())

    def test_effective_increase_event(self):
        led = [50] + [60] * 14
        lux = [5000.0] + [5900.0] * 14
        cs, eff = outcome.cases(series(15, led_pct=led, lux=lux), P)
        self.assertEqual(kinds(cs, "light_action"), {"event_ok"})
        self.assertEqual(eff["light increase"], {"n": 1, "effective": 1})


class Irrigate(unittest.TestCase):
    def test_need_true_when_dry_persists(self):
        cs, _ = outcome.cases(series(70, soil_moisture=60.0), P)
        c = [c for c in cs if c["q"] == "irrigate_now" and c["i"] == 0][0]
        self.assertEqual((c["kind"], c["ok"]), ("need", {"true"}))

    def test_not_need_when_wait_not_passed(self):
        cs, _ = outcome.cases(series(70, soil_moisture=60.0, irrigations_today=1, minutes_since_irrigation=10.0), P)
        self.assertEqual(kinds(cs, "irrigate_now"), set())

    def test_no_need(self):
        cs, _ = outcome.cases(series(70), P)
        self.assertEqual(kinds(cs, "irrigate_now"), {"no_need"})

    def test_pulse_event(self):
        pump = [False, True] + [False] * 68
        soil = [60.0] * 6 + [63.0] * 64
        cs, eff = outcome.cases(series(70, soil_moisture=soil, pump_on=pump), P)
        self.assertEqual(kinds(cs, "irrigate_now"), {"event_ok"})
        self.assertEqual(eff["irrigate pulse"], {"n": 1, "effective": 1})


class Exclude(unittest.TestCase):
    def test_window_touching_exclude_is_skipped(self):
        ex = [(T0 + timedelta(minutes=20), T0 + timedelta(minutes=25))]
        cs, _ = outcome.cases(series(40, temperature=31.5), P, exclude=ex)
        self.assertEqual(kinds(cs, "fan_action"), set())            # 0 분의 30 분 창이 제외 구간에 걸림
        cs, _ = outcome.cases(series(70, temperature=31.5), P, exclude=ex)
        self.assertEqual(kinds(cs, "fan_action", i=26), {"need"})  # 26 분부터는 창이 제외 구간 뒤


class ScoreGate(unittest.TestCase):
    def test_score_and_gate(self):
        snaps = series(40, temperature=31.5)
        cs, _ = outcome.cases(snaps, P)
        teacher = outcome.score(cs, snaps, lambda s: outcome.teacher_answer(s, P))
        self.assertEqual(teacher["fan_action"]["need"]["rate"], 1.0)
        lazy = outcome.score(cs, snaps, lambda s: {"fan_action": "hold", "light_action": "hold",
                                                   "irrigate_now": "false"})
        self.assertEqual(lazy["fan_action"]["need"]["rate"], 0.0)
        g = outcome.gate(lazy, teacher, min_n=1)
        self.assertFalse(g["pass"])
        self.assertTrue(any(x["q"] == "fan_action" and x["kind"] == "need" and not x["pass"] for x in g["checks"]))
        self.assertTrue(outcome.gate(teacher, teacher, min_n=1)["pass"])

    def test_small_buckets_not_judged(self):
        snaps = series(40, temperature=31.5)
        cs, _ = outcome.cases(snaps, P)
        t = outcome.score(cs, snaps, lambda s: outcome.teacher_answer(s, P))
        g = outcome.gate(t, t)                                     # 기본 min_n 20 > 표본
        self.assertTrue(g["pass"])
        self.assertTrue(all(x["judged"] is False for x in g["checks"] if x["q"] == "fan_action"))   # 팬 need 는 10 개 남짓

    def test_sample_is_deterministic_and_capped(self):
        snaps = series(200, temperature=31.5)
        cs, _ = outcome.cases(snaps, P)
        a = outcome.sample(cs, 10)
        self.assertEqual(a, outcome.sample(cs, 10))
        self.assertLessEqual(sum(1 for c in a if c["q"] == "fan_action" and c["kind"] == "need"), 10)


if __name__ == "__main__":
    unittest.main()
