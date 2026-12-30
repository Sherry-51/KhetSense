import { Icon } from './icons'
import type { MockScenario, WeatherOut } from '../types'

interface Props {
  weather: WeatherOut
  busy: string | null
  onScenario: (scenario: MockScenario) => void
  onRefresh: () => void
}

export function WeatherCard({ weather, busy, onScenario, onRefresh }: Props) {
  const isMock = weather.provider === 'mock'
  const refreshing = busy === 'weather:refresh'
  const activeScenario: MockScenario = weather.scenario ?? 'clear'
  const anyBusy = busy !== null

  const nowBits: string[] = []
  if (weather.available) {
    if (weather.description && weather.description !== '—') nowBits.push(`Now: ${weather.description}`)
    if (weather.temperature !== null) nowBits.push(`${Math.round(weather.temperature)}°C`)
    if (weather.humidity !== null) nowBits.push(`${Math.round(weather.humidity)}% RH`)
  }

  const rainPop = Math.round(weather.thresholds.probability * 100)

  return (
    <article className={`card weather ${weather.rain_expected ? 'weather--rain' : ''}`} aria-label="Weather outlook">
      <div className="card__head">
        <div>
          <h2 className="card__title">Weather outlook</h2>
          <p className="card__sub">
            {weather.location} · {weather.provider_label}
          </p>
        </div>
        <button
          type="button"
          className="icon-btn"
          onClick={onRefresh}
          disabled={anyBusy}
          aria-label="Refresh weather"
          title="Refresh weather"
        >
          <Icon name="refresh" size={17} className={refreshing ? 'spin' : ''} />
        </button>
      </div>

      {weather.available ? (
        <>
          <div className={`weather__now ${weather.rain_expected ? 'weather__now--rain' : ''}`}>
            <div className="weather__icon" aria-hidden="true">
              {weather.icon}
            </div>
            <div className="weather__now-text">
              <p className="weather__summary">{weather.summary}</p>
              {nowBits.length > 0 ? <p className="weather__nowline">{nowBits.join(' · ')}</p> : null}
            </div>
          </div>

          {weather.slices.length > 0 ? (
            <div className="weather__slices">
              {weather.slices.map((slice, index) => {
                const wet = slice.pop >= weather.thresholds.probability || slice.rain_mm >= weather.thresholds.mm
                return (
                  <div key={`${slice.ts}-${index}`} className={`slice ${wet ? 'slice--wet' : ''}`}>
                    <span className="slice__label">{slice.label}</span>
                    <span className="slice__icon" aria-hidden="true">
                      {slice.icon}
                    </span>
                    <span className="slice__temp">{slice.temp > 0 ? `${Math.round(slice.temp)}°` : '—'}</span>
                    <span className="slice__pop">
                      {Math.round(slice.pop * 100)}% rain
                      {slice.rain_mm > 0 ? ` · ${slice.rain_mm.toFixed(1)} mm` : ''}
                    </span>
                  </div>
                )
              })}
            </div>
          ) : null}

          <p className="weather__note">
            <Icon name={weather.rain_expected ? 'rain' : 'info'} size={14} />
            <span>
              {weather.rain_expected
                ? `Rain-aware mode: dry soil is not watered while rain is expected within ${weather.horizon_hours} h.`
                : `Rain watch: watering pauses if chance ≥ ${rainPop}% or rain ≥ ${weather.thresholds.mm} mm in the next ${weather.horizon_hours} h.`}
            </span>
          </p>
        </>
      ) : (
        <div className="weather__down" role="status">
          <span className="weather__down-icon" aria-hidden="true">
            ⚠️
          </span>
          <div>
            <p className="weather__summary">Weather data unavailable</p>
            <p className="weather__nowline">{weather.error ?? 'Could not fetch the forecast.'}</p>
            <p className="weather__down-note">Irrigation continues without rain delay (fail-open) and updates automatically when the forecast returns.</p>
          </div>
        </div>
      )}

      {isMock ? (
        <div className="weather__demo">
          <div className="weather__demo-head">
            <Icon name="flask" size={14} />
            <span>Demo forecast</span>
            <span className="weather__demo-hint">switches the forecast instantly</span>
          </div>
          <div className="segmented segmented--full" role="group" aria-label="Mock weather scenario">
            <button
              type="button"
              className={`segmented__btn ${activeScenario === 'clear' ? 'is-active' : ''}`}
              aria-pressed={activeScenario === 'clear'}
              disabled={anyBusy || activeScenario === 'clear'}
              onClick={() => onScenario('clear')}
            >
              <span aria-hidden="true">☀️</span> Clear skies
            </button>
            <button
              type="button"
              className={`segmented__btn ${activeScenario === 'rain_soon' ? 'is-active' : ''}`}
              aria-pressed={activeScenario === 'rain_soon'}
              disabled={anyBusy || activeScenario === 'rain_soon'}
              onClick={() => onScenario('rain_soon')}
            >
              <span aria-hidden="true">🌧️</span> Rain in 3 h
            </button>
          </div>
        </div>
      ) : null}
    </article>
  )
}
