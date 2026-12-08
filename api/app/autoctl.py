# -*- coding: utf-8 -*-
"""
작물 기반 규칙 자동 제어 (2026-10-06, 계획서 edgeserver-JS/2026-10-06_작물기반자동제어_계획서_랩탑ClaudeCode.md §12).

  · api 안에서 돈다. 텔레메트리는 main 의 메모리 상태를 읽고, 명령은 사람 제어와 같은 송신 함수로 보낸다(순번 공유).
  · 큐브에 작물 ID 가 배정돼 있고 자동 제어가 켜진 큐브만 판단한다. 판정 주기 AUTO_INTERVAL_SECONDS(기본 10초).
  · 판정은 evaluate() 하나(입출력만 있는 함수). 루프·송신·급수 펄스는 tick()/_send() 가 맡는다.

규칙 (사용자 판정 2026-10-06)
  주간/야간      광주기 켜는 시각~끄는 시각 = 주간(한국 시간). 온도·습도는 주야 범위가 따로, 토양 수분은 하루 종일 한 범위
  배기팬(fan1)   단계 0 → 33 → 66 → 100. 온도·습도 상한 초과 → 한 단계 올림, 상한 − 폭(온도 1 °C, 습도 5 %p) 이하로
                 내려오면 한 단계 내림. 온도 또는 습도 하한 미만 → 0. 온도와 습도가 서로 반대면 온도 우선.
                 단계를 바꾼 뒤 2분은 다시 바꾸지 않는다. 장치가 앞 단계를 적용한 것을 본 뒤에만 다음 단계로.
  급수(pump)     자동 제어가 켜져 있으면 함께 동작(2026-10-06 저녁 사용자 정정: 급수 규칙 별도 스위치 없음).
                 토양 수분 < 하한 → 5초 켰다 끔, 재급수 대기 60분, 하루 최대 4회.
                 장치 status 의 air·water 가 공장 기본값(22520·11100)이면 보정 안 된 것으로 보고 급수하지 않는다.
  LED(led1)      주간: 조도가 목표 범위 밖이면 판정마다 10 %씩(하한 아래 +10, 상한 위 −10). 주간 시작 때 50 %.
                 주간 도중 자동을 켜거나 서버가 재시작되면 장치가 보고한 지금 밝기에서 이어서(모르면 50 %). 야간 0.
                 조도 값이 없으면 밝기 조절만 멈추고 켜기·끄기는 시각대로.
  센서 이상      값이 없거나 보고가 30초 넘게 안 오면 출력 유지 + "센서 점검 필요". 급수 펄스 끄기는 예외로 보낸다.
  실패           재전송 최소 30초 간격, 연속 5회 실패하면 그 큐브 자동 제어 일시 정지(사용자가 다시 켤 때까지).
  사람 조작      사람이 제어하면 자동 제어가 꺼진다(main 의 제어 라우트가 처리).
  기록           명령을 보낼 때만 audit(주체 "auto"). 범위 이탈 시작·해제는 상태 조회에만 담는다(알림 없음).

Laya 제어 (2026-12-01 사용자 지시·판정, app/laya.py)
  · 자동 제어가 켜져 있고 쓸 수 있는 Laya 답(90초 안, 오류·묶음 불일치 없음)이 있으면 배기팬·LED·급수를 Laya 가 판단한다.
    답이 없으면(젯슨 끊김·Laya 정지) 위 규칙 그대로.
  · 항목마다 확신이 문턱(배기팬·LED 0.75, 급수 0.9) 아래면 그 항목만 규칙.
  · Laya 가 데이터 이상(확신 0.8 이상)이라고 하면 출력 유지 — 배기팬·LED 를 장치가 보고한 지금 값으로 두고 새 급수를
    하지 않는다. 광주기 시작 때 LED 50 %·야간 LED 0 은 그대로(시각 규칙).
  · 코드가 늘 지키는 것: 야간 LED 0, 급수 하루 4회·60분 대기·보정 안 된 토양 센서면 급수 안 함·펌프 도는 중 새 급수 없음,
    펄스 끄기, 실행 조건(앞 단계 적용 확인·팬 2분 유지·같은 값 재전송 방지), 센서 보고 30초 끊김이면 판단 안 함.
  · Laya 답 하나(기록 한 줄)로는 팬·LED 를 한 칸만 바꾼다(같은 답을 10초마다 되풀이 적용하지 않음).

히터 · 가습 (0.9.23, 설계서 helpai-decision docs/13 §4, 정답 기준 docs/12 §2 = Laya r5 가 배운 규칙)
  · 텔레메트리에 heater · humid 를 보고하는 큐브(제어기 cube-devkit-1.8.6~)에만. 보고하지 않으면 그 장치는 판단 · 송신 안 함.
  · 히터(켬 = AUTO_HEATER_ON_PCT 100 %, 끔 = 0): 꺼짐이고 온도 < 그때 최저 → 켬, 켜짐이고 온도 ≥ 최저 + 1 ℃ → 끔,
    켬 · 끔 뒤 3분 유지. 가습(켬 = true): 꺼짐이고 습도 < 최저 → 켬, 켜짐이고 습도 ≥ 최저 + 5 %p → 끔, 3분 유지,
    습도 ≥ 85 % · 60분 온도 상승 > 2.5 ℃ → 끔.
  · 코드가 늘 지키는 것(강제 한도): 온도 없음 · 불가능 → 히터 끔. 온도 ≥ 28 ℃ → 히터 끔, 25 ℃ 아래로 내려와야 다시.
    연속 켬 히터 10분 → 2분 쉼, 가습 10분 → 5분 쉼(펌웨어 한도와 같게). 히터 지난 60분 켬 45분까지.
    Laya 데이터 이상(확신 0.8 이상) → 히터 · 가습 끔(팬 · LED 의 '출력 유지'와 다름). HEATER_NIGHT=0 이면 야간 히터 끔(기본 1 = 밤에도 제어, 0.9.24).
    보고 30초 끊김 → 히터 · 가습 끔 명령 한 번(펌프 펄스 끄기처럼 예외).
  · 제습 데움(0.9.25, helpai-decision docs/15 §4, HEATER_DRY 기본 1): 습도 > 그때 최대면 '제습 상태'(습도 ≤ 최대 − 3 %p 면 나옴).
    제습 상태에서는 꺼짐이고 온도 < 최저 + 2 ℃ → 켬, 켜짐이고 온도 ≥ 최저 + 3 ℃(그때 최대 − 1 ℃ 넘지 않게) → 끔.
    환기로 절대습도가 실내 공기 수준에서 멈추면 남은 방법은 데워서 상대습도를 낮추는 것(12-07 비 오는 밤 실측).
    강제 한도는 그대로 먼저. 제습 상태에서는 Laya 히터 '끔' 답을 쓰지 않는다(r5 는 최저 + 1 ℃ 에서 끔을 배움 — r6 에서 정답에 넣음).
  · 재전송 고리 막기(docs/13 §4-4): 켬을 원하는데 장치가 켜졌다가 스스로 꺼졌으면(펌웨어 한도) 켬을 다시 보내지 않고
    그때부터 쉼으로 본다 — 15초마다 켬을 다시 보내 펌웨어 한도 타이머를 되살리지 않게.
  · Laya(LAYA_HEATER · LAYA_HUMID, 기본 0 = 꺼 둠): 켜면 heater_action · humidifier_action 답을 쓴다 — 켬 0.9 · 끔/유지 0.75
    문턱, 아래면 규칙. 우선순위 = 강제 한도 > 데이터 이상 끔 > 최소 유지 > Laya > 규칙. 같은 답으로는 한 번만 바꾼다.
    꺼 두면 답을 상태 조회(laya.heater · laya.humid)에 보여 주기만.
  · 기록: 명령의 source 에 heater · humid("rules" · "laya" · "limit"), rules 에 "히터: ..." 문장. /auto 의 last_action 에도.

목표 추종 (0.9.27, helpai-decision docs/17, 항목마다 스위치 — 기본 모두 1, 0 이면 그 항목은 0.9.26 과 같음)
  · 목표값 = 작물표 범위의 target(있으면, 범위 안이어야 함) 아니면 중간값. 범위 밖 규칙 · 강제 한도 · 최소 유지는 그대로 먼저.
  · AUTO_TARGET_LUX     LED: 조도가 범위 안인데 목표 ±15 %(AUTO_TARGET_LUX_BAND) 밖이면 5 %씩, 바꾼 뒤 60초 기다림.
  · AUTO_TARGET_HUMID   가습: 습도 < 목표 − 3 %p(AUTO_TARGET_HUM_BAND) → 켬, ≥ 목표 → 끔.
                        배기팬: 습도 > 목표 + 3 %p 이고 온도 ≥ 최저 + 1 ℃ → 한 칸 올림, 습도 ≤ 목표면 내림 조건 충족.
  · AUTO_TARGET_TEMP    히터: 온도 < 목표 − 1 ℃(AUTO_TARGET_TEMP_BAND) → 켬, ≥ 목표(온도 상한 − 1 ℃ 넘지 않게) → 끔.
                        기본 · 제습 기준보다 높을 때만. 배기팬: 온도 > 목표 + 1 ℃ → 올림, < 목표 − 1 ℃ → 내림,
                        온도 ≤ 목표면 내림 조건 충족. 단 습도 > 목표 + 3 %p(습도 스위치 끔이면 최대 − 5 %p)면 온도 때문에
                        내리지 않음(0.9.27b — 범위를 지키는 것이 목표보다 먼저).
  · 켠 항목은 값이 범위 안이면 Laya 답 대신 이 규칙(r3 · r5 는 범위 끝 규칙을 배움 — 다시 학습 없이 쓰려고, docs/17 §3).
    범위 밖이면 Laya 그대로. 배기팬은 온도 · 습도가 모두 범위 안일 때. 건너뛴 답은 laya.target_skip · laya.heater.skipped 에.
  · 상태 조회 /auto 의 target 에 목표값 · 켠 항목 · 허용폭.

배기팬 습도 하한 (0.9.29, helpai-decision docs/17 §11, AUTO_FAN_HUMID_FLOOR 기본 1)
  · 습도 > 그때 최대면 배기팬을 33 % 아래로 두지 않는다. '온도 낮음 → 0' · Laya '끔' · '내림' 보다 먼저(덮으면 출처 rules,
    laya.fan_floor 에 남김). 데이터 이상(laya-hold) · 온습도 값 없음일 때는 그대로 출력 유지.
  · 까닭: 습기를 빼는 장치는 배기팬뿐이고, 팬 0 이면 흙 · 식물의 수분으로 5 분에 습도 +5 ~ 8 %p(12-07 실측).

히터 PWM 계단 (0.9.30, helpai-decision docs/19 v1, HEATER_PWM 기본 0 = 0.9.29 와 같음)
  · 켜면 히터를 켬(100) · 끔(0) 대신 duty 0 ~ 100 % 를 10 %(HEATER_PWM_STEP) 칸으로 올리고 내린다. 0.9.29 는 시간당 45 분
    한도에 걸려 15 분씩 꺼졌고 그 사이 온도 < 최저 → 배기팬 0 ↔ 33 % 흔들림(12-07 운영 435 분 중 22 ℃ 아래 62 %).
  · 방향(정답 · Laya r6 가 배움, docs/19 §2): 기준 온도 sp = 지금 히터 끄는 점(기본 최저 + 1 · 제습 · 목표 중 가장 높은 것),
    예측 p = 온도 + 10 분 변화. 온도 ≥ 28 · 온도 ≥ sp + 1 → 끔, p > sp + 0.3 → 내림, p < sp − 0.3 → 올림, 그 밖 → 유지
    (duty 0 이면 끔 · 내림 대신 유지). 비교는 소수 둘째 자리 반올림 값끼리, 경계값은 유지.
  · 칸 · 한도(코드만 — 정답에 없음, 막으면 출처 limit): 처음 켤 때 50 %(HEATER_PWM_START), 20 %(HEATER_PWM_MIN) 아래로 내려가면 0,
    최대 HEATER_PWM_MAX, 칸 사이 120 초(HEATER_PWM_STEP_SECONDS, 끔은 예외), 0 ↔ > 0 뒤 최소 유지 3 분,
    에너지 한도 — 지난 60 분 Σ(duty/100 × 초) ≥ HEATER_HOUR_MAX_SECONDS(2700)면 duty 를 70 % 이하로 묶음(끄지 않음),
    고출력 — duty ≥ 80 %(HEATER_PWM_HIGH_PCT)가 HEATER_RUN_MAX_SECONDS(600) 이어지면 한 칸 내림(쉼 대신).
    28 ℃ 상한 · 25 ℃ 재개, 온도 불가 · 문 열림(door_open) · 데이터 이상 · 야간 꺼 둠 · 보고 끊김 → 바로 0.
  · Laya: LAYA_HEATER=1 이고 답이 4 선택지(off · down · hold · up = 질문 판 6)일 때만 방향 답을 쓴다(올림 0.9 · 그 밖 0.75
    문턱, 아래면 규칙). 3 선택지 r5 답(on 등)은 쓰지 않는다(on ≠ up). 목표 추종 · 제습의 'Laya 건너뜀'은 r6 가 배웠으므로 없음.
  · 보고 duty 가 보낸 duty 와 둘 다 > 0 인데 다르면(펌웨어 보고 방식 — docs/19 F1) 같은 값을 칸 사이 간격마다 한 번만 다시 보냄.
  · /auto heater 에 duty · sp · sp_mode · energy_s · d10 · pwm · dir (HEATER_PWM=0 에서도 보여 주기만).

Laya r6 판단 동기화 (0.9.33, helpai-decision docs/20 · reports/2026-12-07_r6/control/2026-12-08_운영평가, 스위치 모두 기본 꺼 둠)
  · LAYA_IN_RANGE=1 → 범위 안에서도 배기팬 · LED · 가습에 Laya 답(확신 문턱을 넘을 때만, 아래면 목표 추종 규칙 그대로).
    0 이면 0.9.27 처럼 범위 안은 목표 추종 규칙(laya.target_skip). 쓰면 laya.in_range 에 항목을 남김.
  · LAYA_SUSPECT_SCOPE=1 → Laya '데이터 이상'의 까닭(수집기 baseline_reasons.data_suspect)이 토양 · 조도 쪽뿐
    (soil_sensor · missing_lux · no_rise_after_watering · led_high_lux_low)이면 히터 · 가습을 끄지 않는다(배기팬 · LED 유지는
    그대로). 까닭이 없거나 온습도 쪽이 하나라도 있으면 0.9.23 처럼 끔. 12-08 20:42 토양 까닭으로 히터가 꺼진 일(P3).
  · HEATER_SPOT_CAP(℃, 기본 0 = 끔) → 센서 셋(temp_1 · temp_2 · temp_3) 가운데 가장 높은 값이 이 이상이면 히터 끔(출처 limit),
    상한 − HEATER_SPOT_RESUME_BELOW(1 ℃) 아래로 내려와야 다시. 평균은 범위 안인데 히터 바람 쪽 한 자리만 28 ℃ 를 넘는 일(P2).
    꺼 둬도 /auto readings.temp_spot_max · heater.spot_max 로 보여 줌.
  · LAYA_HEATER=1 · HEATER_PWM=0 인데 답이 4 선택지(r6)면 켬 · 끔 판단에 쓸 수 없다(up ≠ on) — 알림 한 줄과
    laya.heater.skipped. r6 히터 답은 HEATER_PWM=1 을 먼저 켠 뒤에만 쓰인다.

내 조작이 설명하는 온습도 불일치 (0.9.34, 2026-12-09 운영 사고 — 23:55 플러그 자동 끄기)
  · 수집기 규칙 temp_humidity_mismatch = "온도가 60 분에 3 ℃(120 분에 4.5 ℃) 넘게 변했는데 상대습도가 반대로 안 움직임".
    닫힌 상자 가정이라, 배기팬이 바깥 마른 공기를 넣거나 가습 · 히터가 돌면 맞지 않는다(12-08 밤: 조명 꺼진 뒤 온도 −4 ℃,
    팬 0 ↔ 33 % 마다 습도 70 → 56 % → 데이터 이상 3 분 연속 → 히터 · 가습 끔 + 전원 끔 → 온도 19.5 ℃ 로 더 내려감).
  · Laya '데이터 이상'의 까닭(수집기 baseline_reasons.data_suspect)이 temp_humidity_mismatch 뿐이고, 지난
    LAYA_SUSPECT_ACTUATED_MIN(기본 120 분, 0 = 끔) 안에 큐브가 보고한 배기팬 · 가습 · 히터 값이 바뀌었으면 데이터 이상으로 보지
    않는다(출력 유지 · 히터 · 가습 끔 둘 다 안 함). /auto laya.suspect_ignored 에 까닭. stale 등 다른 까닭이 하나라도 있으면 그대로.
  · 서버를 다시 시작한 직후에는 이력을 모르므로 '방금 움직였다'로 본다(데이터 이상으로 꺼 둔 채 아무것도 안 움직여
    영영 못 풀리는 일을 막음). 히터의 강제 한도(온도 상한 · 연속 켬 · 시간당 · 한 자리 상한)는 그대로.

밤 보정 — LED 열 빠짐 (0.9.34, AUTO_NIGHT_COMP 기본 1, 0 = 0.9.33 과 같음. 사용자 "시험 없이 우선 적용")
  · 12-08 밤: LED 100 % ≈ 55 W 가 23:00 에 꺼지면 열원은 히터(≈ 65 W)뿐인데 10 분 켬 · 2 분 쉼 · 시간당 45 분 한도로 평균
    ≈ 49 W → 온도 24 → 19 ℃. 그 사이 배기팬 0 ↔ 33 % · 가습이 1 ~ 2 분마다 바뀌어 습도 70 ↔ 56 %.
  · 미리 데움: 광주기 끝 AUTO_PREHEAT_MIN(30) 분 전부터 온도 목표를 +AUTO_PREHEAT_PLUS(1) ℃ (상한 − 1 ℃ 넘지 않게).
  · 밤 온도 목표: AUTO_NIGHT_TEMP_TARGET(22.5 ℃, 밤 범위 안으로 자름) — 히터만으로 닿을 수 있는 값.
  · 밤 히터 시간당 한도: HEATER_HOUR_MAX_NIGHT_SECONDS(3600) — LED 전력이 빈 만큼. 연속 켬 10 분 → 쉼은 그대로.
  · 밤 배기팬: 습도 > 최대 또는 온도 > 최대일 때만(습도 하한 0.9.29 는 그대로), 바꾼 뒤 FAN_HOLD_NIGHT_SECONDS(600) 유지.
    바람은 순환팬(fan2)이 맡는다.

자동 제어 기록 (0.9.26, 대시보드 개발자 메뉴 '자동 제어 기록')
  · 큐브마다 최근 AUTO_LOG_KEEP(기본 200)건을 메모리 고리 버퍼에: 보낸 명령(시각 · 보낸 값 sent · 출처 source ·
    규칙 문장 rules · 그때 읽은 값 readings · 결과 result)과 사건(켬 · 끔 · 사람 조작으로 꺼짐 · 일시 정지 · 재개 ·
    작물 바꿈 · 판정 시작 · 설정에서 꺼짐). GET /i/{iid}/cubes/{sn}/auto/log 가 최신 먼저 돌려준다.
  · 판정 기억(_states)과 따로 둔다 — 끄기 · 사람 조작 · 다시 켜기가 기억을 버려도 기록은 남는다. 서버를 다시 시작하면
    비므로 그 앞 이력은 Supabase audit(계정 칸 "auto")에서 본다.
"""
import asyncio
import math
import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional

