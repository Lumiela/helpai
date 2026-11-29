# -*- coding: utf-8 -*-
"""클라우드 MQTT 경로 — 설계 §3 ② · §5. 백엔드 변경 없이 기존 인스턴스 ACL 안에서만 움직인다.

  · 접속: smartcubens.duckdns.org:8443 (nginx stream TLS → mosquitto), 인스턴스 브로커 계정(사용자명 = IID).
  · 구독: 큐브마다 `device/<app>/<CUBE>/plug/#` — ACL 이 큐브 SN 단위라 `+` 와일드카드 구독은 거절될 수 있어 하나씩.
  · 명령: `<prefix>/rpc` 에 {"id","src","method","params"}. src = `<prefix>/agent` → 응답은 `<prefix>/agent/rpc`.
  · 상태: `<prefix>/online`(LWT "true"/"false") · `<prefix>/status/switch:0` · `<prefix>/events/rpc`(NotifyStatus·NotifyEvent).
  · 신원: 응답의 src(기기 ID, 예: shellyplugmg3-a0b1c2d3e4f5)에 허용 목록 MAC 이 들어 있어야 한다.
  · paho 는 자기 스레드에서 콜백을 부른다 → 퓨처·캐시는 이벤트 루프로 넘겨 처리한다.
  · 브로커 접속이 끊겨도 아무것도 끄지 않는다(설계 C5). 이 경로를 못 쓸 뿐이다.
"""
import asyncio
import itertools
import json
import socket
import ssl
import threading
import time
from collections import deque
from typing import Any, Callable, Dict, List, Optional, Tuple

from .shelly import RpcBase, ShellyError, ShellyIdentityError, ShellyUnreachable

RPC_TIMEOUT_S = 4.0


class MqttUnavailable(ShellyUnreachable):
    pass


def _default_client_factory(client_id: str):
    import paho.mqtt.client as mqtt   # 지연 import — 시험은 가짜 클라이언트로

    return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, protocol=mqtt.MQTTv311)


