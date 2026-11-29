# -*- coding: utf-8 -*-
import ipaddress
import json
import unittest

from fastapi.testclient import TestClient

from plugagent.app import create_app
from plugagent.config import PlugSpec
from plugagent.controller import Plug
from plugagent.discovery import Discovery, check_subnets, probe, read_arp
from plugagent.log import JsonlLog
from plugagent.poller import Poller
from plugagent.provision import PasswordStore
from plugagent.shelly import ShellyClient

from .fake_shelly import FakeLan, FakeShelly
from .helpers import MAC, TmpDirMixin, make_settings

NET = [ipaddress.ip_network("192.168.0.0/28")]       # .1 ~ .14

ARP_TEXT = """IP address       HW type     Flags       HW address            Mask     Device
192.168.0.7      0x1         0x2         a0:b1:c2:d3:e4:f5     *        wlan0
192.168.0.9      0x1         0x0         00:00:00:00:00:00     *        wlan0
192.168.0.12     0x1         0x2         11:22:33:44:55:66     *        eth0
"""


class PureTest(TmpDirMixin, unittest.TestCase):
    def test_read_arp(self):
        p = self.tmp / "arp"
        p.write_text(ARP_TEXT, encoding="ascii")
        self.assertEqual(read_arp(str(p)), {"A0B1C2D3E4F5": "192.168.0.7", "112233445566": "192.168.0.12"})
        self.assertEqual(read_arp(str(self.tmp / "none")), {})

    def test_check_subnets(self):
        self.assertEqual(check_subnets(["192.168.0.0/24", " 10.0.4.0/22 "])[1].prefixlen, 22)
        for bad in ["8.8.8.0/24", "10.0.0.0/16", "127.0.0.0/24", "fd00::/120"]:
            with self.assertRaises(ValueError, msg=bad):
                check_subnets([bad])


