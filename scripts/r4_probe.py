# -*- coding: utf-8 -*-
"""
r4 관문 점검 (docs/11 §4, C5) — ONNX 모델이 r4 에서 새로 배운 것을 지키는지 교사(labeler)와 맞춰 본다.

  python scripts/r4_probe.py --model-dir runs/<rev>/onnx_fp16 --out runs/<rev>/r4_probe.json \
      [--csv data/raw/r4_cube001_1103_1203.csv] [--providers cuda,cpu]

  1. ranges   — 범위 6 가지(서버 새 범위 · 옛 범위 · 학습에 없던 범위 4)에서 합성 400 행씩: 다섯 질문 일치율 (C3d, 목표 ≥ 0.99)
  2. sensors  — 합성 센서 고장 블록(학습과 다른 seed) 시나리오별 일치율 (C3c)
  3. extremes — 합성 극단값 블록(다른 seed) 시나리오별 일치율 (C3b)
  4. lux_errors — 실데이터에서 조도계 하나가 오류값인 분(11-30 ~ 12-03): 빛·의심 일치, 'LED 줄임'이 나온 수 (조도 튐)
  5. fault_1203 — 12-03 08:30 ~ 11:00 고장 실례(조도계 고장·현장 점검, 학습에서 뺀 구간): 다섯 질문 일치
  6. outcome  — 제어 뒤 결과 지표(helpai_decide/outcome.py, docs/04 §8): 실데이터 '그 뒤'로 본 need·no_need·효과 있던
                실제 조치에서 모델 비율 ≥ 교사 비율 − 0.01 (관문). 실제 조치 효과율(규칙 자체 평가)도 같이 저장
  · 섹션마다 결과 파일을 다시 쓴다(뒤 섹션이 실패해도 앞 결과는 남는다).
  · 서버·큐브에는 아무것도 보내지 않는다. onnxruntime(-gpu) 가 있는 venv 에서 돌린다.
"""
import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml                                                    # noqa: E402
from helpai_decide import labeler, outcome, synth              # noqa: E402
from helpai_decide.features import build_state, lux_sensor_states   # noqa: E402
from helpai_decide.onnx_predictor import OnnxPredictor         # noqa: E402
from helpai_decide.predict import normalize_response           # noqa: E402
from helpai_decide.profile import load_profile, normalize_profile   # noqa: E402
from helpai_decide.questions import load_questions             # noqa: E402
from helpai_decide.replay import read_wide_csv, replay         # noqa: E402


