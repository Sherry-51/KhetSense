"""Shared test helpers: fake clock, settings factory, weather test double, HTTP helpers."""

from __future__ import annotations

from typing import Any

from app.config import Settings
from app.db import Database
from app.weather import (
    WeatherService,
    WeatherSnapshot,
    build_mock_snapshot,
    unavailable_snapshot,
)


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += seconds
        return self.t


def make_settings(tmp_path: Any, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = dict(
        _env_file=None,
        data_dir=tmp_path / "data",
        static_dir=tmp_path / "static",
        device_token="test-token",
        simulation_enabled=True,
        weather_provider="mock",
        openweather_api_key="",
        device_offline_seconds=10,
        max_pump_seconds=120,
        max_runtime_cooldown_seconds=60,
        telemetry_poll_seconds=5,
        weather_cache_minutes=15,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def post_reading(
    client: Any,
    *,
    soil: float,
    tank: float = 50.0,
    temp: float = 25.0,
    humid: float = 50.0,
    source: str | None = "esp32",
    token: str | None = "test-token",
    rssi: int | None = None,
) -> Any:
    headers: dict[str, str] = {}
    if token is not None:
        headers["X-Device-Token"] = token
    if source is not None:
        headers["X-Device-Source"] = source
    body: dict[str, Any] = {
        "soil_moisture": soil,
        "temperature": temp,
        "humidity": humid,
        "tank_level": tank,
    }
    if rssi is not None:
        body["rssi"] = rssi
    return client.post("/api/device/telemetry", json=body, headers=headers)


class ToggleProvider:
    """Test weather provider that can be switched between clear / rain / unavailable."""

    name = "openweathermap"

    def __init__(self, *, available: bool = True, rain: bool = False) -> None:
        self.available = available
        self.rain = rain
        self.calls = 0

    async def fetch(self, now: float) -> WeatherSnapshot:
        self.calls += 1
        if not self.available:
            return unavailable_snapshot(
                provider="openweathermap",
                location="Lahore, PK",
                now=now,
                error="Simulated outage",
                horizon_hours=6,
                pop_threshold=0.5,
                mm_threshold=0.5,
            )
        snap = build_mock_snapshot(
            "rain_soon" if self.rain else "clear",
            now,
            location="Lahore, PK",
            horizon_hours=6,
            pop_threshold=0.5,
            mm_threshold=0.5,
            display_timezone="Asia/Karachi",
        )
        snap.provider = "openweathermap"
        snap.scenario = None
        return snap


def make_weather_service(settings: Settings, provider: Any, clock: Any) -> WeatherService:
    db = Database(settings.database_path)
    db.init()
    return WeatherService(settings, db, provider, clock)
