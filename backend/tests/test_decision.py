"""Unit tests for the pure decision engine."""

from __future__ import annotations

from app.crops import CROPS_BY_ID, CropProfile
from app.decision import (
    DecisionInput,
    EngineState,
    EngineThresholds,
    derive_status,
    evaluate,
)

TOMATOES = CROPS_BY_ID["tomatoes"]  # min 40, target 65
LEAFY = CROPS_BY_ID["leafy_greens"]  # min 55, target 75
HERBS = CROPS_BY_ID["herbs"]  # min 35, target 55
TH = EngineThresholds(
    tank_low=15.0, tank_clear=20.0, max_pump_seconds=120.0, max_runtime_cooldown_seconds=60.0
)
RAIN_SUMMARY = "Rain likely around 6 PM (75% chance, 3.2 mm)."


def make_input(
    *,
    now: float = 1000.0,
    soil: float = 50.0,
    tank: float = 50.0,
    rain: bool = False,
    summary: str = RAIN_SUMMARY,
    crop: CropProfile = TOMATOES,
    th: EngineThresholds = TH,
) -> DecisionInput:
    return DecisionInput(
        now=now,
        soil_moisture=soil,
        tank_level=tank,
        profile=crop,
        rain_expected=rain,
        rain_summary=summary,
        thresholds=th,
    )


def pumping_state(**overrides) -> EngineState:
    base = dict(
        pump_on=True,
        mode="auto",
        pump_started_at=1000.0,
        reason_code="low_moisture",
        reason="watering",
    )
    base.update(overrides)
    return EngineState(**base)


def codes(events) -> list[str]:
    return [e.code for e in events]


# ── Basic auto logic ─────────────────────────────────────────────────────────
def test_initial_state_waits_for_data():
    state = EngineState()
    assert state.reason_code == "waiting_for_data"
    assert state.pump_on is False
    assert derive_status(state, device_online=True) == "idle"
    assert derive_status(state, device_online=False) == "offline"


def test_in_range_soil_stays_idle():
    new, events = evaluate(EngineState(), make_input(soil=50))
    assert new.pump_on is False
    assert new.reason_code == "moisture_ok"
    assert events == []
    assert new.last_decision_at == 1000.0


def test_dry_soil_starts_pump():
    new, events = evaluate(EngineState(), make_input(soil=35))
    assert new.pump_on is True
    assert new.pump_started_at == 1000.0
    assert new.reason_code == "low_moisture"
    assert codes(events) == ["pump_started"]
    assert events[0].severity == "info"
    assert "below the 40% minimum" in events[0].message
    assert derive_status(new, True) == "watering"


def test_watering_continues_until_target_then_stops():
    state, events = evaluate(EngineState(), make_input(now=1000, soil=35))
    assert state.pump_on is True

    state, events = evaluate(state, make_input(now=1010, soil=50))
    assert state.pump_on is True
    assert state.reason_code == "watering"
    assert events == []

    state, events = evaluate(state, make_input(now=1020, soil=65))  # exactly target
    assert state.pump_on is False
    assert state.pump_started_at is None
    assert state.reason_code == "target_reached"
    assert state.cooldown_until is None
    assert codes(events) == ["pump_stopped"]
    assert events[0].data["trigger"] == "target_reached"
    assert derive_status(state, True) == "idle"

    state, events = evaluate(state, make_input(now=1030, soil=66))
    assert state.pump_on is False
    assert state.reason_code == "moisture_ok"
    assert events == []


def test_pump_keeps_running_between_min_and_target():
    state = pumping_state()
    new, events = evaluate(state, make_input(now=1030, soil=45))  # >= min, < target
    assert new.pump_on is True
    assert new.reason_code == "watering"
    assert events == []


