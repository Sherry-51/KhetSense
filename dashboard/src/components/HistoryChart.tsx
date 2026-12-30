import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type RefObject } from 'react'
import { Icon } from './icons'
import type { CropOut, HistoryPoint } from '../types'
import { clamp, formatClock } from '../format'

const RANGES = [
  { minutes: 15, label: '15m' },
  { minutes: 60, label: '1h' },
  { minutes: 360, label: '6h' },
] as const

const HEIGHT = 256
const PAD = { top: 16, right: 14, bottom: 28, left: 34 }
const GRID = [0, 25, 50, 75, 100]

function useElementWidth<T extends HTMLElement>(): [RefObject<T | null>, number] {
  const ref = useRef<T | null>(null)
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const element = ref.current
    if (!element) return
    const update = () => setWidth(element.clientWidth)
    update()
    const observer = new ResizeObserver(update)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])
  return [ref, width]
}

function formatOffset(seconds: number): string {
  const s = Math.max(1, Math.round(seconds))
  if (s >= 3600) {
    const hours = Math.floor(s / 3600)
    const minutes = Math.round((s % 3600) / 60)
    return minutes === 0 ? `${hours}h` : `${hours}h${minutes}m`
  }
  if (s >= 60) return `${Math.round(s / 60)}m`
  return `${s}s`
}

interface Props {
  points: HistoryPoint[]
  crop: CropOut
  nowSeconds: number
  rangeMinutes: number
  onRangeChange: (minutes: number) => void
}

