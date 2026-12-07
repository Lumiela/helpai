# -*- coding: utf-8 -*-
"""
r4 시험 (FEATURE_VERSION 5 · 질문 판 4, docs/07 r4 · docs/11 B2):
  · C3c 개별 센서 — 조도계 오류값(54,612.5)·응답 없음·멈춤은 '못 쓰는 센서'. 빛 판단은 남은 센서로,
    하나만 고장이면 data_suspect false (12-03 사용자 결정), 모두 고장이면 결측 → true(낮).
    온습도계는 응답 수만 문장에 (펌웨어가 응답한 센서만 평균하고 CRC 로 오류값을 거른다).
  · C3b 극단값 — LED 높음 + 조도 0 ~ 100, 토양 0 / 100, 습도 100, 물리적으로 불가능한 온도.
  · C3d 범위 섞기 — 합성 행마다 범위가 달라도 정답은 그 행의 범위로.
  · 수집기·재생이 개별 센서 값을 읽는다.
"""
import csv
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from helpai_decide import labeler, synth
from helpai_decide.collector import build_snapshot
from helpai_decide.features import (FEATURE_VERSION, LUX_ERROR_MIN, Snapshot, build_state, effective_lux,
                                    lux_sensor_states, temp_impossible)
from helpai_decide.profile import load_profile
from helpai_decide.questions import load_questions
from helpai_decide.replay import replay

P = load_profile()
Q = load_questions()
DAY = datetime(2026, 6, 10, 14, 10)
NIGHT = datetime(2026, 6, 10, 23, 30)
ERR = 54612.5


def snap(**kw):
    base = dict(local_time=DAY, temperature=24.0, humidity=66.0, lux=8000, soil_moisture=75.0, soil_calibrated=True,
                led_pct=50, fan_pct=33, irrigations_today=0, minutes_since_irrigation=None,
                temp_trend_30m=0.0, humidity_trend_30m=0.0, max_data_age_s=5)
    base.update(kw)
    return Snapshot(**base)


def hard(name, s):
    return labeler.HARD[name][1](s, P)


class VersionTest(unittest.TestCase):
    def test_versions(self):
        self.assertGreaterEqual(FEATURE_VERSION, 5)          # r4 = 5, r5 = 6 (tests/test_r5_climate.py)
        import yaml
        from helpai_decide.questions import DEFAULT_QUESTIONS as DEFAULT_PATH
        self.assertGreaterEqual(yaml.safe_load(open(DEFAULT_PATH, encoding="utf-8"))["version"], 4)


