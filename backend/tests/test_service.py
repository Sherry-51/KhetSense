"""Service-level tests with a fake clock: offline detection, sim queue, persistence."""

from __future__ import annotations

import pytest

from app.db import Database
from app.schemas import TelemetryIn
from app.service import IrrigationService, ServiceError
from tests.helpers import FakeClock, make_settings, post_reading

READING = TelemetryIn(soil_moisture=46, temperature=25, humidity=50, tank_level=50)


async def test_device_offline_detection_and_recovery(settings):
    clock = FakeClock(1_700_000_000.0)
    db = Database(settings.database_path)
    service = IrrigationService(settings, db, clock=clock)
    await service.start(background=False)
    try:
        cmd = await service.handle_telemetry(READING, source="simulator")
        assert cmd.pump_on is True
        st = service.get_state()
        assert st["device"]["online"] is True
        assert st["device"]["source"] == "simulator"
        assert st["irrigation"]["status"] == "watering"

        # 11 seconds without telemetry -> offline event + status
        clock.advance(11)
        await service.monitor_once()
        st = service.get_state()
        assert st["device"]["online"] is False
        assert st["irrigation"]["status"] == "offline"
        assert st["events"][0]["code"] == "device_offline"
        assert st["events"][0]["severity"] == "warning"

        # No duplicate event on subsequent monitor ticks
        clock.advance(5)
        await service.monitor_once()
        events = db.list_events(100)
        assert [e["code"] for e in events].count("device_offline") == 1

        # Telemetry resumes -> device_online event with offline duration
        clock.advance(1)
        await service.handle_telemetry(READING, source="simulator")
        st = service.get_state()
        assert st["device"]["online"] is True
        assert st["irrigation"]["status"] == "watering"
        assert st["events"][0]["code"] == "device_online"
        assert st["events"][0]["data"]["offline_seconds"] == pytest.approx(17.0)
    finally:
        await service.stop()


async def test_sim_commands_only_delivered_to_simulator_source(settings):
    clock = FakeClock()
    service = IrrigationService(settings, Database(settings.database_path), clock=clock)
    await service.start(background=False)
    try:
        queued = service.enqueue_sim_command("dry_soil")
        assert queued.value == 45.0

        # ESP32 polling must not consume the simulator queue
        cmd = await service.handle_telemetry(READING, source="esp32")
        assert cmd.sim_commands == []

        cmd = await service.handle_telemetry(READING, source="simulator")
        assert [(c.action, c.value) for c in cmd.sim_commands] == [("dry_soil", 45.0)]

        cmd = await service.handle_telemetry(READING, source="simulator")
        assert cmd.sim_commands == []
    finally:
        await service.stop()


async def test_simulation_disabled_raises(settings, tmp_path):
    disabled = settings.model_copy(update={"simulation_enabled": False, "data_dir": tmp_path / "d2"})
    service = IrrigationService(disabled, Database(disabled.database_path), clock=FakeClock())
    await service.start(background=False)
    try:
        with pytest.raises(ServiceError) as exc:
            service.enqueue_sim_command("refill_tank")
        assert exc.value.status_code == 404
    finally:
        await service.stop()


async def test_state_persists_across_restart(settings):
    clock = FakeClock(1_700_000_000.0)
    db = Database(settings.database_path)
    service = IrrigationService(settings, db, clock=clock)
    await service.start(background=False)
    await service.handle_telemetry(READING, source="simulator")
    await service.set_crop("tomatoes")
    st = service.get_state()
    assert st["irrigation"]["pump_on"] is True
    assert st["crop"]["id"] == "tomatoes"
    await service.stop()

    # New service instance, same database
    clock2 = FakeClock(1_700_000_100.0)
    service2 = IrrigationService(settings, Database(settings.database_path), clock=clock2)
    await service2.start(background=False)
    try:
        st2 = service2.get_state()
        assert st2["crop"]["id"] == "tomatoes"
        assert st2["irrigation"]["pump_on"] is True
        assert st2["irrigation"]["mode"] == "auto"
        assert st2["telemetry"]["soil_moisture"] == 46.0
        assert st2["telemetry"]["ts"] == 1_700_000_000.0

        # Before the device reconnects, status is offline even though pump state is restored
        assert st2["device"]["online"] is False
        assert st2["irrigation"]["status"] == "offline"

        # First telemetry after restart re-evaluates with the restored state
        cmd = await service2.handle_telemetry(READING, source="simulator")
        assert cmd.pump_on is True
        assert cmd.crop_id == "tomatoes"
        assert service2.get_state()["irrigation"]["status"] == "watering"
    finally:
        await service2.stop()


async def test_unknown_crop_and_bad_control_raise(settings):
    service = IrrigationService(settings, Database(settings.database_path), clock=FakeClock())
    await service.start(background=False)
    try:
        with pytest.raises(ServiceError) as exc:
            await service.set_crop("cactus")
        assert exc.value.status_code == 404

        from app.schemas import ControlIn

        with pytest.raises(ServiceError) as exc:
            await service.set_control(ControlIn(pump=True))  # auto mode
        assert exc.value.status_code == 409

        with pytest.raises(ServiceError) as exc:
            await service.set_mock_weather("tornado")
        assert exc.value.status_code == 400
    finally:
        await service.stop()


def test_service_app_with_real_client_basics(tmp_path):
    """Smoke test that create_app + TestClient with an injected fake clock works end-to-end."""
    from fastapi.testclient import TestClient

    from app.main import create_app

    clock = FakeClock(1_700_000_000.0)
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings, clock=clock)) as c:
        assert post_reading(c, soil=46, tank=50).json()["pump_on"] is True
        clock.advance(2)
        post_reading(c, soil=56, tank=49)
        hist = c.get("/api/history", params={"minutes": 60}).json()["points"]
        assert [p["ts"] for p in hist] == [1_700_000_000.0, 1_700_000_002.0]
