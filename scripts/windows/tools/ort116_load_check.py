# 젯슨(JetPack 5)과 같은 onnxruntime 1.16.1 로 ONNX 가 그래프 최적화를 켠 채 열리는지 확인한다 (2026-12-01).
#   F:\helpai-train\.venv-ort116\Scripts\python.exe tools\ort116_load_check.py <laya.onnx> [...]
# r3 원본 묶음은 IR 10 이라 젯슨에서 'Unsupported model IR version: 10' 으로 못 열었다(reports/2026-11-30_r3/jetson).
import sys
import time

import onnxruntime as ort

if not ort.__version__.startswith("1.16."):
    sys.exit("onnxruntime %s — 1.16.x 가 아니다 (.venv-ort116 으로 돌린다)" % ort.__version__)
bad = 0
for path in sys.argv[1:]:
    so = ort.SessionOptions()
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    t = time.time()
    try:
        s = ort.InferenceSession(path, sess_options=so, providers=["CPUExecutionProvider"])
        print("✅ onnxruntime %s · 최적화 켬 · 적재 %.1f s · %s" % (ort.__version__, time.time() - t, path))
        del s
    except Exception as e:  # noqa: BLE001
        bad += 1
        print("❌ onnxruntime %s 적재 실패: %s — %s" % (ort.__version__, str(e).splitlines()[0][-200:], path))
sys.exit(1 if bad else 0)
