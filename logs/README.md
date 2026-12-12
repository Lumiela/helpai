# 집 PC 학습 로그 (r1 ~ r6)

`F:\helpai-train\logs` 의 사본. 회차 이름은 `reports/` · `datasets/` 와 같다. 경로 속 Windows 사용자 이름만 `<user>` 로 바꿨고 나머지는 그대로다.

| 파일 | 내용 |
|---|---|
| `train_<회차>.log` · `train_<회차>_gpu.csv` | 학습 출력 · 학습 중 GPU 기록 |
| `post_<회차>.log` · `.json` | 학습 뒤 보정 · 내보내기 · 평가 |
| `probe_*` · `r5probe_*` · `fault_*` · `predict_gpu_*` · `convert_fp16_*` | 회차별 추가 점검 |
| `dataset_r6.log` · `after_2026-12-07_r6.log` | r6 데이터셋 만들기 · 학습 뒤 묶음 실행 |
| `trial_*` | 첫 시험 학습 |

`trial_train.log` · `predict_gpu_2026-11-28_r1.log` 는 UTF-16 이던 것을 UTF-8 로 바꿔 넣었다. 패키지 설치 · 기반 모델 내려받기 로그는 넣지 않았다.
