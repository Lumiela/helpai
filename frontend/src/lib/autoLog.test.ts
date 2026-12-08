import { test } from 'node:test';
import assert from 'node:assert/strict';
import { agoText, auditToItem, autoMode, deviceRows, evalLate, fanText, readingsText, resultText, rulesText, sentText, sourceText } from './autoLog';
import type { AutoState, AutoView } from './backend';

const NOW = 1_800_000_000;

function state(over: Partial<AutoState> = {}): AutoState {
  return {
    phase: 'day', rules: [], alerts: [], excursions: {}, events: [], paused: null, fails: 0,
    last_eval: NOW - 5, last_action: null, pump_count: 1, pump_last_at: 0, ...over,
  };
}

function view(over: Partial<AutoView> = {}, st: AutoState | null = state()): AutoView {
  return { sn: 'CUBE001', crop_id: 'rose', crop: null, crop_invalid: null, enabled: true, available: true, interval_s: 15, state: st, ...over };
}

test('보낸 값 · 출처 · 결과 문구 (장치 이름은 화면 용어)', () => {
  assert.equal(fanText(66), '중 66%');
  assert.equal(fanText(null), '—');
  assert.equal(sentText({ fan1: 33, led1: 50, pump: false, heater: 100, humid: true }), '환기팬 약 33% · 조명 50% · 물 주기 끔 · 가열 100% · 가습 켬');
  assert.equal(sentText({ heater: 0, humid: false }), '가열 0% · 가습 끔');
  assert.equal(sentText(null), '—');
  assert.equal(sourceText({ fan: 'rules', led: 'rules', pump: 'rules' }), '규칙');
  assert.equal(sourceText({ fan: 'laya', led: 'rules', heater: 'limit' }), '환기팬 Laya · 조명 규칙 · 가열 한도');
  assert.equal(resultText('ok'), '적용됨');
  assert.equal(resultText('skipped'), '안 보냄(자동 꺼짐)');
  assert.equal(resultText('error: 504'), 'error: 504');
  assert.deepEqual(rulesText(['배기팬: 온도 높음', '히터: 온도 낮음(최저 20 ℃)', 'LED: Laya 올림 (확신 0.91)']), ['환기팬: 온도 높음', '가열: 온도 낮음(최저 20 ℃)', '조명: Laya 올림 (확신 0.91)']);
  assert.equal(readingsText({ temperature: 23.44, humidity: 70.6, moisture_pct: 55, heater: null }), '23.4 ℃ · 71 % · 흙 55 %');
});

test('위쪽 띠: 켜짐 · 일시 정지 · 꺼짐 · 판정 늦음', () => {
  assert.equal(autoMode(view()).mode, 'on');
  assert.equal(autoMode(view({}, state({ last_eval: null }))).text, '켜짐 · 첫 판정 기다림');
  assert.deepEqual(autoMode(view({}, state({ paused: '연속 5회 실패' }))), { mode: 'paused', text: '일시 정지 — 연속 5회 실패' });
  assert.equal(autoMode(view({ enabled: false }, null)).mode, 'off');
  assert.equal(autoMode(null).mode, 'unknown');
  assert.equal(evalLate(view(), NOW), false);
  assert.equal(evalLate(view({}, state({ last_eval: NOW - 60 })), NOW), true);
  assert.equal(evalLate(view({ enabled: false }, state({ last_eval: NOW - 600 })), NOW), false);
  assert.equal(agoText(NOW - 7, NOW), '7초 전');
  assert.equal(agoText(NOW - 125, NOW), '2분 5초 전');
  assert.equal(agoText(null, NOW), '—');
});

