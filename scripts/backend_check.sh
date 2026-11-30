#!/usr/bin/env bash
# 백엔드 담당자용 점검 — docs/03_백엔드_검토_안내.md §5. 저장소 안에 가상환경(.venv-check)을 만들고
# scripts/backend_check.py 를 부른다. 시스템 파이썬·젯슨·서버 설정은 건드리지 않는다.
#
#   git clone -b plug_agent https://github.com/Lumiela/helpai.git helpai-plug && cd helpai-plug
#   bash scripts/backend_check.sh                 # 1. 코드 시험만 (계정 없이)
#   cp scripts/backend_check.env.example scripts/backend_check.env && chmod 600 scripts/backend_check.env
#   (값 채우기) && bash scripts/backend_check.sh  # 1 + 2. 브로커 시험(가짜 플러그)
#
# 파이썬 3.10 이상이 없고 docker 가 있으면 python:3.12-slim 컨테이너 안에서 같은 일을 한다(--network host).
# 결과: _check/plug_backend_check_<날짜>.txt — 이 파일만 돌려준다.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

pick_python() {
  for p in python3 python; do
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      echo "$p"; return 0
    fi
  done
  return 1
}

if [ -z "${IN_DOCKER:-}" ] && ! PY=$(pick_python); then
  if command -v docker >/dev/null 2>&1; then
    echo "파이썬 3.10+ 없음 → docker(python:3.12-slim) 안에서 돌린다"
    exec docker run --rm --network host -e IN_DOCKER=1 -v "$REPO":/src -w /src python:3.12-slim \
      bash scripts/backend_check.sh "$@"
  fi
  echo "파이썬 3.10 이상이나 docker 가 필요하다"; exit 2
fi
PY=${PY:-python3}

VENV="$REPO/.venv-check"
[ -n "${IN_DOCKER:-}" ] && VENV="/tmp/venv-check"
if [ ! -d "$VENV" ]; then
  echo "가상환경 만들기: $VENV"
  "$PY" -m venv "$VENV"
fi
if [ -x "$VENV/bin/python" ]; then VPY="$VENV/bin/python"; else VPY="$VENV/Scripts/python.exe"; fi   # Windows Git Bash
"$VPY" -m pip install -q --disable-pip-version-check -r agent/requirements.txt

ENVF="$REPO/scripts/backend_check.env"
if [ -f "$ENVF" ] && [ -z "${IN_DOCKER:-}" ]; then
  perm=$(stat -c %a "$ENVF" 2>/dev/null || echo "")
  case "$perm" in ""|600|400) ;; *) echo "주의: $ENVF 권한 $perm — chmod 600 권장" ;; esac
fi
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8
exec "$VPY" scripts/backend_check.py "$@"
