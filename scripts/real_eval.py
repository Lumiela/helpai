# -*- coding: utf-8 -*-
"""
실데이터 구간 평가 — export-influx 로 받은 1 분 CSV 를 재생(5 분 간격)해 상태 문장·교사 정답을 만들고,
ONNX 모델(FP16·GPU 등) 답과 질문별로 맞춰 본다. 합성 test 와 따로 보고하려고 만들었다 (docs/06 §5-4).

  python scripts/real_eval.py --model-dir runs/<rev>/onnx_fp16_ort --out reports/<rev>/real \
      --period C=data/raw/period_C_20261123_1129.csv:2026-11-24:2026-11-29 \
      --period B=data/raw/period_B_20261103_1119.csv:2026-11-04:2026-11-19

  · CSV 는 보정 상태를 이어 받도록 평가 첫날보다 하루 앞부터 받는다. 그 앞날은 행을 만들지 않는다.
  · 결과: <out>/<NAME>.jsonl (행마다 정답·답·확신·이상 이유) + <out>/real_eval.json (구간별 요약). 서버·큐브에는 아무것도 보내지 않는다.
  · 학습 venv 가 아니라 onnxruntime(-gpu) 가 있는 venv 에서 돌린다(helpai-decision 폴더에서).
"""
import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml                                                    # noqa: E402
from helpai_decide import labeler                              # noqa: E402
from helpai_decide.features import build_state                 # noqa: E402
from helpai_decide.onnx_predictor import OnnxPredictor         # noqa: E402
from helpai_decide.predict import normalize_response           # noqa: E402
from helpai_decide.profile import load_profile                 # noqa: E402
from helpai_decide.questions import load_questions             # noqa: E402
from helpai_decide.replay import read_wide_csv, replay         # noqa: E402


def top(p):
    return max(p, key=p.get)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--providers", default="cuda,cpu")
    ap.add_argument("--period", action="append", required=True, help="NAME=csv:YYYY-MM-DD:YYYY-MM-DD (KST, 양 끝 포함)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--subsample-min", type=int, default=5)
    ap.add_argument("--zone-config", default=str(ROOT / "configs" / "replay.yaml"))
    a = ap.parse_args(argv)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    profile = load_profile(str(ROOT / "profiles" / "crops.json"), "rose")
    questions = load_questions(str(ROOT / "configs" / "questions.yaml"))
    zone = yaml.safe_load(open(a.zone_config, encoding="utf-8"))["zone"]
    pred = OnnxPredictor(a.model_dir, providers=tuple(x.strip() for x in a.providers.split(",")))
    print("모델 %s · 실행 제공자 %s" % (a.model_dir, ", ".join(pred.providers)), flush=True)
    cache = {}
    report = {"model_dir": a.model_dir, "subsample_min": a.subsample_min, "periods": {}}

    for spec in a.period:
        name, rest = spec.split("=", 1)
        path, d0, d1 = rest.rsplit(":", 2)
        t0 = time.time()
        recs = []
        for k, (snap, info) in enumerate(replay(read_wide_csv(path), zone)):
            if k % a.subsample_min or not (d0 <= info["local_date"] <= d1):
                continue
            st = build_state(snap, profile)
            key = json.dumps(st, sort_keys=True)
            if key not in cache:
                cache[key] = normalize_response(questions, pred.ask(st, questions))
            ans = cache[key]
            gold = {q: top(g["probabilities"]) for q, g in labeler.label(snap, profile, questions).items()}
            recs.append({"local": snap.local_time.isoformat(timespec="minutes"), "date": info["local_date"],
                         "gold": gold, "pred": {q: top(p) for q, p in ans.items()},
                         "conf": {q: round(max(p.values()), 4) for q, p in ans.items()},
                         "reasons": labeler.suspect_reasons(snap, profile)})
        with open(out / (name + ".jsonl"), "w", encoding="utf-8", newline="\n") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

        n = len(recs)
        qs = list(questions)
        s = {"csv": path, "dates": [d0, d1], "rows": n,
             "agreement": {q: round(sum(r["gold"][q] == r["pred"][q] for r in recs) / n, 4) for q in qs},
             "low_conf_lt_0_9": {q: sum(r["conf"][q] < 0.9 for r in recs) for q in qs},
             "gold_dist": {q: dict(Counter(r["gold"][q] for r in recs).most_common()) for q in qs},
             "suspect_reasons": dict(Counter(x for r in recs for x in r["reasons"]).most_common()),
             "disagreements": Counter("%s %s→%s" % (q, r["gold"][q], r["pred"][q])
                                      for r in recs for q in qs if r["gold"][q] != r["pred"][q]).most_common(10)}
        per = defaultdict(lambda: [0, 0])
        for r in recs:
            per[r["date"]][0] += 1
            per[r["date"]][1] += r["gold"]["data_suspect"] != r["pred"]["data_suspect"]
        s["data_suspect_miss_by_day"] = {d: v[1] for d, v in sorted(per.items()) if v[1]}
        report["periods"][name] = s
        print("\n[%s] %d 행 (%s ~ %s, %.0f s)" % (name, n, d0, d1, time.time() - t0))
        print("  규칙↔모델 일치: " + "  ".join("%s %.4f" % (q, v) for q, v in s["agreement"].items()))
        print("  확신 < 0.9: %s" % s["low_conf_lt_0_9"])
        print("  data_suspect 정답 %s · 이유 %s" % (s["gold_dist"]["data_suspect"], s["suspect_reasons"]))
        if s["disagreements"]:
            print("  불일치 상위: %s" % s["disagreements"])
    report["model_calls"] = len(cache)
    (out / "real_eval.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n저장 %s" % (out / "real_eval.json"))


if __name__ == "__main__":
    main()
