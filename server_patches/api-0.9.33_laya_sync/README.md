# api 0.9.33 — Laya r6 판단 동기화 + 프론트 'Laya 판단' 칸 (운영 반영, 스위치 모두 기본 꺼짐)

> **✅ E11-3 운영 반영 — 2026-12-08 21:18 push(사용자 "0.9.33 main 푸시하고 문서도 커밋해 줘"), `main` 740ce0b → ee8fd05 (fast-forward).**
> pre-push 는 `ALLOW_PUSH_CHECK=1`(main 이라 브랜치 규칙에 걸림), 나머지 검사(경로 · 5 MB · 토큰 · 인스턴스 ID · MAC · IP)는 손으로 돌려 0 건.
> 21:19:20 `/api/health` 0.9.33, 화면 번들 `index-Cj-G6WDm.js`. `/auto`: `laya.switches` 모두 꺼짐 · 판 `2026-12-07_r6` 연결 · `laya.heater.skipped` "4 선택지(r6) 답 — HEATER_PWM=0 이라 쓰지 않음" · `readings.temp_spot_max` 27.4 · 판정 11 초 전, 알림 없음.
> 못 한 것: 'Laya 판단' 화면 실물(개발자 도구 비밀번호 필요) · 서버 SSH(되돌리기 이미지 태그 이름). 재시작으로 판정 기억(히터 시간당 켬 · 온도 기록 · 오늘 급수 횟수 등)이 비었다.
>
> 만든 곳: 집 PC worktree(`all/main` 740ce0b = api 0.9.32에서 분기, detached).
> 스위치를 모두 끈 채 올리면 판단 · 송신은 0.9.32 와 같다. 바뀌는 것은 `/auto` 에 더해지는 칸, 화면의 'Laya 판단' 칸, 그리고 LAYA_HEATER=1 · HEATER_PWM=0 조합일 때의 경고 한 줄뿐이다.

| 항목 | 값 |
|---|---|
| 기준 | `main` 740ce0b (api 0.9.32) |
| 패치 | `api-0.9.33_laya_sync.patch` = `git diff 740ce0b ee8fd05 -- api frontend/src` (= **운영에 올린 것**, main ee8fd05) |
| sha256 | `c23d5b0b009e77c5afbcc217f653248bea460d41fdc1e1c75223f1028376ba44` |
| 규모 | 10 파일, +754 / −16. api: `autoctl.py` +109, `laya.py` +10, `main.py`(판), `README.md` +17, `tests/__init__.py` +3, 새 시험 `test_autoctl_laya_sync.py` 268 줄. 프론트: `backend.ts` +57, `autoLog.ts` +162, `AutoControlLog.tsx` +62, `autoLog.test.ts` +80 |
| 근거 | [운영평가 12-08](../../reports/2026-12-07_r6/control/2026-12-08_운영평가.md)의 P2 · P3 · P5, [docs/20](../../docs/20_내부순환팬_자동제어_계획.md) §2 |
| 체크리스트 | [docs/11](../../docs/11_작업_체크리스트.md) E11 |
| 사용자 결정 | "r6판단에 근거한 제어를 현재 서버와 프론트에서 확인하고 작동하도록" → 범위 1 ~ 3 단계 → "1+2단계로 진행" (12-08) |
| 상태 | ✅ 시험 통과(api 291 · 프론트 129 · tsc · vite build) · ✅ main 푸시 · 운영 반영(12-08 21:19) · ⏸ 스위치 켜기 |

## 1. 무엇을 · 왜

12-08 19:19 에 젯슨이 r6 로 바뀌었다. 하지만 서버는 r6 의 새 답을 거의 쓰지 않고, 화면에도 보이지 않았다(P5). 다음 셋이 원인이다.

