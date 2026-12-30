#!/usr/bin/env python3
"""KhetSense device simulator — behaves like the ESP32 firmware over the same API.

It posts sensor readings to POST /api/device/telemetry every interval (default 2s),
applies the relay command returned by the backend, and simulates the greenhouse physics:

  * soil dries at --dry-rate %/min while the pump is OFF
  * soil wets at --wet-rate %/min and the tank drains at --tank-drain-rate %/min while ON
  * temperature / humidity do a small random walk around the configured values

It also consumes "simulator commands" (refill_tank / drain_tank / dry_soil) queued by the
dashboard demo panel, and mirrors the firmware's local failsafes (dry-run guard +
backend-unreachable => pump OFF).

Only the Python standard library is used, so it runs anywhere:  python3 simulator/sim.py
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from typing import Any

DEVICE_SOURCE = "simulator"

# Mirrors the ESP32 firmware local failsafes
TANK_LOCKOUT_PERCENT = 15.0
MAX_FAILURES_BEFORE_STOP = 3


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="KhetSense simulated ESP32 device (soil moisture / DHT22 / tank / relay).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--server", default=os.environ.get("SIM_SERVER", "http://127.0.0.1:8000"),
                        help="Backend base URL")
    parser.add_argument("--token", default=os.environ.get("DEVICE_TOKEN", "local-device-token"),
                        help="Device token sent in X-Device-Token")
    parser.add_argument("--interval", type=float, default=2.0, help="Telemetry interval in seconds")
    parser.add_argument("--soil", type=float, default=46.0, help="Initial soil moisture %%")
    parser.add_argument("--tank", type=float, default=55.0, help="Initial tank level %%")
    parser.add_argument("--temperature", type=float, default=26.5, help="Initial temperature °C")
    parser.add_argument("--humidity", type=float, default=52.0, help="Initial humidity %%")
    parser.add_argument("--dry-rate", type=float, default=6.0, help="Soil drying rate %% per minute (pump OFF)")
    parser.add_argument("--wet-rate", type=float, default=48.0, help="Soil wetting rate %% per minute (pump ON)")
    parser.add_argument("--tank-drain-rate", type=float, default=21.0, help="Tank drain rate %% per minute (pump ON)")
    parser.add_argument("--max-ticks", type=int, default=0, help="Stop after N telemetry ticks (0 = run forever)")
    parser.add_argument("--seed", type=int, default=None, help="Random seed for reproducible runs")
    parser.add_argument("--quiet", action="store_true", help="Only log warnings and errors")
    return parser.parse_args(argv)


class SimulatedDevice:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.rng = random.Random(args.seed)
        self.soil = clamp(args.soil, 0.0, 100.0)
        self.tank = clamp(args.tank, 0.0, 100.0)
        self.temperature = args.temperature
        self.humidity = args.humidity
        self.pump_on = False
        self.rssi = -52
        self.failures = 0
        self.connected_once = False

    # ── Physics ──────────────────────────────────────────────────────────────
    def step(self, dt: float) -> None:
        minutes = dt / 60.0
        if self.pump_on and self.tank > 0.0:
            net_wet = (self.args.wet_rate - self.args.dry_rate) * minutes
            self.soil = clamp(self.soil + net_wet, 0.0, 100.0)
            self.tank = clamp(self.tank - self.args.tank_drain_rate * minutes, 0.0, 100.0)
        else:
            self.soil = clamp(self.soil - self.args.dry_rate * minutes, 0.0, 100.0)

        # Sensor noise + slow ambient drift
        self.soil = clamp(self.soil + self.rng.gauss(0.0, 0.05), 0.0, 100.0)
        self.temperature = clamp(self.temperature + self.rng.gauss(0.0, 0.04), 12.0, 42.0)
        self.humidity = clamp(self.humidity + self.rng.gauss(0.0, 0.15), 20.0, 95.0)
        self.rssi = int(clamp(self.rssi + self.rng.choice([-1, 0, 0, 0, 1]), -80, -35))

    # ── HTTP ─────────────────────────────────────────────────────────────────
    def post_telemetry(self) -> dict[str, Any] | None:
        payload = {
            "soil_moisture": round(self.soil, 2),
            "temperature": round(self.temperature, 2),
            "humidity": round(self.humidity, 2),
            "tank_level": round(self.tank, 2),
            "rssi": self.rssi,
        }
        url = self.args.server.rstrip("/") + "/api/device/telemetry"
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Device-Token": self.args.token,
                "X-Device-Source": DEVICE_SOURCE,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=5.0) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:200]
            except Exception:  # noqa: BLE001
                pass
            print(f"⚠  Backend rejected telemetry: HTTP {exc.code} {detail}", flush=True)
            return None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            print(f"⚠  Cannot reach backend at {self.args.server} ({reason})", flush=True)
            return None
        except (ValueError, json.JSONDecodeError) as exc:
            print(f"⚠  Invalid JSON from backend: {exc}", flush=True)
            return None

    # ── Simulator demo commands from the dashboard ───────────────────────────
    def apply_sim_commands(self, commands: list[dict[str, Any]]) -> None:
        for command in commands or []:
            action = command.get("action")
            value = float(command.get("value", 0.0))
            if action == "refill_tank":
                self.tank = clamp(value, 0.0, 100.0)
                print(f"🧪 demo command: refill tank → {self.tank:.0f}%", flush=True)
            elif action == "drain_tank":
                self.tank = clamp(value, 0.0, 100.0)
                print(f"🧪 demo command: drain tank → {self.tank:.0f}%", flush=True)
            elif action == "dry_soil":
                self.soil = clamp(value, 0.0, 100.0)
                print(f"🧪 demo command: dry soil → {self.soil:.0f}%", flush=True)
            else:
                print(f"⚠  Unknown simulator command ignored: {command}", flush=True)

    # ── Local failsafes (mirror the firmware) ────────────────────────────────
    def enforce_local_dry_run_guard(self) -> None:
        """Never run the pump below 15 %, even if the backend command says ON."""
        if self.tank < TANK_LOCKOUT_PERCENT and self.pump_on:
            self.pump_on = False
            print("🛡  local dry-run guard: pump switched OFF (tank below 15%)", flush=True)

    # ── One tick ─────────────────────────────────────────────────────────────
    def tick(self, dt: float) -> None:
        self.step(dt)
        response = self.post_telemetry()
        if response is None:
            self.failures += 1
            if self.failures >= MAX_FAILURES_BEFORE_STOP and self.pump_on:
                self.pump_on = False
                print("🛡  local failsafe: backend unreachable → pump switched OFF", flush=True)
            return

        if not self.connected_once or self.failures:
            self.connected_once = True
        self.failures = 0
        self.apply_sim_commands(response.get("sim_commands") or [])
        self.pump_on = bool(response.get("pump_on", False))
        self.enforce_local_dry_run_guard()

        if not self.args.quiet:
            stamp = time.strftime("%H:%M:%S")
            pump = "ON " if self.pump_on else "OFF"
            mode = response.get("mode", "?")
            reason = response.get("reason_code", "?")
            print(
                f"[{stamp}] soil {self.soil:5.1f}%  tank {self.tank:5.1f}%  "
                f"temp {self.temperature:4.1f}°C  rh {self.humidity:4.1f}%  "
                f"pump={pump}  {mode:<6} {reason}",
                flush=True,
            )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.interval <= 0:
        print("--interval must be positive", file=sys.stderr)
        return 2
    device = SimulatedDevice(args)

    print("🌱 KhetSense device simulator", flush=True)
    print(f"   backend : {args.server}", flush=True)
    print(f"   source  : {DEVICE_SOURCE}   interval: {args.interval:g}s", flush=True)
    print(
        f"   start   : soil {device.soil:.0f}%  tank {device.tank:.0f}%  "
        f"temp {device.temperature:.1f}°C  rh {device.humidity:.0f}%",
        flush=True,
    )
    print("   press Ctrl+C to stop\n", flush=True)

    last = time.monotonic()
    ticks = 0
    try:
        while args.max_ticks <= 0 or ticks < args.max_ticks:
            tick_start = time.monotonic()
            dt = min(tick_start - last, args.interval * 3.0)
            last = tick_start
            ticks += 1
            device.tick(dt)
            elapsed = time.monotonic() - tick_start
            remaining = args.interval - elapsed
            if remaining > 0 and (args.max_ticks <= 0 or ticks < args.max_ticks):
                time.sleep(remaining)
    except KeyboardInterrupt:
        print("\n👋 simulator stopped", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
