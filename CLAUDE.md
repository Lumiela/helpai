# CLAUDE.md — decision_model 브랜치 작업 지침

이 저장소(Lumiela/helpai)의 **`decision_model` 브랜치**: 서버 InfluxDB 이력으로 결정 모델 Laya 를 학습(집 PC)하고 젯슨에서 추론만 하는 키트.
**먼저 `docs/06_작업_지침과_방향.md` 를 읽는다** — 현재 상태, 진행 단계, 열린 질문, 결정 기록이 거기 있다.

## 시작할 때
```bash
python -m unittest discover -s tests -t .     # 모두 OK 여야 작업 시작 (Windows 는 PYTHONUTF8=1)
git log --oneline -10
```

## 꼭 지킬 것
- **서버(main · backend 브랜치)·Hardware 는 고치지 않는다.** 읽기만. 이 checkout 의 fetch 는 `decision_model` 만 받으므로 `git fetch origin '+refs/heads/*:refs/remotes/all/*'` 뒤 `git show all/main:api/app/autoctl.py` 처럼 읽는다 — 운영 api 원본은 12-04 부터 `main`(0.9.21), `backend` 는 11-13 에 멈춤, 펌웨어는 `Hardware`(12-04 · cube-devkit-1.8.3).
- **큐브에 명령을 보내는 코드(서버 제어 라우트·MQTT)를 만들지 않는다** — docs/06 §5 의 단계 6 전까지. autoctl 이 켜진 큐브에 명령을 보내면 autoctl 이 꺼진다(docs/05 §7).
- **교사 라벨 기준은 서버 api 의 autoctl** (docs/05). 규칙을 바꾸면 시험 → 코드 → docs/04·05 순서.
- `features.py` 를 바꾸면 `FEATURE_VERSION` + 1, `configs/questions.yaml` 을 바꾸면 `version` + 1. 둘 다 데이터셋부터 다시.
- 토큰·키(`INFLUX_READ_TOKEN`, `LAYA_API_KEY`, HF 토큰, Supabase refresh token·anon 키)는 환경변수나 그 장비의 파일(0600)로만. 파일·명령 인자·커밋 금지.
- 모델·데이터·묶음(`data/ models/ runs/ bundles/`)은 git 에 넣지 않는다. 작은 결과만 `reports/<rev>/`. 예외: 학습에 쓴 데이터셋은 회차마다 gzip 으로 `datasets/<rev>/` 에, 그 원천 CSV 는 `datasets/raw/`, 운영 DB 덤프 · 재생 결과는 `datasets/hw/`, 수집기 · plug 기록은 `datasets/shadow/naver/`, 젯슨 자원 기록은 `datasets/jetson/` 에 넣는다(12-07 결정, `datasets/README.md` · MANIFEST) — 새 회차를 학습하면 같은 방식으로 더한다.
- 문서는 한국어, 표 위주, "확인한 것 / 못 한 것" 구분. 코드와 문서가 다르면 코드가 맞다.
- 커밋은 시험 통과 상태로, `decision_model` 브랜치에만. 진행하면 docs/06 §2 상태표·§8 결정 기록을 같이 고친다.

