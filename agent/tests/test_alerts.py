# -*- coding: utf-8 -*-
import json
import unittest
from datetime import datetime

from plugagent.alerts import KST, AlertGate, GateConfig, ShadowTail, is_stale, rec_time

from .helpers import TmpDirMixin

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=KST).timestamp()


def rec(t, sn="CUBE001", ds=True, conf=0.9, stress="none", mismatch=None, model=True, age=4.0):
    data = ("STALE: last report %d s ago" % age if age is not None and age > 30 else
            "freshness unknown" if age is None else "fresh (last report %d s ago)" % age)
    r = {"t": datetime.fromtimestamp(t, KST).isoformat(), "sn": sn, "iid": "i-test0001",
         "snapshot": {"max_data_age_s": age}, "state": {"data": data},
         "baseline": {"data_suspect": False, "plant_stress": "none"}}
    if model:
        r["model"] = {"revision": "r1", "top": {"data_suspect": ds, "plant_stress": stress},
                      "confidence": {"data_suspect": conf, "plant_stress": conf}}
        if mismatch:
            r["model"]["mismatch"] = mismatch
    return r


class GateTest(unittest.TestCase):
    def setUp(self):
        self.now = T0
        self.g = AlertGate(GateConfig(), clock=lambda: self.now)

    def feed_minutes(self, n, **kw):
        out = []
        for _ in range(n):
            self.now += 60
            out += self.g.feed(rec(self.now, **kw))
        return out

    def test_needs_three_in_a_row(self):
        self.assertEqual(self.feed_minutes(2), [])
        a = self.feed_minutes(1)
        self.assertEqual(len(a), 1)
        self.assertEqual((a[0]["reason"], a[0]["baseline"]), ("data_suspect", False))

    def test_cooldown(self):
        self.feed_minutes(3)
        self.assertEqual(self.feed_minutes(10), [], "30 분 안에는 다시 내지 않는다")
        self.assertEqual(len(self.feed_minutes(20)), 1)

    def test_break_resets_run(self):
        self.feed_minutes(2)
        self.feed_minutes(1, ds=False)
        self.assertEqual(self.feed_minutes(2), [])

    def test_low_confidence_mismatch_no_model(self):
        self.assertEqual(self.feed_minutes(5, conf=0.6), [])
        self.assertEqual(self.feed_minutes(5, mismatch=["questions_sha256"]), [])
        self.assertEqual(self.feed_minutes(5, model=False), [])

    def test_stale_records_ignored(self):
        for i in range(5):
            self.now += 60
            self.assertEqual(self.g.feed(rec(self.now - 600)), [])

    def test_same_record_not_counted_twice(self):
        self.now += 60
        r = rec(self.now)
        for _ in range(5):
            self.assertEqual(self.g.feed(r), [])

    def test_severe_stress(self):
        a = self.feed_minutes(3, ds=False, stress="severe")
        self.assertEqual(a[0]["reason"], "plant_stress_severe")

    def test_string_answers(self):
        self.assertEqual(len(self.feed_minutes(3, ds="yes")), 1)

    def test_kinds(self):
        self.assertEqual(self.feed_minutes(3)[0]["kind"], "stop_suggest")
        g = AlertGate(GateConfig(), clock=lambda: self.now)
        out = []
        for _ in range(3):
            self.now += 60
            out += g.feed(rec(self.now, ds=False, stress="severe"))
        self.assertEqual(out[0]["kind"], "check", "식물 스트레스는 점검 권고만(전원을 끊으면 팬도 멈춘다)")

    def test_short_cycle_needs_same_time(self):
        """2026-12-01: 수집기 주기를 15 s 로 줄여도 3 줄(45 초)이 아니라 120 s 를 채워야 낸다."""
        out = []
        for i in range(8):
            self.now += 15
            out += self.g.feed(rec(self.now))
        self.assertEqual(out, [], "8 줄 = 105 s — 아직")
        self.now += 15
        self.assertEqual(len(self.g.feed(rec(self.now))), 1, "9 줄 = 120 s")

    def test_sixty_second_cycle_unchanged(self):
        """60 s 주기에서 초가 잘려 119 s 로 찍혀도 전처럼 3 줄째에 낸다."""
        out = []
        for d in (0, 60, 59):
            self.now += d or 60
            out += self.g.feed(rec(self.now))
        self.assertEqual(len(out), 1)

    def test_rec_time_formats(self):
        self.assertEqual(rec_time({"t": 123.0}), 123.0)
        self.assertEqual(rec_time({"t": "2026-11-28T10:00:00"}), T0)
        self.assertIsNone(rec_time({"t": "어제"}))


ON = {"output": True, "estop": False, "on_since": None}


