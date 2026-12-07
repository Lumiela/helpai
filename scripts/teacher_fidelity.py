# -*- coding: utf-8 -*-
"""
교사 충실도 (docs/18 §5 단계 4 · docs/11 E9-J1 준비) — 운영 수집기 기록(shadow-YYYY-MM-DD.jsonl)에 새 labeler 를 돌려
서버 autoctl 이 그 판정에서 원한 것(기록의 autoctl.rules 문장)과 맞춘다. 읽기만 한다.

  python scripts/teacher_fidelity.py --shadow <scratchpad>/shadow-2026-12-07.jsonl --from "2026-12-07 02:27" \
      --out reports/<rev>/teacher_fidelity.json

  · 기록은 서버에서 scp 로 내려받은 사본을 쓴다. 12-07 14:00 까지의 사본은 datasets/shadow/naver/*.gz (datasets/README.md).
  · 수집기 판 4 기록에는 히터 · 가습 · 제습 상태가 없다 → 복원:
      히터 출력 = 그때까지 마지막으로 보낸 autoctl.last_action.sent.heater (없으면 모름)
      가습      = 마지막으로 보낸 sent.humid
      제습 상태 = 습도 이력으로 이력 규칙(> 최대 들어감, ≤ 최대 − 3 나옴)을 따라감
      d10       = 이 기록 온도 − 10 분(± 1 분) 전 기록 온도
  · 서버 쪽 '원한 방향' 은 rules 문장(서버가 그 판정에서 쓴 이유)에서 읽는다. 문장이 없으면 '그대로'.
    배기팬: 문장 → 원하는 단계 → 보고된 단계와 비교(labeler 와 같은 방식). Laya 출처(범위 밖 r3 답)는 따로 센다.
  · 다른 줄은 까닭을 나눈다: 경계(온도 0.1 ℃ · 습도 0.5 %p 안 — 판정 시각 10 초 차이), 실행 조건(앞 단계 적용 대기 ·
    2 분 유지 · LED 60 초), Laya 답.
  · 히터(0.9.29 는 켬 · 끔)는 방향을 맞추지 않고, 서버가 끈 까닭(최저 + 1 · 제습 · 목표)의 끄는 점 = 교사 sp 인지 본다.
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from helpai_decide import labeler                             # noqa: E402
from helpai_decide.features import (FAN_FLOOR_IDX, FAN_STEPS, HEATER_DRY_EXIT_BELOW_MAX, Snapshot,   # noqa: E402
                                    heater_setpoint, nearest_step)
from helpai_decide.profile import ranges_at, normalize_profile  # noqa: E402

KST = timezone(timedelta(hours=9))


def kst(t):
    return datetime.fromisoformat(t).astimezone(KST)


def profile_of(rec):
    r = (rec.get("profile") or {}).get("ranges")
    if not r:
        return None
    on, off = r["photoperiod"].split("-")
    d = {k: {"min": v[0], "max": v[1]} for k, v in r.items() if k != "photoperiod"}
    d["photoperiod"] = {"on": on, "off": off}
    return normalize_profile(d, (rec.get("profile") or {}).get("crop_id") or "rose")


FAN_UP = ("온도 높음", "습도 높음", "온도 목표 위", "습도 목표 위", "Laya 올림")
FAN_DOWN = ("목표로 돌아옴", "범위 안으로 돌아옴", "Laya 내림")
FAN_ZERO = ("온도 낮음", "습도 낮음", "Laya 끔")


def server_fan(rules, idx, out_of_range=False):
    """rules 문장 → (원하는 단계, 까닭, 출처).

    배기팬 문장이 없으면 그대로. 단 범위 밖인데 문장이 없으면 서버가 Laya 'hold' 답(문장을 남기지 않음)을 쓴 것 —
    그 답은 1 분 전 기록(대개 범위 안 경계 값)에서 나온 것이라 출처를 laya 로 센다."""
    line = next((x for x in rules if x.startswith("배기팬:")), None)
    if line is None:
        return idx, None, "laya" if out_of_range else "rules"
    body = line.split(":", 1)[1].strip()
    src = "laya" if "Laya" in body and "대신" not in body else "rules"
    if "아래로 안 내림" in body:                             # 0.9.29 습도 하한 (덮은 까닭이 괄호에)
        return FAN_FLOOR_IDX, "humidity_floor", "rules"
    if "유지" in body:
        return idx, "keep", src
    if body.startswith("온도 목표 아래"):
        return max(idx - 1, 0), "temp_below_target", src
    for k in FAN_ZERO:
        if body.startswith(k):
            return 0, k, src
    for k in FAN_UP:
        if body.startswith(k):
            return min(idx + 1, len(FAN_STEPS) - 1), k, src
    for k in FAN_DOWN:
        if body.startswith(k):
            return max(idx - 1, 0), k, src
    return idx, "unknown:" + body[:20], src


def direction(idx, want, zero_word):
    if want == idx:
        return "hold"
    if want == 0 and zero_word:
        return "off"
    return "up" if want > idx else "down"


def server_led(rules):
    line = next((x for x in rules if x.startswith("LED:")), None)
    if line is None:
        return None
    b = line.split(":", 1)[1]
    if "목표 아래" in b or "낮음" in b or "올림" in b:
        return "increase"
    if "목표 위" in b or "높음" in b or "줄임" in b:
        return "decrease"
    return None


def server_humid(rules):
    line = next((x for x in rules if x.startswith("가습:")), None)
    if line is None:
        return None
    b = line.split(":", 1)[1]
    if "켤 조건이지만" in b:
        return "on"
    if "끔" in b or "≥" in b:
        return "off"
    if "아래" in b or "낮음" in b or "켬" in b:
        return "on"
    return None


def apply_sent(sent, heater_duty, humid_on):
    if isinstance(sent.get("heater"), (int, float)) and not isinstance(sent.get("heater"), bool):
        heater_duty = float(sent["heater"])
    if isinstance(sent.get("humid"), bool):
        humid_on = sent["humid"]
    return heater_duty, humid_on


HEATER_ON_WORDS = ("온도 낮음", "온도 목표 아래", "제습 데움")
HEATER_OFF_POINT = re.compile(r"온도 ≥ (?:목표 (?P<t>[\d.]+) ℃|최저 \+ (?P<m>[\d.]+) ℃(?P<dry>\(제습\))?)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--shadow", nargs="+", required=True)
    ap.add_argument("--from", dest="t_from", help="KST 'YYYY-MM-DD HH:MM' (이 판의 서버 규칙이 운영에 들어간 때)")
    ap.add_argument("--to", dest="t_to")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    t_from = datetime.fromisoformat(a.t_from).replace(tzinfo=KST) if a.t_from else None
    t_to = datetime.fromisoformat(a.t_to).replace(tzinfo=KST) if a.t_to else None

    recs = []
    for p in a.shadow:
        with open(p, encoding="utf-8") as f:
            recs += [json.loads(x) for x in f if x.strip()]
    recs.sort(key=lambda r: r["t"])

    heater_duty = humid_on = None
    dry = False
    temps = []                                   # (KST, 온도)
    stats = {"records": 0, "used": 0, "skipped": Counter()}
    agree = defaultdict(Counter)                 # 질문 → {match, mismatch_*}
    conf = defaultdict(Counter)
    examples = defaultdict(list)
    sp_check = Counter()
    sp_ex = []
    heater_on_check = defaultdict(Counter)
    pending = None
    for r in recs:
        stats["records"] += 1
        la = (r.get("autoctl") or {}).get("last_action") or {}
        sent = la.get("sent") or {}
        # 이 기록의 rules 판정(last_eval)이 보낸 명령이면 그 판정 때 상태는 보내기 전 값 → 판정 뒤에 반영
        this_eval = bool(la.get("t")) and (r.get("autoctl") or {}).get("last_eval") is not None and             la["t"] >= r["autoctl"]["last_eval"] - 0.5
        if pending is not None:
            heater_duty, humid_on = apply_sent(pending, heater_duty, humid_on)
            pending = None
        if this_eval:
            pending = sent
        else:
            heater_duty, humid_on = apply_sent(sent, heater_duty, humid_on)
        t = kst(r["t"])
        snapd = r.get("snapshot")
        p = profile_of(r)
        if snapd is None or p is None:
            stats["skipped"]["no snapshot"] += 1
            continue
        s = Snapshot.from_dict(snapd)
        if s.temperature is not None:
            temps.append((t, s.temperature))
        hrng = ranges_at(s.local_time, p)[1]
        if s.humidity is not None:                # 제습 상태 이력 (서버 판정 10 초마다 → 1 분 기록으로 어림)
            if s.humidity > hrng["max"]:
                dry = True
            elif s.humidity <= hrng["max"] - HEATER_DRY_EXIT_BELOW_MAX:
                dry = False
        if (t_from and t < t_from) or (t_to and t > t_to):
            stats["skipped"]["out of window"] += 1
            continue
        ac = r.get("autoctl") or {}
        if not ac.get("enabled"):
            stats["skipped"]["autoctl off"] += 1
            continue
        if s.max_data_age_s is None or s.max_data_age_s > 30:
            stats["skipped"]["stale"] += 1
            continue
        old = [v for tt, v in temps if abs((t - tt).total_seconds() / 60.0 - 10) <= 1.0]
        s.temp_change_10m = round(s.temperature - old[0], 2) if old and s.temperature is not None else None
        s.dry_mode = dry
        if heater_duty is not None:
            s.heater_pct, s.heater_on = heater_duty, heater_duty > 0
        if humid_on is not None:
            s.humidifier_on = humid_on
        rules = ac.get("rules") or []
        stats["used"] += 1
        key = t.strftime("%m-%d %H:%M")

        # 배기팬
        idx = nearest_step(s.fan_pct)
        tr, hr = ranges_at(s.local_time, p)
        oor = not (tr["min"] <= s.temperature <= tr["max"] and hr["min"] <= s.humidity <= hr["max"])
        want, why, src = server_fan(rules, idx, oor)
        sdir = direction(idx, want, why in FAN_ZERO)
        tdir = labeler.fan_action_of(s, p)
        bucket = "laya" if src == "laya" else "rules"
        if tdir == sdir:
            agree["fan_action"]["match_" + bucket] += 1
        else:
            near = any(abs(s.temperature - x) <= 0.1 + 1e-6 for x in (tr["min"], tr["max"], 25.0, 26.0, 27.0, tr["min"] + 1)) or \
                any(abs(s.humidity - x) <= 0.5 + 1e-6 for x in (hr["min"], hr["max"], 62.0, 65.0, 68.0))
            k = "mismatch_%s_%s" % (bucket, "boundary" if near else "other")
            agree["fan_action"][k] += 1
            conf["fan_action"]["%s→teacher %s (%s)" % (sdir, tdir, why)] += 1
            if len(examples["fan_action"]) < 12 and not near:
                examples["fan_action"].append({"t": key, "T": s.temperature, "H": s.humidity, "fan": s.fan_pct,
                                               "server": sdir, "why": why, "teacher": tdir, "rules": rules})
        # LED (낮 · 서버 문장이 있을 때 = 그 판정에서 바꿈. 없을 때는 60 초 · 적용 대기일 수 있어 따로)
        tl = labeler.light_action_of(s, p)
        sl = server_led(rules)
        if sl is not None:
            agree["light_action"]["match" if tl == sl else "mismatch_changed"] += 1
            if tl != sl:
                conf["light_action"]["%s→teacher %s" % (sl, tl)] += 1
        elif tl in ("increase", "decrease"):
            agree["light_action"]["teacher_move_server_quiet(60 s · 적용 대기 가능)"] += 1
        else:
            agree["light_action"]["match_quiet"] += 1
        # 가습
        if humid_on is not None:
            th = labeler.humidifier_of(s, p)
            shm = server_humid(rules)
            if shm is not None:
                agree["humidifier_action"]["match" if th == shm else "mismatch_changed"] += 1
                if th != shm:
                    conf["humidifier_action"]["%s→teacher %s" % (shm, th)] += 1
            else:
                agree["humidifier_action"]["teacher_%s_server_quiet" % th] += 1
        # 히터 끄는 점 = 교사 sp
        for x in rules:
            if not x.startswith("히터:"):
                continue
            on_why = next((w for w in HEATER_ON_WORDS if w in x), None)
            if on_why:                            # 서버가 켠 판정 → 교사(PWM)는 올림, 이미 100 % 면 그대로
                td = labeler.heater_of(s, p)
                heater_on_check[on_why]["teacher_" + td] += 1
            m = HEATER_OFF_POINT.search(x)
            if not m:
                continue
            lo = ranges_at(s.local_time, p)[0]["min"]
            server_sp = float(m.group("t")) if m.group("t") else lo + float(m.group("m"))
            server_mode = "target" if m.group("t") else ("dry" if m.group("dry") else "base")
            sp, mode = heater_setpoint(s, p)
            ok = abs(sp - server_sp) < 0.01 and mode == server_mode
            sp_check["match" if ok else "mismatch"] += 1
            if not ok and len(sp_ex) < 10:
                sp_ex.append({"t": key, "rule": x, "teacher": [sp, mode], "H": s.humidity, "dry": dry})


    def rate(c, keys):
        n = sum(c.values())
        return round(sum(c[k] for k in keys) / n, 4) if n else None

    fan = agree["fan_action"]
    rep = {"stats": {"records": stats["records"], "used": stats["used"], "skipped": dict(stats["skipped"])},
           "fan_action": {"counts": dict(fan),
                          "agreement_all": rate(fan, [k for k in fan if k.startswith("match")]),
                          "agreement_rules_only": (lambda n: round(fan["match_rules"] / n, 4) if n else None)(
                              fan["match_rules"] + fan["mismatch_rules_boundary"] + fan["mismatch_rules_other"]),
                          "agreement_rules_excl_boundary": (lambda n: round(fan["match_rules"] / n, 4) if n else None)(
                              fan["match_rules"] + fan["mismatch_rules_other"]),
                          "confusion": conf["fan_action"].most_common(15), "examples": examples["fan_action"]},
           "light_action": {"counts": dict(agree["light_action"]), "confusion": conf["light_action"].most_common(8)},
           "humidifier_action": {"counts": dict(agree["humidifier_action"]),
                                 "confusion": conf["humidifier_action"].most_common(8)},
           "heater_setpoint": {"counts": dict(sp_check), "examples": sp_ex},
           "heater_on_reasons": {k: dict(v) for k, v in heater_on_check.items()}}
    txt = json.dumps(rep, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(txt, encoding="utf-8")
    print(txt[:6000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
