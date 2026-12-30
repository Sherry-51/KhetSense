"""FastAPI application — REST API, WebSocket live feed and dashboard static hosting."""

from __future__ import annotations

import secrets
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .db import Database
from .schemas import (
    ControlIn,
    CropSelectIn,
    DeviceCommandOut,
    EventsOut,
    HealthOut,
    HistoryOut,
    MockWeatherIn,
    SimQueuedOut,
    StateOut,
    TelemetryIn,
)
from .service import ESP32_SOURCE, SIMULATOR_SOURCE, IrrigationService, ServiceError
from .weather import WeatherService


def create_app(
    settings: Settings | None = None,
    *,
    clock: Callable[[], float] | None = None,
    db: Database | None = None,
    weather_service: WeatherService | None = None,
) -> FastAPI:
    settings = settings or Settings()
    clock = clock or time.time
    database = db or Database(settings.database_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        service = IrrigationService(settings, database, clock=clock, weather_service=weather_service)
        await service.start(background=True)
        app.state.service = service
        try:
            yield
        finally:
            await service.stop()

    app = FastAPI(
        title="KhetSense — Weather-Aware Smart Irrigation",
        description="Local backend for the Weather-Aware Smart Agriculture & Automated Irrigation System.",
        version=settings.version,
        lifespan=lifespan,
    )

    def get_service(request: Request) -> IrrigationService:
        return request.app.state.service

    def require_device_token(x_device_token: str | None = Header(default=None)) -> None:
        provided = x_device_token or ""
        if not secrets.compare_digest(provided, settings.device_token):
            raise HTTPException(status_code=401, detail="Invalid or missing X-Device-Token header")

    @app.exception_handler(ServiceError)
    async def service_error_handler(_: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    # ── Meta ─────────────────────────────────────────────────────────────────
    @app.get("/api/health", response_model=HealthOut)
    async def health(request: Request) -> dict[str, Any]:
        service = get_service(request)
        return {
            "status": "ok",
            "app_name": settings.app_name,
            "version": settings.version,
            "weather_provider": service.weather.provider_name,
            "simulation_enabled": settings.simulation_enabled,
        }

    # ── Device endpoint ──────────────────────────────────────────────────────
    @app.post(
        "/api/device/telemetry",
        response_model=DeviceCommandOut,
        dependencies=[Depends(require_device_token)],
    )
    async def post_telemetry(
        payload: TelemetryIn,
        request: Request,
        x_device_source: str | None = Header(default=None),
    ) -> DeviceCommandOut:
        service = get_service(request)
        source = (
            SIMULATOR_SOURCE
            if (x_device_source or "").strip().lower() == SIMULATOR_SOURCE
            else ESP32_SOURCE
        )
        return await service.handle_telemetry(payload, source=source)

    # ── Dashboard state & history ────────────────────────────────────────────
    @app.get("/api/state", response_model=StateOut)
    async def get_state(request: Request) -> dict[str, Any]:
        return get_service(request).get_state()

    @app.get("/api/history", response_model=HistoryOut)
    async def get_history(
        request: Request,
        minutes: int = Query(default=60, ge=1, le=10080),
        max_points: int | None = Query(default=None, ge=50, le=2000),
    ) -> dict[str, Any]:
        return get_service(request).get_history(minutes=minutes, max_points=max_points)

    @app.get("/api/events", response_model=EventsOut)
    async def get_events(
        request: Request,
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        return get_service(request).get_events(limit=limit)

    # ── Controls ─────────────────────────────────────────────────────────────
    @app.post("/api/control", response_model=StateOut)
    async def post_control(payload: ControlIn, request: Request) -> dict[str, Any]:
        service = get_service(request)
        await service.set_control(payload)
        return service.get_state()

    @app.put("/api/crops/active", response_model=StateOut)
    async def put_active_crop(payload: CropSelectIn, request: Request) -> dict[str, Any]:
        service = get_service(request)
        await service.set_crop(payload.crop_id)
        return service.get_state()

    # ── Weather ──────────────────────────────────────────────────────────────
    @app.post("/api/weather/refresh", response_model=StateOut)
    async def refresh_weather(request: Request) -> dict[str, Any]:
        service = get_service(request)
        await service.refresh_weather(force=True)
        return service.get_state()

    @app.put("/api/demo/weather", response_model=StateOut)
    async def put_mock_weather(payload: MockWeatherIn, request: Request) -> dict[str, Any]:
        service = get_service(request)
        await service.set_mock_weather(payload.scenario)
        return service.get_state()

    # ── Simulator demo commands ──────────────────────────────────────────────
    @app.post("/api/demo/sim/{action}", response_model=SimQueuedOut)
    async def post_sim_command(action: str, request: Request) -> SimQueuedOut:
        return get_service(request).enqueue_sim_command(action)

    # ── WebSocket live feed ──────────────────────────────────────────────────
    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        service: IrrigationService = ws.app.state.service
        await ws.accept()
        try:
            await service.register_ws(ws)
            while True:
                # Dashboard doesn't need to send anything; this just keeps the
                # connection open and detects disconnects.
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001 — dropped/broken socket
            pass
        finally:
            service.unregister_ws(ws)

    # ── Dashboard static files (mounted last so /api and /ws win) ────────────
    static_dir = settings.static_dir
    if (static_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="dashboard")
    else:

        @app.get("/", include_in_schema=False)
        async def root() -> dict[str, str]:
            return {
                "message": "KhetSense API is running, but the dashboard has not been built yet.",
                "hint": "cd dashboard && npm install && npm run build",
                "docs": "/docs",
            }

    return app


app = create_app()
