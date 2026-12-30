import type { HistoryOut, MockScenario, Mode, SimAction, SimQueuedOut, StateOut } from './types'

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

function extractDetail(payload: unknown): string | null {
  if (!payload || typeof payload !== 'object') return null
  const detail = (payload as { detail?: unknown }).detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const first = detail[0] as { msg?: unknown } | undefined
    if (first && typeof first.msg === 'string') return first.msg
  }
  return null
}

async function request<T>(path: string, options: { method?: string; body?: unknown } = {}): Promise<T> {
  const { method = 'GET', body } = options
  let response: Response
  try {
    response = await fetch(path, {
      method,
      headers: {
        Accept: 'application/json',
        ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    })
  } catch {
    throw new ApiError('Cannot reach the KhetSense backend. Check that the server is running.', 0)
  }

  let payload: unknown = null
  try {
    payload = await response.json()
  } catch {
    // non-JSON body (e.g. proxy error page) — handled below
  }

  if (!response.ok) {
    throw new ApiError(extractDetail(payload) ?? `Request failed (HTTP ${response.status}).`, response.status)
  }
  return payload as T
}

export const api = {
  state: () => request<StateOut>('/api/state'),
  history: (minutes: number) => request<HistoryOut>(`/api/history?minutes=${encodeURIComponent(minutes)}`),
  control: (body: { mode?: Mode; pump?: boolean }) =>
    request<StateOut>('/api/control', { method: 'POST', body }),
  setCrop: (cropId: string) =>
    request<StateOut>('/api/crops/active', { method: 'PUT', body: { crop_id: cropId } }),
  refreshWeather: () => request<StateOut>('/api/weather/refresh', { method: 'POST' }),
  setMockWeather: (scenario: MockScenario) =>
    request<StateOut>('/api/demo/weather', { method: 'PUT', body: { scenario } }),
  simAction: (action: SimAction) => request<SimQueuedOut>(`/api/demo/sim/${action}`, { method: 'POST' }),
}
