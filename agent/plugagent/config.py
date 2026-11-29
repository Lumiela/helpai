# -*- coding: utf-8 -*-
"""설정 — 환경변수(.env)와 허용 목록(plugs.yaml). 설계 §9.

비밀(MQTT 비밀번호·Wi-Fi 비밀번호·UI 키)은 환경변수로만 받는다. 파일·로그에 쓰지 않는다.
"""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping, Optional

import yaml

CUBE_RE = re.compile(r"^CUBE\d{3}$")          # backend SN_REGISTER_RE 와 같은 형식
MAC_RE = re.compile(r"^[0-9A-F]{12}$")
IID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")   # backend IID_RE
HOST_RE = re.compile(r"^[A-Za-z0-9.\-:\[\]]{1,253}$")

DEFAULT_SCRIPT = Path(__file__).resolve().parent.parent.parent / "device" / "helpai-estop.js"


class ConfigError(ValueError):
    pass


def norm_mac(s: str) -> str:
    m = re.sub(r"[^0-9A-Fa-f]", "", str(s or "")).upper()
    if not MAC_RE.match(m):
        raise ConfigError("MAC 형식 아님: %r" % s)
    return m


@dataclass
class PlugSpec:
    mac: str
    cube: str
    host: Optional[str] = None      # 임시: 자동 탐색(단계 5) 전까지 주소. 신원은 항상 MAC 으로 확인한다

    @property
    def name(self) -> str:
        return "%s-plug" % self.cube


@dataclass
class Settings:
    iid: str = ""
    ag_app: str = "helpai.cube"
    mqtt_host: str = "smartcubens.duckdns.org"
    mqtt_port: int = 8443
    mqtt_user: str = ""
    mqtt_password: str = ""
    mqtt_enable: bool = True
    mqtt_tls: bool = True
    mqtt_ca_file: str = ""
    mqtt_poll_s: float = 30.0          # LAN 이 안 될 때 MQTT 로 상태를 묻는 간격(클라우드 왕복을 아낀다)
    site_wifi_ssid: str = ""
    site_wifi_pass: str = ""
    provision_iface: str = ""
    ui_host: str = "0.0.0.0"                 # 젯슨은 LAN 에 연다. 노트북 시험은 127.0.0.1 (방화벽 창 없이)
    ui_port: int = 8090
    ui_key: str = ""
    alerts: bool = True
    data_dir: Path = Path("/data/plug-agent")
    collector_log_dir: Path = Path("/collector-logs")
    plugs_file: Optional[Path] = None
    poll_s: float = 5.0
    power_limit_w: Optional[int] = None
    current_limit_a: Optional[float] = None
    idle_w: float = 1.0
    allowed_models: List[str] = field(default_factory=lambda: ["S3PL-30110EU"])
    discovery: bool = True
    discovery_subnets: List[str] = field(default_factory=list)   # 비우면 내 주소의 /24
    discovery_every_s: float = 30.0          # 주소를 모르거나 LAN 으로 안 닿는 플러그를 찾는 간격
    discovery_sweep_min_s: float = 300.0     # 서브넷 훑기 최소 간격(LAN 을 시끄럽게 하지 않게)
    ap_ssid_prefix: str = "ShellyPlugMG3-"   # 공장 AP 이름 앞부분 (Shelly 제품 문서)
    ap_host: str = "192.168.33.1"            # 공장 AP 에서 플러그 주소 (V7)
    ap_scan_every_s: float = 60.0            # 동글로 주변을 훑는 간격 — LAN 에 없는 플러그가 있을 때만
    ap_max_attempts: int = 3
    ap_lan_timeout_s: float = 600.0          # 설정 뒤 이 안에 LAN 에 안 나타나면 실패로 센다
    script_path: Path = DEFAULT_SCRIPT

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def secrets_dir(self) -> Path:
        return self.data_dir / "secrets"

    def topic_prefix(self, cube: str) -> str:
        return "device/%s/%s/plug" % (self.ag_app, cube)

    @property
    def mqtt_ready(self) -> bool:
        """agent 가 클라우드 MQTT 경로를 쓸지: 켜져 있고 계정이 있을 때."""
        return bool(self.mqtt_enable and self.iid and self.mqtt_user and self.mqtt_password)


def _flag(v: Optional[str], default: bool) -> bool:
    if v is None or v.strip() == "":
        return default
    return v.strip().lower() not in ("0", "false", "no", "off")


def _opt_num(v: Optional[str], cast):
    if v is None or v.strip() == "":
        return None
    return cast(v)


