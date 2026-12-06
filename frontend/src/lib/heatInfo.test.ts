import assert from 'node:assert/strict';
import test from 'node:test';
import type { AutoView } from './backend';
import { DEFAULT_ACTUATOR } from './deviceMap';
import { autoLine, heatHumidParts, heatHumidValue, heaterInfo, humidInfo } from './heatInfo';
import { fanWord, friendlyRule } from './terms';

const NOW = Date.parse('2026-12-07T03:00:00+09:00');
const temp = { value: 17.2, min: 18 };

function view(over: Partial<NonNullable<AutoView['state']>> = {}, enabled = true): AutoView {
  return {
    sn: 'CUBE001', crop_id: 'mini_rose', crop: null, crop_invalid: null, enabled, available: true, interval_s: 10,
    state: {
      phase: 'night', rules: [], alerts: [], excursions: {}, events: [], paused: null, fails: 0, last_eval: NOW / 1000,
      last_action: null, pump_count: 0, pump_last_at: 0, ...over,
    },
  };
}

test('가열·가습을 보고하지 않는 큐브는 조작을 숨긴다', () => {
  const info = heaterInfo({ ...DEFAULT_ACTUATOR, heaterPower: 50 }, undefined, NOW, temp);
  assert.equal(info.show, false);
  assert.equal(humidInfo(DEFAULT_ACTUATOR, undefined, { value: 60, max: 70 }).show, false);
  assert.equal(heatHumidValue(DEFAULT_ACTUATOR), null);
  assert.deepEqual(heatHumidParts({ ...DEFAULT_ACTUATOR, heaterPower: 50 }), []);
});

test('직접 켠 가열: 몇 분째 · 서버 한도가 없다는 안내', () => {
  const a = { ...DEFAULT_ACTUATOR, heaterSupported: true, heaterPower: 50, heaterOnSince: NOW - 6 * 60_000 };
  const info = heaterInfo(a, undefined, NOW, temp);
  assert.equal(info.show, true);
  assert.equal(info.state, '켜짐 50%');
  assert.deepEqual(info.lines, ['지금 17.2°C · 최저 18°C', '6분째 켜져 있어요']);
  assert.match(info.note ?? '', /온도 상한\(28°C\)이 적용되지 않/);
});

test('장치가 스스로 끈 가열은 30분 동안 이유를 보여 준다', () => {
  const a = { ...DEFAULT_ACTUATOR, heaterSupported: true, heaterPower: 0, heaterSelfOffAt: NOW - 3 * 60_000 };
  assert.match(heaterInfo(a, undefined, NOW, temp).lines.join('|'), /3분 전 장치가 스스로 껐어요/);
  assert.doesNotMatch(heaterInfo({ ...a, heaterSelfOffAt: NOW - 31 * 60_000 }, undefined, NOW, temp).lines.join('|'), /스스로/);
});

test('자동 돌보기의 가열 기억: 쉼 · 시간당 켜진 분 · 판단 문장', () => {
  const a = { ...DEFAULT_ACTUATOR, heaterSupported: true, heaterPower: 0 };
  const v = view({
    rules: ['히터: 장치가 스스로 끔(펌웨어 한도로 보임) — 2분 쉼, 다시 켜라고 보내지 않음', '배기팬: 온도 낮음'],
    heater: { want: false, reported: false, on_at: null, rest_until: NOW / 1000 + 90, hour_on_min: 10, cap: false, limit: '장치가 끔' },
  });
  const info = heaterInfo(a, v, NOW, temp);
  assert.deepEqual(info.lines, [
    '지금 17.2°C · 최저 18°C',
    '쉬는 중이에요 · 2분 뒤 다시 켤 수 있어요',
    '연속 가동 한도(약 10분)로 장치가 스스로 껐어요',
  ]); // 같은 뜻의 규칙 문장('스스로 끔 … 쉼')은 겹쳐 보이지 않는다
  const on = heaterInfo({ ...a, heaterPower: 100 }, view({ heater: { want: true, reported: true, on_at: NOW / 1000 - 240, rest_until: null, hour_on_min: 25.4, cap: false, limit: null } }), NOW, temp);
  assert.deepEqual(on.lines.slice(1), ['4분째 켜져 있어요', '지난 1시간 동안 25분 켜졌어요']);
});

test('자동 돌보기 한 줄: 최근 명령의 판단 문장, Laya 는 개발자 모드에서만', () => {
  const v = view({ last_action: { t: NOW / 1000 - 180, sent: { heater: 100 }, result: 'ok', rules: ['히터: 온도 17.2°C < 최저 18°C → 켬', 'LED: Laya 올림 (확신 0.91)'], source: { heater: 'rules' } } });
  assert.deepEqual(autoLine(v, NOW), { text: '가열: 온도 17.2°C < 최저 18°C → 켬 · 조명: 올림 · 3분 전', at: NOW - 180_000 });
  assert.match(autoLine(v, NOW, true)?.text ?? '', /조명: Laya 올림 \(확신 0.91\)/);
  assert.equal(autoLine(view({}, false), NOW), null);
  assert.equal(autoLine(view(), NOW)?.text, '지켜보는 중 · 최근 1시간 동안 바꾼 것 없음');
  const sentOnly = view({ last_action: { t: NOW / 1000 - 30, sent: { humid: true }, result: 'timeout', rules: [] } });
  assert.equal(autoLine(sentOnly, NOW)?.text, '가습 켬 (장치가 받지 못했어요) · 방금');
});

test('용어: 서버 판단 문장 머리말을 화면 이름으로, 팬 단계는 끔·약·중·강', () => {
  assert.equal(friendlyRule('배기팬: 온도 높음'), '환기팬: 온도 높음');
  assert.equal(friendlyRule('급수: 재급수 대기 중'), '물 주기: 재급수 대기 중');
  assert.equal(friendlyRule('Laya: 데이터 이상(확신 0.83) — 출력 유지'), null);
  assert.equal(fanWord(2), '중');
  assert.equal(fanWord(9), '강');
});

test('요약 조각과 상태 칸 값', () => {
  const a = { ...DEFAULT_ACTUATOR, heaterSupported: true, humidSupported: true, heaterPower: 40, humidOn: true };
  assert.deepEqual(heatHumidParts(a), ['가열 40%', '가습 켜짐']);
  assert.equal(heatHumidValue(a), '40% · 켜짐');
  assert.equal(heatHumidValue({ ...a, heaterPower: 0, humidOn: false }), '끔 · 끔');
});
