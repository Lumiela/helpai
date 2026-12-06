# api 0.9.25 — 히터 '제습 데움'

| 항목 | 값 |
|---|---|
| 기준 | `main` 8c9dc2b (api 0.9.24, 운영 중) |
| 패치 | `api-0.9.25_dry.patch` (sha256 `85cb3608…8fd7`) |
| 설계 | [docs/15](../../docs/15_습한날_히터_제습데움_설계와_제어평가.md) §4 |
| 사용자 결정 | "규칙부터 구현" → "01:25 평가 뒤 배포"(2026-12-07) |
| 상태 | ✅ 12-07 01:27 운영 반영 (`main` 56922f3, 52b0250 위로 rebase, 자동 반영 성공). 되돌리기 이미지 `smartcube-api:0.9.24-bak-auto-20261207-012718` |

## 1. 바꾼 파일

| 파일 | 내용 |
|---|---|
| `api/app/autoctl.py` | `HEATER_DRY`(기본 1) · 상수 3 개 · `_dry_state()` · `_heater()` 켬 · 끔 줄 · 제습 중 Laya '끔' 건너뜀 · `device_view.dry` |
| `api/app/main.py` | VERSION 0.9.25 |
| `api/README.md` | 0.9.25 절 |
| `api/tests/test_autoctl_heater.py` | `DryHeatTests` 10 개 |

## 2. 동작

| 상태 | 켬 | 끔 |
|---|---|---|
| 제습 아님 (0.9.24 그대로) | 온도 < 최저 | 온도 ≥ 최저 + 1 ℃ |
| 제습 (습도 > 최대, ≤ 최대 − 3 %p 면 나옴) | 온도 < 최저 + 2 ℃ | 온도 ≥ 최저 + 3 ℃ (최대 − 1 ℃ 넘지 않게) |

장미(낮 22 ~ 30 · 밤 20 ~ 30 ℃, 습도 60 ~ 70 %): 제습은 습도 > 70 % 에 들어가 ≤ 67 % 에 나옴. 낮 24 ℃ 아래 켬 · 25 ℃ 끔, 밤 22 ℃ 아래 켬 · 23 ℃ 끔.
강제 한도(28 ℃ · 10 분 → 2 분 쉼 · 시간당 45 분 · 데이터 이상 · 보고 끊김)와 최소 유지 3 분이 먼저.

## 3. 적용 · 되돌리기

```bash
git apply --check api-0.9.25_dry.patch && git apply api-0.9.25_dry.patch     # main 8c9dc2b 위
cd api && python -m unittest discover -s tests -t .                          # 205 개 OK
```

- 운영 반영은 `main` push → 자동 반영(naver-deploy: 시험 → 백업 태그 → 교체 → /health 버전 확인 → 실패 시 되돌림).
- 끄기: `HEATER_DRY=0`(compose 환경 변수, 서버 담당). 되돌리기: `docker tag smartcube-api:0.9.24-bak-auto-<시각> smartcube-api:2 && cd /data && docker compose up -d --no-build --force-recreate api`.

## 4. 확인한 것 / 못 한 것

| 확인한 것 | 못 한 것 |
|---|---|
| 시험 205 개 통과 (Python 3.11 scratch venv) | 운영 큐브에서의 실제 동작 |
| 기본 습도(시험 70 %, 가짜 작물 최대 80 %)에서는 0.9.24 와 같은 출력 | 팬 100 % 에서 히터가 최저 + 3 ℃ 에 닿는지(docs/15 F5: 어림 실내 + 2 ℃) |
| 화요일 관문 영향 없음: `hw_switch_gate` 는 Laya ↔ 수집기 r5 정답(`baseline`) 비교 | `LAYA_HEATER=1` 로 켠 운영에서 제습 중 Laya '끔' 건너뜀 — 시험으로만 확인 |
