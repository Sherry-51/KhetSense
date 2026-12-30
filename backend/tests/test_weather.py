"""Unit tests for weather analysis, providers (mock, OpenWeatherMap, Open-Meteo) and failure handling."""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest

from app.config import Settings
from app.weather import (
    MockWeatherProvider,
    OpenMeteoProvider,
    OpenWeatherMapProvider,
    WeatherSlice,
    analyze_slices,
    build_mock_snapshot,
    build_weather_provider,
    format_hour,
    get_tz,
    owm_icon,
    parse_openmeteo_forecast,
    parse_owm_forecast,
    slice_label,
)

TZ = get_tz("Asia/Karachi")
# 2026-12-22 12:00 in Lahore (UTC+5)
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=TZ).timestamp()
HOUR = 3600.0


def clear_slices():
    return [
        WeatherSlice(ts=NOW, description="Clear sky", icon="☀️", pop=0.05, temp=29.0, rain_mm=0.0),
        WeatherSlice(ts=NOW + 3 * HOUR, description="Clear sky", icon="☀️", pop=0.05, temp=30.0, rain_mm=0.0),
        WeatherSlice(ts=NOW + 6 * HOUR, description="Clear sky", icon="☀️", pop=0.05, temp=31.0, rain_mm=0.0),
    ]


# ── Time labels ──────────────────────────────────────────────────────────────
def test_format_hour_and_labels():
    assert format_hour(NOW, TZ) == "12 PM"
    assert format_hour(NOW + 3 * HOUR, TZ) == "3 PM"
    assert format_hour(NOW + 6 * HOUR, TZ) == "6 PM"
    assert format_hour(NOW + 12 * HOUR, TZ) == "12 AM"
    midnight = datetime(2026, 12, 22, 0, 5, tzinfo=TZ).timestamp()
    assert format_hour(midnight, TZ) == "12 AM"
    assert slice_label(NOW - 600, NOW, TZ) == "Now"
    assert slice_label(NOW + 1200, NOW, TZ) == "Now"
    assert slice_label(NOW + 3 * HOUR, NOW, TZ) == "3 PM"


def test_unknown_timezone_falls_back_to_utc():
    assert get_tz("Not/AZone").key == "UTC"


# ── analyze_slices ───────────────────────────────────────────────────────────
def analyze(slices, *, horizon=6, pop=0.5, mm=0.5):
    return analyze_slices(
        slices, now=NOW, horizon_hours=horizon, pop_threshold=pop, mm_threshold=mm, tz=TZ
    )


def test_no_rain_expected():
    result = analyze(clear_slices())
    assert result["rain_expected"] is False
    assert result["rain_eta"] is None
    assert result["summary"] == "No rain expected in the next 6 hours."
    assert result["rain_probability"] == 0.05
    assert result["rain_mm"] == 0.0


def test_pop_threshold_is_inclusive():
    slices = clear_slices()
    slices[1].pop = 0.5
    result = analyze(slices)
    assert result["rain_expected"] is True
    assert result["rain_eta"] == NOW + 3 * HOUR
    assert result["summary"] == "Rain likely around 3 PM (50% chance)."


def test_pop_below_threshold_does_not_trigger():
    slices = clear_slices()
    slices[1].pop = 0.49
    assert analyze(slices)["rain_expected"] is False


def test_rain_mm_threshold_triggers_even_with_low_pop():
    slices = clear_slices()
    slices[2].pop = 0.1
    slices[2].rain_mm = 0.5
    slices[2].description = "Light rain"
    result = analyze(slices)
    assert result["rain_expected"] is True
    assert result["rain_eta"] == NOW + 6 * HOUR
    assert result["summary"] == "Rain likely around 6 PM (10% chance, 0.5 mm)."

    slices[2].rain_mm = 0.49
    assert analyze(slices)["rain_expected"] is False


def test_summary_uses_max_probability_and_mm_in_window():
    slices = clear_slices()
    slices[1] = WeatherSlice(ts=NOW + 3 * HOUR, description="Rain", icon="🌧️", pop=0.8, temp=24, rain_mm=2.0)
    slices[2] = WeatherSlice(ts=NOW + 6 * HOUR, description="Rain", icon="🌧️", pop=0.6, temp=23, rain_mm=3.25)
    result = analyze(slices)
    assert result["rain_expected"] is True
    assert result["rain_eta"] == NOW + 3 * HOUR
    assert result["summary"] == "Rain likely around 3 PM (80% chance, 3.2 mm)."
    assert result["rain_probability"] == 0.8
    assert result["rain_mm"] == 3.25