test('장치별 원하는 값 ↔ 보고값, 가열 · 가습은 보고하는 큐브만', () => {
  const old = deviceRows(state({ desired: { fan1: 66, led1: 50, pump: false }, readings: { fan1: 33, led1: 50, pump: false }, source: { fan: 'rules', led: 'laya', pump: 'rules' } }), NOW);
  assert.deepEqual(old.map((r) => [r.name, r.want, r.reported, r.same, r.source]), [
    ['환기팬', '중 66%', '약 33%', false, '규칙'],
    ['조명', '50%', '50%', true, 'Laya'],
    ['물 주기', '끔', '끔', true, '규칙'],
  ]);
  assert.deepEqual(old[2].notes, ['오늘 1회']);
  const heat = deviceRows(state({
    desired: { fan1: 33, led1: 0, pump: false, heater: 0, humid: true },
    readings: { fan1: 33, led1: 0, pump: false, heater: 100, humid: true },
    source: { fan: 'rules', heater: 'limit', humid: 'rules' },
    heater: { want: false, reported: true, on_at: null, rest_until: NOW + 90, hour_on_min: 12.5, cap: false, limit: '연속 켬 10분 → 2분 쉼', dry: true },
    humid: { want: true, reported: true, on_at: NOW - 60, rest_until: null, hour_on_min: 1, cap: false, limit: null },
  }), NOW);
  assert.deepEqual(heat.map((r) => r.key), ['fan', 'led', 'pump', 'heater', 'humid']);
  assert.deepEqual([heat[3].want, heat[3].reported, heat[3].same, heat[3].source], ['0%', '100%', false, '한도']);
  assert.deepEqual(heat[3].notes, ['제습 데움', '쉼 90초 남음', '한도: 연속 켬 10분 → 2분 쉼', '지난 60분 켬 12.5분']);
  assert.equal(heat[4].same, true);
  // 예전 api(desired 없음): 원하는 값은 — , 가열은 기억의 want 로
  const legacy = deviceRows(state({ heater: { want: true, reported: false, on_at: NOW, rest_until: null, hour_on_min: 0, cap: false, limit: null } }), NOW);
  assert.deepEqual([legacy[0].want, legacy[0].same, legacy[3].want], ['—', null, '100%']);
  assert.deepEqual(deviceRows(null, NOW), []);
});

test('audit 줄 → 기록 항목 (계정 "auto" 명령 · 사람 사건)', () => {
  const cmd = auditToItem({
    id: 1, at: '2026-12-07T01:00:00Z', email: 'auto', sn: 'CUBE001', action: 'auto_control', result: 'ok',
    payload: { requested: { fan1: 66, led1: 50, pump: false, heater: 100 }, sent: { seq: 9, fan1: 66, fan2: 0, led1: 50, led2: 0, pump: false, heater: 100 }, rules: ['히터: 온도 낮음'], source: { heater: 'rules' }, readings: { temperature: 19 } },
  });
  assert.equal(cmd?.kind, 'command');
  assert.equal(cmd?.t, Date.parse('2026-12-07T01:00:00Z') / 1000);
  assert.deepEqual(cmd?.sent, { fan1: 66, led1: 50, pump: false, heater: 100 });
  assert.equal(cmd?.readings?.temperature, 19);
  const pulse = auditToItem({ id: 2, at: '2026-12-07T01:00:05Z', email: 'auto', sn: 'CUBE001', action: 'auto_control', result: 'ok', payload: { requested: { pump: false, fan1: 0, led1: 0 }, rules: ['급수: 펄스 끝'] } });
  assert.equal(pulse?.kind, 'pulse_off');
  const stale = auditToItem({ id: 3, at: '2026-12-07T01:01:00Z', email: 'auto', sn: 'CUBE001', action: 'auto_control', result: 'timeout', payload: { requested: { heater: 0, humid: false }, rules: ['히터·가습: 보고가 30초 넘게 없음 — 끔'] } });
  assert.deepEqual([stale?.kind, stale?.sent], ['stale_off', { heater: 0, humid: false }]);
  assert.equal(auditToItem({ id: 4, at: 'x', email: 'auto', sn: 'C', action: 'auto_control', result: 'ok', payload: {} }), null);
  assert.equal(auditToItem({ id: 5, at: '2026-12-07T01:00:00Z', email: 'a@b', sn: 'C', action: 'auto_set', result: 'ok', payload: { auto_mode: false } })?.event, 'off');
  assert.equal(auditToItem({ id: 6, at: '2026-12-07T01:00:00Z', email: 'a@b', sn: 'C', action: 'auto_off_manual', result: 'ok', payload: {} })?.event, 'manual_off');
  assert.equal(auditToItem({ id: 7, at: '2026-12-07T01:00:00Z', email: 'a@b', sn: 'C', action: 'crop_set', result: 'ok', payload: { crop_id: null } })?.text, '작물 해제');
  assert.equal(auditToItem({ id: 8, at: '2026-12-07T01:00:00Z', email: 'a@b', sn: 'C', action: 'control', result: 'ok', payload: {} }), null);
});

