import { test } from 'node:test';
import assert from 'node:assert/strict';
import { pageAt, pageCount } from '../desk/Pager';

// 가로 쪽 넘김(2026-12-08) — 다단 폭으로 쪽 수 · 지금 쪽 계산
test('쪽 수 = (전체 폭 + 간격) / (쪽 폭 + 간격), 최소 1', () => {
  assert.equal(pageCount(1136, 1136), 1);
  assert.equal(pageCount(2312, 1136), 2); // 1136 + 40 + 1136
  assert.equal(pageCount(3488, 1136), 3);
  assert.equal(pageCount(0, 0), 1);
  assert.equal(pageCount(2313, 1136), 2); // 반올림
});

test('가로 위치 → 쪽 번호(범위 안으로)', () => {
  assert.equal(pageAt(0, 816, 2), 0);
  assert.equal(pageAt(856, 816, 2), 1);
  assert.equal(pageAt(5000, 816, 2), 1);
  assert.equal(pageAt(-10, 816, 2), 0);
  assert.equal(pageAt(400, 0, 3), 0);
});