class MqttLink:
    def __init__(self, settings, cubes: List[str], log=None,
                 client_factory: Optional[Callable[[str], Any]] = None, rpc_timeout: float = RPC_TIMEOUT_S,
                 clock=time.time):
        self.s = settings
        self.cubes = list(cubes)
        self.log = log
        self.client_factory = client_factory or _default_client_factory
        self.rpc_timeout = rpc_timeout
        self.clock = clock
        self.connected = False
        self.client = None
        self.client_id = "%s-plug-agent-%s" % (settings.iid, socket.gethostname().split(".")[0][:16].lower())
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._ids = itertools.count(1)
        self._pending: Dict[int, Tuple[str, asyncio.Future]] = {}
        self._lock = threading.Lock()
        self._cache: Dict[str, dict] = {c: self._empty() for c in self.cubes}
        self.stats = {"rx": 0, "bad": 0, "connects": 0, "last_error": None}
        self.raw_hook: Optional[Callable[[str, str, bytes], None]] = None   # 점검용(watch): (cube, 나머지 토픽, payload)

    @staticmethod
    def _empty():
        return {"online": None, "online_at": None, "switch": None, "switch_at": None, "events": deque(maxlen=20)}

    def prefix(self, cube: str) -> str:
        return self.s.topic_prefix(cube)

    def src(self, cube: str) -> str:
        return self.prefix(cube) + "/agent"

    # ── 수명 ──
    def start(self, loop: Optional[asyncio.AbstractEventLoop] = None):
        self._loop = loop or asyncio.get_running_loop()
        c = self.client_factory(self.client_id)
        c.username_pw_set(self.s.mqtt_user, self.s.mqtt_password)
        if self.s.mqtt_tls:
            c.tls_set(ca_certs=self.s.mqtt_ca_file or None, cert_reqs=ssl.CERT_REQUIRED)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        c.reconnect_delay_set(min_delay=1, max_delay=60)
        c.connect_async(self.s.mqtt_host, self.s.mqtt_port, keepalive=60)
        c.loop_start()
        self.client = c

    def stop(self):
        if self.client is not None:
            try:
                self.client.loop_stop()
                self.client.disconnect()
            except Exception:   # noqa: BLE001
                pass
        self.connected = False

    # ── paho 콜백 (paho 스레드) ──
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code != 0:
            self.connected = False
            self.stats["last_error"] = "접속 거절: %s" % reason_code
            self._log("mqtt", connected=False, error=self.stats["last_error"])
            return
        self.connected = True
        self.stats["connects"] += 1
        for cube in self.cubes:
            client.subscribe(self.prefix(cube) + "/#", qos=1)
        self._log("mqtt", connected=True, broker="%s:%d" % (self.s.mqtt_host, self.s.mqtt_port))

    def _on_disconnect(self, client, userdata, flags=None, reason_code=None, properties=None):
        was = self.connected
        self.connected = False
        if was:
            self._log("mqtt", connected=False, error=str(reason_code))
        # 기다리던 응답은 실패로 — 다른 경로로 넘어가게
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(self._fail_all, "브로커 연결 끊김")

    def _on_message(self, client, userdata, msg):
        self.handle(msg.topic, msg.payload)

    def _log(self, event, **kw):
        if self.log is not None:
            self.log.write(event, **kw)

    # ── 받은 메시지 처리 (어느 스레드에서 불러도 됨) ──
    def handle(self, topic: str, payload: bytes):
        cube, rest = self._split(topic)
        if cube is None:
            return
        self.stats["rx"] += 1
        if self.raw_hook is not None:
            try:
                self.raw_hook(cube, rest, payload)
            except Exception:   # noqa: BLE001
                pass
        if rest == "rpc":                      # 내가 보낸 요청이 되돌아온 것
            return
        text = payload.decode("utf-8", "replace") if isinstance(payload, (bytes, bytearray)) else str(payload)
        if rest == "online":
            with self._lock:
                self._cache[cube]["online"] = text.strip() == "true"
                self._cache[cube]["online_at"] = self.clock()
            return
        try:
            obj = json.loads(text)
        except ValueError:
            self.stats["bad"] += 1
            return
        if rest == "agent/rpc":
            self._resolve(obj)
        elif rest == "status/switch:0" and isinstance(obj, dict):
            with self._lock:
                self._cache[cube]["switch"] = obj
                self._cache[cube]["switch_at"] = self.clock()
        elif rest == "events/rpc" and isinstance(obj, dict):
            self._notify(cube, obj)

    def _split(self, topic: str):
        for cube in self.cubes:
            p = self.prefix(cube) + "/"
            if topic.startswith(p):
                return cube, topic[len(p):]
        return None, None

    def _notify(self, cube: str, obj: dict):
        params = obj.get("params") or {}
        with self._lock:
            c = self._cache[cube]
            if obj.get("method") == "NotifyStatus" and isinstance(params.get("switch:0"), dict):
                merged = dict(c["switch"] or {})
                merged.update(params["switch:0"])
                c["switch"], c["switch_at"] = merged, self.clock()
            elif obj.get("method") == "NotifyEvent":
                for ev in params.get("events") or []:
                    c["events"].append(ev)
                    if ev.get("event") in ("estop", "estop_enforced"):
                        self._log("plug_event", cube=cube, path="mqtt", name=ev.get("event"), data=ev.get("data"))

    def _resolve(self, obj: dict):
        rid = obj.get("id")
        loop = self._loop
        if loop is None:
            return

        def _set():
            item = self._pending.pop(rid, None)
            if item and not item[1].done():
                item[1].set_result(obj)
        loop.call_soon_threadsafe(_set)

    def _fail_all(self, why: str):
        for rid, (_, fut) in list(self._pending.items()):
            if not fut.done():
                fut.set_exception(MqttUnavailable("mqtt", why))
        self._pending.clear()

    # ── 보내기 ──
    async def rpc(self, cube: str, method: str, params: Optional[dict] = None,
                  timeout: Optional[float] = None) -> Tuple[Any, Optional[str]]:
        """(result, 응답한 기기 ID). 브로커 미접속·응답 없음은 MqttUnavailable."""
        if cube not in self._cache:
            raise ShellyError("unknown_cube", cube)
        if self.client is None or not self.connected:
            raise MqttUnavailable("mqtt", "브로커 미접속")
        rid = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = (cube, fut)
        body = {"id": rid, "src": self.src(cube), "method": method, "params": params or {}}
        try:
            self.client.publish(self.prefix(cube) + "/rpc", json.dumps(body, separators=(",", ":")), qos=1)
            try:
                obj = await asyncio.wait_for(fut, timeout or self.rpc_timeout)
            except asyncio.TimeoutError:
                raise MqttUnavailable("timeout", "%s 응답 없음(%.0f s) — 플러그가 클라우드에 없거나 꺼짐"
                                      % (method, timeout or self.rpc_timeout))
        finally:
            self._pending.pop(rid, None)
        if obj.get("error"):
            err = obj["error"]
            raise ShellyError(err.get("code"), err.get("message", ""))
        return obj.get("result"), obj.get("src")

    def snapshot(self, cube: str) -> dict:
        with self._lock:
            c = self._cache.get(cube) or self._empty()
            return {"online": c["online"], "online_at": c["online_at"], "switch": dict(c["switch"] or {}) or None,
                    "switch_at": c["switch_at"], "events": list(c["events"])[-5:]}

    def status(self) -> dict:
        return {"enabled": True, "connected": self.connected, "client_id": self.client_id,
                "broker": "%s:%d" % (self.s.mqtt_host, self.s.mqtt_port), **self.stats}


class MqttRpc(RpcBase):
    """플러그 한 대에 대한 MQTT 경로. ShellyClient 와 같은 rpc() 모양."""
    path = "mqtt"
    host = "mqtt"

    def __init__(self, link: MqttLink, cube: str, mac: str):
        self.link = link
        self.cube = cube
        self.mac = mac.lower()
        self.last_src: Optional[str] = None

    async def rpc(self, method: str, params: Optional[dict] = None) -> Any:
        result, src = await self.link.rpc(self.cube, method, params)
        self.last_src = src
        if not src or self.mac not in str(src).lower():
            raise ShellyIdentityError("identity", "%s 토픽에 응답한 기기 %s 가 허용 목록 MAC %s 와 다르다"
                                      % (self.cube, src, self.mac.upper()))
        return result
