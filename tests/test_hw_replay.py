# -*- coding: utf-8 -*-
"""scripts/hw_replay.py — 히터 · 가습 재생 점검 (docs/13 §7-1). 모델 없이 도는 부분만."""
import importlib.util
import os
import unittest
from datetime import datetime, timedelta, timezone

from helpai_decide import labeler, synth
from helpai_decide.features import Snapshot
from helpai_decide.profile import load_profile, summary

_p = os.path.join(os.path.dirname(__file__), "..", "scripts", "hw_replay.py")
_spec = importlib.util.spec_from_file_location("hw_replay", _p)
hw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hw)

P = load_profile()
UTC = timezone.utc


def snap(**kw):
    base = dict(local_time=datetime(2026, 12, 6, 12, 0), temperature=25.0, humidity=63.0, lux=8000.0,
                soil_moisture=75.0, soil_calibrated=True, led_pct=80, fan_pct=0, temp_trend_30m=0.0,
                humidity_trend_30m=0.0, max_data_age_s=3.0,
                heater_on=False, heater_minutes=40.0, humidifier_on=False, humidifier_minutes=40.0, door_open=None)
    base.update(kw)
    return Snapshot(**base)


class RuleRows(unittest.TestCase):
    def test_same_answer_as_labeler_on_synth_and_grid(self):
        rows = [(s, p) for s, _, p in synth.generate3(P, dict(n=0, seed=31, climate_n=3000))]
        for on in (False, True, None):
            for mins in (1.0, 2.9, 3.1, 30.0, None):
                for door in (False, True, None):
                    for t in (19.0, 21.7, 22.0, 22.9, 23.0, 24.0, None):
                        for h in (50.0, 59.9, 60.0, 64.9, 65.0, 85.0, None):
                            for age in (3.0, 45.0):
                                for rise in (None, 2.4, 2.6):
                                    rows.append((snap(temperature=t, humidity=h, heater_on=on, heater_minutes=mins,
                                                      humidifier_on=on, humidifier_minutes=mins, door_open=door,
                                                      max_data_age_s=age, temp_change_60m=rise,
                                                      humidity_change_60m=None if rise is None else -2.0), P))
        self.assertGreater(len(rows), 10000)
        for s, p in rows:
            self.assertEqual(hw.heater_rule(s, p)[1], labeler.heater_of_r5(s, p), s)
            self.assertEqual(hw.humidifier_rule(s, p)[1], labeler.humidifier_of_r5(s, p), s)

    def test_row_numbers(self):
        self.assertEqual(hw.heater_rule(snap(heater_on=None), P), (1, "hold"))
        self.assertEqual(hw.heater_rule(snap(heater_on=True, door_open=True), P), (2, "off"))
        self.assertEqual(hw.heater_rule(snap(heater_on=True, max_data_age_s=60.0), P), (3, "off"))
        self.assertEqual(hw.heater_rule(snap(heater_on=False, max_data_age_s=60.0), P), (3, "hold"))
        self.assertEqual(hw.heater_rule(snap(heater_on=True, heater_minutes=1.0, temperature=30.0), P), (4, "hold"))
        self.assertEqual(hw.heater_rule(snap(heater_on=True, temperature=23.0), P), (5, "off"))
        self.assertEqual(hw.heater_rule(snap(heater_on=True, temperature=22.9), P), (7, "hold"))
        self.assertEqual(hw.heater_rule(snap(heater_on=False, temperature=21.9), P), (6, "on"))
        self.assertEqual(hw.heater_rule(snap(heater_on=False, temperature=22.0), P), (7, "hold"))
        self.assertEqual(hw.humidifier_rule(snap(humidifier_on=True, humidity=85.0), P), (4, "off"))
        self.assertEqual(hw.humidifier_rule(snap(humidifier_on=True, temp_change_60m=2.6, humidity_change_60m=-2.0),
                                            P), (5, "off"))
        self.assertEqual(hw.humidifier_rule(snap(humidifier_on=True, humidifier_minutes=2.0, humidity=70.0), P),
                         (6, "hold"))
        self.assertEqual(hw.humidifier_rule(snap(humidifier_on=True, humidity=65.0), P), (7, "off"))
        self.assertEqual(hw.humidifier_rule(snap(humidifier_on=False, humidity=59.9), P), (8, "on"))
        self.assertEqual(hw.humidifier_rule(snap(humidifier_on=False, humidity=64.0), P), (9, "hold"))
        s = snap(heater_on=True)
        self.assertEqual(hw.row_key("heater_action", s, 5), "5 온도 ≥ 최저 + 1 · 켜짐")
        self.assertEqual(hw.row_key("humidifier_action", snap(humidifier_on=None), 1), "1 모름 · 모름")

    def test_with_devices(self):
        s = hw.with_devices(snap(heater_on=None, humidifier_on=None), True, 12.0)
        self.assertEqual((s.heater_on, s.heater_minutes, s.humidifier_on, s.humidifier_minutes), (True, 12.0, True, 12.0))


