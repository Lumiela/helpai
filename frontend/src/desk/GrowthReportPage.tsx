import React, { useEffect, useState } from 'react';
import { Pause, Play, Printer, Sprout } from 'lucide-react';
import type { ValueRange, ZoneConfig } from '../types/smartfarm';
import { getHistory, getReport, getReports, getSnapshotBlob, getSnapshots, type ReportJob } from '../lib/backend';
import { narrativeOf, reportStats, type Narrative, type ReportStats } from '../lib/reportNarrative';
import { averageMetric, buildJournal, type JournalMetric, type MetricKey as JKey } from '../lib/reportJournal';
import { pointsFromRows } from '../lib/history';
import { kstToday, metricsOf } from './DeskDashboard';
import { openBlank, writeJournal } from './reportPrint';

// 2026-12-01 사용자 결정: 오늘의 생육 리포트를 따로 페이지로(/i/<iid>/report).
// 리포트 글(narrative) + 센서 기록으로 구한 하루 평균 + 큐브 카메라 최근 사진 + 읽어 주기 · 출력하기(초록 관찰 노트).

function useTodayReport(sn: string) {
  const [state, setState] = useState<'loading' | 'none' | 'ok'>('loading');
  const [n, setN] = useState<Narrative | null>(null);
  const [stats, setStats] = useState<ReportStats | null>(null);
  const [period, setPeriod] = useState('');
  const [raw, setRaw] = useState<{ result: unknown; periodStart: string; periodEnd: string } | null>(null);
  useEffect(() => {
    let alive = true;
    setState('loading');
    setN(null);
    setRaw(null);
    (async () => {
      try {
        const list = await getReports(sn, 20);
        const today = kstToday();
        const job = list.reports.find((r: ReportJob) => r.status === 'done' && r.date === today);
        if (!job) { if (alive) setState('none'); return; }
        const full = await getReport(sn, job.job_id);
        const nn = narrativeOf(full.result);
        if (!alive) return;
        const md = (iso: string) => { const d = new Date(Date.parse(iso) + 9 * 3600_000); return `${d.getUTCMonth() + 1}/${d.getUTCDate()} ${String(d.getUTCHours()).padStart(2, '0')}:00`; };
        setPeriod(`${md(job.period_start)} ~ ${md(job.period_end)}`);
        setStats(reportStats(full.result));
        setRaw({ result: full.result, periodStart: job.period_start, periodEnd: job.period_end });
        if (nn) { setN(nn); setState('ok'); } else setState('none');
      } catch {
        if (alive) setState('none'); // 리포트 기능이 없거나 실패하면 "아직 없어요"
      }
    })();
    return () => { alive = false; };
  }, [sn]);
  return { state, n, stats, period, raw };
}

// 리포트 기간의 하루 평균을 센서 기록으로 직접 구한다. 실패한 항목은 비워 두고 리포트 글 값을 쓴다
async function measuredAverages(zone: ZoneConfig, from: string, to: string): Promise<Partial<Record<JKey, JournalMetric>>> {
  const a = Date.parse(from);
  const b = Date.parse(to);
  if (!Number.isFinite(a) || !Number.isFinite(b)) return {};
  const hours = Math.min(24 * 30, Math.ceil((Date.now() - a) / 3600_000) + 1); // 기간 시작부터 지금까지 받아서 기간만 거른다
  const m = metricsOf(zone);
  const one = async (field: string, range: ValueRange, scale: number, positiveOnly = false): Promise<JournalMetric | undefined> => {
    try {
      const r = await getHistory(zone.id, field, `-${hours}h`, '10m');
      return averageMetric(pointsFromRows(r.rows), a, b, [range.min * scale, range.max * scale], positiveOnly);
    } catch {
      return undefined;
    }
  };
  const [temp, humidity, light, soil] = await Promise.all([
    one('temperature', m.temp.range, 1),
    one('humidity', m.air.range, 1),
    one('lux', m.light.range, 1000, true), // 빛은 켜진 동안만, 범위는 klx → lx
    one('moisture_pct', m.soil.range, 1),
  ]);
  return { temp, humidity, light, soil };
}

