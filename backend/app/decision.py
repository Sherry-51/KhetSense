"""Pure decision engine — weather-aware, crop-profile-driven irrigation control.

No I/O happens here: given the previous engine state, a telemetry reading, the active
crop profile and the current rain outlook, `evaluate()` returns the next state plus any
events that should be logged. This makes the whole control algorithm unit-testable.

Priority order on every tick:
  1. Dry-run safety: tank < low threshold → latch lockout, pump OFF (even in manual mode).
     Lockout only clears once tank >= clear threshold (hysteresis).
  2. Manual mode: pump follows `manual_pump` (still gated by lockout).
  3. Auto mode:
     - pump ON  → keep watering until soil >= target; stop early if rain becomes
       expected; stop at max_pump_seconds as a fault, followed by a retry cooldown.
     - pump OFF → if soil < min: delay while rain is expected, otherwise start pumping.
                  if soil >= min: idle ("moisture_ok").
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from .crops import CropProfile


@dataclass
class EngineThresholds:
    tank_low: float = 15.0
    tank_clear: float = 20.0
    max_pump_seconds: float = 120.0
    max_runtime_cooldown_seconds: float = 60.0


@dataclass
class DecisionInput:
    now: float
    soil_moisture: float
    tank_level: float
    profile: CropProfile
    rain_expected: bool
    rain_summary: str
    thresholds: EngineThresholds = field(default_factory=EngineThresholds)


@dataclass
class EngineEvent:
    severity: str  # "info" | "warning" | "critical"
    code: str
    message: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class EngineState:
    pump_on: bool = False
    mode: str = "auto"
    manual_pump: bool = False
    lockout: bool = False
    pump_started_at: float | None = None
    cooldown_until: float | None = None
    cooldown_reason: str | None = None
    rain_delay: bool = False
    reason_code: str = "waiting_for_data"
    reason: str = "Waiting for the first sensor reading…"
    last_decision_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "EngineState":
        if not data:
            return cls()
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


def _lower_first(text: str) -> str:
    if not text:
        return text
    return text[0].lower() + text[1:]


def _stop_pump(state: EngineState) -> None:
    state.pump_on = False
    state.pump_started_at = None


def _finish(state: EngineState, events: list[EngineEvent], now: float) -> tuple[EngineState, list[EngineEvent]]:
    state.last_decision_at = now
    return state, events


def evaluate(state: EngineState, inp: DecisionInput) -> tuple[EngineState, list[EngineEvent]]:
    """Evaluate one control tick. Does not mutate `state`."""
    s = replace(state)
    events: list[EngineEvent] = []
    now = inp.now
    soil = inp.soil_moisture
    tank = inp.tank_level
    crop = inp.profile
    th = inp.thresholds
    crop_name = crop.name
    low, target = crop.moisture_min, crop.moisture_target

    # ── 1. Dry-run lockout latch (with hysteresis) ───────────────────────────
    if tank < th.tank_low and not s.lockout:
        s.lockout = True
        events.append(
            EngineEvent(
                severity="critical",
                code="low_water_lockout",
                message=(
                    f"Low water lockout — tank at {tank:.0f}% (below {th.tank_low:.0f}%). "
                    f"Pump disabled until the tank reaches {th.tank_clear:.0f}%."
                ),
                data={
                    "tank_level": round(tank, 2),
                    "threshold": th.tank_low,
                    "clear_threshold": th.tank_clear,
                },
            )
        )
    elif tank >= th.tank_clear and s.lockout:
        s.lockout = False
        events.append(
            EngineEvent(
                severity="info",
                code="low_water_cleared",
                message=f"Tank recovered to {tank:.0f}% — pump lockout cleared.",
                data={"tank_level": round(tank, 2), "threshold": th.tank_clear},
            )
        )

    # ── 2. Safety gate: lockout blocks every mode ────────────────────────────
    if s.lockout:
        _stop_pump(s)
        s.rain_delay = False
        s.reason_code = "safety_low_water"
        s.reason = (
            f"Tank at {tank:.0f}% is below the {th.tank_low:.0f}% safety limit — "
            f"pump locked out until the tank reaches {th.tank_clear:.0f}%."
        )
        return _finish(s, events, now)

    # ── 3. Manual override ───────────────────────────────────────────────────
    if s.mode == "manual":
        s.rain_delay = False
        if s.manual_pump and not s.pump_on:
            s.pump_on = True
            s.pump_started_at = now
            events.append(
                EngineEvent("info", "pump_started", "Pump started manually.", {"trigger": "manual"})
            )
        elif not s.manual_pump and s.pump_on:
            _stop_pump(s)
            events.append(
                EngineEvent("info", "pump_stopped", "Pump stopped manually.", {"trigger": "manual"})
            )
        if s.pump_on:
            s.reason_code = "manual_on"
            s.reason = "Manual override — pump is running."
        else:
            s.reason_code = "manual_off"
            s.reason = "Manual override — pump is off."
        return _finish(s, events, now)

    # ── 4a. Auto mode, pump currently ON ─────────────────────────────────────
    if s.pump_on:
        s.rain_delay = False
        started = s.pump_started_at if s.pump_started_at is not None else now
        runtime = now - started
        if soil >= target:
            _stop_pump(s)
            events.append(
                EngineEvent(
                    severity="info",
                    code="pump_stopped",
                    message=(
                        f"Pump stopped — target moisture reached "
                        f"({soil:.0f}% ≥ {target:.0f}% for {crop_name})."
                    ),
                    data={"trigger": "target_reached", "soil_moisture": round(soil, 2), "target": target},
                )
            )
            s.reason_code = "target_reached"
            s.reason = f"Target moisture reached ({soil:.0f}% ≥ {target:.0f}%) — watering complete."
            return _finish(s, events, now)
        elif inp.rain_expected:
            # Rain-aware early stop: no point finishing the cycle if rain is on the way.
            _stop_pump(s)
            events.append(
                EngineEvent(
                    severity="warning",
                    code="rain_stop",
                    message=(
                        f"Pump stopped early — {_lower_first(inp.rain_summary)} "
                        f"Moisture is at {soil:.0f}% (target {target:.0f}%)."
                    ),
                    data={
                        "soil_moisture": round(soil, 2),
                        "target": target,
                        "rain_summary": inp.rain_summary,
                    },
                )
            )
            # fall through to the pump-off logic below (rain_delay / moisture_ok)
        elif runtime >= th.max_pump_seconds:
            _stop_pump(s)
            s.cooldown_until = now + th.max_runtime_cooldown_seconds
            s.cooldown_reason = "max_runtime"
            events.append(
                EngineEvent(
                    severity="critical",
                    code="max_runtime",
                    message=(
                        f"Pump safety stop — ran for {th.max_pump_seconds:.0f}s without reaching the "
                        f"{target:.0f}% target. Cooling down before retrying."
                    ),
                    data={
                        "trigger": "max_runtime",
                        "runtime": round(runtime, 1),
                        "limit": th.max_pump_seconds,
                        "cooldown_seconds": th.max_runtime_cooldown_seconds,
                    },
                )
            )
            s.reason_code = "max_runtime"
            s.reason = (
                f"Safety stop — pump ran for the {th.max_pump_seconds:.0f}s limit "
                "before reaching target moisture."
            )
            return _finish(s, events, now)
        else:
            s.reason_code = "watering"
            s.reason = (
                f"Soil moisture {soil:.0f}% is below the {target:.0f}% target for {crop_name} — watering."
            )
            return _finish(s, events, now)

    # ── 4b. Auto mode, pump OFF ──────────────────────────────────────────────
    if s.cooldown_until is not None and now >= s.cooldown_until:
        s.cooldown_until = None
        s.cooldown_reason = None

    if soil < low:
        if inp.rain_expected:
            if not s.rain_delay:
                s.rain_delay = True
                events.append(
                    EngineEvent(
                        severity="warning",
                        code="rain_delay",
                        message=(
                            f"Irrigation delayed — soil at {soil:.0f}% (below {low:.0f}%), "
                            f"but {_lower_first(inp.rain_summary)}"
                        ),
                        data={
                            "soil_moisture": round(soil, 2),
                            "min": low,
                            "rain_summary": inp.rain_summary,
                        },
                    )
                )
            s.reason_code = "rain_delay"
            s.reason = (
                f"Soil is dry ({soil:.0f}% < {low:.0f}%), but irrigation is delayed — "
                f"{_lower_first(inp.rain_summary)}"
            )
        elif s.cooldown_until is not None and now < s.cooldown_until:
            s.rain_delay = False
            remaining = max(1, math.ceil(s.cooldown_until - now))
            if s.cooldown_reason == "max_runtime":
                s.reason_code = "max_runtime_cooldown"
                s.reason = f"Waiting {remaining}s after the pump safety stop before retrying."
            else:
                s.reason_code = "cooldown"
                s.reason = f"Waiting {remaining}s before the next watering attempt."
        else:
            if s.rain_delay:
                events.append(
                    EngineEvent(
                        "info",
                        "rain_resumed",
                        "Rain is no longer expected — resuming automatic irrigation.",
                    )
                )
            s.rain_delay = False
            s.pump_on = True
            s.pump_started_at = now
            events.append(
                EngineEvent(
                    severity="info",
                    code="pump_started",
                    message=(
                        f"Pump started — soil moisture {soil:.0f}% is below the {low:.0f}% "
                        f"minimum for {crop_name}."
                    ),
                    data={"trigger": "low_moisture", "soil_moisture": round(soil, 2), "min": low},
                )
            )
            s.reason_code = "low_moisture"
            s.reason = (
                f"Soil moisture {soil:.0f}% is below the {low:.0f}% minimum for {crop_name} — watering."
            )
    else:
        if s.rain_delay:
            events.append(
                EngineEvent(
                    "info",
                    "rain_delay_cleared",
                    f"Soil moisture recovered to {soil:.0f}% — rain delay no longer needed.",
                )
            )
        s.rain_delay = False
        s.reason_code = "moisture_ok"
        s.reason = (
            f"Soil moisture {soil:.0f}% is in the optimal range "
            f"(min {low:.0f}%, target {target:.0f}%) for {crop_name}."
        )

    return _finish(s, events, now)


def derive_status(state: EngineState, device_online: bool) -> str:
    """Coarse status for the dashboard hero card."""
    if not device_online:
        return "offline"
    if state.lockout:
        return "lockout"
    if state.pump_on:
        return "watering"
    if state.reason_code == "rain_delay":
        return "rain_delay"
    if state.reason_code in ("max_runtime", "max_runtime_cooldown", "cooldown"):
        return "cooldown"
    return "idle"
