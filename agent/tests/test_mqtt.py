# -*- coding: utf-8 -*-
import asyncio
import unittest

from fastapi.testclient import TestClient

from plugagent.app import create_app
from plugagent.config import PlugSpec
from plugagent.controller import IdentityMismatch, Latched, Plug
from plugagent.log import JsonlLog
from plugagent.mqtt import MqttLink, MqttRpc, MqttUnavailable
from plugagent.poller import Poller
from plugagent.shelly import ShellyClient, ShellyIdentityError, ShellyUnreachable

from .fake_broker import FakeBroker, topic_match
from .fake_shelly import FakeShelly
from .helpers import MAC, TmpDirMixin, make_settings

PREFIX = "device/helpai.cube/CUBE001/plug"


async def until(cond, timeout=2.0):
    t = 0.0
    while not cond():
        await asyncio.sleep(0.01)
        t += 0.01
        if t > timeout:
            raise AssertionError("조건이 오지 않음")


class Base(TmpDirMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.s = make_settings(self.tmp)
        self.log = JsonlLog(self.s.log_dir)
        self.fake = FakeShelly(mac=MAC)
        self.fake.install_script()
        self.broker = FakeBroker()
        self.broker.attach(PREFIX, self.fake)
        self.link = MqttLink(self.s, ["CUBE001"], self.log, client_factory=self.broker.factory, rpc_timeout=0.3)
        self.link.start()
        self.mq = MqttRpc(self.link, "CUBE001", MAC)
        self.lan = ShellyClient("192.168.0.50", transport=self.fake.transport())
        self.plug = Plug(PlugSpec(mac=MAC, cube="CUBE001", host="192.168.0.50"), self.s, self.log, self.lan, self.mq)

    async def asyncTearDown(self):
        self.link.stop()
        await self.lan.aclose()


class LinkTest(Base):
    async def test_connect_subscribes_per_cube_without_plus(self):
        c = self.broker.clients[0]
        self.assertTrue(self.link.connected)
        self.assertEqual(c.subs, [PREFIX + "/#"])
        self.assertEqual(c.auth, ("i-test0001", "brokerpw"))
        self.assertEqual(c.target, ("smartcubens.duckdns.org", 8443))
        self.assertIsNotNone(c.tls, "TLS 로 붙는다")
        self.assertTrue(c.client_id.startswith("i-test0001-plug-agent-"))

    async def test_rpc_roundtrip(self):
        r = await self.mq.rpc("Switch.GetStatus", {"id": 0})
        self.assertTrue(r["output"])
        req = [p for t, p in self.broker.published if t == PREFIX + "/rpc"][0]
        self.assertIn('"src":"%s/agent"' % PREFIX, req)

    async def test_identity_checked_by_src(self):
        self.fake.info["id"] = "shellyplugmg3-ffffffffffff"
        with self.assertRaises(ShellyIdentityError):
            await self.mq.rpc("Switch.GetStatus", {"id": 0})

    async def test_no_answer_times_out(self):
        self.broker.drop = True
        with self.assertRaises(MqttUnavailable):
            await self.mq.rpc("Switch.GetStatus", {"id": 0})
        self.assertEqual(self.link._pending, {})

    async def test_not_connected(self):
        self.broker.clients[0].drop_connection()
        await until(lambda: not self.link.connected)
        with self.assertRaises(MqttUnavailable):
            await self.mq.rpc("Switch.GetStatus", {"id": 0})

    async def test_disconnect_fails_pending(self):
        self.broker.drop = True
        task = asyncio.ensure_future(self.mq.rpc("Switch.GetStatus", {"id": 0}))
        await asyncio.sleep(0.05)
        self.broker.clients[0].drop_connection()
        with self.assertRaises(MqttUnavailable):
            await task

    async def test_refused_connect(self):
        b = FakeBroker()
        b.refuse = 5
        link = MqttLink(self.s, ["CUBE001"], self.log, client_factory=b.factory)
        link.start()
        self.assertFalse(link.connected)
        self.assertIn("거절", link.stats["last_error"])

    async def test_cache_online_status_events(self):
        self.broker.emit(PREFIX + "/online", "false")
        self.broker.emit(PREFIX + "/status/switch:0", {"id": 0, "output": True, "apower": 10})
        self.broker.emit(PREFIX + "/events/rpc", {"method": "NotifyStatus", "params": {"switch:0": {"output": False}}})
        self.broker.emit(PREFIX + "/events/rpc", {"method": "NotifyEvent", "params": {"events": [
            {"component": "script:1", "event": "estop", "data": {"latched": True, "by": "button"}}]}})
        await until(lambda: len(self.link.snapshot("CUBE001")["events"]) == 1)
        snap = self.link.snapshot("CUBE001")
        self.assertFalse(snap["online"])
        self.assertEqual(snap["switch"], {"id": 0, "output": False, "apower": 10})
        self.assertIn("plug_event", [r["event"] for r in self.log.tail(20)])

    async def test_other_cube_topics_ignored(self):
        self.broker.emit("device/helpai.cube/CUBE002/plug/online", "true")
        self.broker.emit("device/helpai.cube/CUBE001/public", "x")
        await asyncio.sleep(0.05)
        self.assertIsNone(self.link.snapshot("CUBE001")["online"])

    def test_topic_match_helper(self):
        self.assertTrue(topic_match("a/b/#", "a/b/c/d"))
        self.assertFalse(topic_match("a/+/c", "a/b/d"))


class TwoPathTest(Base):
    async def test_estop_goes_both_ways(self):
        r = await self.plug.estop("ui:a")
        self.assertTrue(r["ok"])
        self.assertEqual(sorted(r["paths"]), ["lan", "mqtt"])
        evals = [p for m, p in self.fake.calls if m == "Script.Eval" and p["code"].startswith("estop")]
        self.assertEqual(len(evals), 2)
        self.assertFalse(self.fake.output)

    async def test_estop_via_mqtt_when_lan_down(self):
        self.fake.unreachable = True       # LAN HTTP 만 막힌다(브로커 경로는 그대로)
        r = await self.plug.estop("ui:a")
        self.assertTrue(r["ok"])
        self.assertEqual(r["paths"], ["mqtt"])
        self.assertTrue(r["steps"]["lan"].startswith("error"))
        self.assertEqual(self.fake.kvs["estop"], "1")

    async def test_estop_via_lan_when_cloud_down(self):
        self.broker.drop = True
        r = await self.plug.estop("ui:a")
        self.assertEqual(r["paths"], ["lan"])

    async def test_estop_fails_when_both_down(self):
        self.fake.unreachable = True
        self.broker.drop = True
        with self.assertRaises(ShellyUnreachable):
            await self.plug.estop("ui:a")
        self.assertEqual(self.log.tail(1)[0]["result"], "fail")

    async def test_on_off_release_fall_back_to_mqtt(self):
        await self.plug.estop("ui:a")
        self.fake.unreachable = True
        with self.assertRaises(Latched):
            await self.plug.switch(True, "ui:a")
        r = await self.plug.release("ui:a")
        self.assertEqual((r["ok"], r["path"]), (True, "mqtt"))
        r = await self.plug.switch(True, "ui:a")
        self.assertEqual((r["ok"], r["path"]), (True, "mqtt"))
        self.assertTrue(self.fake.output)

    async def test_lan_identity_mismatch_still_estops_via_mqtt(self):
        self.lan_fake = FakeShelly(mac="112233445566")      # LAN 주소가 다른 기기를 가리킨다
        await self.lan.aclose()
        self.plug.client = self.lan = ShellyClient("192.168.0.50", transport=self.lan_fake.transport())
        r = await self.plug.estop("ui:a")
        self.assertEqual(r["paths"], ["mqtt"])
        self.assertFalse(self.fake.output)
        self.assertNotIn("Switch.Set", [m for m, _ in self.lan_fake.calls])
        with self.assertRaises(IdentityMismatch):
            await self.plug.switch(True, "ui:a")          # 켜기는 신원이 어긋나면 다른 경로로 넘어가지 않는다

    async def test_status_via_mqtt(self):
        self.fake.unreachable = True
        self.broker.emit(PREFIX + "/online", "true")
        await until(lambda: self.link.snapshot("CUBE001")["online"] is True)
        st = await self.plug.status()
        self.assertEqual(st["path"], "mqtt")
        self.assertFalse(st["lan"])
        self.assertEqual(st["cloud"], {"online": True, "link": True})


class PollerMqttTest(Base):
    async def test_throttles_mqtt_polls(self):
        t = [1000.0]
        p = Poller({"CUBE001": self.plug}, self.log, clock=lambda: t[0], mqtt_poll_s=30)
        self.fake.unreachable = True
        st = await p.poll_one(self.plug)
        self.assertEqual(st["path"], "mqtt")
        n = len(self.fake.calls)
        t[0] += 5
        await p.poll_one(self.plug)
        self.assertEqual(len(self.fake.calls), n, "30 초 안에는 MQTT 로 다시 묻지 않는다")
        await p.poll_one(self.plug, force=True)
        self.assertGreater(len(self.fake.calls), n)
        t[0] += 31
        m = len(self.fake.calls)
        await p.poll_one(self.plug)
        self.assertGreater(len(self.fake.calls), m)

    async def test_enforce_via_mqtt(self):
        p = Poller({"CUBE001": self.plug}, self.log, mqtt_poll_s=0)
        self.fake.unreachable = True
        self.fake.kvs["estop"] = "1"
        self.fake.scripts[1]["running"] = False
        self.fake.output = True
        await p.poll_one(self.plug)
        self.assertFalse(self.fake.output)
        fault = [r for r in self.log.tail(20) if r["event"] == "script_fault"][0]
        self.assertEqual(fault["steps"]["switch"], "ok via mqtt")

    async def test_cloud_online_change_logged(self):
        p = Poller({"CUBE001": self.plug}, self.log)
        self.broker.emit(PREFIX + "/online", "true")
        await until(lambda: self.link.snapshot("CUBE001")["online"] is True)
        await p.poll_one(self.plug)
        self.broker.emit(PREFIX + "/online", "false")
        await until(lambda: self.link.snapshot("CUBE001")["online"] is False)
        await p.poll_one(self.plug)
        ev = [r for r in self.log.tail(20) if r["event"] == "cloud_online"]
        self.assertEqual(ev[0]["online"], False)
        self.assertTrue(self.fake.output, "클라우드가 끊겨도 아무것도 끄지 않는다(C5)")


class AppMqttTest(TmpDirMixin, unittest.TestCase):
    def test_lifespan_starts_link_and_health(self):
        s = make_settings(self.tmp)
        log = JsonlLog(s.log_dir)
        broker = FakeBroker()
        link = MqttLink(s, ["CUBE001"], log, client_factory=broker.factory)
        app = create_app(s, {}, log, background=False, mqtt_link=link)
        with TestClient(app) as c:
            self.assertTrue(c.get("/health").json()["mqtt"]["connected"])
            self.assertTrue(c.get("/mqtt", headers={"X-Agent-Key": "k3y"}).json()["connected"])
        self.assertFalse(link.connected)


if __name__ == "__main__":
    unittest.main()
