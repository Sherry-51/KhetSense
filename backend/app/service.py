"""IrrigationService — orchestrates storage, decision engine, weather, simulator queue and WebSocket."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from typing import Any, Callable

from .config import Settings
from .crops import DEFAULT_CROPS, DEFAULT_CROP_ID, CropProfile, crop_to_dict
from .db import Database
from .decision import (
    DecisionInput,
    EngineEvent,
    EngineState,
    EngineThresholds,
    derive_status,
    evaluate,
)
from .schemas import ControlIn, DeviceCommandOut, SimCommandOut, SimQueuedOut, TelemetryIn
from .weather import (
    WeatherService,
    WeatherSnapshot,
    build_weather_provider,
    get_tz,
    slice_label,
    unavailable_snapshot,
)

logger = logging.getLogger("khetsense")

SIMULATOR_SOURCE = "simulator"
ESP32_SOURCE = "esp32"
VALID_SOURCES = {SIMULATOR_SOURCE, ESP32_SOURCE}
MOCK_SCENARIOS = ("clear", "rain_soon")

SIM_REFILL_VALUE = 92.0
SIM_DRAIN_VALUE = 8.0


class ServiceError(Exception):
    """Domain error carrying an HTTP status code."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _lower_first(text: str) -> str:
    if not text:
        return text
    return text[0].lower() + text[1:]


