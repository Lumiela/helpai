# -*- coding: utf-8 -*-
"""
목표 추종 시험 (0.9.27, 설계서 helpai-decision docs/17).

    cd api && python -m unittest -v tests.test_autoctl_target

  · 작물 값은 test_autoctl 의 가짜 값(FAKE: 낮 온도 20 ~ 26 → 목표 23, 낮 습도 60 ~ 80 → 목표 70, 조도 1000 ~ 2000 → 목표 1500).
  · 스위치(AUTO_TARGET_*)는 모듈 상수를 시험마다 잠시 바꾼다. 운영 기본은 모두 켬이고, 시험은 tests/__init__.py 가 모두 0 으로 시작해
    꺼짐 = 0.9.26 과 같은지 본다.
"""
import unittest

from app import autoctl, crops
from tests.test_autoctl import CAL_OK, FAKE, NOON, PROF, lay, tele
from tests.test_autoctl_heater import Patch, hv, lay2


def ev(values, st, now=NOON, ans=None, prof=PROF):
    return autoctl.evaluate(prof, values, CAL_OK, 1.0, st, now, False, ans, None if ans else "없음")


ON_ALL = dict(TARGET_LUX=True, TARGET_HUMID=True, TARGET_TEMP=True)


class TargetValueTests(unittest.TestCase):
    def test_midpoint_and_profile_target(self):
        self.assertEqual(autoctl.target_of({"min": 20.0, "max": 26.0}), 23.0)
        self.assertEqual(autoctl.target_of({"min": 20.0, "max": 26.0, "target": 24.5}), 24.5)
        self.assertEqual(autoctl.target_of({"min": 20.0, "max": 26.0, "target": 30.0}), 23.0)   # 범위 밖이면 중간값
        self.assertIsNone(autoctl.target_of(None))

    def test_crop_table_target_validated(self):
        p = crops.validate("t1", dict(FAKE, name="x", temp_day={"min": 20, "max": 26, "target": 24}))
        self.assertEqual(p["temp_day"], {"min": 20.0, "max": 26.0, "target": 24.0})
        self.assertNotIn("target", p["temp_night"])
        for bad in (27, "24", True):
            with self.assertRaises(ValueError):
                crops.validate("t2", dict(FAKE, name="x", temp_day={"min": 20, "max": 26, "target": bad}))

    def test_supabase_row_target_optional(self):
        row = crops.item_to_row("t3", dict(FAKE, name="x", lux_day={"min": 1000, "max": 2000, "target": 1800}))
        self.assertEqual(row["lux_day_target"], 1800)
        self.assertNotIn("temp_day_target", row)
        p = crops.validate("t3", crops.row_to_item(row))
        self.assertEqual(p["lux_day"]["target"], 1800.0)
        self.assertNotIn("target", p["temp_day"])

    def test_status_shows_targets(self):
        r = ev(tele(), autoctl.new_state())
        self.assertEqual(r["target"]["values"], {"temp": 23.0, "humidity": 70.0, "lux": 1500.0})
        self.assertEqual(r["target"]["enabled"], {"temp": False, "humidity": False, "lux": False})


class CodeDefaultTests(unittest.TestCase):
    def test_switches_default_on_without_env(self):
        import os
        import subprocess
        import sys
        env = {k: v for k, v in os.environ.items() if not k.startswith("AUTO_TARGET_")}
        code = "from app import autoctl as a; print(a.TARGET_LUX, a.TARGET_HUMID, a.TARGET_TEMP)"
        out = subprocess.run([sys.executable, "-c", code], cwd=os.path.join(os.path.dirname(__file__), ".."),
                             env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip().splitlines()[-1], "True True True", out.stderr[-500:])


class DefaultOffTests(unittest.TestCase):
    """스위치를 모두 끄면 범위 안에서는 아무것도 바꾸지 않는다(0.9.26 그대로)."""

    def test_in_range_no_change(self):
        st = autoctl.new_state()
        ev(tele(led1=50, lux=1100.0), st)
        r = ev(tele(led1=50, lux=1100.0, fan1=0, temperature=25.8, humidity=78.0), st, NOON + 100)
        self.assertEqual(r["desired"]["led1"], 50)
        self.assertEqual(r["desired"]["fan1"], 0)


