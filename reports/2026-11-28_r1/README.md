# 학습 1회차 `2026-11-28_r1` — 진행 기록과 이어 가기

작성 2026-11-28 22:40, 갱신 2026-11-29 00:20 (집 PC).
**지금 상태: 학습 ✅ · ONNX fp32 ✅ · FP16 ✅ · 예측·일치율·보정·평가 ✅ (GPU) · FP16 묶음 ✅ `bundles/2026-11-28_r1.tar` · 젯슨 실측 ❌.**
11-29 에 **배포 형식을 CPU INT8 → GPU FP16 으로 바꿨다** — §9. §6 의 CPU INT8 예측(4~6 시간)은 하지 않았다(필요해지면 §6 그대로).

---

## 1. 환경 — WSL 대신 Windows + F: 가상환경

manual/01 은 WSL2 기준이지만, C: 남은 공간이 19 GB 라 **F: 에 Windows 가상환경**을 만들어 돌렸다.

| 항목 | 값 |
|---|---|
| PC | Ryzen 5 5600 (6코어 12스레드, AVX2·VNNI 없음) · RTX 5060 Ti 16 GB (sm_120) |
| 파이썬 | 3.11.9 (`C:\Users\PHANTOM\AppData\Local\Programs\Python\Python311`) → venv `F:\helpai-train\.venv` |
| torch | 2.11.0+cu128 (CUDA 12.8) — `F:\helpai-train\constraints.txt` 로 고정(laya 의존성이 PyPI 판으로 바꾸지 못하게) |
| laya / transformers / onnxruntime | 0.5.5 / 5.24.1 / 1.32.0 (CPU 실행기만) |
| HF 캐시 | `HF_HOME=F:\helpai-train\hf-home` |
| 내보내기 도구 | `F:\helpai-train\src\laya-onnx` (receptron, 커밋 `60d5ee6`) — **로컬 수정 1 줄, §4-1** |
| 늘 켜 둘 환경변수 | `PYTHONUTF8=1` (한글 깨짐 방지), `HF_HOME` |

**저장소 밖 작업 폴더 `F:\helpai-train`** (git 에 없음 — 지우면 다시 만들어야 한다)

