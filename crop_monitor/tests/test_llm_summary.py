"""LLM 요약 노드 단위 테스트 (네트워크 · 키 없이). unittest 로도, pytest 로도 돈다."""

import importlib
import os
import unittest
from unittest import mock

from crop_monitor.gemini import GeminiError

# nodes/__init__.py 가 같은 이름의 함수(llm_summary)를 내보내므로 모듈은 이렇게 가져온다
ls = importlib.import_module("crop_monitor.nodes.llm_summary")

SENSOR = {
    "schema": "smartcube-report/v1",
    "crop": {"id": "mini_rose", "name": "미니장미"},
    "period": {"start": "2026-11-29T02:00+09:00", "end": "2026-11-30T02:00+09:00", "hours": 24},
    "environment": {
        "temperature": {"unit": "°C", "avg": 27.1, "min": 21.8, "max": 31.9, "in_range_pct": 62, "peak_window": "14:00-17:00"},
        "humidity": {"unit": "%", "avg": 58.2, "min": 38.0, "max": 71.5, "in_range_pct": 92},
        "soil_moisture": {"unit": "%", "avg": 41.0, "min": 22.0, "max": 58.0, "in_range_pct": 71},
        "lux_day": None,
    },
    "control": {"led_on_hours": 16, "pump_runs": 2, "pump_seconds_total": 60, "auto_mode": False},
    "findings": ["온도가 전체의 38% 구간에서 허용 범위를 벗어남"],
}

CROP_DATA = {
    "crop_name": "미니장미",
    "status": "warning",
    "cells": [
        {"cell": "B2", "present": True, "status": "warning", "growth_stage_label": "2단계",
         "height": {"height_cm": 21.4}, "leaves": {"counts": {"healthy": 9, "black_spot": 1},
                                                   "anomalies": [{"label": "검은 반점", "camera": "CL", "id": 3}]}},
        {"cell": "B3", "present": True, "status": "ok", "growth_stage_label": "2단계",
         "height": {"height_cm": 20.2}, "leaves": {"counts": {"healthy": 9}, "anomalies": []}},
        {"cell": "C1", "present": False},
    ],
}

GOOD = {
    "headline": "어제는 오후에 조금 덥고, 흙이 빨리 말랐어요",
    "summary": "큐브 안 온도는 평균 27.1°C였고, 오후 2~5시에 최고 31.9°C까지 올라갔어요. 흙은 22%까지 말랐어요.",
    "good": ["조명이 16시간 켜졌어요", "습도는 괜찮았어요"],
    "watch": [{"text": "오후에 더웠어요", "evidence": "범위 안 시간 62%"},
              {"text": "B2 칸 잎에 검은 반점처럼 보이는 곳이 있어요", "evidence": "사진 분석, 확실하지 않아요"}],
    "todo": ["오후에는 환기를 강으로 켜 주세요"],
    "compare": "",
    "speech": "어제는 오후에 조금 더웠어요. 오늘은 환기를 켜 주세요.",
}