from . import crops
from . import laya

KST = timezone(timedelta(hours=9))

INTERVAL_S = float(os.environ.get("AUTO_INTERVAL_SECONDS", "10") or "10")
FAN_STEPS = (0, 33, 66, 100)
TEMP_BAND = 1.0          # °C
FAN_HUMID_FLOOR = os.environ.get("AUTO_FAN_HUMID_FLOOR", "1").strip() != "0"   # 0.9.29 습도 > 최대면 팬 하한(0 이면 0.9.28)
FAN_FLOOR_IDX = 1        # 하한 단계 = FAN_STEPS[1] = 33 %
HUM_BAND = 5.0           # %p
FAN_HOLD_S = 120.0
PUMP_PULSE_S = 5.0
PUMP_WAIT_S = 3600.0
PUMP_MAX_PER_DAY = 4
LED_STEP = 10
LED_DAY_START = 50
STALE_S = 30.0
RETRY_MIN_S = 30.0
FAIL_PAUSE_AFTER = 5
APPLY_GRACE_S = 15.0     # 보낸 값이 텔레메트리에 나타나기를 기다리는 시간(같은 값 재전송 방지)
SOIL_DEFAULT_AIR = 22520
SOIL_DEFAULT_WATER = 11100
EVENTS_KEEP = 20


def _env_f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


LOG_KEEP = max(1, int(_env_f("AUTO_LOG_KEEP", 200)))   # 0.9.26 큐브마다 남기는 자동 제어 기록 건수


# ── 히터 · 가습 (0.9.23, docs/13 §4 · 정답 기준 docs/12 §2 = Laya r5 가 배운 규칙) ──
AUTO_HEATER = os.environ.get("AUTO_HEATER", "1").strip() != "0"     # 0 이면 히터는 자동 제어가 건드리지 않음
AUTO_HUMID = os.environ.get("AUTO_HUMID", "1").strip() != "0"
HEATER_NIGHT = os.environ.get("HEATER_NIGHT", "1").strip() != "0"   # 0 이면 야간(광주기 밖)에 히터 켬 안 함 · 켜져 있으면 끔.
# 0.9.24: 기본 1 — LED 를 끄는 밤에도 온습도 제어는 한다(사용자 "led는 끄더라도 온습도 제어는 해야하지않나" → "바꿔서 push")
HEATER_ON_PCT = int(_env_f("AUTO_HEATER_ON_PCT", 100))
# 0.9.25 제습 데움(helpai-decision docs/15 §4): 습도 > 최대면 히터를 최저 + 3 ℃ 까지(또는 습도 ≤ 최대 − 3 %p 까지) 켜 둔다
HEATER_DRY = os.environ.get("HEATER_DRY", "1").strip() != "0"     # 0 이면 0.9.24 와 같음
HEATER_DRY_ON_ABOVE_MIN = 2.0      # 제습 상태: 온도 < 최저 + 2 ℃ 면 켬
HEATER_DRY_OFF_ABOVE_MIN = 3.0     # 제습 상태: 온도 ≥ 최저 + 3 ℃ 면 끔
HEATER_DRY_EXIT_BELOW_MAX = 3.0    # 습도 ≤ 최대 − 3 %p 면 제습 상태에서 나옴 (들어감: 습도 > 최대)
DEVICE_HOLD_S = 180.0              # 켬 · 끔 뒤 최소 유지 3 분 (features.DEVICE_MIN_HOLD_MIN)
HEATER_OFF_ABOVE_MIN = 1.0         # 켬: 온도 < 그때 최저, 끔: 온도 ≥ 최저 + 1 ℃
HUMID_OFF_ABOVE_MIN = 5.0          # 켬: 습도 < 최저, 끔: 습도 ≥ 최저 + 5 %p
HUMID_TOO_WET = 85.0               # 습도 ≥ 85 % 면 가습 끔 (펌웨어도 끈다)
HUMID_STOP_TEMP_RISE = 2.5         # 60 분 온도 상승 > 2.5 ℃ 면 가습 끔
TEMP_IMPOSSIBLE = (-10.0, 60.0)    # 물리적으로 불가능한 온도 (SHT45 오류값 −45 · 130 ℃)
HEATER_TEMP_CAP = _env_f("HEATER_TEMP_CAP", 28.0)        # 이 온도 이상이면 히터 끔
HEATER_TEMP_RESUME = _env_f("HEATER_TEMP_RESUME", 25.0)  # 상한으로 끈 뒤 이 온도 아래로 내려와야 다시 켬
HEATER_RUN_MAX_S = _env_f("HEATER_RUN_MAX_SECONDS", 600)  # 연속 켬 10 분 → 쉼 (펌웨어 한도와 같게, docs/13 §4-4)
HEATER_REST_S = _env_f("HEATER_REST_SECONDS", 120)
HUMID_RUN_MAX_S = _env_f("HUMID_RUN_MAX_SECONDS", 600)
HUMID_REST_S = _env_f("HUMID_REST_SECONDS", 300)
HEATER_HOUR_MAX_S = _env_f("HEATER_HOUR_MAX_SECONDS", 2700)   # 지난 60 분 동안 켜진 시간 상한 45 분
# 0.9.34 밤 보정(LED 열 빠짐) — 0 이면 0.9.33 과 같음
NIGHT_COMP = os.environ.get("AUTO_NIGHT_COMP", "1").strip() != "0"
NIGHT_TEMP_TARGET = _env_f("AUTO_NIGHT_TEMP_TARGET", 22.5)                 # ℃, 밤 온도 목표(밤 범위 안으로 자름)
HEATER_HOUR_MAX_NIGHT_S = _env_f("HEATER_HOUR_MAX_NIGHT_SECONDS", 3600)   # 밤 히터 시간당 상한(LED 전력이 빈 만큼)
PREHEAT_MIN = _env_f("AUTO_PREHEAT_MIN", 30.0)                            # 광주기 끝 이 분 전부터 미리 데움
PREHEAT_PLUS = _env_f("AUTO_PREHEAT_PLUS", 1.0)                           # 미리 데움 동안 온도 목표 + ℃
FAN_HOLD_NIGHT_S = _env_f("FAN_HOLD_NIGHT_SECONDS", 600)                  # 밤 배기팬 바꾼 뒤 최소 유지
TEMP_HIST_STEP_S = 50.0            # 60 분 온도 변화용 기록 간격
DEVICE_ACTIONS = ("off", "hold", "on")

# ── 목표 추종 (0.9.27, helpai-decision docs/17) — 범위 안에서 목표값(작물표 target, 없으면 중간값) ± 허용폭으로 끌어옴 ──
#    항목마다 따로 끈다(기본 모두 1 — 사용자 "온도까지 전부 제어", 0 이면 그 항목은 0.9.26 과 같음).
#    범위 밖 · 강제 한도 · 최소 유지는 그대로 먼저.
#    켠 항목은 범위 안에서 Laya 답 대신 규칙이 판단한다(r3 · r5 는 범위 끝 규칙을 배움 — 다시 학습 없이 쓰려고).
TARGET_LUX = os.environ.get("AUTO_TARGET_LUX", "1").strip() != "0"       # LED: 조도 목표 ± 허용폭
TARGET_HUMID = os.environ.get("AUTO_TARGET_HUMID", "1").strip() != "0"   # 가습 · 배기팬: 습도 목표 ± 허용폭
TARGET_TEMP = os.environ.get("AUTO_TARGET_TEMP", "1").strip() != "0"     # 히터 · 배기팬: 온도 목표 ± 허용폭
TARGET_TEMP_BAND = _env_f("AUTO_TARGET_TEMP_BAND", 1.0)      # ℃
TARGET_HUM_BAND = _env_f("AUTO_TARGET_HUM_BAND", 3.0)        # %p
TARGET_LUX_BAND = _env_f("AUTO_TARGET_LUX_BAND", 0.15)       # 목표의 ±15 %
TARGET_LED_STEP = 5                                          # 범위 안 조정은 범위 밖(10 %)보다 작게
TARGET_LED_HOLD_S = _env_f("AUTO_TARGET_LED_HOLD_SECONDS", 60)   # 범위 안 조정 뒤 조도가 자리 잡을 때까지

