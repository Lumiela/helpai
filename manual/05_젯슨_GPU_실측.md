# 매뉴얼 05. 젯슨 GPU 실측 (Xavier NX — FP16 · ONNX Runtime CUDA/TensorRT)

작성 2026-11-29, **2026-11-30 r3 로 갱신 · 2026-12-01 묶음을 `-op17`(젯슨 onnxruntime 1.16 용 opset 17 · IR 9)로**. 대상 묶음 **`2026-11-30_r3-op17`(fp16, 입력 문장 판 4)** — 젯슨의 코드도 이 묶음을 만든 커밋 이후여야 한다(`git pull`). 이 문서만 따라 하면 젯슨에서 GPU 추론이 되는지, 얼마나 빠른지, 집 PC 와 같은 답을 내는지를 잰다.
**운영에는 아무것도 바꾸지 않는다** — 측정은 따로 만든 Python 환경에서 하고, laya-edge(`current` 링크)·수집기·서버 제어는 건드리지 않는다.
현장에서는 **[한 장 체크리스트](05_젯슨_GPU_실측_체크리스트.md)** 를 들고 하고, 막히면 이 문서의 같은 § 번호를 본다.

---

## 0. 무엇을 재고 무엇이 합격인가

| 재는 것 | 도구 | 합격 기준 | 근거 |
|---|---|---|---|
| GPU 로 도는가 | `edge/gpu_bench.py` 의 "쓰는 실행 제공자" | `CUDAExecutionProvider` 가 있어야 함 | — |
| 지연 (질문 5 개 한 번 호출) | `edge/gpu_bench.py` | **p95 < 2,000 ms** | docs/01 §2 `laya-edge.ask()` 시간 초과 2 s(GPU) · 8 s(CPU) |
| 집 PC 와 같은 답 (test 200 행) | `predict` → `compare` | 질문별 최상위 답 일치 **≥ 0.97** (집 PC 에서는 1.000) | docs/03 fp32↔INT8 기준과 같게 |
| NaN·실패 | `gpu_bench.py`·`predict` | **0** | FP16 오버플로 확인 |
| 메모리 | `gpu_bench.py` + `tegrastats` | 적재 뒤 장비 여유(MemAvailable) **≥ 1 GB** | docs/06 단계 2 |

집 PC(RTX 5060 Ti, ORT 1.32 CUDA)에서 같은 묶음으로 잰 기준: **p50 49 ms · p95 53 ms · 첫 호출 289 ms · 적재 3.2 s**, fp32↔FP16 일치 1.000 (`bench_pc_cuda.json`).
젯슨 추정(실측 아님): CUDA 0.5~1.5 s, TensorRT FP16 0.3~0.6 s. CPU INT8 은 15~30 s.

| 순서 | 할 일 | 어디서 | 예상 시간 |
|---|---|---|---|
| §1 | 꾸러미·묶음 만들어 옮기기 | 집 PC | 10~20 분 (810 MB 전송) |
| §2~3 | 젯슨 상태·전원 모드 기록 | 젯슨 | 5 분 |
| §4 | 측정용 Python 환경 | 젯슨 | 10~20 분 |
| §5~6 | 코드·묶음 받기, 시험 | 젯슨 | 5 분 |
| §7 | **실측 A — CUDA** (필수) | 젯슨 | 10 분 |
| §8 | 실측 B — TensorRT (선택) | 젯슨 | 20~60 분 (엔진 처음 만들 때) |
| §9 | 실측 C — CPU (선택, 비교용) | 젯슨 | 5 분 |
| §10~11 | 기록·판정 | 젯슨 → 집 PC | 10 분 |

---

## 1. 집 PC — 가져갈 것 만들고 옮기기

PowerShell, 저장소 폴더(`F:\helpai-train\helpai-decision`)에서. 학습 venv 의 파이썬을 쓴다.