def test_window_excludes_slices_beyond_horizon():
    slices = clear_slices()
    slices[2].pop = 0.9  # at now + 6h -> included for horizon 6
    assert analyze(slices, horizon=6)["rain_expected"] is True
    assert analyze(slices, horizon=3)["rain_expected"] is False  # now + 6h beyond 3h window
    assert analyze(slices, horizon=5)["rain_expected"] is False


def test_slice_overlapping_now_counts_as_rain_now():
    slices = [WeatherSlice(ts=NOW - 2 * HOUR, description="Rain", icon="🌧️", pop=0.9, temp=24, rain_mm=1.0)]
    result = analyze(slices)
    assert result["rain_expected"] is True
    assert result["rain_eta"] == NOW
    assert result["summary"] == "Rain likely within the hour (90% chance, 1.0 mm)."


def test_stale_slice_entirely_in_the_past_is_ignored():
    slices = [WeatherSlice(ts=NOW - 4 * HOUR, description="Rain", icon="🌧️", pop=0.9, temp=24, rain_mm=4.0)]
    result = analyze(slices)
    assert result["rain_expected"] is False


def test_rain_within_15_minutes_says_within_the_hour():
    slices = [WeatherSlice(ts=NOW + 600, description="Rain", icon="🌧️", pop=0.7, temp=24, rain_mm=0.0)]
    assert "within the hour" in analyze(slices)["summary"]
    slices = [WeatherSlice(ts=NOW + 3600, description="Rain", icon="🌧️", pop=0.7, temp=24, rain_mm=0.0)]
    assert "around 1 PM" in analyze(slices)["summary"]


def test_custom_thresholds_respected():
    slices = clear_slices()
    slices[1].pop = 0.3
    assert analyze(slices, pop=0.5)["rain_expected"] is False
    assert analyze(slices, pop=0.3)["rain_expected"] is True


def test_empty_slices_is_no_rain():
    result = analyze([])
    assert result["rain_expected"] is False
    assert result["rain_probability"] == 0.0
    assert result["summary"] == "No rain expected in the next 6 hours."


# ── Mock scenario ────────────────────────────────────────────────────────────
def mock(scenario: str, horizon: int = 6):
    return build_mock_snapshot(
        scenario,
        NOW,
        location="Lahore, PK",
        horizon_hours=horizon,
        pop_threshold=0.5,
        mm_threshold=0.5,
        display_timezone="Asia/Karachi",
    )


def test_mock_clear_scenario():
    snap = mock("clear")
    assert snap.provider == "mock"
    assert snap.available is True
    assert snap.scenario == "clear"
    assert snap.rain_expected is False
    assert snap.summary == "No rain expected in the next 6 hours."
    assert snap.description == "Clear sky" and snap.icon == "☀️"
    assert snap.temperature == 29.0 and snap.humidity == 42.0
    assert len(snap.slices) == 3


def test_mock_rain_soon_scenario():
    snap = mock("rain_soon")
    assert snap.rain_expected is True
    assert snap.rain_eta == NOW + 3 * HOUR
    assert snap.rain_probability == 0.75
    assert snap.rain_mm == 3.2
    assert snap.summary == "Rain likely around 3 PM (75% chance, 3.2 mm)."
    assert snap.scenario == "rain_soon"
    assert snap.slices[1].icon == "🌧️"


def test_mock_rain_soon_respects_horizon():
    snap = mock("rain_soon", horizon=2)  # rain slice at +3h is outside a 2h horizon
    assert snap.rain_expected is False


def test_mock_unknown_scenario_defaults_to_clear():
    snap = mock("tornado")
    assert snap.scenario == "clear"
    assert snap.rain_expected is False


def test_snapshot_dict_roundtrip():
    from app.weather import WeatherSnapshot

    snap = mock("rain_soon")
    restored = WeatherSnapshot.from_dict(snap.to_dict())
    assert restored == snap


# ── OpenWeatherMap parsing ───────────────────────────────────────────────────
def owm_payload() -> dict:
    def item(dt, *, temp=25.0, humidity=50, desc="clear sky", icon="01d", pop=0.0, rain_3h=None):
        d: dict = {
            "dt": int(dt),
            "main": {"temp": temp, "humidity": humidity},
            "weather": [{"main": desc.title(), "description": desc, "icon": icon}],
            "pop": pop,
        }
        if rain_3h is not None:
            d["rain"] = {"3h": rain_3h}
        return d

    return {
        "cod": "200",
        "city": {"name": "Lahore"},
        "list": [
            item(NOW - 600, temp=30.0, humidity=60, desc="clear sky", icon="01d", pop=0.0),
            item(NOW + 11400, temp=26.0, humidity=70, desc="light rain", icon="10d", pop=0.7, rain_3h=1.5),
            item(NOW + 22200, temp=25.0, humidity=65, desc="scattered clouds", icon="03d", pop=0.2, rain_3h=0.0),
            item(NOW + 33000, temp=22.0, humidity=80, desc="heavy rain", icon="10d", pop=0.9, rain_3h=5.0),
        ],
    }


