# -*- coding: utf-8 -*-
import unittest

from plugagent.poller import Poller

from .helpers import TmpDirMixin, make_plug


class PollerTest(TmpDirMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.plug, self.fake, self.log, self.s = make_plug(self.tmp)
        self.fake.install_script()
        self.t = 1000.0
        self.p = Poller({"CUBE001": self.plug}, self.log, clock=lambda: self.t)

    async def asyncTearDown(self):
        await self.plug.client.aclose()

    def events(self):
        return [r["event"] for r in self.log.tail(100)][::-1]

    async def test_enforces_latch_when_script_dead(self):
        self.fake.kvs["estop"] = "1"
        self.fake.scripts[1]["running"] = False
        self.fake.output = True                       # 스크립트가 멈춘 사이 켜짐
        await self.p.poll_one(self.plug)
        self.assertFalse(self.fake.output)
        self.assertTrue(self.fake.scripts[1]["running"], "스크립트를 다시 시작한다")
        self.assertIn("script_fault", self.events())

    async def test_restarts_stopped_script_even_when_off(self):
        """실기 회귀: 스크립트가 오류로 멈췄는데 전원이 꺼져 있어 아무도 다시 시작하지 않았다."""
        self.fake.kvs["estop"] = "1"
        self.fake.output = False
        self.fake.scripts[1]["running"] = False
        await self.p.poll_one(self.plug)
        self.assertTrue(self.fake.scripts[1]["running"])
        ev = [r for r in self.log.tail(20) if r["event"] == "script_restart"]
        self.assertEqual((ev[0]["reason"], ev[0]["result"]), ("멈춤", "ok"))
        self.fake.scripts[1]["running"] = False
        self.t += 10
        await self.p.poll_one(self.plug)
        self.assertFalse(self.fake.scripts[1]["running"], "60 초 안에는 다시 시작하지 않는다")
        self.t += 61
        await self.p.poll_one(self.plug)
        self.assertTrue(self.fake.scripts[1]["running"])

    async def test_restarts_on_memory_mismatch(self):
        self.fake.kvs["estop"] = "1"
        self.fake.script_estop = False
        self.fake.output = False
        await self.p.poll_one(self.plug)
        self.assertIn("Script.Stop", [m for m, _ in self.fake.calls])
        ev = [r for r in self.log.tail(20) if r["event"] == "script_restart"]
        self.assertEqual(ev[0]["reason"], "기억과 KVS 다름")

    async def test_unreachable_does_not_switch_anything(self):
        await self.p.poll_one(self.plug)
        self.fake.unreachable = True
        n = len(self.fake.calls)
        st = await self.p.poll_one(self.plug)
        self.assertFalse(st["reachable"])
        self.assertEqual(len(self.fake.calls), n, "연결이 안 되면 아무 명령도 없다(설계 C5)")
        self.fake.unreachable = False
        self.assertTrue(self.fake.output)
        ev = [r for r in self.log.tail(10) if r["event"] == "reachability"]
        self.assertFalse(ev[0]["reachable"])

    async def test_protection_logged_not_reverted(self):
        await self.p.poll_one(self.plug)
        self.fake.output = False
        self.fake.errors = ["overpower"]
        await self.p.poll_one(self.plug)
        prot = [r for r in self.log.tail(10) if r["event"] == "protection"]
        self.assertEqual(prot[0]["errors"], ["overpower"])
        self.assertFalse(self.fake.output, "보호 차단 뒤 자동으로 다시 켜지 않는다")

    async def test_power_change_and_summary(self):
        await self.p.poll_one(self.plug)
        self.fake.output = False
        self.fake.source = "button"
        self.t += 5
        await self.p.poll_one(self.plug)
        ch = [r for r in self.log.tail(10) if r["event"] == "power_changed"][0]
        self.assertEqual((ch["output"], ch["by"]), (False, "button"))
        self.assertEqual(self.events().count("state"), 1, "요약은 1 분에 한 번")
        self.t += 61
        await self.p.poll_one(self.plug)
        self.assertEqual(self.events().count("state"), 2)

    async def test_power_of_and_on_since(self):
        self.assertIsNone(self.p.power_of("CUBE001"), "아직 모르면 None")
        await self.p.poll_one(self.plug)
        self.assertEqual(self.p.power_of("CUBE001"), {"output": True, "estop": False, "on_since": None},
                         "처음 볼 때 켜져 있으면 언제 켜졌는지 모른다 — 유예를 걸지 않는다")
        self.fake.output = False
        self.t += 5
        await self.p.poll_one(self.plug)
        self.assertFalse(self.p.power_of("CUBE001")["output"])
        self.fake.output = True
        self.t += 5
        await self.p.poll_one(self.plug)
        self.assertEqual(self.p.power_of("CUBE001")["on_since"], self.t)
        self.fake.unreachable = True
        await self.p.poll_one(self.plug, force=True)
        self.assertIsNone(self.p.power_of("CUBE001"), "닿지 않으면 전원으로 판단하지 않는다")

    async def test_identity_mismatch_reported(self):
        self.fake.info["mac"] = "FFFFFFFFFFFF"
        st = await self.p.poll_one(self.plug)
        self.assertEqual(st["identity"], "mismatch")
        self.assertNotIn("Switch.GetStatus", [m for m, _ in self.fake.calls])


if __name__ == "__main__":
    unittest.main()
