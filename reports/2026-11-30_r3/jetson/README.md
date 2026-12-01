# r3 젯슨 GPU 실측 결과 (2026-11-30, 백엔드 담당자)

받은 날 2026-12-01. 담당자 회신(manual/08 양식)과 결과 tar 두 개를 정리했다. 측정은 담당자가 했고, 이 문서의 판정은 집 PC 에서 manual/05 §11 로 내렸다.

## 1. 장비

| 항목 | 값 |
|---|---|
| L4T | R35 REVISION 6.5 (JetPack 5) |
| Python | 3.8.10 |
| onnxruntime | **1.16.1** (컨테이너 `dustynv/onnxruntime:r35.4.1`). Jetson Zoo 휠은 받지 못했다(봇 확인 화면) — manual/05 §4 의 컨테이너 대안 |
| 실행 제공자 | TensorRT · CUDA · CPU |
| 메모리 | 전체 6,833 MB. 측정 전 available 5,010~5,853 MB |
| 같이 도는 것 | `laya-edge`(컨테이너 `helpai-laya-gpu:r3`), systemd `crop-infer`·`leafdx-api`(CPU) |

## 2. 두 번 잰 결과

| | run1 `run1_1047_ir9-noopt/` (10:47) | run2 `run2_2000_original/` (20:00) |
|---|---|---|
| 모델 | **측정용 사본** `/data/laya/models_ir9/2026-11-30_r3` — `laya.onnx` 의 IR 판 바이트만 10 → 9 | **원본 묶음** `/data/laya/models/2026-11-30_r3` (해시 ✅) |
| 세션 | 그래프 최적화 끔 (`sitecustomize` 로 덮음) | 같음 |
| 1~5 단계 | ✅ | ✅ (컨테이너 안 `python`→3.8, `/etc/nv_tegra_release` 를 넣고 세 번째 시도) |
| 적재 | 7.9 s · 첫 호출 868 ms | ❌ `Unsupported model IR version: 10, max supported IR version: 9` |
| 지연 (50 번, 호출당 약 1,305 토큰) | p50 **743.3** · p95 **774.9** · 최대 787.7 ms | — |
| 실패 · NaN | 0 · 0 | — |
| 집 PC 와 최상위 답 일치 (test 200 행) | **1.000** (다섯 질문 모두 200/200, 확률 차이 최대 0.00056) | — |
| 적재 뒤 여유 메모리 | **2,774 MB** (프로세스 RSS 3,343 MB) | — |

run1 의 조건(IR 9 사본 · 최적화 끔)은 tar 안에 적혀 있지 않고 담당자 회신에만 있다. 최적화를 켜면 CPU 는 `ReduceMean … Unrecognized attribute: axes` 로 적재 실패, CUDA 는 세션을 만들 때 세그폴트였다고 한다.

## 3. 판정 (manual/05 §11)

| 기준 | 결과 | |
|---|---|---|
| CUDA p95 < 2 s | 774.9 ms | ✅ |
| 집 PC 와 일치 ≥ 0.97 | 1.000 | ✅ |
| NaN 0 · 실패 0 | 0 · 0 | ✅ |
| 적재 뒤 여유 ≥ 1 GB | 2,774 MB | ✅ |
| **원본 묶음이 그대로 적재되나** | IR 10 이라 onnxruntime 1.16 이 못 읽음 | ❌ |

**GPU 경로는 된다(지연·정확도·메모리 모두 통과). 다만 지금 묶음 형식이 젯슨의 onnxruntime 1.16 과 맞지 않는다.** 원인은 집 PC 내보내기(`src/laya-onnx/export/export_onnx.py`)가 `opset_version=18, dynamo=True` 로 IR 10 파일을 만든 것이다(집 PC onnxruntime 1.32 는 읽는다). 지금 젯슨에서 상주 중인 `laya-edge` 도 측정용 사본·최적화 끔으로 돌고 있어서, 묶음 해시 검사와 맞지 않는 상태다.

743 ms 는 그래프 최적화를 끈 값이다. 집 PC 리허설은 최적화를 켠 채 p95 54.6 ms 였다. 최적화를 켤 수 있는 형식으로 다시 내보내면 젯슨 값도 달라질 수 있다(재지 않음). TensorRT(§8)는 재지 않았다.

## 4. A1b — 다시 내보낸 묶음 `2026-11-30_r3-op17` (2026-12-01, 집 PC)

