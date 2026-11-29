# -*- coding: utf-8 -*-
"""
고장 주입 평가 (r3 부터, docs/07 C3) — 실데이터 1 분 CSV 에 고장을 넣고 **정답 = 넣은 고장**으로
autoctl · 확장 규칙(labeler) · 모델(ONNX, 선택)이 data_suspect 를 얼마나·얼마나 빨리 켜는지 잰다.

  python scripts/fault_eval.py --out runs/<rev>/fault [--model-dir runs/<rev>/onnx_fp16 --providers cuda,cpu] \
      [--period B=data/raw/period_B_20261103_1119.csv:2026-11-04:2026-11-19 ...]

  · 날마다 6 시각(02:00·05:30·09:00·12:30·16:00·19:30 KST)에 고장 8 종을 하나씩 넣는다(고장 사이는 서로 안 섞임).
  · 탐지(규칙·autoctl) = 고장 구간 안의 어느 분에서 '고장 없는 같은 분'에 없던 이유가 새로 생김.
    탐지(모델) = 고장 없는 같은 분은 false 인데 고장을 넣은 분은 true — 모델은 이유를 말하지 않으니 고장 없는 분이
    이미 true(예: B 의 토양 누락)면 셀 수 없다. 구간 전체가 그랬던 고장은 'model_masked' 로 따로 센다.
  · 창(고장 130 분 전 ~ 끝)만 재생한다 — 오늘 급수 횟수·토양 보정은 창 밖을 모르지만 고장 있음·없음이 같은 조건이다.
  · autoctl = autoctl 이 스스로 내는 '센서 점검 필요'(보고 끊김·온습도·조도·토양 값 없음)만. 확장 규칙 = labeler data_suspect.
  · 고장 없는 실데이터: 규칙 true 분·새 이유(v4) 분·모델↔규칙 불일치. 팬: 순간 튐·틀어짐 중 '올림'이 새로 나온 분.
  · 서버·큐브에는 아무것도 보내지 않는다. 모델을 쓰면 onnxruntime(-gpu) venv 에서 돌린다.
"""
import argparse
import bisect
import json
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml                                                    # noqa: E402
from helpai_decide import labeler                              # noqa: E402
from helpai_decide.features import build_state                 # noqa: E402
from helpai_decide.profile import load_profile                 # noqa: E402
from helpai_decide.questions import load_questions             # noqa: E402
from helpai_decide.replay import read_wide_csv, replay         # noqa: E402

KST = timezone(timedelta(hours=9))
ONSETS_KST = ["02:00", "05:30", "09:00", "12:30", "16:00", "19:30"]
DEFAULT_PERIODS = ["B=data/raw/period_B_20261103_1119.csv:2026-11-04:2026-11-19",
                   "C=data/raw/period_C_20261123_1129.csv:2026-11-24:2026-11-29"]
AUTOCTL_REASONS = {"stale", "missing_temp_humidity", "missing_lux", "soil_sensor"}
NEW_REASONS = ("temp_spike", "temp_humidity_mismatch", "temp_no_response")
LEAD_MIN = 130                    # 고장 앞 이력 (temp_context 121 분 + 여유; replay 는 창 첫 30 분을 건너뛴다)
# (이름, 지속 분, 설명, 이 고장을 잡아야 할 이유 — 보고용)
FAULTS = [
    ("stuck_sht45", 90, "온습도 센서(SHT45) 멈춤 — 온도·습도가 시작 값에 고정", "stuck_temperature"),
    ("stuck_temp_only", 90, "온도만 고정, 습도는 정상", "temp_no_response"),
    ("dropout", 10, "보고 끊김 — 모든 값이 10 분 동안 안 옴", "stale"),
    ("missing_th", 20, "온습도 값만 20 분 누락", "missing_temp_humidity"),
    ("lux_fail", 60, "조도계 고장 — LED 100 % 인데 조도 0", "led_high_lux_low"),
    ("soil_err", 60, "토양 센서(ADS1115) 오류 플래그", "soil_sensor"),
    ("spike", 3, "온도 순간 튐 +8 °C (3 분)", "temp_spike"),
    ("drift", 120, "온도 서서히 틀어짐 +0.05 °C/분 (2 시간 +6 °C)", "temp_humidity_mismatch"),
]


