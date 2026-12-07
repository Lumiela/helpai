# -*- coding: utf-8 -*-
"""
히터 PWM 계단 시험 (0.9.30, helpai-decision docs/19 v1).

    cd api && python -m unittest -v tests.test_autoctl_pwm

  · 사례 파일 tests/data/heater_pwm_v1.json = helpai-decision configs/golden/heater_pwm_v1.json (Laya r6 정답 시험과 같은 파일).
    28 줄마다 방향(direction) · 기준 온도(sp · sp_mode) · 다음 duty(next_duty, 에너지 · 간격 한도 없을 때)를 본다.
  · 스위치 HEATER_PWM 은 모듈 상수를 시험마다 잠시 켠다(기본 0 = 0.9.29 — 나머지 시험 모두가 그 확인).
"""
import asyncio
import json
import os
import time
import unittest

from app import autoctl, crops, laya, main, registry
from tests.test_autoctl import CAL_OK, FAKE, NIGHT, NOON, tele
from tests.test_autoctl_heater import Patch, hv, lay2

GOLDEN = os.path.join(os.path.dirname(__file__), "data", "heater_pwm_v1.json")
with open(GOLDEN, encoding="utf-8") as _f:
    G = json.load(_f)

ROSE = dict(FAKE, name="장미 사례",
            temp_day={"min": 22, "max": 30, "target": 26}, temp_night={"min": 22, "max": 30, "target": 26},
            humidity_day={"min": 60, "max": 70}, humidity_night={"min": 60, "max": 70})
PROF = crops.validate("rose_g", ROSE)
TR = PROF["temp_day"]
PWM = dict(HEATER_PWM=True, TARGET_TEMP=True)


def ev(values, st, now=NOON, ans=None):
    return autoctl.evaluate(PROF, values, CAL_OK, 1.0, st, now, False, ans, None if ans else "없음")


def lay6(t=NOON - 10, heater="up", hc=0.95, choices=True, **kw):
    """질문 판 6(히터 4 선택지) Laya 답."""
    a = lay2(t=t, heater=heater, hc=hc, **kw)
    a["revision"] = "2026-12-08_r6"
    if choices:
        a["choices"] = {"heater_action": ["down", "hold", "off", "up"]}
    return a


def case_values(c):
    v = tele(temperature=c["T"], humidity=c["humidity"], fan1=33)
    if c["duty"] is not None:
        v["heater"] = c["duty"]
    if c.get("door_open"):
        v["door_open"] = True
    return v


class GoldenTests(unittest.TestCase):
    """사례 28 줄 — 방향 규칙 함수와 판정 전체(evaluate) 둘 다."""

    def test_profile_matches_golden(self):
        self.assertEqual(G["spec"], "docs/19 v1")
        self.assertEqual(len(G["cases"]), 28)
        self.assertEqual([TR["min"], TR["max"]], G["profile"]["temp"])
        self.assertEqual(TR["target"], G["profile"]["temp_target"])
        self.assertEqual(autoctl.HEATER_TEMP_CAP, G["profile"]["cap"])

    def test_direction_sp_next_duty_functions(self):
        for c in G["cases"]:
            with self.subTest(c["name"]):
                sp, mode = autoctl.heater_sp(TR, c["dry"], c["target_on"])
                self.assertEqual((sp, mode), (c["sp"], c["sp_mode"]))
                d = autoctl.heater_direction(c["duty"], c["T"], c["d10"], sp,
                                             unsafe=bool(c.get("suspect") or c.get("door_open")),
                                             night_off=bool(c.get("night_disabled")))
                self.assertEqual(d, c["direction"])
                self.assertEqual(autoctl.next_duty(c["duty"], d), c["next_duty"])

    def test_evaluate_each_case(self):
        for c in G["cases"]:
            with self.subTest(c["name"]):
                now = NIGHT if c.get("night_disabled") else NOON
                st = autoctl.new_state()
                if c["T"] is not None and c["d10"] is not None:
                    st["temp_hist"] = [(now - 600, round(c["T"] - c["d10"], 2))]
                st["heater"]["dry"] = c["dry"]
                ans = lay2(t=now - 10, suspect="true") if c.get("suspect") else None
                with Patch(autoctl, HEATER_PWM=True, TARGET_TEMP=c["target_on"],
                           HEATER_NIGHT=not c.get("night_disabled")):
                    r = ev(case_values(c), st, now, ans)
                if c["next_duty"] is None:
                    self.assertNotIn("heater", r["desired"])
                    continue
                self.assertEqual(r["desired"]["heater"], c["next_duty"])
                h = st["heater"]
                self.assertEqual((h["sp"], h["sp_mode"]), (c["sp"], c["sp_mode"]))
                self.assertEqual(h["dir"], c["direction"])
                if c["T"] is not None:                        # d10 null 사례는 기록 없음 → None(규칙은 0)
                    self.assertEqual(h["d10"], c["d10"])


