import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';

// 가로 쪽 넘김 (2026-12-08 사용자: "각 화면에서 세로 스크롤이 되지 않고 가로로 페이지 넘겨서 보듯이 100vh 에서 화면을 유지").
//   내용을 그대로 두고 CSS 다단(column)으로 흘려, 영역 높이를 넘는 부분은 오른쪽 '다음 쪽'으로 넘어가게 한다.
//   한 쪽 = 영역 폭. 넘기기: 아래 ‹ n / N › 단추 · 마우스 휠(위아래 · 좌우) · 손가락 밀기 · 키보드(keys: ← → PageUp PageDown Home End).
//   웹 대시보드 폭(768px 이상)에서만 — 휴대폰 폭은 예전처럼 세로 스크롤(enabled=false 면 평범한 상자).
//   쪽 안에서 가득 채울 덩어리는 class "pg-full"(높이 = 쪽 높이, 다음 것은 다음 쪽부터).
//   class "pg-head" 인 첫 요소(페이지 제목 줄)는 넘겨도 위에 그대로 — 흐름에서 빼 넘김 영역 위에 띄우고(절대 위치),
//   그 높이만큼 넘김 영역 위쪽을 비운다(2026-12-08 사용자: "제목은 두고 하단의 내용만 바뀌게").

export const PAGED_QUERY = '(min-width: 768px)';
const GAP = 40; // 쪽 사이 간격(px) — desk.css .pg-view column-gap 과 같게
const WHEEL_STEP = 60; // 휠 누적이 이만큼 넘으면 한 쪽
const WHEEL_REST_MS = 450; // 한 번 넘긴 뒤 이 시간 동안 휠 무시(관성 스크롤 한 번에 여러 쪽 넘김 방지)
const SWIPE_PX = 50;

export function useMediaQuery(query: string): boolean {
  const [on, setOn] = useState(() => typeof window !== 'undefined' && window.matchMedia(query).matches);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const fn = () => setOn(mq.matches);
    fn();
    mq.addEventListener('change', fn);
    return () => mq.removeEventListener('change', fn);
  }, [query]);
  return on;
}

// 순수 계산(시험용): 쪽 수 = (전체 폭 + 간격) / (쪽 폭 + 간격) 반올림, 최소 1
export function pageCount(scrollWidth: number, clientWidth: number, gap = GAP): number {
  if (clientWidth <= 0) return 1;
  return Math.max(1, Math.round((scrollWidth + gap) / (clientWidth + gap)));
}

// 지금 가로 위치 → 쪽 번호
export function pageAt(scrollLeft: number, clientWidth: number, count: number, gap = GAP): number {
  if (clientWidth <= 0) return 0;
  return Math.min(count - 1, Math.max(0, Math.round(scrollLeft / (clientWidth + gap))));
}

function typingTarget(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  if (!el || !el.tagName) return false;
  return /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable;
}

// 휠을 받은 요소 안에 스스로 세로로 굴러가는 작은 상자(로그 미리보기 등)가 있으면 그 상자가 먼저
function innerScrolls(target: EventTarget | null, root: HTMLElement, dy: number): boolean {
  let el = target as HTMLElement | null;
  while (el && el !== root) {
    if (el.scrollHeight > el.clientHeight + 1) {
      const oy = getComputedStyle(el).overflowY;
      if (oy === 'auto' || oy === 'scroll') {
        if (dy > 0 ? el.scrollTop + el.clientHeight < el.scrollHeight - 1 : el.scrollTop > 0) return true;
      }
    }
    el = el.parentElement;
  }
  return false;
}

type Tag = 'div' | 'main' | 'aside' | 'section';

export interface PagerProps extends Omit<React.HTMLAttributes<HTMLElement>, 'children'> {
  as?: Tag;
  keys?: boolean; // 화면의 주 영역 — 키보드 넘김을 받는다(한 화면에 하나만)
  compact?: boolean; // 좁은 열(오른쪽 카드 열)용 작은 넘김 단추
  label?: string; // 넘김 단추 묶음 이름(화면 읽기)
  enabled?: boolean; // 기본: 768px 이상이면 켬
  children: React.ReactNode;
}

