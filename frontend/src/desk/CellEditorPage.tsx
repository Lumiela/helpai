import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Camera, RefreshCw, Ruler, Save, Sparkles, Wand2 } from 'lucide-react';
import type { ZoneConfig } from '../types/smartfarm';
import {
  BackendError, getCameras, getCells, getSnapshotBlob, getSnapshots, postCellsAutofit, postCellsRefine, putCells, waitCellsJob,
  type CellCam, type CellFitResult, type CellHoles, type CellSettings, type HolePt, type PhotoRef,
} from '../lib/backend';
import { CAMS, changedCams, movedCount, plantsChanged } from '../lib/cells';
import { HeightCalibPanel } from './HeightCalibPanel';

// 2026-12-02 미리보기: '칸 판별기 및 높이 모듈 설정'(팀 시안 cell_editor_theme_candidates_v2 의 A 포레스트 라이트)을
// 대시보드 개발자 메뉴 페이지로.
// 2026-12-03 서버 연결(api 0.9.17 /cubes/<큐브>/cells, 설명은 api/cells-api.md): 값은 api 가 Supabase 에 큐브별로 저장한다.
//   자동 찾기 · AI 다듬기는 화면의 구멍만 바꾸고(저장 안 함), 저장 버튼으로 저장한다. 높이 스위치는 누르면 바로 저장.
//   다른 곳에서 먼저 저장했으면(409) '다시 읽기' 로 서버 값을 다시 받는다.

type Cam = CellCam;
type Pt = HolePt;
type Photo = { url: string; ref: PhotoRef };
type Msg = { kind: 'ok' | 'err' | 'info'; text: string } | null;

async function camPhoto(sn: string, cam: Cam): Promise<Photo | null> {
  try {
    const cams = (await getCameras()).filter((c) => c.cube === sn);
    const pick = cams.find((c) => c.sn.toUpperCase().endsWith(cam === 'CL' ? '-C1' : '-C2')) ?? (cam === 'CL' ? cams[0] : cams[1]);
    if (!pick) return null;
    const row = (await getSnapshots(sn, { cam: pick.sn, limit: 1 })).rows[0];
    if (!row) return null;
    return { url: URL.createObjectURL(await getSnapshotBlob(sn, row.camera, row.date, row.file)), ref: { date: row.date, file: row.file } };
  } catch {
    return null;
  }
}

const why = (e: unknown) => (e instanceof Error ? e.message : String(e));

