import { useEffect, useState } from 'react';
import { getMockInfo, postMockMode, type MockMode } from '../lib/backend';

// 시뮬레이션 상황 단추 (2026-12-04, 사용자 "화면에 전환 단추 추가" — AWS 서버를 가짜 api 로 운영).
// api /health 에 mock 칸이 있을 때(가짜 api)만 보인다. 실제 api 에는 그 칸이 없어 아무것도 그리지 않는다.
// 상황은 방문자(브라우저)마다 따로다(가짜 api MOCK_SESSIONS=cookie).
const LABEL: Record<MockMode, string> = { ok: '정상', warn: '주의', critical: '범위 이탈', offline: '통신 끊김' };

export function MockScenarioBar() {
  const [mode, setMode] = useState<MockMode | null>(null);
  const [modes, setModes] = useState<MockMode[]>([]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);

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

  if (!mode) return null;

  const pick = async (m: MockMode) => {
    setBusy(true);
    try {
      const r = await postMockMode(m);
      setMode(r.mode);
      setOpen(false);
    } catch {
      /* 바꾸지 못하면 지금 상황 그대로 */
    } finally {
      setBusy(false);
    }
  };

  return (
    // 좁은 화면(모바일 앱)은 아래 탭 막대 위에, 넓은 화면(웹)은 왼쪽 메뉴 막대 오른쪽에 띄운다
    <div className="fixed bottom-[7.5rem] left-3 z-[60] flex flex-col items-start gap-2 text-xs md:bottom-3 md:left-24" aria-label="시뮬레이션 상황">
      {open && (
        <div className="panel flex flex-col gap-1 p-2 shadow-lg" role="menu">
          <p className="px-1 pb-1 text-ink-muted">시뮬레이션 상황</p>
          {modes.map((m) => (
            <button
              key={m}
              type="button"
              role="menuitemradio"
              aria-checked={m === mode}
              disabled={busy}
              onClick={() => void pick(m)}
              className={`btn btn-sm justify-start ${m === mode ? 'btn-primary' : 'btn-secondary'}`}
            >
              {LABEL[m]}
            </button>
          ))}
        </div>
      )}
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="panel rounded-full px-3 py-1.5 shadow-md text-ink"
      >
        시뮬레이션 · {LABEL[mode]}
      </button>
    </div>
  );
}