| 문제 | 0.9.32 | 0.9.33 |
|---|---|---|
| 범위 안에서는 Laya 답을 안 씀 | 배기팬 · LED · 가습은 범위 안이면 목표 추종 규칙으로만 정함(`target_skip`) | `LAYA_IN_RANGE=1` 이면 범위 안에서도 Laya 답을 씀. 문턱 아래면 규칙 그대로 |
| r6 히터 답(올림 · 내림)이 켬 · 끔 경로에서 안 쓰임 | `LAYA_HEATER=1` 을 켜도 `HEATER_PWM=0` 이면 아무 일도 없음(알림도 없음) | `laya.heater.skipped` · `v6` 로 보여 주고, 스위치가 켜졌으면 알림 "HEATER_PWM=1 을 먼저 켜야 함" |
| 토양 센서 문제로 히터가 꺼짐(P3, 12-08 20:42) | Laya 데이터 이상(확신 ≥ 0.8)이면 까닭과 상관없이 히터 · 가습 끔 | `LAYA_SUSPECT_SCOPE=1` 이면 까닭이 토양 · 조도뿐일 때 히터 · 가습을 이어서 둠 |
| 한 자리가 뜨거움(P2, t3 ≥ 28 ℃ 16 ~ 72 분) | 평균 온도 28 ℃ 상한만 있음 | `HEATER_SPOT_CAP=28` 이면 센서 셋 최고 ≥ 28 ℃ 에서 히터를 끔(27 ℃ 아래로 내려와야 다시 켬) |
| 화면에 Laya 답이 안 보임 | 'Laya 연결 r6' 한 줄뿐 | 자동 돌보기 기록에 'Laya 판단' 표(질문 7 개 · 답 · 확신 · 씀/안 씀 까닭), 서버 스위치, 가열 세부 |

## 2. 스위치 (compose 환경 변수 → api 재시작)

| 스위치 | 기본 | 켜면 | 끄기 |
|---|---|---|---|
| `LAYA_IN_RANGE` | 0 | 범위 안에서도 배기팬 · LED · 가습에 Laya 답(확신 0.75, 가습 켬은 0.9). 쓴 항목은 `laya.in_range` 에 남음. 가습은 `LAYA_HUMID=1` 도 필요. 습도 하한(0.9.29)이 먼저 | 0 |
| `LAYA_SUSPECT_SCOPE` | 0 | 데이터 이상의 까닭 = 수집기 `baseline_reasons.data_suspect` 코드. 그 코드가 `soil_sensor` · `missing_lux` · `no_rise_after_watering` · `led_high_lux_low` 뿐이면 히터 · 가습을 끄지 않음. 배기팬 · LED 출력 유지는 그대로. 까닭이 없거나 하나라도 온습도 쪽이면 끔(0.9.23 과 같음) | 0 |
| `HEATER_SPOT_CAP` | 0(끔) | ℃ 값. `temp_1` · `temp_2` · `temp_3` 가운데 가장 높은 값이 이 이상이면 히터 끔(켬 · 끔과 PWM 둘 다, 출처 `limit`). 상한 − `HEATER_SPOT_RESUME_BELOW`(1) 아래로 내려와야 다시 켬. 권장 28 | 0 |

`/auto` 에 더해지는 칸:

| 칸 | 내용 |
|---|---|
| `laya.switches` | `{heater, humid, heater_pwm, in_range, suspect_scope, spot_cap}` |
| `laya.suspect_reasons` | 데이터 이상일 때만 |
| `laya.suspect_scope` | 까닭이 좁혀졌을 때만 |
| `laya.in_range` | 범위 안에서 Laya 답을 쓴 항목 |
| `readings.temp_spot_max` | 센서 셋 최고 온도 |
| `heater.spot_max` · `spot_cap` · `spot_cap_c` | 히터 쪽 같은 값 |

`/auto/status` 에는 `switches` 가 더해진다.

## 3. 프론트 (개발자 메뉴 → 자동 돌보기 기록)

