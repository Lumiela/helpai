#!/usr/bin/env bash
# plug-agent 확인 결과 한 번에 묶기 — 젯슨에서 단계 C(docs/01 §4 · docs/02 §6)를 해 본 뒤에 돌린다.
# 기록을 읽어 항목별 근거 표를 만들고, MAC·주소·이름·비밀을 가린 기록과 젯슨 상태를 tar 하나로 묶는다.
# 플러그·래치·전원에는 아무 명령도 보내지 않는다(읽기만). .env·plugs.yaml·secrets/ 는 넣지 않는다.
#
#   cd ~/helpai-plug
#   bash scripts/plug_check.sh                    # 기록 전체
#   bash scripts/plug_check.sh 2026-12-01         # 이 날짜(KST)부터의 기록만
#
# 끝나면 ~/plug_result_<날짜>.tar 하나가 남는다 → 그 파일만 돌려준다(Laya 결과 tar 와 같은 곳).
set -uo pipefail

SINCE="${1:-}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DATA="${DATA:-/data/plug-agent}"
STAMP="$(date +%F)"
C="${CHECK_DIR:-$HOME/plug-check}"
OUT_TAR="$HOME/plug_result_${STAMP}.tar"
PORT="${PORT:-8090}"

ok()   { echo "  ✅ $*"; }
bad()  { echo "  ❌ $*"; FAILS=$((FAILS + 1)); }
step() { echo; echo "== $*"; }
FAILS=0

case "$C" in ""|/|"$HOME"|"$HOME/") echo "CHECK_DIR 가 이상하다: $C"; exit 2 ;; esac
rm -rf "$C" && mkdir -p "$C/report"
cd "$REPO" || exit 2

step "1/4 젯슨·컨테이너 상태 → $C/env.txt"
{
  echo "checked_at: $(date '+%F %T %z')"
  echo "repo_commit: $(git -C "$REPO" log -1 --format='%h %s' 2>/dev/null)"
  echo "--- nv_tegra_release"; cat /etc/nv_tegra_release 2>/dev/null || echo "(없음 — 젯슨이 아님?)"
  echo "--- free";              free -m
  echo "--- df";                df -h "$DATA" 2>/dev/null || df -h /
  echo "--- docker ps";         docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}' 2>/dev/null || echo "(docker 권한 없음)"
  echo "--- compose ps";        docker compose ps 2>/dev/null || echo "(compose 못 읽음)"
  echo "--- plug-agent stats";  docker stats --no-stream --format '{{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}' plug-agent 2>/dev/null
  echo "--- health";            curl -s -m 5 "http://127.0.0.1:${PORT}/health" || echo "(응답 없음)"
  echo
  echo "--- 데이터 폴더 (이름만)"; sudo -n ls -la "$DATA" "$DATA/logs" 2>/dev/null || ls -la "$DATA" 2>/dev/null
} > "$C/env.txt" 2>&1
HEALTH=$(curl -s -m 5 "http://127.0.0.1:${PORT}/health" || true)
case "$HEALTH" in *'"ok":true'*) ok "화면 서버 응답: $HEALTH" ;; *) bad "화면 서버(:${PORT}/health)가 응답하지 않는다 — docker compose ps 확인" ;; esac
case "$HEALTH" in *'"locked":true'*) bad "화면 키(AGENT_UI_KEY)가 비어 있다 — .env 확인" ;; esac

step "2/4 기록으로 단계 C 근거 표 (plugagent report)"
ARGS=(python -m plugagent report --out /data/plug-agent/report)
[ -n "$SINCE" ] && ARGS+=(--since "$SINCE")
if docker compose ps --status running 2>/dev/null | grep -q plug-agent; then
  docker compose exec -T plug-agent "${ARGS[@]}" > "$C/report_stdout.txt" 2>&1
else
  echo "  (plug-agent 가 멈춰 있어 같은 이미지로 한 번 돌린다)"
  docker compose run --rm --no-deps plug-agent "${ARGS[@]}" > "$C/report_stdout.txt" 2>&1
fi
RC=$?
if [ $RC -ne 0 ]; then
  bad "report 실패 (코드 $RC) — $C/report_stdout.txt"
else
  # 컨테이너가 root 로 쓴 파일을 내 폴더로. 가린 결과(summary·checks·events)만 가져온다.
  for f in summary.txt checks.json events.jsonl; do
    sudo -n cat "$DATA/report/$f" > "$C/report/$f" 2>/dev/null || cat "$DATA/report/$f" > "$C/report/$f" 2>/dev/null \
      || docker compose exec -T plug-agent cat "/data/plug-agent/report/$f" > "$C/report/$f" 2>/dev/null
  done
  [ -s "$C/report/summary.txt" ] && ok "근거 표 만들었음" || bad "결과 파일을 못 가져옴 ($DATA/report)"
fi

step "3/4 비밀이 섞이지 않았는지 (보내기 전 마지막 확인)"
LEAK=0
if [ -f "$REPO/.env" ]; then
  while IFS='=' read -r k v; do
    v="${v%\"}"; v="${v#\"}"; v="${v%\'}"; v="${v#\'}"
    case "$k" in MQTT_PASSWORD|AGENT_UI_KEY|SITE_WIFI_PASS) ;; *) continue ;; esac
    [ ${#v} -ge 4 ] || continue
    if grep -rqF -- "$v" "$C" 2>/dev/null; then bad "$k 값이 결과에 들어 있다 — 보내지 말고 학습 담당에게"; LEAK=1; fi
  done < <(grep -E '^[A-Z_]+=' "$REPO/.env" 2>/dev/null)
fi
[ $LEAK -eq 0 ] && ok "결과 폴더에 .env 의 비밀 값 없음"

step "4/4 결과 묶기 → $OUT_TAR"
rm -f "$OUT_TAR"
if [ $LEAK -ne 0 ]; then
  echo "  ⛔ 비밀 값이 들어 있어 묶지 않았다 — $C 를 지우고 학습 담당에게 알린다"
else
  tar -cf "$OUT_TAR" -C "$(dirname "$C")" "$(basename "$C")" && ok "$(du -h "$OUT_TAR" | cut -f1) $OUT_TAR"
fi

echo
[ -s "$C/report/summary.txt" ] && cat "$C/report/summary.txt"
echo
if [ $LEAK -ne 0 ]; then echo "결과: ⛔ 비밀 값 섞임 — 결과 tar 를 만들지 않았다. 보내지 말고 학습 담당에게 알린다"; exit 3
elif [ $FAILS -eq 0 ]; then echo "결과: ✅ 묶기 끝 — $OUT_TAR 를 돌려준다"
else echo "결과: ❌ 문제 $FAILS 건 — 그래도 $OUT_TAR 를 돌려준다"; fi