def test_max_runtime_fault_then_cooldown_then_retry():
    state, _ = evaluate(EngineState(), make_input(now=1000, soil=35))
    assert state.pump_on is True

    # 120s exactly -> safety stop
    state, events = evaluate(state, make_input(now=1120, soil=40))
    assert state.pump_on is False
    assert state.reason_code == "max_runtime"
    assert state.cooldown_until == 1180.0
    assert state.cooldown_reason == "max_runtime"
    assert codes(events) == ["max_runtime"]
    assert events[0].severity == "critical"
    assert derive_status(state, True) == "cooldown"

    # During cooldown with dry soil: stays off, no extra events
    state, events = evaluate(state, make_input(now=1130, soil=35))
    assert state.pump_on is False
    assert state.reason_code == "max_runtime_cooldown"
    assert events == []
    assert "50s" in state.reason
    assert derive_status(state, True) == "cooldown"

    # Still cooling down one second before expiry
    state, events = evaluate(state, make_input(now=1179, soil=35))
    assert state.pump_on is False
    assert state.reason_code == "max_runtime_cooldown"
    assert events == []

    # Cooldown expired -> retry
    state, events = evaluate(state, make_input(now=1180, soil=35))
    assert state.pump_on is True
    assert state.pump_started_at == 1180.0
    assert state.reason_code == "low_moisture"
    assert state.cooldown_until is None
    assert codes(events) == ["pump_started"]


def test_runtime_limit_does_not_trigger_before_limit():
    state = pumping_state()
    new, events = evaluate(state, make_input(now=1119, soil=40))
    assert new.pump_on is True
    assert new.reason_code == "watering"
    assert events == []


def test_target_reached_takes_priority_over_runtime_limit():
    state = pumping_state()
    new, events = evaluate(state, make_input(now=1200, soil=66))
    assert new.pump_on is False
    assert new.reason_code == "target_reached"
    assert codes(events) == ["pump_stopped"]


# ── Rain-aware logic (USP 1) ─────────────────────────────────────────────────
def test_rain_delays_irrigation_and_logs_once():
    state, events = evaluate(EngineState(), make_input(soil=35, rain=True))
    assert state.pump_on is False
    assert state.rain_delay is True
    assert state.reason_code == "rain_delay"
    assert codes(events) == ["rain_delay"]
    assert events[0].severity == "warning"
    assert "rain likely around 6 PM" in events[0].message
    assert derive_status(state, True) == "rain_delay"

    state, events = evaluate(state, make_input(now=1010, soil=34, rain=True))
    assert state.pump_on is False
    assert state.reason_code == "rain_delay"
    assert events == []  # no spam


def test_rain_clearing_resumes_irrigation():
    state, _ = evaluate(EngineState(), make_input(soil=35, rain=True))
    assert state.rain_delay is True

    state, events = evaluate(state, make_input(now=1010, soil=34, rain=False))
    assert state.pump_on is True
    assert state.rain_delay is False
    assert state.reason_code == "low_moisture"
    assert codes(events) == ["rain_resumed", "pump_started"]


def test_rain_delay_clears_when_soil_recovers():
    state, _ = evaluate(EngineState(), make_input(soil=35, rain=True))
    state, events = evaluate(state, make_input(now=1010, soil=50, rain=True))
    assert state.pump_on is False
    assert state.rain_delay is False
    assert state.reason_code == "moisture_ok"
    assert codes(events) == ["rain_delay_cleared"]


def test_rain_stops_active_watering_early_when_soil_still_above_min():
    state = pumping_state()
    new, events = evaluate(state, make_input(now=1010, soil=50, rain=True))
    assert new.pump_on is False
    assert new.pump_started_at is None
    assert new.rain_delay is False  # soil 50 >= min 40, no delay needed
    assert new.reason_code == "moisture_ok"
    assert codes(events) == ["rain_stop"]
    assert events[0].severity == "warning"
    assert "Pump stopped early" in events[0].message
    assert derive_status(new, True) == "idle"