class LuxTargetTests(unittest.TestCase):
    def test_steps_toward_target_with_wait(self):
        with Patch(autoctl, TARGET_LUX=True):
            st = autoctl.new_state()
            ev(tele(led1=50, lux=1100.0), st)                                   # 첫 판정: 지금 밝기에서 이어서
            r = ev(tele(led1=50, lux=1100.0), st, NOON + 10)                    # 1100 < 1500 × 0.85
            self.assertEqual(r["desired"]["led1"], 55)
            self.assertIn("LED: 조도 목표 아래(목표 1500 lx)", r["rules"])
            self.assertEqual(ev(tele(led1=55, lux=1200.0), st, NOON + 40)["desired"]["led1"], 55)   # 60초 기다림
            self.assertEqual(ev(tele(led1=55, lux=1200.0), st, NOON + 71)["desired"]["led1"], 60)
            self.assertEqual(ev(tele(led1=60, lux=1400.0), st, NOON + 200)["desired"]["led1"], 60)  # 허용폭 안
            r = ev(tele(led1=60, lux=1900.0), st, NOON + 300)                   # 1900 > 1500 × 1.15
            self.assertEqual(r["desired"]["led1"], 55)
            self.assertIn("LED: 조도 목표 위(목표 1500 lx)", r["rules"])

    def test_out_of_range_keeps_old_rule(self):
        with Patch(autoctl, TARGET_LUX=True):
            st = autoctl.new_state()
            ev(tele(led1=50), st)
            r = ev(tele(led1=50, lux=500.0), st, NOON + 10)
            self.assertEqual(r["desired"]["led1"], 60)                          # 범위 밖은 10 %씩 그대로
            self.assertIn("LED: 조도 낮음", r["rules"])

    def test_laya_skipped_in_range_used_out_of_range(self):
        with Patch(autoctl, TARGET_LUX=True):
            st = autoctl.new_state()
            ev(tele(led1=50, lux=1500.0), st)
            r = ev(tele(led1=50, lux=1500.0), st, NOON + 10, lay(light="increase"))
            self.assertEqual(r["desired"]["led1"], 50)                          # 목표 안 → Laya '올림' 안 씀
            self.assertEqual(r["source"]["led"], "rules")
            self.assertIn("led", r["laya"]["target_skip"])
            r = ev(tele(led1=50, lux=500.0), st, NOON + 20, lay(t=NOON + 15, light="increase"))
            self.assertEqual(r["desired"]["led1"], 60)                          # 범위 밖 → Laya 그대로
            self.assertEqual(r["source"]["led"], "laya")


class FanTargetTests(unittest.TestCase):
    def test_temp_above_target_raises_and_returns(self):
        with Patch(autoctl, TARGET_TEMP=True):
            st = autoctl.new_state()
            r = ev(tele(fan1=0, temperature=24.5, humidity=65.0), st)           # 24.5 > 23 + 1
            self.assertEqual(r["desired"]["fan1"], 33)
            self.assertIn("배기팬: 온도 목표 위(목표 23 ℃)", r["rules"])
            r = ev(tele(fan1=33, temperature=23.5, humidity=65.0), st, NOON + 130)
            self.assertEqual(r["desired"]["fan1"], 33)                          # 허용폭 안 → 유지
            r = ev(tele(fan1=33, temperature=23.0, humidity=65.0), st, NOON + 260)
            self.assertEqual(r["desired"]["fan1"], 0)
            self.assertIn("배기팬: 목표로 돌아옴", r["rules"])

    def test_temp_below_target_steps_down_unless_humid_near_top(self):
        with Patch(autoctl, TARGET_TEMP=True, TARGET_HUMID=True):
            st = autoctl.new_state()
            r = ev(tele(fan1=33, temperature=21.5, humidity=72.0), st)          # 차고 습도 ≤ 목표 + 3 → 내림
            self.assertEqual(r["desired"]["fan1"], 0)
            self.assertIn("배기팬: 온도 목표 아래(목표 23 ℃)", r["rules"])
            r = ev(tele(fan1=33, temperature=21.5, humidity=78.0), autoctl.new_state())   # 습도 위쪽 끝 근처 → 유지
            self.assertEqual(r["desired"]["fan1"], 33)
            self.assertTrue(any(x.startswith("배기팬: 온도 목표 아래지만 습도 78") for x in r["rules"]))
        with Patch(autoctl, TARGET_TEMP=True):                                  # 습도 스위치 끔: 최대 − 5 = 75 기준
            self.assertEqual(ev(tele(fan1=33, temperature=21.5, humidity=76.0), autoctl.new_state())["desired"]["fan1"], 33)
            self.assertEqual(ev(tele(fan1=33, temperature=21.5, humidity=74.0), autoctl.new_state())["desired"]["fan1"], 0)

    def test_humidity_above_target_raises(self):
        with Patch(autoctl, TARGET_HUMID=True):
            st = autoctl.new_state()
            r = ev(tele(fan1=0, temperature=23.0, humidity=74.0), st)           # 74 > 70 + 3
            self.assertEqual(r["desired"]["fan1"], 33)
            self.assertIn("배기팬: 습도 목표 위(목표 70 %)", r["rules"])
            r = ev(tele(fan1=0, temperature=20.5, humidity=74.0), autoctl.new_state())   # 최저 + 1 ℃ 아래 → 안 올림
            self.assertEqual(r["desired"]["fan1"], 0)

    def test_laya_used_out_of_range_skipped_in_range(self):
        with Patch(autoctl, TARGET_TEMP=True):
            st = autoctl.new_state()
            r = ev(tele(fan1=0, temperature=23.0, humidity=65.0), st, NOON, lay(fan="up"))
            self.assertEqual(r["desired"]["fan1"], 0)
            self.assertEqual(r["source"]["fan"], "rules")
            self.assertIn("fan", r["laya"]["target_skip"])
            r = ev(tele(fan1=0, temperature=27.0, humidity=65.0), autoctl.new_state(), NOON, lay(fan="up"))
            self.assertEqual(r["desired"]["fan1"], 33)
            self.assertEqual(r["source"]["fan"], "laya")


