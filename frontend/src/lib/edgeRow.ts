// 장치 연결 페이지의 '엣지 서버(젯슨)' 줄 (2026-12-02 사용자 결정: 장치 표의 한 줄로, 항상 보이게, 모드 켜기·끄기는 개발자 도구가 켜졌을 때 소유자만).
// 서버(api 0.9.16 GET /i/<iid>/edge)가 젯슨 에이전트에 물은 상태를 표 칸으로 바꾼다. 순수 함수만 두어 node:test 로 검사한다.
import type { EdgeStatus } from './backend';
import { relativeTime } from './deviceMap';

export interface EdgeRow {
  name: string;
  id: string;
  type: string;
  ip: string;
  mac: string;
  firmware: string;
  signal: string;
  chipTemp: string;
  lastPing: string;
  badge: { text: string; cls: string };
}

export const EDGE_PHASE: Record<string, { text: string; cls: string; long: string }> = {
  off: { text: '모드 꺼짐', cls: 'badge-warn', long: '엣지 서버 모드가 꺼져 있습니다' },
  nowifi: { text: '와이파이 값 없음', cls: 'badge-warn', long: '설정 보드에서 현장 와이파이 값을 기다리는 중' },
  watch: { text: '지켜보는 중', cls: 'badge-ok', long: '현장 와이파이를 지켜보는 중' },
  relay: { text: 'AP 열림', cls: 'badge-info', long: '젯슨 AP 열림 · 네이버로 이어 주는 중' },
  takeover: { text: '이어받는 중', cls: 'badge-danger', long: '인터넷이 끊겨 젯슨이 이어받는 중' },
};

/** 표 칸. st 가 없고 failed 면 '응답 없음', 아직 안 불러왔으면 null. */
export function edgeRow(st: EdgeStatus | null, failed: boolean, fetchedAt: number | null, now: number): EdgeRow | null {
  if (!st) {
    if (!failed) return null;
    return {
      name: '엣지 서버', id: '—', type: '엣지 서버', ip: '—', mac: '—', firmware: '—', signal: '—', chipTemp: '—',
      lastPing: relativeTime(fetchedAt ?? undefined, now), badge: { text: '응답 없음', cls: 'badge-danger' },
    };
  }
  const ph = EDGE_PHASE[st.phase] ?? { text: st.phase, cls: 'badge-info', long: st.phase };
  return {
    name: '엣지 서버',
    id: st.host || 'jetson',
    type: '엣지 서버',
    ip: st.lan_ip || '—',
    mac: st.mac || '—',
    firmware: st.version || '—',
    signal: '—',
    chipTemp: typeof st.temp_c === 'number' ? `${st.temp_c.toFixed(1)} °C` : '—',
    lastPing: relativeTime(typeof st.now === 'number' ? st.now * 1000 : fetchedAt ?? undefined, now),
    badge: { text: ph.text, cls: ph.cls },
  };
}

export function edgeWhen(t: number | null | undefined): string {
  if (!t) return '—';
  return new Date(t * 1000).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}