class FunctionTests(unittest.TestCase):
    def test_energy_cap_and_config(self):
        self.assertEqual(autoctl.pwm_energy_cap(), 70)
        with Patch(autoctl, HEATER_HOUR_MAX_S=3000):
            self.assertEqual(autoctl.pwm_energy_cap(), 80)
        self.assertEqual((autoctl.HEATER_PWM_STEP, autoctl.HEATER_PWM_START, autoctl.HEATER_PWM_MIN,
                          autoctl.HEATER_PWM_MAX, autoctl.HEATER_PWM_STEP_S, autoctl.HEATER_PWM_HIGH_PCT,
                          autoctl.HEATER_RUN_MAX_S, autoctl.HEATER_HOUR_MAX_S), (10, 50, 20, 100, 120, 80, 600, 2700))

    def test_next_duty_max_and_min(self):
        with Patch(autoctl, HEATER_PWM_MAX=75):
            self.assertEqual(autoctl.next_duty(70, "up"), 75)
            self.assertEqual(autoctl.next_duty(75, "up"), 75)
            self.assertEqual(autoctl.next_duty(0, "up"), 50)
        self.assertEqual(autoctl.next_duty(30, "down"), 20)
        self.assertEqual(autoctl.next_duty(25, "down"), 0)
        self.assertEqual(autoctl.next_duty(0, "down"), 0)
        self.assertEqual(autoctl.next_duty(60, "hold"), 60)

    def test_temp_change_10m(self):
        st = autoctl.new_state()
        self.assertIsNone(autoctl.temp_change_10m(st, 23.0, NOON))
        st["temp_hist"] = [(NOON - 900, 21.0), (NOON - 610, 22.4), (NOON - 300, 22.9)]
        self.assertEqual(autoctl.temp_change_10m(st, 23.0, NOON), 0.6)
        st["temp_hist"] = [(NOON - 900, 21.0), (NOON - 300, 22.9)]           # 10 분 ± 2 분 안 기록 없음
        self.assertIsNone(autoctl.temp_change_10m(st, 23.0, NOON))
        self.assertIsNone(autoctl.temp_change_10m(st, None, NOON))

    def test_boundary_rounding(self):
        # 부동소수 경계: 26.0 - 0.3 = 25.7 이 25.699999… 로 계산돼도 hold
        self.assertEqual(autoctl.heater_direction(50, 25.4, 0.3, 26.0), "hold")
        self.assertEqual(autoctl.heater_direction(50, 26.1, 0.2, 26.0), "hold")
        self.assertEqual(autoctl.heater_direction(50, 26.1, 0.21, 26.0), "down")
        self.assertEqual(autoctl.heater_direction(0, 26.9, 0.0, 26.0), "hold")
        self.assertEqual(autoctl.heater_direction(10, 27.0, -5.0, 26.0), "off")    # sp + 1 은 예측 아닌 지금 온도