```powershell
$env:PYTHONUTF8="1"; Set-Location F:\helpai-train\helpai-decision
& F:\helpai-train\.venv\Scripts\python.exe scripts\jetson_check_kit.py --rev 2026-11-30_r3-op17 --data data\dataset_r3 --n 200
Get-FileHash bundles\2026-11-30_r3-op17.tar -Algorithm SHA256
```

| 파일 | 크기 | 내용 |
|---|---|---|
| `bundles/2026-11-30_r3-op17.tar` | 810 MB | **FP16 묶음** — `laya.onnx`(FP16, 입출력 fp32) · `laya_config.json` · `tokenizer/` · `calibration.yaml` · `questions.yaml` · `eval_report.json` · `manifest.json` · `SHA256SUMS` |
| `bundles/2026-11-30_r3-op17_jetson_check.tar` | 1 MB | `test200.jsonl`·`test200.meta.jsonl`(test 앞 200 행, 합성) · `ref_pc_fp16.jsonl`·`ref_pc_fp32.jsonl`(집 PC 예측, 비교 기준) · `bench_pc_cuda.json` |

r3 묶음 tar 의 SHA256: `e6048ef063aff34f26b4cc53c0e4e7c1c9e54d68f6265decf276c1ad2cef7bc0` (2026-12-01 집 PC, opset 17 · IR 9 로 다시 내보낸 묶음). 꾸러미 tar: `2d19d1e1dd2e1d7a7141b4fd3b0afb69d012ac40008654e84095ea523d74dfc2`. 젯슨에서 같은지 본다.

옮기기 (Windows 10/11 의 OpenSSH `scp`, 또는 USB):
```powershell
scp bundles\2026-11-30_r3-op17.tar bundles\2026-11-30_r3-op17_jetson_check.tar <젯슨 계정>@<젯슨 주소>:/data/laya/incoming/
```
- 코드는 git 으로 간다(이미 push 됨). 모델·데이터는 git 에 없다.
- 두 tar 에는 토큰·키가 없다. 그래도 공용 장소에 올리지 않는다.

## 2. 젯슨 — 지금 상태 기록 (측정 전에)

```bash
cat /etc/nv_tegra_release                                     # R35.x = JetPack 5.1.x
dpkg -l | grep -E 'nvidia-l4t-core|cuda-runtime-11|libcudnn8 |tensorrt ' | awk '{print $2, $3}'
python3 --version                                             # 3.8.x
free -h; df -h /data
docker ps --format '{{.Names}}\t{{.Status}}'                  # 다른 컨테이너가 GPU·메모리를 쓰는지
sudo nvpmodel -q                                              # 지금 전원 모드 (예: NV Power Mode: MODE_15W_6CORE)
```

| 확인 | 기대 | 다르면 |
|---|---|---|
| L4T | R35.x | R32.x(JetPack 4) 면 이 문서의 휠·판이 맞지 않는다 — 기록만 하고 멈춘다 |
| cuDNN·TensorRT 패키지 | `libcudnn8 8.6.x`, `tensorrt 8.5.x` | 없으면 JetPack 구성요소가 덜 깔린 것. **시스템 패키지 설치는 젯슨 관리자와 상의**(`sudo apt install nvidia-jetpack`). CUDA 만 있으면 §7 은 될 수 있고 §8 은 안 된다 |
| `free -h` available | ≥ 2.5 GB | 묶음(FP16 약 0.8 GB) + ORT·CUDA 작업 메모리. 모자라면 쉬는 컨테이너를 잠시 멈추고 잰다(무엇을 멈췄는지 기록) |

출력은 모두 §10 의 기록 파일에 붙인다.

## 3. 젯슨 — 전원 모드

**먼저 지금 모드 그대로 잰다** — 운영 중 실제로 도는 모드이기 때문이다. 최대 모드 측정은 선택이다.

