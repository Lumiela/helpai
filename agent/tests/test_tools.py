# -*- coding: utf-8 -*-
import asyncio
import json
import unittest
from unittest import mock

from plugagent.__main__ import main
from plugagent.config import PlugSpec
from plugagent.mqtt import MqttLink
from plugagent.tools import load_env_file, parse_kv, redact, rpc_cmd, watch_cmd

from .fake_broker import FakeBroker
from .fake_shelly import FakeShelly
from .helpers import MAC, TmpDirMixin, make_settings

PREFIX = "device/helpai.cube/CUBE001/plug"


class PureTest(TmpDirMixin, unittest.TestCase):
    def test_parse_kv(self):
        self.assertEqual(parse_kv(["id=0", "on=false", "code=state()", 'key="estop"', "x={\"a\":1}"]),
                         {"id": 0, "on": False, "code": "state()", "key": "estop", "x": {"a": 1}})
        with self.assertRaises(ValueError):
            parse_kv(["oops"])

    def test_redact(self):
        self.assertEqual(redact({"mqtt": {"user": "i-1", "pass": "s3cret"}, "list": [{"ha1": "x"}]}),
                         {"mqtt": {"user": "i-1", "pass": "***"}, "list": [{"ha1": "***"}]})

    def test_env_file_does_not_override(self):
        p = self.tmp / ".env"
        p.write_text("# 주석\nIID=i-abc\nMQTT_PASSWORD='p w'\nEMPTY=\nX=already\n", encoding="utf-8")
        env = {"X": "keep"}
        loaded = load_env_file(p, env)
        self.assertEqual(env, {"X": "keep", "IID": "i-abc", "MQTT_PASSWORD": "p w"}, "빈 값은 건너뛴다")
        self.assertNotIn("X", loaded)

    def test_two_env_files_first_wins_and_empty_does_not_block(self):
        a = self.tmp / "mqtt_request.env"
        a.write_text("IID=i-from-form\nMQTT_PASSWORD=secret\n", encoding="utf-8")
        b = self.tmp / "verify.env"
        b.write_text("IID=\nMQTT_PASSWORD=\nDATA_DIR=x\n", encoding="utf-8")
        env = {}
        load_env_file(b, env)            # 빈 IID 가 먼저 읽혀도
        load_env_file(a, env)            # 양식 값이 들어간다
        self.assertEqual((env["IID"], env["MQTT_PASSWORD"], env["DATA_DIR"]), ("i-from-form", "secret", "x"))

    def test_cli_rpc_lan_with_env_file(self):
        fake = FakeShelly(mac=MAC)
        (self.tmp / "plugs.yaml").write_text(
            "plugs:\n  - mac: %s\n    cube: CUBE001\n    host: 192.168.0.50\n" % MAC, encoding="utf-8")
        (self.tmp / ".env").write_text("DATA_DIR=%s\nPLUGS_FILE=%s\n" % (self.tmp / "d", self.tmp / "plugs.yaml"),
                                       encoding="utf-8")
        import httpx
        real = httpx.AsyncClient

        def patched(*a, **kw):
            kw["transport"] = fake.transport()
            return real(*a, **kw)
        out = []
        with mock.patch("plugagent.shelly.httpx.AsyncClient", patched), \
                mock.patch.dict("os.environ", {}, clear=False), \
                mock.patch("builtins.print", lambda *x, **k: out.append(" ".join(map(str, x)))):
            rc = main(["--env", str(self.tmp / ".env"), "rpc", "--cube", "CUBE001", "Switch.Set", "id=0", "on=false"])
        self.assertEqual(rc, 0)
        self.assertFalse(fake.output)
        self.assertEqual(json.loads(out[0])["via"], "lan")


class MqttToolsTest(TmpDirMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.s = make_settings(self.tmp)
        self.fake = FakeShelly(mac=MAC)
        self.broker = FakeBroker()
        self.broker.attach(PREFIX, self.fake)
        self.spec = PlugSpec(mac=MAC, cube="CUBE001")
        orig = MqttLink.__init__
        broker = self.broker

        def init(link, *a, **kw):
            kw["client_factory"] = broker.factory
            orig(link, *a, **kw)
        self.p = mock.patch.object(MqttLink, "__init__", init)
        self.p.start()

    async def asyncTearDown(self):
        self.p.stop()

    async def test_rpc_via_mqtt_reports_src(self):
        r = await rpc_cmd(self.s, self.spec, "Shelly.GetDeviceInfo", {}, "mqtt", None, None)
        self.assertEqual(r["src"], self.fake.info["id"])
        self.assertTrue(r["src_matches_mac"])

    async def test_cli_link_does_not_reuse_serve_client_id(self):
        await rpc_cmd(self.s, self.spec, "Shelly.GetDeviceInfo", {}, "mqtt", None, None)
        serve_id = MqttLink(self.s, ["CUBE001"]).client_id
        ids = [c.client_id for c in self.broker.clients]
        self.assertTrue(ids and all(i != serve_id and i.startswith(serve_id + "-cli") for i in ids), ids)

    async def test_rpc_redacts_secrets(self):
        orig = self.fake.handle
        self.fake.handle = lambda m, p: {"user": "i-1", "pass": "s3cret"} if m == "MQTT.GetConfig" else orig(m, p)
        r = await rpc_cmd(self.s, self.spec, "MQTT.GetConfig", {}, "mqtt", None, None)
        self.assertEqual(r["result"]["pass"], "***")

    async def test_watch_prints_messages(self):
        lines = []

        async def later():
            await asyncio.sleep(0.5)
            self.broker.emit(PREFIX + "/online", "true")
            self.broker.emit(PREFIX + "/status/switch:0", {"output": True})
        t = asyncio.ensure_future(later())
        n = await watch_cmd(self.s, self.spec, 1.2, printer=lines.append)
        await t
        self.assertEqual(n, 2)
        self.assertTrue(any("online  true" in x for x in lines))


if __name__ == "__main__":
    unittest.main()
