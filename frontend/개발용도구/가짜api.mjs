// 가짜 api — 실제 장치·서버 없이 관제 화면(frontend/)을 그려 보고 조작해 보는 흉내 서버.
// 응답 모양은 네이버 클라우드 api 0.9.19(main 브랜치 api/, 2026-12-04)에 맞췄다. 배포 화면 빌드에는 들어가지 않는다.
//
//   실행   node 개발용도구/가짜api.mjs          api 만 (8001)
//          node 개발용도구/개발서버실행.mjs      api + vite 개발 서버(3000) 한 번에
//   vite 개발 서버는 SMARTCUBE_API=http://127.0.0.1:8001 로 /api, /i/<iid>/api 를 여기로 넘긴다(vite.config.ts 의 proxy).
//
//   시연 상황  /mock/mode/<ok|warn|critical|offline>   (화면의 '시뮬레이션' 단추도 이 경로를 부른다)
//   큐브 전원  /plug-api/plugs/<큐브>  ·  POST /plug-api/plugs/<큐브>/<on|off>   (2026-12-07 화면의 전원 버튼 — 네이버 plug-agent 흉내)
//              ok=전부 범위 안 · warn=조도만 부족 · critical=온도·습도·조도·수분 동시 이탈 · offline=큐브 통신 끊김
//              상황을 고르면 아래 '센서 값 직접 바꾸기'는 풀린다
//   센서 값    GET /mock/sensors · POST /mock/sensors/<큐브> {"temperature":35,"humidity":null,…}
//              (온도·습도·토양 수분·조도를 그 값으로 맞춘다. null 이면 원래대로. 2026-12-04 사용자 "시뮬레이션 기능은 큐브의
//              센서값을 직접 조작해서 자동 제어가 작동하는지, 맞는 알림이 오는지도 확인되도록") — 맞춘 뒤에도 배기팬·LED·급수의
//              효과는 그대로 더해지므로 자동 제어가 값을 되돌리는 모습이 보인다
//   환경변수   MOCK_PORT(8001) MOCK_HOST(127.0.0.1) MOCK_IID(jetson-01) MOCK_CUBES(CUBE001[,CUBE002…]) MOCK_FW(펌웨어 표시)
//              MOCK_SESSIONS  shared(기본, 모두 한 큐브) | cookie(브라우저마다 따로 — 쿠키 mock_sid 로 가른 가상 큐브 묶음)
//              MOCK_SESSION_MAX(300) MOCK_SESSION_IDLE_S(7200)  cookie 일 때 묶음 수 상한·안 쓰면 지우는 시간
//              MOCK_ALERT_RANGE_S(600)  범위 이탈 알림까지 시간(실제 api ALERT_RANGE_SECONDS 와 같은 기본값)
//              MOCK_STREAM_FPS(4)       카메라 보기 초당 장 수
//              MOCK_LAYA_URL            있으면 진짜 Laya(AWS 중계 laya_bridge.py → 젯슨 laya-edge)에 큐브마다 1분에 한 번 묻는다.
//                                       없으면 값으로 만든 흉내 답(로컬 개발용). 2026-12-04 사용자 "laya가 aws의 자동 제어도 담당하게 해줘"
//
// 2026-12-04 (AWS 시뮬레이션 운영, 사용자 "aws 서버에 가짜 api 연동해서 다른 사람들이 들어와서 시뮬레이션 해보는 방식으로" ·
//   "가짜 api는 … 지금 네이버 클라우드의 시스템에 맞춰서 수정") — 네이버 api 0.9.19 응답과 비교해 고친 것:
//   · 알림 이력(GET/DELETE /alerts, POST /alerts/{id}/ack, sender=1) — 실제 api app/alerts.py 의 판단(통신 끊김 60초 ·
//     범위 이탈 10분 · 같은 알림 30분 반복 제한 · Laya 식물 상태)을 흉내 낸다
//   · 칸·높이 설정 전부(/cubes/{sn}/cells …) — 처음 값은 네이버 CUBE001 값, 계산(자동 찾기·AI 다듬기·보정)은 흉내
//   · 동시 촬영(/snapshot-pair), 카메라 2대(C1·C2), 사진 목록 항목(cap_at·zoom_pct)
//   · 작물표 = 네이버 '미니 장미' 하나(2026-12-03 목표 범위), 측정값 = 실제 큐브 필드 전부(CO₂·토양 7종·전원·온습도 3·조도 2 …)
//   · 자동 제어 = 실제 api app/autoctl.py 판정을 옮김(Laya 답·확신·설비별 판단 주체, 10초 판정, 급수 펄스 5초)
//   · 리포트 결과 = 실제처럼 steps.draft 마크다운, 서버 상태·엣지 서버·health 모양
//   · 방문자마다 따로(MOCK_SESSIONS=cookie), 장치 명령 발행(mosquitto_pub)은 MOCK_MQTT_PUB=off 로 끌 수 있다
//
//   설정 보드 장치 등록(2026-11-16, 계획서 edgeserver-JS/2026-11-16_설정보드장치등록_계획서) — 아래 "설정 보드 장치 등록" 절
//              MOCK_AP_ADDR(192.168.4.1) MOCK_PROVISION_TIMEOUT_S(600) MOCK_PROVISION_SIM(auto|fail|manual)
//              실행 중 변경: /mock/provision/sim/<auto|fail|manual>?timeout=<초>
//              설정 보드 명령: MOCK_DEVICE_NAME(helpai.cube) MOCK_MQTT_HOST(127.0.0.1) MOCK_MQTT_PORT(1883) MOCK_MQTT_PUB(경로 | off)
//              지우기 명령 흉내: /mock/provision/erase/<설정 보드 SN>
//
// 측정값은 시각의 함수(광주기 → 온도·습도·조도, 6시간 급수 주기 → 토양 수분)에 지금 출력(배기팬·LED·급수)의 효과를 더한 것이라
// 실시간 값과 24시간 이력이 이어지고, 제어 명령·자동 제어가 값에 반영된다.

import { createServer } from 'node:http';
import { execFile } from 'node:child_process';
import { randomBytes, randomInt } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const PORT = Number(process.env.MOCK_PORT ?? 8001);
const HOST = process.env.MOCK_HOST ?? '127.0.0.1';
const IID = process.env.MOCK_IID ?? 'jetson-01';
const INSTANCE_NAME = '실험 젯슨';
const CUBE_SNS = (process.env.MOCK_CUBES ?? 'CUBE001').split(',').map((s) => s.trim().toUpperCase()).filter(Boolean);
const FW = process.env.MOCK_FW ?? 'cube-devkit-1.8.3';
const CAM_FW = 'cube-cam-0.7.1-captime-prov4';
const API_VERSION = '0.9.19';
const AUTH_EMAIL = 'local@auth-off';
const SESSIONS = process.env.MOCK_SESSIONS === 'cookie' ? 'cookie' : 'shared';
const SESSION_MAX = Math.max(1, Number(process.env.MOCK_SESSION_MAX ?? 300) || 300);
const SESSION_IDLE_S = Math.max(60, Number(process.env.MOCK_SESSION_IDLE_S ?? 7200) || 7200);
const PUMP_MAX_MS = 30_000;                 // 사람 급수: 펌웨어 pump_max_ms 뒤 스스로 멈춤
const STREAM_MAX_S = 300;
const STREAM_FPS = Math.min(10, Math.max(1, Number(process.env.MOCK_STREAM_FPS ?? 4) || 4));
const MODES = ['ok', 'warn', 'critical', 'offline'];
const LAYA_URL = (process.env.MOCK_LAYA_URL ?? '').trim().replace(/\/+$/, '');
const LAYA_ASK_MS = 60e3;          // 큐브마다 1분에 한 번(네이버 수집기와 같음)
const LAYA_MAX_AGE_S = 90;         // 이보다 오래된 답은 쓰지 않음(실제 api app/laya.py LAYA_MAX_AGE_SECONDS)
const LAYA_HISTORY_MIN = 125;      // 수집기 history_window_min
const LAYA_HISTORY_FIELDS = ['temperature', 'humidity', 'moisture_pct', 'pump', 'led1', 'fan1'];   // 수집기 HISTORY_FIELDS
const BOOT = Date.now();
const HERE = path.dirname(fileURLToPath(import.meta.url));
// 카메라 그림: camera-mock.jpg = 스트림 프레임(펌웨어 cam-api STREAM_FRAME_SIZE = HD 1280×720),
//              camera-mock-snapshot.jpg = 사진 조회용(스냅샷 비율 4:3). 사진용이 없으면 스트림 프레임을 같이 쓴다.
const JPEG_PATH = path.join(HERE, 'camera-mock.jpg');
const JPEG = existsSync(JPEG_PATH) ? readFileSync(JPEG_PATH) : null;
const SNAP_PATH = path.join(HERE, 'camera-mock-snapshot.jpg');
const SNAP = existsSync(SNAP_PATH) ? readFileSync(SNAP_PATH) : JPEG;

const nowS = () => Date.now() / 1000;
const iso = (ms) => new Date(ms).toISOString();
const r1 = (v) => Math.round(v * 10) / 10;
const round = (v, d) => Math.round(v * 10 ** d) / 10 ** d;
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const KST = 9 * 3600e3;
const kstDate = (ms) => new Date(ms + KST).toISOString().slice(0, 10);
const kstHms = (ms) => new Date(ms + KST).toISOString().slice(11, 19).replace(/:/g, '');
const kstHm = (ms) => new Date(ms + KST).toISOString().slice(11, 16);
const kstHmsColon = (ms) => new Date(ms + KST).toISOString().slice(11, 19);
const kstIso = (ms) => `${new Date(ms + KST).toISOString().slice(0, 23)}+09:00`;
const kstAt = (dateStr, h, m = 0) => Date.parse(`${dateStr}T${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:00+09:00`);
const kstMinute = (ms) => ((((ms + KST) / 60e3) % 1440) + 1440) % 1440;
const hex = (n) => randomBytes(n).toString('hex');
const fmtNum = (v) => (Number.isInteger(v) ? String(v) : String(round(v, 1)));
const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);

// ── 시연 상황: 정상 대비 더하는 값 ──
const SHIFT = {
  ok: { temperature: 0, humidity: 0, lux: 0, moisture_pct: 0 },
  warn: { temperature: 0, humidity: 0, lux: -4200, moisture_pct: 0 },
  critical: { temperature: 7.5, humidity: -24, lux: -6500, moisture_pct: -22 },
  offline: { temperature: 0, humidity: 0, lux: 0, moisture_pct: 0 },
};

// ── 작물표: 네이버 Supabase crops(2026-12-04 조회) 그대로 ──
const pp = (on, off) => {
  const m = (s) => { const [h, mm] = s.split(':').map(Number); return h * 60 + mm; };
  return { on, off, on_min: m(on), off_min: m(off) };
};
const CROPS = [
  {
    id: 'rose', name: '미니 장미', source: '사용자 제공 2026-10-06. 근거: https://lilys.ai/digest/11401543/13464080/',
    temp_day: { min: 22, max: 30 }, temp_night: { min: 20, max: 30 }, humidity_day: { min: 60, max: 70 }, humidity_night: { min: 60, max: 70 },
    soil_moisture: { min: 70, max: 80 }, lux_day: { min: 6000, max: 12000 }, photoperiod: pp('01:00', '23:00'),
  },
];
const cropOf = (id) => CROPS.find((c) => c.id === id) ?? null;

// ── 칸·높이 설정 처음 값: 네이버 CUBE001(2026-12-04 조회) ──
const SEED_HOLES = {
  CL: { R1C1: [0.1784, 0.1939], R1C2: [0.3909, 0.1716], R1C3: [0.6129, 0.1843], R1C4: [0.8276, 0.1835], R2C1: [0.1797, 0.4566], R2C2: [0.3903, 0.4548], R2C3: [0.6061, 0.4462], R2C4: [0.8369, 0.4729], R3C1: [0.1884, 0.7364], R3C2: [0.3891, 0.7519], R3C3: [0.6309, 0.7742], R3C4: [0.8418, 0.7709] },
  CR: { R1C1: [0.081, 0.1593], R1C2: [0.2909, 0.182], R1C3: [0.5023, 0.1697], R1C4: [0.7019, 0.1775], R2C1: [0.0744, 0.4436], R2C2: [0.2902, 0.4427], R2C3: [0.4976, 0.4416], R2C4: [0.7061, 0.4402], R3C1: [0.0768, 0.722], R3C2: [0.287, 0.7398], R3C3: [0.505, 0.731], R3C4: [0.7212, 0.7252] },
};
const SEED_PLANTS = [['X', 'O', 'X', 'O'], ['O', 'X', 'O', 'X'], ['X', 'O', 'X', 'O']];
const SEED_CALIB = [
  ['20261203T093806_A', 'A', 36.13, 0.073, '체커보드 재보정', '2026-12-03T09:38:06', 21, 'median-of-pairs'],
  ['20261203T093758_A', 'A', 35.01, 0.073, '줄자 맞춤 1차 계산 (사진 간격, 사용 안 함)', '2026-12-03T09:37:58', 21, 'median-of-pairs'],
  ['20261202T181428_A', 'A', 36.13, 0.073, '체커보드 재보정', '2026-12-02T18:14:28', 21, 'median-of-pairs'],
  ['20261202T181415_A', 'A', 35.01, 0.073, '줄자 맞춤 1차 계산 (사진 간격, 사용 안 함)', '2026-12-02T18:14:15', 21, 'median-of-pairs'],
  ['20261130T130852_A', 'A', 36.5, 0.073, '체커보드 재보정', '2026-11-30T13:08:52', 21, 'median-of-pairs'],
  ['20261130T114817_A', 'A', 40, 0.073, '체커보드 재보정', '2026-11-30T11:48:17', 21, 'median-of-pairs'],
  ['20261127T111348_B', 'B', 33.31, 0.31, '자동 미세 조정', '2026-11-27T11:13:48', null, null],
  ['20261127T110958_initial', 'initial', 33.31, 0.683, '기존 stereo_calib.npz', '2026-11-27T11:09:58', null, 'stereoCalibrate'],
].map(([id, source, baseline_mm, rect_dy_median_px, note, created, pairs_used, method]) => ({ id, source, baseline_mm, rect_dy_median_px, reference_cm: null, note, created, pairs_used, method, created_by: 'seed' }));
const SEED_CALIB_ID = '20261130T130852_A';
const LAYA_REVISION = '2026-11-30_r3-op17';

// ══════════════════════════════════════════════ 가상 큐브 묶음(world)
// shared 면 하나, cookie 면 브라우저(쿠키 mock_sid)마다 하나. 큐브·카메라·사진·알림·등록 코드·시연 상황이 모두 묶음 안에 있다.

function newWorld(id) {
  const w = {
    id, mode: 'ok', modeLog: [{ at: 0, mode: 'ok', from: SHIFT.ok }], offlineSince: null, created: Date.now(), lastSeen: Date.now(), dead: false,
    cubes: {}, cameras: {}, snapshots: [], provisionCodes: [],
    alerts: { items: [], open: new Map(), last: new Map(), range: new Map(), plugSeen: new Set(), started: Date.now(), lastCheck: 0, checks: 0 },
    edge: { mode: false, phase: 'off', since: nowS() - 7200, events: [{ t: nowS() - 7200, msg: '엣지 서버 모드 끔 (연습용)' }] },
    broker: { instance_id: IID, username: `inst-${IID}`, password: null, host: 'smartcubens.duckdns.org', port: 8443, tls: true, app: 'smartcube', ready: true },
    timers: new Set(), conns: new Set(), stats: { valuesRx: 0 },
  };
  for (const sn of CUBE_SNS) addCube(w, sn, { seedCells: true });
  return w;
}

// 묶음이 지워지면(오래 안 씀·상한) 그 묶음의 타이머는 아무것도 하지 않는다
function later(w, ms, fn) {
  const t = setTimeout(() => { w.timers.delete(t); if (!w.dead) fn(); }, ms);
  w.timers.add(t);
  return t;
}
function cancel(w, t) { if (t) { clearTimeout(t); w.timers.delete(t); } }

function dropWorld(w) {
  w.dead = true;
  for (const t of w.timers) clearTimeout(t);
  w.timers.clear();
  for (const close of w.conns) { try { close(); } catch { /* 이미 닫힘 */ } }
  w.conns.clear();
}

const worlds = new Map();
let sharedWorld = null;

function cookieSid(req) {
  const m = /(?:^|;\s*)mock_sid=([0-9a-f]{32})(?:;|$)/.exec(req.headers.cookie ?? '');
  return m ? m[1] : null;
}

function worldFor(req, res) {
  if (SESSIONS === 'shared') {
    sharedWorld ??= newWorld('shared');
    sharedWorld.lastSeen = Date.now();
    return sharedWorld;
  }
  const sid = cookieSid(req);
  let w = sid ? worlds.get(sid) : null;
  if (!w) {
    if (worlds.size >= SESSION_MAX) {
      let oldest = null;
      for (const x of worlds.values()) if (!oldest || x.lastSeen < oldest.lastSeen) oldest = x;
      worlds.delete(oldest.id);
      dropWorld(oldest);
      log(`가상 큐브 묶음 상한(${SESSION_MAX}) — 가장 오래 안 쓴 묶음을 지움`);
    }
    const id = hex(16);
    w = newWorld(id);
    worlds.set(id, w);
    const secure = req.headers['x-forwarded-proto'] === 'https' ? '; Secure' : '';
    res.setHeader('Set-Cookie', `mock_sid=${id}; Path=/; Max-Age=${SESSION_IDLE_S}; HttpOnly; SameSite=Lax${secure}`);
  }
  w.lastSeen = Date.now();
  return w;
}

if (SESSIONS === 'cookie') {
  setInterval(() => {
    const cut = Date.now() - SESSION_IDLE_S * 1000;
    for (const w of [...worlds.values()]) {
      if (w.lastSeen < cut && w.conns.size === 0) { worlds.delete(w.id); dropWorld(w); }
    }
  }, 60e3).unref();
}