class LimitTests(unittest.TestCase):
    """§3 코드 쪽 한도(정답에 없음)."""

    def test_step_interval_and_cold_start(self):
        with Patch(autoctl, **PWM):
            st = autoctl.new_state()
            r = ev(hv(temperature=21.0), st)
            self.assertEqual(r["desired"]["heater"], 50)                         # 0 → 처음 50 %
            self.assertEqual(r["source"]["heater"], "rules")
            self.assertTrue(any(x.startswith("히터: 올림 0 → 50 %") for x in r["rules"]))
            r = ev(hv(temperature=21.0, heater=50), st, NOON + 60)
            self.assertEqual(r["desired"]["heater"], 50)                         # 칸 사이 120 초
            self.assertTrue(st["heater"]["limit"].startswith("칸 사이 120초"))
            r = ev(hv(temperature=21.0, heater=50), st, NOON + 125)
            self.assertEqual(r["desired"]["heater"], 60)
            self.assertIsNone(st["heater"]["limit"])

    def test_off_skips_step_interval_but_respects_min_hold(self):
        with Patch(autoctl, **PWM):
            st = autoctl.new_state()
            ev(hv(temperature=21.0), st)                                         # 0 → 50
            r = ev(hv(temperature=27.5, heater=50), st, NOON + 60)                # ≥ sp + 1 → 끔, 3 분 안
            self.assertEqual(r["desired"]["heater"], 50)
            self.assertTrue(st["heater"]["limit"].startswith("켬 · 끔 뒤 최소 유지"))
            r = ev(hv(temperature=27.5, heater=50), st, NOON + 185)
            self.assertEqual(r["desired"]["heater"], 0)
            st2 = autoctl.new_state()
            ev(hv(temperature=25.0, heater=60), st2)                             # 보고 60 에서 시작
            st2["heater"]["duty_at"] = NOON                                      # 방금 칸을 바꾼 것처럼
            r = ev(hv(temperature=27.2, heater=60), st2, NOON + 30)
            self.assertEqual(r["desired"]["heater"], 0)                          # 끔은 칸 사이 간격 예외

    def test_safety_turns_off_immediately(self):
        with Patch(autoctl, **PWM):
            for kw, ans, lim in ((dict(door_open=True), None, "문 열림"),
                                 ({}, lay2(suspect="true"), "Laya 데이터 이상"),
                                 (dict(temperature=None), None, "온도를 믿을 수 없음")):
                st = autoctl.new_state()
                ev(hv(temperature=21.0), st)                                     # 0 → 50 (최소 유지 시작)
                v = hv(temperature=21.0, heater=50)
                v.update(kw)
                r = ev(v, st, NOON + 20, ans)
                self.assertEqual(r["desired"]["heater"], 0, lim)
                self.assertEqual(st["heater"]["limit"], lim)

    def test_energy_limit_caps_at_70_never_off(self):
        with Patch(autoctl, **PWM):
            st = autoctl.new_state()
            ev(hv(temperature=26.0, heater=90), st)                              # 보고 90 · 유지 구간
            st["heater"]["segs"] = [(NOON - 3500, NOON, 100)]                    # 지난 60 분 에너지 ≈ 3500 초
            r = ev(hv(temperature=26.0, heater=90), st, NOON + 60)
            self.assertEqual(r["desired"]["heater"], 70)                         # 바로 70 % (끄지 않음)
            self.assertEqual(r["source"]["heater"], "limit")
            self.assertIn("지난 60분 에너지", st["heater"]["limit"])
            r = ev(hv(temperature=21.0, heater=70), st, NOON + 300)              # 차가워도 70 % 위로 안 감
            self.assertEqual(r["desired"]["heater"], 70)
            self.assertIn("70 % 이하", st["heater"]["limit"])
            self.assertGreaterEqual(st["heater"]["energy_s"], 2700)
            st["heater"]["segs"] = []                                             # 한도 풀림
            st["heater"]["duty_since"] = NOON + 300
            r = ev(hv(temperature=21.0, heater=70), st, NOON + 500)
            self.assertEqual(r["desired"]["heater"], 80)

    def test_energy_limit_allows_raise_up_to_cap(self):
        with Patch(autoctl, **PWM):
            st = autoctl.new_state()
            ev(hv(temperature=26.0, heater=60), st)                              # 유지
            st["heater"]["segs"] = [(NOON - 3500, NOON, 100)]
            r = ev(hv(temperature=21.0, heater=60), st, NOON + 10)
            self.assertEqual(r["desired"]["heater"], 70)                         # 한도 안에서는 70 % 까지 올림
            r = ev(hv(temperature=21.0, heater=70), st, NOON + 200)
            self.assertEqual(r["desired"]["heater"], 70)

    def test_energy_accounting(self):
        d = autoctl.new_device()
        autoctl._set_duty(d, 50, NOON - 1200)
        autoctl._set_duty(d, 100, NOON - 600)
        self.assertAlmostEqual(autoctl._energy_s(d, NOON), 0.5 * 600 + 1.0 * 600)
        autoctl._set_duty(d, 0, NOON)
        self.assertFalse(d["want"])
        self.assertAlmostEqual(autoctl._energy_s(d, NOON + 2500), 0.5 * 500 + 1.0 * 600)   # 50 % 구간은 500 초만 창 안
        self.assertAlmostEqual(autoctl._energy_s(d, NOON + 3000), 1.0 * 600)               # 50 % 구간은 창 밖

    def test_high_duty_steps_down_after_10_min(self):
        with Patch(autoctl, **PWM):
            st = autoctl.new_state()
            ev(hv(temperature=20.0, heater=100), st)                             # 보고 100 · 차가움
            r = ev(hv(temperature=20.0, heater=100), st, NOON + 590)
            self.assertEqual(r["desired"]["heater"], 100)
            r = ev(hv(temperature=20.0, heater=100), st, NOON + 600)
            self.assertEqual(r["desired"]["heater"], 90)                         # 쉼 대신 한 칸 내림
            self.assertEqual(r["source"]["heater"], "limit")
            r = ev(hv(temperature=20.0, heater=90), st, NOON + 610)
            self.assertEqual(r["desired"]["heater"], 90)                         # 10 분을 다시 셈 · 칸 사이 120 초
            r = ev(hv(temperature=20.0, heater=90), st, NOON + 730)
            self.assertEqual(r["desired"]["heater"], 100)                        # 규칙 올림은 그대로

    def test_cap_hysteresis(self):
        with Patch(autoctl, **PWM):
            st = autoctl.new_state()
            r = ev(hv(temperature=28.0, heater=40), st)
            self.assertEqual(r["desired"]["heater"], 0)
            self.assertTrue(st["heater"]["cap"])
            r = ev(hv(temperature=25.2, heater=0), st, NOON + 600)
            self.assertEqual(r["desired"]["heater"], 0)                          # 25 ℃ 아래로 내려와야 다시
            self.assertTrue(st["heater"]["limit"].startswith("온도 상한"))
            self.assertEqual(st["heater"]["dir"], "hold")
            r = ev(hv(temperature=24.9, heater=0), st, NOON + 700)
            self.assertFalse(st["heater"]["cap"])
            self.assertEqual(r["desired"]["heater"], 50)

    def test_device_turned_itself_off_rests(self):
        with Patch(autoctl, **PWM):
            st = autoctl.new_state()
            ev(hv(temperature=21.0, heater=50), st)                              # 켜진 것을 봄
            r = ev(hv(temperature=21.0, heater=0), st, NOON + 30)                # 펌웨어가 끔
            self.assertEqual(r["desired"]["heater"], 0)
            self.assertEqual(r["source"]["heater"], "limit")
            r = ev(hv(temperature=21.0, heater=0), st, NOON + 100)
            self.assertEqual(r["desired"]["heater"], 0)
            self.assertTrue(st["heater"]["limit"].startswith("쉼 중"))
            r = ev(hv(temperature=21.0, heater=0), st, NOON + 400)
            self.assertEqual(r["desired"]["heater"], 50)

    def test_report_mismatch_alert(self):
        with Patch(autoctl, **PWM):
            st = autoctl.new_state()
            ev(hv(temperature=21.0), st)                                         # 0 → 50
            r = ev(hv(temperature=25.8, heater=100), st, NOON + 30)
            self.assertFalse(any("docs/19 F1" in a for a in r["alerts"]))      # 칸 사이 간격 안은 기다림
            r = ev(hv(temperature=25.8, heater=100), st, NOON + 130)
            self.assertTrue(any("docs/19 F1" in a for a in r["alerts"]))
            self.assertEqual(st["heater"]["report_mismatch"], {"sent": 50, "reported": 100})


