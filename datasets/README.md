# 학습 데이터셋 보관 (회차별)

학습에 실제로 넣은 데이터셋을 회차마다 gzip 으로 묶어 둔다. 원본은 `data/<폴더>/` 에 있고 `data/` 는 git 에서 빠지므로(.gitignore),
여기가 git 안의 유일한 사본이다. 폴더 이름은 `runs/` · `reports/` · `logs/train_<회차>.log` 의 회차 이름과 같다.

- 압축: gzip -9, 파일 이름·시각 없이 → 같은 원본이면 같은 바이트
- `MANIFEST.json`: 파일마다 원본 경로 · 줄 수 · 원본 바이트 · 원본 sha256 · 압축 바이트 · 압축 sha256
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
- 리플레이 행의 원천(`data/raw/*.csv` · `data/hw/`)은 여기 넣지 않았다. 데이터셋을 처음부터 다시 만들려면 그 원천 파일이 따로 있어야 한다.

## 풀기

```bash
# helpai-decision 에서 — 회차 하나를 data/ 아래 원래 폴더로 푼다 (예: r5)
mkdir -p data/dataset_r5
for f in datasets/2026-12-04_r5/*.jsonl.gz; do gzip -dc "$f" > "data/dataset_r5/$(basename "$f" .gz)"; done
cp datasets/2026-12-04_r5/dataset_info.json data/dataset_r5/
sha256sum -c datasets/SHA256SUMS --ignore-missing
```

PowerShell 에서는 Git Bash 로 위를 돌리거나, 파이썬으로 `gzip.open(...).read()` 를 써서 푼다.
