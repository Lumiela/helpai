# 학습이 끝나면 이어서: ONNX fp32 → INT8 → (젯슨과 같은 edge 서버로) 예측 → 일치율 → 보정 → 평가 → 묶음 → reports/
# scripts/pipeline.sh 6~13 단계를 Windows 에서 그대로 옮긴 것. 진행은 logs\post_<rev>.json (진행 화면이 읽는다)
#   F:\helpai-train\.venv\Scripts\python.exe F:\helpai-train\post_train.py 2026-11-28_r1
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

REV = sys.argv[1]
REPO = Path(r"F:\helpai-train\helpai-decision")
LOGS = Path(r"F:\helpai-train\logs")
PY = r"F:\helpai-train\.venv\Scripts\python.exe"
EXPORTER = Path(r"F:\helpai-train\src\laya-onnx\export\export_onnx.py")
RUN = REPO / "runs" / REV
DATA = REPO / "data" / "dataset"
BASE = REPO / "models" / "base"
STATUS = LOGS / ("post_%s.json" % REV)
LOG = LOGS / ("post_%s.log" % REV)
TRAIN_LOG = LOGS / ("train_%s.log" % REV)
ENV = dict(os.environ, PYTHONUTF8="1", HF_HOME=r"F:\helpai-train\hf-home", PYTHONUNBUFFERED="1")
st = {"rev": REV, "done": [], "current": None, "failed": None, "message": "학습 끝을 기다리는 중", "started": time.time()}


def save():
    STATUS.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def log(msg):
    with LOG.open("a", encoding="utf-8") as f:
        f.write(time.strftime("%H:%M:%S ") + msg + "\n")


def run(args, step):
    log("$ " + " ".join(map(str, args)))
    with LOG.open("a", encoding="utf-8") as f:
        rc = subprocess.call([PY, "-m", "helpai_decide"] + list(map(str, args)), cwd=str(REPO), env=ENV,
                             stdout=f, stderr=subprocess.STDOUT)
    if rc != 0:
        raise RuntimeError("%s 실패 (exit %d) — %s" % (step, rc, LOG))


def begin(step, msg):
    st["current"], st["message"] = step, msg
    save()
    log("━━ " + msg)


def end(step):
    st["done"].append(step)
    st["current"] = None
    save()


def wait_training():
    info = RUN / "model" / "train_info.json"
    while not info.exists():
        if TRAIN_LOG.exists() and "Traceback" in TRAIN_LOG.read_text(encoding="utf-8", errors="replace"):
            raise RuntimeError("학습이 오류로 끝났다 — %s" % TRAIN_LOG)
        time.sleep(30)


def serve(model_dir, port, procs):
    env = dict(ENV, LAYA_MODEL_DIR=str(model_dir), LAYA_ALLOW_UNBUNDLED="1", LAYA_THREADS="6",
               PORT=str(port), HOST="127.0.0.1")
    out = (RUN / ("server_%d.log" % port)).open("w", encoding="utf-8")
    p = subprocess.Popen(["node", "edge/server.mjs"], cwd=str(REPO), env=env, stdout=out, stderr=subprocess.STDOUT)
    procs.append(p)
    for _ in range(180):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=2)
            log("서버 :%d 준비" % port)
            return
        except Exception:   # noqa: BLE001
            time.sleep(1)
    raise RuntimeError("서버 :%d 가 3 분 안에 뜨지 않음 — %s" % (port, RUN / ("server_%d.log" % port)))


