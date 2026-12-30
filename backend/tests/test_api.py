"""API tests via FastAPI TestClient (mock weather, real SQLite in tmp dir)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from tests.helpers import FakeClock, ToggleProvider, make_settings, make_weather_service, post_reading


def codes_of(events: list[dict]) -> list[str]:
    return [e["code"] for e in events]


# ── Basics ───────────────────────────────────────────────────────────────────
def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body == {
        "status": "ok",
        "app_name": "KhetSense",
        "version": "0.1.0",
        "weather_provider": "mock",
        "simulation_enabled": True,
    }


def test_root_hint_when_dashboard_not_built(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "not been built" in r.json()["message"]


def test_openapi_docs_available(client):
    assert client.get("/openapi.json").status_code == 200


def test_initial_state(client):
    r = client.get("/api/state")
    assert r.status_code == 200
    st = r.json()
    assert st["app_name"] == "KhetSense"
    assert st["telemetry"] is None
    assert st["device"]["online"] is False
    assert st["device"]["source"] == "none"
    assert st["irrigation"]["status"] == "offline"
    assert st["irrigation"]["mode"] == "auto"
    assert st["irrigation"]["pump_on"] is False
    assert st["irrigation"]["reason_code"] == "waiting_for_data"
    assert st["crop"]["id"] == "leafy_greens"
    assert [c["id"] for c in st["crops"]] == ["leafy_greens", "tomatoes", "herbs"]
    assert st["crop"]["moisture_min"] == 55.0 and st["crop"]["moisture_target"] == 75.0
    w = st["weather"]
    assert w["provider"] == "mock" and w["available"] is True
    assert w["rain_expected"] is False and w["scenario"] == "clear"
    assert w["summary"] == "No rain expected in the next 6 hours."
    assert len(w["slices"]) == 3 and w["slices"][0]["label"] == "Now"
    assert w["thresholds"] == {"probability": 0.5, "mm": 0.5}
    assert st["limits"] == {
        "tank_low": 15.0,
        "tank_clear": 20.0,
        "max_pump_seconds": 120,
        "max_runtime_cooldown_seconds": 60,
    }
    assert st["events"] == []


# ── Device auth ──────────────────────────────────────────────────────────────
def test_telemetry_requires_valid_token(client):
    assert post_reading(client, soil=46, token=None).status_code == 401
    assert post_reading(client, soil=46, token="wrong").status_code == 401
    r = post_reading(client, soil=46, token="test-token")
    assert r.status_code == 200


def test_telemetry_validation(client):
    r = client.post(
        "/api/device/telemetry",
        json={"soil_moisture": 150, "temperature": 25, "humidity": 50, "tank_level": 50},
        headers={"X-Device-Token": "test-token"},
    )
    assert r.status_code == 422
    r = client.post(
        "/api/device/telemetry",
        json={"soil_moisture": 50},
        headers={"X-Device-Token": "test-token"},
    )
    assert r.status_code == 422


# ── Auto watering cycle ──────────────────────────────────────────────────────
def test_auto_watering_cycle(client):
    # Dry soil -> pump starts
    r = post_reading(client, soil=46, tank=50, rssi=-55)
    assert r.status_code == 200
    cmd = r.json()
    assert cmd["pump_on"] is True
    assert cmd["mode"] == "auto"
    assert cmd["reason_code"] == "low_moisture"
    assert cmd["poll_seconds"] == 5
    assert cmd["crop_id"] == "leafy_greens"
    assert cmd["profile"]["moisture_min"] == 55.0
    assert cmd["sim_commands"] == []

    st = client.get("/api/state").json()
    assert st["device"]["online"] is True
    assert st["device"]["source"] == "esp32"
    assert st["device"]["rssi"] == -55
    assert st["telemetry"]["soil_moisture"] == 46.0
    assert st["telemetry"]["tank_level"] == 50.0
    assert st["irrigation"]["pump_on"] is True
    assert st["irrigation"]["status"] == "watering"
    assert codes_of(st["events"])[0] == "pump_started"
    assert st["events"][0]["severity"] == "info"
    assert "below the 55% minimum" in st["events"][0]["message"]

    # Still below target -> keeps watering
    cmd = post_reading(client, soil=60, tank=48).json()
    assert cmd["pump_on"] is True
    assert cmd["reason_code"] == "watering"

    # Target reached -> pump stops
    cmd = post_reading(client, soil=76, tank=46).json()
    assert cmd["pump_on"] is False
    assert cmd["reason_code"] == "target_reached"
    st = client.get("/api/state").json()
    assert st["irrigation"]["pump_on"] is False
    assert st["irrigation"]["status"] == "idle"
    assert st["events"][0]["code"] == "pump_stopped"
    assert st["events"][0]["data"]["trigger"] == "target_reached"

    # In range -> idle
    cmd = post_reading(client, soil=74, tank=46).json()
    assert cmd["pump_on"] is False
    assert cmd["reason_code"] == "moisture_ok"

    hist = client.get("/api/history", params={"minutes": 60}).json()
    assert hist["minutes"] == 60
    assert len(hist["points"]) == 4
    assert [round(p["soil_moisture"]) for p in hist["points"]] == [46, 60, 76, 74]
    assert [p["pump_on"] for p in hist["points"]] == [True, True, False, False]
    assert hist["points"][0]["ts"] <= hist["points"][-1]["ts"]


# ── Dry-run lockout (USP 3) ──────────────────────────────────────────────────
def test_dry_run_lockout_and_recovery(client):
    cmd = post_reading(client, soil=46, tank=10).json()
    assert cmd["pump_on"] is False
    assert cmd["reason_code"] == "safety_low_water"

    st = client.get("/api/state").json()
    assert st["irrigation"]["lockout"] is True
    assert st["irrigation"]["status"] == "lockout"
    assert st["events"][0]["code"] == "low_water_lockout"
    assert st["events"][0]["severity"] == "critical"

    # Hysteresis: 18% is above 15 but below the 20% clear threshold -> still locked
    cmd = post_reading(client, soil=46, tank=18).json()
    assert cmd["pump_on"] is False
    assert cmd["reason_code"] == "safety_low_water"
    assert client.get("/api/state").json()["irrigation"]["lockout"] is True

    # 25% clears the lockout and watering starts because soil is still dry
    cmd = post_reading(client, soil=46, tank=25).json()
    assert cmd["pump_on"] is True
    assert cmd["reason_code"] == "low_moisture"
    st = client.get("/api/state").json()
    assert st["irrigation"]["lockout"] is False
    assert st["irrigation"]["status"] == "watering"
    assert codes_of(st["events"])[:2] == ["pump_started", "low_water_cleared"]


def test_lockout_stops_active_pump(client):
    assert post_reading(client, soil=46, tank=50).json()["pump_on"] is True
    cmd = post_reading(client, soil=46, tank=12).json()
    assert cmd["pump_on"] is False
    assert cmd["reason_code"] == "safety_low_water"
    st = client.get("/api/state").json()
    assert st["irrigation"]["pump_on"] is False
    assert st["irrigation"]["lockout"] is True
    assert st["events"][0]["code"] == "low_water_lockout"


# ── Manual override ──────────────────────────────────────────────────────────
def test_manual_override_flow(client):
    assert post_reading(client, soil=70, tank=50).json()["reason_code"] == "moisture_ok"

    # Switching to manual starts safely OFF
    r = client.post("/api/control", json={"mode": "manual"})
    assert r.status_code == 200
    st = r.json()
    assert st["irrigation"]["mode"] == "manual"
    assert st["irrigation"]["manual_pump"] is False
    assert st["irrigation"]["pump_on"] is False
    assert st["irrigation"]["reason_code"] == "manual_off"
    assert st["events"][0]["code"] == "mode_changed"

    # Toggle pump ON
    r = client.post("/api/control", json={"pump": True})
    st = r.json()
    assert st["irrigation"]["manual_pump"] is True
    assert st["irrigation"]["pump_on"] is True
    assert st["irrigation"]["reason_code"] == "manual_on"
    assert codes_of(st["events"])[:2] == ["pump_started", "mode_changed"]
    assert st["events"][0]["message"] == "Pump started manually."

    # Manual mode ignores crop target: still pumping at 80% soil
    cmd = post_reading(client, soil=80, tank=50).json()
    assert cmd["pump_on"] is True
    assert cmd["reason_code"] == "manual_on"

    # Toggle pump OFF
    st = client.post("/api/control", json={"pump": False}).json()
    assert st["irrigation"]["pump_on"] is False
    assert st["irrigation"]["reason_code"] == "manual_off"
    assert st["events"][0]["code"] == "pump_stopped"
    assert st["events"][0]["message"] == "Pump stopped manually."

    # Back to auto
    st = client.post("/api/control", json={"mode": "auto"}).json()
    assert st["irrigation"]["mode"] == "auto"
    assert st["irrigation"]["pump_on"] is False
    assert st["irrigation"]["reason_code"] == "moisture_ok"
    assert st["events"][0]["code"] == "mode_changed"

    # Pump cannot be toggled in auto
    r = client.post("/api/control", json={"pump": True})
    assert r.status_code == 409
    assert "manual mode" in r.json()["detail"]

    # Empty control body is rejected
    assert client.post("/api/control", json={}).status_code == 422

    # Combined mode+pump in one request
    st = client.post("/api/control", json={"mode": "manual", "pump": True}).json()
    assert st["irrigation"]["mode"] == "manual"
    assert st["irrigation"]["pump_on"] is True
    assert st["irrigation"]["reason_code"] == "manual_on"
    assert codes_of(st["events"])[:2] == ["pump_started", "mode_changed"]

    # Switching back to auto with soil already >= target stops the pump cleanly
    st = client.post("/api/control", json={"mode": "auto"}).json()
    assert st["irrigation"]["pump_on"] is False
    assert st["irrigation"]["reason_code"] == "target_reached"
    assert codes_of(st["events"])[:2] == ["pump_stopped", "mode_changed"]


def test_manual_blocked_by_lockout(client):
    post_reading(client, soil=70, tank=10)  # lockout even though soil is fine
    st = client.get("/api/state").json()
    assert st["irrigation"]["lockout"] is True
    assert st["irrigation"]["reason_code"] == "safety_low_water"

    st = client.post("/api/control", json={"mode": "manual", "pump": True}).json()
    assert st["irrigation"]["manual_pump"] is True
    assert st["irrigation"]["pump_on"] is False
    assert st["irrigation"]["reason_code"] == "safety_low_water"

    cmd = post_reading(client, soil=46, tank=25).json()
    assert cmd["pump_on"] is True
    assert cmd["reason_code"] == "manual_on"
    st = client.get("/api/state").json()
    assert st["irrigation"]["lockout"] is False
    assert codes_of(st["events"])[:2] == ["pump_started", "low_water_cleared"]


# ── Rain-aware predictive irrigation (USP 1) ─────────────────────────────────
def test_rain_delay_and_resume_with_mock_weather(client):
    post_reading(client, soil=70, tank=50)

    r = client.put("/api/demo/weather", json={"scenario": "rain_soon"})
    assert r.status_code == 200
    st = r.json()
    assert st["weather"]["scenario"] == "rain_soon"
    assert st["weather"]["rain_expected"] is True
    assert st["weather"]["summary"].startswith("Rain likely around ")
    assert st["weather"]["rain_probability"] == 0.75
    assert st["events"][0]["code"] == "forecast_change"
    assert st["events"][0]["severity"] == "warning"

    # Dry soil + rain expected -> delayed, no pump
    cmd = post_reading(client, soil=46, tank=50).json()
    assert cmd["pump_on"] is False
    assert cmd["reason_code"] == "rain_delay"
    st = client.get("/api/state").json()
    assert st["irrigation"]["status"] == "rain_delay"
    assert st["irrigation"]["rain_delay"] is True
    assert st["events"][0]["code"] == "rain_delay"
    assert st["events"][0]["severity"] == "warning"
    assert "rain likely around" in st["events"][0]["message"].lower()
    assert "delayed" in st["irrigation"]["reason"].lower()

    # Repeated dry readings do not spam the event log
    post_reading(client, soil=45, tank=50)
    events = client.get("/api/events", params={"limit": 100}).json()["events"]
    assert [e["code"] for e in events].count("rain_delay") == 1

    # Rain clears -> the engine resumes immediately, even before the next telemetry tick
    st = client.put("/api/demo/weather", json={"scenario": "clear"}).json()
    assert st["weather"]["rain_expected"] is False
    assert st["irrigation"]["pump_on"] is True
    assert st["irrigation"]["reason_code"] == "low_moisture"
    assert codes_of(st["events"])[:3] == ["pump_started", "rain_resumed", "forecast_change"]
    assert st["events"][2]["severity"] == "info"

    # The next telemetry tick keeps watering
    cmd = post_reading(client, soil=45, tank=50).json()
    assert cmd["pump_on"] is True
    assert cmd["reason_code"] == "watering"
    st = client.get("/api/state").json()
    assert st["irrigation"]["status"] == "watering"


def test_rain_stops_active_watering_early(client):
    cmd = post_reading(client, soil=40, tank=50).json()
    assert cmd["pump_on"] is True

    st = client.put("/api/demo/weather", json={"scenario": "rain_soon"}).json()
    assert st["irrigation"]["pump_on"] is False
    assert st["irrigation"]["status"] == "rain_delay"
    assert st["irrigation"]["rain_delay"] is True
    codes = codes_of(st["events"])
    assert codes[:3] == ["rain_delay", "rain_stop", "forecast_change"]
    assert "Pump stopped early" in st["events"][1]["message"]

    # Next telemetry confirms the device received the stop command
    cmd = post_reading(client, soil=40, tank=50).json()
    assert cmd["pump_on"] is False
    assert cmd["reason_code"] == "rain_delay"


def test_mock_weather_requires_mock_provider(tmp_path):
    settings = make_settings(tmp_path, weather_provider="openweathermap", openweather_api_key="k")
    ws = make_weather_service(settings, ToggleProvider(), FakeClock())
    with TestClient(create_app(settings, weather_service=ws)) as c:
        r = c.put("/api/demo/weather", json={"scenario": "rain_soon"})
        assert r.status_code == 409
        assert "mock weather provider" in r.json()["detail"]
        assert c.get("/api/state").json()["weather"]["provider"] == "openweathermap"


def test_rain_delay_resets_when_soil_recovers(client):
    client.put("/api/demo/weather", json={"scenario": "rain_soon"})
    assert post_reading(client, soil=46, tank=50).json()["reason_code"] == "rain_delay"
    cmd = post_reading(client, soil=60, tank=50).json()
    assert cmd["pump_on"] is False
    assert cmd["reason_code"] == "moisture_ok"
    st = client.get("/api/state").json()
    assert st["events"][0]["code"] == "rain_delay_cleared"
    assert st["irrigation"]["rain_delay"] is False


# ── Dynamic crop profiles (USP 2) ────────────────────────────────────────────
def test_crop_switching_changes_thresholds_and_decision(client):
    st = client.put("/api/crops/active", json={"crop_id": "herbs"}).json()
    assert st["crop"]["id"] == "herbs"
    assert st["crop"]["moisture_min"] == 35.0 and st["crop"]["moisture_target"] == 55.0
    assert st["events"][0]["code"] == "crop_changed"

    # 45% soil is fine for herbs
    cmd = post_reading(client, soil=45, tank=50).json()
    assert cmd["pump_on"] is False
    assert cmd["reason_code"] == "moisture_ok"
    assert cmd["profile"]["id"] == "herbs"

    # Tomatoes (min 40): 45% is still fine
    st = client.put("/api/crops/active", json={"crop_id": "tomatoes"}).json()
    assert st["crop"]["id"] == "tomatoes"
    assert post_reading(client, soil=45, tank=50).json()["reason_code"] == "moisture_ok"

    # Leafy greens (min 55): same 45% reading now triggers watering
    st = client.put("/api/crops/active", json={"crop_id": "leafy_greens"}).json()
    assert st["crop"]["moisture_min"] == 55.0
    assert st["irrigation"]["pump_on"] is True  # re-evaluated immediately
    assert st["irrigation"]["reason_code"] == "low_moisture"
    assert codes_of(st["events"])[:2] == ["pump_started", "crop_changed"]

    # While watering under Leafy Greens (target 75), switching to Herbs (target 55)
    # stops the pump at the next reading because 56 >= 55.
    st = client.put("/api/crops/active", json={"crop_id": "leafy_greens"}).json()  # no-op
    cmd = post_reading(client, soil=56, tank=50).json()
    assert cmd["pump_on"] is True  # 56 < 75
    st = client.put("/api/crops/active", json={"crop_id": "herbs"}).json()
    assert st["irrigation"]["pump_on"] is False
    assert st["irrigation"]["reason_code"] == "target_reached"
    assert st["events"][0]["code"] == "pump_stopped"
    assert "Herbs" in st["events"][0]["message"]


def test_crop_switching_unknown_returns_404(client):
    r = client.put("/api/crops/active", json={"crop_id": "cactus"})
    assert r.status_code == 404
    assert "Unknown crop profile" in r.json()["detail"]


def test_crop_switch_persists_in_state(client):
    client.put("/api/crops/active", json={"crop_id": "tomatoes"})
    st = client.get("/api/state").json()
    assert st["crop"]["id"] == "tomatoes"
    assert st["crop"]["icon"] == "🍅"
    assert len(st["crops"]) == 3


# ── Simulator demo commands ──────────────────────────────────────────────────
def test_sim_commands_are_queued_and_delivered_to_simulator(client):
    r = client.post("/api/demo/sim/dry_soil")
    assert r.status_code == 200
    assert r.json() == {"queued": True, "action": "dry_soil", "value": 45.0}  # 55 - 10

    r = client.post("/api/demo/sim/refill_tank")
    assert r.json()["value"] == 92.0
    r = client.post("/api/demo/sim/drain_tank")
    assert r.json()["value"] == 8.0

    cmd = post_reading(client, soil=70, tank=50, source="simulator").json()
    assert cmd["sim_commands"] == [
        {"action": "dry_soil", "value": 45.0},
        {"action": "refill_tank", "value": 92.0},
        {"action": "drain_tank", "value": 8.0},
    ]
    # Queue is drained
    cmd = post_reading(client, soil=70, tank=50, source="simulator").json()
    assert cmd["sim_commands"] == []


def test_dry_soil_uses_active_crop_minimum(client):
    client.put("/api/crops/active", json={"crop_id": "tomatoes"})
    assert client.post("/api/demo/sim/dry_soil").json()["value"] == 30.0  # 40 - 10
    client.put("/api/crops/active", json={"crop_id": "herbs"})
    assert client.post("/api/demo/sim/dry_soil").json()["value"] == 25.0  # 35 - 10


def test_sim_unknown_action_rejected(client):
    r = client.post("/api/demo/sim/launch_rocket")
    assert r.status_code == 400


def test_simulation_disabled_rejects_sim_commands(tmp_path):
    settings = make_settings(tmp_path, simulation_enabled=False)
    with TestClient(create_app(settings)) as c:
        assert c.get("/api/health").json()["simulation_enabled"] is False
        r = c.post("/api/demo/sim/refill_tank")
        assert r.status_code == 404
        assert "disabled" in r.json()["detail"]
        # Regular telemetry still works
        assert post_reading(c, soil=70, tank=50).status_code == 200


# ── Events / history queries ─────────────────────────────────────────────────
def test_events_and_history_endpoints(client):
    # 60 ok -> 50 starts pump -> 45 watering -> 80 target reached -> 75 in range
    for soil in (60, 50, 45, 80, 75):
        post_reading(client, soil=soil, tank=50)

    events = client.get("/api/events", params={"limit": 2}).json()["events"]
    assert len(events) == 2
    assert [e["code"] for e in events] == ["pump_stopped", "pump_started"]
    assert events[0]["id"] > events[1]["id"]

    hist = client.get("/api/history", params={"minutes": 60}).json()
    assert len(hist["points"]) == 5
    assert [p["soil_moisture"] for p in hist["points"]] == [60, 50, 45, 80, 75]
    assert [p["pump_on"] for p in hist["points"]] == [False, True, True, False, False]

    assert client.get("/api/history", params={"minutes": 0}).status_code == 422
    assert client.get("/api/history", params={"minutes": 60, "max_points": 10}).status_code == 422
    assert client.get("/api/events", params={"limit": 0}).status_code == 422


# ── Weather rollback: provider outage (fail-open) + recovery ─────────────────
def test_live_provider_outage_fails_open_and_recovers(tmp_path):
    clock = FakeClock(1_700_000_000.0)
    settings = make_settings(tmp_path, weather_provider="openweathermap", openweather_api_key="k")
    provider = ToggleProvider(available=False, rain=False)
    ws = make_weather_service(settings, provider, clock)
    with TestClient(create_app(settings, clock=clock, weather_service=ws)) as c:
        st = c.get("/api/state").json()
        assert st["weather"]["provider"] == "openweathermap"
        assert st["weather"]["available"] is False
        assert st["weather"]["summary"] == "Weather data unavailable — rain check skipped."
        assert st["weather"]["error"] == "Simulated outage"
        assert st["events"][0]["code"] == "weather_unavailable"
        assert st["events"][0]["severity"] == "warning"

        # Fail-open: dry soil still gets water while weather is unknown
        cmd = post_reading(c, soil=46, tank=50).json()
        assert cmd["pump_on"] is True
        assert cmd["reason_code"] == "low_moisture"

        # Mock controls are rejected for a live provider
        assert c.put("/api/demo/weather", json={"scenario": "rain_soon"}).status_code == 409

        # Provider comes back with rain in the forecast; cache has expired
        provider.available = True
        provider.rain = True
        clock.advance(16 * 60)
        cmd = post_reading(c, soil=40, tank=50).json()
        assert cmd["pump_on"] is False
        assert cmd["reason_code"] == "rain_delay"

        st = c.get("/api/state").json()
        assert st["weather"]["available"] is True
        assert st["weather"]["rain_expected"] is True
        codes = codes_of(st["events"])
        assert "weather_restored" in codes
        assert "forecast_change" in codes
        assert "rain_delay" in codes


def test_weather_refresh_endpoint_forces_fetch(tmp_path):
    clock = FakeClock()
    settings = make_settings(tmp_path, weather_provider="openweathermap", openweather_api_key="k")
    provider = ToggleProvider(available=True, rain=False)
    ws = make_weather_service(settings, provider, clock)
    with TestClient(create_app(settings, clock=clock, weather_service=ws)) as c:
        assert provider.calls == 1  # startup fetch
        r = c.post("/api/weather/refresh")
        assert r.status_code == 200
        assert provider.calls == 2
        c.get("/api/state")
        assert provider.calls == 2  # cached

        # Rain appears on the next manual refresh even without telemetry
        provider.rain = True
        st = c.post("/api/weather/refresh").json()
        assert provider.calls == 3
        assert st["weather"]["rain_expected"] is True
        assert st["events"][0]["code"] == "forecast_change"


# ── Max runtime safety via the API + fake clock ──────────────────────────────
def test_max_runtime_safety_via_api(tmp_path):
    clock = FakeClock(1_700_000_000.0)
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings, clock=clock)) as c:
        assert post_reading(c, soil=46, tank=50).json()["pump_on"] is True
        clock.advance(121)
        cmd = post_reading(c, soil=46, tank=50).json()
        assert cmd["pump_on"] is False
        assert cmd["reason_code"] == "max_runtime"
        st = c.get("/api/state").json()
        assert st["irrigation"]["status"] == "cooldown"
        assert st["events"][0]["code"] == "max_runtime"
        assert st["events"][0]["severity"] == "critical"

        clock.advance(5)
        cmd = post_reading(c, soil=46, tank=50).json()
        assert cmd["pump_on"] is False
        assert cmd["reason_code"] == "max_runtime_cooldown"

        clock.advance(60)
        cmd = post_reading(c, soil=46, tank=50).json()
        assert cmd["pump_on"] is True
        assert cmd["reason_code"] == "low_moisture"


# ── WebSocket live feed ──────────────────────────────────────────────────────
def test_websocket_pushes_state_updates(client):
    with client.websocket_connect("/ws") as ws:
        first = ws.receive_json()
        assert first["type"] == "state"
        assert first["data"]["telemetry"] is None
        assert first["data"]["irrigation"]["status"] == "offline"

        post_reading(client, soil=46, tank=50, rssi=-52)
        msg = ws.receive_json()
        assert msg["type"] == "state"
        data = msg["data"]
        assert data["telemetry"]["soil_moisture"] == 46.0
        assert data["device"]["online"] is True
        assert data["irrigation"]["pump_on"] is True
        assert data["irrigation"]["status"] == "watering"

        st = client.put("/api/crops/active", json={"crop_id": "tomatoes"}).json()
        msg = ws.receive_json()
        assert msg["type"] == "state"
        assert msg["data"]["crop"]["id"] == "tomatoes"
        # 46% is still below the new 65% target, so the pump keeps running
        assert msg["data"]["irrigation"]["reason_code"] == "watering"
        assert st["crop"]["id"] == "tomatoes"
