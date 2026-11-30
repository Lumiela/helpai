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

## 4. 다음

1. 같은 r3 가중치(`runs/2026-11-30_r3/model`)로 젯슨 onnxruntime 1.16 이 읽고 최적화할 수 있는 형식(IR ≤ 9, opset 17 등)으로 다시 내보내 → FP16 → 집 PC 비교 → 새 묶음. 재학습은 필요 없다.
2. 새 묶음으로 quicktest 를 **최적화 켠 채** 다시 재 달라고 담당자에게 요청. 통과하면 상주 `laya-edge` 를 원본 묶음(해시 검사 통과)으로 바꾼다.
3. 그 전까지 지금 상주 중인 사본은 shadow·기록 용도로만 둔다.

## 5. 같이 온 것 (이 저장소 밖)

- 플러그 결과(`plug_result_2026-11-30.tar`)와 담당자 회신 원문은 plug 프로젝트 개인 보관 쪽에 뒀다. plug-agent 는 젯슨이 아니라 네이버 서버에 MQTT 경로로 올라갔고, 단계 C(C3·C4·C8)와 단계 D(큐브 연결)를 11-30 에 했다고 한다.
- 수집기는 네이버 서버에서 인스턴스 `jetson-01` 로 이미 돌고 있다고 한다. plug-agent 기록에 r3 의 `data_suspect` 경보가 11-30 11:51~13:21 에 4 번 있다.
- 담당자 질문 2-4-2 "테스트 뒤 젯슨에 남긴 것(가상환경·`/data/laya/models/2026-11-30_r3`·plug-agent)을 그대로 둬도 되나" — 답하지 않았다.
