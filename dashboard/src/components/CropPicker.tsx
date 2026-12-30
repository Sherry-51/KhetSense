import { Icon } from './icons'
import type { CropOut } from '../types'

interface Props {
  crops: CropOut[]
  activeId: string
  busy: string | null
  onSelect: (cropId: string) => void
}

export function CropPicker({ crops, activeId, busy, onSelect }: Props) {
  return (
    <article className="card crops" aria-label="Crop profile">
      <div className="card__head">
        <div>
          <h2 className="card__title">Crop profile</h2>
          <p className="card__sub">Thresholds adapt the moment you switch crops.</p>
        </div>
      </div>

      <div className="crops__list" role="radiogroup" aria-label="Active crop">
        {crops.map((crop) => {
          const active = crop.id === activeId
          const pending = busy === `crop:${crop.id}`
          return (
            <button
              key={crop.id}
              type="button"
              role="radio"
              aria-checked={active}
              className={`crop ${active ? 'crop--active' : ''}`}
              disabled={busy !== null || active}
              onClick={() => onSelect(crop.id)}
            >
              <span className="crop__emoji" aria-hidden="true">
                {crop.icon}
              </span>
              <span className="crop__body">
                <span className="crop__name">{crop.name}</span>
                <span className="crop__desc">{crop.description}</span>
                <span className="crop__stats">
                  <span className="crop__stat">
                    <Icon name="droplet" size={12} />
                    {crop.moisture_min}–{crop.moisture_target}%
                  </span>
                  <span className="crop__stat">
                    <Icon name="thermometer" size={12} />
                    {crop.temp_min}–{crop.temp_max}°C
                  </span>
                </span>
              </span>
              <span className={`crop__radio ${active ? 'crop__radio--on' : ''}`} aria-hidden="true">
                {pending ? <span className="spinner spinner--sm spinner--ink" /> : active ? <Icon name="check" size={13} strokeWidth={2.6} /> : null}
              </span>
            </button>
          )
        })}
      </div>
    </article>
  )
}
