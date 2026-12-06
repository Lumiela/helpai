# -*- coding: utf-8 -*-
# 0.9.27: 목표 추종 스위치는 운영 기본이 켬. 기존 시험은 0.9.26 동작(범위 끝 규칙)을 확인하므로 모두 0 으로 시작한다
# (어느 시험 모듈이 app 을 먼저 import 해도 같게 — 패키지 import 가 가장 먼저). 목표 추종 시험은 시험마다 켠다.
import os

for _k in ("AUTO_TARGET_LUX", "AUTO_TARGET_HUMID", "AUTO_TARGET_TEMP"):
    os.environ.setdefault(_k, "0")