def parse(payload):
    return parse_owm_forecast(
        payload,
        now=NOW,
        location="Lahore, PK",
        horizon_hours=6,
        pop_threshold=0.5,
        mm_threshold=0.5,
        display_timezone="Asia/Karachi",
    )


def test_parse_owm_forecast_rain_within_horizon():
    snap = parse(owm_payload())
    assert snap.provider == "openweathermap"
    assert snap.available is True
    assert snap.rain_expected is True
    assert snap.rain_eta == NOW + 11400
    assert snap.rain_probability == 0.7
    assert snap.rain_mm == 1.5
    # "3 PM"-ish label derived from epoch; summary mentions rain + chance + mm
    assert snap.summary.startswith("Rain likely around ")
    assert "(70% chance, 1.5 mm)." in snap.summary
    # Current conditions come from the first list item
    assert snap.description == "Clear sky"
    assert snap.icon == "☀️"
    assert snap.temperature == 30.0
    assert snap.humidity == 60.0
    # Only slices overlapping the 6h window are displayed: the +22200s slice (6.17h)
    # and the +33000s heavy rain slice are both outside the window.
    assert len(snap.slices) == 2
    assert snap.slices[1].description == "Light rain"
    assert snap.slices[1].icon == "🌧️"
    assert snap.slices[1].rain_mm == 1.5
    assert snap.slices[1].pop == 0.7


def test_parse_owm_forecast_dry_when_rain_beyond_horizon_only():
    payload = owm_payload()
    payload["list"] = [payload["list"][0], payload["list"][2], payload["list"][3]]
    snap = parse(payload)
    assert snap.rain_expected is False
    assert snap.summary == "No rain expected in the next 6 hours."


def test_parse_owm_forecast_skips_bad_items_and_handles_missing_fields():
    payload = {
        "list": [
            {"dt": NOW - 100, "main": {"temp": 25}, "weather": [{"description": "haze", "icon": "50d"}], "pop": 0.0},
            {"dt": "bad"},
            "garbage",
            {"dt": NOW + 3 * HOUR, "pop": 0.8, "weather": [{"icon": "10n"}]},  # missing main/desc/rain
        ]
    }
    snap = parse(payload)
    assert snap.rain_expected is True
    assert snap.rain_eta == NOW + 3 * HOUR
    assert snap.icon == "🌫️"
    assert snap.description == "Haze"
    assert snap.temperature == 25.0
    assert snap.humidity is None
    assert snap.slices[0].description == "Haze"
    assert snap.slices[1].description == "—"
    assert snap.slices[1].temp == 0.0
    assert snap.slices[1].icon == "🌧️"
    assert snap.slices[1].pop == 0.8


def test_parse_owm_rejects_empty_payload():
    with pytest.raises(ValueError):
        parse({"list": []})
    with pytest.raises(ValueError):
        parse({})
    with pytest.raises(ValueError):
        parse({"list": [{"dt": "nope"}]})


def test_owm_icon_mapping():
    assert owm_icon("01d") == "☀️"
    assert owm_icon("01n") == "🌙"
    assert owm_icon("02d") == "🌤️"
    assert owm_icon("03d") == "⛅"
    assert owm_icon("04d") == "☁️"
    assert owm_icon("09d") == "🌦️"
    assert owm_icon("10d") == "🌧️"
    assert owm_icon("11d") == "⛈️"
    assert owm_icon("13d") == "❄️"
    assert owm_icon("50d") == "🌫️"
    assert owm_icon("") == "🌡️"
    assert owm_icon("99x") == "🌡️"


