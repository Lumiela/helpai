import { test } from 'node:test';
import assert from 'node:assert/strict';
import { narrativeOf, parseNarrative, reportStats, ruleNarrative, toSpeech } from './reportNarrative';

const LLM = {
  headline: '어제는 오후에 조금 덥고, 흙이 빨리 말랐어요',
  summary: '오후 2~5시에 31.9°C까지 올라갔어요. 흙은 22%까지 말랐어요.',
  good: ['조명이 16시간 켜졌어요', '봉오리가 잘 자라요', '세 번째는 잘림'],
  watch: [{ text: '오후에 더웠어요', evidence: '범위 안 시간 62%' }, '문자열로 온 살펴볼 점'],
  todo: ['오후에 환기를 강으로 켜 주세요'],
  compare: '그제보다 더웠어요',
};

test('LLM narrative 를 그대로 쓰고 개수를 자른다', () => {
  const n = parseNarrative(LLM);
  assert.ok(n);
  assert.equal(n.source, 'llm');
  assert.equal(n.good.length, 2);
  assert.deepEqual(n.watch[1], { text: '문자열로 온 살펴볼 점', evidence: '' });
  assert.equal(n.todo.length, 1);
});

test('speech 가 없으면 제목 · 요약을 듣기용으로 바꾼다', () => {
  const n = parseNarrative(LLM);
  assert.ok(n);
  assert.match(n.speech, /31\.9도/);
  assert.match(n.speech, /22퍼센트/);
  assert.match(n.speech, /2에서 5시/);
  assert.doesNotMatch(n.speech, /°C|%/);
});

test('제목이나 요약이 비면 LLM 답을 쓰지 않는다', () => {
  assert.equal(parseNarrative({ ...LLM, headline: '  ' }), null);
  assert.equal(parseNarrative('글자만'), null);
  assert.equal(parseNarrative(null), null);
});

test('narrative 가 없으면 findings · recommendations 로 규칙 문장', () => {
  const r = { findings: ['온도가 전체의 38% 구간에서 허용 범위를 벗어남'], recommendations: ['오후에 순환팬 2단 이상'] };
  const n = narrativeOf(r);
  assert.ok(n);
  assert.equal(n.source, 'rule');
  assert.equal(n.headline, '어제 살펴볼 점이 1개 있었어요');
  assert.equal(n.todo[0], '오후에 순환팬 2단 이상');
});

test('모두 범위 안이면 좋은 쪽 제목', () => {
  const n = ruleNarrative({ findings: ['모든 항목이 작물 허용 범위 안에 있었음'], recommendations: [] });
  assert.ok(n);
  assert.equal(n.headline, '어제는 모든 항목이 알맞았어요');
  assert.equal(n.watch.length, 0);
});

test('형식이 틀린 narrative 는 규칙 문장으로 넘어간다', () => {
  const n = narrativeOf({ narrative: { headline: '제목만' }, findings: ['모든 항목이 작물 허용 범위 안에 있었음'] });
  assert.ok(n);
  assert.equal(n.source, 'rule');
});

test('아무 정보도 없으면 null', () => {
  assert.equal(narrativeOf({}), null);
});

test('숫자 4칸은 environment · control 에서 그대로', () => {
  const s = reportStats({ environment: { temperature: { in_range_pct: 62 }, soil_moisture: { in_range_pct: 71 } }, control: { led_on_hours: 16, pump_runs: 2 } });
  assert.deepEqual(s, { tempInRange: 62, soilInRange: 71, ledHours: 16, pumpRuns: 2 });
  assert.deepEqual(reportStats(null), { tempInRange: null, soilInRange: null, ledHours: null, pumpRuns: null });
});

test('toSpeech 는 기호를 말로 바꾼다', () => {
  assert.equal(toSpeech('온도 · 습도 (31.9°C · 62%)'), '온도, 습도 31.9도, 62퍼센트');
});
