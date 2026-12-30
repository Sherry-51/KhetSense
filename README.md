# 🌱 KhetSense — Weather-Aware Smart Agriculture & Automated Irrigation System

A **local-first** smart-greenhouse system built for the Computer Architecture project
(UVAS Lahore mini-greenhouse prototype). An ESP32 node (or the included Python simulator)
reads soil moisture, air temperature/humidity and tank level every ~5 s and posts them to a
FastAPI backend. The backend runs the irrigation decision engine — **weather-aware rain
delay**, **dynamic crop profiles**, **dry-run tank lockout**, **max-runtime guard** and
**manual override** — and serves a mobile-first React PWA dashboard over the local network.

No cloud, no Blynk, no accounts: one laptop runs the whole stack and the phone on the same
Wi-Fi opens `http://<laptop-ip>:8000/`.

![Desktop dashboard](docs/screenshots/dashboard-desktop.png)

<p align="center">
  <img src="docs/screenshots/dashboard-mobile.png" alt="Mobile dashboard" width="300" />
</p>

🎥 **[Watch the demo video](demo-video.mp4)**

## Quick start

**Prerequisites:** [`uv`](https://docs.astral.sh/uv/) (installs Python deps; Python ≥ 3.11),
Python 3 (for the simulator), and Node.js + npm (only needed to rebuild the dashboard —
if `backend/app/static/index.html` already exists, the prebuilt dashboard is served).
`openssl` + `socat` are optional: they enable the local HTTPS proxy used for full phone PWA
installation (the demo works without them over plain HTTP).

```bash
./scripts/start-demo.sh
```

The script syncs the backend, builds the dashboard if needed, starts the backend on
`0.0.0.0:8000`, waits until it is healthy, starts the device simulator, and prints the URLs
to open. Press **Ctrl+C** to stop everything.

| Where | URL |
| --- | --- |
| Laptop dashboard | `http://localhost:8000/` |
| Phone / tablet (same Wi-Fi) | `http://<laptop-ip>:8000/` (printed by the script) |
| Installable app (HTTPS proxy, same Wi-Fi) | `https://<laptop-ip>:8443/` — install the local CA first |
| API docs (Swagger UI) | `http://localhost:8000/docs` |
| Health check | `http://localhost:8000/api/health` |

`./scripts/start-demo.sh --help` lists options: `--rebuild` (force a new dashboard build),
`--no-sim` (wait for a real ESP32), `--port 8080`, `--no-https`, `HTTPS_PORT=8443`,
`SIM_INTERVAL=1.5`. Make sure TCP ports 8000 (and 8443 for the app install) are allowed
through the laptop firewall, e.g. `sudo ufw allow 8000/tcp && sudo ufw allow 8443/tcp`.

### Install it on the phone as an app (PWA)

Full PWA installation (`Install app`, standalone full-screen window, offline app shell) needs
a **secure origin** — browsers refuse service workers on plain-HTTP LAN addresses, so Chrome
only offers "Create shortcut" there. `start-demo.sh` therefore also starts a small TLS proxy
(`socat`) on **8443** backed by a local *KhetSense Local CA* (needs `openssl` + `socat`):

1. On the phone, open `http://<laptop-ip>:8000/khetsense-ca.crt` and download the CA
   certificate (public part; generated once in `backend/data/tls/`).
2. Trust it once:
   - **Android:** Settings → Security → Encryption & credentials → Install a certificate →
     **CA certificate** → select the downloaded `khetsense-ca.crt` (menu label varies by OEM;
     on some phones it's under Settings → More security settings).
   - **iPhone:** download the profile, then Settings → General → VPN & Device Management →
     install *KhetSense Local CA*, then General → About → **Certificate Trust Settings** →
     enable full trust for it.
3. Open `https://<laptop-ip>:8443/` in Chrome/Safari → menu → **Install app** /
   **Add to Home Screen**. It launches full-screen with its own icon and caches the app shell
   for offline use.
4. If the laptop's Wi-Fi IP changes, the script re-issues the server certificate for the new
   IP automatically (the CA stays the same, so the phone does not need to re-trust it).

The ESP32 and simulator keep using plain HTTP on port 8000; the proxy only wraps the browser
traffic. Use `--no-https` to skip it.

**Default demo path:** no hardware and no weather API key are required. The **simulator**
plays the ESP32 (same HTTP contract, same headers) and **mock weather** provides clear /
rain-soon forecasts. The built-in weather card can switch the mock forecast live.

### Manual start (any OS)

```bash
# 1. Backend — serves API + WebSocket + built dashboard
cd backend
uv sync
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000

# 2. Simulator (second terminal, repo root)
python3 simulator/sim.py --server http://127.0.0.1:8000
```

For dashboard development with hot reload (`http://localhost:5173`, `/api` and `/ws` proxied
to port 8000):

```bash
cd dashboard && npm install && npm run dev
```

Rebuild the production bundle served by FastAPI (outputs to `backend/app/static`):

```bash
cd dashboard && npm run build
```

## Demo in 60 seconds

1. Open the dashboard — the simulator's soil starts at 46 %, below Leafy Greens' 55 % minimum,
   so the hero card turns emerald **Watering** and soil climbs toward the 75 % target.
2. **Weather-aware rain delay (USP 1):** while watering (or after pressing *Dry the soil* in
   the Simulator panel while idle), switch *Demo forecast* to **Rain in 3 h**. A running pump
   stops early (`rain_stop`); dry soil is not watered while rain is expected, and the hero
   turns ocean-blue **Rain delay**. Switch back to **Clear skies** to resume.
3. **Dynamic crop profiles (USP 2):** switch *Crop profile* between Leafy Greens (55→75 %),
   Tomatoes (40→65 %) and Herbs (35→55 %). Thresholds, metric captions, chart rules and
   activity log update instantly; if soil is now below the new minimum, watering starts.
4. **Dry-run lockout (USP 3):** press *Drain the tank* (sets 8 %). The hero turns crimson
   **Lockout**, the pump is forced off and the manual pump button is disabled. *Refill the tank* (92 %)
   clears the lockout (hysteresis clears at ≥ 20 %).
5. **Live telemetry + manual override (USP 4):** watch metric tiles, the history chart
   (15 m / 1 h / 6 h, hover tooltip, pump-on shading) and the activity timeline update from
   WebSocket pushes. Switch to **Manual**, start/stop the pump, then return to **Auto**.
6. Stop the simulator (Ctrl+C) — after 15 s without telemetry the device shows **Offline**
   with a warning event; commands are still accepted between ticks while it is connected.

A detailed presenter script is in [`docs/DEMO.md`](docs/DEMO.md).

## What's inside

```
backend/            FastAPI backend (Python 3.14 / uv)
  app/
    main.py         REST API, WebSocket /ws, static dashboard hosting
    service.py      Orchestration: telemetry ticks, events, state snapshot, offline monitor, sim queue
    decision.py     Pure irrigation decision engine (dry-run lockout → manual → auto/rain delay/runtime guard)
    weather.py      Open-Meteo / OpenWeatherMap providers (15 min cache) + mock provider + rain rule
    crops.py        Built-in crop profiles
    db.py           SQLite (stdlib sqlite3): telemetry, events, settings
    schemas.py      Pydantic API contract
    static/         Built dashboard bundle (generated by `npm run build`)
  tests/            100 pytest tests (decision engine, weather, API, service, DB)
  .env.example      Configuration template
dashboard/          React 19 + TypeScript + Vite mobile-first PWA
  src/              App, hooks (WebSocket + polling fallback), components, styles
  public/           Manifest, KhetSense brand assets + icons, offline-shell service worker
simulator/sim.py    Device simulator (stdlib only) — physics, demo commands, local failsafes
firmware/           ESP32 Arduino sketch + wiring/calibration guide (config.h.example)
scripts/            start-demo.sh
docs/               PLAN.md, ARCHITECTURE.md, DEMO.md, screenshots/
```

## Core behaviour

**Decision priority** (re-evaluated on every telemetry tick and immediately on any dashboard
control/weather/crop change):

1. **Dry-run lockout** — tank `< 15 %` forces the pump off and latches a lockout; it clears at
   tank `≥ 20 %`. Lockout overrides every mode, including manual — the pump is forced off
   while latched.
2. **Manual mode** — the pump follows the user's toggle (switching to manual starts with the
   pump off). No rain delay or automatic runtime guard in manual, but the pump stays off while
   locked out (device failure: 3 failed telemetry posts → pump off).
3. **Automatic mode**
   - *Pump on* → keep watering until soil `≥ moisture_target` for the active crop. If rain
     becomes expected while watering, stop early (`rain_stop`). If `max_pump_seconds`
     (120 s) elapses first, stop with a critical `max_runtime` event and retry after
     `max_runtime_cooldown_seconds` (60 s).
   - *Pump off, soil < `moisture_min`* → if rain is expected within the next 6 h, **delay**
     and log `rain_delay` once; otherwise start the pump.
   - *Soil ≥ `moisture_min`* → no watering (`moisture_ok`).
   - *Weather unavailable* → fail open (water normally) and log a `weather_unavailable` warning.
   - *Device offline* (> 15 s without telemetry) → status `offline`, pump command is off.

**Derived status:** `offline | lockout | watering | rain_delay | cooldown | idle`.

**Rain rule:** any 3-hour forecast slice overlapping the next 6 h with
`pop ≥ 50 %` **or** `rain volume ≥ 0.5 mm`. Forecast cached for 15 minutes.

**Default crops**

| Crop | Soil moisture min → target | Ideal temperature |
| --- | --- | --- |
| 🥬 Leafy Greens (default) | 55 % → 75 % | 15–24 °C |
| 🍅 Tomatoes | 40 % → 65 % | 18–28 °C |
| 🌿 Herbs | 35 % → 55 % | 18–30 °C |

## Weather: live forecast (Open-Meteo by default) and mock

`WEATHER_PROVIDER=auto` (default) uses a **live forecast**:

- **Open-Meteo** (free, no API key) when `OPENWEATHER_API_KEY` is empty — works out of the box.
- **OpenWeatherMap** when `OPENWEATHER_API_KEY` is set.

The **mock** provider is used only when explicitly selected (`WEATHER_PROVIDER=mock`), e.g.
for offline demos or the *Demo forecast* switch (`clear` / `rain_soon`) in the dashboard.

Location defaults to Lahore (`WEATHER_LAT=31.5204`, `WEATHER_LON=74.3587`,
`WEATHER_LOCATION_NAME=Lahore, PK`); no key is required:

```bash
cp backend/.env.example backend/.env
# defaults already use live Open-Meteo for Lahore, PK
```

Open-Meteo's hourly forecast is aggregated into 3-hour slices (rain summed, probability and
weather severity maximised, temperature averaged) and checked with the same rain rule. The
OpenWeatherMap 5-day/3-hour endpoint (`/data/2.5/forecast`) remains available with a key. The
result is cached for 15 minutes (`POST /api/weather/refresh` forces a refresh), and timeouts,
HTTP errors or an empty forecast are treated as "unavailable" (fail-open + warning). With the
mock provider the dashboard shows a *Demo forecast* switch (`clear` / `rain_soon`).

