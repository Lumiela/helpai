# -*- coding: utf-8 -*-
"""
칸·높이 설정 처음 값 넣기 (2026-12-03, 사용자 판정 "처음 값 = 지금 네이버 crop_monitor 설정").

api 컨테이너 안에서 돌린다(Supabase 쓰기는 api 만 — 서비스 키). 입력은 표준 입력의 JSON 하나:

    docker exec -i api python -m app.cellcalib_seed <인스턴스> <큐브> < seed.json

    {"source": "설명(이력에 남김)",
     "holes": {"CL": {"R1C1": [x, y], …}, "CR": {…}},
     "plants": [["X","O",…], …],
     "height_enabled": false,
     "calibrations": [{"id": "20261130T130852_A", "meta": {…}, "report": {…}|null, "npz_b64": "…"}, …],
     "current": "20261130T130852_A" | null}

  · 보정 이력을 먼저 넣고(이미 있는 id 는 건너뜀), 칸 설정을 버전 1 로 만든다(이력 한 줄, 바뀐 항목 "seed").
  · 이 큐브의 칸 설정이 이미 있으면 아무것도 바꾸지 않고 끝낸다(덮어쓰기 없음).
"""
import base64
import json
import sys

from . import cellcalib, supa


def seed(iid: str, sn: str, data: dict, who: str = "seed") -> dict:
    if not supa.ENABLED:
        raise SystemExit("Supabase 가 설정되지 않음")
    cube = supa.select("cubes", {"sn": "eq." + sn, "select": "instance_id"})   # 등록부(이 프로세스는 api 기동 없이 돎)
    if not cube or cube[0].get("instance_id") != iid:
        raise SystemExit("이 인스턴스에 등록되지 않은 큐브: %s/%s" % (iid, sn))
    if cellcalib.load_row(iid, sn) is not None:
        raise SystemExit("이미 칸 설정이 있습니다 — 처음 값은 넣지 않음")
    have = {r["id"] for r in cellcalib.calib_list(iid, sn)}
    added = []
    for c in data.get("calibrations") or []:
        cid = str(c["id"])
        if not cellcalib.CALIB_ID_RE.match(cid):
            raise SystemExit("보정 id 형식이 아님: %s" % cid)
        if cid in have:
            continue
        npz = base64.b64decode(c["npz_b64"])
        supa.insert("stereo_calibrations", {"instance_id": iid, "cube_sn": sn, "id": cid, "meta": dict(c.get("meta") or {}, id=cid),
                                            "report": c.get("report"), "npz": supa.bytea_hex(npz),
                                            "rectified_jpg": None, "created_by": who})
        added.append(cid)
        have.add(cid)
    cur = data.get("current")
    if cur and cur not in have:
        raise SystemExit("지금 보정 %s 이 보정 이력에 없습니다" % cur)
    out = cellcalib.save(iid, sn, 0, data["holes"], data["plants"], bool(data.get("height_enabled")),
                         "처음 값: %s" % (data.get("source") or "-"), who, calib_id=cur or None, kind="seed")
    return {"settings": out["settings"], "calibrations_added": added}


def main(argv):
    if len(argv) != 3:
        raise SystemExit("사용: python -m app.cellcalib_seed <인스턴스> <큐브> < seed.json")
    data = json.load(sys.stdin)
    r = seed(argv[1], argv[2], data)
    s = r["settings"]
    print("칸 설정 만듦: %s/%s 버전 %s · %d×%d · 높이 계산 %s · 지금 보정 %s · 보정 이력 %d건 추가"
          % (argv[1], argv[2], s["version"], s["rows"], s["cols"], "켜짐" if s["height_enabled"] else "꺼짐",
             s["calib_id"] or "-", len(r["calibrations_added"])))


if __name__ == "__main__":
    main(sys.argv)
