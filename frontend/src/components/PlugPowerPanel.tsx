import React, { useCallback, useEffect, useState } from 'react';
import { Plug } from 'lucide-react';
import {
  ALERT_LABEL, SUPPRESS_LABEL, PlugAlert, PlugApiError, PlugStatus,
  getPlug, getPlugAlerts, offReason, setPlugPower,
} from '../lib/plugApi';
import './plugPower.css';

// 큐브 전원 플러그 카드 (2026-11-30, 랩탑 ClaudeCode). 사용자: "서버 대시보드에서 제어가 가능하게" ·
// 버튼 = 전원 끄기·켜기 + Laya 경보 표시 · 키 없이(서버 nginx /plug-api/ 가 키를 붙임).
// 네이버에서는 끄고 켤 수 있고, AWS 는 조회 전용이라 상태만 보이고 버튼은 "조작할 수 없어요"로 끝난다.
// 서버에 /plug-api/ 가 없으면(개발용 가짜 api 등) 그리지 않는다.
// variant: desk = 데스크톱 오른쪽 카드(dk-card), app = 모바일 조작 탭(a2-card)

const STATUS_EVERY_MS = 10_000;
const ALERT_EVERY_MS = 30_000;

type Load = { kind: 'loading' } | { kind: 'hidden' } | { kind: 'none' } | { kind: 'error'; message: string } | { kind: 'ok'; st: PlugStatus };

const hhmm = (t: number) => new Date(t * 1000).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' });

