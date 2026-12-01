# -*- coding: utf-8 -*-
"""
laya-edge GPU 판 — 젯슨(JetPack 5, Python 3.8, onnxruntime-gpu)에서 FP16 묶음을 GPU 로 추론하는 HTTP 서버.
Node 판(edge/server.mjs, CPU 전용)과 **같은 HTTP 계약**이라 수집기(collector)는 바꿀 것이 없다.

  POST /v1/systemone   {state, questions} → {model, answers, usage, revision, latency_ms}
  GET  /health         적재 여부·실행 제공자·지연 p50/p95·메모리          (인증 없음)
  GET  /model          묶음 manifest.json
  POST /admin/reload   LAYA_MODEL_DIR(보통 current 링크)를 다시 적재. 실패하면 이전 모델 유지

환경변수
  LAYA_MODEL_DIR       묶음 폴더 (기본 /data/laya/models/current)
  LAYA_API_KEY         있으면 /v1/systemone·/model·/admin/* 에 Bearer 필요 (수집기와 같은 값)
  LAYA_PROVIDERS       실행 제공자 (기본 cuda,cpu. TensorRT 를 쓰면 tensorrt,cuda,cpu — manual/05 §8 결과를 따른다)
  LAYA_TRT_CACHE       TensorRT 엔진 캐시 폴더 (기본 /data/laya/trt_cache)
  LAYA_ORT_OPT         그래프 최적화 단계 off · basic · extended · all (기본 all). 젯슨 onnxruntime 1.16 CUDA 는 off (docs/08)
  LAYA_THREADS         CPU 스레드 수 (CPU 로 떨어졌을 때만 의미, 기본 3)
  LAYA_ALLOW_UNBUNDLED 1 이면 SHA256SUMS 없는 폴더도 적재 — 시험용
  HOST / PORT          기본 127.0.0.1 / 8000 (젯슨 자기 자신에서만. 바깥에 열지 않는다)

실행 (manual/03 §5-G):  python edge/gpu_server.py      ← 저장소 루트를 PYTHONPATH 에 두고, onnxruntime-gpu venv 에서
의존성: numpy · tokenizers · onnxruntime-gpu (+ 이 저장소의 helpai_decide/onnx_predictor.py). 표준 라이브러리 HTTP 서버.
요청은 한 번에 하나씩 처리한다(GPU 메모리 급증 방지). 이 서버는 서버·큐브에 아무것도 보내지 않는다.
Python 3.8 문법만 쓴다.
"""
import hashlib
import hmac
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import resource                  # 리눅스(젯슨)만. Windows 시험에서는 메모리 칸이 비어 있다
except ImportError:
    resource = None

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MAX_BODY = 256 * 1024
MAX_QUESTIONS = 16


def log(*a):
    print(datetime.now(timezone.utc).isoformat(timespec="seconds"), *a, flush=True)


def verify_bundle(d, allow_unbundled=False):
    """SHA256SUMS 의 모든 파일 해시를 확인한다. 문제 목록(비면 통과)."""
    sums = d / "SHA256SUMS"
    if not sums.exists():
        return [] if allow_unbundled else ["SHA256SUMS 없음"]
    problems = []
    base = d.resolve()
    for raw in sums.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip("\r")
        if not line.strip():
            continue
        digest, _, rel = line.partition("  ")
        f = (d / rel).resolve()
        if base not in f.parents:
            problems.append("경로 이탈: " + rel)
            continue
        if not f.exists():
            problems.append("파일 없음: " + rel)
            continue
        h = hashlib.sha256()
        with open(str(f), "rb") as fh:
            for b in iter(lambda: fh.read(1 << 20), b""):
                h.update(b)
        if h.hexdigest() != digest:
            problems.append("해시 불일치: " + rel)
    return problems


def default_factory(model_dir, providers, threads, trt_cache):
    from helpai_decide.onnx_predictor import OnnxPredictor
    return OnnxPredictor(model_dir, providers=providers, threads=threads, trt_cache=trt_cache)


