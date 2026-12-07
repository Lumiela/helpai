# E9-A3 — 히터 50 % 계단 시험 절차 (초안, 실행 안 함)

> **상태: 초안.** 큐브에 명령을 보내는 시험이라 **사용자 승인 뒤**에만 한다. 이 문서를 쓴 세션은 아무 명령도 보내지 않았다.
> 앞 단계: E9-A2(0.9.30 반영, 스위치 0)는 없어도 된다 — 대시보드의 히터 슬라이더(api 0.9.22 `/control` heater 0 ~ 100)로 한다.

## 1. 무엇을 알아내나

| # | 질문 | 어디서 보나 | 답에 따라 |
|---|---|---|---|
| F1-a | 펌웨어가 보고하는 `heater` 가 duty(50)인가 | InfluxDB `heater` 값 분포(Q2) | 50 이면 그대로. 100 · 0/100 이 섞이면 0.9.30 의 '장치가 스스로 끔' 감지 · 교사 대조가 틀림 → 펌웨어 고침 또는 서버 보정 |
| F1-b | PWM 주기(느린 PWM 이면 전력이 0 ↔ 최대로 흔들림) | plug-agent `apower` 흐름(Q4) | 몇 초 주기로 흔들리면 느린 PWM — PTC 켜짐 전류가 반복됨(F3) |
| F2 | 연속 켬 10 분 차단이 duty 50 에도 걸리나 | 10 분 지점에서 `heater` 보고가 0 이 되고 전력이 떨어지는지(Q1 · Q4) | 걸리면 **E9-A4(`HEATER_PWM=1`) 전에 펌웨어를 고친다** |
| P | 50 % 의 전력 · 온도 반응이 선형인가 | ΔP(Q4) · 온도 곡선(Q3) | ΔP ≈ 100 % 의 절반이면 선형. 아니면 `HEATER_PWM_START` · `MIN` 을 다시 정함(코드 숫자, 다시 학습 없음) |

## 2. 예상치 (열 모델 docs/19 §0 · 전력 docs/15 F1 — 거친 값)

| 시점 (켬 뒤) | 온도 변화 (팬 33 %, 50 %, 정상 +1.2 ℃ · 시간상수 20 분) | 전력 (플러그 전체 − 켜기 전) |
|---|---|---|
| 5 분 | +0.27 ℃ | 히터 몫 **약 15 ~ 32 W, 중심 20 W** (100 % 일 때 팬 0: 27 ~ 42 W · 팬 100: 약 64 W 의 절반) |
| 10 분 | +0.47 ℃ | 같음 (F2 차단이면 여기서 0 으로) |
| 20 분 | +0.76 ℃ | 같음 |
| 30 분 | +0.93 ℃ | 같음 |
| 끈 뒤 15 분 | 켜기 전 쪽으로 −0.5 ℃ 안팎 | 켜기 전 수준 |

- 열 모델은 R² 0.42 로 거칠다. **±50 % 안이면 '예상 범위'**로 본다(+0.45 ~ +1.4 ℃ at 30 분).
- PTC 히터라 바람(팬 단계)이 달라지면 전력이 달라진다 → 시험 동안 팬을 33 % 로 고정한다.
- 플러그 값은 LED · 팬 · 젯슨 등 전체 — 시험 동안 LED · 팬 · 가습을 바꾸지 않아 차이만 본다.

## 3. 준비

| 항목 | 값 |
|---|---|
| 시각 | 광주기 안이면 LED 를 지금 값으로 고정, 밤이면 LED 0. **LED 가 바뀌는 광주기 시작 · 끝 ±45 분은 피함**. 방 온도가 크게 바뀌지 않는 때(난방 켜고 끄는 시각 피함) |
| 큐브 상태 | 온도 ≤ 25 ℃ (28 ℃ 상한까지 여유), 습도가 범위 안 (자동 제어가 45 분 꺼지므로) |
| 기록 | 시작 · 끝 시각(KST)을 분 단위로 적는다. 큐브 일련번호 `<SN>` |
| 읽기 | 서버 SSH 읽기만(`navercube@101.79.21.19`, Windows OpenSSH). 토큰은 명령 인자에 넣지 않는다 — 컨테이너 안 `influx` CLI 설정을 쓰는 아래 방식 |

## 4. 순서 (총 약 50 분)

