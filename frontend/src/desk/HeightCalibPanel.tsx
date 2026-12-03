import React, { useCallback, useEffect, useState } from 'react';
import { Check, Clock3, Play, RotateCcw } from 'lucide-react';
import {
  getCalib, getCalibRectifiedBlob, postCalibApply, postCalibJob, postCalibUpload, waitCellsJob,
  type CalibRunBody, type CalibRunResult, type CalibView,
} from '../lib/backend';
import { calibRows, calibWhen, realSquareMm, toCalibSample, type CalibSample } from '../lib/cells';

// 2026-12-03 미리보기: '높이 보정 A — 체커보드 재보정'(팀 도구 화면)을 대시보드 칸 설정 페이지의 탭으로.
// 2026-12-03 서버 연결(api 0.9.17 /cubes/<큐브>/cells/calib…, 설명은 api/cells-api.md): 계산은 api 가 하고 결과는 Supabase 이력에
// 저장된다(적용 전까지 지금 보정은 그대로). '이 보정 적용' · '이 보정 쓰기'(되돌리기)는 지금 보정을 바꾼다.

const SOURCE: Record<string, string> = { A: '체커보드', B: '자동 조정', initial: '처음 값' };
const localNow = () => {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};
const why = (e: unknown) => (e instanceof Error ? e.message : String(e));
const num = (v: string) => Number(v.replace(',', '.'));