// ══════════════════════════════════════════════ 큐브·카메라
function makeCube(w, sn, index) {
  const day = lightOn(kstMinute(Date.now()), CROPS[0]);
  return {
    w, sn,
    session: hex(16),
    seq: 12,
    ip: `192.168.21.${186 + index * 4}`,
    outputs: { fan1: 0, fan2: 100, led1: day ? 60 : 0, led2: 0, pump: false, humid: false, heater: 0 },   // humid·heater 2026-12-06
    smooth: {},
    pumpTimer: null, pumpBoostAt: 0, pumpBoost: 0,
    cal: { air: 20710, water: 11057 },
    crop_id: index === 0 ? 'rose' : null,
    auto: { enabled: index === 0, st: null, lastTick: 0 },
    laya: null,
    sse: 0,
    intervalDays: 1,
    reports: [],
    pending: false, // 등록 코드만 발급되고 장치가 아직 붙지 않은 큐브(설정 보드 장치 등록)
    cells: null, cellsHistory: [], calib: null, jobs: new Map(), uploads: new Map(),
    manual: { temperature: [], humidity: [], moisture_pct: [], lux: [] }, // 센서 값 직접 바꾸기: [{at, offset|null}]
    recent: [],               // 실제로 보낸 값(20초마다, 130분) — 진짜 Laya 에 넘기는 이력
    layaReal: null, layaWhy: null, layaPending: false, layaAskedAt: 0,   // 진짜 Laya 답(MOCK_LAYA_URL)
  };
}

// 등록 코드 발급 때 목록에 들어가는 큐브 — 장치가 붙기 전이라 텔레메트리·카메라가 없다.
function addPendingCube(w, sn) {
  if (w.cubes[sn]) return { cube: w.cubes[sn], already: true };
  w.cubes[sn] = makeCube(w, sn, Object.keys(w.cubes).length);
  w.cubes[sn].pending = true;
  return { cube: w.cubes[sn], already: false };
}

function addCube(w, sn, opts = {}) {
  if (w.cubes[sn]) return { cube: w.cubes[sn], already: true };
  const c = makeCube(w, sn, Object.keys(w.cubes).length);
  w.cubes[sn] = c;
  addCamera(w, sn, 1);
  addCamera(w, sn, 2);
  seedReports(c);
  if (opts.seedCells) seedCells(c);
  return { cube: c, already: false };
}

function addCamera(w, cube, number, name = null) {
  const sn = `${cube}-C${number}`;
  if (w.cameras[sn]) return { cam: w.cameras[sn], already: true };
  const index = Object.keys(w.cameras).length;
  w.cameras[sn] = {
    w, sn, cube, number, name,
    status: { sn, fw: CAM_FW, model: 'CAM-V1', sensor: 'OV5640', stream: 0, heap: 137376 + index * 8, ip: `192.168.21.${215 + index * 4}`, mac: `C8:85:41:E4:4F:${(0xd0 + index).toString(16).toUpperCase()}`, rssi_dbm: -44 - index, chip_temp: null, ota: 'ready', af: 'off' },
    stream: { on: false, since: null, until: null, frames: 0, bytes: 0, last_frame: null, viewers: 0 },
    last_file: null, last_taken: null, erased: false,
  };
  seedSnapshots(w, w.cameras[sn]);
  return { cam: w.cameras[sn], already: false };
}

function cameraInfo(cam) {
  const t = Date.now();
  const w = cam.w;
  const seen = cam.erased ? null : w.mode === 'offline' ? (w.offlineSince ?? nowS()) - 3 : nowS() - 4;
  if (cam.stream.on && cam.stream.until && nowS() > cam.stream.until) { cam.stream.on = false; cam.stream.until = null; }
  return {
    sn: cam.sn, cube: cam.cube, number: cam.number, seen,
    status: { ...cam.status, stream: cam.stream.on ? 1 : 0, rssi_dbm: cam.status.rssi_dbm + Math.round(2 * Math.sin(t / 8e3)) },
    last_file: cam.last_file, last_taken: cam.last_taken,
    stream: { ...cam.stream },
    name: cam.name,
  };
}

// ══════════════════════════════════════════════ 환경 모형: 시각 + 출력 → 측정값
function lightOn(minute, crop) {
  const on = crop.photoperiod.on_min, off = crop.photoperiod.off_min;
  return on < off ? minute >= on && minute < off : minute >= on || minute < off;
}

// 조명 켜짐/꺼짐을 45분 시정수로 따라가는 0~1 (이력의 온도·습도용)
function thermal(minute, crop) {
  const since = (a, b) => (((a - b) % 1440) + 1440) % 1440;
  return lightOn(minute, crop)
    ? 1 - Math.exp(-since(minute, crop.photoperiod.on_min) / 45)
    : Math.exp(-since(minute, crop.photoperiod.off_min) / 45);
}

// 출력이 바뀌면 온도·습도·CO₂ 는 2분 시정수로 따라간다(조도는 바로)
const TAU_MS = 120e3;
function eff(c, key, t) {
  const s = c.smooth[key];
  if (!s) return c.outputs[key] ?? 0;
  return s.to + (s.from - s.to) * Math.exp(-(t - s.at) / TAU_MS);
}
function setOutputs(c, sent) {
  const t = Date.now();
  for (const k of ['fan1', 'fan2', 'led1', 'led2']) {
    if (sent[k] === undefined || sent[k] === c.outputs[k]) continue;
    c.smooth[k] = { from: eff(c, k, t), to: sent[k], at: t };
    c.outputs[k] = sent[k];
  }
}

// 시연 상황을 바꾸면 그때부터 3분 시정수로 옮겨 간다. 이력도 바꾼 시각 이후만 달라진다
const SHIFT_TAU_MS = 180e3;
function shiftAt(w, tMs) {
  const log = w.modeLog;
  let seg = log[0];
  for (let i = log.length - 1; i >= 0; i--) if (log[i].at <= tMs) { seg = log[i]; break; }
  const to = SHIFT[seg.mode] ?? SHIFT.ok;
  const k = 1 - Math.exp(-Math.max(0, tMs - seg.at) / SHIFT_TAU_MS);
  return Object.fromEntries(Object.keys(to).map((key) => [key, seg.from[key] + (to[key] - seg.from[key]) * k]));
}
function setMode(w, mode) {
  const t = Date.now();
  for (const c of Object.values(w.cubes)) for (const k of SENSOR_KEYS) setManual(c, k, null);
  w.modeLog.push({ at: t, mode, from: shiftAt(w, t) });
  if (w.modeLog.length > 60) w.modeLog.splice(1, 1);
  if (mode === 'offline' && w.mode !== 'offline') w.offlineSince = t / 1000;
  if (mode !== 'offline') w.offlineSince = null;
  w.mode = mode;
}

// live=false 는 이력용: 광주기대로 LED 70 %, 배기팬 꺼짐이었다고 본다
// 센서 값 직접 바꾸기: 그 시각에 걸려 있던 더할 값(없으면 0). 이력도 바꾼 시각 이후만 달라진다
const SENSOR_KEYS = ['temperature', 'humidity', 'moisture_pct', 'lux'];
function manualAt(c, key, tMs) {
  const log = c.manual?.[key];
  if (!log?.length) return 0;
  for (let i = log.length - 1; i >= 0; i--) if (log[i].at <= tMs) return log[i].offset ?? 0;
  return 0;
}
function manualSet(c, key) {
  const log = c.manual[key];
  return log.length && log[log.length - 1].offset !== null ? log[log.length - 1] : null;
}
function setManual(c, key, value) {
  const t = Date.now();
  const log = c.manual[key];
  if (value === null) { if (manualSet(c, key)) log.push({ at: t, offset: null, value: null }); }
  else log.push({ at: t, offset: value - sample(c, t, true, key)[key], value });
  if (log.length > 40) log.splice(0, log.length - 40);
}

function sample(c, tMs, live = false, skipManual = null) {
  const man = (key) => (key === skipManual ? 0 : manualAt(c, key, tMs));
  const w = c.w;
  const crop = cropOf(c.crop_id) ?? CROPS[0];
  const minute = kstMinute(tMs);
  const day = lightOn(minute, crop);
  const th = thermal(minute, crop);
  const s = shiftAt(w, tMs);
  const w1 = Math.sin(tMs / 1.7e6), w2 = Math.sin(tMs / 4.1e5 + 1), w3 = Math.sin(tMs / 6.6e5 + 2);
  const ledHeat = live ? eff(c, 'led1', tMs) : 70 * th;
  const fan = live ? eff(c, 'fan1', tMs) : 0;
  const temperature = 21.2 + 0.05 * ledHeat - 0.022 * fan + 0.35 * w1 + 0.2 * w2 + s.temperature + man('temperature');
  const humidity = clamp(66 - 0.05 * ledHeat - 0.07 * fan - 1.5 * w1 + 0.6 * w3 + s.humidity + man('humidity'), 0, 100);
  const ledNow = live ? c.outputs.led1 : day ? 70 : 0;
  const lux = clamp((ledNow > 0 ? (8000 + 300 * w3) * (ledNow / 70) + s.lux : 0) + man('lux'), 0, 100000);
  // 00:15·06:15·12:15·18:15 급수 뒤 서서히 마르는 톱니
  const age = (((minute - 15) % 360) + 360) % 360;
  let moisture = 71 + 8 * Math.exp(-age / 200) + 0.4 * w2 + s.moisture_pct + man('moisture_pct');
  if (live && c.pumpBoost > 0) {
    const dt = tMs - c.pumpBoostAt;
    moisture += c.pumpBoost * (1 - Math.exp(-dt / 60e3)) * Math.exp(-dt / 1.44e7);
  }
  moisture = clamp(moisture, 0, 100);
  const co2 = 430 + 560 * (1 - fan / 100) * (1 - 0.35 * th) + 25 * w2;
  const o = live ? c.outputs : { fan1: 0, fan2: 100, led1: day ? 70 : 0, led2: 0, pump: false, humid: false, heater: 0 };
  const amps = 0.42 + 2.9 * (o.led1 + o.led2) / 100 + 0.35 * (o.fan1 + o.fan2) / 100 + (o.pump ? 0.9 : 0) + 0.03 * w3;
  const raw = Math.round(c.cal.air - (moisture / 100) * (c.cal.air - c.cal.water));
  return {
    moisture_raw: raw, moisture_v: Math.round(raw * 0.125) / 1000, moisture_pct: r1(moisture),
    temperature: r1(temperature), humidity: r1(humidity), lux: r1(lux),
    temp_1: r1(temperature - 1.4), hum_1: r1(humidity + 5.2), temp_2: r1(temperature + 0.4), hum_2: r1(humidity - 6.1), temp_3: r1(temperature + 1.1), hum_3: r1(humidity + 3.1),
    lux_1: r1(lux * 0.89), lux_2: r1(lux * 1.11),
    soil_temp: r1(temperature - 1.3), soil_vwc: r1(moisture * 0.42), soil_ec: Math.round(610 + 4 * (moisture - 75) + 8 * w1), soil_salinity: Math.round(305 + 2 * (moisture - 75)),
    soil_n: 38, soil_p: 22, soil_k: 95, soil_ph: r1(6.2 + 0.15 * Math.sin(tMs / 6e4)),
    co2_ppm: Math.round(co2), power_v: round(12.12 - 0.012 * amps, 2), power_a: round(amps, 3),
    fan1: o.fan1, fan2: o.fan2, led1: o.led1, led2: o.led2, pump: o.pump,
    humid: o.humid === true, heater: o.heater ?? 0,   // 2026-12-06 값만 보고(온습도 변화는 흉내 내지 않음)
    motor_duty: o.pump ? 100 : 0, motor_set: o.pump ? 100 : 0,
  };
}

function telemetry(c) {
  const t = Date.now();
  const m = sample(c, t, true);
  return {
    session: c.session, uptime_ms: t - c.w.created + 60_380_409, applied_seq: c.seq,
    ads1115_ok: true, moisture_calibrated: true, soil_sensor_ok: true,
    moisture_raw: m.moisture_raw, moisture_v: m.moisture_v, moisture_pct: m.moisture_pct,
    fan1_rpm: -1, fan2_rpm: -1, fan1_rpm2: -1, fan2_rpm2: -1,
    led1: m.led1, led2: m.led2, pump: m.pump, fan1: m.fan1, fan2: m.fan2,
    humid: m.humid, heater: m.heater,   // 제어기 cube-devkit-1.8.6 텔레메트리(2026-12-06)
    lease_active: false, pump_locked: false, rssi_dbm: -48 + Math.round(2 * Math.sin(t / 9e3)),
    fan1_stall: 0, fan2_stall: 0, motor_duty: m.motor_duty, motor_set: m.motor_set, led_freq: 25000, led_mode: 0, diag_mode: false,
    temperature: m.temperature, humidity: m.humidity, lux: m.lux,
    temp_1: m.temp_1, hum_1: m.hum_1, temp_2: m.temp_2, hum_2: m.hum_2, temp_3: m.temp_3, hum_3: m.hum_3, sht45_count: 3,
    lux_1: m.lux_1, lux_2: m.lux_2, bh1750_count: 2, chip_temp: null,
    soil_rs485_ok: true, soil_temp: m.soil_temp, soil_vwc: m.soil_vwc, soil_ec: m.soil_ec, soil_salinity: m.soil_salinity,
    soil_n: m.soil_n, soil_p: m.soil_p, soil_k: m.soil_k, soil_ph: m.soil_ph,
    co2_ok: true, co2_ppm: m.co2_ppm, power_v: m.power_v, power_a: m.power_a, ina226_ok: true,
  };
}

const statusFrame = (c) => ({
  name: 'helpai.cube', vendor: 'HelpAI', model: 'CUBE-V1', sn: c.sn, fw: FW, ip: c.ip, transport: 'wifi-mqtt-tls',
  session: c.session, last_received_seq: c.seq, outputs_enabled: true, lease_ms: 0, pump_max_ms: PUMP_MAX_MS, protocol: 'ag-value-v1',
  fan_fault: 0, fan2_enabled: 1, motor_fault: 0, motor_min_duty: 83, led_fault: 0, led_mode: 0, led_modes: '25kHz',
  air: c.cal.air, water: c.cal.water, ads1115_ok: true, soil_sensor_ok: true, cal_pending: false, diag_mode: false,
  sht45_count: 3, sht45_mux: true, sht_model: 'SHT4x', bh1750_ok: true, bh1750_addr: 35, bh1750_count: 2, sht45_channels: '3,4,6', bh1750_channels: '5,7',
  ina226_ok: true, ina226_addr: 64, ina226_channel: 2, soil_rs485_ok: true, soil_rs485_addr: 2, co2_ok: true, ota: 'ready', console: 'ready',
});

// 2026-12-07 큐브 전원(플러그 흉내)을 끄면 그 큐브만 통신 끊김처럼 — 값 · 상태가 멈추고 명령을 받지 않는다(카메라는 그대로)
const cubeOff = (c) => c.w.mode === 'offline' || c.powerOffAt != null;
const offSince = (c) => Math.min(c.w.mode === 'offline' ? (c.w.offlineSince ?? nowS()) : Infinity, c.powerOffAt ?? Infinity);
// 큐브가 마지막으로 값을 보낸 시각(초). 통신 끊김이면 끊긴 시각에 멈춘다
const seenOf = (c) => (c.pending ? null : cubeOff(c) ? offSince(c) : nowS() - 1.5);
const cubeSummary = (c) => ({ sn: c.sn, session: c.pending ? null : c.session, seen: seenOf(c), has_values: !c.pending, crop_id: c.crop_id, auto_mode: c.auto.enabled });

// ══════════════════════════════════════════════ 사람 제어
function startPump(c, boost = 8, ms = PUMP_MAX_MS) {
  cancel(c.w, c.pumpTimer);
  c.outputs.pump = true;
  c.pumpBoostAt = Date.now();
  c.pumpBoost = boost;
  c.pumpTimer = later(c.w, ms, () => { c.outputs.pump = false; c.pumpTimer = null; c.seq += 1; });
}

function stopPump(c) {
  cancel(c.w, c.pumpTimer);
  c.pumpTimer = null;
  c.outputs.pump = false;
}

function applyControl(c, body) {
  const sent = {};
  for (const k of ['fan1', 'fan2', 'led1', 'led2']) {
    if (body[k] === undefined) continue;
    const v = Number(body[k]);
    if (!Number.isFinite(v) || v < 0 || v > 100) return { sn: c.sn, seq: c.seq, sent: {}, result: 'invalid_fields' };
    sent[k] = Math.round(v);
  }
  if (body.pump !== undefined) {
    if (typeof body.pump !== 'boolean') return { sn: c.sn, seq: c.seq, sent: {}, result: 'invalid_fields' };
    sent.pump = body.pump;
  }
  // 2026-12-06 가습 켜기·끄기 · 가열 0~100 % (api 0.9.22 · 제어기 1.8.6)
  if (body.humid !== undefined) {
    if (typeof body.humid !== 'boolean') return { sn: c.sn, seq: c.seq, sent: {}, result: 'invalid_fields' };
    sent.humid = body.humid;
  }
  if (body.heater !== undefined) {
    const v = Number(body.heater);
    if (!Number.isFinite(v) || v < 0 || v > 100) return { sn: c.sn, seq: c.seq, sent: {}, result: 'invalid_fields' };
    sent.heater = Math.round(v);
  }
  if (cubeOff(c)) return status({ detail: '큐브가 연결돼 있지 않습니다(통신 끊김)' }, 503);
  setOutputs(c, sent);
  if (sent.humid !== undefined) c.outputs.humid = sent.humid;
  if (sent.heater !== undefined) c.outputs.heater = sent.heater;
  c.seq += 1;
  if (sent.pump === true && !c.pumpTimer) startPump(c);
  else if (sent.pump === false) stopPump(c);
  // 사람이 조작하면 그 큐브의 자동 제어는 꺼진다(실제 api 규칙)
  if (c.auto.enabled) { c.auto.enabled = false; c.auto.st = null; }
  return { sn: c.sn, seq: c.seq, sent, result: 'ok' };
}

// ══════════════════════════════════════════════ Laya 답 흉내
// 실제: 수집기가 1분마다 젯슨 Laya 에 묻고 기록 → api 가 90초 안의 마지막 답을 쓴다. 여기서는 1분마다 지금 값으로 답을 만든다.
const FAN_STEPS = [0, 33, 66, 100];
const LAYA_CHOICE_MIN = 0.75, LAYA_NOUL_MIN = 0.9, LAYA_SUSPECT_MIN = 0.8;

function rangesOf(crop, day) {
  return {
    temp: day ? crop.temp_day : crop.temp_night, humidity: day ? crop.humidity_day : crop.humidity_night,
    soil_moisture: crop.soil_moisture, lux: day ? crop.lux_day : null,
  };
}

function conf(seed) { // 0.88 ~ 0.995, 같은 분·같은 질문이면 같은 값
  const x = Math.sin(seed * 12.9898) * 43758.5453;
  return round(0.88 + 0.115 * (x - Math.floor(x)), 4);
}

