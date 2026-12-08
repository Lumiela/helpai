# -*- coding: utf-8 -*-
"""
내 조작이 설명하는 온습도 불일치 시험 (0.9.34, 2026-12-09 운영 사고).

    cd api && python -m unittest -v tests.test_autoctl_suspect_air

12-08 23:53 ~ 23:55: 조명이 꺼진 뒤 온도가 1 시간에 4 ℃ 내려가고, 배기팬 0 ↔ 33 % 마다 습도가 70 → 56 % 로 흔들려
수집기 규칙 temp_humidity_mismatch 가 걸림 → Laya r6 데이터 이상(0.997) 3 분 연속 → 히터 · 가습 끔 + 플러그 전원 끔.
까닭이 이것뿐이고 최근 LAYA_SUSPECT_ACTUATED_MIN 안에 배기팬 · 가습 · 히터 보고값이 바뀌었으면 데이터 이상으로 보지 않는다.
"""
import unittest

from app import autoctl
from tests.test_autoctl import CAL_OK, NOON, PROF
from tests.test_autoctl_heater import Patch, hv, lay2

MISMATCH = ["temp_humidity_mismatch"]


def ev(values, st, now=NOON, ans=None):
    return autoctl.evaluate(PROF, values, CAL_OK, 1.0, st, now, False, ans, None if ans else "없음")


def sus(reasons, now):
    a = lay2(t=now - 10, suspect="true")
    a["suspect_reasons"] = reasons
    return a


COLD = dict(temperature=19.0, humidity=50.0)       # 온도 · 습도 둘 다 범위 아래 → 히터 · 가습 켜고 싶음


class NoteAirTests(unittest.TestCase):
    def test_first_sight_counts_as_moved(self):
        st = autoctl.new_state()
        autoctl.note_air(st, {"fan1": 0, "humid": False, "heater": 0}, 100.0)
        self.assertEqual(st["air_moved_at"], 100.0)

    def test_unchanged_keeps_time_changed_updates(self):
        st = autoctl.new_state()
        autoctl.note_air(st, {"fan1": 0, "humid": False, "heater": 0}, 100.0)
        autoctl.note_air(st, {"fan1": 0, "humid": False, "heater": 0}, 200.0)
        self.assertEqual(st["air_moved_at"], 100.0)
        for k, v in (("fan1", 33), ("humid", True), ("heater", 100)):
            with self.subTest(k):
                autoctl.note_air(st, {"fan1": 0, "humid": False, "heater": 0, k: v}, 300.0)
                self.assertEqual(st["air_moved_at"], 300.0)
                autoctl.note_air(st, {"fan1": 0, "humid": False, "heater": 0}, 400.0)   # 되돌림도 움직임
                self.assertEqual(st["air_moved_at"], 400.0)

    def test_self_explained_sets(self):
        st = {"air_moved_at": 1000.0}
        self.assertTrue(autoctl.suspect_self_explained(MISMATCH, st, 1000.0 + 119 * 60))
        self.assertFalse(autoctl.suspect_self_explained(MISMATCH, st, 1000.0 + 121 * 60))   # 창 밖
        self.assertFalse(autoctl.suspect_self_explained(["stale", "temp_humidity_mismatch"], st, 1060.0))
        self.assertFalse(autoctl.suspect_self_explained(["temp_flat"], st, 1060.0))
        self.assertFalse(autoctl.suspect_self_explained([], st, 1060.0))
        self.assertFalse(autoctl.suspect_self_explained(None, st, 1060.0))
        self.assertFalse(autoctl.suspect_self_explained(MISMATCH, {"air_moved_at": None}, 1060.0))
        with Patch(autoctl, LAYA_SUSPECT_ACTUATED_S=0.0):
            self.assertFalse(autoctl.suspect_self_explained(MISMATCH, st, 1060.0))

    def test_switch_listed(self):
        self.assertEqual(autoctl.laya_switches()["suspect_actuated_min"], 120)


class EvaluateTests(unittest.TestCase):
    def _moving(self):
        """팬 · 히터 · 가습이 방금 바뀐 큐브(12-08 밤과 같은 모양)."""
        st = autoctl.new_state()
        ev(hv(**COLD), st, NOON - 60)
        return st

    def test_mismatch_after_air_move_is_ignored(self):
        st = self._moving()
        now = NOON
        r = ev(hv(heater=100, humid=True, fan1=33, **COLD), st, now, sus(MISMATCH, now))
        self.assertFalse(r["laya"]["suspect"])
        self.assertEqual(r["laya"]["suspect_ignored"], {"reasons": MISMATCH, "air_moved_min_ago": 0})
        self.assertTrue(any(x.startswith("Laya: 데이터 이상 무시") for x in r["rules"]))
        self.assertFalse(any(x.startswith("Laya: 데이터 이상(") for x in r["rules"]))
        self.assertEqual((r["desired"]["heater"], r["desired"]["humid"]), (100, True))   # 히터 · 가습 이어서
        self.assertNotEqual(r["source"]["heater"], "limit")
        self.assertNotEqual(r["source"]["fan"], "laya-hold")

    def test_mismatch_with_air_still_for_long_is_suspect(self):
        st = autoctl.new_state()
        v = hv(fan1=33, **COLD)
        ev(v, st, NOON - 3 * 3600)                     # 3 시간 전부터 같은 값
        r = ev(v, st, NOON, sus(MISMATCH, NOON))
        self.assertTrue(r["laya"]["suspect"])
        self.assertNotIn("suspect_ignored", r["laya"])
        self.assertEqual((r["desired"]["heater"], r["desired"]["humid"]), (0, False))
        self.assertEqual(r["source"]["fan"], "laya-hold")

    def test_other_reasons_still_suspect(self):
        for reasons in (["stale", "temp_humidity_mismatch"], ["temp_spike"], [], None):
            with self.subTest(reasons):
                st = self._moving()
                r = ev(hv(heater=100, humid=True, fan1=33, **COLD), st, NOON, sus(reasons, NOON))
                self.assertTrue(r["laya"]["suspect"])
                self.assertNotIn("suspect_ignored", r["laya"])
                self.assertEqual((r["desired"]["heater"], r["desired"]["humid"]), (0, False))

    def test_switch_off_keeps_old_behaviour(self):
        with Patch(autoctl, LAYA_SUSPECT_ACTUATED_S=0.0):
            st = self._moving()
            r = ev(hv(heater=100, humid=True, fan1=33, **COLD), st, NOON, sus(MISMATCH, NOON))
            self.assertTrue(r["laya"]["suspect"])
            self.assertEqual((r["desired"]["heater"], r["desired"]["humid"]), (0, False))

    def test_restart_with_frozen_outputs_unblocks(self):
        """서버를 다시 시작한 직후(이력 없음)에는 움직인 것으로 본다 — 데이터 이상으로 꺼 둔 채 영영 못 풀리지 않게."""
        st = autoctl.new_state()
        r = ev(hv(fan1=33, **COLD), st, NOON, sus(MISMATCH, NOON))
        self.assertFalse(r["laya"]["suspect"])
        self.assertEqual(r["desired"]["heater"], 100)


if __name__ == "__main__":
    unittest.main()
