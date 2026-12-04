#!/usr/bin/env bash
# 젯슨 GPU 실측 한 번에 — manual/05 체크리스트 ②~⑤ 를 차례로 돌리고 결과 tar 를 만든다 (manual/07).
# 운영(current 링크·laya-edge·수집기·서버)은 건드리지 않는다. 묶음을 /data/laya/models/<rev> 에 풀기만 한다.
#
# 먼저 할 것(한 번만): manual/05 §4 — ~/laya-gpu venv + Jetson Zoo onnxruntime-gpu 휠
#   source ~/laya-gpu/bin/activate
#   bash scripts/jetson_quicktest.sh                 # MYBOX 에서 받은 tar 두 개가 /data/laya/incoming/ 에 있을 때
#   bash scripts/jetson_quicktest.sh ~/Downloads     # 다른 폴더에 받았을 때
#   TRT=1 bash scripts/jetson_quicktest.sh           # TensorRT 도 (엔진 만들기에 20~60 분)
#
# 끝나면 ~/jetson_result_<rev>.tar 하나가 남는다 → 그 파일만 돌려준다.
set -uo pipefail

# 2026-12-01: r3 와 같은 가중치를 opset 17 · IR 9 로 다시 내보낸 묶음 — 젯슨 onnxruntime 1.16 이 그래프 최적화를 켠 채 읽는다
# (원래 r3 묶음은 IR 10 이라 1.16 이 못 읽었다 · reports/2026-11-30_r3/jetson). 원래 것을 재려면 REV=2026-11-30_r3
REV="${REV:-2026-11-30_r3-op17}"
case "$REV" in
  2026-11-30_r3-op17) BUNDLE_SHA="e6048ef063aff34f26b4cc53c0e4e7c1c9e54d68f6265decf276c1ad2cef7bc0"
                      KIT_SHA="2d19d1e1dd2e1d7a7141b4fd3b0afb69d012ac40008654e84095ea523d74dfc2" ;;
  # 2026-12-05: r5 = 히터 · 가습 질문 추가(질문 7 개, FEATURE_VERSION 6). 재려면 REV=2026-12-04_r5 — 수집기 판 6 이미지 전에는 운영에 걸지 않는다
  2026-12-04_r5)      BUNDLE_SHA="424936f7d2d5add5259ae312f06d35d7103e6750a4d7a7698aebc2ca4e130574"
                      KIT_SHA="dc67c5df0c62ea3376ab46ece62330e9fa628685efe6c4f51ca3b63e23f5ee95" ;;
  2026-12-03_r4b)     BUNDLE_SHA="fe8d1b90d50c66526aa04b4ccfeb763aeffd2b12e9e209830e54fbf4755fafe3"
                      KIT_SHA="39a09cac9989dac4533a705be66f3c25de23beeead97db96323b563be3925284" ;;
  2026-11-30_r3)      BUNDLE_SHA="97ea80b62b52b15c5cf3dfb07619d2803d1f35124e1b5b29bd110e6dda6436fd"
                      KIT_SHA="b5494a50368eb4f8b0eb2f6f6efc53c503929bdf76c1e597430f58ad70f8290e" ;;
  *) BUNDLE_SHA="${BUNDLE_SHA:?REV=$REV 의 BUNDLE_SHA 를 주어야 한다}"; KIT_SHA="${KIT_SHA:?KIT_SHA 도}" ;;
esac
# 컨테이너 안처럼 python 이 2.7 이면 python3 을 쓴다 (11-30 담당자 실측에서 막힌 곳)
if python -c 'import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)' 2>/dev/null; then :; else
  python() { python3 "$@"; }
fi
INCOMING="${1:-/data/laya/incoming}"
MODELS="${MODELS:-/data/laya/models}"
M="$MODELS/$REV"
C="${CHECK_DIR:-$HOME/laya-check}"
OUT_TAR="$HOME/jetson_result_${REV}.tar"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
TRT="${TRT:-0}"

ok()   { echo "  ✅ $*"; }
bad()  { echo "  ❌ $*"; FAILS=$((FAILS + 1)); }
step() { echo; echo "== $*"; }
die()  { echo "  ⛔ $* — 여기서 멈춘다 (manual/04 젯슨 GPU · manual/05 §13)"; exit 2; }
FAILS=0

mkdir -p "$C"
ENV_LOG="$C/env.txt"

