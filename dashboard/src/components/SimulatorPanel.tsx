import { Icon, type IconName } from './icons'
import type { CropOut, SimAction } from '../types'

interface Props {
  crop: CropOut
  online: boolean
  busy: string | null
  onAction: (action: SimAction) => void
}

interface ActionDef {
  action: SimAction
  title: string
  hint: (crop: CropOut) => string
  icon: IconName
  tone: 'amber' | 'red' | 'sky'
}

const ACTIONS: ActionDef[] = [
  {
    action: 'dry_soil',
    title: 'Dry the soil',
    hint: (crop) => `Drops moisture below the ${crop.name} minimum`,
    icon: 'sun',
    tone: 'amber',
  },
  {
    action: 'drain_tank',
    title: 'Drain the tank',
    hint: () => 'Sets tank to 8% — arms dry-run lockout',
    icon: 'droplet',
    tone: 'red',
  },
  {
    action: 'refill_tank',
    title: 'Refill the tank',
    hint: () => 'Sets tank to 92% — clears the lockout',
    icon: 'tank',
    tone: 'sky',
  },
]

export function SimulatorPanel({ crop, online, busy, onAction }: Props) {
  return (
    <article className="card sim" aria-label="Simulator controls">
      <div className="card__head">
        <div>
          <h2 className="card__title">
            <Icon name="flask" size={17} className="sim__title-icon" />
            Simulator
            <span className="tag-demo">Demo</span>
          </h2>
          <p className="card__sub">Nudge the virtual greenhouse — applied on the next tick (≤ 2 s).</p>
        </div>
      </div>

      {!online ? (
        <p className="sim__offline" role="status">
          <Icon name="wifiOff" size={14} />
          Simulator is offline — commands queue until it reconnects.
        </p>
      ) : null}

      <div className="sim__actions">
        {ACTIONS.map((def) => (
          <button
            key={def.action}
            type="button"
            className="sim-action"
            disabled={busy !== null}
            onClick={() => onAction(def.action)}
          >
            <span className={`sim-action__icon sim-action__icon--${def.tone}`}>
              <Icon name={def.icon} size={17} />
            </span>
            <span className="sim-action__body">
              <span className="sim-action__title">{def.title}</span>
              <span className="sim-action__hint">{def.hint(crop)}</span>
            </span>
            {busy === `sim:${def.action}` ? (
              <span className="spinner spinner--sm spinner--ink" aria-hidden="true" />
            ) : (
              <Icon name="arrowRight" size={16} className="sim-action__arrow" />
            )}
          </button>
        ))}
      </div>
    </article>
  )
}
