# -*- coding: utf-8 -*-
"""
히터 Laya 전환 관문 (docs/13 §6) — 규칙 제어가 시작된 뒤의 기록으로 판정해 한 줄 결과와 근거 표를 낸다.

  python scripts/hw_switch_gate.py --shadow data/shadow/naver --plug data/shadow/naver \
      [--db data/hw/db.csv.gz] [--api-log data/hw/api.log] [--since "2026-12-07 14:00"] [--until ...] \
      [--json reports/2026-12-06_hw/gate.json] [--md reports/2026-12-06_hw/gate.md]

  입력 (모두 읽기만, 받은 파일 — 서버에서 받는 법은 아래)
  · 수집기 기록 shadow-YYYY-MM-DD.jsonl (판 6): snapshot · baseline(docs/12 §2 규칙) · model(top · confidence · latency)
    · autoctl(enabled · paused · last_action{t, sent, source, rules}). 서버 audit(Supabase)는 api 밖에서 읽을 수 없어서
    api 가 /auto 로 내주는 last_action 을 수집기가 분마다 적은 것으로 명령을 센다.
  · plug-agent 기록 plug-YYYY-MM-DD.jsonl: state(apower W) · auto_off · alert.
  · DB (선택, hw_replay.py fetch 결과): 히터 1 분 마지막 값 · 온도. 없으면 수집기 snapshot 으로 센다.
  · api 로그 (선택, `docker logs api` 를 받은 파일): '일시 정지'·'pause' 줄을 센다(수집기 autoctl.paused 와 함께).
  · --since 가 없으면 수집기 기록에서 히터 명령(last_action.sent.heater)이 처음 나온 때부터.

  서버에서 받기 (읽기만):
    scp navercube@101.79.21.19:/data/tools/collector/logs/shadow-2026-12-0{7,8}.jsonl data/shadow/naver/
    scp navercube@101.79.21.19:/data/tools/plug-agent/logs/plug-2026-12-0{7,8}.jsonl data/shadow/naver/
    python scripts/hw_replay.py fetch ... --start 2026-12-07T00:00:00Z --stop 2026-12-08T03:00:00Z --out data/hw/db_gate.csv.gz
  받은 기록은 data/ 아래에 두고, 보관할 때는 gzip 으로 datasets/shadow/naver/ 에 넣는다(datasets/README.md, 12-07 결정).

  기준 (docs/13 §6 표 그대로)
    히터 켬 · 끔 전환 ≥ 20 · heater_action 일치 ≥ 0.97 · '켜짐에서 끔' 줄 불일치 0 · 다섯 질문 각각 ≥ 0.99
    · data_suspect 헛경보 0 · plug-agent 자동 차단 0 · 자동 제어 일시 정지 0 (강제 한도는 세어서 보이고, 원인 설명을 요구)
    · 최고 온도 < 28 ℃ · 플러그 지속 < 140 W (5 분 넘게 이어진 값) · Laya p95 < 3 s
  가습은 같은 기준으로 보되, 전환 < 20 이면 '기록 유지 (데이터 부족)'. 이번 범위에서는 통과해도 기록 유지(docs/13 §0).
  명령을 보내거나 서버 설정을 바꾸지 않는다.
"""
import argparse
import gzip
import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
OLD5 = ("fan_action", "light_action", "irrigate_now", "plant_stress", "data_suspect")
REVISION = "2026-12-04_r5"
FEATURE_VERSION = 6
STALE_S = 30.0                       # plug-agent GateConfig.stale_s
SUSPECT_MIN = 0.8                    # api laya.py · plug-agent 문턱
AUTO_OFF_RUN = 3                     # plug-agent 연속 분
CONF_ON, CONF_OFF = 0.9, 0.75        # docs/13 §4-5 히터 · 가습 문턱 (켬 · 끔)
LIMITS = {"switches": 20, "agree": 0.97, "five": 0.99, "temp_max": 28.0, "watt": 140.0, "watt_sustain_min": 5,
          "p95_ms": 3000.0}