def test_rain_stops_active_watering_early_and_enters_rain_delay_below_min():
    state = pumping_state()
    new, events = evaluate(state, make_input(now=1010, soil=35, rain=True))
    assert new.pump_on is False
    assert new.rain_delay is True
    assert new.reason_code == "rain_delay"
    assert codes(events) == ["rain_stop", "rain_delay"]
    assert derive_status(new, True) == "rain_delay"


def test_target_reached_takes_priority_over_rain_stop():
    state = pumping_state()
    new, events = evaluate(state, make_input(now=1010, soil=66, rain=True))
    assert new.pump_on is False
    assert new.reason_code == "target_reached"
    assert codes(events) == ["pump_stopped"]


# ── Dry-run protection (USP 3) ───────────────────────────────────────────────
def test_low_tank_locks_out_and_forces_pump_off():
    state, _ = evaluate(EngineState(), make_input(now=1000, soil=35, tank=50))
    assert state.pump_on is True

    state, events = evaluate(state, make_input(now=1010, soil=35, tank=10))
    assert state.pump_on is False
    assert state.pump_started_at is None
    assert state.lockout is True
    assert state.reason_code == "safety_low_water"
    assert codes(events) == ["low_water_lockout"]
    assert events[0].severity == "critical"
    assert derive_status(state, True) == "lockout"


def test_lockout_hysteresis_between_low_and_clear_thresholds():
    state, _ = evaluate(EngineState(), make_input(soil=35, tank=10))
    assert state.lockout is True

    # 15.0 is not below the threshold, but lockout only clears at >= 20
    for tank in (15.0, 16.0, 19.99):
        state, events = evaluate(state, make_input(now=1010, soil=35, tank=tank))
        assert state.lockout is True, f"tank {tank} should stay locked"
        assert state.pump_on is False
        assert state.reason_code == "safety_low_water"
        assert events == []

    state, events = evaluate(state, make_input(now=1020, soil=35, tank=20.0))
    assert state.lockout is False
    assert state.pump_on is True
    assert state.reason_code == "low_moisture"
    assert codes(events) == ["low_water_cleared", "pump_started"]


def test_tank_exactly_at_low_threshold_does_not_lock():
    state = pumping_state()
    new, events = evaluate(state, make_input(now=1010, soil=45, tank=15.0))
    assert new.lockout is False
    assert new.pump_on is True
    assert codes(events) == []

    state2, events = evaluate(pumping_state(), make_input(now=1010, soil=45, tank=14.99))
    assert state2.lockout is True
    assert state2.pump_on is False
    assert codes(events) == ["low_water_lockout"]


def test_lockout_blocks_manual_pump_and_recovers_at_clear_threshold():
    state = EngineState(
        pump_on=True,
        mode="manual",
        manual_pump=True,
        pump_started_at=1000.0,
        reason_code="manual_on",
    )
    state, events = evaluate(state, make_input(now=1010, soil=60, tank=10))
    assert state.pump_on is False
    assert state.lockout is True
    assert state.reason_code == "safety_low_water"
    assert codes(events) == ["low_water_lockout"]

    # Still locked between thresholds, even with manual_pump still True
    state, events = evaluate(state, make_input(now=1020, soil=60, tank=17))
    assert state.pump_on is False
    assert state.lockout is True
    assert state.reason_code == "safety_low_water"
    assert events == []

    # Cleared at 25 -> manual demand starts the pump
    state, events = evaluate(state, make_input(now=1030, soil=60, tank=25))
    assert state.lockout is False
    assert state.pump_on is True
    assert state.reason_code == "manual_on"
    assert codes(events) == ["low_water_cleared", "pump_started"]


def test_low_tank_lockout_also_applies_when_pump_is_idle():
    state, events = evaluate(EngineState(), make_input(soil=70, tank=12))
    assert state.lockout is True
    assert state.pump_on is False
    assert state.reason_code == "safety_low_water"
    assert codes(events) == ["low_water_lockout"]