export const PlugPowerPanel: React.FC<{ cubeSn: string; variant: 'desk' | 'app' }> = ({ cubeSn, variant }) => {
  const [load, setLoad] = useState<Load>({ kind: 'loading' });
  const [alerts, setAlerts] = useState<PlugAlert[]>([]);
  const [suppressed, setSuppressed] = useState<string | null>(null);
  const [autoOff, setAutoOff] = useState(false);
  const [ask, setAsk] = useState<'on' | 'off' | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setLoad({ kind: 'ok', st: await getPlug(cubeSn) });
    } catch (e) {
      if (e instanceof PlugApiError && !e.fromAgent && (e.status === 404 || e.status === 0)) setLoad({ kind: 'hidden' });
      else if (e instanceof PlugApiError && e.fromAgent && e.status === 404) setLoad({ kind: 'none' });
      else setLoad({ kind: 'error', message: e instanceof Error ? e.message : String(e) });
    }
  }, [cubeSn]);

  const refreshAlerts = useCallback(async () => {
    try {
      const a = await getPlugAlerts();
      setAlerts(a.alerts.filter((x) => x.cube === cubeSn).slice(0, 3));
      setSuppressed(a.suppressed[cubeSn] ?? null);
      setAutoOff(Boolean(a.auto_off_laya));
    } catch {
      /* 경보를 못 읽어도 전원 카드는 그대로 */
    }
  }, [cubeSn]);

  useEffect(() => {
    void refresh();
    void refreshAlerts();
    const a = window.setInterval(() => void refresh(), STATUS_EVERY_MS);
    const b = window.setInterval(() => void refreshAlerts(), ALERT_EVERY_MS);
    return () => { window.clearInterval(a); window.clearInterval(b); };
  }, [refresh, refreshAlerts]);

  const send = async (on: boolean) => {
    setAsk(null);
    setBusy(true);
    setMsg(null);
    try {
      const r = await setPlugPower(cubeSn, on);
      setMsg(r.ok ? (on ? '전원을 켰어요' : '전원을 껐어요') : '명령은 갔지만 상태가 바뀌지 않았어요');
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
      void refresh();
      void refreshAlerts();
    }
  };

  if (load.kind === 'hidden' || load.kind === 'loading') return null;

  const st = load.kind === 'ok' ? load.st : null;
  const reachable = st?.reachable === true;
  const state = !st ? null : !reachable ? '닿지 않음' : st.estop ? '긴급 정지 중' : st.output ? '켜짐' : st.output === false ? '꺼짐' : '모름';
  const why = offReason(st, alerts);
  const titleId = `pp-title-${variant}-${cubeSn}`;
  const Wrap = variant === 'desk' ? 'section' : 'div';

  return (
    <Wrap className={`${variant === 'desk' ? 'dk-card' : 'a2-card'} pp`} aria-labelledby={titleId}>
      <div className="pp-head">
        <h2 id={titleId}><Plug aria-hidden="true" strokeWidth={1.8} />큐브 전원</h2>
        {state && <b className={`pp-state ${st?.output && reachable ? 'is-on' : 'is-off'}`}>{state}</b>}
      </div>

      {load.kind === 'none' && <p className="pp-note">이 큐브에는 전원 플러그가 등록돼 있지 않아요.</p>}
      {load.kind === 'error' && <p className="pp-note is-bad">{load.message}</p>}

      {st && (
        <>
          {!reachable && <p className="pp-note is-bad">플러그에 닿지 않아요. 전원은 그대로입니다.</p>}
          {reachable && st.output && (
            <p className="pp-note">
              소비전력 {st.apower != null ? `${st.apower.toFixed(1)} W` : '—'} · 전압 {st.voltage != null ? `${st.voltage.toFixed(0)} V` : '—'}
            </p>
          )}
          {why && <p className="pp-note is-bad">{why}</p>}
          {st.estop && <p className="pp-note is-bad">긴급 정지 중이라 여기서는 켤 수 없어요. 현장에서 해제해야 합니다.</p>}
          {ask ? (
            <div className="pp-ask" role="group" aria-label="전원 확인">
              <p>{ask === 'off'
                ? '큐브 전체 전원을 끊을까요? 센서·펌프·팬·LED가 모두 꺼지고, 사람이 켤 때까지 꺼진 채로 있어요.'
                : '큐브 전원을 다시 켤까요? 켜진 직후 몇 분은 배기팬이 세게 돌 수 있어요.'}</p>
              <div className="pp-btns">
                <button type="button" className={`pp-btn ${ask === 'off' ? 'is-danger' : 'is-main'}`} onClick={() => void send(ask === 'on')}>
                  {ask === 'off' ? '전원 끄기' : '전원 켜기'}
                </button>
                <button type="button" className="pp-btn" onClick={() => setAsk(null)}>취소</button>
              </div>
            </div>
          ) : (
            <div className="pp-btns">
              <button type="button" className="pp-btn is-danger" disabled={busy || !reachable || st.output === false} onClick={() => setAsk('off')}>전원 끄기</button>
              <button type="button" className="pp-btn" disabled={busy || !reachable || st.output === true || Boolean(st.estop)} onClick={() => setAsk('on')}>전원 켜기</button>
            </div>
          )}
        </>
      )}
      {msg && <p className="pp-note" role="status">{msg}</p>}

      <div className="pp-alerts">
        <p className="pp-alerts-head">Laya 경보{autoOff ? <span> · 센서·배선 이상이면 전원을 자동으로 꺼요</span> : null}</p>
        {alerts.length === 0 && <p className="pp-note">최근 경보 없음{suppressed ? ` (${SUPPRESS_LABEL[suppressed] ?? suppressed})` : ''}</p>}
        {alerts.map((a) => (
          <p key={`${a.t}-${a.reason}`} className="pp-note is-bad">
            {hhmm(a.t)} {ALERT_LABEL[a.reason] ?? a.reason}
            {a.confidence != null ? ` · 확신 ${Math.round(a.confidence * 100)}%` : ''}
            {a.action?.auto_off === 'ok' ? ' · 전원을 자동으로 껐어요' : a.action?.auto_off === 'fail' ? ' · 자동 끄기 실패' : ''}
          </p>
        ))}
      </div>
    </Wrap>
  );
};
