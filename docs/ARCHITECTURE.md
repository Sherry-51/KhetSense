# Architecture — KhetSense

This document describes how the local Weather-Aware Smart Agriculture & Automated Irrigation
system is put together: components, the decision engine, weather handling, data model, device
contract, dashboard data flow, API and testing.

## 1. System overview

```mermaid
flowchart LR
    subgraph field["Greenhouse (or simulator)"]
        ESP["ESP32 firmware\nsoil · DHT22 · HC-SR04 · relay"]
        SIM["simulator/sim.py\nsame HTTP contract"]
    end

    subgraph laptop["Local machine (single process + SQLite)"]
        API["FastAPI app\nREST /api/* · WebSocket /ws\nstatic dashboard at /"]
        SVC["IrrigationService\norchestration · events · state"]
        ENG["Decision engine\ndecision.py (pure)"]
        WX["WeatherService\ncache 15 min · Open-Meteo / OWM / mock"]
        DB[("SQLite\nirrigation.db")]
        API --> SVC
        SVC --> ENG
        SVC --> WX
        SVC --> DB
    end

    subgraph clients["Same Wi-Fi / LAN"]
        DASH["Mobile-first PWA dashboard\nphone · laptop browser"]
    end

    OWM["Open-Meteo (keyless, default)\nor OpenWeatherMap (API key)"]

    ESP -- "POST /api/device/telemetry\nX-Device-Token, X-Device-Source: esp32" --> API
    SIM -- "POST /api/device/telemetry\nX-Device-Token, X-Device-Source: simulator" --> API
    API -- "relay command {pump_on, reason, poll_seconds}" --> ESP
    API -- "relay command + sim_commands" --> SIM
    DASH <-- "WebSocket /ws state pushes\n+ REST controls" --> API
    WX -. "optional HTTPS" .-> OWM
```

- **Local-first.** One FastAPI process serves the API, the WebSocket live feed and the built
  dashboard from the same origin (`http://<laptop-ip>:8000`). There is no cloud component and
  no external JavaScript/CSS/font CDN — fonts and icons are bundled.
- **Backend is the single source of truth.** The dashboard is a thin client that renders the
  `StateOut` snapshot and sends commands. All decisions (rain delay, thresholds, lockout,
  runtime guard) happen in the backend, so the simulator, the ESP32 and the dashboard can
  never disagree about what the pump should do.
- **Devices are dumb + safe.** Firmware/simulator sense, post, and obey `pump_on`, with local
  failsafes that protect the pump if the backend or Wi-Fi fails.

## 2. Repository layout

```
backend/
  app/
    main.py       FastAPI app factory, routes, auth dependency, WebSocket, static mount
    service.py    IrrigationService: telemetry ticks, controls, events, snapshots, WS fan-out,
                  background loops (weather refresh, offline monitor + pruning), sim command queue
    decision.py   Pure evaluate(EngineState, DecisionInput) + derive_status()
    weather.py    Weather providers (Open-Meteo, OpenWeatherMap, mock), analyze_slices rain rule, caching
    crops.py      Built-in crop profiles
    db.py         stdlib sqlite3 persistence (telemetry, events, crops, settings)
    schemas.py    Pydantic request/response models — the API contract
    static/       Dashboard build output (vite build → ../backend/app/static)
  tests/          pytest suite (93 tests)
  .env.example
dashboard/
  src/
    useKhetSense.ts   WebSocket + polling fallback + history fetching
    App.tsx           Layout, action runner (single in-flight action), toasts
    components/       Header, StatusCard, MetricTiles, WeatherCard, HistoryChart,
                      CropPicker, SimulatorPanel, ActivityFeed, Toasts, icons
    styles.css, panels.css   Theme tokens, components, responsive grid
  public/             manifest.webmanifest, sw.js, icons
simulator/sim.py      stdlib-only device simulator
firmware/             ESP32 Arduino sketch + config.h.example + README
scripts/start-demo.sh One-command local demo
docs/                 PLAN.md, ARCHITECTURE.md, DEMO.md, screenshots
```

