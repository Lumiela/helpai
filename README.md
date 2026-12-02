# helpai — 스마트큐브

스마트큐브(작물 생육 큐브)의 화면·서버 api·작물 분석 파이프라인·추론 모델을 모은 저장소입니다.
큐브의 장치(ESP32 제어기·카메라)가 네이버 클라우드 서버로 값을 보내고, 이미지 모델 추론은 젯슨에서 합니다.

- 운영 서버: 네이버 클라우드 — https://smartcubens.duckdns.org
- 시험 서버: AWS — https://smartcubeaws.duckdns.org

## 저장소 구성 (main)

| 폴더 | 내용 | 반영되는 곳 |
|---|---|---|
| `frontend/` | 스마트큐브 화면 (React + Vite) | 네이버 화면 (`/data/web`) |
| `crop_monitor/` | 작물 분석 파이프라인 (LangGraph, 제미나이 검수) | 네이버 `/data/tools/crop_monitor` |
| `models/` | 추론 모델 (`growth/`·`disease/`) | 젯슨 추론 서버 |
| `api/` | 서버 api (FastAPI, 알림 이력 0.9.14부터) | 네이버 서버 자동 반영 (빌드·시험 통과 뒤 교체, 재시작 뒤 이상하면 이전 판으로 되돌림) |
| `hardware/`·`rose-disease/`·`rose-growth/` | 팀 자료 폴더 | - |
| `.github/workflows/aws-deploy-signal.yml` | 푸시하면 서버에 반영 신호를 보냄 | - |

## 전체 구성

```mermaid
%%{init: {'themeVariables': {'fontSize': '24px'}}}%%
flowchart LR
    dev["큐브 장치<br/>제어기·카메라"] -- "MQTT TLS 8443<br/>사진 업로드 443" --> naver
    user["브라우저"] -- "HTTPS 443" --> naver
    subgraph naver["네이버 클라우드 (운영)"]
        web["web (nginx)"] --> api["api"]
        api --> mq["mosquitto"]
        api --> influx["influxdb"]
    end
    naver -- "테일스케일" --> jetson
    subgraph jetson["젯슨 (GPU 추론)"]
        laya["laya-edge 8000"]
        leaf["leafdx-api 8001"]
        crop["crop-infer 8002"]
    end
    gh["GitHub main"] -- "Actions 신호" --> naver
    gh -. "모델 파일" .-> jetson
```

## 네이버 클라우드 서버 (운영)

화면·api·장치 연결·데이터 저장을 맡습니다. 젯슨에는 테일스케일로 닿습니다.

| 컨테이너 | 하는 일 | 열린 곳 |
|---|---|---|
| `web` | nginx — 화면, `/api/` 중계, MQTT TLS 종단(8443), InfluxDB 읽기 창구 | 80·443·8443 |
| `api` | 서버 api (장치 등록·실시간·제어·자동 제어·알림·리포트) | 내부 8000 |
| `mosquitto` | MQTT 브로커 | 서버 안 1883 |
| `influxdb` | 센서 값 저장 | 서버 안 8086 |
| `grafana` | 대시보드 | 서버 안 3000 |
| `collector` | Laya 수집기 | - |
| `plug-agent` | 전원 플러그 제어 (`/plug-api/`) | 내부 |
| `jetson-relay` | 젯슨 JupyterLab 중계 | 서버 안 |

호스트 서비스: `naver-deploy-hook.service`·`naver-deploy.path`·`naver-deploy.service`(자동 반영), `tailscaled`.

```text
/data
├── docker-compose.yml        # mosquitto·influxdb·grafana·web·api
├── .env                      # 비밀값 (저장소에 올리지 않음)
├── api/                      # api 소스·Dockerfile (저장소 api/ 와 같은 판)
├── web/                      # 화면 빌드 결과 (자동 반영이 씀)
├── nginx/                    # nginx.conf, default.conf
├── mosquitto/                # config·data·log
├── influxdb/                 # config·data
├── grafana/                  # data·provisioning
├── certbot-www/              # 인증서 발급용
├── reports/<인스턴스>/        # AI 리포트
├── snapshots/<인스턴스>/      # 카메라 사진
├── leafdx/<인스턴스>/         # 잎 판정 결과
├── tools/
│   ├── crop_monitor/         # 작물 분석 파이프라인 (자동 반영이 씀, .venv·out·secrets 는 유지)
│   ├── collector/            # Laya 수집기 상태·기록
│   ├── plug-agent/           # 전원 플러그 설정·기록
│   ├── laya-models/          # Laya 모델 판
│   └── *.py, *.sh            # 대시보드 생성·장치 계정 등 관리 도구
├── deploy/                   # 깃허브 자동 반영
│   ├── bin/                  # deploy.sh, hook.py, result.py, patch_crop_monitor.py
│   ├── config.env            # 저장소·브랜치(main)·폴더 이름
│   ├── env/                  # 화면 빌드 값 (저장소에 올리지 않음)
│   ├── state/                # 마지막 반영 커밋, 커밋별 결과
│   └── backup/               # 반영 전 화면·crop_monitor 백업 (최근 10개)
└── backup/                   # 그 밖의 백업
```

## 젯슨 (GPU 추론 서버)

이미지 모델 추론과 Laya 자동 제어 모델을 GPU로 돌립니다. 네이버 서버가 테일스케일로 부릅니다.

