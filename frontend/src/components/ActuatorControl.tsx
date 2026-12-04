import React, { useEffect, useState } from 'react';
import { ZoneConfig, ActuatorState } from '../types/smartfarm';
import { EdgeNotice } from '../lib/agToolkit';
import { PresetActions } from './PresetActions';
import { DEFAULT_ACTUATOR } from '../lib/deviceMap';
import { QUICK_PRESETS, presetUpdates, readPresets } from '../lib/presets';

interface ActuatorControlProps {
  zones: ZoneConfig[];
  actuators: Record<string, ActuatorState>;
  onUpdateActuator: (zoneId: string, updates: Partial<ActuatorState>) => void;
}

const Row: React.FC<{ title: string; desc: string; children: React.ReactNode }> = ({ title, desc, children }) => (
  <div className="flex items-center justify-between gap-3 bg-surface border border-line rounded-lg px-3 py-2.5">
    <div>
      <div className="text-sm font-semibold text-ink">{title}</div>
      <div className="text-xs text-ink-muted">{desc}</div>
    </div>
    {children}
  </div>
);

// 2026-12-02 사용자 요청: 저장한 프리셋을 버튼으로 보여 준다.
// 2026-12-04 누르면 아래 칸에 불러오기만 한다(큐브로 보내지 않음). '적용 중' 표시는 큐브에 적용된 프리셋.
const SavedPresetList: React.FC<{ zone: ZoneConfig; activeId: string | null; onLoad: (u: Partial<ActuatorState>) => void }> = ({ zone, activeId, onLoad }) => {
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const on = () => setTick((t) => t + 1);
    window.addEventListener('storage', on);
    window.addEventListener('focus', on);
    const id = window.setInterval(on, 2000); // 같은 탭에서 '설정 저장'한 것도 곧 보이게
    return () => { window.removeEventListener('storage', on); window.removeEventListener('focus', on); window.clearInterval(id); };
  }, []);
  void tick;
  const list = (() => { try { return readPresets().filter((x) => x.zoneId === zone.id); } catch { return []; } })();
  return (
    <section aria-label="저장한 설정" className="panel p-4 space-y-3">
      <h3 className="text-base font-semibold text-ink-strong">저장한 설정</h3>
      {list.length === 0 ? (
        <p className="text-sm text-ink-muted">아직 저장한 설정이 없어요. 위 '설정 저장'으로 지금 상태를 저장해 두면 여기와 대시보드 조작 서랍에서 바로 고를 수 있어요.</p>
      ) : (
        <div className="flex flex-wrap gap-2">
          {list.map((x) => (
            <button key={x.id} type="button" className={`btn btn-sm ${activeId === x.id ? 'btn-primary' : 'btn-secondary'}`}
              onClick={() => { onLoad(presetUpdates(x)); EdgeNotice.toast(`${x.name}을 불러왔습니다.`); }}>
              {x.name}{activeId === x.id ? ' · 적용 중' : ''}
            </button>
          ))}
        </div>
      )}
    </section>
  );
};

