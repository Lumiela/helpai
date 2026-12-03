# -*- coding: utf-8 -*-
"""
칸·높이 설정(app/cellcalib.py, 2026-12-03) 시험 — Supabase 는 메모리 가짜(PostgREST 흉내)로 바꿔 끼운다.

    cd api && python -m unittest -v tests.test_cellcalib

  · 값 검사·저장(버전 확인·이력)·경로(조회·저장·충돌).
  · 밝기로 구멍 찾기: tests/data/cells_CL3.jpg(팀원 샘플 12/1 CL3)로 계산이 끝나고 12칸 좌표가 나오는지만 본다(정확도는 팀원 시험 몫).
  · 체커보드 높이 보정: 카메라 간격 36.5mm 두 카메라로 체커보드를 그려 만든 동시 촬영 사진 쌍을 사진 폴더에 넣고
    api 가 짝 맞추기 → 팀원 stereo_calibrate.py → Supabase 저장 → 적용 → 보정 파일 받기까지 돈다.
"""
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

for k, v in {"AUTH_MODE": "required", "SUPABASE_JWT_SECRET": "test-secret-for-unit-tests-32bytes!!",
             "SUPABASE_ISSUER": "https://test.supabase.co/auth/v1", "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": "",
             "SUPABASE_JWKS_URL": "", "INSTANCES_STATIC": "jetson-01:CUBE001;jetson-02:CUBE002", "BROKER_ADMIN": "0",
             "WRITER_ENABLED": "0", "INFLUX_TOKEN": "", "INFLUX_READ_TOKEN": ""}.items():
    os.environ.setdefault(k, v)
if "SNAPSHOT_DIR" not in os.environ:
    os.environ["SNAPSHOT_DIR"] = tempfile.mkdtemp(prefix="smartcube-snap-")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import jwt  # noqa: E402
import numpy as np  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import auth, camera, cellcalib, main, registry, supa  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"
KST = timezone(timedelta(hours=9))
OWNER = "11111111-2222-3333-4444-555555555555"
OTHER = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
BASE = "/i/jetson-01/cubes/CUBE001/cells"


def token(sub=OWNER, instances=("jetson-01",)):
    now = int(time.time())
    claims = {"sub": sub, "email": "u@example.com", "aud": "authenticated", "iss": os.environ["SUPABASE_ISSUER"],
              "iat": now, "exp": now + 3600, "app_metadata": {"instances": list(instances), "operator": False}}
    return jwt.encode(claims, os.environ["SUPABASE_JWT_SECRET"], algorithm="HS256")


H = {"Authorization": "Bearer " + token()}
PKEYS = {"cube_cell_settings": ("instance_id", "cube_sn"), "stereo_calibrations": ("instance_id", "cube_sn", "id")}


class _Resp:
    def __init__(self, data):
        self._d = data

    def json(self):
        return self._d


class FakeSupa:
    """select·select_all·insert·request(PATCH) 만. 필터는 eq., 정렬은 칸.desc|asc, limit."""

    def __init__(self):
        self.t = {}
        self.lock = threading.Lock()
        self._id = 0

    def _rows(self, table, params):
        rows = list(self.t.get(table, []))
        for k, v in (params or {}).items():
            if isinstance(v, str) and v.startswith("eq."):
                rows = [r for r in rows if str(r.get(k)) == v[3:]]
        order = (params or {}).get("order")
        if order:
            for part in reversed(order.split(",")):
                col, _, d = part.partition(".")
                rows.sort(key=lambda r: (r.get(col) is None, r.get(col)), reverse=(d == "desc"))
        if (params or {}).get("limit"):
            rows = rows[:int(params["limit"])]
        sel = (params or {}).get("select", "*")
        if sel != "*":
            cols = sel.split(",")
            rows = [{c: r.get(c) for c in cols} for r in rows]
        return [json.loads(json.dumps(r)) for r in rows]

    def select(self, table, params):
        with self.lock:
            return self._rows(table, params)

    select_all = select

    def insert(self, table, rows, returning=False):
        with self.lock:
            for r in rows if isinstance(rows, list) else [rows]:
                r = json.loads(json.dumps(r))
                pk = PKEYS.get(table)
                if pk and any(all(x[k] == r[k] for k in pk) for x in self.t.get(table, [])):
                    raise supa.SupaError("POST %s HTTP 409: duplicate key" % table)
                if table == "cube_cell_settings_history":
                    self._id += 1
                    r["id"] = self._id
                self.t.setdefault(table, []).append(r)

    def request(self, method, table, params=None, body=None, prefer=None, extra=None):
        assert method == "PATCH", method
        with self.lock:
            hit = [r for r in self.t.get(table, []) if all(str(r.get(k)) == v[3:] for k, v in params.items() if v.startswith("eq."))]
            for r in hit:
                r.update(json.loads(json.dumps(body)))
            return _Resp([dict(r) for r in hit])