## Configuration

Copy [`backend/.env.example`](backend/.env.example) to `backend/.env` (or a root `.env`);
environment variables override both. All settings are optional.

| Variable | Default | Notes |
| --- | --- | --- |
| `DEVICE_TOKEN` | `local-device-token` | Shared secret for `X-Device-Token` on telemetry posts (simulator and ESP32 must match) |
| `SIMULATION_ENABLED` | `true` | Exposes `/api/demo/*` and the dashboard Simulator panel |
| `WEATHER_PROVIDER` | `auto` | `auto` (OWM if key present, else Open-Meteo) · `openmeteo` · `openweathermap` · `mock` |
| `OPENWEATHER_API_KEY` | *(empty)* | Optional OWM API key; leave empty for keyless Open-Meteo |
| `WEATHER_LAT` / `WEATHER_LON` / `WEATHER_LOCATION_NAME` | Lahore | Forecast location |
| `WEATHER_CACHE_MINUTES` | `15` | Forecast cache lifetime |
| `WEATHER_HORIZON_HOURS` | `6` | How far ahead the rain rule looks |
| `RAIN_PROBABILITY_THRESHOLD` | `0.5` | `pop` triggers rain delay at/above this |
| `RAIN_MM_THRESHOLD` | `0.5` | Rain volume (mm) triggers rain delay at/above this |
| `DISPLAY_TIMEZONE` | `Asia/Karachi` | Timezone for forecast slice labels / summaries |
| `TANK_LOW_THRESHOLD` / `TANK_CLEAR_THRESHOLD` | `15` / `20` | Dry-run lockout hysteresis (%) |
| `MAX_PUMP_SECONDS` | `120` | Auto max continuous pumping before stop + cooldown |
| `MAX_RUNTIME_COOLDOWN_SECONDS` | `60` | Retry cooldown after a max-runtime stop |
| `DEVICE_OFFLINE_SECONDS` | `15` | Silence after which the device is marked offline |
| `TELEMETRY_POLL_SECONDS` | `5` | Poll interval returned to devices (`poll_seconds`) |
| `DATA_DIR` | `backend/data` | SQLite database directory (`irrigation.db`) |
| `TELEMETRY_RETENTION_DAYS` | `7` | Old telemetry cleanup window |