def variant(base, name, td, tn, h, soil, lux, pp=None):
    d = json.loads(json.dumps(base))
    d.update({"temp_day": {"min": td[0], "max": td[1]}, "temp_night": {"min": tn[0], "max": tn[1]},
              "humidity_day": {"min": h[0], "max": h[1]}, "humidity_night": {"min": h[0], "max": h[1]},
              "soil_moisture": {"min": soil[0], "max": soil[1]}, "lux_day": {"min": lux[0], "max": lux[1]}})
    if pp:
        d["photoperiod"] = {"on": pp[0], "off": pp[1]}
    p = normalize_profile(d, base["id"])
    p["label"] = name
    return p


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--csv", default=str(ROOT / "data" / "raw" / "r4_cube001_1103_1203.csv"))
    ap.add_argument("--zone-config", default=str(ROOT / "configs" / "replay_r4.yaml"))
    ap.add_argument("--providers", default="cuda,cpu")
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--outcome-max", type=int, default=600, help="결과 지표 (질문, 분류)마다 채점 상한")
    a = ap.parse_args(argv)

    base = load_profile()
    q = load_questions()
    scfg = yaml.safe_load(open(ROOT / "configs" / "dataset_r4.yaml", encoding="utf-8"))["synth"]
    pred = OnnxPredictor(a.model_dir, providers=tuple(a.providers.split(",")))
    print("모델", a.model_dir, "·", pred.providers, flush=True)
    cache = {}
    top = lambda p: max(p, key=p.get)

    def ask(st):
        k = json.dumps(st, sort_keys=True)
        if k not in cache:
            cache[k] = normalize_response(q, pred.ask(st, q))
        return cache[k]

    def score(rows, key=lambda s, sc: sc):
        """rows: [(snap, scenario, profile)] → {묶음: {n, 질문별 일치, 불일치 상위}}."""
        agg = {}
        for s, sc, p in rows:
            g = {k: top(v["probabilities"]) for k, v in labeler.label(s, p, q).items()}
            ans = ask(build_state(s, p))
            b = agg.setdefault(key(s, sc), {"n": 0, "agree": Counter(), "dis": Counter()})
            b["n"] += 1
            for k in q:
                m = top(ans[k])
                if m == g[k]:
                    b["agree"][k] += 1
                else:
                    b["dis"]["%s %s→%s" % (k, g[k], m)] += 1
        return {k: {"n": v["n"], "agreement": {x: round(v["agree"][x] / v["n"], 4) for x in q},
                    "min": round(min(v["agree"][x] / v["n"] for x in q), 4),
                    "top_disagreements": v["dis"].most_common(6)} for k, v in sorted(agg.items())}

    rep = {"model_dir": a.model_dir}
    t0 = time.time()
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)

    def save():
        rep["calls"] = len(cache)
        json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # 1. 범위
    profiles = [
        variant(base, "서버 새 범위(12-03)", (22, 30), (20, 30), (60, 70), (70, 80), (6000, 12000)),
        variant(base, "옛 범위(~12-03)", (22, 30), (22, 30), (60, 70), (30, 60), (6000, 12000)),
        variant(base, "서늘한 작물", (16, 22), (12, 18), (55, 75), (40, 55), (4000, 9000), ("05:00", "21:00")),
        variant(base, "더운 작물", (26, 34), (22, 28), (65, 85), (60, 75), (10000, 20000)),
        variant(base, "건조 선호", (20, 28), (16, 24), (40, 55), (20, 35), (8000, 15000), ("06:00", "18:00")),
        variant(base, "좁은 범위", (23, 25), (21, 23), (62, 66), (72, 76), (7000, 8000)),
    ]
    rows = []
    for i, p in enumerate(profiles):
        c = dict(scfg, n=a.n, seed=4242 + i, boundary_led_lux_n=0, temp_fault_n=0, range_mix_n=0, sensor_fault_n=0,
                 extreme_n=0)
        rows += [(s, p["label"], p) for s, _ in synth.generate(p, c)]
    rep["ranges"] = score(rows)
    save()
    print("[범위] %.0f s" % (time.time() - t0), flush=True)
    # 2·3. 센서 고장·극단값 (학습과 다른 seed)
    c = dict(scfg, n=0, seed=99, sensor_fault_n=a.n * 2, extreme_n=a.n)
    for blk in ("sensors", "extremes"):
        cc = dict(c, sensor_fault_n=c["sensor_fault_n"] if blk == "sensors" else 0, extreme_n=c["extreme_n"] if blk == "extremes" else 0)
        rep[blk] = score(list(synth.generate3(base, cc)))
        save()
        print("[%s] %.0f s" % (blk, time.time() - t0), flush=True)
    # 4·5. 실데이터
    if Path(a.csv).exists():
        zone = yaml.safe_load(open(a.zone_config, encoding="utf-8"))["zone"]
        f0, f1 = datetime(2026, 12, 3, 8, 30), datetime(2026, 12, 3, 11, 0)
        lux_err, fault, every = [], [], []
        for s, info in replay(read_wide_csv(a.csv), zone):
            every.append(s)
            t = s.local_time
            if f0 <= t < f1:
                fault.append((s, "12-03 08:30~11:00", base))
            elif t >= datetime(2026, 11, 30) and "error_value" in lux_sensor_states(s) and t.minute % 2 == 0:
                lux_err.append((s, "lux_one_error_real", base))
        rep["lux_errors"] = score(lux_err)
        dec = sum(1 for s, _, p in lux_err if top(ask(build_state(s, p))["light_action"]) == "decrease")
        rep["lux_errors_light_decrease"] = dec
        rep["fault_1203"] = score(fault, key=lambda s, sc: "%02d" % s.local_time.hour)
        rep["fault_1203_all"] = score(fault)
        save()
        print("[실데이터] 조도계 오류값 %d 분 · 12-03 고장 %d 분 · %.0f s" % (len(lux_err), len(fault), time.time() - t0), flush=True)
        # 6. 제어 뒤 결과 지표
        try:
            ex = yaml.safe_load(open(ROOT / "configs" / "dataset_r4.yaml", encoding="utf-8"))["replay"].get("exclude") or []
            rep["outcome"] = outcome.evaluate(
                every, base, exclude=ex, max_per_bucket=a.outcome_max,
                model_answer=lambda s: {k: top(ask(build_state(s, base))[k]) for k in outcome.QUESTIONS})
            print("[결과 지표] 채점 %d 건 · %.0f s" % (rep["outcome"]["cases_scored"], time.time() - t0), flush=True)
        except Exception as e:                                  # noqa: BLE001 — 앞 섹션 결과는 남긴다
            rep["outcome_error"] = repr(e)
            print("[결과 지표] 실패:", repr(e), flush=True)
    save()
    for sec in ("ranges", "sensors", "extremes", "lux_errors", "fault_1203_all"):
        for k, v in (rep.get(sec) or {}).items():
            print("%-10s %-22s n=%4d 최저 %.3f  %s" % (sec, k, v["n"], v["min"],
                                                    " ".join("%s %.3f" % (x[:5], y) for x, y in v["agreement"].items())))
    if "lux_errors_light_decrease" in rep:
        print("조도계 오류값 분에서 'LED 줄임' 답: %d" % rep["lux_errors_light_decrease"])
    g = (rep.get("outcome") or {}).get("gate")
    if g:
        print("결과 지표 관문:", "통과" if g["pass"] else "실패")
        for x in g["checks"]:
            print("  %-13s %-8s n=%4d 모델 %.3f 교사 %.3f %s" % (x["q"], x["kind"], x["n"], x["model"], x["teacher"],
                                                          ("✓" if x["pass"] else "✗") if x["judged"] else "표본 부족"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
