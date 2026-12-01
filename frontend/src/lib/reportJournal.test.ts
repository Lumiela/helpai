import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildJournal, metricsFromDraft, metricsOfReport, parseNum, shortSummary } from './reportJournal';
import type { Narrative } from './reportNarrative';

const DRAFT = `## 2. 주요 센서 지표 요약

| 항목 | 센서 최소값 | 센서 최대값 | 센서 평균(대략) | 적정 생육 범위 | 상태 판정 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **온도 (°C)** | 18.80 | 21.79 | 약 19.6 | 22.0 ~ 30.0 | **저온 지속** |
| **습도 (%)** | 37.99 | 44.26 | 약 41.2 | 60.0 ~ 70.0 | **심각한 건조** |
| **토양 수분 (%)** | 86.00 | 87.00 | 약 86.1 | 30.0 ~ 60.0 | **과습 지속** |
| **조도 (lx)** | 6,432 | 6,568 | 약 6,485 | 6,000 ~ 12,000 | **정상 범위** |
`;

const N: Narrative = { headline: '어제 살펴볼 점이 3개 있었어요', summary: '해당 기간 동안 LED 조명은 24시간 켜져 있었습니다. 온도와 습도가 낮았습니다. 흙은 너무 젖어 있었습니다.', good: [], watch: [], todo: [], compare: '', speech: '', source: 'llm' };

test('parseNum: 쉼표 · "약" 을 떼고 숫자', () => {
  assert.equal(parseNum('약 6,485'), 6485);
  assert.equal(parseNum('19.6'), 19.6);
  assert.equal(parseNum('—'), null);
});

test('젯슨 draft 표에서 평균 · 범위 · 상태', () => {
  const m = metricsFromDraft(DRAFT);
  assert.deepEqual(m.temp, { avg: 19.6, range: [22, 30], level: 'low' });
  assert.deepEqual(m.humidity, { avg: 41.2, range: [60, 70], level: 'low' });
  assert.deepEqual(m.soil, { avg: 86.1, range: [30, 60], level: 'high' });
  assert.deepEqual(m.light, { avg: 6485, range: [6000, 12000], level: 'ok' });
});

test('smartcube-report/v1 environment 에서 평균', () => {
  const m = metricsOfReport({ environment: { temperature: { avg: 22.9, in_range_pct: 97 }, humidity: { avg: 60, in_range_pct: 70 }, lux_day: { avg: 8200, in_range_pct: 100 }, soil_moisture: { avg: 50, in_range_pct: 100 } } });
  assert.equal(m.temp.avg, 22.9);
  assert.equal(m.temp.level, 'ok');
  assert.equal(m.humidity.level, 'off');
  assert.equal(m.light.avg, 8200);
});

test('관찰 노트: 날짜는 기간이 끝나기 전날, 질문 3개(빛 · 흙 · 공기)', () => {
  const j = buildJournal({ result: { steps: { draft: DRAFT } }, n: N, plant: '미니 장미', plantSub: 'CUBE001', periodEnd: '2026-11-29T17:00:00Z', period: '' });
  assert.equal(j.monthDay, '11.29');
  assert.equal(j.year, '2026');
  assert.deepEqual(j.questions.map((q) => q.topic), ['light', 'soil', 'air']);
  assert.match(j.questions[0].a, /6,485lx/);
  assert.match(j.questions[1].a, /86\.1%.*높았어요/);
  assert.match(j.questions[2].a, /조금 추웠고 공기가 건조했어요/);
  assert.ok(j.summary.length <= 90);
});

test('요약 줄이기: 문장 단위로 70자 안쪽', () => {
  assert.equal(shortSummary('첫 문장이에요. 둘째 문장이에요.'), '첫 문장이에요. 둘째 문장이에요.');
  const long = shortSummary('가'.repeat(200));
  assert.ok(long.length <= 74 && long.endsWith('…'));
});

test('관찰 노트 제목은 고정: 식물 이름 + 관찰 기록', () => {
  const j = buildJournal({ result: { steps: { draft: DRAFT } }, n: N, plant: '미니 장미', plantSub: '', periodEnd: null, period: '' });
  assert.equal(j.title, '미니 장미 관찰 기록');
  assert.equal(buildJournal({ result: {}, n: N, plant: '', plantSub: '', periodEnd: null, period: '' }).title, '내 식물 관찰 기록');
});