class DiscoveryTest(TmpDirMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.s = make_settings(self.tmp)
        self.log = JsonlLog(self.s.log_dir)
        self.lan = FakeLan()
        self.dev = FakeShelly(mac=MAC)
        self.dev.install_script()
        self.dev.info["auth_en"] = True
        self.arp = {}
        self.t = [1000.0]
        self.store = PasswordStore(self.s.secrets_dir)
        self.plug = Plug(PlugSpec(mac=MAC, cube="CUBE001"), self.s, self.log)
        self.plugs = {"CUBE001": self.plug}
        self.d = Discovery(self.s, self.plugs, self.log, self.store, subnets=NET, transport=self.lan.transport(),
                           arp_reader=lambda: dict(self.arp), clock=lambda: self.t[0])

    async def asyncTearDown(self):
        if self.plug.client is not None:
            await self.plug.client.aclose()

    def events(self, name):
        return [r for r in self.log.tail(200) if r["event"] == name]

    async def test_probe(self):
        self.lan.devices["192.168.0.5"] = self.dev
        self.lan.other["192.168.0.6"] = (200, '{"hello": "router"}')
        self.lan.other["192.168.0.8"] = (200, "<html>")
        import httpx
        async with httpx.AsyncClient(transport=self.lan.transport()) as h:
            f = await probe(h, "192.168.0.5")
            self.assertEqual((f.mac, f.model, f.auth_en), (MAC, "S3PL-30110EU", True))
            for host in ("192.168.0.6", "192.168.0.8", "192.168.0.9"):
                self.assertIsNone(await probe(h, host))

    async def test_sweep_finds_plug_and_creates_lan_path(self):
        self.lan.devices["192.168.0.11"] = self.dev
        changed = await self.d.run_once()
        self.assertEqual(changed, ["CUBE001"])
        self.assertEqual(self.plug.client.host, "192.168.0.11")
        self.assertEqual(self.events("discovered")[0]["via"], "sweep")
        st = await self.plug.status()
        self.assertEqual((st["path"], st["host"]), ("lan", "192.168.0.11"))
        saved = json.loads((self.s.data_dir / "hosts.json").read_text(encoding="utf-8"))
        self.assertEqual(saved[MAC]["host"], "192.168.0.11")

    async def test_arp_hint_avoids_sweep(self):
        self.lan.devices["192.168.0.7"] = self.dev
        self.arp[MAC] = "192.168.0.7"
        await self.d.run_once()
        self.assertEqual(self.plug.client.host, "192.168.0.7")
        self.assertIsNone(self.d.last_sweep, "ARP 로 찾았으면 훑지 않는다")
        self.assertEqual(len(self.lan.hits), 1)

    async def test_cache_used_after_restart(self):
        (self.s.data_dir).mkdir(parents=True, exist_ok=True)
        (self.s.data_dir / "hosts.json").write_text(json.dumps({MAC: {"host": "192.168.0.3"}}), encoding="utf-8")
        d = Discovery(self.s, self.plugs, self.log, self.store, subnets=NET, transport=self.lan.transport(),
                      arp_reader=dict)
        self.lan.devices["192.168.0.3"] = self.dev
        await d.run_once()
        self.assertEqual(self.events("discovered")[0]["via"], "cache")

    async def test_ip_changed_after_dhcp(self):
        self.lan.devices["192.168.0.4"] = self.dev
        await self.d.run_once()
        del self.lan.devices["192.168.0.4"]
        self.lan.devices["192.168.0.13"] = self.dev          # 공유기가 다른 주소를 줌
        self.t[0] += 400
        changed = await self.d.run_once()
        self.assertEqual(changed, ["CUBE001"])
        self.assertEqual(self.plug.client.host, "192.168.0.13")
        self.assertFalse(self.plug.identity_ok, "새 주소에서는 신원부터 다시")
        self.assertEqual(self.events("discovered")[0]["old"], "192.168.0.4")

    async def test_wrong_mac_or_model_not_used(self):
        stranger = FakeShelly(mac="112233445566", dev_id="shellyplugmg3-112233445566")
        self.lan.devices["192.168.0.2"] = stranger
        self.arp[MAC] = "192.168.0.2"                          # ARP 가 틀린 주소를 가리켜도
        other_model = FakeShelly(mac=MAC, model="SNPL-00112EU")
        self.lan.devices["192.168.0.10"] = other_model
        self.assertEqual(await self.d.run_once(), [])
        self.assertIsNone(self.plug.client)
        unk = self.events("unknown_device")
        self.assertEqual([u["mac"] for u in unk], ["112233445566"])
        self.assertEqual(self.d.table()["missing"], ["CUBE001"])

    async def test_sweep_throttled(self):
        await self.d.run_once()
        n = len(self.lan.hits)
        self.t[0] += 60
        await self.d.run_once()
        self.assertEqual(len(self.lan.hits), n, "300 초 안에는 다시 훑지 않는다")
        self.t[0] += 300
        await self.d.run_once()
        self.assertGreater(len(self.lan.hits), n)

    async def test_only_needed_plugs(self):
        self.lan.devices["192.168.0.4"] = self.dev
        await self.d.run_once()
        self.d.needs = lambda cube: False
        n = len(self.lan.hits)
        self.assertEqual(await self.d.run_once(), [])
        self.assertEqual(len(self.lan.hits), n)

    async def test_unprovisioned_flagged(self):
        self.dev.info["auth_en"] = False
        self.lan.devices["192.168.0.4"] = self.dev
        await self.d.run_once()
        self.assertEqual(len(self.events("needs_provision")), 1)

    async def test_uses_stored_password(self):
        self.store.get_or_create(MAC)
        self.lan.devices["192.168.0.4"] = self.dev
        await self.d.run_once()
        self.assertEqual(self.plug.client.password, self.store.get(MAC))

    async def test_poller_and_discovery_recover_lan(self):
        """LAN 주소가 바뀌어 닿지 않음 → 감시가 표시 → 탐색이 새 주소로 → 다시 LAN."""
        self.lan.devices["192.168.0.4"] = self.dev
        await self.d.run_once()
        p = Poller(self.plugs, self.log, clock=lambda: self.t[0])
        self.d.needs = lambda cube: (p.last.get(cube) or {}).get("path") != "lan"
        self.assertEqual((await p.poll_one(self.plug))["path"], "lan")
        del self.lan.devices["192.168.0.4"]
        self.lan.devices["192.168.0.14"] = self.dev
        st = await p.poll_one(self.plug)
        self.assertFalse(st["reachable"])
        self.t[0] += 400
        await self.d.run_once()
        self.assertEqual((await p.poll_one(self.plug, force=True))["path"], "lan")


class DiscoveryApiTest(TmpDirMixin, unittest.TestCase):
    def test_endpoints(self):
        s = make_settings(self.tmp)
        log = JsonlLog(s.log_dir)
        lan = FakeLan()
        dev = FakeShelly(mac=MAC)
        lan.devices["192.168.0.4"] = dev
        plug = Plug(PlugSpec(mac=MAC, cube="CUBE001"), s, log)
        d = Discovery(s, {"CUBE001": plug}, log, PasswordStore(s.secrets_dir), subnets=NET,
                      transport=lan.transport(), arp_reader=dict)
        app = create_app(s, {"CUBE001": plug}, log, background=False, discovery=d)
        with TestClient(app) as c:
            K = {"X-Agent-Key": "k3y"}
            r = c.post("/discovery/sweep", headers=K).json()
            self.assertEqual(r["changed"], ["CUBE001"])
            row = r["devices"][0]
            self.assertEqual((row["cube"], row["allowed"], row["host"]), ("CUBE001", True, "192.168.0.4"))
            self.assertTrue(c.get("/discovery", headers=K).json()["enabled"])
            self.assertEqual(c.get("/discovery").status_code, 401)


if __name__ == "__main__":
    unittest.main()
