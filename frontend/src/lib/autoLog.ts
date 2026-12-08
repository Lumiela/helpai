// 자동 돌보기 기록 화면(개발자 메뉴, 2026-12-07)의 순수 함수 — node:test 로 검사한다.
//   서버(api 0.9.26) GET /cubes/{sn}/auto/log 의 항목과 Supabase audit(계정 "auto") 줄을 같은 꼴(AutoLogItem)로 맞추고,
//   보낸 값 · 출처 · 장치별 원하는 값 ↔ 보고값을 화면 문구로 바꾼다. 장치 이름은 terms.ts(사용자 결정 B1).
import type { AutoAction, AutoDeviceView, AutoLayaDevice, AutoLayaSwitches, AutoLayaView, AutoLogItem, AutoLogKind, AutoReadings, AutoState, AutoView } from './backend';
import { TERMS, fanWord, friendlyRule } from './terms';

export const FAN_STEPS = [0, 33, 66, 100] as const;

export function fanText(pct: number | null | undefined): string {
  if (pct == null) return '—';
  let i = 0;
  FAN_STEPS.forEach((s, k) => { if (Math.abs(s - pct) < Math.abs(FAN_STEPS[i] - pct)) i = k; });
  return `${fanWord(i)} ${Math.round(pct)}%`;
}

