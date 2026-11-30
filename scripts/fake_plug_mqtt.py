# -*- coding: utf-8 -*-
"""가짜 플러그(MQTT) — 실물 Shelly 없이 브로커·ACL 경로를 확인한다. docs/03 §5 (백엔드 검토).

실물 플러그가 프로비저닝 뒤 하는 것과 같은 토픽·계정으로 브로커에 붙는다.
  · 계정: 인스턴스 브로커 계정(사용자명 = IID)  · client id: <IID>-<CUBE>-plugsim (실물 플러그는 <IID>-<CUBE>-plug)
  · 구독: device/<app>/<CUBE>/plug/rpc
  · 발행: …/plug/online (LWT, retained) · …/plug/status/switch:0 (retained) · …/plug/events/rpc · <src>/rpc (응답)
RPC 응답은 agent 시험용 가짜 Shelly(agent/tests/fake_shelly.py)가 만든다 — 래치 흉내까지. 실제 전원은 없다.

끝날 때 자기가 남긴 retained 메시지(online · status/switch:0)를 지운다.
시작할 때 그 큐브에 이미 "online=true" 가 남아 있으면(실물 플러그가 있을 수 있음) 멈춘다. --force 로 무시.

  python scripts/fake_plug_mqtt.py --env scripts/backend_check.env [--seconds 120]
"""
import argparse
import json
import os
import signal
import ssl
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "agent"))

from plugagent.config import CUBE_RE, load_settings   # noqa: E402
from plugagent.tools import load_env_file              # noqa: E402
from tests.fake_shelly import FakeShelly, RpcErr       # noqa: E402