class LuxSensorTest(unittest.TestCase):
    def test_states(self):
        s = snap(lux_sensors=[ERR, 7200.0], lux_sensors_stuck=[False, False])
        self.assertEqual(lux_sensor_states(s), ["error_value", "ok"])
        s = snap(lux_sensors=[None, 7200.0])
        self.assertEqual(lux_sensor_states(s), ["no_response", "ok"])
        s = snap(lux_sensors=[6500.0, 7200.0], lux_sensors_stuck=[True, False])
        self.assertEqual(lux_sensor_states(s), ["stuck", "ok"])
        self.assertEqual(lux_sensor_states(snap()), [])          # 개별 값 모름(옛 기록)
        self.assertGreaterEqual(ERR, LUX_ERROR_MIN)

    def test_effective_lux(self):
        # 모두 정상이면 펌웨어 lux 그대로 (autoctl 과 같은 값)
        self.assertEqual(effective_lux(snap(lux=7000, lux_sensors=[6900.0, 7100.0])), 7000)
        # 하나가 오류값 → 펌웨어 평균(약 30,900)이 아니라 남은 센서
        s = snap(lux=round((ERR + 7200) / 2), lux_sensors=[ERR, 7200.0])
        self.assertEqual(effective_lux(s), 7200.0)
        # 모두 못 씀 → 없음
        self.assertIsNone(effective_lux(snap(lux=ERR, lux_sensors=[ERR, None])))
        # 개별 값 모름 → 펌웨어 lux
        self.assertEqual(effective_lux(snap(lux=31000)), 31000)

    def test_one_sensor_error_value_is_not_suspect_and_light_uses_other(self):
        """12-03 조도 튐: lux_1 오류값이 lux_2(7,200)와 평균돼 30,906 → r3 는 LED 를 줄였다."""
        s = snap(lux=30906, led_pct=100, lux_sensors=[ERR, 7200.0])
        self.assertEqual(hard("light_action", s), "hold")         # 7,200 은 범위 안
        self.assertEqual(hard("data_suspect", s), "false")
        self.assertEqual(hard("plant_stress", s), "none")
        st = build_state(s, P)
        self.assertIn("7200 lux", st["light"])
        self.assertNotIn("30906", st["light"])
        self.assertIn("lux sensor 1 error value ignored", st["light"])

    def test_one_sensor_no_response_low_light(self):
        s = snap(lux=4000, led_pct=60, lux_sensors=[None, 4000.0])
        self.assertEqual(hard("light_action", s), "increase")
        self.assertEqual(hard("data_suspect", s), "false")
        self.assertIn("lux sensor 1 not responding ignored", build_state(s, P)["light"])

    def test_stuck_sensor_ignored(self):
        s = snap(lux=(13000 + 7000) / 2, led_pct=50, lux_sensors=[13000.0, 7000.0], lux_sensors_stuck=[True, False])
        self.assertEqual(hard("light_action", s), "increase")      # 평균 10,000(목표 9,000 ±15 % 안)이 아니라 7,000 (r6)
        self.assertEqual(hard("data_suspect", s), "false")
        self.assertIn("stuck", build_state(s, P)["light"])

    def test_all_sensors_failed_daytime_is_suspect(self):
        s = snap(lux=None, led_pct=100, lux_sensors=[None, None])
        self.assertEqual(hard("data_suspect", s), "true")          # 결측 (지금과 같음)
        self.assertEqual(hard("light_action", s), "hold")
        self.assertIn("all 2 lux sensors failed", build_state(s, P)["light"])
        s = snap(lux=ERR, led_pct=100, lux_sensors=[ERR, ERR])
        self.assertEqual(hard("data_suspect", s), "true")
        self.assertEqual(hard("light_action", s), "hold")          # 오류값으로 LED 를 줄이지 않는다

    def test_all_failed_at_night_not_suspect(self):
        s = snap(local_time=NIGHT, lux=None, led_pct=0, lux_sensors=[None, None])
        self.assertEqual(hard("data_suspect", s), "false")         # 밤엔 조도를 쓰지 않는다 (지금과 같음)
        self.assertEqual(hard("light_action", s), "off")

    def test_all_ok_sentence_same_as_unknown(self):
        """정상일 때 문장은 개별 값을 모를 때와 같다 — 옛 실데이터와 새 기록이 같은 모양."""
        self.assertEqual(build_state(snap(lux_sensors=[7900.0, 8100.0], lux_sensors_stuck=[False, False],
                                          sht_count=3, sht_expected=3), P), build_state(snap(), P))

    def test_led_high_lux_dark_still_suspect(self):
        """r3 약점: LED 100 % + 조도 0 ~ 100 (C3b)."""
        for lux in (0, 5, 50, 100):
            self.assertEqual(hard("data_suspect", snap(lux=lux, led_pct=100)), "true", lux)


class ShtCountTest(unittest.TestCase):
    def test_partial_sht_is_not_suspect(self):
        s = snap(sht_count=2, sht_expected=3)
        self.assertEqual(hard("data_suspect", s), "false")
        self.assertIn("2 of 3 temperature sensors responding", build_state(s, P)["temperature"])

    def test_no_sht_is_missing(self):
        s = snap(temperature=None, humidity=None, sht_count=0, sht_expected=3)
        self.assertEqual(hard("data_suspect", s), "true")
        self.assertIn("0 of 3 temperature sensors responding", build_state(s, P)["temperature"])


class ExtremeTest(unittest.TestCase):
    def test_temp_impossible(self):
        for t in (-45.0, -20.0, 75.0, 130.0):
            s = snap(temperature=t)
            self.assertTrue(temp_impossible(s), t)
            self.assertEqual(hard("data_suspect", s), "true", t)
            self.assertEqual(hard("fan_action", s), "hold", t)
            self.assertNotEqual(hard("plant_stress", s), "severe", t)
            self.assertIn("physically implausible", build_state(s, P)["temperature"])
        for t in (5.0, 18.0, 45.0):
            self.assertFalse(temp_impossible(snap(temperature=t)), t)

    def test_soil_and_humidity_extremes_are_real_values(self):
        self.assertEqual(hard("irrigate_now", snap(soil_moisture=0.0)), "true")
        self.assertEqual(hard("data_suspect", snap(soil_moisture=0.0)), "false")
        self.assertEqual(hard("plant_stress", snap(soil_moisture=100.0)), "mild")
        self.assertEqual(hard("data_suspect", snap(soil_moisture=100.0)), "false")
        self.assertEqual(hard("fan_action", snap(humidity=100.0)), "up")
        self.assertEqual(hard("data_suspect", snap(humidity=100.0)), "false")


