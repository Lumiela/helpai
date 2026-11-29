# -*- coding: utf-8 -*-
"""가짜 Shelly Plug M Gen3 — httpx.MockTransport 로 /rpc 를 흉내 낸다.

실제 기기 동작 중 설계가 기대는 것만: Switch · Script(List/Create/PutCode/SetConfig/Start/Stop/Eval)
· KVS · *.SetConfig · SetAuth · Reboot. 스크립트가 돌고 있으면 래치 강제(켜면 바로 꺼짐)도 흉내 낸다.
Script.Eval 은 estop("…") · release("…") · state() 세 가지만 해석한다(인자는 JSON 문자열 리터럴이어야 함).
"""
import json
import re

import httpx

EVAL_RE = re.compile(r'^(estop|release)\((?:("(?:[^"\\]|\\.)*"))?\)$')


class FakeShelly:
    def __init__(self, mac="A0B1C2D3E4F5", model="S3PL-30110EU", dev_id="shellyplugmg3-a0b1c2d3e4f5"):
        self.info = {"id": dev_id, "mac": mac, "model": model, "gen": 3, "app": "PlugMG3", "auth_en": False}
        self.output = True
        self.apower = 12.5
        self.errors = []
        self.source = "init"
        self.kvs = {}
        self.scripts = {}            # id → {"name","code","enable","running"}
        self.config = {}
        self.calls = []
        self.unreachable = False
        self.rebooted = 0
        self.no_methods = set()      # 이 펌웨어에 없는 메서드
        self.script_estop = None     # 스크립트 기억이 KVS 와 다른 상황을 만들 때만 (None = KVS 와 같음)

    # ── 스크립트 흉내 ──
    def _running_estop_script(self):
        return any(s["running"] and s["name"] == "helpai-estop" for s in self.scripts.values())

    def _latched(self):
        return self.kvs.get("estop") == "1"

    def _set_output(self, on, source):
        self.output = bool(on)
        self.source = source
        if self.output and self._latched() and self._running_estop_script():
            self.output = False          # 스크립트의 상태 처리기가 다시 끈다
            self.source = "loopback"

    def _eval(self, sid, code):
        s = self.scripts.get(sid)
        if s is None or not s["running"]:
            raise RpcErr(-103, "Script not running")
        if "\\u" in code:
            # 실기(2026-11-28): 이 엔진은 문자열의 \u 이스케이프를 syntax_error 로 거절하고 스크립트를 멈춘다
            s["running"] = False
            raise RpcErr(-2, "syntax_error")
        if code == "state()":
            return json.dumps({"estop": self.script_estop if self.script_estop is not None else self._latched(),
                               "ready": True, "ver": 3})
        m = EVAL_RE.match(code)
        if not m:
            raise RpcErr(-103, "unsupported in fake: %s" % code)
        self.script_estop = None
        if m.group(1) == "estop":
            self.kvs["estop"] = "1"
            self._set_output(False, "loopback")
        else:
            self.kvs["estop"] = "0"
        return "ok"

    # ── RPC ──
    def handle(self, method, p):
        self.calls.append((method, p))
        if method in self.no_methods:
            raise RpcErr(404, "No handler for %s" % method)
        if method == "Shelly.GetDeviceInfo":
            return dict(self.info)
        if method == "Switch.GetStatus":
            return {"id": 0, "source": self.source, "output": self.output, "apower": self.apower if self.output else 0.0,
                    "voltage": 221.3, "current": 0.06 if self.output else 0.0, "temperature": {"tC": 31.0},
                    "errors": list(self.errors)}
        if method == "Switch.Set":
            was = self.output
            self._set_output(p["on"], "HTTP_in")
            return {"was_on": was}
        if method == "Script.List":
            return {"scripts": [{"id": i, "name": s["name"], "enable": s["enable"], "running": s["running"]}
                                for i, s in self.scripts.items()]}
        if method == "Script.Create":
            sid = max(self.scripts, default=0) + 1
            self.scripts[sid] = {"name": p["name"], "code": "", "enable": False, "running": False}
            return {"id": sid}
        if method == "Script.PutCode":
            s = self.scripts[p["id"]]
            s["code"] = (s["code"] if p.get("append") else "") + p["code"]
            return {"len": len(s["code"])}
        if method == "Script.SetConfig":
            self.scripts[p["id"]]["enable"] = p["config"]["enable"]
            return {"restart_required": False}
        if method == "Script.Start":
            self.scripts[p["id"]]["running"] = True
            if self._latched():
                self.output = False
            return {"was_running": False}
        if method == "Script.Stop":
            self.scripts[p["id"]]["running"] = False
            return {"was_running": True}
        if method == "Script.Eval":
            return {"result": self._eval(p["id"], p["code"])}
        if method == "KVS.Get":
            if p["key"] not in self.kvs:
                raise RpcErr(-105, "Argument 'key', value '%s' not found!" % p["key"])
            return {"etag": "x", "value": self.kvs[p["key"]]}
        if method == "KVS.Set":
            self.kvs[p["key"]] = p["value"]
            return {"etag": "x"}
        if method == "Shelly.SetAuth":
            self.config["auth"] = p
            self.info["auth_en"] = True
            return None
        if method == "Shelly.Reboot":
            self.rebooted += 1
            return None
        if method == "WiFi.GetStatus":
            return {"status": "got ip", "sta_ip": "192.168.0.50"}
        if method.endswith(".SetConfig"):
            self.config.setdefault(method, []).append(p)
            return {"restart_required": method in ("MQTT.SetConfig", "WiFi.SetConfig")}
        raise RpcErr(404, "No handler for %s" % method)

    def transport(self):
        def h(request: httpx.Request):
            if self.unreachable:
                raise httpx.ConnectError("no route", request=request)
            if request.method == "GET" and request.url.path == "/shelly":
                return httpx.Response(200, json=self.shelly_info())
            body = json.loads(request.content)
            try:
                res = self.handle(body["method"], body.get("params") or {})
                return httpx.Response(200, json={"id": body["id"], "src": self.info["id"], "result": res})
            except RpcErr as e:
                return httpx.Response(200, json={"id": body["id"], "src": self.info["id"],
                                                 "error": {"code": e.code, "message": e.msg}})
        return httpx.MockTransport(h)

    def shelly_info(self):
        """GET /shelly — 인증 없이 주는 기기 정보(Gen2+)."""
        mac = self.info["mac"]
        return {"name": None, "id": self.info["id"], "mac": mac, "slot": 0, "model": self.info["model"],
                "gen": self.info["gen"], "fw_id": "fake", "ver": "1.0.0", "app": self.info["app"],
                "auth_en": self.info["auth_en"], "auth_domain": self.info["id"] if self.info["auth_en"] else None}

    def install_script(self, running=True):
        self.scripts[1] = {"name": "helpai-estop", "code": "//", "enable": True, "running": running}


class FakeLan:
    """주소 → 기기. 없는 주소는 연결 실패. 하나의 transport 로 여러 기기를 흉내 낸다(서브넷 훑기 시험)."""

    def __init__(self):
        self.devices = {}            # host → FakeShelly
        self.other = {}              # host → (status, body) Shelly 아닌 기기
        self.hits = []

    def transport(self):
        def h(request: httpx.Request):
            host = request.url.host
            self.hits.append((request.method, host, request.url.path))
            if host in self.other:
                st, body = self.other[host]
                return httpx.Response(st, text=body)
            dev = self.devices.get(host)
            if dev is None:
                raise httpx.ConnectError("no route to %s" % host, request=request)
            return dev.transport().handle_request(request)
        return httpx.MockTransport(h)


class RpcErr(Exception):
    def __init__(self, code, msg):
        self.code, self.msg = code, msg