// 큐브 카메라 최근 사진 → data URL. 없으면 null
async function latestPhoto(sn: string): Promise<string | null> {
  try {
    const row = (await getSnapshots(sn, { limit: 1 })).rows[0];
    if (!row) return null;
    const blob = await getSnapshotBlob(sn, row.camera, row.date, row.file);
    return await new Promise<string>((ok, bad) => { const r = new FileReader(); r.onload = () => ok(String(r.result)); r.onerror = bad; r.readAsDataURL(blob); });
  } catch {
    return null;
  }
}

const LEVEL_WORD: Record<JournalMetric['level'], string> = { ok: '알맞음', low: '낮음', high: '높음', off: '살펴봐요', none: '' };
const fmtAvg = (v: number | null, d: number) => (v === null ? '—' : Math.abs(v) >= 1000 ? Math.round(v).toLocaleString('en-US') : (Math.round(v * 10 ** d) / 10 ** d).toString());

export const GrowthReportPage: React.FC<{ zones: ZoneConfig[] }> = ({ zones }) => {
  const [zoneId, setZoneId] = useState<string>(zones[0]?.id ?? '');
  useEffect(() => { if (!zones.some((z) => z.id === zoneId) && zones[0]) setZoneId(zones[0].id); }, [zones, zoneId]);
  const zone = zones.find((z) => z.id === zoneId) ?? zones[0] ?? null;
  const { state, n, stats, period, raw } = useTodayReport(zone?.id ?? '');
  const [measured, setMeasured] = useState<Partial<Record<JKey, JournalMetric>>>({});
  const [photo, setPhoto] = useState<string | null>(null);
  const [printing, setPrinting] = useState(false);
  const [note, setNote] = useState('');
  const [playing, setPlaying] = useState(false);
  const canSpeak = typeof window !== 'undefined' && 'speechSynthesis' in window;
  const crop = zone?.cropId ? zone.crop : null;

  // 리포트를 받으면 하루 평균(센서 기록)과 최근 사진도 받는다
  useEffect(() => {
    if (!zone || !raw) return;
    let alive = true;
    void measuredAverages(zone, raw.periodStart, raw.periodEnd).then((m) => { if (alive) setMeasured(m); });
    void latestPhoto(zone.id).then((u) => { if (alive) setPhoto(u); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [zone?.id, raw]);
  useEffect(() => () => { window.speechSynthesis?.cancel(); }, []);

  if (!zone) return <p className="panel p-6 text-sm text-ink-muted">연결된 큐브가 없어요.</p>;

  const speak = () => {
    if (!canSpeak || !n) return;
    if (playing) { window.speechSynthesis.cancel(); setPlaying(false); return; }
    const u = new SpeechSynthesisUtterance(n.speech || n.summary);
    u.lang = 'ko-KR';
    u.onend = () => setPlaying(false);
    u.onerror = () => setPlaying(false);
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(u);
    setPlaying(true);
  };
  const print = async () => {
    if (!n || !raw) return;
    setNote('');
    const w = openBlank(); // 누른 즉시 창부터(팝업 차단 방지)
    if (!w) { setNote('새 창이 막혔어요. 브라우저 주소창 오른쪽에서 팝업을 허용해 주세요.'); return; }
    setPrinting(true);
    try {
      const [image, m] = await Promise.all([photo ? Promise.resolve(photo) : latestPhoto(zone.id), Object.keys(measured).length ? Promise.resolve(measured) : measuredAverages(zone, raw.periodStart, raw.periodEnd)]);
      const j = buildJournal({ result: raw.result, n, plant: crop ?? '내 식물', plantSub: zone.code, periodEnd: raw.periodEnd, period, measured: m });
      if (!w.closed) writeJournal(w, j, image);
    } catch {
      if (!w.closed) w.close();
      setNote('출력 화면을 만들지 못했어요. 잠시 뒤 다시 눌러 주세요.');
    } finally {
      setPrinting(false);
    }
  };

  const cell = (label: string, k: JKey, unit: string, d: number) => {
    const x = measured[k];
    return (
      <div className="gr-metric">
        <small>{label}</small>
        <b>{fmtAvg(x?.avg ?? null, d)}<span>{unit}</span></b>
        {x && LEVEL_WORD[x.level] && <em className={x.level === 'ok' ? '' : 'is-warn'}>{LEVEL_WORD[x.level]}</em>}
      </div>
    );
  };

  return (
    <section className="gr" aria-labelledby="gr-title">
      <div className="gr-top">
        <div>
          <h2 id="gr-title">생육 리포트{crop ? ` · ${crop}` : ''}</h2>
          <small>{state === 'ok' ? `${period}${n?.source === 'llm' ? ' · AI 요약' : ' · 기록 요약'}` : '하루 기록을 모아 다음 날 새벽에 만들어져요'}</small>
        </div>
        <div className="gr-acts">
          {zones.length > 1 && (
            <select value={zone.id} onChange={(e) => setZoneId(e.target.value)} aria-label="큐브 고르기">
              {zones.map((z) => <option key={z.id} value={z.id}>{z.code}{z.cropId ? ` · ${z.crop}` : ''}</option>)}
            </select>
          )}
          <button type="button" className="gr-btn" onClick={speak} disabled={!canSpeak || state !== 'ok'} aria-pressed={playing}>
            {playing ? <Pause aria-hidden="true" /> : <Play aria-hidden="true" />}{playing ? '읽기 멈추기' : '읽어 주기'}
          </button>
          <button type="button" className="gr-btn is-main" onClick={() => void print()} disabled={state !== 'ok' || printing}>
            <Printer aria-hidden="true" />{printing ? '출력 화면을 만드는 중…' : '출력하기 · 초록 관찰 노트(A4)'}
          </button>
        </div>
      </div>
      {note && <p className="gr-note" role="alert">{note}</p>}

      {state !== 'ok' || !n ? (
        <div className="gr-hero" style={{ gridTemplateColumns: '1fr' }}>
          <h3>{state === 'loading' ? '리포트를 확인하는 중…' : '아직 오늘 리포트가 없어요'}</h3>
          {state === 'none' && <p>큐브가 하루 기록을 모으면 다음 날 새벽에 리포트가 만들어져요.</p>}
        </div>
      ) : (
        <>
          <div className="gr-hero">
            <div>
              <h3>{n.headline}</h3>
              <p>{n.summary}</p>
            </div>
            {photo ? <img className="gr-photo" src={photo} alt="큐브 카메라가 찍은 최근 사진" /> : <div className="gr-photo">사진 없음</div>}
          </div>
          <div className="gr-metrics" aria-label="하루 평균(센서 기록)">
            {cell('온도 · 하루 평균', 'temp', '°C', 1)}
            {cell('습도 · 하루 평균', 'humidity', '%', 1)}
            {cell('빛 · 켜진 동안 평균', 'light', 'lx', 0)}
            {cell('흙 수분 · 하루 평균', 'soil', '%', 1)}
          </div>
          <div className="gr-grid">
            <section className="dk-rd-sec"><h3>오늘 할 일</h3>
              {n.todo.length > 0 ? <ol>{n.todo.map((t) => <li key={t}>{t}</li>)}</ol> : <p className="gr-empty">오늘은 따로 할 일이 없어요.</p>}
            </section>
            <section className="dk-rd-sec"><h3>살펴볼 점</h3>
              {n.watch.length > 0 ? <ul>{n.watch.map((w) => <li key={w.text} className="is-watch">{w.text}{w.evidence && <small> · {w.evidence}</small>}</li>)}</ul> : <p className="gr-empty">걱정할 점이 없어요.</p>}
            </section>
            <section className="dk-rd-sec"><h3>잘된 점</h3>
              {n.good.length > 0 ? <ul>{n.good.map((g) => <li key={g} className="is-good"><Sprout aria-hidden="true" />{g}</li>)}</ul> : <p className="gr-empty">—</p>}
            </section>
          </div>
          {stats && Object.values(stats).some((v) => v !== null) && (
            <p className="gr-foot">리포트 기록: 온도 범위 안 {stats.tempInRange ?? '—'}% · 흙 범위 안 {stats.soilInRange ?? '—'}% · 조명 {stats.ledHours ?? '—'}시간 · 물 주기 {stats.pumpRuns ?? '—'}회</p>
          )}
          {n.compare && <p className="gr-foot">{n.compare}</p>}
          <p className="gr-foot">{n.source === 'llm' ? 'AI가 큐브 기록을 바탕으로 쓴 요약이에요. 숫자는 센서 기록 그대로예요.' : '큐브 기록으로 만든 요약이에요.'}</p>
        </>
      )}
    </section>
  );
};
