# -*- coding: utf-8 -*-
"""플러그 한 대의 제어 — 긴급 정지·해제·끄기·켜기·상태. 설계 §6.

경로 두 개 (설계 §3): ① LAN HTTP (`client`, ShellyClient) ② 클라우드 MQTT (`mqtt`, MqttRpc).
  · 긴급 정지는 **모든 경로로 동시에** 보낸다. 래치가 멱등이라 중복은 문제없다. 한 경로라도 꺼짐을 확인하면 성공.
  · 나머지(해제·끄기·켜기·상태)는 LAN 먼저, LAN 에 닿지 않으면 MQTT.
  · 래치는 플러그 스크립트(KVS)가 들고 있다. agent 는 부르고 확인할 뿐이다.
  · 긴급 정지는 스크립트 호출과 Switch.Set off 를 **둘 다** 보낸다(스크립트가 멈춰 있어도 꺼지게).
  · 켜기는 래치가 풀린 것을 **확인할 수 있을 때만**. 확인이 안 되면 거절한다(켜는 쪽은 보수적으로).
  · 신원: LAN 은 GetDeviceInfo 의 MAC·기종, MQTT 는 응답 src 의 기기 ID 로 확인한다. 다르면 그 경로로 명령하지 않는다.
  · 네트워크 상태로는 아무것도 끄지 않는다(설계 C5).
"""
import asyncio
import json
import re
from typing import Awaitable, Callable, List, Optional, Tuple

from .config import PlugSpec, Settings, norm_mac
from .log import JsonlLog
from .shelly import SCRIPT_NAME, RpcBase, ShellyError, ShellyIdentityError, ShellyUnreachable

# Script.Eval 에 보내는 코드는 이 고정 문자열뿐이다. 사람이 입력한 글자(by)는 KVS 로 따로 쓴다.
# (2026-11-28 실기: 한글 by 를 \u 이스케이프 리터럴로 넣었더니 syntax_error 로 스크립트가 멈췄다)
EVAL_ESTOP, EVAL_RELEASE, EVAL_STATE = "estop()", "release()", "state()"

BY_RE = re.compile(r"^[\w:@.\- ]{1,64}$")   # \w 는 한글 포함


class PlugError(RuntimeError):
    status = 502


class Latched(PlugError):
    status = 409


class LatchUnknown(PlugError):
    status = 409


class IdentityMismatch(PlugError):
    status = 409


class NoAddress(PlugError):
    status = 503


def clean_by(by: str) -> str:
    by = (by or "").strip()
    if not BY_RE.match(by):
        raise ValueError("by 형식 아님(1~64자, 글자·숫자·:@.-_ 공백)")
    return by


def _parse_state(raw) -> Optional[dict]:
    """Script.Eval state() 의 결과. JSON 문자열(따옴표로 한 번 더 싸였을 수도 있음)."""
    v = raw
    for _ in range(2):
        if isinstance(v, dict):
            return v
        if not isinstance(v, str):
            return None
        try:
            v = json.loads(v)
        except ValueError:
            return None
    return v if isinstance(v, dict) else None


def classify_power(output: Optional[bool], apower: Optional[float], idle_w: float) -> Optional[str]:
    if output is None:
        return None
    if not output:
        return "off"
    if apower is not None and apower < idle_w:
        return "on_idle"          # 켜져 있는데 전력 ≈ 0 → 큐브 전원부 의심
    return "on"


