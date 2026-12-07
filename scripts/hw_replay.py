# -*- coding: utf-8 -*-
"""
히터 · 가습 재생 점검 (docs/13 §7-1) — DB + 수집기 기록 → 판 6 입력 → r5 로컬 추론 → docs/12 §2 규칙 줄별 비교.

  1) DB 받기 (서버 InfluxDB 를 SSH 로 **읽기만**, 1 분 평균 = api /history 와 같은 집계 + 1 분 마지막 값 = /values 대신)
     python scripts/hw_replay.py fetch --ssh navercube@101.79.21.19 --ssh-bin C:/Windows/System32/OpenSSH/ssh.exe \
         --start 2026-11-29T13:00:00Z --stop 2026-12-06T15:00:00Z --out data/hw/db.csv.gz
  2) 재생
     python scripts/hw_replay.py run --db data/hw/db.csv.gz --shadow data/shadow/naver \
         --from "2026-11-30 00:00" --to "2026-12-06 23:59" --model-dir bundles/2026-12-04_r5 --providers cuda,cpu \
         --counterfactual --out reports/2026-12-06_hw/replay.json --rows data/hw/replay_rows.jsonl

  입력 만들기 (분마다, 수집기 기록 한 줄 = 한 시각)
  · now = 기록 시각. /values 대신 DB 의 그 분 마지막 값(창 끝 = now 를 올린 분), /history 대신 DB 1 분 평균 125 분.
  · 수집기가 실제로 본 값(온도 · 습도 · 조도 · 토양 · LED · 팬 · 펌프 · 데이터 나이 · 급수 횟수 · 보정 여부)은 그 기록을
    그대로 쓴다 — r3 가 본 것과 같은 입력에서 다섯 질문을 비교하려는 것. 그 위에 판 5 · 6 칸(개별 조도계 · 온습도계 수 ·
    히터 · 가습)을 collector.build_snapshot(..., device_fields={"humidifier": "humid"}) 로 채운다.
    `--pure-db` 면 덮어쓰지 않고 DB 로만 만든다(재현 정도 확인용).
  · 반사실(--counterfactual): 같은 분에 히터 · 가습 상태를 넣어 본다 — 꺼짐 30 분 · 꺼짐 2 분 · 켜짐 1 분 · 켜짐 12 분
    (두 장치 같이). 이 행은 히터 · 가습 두 질문만 묻는다.

  비교
  · 히터 · 가습: 모델 최고 답(보정 뒤) ↔ labeler.heater_of_r5 · humidifier_of_r5 (r6 코드에서는 상태 문장이 FEATURE_VERSION 7 이라 r5 재생은 r5 커밋에서), docs/12 §2-1 · 2-2 의 **줄 번호 × 켜짐/꺼짐** 별.
  · 다섯 질문: r5 ↔ 수집기 기록의 r3 답(model.top), r5 ↔ 규칙(재구성 입력의 labeler).
  서버 · 큐브에는 아무것도 보내지 않는다 (fetch 는 influx query 만).
"""
import argparse
import bisect
import csv
import gzip
import io
import json
import subprocess
import sys
import time
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from helpai_decide import calibration as cal                                   # noqa: E402
from helpai_decide import labeler                                              # noqa: E402
from helpai_decide.collector import build_snapshot, history_fields             # noqa: E402
from helpai_decide.features import (HEATER_OFF_ABOVE_MIN_C, HUMIDIFIER_OFF_ABOVE_MIN,  # noqa: E402
                                    HUMIDITY_TOO_WET, SOIL_DEFAULT_AIR, SOIL_DEFAULT_WATER, build_state,
                                    device_hold_active, humidifier_temp_rise, humidity_usable_for_humidifier,
                                    temperature_usable_for_heater)
from helpai_decide.profile import load_profile, normalize_profile, ranges_at  # noqa: E402

