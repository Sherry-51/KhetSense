import { Icon, type IconName } from './icons'
import type { CropOut, DeviceInfo, Irrigation, Limits, Mode, Status, Telemetry, WeatherOut } from '../types'
import { formatTimer, relativeTime } from '../format'
import { useNow } from '../useNow'

interface Props {
  serverTime: number
  device: DeviceInfo
  telemetry: Telemetry | null
  irrigation: Irrigation
  crop: CropOut
  limits: Limits
  weather: WeatherOut
  simulationEnabled: boolean
  busy: string | null
  onMode: (mode: Mode) => void
  onPump: (on: boolean) => void
}

interface Theme {
  label: string
  icon: IconName
}

function themeFor(status: Status): Theme {
  switch (status) {
    case 'watering':
      return { label: 'Watering', icon: 'sprout' }
    case 'rain_delay':
      return { label: 'Rain delay', icon: 'rain' }
    case 'lockout':
      return { label: 'Lockout', icon: 'lock' }
    case 'cooldown':
      return { label: 'Cooldown', icon: 'clock' }
    case 'offline':
      return { label: 'Offline', icon: 'wifiOff' }
    case 'idle':
    default:
      return { label: 'Stable', icon: 'leaf' }
  }
}

function titleFor(status: Status, irrigation: Irrigation, neverConnected: boolean): string {
  if (status === 'offline') return neverConnected ? 'Waiting for the device' : 'Device offline'
  if (status === 'lockout') return 'Pump locked out'
  if (status === 'cooldown') return 'Safety cooldown'
  if (status === 'rain_delay') return 'Holding off for rain'
  if (status === 'watering') return irrigation.mode === 'manual' ? 'Manual watering' : 'Watering now'
  if (irrigation.reason_code === 'target_reached') return 'Target reached'
  if (irrigation.reason_code === 'waiting_for_data') return 'Waiting for readings'
  if (irrigation.mode === 'manual') return 'Manual — pump off'
  return 'Soil looks healthy'
}

function sourceLabel(source: string): string {
  if (source === 'simulator') return 'Simulator'
  if (source === 'esp32') return 'ESP32'
  return 'No device'
}

