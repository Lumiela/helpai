// 화면에 쓰는 장치 이름 (2026-12-07 사용자 결정 B1, docs/14 §0).
//   조명 · 순환팬 · 환기팬 · 가열 · 가습 · 물 주기 · 자동 돌보기. 팬 단계는 끔 · 약 · 중 · 강.
//   LED · 배기팬 · 온열기 · 가습 모듈 · 관수 펌프 · 자동 제어 · 1단/2단/3단 은 화면 문구에 쓰지 않는다(코드 이름은 그대로).
// 순수 함수만 두어 node:test 로 검사한다.

export const TERMS = {
  light: '조명',
  inner: '순환팬',
  outer: '환기팬',
  heat: '가열',
  humid: '가습',
  water: '물 주기',
  auto: '자동 돌보기',
} as const;

export const FAN_WORDS = ['끔', '약', '중', '강'] as const;

export function fanWord(level: number | null | undefined): string {
  const n = Math.max(0, Math.min(3, Math.round(level ?? 0)));
  return FAN_WORDS[n];
}

// 서버(api autoctl)의 판단 문장 머리말을 화면 이름으로 바꾼다. 예: "배기팬: 온도 높음" → "환기팬: 온도 높음".
const RULE_PREFIX: Array<[RegExp, string]> = [
  [/^배기팬/, TERMS.outer],
  [/^순환팬/, TERMS.inner],
  [/^LED/, TERMS.light],
  [/^히터/, TERMS.heat],
  [/^가습기?/, TERMS.humid],
  [/^급수/, TERMS.water],
];

// 판단 문장을 사람에게 보일 꼴로. 개발자 모드가 아니면 모델(Laya) 이야기는 빼고 결과만 남긴다
// (2026-12-01 사용자 결정: "룰베이스인지 모델인지 사용자가 알 필요는 없어").
export function friendlyRule(rule: string, devMode = false): string | null {
  let s = rule.trim();
  if (!s) return null;
  if (!devMode) {
    if (/^Laya\s*:/.test(s)) return null; // "Laya: 데이터 이상 — 출력 유지" 같은 줄
    s = s.replace(/\s*\(확신 [\d.]+\)/g, '').replace(/Laya\s*/g, '').replace(/\s{2,}/g, ' ').trim();
  }
  for (const [re, name] of RULE_PREFIX) {
    if (re.test(s)) { s = s.replace(re, name); break; }
  }
  return s;
}
