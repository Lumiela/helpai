# -*- coding: utf-8 -*-
"""
shadow 수집기 — 젯슨에서 1 분마다 서버 api 를 **읽기만** 하고, 모델 답과 autoctl 기준 판단을 나란히 기록한다.

    서버 api (읽기 전용 GET 4 개, 소유자 토큰)
      /i/{iid}/cubes/{sn}/values    지금 센서·출력값, seen(epoch)
      /i/{iid}/cubes/{sn}/status    토양 보정값 air·water
      /i/{iid}/cubes/{sn}/auto      autoctl 상태(enabled·rules·alerts·last_action·pump_count·pump_last_at)
      /i/{iid}/cubes/{sn}/history   최근 125 분(추세·고착·급수 후 수분·온도 이상 맥락, LED·팬 포함) + 오늘 펌프(autoctl 기록이 없을 때)
    → Snapshot → state(features.py) → laya-edge /v1/systemone → 묶음 calibration.yaml 적용
    → 기준 판단(labeler.HARD = autoctl 규칙) 과 함께 <log_dir>/shadow-YYYY-MM-DD.jsonl (KST 날짜)

작물 범위 (2026-12-03): /auto 응답의 crop(서버가 Supabase crops 표에서 300 초마다 읽어 검사한 값)을 쓴다.
  서버에서 범위를 바꾸면 이미지를 다시 만들지 않아도 상태 문장·기준 판단이 따라간다.
  crop 이 없거나 잘못되면 그 큐브의 마지막 서버 범위, 그것도 없으면 profiles/crops.json(--profile).
  profile_source: file (또는 COLLECTOR_PROFILE_SOURCE=file) 이면 예전처럼 파일만. 기록의 profile 칸에 출처·범위를 남긴다.

★ 명령을 보내는 코드는 없다. ApiClient 는 GET 만, 경로 끝은 values·status·auto·history 만 허용한다.
  autoctl 이 켜진 큐브에 제어 라우트로 명령을 보내면 사람 조작으로 처리돼 autoctl 이 꺼진다(docs/05 §7).

인증: 서버는 Supabase 로그인 토큰(JWT, 보통 1 시간)을 받는다. 서비스 토큰이 따로 없어서
  auth.mode = supabase_refresh  — refresh token 으로 access token 을 스스로 갱신(새 refresh token 은 파일에 저장, 0600)
  auth.mode = static            — 환경변수의 Bearer 토큰 그대로(시험·짧은 확인용)
  auth.mode = none              — 서버가 AUTH_MODE=off 일 때만
토큰 값은 절대 기록·출력하지 않는다.
"""
import base64
import json
import os
import signal
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from . import calibration as cal
from . import labeler
from .features import (FEATURE_VERSION, HEATER_FORECAST_MIN, PUMP_WAIT_MIN, SP_MODES, Snapshot, build_state, lux_stuck,
                       minutes_since_pulse, sensor_stuck, soil_calibrated_from_status, temp_context)
from .predict import HttpPredictor, normalize_response
from .profile import normalize_profile, summary as profile_summary
from .questions import load_questions, questions_sha256

KST = timezone(timedelta(hours=9))
UTC = timezone.utc
ALLOWED_LEAVES = ("values", "status", "auto", "history")
HISTORY_FIELDS = ("temperature", "humidity", "moisture_pct", "pump", "led1", "fan1",   # led1·fan1: 장치 변화 무반응 (FEATURE_VERSION 4)
                  "lux_1", "lux_2")                                                    # 조도계 멈춤 (FEATURE_VERSION 5) — api 상한 12 필드
LUX_KEYS = ("lux_1", "lux_2", "lux_3", "lux_4")      # 펌웨어 보고에 칸이 있으면(값이 null 이어도) 달린 조도계
SHT_KEYS = ("temp_1", "temp_2", "temp_3")
CONTEXT_FIELDS = ("temperature", "humidity", "led1", "fan1")                          # features.temp_context 의 순서
# 히터 · 가습 · 문 (FEATURE_VERSION 6, r5 · docs/12 §1 P3) — 보고 칸 이름. 펌웨어 이름이 다르면 설정 device_fields 로 맞춘다.
# 값은 true/false · 0/1 · 출력(W) 모두 0.5 보다 크면 켬 · 열림. 칸이 없으면 None(모름).
# r6 (FEATURE_VERSION 7): 내부 순환팬 circulation — 펌웨어 이름이 정해지기 전이라 기본은 빈 값(모름). 정해지면 설정 ·
#   COLLECTOR_DEVICE_FIELDS 로 'circulation=<이름>' (docs/18 §2-5, 입력으로만).
DEVICE_FIELDS = {"heater": "heater", "humidifier": "humidifier", "door": "door_open", "circulation": ""}
API_HISTORY_MAX_FIELDS = 12


