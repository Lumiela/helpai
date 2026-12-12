#!/usr/bin/env bash
# 학습 진행 화면(127.0.0.1:8099)을 일정 간격으로 캡처하고, 같은 시각의 학습 로그 끝·GPU 상태를 글로 남긴다 (velog 기록용).
#   bash capture_monitor.sh <rev> [간격초=1200]
# 후속 단계 상태(logs/post_<rev>.json)가 '끝' 또는 '멈춤'이 되면 마지막으로 한 번 찍고 끝낸다.
REV="$1"; EVERY="${2:-1200}"
OUT="/c/Users/PHANTOM/Desktop/shelly plug/docs/velog/images/_원본/$REV"
SHOOT="/c/Users/PHANTOM/Desktop/shelly plug/docs/velog/_figsrc/shoot.mjs"
mkdir -p "$OUT"
shot() {
  local ts; ts=$(date +%m%d-%H%M)
  local win; win=$(cygpath -m "$OUT/monitor-$ts.png")
  printf '[{"url":"http://127.0.0.1:8099/","out":"%s","width":1180,"height":1000,"selector":"body","wait":2500}]' "$win" > "$OUT/.job.json"
  node "$SHOOT" "$OUT/.job.json" >/dev/null 2>&1
  {
    echo "# $(date '+%Y-%m-%d %H:%M:%S') $REV"
    echo "## 학습 로그 끝"; tr '\r' '\n' < "/f/helpai-train/logs/train_$REV.log" | grep -v '^$' | tail -n 6
    echo "## GPU"; nvidia-smi --query-gpu=memory.used,utilization.gpu,temperature.gpu --format=csv,noheader
    echo "## 후속 단계"; cat "/f/helpai-train/logs/post_$REV.json" 2>/dev/null
  } > "$OUT/record-$ts.txt"
  rm -f "$OUT/.job.json"
}
while true; do
  shot
  if grep -q '"message": "\(끝\|멈춤\)' "/f/helpai-train/logs/post_$REV.json" 2>/dev/null; then
    echo "done"; exit 0
  fi
  sleep "$EVERY"
done