## 3. Backend

### 3.1 Startup and state restoration

`create_app()` (or the module-level `app = create_app()`) creates an `IrrigationService` in the
FastAPI lifespan. On start it:

1. Initialises SQLite and seeds the three built-in crops if missing.
2. Restores the active crop id, the engine state (`runtime_state` JSON in `settings`) and the
   latest telemetry row from the database — so history, crop and mode survive a restart.
3. Loads or fetches the weather snapshot (failures never block startup; it falls back to an
   unavailable snapshot).
4. Starts two background asyncio tasks:
   - **weather loop** — every 30 s calls `refresh_weather(force=False)`, which is a no-op
     while the 15-minute cache is fresh; if the forecast changed, it emits events, re-evaluates
     the engine and broadcasts.
   - **monitor loop** — every 2 s checks whether the device has been silent longer than
     `DEVICE_OFFLINE_SECONDS` (15 s) and raises `device_offline` once; hourly it prunes
     telemetry older than `TELEMETRY_RETENTION_DAYS` (7) and events older than 30 days.

An `asyncio.Lock` serialises state mutation; a separate broadcast lock serialises WebSocket
sends, and dead sockets are dropped silently.

### 3.2 Request flow

**Telemetry tick** (`POST /api/device/telemetry`):

```mermaid
sequenceDiagram
    participant D as Device (ESP32 / simulator)
    participant A as FastAPI
    participant S as IrrigationService
    participant W as WeatherService
    participant E as Decision engine
    participant DB as SQLite
    participant B as Dashboard (WS)

    D->>A: POST telemetry (+ X-Device-Token)
    A->>A: verify token (401 if wrong), validate body (422)
    A->>S: handle_telemetry(payload, source)
    S->>W: get(now) — refresh if cache stale
    S->>S: online/device_online handling, remember source + RSSI
    S->>E: evaluate(state, inputs)
    E-->>S: new engine state + events
    S->>S: weather transition events
    S->>DB: insert telemetry, events, runtime_state
    S->>S: drain sim queue only for simulator source
    S-->>A: DeviceCommandOut {pump_on, mode, reason_code, reason, poll_seconds, crop, sim_commands}
    A-->>D: 200 JSON
    S->>B: broadcast {type:"state", data: StateOut}
```

Other actions (`POST /api/control`, `PUT /api/crops/active`, `POST /api/weather/refresh`,
`PUT /api/demo/weather`) re-evaluate the engine **immediately** when a telemetry reading
exists, persist events/state, broadcast, and return a fresh `StateOut`. That makes control and
weather changes visible at once instead of waiting for the next device tick.

### 3.3 Decision engine (`decision.py`)

Pure function `evaluate(state, inp) -> (new_state, events)` with no I/O. Inputs: `now`, soil
moisture, tank level, active crop profile, `rain_expected`, `rain_summary`, thresholds.
Returns a copy of `EngineState` plus 0..n `EngineEvent`s to log.

```mermaid
flowchart TD
    T["Telemetry tick / control / weather / crop change"] --> L{"tank < 15%\nand not locked out?"}
    L -- yes --> LO["Latch lockout\ncritical low_water_lockout"]
    L -- no --> C{"tank >= 20%\nand locked out?"}
    C -- yes --> CL["Clear lockout\nlow_water_cleared"]
    C -- no --> G
    LO --> G{"lockout?"}
    CL --> G
    G -- yes --> STOP["pump OFF, rain_delay = false\nreason safety_low_water"]
    G -- no --> M{"mode == manual?"}
    M -- yes --> MAN["pump follows manual_pump\n(manual_on / manual_off)"]
    M -- no --> P{"pump currently ON?"}
    P -- yes --> S{"soil >= target?"}
    S -- yes --> TS["Stop: target_reached"]
    S -- no --> R{"rain expected?"}
    R -- yes --> RS["Stop early: rain_stop\n(fall through to pump-off logic)"]
    R -- no --> RT{"runtime >= max_pump_seconds?"}
    RT -- yes --> MR["Stop: critical max_runtime\ncooldown_until = now + 60s"]
    RT -- no --> W["Keep watering: watering"]
    P -- no --> D{"soil < moisture_min?"}
    D -- yes --> RE{"rain expected?"}
    RE -- yes --> RD["Delay: rain_delay (log once)"]
    RE -- no --> CD{"cooldown active?"}
    CD -- yes --> CO["Wait: max_runtime_cooldown / cooldown"]
    CD -- no --> START["Start pump: pump_started\nreason low_moisture"]
    D -- no --> OK["No watering: moisture_ok"]
    RS --> D
```

