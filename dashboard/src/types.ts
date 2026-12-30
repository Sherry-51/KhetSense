// Mirrors backend/app/schemas.py — the API contract.

export type Mode = 'auto' | 'manual'
export type Status = 'offline' | 'lockout' | 'watering' | 'rain_delay' | 'cooldown' | 'idle'
export type Severity = 'info' | 'warning' | 'critical'
export type MockScenario = 'clear' | 'rain_soon'
export type SimAction = 'refill_tank' | 'drain_tank' | 'dry_soil'
export type WeatherProvider = 'mock' | 'openweathermap' | 'openmeteo'

export interface CropOut {
  id: string
  name: string
  icon: string
  description: string
  moisture_min: number
  moisture_target: number
  temp_min: number
  temp_max: number
}

export interface DeviceInfo {
  online: boolean
  last_seen: number | null
  source: string
  rssi: number | null
  offline_after_seconds: number
}

export interface Telemetry {
  ts: number
  soil_moisture: number
  temperature: number
  humidity: number
  tank_level: number
}

export interface Irrigation {
  pump_on: boolean
  mode: Mode
  manual_pump: boolean
  reason_code: string
  reason: string
  pump_started_at: number | null
  cooldown_until: number | null
  lockout: boolean
  rain_delay: boolean
  status: Status
}

export interface WeatherSlice {
  ts: number
  label: string
  description: string
  icon: string
  pop: number
  temp: number
  rain_mm: number
}

export interface WeatherOut {
  provider: WeatherProvider
  provider_label: string
  location: string
  available: boolean
  error: string | null
  updated_at: number | null
  horizon_hours: number
  rain_expected: boolean
  rain_eta: number | null
  rain_probability: number
  rain_mm: number
  summary: string
  description: string
  icon: string
  temperature: number | null
  humidity: number | null
  slices: WeatherSlice[]
  scenario: MockScenario | null
  thresholds: { probability: number; mm: number }
}

export interface EventOut {
  id: number
  ts: number
  severity: Severity
  code: string
  message: string
  data: Record<string, unknown>
}

export interface Limits {
  tank_low: number
  tank_clear: number
  max_pump_seconds: number
  max_runtime_cooldown_seconds: number
}

export interface StateOut {
  server_time: number
  app_name: string
  version: string
  simulation_enabled: boolean
  device: DeviceInfo
  telemetry: Telemetry | null
  irrigation: Irrigation
  crop: CropOut
  crops: CropOut[]
  limits: Limits
  weather: WeatherOut
  events: EventOut[]
}

export interface HistoryPoint {
  ts: number
  soil_moisture: number
  tank_level: number
  temperature: number
  humidity: number
  pump_on: boolean
  mode: string
}

export interface HistoryOut {
  minutes: number
  points: HistoryPoint[]
}

export interface SimQueuedOut {
  queued: boolean
  action: SimAction
  value: number
}