# ── 히터 PWM 계단 (0.9.30, helpai-decision docs/19 v1) — 0 이면 0.9.29 와 같음(켬 = AUTO_HEATER_ON_PCT · 끔 = 0) ──
HEATER_PWM = os.environ.get("HEATER_PWM", "0").strip() == "1"
HEATER_PWM_STEP = max(1, int(_env_f("HEATER_PWM_STEP", 10)))          # 한 칸 %
HEATER_PWM_START = int(_env_f("HEATER_PWM_START", 50))                # duty 0 에서 올림 → 이 값
HEATER_PWM_MIN = int(_env_f("HEATER_PWM_MIN", 20))                    # 이보다 낮게 내려가면 0
HEATER_PWM_MAX = max(0, min(100, int(_env_f("HEATER_PWM_MAX", 100))))  # 상한(히터 2 개 · 전원 정격에 따라 낮춤)
HEATER_PWM_STEP_S = _env_f("HEATER_PWM_STEP_SECONDS", 120)           # 칸 사이 최소 간격(끔은 예외)
HEATER_PWM_HIGH_PCT = int(_env_f("HEATER_PWM_HIGH_PCT", 80))          # 이 duty 이상이 HEATER_RUN_MAX_SECONDS 이어지면 한 칸 내림
# 방향 문턱(docs/19 §2 — Laya r6 정답과 같아야 함. 바꾸면 v2 · 다시 학습이라 환경 변수로 두지 않는다)
HEATER_SP_BAND = 0.3               # 유지 폭 ± ℃
HEATER_SP_OFF = 1.0                # sp + 1 ℃ 이상이면 끔
HEATER_D10_S = 600.0               # 예측 창 10 분
HEATER_D10_TOL_S = 120.0           # 10 분 전 기록을 찾는 허용 오차
HEATER_DIRS = ("off", "down", "hold", "up")
DOOR_FIELD = "door_open"           # 텔레메트리의 문 열림 칸(수집기 DEVICE_FIELDS 와 같은 이름)
# 0.9.33 r6 판단 동기화 — 모두 기본 꺼 둠(꺼 두면 0.9.32 와 같음)
LAYA_IN_RANGE = os.environ.get("LAYA_IN_RANGE", "0").strip() == "1"            # 범위 안에서도 배기팬 · LED · 가습에 Laya 답
LAYA_SUSPECT_SCOPE = os.environ.get("LAYA_SUSPECT_SCOPE", "0").strip() == "1"  # 데이터 이상 까닭이 토양 · 조도뿐이면 히터 · 가습 이어서
HEATER_SPOT_CAP = _env_f("HEATER_SPOT_CAP", 0.0)                   # ℃, 0 = 끔. 센서 셋 최고가 이 이상이면 히터 끔
HEATER_SPOT_RESUME_BELOW = _env_f("HEATER_SPOT_RESUME_BELOW", 1.0)  # 상한 − 이 값 아래로 내려와야 다시
SPOT_FIELDS = ("temp_1", "temp_2", "temp_3")
# 수집기 labeler.suspect_reasons 의 까닭 가운데 온습도와 상관없는 것(이것뿐이면 히터 · 가습은 이어서, LAYA_SUSPECT_SCOPE=1)
NON_CLIMATE_SUSPECT = frozenset(("soil_sensor", "missing_lux", "no_rise_after_watering", "led_high_lux_low"))
# 0.9.34 공기 조작(배기팬 · 가습 · 히터)이 설명할 수 있는 데이터 이상 까닭 — 이것뿐이고 최근에 움직였으면 무시
SELF_EXPLAINED_SUSPECT = frozenset(("temp_humidity_mismatch",))
LAYA_SUSPECT_ACTUATED_S = max(0.0, _env_f("LAYA_SUSPECT_ACTUATED_MIN", 120.0)) * 60.0


def pwm_energy_cap() -> int:
    """에너지 한도에 걸렸을 때 duty 상한 = floor(한도 / 3600 × 100 / 칸) × 칸 (기본 2700 → 70 %)."""
    return max(0, int(math.floor(HEATER_HOUR_MAX_S / 3600.0 * 100.0 / HEATER_PWM_STEP + 1e-9)) * HEATER_PWM_STEP)


class _AutoActor:
    """audit 기록 주체. 이메일 칸 "auto", 사용자 ID 없음(AC-14)."""
    email = "auto"
    sub = "auto"

    def user_uuid(self):
        return None


ACTOR = _AutoActor()


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def kst_minutes(now: float) -> int:
    t = datetime.fromtimestamp(now, KST)
    return t.hour * 60 + t.minute


def kst_day(now: float) -> str:
    return datetime.fromtimestamp(now, KST).strftime("%Y-%m-%d")


def is_day(profile: dict, minute: int) -> bool:
    on, off = profile["photoperiod"]["on_min"], profile["photoperiod"]["off_min"]
    if on < off:
        return on <= minute < off
    return minute >= on or minute < off          # 자정을 넘기는 광주기


def nearest_step(v) -> int:
    x = _num(v)
    if x is None:
        return 0
    return min(range(len(FAN_STEPS)), key=lambda i: abs(FAN_STEPS[i] - x))


def target_of(rng: Optional[dict]) -> Optional[float]:
    """그 범위의 목표값(0.9.27). 작물표에 target 이 있으면 그 값, 없으면 중간값."""
    if not rng:
        return None
    x = _num(rng.get("target"))
    if x is not None and rng["min"] <= x <= rng["max"]:
        return x
    return (rng["min"] + rng["max"]) / 2.0


def night_temp_range(profile: dict, trng: dict, day: bool, minute: int):
    """0.9.34 밤 보정 — 그때 쓸 온도 범위(목표만 바꾼 복사본)와 까닭. 끔 · 해당 없음이면 (trng, None)."""
    if not NIGHT_COMP or not trng:
        return trng, None
    if not day:
        x = min(max(NIGHT_TEMP_TARGET, trng["min"]), trng["max"])
        return dict(trng, target=x), "밤 목표 %g ℃" % x
    off = profile["photoperiod"]["off_min"]
    left = (off - minute) % 1440
    if PREHEAT_MIN > 0 and 0 < left <= PREHEAT_MIN:
        x = min(target_of(trng) + PREHEAT_PLUS, HEATER_TEMP_CAP - 1.0, trng["max"])
        return dict(trng, target=x), "조명 꺼지기 %d분 전 — 미리 데움(목표 %g ℃)" % (left, x)
    return trng, None


def heater_hour_max(day: bool) -> float:
    """0.9.34 히터 시간당 상한 — 밤 보정이 켜져 있으면 밤에는 LED 전력이 빈 만큼 늘림."""
    return HEATER_HOUR_MAX_NIGHT_S if (NIGHT_COMP and not day) else HEATER_HOUR_MAX_S


def _in(x, rng: Optional[dict]) -> bool:
    return x is not None and rng is not None and rng["min"] <= x <= rng["max"]


def soil_calibrated(status: Optional[dict]) -> Optional[bool]:
    """True = 보정됨, False = 공장 기본값 그대로, None = 상태를 몰라 판단 불가."""
    if not status or "air" not in status or "water" not in status:
        return None
    return not (_num(status.get("air")) == SOIL_DEFAULT_AIR and _num(status.get("water")) == SOIL_DEFAULT_WATER)


def new_state() -> dict:
    return {"fan_idx": None, "fan_changed_at": 0.0, "led": None, "was_day": None,
            "pump_last_at": 0.0, "pump_day": None, "pump_count": 0, "pump_until": 0.0, "pump_started_at": 0.0,
            "fails": 0, "next_try_at": 0.0, "paused": None,
            "last_sent": None, "last_sent_at": 0.0, "last_result": None, "last_action": None,
            "last_eval": None, "rules": [], "alerts": [], "phase": None, "excursions": {}, "events": [],
            "manual_at": 0.0,
            "laya_fan_t": None, "laya_led_t": None, "laya_pump_t": None, "laya": None, "source": None,
            "led_target_at": 0.0, "target": None,
            "heater": new_device(), "humid": new_device(), "temp_hist": [], "stale_off_at": None,
            "air_last": None, "air_moved_at": None}


def new_device() -> dict:
    """히터 · 가습 한 장치의 기억. want = 자동 제어가 원하는 켬(True)/끔(False), None = 아직 모름(첫 판정에서 보고값)."""
    return {"want": None, "changed_at": 0.0, "on_at": None, "seen_on": False, "rest_until": 0.0,
            "runs": [], "cap": False, "laya_t": None, "reported": None, "limit": None, "dry": False,
            # 0.9.30 PWM(히터만 씀): duty = 자동 제어가 원하는 %, segs = 지난 60 분 (시작, 끝, duty), duty_at = 마지막 칸 바꾼 시각
            "duty": None, "duty_since": 0.0, "duty_at": 0.0, "segs": [], "high_since": None, "pwm_sent": None,
            "sp": None, "sp_mode": None, "d10": None, "dir": None, "energy_s": None, "report_mismatch": None}


def _excursion(st: dict, item: str, value, rng: Optional[dict], now: float):
    """범위 이탈 시작·해제를 상태에만 기록(AC-17: 내부적으로만)."""
    cur = st["excursions"].get(item)
    x = _num(value)
    side = None
    if x is not None and rng is not None:
        if x < rng["min"]:
            side = "low"
        elif x > rng["max"]:
            side = "high"
    if side and (cur is None or cur["side"] != side):
        st["excursions"][item] = {"side": side, "since": now, "value": x, "min": rng["min"], "max": rng["max"]}
        st["events"].append({"t": now, "item": item, "event": "start", "side": side, "value": x})
    elif side and cur is not None:
        cur["value"] = x
    elif not side and cur is not None and (x is not None or rng is None):
        st["excursions"].pop(item, None)
        st["events"].append({"t": now, "item": item, "event": "end", "value": x})
    del st["events"][:-EVENTS_KEEP]


FAN_ACTIONS = ("off", "down", "hold", "up")
LIGHT_ACTIONS = ("decrease", "hold", "increase")      # 주간에 쓰는 답. 주간 "off" 는 정의 밖 → 그 판정은 규칙


def _conf(ans: Optional[dict], q: str) -> float:
    c = ((ans or {}).get("confidence") or {}).get(q)
    return float(c) if isinstance(c, (int, float)) and not isinstance(c, bool) else 0.0


def laya_switches() -> dict:
    """0.9.33 Laya 답을 어디에 쓰는지(스위치) — /auto laya.switches · /auto/status 로 보여 줌."""
    return {"heater": laya.HEATER_ENABLED, "humid": laya.HUMID_ENABLED, "heater_pwm": HEATER_PWM,
            "in_range": LAYA_IN_RANGE, "suspect_scope": LAYA_SUSPECT_SCOPE, "spot_cap": HEATER_SPOT_CAP or None,
            "suspect_actuated_min": round(LAYA_SUSPECT_ACTUATED_S / 60.0) or None}


def note_air(st: dict, values: dict, now: float) -> None:
    """0.9.34 큐브가 보고한 배기팬 · 가습 · 히터 값이 바뀐 시각을 기억한다. 처음 보는 값이면(서버 시작 직후) 이력을
    모르므로 지금 움직인 것으로 본다."""
    air = (values.get("fan1"), values.get("humid"), values.get("heater"))
    if st.get("air_last") is None or st["air_last"] != air:
        st["air_moved_at"] = now
    st["air_last"] = air


def suspect_self_explained(reasons, st: dict, now: float) -> bool:
    """0.9.34 데이터 이상 까닭이 온습도 불일치뿐이고, 그 창 안에 공기 조작이 있었나(그러면 데이터 이상이 아님)."""
    if LAYA_SUSPECT_ACTUATED_S <= 0 or not reasons:
        return False
    if any(r not in SELF_EXPLAINED_SUSPECT for r in reasons):
        return False
    moved = st.get("air_moved_at")
    return moved is not None and now - moved <= LAYA_SUSPECT_ACTUATED_S


def _laya_summary(ans: Optional[dict], why: Optional[str], suspect: bool) -> dict:
    if ans is None:
        return {"connected": False, "reason": why, "switches": laya_switches()}
    return {"connected": True, "t": ans["t"], "age": ans["age"], "revision": ans["revision"],
            "answers": ans["top"], "confidence": ans["confidence"], "suspect": suspect, "switches": laya_switches()}


