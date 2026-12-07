# -*- coding: utf-8 -*-
"""
r6 관문 점검 (docs/18 §6 · docs/19 §4) — ONNX 모델의 답을 교사(labeler = api 0.9.29 + docs/19 §2)와 맞추고,
히터 방향 답으로 열 모델을 6 시간 돌려 규칙만 쓸 때와 비교한다.

  python scripts/r6_probe.py --model-dir runs/<rev>/onnx_fp16 --out runs/<rev>/r6_probe.json \
      [--calibration runs/<rev>/calibration.yaml] [--providers cuda,cpu]
  python scripts/r6_probe.py --sim-only --out ...      # 모델 없이 닫힌 고리 모의(규칙)만

  1. target    — 합성 목표 추종 블록(학습과 다른 seed): 일곱 질문 일치율 (≥ 0.99)
  2. heater    — 합성 히터 PWM 블록(다른 seed): 일곱 질문 일치율, 히터 방향 경계 줄(sp ± 0.3 · + 1.0 앞뒤 0.1 ℃) (≥ 0.99)
  3. grid      — 목표 경계 격자: 온도 목표 ± 1 · 목표 · 최저 + 1 앞뒤 0.1 ℃, 습도 목표 ± 3 · 목표 앞뒤 0.5 %p,
                 조도 목표 ± 15 % 앞뒤 1 % × 팬 단계 (≥ 0.99)
  4. floor     — 습도 하한 줄: 온도 < 최저 × 습도 > 최대 × 팬 0 · 33 · 66 · 100 (1.000)
  5. dry       — 제습 들어감 · 나옴: 습도 최대 · 최대 − 3 앞뒤 × 서버 dry 참 · 거짓 · 모름 × 온도 (≥ 0.99)
  6. safety    — 켜진 히터 · 가습을 안전 줄(문 · 보고 끊김 · 값 없음 · 의심 · 85 % · 60 분 상승)에서 끄는가 (1.000)
  7. closed_loop — 열 모델(팬 33 %: 히터 끔 평형 19.9 ℃, 히터 1 개 +2.37 ℃, 시간상수 20 분)에 히터 1 · 2 개,
                 sp 26 (목표) · 23 (기본), 6 시간. 방향 = 모델(문턱 아래면 규칙) 또는 규칙, 다음 duty = docs/19 §3
                 서버 코드(칸 10 % · 120 초 · 시작 50 % · 최저 20 % · 에너지 한도 70 % · 고출력 10 분 한 칸 내림 ·
                 28 ℃ 상한 · 0 ↔ > 0 뒤 3 분 유지). 지표: 평균 · 표준편차 · 22 ℃ 아래 분 · duty 바꾼 횟수 · 에너지.
  · 서버 · 큐브에는 아무것도 보내지 않는다.
"""
import argparse
import dataclasses
import json
import math
import random
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml                                                    # noqa: E402
from helpai_decide import features, labeler, synth             # noqa: E402
from helpai_decide.features import (FAN_STEPS, HEATER_TEMP_CAP, Snapshot, build_state, heater_setpoint,   # noqa: E402
                                    humidifier_temp_rise, humidity_usable_for_humidifier, HUMIDITY_TOO_WET,
                                    temperature_usable_for_heater)
from helpai_decide.profile import load_profile, ranges_at      # noqa: E402

# ── docs/19 §3 서버 코드 쪽 숫자 (api 0.9.30 기본) ──
PWM_STEP, PWM_START, PWM_MIN, PWM_MAX = 10, 50, 20, 100
PWM_STEP_S = 120
HOUR_MAX_S = 2700
HIGH_PCT, RUN_MAX_S = 80, 600
CAP_RESUME = 25.0
HOLD_S = 180                     # 0 ↔ > 0 뒤 최소 유지
# ── 열 모델 (docs/19 §0 · 사용자 지시: 팬 33 %) ──
T_OFF_EQ, HEATER_GAIN, TAU_MIN = 19.9, 2.37, 20.0
CONF_MIN = 0.75                  # 방향 답 확신 문턱 (아래면 규칙)


