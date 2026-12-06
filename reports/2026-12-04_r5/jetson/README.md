# r5 젯슨 실측 (`2026-12-04_r5`) — 12-06 밤, 이 저장소 세션이 직접

계획 · 기준은 [manual/10](../../../manual/10_담당자_r5_배포_히터가습.md) §2 와 [docs/12](../../../docs/12_r5_히터가습_사전학습.md) §6. 배경은 [docs/13](../../../docs/13_히터가습_자율제어_화요일계획.md) §3 · §5.

**사용자 결정 (12-06 밤)**
- 담당자 대신 이 세션이 젯슨 r5 실측을 바로 한다.
- 측정 동안 운영 `laya-edge` 를 멈췄다가, 끝나면 r3-op17 로 다시 켠다.
- **운영 교체(r5 · 수집기 판 6)는 이번에 하지 않는다.** 교체는 manual/10 §4 대로, 사람이 볼 수 있는 시간에 한다.

## 1. 측정 전 젯슨 상태 (12-06 19:50 무렵, 읽기만)

| 항목 | 값 |
|---|---|
| 운영 | `laya-edge` 하나 (이미지 `helpai-laya-gpu:r3`, 재시작 정책 `always`, `--runtime nvidia`, host 망, `/data/laya` · `~/helpai-decision → /w` 읽기 전용 마운트) |
| 운영 설정 | `LAYA_MODEL_DIR=/data/laya/models/2026-11-30_r3-op17` · `LAYA_ORT_OPT=off` · `LAYA_PROVIDERS=cuda,cpu` · `PORT=8000` (Tailscale 주소에서 대기) |
| 메모리 · 디스크 | 여유 3,263 MB (r3 적재된 채) · 15 GB |
| 저장소 | `~/helpai-decision` 5d0a29c (깨끗함). 06e6151 까지 `edge/gpu_server.py` · `helpai_decide/onnx_predictor.py` 는 바뀌지 않음 → `git pull` 이 운영 코드에 영향 없음 |
| 측정 환경 | `~/laya-gpu` 에 onnxruntime 없음 → 컨테이너에서 잼 (이미지 `helpai-laya-gpu:r3` 또는 `dustynv/onnxruntime:r35.4.1`, `--group-add 44`) |

## 2. 왜 운영 laya-edge 를 멈추나

- 12-01 r3-op17 은 모델 하나 적재에 약 3.1 GB 를 썼다(여유 5,936 → 2,812 MB). r5 도 같은 크기다(묶음 846 MB).
- 지금 여유 3,263 MB 에 r5 를 더 올리면 여유가 거의 0 이 된다. 그러면 스왑이 돌거나 운영 laya-edge 가 메모리 부족으로 죽을 수 있다.
- 운영은 모델을 한 번에 하나만 올린다. 둘을 함께 올린 채 재면 실제 운영 조건과 다르다. 12-01 측정도 운영 Laya 없이 했다.

멈춘 동안의 영향 (약 40 ~ 60 분)

| 대상 | 영향 |
|---|---|
| 큐브 제어 | api 가 Laya 답 없음 → 팬 · LED · 급수를 규칙으로 판단. 재생에서 규칙 = Laya 1.000 ([reports/2026-12-06_hw](../../2026-12-06_hw/README.md)) |
| 수집기 기록 | 그 시간 모델 오류로 적힘 |
| plug-agent 자동 차단 (`AUTO_OFF_LAYA`) | Laya `data_suspect` 가 없어 이 보호가 잠시 꺼짐 (헛경보도 없음) |
| 다시 켜기 | `docker start laya-edge` — 설정이 컨테이너에 남아 있어 다시 설정할 것 없음 |

## 3. 절차

| # | 할 일 | 되돌리기 |
|---|---|---|
| 1 | 집 PC 묶음 해시 확인 (manual/10 §1 의 SHA256) → 서버를 거쳐 젯슨 `/data/laya/incoming/` 에 두 tar 올리기 | 파일 지우기 |
| 2 | 젯슨 `git -C ~/helpai-decision pull --ff-only` (5d0a29c → origin `decision_model`) | `git checkout 5d0a29c` |
| 3 | 측정 이미지에 `yaml` · `tokenizers` · `onnxruntime` 이 있는지 확인 (GPU 없이 잠깐 띄움) | — |
| 4 | `docker stop laya-edge` — 시각 기록 | `docker start laya-edge` |
| 5 | 컨테이너에서 `REV=2026-12-04_r5 LAYA_ORT_OPT=off bash scripts/jetson_quicktest.sh /data/laya/incoming` → 묶음은 `/data/laya/models/2026-12-04_r5` 에 풀림, 결과 `jetson_result_2026-12-04_r5.tar` | 풀린 폴더는 운영에 걸리지 않음 |
| 6 | `docker start laya-edge` → 로그에 r3-op17 적재 · 대기, 수집기 기록에 Laya 답이 다시 들어오는지 확인 | — |
| 7 | 결과 tar 를 받아 판정 → 이 문서 §4 와 docs/11 E6 에 기록 | — |

