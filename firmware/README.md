# KhetSense ESP32 Firmware

Arduino firmware for the greenhouse node. It reads the sensors, posts a telemetry tick to
the local backend every ~5 s, and switches the pump relay according to the backend's
decision — with local safety failsafes that work even if the backend misbehaves or the
Wi-Fi drops. All weather awareness, rain delay, crop profiles and scheduling live on the
backend, so the firmware stays small and the Python simulator (`simulator/sim.py`) speaks
the exact same protocol.

```
firmware/khetsense_esp32/
├── khetsense_esp32.ino   ← sketch (open in Arduino IDE)
└── config.h.example      ← copy to config.h and fill in your values
```

## Hardware

| Part | Purpose | ESP32 pin |
| --- | --- | --- |
| ESP32 DevKit v1 (or similar) | Controller with Wi-Fi | — |
| Capacitive soil moisture sensor (v1.2/v2.0, analog) | Soil moisture % | `AOUT` → **GPIO34** (ADC1_CH6, input-only) |
| DHT22 (AM2302) | Air temperature + humidity | `DATA` → **GPIO4**, 10 kΩ pull-up to 3V3 |
| HC-SR04 ultrasonic sensor | Water tank level % | `TRIG` → **GPIO5**, `ECHO` → divider → **GPIO18** |
| 1 × relay module (active-LOW or active-HIGH — select in `config.h`) | Pump switch | `IN` → **GPIO26** |
| 5 V / 12 V DC pump + tubing | Irrigation | Through relay contacts, separate supply |

### Wiring notes

- **Power:** ESP32 and sensors from USB or a 5 V supply. Relay module `VCC` → 5 V (or 3V3 if
  your module supports it), `GND` → ESP32 GND. Power the pump from its own supply through
  the relay contacts and **join the grounds** (ESP32 GND ↔ relay/pump supply GND).
- **HC-SR04 ECHO is 5 V** — never connect it directly to the ESP32. Use a divider:
  `ECHO ──[1 kΩ]──┬── GPIO18`, and `┬──[2 kΩ]── GND` (gives ≈ 3.3 V).
- **Relay logic:** the sketch drives the relay OFF-first at boot so the pump cannot glitch on.
  Most optocoupler relay modules are active-LOW (`RELAY_ACTIVE_LOW = true`), but some are
  active-HIGH (`RELAY_ACTIVE_LOW = false`). Check which one you have: with the dashboard in
  Manual OFF, the relay status LED must be OFF and the pump must not run. If the status LED is
  ON while the dashboard says OFF (and goes off when the ESP32 is unplugged), your module is
  active-HIGH → set `RELAY_ACTIVE_LOW = false` in `config.h` and re-upload.
- **Soil sensor:** power at 3.3 V so `AOUT` stays within the ESP32 ADC range. Insert the probe
  at root depth (~8–10 cm), not touching the pot edge. Waterproof the electronics above the
  probe (heat-shrink / conformal coating) — only the prongs should get wet.
- **HC-SR04 on the tank:** mount at the top of the reservoir pointing straight down at the
  water surface, clear of the walls, with no condensation drips on the transducers. Keep the
  water surface at least `TANK_FULL_DISTANCE_CM` (default 6 cm, above the ~2 cm dead zone)
  below the sensor when the tank is full. It is **not** submersible.
- **DHT22:** keep it out of direct spray/sunlight; a membrane housing helps in a humid
  greenhouse. It needs ~2 s between reads, and the sketch reads it every ~5 s.
- **Pump:** small submersible DC pump (5 V or 12 V, ≤ 1–2 A) switched by the relay. Add a
  flyback diode across a DC pump coil if your relay board does not include one. Keep water
  away from mains wiring; if you use mains-powered equipment, get it checked by a qualified
  person.

## Arduino IDE setup

1. Install the **Espressif ESP32 board package** (Boards Manager → search `esp32` by Espressif
   Systems; add `https://espressif.github.io/arduino-ide/boards.json` if needed).