LIMIT_WORDS = re.compile(r"한도|상한|강제|limit|쉼", re.I)
PAUSE_WORDS = re.compile(r"일시\s*정지|paused|pause", re.I)


def kst(t):
    if isinstance(t, (int, float)):
        return datetime.fromtimestamp(t, KST)
    return datetime.fromisoformat(str(t).replace("Z", "+00:00")).astimezone(KST)


def read_jsonl(paths):
    out = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    return out


def files(path, prefix):
    p = Path(path)
    return sorted(p.glob(prefix + "-*.jsonl")) if p.is_dir() else [p]


def read_db(path):
    """hw_replay fetch 결과 → (heater last 시계열, temperature 시계열) [(KST, 값)]."""
    op = gzip.open if str(path).endswith(".gz") else open
    heater, temp = [], []
    with op(path, "rt", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["agg"] != "last":
                continue
            if r["field"] == "heater":
                heater.append((kst(r["time"]), float(r["value"])))
            elif r["field"] == "temperature":
                temp.append((kst(r["time"]), float(r["value"])))
    return sorted(heater), sorted(temp)


# ───────────────────────────────────────── 판단 재료
def usable(r):
    """판 6 · r5 · 묶음 불일치 없음 · 오류 없음."""
    m = r.get("model") or {}
    return (r.get("feature_version") == FEATURE_VERSION and bool(m.get("top")) and not m.get("error")
            and not m.get("skipped") and not m.get("mismatch") and m.get("revision") == REVISION)


def switches(series):
    """[(t, 켬?)] → 켬 · 끔 바뀐 횟수 (켬 → 끔, 끔 → 켬 모두)."""
    n, prev = 0, None
    for _, on in series:
        if prev is not None and on != prev:
            n += 1
        prev = on
    return n


def start_of_rule_control(rows, key="heater"):
    """수집기 기록에서 히터(또는 humid) 명령이 처음 보인 시각 (last_action.t)."""
    for r in rows:
        la = (r.get("autoctl") or {}).get("last_action") or {}
        if key in (la.get("sent") or {}):
            return kst(la["t"]) if la.get("t") else kst(r["t"])
    return None


def device_tally(rows, q, on_key):
    """q(heater_action · humidifier_action) 모델 답 ↔ 기록 규칙(baseline). 켜짐에서 규칙이 off 인 줄을 따로."""
    n = ok = 0
    on_off_n = on_off_bad = 0
    act_n, act_used = Counter(), Counter()
    by = Counter()
    bad = []
    for r in rows:
        if not usable(r):
            continue
        rule = (r.get("baseline") or {}).get(q)
        got = ((r.get("model") or {}).get("top") or {}).get(q)
        if rule is None or got is None:
            continue
        on = (r.get("snapshot") or {}).get(on_key)
        n += 1
        ok += got == rule
        by[("모름" if on is None else "켜짐" if on else "꺼짐", rule, got)] += 1
        if on is True and rule == "off":
            on_off_n += 1
            if got != "off":
                on_off_bad += 1
        if rule in ("on", "off"):                       # api 가 실제로 Laya 답을 쓰는가 (문턱 켬 0.9 · 끔 0.75)
            act_n[rule] += 1
            conf = ((r.get("model") or {}).get("confidence") or {}).get(q) or 0.0
            if got == rule and conf >= (CONF_ON if rule == "on" else CONF_OFF):
                act_used[rule] += 1
        if got != rule and len(bad) < 8:
            bad.append({"t": kst(r["t"]).strftime("%m-%d %H:%M"), "state": (r.get("state") or {}).get(
                "heater" if q == "heater_action" else "humidifier"), "rule": rule, "model": got,
                "conf": ((r.get("model") or {}).get("confidence") or {}).get(q)})
    return {"n": n, "agree": ok, "rate": round(ok / n, 4) if n else None, "on_off_rows": on_off_n,
            "on_off_mismatch": on_off_bad, "matrix": {"%s · 규칙 %s · Laya %s" % k: v for k, v in sorted(by.items())},
            "over_threshold": {k: "%d / %d" % (act_used[k], act_n[k]) for k in ("on", "off")},
            "mismatch_examples": bad}


def five_tally(rows):
    n, ok = Counter(), Counter()
    for r in rows:
        if not usable(r):
            continue
        top, base = (r.get("model") or {}).get("top") or {}, r.get("baseline") or {}
        for q in OLD5:
            if q in top and q in base:
                n[q] += 1
                ok[q] += top[q] == base[q]
    return {q: {"n": n[q], "agree": ok[q], "rate": round(ok[q] / n[q], 4) if n[q] else None} for q in OLD5}


def suspect_false_alarms(rows):
    """신선한 데이터에서 Laya data_suspect = true (확신 ≥ 0.8) 인데 규칙은 false 인 분, 그리고 가장 긴 연속."""
    fa, run, longest = 0, 0, 0
    for r in rows:
        m = r.get("model") or {}
        s = r.get("snapshot") or {}
        fresh = s.get("max_data_age_s") is not None and s["max_data_age_s"] <= STALE_S
        hit = (usable(r) and fresh and (m.get("top") or {}).get("data_suspect") == "true"
               and ((m.get("confidence") or {}).get("data_suspect") or 0) >= SUSPECT_MIN)
        run = run + 1 if hit else 0
        longest = max(longest, run)
        if hit and (r.get("baseline") or {}).get("data_suspect") == "false":
            fa += 1
    return fa, longest


def autoctl_events(rows):
    """일시 정지 분 · 일시 정지 번 · 강제 한도 명령 · 히터 · 가습 명령(출처별)."""
    paused_min = paused_ep = 0
    prev_paused = False
    seen = set()
    cmds = Counter()
    limit_cmds = []
    auto_on = 0
    for r in rows:
        a = r.get("autoctl") or {}
        if a.get("enabled"):
            auto_on += 1
        p = bool(a.get("paused"))
        if p:
            paused_min += 1
            if not prev_paused:
                paused_ep += 1
        prev_paused = p
        la = a.get("last_action") or {}
        key = (la.get("t"), json.dumps(la.get("sent"), sort_keys=True))
        if not la or key in seen:
            continue
        seen.add(key)
        sent, src = la.get("sent") or {}, la.get("source") or {}
        for dev, skey in (("heater", "heater"), ("humid", "humid")):
            if dev in sent:
                cmds["%s=%s · %s" % (dev, sent[dev], src.get(skey, "?"))] += 1
        rules = " / ".join(la.get("rules") or [])
        if any(v == "limit" for v in src.values()) or LIMIT_WORDS.search(rules):
            limit_cmds.append({"t": kst(la["t"]).strftime("%m-%d %H:%M") if la.get("t") else None,
                               "sent": sent, "source": src, "rules": la.get("rules")})
    return {"auto_on_min": auto_on, "paused_min": paused_min, "paused_episodes": paused_ep,
            "device_commands": dict(cmds), "limit_commands": limit_cmds}


def plug_summary(rows, since, until, watt=LIMITS["watt"], sustain=LIMITS["watt_sustain_min"]):
    """plug-agent 기록 → 최고 순간 · 지속(sustain 분 넘게 이어진 최저) W, auto_off · alert 건수."""
    st = [(kst(r["t"]), float(r["apower"])) for r in rows
          if r.get("event") == "state" and isinstance(r.get("apower"), (int, float)) and since <= kst(r["t"]) <= until]
    st.sort()
    peak = max((w for _, w in st), default=None)
    sustained, run_start, longest_over = None, None, 0.0
    for i, (t, w) in enumerate(st):            # 창 [t, t + sustain 분] 안 최저값의 최대
        j, lo = i, w
        while j < len(st) and st[j][0] - t <= timedelta(minutes=sustain):
            lo = min(lo, st[j][1])
            j += 1
        if j < len(st) or (st[-1][0] - t) >= timedelta(minutes=sustain):
            sustained = lo if sustained is None else max(sustained, lo)
        if w >= watt:
            run_start = run_start or t
            longest_over = max(longest_over, (t - run_start).total_seconds() / 60.0)
        else:
            run_start = None
    ev = Counter(r.get("event") for r in rows if r.get("event") != "state" and since <= kst(r["t"]) <= until)
    alerts = [{"t": kst(r["t"]).strftime("%m-%d %H:%M"), "event": r.get("event"), "reason": r.get("reason")}
              for r in rows if r.get("event") in ("auto_off", "alert") and since <= kst(r["t"]) <= until]
    return {"samples": len(st), "peak_w": peak, "sustained_w": sustained, "longest_over_min": round(longest_over, 1),
            "auto_off": ev.get("auto_off", 0), "alert": ev.get("alert", 0), "events": dict(ev), "alerts": alerts[:10]}


def p95(xs):
    xs = sorted(xs)
    if not xs:
        return None
    return xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))]


