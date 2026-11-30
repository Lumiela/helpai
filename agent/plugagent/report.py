# -*- coding: utf-8 -*-
"""젯슨 확인 결과 묶기 — 기록(plug-*.jsonl)을 읽어 단계 C 항목별 근거를 표로 만들고, 가린 기록을 함께 낸다.

담당자가 화면에서 단계 C(01 절차서 §4)를 해 본 뒤 `scripts/plug_check.sh` 가 이걸 부른다.
판정은 "기록에 그 사건이 남았나"만 본다. 사람이 눈으로 볼 것(틀린 확인 문구 거절, 버튼 눌렀을 때 등)은
"직접 확인"으로 따로 표시하고, 담당자가 회신 양식에 적는다.

내보내는 것: summary.txt(사람용 표) · checks.json · events.jsonl(가린 기록).
가리는 것: MAC, 사설 주소 앞 세 자리, 화면에서 누른 사람 이름, Wi-Fi 이름, 설정의 비밀 값(브로커 계정·암호, 화면 키,
Wi-Fi 암호). 비밀 값이 기록에 그대로 있으면 C10 을 실패로 둔다.
"""
import json
import re
from datetime import date
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from . import VERSION

MAC_RE = re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b|\b[0-9A-Fa-f]{12}\b")
IP_RE = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")
SECRET_KEYS = ("pass", "password", "ha1", "key", "token", "secret")
NAME_KEYS = ("ssid",)

OK, NONE, LOOK = "✅", "⬜", "👀"


def _secret_values(settings) -> Dict[str, str]:
    """기록에 나오면 안 되는 설정 값(이름 → 값). 짧은 값은 오탐이 많아 4글자 이상만 본다."""
    out = {}
    for name in ("mqtt_password", "ui_key", "site_wifi_pass"):
        v = getattr(settings, name, None)
        if isinstance(v, str) and len(v) >= 4:
            out[name] = v
    return out


def _id_values(settings) -> Dict[str, str]:
    """비밀은 아니지만 공개 문서에 남기지 않는 값(인스턴스 ID·브로커 계정·Wi-Fi 이름)."""
    out = {}
    for name in ("iid", "mqtt_user", "site_wifi_ssid"):
        v = getattr(settings, name, None)
        if isinstance(v, str) and len(v) >= 3:
            out[name] = v
    return out


def _ip(m) -> str:
    a = int(m.group(1))
    if a in (127, 0):                      # 자기 자신·빈 주소는 그대로
        return m.group(0)
    return "x.x.x.%s" % m.group(4)


def mask_text(s: str, literals: Dict[str, str]) -> str:
    for name, v in literals.items():
        s = s.replace(v, "<%s>" % name)
    s = MAC_RE.sub("<MAC>", s)
    return IP_RE.sub(_ip, s)


def mask_value(v, literals):
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            lk = k.lower()
            if any(t in lk for t in SECRET_KEYS) and x not in (None, "", False):
                out[k] = "***"
            elif lk in NAME_KEYS and x:
                out[k] = "<ssid>"
            elif lk == "by" and isinstance(x, str) and ":" in x:
                out[k] = x.split(":", 1)[0] + ":<이름>"
            else:
                out[k] = mask_value(x, literals)
        return out
    if isinstance(v, list):
        return [mask_value(x, literals) for x in v]
    if isinstance(v, str):
        return mask_text(v, literals)
    return v


def read_logs(log_dir: Path, since: Optional[str] = None) -> List[dict]:
    recs = []
    for p in sorted(Path(log_dir).glob("plug-*.jsonl")):
        day = p.stem[len("plug-"):]
        if since and day < since:
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                recs.append(json.loads(line))
            except ValueError:
                recs.append({"event": "_unreadable", "raw": line[:200]})
    return recs


def _ev(recs, name, **match) -> List[dict]:
    out = []
    for r in recs:
        if r.get("event") != name:
            continue
        if all((r.get(k) == v) if not callable(v) else v(r.get(k)) for k, v in match.items()):
            out.append(r)
    return out


def _t(rs: List[dict]) -> str:
    return (rs[0].get("t") or "")[:19] if rs else ""


