# -*- coding: utf-8 -*-
import json
import unittest

from plugagent.controller import IdentityMismatch, Latched, LatchUnknown, classify_power, clean_by
from plugagent.shelly import ShellyUnreachable

from .fake_shelly import FakeShelly
from .helpers import MAC, TmpDirMixin, make_plug


class ControllerTest(TmpDirMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await self.plug.client.aclose()

    async def asyncSetUp(self):
        self.plug, self.fake, self.log, self.s = make_plug(self.tmp)
        self.fake.install_script()

    async def test_estop_latches_and_turns_off(self):
        r = await self.plug.estop("ui:관리자")
        self.assertTrue(r["ok"])
        self.assertFalse(self.fake.output)
        self.assertEqual(self.fake.kvs["estop"], "1")
        methods = [m for m, _ in self.fake.calls]
        self.assertIn("Script.Eval", methods)
        self.assertIn("Switch.Set", methods)          # 스크립트와 별개로 끄기도 보낸다
        rec = self.log.tail(1)[0]
        self.assertEqual((rec["event"], rec["result"], rec["by"]), ("estop", "ok", "ui:관리자"))

    async def test_on_refused_while_latched(self):
        await self.plug.estop("ui:a")
        with self.assertRaises(Latched):
            await self.plug.switch(True, "ui:a")
        self.assertFalse(self.fake.output)

    async def test_latched_plug_turns_itself_back_off(self):
        await self.plug.estop("ui:a")
        await self.plug.client.rpc("Switch.Set", {"id": 0, "on": True})    # 다른 경로로 켜도
        self.assertFalse(self.fake.output)

    async def test_release_then_on(self):
        await self.plug.estop("ui:a")
        r = await self.plug.release("ui:a")
        self.assertTrue(r["ok"])
        self.assertFalse(self.fake.output, "해제만 하고 켜지는 않는다")
        r = await self.plug.switch(True, "ui:a")
        self.assertTrue(r["ok"])
        self.assertTrue(self.fake.output)

    async def test_estop_works_when_script_stopped(self):
        self.fake.scripts[1]["running"] = False
        r = await self.plug.estop("ui:a")
        self.assertTrue(r["ok"])
        self.assertFalse(self.fake.output)
        self.assertEqual(self.fake.kvs["estop"], "1", "스크립트가 없어도 KVS 에 래치를 남긴다")
        self.assertTrue(r["steps"]["lan"]["script"].startswith("error"))
        self.assertEqual(r["paths"], ["lan"])

    async def test_on_uses_kvs_when_script_stopped(self):
        await self.plug.estop("ui:a")
        self.fake.scripts[1]["running"] = False
        with self.assertRaises(Latched):
            await self.plug.switch(True, "ui:a")

    async def test_on_refused_when_latch_unknown(self):
        self.fake.scripts[1]["running"] = False
        self.fake.no_methods.add("KVS.Get")
        self.fake.output = False
        with self.assertRaises(LatchUnknown):
            await self.plug.switch(True, "ui:a")
        self.assertFalse(self.fake.output)

    async def test_off_always_allowed(self):
        self.fake.scripts[1]["running"] = False
        self.fake.no_methods.add("KVS.Get")
        r = await self.plug.switch(False, "ui:a")
        self.assertTrue(r["ok"])

    async def test_identity_mismatch_blocks_commands(self):
        self.fake.info["mac"] = "FFFFFFFFFFFF"
        with self.assertRaises(IdentityMismatch):
            await self.plug.estop("ui:a")
        self.assertNotIn("Switch.Set", [m for m, _ in self.fake.calls])

    async def test_wrong_model_blocks(self):
        self.fake.info["model"] = "SNPL-00112EU"
        with self.assertRaises(IdentityMismatch):
            await self.plug.status()

    async def test_unreachable_raises(self):
        self.fake.unreachable = True
        with self.assertRaises(ShellyUnreachable):
            await self.plug.estop("ui:a")

    async def test_status_fields(self):
        st = await self.plug.status()
        self.assertEqual(st["cube_power"], "on")
        self.assertFalse(st["estop"])
        self.assertTrue(st["script_running"])
        self.fake.apower = 0.2
        self.assertEqual((await self.plug.status())["cube_power"], "on_idle")

    async def test_korean_by_never_enters_script_code(self):
        """실기 회귀: 한글 이름이 \\u 리터럴로 코드에 들어가 스크립트가 멈췄다 → 코드는 고정, 이름은 KVS 로."""
        r = await self.plug.estop("ui:김 철수")
        self.assertEqual(r["steps"]["lan"]["script"], "ok")
        codes = {p["code"] for m, p in self.fake.calls if m == "Script.Eval"}
        self.assertTrue(codes <= {"estop()", "release()", "state()"}, codes)
        self.assertTrue(self.fake.scripts[1]["running"], "스크립트가 살아 있어야 한다")
        self.assertEqual(self.fake.kvs["estop_by"], "ui:김 철수")
        r = await self.plug.release("ui:김 철수")
        self.assertTrue(r["ok"])
        self.assertEqual(r["steps"]["script"], "ok")

    async def test_release_falls_back_to_kvs_when_script_stopped(self):
        await self.plug.estop("ui:a")
        self.fake.scripts[1]["running"] = False
        r = await self.plug.release("ui:a")
        self.assertTrue(r["ok"])
        self.assertEqual(self.fake.kvs["estop"], "0")
        self.assertTrue(r["steps"]["script"].startswith("error"))
        self.assertEqual(self.fake.config["PLUGS_UI.SetConfig"][-1], {"config": {"leds": {"mode": "power"}}})

    async def test_kvs_latch_wins_over_script_memory(self):
        """스크립트 기억은 '안 걸림'인데 KVS 는 '걸림' — 켜지 않는다."""
        self.fake.kvs["estop"] = "1"
        self.fake.script_estop = False
        self.fake.output = False
        st = await self.plug.status()
        self.assertTrue(st["estop"])
        self.assertTrue(st["latch_mismatch"])
        with self.assertRaises(Latched):
            await self.plug.switch(True, "ui:a")


class PureTest(unittest.TestCase):
    def test_clean_by_rejects_code(self):
        for bad in ['a");Shelly.call("Switch.Set",{on:true});("', "", "x" * 65, "a\nb"]:
            with self.assertRaises(ValueError):
                clean_by(bad)
        self.assertEqual(clean_by(" ui:관리자 "), "ui:관리자")

    def test_classify_power(self):
        self.assertIsNone(classify_power(None, None, 1.0))
        self.assertEqual(classify_power(False, 0, 1.0), "off")
        self.assertEqual(classify_power(True, 0.3, 1.0), "on_idle")
        self.assertEqual(classify_power(True, None, 1.0), "on")


if __name__ == "__main__":
    unittest.main()
