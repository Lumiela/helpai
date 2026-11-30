# -*- coding: utf-8 -*-
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest import mock

from plugagent.__main__ import main
from plugagent.controller import Latched
from plugagent.report import build, mask_text, mask_value

from .helpers import MAC, TmpDirMixin, make_plug


def by_id(res):
    return {c["id"]: c for c in res["checks"]}


class MaskTest(unittest.TestCase):
    def test_mac_ip_and_literals(self):
        s = mask_text("A0:B1:C2:D3:E4:F5 a0b1c2d3e4f5 192.168.0.50 127.0.0.1 i-test0001",
                      {"iid": "i-test0001"})
        self.assertEqual(s, "<MAC> <MAC> x.x.x.50 127.0.0.1 <iid>")

    def test_secret_keys_names_and_by(self):
        v = mask_value({"by": "ui:홍길동", "ssid": "HomeNet", "mqtt": {"pass": "pw", "user": "u"},
                        "auth_en": True, "steps": {"lan": "ok"}}, {})
        self.assertEqual(v["by"], "ui:<이름>")
        self.assertEqual(v["ssid"], "<ssid>")
        self.assertEqual(v["mqtt"]["pass"], "***")
        self.assertIs(v["auth_en"], True, "불리언 auth_en 은 비밀이 아니다 — 키 이름에 'key'·'pass' 가 없다")


class ReportTest(TmpDirMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.plug, self.fake, self.log, self.s = make_plug(self.tmp)
        self.fake.install_script()
        self.s.mqtt_enable = False            # LAN 만 — 클라우드 근거를 요구하지 않는다

    async def asyncTearDown(self):
        await self.plug.client.aclose()

    async def _scenario(self):
        self.log.write("agent_start", version="t", plugs=["CUBE001"])
        self.log.write("reachability", cube="CUBE001", reachable=True, path="lan", identity="ok")
        self.log.write("discovered", cube="CUBE001", mac=MAC, host="192.168.0.50", old=None, via="sweep")
        await self.plug.estop("ui:홍길동")
        with self.assertRaises(Latched):
            await self.plug.switch(True, "ui:홍길동")
        await self.plug.release("ui:홍길동")
        await self.plug.switch(True, "ui:홍길동")

    async def test_stage_c_evidence_from_real_controller_logs(self):
        await self._scenario()
        res = build(self.s, self.tmp / "out")
        c = by_id(res)
        for k in ("C1", "C2", "C3", "C4", "C0", "C10"):
            self.assertEqual(c[k]["status"], "✅", k)
        for k in ("C0b", "C5", "C6", "C9", "C12"):
            self.assertEqual(c[k]["status"], "⬜", k)
        self.assertEqual(c["C11"]["status"], "👀", "경보 0 은 모델 없이 정상일 수 있어 직접 확인")
        self.assertIn("틀린 확인 문구", c["C4"]["look"])

    async def test_outputs_are_masked(self):
        await self._scenario()
        build(self.s, self.tmp / "out")
        ev = (self.tmp / "out" / "events.jsonl").read_text(encoding="utf-8")
        for bad in (MAC, "192.168.0.50", "홍길동"):
            self.assertNotIn(bad, ev)
        self.assertIn("x.x.x.50", ev)
        summary = (self.tmp / "out" / "summary.txt").read_text(encoding="utf-8")
        self.assertIn("기록으로 확인", summary)
        self.assertNotIn(MAC, summary)

    async def test_secret_in_log_fails_c10(self):
        self.log.write("state", cube="CUBE001", note="oops " + self.s.mqtt_password)
        res = build(self.s, self.tmp / "out")
        c10 = by_id(res)["C10"]
        self.assertEqual(c10["status"], "❌")
        self.assertIn("mqtt_password", c10["evidence"])
        ev = (self.tmp / "out" / "events.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(self.s.mqtt_password, ev, "가린 기록에는 비밀 값이 없어야 한다")

    async def test_mqtt_on_needs_both_paths(self):
        self.s.mqtt_enable = True
        self.log.write("reachability", cube="CUBE001", reachable=True, path="lan", identity="ok")
        self.log.write("estop", cube="CUBE001", by="ui:a", path="lan", result="ok")
        c = by_id(build(self.s, self.tmp / "out"))
        self.assertEqual(c["C1"]["status"], "👀")
        self.assertEqual(c["C2"]["status"], "👀")
        self.log.write("cloud_online", cube="CUBE001", online=True)
        self.log.write("estop", cube="CUBE001", by="ui:a", path="lan,mqtt", result="ok")
        c = by_id(build(self.s, self.tmp / "out"))
        self.assertEqual((c["C1"]["status"], c["C2"]["status"]), ("✅", "✅"))

    async def test_since_filters_days(self):
        (self.s.log_dir / "plug-2020-01-01.jsonl").write_text(
            json.dumps({"t": "2020-01-01T00:00:00+09:00", "event": "estop", "result": "ok", "path": "lan"}) + "\n",
            encoding="utf-8")
        self.assertEqual(by_id(build(self.s, self.tmp / "a"))["C2"]["status"], "✅")
        self.assertEqual(by_id(build(self.s, self.tmp / "b", since="2020-01-02"))["C2"]["status"], "⬜")

    async def test_cli(self):
        await self._scenario()
        env = {"DATA_DIR": str(self.s.data_dir), "MQTT_ENABLE": "0"}
        buf = io.StringIO()
        with mock.patch.dict("os.environ", env, clear=False), redirect_stdout(buf):
            self.assertEqual(main(["report", "--out", str(self.tmp / "cli")]), 0)
        self.assertIn("기록으로 확인", buf.getvalue())
        self.assertTrue((self.tmp / "cli" / "checks.json").exists())


if __name__ == "__main__":
    unittest.main()