class HeaterTargetTests(unittest.TestCase):
    def test_on_below_target_off_at_target(self):
        with Patch(autoctl, TARGET_TEMP=True):
            st = autoctl.new_state()
            r = ev(hv(temperature=21.5, humidity=70.0), st)                     # 21.5 < 23 − 1 (최저 20 보다는 위)
            self.assertEqual(r["desired"]["heater"], 100)
            self.assertIn("히터: 온도 목표 아래(목표 23 ℃)", r["rules"])
            r = ev(hv(temperature=22.5, heater=100, humidity=70.0), st, NOON + 200)
            self.assertEqual(r["desired"]["heater"], 100)                       # 최저 + 1 넘어도 목표 전엔 유지
            r = ev(hv(temperature=23.0, heater=100, humidity=70.0), st, NOON + 210)
            self.assertEqual(r["desired"]["heater"], 0)
            self.assertIn("히터: 온도 ≥ 목표 23 ℃", r["rules"])

    def test_off_kept_below_temp_cap(self):
        prof = crops.validate("hot", dict(FAKE, name="x", temp_day={"min": 22, "max": 34}))   # 목표 28 = 상한
        with Patch(autoctl, TARGET_TEMP=True):
            st = autoctl.new_state()
            ev(hv(temperature=25.0, humidity=70.0), st, prof=prof)
            r = ev(hv(temperature=27.0, heater=100, humidity=70.0), st, NOON + 200, prof=prof)
            self.assertEqual(r["desired"]["heater"], 0)                         # 상한 28 − 1 = 27 에서 끔
            self.assertTrue(any(x.startswith("히터: 온도 ≥ 목표 27") for x in r["rules"]))

    def test_limits_still_first(self):
        with Patch(autoctl, TARGET_TEMP=True):
            st = autoctl.new_state()
            ev(hv(temperature=21.5, humidity=70.0), st)
            r = ev(hv(temperature=21.8, heater=100, humidity=70.0), st, NOON + 600)   # 연속 10 분
            self.assertEqual(r["desired"]["heater"], 0)
            self.assertTrue(any("연속 켬" in x for x in r["rules"]))

    def test_laya_skipped_in_range(self):
        with Patch(autoctl, TARGET_TEMP=True), Patch(autoctl.laya, HEATER_ENABLED=True):
            st = autoctl.new_state()
            r = ev(hv(temperature=21.5, humidity=70.0), st, NOON, lay2(heater="off"))
            self.assertEqual(r["desired"]["heater"], 100)
            self.assertEqual(r["laya"]["heater"]["skipped"], "범위 안 — 목표 추종 규칙")
            r = ev(hv(temperature=19.0, humidity=70.0), autoctl.new_state(), NOON, lay2(heater="on"))
            self.assertEqual(r["source"]["heater"], "laya")                     # 범위 밖 → Laya 그대로


class HumidTargetTests(unittest.TestCase):
    def test_on_below_target_band_off_at_target(self):
        with Patch(autoctl, TARGET_HUMID=True):
            st = autoctl.new_state()
            r = ev(hv(humidity=66.0), st)                                       # 66 < 70 − 3 (최저 60 보다는 위)
            self.assertTrue(r["desired"]["humid"])
            self.assertIn("가습: 습도 목표 아래(목표 70 %)", r["rules"])
            r = ev(hv(humidity=69.0, humid=True), st, NOON + 200)
            self.assertTrue(r["desired"]["humid"])
            r = ev(hv(humidity=70.0, humid=True), st, NOON + 210)
            self.assertFalse(r["desired"]["humid"])
            self.assertIn("가습: 습도 ≥ 목표 70 %", r["rules"])
            self.assertFalse(ev(hv(humidity=68.0), autoctl.new_state())["desired"]["humid"])   # 허용폭 안

    def test_default_rule_unchanged(self):
        st = autoctl.new_state()
        self.assertFalse(ev(hv(humidity=66.0), st)["desired"]["humid"])        # 끈 상태: 최저 60 아래에서만


if __name__ == "__main__":
    unittest.main()
