import { useCallback, useEffect, useState } from 'react';
import {
  getMockInfo, getMockSensors, postMockMode, postMockSensors,
  type MockMode, type MockSensorCube, type MockSensorKey,
} from '../lib/backend';

// 시뮬레이션 단추 (2026-12-04, AWS 서버를 가짜 api 로 운영).
//   사용자 "화면에 전환 단추 추가" → 상황(정상 · 주의 · 범위 이탈 · 통신 끊김)
//   사용자 "시뮬레이션 기능은 큐브의 센서값을 직접 조작해서 자동 제어가 작동하는지, 맞는 알림이 오는지도 확인되도록"
//     → 센서 값 직접 바꾸기(온도 · 습도 · 토양 수분 · 조도). 상황을 고르면 직접 바꾼 값은 풀린다(가짜 api).
// api /health 에 mock 칸이 있을 때(가짜 api)만 보인다. 실제 api 에는 그 칸이 없어 아무것도 그리지 않는다.
// 상황·센서 값은 방문자(브라우저)마다 따로다(가짜 api MOCK_SESSIONS=cookie).
const LABEL: Record<MockMode, string> = { ok: '정상', warn: '주의', critical: '범위 이탈', offline: '통신 끊김' };
const SENSORS: { key: MockSensorKey; name: string; unit: string; step: string; digits: number }[] = [
  { key: 'temperature', name: '온도', unit: '°C', step: '0.1', digits: 1 },
  { key: 'humidity', name: '습도', unit: '%', step: '0.1', digits: 1 },
  { key: 'moisture_pct', name: '토양 수분', unit: '%', step: '0.1', digits: 1 },
  { key: 'lux', name: '조도', unit: 'lx', step: '1', digits: 0 },
];
const fmt = (v: number, digits: number) => (digits === 0 ? Math.round(v).toLocaleString('ko-KR') : v.toFixed(digits));

