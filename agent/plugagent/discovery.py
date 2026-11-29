# -*- coding: utf-8 -*-
"""LAN 자동 탐색 — 플러그 주소를 사람이 적지 않아도 MAC 으로 찾는다. 설계 §4-2 `discovery`.

찾는 순서 (싼 것부터)
  ① 지난번 주소 (`/data/plug-agent/hosts.json`)   ② plugs.yaml 의 host(있으면, 힌트일 뿐)
  ③ ARP 표(`/proc/net/arp`, host 망이라 젯슨 자신의 표) 에서 MAC → IP
  ④ 서브넷 훑기: 사설망 /22 이하만, 각 주소에 `GET /shelly` (인증 없이 id·mac·model·auth_en 을 준다)
각 후보는 `GET /shelly` 로 **MAC·기종을 확인한 뒤에만** 쓴다. 진짜 신원 확인은 그 뒤 Plug.verify_identity(인증 RPC)가 또 한다.

mDNS 대신 이 방식을 쓰는 이유: 컨테이너에서 멀티캐스트·.local 이름 풀이가 환경마다 달라 믿기 어렵다.
ARP + `/shelly` 는 추가 패키지 없이 host 망 컨테이너에서 그대로 된다.

허용 목록에 없는 Shelly 도 기록해 둔다(`unknown`) — 현장 설정 때 MAC 을 plugs.yaml 에 옮겨 적기 좋게. 손대지는 않는다.
"""
import asyncio
import ipaddress
import json
import os
import re
import socket
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

import httpx

from .config import norm_mac
from .shelly import ShellyClient

PROBE_TIMEOUT_S = 0.8
SWEEP_CONCURRENCY = 48
MAX_SWEEP_HOSTS = 1024          # /22
ARP_LINE = re.compile(r"^(\d+\.\d+\.\d+\.\d+)\s+\S+\s+(0x\w+)\s+([0-9a-fA-F:]{17})\s")


@dataclass
class Found:
    host: str
    mac: str
    model: Optional[str] = None
    id: Optional[str] = None
    gen: Optional[int] = None
    app: Optional[str] = None
    auth_en: Optional[bool] = None
    seen_at: Optional[float] = None
    via: Optional[str] = None


def read_arp(path: str = "/proc/net/arp") -> Dict[str, str]:
    """MAC(대문자 12자리) → IP. 리눅스가 아니거나 못 읽으면 빈 표."""
    out = {}
    try:
        with open(path, "r", encoding="ascii", errors="replace") as f:
            for line in f:
                m = ARP_LINE.match(line)
                if m and m.group(2) != "0x0":          # 0x0 = 아직 응답 없는 항목
                    try:
                        out[norm_mac(m.group(3))] = m.group(1)
                    except ValueError:
                        pass
    except OSError:
        pass
    return out


def check_subnets(specs: Iterable[str]) -> List[ipaddress.IPv4Network]:
    """사설망이고 /22 이하(주소 1024 개 이하)만. 아니면 ValueError — 넓은 망을 훑지 않는다."""
    nets = []
    for s in specs:
        s = s.strip()
        if not s:
            continue
        n = ipaddress.ip_network(s, strict=False)
        if not isinstance(n, ipaddress.IPv4Network) or not n.is_private or n.is_loopback:
            raise ValueError("사설 IPv4 망만 훑는다: %s" % s)
        if n.num_addresses > MAX_SWEEP_HOSTS:
            raise ValueError("너무 넓다(최대 /22): %s" % s)
        nets.append(n)
    return nets


