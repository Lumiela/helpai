# r6 젯슨 실측 (`2026-12-07_r6`) — 12-08 저녁, 이 저장소 세션이 직접

절차 · 기준 · 멈추는 이유는 [r5 실측](../../2026-12-04_r5/jetson/README.md) §2 · §3 과 같다. 다른 점만 적는다.

**사용자 결정 (12-08 18:55 무렵)**: "실측 진행" — 운영 `laya-edge` 를 잠깐 멈추고 r6 를 잰 뒤 r3-op17 로 다시 켠다. **운영 교체(r6 · 수집기 판 7)는 하지 않는다.**

## 1. 측정 전 (12-08 18:47, 읽기만)

| 항목 | 값 |
|---|---|
| 운영 | `laya-edge` (`helpai-laya-gpu:r3`) r3-op17, 46 시간째. `LAYA_ORT_OPT=off` · `cuda,cpu` |
| 메모리 · 디스크 | 여유 3,174 MB (r3 적재된 채) · 12 GB |
| 젯슨 저장소 | `~/helpai-decision` 06e6151 그대로. 그 뒤 `edge/` · `helpai_decide/onnx_predictor.py` · `scripts/jetson_quicktest.sh` · `tests/test_onnx_sequence.py` 가 바뀌지 않아 **`git pull` 안 함** (운영 코드 그대로) |
| 해시 | 스크립트에 r6 가 없어 환경변수로 줌 — 묶음 `0f076f3b…b651`, 꾸러미 `b6ffbba4…a595` (집 PC · 젯슨 같음) |
| 래퍼 | `~/r6measure.sh` = `~/r5measure.sh` 에서 REV · 해시만 바꿈 (끝나면 실패해도 `docker start laya-edge`) |

## 2. 결과 — ✅ 모두 통과 (12-08 19:01 ~ 19:10)

원본: [run1_1208_r6/](run1_1208_r6/) (`r6measure.log` · `bench_cuda.json` · `compare_cuda.txt` · `env.txt` · `pred_jetson_cuda.jsonl`).

| 항목 | 기준 | r6 (12-08) | r5 (12-06) | r3-op17 (12-01) | 판정 |
|---|---|---|---|---|---|
| 지연 p50 / p95 / 최대 (50 번) | p95 < 2.5 s | 1,388.4 / **1,542.1** / 1,560.4 ms | 1,066 / 1,111 / 1,119 ms | 743 / 775 / 788 ms | ✅ |
| 실패 · NaN | 0 | 0 · 0 | 0 · 0 | 0 · 0 | ✅ |
| 집 PC 답과 최상위 일치 (200 줄, 7 질문) | ≥ 0.97 | **1.000** (모든 질문, 확률 차 최대 0.0033) | 1.000 | 1.000 | ✅ |
| 적재 뒤 여유 메모리 | ≥ 1 GB | **2,788.6 MB** (5,935 → 2,789, 프로세스 3,468 MB) | 3,127 MB | 2,812 MB | ✅ |
| 적재 시간 · 첫 호출 | — | 29.2 s · 3,644 ms | 70.5 s · 3,595 ms | 7.7 s · 961 ms | 참고 |
| 호출당 토큰 | — | 평균 2,399 (최대 2,644) | 2,064 (2,215) | 1,305 (1,408) | 참고 |
| 200 줄 예측 지연 | — | 중앙 1,393 · p95 1,544 ms | 1,162 · 1,282 ms | 741 · 777 ms | 참고 |
| 키트 시험 `tests.test_onnx_sequence` | OK | OK | OK | — | ✅ |
| 묶음 · 꾸러미 해시, 묶음 안 파일 | 일치 | 일치 (fp16, revision 2026-12-07_r6) | 일치 | — | ✅ |

집 PC 어림(r5 × 1.26 ≈ 1.4 s)보다 조금 길다 — 상태 문장이 길어져 호출당 토큰이 r5 의 1.16 배.

### 운영 영향 (실제)