# ── OpenWeatherMap provider (HTTP behaviour) ─────────────────────────────────
def provider_with(handler) -> tuple[OpenWeatherMapProvider, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenWeatherMapProvider(
        "super-secret-key",
        lat=31.5204,
        lon=74.3587,
        location="Lahore, PK",
        horizon_hours=6,
        pop_threshold=0.5,
        mm_threshold=0.5,
        display_timezone="Asia/Karachi",
        client=client,
        timeout=5.0,
    )
    return provider, client


async def test_owm_provider_success_sends_expected_params():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url.copy_with(query=None))
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json=owm_payload())

    provider, client = provider_with(handler)
    async with client:
        snap = await provider.fetch(NOW)
    assert seen["url"] == "https://api.openweathermap.org/data/2.5/forecast"
    assert seen["params"]["lat"] == "31.5204"
    assert seen["params"]["lon"] == "74.3587"
    assert seen["params"]["appid"] == "super-secret-key"
    assert seen["params"]["units"] == "metric"
    assert snap.available is True
    assert snap.rain_expected is True
    assert snap.provider == "openweathermap"


async def test_owm_provider_http_error_is_unavailable_and_hides_key():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"cod": 401, "message": "Invalid API key"})

    provider, client = provider_with(handler)
    async with client:
        snap = await provider.fetch(NOW)
    assert snap.available is False
    assert snap.rain_expected is False
    assert snap.error == "OpenWeatherMap returned HTTP 401"
    assert snap.summary == "Weather data unavailable — rain check skipped."
    assert snap.icon == "⚠️"
    assert snap.slices == []
    assert "super-secret-key" not in (snap.error or "")


async def test_owm_provider_timeout_and_connect_error():
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    provider, client = provider_with(timeout_handler)
    async with client:
        snap = await provider.fetch(NOW)
    assert snap.available is False
    assert snap.error == "OpenWeatherMap request timed out"

    def connect_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    provider, client = provider_with(connect_handler)
    async with client:
        snap = await provider.fetch(NOW)
    assert snap.available is False
    assert snap.error == "Could not reach OpenWeatherMap"


async def test_owm_provider_invalid_json_is_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    provider, client = provider_with(handler)
    async with client:
        snap = await provider.fetch(NOW)
    assert snap.available is False
    assert snap.error is not None and snap.error.startswith("Invalid forecast data")


