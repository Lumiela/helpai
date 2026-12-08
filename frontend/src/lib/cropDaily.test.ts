import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cropRows, cropSentence, latestRun, runTimeLabel, type CropDailyRun } from './cropDaily';

// 2026-12-07 21:00 네이버 CUBE001 실제 결과(api GET …/lab/daily) 일부
const cell = (c: string, status: string, stage: string, anomaly: number, diseases: Record<string, number> = {}) => ({
  cell: c, present: true, status, status_label: { ok: '정상', warning: '주의', critical: '위험' }[status] ?? null, stage,
  leaves: { FRESH: 40, ANOMALY: anomaly, UNKNOWN: 0 }, diseases,
});
const RUN: CropDailyRun = {
  at: '2026-12-07T21:00:21.884952+09:00', status: 'warning', status_label: '주의',
  cells: [
    cell('R2C2', 'warning', '1단계 (닫힌 봉오리)', 2, { 흑점병: 2 }),
    cell('R1C1', 'warning', '4단계 (만개)', 1, { 흑점병: 1 }),
    { cell: 'R1C3', present: false, status: 'empty', status_label: '빈 칸', stage: null, leaves: {} },
    cell('R1C2', 'warning', '1단계 (닫힌 봉오리)', 0),
    cell('R3C4', 'ok', '4단계 (만개)', 0),
    cell('R2C3', 'warning', '봉오리 없음', 2, { 흑점병: 2 }),
    cell('R1C4', 'warning', '3단계 (반쯤 핌)', 1, { 흑점병: 1 }),
  ],
};

test('칸별 표: 식물 있는 칸만 R행C열 순서, 이상 잎은 병해 이름 · 잎 수', () => {
  const rows = cropRows(RUN);
  assert.deepEqual(rows.map((r) => r.cell), ['R1C1', 'R1C2', 'R1C4', 'R2C2', 'R2C3', 'R3C4']);
  assert.deepEqual(rows[0], { cell: 'R1C1', stage: '4단계 (만개)', anomaly: '흑점병 1', status: '주의', warn: true });
  assert.equal(rows[1].anomaly, '—');
  assert.equal(rows[5].warn, false);
  const many = cropRows({ ...RUN, cells: [cell('R2C3', 'critical', '봉오리 없음', 5, { 흑점병: 1, 노균병: 4 })] });
  assert.equal(many[0].anomaly, '노균병 4 · 흑점병 1');
  assert.equal(many[0].status, '위험');
});

test('요약 문장: 칸 이름 없이 설명만', () => {
  const s = cropSentence(RUN);
  assert.equal(s, '12/7 21시 사진 분석에서 6칸 중 5칸이 주의였고, 흑점병 의심 잎이 6장 나왔어요.');
  assert.doesNotMatch(s, /R\d+C\d+/);
});

test('요약 문장: 병해 여러 개 · 위험 칸 · 모두 정상 · 빈 회차', () => {
  const two = { ...RUN, cells: [cell('R1C1', 'critical', '봉오리 없음', 4, { 노균병: 4 }), cell('R1C2', 'warning', '4단계 (만개)', 1, { '해충 피해': 1 }), cell('R1C4', 'ok', '봉오리 없음', 0)] };
  assert.equal(cropSentence(two), '12/7 21시 사진 분석에서 3칸 중 1칸이 위험, 1칸이 주의였고, 노균병 의심 잎 4장, 해충 피해 의심 잎 1장이 나왔어요.');
  const ok = { ...RUN, cells: [cell('R1C1', 'ok', '봉오리 없음', 0), cell('R1C2', 'ok', '4단계 (만개)', 0)] };
  assert.equal(cropSentence(ok), '12/7 21시 사진 분석에서 2칸 모두 정상이었어요.');
  const warnOnly = { ...RUN, cells: [cell('R1C1', 'warning', '봉오리 없음', 0), cell('R1C2', 'ok', '4단계 (만개)', 0)] };
  assert.equal(cropSentence(warnOnly), '12/7 21시 사진 분석에서 2칸 중 1칸이 주의였어요.');
  assert.equal(cropSentence({ ...RUN, cells: [] }), '');
});

test('가장 나중 회차 · 시각 표시', () => {
  const a = { ...RUN, at: '2026-12-06T21:00:00+09:00' };
  assert.equal(latestRun([RUN, a]), RUN);
  assert.equal(latestRun([]), null);
  assert.equal(runTimeLabel(RUN.at), '12/7 21:00');
});
