// 큐브 전원 플러그(Shelly) — 서버 nginx 의 /plug-api/ (2026-11-30, 랩탑 ClaudeCode).
// 사용자: "서버 대시보드에서 제어가 가능하게" · 권한 = 키 없이(서버가 키를 붙임) · 버튼 = 전원 끄기·켜기 + Laya 경보 표시.
// 네이버: 상태·경보 GET, 끄기·켜기 POST. AWS: GET 만 네이버로 넘기고 POST 는 403(조회 전용).
// 긴급 정지·해제는 여기서 하지 않는다(현장 /plug/ 화면, 키 필요).

export const PLUG_API = '/plug-api';

export interface PlugStatus {
  cube: string;
  reachable: boolean | null;
  path?: 'lan' | 'mqtt' | string;
  output?: boolean | null;
  source?: string | null;      // 마지막으로 켜고 끈 주체 (overpower = 기기 보호 차단 등)
  apower?: number | null;      // W
  voltage?: number | null;     // V
  current?: number | null;     // A
  errors?: string[];
  estop?: boolean | null;      // 긴급 정지(래치) 중
  error?: string;
  at?: number;                 // epoch 초
}

export interface PlugAlert {
  t: number;
  cube: string;
  reason: 'data_suspect' | 'plant_stress_severe' | string;
  kind: 'stop_suggest' | 'check' | string;
  confidence?: number;
  action?: { auto_off?: 'ok' | 'fail' | 'skip'; error?: string };
}

export interface PlugAlerts {
  enabled: boolean;
  auto_off_laya?: boolean;
  alerts: PlugAlert[];
  suppressed: Record<string, string>;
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
    r = await fetch(`${PLUG_API}${path}`, { ...init, headers: { Accept: 'application/json', ...(init?.headers ?? {}) } });
  } catch {
    throw new PlugApiError(0, '서버에 연결할 수 없어요', false);
  }
  const text = await r.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = null;               // nginx 오류 페이지(HTML) — 내용을 화면에 내지 않는다
  }
  if (!r.ok) {
    const detail = body && typeof body === 'object' && 'detail' in body ? String((body as { detail: unknown }).detail) : '';
    const fromAgent = body !== null;
    const msg = r.status === 403 && !fromAgent ? '이 서버에서는 전원을 조작할 수 없어요 (조회 전용)'
      : detail || `요청 실패 (HTTP ${r.status})`;
    throw new PlugApiError(r.status, msg, fromAgent);
  }
  return body as T;
}

export const getPlug = (cube: string) => call<PlugStatus>(`/plugs/${encodeURIComponent(cube)}`);
export const getPlugAlerts = () => call<PlugAlerts>('/alerts');
export const setPlugPower = (cube: string, on: boolean) =>
  call<{ ok: boolean; output: boolean | null }>(`/plugs/${encodeURIComponent(cube)}/${on ? 'on' : 'off'}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ by: '대시보드' }),
  });

export const ALERT_LABEL: Record<string, string> = {
  data_suspect: '센서·배선 이상 의심',
  plant_stress_severe: '식물 스트레스 심함',
};

/** 꺼진 이유 (보호 차단·자동 끄기) — 없으면 null */
export function offReason(st: PlugStatus | null, alerts: PlugAlert[]): string | null {
  if (!st || st.output !== false) return null;
  const errs = st.errors ?? [];
  if (errs.includes('overpower') || st.source === 'overpower') return '전력이 한계를 넘어 플러그가 스스로 껐어요';
  if (errs.includes('overcurrent') || st.source === 'overcurrent') return '전류가 한계를 넘어 플러그가 스스로 껐어요';
  if (errs.includes('overtemp')) return '플러그가 과열돼 스스로 껐어요';
  if (errs.includes('overvoltage') || errs.includes('undervoltage')) return '전압 이상으로 플러그가 스스로 껐어요';
  const auto = alerts.find((a) => a.cube === st.cube && a.action?.auto_off === 'ok');
  if (auto) return `Laya 경보(${ALERT_LABEL[auto.reason] ?? auto.reason})로 자동으로 껐어요`;
  return null;
}

export const SUPPRESS_LABEL: Record<string, string> = {
  power_off: '전원이 꺼져 있어 경보를 쉬는 중',
  latched: '긴급 정지 중이라 경보를 쉬는 중',
  power_restored: '방금 켜져서 5분 동안 경보를 쉬는 중',
  stale: '큐브 데이터가 늦게 와서 경보를 쉬는 중',
};