# ───────────────────────────────────────── 판정
def evaluate(shadow_rows, plug_rows=(), db=None, api_log_text="", since=None, until=None):
    shadow_rows = sorted(shadow_rows, key=lambda r: r.get("t", ""))
    if since is None:
        since = start_of_rule_control(shadow_rows)
    if until is None:
        until = kst(shadow_rows[-1]["t"]) if shadow_rows else None
    out = {"since": since.strftime("%Y-%m-%d %H:%M") if since else None,
           "until": until.strftime("%Y-%m-%d %H:%M") if until else None}
    if since is None or until is None:
        out.update(verdict="판정 불가 — 규칙 제어 시작(히터 명령)을 기록에서 찾지 못함", heater_pass=False, criteria=[])
        return out
    rows = [r for r in shadow_rows if r.get("t") and since <= kst(r["t"]) <= until and "snapshot" in r]
    n_usable = sum(usable(r) for r in rows)
    out["rows"] = {"all": len(rows), "usable_r5_fv6": n_usable,
                   "not_usable": dict(Counter(
                       "오류" if (r.get("model") or {}).get("error") else
                       "판 %s" % r.get("feature_version") if r.get("feature_version") != FEATURE_VERSION else
                       "묶음 %s" % (r.get("model") or {}).get("revision") if (r.get("model") or {}).get("revision") != REVISION else
                       "불일치" if (r.get("model") or {}).get("mismatch") else "그 밖"
                       for r in rows if not usable(r)))}
    # 전환 · 온도: DB 가 있으면 DB, 없으면 수집기 snapshot
    if db is not None:
        heater_series = [(t, v > 0.5) for t, v in db[0] if since <= t <= until]
        temps = [v for t, v in db[1] if since <= t <= until]
        src = "DB"
    else:
        heater_series = [(kst(r["t"]), r["snapshot"].get("heater_on")) for r in rows
                         if r["snapshot"].get("heater_on") is not None]
        temps = [r["snapshot"]["temperature"] for r in rows if r["snapshot"].get("temperature") is not None]
        src = "수집기"
    humid_series = [(kst(r["t"]), r["snapshot"].get("humidifier_on")) for r in rows
                    if r["snapshot"].get("humidifier_on") is not None]
    sw_h, sw_m = switches(heater_series), switches(humid_series)
    heater = device_tally(rows, "heater_action", "heater_on")
    humid = device_tally(rows, "humidifier_action", "humidifier_on")
    five = five_tally(rows)
    fa, longest = suspect_false_alarms(rows)
    ac = autoctl_events(rows)
    api_pause = len(PAUSE_WORDS.findall(api_log_text or ""))
    plug = plug_summary(list(plug_rows), since, until)
    lat = [(r.get("model") or {}).get("latency_ms") for r in rows if usable(r)]
    lat = [x for x in lat if isinstance(x, (int, float))]
    tmax = max(temps) if temps else None
    five_min = min((v["rate"] for v in five.values() if v["rate"] is not None), default=None)
    L = LIMITS

    def crit(name, value, target, ok, note=""):
        return {"기준": name, "값": value, "목표": target, "통과": ok, "비고": note}

    C = [
        crit("자료", "%d 분 (r5 · 판 6 %d)" % (len(rows), n_usable), "r5 · 판 6 기록 있음", n_usable > 0),
        crit("히터 켬 · 끔 전환 (%s)" % src, sw_h, "≥ %d" % L["switches"], sw_h >= L["switches"]),
        crit("heater_action 일치", heater["rate"], "≥ %.2f" % L["agree"],
             heater["rate"] is not None and heater["rate"] >= L["agree"], "%d / %d" % (heater["agree"], heater["n"])),
        crit("'켜짐에서 끔' 줄 불일치", heater["on_off_mismatch"], "0",
             (heater["on_off_mismatch"] == 0) if heater["on_off_rows"] else None,
             "그 줄 %d 행%s" % (heater["on_off_rows"],
                              " — 실측 행이 없음, 재생 점검(reports/2026-12-06_hw) 반사실로 대신" if not heater["on_off_rows"] else "")),
        crit("다섯 질문 일치 (가장 낮은 것)", five_min, "≥ %.2f" % L["five"],
             five_min is not None and five_min >= L["five"],
             ", ".join("%s %s" % (q, v["rate"]) for q, v in five.items())),
        crit("data_suspect 헛경보 (분)", fa, "0", fa == 0, "연속 최장 %d 분 (plug-agent 는 %d 분)" % (longest, AUTO_OFF_RUN)),
        crit("plug-agent 자동 차단", plug["auto_off"], "0", plug["auto_off"] == 0,
             "alert %d 건" % plug["alert"]),
        crit("자동 제어 일시 정지", ac["paused_episodes"], "0", ac["paused_episodes"] == 0 and api_pause == 0,
             "정지 %d 분 · api 로그 %d 줄" % (ac["paused_min"], api_pause)),
        crit("참고: 규칙 켬 · 끔 줄에서 Laya 가 맞고 문턱도 넘음", "켬 %s · 끔 %s" % (
            heater["over_threshold"]["on"], heater["over_threshold"]["off"]), "켬 %.2f · 끔 %.2f" % (CONF_ON, CONF_OFF),
             None, "문턱 아래면 그 분은 api 가 규칙을 쓴다 (안전). 경계 0.25 ℃ 안은 확신이 낮게 배움"),
        crit("강제 한도 명령", len(ac["limit_commands"]), "원인 설명되면 허용", None,
             "아래 목록을 보고 원인을 적는다" if ac["limit_commands"] else ""),
        crit("최고 온도 (%s)" % src, tmax, "< %.0f ℃" % L["temp_max"], tmax is not None and tmax < L["temp_max"]),
        crit("플러그 지속 (%d 분)" % L["watt_sustain_min"], plug["sustained_w"], "< %.0f W" % L["watt"],
             plug["sustained_w"] is not None and plug["sustained_w"] < L["watt"],
             "순간 최고 %s W · 표본 %d" % (plug["peak_w"], plug["samples"])),
        crit("Laya 지연 p95 (ms)", p95(lat), "< %.0f" % L["p95_ms"], bool(lat) and p95(lat) < L["p95_ms"],
             "표본 %d" % len(lat)),
    ]
    fails = [c["기준"] for c in C if c["통과"] is False]
    heater_pass = not fails
    if heater_pass:
        v = "히터 Laya 전환: 통과 → LAYA_HEATER=1"
        if ac["limit_commands"]:
            v += " (강제 한도 %d 건 — 원인 확인 뒤)" % len(ac["limit_commands"])
        if not heater["on_off_rows"]:
            v += " (켜짐에서 끔 줄 실측 0 행 — 재생 점검으로 대신)"
    else:
        v = "히터 Laya 전환: 불통과 (%s) → 규칙 유지 (LAYA_HEATER=0)" % ", ".join(fails)
    if sw_m < L["switches"]:
        hv = "가습: 기록 유지 (데이터 부족 — 전환 %d < %d)" % (sw_m, L["switches"])
    else:
        hok = humid["rate"] is not None and humid["rate"] >= L["agree"] and humid["on_off_mismatch"] == 0
        hv = "가습: 기록 유지 (이번 범위 밖 — 기준 %s, 일치 %s)" % ("충족" if hok else "미충족", humid["rate"])
    out.update(verdict=v, humid_verdict=hv, heater_pass=heater_pass, criteria=C, heater=heater, humidifier=humid,
               humid_switches=sw_m, five=five, autoctl=ac, plug=plug,
               latency={"n": len(lat), "p50": sorted(lat)[len(lat) // 2] if lat else None, "p95": p95(lat),
                        "max": max(lat) if lat else None})
    return out


def markdown(rep):
    L = ["**%s**" % rep["verdict"], "", rep.get("humid_verdict", ""), "",
         "기간 %s ~ %s (KST)" % (rep.get("since"), rep.get("until")), "",
         "| 기준 | 값 | 목표 | 통과 | 비고 |", "|---|---|---|---|---|"]
    mark = {True: "✅", False: "❌", None: "—"}
    for c in rep.get("criteria", []):
        L.append("| %s | %s | %s | %s | %s |" % (c["기준"], c["값"], c["목표"], mark[c["통과"]], c["비고"]))
    for name in ("heater", "humidifier"):
        d = rep.get(name)
        if not d:
            continue
        L += ["", "%s — 상태 · 규칙 · Laya" % name, "", "| 칸 | 분 |", "|---|---|"]
        L += ["| %s | %d |" % kv for kv in d["matrix"].items()]
        if d["mismatch_examples"]:
            L += ["", "불일치 예: " + "; ".join("%s %s 규칙 %s Laya %s(%s)" % (e["t"], e["state"], e["rule"], e["model"],
                                                                         e["conf"]) for e in d["mismatch_examples"])]
    ac = rep.get("autoctl") or {}
    if ac.get("device_commands"):
        L += ["", "히터 · 가습 명령 (값 · 출처): " + ", ".join("%s %d 번" % kv for kv in ac["device_commands"].items())]
    for x in ac.get("limit_commands") or []:
        L.append("- 강제 한도 %s %s %s" % (x["t"], x["sent"], x["rules"]))
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--shadow", required=True, help="shadow-*.jsonl 파일 또는 폴더")
    ap.add_argument("--plug", help="plug-*.jsonl 파일 또는 폴더")
    ap.add_argument("--db", help="hw_replay.py fetch 결과 (.csv.gz)")
    ap.add_argument("--api-log", help="docker logs api 를 받은 파일")
    ap.add_argument("--since", help="KST 'YYYY-MM-DD HH:MM' (없으면 첫 히터 명령)")
    ap.add_argument("--until", help="KST")
    ap.add_argument("--json")
    ap.add_argument("--md")
    a = ap.parse_args(argv)
    sh = read_jsonl(files(a.shadow, "shadow"))
    pl = read_jsonl(files(a.plug, "plug")) if a.plug else []
    db = read_db(a.db) if a.db else None
    api = Path(a.api_log).read_text(encoding="utf-8", errors="replace") if a.api_log else ""
    p = lambda s: datetime.fromisoformat(s).replace(tzinfo=KST) if s else None
    rep = evaluate(sh, pl, db, api, p(a.since), p(a.until))
    md = markdown(rep)
    print(md)
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        json.dump(rep, open(a.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    if a.md:
        Path(a.md).parent.mkdir(parents=True, exist_ok=True)
        Path(a.md).write_text(md + "\n", encoding="utf-8")
    return 0 if rep.get("heater_pass") else 1


if __name__ == "__main__":
    sys.exit(main())
