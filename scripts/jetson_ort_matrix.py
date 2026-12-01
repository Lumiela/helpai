# -*- coding: utf-8 -*-
"""젯슨에서 onnxruntime 조합을 한 번에 재기 (docs/08 §4 단계 2 · scripts/jetson_optimize.sh 가 부른다). Python 3.8 문법만.

  python scripts/jetson_ort_matrix.py --model-dir /data/laya/models/2026-11-30_r3-op17 \
         --check-dir ~/laya-check --n 30 --combos cuda:off,cuda:basic,cuda:extended,cuda:all,tensorrt:off \
         --trt-cache /data/laya/trt_cache/opt-matrix --out ~/laya-check/ort_matrix.json

조합(실행 제공자:최적화 단계)마다 **따로 된 프로세스**로 돌린다 — 세그폴트가 나도 그 칸만 'crash(-11)' 로 남고 다음 칸을 잰다.
답은 실측 꾸러미의 집 PC 예측(ref_pc_fp16.jsonl)과 최상위 답을 비교한다. 운영(laya-edge·current)은 건드리지 않는다.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CHILD = r'''
import json, sys, time
sys.path.insert(0, sys.argv[1])
import onnxruntime as _ort
from helpai_decide import onnx_predictor as op
session_cls = getattr(_ort.InferenceSession, "__module__", "?")
model_dir, rows_path, n, provs, level, trt_cache = sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5].split(","), sys.argv[6], sys.argv[7] or None
t = time.time()
p = op.OnnxPredictor(model_dir, providers=provs, trt_cache=trt_cache, graph_opt=level)
load_s = time.time() - t
rows = [json.loads(l) for l in open(rows_path, encoding="utf-8") if l.strip()][:n]
lat, tops = [], []
for r in rows:
    t = time.time()
    out = p.ask(r["state"], r["questions"])
    lat.append((time.time() - t) * 1000)
    tops.append({q: a.get("choice", a.get("noul", a.get("score"))) for q, a in out["answers"].items()})
warm = sorted(lat[1:] or lat)
pct = lambda q: warm[min(len(warm) - 1, int(len(warm) * q))]
print("RESULT " + json.dumps({"load_s": round(load_s, 2), "first_ms": round(lat[0], 1), "p50_ms": round(pct(0.5), 1),
                              "p95_ms": round(pct(0.95), 1), "max_ms": round(warm[-1], 1),
                              "providers_used": p.providers, "graph_opt": p.graph_opt, "session_cls": session_cls, "tops": tops}))
'''


def read_ref(check_dir, n):
    """test200.meta 의 id 순서대로 집 PC 예측의 최상위 답 (choice 질문은 라벨, noul 질문은 'true'/'false' 중 큰 쪽)."""
    meta = [json.loads(l) for l in open(os.path.join(check_dir, "test200.meta.jsonl"), encoding="utf-8") if l.strip()][:n]
    ref = {}
    for l in open(os.path.join(check_dir, "ref_pc_fp16.jsonl"), encoding="utf-8"):
        if l.strip():
            r = json.loads(l)
            ref[r["id"]] = {q: max(d, key=d.get) for q, d in r["pred"].items()}
    return [ref.get(m["id"]) for m in meta]


def same(top, ref):
    """모델 답(choice 라벨 또는 noul 확률)과 집 PC 최상위 답이 같은 질문 수."""
    k = 0
    for q, v in top.items():
        r = ref.get(q) if ref else None
        if r is None:
            continue
        if isinstance(v, (int, float)) and r in ("true", "false"):
            v = "true" if v >= 0.5 else "false"
        k += (v == r)
    return k, len(top)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--check-dir", default=os.path.expanduser("~/laya-check"), help="실측 꾸러미 (test200.jsonl · ref_pc_fp16.jsonl)")
    ap.add_argument("--n", type=int, default=30, help="잴 행 수 (첫 호출은 지연 계산에서 뺀다)")
    ap.add_argument("--combos", default="cuda:off,cuda:basic,cuda:extended,cuda:all,tensorrt:off",
                    help="실행제공자:최적화단계 를 쉼표로 (cuda · tensorrt · cpu / off · basic · extended · all)")
    ap.add_argument("--trt-cache", default="", help="TensorRT 엔진 캐시 폴더 (처음 한 번 20~60 분)")
    ap.add_argument("--timeout", type=int, default=5400, help="조합 하나 제한 시간(초)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    import onnxruntime as ort
    chains = {"cuda": "cuda,cpu", "tensorrt": "tensorrt,cuda,cpu", "cpu": "cpu"}
    rows = os.path.join(a.check_dir, "test200.jsonl")
    ref = read_ref(a.check_dir, a.n)
    res = {"onnxruntime": ort.__version__, "model_dir": a.model_dir, "n": a.n, "measured_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
           "runs": []}
    print("onnxruntime %s · %s · 행 %d" % (ort.__version__, a.model_dir, a.n))
    print("%-9s %-9s %-11s %8s %8s %8s %9s  %s" % ("제공자", "최적화", "결과", "p50 ms", "p95 ms", "첫 ms", "적재 s", "집 PC 일치"))
    for combo in a.combos.split(","):
        prov, lv = combo.split(":")
        t = time.time()
        try:
            cp = subprocess.run([sys.executable, "-c", CHILD, str(ROOT), a.model_dir, rows, str(a.n), chains[prov], lv, a.trt_cache],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=a.timeout)
            rc, out, err = cp.returncode, cp.stdout.decode("utf-8", "replace"), cp.stderr.decode("utf-8", "replace")
        except subprocess.TimeoutExpired:
            rc, out, err = "timeout", "", ""
        row = {"provider": prov, "level": lv, "rc": rc, "wall_s": round(time.time() - t, 1)}
        line = [l for l in out.splitlines() if l.startswith("RESULT ")]
        if rc == 0 and line:
            r = json.loads(line[-1][7:])
            tops = r.pop("tops")
            k = tot = 0
            for top, rf in zip(tops, ref):
                x, y = same(top, rf)
                k, tot = k + x, tot + y
            want = {"cuda": "CUDAExecutionProvider", "tensorrt": "TensorrtExecutionProvider"}.get(prov)
            st = "ok" if (not want or want in r.get("providers_used", [])) else "fallback"   # 요청한 제공자를 못 쓰고 다음 것으로 돈 경우
            if not str(r.get("session_cls", "")).startswith("onnxruntime"):
                st = "overridden"   # sitecustomize 같은 것이 InferenceSession 을 감싸 최적화 단계를 덮어쓴 경우 — 이 칸의 단계는 믿을 수 없다
            row.update(r, status=st, agree=round(k / tot, 4) if tot else None, agree_n="%d/%d" % (k, tot))
        else:
            row["status"] = ("crash(%s)" % rc) if isinstance(rc, int) and rc < 0 else ("timeout" if rc == "timeout" else "error(%s)" % rc)
            row["stderr_tail"] = [l[-200:] for l in err.strip().splitlines()[-3:]] if err.strip() else []
        res["runs"].append(row)
        if row["status"] in ("ok", "fallback", "overridden"):
            print("%-9s %-9s %-11s %8s %8s %8s %9s  %s" % (prov, lv, row["status"], row["p50_ms"], row["p95_ms"], row["first_ms"], row["load_s"], row["agree_n"]))
        else:
            print("%-9s %-9s %-11s  %s" % (prov, lv, row["status"], " / ".join(row.get("stderr_tail", []))[-180:]))
        if a.out:     # 조합마다 바로 저장 — 중간에 멈춰도 그때까지 결과가 남는다
            Path(os.path.expanduser(a.out)).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.out:
        print("저장 " + a.out)


if __name__ == "__main__":
    main()