| 확인 | 결과 |
|---|---|
| 내보내기 | 같은 `runs/2026-11-30_r3/model` 을 dynamo · **opset 17** 로. torch 의 18→17 변환이 남긴 `Split num_outputs` 28 개를 split 입력으로 바꾸고 **IR 9** 로 저장 (`src/laya-onnx/export/export_onnx.py` 로컬 수정, manual/04) |
| PyTorch ↔ ONNX fp32 | max \|dlogits\| 3.3e-6 |
| onnxruntime 1.16.1 (젯슨과 같은 판, CPU, 최적화 켬) | 원본 r3: `IR version: 10` 실패 · 담당자 방식(opset 18 + IR 9): `ReduceMean … axes` 실패 — 젯슨 오류 그대로 재현 · **op17: 적재 ✅**, test 40 행 답이 r3 GPU 답과 1 순위 40/40 (확률 차 ≤ 0.0004) |
| r3 FP16 ↔ op17 FP16 (GPU, test 2,572 행) | 다섯 질문 모두 **1.000** · 지연 중앙 53 ms · p95 58 ms |
| op17 fp32 ↔ FP16 | 1.000 |
| 묶음 | `bundles/2026-11-30_r3-op17.tar` 846 MB · SHA256 `e6048ef063aff34f26b4cc53c0e4e7c1c9e54d68f6265decf276c1ad2cef7bc0` · 보정·평가 보고서는 r3 것(가중치·답이 같다) · `bundle verify` 통과 |
| 실측 꾸러미 | `bundles/2026-11-30_r3-op17_jetson_check.tar` · SHA256 `2d19d1e1dd2e1d7a7141b4fd3b0afb69d012ac40008654e84095ea523d74dfc2` |
| quicktest 리허설 (집 PC GPU) | 해시·풀기·시험 ✅ · p95 56.8 ms · 일치 1.000 · ❌ 4 건은 젯슨에서만 보는 항목(L4T·Python 3.8·메모리) |

젯슨에서는 아직 안 돌렸다. 최적화를 켠 젯슨 지연은 다시 재야 안다.

## 5. 젯슨 재측정 — `2026-11-30_r3-op17` (2026-12-01 09:21~09:40, 담당자)

같은 컨테이너(onnxruntime 1.16.1), 코드 `1dad976`. 세 번 돌렸다(`run4_…/quicktest_run_3tries.log`).

| 시도 | 조건 | 결과 |
|---|---|---|
| 1 (09:21) | 그래프 최적화 켬 | ❌ CUDA 초기화 실패 `NvRmMemInitNvmap failed with Permission denied` — 컨테이너에 GPU 장치 그룹이 없음(설정 문제, 모델 무관) |
| 2 (09:23) `run3_1201_op17_opt-on_segv/` | 최적화 켬 · `--group-add 44`(video) | ❌ bench · predict 모두 **세그폴트** (CUDA 세션 만들 때) |
| 3 (09:35) `run4_1201_op17_opt-off/` | 최적화 끔 (`sitecustomize`) | ✅ 모두 통과 — 1~5 단계(원본 묶음 해시 그대로) · 적재 7.7 s · 첫 호출 961 ms · p50 **743.0** / p95 **775.2** / 최대 787.5 ms · 실패·NaN 0 · 집 PC 일치 **1.000** (200/200) · 적재 뒤 여유 **2,812 MB** · GPU(GR3D) 사용률 84~99 % |

통과 뒤 담당자가 상주 `laya-edge` 를 op17 묶음으로 새로 만들어 09:40 에 띄웠다(로그 끝 줄). 최적화를 끈 채인지는 로그에 없다.

판정:
- **A1b ✅** — IR 바이트 손질 없이 원본 묶음이 젯슨에서 열리고 해시 검사를 통과한다. 지연·일치·메모리는 manual/05 §11 통과(p95 775 ms < 2 s).
- **최적화 켬 + CUDA 는 여전히 세그폴트.** opset 18 의 `ReduceMean axes` 문제(§4)는 없어졌지만, onnxruntime 1.16.1 의 CUDA 쪽 그래프 최적화가 이 모델(FP16)에서 깨진다. 집 PC 확인은 CPU 로만 했어서 이 경우를 못 잡았다.
- 743 ms 는 최적화를 끈 값이고 집 PC(RTX 5060 Ti, 최적화 켬)는 53 ms. 지금 기준(p95 < 2 s, 수집 60 초마다 한 번)으로는 충분하다.

## 6. 다음

1. 지금 상태로 shadow 기록을 시작해도 된다(최적화 끔, p95 775 ms).
2. 더 빠르게 하려면 (선택): 최적화 단계를 `basic`·`extended` 로 나눠 어느 단계에서 깨지는지 보기, 또는 TensorRT(`TRT=1`, manual/05 §8). 둘 다 담당자 측정이 필요하다.
3. 학습 뒤 단계의 onnxruntime 1.16 적재 확인은 CPU 로만 한다 — CUDA 최적화 문제는 젯슨에서만 보인다는 것을 manual/04 에 적어 둔다.

## 7. 같이 온 것 (이 저장소 밖)

- 플러그 결과(`plug_result_2026-11-30.tar`)와 담당자 회신 원문은 plug 프로젝트 개인 보관 쪽에 뒀다. plug-agent 는 젯슨이 아니라 네이버 서버에 MQTT 경로로 올라갔고, 단계 C(C3·C4·C8)와 단계 D(큐브 연결)를 11-30 에 했다고 한다.
- 수집기는 네이버 서버에서 인스턴스 `jetson-01` 로 이미 돌고 있다고 한다. plug-agent 기록에 r3 의 `data_suspect` 경보가 11-30 11:51~13:21 에 4 번 있다.
- 담당자 질문 2-4-2 "테스트 뒤 젯슨에 남긴 것(가상환경·`/data/laya/models/2026-11-30_r3`·plug-agent)을 그대로 둬도 되나" — 답하지 않았다.
