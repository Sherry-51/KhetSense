# Demo & Viva Script — KhetSense

A presenter-ready walkthrough of the Weather-Aware Smart Agriculture & Automated Irrigation
System. Total live demo: ~5–7 minutes. The default path uses the **simulator** and **mock
weather** — no hardware or API key needed.

## 1. Before the demo

- **Fresh start (recommended):** stop any running server, then reset the local database so the
  history and activity log start clean:

  ```bash
  rm -f backend/data/irrigation.db
  ```

  (Optionally `rm -rf backend/data`.) The dashboard build is already in `backend/app/static`;
  pass `--rebuild` if you changed frontend code.
- **Start everything:**

  ```bash
  ./scripts/start-demo.sh
  ```

  Wait for the banner and the URLs. The simulator's first tick lands within ~2 s.
- **Open the dashboard** on the laptop: `http://localhost:8000/` (and `/docs` in a spare tab
  for the API contract). On a phone connected to the same Wi-Fi, open
  `http://<laptop-ip>:8000/` for instant access (or **Create shortcut**); for a full-screen
  installed app, trust the local CA once and open `https://<laptop-ip>:8443/` (see Step 9).
- **Keep the terminal visible** next to the browser: the simulator log shows each tick
  (`soil … tank … temp … pump=ON/OFF …`) and the backend log is at
  `/tmp/khetsense-demo/backend.log`.
- **Opening pitch (20 s):** "KhetSense is a local-first, weather-aware irrigation system for a
  mini-greenhouse. An ESP32 — here replaced by a Python simulator on the exact same protocol —
  measures soil moisture, temperature, humidity and tank level every 5 seconds. Our FastAPI
  backend decides when to water using weather forecasts, crop-specific thresholds and tank
  safety limits, and pushes live state to this mobile-first dashboard over WebSocket. No cloud,
  no Blynk."

> The simulator's default physics: soil wets at 48 %/min (net ~42 %/min after drying) and the
> tank drains at 21 %/min while the pump is on. Reaching the Leafy Greens target (75 %) from
> 46 % takes about 40 s of wall-clock time.

## 2. Demo flow

### Step 1 — First tick and automatic watering (USP 4: real-time dashboard + telemetry)

**Do:** Open the dashboard and watch the first few seconds.

**Expected:**
- Header chip: **Live** (WebSocket connected).
- Hero card is emerald green, pill **Watering**, with title/description and reason: soil
  moisture 46 % is below the 55 % minimum for Leafy Greens.
- Metric tiles show soil ~46 %, tank ~55 %, temperature ~26.5 °C, humidity ~52 %. The soil tile
  shows the active crop range (min 55 → target 75) and its caption says watering is in progress.
- Activity shows *"Pump started — soil moisture 46% is below the 55% minimum for Leafy Greens."*
- Within ~10 s the history chart starts drawing green soil and blue tank lines with a shaded
  **pump on** band; the runtime meter in the hero fills while the pump is on (limit 120 s from
  `limits.max_pump_seconds`).