| 시각 (KST) | 일 |
|---|---|
| 19:01:28 | `docker stop laya-edge` (여유 3,174 → 5,998 MB) |
| 19:02:33 ~ 19:10:34 | 수집기 기록 9 분 `URLError … Connection refused` (Laya 답 없음) → api 명령 출처 `rules` |
| 19:10:13 | 실측 끝 (rc 0) → 19:10:16 `docker start laya-edge` |
| 19:10:36 | r3-op17 다시 적재 (18.9 s, CUDA + CPU) · `100.96.221.46:8000` 대기 |

## 3. 확인한 것 / 못 한 것

| 확인한 것 | 못 한 것 |
|---|---|
| r6 가 젯슨 GPU 에서 기준 3 가지 모두 통과 (p95 1.54 s, 일치 1.000, 여유 2.8 GB) | 운영 교체 — 수집기 판 7 이미지 · `COLLECTOR_DEVICE_FIELDS=humidifier=humid,circulation=fan2` 와 같은 때 (담당자) |
| r6 묶음이 `/data/laya/models/2026-12-07_r6` 에 풀려 있음 (운영 설정 그대로) | 운영에서 api → 수집기 → laya-edge 실제 호출 지연 (교체 뒤) |
| 운영 laya-edge 다시 켜짐 (r3-op17) | tegrastats (전력 · 온도), 최적화 켬 판 |

### 교체 때 참고

- p95 1.54 s 는 수집기 · api 시간 제한(3 s) 안이지만, r3 의 2 배라 여유가 줄었다. api 는 90 s 안의 답만 쓰므로 1 분 주기에는 문제 없다.
- 적재 29 s (파일이 캐시에 없을 때 더 길 수 있음) — 그동안 api 는 규칙으로 판단한다.
- r5 를 건너뛰고 r6 로 바로 바꾸면 교체가 한 번으로 줄어든다 (r6 는 r5 관문도 통과, [README](../README.md) §4).

## 4. 운영 교체 — ✅ 12-08 19:18 ~ 19:19 (사용자 "r6 운영 교체 진행")

r5 는 건너뛰고 r3-op17 · 판 4 → **r6 · 판 7** 로 한 번에 바꿨다.

### 교체 전에 찾은 것 · 고친 것

| 찾은 것 | 한 일 |
|---|---|
| 서버 수집기(`helpai-collector:1`, 12-04)는 서버 저장소 5d0a29c + **커밋 안 된 수정**으로 만든 이미지 — `baseline_reasons`(데이터 이상 · 식물 스트레스 이유)를 기록하고, api 0.9.19+ `alerts.py` 가 알림 본문에 쓴다. `decision_model` 수집기에는 없었다 | `labeler.stress_reasons` · 수집기 `baseline_reasons` 를 옮김(지금 `stress_of` 조건에 맞춤) + 시험 2 개 → 239 개 OK. **커밋은 아직** (사용자 승인 기다림) |
| 수집기는 묶음 검사(판 · 질문)를 젯슨이 아니라 서버 `/data/tools/laya-models/current` 의 manifest 로 한다 → 젯슨을 먼저 바꾸면 판 4 수집기가 r6 답을 '불일치 없음' 으로 api 에 넘긴다 | manual/10 §4 순서를 바꿔 **수집기를 먼저 멈춤** → 그동안 api 는 Laya 답 없음 → 규칙 |
| 젯슨 `laya-edge` 는 compose 가 아니라 `docker run` 으로 띄운 것 | 옛 컨테이너를 지우지 않고 `laya-edge-r3op17` 로 이름만 바꿔 둠(재시작 정책 no). 새 것은 같은 설정 + `--env-file ~/laya-edge-r6.env`(0600, 키는 파일에만) |

### 순서 (KST)

