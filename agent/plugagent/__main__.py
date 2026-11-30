# -*- coding: utf-8 -*-
"""명령줄.

  python -m plugagent serve                                   LAN 화면·API + 감시 + Laya 경보
  python -m plugagent provision --cube CUBE001 --host 192.168.33.1 [--wifi] [--dry-run] [--no-reboot]
  python -m plugagent finalize  --cube CUBE001 --host <LAN 주소>  (현장 Wi-Fi 접속 확인 뒤 AP 끄기)
  python -m plugagent status    --cube CUBE001 [--host <주소>]
  python -m plugagent rpc       --cube CUBE001 [--via lan|mqtt] [--host <주소>] [--no-auth] Method [key=value …]
  python -m plugagent watch     --cube CUBE001 [--seconds 60]   (클라우드에서 플러그 토픽 받아 보기)
  python -m plugagent discover  [--subnet 192.168.0.0/24]       (LAN 의 Shelly 를 훑어 MAC·주소 표로)
  python -m plugagent report    [--since 2026-12-01] [--out DIR] (기록으로 단계 C 근거 표 + 가린 기록, 돌려줄 결과용)

공통: --env <파일> 로 KEY=VALUE 파일을 읽는다(노트북에서 .env 그대로).
설정은 환경변수(.env)와 PLUGS_FILE(기본 $DATA_DIR/plugs.yaml). 비밀은 명령줄 인자로 받지 않는다.
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

from .config import ConfigError, load_plugs, load_settings, plugs_by_cube, read_script
from .controller import Plug
from .log import JsonlLog
from .provision import PasswordStore, PlanOnly, ProvisionError, finalize, provision
from .shelly import ShellyClient, ShellyError


def _plugs_file(s):
    return s.plugs_file or (s.data_dir / "plugs.yaml")


def _spec(s, cube):
    specs = plugs_by_cube(load_plugs(_plugs_file(s)))
    if cube not in specs:
        raise ConfigError("허용 목록(%s)에 %s 가 없다" % (_plugs_file(s), cube))
    return specs[cube]


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


async def _provision(a, s):
    spec = _spec(s, a.cube)
    code, ver = read_script(s.script_path)
    store = PasswordStore(s.secrets_dir)
    real = ShellyClient(a.host, password=store.get(spec.mac))
    try:
        c = PlanOnly(real) if a.dry_run else real
        res = await provision(c, s, spec, code, ver, store, set_wifi=a.wifi, reboot=not a.no_reboot)
    finally:
        await real.aclose()
    if a.dry_run:
        res["writes"] = [(m, _redact(p)) for m, p in res["writes"]]
    else:
        JsonlLog(s.log_dir).write("provision", cube=spec.cube, mac=spec.mac, result="ok",
                                  script_ver=ver, rebooted=res["rebooted"])
    _print(res)


def _redact(p):
    """dry-run 출력에서 비밀을 가린다."""
    s = json.dumps(p, ensure_ascii=False)
    d = json.loads(s)

    def walk(x):
        if isinstance(x, dict):
            return {k: ("***" if k in ("pass", "ha1") else walk(v)) for k, v in x.items()}
        if isinstance(x, list):
            return [walk(v) for v in x]
        return x
    return walk(d)


async def _finalize(a, s):
    spec = _spec(s, a.cube)
    store = PasswordStore(s.secrets_dir)
    c = ShellyClient(a.host, password=store.get(spec.mac))
    try:
        _print(await finalize(c, spec))
    finally:
        await c.aclose()


async def _status(a, s):
    spec = _spec(s, a.cube)
    host = a.host or spec.host
    if not host:
        raise ConfigError("주소가 없다: --host 또는 plugs.yaml host")
    store = PasswordStore(s.secrets_dir)
    c = ShellyClient(host, password=store.get(spec.mac))
    try:
        _print(await Plug(spec, s, JsonlLog(s.log_dir), c).status())
    finally:
        await c.aclose()


async def _rpc(a, s):
    from .tools import parse_kv, rpc_cmd

    spec = _spec(s, a.cube)
    params = parse_kv(a.params)
    if a.params_file:
        with open(a.params_file, encoding="utf-8") as f:
            params.update(json.load(f))
    pw = None if a.no_auth else PasswordStore(s.secrets_dir).get(spec.mac)
    _print(await rpc_cmd(s, spec, a.method, params, a.via, a.host, pw))


async def _discover(a, s):
    """한 번 훑어서 표로 — 현장 설정 때 플러그 MAC·주소를 찾는 데 쓴다. 아무 기기에도 쓰지 않는다."""
    from .discovery import Discovery, check_subnets

    store = PasswordStore(s.secrets_dir)
    try:
        specs = load_plugs(_plugs_file(s))
    except (OSError, ConfigError):
        specs = []
    plugs = {p.cube: Plug(p, s, JsonlLog(s.log_dir)) for p in specs}
    subnets = check_subnets(a.subnet) if a.subnet else None
    d = Discovery(s, plugs, JsonlLog(s.log_dir), store, subnets=subnets)
    if not d.subnets:
        raise ConfigError("훑을 망을 모른다: --subnet 192.168.0.0/24 또는 DISCOVERY_SUBNETS")
    await d.sweep(force=True)
    for p in plugs.values():
        if p.spec.mac not in d.found:
            await d.resolve(p)
    _print(d.table())


async def _watch(a, s):
    from .tools import watch_cmd

    n = await watch_cmd(s, _spec(s, a.cube), a.seconds)
    print("# 받은 메시지 %d 개" % n)


def _serve(s):
    import uvicorn

    from .alerts import ShadowTail
    from .app import create_app

    from .mqtt import MqttLink, MqttRpc
    from .poller import Poller

    log = JsonlLog(s.log_dir)
    store = PasswordStore(s.secrets_dir)
    specs = load_plugs(_plugs_file(s))
    link = MqttLink(s, [p.cube for p in specs], log) if s.mqtt_ready else None
    plugs = {}
    for spec in specs:
        client = ShellyClient(spec.host, password=store.get(spec.mac)) if spec.host else None
        mq = MqttRpc(link, spec.cube, spec.mac) if link else None
        plugs[spec.cube] = Plug(spec, s, log, client, mq)
    tail = ShadowTail(s.collector_log_dir) if s.alerts else None
    poller = Poller(plugs, log, s.poll_s, mqtt_poll_s=s.mqtt_poll_s)
    disc = None
    if s.discovery:
        from .discovery import Discovery
        disc = Discovery(s, plugs, log, store, needs=lambda cube: (poller.last.get(cube) or {}).get("path") != "lan")
    aps = None
    if s.provision_iface:
        from .apsetup import ApSetup
        aps = ApSetup(s, plugs, log, store)
    app = create_app(s, plugs, log, poller=poller, tail=tail, mqtt_link=link, discovery=disc, apsetup=aps)
    uvicorn.run(app, host=s.ui_host, port=s.ui_port, log_level="info")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="plugagent")
    ap.add_argument("--env", action="append", help="KEY=VALUE 설정 파일(.env). 여러 번 가능, 앞의 파일 값이 이긴다")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    p = sub.add_parser("provision")
    p.add_argument("--cube", required=True)
    p.add_argument("--host", default="192.168.33.1")
    p.add_argument("--wifi", action="store_true", help="SITE_WIFI_SSID/PASS 를 플러그에 넣는다(공장 AP 로 붙었을 때)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-reboot", action="store_true")
    f = sub.add_parser("finalize")
    f.add_argument("--cube", required=True)
    f.add_argument("--host", required=True)
    st = sub.add_parser("status")
    st.add_argument("--cube", required=True)
    st.add_argument("--host")
    r = sub.add_parser("rpc")
    r.add_argument("--cube", required=True)
    r.add_argument("--via", choices=("lan", "mqtt"), default="lan")
    r.add_argument("--host")
    r.add_argument("--no-auth", action="store_true", help="저장된 플러그 비밀번호를 쓰지 않는다(공장 초기 기기)")
    r.add_argument("--params-file", help="JSON 파일(중첩된 config 를 넣을 때)")
    r.add_argument("method")
    r.add_argument("params", nargs="*", help="key=value (값은 JSON 이면 JSON)")
    dsc = sub.add_parser("discover")
    dsc.add_argument("--subnet", action="append", help="훑을 사설망(여러 번 가능). 비우면 DISCOVERY_SUBNETS 또는 내 /24")
    w = sub.add_parser("watch")
    w.add_argument("--cube", required=True)
    w.add_argument("--seconds", type=float, default=60)
    rp = sub.add_parser("report")
    rp.add_argument("--since", help="이 날짜(YYYY-MM-DD, KST) 기록부터")
    rp.add_argument("--out", help="결과 폴더 (기본 $DATA_DIR/report)")
    a = ap.parse_args(argv)
    try:
        if a.env:
            from .tools import load_env_file
            for f in a.env:
                load_env_file(f)
        s = load_settings()
        if a.cmd == "serve":
            _serve(s)
        elif a.cmd == "provision":
            asyncio.run(_provision(a, s))
        elif a.cmd == "finalize":
            asyncio.run(_finalize(a, s))
        elif a.cmd == "status":
            asyncio.run(_status(a, s))
        elif a.cmd == "rpc":
            asyncio.run(_rpc(a, s))
        elif a.cmd == "watch":
            asyncio.run(_watch(a, s))
        elif a.cmd == "discover":
            asyncio.run(_discover(a, s))
        elif a.cmd == "report":
            from .report import build
            out = Path(a.out) if a.out else s.data_dir / "report"
            res = build(s, out, since=a.since)
            print((out / "summary.txt").read_text(encoding="utf-8"), end="")
            print("결과 폴더: %s (기록 %d 줄)" % (out, res["lines"]))
    except (ConfigError, ProvisionError, ShellyError, RuntimeError, ValueError, OSError) as e:
        print("오류: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
