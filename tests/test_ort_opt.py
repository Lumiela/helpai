# -*- coding: utf-8 -*-
"""그래프 최적화 단계 이름 (LAYA_ORT_OPT, docs/08) — onnxruntime 없이 돈다."""
import unittest

from helpai_decide.onnx_predictor import OPT_LEVELS, opt_level_name, ort_opt_level


class FakeLevel:
    ORT_DISABLE_ALL, ORT_ENABLE_BASIC, ORT_ENABLE_EXTENDED, ORT_ENABLE_ALL = 0, 1, 2, 99


class FakeOrt:
    GraphOptimizationLevel = FakeLevel


class OptLevelTest(unittest.TestCase):
    def test_default_is_all(self):
        self.assertEqual(opt_level_name(None, env={}), "all")
        self.assertEqual(opt_level_name(None, env={"LAYA_ORT_OPT": ""}), "all")

    def test_env_and_value(self):
        self.assertEqual(opt_level_name(None, env={"LAYA_ORT_OPT": " Off "}), "off")
        self.assertEqual(opt_level_name("extended", env={"LAYA_ORT_OPT": "off"}), "extended")   # 인자가 이긴다

    def test_bad_value(self):
        with self.assertRaises(ValueError):
            opt_level_name("fast", env={})

    def test_mapping(self):
        self.assertEqual([ort_opt_level(FakeOrt, n) for n in OPT_LEVELS], [0, 1, 2, 99])


if __name__ == "__main__":
    unittest.main()
