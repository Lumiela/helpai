# 젯슨 Laya 추론 최적화 기록 (r3)

**젯슨에서 무엇을 바꿔 몇 ms 가 됐는지를 한 줄씩 남긴다.** 새로 잴 때마다 맨 아래에 줄을 더하고, 원자료(tar)는 같은 폴더의 `runN_…/` 에 둔다.
판정 기준(manual/05 §11): p95 < 2 s · 집 PC 와 최상위 답 일치 ≥ 0.97 · 실패·NaN 0 · 적재 뒤 여유 ≥ 1 GB. 지연은 질문 5 개 한 번 호출(약 1,305 토큰).
측정 도구: `scripts/jetson_quicktest.sh`(실측 한 번) · `scripts/jetson_optimize.sh`(조합 표) · 운영 쪽 지연은 수집기 기록(reports/2026-11-30_r3/shadow).

## 장비 · 판 (바뀌면 새 줄로)

| 날짜 | 젯슨 | onnxruntime | CUDA · cuDNN · TensorRT | 전원 모드 · 클럭 |
|---|---|---|---|---|
| 11-30 ~ | Xavier NX 8 GB · L4T R35 REV 6.5 · Python 3.8.10 | 1.16.1 (컨테이너 `dustynv/onnxruntime:r35.4.1`) | 11.4 · 8.6.0 · 8.5.2 | 못 읽음(컨테이너). CPU 6 코어 1,420 MHz 로 찍힘 |

## 기록

| # | 날짜 시각 | 누가 | 묶음 | 실행 제공자 · 최적화 · 그 밖 | p50 / p95 (ms) | 집 PC 일치 | 적재 뒤 여유 | 판정 | 원자료 · 메모 |
|---|---|---|---|---|---|---|---|---|---|
| 0 | 11-30 09:27 | 학습 담당 | r3 | **집 PC** RTX 5060 Ti · CUDA · all (onnxruntime 1.32) | 50.9 / 54.6 | 1.000 | — | 비교 기준 | manual/07 리허설 |
| 1 | 11-30 10:47 | 담당자 | r3 IR 9 사본 (손질) | CUDA · off | 743.3 / 774.9 | 1.000 | 2,774 MB | ✅ (사본) | `run1_1047_ir9-noopt/` — 원본 묶음 해시와 다름 |
| 2 | 11-30 20:00 | 담당자 | r3 원본 | CUDA · (적재 실패) | — | — | — | ❌ | `run2_2000_original/` — `IR version 10, max 9` |
| 3 | 12-01 00:40 | 학습 담당 | **r3-op17** (opset 17 · IR 9 로 다시 내보냄) | 집 PC onnxruntime 1.16.1 CPU · all | 적재만 3.7 s | test 2,572 행 r3 와 1.000 (GPU) | — | ✅ 형식 | docs/08 §2 |
| 4 | 12-01 09:21 | 담당자 | r3-op17 | CUDA · all | — | — | — | ❌ | 컨테이너 GPU 그룹 없음 (`NvRmMemInitNvmap … Permission denied`) |
| 5 | 12-01 09:23 | 담당자 | r3-op17 | CUDA · all · `--group-add 44` | — | — | — | ❌ | `run3_1201_op17_opt-on_segv/` — 세그폴트 |
| 6 | 12-01 09:35 | 담당자 | r3-op17 | CUDA · off | 743.0 / 775.2 | 1.000 | 2,812 MB | ✅ **지금 운영** | `run4_1201_op17_opt-off/` · 09:40 상주 laya-edge 를 이 묶음으로 |
| 7 | 11-30 11:49 ~ 12-01 10:43 | (운영) | r3 사본 → op17 | 수집기에서 잰 값 (중계·HTTP 포함) | 838 / 1,206 | 규칙과 1.000 (1,355 분) | — | ✅ | reports/2026-11-30_r3/shadow |
| 8 | 12-01 11:3x | 학습 담당 | r3-op17 | **집 PC** onnxruntime 1.32 CUDA · off / basic / extended / all | 52.0 · 51.0 · 49.0 · 49.5 (p50) | 40/40 모두 | — | 참고 | `jetson_optimize.sh` 리허설 — 최적화 단계 차이 4 % 안쪽 |
| 9a | 12-01 11:54 | 담당자 | r3-op17 | CUDA · off | 741.4 / 790.8 | 150/150 | 측정 전 5,073 MB (laya-edge 멈춤) | ✅ | `run5_1201_optimize/` — `jetson_optimize.sh` 한 번(11:54 ~ 11:57, laya-edge 멈춘 4 분). 적재 15.3 s |
| 9b | 〃 | 〃 | 〃 | CUDA · **basic** | 742.6 / 820.6 | 150/150 | 〃 | ✅ 빠르지 않음 | 지연은 off 와 같다. 적재만 7.3 s 로 절반 |
| 9c | 〃 | 〃 | 〃 | CUDA · extended · all | — | — | — | ❌ | 세그폴트(-11) — 1.16.1 은 **basic 까지만** 된다 |
| 9d | 〃 | 〃 | 〃 | TensorRT 8.5 · off · all | — | — | — | ❌ | 세그폴트. `fillLayer.cpp … isValidDims(dimensions)` — 동적 길이의 `ConstantOfShape` 를 TensorRT 8.5 가 못 받는다(엔진 만들기 전에 실패) |

**9 판정 (12-01):** onnxruntime 1.16.1 에서 고를 수 있는 것은 off · basic 둘이고 지연 차이가 없다 → **운영은 off 그대로**(바꿀 이유 없음). 이 판에서 더 빠르게 할 길은 없다. 남은 후보는 C(전원 모드)와 D(onnxruntime 1.18 측정용 venv), TensorRT 는 고정 길이 사본을 따로 내보내야 해서 뒤로.

## 다음에 잴 것 (docs/08 §4)

| 순서 | 무엇 | 도구 | 바라는 것 |
|---|---|---|---|
| ~~A~~ | ✅ #9 — basic 까지 됨, 지연 차이 없음 | | |
| ~~B~~ | ❌ #9 — TensorRT 8.5 가 동적 `ConstantOfShape` 에서 실패. 다시 하려면 고정 길이(1,305 토큰) 사본 내보내기가 먼저 | | |
| C | 전원 모드·클럭 확인 (`nvpmodel -q`, `jetson_clocks --show`) — 최고 모드가 아니면 바꾼 뒤 A·B 다시 | 호스트에서 담당자 (시스템 변경 허락) | 같은 조합에서 몇 % 빨라지는지 |
| D | (선택) onnxruntime-gpu 1.18.0 (Jetson Zoo JP 5.1.2 cp38) 측정용 venv · A·B 다시 | 담당자 | 1.16 의 세그폴트가 사라지는지 · 지연 |
