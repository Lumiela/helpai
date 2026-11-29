# -*- coding: utf-8 -*-
"""LAN 화면·API — 설계 §4-2 명령 API.

  · 인증: 헤더 `X-Agent-Key` = AGENT_UI_KEY. 키가 비어 있으면 명령·조회 API 를 모두 막는다(닫힌 기본값).
  · 해제는 확인 문구(큐브 SN 을 그대로 입력)가 맞을 때만 — 현장에서 보고 해제하게(설계 §6-1).
  · `by` 는 누가 눌렀는지. 기록에는 "ui:<이름>" 으로 남는다.
"""
import asyncio
import hmac
from contextlib import asynccontextmanager
from typing import Dict, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import VERSION
from .alerts import AlertGate, ShadowTail
from .controller import Plug, PlugError
from .poller import Poller
from .shelly import ShellyError
from .ui import PAGE

ALERT_EVERY_S = 30.0


class Who(BaseModel):
    by: str = Field(..., min_length=1, max_length=60, description="누른 사람 이름")


class ReleaseBody(Who):
    confirm: str = Field(..., description="확인 문구 = 큐브 SN (예: CUBE001)")


def create_app(settings, plugs: Dict[str, Plug], log, poller: Optional[Poller] = None,
               gate: Optional[AlertGate] = None, tail: Optional[ShadowTail] = None,
               background: bool = True, mqtt_link=None, discovery=None, apsetup=None) -> FastAPI:
    poller = poller or Poller(plugs, log, settings.poll_s, mqtt_poll_s=settings.mqtt_poll_s)
    gate = gate or AlertGate()
    if gate.on_suppress is None:
        gate.on_suppress = lambda cube, why: log.write("alert_suppressed" if why else "alert_unsuppressed",
                                                       cube=cube, reason=why)

    def feed_records(recs):
        """collector 줄을 게이트에 — 그 큐브의 지금 전원 상태(감시 결과)와 함께."""
        out = []
        for rec in recs:
            for a in gate.feed(rec, power=poller.power_of(rec.get("sn"))):
                log.write("alert", cube=a["cube"], reason=a["reason"], kind=a["kind"], answer=a["answer"],
                          confidence=a["confidence"], revision=a["revision"], baseline=a["baseline"])
                out.append(a)
        return out

    async def alert_loop():
        while True:
            try:
                feed_records(tail.read_new())
            except Exception as e:   # noqa: BLE001
                log.write("alert_error", error=str(e)[:200])
            await asyncio.sleep(ALERT_EVERY_S)

    @asynccontextmanager
    async def lifespan(app):
        tasks = []
        if mqtt_link is not None and mqtt_link.client is None:
            mqtt_link.start(asyncio.get_running_loop())
        if background:
            if discovery is not None:
                discovery.start()
            if apsetup is not None:
                apsetup.start()
            poller.start()
            if settings.alerts and tail is not None:
                tasks.append(asyncio.get_running_loop().create_task(alert_loop()))
        log.write("agent_start", version=VERSION, plugs=sorted(plugs))
        yield
        for t in tasks:
            t.cancel()
        await poller.stop()
        if discovery is not None:
            await discovery.stop()
        if apsetup is not None:
            await apsetup.stop()
        if mqtt_link is not None:
            mqtt_link.stop()
        for p in plugs.values():
            if p.client is not None:
                await p.client.aclose()

    app = FastAPI(title="helpai plug-agent", version=VERSION, lifespan=lifespan)
    app.state.poller = poller
    app.state.gate = gate
    app.state.feed_records = feed_records

    def key_ok(x_agent_key: Optional[str] = Header(None)):
        if not settings.ui_key:
            raise HTTPException(503, "AGENT_UI_KEY 가 설정되지 않아 잠겨 있다")
        if not x_agent_key or not hmac.compare_digest(x_agent_key, settings.ui_key):
            raise HTTPException(401, "키가 맞지 않다")

    def get_plug(cube: str) -> Plug:
        p = plugs.get(cube)
        if p is None:
            raise HTTPException(404, "허용 목록에 없는 큐브: %s" % cube)
        return p

    async def run(coro):
        try:
            return await coro
        except PlugError as e:
            raise HTTPException(e.status, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))
        except ShellyError as e:
            raise HTTPException(502, "플러그 응답 실패: %s" % e)

    @app.get("/", response_class=HTMLResponse)
    def page():
        return PAGE

    @app.get("/health")
    def health():
        return {"ok": True, "version": VERSION, "plugs": len(plugs), "locked": not settings.ui_key,
                "mqtt": {"enabled": mqtt_link is not None,
                         "connected": bool(mqtt_link is not None and mqtt_link.connected)}}

    @app.get("/mqtt", dependencies=[Depends(key_ok)])
    def mqtt_status():
        return mqtt_link.status() if mqtt_link is not None else {"enabled": False}

    @app.get("/plugs", dependencies=[Depends(key_ok)])
    def list_plugs():
        return {"plugs": [poller.last.get(c, {"cube": c, "mac": p.spec.mac, "reachable": None})
                          for c, p in sorted(plugs.items())]}

    @app.get("/plugs/{cube}", dependencies=[Depends(key_ok)])
    async def plug_status(cube: str):
        return await run(poller.poll_one(get_plug(cube), force=True))

    @app.post("/plugs/{cube}/estop", dependencies=[Depends(key_ok)])
    async def estop(cube: str, body: Who):
        r = await run(get_plug(cube).estop("ui:" + body.by))
        await run(poller.poll_one(get_plug(cube), force=True))
        return r

    @app.post("/plugs/{cube}/release", dependencies=[Depends(key_ok)])
    async def release(cube: str, body: ReleaseBody):
        if body.confirm.strip() != cube:
            raise HTTPException(422, "확인 문구가 큐브 SN(%s)과 다르다" % cube)
        r = await run(get_plug(cube).release("ui:" + body.by))
        await run(poller.poll_one(get_plug(cube), force=True))
        return r

    @app.post("/plugs/{cube}/off", dependencies=[Depends(key_ok)])
    async def off(cube: str, body: Who):
        r = await run(get_plug(cube).switch(False, "ui:" + body.by))
        await run(poller.poll_one(get_plug(cube), force=True))
        return r

    @app.post("/plugs/{cube}/on", dependencies=[Depends(key_ok)])
    async def on(cube: str, body: Who):
        r = await run(get_plug(cube).switch(True, "ui:" + body.by))
        await run(poller.poll_one(get_plug(cube), force=True))
        return r

    @app.get("/discovery", dependencies=[Depends(key_ok)])
    def discovery_table():
        return dict(discovery.table(), enabled=True) if discovery is not None else {"enabled": False}

    @app.post("/discovery/sweep", dependencies=[Depends(key_ok)])
    async def discovery_sweep():
        if discovery is None:
            raise HTTPException(409, "자동 탐색이 꺼져 있다(DISCOVERY=0)")
        await discovery.sweep(force=True)
        changed = await discovery.run_once()
        return dict(discovery.table(), changed=changed)

    @app.get("/apsetup", dependencies=[Depends(key_ok)])
    def apsetup_table():
        return apsetup.table() if apsetup is not None else {"enabled": False}

    @app.post("/apsetup/{cube}/retry", dependencies=[Depends(key_ok)])
    def apsetup_retry(cube: str):
        if apsetup is None:
            raise HTTPException(409, "공장 AP 자동 설정이 꺼져 있다(PROVISION_IFACE 비어 있음)")
        apsetup.retry(get_plug(cube).spec.mac)
        apsetup.last_scan = None              # 다음 차례에 바로 훑는다
        return apsetup.table()

    @app.get("/alerts", dependencies=[Depends(key_ok)])
    def alerts():
        return {"enabled": bool(settings.alerts and tail is not None), "alerts": list(gate.active)[::-1],
                "suppressed": dict(gate.suppressed), "suppressed_count": dict(gate.suppressed_count)}

    @app.get("/log", dependencies=[Depends(key_ok)])
    def recent(limit: int = Query(100, ge=1, le=300), cube: Optional[str] = None):
        return {"items": log.tail(limit, cube)}

    return app
