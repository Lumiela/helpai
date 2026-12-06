# -*- coding: utf-8 -*-
"""scripts/hw_switch_gate.py — 히터 Laya 전환 관문 (docs/13 §6)."""
import importlib.util
import os
import unittest
from datetime import datetime, timedelta, timezone

_p = os.path.join(os.path.dirname(__file__), "..", "scripts", "hw_switch_gate.py")
_spec = importlib.util.spec_from_file_location("hw_switch_gate", _p)
g = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(g)

KST = timezone(timedelta(hours=9))
T0 = datetime(2026, 12, 7, 14, 0, tzinfo=KST)
FIVE = {"fan_action": "hold", "light_action": "hold", "irrigate_now": "false", "plant_stress": "none",
        "data_suspect": "false"}


def row(k, heater_on, rule="hold", laya=None, *, temp=22.0, humid_on=False, suspect=False, conf=0.99, lat=1500.0,
        sent=None, src=None, rules=None, paused=None, fv=6, rev="2026-12-04_r5", age=4.0):
    t = T0 + timedelta(minutes=k)
    top = dict(FIVE, heater_action=laya or rule, humidifier_action="hold")
    if suspect:
        top["data_suspect"] = "true"
    base = dict(FIVE, heater_action=rule, humidifier_action="hold")
    a = {"enabled": True, "paused": paused}
    if sent is not None:
        a["last_action"] = {"t": t.timestamp() - 5, "sent": sent, "source": src or {}, "rules": rules or [],
                            "result": "ok"}
    return {"t": t.astimezone(timezone.utc).isoformat(), "feature_version": fv,
            "snapshot": {"temperature": temp, "heater_on": heater_on, "humidifier_on": humid_on,
                         "max_data_age_s": age},
            "state": {"heater": "on" if heater_on else "off", "humidifier": "off"},
            "baseline": base, "autoctl": a,
            "model": {"revision": rev, "mismatch": [], "latency_ms": lat, "top": top,
                      "confidence": {q: conf for q in top}}}


def cycling(n_cycles=11, **kw):
    """켬 5 분 · 끔 5 분 반복 — 전환 2 × n_cycles − 1. 켬 직전 분은 규칙 on, 켜진 마지막 분은 규칙 off."""
    rows, k = [], 0
    for _ in range(n_cycles):
        for i in range(5):
            rows.append(row(k, False, "on" if i == 4 else "hold", sent={"fan1": 0, "heater": 0}
                            if i == 0 else None, src={"heater": "rules"}, **kw))
            k += 1
        for i in range(5):
            rows.append(row(k, True, "off" if i == 4 else "hold", sent={"fan1": 0, "heater": 100}
                            if i == 0 else None, src={"heater": "rules"}, **kw))
            k += 1
    return rows


def plug(k, w, event="state", **kw):
    d = {"t": (T0 + timedelta(minutes=k)).isoformat(), "event": event, "cube": "CUBE001"}
    if event == "state":
        d["apower"] = w
    d.update(kw)
    return d


def crit(rep, name):
    return next(c for c in rep["criteria"] if c["기준"].startswith(name))


