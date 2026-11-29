# -*- coding: utf-8 -*-
"""가짜 브로커 + 가짜 paho 클라이언트. 플러그(FakeShelly)는 `<prefix>/rpc` 요청에 `<src>/rpc` 로 답한다.

전달은 별도 스레드에서 한다(paho 처럼) — MqttLink 의 call_soon_threadsafe 경로를 실제로 탄다.
"""
import json
import threading

from .fake_shelly import RpcErr


def topic_match(flt: str, topic: str) -> bool:
    f, t = flt.split("/"), topic.split("/")
    for i, part in enumerate(f):
        if part == "#":
            return True
        if i >= len(t) or (part != "+" and part != t[i]):
            return False
    return len(f) == len(t)


class Msg:
    def __init__(self, topic, payload):
        self.topic, self.payload = topic, payload


class FakeBroker:
    def __init__(self):
        self.devices = {}             # prefix → FakeShelly
        self.clients = []
        self.published = []           # (topic, payload)
        self.drop = False             # 플러그가 클라우드에 없음(응답 없음)
        self.refuse = None            # 접속 거절 코드

    def attach(self, prefix, fake):
        self.devices[prefix] = fake

    def factory(self, client_id):
        c = FakePaho(self, client_id)
        self.clients.append(c)
        return c

    def deliver(self, topic, payload):
        for c in list(self.clients):
            if c.connected and any(topic_match(f, topic) for f in c.subs):
                cb = c.on_message
                threading.Thread(target=cb, args=(c, None, Msg(topic, payload)), daemon=True).start()

    def emit(self, topic, obj):
        payload = obj if isinstance(obj, (bytes, str)) else json.dumps(obj)
        if isinstance(payload, str):
            payload = payload.encode()
        self.deliver(topic, payload)

    def on_publish(self, topic, payload):
        self.published.append((topic, payload))
        self.deliver(topic, payload if isinstance(payload, bytes) else payload.encode())   # 구독자에게 되돌아온다(echo)
        for prefix, fake in self.devices.items():
            if topic == prefix + "/rpc":
                if self.drop:
                    return
                req = json.loads(payload)
                resp = {"id": req["id"], "src": fake.info["id"], "dst": req["src"]}
                try:
                    resp["result"] = fake.handle(req["method"], req.get("params") or {})
                except RpcErr as e:
                    resp["error"] = {"code": e.code, "message": e.msg}
                self.emit(req["src"] + "/rpc", resp)


class FakePaho:
    def __init__(self, broker, client_id):
        self.broker = broker
        self.client_id = client_id
        self.subs = []
        self.connected = False
        self.auth = None
        self.tls = None
        self.target = None
        self.on_connect = self.on_disconnect = self.on_message = None

    def username_pw_set(self, u, p):
        self.auth = (u, p)

    def tls_set(self, **kw):
        self.tls = kw

    def reconnect_delay_set(self, **kw):
        pass

    def connect_async(self, host, port, keepalive=60):
        self.target = (host, port)

    def loop_start(self):
        rc = self.broker.refuse or 0
        self.connected = rc == 0
        self.on_connect(self, None, {}, rc, None)

    def loop_stop(self):
        pass

    def disconnect(self):
        if self.connected:
            self.connected = False
            self.on_disconnect(self, None, {}, 0, None)

    def drop_connection(self):
        self.connected = False
        self.on_disconnect(self, None, {}, 7, None)

    def subscribe(self, topic, qos=0):
        self.subs.append(topic)

    def publish(self, topic, payload, qos=0, retain=False):
        self.broker.on_publish(topic, payload)