| 시각 | 일 |
|---|---|
| 19:17 | 서버: 작업 트리로 `helpai-collector:7` 빌드(`~/helpai-r6-deploy/src`), 시험 수집 1 번(임시 폴더 · 모델 없이) — 판 7, 히터 · 가습(`humid`) · 순환팬(`fan2` → on) · `baseline_reasons` 정상 |
| 19:18:08 | 서버: 백업(`helpai-collector:1-bak-20261208-before-r6`, `edge/collector.naver.yaml.bak-20261208-before-r6`) → `docker stop collector` |
| 19:18:20 ~ 19:18:40 | 젯슨: `laya-edge` 멈춤 → 이름 `laya-edge-r3op17` → r6 로 새 `laya-edge` |
| 19:18:50 | 젯슨: r6 적재 9.3 s, `100.96.221.46:8000` 대기 |
| 19:18 | 서버: `helpai-collector:7` → `:1` 태그, 새 `collector.naver.yaml`(판 7 설정 + `auth none` + `humidifier: humid` · `circulation: fan2`), `laya-models/current → 2026-12-07_r6` |
| 19:19:02 | 서버: `docker compose -f docker-compose.naver.yml up -d --no-build --force-recreate collector` |
| 19:19:03 | 첫 기록: 판 7 · rev `2026-12-07_r6` · mismatch `[]` · 2,904 ms(첫 호출) · 일곱 답 = 기준 판단 |

빠진 수집기 기록은 1 분(19:18:36). api `/auto` 의 `laya`: connected, revision `2026-12-07_r6`, 히터 · 가습 답 포함, `paused` 없음.

### 교체 뒤 운영 설정

| 대상 | 값 |
|---|---|
| 젯슨 `laya-edge` | `LAYA_MODEL_DIR=/data/laya/models/2026-12-07_r6` · `LAYA_ORT_OPT=off` · `cuda,cpu` · 재시작 always |
| 서버 수집기 | 이미지 `helpai-collector:1` (= `:7`, 판 7 · 질문 판 6), 설정 `edge/collector.naver.yaml` (`device_fields` heater · humid · door_open · fan2) |
| 서버 묶음 정보 | `/data/tools/laya-models/current → 2026-12-07_r6` (calibration.yaml · manifest.json) |
| api | 바꾸지 않음. `LAYA_HEATER` · `LAYA_HUMID` · `HEATER_PWM` 모두 0 — r6 의 히터 · 가습 답은 기록만, 제어는 규칙. 팬 · LED · 급수는 지금처럼 범위 밖일 때 Laya 답 |

### 되돌리기 (몇 분)

| 대상 | 방법 |
|---|---|
| 서버 수집기 | `docker stop collector` → `cd ~/helpai-decision/edge && cp collector.naver.yaml.bak-20261208-before-r6 collector.naver.yaml && docker tag helpai-collector:1-bak-20261208-before-r6 helpai-collector:1 && ln -sfn 2026-11-30_r3-op17 /data/tools/laya-models/current` |
| 젯슨 | `docker stop laya-edge && docker rm laya-edge && docker rename laya-edge-r3op17 laya-edge && docker update --restart=always laya-edge && docker start laya-edge` |
| 서버 수집기 다시 켬 | `docker compose -f docker-compose.naver.yml up -d --no-build --force-recreate collector` |

### 확인한 것 / 못 한 것

| 확인한 것 | 못 한 것 |
|---|---|
| 판 7 · r6 · 불일치 없음 · 일곱 답, api 가 r6 답을 읽음 | 하루 이상 운영(지연 분포 · Laya 답이 쓰인 명령 · plug-agent 자동 끄기) — `scripts/laya_ctl_report.py` 로 내일 정리 |
| 순환팬 `fan2` 가 입력으로 들어감 (`circulation: on`) | 순환팬 켠 지 몇 분인지 — 125 분 이력 창보다 오래 켜져 있어 지금은 '모름' |
| 알림 근거(`baseline_reasons`) 그대로 기록 | 옮긴 수집기 코드 커밋 · 서버 저장소 정리(서버 `~/helpai-decision` 은 5d0a29c + 수정 그대로) |
