# -*- coding: utf-8 -*-
import json
import sys
import unittest

import httpx
from fastapi.testclient import TestClient

from plugagent.app import create_app
from plugagent.apsetup import PROFILE, ApSetup, NmcliWifi, default_route_iface, run_cmd, split_terse
from plugagent.config import PlugSpec
from plugagent.controller import Plug
from plugagent.discovery import Discovery
from plugagent.log import JsonlLog
from plugagent.provision import PasswordStore
from plugagent.shelly import ShellyClient

from .fake_shelly import FakeLan, FakeShelly
from .helpers import MAC, TmpDirMixin, make_settings

SSID = "ShellyPlugMG3-" + MAC


def esc(s):
    return s.replace("\\", "\\\\").replace(":", "\\:")


class FakeNmcli:
    """nmcli 흉내: 장치 목록 · wifi list · connection add/up/down/delete."""

    def __init__(self):
        self.devices = [("wlan0", "wifi", "connected"), ("wlan1", "wifi", "disconnected"), ("eth0", "ethernet", "connected")]
        self.aps = []                    # dict(ssid, bssid, signal, security)
        self.profiles = {}               # name → args
        self.connected = None            # 동글이 붙은 SSID
        self.fail_up = set()
        self.calls = []

    async def run(self, args, timeout):
        self.calls.append(args)
        a = args[1:]
        if a[:4] == ["-t", "-f", "DEVICE,TYPE,STATE", "device"]:
            return 0, "\n".join(":".join(d) for d in self.devices) + "\n", ""
        if a[:3] == ["-t", "-f", "SSID,BSSID,SIGNAL,SECURITY"]:
            return 0, "".join("%s:%s:%s:%s\n" % (esc(x["ssid"]), esc(x["bssid"]), x["signal"], x["security"])
                              for x in self.aps), ""
        if a[:2] == ["connection", "delete"]:
            return (0, "", "") if self.profiles.pop(a[2], None) is not None else (10, "", "unknown connection")
        if a[:2] == ["connection", "add"]:
            name = a[a.index("con-name") + 1]
            self.profiles[name] = a
            return 0, "", ""
        if a[:4] == ["-w", "45", "connection", "up"]:
            prof = self.profiles[a[4]]
            ssid = prof[prof.index("ssid") + 1]
            if ssid in self.fail_up:
                return 4, "", "Activation failed"
            self.connected = ssid
            return 0, "", ""
        if a[:2] == ["connection", "down"]:
            self.connected = None
            return 0, "", ""
        return 2, "", "unexpected %s" % args

    def ap(self, ssid, security="", signal=70):
        self.aps.append({"ssid": ssid, "bssid": "AA:BB:CC:DD:EE:01", "signal": signal, "security": security})