합격 기준 (manual/10 §2 · docs/12 §6)
- p95 < 2.5 s. 스크립트는 2 s 기준으로 표시하므로, 2 ~ 2.5 s 는 스크립트가 '미달'로 보여도 합격이다.
- 집 PC 답과 일치 ≥ 0.97.
- 적재 뒤 여유 메모리 ≥ 1 GB.

## 4. 결과 — ✅ 모두 통과 (12-06 21:06 ~ 21:14)

원본: [run1_1206_r5/](run1_1206_r5/) (`r5measure.log` 진행 기록 · `bench_cuda.json` · `compare_cuda.txt` · `env.txt` · `pred_jetson_cuda.jsonl`). 결과 tar 는 gitignore.

| 항목 | 기준 | r5 (12-06) | 참고: r3-op17 (12-01 run4) | 판정 |
|---|---|---|---|---|
| 지연 p50 / p95 / 최대 (50 번) | p95 < 2.5 s | 1,066.3 / **1,111.3** / 1,119.1 ms | 743.0 / 775.2 / 787.5 ms | ✅ |
| 실패 · NaN | 0 | 0 · 0 | 0 · 0 | ✅ |
| 집 PC 답과 최상위 일치 (200 줄, 7 질문) | ≥ 0.97 | **1.000** (모든 질문, 확률 차 최대 0.0005) | 1.000 (5 질문) | ✅ |
| 적재 뒤 여유 메모리 | ≥ 1 GB | **3,127.1 MB** (6,020 → 3,127, 프로세스 최고 3,228 MB) | 2,811.8 MB | ✅ |
| 적재 시간 · 첫 호출 | — | 70.5 s · 3,595 ms | 7.7 s · 961 ms | 참고 |
| 호출당 토큰 | — | 평균 2,064 (최대 2,215) | 1,305 (1,408) | 참고 |
| 200 줄 예측 (predict) 지연 | — | 중앙 1,162 · p95 1,282 ms | 741 · 777 ms | 참고 |
| 키트 시험 `tests.test_onnx_sequence` | OK | 14 개 OK | — | ✅ |
| 묶음 · 꾸러미 해시 | 일치 | 일치 (묶음 안 파일 해시 OK, fp16, revision 2026-12-04_r5) | — | ✅ |

측정 환경: 컨테이너 `helpai-laya-gpu:r3` (`--runtime nvidia --group-add 44 --network none`), L4T R35.6.5 · Python 3.8.10 · onnxruntime 1.16.1 · 실행 제공자 CUDA + CPU · `LAYA_ORT_OPT=off`. 젯슨 저장소 06e6151.

### 운영 영향 (실제)

| 시각 (KST) | 일 |
|---|---|
| 21:06:28 | `docker stop laya-edge` (여유 3,244 → 6,057 MB) |
| 21:06:42 ~ 21:13:44 | 수집기 기록 8 분 `URLError … Connection refused` (Laya 답 없음) |
| 21:07 ~ | api autoctl 명령 출처 `laya` → `rules` (팬 · LED · 급수). 보낸 명령은 그 전과 같음 (팬 0 · LED 100 · 급수 없음), `paused` 없음 |
| 21:13:58 | 실측 끝 (rc 0) → 21:14:02 `docker start laya-edge` |
| 21:14:24 | r3-op17 다시 적재 (20.9 s, CUDA + CPU) · `100.96.221.46:8000` 대기 |
| 21:14:44 ~ | 수집기 기록에 r3-op17 답 다시 들어옴 (지연 1,046 · 818 ms) |

- 멈춘 시간 약 8 분 (계획 40 ~ 60 분보다 짧음). plug 기록에 그 시간 사건 없음.
- `last_action.source` 는 다음 명령이 나갈 때까지 마지막 값(`rules`)으로 남는다. 21:15 기준 새 명령이 필요 없어 그대로다 — 멈춘 상태가 아님.

### 확인한 것 / 못 한 것

| 확인한 것 | 못 한 것 |
|---|---|
| r5 가 젯슨 GPU 에서 기준 3 가지 모두 통과 (p95 1.11 s, 일치 1.000, 여유 3.1 GB) | 운영 laya-edge 를 r5 로 바꿔 실제 api 호출 지연 · 수집기 판 6 기록 — 교체(manual/10 §4) 뒤 |
| 운영 laya-edge 다시 켜짐, r3-op17 답 정상 | tegrastats (전력 · 온도) 기록 — 이번 quicktest 에는 없음 |
| r5 묶음이 `/data/laya/models/2026-12-04_r5` 에 풀려 있음 (current 링크 · 운영 설정은 그대로) | 최적화 켬(`LAYA_ORT_OPT` 기본) 판 — 12-01 처럼 끔으로만 잼 |

### 교체 때 참고

- r5 는 호출당 토큰이 r3 의 약 1.6 배 (질문 7 개) → p95 가 약 1.4 배. 수집기 · api 시간 제한(3 s) 안이지만 여유가 줄었다.
- 첫 적재가 70 s 걸렸다 (파일이 아직 캐시에 없을 때). 교체 때 laya-edge 가 답하기까지 1 ~ 2 분 걸릴 수 있다 — 그동안 api 는 규칙으로 판단한다.
- 적재 로그의 `NvMapMemAllocInternalTagged … error 12` 4 줄은 적재 중 나왔고 측정 · 일치에 영향이 없었다 (실패 0).
