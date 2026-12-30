import type { ConnectionState } from '../useKhetSense'

const LABELS: Record<ConnectionState, string> = {
  connecting: 'Connecting',
  live: 'Live',
  polling: 'Polling',
  offline: 'Offline',
}

const TITLES: Record<ConnectionState, string> = {
  connecting: 'Connecting to the live feed…',
  live: 'Live updates over WebSocket',
  polling: 'Live socket unavailable — polling every 4 s',
  offline: 'Backend unreachable — retrying',
}

export function Header({ connection }: { connection: ConnectionState }) {
  return (
    <header className="header">
      <div className="header__inner">
        <div className="brand">
          <span className="brand__mark">
            <img src="/brand/khetsense-mark.png" alt="" width={34} height={34} aria-hidden="true" />
          </span>
          <span className="brand__text">
            <span className="brand__name">
              Khet<span className="brand__name-accent">Sense</span>
            </span>
            <span className="brand__tag">Smarter Farming, Stronger Harvests.</span>
          </span>
        </div>

        <span className={`conn conn--${connection}`} title={TITLES[connection]} role="status">
          <span className="conn__dot" aria-hidden="true" />
          {LABELS[connection]}
        </span>
      </div>
    </header>
  )
}
