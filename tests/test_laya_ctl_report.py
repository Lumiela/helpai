# -*- coding: utf-8 -*-
"""scripts/laya_ctl_report.py — 수집기 기록으로 Laya 자율제어 정리 (2026-12-01)."""
import importlib.util
import os
import unittest

_p = os.path.join(os.path.dirname(__file__), "..", "scripts", "laya_ctl_report.py")
_spec = importlib.util.spec_from_file_location("laya_ctl_report", _p)
rep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rep)


def row(minute, *, suspect=False, age=1.0, error=None, action=None, fan_conf=0.98, auto=True):
    t = "2026-12-01T06:%02d:00+00:00" % minute          # 15:mm KST
    top = {"fan_action": "hold", "light_action": "hold", "irrigate_now": "false",
           "data_suspect": "true" if suspect else "false"}
    conf = {"fan_action": fan_conf, "light_action": 0.99, "irrigate_now": 0.99, "data_suspect": 0.99}
    model = {"error": error} if error else {"top": top, "confidence": conf, "latency_ms": 800.0, "mismatch": []}
    a = {"enabled": auto}
    if action:
        a["last_action"] = action
    return {"t": t, "sn": "CUBE001", "model": model, "autoctl": a, "baseline": dict(top),
            "snapshot": {"max_data_age_s": age, "fan_pct": 0}}


def act(ts, fan, src="laya"):
    return {"t": ts, "sent": {"fan1": fan, "led1": 100, "pump": False}, "result": "ok",
            "source": {"fan": src, "led": "laya", "pump": "laya"}, "rules": ["x"]}


class LayaCtlReportTest(unittest.TestCase):
    def test_actions_dedup_and_fan_changes(self):
        a1, a2, a3 = act(1796107000.0, 33), act(1796107120.0, 0, "rules"), act(1796107240.0, 33)
        rows = [row(0, action=a1), row(1, action=a1), row(2, action=a2), row(3, action=a3)]
        s = rep.analyze(rows)["summary"]
        self.assertEqual(s["actions"], 3)                 # 같은 last_action 은 한 번만
        self.assertEqual(s["fan_changes"], 2)
        self.assertEqual(s["source_fan_laya"], 2)
        self.assertEqual(s["source_fan_rules"], 1)

    def test_laya_none_and_threshold(self):
        rows = [row(0, error="URLError"), row(1, fan_conf=0.55), row(2)]
        s = rep.analyze(rows)["summary"]
        self.assertEqual(s["laya_none"], 1)
        self.assertEqual(s["laya_decides_minutes"]["fan"], 1)   # 0.55 는 규칙
        self.assertEqual(s["laya_decides_minutes"]["led"], 2)

    def test_suspect_runs_only_on_fresh_data(self):
        rows = [row(0, suspect=True), row(1, suspect=True), row(2),           # 신선 2 분 → 차단 전
                row(3, suspect=True, age=120.0), row(4, suspect=True, age=120.0),  # 낡은 데이터는 세지 않음
                row(5, suspect=True), row(6, suspect=True), row(7, suspect=True)]
        runs = rep.analyze(rows)["summary"]["suspect_runs_fresh"]
        self.assertEqual([(r["minutes"], r["fired"]) for r in runs], [(2, False), (3, True)])
        self.assertTrue(runs[-1].get("ongoing"))



    def test_profile_source_and_changes(self):
        """2026-12-03: 수집기가 어느 범위로 문장을 만들었나 (server · server_cached · file · 옛 수집기)."""
        old = {"soil_moisture": [30.0, 60.0]}
        new = {"soil_moisture": [70.0, 80.0]}
        rows = [row(0), row(1), row(2), row(3)]
        rows[1]["profile"] = {"source": "file", "ranges": old}
        rows[2]["profile"] = {"source": "server", "ranges": new}
        rows[3]["profile"] = {"source": "server", "ranges": new}
        s = rep.analyze(rows)["summary"]
        self.assertEqual(s["profile_source"], {"없음(12-03 전 수집기)": 1, "file": 1, "server": 2})
        self.assertEqual([c["ranges"] for c in s["profile_changes"]], [old, new])

if __name__ == "__main__":
    unittest.main()