HOLES = {f"R{r}C{c}": [round(0.15 + 0.2 * (c - 1), 4), round(0.2 + 0.28 * (r - 1), 4)] for r in (1, 2, 3) for c in (1, 2, 3, 4)}
PLANTS = [["X", "O", "X", "O"], ["O", "X", "O", "X"], ["X", "O", "X", "O"]]


class _Patched(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSupa()
        self._saved = {k: getattr(supa, k) for k in ("select", "select_all", "insert", "request")}
        for k in self._saved:
            setattr(supa, k, getattr(self.fake, k))
        self._enabled = cellcalib.ENABLED
        cellcalib.ENABLED = True
        registry.set_static(os.environ["INSTANCES_STATIC"])
        auth._grants.clear()

    def tearDown(self):
        for k, f in self._saved.items():
            setattr(supa, k, f)
        cellcalib.ENABLED = self._enabled

    def create(self):
        return cellcalib.save("jetson-01", "CUBE001", 0, {"CL": HOLES, "CR": HOLES}, PLANTS, False, "처음", "t@x")


class TestValues(unittest.TestCase):
    def test_plants(self):
        self.assertEqual(cellcalib.check_plants([["o", "X"], ["X", "O"]]), [["O", "X"], ["X", "O"]])
        for bad in ([], [["O", "X"], ["O"]], [["A"]], "OX", [[]]):
            with self.assertRaises(ValueError):
                cellcalib.check_plants(bad)

    def test_holes(self):
        self.assertEqual(len(cellcalib.check_holes(HOLES, 3, 4)), 12)
        h = dict(HOLES)
        h.pop("R3C4")
        with self.assertRaises(ValueError):
            cellcalib.check_holes(h, 3, 4)
        for bad in ({**HOLES, "R1C1": [0.1]}, {**HOLES, "R1C1": ["a", 1]}, {**HOLES, "R1C1": [2.0, 0.1]},
                    {**HOLES, "R1C1": [True, 0.1]}, {**HOLES, "R9C9": [0.1, 0.1]}):
            with self.assertRaises(ValueError):
                cellcalib.check_holes(bad, 3, 4)
        self.assertEqual(cellcalib.check_holes({**HOLES, "R1C1": [-0.2, 1.3]}, 3, 4)["R1C1"], [-0.2, 1.3])


class TestSave(_Patched):
    def test_create_update_conflict_history(self):
        out = self.create()
        self.assertEqual(out["settings"]["version"], 1)
        self.assertEqual(out["settings"]["cells"][0], "R1C1")
        self.assertEqual(out["settings"]["cameras"], {"CL": "CUBE001-C1", "CR": "CUBE001-C2"})
        with self.assertRaises(cellcalib.Conflict):            # 이미 있음
            self.create()
        moved = {**HOLES, "R1C1": [0.16, 0.21]}
        out = cellcalib.save("jetson-01", "CUBE001", 1, {"CL": moved}, None, None, None, "t@x")
        self.assertEqual(out["changed"], ["holes:CL"])
        self.assertEqual(out["settings"]["version"], 2)
        self.assertEqual(out["settings"]["holes"]["CL"]["R1C1"], [0.16, 0.21])
        self.assertEqual(out["settings"]["holes"]["CR"]["R1C1"], HOLES["R1C1"])   # 다른 카메라는 그대로
        with self.assertRaises(cellcalib.Conflict):            # 옛 버전으로 저장
            cellcalib.save("jetson-01", "CUBE001", 1, None, None, True, None, "t@x")
        out = cellcalib.save("jetson-01", "CUBE001", 2, {"CL": moved}, PLANTS, False, None, "t@x")
        self.assertEqual(out["changed"], [])                    # 바뀐 것 없음 → 버전 그대로
        p2 = [["O", "O", "X", "O"], ["O", "X", "O", "X"], ["X", "O", "X", "O"]]
        out = cellcalib.save("jetson-01", "CUBE001", 2, None, p2, True, "칸 바꿈", "t@x")
        self.assertEqual(out["changed"], ["plants", "height"])
        self.assertEqual(out["settings"]["version"], 3)
        with self.assertRaises(ValueError):                     # 표 모양이 다름
            cellcalib.save("jetson-01", "CUBE001", 3, None, [["O", "X"]], None, None, "t@x")
        hist = self.fake.select("cube_cell_settings_history", {"order": "version.asc"})
        self.assertEqual([h["version"] for h in hist], [1, 2, 3])
        self.assertEqual(hist[1]["before"]["holes:CL"]["R1C1"], HOLES["R1C1"])
        self.assertEqual(hist[1]["after"]["holes:CL"]["R1C1"], [0.16, 0.21])
        self.assertEqual(hist[2]["before"], {"plants": PLANTS, "height": False})
        self.assertEqual(hist[2]["note"], "칸 바꿈")

    def test_first_save_needs_everything(self):
        with self.assertRaises(ValueError):
            cellcalib.save("jetson-01", "CUBE001", 0, {"CL": HOLES}, PLANTS, None, None, None)
        with self.assertRaises(cellcalib.Conflict):
            cellcalib.save("jetson-01", "CUBE001", 3, None, PLANTS, None, None, None)


class TestSeed(_Patched):
    def test_seed_calibrations_and_settings_once(self):
        import base64
        from app import cellcalib_seed
        buf = io.BytesIO()
        np.savez(buf, K1=np.eye(3), size=np.array([640, 480]))
        npz = buf.getvalue()
        self.fake.t["cubes"] = [{"sn": "CUBE001", "instance_id": "jetson-01"}]
        data = {"source": "네이버 crop_monitor 설정", "holes": {"CL": HOLES, "CR": HOLES}, "plants": PLANTS,
                "height_enabled": False, "current": "20261130T130852_A",
                "calibrations": [{"id": "20261127T110958_initial", "meta": {"source": "initial"}, "report": None,
                                  "npz_b64": base64.b64encode(npz).decode()},
                                 {"id": "20261130T130852_A", "meta": {"source": "A", "baseline_mm": 36.5}, "report": {"x": 1},
                                  "npz_b64": base64.b64encode(npz).decode()}]}
        saved = supa.ENABLED
        supa.ENABLED = True
        try:
            with self.assertRaises(SystemExit):                    # 다른 인스턴스
                cellcalib_seed.seed("jetson-02", "CUBE001", data)
            r = cellcalib_seed.seed("jetson-01", "CUBE001", data)
            with self.assertRaises(SystemExit):                    # 두 번째는 덮어쓰지 않음
                cellcalib_seed.seed("jetson-01", "CUBE001", data)
        finally:
            supa.ENABLED = saved
        self.assertEqual(r["calibrations_added"], ["20261127T110958_initial", "20261130T130852_A"])
        s = r["settings"]
        self.assertEqual((s["version"], s["calib_id"], s["height_enabled"]), (1, "20261130T130852_A", False))
        h = self.fake.select("cube_cell_settings_history", {})
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]["changed"], ["seed"])
        self.assertEqual(h[0]["after"]["seed"]["calib"], "20261130T130852_A")
        self.assertTrue(h[0]["note"].startswith("처음 값: 네이버"))
        rows = self.fake.select("stereo_calibrations", {"id": "eq.20261130T130852_A"})
        self.assertEqual(supa.bytea_bytes(rows[0]["npz"]), npz)
        self.assertEqual(rows[0]["meta"]["id"], "20261130T130852_A")
        cal = cellcalib.calib_view("jetson-01", "CUBE001")
        self.assertEqual([x["id"] for x in cal["history"]], ["20261130T130852_A", "20261127T110958_initial"])
        self.assertEqual([x["current"] for x in cal["history"]], [True, False])