Key rules:

- **Dry-run lockout** latches at `tank < 15 %` and clears at `tank ≥ 20 %`. It overrides every
  mode: while locked out the pump is forced off even in manual mode (the engine keeps
  `pump_on=false` regardless of `manual_pump`; the dashboard disables the manual button).
  For API safety, toggling `pump` when the target mode isn't manual returns `409`.
- **Manual mode** ignores soil, rain and the max-runtime guard. Switching mode always resets
  `manual_pump` to `false`, so manual starts safely with the pump off; switching back to auto
  also clears the manual toggle.
- **Rain-aware early stop** — if the pump is on and rain becomes expected, it stops
  immediately (`rain_stop`, warning) and falls through to the pump-off logic: soil still below
  minimum + rain expected → `rain_delay`; otherwise `moisture_ok` (or `rain_delay_cleared`).
- **Max-runtime guard** — auto watering that runs longer than `max_pump_seconds` (120 s) is
  stopped as a fault (`max_runtime`, critical) and a cooldown of
  `max_runtime_cooldown_seconds` (60 s) blocks restarts; status becomes `cooldown`.
- **Cooldown expiry** is detected lazily on the next evaluation (no timer needed).
- **Weather transitions** (rain expected ↔ not, available ↔ unavailable) are detected in
  `IrrigationService._weather_events()` and emitted as events before/alongside engine events.

**Reason codes → derived status** (`derive_status(state, device_online)`):

| Priority | Condition | Status |
| --- | --- | --- |
| 1 | device offline (no telemetry for > 15 s) | `offline` |
| 2 | `lockout` | `lockout` |
| 3 | `pump_on` | `watering` |
| 4 | `reason_code == "rain_delay"` | `rain_delay` |
| 5 | `reason_code in ("max_runtime", "max_runtime_cooldown", "cooldown")` | `cooldown` |
| 6 | otherwise | `idle` |

Reason codes: `waiting_for_data`, `safety_low_water`, `manual_on`, `manual_off`,
`low_moisture`, `watering`, `target_reached`, `rain_delay`, `max_runtime`,
`max_runtime_cooldown`, `cooldown`, `moisture_ok`.

### 3.4 Weather service (`weather.py`)

- **`auto` provider selection:** `OpenWeatherMapProvider` if `OPENWEATHER_API_KEY` is non-empty,
  otherwise `OpenMeteoProvider` (keyless live forecast). `WEATHER_PROVIDER` can force
  `openmeteo`, `openweathermap` or `mock`.
- **Cache:** `WeatherService` keeps the latest snapshot in memory and persists available
  non-mock snapshots as `weather_cache` in SQLite `settings`, so a restart does not refetch
  immediately. Fresh for `WEATHER_CACHE_MINUTES` (15); `force=True` bypasses the cache
  (`POST /api/weather/refresh`, mock scenario switches, startup).