class Gate(unittest.TestCase):
    def test_pass(self):
        rows = cycling()
        pl = [plug(k, 85.0 if (k // 10) % 2 else 63.0) for k in range(110)] + [plug(3, 127.0)]
        rep = g.evaluate(rows, pl)
        self.assertTrue(rep["heater_pass"], g.markdown(rep))
        self.assertTrue(rep["verdict"].startswith("히터 Laya 전환: 통과"))
        self.assertEqual(crit(rep, "히터 켬 · 끔 전환")["값"], 21)
        self.assertEqual(rep["heater"]["on_off_rows"], 11)
        self.assertEqual(rep["heater"]["over_threshold"], {"on": "11 / 11", "off": "11 / 11"})
        self.assertEqual(crit(rep, "플러그 지속")["값"], 85.0)        # 순간 127 W 는 지속이 아님
        self.assertIn("가습: 기록 유지 (데이터 부족", rep["humid_verdict"])
        self.assertEqual(rep["since"], "2026-12-07 13:59")             # 첫 히터 명령 (last_action.t = 13:59:55)

    def test_low_confidence_is_reported_not_failing(self):
        rows = cycling(conf=0.56)                                       # 경계 0.25 ℃ 안의 실제 확신
        rep = g.evaluate(rows, [plug(k, 63.0) for k in range(110)])
        self.assertEqual(rep["heater"]["over_threshold"], {"on": "0 / 11", "off": "0 / 11"})
        self.assertIsNone(crit(rep, "참고")["통과"])
        self.assertTrue(rep["heater_pass"])

    def test_on_off_row_mismatch_fails(self):
        rows = cycling()
        rows[9]["model"]["top"]["heater_action"] = "hold"              # 켜짐 · 규칙 off · Laya hold
        rep = g.evaluate(rows, [])
        self.assertFalse(rep["heater_pass"])
        self.assertEqual(crit(rep, "'켜짐에서 끔'")["값"], 1)
        self.assertIn("'켜짐에서 끔' 줄 불일치", rep["verdict"])

    def test_too_few_switches_and_hot(self):
        rows = cycling(3)
        rows[4]["snapshot"]["temperature"] = 28.2
        rep = g.evaluate(rows, [plug(0, 63.0), plug(10, 63.0)])
        self.assertFalse(rep["heater_pass"])
        self.assertFalse(crit(rep, "히터 켬 · 끔 전환")["통과"])
        self.assertFalse(crit(rep, "최고 온도")["통과"])

    def test_suspect_false_alarm_auto_off_pause_latency(self):
        rows = cycling()
        for r in rows[20:23]:
            r["model"]["top"]["data_suspect"] = "true"
        rows[40]["autoctl"]["paused"] = {"reason": "ack 실패"}
        for r in rows[:30]:
            r["model"]["latency_ms"] = 3500.0
        pl = [plug(k, 63.0) for k in range(110)] + [plug(22, None, "auto_off", reason="data_suspect")]
        rep = g.evaluate(rows, pl)
        self.assertEqual(crit(rep, "data_suspect 헛경보")["값"], 3)
        self.assertEqual(crit(rep, "plug-agent 자동 차단")["값"], 1)
        self.assertEqual(crit(rep, "자동 제어 일시 정지")["값"], 1)
        self.assertFalse(crit(rep, "Laya 지연")["통과"])
        self.assertFalse(rep["heater_pass"])

    def test_sustained_watts_fail(self):
        rows = cycling()
        pl = [plug(k, 150.0 if 30 <= k <= 40 else 63.0) for k in range(110)]
        rep = g.evaluate(rows, pl)
        self.assertEqual(crit(rep, "플러그 지속")["값"], 150.0)
        self.assertFalse(rep["heater_pass"])

    def test_limit_commands_listed_not_failing(self):
        rows = cycling()
        rows[15]["autoctl"]["last_action"] = {"t": 1, "sent": {"heater": 0}, "source": {"heater": "limit"},
                                              "rules": ["히터: 연속 10 분 한도"]}
        rep = g.evaluate(rows, [plug(k, 63.0) for k in range(110)])
        self.assertTrue(rep["heater_pass"])
        self.assertEqual(len(rep["autoctl"]["limit_commands"]), 1)
        self.assertIn("강제 한도 1 건", rep["verdict"])

    def test_old_version_rows_not_counted(self):
        rows = cycling(fv=4, rev="2026-11-30_r3-op17")
        rep = g.evaluate(rows, [])
        self.assertEqual(rep["rows"]["usable_r5_fv6"], 0)
        self.assertFalse(crit(rep, "자료")["통과"])
        self.assertFalse(rep["heater_pass"])

    def test_no_rule_control_yet(self):
        rows = [row(k, False) for k in range(10)]
        rep = g.evaluate(rows, [])
        self.assertIn("판정 불가", rep["verdict"])

    def test_humid_enough_data_still_record_only(self):
        rows = cycling()
        for i, r in enumerate(rows):
            r["snapshot"]["humidifier_on"] = (i // 5) % 2 == 0
        rep = g.evaluate(rows, [plug(k, 63.0) for k in range(110)])
        self.assertIn("가습: 기록 유지 (이번 범위 밖", rep["humid_verdict"])

    def test_switches_and_p95(self):
        self.assertEqual(g.switches([(0, False), (1, True), (2, True), (3, False)]), 2)
        self.assertEqual(g.p95(list(range(1, 101))), 95)
        self.assertIsNone(g.p95([]))


if __name__ == "__main__":
    unittest.main()