class Plug:
    def __init__(self, spec: PlugSpec, settings: Settings, log: JsonlLog,
                 client: Optional[RpcBase] = None, mqtt: Optional[RpcBase] = None):
        self.spec = spec
        self.settings = settings
        self.log = log
        self.client = client          # LAN
        self.mqtt = mqtt              # 클라우드 MQTT
        self._sid: Optional[int] = None
        self.identity_ok = False
        self.device_id: Optional[str] = None

    @property
    def cube(self) -> str:
        return self.spec.cube

    def paths(self) -> List[RpcBase]:
        ps = [t for t in (self.client, self.mqtt) if t is not None]
        if not ps:
            raise NoAddress("%s 플러그에 닿을 경로가 없다(plugs.yaml host 도 MQTT 도 없음)" % self.cube)
        return ps

    def cloud(self) -> Optional[dict]:
        """클라우드 브로커에서 본 플러그(online LWT · 마지막 스위치 상태). MQTT 가 없으면 None."""
        if self.mqtt is None or not hasattr(self.mqtt, "link"):
            return None
        snap = self.mqtt.link.snapshot(self.cube)
        return {"online": snap["online"], "link": self.mqtt.link.connected}

    # ── 신원 (LAN) ──
    async def verify_identity(self) -> dict:
        c = self.client
        if c is None:
            raise NoAddress("%s LAN 주소 없음" % self.cube)
        info = await c.rpc("Shelly.GetDeviceInfo")
        mac = norm_mac((info or {}).get("mac", ""))
        if mac != self.spec.mac:
            self.identity_ok = False
            raise IdentityMismatch("%s: 주소 %s 의 기기 MAC %s ≠ 허용 목록 %s" % (self.cube, c.host, mac, self.spec.mac))
        model = (info or {}).get("model")
        if self.settings.allowed_models and model not in self.settings.allowed_models:
            self.identity_ok = False
            raise IdentityMismatch("%s: 기종 %s 는 허용되지 않음" % (self.cube, model))
        self.identity_ok = True
        self.device_id = info.get("id")
        return info

    async def _prepare(self, t: RpcBase):
        if t is self.client and not self.identity_ok:
            await self.verify_identity()

    async def _first(self, fn: Callable[[RpcBase], Awaitable]) -> Tuple[RpcBase, object]:
        """경로를 차례로 — 닿지 않으면 다음 경로. 신원이 다르면 멈춘다."""
        errors = []
        for t in self.paths():
            try:
                await self._prepare(t)
                return t, await fn(t)
            except ShellyUnreachable as e:
                if t is self.client:
                    self.identity_ok = False
                errors.append("%s: %s" % (t.path, e))
            except ShellyIdentityError as e:
                raise IdentityMismatch(str(e))
        raise ShellyUnreachable("unreachable", "; ".join(errors))

    async def _script_id(self, t: RpcBase, refresh: bool = False) -> Optional[int]:
        if self._sid is None or refresh:
            s = await t.script_find(SCRIPT_NAME)
            self._sid = s.get("id") if s else None
        return self._sid

    # ── 래치 상태 ──
    async def _kvs_latched(self, t: RpcBase) -> Optional[bool]:
        try:
            r = await t.rpc("KVS.Get", {"key": "estop"})
            return (r or {}).get("value") == "1"
        except (ShellyUnreachable, ShellyIdentityError):
            raise
        except ShellyError as e:
            if e.code == -105:          # 키 없음 = 한 번도 래치된 적 없음
                return False
            return None

    async def _latch_via(self, t: RpcBase) -> dict:
        """{"estop": bool|None, "via": "script"|"kvs"|"script+kvs"|None, "script_running": bool|None}
        스크립트 기억과 KVS 를 **둘 다** 본다. 어느 한쪽이라도 래치면 래치로 본다(켜는 쪽은 보수적으로)."""
        out = {"estop": None, "via": None, "script_running": None}
        script_estop = None
        try:
            sid = await self._script_id(t)
            if sid is not None:
                st = _parse_state(await t.script_eval(sid, EVAL_STATE))
                if st is not None and st.get("ready", True):
                    script_estop = bool(st.get("estop"))
                    out["script_running"] = True
        except (ShellyUnreachable, ShellyIdentityError):
            raise
        except ShellyError:
            out["script_running"] = False
        kvs = await self._kvs_latched(t)
        if script_estop is None and kvs is None:
            return out
        out["estop"] = bool(script_estop) or bool(kvs)
        out["via"] = "script+kvs" if script_estop is not None and kvs is not None else ("script" if kvs is None else "kvs")
        if script_estop is not None and kvs is not None and script_estop != kvs:
            out["mismatch"] = True      # 스크립트 기억과 KVS 가 다르다 — 감시가 스크립트를 다시 시작해 맞춘다
        return out

    async def latch_state(self) -> dict:
        return (await self._first(self._latch_via))[1]

    async def _status_via(self, t: RpcBase) -> dict:
        sw = await t.rpc("Switch.GetStatus", {"id": 0}) or {}
        latch = await self._latch_via(t)
        output = sw.get("output")
        apower = sw.get("apower")
        return {
            "cube": self.cube, "mac": self.spec.mac, "host": getattr(self.client, "host", None),
            "device_id": self.device_id, "path": t.path,
            "reachable": True, "lan": t is self.client, "output": output, "source": sw.get("source"),
            "apower": apower, "voltage": sw.get("voltage"), "current": sw.get("current"),
            "temperature": (sw.get("temperature") or {}).get("tC"),
            "errors": sw.get("errors") or [],
            "estop": latch["estop"], "latch_via": latch["via"], "script_running": latch["script_running"],
            "latch_mismatch": latch.get("mismatch") or None,
            "cube_power": classify_power(output, apower, self.settings.idle_w),
        }

    async def _write_by(self, t: RpcBase, by: str) -> str:
        """누른 사람을 KVS 에 — 한글 등 어떤 글자든 JSON 값으로 안전하게 간다."""
        try:
            await t.rpc("KVS.Set", {"key": "estop_by", "value": by})
            return "ok"
        except ShellyUnreachable:
            raise
        except ShellyError as e:
            return "error: %s" % e

    async def status(self) -> dict:
        _, st = await self._first(self._status_via)
        st["cloud"] = self.cloud()
        return st

    # ── 명령 ──
    async def _estop_via(self, t: RpcBase, by: str) -> dict:
        steps = {}
        try:
            sid = await self._script_id(t)
            if sid is None:
                raise ShellyError("no_script", "스크립트 없음")
            steps["script"] = await t.script_eval(sid, EVAL_ESTOP)
        except (ShellyUnreachable, ShellyIdentityError):
            raise
        except ShellyError as e:
            steps["script"] = "error: %s" % e
            # 스크립트가 없어도 KVS 에는 남겨 둔다 — 스크립트가 다시 돌면 부팅 때 읽어 래치를 이어간다
            try:
                await t.rpc("KVS.Set", {"key": "estop", "value": "1"})
                steps["kvs"] = "ok"
            except ShellyUnreachable:
                raise
            except ShellyError as e2:
                steps["kvs"] = "error: %s" % e2
        try:
            await t.rpc("Switch.Set", {"id": 0, "on": False})
            steps["switch"] = "ok"
        except ShellyUnreachable:
            raise
        except ShellyError as e:
            steps["switch"] = "error: %s" % e
        steps["by"] = await self._write_by(t, by)
        sw = await t.rpc("Switch.GetStatus", {"id": 0}) or {}
        return {"output": sw.get("output"), "steps": steps}

    async def estop(self, by: str) -> dict:
        """모든 경로로 동시에. 한 경로라도 꺼짐을 확인하면 성공."""
        by = clean_by(by)
        paths = self.paths()

        async def one(t):
            await self._prepare(t)
            return await self._estop_via(t, by)

        results = await asyncio.gather(*(one(t) for t in paths), return_exceptions=True)
        steps, errs, ok_paths, output = {}, [], [], None
        for t, r in zip(paths, results):
            if isinstance(r, BaseException):
                if isinstance(r, ShellyIdentityError):
                    r = IdentityMismatch(str(r))
                if isinstance(r, ShellyUnreachable) and t is self.client:
                    self.identity_ok = False
                if not isinstance(r, (ShellyError, PlugError)):
                    raise r
                steps[t.path] = "error: %s" % r
                errs.append(r)
            else:
                steps[t.path] = r["steps"]
                if r["output"] is False:
                    ok_paths.append(t.path)
                    output = False
                elif output is None:
                    output = r["output"]
        ok = bool(ok_paths)
        self.log.write("estop", cube=self.cube, by=by, path=",".join(ok_paths) or None,
                       result="ok" if ok else "fail", steps=steps)
        if not ok and len(errs) == len(paths):
            mism = [e for e in errs if isinstance(e, IdentityMismatch)]
            raise (mism or errs)[0]
        return {"cube": self.cube, "ok": ok, "output": output, "steps": steps, "paths": ok_paths}

    async def release(self, by: str) -> dict:
        by = clean_by(by)

        async def via(t):
            steps = {}
            try:
                sid = await self._script_id(t)
                if sid is None:
                    raise ShellyError("no_script", "스크립트 없음")
                steps["script"] = await t.script_eval(sid, EVAL_RELEASE)
            except (ShellyUnreachable, ShellyIdentityError):
                raise
            except ShellyError as e:
                # 스크립트가 멈춰 있으면 KVS 만 풀어 둔다 — 스크립트가 다시 돌면 부팅 때 읽어 풀린 상태로 시작한다
                steps["script"] = "error: %s" % e
                await t.rpc("KVS.Set", {"key": "estop", "value": "0"})
                steps["kvs"] = "ok"
                try:
                    await t.rpc("PLUGS_UI.SetConfig", {"config": {"leds": {"mode": "power"}}})
                except ShellyUnreachable:
                    raise
                except ShellyError:
                    pass
            steps["by"] = await self._write_by(t, by)
            return steps, await self._latch_via(t)

        t, (steps, latch) = await self._first(via)
        ok = latch["estop"] is False
        self.log.write("release", cube=self.cube, by=by, path=t.path, result="ok" if ok else "fail", steps=steps)
        return {"cube": self.cube, "ok": ok, "estop": latch["estop"], "path": t.path, "steps": steps}

    async def switch(self, on: bool, by: str) -> dict:
        by = clean_by(by)

        async def via(t):
            if on:
                latch = await self._latch_via(t)
                if latch["estop"] is None:
                    raise LatchUnknown("%s: 래치 상태를 확인할 수 없어 켜지 않는다" % self.cube)
                if latch["estop"]:
                    self.log.write("on", cube=self.cube, by=by, path=t.path, result="refused_latched")
                    raise Latched("%s: 긴급 정지 중 — 먼저 해제" % self.cube)
            await t.rpc("Switch.Set", {"id": 0, "on": bool(on)})
            return await t.rpc("Switch.GetStatus", {"id": 0}) or {}

        t, sw = await self._first(via)
        ok = sw.get("output") is bool(on)
        self.log.write("on" if on else "off", cube=self.cube, by=by, path=t.path, result="ok" if ok else "fail")
        return {"cube": self.cube, "ok": ok, "output": sw.get("output"), "path": t.path}

    async def force_off(self) -> str:
        """감시가 래치 강제할 때(사람 명령 아님). 닿는 경로 하나로."""
        t, _ = await self._first(lambda t: t.rpc("Switch.Set", {"id": 0, "on": False}))
        return t.path

    async def restart_script(self) -> bool:
        async def via(t):
            sid = await self._script_id(t, refresh=True)
            if sid is None:
                return False
            await t.rpc("Script.Start", {"id": sid})
            return True
        return (await self._first(via))[1]