class TestRoutes(_Patched):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)

    def test_routes(self):
        c = self.client
        self.assertEqual(c.get(BASE, headers=H).status_code, 404)
        r = c.put(BASE, headers=H, json={"version": 0, "holes": {"CL": HOLES, "CR": HOLES}, "plants": PLANTS})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["settings"]["version"], 1)
        r = c.get(BASE, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["plants"], PLANTS)
        self.assertFalse(r.json()["height_enabled"])
        r = c.put(BASE, headers=H, json={"version": 1, "height_enabled": True})
        self.assertEqual(r.json()["changed"], ["height"])
        r = c.put(BASE, headers=H, json={"version": 1, "height_enabled": False})
        self.assertEqual(r.status_code, 409)
        r = c.put(BASE, headers=H, json={"version": 2, "holes": {"CL": {"R1C1": [0.1, 0.1]}}})
        self.assertEqual(r.status_code, 400)
        r = c.get(BASE + "/history", headers=H)
        self.assertEqual([h["version"] for h in r.json()["history"]], [2, 1])
        self.assertEqual(c.get("/i/jetson-01/cubes/CUBE002/cells", headers=H).status_code, 404)   # 다른 인스턴스 큐브
        self.assertEqual(c.get(BASE + "/calib", headers=H).json()["history"], [])
        self.assertEqual(c.get(BASE + "/calib/current.npz", headers=H).status_code, 404)
        self.assertEqual(c.post(BASE + "/refine", headers=H, json={"cam": "CL"}).status_code, 400)   # 요금 확인 없음
        if auth.AUTH_MODE == "required":
            other = {"Authorization": "Bearer " + token(OTHER, ())}
            self.assertEqual(c.get(BASE, headers=other).status_code, 403)
            self.assertEqual(c.put(BASE, headers=other, json={"version": 2, "height_enabled": False}).status_code, 403)

    def test_disabled_without_supabase(self):
        cellcalib.ENABLED = False
        self.assertEqual(self.client.get(BASE, headers=H).status_code, 503)


