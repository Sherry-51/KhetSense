import { useCallback, useRef, useState } from 'react'
import { api, ApiError } from './api'
import { useKhetSense } from './useKhetSense'
import { Header } from './components/Header'
import { StatusCard } from './components/StatusCard'
import { MetricTiles } from './components/MetricTiles'
import { WeatherCard } from './components/WeatherCard'
import { HistoryChart } from './components/HistoryChart'
import { CropPicker } from './components/CropPicker'
import { SimulatorPanel } from './components/SimulatorPanel'
import { ActivityFeed } from './components/ActivityFeed'
import { Toasts, type Toast, type ToastTone } from './components/Toasts'
import { Icon } from './components/icons'
import type { MockScenario, Mode, SimAction, StateOut } from './types'

export default function App() {
  const feed = useKhetSense()
  const { state, applyState, retry } = feed

  const [busy, setBusy] = useState<string | null>(null)
  const busyRef = useRef(false)
  const [toasts, setToasts] = useState<Toast[]>([])
  const toastId = useRef(0)

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((toast) => toast.id !== id))
  }, [])

  const pushToast = useCallback((message: string, tone: ToastTone) => {
    const id = ++toastId.current
    setToasts((prev) => [...prev.slice(-2), { id, tone, message }])
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((toast) => toast.id !== id))
    }, 4500)
  }, [])

  const run = useCallback(
    async (key: string, task: () => Promise<StateOut | null>, success?: string) => {
      if (busyRef.current) return
      busyRef.current = true
      setBusy(key)
      try {
        const next = await task()
        if (next) applyState(next)
        if (success) pushToast(success, 'success')
      } catch (error) {
        const message =
          error instanceof ApiError || error instanceof Error ? error.message : 'Something went wrong. Please try again.'
        pushToast(message, 'error')
      } finally {
        busyRef.current = false
        setBusy(null)
      }
    },
    [applyState, pushToast],
  )

  if (!state) {
    return <BootScreen connection={feed.connection} error={feed.initialError} onRetry={retry} />
  }

  const { device, telemetry, irrigation, crop, crops, limits, weather, events, simulation_enabled } = state
  const showSim = simulation_enabled && device.source === 'simulator'

  const handleMode = (mode: Mode) => {
    if (mode === irrigation.mode) return
    void run(
      `mode:${mode}`,
      () => api.control({ mode }),
      mode === 'manual'
        ? 'Manual override on — the pump stays off until you start it.'
        : 'Automatic weather-aware control on.',
    )
  }

  const handlePump = (on: boolean) => {
    void run(`pump:${on}`, () => api.control({ pump: on }), on ? 'Pump started manually.' : 'Pump stopped.')
  }

  const handleCrop = (cropId: string) => {
    if (cropId === crop.id) return
    const name = crops.find((item) => item.id === cropId)?.name ?? cropId
    void run(`crop:${cropId}`, () => api.setCrop(cropId), `Crop profile switched to ${name}.`)
  }

  const handleScenario = (scenario: MockScenario) => {
    if (scenario === weather.scenario) return
    void run(
      `weather:${scenario}`,
      () => api.setMockWeather(scenario),
      scenario === 'rain_soon' ? 'Demo forecast set to rain in 3 hours.' : 'Demo forecast set to clear skies.',
    )
  }

  const handleRefreshWeather = () => {
    void run('weather:refresh', () => api.refreshWeather(), 'Weather refreshed.')
  }

  const handleSim = (action: SimAction) => {
    void run(`sim:${action}`, async () => {
      const result = await api.simAction(action)
      const value = Math.round(result.value)
      const message =
        action === 'refill_tank'
          ? `Refilling tank to ${value}% — applies within 2 s.`
          : action === 'drain_tank'
            ? `Draining tank to ${value}% — applies within 2 s.`
            : `Drying soil to ${value}% — applies within 2 s.`
      pushToast(message, 'success')
      return null
    })
  }

  return (
    <div className="app">
      <Header connection={feed.connection} />

      {feed.connection === 'offline' ? (
        <div className="net-banner" role="status">
          <Icon name="wifiOff" size={15} />
          Lost connection to the backend — showing the last known data. Reconnecting…
        </div>
      ) : null}

      <main className={`layout ${showSim ? '' : 'layout--no-sim'}`}>
        <div className="area area--hero">
          <StatusCard
            serverTime={state.server_time}
            device={device}
            telemetry={telemetry}
            irrigation={irrigation}
            crop={crop}
            limits={limits}
            weather={weather}
            simulationEnabled={simulation_enabled}
            busy={busy}
            onMode={handleMode}
            onPump={handlePump}
          />
        </div>

        <div className="area area--metrics">
          <MetricTiles telemetry={telemetry} crop={crop} limits={limits} irrigation={irrigation} />
        </div>

        <div className="area area--weather">
          <WeatherCard weather={weather} busy={busy} onScenario={handleScenario} onRefresh={handleRefreshWeather} />
        </div>

        <div className="area area--history">
          <HistoryChart
            points={feed.history}
            crop={crop}
            nowSeconds={state.server_time}
            rangeMinutes={feed.rangeMinutes}
            onRangeChange={feed.setRangeMinutes}
          />
        </div>

        <div className="area area--crops">
          <CropPicker crops={crops} activeId={crop.id} busy={busy} onSelect={handleCrop} />
        </div>

        {showSim ? (
          <div className="area area--sim">
            <SimulatorPanel crop={crop} online={device.online} busy={busy} onAction={handleSim} />
          </div>
        ) : null}

        <div className="area area--activity">
          <ActivityFeed events={events} />
        </div>
      </main>

      <footer className="footer">
        <p>
          {state.app_name} v{state.version} · Local-first demo · Weather: {weather.provider_label.toLowerCase()} · Data stays
          on this machine.
        </p>
      </footer>

      <Toasts toasts={toasts} onDismiss={dismissToast} />
    </div>
  )
}

function BootScreen({
  connection,
  error,
  onRetry,
}: {
  connection: string
  error: string | null
  onRetry: () => void
}) {
  return (
    <div className="boot">
      <div className="boot__card">
        <img
          className="boot__logo"
          src="/brand/khetsense-logo.png"
          alt="KhetSense — Smarter Farming, Stronger Harvests."
          width={220}
          height={169}
        />
        <h1 className="boot__title">{error ? 'Cannot reach the greenhouse' : 'Connecting to the greenhouse…'}</h1>
        {error ? (
          <>
            <p className="boot__text">{error}</p>
            <p className="boot__hint">
              Make sure the backend is running: <code>cd backend &amp;&amp; uv run uvicorn app.main:app --port 8000</code>
            </p>
            <button type="button" className="btn btn--primary" onClick={onRetry}>
              <Icon name="refresh" size={16} />
              Try again
            </button>
          </>
        ) : (
          <>
            <p className="boot__text">Fetching the latest reading from the local KhetSense server.</p>
            <span className="boot__bar" aria-hidden="true">
              <span />
            </span>
            <p className="boot__hint boot__hint--mono">socket: {connection}</p>
          </>
        )}
      </div>
    </div>
  )
}
