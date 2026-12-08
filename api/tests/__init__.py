# -*- coding: utf-8 -*-
# 0.9.27: 목표 추종 스위치는 운영 기본이 켬. 기존 시험은 0.9.26 동작(범위 끝 규칙)을 확인하므로 모두 0 으로 시작한다
# (어느 시험 모듈이 app 을 먼저 import 해도 같게 — 패키지 import 가 가장 먼저). 목표 추종 시험은 시험마다 켠다.
import os

for _k in ("AUTO_TARGET_LUX", "AUTO_TARGET_HUMID", "AUTO_TARGET_TEMP"):
    os.environ.setdefault(_k, "0")
# 0.9.30: 히터 PWM 은 기본 0. 기존 히터 시험은 0.9.29 동작(켬 100 · 끔 0)을 확인하므로 운영 환경 변수가 1 이어도 0 으로 시작한다
# (PWM 시험 tests/test_autoctl_pwm.py 는 모듈 상수를 시험마다 켠다).
os.environ["HEATER_PWM"] = "0"
# 0.9.33: r6 판단 동기화 스위치도 운영 기본(꺼짐)으로 시작한다(tests/test_autoctl_laya_sync.py 가 시험마다 켬)
for _k in ("LAYA_IN_RANGE", "LAYA_SUSPECT_SCOPE", "HEATER_SPOT_CAP", "LAYA_HEATER", "LAYA_HUMID"):
    os.environ[_k] = "0"
# 0.9.34: 밤 보정(LED 열 빠짐)은 운영 기본 켬. 기존 시험은 0.9.33 동작을 확인하므로 꺼서 시작한다
os.environ["AUTO_NIGHT_COMP"] = "0"
