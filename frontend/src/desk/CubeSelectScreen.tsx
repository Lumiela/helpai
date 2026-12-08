import React from 'react';
import { ChevronRight, LogOut, Sprout, WifiOff } from 'lucide-react';
import type { ZoneConfig } from '../types/smartfarm';
import { Pager } from './Pager';
import { fmt } from '../lib/deviceMap';
import './desk.css';

// 2026-12-02 사용자 결정: 웹도 로그인 뒤 처음 들어오면 모바일 앱처럼 큐브 그림 카드에서 큐브를 고른다.
// 고른 뒤 대시보드에서는 위쪽 드롭다운으로만 바꾼다. 2026-12-03 사용자: 큐브가 한 대여도 이 화면을 먼저 보여 준다.
const CUBE_IMG = '/smart-cube-v3.webp';

export const CubeSelectScreen: React.FC<{
  zones: ZoneConfig[];
  userEmail: string | null;
  canSignOut: boolean;
  onSignOut: () => void;
  onPick: (id: string) => void;
}> = ({ zones, userEmail, canSignOut, onSignOut, onPick }) => {
  const name = userEmail ? userEmail.split('@')[0] : null;
  return (
    <div className="dk-root">
      <div className="dk-panel cs">
        <header className="cs-top">
          <span className="dk-logo" aria-label="스마트큐브"><Sprout aria-hidden="true" /></span>
          <div className="cs-hello">
            <h1>안녕하세요{name ? `, ${name}님` : ''}</h1>
            <p>어떤 큐브를 볼까요? 큐브 {zones.length}대가 연결돼 있어요.</p>
          </div>
          {canSignOut && <button type="button" className="cs-out" onClick={onSignOut}><LogOut aria-hidden="true" />로그아웃</button>}
        </header>
        {/* 2026-12-08 큐브가 많으면 세로 스크롤 대신 가로 쪽 넘김(768px 이상) */}
        <Pager className="cs-pager" keys label="큐브 목록">
        <ul className="cs-grid" aria-label="내 큐브">
          {zones.map((z) => {
            const plant = z.cropId ? z.crop : '내 식물';
            const s = z.sensors;
            return (
              <li key={z.id}>
                <button type="button" className={`cs-card ${z.live ? '' : 'is-off'}`} onClick={() => onPick(z.id)} aria-label={`${plant} ${z.code} 보기`}>
                  <img src={CUBE_IMG} alt="" aria-hidden="true" />
                  <div className="cs-info">
                    <b>{plant}</b>
                    <small>{z.code} · {z.live ? '연결됨' : <><WifiOff aria-hidden="true" />연결 끊김</>}</small>
                    <div className="cs-nums">
                      <span><em>{s.soilMoisture === null ? '—' : `${Math.round(s.soilMoisture)}%`}</em>흙 촉촉함</span>
                      <span><em>{s.temperature === null ? '—' : `${fmt(s.temperature, 1)}°C`}</em>온도</span>
                    </div>
                  </div>
                  <ChevronRight className="cs-go" aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ul>
        </Pager>
      </div>
    </div>
  );
};
