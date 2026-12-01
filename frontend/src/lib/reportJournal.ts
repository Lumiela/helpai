// LLM 생육 리포트 → 출력용 '초록 관찰 노트'(A4 한 장) 내용 만들기 (2026-11-30 사용자 결정: 첨부 양식 green-journal 형식으로 출력)
// 리포트 두 형식을 모두 읽는다.
//   - smartcube-report/v1(가짜 api 등): environment.temperature · humidity · lux_day · soil_moisture 의 avg · in_range_pct
//   - 젯슨 실제(steps.draft 마크다운): '주요 센서 지표' 표의 평균 · 적정 범위 · 상태 판정 칸
// 순수 함수만 두어 node:test 로 검사한다.
import type { Narrative } from './reportNarrative';

export type MetricKey = 'temp' | 'humidity' | 'light' | 'soil';
export type Level = 'ok' | 'low' | 'high' | 'off' | 'none'; // off: 범위를 벗어난 때가 있었음(어느 쪽인지 모름)

export interface JournalMetric {
  avg: number | null;
  range: [number, number] | null;
  level: Level;
}

export interface JournalQuestion {
  topic: 'light' | 'soil' | 'air';
  q: string; // 질문(제목)
  a: string; // 기록을 바탕으로 한 쉬운 설명(한 줄)
  think: string; // 스스로 생각해 볼 질문
}

export interface Journal {
  title: string;
  monthDay: string; // MM.DD
  year: string; // YYYY
  plant: string;
  plantSub: string;
  summary: string; // AI의 생각(3줄 이내)
  metrics: Record<MetricKey, JournalMetric>;
  questions: JournalQuestion[];
  period: string;
}

const obj = (x: unknown): Record<string, unknown> => (x && typeof x === 'object' && !Array.isArray(x) ? (x as Record<string, unknown>) : {});
const num = (x: unknown): number | null => (typeof x === 'number' && Number.isFinite(x) ? x : null);
const str = (x: unknown): string => (typeof x === 'string' ? x.trim() : '');

// '약 6,485' · '19.6' → 숫자
export function parseNum(s: string): number | null {
  const m = s.replace(/,/g, '').match(/-?\d+(?:\.\d+)?/);
  return m ? Number(m[0]) : null;
}

const levelWord = (s: string): Level | null => {
  if (/정상|적정|알맞/.test(s)) return 'ok';
  if (/저온|건조|부족|낮|미달/.test(s)) return 'low';
  if (/고온|과습|과다|높|초과|과도/.test(s)) return 'high';
  return null;
};

function levelOf(avg: number | null, range: [number, number] | null, status: string): Level {
  const w = levelWord(status);
  if (w) return w;
  if (avg === null) return 'none';
  if (!range) return 'none';
  return avg < range[0] ? 'low' : avg > range[1] ? 'high' : 'ok';
}

const EMPTY = (): JournalMetric => ({ avg: null, range: null, level: 'none' });

// 젯슨 draft 마크다운의 표: | **온도 (°C)** | 최소 | 최대 | 약 19.6 | 22.0 ~ 30.0 | **저온 지속** |
export function metricsFromDraft(draft: string): Record<MetricKey, JournalMetric> {
  const out: Record<MetricKey, JournalMetric> = { temp: EMPTY(), humidity: EMPTY(), light: EMPTY(), soil: EMPTY() };
  let header: string[] | null = null;
  for (const line of draft.split(/\r?\n/)) {
    const t = line.trim();
    if (!t.startsWith('|')) { header = null; continue; }
    const cells = t.replace(/^\||\|$/g, '').split('|').map((c) => c.replace(/\*\*/g, '').trim());
    if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue;
    if (!header) { header = cells; continue; }
    const name = cells[0] ?? '';
    const key: MetricKey | null = /토양|흙/.test(name) ? 'soil' : /온도/.test(name) ? 'temp' : /습도/.test(name) ? 'humidity' : /조도|빛|광/.test(name) ? 'light' : null;
    if (!key) continue;
    const col = (re: RegExp) => header!.findIndex((h) => re.test(h));
    const iAvg = col(/평균/), iRange = col(/범위|적정/), iStatus = col(/상태|판정/);
    const avg = iAvg >= 0 ? parseNum(cells[iAvg] ?? '') : null;
    const rs = iRange >= 0 ? (cells[iRange] ?? '').replace(/,/g, '').match(/(-?\d+(?:\.\d+)?)\s*[~∼-]\s*(-?\d+(?:\.\d+)?)/) : null;
    const range: [number, number] | null = rs ? [Number(rs[1]), Number(rs[2])] : null;
    out[key] = { avg, range, level: levelOf(avg, range, iStatus >= 0 ? cells[iStatus] ?? '' : '') };
  }
  return out;
}

export function metricsOfReport(result: unknown): Record<MetricKey, JournalMetric> {
  const o = obj(result);
  const draft = str(obj(o.steps).draft);
  if (draft) return metricsFromDraft(draft);
  const env = obj(o.environment);
  const one = (x: unknown): JournalMetric => {
    const e = obj(x);
    const avg = num(e.avg);
    const pct = num(e.in_range_pct);
    return { avg, range: null, level: avg === null ? 'none' : pct === null ? 'none' : pct >= 90 ? 'ok' : 'off' };
  };
  return { temp: one(env.temperature), humidity: one(env.humidity), light: one(env.lux_day ?? env.light), soil: one(env.soil_moisture) };
}

