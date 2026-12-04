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

from app import camera, croplab, main, registry  # noqa: E402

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
                  "leaves": {"counts": {"FRESH": 10, "ANOMALY": 1, "UNKNOWN": 2}}, "height": None},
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
