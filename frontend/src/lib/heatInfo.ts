// 가열 · 가습 · 자동 돌보기 안내 문구 (2026-12-07 UI 점검, docs/14 §0 A1·A3·A4).
//   - 가열이 켜져 있으면 몇 분째인지, 꺼졌으면 왜 꺼졌는지(쉼 · 온도 상한 · 장치가 스스로 끔)를 알려 준다.
//   - 자동 돌보기 중이면 서버(api /auto)의 판단 문장과 가열 기억(on_at · rest_until · hour_on_min · limit)을 쓴다.
//   - 직접 켠 가열에는 서버 한도가 없다(사람이 조작하면 자동 돌보기가 꺼진다) → 켜기 전에 그 사실을 알린다.
// 순수 함수만 두어 node:test 로 검사한다.

import type { ActuatorState } from '../types/smartfarm';
import type { AutoAction, AutoView } from './backend';
import { friendlyRule, TERMS } from './terms';

// 펌웨어가 가열을 스스로 끄는 연속 시간(12-06 실측 10분, 펌웨어 1.8.6 원본 미확인) · 서버 자동 제어 상한(autoctl HEATER_TEMP_CAP)
export const HEATER_FIRMWARE_LIMIT_MIN = 10;
export const HEATER_TEMP_CAP_C = 28;
const SELF_OFF_SHOW_MS = 30 * 60_000; // '장치가 스스로 껐어요'를 보여 주는 시간

const minutes = (ms: number) => Math.max(0, Math.floor(ms / 60_000));

function agoText(ms: number): string {
  const m = minutes(ms);
  if (m < 1) return '방금';
  if (m < 60) return `${m}분 전`;
  return `${Math.floor(m / 60)}시간 전`;
}

export interface TempNow {
  value: number | null;
  min: number | null; // 지금 시간대(주간·야간) 최저 온도
}

export interface DeviceInfo {
  show: boolean; // 장치가 그 값을 보고할 때만 조작을 보인다
  on: boolean;
  state: string; // '켜짐 50%' · '꺼짐'
  lines: string[]; // 설명 줄(위에서부터 중요한 순)
  note: string | null; // 조작 아래 작은 안내(직접 조작 시 한도 등)
}

const heaterRules = (view: AutoView | undefined, devMode: boolean) =>
  (view?.enabled ? view.state?.rules ?? [] : [])
    .filter((r) => /^히터/.test(r))
    .map((r) => friendlyRule(r, devMode))
    .filter((r): r is string => Boolean(r));

export function heaterInfo(a: ActuatorState, view: AutoView | undefined, now: number, temp: TempNow, devMode = false): DeviceInfo {
  const pct = Math.max(0, Math.min(100, Math.round(a.heaterPower ?? 0)));
  const on = pct > 0;
  const show = Boolean(a.heaterSupported);
  const auto = Boolean(view?.enabled);
  const dv = auto ? view?.state?.heater ?? null : null;
  const lines: string[] = [];

  if (temp.value !== null) {
    lines.push(temp.min !== null ? `지금 ${temp.value.toFixed(1)}°C · 최저 ${temp.min}°C` : `지금 ${temp.value.toFixed(1)}°C`);
  }

  const onAt = dv?.on_at ? dv.on_at * 1000 : a.heaterOnSince ?? null;
  if (on) {
    lines.push(onAt ? `${Math.max(1, minutes(now - onAt))}분째 켜져 있어요` : '켜져 있어요');
    if (dv && dv.hour_on_min > 0) lines.push(`지난 1시간 동안 ${Math.round(dv.hour_on_min)}분 켜졌어요`);
  } else if (dv) {
    const restMs = dv.rest_until ? dv.rest_until * 1000 - now : 0;
    if (restMs > 0) lines.push(`쉬는 중이에요 · ${Math.max(1, Math.ceil(restMs / 60_000))}분 뒤 다시 켤 수 있어요`);
    if (dv.cap) lines.push(`온도가 ${HEATER_TEMP_CAP_C}°C를 넘어 껐어요 · 내려오면 다시 켤 수 있어요`);
    else if (dv.limit === '장치가 끔') lines.push(`연속 가동 한도(약 ${HEATER_FIRMWARE_LIMIT_MIN}분)로 장치가 스스로 껐어요`);
    else if (dv.limit) lines.push(`${dv.limit}(으)로 껐어요`);
  } else if (a.heaterSelfOffAt && now - a.heaterSelfOffAt < SELF_OFF_SHOW_MS) {
    lines.push(`${agoText(now - a.heaterSelfOffAt)} 장치가 스스로 껐어요 · 연속 가동 한도(약 ${HEATER_FIRMWARE_LIMIT_MIN}분)로 보여요`);
  }

  // 규칙 문장은 '가열: …' 으로 시작한다 — 이 칸이 이미 가열이라 앞말은 '자동 판단'으로 바꾼다
  // 장치가 스스로 끈 것 · 쉬는 중은 위 줄이 이미 말한다 — 같은 뜻의 규칙 문장은 빼서 겹치지 않게
  const told = Boolean(dv?.limit || dv?.cap || (dv?.rest_until && dv.rest_until * 1000 > now));
  for (const r of heaterRules(view, devMode)) if (!(told && /스스로 끔|쉼|상한/.test(r)) && !lines.includes(r)) lines.push(`자동 판단 · ${r.replace(/^가열\s*:\s*/, '')}`);

  const note = auto
    ? `${TERMS.auto}가 온도에 맞춰 켜고 꺼요. ${HEATER_TEMP_CAP_C}°C 이상이면 끄고, 오래 켜지면 쉬게 해요.`
    : `켜면 약 ${HEATER_FIRMWARE_LIMIT_MIN}분 뒤 장치가 스스로 꺼요. 직접 켜면 서버의 온도 상한(${HEATER_TEMP_CAP_C}°C)이 적용되지 않으니 곁에서 지켜봐 주세요.`;

  return { show, on, state: on ? `켜짐 ${pct}%` : '꺼짐', lines, note };
}