2. Install libraries via Library Manager:
   - **DHT sensor library** (Adafruit) — also installs **Adafruit Unified Sensor**
   - **ArduinoJson** (v7.x, Benoit Blanchon)
3. Copy `config.h.example` → `config.h` in `firmware/khetsense_esp32/` and edit:
   - `WIFI_SSID` / `WIFI_PASSWORD` (2.4 GHz network — ESP32 cannot join 5 GHz-only SSIDs)
   - `SERVER_URL`: the laptop's LAN IP + port, e.g. `http://192.168.1.50:8000`
     (find it with `hostname -I` on Linux or `ipconfig` on Windows; **no trailing slash**)
   - `DEVICE_TOKEN`: must match `DEVICE_TOKEN` in `backend/.env` / `.env`
     (default `local-device-token`)
   - calibration values below
4. Open `khetsense_esp32.ino`, select **ESP32 Dev Module** (and the right port), upload, then
   open Serial Monitor at **115200 baud**.

> `config.h` is git-ignored so your Wi-Fi password and token stay local.

## Calibration

Do this once with your actual sensors; defaults are typical values only.

**Soil moisture** (raw 12-bit ADC, 0–4095, lower = wetter on capacitive probes):

1. Temporarily add `Serial.println(analogRead(PIN_SOIL_ADC));` in `loop()` or watch the raw
   value, or use a tiny test sketch.
2. Probe dry in air → note the number → `SOIL_ADC_DRY` (e.g. `3200`).
3. Probe in a cup of water → note the number → `SOIL_ADC_WET` (e.g. `1400`).
4. The sketch maps raw → 0–100 % between these two points, uses a median of 9 samples and an
   EMA smoother (`SOIL_EMA_ALPHA`, default 0.35).

**Tank level** (HC-SR04, mounted at the top looking down):

1. Measure the distance from the sensor face to the tank bottom (empty) → `TANK_EMPTY_DISTANCE_CM`.
2. Measure the distance from the sensor face to the water surface when the tank is filled to
   the top mark → `TANK_FULL_DISTANCE_CM` (keep ≥ 6 cm to stay out of the dead zone).
3. Each cycle takes the median of up to 3 pings and converts distance → 0–100 %.

If a DHT22 read fails, the firmware reuses the last good temperature/humidity. If the
ultrasonic ping fails, it reuses the last known tank level (or 0 % before the first valid
ping, which keeps the pump locked out safely).

## Local failsafes (independent of the backend)

