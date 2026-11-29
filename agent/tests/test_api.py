# -*- coding: utf-8 -*-
import unittest

from fastapi.testclient import TestClient

from plugagent.app import create_app

from .helpers import TmpDirMixin, make_plug

K = {"X-Agent-Key": "k3y"}


class ApiTest(TmpDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.plug, self.fake, self.log, self.s = make_plug(self.tmp)
        self.fake.install_script()
        self.app = create_app(self.s, {"CUBE001": self.plug}, self.log, background=False)
        self.cm = TestClient(self.app)
        self.c = self.cm.__enter__()

    def tearDown(self):
        self.cm.__exit__(None, None, None)
        super().tearDown()

    def test_page_and_health_open(self):
        self.assertEqual(self.c.get("/").status_code, 200)
        self.assertTrue(self.c.get("/health").json()["ok"])

    def test_key_required(self):
        self.assertEqual(self.c.get("/plugs").status_code, 401)
        self.assertEqual(self.c.post("/plugs/CUBE001/estop", json={"by": "a"}, headers={"X-Agent-Key": "no"}).status_code, 401)
        self.assertTrue(self.fake.output, "키가 틀리면 아무것도 하지 않는다")

    def test_locked_without_key(self):
        self.s.ui_key = ""
        self.assertEqual(self.c.get("/plugs", headers=K).status_code, 503)

    def test_unknown_cube(self):
        self.assertEqual(self.c.post("/plugs/CUBE009/estop", json={"by": "a"}, headers=K).status_code, 404)

    def test_estop_release_on_flow(self):
        r = self.c.post("/plugs/CUBE001/estop", json={"by": "관리자"}, headers=K)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(self.fake.output)
        self.assertEqual(self.c.post("/plugs/CUBE001/on", json={"by": "관리자"}, headers=K).status_code, 409)
        self.assertEqual(self.c.post("/plugs/CUBE001/release", json={"by": "관리자", "confirm": "CUBE002"},
                                     headers=K).status_code, 422)
        self.assertEqual(self.fake.kvs["estop"], "1", "확인 문구가 틀리면 해제하지 않는다")
        r = self.c.post("/plugs/CUBE001/release", json={"by": "관리자", "confirm": "CUBE001"}, headers=K)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.c.post("/plugs/CUBE001/on", json={"by": "관리자"}, headers=K).status_code, 200)
        self.assertTrue(self.fake.output)
        events = [x["event"] for x in self.c.get("/log", headers=K).json()["items"]]
        for e in ("estop", "release", "on"):
            self.assertIn(e, events)
        by = [x for x in self.log.tail(50) if x["event"] == "estop"][0]["by"]
        self.assertEqual(by, "ui:관리자")

    def test_bad_by_rejected(self):
        r = self.c.post("/plugs/CUBE001/estop", json={"by": 'x");Shelly.call("Switch.Set",{on:true});("'}, headers=K)
        self.assertEqual(r.status_code, 422)

    def test_manual_off_does_not_raise_stop_alert(self):
        """끝에서 끝까지: 화면에서 끄기 → collector 가 STALE·data_suspect 줄을 씀 → 경보 없음, 이유 표시."""
        import time as _t
        from datetime import datetime

        from plugagent.alerts import KST

        self.c.post("/plugs/CUBE001/off", json={"by": "관리자"}, headers=K)
        now = _t.time()
        recs = [{"t": datetime.fromtimestamp(now - 120 + 60 * i, KST).isoformat(), "sn": "CUBE001",
                 "snapshot": {"max_data_age_s": 200 + 60 * i}, "state": {"data": "STALE: …"},
                 "model": {"top": {"data_suspect": True}, "confidence": {"data_suspect": 0.97}}} for i in range(3)]
        self.assertEqual(self.app.state.feed_records(recs), [])
        a = self.c.get("/alerts", headers=K).json()
        self.assertEqual(a["suppressed"], {"CUBE001": "power_off"})
        self.assertIn("alert_suppressed", [x["event"] for x in self.log.tail(30)])

    def test_plugs_list(self):
        self.c.get("/plugs/CUBE001", headers=K)
        p = self.c.get("/plugs", headers=K).json()["plugs"][0]
        self.assertEqual(p["cube"], "CUBE001")
        self.assertTrue(p["reachable"])


if __name__ == "__main__":
    unittest.main()
