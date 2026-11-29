# -*- coding: utf-8 -*-
"""
C1 규칙 밖 이상 — 판단 기준 후보를 실데이터로 잰다 (docs/04 §6, docs/07 C1). 모델·서버 없이 1 분 CSV 만 읽는다.

  python scripts/c1_candidates.py [NAME=csv:YYYY-MM-DD:YYYY-MM-DD ...]   (기본: B·C 구간)

  · 실데이터 헛경보: 후보마다 '걸린 분' 수 (고장이 없다고 보는 실제 기록)
  · 고장 주입: 각 날짜 × 6 시각에 순간 튐(+8 C, 3 분)·서서히 틀어짐(+0.05 C/분, 120 분)·온도만 멈춤·온습도 함께 멈춤(90 분)
    을 넣고 탐지 수와 지연(분)을 센다. 정답은 주입 자체라 교사 규칙과 무관하다.
"""
import csv
import math
import statistics as st
import sys
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def load(path, d0, d1):
    out = []
    for r in csv.DictReader(open(path, encoding="utf-8")):
        t = datetime.fromisoformat(r["time"].replace("Z", "+00:00")).astimezone(KST)
        if not (d0 <= t.date().isoformat() <= d1): continue
        g = lambda k: (float(r["CUBE001." + k]) if r.get("CUBE001." + k, "") != "" else None)
        out.append((t, g("temperature"), g("humidity"), g("led1"), g("fan1"), g("pump")))
    return out
m = timedelta(minutes=1)
ONSETS = ["02:00", "05:30", "09:00", "12:30", "16:00", "19:30"]

def spike(S, t, th=4.0):
    x = S.get(t)
    if not x or x[0] is None: return False
    prev = [S[t - k * m][0] for k in range(4, 19) if t - k * m in S and S[t - k * m][0] is not None]
    return len(prev) >= 10 and abs(x[0] - st.median(prev)) >= th

def drift(S, t, w=60, dT=3.0, dH=-1.0):
    a, b = S.get(t - w * m), S.get(t)
    if not a or not b or None in (a[0], a[1], b[0], b[1]): return False
    return abs(b[0] - a[0]) >= dT and ((b[1] - a[1]) * (1 if b[0] > a[0] else -1)) >= dH   # 오르면 RH 안 떨어짐, 내리면 RH 안 오름

def no_response(S, t, look=30, settle=10, eps=0.05):
    # 지난 look 분 안에, settle 분 넘게 전에 LED ≥50 %p 또는 팬 ≥30 %p 바뀜 → 그 뒤로 온도가 eps 넘게 안 움직임
    for k in range(settle, look + 1):
        c, p = S.get(t - k * m), S.get(t - (k + 1) * m)
        if not c or not p: continue
        big = any(c[i] is not None and p[i] is not None and abs(c[i] - p[i]) >= th for i, th in ((2, 50), (3, 30)))
        if big:
            seg = [S[t - j * m][0] for j in range(0, k + 1) if t - j * m in S and S[t - j * m][0] is not None]
            if len(seg) >= settle and max(seg) - min(seg) < eps: return True
            return False
    return False

DET = {"spike": lambda S, t: spike(S, t), "drift": lambda S, t: drift(S, t),
       "drift_dH0": lambda S, t: drift(S, t, dH=0.0), "drift90": lambda S, t: drift(S, t, w=90, dT=3.5),
       "drift_5min": lambda S, t: all(drift(S, t - k * m) for k in range(5)),
       "d60_2.5": lambda S, t: drift(S, t, w=60, dT=2.5), "d90_3.0": lambda S, t: drift(S, t, w=90, dT=3.0),
       "d120_4.0": lambda S, t: drift(S, t, w=120, dT=4.0), "d120_4.5": lambda S, t: drift(S, t, w=120, dT=4.5),
       "d60_3|d120_4.5": lambda S, t: drift(S, t) or drift(S, t, w=120, dT=4.5),
       "d60_3|d90_3.5": lambda S, t: drift(S, t) or drift(S, t, w=90, dT=3.5),
       "no_response": lambda S, t: no_response(S, t)}

def inject(S, kind, onset, dur):
    S = dict(S); frozen = None
    for k in range(dur):
        t = onset + k * m
        if t not in S: continue
        v = list(S[t])
        if v[0] is None: continue
        if kind == "spike": v[0] += 8.0
        elif kind == "drift": v[0] += 0.05 * (k + 1)
        elif kind == "stuck_temp_only":
            frozen = v[0] if frozen is None else frozen; v[0] = frozen
        elif kind == "stuck_sht45":
            if frozen is None: frozen = (v[0], v[1])
            v[0], v[1] = frozen
        S[t] = tuple(v)
    return S

def run(name, rows):
    S = {r[0].replace(second=0, microsecond=0): r[1:] for r in rows}
    ts = sorted(S)
    print("\n=== %s (%d 분, %s ~ %s)" % (name, len(ts), ts[0].date(), ts[-1].date()))
    fa = {k: sum(1 for t in ts if f(S, t)) for k, f in DET.items()}
    print("실데이터 헛경보 분:", fa)
    days = sorted(set(t.date() for t in ts))
    for kind, dur, dets in (("spike", 3, ["spike"]), ("drift", 120, ["drift", "drift_dH0", "drift90", "drift_5min", "d60_2.5", "d90_3.0", "d120_4.0", "d120_4.5", "d60_3|d120_4.5", "d60_3|d90_3.5"]),
                            ("stuck_temp_only", 90, ["no_response"]), ("stuck_sht45", 90, ["no_response"])):
        res = {d: [] for d in dets}; n = 0
        for day in days:
            for hm in ONSETS:
                h, mi = map(int, hm.split(":"))
                on = datetime(day.year, day.month, day.day, h, mi, tzinfo=ts[0].tzinfo)
                if on not in S or S[on][0] is None: continue
                n += 1
                I = inject(S, kind, on, dur)
                for d in dets:
                    hit = next((k for k in range(dur) if on + k * m in I and DET[d](I, on + k * m)), None)
                    res[d].append(hit)
        for d, hs in res.items():
            ok = sorted(h for h in hs if h is not None)
            print("  %-16s %-12s 탐지 %3d/%3d  지연 중앙 %s분 최대 %s분" % (kind, d, len(ok), n, ok[len(ok)//2] if ok else "-", ok[-1] if ok else "-"))
if __name__ == "__main__":
    for spec in sys.argv[1:] or ["B=data/raw/period_B_20261103_1119.csv:2026-11-04:2026-11-19",
                                  "C=data/raw/period_C_20261123_1129.csv:2026-11-24:2026-11-29"]:
        name, rest = spec.split("=", 1)
        path, d0, d1 = rest.rsplit(":", 2)
        run(name, load(path, d0, d1))
