// 큐브 전원 플러그(Shelly) — 서버 nginx 의 /plug-api/ (2026-11-30 첫 판, 2026-12-07 전원 버튼으로 다시 씀).
// 사용자 2026-12-07: "긴급 정지 버튼을 전원 버튼으로 변경" · "전원 버튼은 큐브의 전원을 켜고 끌 수 있게".
// 네이버: nginx 가 키를 붙여 plug-agent 로 넘긴다(상태 GET, 켜기·끄기 POST). AWS: 가짜 api 가 흉내.
// 긴급 정지(래치)·해제는 여기서 하지 않는다(현장 /plug/ 화면, 키 필요).

export const PLUG_API = '/plug-api';

export interface PlugStatus {
  cube: string;
  reachable: boolean | null;
  output?: boolean | null;     // true = 전원 켜짐
  estop?: boolean | null;      // 긴급 정지(래치) 중 — 여기서는 켤 수 없다
  error?: string;
}

export class PlugApiError extends Error {
  status: number;
  /** 플러그 프로그램이 답했는지(JSON). false 면 서버에 /plug-api/ 가 없거나 막힌 것 */
  fromAgent: boolean;
  constructor(status: number, message: string, fromAgent: boolean) {
    super(message);
    this.status = status;
    this.fromAgent = fromAgent;
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let r: Response;
  try {
    r = await fetch(`${PLUG_API}${path}`, { ...init, credentials: 'same-origin', headers: { Accept: 'application/json', ...(init?.headers ?? {}) } });
  } catch {
    throw new PlugApiError(0, '서버에 연결할 수 없어요.', false);
  }
  const text = await r.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = null;               // nginx 오류 페이지·화면 index.html — 내용을 화면에 내지 않는다
  }
  const fromAgent = body !== null && typeof body === 'object';
  if (!r.ok) {
    const detail = fromAgent && 'detail' in (body as object) ? String((body as { detail: unknown }).detail) : '';
    throw new PlugApiError(r.status, detail || `요청 실패 (HTTP ${r.status})`, fromAgent);
  }
  // 200 인데 JSON 이 아니면(경로가 없어 화면 index.html 이 온 경우) 창구가 없는 것으로 본다
  if (!fromAgent) throw new PlugApiError(404, '전원 창구 없음', false);
  return body as T;
}

export const getPlug = (cube: string) => call<PlugStatus>(`/plugs/${encodeURIComponent(cube)}`);
export const setPlugPower = (cube: string, on: boolean) =>
  call<{ ok: boolean; output: boolean | null }>(`/plugs/${encodeURIComponent(cube)}/${on ? 'on' : 'off'}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ by: '대시보드' }),
  });
