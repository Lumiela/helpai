// 생육 리포트의 작물 분석(매일 21시 사진 분석 결과) — 카드의 칸별 표와 요약 끝에 붙는 한 문장 (2026-12-08)
// 사용자 "카드 넣고 위에 요약에도 해당 내용이 들어가게" · 카드 = 칸별 표(칸 · 생장 단계 · 이상 잎 · 판정)
// · 요약 문장 = "칸 이름(RnCn) 직접 노출하지 말고 설명으로만".
// 값은 api GET …/lab/daily(리포트 재료 [작물 분석]과 같은 결과). 순수 함수만 두어 node:test 로 검사한다.

export interface CropDailyCell {
  cell: string; // R1C1 …
  present: boolean;
  status: string | null; // empty · ok · warning · critical
  status_label: string | null;
  stage: string | null; // 생장 단계 이름
  leaves: Record<string, number>; // FRESH · ANOMALY · UNKNOWN …
  diseases?: Record<string, number>; // 병해 이름 → 잎 수
}

export interface CropDailyRun {
  at: string; // 사진 시각(ISO, +09:00)
  status: string | null; // 그 회차 종합 판정
  status_label: string | null;
  cells: CropDailyCell[];
}

export interface CropRow {
  cell: string;
  stage: string;
  anomaly: string; // '흑점병 1' · '노균병 2 · 흑점병 1' · '—'
  status: string; // 정상 · 주의 · 위험
  warn: boolean; // 주의 · 위험
}

const KST_MS = 9 * 3600e3;

// 기간 안 회차 중 가장 나중 것(리포트 간격이 하루보다 길면 여러 회차가 올 수 있다)
export function latestRun(runs: CropDailyRun[] | null | undefined): CropDailyRun | null {
  if (!runs || runs.length === 0) return null;
  return [...runs].sort((a, b) => Date.parse(a.at) - Date.parse(b.at))[runs.length - 1] ?? null;
}

const cellOrder = (c: string): [number, number] => {
  const m = c.match(/^R(\d+)C(\d+)$/);
  return m ? [Number(m[1]), Number(m[2])] : [999, 999];
};

const nameCounts = (d: Record<string, number> | undefined): [string, number][] =>
  Object.entries(d ?? {})
    .filter(([k, v]) => k && Number.isFinite(v) && v > 0)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));

const isWarn = (s: string | null) => s === 'warning' || s === 'critical';
const STATUS_WORD: Record<string, string> = { ok: '정상', warning: '주의', critical: '위험', empty: '빈 칸' };

// 카드의 칸별 표: 식물이 있는 칸만, R1C1 → R1C2 … 순서
export function cropRows(run: CropDailyRun): CropRow[] {
  return run.cells
    .filter((c) => c.present)
    .sort((a, b) => {
      const [ra, ca] = cellOrder(a.cell), [rb, cb] = cellOrder(b.cell);
      return ra - rb || ca - cb;
    })
    .map((c) => {
      const names = nameCounts(c.diseases);
      const anomalyN = c.leaves?.ANOMALY ?? 0;
      return {
        cell: c.cell,
        stage: c.stage || '—',
        anomaly: names.length ? names.map(([k, v]) => `${k} ${v}`).join(' · ') : anomalyN > 0 ? `이상 잎 ${anomalyN}` : '—',
        status: c.status_label || STATUS_WORD[c.status ?? ''] || '—',
        warn: isWarn(c.status),
      };
    });
}

// '12/7 21:00' (한국 시간)
export function runTimeLabel(at: string): string {
  const t = Date.parse(at);
  if (!Number.isFinite(t)) return '';
  const d = new Date(t + KST_MS);
  const hh = String(d.getUTCHours()).padStart(2, '0');
  const mm = String(d.getUTCMinutes()).padStart(2, '0');
  return `${d.getUTCMonth() + 1}/${d.getUTCDate()} ${hh}:${mm}`;
}

// 요약 끝에 붙는 한 문장 — 칸 이름은 쓰지 않는다
//   '12/7 21시 사진 분석에서 11칸 중 6칸이 주의였고, 흑점병 의심 잎이 6장 나왔어요.'
export function cropSentence(run: CropDailyRun): string {
  const cells = run.cells.filter((c) => c.present);
  if (cells.length === 0) return '';
  const t = Date.parse(run.at);
  const d = Number.isFinite(t) ? new Date(t + KST_MS) : null;
  const when = d ? `${d.getUTCMonth() + 1}/${d.getUTCDate()} ${d.getUTCHours()}시 사진 분석에서` : '사진 분석에서';
  const crit = cells.filter((c) => c.status === 'critical').length;
  const warn = cells.filter((c) => c.status === 'warning').length;
  const totals = new Map<string, number>();
  for (const c of cells) for (const [k, v] of nameCounts(c.diseases)) totals.set(k, (totals.get(k) ?? 0) + v);
  const names = [...totals.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  const unnamed = names.length ? 0 : cells.reduce((s, c) => s + (c.leaves?.ANOMALY ?? 0), 0);
  const leaves = names.length === 1 ? `${names[0][0]} 의심 잎이 ${names[0][1]}장`
    : names.length > 1 ? `${names.map(([k, v]) => `${k} 의심 잎 ${v}장`).join(', ')}이`
    : unnamed > 0 ? `이상 잎이 ${unnamed}장` : '';
  const n = cells.length;
  if (crit === 0 && warn === 0) {
    return leaves ? `${when} ${n}칸 모두 정상이었고, ${leaves} 나왔어요.` : `${when} ${n}칸 모두 정상이었어요.`;
  }
  const state = crit && warn ? `${crit}칸이 위험, ${warn}칸이 주의` : crit ? `${crit}칸이 위험` : `${warn}칸이 주의`;
  return leaves ? `${when} ${n}칸 중 ${state}였고, ${leaves} 나왔어요.` : `${when} ${n}칸 중 ${state}였어요.`;
}
