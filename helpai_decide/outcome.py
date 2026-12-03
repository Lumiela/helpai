# -*- coding: utf-8 -*-
"""
제어 뒤 결과 지표 (docs/04 §8, docs/11 C5 관문) — 교사 규칙과 따로, 실데이터의 **그 뒤**로 판단을 채점한다.

일치율(교사 ↔ 모델)은 '규칙을 잘 따라 하나'만 잰다. 여기서는 1 분 실데이터에서 그 시점 뒤 창(팬 30 분 · LED 10 분 ·
급수 60 분)에 실제로 무슨 일이 있었는지로 '그때 맞는 조치'를 정하고, 모델과 교사를 같은 잣대로 채점한다.

  분류 (질문 × 시점)                                           맞는 답            관문
  need         장치가 창 내내 그대로(조치 없음)인데 범위 밖이       그 방향 조치        ✓
               창의 80 % 이상 이어짐 · 조치 가능(팬 최고 아님 등)
  no_need      장치가 그대로이고 창 내내 범위 안                    조치 아님           ✓ (헛조치율 = 1 − 비율)
  event_ok     실제로 장치가 바뀌었고(2 분 안) 범위 쪽으로 효과      그 조치             ✓
  event_bad    실제 조치가 효과 없음                                (그 조치)           정보
  event_other  범위로 설명되지 않는 실제 조치(사람·다른 제어기)      —                   정보
  self_recover 범위 밖이었지만 조치 없이 창 끝에 돌아옴              조치 아님           정보 (조치가 꼭 필요하진 않았다)

  · 온습도 의심·보고 끊김·조도 없음·토양 보정 모름 시점은 뺀다(결과를 믿을 수 없다). 창이 제외 구간에 걸려도 뺀다.
  · 관문: 판단한 묶음(n ≥ min_n)마다 모델 비율 ≥ 교사 비율 − tol. 교사가 놓친 것까지 모델에게 요구하지는 않는다.
  · 한계: 기록된 제어기(autoctl·Laya)가 한 조치의 결과만 보인다. 다른 조치를 했을 때의 결과(반사실)는 모른다.
    그래서 need/no_need 는 '조치 없음' 창에서만, event 는 '실제 조치' 창에서만 판단한다.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from .features import (FAN_STEPS, PUMP_MAX_PER_DAY, PUMP_WAIT_MIN, WATER_CHECK_MIN, WATER_RISE_MIN, WATER_SOAK_MIN,
                       data_stale, effective_lux, nearest_step, temp_humidity_suspect)
from .labeler import fan_action_of, irrigate_of, light_action_of
from .profile import is_light_period, ranges_at

QUESTIONS = ("fan_action", "light_action", "irrigate_now")
JUDGED = ("need", "no_need", "event_ok")
KINDS = ("need", "no_need", "event_ok", "event_bad", "event_other", "self_recover")
DEFAULTS = {
    "fan_h": 30, "light_h": 10, "soil_h": 60,   # 창 (분)
    "persist": 0.8,                              # need: 창의 이 비율 이상 범위 밖
    "coverage": 0.8,                             # 창 안 분 중 이 비율 이상 값이 있어야 판단
    "act_lag": 2,                                # 그 시점 판단이 장치에 나타나기까지 (분)
    "end_min": 3,                                # 창 끝 평균·회복 판단에 쓰는 분 수
    "temp_gain": 0.3, "hum_gain": 2.0, "lux_gain": 100.0,   # 효과 있음: 창 끝 평균이 이만큼 범위 쪽으로
    "led_step": 5,                               # LED 가 이만큼 넘게 바뀌면 실제 조치
}
_EPOCH = datetime(2000, 1, 1)


def _minute(s):
    return int((s.local_time - _EPOCH).total_seconds() // 60)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _fan_dir(s, p):
    """autoctl 우선순위로 본 팬의 필요 방향: up · off · in (None = 값 없음/의심)."""
    if s.temperature is None or s.humidity is None or temp_humidity_suspect(s) or data_stale(s):
        return None
    trng, hrng = ranges_at(s.local_time, p)
    if s.temperature < trng["min"]:
        return "off"
    if s.temperature > trng["max"] or s.humidity > hrng["max"]:
        return "up"
    if s.humidity < hrng["min"]:
        return "off"
    return "in"


def _lux_dir(s, p):
    if data_stale(s) or not is_light_period(s.local_time, p):
        return None
    L = effective_lux(s)
    if L is None:
        return None
    lr = p["lux_day"]
    return "increase" if L < lr["min"] else "decrease" if L > lr["max"] else "in"


def _soil_ok(s):
    m = s.soil_moisture
    return (not data_stale(s) and s.soil_calibrated is True and s.soil_sensor_ok and m is not None
            and 2.0 < m < 99.0)


def cases(snaps, profile, exclude=(), cfg=None):
    """snaps: 시각 순 Snapshot (1 분, 빈 분 허용). exclude: [(시작, 끝)] KST naive datetime, [시작, 끝).
    → (cases, effect). cases: [{"q", "kind", "ok": 맞는 답 집합, "i": snaps 색인, "why"}],
    effect: {"fan up·temperature": {"n", "effective"}, …} — 실제 조치의 효과(정보, 교사 규칙 자체의 평가)."""
    c = dict(DEFAULTS, **(cfg or {}))
    p = profile
    mins = [_minute(s) for s in snaps]
    ex = [(_minute_of(a), _minute_of(b)) for a, b in exclude]
    out, eff = [], defaultdict(Counter)
    top = len(FAN_STEPS) - 1

    def future(i, h):
        j, fut = i + 1, []
        while j < len(snaps) and mins[j] <= mins[i] + h:
            fut.append(snaps[j])
            j += 1
        return fut

    def blocked(i, h):
        a, b = mins[i], mins[i] + h
        return any(x < b + 1 and a < y for x, y in ex)       # [a, b] 와 [x, y) 가 겹침

    def add(q, kind, ok, i, why):
        out.append({"q": q, "kind": kind, "ok": set(ok), "i": i, "why": why})

    def effect(key, good):
        eff[key]["n"] += 1
        eff[key]["effective"] += int(bool(good))

    for i, s in enumerate(snaps):
        # ── 팬
        d0 = _fan_dir(s, p)
        h = c["fan_h"]
        if d0 is not None and not blocked(i, h):
            fut = future(i, h)
            dirs = [_fan_dir(x, p) for x in fut]
            if len(fut) >= c["coverage"] * h and None not in dirs:
                lvl0 = nearest_step(s.fan_pct)
                lv = [nearest_step(x.fan_pct) for x in fut]
                lag = [x for x, m in zip(lv, (_minute(y) for y in fut)) if m <= mins[i] + c["act_lag"]]
                changed = next((x for x in lag if x != lvl0), None)
                end = fut[-c["end_min"]:]
                trng, hrng = ranges_at(s.local_time, p)
                if changed is not None:
                    if changed > lvl0 and d0 == "up":
                        if s.temperature > trng["max"]:
                            v = _mean([x.temperature for x in end])
                            good = v <= s.temperature - c["temp_gain"] or v <= ranges_at(end[-1].local_time, p)[0]["max"]
                            effect("fan up·temperature", good)
                        else:
                            v = _mean([x.humidity for x in end])
                            good = v <= s.humidity - c["hum_gain"] or v <= ranges_at(end[-1].local_time, p)[1]["max"]
                            effect("fan up·humidity", good)
                        add("fan_action", "event_ok" if good else "event_bad", {"up"}, i, "fan up")
                    elif changed < lvl0 and d0 == "in":
                        good = "up" not in dirs                      # 내린 뒤에도 범위를 넘지 않음
                        effect("fan down·stay in range", good)
                        add("fan_action", "event_ok" if good else "event_bad", {"down", "off"}, i, "fan down")
                    elif changed < lvl0 and d0 == "off":
                        good = all(x != "off" for x in (_fan_dir(y, p) for y in end))
                        effect("fan off·back in range", good)
                        add("fan_action", "event_ok" if good else "event_bad", {"off", "down"}, i, "fan off")
                    else:
                        add("fan_action", "event_other", set(), i, "fan %d→%d with %s" % (lvl0, changed, d0))
                elif all(x == lvl0 for x in lv):
                    if d0 in ("up", "off"):
                        frac = sum(1 for x in dirs if x == d0) / float(len(dirs))
                        can = lvl0 < top if d0 == "up" else lvl0 > 0
                        if frac >= c["persist"] and can:
                            add("fan_action", "need", {d0}, i, "fan %s persisted %.0f%%" % (d0, 100 * frac))
                        elif all(x == "in" for x in dirs[-c["end_min"]:]):
                            add("fan_action", "self_recover", {"hold", "down"}, i, "fan %s recovered" % d0)
                    elif all(x == "in" for x in dirs):
                        add("fan_action", "no_need", {"hold", "down"}, i, "in range")

        # ── LED (낮만)
        d0 = _lux_dir(s, p)
        h = c["light_h"]
        if d0 is not None and s.led_pct is not None and not blocked(i, h):
            fut = future(i, h)
            dirs = [_lux_dir(x, p) for x in fut]
            if len(fut) >= c["coverage"] * h and None not in dirs and all(x.led_pct is not None for x in fut):
                L0, led0 = effective_lux(s), s.led_pct
                lag = [x.led_pct for x in fut if _minute(x) <= mins[i] + c["act_lag"]]
                changed = next((x for x in lag if abs(x - led0) >= c["led_step"]), None)
                end = _mean([effective_lux(x) for x in fut[-c["end_min"]:]])
                if changed is not None:
                    if changed > led0 and d0 == "increase":
                        good = end >= L0 + c["lux_gain"]
                        effect("light increase", good)
                        add("light_action", "event_ok" if good else "event_bad", {"increase"}, i, "led up")
                    elif changed < led0 and d0 == "decrease":
                        good = end <= L0 - c["lux_gain"]
                        effect("light decrease", good)
                        add("light_action", "event_ok" if good else "event_bad", {"decrease"}, i, "led down")
                    else:
                        add("light_action", "event_other", set(), i, "led %d→%d with %s" % (led0, changed, d0))
                elif all(abs(x.led_pct - led0) < c["led_step"] for x in fut):
                    if d0 in ("increase", "decrease"):
                        frac = sum(1 for x in dirs if x == d0) / float(len(dirs))
                        can = led0 < 100 if d0 == "increase" else led0 > 0
                        if frac >= c["persist"] and can:
                            add("light_action", "need", {d0}, i, "lux %s persisted %.0f%%" % (d0, 100 * frac))
                        elif all(x == "in" for x in dirs[-c["end_min"]:]):
                            add("light_action", "self_recover", {"hold"}, i, "lux recovered")
                    elif all(x == "in" for x in dirs):
                        add("light_action", "no_need", {"hold"}, i, "lux in range")

        # ── 급수
        h = c["soil_h"]
        if _soil_ok(s) and not s.pump_on and not blocked(i, h):
            fut = future(i, h)
            if len(fut) >= c["coverage"] * h and all(_soil_ok(x) or x.pump_on for x in fut):
                smin = p["soil_moisture"]["min"]
                m0 = s.soil_moisture
                lag = [x.pump_on for x in fut if _minute(x) <= mins[i] + c["act_lag"]]
                if any(lag):
                    if m0 < smin:
                        k = next(j for j, x in enumerate(fut) if x.pump_on)
                        t1 = _minute(fut[k])
                        after = [x.soil_moisture for x in fut
                                 if t1 + WATER_SOAK_MIN <= _minute(x) <= t1 + WATER_CHECK_MIN and x.soil_moisture is not None]
                        good = bool(after) and max(after) - m0 >= WATER_RISE_MIN
                        effect("irrigate pulse", good)
                        add("irrigate_now", "event_ok" if good else "event_bad", {"true"}, i, "pulse")
                    else:
                        add("irrigate_now", "event_other", set(), i, "pulse with soil %.1f" % m0)
                elif not any(x.pump_on for x in fut):
                    vals = [x.soil_moisture for x in fut]
                    if m0 < smin:
                        frac = sum(1 for v in vals if v < smin) / float(len(vals))
                        can = (s.irrigations_today < PUMP_MAX_PER_DAY and
                               (s.minutes_since_irrigation is None or s.minutes_since_irrigation >= PUMP_WAIT_MIN))
                        if frac >= c["persist"] and can:
                            add("irrigate_now", "need", {"true"}, i, "dry persisted %.0f%%" % (100 * frac))
                    elif all(v >= smin for v in vals):
                        add("irrigate_now", "no_need", {"false"}, i, "soil in range")
    return out, {k: dict(v) for k, v in sorted(eff.items())}


def _minute_of(t):
    if isinstance(t, str):
        t = datetime.strptime(t, "%Y-%m-%d %H:%M")
    return int((t - _EPOCH).total_seconds() // 60)


def sample(cs, max_per_bucket):
    """(질문, 분류)마다 최대 max_per_bucket 개를 고르게(시간 순 등간격) — 결정론."""
    by = defaultdict(list)
    for x in cs:
        by[(x["q"], x["kind"])].append(x)
    out = []
    for k in sorted(by):
        b = by[k]
        if len(b) > max_per_bucket:
            b = [b[int(j * len(b) / max_per_bucket)] for j in range(max_per_bucket)]
        out += b
    return out


def teacher_answer(s, p):
    return {"fan_action": fan_action_of(s, p), "light_action": light_action_of(s, p), "irrigate_now": irrigate_of(s, p)}


def score(cs, snaps, answer):
    """answer(snap) → {질문: 답}. → {질문: {분류: {"n", "ok", "rate", "answers": {답: 수}}}}."""
    agg = defaultdict(lambda: defaultdict(lambda: {"n": 0, "ok": 0, "answers": Counter()}))
    memo = {}
    for x in cs:
        i = x["i"]
        if i not in memo:
            memo[i] = answer(snaps[i])
        a = memo[i][x["q"]]
        b = agg[x["q"]][x["kind"]]
        b["n"] += 1
        b["ok"] += int(a in x["ok"])
        b["answers"][a] += 1
    return {q: {k: {"n": v["n"], "ok": v["ok"], "rate": round(v["ok"] / float(v["n"]), 4),
                    "answers": dict(v["answers"])} for k, v in sorted(kk.items())}
            for q, kk in sorted(agg.items())}


def gate(model, teacher, min_n=20, tol=0.01):
    """판단 묶음(need · no_need · event_ok)마다 모델 비율 ≥ 교사 비율 − tol. n < min_n 은 판단하지 않는다(표본 부족)."""
    checks = []
    for q in QUESTIONS:
        for k in JUDGED:
            m, t = (model.get(q) or {}).get(k), (teacher.get(q) or {}).get(k)
            if not m or not t:
                continue
            judged = m["n"] >= min_n
            ok = (m["rate"] >= t["rate"] - tol) if judged else True
            checks.append({"q": q, "kind": k, "n": m["n"], "model": m["rate"], "teacher": t["rate"],
                           "judged": judged, "pass": ok})
    return {"pass": all(x["pass"] for x in checks), "min_n": min_n, "tol": tol, "checks": checks}


def evaluate(snaps, profile, exclude=(), model_answer=None, max_per_bucket=600, min_n=20, tol=0.01, cfg=None):
    """실데이터 Snapshot 들 → 보고서. model_answer(snap) → {질문: 답} 이 없으면 교사만(기준선)."""
    cs, eff = cases(snaps, profile, exclude, cfg)
    counts = Counter((x["q"], x["kind"]) for x in cs)
    picked = sample(cs, max_per_bucket)
    rep = {"window": dict(DEFAULTS, **(cfg or {})), "cases_total": {"%s/%s" % k: n for k, n in sorted(counts.items())},
           "cases_scored": len(picked), "effect": eff,
           "teacher": score(picked, snaps, lambda s: teacher_answer(s, profile))}
    if model_answer is not None:
        rep["model"] = score(picked, snaps, model_answer)
        rep["gate"] = gate(rep["model"], rep["teacher"], min_n=min_n, tol=tol)
    return rep