export function HistoryChart({ points, crop, nowSeconds, rangeMinutes, onRangeChange }: Props) {
  const [containerRef, width] = useElementWidth<HTMLDivElement>()
  const svgRef = useRef<SVGSVGElement | null>(null)
  const [hover, setHover] = useState<number | null>(null)

  const t1 = nowSeconds
  const rawT0 = t1 - rangeMinutes * 60
  const pts = points.filter((point) => point.ts >= rawT0 && point.ts <= t1 + 2)

  // If the recorded history is shorter than the selected range, zoom to the data
  // (plus a little breathing room) so a fresh demo doesn't render as a sliver on the right.
  let t0 = rawT0
  if (pts.length > 0) {
    const available = Math.max(t1 - pts[0].ts, 1)
    const desired = Math.max(available * 1.08, 20)
    if (desired < rangeMinutes * 60) t0 = t1 - desired
  }
  const span = Math.max(t1 - t0, 1)
  const plotW = Math.max(0, width - PAD.left - PAD.right)
  const plotH = HEIGHT - PAD.top - PAD.bottom - 4
  const ready = width > 0 && plotW > 40

  const x = (ts: number) => PAD.left + ((ts - t0) / span) * plotW
  const y = (value: number) => PAD.top + (1 - clamp(value, 0, 100) / 100) * plotH

  const fmt = (value: number) => value.toFixed(1)
  const soilLine = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${fmt(x(p.ts))},${fmt(y(p.soil_moisture))}`).join(' ')
  const tankLine = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${fmt(x(p.ts))},${fmt(y(p.tank_level))}`).join(' ')
  const soilArea =
    pts.length > 1
      ? `${soilLine} L${fmt(x(pts[pts.length - 1].ts))},${fmt(y(0))} L${fmt(x(pts[0].ts))},${fmt(y(0))} Z`
      : ''

  // Shaded bands for intervals where the pump was running
  const bands: Array<{ x: number; w: number }> = []
  let index = 1
  while (index < pts.length) {
    if (pts[index].pump_on) {
      const startTs = pts[index - 1].ts
      let end = index
      while (end + 1 < pts.length && pts[end + 1].pump_on) end += 1
      const x0 = x(startTs)
      const x1 = x(pts[end].ts)
      if (x1 > x0) bands.push({ x: x0, w: x1 - x0 })
      index = end + 1
    } else {
      index += 1
    }
  }

  const xTicks = [0, 1, 2, 3].map((step) => {
    const ts = t0 + (span * step) / 3
    return { ts, label: step === 3 ? 'Now' : `-${formatOffset(t1 - ts)}` }
  })

  const activeIndex = hover !== null && hover < pts.length ? hover : null
  const activePoint = activeIndex !== null ? pts[activeIndex] : null
  const activeX = activePoint ? x(activePoint.ts) : 0

  const handlePointer = (event: ReactPointerEvent<SVGRectElement>) => {
    const svg = svgRef.current
    if (!svg || pts.length === 0) return
    const rect = svg.getBoundingClientRect()
    const scaleX = width / rect.width
    const px = (event.clientX - rect.left) * scaleX
    const ts = t0 + ((px - PAD.left) / plotW) * span
    let best = 0
    let bestDistance = Number.POSITIVE_INFINITY
    pts.forEach((point, i) => {
      const distance = Math.abs(point.ts - ts)
      if (distance < bestDistance) {
        bestDistance = distance
        best = i
      }
    })
    setHover(best)
  }

  const rangeLabel = RANGES.find((range) => range.minutes === rangeMinutes)?.label ?? `${rangeMinutes}m`
  const ariaSummary =
    pts.length > 0
      ? `History chart for the last ${rangeLabel}. Soil moisture from ${Math.round(pts[0].soil_moisture)}% to ${Math.round(
          pts[pts.length - 1].soil_moisture,
        )}%, tank level at ${Math.round(pts[pts.length - 1].tank_level)}%.`
      : `No history readings in the last ${rangeLabel}.`

  return (
    <article className="card chart-card" aria-label="History">
      <div className="card__head">
        <div>
          <h2 className="card__title">Moisture &amp; tank history</h2>
          <p className="card__sub">Shaded bands show when the pump was running.</p>
        </div>
        <div className="segmented" role="group" aria-label="History range">
          {RANGES.map((range) => (
            <button
              key={range.minutes}
              type="button"
              className={`segmented__btn ${rangeMinutes === range.minutes ? 'is-active' : ''}`}
              aria-pressed={rangeMinutes === range.minutes}
              onClick={() => onRangeChange(range.minutes)}
            >
              {range.label}
            </button>
          ))}
        </div>
      </div>

      <div className="chart__legend" aria-hidden="true">
        <span className="legend-item">
          <span className="legend-line legend-line--soil" /> Soil moisture
        </span>
        <span className="legend-item">
          <span className="legend-line legend-line--tank" /> Tank level
        </span>
        <span className="legend-item">
          <span className="legend-swatch" /> Pump on
        </span>
      </div>

      <div ref={containerRef} className="chart__canvas" style={{ height: HEIGHT }} role="img" aria-label={ariaSummary}>
        {ready && pts.length === 0 ? (
          <div className="chart__empty">
            <span className="chart__empty-icon">
              <Icon name="chart" size={22} />
            </span>
            <p className="chart__empty-title">No readings in the last {rangeLabel}</p>
            <p className="chart__empty-sub">Start the simulator or wait for the next telemetry tick to see history here.</p>
          </div>
        ) : null}

        {ready && pts.length > 0 ? (
          <>
            <svg ref={svgRef} width={width} height={HEIGHT} viewBox={`0 0 ${width} ${HEIGHT}`} className="chart__svg">
              <defs>
                <linearGradient id="soilFill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#16a34a" stopOpacity="0.26" />
                  <stop offset="100%" stopColor="#16a34a" stopOpacity="0.02" />
                </linearGradient>
                <clipPath id="plotClip">
                  <rect x={PAD.left} y={PAD.top} width={plotW} height={plotH} />
                </clipPath>
              </defs>

              {/* horizontal grid + y labels */}
              {GRID.map((value) => (
                <g key={value}>
                  <line
                    x1={PAD.left}
                    x2={PAD.left + plotW}
                    y1={y(value)}
                    y2={y(value)}
                    className={value === 0 ? 'chart__axis' : 'chart__grid'}
                  />
                  <text x={PAD.left - 8} y={y(value) + 3.5} textAnchor="end" className="chart__tick">
                    {value}
                  </text>
                </g>
              ))}

              {/* pump-on shading */}
              {bands.map((band, i) => (
                <rect
                  key={i}
                  x={band.x}
                  y={PAD.top}
                  width={band.w}
                  height={plotH}
                  className="chart__band"
                  clipPath="url(#plotClip)"
                />
              ))}

              {/* crop thresholds */}
              <line
                x1={PAD.left}
                x2={PAD.left + plotW}
                y1={y(crop.moisture_target)}
                y2={y(crop.moisture_target)}
                className="chart__rule chart__rule--target"
              />
              <line
                x1={PAD.left}
                x2={PAD.left + plotW}
                y1={y(crop.moisture_min)}
                y2={y(crop.moisture_min)}
                className="chart__rule chart__rule--min"
              />
              <text x={PAD.left + plotW - 4} y={y(crop.moisture_target) - 5} textAnchor="end" className="chart__rule-label chart__rule-label--target">
                target {crop.moisture_target}%
              </text>
              <text x={PAD.left + plotW - 4} y={y(crop.moisture_min) - 5} textAnchor="end" className="chart__rule-label chart__rule-label--min">
                min {crop.moisture_min}%
              </text>

              {/* data */}
              <g clipPath="url(#plotClip)">
                {soilArea ? <path d={soilArea} fill="url(#soilFill)" /> : null}
                <path d={tankLine} className="chart__line chart__line--tank" />
                <path d={soilLine} className="chart__line chart__line--soil" />
                {pts.length <= 24
                  ? pts.map((point, i) => (
                      <circle key={i} cx={x(point.ts)} cy={y(point.soil_moisture)} r="3" className="chart__dot" />
                    ))
                  : null}
                {pts.length > 24 ? (
                  <circle
                    cx={x(pts[pts.length - 1].ts)}
                    cy={y(pts[pts.length - 1].soil_moisture)}
                    r="4"
                    className="chart__dot chart__dot--last"
                  />
                ) : null}
              </g>

              {/* x labels */}
              {xTicks.map((tick, i) => (
                <text
                  key={i}
                  x={clamp(x(tick.ts), PAD.left + (i === 0 ? 0 : 8), PAD.left + plotW - (i === 3 ? 0 : 8))}
                  y={HEIGHT - 8}
                  textAnchor={i === 0 ? 'start' : i === 3 ? 'end' : 'middle'}
                  className="chart__tick"
                >
                  {tick.label}
                </text>
              ))}

              {/* crosshair */}
              {activePoint ? (
                <g pointerEvents="none">
                  <line x1={activeX} x2={activeX} y1={PAD.top} y2={PAD.top + plotH} className="chart__crosshair" />
                  <circle cx={activeX} cy={y(activePoint.tank_level)} r="4.5" className="chart__dot chart__dot--tank" />
                  <circle cx={activeX} cy={y(activePoint.soil_moisture)} r="5" className="chart__dot chart__dot--active" />
                </g>
              ) : null}

              <rect
                x={PAD.left}
                y={PAD.top}
                width={plotW}
                height={plotH}
                fill="transparent"
                className="chart__overlay"
                onPointerMove={handlePointer}
                onPointerDown={handlePointer}
                onPointerLeave={() => setHover(null)}
                onPointerCancel={() => setHover(null)}
              />
            </svg>

            {activePoint ? (
              <div
                className="chart__tooltip"
                style={{ left: `${clamp(activeX, 92, Math.max(92, width - 92))}px`, top: '4px' }}
                role="status"
              >
                <div className="chart__tooltip-head">
                  <span>{formatClock(activePoint.ts)}</span>
                  <span className={`chart__tooltip-pump ${activePoint.pump_on ? 'is-on' : ''}`}>
                    Pump {activePoint.pump_on ? 'on' : 'off'}
                  </span>
                </div>
                <div className="chart__tooltip-row">
                  <span className="chart__key chart__key--soil" /> Soil {Math.round(activePoint.soil_moisture)}%
                  <span className="chart__key chart__key--tank" /> Tank {Math.round(activePoint.tank_level)}%
                </div>
              </div>
            ) : null}
          </>
        ) : null}

        {!ready ? <div className="chart__placeholder" /> : null}
      </div>
    </article>
  )
}
