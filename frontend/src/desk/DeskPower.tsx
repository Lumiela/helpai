import React from 'react';
import { Power } from 'lucide-react';
import type { ZoneConfig } from '../types/smartfarm';
import { powerAria, powerWord, usePlugPower } from '../lib/usePlugPower';

// 2026-12-07 사용자: 위쪽 '긴급 정지' 버튼 → 큐브 전원 버튼(지금 보는 큐브의 전원을 켜고 끈다).
// 조작 권한이 없으면 누를 수 없다(긴급 정지 때와 같음). 플러그를 조작할 수 없으면 누를 때 이유를 알려 준다.
export const DeskPowerButton: React.FC<{ zone: ZoneConfig; canControl: boolean }> = ({ zone, canControl }) => {
  const { view, busy, press } = usePlugPower(zone.id, zone.code);
  const word = powerWord(view);
  return (
    <button type="button" className={`dk-power ${view.kind === 'on' ? 'is-on' : ''}`} onClick={press} disabled={!canControl || busy}
      aria-label={powerAria(zone.code, view)} title={canControl ? undefined : '조작 권한이 없어요'}>
      <Power aria-hidden="true" />{word ? <>전원 <b>{word}</b></> : '전원'}
    </button>
  );
};
