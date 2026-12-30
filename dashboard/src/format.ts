export function clamp(value: number, low: number, high: number): number {
  return Math.max(low, Math.min(high, value))
}

export function formatClock(ts: number): string {
  const date = new Date(ts * 1000)
  let hours = date.getHours()
  const minutes = date.getMinutes()
  const suffix = hours >= 12 ? 'PM' : 'AM'
  hours = hours % 12
  if (hours === 0) hours = 12
  return `${hours}:${String(minutes).padStart(2, '0')} ${suffix}`
}

export function relativeTime(ts: number, nowMs: number = Date.now()): string {
  const diff = Math.max(0, nowMs / 1000 - ts)
  if (diff < 5) return 'just now'
  if (diff < 60) return `${Math.floor(diff)}s ago`
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`
  return formatClock(ts)
}

/** "0:34" / "2:00" style timer for pump runtime meters. */
export function formatTimer(seconds: number): string {
  const total = Math.max(0, Math.round(seconds))
  const mins = Math.floor(total / 60)
  const secs = total % 60
  return `${mins}:${String(secs).padStart(2, '0')}`
}

export function formatTemp(value: number, digits = 1): string {
  return value.toFixed(digits)
}

export function formatMm(value: number): string {
  return `${value.toFixed(1)} mm`
}