RAW = """#group,false,false,true,false,false
#datatype,string,long,string,dateTime:RFC3339,double
#default,_result,,,,
,result,table,_field,_time,_value
,,0,heater,2026-12-06T07:49:00Z,100
,,0,heater,2026-12-06T07:50:00Z,100

#group,false,false,true,false,false
#datatype,string,long,string,dateTime:RFC3339,double
#default,_result,,,,
,result,table,_field,_time,_value
,,1,humid,2026-12-06T07:58:00Z,1
"""


def t(hh, mm, ss=0):
    return datetime(2026, 12, 6, hh, mm, ss, tzinfo=UTC)


def make_db():
    """07:00 ~ 08:10 UTC (16:00 ~ 17:10 KST). 히터 07:49 ~ 07:58 창 100, 가습 07:58 ~ 07:59 창 1."""
    rows = []
    for k in range(71):
        tt = t(7, 0) + timedelta(minutes=k)
        heater = 100.0 if t(7, 49) <= tt <= t(7, 58) else 0.0
        humid = 1.0 if t(7, 58) <= tt <= t(7, 59) else 0.0
        vals = {"temperature": 21.0 + 0.01 * k, "humidity": 70.0 - 0.05 * k, "moisture_pct": 80.0, "pump": 0.0,
                "led1": 100.0, "fan1": 0.0, "lux_1": 5000.0, "lux_2": 6000.0, "heater": heater, "humid": humid}
        for f, v in vals.items():
            rows.append((tt, "mean", f, v))
            rows.append((tt, "last", f, v))
        rows.append((tt, "last", "sht45_count", 3.0))
        for f in ("temp_1", "temp_2", "temp_3"):
            rows.append((tt, "last", f, 21.0))
    return hw.Db(rows)


def rec_at(tt, **snapshot):
    s = {"local_time": tt.astimezone(hw.KST).strftime("%Y-%m-%dT%H:%M"), "temperature": 30.5, "humidity": 50.0,
         "lux": 7000.0, "soil_moisture": 75.0, "soil_calibrated": True, "led_pct": 90, "fan_pct": 33,
         "pump_on": False, "irrigations_today": 1, "minutes_since_irrigation": 40.0, "max_data_age_s": 4.0}
    s.update(snapshot)
    return {"t": tt.isoformat(), "snapshot": s, "profile": {"source": "server", "crop_id": "rose", "ranges": summary(P)}}