| 서비스 | 하는 일 | 포트 |
|---|---|---|
| `laya-edge` (컨테이너) | Laya 자동 제어 판단 | 8000 |
| `leafdx-api.service` | 잎 이상 판정 | 8001 |
| `crop-infer.service` | 생장 추론·높이 지도, `POST /yolo`, `POST /models/sync` | 8002 |
| `jupyter-gpu.service` | JupyterLab | 8888 |
| `model-sync.path` | 모델 동기화 신호를 받아 `sync.py` 실행 | - |

```text
/data
├── crop-infer/               # crop-infer 서버 (server.py, worker.py, yolo_worker.py, gpu_gate.py)
│   ├── config/
│   ├── src/
│   └── weights/rose/growth/  # 생장 모델 (models/growth/ 에서 받음)
├── leafdx-api/               # 잎 판정 서버 (server.py)
│   └── package/models/       # 잎 모델 (models/disease/ 에서 받음)
├── laya/                     # Laya 모델 (models, models_ir9, trt_cache, incoming)
├── model-sync/               # 깃허브 main 의 models/ 를 받아 검사·반영
│   ├── sync.py
│   ├── config.json           # 저장소·브랜치(main)·파일별 반영 위치
│   ├── state/  staging/  backup/
├── jupyter/                  # JupyterLab 가상환경
├── notebooks/                # height, rose_disease
└── docker/
```

## 자동 반영

| 브랜치 | 반영되는 곳 | Actions 가 기다리는 결과 |
|---|---|---|
| `main` | 네이버 클라우드(화면·crop_monitor) + 젯슨(모델) | 네이버 |
| `langgraph` | AWS 시험 서버(화면·crop_monitor) | AWS |

1. 푸시하면 GitHub Actions 가 서버에 "저장소를 다시 확인하라"는 신호만 보냅니다. 비밀값은 쓰지 않습니다.
2. 서버가 브랜치를 직접 받아, 바뀐 폴더만 시험합니다.
3. 시험을 통과한 폴더만 반영하고, 실패한 폴더는 이전 판을 그대로 둡니다. 실패하면 Actions 도 실패하고 푸시한 사람에게 알림이 갑니다.

`models/` 는 네이버 서버가 젯슨에 알리고, 젯슨이 main 에서 직접 받아 검사한 뒤 바꿉니다.

### 폴더별 시험

| 폴더 | 시험 |
|---|---|
| `frontend/` | `npm ci` → `npm run lint` → `npm test` → `vite build` |
| `crop_monitor/` | `requirements.txt`·`pyproject.toml` 이 지금 서버와 같은지 확인 → `pytest -m "not slow"` |
| `models/` | 내려받은 파일이 깃허브 파일과 같은지 → 모델이 열리는지 → 작업 종류와 클래스 이름이 지금 모델과 같은지 → 샘플 사진 추론 |

푸시 전에 같은 시험을 로컬에서 돌려 보면 실패를 줄일 수 있습니다.

### models 규칙

젯슨은 아래 다섯 이름만 받습니다. 다른 이름의 파일은 건너뜁니다.

| 파일 | 쓰는 곳 | 클래스 |
|---|---|---|
| `models/growth/yolov8m_best.pt` | 봉오리 위치 | bud |
| `models/growth/FastSAM-s.pt` | 봉오리 마스크 | (FastSAM) |
| `models/growth/yolo26m-cls_best.pt` | 생장 단계 | grade_four, grade_one, grade_three, grade_two, not_bud |
| `models/disease/leaf_seg_v8r2.pt` | 잎 찾기 | item |
| `models/disease/leaf_cls_yolov8m.pt` | 잎 상태 | black_spot, downy_mildew, healthy, insects_infected |

- 모델을 바꾸려면 같은 이름으로 덮어써서 올립니다.
- 클래스가 바뀌는 모델은 코드도 함께 바뀌어야 해서 자동으로 반영되지 않습니다.
- 한 커밋의 모델 중 하나라도 검사에 실패하면 그 커밋의 모델은 하나도 바뀌지 않습니다. 고친 뒤 다시 커밋하세요.
- 파일 하나가 100MB 를 넘으면 깃허브에 일반 방식으로 올릴 수 없습니다. Git LFS 로 올린 파일은 젯슨이 받지 않습니다.
- 젯슨 모델은 네이버 서버와 AWS 서버가 같이 씁니다. 바꾸면 두 서버의 결과가 함께 바뀝니다.
- 바뀌기 전 모델은 젯슨에 백업으로 남습니다.

## 올리면 안 되는 것

- `.env`, `.env.aws` 같은 환경 파일, API 키
- `node_modules/`, `dist/`, `dist-aws/`, `dist-naver/`
- `crop_monitor/out/` (실행 결과), `crop_monitor/secrets/` 안의 키 파일

공개 저장소라 한 번 올라간 비밀값은 지워도 기록에 남습니다.

## 알아 둘 것

- `crop_monitor/requirements.txt`·`pyproject.toml` 을 바꾸면 서버가 패키지를 자동으로 설치하지 않고 반영을 멈춥니다. 서버 담당자에게 알려 주세요.
- crop_monitor 의 젯슨 주소는 서버가 반영할 때 자기 쪽 값으로 바꿔 씁니다.
- AWS 화면은 네이버 api 를 조회만 합니다. 제어 버튼은 동작하지 않습니다.
- 반영 결과는 GitHub 의 Actions 탭에서 확인합니다.