| 파일 | 하는 일 |
|---|---|
| `run_trial.ps1` · `training_trial.yaml` | 시험 학습(1에폭, 작은 데이터) |
| `run_train.py <rev>` | 본 학습. 도는 동안만 Windows 절전 막음, GPU 를 30 초마다 `logs\train_<rev>_gpu.csv` 에 |
| `post_train.py <rev>` | 학습 뒤 단계 = `scripts/pipeline.sh` 6~13 단계를 Windows 로 옮긴 것. 진행은 `logs\post_<rev>.json`·`.log` |
| `monitor\monitor.py <rev>` | 진행 화면 http://127.0.0.1:8099 (손실·GPU·학습 뒤 단계) |
| `logs\` | 학습·학습 뒤 단계 로그 |

밟은 함정: PowerShell 로 저장한 스크립트가 시스템 코드페이지(CP949)로 저장돼 한글이 깨짐 → UTF-8(BOM) 으로 다시 저장.
반대로 **json/yaml 은 BOM 이 있으면** 파이썬이 `Unexpected UTF-8 BOM` 으로 거부 → BOM 없이 저장.

## 2. 데이터셋

| 항목 | 값 |
|---|---|
| 출처 | 합성만 20,000 행 (실데이터·shadow 없음) |
| 나누기 | train 15,922 · val 1,992 · test 2,086 |
| 질문 | 5 개 (fan_action · light_action · irrigate_now · plant_stress · data_suspect) → 행당 5 문항 |
| 판 | FEATURE_VERSION 3 · questions sha256 `738f58db…` (`dataset_info.json`) |
| 정답 | autoctl 규칙(`labeler.py`), 경계 근처는 0.7/0.3 으로 나눔 |

## 3. 학습

### 3-1. 시험 학습 (11-28 19:01)
작은 데이터(문항 6,000 · 평가 1,000) 1에폭 **4.6 분**, 정확도 0.482 → **0.980**, ECE 0.070 → 0.053. 파이프라인이 돈다는 확인용.

### 3-2. 본 학습 (11-28 19:02 → 21:59)

| 항목 | 값 |
|---|---|
| 설정 | `configs/training.yaml` 그대로: 4에폭 · micro_batch 8 × grad_accum 8 = 64 · encoder_lr 2.5e-5 · head_lr 1e-4 · loss rlcd |
| 문항 | 학습 79,210 · laya 내부 보정 400 · 평가(val) 9,960 |
| 스텝 | 마이크로 39,608 (에폭당 9,902) · 옵티마이저 4,952 |
| 시간 | **10,621 초 = 177 분** (약 224 스텝/분) |
| GPU | 메모리 중앙 12.8 GB · 최대 13.2 GB / 16 GB, 사용률 중앙 94 %, 최고 81 ℃ |
| 에폭 평균 손실 | 0.518 → 0.420 → 0.280 → 0.152 (rlcd 는 줄마다 음수가 나올 수 있다 — 로그의 음수 손실은 오류 아님) |

**val 평가 (fp32, 학습 프로그램이 직접 — 9,960 문항)**

| 지표 | 학습 전 | 학습 후 |
|---|---|---|
| 정확도 | 0.4791 | **0.9986** |
| ECE | 0.0712 | **0.0355** |
| 손실 | 1.0397 | 0.1066 |
| Brier | 0.5621 | 0.0097 |
| 평균 확신 | 0.4364 | 0.9631 |

| 유형 | 문항 | 정확도 | ECE | 평균 확신 |
|---|---|---|---|---|
| choice (fan·light·plant_stress) | 5,976 | 0.9997 | 0.0564 | 0.9432 |
| noul (irrigate·data_suspect) | 3,984 | 0.9970 | 0.0101 | 0.9929 |

**laya 내부 보정 경고**: `noul` 온도가 1.0 그대로 — 보정용 150 문항을 다 맞혀서 고칠 게 없었다는 뜻, **이 유형의 확신은 보정 안 된 값**. choice 는 온도 3.60.
우리 사후 보정(`calibrate`, val INT8 예측으로)이 따로 있으니 거기서 다시 본다.
기권 문턱: choice:3-5 0.503 · noul:2 0.695. 원본: `train_info.json`, `train_report.json` (이 폴더).

## 4. 학습 뒤 단계 (22:01 → 22:28 일시 중지)

| 단계 | 상태 | 결과 |
|---|---|---|
| export (ONNX fp32) | ✅ 22:01 (2 번째 시도) | `runs/2026-11-28_r1/onnx_fp32/laya.onnx` 1,689 MB, 내보내기 전후 값 차이 검사 통과 |
| convert (INT8) | ✅ 22:03 | `onnx_int8/laya.onnx` 405 MiB (425 MB). 전처리 생략 경고 §4-2 |
| serve | ✅ | edge 서버 fp32 :8101 · INT8 :8102 (`LAYA_THREADS=6`) — **지금은 꺼져 있다** |
| predict | ⏸ | `pred_val_fp32.jsonl` 494 행에서 멈춤 (나머지 셋은 없음). predict 는 이어 쓰지 않고 덮어쓴다 |
| compare · calibrate · evaluate · bundle · reports | ❌ 안 함 | |

### 4-1. 내보내기 실패와 고친 것
- 증상: `export_onnx.py` 66 행 `KeyError: 'temperature_by_options'`.
- 원인: laya.train 미세조정 결과의 `rl_agent_config.json` 에는 유형별 온도(`temperature`)만 있고 **선택지 수별 온도(`temperature_by_options`)가 없다.** 내보내기 도구는 기반 모델처럼 이 키가 있다고 가정.
- `@receptron/laya` 실행기(`src/sequence.ts`)는 이 키를 선택값으로 다룬다(`?? {}`).
- 고침: `F:\helpai-train\src\laya-onnx\export\export_onnx.py` — 키가 없으면 `{}`. **로컬 수정이라 다시 clone 하면 사라진다** (§8 할 일).

### 4-2. INT8 은 CPU 용 동적 양자화
- `quantize_dynamic(weight_type=QInt8)` (`laya_tools.py`). 그래프: `DynamicQuantizeLinear` 124 · `MatMulInteger` 124 · **fp32 그대로인 `MatMul` 60** (어텐션의 값×값 곱).
- `quant_pre_process` 가 `ValidationError` 로 생략되고 원본으로 양자화(경고만). 영향은 compare 로 판단.
- 이 형식은 ONNX Runtime **CPU** 용이다. TensorRT 는 받지 않고(QDQ 정적 양자화 필요), CUDA 실행기에서는 대부분 CPU 로 돌아간다. → 젯슨 GPU 로 가려면 FP16 또는 QDQ/TensorRT INT8 을 따로 만든다(§8).

### 4-3. 예측 속도 실측 (이 PC)

| 방식 | 한 번 호출(5 문항, 입력 약 1,268 토큰) | 비고 |
|---|---|---|
| edge 서버 fp32 · CPU 6 스레드 | 서버 지연 약 4.0 s, 실제 약 6 s/행(분당 약 10 행) | 22:03~22:28 에 494 행 |
| edge 서버 INT8 · CPU 6 스레드 | 3.7~4.2 s (fp32 예측과 CPU 를 나눠 쓰던 상태) | 1 문항(276 토큰)은 1.06 s |
| edge 서버 fp32 · DirectML(GPU) | ❌ `Reshape node 'node_view'` 오류로 추론 실패 | onnxruntime-node 의 DirectML |
| **PyTorch fp32 · GPU** (`predict --model-dir … --device cuda`) | **중앙 60 ms · p95 72 ms** | 200 행 |

**PyTorch GPU ↔ edge 서버 fp32 CPU 일치** (val 앞 200 행): 다섯 질문 모두 최상위 답 일치 **1.000**, 확률 차이 최대 0.071(light_action)·평균 0.0006 → 내보내기가 모델을 바꾸지 않았고, GPU fp32 를 fp32 기준으로 써도 된다.

INT8 이 이 PC 에서 거의 안 빨라진 이유: VNNI 없음 · MatMul 60 개 fp32 · 매번 입력 양자화 비용. INT8 의 확실한 이득은 크기(1,689 → 425 MB).

### 4-4. 젯슨 속도 추정 (실측 아님)
- 젯슨 CPU(Carmel 6코어 · 3 스레드) INT8: 이 PC 의 5~8 배 → **한 번 호출 약 15~30 s**. 설계 주기(구역마다 60 s, TTL 90 s) 기준 구역 1 개는 됨, 2 개는 빠듯, 3 개 이상은 안 됨.
- 계산량으로 보면 한 번 호출 ≈ 2 × 4 억 파라미터 × 1,268 토큰 ≈ 1 TFLOP. **질문마다 state 를 다시 읽어서**(5 문항 = 5 번 인코딩) 커진다.
- 단계 2 기준(p95 < 8 s)은 CPU 로는 못 넘을 가능성이 크다 → 질문 수·state 길이·주기 조정 또는 GPU 경로(docs/01 §3-1 B). 확정은 젯슨 `edge/bench.mjs`.

## 5. 지금 디스크에 있는 것

| 경로 (`F:\helpai-train\helpai-decision\`) | 상태 |
|---|---|
| `runs/2026-11-28_r1/model/` | 학습된 체크포인트 ✅ (train_info·train_report 포함) |
| `runs/2026-11-28_r1/onnx_fp32/` · `onnx_int8/` | ✅ 다시 만들 필요 없음 |
| `runs/2026-11-28_r1/pred_val_fp32.jsonl` | 494 행 — **쓰지 않는다**(아래 A 안에서는 필요 없음, B 안은 덮어씀) |
| `runs/2026-11-28_r1/server_810x.log` | 서버 로그 |
| `bundles/` · `reports/2026-11-28_r1/` (이 문서 외) | 아직 없음 |
| `F:\helpai-train\logs\post_2026-11-28_r1.json` | `paused: predict` 로 표시해 둠 |

## 6. 이어 가기

**결정할 것 1 개**: 예측을 어떻게 돌릴지. 사용자 결정 대기 중이었다(22:20).

| 안 | 무엇을 | 예상 | 차이 |
|---|---|---|---|
| **A (추천)** | fp32 기준(test 만)은 PyTorch GPU, INT8 (val·test)은 edge 서버 CPU | **약 4~6 시간** (GPU 쪽은 약 3 분) | 저장소 `pipeline.sh` 는 fp32 도 edge 서버로 val·test 둘 다 → val fp32 는 어디에도 안 쓰여 뺀다. compare 가 "PyTorch GPU ↔ INT8 CPU" 로 더 엄격해짐(내보내기+양자화 차이를 함께 잼) |
| B | `post_train.py` 그대로 다시 | 약 13 시간 | 저장소 절차 그대로. export·convert 를 다시 함(약 3 분) |

### A 안 — 명령 (PowerShell, 각 줄을 따로 확인함. 이어서 돌려 본 적은 없음)

공통 (창마다):
```powershell
$env:PYTHONUTF8="1"; $env:HF_HOME="F:\helpai-train\hf-home"; Set-Location F:\helpai-train\helpai-decision
$PY="F:\helpai-train\.venv\Scripts\python.exe"; $RUN="runs\2026-11-28_r1"; $D="data\dataset"
```

1. **INT8 edge 서버** (창 1, 켜 둔다). 스레드 12 는 아직 안 재 봤다 — 느려지면 6.
```powershell
$env:LAYA_MODEL_DIR="F:\helpai-train\helpai-decision\runs\2026-11-28_r1\onnx_int8"; $env:LAYA_ALLOW_UNBUNDLED="1"; $env:LAYA_THREADS="12"; $env:PORT="8102"; $env:HOST="127.0.0.1"; node edge\server.mjs
```
2. **fp32 기준 = PyTorch GPU** (창 2, 약 3 분)
```powershell
& $PY -m helpai_decide predict --model-dir $RUN\model --device cuda --data $D\test.jsonl --out $RUN\pred_test_fp32.jsonl
```
3. **INT8 예측** (창 2, val → test, 합쳐 4~6 시간. 200 행마다 진행이 찍힌다)
```powershell
& $PY -m helpai_decide predict --endpoint http://127.0.0.1:8102 --key-env NONE --data $D\val.jsonl --out $RUN\pred_val_int8.jsonl
& $PY -m helpai_decide predict --endpoint http://127.0.0.1:8102 --key-env NONE --data $D\test.jsonl --out $RUN\pred_test_int8.jsonl
```
4. 서버(창 1) 끄기 → **일치율·보정·평가** (몇 분)
```powershell
& $PY -m helpai_decide compare --a $RUN\pred_test_fp32.jsonl --b $RUN\pred_test_int8.jsonl | Out-File -Encoding utf8 $RUN\compare.json
& $PY -m helpai_decide calibrate --preds $RUN\pred_val_int8.jsonl --out $RUN\calibration.yaml
& $PY -m helpai_decide evaluate --preds $RUN\pred_test_int8.jsonl --calibration $RUN\calibration.yaml --out $RUN\eval_report.json
```
   compare 가 0.97 미만이면 끝 코드가 0 이 아니다 — 멈추지 말고 기록하고 FP16 검토(§7).
   `Out-File -Encoding utf8` 은 PowerShell 5.1 에서 BOM 을 붙인다. 이 파일을 json 으로 읽을 일이 있으면 `post_train.py` 처럼 파이썬으로 쓰거나 BOM 을 뗀다.
5. **묶음**
```powershell
& $PY -m helpai_decide bundle make --onnx-dir $RUN\onnx_int8 --calibration $RUN\calibration.yaml --report $RUN\eval_report.json --out bundles\2026-11-28_r1 --revision 2026-11-28_r1 --precision int8 --exporter-dir F:\helpai-train\src\laya-onnx --dataset-info $D\dataset_info.json
& $PY -m helpai_decide bundle verify bundles\2026-11-28_r1
tar -cf bundles\2026-11-28_r1.tar -C bundles 2026-11-28_r1
```
6. **작은 보고서** → 이 폴더: `eval_report.json` · `compare.json` · `calibration.yaml` · `model\train_info.json` · `bundles\2026-11-28_r1\manifest.json` · `data\dataset\dataset_info.json` 복사.
   git 커밋·push 는 **사용자 승인 뒤** (모델·데이터·묶음은 넣지 않는다 — pre-push 훅이 막음).

### B 안 — 명령
```powershell
& F:\helpai-train\.venv\Scripts\python.exe F:\helpai-train\post_train.py 2026-11-28_r1
& F:\helpai-train\.venv\Scripts\python.exe F:\helpai-train\monitor\monitor.py 2026-11-28_r1
```
(두 번째는 진행 화면, http://127.0.0.1:8099.) 끝나면 `reports/2026-11-28_r1/` 까지 자동으로 채운다.

## 7. 끝나면 판정하는 법

| 기준 | 값 | 어디서 |
|---|---|---|
| 질문별 정확도 (test, INT8, 보정 뒤) | ≥ 0.90 | `eval_report.json` |
| ECE | ≤ 0.10 | `eval_report.json` |
| fp32 ↔ INT8 최상위 답 일치 | ≥ 0.97 (질문별 최저) | `compare.json` — 미달이면 FP16 묶음 검토(docs/01) |
| 위험한 오답 | irrigate true↔false · fan up↔off · stress severe→none | `eval_report.json` 의 `confusion` (docs/06 §5-2) |

1회차는 합성 데이터로 **autoctl 을 확률로 흉내** 내는 모델이다. 점수가 높아도 규칙보다 낫다는 뜻이 아니다. 단계 1 의 목표는 파이프라인 완주와 젯슨 실측.

## 8. 앞으로 할 일 (순서대로)

| # | 할 일 | 어디서 | 막히는 것 |
|---|---|---|---|
| 1 | §6 예측 → 판정 → 묶음 (`bundles/2026-11-28_r1.tar`) | 집 PC | 안 결정 (A/B) |
| 2 | `reports/2026-11-28_r1/` 커밋, push | 집 PC | **push 는 매번 사용자 승인** |
| 3 | docs/06 §2 상태표·§8 결정 기록 갱신 (단계 1 완료 표시) | 집 PC | 1 |
| 4 | laya-onnx 수정(§4-1)을 남기기: 저장소 manual/04 에 적음 ✅. 필요하면 upstream 이슈 | — | |
| 5 | `F:\helpai-train` 의 Windows 스크립트(run_train·post_train·monitor)를 저장소 `scripts/windows/` 로 옮길지 결정 | 팀/사용자 | 지금은 저장소 밖 |
| 6 | **단계 2 젯슨 실측**: 묶음 적재, `edge/bench.mjs` p50·p95, 메모리 → `reports/2026-11-28_r1/jetson_bench.txt` | 젯슨 | 젯슨 사용 가능해야 (Q3) |
| 7 | 젯슨이 느리면(p95 ≥ 8 s, 추정상 가능성 큼): ① 질문 수·state 길이 줄이기 ② 호출 주기 늘리기 ③ GPU 경로 — FP16 내보내기 + 젯슨 onnxruntime-gpu/TensorRT 실측 ④ 작은 인코더(ModernBERT-base) 재학습 | 집 PC + 젯슨 | 6 |
| 8 | `noul` 확신 보정 확인 — 사후 보정 결과(`calibration.yaml`)와 test ECE 를 유형별로 | 집 PC | 1 |
| 9 | 단계 3a/3b shadow (수집기는 모델 없이 먼저 가능) | 젯슨 | Q4 (인스턴스 ID·소유자 계정) |

**확인한 것 (11-28)**: 학습 완주, val 정확도·ECE, ONNX 내보내기 일치(PyTorch GPU ↔ ONNX CPU, 200 행), INT8 파일 생성, edge 서버가 실제 Laya ONNX(fp32·INT8)를 적재하고 답함, 이 PC 속도.
**11-29 에 더 한 것·못 한 것은 §9.**

---

## 9. 11-29 — GPU FP16 경로로 바꿈

### 9-1. 왜
젯슨 Xavier NX CPU INT8 은 추정 한 번 호출 15~30 s 라 단계 2 기준(p95 < 8 s)을 못 넘을 가능성이 크다. 젯슨 GPU(Volta, FP16 텐서 코어)로 가면 추정 0.5~1.5 s(ORT CUDA). 그러면 CPU INT8 묶음은 쓰이지 않으므로, CPU 로 4~6 시간 걸리는 INT8 예측을 건너뛰고 **FP16 을 집 PC GPU 로** 평가했다. CPU 로 가야 하면 r1 INT8 이 아니라 질문·state 를 줄인 다음 회차로 다시 잰다.
젯슨 GPU 가 실제로 되는지는 **아직 모른다** — §9-5.

### 9-2. 새로 만든 것 (저장소 — 커밋 전)
| 파일 | 내용 |
|---|---|
| `helpai_decide/onnx_predictor.py` | `@receptron/laya` 0.2.0(`dist/sequence.js`·`laya.js`)의 전·후처리를 파이썬으로 옮긴 ONNX 예측기. numpy·tokenizers·onnxruntime(-gpu)만 쓰고 **Python 3.8 문법**이라 젯슨 GPU 서버(docs/01 §3-1 B)에 그대로 쓴다 |
| `predict --onnx-dir … --providers cuda,cpu [--threads N]` | 위 예측기로 예측 |
| `predict --resume` | 이미 쓴 행은 건너뛰고 이어 쓴다(끊긴 마지막 줄은 버림). 한 줄마다 flush |
| `laya_tools.convert --precision fp16` | onnxconverter_common → **onnxruntime.transformers.float16** (아래 함정 2) |
| `tests/test_onnx_sequence.py` | receptron `test_sequence.ts` 를 옮긴 시험 + tokenizer 자르기 + 이어 쓰기. 전체 55 개 통과 |

**저장소 밖**: GPU 평가용 venv `F:\helpai-train\.venv-gpu` (onnxruntime-gpu 1.32 + CUDA 13·cuDNN 9 pip 판, tokenizers, numpy, pyyaml). 학습 venv 의 torch 고정을 건드리지 않으려고 따로 만들었다.

### 9-3. 밟은 함정
1. **tokenizer.json 의 truncation(max_length 48)** — 파이썬 `tokenizers` 는 이 설정을 그대로 적용해 state 를 48 토큰에서 잘랐다(JS 판은 무시). 처음 대조에서 최상위 답 일치 0.53. `no_truncation()` 으로 끄고 같은 494 행에서 **Node edge fp32 CPU ↔ 파이썬 ORT fp32 CUDA: 다섯 질문 모두 1.000, 확률 차이 최대 0.0087**, 토큰 열 100/100 일치.
2. **onnxconverter_common FP16 변환 결과를 ORT 가 거부** — `Type (tensor(float16)) of output arg (_to_copy_2) … does not match expected type (tensor(float))` (torch `.float()` 가 만든 Cast). ORT 의 `onnxruntime.transformers.float16.convert_float_to_float16(keep_io_types=True)` 로 다시 만들어 해결 → `runs/2026-11-28_r1/onnx_fp16_ort/` (807 MB). 먼저 만든 `onnx_fp16/` 은 쓰지 않는다.

### 9-4. 결과 (집 PC RTX 5060 Ti, ORT CUDA)
| 단계 | 결과 |
|---|---|
| 속도 (한 번 호출 = 5 문항) | FP16 중앙 57 ms · p95 63 ms (val 1,992 행 1분 55초, test 2,086 행 2분). fp32 는 val 494 행 중앙 56 ms, test 2,086 행 중앙 110 ms · p95 125 ms (3분 50초) — 두 fp32 측정이 달라 원인은 안 봤다 |
| fp32 ↔ FP16 일치 (test 2,086 행, `compare.json`) | 다섯 질문 모두 **1.000**, 확률 차이 최대 0.022(fan_action) — 기준 ≥ 0.97 통과. NaN 없음 |
| 사후 보정 (val FP16, `calibration.yaml`) | T: data_suspect 4.06 · fan 1.14 · irrigate 1.02 · light 0.79 · stress 0.90 |
| 평가 (test FP16 + 보정, `eval_report.json`) | **전체 합격**. 정확도 0.995~1.000, ECE 0.001~0.071, 위험한 오답 0 (irrigate true↔false 0 · fan up↔off 0 · stress severe→none 0) |
| 묶음 | `bundles/2026-11-28_r1/` precision **fp16**, `bundle verify` 통과 → `bundles/2026-11-28_r1.tar` 810 MB |

눈여겨볼 것
- `data_suspect` 의 오답 10 개 중 9 개가 **true→false (이상을 놓침)**. 경보용 질문이라 놓치는 쪽이 더 나쁘다 — 단계 5 오경보·미탐 기준 정할 때 본다.
- `fan_action` 은 보정 뒤 ECE 가 0.050 → 0.059(val) 로 오히려 늘었다(온도는 NLL 기준으로 맞춤). 기준(≤ 0.10) 안이라 그대로 둔다.
- 합성 데이터·autoctl 라벨이라 1.000 은 "규칙을 그대로 따라 한다"는 뜻이다(§7 끝 문단).

### 9-5. 다음 (순서대로)
| # | 할 일 | 막히는 것 |
|---|---|---|
| 1 | **젯슨 GPU 실측 — [manual/05](../../manual/05_젯슨_GPU_실측.md)**: 묶음 tar + 실측 꾸러미(`scripts/jetson_check_kit.py`) → 측정용 venv + Jetson Zoo `onnxruntime-gpu`(cp38) → `edge/gpu_bench.py`(지연·메모리) + `predict`·`compare`(집 PC 와 같은 답인가) → 결과 `jetson/` | 젯슨 사용(Q3) · 시스템 변경 허락(Q13) |
| 2 | 1 이 되면: `onnx_predictor.OnnxPredictor` 로 laya-edge 파이썬 서버(같은 HTTP 계약)와 L4T r35 이미지 | 1 |
| 3 | 1 이 안 되면: CPU 로 — 질문·state 줄이기(FEATURE_VERSION 4) 다음 회차, 그 묶음을 INT8 로 | 1 |
| 4 | 커밋(코드·문서·이 폴더의 작은 보고서), push 는 승인 뒤 | 사용자 |
| 5 | 작은 인코더 검토: **ModernBERT-base 판 Laya 는 없다**(convaiinnovations/laya 는 영어·typed-decisions = ModernBERT-large, 다국어 = mmBERT-base 322M). 고를 것 — ① 다국어(mmBERT-base) 체크포인트로 미세조정 ② ModernBERT-base 에 새 머리를 붙여 처음부터(Laya 사전학습 없음) | 사용자/팀 |

### 9-6. 젯슨 실측 준비물 (11-29 만듦, git 밖)
| 파일 | 내용 |
|---|---|
| `bundles/2026-11-28_r1.tar` | FP16 묶음 810 MB · SHA256 `b345dc68644cf00b35a2a7a472b394d69c56dd7812e8e45b1161f0f808583d7e` |
| `bundles/2026-11-28_r1_jetson_check.tar` | test 앞 200 행 + 집 PC 기준 예측(fp16·fp32) + `bench_pc_cuda.json` (1 MB) |
| `runs/2026-11-28_r1/bench_pc_cuda.json` | 집 PC 기준: 묶음 폴더 그대로 CUDA — 적재 3.2 s · 첫 호출 289 ms · **p50 49 ms · p95 53 ms** (50 번, 호출당 약 1,270 토큰) |

TensorRT 경로(`--providers tensorrt,…`)는 집 PC 에 TensorRT 라이브러리가 없어 CUDA 로 넘어갔다 — 옵션(FP16·캐시·모양 범위)은 **젯슨에서 처음 확인**한다.

**주의**: 지금 Node laya-edge(`edge/server.mjs`)는 젯슨에서 CPU 로만 돈다. 이 FP16 묶음을 Node 서버에 올리면 CPU FP16 으로 돌아 더 느릴 수 있다 — 젯슨에서는 2 의 파이썬 GPU 서버로 쓴다.