def _snap_dir(cam, day):
    d = Path(camera.SNAPSHOT_DIR) / "jetson-01" / "CUBE001" / cam / day
    d.mkdir(parents=True, exist_ok=True)
    return d


class TestAutofit(_Patched):
    def test_autofit_on_sample(self):
        self.create()
        day = datetime.now(KST).strftime("%Y-%m-%d")
        name = "235958_request.jpg"
        (_snap_dir("CUBE001-C1", day) / name).write_bytes((DATA / "cells_CL3.jpg").read_bytes())
        client = TestClient(main.app)
        r = client.post(BASE + "/autofit", headers=H, json={"cam": "CL", "photo": {"date": day, "file": name}})
        self.assertEqual(r.status_code, 200, r.text)
        j = cellcalib.jobs.wait(r.json()["id"], 120)
        self.assertEqual(j["status"], "done", j)
        res = j["result"]
        self.assertEqual(res["cam"], "CL")
        self.assertEqual(sorted(res["holes"]), sorted(HOLES))
        self.assertIsInstance(res["ok"], bool)
        self.assertEqual(res["photo"]["file"], name)
        r = client.get(BASE + "/jobs/" + j["id"], headers=H)
        self.assertEqual(r.json()["status"], "done")
        r = client.post(BASE + "/autofit", headers=H, json={"cam": "CR", "photo": {"date": day, "file": "000000_request.jpg"}})
        self.assertEqual(r.status_code, 400)                   # 없는 사진

    def test_refine_through_gemini_stub(self):
        """AI 다듬기: Gemini 대역(Claude 모양) → 팀원 client_ask → calc.holes.refine_holes 경로(실제 요청 없음, 늘 1번 후보)."""
        from types import SimpleNamespace
        from crop_monitor import anthropic_gemini
        calls, keys = [], []

        class Msgs:
            def create(self, **kw):
                calls.append(kw)
                return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=10, output_tokens=5),
                                       content=[SimpleNamespace(type="text", text='{"best": 1, "offset_hint": "none"}')])

        def fake(api_key=None, **_):
            keys.append(api_key)
            return SimpleNamespace(messages=Msgs())

        real = anthropic_gemini.Anthropic
        anthropic_gemini.Anthropic = fake
        os.environ["GEMINI_API_KEY"] = "test-key"
        try:
            r = cellcalib.refine((DATA / "cells_CL3.jpg").read_bytes(), HOLES, 3, 4)
        finally:
            anthropic_gemini.Anthropic = real
            os.environ.pop("GEMINI_API_KEY", None)
        self.assertEqual(keys, ["test-key"])
        self.assertEqual(sorted(r["holes"]), sorted(HOLES))
        self.assertTrue(calls)
        self.assertEqual(r["picks"], [1] * len(calls))
        self.assertEqual({c["model"] for c in calls}, {cellcalib.GEMINI_MODEL})
        self.assertEqual({c["output_config"]["effort"] for c in calls}, {"low"})   # 2026-12-03 "추론을 낮춰"
        self.assertTrue(any(p.get("type") == "image" for c in calls for p in c["messages"][0]["content"]))
        self.assertEqual(r["usage"]["requests"], len(calls))