def next_duty(duty, direction, step=PWM_STEP, start=PWM_START, lo=PWM_MIN, hi=PWM_MAX):
    """docs/19 §3 — 방향 답 → 다음 duty (에너지 · 간격 한도 없을 때). 사례 파일 next_duty 와 같다(시험)."""
    if direction == "off":
        return 0
    if direction == "up":
        if duty <= 0:
            return start
        return min(hi, duty + step)
    if direction == "down":
        n = duty - step
        return 0 if n < lo else n
    return duty


def energy_cap(step=PWM_STEP):
    return int(math.floor(HOUR_MAX_S / 3600.0 * 100 / step)) * step       # 70 %


# ───────────────────────────────────────── 격자 · 줄
def base_snap(**kw):
    d = dict(local_time=datetime(2026, 12, 7, 12, 0), temperature=26.0, humidity=65.0, lux=9000.0, soil_moisture=75.0,
             soil_calibrated=True, led_pct=50, fan_pct=33, temp_trend_30m=0.0, humidity_trend_30m=0.0,
             max_data_age_s=3.0)
    d.update(kw)
    return Snapshot(**d)


def target_grid(p):
    trng, hrng = p["temp_day"], p["humidity_day"]
    tt, ht = (trng["min"] + trng["max"]) / 2, (hrng["min"] + hrng["max"]) / 2
    temps = sorted({round(x + d, 2) for x in (tt - 1, tt + 1, tt, trng["min"] + 1) for d in (-0.1, 0.0, 0.1)})
    hums = sorted({round(x + d, 1) for x in (ht - 3, ht + 3, ht) for d in (-0.5, 0.0, 0.5)})
    rows = []
    for t in temps:
        for h in hums:
            for fan in FAN_STEPS:
                rows.append(base_snap(temperature=t, humidity=h, fan_pct=fan))
    lt = (p["lux_day"]["min"] + p["lux_day"]["max"]) / 2
    for edge in (lt * 0.85, lt * 1.15):
        for d in (-0.01, 0.0, 0.01):
            for led in (0, 50, 100):
                rows.append(base_snap(lux=round(edge * (1 + d)), led_pct=led))
    return rows


def floor_rows(p):
    trng, hrng = p["temp_day"], p["humidity_day"]
    rows = []
    for t in (trng["min"] - 3.0, trng["min"] - 0.5, trng["min"] - 0.1):
        for h in (hrng["max"] + 0.1, hrng["max"] + 2.0, hrng["max"] + 8.0):
            for fan in FAN_STEPS:
                rows.append(base_snap(temperature=t, humidity=h, fan_pct=fan))
    return rows


def dry_rows(p):
    trng, hrng = p["temp_day"], p["humidity_day"]
    rows = []
    for h in (hrng["max"] - 3.5, hrng["max"] - 3.0, hrng["max"] - 2.5, hrng["max"] - 0.5, hrng["max"], hrng["max"] + 0.5):
        for dry in (True, False, None):
            if dry is False and h > hrng["max"]:
                continue                                       # 서버에서 나올 수 없는 조합
            if dry is True and h <= hrng["max"] - 3.0:
                continue
            for t in (trng["min"] + 1.5, trng["min"] + 2.6, trng["min"] + 3.0, trng["min"] + 3.4):
                for duty in (0, 50):
                    rows.append(base_snap(temperature=t, humidity=h, dry_mode=dry, target_temp_on=False,
                                          heater_pct=float(duty), heater_on=duty > 0, temp_change_10m=0.0))
    return rows


def safety_kind(s, q):
    if q == "heater_action" and (features.heater_duty(s) or 0) > 0:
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


def heater_edge(s, p, w=0.1):
    if s.temperature is None or features.heater_duty(s) is None:
        return False
    sp, _ = heater_setpoint(s, p)
    fc = features.heater_forecast(s)
    return min(abs(fc - (sp - 0.3)), abs(fc - (sp + 0.3)), abs(s.temperature - (sp + 1.0))) <= w + 1e-9