// ── Laya 판단 (2026-12-08) ──
import { heaterDetail, layaHeadText, layaRows, layaSwitchItems, suspectReasonsText } from './autoLog';
import type { AutoLayaView } from './backend';

const ANS = { fan_action: 'up', light_action: 'hold', irrigate_now: 'false', heater_action: 'up', humidifier_action: 'on', data_suspect: 'false', plant_stress: 'none' };
const CONF = { fan_action: 0.97, light_action: 0.6, irrigate_now: 0.99, heater_action: 0.95, humidifier_action: 0.93, data_suspect: 0.99, plant_stress: 0.9 };
const SW = { heater: false, humid: false, heater_pwm: false, in_range: false, suspect_scope: false, spot_cap: null };

function laya(over: Partial<AutoLayaView> = {}): AutoLayaView {
  return {
    connected: true, t: NOW - 20, age: 12.4, revision: '2026-12-07_r6', answers: { ...ANS }, confidence: { ...CONF }, suspect: false,
    low_confidence: { light_action: 0.6 }, switches: { ...SW },
    heater: { answer: 'up', confidence: 0.95, enabled: false, used: false, v6: true, skipped: '4 선택지(r6) 답 — HEATER_PWM=0 이라 쓰지 않음' },
    humid: { answer: 'on', confidence: 0.93, enabled: false, used: false, skipped: '범위 안 — 목표 추종 규칙' },
    ...over,
  };
}

test('Laya 판단 — 질문 7개 답 · 확신 · 씀 / 안 씀 까닭', () => {
  const rows = layaRows(state({ source: { fan: 'laya', led: 'rules', pump: 'rules', heater: 'rules', humid: 'rules' }, laya: laya() }));
  const by = Object.fromEntries(rows.map((r) => [r.key, r]));
  assert.equal(rows.length, 7);
  assert.deepEqual([by.fan_action.name, by.fan_action.answer, by.fan_action.use, by.fan_action.why], ['환기팬', '올림', 'used', '씀']);
  assert.deepEqual([by.light_action.use, by.light_action.why], ['skip', '확신 0.60 < 0.75 — 규칙']);
  assert.deepEqual([by.irrigate_now.answer, by.irrigate_now.why], ['안 줌', '규칙이 판단']);
  assert.equal(by.heater_action.why, '스위치 꺼짐(LAYA_HEATER=0) — 보여 주기만 · 4 선택지(r6) 답 — HEATER_PWM=0 이라 쓰지 않음');
  assert.equal(by.humidifier_action.why, '스위치 꺼짐(LAYA_HUMID=0) — 보여 주기만 · 범위 안 — 목표 추종 규칙');
  assert.deepEqual([by.data_suspect.answer, by.data_suspect.use, by.data_suspect.why], ['정상', 'info', '이상 없음']);
  assert.deepEqual([by.plant_stress.use, by.plant_stress.why], ['info', '알림에만 — 제어에 안 씀']);
  assert.equal(layaHeadText(laya()), '판 2026-12-07_r6 · 12초 전 답');
  assert.equal(layaHeadText({ connected: false, reason: 'Laya 답이 90초 넘게 없음' }), '연결 안 됨 — Laya 답이 90초 넘게 없음');
  assert.equal(layaHeadText(null), 'Laya 정보 없음(예전 api)');
  assert.deepEqual(layaRows(state({ laya: { connected: false } })), []);
});

