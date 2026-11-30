# 젯슨 GPU 실측 체크리스트 — r3 (`2026-11-30_r3-op17`, FP16) · 한 장

자세한 설명·문제 해결은 [manual/05](05_젯슨_GPU_실측.md)(§ 번호) · [manual/04 "젯슨 — GPU 실측"](04_문제해결.md). **운영(laya-edge·`current`·수집기)은 바꾸지 않는다.**
②~⑤ 는 `bash scripts/jetson_quicktest.sh` 가 한 번에 한다(venv·휠 설치 뒤) — 담당자에게 넘길 때는 [manual/07](07_담당자_인수인계_젯슨_테스트.md).

## ① 출발 전 — 집 PC (§1)
- [ ] 코드 push 됨 (`decision_model`, r3 로 갱신한 커밋 이후 — `edge/gpu_server.py` 가 있어야 함) — 젯슨은 `git pull` 로 받는다
- [ ] 묶음 `bundles/2026-11-30_r3-op17.tar` (810 MB) · 꾸러미 `bundles/2026-11-30_r3-op17_jetson_check.tar` (1 MB) 있음 — 없으면 `python scripts\jetson_check_kit.py --rev 2026-11-30_r3-op17 --data data\dataset_r3 --n 200`
- [ ] 두 tar 를 젯슨 `/data/laya/incoming/` 로 (`scp` 또는 USB)
- [ ] 젯슨 관리자 허락(Q13): onnxruntime-gpu 휠 설치 · 필요하면 `nvidia-jetpack` · 측정 중 전원 모드
- 묶음 SHA256 = `e6048ef063aff34f26b4cc53c0e4e7c1c9e54d68f6265decf276c1ad2cef7bc0`

## ② 젯슨 준비 (§2~6)
- [ ] `cat /etc/nv_tegra_release` → **R35.x** · `python3 --version` → **3.8.x**
- [ ] `dpkg -l | grep -E 'libcudnn8 |tensorrt '` → cuDNN 8.6.x · TensorRT 8.5.x (없으면 §8 불가, §7 은 시도)
- [ ] `free -h` available **≥ 2.5 GB** · `df -h /data` **≥ 2 GB** · `docker ps` 기록
- [ ] `sudo nvpmodel -q` 기록 — **지금 모드로 먼저** 잰다
- [ ] `python3 -m venv ~/laya-gpu && source ~/laya-gpu/bin/activate && pip install -U pip`
- [ ] `pip install --only-binary=:all: "numpy<1.25" pyyaml tokenizers`
- [ ] Jetson Zoo 의 JetPack 5.1.x · cp38 **onnxruntime_gpu** 휠 설치 (`cp38m` 이면 `cp38` 로 이름 바꿈)
- [ ] `python -c "import onnxruntime as o; print(o.get_available_providers())"` → **`CUDAExecutionProvider` 있음**
- [ ] `cd ~/helpai-decision && git pull` → `ls edge/gpu_bench.py` 있음
- [ ] `sha256sum /data/laya/incoming/2026-11-30_r3-op17.tar` = 위 값
- [ ] `cd /data/laya/models && sudo tar -xf /data/laya/incoming/2026-11-30_r3-op17.tar` → `(cd 2026-11-30_r3-op17 && sha256sum -c --quiet SHA256SUMS && echo 해시 OK)`
- [ ] `mkdir -p ~/laya-check && tar -xf /data/laya/incoming/2026-11-30_r3-op17_jetson_check.tar -C ~/laya-check --strip-components=1`
- [ ] `python -m unittest tests.test_onnx_sequence` → **14 개 OK**
- [ ] ⚠ `current` 링크는 **그대로**

## ③ 실측 A — CUDA, 필수 (§7) · `M=/data/laya/models/2026-11-30_r3-op17; C=~/laya-check`
- [ ] 창 2: `tegrastats --interval 1000 | tee $C/tegrastats_cuda.log`
- [ ] `python edge/gpu_bench.py --model-dir $M --providers cuda,cpu --rows $C/test200.jsonl --n 50 --out $C/bench_cuda.json`
- [ ] `python -m helpai_decide predict --onnx-dir $M --providers cuda,cpu --data $C/test200.jsonl --out $C/pred_jetson_cuda.jsonl`
- [ ] `python -m helpai_decide compare --a $C/ref_pc_fp16.jsonl --b $C/pred_jetson_cuda.jsonl | tee $C/compare_cuda.txt`

| 판정 | 합격선 | 집 PC 기준 | 젯슨 값 | ✔ |
|---|---|---|---|---|
| 쓰는 실행 제공자 | `CUDAExecutionProvider` | CUDA | | ☐ |
| 지연 p95 (질문 5 개) | **< 2,000 ms** | 53 ms (p50 49) | | ☐ |
| 집 PC 와 최상위 답 일치 (질문별 최저) | **≥ 0.97** | 1.000 | | ☐ |
| NaN · 실패 | **0** | 0 | | ☐ |
| 적재 뒤 장비 여유 메모리 | **≥ 1,024 MB** | — | | ☐ |

## ④ 선택 (§8~9)
- [ ] TensorRT: `--providers tensorrt,cuda,cpu --trt-cache /data/laya/trt_cache/2026-11-30_r3-op17` 로 bench **두 번**(1 번째 = 엔진 만들기, 2 번째 값을 씀) → predict · compare
- [ ] CPU 참고: `gpu_bench.py --providers cpu --threads 6 --warmup 1 --n 5`
- [ ] (선택) 최대 전원 모드로 A 다시 — 전후 `jetson_clocks --store` / `--restore`

## ⑤ 마무리 (§10~12)
- [ ] `cd $C && tar -cf ~/jetson_result_2026-11-30_r3-op17.tar bench_*.json compare_*.txt tegrastats_*.log pred_jetson_*.jsonl`
- [ ] 집 PC 로 가져와 `reports/2026-11-30_r3/jetson/` 에 풀고 `README.md` 기록 표(§10) 채움 → 커밋 (push 는 승인 뒤)
- [ ] 전원 모드를 바꿨다면 되돌림 · `deactivate`
- [ ] docs/06 §2 상태표 · §8 결정 기록에 판정

| 결과 | 다음 (§11) |
|---|---|
| ③ 모두 ✔ | **GPU 경로 확정** → 파이썬 GPU laya-edge(같은 HTTP 계약) → 그 뒤 `current` 를 fp16 묶음으로 |
| p95 2~8 s | TensorRT(④) 값으로 다시 판정 · 안 되면 60 s 주기·질문 줄이기 |
| 일치 < 0.97 또는 NaN | fp32 ONNX 로 같은 명령 → FP16 문제인지 가림 |
| CUDA 를 못 씀 | 휠·라이브러리(manual/04) → 안 되면 `dustynv/onnxruntime:r35.x` 컨테이너 |
| 끝내 안 됨 | CPU 경로: 다음 회차에서 질문·state 줄이기 → INT8 |

측정 일시 ____________ · 측정자 ________ · L4T ________ · ORT ________ · 전원 모드 ____________ · 함께 돈 컨테이너 ____________