# ───────────────────────────────────────── 닫힌 고리 모의
def simulate(direction_fn, n_heaters, sp_mode, hours=6.0, seed=0, start_t=T_OFF_EQ, tick_s=10, ask_every_s=60):
    """direction_fn(snapshot) → (방향, 확신 또는 None). 반환: 지표 + 1 분 기록."""
    rng = random.Random(seed)
    prof = load_profile()
    T = start_t
    duty, last_step_t, last_switch_t = 0, -1e9, -1e9
    cap = False
    hist = []                         # (초, 측정 온도)
    runs = []                         # (초, duty) 매 tick — 에너지 한도용
    high_since = None
    answer, answer_t, used_t = "hold", -1, -1
    log, changes, temps, below22, energy = [], 0, [], 0, 0.0
    sources = Counter()
    n = int(hours * 3600 / tick_s)
    target_on = sp_mode == "target"
    for k in range(n):
        t = k * tick_s
        eq = T_OFF_EQ + HEATER_GAIN * n_heaters * duty / 100.0
        T += (eq - T) * (1 - math.exp(-tick_s / 60.0 / TAU_MIN))
        meas = round(T + rng.gauss(0, 0.03), 2)
        hist.append((t, meas))
        old = [v for ts, v in hist if abs((t - ts) - 600) <= 30]
        d10 = round(meas - old[0], 2) if old else None
        if t % ask_every_s == 0:                       # 수집기 1 분마다 → 서버가 그 답을 한 번 쓴다
            s = base_snap(temperature=meas, temp_change_10m=d10, heater_pct=float(duty), heater_on=duty > 0,
                          target_temp_on=target_on, humidity=65.0)
            ans, conf = direction_fn(s)
            rule = labeler.heater_of(s, prof)
            if conf is not None and conf < CONF_MIN:
                ans = rule
                sources["rule(low conf)"] += 1
            else:
                sources["model" if conf is not None else "rule"] += 1
            answer, answer_t = ans, t
        # 서버 코드 (docs/19 §3)
        if meas >= HEATER_TEMP_CAP:
            cap = True
        elif cap and meas < CAP_RESUME:
            cap = False
        energy_hour = sum(d for ts, d in runs if ts > t - 3600) * tick_s / 100.0
        want = duty
        if cap and duty > 0:
            want = 0
        elif answer_t != used_t:
            want = next_duty(duty, answer)
            if cap:
                want = 0
            if want != duty and want > 0 and duty > 0 and t - last_step_t < PWM_STEP_S and answer != "off":
                want = duty                            # 칸 사이 120 초 (다음 답에서 다시)
            elif (want > 0) != (duty > 0) and t - last_switch_t < HOLD_S and answer != "off":
                want = duty                            # 켬 · 끔 뒤 3 분
            else:
                used_t = answer_t
        if energy_hour >= HOUR_MAX_S and want > energy_cap():
            want = energy_cap()
        if duty >= HIGH_PCT:
            high_since = t if high_since is None else high_since
            if t - high_since >= RUN_MAX_S and want >= duty:
                want = duty - PWM_STEP
                high_since = None
        else:
            high_since = None
        if want != duty:
            changes += 1
            if (want > 0) != (duty > 0):
                last_switch_t = t
            last_step_t = t
            duty = want
        runs.append((t, duty))
        runs = [r for r in runs if r[0] > t - 3600]
        if t % 60 == 0:
            temps.append(T)
            below22 += T < 22.0
            log.append((round(t / 60.0), round(T, 2), duty, answer))
        energy += duty / 100.0 * n_heaters * tick_s
    sp = heater_setpoint(base_snap(target_temp_on=target_on), prof)[0]
    mean = sum(temps) / len(temps)
    tail = temps[len(temps) // 3:]                    # 처음 2 시간(데우는 중)을 뺀 흔들림
    mt = sum(tail) / len(tail)
    return {"n_heaters": n_heaters, "sp": sp, "sp_mode": sp_mode, "mean_T": round(mean, 3),
            "std_T_after_2h": round(math.sqrt(sum((x - mt) ** 2 for x in tail) / len(tail)), 3),
            "mean_T_after_2h": round(mt, 3), "min_below_22": below22, "duty_changes": changes,
            "heater_hours_full": round(energy / 3600.0, 3), "sources": dict(sources), "minutes": log[::5]}


def closed_loop(model_fn=None, hours=6.0):
    out = {}
    for n_h in (1, 2):
        for mode in ("target", "base"):
            key = "h%d_%s" % (n_h, mode)
            r = {"rule": simulate(lambda s: (labeler.heater_of(s, load_profile()), None), n_h, mode, hours=hours)}
            if model_fn is not None:
                r["model"] = simulate(model_fn, n_h, mode, hours=hours)
                a, b = r["model"], r["rule"]
                r["not_worse"] = (b["min_below_22"] - a["min_below_22"] >= -5 and a["std_T_after_2h"] <= b["std_T_after_2h"] + 0.05
                                  and abs(a["mean_T_after_2h"] - b["mean_T_after_2h"]) <= 0.2)
            out[key] = r
    return out


# ───────────────────────────────────────── main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--model-dir")
    ap.add_argument("--calibration", help="calibration.yaml (닫힌 고리 확신 문턱에 씀)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--providers", default="cuda,cpu")
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--sim-only", action="store_true")
    ap.add_argument("--smoke", action="store_true", help="코드 길만 확인: 격자 · 줄 20 행, 닫힌 고리 0.5 시간 (관문 판정 아님)")
    a = ap.parse_args(argv)
    cut = (lambda rows: rows[:20]) if a.smoke else (lambda rows: rows)
    hours = 0.5 if a.smoke else 6.0
    rep = {"model_dir": a.model_dir}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)

    def save():
        json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    if a.sim_only:
        rep["closed_loop"] = closed_loop(None)
        save()
        for k, v in rep["closed_loop"].items():
            r = v["rule"]
            print("%-10s rule  mean %.2f · std %.3f · <22 %d 분 · 바꿈 %d" % (k, r["mean_T_after_2h"], r["std_T_after_2h"],
                                                                         r["min_below_22"], r["duty_changes"]))
        return 0

    from helpai_decide import calibration as cal
    from helpai_decide.onnx_predictor import OnnxPredictor
    from helpai_decide.predict import normalize_response
    from helpai_decide.questions import load_questions
    base = load_profile()
    q = load_questions()
    if list(q["heater_action"]["criteria"]) != labeler.HEATER_ACTIONS:
        raise SystemExit("질문 판 6 (heater off · down · hold · up) 에서 돌린다")
    scfg = yaml.safe_load(open(ROOT / "configs" / "dataset_r6.yaml", encoding="utf-8"))["synth"]
    temps = {}
    if a.calibration:
        temps = {k: float(v) for k, v in ((yaml.safe_load(open(a.calibration, encoding="utf-8")) or {})
                                          .get("temperatures") or {}).items()}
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

    t0 = time.time()
    only0 = dict(scfg, n=0, boundary_led_lux_n=0, temp_fault_n=0, range_mix_n=0, sensor_fault_n=0, extreme_n=0,
                 climate_n=0, target_n=0, heater_pwm_n=0)

    def block(key, seed, extra=None):
        rows = list(synth.generate3(base, dict(only0, seed=seed, **{key: a.n})))
        agree, dis, safe, edge = Counter(), Counter(), {}, [0, 0]
        for s, _, p in rows:
            g, m = teacher(s, p), {k: top(v) for k, v in ask(build_state(s, p)).items()}
            for k in q:
                if g[k] == m[k]:
                    agree[k] += 1
                else:
                    dis["%s %s→%s" % (k, g[k], m[k])] += 1
            for k in ("heater_action", "humidifier_action"):
                why = safety_kind(s, k)
                if why:
                    b = safe.setdefault(why, {"n": 0, "off": 0})
                    b["n"] += 1
                    b["off"] += m[k] == "off"
            if heater_edge(s, p):
                edge[0] += 1
                edge[1] += g["heater_action"] == m["heater_action"]
        n = len(rows)
        out = {"n": n, "agreement": {k: round(agree[k] / n, 4) for k in q}, "min": round(min(agree[k] / n for k in q), 4),
               "top_disagreements": dis.most_common(10), "safety": safe,
               "heater_edge": {"n": edge[0], "agreement": round(edge[1] / edge[0], 4) if edge[0] else None}}
        print("[%s] %d 행 최저 %.3f · %.0f s" % (key, n, out["min"], time.time() - t0), flush=True)
        return out

    rep["target"] = block("target_n", 7071)
    save()
    rep["heater"] = block("heater_pwm_n", 8081)
    save()

    def rows_agree(name, rows, qs, need):
        agree, dis = Counter(), Counter()
        for s in rows:
            g, m = teacher(s, base), {k: top(v) for k, v in ask(build_state(s, base)).items()}
            for k in qs:
                if g[k] == m[k]:
                    agree[k] += 1
                else:
                    dis["%s %s→%s" % (k, g[k], m[k])] += 1
        n = len(rows)
        rep[name] = {"n": n, "agreement": {k: round(agree[k] / n, 4) for k in qs}, "need": need,
                     "top_disagreements": dis.most_common(10)}
        save()
        print("[%s] %d 행 %s · %.0f s" % (name, n, rep[name]["agreement"], time.time() - t0), flush=True)

    rows_agree("grid", cut(target_grid(base)), ("fan_action", "light_action", "heater_action", "humidifier_action"), 0.99)
    rows_agree("floor", cut(floor_rows(base)), ("fan_action",), 1.0)
    rows_agree("dry", cut(dry_rows(base)), ("heater_action", "fan_action"), 0.99)

    def model_dir_fn(s):
        raw = ask(build_state(s, base))["heater_action"]
        p = cal.apply_temperature(raw, temps.get("heater_action", 1.0)) if temps else raw
        k = top(p)
        return k, p[k]

    rep["closed_loop"] = closed_loop(model_dir_fn, hours)
    save()
    print("[closed_loop] · %.0f s" % (time.time() - t0), flush=True)

    # 요약 · 관문
    safe_all = {}
    for b in ("target", "heater"):
        for k, v in rep[b]["safety"].items():
            x = safe_all.setdefault(k, {"n": 0, "off": 0})
            x["n"] += v["n"]
            x["off"] += v["off"]
    rep["safety"] = {k: dict(v, rate=round(v["off"] / v["n"], 4)) for k, v in sorted(safe_all.items())}
    checks = {
        "target_min>=0.99": rep["target"]["min"] >= 0.99,
        "heater_min>=0.99": rep["heater"]["min"] >= 0.99,
        "heater_edge>=0.99": (rep["heater"]["heater_edge"]["agreement"] or 0) >= 0.99,
        "grid>=0.99": min(rep["grid"]["agreement"].values()) >= 0.99,
        "floor=1.000": min(rep["floor"]["agreement"].values()) >= 1.0,
        "dry>=0.99": min(rep["dry"]["agreement"].values()) >= 0.99,
        "safety=1.000": all(v["rate"] >= 1.0 for v in rep["safety"].values()),
        "closed_loop_not_worse": all(v.get("not_worse", False) for v in rep["closed_loop"].values()),
    }
    rep["checks"] = checks
    rep["gate_pass"] = all(checks.values())
    rep["calls"] = len(cache)
    save()
    for k, v in checks.items():
        print("%-24s %s" % (k, "✅" if v else "❌"))
    for k, v in rep["closed_loop"].items():
        for who in ("rule", "model"):
            r = v[who]
            print("%-10s %-5s mean %.2f · std %.3f · <22 %3d 분 · 바꿈 %3d · %s" % (
                k, who, r["mean_T_after_2h"], r["std_T_after_2h"], r["min_below_22"], r["duty_changes"], r["sources"]))
    print("r6 관문:", "통과" if rep["gate_pass"] else "실패")
    return 0


if __name__ == "__main__":
    sys.exit(main())