// 식물 스트레스 이유(수집기 labeler.stress_reasons 꼴: 코드·값·경계·낮밤)
function stressReasons(v, crop, day) {
  const rg = rangesOf(crop, day);
  const phase = day ? 'day' : 'night';
  const out = [];
  if (v.temperature < rg.temp.min) out.push({ code: 'temp_low', value: v.temperature, limit: rg.temp.min, phase });
  else if (v.temperature > rg.temp.max) out.push({ code: 'temp_high', value: v.temperature, limit: rg.temp.max, phase });
  if (v.humidity < rg.humidity.min) out.push({ code: 'humidity_low', value: v.humidity, limit: rg.humidity.min, phase });
  else if (v.humidity > rg.humidity.max) out.push({ code: 'humidity_high', value: v.humidity, limit: rg.humidity.max, phase });
  if (v.moisture_pct > rg.soil_moisture.max) out.push({ code: 'soil_wet', value: v.moisture_pct, limit: rg.soil_moisture.max });
  if (day && v.lux < rg.lux.min && v.led1 >= 100) out.push({ code: 'lux_low_led_max', value: v.lux, limit: rg.lux.min });
  return out;
}

function layaAnswer(c, nowMs) {
  const w = c.w;
  if (cubeOff(c) || c.pending) return { ans: null, why: '수집기 기록이 90초 넘게 없음(큐브 값 없음)' };
  if (LAYA_URL) return realLayaAnswer(c, nowMs);
  const minuteKey = Math.floor(nowMs / 60e3);
  if (c.laya && c.laya.key === minuteKey) {
    return { ans: { ...c.laya.ans, age: round(nowMs / 1000 - c.laya.ans.t, 1) }, why: null };
  }
  const crop = cropOf(c.crop_id) ?? CROPS[0];
  const day = lightOn(kstMinute(nowMs), crop);
  const rg = rangesOf(crop, day);
  const v = telemetry(c);
  const idx = FAN_STEPS.reduce((b, s, i) => (Math.abs(s - v.fan1) < Math.abs(FAN_STEPS[b] - v.fan1) ? i : b), 0);
  let fan = 'hold';
  if (v.temperature > rg.temp.max || v.humidity > rg.humidity.max) fan = 'up';
  else if (v.temperature < rg.temp.min || v.humidity < rg.humidity.min) fan = idx > 0 ? 'off' : 'hold';
  else if (idx > 0 && v.temperature <= rg.temp.max - 1 && v.humidity <= rg.humidity.max - 5) fan = 'down';
  let light = 'off';
  if (day) light = v.lux < rg.lux.min ? 'increase' : v.lux > rg.lux.max ? 'decrease' : 'hold';
  const outs = [
    v.temperature < rg.temp.min || v.temperature > rg.temp.max,
    v.humidity < rg.humidity.min || v.humidity > rg.humidity.max,
    v.moisture_pct < rg.soil_moisture.min || v.moisture_pct > rg.soil_moisture.max,
    day && (v.lux < rg.lux.min || v.lux > rg.lux.max),
  ].filter(Boolean).length;
  const stress = ['none', 'mild', 'moderate', 'severe'][Math.min(3, outs)];
  const t = minuteKey * 60 + 3;
  const ans = {
    t, age: round(nowMs / 1000 - t, 1), revision: LAYA_REVISION,
    top: { fan_action: fan, light_action: light, irrigate_now: v.moisture_pct < rg.soil_moisture.min ? 'true' : 'false', plant_stress: stress, data_suspect: 'false' },
    confidence: { fan_action: conf(minuteKey + 1), light_action: conf(minuteKey + 2), irrigate_now: round(Math.max(0.91, conf(minuteKey + 3)), 4), plant_stress: conf(minuteKey + 4), data_suspect: conf(minuteKey + 5) },
    reasons: stressReasons(v, crop, day),
  };
  c.laya = { key: minuteKey, ans };
  return { ans, why: null };
}

// ── 진짜 Laya (MOCK_LAYA_URL = AWS 중계) ──
// 중계가 네이버 수집기와 같은 코드로 상태 문장을 만들어 젯슨 Laya 에 묻고 답(확신 보정 포함)·기준 판단의 이유를 돌려준다.
// 답이 없으면(중계 상한·젯슨 끊김·오류) 실제 api 처럼 Laya 연결 끊김 → 자동 제어는 규칙(사용자 "규칙으로").
function realLayaAnswer(c, nowMs) {
  if (!c.layaPending && nowMs - c.layaAskedAt >= LAYA_ASK_MS) void askLaya(c);
  const r = c.layaReal;
  if (r && nowMs / 1000 - r.t <= LAYA_MAX_AGE_S) return { ans: { ...r, age: round(nowMs / 1000 - r.t, 1) }, why: null };
  return { ans: null, why: c.layaWhy ?? 'Laya 답을 기다리는 중' };
}

function recordRecent(c, nowMs) {
  const last = c.recent[c.recent.length - 1];
  if (last && nowMs - last.t < 20e3) return;
  const v = telemetry(c);
  c.recent.push({ t: nowMs, temperature: v.temperature, humidity: v.humidity, moisture_pct: v.moisture_pct, pump: v.pump ? 1 : 0, led1: v.led1, fan1: v.fan1 });
  while (c.recent.length && nowMs - c.recent[0].t > 130 * 60e3) c.recent.shift();
}

const isoUtc = (ms) => new Date(ms).toISOString().replace('Z', '+00:00');

// 1분 평균 이력(서버 api history?every=1m 과 같은 줄 모양). 실제로 보낸 값이 있으면 그것, 없으면 모형 값
function layaHistoryRows(c, nowMs, minutes, fields) {
  const rows = [];
  const start = Math.floor((nowMs - minutes * 60e3) / 60e3) * 60e3;
  for (let t = start; t <= nowMs; t += 60e3) {
    const got = c.recent.filter((x) => x.t >= t && x.t < t + 60e3);
    let v;
    if (got.length) {
      v = {};
      for (const f of fields) v[f] = f === 'pump' ? Math.max(...got.map((x) => x[f])) : got.reduce((a, x) => a + x[f], 0) / got.length;
    } else {
      const sm = sample(c, t, t >= c.w.created);
      v = Object.fromEntries(fields.map((f) => [f, f === 'pump' ? (sm.pump ? 1 : 0) : sm[f]]));
    }
    for (const f of fields) if (typeof v[f] === 'number') rows.push({ time: isoUtc(t + 60e3), field: f, value: round(v[f], 2) });
  }
  return rows;
}

async function askLaya(c) {
  const w = c.w;
  const nowMs = Date.now();
  c.layaPending = true;
  c.layaAskedAt = nowMs;
  try {
    const st = c.auto.enabled ? c.auto.st : null;
    const payload = {
      sn: c.sn,
      values: { sn: c.sn, seen: seenOf(c), session: c.session, values: telemetry(c) },
      status: { sn: c.sn, status: statusFrame(c) },
      auto: {
        sn: c.sn, crop_id: c.crop_id, crop: cropOf(c.crop_id), crop_invalid: null, enabled: c.auto.enabled,
        state: st ? { phase: st.phase, rules: st.rules, alerts: st.alerts, paused: st.paused, last_eval: st.last_eval, last_action: st.last_action, pump_count: st.pump_count, pump_last_at: st.pump_last_at || null } : null,
      },
      history_rows: layaHistoryRows(c, nowMs, LAYA_HISTORY_MIN, LAYA_HISTORY_FIELDS),
    };
    if (!st?.pump_last_at) {
      const midnight = Date.parse(`${kstDate(nowMs)}T00:00:00+09:00`);
      payload.pump_rows = layaHistoryRows(c, nowMs, Math.max(61, Math.ceil((nowMs - midnight) / 60e3) + 1), ['pump']);
    }
    const r = await fetch(`${LAYA_URL}/ask`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload), signal: AbortSignal.timeout(20e3),
    });
    const body = await r.json().catch(() => ({}));
    if (w.dead) return;
    const m = body.model ?? {};
    if (r.status === 429) c.layaWhy = `AWS Laya 중계 상한으로 이번 판단은 규칙 (${body.error ?? 'HTTP 429'})`;
    else if (!r.ok) c.layaWhy = `Laya 중계 오류 HTTP ${r.status}${body.error ? `: ${body.error}` : ''}`;
    else if (m.error || m.skipped || !m.top) c.layaWhy = `Laya 답 없음: ${m.error ?? m.skipped ?? body.skipped ?? '빈 답'}`;
    else if (Array.isArray(m.mismatch) && m.mismatch.length) c.layaWhy = `Laya 묶음 불일치: ${m.mismatch.join(', ')}`;
    else {
      c.layaReal = {
        t: Date.parse(body.t) / 1000 || nowMs / 1000, revision: m.revision, top: m.top, confidence: m.confidence,
        reasons: body.baseline_reasons?.plant_stress ?? [], suspectReasons: body.baseline_reasons?.data_suspect ?? [],
        latencyMs: m.latency_ms, real: true,
      };
      c.layaWhy = null;
    }
  } catch (e) {
    c.layaWhy = `Laya 중계에 닿지 않음: ${e?.name === 'TimeoutError' ? '시간 초과' : e?.message ?? e}`;
  } finally {
    c.layaPending = false;
  }
}

const layaSummary = (ans, why, suspect) => (ans === null
  ? { connected: false, reason: why }
  : { connected: true, t: ans.t, age: ans.age, revision: ans.revision, answers: ans.top, confidence: ans.confidence, suspect });

// ══════════════════════════════════════════════ 자동 제어 (실제 api app/autoctl.py 판정을 옮김)
const AUTO_INTERVAL_S = 10, TEMP_BAND = 1, HUM_BAND = 5, FAN_HOLD_S = 120, PUMP_PULSE_S = 5, PUMP_WAIT_S = 3600, PUMP_MAX_PER_DAY = 4;
const LED_STEP = 10, LED_DAY_START = 50, STALE_S = 30, EVENTS_KEEP = 20;

function newAutoState() {
  return {
    fan_idx: null, fan_changed_at: 0, led: null, was_day: null,
    pump_last_at: 0, pump_day: null, pump_count: 0, pump_until: 0, pump_started_at: 0,
    fails: 0, paused: null, last_action: null, last_eval: null, rules: [], alerts: [], phase: null, excursions: {}, events: [],
    laya_fan_t: null, laya_led_t: null, laya_pump_t: null, laya: null, source: null,
  };
}

function nearestStep(v) {
  if (typeof v !== 'number') return 0;
  let best = 0;
  for (let i = 1; i < FAN_STEPS.length; i++) if (Math.abs(FAN_STEPS[i] - v) < Math.abs(FAN_STEPS[best] - v)) best = i;
  return best;
}

function excursion(st, item, x, rng, now) {
  const cur = st.excursions[item];
  let side = null;
  if (typeof x === 'number' && rng) side = x < rng.min ? 'low' : x > rng.max ? 'high' : null;
  if (side && (!cur || cur.side !== side)) {
    st.excursions[item] = { side, since: now, value: x, min: rng.min, max: rng.max };
    st.events.push({ t: now, item, event: 'start', side, value: x });
  } else if (side && cur) cur.value = x;
  else if (!side && cur && (typeof x === 'number' || !rng)) {
    delete st.excursions[item];
    st.events.push({ t: now, item, event: 'end', value: x });
  }
  if (st.events.length > EVENTS_KEEP) st.events.splice(0, st.events.length - EVENTS_KEEP);
}

const confOf = (ans, q) => Number(ans?.confidence?.[q] ?? 0);

function evaluate(crop, values, valuesAge, st, now, lay, layWhy) {
  const day = lightOn(kstMinute(now * 1000), crop);
  const trng = day ? crop.temp_day : crop.temp_night, hrng = day ? crop.humidity_day : crop.humidity_night;
  const srng = crop.soil_moisture, lrng = crop.lux_day;
  const out = { desired: null, rules: [], alerts: [], pump_start: false, phase: day ? 'day' : 'night', readings: {}, source: { fan: 'rules', led: 'rules', pump: 'rules' }, laya: layaSummary(lay, layWhy, false) };
  if (!values || valuesAge === null || valuesAge > STALE_S) {
    out.alerts.push(`센서 점검 필요: 보고가 ${STALE_S}초 넘게 없음`);
    return out;
  }
  const t = values.temperature, h = values.humidity, soil = values.moisture_pct, lux = values.lux;
  const repFan = values.fan1, repLed = values.led1;
  out.readings = { temperature: t, humidity: h, moisture_pct: soil, lux, fan1: repFan, led1: repLed, pump: values.pump === true };
  excursion(st, 'temp', t, trng, now);
  excursion(st, 'humidity', h, hrng, now);
  excursion(st, 'soil_moisture', soil, srng, now);
  excursion(st, 'lux', day ? lux : null, day ? lrng : null, now);

  const suspect = lay !== null && lay.top.data_suspect === 'true' && confOf(lay, 'data_suspect') >= LAYA_SUSPECT_MIN;
  if (lay !== null) {
    out.laya.suspect = suspect;
    const low = {};
    for (const [q, mn] of [['fan_action', LAYA_CHOICE_MIN], ['light_action', LAYA_CHOICE_MIN], ['irrigate_now', LAYA_NOUL_MIN]]) if (confOf(lay, q) < mn) low[q] = confOf(lay, q);
    if (Object.keys(low).length) out.laya.low_confidence = low;
  }
  if (suspect) out.rules.push(`Laya: 데이터 이상(확신 ${confOf(lay, 'data_suspect').toFixed(2)}) — 출력 유지`);

  // 배기팬
  if (st.fan_idx === null) st.fan_idx = nearestStep(repFan);
  const idx = st.fan_idx;
  let fanOut = FAN_STEPS[idx];
  if (suspect) { out.source.fan = 'laya-hold'; fanOut = repFan; st.fan_idx = nearestStep(repFan); }
  else {
    const applied = repFan === FAN_STEPS[idx];
    const held = st.fan_changed_at && now - st.fan_changed_at < FAN_HOLD_S;
    let want = idx, why = null;
    const fa = lay?.top?.fan_action;
    const useLaya = ['off', 'down', 'hold', 'up'].includes(fa) && confOf(lay, 'fan_action') >= LAYA_CHOICE_MIN;
    if (useLaya) {
      out.source.fan = 'laya';
      if (fa === 'off') { want = 0; why = 'Laya 끔'; }
      else if (fa === 'up') { want = Math.min(idx + 1, 3); why = 'Laya 올림'; }
      else if (fa === 'down') { want = Math.max(idx - 1, 0); why = 'Laya 내림'; }
      if ((fa === 'up' || fa === 'down') && st.laya_fan_t === lay.t) want = idx;
      if (why) why += ` (확신 ${confOf(lay, 'fan_action').toFixed(2)})`;
    } else if (t < trng.min) { want = 0; why = '온도 낮음'; }
    else if (t > trng.max) { want = Math.min(idx + 1, 3); why = '온도 높음'; }
    else if (h > hrng.max) { want = Math.min(idx + 1, 3); why = '습도 높음'; }
    else if (h < hrng.min) { want = 0; why = '습도 낮음'; }
    else if (idx > 0 && t <= trng.max - TEMP_BAND && h <= hrng.max - HUM_BAND) { want = idx - 1; why = '범위 안으로 돌아옴'; }
    if (why) out.rules.push(`배기팬: ${why}`);
    if (want !== idx && applied && !held) {
      st.fan_idx = want;
      st.fan_changed_at = now;
      if (useLaya) st.laya_fan_t = lay.t;
    }
    fanOut = FAN_STEPS[st.fan_idx];
  }

  // LED
  if (!day) st.led = 0;
  else if (suspect) {
    out.source.led = 'laya-hold';
    st.led = st.was_day === false ? LED_DAY_START : repLed ?? st.led ?? LED_DAY_START;
  } else if (st.was_day === false) st.led = LED_DAY_START;
  else if (st.led === null) st.led = repLed ?? LED_DAY_START;
  else if (repLed === st.led) {
    const la = lay?.top?.light_action;
    if (['decrease', 'hold', 'increase'].includes(la) && confOf(lay, 'light_action') >= LAYA_CHOICE_MIN) {
      out.source.led = 'laya';
      if (st.laya_led_t !== lay.t) {
        const cf = confOf(lay, 'light_action').toFixed(2);
        if (la === 'increase' && st.led < 100) { st.led = Math.min(100, st.led + LED_STEP); st.laya_led_t = lay.t; out.rules.push(`LED: Laya 올림 (확신 ${cf})`); }
        else if (la === 'decrease' && st.led > 0) { st.led = Math.max(0, st.led - LED_STEP); st.laya_led_t = lay.t; out.rules.push(`LED: Laya 줄임 (확신 ${cf})`); }
      }
    } else if (lux < lrng.min && st.led < 100) { st.led = Math.min(100, st.led + LED_STEP); out.rules.push('LED: 조도 낮음'); }
    else if (lux > lrng.max && st.led > 0) { st.led = Math.max(0, st.led - LED_STEP); out.rules.push('LED: 조도 높음'); }
  }
  st.was_day = day;

  // 급수
  let pump = now < st.pump_until;
  const today = kstDate(now * 1000);
  if (st.pump_day !== today) { st.pump_day = today; st.pump_count = 0; }
  if (suspect) out.source.pump = 'laya-hold';
  else if (!pump) {
    const ia = lay?.top?.irrigate_now;
    const useLaya = (ia === 'true' || ia === 'false') && confOf(lay, 'irrigate_now') >= LAYA_NOUL_MIN;
    let wantPulse, label;
    if (useLaya) { out.source.pump = 'laya'; wantPulse = ia === 'true' && st.laya_pump_t !== lay.t; label = `Laya 급수 (확신 ${confOf(lay, 'irrigate_now').toFixed(2)})`; }
    else { wantPulse = soil < srng.min; label = '토양 건조'; }
    if (wantPulse) {
      if (st.pump_count >= PUMP_MAX_PER_DAY) out.rules.push(`급수: 오늘 ${PUMP_MAX_PER_DAY}회 다 씀`);
      else if (st.pump_last_at && now - st.pump_last_at < PUMP_WAIT_S) out.rules.push('급수: 재급수 대기 중');
      else {
        out.rules.push(`급수: ${label}`);
        out.pump_start = true;
        pump = true;
        if (useLaya) st.laya_pump_t = lay.t;
      }
    }
  }
  out.desired = { fan1: fanOut, led1: st.led, pump };
  return out;
}