def evaluate(recs: List[dict], mqtt_on: bool) -> List[dict]:
    """단계 C 항목별 근거. 각 항목: id, name, status(✅/⬜/👀), evidence, look(사람이 볼 것)."""
    items = []

    def add(cid, name, status, evidence, look=""):
        items.append({"id": cid, "name": name, "status": status, "evidence": evidence, "look": look})

    lan = _ev(recs, "reachability", reachable=True, path="lan")
    cloud = _ev(recs, "cloud_online", online=True) + _ev(recs, "state", cloud_online=True)
    if lan:
        ev = "LAN 연결 %s" % _t(lan)
        if mqtt_on:
            ev += " · 클라우드 연결 기록 %s" % ("있음 " + _t(cloud) if cloud else "없음")
        add("C1", "화면·연결", OK if (not mqtt_on or cloud) else LOOK, ev,
            "" if (not mqtt_on or cloud) else "MQTT 를 켰는데 클라우드 연결 기록이 없다 — 화면 카드 확인")
    else:
        add("C1", "화면·연결", NONE, "LAN 연결 기록 없음")

    es = _ev(recs, "estop", result="ok")
    paths = sorted({r.get("path") for r in es if r.get("path")})
    both = any("lan" in (p or "") and "mqtt" in (p or "") for p in paths)
    if es:
        add("C2", "긴급 정지", OK if (both or not mqtt_on) else LOOK,
            "%d 번 성공 · 경로 %s" % (len(es), ", ".join(paths) or "?"),
            "" if (both or not mqtt_on) else "MQTT 를 켰는데 lan,mqtt 동시 성공이 없다")
    else:
        fail = _ev(recs, "estop", result="fail")
        add("C2", "긴급 정지", NONE, "성공 기록 없음" + (" · 실패 %d 번" % len(fail) if fail else ""))

    ref = _ev(recs, "on", result="refused_latched")
    btn = [r for r in _ev(recs, "power_changed", output=True) if r.get("estop") is True]
    ev = "화면 켜기 거절 %d 번" % len(ref)
    if btn:
        ev += " · 래치 중 켜짐 %d 번(버튼 등) → 다시 꺼짐은 플러그 스크립트가" % len(btn)
    add("C3", "래치 중 켜기", OK if ref else NONE, ev, "플러그 버튼을 눌렀을 때 바로 다시 꺼졌는지는 눈으로")

    rel = _ev(recs, "release", result="ok")
    first_rel = next((i for i, r in enumerate(recs) if r.get("event") == "release" and r.get("result") == "ok"), None)
    on_after = [] if first_rel is None else _ev(recs[first_rel + 1:], "on", result="ok")   # 기록 순서로 본다(같은 초)
    add("C4", "해제 → 켜기", OK if rel and on_after else (LOOK if rel else NONE),
        "해제 %d 번 · 해제 뒤 켜기 %d 번" % (len(rel), len(on_after)),
        "틀린 확인 문구가 거절됐는지는 기록에 남지 않는다 — 화면에서 확인")

    disc = _ev(recs, "discovered")
    add("C0", "자동 탐색", OK if disc else NONE, "주소 찾음 %d 번 %s" % (len(disc), _t(disc)))
    moved = [r for r in disc if r.get("old")]
    add("C0b", "주소 바뀜", OK if moved else NONE, "바뀐 주소로 다시 찾음 %d 번" % len(moved))

    viamq = [r for r in es if r.get("path") == "mqtt"]
    add("C5", "LAN 끊김 → MQTT 로 정지", OK if viamq else NONE, "MQTT 만으로 정지 성공 %d 번" % len(viamq))

    off = _ev(recs, "cloud_online", online=False)
    add("C6", "클라우드 끊김", OK if off else NONE, "클라우드 끊김 기록 %d 번" % len(off),
        "끊긴 동안 전원이 그대로였는지는 화면·전등으로")

    starts = _ev(recs, "agent_start")
    add("C8", "agent 멈춤 → 다시 켬", LOOK if len(starts) >= 2 else NONE, "agent 시작 %d 번" % len(starts),
        "멈춘 동안 플러그 버튼이 듣고 래치가 유지됐는지는 눈으로")

    fault = _ev(recs, "script_fault") + _ev(recs, "script_restart", result="ok")
    add("C9", "스크립트 멈춤 → 복구", OK if fault else NONE,
        "script_fault %d · script_restart(ok) %d" % (len(_ev(recs, "script_fault")),
                                                  len(_ev(recs, "script_restart", result="ok"))))

    alerts = _ev(recs, "alert")
    aerr = _ev(recs, "alert_error")
    add("C11", "Laya 경보", OK if alerts else LOOK, "경보 %d 번 · 경보 읽기 오류 %d 번" % (len(alerts), len(aerr)),
        "" if alerts else "모델 없이(3a) 돌면 경보 0 이 정상 — 수집기 상태를 회신 양식에")
    sup = _ev(recs, "alert_suppressed")
    add("C12", "경보 억제", OK if sup else NONE, "억제 %d 번" % len(sup))
    return items