- **OpenWeatherMap:** `GET https://api.openweathermap.org/data/2.5/forecast?lat=…&lon=…&appid=…&units=metric`,
  httpx with a timeout. Each 3-hour entry becomes a `WeatherSlice` (`ts`, description, emoji
  icon from the OWM code, `pop` = `pop` or 0, temperature, rain volume from `rain["3h"]` or
  `snow["3h"]`). Network errors, non-200 responses, bad JSON or an empty forecast produce an
  **unavailable** snapshot (`available=False`, `rain_expected=False`) — the engine then fails
  open and waters normally, and `weather_unavailable` is logged once.
- **Open-Meteo (default live, no key):** `GET https://api.open-meteo.com/v1/forecast` with
  `current=temperature_2m,relative_humidity_2m,weather_code` and hourly
  `precipitation_probability,precipitation,temperature_2m,weather_code`
  (`timeformat=unixtime`, `timezone=auto`, 2 forecast days). Hourly values are aggregated into
  UTC-aligned 3-hour `WeatherSlice`s: rain summed, probability and WMO weather severity
  maximised, temperature averaged; WMO codes map to descriptions/icons. Failures degrade to
  an **unavailable** snapshot with `Open-Meteo …` error messages (fail-open).
- **Mock provider:** opt-in (`WEATHER_PROVIDER=mock`); deterministic forecasts with slices at `now`, `+3 h`, `+6 h`, stored
  scenario in SQLite `settings.mock_weather_scenario`:

  | Scenario | Slice 0 h | Slice +3 h | Slice +6 h | Rain expected? |
  | --- | --- | --- | --- | --- |
  | `clear` | ☀️ 29 °C, pop 5 %, 0 mm | ☀️ 30.5 °C, pop 5 %, 0 mm | ☀️ 31 °C, pop 5 %, 0 mm | No |
  | `rain_soon` | ⛅ 27.5 °C, pop 15 %, 0 mm | 🌧️ 24 °C, pop 75 %, 3.2 mm | 🌦️ 23 °C, pop 55 %, 1.1 mm | Yes (~3 h) |

- **Rain rule (`analyze_slices`):** consider 3-hour slices overlapping `[now, now + 6 h]`
  (a slice starting up to 3 h before `now` still counts if it extends past `now`). Rain is
  expected if any window slice has `pop ≥ 0.5` **or** `rain_mm ≥ 0.5` (both configurable).
  The earliest such slice defines `rain_eta`; the summary reports the max probability and max
  mm in the window, with clock times formatted in `DISPLAY_TIMEZONE` (default `Asia/Karachi`).
- Weather state transitions produce events: `weather_unavailable` (warning), `weather_restored`
  (info, plus `forecast_change` if rain is expected) and `forecast_change` (warning when rain
  starts being expected, info when rain clears).

### 3.5 Crop profiles

Built-in profiles are seeded into SQLite on startup (table `crops`) and exposed in
`StateOut.crops` and `StateOut.crop`. Switching via `PUT /api/crops/active` persists
`active_crop`, logs `crop_changed`, and re-evaluates the engine immediately against the new
thresholds — for example, switching from Herbs to Tomatoes while idle at 38 % soil starts
watering immediately (38 % < 40 % minimum), and a cycle already in progress is re-checked
against the new target on the same tick.

### 3.6 Persistence (SQLite, stdlib `sqlite3`)

File: `DATA_DIR/irrigation.db` (default `backend/data/irrigation.db`). WAL-free, one connection
per operation via a context manager; no ORM.

| Table | Columns | Notes |
| --- | --- | --- |
| `crops` | `id`, `name`, `icon`, `description`, `moisture_min`, `moisture_target`, `temp_min`, `temp_max`, `sort_order`, `builtin` | Seeded from `crops.py` |
| `telemetry` | `id`, `ts`, `soil_moisture`, `temperature`, `humidity`, `tank_level`, `pump_on`, `mode`, `crop_id`, `reason_code` | One row per device tick; index on `ts` |
| `events` | `id`, `ts`, `severity`, `code`, `message`, `data` (JSON) | Index on `ts`; newest first |
| `settings` | `key`, `value` | Keys: `active_crop`, `runtime_state`, `mock_weather_scenario`, `weather_cache` |

