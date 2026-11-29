# -*- coding: utf-8 -*-
import os
import unittest

from plugagent.config import PlugSpec, read_script
from plugagent.provision import PasswordStore, PlanOnly, ProvisionError, finalize, ha1, provision
from plugagent.shelly import ShellyClient

from .fake_shelly import FakeShelly
from .helpers import MAC, TmpDirMixin, make_settings


class ProvisionTest(TmpDirMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.s = make_settings(self.tmp, site_wifi_ssid="farm", site_wifi_pass="wifipw", power_limit_w=300)
        self.fake = FakeShelly(mac=MAC)
        self.c = ShellyClient("192.168.33.1", transport=self.fake.transport())
        self.spec = PlugSpec(mac=MAC, cube="CUBE001")
        self.code, self.ver = read_script(self.s.script_path)
        self.store = PasswordStore(self.s.secrets_dir)

    async def asyncTearDown(self):
        await self.c.aclose()

    def methods(self):
        return [m for m, _ in self.fake.calls]

    async def test_full_provision(self):
        r = await provision(self.c, self.s, self.spec, self.code, self.ver, self.store, set_wifi=True)
        m = self.methods()
        # 순서: 신원 확인이 처음, Matter 끔이 스크립트보다 먼저, 인증이 재부팅 바로 앞
        self.assertEqual(m[0], "Shelly.GetDeviceInfo")
        self.assertLess(m.index("Matter.SetConfig"), m.index("Script.Create"))
        self.assertEqual(m[-2:], ["Shelly.SetAuth", "Shelly.Reboot"])
        self.assertEqual(self.fake.config["Matter.SetConfig"][0], {"config": {"enable": False}})

        mq = self.fake.config["MQTT.SetConfig"][0]["config"]
        self.assertEqual(mq["topic_prefix"], "device/helpai.cube/CUBE001/plug")
        self.assertEqual(mq["server"], "smartcubens.duckdns.org:8443")
        self.assertEqual((mq["user"], mq["pass"], mq["ssl_ca"]), ("i-test0001", "brokerpw", "ca.pem"))

        sw = self.fake.config["Switch.SetConfig"][0]["config"]
        self.assertEqual(sw["initial_state"], "restore_last")
        self.assertEqual(sw["power_limit"], 300)

        script = self.fake.scripts[r["script_id"]]
        self.assertEqual(script["code"], self.code, "여러 조각으로 나눠 보내도 전체가 같아야 한다")
        self.assertTrue(script["enable"] and script["running"])
        self.assertEqual(self.fake.kvs["sn"], "CUBE001")
        self.assertEqual(self.fake.kvs["script_ver"], str(self.ver))
        self.assertEqual(self.fake.kvs["estop"], "0")

        pw = self.store.get(MAC)
        self.assertTrue(pw)
        auth = self.fake.config["auth"]
        self.assertEqual(auth["ha1"], ha1(self.fake.info["id"], pw))
        self.assertEqual(auth["realm"], self.fake.info["id"])
        self.assertEqual(self.c.password, pw)
        self.assertTrue(r["rebooted"])
        self.assertNotIn(pw, repr(r))
        self.assertNotIn("brokerpw", repr(r))
        if os.name == "posix":
            self.assertEqual(os.stat(self.store._p(MAC)).st_mode & 0o777, 0o600)

        wifi = self.fake.config["WiFi.SetConfig"][0]["config"]
        self.assertEqual(wifi["sta"]["ssid"], "farm")
        self.assertNotIn("ap", wifi, "AP 는 finalize 에서만 끈다")

    async def test_keeps_existing_latch(self):
        self.fake.kvs["estop"] = "1"
        await provision(self.c, self.s, self.spec, self.code, self.ver, self.store)
        self.assertEqual(self.fake.kvs["estop"], "1")

    async def test_reinstall_replaces_script(self):
        self.fake.install_script(running=True)
        r = await provision(self.c, self.s, self.spec, self.code, self.ver, self.store)
        self.assertEqual(r["script_id"], 1)
        self.assertIn("Script.Stop", self.methods())
        self.assertNotIn("Script.Create", self.methods())
        self.assertEqual(self.fake.scripts[1]["code"], self.code)

    async def test_wrong_mac_writes_nothing(self):
        self.fake.info["mac"] = "112233445566"
        with self.assertRaises(ProvisionError):
            await provision(self.c, self.s, self.spec, self.code, self.ver, self.store)
        self.assertEqual(self.methods(), ["Shelly.GetDeviceInfo"])

    async def test_wrong_model_writes_nothing(self):
        self.fake.info["model"] = "SNSW-001X16EU"
        with self.assertRaises(ProvisionError):
            await provision(self.c, self.s, self.spec, self.code, self.ver, self.store)
        self.assertEqual(self.methods(), ["Shelly.GetDeviceInfo"])

    async def test_missing_optional_methods_skipped(self):
        self.fake.no_methods |= {"Matter.SetConfig", "PLUGS_UI.SetConfig"}
        r = await provision(self.c, self.s, self.spec, self.code, self.ver, self.store)
        skipped = [m for m, st in r["steps"] if st.startswith("skipped")]
        self.assertIn("Matter.SetConfig", skipped)
        self.assertIn("PLUGS_UI.SetConfig", skipped)

    async def test_no_mqtt_without_password(self):
        self.s.mqtt_password = ""
        await provision(self.c, self.s, self.spec, self.code, self.ver, self.store)
        self.assertNotIn("MQTT.SetConfig", self.methods())

    async def test_dry_run_writes_nothing(self):
        p = PlanOnly(self.c)
        r = await provision(p, self.s, self.spec, self.code, self.ver, self.store, set_wifi=True)
        writes = {m for m, _ in r["writes"]}
        self.assertTrue({"MQTT.SetConfig", "Script.PutCode", "Shelly.SetAuth", "Shelly.Reboot"} <= writes)
        self.assertTrue(set(self.methods()) <= {"Shelly.GetDeviceInfo", "Script.List", "KVS.Get"})
        self.assertIsNone(self.store.get(MAC), "dry-run 은 비밀번호 파일을 만들지 않는다")
        self.assertFalse(self.fake.scripts)

    async def test_finalize_disables_ap_only_when_on_lan(self):
        r = await finalize(self.c, self.spec)
        self.assertEqual(r["ap"], "disabled")
        self.assertEqual(self.fake.config["WiFi.SetConfig"][-1], {"config": {"ap": {"enable": False}}})

    async def test_finalize_refuses_without_sta(self):
        orig = self.fake.handle

        def h(method, p):
            if method == "WiFi.GetStatus":
                return {"status": "disconnected"}
            return orig(method, p)
        self.fake.handle = h
        with self.assertRaises(ProvisionError):
            await finalize(self.c, self.spec)
        self.assertNotIn("WiFi.SetConfig", self.fake.config)


class ChunkTest(unittest.TestCase):
    def test_byte_budget_and_roundtrip(self):
        from plugagent.provision import code_chunks
        code = ("// 한글 주석 래치 " * 200) + "let x = 1;\n"
        parts = code_chunks(code, 100)
        self.assertEqual("".join(parts), code)
        self.assertTrue(all(len(p.encode("utf-8")) <= 100 for p in parts))
        self.assertGreater(len(parts), 1)

    def test_real_script_chunks(self):
        from plugagent.provision import code_chunks
        code, _ = read_script(make_settings(__import__("pathlib").Path(".")).script_path)
        parts = code_chunks(code)
        self.assertEqual("".join(parts), code)
        self.assertTrue(all(len(p.encode("utf-8")) <= 1024 for p in parts))


class ScriptFileTest(unittest.TestCase):
    def test_script_has_functions_agent_calls(self):
        s = make_settings(__import__("pathlib").Path("."))
        code, ver = read_script(s.script_path)
        self.assertGreaterEqual(ver, 1)
        for fn in ("function estop(", "function release(", "function state(", "addStatusHandler", 'KVS.Get'):
            self.assertIn(fn, code)


if __name__ == "__main__":
    unittest.main()
