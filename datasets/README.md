# 학습 데이터셋 보관 (회차별)

학습에 실제로 넣은 데이터셋을 회차마다 gzip 으로 묶어 둔다. 원본은 `data/<폴더>/` 에 있고 `data/` 는 git 에서 빠지므로(.gitignore),
여기가 git 안의 유일한 사본이다. 폴더 이름은 `runs/` · `reports/` · `logs/train_<회차>.log` 의 회차 이름과 같다.

- 압축: gzip -9, 파일 이름·시각 없이 → 같은 원본이면 같은 바이트
- 묶기: `python scripts/pack_datasets.py` — `data/` 에 원본이 모두 있을 때 아래 폴더와 목록을 통째로 다시 만든다(빠진 원본이 있으면 멈춤)
- `MANIFEST.json`: 파일마다 원본 경로 · 줄 수 · 원본 바이트 · 원본 sha256 · 압축 바이트 · 압축 sha256 · `stored`(`gzip` = 여기서 압축 → 풀어서 원본, `copy` = 원본이 이미 `.gz` 라 그대로 둠)
- `SHA256SUMS`: 원본 sha256 (`data/` 기준 경로). 풀어 둔 뒤 `helpai-decision` 에서 `sha256sum -c datasets/SHA256SUMS`
- `<회차>/dataset_info.json`: 데이터셋을 만들 때 나온 통계·라벨 분포 그대로 (`reports/<회차>/` 의 것과 같다)
- 행 하나 = `*.jsonl` 의 학습 예 (`state` 문장 + 질문별 정답), 같은 줄 번호의 `*.meta.jsonl` = 그 행의 출처(합성 · 리플레이, 시나리오, 원래 스냅숏)

## 회차 한눈에

| 회차 (폴더) | 원본 폴더 | train / val / test 행 | 합성 · 리플레이 | FEATURE_VERSION | 질문 판 sha256 앞 12 | 만든 설정 | 원본 크기 | 압축 |
|---|---|---|---|---|---|---|---|---|
| trial | `data/trial` | 1,280 / 200 / – | – | – | – | `../training_trial.yaml` 시험 학습용 | 4.3 MB | 0.1 MB |
| 2026-11-28_r1 | `data/dataset` | 15,922 / 1,992 / 2,086 | 20,000 · 0 | 3 | 738f58db4088 | `configs/dataset.yaml` (당시 판) | 69 MB | 2.3 MB |
| 2026-11-29_r2 | `data/dataset_r2` | 17,529 / 2,179 / 2,292 | 22,000 · 0 | 3 | 738f58db4088 | `configs/dataset.yaml` (당시 판) | 75 MB | 2.5 MB |
| 2026-11-30_r3 | `data/dataset_r3` | 19,969 / 2,459 / 2,572 | 25,000 · 0 | 4 | 1a94093217a9 | `configs/dataset.yaml` (당시 판) | 95 MB | 3.0 MB |
| 2026-12-03_r4 | `data/dataset_r4` | 27,733 / 3,236 / 3,365 | 30,500 · 3,834 | 5 | 7949aa4c0276 | `configs/dataset_r4.yaml` | 138 MB | 4.1 MB |
| 2026-12-03_r4b | `data/dataset_r4b` | 27,733 / 3,236 / 3,365 | 30,500 · 3,834 | 5 | 7949aa4c0276 | `configs/dataset_r4b.yaml` (train 리플레이 반사실 보강) | 138 MB | 4.2 MB |
| 2026-12-04_r5 | `data/dataset_r5` | 34,101 / 4,066 / 4,167 | 38,500 · 3,834 | 6 | d470d78ce296 | `configs/dataset_r5.yaml` (히터 · 가습 · 문) | 229 MB | 6.2 MB |
| 2026-12-07_r6 | `data/dataset_r6` | 41,305 / 4,991 / 5,038 | 47,500 · 3,834 | 7 | 641fae86fa55 | `configs/dataset_r6.yaml` (목표 추종 · 히터 PWM) | 338 MB | 9.1 MB |

