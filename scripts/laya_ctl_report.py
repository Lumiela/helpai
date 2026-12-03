#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Laya 자율제어 기록 정리 — 수집기 shadow 기록(shadow-YYYY-MM-DD.jsonl)만 읽는다 (2026-12-01).

서버 api 0.9.13 부터 자동 제어가 켜진 큐브는 쓸 수 있는 Laya 답(90 초 안·오류 없음·묶음 불일치 없음)으로
배기팬·LED·급수를 판단한다(api `app/laya.py`·`autoctl.py`, backend 브랜치). 수집기는 1 분마다 그 큐브의
autoctl 상태(`last_action` 에 `source` 포함)와 Laya 답을 함께 적으므로, 이 기록 하나로 다음을 본다.

  · Laya 답이 있었던 분 / 없었던 분(오류)과 그 까닭 — 없으면 api 는 규칙으로 판단한다
  · 항목별로 Laya 가 확신 문턱(배기팬·LED 0.75, 급수 0.9)을 넘어 실제로 판단을 맡은 분
  · 보낸 명령(`last_action` 이 바뀐 것)과 그 출처(laya · rules · laya-hold)
  · 배기팬 값이 바뀐 횟수(왕복 감시)
  · plug-agent 자동 전원 차단(AUTO_OFF_LAYA)의 조건 — 신선한 데이터에서 data_suspect(확신 ≥ 0.8)가
    연속 3 분이면 경보·차단. 연속 길이를 적어 아슬아슬했던 때를 본다

    python3 scripts/laya_ctl_report.py /data/tools/collector/logs/shadow-2026-12-01.jsonl --since 11:00
    python3 scripts/laya_ctl_report.py data/shadow/naver/shadow-2026-12-01.jsonl --json out.json --quiet