def inject(window, kind, onset, dur, col):
    """window: [(utc, {열: 값})] → 고장을 넣은 새 목록 (onset ≤ t < onset + dur 인 분만 바꾼다)."""
    T, H, LUX, LED, OK = col["temperature"], col["humidity"], col["lux"], col["light"], col["ok"]
    end = onset + timedelta(minutes=dur)
    out, frozen = [], None
    for t, v in window:
        if onset <= t < end:
            v = dict(v)
            k = int((t - onset).total_seconds() // 60)
            if kind in ("stuck_sht45", "stuck_temp_only"):
                if frozen is None:
                    frozen = (v.get(T), v.get(H))
                v[T] = frozen[0]
                if kind == "stuck_sht45":
                    v[H] = frozen[1]
            elif kind == "dropout":
                v = {c: None for c in v}
            elif kind == "missing_th":
                v[T] = v[H] = None
            elif kind == "lux_fail":
                v[LED], v[LUX] = 100.0, 0.0
            elif kind == "soil_err" and OK:
                v[OK] = 0.0
            elif kind == "spike" and v.get(T) is not None:
                v[T] = v[T] + 8.0
            elif kind == "drift" and v.get(T) is not None:
                v[T] = v[T] + 0.05 * (k + 1)
        out.append((t, v))
    return out


def stats(firsts):
    det = sorted(x for x in firsts if x is not None)
    return {"detected": len(det), "episodes": len(firsts), "rate": round(len(det) / len(firsts), 3) if firsts else None,
            "delay_min": None if not det else {"min": det[0], "median": det[len(det) // 2], "max": det[-1]}}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--model-dir")
    ap.add_argument("--providers", default="cuda,cpu")
    ap.add_argument("--period", action="append", help="NAME=csv:YYYY-MM-DD:YYYY-MM-DD (KST, 양 끝 포함). 기본 B·C")
    ap.add_argument("--baseline-subsample", type=int, default=5, help="고장 없는 실데이터는 몇 분마다 볼지 (모델 호출 줄이기)")
    ap.add_argument("--zone-config", default=str(ROOT / "configs" / "replay.yaml"))
    a = ap.parse_args(argv)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    profile = load_profile(str(ROOT / "profiles" / "crops.json"), "rose")
    questions = load_questions(str(ROOT / "configs" / "questions.yaml"))
    zone = yaml.safe_load(open(a.zone_config, encoding="utf-8"))["zone"]
    first = lambda m: m[0] if isinstance(m, list) else (m["from"] if isinstance(m, dict) else m)   # noqa: E731
    col = {k: first(zone["sensors"][k]) for k in ("temperature", "humidity", "lux")}
    col.update(light=first(zone["actuators"]["light"]), ok=zone.get("soil_sensor_ok"))

    pred, cache = None, {}
    if a.model_dir:
        from helpai_decide.onnx_predictor import OnnxPredictor
        from helpai_decide.predict import normalize_response
        pred = OnnxPredictor(a.model_dir, providers=tuple(x.strip() for x in a.providers.split(",")))
        print("모델 %s · 실행 제공자 %s" % (a.model_dir, ", ".join(pred.providers)), flush=True)

    def judge(snap):
        reasons = labeler.suspect_reasons(snap, profile)
        g = labeler.label(snap, profile, questions)
        r = {"autoctl": bool(set(reasons) & AUTOCTL_REASONS), "rset": set(reasons),
             "rule": labeler.argmax(g["data_suspect"]["probabilities"]) == "true",
             "rule_fan": labeler.argmax(g["fan_action"]["probabilities"]), "reasons": reasons}
        if pred is not None:
            st = build_state(snap, profile)
            key = json.dumps(st, sort_keys=True)
            if key not in cache:
                cache[key] = normalize_response(questions, pred.ask(st, questions))
            ans = cache[key]
            r["model"] = labeler.argmax(ans["data_suspect"]) == "true"
            r["model_fan"] = labeler.argmax(ans["fan_action"])
        return r

    dets = ["autoctl", "rule"] + (["model"] if pred is not None else [])
    report = {"model_dir": a.model_dir, "onsets_kst": ONSETS_KST, "periods": {}, "faults": {}}
    episodes = {k: {d: [] for d in dets} for k, *_ in FAULTS}
    masked = Counter()
    fan_up = {k: Counter() for k in ("spike", "drift")}
    t0 = time.time()

    for spec in a.period or DEFAULT_PERIODS:
        name, rest = spec.split("=", 1)
        path, d0, d1 = rest.rsplit(":", 2)
        rows = list(read_wide_csv(path))
        times = [t for t, _ in rows]

        # ── 고장 없는 실데이터
        base = Counter()
        reasons = Counter()
        n = 0
        for k, (snap, info) in enumerate(replay(iter(rows), zone)):
            if k % a.baseline_subsample or not (d0 <= info["local_date"] <= d1):
                continue
            j = judge(snap)
            n += 1
            base["rule_true"] += j["rule"]
            base["autoctl_true"] += j["autoctl"]
            reasons.update(x for x in j["reasons"] if x in NEW_REASONS)
            if pred is not None:
                base["model_true"] += j["model"]
                base["model_true_rule_false"] += j["model"] and not j["rule"]
                base["model_false_rule_true"] += j["rule"] and not j["model"]
        report["periods"][name] = {"csv": path, "dates": [d0, d1], "baseline_rows": n,
                                   "baseline_subsample_min": a.baseline_subsample, "baseline": dict(base),
                                   "baseline_new_reason_rows": dict(reasons)}
        print("[%s] 고장 없음 %d 행: %s · 새 이유 %s (%.0f s)" % (name, n, dict(base), dict(reasons), time.time() - t0),
              flush=True)

        # ── 고장 주입
        days = sorted({t.astimezone(KST).date().isoformat() for t in times if d0 <= t.astimezone(KST).date().isoformat() <= d1})
        for kind, dur, _, _ in FAULTS:
            for day in days:
                y, mo, dd = map(int, day.split("-"))
                for hm in ONSETS_KST:
                    h, mi = map(int, hm.split(":"))
                    onset = datetime(y, mo, dd, h, mi, tzinfo=KST).astimezone(timezone.utc)
                    i0 = bisect.bisect_left(times, onset - timedelta(minutes=LEAD_MIN))
                    i1 = bisect.bisect_left(times, onset + timedelta(minutes=dur))
                    if i1 >= len(times) or times[i1 - 1] < onset:
                        continue
                    window = rows[i0:i1]
                    if not any(t == onset and v.get(col["temperature"]) is not None for t, v in window):
                        continue                               # 시작 분에 온도가 없으면 넣지 않는다
                    clean = {datetime.fromisoformat(i["utc"]): s for s, i in replay(iter(window), zone)}
                    hit = {d: None for d in dets}
                    already = True                             # 모델: 고장 구간 내내 고장 없는 분도 true 였나
                    for s, info in replay(iter(inject(window, kind, onset, dur, col)), zone):
                        t = datetime.fromisoformat(info["utc"])
                        if t < onset:
                            continue
                        jf, jc = judge(s), judge(clean[t]) if t in clean else None
                        m = (t - onset).total_seconds() / 60.0
                        crs = jc["rset"] if jc is not None else set()
                        new = jf["rset"] - crs
                        if hit["rule"] is None and jf["rule"] and new:
                            hit["rule"] = m
                        if hit["autoctl"] is None and new & AUTOCTL_REASONS:
                            hit["autoctl"] = m
                        if pred is not None:
                            c_true = jc is not None and jc["model"]
                            already = already and c_true
                            if hit["model"] is None and jf["model"] and not c_true:
                                hit["model"] = m
                        if kind in fan_up and jc is not None:
                            fan_up[kind]["rule"] += jf["rule_fan"] == "up" and jc["rule_fan"] != "up"
                            if pred is not None:
                                fan_up[kind]["model"] += jf["model_fan"] == "up" and jc["model_fan"] != "up"
                        if all(hit[d] is not None for d in dets) and kind not in fan_up:
                            break
                    masked[kind] += pred is not None and already and hit["model"] is None
                    for d in dets:
                        episodes[kind][d].append(hit[d])
            print("  %-16s %s (%.0f s)" % (kind, "  ".join("%s %d/%d" % (d, sum(x is not None for x in episodes[kind][d]),
                                                                         len(episodes[kind][d])) for d in dets),
                                         time.time() - t0), flush=True)

    for kind, dur, desc, reason in FAULTS:
        report["faults"][kind] = {"desc": desc, "duration_min": dur, "expected_reason": reason,
                                  "model_masked_episodes": masked[kind],
                                  "detect": {d: stats(episodes[kind][d]) for d in dets},
                                  "fan_up_new_min": dict(fan_up[kind]) if kind in fan_up else None}
    report["model_calls"] = len(cache)
    report["elapsed_s"] = round(time.time() - t0, 1)
    (out / "fault_eval.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n%-16s %s" % ("고장", "  ".join("%-22s" % d for d in dets)))
    for kind, *_ in FAULTS:
        cells = []
        for d in dets:
            s = report["faults"][kind]["detect"][d]
            cells.append("%-22s" % ("%d/%d 중앙 %s분" % (s["detected"], s["episodes"],
                                                          "-" if not s["delay_min"] else "%g" % s["delay_min"]["median"])))
        print("%-16s %s" % (kind, "  ".join(cells)))
    print("저장 %s (%.0f s)" % (out / "fault_eval.json", time.time() - t0))


if __name__ == "__main__":
    main()