const onOff = (v: boolean | null | undefined) => (v == null ? '—' : v ? '켬' : '끔');
const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v)}%`);

// 보낸 값 한 줄. 예: "환기팬 중 66% · 조명 50% · 물 주기 끔 · 가열 100% · 가습 켬"
export function sentText(sent: AutoAction['sent'] | undefined): string {
  if (!sent) return '—';
  const parts: string[] = [];
  if (sent.fan1 != null) parts.push(`${TERMS.outer} ${fanText(sent.fan1)}`);
  if (sent.led1 != null) parts.push(`${TERMS.light} ${pct(sent.led1)}`);
  if (sent.pump != null) parts.push(`${TERMS.water} ${onOff(sent.pump)}`);
  if (sent.heater != null) parts.push(`${TERMS.heat} ${pct(sent.heater)}`);
  if (sent.humid != null) parts.push(`${TERMS.humid} ${onOff(sent.humid)}`);
  return parts.length ? parts.join(' · ') : '—';
}

export const SOURCE_LABEL: Record<string, string> = {
  rules: '규칙',
  laya: 'Laya',
  'laya-hold': 'Laya 유지',
  limit: '한도',
};

const SOURCE_DEVICE: Array<[string, string]> = [
  ['fan', TERMS.outer], ['led', TERMS.light], ['pump', TERMS.water], ['heater', TERMS.heat], ['humid', TERMS.humid],
];

// 출처 한 줄. 모두 규칙이면 "규칙", 아니면 장치마다. 예: "환기팬 Laya · 조명 규칙 · 가열 한도"
export function sourceText(source: Record<string, string> | null | undefined): string {
  if (!source) return '—';
  const known = SOURCE_DEVICE.filter(([k]) => source[k]);
  if (known.length === 0) return '—';
  const vals = new Set(known.map(([k]) => source[k]));
  if (vals.size === 1) return SOURCE_LABEL[[...vals][0]] ?? [...vals][0];
  return known.map(([k, name]) => `${name} ${SOURCE_LABEL[source[k]] ?? source[k]}`).join(' · ');
}

export const KIND_LABEL: Record<AutoLogKind, string> = {
  command: '판정 명령',
  pulse_off: '물 주기 끝',
  stale_off: '보고 끊김 끔',
  event: '사건',
};

export const EVENT_LABEL: Record<string, string> = {
  on: '켬',
  off: '끔',
  manual_off: '사람 조작으로 꺼짐',
  pause: '일시 정지',
  resume: '재개',
  crop: '작물 바꿈',
  start: '판정 시작',
  gone: '꺼짐 확인',
};

export function resultOk(result: string | undefined): boolean {
  return result === 'ok';
}

export function resultText(result: string | undefined): string {
  if (!result) return '—';
  if (result === 'ok') return '적용됨';
  if (result === 'skipped') return '안 보냄(자동 꺼짐)';
  return result;
}

// 판단 문장 → 화면 이름(개발자 화면이라 Laya · 확신은 그대로)
export function rulesText(rules: string[] | undefined): string[] {
  return (rules ?? []).map((r) => friendlyRule(r, true)).filter((r): r is string => Boolean(r));
}

// "n초 전" (now · t 는 epoch 초)
export function agoText(t: number | null | undefined, now: number): string {
  if (!t) return '—';
  const d = Math.max(0, Math.round(now - t));
  if (d < 60) return `${d}초 전`;
  if (d < 3600) return `${Math.floor(d / 60)}분 ${d % 60}초 전`;
  if (d < 86400) return `${Math.floor(d / 3600)}시간 ${Math.floor((d % 3600) / 60)}분 전`;
  return `${Math.floor(d / 86400)}일 전`;
}

export type AutoMode = 'on' | 'paused' | 'off' | 'unknown';

// 위쪽 띠: 켜짐 / 일시 정지(사유) / 꺼짐. 켜졌는데 판정 기억이 없으면 '켜짐 · 첫 판정 기다림'
export function autoMode(view: AutoView | null): { mode: AutoMode; text: string } {
  if (!view) return { mode: 'unknown', text: '모름' };
  if (!view.enabled) return { mode: 'off', text: '꺼짐' };
  if (view.state?.paused) return { mode: 'paused', text: `일시 정지 — ${view.state.paused}` };
  if (!view.state?.last_eval) return { mode: 'on', text: '켜짐 · 첫 판정 기다림' };
  return { mode: 'on', text: '켜짐 · 판정 중' };
}

// 판정이 늦는지: 주기의 3배 넘게 판정이 없으면 true (서버 루프 멈춤 · 일시 정지 등)
export function evalLate(view: AutoView | null, now: number): boolean {
  const t = view?.state?.last_eval;
  if (!view?.enabled || !t) return false;
  return now - t > Math.max(30, (view.interval_s || 10) * 3);
}

export interface DeviceRow {
  key: 'fan' | 'led' | 'pump' | 'heater' | 'humid';
  name: string;
  want: string; // 자동 제어가 원하는 값
  reported: string; // 장치가 보고한 값(마지막 판정이 읽은 값)
  same: boolean | null; // 같은지(모르면 null)
  source: string;
  notes: string[]; // 쉼 · 한도 · 제습 데움 · 오늘 물 주기 횟수 등
}

function deviceNotes(d: AutoDeviceView | null | undefined, now: number): string[] {
  if (!d) return [];
  const n: string[] = [];
  if (d.dry) n.push('제습 데움');
  if (d.rest_until && d.rest_until > now) n.push(`쉼 ${Math.ceil(d.rest_until - now)}초 남음`);
  if (d.cap) n.push('온도 상한으로 끔');
  if (d.limit) n.push(`한도: ${d.limit}`);
  if (d.hour_on_min > 0) n.push(`지난 60분 켬 ${d.hour_on_min}분`);
  return n;
}

const eqBool = (a: boolean | null | undefined, b: boolean | null | undefined) => (a == null || b == null ? null : a === b);
const eqNum = (a: number | null | undefined, b: number | null | undefined) => (a == null || b == null ? null : Math.round(a) === Math.round(b));

// 장치별 원하는 값 ↔ 보고값. 가열 · 가습은 장치가 보고하는 큐브(제어기 1.8.6~)만
export function deviceRows(st: AutoState | null | undefined, now: number): DeviceRow[] {
  if (!st) return [];
  const want = st.desired ?? null;
  const rd: AutoReadings = st.readings ?? {};
  const src = st.source ?? {};
  const s = (k: string) => (src[k] ? SOURCE_LABEL[src[k]] ?? src[k] : '—');
  const rows: DeviceRow[] = [
    { key: 'fan', name: TERMS.outer, want: fanText(want?.fan1), reported: fanText(rd.fan1), same: eqNum(want?.fan1, rd.fan1), source: s('fan'), notes: [] },
    { key: 'led', name: TERMS.light, want: pct(want?.led1), reported: pct(rd.led1), same: eqNum(want?.led1, rd.led1), source: s('led'), notes: [] },
    {
      key: 'pump', name: TERMS.water, want: onOff(want?.pump), reported: onOff(rd.pump), same: eqBool(want?.pump, rd.pump), source: s('pump'),
      notes: [`오늘 ${st.pump_count ?? 0}회`, ...(st.pump_last_at ? [`마지막 ${agoText(st.pump_last_at, now)}`] : [])],
    },
  ];
  if (want?.heater != null || st.heater) {
    const w = want?.heater ?? (st.heater?.want == null ? null : st.heater.want ? 100 : 0);
    rows.push({ key: 'heater', name: TERMS.heat, want: pct(w), reported: pct(rd.heater), same: eqNum(w, rd.heater), source: s('heater'), notes: deviceNotes(st.heater, now) });
  }
  if (want?.humid != null || st.humid) {
    const w = want?.humid ?? st.humid?.want ?? null;
    rows.push({ key: 'humid', name: TERMS.humid, want: onOff(w), reported: onOff(rd.humid), same: eqBool(w, rd.humid), source: s('humid'), notes: deviceNotes(st.humid, now) });
  }
  return rows;
}

// 그때 읽은 값 짧게. 예: "23.4 ℃ · 71 % · 흙 55 %"
export function readingsText(r: AutoReadings | null | undefined): string {
  if (!r) return '—';
  const p: string[] = [];
  if (r.temperature != null) p.push(`${r.temperature.toFixed(1)} ℃`);
  if (r.humidity != null) p.push(`${Math.round(r.humidity)} %`);
  if (r.moisture_pct != null) p.push(`흙 ${Math.round(r.moisture_pct)} %`);
  if (r.lux != null) p.push(`${Math.round(r.lux)} lx`);
  return p.length ? p.join(' · ') : '—';
}

// ── Supabase audit 줄 → 같은 꼴 (서버를 다시 시작하기 전 이력) ──
export interface AuditRowLike {
  id: number;
  at: string;
  email: string | null;
  sn: string;
  action: string;
  payload: unknown;
  result: string | null;
}

const SENT_KEYS = ['fan1', 'led1', 'pump', 'heater', 'humid'] as const;

export function auditToItem(row: AuditRowLike): AutoLogItem | null {
  const t = Date.parse(row.at) / 1000;
  if (!Number.isFinite(t)) return null;
  const p = (row.payload && typeof row.payload === 'object' ? row.payload : {}) as Record<string, unknown>;
  if (row.action === 'auto_control') {
    const raw = (p.sent && typeof p.sent === 'object' ? p.sent : {}) as Record<string, unknown>;
    const req = (p.requested && typeof p.requested === 'object' ? p.requested : null) as Record<string, unknown> | null;
    // 자동 제어가 직접 채운 키만(요청 본문). 예전 줄에 요청이 없으면 보낸 프레임에서 다섯 키
    const from = req ?? raw;
    const sent: Record<string, unknown> = {};
    for (const k of SENT_KEYS) if (from[k] !== undefined) sent[k] = from[k];
    const rules = Array.isArray(p.rules) ? (p.rules as unknown[]).map(String) : [];
    const kind: AutoLogKind = rules[0] === '급수: 펄스 끝' ? 'pulse_off' : /^히터·가습: 보고가/.test(rules[0] ?? '') ? 'stale_off' : 'command';
    return {
      t, kind, sent: sent as AutoAction['sent'], result: row.result ?? undefined, rules,
      source: (p.source && typeof p.source === 'object' ? p.source : null) as Record<string, string> | null,
      readings: (p.readings && typeof p.readings === 'object' ? p.readings : null) as AutoReadings | null,
    };
  }
  if (row.action === 'auto_set') {
    const on = p.auto_mode === true;
    return { t, kind: 'event', event: on ? 'on' : 'off', text: on ? '자동 제어 켬' : '자동 제어 끔' };
  }
  if (row.action === 'auto_off_manual') return { t, kind: 'event', event: 'manual_off', text: '사람이 직접 조작해 자동 제어가 꺼짐' };
  if (row.action === 'crop_set') return { t, kind: 'event', event: 'crop', text: `작물 ${typeof p.crop_id === 'string' ? p.crop_id : '해제'}` };
  return null;
}

// ── Laya 판단 (2026-12-08, api 0.9.23~ state.laya · 0.9.33 switches) ──
// 질문 7개마다 답 · 확신 · 그 답을 제어에 썼는지(안 썼으면 까닭). 정답 기준과 문턱은 서버 app/laya.py · autoctl.py.
export const LAYA_QUESTIONS = ['fan_action', 'light_action', 'irrigate_now', 'heater_action', 'humidifier_action', 'data_suspect', 'plant_stress'] as const;
export type LayaQuestion = (typeof LAYA_QUESTIONS)[number];

export const LAYA_Q_NAME: Record<LayaQuestion, string> = {
  fan_action: TERMS.outer,
  light_action: TERMS.light,
  irrigate_now: TERMS.water,
  heater_action: TERMS.heat,
  humidifier_action: TERMS.humid,
  data_suspect: '데이터 이상',
  plant_stress: '식물 스트레스',
};

const LAYA_ANSWER: Record<LayaQuestion, Record<string, string>> = {
  fan_action: { off: '끔', down: '내림', hold: '유지', up: '올림' },
  light_action: { off: '끔', decrease: '줄임', hold: '유지', increase: '올림' },
  irrigate_now: { true: '물 줌', false: '안 줌' },
  heater_action: { off: '끔', down: '내림', hold: '유지', up: '올림', on: '켬' },
  humidifier_action: { off: '끔', hold: '유지', on: '켬' },
  data_suspect: { true: '이상', false: '정상' },
  plant_stress: { none: '없음', mild: '약함', moderate: '중간', severe: '심함' },
};

// 서버 문턱(app/laya.py) — 배기팬 · LED 0.75, 급수 0.9, 데이터 이상 0.8
const LAYA_MIN: Partial<Record<LayaQuestion, number>> = { fan_action: 0.75, light_action: 0.75, irrigate_now: 0.9, data_suspect: 0.8 };
const LAYA_SOURCE: Partial<Record<LayaQuestion, string>> = { fan_action: 'fan', light_action: 'led', irrigate_now: 'pump' };

// 수집기 교사(labeler.suspect_reasons) 까닭 코드
export const SUSPECT_REASON: Record<string, string> = {
  stale: '보고 끊김',
  missing_temp_humidity: '온습도 없음',
  missing_lux: '조도 없음',
  soil_sensor: '토양 센서',
  stuck_temperature: '온도 멈춤',
  no_rise_after_watering: '물 준 뒤 안 오름',
  led_high_lux_low: '조명 켬인데 어두움',
  temp_spike: '온도 튐',
  temp_humidity_mismatch: '온습도 어긋남',
  temp_no_response: '온도 반응 없음',
  temp_impossible: '불가능한 온도',
};

export type LayaUse = 'used' | 'skip' | 'info' | 'none';
export interface LayaRow {
  key: LayaQuestion;
  name: string;
  answer: string; // 화면 말(모르는 값은 그대로)
  confidence: number | null;
  use: LayaUse; // used = 제어에 씀 · skip = 안 씀(까닭) · info = 제어 대상 아님 · none = 이 판에 없음
  why: string;
}

const conf2 = (c: number) => c.toFixed(2);

export function layaAnswerText(q: LayaQuestion, a: string | null | undefined): string {
  if (a == null) return '—';
  return LAYA_ANSWER[q][a] ?? a;
}

export function suspectReasonsText(rs: string[] | null | undefined): string {
  if (!rs || rs.length === 0) return '까닭 모름';
  return rs.map((r) => SUSPECT_REASON[r] ?? r).join(' · ');
}

function deviceUse(q: LayaQuestion, d: AutoLayaDevice | undefined, sw: string): Pick<LayaRow, 'use' | 'why'> {
  if (!d) return { use: 'none', why: '이 판 답에는 없음' };
  if (d.used) return { use: 'used', why: '씀' };
  const extra = d.skipped ? ` · ${d.skipped}` : '';
  if (!d.enabled) return { use: 'skip', why: `스위치 꺼짐(${sw}=0) — 보여 주기만${extra}` };
  if (d.skipped) return { use: 'skip', why: d.skipped };
  const min = q === 'heater_action' ? (d.answer === 'up' || d.answer === 'on' ? 0.9 : 0.75) : d.answer === 'on' ? 0.9 : 0.75;
  return { use: 'skip', why: d.confidence < min ? `확신 ${conf2(d.confidence)} < ${min} — 규칙` : '규칙이 판단' };
}

export function layaRows(st: AutoState | null | undefined): LayaRow[] {
  const L = st?.laya;
  if (!L || !L.connected || !L.answers) return [];
  const src = st?.source ?? {};
  const night = st?.phase === 'night';
  return LAYA_QUESTIONS.map((q) => {
    const a = L.answers?.[q] ?? null;
    const c = L.confidence?.[q] ?? null;
    const base = { key: q, name: LAYA_Q_NAME[q], answer: layaAnswerText(q, a), confidence: c };
    if (q === 'heater_action') return { ...base, ...deviceUse(q, L.heater, 'LAYA_HEATER') };
    if (q === 'humidifier_action') return { ...base, ...deviceUse(q, L.humid, 'LAYA_HUMID') };
    if (a == null) return { ...base, use: 'none' as LayaUse, why: '이 판 답에는 없음' };
    if (q === 'plant_stress') return { ...base, use: 'info' as LayaUse, why: '알림에만 — 제어에 안 씀' };
    if (q === 'data_suspect') {
      if (L.suspect) {
        const scope = L.suspect_scope ? ` · ${L.suspect_scope}` : '';
        return { ...base, use: 'used' as LayaUse, why: `출력 유지 · 가열 · 가습 끔 — 까닭: ${suspectReasonsText(L.suspect_reasons)}${scope}` };
      }
      if (a === 'true') return { ...base, use: 'skip' as LayaUse, why: `확신 ${c == null ? '—' : conf2(c)} < 0.8 — 무시` };
      return { ...base, use: 'info' as LayaUse, why: '이상 없음' };
    }
    const dev = LAYA_SOURCE[q]!;
    const s = src[dev];
    if (s === 'laya') {
      const inRange = (L.in_range ?? []).includes(dev);
      return { ...base, use: 'used' as LayaUse, why: inRange ? '씀 (범위 안 — LAYA_IN_RANGE)' : '씀' };
    }
    if (s === 'laya-hold') return { ...base, use: 'skip' as LayaUse, why: '데이터 이상 — 출력 유지' };
    if (q === 'light_action' && night) return { ...base, use: 'skip' as LayaUse, why: '밤 — 조명은 시각 규칙' };
    const min = LAYA_MIN[q]!;
    if (L.low_confidence?.[q] != null || (c != null && c < min)) {
      return { ...base, use: 'skip' as LayaUse, why: `확신 ${c == null ? '—' : conf2(c)} < ${min} — 규칙` };
    }
    if (q === 'fan_action' && L.fan_floor) return { ...base, use: 'skip' as LayaUse, why: L.fan_floor };
    const ts = L.target_skip?.[dev];
    if (ts) return { ...base, use: 'skip' as LayaUse, why: ts };
    return { ...base, use: 'skip' as LayaUse, why: s === 'limit' ? '한도가 먼저' : '규칙이 판단' };
  });
}

// Laya 머리 줄. 예: "r6 2026-12-07_r6 · 12초 전 답"
export function layaHeadText(L: AutoLayaView | null | undefined): string {
  if (!L) return 'Laya 정보 없음(예전 api)';
  if (!L.connected) return `연결 안 됨${L.reason ? ` — ${L.reason}` : ''}`;
  const p = [`판 ${L.revision ?? '—'}`];
  if (L.age != null) p.push(`${Math.round(L.age)}초 전 답`);
  if (L.suspect) p.push('데이터 이상');
  return p.join(' · ');
}

// 서버 스위치(api 0.9.33~). 없으면 빈 목록
export function layaSwitchItems(sw: AutoLayaSwitches | null | undefined): Array<{ name: string; on: boolean; text: string }> {
  if (!sw) return [];
  return [
    { name: 'LAYA_HEATER', on: sw.heater, text: `${TERMS.heat} 답 씀` },
    { name: 'HEATER_PWM', on: sw.heater_pwm, text: `${TERMS.heat} 10 % 계단` },
    { name: 'LAYA_HUMID', on: sw.humid, text: `${TERMS.humid} 답 씀` },
    { name: 'LAYA_IN_RANGE', on: sw.in_range, text: '범위 안에서도 답 씀' },
    { name: 'LAYA_SUSPECT_SCOPE', on: sw.suspect_scope, text: '토양 · 조도 이상은 가열 · 가습 이어서' },
    { name: 'HEATER_SPOT_CAP', on: sw.spot_cap != null, text: sw.spot_cap != null ? `한 자리 ${sw.spot_cap} ℃ 상한` : '한 자리 상한' },
  ];
}

const DIR_KO: Record<string, string> = { off: '끔', down: '내림', hold: '유지', up: '올림' };
const SP_MODE_KO: Record<string, string> = { base: '기본', dry: '제습', target: '목표' };

// 가열 세부(api 0.9.30~ PWM 값 · 0.9.33 센서 셋). 예: ["10 % 계단 꺼짐(켬 · 끔)", "원하는 100 %", "기준 23 ℃(목표)", ...]
export function heaterDetail(st: AutoState | null | undefined): string[] {
  const h = st?.heater;
  if (!h) return [];
  const p: string[] = [];
  if (h.pwm != null) p.push(h.pwm ? '10 % 계단(PWM)' : '켬 · 끔(PWM 꺼짐)');
  if (h.dir) p.push(`방향 ${DIR_KO[h.dir] ?? h.dir}`);
  if (h.duty != null) p.push(`원하는 ${Math.round(h.duty)} %`);
  if (h.sp != null) p.push(`기준 ${h.sp.toFixed(1)} ℃${h.sp_mode ? `(${SP_MODE_KO[h.sp_mode] ?? h.sp_mode})` : ''}`);
  if (h.d10 != null) p.push(`10분 ${h.d10 >= 0 ? '+' : ''}${h.d10.toFixed(1)} ℃`);
  if (h.energy_s != null) p.push(`지난 60분 에너지 ${Math.round(h.energy_s / 60)}분어치`);
  const spot = h.spot_max ?? st?.readings?.temp_spot_max;
  if (spot != null) p.push(`센서 셋 최고 ${spot.toFixed(1)} ℃${h.spot_cap_c ? ` / 상한 ${h.spot_cap_c} ℃` : ''}`);
  if (h.spot_cap) p.push('한 자리 상한으로 끔');
  if (h.report_mismatch) p.push(`보고 ${h.report_mismatch.reported} % ≠ 보낸 ${h.report_mismatch.sent} %`);
  return p;
}
