# scripts/windows — 집 PC(Windows) 학습 스크립트 보관

r1 ~ r6 을 실제로 돌린 `F:\helpai-train` 의 스크립트 사본(2026-12-12). 그동안 저장소 밖에 있었다.

**경로가 `F:\helpai-train\…` 로 박혀 있다.** 다른 자리에서 쓰려면 파일 위쪽의 경로 상수를 고친다. 원래 자리는 `F:\helpai-train\` 바로 아래(`monitor\` · `tools\` 는 그 아래 같은 이름 폴더)이고, 저장소는 `F:\helpai-train\helpai-decision` 이었다.

| 파일 | 하는 일 |
|---|---|
| `install_torch.ps1` · `constraints.txt` | 가상환경에 PyTorch cu128 설치 · 판 고정 |
| `run_trial.ps1` · `training_trial.yaml` | 시험 학습(1 에폭, `data/trial`) |
| `run_train.py <rev> [데이터 폴더]` | 본 학습. 도는 동안 Windows 절전을 막고 GPU 를 30 초마다 기록 |
| `post_train_fp16.py <rev> <데이터> <비교 회차>` | 학습 뒤 전 과정(r2 ~ r6): ONNX → FP16 → 예측 · 보정 · 평가 → 묶음 → 실데이터 · 고장 주입 |
| `post_train.py <rev>` | r1 때의 INT8 판. 지금은 위의 것을 쓴다 |
| `after_train_r6.sh` | r6 학습 뒤 `post_train_fp16.py` → `r4_probe` → `r5_probe` → `r6_probe` 를 한 줄로 |
| `monitor/monitor.py <rev>` | 진행 화면 http://127.0.0.1:8099 |
| `tools/fault_inject_eval.py` | 고장 주입 평가 r2 까지의 판. r3 부터는 `scripts/fault_eval.py` |
| `tools/ort116_load_check.py` | 젯슨과 같은 onnxruntime 1.16.1 로 묶음이 열리는지 확인 |
| `tools/capture_monitor.sh` | 진행 화면을 일정 간격으로 캡처(기록 글용, 저장소 밖 도구를 부른다) |
| `tools/server_workdir_setup.sh` | 네이버 서버에 읽기 전용 작업 폴더 `~/laya-work` 만들기 |
| `laya-onnx_opset17.patch` | 내보내기 도구 수정 — 아래 |

## `laya-onnx_opset17.patch`

receptron/laya 커밋 `60d5ee6` 의 `export/export_onnx.py` 에 대한 수정. 이것이 없으면 젯슨(JetPack 5, onnxruntime 1.16)에서 열리는 묶음을 만들 수 없다.

- 기본 opset 17 · IR 9 (`LAYA_ONNX_OPSET` · `LAYA_ONNX_MAX_IR` · `LAYA_ONNX_DYNAMO` 로 바꿈), 변환이 남기는 `Split num_outputs` 고침
- `temperature_by_options` 가 없으면 빈 값

```bash
git clone https://github.com/receptron/laya ~/src/laya-onnx && cd ~/src/laya-onnx
git checkout 60d5ee6
git apply <이 저장소>/scripts/windows/laya-onnx_opset17.patch
```

원본은 MIT License, Copyright (c) 2026 Receptron. 패치에 원본 코드 일부가 들어 있다.

## 확인한 것 / 못 한 것

- 확인: 문법, 패치가 `60d5ee6` 에 그대로 적용되고 결과가 집 PC 의 수정본과 같음
- 못 한 것: 이 폴더에서 다시 실행해 보지는 않았다(내용은 r6 때 쓴 파일 그대로)
