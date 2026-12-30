import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api'
import type { HistoryPoint, StateOut } from './types'

export type ConnectionState = 'connecting' | 'live' | 'polling' | 'offline'

export interface KhetSenseFeed {
  state: StateOut | null
  initialError: string | null
  retry: () => void
  connection: ConnectionState
  history: HistoryPoint[]
  rangeMinutes: number
  setRangeMinutes: (minutes: number) => void
  applyState: (state: StateOut) => void
}

const WS_BACKOFF_MS = [1000, 2000, 4000, 8000]
const POLL_MS = 4000
const HISTORY_THROTTLE_MS = 2500

/**
 * Live connection to the local backend:
 *  - WebSocket /ws pushes `{type:"state", data:StateOut}` on every change.
 *  - If the socket drops, /api/state is polled every 4 s while reconnecting with backoff.
 *  - History is fetched for the selected range and refreshed (throttled) as readings arrive.
 */
export function useKhetSense(): KhetSenseFeed {
  const [state, setState] = useState<StateOut | null>(null)
  const [initialError, setInitialError] = useState<string | null>(null)
  const [connection, setConnection] = useState<ConnectionState>('connecting')
  const [history, setHistory] = useState<HistoryPoint[]>([])
  const [rangeMinutes, setRangeMinutesState] = useState(60)
  const [epoch, setEpoch] = useState(0)

  const rangeRef = useRef(60)
  const wsRef = useRef<WebSocket | null>(null)
  const stateRef = useRef<StateOut | null>(null)
  const lastHistoryAtRef = useRef(0)
  const historyTimerRef = useRef<number | null>(null)

  const applyState = useCallback((next: StateOut) => {
    const prev = stateRef.current
    if (prev && next.server_time < prev.server_time) return
    stateRef.current = next
    setState(next)
    setInitialError(null)
  }, [])

  const fetchHistory = useCallback(async () => {
    const minutes = rangeRef.current
    lastHistoryAtRef.current = Date.now()
    try {
      const data = await api.history(minutes)
      if (rangeRef.current === minutes) setHistory(data.points)
    } catch {
      // Keep the previous chart; the connection badge already reflects outages.
    }
  }, [])

  // Initial snapshot + history
  useEffect(() => {
    let cancelled = false
    api
      .state()
      .then((snapshot) => {
        if (!cancelled) applyState(snapshot)
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setInitialError(error instanceof Error ? error.message : 'Unable to reach the backend.')
        }
      })
    void fetchHistory()
    return () => {
      cancelled = true
    }
  }, [applyState, fetchHistory])

  const retry = useCallback(() => {
    setInitialError(null)
    api
      .state()
      .then(applyState)
      .catch((error: unknown) => {
        setInitialError(error instanceof Error ? error.message : 'Unable to reach the backend.')
      })
    void fetchHistory()
  }, [applyState, fetchHistory])

  // WebSocket with polling fallback and exponential-backoff reconnect
  useEffect(() => {
    let disposed = false
    let attempt = 0
    let reconnectTimer: number | null = null
    let pollTimer: number | null = null

    const clearReconnect = () => {
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer)
        reconnectTimer = null
      }
    }

    const stopPolling = () => {
      if (pollTimer !== null) {
        window.clearInterval(pollTimer)
        pollTimer = null
      }
    }

    const pollOnce = async () => {
      try {
        const snapshot = await api.state()
        if (disposed) return
        applyState(snapshot)
        if (wsRef.current?.readyState !== WebSocket.OPEN) setConnection('polling')
      } catch {
        if (!disposed && wsRef.current?.readyState !== WebSocket.OPEN) setConnection('offline')
      }
    }

    const startPolling = () => {
      if (pollTimer !== null || disposed) return
      void pollOnce()
      pollTimer = window.setInterval(() => {
        void pollOnce()
      }, POLL_MS)
    }

    const scheduleReconnect = () => {
      if (disposed) return
      clearReconnect()
      const delay = WS_BACKOFF_MS[Math.min(attempt, WS_BACKOFF_MS.length - 1)]
      attempt += 1
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null
        connect()
      }, delay)
    }

    const connect = () => {
      if (disposed) return
      clearReconnect()
      const existing = wsRef.current
      if (existing && existing.readyState <= WebSocket.OPEN) return

      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
      let ws: WebSocket
      try {
        ws = new WebSocket(`${proto}://${window.location.host}/ws`)
      } catch {
        scheduleReconnect()
        return
      }
      wsRef.current = ws

      ws.onopen = () => {
        if (disposed) return
        attempt = 0
        setConnection('live')
        stopPolling()
      }
      ws.onmessage = (event) => {
        if (disposed) return
        try {
          const message = JSON.parse(String(event.data)) as { type?: string; data?: StateOut }
          if (message.type === 'state' && message.data) {
            applyState(message.data)
            setConnection('live')
          }
        } catch {
          // ignore malformed frames
        }
      }
      ws.onerror = () => {
        // onclose performs cleanup and reconnection
      }
      ws.onclose = () => {
        if (wsRef.current === ws) wsRef.current = null
        if (disposed) return
        startPolling()
        scheduleReconnect()
      }
    }

    connect()

    return () => {
      disposed = true
      clearReconnect()
      stopPolling()
      const ws = wsRef.current
      wsRef.current = null
      if (ws) {
        ws.onopen = null
        ws.onmessage = null
        ws.onerror = null
        ws.onclose = null
        try {
          ws.close()
        } catch {
          // already closed
        }
      }
    }
  }, [applyState, epoch])

  // Reconnect promptly when the tab/app returns to the foreground
  useEffect(() => {
    const onVisibility = () => {
      if (document.visibilityState !== 'visible') return
      api
        .state()
        .then(applyState)
        .catch(() => undefined)
      void fetchHistory()
      const ws = wsRef.current
      if (!ws || ws.readyState > WebSocket.OPEN) setEpoch((value) => value + 1)
    }
    document.addEventListener('visibilitychange', onVisibility)
    return () => document.removeEventListener('visibilitychange', onVisibility)
  }, [applyState, fetchHistory])

  // Refresh history (throttled) whenever a new telemetry reading arrives
  const telemetryTs = state?.telemetry?.ts
  useEffect(() => {
    if (telemetryTs == null) return
    const run = () => {
      historyTimerRef.current = null
      void fetchHistory()
    }
    const since = Date.now() - lastHistoryAtRef.current
    if (since >= HISTORY_THROTTLE_MS) {
      run()
    } else if (historyTimerRef.current === null) {
      historyTimerRef.current = window.setTimeout(run, HISTORY_THROTTLE_MS - since)
    }
  }, [telemetryTs, fetchHistory])

  useEffect(() => {
    return () => {
      if (historyTimerRef.current !== null) window.clearTimeout(historyTimerRef.current)
    }
  }, [])

  const setRangeMinutes = useCallback(
    (minutes: number) => {
      rangeRef.current = minutes
      setRangeMinutesState(minutes)
      void fetchHistory()
    },
    [fetchHistory],
  )

  return {
    state,
    initialError,
    retry,
    connection,
    history,
    rangeMinutes,
    setRangeMinutes,
    applyState,
  }
}