class LayaPwmTests(unittest.TestCase):
    def test_v6_direction_used_once_per_answer(self):
        with Patch(autoctl, **PWM), Patch(laya, HEATER_ENABLED=True):
            st = autoctl.new_state()
            ev(hv(temperature=25.8, heater=50), st)                              # 규칙: 유지
            st["heater"]["duty_at"] = 0.0
            a = lay6(t=NOON + 50, heater="up")
            r = ev(hv(temperature=25.8, heater=50), st, NOON + 60, a)
            self.assertEqual(r["desired"]["heater"], 60)
            self.assertEqual(r["source"]["heater"], "laya")
            self.assertTrue(r["laya"]["heater"]["used"])
            self.assertTrue(any("Laya 올림" in x for x in r["rules"]))
            r = ev(hv(temperature=25.8, heater=60), st, NOON + 200, a)          # 같은 답 → 다시 올리지 않음
            self.assertEqual(r["desired"]["heater"], 60)
            r = ev(hv(temperature=25.8, heater=60), st, NOON + 330, lay6(t=NOON + 320, heater="down"))
            self.assertEqual(r["desired"]["heater"], 50)

    def test_low_confidence_falls_back_to_rule(self):
        with Patch(autoctl, **PWM), Patch(laya, HEATER_ENABLED=True):
            st = autoctl.new_state()
            r = ev(hv(temperature=25.8, heater=50), st, NOON, lay6(heater="up", hc=0.85))   # 올림 문턱 0.9
            self.assertEqual(r["desired"]["heater"], 50)
            self.assertEqual(r["source"]["heater"], "rules")
            self.assertFalse(r["laya"]["heater"]["used"])
            st = autoctl.new_state()
            r = ev(hv(temperature=26.6, heater=50), st, NOON, lay6(heater="hold", hc=0.8))   # 유지 문턱 0.75
            self.assertEqual(r["desired"]["heater"], 50)
            self.assertEqual(r["source"]["heater"], "laya")

    def test_r5_answer_not_used_with_pwm(self):
        with Patch(autoctl, **PWM), Patch(laya, HEATER_ENABLED=True):
            for ans in ("on", "off", "hold"):
                st = autoctl.new_state()
                r = ev(hv(temperature=25.8, heater=50), st, NOON, lay2(heater=ans))
                self.assertEqual(r["desired"]["heater"], 50, ans)              # 규칙(유지)
                self.assertEqual(r["source"]["heater"], "rules")
                self.assertFalse(r["laya"]["heater"]["used"])
                self.assertIn("3 선택지", r["laya"]["heater"]["skipped"])

    def test_v6_by_questions_version_and_switch_off(self):
        a = lay6(heater="up", choices=False)
        a["questions_version"] = 6
        with Patch(autoctl, **PWM), Patch(laya, HEATER_ENABLED=True):
            r = ev(hv(temperature=25.8, heater=50), autoctl.new_state(), NOON, a)
            self.assertEqual(r["desired"]["heater"], 60)
        with Patch(autoctl, **PWM), Patch(laya, HEATER_ENABLED=False):
            r = ev(hv(temperature=25.8, heater=50), autoctl.new_state(), NOON, lay6(heater="up"))
            self.assertEqual(r["desired"]["heater"], 50)                         # 꺼 두면 보여 주기만
            self.assertFalse(r["laya"]["heater"]["used"])
            self.assertTrue(r["laya"]["heater"]["v6"])

    def test_target_and_dry_do_not_skip_v6(self):
        with Patch(autoctl, **PWM), Patch(laya, HEATER_ENABLED=True):
            st = autoctl.new_state()
            st["heater"]["dry"] = True
            r = ev(hv(temperature=26.6, humidity=69.0, heater=50), st, NOON, lay6(heater="off", hc=0.9))
            self.assertEqual(r["desired"]["heater"], 0)                          # 범위 안 · 제습 중이어도 r6 답
            self.assertNotIn("skipped", r["laya"]["heater"])

    def test_reader_keeps_choices(self):
        import shutil
        import tempfile
        from datetime import datetime, timezone
        d = tempfile.mkdtemp(prefix="laya-pwm-")
        try:
            now = NOON
            path = os.path.join(d, "shadow-%s.jsonl" % laya._kst_day(now))
            m = {"revision": "r6", "mismatch": [], "top": {"heater_action": "down"},
                 "confidence": {"heater_action": 0.93},
                 "calibrated": {"heater_action": {"off": 0.01, "down": 0.93, "hold": 0.05, "up": 0.01}}}
            rec = {"t": datetime.fromtimestamp(now - 5, timezone.utc).isoformat(timespec="seconds"),
                   "sn": "CUBE001", "model": m}
            with open(path, "w", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
            ans, why = laya.Reader(d).latest("CUBE001", now)
            self.assertIsNone(why)
            self.assertEqual(ans["choices"]["heater_action"], ["down", "hold", "off", "up"])
            self.assertTrue(autoctl._laya_v6(ans))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class CompatTests(unittest.TestCase):
    """HEATER_PWM=0 = 0.9.29 (켬 100 · 끔 0). 판단은 그대로, /auto 에 보여 주는 값만 더함."""

    def test_default_off_without_env(self):
        import subprocess
        import sys
        env = {k: v for k, v in os.environ.items() if not k.startswith("HEATER_PWM")}
        code = "from app import autoctl as a; print(a.HEATER_PWM)"
        out = subprocess.run([sys.executable, "-c", code], cwd=os.path.join(os.path.dirname(__file__), ".."),
                             env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip().splitlines()[-1], "False", out.stderr[-500:])

    def test_pwm_off_is_on_off_and_shows_sp(self):
        self.assertFalse(autoctl.HEATER_PWM)
        with Patch(autoctl, TARGET_TEMP=True):
            st = autoctl.new_state()
            r = ev(hv(temperature=21.0), st)                                     # 켬 = 100 (0.9.29)
            self.assertEqual(r["desired"]["heater"], 100)
            r = ev(hv(temperature=25.5, heater=100), st, NOON + 300)             # 25 < 목표 26 → 유지(켜짐)
            self.assertEqual(r["desired"]["heater"], 100)
            r = ev(hv(temperature=26.0, heater=100), st, NOON + 310)             # ≥ 목표 → 끔
            self.assertEqual(r["desired"]["heater"], 0)
            self.assertEqual((st["heater"]["sp"], st["heater"]["sp_mode"]), (26.0, "target"))
            self.assertIsNone(st["heater"]["dir"])
            v = autoctl.heater_view(st["heater"], NOON + 310)
            self.assertEqual((v["pwm"], v["duty"]), (False, 0))
            self.assertEqual(v["energy_s"], 310)

    def test_sweep_never_intermediate_duty(self):
        st = autoctl.new_state()
        rep = 0
        for i, t in enumerate([19.0, 19.5, 20.2, 20.8, 21.2, 21.6, 20.5, 19.8, 22.0, 30.0, 24.0]):
            r = ev(hv(temperature=t, heater=rep), st, NOON + i * 200)
            rep = r["desired"]["heater"]
            self.assertIn(rep, (0, 100))


class PwmLoopTests(unittest.TestCase):
    """tick(): PWM duty 송신 · 보고 duty 다름 재전송 간격 · 보고 끊김 끔 · 상태 조회 (LoopTests 와 같은 가짜 송신)."""

    def setUp(self):
        crops.set_table({"fake": FAKE, "rose_g": ROSE})
        autoctl._states.clear()
        autoctl._locks.clear()
        self.sent = []
        self.status = dict(CAL_OK)
        self.values_at = None
        self._orig_latest = autoctl.laya.latest
        autoctl.laya.latest = lambda sn, now=None: (None, "없음")
        autoctl.bind(enabled=lambda: [("jetson-01", "CUBE001", {"crop_id": "rose_g", "auto_mode": True})],
                     snapshot=lambda sn: (self.values, self.status, self.values_at or time.time()),
                     send=self._send)

    def tearDown(self):
        autoctl.laya.latest = self._orig_latest
        crops.load()
        autoctl._states.clear()
        autoctl.bind(enabled=registry.auto_cubes, snapshot=main._auto_snapshot, send=main._auto_send)

    async def _send(self, iid, sn, body, extra):
        self.sent.append(dict(body))
        return "ok"

    def _run(self, coro):
        return asyncio.run(coro)

    def _ticks(self, *times):
        async def go():
            for t in times:
                self.values_at = t
                await asyncio.gather(*autoctl.tick(t))
        self._run(go())

    def test_sends_duty_and_view(self):
        with Patch(autoctl, **PWM):
            self.values = hv(temperature=21.0, fan1=0, led1=50)
            self._ticks(NOON)
            self.assertEqual(self.sent[-1]["heater"], 50)
            v = autoctl.view("CUBE001")["heater"]
            self.assertEqual((v["pwm"], v["duty"], v["sp"], v["sp_mode"], v["dir"]), (True, 50, 26.0, "target", "up"))
            self.assertIn("energy_s", v)
            self.assertIn("d10", v)
            self.assertEqual(autoctl.view("CUBE001")["last_action"]["source"]["heater"], "rules")

    def test_mismatched_report_resent_once_per_step_interval(self):
        with Patch(autoctl, **PWM):
            st = autoctl.state("CUBE001")
            self.values = hv(temperature=21.0, heater=0, fan1=0, led1=50)
            self._ticks(NOON)                                                    # 50 보냄
            n = len(self.sent)
            self.values = hv(temperature=25.8, heater=100, fan1=0, led1=50)      # 펌웨어가 100 으로 보고(F1)
            self._ticks(NOON + 20, NOON + 40, NOON + 60, NOON + 100)
            self.assertEqual(len(self.sent), n)                                  # 120 초 안 다시 안 보냄
            self._ticks(NOON + 125)
            self.assertEqual(len(self.sent), n + 1)
            self.assertEqual(self.sent[-1]["heater"], 50)
            self.assertEqual(st["heater"]["report_mismatch"], {"sent": 50, "reported": 100})

    def test_stale_off_zeroes_duty(self):
        with Patch(autoctl, **PWM):
            self.values = hv(temperature=21.0, heater=60, fan1=0, led1=50)
            self._ticks(NOON)
            st = autoctl.state("CUBE001")
            self.assertEqual(autoctl._heater_out(st["heater"]), 70)              # 60 → 70 (첫 판정은 간격 없음)
            n = len(self.sent)

            async def go():
                await asyncio.gather(*autoctl.tick(NOON + 40))                   # 40 초 끊김
            self._run(go())
            self.assertEqual(self.sent[n:], [{"heater": 0}])   # 가습은 꺼져 있어 안 보냄
            self.assertEqual(st["heater"]["duty"], 0)


if __name__ == "__main__":
    unittest.main()