KST = timezone(timedelta(hours=9))
UTC = timezone.utc
DEVICE_FIELDS = {"humidifier": "humid"}                    # 펌웨어 1.8.6 보고 이름 (docs/12 §5 단계 9)
OLD5 = ("fan_action", "light_action", "irrigate_now", "plant_stress", "data_suspect")
NEW2 = ("heater_action", "humidifier_action")
MEAN_FIELDS = ("temperature", "humidity", "moisture_pct", "pump", "led1", "fan1", "lux_1", "lux_2", "heater", "humid")
LAST_FIELDS = MEAN_FIELDS + ("lux", "sht45_count", "temp_1", "temp_2", "temp_3", "ads1115_ok")
# 수집기가 본 값 → build_snapshot 의 /values 키
SEEN_VALUES = (("temperature", "temperature"), ("humidity", "humidity"), ("lux", "lux"),
               ("moisture_pct", "soil_moisture"), ("led1", "led_pct"), ("fan1", "fan_pct"))
# 반사실: (이름, 켬?, 마지막 켬 · 끔 뒤 분)
VARIANTS = (("off30", False, 30.0), ("off2", False, 2.0), ("on1", True, 1.0), ("on12", True, 12.0))
CONF_ON, CONF_OFF = 0.9, 0.75                               # docs/13 §4-5 문턱 (켬 · 끔)

FLUX = '''
from(bucket: "{bucket}")
  |> range(start: {start}, stop: {stop})
  |> filter(fn: (r) => r._measurement == "mqtt" and r.cube == "{cube}" and r.kind == "data")
  |> filter(fn: (r) => contains(value: r._field, set: [{fields}]))
  |> group(columns: ["_field"])
  |> aggregateWindow(every: 1m, fn: {fn}, createEmpty: false)
  |> keep(columns: ["_time", "_field", "_value"])
'''


# ───────────────────────────────────────── 규칙 줄 (docs/12 §2)
HEATER_ROWS = {1: "모름", 2: "문 열림", 3: "온도 못 믿음", 4: "최소 유지 3 분", 5: "온도 ≥ 최저 + 1", 6: "온도 < 최저",
               7: "그 밖"}
HUMID_ROWS = {1: "모름", 2: "문 열림", 3: "습도 못 믿음", 4: "습도 ≥ 85 %", 5: "60 분 상승 > 2.5 ℃", 6: "최소 유지 3 분",
              7: "습도 ≥ 최저 + 5", 8: "습도 < 최저", 9: "그 밖"}


def heater_rule(s, p):
    """docs/12 §2-1 — (줄 번호, 답). labeler.heater_of_r5 와 같은 답 (시험이 확인, r6 부터 r5 규칙은 _r5)."""
    if s.heater_on is None:
        return 1, "hold"
    if s.door_open is True:
        return 2, "off" if s.heater_on else "hold"
    if not temperature_usable_for_heater(s):
        return 3, "off" if s.heater_on else "hold"
    if device_hold_active(s.heater_minutes):
        return 4, "hold"
    lo = ranges_at(s.local_time, p)[0]["min"]
    if s.heater_on:
        return (5, "off") if s.temperature >= lo + HEATER_OFF_ABOVE_MIN_C else (7, "hold")
    return (6, "on") if s.temperature < lo else (7, "hold")


def humidifier_rule(s, p):
    """docs/12 §2-2 — (줄 번호, 답). labeler.humidifier_of_r5 와 같은 답."""
    if s.humidifier_on is None:
        return 1, "hold"
    on = s.humidifier_on
    if s.door_open is True:
        return 2, "off" if on else "hold"
    if not humidity_usable_for_humidifier(s):
        return 3, "off" if on else "hold"
    if s.humidity >= HUMIDITY_TOO_WET:
        return 4, "off" if on else "hold"
    if humidifier_temp_rise(s):
        return 5, "off" if on else "hold"
    if device_hold_active(s.humidifier_minutes):
        return 6, "hold"
    lo = ranges_at(s.local_time, p)[1]["min"]
    if on:
        return (7, "off") if s.humidity >= lo + HUMIDIFIER_OFF_ABOVE_MIN else (9, "hold")
    return (8, "on") if s.humidity < lo else (9, "hold")


def row_key(q, s, row):
    on = s.heater_on if q == "heater_action" else s.humidifier_on
    names = HEATER_ROWS if q == "heater_action" else HUMID_ROWS
    state = "모름" if on is None else ("켜짐" if on else "꺼짐")
    return "%d %s · %s" % (row, names[row], state)


