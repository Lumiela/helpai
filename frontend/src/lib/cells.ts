// 칸 · 높이 설정 페이지의 값 계산 (2026-12-03). 화면 없이 시험할 수 있게 backend 를 부르지 않는다.
import type { CalibHistoryRow, CalibRunResult, CellCam, CellHoles } from './backend';

export const CAMS: CellCam[] = ['CL', 'CR'];

const same = (a?: [number, number], b?: [number, number]) =>
  !!a && !!b && Math.abs(a[0] - b[0]) < 1e-5 && Math.abs(a[1] - b[1]) < 1e-5;

/** 저장된 값과 달라진 카메라 (구멍 하나라도 옮겼으면) */
export function changedCams(saved: Record<CellCam, CellHoles>, now: Record<CellCam, CellHoles>): CellCam[] {
  return CAMS.filter((c) => Object.keys(saved[c] ?? {}).some((k) => !same(saved[c][k], now[c]?.[k])));
}

/** 두 카메라 중 하나라도 옮긴 칸 수 */
export function movedCount(saved: Record<CellCam, CellHoles>, now: Record<CellCam, CellHoles>): number {
  const keys = new Set([...Object.keys(saved.CL ?? {}), ...Object.keys(saved.CR ?? {})]);
  let n = 0;
  for (const k of keys) if (CAMS.some((c) => saved[c]?.[k] && !same(saved[c][k], now[c]?.[k]))) n += 1;
  return n;
}

/** 식물 표에서 바뀐 칸 수 */
export function plantsChanged(saved: string[][], now: string[][]): number {
  return now.flat().filter((v, i) => v !== saved.flat()[i]).length;
}

// 높이 보정 이력 한 줄(화면 표)
export interface CalibRow { id: string; source: string; baseline: number | null; dy: number | null; note: string }

export function calibRows(history: CalibHistoryRow[]): CalibRow[] {
  return history.map((h) => ({ id: h.id, source: h.source ?? '', baseline: h.baseline_mm, dy: h.rect_dy_median_px, note: h.note ?? '' }));
}

// 계산 결과 카드
export interface CalibSample {
  image: string;
  seconds: number;
  row: CalibRow;
  photoBaseline: number;
  pairs: number;
  focal: number | null;
  floorCm: number | null;
  boards: number[];
}

export function toCalibSample(r: CalibRunResult, image: string): CalibSample {
  const s = r.summary ?? {};
  const baseline = s.baseline_mm ?? null;
  return {
    image,
    seconds: r.seconds ?? 0,
    row: { id: r.id ?? '', source: 'A', baseline, dy: s.rect_dy_median_px ?? null, note: '체커보드 재보정' },
    photoBaseline: r.info?.baseline_photo_mm ?? baseline ?? 0,
    pairs: s.pairs_used ?? 0,
    focal: s.fx_left ?? null,
    floorCm: r.floor_cm ?? null,
    boards: (r.dist ?? []).map(([, cm]) => cm),
  };
}

/** 줄자 거리대로면 보드 한 칸의 실제 크기 추정(mm). 사진 간격이 없으면 null */
export function realSquareMm(sample: CalibSample, squareMm: number): number | null {
  if (!sample.row.baseline || !sample.photoBaseline) return null;
  return (sample.row.baseline / sample.photoBaseline) * squareMm;
}

/** 보정 id 20261130T130852_A → 11월 30일 13:08 */
export function calibWhen(id: string): string {
  const m = /^\d{4}(\d{2})(\d{2})T(\d{2})(\d{2})/.exec(id);
  return m ? `${Number(m[1])}월 ${Number(m[2])}일 ${m[3]}:${m[4]}` : id;
}