- After ~40 s soil reaches 75 % → pump stops automatically: the hero turns pine with pill
  **Stable** and title **Target reached** ("Target moisture reached (75% ≥ 75%) — watering
  complete."), activity logs *"Pump stopped — target moisture reached (75% ≥ 75% for Leafy
  Greens)."*, tank is ~40 %. On later ticks the title becomes **Soil looks healthy**.

**Say:** "Telemetry is pushed over WebSocket on every tick. The backend stops watering at the
crop's target moisture, not just when it hits the minimum."

---

### Step 2 — Weather-aware rain delay (USP 1)

**Do:** In the *Weather outlook* card, under **Demo forecast**, click **🌧️ Rain in 3 h**. Wait
for the toast ("Demo forecast set to rain in 3 hours."). Then click **Dry the soil** in the
*Simulator* panel.

**Expected:**
- Weather card updates instantly: summary *"Rain likely around <time> (75% chance, 3.2 mm)."*,
  slices show Now ⛅ 28° / +3 h 🌧️ 24° 75% rain · 3.2 mm / +6 h 🌦️ 23° 55% rain · 1.1 mm.
  Activity logs *"Forecast updated — rain likely around …"*.
- On the next simulator tick (≤ 2 s) soil drops to ~45 % (below 55 %), but the pump does **not**
  start: the hero turns ocean-blue **Rain delay** with reason "Soil is dry (45% < 55%), but
  irrigation is delayed — rain likely around …". Activity logs a warning *"Irrigation delayed —
  soil at 45% (below 55%), but …"* only once (the flag latches; it does not spam).
- Leave it running for a few ticks: the simulator log keeps showing `pump=OFF`, and the
  activity log stays clean.

**Say:** "This is our main USP. The backend looks at every 3-hour forecast slice overlapping
the next 6 hours. If any slice has a rain probability of 50 % or more, or 0.5 mm or more of
rain, automatic irrigation is delayed when the soil is dry. Once the delay is on, it logs one
warning instead of repeating every tick."

---

### Step 3 — Dynamic crop profiles (USP 2)

**Do:** With soil still dry (~44–45 %) and the forecast still on *Rain in 3 h*, click
**🌿 Herbs** in *Crop profile*. Then click **🥬 Leafy Greens** again.

**Expected:**
- Switching to Herbs (min 35 %, target 55 %): the crop row highlights, a toast confirms, and
  the hero immediately turns pine **Stable** — soil at ~45 % is above Herbs' 35 % minimum, so
  the rain delay is no longer needed (activity logs *"Soil moisture recovered to 45% — rain
  delay no longer needed."* / `rain_delay_cleared`). Metric captions and chart dashed rules now
  show 35 % / 55 %; the temperature tile switches to the 18–30 °C Herbs range.
- Switching back to Leafy Greens (min 55 %): soil 45 % < 55 % and rain is still expected, so
  the hero returns to **Rain delay** immediately (activity: *"Irrigation delayed — …"*).
  Leave the active crop on **Leafy Greens** for the next steps.
- If you have a moment, briefly click **🍅 Tomatoes** (min 40 %, target 65 %): at ~45 % soil it
  is also idle there, and the tile captions and chart dashed rules switch to 40 % / 65 % —
  then click back to Leafy Greens. (Switching crops in auto mode re-evaluates the engine
  immediately, without waiting for the next tick.)

**Say:** "Crop profiles are stored in SQLite and each has its own moisture window and ideal
temperature range. Changing the crop immediately changes the control decision and the
dashboard thresholds — it's not just a label."

---

### Step 4 — Clear skies, resume, and the early rain stop

**Do (a):** Switch *Demo forecast* back to **☀️ Clear skies**.

**Expected:** Weather card returns to "No rain expected in the next 6 hours." Because soil is
still below Leafy Greens' minimum, the backend resumes immediately: activity logs *"Rain is no
longer expected — resuming automatic irrigation."* and *"Pump started — …"*, hero turns emerald
**Watering**, soil starts climbing.

**Do (b) — optional but impressive:** While the pump is watering (a few seconds later), switch
*Demo forecast* to **🌧️ Rain in 3 h**.

**Expected:** The pump stops on the spot — not waiting for the target — with a warning event
*"Pump stopped early — rain likely around … Moisture is at 5x% (target 75%)."* (`rain_stop`).
Since soil is still below minimum and rain is expected, the status becomes **Rain delay**.
Switch back to **Clear skies** to resume watering again.

**Say:** "If rain is announced mid-cycle, we don't finish the watering cycle — we stop early
and let the forecast take over. That saves water."

---

### Step 5 — Tank level and dry-run lockout (USP 3)

**Do (a):** While the pump is running (or idle — either works), click **Drain the tank** in
the Simulator panel.

**Expected:** On the next tick tank reads ~7–8 %. The hero turns crimson, pill **Lockout**,
title **Pump locked out**, with the alert *"Pump disabled until the tank reaches 20%. Refill the
reservoir to clear the lockout."* and reason "Tank at 7% is below the 15% safety limit — pump
locked out until the tank reaches 20%." Activity logs the **Critical** event *"Low water
lockout — tank at 7% (below 15%). Pump disabled until the tank reaches 20%."* The pump is
forced OFF (simulator log shows the `local dry-run guard` line and `pump=OFF`), and the tank
tile shows 7 % in red with the 15 % / 20 % threshold markers.

**Do (b):** Switch the mode switch to **Manual** while locked out.

**Expected:** The manual pump button is disabled and labeled **"Pump locked — low water"** —
dry-run safety overrides every mode. (API-wise, the engine keeps `pump_on=false` while locked
out even if the pump is requested in manual mode, and toggling the pump outside manual mode
returns `409`.)

**Do (c):** Click **Refill the tank**.

**Expected:** On the next tick tank ~92 %. Activity logs `"Tank recovered to 92% — pump lockout
cleared."`; lockout alert disappears. If you're in **Auto** and soil is still below the active
crop's minimum (and no rain delay), watering resumes automatically; if you switched to Manual,
the pump waits for your toggle.

**Say:** "The ultrasonic sensor gives tank level. Below 15 % we latch a dry-run lockout that
cannot be bypassed — even in manual mode. It only clears at 20 %, using hysteresis so the relay
doesn't chatter around a single threshold. When the pump is running too long — 120 seconds
without reaching the target — the backend stops it as a critical event and waits 60 seconds
before retrying; the ESP32 firmware also has a 130-second backup cut-off."

---

### Step 6 — Manual override

**Do:** Switch to **Manual** (if not already). Press **Start pump**; let it run a couple of
ticks; press **Stop pump**. Then switch back to **Auto**.

**Expected:**
- Switching to Manual starts with the pump OFF (safe default): hero pine, title **Manual —
  pump off**, reason "Manual override — pump is off.", event *"Switched to manual control —
  pump follows the dashboard toggle."*
- **Start pump** → hero turns emerald, pill **Watering**, title **Manual watering**, reason
  "Manual override — pump is running.", event *"Pump started manually."* The runtime meter is
  auto-only, so it does not appear in manual. **Stop pump** → back to "Manual — pump off",
  event *"Pump stopped manually."*
- Returning to **Auto** re-evaluates immediately: if soil is below minimum and no rain is
  expected, auto watering starts; otherwise it stays idle.

**Say:** "Manual mode is for maintenance or a quick check — it starts with the pump off and is
still subject to the dry-run lockout. Auto mode brings back weather-aware control."

---

### Step 7 — Chart, events, and history

**Do:** Scroll to *Moisture & tank history*. Hover (or touch-drag) across the chart; then
switch ranges **15m / 1h / 6h**. Scroll the *Activity* card and press **Show all N events**.

**Expected:**
- Hovering shows a crosshair with time, Pump on/off badge, soil % and tank %; shaded bands mark
  pump-on intervals; dashed rules show the active crop's min and target.
- Ranges refetch history; when history is shorter than the selected range the chart zooms to
  the available data instead of leaving an empty page.
- Activity lists newest first; first 5 shown, **Show all** expands to all 30 events with
  relative timestamps ("just now", "2m ago", …) and severity colours.

---

### Step 8 — Device offline & recovery

**Do:** Stop only the simulator while leaving the backend running. In a second terminal:

```bash
pkill -f "[s]imulator/sim.py"
```

(If you started the backend and simulator in separate terminals instead of using
`start-demo.sh`, just press `Ctrl+C` in the simulator's terminal.) Wait ~15–20 s.

**Expected:** Header chip stays **Live** (the backend is up). The hero turns slate, pill
**Offline**, title **Device offline**, alert *"Telemetry stopped — check the simulator or
ESP32. Control resumes automatically when readings return."* The simulator panel shows its
offline note, and activity logs a warning *"Device offline — no telemetry from the simulator
for more than 15s."*

**Restart the simulator** in a second terminal:

```bash
python3 simulator/sim.py --server http://127.0.0.1:8000
```

**Expected:** Within ~2 s status returns (watering / idle / lockout depending on persisted
state), activity logs *"Device back online (simulator)."* The mode, crop, lockout latch and
history survived because they are persisted in SQLite and restored by the service.

**Say:** "If the device disappears, the dashboard shows it immediately with a warning event.
The service state survives restarts, and the ESP32/simulator stops the pump locally after three
failed posts so nothing runs unattended."

---

### Step 9 — Mobile PWA

**Do (plain browser):** Open the printed LAN URL `http://<laptop-ip>:8000/` on a phone (same
Wi-Fi). Optionally use the browser's "Create shortcut" for a quick icon.

**Do (full installable app):**
1. Download the local CA once from `http://<laptop-ip>:8000/khetsense-ca.crt`.
   - **Android:** Settings → Security → Encryption & credentials → Install a certificate →
     **CA certificate** → pick the downloaded file.
   - **iPhone:** install the downloaded profile, then Settings → General → About →
     **Certificate Trust Settings** → enable full trust for *KhetSense Local CA*.
2. Open `https://<laptop-ip>:8443/` → browser menu → **Install app** (Chrome) /
   **Add to Home Screen** (Safari) → launch from the home-screen icon.

**Expected:**
- Single-column layout: hero → metric tiles (2×2) → weather → history → crops → simulator →
  activity. No horizontal scrolling; tap targets are comfortable; the WebSocket connection
  chip shows **Live**. The layout reflows to the 12-column desktop grid at ≥ 960 px.
- Over HTTPS with the CA trusted, the app installs as a standalone full-screen PWA (own
  icon, no browser chrome) and the service worker caches the app shell; the browser menu
  shows **Install app** instead of only "Create shortcut". (On plain HTTP LAN URLs Chrome
  only offers a shortcut because service workers need a secure origin.)
- If the laptop IP changed since the last run, `start-demo.sh` re-issues the server
  certificate automatically; the CA stays trusted on the phone.

**Say:** "The KhetSense dashboard is an installable PWA with an offline app shell. Over HTTPS
it installs full-screen with its own icon; it connects over WebSocket with polling fallback
and reconnects on its own."

---

## 3. Optional deep-dive demos (if time or examiner asks)

### A. Max-runtime guard and cooldown

Uses a slow-wetting simulator configuration so the pump cannot reach the target within 120 s.
The backend keeps running when the simulator exits; stop the default simulator and start a
slow one in a second terminal (make sure the active crop is Leafy Greens, min 55 % / target
75 %, in Auto mode, and no rain is forecast):

```bash
pkill -f "[s]imulator/sim.py"
python3 simulator/sim.py --wet-rate 10 --dry-rate 6 --tank 85 --soil 46
```

Net wetting is +4 %/min, so after 120 s soil is only ~54 % < 75 % (the high starting tank
keeps the 21 %/min drain from hitting the 15 % lockout first). Expected: critical event
*"Pump safety stop — ran for 120s without reaching the 75% target. Cooling down before
retrying."* (`max_runtime`), hero amber **Cooldown** with title **Safety cooldown** and alert
"The pump hit its 120s safety limit — retrying in Xs. It restarts automatically if the soil is
still dry.", `reason_code` `max_runtime_cooldown`; after 60 s the pump retries automatically.
`GET http://127.0.0.1:8000/api/state` shows `irrigation.reason_code` and `cooldown_until`.
Afterwards, stop that simulator and restart the default one
(`python3 simulator/sim.py --server http://127.0.0.1:8000`).

### B. Weather fail-open

```bash
# backend/.env (or env var): WEATHER_PROVIDER=openweathermap, OPENWEATHER_API_KEY=bogus
```

Restart the backend: the weather card shows **Weather data unavailable** with the fail-open
note, activity logs a warning *"Weather data unavailable — irrigating without rain delay
(fail-open)."*, and automatic watering still works. (With the default `WEATHER_PROVIDER=auto`
this forces a bad OpenWeatherMap key; alternatively disconnect the laptop from the internet
so the default keyless Open-Meteo request fails.)

### C. API contract in `/docs` or curl

```bash
curl -s http://127.0.0.1:8000/api/health
curl -s http://127.0.0.1:8000/api/state | python3 -m json.tool | head -n 40
curl -s -X POST http://127.0.0.1:8000/api/control \
  -H 'Content-Type: application/json' -d '{"mode":"manual"}'
curl -s -X PUT http://127.0.0.1:8000/api/crops/active \
  -H 'Content-Type: application/json' -d '{"crop_id":"tomatoes"}'
curl -s -X POST http://127.0.0.1:8000/api/demo/sim/dry_soil
# Device contract (as the ESP32/simulator sends it):
curl -s -X POST http://127.0.0.1:8000/api/device/telemetry \
  -H 'Content-Type: application/json' -H 'X-Device-Token: local-device-token' \
  -H 'X-Device-Source: simulator' \
  -d '{"soil_moisture":42,"temperature":27,"humidity":50,"tank_level":60,"rssi":-55}'
```

### D. Tests

```bash
cd backend && uv run pytest -q     # 93 passed
```

Mention coverage: pure decision engine (lockout hysteresis, rain delay, early rain stop,
max-runtime + cooldown), weather parsing/rule/cache/fail-open, full HTTP API contract, service
orchestration, SQLite persistence/downsampling.

## 4. Likely viva questions & answers

| Question | Short answer |
| --- | --- |
| Why not use Blynk/cloud? | Course/local-first requirement: no third-party cloud, data stays on the laptop, works on the lab LAN, and we control the full stack (device contract, decision engine, dashboard). Blynk would also put the control logic off-device with limited customisation for weather-aware decisions. |
| How does the rain delay work? | Every 3-hour forecast slice overlapping the next 6 h is checked. Rain is expected if `pop ≥ 50 %` or rain volume ≥ 0.5 mm. In auto mode, dry soil is not watered while rain is expected; if rain starts during a cycle the pump stops early. |
| What if the weather API is down or there's no key? | Fail-open: irrigation continues normally and a `weather_unavailable` warning is logged. No key is needed: `auto` uses keyless Open-Meteo, or OpenWeatherMap if `OPENWEATHER_API_KEY` is set (cached 15 min). Mock runs only when `WEATHER_PROVIDER=mock`. |
| Why 15 % and 20 % instead of a single threshold? | Hysteresis: the pump locks out below 15 % and only clears at ≥ 20 %, preventing relay chatter when the water sloshes or noise moves the reading around the limit. |
| What prevents dry running? | Backend: lockout below 15 % blocks auto and manual starts. Simulator/ESP32: local guard forces the relay off below 15 % even if the backend commands otherwise. |
| What if the pump never reaches the target? | Auto mode stops at `max_pump_seconds` (120 s), logs a critical `max_runtime` event for the dashboard, and waits `max_runtime_cooldown_seconds` (60 s) before retrying. The ESP32 has an independent 130 s backup latch. |
| What if the backend or Wi-Fi goes down? | Devices post only every 5 s; after 3 failed posts (≈ 15 s) the firmware/simulator turns the pump off locally. On the backend, 15 s without telemetry marks the device offline and shows it on the dashboard. |
| How does the ESP32 communicate? | `POST /api/device/telemetry` every 5 s (interval honoured from `poll_seconds`) with JSON sensors and `X-Device-Token` / `X-Device-Source: esp32`; the response's `pump_on` drives the relay GPIO26. Same contract as the simulator. |
| How is the dashboard real-time? | WebSocket `/ws` pushes the full state snapshot on every change; if the socket drops the hook polls `/api/state` every 4 s and reconnects with exponential backoff. Snapshots older than the displayed `server_time` are ignored. |
| Why WebSocket + full snapshots instead of partial diffs? | Simplicity and robustness: the state is small, every client converges to the authoritative snapshot, and reconnects/reloads need no replay logic. |
| How is history stored? | SQLite `telemetry` table, one row per tick, pruned after 7 days. History queries average into at most 600 buckets so the chart stays fast. |
| How are crop profiles dynamic? | Seeded rows in the `crops` table with moisture min/target and ideal temperature range. Switching the active crop persists, re-evaluates the engine immediately (same tick) and logs an event. |
| Why React/Vite + FastAPI? | FastAPI gives async I/O (weather HTTP, WebSocket fan-out), Pydantic validation and auto docs; React/TS gives a typed, componentised PWA that compiles into FastAPI's static directory, so one server on port 8000 serves everything. |
| How is the control logic tested without hardware? | The decision engine is a pure function (`evaluate`) tested with a fake clock for every branch; the HTTP API is tested with FastAPI's TestClient; the simulator lets us run the full HTTP/WebSocket loop end-to-end. |
| Limitations / future work? | Single device/zone, dashboard has no login (trusted LAN only), live weather needs internet access, possible multi-zone support and pump flow estimation. |

## 5. Backup plan if something misbehaves

| Problem | Fix |
| --- | --- |
| `start-demo.sh` says port 8000 is already serving | Another backend is running: stop it (`pkill -f "[u]vicorn app.main"`) or use `./scripts/start-demo.sh --port 8080`. |
| Phone can't open the LAN URL | Same Wi-Fi? Laptop firewall allow TCP 8000? Use the IP printed by the script (`ip -4 -o addr show scope global`). |
| Chrome offers only "Create shortcut", not "Install app" | You are on `http://<ip>:8000` (not a secure origin). Use `https://<ip>:8443` after installing the CA, and allow TCP 8443 in the firewall (`sudo ufw allow 8443/tcp`). A red certificate warning means the CA is not trusted on the phone yet. |
| Dashboard looks stale after a code change | Rebuild (`./scripts/start-demo.sh --rebuild`) and hard-refresh (Ctrl+Shift+R); the service worker is network-first so a reload while the backend is up gets fresh files. |
| Device source says `esp32` and Simulator panel is missing | A real device or a manual curl posted with a non-simulator source. Restart with a fresh DB, or post with `X-Device-Source: simulator`; the simulator overrides the source on its next tick. |
| Demo forecast switch missing | Weather is live (`auto` → Open-Meteo by default, or OpenWeatherMap with a key). Set `WEATHER_PROVIDER=mock` in `backend/.env` and restart the backend to show the offline demo toggle. |
| Need to reset mid-demo | Stop the script (Ctrl+C), `rm -f backend/data/irrigation.db`, run `./scripts/start-demo.sh` again. |
| No network for live forecast during viva | Set `WEATHER_PROVIDER=mock` in `backend/.env` and restart the backend, or unplug the internet and let the weather card show fail-open (watering continues). |
