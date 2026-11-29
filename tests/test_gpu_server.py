# -*- coding: utf-8 -*-
"""edge/gpu_server.py — 가짜 예측기로 HTTP 계약(인증·검사·다시 적재·되돌리기)을 확인한다. GPU·onnxruntime 불필요."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "edge"))
sys.path.insert(0, str(ROOT))

import gpu_server                                              # noqa: E402
from helpai_decide.predict import HttpPredictor                # noqa: E402

KEY = "test-key"


class FakePred:
    def __init__(self, model_dir, providers, threads, trt_cache):
        self.providers = ["CPUExecutionProvider"]
        self.dir = model_dir

    def ask(self, state, questions):
        if "bad" in questions:
            raise ValueError("bad question")
        return {"model": "laya", "answers": {q: {"type": "noul", "noul": 0.25, "answer_confidence": 0.75}
                                             for q in questions}, "usage": {"input_tokens": 1, "output_tokens": 0}}


def make_bundle(d, revision):
    d.mkdir(parents=True)
    (d / "laya.onnx").write_bytes(b"fake")
    (d / "manifest.json").write_text(json.dumps({"revision": revision}), encoding="utf-8")
    lines = ["%s  %s" % (hashlib.sha256((d / n).read_bytes()).hexdigest(), n) for n in ("laya.onnx", "manifest.json")]
    (d / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")


class GpuServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        make_bundle(self.tmp / "r_a", "r_a")
        make_bundle(self.tmp / "r_b", "r_b")
        self.link = self.tmp / "current"
        self.point("r_a")
        self.edge = gpu_server.Edge(str(self.link), api_key=KEY, factory=FakePred)
        self.assertEqual(self.edge.reload()[0], 200)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), gpu_server.make_handler(self.edge))
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(str(self.tmp), ignore_errors=True)

    def point(self, rev):
        # Windows 시험에서는 심볼릭 링크 권한이 없을 수 있어 폴더 복사로 대신한다(서버는 realpath 만 쓴다)
        if self.link.exists() or self.link.is_symlink():
            if self.link.is_symlink():
                self.link.unlink()
            else:
                shutil.rmtree(str(self.link))
        try:
            os.symlink(rev, str(self.link), target_is_directory=True)
        except OSError:
            shutil.copytree(str(self.tmp / rev), str(self.link))

    def call(self, method, path, body=None, key=KEY):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=None if body is None else json.dumps(body).encode("utf-8"))
        if key:
            req.add_header("Authorization", "Bearer " + key)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_health_without_key(self):
        code, h = self.call("GET", "/health", key=None)
        self.assertEqual(code, 200)
        self.assertTrue(h["ok"])
        self.assertEqual(h["engine"], "python-onnxruntime")

    def test_auth_required(self):
        self.assertEqual(self.call("POST", "/v1/systemone", {"state": {}, "questions": {"q": {}}}, key=None)[0], 401)
        self.assertEqual(self.call("POST", "/v1/systemone", {"state": {}, "questions": {"q": {}}}, key="wrong")[0], 401)
        self.assertEqual(self.call("GET", "/model", key=None)[0], 401)

    def test_system_one_same_shape_as_node(self):
        code, r = self.call("POST", "/v1/systemone", {"state": {"x": 1}, "questions": {"data_suspect": {}}})
        self.assertEqual(code, 200)
        self.assertEqual(r["model"], "laya")
        self.assertIn("data_suspect", r["answers"])
        self.assertTrue(r["revision"] in ("r_a",) or r["revision"].startswith("r_a"))
        self.assertIsInstance(r["latency_ms"], int)
        self.assertEqual(self.call("GET", "/health")[1]["latency_ms"]["n"], 1)

    def test_collector_client_reads_it(self):
        r = HttpPredictor(self.base, api_key=KEY, timeout=5).ask({"x": 1}, {"fan_action": {}})
        self.assertIn("fan_action", r["answers"])

    def test_bad_requests(self):
        self.assertEqual(self.call("POST", "/v1/systemone", {"questions": {"q": {}}})[0], 422)
        self.assertEqual(self.call("POST", "/v1/systemone", {"state": {}, "questions": {}})[0], 422)
        many = {"q%d" % i: {} for i in range(17)}
        self.assertEqual(self.call("POST", "/v1/systemone", {"state": {}, "questions": many})[0], 422)
        self.assertEqual(self.call("POST", "/v1/systemone", {"state": {}, "questions": {"bad": {}}})[0], 422)
        self.assertEqual(self.call("POST", "/nope", {})[0], 404)

    def test_reload_switch_and_keep_on_broken(self):
        self.point("r_b")
        code, r = self.call("POST", "/admin/reload")
        self.assertEqual((code, r["revision"]), (200, "r_b"))
        (self.tmp / "r_b" / "laya.onnx").write_bytes(b"tampered")       # 변조
        if not self.link.is_symlink():
            (self.link / "laya.onnx").write_bytes(b"tampered")
        code, r = self.call("POST", "/admin/reload")
        self.assertEqual(code, 500)
        self.assertFalse(r["ok"])
        self.assertEqual(r["kept"], "r_b")
        self.assertIn("해시 불일치", r["error"])
        self.assertEqual(self.call("POST", "/v1/systemone", {"state": {}, "questions": {"q": {}}})[0], 200)
        self.assertEqual(self.call("GET", "/health")[1]["last_error"][:6], "묶음 검사 ")

    def test_unbundled_refused_unless_allowed(self):
        d = self.tmp / "raw"
        d.mkdir()
        e = gpu_server.Edge(str(d), factory=FakePred)
        self.assertEqual(e.reload()[0], 500)
        e = gpu_server.Edge(str(d), factory=FakePred, allow_unbundled=True)
        self.assertEqual(e.reload()[0], 200)

    def test_env(self):
        e = gpu_server.edge_from_env({"LAYA_PROVIDERS": "tensorrt, cuda,cpu", "LAYA_API_KEY": "k"}, factory=FakePred)
        self.assertEqual(e.providers, ("tensorrt", "cuda", "cpu"))
        self.assertEqual(e.model_dir, "/data/laya/models/current")


class CollectorUrlTest(unittest.TestCase):
    def test_laya_url_env(self):
        from helpai_decide.collector import load_config
        cfg = load_config(str(ROOT / "configs" / "collector.yaml"), env={"COLLECTOR_LAYA_URL": "http://127.0.0.1:8000"})
        self.assertEqual(cfg["laya"]["url"], "http://127.0.0.1:8000")
        cfg = load_config(str(ROOT / "configs" / "collector.yaml"), env={})
        self.assertEqual(cfg["laya"]["url"], "http://laya-edge:8000")


if __name__ == "__main__":
    unittest.main()