class IrrigationService:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        *,
        clock: Callable[[], float] = time.time,
        weather_service: WeatherService | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.clock = clock
        if weather_service is None:
            provider = build_weather_provider(settings, db)
            weather_service = WeatherService(settings, db, provider, clock)
        self.weather = weather_service

        # Crops
        self._crops: list[CropProfile] = []
        self._crops_by_id: dict[str, CropProfile] = {}
        self._active_crop_id: str = DEFAULT_CROP_ID

        # Runtime state
        self.state = EngineState()
        self._latest_telemetry: dict[str, Any] | None = None
        self._last_seen: float | None = None
        self._source: str = "none"
        self._rssi: int | None = None
        self._device_offline_announced = False
        self._weather_prev: tuple[bool, bool] | None = None  # (available, rain_expected)
        self._sim_queue: list[dict[str, Any]] = []

        # Infra
        self._lock = asyncio.Lock()
        self._broadcast_lock = asyncio.Lock()
        self._ws_clients: set[Any] = set()
        self._tasks: list[asyncio.Task[None]] = []
        self._last_prune = 0.0

    # ── Lifecycle ────────────────────────────────────────────────────────────
    async def start(self, *, background: bool = True) -> None:
        self.db.init()
        self.db.seed_crops(DEFAULT_CROPS)
        self._load_crops()

        self._active_crop_id = self._valid_crop_id(self.db.get_setting("active_crop"))
        restored = EngineState.from_dict(self.db.get_json_setting("runtime_state"))
        if restored.mode not in ("auto", "manual"):
            restored.mode = "auto"
        self.state = restored

        last = self.db.last_telemetry()
        if last is not None:
            self._latest_telemetry = {
                "ts": last["ts"],
                "soil_moisture": last["soil_moisture"],
                "temperature": last["temperature"],
                "humidity": last["humidity"],
                "tank_level": last["tank_level"],
            }

        now = self.clock()
        self._last_prune = now
        try:
            snap = await self.weather.get(now, force=True)
        except Exception as exc:  # noqa: BLE001 — never block startup on weather
            logger.exception("Initial weather fetch failed: %s", exc)
            snap = unavailable_snapshot(
                provider=self.weather.provider_name,
                location=self.settings.weather_location_name,
                now=now,
                error="Initial weather fetch failed",
                horizon_hours=self.settings.weather_horizon_hours,
                pop_threshold=self.settings.rain_probability_threshold,
                mm_threshold=self.settings.rain_mm_threshold,
            )
        events = self._weather_events(snap)
        if events:
            self._record_events(events, now)

        if background:
            self._tasks = [
                asyncio.create_task(self._weather_loop(), name="weather-loop"),
                asyncio.create_task(self._monitor_loop(), name="monitor-loop"),
            ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks = []

    def _load_crops(self) -> None:
        crops = self.db.list_crops()
        if not crops:
            crops = list(DEFAULT_CROPS)
        self._crops = crops
        self._crops_by_id = {c.id: c for c in crops}

    def _valid_crop_id(self, crop_id: str | None) -> str:
        if crop_id and crop_id in self._crops_by_id:
            return crop_id
        if DEFAULT_CROP_ID in self._crops_by_id:
            return DEFAULT_CROP_ID
        return self._crops[0].id

    def _active_crop(self) -> CropProfile:
        return self._crops_by_id[self._active_crop_id]

    def _thresholds(self) -> EngineThresholds:
        return EngineThresholds(
            tank_low=float(self.settings.tank_low_threshold),
            tank_clear=float(self.settings.tank_clear_threshold),
            max_pump_seconds=float(self.settings.max_pump_seconds),
            max_runtime_cooldown_seconds=float(self.settings.max_runtime_cooldown_seconds),
        )

    def _decision_input(
        self, now: float, snap: WeatherSnapshot, *, soil: float, tank: float
    ) -> DecisionInput:
        return DecisionInput(
            now=now,
            soil_moisture=soil,
            tank_level=tank,
            profile=self._active_crop(),
            rain_expected=snap.rain_expected,
            rain_summary=snap.summary,
            thresholds=self._thresholds(),
        )

    def _device_online(self, now: float) -> bool:
        return (
            self._last_seen is not None
            and (now - self._last_seen) <= self.settings.device_offline_seconds
        )

    @staticmethod
    def _source_label(source: str) -> str:
        if source == SIMULATOR_SOURCE:
            return "simulator"
        if source == ESP32_SOURCE:
            return "ESP32"
        return "device"

    # ── Persistence helpers ──────────────────────────────────────────────────
    def _record_events(self, events: list[EngineEvent], now: float) -> None:
        for ev in events:
            self.db.insert_event(
                ts=now, severity=ev.severity, code=ev.code, message=ev.message, data=ev.data
            )

    def _save_state(self) -> None:
        self.db.set_json_setting("runtime_state", self.state.to_dict())

    # ── Weather transition tracking ──────────────────────────────────────────
    def _weather_events(self, snap: WeatherSnapshot) -> list[EngineEvent]:
        """Compare the latest snapshot against the previous signature and emit events on change."""
        events: list[EngineEvent] = []
        prev = self._weather_prev
        cur = (snap.available, snap.rain_expected)

        if prev is None:
            if not snap.available:
                events.append(
                    EngineEvent(
                        "warning",
                        "weather_unavailable",
                        "Weather data unavailable — irrigating without rain delay (fail-open).",
                        {"error": snap.error, "provider": snap.provider},
                    )
                )
        elif prev != cur:
            was_available, was_rain = prev
            if was_available and not snap.available:
                events.append(
                    EngineEvent(
                        "warning",
                        "weather_unavailable",
                        "Weather data unavailable — irrigating without rain delay (fail-open).",
                        {"error": snap.error, "provider": snap.provider},
                    )
                )
            elif not was_available and snap.available:
                events.append(
                    EngineEvent("info", "weather_restored", "Weather data restored.", {"provider": snap.provider})
                )
                if snap.rain_expected:
                    events.append(
                        EngineEvent(
                            "warning",
                            "forecast_change",
                            f"Forecast updated — {_lower_first(snap.summary)}",
                            {"rain_expected": True, "summary": snap.summary},
                        )
                    )
            elif was_rain != snap.rain_expected:
                if snap.rain_expected:
                    events.append(
                        EngineEvent(
                            "warning",
                            "forecast_change",
                            f"Forecast updated — {_lower_first(snap.summary)}",
                            {"rain_expected": True, "summary": snap.summary},
                        )
                    )
                else:
                    events.append(
                        EngineEvent(
                            "info",
                            "forecast_change",
                            "Forecast updated — rain is no longer expected; automatic irrigation can resume.",
                            {"rain_expected": False, "summary": snap.summary},
                        )
                    )

        self._weather_prev = cur
        return events

    async def refresh_weather(self, *, force: bool = False) -> WeatherSnapshot:
        now = self.clock()
        snap = await self.weather.get(now, force=force)
        await self._apply_weather(snap, now)
        return snap

    async def _apply_weather(self, snap: WeatherSnapshot, now: float) -> None:
        async with self._lock:
            events = self._weather_events(snap)
            if events and self._latest_telemetry is not None:
                inp = self._decision_input(
                    now,
                    snap,
                    soil=self._latest_telemetry["soil_moisture"],
                    tank=self._latest_telemetry["tank_level"],
                )
                self.state, engine_events = evaluate(self.state, inp)
                events.extend(engine_events)
            if events:
                self._record_events(events, now)
                self._save_state()
        await self.broadcast_state()

    # ── Telemetry (device → backend) ─────────────────────────────────────────
    async def handle_telemetry(
        self,
        payload: TelemetryIn,
        *,
        source: str = ESP32_SOURCE,
        now: float | None = None,
    ) -> DeviceCommandOut:
        now = self.clock() if now is None else now
        if source not in VALID_SOURCES:
            source = ESP32_SOURCE

        snap = await self.weather.get(now)  # refreshes the live cache when stale

        async with self._lock:
            events: list[EngineEvent] = []
            if self._device_offline_announced:
                offline_for = now - (self._last_seen if self._last_seen is not None else now)
                events.append(
                    EngineEvent(
                        "info",
                        "device_online",
                        f"Device back online ({self._source_label(source)}).",
                        {"offline_seconds": round(offline_for, 1), "source": source},
                    )
                )
                self._device_offline_announced = False
            if source != self._source:
                self._rssi = None
            self._last_seen = now
            self._source = source
            if payload.rssi is not None:
                self._rssi = int(payload.rssi)

            crop = self._active_crop()
            inp = DecisionInput(
                now=now,
                soil_moisture=payload.soil_moisture,
                tank_level=payload.tank_level,
                profile=crop,
                rain_expected=snap.rain_expected,
                rain_summary=snap.summary,
                thresholds=self._thresholds(),
            )
            new_state, engine_events = evaluate(self.state, inp)
            self.state = new_state
            events.extend(engine_events)
            events.extend(self._weather_events(snap))

            reading = {
                "ts": now,
                "soil_moisture": payload.soil_moisture,
                "temperature": payload.temperature,
                "humidity": payload.humidity,
                "tank_level": payload.tank_level,
            }
            self._latest_telemetry = reading
            self.db.insert_telemetry(
                ts=now,
                soil_moisture=payload.soil_moisture,
                temperature=payload.temperature,
                humidity=payload.humidity,
                tank_level=payload.tank_level,
                pump_on=new_state.pump_on,
                mode=new_state.mode,
                crop_id=crop.id,
                reason_code=new_state.reason_code,
            )
            self._record_events(events, now)
            self._save_state()

            sim_cmds: list[dict[str, Any]] = []
            if source == SIMULATOR_SOURCE and self.settings.simulation_enabled and self._sim_queue:
                sim_cmds = list(self._sim_queue)
                self._sim_queue.clear()

            command = DeviceCommandOut(
                pump_on=new_state.pump_on,
                mode=new_state.mode,  # type: ignore[arg-type]
                reason_code=new_state.reason_code,
                reason=new_state.reason,
                poll_seconds=self.settings.telemetry_poll_seconds,
                server_time=now,
                crop_id=crop.id,
                profile=crop_to_dict(crop),
                sim_commands=[SimCommandOut(**c) for c in sim_cmds],
            )

        await self.broadcast_state()
        return command

    # ── Dashboard actions ────────────────────────────────────────────────────
    async def set_control(self, req: ControlIn) -> None:
        now = self.clock()
        snap = await self.weather.get(now)
        async with self._lock:
            cur = self.state
            target_mode = req.mode if req.mode is not None else cur.mode
            if req.pump is not None and target_mode != "manual":
                raise ServiceError("Pump can only be toggled in manual mode.", 409)

            new = replace(cur)
            events: list[EngineEvent] = []
            if req.mode is not None and req.mode != cur.mode:
                new.mode = req.mode
                new.manual_pump = False  # manual always starts safely OFF; auto forgets the manual toggle
                events.append(
                    EngineEvent(
                        "info",
                        "mode_changed",
                        (
                            "Switched to manual control — pump follows the dashboard toggle."
                            if req.mode == "manual"
                            else "Switched to automatic weather-aware control."
                        ),
                        {"mode": req.mode},
                    )
                )
            if req.pump is not None:
                new.manual_pump = bool(req.pump)
            self.state = new

            if self._latest_telemetry is not None:
                inp = self._decision_input(
                    now,
                    snap,
                    soil=self._latest_telemetry["soil_moisture"],
                    tank=self._latest_telemetry["tank_level"],
                )
                self.state, engine_events = evaluate(self.state, inp)
                events.extend(engine_events)

            self._record_events(events, now)
            self._save_state()

        await self.broadcast_state()

    async def set_crop(self, crop_id: str) -> None:
        crop = self._crops_by_id.get(crop_id)
        if crop is None:
            raise ServiceError(f"Unknown crop profile: {crop_id}", 404)
        if crop_id == self._active_crop_id:
            return
        now = self.clock()
        snap = await self.weather.get(now)
        async with self._lock:
            previous = self._active_crop()
            self._active_crop_id = crop_id
            self.db.set_setting("active_crop", crop_id)
            events = [
                EngineEvent(
                    "info",
                    "crop_changed",
                    (
                        f"Crop profile changed to {crop.name} — soil "
                        f"{crop.moisture_min:.0f}–{crop.moisture_target:.0f}%, ideal "
                        f"{crop.temp_min:.0f}–{crop.temp_max:.0f}°C."
                    ),
                    {"crop_id": crop_id, "previous": previous.id},
                )
            ]
            if self._latest_telemetry is not None:
                inp = self._decision_input(
                    now,
                    snap,
                    soil=self._latest_telemetry["soil_moisture"],
                    tank=self._latest_telemetry["tank_level"],
                )
                self.state, engine_events = evaluate(self.state, inp)
                events.extend(engine_events)
            self._record_events(events, now)
            self._save_state()
        await self.broadcast_state()

    async def set_mock_weather(self, scenario: str) -> None:
        if self.weather.provider_name != "mock":
            raise ServiceError(
                "Mock weather controls are only available when the mock weather provider is active.",
                409,
            )
        if scenario not in MOCK_SCENARIOS:
            raise ServiceError(f"Unknown mock scenario: {scenario}", 400)
        self.db.set_setting("mock_weather_scenario", scenario)
        now = self.clock()
        snap = await self.weather.get(now, force=True)
        await self._apply_weather(snap, now)

    def enqueue_sim_command(self, action: str) -> SimQueuedOut:
        if not self.settings.simulation_enabled:
            raise ServiceError("Simulator controls are disabled.", 404)
        if action == "refill_tank":
            value = SIM_REFILL_VALUE
        elif action == "drain_tank":
            value = SIM_DRAIN_VALUE
        elif action == "dry_soil":
            value = float(max(12.0, round(self._active_crop().moisture_min - 10.0, 1)))
        else:
            raise ServiceError(f"Unknown simulator action: {action}", 400)
        self._sim_queue.append({"action": action, "value": value})
        return SimQueuedOut(queued=True, action=action, value=value)  # type: ignore[arg-type]

    # ── Queries ──────────────────────────────────────────────────────────────
    def _weather_out(self, snap: WeatherSnapshot, now: float) -> dict[str, Any]:
        tz = get_tz(self.settings.display_timezone)
        provider = self.weather.provider_name
        provider_label = {
            "mock": "Mock forecast",
            "openweathermap": "OpenWeatherMap",
            "openmeteo": "Open-Meteo",
        }.get(provider, provider)
        return {
            "provider": provider,
            "provider_label": provider_label,
            "location": snap.location or self.settings.weather_location_name,
            "available": snap.available,
            "error": snap.error,
            "updated_at": snap.updated_at,
            "horizon_hours": snap.horizon_hours,
            "rain_expected": snap.rain_expected,
            "rain_eta": snap.rain_eta,
            "rain_probability": snap.rain_probability,
            "rain_mm": snap.rain_mm,
            "summary": snap.summary,
            "description": snap.description,
            "icon": snap.icon,
            "temperature": snap.temperature,
            "humidity": snap.humidity,
            "slices": [
                {
                    "ts": s.ts,
                    "label": slice_label(s.ts, now, tz),
                    "description": s.description,
                    "icon": s.icon,
                    "pop": s.pop,
                    "temp": s.temp,
                    "rain_mm": s.rain_mm,
                }
                for s in snap.slices
            ],
            "scenario": snap.scenario if provider == "mock" else None,
            "thresholds": {
                "probability": snap.pop_threshold,
                "mm": snap.mm_threshold,
            },
        }

    def get_state(self) -> dict[str, Any]:
        now = self.clock()
        snap = self.weather.peek(now)
        device_online = self._device_online(now)
        state = self.state
        crop = self._active_crop()
        return {
            "server_time": now,
            "app_name": self.settings.app_name,
            "version": self.settings.version,
            "simulation_enabled": self.settings.simulation_enabled,
            "device": {
                "online": device_online,
                "last_seen": self._last_seen,
                "source": self._source,
                "rssi": self._rssi,
                "offline_after_seconds": self.settings.device_offline_seconds,
            },
            "telemetry": dict(self._latest_telemetry) if self._latest_telemetry else None,
            "irrigation": {
                "pump_on": state.pump_on,
                "mode": state.mode,
                "manual_pump": state.manual_pump,
                "reason_code": state.reason_code,
                "reason": state.reason,
                "pump_started_at": state.pump_started_at,
                "cooldown_until": state.cooldown_until,
                "lockout": state.lockout,
                "rain_delay": state.rain_delay,
                "status": derive_status(state, device_online),
            },
            "crop": crop_to_dict(crop),
            "crops": [crop_to_dict(c) for c in self._crops],
            "limits": {
                "tank_low": float(self.settings.tank_low_threshold),
                "tank_clear": float(self.settings.tank_clear_threshold),
                "max_pump_seconds": int(self.settings.max_pump_seconds),
                "max_runtime_cooldown_seconds": int(self.settings.max_runtime_cooldown_seconds),
            },
            "weather": self._weather_out(snap, now),
            "events": self.db.list_events(30),
        }

    def get_history(self, minutes: int, max_points: int | None = None) -> dict[str, Any]:
        now = self.clock()
        minutes = max(1, min(int(minutes), 7 * 24 * 60))
        limit = max_points if max_points is not None else self.settings.max_history_points
        limit = max(50, min(int(limit), 2000))
        points = self.db.history(now - minutes * 60.0, limit)
        return {"minutes": minutes, "points": points}

    def get_events(self, limit: int = 50) -> dict[str, Any]:
        return {"events": self.db.list_events(limit)}

    # ── WebSocket fan-out ────────────────────────────────────────────────────
    async def register_ws(self, ws: Any) -> None:
        self._ws_clients.add(ws)
        try:
            await ws.send_json({"type": "state", "data": self.get_state()})
        except Exception:
            self._ws_clients.discard(ws)
            raise

    def unregister_ws(self, ws: Any) -> None:
        self._ws_clients.discard(ws)

    async def broadcast_state(self) -> None:
        if not self._ws_clients:
            return
        payload = {"type": "state", "data": self.get_state()}
        async with self._broadcast_lock:
            dead: list[Any] = []
            for ws in list(self._ws_clients):
                try:
                    await ws.send_json(payload)
                except Exception:  # noqa: BLE001 — drop broken sockets silently
                    dead.append(ws)
            for ws in dead:
                self._ws_clients.discard(ws)

    # ── Background loops ─────────────────────────────────────────────────────
    async def monitor_once(self) -> None:
        """Flag the device offline when telemetry stops arriving."""
        now = self.clock()
        went_offline = False
        async with self._lock:
            if (
                self._last_seen is not None
                and not self._device_offline_announced
                and (now - self._last_seen) > self.settings.device_offline_seconds
            ):
                self._device_offline_announced = True
                went_offline = True
                last_seen = self._last_seen
                source = self._source
                self.db.insert_event(
                    ts=now,
                    severity="warning",
                    code="device_offline",
                    message=(
                        f"Device offline — no telemetry from the {self._source_label(source)} "
                        f"for more than {self.settings.device_offline_seconds}s."
                    ),
                    data={"last_seen": last_seen, "source": source},
                )
        if went_offline:
            await self.broadcast_state()

    async def _weather_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(30)
                try:
                    await self.refresh_weather(force=False)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    logger.exception("Weather refresh loop error")
        except asyncio.CancelledError:
            pass

    async def _monitor_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(2)
                try:
                    await self.monitor_once()
                    now = self.clock()
                    if now - self._last_prune > 3600:
                        self._last_prune = now
                        self.db.prune_telemetry(now - self.settings.telemetry_retention_days * 86400.0)
                        self.db.prune_events(now - 30 * 86400.0)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    logger.exception("Monitor loop error")
        except asyncio.CancelledError:
            pass
