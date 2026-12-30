import type { ReactNode } from 'react'
import { Icon, type IconName } from './icons'
import type { CropOut, Irrigation, Limits, Telemetry } from '../types'
import { formatTemp, clamp } from '../format'

type Tone = 'green' | 'sky' | 'amber' | 'red'

interface TrackProps {
  value?: number | null
  min?: number
  max?: number
  band?: [number, number]
  markers?: Array<{ value: number; tone: 'danger' | 'warn' | 'muted' | 'dot' }>
  tone: Tone
}

function pct(value: number, min: number, max: number): number {
  return clamp(((value - min) / (max - min)) * 100, 0, 100)
}

function Track({ value = null, min = 0, max = 100, band, markers = [], tone }: TrackProps) {
  return (
    <div className={`track track--${tone}`} aria-hidden="true">
      {band ? (
        <span
          className="track__band"
          style={{
            left: `${pct(band[0], min, max)}%`,
            width: `${Math.max(0, pct(band[1], min, max) - pct(band[0], min, max))}%`,
          }}
        />
      ) : null}
      {value !== null ? <span className="track__fill" style={{ width: `${pct(value, min, max)}%` }} /> : null}
      {markers.map((marker) => (
        <span
          key={`${marker.tone}-${marker.value}`}
          className={`track__marker track__marker--${marker.tone}`}
          style={{ left: `${pct(marker.value, min, max)}%` }}
        />
      ))}
    </div>
  )
}

interface TileProps {
  icon: IconName
  tone: Tone
  label: string
  value: string | null
  unit: string
  caption: string
  captionTone: 'ok' | 'warn' | 'danger' | 'muted'
  children: ReactNode
}

function Tile({ icon, tone, label, value, unit, caption, captionTone, children }: TileProps) {
  return (
    <article className="tile">
      <div className="tile__head">
        <span className={`tile__icon tile__icon--${tone}`}>
          <Icon name={icon} size={17} />
        </span>
        <span className="tile__label">{label}</span>
      </div>
      <div className="tile__value">
        {value ?? '—'}
        {value !== null ? <span className="tile__unit">{unit}</span> : null}
      </div>
      {children}
      <p className={`tile__caption tile__caption--${captionTone}`}>
        <span className="tile__dot" aria-hidden="true" />
        {caption}
      </p>
    </article>
  )
}

interface Props {
  telemetry: Telemetry | null
  crop: CropOut
  limits: Limits
  irrigation: Irrigation
}

export function MetricTiles({ telemetry, crop, limits, irrigation }: Props) {
  const hasData = telemetry !== null
  const soil = telemetry ? telemetry.soil_moisture : null
  const tank = telemetry ? telemetry.tank_level : null
  const temp = telemetry ? telemetry.temperature : null
  const humidity = telemetry ? telemetry.humidity : null

  // ── Soil moisture ───────────────────────────────────────────────────────────
  const soilBelow = soil !== null && soil < crop.moisture_min
  const soilCaption = !hasData
    ? 'Waiting for the first reading'
    : soilBelow
      ? `Below the ${crop.moisture_min}% minimum · target ${crop.moisture_target}%`
      : soil! >= crop.moisture_target
        ? `Target ${crop.moisture_target}% reached for ${crop.name}`
        : `Above the ${crop.moisture_min}% minimum · target ${crop.moisture_target}%`

  // ── Tank level ──────────────────────────────────────────────────────────────
  const tankLocked = irrigation.lockout
  const tankBelowLow = tank !== null && tank < limits.tank_low
  const tankTone: Tone = tankLocked || tankBelowLow ? 'red' : tank !== null && tank < limits.tank_clear ? 'amber' : 'sky'
  const tankCaption = !hasData
    ? 'Waiting for the first reading'
    : tankLocked
      ? `Locked out — refill to ${limits.tank_clear}%+ to unlock`
      : tankBelowLow
        ? `Below the ${limits.tank_low}% safety limit`
        : tank! < limits.tank_clear
          ? `Above the ${limits.tank_low}% limit · clears lockout at ${limits.tank_clear}%`
          : `Healthy — pump locks out below ${limits.tank_low}%`
  const tankCaptionTone = !hasData
    ? 'muted'
    : tankLocked || tankBelowLow
      ? 'danger'
      : tank! < limits.tank_clear
        ? 'warn'
        : 'ok'

  // ── Temperature ─────────────────────────────────────────────────────────────
  const tempBelow = temp !== null && temp < crop.temp_min
  const tempAbove = temp !== null && temp > crop.temp_max
  const tempCaption = !hasData
    ? 'Waiting for the first reading'
    : tempBelow
      ? `Below the ${crop.temp_min}–${crop.temp_max}°C ideal range for ${crop.name}`
      : tempAbove
        ? `Above the ${crop.temp_min}–${crop.temp_max}°C ideal range for ${crop.name}`
        : `Ideal ${crop.temp_min}–${crop.temp_max}°C range for ${crop.name}`

  // ── Humidity ────────────────────────────────────────────────────────────────
  const humidityLow = humidity !== null && humidity < 40
  const humidityHigh = humidity !== null && humidity > 70
  const humidityCaption = !hasData
    ? 'Waiting for the first reading'
    : humidityLow
      ? 'Dry air — below the 40–70% comfort band'
      : humidityHigh
        ? 'Humid — above the 40–70% comfort band'
        : 'Comfortable 40–70% greenhouse range'

  return (
    <section className="metrics" aria-label="Greenhouse conditions">
      <Tile
        icon="droplet"
        tone={soilBelow ? 'amber' : 'green'}
        label="Soil moisture"
        value={soil !== null ? String(Math.round(soil)) : null}
        unit="%"
        caption={soilCaption}
        captionTone={!hasData ? 'muted' : soilBelow ? 'warn' : 'ok'}
      >
        <Track
          value={soil}
          band={[crop.moisture_min, crop.moisture_target]}
          markers={[
            { value: crop.moisture_min, tone: 'warn' },
            { value: crop.moisture_target, tone: 'muted' },
          ]}
          tone={soilBelow ? 'amber' : 'green'}
        />
      </Tile>

      <Tile
        icon="tank"
        tone={tankTone}
        label="Tank level"
        value={tank !== null ? String(Math.round(tank)) : null}
        unit="%"
        caption={tankCaption}
        captionTone={tankCaptionTone}
      >
        <Track
          value={tank}
          markers={[
            { value: limits.tank_low, tone: 'danger' },
            { value: limits.tank_clear, tone: 'muted' },
          ]}
          tone={tankTone}
        />
      </Tile>

      <Tile
        icon="thermometer"
        tone={tempBelow ? 'sky' : tempAbove ? 'amber' : 'green'}
        label="Temperature"
        value={temp !== null ? formatTemp(temp) : null}
        unit="°C"
        caption={tempCaption}
        captionTone={!hasData ? 'muted' : tempBelow || tempAbove ? 'warn' : 'ok'}
      >
        <Track
          min={10}
          max={40}
          band={[crop.temp_min, crop.temp_max]}
          markers={temp !== null ? [{ value: temp, tone: 'dot' }] : []}
          tone="amber"
        />
      </Tile>

      <Tile
        icon="humidity"
        tone="sky"
        label="Humidity"
        value={humidity !== null ? String(Math.round(humidity)) : null}
        unit="%"
        caption={humidityCaption}
        captionTone={!hasData ? 'muted' : humidityLow || humidityHigh ? 'warn' : 'ok'}
      >
        <Track value={humidity} tone="sky" />
      </Tile>
    </section>
  )
}
