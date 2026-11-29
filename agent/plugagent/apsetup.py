# -*- coding: utf-8 -*-
"""공장 AP 자동 설정 — 콘센트에 꽂기만 하면 플러그가 현장 Wi-Fi·MQTT·래치 스크립트까지 설정된다. 설계 §8-2 (단계 5b).

흐름 (플러그 하나)
  ① 전용 USB Wi-Fi 동글(PROVISION_IFACE)로 주변을 훑어 `ShellyPlugMG3-<…>` AP 를 찾는다
  ② 허용 목록(plugs.yaml)의 MAC 인 것만 — 이름 끝이 MAC 이면 접속 전에 거른다. 끝이 MAC 이 아니면
     접속해서 **읽기만**(GetDeviceInfo) 하고, 목록에 없으면 아무것도 쓰지 않고 나온다(이웃 기기 보호)
  ③ 동글로 그 AP 에 접속(임시 연결 프로필, autoconnect 끔, **기본 경로 안 바꿈**) → provision(--wifi 와 같음) → 재부팅
  ④ 연결 프로필을 지운다(성공·실패 상관없이)
  ⑤ 플러그가 현장 Wi-Fi 로 오면 자동 탐색이 LAN 에서 찾는다 → 신원 확인 → finalize(공장 AP 끄기) → 끝

젯슨 기존 네트워크 설정을 지키는 장치
  · PROVISION_IFACE 가 기본 경로(인터넷으로 나가는) 인터페이스면 거절한다
  · 연결 프로필은 `helpai-prov` 하나만, `ipv4.never-default yes` · `autoconnect no` · IPv6 끔, 끝나면 지운다
  · 현장 망이 공장 AP 망(192.168.33.0/24)과 겹치면 거절한다(경로가 꼬인다)
  · NetworkManager 가 그 동글을 관리하지 않으면(unmanaged) 바꾸지 않고 오류만 남긴다

상태는 /data/plug-agent/apsetup.json (MAC 별): pending → provisioned → done, 실패는 attempts 를 세고
AP_MAX_ATTEMPTS 를 넘으면 gave_up(화면에서 다시 시도).
"""
import asyncio
import ipaddress
import json
import os
import re
import time
from pathlib import Path
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

from .config import read_script
from .provision import ProvisionError, finalize, provision
from .shelly import ShellyClient, ShellyError

PROFILE = "helpai-prov"
AP_NET = ipaddress.ip_network("192.168.33.0/24")
MAC_TAIL = re.compile(r"([0-9A-Fa-f]{12})$")

Runner = Callable[[List[str], float], Awaitable[Tuple[int, str, str]]]


class ApSetupError(RuntimeError):
    pass


async def run_cmd(args: List[str], timeout: float = 60.0) -> Tuple[int, str, str]:
    p = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        p.kill()
        return 124, "", "timeout"
    return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def split_terse(line: str) -> List[str]:
    """nmcli -t 출력 한 줄. 구분자 ':' · 값 안의 ':' 와 '\\' 는 '\\' 로 이스케이프돼 있다."""
    out, cur, i = [], [], 0
    while i < len(line):
        c = line[i]
        if c == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if c == ":":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


def default_route_iface(path: str = "/proc/net/route") -> Optional[str]:
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            next(f, None)
            for line in f:
                p = line.split()
                if len(p) >= 8 and p[1] == "00000000" and p[7] == "00000000":
                    return p[0]
    except OSError:
        pass
    return None