def guess_subnet() -> Optional[ipaddress.IPv4Network]:
    """기본 경로의 내 주소로 /24 를 짐작한다(패킷은 보내지 않는다)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
        finally:
            s.close()
        n = ipaddress.ip_network("%s/24" % ip, strict=False)
        return n if n.is_private and not n.is_loopback else None
    except OSError:
        return None


async def probe(http: httpx.AsyncClient, host: str) -> Optional[Found]:
    try:
        r = await http.get("http://%s/shelly" % host, timeout=PROBE_TIMEOUT_S)
        if r.status_code != 200:
            return None
        d = r.json()
    except (httpx.HTTPError, OSError, ValueError):
        return None
    if not isinstance(d, dict) or "mac" not in d:
        return None
    try:
        mac = norm_mac(d["mac"])
    except ValueError:
        return None
    return Found(host=host, mac=mac, model=d.get("model"), id=d.get("id"), gen=d.get("gen"),
                 app=d.get("app"), auth_en=d.get("auth_en"))


class Discovery:
    def __init__(self, settings, plugs: Dict, log, passwords, subnets: Optional[List[ipaddress.IPv4Network]] = None,
                 transport: Optional[httpx.AsyncBaseTransport] = None, arp_reader: Callable[[], Dict[str, str]] = read_arp,
                 needs: Optional[Callable[[str], bool]] = None, clock=time.time, client_factory=None):
        self.s = settings
        self.plugs = plugs                      # cube → Plug
        self.log = log
        self.passwords = passwords              # PasswordStore
        self.subnets = subnets if subnets is not None else self._default_subnets()
        self.transport = transport
        self.arp_reader = arp_reader
        self.needs = needs or (lambda cube: True)
        self.clock = clock
        self.client_factory = client_factory or (lambda host, pw: ShellyClient(host, password=pw, transport=transport))
        self.found: Dict[str, Found] = {}       # MAC → 마지막으로 본 Shelly (허용 목록 밖 포함)
        self.last_sweep: Optional[float] = None
        self._sweep_lock = asyncio.Lock()
        self._task = None
        self._hosts = self._load_hosts()

    # ── 설정 ──
    def _default_subnets(self):
        if self.s.discovery_subnets:
            return check_subnets(self.s.discovery_subnets)
        g = guess_subnet()
        return [g] if g else []

    @property
    def hosts_file(self) -> Path:
        return self.s.data_dir / "hosts.json"

    def _load_hosts(self) -> Dict[str, dict]:
        try:
            with open(self.hosts_file, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_hosts(self):
        self.hosts_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.hosts_file.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._hosts, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.hosts_file)

    def _http(self):
        return httpx.AsyncClient(transport=self.transport)

    def _allowed(self, f: Found, mac: str) -> bool:
        return f.mac == mac and (not self.s.allowed_models or f.model in self.s.allowed_models)

    # ── 찾기 ──
    async def sweep(self, force: bool = False) -> Dict[str, Found]:
        """서브넷 훑기. SWEEP_MIN_S 안에 다시 부르면 지난 결과를 쓴다."""
        async with self._sweep_lock:
            now = self.clock()
            if not force and self.last_sweep is not None and now - self.last_sweep < self.s.discovery_sweep_min_s:
                return self.found
            hosts = [str(h) for n in self.subnets for h in n.hosts()]
            sem = asyncio.Semaphore(SWEEP_CONCURRENCY)
            async with self._http() as http:
                async def one(h):
                    async with sem:
                        return await probe(http, h)
                results = await asyncio.gather(*(one(h) for h in hosts))
            known = {p.spec.mac for p in self.plugs.values()}
            for f in results:
                if f is None:
                    continue
                f.seen_at, f.via = now, "sweep"
                if f.mac not in known and f.mac not in self.found:
                    self.log.write("unknown_device", mac=f.mac, host=f.host, model=f.model, id=f.id)
                self.found[f.mac] = f
            self.last_sweep = now
            self.log.write("sweep", subnets=[str(n) for n in self.subnets], hosts=len(hosts),
                           shelly=sum(1 for f in results if f), plugs=sorted(m for m in self.found if m in known))
            return self.found

    async def resolve(self, plug) -> Optional[Found]:
        mac = plug.spec.mac
        cands = []
        for via, host in (("cache", (self._hosts.get(mac) or {}).get("host")), ("plugs.yaml", plug.spec.host),
                          ("arp", self.arp_reader().get(mac))):
            if host and host not in [h for _, h in cands]:
                cands.append((via, host))
        async with self._http() as http:
            for via, host in cands:
                f = await probe(http, host)
                if f and self._allowed(f, mac):
                    f.seen_at, f.via = self.clock(), via
                    self.found[mac] = f
                    return f
        found = await self.sweep()
        f = found.get(mac)
        if f and self._allowed(f, mac):
            return f
        # 훑기에서 ARP 가 채워졌을 수 있다(응답 없는 기기도 ARP 에는 남는다) — 한 번 더
        host = self.arp_reader().get(mac)
        if host and host not in [h for _, h in cands]:
            async with self._http() as http:
                f = await probe(http, host)
            if f and self._allowed(f, mac):
                f.seen_at, f.via = self.clock(), "arp"
                self.found[mac] = f
                return f
        return None

    def apply(self, plug, f: Found) -> bool:
        """찾은 주소를 그 플러그의 LAN 경로에 넣는다. 바뀌었으면 True."""
        old = plug.client.host if plug.client is not None else None
        if old == f.host:
            self._remember(plug, f)
            return False
        if plug.client is None:
            plug.client = self.client_factory(f.host, self.passwords.get(plug.spec.mac))
        else:
            plug.client.host = f.host
        plug.identity_ok = False                  # 새 주소에서는 신원부터 다시
        self._remember(plug, f)
        self.log.write("discovered", cube=plug.cube, mac=plug.spec.mac, host=f.host, old=old, via=f.via,
                       auth_en=f.auth_en, model=f.model)
        if f.auth_en is False:
            self.log.write("needs_provision", cube=plug.cube, mac=plug.spec.mac, host=f.host,
                           reason="인증이 안 걸려 있다(공장 초기화됐거나 provision 전)")
        return True

    def _remember(self, plug, f: Found):
        prev = self._hosts.get(plug.spec.mac) or {}
        if prev.get("host") != f.host:
            self._hosts[plug.spec.mac] = {"host": f.host, "cube": plug.cube, "seen_at": f.seen_at}
            self._save_hosts()

    async def run_once(self) -> List[str]:
        """주소를 모르거나 LAN 으로 닿지 않는 플러그만 찾는다. 바뀐 큐브 목록."""
        changed = []
        for cube, plug in sorted(self.plugs.items()):
            if plug.client is not None and not self.needs(cube):
                continue
            f = await self.resolve(plug)
            if f is None:
                continue
            if self.apply(plug, f):
                changed.append(cube)
        return changed

    def table(self) -> dict:
        known = {p.spec.mac: c for c, p in self.plugs.items()}
        rows = []
        for mac, f in sorted(self.found.items()):
            d = asdict(f)
            d["cube"] = known.get(mac)
            d["model_ok"] = not self.s.allowed_models or f.model in self.s.allowed_models
            d["allowed"] = mac in known and d["model_ok"]
            rows.append(d)
        ok = {mac for mac, f in self.found.items() if self._allowed(f, mac)}
        return {"subnets": [str(n) for n in self.subnets], "last_sweep": self.last_sweep, "devices": rows,
                "missing": sorted(c for c, p in self.plugs.items() if p.spec.mac not in ok)}

    # ── 반복 ──
    async def run(self):
        while True:
            try:
                await self.run_once()
            except Exception as e:   # noqa: BLE001
                self.log.write("discovery_error", error=str(e)[:200])
            await asyncio.sleep(self.s.discovery_every_s)

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self.run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
