// 큐브 전원 버튼 상태 · 동작 (2026-12-07, 사용자: "긴급 정지 버튼을 전원 버튼으로" · "큐브의 전원을 켜고 끌 수 있게" ·
//   확인 창은 "끌 때만 묻기" · 조작할 수 없을 때도 버튼은 "그대로"(누르면 이유를 알려 준다)).
// 웹 위쪽 · 모바일 위쪽 · 모바일 조작 탭 · 모바일 메뉴가 같은 큐브를 보면 상태는 한 번만 묻는다(큐브별 공용 저장소).
import { useCallback, useSyncExternalStore } from 'react';
import { EdgeNotice } from './agToolkit';
import { getPlug, PlugApiError, setPlugPower, type PlugStatus } from './plugApi';

const EVERY_MS = 10_000;

export type PlugView =
  | { kind: 'loading' }
  | { kind: 'on' | 'off'; estop: boolean }
  | { kind: 'na'; why: string }; // 조작할 수 없음 — 누르면 이 이유를 알려 준다

interface Entry { view: PlugView; busy: boolean; subs: Set<() => void>; timer: number | null; snap: { view: PlugView; busy: boolean } }
const store = new Map<string, Entry>();

const entryOf = (sn: string): Entry => {
  let e = store.get(sn);
  if (!e) {
    const view: PlugView = { kind: 'loading' };
    e = { view, busy: false, subs: new Set(), timer: null, snap: { view, busy: false } };
    store.set(sn, e);
  }
  return e;
};
const emit = (e: Entry) => { e.snap = { view: e.view, busy: e.busy }; e.subs.forEach((f) => f()); };

function viewOf(st: PlugStatus): PlugView {
  if (st.reachable !== true) return { kind: 'na', why: '전원 플러그에 닿지 않아요. 전원은 그대로예요.' };
  if (st.output === true) return { kind: 'on', estop: Boolean(st.estop) };
  if (st.output === false) return { kind: 'off', estop: Boolean(st.estop) };
  return { kind: 'na', why: '전원 상태를 알 수 없어요.' };
}

function whyOf(err: unknown): string {
  if (err instanceof PlugApiError) {
    if (!err.fromAgent) return err.status === 0 ? err.message : '이 서버에서는 큐브 전원을 조작할 수 없어요.';
    if (err.status === 404) return '이 큐브에는 전원 플러그가 등록돼 있지 않아요.';
  }
  return err instanceof Error ? err.message : String(err);
}

async function refresh(sn: string) {
  const e = entryOf(sn);
  try {
    e.view = viewOf(await getPlug(sn));
  } catch (err) {
    e.view = { kind: 'na', why: whyOf(err) };
  }
  emit(e);
}

function subscribe(sn: string, f: () => void) {
  const e = entryOf(sn);
  e.subs.add(f);
  if (e.timer === null) {
    void refresh(sn);
    e.timer = window.setInterval(() => void refresh(sn), EVERY_MS);
  }
  return () => {
    e.subs.delete(f);
    if (e.subs.size === 0 && e.timer !== null) { window.clearInterval(e.timer); e.timer = null; }
  };
}

async function send(sn: string, on: boolean) {
  const e = entryOf(sn);
  e.busy = true;
  emit(e);
  try {
    const r = await setPlugPower(sn, on);
    if (!r.ok) EdgeNotice.info('큐브 전원', '명령은 갔지만 전원 상태가 바뀌지 않았어요.');
  } catch (err) {
    EdgeNotice.info('큐브 전원', whyOf(err));
  } finally {
    e.busy = false;
    await refresh(sn);
  }
}

const IDLE = { view: { kind: 'loading' } as PlugView, busy: false };

/** demo: ?demo 체험 모드 — 실제 큐브에는 아무 명령도 보내지 않는다 */
export function usePlugPower(sn: string | null, code: string, demo = false) {
  const sub = useCallback((f: () => void) => (sn && !demo ? subscribe(sn, f) : () => undefined), [sn, demo]);
  const snap = useSyncExternalStore(sub, () => (sn && !demo ? entryOf(sn).snap : IDLE));
  const view: PlugView = demo ? { kind: 'na', why: '체험 모드라 실제 큐브 전원은 바꾸지 않아요.' } : snap.view;
  const press = () => {
    if (!sn || snap.busy) return;
    if (view.kind === 'loading') { EdgeNotice.info('큐브 전원', '전원 상태를 확인하는 중이에요. 잠시 뒤 다시 눌러 주세요.'); return; }
    if (view.kind === 'na') { EdgeNotice.info('큐브 전원', view.why); return; }
    if (view.kind === 'on') {
      EdgeNotice.dangerAlert('큐브 전원 끄기', `${code} 큐브 전원을 끌까요? 센서 · 펌프 · 팬 · 조명이 모두 꺼지고, 다시 켤 때까지 꺼진 채로 있어요.`,
        () => void send(sn, false), '전원 끄기');
      return;
    }
    if (view.estop) { EdgeNotice.info('큐브 전원', '긴급 정지 중이라 여기서는 켤 수 없어요. 현장에서 해제해야 해요.'); return; }
    void send(sn, true);
  };
  return { view, busy: snap.busy, press };
}

/** 버튼 글자: 상태(작은 버튼) · 할 일(넓은 버튼) */
export const powerWord = (v: PlugView) => (v.kind === 'on' ? '켜짐' : v.kind === 'off' ? '꺼짐' : null);
export const powerAction = (v: PlugView) => (v.kind === 'on' ? '큐브 전원 끄기' : v.kind === 'off' ? '큐브 전원 켜기' : '큐브 전원');
export const powerAria = (code: string, v: PlugView) =>
  `${code} 큐브 전원 ${powerWord(v) ?? '상태 모름'}${v.kind === 'on' ? ' · 누르면 끄기' : v.kind === 'off' ? ' · 누르면 켜기' : ''}`;
