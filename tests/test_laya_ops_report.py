# -*- coding: utf-8 -*-
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import laya_ops_report as R  # noqa: E402


def row(t, temp=21.5, hum=55.0, suspect="false", fan_conf=0.98, la_t=None, lat=800.0):
    top = {"fan_action": "hold", "light_action": "hold", "irrigate_now": "false", "plant_stress": "moderate",
           "data_suspect": suspect}
    return {
        "t": t,
        "snapshot": {"temperature": temp, "humidity": hum, "lux": 6600, "fan_pct": 0, "led_pct": 100, "max_data_age_s": 1},
        "state": {"temperature": "%.1f C; below min 22.0 by 0.5" % temp, "humidity": "%.1f %%; below min 60.0 by 5" % hum},
        "baseline": dict(top),
        "autoctl": {"enabled": True, "last_action": ({"t": la_t, "sent": {"fan1": 0, "led1": 100, "pump": False},
                                                      "source": {"fan": "laya"}, "result": "ok"} if la_t else None)},
        "model": {"top": top, "latency_ms": lat,
                  "confidence": {"fan_action": fan_conf, "light_action": 0.99, "irrigate_now": 0.99,
                                 "plant_stress": 0.99, "data_suspect": 0.99}},
    }


class OpsReport(unittest.TestCase):
    def test_out_of_range_reads_state_text(self):
        self.assertEqual(R.out_of_range(row("2026-12-01T23:00:00+00:00")), ["temperature_low", "humidity_low"])
        r = row("2026-12-01T23:00:00+00:00")
        r["state"] = {"humidity": "71.0 %; above max 70.0 by 1.0", "temperature": "23 C; within 22 to 28"}
        self.assertEqual(R.out_of_range(r), ["humidity_high"])

    def test_hourly_and_answers(self):
        # 2026-12-01T16:00Z = 12-02 01:00 KST
        rows = [row("2026-12-01T16:00:05+00:00", la_t=1796137217.0), row("2026-12-01T16:01:05+00:00", fan_conf=0.55),
                row("2026-12-01T17:00:05+00:00", lat=2100.0)]
        acts = [{"day": "12-02", "at": "01:00:17"}]
        h = R.hourly(rows, acts)
        self.assertEqual([x["hour"] for x in h], ["12-02 01", "12-02 02"])
        self.assertEqual((h[0]["rows"], h[0]["actions"], h[1]["actions"]), (2, 1, 0))
        self.assertEqual(h[0]["out_of_range"], {"temperature_low": 2, "humidity_low": 2})
        a = R.answers(rows)
        self.assertEqual(a["fan_action"]["below_threshold"], 1)
        self.assertEqual(a["data_suspect"]["same_as_rule"], 3)

    def test_main_json_and_plug_energy(self):
        d = tempfile.mkdtemp()
        sh, pl, out = (os.path.join(d, n) for n in ("s.jsonl", "p.jsonl", "o.json"))
        with open(sh, "w", encoding="utf-8") as f:
            for i in range(3):
                f.write(json.dumps(row("2026-12-01T16:0%d:05+00:00" % i)) + "\n")
        with open(pl, "w", encoding="utf-8") as f:
            for i in range(3):   # 70 W, 1 분 간격 두 구간 → 70 × 2/60 Wh
                f.write(json.dumps({"t": "2026-12-02T01:0%d:00+09:00" % i, "event": "state", "apower": 70.0}) + "\n")
            f.write(json.dumps({"t": "2026-12-02T01:02:30+09:00", "event": "alert", "reason": "data_suspect"}) + "\n")
        self.assertEqual(R.main([sh, "--plug", pl, "--json", out, "--since", "2026-12-02T00:59", "--until", "2026-12-02T01:05"]), 0)
        res = json.load(open(out, encoding="utf-8"))
        self.assertEqual(res["summary"]["rows"], 3)
        self.assertAlmostEqual(res["plug"]["energy_wh"], 2.3, places=1)
        self.assertEqual(res["plug"]["counts"]["alert"], 1)
        self.assertEqual(res["out_of_range_minutes"]["temperature_low"], 3)


if __name__ == "__main__":
    unittest.main()
