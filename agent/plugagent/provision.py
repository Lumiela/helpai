# -*- coding: utf-8 -*-
"""플러그 프로비저닝 — 공장 초기(또는 다시 설정할) 플러그에 설계 §4-1 설정을 넣는다. 설계 §8-2.

  · 먼저 GetDeviceInfo 로 기종·MAC 을 확인한다. 허용 목록과 다르면 **아무것도 쓰지 않는다**(이웃 기기 보호).
  · --dry-run: 읽기(GetDeviceInfo · Script.List · KVS.Get)만 실제로 하고, 쓰기는 목록으로만 보여 준다.
  · 순서: Matter 끔 → Sys → Switch → PLUGS_UI → MQTT → 스크립트 → KVS → (Wi-Fi) → 인증 → 재부팅.
    인증(SetAuth)을 끝 쪽에 두는 이유: 그 뒤의 호출은 digest 가 필요하다.
  · AP 끄기는 여기서 하지 않는다 — 현장 Wi-Fi 접속을 확인한 뒤 LAN 에서 finalize() 로(먼저 끄면 접속 실패 때 공장 초기화밖에 없다).
"""
import hashlib
import os
import secrets
from pathlib import Path
from typing import Any, List, Optional, Tuple

from .config import PlugSpec, Settings, norm_mac
from .shelly import ERR_METHOD_NOT_FOUND, ERR_NOT_FOUND, SCRIPT_NAME, ShellyClient, ShellyError

CHUNK_BYTES = 1024              # Script.PutCode 한 번에 보내는 최대 UTF-8 바이트 (한글 주석이 3 바이트라 글자 수로 자르면 넘친다)


def code_chunks(code: str, limit: int = CHUNK_BYTES):
    """UTF-8 로 limit 바이트를 넘지 않게 자른다. 글자 중간에서 자르지 않는다."""
    out, cur, size = [], [], 0
    for ch in code:
        n = len(ch.encode("utf-8"))
        if size + n > limit and cur:
            out.append("".join(cur))
            cur, size = [], 0
        cur.append(ch)
        size += n
    if cur:
        out.append("".join(cur))
    return out
READ_ONLY = {"Shelly.GetDeviceInfo", "Script.List", "KVS.Get", "Shelly.GetStatus", "Switch.GetStatus",
             "Sys.GetConfig", "MQTT.GetConfig", "WiFi.GetStatus"}
OPTIONAL = {"Matter.SetConfig", "PLUGS_UI.SetConfig"}   # 펌웨어에 없을 수도 있는 것 — 없으면 건너뜀


class ProvisionError(RuntimeError):
    pass


class PlanOnly:
    """dry-run 용: 읽기는 실제 기기로, 쓰기는 기록만."""

    def __init__(self, real: ShellyClient):
        self.real = real
        self.host = real.host
        self.password = real.password
        self.writes: List[Tuple[str, dict]] = []

    async def rpc(self, method: str, params: Optional[dict] = None) -> Any:
        if method in READ_ONLY:
            return await self.real.rpc(method, params)
        self.writes.append((method, params or {}))
        if method == "Script.Create":
            return {"id": -1}
        return {}


class PasswordStore:
    """플러그 로컬 인증 비밀번호 — MAC 별 파일(0600). 이미지·git 밖(볼륨)."""

    def __init__(self, d: Path):
        self.dir = Path(d)

    def _p(self, mac: str) -> Path:
        return self.dir / ("%s.pw" % norm_mac(mac))

    def get(self, mac: str) -> Optional[str]:
        p = self._p(mac)
        return p.read_text(encoding="utf-8").strip() if p.exists() else None

    def get_or_create(self, mac: str) -> str:
        pw = self.get(mac)
        if pw:
            return pw
        self.dir.mkdir(parents=True, exist_ok=True)
        pw = secrets.token_urlsafe(18)
        p = self._p(mac)
        fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(pw)
        return pw


def ha1(device_id: str, password: str) -> str:
    return hashlib.sha256(("admin:%s:%s" % (device_id, password)).encode("utf-8")).hexdigest()


def mqtt_config(settings: Settings, spec: PlugSpec) -> dict:
    return {
        "enable": True,
        "server": "%s:%d" % (settings.mqtt_host, settings.mqtt_port),
        "client_id": "%s-%s-plug" % (settings.iid, spec.cube),
        "user": settings.mqtt_user,
        "pass": settings.mqtt_password,
        "ssl_ca": "ca.pem",
        "topic_prefix": settings.topic_prefix(spec.cube),
        "rpc_ntf": True,
        "status_ntf": True,
        "enable_control": True,
    }


def switch_config(settings: Settings) -> dict:
    cfg = {"initial_state": "restore_last", "auto_on": False, "auto_off": False}
    if settings.power_limit_w is not None:
        cfg["power_limit"] = settings.power_limit_w
    if settings.current_limit_a is not None:
        cfg["current_limit"] = settings.current_limit_a
    return cfg


async def _call(c, method: str, params: Optional[dict], done: list, restart: list):
    try:
        r = await c.rpc(method, params)
    except ShellyError as e:
        if method in OPTIONAL and e.code in (ERR_METHOD_NOT_FOUND, -114, "404"):
            done.append((method, "skipped: %s" % e))
            return None
        raise ProvisionError("%s 실패: %s" % (method, e))
    if isinstance(r, dict) and r.get("restart_required"):
        restart.append(method)
    done.append((method, "ok"))
    return r


