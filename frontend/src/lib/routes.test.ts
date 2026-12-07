import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parseInstanceRoute, pathForCube, pathForTab } from './routes';

test('인스턴스 안 주소 → 탭', () => {
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/'), { iid: 'jetson-01', tab: 'overview', sn: null, known: true });
  assert.deepEqual(parseInstanceRoute('/i/jetson-01'), { iid: 'jetson-01', tab: 'overview', sn: null, known: true });
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/cubes/CUBE001'), { iid: 'jetson-01', tab: 'zone-detail', sn: 'CUBE001', known: true, view: 'status' });
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/cubes/CUBE001/'), { iid: 'jetson-01', tab: 'zone-detail', sn: 'CUBE001', known: true, view: 'status' });
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/presets'), { iid: 'jetson-01', tab: 'actuators', sn: null, known: true });
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/devices'), { iid: 'jetson-01', tab: 'devices', sn: null, known: true });
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/logs'), { iid: 'jetson-01', tab: 'logs', sn: null, known: true });
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/lab'), { iid: 'jetson-01', tab: 'notification-lab', sn: null, known: true });
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/notify-lab'), { iid: 'jetson-01', tab: 'notify-lab', sn: null, known: true });
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/reports'), { iid: 'jetson-01', tab: 'reports', sn: null, known: true });
});

test('모르는 조각·인스턴스 밖은 Home 취급(known=false)', () => {
  assert.equal(parseInstanceRoute('/i/jetson-01/nope').known, false);
  assert.equal(parseInstanceRoute('/i/jetson-01/cubes').known, false);
  assert.equal(parseInstanceRoute('/i/jetson-01/logs/extra').known, false);
  assert.equal(parseInstanceRoute('/login').iid, null);
});

test('탭 → 주소', () => {
  assert.equal(pathForTab('jetson-01', 'overview'), '/i/jetson-01/');
  assert.equal(pathForTab('jetson-01', 'zone-detail', 'CUBE001'), '/i/jetson-01/cubes/CUBE001');
  assert.equal(pathForTab('jetson-01', 'zone-detail', null), '/i/jetson-01/');
  assert.equal(pathForTab('jetson-01', 'actuators'), '/i/jetson-01/presets');
  assert.equal(pathForTab('jetson-01', 'notification-lab'), '/i/jetson-01/lab');
  assert.equal(pathForTab('jetson-01', 'notify-lab'), '/i/jetson-01/notify-lab');
  assert.equal(pathForTab('jetson-01', 'camera'), '/i/jetson-01/camera');
  assert.equal(pathForTab('jetson-01', 'growth'), '/i/jetson-01/report');
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/report'), { iid: 'jetson-01', tab: 'growth', sn: null, known: true });
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/camera'), { iid: 'jetson-01', tab: 'camera', sn: null, known: true });
  assert.equal(pathForTab('jetson-01', 'reports'), '/i/jetson-01/reports');
  // 왕복
  for (const p of ['/i/jetson-01/', '/i/jetson-01/cubes/CUBE001', '/i/jetson-01/presets', '/i/jetson-01/logs']) {
    const r = parseInstanceRoute(p);
    assert.equal(pathForTab(r.iid!, r.tab, r.sn), p);
  }
});

test('엣지 서버 주소 (2026-12-02)', () => {
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/edge'), { iid: 'jetson-01', tab: 'edge', sn: null, known: true });
  assert.equal(pathForTab('jetson-01', 'edge'), '/i/jetson-01/edge');
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/auto-log'), { iid: 'jetson-01', tab: 'auto-log', sn: null, known: true }); // 2026-12-07
  assert.equal(pathForTab('jetson-01', 'auto-log'), '/i/jetson-01/auto-log');
});

test('큐브 화면 종류 주소 (2026-12-07: 기록 · 조작 페이지)', () => {
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/cubes/CUBE001/records'), { iid: 'jetson-01', tab: 'zone-detail', sn: 'CUBE001', known: true, view: 'records' });
  assert.deepEqual(parseInstanceRoute('/i/jetson-01/cubes/CUBE001/control/'), { iid: 'jetson-01', tab: 'zone-detail', sn: 'CUBE001', known: true, view: 'control' });
  // 모르는 조각 · 'status' 를 끝에 붙인 주소 · 너무 긴 주소는 Home 취급
  for (const bad of ['/i/jetson-01/cubes/CUBE001/zzz', '/i/jetson-01/cubes/CUBE001/status', '/i/jetson-01/cubes/CUBE001/control/x']) {
    const r = parseInstanceRoute(bad);
    assert.equal(r.known, false, bad);
    assert.equal(r.sn, null, bad);
  }
  assert.equal(pathForCube('jetson-01', 'CUBE001'), '/i/jetson-01/cubes/CUBE001');
  assert.equal(pathForCube('jetson-01', 'CUBE001', 'control'), '/i/jetson-01/cubes/CUBE001/control');
  assert.equal(pathForCube('jetson-01', 'CUBE 1', 'records'), '/i/jetson-01/cubes/CUBE%201/records');
  assert.equal(pathForTab('jetson-01', 'zone-detail', 'CUBE001', 'records'), '/i/jetson-01/cubes/CUBE001/records');
  for (const p of ['/i/jetson-01/cubes/CUBE001/records', '/i/jetson-01/cubes/CUBE001/control']) {
    const r = parseInstanceRoute(p);
    assert.equal(pathForTab(r.iid!, r.tab, r.sn, r.view), p);
  }
});
