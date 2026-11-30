# helpai — plug_agent (큐브 전원 긴급 정지·수동 종료)

Shelly Plug M Gen3 로 **큐브 전체 전원**을 **긴급 정지(래치)** 하고 **수동으로 끄고 켠다**. 현장 젯슨에서 인터넷 없이도 동작한다.
Laya(decision_model)는 **경보**만 낸다(전원이 꺼져 있거나 데이터가 낡았을 때는 내지 않는다). 끄고 켜는 것은 사람이다.

| 원칙 | 내용 |
|---|---|
| 래치는 플러그 안에 | 긴급 정지 상태와 우선순위(긴급 정지 > 수동)는 플러그 스크립트(`device/helpai-estop.js`) + KVS 가 지킨다. agent·젯슨·인터넷이 꺼져도 유지 |
| 두 경로 | 현장 LAN(HTTP RPC)과 클라우드 MQTT(인스턴스 ACL 그대로). 긴급 정지는 두 경로로 동시에 |
| 네트워크 끊김 ≠ 정지 | 통신이 끊겨도 아무것도 끄지 않는다 |
| 기존 시스템 변경 0 | `backend` 브랜치(서버)·`decision_model` 의 젯슨 설정(laya-edge·collector)을 건드리지 않는다. 별도 compose 프로젝트 |

## 다른 브랜치와의 관계 ([Lumiela/helpai](https://github.com/Lumiela/helpai))

| 브랜치 | 관계 |
|---|---|
| `backend` | 클라우드 브로커(mosquitto·nginx stream 8443). 플러그 토픽을 큐브 SN 아래(`device/helpai.cube/<SN>/plug/…`)에 두어 기존 인스턴스 ACL 로 통과 — 서버 수정 없음 |
| `decision_model` | 젯슨 수집기 기록(`/data/collector/logs/shadow-*.jsonl`)을 **읽기 전용**으로 받아 Laya 경보를 만든다. 젯슨 전체 배포 순서는 그 브랜치의 `manual/06_이식_배포_한눈에.md` |
| `Hardware` | 큐브 ESP32. 플러그가 끊는 전원에 ESP32 도 포함된다 |

## 문서

| 문서 | 내용 |
|---|---|
| [docs/00_설계.md](docs/00_설계.md) | 제약·구조·동작·장애·보안·실기 확인 목록(§13)·열린 질문(§14)·구현 상태(§17) |
| [**docs/02_젯슨_배포_매뉴얼.md**](docs/02_젯슨_배포_매뉴얼.md) | **젯슨에 올리기** — 준비물·설정·띄우기·플러그 설정·확인·Laya 경보·운영·되돌리기·문제 해결 |
| [docs/01_실기_확인_절차서.md](docs/01_실기_확인_절차서.md) | 전등으로 시작해 큐브까지 단계 A~E, 확인 항목 V1~V16 결과표 |
| [docs/03_백엔드_검토_안내.md](docs/03_백엔드_검토_안내.md) | **백엔드 담당자용** — 서버에 붙는 연결·토픽·근거, 가짜 플러그로 브로커 시험(`scripts/backend_check.sh`), 질문 R1~R9 |

## 지금 상태 (2026-11-30)

| 단계 | 코드·시험 | 실기 |
|---|---|---|
| 래치 스크립트 · 설정(provision) · LAN 제어 · 화면 · 자동 탐색 | ✅ | ✅ 노트북(11-28) |
| 클라우드 MQTT 경로 | ✅ 가짜 브로커 | ⏳ 브로커 정보 대기 (단계 B) |
| 젯슨에서 띄우기 | ✅ compose | ⏳ 젯슨 사용 허락 대기 (단계 C 를 젯슨에서) |
| 큐브 전원으로 | — | ⏳ 담당자와 일정 (단계 D) |
| 공장 AP 자동 설정(USB 동글) | ✅ 가짜 nmcli | ⏳ 젯슨·동글 (단계 E) |
| Laya 경보 | ✅ | ⏳ 수집기가 모델 답을 기록한 뒤 (decision_model 3b) |

