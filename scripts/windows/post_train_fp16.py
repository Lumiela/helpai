# 학습이 끝나면 이어서 (GPU FP16 경로, 2026-11-29 r2 부터):
#   ONNX fp32 → FP16(ORT 변환) → GPU 예측(val·test FP16, test fp32) → 일치율 → 보정(val FP16) → 평가(test FP16)
#   → 비교 회차(3번째 인자, 기본 r1)와 같은 test 비교 → 묶음(fp16) → 실데이터 B·C 평가 → 고장 주입(저장소 scripts/fault_eval.py) → reports/<rev>/
# 진행은 logs\post_<rev>.json · logs\post_<rev>.log
#   F:\helpai-train\.venv\Scripts\python.exe F:\helpai-train\post_train_fp16.py 2026-11-30_r3 data/dataset_r3 2026-11-29_r2
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

REV = sys.argv[1]
DATA_REL = sys.argv[2] if len(sys.argv) > 2 else "data/dataset"
R1 = sys.argv[3] if len(sys.argv) > 3 else "2026-11-28_r1"   # 비교 기준 회차 (r3 부터 직전 회차를 넘긴다)
REPO = Path(r"F:\helpai-train\helpai-decision")
LOGS = Path(r"F:\helpai-train\logs")
PY = r"F:\helpai-train\.venv\Scripts\python.exe"           # 학습 venv (내보내기·변환·보정·평가·묶음)
PYG = r"F:\helpai-train\.venv-gpu\Scripts\python.exe"      # onnxruntime-gpu (예측·실데이터·고장 주입)
PY116 = r"F:\helpai-train\.venv-ort116\Scripts\python.exe"  # onnxruntime 1.16.1 — 젯슨과 같은 판 (적재 확인만)
EXPORTER = Path(r"F:\helpai-train\src\laya-onnx\export\export_onnx.py")
RUN = REPO / "runs" / REV
DATA = REPO / DATA_REL
BASE = REPO / "models" / "base"
STATUS = LOGS / ("post_%s.json" % REV)
LOG = LOGS / ("post_%s.log" % REV)
TRAIN_LOG = LOGS / ("train_%s.log" % REV)
ENV = dict(os.environ, PYTHONUTF8="1", HF_HOME=r"F:\helpai-train\hf-home", PYTHONUNBUFFERED="1")
st = {"rev": REV, "base": R1, "done": [], "current": None, "failed": None, "message": "학습 끝을 기다리는 중", "started": time.time()}
PERIODS = ["C=data/raw/period_C_20261123_1129.csv:2026-11-24:2026-11-29",
           "B=data/raw/period_B_20261103_1119.csv:2026-11-04:2026-11-19"]


def save():
    STATUS.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def log(msg):
    with LOG.open("a", encoding="utf-8") as f:
        f.write(time.strftime("%H:%M:%S ") + msg + "\n")


def run(py, args, step, stdout_path=None):
    log("$ " + " ".join(map(str, [py] + list(args))))
    with LOG.open("a", encoding="utf-8") as f:
        out = open(stdout_path, "w", encoding="utf-8") if stdout_path else f
        try:
            rc = subprocess.call([py] + list(map(str, args)), cwd=str(REPO), env=ENV, stdout=out, stderr=f)
        finally:
            if stdout_path:
                out.close()
    if rc != 0:
        raise RuntimeError("%s 실패 (exit %d) — %s" % (step, rc, LOG))


def hd(args):
    return ["-m", "helpai_decide"] + args


def step(name, msg, fn):
    st["current"], st["message"] = name, msg
    save()
    log("━━ " + msg)
    t = time.time()
    fn()
    st["done"].append("%s (%.1f 분)" % (name, (time.time() - t) / 60))
    st["current"] = None
    save()


def wait_training():
    info = RUN / "model" / "train_info.json"
    while not info.exists():
        if TRAIN_LOG.exists() and "Traceback" in TRAIN_LOG.read_text(encoding="utf-8", errors="replace"):
            raise RuntimeError("학습이 오류로 끝났다 — %s" % TRAIN_LOG)
        time.sleep(30)


def compare(a, b, out_json):
    txt = out_json.with_suffix(".txt")
    run(PY, hd(["compare", "--a", a, "--b", b]), "compare", stdout_path=txt)
    s = txt.read_text(encoding="utf-8")
    out_json.write_text(s[:s.rindex("}") + 1], encoding="utf-8")     # 끝에 붙는 판정 줄은 .txt 에만


