"""Pydantic request/response schemas (the API contract)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

Mode = Literal["auto", "manual"]
Status = Literal["offline", "lockout", "watering", "rain_delay", "cooldown", "idle"]
Severity = Literal["info", "warning", "critical"]
MockScenario = Literal["clear", "rain_soon"]
SimAction = Literal["refill_tank", "drain_tank", "dry_soil"]


# ── Device → backend ─────────────────────────────────────────────────────────
class TelemetryIn(BaseModel):
    soil_moisture: float = Field(ge=0, le=100, description="Volumetric soil moisture %")
    temperature: float = Field(ge=-40, le=85, description="Ambient temperature °C")
    humidity: float = Field(ge=0, le=100, description="Relative humidity %")
    tank_level: float = Field(ge=0, le=100, description="Reservoir level %")
    rssi: int | None = Field(default=None, description="Wi-Fi RSSI dBm (optional)")


class SimCommandOut(BaseModel):
    action: SimAction
    value: float


class DeviceCommandOut(BaseModel):
    pump_on: bool
    mode: Mode
    reason_code: str
    reason: str
    poll_seconds: int
    server_time: float
    crop_id: str
    profile: dict[str, Any]
    sim_commands: list[SimCommandOut] = Field(default_factory=list)


# ── Dashboard → backend ──────────────────────────────────────────────────────
class ControlIn(BaseModel):
    mode: Mode | None = None
    pump: bool | None = None

    @model_validator(mode="after")
    def _at_least_one(self) -> "ControlIn":
        if self.mode is None and self.pump is None:
            raise ValueError("Provide 'mode' and/or 'pump'")
        return self


class CropSelectIn(BaseModel):
    crop_id: str


class MockWeatherIn(BaseModel):
    scenario: MockScenario


# ── Backend → dashboard ──────────────────────────────────────────────────────
class CropOut(BaseModel):
    id: str
    name: str
    icon: str
    description: str
    moisture_min: float
    moisture_target: float
    temp_min: float
    temp_max: float


class DeviceInfoOut(BaseModel):
    online: bool
    last_seen: float | None
    source: str  # "simulator" | "esp32" | "none"
    rssi: int | None
    offline_after_seconds: int


class TelemetryOut(BaseModel):
    ts: float
    soil_moisture: float
    temperature: float
    humidity: float
    tank_level: float


class IrrigationOut(BaseModel):
    pump_on: bool
    mode: Mode
    manual_pump: bool
    reason_code: str
    reason: str
    pump_started_at: float | None
    cooldown_until: float | None
    lockout: bool
    rain_delay: bool
    status: Status


class WeatherThresholdsOut(BaseModel):
    probability: float
    mm: float


class WeatherSliceOut(BaseModel):
    ts: float
    label: str
    description: str
    icon: str
    pop: float
    temp: float
    rain_mm: float


class WeatherOut(BaseModel):
    provider: Literal["mock", "openweathermap", "openmeteo"]
    provider_label: str
    location: str
    available: bool
    error: str | None
    updated_at: float | None
    horizon_hours: int
    rain_expected: bool
    rain_eta: float | None
    rain_probability: float
    rain_mm: float
    summary: str
    description: str
    icon: str
    temperature: float | None
    humidity: float | None
    slices: list[WeatherSliceOut]
    scenario: MockScenario | None
    thresholds: WeatherThresholdsOut


class EventOut(BaseModel):
    id: int
    ts: float
    severity: Severity
    code: str
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class LimitsOut(BaseModel):
    tank_low: float
    tank_clear: float
    max_pump_seconds: int
    max_runtime_cooldown_seconds: int


class StateOut(BaseModel):
    server_time: float
    app_name: str
    version: str
    simulation_enabled: bool
    device: DeviceInfoOut
    telemetry: TelemetryOut | None
    irrigation: IrrigationOut
    crop: CropOut
    crops: list[CropOut]
    limits: LimitsOut
    weather: WeatherOut
    events: list[EventOut]


class HistoryPointOut(BaseModel):
    ts: float
    soil_moisture: float
    tank_level: float
    temperature: float
    humidity: float
    pump_on: bool
    mode: str


class HistoryOut(BaseModel):
    minutes: int
    points: list[HistoryPointOut]


class EventsOut(BaseModel):
    events: list[EventOut]


class SimQueuedOut(BaseModel):
    queued: bool
    action: SimAction
    value: float


class HealthOut(BaseModel):
    status: Literal["ok"]
    app_name: str
    version: str
    weather_provider: Literal["mock", "openweathermap", "openmeteo"]
    simulation_enabled: bool