# ── Manual override ──────────────────────────────────────────────────────────
def test_manual_mode_follows_user_and_ignores_moisture_and_rain():
    state = EngineState(mode="manual", manual_pump=True)
    new, events = evaluate(state, make_input(soil=90, tank=50, rain=True))
    assert new.pump_on is True
    assert new.pump_started_at == 1000.0
    assert new.reason_code == "manual_on"
    assert new.rain_delay is False
    assert codes(events) == ["pump_started"]
    assert events[0].message == "Pump started manually."

    # Keeps running even at/above target
    new, events = evaluate(new, make_input(now=1010, soil=99, tank=50))
    assert new.pump_on is True
    assert events == []


def test_manual_mode_off_stops_pump_without_cooldown():
    state = EngineState(
        mode="manual", manual_pump=False, pump_on=True, pump_started_at=1000.0, reason_code="manual_on"
    )
    new, events = evaluate(state, make_input(now=1010, soil=70))
    assert new.pump_on is False
    assert new.pump_started_at is None
    assert new.reason_code == "manual_off"
    assert new.cooldown_until is None
    assert codes(events) == ["pump_stopped"]
    assert events[0].message == "Pump stopped manually."


def test_manual_mode_off_idle_has_no_events():
    state = EngineState(mode="manual", manual_pump=False)
    new, events = evaluate(state, make_input(soil=20))  # dry soil ignored in manual
    assert new.pump_on is False
    assert new.reason_code == "manual_off"
    assert events == []


def test_manual_on_does_not_restart_pump_event_while_already_running():
    state = EngineState(
        mode="manual", manual_pump=True, pump_on=True, pump_started_at=1000.0, reason_code="manual_on"
    )
    new, events = evaluate(state, make_input(now=1010, soil=50))
    assert new.pump_on is True
    assert new.pump_started_at == 1000.0
    assert events == []


# ── Crop profiles (USP 2) ────────────────────────────────────────────────────
def test_crop_thresholds_change_trigger_point():
    # soil 38%: dry for Tomatoes (min 40) but fine for Herbs (min 35)
    tomatoes_state, t_events = evaluate(EngineState(), make_input(soil=38, crop=TOMATOES))
    assert tomatoes_state.pump_on is True
    assert codes(t_events) == ["pump_started"]

    herbs_state, h_events = evaluate(EngineState(), make_input(soil=38, crop=HERBS))
    assert herbs_state.pump_on is False
    assert herbs_state.reason_code == "moisture_ok"
    assert h_events == []


def test_crop_target_used_when_switching_mid_cycle():
    # Pump started under Tomatoes (min 40, target 65); switching to Herbs (target 55) stops earlier
    state, _ = evaluate(EngineState(), make_input(now=1000, soil=38, crop=TOMATOES))
    assert state.pump_on is True
    state, events = evaluate(state, make_input(now=1010, soil=56, crop=HERBS))
    assert state.pump_on is False
    assert state.reason_code == "target_reached"
    assert codes(events) == ["pump_stopped"]
    assert "Herbs" in events[0].message


def test_leafy_greens_needs_more_water():
    state, events = evaluate(EngineState(), make_input(soil=50, crop=LEAFY))
    assert state.pump_on is True
    assert "Leafy Greens" in events[0].message


# ── Engine state helpers ─────────────────────────────────────────────────────
def test_state_roundtrip_and_unknown_keys():
    state = EngineState(
        pump_on=True,
        mode="manual",
        manual_pump=True,
        lockout=True,
        pump_started_at=123.0,
        cooldown_until=456.0,
        cooldown_reason="max_runtime",
        rain_delay=True,
        reason_code="manual_on",
        reason="x",
        last_decision_at=200.0,
    )
    assert EngineState.from_dict(state.to_dict()) == state
    assert EngineState.from_dict(None) == EngineState()
    restored = EngineState.from_dict({"pump_on": True, "bogus": 1})
    assert restored.pump_on is True
    assert not hasattr(restored, "bogus")
