// 화면별 주소 (2026-09-29 오후, 사용자 결정: 탭마다 주소를 나눈다. 새로 고침·뒤로 가기·링크 공유가 되게).
//
//   /i/<iid>/                Home (overview)
//   /i/<iid>/cubes/<sn>      큐브 상세 (zone-detail) — 상태
//   /i/<iid>/cubes/<sn>/records  기록, …/control  조작 (2026-12-07: 조작 서랍을 페이지로 · 새로 고침·뒤로 가기)
//   /i/<iid>/presets         프리셋 (actuators)
//   /i/<iid>/devices         장치 연결
//   /i/<iid>/logs            알림 이력 (+ 서버 상태·조작 기록)
//   /i/<iid>/reports         AI 리포트 (2026-10-06: 리포트 간격 설정·회차 목록·재요청)
//   /i/<iid>/camera          카메라 (2026-11-30 일반 사용자용: 최근 사진 · 지금 찍기)
//   /i/<iid>/lab             카메라 점검 (개발자 도구가 켜졌을 때만, 2026-11-30 이름 바꿈)
//   /i/<iid>/notify-lab      알림 API 테스트 (2026-11-30 따로 뺌. 개발자 도구가 켜졌을 때만)
//   /i/<iid>/edge            젯슨 엣지 서버 (2026-12-02, 개발자 도구가 켜졌을 때만)
//   /i/<iid>/auto-log        자동 돌보기 기록 (2026-12-07, 개발자 도구가 켜졌을 때만)
//
// 탭 ID(코드 내부 이름)는 그대로 두고 주소 조각만 읽기 쉬운 영어로 한다. 순수 함수만 두어 node:test 로 검사한다.

import { instanceFromPath, instanceHome } from './instancePath';

export type TabId = 'overview' | 'zone-detail' | 'actuators' | 'devices' | 'logs' | 'reports' | 'notification-lab' | 'notify-lab' | 'camera' | 'growth' | 'edge' | 'cells' | 'auto-log';

const TAB_SEGMENT: Record<Exclude<TabId, 'overview' | 'zone-detail'>, string> = {
  actuators: 'presets',
  devices: 'devices',
  logs: 'logs',
  reports: 'reports',
  'notification-lab': 'lab',
  'notify-lab': 'notify-lab',
  camera: 'camera',
  growth: 'report', // 2026-12-01 생육 리포트 페이지
  edge: 'edge', // 2026-12-02 젯슨 엣지 서버(개발자 도구가 켜졌을 때만)
  cells: 'cells', // 2026-12-02 칸 판별기 · 높이 모듈 설정(개발자)
  'auto-log': 'auto-log', // 2026-12-07 자동 돌보기 기록(개발자)
};

const SEGMENT_TAB: Record<string, TabId> = Object.fromEntries(
  Object.entries(TAB_SEGMENT).map(([tab, seg]) => [seg, tab as TabId]),
);

// 큐브 화면 종류(2026-12-07). 웹은 상태·기록·조작 세 화면, 모바일은 같은 이름의 탭
export type CubeView = 'status' | 'records' | 'control';
const CUBE_VIEWS: readonly CubeView[] = ['status', 'records', 'control'];

export interface InstanceRoute {
  iid: string | null;
  tab: TabId;
  sn: string | null; // zone-detail 일 때 큐브 일련번호
  known: boolean; // 알 수 없는 조각이면 false (Home 으로 취급)
  view?: CubeView; // zone-detail 일 때만
}

export function parseInstanceRoute(pathname: string): InstanceRoute {
  const iid = instanceFromPath(pathname);
  if (!iid) return { iid: null, tab: 'overview', sn: null, known: false };
  const rest = pathname.slice(instanceHome(iid).length).replace(/\/+$/, '');
  if (rest === '') return { iid, tab: 'overview', sn: null, known: true };
  const parts = rest.split('/').map((p) => decodeURIComponent(p));
  if (parts[0] === 'cubes') {
    const sub = parts[2] as CubeView | undefined;
    const ok = Boolean(parts[1]) && (parts.length === 2 || (parts.length === 3 && sub !== 'status' && CUBE_VIEWS.includes(sub as CubeView)));
    if (!ok) return { iid, tab: 'zone-detail', sn: null, known: false };
    return { iid, tab: 'zone-detail', sn: parts[1], known: true, view: parts.length === 3 ? sub! : 'status' };
  }
  const tab = parts.length === 1 ? SEGMENT_TAB[parts[0]] : undefined;
  if (tab) return { iid, tab, sn: null, known: true };
  return { iid, tab: 'overview', sn: null, known: false };
}

export function pathForTab(iid: string, tab: TabId, sn?: string | null, view: CubeView = 'status'): string {
  const home = instanceHome(iid);
  if (tab === 'overview') return home;
  if (tab === 'zone-detail') return sn ? pathForCube(iid, sn, view) : home;
  return `${home}${TAB_SEGMENT[tab]}`;
}

// 큐브 화면 주소. 상태는 끝 조각 없이(예전 주소 그대로)
export function pathForCube(iid: string, sn: string, view: CubeView = 'status'): string {
  const base = `${instanceHome(iid)}cubes/${encodeURIComponent(sn)}`;
  return view === 'status' ? base : `${base}/${view}`;
}
