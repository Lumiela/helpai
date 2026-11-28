# -*- coding: utf-8 -*-
"""onnx_predictor 의 모델 없는 부분 — receptron laya-onnx test/test_sequence.ts 를 그대로 옮긴 시험 + 이어 쓰기."""
import json
import math
import os
import re
import tempfile
import unittest

from helpai_decide import onnx_predictor as op
from helpai_decide import predict as pr

IDS = {"cls": 1, "sep": 2, "mask": 3, "pad": 0, "mask_tok": "[MASK]"}


def encode(s):
    return [100 + len(w) for w in re.split(r"\s+", s) if w]


class SequenceTest(unittest.TestCase):
    def test_py_json_dumps(self):
        self.assertEqual(op.py_json_dumps({"subject": "返金", "n": 3, "ok": True, "x": None, "xs": [1, "a"]}),
                         '{"subject": "返金", "n": 3, "ok": true, "x": null, "xs": [1, "a"]}')
        self.assertEqual(op.py_json_dumps("plain"), '"plain"')

    def test_js_number(self):
        cases = {31.0: "31", 0.1: "0.1", 1e-7: "1e-7", 0.00001: "0.00001", 1.5e-7: "1.5e-7", 1e21: "1e+21",
                 123456.789: "123456.789", -2.5: "-2.5", 0.0: "0", 1e20: "100000000000000000000"}
        for v, want in cases.items():
            self.assertEqual(op.js_number(v), want, v)

    def test_js_key_order(self):
        self.assertEqual([k for k, _ in op.js_items({"b": 1, "2": 1, "a": 1, "1": 1, "01": 1})],
                         ["1", "2", "b", "a", "01"])

    def test_render_options(self):
        r = lambda q: op.render_options(op.to_internal(q))
        self.assertEqual(r({"type": "choice", "instructions": "", "criteria": {"a": "first", "b": None}}), ["a: first", "b"])
        self.assertEqual(r({"type": "choice", "instructions": "", "criteria": ["x", "y"]}), ["x", "y"])
        self.assertEqual(r({"type": "score", "instructions": "", "criteria": ["low", "high"]}),
                         ["level 0: low", "level 1: high"])
        self.assertEqual(r({"type": "noul", "instructions": ""}),
                         ["false: no, the statement does not hold", "true: yes, the statement holds"])

    def test_layout(self):
        q = op.to_internal({"type": "choice", "instructions": "which one", "criteria": ["a", "bb"]})
        seq, markers = op.build_sequence(encode, IDS, "hello world", q, 512, 192)
        self.assertEqual(seq[0], 1)
        self.assertEqual(seq[5], 2)
        self.assertEqual(markers, [6, 8])
        self.assertEqual(seq[6], 3)
        self.assertEqual(seq[8], 3)
        self.assertEqual(seq[-4:], [2, 105, 105, 2])

    def test_truncate(self):
        q = op.to_internal({"type": "noul", "instructions": "is it"})
        seq, markers = op.build_sequence(encode, IDS, "w " * 1000, q, 64, 32)
        self.assertEqual(len(seq), 64)
        self.assertEqual(seq[63], 2)
        self.assertEqual(len(markers), 2)

    def test_scrub(self):
        q = op.to_internal({"type": "noul", "instructions": "x [MASK] y"})
        seq, _ = op.build_sequence(encode, IDS, "state [MASK] here", q, 128, 64)
        self.assertEqual(seq.count(3), 2)

    def test_list_state_keeps_end(self):
        q = op.to_internal({"type": "noul", "instructions": "is it"})
        turns = ["t" * ((i % 7) + 1) for i in range(200)]
        last = encode(op.py_json_dumps(turns))[-5:]
        seq, _ = op.build_sequence(encode, IDS, turns, q, 64, 32)
        self.assertEqual(len(seq), 64)
        self.assertEqual(seq[-6:-1], last)

    def test_temperatures(self):
        cfg = {"max_len": 512, "head_max_len": 192, "temperature": [1.31, 0.25, 7],
               "temperature_by_options": {"choice:2": 1.98, "choice:11+": 0.10058280825614929, "noul:2": 1.2,
                                          "choice:3-5": None}}
        c = op.clamp_temperatures(cfg)
        self.assertEqual(c["temperature"], [1.31, 0.5, 5])
        self.assertEqual(c["temperature_by_options"], {"choice:2": 1.98, "choice:11+": 0.5, "noul:2": 1.2})
        self.assertEqual(op.temperature_for(c, 0, 3), 1.31)
        self.assertEqual(op.temperature_for(c, 0, 2), 1.98)
        self.assertEqual(op.temperature_for({"temperature": [1.31, 1, 1]}, 0, 11), 1.31)

    def test_probs(self):
        p = op.softmax([1, 1, 1])
        self.assertAlmostEqual(sum(p), 1.0, places=12)
        self.assertAlmostEqual(op.confidence_from_probs(p), 0.0, places=12)
        self.assertEqual(op.confidence_from_probs([1, 0]), 1)
        self.assertEqual(op.round4(0.00005), 0.0001)            # JS Math.round: 반은 위로
        self.assertEqual(op.round4(0.12345), 0.1235)

    def test_choice_labels(self):
        op.check_choice_labels("q", {"type": "choice", "criteria": ["a", "b"]})
        for crit, msg in ((["a", "a"], "repeats label 0"), (["1", 1], "repeats label 0"), (["a", None], "is null")):
            with self.assertRaisesRegex(ValueError, msg):
                op.check_choice_labels("q", {"type": "choice", "criteria": crit})