def evaluate(profile: dict, values: Optional[dict], status: Optional[dict], values_age: Optional[float],
             st: dict, now: float, irrigation: bool, laya_ans: Optional[dict] = None,
             laya_why: Optional[str] = None) -> dict:
    """한 번 판정. st(큐브별 기억)를 갱신하고 원하는 출력과 근거를 돌려준다.

    laya_ans = app/laya.latest() 의 쓸 수 있는 답(없으면 None → 규칙만), laya_why = 없을 때의 까닭.
    돌려주는 값: {"desired": {"fan1","led1","pump"(,"heater","humid")} 또는 None(판단 안 함), "rules": [...],
                 "alerts": [...], "pump_start": bool, "phase": "day"|"night", "readings": {...}, "ranges": {...},
                 "source": {"fan","led","pump"(,"heater","humid")}("rules"|"laya"|"laya-hold"|"limit"), "laya": {...}}
    heater · humid 는 장치가 그 칸을 보고할 때만(0.9.23)."""
    minute = kst_minutes(now)
    day = is_day(profile, minute)
    phase = "day" if day else "night"
    trng = profile["temp_day"] if day else profile["temp_night"]
    trng, night_why = night_temp_range(profile, trng, day, minute)     # 0.9.34 밤 보정 · 미리 데움
    hrng = profile["humidity_day"] if day else profile["humidity_night"]
    srng = profile["soil_moisture"]
    lrng = profile["lux_day"]
    lay = laya_ans
    out = {"desired": None, "rules": [], "alerts": [], "pump_start": False, "phase": phase,
           "readings": {}, "ranges": {"temp": trng, "humidity": hrng, "soil_moisture": srng,
                                      "lux": lrng if day else None},
           "source": {"fan": "rules", "led": "rules", "pump": "rules"},
           "laya": _laya_summary(lay, laya_why, False)}
    if values is None or values_age is None or values_age > STALE_S:
        out["alerts"].append("센서 점검 필요: 보고가 %d초 넘게 없음" % int(STALE_S))
        return out
    if values.get("diag_mode") is True:
        out["alerts"].append("진단 모드라 판단하지 않음")
        return out

    t, h = _num(values.get("temperature")), _num(values.get("humidity"))
    soil, lux = _num(values.get("moisture_pct")), _num(values.get("lux"))
    rep_fan, rep_led = _num(values.get("fan1")), _num(values.get("led1"))
    rep_pump = values.get("pump") is True
    out["readings"] = {"temperature": t, "humidity": h, "moisture_pct": soil, "lux": lux,
                       "fan1": rep_fan, "led1": rep_led, "pump": rep_pump}
    _excursion(st, "temp", t, trng, now)
    _excursion(st, "humidity", h, hrng, now)
    _excursion(st, "soil_moisture", soil, srng, now)
    _excursion(st, "lux", lux if day else None, lrng if day else None, now)
    tgt = {"temp": target_of(trng), "humidity": target_of(hrng), "lux": target_of(lrng) if day else None}
    if night_why:
        out["night_comp"] = night_why
        out["rules"].append("밤 보정: " + night_why)
    out["target"] = {"values": tgt, "enabled": {"temp": TARGET_TEMP, "humidity": TARGET_HUMID, "lux": TARGET_LUX},
                     "band": {"temp": TARGET_TEMP_BAND, "humidity": TARGET_HUM_BAND, "lux": TARGET_LUX_BAND}}

    note_air(st, values, now)

    # ── Laya 데이터 이상 → 출력 유지 (사용자 판정 2026-12-01) ──
    suspect = (lay is not None and (lay["top"] or {}).get("data_suspect") == "true"
               and _conf(lay, "data_suspect") >= laya.SUSPECT_MIN)
    if suspect and suspect_self_explained(lay.get("suspect_reasons"), st, now):
        suspect = False                                # 0.9.34 내 공기 조작이 설명하는 온습도 불일치
        mins = int((now - st["air_moved_at"]) // 60)
        out["laya"]["suspect_ignored"] = {"reasons": lay.get("suspect_reasons"), "air_moved_min_ago": mins}
        out["rules"].append("Laya: 데이터 이상 무시 — 까닭이 온습도 불일치뿐이고 %d분 전 배기팬 · 가습 · 히터가 바뀜" % mins)
    if lay is not None:
        out["laya"]["suspect"] = suspect
        low = {q: _conf(lay, q) for q, m in (("fan_action", laya.CHOICE_MIN), ("light_action", laya.CHOICE_MIN),
                                              ("irrigate_now", laya.NOUL_MIN)) if _conf(lay, q) < m}
        if low:
            out["laya"]["low_confidence"] = low       # 이 항목들은 규칙으로 판단
    if suspect:
        out["rules"].append("Laya: 데이터 이상(확신 %.2f) — 출력 유지" % _conf(lay, "data_suspect"))
    # 0.9.33 히터 · 가습을 끄는 데이터 이상 = 까닭이 온습도 쪽이거나 모를 때(LAYA_SUSPECT_SCOPE=1). 0 이면 suspect 그대로
    climate_suspect = suspect
    if suspect:
        reasons = lay.get("suspect_reasons")
        out["laya"]["suspect_reasons"] = reasons
        if LAYA_SUSPECT_SCOPE and not suspect_hits_climate(reasons):
            climate_suspect = False
            out["laya"]["suspect_scope"] = "까닭이 토양 · 조도뿐 — 히터 · 가습은 이어서"
    spot = spot_max(values)
    out["readings"]["temp_spot_max"] = spot

    # ── 배기팬 ──
    if st["fan_idx"] is None:
        st["fan_idx"] = nearest_step(rep_fan)
    idx = st["fan_idx"]
    fan_out = FAN_STEPS[idx]
    if t is None or h is None:
        out["alerts"].append("센서 점검 필요: 온습도 값 없음")
        if rep_fan is not None:
            fan_out = int(rep_fan)                     # 출력 유지
    elif suspect:
        out["source"]["fan"] = "laya-hold"
        if rep_fan is not None:                        # 장치가 보고한 지금 값 그대로, 끝나면 거기서 이어서
            fan_out = int(rep_fan)
            st["fan_idx"] = nearest_step(rep_fan)
    else:
        applied = rep_fan is not None and int(rep_fan) == FAN_STEPS[idx]
        night_fan = NIGHT_COMP and not day
        held = st["fan_changed_at"] and now - st["fan_changed_at"] < (FAN_HOLD_NIGHT_S if night_fan else FAN_HOLD_S)
        want, why = idx, None
        fa = (lay["top"] or {}).get("fan_action") if lay is not None else None
        # 0.9.27 목표 추종: 온도 · 습도가 모두 범위 안이면 켠 항목의 목표로 규칙이 판단(Laya 는 범위 끝 규칙을 배움)
        fan_tgt = (TARGET_TEMP or TARGET_HUMID) and _in(t, trng) and _in(h, hrng)
        tt_on, ht_on = fan_tgt and TARGET_TEMP, fan_tgt and TARGET_HUMID
        fan_ok = fa in FAN_ACTIONS and _conf(lay, "fan_action") >= laya.CHOICE_MIN
        if fan_tgt and fan_ok and LAYA_IN_RANGE:       # 0.9.33 범위 안에서도 Laya(문턱 아래면 목표 추종 규칙)
            fan_tgt = tt_on = ht_on = False
            out["laya"].setdefault("in_range", []).append("fan")
        use_laya = fan_ok and not fan_tgt
        if fan_tgt and fa in FAN_ACTIONS:
            out["laya"].setdefault("target_skip", {})["fan"] = "범위 안 — 목표 추종 규칙"
        t_down_ok = t <= tgt["temp"] if tt_on else t <= trng["max"] - TEMP_BAND
        h_down_ok = h <= tgt["humidity"] if ht_on else h <= hrng["max"] - HUM_BAND
        h_keep = tgt["humidity"] + TARGET_HUM_BAND if ht_on else hrng["max"] - HUM_BAND   # 이 위면 온도 때문에 팬을 내리지 않음
        if use_laya:
            out["source"]["fan"] = "laya"
            if fa == "off":
                want, why = 0, "Laya 끔"
            elif fa == "up":
                want, why = min(idx + 1, len(FAN_STEPS) - 1), "Laya 올림"
            elif fa == "down":
                want, why = max(idx - 1, 0), "Laya 내림"
            if fa in ("up", "down") and st["laya_fan_t"] == lay["t"]:
                want = idx                             # 이 답으로 이미 한 칸 바꿈
            if why:
                why += " (확신 %.2f)" % _conf(lay, "fan_action")
        elif t < trng["min"]:
            want, why = 0, "온도 낮음"
        elif t > trng["max"]:
            want, why = min(idx + 1, len(FAN_STEPS) - 1), "온도 높음"
        elif h > hrng["max"]:
            want, why = min(idx + 1, len(FAN_STEPS) - 1), "습도 높음"
        elif h < hrng["min"]:
            want, why = 0, "습도 낮음"
        elif tt_on and t < tgt["temp"] - TARGET_TEMP_BAND:      # 온도 목표 아래 → 내림. 단 습도가 위쪽 끝 근처면 유지
            if idx > 0 and h <= h_keep:                         # (0.9.27b: 범위를 지키는 것이 목표보다 먼저 — 12-07 01:55
                want, why = idx - 1, "온도 목표 아래(목표 %g ℃)" % tgt["temp"]   #  운영에서 내림 → 습도 범위 밖 → 올림 반복)
            elif idx > 0:
                why = "온도 목표 아래지만 습도 %g %% > %g %% — 유지" % (h, h_keep)
        elif tt_on and t > tgt["temp"] + TARGET_TEMP_BAND:
            want, why = min(idx + 1, len(FAN_STEPS) - 1), "온도 목표 위(목표 %g ℃)" % tgt["temp"]
        elif ht_on and h > tgt["humidity"] + TARGET_HUM_BAND and t >= trng["min"] + TEMP_BAND:
            want, why = min(idx + 1, len(FAN_STEPS) - 1), "습도 목표 위(목표 %g %%)" % tgt["humidity"]
        elif idx > 0 and t_down_ok and h_down_ok:
            want, why = idx - 1, "목표로 돌아옴" if fan_tgt else "범위 안으로 돌아옴"
        # 0.9.34 밤 보정: 밤에는 습도 · 온도가 최대를 넘을 때만 배기팬(바람은 순환팬). 출렁임(습도 70 ↔ 56 %)을 막음
        if night_fan and want > 0 and h <= hrng["max"] and t <= trng["max"]:
            if use_laya:
                out["source"]["fan"] = "rules"
                out["laya"]["night_fan"] = "밤 보정 — Laya '%s' 대신 끔" % fa
                use_laya = False
            want, why = 0, "밤 — 습도 %g %% ≤ 최대 %g %% · 온도 ≤ 최대라 끔%s" % (h, hrng["max"], " (%s 대신)" % why if why else "")
        # 0.9.29 습도 하한: 습도 > 최대면 배기팬을 33 % 아래로 두지 않는다 — Laya · '온도 낮음 → 0' 보다 먼저.
        # (12-07 01:27 · 01:47 · 02:14: 히터 쉼 2 분에 온도 < 최저 → 팬 0 → 5 분에 습도 79 %. 습기를 빼는 장치는 배기팬뿐)
        if FAN_HUMID_FLOOR and h > hrng["max"] and want < FAN_FLOOR_IDX:
            if use_laya:
                out["source"]["fan"] = "rules"
                out["laya"]["fan_floor"] = "습도 최대 초과 — Laya '%s' 대신 하한 %d %%" % (fa, FAN_STEPS[FAN_FLOOR_IDX])
                use_laya = False
            why = "습도 %g %% > 최대 %g %% — %d %% 아래로 안 내림%s" % (
                h, hrng["max"], FAN_STEPS[FAN_FLOOR_IDX], " (%s 대신)" % why if why else "")
            want = FAN_FLOOR_IDX
        if why:
            out["rules"].append("배기팬: " + why)
        if want != idx and applied and not held:
            st["fan_idx"] = want
            st["fan_changed_at"] = now
            if use_laya:
                st["laya_fan_t"] = lay["t"]
        fan_out = FAN_STEPS[st["fan_idx"]]

    # ── LED ──
    if not day:
        st["led"] = 0                                  # 야간 LED 0 은 늘 코드가
    elif suspect:
        out["source"]["led"] = "laya-hold"
        if st["was_day"] is False:                     # 광주기 시작은 시각 규칙이라 그대로 50 %(사용자 판정 2026-12-01)
            st["led"] = LED_DAY_START
        elif rep_led is not None:                      # 장치가 보고한 지금 값 그대로
            st["led"] = int(rep_led)
        elif st["led"] is None:
            st["led"] = LED_DAY_START
    else:
        if st["was_day"] is False:                     # 야간 → 주간
            st["led"] = LED_DAY_START
        elif st["led"] is None:                        # 주간 도중 시작·재시작
            st["led"] = int(rep_led) if rep_led is not None else LED_DAY_START
        elif lux is None:
            out["alerts"].append("센서 점검 필요: 조도 값 없음")
        elif rep_led is not None and int(rep_led) == st["led"]:   # 앞 단계가 적용된 뒤에만
            la = (lay["top"] or {}).get("light_action") if lay is not None else None
            led_tgt = TARGET_LUX and _in(lux, lrng)        # 0.9.27 범위 안 → 조도 목표 ± 허용폭(규칙)
            if (led_tgt and LAYA_IN_RANGE and la in LIGHT_ACTIONS
                    and _conf(lay, "light_action") >= laya.CHOICE_MIN):   # 0.9.33 범위 안에서도 Laya
                led_tgt = False
                out["laya"].setdefault("in_range", []).append("led")
            if led_tgt and la in LIGHT_ACTIONS:
                out["laya"].setdefault("target_skip", {})["led"] = "범위 안 — 목표 추종 규칙"
            if led_tgt:
                lt = tgt["lux"]
                if now - st.get("led_target_at", 0.0) >= TARGET_LED_HOLD_S:
                    if lux < lt * (1 - TARGET_LUX_BAND) and st["led"] < 100:
                        st["led"] = min(100, st["led"] + TARGET_LED_STEP)
                        st["led_target_at"] = now
                        out["rules"].append("LED: 조도 목표 아래(목표 %d lx)" % round(lt))
                    elif lux > lt * (1 + TARGET_LUX_BAND) and st["led"] > 0:
                        st["led"] = max(0, st["led"] - TARGET_LED_STEP)
                        st["led_target_at"] = now
                        out["rules"].append("LED: 조도 목표 위(목표 %d lx)" % round(lt))
            elif la in LIGHT_ACTIONS and _conf(lay, "light_action") >= laya.CHOICE_MIN:
                out["source"]["led"] = "laya"
                if st["laya_led_t"] != lay["t"]:
                    c = _conf(lay, "light_action")
                    if la == "increase" and st["led"] < 100:
                        st["led"] = min(100, st["led"] + LED_STEP)
                        st["laya_led_t"] = lay["t"]
                        out["rules"].append("LED: Laya 올림 (확신 %.2f)" % c)
                    elif la == "decrease" and st["led"] > 0:
                        st["led"] = max(0, st["led"] - LED_STEP)
                        st["laya_led_t"] = lay["t"]
                        out["rules"].append("LED: Laya 줄임 (확신 %.2f)" % c)
            elif lux < lrng["min"] and st["led"] < 100:
                st["led"] = min(100, st["led"] + LED_STEP)
                out["rules"].append("LED: 조도 낮음")
            elif lux > lrng["max"] and st["led"] > 0:
                st["led"] = max(0, st["led"] - LED_STEP)
                out["rules"].append("LED: 조도 높음")
    st["was_day"] = day

    # ── 급수 ──
    pump = now < st["pump_until"]                      # 펄스 진행 중이면 켜진 상태 유지
    if irrigation:
        today = kst_day(now)
        if st["pump_day"] != today:
            st["pump_day"], st["pump_count"] = today, 0
        cal = soil_calibrated(status)
        if cal is None:
            out["alerts"].append("급수 안 함: 장치 상태(보정값)를 아직 모름")
        elif cal is False:
            out["alerts"].append("급수 안 함: 토양 보정값이 공장 기본값")
        elif values.get("ads1115_ok") is False or soil is None:
            out["alerts"].append("센서 점검 필요: 토양 값 없음")
        elif suspect:
            out["source"]["pump"] = "laya-hold"
        elif not pump:
            ia = (lay["top"] or {}).get("irrigate_now") if lay is not None else None
            use_laya = ia in ("true", "false") and _conf(lay, "irrigate_now") >= laya.NOUL_MIN
            if use_laya:
                out["source"]["pump"] = "laya"
                want_pulse = ia == "true" and st["laya_pump_t"] != lay["t"]
                label = "Laya 급수 (확신 %.2f)" % _conf(lay, "irrigate_now")
            else:
                want_pulse = soil < srng["min"]
                label = "토양 건조"
            if want_pulse:
                if st["pump_count"] >= PUMP_MAX_PER_DAY:
                    out["rules"].append("급수: 오늘 %d회 다 씀" % PUMP_MAX_PER_DAY)
                elif st["pump_last_at"] and now - st["pump_last_at"] < PUMP_WAIT_S:
                    out["rules"].append("급수: 재급수 대기 중")
                else:
                    out["rules"].append("급수: " + label)
                    out["pump_start"] = True
                    pump = True
                    if use_laya:
                        st["laya_pump_t"] = lay["t"]

    out["desired"] = {"fan1": fan_out, "led1": int(st["led"]), "pump": pump}

    # ── 히터 · 가습 (0.9.23) — 텔레메트리에 heater · humid 를 보고하는 큐브(제어기 1.8.6~)에만 ──
    _remember_temp(st, t, now)
    rep_heater, rep_humid = _reported_on(values, "heater"), _reported_on(values, "humid")
    out["readings"]["heater"] = _num(values.get("heater")) if rep_heater is not None else None
    out["readings"]["humid"] = rep_humid
    st["heater"]["spot_max"] = spot
    if AUTO_HEATER and rep_heater is not None:
        if HEATER_PWM:                                 # 0.9.30 PWM 계단(docs/19)
            out["desired"]["heater"] = _heater_pwm(st, st["heater"], _reported_duty(values), values.get(DOOR_FIELD) is True,
                                                   t, trng, day, climate_suspect, lay, now, out, h, hrng)
        else:
            on = _heater(st, st["heater"], rep_heater, t, trng, day, climate_suspect, lay, now, out, h, hrng)
            out["desired"]["heater"] = HEATER_ON_PCT if on else 0
            _heater_note(st, st["heater"], t, trng, now)   # 보여 주기만(sp · d10 · 에너지) — 판단은 0.9.29 그대로
    if AUTO_HUMID and rep_humid is not None:
        on = _humid(st, st["humid"], rep_humid, t, h, hrng, climate_suspect, lay, now, out)
        out["desired"]["humid"] = on
    return out


# ══════════════════════════════════════════════ 히터 · 가습 (0.9.23, docs/13 §4)
#
# 판단 순서(히터, 위에서부터 먼저 맞는 줄. 정답 기준 docs/12 §2-1 = Laya r5 가 배운 것):
#   1 온도 없음 · 불가능 → 끔                                 (보고 끊김은 tick() 이 예외로 끔 명령, §4-3)
#   2 강제 한도(Laya 데이터 이상 · 온도 상한 · 야간 꺼 둠 · 연속 켬 · 시간당 가동) → 끔
#   3 마지막 켬 · 끔 뒤 3 분 → 유지
#   (Laya — LAYA_HEATER=1 이고 문턱을 넘은 답이면 4 ~ 6 대신 그 답)
#   4 켜짐이고 온도 ≥ 최저 + 1 ℃ → 끔   5 꺼짐이고 온도 < 최저 → 켬   6 그 밖 → 유지
#   제습 데움(0.9.25, HEATER_DRY): 습도 > 최대면 제습 상태(≤ 최대 − 3 %p 면 나옴). 그동안 4 는 '≥ 최저 + 3 ℃'(최대 − 1 ℃ 까지),
#   5 에 '꺼짐이고 온도 < 최저 + 2 ℃ → 켬' 을 더하고, Laya '끔' 답은 쓰지 않는다(r5 정답과 다름, docs/15 §5).
# 가습: 1 습도 없음 → 끔, 습도 ≥ 85 % · 60 분 온도 상승 > 2.5 ℃ → 끔, 2 강제 한도(데이터 이상 · 연속 켬), 3 최소 유지,
#   켜짐이고 습도 ≥ 최저 + 5 %p → 끔, 꺼짐이고 습도 < 최저 → 켬.
# 재전송 고리(docs/13 §4-4): 자동 제어가 켬을 원하는데 장치가 켜졌다가 스스로 꺼졌으면(펌웨어 한도) 켬을 다시 보내지 않고
#   그때부터 쉼으로 본다. 자동 제어도 같은 한도(연속 켬 → 쉼)를 스스로 세므로 보통은 먼저 끈다.

def _reported_on(values: dict, key: str) -> Optional[bool]:
    """장치가 보고한 켬 여부. 보고 칸이 없으면(옛 펌웨어) None → 그 장치는 판단하지 않는다."""
    if key not in values:
        return None
    v = values.get(key)
    if isinstance(v, bool):
        return v
    x = _num(v)
    return None if x is None else x > 0


def _remember_temp(st: dict, t, now: float):
    if t is None:
        return
    h = st["temp_hist"]
    if not h or now - h[-1][0] >= TEMP_HIST_STEP_S:
        h.append((now, t))
    while h and now - h[0][0] > 3900:
        h.pop(0)


def temp_change_60m(st: dict, t, now: float) -> Optional[float]:
    """지금 − 60 분 전 온도. 60 분 전(± 5 분) 기록이 없으면 None(자동 제어를 막 켰을 때 등)."""
    if t is None:
        return None
    old = [x for ts, x in st["temp_hist"] if now - 3900 <= ts <= now - 3300]
    return None if not old else round(t - old[0], 2)


def _on_seconds_last_hour(d: dict, now: float) -> float:
    total = sum(max(0.0, b - max(a, now - 3600)) for a, b in d["runs"])
    if d["want"] and d["on_at"] is not None:
        total += now - max(d["on_at"], now - 3600)
    return total


def _switch(d: dict, on: bool, now: float):
    if d["want"] == on:
        return
    if d["want"] and d["on_at"] is not None:
        d["runs"].append((d["on_at"], now))
    d["runs"] = [r for r in d["runs"] if r[1] > now - 3600]
    d["want"], d["changed_at"] = on, now
    d["on_at"] = now if on else None
    d["seen_on"] = False


def _start(d: dict, rep: bool, now: float):
    d["reported"] = rep
    if d["want"] is None:                              # 첫 판정 · 자동 제어를 막 켬 → 장치 보고값에서 시작
        d["want"], d["changed_at"], d["seen_on"] = rep, 0.0, rep
        d["on_at"] = now if rep else None
    if d["want"] and rep:
        d["seen_on"] = True


def _device_laya(lay, q: str, enabled: bool, out: dict, name: str):
    """(쓸 답 또는 None, 확신). 스위치가 꺼져 있으면 보여 주기만(out["laya"][name])."""
    if lay is None:
        return None, 0.0
    ans, c = (lay["top"] or {}).get(q), _conf(lay, q)
    if ans is None:
        return None, 0.0                               # 판 4 기록(r3)에는 이 질문이 없다
    usable = ans in DEVICE_ACTIONS and c >= (laya.DEVICE_ON_MIN if ans == "on" else laya.DEVICE_OFF_MIN)
    out["laya"][name] = {"answer": ans, "confidence": c, "enabled": enabled, "used": bool(enabled and usable)}
    return (ans if enabled and usable else None), c


def _decide(d: dict, rule_on: Optional[bool], rule_why: Optional[str], lay, lans, lconf,
            blocked_on: Optional[str], now: float, out: dict, name: str, label: str) -> bool:
    """최소 유지 · Laya · 규칙 · 켬 막힘(쉼 · 시간당)을 합쳐 상태를 바꾼다. 돌려주는 값 = 켬 여부."""
    if d["changed_at"] and now - d["changed_at"] < DEVICE_HOLD_S:
        return bool(d["want"])
    want, why = d["want"], None
    if lans is not None:
        out["source"][name] = "laya"
        target = {"on": True, "off": False}.get(lans, d["want"])
        if target != d["want"] and d["laya_t"] == lay["t"]:
            target = d["want"]                         # 이 답으로 이미 한 번 바꿈
        if target != d["want"]:
            want, why = target, "Laya %s (확신 %.2f)" % ("켬" if target else "끔", lconf)
    elif rule_on is not None and rule_on != d["want"]:
        want, why = rule_on, rule_why
    if want and not d["want"] and blocked_on:
        out["rules"].append("%s: 켤 조건이지만 %s" % (label, blocked_on))
        return False
    if why:
        out["rules"].append("%s: %s" % (label, why))
    if want != d["want"]:
        _switch(d, bool(want), now)
        if lans is not None:
            d["laya_t"] = lay["t"]
    return bool(d["want"])


def _device_off_itself(d: dict, rep: bool, rest_s: float, now: float, out: dict, name: str, label: str) -> bool:
    if d["want"] and d["seen_on"] and rep is False:
        _switch(d, False, now)
        d["rest_until"] = now + rest_s
        d["limit"] = "장치가 끔"
        out["source"][name] = "limit"
        out["rules"].append("%s: 장치가 스스로 끔(펌웨어 한도로 보임) — %d분 쉼, 다시 켜라고 보내지 않음"
                            % (label, int(rest_s // 60)))
        return True
    return False


def _force_off(d: dict, why: str, src: str, now: float, out: dict, name: str, label: str, rest_s: float = 0.0):
    d["limit"] = why
    if d["want"]:                                      # 이번 판정에서 끈 때만 출처를 남긴다(꺼져 있으면 규칙 그대로)
        out["source"][name] = src
        _switch(d, False, now)
        if rest_s:
            d["rest_until"] = now + rest_s
        out["rules"].append("%s: %s — 끔" % (label, why))
    return False


def _dry_state(d: dict, h, hrng: Optional[dict]) -> bool:
    """제습 상태(0.9.25). 습도 > 최대 → 들어감, 습도 ≤ 최대 − 3 %p → 나옴, 그 사이는 그대로. 습도 없음 · 꺼 둠 → 아님."""
    hx = _num(h)
    if not HEATER_DRY or hx is None or not hrng:
        d["dry"] = False
    elif hx > hrng["max"]:
        d["dry"] = True
    elif hx <= hrng["max"] - HEATER_DRY_EXIT_BELOW_MAX:
        d["dry"] = False
    return bool(d.get("dry"))


def _heater(st: dict, d: dict, rep: bool, t, trng: dict, day: bool, suspect: bool, lay, now: float, out: dict,
            h=None, hrng: Optional[dict] = None) -> bool:
    _start(d, rep, now)
    out["source"]["heater"] = "rules"
    lans, lconf = _device_laya(lay, "heater_action", laya.HEATER_ENABLED, out, "heater")
    d["limit"] = None
    dry = _dry_state(d, h, hrng)
    if dry and lans == "off":                          # r5 는 최저 + 1 ℃ 에서 끔을 배움 — 제습 중에는 규칙을 따른다
        lans = None
        out["laya"]["heater"]["used"] = False
        out["laya"]["heater"]["skipped"] = "제습 데움 중"
    if TARGET_TEMP and lans is not None and _in(t, trng):   # 0.9.27 범위 안 → 목표 추종 규칙
        lans = None
        out["laya"]["heater"]["used"] = False
        out["laya"]["heater"]["skipped"] = "범위 안 — 목표 추종 규칙"
    if lay is not None and "heater" in out["laya"] and _laya_v6(lay):   # 0.9.33 r6 방향 답은 켬 · 끔에 못 씀
        out["laya"]["heater"]["used"] = False
        out["laya"]["heater"]["v6"] = True
        out["laya"]["heater"]["skipped"] = "4 선택지(r6) 답 — HEATER_PWM=0 이라 쓰지 않음"
        if laya.HEATER_ENABLED:
            out["alerts"].append("LAYA_HEATER=1 이지만 HEATER_PWM=0 — r6 히터 답(올림 · 내림)은 켬 · 끔에 쓸 수 없음. "
                                 "HEATER_PWM=1 을 먼저 켜야 함")
    if _device_off_itself(d, rep, HEATER_REST_S, now, out, "heater", "히터"):
        return False
    if t is not None and t >= HEATER_TEMP_CAP:
        d["cap"] = True
    elif d["cap"] and t is not None and t < HEATER_TEMP_RESUME:
        d["cap"] = False
    if t is None or not (TEMP_IMPOSSIBLE[0] < t < TEMP_IMPOSSIBLE[1]):
        return _force_off(d, "온도를 믿을 수 없음", "rules", now, out, "heater", "히터")
    if suspect:
        return _force_off(d, "Laya 데이터 이상", "limit", now, out, "heater", "히터")
    if d["cap"]:
        return _force_off(d, "온도 상한 %g ℃ (%g ℃ 아래로 내려오면 다시)" % (HEATER_TEMP_CAP, HEATER_TEMP_RESUME),
                          "limit", now, out, "heater", "히터")
    if _spot_state(d):
        return _force_off(d, _spot_why(d), "limit", now, out, "heater", "히터")
    if not day and not HEATER_NIGHT:
        return _force_off(d, "야간 가동 꺼 둠(HEATER_NIGHT=0)", "limit", now, out, "heater", "히터")
    if d["want"] and d["on_at"] is not None and now - d["on_at"] >= HEATER_RUN_MAX_S:
        return _force_off(d, "연속 켬 %d분 → %d분 쉼" % (HEATER_RUN_MAX_S // 60, HEATER_REST_S // 60), "limit",
                          now, out, "heater", "히터", HEATER_REST_S)
    hour = _on_seconds_last_hour(d, now)
    hour_max = heater_hour_max(day)                   # 0.9.34 밤에는 LED 전력이 빈 만큼
    if d["want"] and hour >= hour_max:
        return _force_off(d, "지난 60분 켬 %d분" % (hour_max // 60), "limit", now, out, "heater", "히터")
    blocked = None
    if now < d["rest_until"]:
        blocked = "쉼 중(%d초 남음)" % int(d["rest_until"] - now)
    elif hour >= hour_max:
        blocked = "지난 60분 켬 %d분" % (hour_max // 60)
    lo = trng["min"]
    if dry:
        off_at = min(lo + HEATER_DRY_OFF_ABOVE_MIN, trng["max"] - 1.0)
        on_below = min(lo + HEATER_DRY_ON_ABOVE_MIN, off_at - 1.0)
    else:
        off_at, on_below = lo + HEATER_OFF_ABOVE_MIN, lo
    # 0.9.27 목표 추종: 켬 = 목표 − 허용폭 아래, 끔 = 목표 이상. 제습 · 기본보다 높을 때만, 온도 상한 − 1 ℃ 를 넘지 않게
    tt = target_of(trng) if TARGET_TEMP else None
    by_tgt = tt is not None and min(tt, HEATER_TEMP_CAP - 1.0) > off_at
    if by_tgt:
        off_at = min(tt, HEATER_TEMP_CAP - 1.0)
        on_below = min(max(on_below, tt - TARGET_TEMP_BAND), off_at - 0.5)
    if d["want"]:
        if by_tgt:
            rule_on, why = (False, "온도 ≥ 목표 %g ℃" % off_at) if t >= off_at else (None, None)
        elif dry:
            rule_on, why = (False, "온도 ≥ 최저 + %g ℃(제습)" % (off_at - lo)) if t >= off_at else (None, None)
        else:
            rule_on, why = (False, "온도 ≥ 최저 + %g ℃" % HEATER_OFF_ABOVE_MIN) if t >= lo + HEATER_OFF_ABOVE_MIN else (None, None)
    elif t < lo:
        rule_on, why = True, "온도 낮음(최저 %g ℃)" % lo
    elif by_tgt and t < on_below:
        rule_on, why = True, "온도 목표 아래(목표 %g ℃)" % tt
    elif dry and t < on_below:
        rule_on, why = True, "제습 데움(습도 %g %% > %g %%)" % (_num(h), hrng["max"])
    else:
        rule_on, why = None, None
    on = _decide(d, rule_on, why, lay, lans, lconf, blocked, now, out, "heater", "히터")
    if blocked and not on:
        d["limit"] = blocked
    return on


def _humid(st: dict, d: dict, rep: bool, t, h, hrng: dict, suspect: bool, lay, now: float, out: dict) -> bool:
    _start(d, rep, now)
    out["source"]["humid"] = "rules"
    lans, lconf = _device_laya(lay, "humidifier_action", laya.HUMID_ENABLED, out, "humid")
    d["limit"] = None
    if TARGET_HUMID and lans is not None and _in(h, hrng) and LAYA_IN_RANGE:   # 0.9.33 범위 안에서도 Laya
        out["laya"].setdefault("in_range", []).append("humid")
    elif TARGET_HUMID and lans is not None and _in(h, hrng):   # 0.9.27 범위 안 → 목표 추종 규칙
        lans = None
        out["laya"]["humid"]["used"] = False
        out["laya"]["humid"]["skipped"] = "범위 안 — 목표 추종 규칙"
    if _device_off_itself(d, rep, HUMID_REST_S, now, out, "humid", "가습"):
        return False
    rise = temp_change_60m(st, t, now)
    if h is None:
        return _force_off(d, "습도 값 없음", "rules", now, out, "humid", "가습")
    if h >= HUMID_TOO_WET:
        return _force_off(d, "습도 %g %% 이상" % HUMID_TOO_WET, "rules", now, out, "humid", "가습")
    if rise is not None and rise > HUMID_STOP_TEMP_RISE:
        return _force_off(d, "60분 온도 상승 %.1f ℃" % rise, "rules", now, out, "humid", "가습")
    if suspect:
        return _force_off(d, "Laya 데이터 이상", "limit", now, out, "humid", "가습")
    if d["want"] and d["on_at"] is not None and now - d["on_at"] >= HUMID_RUN_MAX_S:
        return _force_off(d, "연속 켬 %d분 → %d분 쉼" % (HUMID_RUN_MAX_S // 60, HUMID_REST_S // 60), "limit",
                          now, out, "humid", "가습", HUMID_REST_S)
    blocked = "쉼 중(%d초 남음)" % int(d["rest_until"] - now) if now < d["rest_until"] else None
    lo = hrng["min"]
    if TARGET_HUMID:                                   # 0.9.27 목표 추종: 켬 = 목표 − 허용폭 아래, 끔 = 목표 이상
        ht = target_of(hrng)
        off_at = max(ht, lo + 1.0)
        on_below = min(max(lo, ht - TARGET_HUM_BAND), off_at - 1.0)
        if d["want"]:
            rule_on, why = (False, "습도 ≥ 목표 %g %%" % off_at) if h >= off_at else (None, None)
        elif h < lo:
            rule_on, why = True, "습도 낮음(최저 %g %%)" % lo
        elif h < on_below:
            rule_on, why = True, "습도 목표 아래(목표 %g %%)" % ht
        else:
            rule_on, why = None, None
    elif d["want"]:
        rule_on, why = (False, "습도 ≥ 최저 + %g %%p" % HUMID_OFF_ABOVE_MIN) if h >= lo + HUMID_OFF_ABOVE_MIN else (None, None)
    else:
        rule_on, why = (True, "습도 낮음(최저 %g %%)" % lo) if h < lo else (None, None)
    on = _decide(d, rule_on, why, lay, lans, lconf, blocked, now, out, "humid", "가습")
    if blocked and not on:
        d["limit"] = blocked
    return on


# ══════════════════════════════════════════════ 히터 PWM 계단 (0.9.30, helpai-decision docs/19 v1)
#
# 판단 순서(위에서부터): 장치가 스스로 끔 → 쉼 · 0 / 안전(온도 불가 · 문 열림 · 데이터 이상 · 28 ℃ 상한 이력 · 야간 꺼 둠) → 바로 0 /
#   방향(Laya r6 4 선택지 답, 없거나 문턱 아래면 §2 규칙) → 다음 duty(칸 · 처음 50 % · 20 % 아래면 0 · 최대) /
#   코드 한도: 고출력 연속 → 한 칸 내림 · 에너지 한도 → 70 % 이하(이 둘은 바로) · 쉼 중 켬 막음 · 0 ↔ > 0 뒤 3 분 · 칸 사이 120 초.

def heater_sp(trng: dict, dry: bool, target_on: bool):
    """(기준 온도 sp, 'base' | 'dry' | 'target'). 0.9.29 히터 끄는 점 — 세 기준 중 가장 높은 것(같으면 앞 것)."""
    lo = trng["min"]
    sp, mode = lo + HEATER_OFF_ABOVE_MIN, "base"
    if dry:
        v = min(lo + HEATER_DRY_OFF_ABOVE_MIN, trng["max"] - 1.0)
        if v > sp:
            sp, mode = v, "dry"
    if target_on:
        tt = target_of(trng)
        if tt is not None and min(tt, HEATER_TEMP_CAP - 1.0) > sp:
            sp, mode = min(tt, HEATER_TEMP_CAP - 1.0), "target"
    return round(sp, 2), mode


def heater_direction(duty, t, d10, sp: float, unsafe: bool = False, night_off: bool = False) -> str:
    """docs/19 §2 방향 규칙(Laya r6 정답과 같음). duty = 보고 duty(None = 보고 칸 없음), d10 None = 0.
    unsafe = 문 열림 · 보고 끊김 · 데이터 이상. 비교는 소수 둘째 자리 반올림 값끼리, 경계값은 hold."""
    if duty is None:
        return "hold"
    on = duty > 0
    stop = "off" if on else "hold"
    if unsafe or t is None or not (TEMP_IMPOSSIBLE[0] < t < TEMP_IMPOSSIBLE[1]):
        return stop
    if night_off:
        return stop
    tr = round(t, 2)
    if tr >= round(HEATER_TEMP_CAP, 2) or tr >= round(sp + HEATER_SP_OFF, 2):
        return stop
    p = round(t + (d10 or 0.0), 2)
    if p > round(sp + HEATER_SP_BAND, 2):
        return "down" if on else "hold"
    if p < round(sp - HEATER_SP_BAND, 2):
        return "hold" if duty >= 100 else "up"
    return "hold"


def next_duty(duty, direction: str):
    """방향 → 다음 duty(§3, 에너지 · 간격 한도 없을 때). 올림: 0 이면 START, 아니면 + 칸(최대까지). 내림: − 칸, MIN 아래면 0."""
    if duty is None:
        return None
    duty = int(duty)
    if direction == "off":
        return 0
    if direction == "up":
        return min(HEATER_PWM_START if duty <= 0 else duty + HEATER_PWM_STEP, HEATER_PWM_MAX)
    if direction == "down":
        n = duty - HEATER_PWM_STEP
        return 0 if n < HEATER_PWM_MIN else n
    return duty


def temp_change_10m(st: dict, t, now: float) -> Optional[float]:
    """지금 − 10 분 전 온도(± 2 분 안 가장 가까운 기록). 없으면 None(규칙은 0 으로 봄)."""
    if t is None:
        return None
    best = None
    for ts, x in st["temp_hist"]:
        gap = abs((now - ts) - HEATER_D10_S)
        if gap <= HEATER_D10_TOL_S and (best is None or gap < best[0]):
            best = (gap, x)
    return None if best is None else round(t - best[1], 2)


def _reported_duty(values: dict) -> Optional[int]:
    v = values.get("heater")
    if isinstance(v, bool):
        return 100 if v else 0
    x = _num(v)
    return None if x is None else int(round(max(0.0, min(100.0, x))))


def _energy_s(d: dict, now: float) -> float:
    """지난 60 분 Σ(duty/100 × 초) — 자동 제어가 원한 duty 기준."""
    lo = now - 3600
    e = sum(du / 100.0 * max(0.0, b - max(a, lo)) for a, b, du in d["segs"])
    if d.get("duty"):
        e += d["duty"] / 100.0 * max(0.0, now - max(d["duty_since"], lo))
    return e


def _set_duty(d: dict, duty: int, now: float):
    """duty 를 바꾸고 에너지 기록 · 켬/끔 기억(want · on_at · changed_at — 0 ↔ > 0 일 때만)을 맞춘다."""
    duty = int(max(0, min(100, duty)))
    cur = int(d.get("duty") or 0)
    if duty != cur:
        if cur > 0:
            d["segs"].append((d["duty_since"], now, cur))
        d["duty"], d["duty_since"], d["duty_at"] = duty, now, now
        if duty < HEATER_PWM_HIGH_PCT:
            d["high_since"] = None
        elif cur < HEATER_PWM_HIGH_PCT:
            d["high_since"] = now
    elif d.get("duty") is None:
        d["duty"], d["duty_since"] = duty, now
    d["segs"] = [s for s in d["segs"] if s[1] > now - 3600]
    _switch(d, duty > 0, now)


def _heater_out(d: dict) -> int:
    """보낼 히터 값(펄스 끄기 프레임 등)."""
    if HEATER_PWM:
        return int(d.get("duty") or 0)
    return HEATER_ON_PCT if d["want"] else 0


def _laya_v6(lay: dict) -> bool:
    """히터 답이 4 선택지(off · down · hold · up = 질문 판 6)인가. 수집기 기록의 선택지 확률 칸 또는 questions_version 으로."""
    ch = (lay.get("choices") or {}).get("heater_action")
    if ch:
        return set(ch) == set(HEATER_DIRS)
    qv = lay.get("questions_version")
    return isinstance(qv, int) and not isinstance(qv, bool) and qv >= 6


def _heater_laya_pwm(lay, out: dict):
    """(쓸 방향 답 또는 None, 확신). 3 선택지(r5) 답은 쓰지 않음. 스위치가 꺼져 있으면 보여 주기만."""
    if lay is None:
        return None, 0.0
    ans, c = (lay["top"] or {}).get("heater_action"), _conf(lay, "heater_action")
    if ans is None:
        return None, 0.0
    v6 = _laya_v6(lay)
    thr = laya.DEVICE_ON_MIN if ans == "up" else laya.DEVICE_OFF_MIN
    usable = v6 and ans in HEATER_DIRS and c >= thr
    info = {"answer": ans, "confidence": c, "enabled": laya.HEATER_ENABLED, "used": bool(laya.HEATER_ENABLED and usable),
            "pwm": True, "v6": v6}
    if not v6:
        info["skipped"] = "3 선택지(r5) 답 — PWM 에서는 쓰지 않음"
    out["laya"]["heater"] = info
    return (ans if info["used"] else None), c


def _heater_note(st: dict, d: dict, t, trng: dict, now: float):
    """HEATER_PWM=0 일 때 /auto 에 보여 줄 sp · d10 · 에너지(판단에는 쓰지 않음)."""
    sp, mode = heater_sp(trng, bool(d.get("dry")), TARGET_TEMP)
    d["sp"], d["sp_mode"], d["d10"] = sp, mode, temp_change_10m(st, t, now)
    d["energy_s"] = round(_on_seconds_last_hour(d, now) * HEATER_ON_PCT / 100.0)
    d["dir"] = None


_DIR_KO = {"off": "끔", "down": "내림", "hold": "유지", "up": "올림"}


def _heater_pwm(st: dict, d: dict, rep: Optional[int], door: bool, t, trng: dict, day: bool, suspect: bool, lay,
                now: float, out: dict, h=None, hrng: Optional[dict] = None) -> int:
    rep = int(rep or 0)
    _start(d, rep > 0, now)
    if d["duty"] is None:                              # 첫 판정 · 자동 제어를 막 켬 → 장치 보고 duty 에서 시작
        d["duty"], d["duty_since"], d["duty_at"] = rep, now, 0.0
        d["high_since"] = now if rep >= HEATER_PWM_HIGH_PCT else None
    out["source"]["heater"] = "rules"
    d["limit"], d["dir"] = None, None
    dry = _dry_state(d, h, hrng)
    sp, mode = heater_sp(trng, dry, TARGET_TEMP)
    d10 = temp_change_10m(st, t, now)
    d["sp"], d["sp_mode"], d["d10"] = sp, mode, d10
    lans, lconf = _heater_laya_pwm(lay, out)
    if rep > 0 and d["duty"] > 0 and rep != d["duty"] and now - d["duty_at"] >= HEATER_PWM_STEP_S:
        d["report_mismatch"] = {"sent": d["duty"], "reported": rep}
        out["alerts"].append("히터 보고 %d %% 가 보낸 duty %d %% 와 다름 — 펌웨어 보고 방식 확인 필요(docs/19 F1)"
                             % (rep, d["duty"]))
    elif rep == d["duty"]:
        d["report_mismatch"] = None

    def done(duty_now: int) -> int:
        d["energy_s"] = round(_energy_s(d, now))
        return duty_now

    if _device_off_itself(d, rep > 0, HEATER_REST_S, now, out, "heater", "히터"):
        _set_duty(d, 0, now)
        d["dir"] = "off"                               # 보고가 0 이 되기 전엔 켜져 있었음
        return done(0)
    if t is not None and t >= HEATER_TEMP_CAP:
        d["cap"] = True
    elif d["cap"] and t is not None and t < HEATER_TEMP_RESUME:
        d["cap"] = False
    safety = None
    if t is None or not (TEMP_IMPOSSIBLE[0] < t < TEMP_IMPOSSIBLE[1]):
        safety = ("온도를 믿을 수 없음", "rules")
    elif door:
        safety = ("문 열림", "limit")
    elif suspect:
        safety = ("Laya 데이터 이상", "limit")
    elif d["cap"]:
        safety = ("온도 상한 %g ℃ (%g ℃ 아래로 내려오면 다시)" % (HEATER_TEMP_CAP, HEATER_TEMP_RESUME), "limit")
    elif _spot_state(d):
        safety = (_spot_why(d), "limit")
    elif not day and not HEATER_NIGHT:
        safety = ("야간 가동 꺼 둠(HEATER_NIGHT=0)", "limit")
    if safety:
        was = int(d["duty"] or 0)
        _force_off(d, safety[0], safety[1], now, out, "heater", "히터")
        _set_duty(d, 0, now)
        d["limit"], d["dir"] = safety[0], ("off" if was > 0 else "hold")   # §2: duty 0 이면 hold
        return done(0)

    cur = int(d["duty"])
    rule_dir = heater_direction(cur, t, d10, sp)
    dirn = rule_dir
    if lans is not None:
        out["source"]["heater"] = "laya"
        dirn = lans
        if lans in ("up", "down") and d["laya_t"] == lay["t"]:
            dirn = "hold"                              # 이 답으로 이미 한 칸 바꿈
    d["dir"] = dirn
    nxt = next_duty(cur, dirn)
    p = round(t + (d10 or 0.0), 2)
    basis = "온도 %g, 10분 %+g → %g, 기준 %g ℃(%s)" % (t, d10 or 0.0, p, sp, mode)
    if lans is not None:
        basis = "Laya %s (확신 %.2f) — %s" % (_DIR_KO[lans], lconf, basis)
    limit, forced = None, False
    # 코드 한도 1: 고출력 연속 → 한 칸 내림(쉼 대신, 바로)
    if (cur >= HEATER_PWM_HIGH_PCT and d["high_since"] is not None
            and now - d["high_since"] >= HEATER_RUN_MAX_S and nxt > cur - HEATER_PWM_STEP):
        nxt, forced = cur - HEATER_PWM_STEP, True
        limit = "%d %% 이상 %d분 이어짐 → 한 칸 내림" % (HEATER_PWM_HIGH_PCT, HEATER_RUN_MAX_S // 60)
    # 코드 한도 2: 에너지 한도 → duty 상한(끄지 않음). 지금 duty 가 넘으면 바로 내림
    energy = _energy_s(d, now)
    if energy >= HEATER_HOUR_MAX_S:
        ecap = pwm_energy_cap()
        if nxt > ecap:
            forced = forced or cur > ecap
            nxt = ecap
            limit = "지난 60분 에너지 %d초 ≥ %d초 → %d %% 이하" % (energy, HEATER_HOUR_MAX_S, ecap)
    if nxt != cur and not forced:
        if cur == 0 and nxt > 0 and now < d["rest_until"]:
            limit, nxt = "쉼 중(%d초 남음)" % int(d["rest_until"] - now), cur
        elif (cur == 0) != (nxt == 0) and d["changed_at"] and now - d["changed_at"] < DEVICE_HOLD_S:
            limit, nxt = "켬 · 끔 뒤 최소 유지(%d초 남음)" % int(DEVICE_HOLD_S - (now - d["changed_at"])), cur
        elif dirn != "off" and d["duty_at"] and now - d["duty_at"] < HEATER_PWM_STEP_S:
            limit, nxt = "칸 사이 %d초(%d초 남음)" % (HEATER_PWM_STEP_S, int(HEATER_PWM_STEP_S - (now - d["duty_at"]))), cur
    if nxt != cur:
        out["rules"].append("히터: %s %d → %d %% (%s)%s" % (_DIR_KO.get(dirn, dirn) if not forced else "내림", cur, nxt,
                                                          basis, " — " + limit if limit else ""))
        if forced:
            out["source"]["heater"] = "limit"
        _set_duty(d, nxt, now)
        if forced and nxt >= HEATER_PWM_HIGH_PCT:
            d["high_since"] = now                      # 고출력 한도는 10 분에 한 칸씩
        if lans is not None and not forced:
            d["laya_t"] = lay["t"]
    elif limit and dirn != "hold":
        out["rules"].append("히터: %s 원하지만 %s — %d %% 유지 (%s)" % (_DIR_KO.get(dirn, dirn), limit, cur, basis))
    d["limit"] = limit
    return done(int(d["duty"]))


def spot_max(values: Optional[dict]):
    """센서 셋(temp_1 · temp_2 · temp_3) 가운데 가장 높은 값(불가능한 값 · 없음은 뺌). 하나도 없으면 None."""
    xs = [_num((values or {}).get(k)) for k in SPOT_FIELDS]
    xs = [x for x in xs if x is not None and TEMP_IMPOSSIBLE[0] < x < TEMP_IMPOSSIBLE[1]]
    return max(xs) if xs else None


def suspect_hits_climate(reasons) -> bool:
    """데이터 이상 까닭이 온습도 쪽인가. 까닭을 모르면(없음 · 빈 목록) 그렇다고 본다(0.9.23 처럼 끔)."""
    if not reasons:
        return True
    return any(r not in NON_CLIMATE_SUSPECT for r in reasons)


def _spot_state(d: dict) -> bool:
    """0.9.33 한 자리 상한 상태. 센서 셋 최고 ≥ HEATER_SPOT_CAP → 들어감, < 상한 − 1 ℃ → 나옴. 끔 · 값 없음 → 아님."""
    s = d.get("spot_max")
    if HEATER_SPOT_CAP <= 0 or s is None:
        d["spot_cap"] = False
    elif s >= HEATER_SPOT_CAP:
        d["spot_cap"] = True
    elif d.get("spot_cap") and s < HEATER_SPOT_CAP - HEATER_SPOT_RESUME_BELOW:
        d["spot_cap"] = False
    return bool(d.get("spot_cap"))


def _spot_why(d: dict) -> str:
    return "한 자리 온도 %g ℃ ≥ %g ℃ (센서 셋 최고, %g ℃ 아래로 내려오면 다시)" % (
        d.get("spot_max"), HEATER_SPOT_CAP, HEATER_SPOT_CAP - HEATER_SPOT_RESUME_BELOW)


def heater_view(d: dict, now: float) -> dict:
    """0.9.30 /auto heater 에 더하는 값."""
    duty = d.get("duty") if HEATER_PWM else (None if d["want"] is None else (HEATER_ON_PCT if d["want"] else 0))
    return {"pwm": HEATER_PWM, "duty": duty, "sp": d.get("sp"), "sp_mode": d.get("sp_mode"),
            "energy_s": d.get("energy_s"), "d10": d.get("d10"), "dir": d.get("dir"),
            "report_mismatch": d.get("report_mismatch"), "spot_max": d.get("spot_max"),
            "spot_cap": bool(d.get("spot_cap")), "spot_cap_c": HEATER_SPOT_CAP or None}


def device_view(d: dict, now: float) -> dict:
    return {"want": d["want"], "reported": d["reported"], "on_at": d["on_at"],
            "rest_until": d["rest_until"] if d["rest_until"] > now else None,
            "hour_on_min": round(_on_seconds_last_hour(d, now) / 60.0, 1), "cap": d["cap"], "limit": d["limit"],
            "dry": bool(d.get("dry"))}


def diff(desired: dict, readings: dict) -> dict:
    """장치 보고와 다른 출력만."""
    d = {}
    for k in ("fan1", "led1"):
        if readings.get(k) is None or int(readings[k]) != desired[k]:
            d[k] = desired[k]
    if bool(readings.get("pump")) != desired["pump"]:
        d["pump"] = desired["pump"]
    if "heater" in desired and (readings.get("heater") is None or int(readings["heater"]) != desired["heater"]):
        d["heater"] = desired["heater"]
    if "humid" in desired and bool(readings.get("humid")) != desired["humid"]:
        d["humid"] = desired["humid"]
    return d


# ══════════════════════════════════════════════ 루프 (main 이 bind 로 연결)

_states: Dict[str, dict] = {}
_locks: Dict[str, asyncio.Lock] = {}
_deps = {}
_log: Callable = print
_task: Optional[asyncio.Task] = None
stats = {"running": False, "ticks": 0, "commands": 0, "failures": 0, "last_tick": None, "last_error": None}


def set_logger(fn):
    global _log
    _log = fn


# ── 자동 제어 기록 (0.9.26) — 판정 기억과 따로(끄기 · 사람 조작 · 다시 켜기에도 남게) ──
_records: Dict[str, deque] = {}
_records_lock = threading.Lock()      # 송신은 이벤트 루프, 조회 라우트는 스레드 풀에서 돈다
LOG_SINCE = time.time()               # 이 프로세스가 기록을 모으기 시작한 시각(서버 시작)

EVENTS = {   # 사건 이름 → 기본 문장
    "on": "자동 제어 켬",
    "off": "자동 제어 끔",
    "manual_off": "사람이 직접 조작해 자동 제어가 꺼짐",
    "pause": "일시 정지",
    "resume": "일시 정지 풀림(자동 제어 다시 켬)",
    "crop": "작물 바꿈",
    "start": "판정 시작",
    "gone": "설정에서 자동 제어가 꺼진 것을 확인 — 판정 멈춤",
}


def _record(sn: str, entry: dict):
    with _records_lock:
        q = _records.get(sn)
        if q is None or q.maxlen != LOG_KEEP:
            q = _records[sn] = deque(q or (), maxlen=LOG_KEEP)
        q.append(entry)


def record_command(sn: str, now: float, sent: dict, result: str, rules: List[str], source: Optional[dict] = None,
                   readings: Optional[dict] = None, kind: str = "command"):
    """보낸 명령 한 건. kind = command(판정) · pulse_off(급수 펄스 끝) · stale_off(보고 끊김 끔)."""
    _record(sn, {"t": now, "kind": kind, "sent": dict(sent), "result": result, "rules": list(rules or []),
                 "source": dict(source) if source else None,
                 "readings": {k: v for k, v in (readings or {}).items() if v is not None} or None})


def note_event(sn: str, event: str, text: Optional[str] = None, now: Optional[float] = None):
    """사건 한 건(켬 · 끔 · 사람 조작으로 꺼짐 · 일시 정지 · 재개 · 작물 바꿈 · 판정 시작 · 설정에서 꺼짐)."""
    _record(sn, {"t": now or time.time(), "kind": "event", "event": event, "text": text or EVENTS.get(event, event)})


def records(sn: str, limit: int = LOG_KEEP) -> List[dict]:
    """최신 먼저 limit 건."""
    with _records_lock:
        items = list(_records.get(sn) or ())
    items.reverse()
    return items[:max(0, int(limit))]


def bind(*, enabled: Callable, snapshot: Callable, send: Callable):
    """enabled() -> [(iid, sn, settings)], snapshot(sn) -> (values, status, values_at), send(iid, sn, body, extra) -> result."""
    _deps.update(enabled=enabled, snapshot=snapshot, send=send)


def state(sn: str) -> dict:
    return _states.setdefault(sn, new_state())


def reset(sn: str):
    _states.pop(sn, None)


def note_manual(sn: str, now: Optional[float] = None):
    """사람 조작: 자동 상태를 버린다(진행 중인 급수 펄스의 끄기도 사람에게 넘긴다)."""
    st = _states.get(sn)
    if st is not None:
        st["manual_at"] = now or time.time()
        st["pump_until"] = 0.0
    _states.pop(sn, None)


def view(sn: str) -> Optional[dict]:
    st = _states.get(sn)
    if st is None:
        return None
    v = {k: st[k] for k in ("phase", "rules", "alerts", "excursions", "events", "paused", "fails",
                            "last_eval", "last_action", "pump_count", "pump_last_at", "laya", "source", "stale_off_at")}
    now = time.time()
    v["heater"] = device_view(st["heater"], now) if st["heater"]["reported"] is not None else None   # 0.9.23
    if v["heater"] is not None:
        v["heater"].update(heater_view(st["heater"], now))   # 0.9.30 duty · sp · sp_mode · energy_s · d10
    v["humid"] = device_view(st["humid"], now) if st["humid"]["reported"] is not None else None
    v["desired"] = st.get("desired")      # 0.9.26 마지막 판정이 원한 출력(판단 안 했으면 None)
    v["readings"] = st.get("readings")    # 0.9.26 그 판정이 읽은 값(장치 보고값 포함)
    v["target"] = st.get("target")        # 0.9.27 목표값(작물표 target 또는 중간값) · 켠 항목 · 허용폭
    return v


def _lock(sn: str) -> asyncio.Lock:
    lk = _locks.get(sn)
    if lk is None:
        lk = _locks[sn] = asyncio.Lock()
    return lk


async def _send(iid: str, sn: str, st: dict, body: dict, res: dict, pump_start: bool, now: float):
    async with _lock(sn):
        extra = {"crop": res.get("crop"), "phase": res["phase"], "rules": res["rules"],
                 "readings": res["readings"], "ranges": res["ranges"],
                 "source": res.get("source"), "laya": res.get("laya")}
        try:
            result = await _deps["send"](iid, sn, body, extra)
        except Exception as e:   # noqa: BLE001  (HTTPException 503/409/504 포함)
            result = "error: %s" % (getattr(e, "detail", None) or str(e))[:100]
        stats["commands"] += 1
        st["last_sent"], st["last_sent_at"], st["last_result"] = dict(body), now, result
        st["last_action"] = {"t": now, "sent": dict(body), "result": result, "rules": list(res["rules"]),
                             "source": res.get("source")}
        record_command(sn, now, body, result, res["rules"], res.get("source"), res.get("readings"),
                       kind=res.get("kind", "command"))
        if result == "ok":
            st["fails"] = 0
            st["next_try_at"] = 0.0
            if pump_start:
                st["pump_last_at"] = now
                st["pump_count"] += 1
                st["pump_until"] = now + PUMP_PULSE_S
                st["pump_started_at"] = now
                asyncio.get_running_loop().create_task(_pulse_off(iid, sn, now))
        else:
            stats["failures"] += 1
            st["fails"] += 1
            st["next_try_at"] = now + RETRY_MIN_S
            if st["fails"] >= FAIL_PAUSE_AFTER:
                st["paused"] = "연속 %d회 실패(마지막: %s) — 자동 제어를 다시 켜면 재개" % (st["fails"], result)
                _log("[auto] %s 일시 정지: %s" % (sn, st["paused"]))
                note_event(sn, "pause", "일시 정지: " + st["paused"], now)


async def _pulse_off(iid: str, sn: str, started_at: float):
    """급수 펄스 끄기. 센서 보고가 끊겨도 보낸다(사용자 판정). 사람이 그 사이 조작했으면 사람에게 맡긴다."""
    await asyncio.sleep(PUMP_PULSE_S)
    for attempt in range(2):
        st = _states.get(sn)
        if st is None or st["pump_started_at"] != started_at or st["manual_at"] > started_at:
            return
        body = {"pump": False, "fan1": FAN_STEPS[st["fan_idx"] or 0], "led1": int(st["led"] or 0)}
        # 0.9.23: 히터 · 가습은 자동 제어가 원하는 값으로(빠지면 _send_control 이 마지막 보고값을 채워, 방금 보낸 끔을
        # 아직 보고가 따라오지 않은 사이에 되돌릴 수 있다)
        if st["heater"]["want"] is not None and st["heater"]["reported"] is not None:
            body["heater"] = _heater_out(st["heater"])     # 0.9.30: PWM 이면 원하는 duty
        if st["humid"]["want"] is not None and st["humid"]["reported"] is not None:
            body["humid"] = bool(st["humid"]["want"])
        res = {"phase": st.get("phase"), "rules": ["급수: 펄스 끝"], "readings": {}, "ranges": {}}
        async with _lock(sn):
            try:
                result = await _deps["send"](iid, sn, body, {"rules": res["rules"]})
            except Exception as e:   # noqa: BLE001
                result = "error: %s" % (getattr(e, "detail", None) or str(e))[:100]
        st["last_action"] = {"t": time.time(), "sent": body, "result": result, "rules": res["rules"]}
        record_command(sn, st["last_action"]["t"], body, result, res["rules"], {"pump": "rules"}, kind="pulse_off")
        if result == "ok":
            st["pump_until"] = 0.0
            return
        _log("[auto] %s 급수 끄기 실패(%s) — %s" % (sn, result, "재시도" if attempt == 0 else "펌웨어 30초 자동 정지에 맡김"))
        await asyncio.sleep(PUMP_PULSE_S)
    st = _states.get(sn)
    if st is not None:
        st["pump_until"] = 0.0


def _stale_off_body(st: dict, values: Optional[dict], now: float) -> dict:
    """보고가 끊겼을 때 보낼 끔 프레임. 켜져 있을 수 있는 장치(마지막 보고 · 자동 제어가 원한 값)만."""
    body = {}
    for key, name, on in (("heater", "heater", AUTO_HEATER), ("humid", "humid", AUTO_HUMID)):
        d = st[name]
        rep = _reported_on(values, key) if values else None
        if on and (rep or d["reported"] or d["want"]):
            body[key] = 0 if key == "heater" else False
            if key == "heater" and HEATER_PWM:
                _set_duty(d, 0, now)                   # 0.9.30: duty · 에너지 기록도 0 으로
            elif d["want"]:
                _switch(d, False, now)
            d["limit"] = "보고 끊김"
    return body


def _pwm_resend_hold(d: dict, want: int, readings: dict, now: float) -> bool:
    """보낸 duty 와 보고 값이 둘 다 > 0 인데 다르면(펌웨어가 duty 를 다르게 보고 — docs/19 F1) 같은 값을
    HEATER_PWM_STEP_SECONDS 안에 다시 보내지 않는다(15 초마다 재전송 · audit 기록이 쌓이지 않게)."""
    rep, sent = _num(readings.get("heater")), d.get("pwm_sent")
    return bool(want > 0 and rep is not None and rep > 0 and sent and sent[0] == want
                and now - sent[1] < HEATER_PWM_STEP_S)


def tick(now: Optional[float] = None) -> List[asyncio.Task]:
    """한 번 판정하고 필요한 명령을 작업으로 띄운다. 돌려주는 값 = 띄운 송신 작업(시험용)."""
    now = now or time.time()
    stats["ticks"] += 1
    stats["last_tick"] = now
    tasks = []
    enabled = {sn: (iid, s) for iid, sn, s in _deps["enabled"]()}
    for sn in list(_states):
        if sn not in enabled:
            _states.pop(sn, None)                     # 꺼진 큐브는 기억을 버린다(다시 켜면 처음부터)
            note_event(sn, "gone", now=now)           # 라우트가 끈 큐브는 기억이 이미 없어 여기 오지 않는다
    for sn, (iid, s) in enabled.items():
        if sn not in _states:                         # 서버 시작 · 켬 · 작물 바꿈 · 사람 조작 뒤 다시 켬 → 처음부터
            note_event(sn, "start", "판정 시작(작물 %s, %g초마다)" % (s.get("crop_id"), INTERVAL_S), now)
        st = state(sn)
        prof = crops.profile(s.get("crop_id"))
        if prof is None:
            st["alerts"] = ["작물이 없거나 작물표에 없음: %s" % s.get("crop_id")]
            continue
        if st["paused"]:
            continue
        values, status, values_at = _deps["snapshot"](sn)
        age = (now - values_at) if values_at else None
        try:
            lay, lay_why = laya.latest(sn, now)
        except Exception as e:   # noqa: BLE001  (읽기 실패는 규칙으로)
            lay, lay_why = None, "Laya 기록 읽기 실패: %s" % str(e)[:80]
        res = evaluate(prof, values, status, age, st, now, True, lay, lay_why)   # 급수는 자동 제어에 포함
        res["crop"] = prof["id"]
        st.update(last_eval=now, rules=res["rules"], alerts=res["alerts"], phase=res["phase"],
                  laya=res["laya"], source=res["source"],
                  desired=res["desired"], readings=res["readings"],     # 0.9.26 화면의 원하는 값 ↔ 보고값
                  target=res.get("target"))                              # 0.9.27 목표값 · 켠 항목
        stale = values is None or age is None or age > STALE_S
        if not stale:
            st["stale_off_at"] = None
        elif st["stale_off_at"] is None and not _lock(sn).locked():
            body = _stale_off_body(st, values, now)
            if body:                                   # 보고 끊김 → 히터 · 가습 끔 한 번(docs/13 §4-3, 펌프 펄스 끄기처럼 예외)
                st["stale_off_at"] = now
                off = {"phase": res["phase"], "rules": ["히터·가습: 보고가 %d초 넘게 없음 — 끔" % int(STALE_S)],
                       "readings": {}, "ranges": {}, "source": {k: "limit" for k in body}, "laya": res["laya"],
                       "crop": prof["id"], "kind": "stale_off"}
                tasks.append(asyncio.get_running_loop().create_task(_send(iid, sn, st, body, off, False, now)))
            continue
        if res["desired"] is None or _lock(sn).locked():
            continue
        body = diff(res["desired"], res["readings"])
        if not body:
            continue
        if now < st["next_try_at"]:
            continue
        if (st["last_result"] == "ok" and st["last_sent"] is not None and now - st["last_sent_at"] < APPLY_GRACE_S
                and all(st["last_sent"].get(k) == v for k, v in body.items())):
            continue                                   # 방금 보낸 값이 아직 텔레메트리에 안 나타남
        if HEATER_PWM and "heater" in body and _pwm_resend_hold(st["heater"], body["heater"], res["readings"], now):
            body.pop("heater")                         # 0.9.30: 보고 duty 가 달라도 같은 값은 칸 사이 간격마다 한 번만
            if not body:
                continue
        full = dict(res["desired"])                    # 펌프를 포함한 세 출력을 모두 직접 채운다(§6.3)
        if HEATER_PWM and "heater" in full:
            st["heater"]["pwm_sent"] = (full["heater"], now)
        tasks.append(asyncio.get_running_loop().create_task(_send(iid, sn, st, full, res, res["pump_start"], now)))
    return tasks


async def run():
    stats["running"] = True
    _log("[auto] 자동 제어 루프 시작: %.0f초마다, 작물 %d종" % (INTERVAL_S, crops.status()["crops"]))
    try:
        while True:
            await asyncio.sleep(INTERVAL_S)
            try:
                tick()
            except Exception as e:   # noqa: BLE001
                stats["last_error"] = str(e)[:200]
                _log("[auto] 판정 오류: %s" % str(e)[:160])
    except asyncio.CancelledError:
        stats["running"] = False
        return


def status():
    return {"interval_s": INTERVAL_S, "cubes": len(_states), **stats, "crops": crops.status(), "laya": laya.status(),
            "switches": laya_switches()}