class NmcliWifi:
    """nmcli 로 동글 하나만 다룬다."""

    def __init__(self, iface: str, run: Runner = run_cmd):
        self.iface = iface
        self.run = run

    async def _nm(self, *args, timeout: float = 60.0, check: bool = True) -> str:
        rc, out, err = await self.run(["nmcli", *args], timeout)
        if check and rc != 0:
            raise ApSetupError("nmcli %s 실패(%d): %s" % (" ".join(args[:3]), rc, (err or out).strip()[:160]))
        return out

    async def device_state(self) -> Optional[Tuple[str, str]]:
        out = await self._nm("-t", "-f", "DEVICE,TYPE,STATE", "device")
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) >= 3 and f[0] == self.iface:
                return f[1], f[2]
        return None

    async def scan(self) -> List[dict]:
        out = await self._nm("-t", "-f", "SSID,BSSID,SIGNAL,SECURITY", "device", "wifi", "list",
                             "ifname", self.iface, "--rescan", "yes", timeout=40)
        rows = []
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) >= 4 and f[0]:
                rows.append({"ssid": f[0], "bssid": f[1], "signal": int(f[2]) if f[2].isdigit() else None,
                             "security": f[3]})
        return rows

    async def cleanup(self):
        await self._nm("connection", "delete", PROFILE, check=False, timeout=20)

    async def connect_open(self, ssid: str):
        await self.cleanup()
        await self._nm("connection", "add", "type", "wifi", "ifname", self.iface, "con-name", PROFILE,
                       "ssid", ssid, "autoconnect", "no", "ipv4.method", "auto", "ipv4.never-default", "yes",
                       "ipv6.method", "disabled", timeout=20)
        await self._nm("-w", "45", "connection", "up", PROFILE, timeout=60)

    async def disconnect(self):
        await self._nm("connection", "down", PROFILE, check=False, timeout=20)
        await self.cleanup()