# ── Open-Meteo provider (keyless live forecast) ──────────────────────────────
def openmeteo_payload() -> dict:
    """Hourly data 06:00–17:00 UTC: dry / rain 09:00–11:00 UTC / dry / clear."""
    start = NOW - 3600.0  # 06:00 UTC = 11:00 PKT
    times = [int(start + i * HOUR) for i in range(12)]
    codes = [3, 3, 3, 61, 61, 61, 2, 2, 2, 0, 0, 0]
    pops = [10, 10, 10, 80, 80, 80, 20, 20, 20, 0, 0, 0]
    rains = [0.0, 0.0, 0.0, 1.5, 1.5, 1.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    temps = [22.0, 22.0, 22.0, 20.0, 20.0, 20.0, 23.0, 23.0, 23.0, 25.0, 25.0, 25.0]
    return {
        "latitude": 31.53,
        "longitude": 74.39,
        "timezone": "Asia/Karachi",
        "current": {
            "time": int(NOW),
            "temperature_2m": 22.5,
            "relative_humidity_2m": 60,
            "weather_code": 2,
        },
        "hourly": {
            "time": times,
            "precipitation_probability": pops,
            "precipitation": rains,
            "temperature_2m": temps,
            "weather_code": codes,
        },
    }


def parse_openmeteo(payload: dict, *, now: float = NOW):
    return parse_openmeteo_forecast(
        payload,
        now=now,
        location="Lahore, PK",
        horizon_hours=6,
        pop_threshold=0.5,
        mm_threshold=0.5,
        display_timezone="Asia/Karachi",
    )


def test_parse_openmeteo_forecast_aggregates_3h_buckets_and_rain_window():
    snap = parse_openmeteo(payload=openmeteo_payload())
    assert snap.provider == "openmeteo"
    assert snap.available is True
    assert snap.location == "Lahore, PK"
    assert snap.description == "Partly cloudy" and snap.icon == "⛅"
    assert snap.temperature == 22.5 and snap.humidity == 60.0

    # 06:00, 09:00, 12:00 UTC buckets overlap the next 6 h; 15:00 UTC is outside.
    assert len(snap.slices) == 3
    dry, wet, later = snap.slices
    assert dry.ts == NOW - HOUR and dry.description == "Overcast" and dry.icon == "☁️"
    assert dry.pop == 0.1 and dry.rain_mm == 0.0 and dry.temp == 22.0
    assert wet.ts == NOW + 2 * HOUR and wet.description == "Slight rain" and wet.icon == "🌧️"
    assert wet.pop == 0.8 and wet.rain_mm == 4.5 and wet.temp == 20.0
    assert later.ts == NOW + 5 * HOUR and later.pop == 0.2 and later.rain_mm == 0.0

    assert snap.rain_expected is True
    assert snap.rain_eta == wet.ts
    assert snap.rain_probability == 0.8
    assert snap.rain_mm == 4.5
    assert snap.summary == "Rain likely around 2 PM (80% chance, 4.5 mm)."
    assert snap.scenario is None


def test_parse_openmeteo_forecast_falls_back_to_covering_slice_without_current():
    payload = openmeteo_payload()
    payload.pop("current")
    snap = parse_openmeteo(payload=payload)
    assert snap.description == "Overcast" and snap.icon == "☁️"
    assert snap.temperature == 22.0 and snap.humidity is None
    assert snap.available is True


def test_parse_openmeteo_forecast_clear_has_no_rain_delay():
    payload = openmeteo_payload()
    payload["hourly"]["precipitation_probability"] = [5] * 12
    payload["hourly"]["precipitation"] = [0.0] * 12
    payload["hourly"]["weather_code"] = [0] * 12
    snap = parse_openmeteo(payload=payload)
    assert snap.rain_expected is False and snap.rain_eta is None
    assert snap.summary == "No rain expected in the next 6 hours."
    assert snap.rain_probability == 0.05 and snap.rain_mm == 0.0


def test_parse_openmeteo_forecast_rejects_empty_or_invalid_payload():
    with pytest.raises(ValueError):
        parse_openmeteo({})
    with pytest.raises(ValueError):
        parse_openmeteo({"hourly": {"time": []}})
    with pytest.raises(ValueError):
        parse_openmeteo({"hourly": {"time": [int(NOW)], "temperature_2m": [None]}})


def openmeteo_provider_with(handler) -> tuple[OpenMeteoProvider, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenMeteoProvider(
        lat=31.5204,
        lon=74.3587,
        location="Lahore, PK",
        horizon_hours=6,
        pop_threshold=0.5,
        mm_threshold=0.5,
        display_timezone="Asia/Karachi",
        client=client,
        timeout=5.0,
    )
    return provider, client


async def test_openmeteo_provider_success_sends_expected_params():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url.copy_with(query=None))
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json=openmeteo_payload())

    provider, client = openmeteo_provider_with(handler)
    async with client:
        snap = await provider.fetch(NOW)
    assert seen["url"] == "https://api.open-meteo.com/v1/forecast"
    assert seen["params"]["latitude"] == "31.5204"
    assert seen["params"]["longitude"] == "74.3587"
    assert seen["params"]["timeformat"] == "unixtime"
    assert "precipitation_probability" in seen["params"]["hourly"]
    assert "temperature_2m" in seen["params"]["current"]
    assert "appid" not in seen["params"]
    assert snap.available is True
    assert snap.provider == "openmeteo"
    assert snap.rain_expected is True


async def test_openmeteo_provider_errors_are_unavailable_with_clear_messages():
    def status_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": True, "reason": "busy"})

    provider, client = openmeteo_provider_with(status_handler)
    async with client:
        snap = await provider.fetch(NOW)
    assert snap.available is False
    assert snap.provider == "openmeteo"
    assert snap.rain_expected is False
    assert snap.error == "Open-Meteo returned HTTP 503"
    assert snap.slices == []

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    provider, client = openmeteo_provider_with(timeout_handler)
    async with client:
        snap = await provider.fetch(NOW)
    assert snap.available is False
    assert snap.error == "Open-Meteo request timed out"

    def connect_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    provider, client = openmeteo_provider_with(connect_handler)
    async with client:
        snap = await provider.fetch(NOW)
    assert snap.available is False
    assert snap.error == "Could not reach Open-Meteo"


def test_auto_weather_provider_prefers_live_with_openmeteo_fallback():
    auto = Settings(_env_file=None, weather_provider="auto", openweather_api_key="")
    assert auto.effective_weather_provider == "openmeteo"
    assert isinstance(build_weather_provider(auto, None), OpenMeteoProvider)

    keyed = Settings(_env_file=None, weather_provider="auto", openweather_api_key="abc")
    assert keyed.effective_weather_provider == "openweathermap"
    assert isinstance(build_weather_provider(keyed, None), OpenWeatherMapProvider)

    assert Settings(_env_file=None, weather_provider="openmeteo").effective_weather_provider == "openmeteo"
    assert Settings(_env_file=None, weather_provider="mock").effective_weather_provider == "mock"
    mock = Settings(_env_file=None, weather_provider="mock")
    assert isinstance(build_weather_provider(mock, None), MockWeatherProvider)
