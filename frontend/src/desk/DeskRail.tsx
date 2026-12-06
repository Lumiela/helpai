import React from 'react';
import { Link } from 'react-router-dom';
import {
  Activity, Bell, Bookmark, Camera, ChevronRight, FileText, FlaskConical, Grid3x3, Home, Image as ImageIcon, LayoutGrid, LineChart,
  LogOut, NotebookText, Plug, Router, SlidersHorizontal, Wrench,
} from 'lucide-react';
import type { AppMenuItem } from '../lib/appMenu';
import type { CubeView, TabId } from '../lib/routes';

// 2026-12-07(E1) 왼쪽 메뉴 한 벌 — 메인 대시보드(상태·기록·조작)와 기능 페이지(DeskPageFrame)가 같이 쓴다.
//   전에는 두 벌이라 기능 페이지에서 '조작'이 사라지고, 같은 ⚟ 아이콘이 '프리셋'으로 바뀌어 보였다(docs/14 §9).
//   규칙: 항목·순서는 어디서나 같다 · ⚟는 조작만 · 프리셋은 책갈피 · 지금 있는 곳 하나만 켜짐.
// 2026-11-30 사용자 결정: 평소엔 아이콘만, 마우스를 올리면 이름이 펼쳐진다(desk.css .dk-rail-x).
// 2026-12-03: 내 큐브 · 기록을 맨 위에, 그 아래 조작 · 기능 페이지.

export const MENU_ICON: Partial<Record<TabId, React.ElementType>> = {
  growth: NotebookText,
  devices: Plug,
  logs: Bell,
  actuators: Bookmark,
  camera: ImageIcon,
  reports: FileText,
  'notification-lab': Camera,
  'notify-lab': FlaskConical,
  edge: Router,
  cells: Grid3x3,
};

export type RailActive = CubeView | TabId;

export interface DeskRailProps {
  active: RailActive;
  // 큐브 화면 주소. 아직 큐브를 안 골랐으면 null — 그때 내 큐브 · 기록 · 조작은 큐브 고르기 화면(homeHref)으로
  cubeLinks: Record<CubeView, string> | null;
  homeHref: string;
  items: AppMenuItem[];
  devMode: boolean;
  onToggleDev: () => void;
  canSignOut: boolean;
  onSignOut: () => void;
  // 640px 미만에서 쓰는 아래 탭(모바일 앱과 같은 상태 · 조작 · 기록 · 알림). 기능 페이지만 켠다(E4)
  mobileTabs?: boolean;
}

const RailLink: React.FC<{ to: string; on: boolean; icon: React.ElementType; label: string; className?: string }> = ({ to, on, icon: Icon, label, className = '' }) => (
  <Link className={`dk-rail-btn ${className} ${on ? 'is-on' : ''}`} to={to} aria-current={on ? 'page' : undefined} title={label}>
    <Icon aria-hidden="true" /><span>{label}</span>
  </Link>
);

export const DeskRail: React.FC<DeskRailProps> = ({ active, cubeLinks, homeHref, items, devMode, onToggleDev, canSignOut, onSignOut, mobileTabs = false }) => {
  const cube = (v: CubeView) => cubeLinks?.[v] ?? homeHref;
  const logsHref = items.find((x) => x.key === 'logs')?.to ?? null;
  return (
    <>
      <nav className={`dk-rail dk-rail-x ${mobileTabs ? 'has-mtabs' : ''}`} aria-label="주 메뉴">
        <div className="dk-rail-in">
          <RailLink to={cube('status')} on={active === 'status'} icon={Home} label="내 큐브" />
          <RailLink to={cube('records')} on={active === 'records'} icon={LineChart} label="기록" />
          <RailLink to={cube('control')} on={active === 'control'} icon={SlidersHorizontal} label="조작" className="dk-rail-ctl" />
          <span className="dk-rail-sep" aria-hidden="true" />
          {/* 알림 이력은 오른쪽 위 종 아이콘(확인할 알림 수 표시)에 있으므로 왼쪽 줄에서는 뺀다(2026-11-30 중복 정리) */}
          {items.filter((x) => x.key !== 'logs').map((x) => (
            <RailLink key={x.key} to={x.to} on={active === x.key} icon={MENU_ICON[x.key] ?? ChevronRight} label={x.label} />
          ))}
          {/* 2026-12-02: 개발자 도구 버튼(비밀번호가 설정돼 있으면 묻는다) */}
          <button type="button" className={`dk-rail-btn dk-rail-dev ${devMode ? 'is-on' : ''}`} aria-pressed={devMode} onClick={onToggleDev} title={`개발자 도구 ${devMode ? '켜짐' : '꺼짐'}`}>
            <Wrench aria-hidden="true" /><span>개발자 도구</span>
          </button>
          {canSignOut && <button type="button" className="dk-rail-btn dk-rail-out" onClick={onSignOut} aria-label="로그아웃"><LogOut aria-hidden="true" /><span>로그아웃</span></button>}
        </div>
      </nav>
      {mobileTabs && (
        <nav className="dk-mtabs" aria-label="주 메뉴(아래 탭)">
          <RailLink to={cube('status')} on={active === 'status'} icon={Activity} label="상태" />
          <RailLink to={cube('control')} on={active === 'control'} icon={SlidersHorizontal} label="조작" />
          <RailLink to={cube('records')} on={active === 'records'} icon={LayoutGrid} label="기록" />
          {logsHref && <RailLink to={logsHref} on={active === 'logs'} icon={Bell} label="알림" />}
        </nav>
      )}
    </>
  );
};
