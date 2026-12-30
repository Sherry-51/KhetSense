"""Application settings loaded from environment variables / .env files."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Root .env first, then backend/.env overrides it. Real env vars win over both.
        env_file=(BASE_DIR.parent / ".env", BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "KhetSense"
    version: str = "0.1.0"

    # ── Device / demo ────────────────────────────────────────────────────────
    device_token: str = "local-device-token"
    simulation_enabled: bool = True

    # ── Weather ──────────────────────────────────────────────────────────────
    weather_provider: Literal["auto", "openweathermap", "openmeteo", "mock"] = "auto"
    openweather_api_key: str = ""
    weather_lat: float = 31.5204
    weather_lon: float = 74.3587
    weather_location_name: str = "Lahore, PK"
    weather_cache_minutes: int = 15
    weather_horizon_hours: int = 6
    rain_probability_threshold: float = 0.5
    rain_mm_threshold: float = 0.5
    display_timezone: str = "Asia/Karachi"

    # ── Decision engine ──────────────────────────────────────────────────────
    tank_low_threshold: float = 15.0
    tank_clear_threshold: float = 20.0
    max_pump_seconds: int = 120
    max_runtime_cooldown_seconds: int = 60
    device_offline_seconds: int = 15
    telemetry_poll_seconds: int = 5

    # ── Storage ──────────────────────────────────────────────────────────────
    data_dir: Path = BASE_DIR / "data"
    static_dir: Path = BASE_DIR / "app" / "static"
    telemetry_retention_days: int = 7
    max_history_points: int = 600

    @property
    def database_path(self) -> Path:
        return self.data_dir / "irrigation.db"

    @property
    def effective_weather_provider(self) -> Literal["openweathermap", "openmeteo", "mock"]:
        if self.weather_provider == "auto":
            # Live by default: OpenWeatherMap if a key is supplied, else keyless Open-Meteo.
            return "openweathermap" if self.openweather_api_key.strip() else "openmeteo"
        return self.weather_provider
