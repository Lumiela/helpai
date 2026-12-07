# -*- coding: utf-8 -*-
"""
자동 제어 기록 시험 (0.9.26) — 고리 버퍼(보낸 명령 · 사건), GET /i/{iid}/cubes/{sn}/auto/log.

    cd api && python -m unittest -v tests.test_autoctl_log

  · 브로커 · Supabase 없이 돈다(test_autoctl 과 같은 환경변수 · 가짜 작물).
"""
import asyncio
import time
import unittest

from tests import test_autoctl as A          # 환경변수 · 가짜 작물 · 토큰 (모듈로만 가져와 그 시험을 다시 돌리지 않게)
from tests import test_autoctl_heater as H

from app import autoctl, crops, main, registry  # noqa: E402

NOON = A.NOON


class _Loop(unittest.TestCase):
    def setUp(self):
        crops.set_table({"fake": A.FAKE})
        autoctl._states.clear()
        autoctl._locks.clear()
        autoctl._records.clear()
        self.sent, self.results = [], []
        self.values = A.tele(temperature=27.0, fan1=33)
        self.values_at = None
        self.enabled = [("jetson-01", "CUBE001", {"crop_id": "fake", "auto_mode": True})]
        self._orig_latest = autoctl.laya.latest
        autoctl.laya.latest = lambda sn, now=None: (None, "없음")
        autoctl.bind(enabled=lambda: self.enabled,
                     snapshot=lambda sn: (self.values, dict(A.CAL_OK), self.values_at or time.time()),
                     send=self._send)

    def tearDown(self):
        autoctl.laya.latest = self._orig_latest
        crops.load()
        autoctl._states.clear()
        autoctl._records.clear()
        autoctl.bind(enabled=registry.auto_cubes, snapshot=main._auto_snapshot, send=main._auto_send)

    async def _send(self, iid, sn, body, extra):
        self.sent.append(dict(body))
        return self.results.pop(0) if self.results else "ok"

    def tick(self, *nows):
        async def go():
            for now in nows:
                await asyncio.gather(*autoctl.tick(now))
        asyncio.run(go())


class RecordTests(_Loop):
    def test_command_recorded_with_rules_source_readings(self):
        self.tick(NOON)
        items = autoctl.records("CUBE001")
        self.assertEqual([x["kind"] for x in items], ["command", "event"])     # 최신 먼저
        self.assertEqual(items[1]["event"], "start")
        self.assertIn("fake", items[1]["text"])
        c = items[0]
        self.assertEqual(c["t"], NOON)
        self.assertEqual(c["sent"], self.sent[0])
        self.assertEqual((c["sent"]["fan1"], c["result"]), (66, "ok"))
        self.assertIn("배기팬: 온도 높음", c["rules"])
        self.assertEqual(c["source"]["fan"], "rules")
        self.assertEqual(c["readings"]["temperature"], 27.0)
        self.assertNotIn("heater", c["readings"])                            # 값 없는 칸은 뺀다
        # last_action 과 같은 명령, 상태 조회에 마지막 판정의 원하는 값 · 읽은 값
        v = autoctl.view("CUBE001")
        self.assertEqual(v["last_action"]["sent"], c["sent"])
        self.assertEqual(v["desired"], {"fan1": 66, "led1": 50, "pump": False})
        self.assertEqual((v["readings"]["fan1"], v["readings"]["temperature"]), (33, 27.0))

    def test_ring_buffer_keeps_newest(self):
        old = autoctl.LOG_KEEP
        autoctl.LOG_KEEP = 3
        try:
            for i in range(5):
                autoctl.note_event("CUBE001", "on", "켬 %d" % i, NOON + i)
            items = autoctl.records("CUBE001")
            self.assertEqual([x["text"] for x in items], ["켬 4", "켬 3", "켬 2"])
            self.assertEqual(len(autoctl.records("CUBE001", 2)), 2)
            self.assertEqual(autoctl.records("CUBE002"), [])
        finally:
            autoctl.LOG_KEEP = old

    def test_records_survive_reset_and_manual(self):
        self.tick(NOON)
        autoctl.note_manual("CUBE001")
        autoctl.reset("CUBE001")
        self.assertIsNone(autoctl.view("CUBE001"))
        self.assertEqual(len(autoctl.records("CUBE001")), 2)

    def test_failures_then_pause_event(self):
        self.results = ["denied"] * 10
        self.tick(*[NOON + i * 31 for i in range(8)])
        items = autoctl.records("CUBE001")
        self.assertEqual(items[0]["event"], "pause")
        self.assertIn("연속 5회 실패", items[0]["text"])
        cmds = [x for x in items if x["kind"] == "command"]
        self.assertEqual(len(cmds), autoctl.FAIL_PAUSE_AFTER)
        self.assertTrue(all(x["result"] == "denied" for x in cmds))

    def test_pump_pulse_off_recorded(self):
        self.values = A.tele(moisture_pct=30)
        old = autoctl.PUMP_PULSE_S
        autoctl.PUMP_PULSE_S = 0.05

        async def go():
            await asyncio.gather(*autoctl.tick(NOON))
            await asyncio.sleep(0.2)
        try:
            asyncio.run(go())
        finally:
            autoctl.PUMP_PULSE_S = old
        kinds = [(x["kind"], (x.get("sent") or {}).get("pump")) for x in autoctl.records("CUBE001")]
        self.assertEqual(kinds, [("pulse_off", False), ("command", True), ("event", None)])
        self.assertEqual(autoctl.records("CUBE001")[0]["rules"], ["급수: 펄스 끝"])

    def test_stale_off_recorded(self):
        self.values = H.hv(temperature=19.0, heater=100, humid=True, fan1=0, led1=50)
        self.values_at = NOON
        self.tick(NOON, NOON + 40)
        last = autoctl.records("CUBE001")[0]
        self.assertEqual((last["kind"], last["sent"]), ("stale_off", {"heater": 0, "humid": False}))
        self.assertEqual(last["source"], {"heater": "limit", "humid": "limit"})

    def test_gone_when_disabled_elsewhere(self):
        self.tick(NOON)
        self.enabled = []                                  # 라우트를 거치지 않고 꺼짐(설정 다시 읽기 등)
        self.tick(NOON + 15)
        self.tick(NOON + 30)
        self.assertEqual([x.get("event") for x in autoctl.records("CUBE001")][:2], ["gone", None])


class LogRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = A.TestClient(main.app)
        cls.owner = A.bearer(A.OWNER, ["jetson-01"])
        cls.other = A.bearer(A.OTHER, ["x"])

    def setUp(self):
        registry.set_static(A.os.environ["INSTANCES_STATIC"])
        crops.load()
        autoctl._states.clear()
        autoctl._records.clear()

    def tearDown(self):
        autoctl._records.clear()

    def get(self, q="", headers=None):
        return self.client.get("/i/jetson-01/cubes/CUBE001/auto/log" + q, headers=headers or self.owner)

    def test_events_from_routes_and_access(self):
        c, h = self.client, self.owner
        self.assertEqual(self.get().json()["items"], [])
        c.put("/i/jetson-01/cubes/CUBE001/crop", json={"crop_id": "rose"}, headers=h)
        c.put("/i/jetson-01/cubes/CUBE001/auto", json={"enabled": True}, headers=h)
        c.post("/i/jetson-01/cubes/CUBE001/control", json={"fan1": 0}, headers=h)   # 503 이어도 사람 조작 → 꺼짐
        c.put("/i/jetson-01/cubes/CUBE001/auto", json={"enabled": True}, headers=h)
        autoctl.state("CUBE001")["paused"] = "연속 5회 실패"
        c.put("/i/jetson-01/cubes/CUBE001/auto", json={"enabled": True}, headers=h)
        c.put("/i/jetson-01/cubes/CUBE001/auto", json={"enabled": False}, headers=h)
        c.put("/i/jetson-01/cubes/CUBE001/auto", json={"enabled": True}, headers=h)
        c.put("/i/jetson-01/cubes/CUBE001/crop", json={"crop_id": None}, headers=h)
        r = self.get()
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual((body["sn"], body["keep"]), ("CUBE001", autoctl.LOG_KEEP))
        self.assertLessEqual(body["since"], time.time())
        self.assertEqual([x["event"] for x in reversed(body["items"])],
                         ["crop", "on", "manual_off", "on", "resume", "on", "off", "on", "crop", "off"])
        self.assertEqual(body["items"][1]["text"], "작물 해제")
        self.assertEqual(len(self.get("?limit=2").json()["items"]), 2)
        self.assertEqual(self.get("?limit=0").status_code, 422)
        self.assertEqual(self.get(headers=self.other).status_code, 403)
        self.assertEqual(self.client.get("/i/jetson-01/cubes/CUBE002/auto/log", headers=self.owner).status_code, 404)
        self.assertEqual(self.client.get("/i/jetson-01/cubes/CUBE001/auto/log").status_code, 401)


if __name__ == "__main__":
    unittest.main()