# ── 체커보드 사진 만들기 (카메라 간격 B mm, 왼쪽 = C1) ───────────────────
FX, CX, CY, W, HGT = 600.0, 320.0, 240.0, 640, 480
SQ = 24.2
B = 36.5


def _render_pairs(n=10, seed=3):
    import cv2
    rng = np.random.default_rng(seed)
    K = np.array([[FX, 0, CX], [0, FX, CY], [0, 0, 1]], float)
    noise = cv2.resize(cv2.GaussianBlur(rng.integers(0, 255, (300, 400)).astype(np.uint8), (3, 3), 0), (1600, 1200),
                       interpolation=cv2.INTER_NEAREST)
    Zb, s = 900.0, 1.0                                     # 뒤 벽: 900mm 거리, 무늬 1px = 1mm

    def background(cam_x):
        a = FX * s / Zb
        M = np.array([[a, 0, CX - FX * (800 * s + cam_x) / Zb], [0, a, CY - FX * (600 * s) / Zb]], float)
        return cv2.warpAffine(noise, M, (W, HGT), borderMode=cv2.BORDER_REFLECT)

    bg = {0.0: background(0.0), B: background(B)}
    squares = [(a, b) for a in range(-1, 9) for b in range(-1, 6)]
    pairs = []
    while len(pairs) < n:
        rx, ry, rz = np.radians(rng.uniform(-25, 25)), np.radians(rng.uniform(-25, 25)), np.radians(rng.uniform(-10, 10))
        R, _ = cv2.Rodrigues(np.array([rx, ry, rz]))
        center = np.array([4 * SQ, 2.5 * SQ, 0.0])
        t = np.array([rng.uniform(-40, 40), rng.uniform(-30, 30), rng.uniform(380, 560)]) - R @ center
        imgs = []
        ok = True
        for cam_x in (0.0, B):
            rvec, _ = cv2.Rodrigues(R)
            tv = t - np.array([cam_x, 0, 0])
            img = cv2.cvtColor(bg[cam_x], cv2.COLOR_GRAY2BGR)
            m = 0.8 * SQ
            outer = np.array([[-SQ - m, -SQ - m, 0], [9 * SQ + m, -SQ - m, 0], [9 * SQ + m, 6 * SQ + m, 0], [-SQ - m, 6 * SQ + m, 0]])
            po, _ = cv2.projectPoints(outer, rvec, tv, K, None)
            po = po.reshape(-1, 2)
            if po[:, 0].min() < 8 or po[:, 0].max() > W - 8 or po[:, 1].min() < 8 or po[:, 1].max() > HGT - 8:
                ok = False
                break
            cv2.fillConvexPoly(img, np.round(po * 16).astype(np.int32), (255, 255, 255), cv2.LINE_AA, 4)
            for a, b in squares:
                if (a + b) % 2:
                    continue
                q = np.array([[a * SQ, b * SQ, 0], [(a + 1) * SQ, b * SQ, 0], [(a + 1) * SQ, (b + 1) * SQ, 0], [a * SQ, (b + 1) * SQ, 0]])
                pq, _ = cv2.projectPoints(q, rvec, tv, K, None)
                cv2.fillConvexPoly(img, np.round(pq.reshape(-1, 2) * 16).astype(np.int32), (0, 0, 0), cv2.LINE_AA, 4)
            img = np.clip(img.astype(np.int16) + rng.normal(0, 2, img.shape), 0, 255).astype(np.uint8)
            imgs.append(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes())
        if ok:
            pairs.append(imgs)
    return pairs