- r1 ~ r3 은 같은 `configs/dataset.yaml` 을 회차마다 고쳐 썼다. 그 회차의 설정은 그때 커밋을 본다(`git log -- configs/dataset.yaml`).
- r4 · r4b 는 val · test 가 바이트까지 같고, train 만 리플레이 행의 반사실 보강으로 다르다.
- r6 은 이 묶음을 만든 2026-12-07 에 학습이 돌고 있었다(`logs/train_2026-12-07_r6.log`). 학습 로그의 행 수(train 41,305 · val 4,991)는 이 데이터셋과 같다.
- r6 은 저장소 코드(2851207) + `configs/dataset_r6.yaml` + `raw/r4_cube001_1103_1203.csv` 로 다시 만들면 6 파일 모두 sha256 이 같다(12-07 확인).

## 원천 — `raw/` (서버 InfluxDB 에서 내보낸 1 분 CSV, 원래 자리 `data/raw/`)

| 파일 | 줄 | 기간 · 내용 | 쓰는 곳 |
|---|---|---|---|
| `r4_cube001_1103_1203.csv` | 39,209 | CUBE001 11-03 ~ 12-03, 열 15 (조도계 두 개 · 오류값 분리) | r4 ~ r6 리플레이 행 (`configs/dataset_r4*.yaml` · `dataset_r5.yaml` · `dataset_r6.yaml`), `scripts/r4_probe.py` |
| `r4_export.log` | 9 | 위 CSV 를 만든 `scripts/export_r4.py` 기록 | – |
| `period_B_20261103_1119.csv` | 23,326 | CUBE001 11-03 ~ 11-19 | 실데이터 · 고장 주입 평가 (`scripts/real_eval.py` · `fault_eval.py` · `c1_candidates.py`) |
| `period_C_20261123_1129.csv` | 7,566 | CUBE001 11-23 ~ 11-29 | 위와 같음 |
| `light_check.csv` | 56,707 | CUBE001 · CUBE002 LED · 조도, 09-23 부터 | 조명 확인 (`configs/light_check.yaml`) |
| `check_1day_20261128.csv` | 1,441 | CUBE001 하루 (11-28) | 내보내기 점검 |

- 압축 9.4 MB → 0.9 MB. 시각은 UTC, 센서 값만 있다(토큰 · 주소 없음).
- r1 ~ r3 은 합성 행만이라 원천이 필요 없다.

## 운영 DB · 재생 결과 — `hw/` (원래 자리 `data/hw/`, 학습 데이터셋에는 안 들어감)

r5 히터 · 가습 실측 재생(`reports/2026-12-06_hw/`)과 히터 · 가습 운영 확인에 쓴 서버 DB 덤프와 분마다 결과. `scripts/hw_replay.py` · `scripts/hw_switch_gate.py` 의 입력 · 출력.

| 파일 | 저장 | 줄 | 내용 |
|---|---|---|---|
| `db_1130_1206.csv.gz` | copy | 194,257 | InfluxDB CUBE001 1 분 집계(긴 형식 time · agg · field · value), 11-29 22:00 ~ 12-07 00:00 KST — `hw_replay.py run --db` |
| `db_1206_1207.csv.gz` | copy | 29,121 | 같은 형식, 12-06 18:00 KST 부터 (12-07 12:54 에 받음) |
| `power_1206_1207.csv.gz` | copy | 20,209 | 장치별 전력 1 분 max, 같은 기간 |
| `wx_1207_1208.csv.gz` | copy | 35,841 | 긴 형식 time · field · value — 온습도(센서별 포함) · 팬 · LED · 히터 · 가습 · 플러그 전력, 12-07 00:01 ~ 12-08 20:37 KST |
| `replay_1130_1206_rows.jsonl.gz` | gzip | 8,963 | 위 DB 전체 재생의 분마다 규칙 · r5 답 (`--rows`) |
| `replay_full.log.gz` | gzip | – | 그 재생 진행 기록 |
| `seg_gpu.json.gz` · `seg_gpu_rows.jsonl.gz` | gzip | 28 | 12-06 28 분 구간, r5 묶음 CUDA |
| `seg_ort116.log.gz` · `seg_ort116_rows.jsonl.gz` | gzip | 28 | 같은 구간, onnxruntime 1.16 CPU |

- 원본 10.4 MB → 1.2 MB (`.csv.gz` 네 개는 이미 압축이라 그대로). 시각 · 센서 · 전력 값과 모델 답뿐, 토큰 · 주소 없음.
- `data/hw/` 는 운영 확인이 이어지며 파일이 늘 수 있다. 여기는 12-07 13:56 의 사본에 12-12 `wx_1207_1208` 을 더한 것.