function tickAuto(c, nowMs) {
  if (!c.auto.enabled || c.pending) return;
  const crop = cropOf(c.crop_id);
  if (!crop) return;
  if (nowMs - c.auto.lastTick < AUTO_INTERVAL_S * 1000) return;
  c.auto.lastTick = nowMs;
  const now = nowMs / 1000;
  const st = (c.auto.st ??= newAutoState());
  if (st.paused) return;
  const off = cubeOff(c);
  const values = off ? null : telemetry(c);
  const age = off ? now - offSince(c) : 1.5;
  const { ans, why } = layaAnswer(c, nowMs);
  const res = evaluate(crop, values, age, st, now, ans, why);
  Object.assign(st, { last_eval: now, rules: res.rules, alerts: res.alerts, phase: res.phase, laya: res.laya, source: res.source });
  if (!res.desired) return;
  const body = {};
  if (res.readings.fan1 !== res.desired.fan1) body.fan1 = res.desired.fan1;
  if (res.readings.led1 !== res.desired.led1) body.led1 = res.desired.led1;
  if (Boolean(res.readings.pump) !== res.desired.pump) body.pump = res.desired.pump;
  if (!Object.keys(body).length) return;
  const full = { ...res.desired };
  setOutputs(c, full);
  c.seq += 1;
  if (res.pump_start) {
    st.pump_last_at = now; st.pump_count += 1; st.pump_until = now + PUMP_PULSE_S; st.pump_started_at = now;
    startPump(c, 3, PUMP_PULSE_S * 1000);
    later(c.w, PUMP_PULSE_S * 1000, () => {
      const s2 = c.auto.st;
      if (!s2 || s2.pump_started_at !== now) return;
      s2.pump_until = 0;
      s2.last_action = { t: nowS(), sent: { pump: false, fan1: FAN_STEPS[s2.fan_idx ?? 0], led1: s2.led ?? 0 }, result: 'ok', rules: ['급수: 펄스 끝'] };
    });
  } else if (!full.pump && c.outputs.pump && !c.pumpTimer) c.outputs.pump = false;
  st.last_action = { t: now, sent: full, result: 'ok', rules: [...res.rules], source: res.source };
}

function autoView(c) {
  tickAuto(c, Date.now());
  const crop = cropOf(c.crop_id);
  const st = c.auto.enabled ? c.auto.st : null;
  const state = st ? {
    phase: st.phase, rules: st.rules, alerts: st.alerts, excursions: st.excursions, events: st.events, paused: st.paused, fails: st.fails,
    last_eval: st.last_eval, last_action: st.last_action, pump_count: st.pump_count, pump_last_at: st.pump_last_at, laya: st.laya, source: st.source,
  } : null;
  return { sn: c.sn, crop_id: c.crop_id, crop, crop_invalid: null, enabled: c.auto.enabled, available: true, interval_s: AUTO_INTERVAL_S, state };
}

// ══════════════════════════════════════════════ 알림 이력 (실제 api app/alerts.py 판단을 옮김)
const ALERT_CHECK_S = 30, ALERT_OFFLINE_S = 60, ALERT_REPEAT_S = 1800;
const ALERT_RANGE_S = Math.max(10, Number(process.env.MOCK_ALERT_RANGE_S ?? 600) || 600);
const RANGE_ITEMS = [['temp', 'temperature', '온도가', '°C'], ['humidity', 'humidity', '습도가', '%'], ['soil_moisture', 'moisture_pct', '토양 수분이', '%'], ['lux', 'lux', '조도가', ' lux']];
const SENDER_KIND = { offline: '서버 api · 통신 감시', out_of_range: '서버 api · 범위 감시', sensor_check: '서버 api · 자동 제어 규칙', auto_control: '서버 api · 자동 제어 규칙' };
// 실제 api app/alerts.py REASON_WORDS (수집기 baseline_reasons.data_suspect 코드 → 본문 문구)
const REASON_WORDS = {
  stale: '센서 값이 30초 넘게 안 들어옴', missing_temp_humidity: '온습도 값 없음', missing_lux: '조도 값 없음', soil_sensor: '토양수분센서 값 없음',
  stuck_temperature: '온도·습도가 30분째 그대로', no_rise_after_watering: '급수 뒤 토양 수분이 오르지 않음', led_high_lux_low: 'LED가 켜져 있는데 조도가 낮음',
  temp_spike: '온도가 갑자기 튐', temp_humidity_mismatch: '온도가 크게 변했는데 습도가 반응하지 않음', temp_no_response: 'LED·팬을 바꿨는데 온도가 반응하지 않음',
};
const reasonText = (codes) => { const ws = (codes ?? []).map((r) => REASON_WORDS[r]).filter(Boolean); return ws.length ? ` — ${ws.join(', ')}` : ''; };

const STRESS_WORDS = {
  temp_low: ['온도', '°C', '최저', true, '낮음', true, ''], temp_high: ['온도', '°C', '최고', true, '높음', true, ''],
  humidity_low: ['습도', '%', '최저', true, '낮음', true, ''], humidity_high: ['습도', '%', '최고', true, '높음', true, ''],
  soil_wet: ['토양 수분', '%', '최대', false, '높음', false, ''], lux_low_led_max: ['조도', ' lux', '최저', false, '낮음', false, 'LED 최대인데 '],
};

function stressText(reasons) {
  const parts = [];
  for (const r of reasons ?? []) {
    const wd = STRESS_WORDS[r.code];
    if (!wd) continue;
    const [name, unit, edge, phased, side, diff, pre] = wd;
    const phase = phased ? { day: '낮 ', night: '밤 ' }[r.phase] ?? '' : '';
    const by = diff ? ` ${fmtNum(round(Math.abs(r.value - r.limit), 1))}${unit}` : '';
    parts.push(`${name} ${fmtNum(r.value)}${unit}, ${pre}${phase}${edge} ${fmtNum(r.limit)}${unit}보다${by} ${side}`);
  }
  return parts.length ? ` — ${parts.join(', ')}` : '';
}

function alertCreate(w, sn, kind, key, severity, title, message, detail, now, opens = true) {
  const row = { id: `al-${Math.floor(now * 1000)}-${hex(3)}`, cube_sn: sn, kind, key, severity, title, message, detail, started_at: Math.floor(now), resolved_at: null, ack_at: null, ack_by: null };
  w.alerts.items.push(row);
  if (w.alerts.items.length > 500) w.alerts.items.splice(0, w.alerts.items.length - 500);
  const k = `${sn}|${kind}|${key}`;
  w.alerts.last.set(k, now);
  if (opens) w.alerts.open.set(k, row.id);
  return row;
}

function alertCondition(w, sn, kind, key, active, now, make) {
  const k = `${sn}|${kind}|${key}`;
  if (!active) {
    const id = w.alerts.open.get(k);
    if (id) {
      w.alerts.open.delete(k);
      const row = w.alerts.items.find((r) => r.id === id);
      if (row && row.resolved_at === null) row.resolved_at = Math.floor(now);
    }
    return;
  }
  if (w.alerts.open.has(k)) return;
  if (now - (w.alerts.last.get(k) ?? -Infinity) < ALERT_REPEAT_S) return;
  const [severity, title, message, detail] = make();
  alertCreate(w, sn, kind, key, severity, title, message, detail, now);
}

function checkAlerts(w, nowMs) {
  const now = nowMs / 1000;
  if (now - w.alerts.lastCheck < ALERT_CHECK_S) return;
  w.alerts.lastCheck = now;
  w.alerts.checks += 1;
  for (const c of Object.values(w.cubes)) {
    if (c.pending) continue;
    // 통신 끊김
    let off = false;
    if (now - w.alerts.started / 1000 >= ALERT_OFFLINE_S) {
      const seen = seenOf(c);
      off = seen === null || now - seen > ALERT_OFFLINE_S;
      alertCondition(w, c.sn, 'offline', 'offline', off, now, () => ['warning', `${c.sn} 통신 끊김`, `${ALERT_OFFLINE_S}초 넘게 값이 오지 않았습니다. 마지막 수신 ${kstHmsColon(seen * 1000)}.`, { last_seen: seen }]);
    }
    // 자동 제어 센서 점검(보고 끊김은 통신 끊김 알림이 맡는다)
    tickAuto(c, nowMs);
    const reasons = {};
    for (const a of (c.auto.enabled && c.auto.st ? c.auto.st.alerts : [])) {
      if (!a.startsWith('센서 점검 필요')) continue;
      const why = a.includes(': ') ? a.split(': ').slice(1).join(': ') : a;
      if (!why.startsWith('보고가')) reasons[`auto:${why}`] = why;
    }
    for (const k of [...w.alerts.open.keys()]) {
      const [sn, kind, key] = k.split('|');
      if (sn === c.sn && kind === 'sensor_check' && key.startsWith('auto:') && !(key in reasons)) alertCondition(w, sn, kind, key, false, now, null);
    }
    for (const [key, why] of Object.entries(reasons)) alertCondition(w, c.sn, 'sensor_check', key, true, now, () => ['warning', `${c.sn} 센서 점검 필요`, `${why}. 센서를 확인해 주세요.`, { reason: why }]);
    // 목표 범위 이탈 10분
    const crop = cropOf(c.crop_id);
    if (!crop || off) {
      for (const [item] of RANGE_ITEMS) { w.alerts.range.delete(`${c.sn}|${item}`); if (!crop) alertCondition(w, c.sn, 'out_of_range', item, false, now, null); }
    } else {
      const day = lightOn(kstMinute(nowMs), crop);
      const ranges = rangesOf(crop, day);
      const v = telemetry(c);
      for (const [item, field, name, unit] of RANGE_ITEMS) {
        const rng = ranges[item];
        const x = v[field];
        const side = rng ? (x < rng.min ? 'low' : x > rng.max ? 'high' : null) : null;
        const rk = `${c.sn}|${item}`;
        if (!side) { w.alerts.range.delete(rk); alertCondition(w, c.sn, 'out_of_range', item, false, now, null); continue; }
        let tr = w.alerts.range.get(rk);
        if (!tr || tr.side !== side) { tr = { side, since: now }; w.alerts.range.set(rk, tr); }
        if (now - tr.since < ALERT_RANGE_S) continue;
        const label = ['temp', 'humidity', 'lux'].includes(item) ? `${day ? '낮' : '밤'} 범위` : '범위';
        alertCondition(w, c.sn, 'out_of_range', item, true, now, () => [
          'warning', `${c.sn} ${name} ${Math.floor(ALERT_RANGE_S / 60)}분째 범위 밖`,
          `${fmtNum(x)}${unit} · ${label} ${fmtNum(rng.min)}~${fmtNum(rng.max)}${unit} · ${kstHm(tr.since * 1000)}부터`,
          { item, side, value: x, min: rng.min, max: rng.max, phase: day ? 'day' : 'night', since: tr.since },
        ]);
      }
    }
    // 플러그 에이전트(Laya) 식물 상태 경보 — 'severe' 이고 확신 0.8 이상이면, 같은 알림 30분 반복 제한
    const { ans } = layaAnswer(c, nowMs);
    if (ans && ans.top.plant_stress === 'severe' && confOf(ans, 'plant_stress') >= 0.8 && !w.alerts.plugSeen.has(`${c.sn}|${ans.t}`)) {
      w.alerts.plugSeen.add(`${c.sn}|${ans.t}`);
      const k = `${c.sn}|plant_state|stress`;
      if (now - (w.alerts.last.get(k) ?? -Infinity) >= ALERT_REPEAT_S) {
        alertCreate(w, c.sn, 'plant_state', 'stress', 'warning', `${c.sn} 식물 상태 점검 필요`,
          `식물이 스트레스를 받는 것 같습니다${stressText(ans.reasons)}. 큐브 안을 확인해 주세요.`,
          { source: 'plug-agent', reason: 'plant_stress_severe', confidence: confOf(ans, 'plant_stress'), revision: ans.revision, no_end: true }, now, false);
      }
    }
    // 플러그 에이전트(Laya) 데이터 이상 경보 — 'true' 이고 확신 0.8 이상(진짜 Laya 일 때만 나옴). 실제는 큐브 전원을 끄지만 여기서는 알림만
    if (ans && ans.top.data_suspect === 'true' && confOf(ans, 'data_suspect') >= 0.8 && !w.alerts.plugSeen.has(`${c.sn}|ds|${ans.t}`)) {
      w.alerts.plugSeen.add(`${c.sn}|ds|${ans.t}`);
      const k = `${c.sn}|sensor_check|wiring`;
      if (now - (w.alerts.last.get(k) ?? -Infinity) >= ALERT_REPEAT_S) {
        alertCreate(w, c.sn, 'sensor_check', 'wiring', 'danger', `${c.sn} 센서·배선 점검 필요`,
          `센서 값이 이상합니다${reasonText(ans.suspectReasons)}. 센서와 배선을 확인해 주세요.`,
          { source: 'plug-agent', reason: 'data_suspect', confidence: confOf(ans, 'data_suspect'), revision: ans.revision, no_end: true }, now, false);
      }
    }
  }
}

function alertSender(row) {
  const det = row.detail ?? {};
  if (det.source === 'plug-agent') return ['플러그 에이전트', det.revision ? `Laya ${det.revision}` : 'Laya', typeof det.confidence === 'number' ? `확신 ${det.confidence.toFixed(2)}` : null].filter(Boolean).join(' · ');
  return SENDER_KIND[row.kind] ?? '서버 api';
}

function alertPublic(row, sender = false) {
  const { detail, ...pub } = row;
  const out = { ...pub, has_end: !detail?.no_end };
  if (sender) out.sender = alertSender(row);
  return out;
}

// ══════════════════════════════════════════════ 사진(스냅샷)
function pushSnapshot(w, cam, tMs, trigger, zoom) {
  const date = kstDate(tMs);
  const file = `${kstHms(tMs)}_${trigger}.jpg`;
  const row = {
    camera: cam.sn, cube: cam.cube, date, file, path: `${date}/${file}`,
    bytes: SNAP ? SNAP.length + (Math.floor(tMs / 1000) % 9000) : 0, taken_at: kstIso(tMs),
    zoom_pct: zoom && zoom !== 1 ? Math.round(zoom * 100) : null, cap_at: Math.floor(tMs) - 900, trigger,
  };
  w.snapshots.push(row);
  if (w.snapshots.length > 600) w.snapshots.splice(0, w.snapshots.length - 600);
  cam.last_file = row.path;
  cam.last_taken = row.taken_at;
  return row;
}

function seedSnapshots(w, cam) {
  const now = Date.now();
  for (const dayBack of [1, 0]) {
    const date = kstDate(now - dayBack * 86400e3);
    for (const h of [6, 9, 12, 15, 18, 21]) {
      const t = kstAt(date, h) + cam.number * 2000;
      if (t <= now) pushSnapshot(w, cam, t, 'periodic');
    }
  }
}

// ══════════════════════════════════════════════ AI 리포트 (실제 결과 모양: steps.draft 마크다운)
const REPORT_GRAPH = '임시 1단계(리포트 내용은 팀 회의 뒤 결정)';

function anchors() {
  const now = Date.now();
  const today = kstAt(kstDate(now), 2);
  return now < today ? { last: today - 86400e3, next: today } : { last: today, next: today + 86400e3 };
}

function periodStats(c, startMs, endMs) {
  const crop = cropOf(c.crop_id) ?? CROPS[0];
  const keys = { temp: 'temperature', humidity: 'humidity', lux: 'lux', soil: 'moisture_pct' };
  const acc = Object.fromEntries(Object.keys(keys).map((k) => [k, { min: Infinity, minAt: 0, max: -Infinity, maxAt: 0, sum: 0, n: 0, low: 0, high: 0, lowNight: 0, highNight: 0 }]));
  for (let t = startMs; t <= endMs; t += 600e3) {
    const v = sample(c, t);
    const day = lightOn(kstMinute(t), crop);
    const rg = rangesOf(crop, day);
    for (const [k, f] of Object.entries(keys)) {
      if (k === 'lux' && !day) continue;
      const a = acc[k], x = v[f];
      const r = k === 'temp' ? rg.temp : k === 'humidity' ? rg.humidity : k === 'lux' ? rg.lux : rg.soil_moisture;
      if (x < a.min) { a.min = x; a.minAt = t; }
      if (x > a.max) { a.max = x; a.maxAt = t; }
      a.sum += x; a.n += 1;
      if (x < r.min) { a.low += 1; if (!day) a.lowNight += 1; }
      if (x > r.max) { a.high += 1; if (!day) a.highNight += 1; }
    }
  }
  return { crop, acc };
}

