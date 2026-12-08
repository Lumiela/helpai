"""카메라 점검 '이미지 처리' (2026-12-04, api 0.9.20, app/croplab.py).

실행 서비스는 가짜 post 로 바꾸고, 사진 · 결과 폴더는 임시 폴더에 만든다.
  - 동시 촬영 쌍: request_id(<쌍>a|b) 로 묶고 두 카메라가 다 있을 때만, 최신순
  - 시작: 쌍이 없으면 404 · 키가 없으면 503 · 실행 중이면 409 · 받으면 작업 번호
  - 상태: running · error(기록 끝부분) · done(칸별 표 · 그림 이름) / 그림 파일 · 이름 검사
  - 창구: 소유자만 시작, 다른 인스턴스는 403
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

for k, v in {"AUTH_MODE": "required", "SUPABASE_JWT_SECRET": "test-secret-for-unit-tests-32bytes!!",
             "SUPABASE_ISSUER": "https://test.supabase.co/auth/v1", "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": "",
             "SUPABASE_JWKS_URL": "", "INSTANCES_STATIC": "jetson-01:CUBE001;jetson-02:CUBE002", "BROKER_ADMIN": "0",
             "OPERATOR_MASTER_KEY": "test-master-key", "OPERATOR_GRANT_MINUTES": "1", "WRITER_ENABLED": "0",
             "INFLUX_TOKEN": "", "INFLUX_READ_TOKEN": "", "SNAPSHOT_TIMEOUT": "0.3", "SNAPSHOT_TIMES": "09:00,21:00",
             "BROKER_PUBLIC_HOST": "broker.example"}.items():
    os.environ.setdefault(k, v)
if "SNAPSHOT_DIR" not in os.environ:
    os.environ["SNAPSHOT_DIR"] = tempfile.mkdtemp(prefix="smartcube-snap-")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from datetime import datetime  # noqa: E402

from app import autoctl, camera, croplab, main, registry  # noqa: E402
from app import report_material as rm  # noqa: E402

SECRET = os.environ["SUPABASE_JWT_SECRET"]
ISS = os.environ["SUPABASE_ISSUER"]


def bearer(sub, instances):
    now = int(time.time())
    t = jwt.encode({"sub": sub, "email": "u@x.com", "aud": "authenticated", "iss": ISS, "iat": now, "exp": now + 3600,
                    "app_metadata": {"instances": list(instances), "operator": False}}, SECRET, algorithm="HS256")
    return {"Authorization": "Bearer " + t}


def put_snap(root, cam, day, hhmmss, rid, trigger="pair", jpg=True):
    d = os.path.join(root, "jetson-01", "CUBE001", cam, day)
    os.makedirs(d, exist_ok=True)
    base = os.path.join(d, "%s_%s" % (hhmmss, trigger))
    if jpg:
        with open(base + ".jpg", "wb") as f:
            f.write(b"\xff\xd8jpg")
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump({"request_id": rid, "taken_at": "%sT%s:%s:%s+09:00" % (day, hhmmss[:2], hhmmss[2:4], hhmmss[4:])}, f)


class Base(unittest.TestCase):
    def setUp(self):
        registry.set_static(os.environ["INSTANCES_STATIC"])
        self.snap = tempfile.mkdtemp(prefix="croplab-snap-")
        self.lab = tempfile.mkdtemp(prefix="croplab-lab-")
        self.addCleanup(shutil.rmtree, self.snap, True)
        self.addCleanup(shutil.rmtree, self.lab, True)
        for mod, attr, val in ((camera, "SNAPSHOT_DIR", self.snap), (croplab, "LAB_DIR", self.lab)):
            old = getattr(mod, attr)
            setattr(mod, attr, val)
            self.addCleanup(setattr, mod, attr, old)
        put_snap(self.snap, "CUBE001-C1", "2026-12-03", "173755", "aaa111a")
        put_snap(self.snap, "CUBE001-C2", "2026-12-03", "173755", "aaa111b")
        put_snap(self.snap, "CUBE001-C1", "2026-12-04", "093116", "bbb222a")
        put_snap(self.snap, "CUBE001-C2", "2026-12-04", "093117", "bbb222b")
        put_snap(self.snap, "CUBE001-C1", "2026-12-04", "100000", "ccc333a")            # 짝 없음
        put_snap(self.snap, "CUBE001-C1", "2026-12-04", "090000", "", trigger="periodic")
        put_snap(self.snap, "CUBE001-C2", "2026-12-04", "110000", "ddd444b", jpg=False)   # 사진 없음

    def key(self):
        with open(os.path.join(self.lab, ".key"), "w") as f:
            f.write("k" * 48 + "\n")

    def done_job(self, job="lab-20261204-141500-abcdef"):
        d = os.path.join(self.lab, "jetson-01", "CUBE001", job)
        rd = os.path.join(d, "out", "20261204_141501")
        os.makedirs(os.path.join(rd, "growth", "20261204T141530"))
        os.makedirs(os.path.join(rd, "disease"))
        for p in ("growth/20261204T141530/vis_CL.jpg", "growth/20261204T141530/vis_CR.jpg", "disease/CL_vis.jpg"):
            with open(os.path.join(rd, p), "wb") as f:
                f.write(b"\xff\xd8")
        cells = [{"cell": "R1C1", "present": False, "status": "empty"},
                 {"cell": "R1C2", "present": True, "status": "warning", "growth_stage_label": "3단계 (반쯤 핌)",
                  "leaves": {"counts": {"FRESH": 10, "ANOMALY": 1, "UNKNOWN": 2},
                             "anomalies": [{"camera": "CL", "id": 3, "state": "ANOMALY", "type": "black_spot",
                                            "label": "흑점병"}]}, "height": None},
                 {"cell": "R1C3", "present": True, "status": "ok", "growth_stage_label": "1단계 (닫힌 봉오리)"}]
        with open(os.path.join(rd, "crop_data.json"), "w", encoding="utf-8") as f:
            json.dump({"status": "warning", "elapsed_s": 120.5, "modules": {"growth": True, "disease": True, "height": False},
                       "cells": cells, "warnings": ["[높이] 꺼짐"]}, f, ensure_ascii=False)
        with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
            json.dump({"state": "done", "started": 1.0, "finished": 2.0, "pair": "2026-12-04/bbb222", "gemini": False,
                       "serials": {"CL": "CUBE001-C1", "CR": "CUBE001-C2"}, "result": "out/20261204_141501"}, f)
        return job


class PairTests(Base):
    def test_pairs_grouped_newest_first(self):
        pairs = croplab.list_pairs("jetson-01", "CUBE001")
        self.assertEqual([p["pair_id"] for p in pairs], ["bbb222", "aaa111"])
        p = pairs[0]
        self.assertEqual(p["date"], "2026-12-04")
        self.assertEqual(sorted(p["cameras"]), ["CUBE001-C1", "CUBE001-C2"])
        self.assertEqual(p["cameras"]["CUBE001-C2"]["file"], "093117_pair.jpg")
        self.assertEqual(p["taken_at"], "2026-12-04T09:31:16+09:00")
        self.assertEqual(croplab.list_pairs("jetson-01", "CUBE001", limit=1)[0]["pair_id"], "bbb222")
        self.assertEqual(croplab.list_pairs("jetson-01", "CUBE009"), [])
        self.assertIsNotNone(croplab.find_pair("jetson-01", "CUBE001", "2026-12-03", "aaa111"))
        self.assertIsNone(croplab.find_pair("jetson-01", "CUBE001", "2026-12-04", "ccc333"))


class StartTests(Base):
    def test_start_sends_job(self):
        self.key()
        sent = {}

        def post(url, body, headers):
            sent.update(url=url, body=body, headers=headers)
            return 202, {"ok": True}

        r = croplab.start("jetson-01", "CUBE001", "2026-12-04", "bbb222", True, post=post)
        self.assertRegex(r["job"], croplab.JOB_RE.pattern)
        self.assertEqual(r["state"], "running")
        self.assertTrue(sent["url"].endswith("/lab/run"))
        self.assertEqual(sent["headers"], {"X-Lab-Key": "k" * 48})
        self.assertEqual({k: sent["body"][k] for k in ("iid", "cube", "date", "pair_id", "gemini")},
                         {"iid": "jetson-01", "cube": "CUBE001", "date": "2026-12-04", "pair_id": "bbb222", "gemini": True})

    def test_start_errors(self):
        ok = lambda *a: (202, {"ok": True})  # noqa: E731
        with self.assertRaises(croplab.LabError) as c:
            croplab.start("jetson-01", "CUBE001", "2026-12-04", "bbb222", False, post=ok)
        self.assertEqual(c.exception.code, 503)                                   # 키 없음 = 설치 전
        self.key()
        for args, code in ((("2026-12-04", "zzz999"), 404), (("2026-12-04", "ccc333"), 404), (("12-04", "bbb222"), 400),
                           (("2026-12-04", "../x"), 400)):
            with self.subTest(args=args):
                with self.assertRaises(croplab.LabError) as c:
                    croplab.start("jetson-01", "CUBE001", args[0], args[1], False, post=ok)
                self.assertEqual(c.exception.code, code)
        with self.assertRaises(croplab.LabError) as c:
            croplab.start("jetson-01", "CUBE001", "2026-12-04", "bbb222", False,
                          post=lambda *a: (409, {"ok": False, "error": "다른 이미지 처리가 진행 중"}))
        self.assertEqual((c.exception.code, str(c.exception)), (409, "다른 이미지 처리가 진행 중"))


class StatusTests(Base):
    def test_done_has_cells_and_images(self):
        job = self.done_job()
        st = croplab.status("jetson-01", "CUBE001", job)
        self.assertEqual(st["state"], "done")
        self.assertEqual(st["serials"], {"CL": "CUBE001-C1", "CR": "CUBE001-C2"})
        r = st["result"]
        self.assertEqual((r["status"], r["status_label"]), ("warning", "주의"))
        self.assertEqual(r["images"], ["growth_CL", "growth_CR", "disease_CL"])
        self.assertEqual(r["cells"][1], {"cell": "R1C2", "present": True, "status": "warning", "status_label": "주의",
                                         "stage": "3단계 (반쯤 핌)", "leaves": {"FRESH": 10, "ANOMALY": 1, "UNKNOWN": 2},
                                         "height_cm": None})
        self.assertEqual(r["cells"][0]["status_label"], "빈 칸")
        self.assertEqual(r["cells"][2]["status_label"], "정상")                   # 파이프라인의 정상 = "ok"
        self.assertTrue(croplab.image_file("jetson-01", "CUBE001", job, "growth_CR").endswith("vis_CR.jpg"))
        for name in ("disease_CR", "report", "../status.json"):
            with self.subTest(name=name):
                with self.assertRaises(croplab.LabError):
                    croplab.image_file("jetson-01", "CUBE001", job, name)

    def test_running_error_and_bad_job(self):
        d = os.path.join(self.lab, "jetson-01", "CUBE001", "lab-20261204-141600-123456")
        os.makedirs(d)
        self.assertEqual(croplab.status("jetson-01", "CUBE001", "lab-20261204-141600-123456")["state"], "running")
        with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
            json.dump({"state": "error", "error": "종료 코드 1", "log_tail": "…찾지 못했습니다"}, f)
        st = croplab.status("jetson-01", "CUBE001", "lab-20261204-141600-123456")
        self.assertEqual((st["state"], st["error"], st["log_tail"]), ("error", "종료 코드 1", "…찾지 못했습니다"))
        self.assertNotIn("result", st)
        for job, code in (("../../etc", 400), ("lab-20261204-141700-000000", 404)):
            with self.subTest(job=job):
                with self.assertRaises(croplab.LabError) as c:
                    croplab.status("jetson-01", "CUBE001", job)
                self.assertEqual(c.exception.code, code)


class DailyTests(Base):
    """0.9.21 — 정기 촬영은 동시 촬영(카메라 두 대 큐브), 매일 21:10 에 21시 쌍으로 자동 실행, 리포트에는 그 결과만 [작물 분석]."""

    def setUp(self):
        super().setUp()
        put_snap(self.snap, "CUBE001-C1", "2026-12-04", "210003", "p21aaaa")      # 21시 정기(동시) 촬영 쌍
        put_snap(self.snap, "CUBE001-C2", "2026-12-04", "210004", "p21aaab")
        for attr, val in (("DAILY_AT", "21:10"), ("DAILY_PHOTO", "21:00"), ("DAILY_UNTIL", "23:30"), ("DAILY_GEMINI", True)):
            old = getattr(croplab, attr)
            setattr(croplab, attr, val)
            self.addCleanup(setattr, croplab, attr, old)
        old = dict(croplab.stats["daily"])
        croplab.stats["daily"].clear()
        self.addCleanup(lambda: (croplab.stats["daily"].clear(), croplab.stats["daily"].update(old)))
        self.sent = []

    def post(self, code=202):
        def f(url, body, headers):
            self.sent.append(body)
            return code, ({"ok": True} if code == 202 else {"ok": False, "error": "다른 이미지 처리가 진행 중"})
        return f

    def at(self, hm, day="2026-12-04"):
        return datetime.strptime("%s %s" % (day, hm), "%Y-%m-%d %H:%M").replace(tzinfo=autoctl.KST)

    def test_periodic_groups(self):
        pairs, singles = camera.periodic_groups(["CUBE001-C2", "CUBE002-C1", "CUBE001-C1", "CUBE003-C1", "CUBE003-C2",
                                                 "CUBE003-C3"])
        self.assertEqual(pairs, [("CUBE001-C1", "CUBE001-C2")])
        self.assertEqual(singles, ["CUBE002-C1", "CUBE003-C1", "CUBE003-C2", "CUBE003-C3"])

    def test_daily_pair_closest(self):
        self.assertEqual(croplab.daily_pair("jetson-01", "CUBE001", "2026-12-04", "21:00")["pair_id"], "p21aaa")
        self.assertIsNone(croplab.daily_pair("jetson-01", "CUBE001", "2026-12-04", "18:00"))

    def test_daily_tick_once_a_day(self):
        self.key()
        cubes = [("jetson-01", "CUBE001")]
        croplab.daily_tick(cubes, now=self.at("21:05"), post=self.post())
        self.assertEqual(self.sent, [])                                            # 21:10 전
        croplab.daily_tick(cubes, now=self.at("21:11"), post=self.post(409))       # 바쁨 → 다음에 다시
        self.assertEqual(len(self.sent), 1)
        croplab.daily_tick(cubes, now=self.at("21:12"), post=self.post())
        self.assertEqual(len(self.sent), 2)
        self.assertEqual({k: self.sent[1][k] for k in ("date", "pair_id", "gemini", "auto")},
                         {"date": "2026-12-04", "pair_id": "p21aaa", "gemini": True, "auto": True})
        croplab.daily_tick(cubes, now=self.at("21:13"), post=self.post())
        self.assertEqual(len(self.sent), 2)                                        # 그날은 끝
        croplab.daily_tick(cubes, now=self.at("23:40"), post=self.post())
        self.assertEqual(len(self.sent), 2)

    def test_daily_skips_when_job_exists(self):
        self.key()
        d = os.path.join(self.lab, "jetson-01", "CUBE001", "lab-20261204-211000-aaaaaa")
        os.makedirs(d)
        with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
            json.dump({"state": "running", "auto": True, "pair": "2026-12-04/p21aaa"}, f)
        croplab.daily_tick([("jetson-01", "CUBE001")], now=self.at("21:20"), post=self.post())
        self.assertEqual(self.sent, [])                                            # api 를 다시 켜도 두 번 맡기지 않음

    def test_report_runs_only_auto_in_period(self):
        manual = self.done_job("lab-20261204-141500-abcdef")                       # 사람이 돌린 것(auto 없음)
        auto = self.done_job("lab-20261204-211000-bbbbbb")
        sp = os.path.join(self.lab, "jetson-01", "CUBE001", auto, "status.json")
        with open(sp, encoding="utf-8") as f:
            st = json.load(f)
        st.update(auto=True, pair="2026-12-04/p21aaa")
        with open(sp, "w", encoding="utf-8") as f:
            json.dump(st, f)
        start, end = self.at("02:00").timestamp(), self.at("02:00", "2026-12-05").timestamp()
        runs = croplab.report_runs("jetson-01", "CUBE001", start, end)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["at"].strftime("%H:%M:%S"), "21:00:03")                # 그 쌍의 촬영 시각
        self.assertEqual(runs[0]["status"], "warning")
        self.assertEqual(croplab.report_runs("jetson-01", "CUBE001", end, end + 86400), [])
        self.assertTrue(manual)
        mat = rm.build(period_start=start, period_end=end, every="10m", fields=[], series={}, crop=None, records=[],
                       records_error=None, crop_runs=runs)
        self.assertIn("[작물 분석]", mat["text"])
        self.assertEqual(mat["crop_runs"], 1)
        rows = [l for l in mat["text"].splitlines() if "R1C" in l and "," in l]
        self.assertEqual(len(rows), 2)                                             # 빈 칸(R1C1)은 뺌
        self.assertIn("주의", rows[0])
        self.assertIn("time,overall,cell,stage,fresh,anomaly,unknown,diseases,status", mat["text"])
        self.assertTrue(rows[0].endswith(",10,1,2,흑점병=1,주의"), rows[0])             # 병해 이름별 잎 수(사용자 "병해 이름 넣기")
        self.assertTrue(rows[1].endswith(",0,0,0,-,정상"), rows[1])                    # 이상 잎 없으면 -
        self.assertNotIn("[작물 분석]", rm.build(period_start=start, period_end=end, every="10m", fields=[], series={},
                                                 crop=None, records=[], records_error=None)["text"])

    def test_daily_route_for_report_period(self):
        """생육 리포트 화면의 작물 분석 카드 · 요약 문장(2026-12-08): 리포트 기간의 자동 실행 결과를 화면용으로."""
        self.done_job("lab-20261204-141500-abcdef")                                # 사람이 돌린 것은 안 나옴
        auto = self.done_job("lab-20261204-211000-bbbbbb")
        sp = os.path.join(self.lab, "jetson-01", "CUBE001", auto, "status.json")
        with open(sp, encoding="utf-8") as f:
            st = json.load(f)
        st.update(auto=True, pair="2026-12-04/p21aaa")
        with open(sp, "w", encoding="utf-8") as f:
            json.dump(st, f)
        c = TestClient(main.app)
        owner = bearer("11111111-2222-3333-4444-555555555555", ["jetson-01"])
        q = {"start": "2026-12-04T02:00:00+09:00", "end": "2026-12-05T02:00:00+09:00"}
        r = c.get("/i/jetson-01/cubes/CUBE001/lab/daily", params=q, headers=owner)
        self.assertEqual(r.status_code, 200, r.text)
        runs = r.json()["runs"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["at"], "2026-12-04T21:00:03+09:00")
        self.assertEqual((runs[0]["status"], runs[0]["status_label"]), ("warning", "주의"))
        cell = [x for x in runs[0]["cells"] if x["cell"] == "R1C2"][0]
        self.assertEqual((cell["stage"], cell["diseases"], cell["leaves"]["ANOMALY"]), ("3단계 (반쯤 핌)", {"흑점병": 1}, 1))
        q2 = {"start": "2026-12-05T02:00:00+09:00", "end": "2026-12-06T02:00:00+09:00"}
        self.assertEqual(c.get("/i/jetson-01/cubes/CUBE001/lab/daily", params=q2, headers=owner).json()["runs"], [])
        other = bearer("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", ["x"])
        self.assertEqual(c.get("/i/jetson-01/cubes/CUBE001/lab/daily", params=q, headers=other).status_code, 403)
        for bad in ({"start": "어제", "end": q["end"]}, {"start": "2026-12-04T02:00:00", "end": "2026-12-05T02:00:00"},
                    {"start": q["end"], "end": q["start"]}, {"start": "2026-10-01T00:00:00+09:00", "end": q["end"]}):
            self.assertEqual(c.get("/i/jetson-01/cubes/CUBE001/lab/daily", params=bad, headers=owner).status_code, 400, bad)

    def test_disease_counts_by_name(self):
        c = {"leaves": {"anomalies": [{"label": "노균병"}, {"label": "흑점병"}, {"label": "노균병"},
                                      {"type": "pest"}, {"label": ""}, "x"]}}
        self.assertEqual(croplab._disease_counts(c), {"노균병": 2, "흑점병": 1, "pest": 1})
        self.assertEqual(croplab._disease_counts({}), {})
        self.assertEqual(rm._disease_text({"흑점병": 1, "노균병": 4, "해충 피해": 1}), "노균병=4 해충 피해=1 흑점병=1")
        self.assertEqual(rm._disease_text({}), "-")
        self.assertEqual(rm._disease_text(None), "-")


class RouteTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        cls.owner = bearer("11111111-2222-3333-4444-555555555555", ["jetson-01"])
        cls.other = bearer("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", ["x"])

    def test_routes(self):
        c = self.client
        r = c.get("/i/jetson-01/cubes/CUBE001/snapshot-pairs", headers=self.owner)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([p["pair_id"] for p in r.json()["pairs"]], ["bbb222", "aaa111"])
        self.assertEqual(c.get("/i/jetson-01/cubes/CUBE001/snapshot-pairs", headers=self.other).status_code, 403)
        body = {"date": "2026-12-04", "pair_id": "bbb222", "gemini": False}
        self.assertEqual(c.post("/i/jetson-01/cubes/CUBE001/lab/runs", json=body, headers=self.other).status_code, 403)
        r = c.post("/i/jetson-01/cubes/CUBE001/lab/runs", json=body, headers=self.owner)
        self.assertEqual(r.status_code, 503, r.text)                              # 실행 서비스 설치 전(키 없음)
        job = self.done_job()
        r = c.get("/i/jetson-01/cubes/CUBE001/lab/runs/%s" % job, headers=self.owner)
        self.assertEqual(r.json()["result"]["images"], ["growth_CL", "growth_CR", "disease_CL"])
        r = c.get("/i/jetson-01/cubes/CUBE001/lab/runs/%s/images/growth_CL" % job, headers=self.owner)
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/jpeg"))
        self.assertEqual(c.get("/i/jetson-01/cubes/CUBE001/lab/runs/%s/images/disease_CR" % job,
                               headers=self.owner).status_code, 404)


if __name__ == "__main__":
    unittest.main()
