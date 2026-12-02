#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Laya 자율제어 운영 기록 — 여러 날의 수집기 기록과 plug-agent 기록을 시간대별로 묶는다 (2026-12-02).

laya_ctl_report.py 가 "한 날, 무엇을 보냈나"를 본다면, 이 도구는 며칠에 걸친 운영 흐름을 본다.
  · 시간대별: 기록 분 · Laya 답 분 · 온도·습도·조도 범위 · 팬·LED · 명령 수 · 응답 p95 · 데이터 이상 분 · 식물 상태
  · 질문별 Laya 답 분포와 확신도(최소·문턱 아래 분) · 규칙과 같은 분
  · Laya 답이 없던 분과 까닭 · 응답 시간 상위
  · 큐브 범위 밖 분(온도·습도 하한/상한) — 장비로 맞출 수 있었나(팬·LED 이미 끝값)
  · plug-agent: 사건 종류별 수 · 시간대별 평균 전력과 전력량

    python scripts/laya_ops_report.py data/shadow/naver/shadow-2026-12-0{1,2}.jsonl \
        --plug data/shadow/naver/plug-2026-12-0{1,2}.jsonl --since 2026-12-01T11:01 --json out.json
명령을 보내지 않는다. 기록 파일만 읽는다.
"""
import argparse
import collections
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from laya_ctl_report import KST, CHOICE_MIN, NOUL_MIN, analyze, kst, laya_usable, read_rows  # noqa: E402

QS = ("fan_action", "light_action", "irrigate_now", "plant_stress", "data_suspect")
THRESH = {"fan_action": CHOICE_MIN, "light_action": CHOICE_MIN, "irrigate_now": NOUL_MIN}


def parse_kst(s):
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=KST)


def pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 1) if xs else None


def rng(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return [round(min(xs), 1), round(max(xs), 1)] if xs else None


def out_of_range(r):
    """수집기 state 문장에서 '아래/위' 를 읽는다 — api autoctl 이 본 작물 범위 그대로."""
    st = r.get("state") or {}
    out = []
    for k in ("temperature", "humidity"):
        m = re.search(r"(below min|above max) ([\d.]+)", str(st.get(k, "")))
        if m:
            out.append("%s_%s" % (k, "low" if m[1] == "below min" else "high"))
    return out


def hourly(rows, actions):
    act_h = collections.Counter(a["day"] + " " + a["at"][:2] for a in actions)
    H = collections.OrderedDict()
    for r in rows:
        H.setdefault(kst(r["t"]).strftime("%m-%d %H"), []).append(r)
    out = []
    for k, rs in H.items():
        ok = [r for r in rs if laya_usable(r)]
        s = [r.get("snapshot") or {} for r in rs]
        oor = collections.Counter(x for r in rs for x in out_of_range(r))
        out.append({
            "hour": k, "rows": len(rs), "laya_ok": len(ok), "auto_on": sum(1 for r in rs if (r.get("autoctl") or {}).get("enabled")),
            "temp": rng([x.get("temperature") for x in s]), "hum": rng([x.get("humidity") for x in s]),
            "lux": rng([x.get("lux") for x in s]), "fan": rng([x.get("fan_pct") for x in s]), "led": rng([x.get("led_pct") for x in s]),
            "actions": act_h.get(k, 0),
            "lat_p95": pct([r["model"]["latency_ms"] for r in ok], .95),
            "suspect": sum(1 for r in ok if r["model"]["top"].get("data_suspect") == "true"),
            "stress": dict(collections.Counter(r["model"]["top"].get("plant_stress") for r in ok)),
            "out_of_range": dict(oor),
        })
    return out


def answers(rows):
    ok = [r for r in rows if laya_usable(r)]
    res = {}
    for q in QS:
        c = [r["model"]["confidence"].get(q, 0) for r in ok]
        res[q] = {"dist": dict(collections.Counter(r["model"]["top"].get(q) for r in ok)),
                  "same_as_rule": sum(1 for r in ok if r["model"]["top"].get(q) == (r.get("baseline") or {}).get(q)),
                  "conf_min": round(min(c), 4) if c else None, "conf_p5": pct(c, .05),
                  "below_threshold": sum(1 for x in c if x < THRESH.get(q, 0.75)), "n": len(c)}
    return res


def plug_summary(plug_rows, since, until):
    ev = [p for p in plug_rows if p.get("t") and since <= kst(p["t"]) <= until]
    counts = collections.Counter(p.get("event") for p in ev)
    st = [p for p in ev if p.get("event") == "state" and isinstance(p.get("apower"), (int, float))]
    H = collections.OrderedDict()
    for p in st:
        H.setdefault(kst(p["t"]).strftime("%m-%d %H"), []).append(p["apower"])
    hours = [{"hour": k, "avg_w": round(sum(v) / len(v), 1), "max_w": round(max(v), 1), "n": len(v)} for k, v in H.items()]
    # 전력량: 상태 기록 사이 간격 × 앞 값 (간격이 10 분 넘으면 끊김으로 보고 뺀다)
    wh = 0.0
    for a, b in zip(st, st[1:]):
        dt = (kst(b["t"]) - kst(a["t"])).total_seconds()
        if 0 < dt <= 600:
            wh += a["apower"] * dt / 3600
    events = [{k: p.get(k) for k in ("t", "event", "by", "reason", "kind", "confidence", "output") if p.get(k) is not None}
              for p in ev if p.get("event") != "state"]
    return {"counts": dict(counts), "hours": hours, "energy_wh": round(wh, 1), "events": events}


def plot(rows, plug_rows, path):
    """한 장 요약: 온도 · 습도 · 팬/LED · 큐브 전력 · Laya 응답 — 축 하나씩(작은 여러 칸), x 는 KST."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    INK2, GRID = "#5b6878", "#e1e6ec"
    BLUE, ORANGE, GREEN, RED = "#2f6fd6", "#c98a1b", "#1f8a5b", "#d1453b"
    plt.rcParams.update({
        "font.family": ["Malgun Gothic", "DejaVu Sans"], "font.size": 10, "axes.unicode_minus": False,
        "figure.facecolor": "#fff", "axes.facecolor": "#fff", "axes.edgecolor": GRID, "axes.labelcolor": INK2,
        "xtick.color": INK2, "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.7,
        "axes.spines.top": False, "axes.spines.right": False, "lines.linewidth": 1.4})
    T = lambda r: kst(r["t"]).replace(tzinfo=None)  # noqa: E731
    t = [T(r) for r in rows]
    S = [r.get("snapshot") or {} for r in rows]
    fig, ax = plt.subplots(5, 1, figsize=(11, 10), sharex=True, gridspec_kw={"height_ratios": [1.2, 1.2, 0.9, 0.8, 0.9]})
    a = ax[0]
    a.axhspan(22, 28, color=GREEN, alpha=0.07, lw=0)
    a.plot(t, [s.get("temperature") for s in S], color=RED)
    a.set_ylabel("온도 (°C)"); a.set_ylim(18, 27)
    a.text(t[0], 26.3, " 로즈 주간 하한 22 °C 위 = 초록 띠", color=INK2, fontsize=9)
    a = ax[1]
    a.axhspan(60, 70, color=GREEN, alpha=0.07, lw=0)
    a.plot(t, [s.get("humidity") for s in S], color=BLUE)
    a.set_ylabel("습도 (%)"); a.set_ylim(50, 82)
    a.text(t[0], 78, " 로즈 습도 60 ~ 70 % = 초록 띠", color=INK2, fontsize=9)
    a = ax[2]
    a.step(t, [s.get("led_pct") for s in S], where="post", color=ORANGE)
    a.step(t, [s.get("fan_pct") for s in S], where="post", color=BLUE)
    a.set_ylabel("장비 (%)"); a.set_ylim(-5, 112)
    a.legend(["LED", "배기팬"], frameon=False, loc="center right", fontsize=9)
    a = ax[3]
    st = [p for p in plug_rows if p.get("event") == "state" and isinstance(p.get("apower"), (int, float))
          and t[0] <= T(p) <= t[-1]]
    a.step([T(p) for p in st], [p["apower"] for p in st], where="post", color=INK2)
    a.set_ylabel("큐브 전력 (W)"); a.set_ylim(-5, 85)
    a = ax[4]
    ok = [r for r in rows if laya_usable(r)]
    a.scatter([T(r) for r in ok], [r["model"]["latency_ms"] / 1000 for r in ok], s=6, color=GREEN, lw=0)
    for r in rows:
        if not laya_usable(r):
            a.axvline(T(r), color=RED, lw=0.8, alpha=0.6)
    a.set_ylabel("Laya 응답 (s)"); a.set_ylim(0, 6.5)
    a.text(t[0], 5.6, " 빨간 세로줄 = Laya 답 없던 분 (규칙으로 판단)", color=INK2, fontsize=9)
    for x in ax:
        for r in rows:
            if laya_usable(r) and r["model"]["top"].get("data_suspect") == "true":
                x.axvspan(T(r), T(r) + (t[1] - t[0]), color=ORANGE, alpha=0.12, lw=0)
    ax[0].text(t[0], 18.4, " 주황 음영 = Laya '데이터 이상' 분", color=INK2, fontsize=9)
    ax[-1].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    ax[-1].xaxis.set_major_locator(mdates.HourLocator(byhour=range(0, 24, 2)))
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("shadow", nargs="+", help="shadow-YYYY-MM-DD.jsonl (여러 개, 날짜 순)")
    ap.add_argument("--plug", nargs="*", default=[], help="plug-YYYY-MM-DD.jsonl")
    ap.add_argument("--since", default=None, help="KST 시작 (예 2026-12-01T11:01)")
    ap.add_argument("--until", default=None, help="KST 끝")
    ap.add_argument("--json", default=None)
    ap.add_argument("--fig", default=None, help="한 장 요약 그림 PNG (matplotlib 필요)")
    a = ap.parse_args(argv)
    rows = [r for f in a.shadow for r in read_rows(f) if r.get("t")]
    rows.sort(key=lambda r: kst(r["t"]))
    if not rows:
        print("기록 없음")
        return 1
    since = parse_kst(a.since) if a.since else kst(rows[0]["t"])
    until = parse_kst(a.until) if a.until else kst(rows[-1]["t"])
    rows = [r for r in rows if since <= kst(r["t"]) <= until]
    base = analyze(rows, since)
    # 날짜를 붙인 명령 목록 (laya_ctl_report 는 시각만 적는다)
    acts, seen = [], set()
    for r in rows:
        la = (r.get("autoctl") or {}).get("last_action") or {}
        if la.get("t") and la["t"] not in seen and la["t"] >= since.timestamp():
            seen.add(la["t"])
            d = kst(la["t"])
            acts.append({"day": d.strftime("%m-%d"), "at": d.strftime("%H:%M:%S"), "sent": la.get("sent"),
                         "source": la.get("source"), "rules": la.get("rules"), "result": la.get("result")})
    none = [{"kst": kst(r["t"]).strftime("%m-%d %H:%M"),
             "why": str((r.get("model") or {}).get("error") or (r.get("model") or {}).get("skipped") or r.get("skipped"))[:80]}
            for r in rows if not laya_usable(r)]
    lat = sorted(((r["model"]["latency_ms"], kst(r["t"]).strftime("%m-%d %H:%M")) for r in rows if laya_usable(r)), reverse=True)
    oor = collections.Counter(x for r in rows for x in out_of_range(r))
    plug_rows = [p for f in a.plug for p in read_rows(f)]
    summ = base["summary"]
    summ.pop("fan_change_times", None)
    res = {"since": since.isoformat(), "until": until.isoformat(), "summary": summ, "answers": answers(rows),
           "hourly": hourly(rows, acts), "actions": acts, "laya_none": none, "latency_top": lat[:10],
           "out_of_range_minutes": dict(oor),
           "plug": plug_summary(plug_rows, since, until) if a.plug else None}
    print(json.dumps({k: res[k] for k in ("since", "until", "summary", "answers", "out_of_range_minutes")}, ensure_ascii=False, indent=1))
    print("\n시간대 | 분 | Laya | 온도 | 습도 | 팬 | LED | 명령 | p95 ms | 이상 | 식물 상태 | 범위 밖")
    for h in res["hourly"]:
        print(h["hour"], h["rows"], h["laya_ok"], h["temp"], h["hum"], h["fan"], h["led"], h["actions"], h["lat_p95"],
              h["suspect"], h["stress"], h["out_of_range"], sep=" | ")
    if res["plug"]:
        p = res["plug"]
        print("\nplug-agent:", p["counts"], "전력량 %.1f Wh" % p["energy_wh"])
        for e in p["events"]:
            print(" ", json.dumps(e, ensure_ascii=False))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    if a.fig:
        plot(rows, plug_rows, a.fig)
        print("그림:", a.fig)
    return 0


if __name__ == "__main__":
    sys.exit(main())
