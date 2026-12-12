#!/usr/bin/env bash
# 네이버 서버에 집 PC 작업용 폴더 만들기 (2026-12-01).
#   집 PC: Get-Content tools\server_workdir_setup.sh | ssh navercube@<서버> bash -s
# 만드는 것은 ~/laya-work 아래뿐이다. /data(운영 compose·api·수집기·plug-agent·DB)와 컨테이너는 건드리지 않는다.
set -euo pipefail
W="$HOME/laya-work"
mkdir -p "$W"/{snapshots,scripts,results,tmp}

cat > "$W/README.md" <<'EOF'
# laya-work — 집 PC(Laya 학습 담당) 작업 폴더

이 폴더 밖은 운영이다. 여기서 하는 일은 이 폴더 안에서만 한다.

| 폴더 | 쓰임 |
|---|---|
| `snapshots/<날짜>/` | 운영 로그를 **복사만** 해 둔 것 (수집기 shadow, plug-agent) — 원본은 그대로 |
| `scripts/` | 이 폴더용 스크립트 (`snapshot_logs.sh` 등) |
| `results/` | 여기서 만든 요약·보고 |
| `tmp/` | 지워도 되는 것 |

지키는 것
- `/data` 아래(운영 compose·.env·api·collector·plug-agent·influxdb·mosquitto)는 읽기만 한다. 고치거나 지우거나 옮기지 않는다.
- `docker` 로 운영 컨테이너를 멈추거나 다시 띄우지 않는다. `docker ps`·`docker logs` 보기만.
- 비밀(.env·토큰·플러그 암호)은 이 폴더에 복사하지 않는다.
- 디스크: 이 폴더가 1 GB 를 넘으면 오래된 snapshots 부터 지운다.
EOF

cat > "$W/scripts/snapshot_logs.sh" <<'EOF'
#!/usr/bin/env bash
# 운영 로그를 ~/laya-work/snapshots/<오늘>/ 로 복사(읽기만). 원본은 건드리지 않는다.
set -euo pipefail
D="$HOME/laya-work/snapshots/$(TZ=Asia/Seoul date +%F)"
mkdir -p "$D"
cp -p /data/tools/collector/logs/shadow-*.jsonl "$D/" 2>/dev/null || echo "수집기 로그 없음"
cp -p /data/tools/plug-agent/logs/plug-*.jsonl "$D/" 2>/dev/null || echo "plug-agent 로그 없음"
ls -la "$D"
du -sh "$HOME/laya-work"
EOF
chmod 755 "$W/scripts/snapshot_logs.sh"
chmod 700 "$W"

echo "== 만든 것"
find "$W" -maxdepth 2 | sort
echo "== 운영 쪽은 그대로 (보기만)"
ls -ld /data /data/tools /data/tools/collector/logs /data/tools/plug-agent/logs
