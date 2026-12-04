import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { CellHoles } from './backend';
import { calibRows, calibWhen, changedCams, movedCount, plantsChanged, realSquareMm, toCalibSample } from './cells';

const h = (dx = 0): CellHoles => ({ R1C1: [0.1 + dx, 0.2], R1C2: [0.3, 0.2] });

test('옮긴 카메라 · 칸 수', () => {
  const saved = { CL: h(), CR: h() };
  assert.deepEqual(changedCams(saved, { CL: h(), CR: h() }), []);
  assert.deepEqual(changedCams(saved, { CL: h(0.01), CR: h() }), ['CL']);
  assert.equal(movedCount(saved, { CL: h(0.01), CR: h(0.02) }), 1); // 같은 칸(R1C1)은 한 번
  assert.equal(movedCount(saved, { CL: h(0.000001), CR: h() }), 0); // 저장 반올림(소수 5자리) 안의 차이는 그대로로
});

test('식물 표 바뀐 칸', () => {
  assert.equal(plantsChanged([['X', 'O'], ['O', 'X']], [['O', 'O'], ['O', 'O']]), 2);
});

test('보정 이력 · 계산 결과 카드', () => {
  const rows = calibRows([{ id: '20261130T130852_A', source: 'A', baseline_mm: 36.5, rect_dy_median_px: 0.073, note: '체커보드 재보정',
    created: null, pairs_used: 21, method: null, current: true, created_by: null }]);
  assert.deepEqual(rows[0], { id: '20261130T130852_A', source: 'A', baseline: 36.5, dy: 0.073, note: '체커보드 재보정' });
  assert.equal(calibWhen('20261130T130852_A'), '11월 30일 13:08');
  const s = toCalibSample({ ok: true, reason: '성공', id: '20261203T101501_A', seconds: 74.2, floor_cm: 58,
    summary: { baseline_mm: 36.5, rect_dy_median_px: 0.07, pairs_used: 21, fx_left: 604.1 },
    info: { baseline_photo_mm: 35 }, dist: [['01', 41.2], ['02', 58]] }, 'blob:x');
  assert.equal(s.row.baseline, 36.5);
  assert.equal(s.photoBaseline, 35);
  assert.deepEqual(s.boards, [41.2, 58]);
  assert.ok(Math.abs((realSquareMm(s, 24.2) ?? 0) - 25.237) < 0.01);
  const plain = toCalibSample({ ok: true, reason: '성공', id: 'x', summary: { baseline_mm: 36.5 } }, '');
  assert.equal(plain.photoBaseline, 36.5); // 줄자 맞춤이 아니면 사진 간격 = 결과 간격
});