def margin_key(q, s, p, label):
    """켬 · 끔 답이 경계에서 얼마나 떨어졌나 — 부드러운 정답 폭(히터 ±0.25 ℃, 가습 ±1 %p) 안/밖. 그 밖 답은 None."""
    if label not in ("on", "off"):
        return None
    if q == "heater_action":
        lo, v, w, unit = ranges_at(s.local_time, p)[0]["min"], s.temperature, 0.25, "℃"
        edge = lo + HEATER_OFF_ABOVE_MIN_C if s.heater_on else lo
    else:
        lo, v, w, unit = ranges_at(s.local_time, p)[1]["min"], s.humidity, 1.0, "%p"
        edge = lo + HUMIDIFIER_OFF_ABOVE_MIN if s.humidifier_on else lo
    if v is None:
        return None
    return "%s · 경계 %g %s %s" % (label, w, unit, "안" if abs(v - edge) <= w else "밖")


def with_devices(s, on, minutes):
    """반사실 — 히터 · 가습을 같은 상태로 넣는다 (문 센서는 없음 그대로)."""
    return replace(s, heater_on=on, heater_minutes=minutes, humidifier_on=on, humidifier_minutes=minutes)


# ───────────────────────────────────────── DB
def parse_raw(text, agg):
    """influx --raw (annotated CSV, 표마다 머리줄) → (utc datetime, agg, field, value)."""
    head = None
    for row in csv.reader(io.StringIO(text)):
        if not row:
            head = None
            continue
        if row[0].startswith("#"):
            continue
        if "_time" in row and "_field" in row:
            head = {k: i for i, k in enumerate(row)}
            continue
        if head is None:
            continue
        try:
            t = datetime.fromisoformat(row[head["_time"]].replace("Z", "+00:00"))
            yield t, agg, row[head["_field"]], float(row[head["_value"]])
        except (ValueError, IndexError, KeyError):
            continue


def run_flux(ssh, flux, ssh_bin="ssh", container="influxdb"):
    cmd = [ssh_bin, "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", ssh,
           "docker exec -i %s influx query --raw -f /dev/stdin | gzip -c" % container]
    r = subprocess.run(cmd, input=flux.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=900)
    if r.returncode != 0:
        raise SystemExit("조회 실패: %s" % r.stderr.decode(errors="replace")[:300])
    return gzip.decompress(r.stdout).decode("utf-8")


