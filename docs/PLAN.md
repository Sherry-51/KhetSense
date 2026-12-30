# Build Plan — Weather-Aware Smart Agriculture & Automated Irrigation System

Local-first build (no cloud deployment). Target: a fully demoable system on one laptop
(backend + dashboard + simulator) plus ESP32 firmware written against the same API
contract for when the hardware arrives.

## Decisions (locked)

| Area | Decision |
| --- | --- |
| Backend | Python + FastAPI + SQLite (stdlib `sqlite3`), WebSocket live updates |
| Dashboard | React + TypeScript + Vite, mobile-first PWA, built into `backend/app/static` and served by FastAPI |
| Weather | OpenWeatherMap 5-day/3-hour forecast (live, cached 15 min) **or** built-in mock provider (default until an API key is added) |
| Device side | Python simulator (same protocol as firmware) + ESP32 Arduino C++ firmware |
| Networking | Everything on one local network: laptop serves `http://<lan-ip>:8000`; phone + ESP32 connect to it. No port-forwarding, no cloud. |
| Hardware / API key | None yet → mock weather + simulator are the default demo path |

## System components

```
┌──────────────────────┐        HTTP POST /api/device/telemetry        ┌───────────────────────────┐
│  ESP32 firmware      │ ───────────────────────────────────────────▶ │  FastAPI backend           │
│  (or Python          │ ◀─────────────────────────────────────────── │  • decision engine         │
│   simulator)         │        relay command {pump_on, reason}       │  • weather service (cache) │
└──────────────────────┘                                              │  • crop profiles           │
                                                                      │  • SQLite (telemetry,      │
┌──────────────────────┐        WebSocket /ws + REST /api/*           │    events, settings)       │
│  Phone / laptop      │ ◀──────────────────────────────────────────▶ │  • serves dashboard static │
│  dashboard (PWA)     │                                              └─────────────┬─────────────┘
└──────────────────────┘                                                            │ HTTPS (optional)
                                                                                    ▼
                                                                        OpenWeatherMap forecast API
```

## Decision engine (evaluated on every telemetry tick, default 5 s)

Priority order:

1. **Dry-run safety (always first, even in manual mode)**
   - tank < 15 % → pump forced OFF + lockout (overrides auto and manual alike)
   - lockout latches and clears only once tank ≥ 20 % (hysteresis prevents relay chatter)
2. **Manual mode** — switching to manual starts with the pump OFF; the pump then follows
   the user's toggle, still gated by lockout (no automatic max-runtime cut-off in manual —
   the operator is in control, and the firmware keeps a local backup cut-off)
3. **Automatic mode**
   - pump currently ON → keep watering until soil ≥ crop `moisture_target`
     - **early rain stop**: if rain becomes expected while watering, stop immediately and
       fall through to the rain-delay / moisture check (`rain_stop` event)
     - **max-runtime guard**: if `max_pump_seconds` (default 120 s) elapses before the
       target is reached, stop + critical `max_runtime` event + retry cooldown
       (`max_runtime_cooldown_seconds`, default 60 s) before the pump may start again
   - pump OFF and soil < crop `moisture_min`:
     - rain expected within the next 6 h → **delay irrigation** (USP 1), log once
     - else → start pump (unless still in max-runtime retry cooldown)
   - soil ≥ `moisture_min` → no watering (`moisture_ok`, shown as idle / "in range")

Derived status (priority order): `offline` → `lockout` → `watering` → `rain_delay` →
`cooldown` → `idle`. The state snapshot exposes the thresholds in a `limits` block
(`tank_low`, `tank_clear`, `max_pump_seconds`, `max_runtime_cooldown_seconds`) so the
dashboard never hard-codes them.

Rain rule (configurable): any 3-hour forecast slice overlapping the next 6 h with
`pop ≥ 50 %` **or** `rain volume ≥ 0.5 mm`. If weather is unavailable (no API key, network
error, timeout) the system fails open — irrigation continues, a warning event is logged and
the weather card explains the state; when the forecast returns the normal rain rule resumes.

### Default crop profiles

| Crop | Soil moisture min → target | Ideal temperature |
| --- | --- | --- |
| Leafy Greens | 55 % → 75 % | 15–24 °C |
| Tomatoes | 40 % → 65 % | 18–28 °C |
| Herbs | 35 % → 55 % | 18–30 °C |

## Milestones

- **M0 — Scaffold**: repo layout, env config, plan doc
- **M1 — Backend core**: SQLite schema, crop profiles, pure decision engine + unit tests
- **M2 — Weather**: mock provider + OpenWeatherMap provider with caching/fallback + tests
- **M3 — API + realtime**: telemetry, control, crops, weather, history, events, demo endpoints, WebSocket, offline monitor + tests
- **M4 — Simulator**: device simulator with soil/tank physics + demo command channel; end-to-end scenario run
- **M5 — Dashboard**: React/TS/Vite mobile-first PWA, live WS, charts, crop/weather/simulator panels; headless browser verification at mobile + desktop sizes
- **M6 — Firmware**: ESP32 sketch + wiring/calibration guide (same protocol, local failsafes)
- **M7 — Docs & demo polish**: README, architecture, demo script, one-command start script, final verification

## Local API contract (summary)

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/device/telemetry` | Device posts sensors (header `X-Device-Token`); returns relay command |
| GET | `/api/state` | Full snapshot for dashboard (also pushed over `/ws`) |
| POST | `/api/control` | `{mode, pump}` — auto/manual + manual pump override |
| PUT | `/api/crops/active` | `{crop_id}` — switch dynamic crop profile |
| POST | `/api/weather/refresh` | Force weather refresh |
| PUT | `/api/demo/weather` | `{scenario: "clear" \| "rain_soon"}` — mock weather toggle |
| POST | `/api/demo/sim/{action}` | Queue simulator command (`refill_tank`, `drain_tank`, `dry_soil`) |
| GET | `/api/history?minutes=60&max_points=600` | Downsampled telemetry history |
| GET | `/api/events?limit=50` | Activity/alert log |
| WS | `/ws` | Live state pushes |

## Out of scope for v1

Cloud deployment, Blynk, user accounts/auth, multi-device fleets, OTA updates, custom crop
editor. (Blynk is replaced by our own backend + dashboard, which is a stronger story for
the course.)