class SynthR4Test(unittest.TestCase):
    def test_base_rows_unchanged_by_new_blocks(self):
        base = [s.to_dict() for s, _ in synth.generate(P, {"n": 200, "seed": 5})]
        both = list(synth.generate3(P, {"n": 200, "seed": 5, "range_mix_n": 100, "sensor_fault_n": 100,
                                        "extreme_n": 100}))
        self.assertEqual([s.to_dict() for s, _, _ in both[:200]], base)
        self.assertEqual(len(both), 500)

    def test_range_mix_profiles_vary_and_label_by_own_profile(self):
        rows = list(synth.generate3(P, {"n": 0, "seed": 9, "range_mix_n": 400}))
        keys = {(p["temp_day"]["min"], p["soil_moisture"]["min"]) for _, _, p in rows}
        self.assertGreater(len(keys), 50)
        for s, sc, p in rows:
            self.assertEqual(sc, "range_mix")
            for k in ("temp_day", "temp_night", "humidity_day", "humidity_night", "soil_moisture", "lux_day"):
                self.assertLess(p[k]["min"], p[k]["max"])
            st = build_state(s, p)
            if s.soil_moisture is not None and s.soil_sensor_ok:
                sm = p["soil_moisture"]
                self.assertTrue("%.1f" % sm["min"] in st["soil"] or "%.1f" % sm["max"] in st["soil"], st["soil"])

    def test_sensor_fault_block(self):
        rows = list(synth.generate3(P, {"n": 0, "seed": 11, "sensor_fault_n": 600}))
        kinds = {sc for _, sc, _ in rows}
        self.assertTrue({"lux_one_error", "lux_one_none", "lux_one_stuck", "lux_all_failed", "sht_partial",
                         "sensors_ok"} <= kinds, kinds)
        from helpai_decide.profile import is_light_period
        for s, sc, p in rows:
            reasons = labeler.suspect_reasons(s, P)
            if sc in ("lux_one_error", "lux_one_none", "lux_one_stuck", "sht_partial", "sensors_ok"):
                self.assertEqual(reasons, [], sc)                       # 센서 하나 고장은 의심 아님 (다른 이상 없음)
                self.assertIsNotNone(effective_lux(s), sc)
            if sc == "lux_one_error":
                self.assertGreaterEqual(max(v for v in s.lux_sensors if v is not None), LUX_ERROR_MIN)
                self.assertGreater(s.lux, effective_lux(s))              # 펌웨어 평균은 오류값에 끌려 올라감 (조도 튐)
            if sc == "lux_all_failed":
                self.assertIsNone(effective_lux(s))
                self.assertEqual("missing_lux" in reasons, is_light_period(s.local_time, P))

    def test_extreme_block(self):
        rows = list(synth.generate3(P, {"n": 0, "seed": 13, "extreme_n": 400}))
        kinds = {sc for _, sc, _ in rows}
        self.assertTrue({"led_high_lux_dark", "soil_extreme", "humidity_full", "temp_impossible"} <= kinds, kinds)
        dark = [s for s, sc, _ in rows if sc == "led_high_lux_dark"]
        self.assertTrue(all(0 <= s.lux <= 100 and s.led_pct >= 80 for s in dark))
        self.assertTrue(all(hard("data_suspect", s) == "true" for s in dark))


