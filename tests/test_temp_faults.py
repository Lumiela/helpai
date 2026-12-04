# -*- coding: utf-8 -*-
"""
규칙 밖 온도 이상 (FEATURE_VERSION 4, docs/04 §6) 시험 — 순간 튐 · 온습도 불일치 · 장치 변화 무반응,
그리고 팬 정답 예외(온도·습도를 믿을 수 없으면 hold)와 보고 끊김 때 autoctl 처럼 판단하지 않기.
"""
import csv
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from helpai_decide import labeler, synth
from helpai_decide.collector import HISTORY_FIELDS, build_snapshot
from helpai_decide.features import (FEATURE_VERSION, Snapshot, build_state, temp_context, temp_humidity_mismatch,
                                    temp_no_response, temp_spike)
from helpai_decide.profile import load_profile
from helpai_decide.questions import load_questions
from helpai_decide.replay import replay

P = load_profile()
Q = load_questions()
DAY = datetime(2026, 6, 10, 14, 10)
NIGHT = datetime(2026, 6, 10, 23, 30)
ZONE = {"sensors": {"temperature": "C1.temperature", "humidity": "C1.humidity", "lux": "C1.lux",
                    "soil_moisture": "C1.moisture_pct"},
        "actuators": {"light": "C1.led1", "fan": "C1.fan1", "pump": "C1.pump"}}


def snap(**kw):
    base = dict(local_time=DAY, temperature=24.0, humidity=66.0, lux=8000, soil_moisture=45.0, soil_calibrated=True,
                led_pct=50, fan_pct=33, irrigations_today=0, minutes_since_irrigation=None,
                temp_trend_30m=0.0, humidity_trend_30m=0.0, max_data_age_s=5)
    base.update(kw)
    return Snapshot(**base)


def pts(n=61, T=22.0, H=60.0, led=100.0, fan=0.0, over=None):
    """{분 전: (온도, 습도, LED, 팬)} — over 는 {분 전: dict(필드=값)}."""
    out = {}
    for k in range(n):
        row = dict(T=T, H=H, led=led, fan=fan)
        row.update((over or {}).get(k, {}))
        out[k] = (row["T"], row["H"], row["led"], row["fan"])
    return out


def hard(name, **kw):
    return labeler.HARD[name][1](snap(**kw), P)


