# -*- coding: utf-8 -*-
"""
히터 · 가습 자동 제어 시험 (0.9.23, 설계서 helpai-decision docs/13 §4-8 · 0.9.25 제습 데움 docs/15 §4).

    cd api && python -m unittest -v tests.test_autoctl_heater

  · 작물 값은 test_autoctl 의 가짜 값(FAKE: 낮 온도 20 ~ 26 · 밤 16 ~ 22, 낮 습도 60 ~ 80 · 밤 65 ~ 85, 광주기 06 ~ 22 시).
  · 정답 기준은 docs/12 §2 (Laya r5 가 배운 규칙)와 docs/13 §4-3 강제 한도.
"""
import asyncio
import time
import unittest

from app import alerts, autoctl, laya
from tests.test_autoctl import CAL_OK, NIGHT, NOON, PROF, LoopTests, tele


def hv(**kw):
    """히터 · 가습을 보고하는 큐브(제어기 1.8.6~)의 텔레메트리. 기본: 둘 다 꺼짐 · 팬 0, 온도 · 습도 범위 안."""
    v = {"heater": 0, "humid": False, "fan1": 0}
    v.update(kw)
    return tele(**v)


def lay2(t=NOON - 10, heater="hold", humid="hold", hc=0.98, mc=0.98, suspect="false", sc=0.98):
    q = ("fan_action", "light_action", "irrigate_now", "plant_stress", "data_suspect", "heater_action",
         "humidifier_action")
    c = {k: 0.98 for k in q}
    c.update(heater_action=hc, humidifier_action=mc, data_suspect=sc)
    return {"t": t, "age": 10.0, "revision": "2026-12-04_r5", "confidence": c,
            "top": {"fan_action": "hold", "light_action": "hold", "irrigate_now": "false", "plant_stress": "none",
                    "data_suspect": suspect, "heater_action": heater, "humidifier_action": humid}}


def ev(values, st, now=NOON, ans=None):
    return autoctl.evaluate(PROF, values, CAL_OK, 1.0, st, now, False, ans, None if ans else "없음")