## Device simulator

`simulator/sim.py` uses only the Python standard library and behaves like the ESP32: it posts
telemetry with `X-Device-Token` / `X-Device-Source: simulator`, applies the returned relay
command, models soil/tank/temperature/humidity physics, consumes demo commands from the
dashboard, and mirrors the firmware's local failsafes (local dry-run guard, pump off after 3
failed posts).

```bash
python3 simulator/sim.py --help
python3 simulator/sim.py --interval 2 --soil 46 --tank 55
python3 simulator/sim.py --interval 0.35 --wet-rate 96 --tank-drain-rate 24 --seed 7   # fast demo
```

Useful flags: `--server`, `--token`, `--interval`, `--soil`, `--tank`, `--temperature`,
`--humidity`, `--dry-rate`, `--wet-rate`, `--tank-drain-rate`, `--max-ticks`, `--seed`,
`--quiet`.

The dashboard's **Simulator** panel (shown while the current device source is `simulator` and
simulation is enabled) queues `dry_soil`, `drain_tank` and `refill_tank` for the next tick.

## ESP32 firmware

The Arduino sketch in [`firmware/khetsense_esp32/`](firmware/khetsense_esp32/) speaks the same
API contract as the simulator: sensors → `POST /api/device/telemetry`, relay ← `pump_on` in
the response. It includes local failsafes (dry-run lockout at 15 %/20 %, 130 s pump runtime
backup, pump off after 3 failed posts) and automatic reconnect. Wiring, calibration and
Arduino IDE setup are documented in [`firmware/README.md`](firmware/README.md).