class TempContextTest(unittest.TestCase):
    def test_spike(self):
        c = temp_context(pts(over={0: {"T": 30.0}}))
        self.assertAlmostEqual(c["temp_jump_vs_median"], 8.0)
        self.assertTrue(temp_spike(snap(temp_jump_vs_median=8.0)))
        self.assertTrue(temp_spike(snap(temp_jump_vs_median=-4.0)))
        self.assertFalse(temp_spike(snap(temp_jump_vs_median=3.9)))
        self.assertFalse(temp_spike(snap()))                                   # 이력 없음 → 판단 안 함
        few = {k: v for k, v in pts(over={0: {"T": 30.0}}).items() if k < 4 or k > 14}   # 4~18 분 전이 10 개 미만
        self.assertIsNone(temp_context(few)["temp_jump_vs_median"])

    def test_humidity_mismatch(self):
        c = temp_context(pts(over={0: {"T": 25.5}}))                          # 60 분에 +3.5, 습도 그대로
        self.assertAlmostEqual(c["temp_change_60m"], 3.5)
        self.assertAlmostEqual(c["humidity_change_60m"], 0.0)
        M = lambda dT, dH: temp_humidity_mismatch(snap(temp_change_60m=dT, humidity_change_60m=dH))
        self.assertTrue(M(3.5, 0.0))
        self.assertTrue(M(3.0, -1.0))                                           # 경계: 1 %p 까지는 '반응 없음'
        self.assertFalse(M(3.0, -1.1))                                          # 데워지며 습도가 내려감 = 정상
        self.assertFalse(M(2.9, 0.0))
        self.assertTrue(M(-3.2, 0.5))                                           # 식는데 습도가 안 오름
        self.assertFalse(M(-3.2, 2.0))
        self.assertFalse(M(None, 0.0))
        missing = pts()
        del missing[60]
        self.assertIsNone(temp_context(missing)["temp_change_60m"])

    def test_humidity_mismatch_120m(self):
        # 느린 틀어짐: 60 분에는 3 °C 가 안 되지만 120 분에 4.5 °C 이상 (11-29 결정, docs/04 §6-6)
        slow = pts(n=121, over={k: {"T": 22.0 + 0.04 * (120 - k)} for k in range(121)})   # 0.04 °C/분
        c = temp_context(slow)
        self.assertAlmostEqual(c["temp_change_60m"], 2.4)
        self.assertAlmostEqual(c["temp_change_120m"], 4.8)
        self.assertAlmostEqual(c["humidity_change_120m"], 0.0)
        L = lambda dT, dH: temp_humidity_mismatch(snap(temp_change_60m=1.0, humidity_change_60m=0.0,
                                                       temp_change_120m=dT, humidity_change_120m=dH))
        self.assertTrue(L(4.8, 0.0))
        self.assertTrue(L(4.5, -1.0))
        self.assertFalse(L(4.4, 0.0))
        self.assertFalse(L(4.8, -1.5))                                          # 데워지며 습도가 내려감 = 정상
        self.assertTrue(L(-5.0, 0.0))
        self.assertIsNone(temp_context(pts())["temp_change_120m"])               # 120 분 전 값이 없으면 판단 안 함
        self.assertIn("in 120 min", build_state(snap(temp_change_120m=4.8, humidity_change_120m=0.0), P)["temperature"])

    def test_no_response(self):
        led_on_15 = pts(over={k: {"led": 0.0} for k in range(16, 61)})          # 15~16 분 전에 LED 0 → 100
        k = temp_context(led_on_15)["temp_no_response_min"]
        self.assertIsNotNone(k)
        self.assertTrue(10 <= k <= 16)
        self.assertTrue(temp_no_response(snap(temp_no_response_min=k)))
        moved = pts(over={**{k: {"led": 0.0} for k in range(16, 61)}, 3: {"T": 22.1}})
        self.assertIsNone(temp_context(moved)["temp_no_response_min"])           # 온도가 움직였다 = 정상
        recent = pts(over={k: {"led": 0.0} for k in range(5, 61)})              # 5 분 전 변화 — 아직 기다린다
        self.assertIsNone(temp_context(recent)["temp_no_response_min"])
        fan = pts(over={k: {"fan": 0.0} for k in range(13, 61)}, fan=33.0)      # 팬 0 → 33 (한 단계)
        self.assertIsNotNone(temp_context(fan)["temp_no_response_min"])
        small = pts(over={k: {"fan": 0.0} for k in range(13, 61)}, fan=20.0)    # 20 %p 는 큰 변화가 아님
        self.assertIsNone(temp_context(small)["temp_no_response_min"])
        half = pts(over={**{k: {"led": 0.0} for k in range(17, 61)}, 16: {"led": 50.0}})   # 서버 1 분 평균: 0·50·100
        self.assertIsNotNone(temp_context(half)["temp_no_response_min"])
        self.assertIsNone(temp_context(pts())["temp_no_response_min"])           # 장치 그대로 → 판단 안 함
        blip = pts(led=0.0, over={12: {"led": 100.0}})                          # 1 분만 켜졌다 꺼짐 — 변화가 아니다 (B 11-08 03:00)
        self.assertIsNone(temp_context(blip)["temp_no_response_min"])