async def install_script(c, code: str, done: list, restart: list) -> int:
    lst = await c.rpc("Script.List")
    sid = None
    for s in (lst or {}).get("scripts", []):
        if s.get("name") == SCRIPT_NAME:
            sid = s["id"]
            if s.get("running"):
                await _call(c, "Script.Stop", {"id": sid}, done, restart)
    if sid is None:
        sid = (await _call(c, "Script.Create", {"name": SCRIPT_NAME}, done, restart))["id"]
    for i, part in enumerate(code_chunks(code)):
        await _call(c, "Script.PutCode", {"id": sid, "code": part, "append": i > 0}, done, restart)
    await _call(c, "Script.SetConfig", {"id": sid, "config": {"enable": True}}, done, restart)
    await _call(c, "Script.Start", {"id": sid}, done, restart)
    return sid


async def provision(c, settings: Settings, spec: PlugSpec, code: str, script_ver: int,
                    store: PasswordStore, set_wifi: bool = False, reboot: bool = True) -> dict:
    """c: ShellyClient 또는 PlanOnly. 돌려주는 값에 비밀번호는 없다."""
    done: list = []
    restart: list = []

    info = await c.rpc("Shelly.GetDeviceInfo") or {}
    mac = norm_mac(info.get("mac", ""))
    if mac != spec.mac:
        raise ProvisionError("MAC %s 가 허용 목록(%s → %s)과 다르다 — 아무것도 쓰지 않았다" % (mac, spec.cube, spec.mac))
    model = info.get("model")
    if settings.allowed_models and model not in settings.allowed_models:
        raise ProvisionError("기종 %s 는 허용되지 않음(%s) — 아무것도 쓰지 않았다" % (model, ",".join(settings.allowed_models)))
    device_id = info.get("id")
    if not device_id:
        raise ProvisionError("GetDeviceInfo 에 id 가 없다")
    if set_wifi and not settings.site_wifi_ssid:
        raise ProvisionError("SITE_WIFI_SSID 가 비어 있다")

    await _call(c, "Matter.SetConfig", {"config": {"enable": False}}, done, restart)
    await _call(c, "Sys.SetConfig", {"config": {"device": {"name": spec.name}}}, done, restart)
    await _call(c, "Switch.SetConfig", {"id": 0, "config": switch_config(settings)}, done, restart)
    await _call(c, "PLUGS_UI.SetConfig", {"config": {"leds": {"mode": "power"},
                                                      "controls": {"switch:0": {"in_mode": "momentary"}}}}, done, restart)
    if settings.mqtt_password and settings.iid:
        await _call(c, "MQTT.SetConfig", {"config": mqtt_config(settings, spec)}, done, restart)
    else:
        done.append(("MQTT.SetConfig", "skipped: IID·MQTT_PASSWORD 없음"))

    sid = await install_script(c, code, done, restart)

    await _call(c, "KVS.Set", {"key": "sn", "value": spec.cube}, done, restart)
    await _call(c, "KVS.Set", {"key": "script_ver", "value": str(script_ver)}, done, restart)
    try:
        await c.rpc("KVS.Get", {"key": "estop"})          # 있으면 그대로 둔다(래치를 지우지 않는다)
    except ShellyError as e:
        if e.code != ERR_NOT_FOUND:
            raise ProvisionError("KVS.Get estop 실패: %s" % e)
        await _call(c, "KVS.Set", {"key": "estop", "value": "0"}, done, restart)

    if set_wifi:
        await _call(c, "WiFi.SetConfig", {"config": {"sta": {"ssid": settings.site_wifi_ssid,
                                                             "pass": settings.site_wifi_pass, "enable": True}}},
                    done, restart)
        restart.append("WiFi.SetConfig")

    if isinstance(c, PlanOnly):
        pw = store.get(spec.mac) or "(새로 만들 비밀번호)"   # dry-run 은 파일을 만들지 않는다
    else:
        pw = store.get_or_create(spec.mac)
    await _call(c, "Shelly.SetAuth", {"user": "admin", "realm": device_id, "ha1": ha1(device_id, pw)}, done, restart)
    c.password = pw

    rebooted = False
    if reboot and restart:
        await _call(c, "Shelly.Reboot", {}, done, [])
        rebooted = True

    return {"cube": spec.cube, "mac": mac, "device_id": device_id, "model": model, "script_id": sid,
            "script_ver": script_ver, "restart_required_by": restart, "rebooted": rebooted,
            "steps": done, "writes": getattr(c, "writes", None)}


async def finalize(c, spec: PlugSpec) -> dict:
    """현장 Wi-Fi(LAN)로 접속이 확인된 뒤: 공장 AP 끄기."""
    info = await c.rpc("Shelly.GetDeviceInfo") or {}
    if norm_mac(info.get("mac", "")) != spec.mac:
        raise ProvisionError("MAC 불일치 — AP 를 끄지 않았다")
    st = await c.rpc("WiFi.GetStatus") or {}
    if st.get("status") != "got ip":
        raise ProvisionError("플러그가 현장 Wi-Fi 에 붙어 있지 않다(status=%s) — AP 를 끄지 않았다" % st.get("status"))
    await c.rpc("WiFi.SetConfig", {"config": {"ap": {"enable": False}}})
    return {"cube": spec.cube, "ap": "disabled", "sta_ip": st.get("sta_ip")}
