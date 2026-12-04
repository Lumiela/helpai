# -*- coding: utf-8 -*-
"""
실데이터 반사실 보강 시험 (r4b, docs/11 C7 · reports/2026-12-03_r4 §5).

r4 는 학습 실데이터 3,328 행 중 급수 true 가 2 행뿐이라 '실데이터처럼 생긴 상태 = 급수 안 함' 지름길을 배웠다.
train 의 실데이터 일부를 '토양 · 급수 상태만 바꾼 사본'으로 바꾸고(행 수 그대로), 정답은 교사가 다시 붙인다.
"""
import dataclasses
import json
import random
import unittest
from collections import Counter
from datetime import datetime

from helpai_decide import dataset, labeler, synth
from helpai_decide.features import Snapshot
from helpai_decide.profile import load_profile
from helpai_decide.questions import load_questions
from tests.test_pipeline import ZONE, TmpDir, write_csv

P = load_profile()          # 장미: 토양 70 ~ 80
Q = load_questions()
SOIL_KEYS = set(synth.CF_SOIL_KEYS)


def real_like():
    """12-03 02:21 실데이터 모양 (r4 가 틀린 항목)."""
    return Snapshot(local_time=datetime(2026, 12, 3, 2, 21), temperature=22.5, humidity=63.1, lux=7049.0,
                    soil_moisture=75.0, soil_calibrated=True, soil_sensor_ok=True, led_pct=100, fan_pct=0,
                    pump_on=False, irrigations_today=0, temp_trend_30m=0.0, humidity_trend_30m=0.0,
                    temp_flat_30m=False, max_data_age_s=0.0)


class CounterfactualSnapshot(unittest.TestCase):
    def test_only_soil_and_irrigation_change(self):
        s = real_like()
        for seed in range(50):
            c = synth.counterfactual_soil(s, P, random.Random(seed))
            for f in dataclasses.fields(Snapshot):
                if f.name not in SOIL_KEYS:
                    self.assertEqual(getattr(c, f.name), getattr(s, f.name), f.name)

    def test_deterministic(self):
        s = real_like()
        self.assertEqual(synth.counterfactual_soil(s, P, random.Random(7)),
                         synth.counterfactual_soil(s, P, random.Random(7)))

    def test_covers_soil_bands_and_teacher_true(self):
        s = real_like()
        lo, hi = P["soil_moisture"]["min"], P["soil_moisture"]["max"]
        band, irr = Counter(), Counter()
        for seed in range(2000):
            c = synth.counterfactual_soil(s, P, random.Random(seed))
            m = c.soil_moisture
            self.assertTrue(5.0 <= m <= 95.0)
            band["below" if m < lo else ("above" if m > hi else "within")] += 1
            g = labeler.label(c, P, Q)["irrigate_now"]["probabilities"]
            irr[max(g, key=g.get)] += 1
        self.assertEqual(set(band), {"below", "within", "above"})
        self.assertGreater(band["below"], band["within"])
        frac = irr["true"] / 2000.0
        self.assertTrue(0.25 <= frac <= 0.55, frac)          # 실데이터 train 전체로는 반쯤 → 합성(약 22 %)과 비슷

    def test_wait_and_pulses_vary(self):
        s = real_like()
        cs = [synth.counterfactual_soil(s, P, random.Random(i)) for i in range(500)]
        self.assertEqual({c.irrigations_today for c in cs}, set(range(synth.PUMP_MAX_PER_DAY + 1)))
        waits = [c.minutes_since_irrigation for c in cs if c.irrigations_today > 0]
        self.assertTrue(any(w < synth.PUMP_WAIT_MIN for w in waits) and any(w > synth.PUMP_WAIT_MIN for w in waits))
        self.assertTrue(all(c.minutes_since_irrigation is None for c in cs if c.irrigations_today == 0))

    def test_uncalibrated_real_row_gets_calibrated_copies(self):
        # 11-26 · 27 실데이터는 토양 센서 보정 안 됨 → 급수 늘 false. 사본에서 보정됨도 보여 줘야 지름길이 끊긴다
        s = dataclasses.replace(real_like(), soil_calibrated=False)
        cs = [synth.counterfactual_soil(s, P, random.Random(i)) for i in range(400)]
        cal = sum(1 for c in cs if c.soil_calibrated is True) / 400.0
        self.assertTrue(0.6 <= cal <= 0.9, cal)
        self.assertTrue(any(labeler.label(c, P, Q)["irrigate_now"]["probabilities"]["true"] > 0.5 for c in cs))
        self.assertTrue(all(c.soil_calibrated is True for c in
                            (synth.counterfactual_soil(real_like(), P, random.Random(i)) for i in range(50))))

    def test_unusable_soil_is_not_augmented(self):
        self.assertIsNone(synth.counterfactual_soil(dataclasses.replace(real_like(), soil_sensor_ok=False,
                                                                        soil_moisture=None), P, random.Random(1)))
        self.assertIsNone(synth.counterfactual_soil(dataclasses.replace(real_like(), soil_moisture=None),
                                                    P, random.Random(1)))


class DatasetCounterfactual(TmpDir):
    def build(self, cf):
        csvp = self.tmp / "r.csv"
        write_csv(csvp, minutes=60 * 24 * 5)                  # 5 일 → 날짜 나누기
        rc = {"enabled": True, "zone": ZONE, "csv": [str(csvp)], "subsample_min": 30}
        if cf:
            rc["counterfactual"] = cf
        out = self.tmp / ("ds_cf" if cf else "ds")
        info = dataset.build({"val_frac": 0.2, "test_frac": 0.2, "replay": rc}, P, Q, out, log=lambda *_: None)
        meta = {sp: list(dataset.read_rows(out / ("%s.meta.jsonl" % sp))) for sp in dataset.SPLITS}
        rows = {sp: list(dataset.read_rows(out / ("%s.jsonl" % sp))) for sp in dataset.SPLITS}
        return info, meta, rows

    def test_train_only_same_row_count(self):
        _, m0, _ = self.build(None)
        info, m1, rows = self.build({"frac": 0.5, "seed": 3})
        for sp in dataset.SPLITS:
            self.assertEqual(len(m1[sp]), len(m0[sp]), sp)       # 행 수 그대로 (바꿔 넣기)
        sc = Counter(m["scenario"] for m in m1["train"])
        self.assertTrue(0.3 < sc["real_cf"] / float(len(m1["train"])) < 0.7, sc)
        for sp in ("val", "test"):
            self.assertEqual({m["scenario"] for m in m1[sp]}, {"real"})    # 평가 쪽은 실제 그대로
        self.assertEqual(info["stats"]["replay_counterfactual"], sc["real_cf"])

    def test_labels_follow_teacher_and_meta_snapshot(self):
        _, meta, rows = self.build({"frac": 0.5, "seed": 3})
        for m, r in zip(meta["train"], rows["train"]):
            if m["scenario"] != "real_cf":
                continue
            s = Snapshot.from_dict(m["snapshot"])
            self.assertEqual(r["gold"], json.loads(json.dumps(labeler.label(s, P, Q))))
            self.assertTrue(m["id"].startswith("replay-cf-"))
            self.assertEqual(m["cf_of"], m["utc"])

    def test_deterministic_build(self):
        _, a, _ = self.build({"frac": 0.5, "seed": 3})
        _, b, _ = self.build({"frac": 0.5, "seed": 3})
        self.assertEqual([m["id"] for m in a["train"]], [m["id"] for m in b["train"]])


if __name__ == "__main__":
    unittest.main()