class StateAndLabelTest(unittest.TestCase):
    def test_version_and_sentences(self):
        self.assertGreaterEqual(FEATURE_VERSION, 5)          # r4: 개별 센서 (docs/04 §7) · r5 = 6
        t = lambda **kw: build_state(snap(**kw), P)["temperature"]
        self.assertIn("sudden jump +8.0 C", t(temp_jump_vs_median=8.0))
        self.assertIn("humidity did not respond", t(temp_change_60m=3.5, humidity_change_60m=0.2))
        self.assertIn("has not moved", t(temp_no_response_min=14))
        plain = t(temp_jump_vs_median=1.0, temp_change_60m=3.5, humidity_change_60m=-4.0, temp_no_response_min=None)
        self.assertEqual(plain, t())                                            # 기준 밖이면 문장이 그대로

    def test_reasons(self):
        R = lambda **kw: labeler.suspect_reasons(snap(**kw), P)
        self.assertEqual(R(temp_jump_vs_median=1.0, temp_change_60m=1.0, humidity_change_60m=0.0), [])
        self.assertIn("temp_spike", R(temp_jump_vs_median=8.0))
        self.assertIn("temp_humidity_mismatch", R(temp_change_60m=3.5, humidity_change_60m=0.0))
        self.assertIn("temp_no_response", R(temp_no_response_min=14))

    def test_fan_hold_when_temp_humidity_suspect(self):
        self.assertEqual(hard("fan_action", temperature=33.0), "up")                         # autoctl
        self.assertEqual(hard("fan_action", temperature=33.0, temp_jump_vs_median=8.0), "hold")
        self.assertEqual(hard("fan_action", temperature=33.0, temp_change_60m=4.0, humidity_change_60m=0.0), "hold")
        self.assertEqual(hard("fan_action", temperature=33.0, temp_no_response_min=12), "hold")
        self.assertEqual(hard("fan_action", temperature=33.0, temp_flat_30m=True), "hold")
        self.assertEqual(hard("fan_action", temperature=33.0, max_data_age_s=45), "hold")
        self.assertEqual(hard("fan_action", temperature=15.0, temp_jump_vs_median=-8.0), "hold")  # off 도 막는다
        self.assertEqual(hard("fan_action", temperature=33.0, led_pct=100, lux=500), "up")   # 조도 쪽 이상은 그대로

    def test_stale_means_no_decision(self):
        # autoctl.evaluate: 보고가 30 s 넘게 없으면 판단하지 않고 출력 유지
        self.assertEqual(hard("light_action", lux=3000, led_pct=50), "increase")
        self.assertEqual(hard("light_action", lux=3000, led_pct=50, max_data_age_s=45), "hold")
        self.assertEqual(hard("light_action", local_time=NIGHT, led_pct=50, max_data_age_s=45), "hold")
        self.assertEqual(hard("irrigate_now", soil_moisture=20.0), "true")
        self.assertEqual(hard("irrigate_now", soil_moisture=20.0, max_data_age_s=45), "false")


def write_csv(path, minutes, T, H, led=lambda m: 100, fan=lambda m: 0):
    t0 = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)      # KST 13:00
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time", "C1.temperature", "C1.humidity", "C1.lux", "C1.moisture_pct", "C1.pump", "C1.fan1", "C1.led1"])
        for m in range(minutes):
            w.writerow([(t0 + timedelta(minutes=m)).isoformat(), T(m), H(m), 7000, 45, 0, fan(m), led(m)])


def run_replay(path):
    from helpai_decide.replay import read_wide_csv
    return [s for s, _ in replay(read_wide_csv(path), ZONE)]


class ReplayCollectorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_replay_spike_and_drift(self):
        p = self.tmp / "spike.csv"
        write_csv(p, 60, T=lambda m: 30.0 if m in (45, 46, 47) else 22.0 + 0.01 * (m % 5), H=lambda m: 60.0 + 0.1 * (m % 3))
        snaps = run_replay(p)
        hit = [s.local_time.minute for s in snaps if temp_spike(s)]
        self.assertEqual(hit, [45, 46, 47])
        p2 = self.tmp / "drift.csv"
        write_csv(p2, 130, T=lambda m: 22.0 + 0.05 * m, H=lambda m: 60.0 + 0.1 * (m % 3))
        first = next(s for s in run_replay(p2) if temp_humidity_mismatch(s))
        self.assertEqual((first.local_time - datetime(2026, 11, 20, 13, 0)).total_seconds() / 60, 60)
        p3 = self.tmp / "warm.csv"                                   # 진짜로 데워짐: 습도가 내려간다
        write_csv(p3, 130, T=lambda m: 22.0 + 0.05 * m, H=lambda m: 60.0 - 0.1 * m)
        self.assertFalse(any(temp_humidity_mismatch(s) for s in run_replay(p3)))

    def test_replay_no_response(self):
        p = self.tmp / "nr.csv"
        write_csv(p, 90, T=lambda m: 22.0, H=lambda m: 60.0 + 0.2 * (m % 4), led=lambda m: 0 if m < 50 else 100)
        snaps = run_replay(p)
        hit = [(s.local_time - datetime(2026, 11, 20, 13, 0)).total_seconds() / 60 for s in snaps if temp_no_response(s)]
        self.assertTrue(hit and min(hit) >= 59 and max(hit) <= 84)   # 변화 10 분 뒤부터 약 30 분 안까지 (앞뒤 수준을 중앙값으로 본다)

    def test_replay_stale_means_whole_report(self):
        # autoctl values_age: 보고 전체가 끊겨야 stale. 값 하나(토양)만 빠진 건 그 값의 누락이다
        p = self.tmp / "gap.csv"
        t0 = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["time", "C1.temperature", "C1.humidity", "C1.lux", "C1.moisture_pct", "C1.pump", "C1.fan1", "C1.led1"])
            for m in range(50):
                gone = 40 <= m < 43                                   # 3 분 동안 아무 값도 안 옴
                w.writerow([(t0 + timedelta(minutes=m)).isoformat()] +
                           (["", "", "", "", "", "", ""] if gone else [22.0 + 0.1 * (m % 3), 60.0, 7000, "", 0, 0, 100]))
        snaps = {(s.local_time - datetime(2026, 11, 20, 13, 0)).total_seconds() / 60: s for s in run_replay(p)}
        self.assertNotIn("stale", labeler.suspect_reasons(snaps[35], P))
        self.assertIn("soil_sensor", labeler.suspect_reasons(snaps[35], P))
        self.assertIn("stale", labeler.suspect_reasons(snaps[41], P))
        self.assertEqual(labeler.HARD["light_action"][1](snaps[41], P), "hold")

    def test_collector_history(self):
        self.assertTrue({"temperature", "humidity", "led1", "fan1"} <= set(HISTORY_FIELDS))
        now = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
        rows = []
        for k in range(1, 66):
            t = (now - timedelta(minutes=k)).isoformat()
            rows += [{"time": t, "field": "temperature", "value": 22.0},
                     {"time": t, "field": "humidity", "value": 60.0 + 0.2 * (k % 4)},
                     {"time": t, "field": "led1", "value": 100.0 if k <= 15 else 0.0},
                     {"time": t, "field": "fan1", "value": 0.0}]
        values = {"values": {"temperature": 22.0, "humidity": 60.0, "led1": 100, "fan1": 0, "lux": 7000,
                             "moisture_pct": 45}, "seen": now.timestamp()}
        s = build_snapshot(now, values, None, None, rows)
        self.assertTrue(temp_no_response(s))
        self.assertAlmostEqual(s.temp_change_60m, 0.0)
        values["values"]["temperature"] = 30.0
        self.assertTrue(temp_spike(build_snapshot(now, values, None, None, rows)))


class SynthFaultTest(unittest.TestCase):
    def test_fault_rows(self):
        base = [s.to_dict() for s, _ in synth.generate(P, {"n": 200, "seed": 5})]
        both = list(synth.generate(P, {"n": 200, "seed": 5, "temp_fault_n": 300}))
        self.assertEqual([s.to_dict() for s, _ in both[:200]], base)          # 기본 행은 그대로
        extra = both[200:]
        self.assertEqual(len(extra), 300)
        want = {"temp_spike": temp_spike, "temp_humidity_mismatch": temp_humidity_mismatch,
                "temp_no_response": temp_no_response}
        self.assertEqual({sc for _, sc in extra}, set(want))
        for s, sc in extra:
            self.assertTrue(want[sc](s), sc)
            self.assertIn(sc, labeler.suspect_reasons(s, P))
            self.assertEqual(labeler.HARD["fan_action"][1](s, P), "hold")
            Snapshot.from_dict(s.to_dict())                                     # 저장·복원 가능
        self.assertEqual(len({s.to_dict()["local_time"] for s, _ in extra}) > 250, True)


if __name__ == "__main__":
    unittest.main()