def main():
    save()
    wait_training()
    RUN.mkdir(parents=True, exist_ok=True)

    begin("export", "ONNX fp32 내보내기")
    run(["export-onnx", "--model-dir", RUN / "model", "--exporter", EXPORTER, "--out", RUN / "onnx_fp32", "--base", BASE], "export")
    end("export")

    begin("convert", "INT8 변환")
    run(["convert", "--src", RUN / "onnx_fp32", "--out", RUN / "onnx_int8", "--precision", "int8"], "convert")
    end("convert")

    procs = []
    try:
        begin("serve", "edge 서버 2 개(fp32 :8101 · INT8 :8102) 띄우기")
        serve(RUN / "onnx_fp32", 8101, procs)
        serve(RUN / "onnx_int8", 8102, procs)
        end("serve")
        begin("predict", "val·test 예측 (fp32·INT8, CPU — 오래 걸림)")
        for s in ("val", "test"):
            for prec, port in (("fp32", 8101), ("int8", 8102)):
                st["message"] = "예측 %s · %s" % (s, prec)
                save()
                run(["predict", "--endpoint", "http://127.0.0.1:%d" % port, "--key-env", "NONE",
                     "--data", DATA / ("%s.jsonl" % s), "--out", RUN / ("pred_%s_%s.jsonl" % (s, prec))], "predict")
        end("predict")
    finally:
        for p in procs:
            p.terminate()

    begin("compare", "fp32 ↔ INT8 일치율")
    with (RUN / "compare.json").open("w", encoding="utf-8") as f:
        rc = subprocess.call([PY, "-m", "helpai_decide", "compare", "--a", RUN / "pred_test_fp32.jsonl",
                              "--b", RUN / "pred_test_int8.jsonl"], cwd=str(REPO), env=ENV, stdout=f, stderr=subprocess.STDOUT)
    if rc != 0:
        # 일치율 97 % 미달 — 매뉴얼은 FP16 을 쓰라고 한다. 여기서는 멈추지 않고 표시만, 판단은 사람이
        st["warning"] = "fp32↔INT8 일치율 97 % 미달 — FP16 묶음 검토 (compare.json)"
        log("⚠ " + st["warning"])
    end("compare")

    begin("calibrate", "온도 보정 (val, INT8)")
    run(["calibrate", "--preds", RUN / "pred_val_int8.jsonl", "--out", RUN / "calibration.yaml"], "calibrate")
    end("calibrate")

    begin("evaluate", "평가 (test, INT8)")
    run(["evaluate", "--preds", RUN / "pred_test_int8.jsonl", "--calibration", RUN / "calibration.yaml",
         "--out", RUN / "eval_report.json"], "evaluate")
    end("evaluate")

    begin("bundle", "묶음 만들기·검사")
    bdir = REPO / "bundles" / REV
    if bdir.exists():
        shutil.rmtree(bdir)
    run(["bundle", "make", "--onnx-dir", RUN / "onnx_int8", "--calibration", RUN / "calibration.yaml",
         "--report", RUN / "eval_report.json", "--out", bdir, "--revision", REV, "--precision", "int8",
         "--exporter-dir", EXPORTER.parent.parent, "--dataset-info", DATA / "dataset_info.json"], "bundle")
    run(["bundle", "verify", bdir], "bundle verify")
    with tarfile.open(REPO / "bundles" / ("%s.tar" % REV), "w") as t:
        t.add(bdir, arcname=REV)
    end("bundle")

    begin("reports", "작은 보고서 → reports/%s (git 은 승인 뒤)" % REV)
    rep = REPO / "reports" / REV
    rep.mkdir(parents=True, exist_ok=True)
    for f in (RUN / "eval_report.json", RUN / "compare.json", RUN / "calibration.yaml", RUN / "model" / "train_info.json",
              bdir / "manifest.json", DATA / "dataset_info.json"):
        if f.exists():
            shutil.copy2(f, rep / f.name)
    end("reports")
    st["message"] = "끝 — bundles/%s.tar (%.0f MB) · %.0f 분" % (
        REV, (REPO / "bundles" / ("%s.tar" % REV)).stat().st_size / 2 ** 20, (time.time() - st["started"]) / 60)
    save()
    log(st["message"])


if __name__ == "__main__":
    try:
        main()
    except Exception as e:   # noqa: BLE001
        st["failed"], st["message"] = st.get("current"), "멈춤: %s" % e
        save()
        log("✗ " + str(e))
        sys.exit(1)