class Edge:
    """적재된 모델 하나와 지연 기록. factory 는 시험에서 가짜 예측기로 바꾼다."""

    def __init__(self, model_dir, providers=("cuda", "cpu"), threads=3, trt_cache=None, api_key="",
                 allow_unbundled=False, factory=default_factory):
        self.model_dir = model_dir
        self.providers = tuple(providers)
        self.threads = threads
        self.trt_cache = trt_cache
        self.api_key = api_key or ""
        self.allow_unbundled = allow_unbundled
        self.factory = factory
        self.current = None              # {"pred", "manifest", "dir", "loaded_at"}
        self.last_error = None
        self.latencies = []
        self.lock = threading.Lock()     # 추론·적재를 한 번에 하나씩

    def load(self):
        d = Path(os.path.realpath(self.model_dir))
        t0 = time.time()
        problems = verify_bundle(d, self.allow_unbundled)
        if problems:
            raise RuntimeError("묶음 검사 실패: " + "; ".join(problems[:5]))
        mf = d / "manifest.json"
        manifest = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else {"revision": "unbundled:" + d.name}
        pred = self.factory(str(d), self.providers, self.threads, self.trt_cache)
        log("적재", manifest.get("revision"), "from", d, "(%d ms)" % ((time.time() - t0) * 1000),
            "providers", ",".join(getattr(pred, "providers", self.providers)))
        return {"pred": pred, "manifest": manifest, "dir": str(d),
                "loaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    def reload(self):
        with self.lock:
            try:
                nxt = self.load()
            except Exception as e:                       # noqa: BLE001 — 어떤 실패든 이전 모델 유지
                self.last_error = str(e)
                log("다시 적재 실패 — 이전 모델 유지:", self.last_error)
                return 500, {"ok": False, "error": self.last_error,
                             "kept": self.current["manifest"].get("revision") if self.current else None}
            self.current, self.last_error = nxt, None
            return 200, {"ok": True, "revision": nxt["manifest"].get("revision")}

    def authorized(self, header):
        if not self.api_key:
            return True
        return hmac.compare_digest((header or "").encode("utf-8"), ("Bearer " + self.api_key).encode("utf-8"))

    def health(self):
        lat = sorted(self.latencies)
        pct = lambda p: lat[min(len(lat) - 1, int(len(lat) * p))] if lat else None    # noqa: E731
        cur = self.current
        return (200 if cur else 503), {
            "ok": bool(cur), "revision": cur["manifest"].get("revision") if cur else None,
            "loaded_at": cur["loaded_at"] if cur else None,
            "providers": list(getattr(cur["pred"], "providers", self.providers)) if cur else list(self.providers),
            "requested_providers": list(self.providers), "engine": "python-onnxruntime",
            "graph_opt": getattr(cur["pred"], "graph_opt", None) if cur else None,
            "latency_ms": {"p50": pct(0.5), "p95": pct(0.95), "n": len(lat)},
            "max_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024) if resource else None,
            "last_error": self.last_error}

    def system_one(self, raw):
        if not self.current:
            return 503, {"error": "model_not_loaded", "detail": self.last_error}
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception as e:                           # noqa: BLE001
            return 400, {"error": "bad_json", "detail": str(e)}
        state = body.get("state") if isinstance(body, dict) else None
        questions = body.get("questions") if isinstance(body, dict) else None
        if state is None or not isinstance(questions, dict) or not questions:
            return 422, {"error": "state_and_questions_required"}
        if len(questions) > MAX_QUESTIONS:
            return 422, {"error": "too_many_questions"}
        with self.lock:
            cur = self.current
            t0 = time.perf_counter()
            try:
                out = cur["pred"].ask(state, questions)
            except ValueError as e:                      # 질문 형식 문제
                return 422, {"error": "bad_question", "detail": str(e)}
            except Exception as e:                       # noqa: BLE001
                log("추론 실패", repr(e))
                return 500, {"error": "inference_failed", "detail": str(e)}
            ms = (time.perf_counter() - t0) * 1000
            self.latencies.append(ms)
            del self.latencies[:-200]
        out = dict(out)
        out.update(revision=cur["manifest"].get("revision"), latency_ms=int(round(ms)))
        return 200, out


def make_handler(edge):
    class Handler(BaseHTTPRequestHandler):
        server_version = "laya-edge-gpu/1"

        def log_message(self, fmt, *args):              # 요청마다 찍지 않는다(1 분에 한 번이라 조용히)
            pass

        def _send(self, code, obj):
            b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path == "/health":
                return self._send(*edge.health())
            if not edge.authorized(self.headers.get("Authorization")):
                return self._send(401, {"error": "unauthorized"})
            if self.path == "/model":
                if not edge.current:
                    return self._send(503, {"error": "model_not_loaded"})
                return self._send(200, edge.current["manifest"])
            return self._send(404, {"error": "not_found"})

        def do_POST(self):
            if not edge.authorized(self.headers.get("Authorization")):
                return self._send(401, {"error": "unauthorized"})
            if self.path == "/admin/reload":
                return self._send(*edge.reload())
            if self.path != "/v1/systemone":
                return self._send(404, {"error": "not_found"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > MAX_BODY:
                return self._send(413, {"error": "bad_json", "detail": "요청이 너무 크다"})
            return self._send(*edge.system_one(self.rfile.read(n)))

    return Handler


def edge_from_env(env=os.environ, factory=default_factory):
    return Edge(env.get("LAYA_MODEL_DIR", "/data/laya/models/current"),
                providers=[s.strip() for s in env.get("LAYA_PROVIDERS", "cuda,cpu").split(",") if s.strip()],
                threads=int(env.get("LAYA_THREADS", "3")),
                trt_cache=env.get("LAYA_TRT_CACHE", "/data/laya/trt_cache"),
                api_key=env.get("LAYA_API_KEY", ""),
                allow_unbundled=env.get("LAYA_ALLOW_UNBUNDLED") == "1", factory=factory)


def main():
    edge = edge_from_env()
    host, port = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8000"))
    if not edge.api_key:
        log("경고: LAYA_API_KEY 가 없다 — 인증 없이 연다")
    code, r = edge.reload()
    if code != 200:
        log("처음 적재 실패 — /admin/reload 로 다시 시도할 수 있다:", r.get("error"))
    srv = ThreadingHTTPServer((host, port), make_handler(edge))
    log("laya-edge-gpu 대기", "%s:%d" % (host, port), "model dir", edge.model_dir)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        log("종료")


if __name__ == "__main__":
    main()