명령을 보내거나 서버 설정을 바꾸지 않는다. 기록에 토큰·주소는 없다.
"""
import argparse
import collections
import json
import sys
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
CHOICE_MIN, NOUL_MIN, SUSPECT_MIN = 0.75, 0.9, 0.8      # api app/laya.py 와 같게
STALE_S = 30.0                                          # plug-agent GateConfig.stale_s
AUTO_OFF_RUN = 3                                        # plug-agent GateConfig.consecutive
QS = ("fan_action", "light_action", "irrigate_now", "data_suspect")


def kst(t):
    if isinstance(t, (int, float)):
        return datetime.fromtimestamp(t, KST)
    return datetime.fromisoformat(str(t).replace("Z", "+00:00")).astimezone(KST)


def read_rows(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    return rows


def laya_usable(r):
    m = r.get("model") or {}
    return bool(m.get("top")) and not m.get("error") and not m.get("skipped") \
        and not m.get("mismatch") and not r.get("skipped")


def analyze(rows, since=None):
    """rows = shadow 기록 줄들. since = KST datetime(없으면 전부). {"summary", "actions", "timeline"}."""
    if since is not None:
        rows = [r for r in rows if r.get("t") and kst(r["t"]) >= since]
    cnt, use, agree = collections.Counter(), collections.Counter(), collections.Counter()
    lat, actions, timeline, runs, fan_changes = [], [], [], [], []
    seen, last_fan, run, run_from = set(), None, 0, None
    prof_src, prof_ranges = collections.Counter(), []        # 작물 범위 출처·바뀐 때 (2026-12-03, 수집기 profile 칸)
    for r in rows:
        m, a = r.get("model") or {}, r.get("autoctl") or {}
        s, b = r.get("snapshot") or {}, r.get("baseline") or {}
        top, conf = m.get("top") or {}, m.get("confidence") or {}
        ok = laya_usable(r)
        cnt["rows"] += 1
        pf = r.get("profile")
        if pf or "snapshot" in r:
            prof_src[(pf or {}).get("source", "없음(12-03 전 수집기)")] += 1
        if pf and (not prof_ranges or prof_ranges[-1]["ranges"] != pf.get("ranges")):
            prof_ranges.append({"from_kst": kst(r["t"]).strftime("%H:%M"), "source": pf.get("source"),
                                "ranges": pf.get("ranges")})
        cnt["laya_ok" if ok else "laya_none"] += 1
        if a.get("enabled"):
            cnt["auto_on"] += 1
        if a.get("paused"):
            cnt["paused"] += 1
        if isinstance(m.get("latency_ms"), (int, float)):
            lat.append(m["latency_ms"])
        flags = {}
        if ok:
            flags = {"fan": conf.get("fan_action", 0) >= CHOICE_MIN, "led": conf.get("light_action", 0) >= CHOICE_MIN,
                     "pump": conf.get("irrigate_now", 0) >= NOUL_MIN,
                     "suspect": top.get("data_suspect") == "true" and conf.get("data_suspect", 0) >= SUSPECT_MIN}
            for k, v in flags.items():
                if v:
                    use[k] += 1
            for q in QS:
                agree[q + ("_same" if top.get(q) == b.get(q) else "_diff")] += 1
        age = s.get("max_data_age_s")
        fresh = isinstance(age, (int, float)) and age <= STALE_S
        if ok and fresh and flags.get("suspect"):
            run += 1
            run_from = run_from or kst(r["t"]).strftime("%H:%M")
        else:
            if run:
                runs.append({"from": run_from, "minutes": run, "fired": run >= AUTO_OFF_RUN})
            run, run_from = 0, None
        la = a.get("last_action") or {}
        new = None
        if la.get("t") and la["t"] not in seen and (since is None or la["t"] >= since.timestamp()):
            seen.add(la["t"])
            src = la.get("source") or {}
            new = {"at": kst(la["t"]).strftime("%H:%M:%S"), "sent": la.get("sent"), "source": src or None,
                   "rules": la.get("rules"), "result": la.get("result")}
            actions.append(new)
            cnt["actions"] += 1
            cnt["result_" + str(la.get("result"))] += 1
            for k, v in src.items():
                cnt["source_%s_%s" % (k, v)] += 1
            f = (la.get("sent") or {}).get("fan1")
            if last_fan is not None and f != last_fan:
                fan_changes.append(new["at"][:5])
            last_fan = f
        timeline.append({
            "kst": kst(r["t"]).strftime("%H:%M"), "temp": s.get("temperature"), "hum": s.get("humidity"),
            "lux": s.get("lux"), "soil": s.get("soil_moisture"), "fan": s.get("fan_pct"), "led": s.get("led_pct"),
            "data_age_s": age,
            "laya": ({q: [top.get(q), round(conf.get(q, 0), 2)] for q in QS} if ok
                     else str(m.get("error") or m.get("skipped") or r.get("skipped") or "없음")[:80]),
            "laya_decides": [k for k, v in flags.items() if v], "auto": a.get("enabled"), "paused": a.get("paused"),
            "alerts": a.get("alerts") or [], "action": new})
    if run:
        runs.append({"from": run_from, "minutes": run, "fired": run >= AUTO_OFF_RUN, "ongoing": True})
    lat.sort()

    def pct(q):
        return round(lat[min(len(lat) - 1, int(q * len(lat)))], 1) if lat else None

    summary = {"from_kst": timeline[0]["kst"] if timeline else None, "to_kst": timeline[-1]["kst"] if timeline else None,
               **cnt, "laya_decides_minutes": dict(use), "agree_with_rule": dict(agree),
               "fan_changes": len(fan_changes), "fan_change_times": fan_changes,
               "profile_source": dict(prof_src), "profile_changes": prof_ranges,
               "suspect_runs_fresh": runs, "auto_off_needs": AUTO_OFF_RUN,
               "latency_ms": {"p50": pct(.5), "p95": pct(.95), "max": lat[-1] if lat else None, "n": len(lat)}}
    return {"summary": summary, "actions": actions, "timeline": timeline}


def spans(timeline, key):
    """같은 값이 이어진 구간 [(값, 시작, 끝, 분)]."""
    out = []
    for x in timeline:
        v = key(x)
        if out and out[-1][0] == v:
            out[-1][2], out[-1][3] = x["kst"], out[-1][3] + 1
        else:
            out.append([v, x["kst"], x["kst"], 1])
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("shadow", help="shadow-YYYY-MM-DD.jsonl")
    ap.add_argument("--since", default=None, help="KST HH:MM (그 파일 날짜 기준)")
    ap.add_argument("--json", default=None, help="요약·명령·분별을 JSON 으로")
    ap.add_argument("--quiet", action="store_true", help="분별 줄을 찍지 않는다")
    a = ap.parse_args(argv)
    rows = read_rows(a.shadow)
    if not rows:
        print("기록 없음")
        return 1
    since = None
    if a.since:
        d = kst(rows[-1]["t"]).date()
        hh, mm = map(int, a.since.split(":"))
        since = datetime(d.year, d.month, d.day, hh, mm, tzinfo=KST)
    res = analyze(rows, since)
    print(json.dumps(res["summary"], ensure_ascii=False, indent=1))
    tl = res["timeline"]
    print("\n== 구간")
    print("자동 제어:", [(v, s, e, n) for v, s, e, n in spans(tl, lambda x: bool(x["auto"]))])
    print("Laya 답 없음:", [(s, e, n) for v, s, e, n in spans(tl, lambda x: isinstance(x["laya"], dict)) if not v])
    print("경고:", [(s, e, n, v) for v, s, e, n in spans(tl, lambda x: "; ".join(x["alerts"])) if v])
    print("\n== 보낸 명령")
    for x in res["actions"]:
        print(json.dumps(x, ensure_ascii=False))
    if not a.quiet:
        print("\n== 분별")
        for x in tl:
            L = x["laya"]
            ls = " ".join("%s=%s(%.2f)" % (q[:3], v[0], v[1]) for q, v in L.items()) if isinstance(L, dict) else "Laya:" + L
            print("%s T%s H%s lux%s soil%s fan%s led%s | %s | Laya판단:%s%s" % (
                x["kst"], x["temp"], x["hum"], x["lux"], x["soil"], x["fan"], x["led"], ls,
                ",".join(x["laya_decides"]) or "-", " | " + "; ".join(x["alerts"]) if x["alerts"] else ""))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