export const Pager: React.FC<PagerProps> = ({ as = 'div', keys = false, compact = false, label = '쪽', enabled, className, children, ...rest }) => {
  const wide = useMediaQuery(PAGED_QUERY);
  const on = enabled ?? wide;
  const Tag = as as React.ElementType;
  const view = useRef<HTMLDivElement>(null);
  const [page, setPage] = useState(0);
  const [count, setCount] = useState(1);
  const pageRef = useRef(0);
  const countRef = useRef(1);
  pageRef.current = page;
  countRef.current = count;
  const wheel = useRef({ acc: 0, at: 0 });
  const touch = useRef<{ x: number; y: number } | null>(null);
  const settle = useRef(0); // 가로 위치가 멈춘 뒤 쪽 경계로 맞추는 타이머
  const pressed = useRef(false); // 마우스로 글자를 끌어 고르는 중(끝날 때까지 맞추지 않음)
  const movedAt = useRef(0); // goTo 가 부드럽게 옮기는 중이면 맞추지 않는다

  const step = () => (view.current ? view.current.clientWidth + GAP : 1);

  const goTo = useCallback((p: number, smooth = true) => {
    const el = view.current;
    if (!el) return;
    const n = Math.min(countRef.current - 1, Math.max(0, p));
    setPage(n);
    pageRef.current = n;
    movedAt.current = performance.now();
    el.scrollTo({ left: n * (el.clientWidth + GAP), behavior: smooth ? 'smooth' : 'auto' });
  }, []);

  // 제목 줄 고정: 제자리에서 위치 · 크기를 잰 뒤 띄운다(쓸 때마다 다시 — 폭이 바뀌면 제목 줄 높이도 바뀐다)
  const pinHead = (el: HTMLDivElement) => {
    const pg = el.parentElement;
    if (!pg) return;
    const head = el.querySelector<HTMLElement>('.pg-head');
    if (pg.dataset.head !== undefined) delete pg.dataset.head;
    if (!head) return;
    const pr = pg.getBoundingClientRect();
    const hr = head.getBoundingClientRect();
    if (hr.height < 1) return;
    const next = head.nextElementSibling?.getBoundingClientRect();
    const gap = next && next.top > hr.bottom ? Math.min(28, Math.max(14, next.top - hr.bottom)) : 16;
    const set = (k: string, v: number) => pg.style.setProperty(k, `${Math.round(v)}px`);
    set('--pg-head-top', hr.top - pr.top);
    set('--pg-head-left', hr.left + el.scrollLeft - pr.left);
    set('--pg-head-w', hr.width);
    set('--pg-head-pad', hr.height + gap);
    pg.dataset.head = '';
    if (head.offsetParent !== pg) delete pg.dataset.head; // 중간에 위치 기준이 되는 상자가 있으면 띄우지 않는다
  };

  const measure = useCallback(() => {
    const el = view.current;
    if (!el) return;
    pinHead(el);
    const h = `${el.clientHeight}px`;
    if (el.style.getPropertyValue('--pg-h') !== h) el.style.setProperty('--pg-h', h); // 같으면 안 건드림(관찰 고리 방지)
    const n = pageCount(el.scrollWidth, el.clientWidth);
    countRef.current = n;
    setCount(n);
    const p = Math.min(pageRef.current, n - 1);
    if (p !== pageRef.current) setPage(p);
    pageRef.current = p;
    el.scrollTo({ left: p * (el.clientWidth + GAP), behavior: 'auto' }); // 폭이 바뀌면 같은 쪽 첫머리로
  }, []);

  // 크기 · 내용이 바뀌면 다시 잰다(10초마다 새 값이 오므로 한 프레임에 한 번만)
  useLayoutEffect(() => {
    if (!on) return;
    const el = view.current;
    if (!el) return;
    let raf = 0;
    const later = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(measure); };
    measure();
    const ro = new ResizeObserver(later);
    ro.observe(el);
    const mo = new MutationObserver(later);
    mo.observe(el, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class', 'style', 'hidden', 'open'] });
    el.addEventListener('load', later, true); // 그림이 늦게 뜨면 높이가 바뀐다
    if (document.fonts) void document.fonts.ready.then(later);
    return () => { cancelAnimationFrame(raf); ro.disconnect(); mo.disconnect(); el.removeEventListener('load', later, true); };
  }, [on, measure]);

  // 초점 이동(Tab) · 찾기로 브라우저가 가로 위치를 옮기면 쪽 번호를 맞춘다.
  // 글자를 끌어 고르다 가장자리에서 밀리거나(드래그) 터치패드로 조금 밀려 쪽 중간에 멈추면 가까운 쪽으로 되돌린다.
  const snap = useCallback(() => {
    const el = view.current;
    if (!el || pressed.current) return;
    if (performance.now() - movedAt.current < 800) { settle.current = window.setTimeout(snap, 200); return; }
    const p = pageAt(el.scrollLeft, el.clientWidth, countRef.current);
    if (Math.abs(el.scrollLeft - p * (el.clientWidth + GAP)) >= 2) goTo(p);
  }, [goTo]);
  const onScroll = () => {
    const el = view.current;
    if (!el) return;
    const p = pageAt(el.scrollLeft, el.clientWidth, countRef.current);
    if (Math.abs(el.scrollLeft - p * step()) < 2) {
      if (p !== pageRef.current) { pageRef.current = p; setPage(p); }
      return;
    }
    window.clearTimeout(settle.current);
    settle.current = window.setTimeout(snap, 180);
  };
  useEffect(() => {
    if (!on) return;
    const down = (e: MouseEvent) => { if (e.button === 0) pressed.current = true; };
    const up = () => { if (!pressed.current) return; pressed.current = false; window.clearTimeout(settle.current); settle.current = window.setTimeout(snap, 60); };
    window.addEventListener('mousedown', down, true);
    window.addEventListener('mouseup', up, true);
    return () => { window.removeEventListener('mousedown', down, true); window.removeEventListener('mouseup', up, true); window.clearTimeout(settle.current); };
  }, [on, snap]);

  const onWheel = (e: React.WheelEvent) => {
    if (countRef.current < 2 || e.ctrlKey) return;
    const d = Math.abs(e.deltaY) >= Math.abs(e.deltaX) ? e.deltaY : e.deltaX;
    if (view.current && innerScrolls(e.target, view.current, d)) return;
    const w = wheel.current;
    const now = performance.now();
    if (now - w.at < WHEEL_REST_MS) return;
    w.acc += e.deltaMode === 1 ? d * 30 : d;
    if (Math.abs(w.acc) >= WHEEL_STEP) {
      goTo(pageRef.current + (w.acc > 0 ? 1 : -1));
      w.acc = 0;
      w.at = now;
    }
  };

  const onTouchStart = (e: React.TouchEvent) => { const t = e.touches[0]; touch.current = { x: t.clientX, y: t.clientY }; };
  const onTouchEnd = (e: React.TouchEvent) => {
    const s = touch.current;
    touch.current = null;
    if (!s || countRef.current < 2) return;
    const t = e.changedTouches[0];
    const dx = t.clientX - s.x;
    if (Math.abs(dx) > SWIPE_PX && Math.abs(dx) > Math.abs(t.clientY - s.y)) goTo(pageRef.current + (dx < 0 ? 1 : -1));
  };

  useEffect(() => {
    if (!on || !keys) return;
    const fn = (e: KeyboardEvent) => {
      if (countRef.current < 2 || e.altKey || e.ctrlKey || e.metaKey || typingTarget(e.target)) return;
      if (document.querySelector('[aria-modal="true"]')) return; // 대화 상자가 떠 있으면 그쪽 차례
      const map: Record<string, number> = { ArrowRight: 1, PageDown: 1, ArrowLeft: -1, PageUp: -1 };
      if (e.key in map) goTo(pageRef.current + map[e.key]);
      else if (e.key === 'Home' && !(e.target as HTMLElement)?.closest?.('[role="radiogroup"],[role="tablist"]')) goTo(0);
      else if (e.key === 'End' && !(e.target as HTMLElement)?.closest?.('[role="radiogroup"],[role="tablist"]')) goTo(countRef.current - 1);
      else return;
      e.preventDefault();
    };
    window.addEventListener('keydown', fn);
    return () => window.removeEventListener('keydown', fn);
  }, [on, keys, goTo]);

  if (!on) return <Tag className={className} {...rest}>{children}</Tag>;

  return (
    <Tag className={`pg ${compact ? 'is-compact' : ''} ${className ?? ''}`} {...rest}>
      <div ref={view} className="pg-view" onScroll={onScroll} onWheel={onWheel} onTouchStart={onTouchStart} onTouchEnd={onTouchEnd}>
        {children}
      </div>
      {count > 1 && (
        <nav className="pg-nav" aria-label={`${label} 넘기기`}>
          <button type="button" onClick={() => goTo(page - 1)} disabled={page === 0} aria-label="앞 쪽"><ChevronLeft aria-hidden="true" /></button>
          {!compact && count <= 12 && (
            <span className="pg-dots" aria-hidden="true">
              {Array.from({ length: count }, (_, i) => (
                <i key={i} className={i === page ? 'is-on' : ''} onClick={() => goTo(i)} />
              ))}
            </span>
          )}
          <span className="pg-num" aria-live="polite">{page + 1} / {count}</span>
          <button type="button" onClick={() => goTo(page + 1)} disabled={page >= count - 1} aria-label="다음 쪽"><ChevronRight aria-hidden="true" /></button>
        </nav>
      )}
    </Tag>
  );
};