**History query:** rows since `now - minutes*60` (minutes 1..10080), oldest → newest. If there
are more than `max_points` (request 50..2000, default 600) rows, consecutive buckets of
`ceil(n / max_points)` rows are averaged for sensor values, `pump_on` is `any(...)` in the
bucket and `mode` is the last row's mode. **State snapshot** includes only the newest 30
events (`GET /api/events` allows 1..200).

### 3.7 Device contract (simulator and ESP32)

`POST /api/device/telemetry` — headers `X-Device-Token` (required, compared in constant time),
`X-Device-Source` (`simulator` to be treated as simulator; anything else → `esp32`).

```json
{
  "soil_moisture": 46.0,
  "temperature": 26.5,
  "humidity": 52.0,
  "tank_level": 55.0,
  "rssi": -52
}
```

Response `DeviceCommandOut`:

```json
{
  "pump_on": true,
  "mode": "auto",
  "reason_code": "low_moisture",
  "reason": "Soil moisture 46% is below the 55% minimum for Leafy Greens — watering.",
  "poll_seconds": 5,
  "server_time": 1766400000.0,
  "crop_id": "leafy_greens",
  "profile": { "id": "leafy_greens", "name": "Leafy Greens", "icon": "🥬",
               "description": "…", "moisture_min": 55.0, "moisture_target": 75.0,
               "temp_min": 15.0, "temp_max": 24.0 },
  "sim_commands": []
}
```

- `sim_commands` (`[{action, value}]`) is only populated for `X-Device-Source: simulator`
  when `SIMULATION_ENABLED=true`; real hardware always receives an empty list.
- The only simulator-specific actions are `refill_tank → 92`, `drain_tank → 8`,
  `dry_soil → max(12, active crop moisture_min − 10)`.
- **Offline detection:** `service.monitor_once()` marks the device offline 15 s after the last
  telemetry, logs `device_offline` and broadcasts. A new post logs `device_online` and resets
  the source/RSSI.
- **Local failsafes (mirrored by simulator + firmware):** pump off when tank < 15 %, pump off
  after 3 consecutive failed telemetry posts, and on the ESP32 a 130 s backup runtime cut-off
  and local 15 %/20 % lockout latch. The simulator's local dry-run guard also turns the pump
  off immediately when a demo `drain_tank` lowers the tank below 15 %.

### 3.8 HTTP + WebSocket API

| Method | Path | Request | Response |
| --- | --- | --- | --- |
| `GET` | `/api/health` | — | `{status, app_name, version, weather_provider, simulation_enabled}` |
| `POST` | `/api/device/telemetry` | `TelemetryIn` + headers | `DeviceCommandOut` |
| `GET` | `/api/state` | — | `StateOut` |
| `GET` | `/api/history` | `minutes=1..10080`, `max_points=50..2000` | `{minutes, points[]}` |
| `GET` | `/api/events` | `limit=1..200` | `{events[]}` |
| `POST` | `/api/control` | `{mode?: "auto"\|"manual", pump?: bool}` | `StateOut` |
| `PUT` | `/api/crops/active` | `{crop_id}` | `StateOut` |
| `POST` | `/api/weather/refresh` | — | `StateOut` |
| `PUT` | `/api/demo/weather` | `{scenario: "clear"\|"rain_soon"}` | `StateOut` |
| `POST` | `/api/demo/sim/{action}` | `action ∈ refill_tank\|drain_tank\|dry_soil` | `{queued, action, value}` |
| `WS` | `/ws` | — | pushes `{type: "state", data: StateOut}`; sends current state on connect |

**Errors:** service errors use `{"detail": "message"}` with meaningful status codes — `401`
bad/missing device token, `404` unknown crop / disabled simulation, `409` pump toggle outside
manual mode or mock weather when the provider isn't mock, `400` unknown mock scenario / sim
action, `422` Pydantic validation (FastAPI default list format). The dashboard's `ApiError`
formats both shapes.