## shadow 수집기 기록 — `shadow/naver/` (원래 자리 `data/shadow/naver/`, 학습 데이터셋에는 안 들어감)

네이버 서버를 읽기만 하는 수집기(`helpai_decide/collector.py`, 젯슨 `jetson-01`)가 남긴 하루 파일을 서버에서 scp 로 받은 사본. 파일 이름의 날짜는 KST 하루.
`scripts/laya_ctl_report.py` · `laya_ops_report.py` · `teacher_fidelity.py` · `hw_replay.py --shadow` 의 입력.

| 파일 | 줄 · 기간 | 내용 |
|---|---|---|
| `shadow-YYYY-MM-DD.jsonl.gz` 12 개 | 11-30 09:40 ~ 12-11 23:59 KST, 하루 약 1,430 줄(1 분) | 수집기 판 4, **12-08 19:19 KST 부터 판 7(r6)** (`feature_version`) — 스냅숏 · 상태 문장 · 기준 판단 · autoctl 이 한 것 · 모델 답 |
| `plug-YYYY-MM-DD.jsonl.gz` 13 개 | 11-30 ~ 12-11 KST, 12-08 까지 하루 약 1,430 줄(11-30 은 335 줄) | 큐브 전원 플러그 상태 · 전력 · 경보(plug-agent) |

- 원본 62.5 MB → 3.0 MB. 센서 · 판단 · 전력 값뿐, 토큰 · URL · 주소 없음.
- `plug-2026-12-01_pm` 은 같은 날 오후를 따로 받은 것.
- 2026-12-12 에 서버에서 다시 받아 `shadow-2026-12-07` · `plug-2026-12-03` · `plug-2026-12-07` 을 일부 하루 → 하루 전체로 바꾸고 12-08 ~ 12-11 을 더했다(서버 원본과 sha256 같음).
- `plug` 는 12-09 17:47 뒤로 거의 없다(12-10 11 줄 · 12-11 6 줄, 서버 원본이 그렇다). 큐브의 마지막 보고는 12-11 13:41 KST 라, 그 뒤 `shadow` 줄은 큐브가 끊긴 상태의 기록이다.
- 12-12 기록은 큐브가 끊긴 뒤라 넣지 않았다.

## 젯슨 자원 기록 — `jetson/` (원래 자리 `data/jetson/`)

| 파일 | 줄 | 내용 |
|---|---|---|
| `tegra_1s_1201.log.gz` | 298 | 12-01 `tegrastats` 1 s 간격 5 분 |
| `tegra_100ms_1201.log.gz` | 1,790 | 같은 날 0.1 s 간격 3 분 |

정리한 것은 `reports/2026-11-30_r3/jetson/RESOURCE_1201.md`, 다시 정리하려면 `scripts/tegrastats_summary.py`.

## 풀기

```bash
# helpai-decision 에서 — 회차 하나를 data/ 아래 원래 폴더로 푼다 (예: r5)
mkdir -p data/dataset_r5
for f in datasets/2026-12-04_r5/*.jsonl.gz; do gzip -dc "$f" > "data/dataset_r5/$(basename "$f" .gz)"; done
cp datasets/2026-12-04_r5/dataset_info.json data/dataset_r5/
# 원천 (r4 ~ r6 을 다시 만들거나 실데이터 평가할 때)
mkdir -p data/raw
for f in datasets/raw/*.gz; do gzip -dc "$f" > "data/raw/$(basename "$f" .gz)"; done
# 운영 DB · 재생 결과 — .csv.gz 는 원래도 gzip 이라 그대로 복사, 나머지는 푼다
mkdir -p data/hw
cp datasets/hw/*.csv.gz data/hw/
for f in datasets/hw/*.gz; do case "$f" in *.csv.gz) ;; *) gzip -dc "$f" > "data/hw/$(basename "$f" .gz)";; esac; done
# shadow 수집기 기록
mkdir -p data/shadow/naver
for f in datasets/shadow/naver/*.gz; do gzip -dc "$f" > "data/shadow/naver/$(basename "$f" .gz)"; done
# 젯슨 자원 기록
mkdir -p data/jetson
for f in datasets/jetson/*.gz; do gzip -dc "$f" > "data/jetson/$(basename "$f" .gz)"; done
sha256sum -c datasets/SHA256SUMS --ignore-missing
```

PowerShell 에서는 Git Bash 로 위를 돌리거나, 파이썬으로 `gzip.open(...).read()` 를 써서 푼다.