step "1/7 젯슨 상태 기록 → $ENV_LOG"
{
  echo "measured_at: $(date '+%F %T %z')"
  echo "repo_commit: $(git -C "$REPO" log -1 --format='%h %s' 2>/dev/null)"
  echo "--- nv_tegra_release";  cat /etc/nv_tegra_release 2>/dev/null || echo "(없음 — 젯슨이 아님?)"
  echo "--- python";            python --version 2>&1; command -v python
  echo "--- cudnn/tensorrt";     dpkg -l 2>/dev/null | grep -E 'libcudnn8 |tensorrt ' || echo "(dpkg 에 없음)"
  echo "--- nvpmodel";           sudo -n nvpmodel -q 2>/dev/null || nvpmodel -q 2>/dev/null || echo "(nvpmodel 못 읽음)"
  echo "--- free";               free -m
  echo "--- df";                 df -h "$MODELS" 2>/dev/null || df -h /
  echo "--- docker";             docker ps --format '{{.Names}}\t{{.Status}}' 2>/dev/null || echo "(docker 없음/권한 없음)"
} > "$ENV_LOG" 2>&1
grep -q "R35" /etc/nv_tegra_release 2>/dev/null && ok "L4T R35 (JetPack 5)" || bad "L4T R35 가 아니다 — $(head -c 60 /etc/nv_tegra_release 2>/dev/null)"
python -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 8) else 1)' && ok "Python 3.8" || bad "Python 이 3.8 이 아니다 ($(python --version 2>&1)) — venv 를 켰는가?"
AVAIL=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo 2>/dev/null)
if [ -z "$AVAIL" ]; then bad "여유 메모리를 못 읽음 (/proc/meminfo)"
elif [ "$AVAIL" -ge 2500 ]; then ok "여유 메모리 ${AVAIL} MB"
else bad "여유 메모리 ${AVAIL} MB (< 2,500) — 쉬는 컨테이너가 있는지 env.txt 확인"; fi

step "2/7 onnxruntime-gpu"
PROV=$(python -c 'import onnxruntime as o; print(o.__version__, ",".join(o.get_available_providers()))' 2>&1) \
  || die "onnxruntime 을 못 불러온다: $PROV — manual/05 §4 휠 설치"
echo "onnxruntime: $PROV" >> "$ENV_LOG"
echo "  $PROV"
case "$PROV" in *CUDAExecutionProvider*) ok "CUDA 실행 제공자 있음" ;; *) die "CUDAExecutionProvider 가 없다 (PyPI 판이면 GPU 를 못 씀)" ;; esac
case "$PROV" in *TensorrtExecutionProvider*) HAS_TRT=1 ;; *) HAS_TRT=0 ;; esac

step "3/7 받은 파일 해시 ($INCOMING)"
BT="$INCOMING/${REV}.tar"; KT="$INCOMING/${REV}_jetson_check.tar"
[ -f "$BT" ] || die "$BT 없음 — MYBOX 1_배포_필수 에서 받은 tar 를 이 폴더에"
[ -f "$KT" ] || die "$KT 없음"
[ "$(sha256sum "$BT" | cut -d' ' -f1)" = "$BUNDLE_SHA" ] && ok "묶음 해시 일치" || die "묶음 해시 불일치 — 다시 받는다"
[ "$(sha256sum "$KT" | cut -d' ' -f1)" = "$KIT_SHA" ]    && ok "꾸러미 해시 일치" || die "꾸러미 해시 불일치 — 다시 받는다"

step "4/7 풀기 ($M · $C) — current 링크는 그대로"
if [ ! -f "$M/manifest.json" ]; then
  if [ -w "$MODELS" ]; then tar -xf "$BT" -C "$MODELS"; else sudo mkdir -p "$MODELS" && sudo tar -xf "$BT" -C "$MODELS"; fi
fi
(cd "$M" && sha256sum -c --quiet SHA256SUMS) && ok "묶음 안 파일 해시 OK" || die "묶음 안 SHA256SUMS 불일치"
grep -q '"fp16"' "$M/manifest.json" && ok "precision fp16, revision $REV" || bad "manifest 가 fp16 이 아니다"
tar -xf "$KT" -C "$C" --strip-components=1 && ok "꾸러미 → $C"

step "5/7 키트 시험 (Python 3.8)"
cd "$REPO" || die "저장소 폴더 $REPO"
python -m unittest tests.test_onnx_sequence > "$C/unittest.txt" 2>&1 && ok "tests.test_onnx_sequence OK" \
  || { tail -5 "$C/unittest.txt"; bad "시험 실패 — $C/unittest.txt"; }

TEG_PID=""
start_teg() { command -v tegrastats >/dev/null && { tegrastats --interval 1000 > "$C/tegrastats_$1.log" 2>&1 & TEG_PID=$!; }; }
stop_teg()  { [ -n "$TEG_PID" ] && kill "$TEG_PID" 2>/dev/null; TEG_PID=""; }
trap stop_teg EXIT

