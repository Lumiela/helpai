# -*- coding: utf-8 -*-
"""백엔드 담당자용 점검 — docs/03_백엔드_검토_안내.md §5.

  1. 코드 시험   : agent 단위 시험(가짜 Shelly·가짜 브로커). 기기·브로커·계정 없이.
  2. 브로커 시험 : scripts/backend_check.env 가 채워져 있을 때만. 가짜 플러그(fake_plug_mqtt.py)를
                   큐브 SN 토픽에 붙이고, agent 명령(rpc --via mqtt · watch)이 실제 브로커·ACL 을 통과하는지 본다.
                   실물 플러그·큐브 전원에는 아무것도 보내지 않는다. 끝나면 남긴 retained 를 지운다.
  3. 결과        : _check/plug_backend_check_<날짜>.txt (비밀번호 없음, IID 가림) — 이 파일만 돌려준다.

  bash scripts/backend_check.sh            # 가상환경을 만들어 이 파일을 부른다(권장)
  python scripts/backend_check.py [--env scripts/backend_check.env] [--skip-tests] [--skip-mqtt]
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENT = ROOT / "agent"
FAKE_MAC = "02AB00C0FFEE"   # fake_plug_mqtt.py 와 같아야 한다

LINES = []
FAILS = []


def out(msg=""):
    print(msg, flush=True)
    LINES.append(msg)


def ok(msg):
    out("  ✅ " + msg)


def bad(msg):
    out("  ❌ " + msg)
    FAILS.append(msg)


def note(msg):
    out("  ·  " + msg)


def read_env(path):
    env = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        t = raw.strip()
        if not t or t.startswith("#") or "=" not in t:
            continue
        k, v = t.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        env[k.strip()] = v
    return env


def child_env(extra=None):
    e = dict(os.environ)
    e["PYTHONUTF8"] = "1"
    e["PYTHONIOENCODING"] = "utf-8"
    e.update(extra or {})
    return e


# ── 1. 코드 시험 ──
def run_tests():
    out("== 1. 코드 시험 (기기·브로커 없이)")
    t0 = time.time()
    p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
                       cwd=str(AGENT), env=child_env(), capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    text = p.stdout + p.stderr
    m = re.search(r"Ran (\d+) tests? in", text)
    n = m.group(1) if m else "?"
    last = [l for l in text.strip().splitlines() if l.strip()][-1:] or [""]
    if p.returncode == 0:
        ok("단위 시험 %s 개 통과 (%.0f s)" % (n, time.time() - t0))
    else:
        bad("단위 시험 실패 — %s 개 중: %s" % (n, last[0]))
        for l in text.splitlines():
            if l.startswith(("FAIL:", "ERROR:")):
                note(l)


# ── 2. 브로커 시험 ──
def agent_cmd(envf, data_env, *args, timeout=40):
    cmd = [sys.executable, "-m", "plugagent", "--env", str(envf)] + list(args)
    p = subprocess.run(cmd, cwd=str(AGENT), env=child_env(data_env), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def rpc(envf, data_env, cube, method, *params):
    rc, so, se = agent_cmd(envf, data_env, "rpc", "--via", "mqtt", "--cube", cube, method, *params)
    if rc != 0:
        return None, (se or so).strip().splitlines()[-1:] or ["?"]
    try:
        return json.loads(so), None
    except ValueError:
        return None, [so.strip()[:200]]


def run_mqtt(envf):
    out("")
    out("== 2. 브로커 시험 (가짜 플러그 · %s)" % envf.name)
    env = read_env(envf)
    need = [k for k in ("IID", "MQTT_PASSWORD", "CUBE_SN") if not env.get(k)]
    if need:
        note("건너뜀 — %s 에 %s 가 비어 있다 (docs/03 §5-2)" % (envf.name, ", ".join(need)))
        return None
    cube, iid, pw = env["CUBE_SN"], env["IID"], env["MQTT_PASSWORD"]
    if not re.match(r"^CUBE\d{3}$", cube):
        bad("CUBE_SN 형식 아님(CUBE+숫자 3자리): %s" % cube)
        return pw
    note("브로커 %s:%s · TLS %s · 인스턴스 %s… · 큐브 %s · 토픽 device/%s/%s/plug/#"
         % (env.get("MQTT_HOST", "smartcubens.duckdns.org"), env.get("MQTT_PORT", "8443"),
            env.get("MQTT_TLS", "1"), iid[:4], cube, env.get("AG_APP", "helpai.cube"), cube))

    tmp = Path(tempfile.mkdtemp(prefix="plugcheck-"))
    (tmp / "plugs.yaml").write_text('plugs:\n  - mac: "%s"\n    cube: %s\n' % (FAKE_MAC, cube), encoding="utf-8")
    data_env = {"DATA_DIR": str(tmp), "PLUGS_FILE": str(tmp / "plugs.yaml"), "MQTT_ENABLE": "1"}

    # 가짜 플러그 띄우기
    fake_log = tmp / "fake_plug.log"
    fp = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "fake_plug_mqtt.py"), "--env", str(envf),
                           "--seconds", "45"], cwd=str(ROOT), env=child_env(),
                          stdout=open(fake_log, "w", encoding="utf-8"), stderr=subprocess.STDOUT)
    t0 = time.time()
    while time.time() - t0 < 20:
        txt = fake_log.read_text(encoding="utf-8", errors="replace") if fake_log.exists() else ""
        if "가짜 플러그 준비" in txt or fp.poll() is not None:
            break
        time.sleep(0.3)
    txt = fake_log.read_text(encoding="utf-8", errors="replace")
    if "가짜 플러그 준비" not in txt:
        fp.kill()
        bad("가짜 플러그가 브로커에 붙지 못했다")
        for l in txt.strip().splitlines()[-5:]:
            note(l.replace(iid, iid[:4] + "…"))
        return pw
    ok("가짜 플러그 접속·구독 통과 (인스턴스 계정, client id <IID>-%s-plugsim)" % cube)

    # agent 쪽 받아 보기(watch)를 같이 띄운다
    watch_log = tmp / "watch.log"
    wp = subprocess.Popen([sys.executable, "-m", "plugagent", "--env", str(envf), "watch", "--cube", cube,
                           "--seconds", "20"], cwd=str(AGENT), env=child_env(data_env),
                          stdout=open(watch_log, "w", encoding="utf-8"), stderr=subprocess.STDOUT)
    time.sleep(3)

    steps = [
        ("기기 정보", ("Shelly.GetDeviceInfo",), lambda r: r.get("mac") == FAKE_MAC),
        ("스위치 상태", ("Switch.GetStatus", "id=0"), lambda r: "output" in r),
        ("긴급 정지", ("Script.Eval", "id=1", "code=estop()"), lambda r: r.get("result") == "ok"),
        ("래치 중 켜기 시도", ("Switch.Set", "id=0", "on=true"), lambda r: "was_on" in r),
        ("켜지지 않았는지", ("Switch.GetStatus", "id=0"), lambda r: r.get("output") is False),
        ("해제", ("Script.Eval", "id=1", "code=release()"), lambda r: r.get("result") == "ok"),
        ("다시 켜기", ("Switch.Set", "id=0", "on=true"), lambda r: "was_on" in r),
    ]
    times = []
    for name, args, check in steps:
        res, err = rpc(envf, data_env, cube, *args)
        if res is None:
            bad("%s (%s) — %s" % (name, args[0], err[0]))
            continue
        times.append(res.get("ms") or 0)
        r = res.get("result") or {}
        if not res.get("src_matches_mac"):
            bad("%s — 응답한 기기 ID 가 허용 목록 MAC 과 다르다: %s" % (name, res.get("src")))
        elif check(r):
            ok("%-14s %-20s %4d ms (connect 포함)" % (name, args[0], res.get("ms") or 0))
        else:
            bad("%s — 결과가 기대와 다르다: %s" % (name, json.dumps(r, ensure_ascii=False)[:160]))

    wp.wait(timeout=40)
    wtxt = watch_log.read_text(encoding="utf-8", errors="replace")
    kinds = {}
    for l in wtxt.splitlines():
        parts = l.split()
        if len(parts) >= 2 and re.match(r"^\d\d:\d\d:\d\d$", parts[0]):
            kinds[parts[1]] = kinds.get(parts[1], 0) + 1
    note("agent 가 받은 플러그 토픽: %s" % (", ".join("%s %d" % kv for kv in sorted(kinds.items())) or "없음"))
    for k in ("status/switch:0", "events/rpc", "agent/rpc"):
        if kinds.get(k):
            ok("%s 이 ACL 을 지나 agent 에 왔다" % k)
        else:
            bad("%s 이 agent 에 오지 않았다" % k)
    ev = sum(1 for l in wtxt.splitlines() if '"event": "estop"' in l)
    if ev:
        ok("긴급 정지 이벤트(NotifyEvent estop)가 events/rpc 로 왔다")

    # 가짜 플러그 끝내기(정해진 시간이 지나면 스스로 retained 를 지우고 끝난다)
    try:
        fp.wait(timeout=60)
    except subprocess.TimeoutExpired:
        fp.kill()
    ftxt = fake_log.read_text(encoding="utf-8", errors="replace")
    if "retained 지움" in ftxt:
        ok("가짜 플러그가 남긴 retained 를 지웠다")
    else:
        bad("retained 를 지웠다는 기록이 없다 — 아래 '남은 것' 확인")
    rc, so, se = agent_cmd(envf, data_env, "watch", "--cube", cube, "--seconds", "4")
    left = [l for l in so.splitlines() if re.match(r"^\d\d:\d\d:\d\d\s", l)]
    if left:
        bad("끝난 뒤에도 남은 retained %d 개: %s" % (len(left), "; ".join(x.split()[1] for x in left)))
    else:
        ok("끝난 뒤 그 큐브의 plug/# 에 남은 메시지 없음")
    if times:
        note("RPC 왕복(브로커 접속 포함) 중간값 %d ms · 최대 %d ms" % (sorted(times)[len(times) // 2], max(times)))
    out("")
    out("-- 가짜 플러그 기록")
    for l in ftxt.strip().splitlines():
        out("   " + l.replace(iid, iid[:4] + "…"))
    return pw


def main(argv=None):
    ap = argparse.ArgumentParser(prog="backend_check")
    ap.add_argument("--env", default=str(ROOT / "scripts" / "backend_check.env"))
    ap.add_argument("--skip-tests", action="store_true")
    ap.add_argument("--skip-mqtt", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "_check"))
    a = ap.parse_args(argv)
    for st in (sys.stdout, sys.stderr):      # Windows 콘솔(cp949)에서 직접 돌려도 깨지지 않게
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    stamp =dt.datetime.now().strftime("%Y-%m-%d")
    commit = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%h %s"], capture_output=True,
                            text=True, encoding="utf-8", errors="replace").stdout.strip()
    out("plug_agent 백엔드 점검 — %s" % dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S %z").strip())
    out("커밋 %s · 파이썬 %s · %s" % (commit or "?", sys.version.split()[0], sys.platform))
    out("")
    if not a.skip_tests:
        run_tests()
    pw = None
    envf = Path(a.env)
    if a.skip_mqtt:
        pass
    elif envf.exists():
        pw = run_mqtt(envf)
    else:
        out("")
        out("== 2. 브로커 시험")
        note("건너뜀 — %s 가 없다. 하려면 scripts/backend_check.env.example 을 복사해 채운다 (docs/03 §5-2)"
             % envf.name)

    out("")
    out("결과: " + ("✅ 문제 없음" if not FAILS else "❌ 문제 %d 건" % len(FAILS)))
    od = Path(a.out)
    od.mkdir(parents=True, exist_ok=True)
    res = od / ("plug_backend_check_%s.txt" % stamp)
    text = "\n".join(LINES) + "\n"
    if pw and len(pw) >= 4 and pw in text:
        print("⛔ 결과에 비밀번호가 섞였다 — 파일을 만들지 않았다", file=sys.stderr)
        return 3
    res.write_text(text, encoding="utf-8")
    print("\n결과 파일: %s  ← 이 파일만 돌려주면 된다(비밀번호 없음)" % res)
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