class SuppressionTest(unittest.TestCase):
    """사람이 큐브를 끄면 Laya 가 몇 분 뒤 data_suspect=true(보고 끊김)를 낸다 — 그걸로 꺼진 큐브에 권고하지 않는다."""

    def setUp(self):
        self.now = T0
        self.events = []
        self.g = AlertGate(GateConfig(), clock=lambda: self.now, on_suppress=lambda c, w: self.events.append((c, w)))

    def feed(self, n, power, **kw):
        out = []
        for _ in range(n):
            self.now += 60
            out += self.g.feed(rec(self.now, **kw), power=power)
        return out

    def test_power_off_suppresses(self):
        self.assertEqual(self.feed(10, {"output": False, "estop": False}, age=600), [])
        self.assertEqual(self.g.suppressed, {"CUBE001": "power_off"})
        self.assertEqual(self.events, [("CUBE001", "power_off")], "이유가 바뀔 때만 알린다")

    def test_latched_suppresses_even_with_fresh_data(self):
        self.assertEqual(self.feed(10, {"output": False, "estop": True}), [])
        self.assertEqual(self.g.suppressed["CUBE001"], "latched")

    def test_stale_suppresses_while_plug_on(self):
        """인터넷이 끊겨 collector 가 옛 값을 받는 경우 — 전원은 켜져 있지만 데이터가 낡았다(C5)."""
        self.assertEqual(self.feed(10, ON, age=900), [])
        self.assertEqual(self.feed(10, ON, age=None), [], "신선도를 모르면 같은 취급")
        self.assertEqual(self.g.suppressed["CUBE001"], "stale")

    def test_stale_suppresses_without_plug_info(self):
        self.assertEqual(self.feed(5, None, age=120), [])

    def test_grace_after_power_restored(self):
        on_since = self.now + 60
        p = {"output": True, "estop": False, "on_since": on_since}
        self.assertEqual(self.feed(4, p), [], "복귀 뒤 300 초 안")
        self.assertEqual(self.g.suppressed["CUBE001"], "power_restored")
        out = self.feed(4, p)
        self.assertEqual(len(out), 1, "유예가 끝난 뒤 다시 3 번 연속이어야 낸다")
        self.assertNotIn("CUBE001", self.g.suppressed)
        self.assertEqual(self.events[-1], ("CUBE001", None))

    def test_grace_after_data_restored(self):
        """2026-12-01 15:24: 플러그째 뽑았다 꽂으면 플러그 출력은 켜짐 그대로라 power_restored 가 안 걸린다.
        보고가 끊겼다(stale) 다시 들어오면 300 초 억제 — 부팅 직후 토양 값이 비어 나는 data_suspect 로 끄지 않는다."""
        self.assertEqual(self.feed(70, ON, age=900), [])
        self.assertEqual(self.g.suppressed["CUBE001"], "stale")
        self.assertEqual(self.feed(5, ON), [], "다시 들어온 뒤 0 ~ 4 분 — 억제 (300 초)")
        self.assertEqual(self.g.suppressed["CUBE001"], "data_restored")
        self.assertEqual(self.feed(1, ON), [], "5 분째(300 초)에 풀리고 연속을 처음부터 센다")
        self.assertNotIn("CUBE001", self.g.suppressed)
        self.assertEqual(len(self.feed(2, ON)), 1, "그 뒤로도 이상이 이어지면 경보")
        self.assertIn(("CUBE001", "data_restored"), self.events)

    def test_no_grace_without_stale(self):
        """데이터가 끊긴 적이 없으면 data_restored 는 걸리지 않는다."""
        self.assertEqual(len(self.feed(3, ON)), 1)
        self.assertNotIn("data_restored", [w for _, w in self.events])

    def test_suppression_resets_run(self):
        self.feed(2, ON)
        self.feed(1, {"output": False, "estop": False}, age=200)
        self.assertEqual(self.feed(2, ON), [], "억제가 끼면 연속을 처음부터 센다")
        self.assertEqual(len(self.feed(1, ON)), 1)

    def test_real_sensor_fault_still_alerts(self):
        """전원 켜짐 · 데이터 신선 · 모델이 이상이라고 함(고착 등) → 경보는 그대로."""
        self.assertEqual(len(self.feed(3, ON, age=5)), 1)

    def test_counts(self):
        self.feed(3, {"output": False, "estop": False}, age=200)
        self.feed(2, ON, age=200)
        self.assertEqual(self.g.suppressed_count, {"power_off": 3, "stale": 2})

    def test_is_stale_shapes(self):
        self.assertTrue(is_stale({"snapshot": {"max_data_age_s": 31}}))
        self.assertFalse(is_stale({"snapshot": {"max_data_age_s": 30}}))
        self.assertTrue(is_stale({"snapshot": {"max_data_age_s": None}}))
        self.assertTrue(is_stale({"state": {"data": "STALE: last report 40 s ago"}}))
        self.assertFalse(is_stale({"state": {"data": "fresh (last report 4 s ago)"}}))
        self.assertFalse(is_stale({}), "모양을 모르면 억제하지 않는다")


class TailTest(TmpDirMixin, unittest.TestCase):
    def test_incremental_and_partial_lines(self):
        now = T0
        d = self.tmp / "collector"
        d.mkdir()
        p = d / "shadow-2026-11-28.jsonl"
        tail = ShadowTail(d, clock=lambda: now)
        self.assertEqual(tail.read_new(), [])
        with open(p, "w", encoding="utf-8") as f:
            f.write(json.dumps(rec(T0)) + "\n" + '{"sn":"CUBE001","t":')
        got = tail.read_new()
        self.assertEqual(len(got), 1)
        with open(p, "a", encoding="utf-8") as f:
            f.write('"2026-11-28T10:01:00"}\n')
        got = tail.read_new()
        self.assertEqual(got[0]["t"], "2026-11-28T10:01:00")
        self.assertEqual(tail.read_new(), [])

    def test_starts_near_end_of_big_file(self):
        d = self.tmp / "collector"
        d.mkdir()
        p = d / "shadow-2026-11-28.jsonl"
        with open(p, "w", encoding="utf-8") as f:
            for i in range(3000):
                f.write(json.dumps(rec(T0 + i)) + "\n")
        tail = ShadowTail(d, clock=lambda: T0, tail_bytes=4096)
        got = tail.read_new()
        self.assertTrue(0 < len(got) < 3000)
        self.assertEqual(got[-1]["t"], rec(T0 + 2999)["t"])


if __name__ == "__main__":
    unittest.main()