def secret_hits(raw_lines: Iterable[str], settings) -> List[str]:
    vals = _secret_values(settings)
    hits = set()
    for line in raw_lines:
        for name, v in vals.items():
            if v in line:
                hits.add(name)
    return sorted(hits)


def build(settings, out_dir: Path, since: Optional[str] = None) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    recs = read_logs(settings.log_dir, since)
    raw = [json.dumps(r, ensure_ascii=False) for r in recs]
    leaks = secret_hits(raw, settings)
    literals = dict(_secret_values(settings), **_id_values(settings))
    masked = [mask_value(r, literals) for r in recs]

    items = evaluate(recs, settings.mqtt_ready)
    items.append({"id": "C10", "name": "기록에 비밀 없음", "status": OK if not leaks else "❌",
                  "evidence": "기록 %d 줄 · 비밀 값 %s" % (len(recs), "없음" if not leaks else "있음: " + ", ".join(leaks)),
                  "look": "" if not leaks else "기록 파일에 비밀이 남았다 — 결과를 보내기 전에 학습 담당에게 알린다"})

    counts: Dict[str, int] = {}
    for r in recs:
        counts[r.get("event", "?")] = counts.get(r.get("event", "?"), 0) + 1
    problems = {k: counts[k] for k in ("poller_error", "discovery_error", "alert_error", "ap_setup_error",
                                       "protection", "unknown_device", "_unreadable") if counts.get(k)}
    cubes = sorted({r.get("cube") for r in recs if r.get("cube")})
    days = sorted({(r.get("t") or "")[:10] for r in recs if r.get("t")})

    res = {"agent_version": VERSION, "made": date.today().isoformat(), "since": since,
           "days": days, "cubes": cubes, "mqtt_on": settings.mqtt_ready, "lines": len(recs),
           "checks": items, "problems": problems, "events": counts}
    (out_dir / "checks.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(out_dir / "events.jsonl", "w", encoding="utf-8") as f:
        for r in masked:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    (out_dir / "summary.txt").write_text(render(res), encoding="utf-8")
    return res


def render(res: dict) -> str:
    L = ["plug-agent 확인 결과 (단계 C, 01 절차서 §4)",
         "agent %s · 기록 %s · 큐브 %s · MQTT %s · 기록 %d 줄" % (
             res["agent_version"], " ~ ".join([res["days"][0], res["days"][-1]]) if res["days"] else "없음",
             ", ".join(res["cubes"]) or "없음", "켬" if res["mqtt_on"] else "끔", res["lines"]),
         "", "✅ 기록 있음 · ⬜ 기록 없음(안 했거나 실패) · 👀 일부만 — 눈으로 본 것을 회신 양식에 · ❌ 문제", ""]
    for c in res["checks"]:
        L.append("%s %-4s %s — %s" % (c["status"], c["id"], c["name"], c["evidence"]))
        if c["look"]:
            L.append("        ↳ %s" % c["look"])
    if res["problems"]:
        L += ["", "오류·주의 기록: " + ", ".join("%s %d" % kv for kv in sorted(res["problems"].items()))]
    n_ok = sum(1 for c in res["checks"] if c["status"] == OK)
    bad = [c["id"] for c in res["checks"] if c["status"] == "❌"]
    look = [c["id"] for c in res["checks"] if c["status"] == LOOK]
    L += ["", "기록으로 확인 %d / %d%s%s" % (n_ok, len(res["checks"]),
                                         " · 직접 확인: " + ", ".join(look) if look else "",
                                         " · ❌ " + ", ".join(bad) if bad else "")]
    return "\n".join(L) + "\n"