function reportDraft(c, startMs, endMs) {
  const { crop, acc } = periodStats(c, startMs, endMs);
  const at = (ms) => `${kstDate(ms).slice(5)} ${kstHm(ms)}`;
  const verdict = (a, lowWord, highWord) => {
    const p = (x) => Math.round((x / Math.max(1, a.n)) * 100);
    if (a.low === 0 && a.high === 0) return '적정';
    if (a.low >= a.high) return `주의 (${lowWord} ${p(a.low)}% 구간)`;
    return `주의 (${highWord} ${p(a.high)}% 구간)`;
  };
  const avg = (a, d = 1) => round(a.sum / Math.max(1, a.n), d);
  const n0 = (v) => Math.round(v).toLocaleString('en-US');
  const rows = [
    `| **온도 (°C)** | 주간 ${crop.temp_day.min.toFixed(1)} ~ ${crop.temp_day.max.toFixed(1)} / 야간 ${crop.temp_night.min.toFixed(1)} ~ ${crop.temp_night.max.toFixed(1)} | ${acc.temp.min} (${at(acc.temp.minAt)}) | ${acc.temp.max} (${at(acc.temp.maxAt)}) | ${avg(acc.temp)} | **${verdict(acc.temp, '저온', '고온')}** |`,
    `| **습도 (%)** | ${crop.humidity_day.min.toFixed(1)} ~ ${crop.humidity_day.max.toFixed(1)} | ${acc.humidity.min} (${at(acc.humidity.minAt)}) | ${acc.humidity.max} (${at(acc.humidity.maxAt)}) | ${avg(acc.humidity)} | **${verdict(acc.humidity, '건조', '다습')}** |`,
    `| **조도 (lx, 주간)** | ${n0(crop.lux_day.min)} ~ ${n0(crop.lux_day.max)} | ${n0(acc.lux.min)} | ${n0(acc.lux.max)} | ${n0(avg(acc.lux, 0))} | **${verdict(acc.lux, '부족', '과다')}** |`,
    `| **토양 수분 (%)** | ${crop.soil_moisture.min.toFixed(1)} ~ ${crop.soil_moisture.max.toFixed(1)} | ${acc.soil.min} (${at(acc.soil.minAt)}) | ${acc.soil.max} (${at(acc.soil.maxAt)}) | ${avg(acc.soil)} | **${verdict(acc.soil, '건조', '과습')}** |`,
  ];
  const offItems = [['온도', acc.temp], ['습도', acc.humidity], ['조도', acc.lux], ['토양 수분', acc.soil]].filter(([, a]) => a.low + a.high > 0).map(([n]) => n);
  const summary = offItems.length
    ? `광주기(${crop.photoperiod.on} 점등, ${crop.photoperiod.off} 소등)에 맞춰 조명이 동작했고, ${offItems.join('·')} 항목이 일부 구간에서 적정 범위를 벗어났습니다. 평균 온도는 ${avg(acc.temp)}°C, 평균 토양 수분은 ${avg(acc.soil)}%였습니다.`
    : `광주기(${crop.photoperiod.on} 점등, ${crop.photoperiod.off} 소등)에 맞춰 조명이 동작했고, 온도·습도·조도·토양 수분 모두 적정 범위 안에서 안정적으로 유지되었습니다. 평균 온도는 ${avg(acc.temp)}°C, 평균 토양 수분은 ${avg(acc.soil)}%였습니다.`;
  const advice = [];
  if (acc.temp.low) advice.push('소등 시간대 온도가 낮아지지 않도록 배기팬 가동을 줄이고 보온을 검토하세요.');
  if (acc.temp.high) advice.push('주간 고온 구간에는 배기팬 단계를 올려 환기를 늘리세요.');
  if (acc.humidity.high) advice.push('다습 구간에는 배기팬을 간헐적으로 돌려 병해 위험을 줄이세요.');
  if (acc.humidity.low) advice.push('건조 구간에는 배기팬 가동을 줄여 습도를 지키세요.');
  if (acc.lux.low) advice.push('주간 조도가 부족한 구간이 있어 LED 밝기를 한 단계 올리세요.');
  if (acc.soil.low) advice.push('토양 수분이 하한 아래로 내려간 구간이 있어 급수 간격을 점검하세요.');
  if (acc.soil.high) advice.push('토양 수분이 상한을 넘은 구간이 있어 추가 급수를 미루세요.');
  if (!advice.length) advice.push('지금 설정을 유지하면서 생육 사진의 잎 변화를 함께 살펴보세요.');
  return [
    '# 스마트팜 환경 분석 및 제어 일일 리포트',
    '',
    `**대상 작물:** ${crop.name}  `,
    `**모니터링 기간:** ${kstDate(startMs)} ${kstHm(startMs)} ~ ${kstDate(endMs)} ${kstHm(endMs)} (KST)`,
    '',
    '---',
    '',
    '## 1. 종합 요약',
    summary,
    '',
    '## 2. 환경 지표별 상세 분석',
    '',
    '| 지표 | 적정 범위 | 최저 | 최고 | 평균 | 상태 |',
    '| :--- | :--- | :--- | :--- | :--- | :--- |',
    ...rows,
    '',
    '## 3. 제어 및 장치 동작 분석',
    `- **조명 (LED 1):** ${crop.photoperiod.on} 점등, ${crop.photoperiod.off} 소등으로 광주기대로 동작했습니다.`,
    '- **배기팬 (Fan 1):** 온·습도 변화에 맞춰 Laya 판단으로 단계를 조절했습니다.',
    '- **급수 (Pump):** 토양 수분 변화에 맞춰 정해진 시각에 급수했습니다.',
    '',
    '## 4. 문제점 및 관리 권고사항',
    ...advice.map((a, i) => `${i + 1}. ${a}`),
  ].join('\n');
}

function reportResult(c, job, atMs) {
  const draft = reportDraft(c, Date.parse(job.period_start), Date.parse(job.period_end));
  return {
    llm: { calls: [{ step: 'draft', seconds: 17.4, finish_reason: 'stop', prompt_tokens: 9120, completion_tokens: 1680 }], truncated: false },
    cube: c.sn, kind: job.kind, graph: REPORT_GRAPH, steps: { draft },
    job_id: job.job_id, instance: IID, period_end: job.period_end, generated_at: kstIso(atMs), period_start: job.period_start,
  };
}

function makeJob(c, anchorMs, opts = {}) {
  const kind = opts.kind ?? 'scheduled';
  const stamp = new Date(anchorMs + KST).toISOString().slice(0, 16).replace(/[-:]/g, '');
  return {
    job_id: `${IID}.${c.sn}.${stamp}${kind === 'now' ? `-now${hex(2)}` : ''}`,
    instance: IID, cube: c.sn, anchor: kstIso(anchorMs),
    period_start: kstIso(opts.start ?? anchorMs - 86400e3), period_end: kstIso(opts.end ?? anchorMs),
    part: [1, 1], kind, status: 'pending', manual: Boolean(opts.manual), reason: null,
    created_at: kstIso(opts.createdAt ?? anchorMs + 8e3), done_at: null, progress: null, result_bytes: null, retries: 0,
    date: kstDate(anchorMs), attempt_count: 0, last_attempt: null, attempts: [], result: null,
  };
}

function attempt(atMs, ok, error, window) {
  return {
    at: kstIso(atMs), ok, ts: atMs / 1000, kind: ok ? null : 'error', rows: ok ? 132 : 0,
    calls: ok ? [{ step: 'draft', seconds: 17.4, finish_reason: 'stop', prompt_tokens: 9120, completion_tokens: 1680 }] : [],
    error, window, records: ok ? 41 : 0, input_bytes: ok ? 11240 : 0,
  };
}

function finishJob(c, job, atMs) {
  job.result = reportResult(c, job, atMs);
  job.status = 'done';
  job.progress = null;
  job.done_at = kstIso(atMs);
  job.result_bytes = Buffer.byteLength(JSON.stringify(job.result));
  job.attempt_count += 1;
  job.last_attempt = attempt(atMs, true, null, job.kind === 'now' ? 'now' : job.retries > 0 ? 'manual' : 'main');
  job.attempts.push(job.last_attempt);
}

function failJob(job, atMs, error) {
  job.status = 'failed';
  job.progress = null;
  job.attempt_count += 1;
  job.last_attempt = attempt(atMs, false, error, 'main');
  job.attempts.push(job.last_attempt);
}

// 받기·재요청: 1.5초 뒤 작성 중 → 단계 진행 → 8.5초 뒤 완료
function runJobLater(c, job) {
  job.status = 'pending';
  job.progress = null;
  later(c.w, 1500, () => { job.status = 'writing'; });
  const steps = [[2500, 1, 'fetch', '측정 이력 조회'], [4500, 2, 'graph', '그래프 작성'], [6500, 3, 'llm', 'LLM 요약 작성']];
  for (const [ms, step, name, label] of steps) later(c.w, ms, () => { if (job.status === 'writing') job.progress = { step, total: 3, name, label }; });
  later(c.w, 8500, () => finishJob(c, job, Date.now()));
}

function seedReports(c) {
  const { last } = anchors();
  for (let k = 0; k < 3; k++) {
    const anchorMs = last - k * 86400e3;
    const job = makeJob(c, anchorMs);
    if (k === 2) { failJob(job, anchorMs + 125e3, 'LLM 서버 응답 시간 초과(120초)'); failJob(job, anchorMs + 1800e3 + 125e3, 'LLM 서버 응답 시간 초과(120초)'); job.retries = 1; }
    else finishJob(c, job, anchorMs + 32e3);
    c.reports.push(job);
  }
}

function reportSettings(c) {
  const { last, next } = anchors();
  return {
    sn: c.sn, interval_days: c.intervalDays, min: 1, max: 30, anchor_time: '02:00', windows: ['02:00-02:10', '02:30-02:40'],
    last_anchor: kstIso(last), next_anchor: kstIso(next), next_period_start: kstIso(next - c.intervalDays * 86400e3),
    now_max_hours: 24, llm_ready: true, graph: REPORT_GRAPH,
  };
}

const publicJob = ({ result, attempts, ...job }) => job;

// ══════════════════════════════════════════════ 작물 분석(매일 21시 사진 분석) 흉내 (2026-12-08, 사용자 "가짜 api에 흉내")
// 진짜 api GET …/lab/daily(0.9.32)와 같은 모양 — 생육 리포트의 작물 분석 카드 · 요약 문장이 쓴다.
// 기간 안의 매일 21:00(한국 시간) 회차를 지어낸다. 값은 큐브 · 날짜 · 칸으로 정해지므로 같은 리포트는 늘 같은 표.
// 식물이 있는 칸 = 칸 · 높이 설정의 식물 표(O). 병해 이름은 네이버 실제 결과에 나온 것.
const LAB_STAGES = ['봉오리 없음', '1단계 (닫힌 봉오리)', '2단계 (피기 시작)', '3단계 (반쯤 핌)', '4단계 (만개)'];
const LAB_DISEASES = ['흑점병', '노균병', '해충 피해'];
const LAB_WORD = { ok: '정상', warning: '주의', critical: '위험', empty: '빈 칸' };
const LAB_ORDER = ['ok', 'warning', 'critical'];
const labHash = (s) => { let h = 2166136261; for (const ch of s) { h ^= ch.codePointAt(0); h = Math.imul(h, 16777619) >>> 0; } return h; };

function labRun(c, dayMs) { // dayMs = 그날 00:00(한국 시간)의 epoch ms
  const day = new Date(dayMs + KST).toISOString().slice(0, 10);
  const plants = c.cells?.plants ?? SEED_PLANTS;
  const cells = [];
  plants.forEach((row, r) => row.forEach((p, k) => {
    const cell = `R${r + 1}C${k + 1}`;
    if (p !== 'O') { cells.push({ cell, present: false, status: 'empty', status_label: LAB_WORD.empty, stage: null, leaves: {}, height_cm: null, diseases: {} }); return; }
    const h = labHash(`${c.sn}/${day}/${cell}`);
    const anomaly = h % 4 === 0 ? 1 + ((h >>> 3) % 3) : 0;
    const unknown = (h >>> 5) % 4 === 0 ? 1 : 0;
    const st = anomaly >= 3 ? 'critical' : anomaly || unknown ? 'warning' : 'ok';
    cells.push({
      cell, present: true, status: st, status_label: LAB_WORD[st], stage: LAB_STAGES[(h >>> 9) % LAB_STAGES.length],
      leaves: { FRESH: 30 + ((h >>> 11) % 60), ANOMALY: anomaly, UNKNOWN: unknown }, height_cm: null,
      diseases: anomaly ? { [LAB_DISEASES[(h >>> 7) % LAB_DISEASES.length]]: anomaly } : {},
    });
  }));
  const overall = cells.filter((x) => x.present).reduce((w, x) => (LAB_ORDER.indexOf(x.status) > LAB_ORDER.indexOf(w) ? x.status : w), 'ok');
  return { at: kstIso(dayMs + 21 * 3600e3 + 19e3), status: overall, status_label: LAB_WORD[overall], cells };
}

function labDaily(c, url) {
  const s = Date.parse(url.searchParams.get('start') ?? ''), e = Date.parse(url.searchParams.get('end') ?? '');
  if (!Number.isFinite(s) || !Number.isFinite(e)) return status({ detail: 'start · end 는 ISO 시각' }, 400);
  if (!(e > s)) return status({ detail: '기간이 맞지 않음(끝 > 시작)' }, 400);
  if (e - s > 31 * 86400e3) return status({ detail: '기간은 31일까지' }, 400);
  const runs = [];
  for (let d = Math.floor((s + KST) / 86400e3) * 86400e3 - KST; d < e; d += 86400e3) {
    const at = d + 21 * 3600e3 + 19e3;
    if (at >= s && at < e && at <= Date.now()) runs.push(labRun(c, d));
  }
  return { cube: c.sn, runs };
}

// ══════════════════════════════════════════════ 이력
const HISTORY_FIELDS = Object.keys(sample({ w: { mode: 'ok', modeLog: [{ at: 0, mode: 'ok', from: SHIFT.ok }] }, crop_id: 'rose', outputs: {}, smooth: {}, cal: { air: 20710, water: 11057 }, pumpBoost: 0 }, Date.now()));

function parseSpan(s) {
  const m = /^-(\d+)(m|h|d)$/.exec(s ?? '');
  if (!m) return null;
  return Number(m[1]) * (m[2] === 'm' ? 60e3 : m[2] === 'h' ? 3600e3 : 86400e3);
}

function parseEvery(s) {
  const m = /^(\d+)(s|m|h)$/.exec(s ?? '');
  if (!m) return null;
  return Number(m[1]) * (m[2] === 's' ? 1e3 : m[2] === 'm' ? 60e3 : 3600e3);
}

function history(c, url) {
  const start = url.searchParams.get('start') ?? '-1h';
  const span = parseSpan(start);
  if (span === null || span > 30 * 86400e3) return status({ detail: 'start 는 -15m, -1h, -7d 꼴' }, 400);
  const fieldParam = url.searchParams.get('field');
  const fields = fieldParam ? fieldParam.split(',').map((f) => f.trim()).filter(Boolean) : [];
  if (fields.length > 12) return status({ detail: '필드는 최대 12개' }, 400);
  const everyParam = url.searchParams.get('every');
  let every = everyParam ? parseEvery(everyParam) : null;
  if (everyParam && every === null) return status({ detail: 'every 는 30s, 5m, 1h 꼴' }, 400);
  every = Math.max(every ?? 60e3, Math.ceil(span / 1500 / 1000) * 1000, 10e3);
  const now = cubeOff(c) ? offSince(c) * 1000 : Date.now();
  const startMs = Math.ceil((Date.now() - span) / every) * every;
  const use = fields.length ? fields : HISTORY_FIELDS;
  const series = Object.fromEntries(use.map((f) => [f, []]));
  for (let t = startMs; t <= now; t += every) {
    const v = sample(c, t);
    for (const f of use) {
      let x = v[f];
      if (typeof x === 'boolean') x = x ? 1 : 0;
      if (typeof x === 'number') series[f].push({ time: iso(t), field: f, value: x });
    }
  }
  const rows = use.flatMap((f) => series[f]);
  return { sn: c.sn, start, field: fieldParam, fields, every: everyParam, count: rows.length, rows };
}

// ══════════════════════════════════════════════ 칸·높이 설정 (실제 api app/cellcalib.py 모양)
const CAMS = ['CL', 'CR'];
const cellNames = (rows, cols) => { const out = []; for (let r = 1; r <= rows; r++) for (let k = 1; k <= cols; k++) out.push(`R${r}C${k}`); return out; };
const clone = (x) => JSON.parse(JSON.stringify(x));

function seedCells(c) {
  c.cells = { holes: clone(SEED_HOLES), plants: clone(SEED_PLANTS), height_enabled: false, calib_id: SEED_CALIB_ID, version: 1, updated_at: Math.floor(nowS()) - 86400, updated_by: 'seed' };
  c.cellsHistory = [{ version: 1, changed: ['seed'], before: {}, after: { seed: { calib: SEED_CALIB_ID, holes: clone(SEED_HOLES), plants: clone(SEED_PLANTS), height: false } }, note: '처음 값(네이버 CUBE001 설정)', saved_at: c.cells.updated_at, saved_by: 'seed' }];
  c.calib = { history: clone(SEED_CALIB) };
}

function cellsView(c) {
  const s = c.cells;
  return {
    sn: c.sn, rows: s.plants.length, cols: s.plants[0].length, cells: cellNames(s.plants.length, s.plants[0].length),
    cameras: { CL: `${c.sn}-C1`, CR: `${c.sn}-C2` }, holes: s.holes, plants: s.plants, height_enabled: s.height_enabled,
    calib_id: s.calib_id, version: s.version, updated_at: s.updated_at, updated_by: s.updated_by,
  };
}

function checkPlants(t) {
  if (!Array.isArray(t) || !t.length || t.length > 9) throw new Error('식물 표는 1~9줄이어야 합니다');
  const cols = Array.isArray(t[0]) ? t[0].length : 0;
  if (!cols || cols > 9) throw new Error('식물 표는 1~9칸이어야 합니다');
  return t.map((row) => {
    if (!Array.isArray(row) || row.length !== cols) throw new Error('식물 표의 줄마다 칸 수가 같아야 합니다');
    return row.map((x) => { const v = String(x).toUpperCase(); if (v !== 'O' && v !== 'X') throw new Error('식물 표 칸은 O 또는 X'); return v; });
  });
}

function checkHoles(h, rows, cols) {
  if (!h || typeof h !== 'object') throw new Error('구멍 위치 형식이 아닙니다');
  const out = {};
  for (const name of cellNames(rows, cols)) {
    const p = h[name];
    if (!Array.isArray(p) || p.length !== 2 || !p.every((v) => typeof v === 'number' && v >= -0.5 && v <= 1.5)) throw new Error(`구멍 위치 ${name} 이(가) 없거나 범위(-0.5~1.5) 밖입니다`);
    out[name] = [round(p[0], 5), round(p[1], 5)];
  }
  return out;
}

function cellsSave(c, body, note, calibId) {
  const s = c.cells;
  if (Number(body.version) !== s.version) throw Object.assign(new Error(`칸 설정이 화면을 연 뒤 다른 곳에서 바뀌었습니다(지금 버전 ${s.version}). 다시 읽은 뒤 저장하세요`), { code: 409 });
  const rows = s.plants.length, cols = s.plants[0].length;
  const before = {}, after = {}, changed = [];
  const next = clone(s);
  if (body.plants != null) {
    const p = checkPlants(body.plants);
    if (p.length !== rows || p[0].length !== cols) throw new Error(`식물 표 모양(${p.length}×${p[0].length})이 지금 표(${rows}×${cols})와 다릅니다`);
    if (JSON.stringify(p) !== JSON.stringify(s.plants)) { before.plants = s.plants; after.plants = p; next.plants = p; changed.push('plants'); }
  }
  if (body.holes != null) {
    if (typeof body.holes !== 'object' || !Object.keys(body.holes).length || Object.keys(body.holes).some((k) => !CAMS.includes(k))) throw new Error('구멍 위치는 {CL?, CR?} 이어야 합니다');
    for (const cam of CAMS) {
      if (!(cam in body.holes)) continue;
      const h = checkHoles(body.holes[cam], rows, cols);
      if (JSON.stringify(h) !== JSON.stringify(s.holes[cam])) { before[`holes:${cam}`] = s.holes[cam]; after[`holes:${cam}`] = h; next.holes[cam] = h; changed.push(`holes:${cam}`); }
    }
  }
  if (body.height_enabled != null && Boolean(body.height_enabled) !== s.height_enabled) { before.height = s.height_enabled; after.height = Boolean(body.height_enabled); next.height_enabled = Boolean(body.height_enabled); changed.push('height'); }
  if (calibId !== undefined && calibId !== s.calib_id) { before.calib = s.calib_id; after.calib = calibId; next.calib_id = calibId; changed.push('calib'); }
  if (!changed.length) return { settings: cellsView(c), changed: [] };
  next.version = s.version + 1;
  next.updated_at = Math.floor(nowS());
  next.updated_by = AUTH_EMAIL;
  c.cells = next;
  c.cellsHistory.unshift({ version: next.version, changed, before, after, note: note ? String(note).slice(0, 300) : null, saved_at: next.updated_at, saved_by: AUTH_EMAIL });
  if (c.cellsHistory.length > 100) c.cellsHistory.length = 100;
  return { settings: cellsView(c), changed };
}