class Patch:
    """모듈 상수를 잠시 바꾼다."""

    def __init__(self, mod, **kw):
        self.mod, self.kw, self.old = mod, kw, {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.old[k] = getattr(self.mod, k)
            setattr(self.mod, k, v)

    def __exit__(self, *a):
        for k, v in self.old.items():
            setattr(self.mod, k, v)


class HeaterRuleTests(unittest.TestCase):
    """§4-2 히터 규칙 줄마다."""

    def test_old_firmware_not_touched(self):
        r = ev(tele(temperature=15.0), autoctl.new_state())
        self.assertNotIn("heater", r["desired"])
        self.assertNotIn("humid", r["desired"])
        self.assertNotIn("heater", r["source"])
        self.assertEqual(set(autoctl.diff(r["desired"], r["readings"])) - {"fan1", "led1", "pump"}, set())

    def test_low_turns_on_and_band_turns_off(self):
        st = autoctl.new_state()
        r = ev(hv(temperature=19.5), st)                                      # 5: 온도 < 최저 20 → 켬
        self.assertEqual(r["desired"]["heater"], 100)
        self.assertEqual(r["source"]["heater"], "rules")
        self.assertIn("히터: 온도 낮음(최저 20 ℃)", r["rules"])
        self.assertEqual(autoctl.diff(r["desired"], r["readings"])["heater"], 100)
        later = NOON + 200
        self.assertEqual(ev(hv(temperature=20.5, heater=100), st, later)["desired"]["heater"], 100)   # 6: 유지
        r = ev(hv(temperature=21.0, heater=100), st, later + 10)              # 4: 최저 + 1 → 끔
        self.assertEqual(r["desired"]["heater"], 0)
        self.assertTrue(any(x.startswith("히터: 온도 ≥ 최저 + 1") for x in r["rules"]))
        self.assertEqual(ev(hv(temperature=20.5), autoctl.new_state())["desired"]["heater"], 0)       # 꺼짐 · 범위 안

    def test_unusable_temperature_turns_off(self):
        for t in (None, 130.0, -45.0):
            st = autoctl.new_state()
            ev(hv(temperature=19.0), st)                                      # 켬
            r = ev(hv(temperature=t, heater=100), st, NOON + 10)              # 1: 최소 유지 안이어도 끔
            self.assertEqual(r["desired"]["heater"], 0, t)
            self.assertEqual(st["heater"]["limit"], "온도를 믿을 수 없음")

    def test_min_hold_three_minutes(self):
        st = autoctl.new_state()
        ev(hv(temperature=19.0), st)
        self.assertEqual(ev(hv(temperature=22.0, heater=100), st, NOON + 170)["desired"]["heater"], 100)
        self.assertEqual(ev(hv(temperature=22.0, heater=100), st, NOON + 190)["desired"]["heater"], 0)
        self.assertEqual(ev(hv(temperature=19.0), st, NOON + 300)["desired"]["heater"], 0)            # 끈 뒤 3 분
        self.assertEqual(ev(hv(temperature=19.0), st, NOON + 380)["desired"]["heater"], 100)

    def test_starts_from_reported_state(self):
        st = autoctl.new_state()
        r = ev(hv(temperature=20.5, heater=100), st)                          # 자동 제어를 켰을 때 이미 켜져 있음
        self.assertEqual(r["desired"]["heater"], 100)
        self.assertEqual(autoctl.diff(r["desired"], r["readings"]), {})
        self.assertTrue(st["heater"]["want"])


class HeaterLimitTests(unittest.TestCase):
    """§4-3 강제 한도 · §4-4 재전송 고리."""

    def test_run_ten_minutes_then_rest_without_resend(self):
        st = autoctl.new_state()
        ev(hv(temperature=19.0), st)                                          # NOON 켬
        ev(hv(temperature=19.0, heater=100), st, NOON + 10)
        r = ev(hv(temperature=19.2, heater=100), st, NOON + 600)              # 10 분 → 끔
        self.assertEqual(r["desired"]["heater"], 0)
        self.assertEqual(r["source"]["heater"], "limit")
        self.assertTrue(any("연속 켬 10분" in x for x in r["rules"]))
        r = ev(hv(temperature=19.2), st, NOON + 700)                          # 쉼 중(2 분): 낮아도 켜지 않음
        self.assertEqual(r["desired"]["heater"], 0)
        self.assertNotIn("heater", autoctl.diff(r["desired"], r["readings"]))   # 재전송 없음
        self.assertTrue(st["heater"]["limit"].startswith("쉼 중"))
        self.assertEqual(ev(hv(temperature=19.2), st, NOON + 790)["desired"]["heater"], 100)          # 쉼 + 최소 유지 뒤

    def test_device_turned_itself_off_is_not_resent(self):
        st = autoctl.new_state()
        ev(hv(temperature=19.0), st)
        ev(hv(temperature=19.0, heater=100), st, NOON + 10)                   # 켜진 것을 봄
        r = ev(hv(temperature=19.3, heater=0), st, NOON + 595)                # 펌웨어가 먼저 끔
        self.assertEqual(r["desired"]["heater"], 0)
        self.assertEqual(autoctl.diff(r["desired"], r["readings"]), {})       # 켬을 다시 보내지 않는다
        self.assertEqual(r["source"]["heater"], "limit")
        self.assertTrue(any("장치가 스스로 끔" in x for x in r["rules"]))
        self.assertEqual(ev(hv(temperature=19.3), st, NOON + 700)["desired"]["heater"], 0)            # 쉼 2 분

    def test_not_yet_applied_on_is_not_device_off(self):
        st = autoctl.new_state()
        ev(hv(temperature=19.0), st)                                          # 켬을 보냈지만 아직 보고는 0
        r = ev(hv(temperature=19.0), st, NOON + 20)
        self.assertEqual(r["desired"]["heater"], 100)                         # 그대로 켬(tick 이 15 초 뒤 재전송)

    def test_temperature_cap_and_resume(self):
        st = autoctl.new_state()
        ev(hv(temperature=19.0), st)
        r = ev(hv(temperature=28.0, heater=100), st, NOON + 30)               # 최소 유지 안이어도 끔
        self.assertEqual(r["desired"]["heater"], 0)
        self.assertEqual(r["source"]["heater"], "limit")
        self.assertTrue(st["heater"]["cap"])
        ev(hv(temperature=26.0), st, NOON + 300)
        self.assertTrue(st["heater"]["cap"])
        ev(hv(temperature=24.9), st, NOON + 310)
        self.assertFalse(st["heater"]["cap"])
        self.assertEqual(ev(hv(temperature=19.0), st, NOON + 400)["desired"]["heater"], 100)

    def test_hourly_cap(self):
        st = autoctl.new_state()
        st["heater"].update(want=False, reported=False, runs=[(NOON - 3000, NOON - 300)])   # 지난 60 분 45 분 켬
        r = ev(hv(temperature=19.0), st)
        self.assertEqual(r["desired"]["heater"], 0)
        self.assertTrue(any("지난 60분 켬 45분" in x for x in r["rules"]))
        self.assertEqual(ev(hv(temperature=19.0), st, NOON + 700)["desired"]["heater"], 100)   # 일부가 60 분 밖으로

    def test_night_switch(self):
        self.assertTrue(autoctl.HEATER_NIGHT)                                 # 0.9.24 기본: 밤에도 제어
        self.assertEqual(ev(hv(temperature=15.0), autoctl.new_state(), NIGHT)["desired"]["heater"], 100)   # 밤 최저 16
        self.assertEqual(ev(hv(temperature=17.0), autoctl.new_state(), NIGHT)["desired"]["heater"], 0)     # 밤 범위 안
        with Patch(autoctl, HEATER_NIGHT=False):
            st = autoctl.new_state()
            r = ev(hv(temperature=15.0), st, NIGHT)
            self.assertEqual(r["desired"]["heater"], 0)
            self.assertEqual(st["heater"]["limit"], "야간 가동 꺼 둠(HEATER_NIGHT=0)")
            st = autoctl.new_state()
            ev(hv(temperature=19.0), st, NIGHT - 3600 * 2)                    # 21:30 켬
            self.assertEqual(ev(hv(temperature=19.0, heater=100), st, NIGHT)["desired"]["heater"], 0)    # 밤이 되면 끔

    def test_data_suspect_turns_devices_off_fan_led_hold(self):
        st = autoctl.new_state()
        ev(hv(temperature=19.0, humidity=50.0), st)                           # 둘 다 켬
        a = lay2(t=NOON + 20, suspect="true")
        r = ev(hv(temperature=19.0, humidity=50.0, heater=100, humid=True, fan1=33, led1=50), st, NOON + 30, a)
        self.assertEqual((r["desired"]["heater"], r["desired"]["humid"]), (0, False))
        self.assertEqual((r["source"]["heater"], r["source"]["humid"]), ("limit", "limit"))
        self.assertEqual((r["desired"]["fan1"], r["source"]["fan"]), (33, "laya-hold"))   # 팬 · LED 는 출력 유지
        r = ev(hv(temperature=19.0, humidity=50.0), autoctl.new_state(), NOON, lay2(suspect="true", sc=0.7))
        self.assertEqual(r["desired"]["heater"], 100)                         # 확신 0.8 미만이면 규칙


class HumidRuleTests(unittest.TestCase):
    """§4-2 가습 규칙 줄마다."""

    def test_rows(self):
        st = autoctl.new_state()
        r = ev(hv(humidity=55.0), st)                                         # 습도 < 최저 60 → 켬
        self.assertIs(r["desired"]["humid"], True)
        self.assertIn("가습: 습도 낮음(최저 60 %)", r["rules"])
        self.assertIs(ev(hv(humidity=64.0, humid=True), st, NOON + 200)["desired"]["humid"], True)   # 유지
        self.assertIs(ev(hv(humidity=65.0, humid=True), st, NOON + 210)["desired"]["humid"], False)  # 최저 + 5 → 끔
        self.assertIs(ev(hv(humidity=62.0), autoctl.new_state())["desired"]["humid"], False)

    def test_wet_missing_and_temp_rise_turn_off(self):
        for kw in ({"humidity": 85.0}, {"humidity": None}):
            st = autoctl.new_state()
            ev(hv(humidity=55.0), st)
            self.assertIs(ev(hv(humid=True, **kw), st, NOON + 10)["desired"]["humid"], False, kw)
        st = autoctl.new_state()
        for i in range(0, 3601, 60):                                          # 60 분 동안 20 → 22.6 ℃
            ev(hv(temperature=20.0 + 2.6 * i / 3600, humidity=62.0), st, NOON + i)
        self.assertAlmostEqual(autoctl.temp_change_60m(st, 22.6, NOON + 3600), 2.6, places=1)
        st["humid"]["changed_at"] = 0.0
        r = ev(hv(temperature=22.6, humidity=55.0), st, NOON + 3660)          # 습도는 낮아도 켜지 않음
        self.assertIs(r["desired"]["humid"], False)

    def test_run_ten_minutes_rest_five(self):
        st = autoctl.new_state()
        ev(hv(humidity=50.0), st)
        ev(hv(humidity=52.0, humid=True), st, NOON + 10)
        r = ev(hv(humidity=58.0, humid=True), st, NOON + 600)
        self.assertIs(r["desired"]["humid"], False)
        self.assertTrue(any("연속 켬 10분 → 5분 쉼" in x for x in r["rules"]))
        self.assertIs(ev(hv(humidity=55.0), st, NOON + 850)["desired"]["humid"], False)    # 쉼 5 분
        self.assertIs(ev(hv(humidity=55.0), st, NOON + 910)["desired"]["humid"], True)


class HeaterLayaTests(unittest.TestCase):
    """§4-5 Laya 연결 — 스위치 · 문턱 · 한 번만."""

    def test_switch_off_shows_only(self):
        r = ev(hv(temperature=20.5), autoctl.new_state(), NOON, lay2(heater="on", hc=0.95))
        self.assertEqual(r["desired"]["heater"], 0)                           # 규칙: 범위 안 → 꺼짐 유지
        self.assertEqual(r["source"]["heater"], "rules")
        self.assertEqual(r["laya"]["heater"], {"answer": "on", "confidence": 0.95, "enabled": False, "used": False})

    def test_switch_on_thresholds(self):
        with Patch(laya, HEATER_ENABLED=True):
            r = ev(hv(temperature=20.5), autoctl.new_state(), NOON, lay2(heater="on", hc=0.95))
            self.assertEqual((r["desired"]["heater"], r["source"]["heater"]), (100, "laya"))
            self.assertIn("히터: Laya 켬 (확신 0.95)", r["rules"])
            r = ev(hv(temperature=20.5), autoctl.new_state(), NOON, lay2(heater="on", hc=0.85))
            self.assertEqual((r["desired"]["heater"], r["source"]["heater"]), (0, "rules"))   # 0.9 미만 → 규칙
            r = ev(hv(temperature=19.5), autoctl.new_state(), NOON, lay2(heater="hold", hc=0.8))
            self.assertEqual((r["desired"]["heater"], r["source"]["heater"]), (0, "laya"))    # 유지 0.75 이상
            st = autoctl.new_state()
            ev(hv(temperature=19.0), st)
            r = ev(hv(temperature=20.3, heater=100), st, NOON + 200, lay2(t=NOON + 190, heater="off", hc=0.8))
            self.assertEqual(r["desired"]["heater"], 0)                       # 끔 0.75 이상

    def test_laya_cannot_break_limits(self):
        with Patch(laya, HEATER_ENABLED=True):
            r = ev(hv(temperature=28.5), autoctl.new_state(), NOON, lay2(heater="on", hc=0.99))
            self.assertEqual(r["desired"]["heater"], 0)                       # 온도 상한
            st = autoctl.new_state()
            ev(hv(temperature=19.0), st)
            r = ev(hv(temperature=19.0, heater=100), st, NOON + 60, lay2(t=NOON + 50, heater="off", hc=0.99))
            self.assertEqual(r["desired"]["heater"], 100)                     # 최소 유지 3 분
            with Patch(autoctl, HEATER_NIGHT=False):
                self.assertEqual(ev(hv(temperature=15.0), autoctl.new_state(), NIGHT,
                                    lay2(t=NIGHT - 10, heater="on", hc=0.99))["desired"]["heater"], 0)   # 야간 꺼 둠

    def test_same_answer_changes_once(self):
        with Patch(laya, HEATER_ENABLED=True):
            st = autoctl.new_state()
            a = lay2(heater="on", hc=0.95)
            ev(hv(temperature=20.5), st, NOON, a)
            ev(hv(temperature=20.5, heater=100), st, NOON + 20, a)
            ev(hv(temperature=20.5, heater=0), st, NOON + 40, a)              # 장치가 끔 → 쉼
            st["heater"]["rest_until"] = 0.0
            st["heater"]["changed_at"] = 0.0
            self.assertEqual(ev(hv(temperature=20.5), st, NOON + 60, a)["desired"]["heater"], 0)   # 같은 답으로 다시 안 켬
            self.assertEqual(ev(hv(temperature=20.5), st, NOON + 70, lay2(t=NOON + 65, heater="on", hc=0.95))
                             ["desired"]["heater"], 100)

    def test_r3_record_without_question_is_rules(self):
        a = lay2()
        del a["top"]["heater_action"]
        with Patch(laya, HEATER_ENABLED=True):
            r = ev(hv(temperature=19.0), autoctl.new_state(), NOON, a)
        self.assertEqual((r["desired"]["heater"], r["source"]["heater"]), (100, "rules"))
        self.assertNotIn("heater", r["laya"])


class DryHeatTests(unittest.TestCase):
    """0.9.25 제습 데움(helpai-decision docs/15 §4). 가짜 작물 낮: 온도 20 ~ 26, 습도 60 ~ 80 → 켬 < 22, 끔 ≥ 23, 나옴 ≤ 77 %."""

    def test_default_on(self):
        self.assertTrue(autoctl.HEATER_DRY)

    def test_wet_turns_on_below_min_plus_two(self):
        r = ev(hv(temperature=21.5, humidity=85.0), autoctl.new_state())
        self.assertEqual((r["desired"]["heater"], r["source"]["heater"]), (100, "rules"))
        self.assertIn("히터: 제습 데움(습도 85 % > 80 %)", r["rules"])
        self.assertEqual(ev(hv(temperature=22.0, humidity=85.0), autoctl.new_state())["desired"]["heater"], 0)
        self.assertEqual(ev(hv(temperature=21.5, humidity=75.0), autoctl.new_state())["desired"]["heater"], 0)

    def test_wet_keeps_on_until_min_plus_three(self):
        st = autoctl.new_state()
        ev(hv(temperature=21.5, humidity=85.0), st)
        r = ev(hv(temperature=22.5, humidity=84.0, heater=100), st, NOON + 200)   # 제습 아니면 최저 + 1 에서 끔
        self.assertEqual(r["desired"]["heater"], 100)
        r = ev(hv(temperature=23.0, humidity=83.0, heater=100), st, NOON + 260)
        self.assertEqual(r["desired"]["heater"], 0)
        self.assertIn("히터: 온도 ≥ 최저 + 3 ℃(제습)", r["rules"])

    def test_hysteresis(self):
        st = autoctl.new_state()
        for h, want in ((80.0, False), (80.5, True), (78.0, True), (77.1, True), (77.0, False), (79.0, False)):
            ev(hv(temperature=24.0, humidity=h), st)
            self.assertEqual(st["heater"]["dry"], want, h)
        ev(hv(temperature=24.0, humidity=None), st)
        self.assertFalse(st["heater"]["dry"])

    def test_leaving_dry_turns_off_at_min_plus_one(self):
        st = autoctl.new_state()
        ev(hv(temperature=21.5, humidity=85.0), st)
        self.assertEqual(ev(hv(temperature=21.6, humidity=78.0, heater=100), st, NOON + 200)["desired"]["heater"], 100)
        r = ev(hv(temperature=21.6, humidity=77.0, heater=100), st, NOON + 220)
        self.assertEqual(r["desired"]["heater"], 0)
        self.assertTrue(any(x.startswith("히터: 온도 ≥ 최저 + 1") for x in r["rules"]))

    def test_switch_off_is_0924(self):
        with Patch(autoctl, HEATER_DRY=False):
            st = autoctl.new_state()
            r = ev(hv(temperature=21.5, humidity=85.0), st)
            self.assertEqual(r["desired"]["heater"], 0)
            self.assertFalse(st["heater"]["dry"])
            ev(hv(temperature=19.5, humidity=85.0), st, NOON + 10)
            self.assertEqual(ev(hv(temperature=21.0, humidity=85.0, heater=100), st, NOON + 200)
                             ["desired"]["heater"], 0)

    def test_off_point_below_max(self):
        d = autoctl.new_device()
        out = {"source": {}, "laya": {}, "rules": []}
        trng, hrng = {"min": 20, "max": 22}, {"min": 60, "max": 70}       # 최저 + 3 = 23 > 최대 − 1 = 21
        on = autoctl._heater({}, d, True, 21.0, trng, True, False, None, NOON, out, 75.0, hrng)
        self.assertFalse(on)
        self.assertIn("히터: 온도 ≥ 최저 + 1 ℃(제습)", out["rules"])
        d2 = autoctl.new_device()
        out = {"source": {}, "laya": {}, "rules": []}
        self.assertFalse(autoctl._heater({}, d2, False, 20.0, trng, True, False, None, NOON, out, 75.0, hrng))

    def test_limits_first(self):
        r = ev(hv(temperature=28.5, humidity=90.0), autoctl.new_state())
        self.assertEqual(r["desired"]["heater"], 0)                           # 온도 상한
        st = autoctl.new_state()
        ev(hv(temperature=21.0, humidity=90.0), st)
        ev(hv(temperature=21.0, humidity=90.0, heater=100), st, NOON + 10)
        r = ev(hv(temperature=21.5, humidity=88.0, heater=100), st, NOON + 600)
        self.assertEqual((r["desired"]["heater"], r["source"]["heater"]), (0, "limit"))   # 연속 켬 10 분
        self.assertEqual(ev(hv(temperature=21.5, humidity=88.0), st, NOON + 700)["desired"]["heater"], 0)   # 쉼
        self.assertEqual(ev(hv(temperature=21.5, humidity=88.0), st, NOON + 790)["desired"]["heater"], 100)
        st = autoctl.new_state()
        st["heater"].update(want=False, reported=False, runs=[(NOON - 3000, NOON - 300)])
        self.assertEqual(ev(hv(temperature=21.0, humidity=90.0), st)["desired"]["heater"], 0)   # 시간당 45 분
        r = ev(hv(temperature=21.0, humidity=90.0), autoctl.new_state(), NOON, lay2(suspect="true", sc=0.9))
        self.assertEqual(r["desired"]["heater"], 0)                           # 데이터 이상

    def test_laya_off_skipped_while_dry(self):
        with Patch(laya, HEATER_ENABLED=True):
            st = autoctl.new_state()
            ev(hv(temperature=21.5, humidity=85.0), st)
            r = ev(hv(temperature=21.6, humidity=85.0, heater=100), st, NOON + 200,
                   lay2(t=NOON + 190, heater="off", hc=0.95))
            self.assertEqual((r["desired"]["heater"], r["source"]["heater"]), (100, "rules"))
            self.assertEqual(r["laya"]["heater"]["skipped"], "제습 데움 중")
            self.assertFalse(r["laya"]["heater"]["used"])
            r = ev(hv(temperature=21.6, humidity=76.0, heater=100), st, NOON + 220,
                   lay2(t=NOON + 215, heater="off", hc=0.95))
            self.assertEqual((r["desired"]["heater"], r["source"]["heater"]), (0, "laya"))   # 제습 끝 → Laya 답

    def test_view_shows_dry(self):
        st = autoctl.new_state()
        ev(hv(temperature=21.5, humidity=85.0), st)
        self.assertTrue(autoctl.device_view(st["heater"], NOON)["dry"])


class HeaterLoopTests(LoopTests):
    """tick(): 송신 본문 · 보고 끊김 끔 · 펄스 끄기 · 상태 조회 · 알림."""

    def setUp(self):
        super().setUp()
        self.extras = []
        self.values_at = None
        self._orig_latest = autoctl.laya.latest
        autoctl.laya.latest = lambda sn, now=None: (None, "없음")
        autoctl.bind(enabled=lambda: [("jetson-01", "CUBE001", {"crop_id": "fake", "auto_mode": True})],
                     snapshot=lambda sn: (self.values, self.status, self.values_at or time.time()),
                     send=self._send)

    def tearDown(self):
        autoctl.laya.latest = self._orig_latest
        super().tearDown()

    async def _send(self, iid, sn, body, extra):
        self.extras.append(extra)
        return await super()._send(iid, sn, body, extra)

    def test_tick_sends_heater_and_records_source(self):
        self.values = hv(temperature=19.0, fan1=0, led1=50)
        self.values_at = NOON

        async def go():
            await asyncio.gather(*autoctl.tick(NOON))
        self._run(go())
        self.assertEqual(self.sent[-1]["heater"], 100)
        self.assertIs(self.sent[-1]["humid"], False)
        self.assertEqual(self.extras[-1]["source"]["heater"], "rules")
        la = autoctl.view("CUBE001")["last_action"]
        self.assertEqual((la["sent"]["heater"], la["source"]["heater"]), (100, "rules"))
        self.assertIn("히터: 온도 낮음(최저 20 ℃)", la["rules"])
        v = autoctl.view("CUBE001")
        self.assertTrue(v["heater"]["want"])
        self.assertIsNone(v["heater"]["limit"])

    def test_stale_sends_off_once(self):
        self.values = hv(temperature=19.0, heater=100, humid=True, fan1=0, led1=50)
        self.values_at = NOON

        async def go():
            await asyncio.gather(*autoctl.tick(NOON))                         # 값 받음(켜짐 보고)
            n = len(self.sent)
            await asyncio.gather(*autoctl.tick(NOON + 40))                    # 40 초 끊김 → 끔 한 번
            await asyncio.gather(*autoctl.tick(NOON + 50))
            await asyncio.gather(*autoctl.tick(NOON + 60))
            return n
        n = self._run(go())
        off = self.sent[n:]
        self.assertEqual(off, [{"heater": 0, "humid": False}])
        self.assertEqual(self.extras[-1]["source"], {"heater": "limit", "humid": "limit"})
        self.assertIsNotNone(autoctl.view("CUBE001")["stale_off_at"])
        self.values_at = NOON + 70                                            # 다시 옴 → 끝
        self._run(self._tick_async(NOON + 70))
        self.assertIsNone(autoctl.view("CUBE001")["stale_off_at"])

    async def _tick_async(self, now):
        await asyncio.gather(*autoctl.tick(now))

    def test_stale_without_devices_sends_nothing(self):
        self.values = tele(temperature=19.0)
        self.values_at = NOON
        self._run(self._tick_async(NOON))
        n = len(self.sent)
        self._run(self._tick_async(NOON + 40))
        self.assertEqual(len(self.sent), n)

    def test_pulse_off_keeps_heater_want(self):
        self.values = hv(temperature=19.0, moisture_pct=30, fan1=0, led1=50)
        self.values_at = NOON
        old = autoctl.PUMP_PULSE_S
        autoctl.PUMP_PULSE_S = 0.05

        async def go():
            await asyncio.gather(*autoctl.tick(NOON))
            await asyncio.sleep(0.2)
        try:
            self._run(go())
        finally:
            autoctl.PUMP_PULSE_S = old
        self.assertTrue(self.sent[0]["pump"])
        self.assertEqual(self.sent[0]["heater"], 100)
        self.assertIs(self.sent[-1]["pump"], False)
        self.assertEqual(self.sent[-1]["heater"], 100)                        # 보고값(0)이 아니라 원하는 값

    def test_alerts_for_cap_and_stale_off(self):
        alerts.reset_for_tests()
        st = autoctl.state("CUBE001")
        ev(hv(temperature=19.0), st)
        ev(hv(temperature=28.5, heater=100), st, NOON + 30)
        alerts._check_auto("jetson-01", "CUBE001", NOON + 40)
        st["stale_off_at"] = NOON + 50
        alerts._check_auto("jetson-01", "CUBE001", NOON + 60)
        keys = sorted(r["key"] for r in alerts._items.values() if r["kind"] == "auto_control")
        self.assertEqual(keys, ["heater_cap", "stale_off"])
        alerts._check_auto("jetson-01", "CUBE001", NOON + 70)                 # 이어지는 동안 다시 만들지 않음
        self.assertEqual(len([r for r in alerts._items.values() if r["kind"] == "auto_control"]), 2)
        alerts.reset_for_tests()

    test_tick_sends_full_body_with_explicit_pump = None
    test_five_failures_pause_until_reenabled = None
    test_pump_pulse_turns_off = None


if __name__ == "__main__":
    unittest.main()