## 구조 한 줄씩
- `helpai_decide/` 학습·추론 공용 패키지 (핵심은 pyyaml 만) — `python -m helpai_decide --help`
- `edge/` 젯슨 laya-edge 추론 서버(Node, CPU, `/v1/systemone`) + 젯슨 compose · `edge/gpu_bench.py` GPU 실측
- `helpai_decide/onnx_predictor.py` Node laya-edge 전·후처리의 파이썬 판(ONNX Runtime CUDA/TensorRT/CPU). **Python 3.8 문법만**(젯슨 JetPack 5). 바꾸면 `tests/test_onnx_sequence.py` 와 Node 판 대조(manual/05)
- `helpai_decide/collector.py` shadow 수집기 — 서버 GET 만(values·status·auto·history), `ApiClient` 에 쓰기 경로를 더하지 말 것
- `scripts/pipeline.sh` 집 PC 학습 전 과정 · `scripts/jetson_check_kit.py` 젯슨 실측 꾸러미 · `scripts/jetson_quicktest.sh` 젯슨 실측 한 번에(manual/07)
- `scripts/export_r4.py` 서버 InfluxDB 를 SSH 로 읽기만 해서 r4 실데이터 CSV(조도계 오류값 분리) · `scripts/r4_probe.py` r4 관문 점검(범위 6 가지·센서 고장·극단값·실제 조도 튐·12-03 고장 실례·제어 뒤 결과 지표 `helpai_decide/outcome.py`)
- `scripts/laya_ctl_report.py` 수집기 기록으로 서버 Laya 자율제어(api 0.9.13+) 정리 — 명령 출처·Laya 답 없음·팬 왕복·plug-agent 차단 직전(data_suspect 연속) · 결과 `reports/<rev>/control/` · `scripts/laya_ops_report.py` 여러 날 시간대별 운영 정리(범위 밖 시간·plug 전력량·그림 `--fig`)
- `scripts/windows/` 집 PC 학습 스크립트 사본 · 내보내기 도구 패치(README 참고) · `scripts/pack_datasets.py` `datasets/` 묶기 · `scripts/baseline_r6.py` r6 와 일반 모델 비교
- `server_patches/` 서버 담당에게 넘기는 패치(사용자 결정이 있을 때만, `main` 은 고치지 않음) — `api-0.9.23_heater` 히터·가습 자동 제어, `api-0.9.25_dry` 제습 데움, `api-0.9.27_target` 범위 안 목표 추종(0.9.27 · 0.9.28 운영), `api-0.9.30_pwm` 히터 PWM 계단(운영, `HEATER_PWM` 기본 0), `api-0.9.33_laya_sync` r6 판단 동기화 + 프론트 Laya 판단 칸(운영 12-08, 스위치 꺼짐), `api-0.9.34_night` 밤 보정 · 불일치 오판 무시 + 12-08 전원 꺼짐 사고 기록(운영 12-09). 운영 반영은 이 저장소 세션이 사용자 승인으로 `main` 에 push 한 것
- `docs/00~20`(08 = 젯슨 onnxruntime 판 호환, 09 = 서버·젯슨·데이터 보완 방향, 10 = 히터·가습 계획과 이상 감지, **11 = 지금 작업 체크리스트 — 작업할 때 따라가고 끝나면 기록**, 12 = r5 히터·가습 사전 학습 계획·흐름, 13 = 히터·가습 자율제어 화요일 계획·서버 설계서, 14 = 프론트 UI/UX 점검·보완안, 15 = 습한 날 제습 데움, 16 = 메뉴 통일·조작 화면, 17 = 범위 안 목표 추종, 18 = r6 목표 추종 학습 계획, 19 = 히터 PWM 서버·학습 공통 사양 — 사례 `configs/golden/heater_pwm_v1.json`, 20 = 내부 순환팬(fan2) 자동 제어 계획), `manual/01~10`(09 = 담당자 젯슨 최적화, 10 = 담당자 r5 배포), 회차 기록 `reports/<rev>/README.md`

## 환경
- 서버: 네이버 클라우드 `smartcubens.duckdns.org` (api·InfluxDB, 조회 창구 `/influx`)
- 학습: 집 PC RTX 5060 Ti 16 GB, PyTorch cu128, laya 0.5.5 — r1 은 WSL 대신 Windows `F:\helpai-train\.venv`(학습)·`.venv-gpu`(onnxruntime-gpu 평가)
- 추론: 젯슨 Xavier NX 8 GB, JetPack 5. r1 묶음은 **FP16(GPU 용)** — GPU 실측(manual/05) 뒤 경로 확정. Node laya-edge(`@receptron/laya` 0.2.0)는 CPU 전용
