# -*- coding: utf-8 -*-
"""
젯슨 GPU 실측에 가져갈 작은 꾸러미 만들기 (집 PC) — manual/05 §1.

  python scripts/jetson_check_kit.py --rev 2026-11-30_r3 --data data/dataset_r3 --n 200
  → bundles/2026-11-30_r3_jetson_check/ 와 .tar
  ★ --data 는 그 회차가 학습한 데이터셋 (r1 data/dataset · r2 data/dataset_r2 · r3 data/dataset_r3)
     test200.jsonl · test200.meta.jsonl   test 앞 N 행 (합성 데이터 — 토큰·키 없음)
     ref_pc_fp16.jsonl · ref_pc_fp32.jsonl 집 PC GPU 예측 중 같은 행 (젯슨 결과와 비교할 기준)
     bench_pc_cuda.json                   집 PC 에서 잰 gpu_bench 결과 (있으면)

모델은 들어 있지 않다 — 묶음(bundles/<rev>.tar)을 따로 옮긴다.
"""
import argparse
import json
import shutil
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def head_lines(src, dst, n):
    k = 0
    with open(src, encoding="utf-8") as f, open(dst, "w", encoding="utf-8", newline="\n") as g:
        for line in f:
            if not line.strip():
                continue
            g.write(line.rstrip("\r\n") + "\n")
            k += 1
            if k >= n:
                break
    return k


def filter_preds(src, dst, ids):
    want, k = set(ids), 0
    if not Path(src).exists():
        return None
    with open(src, encoding="utf-8") as f, open(dst, "w", encoding="utf-8", newline="\n") as g:
        for line in f:
            if line.strip() and json.loads(line).get("id") in want:
                g.write(line.rstrip("\r\n") + "\n")
                k += 1
    return k


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rev", required=True)
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--data", default=str(ROOT / "data" / "dataset"))
    a = ap.parse_args()

    run = ROOT / "runs" / a.rev
    out = ROOT / "bundles" / ("%s_jetson_check" % a.rev)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    n = head_lines(Path(a.data) / "test.jsonl", out / ("test%d.jsonl" % a.n), a.n)
    head_lines(Path(a.data) / "test.meta.jsonl", out / ("test%d.meta.jsonl" % a.n), a.n)
    with open(out / ("test%d.meta.jsonl" % a.n), encoding="utf-8") as f:
        ids = [json.loads(l)["id"] for l in f if l.strip()]
    got = {}
    fp32 = run / "pred_test_fp32_ort_cuda.jsonl"          # r1 이름. r2 부터는 pred_test_fp32.jsonl (ORT CUDA)
    if not fp32.exists():
        fp32 = run / "pred_test_fp32.jsonl"
    for name, src in (("ref_pc_fp16.jsonl", run / "pred_test_fp16.jsonl"), ("ref_pc_fp32.jsonl", fp32)):
        got[name] = filter_preds(src, out / name, ids)
    bench = run / "bench_pc_cuda.json"
    if bench.exists():
        shutil.copy2(bench, out / "bench_pc_cuda.json")
    tar = ROOT / "bundles" / ("%s_jetson_check.tar" % a.rev)
    with tarfile.open(tar, "w") as t:
        t.add(out, arcname=out.name)
    print("행 %d · 기준 예측 %s · %s" % (n, got, tar))


if __name__ == "__main__":
    main()