| 분 | 할 일 | 누가 |
|---|---|---|
| −10 ~ 0 | 기준선: 손대지 않고 10 분 (자동 제어가 히터를 켜고 있으면 끝날 때까지 기다림) | 사용자 |
| 0 | 대시보드에서 **팬 33 % · 히터 50 % · 가습 끔**(LED 는 그대로). 사람 조작이라 그 큐브 자동 제어가 꺼진다(docs/05 §7) — 정상 | 사용자 |
| 0 ~ 30 | 손대지 않음. 5 분마다 대시보드 온도 · `heater` 보고 값 메모(선택) | 사용자 |
| 30 | 히터 0 | 사용자 |
| 30 ~ 45 | 식는 곡선 15 분 | — |
| 45 | 자동 제어 다시 켬 | 사용자 |
| 뒤 | 아래 쿼리로 읽고 §5 표를 채움 | 세션(읽기만) |

**중단 조건 (바로 히터 0 · 자동 제어 다시 켬)**: 온도 ≥ 27 ℃ · 습도 > 최대 + 5 %p · 플러그 > 140 W · 냄새 · 대시보드에 히터 보고가 사라짐.

## 5. 읽을 쿼리 (InfluxDB — `docker exec -i influxdb influx query --raw -f /dev/stdin` 에 표준 입력으로)

시간은 KST 를 `+09:00` 로 적는다. `<T0>` = 기준선 시작(−10 분), `<T1>` = 히터 50 % 시각, `<T2>` = 끝(+45 분). bucket `sensors`, measurement `mqtt`, `kind == "data"` (scripts/export_r4.py 와 같은 꼴).

**Q1 — 10 초 원값 (온도 · 습도 · 히터 · 팬 · LED · 가습)**
```flux
from(bucket: "sensors")
  |> range(start: <T0>, stop: <T2>)
  |> filter(fn: (r) => r._measurement == "mqtt" and r.kind == "data" and r.cube == "<SN>")
  |> filter(fn: (r) => contains(value: r._field, set: ["temperature", "humidity", "heater", "fan1", "led1", "humid"]))
  |> keep(columns: ["_time", "_field", "_value"])
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
```

**Q2 — 히터 보고 값 분포 (F1-a, 50 % 구간만)**
```flux
from(bucket: "sensors")
  |> range(start: <T1>, stop: <T1 + 30 분>)
  |> filter(fn: (r) => r._measurement == "mqtt" and r.kind == "data" and r.cube == "<SN>" and r._field == "heater")
  |> group(columns: ["_value"])
  |> count(column: "_time")
```
(값이 숫자라 `group` 이 안 되면 Q1 결과의 `heater` 칸을 세어도 된다.)

**Q3 — 1 분 평균 온도 곡선 (반응)**
```flux
from(bucket: "sensors")
  |> range(start: <T0>, stop: <T2>)
  |> filter(fn: (r) => r._measurement == "mqtt" and r.kind == "data" and r.cube == "<SN>" and r._field == "temperature")
  |> aggregateWindow(every: 1m, fn: mean, createEmpty: false)
  |> keep(columns: ["_time", "_value"])
```

**Q4 — 플러그 전력 (InfluxDB 아님)**: plug-agent 기록 `/data/tools/plug-agent/logs/plug-YYYY-MM-DD.jsonl` 의 `event == "state"` 줄 `apower`(W). `scp` 로 받아 `<T0>` ~ `<T2>` 를 자른다 (`scripts/laya_ops_report.py --plug` 가 읽는 꼴). 기록 간격보다 빠른 PWM 은 평균으로만 보인다 — 간격도 적어 둔다.

## 6. 결과 표 (채울 것)

| 지표 | 예상 | 실측 | 판정 |
|---|---|---|---|
| 50 % 구간 `heater` 보고 값 | 모두 50 | | F1-a |
| 10 분 지점 보고 0 · 전력 하락 | 없음 | | F2 |
| 전력 흔들림 주기 | 거의 일정 | | F1-b |
| ΔP (켬 구간 평균 − 기준선 평균) | 15 ~ 32 W | | P |
| 온도 +10 분 / +20 분 / +30 분 | +0.47 / +0.76 / +0.93 ℃ (±50 %) | | P |
| 끈 뒤 15 분 | −0.5 ℃ 안팎 | | |

## 7. 결과에 따라

| 결과 | 다음 |
|---|---|
| F1-a 50 · F2 없음 · 예상 범위 | E9-A4(`HEATER_PWM=1`) 승인 요청 |
| F1-a 가 100 또는 0/100 섞임 | 펌웨어 담당에 보고 방식 질문(duty 보고 요청). 그때까지 E9-A4 보류 |
| F2 차단 걸림 | 펌웨어 고침(duty < 100 은 연속 켬으로 세지 않거나, 에너지 기준) 뒤 E9-A4 |
| ΔP · 온도가 예상의 절반 아래 | 낮은 duty 가 PTC 에 효과가 작음 → `HEATER_PWM_START` · `HEATER_PWM_MIN` 을 올리는 안(코드 숫자) |