FAKE_MAC = "02AB00C0FFEE"          # 로컬 관리 MAC(첫 바이트 02) — 실제 기기와 겹치지 않는다


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="fake_plug_mqtt")
    ap.add_argument("--env", action="append", help="KEY=VALUE 파일(IID·MQTT_* · CUBE_SN)")
    ap.add_argument("--cube", help="큐브 SN (기본: CUBE_SN)")
    ap.add_argument("--seconds", type=float, default=120, help="이 시간 뒤 스스로 끝낸다")
    ap.add_argument("--force", action="store_true", help="이미 online=true 가 남아 있어도 붙는다")
    a = ap.parse_args(argv)
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    for f in a.env or []:
        load_env_file(f)
    s = load_settings()
    cube = a.cube or os.environ.get("CUBE_SN", "")
    if not (s.iid and s.mqtt_password and CUBE_RE.match(cube)):
        print("IID · MQTT_PASSWORD · CUBE_SN(CUBE+숫자 3자리) 가 필요하다", file=sys.stderr)
        return 2

    import paho.mqtt.client as mqtt

    prefix = s.topic_prefix(cube)
    dev = FakeShelly(mac=FAKE_MAC, dev_id="shellyplugmg3-" + FAKE_MAC.lower())
    dev.install_script(running=True)
    retained_seen = {}
    ready = threading.Event()
    stop = threading.Event()
    state = {"rx": 0, "tx": 0, "suback": None}

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="%s-%s-plugsim" % (s.iid, cube),
                    protocol=mqtt.MQTTv311)
    c.username_pw_set(s.mqtt_user, s.mqtt_password)
    if s.mqtt_tls:
        c.tls_set(ca_certs=s.mqtt_ca_file or None, cert_reqs=ssl.CERT_REQUIRED)
    c.will_set(prefix + "/online", "false", qos=1, retain=True)

    def pub(rest, obj, retain=False):
        payload = obj if isinstance(obj, str) else json.dumps(obj, separators=(",", ":"))
        c.publish(prefix + "/" + rest, payload, qos=1, retain=retain)
        state["tx"] += 1

    def switch_status():
        return dev.handle("Switch.GetStatus", {"id": 0})

    def on_connect(cl, ud, flags, rc, props=None):
        if rc != 0:
            say("접속 거절: %s — 계정·비밀번호 확인" % rc)
            stop.set()
            return
        say("브로커 접속 %s:%d (client id %s)" % (s.mqtt_host, s.mqtt_port, cl._client_id.decode()))
        # 먼저 남아 있는 retained 를 본다(실물 플러그가 있는지)
        cl.subscribe([(prefix + "/online", 1), (prefix + "/rpc", 1)])

    def on_subscribe(cl, ud, mid, reason_codes, props=None):
        codes = [getattr(r, "value", r) for r in reason_codes]
        state["suback"] = codes
        if any(x >= 0x80 for x in codes):
            say("구독 거절(SUBACK %s) — 이 계정의 ACL 에 %s/# 가 없다(등록 안 된 큐브 SN?)" % (codes, prefix))
            stop.set()
            return
        threading.Timer(1.0, start_device).start()   # retained 가 도착할 시간

    def start_device():
        if stop.is_set():
            return
        if retained_seen.get("online") == "true" and not a.force:
            say("이 큐브에 online=true 가 이미 남아 있다 — 실물 플러그가 있을 수 있어 멈춤(--force 로 무시)")
            stop.set()
            return
        pub("online", "true", retain=True)
        pub("status/switch:0", switch_status(), retain=True)
        say("가짜 플러그 준비 — %s/rpc 를 기다림 (기기 ID %s)" % (prefix, dev.info["id"]))
        ready.set()

    def on_message(cl, ud, msg):
        rest = msg.topic[len(prefix) + 1:] if msg.topic.startswith(prefix + "/") else msg.topic
        if rest == "online" and msg.retain:
            retained_seen["online"] = msg.payload.decode("utf-8", "replace")
            return
        if rest != "rpc":
            return
        state["rx"] += 1
        try:
            req = json.loads(msg.payload)
        except ValueError:
            say("rpc: JSON 아님 — 무시")
            return
        rid, src, method, params = req.get("id"), req.get("src"), req.get("method"), req.get("params") or {}
        before = switch_status()
        body = {"id": rid, "src": dev.info["id"], "dst": src}
        try:
            body["result"] = dev.handle(method, params)
        except RpcErr as e:
            body["error"] = {"code": e.code, "message": e.msg}
        except Exception as e:   # noqa: BLE001
            body["error"] = {"code": -1, "message": "fake: %s" % e}
        if src:
            cl.publish(src + "/rpc", json.dumps(body, separators=(",", ":")), qos=1)
            state["tx"] += 1
        say("rpc %-20s → %s" % (method, "error %s" % body["error"]["code"] if "error" in body else "ok"))
        after = switch_status()
        if after["output"] != before["output"] or after["source"] != before["source"]:
            pub("status/switch:0", after, retain=True)
            pub("events/rpc", {"src": dev.info["id"], "dst": prefix + "/events", "method": "NotifyStatus",
                               "params": {"ts": time.time(), "switch:0": {"id": 0, "output": after["output"],
                                                                          "source": after["source"]}}})
        if method == "Script.Eval" and "error" not in body and str(params.get("code", "")).startswith(("estop", "release")):
            name = "estop" if params["code"].startswith("estop") else "release"
            pub("events/rpc", {"src": dev.info["id"], "dst": prefix + "/events", "method": "NotifyEvent",
                               "params": {"ts": time.time(), "events": [{"component": "script:1", "id": 1,
                                                                         "event": name, "ts": time.time()}]}})

    c.on_connect, c.on_subscribe, c.on_message = on_connect, on_subscribe, on_message
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda *_: stop.set())
        except (ValueError, OSError):
            pass
    c.connect_async(s.mqtt_host, s.mqtt_port, keepalive=30)
    c.loop_start()
    t_end = time.time() + a.seconds
    while not stop.is_set() and time.time() < t_end:
        time.sleep(0.2)
    rc = 0 if ready.is_set() else 3
    if ready.is_set():
        # 남긴 retained 지우기(빈 payload + retain). 정상 종료라 LWT 는 나가지 않는다.
        for rest in ("status/switch:0", "online"):
            c.publish(prefix + "/" + rest, b"", qos=1, retain=True).wait_for_publish(3)
        say("retained 지움 · 받은 rpc %d · 보낸 메시지 %d" % (state["rx"], state["tx"]))
    c.loop_stop()
    c.disconnect()
    say("끝")
    return rc


if __name__ == "__main__":
    sys.exit(main())
