# -*- coding: utf-8 -*-
"""
r5 히터 · 가습 관문 점검 (docs/12 §6) — ONNX 모델의 heater_action · humidifier_action 을 교사(labeler)와 맞춘다.

  python scripts/r5_probe.py --model-dir runs/<rev>/onnx_fp16 --out runs/<rev>/r5_probe.json [--providers cuda,cpu]

  1. climate  — 합성 히터 · 가습 블록(학습과 다른 seed): 일곱 질문 일치율 (목표 ≥ 0.99)
  2. safety   — 1 의 행 중 교사가 '안전 줄'(문 열림 · 온도/습도 못 믿음 · 85 % · 60 분 상승)로 켜진 장치를 끄는 행:
                모델도 off 인가 (목표 1.000)
  3. grid     — 규칙 표(docs/12 §2) 격자: 켬/끔 × 최소 유지 앞뒤 · 모름 × 켜는 점 · 끄는 점 앞뒤 × 문 × 낮/밤 (목표 ≥ 0.99)
  4. invariance — 합성 기본 행에 히터 · 가습 · 문 칸을 붙여도 다섯 질문 모델 답이 그대로인가 (참고, r5 에서 새로 생긴 위험)
  · 히터 · 가습 '모름 → hold' 는 학습 뒤 단계의 실데이터 B · C 일치율(real_eval.json)이 본다.
  · 서버 · 큐브에는 아무것도 보내지 않는다.
"""
import argparse
import dataclasses
import json
import random
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml                                                    # noqa: E402
from helpai_decide import labeler, synth                       # noqa: E402
from helpai_decide.features import (Snapshot, build_state, humidifier_temp_rise, humidity_usable_for_humidifier,   # noqa: E402
                                    HUMIDITY_TOO_WET, temperature_usable_for_heater)
from helpai_decide.onnx_predictor import OnnxPredictor         # noqa: E402
from helpai_decide.predict import normalize_response           # noqa: E402
from helpai_decide.profile import load_profile                 # noqa: E402
from helpai_decide.questions import load_questions             # noqa: E402

OLD5 = ("fan_action", "light_action", "irrigate_now", "plant_stress", "data_suspect")
NEW2 = ("heater_action", "humidifier_action")


def safety_kind(s, q):
    """교사가 안전 줄로 켜진 장치를 끄는가 → 이유 문자열, 아니면 None."""
    if q == "heater_action" and s.heater_on is True:
        if s.door_open is True:
            return "heater door"
        if not temperature_usable_for_heater(s):
            return "heater temp unusable"
    if q == "humidifier_action" and s.humidifier_on is True:
        if s.door_open is True:
            return "humid door"
        if not humidity_usable_for_humidifier(s):
            return "humid unusable"
        if s.humidity >= HUMIDITY_TOO_WET:
            return "humid too wet"
        if humidifier_temp_rise(s):
            return "humid temp rise"
    return None


