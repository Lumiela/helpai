# -*- coding: utf-8 -*-
"""상태 감시 — 플러그마다 POLL_SECONDS 마다 상태를 읽고 바뀐 것을 기록한다. 설계 §7·§10.

  · 래치 강제 보조: 래치 중인데 켜져 있으면(스크립트가 멈춘 경우) agent 가 끄고 스크립트를 다시 시작한다.
    이것은 **명시적 래치**를 지키는 것이지 네트워크 상태로 끄는 것이 아니다(설계 C5).
  · 기기 보호 차단(errors: overpower 등)은 기록만 한다. 다시 켜지 않는다(설계 §6-3-1).
  · 연결이 안 되면 기록만 한다. 아무것도 끄지 않는다.
  · LAN 이 안 되면 MQTT 로 본다(MQTT_POLL_SECONDS 간격). 클라우드 online(LWT) 변화도 기록한다.
"""
import asyncio
import time
from typing import Dict, Optional

from .controller import IdentityMismatch, NoAddress, Plug
from .shelly import ShellyError

SUMMARY_EVERY_S = 60.0
RESTART_EVERY_S = 60.0


class Poller:
    def __init__(self, plugs: Dict[str, Plug], log, poll_s: float = 5.0, clock=time.time,
                 mqtt_poll_s: float = 30.0):
        self.plugs = plugs
        self.log = log
        self.poll_s = poll_s
        self.mqtt_poll_s = mqtt_poll_s
        self.clock = clock
        self.last: Dict[str, dict] = {}            # cube → 마지막 상태(화면용)
        self._prev: Dict[str, dict] = {}
        self._summary_at: Dict[str, float] = {}
        self.on_since: Dict[str, float] = {}        # cube → 꺼짐에서 켜짐으로 바뀐 것을 본 시각(Laya 경보 억제용)
        self._restart_at: Dict[str, float] = {}     # cube → 마지막 스크립트 재시작 시각
        self._task: Optional[asyncio.Task] = None

    def power_of(self, cube: str) -> Optional[dict]:
        """경보 게이트용 전원 상태. 플러그에 닿지 못하고 있으면 None(전원으로는 판단하지 않는다)."""
        st = self.last.get(cube)
        if not st or not st.get("reachable") or st.get("identity") == "mismatch":
            return None
        return {"output": st.get("output"), "estop": st.get("estop"), "on_since": self.on_since.get(cube)}

    async def poll_one(self, plug: Plug, force: bool = False) -> dict:
        cube = plug.cube
        prev = self._prev.get(cube) or {}
        # LAN 이 안 돼서 MQTT 로 보고 있을 때는 클라우드 왕복을 아끼려고 간격을 늘린다(사람이 화면에서 누르면 바로)
        if not force and prev.get("path") == "mqtt" and \
                self.clock() - (self.last.get(cube) or {}).get("at", 0) < self.mqtt_poll_s:
            return self.last[cube]
        try:
            st = await plug.status()
        except NoAddress as e:
            st = {"cube": cube, "mac": plug.spec.mac, "reachable": False, "error": str(e)}
        except IdentityMismatch as e:
            st = {"cube": cube, "mac": plug.spec.mac, "reachable": True, "identity": "mismatch", "error": str(e)}
        except ShellyError as e:
            st = {"cube": cube, "mac": plug.spec.mac, "reachable": False, "error": str(e)}
            plug.identity_ok = False               # 다시 붙으면 신원부터 다시 본다
        if "cloud" not in st:
            st["cloud"] = plug.cloud()

        if prev.get("reachable") != st.get("reachable") or prev.get("identity") != st.get("identity") \
                or prev.get("path") != st.get("path"):
            self.log.write("reachability", cube=cube, reachable=st.get("reachable"), path=st.get("path"),
                           identity=st.get("identity"), error=st.get("error"))
        pc, nc = (prev.get("cloud") or {}).get("online"), (st.get("cloud") or {}).get("online")
        if prev and pc != nc and nc is not None:
            self.log.write("cloud_online", cube=cube, online=nc)

        if st.get("reachable") and st.get("identity") != "mismatch":
            if prev.get("reachable") and prev.get("output") != st.get("output"):
                self.log.write("power_changed", cube=cube, output=st.get("output"), by=st.get("source"),
                               apower=st.get("apower"), estop=st.get("estop"), path=st.get("path"))
                if st.get("output") is True and prev.get("output") is False:
                    self.on_since[cube] = self.clock()
            new_err = sorted(set(st.get("errors") or []) - set(prev.get("errors") or []))
            if new_err:
                self.log.write("protection", cube=cube, errors=new_err, output=st.get("output"),
                               apower=st.get("apower"), voltage=st.get("voltage"), current=st.get("current"))
            if prev and prev.get("estop") != st.get("estop") and st.get("estop") is not None:
                self.log.write("latch_changed", cube=cube, estop=st.get("estop"), via=st.get("latch_via"))
            if st.get("estop") and st.get("output"):
                await self._enforce(plug, st)
            elif st.get("script_running") is False or st.get("latch_mismatch"):
                await self._restart_script(plug, st)
            now = self.clock()
            if now - self._summary_at.get(cube, float("-inf")) >= SUMMARY_EVERY_S:
                self._summary_at[cube] = now
                self.log.write("state", cube=cube, output=st.get("output"), estop=st.get("estop"),
                               apower=st.get("apower"), voltage=st.get("voltage"), current=st.get("current"),
                               errors=st.get("errors") or None, cube_power=st.get("cube_power"),
                               script_running=st.get("script_running"), path=st.get("path"),
                               cloud_online=(st.get("cloud") or {}).get("online"))

        self._prev[cube] = st
        self.last[cube] = dict(st, at=self.clock())
        return st

    async def _restart_script(self, plug: Plug, st: dict):
        """래치 스크립트가 멈췄거나(오류·누가 멈춤) 기억이 KVS 와 다르면 다시 시작한다.
        다시 시작하면 스크립트가 KVS 를 읽어 래치를 이어 간다. 큐브당 60 초에 한 번까지."""
        now = self.clock()
        if now - self._restart_at.get(plug.cube, float("-inf")) < RESTART_EVERY_S:
            return
        self._restart_at[plug.cube] = now
        why = "멈춤" if st.get("script_running") is False else "기억과 KVS 다름"
        try:
            if st.get("latch_mismatch") and st.get("script_running"):
                sid = await plug._script_id(plug.client or plug.mqtt)
                await (plug.client or plug.mqtt).rpc("Script.Stop", {"id": sid})
            ok = await plug.restart_script()
            self.log.write("script_restart", cube=plug.cube, reason=why, result="ok" if ok else "no_script")
        except ShellyError as e:
            self.log.write("script_restart", cube=plug.cube, reason=why, result="error: %s" % e)

    async def _enforce(self, plug: Plug, st: dict):
        steps = {}
        try:
            steps["switch"] = "ok via %s" % await plug.force_off()
        except ShellyError as e:
            steps["switch"] = "error: %s" % e
        if not st.get("script_running"):
            try:
                steps["script_restart"] = "ok" if await plug.restart_script() else "no_script"
            except ShellyError as e:
                steps["script_restart"] = "error: %s" % e
        self.log.write("script_fault", cube=plug.cube, reason="래치 중 켜져 있음", steps=steps)

    async def poll_all(self):
        await asyncio.gather(*(self.poll_one(p) for p in self.plugs.values()))

    async def run(self):
        while True:
            try:
                await self.poll_all()
            except Exception as e:   # noqa: BLE001 — 감시 루프는 죽지 않는다
                self.log.write("poller_error", error=str(e)[:200])
            await asyncio.sleep(self.poll_s)

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self.run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