class ReadSensorsTest(unittest.TestCase):
    def test_collector_reads_individual_sensors(self):
        now = datetime(2026, 12, 3, 0, 30, tzinfo=timezone.utc)
        values = {"seen": now.timestamp() - 3, "values": {
            "temperature": 23.0, "humidity": 70.0, "lux": 30906.2, "lux_1": ERR, "lux_2": 7200.0, "bh1750_count": 2,
            "moisture_pct": 75.0, "led1": 100, "fan1": 0, "pump": False, "ads1115_ok": True,
            "temp_1": 22.0, "temp_2": 23.4, "temp_3": None, "hum_1": 70.0, "hum_2": 70.5, "hum_3": None,
            "sht45_count": 2}}
        rows = []
        for m in range(40, -1, -1):
            t = (now - timedelta(minutes=m)).isoformat()
            rows += [{"time": t, "field": "lux_1", "value": 6500.0},              # 30 분 넘게 같은 값인데
                     {"time": t, "field": "lux_2", "value": (7200.0 if m < 20 else 6500.0) + (m % 3)}]   # 다른 쪽은 700 변함 → 멈춤
        snap_ = build_snapshot(now, values, {"status": {"air": 21000, "water": 11000}}, {}, rows, None)
        self.assertEqual(snap_.lux_sensors, [ERR, 7200.0])
        self.assertEqual(snap_.lux_sensors_stuck, [True, False])
        self.assertEqual((snap_.sht_count, snap_.sht_expected), (2, 3))
        self.assertEqual(lux_sensor_states(snap_), ["error_value", "ok"])  # 지금 값이 오류값이면 멈춤보다 오류값

    def test_collector_old_firmware_without_fields(self):
        now = datetime(2026, 12, 3, 0, 30, tzinfo=timezone.utc)
        values = {"seen": now.timestamp() - 3, "values": {"temperature": 23.0, "humidity": 70.0, "lux": 7000.0,
                                                          "moisture_pct": 75.0, "led1": 100, "fan1": 0}}
        snap_ = build_snapshot(now, values, None, {}, [], None)
        self.assertIsNone(snap_.lux_sensors)
        self.assertIsNone(snap_.sht_expected)

    def test_replay_reads_filtered_lux_and_error_counts(self):
        """재생 CSV: lux_N = 오류값을 뺀 1 분 평균, lux_N_err = 그 분의 오류값 수 (C1 내보내기)."""
        d = Path(tempfile.mkdtemp())
        p = d / "r.csv"
        cols = ["C1.temperature", "C1.humidity", "C1.lux", "C1.lux_1", "C1.lux_1_err", "C1.lux_2", "C1.lux_2_err",
                "C1.sht45_count", "C1.moisture_pct", "C1.led1", "C1.fan1", "C1.pump"]
        t0 = datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc)
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["time"] + cols)
            for m in range(40):
                err = m >= 35
                w.writerow([(t0 + timedelta(minutes=m)).isoformat(), 23.0 + 0.1 * (m % 3), 70.0 + 0.2 * (m % 2),
                            30906.2 if err else 7100.0, "" if err else 7000.0 + m, 6 if err else 0,
                            "" if m < 32 else 7200.0 + (m % 4), 0, 3, 75.0, 100, 0, 0])     # lux_2 는 32 분부터 달림
        zone = {"sensors": {"temperature": "C1.temperature", "humidity": "C1.humidity", "lux": "C1.lux",
                            "soil_moisture": "C1.moisture_pct",
                            "lux_sensors": ["C1.lux_1", "C1.lux_2"], "sht_count": "C1.sht45_count"},
                "sht_expected": 3,
                "actuators": {"light": "C1.led1", "fan": "C1.fan1", "pump": "C1.pump"}}
        snaps = [s for s, _ in replay(__import__("helpai_decide.replay", fromlist=["x"]).read_wide_csv(p), zone)]
        last = snaps[-1]
        self.assertEqual(lux_sensor_states(last), ["error_value", "ok"])
        self.assertEqual(effective_lux(last), 7203.0)
        self.assertEqual((last.sht_count, last.sht_expected), (3, 3))
        self.assertEqual(lux_sensor_states(snaps[0]), ["ok"])         # lux_2 가 달리기 전 — 응답 없음이 아니다
        self.assertEqual(lux_sensor_states(snaps[3]), ["ok", "ok"])


class ReplayFilterTest(unittest.TestCase):
    def test_exclude_soil_stuck_and_cap(self):
        from helpai_decide.dataset import filter_replay
        t0 = datetime(2026, 12, 1, 0, 0)
        items = []
        for k in range(24 * 12):                                  # 하루, 5 분마다
            t = t0 + timedelta(minutes=5 * k)
            soil = 100.0 if k < 8 * 12 else (1.0 if k == 100 else 75.0)    # 처음 8 시간 100 % 고정, 한 번 1 %
            items.append((snap(local_time=t, soil_moisture=soil), {"utc": t.isoformat()}))
        rc = {"exclude": [["2026-12-01 09:18", "2026-12-01 10:00"]], "drop_soil_stuck_h": 6}
        keep, d = filter_replay(items, rc)
        self.assertEqual(d["excluded"], 8)                         # 09:20 ~ 09:55
        self.assertEqual(d["soil_stuck"], 96)
        self.assertEqual(d["soil_low"], 1)
        self.assertEqual(len(keep), 288 - 8 - 96 - 1)
        keep2, d2 = filter_replay(items, dict(rc, max_frac_of_synth=0.2), n_synth=500)
        self.assertEqual(len(keep2), 100)
        self.assertEqual(d2["over_cap"], len(keep) - 100)
        self.assertEqual(keep2, sorted(keep2, key=lambda it: it[0].local_time))


class LuxStuckRuleTest(unittest.TestCase):
    def test_flat_needs_light_change(self):
        from helpai_decide.features import lux_stuck
        flat = [50.8] * 31
        self.assertFalse(lux_stuck(flat, [0] * 31, [[7000.0 + (k % 3) for k in range(31)]]))   # 빛이 안 바뀜 → 정상
        self.assertTrue(lux_stuck(flat, [0] * 15 + [100] * 16, []))                               # LED 0 → 100 인데 그대로
        self.assertTrue(lux_stuck(flat, [100] * 31, [[7000.0] * 15 + [6500.0] * 16]))            # 다른 쪽 500 변함
        self.assertFalse(lux_stuck([0.0] * 31, [0] * 15 + [100] * 16, []))                        # 0 은 멈춤 아님 (어둠)


if __name__ == "__main__":
    unittest.main()