export const CellEditorPage: React.FC<{ zones: ZoneConfig[]; photoOverride?: Partial<Record<Cam, string>> }> = ({ zones, photoOverride }) => {
  const [tab, setTab] = useState<'cells' | 'height'>('cells');
  const zone = zones[0] ?? null;
  const sn = zone?.id ?? '';
  const [cam, setCam] = useState<Cam>('CL');
  const [saved, setSaved] = useState<CellSettings | null>(null); // 서버에 저장된 값
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [holes, setHoles] = useState<Record<Cam, CellHoles>>({ CL: {}, CR: {} });
  const [plants, setPlants] = useState<string[][]>([]);
  const [photos, setPhotos] = useState<Partial<Record<Cam, Photo | null>>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const [conflict, setConflict] = useState(false);
  const drag = useRef<{ id: string; box: DOMRect } | null>(null);
  const other: Cam = cam === 'CL' ? 'CR' : 'CL';

  const load = useCallback(async () => {
    if (!sn) return;
    setLoadErr(null);
    try {
      const s = await getCells(sn);
      setSaved(s);
      setHoles(s.holes);
      setPlants(s.plants);
      setConflict(false);
    } catch (e) {
      setSaved(null);
      setLoadErr(e instanceof BackendError && e.status === 404
        ? '이 큐브의 칸 설정이 아직 서버에 없어요. 서버 담당자에게 처음 값을 넣어 달라고 하세요.'
        : `칸 설정을 불러오지 못했어요: ${why(e)}`);
    }
  }, [sn]);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    if (!zone) return;
    let alive = true;
    for (const c of CAMS) {
      if (photoOverride?.[c]) { setPhotos((p) => ({ ...p, [c]: { url: photoOverride[c]!, ref: { date: '', file: '' } } })); continue; }
      void camPhoto(zone.id, c).then((u) => { if (alive) setPhotos((p) => ({ ...p, [c]: u })); });
    }
    return () => { alive = false; };
  }, [zone?.id, photoOverride]);

  const cells = saved?.cells ?? [];
  const changed = useMemo(() => (saved ? plantsChanged(saved.plants, plants) : 0), [saved, plants]);
  const plantCount = plants.flat().filter((v) => v === 'O').length;
  const moved = useMemo(() => (saved ? movedCount(saved.holes, holes) : 0), [saved, holes]);

  // 서버 오류 → 안내. 409 는 '다시 읽기' 버튼을 함께 보여 준다.
  const fail = (e: unknown) => {
    if (e instanceof BackendError && e.status === 409) setConflict(true);
    setMsg({ kind: 'err', text: why(e) });
  };

  const save = async (what: 'holes' | 'plants') => {
    if (!saved) return;
    setBusy(what);
    setMsg(null);
    try {
      const cams = changedCams(saved.holes, holes);
      const body = what === 'holes'
        ? { version: saved.version, holes: Object.fromEntries(cams.map((c) => [c, holes[c]])), note: '칸 · 높이 설정 화면' }
        : { version: saved.version, plants, note: '칸 · 높이 설정 화면' };
      const r = await putCells(sn, body);
      setSaved(r.settings);
      if (what === 'holes') setHoles(r.settings.holes);
      else setPlants(r.settings.plants);
      setMsg({ kind: 'ok', text: r.changed.length ? `저장했어요 (버전 ${r.settings.version})` : '바뀐 것이 없어 저장하지 않았어요' });
    } catch (e) {
      fail(e);
    } finally {
      setBusy(null);
    }
  };

  const toggleHeight = async () => {
    if (!saved) return;
    setBusy('height');
    setMsg(null);
    try {
      const r = await putCells(sn, { version: saved.version, height_enabled: !saved.height_enabled, note: '칸 · 높이 설정 화면' });
      setSaved(r.settings);
      setMsg({ kind: 'ok', text: `높이 계산을 ${r.settings.height_enabled ? '켰어요' : '껐어요'} (버전 ${r.settings.version})` });
    } catch (e) {
      fail(e);
    } finally {
      setBusy(null);
    }
  };

  // 자동 찾기 · AI 다듬기: 화면에 보이는 사진으로 계산 → 지금 카메라의 구멍만 바꿈(저장 안 함)
  const fit = async (kind: 'autofit' | 'refine') => {
    if (!saved) return;
    if (kind === 'refine' && !window.confirm('AI로 다듬기는 요금이 드는 작업이에요(카메라마다 AI 요청 3번). 진행할까요?')) return;
    const c = cam;
    setBusy(kind);
    setMsg({ kind: 'info', text: kind === 'autofit' ? `${c} 밝기로 찾는 중…` : `${c} AI가 후보를 고르는 중… (1~2분)` });
    try {
      const ref = photos[c]?.ref;
      const body = { cam: c, holes: holes[c], ...(ref && ref.file ? { photo: ref } : {}) };
      const job = await (kind === 'autofit' ? postCellsAutofit(sn, body) : postCellsRefine(sn, body));
      const done = await waitCellsJob<CellFitResult>(sn, job.id, (j) => setMsg({ kind: 'info', text: `${j.message} · ${j.elapsed}초` }));
      if (done.status === 'error' || !done.result) throw new Error(done.error ?? '계산 실패');
      const r = done.result;
      if (!r.holes) throw new Error(r.reason || '구멍을 찾지 못했어요');
      setHoles((h) => ({ ...h, [c]: r.holes! }));
      setMsg(kind === 'autofit'
        ? { kind: r.ok ? 'ok' : 'info', text: r.ok ? `${c} 구멍을 찾았어요(점수 ${r.score}). 확인한 뒤 저장하세요` : `${c} 결과가 확실하지 않아요(${r.reason}). 원을 확인하고 고친 뒤 저장하세요` }
        : { kind: 'ok', text: `${c} AI가 다듬었어요${(r.hints ?? []).filter((x) => x && x !== 'none').length ? ` · ${(r.hints ?? []).filter((x) => x && x !== 'none').join(' / ')}` : ''}. 확인한 뒤 저장하세요` });
    } catch (e) {
      fail(e);
    } finally {
      setBusy(null);
    }
  };

  const onDown = (id: string) => (e: React.PointerEvent) => {
    const box = (e.currentTarget.parentElement as HTMLElement).getBoundingClientRect();
    drag.current = { id, box };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };
  const onMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const x = Math.min(1, Math.max(0, (e.clientX - d.box.left) / d.box.width));
    const y = Math.min(1, Math.max(0, (e.clientY - d.box.top) / d.box.height));
    if (e.shiftKey) {
      // Shift: 격자 전체를 함께 옮긴다
      const [ox, oy] = holes[cam][d.id];
      const dx = x - ox, dy = y - oy;
      setHoles((h) => ({ ...h, [cam]: Object.fromEntries(Object.entries<Pt>(h[cam]).map(([k, [hx, hy]]) => [k, [hx + dx, hy + dy] as Pt])) }));
    } else {
      setHoles((h) => ({ ...h, [cam]: { ...h[cam], [d.id]: [x, y] } }));
    }
  };
  const onUp = () => { drag.current = null; };

  const cellOf = (id: string) => { const m = /R(\d)C(\d)/.exec(id)!; return { r: Number(m[1]) - 1, c: Number(m[2]) - 1 }; };
  const toggle = (id: string) => {
    const { r, c } = cellOf(id);
    setPlants((p) => p.map((row, i) => (i !== r ? row : row.map((v, j) => (j !== c ? v : v === 'O' ? 'X' : 'O')))));
  };

  if (!zone) return <p className="panel p-6 text-sm text-ink-muted">연결된 큐브가 없어요.</p>;
  const rowsCols = saved ? `트레이 ${saved.rows}행 × ${saved.cols}열` : '트레이';

  return (
    <section className="ce" aria-labelledby="ce-title">
      <div className="ce-head">
        <div>
          <h2 id="ce-title">칸 · 높이 설정</h2>
          <small>{zone.code} · {tab === 'cells' ? `${rowsCols} · 사진 위 원을 끌어 구멍 위치를 맞추고, 칸을 눌러 식물 있음/없음을 바꿔요` : '체커보드 사진으로 두 카메라의 높이 계산을 다시 맞춰요'}</small>
        </div>
        <span className="ce-tag" title={saved?.updated_at ? `마지막 저장 ${new Date(saved.updated_at * 1000).toLocaleString('ko-KR')}${saved.updated_by ? ` · ${saved.updated_by}` : ''}` : undefined}>
          {saved ? `서버 저장 · 버전 ${saved.version}` : loadErr ? '서버 값 없음' : '불러오는 중'}
        </span>
      </div>

      <div className="ce-seg ce-tabs" role="tablist" aria-label="설정 종류">
        <button type="button" role="tab" aria-selected={tab === 'cells'} className={tab === 'cells' ? 'is-on' : ''} onClick={() => setTab('cells')}>칸 설정</button>
        <button type="button" role="tab" aria-selected={tab === 'height'} className={tab === 'height' ? 'is-on' : ''} onClick={() => setTab('height')}>높이 보정</button>
      </div>

      {(loadErr || msg) && (
        <p className={loadErr || msg?.kind === 'err' ? 'hc-warn ce-msg' : 'ce-note ce-msg'} role="status">
          {loadErr ?? msg?.text}
          {(conflict || loadErr) && (
            <button type="button" className="ce-btn ce-reload" onClick={() => { setMsg(null); void load(); }}>
              <RefreshCw aria-hidden="true" />다시 읽기
            </button>
          )}
        </p>
      )}

      {tab === 'height' && <HeightCalibPanel sn={sn} heightEnabled={Boolean(saved?.height_enabled)} />}
      <div className="ce-body" hidden={tab !== 'cells' || !saved}>
        {/* 왼쪽: 사진 · 카메라 · 자동 맞추기 */}
        <aside className="ce-side">
          <h4>편집할 카메라</h4>
          <div className="ce-seg" role="radiogroup" aria-label="편집할 카메라">
            {CAMS.map((c) => (
              <button key={c} type="button" role="radio" aria-checked={cam === c} className={cam === c ? 'is-on' : ''} onClick={() => setCam(c)}>
                <Camera aria-hidden="true" />{c === 'CL' ? '왼쪽 CL' : '오른쪽 CR'}
              </button>
            ))}
          </div>
          <h4>구멍 위치</h4>
          <p className="ce-note">원 하나를 끌면 그 구멍만, <b>Shift</b> 를 누른 채 끌면 격자 전체가 움직여요.</p>
          <p className="ce-note">옮긴 구멍 <b>{moved}</b>개</p>
          <button type="button" className="ce-btn" onClick={() => saved && setHoles(saved.holes)} disabled={moved === 0 || !!busy}>처음 위치로</button>
          <h4>자동으로 맞추기</h4>
          <button type="button" className="ce-btn is-main" disabled={!!busy || !saved} onClick={() => void fit('autofit')}
            title="지금 사진의 밝기로 트레이 격자를 찾아요(요금 없음, 저장 안 함)"><Wand2 aria-hidden="true" />밝기로 자동 찾기</button>
          <button type="button" className="ce-btn" disabled={!!busy || !saved} onClick={() => void fit('refine')}
            title="AI가 격자 후보를 골라 다듬어요(요금, 저장 안 함)"><Sparkles aria-hidden="true" />AI로 다듬기</button>
        </aside>

        {/* 가운데: 사진 + 구멍 원 */}
        <div className="ce-main">
          <div className="ce-photo" onPointerMove={onMove} onPointerUp={onUp} onPointerLeave={onUp}>
            {photos[cam] ? <img src={photos[cam]!.url} alt={`${cam} 카메라 사진`} draggable={false} /> : <div className="ce-nophoto">{photos[cam] === null ? `${cam} 사진 없음` : '사진을 불러오는 중…'}</div>}
            {cells.map((id) => {
              const p = holes[cam]?.[id];
              if (!p) return null;
              const [x, y] = p;
              const { r, c } = cellOf(id);
              const on = plants[r]?.[c] === 'O';
              return (
                <button key={id} type="button" className={`ce-ring ${on ? 'is-plant' : ''}`} style={{ left: `${x * 100}%`, top: `${y * 100}%` }}
                  onPointerDown={onDown(id)} aria-label={`${id} 구멍 위치(끌어서 옮기기)`}>
                  <span>{id}</span>
                </button>
              );
            })}
          </div>
          <div className="ce-other">
            {photos[other] ? <img src={photos[other]!.url} alt={`${other} 카메라 사진`} /> : <span>{other} 사진</span>}
            <small>{other} 사진 (보기만) · 위에서 카메라를 바꾸면 편집</small>
          </div>
        </div>

        {/* 오른쪽: 칸 표 · 저장 · 높이 모듈 */}
        <aside className="ce-right">
          <section className="ce-card">
            <h4>트레이 칸 <small>누르면 식물 있음/없음</small></h4>
            <div className="ce-tiles" style={saved ? { gridTemplateColumns: `repeat(${saved.cols}, 1fr)` } : undefined}>
              {cells.map((id) => {
                const { r, c } = cellOf(id);
                const on = plants[r]?.[c] === 'O';
                const diff = saved ? plants[r]?.[c] !== saved.plants[r]?.[c] : false;
                return (
                  <button key={id} type="button" className={`ce-tile ${on ? 'is-plant' : ''} ${diff ? 'is-diff' : ''}`} onClick={() => toggle(id)} aria-pressed={on}>
                    <b>{id}</b><small>{on ? '식물' : '빈 칸'}</small>
                  </button>
                );
              })}
            </div>
            <div className="ce-met">
              <div><small>식물 칸</small><b>{plantCount}</b></div>
              <div><small>바뀐 칸</small><b>{changed}</b></div>
              <div className={changed || moved ? 'is-warn' : ''}><small>저장 안 한 변경</small><b>{changed + moved ? '있음' : '없음'}</b></div>
            </div>
          </section>
          <section className="ce-card">
            <h4>저장</h4>
            <button type="button" className="ce-btn is-main" disabled={!saved || moved === 0 || !!busy} onClick={() => void save('holes')}>
              <Save aria-hidden="true" />{busy === 'holes' ? '저장하는 중…' : '구멍 위치 저장'}
            </button>
            <button type="button" className="ce-btn" disabled={!saved || changed === 0 || !!busy} onClick={() => void save('plants')}>
              {busy === 'plants' ? '저장하는 중…' : '식물 위치 표 저장'}
            </button>
          </section>
          <section className="ce-card">
            <h4><Ruler aria-hidden="true" />높이 모듈</h4>
            <label className="ce-switch">
              <button type="button" role="switch" aria-checked={Boolean(saved?.height_enabled)} disabled={!saved || !!busy}
                className={`dk-switch ${saved?.height_enabled ? 'is-on' : ''}`} onClick={() => void toggleHeight()}><span aria-hidden="true" /></button>
              높이 계산 {saved?.height_enabled ? '켜짐' : '꺼짐'}
            </label>
            <p className="ce-note">누르면 바로 저장돼요. 끄면 보고서에 '높이 끔'으로 나와요.</p>
          </section>
        </aside>
      </div>
    </section>
  );
};