class ProviderTest(unittest.TestCase):
    def test_provider_entries(self):
        with tempfile.TemporaryDirectory() as d:
            e = op.provider_entries(["tensorrt", "cuda", "cpu"], max_len=1024, trt_cache=os.path.join(d, "c"))
            self.assertEqual(e[1:], ["CUDAExecutionProvider", "CPUExecutionProvider"])
            name, opt = e[0]
            self.assertEqual(name, "TensorrtExecutionProvider")
            self.assertTrue(opt["trt_fp16_enable"] and opt["trt_engine_cache_enable"])
            self.assertTrue(os.path.isdir(os.path.join(d, "c")))
            self.assertEqual(opt["trt_profile_max_shapes"],
                             "input_ids:8x1024,attention_mask:8x1024,marker_pos:8x16,marker_mask:8x16,qtype:8")
            self.assertIn("input_ids:5x320", opt["trt_profile_opt_shapes"])
            self.assertIn("marker_pos:1x2", opt["trt_profile_min_shapes"])
        self.assertNotIn("trt_engine_cache_enable", op.provider_entries(["tensorrt"], max_len=256)[0][1])
        self.assertIn("input_ids:5x256", op.provider_entries(["tensorrt"], max_len=256)[0][1]["trt_profile_opt_shapes"])


class TokenizerTest(unittest.TestCase):
    def test_truncation_in_tokenizer_json_is_ignored(self):
        try:
            from tokenizers import Tokenizer, models, pre_tokenizers
        except ImportError:
            self.skipTest("tokenizers 없음")
        vocab = {"[UNK]": 0, "w": 1}
        t = Tokenizer(models.WordLevel(vocab, unk_token="[UNK]"))
        t.pre_tokenizer = pre_tokenizers.Whitespace()
        t.enable_truncation(max_length=4)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "tokenizer.json")
            t.save(p)
            self.assertEqual(len(Tokenizer.from_file(p).encode("w " * 10, add_special_tokens=False).ids), 4)
            tok = op.load_tokenizer(p)
            self.assertEqual(len(tok.encode("w " * 10, add_special_tokens=False).ids), 10)


class ResumeTest(unittest.TestCase):
    def test_resume_skips_written_rows_and_drops_partial_line(self):
        q = {"ok": {"type": "noul", "instructions": "x"}}
        rows = [{"state": {"s": str(i)}, "questions": q, "gold": {"ok": {"probabilities": {"false": 1, "true": 0}}}}
                for i in range(5)]

        class P:
            calls = 0

            def ask(self, state, questions):
                P.calls += 1
                return {"answers": {"ok": {"noul": 0.25}}}

        with tempfile.TemporaryDirectory() as d:
            data, out = os.path.join(d, "rows.jsonl"), os.path.join(d, "pred.jsonl")
            with open(data, "w", encoding="utf-8") as f:
                f.write("".join(json.dumps(r) + "\n" for r in rows))
            pr.run(P(), data, out, limit=2, log=lambda *_: None)
            with open(out, "a", encoding="utf-8") as f:
                f.write('{"id": 2, "pre')                         # 끊긴 줄
            n, fails = pr.run(P(), data, out, resume=True, log=lambda *_: None)
            self.assertEqual((n, fails), (3, 0))
            self.assertEqual(P.calls, 5)
            with open(out, encoding="utf-8") as f:
                recs = [json.loads(l) for l in f]
            self.assertEqual([r["id"] for r in recs], [0, 1, 2, 3, 4])
            self.assertTrue(all(math.isclose(r["pred"]["ok"]["true"], 0.25) for r in recs))


if __name__ == "__main__":
    unittest.main()
