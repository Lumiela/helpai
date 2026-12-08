# -*- coding: utf-8 -*-
"""
Laya r6 판단 동기화 시험 (0.9.33, helpai-decision docs/20 · reports/2026-12-07_r6/control/2026-12-08_운영평가).

    cd api && python -m unittest -v tests.test_autoctl_laya_sync

  · 스위치(LAYA_IN_RANGE · LAYA_SUSPECT_SCOPE · HEATER_SPOT_CAP)는 운영 기본이 꺼짐. 시험은 tests/__init__.py 가 모두 꺼서
    시작하고(나머지 시험 = 0.9.32 와 같은지), 여기서 시험마다 켠다.
  · 작물 값은 test_autoctl 의 가짜 값(FAKE: 낮 온도 20 ~ 26 → 목표 23, 낮 습도 60 ~ 80 → 목표 70, 조도 1000 ~ 2000 → 목표 1500).
"""
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone

from app import autoctl, laya
from tests.test_autoctl import CAL_OK, NOON, PROF, lay, tele
from tests.test_autoctl_heater import Patch, hv, lay2
from tests.test_autoctl_pwm import lay6


def ev(values, st, now=NOON, ans=None):
    return autoctl.evaluate(PROF, values, CAL_OK, 1.0, st, now, False, ans, None if ans else "없음")


def sus(reasons, t=NOON + 20, **kw):
    """데이터 이상(확신 0.98) 답 + 수집기 교사 까닭."""
    a = lay2(t=t, suspect="true", **kw)
    a["suspect_reasons"] = reasons
    return a


class DefaultTests(unittest.TestCase):
    def test_switches_off_by_default(self):
        self.assertFalse(autoctl.LAYA_IN_RANGE)
        self.assertFalse(autoctl.LAYA_SUSPECT_SCOPE)
        self.assertEqual(autoctl.HEATER_SPOT_CAP, 0.0)
        sw = autoctl.laya_switches()
        self.assertEqual(sw, {"heater": False, "humid": False, "heater_pwm": False, "in_range": False,
                              "suspect_scope": False, "spot_cap": None, "suspect_actuated_min": 120})
        self.assertEqual(autoctl.status()["switches"], sw)

    def test_summary_carries_switches(self):
        r = ev(tele(), autoctl.new_state())
        self.assertFalse(r["laya"]["connected"])
        self.assertIn("switches", r["laya"])
        r = ev(tele(), autoctl.new_state(), NOON, lay())
        self.assertTrue(r["laya"]["connected"])
        self.assertFalse(r["laya"]["switches"]["in_range"])

    def test_climate_reason_sets(self):
        self.assertTrue(autoctl.suspect_hits_climate(None))
        self.assertTrue(autoctl.suspect_hits_climate([]))
        self.assertTrue(autoctl.suspect_hits_climate(["stale"]))
        self.assertTrue(autoctl.suspect_hits_climate(["soil_sensor", "temp_humidity_mismatch"]))
        self.assertFalse(autoctl.suspect_hits_climate(["soil_sensor"]))
        self.assertFalse(autoctl.suspect_hits_climate(["missing_lux", "led_high_lux_low", "no_rise_after_watering"]))

    def test_spot_max_ignores_missing_and_impossible(self):
        self.assertIsNone(autoctl.spot_max(None))
        self.assertIsNone(autoctl.spot_max({"temperature": 23.0}))
        self.assertEqual(autoctl.spot_max({"temp_1": 22.0, "temp_2": 130.0, "temp_3": 27.4}), 27.4)
        self.assertEqual(autoctl.spot_max({"temp_1": -45.0, "temp_2": None, "temp_3": "x", "temp_4": 40.0}), None)