def load_settings(env: Optional[Mapping[str, str]] = None) -> Settings:
    e = os.environ if env is None else env
    s = Settings(
        iid=e.get("IID", "").strip(),
        ag_app=e.get("AG_APP", "helpai.cube").strip() or "helpai.cube",
        mqtt_host=e.get("MQTT_HOST", "smartcubens.duckdns.org").strip(),
        mqtt_port=int(e.get("MQTT_PORT", "8443") or "8443"),
        mqtt_user=e.get("MQTT_USER", "").strip(),
        mqtt_password=e.get("MQTT_PASSWORD", ""),
        mqtt_enable=_flag(e.get("MQTT_ENABLE"), True),
        mqtt_tls=_flag(e.get("MQTT_TLS"), True),
        mqtt_ca_file=e.get("MQTT_CA_FILE", "").strip(),
        mqtt_poll_s=float(e.get("MQTT_POLL_SECONDS", "30") or "30"),
        site_wifi_ssid=e.get("SITE_WIFI_SSID", ""),
        site_wifi_pass=e.get("SITE_WIFI_PASS", ""),
        provision_iface=e.get("PROVISION_IFACE", "").strip(),
        ui_host=e.get("AGENT_UI_HOST", "0.0.0.0").strip() or "0.0.0.0",
        ui_port=int(e.get("AGENT_UI_PORT", "8090") or "8090"),
        ui_key=e.get("AGENT_UI_KEY", ""),
        alerts=_flag(e.get("ALERTS"), True),
        data_dir=Path(e.get("DATA_DIR", "/data/plug-agent")),
        collector_log_dir=Path(e.get("COLLECTOR_LOG_DIR", "/collector-logs")),
        poll_s=float(e.get("POLL_SECONDS", "5") or "5"),
        power_limit_w=_opt_num(e.get("POWER_LIMIT_W"), int),
        current_limit_a=_opt_num(e.get("CURRENT_LIMIT_A"), float),
        idle_w=float(e.get("IDLE_W", "1.0") or "1.0"),
        allowed_models=[m.strip() for m in e.get("ALLOWED_MODELS", "S3PL-30110EU").split(",") if m.strip()],
        discovery=_flag(e.get("DISCOVERY"), True),
        discovery_subnets=[x.strip() for x in e.get("DISCOVERY_SUBNETS", "").split(",") if x.strip()],
        discovery_every_s=float(e.get("DISCOVERY_EVERY_SECONDS", "30") or "30"),
        discovery_sweep_min_s=float(e.get("DISCOVERY_SWEEP_MIN_SECONDS", "300") or "300"),
        ap_ssid_prefix=e.get("AP_SSID_PREFIX", "ShellyPlugMG3-") or "ShellyPlugMG3-",
        ap_host=e.get("AP_HOST", "192.168.33.1").strip() or "192.168.33.1",
        ap_scan_every_s=float(e.get("AP_SCAN_EVERY_SECONDS", "60") or "60"),
        ap_max_attempts=int(e.get("AP_MAX_ATTEMPTS", "3") or "3"),
        ap_lan_timeout_s=float(e.get("AP_LAN_TIMEOUT_SECONDS", "600") or "600"),
    )
    if s.provision_iface and not re.match(r"^[A-Za-z0-9_.-]{1,15}$", s.provision_iface):
        raise ConfigError("PROVISION_IFACE 형식 아님: %r" % s.provision_iface)
    if e.get("PLUGS_FILE"):
        s.plugs_file = Path(e["PLUGS_FILE"])
    if e.get("SCRIPT_PATH"):
        s.script_path = Path(e["SCRIPT_PATH"])
    if s.iid and not IID_RE.match(s.iid):
        raise ConfigError("IID 형식 아님: %r" % s.iid)
    if not s.mqtt_user:
        s.mqtt_user = s.iid        # 인스턴스 브로커 계정의 사용자명 = 인스턴스 ID (backend broker_admin)
    return s


def parse_plugs(doc) -> List[PlugSpec]:
    if not isinstance(doc, dict) or not isinstance(doc.get("plugs"), list):
        raise ConfigError("plugs.yaml 에 plugs: 목록이 없다")
    out: List[PlugSpec] = []
    seen_mac, seen_cube = set(), set()
    for i, row in enumerate(doc["plugs"]):
        if not isinstance(row, dict):
            raise ConfigError("plugs[%d] 가 표가 아니다" % i)
        mac = norm_mac(row.get("mac"))
        cube = str(row.get("cube", "")).strip()
        if not CUBE_RE.match(cube):
            raise ConfigError("plugs[%d].cube 형식 아님(CUBE+숫자 3자리): %r" % (i, cube))
        host = row.get("host")
        if host is not None:
            host = str(host).strip()
            if not HOST_RE.match(host):
                raise ConfigError("plugs[%d].host 형식 아님: %r" % (i, host))
        if mac in seen_mac:
            raise ConfigError("MAC 중복: %s" % mac)
        if cube in seen_cube:
            raise ConfigError("큐브 중복(큐브당 플러그 하나): %s" % cube)
        seen_mac.add(mac)
        seen_cube.add(cube)
        out.append(PlugSpec(mac=mac, cube=cube, host=host or None))
    return out


def load_plugs(path: Path) -> List[PlugSpec]:
    with open(path, "r", encoding="utf-8") as f:
        return parse_plugs(yaml.safe_load(f) or {})


def plugs_by_cube(specs: List[PlugSpec]) -> Dict[str, PlugSpec]:
    return {p.cube: p for p in specs}


def read_script(path: Path):
    """(코드, 판 번호). 판은 `let SCRIPT_VER = <n>;` 줄에서."""
    code = Path(path).read_text(encoding="utf-8")
    m = re.search(r"^let SCRIPT_VER = (\d+);", code, re.M)
    if not m:
        raise ConfigError("스크립트에 SCRIPT_VER 줄이 없다: %s" % path)
    return code, int(m.group(1))
