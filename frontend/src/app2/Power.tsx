import React from 'react';
import { Power } from 'lucide-react';
import type { ZoneConfig } from '../types/smartfarm';
import { powerAction, powerAria, powerWord, usePlugPower } from '../lib/usePlugPower';
import { IconCircle } from './shared';

// 2026-12-07 사용자: 모바일의 '긴급 정지' 세 곳(위쪽 작은 버튼 · 조작 탭 아래 넓은 버튼 · 메뉴 항목) → 큐브 전원 버튼.
// 연 큐브(없으면 첫 큐브)의 전원을 켜고 끈다. 끌 때만 확인 창. 조작할 수 없으면 누를 때 이유를 알려 준다.
// demo(?demo 체험 모드)는 실제 큐브에 아무 명령도 보내지 않는다.
interface P { zone: ZoneConfig; canControl: boolean; demo?: boolean }

export const PowerSmall: React.FC<P> = ({ zone, canControl, demo }) => {
  const { view, busy, press } = usePlugPower(zone.id, zone.code, demo);
  const word = powerWord(view);
  return (
    <button type="button" className={`a2-power-sm ${view.kind === 'on' ? 'is-on' : ''}`} onClick={press} disabled={!canControl || busy} aria-label={powerAria(zone.code, view)}>
      <Power aria-hidden="true" strokeWidth={2} />{word ? `전원 ${word}` : '전원'}
    </button>
  );
};

export const PowerWide: React.FC<P> = ({ zone, canControl, demo }) => {
  const { view, busy, press } = usePlugPower(zone.id, zone.code, demo);
  return (
    <button type="button" className={`a2-power-wide ${view.kind === 'off' ? 'is-off' : ''}`} onClick={press} disabled={!canControl || busy} aria-label={powerAria(zone.code, view)}>
      <Power aria-hidden="true" strokeWidth={1.8} />{powerAction(view)}
    </button>
  );
};

export const PowerMenuItem: React.FC<P & { onDone: () => void }> = ({ zone, canControl, demo, onDone }) => {
  const { view, busy, press } = usePlugPower(zone.id, zone.code, demo);
  const sub = view.kind === 'on' ? `${zone.code} · 지금 켜져 있어요 · 누르면 꺼요`
    : view.kind === 'off' ? `${zone.code} · 지금 꺼져 있어요 · 누르면 켜요`
      : view.kind === 'na' ? `${zone.code} · ${view.why}` : `${zone.code} · 상태를 확인하는 중이에요`;
  return (
    <button type="button" className="a2-menu-item" onClick={() => { onDone(); press(); }} disabled={!canControl || busy} aria-label={powerAria(zone.code, view)}>
      <IconCircle icon={Power} tone={view.kind === 'on' ? 'lime' : 'soft'} size="sm" />큐브 전원<small>{sub}</small>
    </button>
  );
};
