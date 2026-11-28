# -*- coding: utf-8 -*-
"""
젯슨(또는 집 PC)에서 Laya ONNX 를 GPU 로 돌려 지연·메모리를 잰다 — manual/05.

  python3 edge/gpu_bench.py --model-dir /data/laya/models/2026-11-28_r1 --providers cuda,cpu --n 50 \
      --rows ~/laya-check/test200.jsonl --out ~/laya-check/bench_cuda.json

필요한 것: numpy · tokenizers · onnxruntime(-gpu). Python 3.8 문법(젯슨 JetPack 5).
잰 것: 세션 적재 시간 · 첫 호출(차가운 상태) · 데워진 뒤 N 번의 p50/p95/최대 · 실제 실행 제공자 ·
      프로세스 메모리(VmRSS·VmHWM) · 장비 여유 메모리(MemAvailable) · NaN/실패 수 · 전원 모드.
"""
import argparse
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # 저장소 뿌리 → helpai_decide

from helpai_decide.onnx_predictor import OnnxPredictor   # noqa: E402

BUDGET_MS = 2000          # docs/01: GPU 경로 추론 시간 초과 2 s
MIN_AVAILABLE_MB = 1024   # docs/06 단계 2: 장비 여유 메모리 ≥ 1 GB


def _proc_kb(path, key):
    try:
        with open(path) as f:
            for line in f:
                if line.startswith(key + ":"):
                    return int(line.split()[1])
    except OSError:
        return None
    return None


def mem_snapshot():
    def mb(kb):
        return None if kb is None else round(kb / 1024.0, 1)
    return {"rss_mb": mb(_proc_kb("/proc/self/status", "VmRSS")),
            "peak_rss_mb": mb(_proc_kb("/proc/self/status", "VmHWM")),
            "available_mb": mb(_proc_kb("/proc/meminfo", "MemAvailable")),
            "total_mb": mb(_proc_kb("/proc/meminfo", "MemTotal"))}


def _run(cmd):
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10,
                              universal_newlines=True).stdout.strip()
    except Exception as e:                       # 젯슨이 아니면 없다
        return "(%s)" % e.__class__.__name__


def device_info():
    info = {"machine": platform.machine(), "python": platform.python_version()}
    rel = Path("/etc/nv_tegra_release")
    if rel.exists():
        info["l4t"] = rel.read_text().splitlines()[0][:120]
        info["nvpmodel"] = _run(["nvpmodel", "-q"])
    try:
        import onnxruntime as ort
        info["onnxruntime"] = ort.__version__
        info["available_providers"] = ort.get_available_providers()
    except Exception as e:
        info["onnxruntime"] = repr(e)
    return info