export function humidInfo(a: ActuatorState, view: AutoView | undefined, humidity: { value: number | null; max: number | null }, devMode = false): DeviceInfo {
  const on = Boolean(a.humidOn);
  const lines: string[] = [];
  if (humidity.value !== null) lines.push(humidity.max !== null ? `지금 습도 ${Math.round(humidity.value)}% · 최대 ${humidity.max}%` : `지금 습도 ${Math.round(humidity.value)}%`);
  const rules = (view?.enabled ? view.state?.rules ?? [] : []).filter((r) => /^가습/.test(r)).map((r) => friendlyRule(r, devMode)).filter((r): r is string => Boolean(r));
  for (const r of rules) lines.push(`자동 판단 · ${r.replace(/^가습\s*:\s*/, '')}`);
  return {
    show: Boolean(a.humidSupported),
    on,
    state: on ? '켜짐' : '꺼짐',
    lines,
    note: view?.enabled ? `${TERMS.auto}가 습도에 맞춰 켜고 꺼요.` : '큐브 안이 건조할 때 습도를 올려요. 물통의 물을 확인해 주세요.',
  };
}

// 요약 문장에 붙일 가열·가습 조각. 둘 다 꺼져 있거나 장치가 없으면 빈 배열.
export function heatHumidParts(a: ActuatorState): string[] {
  const parts: string[] = [];
  if (a.heaterSupported && (a.heaterPower ?? 0) > 0) parts.push(`${TERMS.heat} ${Math.round(a.heaterPower ?? 0)}%`);
  if (a.humidSupported && a.humidOn) parts.push(`${TERMS.humid} 켜짐`);
  return parts;
}

// 상태 카드의 '가열 · 가습' 칸 값. 장치가 없으면 null(칸을 숨김).
export function heatHumidValue(a: ActuatorState): string | null {
  if (!a.heaterSupported && !a.humidSupported) return null;
  const heat = a.heaterSupported ? ((a.heaterPower ?? 0) > 0 ? `${Math.round(a.heaterPower ?? 0)}%` : '끔') : '—';
  const humid = a.humidSupported ? (a.humidOn ? '켜짐' : '끔') : '—';
  return `${heat} · ${humid}`;
}

const SENT_WORDS: Array<[keyof NonNullable<AutoAction['sent']>, (v: number | boolean) => string]> = [
  ['heater', (v) => (Number(v) > 0 ? `${TERMS.heat} 켬` : `${TERMS.heat} 끔`)],
  ['humid', (v) => (v ? `${TERMS.humid} 켬` : `${TERMS.humid} 끔`)],
  ['led1', (v) => (Number(v) > 0 ? `${TERMS.light} ${v}%` : `${TERMS.light} 끔`)],
  ['fan1', (v) => (Number(v) > 0 ? `${TERMS.outer} 켬` : `${TERMS.outer} 끔`)],
  ['pump', (v) => (v ? TERMS.water : `${TERMS.water} 멈춤`)],
];

export interface AutoLine {
  text: string;
  at: number | null; // epoch ms
}

// 자동 돌보기가 지금 하는 일 한 줄. 꺼져 있으면 null.
export function autoLine(view: AutoView | undefined, now: number, devMode = false): AutoLine | null {
  if (!view?.enabled) return null;
  const st = view.state;
  if (!st) return { text: `${TERMS.auto} 켜짐 · 판단을 기다리는 중`, at: null };
  if (st.paused) return { text: `${TERMS.auto} 잠시 멈춤 · ${st.paused}`, at: null };
  const last = st.last_action;
  if (last && now - last.t * 1000 < 60 * 60_000) {
    const rules = (last.rules ?? []).map((r) => friendlyRule(r, devMode)).filter((r): r is string => Boolean(r));
    const sent = last.sent ? SENT_WORDS.filter(([k]) => last.sent![k] !== undefined).map(([k, f]) => f(last.sent![k] as number | boolean)) : [];
    const what = rules.length ? rules.slice(0, 2).join(' · ') : sent.join(' · ');
    const failed = last.result !== 'ok' ? ' (장치가 받지 못했어요)' : '';
    return { text: `${what || '조절함'}${failed} · ${agoText(now - last.t * 1000)}`, at: last.t * 1000 };
  }
  return { text: '지켜보는 중 · 최근 1시간 동안 바꾼 것 없음', at: null };
}
