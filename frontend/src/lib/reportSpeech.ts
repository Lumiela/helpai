// 생육 리포트 읽어 주기 공용 (2026-12-08).
// 휴대폰 '지난 기록'의 오늘의 생육 리포트 카드가 리포트 결과에서 20자 넘는 아무 글이나 집어 읽던 것
// (운영: 리포트 설명 칸 "임시 1단계(리포트 내용은 팀 회의 뒤 결정)", 가짜 api: 작성 시각)을 고친다 —
// 웹 생육 리포트 페이지와 같은 해석(narrativeOf: AI 요약 → 젯슨 초안 요약 절 → 규칙 문장)과 같은 듣기용 문장(toSpeech)을 쓴다.
// 순수 함수는 node:test 로 검사한다. speakKo 만 브라우저(Web Speech API)를 쓴다.

import { narrativeOf, toSpeech } from './reportNarrative';

export interface ReportCardText {
  text: string; // 카드에 보이는 글(요약)
  speech: string; // 읽는 글(제목 + 요약, 기호를 말로 바꾼 것)
}

export function reportCardText(result: unknown): ReportCardText | null {
  const n = narrativeOf(result);
  if (!n) return null;
  const text = (n.summary || n.headline).trim();
  if (!text) return null;
  const speech = (n.speech || toSpeech(`${n.headline}. ${n.summary}`)).trim();
  return { text, speech: speech || toSpeech(text) };
}

// 오늘(한국 날짜) 만들어진, 다 끝난 리포트
export function todayDoneReport<T extends { status: string; date: string }>(list: readonly T[], todayIso: string): T | null {
  return list.find((r) => r.status === 'done' && r.date === todayIso) ?? null;
}

export const kstTodayIso = (now = Date.now()): string => new Date(now + 9 * 3600_000).toISOString().slice(0, 10);

// 읽는 데 걸리는 시간 어림(한국어 초당 약 6자, 최소 5초) — 진행 막대는 읽은 글자 위치(onboundary)를 먼저 쓰고, 그게 안 오는 기기만 이 값
export const speechSeconds = (speech: string): number => Math.max(5, Math.round(speech.length / 6));

// 읽은 비율: 글자 위치가 왔으면 그것, 아니면 지난 시간 / 어림 시간
export function speechProgress(charIndex: number | null, length: number, elapsedMs: number, seconds: number): number {
  if (charIndex !== null && length > 0) return Math.min(1, Math.max(0, charIndex / length));
  return Math.min(1, Math.max(0, elapsedMs / (seconds * 1000)));
}

// 한국어 목소리 고르기: ko-KR 을 먼저, 그다음 ko 로 시작하는 것. 없으면 null(브라우저가 lang 으로 고름)
export function pickKoVoice<V extends { lang: string; localService?: boolean }>(voices: readonly V[]): V | null {
  const ko = voices.filter((v) => /^ko(-|_|$)/i.test(v.lang));
  return ko.find((v) => /^ko[-_]KR$/i.test(v.lang) && v.localService) ?? ko.find((v) => /^ko[-_]KR$/i.test(v.lang)) ?? ko[0] ?? null;
}

export interface SpeakHandlers {
  onBoundary?: (charIndex: number) => void;
  onEnd?: () => void;
}

// 한국어로 읽기(앞에 읽던 것은 멈춘다). 브라우저가 못 읽으면 false
export function speakKo(text: string, h: SpeakHandlers = {}): boolean {
  if (typeof window === 'undefined' || !('speechSynthesis' in window) || !text) return false;
  const synth = window.speechSynthesis;
  const u = new SpeechSynthesisUtterance(text);
  u.lang = 'ko-KR';
  u.rate = 1;
  u.pitch = 1;
  const v = pickKoVoice(synth.getVoices());
  if (v) u.voice = v;
  u.onboundary = (e) => h.onBoundary?.(e.charIndex);
  u.onend = () => h.onEnd?.();
  u.onerror = () => h.onEnd?.();
  synth.cancel();
  synth.speak(u);
  return true;
}