export function MockScenarioBar() {
  const [mode, setMode] = useState<MockMode | null>(null);
  const [modes, setModes] = useState<MockMode[]>([]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [cubes, setCubes] = useState<MockSensorCube[]>([]);
  const [sn, setSn] = useState<string>('');
  const [draft, setDraft] = useState<Partial<Record<MockSensorKey, string>>>({});
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    getMockInfo()
      .then((m) => {
        if (alive && m) {
          setMode(m.mode);
          setModes(m.modes);
        }
      })
      .catch(() => { /* 실제 api 이거나 연결 안 됨 — 그리지 않는다 */ });
    return () => { alive = false; };
  }, []);

  const loadSensors = useCallback(() => {
    getMockSensors()
      .then((r) => {
        setCubes(r.cubes);
        setSn((cur) => (r.cubes.some((c) => c.sn === cur) ? cur : r.cubes[0]?.sn ?? ''));
      })
      .catch(() => { /* 다음 번에 다시 */ });
  }, []);

  // 펼쳐져 있는 동안 지금 값을 3초마다
  useEffect(() => {
    if (!open || !mode) return;
    loadSensors();
    const timer = setInterval(loadSensors, 3000);
    return () => clearInterval(timer);
  }, [open, mode, loadSensors]);

  if (!mode) return null;

  const pick = async (m: MockMode) => {
    setBusy(true);
    setError(null);
    try {
      const r = await postMockMode(m);
      setMode(r.mode);
      setDraft({});
      loadSensors();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const send = async (body: Partial<Record<MockSensorKey, number | null>>) => {
    if (!sn) return;
    setBusy(true);
    setError(null);
    try {
      const r = await postMockSensors(sn, body);
      setCubes((list) => list.map((c) => (c.sn === r.sn ? r : c)));
      setDraft({});
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const apply = () => {
    const body: Partial<Record<MockSensorKey, number>> = {};
    for (const s of SENSORS) {
      const text = draft[s.key]?.trim();
      if (text) body[s.key] = Number(text);
    }
    if (Object.keys(body).length) void send(body);
  };

  const cube = cubes.find((c) => c.sn === sn) ?? null;
  const anySet = cube ? SENSORS.some((s) => cube.set[s.key] !== null) : false;
  const anyDraft = SENSORS.some((s) => draft[s.key]?.trim());

  return (
    // 좁은 화면(모바일 앱)은 아래 탭 막대 위에, 넓은 화면(웹)은 왼쪽 메뉴 막대 오른쪽에 띄운다
    <div className="fixed bottom-[7.5rem] left-3 z-[60] flex flex-col items-start gap-2 text-xs md:bottom-3 md:left-24" aria-label="시뮬레이션">
      {open && (
        <div className="panel flex w-72 max-w-[calc(100vw-1.5rem)] flex-col gap-2 p-3 shadow-lg">
          <p className="text-ink-muted">시뮬레이션 상황</p>
          <div className="grid grid-cols-2 gap-1" role="radiogroup" aria-label="시뮬레이션 상황">
            {modes.map((m) => (
              <button
                key={m}
                type="button"
                role="radio"
                aria-checked={m === mode}
                disabled={busy}
                onClick={() => void pick(m)}
                className={`btn btn-sm ${m === mode ? 'btn-primary' : 'btn-secondary'}`}
              >
                {LABEL[m]}
              </button>
            ))}
          </div>

          <div className="mt-1 flex items-center justify-between gap-2">
            <p className="text-ink-muted">센서 값 직접 바꾸기</p>
            {cubes.length > 1 && (
              <select value={sn} onChange={(e) => { setSn(e.target.value); setDraft({}); }} className="text-xs" aria-label="큐브">
                {cubes.map((c) => <option key={c.sn} value={c.sn}>{c.sn}</option>)}
              </select>
            )}
          </div>
          {cube ? (
            <form
              className="flex flex-col gap-1"
              onSubmit={(e) => { e.preventDefault(); apply(); }}
            >
              {SENSORS.map((s) => (
                <label key={s.key} className="grid grid-cols-[4.5rem_1fr_5.5rem] items-center gap-1">
                  <span>{s.name}</span>
                  <span className="text-ink-muted">
                    지금 {fmt(cube.values[s.key], s.digits)}{s.unit}
                    {cube.set[s.key] !== null && <span className="text-heat"> · 직접</span>}
                  </span>
                  <span className="flex items-center gap-1">
                    <input
                      type="number"
                      inputMode="decimal"
                      step={s.step}
                      value={draft[s.key] ?? ''}
                      onChange={(e) => setDraft((d) => ({ ...d, [s.key]: e.target.value }))}
                      className="w-full px-1 py-0.5 text-xs"
                      aria-label={`${s.name} 바꿀 값`}
                    />
                    <span className="w-5 text-ink-muted">{s.unit}</span>
                  </span>
                </label>
              ))}
              <div className="mt-1 flex gap-1">
                <button type="submit" disabled={busy || !anyDraft} className="btn btn-sm btn-primary flex-1">적용</button>
                <button
                  type="button"
                  disabled={busy || !anySet}
                  onClick={() => void send({ temperature: null, humidity: null, moisture_pct: null, lux: null })}
                  className="btn btn-sm btn-secondary flex-1"
                >
                  원래대로
                </button>
              </div>
            </form>
          ) : (
            <p className="text-ink-muted">{mode === 'offline' ? '통신 끊김 상황에서는 바꿀 수 없어요' : '큐브 값을 읽는 중…'}</p>
          )}
          {error && <p className="text-danger" role="alert">{error}</p>}
        </div>
      )}
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="panel rounded-full px-3 py-1.5 shadow-md text-ink"
      >
        시뮬레이션 · {LABEL[mode]}{cube && SENSORS.some((s) => cube.set[s.key] !== null) ? ' · 센서 직접' : ''}
      </button>
    </div>
  );
}