```bash
sudo nvpmodel -q --verbose | grep -E 'POWER_MODEL|NV Power Mode'   # 모드 번호·이름 목록
# (선택) 최대 성능으로 한 번 더 잴 때:
sudo jetson_clocks --store ~/jetson_clocks_before.conf             # 지금 클럭 저장
sudo nvpmodel -m <20W 6코어 모드 번호>                              # 목록에서 MODE_20W_6CORE 번호 확인
sudo jetson_clocks                                                 # 클럭 최대로 고정
# 측정 뒤 되돌리기:
sudo nvpmodel -m <원래 번호> && sudo jetson_clocks --restore ~/jetson_clocks_before.conf
```
- 코어 수가 바뀌는 모드 전환은 재부팅을 요구할 수 있다. 그 경우 최대 모드 측정은 건너뛴다.
- 전원 모드는 젯슨 전체(수집기 포함)에 영향 — 측정이 끝나면 반드시 되돌린다.

## 4. 젯슨 — 측정용 Python 환경 (호스트, 따로)

운영 컨테이너와 섞지 않으려고 홈에 venv 를 만든다. 끝나면 지워도 된다(§12).

```bash
sudo apt install -y python3-venv python3-pip          # 이미 있으면 건너뜀
python3 -m venv ~/laya-gpu && source ~/laya-gpu/bin/activate
pip install -U pip
pip install --only-binary=:all: "numpy<1.25" pyyaml tokenizers   # py3.8·aarch64 휠만 (Rust 빌드 방지)
```

