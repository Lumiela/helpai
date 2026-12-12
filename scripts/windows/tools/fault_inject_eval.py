# -*- coding: utf-8 -*-
"""
실데이터 고장 주입 평가 — 실제 하루치(1분 CSV)에 고장을 넣고, data_suspect 탐지율·오탐률·탐지 지연을 잰다.

  변형 4가지:  rule_cur  교사 규칙(현행: 온도만 30분 고정)
               rule_A    교사 규칙(A안: 온도와 습도가 함께 30분 고정)
               model_cur r1 FP16 (현행 state 문장)
               model_A   r1 FP16 (A안으로 만든 state 문장)
usage (helpai-decision 폴더에서, .venv-gpu):
  python fault_eval.py <csv> <onnx_dir> <out_dir> [--no-model]
"""
import csv
import dataclasses
import json
import sys
import time
from collections import deque
from datetime import datetime, timedelta, timezone

sys.path.insert(0, ".")
import yaml                                                    # noqa: E402
from helpai_decide import labeler                              # noqa: E402
from helpai_decide.features import build_state                 # noqa: E402
from helpai_decide.profile import load_profile                 # noqa: E402
from helpai_decide.questions import load_questions             # noqa: E402
from helpai_decide.replay import replay                        # noqa: E402

KST = timezone(timedelta(hours=9))
CSV, ONNX, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
USE_MODEL = "--no-model" not in sys.argv
C = "CUBE001."
T, H, LUX, OK = C + "temperature", C + "humidity", C + "lux", C + "ads1115_ok"
ONSETS_KST = ["02:00", "05:30", "09:00", "12:30", "16:00", "19:30"]   # 고장 시작 (현지) — 서로 겹치지 않게

# 고장 종류: (이름, 지속 분, 설명, 현 규칙 범위 안인가)
FAULTS = [
    ("stuck_sht45", 90, "온습도 센서(SHT45) 멈춤 — 온도·습도가 시작 값에 고정", True),
    ("stuck_temp_only", 90, "온도만 고정, 습도는 정상 (같은 칩이라 드묾)", True),
    ("dropout", 10, "보고 끊김 — 모든 값이 10분 동안 안 옴", True),
    ("missing_th", 20, "온습도 값만 20분 누락 (읽기 실패)", True),
    ("lux_fail", 60, "조도계 고장 — LED 100 % 인데 조도 0", True),
    ("soil_err", 60, "토양 센서(ADS1115) 오류 플래그", True),
    ("spike", 3, "온도 순간 튐 +8 C (3분)", False),
    ("drift", 120, "온도 서서히 틀어짐 +0.05 C/분 (2시간 +6 C)", False),
]


def load_rows(path):
    rows = []
    for r in csv.DictReader(open(path, encoding="utf-8")):
        t = datetime.fromisoformat(r.pop("time").replace("Z", "+00:00"))
        rows.append((t, {k: (float(v) if v != "" else None) for k, v in r.items()}))
    return rows


def onset_utc(rows, hhmm):
    day = rows[0][0].astimezone(KST).date() + timedelta(days=0)
    # 첫 행이 전날 15:01 UTC = 당일 00:01 KST
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=KST).astimezone(timezone.utc)


def inject(rows, kind, dur, onsets):
    out = []
    windows = [(o, o + timedelta(minutes=dur)) for o in onsets]
    frozen = {}
    for t, v in rows:
        v = dict(v)
        for i, (a, b) in enumerate(windows):
            if not (a <= t < b):
                continue
            k = (t - a).total_seconds() / 60.0
            if kind in ("stuck_sht45", "stuck_temp_only"):
                if i not in frozen:
                    frozen[i] = (v[T], v[H])
                v[T] = frozen[i][0]
                if kind == "stuck_sht45":
                    v[H] = frozen[i][1]
            elif kind == "dropout":
                v = {c: None for c in v}
            elif kind == "missing_th":
                v[T] = v[H] = None
            elif kind == "lux_fail":
                v[LUX] = 0.0
            elif kind == "soil_err":
                v[OK] = 0.0
            elif kind == "spike":
                v[T] = v[T] + 8.0
            elif kind == "drift":
                v[T] = v[T] + 0.05 * (k + 1)
        out.append((t, v))
    return out, windows


def run_variants(rows, zone):
    """같은 행에서 cur / A 두 가지 Snapshot 을 만든다.
    A안: replay 의 temp_flat_30m(온도 30분 변화 < 0.05) 이면서 습도도 같은 창에서 < 0.05 일 때만 고정."""
    hum = deque()
    it = iter(rows)
    out = []
    for snap, info in replay(iter(rows), zone):
        t = datetime.fromisoformat(info["utc"])
        for tt, v in it:                                   # t 까지의 습도를 창에 넣는다 (replay 와 같은 창)
            hum.append((tt, v.get(H)))
            if tt >= t:
                break
        while hum and (t - hum[0][0]) > timedelta(minutes=30):
            hum.popleft()
        hs = [x for _, x in hum if x is not None]
        hum_flat = len(hs) >= 10 and (max(hs) - min(hs)) < 0.05
        snap_a = dataclasses.replace(snap, temp_flat_30m=snap.temp_flat_30m and hum_flat)
        out.append((t, snap, snap_a))
    return out