export const ActuatorControl: React.FC<ActuatorControlProps> = ({ zones, actuators, onUpdateActuator }) => {
  const [chosenZoneId, setSelectedZoneId] = useState<string>('');
  // 2026-12-04 사용자 "프리셋에서 장치를 조작하면 자동 제어가 꺼지는 문제는 해결해줘": 이 페이지는 큐브로 보내지 않는다.
  //   팬·조명·가습·온열·급수 칸은 저장할 값(draft)만 바꾸고 '설정 저장'이 그 값을 프리셋으로 저장한다.
  //   처음 값 = 그 큐브의 지금 상태(칸을 고치기 전까지는 지금 상태를 따라감). 적용은 대시보드 조작 서랍·앱에서.
  const [draft, setDraft] = useState<{ zoneId: string; values: ActuatorState } | null>(null);
  const activeZone = zones.find((z) => z.id === chosenZoneId) || zones[0];
  if (!activeZone) {
    return (
      <div className="space-y-6">
        <h2 className="text-lg font-semibold text-ink-strong">프리셋</h2>
        <div className="panel p-6 empty-panel">
          <p className="empty-panel-title">아직 연결된 큐브가 없어요</p>
          <p className="empty-panel-sub">큐브를 연결하면 여기서 조명 · 환기 · 물 주기 프리셋을 고를 수 있어요.</p>
        </div>
      </div>
    );
  }
  const selectedZoneId = activeZone.id;
  const a = actuators[selectedZoneId] ?? DEFAULT_ACTUATOR;
  const d = draft && draft.zoneId === selectedZoneId ? draft.values : a;
  const edit = (updates: Partial<ActuatorState>) =>
    setDraft((prev) => ({ zoneId: selectedZoneId, values: { ...(prev && prev.zoneId === selectedZoneId ? prev.values : a), ...updates } }));

  // 야간 모드 · 최대 환기 · 최대 광량도 프리셋(사용자 "그게 프리셋이야") — 누르면 그 값을 칸에 불러온다
  const loadQuick = (id: string) => {
    const preset = QUICK_PRESETS.find((x) => x.id === id);
    if (!preset) return;
    edit(preset.updates);
    EdgeNotice.toast(`${preset.name}을 불러왔습니다.`);
  };

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-3 min-w-0">
          <h2 className="text-lg font-semibold text-ink-strong">프리셋</h2>
          <PresetActions zone={activeZone} actuator={d} onLoad={(_zoneId, settings) => edit(settings)} />
        </div>
        <div className="seg max-w-full overflow-x-auto" role="group" aria-label="큐브 선택">
          {zones.map((zone) => (
            <button key={zone.id} type="button" aria-pressed={selectedZoneId === zone.id} onClick={() => setSelectedZoneId(zone.id)}>
              {zone.code} {zone.crop}
            </button>
          ))}
        </div>
      </header>

      <SavedPresetList zone={activeZone} activeId={a.activePresetId ?? null} onLoad={edit} />

      <section aria-label="기본 프리셋" className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <button type="button" onClick={() => loadQuick('night')} className="panel p-4 text-left hover:bg-inset">
          <div className="text-sm font-semibold text-ink-strong">야간 모드</div>
          <div className="text-sm text-ink-muted mt-1">배기팬 정지, LED 소등, 순환팬 1단</div>
        </button>
        <button type="button" onClick={() => loadQuick('vent')} className="panel p-4 text-left hover:bg-inset">
          <div className="text-sm font-semibold text-ink-strong">최대 환기</div>
          <div className="text-sm text-ink-muted mt-1">배기팬과 순환팬 3단</div>
        </button>
        <button type="button" onClick={() => loadQuick('light')} className="panel p-4 text-left hover:bg-inset">
          <div className="text-sm font-semibold text-ink-strong">최대 광량</div>
          <div className="text-sm text-ink-muted mt-1">주간 모드, LED 100%</div>
        </button>
      </section>

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-6">
        <section className="panel p-5 space-y-3" aria-labelledby="fans-title">
          <div className="flex items-center justify-between">
            <h3 id="fans-title" className="text-base font-semibold text-ink-strong">
              팬
            </h3>
          </div>
          <Row title="배기팬" desc="바깥 공기와 교환">
            <div className="seg" role="group" aria-label="배기팬 단수">
              <button type="button" aria-pressed={!d.outerFan} onClick={() => edit({ outerFan: false, outerFanSpeed: 0 })}>
                정지
              </button>
              {[1, 2, 3].map((n) => (
                <button
                  key={n}
                  type="button"
                  aria-pressed={d.outerFan && d.outerFanSpeed === n}
                  onClick={() => edit({ outerFan: true, outerFanSpeed: n })}
                >
                  {n}단
                </button>
              ))}
            </div>
          </Row>
          <Row title="순환팬" desc="내부 온습도 편차 해소">
            <div className="seg" role="group" aria-label="순환팬 단수">
              <button type="button" aria-pressed={!d.innerFan} onClick={() => edit({ innerFan: false, innerFanSpeed: 0 })}>
                정지
              </button>
              {[1, 2, 3].map((n) => (
                <button
                  key={n}
                  type="button"
                  aria-pressed={d.innerFan && d.innerFanSpeed === n}
                  onClick={() => edit({ innerFan: true, innerFanSpeed: n })}
                >
                  {n}단
                </button>
              ))}
            </div>
          </Row>
        </section>

        <section className="panel p-5 space-y-3" aria-labelledby="light-title">
          <h3 id="light-title" className="text-base font-semibold text-ink-strong">
            조명
          </h3>
          <Row title="광 주기" desc="작물 일장 제어">
            <div className="seg" role="group" aria-label="광 주기">
              <button type="button" aria-pressed={d.ledMode === 'day'} onClick={() => edit({ ledMode: 'day' })}>
                주간
              </button>
              <button type="button" aria-pressed={d.ledMode === 'night'} onClick={() => edit({ ledMode: 'night' })}>
                야간
              </button>
            </div>
          </Row>
          <div className="bg-surface border border-line rounded-lg px-3 py-2.5 space-y-2">
            <div className="flex justify-between text-sm">
              <label htmlFor="led-intensity" className="font-semibold text-ink">
                LED 출력
              </label>
              <span className="font-semibold text-ink-strong">{d.ledGrowLight ? `${d.ledIntensity}%` : '소등'}</span>
            </div>
            <input
              id="led-intensity"
              type="range"
              min="0"
              max="100"
              step="5"
              value={d.ledIntensity}
              onChange={(e) => {
                const val = parseInt(e.target.value, 10);
                edit({ ledIntensity: val, ledGrowLight: val > 0 });
              }}
              className="w-full"
            />
          </div>
        </section>

        <section className="panel p-5 space-y-3" aria-labelledby="misc-title">
          <h3 id="misc-title" className="text-base font-semibold text-ink-strong">
            가습, 온열, 급수
          </h3>
          {/* 2026-12-04 사용자 요청: 큐브에 없는 냉각·가온 댐퍼, CO₂ 공급을 빼고 가습 모듈 · 온열기로 바꿈 */}
          <button type="button" className="btn btn-secondary btn-sm" aria-pressed={a.autoMode}
            onClick={() => onUpdateActuator(selectedZoneId, { autoMode: !a.autoMode })}>
            큐브 자동 제어 {a.autoMode ? '켜짐' : '꺼짐'}
          </button>
          <p className="text-xs text-ink-muted">자동 제어를 켜면 서버가 큐브에 정한 작물의 범위로 배기팬·LED·온열기를 조절합니다. 작물은 큐브 상세에서 고릅니다.</p>
          <Row title="가습 모듈" desc="큐브 안이 건조할 때 습도를 올려요">
            <button
              type="button"
              aria-pressed={!!d.humidifier}
              className="btn btn-secondary btn-sm"
              onClick={() => edit({ humidifier: !d.humidifier })}
            >
              {d.humidifier ? '가습 중' : '정지'}
            </button>
          </Row>
          <Row title="온열기" desc="큐브 안이 추울 때 온도를 올려요">
            <button
              type="button"
              aria-pressed={d.heatingDamper}
              className="btn btn-secondary btn-sm"
              onClick={() => edit({ heatingDamper: !d.heatingDamper, coolingDamper: false })}
            >
              {d.heatingDamper ? '켜짐' : '정지'}
            </button>
          </Row>
          <Row title="관수 펌프" desc="양액 급수">
            <button
              type="button"
              aria-pressed={d.irrigationPump}
              className="btn btn-secondary btn-sm"
              onClick={() => edit({ irrigationPump: !d.irrigationPump, nutrientValve: !d.irrigationPump })}
            >
              {d.irrigationPump ? '급수 중' : '정지'}
            </button>
          </Row>
        </section>
      </div>
    </div>
  );
};
