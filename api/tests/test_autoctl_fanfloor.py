# -*- coding: utf-8 -*-
"""
배기팬 습도 하한 시험 (0.9.29, 설계 helpai-decision docs/17 §11).

    cd api && python -m unittest -v tests.test_autoctl_fanfloor

  · 작물 값은 test_autoctl 의 가짜 값(FAKE: 낮 온도 20 ~ 26, 낮 습도 60 ~ 80).
"""
import unittest

from app import autoctl
from tests.test_autoctl import CAL_OK, NOON, PROF, lay, tele
from tests.test_autoctl_heater import Patch


def ev(values, st, now=NOON, ans=None):
    return autoctl.evaluate(PROF, values, CAL_OK, 1.0, st, now, False, ans, None if ans else "없음")


class FanHumidFloorTests(unittest.TestCase):
    def test_cold_and_wet_keeps_33(self):
        r = ev(tele(fan1=33, temperature=19.0, humidity=85.0), autoctl.new_state())   # 0.9.28: 온도 낮음 → 0
        self.assertEqual(r["desired"]["fan1"], 33)
        self.assertIn("배기팬: 습도 85 % > 최대 80 % — 33 % 아래로 안 내림 (온도 낮음 대신)", r["rules"])

    def test_raises_from_zero(self):
        r = ev(tele(fan1=0, temperature=19.0, humidity=85.0), autoctl.new_state())
        self.assertEqual(r["desired"]["fan1"], 33)

    def test_not_wet_still_zero(self):
        r = ev(tele(fan1=33, temperature=19.0, humidity=78.0), autoctl.new_state())
        self.assertEqual(r["desired"]["fan1"], 0)
        self.assertIn("배기팬: 온도 낮음", r["rules"])

    def test_overrides_laya_off_and_hold(self):
        r = ev(tele(fan1=33, temperature=19.0, humidity=85.0), autoctl.new_state(), NOON, lay(fan="off", conf=0.94))
        self.assertEqual(r["desired"]["fan1"], 33)
        self.assertEqual(r["source"]["fan"], "rules")
        self.assertIn("fan_floor", r["laya"])
        r = ev(tele(fan1=0, temperature=19.0, humidity=85.0), autoctl.new_state(), NOON, lay(fan="hold"))
        self.assertEqual(r["desired"]["fan1"], 33)
        r = ev(tele(fan1=66, temperature=19.0, humidity=85.0), autoctl.new_state(), NOON, lay(fan="down"))
        self.assertEqual(r["desired"]["fan1"], 33)                       # 66 → 33 내림은 그대로 허용

    def test_switch_off_is_0928(self):
        with Patch(autoctl, FAN_HUMID_FLOOR=False):
            r = ev(tele(fan1=33, temperature=19.0, humidity=85.0), autoctl.new_state())
            self.assertEqual(r["desired"]["fan1"], 0)

    def test_suspect_keeps_output(self):
        r = ev(tele(fan1=0, temperature=19.0, humidity=85.0), autoctl.new_state(), NOON, lay(suspect="true"))
        self.assertEqual(r["desired"]["fan1"], 0)                        # 데이터 이상이면 출력 유지 그대로
        self.assertEqual(r["source"]["fan"], "laya-hold")


if __name__ == "__main__":
    unittest.main()
