"""Weather forecast providers (OpenWeatherMap, keyless Open-Meteo, built-in mock) and rain analysis."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Callable, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

SLICE_SECONDS = 3 * 3600  # 3-hour forecast buckets (matches the OpenWeatherMap free tier)
OWM_FORECAST_URL = "https://api.openweathermap.org/data/2.5/forecast"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
MOCK_SCENARIOS = ("clear", "rain_soon")

_ICON_MAP = {
    "01": "☀️",
    "02": "🌤️",
    "03": "⛅",
    "04": "☁️",
    "09": "🌦️",
    "10": "🌧️",
    "11": "⛈️",
    "13": "❄️",
    "50": "🌫️",
}


# WMO weather interpretation codes used by Open-Meteo → (description, emoji)
_WMO_CODES: dict[int, tuple[str, str]] = {
    0: ("Clear sky", "☀️"),
    1: ("Mainly clear", "🌤️"),
    2: ("Partly cloudy", "⛅"),
    3: ("Overcast", "☁️"),
    45: ("Fog", "🌫️"),
    48: ("Depositing rime fog", "🌫️"),
    51: ("Light drizzle", "🌦️"),
    53: ("Moderate drizzle", "🌦️"),
    55: ("Dense drizzle", "🌦️"),
    56: ("Light freezing drizzle", "🌧️"),
    57: ("Dense freezing drizzle", "🌧️"),
    61: ("Slight rain", "🌧️"),
    63: ("Moderate rain", "🌧️"),
    65: ("Heavy rain", "🌧️"),
    66: ("Light freezing rain", "🌧️"),
    67: ("Heavy freezing rain", "🌧️"),
    71: ("Slight snow", "❄️"),
    73: ("Moderate snow", "❄️"),
    75: ("Heavy snow", "❄️"),
    77: ("Snow grains", "❄️"),
    80: ("Slight rain showers", "🌦️"),
    81: ("Moderate rain showers", "🌧️"),
    82: ("Violent rain showers", "🌧️"),
    85: ("Slight snow showers", "❄️"),
    86: ("Heavy snow showers", "❄️"),
    95: ("Thunderstorm", "⛈️"),
    96: ("Thunderstorm with slight hail", "⛈️"),
    99: ("Thunderstorm with heavy hail", "⛈️"),
}
_WMO_SEVERITY_ORDER = (
    99, 96, 95, 82, 81, 80, 67, 66, 65, 63, 61, 57, 56, 55, 53, 51,
    86, 85, 75, 73, 71, 77, 48, 45, 3, 2, 1, 0,
)
_WMO_RANK = {code: len(_WMO_SEVERITY_ORDER) - idx for idx, code in enumerate(_WMO_SEVERITY_ORDER)}


def _wmo_code(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def openmeteo_description(code: Any) -> str:
    parsed = _wmo_code(code)
    return _WMO_CODES.get(parsed, ("—", "🌡️"))[0] if parsed is not None else "—"


def openmeteo_icon(code: Any) -> str:
    parsed = _wmo_code(code)
    return _WMO_CODES.get(parsed, ("—", "🌡️"))[1] if parsed is not None else "🌡️"


@dataclass
class WeatherSlice:
    ts: float
    description: str
    icon: str  # emoji
    pop: float  # probability of precipitation, 0..1
    temp: float  # °C
    rain_mm: float = 0.0


@dataclass
class WeatherSnapshot:
    provider: str  # "mock" | "openweathermap" | "openmeteo"
    location: str
    available: bool
    updated_at: float | None
    rain_expected: bool
    rain_eta: float | None
    rain_probability: float
    rain_mm: float
    summary: str
    description: str
    icon: str
    temperature: float | None
    humidity: float | None
    slices: list[WeatherSlice] = field(default_factory=list)
    scenario: str | None = None
    error: str | None = None
    horizon_hours: int = 6
    pop_threshold: float = 0.5
    mm_threshold: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["slices"] = [asdict(s) for s in self.slices]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WeatherSnapshot":
        known = {f for f in cls.__dataclass_fields__ if f != "slices"}
        kwargs = {k: v for k, v in data.items() if k in known}
        kwargs["slices"] = [WeatherSlice(**s) for s in data.get("slices", [])]
        return cls(**kwargs)


# ── Timezone / label helpers ─────────────────────────────────────────────────
def get_tz(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def format_hour(ts: float, tz: ZoneInfo) -> str:
    """'6 PM', '12 AM' style label in the display timezone."""
    dt = datetime.fromtimestamp(ts, tz=tz)
    hour = dt.hour % 12 or 12
    return f"{hour} {dt.strftime('%p')}"


def slice_label(ts: float, now: float, tz: ZoneInfo) -> str:
    if ts <= now + 1800:
        return "Now"
    return format_hour(ts, tz)


# ── Forecast analysis shared by every provider ───────────────────────────────
def analyze_slices(
    slices: list[WeatherSlice],
    *,
    now: float,
    horizon_hours: int,
    pop_threshold: float,
    mm_threshold: float,
    tz: ZoneInfo,
) -> dict[str, Any]:
    """Decide whether rain is expected in the next `horizon_hours` and summarize it.

    A 3-hour slice counts when it overlaps the window `[now, now + horizon_hours]`
    (a slice starting up to 3 h before `now` still covers "now"). It is "rain likely"
    when `pop >= pop_threshold` OR `rain_mm >= mm_threshold`.
    """
    end = now + horizon_hours * 3600.0
    window = [s for s in slices if (s.ts + SLICE_SECONDS) > now and s.ts <= end]
    likely = [s for s in window if s.pop >= pop_threshold or s.rain_mm >= mm_threshold]

    prob = max((s.pop for s in window), default=0.0)
    mm = max((s.rain_mm for s in window), default=0.0)

    if not likely:
        return {
            "rain_expected": False,
            "rain_eta": None,
            "rain_probability": round(prob, 3),
            "rain_mm": round(mm, 2),
            "summary": f"No rain expected in the next {horizon_hours} hours.",
        }

    trigger = min(likely, key=lambda s: s.ts)
    eta = max(trigger.ts, now)
    if eta - now <= 900:
        when = "within the hour"
    else:
        when = f"around {format_hour(eta, tz)}"
    details = [f"{prob * 100:.0f}% chance"]
    if mm >= 0.1:
        details.append(f"{mm:.1f} mm")
    summary = f"Rain likely {when} ({', '.join(details)})."
    return {
        "rain_expected": True,
        "rain_eta": eta,
        "rain_probability": round(prob, 3),
        "rain_mm": round(mm, 2),
        "summary": summary,
    }


def unavailable_snapshot(
    *,
    provider: str,
    location: str,
    now: float,
    error: str,
    horizon_hours: int,
    pop_threshold: float,
    mm_threshold: float,
    scenario: str | None = None,
) -> WeatherSnapshot:
    return WeatherSnapshot(
        provider=provider,
        location=location,
        available=False,
        updated_at=now,
        rain_expected=False,
        rain_eta=None,
        rain_probability=0.0,
        rain_mm=0.0,
        summary="Weather data unavailable — rain check skipped.",
        description="Unavailable",
        icon="⚠️",
        temperature=None,
        humidity=None,
        slices=[],
        scenario=scenario,
        error=error,
        horizon_hours=horizon_hours,
        pop_threshold=pop_threshold,
        mm_threshold=mm_threshold,
    )


# ── Mock provider ────────────────────────────────────────────────────────────
def build_mock_snapshot(
    scenario: str,
    now: float,
    *,
    location: str,
    horizon_hours: int,
    pop_threshold: float,
    mm_threshold: float,
    display_timezone: str,
) -> WeatherSnapshot:
    """Deterministic demo forecast. `clear` → dry; `rain_soon` → rain in ~3 hours."""
    tz = get_tz(display_timezone)
    if scenario == "rain_soon":
        description, icon, temp, humidity = "Partly cloudy", "⛅", 27.5, 48.0
        raw = [
            (0, "Partly cloudy", "⛅", 0.15, 27.5, 0.0),
            (3, "Rain showers", "🌧️", 0.75, 24.0, 3.2),
            (6, "Light rain", "🌦️", 0.55, 23.0, 1.1),
        ]
    else:
        scenario = "clear"
        description, icon, temp, humidity = "Clear sky", "☀️", 29.0, 42.0
        raw = [
            (0, "Clear sky", "☀️", 0.05, 29.0, 0.0),
            (3, "Clear sky", "☀️", 0.05, 30.5, 0.0),
            (6, "Clear sky", "☀️", 0.05, 31.0, 0.0),
        ]
    slices = [
        WeatherSlice(ts=now + hours * 3600.0, description=d, icon=i, pop=p, temp=t, rain_mm=r)
        for hours, d, i, p, t, r in raw
    ]
    analysis = analyze_slices(
        slices,
        now=now,
        horizon_hours=horizon_hours,
        pop_threshold=pop_threshold,
        mm_threshold=mm_threshold,
        tz=tz,
    )
    return WeatherSnapshot(
        provider="mock",
        location=location,
        available=True,
        updated_at=now,
        description=description,
        icon=icon,
        temperature=temp,
        humidity=humidity,
        slices=slices,
        scenario=scenario,
        **analysis,
        horizon_hours=horizon_hours,
        pop_threshold=pop_threshold,
        mm_threshold=mm_threshold,
    )


# ── OpenWeatherMap provider ──────────────────────────────────────────────────
def owm_icon(code: str) -> str:
    code = code or ""
    if code[:2] == "01" and code.endswith("n"):
        return "🌙"
    return _ICON_MAP.get(code[:2], "🌡️")


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def parse_owm_forecast(
    payload: dict[str, Any],
    *,
    now: float,
    location: str,
    horizon_hours: int,
    pop_threshold: float,
    mm_threshold: float,
    display_timezone: str,
) -> WeatherSnapshot:
    """Convert an OpenWeatherMap /data/2.5/forecast response into a WeatherSnapshot."""
    items = payload.get("list") or []
    if not isinstance(items, list) or not items:
        raise ValueError("Forecast payload has no entries")
    tz = get_tz(display_timezone)

    slices: list[WeatherSlice] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            ts = float(item["dt"])
        except (KeyError, TypeError, ValueError):
            continue
        main = item.get("main") or {}
        weather_list = item.get("weather") or [{}]
        weather = weather_list[0] if isinstance(weather_list, list) and weather_list else {}
        rain = item.get("rain") if isinstance(item.get("rain"), dict) else {}
        try:
            rain_mm = float(rain.get("3h", rain.get("1h", 0.0)) or 0.0)
        except (TypeError, ValueError):
            rain_mm = 0.0
        try:
            pop = float(item.get("pop", 0.0) or 0.0)
        except (TypeError, ValueError):
            pop = 0.0
        try:
            temp = float(main.get("temp", 0.0) or 0.0)
        except (TypeError, ValueError):
            temp = 0.0
        slices.append(
            WeatherSlice(
                ts=ts,
                description=_cap(str(weather.get("description") or weather.get("main") or "—")),
                icon=owm_icon(str(weather.get("icon") or "")),
                pop=min(max(pop, 0.0), 1.0),
                temp=temp,
                rain_mm=max(rain_mm, 0.0),
            )
        )
    if not slices:
        raise ValueError("No usable forecast slices")
    slices.sort(key=lambda s: s.ts)

    current = items[0]
    cur_main = current.get("main") or {}
    cur_weather_list = current.get("weather") or [{}]
    cur_weather = cur_weather_list[0] if isinstance(cur_weather_list, list) and cur_weather_list else {}
    try:
        cur_temp = float(cur_main["temp"]) if cur_main.get("temp") is not None else None
    except (TypeError, ValueError):
        cur_temp = None
    try:
        cur_hum = float(cur_main["humidity"]) if cur_main.get("humidity") is not None else None
    except (TypeError, ValueError):
        cur_hum = None

    end = now + horizon_hours * 3600.0
    display_slices = [s for s in slices if (s.ts + SLICE_SECONDS) > now and s.ts <= end] or slices[:3]
    analysis = analyze_slices(
        slices,
        now=now,
        horizon_hours=horizon_hours,
        pop_threshold=pop_threshold,
        mm_threshold=mm_threshold,
        tz=tz,
    )
    return WeatherSnapshot(
        provider="openweathermap",
        location=location,
        available=True,
        updated_at=now,
        description=_cap(str(cur_weather.get("description") or cur_weather.get("main") or "—")),
        icon=owm_icon(str(cur_weather.get("icon") or "")),
        temperature=cur_temp,
        humidity=cur_hum,
        slices=display_slices,
        **analysis,
        horizon_hours=horizon_hours,
        pop_threshold=pop_threshold,
        mm_threshold=mm_threshold,
    )


# ── Open-Meteo provider (keyless live forecast) ──────────────────────────────
def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _list_at(values: Any, index: int) -> Any:
    return values[index] if isinstance(values, list) and index < len(values) else None


def parse_openmeteo_forecast(
    payload: dict[str, Any],
    *,
    now: float,
    location: str,
    horizon_hours: int,
    pop_threshold: float,
    mm_threshold: float,
    display_timezone: str,
) -> WeatherSnapshot:
    """Convert an Open-Meteo /v1/forecast response into a WeatherSnapshot.

    Open-Meteo returns hourly values, which are aggregated into UTC-aligned
    3-hour buckets (rain summed, probability and severity maximised, temperature
    averaged) so the shared rain-window analysis and dashboard timeline work
    unchanged.
    """
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict):
        raise ValueError("Forecast payload has no hourly data")
    times = hourly.get("time")
    if not isinstance(times, list) or not times:
        raise ValueError("Forecast payload has no entries")

    pops = hourly.get("precipitation_probability")
    rains = hourly.get("precipitation")
    temps = hourly.get("temperature_2m")
    codes = hourly.get("weather_code")

    buckets: dict[int, dict[str, list[Any]]] = {}
    for i, raw_ts in enumerate(times):
        ts = _as_float(raw_ts)
        if ts is None:
            continue
        temp = _as_float(_list_at(temps, i))
        if temp is None:
            continue
        pop_pct = _as_float(_list_at(pops, i)) or 0.0
        rain = _as_float(_list_at(rains, i)) or 0.0
        code = _wmo_code(_list_at(codes, i))
        bucket_ts = int(ts // SLICE_SECONDS) * SLICE_SECONDS
        bucket = buckets.setdefault(bucket_ts, {"pops": [], "rains": [], "temps": [], "codes": []})
        bucket["pops"].append(min(max(pop_pct / 100.0, 0.0), 1.0))
        bucket["rains"].append(max(rain, 0.0))
        bucket["temps"].append(temp)
        if code is not None:
            bucket["codes"].append(code)

    if not buckets:
        raise ValueError("No usable forecast slices")

    slices: list[WeatherSlice] = []
    for bucket_ts in sorted(buckets):
        b = buckets[bucket_ts]
        code = max(b["codes"], key=lambda c: _WMO_RANK.get(c, -1)) if b["codes"] else None
        slices.append(
            WeatherSlice(
                ts=float(bucket_ts),
                description=openmeteo_description(code),
                icon=openmeteo_icon(code),
                pop=round(max(b["pops"]), 3),
                temp=round(sum(b["temps"]) / len(b["temps"]), 1),
                rain_mm=round(sum(b["rains"]), 2),
            )
        )

    current = payload.get("current") if isinstance(payload.get("current"), dict) else {}
    cur_temp = _as_float(current.get("temperature_2m"))
    cur_hum = _as_float(current.get("relative_humidity_2m"))
    cur_code = _wmo_code(current.get("weather_code"))
    description = openmeteo_description(cur_code)
    icon = openmeteo_icon(cur_code)
    if cur_code is None:
        covering = next((s for s in slices if s.ts <= now < s.ts + SLICE_SECONDS), None)
        if covering is not None:
            description = covering.description
            icon = covering.icon
            if cur_temp is None:
                cur_temp = covering.temp

    end = now + horizon_hours * 3600.0
    display_slices = [s for s in slices if (s.ts + SLICE_SECONDS) > now and s.ts <= end] or slices[:3]
    analysis = analyze_slices(
        slices,
        now=now,
        horizon_hours=horizon_hours,
        pop_threshold=pop_threshold,
        mm_threshold=mm_threshold,
        tz=get_tz(display_timezone),
    )
    return WeatherSnapshot(
        provider="openmeteo",
        location=location,
        available=True,
        updated_at=now,
        description=description,
        icon=icon,
        temperature=cur_temp,
        humidity=cur_hum,
        slices=display_slices,
        **analysis,
        horizon_hours=horizon_hours,
        pop_threshold=pop_threshold,
        mm_threshold=mm_threshold,
    )


class WeatherProvider(Protocol):
    name: str

    async def fetch(self, now: float) -> WeatherSnapshot: ...


class MockWeatherProvider:
    name = "mock"

    def __init__(
        self,
        get_scenario: Callable[[], str],
        *,
        location: str,
        horizon_hours: int,
        pop_threshold: float,
        mm_threshold: float,
        display_timezone: str,
    ) -> None:
        self._get_scenario = get_scenario
        self.location = location
        self.horizon_hours = horizon_hours
        self.pop_threshold = pop_threshold
        self.mm_threshold = mm_threshold
        self.display_timezone = display_timezone

    async def fetch(self, now: float) -> WeatherSnapshot:
        return build_mock_snapshot(
            self._get_scenario(),
            now,
            location=self.location,
            horizon_hours=self.horizon_hours,
            pop_threshold=self.pop_threshold,
            mm_threshold=self.mm_threshold,
            display_timezone=self.display_timezone,
        )


def _safe_error(exc: Exception, source: str = "OpenWeatherMap") -> str:
    """Turn provider exceptions into short messages without leaking request URLs (API keys)."""
    if isinstance(exc, httpx.TimeoutException):
        return f"{source} request timed out"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{source} returned HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.ConnectError):
        return f"Could not reach {source}"
    if isinstance(exc, ValueError):
        return f"Invalid forecast data: {exc}"
    return f"Weather request failed ({type(exc).__name__})"


class OpenWeatherMapProvider:
    name = "openweathermap"

    def __init__(
        self,
        api_key: str,
        *,
        lat: float,
        lon: float,
        location: str,
        horizon_hours: int,
        pop_threshold: float,
        mm_threshold: float,
        display_timezone: str,
        client: httpx.AsyncClient | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.api_key = api_key
        self.lat = lat
        self.lon = lon
        self.location = location
        self.horizon_hours = horizon_hours
        self.pop_threshold = pop_threshold
        self.mm_threshold = mm_threshold
        self.display_timezone = display_timezone
        self._client = client
        self._timeout = timeout

    async def fetch(self, now: float) -> WeatherSnapshot:
        params = {
            "lat": self.lat,
            "lon": self.lon,
            "appid": self.api_key,
            "units": "metric",
        }
        try:
            if self._client is not None:
                resp = await self._client.get(OWM_FORECAST_URL, params=params)
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    resp = await client.get(OWM_FORECAST_URL, params=params)
            resp.raise_for_status()
            payload = resp.json()
            return parse_owm_forecast(
                payload,
                now=now,
                location=self.location,
                horizon_hours=self.horizon_hours,
                pop_threshold=self.pop_threshold,
                mm_threshold=self.mm_threshold,
                display_timezone=self.display_timezone,
            )
        except Exception as exc:  # noqa: BLE001 — any failure degrades to "unavailable"
            return unavailable_snapshot(
                provider=self.name,
                location=self.location,
                now=now,
                error=_safe_error(exc),
                horizon_hours=self.horizon_hours,
                pop_threshold=self.pop_threshold,
                mm_threshold=self.mm_threshold,
            )


class OpenMeteoProvider:
    name = "openmeteo"

    def __init__(
        self,
        *,
        lat: float,
        lon: float,
        location: str,
        horizon_hours: int,
        pop_threshold: float,
        mm_threshold: float,
        display_timezone: str,
        client: httpx.AsyncClient | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.lat = lat
        self.lon = lon
        self.location = location
        self.horizon_hours = horizon_hours
        self.pop_threshold = pop_threshold
        self.mm_threshold = mm_threshold
        self.display_timezone = display_timezone
        self._client = client
        self._timeout = timeout

    async def fetch(self, now: float) -> WeatherSnapshot:
        params = {
            "latitude": self.lat,
            "longitude": self.lon,
            "current": "temperature_2m,relative_humidity_2m,weather_code",
            "hourly": "precipitation_probability,precipitation,temperature_2m,weather_code",
            "timeformat": "unixtime",
            "timezone": "auto",
            "forecast_days": 2,
        }
        try:
            if self._client is not None:
                resp = await self._client.get(OPEN_METEO_FORECAST_URL, params=params)
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    resp = await client.get(OPEN_METEO_FORECAST_URL, params=params)
            resp.raise_for_status()
            payload = resp.json()
            return parse_openmeteo_forecast(
                payload,
                now=now,
                location=self.location,
                horizon_hours=self.horizon_hours,
                pop_threshold=self.pop_threshold,
                mm_threshold=self.mm_threshold,
                display_timezone=self.display_timezone,
            )
        except Exception as exc:  # noqa: BLE001 — any failure degrades to "unavailable"
            return unavailable_snapshot(
                provider=self.name,
                location=self.location,
                now=now,
                error=_safe_error(exc, source="Open-Meteo"),
                horizon_hours=self.horizon_hours,
                pop_threshold=self.pop_threshold,
                mm_threshold=self.mm_threshold,
            )


def build_weather_provider(
    settings: Any,
    db: Any,
    *,
    client: httpx.AsyncClient | None = None,
) -> WeatherProvider:
    """Pick the provider from settings.

    auto → OpenWeatherMap when an API key is configured, otherwise Open-Meteo
    (keyless live forecast); mock is used only when explicitly selected.
    """
    common = dict(
        location=settings.weather_location_name,
        horizon_hours=settings.weather_horizon_hours,
        pop_threshold=settings.rain_probability_threshold,
        mm_threshold=settings.rain_mm_threshold,
        display_timezone=settings.display_timezone,
    )
    provider = settings.effective_weather_provider
    if provider == "mock":
        return MockWeatherProvider(
            lambda: db.get_setting("mock_weather_scenario") or "clear", **common
        )
    if provider == "openmeteo":
        return OpenMeteoProvider(
            lat=settings.weather_lat,
            lon=settings.weather_lon,
            client=client,
            **common,
        )
    return OpenWeatherMapProvider(
        settings.openweather_api_key.strip(),
        lat=settings.weather_lat,
        lon=settings.weather_lon,
        client=client,
        **common,
    )


class WeatherService:
    """Caches provider snapshots and picks the active provider."""

    def __init__(
        self,
        settings: Any,
        db: Any,
        provider: WeatherProvider,
        clock: Callable[[], float],
    ) -> None:
        self.settings = settings
        self.db = db
        self.provider = provider
        self.clock = clock
        self._cached: WeatherSnapshot | None = None
        self._load_disk_cache()

    @property
    def provider_name(self) -> str:
        return self.provider.name

    def _load_disk_cache(self) -> None:
        if self.provider.name == "mock":
            return
        try:
            data = self.db.get_json_setting("weather_cache")
            if not isinstance(data, dict) or data.get("provider") != self.provider.name:
                return
            self._cached = WeatherSnapshot.from_dict(data)
        except Exception:  # noqa: BLE001 — missing/corrupt cache (or uninitialised DB) is ignored
            self._cached = None

    def _is_fresh(self, now: float) -> bool:
        if self._cached is None or self._cached.updated_at is None:
            return False
        return (now - self._cached.updated_at) < self.settings.weather_cache_minutes * 60.0

    async def get(self, now: float | None = None, *, force: bool = False) -> WeatherSnapshot:
        now = self.clock() if now is None else now
        if not force and self._is_fresh(now) and self._cached is not None:
            return self._cached
        snapshot = await self.provider.fetch(now)
        self._cached = snapshot
        if snapshot.available and self.provider.name != "mock":
            self.db.set_json_setting("weather_cache", snapshot.to_dict())
        return snapshot

    def peek(self, now: float | None = None) -> WeatherSnapshot:
        """Return the current snapshot without doing any network I/O."""
        now = self.clock() if now is None else now
        if self._cached is not None:
            return self._cached
        return unavailable_snapshot(
            provider=self.provider.name,
            location=self.settings.weather_location_name,
            now=now,
            error="Forecast not loaded yet",
            horizon_hours=self.settings.weather_horizon_hours,
            pop_threshold=self.settings.rain_probability_threshold,
            mm_threshold=self.settings.rain_mm_threshold,
        )