**onnxruntime-gpu** — PyPI 판은 젯슨 GPU 를 못 쓴다. [Jetson Zoo](https://elinux.org/Jetson_Zoo#ONNX_Runtime) 의 ONNX Runtime 표에서 **JetPack 5.1.x · Python 3.8** 줄의 휠(onnxruntime_gpu-1.1x.x-cp38-cp38-linux_aarch64.whl)을 받는다.
```bash
cd ~ && wget -O onnxruntime_gpu-<판>-cp38-cp38-linux_aarch64.whl "<Jetson Zoo 의 링크>"
pip install ~/onnxruntime_gpu-<판>-cp38-cp38-linux_aarch64.whl
python -c "import onnxruntime as o; print(o.__version__, o.get_available_providers())"
```
| 결과 | 뜻 |
|---|---|
| `['TensorrtExecutionProvider', 'CUDAExecutionProvider', 'CPUExecutionProvider']` | §7·§8 모두 가능 |
| `['CUDAExecutionProvider', 'CPUExecutionProvider']` | §7 만 |
| `['CPUExecutionProvider']` 만 | GPU 판이 아니다 — 휠을 다시 확인(manual/04 젯슨 GPU) |

- pip 가 `is not a supported wheel on this platform` 이라면: 파일 이름 태그가 `cp38-cp38m` 인 휠이다 → `cp38-cp38` 로 이름만 바꿔 다시 설치.
- 휠을 구하지 못하면 대안: NVIDIA jetson-containers 의 `dustynv/onnxruntime:r35.x.x` 이미지(L4T 판과 같은 태그) 안에서 §6~9 를 돌린다 —
  `docker run --runtime nvidia -it --rm -v ~/helpai-decision:/w -v /data/laya:/data/laya -v ~/laya-check:/c <이미지> bash` 후 `/w` 에서 같은 명령 (`pip install pyyaml tokenizers` 먼저).

## 5. 젯슨 — 코드·묶음·꾸러미 받기

```bash
cd ~/helpai-decision && git pull && git log --oneline -3     # r3 로 갱신한 커밋 이후여야 함 — ls edge/gpu_server.py 가 있어야 한다
ls edge/gpu_bench.py helpai_decide/onnx_predictor.py

cd /data/laya/incoming && sha256sum 2026-11-30_r3-op17.tar        # §1 의 값과 같아야 함
cd /data/laya/models && sudo tar -xf /data/laya/incoming/2026-11-30_r3-op17.tar
(cd 2026-11-30_r3-op17 && sha256sum -c --quiet SHA256SUMS && echo 해시 OK)
grep -E '"precision"|"revision"' 2026-11-30_r3-op17/manifest.json  # "fp16", "2026-11-30_r3-op17"

mkdir -p ~/laya-check && tar -xf /data/laya/incoming/2026-11-30_r3-op17_jetson_check.tar -C ~/laya-check --strip-components=1
ls ~/laya-check                                               # test200.jsonl test200.meta.jsonl ref_pc_fp16.jsonl …
```
> ⚠ **`current` 링크는 바꾸지 않는다.** 지금 laya-edge(Node)는 CPU 전용이라 FP16 묶음을 주면 CPU FP16 으로 돌아 오히려 느려진다. GPU 로 운영할지는 §11 판정 뒤에 정한다.

## 6. 젯슨 — 키트가 Python 3.8 에서 도는지 시험

```bash
source ~/laya-gpu/bin/activate && cd ~/helpai-decision
python -m unittest tests.test_onnx_sequence -v                # 14 개 OK
python -m helpai_decide --help | head -5
```
실패하면 출력 전체를 §10 기록에 붙이고 멈춘다(3.8 에서 안 되는 문법·판 문제 — 집 PC 에서 고친다).

## 7. 실측 A — CUDA (필수)

창 2 개. 창 2 에서 메모리·GPU 사용률을 같이 기록한다.
```bash
# 창 2
tegrastats --interval 1000 | tee ~/laya-check/tegrastats_cuda.log     # 측정이 끝나면 Ctrl+C
```
```bash
# 창 1
source ~/laya-gpu/bin/activate && cd ~/helpai-decision
M=/data/laya/models/2026-11-30_r3-op17; C=~/laya-check

# A-1. 지연·메모리 (데우기 5 번 뒤 50 번, test 200 행을 돌아가며)
python edge/gpu_bench.py --model-dir $M --providers cuda,cpu --rows $C/test200.jsonl --n 50 --out $C/bench_cuda.json

# A-2. 집 PC 와 같은 답인가 (200 행, 몇 분)
python -m helpai_decide predict --onnx-dir $M --providers cuda,cpu --data $C/test200.jsonl --out $C/pred_jetson_cuda.jsonl
python -m helpai_decide compare --a $C/ref_pc_fp16.jsonl --b $C/pred_jetson_cuda.jsonl | tee $C/compare_cuda.txt
```

`gpu_bench.py` 출력 읽는 법:

| 줄 | 볼 것 |
|---|---|
| `적재 … · 쓰는 실행 제공자 [...]` | `CUDAExecutionProvider` 가 있어야 GPU. `⚠ 못 씀` 이 나오면 CPU 로 잰 것 — manual/04 |
| `첫 호출(차가운 상태)` | CUDA·cuDNN 초기화 포함. 서버는 적재 직후 한 번 데우면 된다 |
| `지연 … p50 · p95 · 최대` | **p95 < 2,000 ms** 가 합격선 |
| `메모리: 프로세스 … · 장비 여유 … → …` | 적재 뒤 여유 **≥ 1,024 MB** |
| `판정:` | ✅/❌ 요약. 끝 코드 0 = p95·실패 기준 통과 |

`compare` 는 JSON 뒤에 `최상위 답 일치율 최저 … — 통과/미달` 한 줄을 찍고(그래서 `.txt` 로 저장), 질문별 `top1_agreement` 가 0.97 미만이면 끝 코드가 0 이 아니다. 집 PC 에서는 1.000 이었다.
- `predict` 가 `logits 에 NaN/Inf` 로 실패하는 행이 있으면 FP16 오버플로다 → §11 의 "NaN" 줄.

## 8. 실측 B — TensorRT (선택: A 가 되면 더 빠르게)

```bash
mkdir -p /data/laya/trt_cache/2026-11-30_r3-op17
python edge/gpu_bench.py --model-dir $M --providers tensorrt,cuda,cpu --trt-cache /data/laya/trt_cache/2026-11-30_r3-op17 \
    --rows $C/test200.jsonl --n 50 --out $C/bench_trt_first.json       # 1 번째: 엔진 만들기 (수 분~수십 분)
python edge/gpu_bench.py --model-dir $M --providers tensorrt,cuda,cpu --trt-cache /data/laya/trt_cache/2026-11-30_r3-op17 \
    --rows $C/test200.jsonl --n 50 --out $C/bench_trt.json             # 2 번째: 캐시에서 — 이 숫자를 쓴다
python -m helpai_decide predict --onnx-dir $M --providers tensorrt,cuda,cpu --trt-cache /data/laya/trt_cache/2026-11-30_r3-op17 \
    --data $C/test200.jsonl --out $C/pred_jetson_trt.jsonl
python -m helpai_decide compare --a $C/ref_pc_fp16.jsonl --b $C/pred_jetson_trt.jsonl | tee $C/compare_trt.txt
```
- 키트는 TensorRT 에 FP16 · 엔진 캐시 · 입력 모양 범위(질문 1~8 개 · 토큰 8~1,024 · 선택지 2~16, 최적 5×320)를 준다(`onnx_predictor.trt_profile`). 범위 밖 요청은 엔진을 다시 만든다.
- TensorRT 8.5 가 못 받는 연산(예: opset 17 `LayerNormalization`)은 ONNX Runtime 이 CUDA 로 넘겨 섞어 돈다 — 로그 경고는 정상. 그래도 엔진 만들기가 실패하면 기록하고 §7 결과로 판정한다.
- 엔진 캐시는 **그 장비·그 TensorRT 판 전용**이다. 다른 젯슨으로 복사하지 않는다. 묶음이 바뀌면 캐시 폴더도 새로.
- 1 번째 실행 중 메모리를 많이 쓴다. `tegrastats` 의 RAM 이 7 GB 를 넘으면 다른 컨테이너를 잠시 멈추고 다시.
- 이 경로는 **집 PC 에서 돌려 보지 못했다**(PC 에는 TensorRT 라이브러리가 없어 CUDA 로 넘어감). 젯슨이 첫 확인이다.

## 9. 실측 C — CPU (선택, 비교용 한 줄)

```bash
python edge/gpu_bench.py --model-dir $M --providers cpu --threads 6 --rows $C/test200.jsonl --warmup 1 --n 5 --out $C/bench_cpu_fp16.json
```
- FP16 파일을 CPU 로 돌린 값이라 INT8 CPU 보다 느릴 수 있다. "GPU 가 몇 배 빠른가"를 보는 참고용.
- INT8 CPU 를 직접 재려면 r1 의 `runs/2026-11-28_r1/onnx_int8/` 폴더(425 MB, r3 는 INT8 을 만들지 않았다)를 옮겨 `--model-dir` 로 같은 명령 — 속도 참고용(문장 판이 달라 답 비교는 하지 않는다).

## 10. 기록 — `reports/2026-11-30_r3/jetson/`

젯슨에서 결과를 모아 집 PC 로 가져와 커밋한다(젯슨에는 push 인증을 두지 않는다).
```bash
cd ~/laya-check && tar -cf ~/jetson_result_2026-11-30_r3-op17.tar bench_*.json compare_*.txt tegrastats_*.log pred_jetson_*.jsonl
```
```powershell
scp <젯슨 계정>@<젯슨 주소>:~/jetson_result_2026-11-30_r3-op17.tar $env:TEMP\
New-Item -ItemType Directory -Force F:\helpai-train\helpai-decision\reports\2026-11-30_r3\jetson | Out-Null
tar -xf $env:TEMP\jetson_result_2026-11-30_r3-op17.tar -C F:\helpai-train\helpai-decision\reports\2026-11-30_r3\jetson
```
`pred_jetson_*.jsonl` 은 200 행이라 작다(약 160 KB). 그리고 `reports/2026-11-30_r3/jetson/README.md` 에 아래 표를 채운다.

```markdown
| 항목 | 값 |
|---|---|
| 측정 일시 · 측정자 | |
| L4T · JetPack · CUDA · cuDNN · TensorRT | (§2 출력) |
| onnxruntime 판 · 휠 출처 | |
| 전원 모드 (기본 / 최대) | |
| 함께 돈 컨테이너 | |
| 적재 시간 · 첫 호출 | CUDA: / TensorRT(캐시): |
| 지연 p50 · p95 · 최대 (ms) | CUDA: / TensorRT: / CPU: |
| 집 PC 와 최상위 답 일치 (질문별 최저) · 확률 차이 최대 | CUDA: / TensorRT: |
| NaN · 실패 | |
| 프로세스 메모리 · 적재 뒤 장비 여유 (MB) | |
| tegrastats 최고 RAM · GPU 사용률 | |
| 판정 (§11) | |
| 못 한 것 | |
```
커밋은 집 PC 에서, push 는 매번 승인 뒤(docs/06 §3).

## 11. 판정과 다음 일

| 결과 | 판정 | 다음 |
|---|---|---|
| CUDA(또는 TensorRT) p95 < 2 s · 일치 ≥ 0.97 · NaN 0 · 여유 ≥ 1 GB | **GPU 경로 확정** | 같은 venv(`~/laya-gpu`)로 **GPU 판 laya-edge**(`edge/gpu_server.py`, systemd)를 띄운다 — [manual/03 §5](03_젯슨_배포_매뉴얼.md). `current` 를 이 묶음으로, `LAYA_PROVIDERS` 는 더 빨랐던 쪽(cuda 또는 tensorrt) |
| p95 2~8 s | GPU 로 되지만 느림 | TensorRT(§8) 결과로 다시 판정. 그래도면 60 s 주기 유지, 질문·state 줄이기 |
| 일치 < 0.97 또는 NaN | FP16 수치 문제 | 같은 명령에 fp32 ONNX(집 PC `runs/…/onnx_fp32/`, 1.7 GB)로 CUDA 를 재서 원인이 FP16 인지 가린다. FP16 이면 LayerNorm 등 일부를 fp32 로 남기는 변환(`op_block_list`) 검토 |
| CUDA 실행 제공자를 못 씀 (휠·라이브러리) | 설치 문제 | manual/04 젯슨 GPU. 컨테이너 경로(§4 대안)로 다시 |
| 여유 메모리 < 1 GB | 메모리 | 쉬는 컨테이너 정리 뒤 재측정. 그래도 모자라면 팀과 젯슨 사용 정리 |
| GPU 가 끝내 안 됨 | CPU 경로 | 다음 회차에서 질문·state 줄이기(FEATURE_VERSION 4) → INT8 → CPU 실측 (reports/2026-11-28_r1 §9-5) |

판정을 docs/06 §2 상태표와 §8 결정 기록에 적는다.

## 12. 정리·되돌리기

```bash
deactivate                                   # 측정 venv 에서 나가기
# 전원 모드를 바꿨다면 §3 의 되돌리기
# 다 끝났고 필요 없으면:
rm -f ~/onnxruntime_gpu-*.whl     # ~/laya-gpu venv 는 GPU 판 laya-edge 가 쓴다 — GPU 경로가 안 됐을 때만 rm -rf ~/laya-gpu
sudo rm -rf /data/laya/trt_cache/2026-11-30_r3-op17   # TensorRT 를 계속 쓸 거면 남긴다
```
- `/data/laya/models/2026-11-30_r3-op17/` 은 남겨 둔다(파이썬 서버에서 쓴다). manual/03 §9 의 "지금 것 + 직전 것 2 개만" 규칙을 따른다.
- 운영 쪽(laya-edge·수집기·`current`)은 이 매뉴얼에서 바꾼 것이 없다.

## 13. 문제가 생기면

[manual/04](04_문제해결.md) 의 **"젯슨 — GPU 실측"** 표. 거기 없으면 출력 전체를 `reports/2026-11-30_r3/jetson/issue.txt` 로 남긴다(토큰·주소가 섞이지 않았는지 먼저 확인).