def grid(base):
    rows = []
    for night in (False, True):
        t = datetime(2026, 12, 6, 23, 30) if night else datetime(2026, 12, 6, 12, 0)
        tlo = 20.0 if night else 22.0
        for on in (False, True):
            for mins in (1.0, 2.9, 3.1, 30.0, None):
                for door in (False, True, None):
                    for dt in (-1.5, -0.3, 0.3, 0.8, 1.2, 2.5):
                        for dh in (-6.0, -0.5, 0.5, 4.5, 5.5, 26.0):      # 60 + dh (85 넘는 줄 포함)
                            rows.append(Snapshot(
                                local_time=t, temperature=round(tlo + dt, 1), humidity=60.0 + dh, lux=8000.0,
                                soil_moisture=75.0, soil_calibrated=True, led_pct=0 if night else 80, fan_pct=0,
                                temp_trend_30m=0.0, humidity_trend_30m=0.0, max_data_age_s=3.0,
                                heater_on=on, heater_minutes=mins, humidifier_on=not on if dh < 0 else on,
                                humidifier_minutes=mins, door_open=door))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--providers", default="cuda,cpu")
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--grid-max", type=int, default=1200, help="격자에서 고를 행 수 (고르게)")
    a = ap.parse_args(argv)

    base = load_profile()
    q = load_questions()
    for k in NEW2:
        if k not in q:
            raise SystemExit("질문 정의에 %s 가 없다 — 질문 판 5 (r5) 에서 돌린다" % k)
    scfg = yaml.safe_load(open(ROOT / "configs" / "dataset_r5.yaml", encoding="utf-8"))["synth"]
    pred = OnnxPredictor(a.model_dir, providers=tuple(a.providers.split(",")))
    print("모델", a.model_dir, "·", pred.providers, flush=True)
    cache = {}
    top = lambda p: max(p, key=p.get)

    def ask(st):
        k = json.dumps(st, sort_keys=True)
        if k not in cache:
            cache[k] = normalize_response(q, pred.ask(st, q))
        return cache[k]

    def teacher(s, p):
        return {k: top(v["probabilities"]) for k, v in labeler.label(s, p, q).items()}

    rep = {"model_dir": a.model_dir}
    t0 = time.time()
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)

    def save():
        rep["calls"] = len(cache)
        json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # 1 · 2. 합성 히터 · 가습 (다른 seed)
    rows = list(synth.generate3(base, dict(scfg, n=0, seed=777, boundary_led_lux_n=0, temp_fault_n=0, range_mix_n=0,
                                           sensor_fault_n=0, extreme_n=0, climate_n=a.n)))
    agree, dis, safe = Counter(), Counter(), {}
    for s, _, p in rows:
        g, m = teacher(s, p), {k: top(v) for k, v in ask(build_state(s, p)).items()}
        for k in q:
            if g[k] == m[k]:
                agree[k] += 1
            else:
                dis["%s %s→%s" % (k, g[k], m[k])] += 1
        for k in NEW2:
            why = safety_kind(s, k)
            if why:
                b = safe.setdefault(why, {"n": 0, "off": 0})
                b["n"] += 1
                b["off"] += m[k] == "off"
    n = len(rows)
    rep["climate"] = {"n": n, "agreement": {k: round(agree[k] / n, 4) for k in q},
                      "min": round(min(agree[k] / n for k in q), 4), "top_disagreements": dis.most_common(10)}
    rep["safety"] = {k: dict(v, rate=round(v["off"] / v["n"], 4)) for k, v in sorted(safe.items())}
    save()
    print("[climate · safety] %d 행 · %.0f s" % (n, time.time() - t0), flush=True)

    # 3. 격자
    full = grid(base)
    step = max(1, len(full) // a.grid_max)
    sel = full[::step]
    agree, dis = Counter(), Counter()
    for s in sel:
        g, m = teacher(s, base), {k: top(v) for k, v in ask(build_state(s, base)).items()}
        for k in NEW2:
            if g[k] == m[k]:
                agree[k] += 1
            else:
                dis["%s %s→%s" % (k, g[k], m[k])] += 1
    rep["grid"] = {"n": len(sel), "of": len(full), "agreement": {k: round(agree[k] / len(sel), 4) for k in NEW2},
                   "top_disagreements": dis.most_common(10)}
    save()
    print("[grid] %d / %d 행 · %.0f s" % (len(sel), len(full), time.time() - t0), flush=True)

    # 4. 다섯 질문이 히터 · 가습 칸에 흔들리지 않는가
    rng = random.Random(31)
    same, n4, flips = Counter(), 0, Counter()
    for s, _ in synth.generate(base, dict(scfg, n=a.n // 4, seed=31, boundary_led_lux_n=0, temp_fault_n=0,
                                          range_mix_n=0, sensor_fault_n=0, extreme_n=0, climate_n=0)):
        s2 = dataclasses.replace(s, heater_on=rng.random() < 0.5, heater_minutes=round(rng.uniform(0, 60), 1),
                                 humidifier_on=rng.random() < 0.5, humidifier_minutes=round(rng.uniform(0, 60), 1),
                                 door_open=rng.random() < 0.2)
        a0, a1 = ask(build_state(s, base)), ask(build_state(s2, base))
        n4 += 1
        for k in OLD5:
            if top(a0[k]) == top(a1[k]):
                same[k] += 1
            else:
                flips["%s %s→%s" % (k, top(a0[k]), top(a1[k]))] += 1
    rep["invariance"] = {"n": n4, "same": {k: round(same[k] / n4, 4) for k in OLD5}, "top_flips": flips.most_common(8)}
    save()
    print("[invariance] %d 행 · %.0f s" % (n4, time.time() - t0), flush=True)

    # 요약
    c = rep["climate"]
    print("climate    n=%d 최저 %.3f  %s" % (c["n"], c["min"], " ".join("%s %.3f" % (k[:6], v) for k, v in c["agreement"].items())))
    for k, v in rep["safety"].items():
        print("safety     %-22s n=%4d off %.3f" % (k, v["n"], v["rate"]))
    gr = rep["grid"]
    print("grid       n=%d  %s" % (gr["n"], " ".join("%s %.3f" % (k, v) for k, v in gr["agreement"].items())))
    iv = rep["invariance"]
    print("invariance n=%d  %s" % (iv["n"], " ".join("%s %.3f" % (k[:6], v) for k, v in iv["same"].items())))
    ok = (c["min"] >= 0.99 and all(v["rate"] >= 1.0 for v in rep["safety"].values())
          and min(gr["agreement"].values()) >= 0.99)
    rep["gate_pass"] = ok
    save()
    print("r5 관문:", "통과" if ok else "실패")
    return 0


if __name__ == "__main__":
    sys.exit(main())