def fetch(a):
    q = lambda xs: ", ".join('"%s"' % x for x in xs)
    t0 = datetime.fromisoformat(a.start.replace("Z", "+00:00"))
    stop = datetime.fromisoformat(a.stop.replace("Z", "+00:00"))
    out = []
    while t0 < stop:
        t1 = min(stop, t0 + timedelta(days=2))
        for agg, fields in (("mean", MEAN_FIELDS), ("last", LAST_FIELDS)):
            flux = FLUX.format(bucket=a.bucket, start=t0.isoformat(), stop=t1.isoformat(), cube=a.cube,
                               fields=q(fields), fn=agg)
            out.extend(parse_raw(run_flux(a.ssh, flux, ssh_bin=a.ssh_bin), agg))
        print("  %s ~ %s : 누적 %d 점" % (t0, t1, len(out)), flush=True)
        t0 = t1
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(a.out, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time", "agg", "field", "value"])
        for t, agg, field, v in sorted(out):
            w.writerow([t.isoformat(), agg, field, "%g" % v])
    print("완료: %s (%d 점)" % (a.out, len(out)))


class Db:
    """DB 1 분 값. mean[field] = [(창 끝 utc, 값)] (api /history 와 같은 집계), last[창 끝] = {field: 값}."""

    def __init__(self, rows):
        self.mean = defaultdict(list)
        self.last = defaultdict(dict)
        for t, agg, field, v in rows:
            if agg == "mean":
                self.mean[field].append((t, v))
            else:
                self.last[t][field] = v
        for k in self.mean:
            self.mean[k].sort()
        self._times = {k: [t for t, _ in v] for k, v in self.mean.items()}

    @classmethod
    def read(cls, path):
        op = gzip.open if str(path).endswith(".gz") else open
        with op(path, "rt", newline="", encoding="utf-8") as f:
            rows = [(datetime.fromisoformat(r["time"]), r["agg"], r["field"], float(r["value"]))
                    for r in csv.DictReader(f)]
        return cls(rows)

    @staticmethod
    def window_end(now):
        """now 가 든 1 분 창의 끝 (aggregateWindow 의 _time)."""
        base = now.replace(second=0, microsecond=0)
        return base if base == now else base + timedelta(minutes=1)

    def values_at(self, now):
        """/values 대신 — now 가 든 분의 마지막 값. 그 분이 비었으면 앞 2 분까지."""
        end = self.window_end(now)
        for k in range(3):
            v = self.last.get(end - timedelta(minutes=k))
            if v:
                return dict(v)
        return {}

    def history_rows(self, now, minutes, fields):
        """/history?start=-<minutes>m&every=1m 대신 — 창 끝이 (now − minutes, 창 끝(now)] 인 평균, 마지막 창 시각은 now."""
        lo, end = now - timedelta(minutes=minutes), self.window_end(now)
        out = []
        for f in fields:
            ts = self._times.get(f, [])
            i, j = bisect.bisect_right(ts, lo), bisect.bisect_right(ts, end)
            out.extend({"time": min(t, now).isoformat(), "field": f, "value": v} for t, v in self.mean[f][i:j])
        return out


# ───────────────────────────────────────── 수집기 기록 → Snapshot
def kst(t):
    return datetime.fromisoformat(str(t).replace("Z", "+00:00")).astimezone(KST)


def profile_of(rec, fallback):
    pf = (rec.get("profile") or {}).get("ranges")
    if not pf:
        return fallback
    d = {k: {"min": v[0], "max": v[1]} for k, v in pf.items() if k != "photoperiod"}
    on, off = pf["photoperiod"].split("-")
    d["photoperiod"] = {"on": on, "off": off}
    return normalize_profile(d, (rec.get("profile") or {}).get("crop_id") or "rose")


def inputs_from(rec, db, device_fields=None, window=125, pure_db=False):
    """수집기 기록 한 줄 + DB → build_snapshot 입력 (values, status, auto, history)."""
    now = datetime.fromisoformat(rec["t"].replace("Z", "+00:00")).astimezone(UTC)
    snap = rec.get("snapshot") or {}
    vals = db.values_at(now)
    if "humid" in vals:
        vals["humid"] = vals["humid"] > 0.5                        # api /values 는 bool
    if "pump" in vals:
        vals["pump"] = vals["pump"] > 0
    if "ads1115_ok" in vals:
        vals["ads1115_ok"] = vals["ads1115_ok"] > 0.5
    age = 5.0
    status = {"status": {"air": 20000, "water": 10000}}             # 보정됨으로 (DB 에 status 가 없다)
    auto = {"state": {}}
    if not pure_db:
        for k, sk in SEEN_VALUES:
            if snap.get(sk) is not None:
                vals[k] = snap[sk]
            elif sk in snap:
                vals.pop(k, None)
        if "pump_on" in snap:
            vals["pump"] = bool(snap["pump_on"])
        if "soil_sensor_ok" in snap:
            vals["ads1115_ok"] = bool(snap["soil_sensor_ok"])
        if snap.get("max_data_age_s") is not None:
            age = float(snap["max_data_age_s"])
        sc = snap.get("soil_calibrated", True)
        status = None if sc is None else (
            {"status": {"air": 20000, "water": 10000}} if sc else
            {"status": {"air": SOIL_DEFAULT_AIR, "water": SOIL_DEFAULT_WATER}})
        m = snap.get("minutes_since_irrigation")
        if m is not None:
            auto = {"state": {"pump_last_at": now.timestamp() - float(m) * 60.0,
                              "pump_count": int(snap.get("irrigations_today") or 0)}}
    values = {"values": vals, "seen": now.timestamp() - age}
    hist = db.history_rows(now, window, history_fields(device_fields))
    today = None
    if pure_db or not auto["state"]:
        today = db.history_rows(now, 24 * 60, ("pump",))
    return now, values, status, auto, hist, today


def snapshot_from(rec, db, device_fields=None, pure_db=False):
    """판 6 Snapshot. 수집기가 본 판 4 칸은 기록 그대로(pure_db 가 아니면), 판 5 · 6 칸은 DB 로."""
    now, values, status, auto, hist, today = inputs_from(rec, db, device_fields, pure_db=pure_db)
    s = build_snapshot(now, values, status, auto, hist, today, device_fields)
    if not pure_db:
        snap = rec.get("snapshot") or {}
        keep = {k: v for k, v in snap.items() if k != "local_time" and hasattr(s, k)}
        s = replace(s, **keep)
    return s


def read_shadow(paths, t_from=None, t_to=None):
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if "snapshot" not in r:
                    continue
                t = kst(r["t"])
                if (t_from and t < t_from) or (t_to and t > t_to):
                    continue
                yield r


# ───────────────────────────────────────── 추론
def top_of(p):
    return max(p.items(), key=lambda kv: kv[1])[0] if p else None


class Model:
    def __init__(self, model_dir, providers, questions):
        from helpai_decide.onnx_predictor import OnnxPredictor
        from helpai_decide.predict import normalize_response
        import yaml
        self.pred = OnnxPredictor(model_dir, providers=tuple(providers))
        self.norm = normalize_response
        self.q = questions
        c = yaml.safe_load(open(Path(model_dir) / "calibration.yaml", encoding="utf-8")) or {}
        self.temps = {k: float(v) for k, v in (c.get("temperatures") or {}).items()}
        self.calls, self.seconds = 0, 0.0

    def ask(self, state, names):
        q = {k: self.q[k] for k in names}
        t0 = time.time()
        raw = self.norm(q, self.pred.ask(state, q))
        self.seconds += time.time() - t0
        self.calls += 1
        out = {}
        for k, p in raw.items():
            cp = cal.apply_temperature(p, self.temps.get(k, 1.0))
            out[k] = (top_of(cp), round(max(cp.values()), 4))
        return out


# ───────────────────────────────────────── 집계
class Tally:
    def __init__(self):
        self.n, self.ok = Counter(), Counter()
        self.conf_ok = Counter()            # 맞고 문턱도 넘음 (켬 0.9 · 끔 0.75 · 유지는 문턱 없음)
        self.examples = defaultdict(list)

    def add(self, key, rule, got, conf, example=None, keep=4):
        self.n[key] += 1
        if got == rule:
            self.ok[key] += 1
            if rule == "hold" or conf >= (CONF_ON if rule == "on" else CONF_OFF):
                self.conf_ok[key] += 1
        elif example is not None and len(self.examples[key]) < keep:
            self.examples[key].append(example)

    def table(self):
        return {k: {"n": self.n[k], "agree": self.ok[k], "rate": round(self.ok[k] / self.n[k], 4),
                    "agree_over_threshold": self.conf_ok[k], "examples": self.examples.get(k, [])}
                for k in sorted(self.n, key=lambda x: (int(x.split()[0]) if x.split()[0].isdigit() else 99, x))}

    def total(self):
        n, ok = sum(self.n.values()), sum(self.ok.values())
        return {"n": n, "agree": ok, "rate": round(ok / n, 4) if n else None}


def example_of(rec, s, state, q, rule, got, conf):
    return {"t": kst(rec["t"]).strftime("%m-%d %H:%M"), "temperature": s.temperature, "humidity": s.humidity,
            "temp_change_60m": s.temp_change_60m, "state": state["heater" if q == "heater_action" else "humidifier"],
            "data": state["data"], "rule": rule, "model": got, "conf": conf}


def run(a):
    from helpai_decide.questions import load_questions
    q = load_questions()
    for k in NEW2:
        if k not in q:
            raise SystemExit("질문 판 5 (r5) 가 아니다")
    db = Db.read(a.db)
    paths = sorted(Path(a.shadow).glob("shadow-*.jsonl")) if Path(a.shadow).is_dir() else [Path(a.shadow)]
    t_from = datetime.fromisoformat(a.from_).replace(tzinfo=KST) if a.from_ else None
    t_to = datetime.fromisoformat(a.to).replace(tzinfo=KST) if a.to else None
    model = Model(a.model_dir, a.providers.split(","), q)
    fallback = load_profile()
    base = {k: Tally() for k in NEW2}
    cf = {v[0]: {k: Tally() for k in NEW2} for v in VARIANTS}
    cf_all = {k: Tally() for k in NEW2}
    margin = {k: Tally() for k in NEW2}                       # 반사실 켬 · 끔 행의 경계 거리별 (문턱 통과 보기)
    old = {"r5_vs_r3": Counter(), "r5_vs_rule": Counter(), "r3_vs_rule": Counter(), "rule_rebuilt_vs_logged": Counter(),
           "n": Counter()}
    old_ex = defaultdict(list)
    days = Counter()
    rows_out = open(a.rows, "w", encoding="utf-8") if a.rows else None
    n = 0
    t_start = time.time()
    for rec in read_shadow(paths, t_from, t_to):
        p = profile_of(rec, fallback)
        s = snapshot_from(rec, db, DEVICE_FIELDS, pure_db=a.pure_db)
        st = build_state(s, p)
        got = model.ask(st, list(q))
        day = kst(rec["t"]).strftime("%m-%d")
        days[day] += 1
        rule = {k: labeler.HARD[k][1](s, p) for k in q}
        r3 = ((rec.get("model") or {}).get("top") or {}) if not (rec.get("model") or {}).get("error") else {}
        logged = rec.get("baseline") or {}
        for k in OLD5:
            old["n"][k] += 1
            old["r5_vs_rule"][k] += got[k][0] == rule[k]
            old["rule_rebuilt_vs_logged"][k] += rule[k] == logged.get(k)
            if k in r3:
                old["n"][k + ":r3"] += 1
                old["r5_vs_r3"][k] += got[k][0] == r3[k]
                old["r3_vs_rule"][k] += r3[k] == logged.get(k)
                if got[k][0] != r3[k] and len(old_ex[k]) < 6:
                    old_ex[k].append({"t": kst(rec["t"]).strftime("%m-%d %H:%M"), "r5": got[k], "r3": r3[k],
                                      "rule": rule[k], "logged_rule": logged.get(k), "state": st})
        for k, fn in (("heater_action", heater_rule), ("humidifier_action", humidifier_rule)):
            row, lab = fn(s, p)
            base[k].add(row_key(k, s, row), lab, got[k][0], got[k][1], example_of(rec, s, st, k, lab, *got[k]))
        line = {"t": rec["t"], "kst": kst(rec["t"]).strftime("%m-%d %H:%M"), "rule": rule,
                "r5": {k: list(v) for k, v in got.items()}, "r3": r3, "heater": st["heater"],
                "humidifier": st["humidifier"], "T": s.temperature, "H": s.humidity}
        if a.counterfactual and n % a.cf_every == 0:
            line["cf"] = {}
            for name, on, mins in VARIANTS:
                sv = with_devices(s, on, mins)
                stv = build_state(sv, p)
                gv = model.ask(stv, NEW2)
                line["cf"][name] = {k: list(v) for k, v in gv.items()}
                for k, fn in (("heater_action", heater_rule), ("humidifier_action", humidifier_rule)):
                    row, lab = fn(sv, p)
                    ex = example_of(rec, sv, stv, k, lab, *gv[k])
                    key = row_key(k, sv, row)
                    cf[name][k].add(key, lab, gv[k][0], gv[k][1], ex)
                    cf_all[k].add(key, lab, gv[k][0], gv[k][1], ex)
                    mk = margin_key(k, sv, p, lab)
                    if mk:
                        margin[k].add(mk, lab, gv[k][0], gv[k][1])
        if rows_out:
            rows_out.write(json.dumps(line, ensure_ascii=False) + "\n")
        n += 1
        if n % 500 == 0:
            print("  %d 분 (%s) · 호출 %d · %.0f s" % (n, day, model.calls, time.time() - t_start), flush=True)
    if rows_out:
        rows_out.close()
    rate = lambda c, d: {k: round(c[k] / d[k], 4) if d[k] else None for k in OLD5}
    rep = {
        "model_dir": a.model_dir, "providers": model.pred.providers, "minutes": n, "days": dict(days),
        "calls": model.calls, "seconds": round(model.seconds, 1), "pure_db": a.pure_db,
        "device_fields": DEVICE_FIELDS, "variants": [list(v) for v in VARIANTS] if a.counterfactual else [],
        "cf_every": a.cf_every if a.counterfactual else None,
        "five": {"r5_vs_r3": rate(old["r5_vs_r3"], {k: old["n"][k + ":r3"] for k in OLD5}),
                 "r3_vs_logged_rule": rate(old["r3_vs_rule"], {k: old["n"][k + ":r3"] for k in OLD5}),
                 "r5_vs_rule": rate(old["r5_vs_rule"], old["n"]),
                 "rebuilt_rule_vs_logged_rule": rate(old["rule_rebuilt_vs_logged"], old["n"]),
                 "n": {k: old["n"][k] for k in OLD5}, "n_r3": {k: old["n"][k + ":r3"] for k in OLD5},
                 "r5_r3_differ_examples": dict(old_ex)},
        "base": {k: {"total": base[k].total(), "rows": base[k].table()} for k in NEW2},
    }
    if a.counterfactual:
        rep["counterfactual"] = {k: {"total": cf_all[k].total(), "rows": cf_all[k].table(),
                                     "by_variant": {v: cf[v][k].total() for v in cf},
                                     "margin": margin[k].table()} for k in NEW2}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(markdown(rep))
    return rep


# ───────────────────────────────────────── 표
def markdown(rep):
    L = ["재생 %d 분 · 호출 %d · %s" % (rep["minutes"], rep["calls"], ",".join(rep["providers"]))]
    f = rep["five"]
    L.append("\n| 질문 | r5 ↔ r3(기록) | r3 ↔ 규칙(기록) | r5 ↔ 규칙(재구성) | 규칙 재구성 ↔ 기록 |")
    L.append("|---|---|---|---|---|")
    for k in OLD5:
        L.append("| %s | %s | %s | %s | %s |" % (k, f["r5_vs_r3"][k], f["r3_vs_logged_rule"][k], f["r5_vs_rule"][k],
                                               f["rebuilt_rule_vs_logged_rule"][k]))
    for title, part in (("실제 상태", rep["base"]), ("반사실", rep.get("counterfactual") or {})):
        for k, v in part.items():
            L.append("\n%s · %s — 전체 %s / %s = %s" % (title, k, v["total"]["agree"], v["total"]["n"], v["total"]["rate"]))
            L.append("| 줄 · 상태 | 행 | 일치 | 일치율 | 일치 + 문턱 |")
            L.append("|---|---|---|---|---|")
            for key, r in v["rows"].items():
                L.append("| %s | %d | %d | %.4f | %d |" % (key, r["n"], r["agree"], r["rate"], r["agree_over_threshold"]))
    for k, v in (rep.get("counterfactual") or {}).items():
        L.append("\n반사실 · %s — 켬 · 끔 답의 경계 거리별 (문턱: 켬 %.2f · 끔 %.2f)" % (k, CONF_ON, CONF_OFF))
        L.append("| 답 · 경계 | 행 | 일치 | 일치 + 문턱 |")
        L.append("|---|---|---|---|")
        for key, r in v["margin"].items():
            L.append("| %s | %d | %d | %d |" % (key, r["n"], r["agree"], r["agree_over_threshold"]))
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="서버 InfluxDB → 1 분 평균 · 마지막 값 (읽기만)")
    f.add_argument("--ssh", required=True)
    f.add_argument("--ssh-bin", default="ssh")
    f.add_argument("--start", required=True)
    f.add_argument("--stop", required=True)
    f.add_argument("--out", required=True)
    f.add_argument("--bucket", default="sensors")
    f.add_argument("--cube", default="CUBE001")
    r = sub.add_parser("run", help="재생 · 비교")
    r.add_argument("--db", required=True)
    r.add_argument("--shadow", required=True, help="수집기 기록 파일 또는 폴더 (shadow-*.jsonl)")
    r.add_argument("--from", dest="from_", help="KST 'YYYY-MM-DD HH:MM'")
    r.add_argument("--to", help="KST")
    r.add_argument("--model-dir", required=True)
    r.add_argument("--providers", default="cuda,cpu")
    r.add_argument("--counterfactual", action="store_true")
    r.add_argument("--cf-every", type=int, default=1, help="반사실을 몇 분마다 (1 = 매 분)")
    r.add_argument("--pure-db", action="store_true", help="수집기가 본 값으로 덮지 않고 DB 로만")
    r.add_argument("--out", required=True)
    r.add_argument("--rows", help="분마다 결과 jsonl (data/ 아래 — 저장소에 넣지 않음)")
    a = ap.parse_args(argv)
    if a.cmd == "fetch":
        fetch(a)
    else:
        run(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