class ReaderTests(unittest.TestCase):
    """수집기 기록의 baseline_reasons.data_suspect 를 까닭 코드 목록으로."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="laya-log-")
        self.path = os.path.join(self.dir, "shadow-%s.jsonl" % autoctl.kst_day(NOON))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _write(self, **kw):
        import json
        r = {"t": datetime.fromtimestamp(NOON - 20, timezone.utc).isoformat(timespec="seconds"), "sn": "CUBE001",
             "model": {"revision": "r6", "mismatch": [], "top": {"data_suspect": "true"},
                       "confidence": {"data_suspect": 0.95}}}
        r.update(kw)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def test_codes_from_dicts_and_strings(self):
        self._write(baseline_reasons={"data_suspect": [{"code": "soil_sensor", "value": None}, "missing_lux", {}],
                                      "plant_stress": [{"code": "temp_low"}]})
        ans, why = laya.Reader(self.dir).latest("CUBE001", NOON)
        self.assertIsNone(why)
        self.assertEqual(ans["suspect_reasons"], ["soil_sensor", "missing_lux"])

    def test_no_reasons_is_empty_list(self):
        self._write()
        ans, _ = laya.Reader(self.dir).latest("CUBE001", NOON)
        self.assertEqual(ans["suspect_reasons"], [])
        self._write(t=datetime.fromtimestamp(NOON - 10, timezone.utc).isoformat(timespec="seconds"),
                    baseline_reasons={"data_suspect": "soil_sensor"})            # 모양이 다르면 빈 목록
        ans, _ = laya.Reader(self.dir).latest("CUBE001", NOON)
        self.assertEqual(ans["suspect_reasons"], [])


class SuspectScopeTests(unittest.TestCase):
    """P3 — 12-08 20:42 토양 까닭의 데이터 이상으로 히터가 꺼짐."""

    def _both_on(self):
        st = autoctl.new_state()
        ev(hv(temperature=19.0, humidity=50.0), st)                           # 히터 · 가습 켬
        return st

    def _after(self, st, a):
        return ev(hv(temperature=19.0, humidity=50.0, heater=100, humid=True, fan1=33, led1=50), st, NOON + 30, a)

    def test_switch_off_soil_reason_still_turns_off(self):
        r = self._after(self._both_on(), sus(["soil_sensor"]))
        self.assertEqual((r["desired"]["heater"], r["desired"]["humid"]), (0, False))
        self.assertEqual(r["laya"]["suspect_reasons"], ["soil_sensor"])
        self.assertNotIn("suspect_scope", r["laya"])

    def test_soil_or_lux_only_keeps_heater_and_humid(self):
        with Patch(autoctl, LAYA_SUSPECT_SCOPE=True):
            for reasons in (["soil_sensor"], ["missing_lux"], ["soil_sensor", "no_rise_after_watering"]):
                with self.subTest(reasons):
                    r = self._after(self._both_on(), sus(reasons))
                    self.assertEqual((r["desired"]["heater"], r["desired"]["humid"]), (100, True))
                    self.assertNotEqual(r["source"]["heater"], "limit")
                    self.assertEqual(r["laya"]["suspect_scope"], "까닭이 토양 · 조도뿐 — 히터 · 가습은 이어서")
                    self.assertEqual((r["desired"]["fan1"], r["source"]["fan"]), (33, "laya-hold"))  # 팬은 그대로 유지
                    self.assertEqual(r["source"]["led"], "laya-hold")

    def test_climate_or_unknown_reason_turns_off(self):
        with Patch(autoctl, LAYA_SUSPECT_SCOPE=True):
            for reasons in (["soil_sensor", "temp_humidity_mismatch"], ["stale"], [], None):
                with self.subTest(reasons):
                    r = self._after(self._both_on(), sus(reasons))
                    self.assertEqual((r["desired"]["heater"], r["desired"]["humid"]), (0, False))
                    self.assertEqual((r["source"]["heater"], r["source"]["humid"]), ("limit", "limit"))
                    self.assertNotIn("suspect_scope", r["laya"])

    def test_pwm_path(self):
        with Patch(autoctl, HEATER_PWM=True, LAYA_SUSPECT_SCOPE=True):
            r = ev(hv(temperature=19.0, heater=60), autoctl.new_state(), NOON, sus(["soil_sensor"], t=NOON - 10))
            self.assertGreater(r["desired"]["heater"], 0)
            r = ev(hv(temperature=19.0, heater=60), autoctl.new_state(), NOON, sus(["temp_spike"], t=NOON - 10))
            self.assertEqual(r["desired"]["heater"], 0)
            self.assertIn("Laya 데이터 이상", r["rules"][-1] if r["rules"] else "")


class SpotCapTests(unittest.TestCase):
    """P2 — 센서 셋 가운데 한 자리(t3)가 28 ℃ 를 넘음."""

    def test_off_by_default_but_shown(self):
        st = autoctl.new_state()
        r = ev(hv(temperature=19.0, temp_1=18.0, temp_2=19.0, temp_3=28.5), st)
        self.assertEqual(r["desired"]["heater"], 100)                         # 꺼 둠 → 평균 규칙 그대로
        self.assertEqual(r["readings"]["temp_spot_max"], 28.5)
        v = autoctl.heater_view(st["heater"], NOON)
        self.assertEqual((v["spot_max"], v["spot_cap"], v["spot_cap_c"]), (28.5, False, None))

    def test_cap_off_and_resume_with_gap(self):
        with Patch(autoctl, HEATER_SPOT_CAP=28.0):
            st = autoctl.new_state()
            r = ev(hv(temperature=19.0, temp_3=24.0), st)
            self.assertEqual(r["desired"]["heater"], 100)
            r = ev(hv(temperature=19.0, heater=100, temp_3=28.2), st, NOON + 30)
            self.assertEqual(r["desired"]["heater"], 0)
            self.assertEqual(r["source"]["heater"], "limit")
            self.assertTrue(any("한 자리 온도 28.2" in x for x in r["rules"]))
            self.assertTrue(autoctl.heater_view(st["heater"], NOON + 30)["spot_cap"])
            r = ev(hv(temperature=19.0, temp_3=27.5), st, NOON + 400)            # 27 ℃ 아래로 내려와야 다시
            self.assertEqual(r["desired"]["heater"], 0)
            r = ev(hv(temperature=19.0, temp_3=26.8), st, NOON + 800)
            self.assertEqual(r["desired"]["heater"], 100)
            self.assertFalse(st["heater"]["spot_cap"])

    def test_no_spot_fields_no_cap(self):
        with Patch(autoctl, HEATER_SPOT_CAP=28.0):
            r = ev(hv(temperature=19.0), autoctl.new_state())
            self.assertEqual(r["desired"]["heater"], 100)
            self.assertIsNone(r["readings"]["temp_spot_max"])

    def test_pwm_path(self):
        with Patch(autoctl, HEATER_PWM=True, HEATER_SPOT_CAP=28.0):
            st = autoctl.new_state()
            r = ev(hv(temperature=19.0, heater=60, temp_2=28.4), st)
            self.assertEqual(r["desired"]["heater"], 0)
            self.assertEqual(st["heater"]["limit"][:5], "한 자리 ")
            self.assertEqual(st["heater"]["dir"], "off")


class InRangeTests(unittest.TestCase):
    """LAYA_IN_RANGE — 범위 안에서도 배기팬 · LED · 가습에 Laya 답(문턱 아래면 목표 추종 규칙)."""

    def test_fan(self):
        with Patch(autoctl, TARGET_TEMP=True, TARGET_HUMID=True, LAYA_IN_RANGE=True):
            r = ev(tele(fan1=0, temperature=23.0, humidity=65.0), autoctl.new_state(), NOON, lay(fan="up"))
            self.assertEqual((r["desired"]["fan1"], r["source"]["fan"]), (33, "laya"))
            self.assertEqual(r["laya"]["in_range"], ["fan"])
            self.assertNotIn("target_skip", r["laya"])
            r = ev(tele(fan1=0, temperature=23.0, humidity=65.0), autoctl.new_state(), NOON,
                   lay(fan="up", fan_action=0.6))                                # 확신 모자람 → 목표 추종 규칙
            self.assertEqual((r["desired"]["fan1"], r["source"]["fan"]), (0, "rules"))
            self.assertIn("fan", r["laya"]["target_skip"])

    def test_fan_switch_off_is_0_9_32(self):
        with Patch(autoctl, TARGET_TEMP=True, TARGET_HUMID=True):
            r = ev(tele(fan1=0, temperature=23.0, humidity=65.0), autoctl.new_state(), NOON, lay(fan="up"))
            self.assertEqual((r["desired"]["fan1"], r["source"]["fan"]), (0, "rules"))
            self.assertNotIn("in_range", r["laya"])

    def test_fan_floor_still_first(self):
        with Patch(autoctl, TARGET_HUMID=True, LAYA_IN_RANGE=True, FAN_HUMID_FLOOR=True):
            r = ev(tele(fan1=33, temperature=23.0, humidity=85.0), autoctl.new_state(), NOON, lay(fan="off"))
            self.assertEqual(r["desired"]["fan1"], 33)                          # 범위 밖(습도 > 최대) → 하한 그대로

    def test_led(self):
        with Patch(autoctl, TARGET_LUX=True, LAYA_IN_RANGE=True):
            st = autoctl.new_state()
            ev(tele(led1=50, lux=1500.0), st)
            r = ev(tele(led1=50, lux=1500.0), st, NOON + 10, lay(light="increase"))
            self.assertEqual((r["desired"]["led1"], r["source"]["led"]), (60, "laya"))
            self.assertEqual(r["laya"]["in_range"], ["led"])
            st = autoctl.new_state()
            ev(tele(led1=50, lux=1500.0), st)
            r = ev(tele(led1=50, lux=1500.0), st, NOON + 10, lay(light="increase", light_action=0.5))
            self.assertEqual(r["desired"]["led1"], 50)                          # 확신 모자람 → 목표 안이라 그대로
            self.assertIn("led", r["laya"]["target_skip"])

    def test_humid(self):
        with Patch(autoctl, TARGET_HUMID=True), Patch(laya, HUMID_ENABLED=True):
            r = ev(hv(temperature=23.0, humidity=72.0), autoctl.new_state(), NOON, lay2(humid="on"))
            self.assertFalse(r["desired"]["humid"])
            self.assertEqual(r["laya"]["humid"]["skipped"], "범위 안 — 목표 추종 규칙")
            with Patch(autoctl, LAYA_IN_RANGE=True):
                r = ev(hv(temperature=23.0, humidity=72.0), autoctl.new_state(), NOON, lay2(humid="on"))
                self.assertTrue(r["desired"]["humid"])
                self.assertEqual(r["source"]["humid"], "laya")
                self.assertTrue(r["laya"]["humid"]["used"])
                self.assertIn("humid", r["laya"]["in_range"])


class V6OnOffTests(unittest.TestCase):
    """LAYA_HEATER=1 · HEATER_PWM=0 에서 r6(4 선택지) 히터 답 — 쓸 수 없음을 알림."""

    def test_alert_when_enabled(self):
        with Patch(laya, HEATER_ENABLED=True):
            r = ev(hv(temperature=19.0), autoctl.new_state(), NOON, lay6(heater="up"))
            self.assertEqual(r["desired"]["heater"], 100)                     # 규칙(온도 < 최저)
            self.assertEqual(r["source"]["heater"], "rules")
            self.assertFalse(r["laya"]["heater"]["used"])
            self.assertTrue(r["laya"]["heater"]["v6"])
            self.assertIn("4 선택지", r["laya"]["heater"]["skipped"])
            self.assertTrue(any("HEATER_PWM=1 을 먼저" in x for x in r["alerts"]))

    def test_note_only_when_switch_off(self):
        r = ev(hv(temperature=19.0), autoctl.new_state(), NOON, lay6(heater="off", hc=0.99))
        self.assertIn("4 선택지", r["laya"]["heater"]["skipped"])
        self.assertFalse(any("HEATER_PWM" in x for x in r["alerts"]))

    def test_r5_answers_unchanged(self):
        with Patch(laya, HEATER_ENABLED=True):
            r = ev(hv(temperature=19.0), autoctl.new_state(), NOON, lay2(heater="on"))
            self.assertEqual(r["source"]["heater"], "laya")
            self.assertNotIn("v6", r["laya"]["heater"])


if __name__ == "__main__":
    unittest.main()