**`StateOut`** fields: `server_time`, `app_name`, `version`, `simulation_enabled`, `device
{online, last_seen, source, rssi, offline_after_seconds}`, `telemetry {ts, soil_moisture,
temperature, humidity, tank_level} | null`, `irrigation {pump_on, mode, manual_pump,
reason_code, reason, pump_started_at, cooldown_until, lockout, rain_delay, status}`, `crop`,
`crops[]`, `limits {tank_low, tank_clear, max_pump_seconds, max_runtime_cooldown_seconds}`,
`weather {…, slices[], thresholds{probability, mm}}`, `events[]` (newest first, max 30).
The `limits` block lets the dashboard display thresholds without hard-coding them.

### 3.9 Event codes

| Code | Severity | Meaning |
| --- | --- | --- |
| `low_water_lockout` | critical | Tank dropped below 15 %; pump locked out |
| `low_water_cleared` | info | Tank reached ≥ 20 %; lockout cleared |
| `pump_started` | info | Auto start (low moisture / rain over) or manual start |
| `pump_stopped` | info | Target reached or manual stop |
| `rain_stop` | warning | Pump stopped early because rain became expected mid-cycle |
| `rain_delay` | warning | Soil dry but rain expected within 6 h; irrigation delayed |
| `rain_resumed` | info | Rain no longer expected; irrigation resumes |
| `rain_delay_cleared` | info | Soil recovered (e.g. crop switch) so rain delay is no longer needed |
| `max_runtime` | critical | Pump hit `max_pump_seconds`; stopped and cooling down |
| `mode_changed` | info | Auto ↔ manual |
| `crop_changed` | info | Active crop profile switched (thresholds listed) |
| `forecast_change` | warning / info | Rain started / stopped being expected |
| `weather_unavailable` | warning | Forecast fetch failed or not loaded; failing open |
| `weather_restored` | info | Forecast available again |
| `device_offline` | warning | No telemetry for > 15 s |
| `device_online` | info | Telemetry resumed after an offline period |

All event messages are complete sentences ending in `.`.

## 4. Dashboard (React + TypeScript + Vite PWA)

### 4.1 Data flow (`src/useKhetSense.ts`)

- On mount: `GET /api/state` and `GET /api/history?minutes=<range>`. If the initial state
  request fails, the boot screen shows the error and a **Try again** button.
- Opens `WebSocket /ws`; each `{type:"state"}` message is applied through `applyState()`,
  which ignores snapshots older than the newest `server_time` already shown (REST responses
  and WS pushes can race, and responses to user actions are newer than queued broadcasts).
- Connection chip states: `connecting` → `live` once the socket is open; if the socket drops,
  it reconnects with backoff `[1, 2, 4, 8] s` and meanwhile polls `GET /api/state` every 4 s
  (`polling`); `offline` when polling also fails. Reconnecting immediately when the tab becomes
  visible again (epoch bump).
- History for the chart is refetched when the telemetry timestamp changes, throttled to at
  most once every 2.5 s; changing the range (15 m / 1 h / 6 h) refetches immediately.
- The rest of the app gets `state`, `connection`, `history`, `rangeMinutes`,
  `setRangeMinutes`, `applyState`, `retry`.

### 4.2 Components

