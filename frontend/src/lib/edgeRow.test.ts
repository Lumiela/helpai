import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { EdgeStatus } from './backend';
import { edgeRow } from './edgeRow';

const base: EdgeStatus = {
  mode: true, phase: 'watch', since: null, wifi: { ssid: 'site', cube: 'CUBE001', at: 1 }, ap_active: false, stack_running: false,
  last_sync: null, last_sync_error: null, pending_upload: null, last_upload: null, last_upload_error: null, events: [],
  host: 'helphyai-jetson', lan_ip: '10.10.10.55', mac: '48:b0:2d:00:00:01', version: 'edge-agent-1.0', temp_c: 41.25, now: 1000,
};

test('엣지 서버 줄: 젯슨 상태 → 표 칸 (2026-12-02)', () => {
  const r = edgeRow(base, false, 1000_000, 1003_000);
  assert.equal(r?.name, '엣지 서버');
  assert.equal(r?.id, 'helphyai-jetson');
  assert.equal(r?.ip, '10.10.10.55');
  assert.equal(r?.chipTemp, '41.3 °C');
  assert.equal(r?.lastPing, '3초 전');
  assert.deepEqual(r?.badge, { text: '지켜보는 중', cls: 'badge-ok' });
  assert.equal(edgeRow({ ...base, phase: 'takeover' }, false, null, 1000_000)?.badge.text, '이어받는 중');
  assert.equal(edgeRow({ ...base, mode: false, phase: 'off' }, false, null, 1000_000)?.badge.text, '모드 꺼짐');
});

test('엣지 서버 줄: 아직 안 불러왔으면 없음, 실패하면 응답 없음', () => {
  assert.equal(edgeRow(null, false, null, 0), null);
  assert.equal(edgeRow(null, true, null, 0)?.badge.text, '응답 없음');
});