function calibView(c) {
  const cur = c.cells?.calib_id ?? null;
  return { current: cur, version: c.cells?.version ?? null, history: c.calib.history.map((h) => ({ ...h, current: h.id === cur })) };
}

function jobView(j) {
  return { id: j.id, kind: j.kind, status: j.status, message: j.message, result: j.result, error: j.error, elapsed: round(((j.finished ?? Date.now()) - j.started) / 1000, 1) };
}

function startCellJob(c, kind, message, ms, steps, work) {
  for (const j of c.jobs.values()) if (j.kind === kind && j.status === 'running') throw Object.assign(new Error(`같은 큐브의 ${kind} 작업이 이미 실행 중입니다`), { code: 409 });
  const j = { id: hex(6), kind, status: 'running', message, result: null, error: null, started: Date.now(), finished: null };
  c.jobs.set(j.id, j);
  if (c.jobs.size > 50) c.jobs.delete(c.jobs.keys().next().value);
  for (const [at, msg] of steps) later(c.w, at, () => { if (j.status === 'running') j.message = msg; });
  later(c.w, ms, () => {
    try { j.result = work(); j.status = 'done'; } catch (e) { j.error = `${e.name}: ${e.message}`; j.status = 'error'; }
    j.finished = Date.now();
  });
  return jobView(j);
}

function photoFor(c, cam, photo) {
  const camSn = `${c.sn}-${cam === 'CL' ? 'C1' : 'C2'}`;
  const rows = c.w.snapshots.filter((r) => r.camera === camSn && (!photo || (r.date === photo.date && r.file === photo.file)));
  const row = rows.sort((a, b) => b.taken_at.localeCompare(a.taken_at))[0];
  if (!row) throw new Error(photo ? '그 사진이 없습니다' : `${camSn} 사진이 없습니다. 먼저 촬영하세요`);
  return { camera: camSn, date: row.date, file: row.file };
}

function jitter(holes, amp) {
  return Object.fromEntries(Object.entries(holes).map(([k, [x, y]]) => [k, [round(x + (Math.random() - 0.5) * amp, 4), round(y + (Math.random() - 0.5) * amp, 4)]]));
}

function cellsFit(c, body, kind) {
  if (!c.cells) throw new Error('이 큐브의 칸 설정이 아직 없습니다');
  if (!CAMS.includes(body.cam)) throw Object.assign(new Error('cam 은 CL 또는 CR'), { code: 422 });
  const rows = c.cells.plants.length, cols = c.cells.plants[0].length;
  const prior = body.holes != null ? checkHoles(body.holes, rows, cols) : c.cells.holes[body.cam];
  const photo = photoFor(c, body.cam, body.photo);
  if (kind === 'autofit') {
    return startCellJob(c, 'autofit', `${body.cam} 밝기로 찾는 중`, 2500, [], () => ({ holes: jitter(prior, 0.006), ok: true, score: round(1.36 + Math.random() * 0.12, 3), reason: '', shift_ratio: round(Math.random() * 0.02, 4), cam: body.cam, photo }));
  }
  return startCellJob(c, 'refine', `${body.cam} AI 다듬기 시작`, 7000, [[1500, 'AI 가 후보를 고르는 중 (1단계)'], [3500, 'AI 가 후보를 고르는 중 (2단계)'], [5500, 'AI 가 후보를 고르는 중 (3단계)']],
    () => ({ holes: jitter(prior, 0.003), grid: null, picks: [2, 1, 3], hints: [null, '오른쪽 위 칸이 조금 아래', null], usage: { input_tokens: 3840, output_tokens: 410 }, cam: body.cam, photo }));
}

function calibRun(c, body) {
  if (!['camera', 'zip'].includes(body.source)) throw Object.assign(new Error('source 는 camera 또는 zip'), { code: 422 });
  if (body.source === 'camera' && !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$/.test(body.since ?? '')) throw new Error('촬영 시작 시각(since)을 YYYY-MM-DDTHH:MM 으로 정하세요');
  if (body.source === 'zip') {
    const up = c.uploads.get(body.upload ?? '');
    if (!up) throw new Error('체커보드 사진 ZIP 을 먼저 올리세요(calib/uploads)');
    c.uploads.delete(body.upload);
  }
  const fit = body.fit ?? 'tape';
  if (fit === 'tape' && !body.tape_cm) throw new Error('줄자로 잰 카메라→바닥 거리(tape_cm)를 넣으세요');
  if (fit === 'base' && !body.base_mm) throw new Error('두 카메라 간격(base_mm)을 넣으세요');
  return startCellJob(c, 'calib', '보정 계산 시작', 9000, [[2000, '체커보드 찾는 중'], [5000, '두 카메라 보정 계산 중'], [7500, '확인 그림 만드는 중']], () => {
    const d = new Date(Date.now() + KST);
    const id = `${d.toISOString().slice(0, 19).replace(/[-:]/g, '')}_A`;
    const baseline = round(35.6 + Math.random() * 1.2, 2);
    const floor = round(Number(body.tape_cm) || 41.5, 1);
    c.calib.history.unshift({ id, source: 'A', baseline_mm: baseline, rect_dy_median_px: 0.071, reference_cm: null, note: '체커보드 재보정', created: d.toISOString().slice(0, 19), pairs_used: 21, method: 'median-of-pairs', created_by: AUTH_EMAIL });
    return {
      ok: true, reason: '', id, saved: [id], pairing: body.source === 'camera' ? `동시 촬영 21쌍 (${body.since} 이후)` : 'ZIP 사진 21쌍',
      log: '체커보드 9x6 · 21쌍 사용 · 렌즈 값 고정', info: { baseline_mm: baseline }, dist: [['R2C2', round(floor - 9.8, 1)], ['R2C3', round(floor - 9.5, 1)], ['바닥', floor]],
      floor_cm: floor, summary: { rect_dy_median_px: 0.071, baseline_mm: baseline, pairs_used: 21, fx_left: 1268.4, stereo_rms_px: 0.29, swapped_lr: false },
      rectified: true, seconds: 8.6, applied: false,
    };
  });
}

// ══════════════════════════════════════════════ 응답 도우미
const CORS = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': '*' };

function send(res, body, code = 200) {
  if (res.headersSent) return code;
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', ...CORS });
  res.end(JSON.stringify(body));
  return code;
}

const JSON_MAX = 256 * 1024;
const UPLOAD_MAX = 8 * 1024 * 1024;

// 본문 읽기. raw=true 면(체커보드 ZIP) 내용을 버리고 크기만 센다
function readBody(req, raw = false) {
  return new Promise((resolve) => {
    const chunks = [];
    let size = 0, over = false;
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > (raw ? UPLOAD_MAX : JSON_MAX)) { over = true; return; }
      if (!raw) chunks.push(chunk);
    });
    req.on('end', () => {
      if (over) return resolve({ __over: true, size });
      if (raw) return resolve({ __raw: true, size });
      const text = Buffer.concat(chunks).toString('utf8');
      try { const v = text ? JSON.parse(text) : {}; resolve(v && typeof v === 'object' && !Array.isArray(v) ? v : {}); } catch { resolve({}); }
    });
    req.on('error', () => resolve({}));
  });
}

const meGlobal = () => ({ sub: 'local', email: AUTH_EMAIL, instances: [IID], operator: false, grants: {}, auth_mode: 'off' });
const meInstance = (w) => ({ ...meGlobal(), instance_id: IID, instance_name: INSTANCE_NAME, is_owner: true, access: 'owner', grant: null, cubes: Object.keys(w.cubes) });
const brokerInfo = (w) => ({ ...w.broker, cubes: Object.keys(w.cubes) });

// ══════════════════════════════════════════════ 설정 보드 장치 등록 (2026-11-16, 계획서 edgeserver-JS/2026-11-16_설정보드장치등록_계획서 §2·§6·§7)
// 1) 대시보드가 큐브 시리얼로 일회용 등록 코드를 발급한다(24시간 유효). 큐브는 이때 목록에 들어가고 장치가 붙기 전까지 '미등록'.
// 2) 설정 보드(<큐브>-AP)가 사용자가 넣은 코드로 /dev/provision/register 를 부르면 인스턴스 ID·브로커 비밀번호를 돌려준다.
// 3) 같은 큐브의 기본 구성(메인 보드 1 + 카메라 2)이 모두 붙으면 'done' — 실제 서버는 이때 설정 보드에 AP 정지를 명령한다.
// 4) 등록 뒤 PROVISION_TIMEOUT_S 안에 다 붙지 않으면 'failed'(대시보드에 재시도 안내).
// 가짜 api 에는 브로커가 없어서 장치 접속은 흉내 낸다: MOCK_PROVISION_SIM=auto(몇 초 간격으로 셋 다 붙음) ·
// fail(카메라 2 가 안 붙어 시간 초과) · manual(/mock/provision/connect/<장치 SN> 으로 하나씩 붙임).
const AP_ADDR = process.env.MOCK_AP_ADDR ?? '192.168.4.1';
const CODE_TTL_S = 24 * 3600;
let PROVISION_TIMEOUT_S = Number(process.env.MOCK_PROVISION_TIMEOUT_S ?? 600);
let PROVISION_SIM = process.env.MOCK_PROVISION_SIM ?? 'auto';
const CODE_CHARS = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'; // 헷갈리는 0·O·1·I 제외(32자)
const CUBE_SN_RE = /^CUBE\d{3}$/; // 실제 api SN_REGISTER_RE 와 같은 형식
const SETUP_SN_RE = /^(CUBE\d{3})-AP$/;

// 설정 보드로 가는 명령(AP 정지·설정값 지우기)은 로컬 mosquitto 의 mosquitto_pub 로 발행한다(로컬 시험, 2026-11-16 사용자 결정).
// 토픽 device/<앱>/<설정 보드 SN>/notify/<명령>. MOCK_MQTT_PUB=off 이거나 mosquitto_pub 가 없으면 기록만 남긴다.
const DEVICE_NAME = process.env.MOCK_DEVICE_NAME ?? 'helpai.cube';
const MQTT_HOST = process.env.MOCK_MQTT_HOST ?? '127.0.0.1';
const MQTT_PORT = process.env.MOCK_MQTT_PORT ?? '1883';
const MOSQ_PUB = process.env.MOCK_MQTT_PUB === 'off' ? null : (process.env.MOCK_MQTT_PUB
  ?? ['C:\\Program Files\\mosquitto\\mosquitto_pub.exe', '/usr/bin/mosquitto_pub', '/usr/local/bin/mosquitto_pub', '/opt/homebrew/bin/mosquitto_pub'].find((p) => existsSync(p))
  ?? null);
function publishCommand(boardSn, cmd) {
  const topic = `device/${DEVICE_NAME}/${boardSn}/notify/${cmd}`;
  if (!MOSQ_PUB) return false;
  execFile(MOSQ_PUB, ['-h', MQTT_HOST, '-p', String(MQTT_PORT), '-t', topic, '-m', JSON.stringify({ cmd })], (err) => {
    log(err ? `${topic} 발행 실패: ${err.message}` : `${topic} 발행`);
  });
  return true;
}

const normCode = (s) => String(s ?? '').toUpperCase().replace(/[^A-Z0-9]/g, '');
function newCode(w) {
  for (;;) {
    const raw = Array.from({ length: 8 }, () => CODE_CHARS[randomInt(CODE_CHARS.length)]).join('');
    const code = `${raw.slice(0, 4)}-${raw.slice(4)}`;
    if (!w.provisionCodes.some((p) => p.code === code)) return code;
  }
}
const expectedBoards = (cube) => [cube, `${cube}-C1`, `${cube}-C2`]; // 기본 구성(§7 5-5)
function provisionStatus(p) {
  if (p.status === 'waiting' && nowS() > p.expires_at) return 'expired';
  return p.status;
}
const provisionView = (p) => ({
  code: p.code, sn: p.sn, link: `http://${AP_ADDR}/register?code=${p.code}`,
  issued_at: p.issued_at, expires_at: p.expires_at, status: provisionStatus(p),
  registered_at: p.registered_at, done_at: p.done_at, failed_at: p.failed_at,
  setup_sn: p.setup_sn, expected: p.expected, connected: p.connected, timeout_s: PROVISION_TIMEOUT_S,
});

function issueProvisionCode(w, cube) {
  for (const old of w.provisionCodes) {
    if (old.sn === cube && (old.status === 'waiting' || old.status === 'registered')) old.status = 'replaced';
  }
  addPendingCube(w, cube);
  const p = {
    code: newCode(w), sn: cube, issued_at: Math.floor(nowS()), expires_at: Math.floor(nowS()) + CODE_TTL_S, status: 'waiting',
    registered_at: null, done_at: null, failed_at: null, setup_sn: null, expected: expectedBoards(cube), connected: [], timers: [],
  };
  w.provisionCodes.push(p);
  if (w.provisionCodes.length > 50) w.provisionCodes.shift();
  return p;
}

function provisionConnect(w, p, board) {
  if (p.status !== 'registered' || p.connected.includes(board) || !p.expected.includes(board)) return;
  p.connected.push(board);
  const cube = w.cubes[p.sn];
  if (board === p.sn && cube) cube.pending = false;
  const m = /^CUBE\d{3}-C(\d+)$/.exec(board);
  if (m) addCamera(w, p.sn, Number(m[1]));
  if (p.expected.every((b) => p.connected.includes(b))) {
    p.status = 'done';
    p.done_at = Math.floor(nowS());
    p.timers.forEach((t) => cancel(w, t));
    publishCommand(p.setup_sn, 'ap_stop');
  }
}

function registerSetupBoard(w, body) {
  const p = w.provisionCodes.find((x) => normCode(x.code) === normCode(body.code));
  if (!p) return status({ detail: '없는 등록 코드' }, 404);
  const st = provisionStatus(p);
  const why = { expired: '유효 시간(24시간)이 지난 코드', replaced: '새 코드가 발급되어 무효가 된 코드', done: '이미 등록이 끝난 코드', failed: '등록에 실패한 코드 — 새로 발급하세요', registered: '이미 등록 중인 코드' };
  if (st !== 'waiting') return status({ detail: why[st] ?? st }, 409);
  const setup = String(body.sn ?? '').trim().toUpperCase();
  const m = SETUP_SN_RE.exec(setup);
  if (!m) return status({ detail: '설정 보드 시리얼 형식이 아님(<큐브>-AP)' }, 422);
  if (m[1] !== p.sn) return status({ detail: `이 코드는 ${p.sn} 큐브용입니다(설정 보드 ${setup})` }, 403);
  p.status = 'registered';
  p.registered_at = Math.floor(nowS());
  p.setup_sn = setup;
  p.timers.push(later(w, PROVISION_TIMEOUT_S * 1000, () => {
    if (p.status !== 'registered') return;
    p.status = 'failed';
    p.failed_at = Math.floor(nowS());
  }));
  const plan = PROVISION_SIM === 'manual' ? [] : PROVISION_SIM === 'fail' ? p.expected.slice(0, 2) : p.expected;
  plan.forEach((board, i) => p.timers.push(later(w, 3000 + i * 2500, () => provisionConnect(w, p, board))));
  return { ok: true, instance_id: IID, broker_password: 'mock-broker-password', cube: p.sn, expected: p.expected, timeout_s: PROVISION_TIMEOUT_S };
}

// ══════════════════════════════════════════════ 스트림
function serveSse(req, res, c) {
  res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', Connection: 'keep-alive', 'X-Accel-Buffering': 'no', ...CORS });
  const w = c.w;
  c.sse += 1;
  const push = () => {
    if (w.dead) return;
    w.lastSeen = Date.now();
    tickWorld(w);
    if (!cubeOff(c) && !c.pending && w.cubes[c.sn] === c) {
      w.stats.valuesRx += 1;
      res.write(`data: ${JSON.stringify({ sn: c.sn, t: nowS(), values: telemetry(c) })}\n\n`);
    }
  };
  push();
  const timer = setInterval(push, 2000);
  const keep = setInterval(() => res.write(': keepalive\n\n'), 15000);
  const close = () => { clearInterval(timer); clearInterval(keep); c.sse = Math.max(0, c.sse - 1); w.conns.delete(end); };
  const end = () => { close(); res.end(); };
  w.conns.add(end);
  req.on('close', close);
}

function serveMjpeg(req, res, cam) {
  if (!JPEG) return send(res, { detail: '개발용도구/camera-mock.jpg 가 없어 스트림을 만들 수 없음' }, 503);
  res.writeHead(200, { 'Content-Type': 'application/octet-stream', 'X-Mjpeg-Boundary': 'frame', 'Cache-Control': 'no-cache', Connection: 'keep-alive', 'X-Accel-Buffering': 'no', ...CORS });
  const w = cam.w;
  cam.stream.viewers += 1;
  const head = Buffer.from(`--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ${JPEG.length}\r\n\r\n`);
  const frame = Buffer.concat([head, JPEG, Buffer.from('\r\n')]);
  const timer = setInterval(() => {
    if (w.mode === 'offline') return;
    // 스트림을 켜지 않았거나 최대 시간(STREAM_MAX_S)이 지나면 끝(실제 카메라도 max_s 뒤 멈춘다)
    if (!cam.stream.on || (cam.stream.until && nowS() > cam.stream.until)) { cam.stream.on = false; return end(); }
    res.write(frame);
    cam.stream.frames += 1;
    cam.stream.bytes += JPEG.length;
    cam.stream.last_frame = nowS();
  }, Math.round(1000 / STREAM_FPS));
  const close = () => { clearInterval(timer); cam.stream.viewers = Math.max(0, cam.stream.viewers - 1); w.conns.delete(end); };
  const end = () => { close(); res.end(); };
  w.conns.add(end);
  req.on('close', close);
}

