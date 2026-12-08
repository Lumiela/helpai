import React from 'react';
import { Link } from 'react-router-dom';
import { Bell, RefreshCw, Sprout } from 'lucide-react';
import type { AppMenuItem } from '../lib/appMenu';
import type { CubeView, TabId } from '../lib/routes';
import type { ZoneConfig } from '../types/smartfarm';
import { DeskRail } from './DeskRail';
import { DeskPowerButton } from './DeskPower';
import { Pager } from './Pager';
import './desk.css';

// 기능 페이지(장치 연결 · 알림 이력 · 프리셋 · 개발자용) 틀 (2026-11-29 사용자 결정: 옛 디자인을 빼고 웹 대시보드와 같은 틀로).
// 위쪽 줄과 왼쪽 아이콘은 대시보드(DeskDashboard)와 같은 모양 · 같은 class 를 쓴다. 안쪽 옛 화면은 .dk-page 아래 CSS 로 새 디자인에 맞춘다.

// 가로 쪽 넘김을 쓰지 않고 세로로 굴리는 화면(2026-12-09 사용자: 알림 이력은 예전 세로 스크롤로)
const UNPAGED_TABS: ReadonlySet<TabId> = new Set<TabId>(['logs']);

export interface DeskPageFrameProps {
  activeTab: TabId;
  homeHref: string;
  cubeLinks: Record<CubeView, string> | null; // 2026-12-07: 이번에 본 마지막 큐브의 상태 · 기록 · 조작 주소(없으면 null)
  menu: AppMenuItem[];
  alertsCount: number;
  userEmail: string | null;
  instanceLabel: string | null;
  status: { state: 'connecting' | 'ok' | 'error'; text: string; detail?: string };
  onRefresh: () => void;
  powerZone: ZoneConfig | null; // 2026-12-07 전원 버튼이 켜고 끄는 큐브(이번에 본 마지막 큐브, 없으면 첫 큐브)
  canControl: boolean;
  devMode: boolean;
  onToggleDev: () => void;
  canSignOut: boolean;
  onSignOut: () => void;
  banner?: React.ReactNode;
  children: React.ReactNode;
}

export const DeskPageFrame: React.FC<DeskPageFrameProps> = (p) => {
  const current = p.menu.find((x) => x.key === p.activeTab);
  const logsHref = p.menu.find((x) => x.key === 'logs')?.to;
  return (
    <div className="dk-root">
      <div className="dk-panel">
        <header className="dk-top">
          <Link className="dk-logo" to={p.homeHref} aria-label="내 큐브로"><Sprout aria-hidden="true" /></Link>
          <nav className="dk-tabs" aria-label="화면">
            <Link to={p.cubeLinks?.status ?? p.homeHref} className="dk-tab-link">내 큐브</Link>
            {current && <span className="dk-tab-link is-on" aria-current="page"><span className="dk-tab-dot" aria-hidden="true" />{current.label}</span>}
          </nav>
          {p.instanceLabel && <span className="dk-page-inst" title="지금 보는 큐브 묶음">{p.instanceLabel}</span>}
          <div className="dk-top-right">
            <span className={`dk-conn is-${p.status.state}`} role="status" title={p.status.detail}>
              <i aria-hidden="true" />{p.status.text}
            </span>
            <button type="button" className="dk-circle" onClick={p.onRefresh} aria-label="큐브 목록 다시 불러오기"><RefreshCw aria-hidden="true" /></button>
            {logsHref && (
              <Link className={`dk-circle ${p.activeTab === 'logs' ? 'is-on' : ''}`} to={logsHref} aria-current={p.activeTab === 'logs' ? 'page' : undefined} aria-label={`알림 이력${p.alertsCount ? `, 확인할 알림 ${p.alertsCount}건` : ''}`}>
                <Bell aria-hidden="true" />{p.alertsCount > 0 && <span className="dk-badge">{p.alertsCount}</span>}
              </Link>
            )}
            {/* 2026-12-07 사용자: 긴급 정지 → 큐브 전원 버튼 */}
            {p.canControl && p.powerZone && <DeskPowerButton zone={p.powerZone} canControl={p.canControl} />}
          </div>
        </header>
        {p.banner}
        <div className="dk-body">
          {/* 2026-12-07(E1): 메인과 같은 메뉴 한 벌(DeskRail). 좁은 화면은 모바일 앱과 같은 아래 탭(E4) */}
          <DeskRail active={p.activeTab} cubeLinks={p.cubeLinks} homeHref={p.homeHref} items={p.menu} devMode={p.devMode} onToggleDev={p.onToggleDev}
            canSignOut={p.canSignOut} onSignOut={p.onSignOut} mobileTabs />
          {/* 2026-12-08 사용자: 세로 스크롤 대신 가로 쪽 넘김(768px 이상, Pager) */}
          {/* key: 다른 페이지로 옮기면 1쪽부터(같은 틀이 다시 쓰여 앞 페이지의 쪽 번호가 남던 것) */}
          {/* 2026-12-09 사용자: 알림 이력(logs)만 예전처럼 세로 스크롤 — 쪽 넘김을 끄면 Pager 는 평범한 <main class="dk-page">(overflow-y: auto) */}
          <Pager key={p.activeTab} as="main" className="dk-page" keys label="화면" enabled={UNPAGED_TABS.has(p.activeTab) ? false : undefined}>{p.children}</Pager>
        </div>
      </div>
    </div>
  );
};
