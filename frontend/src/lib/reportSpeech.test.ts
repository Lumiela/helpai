import { test } from 'node:test';
import assert from 'node:assert/strict';
import { kstTodayIso, pickKoVoice, reportCardText, speechProgress, speechSeconds, todayDoneReport } from './reportSpeech';

// 운영 젯슨 리포트 모양(2026-12-08 확인): narrative 없음, 설명 칸 graph, 본문은 steps.draft 마크다운
const JETSON = {
  llm: { model: 'gpu-server/llm' },
  cube: 'CUBE001',
  kind: 'scheduled',
  graph: '임시 1단계(리포트 내용은 팀 회의 뒤 결정)',
  steps: { draft: '## 주요 요약\n온도는 21.1°C에서 28.3°C 사이였고 흙은 40~55%였어요.\n\n## 권장 조치\n1. 오후에 환기를 켜 주세요\n' },
  job_id: 'jetson-01.CUBE001.20261208T0200',
  period_end: '2026-12-07T17:00:00+00:00',
  generated_at: '2026-12-07T17:05:12.123456+00:00',
};

test('젯슨 리포트: 설명 칸(graph) · 시각이 아니라 요약 절을 읽는다', () => {
  const t = reportCardText(JETSON);
  assert.ok(t);
  assert.match(t.text, /온도는 21\.1°C에서 28\.3°C/);
  assert.doesNotMatch(t.text, /임시 1단계|2026-12-07T/);
  assert.match(t.speech, /21\.1도에서 28\.3도/);
  assert.match(t.speech, /40에서 55퍼센트/);
  assert.doesNotMatch(t.speech, /°C|%|임시 1단계/);
});

test('AI 요약(narrative)이 있으면 그 제목 + 요약을 듣기용으로', () => {
  const t = reportCardText({
    narrative: { headline: '어제는 편안했어요', summary: '평균 22.9°C, 흙 47.6%였어요.' },
    generated_at: '2026-12-07T17:01:38.000Z',
  });
  assert.ok(t);
  assert.equal(t.text, '평균 22.9°C, 흙 47.6%였어요.');
  assert.equal(t.speech, '어제는 편안했어요. 평균 22.9도, 흙 47.6퍼센트였어요.');
});

test('narrative.speech 가 있으면 그대로 읽는다', () => {
  const t = reportCardText({ narrative: { headline: '제목', summary: '요약 31°C', speech: '직접 쓴 듣기 문장' } });
  assert.equal(t?.speech, '직접 쓴 듣기 문장');
});

test('읽을 글이 없으면 null (시각 · 설명 칸만 있는 결과)', () => {
  assert.equal(reportCardText({ graph: '임시 1단계(리포트 내용은 팀 회의 뒤 결정)', generated_at: '2026-12-07T17:01:38.000Z' }), null);
  assert.equal(reportCardText(null), null);
});

test('오늘(한국 날짜) 끝난 리포트만 고른다', () => {
  const list = [
    { status: 'failed', date: '2026-12-08', id: 'a' },
    { status: 'done', date: '2026-12-08', id: 'b' },
    { status: 'done', date: '2026-12-07', id: 'c' },
  ];
  assert.equal(todayDoneReport(list, '2026-12-08')?.id, 'b');
  assert.equal(todayDoneReport(list, '2026-12-09'), null);
  // UTC 12-07 15:30 = 한국 12-08 00:30
  assert.equal(kstTodayIso(Date.parse('2026-12-07T15:30:00Z')), '2026-12-08');
});

test('진행 비율: 읽은 글자 위치가 오면 그것, 아니면 시간 어림', () => {
  assert.equal(speechProgress(50, 100, 0, 10), 0.5);
  assert.equal(speechProgress(null, 100, 5000, 10), 0.5);
  assert.equal(speechProgress(null, 100, 99_000, 10), 1);
  assert.equal(speechSeconds('가'.repeat(60)), 10);
  assert.equal(speechSeconds('짧음'), 5);
});

test('한국어 목소리: ko-KR 기기 목소리 → ko-KR → ko', () => {
  const v = [
    { lang: 'en-US', name: 'e', localService: true },
    { lang: 'ko-KR', name: 'net', localService: false },
    { lang: 'ko-KR', name: 'local', localService: true },
  ];
  assert.equal(pickKoVoice(v)?.name, 'local');
  assert.equal(pickKoVoice([{ lang: 'ko', name: 'k' }])?.name, 'k');
  assert.equal(pickKoVoice([{ lang: 'en-US', name: 'e' }]), null);
});

test('운영 리포트 문장의 ~ · 띄어 쓴 / 도 말로 (12/7 같은 날짜는 그대로)', () => {
  const t = reportCardText({ narrative: { headline: '어제 살펴볼 점이 2개 있었어요', summary: '주간 최저 21.02°C ~ 최고 24.61°C / 야간 최저 22.32°C, 12/7 기록' } });
  assert.equal(t?.speech, '어제 살펴볼 점이 2개 있었어요. 주간 최저 21.02도에서 최고 24.61도, 야간 최저 22.32도, 12/7 기록');
});
