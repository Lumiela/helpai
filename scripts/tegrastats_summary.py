#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tegrastats 기록 요약 — Laya 호출 한 번이 젯슨에 주는 부하와, 호출 주기를 바꾸면 얼마가 되는지 (2026-12-01).

    ssh … 'timeout 300 tegrastats --interval 1000 | while IFS= read -r l; do echo "$(date +%H:%M:%S) $l"; done' > tegra.log
    python scripts/tegrastats_summary.py tegra.log --periods 60,15

줄 앞의 "HH:MM:SS" 는 위처럼 붙인 시각(없어도 된다). Xavier NX(JetPack 5) 형식:
  RAM u/tMB … CPU [a%@f,…] … GR3D_FREQ g%@… … CPU@t1C … GPU@t2C … VDD_IN p/avgmW …
호출 구간 = GR3D 가 --busy(기본 10 %) 이상인 연속 초. 호출 한 번의 GPU 바쁜 시간 = 그 구간 GR3D % 합 / 100.
"""
import argparse
import re
import statistics as st
import sys


def parse(path):
    rows = []
    for line in open(path, encoding="utf-8", errors="replace"):
        m = re.search(r"RAM (\d+)/(\d+)MB", line)
        if not m:
            continue
        ts = re.match(r"\d\d:\d\d:\d\d(\.\d+)?", line)
        r = {"t": ts[0] if ts else None,
             "ram": int(m[1]), "ram_total": int(m[2])}
        c = re.search(r"CPU \[([^\]]*)\]", line)
        cores = [int(x) for x in re.findall(r"(\d+)%@", c[1])] if c else []
        r["cpu"] = sum(cores) / len(cores) if cores else None
        g = re.search(r"GR3D_FREQ (\d+)%", line)
        r["gpu"] = int(g[1]) if g else None
        p = re.search(r"VDD_IN (\d+)mW", line)
        r["power"] = int(p[1]) if p else None
        for k, pat in (("t_cpu", r"CPU@([\d.]+)C"), ("t_gpu", r"GPU@([\d.]+)C")):
            x = re.search(pat, line)
            r[k] = float(x[1]) if x else None
        rows.append(r)
    return rows


def bursts(rows, busy):
    out, cur = [], None
    for i, r in enumerate(rows):
        if (r["gpu"] or 0) >= busy:
            if cur is None:
                cur = [i, i]
            else:
                cur[1] = i
        elif cur is not None:
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    return out


def q(xs, p):
    xs = sorted(x for x in xs if x is not None)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--busy", type=int, default=10, help="GR3D %% 이상이면 호출 중으로 본다")
    ap.add_argument("--dt", type=float, default=1.0, help="tegrastats --interval (초)")
    ap.add_argument("--periods", default="60,15", help="추정할 호출 주기(초), 쉼표로")
    a = ap.parse_args(argv)
    rows = parse(a.log)
    if not rows:
        print("tegrastats 줄 없음")
        return 1
    bs = bursts(rows, a.busy)
    inb = set(i for s, e in bs for i in range(s, e + 1))
    idle = [r for i, r in enumerate(rows) if i not in inb]
    act = [r for i, r in enumerate(rows) if i in inb]
    pw = [r["power"] for r in idle if r["power"]]
    idle_p = st.median(pw) if pw else None       # VDD_IN 은 JetPack 5 에서 root 로만 보인다
    idle_cpu = st.mean([r["cpu"] for r in idle if r["cpu"] is not None]) if idle else None
    calls = []
    for s, e in bs:
        seg = rows[s:e + 1]
        calls.append({"from": seg[0]["t"], "sec": round(len(seg) * a.dt, 1),
                      "gpu_busy_s": round(sum(r["gpu"] for r in seg) * a.dt / 100, 2),
                      "gpu_peak": max(r["gpu"] for r in seg),
                      "cpu_avg": round(st.mean(r["cpu"] for r in seg if r["cpu"] is not None), 1),
                      "power_peak_mw": max(r["power"] or 0 for r in seg),
                      "extra_mj": a.dt * sum(r["power"] - idle_p for r in seg) if idle_p and all(r["power"] for r in seg) else None})
    n = len(rows)
    print("기록 %.0f 초 (%s ~ %s, %d 줄)" % (n * a.dt, rows[0]["t"], rows[-1]["t"], n))
    print("RAM 사용 %d ~ %d MB / %d MB (여유 최소 %d MB)" % (
        min(r["ram"] for r in rows), max(r["ram"] for r in rows), rows[0]["ram_total"],
        rows[0]["ram_total"] - max(r["ram"] for r in rows)))
    print("쉴 때: CPU 평균 %.1f %% · GPU 0 · 전력 중앙 %s mW" % (idle_cpu or 0, idle_p))
    print("온도 CPU 최대 %s °C · GPU 최대 %s °C" % (max(r["t_cpu"] or 0 for r in rows), max(r["t_gpu"] or 0 for r in rows)))
    print("\n호출 구간 %d 번 (GR3D ≥ %d %%)" % (len(calls), a.busy))
    for c in calls:
        print("  %s  %.1f s · GPU 바쁨 %.2f s (최대 %d %%) · CPU 평균 %.1f %%%s" % (
            c["from"], c["sec"], c["gpu_busy_s"], c["gpu_peak"], c["cpu_avg"],
            " · 추가 에너지 %.1f J" % (c["extra_mj"] / 1000) if c["extra_mj"] is not None else ""))
    if not calls:
        return 0
    g = st.median(c["gpu_busy_s"] for c in calls)
    sec = st.median(c["sec"] for c in calls)
    es = [c["extra_mj"] for c in calls if c["extra_mj"] is not None]
    ej = st.median(es) / 1000 if es else None
    cpu_act = st.mean(r["cpu"] for r in act if r["cpu"] is not None)
    print("\n호출 한 번 (중앙): GPU 바쁨 %.2f s · 구간 %.1f s · CPU 평균 %.1f %% (쉴 때 %.1f %%)%s" % (
        g, sec, cpu_act, idle_cpu or 0, " · 추가 에너지 %.1f J" % ej if ej is not None else ""))
    print("\n주기별 추정 (호출 한 번 비용이 같다고 볼 때)")
    print("  주기   GPU 평균 사용률   바쁜 시간 비율   CPU 평균   평균 추가 전력")
    for p in [float(x) for x in a.periods.split(",")]:
        duty = min(1.0, sec / p)
        print("  %3.0f s   %5.1f %%          %5.1f %%         %4.1f %%     %s" % (
            p, 100 * g / p, 100 * duty, (idle_cpu or 0) * (1 - duty) + cpu_act * duty,
            "%.0f mW" % (1000 * ej / p) if ej is not None else "(전력 못 읽음)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