class Base(TmpDirMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.s = make_settings(self.tmp, provision_iface="wlan1", site_wifi_ssid="farm", site_wifi_pass="wifipw",
                               ap_scan_every_s=60, ap_lan_timeout_s=600)
        self.log = JsonlLog(self.s.log_dir)
        self.store = PasswordStore(self.s.secrets_dir)
        self.nm = FakeNmcli()
        self.lan = FakeLan()
        self.dev = FakeShelly(mac=MAC)                   # 공장 초기: 인증 없음, 스크립트 없음
        self.ap_devices = {SSID: self.dev}
        self.t = [1000.0]
        self.plug = Plug(PlugSpec(mac=MAC, cube="CUBE001"), self.s, self.log)
        self.plugs = {"CUBE001": self.plug}
        self.ap = ApSetup(self.s, self.plugs, self.log, self.store, wifi=NmcliWifi("wlan1", run=self.nm.run),
                          client_factory=self.client, route_iface=lambda: "eth0", clock=lambda: self.t[0], settle_s=0)
        self.disc = Discovery(self.s, self.plugs, self.log, self.store, subnets=[], transport=self.lan.transport(),
                              arp_reader=dict, clock=lambda: self.t[0])

    def client(self, host, pw):
        def h(request):
            if request.url.host == "192.168.33.1":
                dev = self.ap_devices.get(self.nm.connected)
                if dev is None:
                    raise httpx.ConnectError("not on AP", request=request)
                return dev.transport().handle_request(request)
            return self.lan.transport().handle_request(request)
        return ShellyClient(host, password=pw, transport=httpx.MockTransport(h))

    async def asyncTearDown(self):
        if self.plug.client is not None:
            await self.plug.client.aclose()

    def events(self, name):
        return [r for r in self.log.tail(300) if r["event"] == name]

    def nm_cmds(self):
        return [" ".join(c[1:]) for c in self.nm.calls]


class FlowTest(Base):
    async def test_full_flow_plug_in_to_done(self):
        self.nm.ap(SSID)
        self.assertEqual(await self.ap.tick(), [MAC])
        # 플러그에 설정이 들어갔다
        self.assertEqual(self.dev.config["WiFi.SetConfig"][0]["config"]["sta"]["ssid"], "farm")
        self.assertTrue(self.dev.info["auth_en"])
        self.assertEqual(self.dev.rebooted, 1)
        self.assertEqual(self.ap.state[MAC]["state"], "provisioned")
        # 젯슨 네트워크를 지키는 연결 프로필
        add = [c for c in self.nm.calls if c[1:3] == ["connection", "add"]][0]
        for k, v in (("autoconnect", "no"), ("ipv4.never-default", "yes"), ("ifname", "wlan1"), ("ssid", SSID)):
            self.assertEqual(add[add.index(k) + 1], v)
        self.assertNotIn(PROFILE, self.nm.profiles, "끝나면 임시 프로필을 지운다")
        self.assertIsNone(self.nm.connected)
        # 플러그가 현장 Wi-Fi 로 와서 LAN 에서 찾음 → 다음 차례에 AP 끄기
        self.lan.devices["192.168.0.20"] = self.dev
        self.disc.subnets = []
        self.dev.info["auth_en"] = True
        self.disc.arp_reader = lambda: {MAC: "192.168.0.20"}
        await self.disc.run_once()
        self.t[0] += 5
        self.assertEqual(await self.ap.tick(), [MAC])
        self.assertEqual(self.ap.state[MAC]["state"], "done")
        self.assertEqual(self.dev.config["WiFi.SetConfig"][-1], {"config": {"ap": {"enable": False}}})
        self.assertEqual(len(self.events("ap_finalized")), 1)
        saved = json.loads((self.s.data_dir / "apsetup.json").read_text(encoding="utf-8"))
        self.assertEqual(saved[MAC]["state"], "done")

    async def test_no_scan_when_plug_already_on_lan(self):
        self.plug.client = self.client("192.168.0.20", None)
        self.plug.identity_ok = True
        self.nm.ap(SSID)
        await self.ap.tick()
        self.assertFalse(any("wifi" in c for c in self.nm_cmds()))

    async def test_scan_throttled(self):
        await self.ap.tick()
        n = len(self.nm.calls)
        self.t[0] += 30
        await self.ap.tick()
        self.assertEqual(len(self.nm.calls), n)
        self.t[0] += 31
        await self.ap.tick()
        self.assertGreater(len(self.nm.calls), n)


class SafetyTest(Base):
    async def assert_refused(self, msg_part):
        await self.ap.tick()
        err = self.events("ap_setup_error")
        self.assertTrue(err and msg_part in err[0]["error"], err)
        self.assertFalse(any("wifi list" in c for c in self.nm_cmds()), "거절하면 훑지도 않는다")

    async def test_refuses_default_route_iface(self):
        self.ap.route_iface = lambda: "wlan1"
        await self.assert_refused("기본 경로")

    async def test_refuses_unmanaged(self):
        self.nm.devices[1] = ("wlan1", "wifi", "unmanaged")
        await self.assert_refused("unmanaged")

    async def test_refuses_missing_iface(self):
        self.nm.devices.pop(1)
        await self.assert_refused("없다")

    async def test_refuses_overlapping_subnet(self):
        self.s.discovery_subnets = ["192.168.33.0/24"]
        await self.assert_refused("겹친다")

    async def test_refuses_without_site_wifi(self):
        self.s.site_wifi_ssid = ""
        await self.assert_refused("SITE_WIFI_SSID")

    async def test_other_mac_never_connected(self):
        self.nm.ap("ShellyPlugMG3-112233445566")
        await self.ap.tick()
        self.assertFalse(any("connection add" in c for c in self.nm_cmds()))

    async def test_unparseable_name_read_only(self):
        stranger = FakeShelly(mac="112233445566")
        self.ap_devices = {"ShellyPlugMG3-kitchen": stranger}
        self.nm.ap("ShellyPlugMG3-kitchen")
        self.assertEqual(await self.ap.tick(), [])
        self.assertEqual([m for m, _ in stranger.calls], ["Shelly.GetDeviceInfo"], "읽기만 하고 나온다")
        self.assertNotIn(PROFILE, self.nm.profiles)
        self.assertEqual(self.events("ap_skip")[0]["mac"], "112233445566")

    async def test_secured_ap_skipped(self):
        self.nm.ap(SSID, security="WPA2")
        await self.ap.tick()
        self.assertFalse(any("connection add" in c for c in self.nm_cmds()))

    async def test_non_shelly_ignored(self):
        self.nm.ap("iptime-5G")
        self.nm.ap("ShellyPlus1-AABBCCDDEEFF")
        await self.ap.tick()
        self.assertFalse(any("connection add" in c for c in self.nm_cmds()))


class FailureTest(Base):
    async def test_provision_failure_counts_and_gives_up(self):
        self.dev.info["model"] = "SNPL-00112EU"          # provision 이 거절
        self.nm.ap(SSID)
        for i in range(3):
            self.t[0] += 61
            await self.ap.tick()
            self.assertNotIn(PROFILE, self.nm.profiles, "실패해도 프로필을 지운다")
        self.assertEqual(self.ap.state[MAC]["state"], "gave_up")
        self.assertEqual(self.ap.state[MAC]["attempts"], 3)
        self.assertEqual(len(self.events("ap_gave_up")), 1)
        n = len(self.nm.calls)
        self.t[0] += 61
        await self.ap.tick()
        self.assertEqual(len(self.nm.calls), n, "포기한 뒤에는 훑지 않는다")
        self.ap.retry(MAC)
        self.assertEqual(self.ap.state[MAC], {**self.ap.state[MAC], "state": "pending", "attempts": 0})

    async def test_connect_failure(self):
        self.nm.fail_up.add(SSID)
        self.nm.ap(SSID)
        await self.ap.tick()
        self.assertEqual(self.ap.state[MAC]["attempts"], 1)
        self.assertNotIn(PROFILE, self.nm.profiles)
        self.assertEqual(self.dev.calls, [])

    async def test_lan_timeout_counts_as_failure(self):
        self.nm.ap(SSID)
        await self.ap.tick()
        self.assertEqual(self.ap.state[MAC]["state"], "provisioned")
        self.nm.aps.clear()                                # 플러그가 AP 로도 안 보임
        self.t[0] += 601
        await self.ap.tick()
        st = self.ap.state[MAC]
        self.assertEqual((st["state"], st["attempts"]), ("pending", 1))
        self.assertIn("Wi-Fi", st["error"])

    async def test_wrong_wifi_password_retries_then_gives_up(self):
        """현장 Wi-Fi 비밀번호가 틀리면 플러그는 계속 AP 로 남는다 → 다시 설정 → 횟수를 넘으면 포기."""
        self.nm.ap(SSID)
        for _ in range(4):
            await self.ap.tick()
            self.t[0] += 601
        self.assertEqual(self.ap.state[MAC]["state"], "gave_up")
        self.assertEqual(len(self.events("ap_provisioned")), 3)
        self.assertEqual(len(self.events("ap_lan_timeout")), 3)

    async def test_state_survives_restart(self):
        self.nm.ap(SSID)
        await self.ap.tick()
        again = ApSetup(self.s, self.plugs, self.log, self.store, wifi=NmcliWifi("wlan1", run=self.nm.run),
                        client_factory=self.client, route_iface=lambda: "eth0", clock=lambda: self.t[0])
        self.assertEqual(again.state[MAC]["state"], "provisioned")


class PureTest(TmpDirMixin, unittest.IsolatedAsyncioTestCase):
    def test_split_terse(self):
        self.assertEqual(split_terse(r"My\:Net:AA\:BB\:CC:70:WPA2"), ["My:Net", "AA:BB:CC", "70", "WPA2"])
        self.assertEqual(split_terse(r"a\\b::"), ["a\\b", "", ""])

    def test_default_route_iface(self):
        p = self.tmp / "route"
        p.write_text("Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
                     "wlan0\t0000A8C0\t00000000\t0001\t0\t0\t600\t00FFFFFF\t0\t0\t0\n"
                     "eth0\t00000000\t0100A8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0\n", encoding="ascii")
        self.assertEqual(default_route_iface(str(p)), "eth0")
        self.assertIsNone(default_route_iface(str(self.tmp / "none")))

    async def test_run_cmd(self):
        rc, out, _ = await run_cmd([sys.executable, "-c", "print('hi')"], 10)
        self.assertEqual((rc, out.strip()), (0, "hi"))
        rc, _, err = await run_cmd([sys.executable, "-c", "import time; time.sleep(5)"], 0.3)
        self.assertEqual((rc, err), (124, "timeout"))


class ApiTest(TmpDirMixin, unittest.TestCase):
    def test_endpoints(self):
        s = make_settings(self.tmp, provision_iface="wlan1", site_wifi_ssid="farm")
        log = JsonlLog(s.log_dir)
        plug = Plug(PlugSpec(mac=MAC, cube="CUBE001"), s, log)
        nm = FakeNmcli()
        ap = ApSetup(s, {"CUBE001": plug}, log, PasswordStore(s.secrets_dir), wifi=NmcliWifi("wlan1", run=nm.run),
                     route_iface=lambda: "eth0")
        ap._fail(MAC, "x")
        ap._fail(MAC, "x")
        ap._fail(MAC, "x")
        app = create_app(s, {"CUBE001": plug}, log, background=False, apsetup=ap)
        K = {"X-Agent-Key": "k3y"}
        with TestClient(app) as c:
            self.assertEqual(c.get("/apsetup", headers=K).json()["plugs"][0]["state"], "gave_up")
            r = c.post("/apsetup/CUBE001/retry", headers=K).json()
            self.assertEqual(r["plugs"][0]["state"], "pending")
            self.assertEqual(c.post("/apsetup/CUBE009/retry", headers=K).status_code, 404)


if __name__ == "__main__":
    unittest.main()
