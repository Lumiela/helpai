// 자동 돌보기 기록 화면(개발자 메뉴, 2026-12-07)의 순수 함수 — node:test 로 검사한다.
//   서버(api 0.9.26) GET /cubes/{sn}/auto/log 의 항목과 Supabase audit(계정 "auto") 줄을 같은 꼴(AutoLogItem)로 맞추고,
//   보낸 값 · 출처 · 장치별 원하는 값 ↔ 보고값을 화면 문구로 바꾼다. 장치 이름은 terms.ts(사용자 결정 B1).
import type { AutoAction, AutoDeviceView, AutoLogItem, AutoLogKind, AutoReadings, AutoState, AutoView } from './backend';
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
