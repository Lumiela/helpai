#!/usr/bin/env bash
# r6 학습 뒤: post_train_fp16 (학습 끝 기다림) → r4_probe → r5_probe → r6_probe. 로그 F:/helpai-train/logs/after_2026-12-07_r6.log
REV=2026-12-07_r6
L=F:/helpai-train/logs/after_$REV.log
cd /f/helpai-train/helpai-decision || exit 1
export PYTHONUTF8=1 HF_HOME='F:\helpai-train\hf-home' PYTHONUNBUFFERED=1
echo "$(date '+%F %T') post 시작(학습 끝 기다림)" >> $L
F:/helpai-train/.venv/Scripts/python.exe F:/helpai-train/post_train_fp16.py $REV data/dataset_r6 2026-12-04_r5 >> $L 2>&1
rc=$?; echo "$(date '+%F %T') post exit=$rc" >> $L
[ $rc -eq 0 ] || exit $rc
G=F:/helpai-train/.venv-gpu/Scripts/python.exe
$G scripts/r4_probe.py --model-dir runs/$REV/onnx_fp16 --out runs/$REV/r4_probe.json >> $L 2>&1; echo "$(date '+%F %T') r4_probe exit=$?" >> $L
$G scripts/r5_probe.py --model-dir runs/$REV/onnx_fp16 --out runs/$REV/r5_probe.json >> $L 2>&1; echo "$(date '+%F %T') r5_probe exit=$?" >> $L
$G scripts/r6_probe.py --model-dir runs/$REV/onnx_fp16 --calibration runs/$REV/calibration.yaml --out runs/$REV/r6_probe.json >> $L 2>&1; echo "$(date '+%F %T') r6_probe exit=$?" >> $L
mkdir -p reports/$REV && cp runs/$REV/r4_probe.json runs/$REV/r5_probe.json runs/$REV/r6_probe.json reports/$REV/ 2>/dev/null
echo "$(date '+%F %T') 끝" >> $L
