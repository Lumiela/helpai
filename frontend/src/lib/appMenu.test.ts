import { test } from 'node:test';
import assert from 'node:assert/strict';
import { appMenu } from './appMenu';

test('새 화면 메뉴: 기능 페이지 주소, 개발자용은 개발자 도구가 켜졌을 때만', () => {
  assert.deepEqual(appMenu('jetson-01', false).map((m) => m.to), ['/i/jetson-01/devices', '/i/jetson-01/logs', '/i/jetson-01/presets']);
  assert.deepEqual(appMenu('jetson-01', true).map((m) => m.key), ['devices', 'logs', 'actuators', 'reports', 'notification-lab']);
  assert.deepEqual(appMenu(null, true), []);
});

test('알림 API 테스트는 로컬 개발 서버 + 개발자 도구일 때만', () => {
  assert.ok(!appMenu('jetson-01', true).some((m) => m.key === 'notify-lab')); // 배포
  assert.ok(!appMenu('jetson-01', false, true).some((m) => m.key === 'notify-lab')); // 개발자 도구 꺼짐
  const item = appMenu('jetson-01', true, true).find((m) => m.key === 'notify-lab');
  assert.equal(item?.to, '/i/jetson-01/notify-lab');
  assert.equal(appMenu('jetson-01', true, true).find((m) => m.key === 'notification-lab')?.label, '카메라 점검');
});
