import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Play, RefreshCw } from 'lucide-react';
import {
  BackendError, getLabImageBlob, getLabRun, getSnapshotPairs, postLabRun,
  type LabRun, type SnapshotPair,
} from '../lib/backend';

// 2026-12-04 카메라 점검 '이미지 처리' (api 0.9.20).
// 사용자 결정: 동시 촬영 쌍을 골라 작물 분석 파이프라인을 돌리고, 카메라별 생장 그림 · 잎 판정 그림과 칸별 판정 표를 보여 준다.
// Gemini 는 돌릴 때 고른다. 실행은 네이버 호스트 실행 서비스(crop-lab)가 하고, 이 화면은 3초마다 상태를 본다.

const POLL_MS = 3000;
const IMAGE_ORDER = ['growth_CL', 'growth_CR', 'disease_CL', 'disease_CR'] as const;
const KIND: Record<string, string> = { growth: '생장', disease: '잎 판정' };

function fmtTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('ko-KR', { hour12: false });
}

function errText(e: unknown): string {
  return e instanceof BackendError ? `${e.message} (HTTP ${e.status})` : e instanceof Error ? e.message : String(e);
}

const pairKey = (p: SnapshotPair) => `${p.date}/${p.pair_id}`;

export const CropLabPanel: React.FC<{ cube: string; canControl: boolean; reloadKey: number }> = ({ cube, canControl, reloadKey }) => {
  const [pairs, setPairs] = useState<SnapshotPair[]>([]);
  const [sel, setSel] = useState<string>('');
  const [gemini, setGemini] = useState(false);
  const [run, setRun] = useState<LabRun | null>(null);
  const [msg, setMsg] = useState('');
  const [starting, setStarting] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [images, setImages] = useState<Record<string, string>>({});
  const imagesRef = useRef(images);
  imagesRef.current = images;

  const loadPairs = useCallback(async () => {
    if (!cube) return;
    try {
      const r = await getSnapshotPairs(cube, 30);
      setPairs(r.pairs);
      setSel((prev) => (r.pairs.some((p) => pairKey(p) === prev) ? prev : r.pairs[0] ? pairKey(r.pairs[0]) : ''));
    } catch (e) {
      setPairs([]);
      setMsg(errText(e));
    }
  }, [cube]);

  useEffect(() => {
    void loadPairs();
  }, [loadPairs, reloadKey]);

  useEffect(() => () => {
    for (const u of Object.values<string>(imagesRef.current)) URL.revokeObjectURL(u);
  }, []);

  const running = run?.state === 'running';

  // 진행 중이면 3초마다 상태를 보고, 끝나면 결과 그림을 받는다
  useEffect(() => {
    if (!run || !running) return;
    const t = window.setInterval(async () => {
      setNow(Date.now());
      try {
        const r = await getLabRun(cube, run.job);
        if (r.state === 'running') return;
        setRun(r);
        if (r.state === 'done' && r.result) {
          const next: Record<string, string> = {};
          for (const name of r.result.images) {
            try {
              next[name] = URL.createObjectURL(await getLabImageBlob(cube, r.job, name));
            } catch {
              // 그림 하나를 못 받아도 나머지는 보인다
            }
          }
          for (const u of Object.values<string>(imagesRef.current)) URL.revokeObjectURL(u);
          setImages(next);
        }
      } catch (e) {
        setMsg(errText(e));
      }
    }, POLL_MS);
    return () => window.clearInterval(t);
  }, [cube, run, running]);

  const start = async () => {
    const p = pairs.find((x) => pairKey(x) === sel);
    if (!p) return;
    setStarting(true);
    setMsg('');
    try {
      const r = await postLabRun(cube, p.date, p.pair_id, gemini);
      for (const u of Object.values<string>(imagesRef.current)) URL.revokeObjectURL(u);
      setImages({});
      setNow(Date.now());
      setRun({ job: r.job, state: 'running', pair: pairKey(p), gemini, started: Date.now() / 1000, finished: null, serials: {}, error: null, log_tail: null });
    } catch (e) {
      setMsg(errText(e));
    } finally {
      setStarting(false);
    }
  };

  const camLabel = (cam: string) => (run?.serials?.[cam] ? `${run.serials[cam]} (${cam})` : cam);
  const elapsed = run?.started ? Math.max(0, Math.round((running ? now / 1000 : (run.finished ?? now / 1000)) - run.started)) : 0;
  const res = run?.state === 'done' ? run.result : undefined;

  return (
    <section className="panel p-5 space-y-3 text-sm" aria-labelledby="crop-lab-title">
      <h3 id="crop-lab-title" className="text-sm font-semibold text-ink-strong">이미지 처리 (동시 촬영 쌍)</h3>
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-2 min-w-0">
          <span className="text-ink-muted">쌍</span>
          <select value={sel} onChange={(e) => setSel(e.target.value)} aria-label="동시 촬영 쌍" disabled={pairs.length === 0}>
            {pairs.length === 0 && <option value="">동시 촬영 쌍 없음</option>}
            {pairs.map((p) => (
              <option key={pairKey(p)} value={pairKey(p)}>
                {fmtTime(p.taken_at)} · {p.pair_id}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => void loadPairs()} aria-label="동시 촬영 쌍 다시 불러오기">
          <RefreshCw className="w-4 h-4" aria-hidden="true" />
        </button>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={gemini} onChange={(e) => setGemini(e.target.checked)} disabled={running} />
          <span>Gemini 검수 포함</span>
        </label>
        <button type="button" className="btn btn-primary btn-sm" onClick={() => void start()}
          disabled={!sel || running || starting || !canControl}>
          <Play className="w-4 h-4" aria-hidden="true" />
          <span>{running ? `처리 중… ${elapsed}초` : starting ? '시작하는 중…' : '이미지 처리 돌리기'}</span>
        </button>
      </div>
      {!canControl && <p className="text-xs text-ink-muted">이미지 처리는 소유자만 돌릴 수 있습니다.</p>}
      {msg && <p className="cam-log">{msg}</p>}
      {run && (
        <p className="cam-log">
          {running && `처리 중 · ${elapsed}초 · 쌍 ${run.pair} · Gemini ${run.gemini ? '켬' : '끔'}`}
          {run.state === 'error' && `실패 · ${run.error ?? ''} · 쌍 ${run.pair}`}
          {res && `결과: ${res.status_label ?? '—'} · ${res.elapsed_s != null ? `${Math.round(res.elapsed_s)}초` : `${elapsed}초`} · 쌍 ${run.pair} · Gemini ${run.gemini ? '켬' : '끔'}`}
        </p>
      )}
      {run?.state === 'error' && run.log_tail && (
        <pre className="text-xs whitespace-pre-wrap break-all bg-inset rounded p-2 max-h-48 overflow-auto">{run.log_tail}</pre>
      )}
      {res && res.warnings.length > 0 && (
        <ul className="text-xs text-ink-muted list-disc pl-5">
          {res.warnings.map((w) => <li key={w}>{w}</li>)}
        </ul>
      )}
      {res && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {IMAGE_ORDER.filter((name) => res.images.includes(name)).map((name) => {
            const [kind, cam] = name.split('_');
            return (
              <figure key={name} className="flex flex-col gap-1">
                {images[name]
                  ? <img src={images[name]} alt={`${KIND[kind]} 결과 ${camLabel(cam)}`} className="w-full rounded" />
                  : <div className="h-24 rounded bg-inset flex items-center justify-center text-ink-muted">불러오는 중…</div>}
                <figcaption className="text-xs text-ink-muted">{KIND[kind]} · {camLabel(cam)}</figcaption>
              </figure>
            );
          })}
        </div>
      )}
      {res && res.cells.length > 0 && (
        <div className="overflow-x-auto">
          <table className="table" aria-label="칸별 판정">
            <thead>
              <tr>
                <th scope="col">칸</th>
                <th scope="col">생장 단계</th>
                <th scope="col">잎 (정상 · 이상 · 보류)</th>
                <th scope="col">판정</th>
              </tr>
            </thead>
            <tbody>
              {res.cells.map((c) => (
                <tr key={c.cell}>
                  <td className="font-mono">{c.cell}</td>
                  <td>{c.present ? (c.stage ?? '—') : '—'}</td>
                  <td>{c.present ? `${c.leaves.FRESH ?? 0} · ${c.leaves.ANOMALY ?? 0} · ${c.leaves.UNKNOWN ?? 0}` : '—'}</td>
                  <td>{c.status_label ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
};