step "6/7 실측 A — CUDA (필수, 약 10 분)"
start_teg cuda
python edge/gpu_bench.py --model-dir "$M" --providers cuda,cpu --rows "$C/test200.jsonl" --n 50 --out "$C/bench_cuda.json" \
  && ok "지연 p95 < 2 s · 실패 0" || bad "bench_cuda 판정 미달 — $C/bench_cuda.json"
python -m helpai_decide predict --onnx-dir "$M" --providers cuda,cpu --data "$C/test200.jsonl" --out "$C/pred_jetson_cuda.jsonl" \
  > "$C/predict_cuda.log" 2>&1 || bad "predict 실패 — $C/predict_cuda.log"
python -m helpai_decide compare --a "$C/ref_pc_fp16.jsonl" --b "$C/pred_jetson_cuda.jsonl" > "$C/compare_cuda.txt" 2>&1 \
  && ok "집 PC 와 일치 ≥ 0.97" || bad "집 PC 와 일치 미달 — $C/compare_cuda.txt"
tail -1 "$C/compare_cuda.txt"
stop_teg

if [ "$TRT" = "1" ] && [ "$HAS_TRT" = "1" ]; then
  step "6b 실측 B — TensorRT (선택, 첫 엔진 만들기 20~60 분)"
  TC="/data/laya/trt_cache/$REV"; mkdir -p "$TC" 2>/dev/null || { sudo mkdir -p "$TC" && sudo chown "$USER" "$TC"; }
  start_teg trt
  python edge/gpu_bench.py --model-dir "$M" --providers tensorrt,cuda,cpu --trt-cache "$TC" --rows "$C/test200.jsonl" --n 5 --out "$C/bench_trt_build.json" > /dev/null 2>&1
  python edge/gpu_bench.py --model-dir "$M" --providers tensorrt,cuda,cpu --trt-cache "$TC" --rows "$C/test200.jsonl" --n 50 --out "$C/bench_trt.json" \
    && ok "TensorRT p95 < 2 s" || bad "TensorRT 판정 미달 (선택 항목)"
  python -m helpai_decide predict --onnx-dir "$M" --providers tensorrt,cuda,cpu --trt-cache "$TC" --data "$C/test200.jsonl" --out "$C/pred_jetson_trt.jsonl" > "$C/predict_trt.log" 2>&1
  python -m helpai_decide compare --a "$C/ref_pc_fp16.jsonl" --b "$C/pred_jetson_trt.jsonl" > "$C/compare_trt.txt" 2>&1 \
    && ok "TensorRT 일치 ≥ 0.97" || bad "TensorRT 일치 미달 (선택 항목)"
  stop_teg
elif [ "$TRT" = "1" ]; then
  echo "  (TensorRT 실행 제공자가 없어 건너뜀)"
fi

step "7/7 결과 묶기 → $OUT_TAR"
python - "$C" <<'EOF' | tee "$C/summary.txt" || bad "적재 뒤 여유 메모리 < 1,024 MB 또는 못 읽음 — summary.txt"
import json, sys, pathlib
c = pathlib.Path(sys.argv[1])
p = c / "bench_cuda.json"
avail = json.loads(p.read_text(encoding="utf-8")).get("memory_after", {}).get("available_mb") if p.exists() else None
print("적재 뒤 장비 여유 메모리: %s MB — %s" % (avail, "✅ ≥ 1024" if avail is not None and avail >= 1024 else "❌"))
for name in ("bench_cuda.json", "bench_trt.json"):
    p = c / name
    if not p.exists():
        continue
    b = json.loads(p.read_text(encoding="utf-8"))
    L, ma = b.get("latency_ms", {}), b.get("memory_after", {})
    print("%-15s providers=%s load=%ss cold=%sms p50=%s p95=%s max=%s fails=%s nan=%s avail_after=%sMB"
          % (name, ",".join(x.replace("ExecutionProvider", "") for x in b.get("providers_used", [])),
             b.get("load_s"), b.get("cold_ms"), L.get("p50"), L.get("p95"), L.get("max"),
             b.get("fails"), b.get("nan"), ma.get("available_mb")))
sys.exit(0 if avail is not None and avail >= 1024 else 1)
EOF
(cd "$C" && tar -cf "$OUT_TAR" env.txt summary.txt unittest.txt bench_*.json compare_*.txt predict_*.log pred_jetson_*.jsonl $(ls tegrastats_*.log 2>/dev/null))
echo
if [ "$FAILS" = "0" ]; then
  echo "결과: ✅ 모두 통과 — $OUT_TAR 를 돌려준다. 다음은 manual/03 §5 (GPU 판 laya-edge), 띄우기는 학습 담당과 상의 뒤."
else
  echo "결과: ❌ 미달 ${FAILS} 건 — 그래도 $OUT_TAR 를 그대로 돌려준다 (판정은 manual/05 §11)."
fi
exit "$FAILS"