| Condition | Firmware behaviour |
| --- | --- |
| Tank level `< 15 %` | Pump forced OFF and latched **local dry-run lockout** (even if backend says ON) |
| Tank level `≥ 20 %` while locked out | Lockout clears (hysteresis matches the backend) |
| Pump running `> 130 s` (`LOCAL_MAX_PUMP_MS`) | Backup cut-off: pump OFF and latched until the backend command says `pump_on = false` (backend's own limit is 120 s) |
| Backend unreachable / non-200 for 3 consecutive tries | Pump OFF (`MAX_FAILURES_BEFORE_STOP = 3`); sensor loop and relay safety keep running |
| DHT22 / HC-SR04 read error | Reuse last good value (tank defaults to 0 % before any valid ping) |
| Boot | Relay driven OFF before anything else |

> The backend enforces the same dry-run lockout, rain delay, crop thresholds and max-runtime
> guard. The firmware failsafes are a second line of defence for Wi-Fi loss, a stuck command,
> or a backend bug.

## Protocol (what the sketch sends and expects)

`POST {SERVER_URL}/api/device/telemetry`

Headers: `Content-Type: application/json`, `X-Device-Token: <DEVICE_TOKEN>`,
`X-Device-Source: esp32`

```json
{ "soil_moisture": 46.2, "temperature": 26.4, "humidity": 52.1, "tank_level": 55.0, "rssi": -52 }
```

Response (`200 OK`):

```json
{
  "pump_on": true,
  "mode": "auto",
  "reason_code": "watering",
  "reason": "Soil moisture 46% is below the 55% minimum for Leafy Greens — watering.",
  "poll_seconds": 5,
  "server_time": 1766400000.0,
  "crop_id": "leafy_greens",
  "profile": {
    "id": "leafy_greens", "name": "Leafy Greens", "icon": "🥬",
    "description": "Lettuce & spinach — thirsty, cool-loving greens.",
    "moisture_min": 55.0, "moisture_target": 75.0, "temp_min": 15.0, "temp_max": 24.0
  },
  "sim_commands": []
}
```

The sketch uses `pump_on`, `reason_code` and `poll_seconds` (clamped 1–60 s; default 5 s).
`sim_commands` is empty for real hardware (demo commands are only delivered to the
simulator). A `401` means the token does not match the backend — fix `DEVICE_TOKEN`.

## Running it end-to-end

1. On the laptop, start the backend on all interfaces (so the ESP32 and phones can reach it):

   ```bash
   ./scripts/start-demo.sh          # starts backend on 0.0.0.0:8000 + simulator
   # or manually:
   cd backend && uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```

   Allow TCP port **8000** through the laptop firewall if prompted. Phone/laptop/ESP32 must
   be on the same Wi-Fi/LAN.

2. Stop the simulator if it is running (only one device should post at a time — the last
   writer wins): `pkill -f "simulator/sim.py"` or `Ctrl+C` in its terminal.
3. Power the ESP32. After ~5 s the Serial Monitor shows `[pump] …` / `[telemetry] …` lines and
   the dashboard switches to the live device:
   - Header connection chip: **Live**
   - Device source shows `esp32` with RSSI, and the simulator demo panel disappears
   - Crop switching, rain delay (mock or OpenWeatherMap), manual pump and lockout all work
     identically to the simulator.

## Troubleshooting

| Symptom (Serial Monitor) | Likely cause / fix |
| --- | --- |
| `[wifi] not connected yet` | Wrong SSID/password, or network is 5 GHz-only. Check the serial log / router. |
| `[http] telemetry failed: HTTP -1` / `connection failed` | Wrong `SERVER_URL` IP/port, laptop firewall blocking 8000, or backend started on `127.0.0.1` instead of `0.0.0.0` (and the phone/ESP32 can't reach it). Test `http://<laptop-ip>:8000/api/health` from a phone browser. |
| `HTTP 401` | `DEVICE_TOKEN` doesn't match `backend/.env` / `.env`. |
| `HTTP 422` | Sensor value out of range (e.g. humidity > 100, temperature < -40). Check wiring/calibration. |
| Soil reading stuck at 0 % or 100 % | Wrong calibration; measure `analogRead(PIN_SOIL_ADC)` dry/wet and update `SOIL_ADC_DRY`/`SOIL_ADC_WET`. |
| Tank always 0 % / always locked out | HC-SR04 wiring (TRIG/ECHO swapped, missing 1 kΩ/2 kΩ divider) or distances swapped: `TANK_EMPTY_DISTANCE_CM` must be larger than `TANK_FULL_DISTANCE_CM`. |
| Pump never runs | Tank below 15 % (lockout), dashboard in manual mode with pump off, or rain expected (rain delay — check the weather card). Also confirm relay `IN` is on GPIO26 and active-LOW setting matches your module. |
| DHT22 reads fail | Missing 10 kΩ pull-up on DATA, wrong pin, or reads faster than every 2 s. |
| Dashboard still shows simulator panel | The ESP32 has not successfully posted yet, or the simulator is still running. |

## Notes for the report / demo

- The ESP32 firmware and Python simulator implement the **same telemetry contract**
  (`POST /api/device/telemetry` → relay command), so the software stack is fully testable
  before the hardware is wired.
- The `X-Device-Source: esp32` header lets the backend report the device source and hides
  the simulator-only demo buttons automatically.
- The 5 s poll matches the 5 s sensor-read requirement; the backend's max-runtime guard
  (120 s) and the firmware backup (130 s) bound continuous pump operation.