| Component | Responsibility |
| --- | --- |
| `Header` | Brand mark, connection chip (`connecting/live/polling/offline`) |
| `StatusCard` (hero) | Status-gradient hero card: status pill/icon/title/reason (from `irrigation`), meta chips (device, mode, crop, last update), runtime meter while auto pump is on, Auto/Manual glass switch, manual Start/Stop pump button, alert boxes (lockout, rain delay, cooldown, offline), and a "start the simulator" hint when no device has ever connected |
| `MetricTiles` | 2×2 (mobile) / 4-up (≥ 560 px) tiles: soil moisture (with min/target track + crop range), tank level (with 15 %/20 % lockout thresholds), temperature (vs crop ideal range), humidity / device RSSI — captions adapt to the active crop and safety limits |
| `WeatherCard` | Current conditions, summary, 3 forecast slices, rain-rule explanation, unavailable state (fail-open note), mock scenario segmented control (only for mock provider), refresh button |
| `HistoryChart` | Hand-built SVG chart (no chart library): soil moisture area+line, tank line, pump-on shaded bands, crop min/target dashed rules, x labels anchored to `server_time` (-15m … Now), hover/touch crosshair tooltip, empty state, range selector; zooms to available data when history is shorter than the selected range |
| `CropPicker` | Radio-style rows for each crop profile (emoji, description, moisture and temperature ranges) |
| `SimulatorPanel` | Demo controls (`Dry the soil`, `Drain the tank`, `Refill the tank`) shown only when `simulation_enabled && device.source === "simulator"`; queue commands for the simulator's next tick |
| `ActivityFeed` | Event timeline (newest first); first 5 visible with "Show all N events"; severity icon map by event code; relative timestamps refreshed by `useNow` |
| `Toasts` | Success/error/info toasts, auto-dismissed after ~4.5 s, max 3 stacked |

`App.tsx` serialises all user actions through a single in-flight `busy` key (`mode:*`,
`pump:*`, `crop:*`, `weather:*`, `sim:*`) so buttons disable while a request is pending.
Returned `StateOut` objects are applied immediately; errors become toasts using the API's
`detail` message.

### 4.3 Layout and theming

- **Mobile-first single column:** hero → metrics → weather → history → crops → simulator (if
  shown) → activity.
- **Desktop ≥ 960 px:** 12-column grid with named areas — hero (7 cols) + weather (5);
  metrics full width; history (8) + crops (4); simulator (4) + activity (8). Without the
  simulator panel the activity feed spans the full width.
- **KhetSense brand theme:** cream background gradients (`#f4f5ef`), deep forest-green ink
  (`#142d25`) and accents, leaf-green + water-blue highlights, white cards with 18–24 px radii
  and soft shadows, Inter for UI and Sora (display) for headings/values, all bundled via
  `@fontsource-variable`. The KhetSense emblem and full logo (from the brand kit) are served
  from `public/brand/`; the header shows the emblem + *KhetSense* wordmark with the tagline
  *Smarter Farming, Stronger Harvests.*, and the boot screen uses the full logo. Status colours
  are reserved for state: emerald watering, pine idle, ocean blue rain delay, crimson lockout,
  amber cooldown, slate offline.
- Accessibility: semantic buttons, `aria-pressed`/`aria-checked`/`role="radiogroup"`, chart
  `role="img"` summary + tooltip `role="status"`, focus-visible outlines, `prefers-reduced-motion`
  support, tooltips also react to touch/pointer events.

### 4.4 PWA

- `public/manifest.webmanifest` — KhetSense name/short name, standalone display,
  portrait-primary, theme `#184e39`, background `#f4f5ef`, icons 192/512 + maskable 512 built
  from the KhetSense emblem (`public/brand/`, `public/icons/`, `public/favicon.svg`).
- `public/sw.js` — network-first for the app shell (same-origin `GET` navigations/assets):
  always tries the network so a running backend gives fresh files, caches successful
  responses, and serves the cached shell only when offline (`khetsense-shell-v1`). `/api/*`,
  `/ws`, `/docs` and `/openapi*` are never cached. Registered only in production builds
  (`import.meta.env.PROD`). Because the backend is local, "offline" means the laptop/backend is
  unreachable — the dashboard shell loads, then shows its offline banner while
  polling/reconnecting.
