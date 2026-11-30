// 생육 리포트의 사람용 글(narrative) 읽기 (2026-11-30, LLM 리포트 1단계).
// 리포트 결과(smartcube-report/v1)에 LLM 이 쓴 narrative 가 있으면 그걸 쓰고, 없거나 형식이 틀리면
// findings · recommendations 로 규칙 문장을 만든다(LLM 이 실패해도 화면은 늘 채워진다).
// 순수 함수만 두어 node:test 로 검사한다.

export interface NarrativeWatch {
  text: string;
  evidence: string;
}

export interface Narrative {
  headline: string; // 한 줄 제목
  summary: string; // 2~3문장 요약 (카드)
  good: string[]; // 잘된 점
  watch: NarrativeWatch[]; // 살펴볼 점 + 근거
  todo: string[]; // 오늘 할 일 (0~3)
  compare: string; // 어제와 비교 (없으면 '')
  speech: string; // 듣기용 문장 (기호 없이). 없으면 summary 를 듣기용으로 다듬어 쓴다
  source: 'llm' | 'rule';
}

export interface ReportStats {
  tempInRange: number | null; // 범위 안 시간 비율(%)
  soilInRange: number | null;
  ledHours: number | null;
  pumpRuns: number | null;
}

const str = (x: unknown): string => (typeof x === 'string' ? x.trim() : '');
const strs = (x: unknown, max: number): string[] => (Array.isArray(x) ? x.map(str).filter(Boolean).slice(0, max) : []);
const num = (x: unknown): number | null => (typeof x === 'number' && Number.isFinite(x) ? x : null);
const obj = (x: unknown): Record<string, unknown> => (x && typeof x === 'object' && !Array.isArray(x) ? (x as Record<string, unknown>) : {});

// 귀로 듣기 좋게: 기호를 말로 바꾸고 가운뎃점 · 괄호를 정리한다
export function toSpeech(text: string): string {
  return text
    .replace(/(\d+(?:\.\d+)?)\s*°C/g, '$1도')
    .replace(/(\d+(?:\.\d+)?)\s*%p/g, '$1퍼센트포인트')
    .replace(/(\d+(?:\.\d+)?)\s*%/g, '$1퍼센트')
    .replace(/(\d+(?:\.\d+)?)\s*klx/g, '$1킬로럭스')
    .replace(/(\d+(?:\.\d+)?)\s*cm/g, '$1센티미터')
    .replace(/(\d+)\s*~\s*(\d+)/g, '$1에서 $2')
    .replace(/\s*·\s*/g, ', ')
    .replace(/[()]/g, ' ')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

// LLM 이 쓴 narrative 가 화면에 쓸 만한지 (제목 · 요약은 꼭 있어야 한다)
export function parseNarrative(x: unknown): Narrative | null {
  const o = obj(x);
  const headline = str(o.headline);
  const summary = str(o.summary);
  if (!headline || !summary) return null;
  const watch = (Array.isArray(o.watch) ? o.watch : [])
    .map((w) => (typeof w === 'string' ? { text: w.trim(), evidence: '' } : { text: str(obj(w).text), evidence: str(obj(w).evidence) }))
    .filter((w) => w.text)
    .slice(0, 3);
  const speech = str(o.speech);
  return {
    headline,
    summary,
    good: strs(o.good, 2),
    watch,
    todo: strs(o.todo, 3),
    compare: str(o.compare),
    speech: speech || toSpeech(`${headline}. ${summary}`),
    source: o.source === 'rule' ? 'rule' : 'llm',
  };
}

// narrative 가 없을 때: findings · recommendations 로 규칙 문장
export function ruleNarrative(result: unknown): Narrative | null {
  const o = obj(result);
  const findings = strs(o.findings, 3);
  const recs = strs(o.recommendations, 3);
  if (findings.length === 0 && recs.length === 0) {
    const s = str(o.summary) || str(o.headline);
    if (!s) return null;
    return { headline: '오늘의 생육 리포트', summary: s, good: [], watch: [], todo: [], compare: '', speech: toSpeech(s), source: 'rule' };
  }
  const allOk = findings.length === 1 && /모든 항목/.test(findings[0]);
  const headline = allOk ? '어제는 모든 항목이 알맞았어요' : `어제 살펴볼 점이 ${findings.length}개 있었어요`;
  const summary = allOk ? '온도 · 습도 · 빛 · 흙이 모두 작물이 좋아하는 범위 안에 있었어요.' : findings.slice(0, 2).join('. ') + '.';
  return {
    headline,
    summary,
    good: allOk ? ['모든 항목이 범위 안에 있었어요'] : [],
    watch: allOk ? [] : findings.map((f) => ({ text: f, evidence: '센서 기록' })),
    todo: recs,
    compare: '',
    speech: toSpeech(`${headline}. ${summary}`),
    source: 'rule',
  };
}

export function narrativeOf(result: unknown): Narrative | null {
  const o = obj(result);
  return parseNarrative(o.narrative) ?? ruleNarrative(result);
}

// 자세히 보기의 숫자 4칸 (environment · control 에서 그대로)
export function reportStats(result: unknown): ReportStats {
  const o = obj(result);
  const env = obj(o.environment);
  const ctl = obj(o.control);
  return {
    tempInRange: num(obj(env.temperature).in_range_pct),
    soilInRange: num(obj(env.soil_moisture).in_range_pct),
    ledHours: num(ctl.led_on_hours),
    pumpRuns: num(ctl.pump_runs),
  };
}
