#!/usr/bin/env bash
# 젯슨 최적화 측정 한 번에 (docs/08 §4 단계 2~3 · manual/07 §8). quicktest 를 한 번 통과한 젯슨에서 돌린다.
#   bash scripts/jetson_optimize.sh                  # CUDA 최적화 4 단계 + TensorRT 2 칸 (TensorRT 엔진 만들기 20~60 분)
#   TRT=0 bash scripts/jetson_optimize.sh            # CUDA 만 (약 15 분)
#   COMBOS=cuda:off,cuda:basic bash scripts/jetson_optimize.sh
# 조합마다 따로 된 프로세스라 세그폴트가 나도 다음 칸을 잰다. 운영(laya-edge·current·수집기)은 건드리지 않는다 —
# 메모리가 모자라면 멈추고 알려 준다(상주 laya-edge 를 잠시 멈출지는 담당자가 정한다).
# 끝나면 ~/jetson_optimize_<rev>_<시각>.tar 하나 → 그 파일만 돌려준다 (토큰·주소 없음).
set -uo pipefail

REV="${REV:-2026-11-30_r3-op17}"
M="${MODEL_DIR:-${MODELS:-/data/laya/models}/$REV}"
C="${CHECK_DIR:-$HOME/laya-check}"
N="${N:-30}"
TRT="${TRT:-1}"
COMBOS="${COMBOS:-cuda:off,cuda:basic,cuda:extended,cuda:all}"
[ "$TRT" = "1" ] && COMBOS="$COMBOS,tensorrt:off,tensorrt:all"
TRT_CACHE="${TRT_CACHE:-/data/laya/trt_cache/${REV}-opt}"
MIN_AVAIL_MB="${MIN_AVAIL_MB:-4000}"
STAMP="$(date +%m%d-%H%M)"
OUT="$C/optimize-$STAMP"
TAR="$HOME/jetson_optimize_${REV}_${STAMP}.tar"
REPO="$(cd "$(dirname "$0")/.." && pwd)"

if python -c 'import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)' 2>/dev/null; then :; else
  python() { python3 "$@"; }
fi
mkdir -p "$OUT" || exit 2
echo "== 1/4 상태 기록 → $OUT/env.txt"
{
  echo "measured_at: $(date '+%F %T %z')"
  echo "repo_commit: $(git -C "$REPO" log -1 --format='%h %s' 2>/dev/null)"
  echo "model_dir: $M"
  echo "combos: $COMBOS  n=$N  trt_cache=$TRT_CACHE"
  echo "--- nv_tegra_release"; cat /etc/nv_tegra_release 2>/dev/null || echo "(없음)"
  echo "--- python";            python --version 2>&1
  echo "--- onnxruntime";       python -c 'import onnxruntime as o; print(o.__version__, o.get_available_providers())' 2>&1
  echo "--- 전원 모드 (nvpmodel)"; sudo -n nvpmodel -q 2>/dev/null || nvpmodel -q 2>/dev/null || echo "(못 읽음 — 컨테이너면 호스트에서 'sudo nvpmodel -q' 를 따로 적어 준다)"
  echo "--- 클럭 (jetson_clocks)"; sudo -n jetson_clocks --show 2>/dev/null || echo "(못 읽음 — 호스트에서 'sudo jetson_clocks --show')"
  echo "--- free";              free -m
  echo "--- docker";            docker ps --format '{{.Names}}\t{{.Status}}' 2>/dev/null || echo "(docker 없음/권한 없음)"
} > "$OUT/env.txt" 2>&1
grep -E "onnxruntime|NV Power Mode|R35" "$OUT/env.txt" | head -4

[ -f "$M/laya.onnx" ] || { echo "  ⛔ 묶음이 없다: $M — 먼저 bash scripts/jetson_quicktest.sh"; exit 2; }
[ -f "$C/ref_pc_fp16.jsonl" ] || { echo "  ⛔ 실측 꾸러미가 없다: $C — 먼저 quicktest"; exit 2; }
AVAIL=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo 2>/dev/null)
if [ -n "$AVAIL" ] && [ "$AVAIL" -lt "$MIN_AVAIL_MB" ]; then
  echo "  ⛔ 여유 메모리 ${AVAIL} MB < ${MIN_AVAIL_MB} MB — 모델 하나가 약 3.3 GB 를 쓴다. 상주 laya-edge 를 잠시 멈춘 뒤 다시 (운영은 이 스크립트가 건드리지 않는다)"
  exit 3
fi
echo "  ✅ 여유 메모리 ${AVAIL:-?} MB"

echo "== 2/4 tegrastats 기록 시작"
TS_PID=""
if command -v tegrastats >/dev/null 2>&1; then
  tegrastats --interval 1000 --logfile "$OUT/tegrastats.log" & TS_PID=$!
else
  echo "  (tegrastats 없음 — 컨테이너면 호스트에서 따로 켜도 된다)"
fi
[ "$TRT" = "1" ] && { mkdir -p "$TRT_CACHE" 2>/dev/null || { sudo mkdir -p "$TRT_CACHE" && sudo chown "$USER" "$TRT_CACHE"; }; }

echo "== 3/4 조합별 측정 ($COMBOS, 행 $N) — TensorRT 첫 칸은 엔진을 만드느라 오래 걸린다"
( cd "$REPO" && python scripts/jetson_ort_matrix.py --model-dir "$M" --check-dir "$C" --n "$N" --combos "$COMBOS" \
    --trt-cache "$TRT_CACHE" --out "$OUT/ort_matrix.json" ) 2>&1 | tee "$OUT/ort_matrix.txt"
[ -n "$TS_PID" ] && kill "$TS_PID" 2>/dev/null

echo "== 4/4 결과 묶기 → $TAR"
tar -cf "$TAR" -C "$C" "$(basename "$OUT")" && ls -la "$TAR"
echo "이 파일 하나를 돌려준다. 운영 laya-edge 설정은 결과를 보고 학습 담당과 정한다 (docs/08 §4 단계 3)."