const fmt = (v: number, d = 1) => (Math.abs(v) >= 1000 ? Math.round(v).toLocaleString('en-US') : String(Math.round(v * 10 ** d) / 10 ** d));

const WORD: Record<Level, string> = { ok: '알맞았어요', low: '낮았어요', high: '높았어요', off: '알맞지 않은 때가 있었어요', none: '' };

function lightQ(m: JournalMetric): JournalQuestion {
  const a = m.avg === null ? '빛 기록이 없어요. 큐브 안이 밝았는지 직접 살펴봐요.' : `평균 ${fmt(m.avg, 0)}lx로 빛의 밝기는 ${WORD[m.level] || '이 정도였어요'}.`;
  const think = m.level === 'high' ? '빛이 너무 세면 잎은 어떻게 될까?' : m.level === 'low' ? '빛이 모자라면 줄기는 어떻게 자랄까?' : '식물에게도 깜깜한 밤이 필요할까?';
  return { topic: 'light', q: '빛은 충분했을까?', a, think };
}

function soilQ(m: JournalMetric): JournalQuestion {
  const a = m.avg === null ? '흙 수분 기록이 없어요. 손가락으로 흙을 만져 봐요.' : `흙의 수분은 평균 ${fmt(m.avg)}%로 ${WORD[m.level] || '이 정도였어요'}.`;
  const think = m.level === 'high' ? '흙이 계속 젖어 있으면 뿌리는 숨을 쉴 수 있을까?' : m.level === 'low' ? '흙이 마르면 잎은 어떤 모습이 될까?' : '물을 언제 주면 좋을지 어떻게 알 수 있을까?';
  return { topic: 'soil', q: '흙은 촉촉했을까?', a, think };
}

function airQ(t: JournalMetric, h: JournalMetric): JournalQuestion {
  const parts: string[] = [];
  if (t.avg !== null) parts.push(`온도 평균 ${fmt(t.avg)}°C`);
  if (h.avg !== null) parts.push(`습도 ${fmt(h.avg)}%`);
  const tw = t.level === 'low' ? '조금 추웠' : t.level === 'high' ? '조금 더웠' : null;
  const hw = h.level === 'low' ? '건조했' : h.level === 'high' ? '습했' : null;
  const word = tw && hw ? `${tw}고 공기가 ${hw}어요` : tw ? `${tw}어요` : hw ? `공기가 ${hw}어요` : t.level === 'off' || h.level === 'off' ? '알맞지 않은 때가 있었어요' : '알맞았어요';
  const a = parts.length === 0 ? '공기 기록이 없어요. 큐브 안 공기를 직접 느껴 봐요.' : `${parts.join(', ')}로 ${word}.`;
  const think = h.level === 'low' ? '공기가 건조하면 잎 끝은 어떻게 될까?' : t.level === 'low' ? '추운 밤에 식물은 어떻게 지낼까?' : '바람이 통하지 않으면 식물에게 무슨 일이 생길까?';
  return { topic: 'air', q: '공기는 편안했을까?', a, think };
}

// AI의 생각: 요약에서 앞 문장 두어 개만(3줄 · 약 70자 안쪽)
export function shortSummary(text: string, max = 72): string {
  const sents = text.replace(/\s+/g, ' ').trim().split(/(?<=[.!?。]|[다요]\.)\s+/).filter(Boolean);
  let out = '';
  for (const s of sents) {
    if (!out) { out = s; continue; }
    if ((out + ' ' + s).length > max) break;
    out += ' ' + s;
  }
  if (out.length > max + 18) out = `${out.slice(0, max).replace(/\s+\S*$/, '')}…`;
  return out;
}

export function buildJournal(args: {
  result: unknown;
  n: Narrative;
  plant: string;
  plantSub: string;
  periodEnd: string | null; // ISO. 리포트는 다음 날 새벽에 만들어지므로 관찰한 날 = 기간 끝 하루 전(KST)
  period: string;
}): Journal {
  const m = metricsOfReport(args.result);
  let monthDay = '';
  let year = '';
  const t = args.periodEnd ? Date.parse(args.periodEnd) : NaN;
  if (Number.isFinite(t)) {
    const d = new Date(t + 9 * 3600_000 - 3 * 3600_000); // 새벽 2시에 끝나는 기간이면 전날
    monthDay = `${String(d.getUTCMonth() + 1).padStart(2, '0')}.${String(d.getUTCDate()).padStart(2, '0')}`;
    year = String(d.getUTCFullYear());
  }
  return {
    title: `${args.plant || '내 식물'} 관찰 기록`, // 2026-12-01 사용자 결정: 제목은 고정('미니 장미 관찰 기록'), 상태는 아래 내용에서
    monthDay,
    year,
    plant: args.plant,
    plantSub: args.plantSub,
    summary: shortSummary(args.n.summary),
    metrics: m,
    questions: [lightQ(m.light), soilQ(m.soil), airQ(m.temp, m.humidity)],
    period: args.period,
  };
}
