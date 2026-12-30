import { useState } from 'react'
import { Icon, type IconName } from './icons'
import type { EventOut, Severity } from '../types'
import { relativeTime } from '../format'
import { useNow } from '../useNow'

const VISIBLE_COLLAPSED = 5

const SEVERITY_LABEL: Record<Severity, string> = {
  info: 'Info',
  warning: 'Warning',
  critical: 'Critical',
}

function iconFor(event: EventOut): IconName {
  switch (event.code) {
    case 'low_water_lockout':
      return 'lock'
    case 'low_water_cleared':
      return 'check'
    case 'pump_started':
      return 'play'
    case 'pump_stopped':
      return 'stop'
    case 'rain_stop':
    case 'rain_delay':
      return 'rain'
    case 'rain_resumed':
    case 'rain_delay_cleared':
      return 'sprout'
    case 'max_runtime':
      return 'clock'
    case 'mode_changed':
      return 'sliders'
    case 'crop_changed':
      return 'leaf'
    case 'forecast_change':
      return 'cloud'
    case 'weather_unavailable':
      return 'alert'
    case 'weather_restored':
      return 'sun'
    case 'device_offline':
      return 'wifiOff'
    case 'device_online':
      return 'wifi'
    default:
      return event.severity === 'info' ? 'info' : 'alert'
  }
}

export function ActivityFeed({ events }: { events: EventOut[] }) {
  const [expanded, setExpanded] = useState(false)
  const now = useNow(15000)

  const collapsible = events.length > VISIBLE_COLLAPSED
  const visible = expanded || !collapsible ? events : events.slice(0, VISIBLE_COLLAPSED)

  return (
    <article className="card feed" aria-label="Activity log">
      <div className="card__head">
        <div>
          <h2 className="card__title">
            Activity
            {events.length > 0 ? <span className="count-pill">{events.length}</span> : null}
          </h2>
          <p className="card__sub">Decisions, weather shifts and safety events.</p>
        </div>
      </div>

      {events.length === 0 ? (
        <div className="feed__empty">
          <span className="feed__empty-icon">
            <Icon name="info" size={18} />
          </span>
          <p>No activity yet — events will appear here as readings arrive.</p>
        </div>
      ) : (
        <>
          <ol className="feed__list">
            {visible.map((event) => (
              <li key={event.id} className={`event event--${event.severity}`}>
                <span className="event__icon" aria-hidden="true">
                  <Icon name={iconFor(event)} size={15} />
                </span>
                <div className="event__body">
                  <p className="event__msg">{event.message}</p>
                  <p className="event__meta">
                    <span className={`event__severity event__severity--${event.severity}`}>
                      {SEVERITY_LABEL[event.severity]}
                    </span>
                    <span aria-hidden="true">·</span>
                    {relativeTime(event.ts, now)}
                  </p>
                </div>
              </li>
            ))}
          </ol>

          {collapsible ? (
            <button type="button" className="feed__more" onClick={() => setExpanded((value) => !value)}>
              {expanded ? 'Show recent only' : `Show all ${events.length} events`}
              <Icon name="chevronDown" size={15} className={expanded ? 'flip' : ''} />
            </button>
          ) : null}
        </>
      )}
    </article>
  )
}