def history_fields(device_fields=None):
    """이력으로 받을 필드 — 기본 + 히터 · 가습 · 순환팬(마지막 켬 · 끔 뒤 분). api 상한 12."""
    d = dict(DEVICE_FIELDS, **(device_fields or {}))
    out = tuple(HISTORY_FIELDS) + tuple(x for x in (d["heater"], d["humidifier"], d.get("circulation"))
                                        if x and x not in HISTORY_FIELDS)
    if len(out) > API_HISTORY_MAX_FIELDS:
        raise ValueError("이력 필드 %d 개 > api 상한 %d" % (len(out), API_HISTORY_MAX_FIELDS))
    return out


def _on(v):
    """보고 값 → 켬(True) · 끔(False) · 모름(None)."""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v) > 0.5
    return None


def _pct(v):
    """히터 보고 값 → 출력 % (0 ~ 100). true/false 는 100 · 0, 숫자는 그대로(0 ~ 100 으로 자름). 모르면 None."""
    if isinstance(v, bool):
        return 100.0 if v else 0.0
    if isinstance(v, (int, float)):
        return max(0.0, min(100.0, float(v)))
    return None


def _numv(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _boolv(v):
    return v if isinstance(v, bool) else None


def temp_change_minutes(series, now, current, minutes=HEATER_FORECAST_MIN):
    """지금 온도 − minutes 분 전 온도 (1 분 이력에서 minutes ± 1 분 안의 가장 가까운 점). 못 구하면 None.
    서버 0.9.30 의 heater.d10 이 없을 때의 대체 (docs/19 §2)."""
    if current is None or not series:
        return None
    best = None
    for t, v in series:
        m = (now - t).total_seconds() / 60.0
        if abs(m - minutes) <= 1.0 and (best is None or abs(m - minutes) < best[0]):
            best = (abs(m - minutes), v)
    return None if best is None else round(current - best[1], 2)


def _minutes_since_change(series, now, current):
    """1 분 이력에서 지금 상태(current)와 다른 마지막 점 다음 점까지의 분. 창 안에서 바뀐 적 없으면 None."""
    if current is None or not series:
        return None
    pts = [(t, v > 0.5) for t, v in series if t <= now]
    for i in range(len(pts) - 1, -1, -1):
        if pts[i][1] != current:
            t_after = pts[i + 1][0] if i + 1 < len(pts) else now
            return round(max(0.0, (now - t_after).total_seconds() / 60.0), 1)
    return None


# ───────────────────────────────────────── 인증
class AuthError(Exception):
    pass


def _jwt_exp(token):
    """서명 검증 없이 exp 만 읽는다(갱신 시점 판단용). 못 읽으면 None."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload)).get("exp"))
    except Exception:
        return None


class TokenProvider:
    def __init__(self, cfg, env=os.environ, opener=None, clock=time.time):
        self.mode = (cfg or {}).get("mode", "supabase_refresh")
        self.cfg = cfg or {}
        self.env = env
        self.clock = clock
        self.opener = opener or urllib.request.urlopen
        self._access = None
        self._exp = 0.0

    def _refresh_token(self):
        f = self.cfg.get("refresh_token_file")
        if f and Path(f).exists():
            t = Path(f).read_text(encoding="utf-8").strip()
            if t:
                return t
        t = self.env.get(self.cfg.get("refresh_token_env", "SUPABASE_REFRESH_TOKEN"), "").strip()
        if not t:
            raise AuthError("refresh token 이 없다 — 환경변수 %s 또는 파일 %s"
                            % (self.cfg.get("refresh_token_env", "SUPABASE_REFRESH_TOKEN"), f))
        return t

    def _save_refresh_token(self, token):
        f = self.cfg.get("refresh_token_file")
        if not f:
            return
        p = Path(f)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(token, encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, p)

    def _refresh(self):
        url = self.env.get(self.cfg.get("supabase_url_env", "SUPABASE_URL"), "").rstrip("/")
        key = self.env.get(self.cfg.get("anon_key_env", "SUPABASE_ANON_KEY"), "")
        if not url or not key:
            raise AuthError("SUPABASE_URL·SUPABASE_ANON_KEY 환경변수가 필요하다")
        body = json.dumps({"refresh_token": self._refresh_token()}).encode()
        req = urllib.request.Request(url + "/auth/v1/token?grant_type=refresh_token", data=body, method="POST",
                                     headers={"apikey": key, "Content-Type": "application/json"})
        try:
            with self.opener(req, timeout=15) as r:
                d = json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            raise AuthError("토큰 갱신 실패 HTTP %d — refresh token 이 만료·재사용됐을 수 있다(매뉴얼 03 §5)" % e.code)
        except (urllib.error.URLError, OSError) as e:
            raise AuthError("토큰 갱신 실패: %s" % e.__class__.__name__)
        if not d.get("access_token"):
            raise AuthError("토큰 갱신 응답에 access_token 이 없다")
        if d.get("refresh_token"):
            self._save_refresh_token(d["refresh_token"])        # Supabase refresh token 은 1 회용 — 새 것을 저장
        self._access = d["access_token"]
        self._exp = _jwt_exp(self._access) or (self.clock() + float(d.get("expires_in", 3600)))

    def header(self):
        if self.mode == "none":
            return None
        if self.mode == "static":
            t = self.env.get(self.cfg.get("static_token_env", "HELPAI_TOKEN"), "").strip()
            if not t:
                raise AuthError("환경변수 %s 에 토큰이 없다" % self.cfg.get("static_token_env", "HELPAI_TOKEN"))
            return "Bearer " + t
        if self._access is None or self.clock() > self._exp - 120:
            self._refresh()
        return "Bearer " + self._access

    def invalidate(self):
        self._access, self._exp = None, 0.0


# ───────────────────────────────────────── 서버 api (읽기 전용)
class ApiError(Exception):
    def __init__(self, status, detail=""):
        super().__init__("HTTP %s %s" % (status, detail))
        self.status = status
        self.detail = detail


class ApiClient:
    """GET 만 한다. 제어·설정 경로는 만들 수 없다."""

    def __init__(self, base_url, instance, tokens, timeout=10.0, opener=None):
        if not instance:
            raise ValueError("api.instance(인스턴스 ID)가 필요하다 — configs/collector.yaml 또는 COLLECTOR_INSTANCE")
        self.base = base_url.rstrip("/")
        self.iid = instance
        self.tokens = tokens
        self.timeout = timeout
        self.opener = opener or urllib.request.urlopen

    def url(self, sn, leaf, params=None):
        if leaf not in ALLOWED_LEAVES:
            raise ValueError("읽기 전용 수집기: %r 경로는 허용하지 않는다" % leaf)
        u = "%s/i/%s/cubes/%s/%s" % (self.base, urllib.parse.quote(self.iid, safe=""),
                                     urllib.parse.quote(sn, safe=""), leaf)
        if params:
            u += "?" + urllib.parse.urlencode(params)
        return u

    def get(self, sn, leaf, params=None, _retry=True):
        req = urllib.request.Request(self.url(sn, leaf, params), method="GET")
        h = self.tokens.header()
        if h:
            req.add_header("Authorization", h)
        try:
            with self.opener(req, timeout=self.timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = json.loads(e.read().decode()).get("detail", "")
            except Exception:
                pass
            finally:
                e.close()
            if e.code == 401 and _retry:
                self.tokens.invalidate()                         # 만료 직전 경계 — 한 번만 다시
                return self.get(sn, leaf, params, _retry=False)
            raise ApiError(e.code, str(detail)[:200])
        except (urllib.error.URLError, OSError) as e:
            raise ApiError("network", e.__class__.__name__)


# ───────────────────────────────────────── 이력 → 맥락
def _series(rows):
    out = {}
    for r in rows or []:
        try:
            t = datetime.fromisoformat(str(r["time"]).replace("Z", "+00:00"))
            v = r["value"]
        except (KeyError, ValueError):
            continue
        if isinstance(v, bool):
            v = 1.0 if v else 0.0
        if isinstance(v, (int, float)):
            out.setdefault(r["field"], []).append((t, float(v)))
    for k in out:
        out[k].sort()
    return out


def _trend(series, now, minutes=30):
    if not series:
        return None
    cutoff = now - timedelta(minutes=minutes)
    old = next((v for t, v in series if t >= cutoff), None)
    return None if old is None else round(series[-1][1] - old, 2)


def _window(series, now, minutes=30):
    return [v for t, v in series if t >= now - timedelta(minutes=minutes)]


def _pulse_edges(pump_series):
    """펌프 0→양수 전환 시각들 (받은 구간 전체 — 어제 늦은 급수도 포함)."""
    edges, prev = [], 0.0
    for t, v in pump_series:
        if v > 0 and prev <= 0:
            edges.append(t)
        prev = v
    return edges


def pump_history_minutes(now):
    """급수 이력을 받을 구간(분): 오늘 KST 0 시부터, 그리고 자정을 넘는 재급수 대기를 보려고 최소 60 분 + 1."""
    local = now.astimezone(KST)
    mins = int((local - local.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds() // 60) + 1
    return max(mins, int(PUMP_WAIT_MIN) + 1)


def _context_points(hist, now, current):
    """이력(1 분 평균) + 지금 값 → features.temp_context 입력 {분 전: (온도, 습도, LED, 팬)}. 지금(0 분)은 values 값."""
    pts = {}
    for i, f in enumerate(CONTEXT_FIELDS):
        for t, v in hist.get(f, []):
            k = int(round((now - t).total_seconds() / 60.0))
            if k >= 0:
                pts.setdefault(k, [None] * len(CONTEXT_FIELDS))[i] = v
    for i, f in enumerate(CONTEXT_FIELDS):
        if current.get(f) is not None:
            pts.setdefault(0, [None] * len(CONTEXT_FIELDS))[i] = current[f]
    return {k: tuple(v) for k, v in pts.items()}


def _value_before(series, t):
    vals = [v for tt, v in series if tt <= t]
    return vals[-1] if vals else None


def build_snapshot(now, values_resp, status_resp, auto_resp, history_rows, today_pump_rows=None, device_fields=None):
    # today_pump_rows: pump_history_minutes(now) 구간의 펌프 이력 (오늘 + 최소 61 분)
    """서버 응답 → Snapshot. now 는 UTC aware datetime. 어떤 응답이 없어도(None) 만들 수 있는 만큼 만든다."""
    v = (values_resp or {}).get("values") or {}
    seen = (values_resp or {}).get("seen")
    num = lambda k: float(v[k]) if isinstance(v.get(k), (int, float)) and not isinstance(v.get(k), bool) else None
    st = (status_resp or {}).get("status") or {}
    cal_ok = soil_calibrated_from_status(st.get("air"), st.get("water")) if st else None
    hist = _series(history_rows)
    state = (auto_resp or {}).get("state") or {}
    local = now.astimezone(KST)

    # 하루 횟수는 KST 날짜로, 재급수 대기는 날짜와 상관없이 (autoctl: now - pump_last_at < 60 분)
    count, last_pulse = 0, None
    if state.get("pump_last_at"):
        last_pulse = datetime.fromtimestamp(float(state["pump_last_at"]), UTC)
        if last_pulse.astimezone(KST).date() == local.date():
            count = int(state.get("pump_count") or 0)
    elif today_pump_rows is not None:
        edges = _pulse_edges(_series(today_pump_rows).get("pump", []))
        count = sum(1 for t in edges if t.astimezone(KST).date() == local.date())
        last_pulse = edges[-1] if edges else None
    since = minutes_since_pulse(now, last_pulse, count)
    change = None
    moist = hist.get("moisture_pct", [])
    if last_pulse is not None and since is not None and since <= 30 and moist:
        before = _value_before(moist, last_pulse)
        cur = num("moisture_pct")
        if before is not None and cur is not None:
            change = round(cur - before, 2)

    led, fan = num("led1"), num("fan1")
    tc = temp_context(_context_points(hist, now, {f: num(f) for f in CONTEXT_FIELDS}))
    lux_keys = [k for k in LUX_KEYS if k in v]          # 개별 센서 (FEATURE_VERSION 5) — 옛 펌웨어면 칸이 없어 None
    sht_expected = sum(1 for k in SHT_KEYS if k in v) or None
    sht_count = num("sht45_count")
    dev = dict(DEVICE_FIELDS, **(device_fields or {}))
    heater_on, humid_on, door = _on(v.get(dev["heater"])), _on(v.get(dev["humidifier"])), _on(v.get(dev["door"]))
    circ_key = dev.get("circulation")
    circ_on = _on(v.get(circ_key)) if circ_key else None
    # r6 (FEATURE_VERSION 7) — 서버 /auto 의 목표 추종(0.9.27~) · 히터 상태(0.9.25 dry · 0.9.30 duty · sp · d10).
    # 없으면(옛 api) None → features 가 작물표 target · 중간값 · '습도 > 최대' · 보고 값 · 이력으로 대신한다.
    tgt = state.get("target") or {}
    tv, ten, tb = tgt.get("values") or {}, tgt.get("enabled") or {}, tgt.get("band") or {}
    hs = state.get("heater") or {}
    duty = _numv(hs.get("duty"))
    heater_pct = max(0.0, min(100.0, duty)) if duty is not None else _pct(v.get(dev["heater"]))
    d10 = _numv(hs.get("d10"))
    if d10 is None:
        d10 = temp_change_minutes(hist.get("temperature"), now, num("temperature"))
    sp, sp_mode = _numv(hs.get("sp")), hs.get("sp_mode")
    if sp is None or sp_mode not in SP_MODES:          # 장치 · 서버 문자열은 정해진 이름만 받는다
        sp, sp_mode = None, None
    return Snapshot(
        local_time=local.replace(tzinfo=None, second=0, microsecond=0),
        temperature=num("temperature"), humidity=num("humidity"), lux=num("lux"), soil_moisture=num("moisture_pct"),
        soil_calibrated=cal_ok, soil_sensor_ok=v.get("ads1115_ok") is not False,
        led_pct=None if led is None else int(round(led)), fan_pct=None if fan is None else int(round(fan)),
        pump_on=v.get("pump") is True, irrigations_today=count, minutes_since_irrigation=since,
        moisture_change_since_irrigation=change,
        temp_trend_30m=_trend(hist.get("temperature"), now), humidity_trend_30m=_trend(hist.get("humidity"), now),
        temp_flat_30m=sensor_stuck(_window(hist.get("temperature", []), now), _window(hist.get("humidity", []), now)),
        max_data_age_s=None if not isinstance(seen, (int, float)) else max(0.0, now.timestamp() - float(seen)),
        lux_sensors=[num(k) for k in lux_keys] or None,
        lux_sensors_stuck=[lux_stuck(_window(hist.get(k, []), now), _window(hist.get("led1", []), now),
                                     [_window(hist.get(o, []), now) for o in lux_keys if o != k]) for k in lux_keys] or None,
        sht_count=None if sht_count is None else int(round(sht_count)), sht_expected=sht_expected,
        heater_on=heater_on, heater_minutes=_minutes_since_change(hist.get(dev["heater"]), now, heater_on),
        humidifier_on=humid_on, humidifier_minutes=_minutes_since_change(hist.get(dev["humidifier"]), now, humid_on),
        door_open=door,
        target_temp=_numv(tv.get("temp")), target_humidity=_numv(tv.get("humidity")), target_lux=_numv(tv.get("lux")),
        target_temp_on=_boolv(ten.get("temp")), target_humidity_on=_boolv(ten.get("humidity")),
        target_lux_on=_boolv(ten.get("lux")),
        target_temp_band=_numv(tb.get("temp")), target_humidity_band=_numv(tb.get("humidity")),
        target_lux_band=_numv(tb.get("lux")),
        dry_mode=_boolv(hs.get("dry")),
        heater_pct=None if heater_on is None else heater_pct,
        temp_change_10m=d10, heater_sp=sp, heater_sp_mode=sp_mode,
        circ_on=circ_on, circ_minutes=_minutes_since_change(hist.get(circ_key), now, circ_on) if circ_key else None,
        **tc,
    )


# ───────────────────────────────────────── 묶음 정보 (젯슨 /models/current)
def bundle_info(models_dir, questions):
    out = {"revision": None, "temperatures": {}, "mismatch": []}
    if not models_dir:
        return out
    cur = Path(models_dir) / "current"
    try:
        m = json.loads((cur / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        out["mismatch"].append("manifest 없음")
        return out
    out["revision"] = m.get("revision")
    if m.get("questions_sha256") != questions_sha256(questions):
        out["mismatch"].append("questions")
    if m.get("feature_version") != FEATURE_VERSION:
        out["mismatch"].append("feature_version")
    try:
        c = yaml.safe_load((cur / "calibration.yaml").read_text(encoding="utf-8")) or {}
        out["temperatures"] = {k: float(v) for k, v in (c.get("temperatures") or {}).items()}
    except (OSError, ValueError, TypeError):
        out["mismatch"].append("calibration 없음")
    return out


# ───────────────────────────────────────── 수집기
class Collector:
    def __init__(self, cfg, profile, questions, api, model=None, log=print, clock=lambda: datetime.now(UTC)):
        self.cfg = cfg
        self.profile = profile
        self.questions = questions
        self.api = api
        self.model = model
        self.log = log
        self.clock = clock
        self.log_dir = Path(cfg.get("log_dir", "data/shadow"))
        self.models_dir = (cfg.get("laya") or {}).get("models_dir")
        self.window = int(cfg.get("history_window_min", 125))
        self.device_fields = dict(DEVICE_FIELDS, **(cfg.get("device_fields") or {}))
        history_fields(self.device_fields)                # 상한 넘으면 시작할 때 오류
        self.profile_source = cfg.get("profile_source", "server")
        if self.profile_source not in ("server", "file"):
            raise ValueError("profile_source 는 server 또는 file: %r" % self.profile_source)
        self._server_profiles = {}        # sn -> 마지막으로 받은 서버 범위
        self._profile_note = {}           # sn -> 마지막으로 알린 (출처, 범위) — 바뀔 때만 한 줄 남김

    def pick_profile(self, sn, auto):
        """이번 판단에 쓸 작물 범위와 출처(server · server_cached · file)."""
        why = None
        if self.profile_source == "server":
            crop = (auto or {}).get("crop")
            if crop:
                try:
                    p = normalize_profile(crop, (auto or {}).get("crop_id") or crop.get("id"))
                    self._server_profiles[sn] = p
                    return p, "server", None
                except (ValueError, TypeError, AttributeError) as e:
                    why = "서버 crop 검사 실패: %s" % e
            elif auto is None:
                why = "auto 응답 없음"
            else:
                why = "서버 crop 없음(crop_invalid=%s)" % (auto.get("crop_invalid"),)
            if sn in self._server_profiles:
                return self._server_profiles[sn], "server_cached", why
        return self.profile, "file", why

    def _note_profile(self, sn, source, profile, why):
        key = (source, json.dumps(profile_summary(profile), sort_keys=True))
        if self._profile_note.get(sn) != key:
            self._profile_note[sn] = key
            self.log("[shadow] %s 작물 범위 %s %s %s%s" % (sn, source, profile.get("id"), key[1],
                                                       (" — " + why) if why else ""))

    def _get(self, sn, leaf, errors, params=None):
        try:
            return self.api.get(sn, leaf, params)
        except ApiError as e:
            errors[leaf] = "%s %s" % (e.status, e.detail)
        except AuthError as e:
            errors[leaf] = "auth: %s" % e
        return None

    def observe(self, sn):
        """큐브 하나 한 번. 기록 한 줄(dict)을 돌려준다. 예외를 밖으로 내지 않는다."""
        now = self.clock()
        errors = {}
        values = self._get(sn, "values", errors)
        status = self._get(sn, "status", errors)
        auto = self._get(sn, "auto", errors)
        fields = ",".join(history_fields(self.device_fields))
        hist = self._get(sn, "history", errors, {"start": "-%dm" % self.window, "field": fields, "every": "1m"})
        today = None
        if not ((auto or {}).get("state") or {}).get("pump_last_at"):
            r = self._get(sn, "history", errors, {"start": "-%dm" % pump_history_minutes(now), "field": "pump",
                                                  "every": "1m"})
            today = (r or {}).get("rows")
        rec = {"t": now.isoformat(timespec="seconds"), "sn": sn, "iid": self.api.iid,
               "every_s": float(self.cfg.get("every_s", 60)),        # 기록 간격 — 줄 수로 시간을 세는 쪽(plug-agent 등)이 본다
               "feature_version": FEATURE_VERSION, "questions_sha256": questions_sha256(self.questions)}
        if values is None:
            rec["skipped"] = "values 없음"
            rec["errors"] = errors
            return rec
        profile, source, why = self.pick_profile(sn, auto)
        self._note_profile(sn, source, profile, why)
        snap = build_snapshot(now, values, status, auto, (hist or {}).get("rows"), today, self.device_fields)
        state = build_state(snap, profile)
        rec["profile"] = {"source": source, "crop_id": profile.get("id"), "ranges": profile_summary(profile)}
        if why:
            rec["profile"]["note"] = why
        rec["snapshot"] = snap.to_dict()
        rec["state"] = state
        rec["baseline"] = {q: labeler.HARD[q][1](snap, profile) for q in self.questions if q in labeler.HARD}
        # 2026-12-03 · 12-04 네이버 서버 사용자 지시 "알림으로 띄울 때 근거를 같이" · "근거 붙여줘" — 서버 수집기에만 있던 것을
        # 2026-12-08 r6 교체 때 옮김. 서버 api alerts.py 가 전원 자동 끄기 · 식물 상태 알림에 붙인다(빈 목록 = 이상 없음).
        rec["baseline_reasons"] = {"data_suspect": labeler.suspect_reasons(snap, profile),
                                   "plant_stress": labeler.stress_reasons(snap, profile)}
        st =(auto or {}).get("state") or {}
        rec["autoctl"] = {"enabled": (auto or {}).get("enabled"), "crop_id": (auto or {}).get("crop_id"),
                          "phase": st.get("phase"), "rules": st.get("rules"), "alerts": st.get("alerts"),
                          "paused": st.get("paused"), "last_eval": st.get("last_eval"),
                          "last_action": st.get("last_action"), "pump_count": st.get("pump_count"),
                          "target": st.get("target"), "heater": st.get("heater"), "humid": st.get("humid"),
                          "desired": st.get("desired"), "source": st.get("source")}     # 판 7 (r6 교사 대조)
        rec["model"] = self._ask_model(state)
        if errors:
            rec["errors"] = errors
        return rec

    def _ask_model(self, state):
        if self.model is None:
            return {"skipped": "laya 꺼짐"}
        info = bundle_info(self.models_dir, self.questions)
        t0 = time.time()
        try:
            resp = self.model.ask(state, self.questions)
            raw = normalize_response(self.questions, resp)
        except Exception as e:                           # 모델 장애는 기록만 하고 계속
            return {"error": "%s: %s" % (e.__class__.__name__, str(e)[:160]), "revision": info["revision"]}
        calp = {q: cal.apply_temperature(p, info["temperatures"].get(q, 1.0)) for q, p in raw.items()}
        return {"revision": resp.get("revision", info["revision"]), "mismatch": info["mismatch"],
                "latency_ms": round((time.time() - t0) * 1000.0, 1), "raw": raw, "calibrated": calp,
                "top": {q: labeler.argmax(p) for q, p in calp.items()},
                "confidence": {q: round(max(p.values()), 4) for q, p in calp.items()}}

    def write(self, rec):
        self.log_dir.mkdir(parents=True, exist_ok=True)
        day = datetime.fromisoformat(rec["t"]).astimezone(KST).strftime("%Y-%m-%d")
        with open(self.log_dir / ("shadow-%s.jsonl" % day), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def tick(self):
        recs = []
        for sn in self.cfg.get("cubes", []):
            rec = self.observe(sn)
            self.write(rec)
            recs.append(rec)
            m = rec.get("model", {})
            self.log("[shadow] %s %s %s%s" % (
                sn, "skip: " + rec["skipped"] if "skipped" in rec else
                " ".join("%s=%s" % (q, a) for q, a in rec["baseline"].items()),
                ("| model %s" % (m.get("error") or m.get("skipped") or
                                 " ".join("%s=%s" % kv for kv in m.get("top", {}).items()))) if "baseline" in rec else "",
                (" | errors %s" % ",".join(rec["errors"])) if rec.get("errors") else ""))
        return recs

    def run(self):
        every = float(self.cfg.get("every_s", 60))
        stop = {"flag": False}
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, lambda *_: stop.update(flag=True))
            except (ValueError, OSError):
                pass
        self.log("[shadow] 시작 — 큐브 %s, %d s 마다, 기록 %s (명령은 보내지 않는다)"
                 % (",".join(self.cfg.get("cubes", [])), every, self.log_dir))
        while not stop["flag"]:
            t0 = time.time()
            try:
                self.tick()
            except Exception as e:                        # 수집기는 죽지 않는다
                self.log("[shadow] tick 오류: %r" % e)
            while not stop["flag"] and time.time() - t0 < every:
                time.sleep(0.5)
        self.log("[shadow] 종료")


# ───────────────────────────────────────── 설정·조립
def load_config(path, env=os.environ):
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    api = cfg.setdefault("api", {})
    api["base_url"] = env.get("COLLECTOR_API_BASE", api.get("base_url", ""))
    api["instance"] = env.get("COLLECTOR_INSTANCE", api.get("instance") or "")
    if env.get("COLLECTOR_CUBES"):
        cfg["cubes"] = [s.strip() for s in env["COLLECTOR_CUBES"].split(",") if s.strip()]
    if env.get("COLLECTOR_PROFILE_SOURCE"):    # 2026-12-03: server(기본, /auto 의 crop) | file(profiles/crops.json 만)
        cfg["profile_source"] = env["COLLECTOR_PROFILE_SOURCE"].strip().lower()
    if env.get("COLLECTOR_LAYA") in ("0", "1"):
        cfg.setdefault("laya", {})["enabled"] = env["COLLECTOR_LAYA"] == "1"
    if env.get("COLLECTOR_LAYA_URL"):          # GPU 판 laya-edge 가 젯슨 호스트에서 돌 때 http://127.0.0.1:8000 (manual/03 §5)
        cfg.setdefault("laya", {})["url"] = env["COLLECTOR_LAYA_URL"]
    if env.get("COLLECTOR_DEVICE_FIELDS"):     # r5: 'heater=ptc,humidifier=mist,door=door' (r6: circulation=…) — 펌웨어 칸 이름을 이미지 다시 만들지 않고 맞추기
        d = cfg.setdefault("device_fields", {})
        for part in env["COLLECTOR_DEVICE_FIELDS"].split(","):
            k, sep, v = part.partition("=")
            if not sep or k.strip() not in DEVICE_FIELDS or not v.strip():
                raise ValueError("COLLECTOR_DEVICE_FIELDS 는 heater=…,humidifier=…,door=…,circulation=… : %r" % part)
            d[k.strip()] = v.strip()
    if env.get("COLLECTOR_EVERY_S"):           # 2026-12-01: 주기를 이미지 다시 만들지 않고 바꾸기 (reports/2026-11-30_r3/jetson/RESOURCE_1201.md)
        try:
            every = float(env["COLLECTOR_EVERY_S"])
        except ValueError:
            raise ValueError("COLLECTOR_EVERY_S 는 초(숫자)여야 한다: %r" % env["COLLECTOR_EVERY_S"])
        if not EVERY_MIN_S <= every <= EVERY_MAX_S:
            raise ValueError("COLLECTOR_EVERY_S 는 %d ~ %d 초: %s" % (EVERY_MIN_S, EVERY_MAX_S, every))
        cfg["every_s"] = every
    return cfg


# 주기 범위 — 아래는 젯슨 호출(p95 약 1.3 s)·서버 이력 조회(약 0.36 s)가 넉넉히 들어가는 값, 위는 api 의 Laya 답 신선도(90 s)
EVERY_MIN_S, EVERY_MAX_S = 10, 90


def make(cfg, profile, questions_path=None, env=os.environ, log=print):
    questions = load_questions(questions_path)
    tokens = TokenProvider(cfg.get("auth"), env=env)
    api = ApiClient(cfg["api"]["base_url"], cfg["api"]["instance"], tokens, float(cfg["api"].get("timeout_s", 10)))
    lc = cfg.get("laya") or {}
    model = None
    if lc.get("enabled", True):
        model = HttpPredictor(lc.get("url", "http://laya-edge:8000"), api_key=env.get(lc.get("key_env", "LAYA_API_KEY")),
                              timeout=float(lc.get("timeout_s", 8)))
    return Collector(cfg, profile, questions, api, model, log=log)


# ───────────────────────────────────────── 보고서
def report(paths):
    """shadow 기록 → 질문별 모델·기준 일치율, 확신, 오류·지연."""
    from collections import Counter, defaultdict
    n = skipped = 0
    agree = defaultdict(lambda: [0, 0])
    conf = defaultdict(list)
    errs = Counter()
    lat = []
    auto_on = 0
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                r = json.loads(line)
                n += 1
                if "skipped" in r:
                    skipped += 1
                for k in (r.get("errors") or {}):
                    errs[k] += 1
                if (r.get("autoctl") or {}).get("enabled"):
                    auto_on += 1
                m = r.get("model") or {}
                if m.get("error"):
                    errs["model"] += 1
                if "top" not in m:
                    continue
                lat.append(m.get("latency_ms", 0))
                for q, a in m["top"].items():
                    b = (r.get("baseline") or {}).get(q)
                    if b is None:
                        continue
                    agree[q][1] += 1
                    agree[q][0] += int(a == b)
                    conf[q].append(m["confidence"][q])
    lat.sort()
    return {
        "records": n, "skipped": skipped, "autoctl_enabled": auto_on, "errors": dict(errs),
        "latency_ms": {"p50": lat[len(lat) // 2] if lat else None,
                       "p95": lat[max(0, int(len(lat) * 0.95) - 1)] if lat else None},
        "questions": {q: {"n": t, "agree_with_baseline": round(a / t, 4) if t else None,
                          "mean_confidence": round(sum(conf[q]) / len(conf[q]), 4) if conf[q] else None}
                      for q, (a, t) in sorted(agree.items())},
    }