export const HeightCalibPanel: React.FC<{ sn: string; heightEnabled: boolean }> = ({ sn, heightEnabled }) => {
  const [from, setFrom] = useState<'server' | 'zip'>('server');
  const [since, setSince] = useState(() => `${localNow().slice(0, 10)}T00:00`);
  const [zip, setZip] = useState<File | null>(null);
  const [square, setSquare] = useState('24.2');
  const [corners, setCorners] = useState('9x6');
  const [fixLens, setFixLens] = useState(true);
  const [fit, setFit] = useState<'tape' | 'base' | 'photo'>('tape');
  const [tape, setTape] = useState('58');
  const [base, setBase] = useState('36.5');
  const [view, setView] = useState<CalibView | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [result, setResult] = useState<CalibSample | null>(null);
  const [failure, setFailure] = useState<{ reason: string; log?: string } | null>(null);
  const [busy, setBusy] = useState<'run' | 'apply' | null>(null);
  const [progress, setProgress] = useState('');

  const load = useCallback(async () => {
    if (!sn) return;
    try {
      setView(await getCalib(sn));
      setLoadErr(null);
    } catch (e) {
      setLoadErr(`보정 이력을 불러오지 못했어요: ${why(e)}`);
    }
  }, [sn]);
  useEffect(() => { void load(); }, [load]);

  const rows = calibRows(view?.history ?? []);
  const current = view?.current ?? null;
  const now = rows.find((r) => r.id === current) ?? null;
  const squareMm = num(square) || 24.2;
  const realSquare = result ? realSquareMm(result, squareMm) : null;

  const run = async () => {
    setFailure(null);
    setResult(null);
    const body: CalibRunBody = { source: from === 'server' ? 'camera' : 'zip', square_mm: squareMm, board: corners.trim().toLowerCase(),
      keep_intrinsics: fixLens, fit };
    if (fit === 'tape') body.tape_cm = num(tape);
    if (fit === 'base') body.base_mm = num(base);
    if ((fit === 'tape' && !(body.tape_cm! > 1)) || (fit === 'base' && !(body.base_mm! > 1)) || !(squareMm > 1)) {
      setFailure({ reason: '숫자를 확인해 주세요(한 칸 크기 · 거리 · 간격)' });
      return;
    }
    setBusy('run');
    setProgress('시작하는 중…');
    try {
      if (from === 'server') {
        body.since = since;
      } else {
        if (!zip) throw new Error('체커보드 사진 ZIP 을 고르세요');
        setProgress('ZIP 올리는 중…');
        body.upload = (await postCalibUpload(sn, zip)).upload;
      }
      const job = await postCalibJob(sn, body);
      const done = await waitCellsJob<CalibRunResult>(sn, job.id, (j) => setProgress(`${j.message} · ${Math.round(j.elapsed)}초`), 2000);
      const r = done.result;
      if (done.status === 'error' || !r) {
        setFailure({ reason: done.error ?? '계산 실패' });
      } else if (!r.ok || !r.id) {
        setFailure({ reason: r.reason, log: r.log });
      } else {
        const image = r.rectified ? URL.createObjectURL(await getCalibRectifiedBlob(sn, r.id)) : '';
        setResult(toCalibSample(r, image));
      }
      await load(); // 이력에 새 줄(줄자 맞춤 1차 계산 포함)
    } catch (e) {
      setFailure({ reason: why(e) });
    } finally {
      setBusy(null);
      setProgress('');
    }
  };

  const apply = async (id: string, ask: boolean) => {
    if (ask && !window.confirm(`${calibWhen(id)} 보정으로 바꿀까요? 높이 계산이 이 보정을 쓰게 돼요.`)) return;
    setBusy('apply');
    try {
      setView(await postCalibApply(sn, id));
      if (result?.row.id === id) setResult(null);
      setFailure(null);
    } catch (e) {
      setFailure({ reason: why(e) });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="hc">
      <p className="hc-now">
        <b>지금 쓰는 보정</b>{' '}
        {now ? <>{calibWhen(now.id)} · 카메라 간격 {now.baseline ?? '-'}mm · 세로 어긋남 {now.dy ?? '-'}px</> : loadErr ?? (view ? '없음' : '불러오는 중…')}
        {!heightEnabled && <span>높이 모듈이 꺼져 있어 새 보정은 켠 뒤부터 쓰여요</span>}
      </p>

      <div className="hc-body">
        <section className="ce-card hc-form">
          <h4>1. 체커보드 사진</h4>
          <div className="ce-seg" role="radiogroup" aria-label="사진 가져오기">
            <button type="button" role="radio" aria-checked={from === 'server'} className={from === 'server' ? 'is-on' : ''} onClick={() => setFrom('server')}>큐브 카메라</button>
            <button type="button" role="radio" aria-checked={from === 'zip'} className={from === 'zip' ? 'is-on' : ''} onClick={() => setFrom('zip')}>ZIP 올리기</button>
          </div>
          {from === 'server' ? (
            <>
              <label className="hc-field">이 시각 이후 동시 촬영 사진
                <input type="datetime-local" value={since} onChange={(e) => setSince(e.target.value)} />
              </label>
              <button type="button" className="ce-btn" onClick={() => setSince(localNow())}><Clock3 aria-hidden="true" />지금부터 찍은 사진만 쓰기</button>
            </>
          ) : (
            <label className="hc-field">ZIP 파일(이름에 CL · CR 표시)
              <input type="file" accept=".zip" onChange={(e) => setZip(e.target.files?.[0] ?? null)} />
            </label>
          )}
          <p className="hc-note">보드를 트레이에 놓고 위치와 높이를 바꿔 가며 15~30쌍 찍어요. 30°쯤 기울인 사진도 섞어 주세요.{from === 'server' ? ' 사진은 카메라 점검의 동시 촬영으로 찍어요.' : ''}</p>
          <div className="hc-two">
            <label className="hc-field">한 칸 크기(mm)<input inputMode="decimal" value={square} onChange={(e) => setSquare(e.target.value)} /></label>
            <label className="hc-field">안쪽 모서리 수<input value={corners} onChange={(e) => setCorners(e.target.value)} /></label>
          </div>
          <label className="hc-check"><input type="checkbox" checked={fixLens} onChange={(e) => setFixLens(e.target.checked)} />렌즈 값 고정 <small>기울인 사진이 없으면 켜기</small></label>

          <h4>2. 거리 맞추기</h4>
          <div className="ce-seg hc-seg3" role="radiogroup" aria-label="거리 맞추기">
            {([['tape', '줄자'], ['base', '카메라 간격'], ['photo', '사진 그대로']] as const).map(([k, t]) => (
              <button key={k} type="button" role="radio" aria-checked={fit === k} className={fit === k ? 'is-on' : ''} onClick={() => setFit(k)}>{t}</button>
            ))}
          </div>
          {fit === 'tape' && <label className="hc-field">카메라에서 바닥까지(cm)<input inputMode="decimal" value={tape} onChange={(e) => setTape(e.target.value)} /></label>}
          {fit === 'base' && <label className="hc-field">두 카메라 간격(mm)<input inputMode="decimal" value={base} onChange={(e) => setBase(e.target.value)} /></label>}

          <button type="button" className="ce-btn is-main hc-run" disabled={!!busy || (from === 'zip' && !zip)} onClick={() => void run()}>
            <Play aria-hidden="true" />{busy === 'run' ? '계산하는 중…' : '보정 계산하기'}
          </button>
        </section>

        <section className="ce-card hc-result" aria-live="polite">
          <h4>3. 결과 확인</h4>
          {busy === 'run' ? (
            <div className="hc-empty">{progress}<br />사진 쌍이 많으면 몇 분 걸려요.</div>
          ) : failure ? (
            <>
              <p className="hc-warn">{failure.reason}</p>
              {failure.log && <details className="hc-note"><summary>계산 기록</summary><pre style={{ whiteSpace: 'pre-wrap', fontSize: 11 }}>{failure.log}</pre></details>}
            </>
          ) : !result ? (
            <div className="hc-empty">계산하면 결과가 여기에 나와요.<br />확인하고 적용하기 전에는 지금 보정이 바뀌지 않아요.</div>
          ) : (
            <>
              <p className="hc-ok"><Check aria-hidden="true" />계산 완료 · 아직 적용 전 <small>{result.seconds}초</small></p>
              <div className="hc-met">
                <div><small>세로 어긋남</small><b>{result.row.dy ?? '-'}px</b><small>2px 이하면 정상</small></div>
                <div><small>카메라 간격</small><b>{result.row.baseline ?? '-'}mm</b><small>지금 {now?.baseline ?? '-'}mm</small></div>
                <div><small>바닥 거리</small><b>{result.floorCm ?? '-'}cm</b><small>{fit === 'tape' ? '줄자 값에 맞춤' : '가장 먼 보드'}</small></div>
                <div><small>사용한 사진</small><b>{result.pairs}쌍</b><small>{result.boards.length ? `보드 거리 ${Math.min(...result.boards)}~${Math.max(...result.boards)}cm` : ''}</small></div>
              </div>
              {realSquare !== null && Math.abs(realSquare / squareMm - 1) > 0.02 && (
                <p className="hc-warn">줄자 거리대로면 보드 한 칸이 약 {realSquare.toFixed(1)}mm예요(입력 {squareMm}mm). 적용하기 전에 한 칸 크기와 줄자 거리를 다시 재 보세요.</p>
              )}
              {result.image && <img src={result.image} alt="두 카메라 사진을 나란히 맞춘 확인 그림" />}
              <p className="hc-note">두 사진에서 같은 모서리가 같은 가로선에 오면 맞는 거예요.</p>
              <div className="hc-act">
                <button type="button" className="ce-btn is-main" disabled={!!busy} onClick={() => void apply(result.row.id, false)}>이 보정 적용</button>
                <button type="button" className="ce-btn" disabled={!!busy} onClick={() => setResult(null)}>버리기</button>
              </div>
              <p className="hc-note">버려도 이 계산은 아래 이력에 남아요(적용하지 않은 채로).</p>
            </>
          )}
        </section>
      </div>

      <section className="ce-card">
        <h4>보정 이력</h4>
        <div className="hc-scroll">
          <table className="hc-table">
            <thead><tr><th>날짜</th><th>방법</th><th>카메라 간격</th><th>세로 어긋남</th><th>설명</th><th aria-label="되돌리기" /></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className={r.id === current ? 'is-now' : ''}>
                  <td title={r.id}>{calibWhen(r.id)}</td><td>{SOURCE[r.source] ?? r.source}</td><td>{r.baseline ?? '-'}mm</td><td>{r.dy ?? '-'}px</td><td>{r.note}</td>
                  <td>{r.id === current ? <b>사용 중</b> : (
                    <button type="button" className="hc-back" disabled={!!busy} onClick={() => void apply(r.id, true)}><RotateCcw aria-hidden="true" />이 보정 쓰기</button>
                  )}</td>
                </tr>
              ))}
              {!rows.length && <tr><td colSpan={6}>{loadErr ?? '이력이 없어요'}</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
};