function tickWorld(w) {
  const t = Date.now();
  if (LAYA_URL) for (const c of Object.values(w.cubes)) if (!c.pending && !cubeOff(c)) recordRecent(c, t);
  for (const c of Object.values(w.cubes)) tickAuto(c, t);
  checkAlerts(w, t);
}

// ══════════════════════════════════════════════ 라우트
const sn = (ctx, i = 1) => decodeURIComponent(ctx.m[i]);
const cubeOr404 = (ctx, i = 1) => ctx.w.cubes[sn(ctx, i).toUpperCase()] ?? ctx.w.cubes[sn(ctx, i)] ?? null;
// 오류 응답은 이 꼴로 돌려준다(배열 응답과 섞이지 않게)
const status = (body, code) => ({ __code: code, __body: body });
const notFound = (what) => status({ detail: what }, 404);
const noCube = (ctx) => notFound('이 인스턴스에 등록되지 않은 큐브');
const errOut = (e) => status({ detail: e.message }, e.code ?? 400);
const withCube = (fn) => (ctx) => { const c = cubeOr404(ctx); return c ? fn(c, ctx) : noCube(ctx); };
const withCells = (fn) => withCube((c, ctx) => (c.cells ? fn(c, ctx) : notFound('이 큐브의 칸 설정이 아직 없습니다')));

function health(w) {
  const cubes = Object.values(w.cubes);
  return {
    ok: true, version: API_VERSION, mqtt_connected: true, uptime_s: Math.floor((Date.now() - BOOT) / 1000) + 783, auth_mode: 'off', instances: 1, cubes: cubes.length,
    registry: { source: 'mock', loaded_at: BOOT / 1000, last_error: null },
    broker_admin: { enabled: true, ensured: 1, last_error: null },
    camera: { cameras: Object.keys(w.cameras).length, snapshots: w.snapshots.length, streaming: Object.values(w.cameras).filter((x) => x.stream.on).length },
    auto: { running: true, interval_s: AUTO_INTERVAL_S, enabled_cubes: cubes.filter((c) => c.auto.enabled).length, columns: true, crops: CROPS.length },
    writer: { enabled: true, queued: 0, written_lines: 18204 + w.stats.valuesRx, failed_batches: 0, last_error: null },
    alerts: { table: true, checks: w.alerts.checks, plug: 'ok', items: w.alerts.items.length, open: w.alerts.open.size },
    edge: { enabled: true, wifi_pending: false },
    // 실제 api 에는 없는 칸: 화면의 '시뮬레이션 상황' 단추가 이 칸이 있을 때만 보인다
    mock: { mode: w.mode, modes: MODES, sessions: SESSIONS },
  };
}

function instanceStatus(w) {
  const cubes = Object.values(w.cubes);
  const up = Math.floor((Date.now() - BOOT) / 1000) + 783;
  return {
    version: API_VERSION, instance_id: IID, instance_name: INSTANCE_NAME, uptime_s: up, mqtt_connected: true,
    rx: { public: 1820 + w.stats.valuesRx, frame: 1820 + w.stats.valuesRx, status: 12 + cubes.length, ack: 40, bad: 0, plug: 0 },
    cubes: Object.fromEntries(cubes.map((c) => [c.sn, { session: c.pending ? null : c.session, last_seq: c.seq, seen: seenOf(c), has_values: !c.pending, has_status: !c.pending, fw: c.pending ? null : FW }])),
    cameras: Object.fromEntries(Object.values(w.cameras).map((cam) => [cam.sn, cameraInfo(cam)])),
    writer: { enabled: true, started: true, queued: 0, written_lines: 18204 + w.stats.valuesRx * 4, failed_batches: 0, retried_batches: 0, last_ok: nowS() - 1, last_error: null, last_error_at: null },
    audit: { enabled: true, sent: 0, failed: 0, last_error: null, last_error_at: null },
    auth: 'off', sse_subscribers: Object.fromEntries(cubes.map((c) => [c.sn, c.sse])),
    camera: { cameras: Object.keys(w.cameras).length, snapshots: w.snapshots.length, streaming: Object.values(w.cameras).filter((x) => x.stream.on).map((x) => x.sn), stream_max_s: STREAM_MAX_S, timeout_s: 20, last_error: null },
    auto: { running: true, interval_s: AUTO_INTERVAL_S, cubes: cubes.filter((c) => c.auto.enabled).length, last_error: null, laya: { lines: 0, bad_lines: 0, last_read_error: null, max_age_s: 90, thresholds: { choice: LAYA_CHOICE_MIN, noul: LAYA_NOUL_MIN, suspect: LAYA_SUSPECT_MIN } } },
    crops: { crops: CROPS.length, source: 'mock', loaded: true, error: null, invalid: {}, supabase_error: null },
    report: { running: true, llm_ready: true, graph: REPORT_GRAPH, last_error: null },
    supabase: { enabled: true, requests: 0, errors: 0, last_error: null, last_error_at: null },
  };
}

// ══════════════════════════════════════════════ 큐브 전원 플러그 흉내 (2026-12-07)
// 사용자 "긴급 정지 버튼을 전원 버튼으로" · AWS 시뮬레이션에서도 켜고 끌 수 있게. 네이버 plug-agent 의 /plugs/<큐브> 모양(쓰는 칸만).
// 방문자 묶음 안의 큐브마다 따로. 등록 안 된 큐브는 plug-agent 처럼 JSON 404.
function plugOf(w, id) {
  const c = w.cubes[String(id).toUpperCase()];
  return c && !c.pending ? c : null;
}
function plugView(c) {
  const on = c.powerOffAt == null;
  return { cube: c.sn, path: 'mock', reachable: true, output: on, source: c.powerBy ?? 'init', errors: [], estop: false, cube_power: on ? 'on' : 'off' };
}

const GLOBAL = [
  ['GET', /^\/health$/, (ctx) => health(ctx.w)],
  ['GET', /^\/plug-api\/plugs\/([^/]+)$/, (ctx) => { const c = plugOf(ctx.w, sn(ctx)); return c ? plugView(c) : notFound('등록된 플러그 없음'); }],
  ['POST', /^\/plug-api\/plugs\/([^/]+)\/(on|off)$/, (ctx) => {
    const c = plugOf(ctx.w, sn(ctx));
    if (!c) return notFound('등록된 플러그 없음');
    const on = ctx.m[2] === 'on';
    if (on) c.powerOffAt = null;
    else if (c.powerOffAt == null) c.powerOffAt = nowS();
    c.powerBy = String(ctx.body?.by ?? 'api').slice(0, 40);
    log(`${c.sn} 전원 ${on ? '켬' : '끔'}(플러그 흉내)`);
    return { ok: true, output: on };
  }],
  ['GET', /^\/me$/, () => meGlobal()],
  ['POST', /^\/claim$/, (ctx) => ({ instance_id: IID, sn: String(ctx.body.sn ?? '').toUpperCase(), already: true })],
  ['POST', /^\/instances$/, () => ({ instance_id: IID, created: false })],
  ['GET', /^\/mock\/state$/, (ctx) => ({ mode: ctx.w.mode, sessions: SESSIONS, cubes: Object.values(ctx.w.cubes).map((c) => ({ sn: c.sn, outputs: c.outputs, crop_id: c.crop_id, auto: c.auto.enabled, seq: c.seq })), alerts: ctx.w.alerts.items.length })],
  [/GET|POST/, /^\/mock\/mode\/([a-z]+)$/, (ctx) => {
    const m = ctx.m[1];
    if (!SHIFT[m]) return status({ detail: `모르는 상황: ${m} (ok|warn|critical|offline)` }, 400);
    const w = ctx.w;
    if (m !== w.mode) setMode(w, m);
    for (const c of Object.values(w.cubes)) c.laya = null; // 다음 판정부터 새 값으로 Laya 답
    return { ok: true, mode: m };
  }],
  // 센서 값 직접 바꾸기(시뮬레이션): 지금 값과 직접 맞춘 값
  ['GET', /^\/mock\/sensors$/, (ctx) => ({ cubes: Object.values(ctx.w.cubes).filter((c) => !c.pending).map(sensorView) })],
  ['POST', /^\/mock\/sensors\/([^/]+)$/, (ctx) => {
    const c = ctx.w.cubes[sn(ctx).toUpperCase()];
    if (!c || c.pending) return notFound('이 인스턴스에 등록되지 않은 큐브');
    const bad = [];
    for (const k of SENSOR_KEYS) {
      if (!(k in ctx.body)) continue;
      const v = ctx.body[k];
      const [lo, hi] = SENSOR_LIMITS[k];
      if (v !== null && !(typeof v === 'number' && Number.isFinite(v) && v >= lo && v <= hi)) bad.push(`${SENSOR_LABEL[k]} ${lo}~${hi}`);
    }
    if (bad.length) return status({ detail: `값 범위 밖: ${bad.join(', ')}` }, 422);
    if (ctx.w.mode === 'offline') return status({ detail: '통신 끊김 상황에서는 센서 값을 바꿀 수 없습니다. 상황을 먼저 바꾸세요' }, 409);
    for (const k of SENSOR_KEYS) if (k in ctx.body) setManual(c, k, ctx.body[k]);
    c.laya = null; // 다음 판정부터 새 값으로 Laya 답
    return sensorView(c);
  }],
  // 설정 보드 장치 등록 — 장치 쪽(설정 보드가 부름). 실제 api 는 /dev/… 장치 라우트에 둔다.
  ['POST', /^\/dev\/provision\/register$/, (ctx) => registerSetupBoard(ctx.w, ctx.body)],
  [/GET|POST/, /^\/mock\/provision\/sim\/([a-z]+)$/, (ctx) => {
    if (!['auto', 'fail', 'manual'].includes(ctx.m[1])) return status({ detail: `모르는 방식: ${ctx.m[1]} (auto|fail|manual)` }, 400);
    if (SESSIONS === 'cookie') return status({ detail: '여러 방문자가 함께 쓰는 서버에서는 바꿀 수 없음' }, 403);
    PROVISION_SIM = ctx.m[1];
    const t = Number(ctx.url.searchParams.get('timeout'));
    if (Number.isFinite(t) && t > 0) PROVISION_TIMEOUT_S = t;
    return { ok: true, sim: PROVISION_SIM, timeout_s: PROVISION_TIMEOUT_S };
  }],
  [/GET|POST/, /^\/mock\/provision\/erase\/([^/]+)$/, (ctx) => {
    const board = sn(ctx).toUpperCase();
    return { ok: publishCommand(board, 'erase'), board, topic: `device/${DEVICE_NAME}/${board}/notify/erase` };
  }],
  [/GET|POST/, /^\/mock\/provision\/connect\/([^/]+)$/, (ctx) => {
    const board = sn(ctx).toUpperCase();
    const p = [...ctx.w.provisionCodes].reverse().find((x) => x.status === 'registered' && x.expected.includes(board));
    if (!p) return notFound(`등록 중인 코드에 ${board} 가 없음`);
    provisionConnect(ctx.w, p, board);
    return provisionView(p);
  }],
];

