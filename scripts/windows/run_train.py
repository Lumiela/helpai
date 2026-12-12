# Full training run for one revision. Keeps Windows from idle-sleeping only while this process runs
# (SetThreadExecutionState; released automatically when the process exits). Logs GPU memory every 30 s.
#   F:\helpai-train\.venv\Scripts\python.exe F:\helpai-train\run_train.py 2026-11-28_r1 [data/dataset_r2]
import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

REV = sys.argv[1]
DATA = sys.argv[2] if len(sys.argv) > 2 else "data/dataset"      # r2 부터 회차별 폴더 (예: data/dataset_r2)
REPO = Path(r"F:\helpai-train\helpai-decision")
LOGS = Path(r"F:\helpai-train\logs")
PY = Path(r"F:\helpai-train\.venv\Scripts\python.exe")

ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)

env = dict(os.environ, PYTHONUTF8="1", HF_HOME=r"F:\helpai-train\hf-home", PYTHONUNBUFFERED="1")
out = (LOGS / ("train_%s.log" % REV)).open("w", encoding="utf-8")
gpu = (LOGS / ("train_%s_gpu.csv" % REV)).open("w", encoding="utf-8")
gpu_p = subprocess.Popen(["nvidia-smi", "--query-gpu=timestamp,memory.used,utilization.gpu,temperature.gpu",
                          "--format=csv,noheader", "-l", "30"], stdout=gpu, stderr=subprocess.DEVNULL)
t0 = time.time()
try:
    rc = subprocess.call([str(PY), "-m", "helpai_decide", "train", "--config", "configs/training.yaml",
                          "--data", DATA, "--base", "models/base", "--out", "runs/%s/model" % REV],
                         cwd=str(REPO), env=env, stdout=out, stderr=subprocess.STDOUT)
finally:
    gpu_p.terminate()
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
    out.close()
    gpu.close()
print("TRAIN %s exit=%s minutes=%.1f" % (REV, rc, (time.time() - t0) / 60))
sys.exit(rc)