def load_requests(rows_path, request_path, limit):
    if rows_path:
        out = []
        with open(rows_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    out.append((r["state"], r["questions"]))
                if len(out) >= limit:
                    break
        return out
    body = json.loads(Path(request_path).read_text(encoding="utf-8"))
    return [(body["state"], body["questions"])]


def pct(xs, p):
    s = sorted(xs)
    return s[min(len(s) - 1, int(len(s) * p))] if s else None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Laya ONNX GPU 실측 (manual/05)")
    ap.add_argument("--model-dir", required=True, help="묶음 폴더 또는 ONNX 폴더 (laya.onnx·laya_config.json·tokenizer/)")
    ap.add_argument("--providers", default="cuda,cpu", help="tensorrt,cuda,cpu | cuda,cpu | cpu")
    ap.add_argument("--trt-cache", default=None, help="TensorRT 엔진 캐시 폴더 (tensorrt 일 때)")
    ap.add_argument("--threads", type=int, default=None, help="CPU 스레드 수 (cpu 일 때)")
    ap.add_argument("--request", default=str(Path(__file__).with_name("sample_request.json")))
    ap.add_argument("--rows", default=None, help="state·questions 가 든 jsonl (주면 행을 돌아가며 쓴다)")
    ap.add_argument("--n", type=int, default=50, help="데워진 뒤 잴 호출 수")
    ap.add_argument("--warmup", type=int, default=5)
    ap.add_argument("--out", default=None, help="결과 JSON")
    a = ap.parse_args(argv)

    info = device_info()
    mem0 = mem_snapshot()
    reqs = load_requests(a.rows, a.request, max(a.n, 1))
    print("장비 %s · python %s · onnxruntime %s" % (info.get("l4t", info["machine"]), info["python"], info.get("onnxruntime")))
    print("있는 실행 제공자: %s" % info.get("available_providers"))

    t0 = time.time()
    p = OnnxPredictor(a.model_dir, providers=[x.strip() for x in a.providers.split(",") if x.strip()],
                      threads=a.threads, trt_cache=a.trt_cache)
    load_s = time.time() - t0
    missing = [x for x in p.requested if x not in p.providers]
    print("적재 %.1f s · 쓰는 실행 제공자 %s%s" % (load_s, p.providers,
                                              ("  ⚠ 못 씀: %s" % missing) if missing else ""))

    fails, nan = 0, 0

    def call(i):
        state, questions = reqs[i % len(reqs)]
        s = time.perf_counter()
        r = p.ask(state, questions)
        return (time.perf_counter() - s) * 1000.0, r["usage"]["input_tokens"]

    cold_ms, _ = call(0)
    print("첫 호출(차가운 상태) %.0f ms" % cold_ms)
    for i in range(a.warmup):
        call(i)
    lat, toks = [], []
    for i in range(a.n):
        try:
            ms, nt = call(i)
            lat.append(ms)
            toks.append(nt)
        except ValueError as e:                  # NaN/Inf 는 onnx_predictor 가 ValueError 로 알린다
            nan += "NaN" in str(e)
            fails += 1
        except Exception:
            fails += 1
    mem1 = mem_snapshot()

    res = {
        "device": info, "model_dir": str(a.model_dir), "providers_requested": p.requested,
        "providers_used": p.providers, "load_s": round(load_s, 2), "cold_ms": round(cold_ms, 1),
        "n": len(lat), "fails": fails, "nan": nan,
        "latency_ms": {"p50": round(pct(lat, 0.5), 1) if lat else None, "p95": round(pct(lat, 0.95), 1) if lat else None,
                       "max": round(max(lat), 1) if lat else None, "mean": round(sum(lat) / len(lat), 1) if lat else None},
        "tokens_per_call": {"mean": round(sum(toks) / len(toks)) if toks else None, "max": max(toks) if toks else None},
        "memory_before": mem0, "memory_after": mem1,
        "rows": a.rows, "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    avail = mem1.get("available_mb")
    res["judge"] = {
        "p95_under_budget": bool(lat) and pct(lat, 0.95) < BUDGET_MS,
        "available_ok": None if avail is None else avail >= MIN_AVAILABLE_MB,
        "no_failures": fails == 0,
    }
    L = res["latency_ms"]
    print("지연 (%d 번, 호출당 약 %s 토큰): p50 %s ms · p95 %s ms · 최대 %s ms · 실패 %d (NaN %d)"
          % (len(lat), res["tokens_per_call"]["mean"], L["p50"], L["p95"], L["max"], fails, nan))
    print("메모리: 프로세스 %s MB (최고 %s MB) · 장비 여유 %s → %s MB"
          % (mem1["rss_mb"], mem1["peak_rss_mb"], mem0["available_mb"], avail))
    j = res["judge"]
    print("판정: p95 < %d ms %s · 여유 ≥ %d MB %s · 실패 0 %s"
          % (BUDGET_MS, "✅" if j["p95_under_budget"] else "❌", MIN_AVAILABLE_MB,
             "—" if j["available_ok"] is None else ("✅" if j["available_ok"] else "❌"), "✅" if j["no_failures"] else "❌"))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
        print("저장 %s" % a.out)
    return 0 if (j["p95_under_budget"] and j["no_failures"]) else 1


if __name__ == "__main__":
    sys.exit(main())