def main():
    profile = load_profile("profiles/crops.json", "rose")
    questions = load_questions("configs/questions.yaml")
    zone = yaml.safe_load(open("configs/replay.yaml", encoding="utf-8"))["zone"]
    base = load_rows(CSV)
    onsets = [onset_utc(base, x) for x in ONSETS_KST]

    pred = None
    cache = {}
    if USE_MODEL:
        from helpai_decide.onnx_predictor import OnnxPredictor
        from helpai_decide.predict import normalize_response
        pred = OnnxPredictor(ONNX, providers=("cuda", "cpu"))
        print("ONNX 제공자", pred.providers)

    def model_suspect(state):
        key = json.dumps(state, sort_keys=True)
        if key not in cache:
            resp = pred.ask(state, questions)
            ans = normalize_response(questions, resp)
            cache[key] = ans
        return cache[key]

    def judge(snap):
        st = build_state(snap, profile)
        g = labeler.label(snap, profile, questions)
        rule = labeler.argmax(g["data_suspect"]["probabilities"]) == "true"
        rule_fan = labeler.argmax(g["fan_action"]["probabilities"])
        res = {"rule": rule, "rule_fan": rule_fan, "reasons": labeler.suspect_reasons(snap, profile)}
        if pred is not None:
            a = model_suspect(st)
            res["model"] = labeler.argmax(a["data_suspect"]) == "true"
            res["model_fan"] = labeler.argmax(a["fan_action"])
            res["p_true"] = a["data_suspect"]["true"]
        return res

    report = {"csv": CSV, "onsets_kst": ONSETS_KST, "baseline": {}, "faults": {}}
    t0 = time.time()

    # ── 1) 고장 없는 실데이터: 오탐률 (분 단위 전체)
    base_v = run_variants(base, zone)
    fa = {"rule_cur": 0, "rule_A": 0, "model_cur": 0, "model_A": 0}
    for t, s_cur, s_a in base_v:
        jc, ja = judge(s_cur), judge(s_a)
        fa["rule_cur"] += jc["rule"]
        fa["rule_A"] += ja["rule"]
        if pred is not None:
            fa["model_cur"] += jc["model"]
            fa["model_A"] += ja["model"]
    n = len(base_v)
    report["baseline"] = {"rows": n, "false_alarm": {k: {"n": v, "rate": round(v / n, 4)} for k, v in fa.items()}}
    print("기준(고장 없음) %d 분 · 오탐 %s  (%.0f s)" % (n, {k: v for k, v in fa.items()}, time.time() - t0))

    # ── 2) 고장 종류별
    for kind, dur, desc, in_scope in FAULTS:
        rows, windows = inject(base, kind, dur, onsets)
        vs = run_variants(rows, zone)
        per = {k: [] for k in ("rule_cur", "rule_A", "model_cur", "model_A")}
        wrong_fan = {k: 0 for k in ("rule_cur", "model_cur")}
        rows_in = 0
        for (a, b) in windows:
            first = {k: None for k in per}
            for t, s_cur, s_a in vs:
                if not (a <= t < b + timedelta(minutes=5)):
                    continue
                rows_in += 1
                m = (t - a).total_seconds() / 60.0
                jc, ja = judge(s_cur), judge(s_a)
                hits = {"rule_cur": jc["rule"], "rule_A": ja["rule"]}
                if pred is not None:
                    hits.update({"model_cur": jc["model"], "model_A": ja["model"]})
                    if kind in ("spike", "drift") and jc["model_fan"] == "up":
                        wrong_fan["model_cur"] += 1
                if kind in ("spike", "drift") and jc["rule_fan"] == "up":
                    wrong_fan["rule_cur"] += 1
                for k, h in hits.items():
                    if h and first[k] is None:
                        first[k] = m
            for k in per:
                per[k].append(first[k])
        summ = {}
        for k, firsts in per.items():
            if pred is None and k.startswith("model"):
                continue
            det = [x for x in firsts if x is not None]
            summ[k] = {"detected": len(det), "episodes": len(firsts), "rate": round(len(det) / len(firsts), 3),
                       "delay_min": None if not det else {"min": min(det), "median": sorted(det)[len(det) // 2],
                                                          "max": max(det)},
                       "per_episode": firsts}
        report["faults"][kind] = {"desc": desc, "duration_min": dur, "in_rule_scope": in_scope,
                                  "rows_evaluated": rows_in, "detect": summ,
                                  "fan_up_during_fault": wrong_fan if kind in ("spike", "drift") else None}
        line = "  ".join("%s %d/%d%s" % (k, v["detected"], v["episodes"],
                                         "" if not v["delay_min"] else " (지연 중앙 %g분)" % v["delay_min"]["median"])
                         for k, v in summ.items())
        print("%-16s %s  (%.0f s)" % (kind, line, time.time() - t0))

    report["model_calls"] = len(cache)
    report["elapsed_s"] = round(time.time() - t0, 1)
    import os
    os.makedirs(OUT, exist_ok=True)
    json.dump(report, open(os.path.join(OUT, "fault_eval.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("저장", os.path.join(OUT, "fault_eval.json"), "· 모델 호출", len(cache))


if __name__ == "__main__":
    main()