| 자리 | 보이는 것 |
|---|---|
| 장치 표 아래 '가열 세부' | PWM 켬/꺼짐, 방향, 원하는 duty, 기준 온도(기본 · 제습 · 목표), 10 분 변화, 지난 60 분 에너지, 센서 셋 최고, 한 자리 상한, 보고 ≠ 보낸 |
| 'Laya 판단' | 판 · 몇 초 전 답 · 데이터 이상 여부. 서버 스위치 6 개(켬은 파란 배지). 표: 환기팬 · 조명 · 물 주기 · 가열 · 가습 · 데이터 이상 · 식물 스트레스 — 답(한국어), 확신, 씀 / 안 씀 / 참고 / 없음, 까닭(확신 문턱 · 범위 안 · 습도 하한 · 데이터 이상 유지 · 밤 · 스위치 꺼짐 · 4 선택지) |

0.9.32 서버에서도 표는 나온다(answers · confidence · heater · humid · target_skip 이 이미 있음). 스위치 배지와 센서 셋 값은 0.9.33 부터 보인다.

## 4. 시험

| 시험 | 결과 |
|---|---|
| api `python -m unittest discover -s tests -t .` | **291 OK**. 기존 269 개는 그대로 통과(스위치 꺼짐 = 0.9.32). 새 `test_autoctl_laya_sync.py` 22 개: 기본값 · 요약 칸 · 까닭 집합 · 센서 셋 최고(없음 · 불가능 값 뺌) · Reader 까닭 코드(dict · 문자열 · 모양 이상) · 데이터 이상 범위(꺼짐 = 끔, 토양 · 조도만 = 이어서, 온습도 · stale · 빈 목록 · None = 끔, PWM) · 한 자리 상한(꺼 둠 = 보여 주기만, 끔 → 27 ℃ 아래 재개, 칸 없음, PWM) · 범위 안(배기팬 · 문턱 아래 · 꺼짐 = 0.9.32 · 습도 하한 먼저 · LED · 가습) · r6 켬 · 끔 알림(켬 · 꺼짐 · r5 답 그대로) |
| 프론트 `npm test` | **129 OK** (새 3 개: Laya 판단 7 줄 · 범위 안 · 하한 · 데이터 이상 · 밤 · r3 판 / 스위치 · 가열 세부) |
| `tsc --noEmit` · `vite build` | 통과 (`index-D0nPL5Cn.js` 872 kB — 500 kB 경고는 예전과 같음) |

못 한 것: 화면을 실제로 띄워 보지 않았다(로그인 · 개발자 비밀번호 필요). 실 `/auto` 응답 모양은 12-08 20:30 에 받은 것과 맞췄다.

## 5. 켜는 순서 (하루씩, 모두 사용자 승인)

| # | 할 일 | 볼 것 |
|---|---|---|
| 0 | main 푸시(스위치 꺼짐) → api · 프론트 반영 | `/api/health` 0.9.33, 'Laya 판단' 표, 동작은 그대로 |
| 1 | E9-A3 히터 50 % 계단 실기 시험 (docs/19 §6 F1 · F2) | 보고 = duty? 펌웨어 10 분 차단 |
| 2 | `HEATER_PWM=1` | duty 계단 · 에너지 한도 · 22 ℃ 아래 시간 |
| 3 | `LAYA_HEATER=1` | r6 방향 답 '씀' 비율 · 규칙과 다른 곳 |
| 4 | `HEATER_SPOT_CAP=28` · `LAYA_SUSPECT_SCOPE=1` | t3 ≥ 28 ℃ 분, 토양 까닭 끔 0 건 |
| 5 | `LAYA_IN_RANGE=1` (`LAYA_HUMID=1` 함께 검토) | 범위 안에서 흔들리는지. 12-08 의 가습 ↔ 배기팬 13 분 주기(P1)는 범위 끝에서 생기므로 이 스위치로는 고쳐지지 않음(r7 몫) |

되돌리기: 스위치는 0 으로 돌리고 api 재시작. 코드는 반영 때 만드는 `0.9.32-bak-*` 이미지 태그로 되돌린다.
