// 자동 돌보기 기록 (2026-12-07, 개발자 도구가 켜졌을 때만). 사용자: "지금 제어가 어떻게 돌아가는지, 제어 중인지 끝났는지
// 확인할 방법이 없다" → 서버(api autoctl)가 지금 어떻게 판단하는지와 보낸 명령을 웹으로.
//   위: 상태 띠(켜짐 · 일시 정지 · 꺼짐, 마지막 판정, 지금 걸린 규칙, 장치별 원하는 값 ↔ 보고값) — GET /cubes/{sn}/auto
//   아래: 명령 표 — 서버 기록(api 0.9.26 GET /cubes/{sn}/auto/log, 서버 시작 이후) · 이전 이력(Supabase audit 계정 "auto")
//   10초마다 새로 고침. 서버 원본 로그 파일은 보이지 않는다(플러그 MAC 등).
//   2026-12-08 'Laya 판단' 칸 — 질문 7개의 답 · 확신 · 제어에 썼는지(까닭), 서버 스위치(api 0.9.33), 가열 세부(duty · 기준 · 센서 셋).
//   사용자: "r6 판단에 근거한 제어를 서버와 프론트에서 확인하고 작동하도록" → "1+2단계로 진행".
import React, { useCallback, useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { supabase } from '../lib/auth';
import { useAuth } from '../lib/AuthContext';
import { BackendError, getAuto, getAutoLog, type AutoLog, type AutoLogItem, type AutoView } from '../lib/backend';
import {
  EVENT_LABEL, KIND_LABEL, agoText, auditToItem, autoMode, deviceRows, evalLate, heaterDetail, layaHeadText, layaRows,
  layaSwitchItems, readingsText, resultOk, resultText, rulesText, sentText, sourceText, type AuditRowLike, type LayaUse,
} from '../lib/autoLog';
import { TERMS } from '../lib/terms';

const REFRESH_MS = 10_000;

function when(t: number): string {
  const d = new Date(t * 1000);
  const today = new Date().toDateString() === d.toDateString();
  return d.toLocaleString('ko-KR', today
    ? { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }
    : { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
}

const MODE_BADGE = { on: 'badge badge-ok', paused: 'badge badge-danger', off: 'badge badge-warn', unknown: 'badge' } as const;

const USE_BADGE: Record<LayaUse, { cls: string; text: string }> = {
  used: { cls: 'badge badge-info', text: '씀' },
  skip: { cls: 'badge badge-warn', text: '안 씀' },
  info: { cls: 'badge', text: '참고' },
  none: { cls: 'badge', text: '없음' },
};

function LogTable({ items, empty }: { items: AutoLogItem[]; empty: string }) {
  if (items.length === 0) return <p className="text-sm text-ink-muted">{empty}</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[60rem] text-sm">
        <thead>
          <tr className="text-ink-muted text-left">
            <th className="pr-3 whitespace-nowrap">시각</th><th className="pr-3 whitespace-nowrap">종류</th><th className="pr-3 min-w-[13rem]">보낸 값</th>
            <th className="pr-3 min-w-[7rem]">출처</th><th className="pr-3 min-w-[14rem]">판단 문장</th><th className="pr-3 whitespace-nowrap">그때 값</th><th className="min-w-[6rem]">결과</th>
          </tr>
        </thead>
        <tbody>
          {items.map((x, i) => x.kind === 'event' ? (
            <tr key={`${x.t}-${i}`} className="border-t border-line bg-inset/50">
              <td className="whitespace-nowrap pr-3 py-1 align-top">{when(x.t)}</td>
              <td className="whitespace-nowrap pr-3 py-1 align-top font-semibold">{EVENT_LABEL[x.event ?? ''] ?? x.event}</td>
              <td colSpan={5} className="py-1 align-top">{x.text}</td>
            </tr>
          ) : (
            <tr key={`${x.t}-${i}`} className="border-t border-line">
              <td className="whitespace-nowrap pr-3 py-1 align-top">{when(x.t)}</td>
              <td className="whitespace-nowrap pr-3 py-1 align-top">{KIND_LABEL[x.kind]}</td>
              <td className="pr-3 py-1 align-top">{sentText(x.sent)}</td>
              <td className="pr-3 py-1 align-top">{sourceText(x.source)}</td>
              <td className="pr-3 py-1 align-top">
                {rulesText(x.rules).length === 0 ? '—' : rulesText(x.rules).map((r, k) => <div key={k}>{r}</div>)}
              </td>
              <td className="whitespace-nowrap pr-3 py-1 align-top">{readingsText(x.readings)}</td>
              <td className={`py-1 align-top break-words ${resultOk(x.result) ? 'whitespace-nowrap' : 'max-w-[16rem] text-danger font-semibold'}`}>{resultText(x.result)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export const AutoControlLog: React.FC<{ cubes: string[] }> = ({ cubes }) => {
  const auth = useAuth();
  const [cube, setCube] = useState('');
  const [view, setView] = useState<AutoView | null>(null);
  const [log, setLog] = useState<AutoLog | null>(null);
  const [logErr, setLogErr] = useState('');
  const [tab, setTab] = useState<'server' | 'audit'>('server');
  const [audit, setAudit] = useState<AutoLogItem[] | null>(null);
  const [auditErr, setAuditErr] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [loadedAt, setLoadedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now() / 1000);

  useEffect(() => {
    if ((!cube || !cubes.includes(cube)) && cubes[0]) setCube(cubes[0]);
  }, [cubes, cube]);

  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => window.clearInterval(t);
  }, []);

  const loadAudit = useCallback(async (sn: string) => {
    const s = supabase();
    if (!s) {
      setAudit([]);
      setAuditErr('Supabase 에 연결되지 않아 이전 이력을 볼 수 없습니다.');
      return;
    }
    try {
      let q = s.from('audit').select('id,at,email,sn,action,payload,result').eq('sn', sn)
        .or('email.eq.auto,action.in.(auto_set,auto_off_manual,crop_set)')
        .order('at', { ascending: false }).limit(200);
      if (auth.instanceId) q = q.eq('instance_id', auth.instanceId);
      const { data, error } = await q;
      if (error) throw error;
      setAudit(((data ?? []) as AuditRowLike[]).map(auditToItem).filter((x): x is AutoLogItem => x !== null));
      setAuditErr('');
    } catch (e) {
      setAuditErr(`이전 이력 불러오기 실패: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, [auth.instanceId]);

  const load = useCallback(async () => {
    if (!cube) return;
    setBusy(true);
    try {
      const [v, l] = await Promise.allSettled([getAuto(cube), getAutoLog(cube)]);
      if (v.status === 'fulfilled') { setView(v.value); setErr(''); } else setErr(v.reason instanceof Error ? v.reason.message : String(v.reason));
      if (l.status === 'fulfilled') { setLog(l.value); setLogErr(''); } else {
        setLog(null);
        setLogErr(l.reason instanceof BackendError && l.reason.status === 404
          ? '서버 api 가 0.9.26 보다 예전이라 서버 기록 조회가 없습니다. 이전 이력 탭을 보세요.'
          : `서버 기록 불러오기 실패: ${l.reason instanceof Error ? l.reason.message : String(l.reason)}`);
      }
      if (tab === 'audit') await loadAudit(cube);
      setLoadedAt(Date.now() / 1000);
    } finally {
      setBusy(false);
    }
  }, [cube, tab, loadAudit]);

  useEffect(() => {
    setView(null);
    setLog(null);
    setAudit(null);
  }, [cube]);

  useEffect(() => {
    void load();
    const t = window.setInterval(() => void load(), REFRESH_MS);
    return () => window.clearInterval(t);
  }, [load]);

  const mode = autoMode(view);
  const st = view?.state ?? null;
  const late = evalLate(view, now);
  const rows = deviceRows(st, now);
  const rules = rulesText(st?.rules);
  const laya = st?.laya;
  const lrows = layaRows(st);
  const switches = layaSwitchItems(laya?.switches);
  const heat = heaterDetail(st);

  return (
    <section className="panel p-6 space-y-5" aria-labelledby="autolog-title">
      <div className="pg-head flex items-start justify-between gap-3 flex-wrap">
        <div>
          <h2 id="autolog-title" className="text-lg font-semibold">{TERMS.auto} 기록</h2>
          <p className="text-sm text-ink-muted">서버가 {view?.interval_s ?? 15}초마다 판단해 큐브에 보낸 명령과 지금 상태. {REFRESH_MS / 1000}초마다 새로 고침.</p>
        </div>
        <div className="flex items-center gap-2">
          {cubes.length > 1 && (
            <select value={cube} onChange={(e) => setCube(e.target.value)} aria-label="큐브">
              {cubes.map((sn) => <option key={sn} value={sn}>{sn}</option>)}
            </select>
          )}
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => void load()} disabled={busy || !cube}>
            <RefreshCw className={`w-4 h-4 ${busy ? 'animate-spin' : ''}`} aria-hidden="true" />
            <span>새로 고침</span>
          </button>
        </div>
      </div>

      {!cube && <p className="text-sm text-ink-muted">큐브가 없습니다.</p>}
      {err && <p className="text-sm text-danger">상태 불러오기 실패: {err}</p>}

      {/* 2026-12-09 사용자: 상태 상자를 위(상태 · 규칙 · 장치 · 가열)와 Laya 판단 두 상자로 나눠 쪽 넘김에서 1쪽 · 2쪽에 따로,
          서버 기록 · 이전 이력은 3쪽부터(desk.css .al-box · .al-logs) */}
      {view && (
        <div className="al-box rounded-md border border-line p-4 space-y-3" aria-live="polite">
          <div className="flex items-center gap-2 flex-wrap text-sm">
            <span className={MODE_BADGE[mode.mode]}>{mode.text}</span>
            {late && <span className="badge badge-danger">판정이 {agoText(st?.last_eval, now)} 이후 없음</span>}
            <span>작물 <b>{view.crop?.name ?? view.crop_id ?? '없음'}</b></span>
            {st?.phase && <span>· {st.phase === 'day' ? '낮' : '밤'}</span>}
            <span>· 마지막 판정 <b>{agoText(st?.last_eval, now)}</b></span>
            {st?.last_action && <span>· 마지막 명령 {agoText(st.last_action.t, now)} ({resultText(st.last_action.result)})</span>}
            {laya && <span>· Laya {laya.connected ? `연결${laya.revision ? ` ${laya.revision}` : ''}${laya.suspect ? ' · 데이터 이상' : ''}` : `없음${laya.reason ? ` (${laya.reason})` : ''}`}</span>}
            {!view.available && <span className="badge badge-warn">Supabase 에 자동 제어 칸 없음</span>}
          </div>

          <div className="text-sm">
            <div className="text-ink-muted mb-1">지금 걸린 규칙</div>
            {rules.length === 0 ? <div>— (범위 안 · 바꿀 것 없음)</div> : <ul className="list-disc pl-5">{rules.map((r, i) => <li key={i}>{r}</li>)}</ul>}
            {(st?.alerts ?? []).length > 0 && (
              <ul className="mt-1 text-heat">{st!.alerts.map((a, i) => <li key={i}>⚠ {a}</li>)}</ul>
            )}
          </div>

          {rows.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-ink-muted text-left"><th className="pr-3">장치</th><th className="pr-3">원하는 값</th><th className="pr-3">보고값</th><th className="pr-3">출처</th><th>비고</th></tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.key} className="border-t border-line">
                      <td className="pr-3 py-1 font-semibold whitespace-nowrap">{r.name}</td>
                      <td className="pr-3 py-1 whitespace-nowrap">{r.want}</td>
                      <td className={`pr-3 py-1 whitespace-nowrap ${r.same === false ? 'text-heat font-semibold' : ''}`}>
                        {r.reported}{r.same === false && ' (아직 다름)'}
                      </td>
                      <td className="pr-3 py-1 whitespace-nowrap">{r.source}</td>
                      <td className="py-1">{r.notes.join(' · ') || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="text-xs text-ink-muted mt-1">보고값 = 마지막 판정 때 큐브가 보고한 값. 실제 팬은 흡기 · 배기를 함께 하는 {TERMS.outer} 하나.</p>
            </div>
          )}
          {view.enabled && st && !st.desired && rows.length > 0 && (
            <p className="text-xs text-ink-muted">원하는 값은 api 0.9.26 부터 보입니다.</p>
          )}

          {heat.length > 0 && (
            <div className="text-sm">
              <span className="text-ink-muted">{TERMS.heat} 세부 </span>{heat.join(' · ')}
            </div>
          )}
        </div>
      )}

      {view && st && (
        <div className="al-box rounded-md border border-line p-4 text-sm space-y-2" aria-labelledby="autolog-laya">
          <div className="flex items-center gap-2 flex-wrap">
            <span id="autolog-laya" className="font-semibold">Laya 판단</span>
            <span className="text-ink-muted">{layaHeadText(laya)}</span>
          </div>
          {switches.length > 0 && (
            <div className="flex items-center gap-1 flex-wrap text-xs">
              <span className="text-ink-muted">서버 스위치</span>
              {switches.map((w) => (
                <span key={w.name} className={w.on ? 'badge badge-info' : 'badge'} title={w.name}>
                  {w.text} {w.on ? '켬' : '꺼짐'}
                </span>
              ))}
            </div>
          )}
          {lrows.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-ink-muted text-left"><th className="pr-3">질문</th><th className="pr-3">답</th><th className="pr-3">확신</th><th className="pr-3">제어</th><th>까닭</th></tr>
                </thead>
                <tbody>
                  {lrows.map((r) => (
                    <tr key={r.key} className="border-t border-line">
                      <td className="pr-3 py-1 font-semibold whitespace-nowrap">{r.name}</td>
                      <td className="pr-3 py-1 whitespace-nowrap">{r.answer}</td>
                      <td className="pr-3 py-1 whitespace-nowrap">{r.confidence == null ? '—' : r.confidence.toFixed(2)}</td>
                      <td className="pr-3 py-1 whitespace-nowrap"><span className={USE_BADGE[r.use].cls}>{USE_BADGE[r.use].text}</span></td>
                      <td className="py-1">{r.why}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="text-xs text-ink-muted mt-1">마지막 판정이 본 답. '씀' = 그 판정에서 Laya 답으로 정함, '안 씀' = 규칙 · 한도가 정함.</p>
            </div>
          )}
        </div>
      )}

      <div className="al-logs space-y-3">
        <div className="flex items-center gap-3 flex-wrap">
          <div className="seg" role="group" aria-label="기록 종류">
            <button type="button" aria-pressed={tab === 'server'} onClick={() => setTab('server')}>서버 기록</button>
            <button type="button" aria-pressed={tab === 'audit'} onClick={() => setTab('audit')}>이전 이력(audit)</button>
          </div>
          <span className="text-xs text-ink-muted">
            {tab === 'server'
              ? log ? `서버 시작(${when(log.since)}) 이후 · 큐브마다 최근 ${log.keep}건 · ${log.items.length}건` : ''
              : '조작 기록 표에서 계정 "auto" 명령과 켜기 · 끄기 · 작물 바꿈 · 최근 200건'}
            {loadedAt && ` · ${when(loadedAt)} 받음`}
          </span>
        </div>
        {tab === 'server' && (logErr ? <p className="text-sm text-ink-muted">{logErr}</p> : (
          <LogTable items={log?.items ?? []} empty={log ? '서버가 시작된 뒤 아직 보낸 명령이나 사건이 없습니다.' : '불러오는 중…'} />
        ))}
        {tab === 'audit' && (auditErr ? <p className="text-sm text-danger">{auditErr}</p> : (
          <LogTable items={audit ?? []} empty={audit ? '이력이 없습니다.' : '불러오는 중…'} />
        ))}
      </div>
    </section>
  );
};