- **Secure origin / HTTPS proxy:** service workers and Chrome's full "Install app" prompt
  require a secure context, which `http://<lan-ip>:8000` is not. `start-demo.sh` therefore
  runs a `socat` TLS proxy on `HTTPS_PORT` (8443, TCP passthrough to uvicorn on 8000) with a
  local CA + server certificate (SAN includes the current LAN IP) stored in
  `backend/data/tls/`. The public CA is copied to `backend/app/static/khetsense-ca.crt` for
  one-time installation on the phone. Because the client already derives WebSocket URLs from
  `location.protocol` (`wss` on HTTPS) and uses relative `/api` paths, both HTTP (devices,
  plain browser) and HTTPS (installable app) work unchanged. On HTTPS with the CA trusted,
  Chromium reports zero installability errors and the service worker registers.
- Vite builds with `emptyOutDir` directly into `backend/app/static`, so FastAPI serves the
  bundle and assets (including fonts) same-origin.

## 5. Security and deployment model

- Intended for a trusted local network (classroom demo, greenhouse LAN). `start-demo.sh`
  binds `0.0.0.0` so phones and the ESP32 can connect; the dashboard/control API has **no
  login** and must not be exposed to the internet (no port forwarding / tunnel).
- Telemetry ingestion is protected by the shared `DEVICE_TOKEN` (`X-Device-Token`),
  which must match on simulator and firmware.
- `SIMULATION_ENABLED=false` removes simulator endpoints (404) and the dashboard demo panel,
  appropriate once real hardware is in use.
- No CORS middleware is needed: dashboard and API share an origin (dev mode uses Vite's proxy).
- Input validation is enforced by Pydantic on every endpoint; SQL uses parameterised queries.

## 6. Testing and verification

- **Backend pytest suite (93 tests):**
  - `test_decision.py` — pure engine: lockout hysteresis, manual mode + lockout, rain delay
    latch, early rain stop, target reached, max-runtime stop + cooldown, status derivation.
  - `test_weather.py` — slice analysis thresholds/window, OWM parsing, icon mapping, mock
    scenarios, cache/force refresh, provider selection, failure → unavailable.
  - `test_api.py` — full HTTP contract with `TestClient`: auth, validation, controls, crop
    switching, mock weather toggle, sim queue, history, events, health, 404/409 errors.
  - `test_service.py` — orchestration: telemetry flow, weather transition events, offline
    monitor, persistence/restore, broadcast, simulator queue draining.
  - `test_db.py` — schema, crops seeding, telemetry, downsampling, events, pruning, settings.
  - Tests use a deterministic `FakeClock` and a `ToggleProvider`, so the suite runs in under a
    second without network access.
- **Simulator + backend smoke run:** live HTTP/WebSocket session verified pump start at 46 %,
  stop at target ≥ 75 %, and `device_offline` emission after the simulator exits.
- **Dashboard:** strict TypeScript + Vite production build; headless Chromium checks at
  390 × 844 (mobile, 2× DPR) and 1440 × 900+ (desktop): no console/page errors, no horizontal
  overflow, live watering, manual mode + pump, crop switching, rain-soon early stop and rain
  delay, clear-sky resume, drain → lockout → refill → clear, chart tooltip and range switching,
  offline banner, manifest and service worker served correctly.
- **Firmware:** not compiled/flashed here (no `arduino-cli` or hardware in the build
  environment); the sketch targets the documented ESP32 Arduino core 2.x/3.x APIs and the same
  tested telemetry contract as the simulator.

## 7. Extension points

- **Crop editor:** crops already live in a table with all threshold columns; add write
  endpoints + form and the engine needs no change.
- **Multi-zone:** `EngineState` is per-zone in structure; add a zone id to telemetry and a map
  of engine states.
- **Auth for the dashboard:** add a reverse-proxy or FastAPI session dependency in front of
  `/api/*` (except device telemetry) and `/ws`.
- **Pump flow estimation:** `pump_started_at` + tank drain rate gives litres/min with a tank
  geometry constant; could add volume-based scheduling.
- **Real OWM alerts / hourly forecast:** swap `analyze_slices` inputs; the rain rule and
  summary formatting are already shared by all providers.