test('Laya 판단 — 범위 안 · 습도 하한 · 데이터 이상 · 밤', () => {
  const ts = layaRows(state({ source: { fan: 'rules', led: 'rules', pump: 'rules' }, laya: laya({ target_skip: { fan: '범위 안 — 목표 추종 규칙' } }) }));
  assert.equal(ts[0].why, '범위 안 — 목표 추종 규칙');
  const ff = layaRows(state({ source: { fan: 'rules' }, laya: laya({ fan_floor: "습도 최대 초과 — Laya 'off' 대신 하한 33 %" }) }));
  assert.equal(ff[0].why, "습도 최대 초과 — Laya 'off' 대신 하한 33 %");
  const ir = layaRows(state({ source: { fan: 'laya' }, laya: laya({ in_range: ['fan'] }) }));
  assert.equal(ir[0].why, '씀 (범위 안 — LAYA_IN_RANGE)');
  const sus = layaRows(state({
    source: { fan: 'laya-hold', led: 'laya-hold', pump: 'rules' },
    laya: laya({ suspect: true, answers: { ...ANS, data_suspect: 'true' }, suspect_reasons: ['soil_sensor'], suspect_scope: '까닭이 토양 · 조도뿐 — 히터 · 가습은 이어서' }),
  }));
  const s = Object.fromEntries(sus.map((r) => [r.key, r]));
  assert.equal(s.fan_action.why, '데이터 이상 — 출력 유지');
  assert.equal(s.data_suspect.why, '출력 유지 · 가열 · 가습 끔 — 까닭: 토양 센서 · 까닭이 토양 · 조도뿐 — 히터 · 가습은 이어서');
  const weak = layaRows(state({ source: {}, laya: laya({ answers: { ...ANS, data_suspect: 'true' }, confidence: { ...CONF, data_suspect: 0.7 } }) }));
  assert.equal(weak.find((r) => r.key === 'data_suspect')!.why, '확신 0.70 < 0.8 — 무시');
  const night = layaRows(state({ phase: 'night', source: { led: 'rules' }, laya: laya({ low_confidence: {} }) }));
  assert.equal(night[1].why, '밤 — 조명은 시각 규칙');
  const used = layaRows(state({ source: { heater: 'laya' }, laya: laya({ heater: { answer: 'up', confidence: 0.95, enabled: true, used: true, pwm: true, v6: true } }) }));
  assert.deepEqual([used[3].use, used[3].why], ['used', '씀']);
  const r3 = layaRows(state({ laya: laya({ answers: { fan_action: 'hold' }, heater: undefined, humid: undefined }) }));
  assert.equal(r3.find((r) => r.key === 'heater_action')!.use, 'none');
  assert.equal(suspectReasonsText([]), '까닭 모름');
  assert.equal(suspectReasonsText(['stale', 'new_code']), '보고 끊김 · new_code');
});

test('서버 스위치 · 가열 세부', () => {
  assert.deepEqual(layaSwitchItems(undefined), []);
  const sw = layaSwitchItems({ ...SW, heater_pwm: true, spot_cap: 28 });
  assert.equal(sw.length, 6);
  assert.deepEqual(sw.filter((x) => x.on).map((x) => x.name), ['HEATER_PWM', 'HEATER_SPOT_CAP']);
  assert.equal(sw[5].text, '한 자리 28 ℃ 상한');
  const st = state({
    heater: { want: true, reported: true, on_at: NOW - 60, rest_until: null, hour_on_min: 5, cap: false, limit: null,
      pwm: false, duty: 100, sp: 23, sp_mode: 'target', d10: 0.34, energy_s: 1800, dir: null, spot_max: 28.46, spot_cap: false, spot_cap_c: null },
  });
  assert.deepEqual(heaterDetail(st), ['켬 · 끔(PWM 꺼짐)', '원하는 100 %', '기준 23.0 ℃(목표)', '10분 +0.3 ℃', '지난 60분 에너지 30분어치', '센서 셋 최고 28.5 ℃']);
  const pw = state({
    heater: { want: true, reported: true, on_at: null, rest_until: null, hour_on_min: 0, cap: false, limit: null,
      pwm: true, duty: 0, dir: 'off', spot_max: 28.2, spot_cap: true, spot_cap_c: 28, report_mismatch: { sent: 60, reported: 100 } },
  });
  assert.deepEqual(heaterDetail(pw), ['10 % 계단(PWM)', '방향 끔', '원하는 0 %', '센서 셋 최고 28.2 ℃ / 상한 28 ℃', '한 자리 상한으로 끔', '보고 100 % ≠ 보낸 60 %']);
  assert.deepEqual(heaterDetail(state()), []);
});