class FakeClient:
    """generate_json 이 차례대로 answers 를 돌려준다(예외면 던진다)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def generate_json(self, model, system, parts, schema, thinking=None, max_tokens=0):
        self.calls.append({"model": model, "parts": parts})
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a, {"input_tokens": 100, "output_tokens": 50}


class BuildInputTest(unittest.TestCase):
    def test_sensor_and_vision(self):
        f = ls.build_input(SENSOR, CROP_DATA, {"headline": "그제는 좋았어요"})
        self.assertEqual(f["crop"], {"name": "미니장미"})
        self.assertNotIn("lux_day", f["environment"])              # 값이 없는 항목은 뺀다
        self.assertEqual(f["vision"]["plants"], 2)                  # 빈 칸 제외
        self.assertEqual(f["vision"]["growth_stages"], {"2단계": 2})
        self.assertEqual(f["vision"]["height_cm"], {"avg": 20.8, "max": 21.4})
        self.assertEqual(f["vision"]["leaves"]["suspect"], [{"cell": "B2", "label": "검은 반점"}])
        self.assertEqual(f["yesterday"], {"headline": "그제는 좋았어요"})

    def test_empty_when_nothing(self):
        self.assertEqual(ls.build_input(None, None), {})
        self.assertEqual(ls.build_input({"crop": {"name": "x"}}, None), {})


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.facts = ls.build_input(SENSOR, CROP_DATA)

    def test_good_answer_passes(self):
        # 14:00-17:00 → "오후 2~5시", 21.4/20.2 → 평균 20.8 은 입력에 있음
        self.assertEqual(ls.check_narrative(GOOD, self.facts), [])

    def test_invented_number_fails(self):
        bad = dict(GOOD, summary="온도는 평균 35.5°C였어요.")
        problems = ls.check_narrative(bad, self.facts)
        self.assertTrue(any("35.5" in p for p in problems), problems)

    def test_banned_and_empty(self):
        bad = dict(GOOD, headline="", todo=["반드시 병이에요"])
        problems = ls.check_narrative(bad, self.facts)
        self.assertTrue(any("headline" in p for p in problems))
        self.assertTrue(any("단정" in p for p in problems))
        self.assertEqual(ls.check_narrative("글자", self.facts), ["답이 JSON 객체가 아님"])


class SummarizeTest(unittest.TestCase):
    def setUp(self):
        self.facts = ls.build_input(SENSOR, CROP_DATA)

    def test_llm_answer_used(self):
        client = FakeClient(GOOD)
        n, meta = ls.summarize(self.facts, client, model="m")
        self.assertEqual(n["source"], "llm")
        self.assertEqual(n["headline"], GOOD["headline"])
        self.assertEqual(meta["attempts"], 1)
        self.assertIn("27.1", client.calls[0]["parts"][0]["text"])  # 사실 JSON 이 들어감

    def test_retry_then_ok(self):
        client = FakeClient(dict(GOOD, summary="평균 99°C"), GOOD)
        n, meta = ls.summarize(self.facts, client, model="m")
        self.assertEqual(n["source"], "llm")
        self.assertEqual(meta["attempts"], 2)
        self.assertIn("고칠 점", client.calls[1]["parts"][0]["text"])

    def test_falls_back_to_rule(self):
        client = FakeClient(dict(GOOD, summary="평균 99°C"), dict(GOOD, summary="평균 88°C"))
        n, meta = ls.summarize(self.facts, client, model="m")
        self.assertEqual(n["source"], "rule")
        self.assertTrue(meta["problems"])

    def test_gemini_error_falls_back(self):
        n, meta = ls.summarize(self.facts, FakeClient(GeminiError("시간 초과")), model="m")
        self.assertEqual(n["source"], "rule")
        self.assertTrue(any("Gemini 실패" in p for p in meta["problems"]))

    def test_no_client_rule(self):
        n, _ = ls.summarize(self.facts, None)
        self.assertEqual(n["source"], "rule")
        self.assertTrue(n["headline"] and n["summary"] and n["speech"])
        self.assertNotIn("°C", n["speech"])
        self.assertEqual(ls.check_narrative(n, self.facts), [])     # 규칙 문장도 검사를 통과

    def test_nothing_to_say(self):
        self.assertEqual(ls.summarize({}, FakeClient(GOOD)), (None, {"model": None, "attempts": 0, "problems": [], "usage": None}))


class NodeTest(unittest.TestCase):
    def test_off_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LLM_REPORT", None)
            with mock.patch.object(ls, "summarize") as s:
                out = ls.llm_summary({"sensor_report": SENSOR, "crop_data": CROP_DATA})
        self.assertEqual(out, {"narrative": None})
        s.assert_not_called()                                         # 꺼져 있으면 LLM · 키를 건드리지 않음

    def test_node_without_key_uses_rule(self):
        with mock.patch.dict(os.environ, {"LLM_REPORT": "on"}), mock.patch.object(ls.keys, "read_key", return_value=None):
            out = ls.llm_summary({"sensor_report": SENSOR, "crop_data": CROP_DATA})
        self.assertEqual(out["narrative"]["source"], "rule")
        self.assertTrue(out["warnings"])

    def test_node_with_nothing(self):
        with mock.patch.dict(os.environ, {"LLM_REPORT": "on"}):
            self.assertEqual(ls.llm_summary({}), {"narrative": None})


if __name__ == "__main__":
    unittest.main()