def main():
    import ctypes
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)   # 이 프로세스가 도는 동안 절전 막기
    save()
    wait_training()
    step("export", "ONNX fp32 내보내기",
         lambda: run(PY, hd(["export-onnx", "--model-dir", RUN / "model", "--exporter", EXPORTER,
                             "--out", RUN / "onnx_fp32", "--base", BASE]), "export"))
    step("convert", "FP16 변환 (onnxruntime.transformers.float16)",
         lambda: run(PY, hd(["convert", "--src", RUN / "onnx_fp32", "--out", RUN / "onnx_fp16", "--precision", "fp16"]), "convert"))
    # 2026-12-01: 젯슨(JetPack 5)의 onnxruntime 1.16 이 이 파일을 그래프 최적화를 켠 채 여는지 — r3 원본은 IR 10 이라 젯슨에서 못 열었다
    step("jetson_ort", "젯슨 onnxruntime 1.16.1 적재 확인 (최적화 켬, CPU)",
         lambda: run(PY116, [str(Path(__file__).with_name("tools") / "ort116_load_check.py"), RUN / "onnx_fp16" / "laya.onnx"], "jetson_ort"))

    def predict():
        for s in ("val", "test"):
            run(PYG, hd(["predict", "--onnx-dir", RUN / "onnx_fp16", "--providers", "cuda,cpu",
                         "--data", DATA / ("%s.jsonl" % s), "--out", RUN / ("pred_%s_fp16.jsonl" % s)]), "predict fp16 " + s)
        run(PYG, hd(["predict", "--onnx-dir", RUN / "onnx_fp32", "--providers", "cuda,cpu",
                     "--data", DATA / "test.jsonl", "--out", RUN / "pred_test_fp32.jsonl"]), "predict fp32 test")
        # 비교 회차(R1)를 같은 test 로 (떨어지지 않는지)
        base_onnx = REPO / "runs" / R1 / ("onnx_fp16_ort" if (REPO / "runs" / R1 / "onnx_fp16_ort").exists() else "onnx_fp16")
        run(PYG, hd(["predict", "--onnx-dir", base_onnx, "--providers", "cuda,cpu",
                     "--data", DATA / "test.jsonl", "--out", RUN / "pred_test_base_fp16.jsonl"]), "predict base test")
    step("predict", "GPU 예측 (val·test FP16, test fp32, 비교 회차 test)", predict)
    step("compare", "fp32 ↔ FP16 일치율", lambda: compare(RUN / "pred_test_fp32.jsonl", RUN / "pred_test_fp16.jsonl",
                                                          RUN / "compare.json"))
    step("calibrate", "온도 보정 (val FP16)",
         lambda: run(PY, hd(["calibrate", "--preds", RUN / "pred_val_fp16.jsonl", "--out", RUN / "calibration.yaml"]), "calibrate"))

    def evaluate():
        run(PY, hd(["evaluate", "--preds", RUN / "pred_test_fp16.jsonl", "--calibration", RUN / "calibration.yaml",
                    "--out", RUN / "eval_report.json"]), "evaluate")
        run(PY, hd(["evaluate", "--preds", RUN / "pred_test_base_fp16.jsonl",
                    "--calibration", REPO / "runs" / R1 / "calibration.yaml", "--out", RUN / "eval_report_base_same_test.json"]),
            "evaluate base")
    step("evaluate", "평가 (test FP16 + 보정, 비교 회차 같은 test)", evaluate)

    def bundle():
        bdir = REPO / "bundles" / REV
        if bdir.exists():
            shutil.rmtree(bdir)
        run(PY, hd(["bundle", "make", "--onnx-dir", RUN / "onnx_fp16", "--calibration", RUN / "calibration.yaml",
                    "--report", RUN / "eval_report.json", "--out", bdir, "--revision", REV, "--precision", "fp16",
                    "--exporter-dir", EXPORTER.parent.parent, "--dataset-info", DATA / "dataset_info.json"]), "bundle")
        run(PY, hd(["bundle", "verify", bdir]), "bundle verify")
        with tarfile.open(REPO / "bundles" / ("%s.tar" % REV), "w") as t:
            t.add(bdir, arcname=REV)
    step("bundle", "묶음 만들기·검사 (fp16)", bundle)

    def real():
        args = [str(REPO / "scripts" / "real_eval.py"), "--model-dir", RUN / "onnx_fp16", "--out", RUN / "real_eval"]
        for p in PERIODS:
            args += ["--period", p]
        run(PYG, args, "real_eval")
    step("real", "실데이터 B·C 평가", real)
    # r3 부터: 저장소 scripts/fault_eval.py — 정답 = 넣은 고장, autoctl · 확장 규칙 · 모델, B·C 모든 날 × 6 회 (약 1 시간)
    step("fault", "고장 주입 (B·C, 8 종 × 날마다 6 회)",
         lambda: run(PYG, [REPO / "scripts" / "fault_eval.py", "--model-dir", RUN / "onnx_fp16", "--out", RUN / "fault"]
                     + sum([["--period", p] for p in PERIODS], []), "fault"))

    def reports():
        rep = REPO / "reports" / REV
        rep.mkdir(parents=True, exist_ok=True)
        for f in (RUN / "eval_report.json", RUN / "eval_report_base_same_test.json", RUN / "compare.json",
                  RUN / "calibration.yaml", RUN / "model" / "train_info.json", RUN / "model" / "train_report.json",
                  REPO / "bundles" / REV / "manifest.json", DATA / "dataset_info.json",
                  RUN / "real_eval" / "real_eval.json", RUN / "fault" / "fault_eval.json"):
            if f.exists():
                shutil.copy2(f, rep / f.name)
    step("reports", "작은 보고서 → reports/%s (git 은 승인 뒤)" % REV, reports)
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