## 빠른 시작 (젯슨) — 자세한 것은 [docs/02](docs/02_젯슨_배포_매뉴얼.md)

```bash
git clone -b plug_agent https://github.com/Lumiela/helpai.git ~/helpai-plug && cd ~/helpai-plug
cp .env.example .env && chmod 600 .env && nano .env              # AGENT_UI_KEY 필수. 브로커 값은 있으면
sudo mkdir -p /data/plug-agent/secrets && sudo chmod 700 /data/plug-agent/secrets
sudo cp plugs.example.yaml /data/plug-agent/plugs.yaml && sudo nano /data/plug-agent/plugs.yaml   # 플러그 MAC · 큐브 SN
docker compose up -d --build
# 화면: http://<젯슨 IP>:8090  (키 = AGENT_UI_KEY)
```

## 시험 (기기·모델 없이)

```bash
cd agent
python -m unittest discover -s tests -t .      # 145 개. Windows 는 PYTHONUTF8=1
```
가짜 Shelly(`tests/fake_shelly.py`)·가짜 브로커(`tests/fake_broker.py`)는 설계가 기대는 동작만 흉내 낸다 — 실기 동작을 보증하지 않는다.

## 명령 (같은 이미지)

```bash
docker compose run --rm plug-agent python -m plugagent <명령>
```

| 명령 | 하는 일 |
|---|---|
| `serve` | 화면·API + 감시 + Laya 경보 (컨테이너 기본) |
| `provision --cube CUBE001 [--wifi] [--dry-run]` | 공장 초기 플러그에 스크립트·인증·Matter 끄기·Wi-Fi·MQTT 넣기 (허용 목록 MAC·기종이 맞을 때만) |
| `finalize --cube CUBE001 --host <LAN 주소>` | 현장 Wi-Fi 접속 확인 뒤 공장 AP 끄기 |
| `discover [--subnet 192.168.0.0/24]` | LAN 의 Shelly 를 훑어 MAC·주소 표 (아무것도 쓰지 않음) |
| `status --cube CUBE001` | 한 플러그 상태 |
| `rpc --cube CUBE001 [--via lan\|mqtt] Method [key=value …]` | RPC 하나 (실기 확인용) |
| `watch --cube CUBE001 [--seconds 60]` | 클라우드에서 플러그 토픽 받아 보기 |
| `report [--since YYYY-MM-DD] [--out DIR]` | 기록으로 단계 C 근거 표 + MAC·주소·이름을 가린 기록 (`scripts/plug_check.sh` 가 부른다) |

## 폴더

| | |
|---|---|
| `device/helpai-estop.js` | 플러그에 올리는 래치 스크립트 (v3) |
| `scripts/plug_check.sh` | 젯슨에서 확인 결과를 tar 하나로 묶기 (docs/02 §6-1) — 읽기만 |
| `scripts/backend_check.sh` · `backend_check.py` · `fake_plug_mqtt.py` | 백엔드 점검 — 코드 시험 + 가짜 플러그로 실제 브로커·ACL 시험 (docs/03 §5) |
| `agent/plugagent/` | plug-agent — LAN·MQTT 제어, 감시, 기록, 화면, 프로비저닝, 자동 탐색, Laya 경보 |
| `agent/tests/` | 가짜 Shelly·가짜 브로커 시험 |
| `verify/` | 실기 확인용 RPC 인자(JSON) · `verify.env.example` · `run_stage_b.ps1` |
| `docker-compose.yml` | 젯슨 전용, 기존 compose 와 별도 프로젝트 `helpai-plug` |

## 올리지 않는 것 (`.gitignore`)

`.env`·`verify/*.env`(브로커·Wi-Fi 암호) · `verify/data/`(실기 기록, 실제 MAC·주소·플러그 암호) · 개인 글. 공개 저장소다.