export function StatusCard({
  serverTime,
  device,
  telemetry,
  irrigation,
  crop,
  limits,
  weather,
  simulationEnabled,
  busy,
  onMode,
  onPump,
}: Props) {
  const nowMs = useNow(10000)
  const status = irrigation.status
  const theme = themeFor(status)
  const neverConnected = device.last_seen === null
  const title = titleFor(status, irrigation, neverConnected)

  let subtitle: string
  if (status === 'offline') {
    subtitle = neverConnected
      ? 'Start the simulator or power on the ESP32 — live readings will appear here within seconds.'
      : `No sensor data for ${relativeTime(device.last_seen ?? serverTime, nowMs)} — showing the last known state.`
  } else {
    subtitle = irrigation.reason
  }

  const busyOnMode = busy !== null && busy.startsWith('mode:')
  const busyOnPump = busy === 'pump:true' || busy === 'pump:false'

  // Pump runtime meter (auto mode safety limit)
  const showRuntime = status === 'watering' && irrigation.mode === 'auto' && irrigation.pump_on && irrigation.pump_started_at !== null
  const elapsed = irrigation.pump_started_at !== null ? Math.max(0, serverTime - irrigation.pump_started_at) : 0
  const runtimePct = Math.min(100, (elapsed / limits.max_pump_seconds) * 100)

  // Cooldown countdown
  const cooldownLeft =
    irrigation.cooldown_until !== null ? Math.max(0, Math.ceil(irrigation.cooldown_until - serverTime)) : 0

  // Manual pump button state
  const manualDisabled = busy !== null || irrigation.lockout || telemetry === null
  const manualActive = irrigation.manual_pump
  let manualLabel = manualActive ? 'Stop pump' : 'Start pump'
  if (irrigation.lockout) manualLabel = 'Pump locked — low water'
  else if (telemetry === null) manualLabel = 'Waiting for sensor data'

  return (
    <article className={`hero hero--${status}`} aria-label="Irrigation status">
      <div className="hero__glow hero__glow--a" aria-hidden="true" />
      <div className="hero__glow hero__glow--b" aria-hidden="true" />

      <div className="hero__top">
        <span className="hero__status">
          <span className={`hero__status-dot ${status === 'watering' ? 'hero__status-dot--pulse' : ''}`} aria-hidden="true" />
          {theme.label}
        </span>

        <div className="mode-switch" role="group" aria-label="Control mode">
          <button
            type="button"
            className={`mode-switch__btn ${irrigation.mode === 'auto' ? 'is-active' : ''}`}
            aria-pressed={irrigation.mode === 'auto'}
            disabled={busy !== null || irrigation.mode === 'auto'}
            onClick={() => onMode('auto')}
          >
            {busyOnMode && busy === 'mode:auto' ? <span className="spinner spinner--sm" aria-hidden="true" /> : null}
            Auto
          </button>
          <button
            type="button"
            className={`mode-switch__btn ${irrigation.mode === 'manual' ? 'is-active' : ''}`}
            aria-pressed={irrigation.mode === 'manual'}
            disabled={busy !== null || irrigation.mode === 'manual'}
            onClick={() => onMode('manual')}
          >
            {busyOnMode && busy === 'mode:manual' ? <span className="spinner spinner--sm" aria-hidden="true" /> : null}
            Manual
          </button>
        </div>
      </div>

      <div className="hero__main">
        <div className={`hero__icon ${status === 'watering' ? 'hero__icon--active' : ''}`} aria-hidden="true">
          {status === 'watering' ? <span className="hero__ripple" /> : null}
          <Icon name={theme.icon} size={30} strokeWidth={1.8} />
        </div>
        <div className="hero__copy">
          <h1 className="hero__title">{title}</h1>
          <p className="hero__reason">{subtitle}</p>
        </div>
      </div>

      <div className="hero__meta">
        <span className="hero__chip">
          <Icon name={device.online ? 'wifi' : 'wifiOff'} size={13} />
          {sourceLabel(device.source)}
          {device.rssi !== null ? ` · ${device.rssi} dBm` : ''}
        </span>
        <span className="hero__chip">
          <Icon name="clock" size={13} />
          {telemetry ? `Updated ${relativeTime(telemetry.ts, nowMs)}` : 'No readings yet'}
        </span>
      </div>

      {showRuntime ? (
        <div className="hero__meter">
          <div className="hero__meter-head">
            <span>Pump runtime</span>
            <span className="hero__meter-value">
              {formatTimer(elapsed)} / {formatTimer(limits.max_pump_seconds)}
            </span>
          </div>
          <div className="hero__meter-track">
            <span className="hero__meter-fill" style={{ width: `${runtimePct}%` }} />
          </div>
        </div>
      ) : null}

      {irrigation.mode === 'manual' && status !== 'offline' ? (
        <div className="hero__manual">
          <button
            type="button"
            className={`hero__pump-btn ${manualActive ? 'hero__pump-btn--stop' : ''}`}
            disabled={manualDisabled}
            onClick={() => onPump(!manualActive)}
          >
            {busyOnPump ? (
              <span className="spinner spinner--sm spinner--ink" aria-hidden="true" />
            ) : (
              <Icon name={manualActive ? 'stop' : 'play'} size={16} />
            )}
            {manualLabel}
          </button>
          <p className="hero__manual-note">
            Manual override ignores moisture and rain rules — low-water lockout still applies.
          </p>
        </div>
      ) : null}

      {status === 'lockout' ? (
        <div className="hero__alert" role="status">
          <Icon name="lock" size={17} />
          <span>
            Pump disabled until the tank reaches <strong>{limits.tank_clear}%</strong>. Refill the reservoir to clear the
            lockout.
          </span>
        </div>
      ) : null}

      {status === 'rain_delay' ? (
        <div className="hero__alert" role="status">
          <Icon name="rain" size={17} />
          <span>
            Rain is expected within {weather.horizon_hours} h — watering resumes automatically when rain is no longer
            forecast.
          </span>
        </div>
      ) : null}

      {status === 'cooldown' ? (
        <div className="hero__alert" role="status">
          <Icon name="clock" size={17} />
          <span>
            The pump hit its {limits.max_pump_seconds}s safety limit{cooldownLeft > 0 ? ` — retrying in ${cooldownLeft}s` : ''}.
            It restarts automatically if the soil is still dry.
          </span>
        </div>
      ) : null}

      {status === 'offline' && !neverConnected && simulationEnabled ? (
        <div className="hero__alert" role="status">
          <Icon name="wifiOff" size={17} />
          <span>Telemetry stopped — check the simulator or ESP32. Control resumes automatically when readings return.</span>
        </div>
      ) : null}

      {status === 'offline' && neverConnected && simulationEnabled ? (
        <div className="hero__cmd">
          <span className="hero__cmd-label">Start the simulator from the project root</span>
          <code>python3 simulator/sim.py</code>
        </div>
      ) : null}

      {status === 'offline' && neverConnected && !simulationEnabled ? (
        <div className="hero__alert" role="status">
          <Icon name="wifiOff" size={17} />
          <span>Waiting for the ESP32 to post its first reading to <code>/api/device/telemetry</code>.</span>
        </div>
      ) : null}

      <span className="sr-only">
        Active crop: {crop.name}. Mode: {irrigation.mode}.
      </span>
    </article>
  )
}