class TestCalib(_Patched):
    def _put_pairs(self, day, start, pairs):
        t0 = datetime.strptime(day + start, "%Y-%m-%d%H%M%S").replace(tzinfo=KST)
        for i, (lj, rj) in enumerate(pairs):
            ts = t0 + timedelta(seconds=10 * i)
            name = ts.strftime("%H%M%S") + "_pair.jpg"
            pid = "pt%04d" % i
            for cam, data, ab in (("CUBE001-C1", lj, "a"), ("CUBE001-C2", rj, "b")):
                d = _snap_dir(cam, day)
                (d / name).write_bytes(data)
                (d / (name[:-4] + ".json")).write_text(json.dumps({"request_id": pid + ab, "taken_at": ts.isoformat(),
                                                                   "trigger": "pair"}), encoding="utf-8")
        return t0.strftime("%Y-%m-%dT%H:%M")

    def test_camera_pairs_calibrate_apply_download(self):
        self.create()
        day = datetime.now(KST).strftime("%Y-%m-%d")
        since = self._put_pairs(day, "000100", _render_pairs())
        client = TestClient(main.app)
        r = client.post(BASE + "/calib/jobs", headers=H, json={"source": "camera", "since": since, "square_mm": SQ,
                                                               "keep_intrinsics": True, "fit": "photo"})
        j = cellcalib.jobs.wait(r.json()["id"], 300)
        self.assertFalse(j["result"]["ok"])                    # 지금 보정이 없으면 렌즈 값 고정 불가
        r = client.post(BASE + "/calib/jobs", headers=H, json={"source": "camera", "since": since, "square_mm": SQ,
                                                               "keep_intrinsics": False, "fit": "photo"})
        self.assertEqual(r.status_code, 200, r.text)
        j = cellcalib.jobs.wait(r.json()["id"], 600)
        self.assertEqual(j["status"], "done", j)
        res = j["result"]
        self.assertTrue(res["ok"], (res.get("reason"), res.get("log", "")[-1500:]))
        self.assertAlmostEqual(res["summary"]["baseline_mm"], B, delta=B * 0.05)
        self.assertLess(res["summary"]["rect_dy_median_px"], 1.5)
        self.assertGreaterEqual(res["summary"]["pairs_used"], 6)
        self.assertTrue(res["rectified"])
        self.assertTrue(res["dist"])
        cid = res["id"]
        cal = client.get(BASE + "/calib", headers=H).json()
        self.assertEqual([h["id"] for h in cal["history"]], [cid])
        self.assertIsNone(cal["current"])
        self.assertEqual(client.get(BASE + "/calib/%s/rectified.jpg" % cid, headers=H).headers["content-type"], "image/jpeg")
        r = client.post(BASE + "/calib/apply", headers=H, json={"id": cid})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["current"], cid)
        self.assertEqual(client.post(BASE + "/calib/apply", headers=H, json={"id": "20000101T000000_A"}).status_code, 404)
        r = client.get(BASE + "/calib/current.npz", headers=H)
        self.assertEqual(r.headers["x-calib-id"], cid)
        z = np.load(io.BytesIO(r.content))
        for k in ("K1", "D1", "K2", "D2", "R1", "R2", "P1", "P2", "Q", "size"):
            self.assertIn(k, z.files)
        # 지금 보정으로 렌즈 값 고정 + 카메라 간격 맞추기(2차): 임시 보정 저장소 채우기 경로
        r = client.post(BASE + "/calib/jobs", headers=H, json={"source": "camera", "since": since, "square_mm": SQ,
                                                               "keep_intrinsics": True, "fit": "base", "base_mm": B})
        j = cellcalib.jobs.wait(r.json()["id"], 600)
        self.assertTrue(j["result"]["ok"], (j["result"].get("reason"), j["result"].get("log", "")[-1500:]))
        self.assertAlmostEqual(j["result"]["summary"]["baseline_mm"], B, delta=0.5)
        hist = client.get(BASE + "/calib", headers=H).json()["history"]
        self.assertEqual(len(hist), 2)
        self.assertEqual([h["current"] for h in hist if h["id"] == cid], [True])
        st = self.fake.select("cube_cell_settings_history", {"order": "version.asc"})
        self.assertEqual(st[-1]["changed"], ["calib"])


if __name__ == "__main__":
    unittest.main()