## API summary

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Liveness + effective weather provider |
| `POST` | `/api/device/telemetry` | Device sensors (`X-Device-Token`, optional `X-Device-Source`); returns relay command + `sim_commands` |
| `GET` | `/api/state` | Full snapshot: device, telemetry, irrigation, crop(s), limits, weather, recent events |
| `GET` | `/api/history?minutes=60&max_points=600` | Downsampled telemetry history for the chart |
| `GET` | `/api/events?limit=50` | Activity / alert log |
| `POST` | `/api/control` | `{mode?, pump?}` — mode change and/or manual pump toggle |
| `PUT` | `/api/crops/active` | `{crop_id}` — switch dynamic crop profile |
| `POST` | `/api/weather/refresh` | Force a weather refresh |
| `PUT` | `/api/demo/weather` | `{scenario: "clear" \| "rain_soon"}` — mock forecast toggle |
| `POST` | `/api/demo/sim/{action}` | Queue `dry_soil` / `drain_tank` / `refill_tank` for the simulator |
| `WS` | `/ws` | Live pushes `{type: "state", data: <StateOut>}` |

Full request/response schemas are available at `/docs` (Swagger UI) or in
`backend/app/schemas.py`. See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for internals and
event codes.

## Tests & verification

```bash
cd backend && uv run pytest -q          # 93 tests: decision engine, weather, API, service, DB
cd dashboard && npm run build           # strict TypeScript check + production build
python3 simulator/sim.py --max-ticks 3  # quick simulator smoke test against a running backend
```

The dashboard was also verified in headless Chromium at mobile (390 × 844) and desktop
(1440 × 900+) sizes: live WebSocket updates, mode/pump controls, crop switching, mock rain
scenario, simulator demo actions, chart tooltips and range switching, offline states, PWA
manifest and service worker, with no console errors.

## Limitations & next steps

- **Single greenhouse / single device** — the backend tracks one active device; simulator
  and ESP32 should not post at the same time.
- **Local trust model** — the dashboard API has no user accounts (LAN demo); only device
  telemetry is token-protected. Do not expose the server to the internet.
- **Hardware pending** — the ESP32 sketch was written against the tested simulator contract
  and ESP32 Arduino APIs but not yet flashed/compiled in this environment (no board connected
  and no `arduino-cli` installed).
- **Weather fallback** — the live forecast uses keyless Open-Meteo by default (or
  OpenWeatherMap when a key is set); it needs internet access and degrades to fail-open
  ("Weather data unavailable") if the provider cannot be reached. Set `WEATHER_PROVIDER=mock`
  for an offline demo.
- Possible extensions: multi-zone irrigation, soil/temperature sensor calibration UI,
  pump flow-rate estimation, historical CSV export, per-device tokens.

## Documentation

- [`docs/PLAN.md`](docs/PLAN.md) — build plan, milestones, locked decisions
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — components, decision engine, data model, API contract, design notes
- [`docs/DEMO.md`](docs/DEMO.md) — step-by-step demo/viva script with expected results
- [`firmware/README.md`](firmware/README.md) — ESP32 wiring, calibration, setup, troubleshooting

## Project context

Built as the software system for the **Weather-Aware Smart Agriculture & Automated
Irrigation System** course project (Computer Architecture, 5th Semester), targeting a
UVAS Lahore mini-greenhouse prototype. The simulator and real ESP32 share the same telemetry
contract, so the backend and dashboard work unchanged with hardware; weather runs live from
keyless Open-Meteo by default, with an opt-in mock provider for offline demos.
