# -*- coding: utf-8 -*-
"""실기 확인용 도구 — docs/01_실기_확인_절차서.md 에서 쓴다.

  rpc   : 플러그에 RPC 하나를 LAN 또는 클라우드 MQTT 로. 결과·응답한 기기 ID(src)를 그대로 보여 준다.
  watch : 클라우드 브로커에서 그 큐브의 플러그 토픽(…/<CUBE>/plug/#)을 정해진 시간 동안 받아 출력.
  --env : KEY=VALUE 파일을 환경변수로 읽는다(노트북에서 .env 를 그대로 쓰기). 여러 번 줄 수 있다.
          이미 있는 값은 덮어쓰지 않고, 빈 값(KEY=)은 건너뛴다 → 앞의 파일 값이 이긴다.

비밀은 출력하지 않는다(MQTT.GetConfig 의 pass 등은 가린다).
"""
import asyncio
import json
import os
import time
from pathlib import Path
from typing import Dict, List, Optional

SECRET_KEYS = ("pass", "password", "ha1")


def load_env_file(path: Path, environ=None) -> List[str]:
    env = os.environ if environ is None else environ
    loaded = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        if v == "":
            continue                     # 빈 값 = 안 넣은 것. 다른 --env 파일의 값을 막지 않는다
        if k and k not in env:
            env[k] = v
            loaded.append(k)
    return loaded


def parse_kv(items: List[str]) -> Dict:
    """['id=0', 'on=false', 'code=state()'] → {"id": 0, "on": False, "code": "state()"}.
    값이 JSON 으로 읽히면 JSON(숫자·true/false·null·{…}·[…]), 아니면 문자열."""
    out = {}
    for it in items:
        if "=" not in it:
            raise ValueError("key=value 형식 아님: %r" % it)
        k, v = it.split("=", 1)
        try:
            out[k] = json.loads(v)
        except ValueError:
            out[k] = v
    return out


def redact(x):
    if isinstance(x, dict):
        return {k: ("***" if k in SECRET_KEYS and v not in (None, "") else redact(v)) for k, v in x.items()}
    if isinstance(x, list):
        return [redact(v) for v in x]
    return x


async def connect_link(settings, cubes, timeout: float = 8.0):
    from .mqtt import MqttLink

    link = MqttLink(settings, cubes)
    # 점검 명령은 serve 와 다른 client id 로 붙는다. 같은 id 면 브로커가 먼저 붙은 쪽(돌고 있는 serve,
    # 또는 함께 띄운 watch)을 끊는다 — 젯슨은 host 망이라 호스트 이름까지 같다. (2026-11-30 점검 스크립트에서 발견)
    link.client_id = "%s-cli%d" % (link.client_id, os.getpid() % 100000)
    link.start(asyncio.get_running_loop())
    t0 = time.time()
    while not link.connected:
        if time.time() - t0 > timeout:
            err = link.stats.get("last_error") or "응답 없음"
            link.stop()
            raise RuntimeError("브로커 접속 실패(%.0f s): %s" % (timeout, err))
        await asyncio.sleep(0.1)
    await asyncio.sleep(0.3)            # 구독이 자리 잡을 시간
    return link


async def rpc_cmd(settings, spec, method: str, params: Dict, via: str, host: Optional[str],
                  password: Optional[str]) -> dict:
    t0 = time.time()
    if via == "lan":
        from .shelly import ShellyClient

        h = host or spec.host
        if not h:
            raise RuntimeError("LAN 주소가 없다: --host 또는 plugs.yaml host")
        c = ShellyClient(h, password=password)
        try:
            res = await c.rpc(method, params)
        finally:
            await c.aclose()
        src = None
    else:
        link = await connect_link(settings, [spec.cube])
        try:
            res, src = await link.rpc(spec.cube, method, params, timeout=6.0)
        finally:
            link.stop()
    return {"via": via, "method": method, "ms": round((time.time() - t0) * 1000), "src": src,
            "src_matches_mac": (spec.mac.lower() in str(src).lower()) if src else None,
            "result": redact(res)}


async def watch_cmd(settings, spec, seconds: float, printer=print) -> int:
    link = await connect_link(settings, [spec.cube])
    n = [0]

    def hook(cube, rest, payload):
        n[0] += 1
        text = payload.decode("utf-8", "replace") if isinstance(payload, (bytes, bytearray)) else str(payload)
        try:
            text = json.dumps(redact(json.loads(text)), ensure_ascii=False)
        except ValueError:
            pass
        printer("%s  %s  %s" % (time.strftime("%H:%M:%S"), rest, text))

    link.raw_hook = hook
    printer("# 구독 %s/#  (%.0f 초)" % (settings.topic_prefix(spec.cube), seconds))
    try:
        await asyncio.sleep(seconds)
    finally:
        link.stop()
    return n[0]