const INSTANCE = [
  ['GET', /^\/me$/, (ctx) => meInstance(ctx.w)],
  ['GET', /^\/instance\/status$/, (ctx) => instanceStatus(ctx.w)],
  ['GET', /^\/crops$/, () => ({ crops: CROPS, invalid: {}, file_error: null, source: 'supabase' })],
  // 젯슨 엣지 서버(개발자 도구 '엣지 서버' 페이지) — 상태·켜기/끄기 흉내
  ['GET', /^\/edge$/, (ctx) => edgeView(ctx.w)],
  ['POST', /^\/edge\/mode$/, (ctx) => {
    const e = ctx.w.edge;
    e.mode = !!ctx.body.on; e.phase = e.mode ? 'watch' : 'off'; e.since = nowS();
    e.events.push({ t: nowS(), msg: `엣지 서버 모드 ${e.mode ? '켬' : '끔'} (연습용)` });
    if (e.events.length > 30) e.events.shift();
    return edgeView(ctx.w);
  }],
  // 알림 이력
  ['GET', /^\/alerts$/, (ctx) => {
    const limit = clamp(Number(ctx.url.searchParams.get('limit') ?? 200) || 200, 1, 500);
    const sender = ['1', 'true'].includes(ctx.url.searchParams.get('sender') ?? '');
    const rows = [...ctx.w.alerts.items].sort((a, b) => b.started_at - a.started_at || b.id.localeCompare(a.id));
    return { items: rows.slice(0, limit).map((r) => alertPublic(r, sender)), total: rows.length, unacked: rows.filter((r) => r.ack_at === null).length, stored: true };
  }],
  ['POST', /^\/alerts\/(al-\d{10,16}-[0-9a-f]{6})\/ack$/, (ctx) => {
    const row = ctx.w.alerts.items.find((r) => r.id === ctx.m[1]);
    if (!row) return notFound('알림 없음');
    if (row.ack_at === null) { row.ack_at = Math.floor(nowS()); row.ack_by = AUTH_EMAIL; }
    return alertPublic(row);
  }],
  ['DELETE', /^\/alerts$/, (ctx) => {
    const n = ctx.w.alerts.items.length;
    ctx.w.alerts.items = [];
    ctx.w.alerts.open.clear();
    return { deleted: n };
  }],
  // 큐브
  ['GET', /^\/cubes$/, (ctx) => Object.values(ctx.w.cubes).map(cubeSummary)],
  ['POST', /^\/cubes$/, (ctx) => {
    const id = String(ctx.body.sn ?? '').trim().toUpperCase();
    if (!/^[A-Z0-9_-]{3,32}$/.test(id)) return status({ detail: '큐브 일련번호 형식이 아님' }, 422);
    if (!ctx.w.cubes[id] && Object.keys(ctx.w.cubes).length >= 8) return status({ detail: '가짜 api 는 큐브를 8대까지만' }, 409);
    const { already } = addCube(ctx.w, id);
    return { instance_id: IID, sn: id, already, cubes: Object.keys(ctx.w.cubes) };
  }],
  ['GET', /^\/cubes\/([^/]+)\/values$/, withCube((c) => {
    if (c.pending || cubeOff(c)) return c.pending ? notFound('아직 값 없음') : { sn: c.sn, seen: seenOf(c), session: c.session, values: c.lastValues ?? telemetry(c) };
    c.lastValues = telemetry(c);
    return { sn: c.sn, seen: seenOf(c), session: c.session, values: c.lastValues };
  })],
  ['GET', /^\/cubes\/([^/]+)\/status$/, withCube((c) => (c.pending ? notFound('아직 상태 프레임 없음(장치 미등록)') : { sn: c.sn, status: statusFrame(c) }))],
  ['GET', /^\/cubes\/([^/]+)\/history$/, withCube((c, ctx) => history(c, ctx.url))],
  ['GET', /^\/cubes\/([^/]+)\/stream$/, withCube((c, ctx) => { serveSse(ctx.req, ctx.res, c); })],
  ['POST', /^\/cubes\/([^/]+)\/control$/, withCube((c, ctx) => applyControl(c, ctx.body))],
  ['POST', /^\/cubes\/([^/]+)\/refresh$/, withCube((c) => ({ sn: c.sn, requested: true }))],
  ['POST', /^\/cubes\/([^/]+)\/config$/, withCube((c, ctx) => {
    const sent = {};
    if (typeof ctx.body.air === 'number') { c.cal.air = ctx.body.air; sent.air = ctx.body.air; }
    if (typeof ctx.body.water === 'number') { c.cal.water = ctx.body.water; sent.water = ctx.body.water; }
    if (ctx.body.cal === 'reset') { c.cal = { air: 20710, water: 11057 }; sent.cal = 0; }
    return { sn: c.sn, sent, air: c.cal.air, water: c.cal.water, cal_pending: false, ads1115_ok: true };
  })],
  ['GET', /^\/cubes\/([^/]+)\/auto$/, withCube((c) => autoView(c))],
  ['PUT', /^\/cubes\/([^/]+)\/auto$/, withCube((c, ctx) => {
    const enabled = Boolean(ctx.body.enabled);
    if (enabled && !c.crop_id) return status({ detail: '작물을 먼저 선택하세요' }, 409);
    c.auto.enabled = enabled;
    c.auto.st = enabled ? newAutoState() : null;
    c.auto.lastTick = 0;
    return autoView(c);
  })],
  ['PUT', /^\/cubes\/([^/]+)\/crop$/, withCube((c, ctx) => {
    const id = ctx.body.crop_id ?? null;
    if (id !== null && !cropOf(id)) return status({ detail: `작물표에 없는 작물: ${id}` }, 404);
    c.crop_id = id;
    if (id === null) { c.auto.enabled = false; c.auto.st = null; }
    return autoView(c);
  })],
  // 사진
  ['GET', /^\/cubes\/([^/]+)\/snapshots$/, withCube((c, ctx) => {
    const cam = ctx.url.searchParams.get('cam'), date = ctx.url.searchParams.get('date');
    const limit = clamp(Number(ctx.url.searchParams.get('limit') ?? 50) || 50, 1, 500);
    const rows = ctx.w.snapshots.filter((r) => r.cube === c.sn && (!cam || r.camera === cam) && (!date || r.date === date)).sort((a, b) => b.taken_at.localeCompare(a.taken_at)).slice(0, limit);
    return { cube: c.sn, camera: cam, count: rows.length, rows, cameras: Object.values(ctx.w.cameras).filter((x) => x.cube === c.sn).map((x) => x.sn) };
  })],
  ['POST', /^\/cubes\/([^/]+)\/snapshot$/, withCube((c, ctx) => {
    if (ctx.w.mode === 'offline') return status({ detail: '카메라가 20초 안에 사진을 올리지 않음(오프라인이거나 촬영 실패)' }, 504);
    const cam = ctx.body.cam ? ctx.w.cameras[String(ctx.body.cam).toUpperCase()] : Object.values(ctx.w.cameras).find((x) => x.cube === c.sn);
    if (!cam || cam.cube !== c.sn) return notFound('이 큐브에 카메라가 없음');
    const row = pushSnapshot(ctx.w, cam, Date.now(), 'request', ctx.body.zoom);
    return { camera: cam.sn, ...row };
  })],
  ['POST', /^\/cubes\/([^/]+)\/snapshot-pair$/, withCube((c, ctx) => {
    if (ctx.w.mode === 'offline') return status({ detail: '20초 안에 사진을 올리지 않은 카메라: 둘 다' }, 504);
    const a = String(ctx.body.cam_a ?? '').toUpperCase(), b = String(ctx.body.cam_b ?? '').toUpperCase();
    if (a === b) return status({ detail: '같은 카메라를 두 번 지정함' }, 400);
    const ca = ctx.w.cameras[a], cb = ctx.w.cameras[b];
    for (const [x, name] of [[ca, a], [cb, b]]) if (!x || x.cube !== c.sn) return status({ detail: `이 큐브의 카메라가 아님: ${name}` }, 400);
    const t = Date.now();
    const ra = pushSnapshot(ctx.w, ca, t, 'pair', ctx.body.zoom);
    const rb = pushSnapshot(ctx.w, cb, t + 35, 'pair', ctx.body.zoom);
    rb.cap_at = ra.cap_at + 35;
    const night = c.outputs.led1 <= 20;
    return { pair_id: hex(4), capture_skew_ms: 35, arrival_skew_ms: 142, flash_overlap_ms: night ? 465 : null, a: { ...ra, camera: ca.sn }, b: { ...rb, camera: cb.sn } };
  })],
  ['GET', /^\/cubes\/([^/]+)\/snapshots\/([^/]+)\/(\d{4}-\d{2}-\d{2})\/([^/]+)$/, (ctx) => {
    const row = ctx.w.snapshots.find((r) => r.cube === sn(ctx, 1) && r.camera === sn(ctx, 2) && r.date === ctx.m[3] && r.file === sn(ctx, 4));
    if (!row || !SNAP) return notFound('사진 없음');
    ctx.res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Content-Length': SNAP.length, 'Cache-Control': 'private, max-age=86400', ...CORS });
    ctx.res.end(SNAP);
  }],
  // AI 리포트
  ['GET', /^\/cubes\/([^/]+)\/report-settings$/, withCube((c) => reportSettings(c))],
  ['PUT', /^\/cubes\/([^/]+)\/report-settings$/, withCube((c, ctx) => {
    const days = Number(ctx.body.interval_days);
    if (!Number.isInteger(days) || days < 1 || days > 30) return status({ detail: '간격은 1~30일' }, 422);
    c.intervalDays = days;
    return reportSettings(c);
  })],
  ['GET', /^\/cubes\/([^/]+)\/lab\/daily$/, withCube((c, ctx) => labDaily(c, ctx.url))], // 2026-12-08 작물 분석 흉내
  ['GET', /^\/cubes\/([^/]+)\/reports$/, withCube((c, ctx) => {
    const limit = clamp(Number(ctx.url.searchParams.get('limit') ?? 50) || 50, 1, 200);
    const list = [...c.reports].sort((a, b) => b.created_at.localeCompare(a.created_at));
    return { sn: c.sn, reports: list.slice(0, limit).map(publicJob), total: list.length };
  })],
  ['POST', /^\/cubes\/([^/]+)\/reports\/now$/, withCube((c, ctx) => {
    const start = Date.parse(ctx.body.start), end = Date.parse(ctx.body.end);
    if (!(start < end)) return status({ detail: '시작 시각이 끝 시각보다 앞이어야 함' }, 422);
    if (end - start > 24 * 3600e3) return status({ detail: '범위는 최대 24시간' }, 422);
    if (c.reports.some((j) => j.kind === 'now' && (j.status === 'pending' || j.status === 'writing'))) return status({ detail: '지금 작성 중인 리포트가 있습니다' }, 409);
    const job = makeJob(c, Date.now(), { kind: 'now', manual: true, start, end, createdAt: Date.now() });
    c.reports.push(job);
    if (c.reports.length > 60) c.reports.shift();
    runJobLater(c, job);
    return publicJob(job);
  })],
  ['GET', /^\/cubes\/([^/]+)\/reports\/([^/]+)$/, withCube((c, ctx) => c.reports.find((j) => j.job_id === sn(ctx, 2)) ?? notFound('없는 회차'))],
  ['POST', /^\/cubes\/([^/]+)\/reports\/([^/]+)\/retry$/, withCube((c, ctx) => {
    const job = c.reports.find((j) => j.job_id === sn(ctx, 2));
    if (!job) return notFound('없는 회차');
    if (job.status !== 'failed') return status({ detail: '실패한 회차만 다시 작성할 수 있음' }, 409);
    job.retries += 1;
    job.manual = true;
    runJobLater(c, job);
    return publicJob(job);
  })],
  // 칸·높이 설정
  ['GET', /^\/cubes\/([^/]+)\/cells$/, withCells((c) => cellsView(c))],
  ['PUT', /^\/cubes\/([^/]+)\/cells$/, withCells((c, ctx) => { try { return cellsSave(c, ctx.body, ctx.body.note); } catch (e) { return errOut(e); } })],
  ['GET', /^\/cubes\/([^/]+)\/cells\/history$/, withCells((c, ctx) => ({ sn: c.sn, history: c.cellsHistory.slice(0, clamp(Number(ctx.url.searchParams.get('limit') ?? 50) || 50, 1, 500)) }))],
  ['POST', /^\/cubes\/([^/]+)\/cells\/autofit$/, withCells((c, ctx) => { try { return cellsFit(c, ctx.body, 'autofit'); } catch (e) { return errOut(e); } })],
  ['POST', /^\/cubes\/([^/]+)\/cells\/refine$/, withCells((c, ctx) => {
    if (!ctx.body.confirm_cost) return status({ detail: '요금이 드는 작업입니다(카메라마다 AI 요청 3번). confirm_cost 를 true 로' }, 400);
    try { return cellsFit(c, ctx.body, 'refine'); } catch (e) { return errOut(e); }
  })],
  ['GET', /^\/cubes\/([^/]+)\/cells\/jobs\/([0-9a-f]+)$/, withCube((c, ctx) => { const j = c.jobs.get(ctx.m[2]); return j ? jobView(j) : notFound('작업 없음'); })],
  ['GET', /^\/cubes\/([^/]+)\/cells\/calib$/, withCells((c) => calibView(c))],
  ['POST', /^\/cubes\/([^/]+)\/cells\/calib\/uploads$/, withCells((c, ctx) => {
    if (!ctx.body.__raw || !ctx.body.size) return status({ detail: 'ZIP 파일이 아닙니다' }, 400);
    const id = hex(6);
    c.uploads.set(id, { at: Date.now(), bytes: ctx.body.size });
    if (c.uploads.size > 5) c.uploads.delete(c.uploads.keys().next().value);
    return { upload: id, bytes: ctx.body.size };
  })],
  ['POST', /^\/cubes\/([^/]+)\/cells\/calib\/jobs$/, withCells((c, ctx) => { try { return calibRun(c, ctx.body); } catch (e) { return errOut(e); } })],
  ['GET', /^\/cubes\/([^/]+)\/cells\/calib\/current\.npz$/, withCells((c, ctx) => {
    if (!c.cells.calib_id) return notFound('지금 쓰는 높이 보정이 없습니다');
    const data = Buffer.from(`mock-npz ${c.cells.calib_id}`);
    ctx.res.writeHead(200, { 'Content-Type': 'application/octet-stream', 'X-Calib-Id': c.cells.calib_id, 'Cache-Control': 'no-store', 'Content-Length': data.length, ...CORS });
    ctx.res.end(data);
  })],
  ['GET', /^\/cubes\/([^/]+)\/cells\/calib\/([0-9]{8}T[0-9]{6}_[A-Za-z0-9_-]{1,20})\/rectified\.jpg$/, withCells((c, ctx) => {
    if (!SNAP || !c.calib.history.some((h) => h.id === ctx.m[2])) return notFound('확인 그림이 없습니다');
    ctx.res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Content-Length': SNAP.length, 'Cache-Control': 'private, max-age=86400', ...CORS });
    ctx.res.end(SNAP);
  })],
  ['POST', /^\/cubes\/([^/]+)\/cells\/calib\/apply$/, withCells((c, ctx) => {
    const id = String(ctx.body.id ?? '');
    if (!c.calib.history.some((h) => h.id === id)) return notFound(`이 큐브의 보정 이력에 ${id} 이(가) 없습니다`);
    try {
      const out = cellsSave(c, { version: ctx.body.version ?? c.cells.version }, `보정 적용 ${id}`, id);
      return { ...calibView(c), changed: out.changed };
    } catch (e) { return errOut(e); }
  })],
  // 카메라
  ['GET', /^\/cameras$/, (ctx) => Object.values(ctx.w.cameras).map(cameraInfo)],
  ['POST', /^\/cameras$/, (ctx) => {
    const cube = String(ctx.body.cube ?? '').toUpperCase(), number = Number(ctx.body.number);
    if (!ctx.w.cubes[cube]) return notFound(`모르는 큐브: ${cube}`);
    if (!Number.isInteger(number) || number < 1 || number > 9) return status({ detail: '카메라 번호는 1~9' }, 422);
    const { cam, already } = addCamera(ctx.w, cube, number, ctx.body.name ?? null);
    return { camera: cam.sn, cube, already, cameras: Object.keys(ctx.w.cameras) };
  }],
  ['POST', /^\/cameras\/([^/]+)\/stream\/start$/, (ctx) => {
    const cam = ctx.w.cameras[sn(ctx)];
    if (!cam) return notFound(`모르는 카메라: ${sn(ctx)}`);
    if (ctx.w.mode === 'offline') return status({ detail: '카메라가 연결돼 있지 않습니다' }, 503);
    cam.stream.on = true;
    cam.stream.since = nowS();
    cam.stream.until = nowS() + STREAM_MAX_S;
    return cameraInfo(cam);
  }],
  ['POST', /^\/cameras\/([^/]+)\/stream\/stop$/, (ctx) => {
    const cam = ctx.w.cameras[sn(ctx)];
    if (!cam) return notFound(`모르는 카메라: ${sn(ctx)}`);
    cam.stream.on = false;
    cam.stream.until = null;
    return cameraInfo(cam);
  }],
  ['GET', /^\/cameras\/([^/]+)\/stream$/, (ctx) => {
    const cam = ctx.w.cameras[sn(ctx)];
    if (!cam) return notFound(`모르는 카메라: ${sn(ctx)}`);
    serveMjpeg(ctx.req, ctx.res, cam);
  }],
  // 설정 보드 장치 등록 — 대시보드 쪽(소유자). 발급 = 지금의 "장치 추가"와 합침(§7 5-8)
  ['POST', /^\/provision\/codes$/, (ctx) => {
    const cube = String(ctx.body.sn ?? '').trim().toUpperCase();
    if (!CUBE_SN_RE.test(cube)) return status({ detail: '큐브 시리얼 형식이 아님 (예: CUBE002)' }, 422);
    if (!ctx.w.cubes[cube] && Object.keys(ctx.w.cubes).length >= 8) return status({ detail: '가짜 api 는 큐브를 8대까지만' }, 409);
    return provisionView(issueProvisionCode(ctx.w, cube));
  }],
  ['GET', /^\/provision\/codes$/, (ctx) => [...ctx.w.provisionCodes].reverse().slice(0, 20).map(provisionView)],
  // 장치 연결 페이지 햄버거 메뉴(2026-11-18 사용자 결정): 초기화 = 설정값 지우기 명령(장치는 목록에 남음),
  // 장치 제거 = 목록에서 빼기(큐브 제어기를 빼면 그 큐브의 카메라도 함께). 실제 api 0.9.7 과 같게.
  ['POST', /^\/cubes\/([^/]+)\/erase$/, withCube((c, ctx) => {
    const w = ctx.w;
    const cams = [...new Set([...Object.keys(w.cameras).filter((k) => w.cameras[k].cube === c.sn), `${c.sn}-C1`, `${c.sn}-C2`])].sort();
    const targets = [c.sn, ...cams, `${c.sn}-AP`];
    const sent = targets.map((t) => publishCommand(t, 'erase')).every(Boolean);
    c.pending = true; // 장치가 설정값을 지우고 다시 시작해 서버에서 끊긴 흉내(텔레메트리 멈춤)
    for (const k of cams) if (w.cameras[k]) { w.cameras[k].erased = true; w.cameras[k].stream.on = false; }
    return { sn: c.sn, sent, targets };
  })],
  ['DELETE', /^\/cubes\/([^/]+)$/, withCube((c, ctx) => {
    const w = ctx.w;
    const cams = Object.keys(w.cameras).filter((k) => w.cameras[k].cube === c.sn);
    const targets = [c.sn, ...[...new Set([...cams, `${c.sn}-C1`, `${c.sn}-C2`])].sort(), `${c.sn}-AP`];
    const eraseSent = targets.map((t) => publishCommand(t, 'erase')).every(Boolean);
    for (const k of cams) delete w.cameras[k];
    for (let i = w.snapshots.length - 1; i >= 0; i--) if (w.snapshots[i].cube === c.sn) w.snapshots.splice(i, 1);
    cancel(w, c.pumpTimer);
    delete w.cubes[c.sn];
    return { sn: c.sn, removed: [c.sn, ...cams], cubes: Object.keys(w.cubes), erase_targets: targets, erase_sent: eraseSent };
  })],
  ['DELETE', /^\/cameras\/([^/]+)$/, (ctx) => {
    const w = ctx.w;
    const cam = w.cameras[sn(ctx)];
    if (!cam) return notFound(`모르는 카메라: ${sn(ctx)}`);
    const eraseSent = publishCommand(cam.sn, 'erase');
    delete w.cameras[cam.sn];
    for (let i = w.snapshots.length - 1; i >= 0; i--) if (w.snapshots[i].camera === cam.sn) w.snapshots.splice(i, 1);
    return { sn: cam.sn, removed: [cam.sn], cameras: Object.keys(w.cameras), erase_targets: [cam.sn], erase_sent: eraseSent };
  }],
  // 브로커·운영자
  ['GET', /^\/broker$/, (ctx) => brokerInfo(ctx.w)],
  ['POST', /^\/broker\/rotate$/, (ctx) => ({ ...brokerInfo(ctx.w), password: `pw-${hex(4)}` })],
  ['GET', /^\/operator\/access$/, (ctx) => ({ ...meInstance(ctx.w) })],
  ['POST', /^\/operator\/access$/, (ctx) => ({ ...meInstance(ctx.w), is_owner: false, access: 'operator', grant: { until: Math.floor(nowS()) + 3600, issued_at: Math.floor(nowS()), reason: '점검' } })],
  ['DELETE', /^\/operator\/access$/, (ctx) => ({ ...meInstance(ctx.w), is_owner: false, access: 'none' })],
];

const SENSOR_LIMITS = { temperature: [-20, 60], humidity: [0, 100], moisture_pct: [0, 100], lux: [0, 100000] };
const SENSOR_LABEL = { temperature: '온도', humidity: '습도', moisture_pct: '토양 수분', lux: '조도' };
function sensorView(c) {
  const v = sample(c, Date.now(), true);
  return {
    sn: c.sn,
    values: Object.fromEntries(SENSOR_KEYS.map((k) => [k, v[k]])),
    set: Object.fromEntries(SENSOR_KEYS.map((k) => [k, manualSet(c, k)?.value ?? null])),
  };
}

function edgeView(w) {
  const e = w.edge;
  const t = nowS();
  return {
    mode: e.mode, phase: e.phase, since: e.since, takeover_since: null, pending_upload: null,
    last_sync: t - 90, last_sync_error: null, last_upload: { t: t - 86400, result: { lines: 0, photos: 0 } }, last_upload_error: null,
    site_seen_at: null, site_channel: null, site_security: null, naver_ok_at: t - 100, events: e.events,
    api_built_tree: null, api_built_sha: null, api_version: API_VERSION, api_built_at: t - 3600, api_build_error: null,
    wifi: null, ap_active: false, stack_running: false, now: t,
    host: 'helphyai-jetson', version: 'edge-agent-1.0', lan_ip: '10.10.10.55', mac: '48:b0:2d:00:00:01', temp_c: 35,
  };
}

function match(table, method, pathname) {
  for (const [m, re, handler] of table) {
    if (typeof m === 'string' ? m !== method : !m.test(method)) continue;
    const found = re.exec(pathname);
    if (found) return { handler, m: found };
  }
  return null;
}

if (SESSIONS === 'shared') sharedWorld = newWorld('shared');

createServer(async (req, res) => {
  let url;
  try { url = new URL(req.url, `http://127.0.0.1:${PORT}`); } catch { return send(res, { detail: '잘못된 주소' }, 400); }
  if (req.method === 'OPTIONS') { res.writeHead(204, CORS); return res.end(); }
  let pathname = url.pathname.replace(/\/+$/, '') || '/';
  let table = GLOBAL;
  const inst = /^\/i\/([a-z0-9][a-z0-9_-]*)(\/.*)?$/.exec(pathname);
  if (inst) {
    if (inst[1] !== IID) return send(res, { detail: `없는 인스턴스: ${inst[1]}` }, 404);
    pathname = inst[2] || '/';
    table = INSTANCE;
  }
  const hit = match(table, req.method, pathname);
  if (!hit) { req.resume(); return send(res, { detail: `mock: 모르는 경로 ${req.method} ${url.pathname}` }, 404); }
  const raw = /\/cells\/calib\/uploads$/.test(pathname);
  const body = ['POST', 'PUT', 'DELETE', 'PATCH'].includes(req.method) ? await readBody(req, raw) : {};
  if (body.__over) return send(res, { detail: raw ? 'ZIP 이 8MB 를 넘습니다(가짜 api)' : '본문이 너무 큼' }, 413);
  try {
    const w = worldFor(req, res);
    tickWorld(w);
    const out = hit.handler({ req, res, url, m: hit.m, body, w });
    if (out === undefined) return;
    const code = out && out.__code ? out.__code : 200;
    const payload = out && out.__code ? out.__body : out;
    send(res, payload, code);
    if (code >= 500) log(req.method, url.pathname, '→', code);
  } catch (e) {
    log('처리 오류', req.method, url.pathname, e?.stack ?? e);
    send(res, { detail: '가짜 api 내부 오류' }, 500);
  }
}).listen(PORT, HOST, () => {
  log(`가짜 api 실행 중 → http://${HOST}:${PORT}  (인스턴스 ${IID}, 큐브 ${CUBE_SNS.join(', ')}, 방문자 ${SESSIONS === 'cookie' ? `따로(상한 ${SESSION_MAX}, ${SESSION_IDLE_S}초 안 쓰면 지움)` : '모두 하나'}, 장치 명령 발행 ${MOSQ_PUB ? '켬' : '끔'}, Laya ${LAYA_URL ? `진짜(${LAYA_URL})` : '흉내'})`);
  if (!JPEG) log('camera-mock.jpg 가 없어 카메라 스트림·사진은 503/404 로 응답한다');
});
