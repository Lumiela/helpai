# -*- coding: utf-8 -*-
"""Shelly Gen2+ RPC 클라이언트 — LAN HTTP (`POST http://<host>/rpc`). 설계 §4-2 `lan`.
클라우드 MQTT 경로는 mqtt.py 의 MqttRpc (같은 RpcBase).

  · 인증: Shelly.SetAuth 를 한 기기는 HTTP Digest(SHA-256, 사용자 admin). httpx.DigestAuth 가 처리한다.
  · 응답: {"id", "src", "result"} 또는 {"id", "src", "error": {"code", "message"}}.
  · 짧게 끊는다(기본 4 s). 긴급 정지는 기다리지 않고 다음 경로로 넘어가야 하므로.
"""
import itertools
import json
from typing import Any, Optional

import httpx

SCRIPT_NAME = "helpai-estop"

# Shelly 오류 코드 (Gen2 공통) 중 여기서 구분하는 것
ERR_NOT_FOUND = -105            # 없는 키(KVS) 등
ERR_METHOD_NOT_FOUND = 404      # 이 기기에 없는 메서드(예: Matter 미지원 펌웨어)


class ShellyError(RuntimeError):
    def __init__(self, code, message):
        super().__init__("%s: %s" % (code, message))
        self.code = code
        self.message = message


class ShellyAuthError(ShellyError):
    pass


class ShellyUnreachable(ShellyError):
    """이 경로로는 닿지 않는다(연결 실패·응답 없음·브로커 미접속). 다른 경로로 넘어갈 수 있다."""


class ShellyIdentityError(ShellyError):
    """응답한 기기가 허용 목록의 그 플러그가 아니다."""


class RpcBase:
    """경로(LAN HTTP · 클라우드 MQTT)와 상관없는 RPC 도우미. 하위 클래스가 rpc() 를 구현한다."""
    path = "?"
    host = "?"

    async def rpc(self, method: str, params: Optional[dict] = None) -> Any:   # pragma: no cover
        raise NotImplementedError

    async def aclose(self):
        pass

    async def script_find(self, name: str = SCRIPT_NAME) -> Optional[dict]:
        res = await self.rpc("Script.List")
        for s in (res or {}).get("scripts", []):
            if s.get("name") == name:
                return s
        return None

    async def script_eval(self, sid: int, code: str) -> Any:
        res = await self.rpc("Script.Eval", {"id": sid, "code": code})
        return (res or {}).get("result")


class ShellyClient(RpcBase):
    path = "lan"

    def __init__(self, host: str, password: Optional[str] = None, timeout: float = 4.0,
                 transport: Optional[httpx.AsyncBaseTransport] = None):
        self.host = host
        self.password = password
        self._ids = itertools.count(1)
        self._http = httpx.AsyncClient(timeout=timeout, transport=transport)

    async def aclose(self):
        await self._http.aclose()

    async def rpc(self, method: str, params: Optional[dict] = None) -> Any:
        body = {"id": next(self._ids), "method": method, "params": params or {}}
        auth = httpx.DigestAuth("admin", self.password) if self.password else None
        try:
            r = await self._http.post("http://%s/rpc" % self.host, json=body, auth=auth)
        except (httpx.TransportError, OSError) as e:
            raise ShellyUnreachable("unreachable", "%s: %s" % (type(e).__name__, str(e)[:120]))
        if r.status_code == 401:
            raise ShellyAuthError(401, "인증 실패(비밀번호 확인)")
        try:
            data = r.json()
        except (ValueError, json.JSONDecodeError):
            raise ShellyError(r.status_code, "응답이 JSON 아님: %s" % r.text[:80])
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            raise ShellyError(err.get("code"), err.get("message", ""))
        if r.status_code >= 400:
            raise ShellyError(r.status_code, r.text[:80])
        return data.get("result") if isinstance(data, dict) else None

# 참고: Script.Eval 에 사람이 입력한 문자열을 넣지 않는다(controller.EVAL_*). 예전 js_str() 은
# 한글을 \u 이스케이프로 만들었는데, Shelly 스크립트 엔진이 이를 syntax_error 로 거절하고 스크립트를 멈췄다.