class ApSetup:
    def __init__(self, settings, plugs: Dict, log, store, wifi: Optional[NmcliWifi] = None,
                 client_factory: Optional[Callable[[str, Optional[str]], ShellyClient]] = None,
                 route_iface: Callable[[], Optional[str]] = default_route_iface, clock=time.time,
                 settle_s: float = 3.0):
        self.s = settings
        self.plugs = plugs                      # cube → Plug
        self.by_mac = {p.spec.mac: p for p in plugs.values()}
        self.log = log
        self.store = store
        self.wifi = wifi or NmcliWifi(settings.provision_iface)
        self.client_factory = client_factory or (lambda host, pw: ShellyClient(host, password=pw, timeout=6.0))
        self.route_iface = route_iface
        self.clock = clock
        self.settle_s = settle_s
        self.state: Dict[str, dict] = self._load()
        self.last_scan: Optional[float] = None
        self.last_error: Optional[str] = None
        self.seen: List[dict] = []
        self._lock = asyncio.Lock()
        self._task = None

    # ── 상태 파일 ──
    @property
    def path(self) -> Path:
        return self.s.data_dir / "apsetup.json"

    def _load(self) -> Dict[str, dict]:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def _st(self, mac: str) -> dict:
        return self.state.setdefault(mac, {"state": "pending", "attempts": 0})

    def _set(self, mac: str, **kw):
        st = self._st(mac)
        st.update(kw, at=self.clock())
        self._save()

    # ── 안전 확인 ──
    async def preflight(self):
        s = self.s
        if not s.provision_iface:
            raise ApSetupError("PROVISION_IFACE 가 비어 있다")
        if not s.site_wifi_ssid:
            raise ApSetupError("SITE_WIFI_SSID 가 비어 있다 — 플러그에 넣을 Wi-Fi 를 모른다")
        if self.route_iface() == s.provision_iface:
            raise ApSetupError("%s 는 기본 경로(인터넷) 인터페이스다 — 설정 전용 동글을 따로 꽂을 것" % s.provision_iface)
        for n in s.discovery_subnets:
            if ipaddress.ip_network(n, strict=False).overlaps(AP_NET):
                raise ApSetupError("현장 망 %s 가 공장 AP 망 %s 와 겹친다" % (n, AP_NET))
        dev = await self.wifi.device_state()
        if dev is None:
            raise ApSetupError("인터페이스 %s 가 없다(동글을 꽂았는지)" % s.provision_iface)
        typ, state = dev
        if typ != "wifi":
            raise ApSetupError("%s 는 Wi-Fi 가 아니다(%s)" % (s.provision_iface, typ))
        if state == "unmanaged":
            raise ApSetupError("NetworkManager 가 %s 를 관리하지 않는다(unmanaged) — 젯슨 설정은 바꾸지 않으므로 손으로 확인" %
                               s.provision_iface)

    # ── 할 일이 있나 ──
    def wanted(self) -> List[str]:
        """LAN 에서 아직 확인되지 않은(=AP 로 떠 있을 수 있는) 허용 목록 MAC."""
        out = []
        for mac, plug in self.by_mac.items():
            st = self._st(mac)
            if st["state"] == "gave_up":
                continue
            if st["state"] == "provisioned":
                continue                         # 재부팅 뒤 LAN 에 오기를 기다리는 중
            if plug.client is not None and plug.identity_ok:
                continue
            out.append(mac)
        return out

    def match(self, ssid: str) -> Tuple[Optional[str], bool]:
        """(MAC, 이름으로 확정됐는지). 접두가 다르면 (None, False)."""
        if not ssid.startswith(self.s.ap_ssid_prefix):
            return None, False
        m = MAC_TAIL.search(ssid[len(self.s.ap_ssid_prefix):])
        if m:
            return m.group(1).upper(), True
        return None, True                         # Shelly AP 이지만 이름으로는 MAC 을 모름 → 읽어서 확인

    # ── 한 번 ──
    async def tick(self) -> List[str]:
        """플러그 한 대씩. 돌려주는 값: 이번에 처리한 MAC."""
        async with self._lock:
            done = await self._finalize_ready()
            self._expire()
            want = self.wanted()
            if not want:
                return done
            now = self.clock()
            if self.last_scan is not None and now - self.last_scan < self.s.ap_scan_every_s:
                return done
            self.last_scan = now
            try:
                await self.preflight()
                rows = await self.wifi.scan()
                self.last_error = None
            except ApSetupError as e:
                if str(e) != self.last_error:
                    self.log.write("ap_setup_error", error=str(e))
                self.last_error = str(e)
                return done
            self.seen = [r for r in rows if r["ssid"].startswith(self.s.ap_ssid_prefix)]
            for r in sorted(self.seen, key=lambda r: -(r["signal"] or 0)):
                mac, is_shelly = self.match(r["ssid"])
                if not is_shelly:
                    continue
                if mac is not None and mac not in want:
                    continue                      # 허용 목록 밖(또는 이미 끝난) 플러그 — 접속하지 않는다
                if "WPA" in (r.get("security") or "").upper():
                    self.log.write("ap_skip", ssid=r["ssid"], reason="암호가 걸린 AP(공장 초기 아님?)")
                    continue
                got = await self._provision_one(r["ssid"], mac, want)
                if got:
                    done.append(got)
                    break                         # 한 번에 한 대
            return done

    async def _provision_one(self, ssid: str, mac: Optional[str], want: List[str]) -> Optional[str]:
        self.log.write("ap_found", ssid=ssid, mac=mac)
        try:
            await self.wifi.connect_open(ssid)
        except ApSetupError as e:
            self.log.write("ap_connect_fail", ssid=ssid, error=str(e))
            if mac:
                self._fail(mac, "AP 접속 실패: %s" % e)
            await self.wifi.disconnect()
            return None
        c = self.client_factory(self.s.ap_host, None)
        try:
            await asyncio.sleep(self.settle_s)
            info = await c.rpc("Shelly.GetDeviceInfo") or {}
            real = str(info.get("mac", "")).replace(":", "").upper()
            if real not in want:
                self.log.write("ap_skip", ssid=ssid, mac=real, reason="허용 목록 밖 — 아무것도 쓰지 않음")
                return None
            mac = real
            plug = self.by_mac[mac]
            code, ver = read_script(self.s.script_path)
            c.password = self.store.get(mac)
            res = await provision(c, self.s, plug.spec, code, ver, self.store, set_wifi=True, reboot=True)
            self._set(mac, state="provisioned", provisioned_at=self.clock(), error=None, ssid=ssid)
            self.log.write("ap_provisioned", cube=plug.cube, mac=mac, ssid=ssid, script_ver=ver,
                           steps=len(res["steps"]), rebooted=res["rebooted"])
            return mac
        except (ShellyError, ProvisionError, OSError) as e:
            if mac:
                self._fail(mac, str(e))
            self.log.write("ap_provision_fail", ssid=ssid, mac=mac, error=str(e)[:200])
            return None
        finally:
            await c.aclose()
            await self.wifi.disconnect()

    def _fail(self, mac: str, why: str):
        st = self._st(mac)
        n = st.get("attempts", 0) + 1
        gave_up = n >= self.s.ap_max_attempts
        self._set(mac, state="gave_up" if gave_up else "pending", attempts=n, error=why[:200])
        if gave_up:
            plug = self.by_mac.get(mac)
            self.log.write("ap_gave_up", cube=plug.cube if plug else None, mac=mac, attempts=n, error=why[:200])

    def _expire(self):
        """설정했는데 LAN 에 안 나타남 — Wi-Fi 이름·비밀번호가 틀렸을 수 있다. 다시 AP 로 뜨면 재시도."""
        now = self.clock()
        for mac, st in list(self.state.items()):
            if st.get("state") == "provisioned" and now - st.get("provisioned_at", now) > self.s.ap_lan_timeout_s:
                self.log.write("ap_lan_timeout", mac=mac, after_s=round(now - st["provisioned_at"]))
                self._fail(mac, "설정 뒤 %d 초 안에 LAN 에 나타나지 않음(현장 Wi-Fi 이름·비밀번호?)" % self.s.ap_lan_timeout_s)

    async def _finalize_ready(self) -> List[str]:
        done = []
        for mac, st in list(self.state.items()):
            if st.get("state") != "provisioned":
                continue
            plug = self.by_mac.get(mac)
            if plug is None or plug.client is None:
                continue
            try:
                if not plug.identity_ok:
                    await plug.verify_identity()
                r = await finalize(plug.client, plug.spec)
            except (ShellyError, ProvisionError, Exception) as e:   # noqa: BLE001 — 다음 차례에 다시
                st["last_finalize_error"] = str(e)[:160]
                continue
            self._set(mac, state="done", attempts=0, error=None, done_at=self.clock())
            self.log.write("ap_finalized", cube=plug.cube, mac=mac, host=plug.client.host, sta_ip=r.get("sta_ip"))
            done.append(mac)
        return done

    def retry(self, mac: str):
        self._set(mac, state="pending", attempts=0, error=None)

    def table(self) -> dict:
        rows = []
        for cube, plug in sorted(self.plugs.items()):
            st = dict(self.state.get(plug.spec.mac) or {"state": "pending", "attempts": 0})
            st.update(cube=cube, mac=plug.spec.mac, on_lan=bool(plug.client is not None and plug.identity_ok))
            rows.append(st)
        return {"enabled": True, "iface": self.s.provision_iface, "last_scan": self.last_scan,
                "error": self.last_error, "aps": self.seen, "plugs": rows}

    # ── 반복 ──
    async def run(self):
        try:
            await self.wifi.cleanup()             # 지난번에 남은 임시 프로필
        except Exception:   # noqa: BLE001
            pass
        while True:
            try:
                await self.tick()
            except Exception as e:   # noqa: BLE001
                self.log.write("ap_setup_error", error=str(e)[:200])
            await asyncio.sleep(min(10.0, self.s.ap_scan_every_s))

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self.run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        try:
            await self.wifi.disconnect()
        except Exception:   # noqa: BLE001
            pass