class DbAndSnapshot(unittest.TestCase):
    def test_parse_raw(self):
        out = list(hw.parse_raw(RAW, "last"))
        self.assertEqual([(x[2], x[3]) for x in out], [("heater", 100.0), ("heater", 100.0), ("humid", 1.0)])
        self.assertEqual(out[0][0], t(7, 49))

    def test_window_and_history(self):
        db = make_db()
        self.assertEqual(hw.Db.window_end(t(7, 50, 58)), t(7, 51))
        self.assertEqual(hw.Db.window_end(t(7, 51)), t(7, 51))
        self.assertEqual(db.values_at(t(7, 58, 30))["humid"], 1.0)
        rows = db.history_rows(t(7, 50, 58), 10, ("heater",))
        self.assertEqual(len(rows), 11)                         # 창 끝 07:41 ~ 07:50 + 마지막 창(07:50:58)
        self.assertEqual(rows[-1]["time"], t(7, 50, 58).isoformat())
        self.assertEqual(db.values_at(t(9, 0)), {})

    def test_snapshot_uses_device_fields_and_logged_values(self):
        db = make_db()
        r = rec_at(t(7, 53, 58), temperature=23.5)              # 16:53 KST — 히터 켜진 지 약 5 분
        s = hw.snapshot_from(r, db, hw.DEVICE_FIELDS)
        self.assertIs(s.heater_on, True)
        self.assertAlmostEqual(s.heater_minutes, 5.0, delta=1.0)
        self.assertIs(s.humidifier_on, False)
        self.assertIsNone(s.door_open)
        self.assertEqual((s.temperature, s.fan_pct, s.irrigations_today), (23.5, 33, 1))   # 수집기가 본 값
        self.assertEqual(s.lux_sensors, [5000.0, 6000.0])
        self.assertEqual((s.sht_count, s.sht_expected), (3, 3))
        p = hw.profile_of(r, None)
        self.assertEqual(summary(p), summary(P))
        self.assertEqual(hw.heater_rule(s, p), (5, "off"))      # 23.5 ≥ 22 + 1 → 끔
        # 기본 이름(humidifier)으로는 가습이 '모름'
        s2 = hw.snapshot_from(r, db, None)
        self.assertIsNone(s2.humidifier_on)
        # pure_db: DB 값으로만
        s3 = hw.snapshot_from(r, db, hw.DEVICE_FIELDS, pure_db=True)
        self.assertAlmostEqual(s3.temperature, 21.54, places=2)
        self.assertEqual(s3.fan_pct, 0)

    def test_humid_on_and_minutes(self):
        db = make_db()
        s = hw.snapshot_from(rec_at(t(7, 58, 30)), db, hw.DEVICE_FIELDS)    # 창 끝 07:59 = 가습 1
        self.assertIs(s.humidifier_on, True)
        self.assertIs(s.heater_on, False)
        self.assertLess(s.heater_minutes, 3.0)                  # 막 꺼짐 → 최소 유지
        s = hw.snapshot_from(rec_at(t(8, 9, 58)), db, hw.DEVICE_FIELDS)
        self.assertIs(s.humidifier_on, False)
        self.assertGreater(s.humidifier_minutes, 8.0)

    def test_no_history_device_unknown_before_firmware(self):
        db = hw.Db([(t(7, 0), "mean", "temperature", 21.0), (t(7, 0), "last", "temperature", 21.0)])
        s = hw.snapshot_from(rec_at(t(6, 59, 58)), db, hw.DEVICE_FIELDS)
        self.assertIsNone(s.heater_on)
        self.assertIsNone(s.humidifier_on)
        self.assertEqual(hw.heater_rule(s, P), (1, "hold"))

    def test_tally(self):
        ta = hw.Tally()
        ta.add("6 온도 < 최저 · 꺼짐", "on", "on", 0.95)
        ta.add("6 온도 < 최저 · 꺼짐", "on", "on", 0.85)
        ta.add("6 온도 < 최저 · 꺼짐", "on", "hold", 0.6, example={"x": 1})
        r = ta.table()["6 온도 < 최저 · 꺼짐"]
        self.assertEqual((r["n"], r["agree"], r["agree_over_threshold"], len(r["examples"])), (3, 2, 1, 1))
        self.assertEqual(ta.total()["rate"], round(2 / 3, 4))


if __name__ == "__main__":
    unittest.main()
