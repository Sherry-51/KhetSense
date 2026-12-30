/*
 * KhetSense — Weather-Aware Smart Agriculture & Automated Irrigation System
 * ESP32 firmware (Arduino core)
 *
 * What it does, every ~5 seconds:
 *   1. Reads soil moisture (capacitive sensor on ADC1), air temperature + humidity (DHT22)
 *      and water tank level (HC-SR04 ultrasonic rangefinder).
 *   2. Enforces local safety failsafes BEFORE and AFTER talking to the backend:
 *        • dry-run lockout: tank < 15 % forces the pump OFF; clears at tank >= 20 %
 *        • max-runtime backup: pump running > 130 s is latched OFF until the backend
 *          releases it (the backend's own limit is MAX_PUMP_SECONDS, default 120 s)
 *        • backend unreachable for 3 consecutive tries → pump OFF
 *   3. POSTs the reading to the local backend:  POST {SERVER_URL}/api/device/telemetry
 *        headers: X-Device-Token: <DEVICE_TOKEN>, X-Device-Source: esp32
 *   4. Applies the relay command in the JSON response ({pump_on, mode, reason_code,
 *      poll_seconds, …}). All weather awareness, rain delay, crop profiles and scheduling
 *      live on the backend — the ESP32 only senses, reports and obeys the relay safely.
 *
 * Libraries (Arduino IDE → Library Manager):
 *   • "DHT sensor library" by Adafruit  (pulls in "Adafruit Unified Sensor")
 *   • "ArduinoJson" v7.x by Benoit Blanchon
 * Board: "ESP32 Dev Module" (Espressif ESP32 Arduino core 2.x / 3.x APIs).
 *
 * Setup: copy config.h.example → config.h and fill in Wi-Fi, SERVER_URL, token and
 * calibration values. See firmware/README.md for wiring, calibration and testing.
 */

#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <DHT.h>

#include <algorithm>
#include <cmath>

#include "config.h"

// ── Globals ──────────────────────────────────────────────────────────────────
namespace {

DHT dht(PIN_DHT, DHT22);

// Outputs / actuators
bool pumpRunning = false;
uint32_t pumpStartedAtMs = 0;
bool runtimeTripped = false; // local max-runtime backup latched until backend sends OFF
bool localLockout = false;   // local dry-run lockout (hysteresis 15 % / 20 %)

// Network / loop state
uint8_t consecutiveFailures = 0;
uint32_t pollIntervalMs = DEFAULT_POLL_SECONDS * 1000UL;
uint32_t lastPollMs = 0;
bool firstPoll = true;

// Sensors
bool haveSoilReading = false;
float soilFiltered = 0.0f;
bool haveTankReading = false;
float lastTankLevel = 0.0f; // cautious default: 0 % until a valid ping arrives
float lastTankDistanceCm = -1.0f; // raw median distance of the last valid ping (for calibration)
float lastGoodTemperature = 25.0f;
float lastGoodHumidity = 50.0f;

// ── Small helpers ────────────────────────────────────────────────────────────
float clampf(float value, float low, float high) {
  if (value < low) return low;
  if (value > high) return high;
  return value;
}

float round2(float value) { return roundf(value * 100.0f) / 100.0f; }

void writeRelay(bool on) {
  if (RELAY_OPEN_DRAIN) {
    // 5 V active-low optocoupler relay modules (CW-020): a 3.3 V push-pull HIGH still
    // sinks enough current through the optocoupler LED to keep the relay energised.
    // Release the pin (high-Z) for OFF; sink current (LOW) for ON.
    if (on) {
      pinMode(PIN_RELAY, OUTPUT);
      digitalWrite(PIN_RELAY, LOW);
    } else {
      pinMode(PIN_RELAY, INPUT);
    }
    return;
  }
  digitalWrite(PIN_RELAY, on ? RELAY_ON_LEVEL : RELAY_OFF_LEVEL);
}

void stopPump(const char *reason) {
  writeRelay(false); // always refresh the pin, even if we already thought it was off
  if (pumpRunning) {
    pumpRunning = false;
    Serial.printf("[pump] OFF (%s)\n", reason);
  }
  pumpStartedAtMs = 0;
}

// ── Local failsafe: max-runtime backup ───────────────────────────────────────
void checkRuntimeBackup() {
  if (runtimeTripped || !pumpRunning) return;
  if ((uint32_t)(millis() - pumpStartedAtMs) >= LOCAL_MAX_PUMP_MS) {
    runtimeTripped = true;
    stopPump("local max-runtime backup");
    Serial.println("[failsafe] local runtime limit reached — pump latched OFF until backend releases");
  }
}

void applyCommand(bool wantOn, const char *reasonCode) {
  if (!wantOn) {
    runtimeTripped = false; // backend acknowledged OFF → release the runtime latch
    stopPump(reasonCode);
    return;
  }
  if (localLockout) {
    stopPump("local dry-run lockout");
    return;
  }
  if (runtimeTripped) {
    stopPump("local max-runtime backup");
    return;
  }
  if (!pumpRunning) {
    pumpRunning = true;
    pumpStartedAtMs = millis();
    writeRelay(true);
    Serial.printf("[pump] ON (%s)\n", reasonCode);
  }
}

void updateTankLockout(float level) {
  if (!localLockout && level < TANK_LOCKOUT_PERCENT) {
    localLockout = true;
    Serial.printf("[failsafe] dry-run lockout ON (tank %.1f%% < %.0f%%)\n", level, TANK_LOCKOUT_PERCENT);
    stopPump("local dry-run lockout");
  } else if (localLockout && level >= TANK_CLEAR_PERCENT) {
    localLockout = false;
    Serial.printf("[failsafe] dry-run lockout cleared (tank %.1f%% >= %.0f%%)\n", level, TANK_CLEAR_PERCENT);
  }
}

// ── Sensors ──────────────────────────────────────────────────────────────────
// Capacitive soil sensor → median of 9 samples → EMA smoothing → 0–100 %.
float readSoilMoisture() {
  float samples[SOIL_SAMPLE_COUNT];
  for (uint8_t i = 0; i < SOIL_SAMPLE_COUNT; i++) {
    samples[i] = (float)analogRead(PIN_SOIL_ADC);
    delay(5);
  }
  std::sort(samples, samples + SOIL_SAMPLE_COUNT);
  const float median = samples[SOIL_SAMPLE_COUNT / 2];

  const float span = SOIL_ADC_DRY - SOIL_ADC_WET;
  float percent = (SOIL_ADC_DRY - median) / span * 100.0f;
  percent = clampf(percent, 0.0f, 100.0f);

  if (!haveSoilReading) {
    soilFiltered = percent;
    haveSoilReading = true;
  } else {
    soilFiltered = soilFiltered * (1.0f - SOIL_EMA_ALPHA) + percent * SOIL_EMA_ALPHA;
  }
  return soilFiltered;
}

// DHT22 — on a failed read reuse the last good value so the backend keeps working.
void readClimate(float &temperature, float &humidity) {
  const float t = dht.readTemperature();
  const float h = dht.readHumidity();

  if (!isnan(t) && t >= -40.0f && t <= 85.0f) {
    lastGoodTemperature = t;
  } else {
    Serial.println("[dht] temperature read failed — reusing last good value");
  }
  if (!isnan(h) && h >= 0.0f && h <= 100.0f) {
    lastGoodHumidity = h;
  } else {
    Serial.println("[dht] humidity read failed — reusing last good value");
  }
  temperature = lastGoodTemperature;
  humidity = lastGoodHumidity;
}

float pingOnceCm() {
  digitalWrite(PIN_ULTRASONIC_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_ULTRASONIC_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_ULTRASONIC_TRIG, LOW);

  const unsigned long echoUs = pulseIn(PIN_ULTRASONIC_ECHO, HIGH, ULTRASONIC_TIMEOUT_US);
  if (echoUs == 0) return -1.0f; // timeout / no echo
  return (float)echoUs * 0.0343f / 2.0f; // 343 m/s at 20 °C → cm/µs ÷ 2
}

// HC-SR04 → median of up to 3 valid pings → 0–100 % (sensor mounted at tank top).
bool readTankLevel(float &levelOut) {
  float valid[TANK_SAMPLE_COUNT];
  int count = 0;
  for (uint8_t i = 0; i < TANK_SAMPLE_COUNT; i++) {
    const float distance = pingOnceCm();
    if (distance >= TANK_MIN_DISTANCE_CM && distance <= TANK_MAX_DISTANCE_CM) {
      valid[count++] = distance;
    }
    delay(65); // HC-SR04 needs > 60 ms between pings to avoid lingering echoes
  }
  if (count == 0) return false;

  std::sort(valid, valid + count);
  const float distance = valid[count / 2];
  lastTankDistanceCm = distance;
  const float span = TANK_EMPTY_DISTANCE_CM - TANK_FULL_DISTANCE_CM;
  const float level = (TANK_EMPTY_DISTANCE_CM - distance) / span * 100.0f;
  levelOut = clampf(level, 0.0f, 100.0f);
  return true;
}

// ── Network ──────────────────────────────────────────────────────────────────
bool ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return true;

  Serial.printf("[wifi] connecting to \"%s\"…\n", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  const uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && (uint32_t)(millis() - start) < WIFI_CONNECT_TIMEOUT_MS) {
    delay(150);
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("[wifi] connected — IP %s, RSSI %d dBm\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
    return true;
  }
  Serial.println("[wifi] not connected yet — will retry next cycle");
  return false;
}

bool postTelemetry(float soil, float temperature, float humidity, float tankLevel,
                   bool &pumpCommandOut, String &reasonOut, uint32_t &pollMsOut) {
  JsonDocument body;
  body["soil_moisture"] = round2(soil);
  body["temperature"] = round2(temperature);
  body["humidity"] = round2(humidity);
  body["tank_level"] = round2(tankLevel);
  if (WiFi.status() == WL_CONNECTED) body["rssi"] = WiFi.RSSI();

  String payload;
  serializeJson(body, payload);

  WiFiClient client;
  HTTPClient http;
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);

  const String url = String(SERVER_URL) + "/api/device/telemetry";
  if (!http.begin(client, url)) {
    Serial.println("[http] could not initialise HTTP client");
    return false;
  }
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Token", DEVICE_TOKEN);
  http.addHeader("X-Device-Source", DEVICE_SOURCE);

  const int status = http.POST(payload);
  if (status != HTTP_CODE_OK) {
    const String detail = status > 0 ? http.getString() : String("connection failed");
    Serial.printf("[http] telemetry failed: HTTP %d %s\n", status, detail.substring(0, 180).c_str());
    http.end();
    return false;
  }

  JsonDocument response;
  const DeserializationError err = deserializeJson(response, http.getString());
  http.end();
  if (err) {
    Serial.printf("[http] invalid JSON from backend: %s\n", err.c_str());
    return false;
  }

  pumpCommandOut = response["pump_on"] | false;
  const char *reason = response["reason_code"] | "unknown";
  reasonOut = reason;

  int pollSeconds = response["poll_seconds"] | (int)DEFAULT_POLL_SECONDS;
  if (pollSeconds < 1) pollSeconds = 1;
  if (pollSeconds > 60) pollSeconds = 60;
  pollMsOut = (uint32_t)pollSeconds * 1000UL;
  return true;
}

void handleFailure() {
  if (consecutiveFailures < 255) consecutiveFailures++;
  Serial.printf("[net] backend unreachable — failure %u/%u\n", (unsigned)consecutiveFailures, (unsigned)MAX_FAILURES_BEFORE_STOP);
  if (consecutiveFailures >= MAX_FAILURES_BEFORE_STOP) {
    runtimeTripped = false;
    stopPump("backend unreachable — local failsafe");
  }
}

} // namespace

// ── Arduino entry points ─────────────────────────────────────────────────────
void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.println("KhetSense ESP32 firmware");
  Serial.printf("Server: %s  Source: %s\n", SERVER_URL, DEVICE_SOURCE);

  // Relay OFF first — with open-drain drive, OFF is high-Z (no LOW glitch during boot).
  writeRelay(false);

  // Ultrasonic pins
  pinMode(PIN_ULTRASONIC_TRIG, OUTPUT);
  digitalWrite(PIN_ULTRASONIC_TRIG, LOW);
  pinMode(PIN_ULTRASONIC_ECHO, INPUT);

  // Soil sensor ADC (GPIO34 is input-only, ADC1)
  analogReadResolution(12);
  analogSetPinAttenuation(PIN_SOIL_ADC, ADC_11db);

  dht.begin();

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.persistent(false);
  ensureWifi();

  lastPollMs = millis();
  firstPoll = true;
  Serial.println("[boot] ready — first telemetry reading now");
}

void loop() {
  // Wait for the next poll window, but keep the runtime backup alive continuously.
  if (!firstPoll) {
    while ((uint32_t)(millis() - lastPollMs) < pollIntervalMs) {
      checkRuntimeBackup();
      delay(25);
    }
  }
  firstPoll = false;
  lastPollMs = millis();

  // 1) Read sensors
  const float soil = readSoilMoisture();

  float temperature = lastGoodTemperature;
  float humidity = lastGoodHumidity;
  readClimate(temperature, humidity);

  float tankMeasured = 0.0f;
  float tankLevel = 0.0f;
  if (readTankLevel(tankMeasured)) {
    lastTankLevel = tankMeasured;
    haveTankReading = true;
    tankLevel = tankMeasured;
  } else {
    tankLevel = haveTankReading ? lastTankLevel : 0.0f;
    lastTankDistanceCm = -1.0f;
    Serial.println("[tank] ultrasonic read failed — reusing last known level");
  }
  updateTankLockout(tankLevel); // local dry-run latch updates immediately

  // 2) Local runtime backup before contacting the backend
  checkRuntimeBackup();

  // 3) Exchange telemetry ↔ relay command with the backend
  if (!ensureWifi()) {
    handleFailure();
    return;
  }

  bool pumpCommand = false;
  String reason = "unknown";
  uint32_t nextPollMs = pollIntervalMs;
  if (!postTelemetry(soil, temperature, humidity, tankLevel, pumpCommand, reason, nextPollMs)) {
    handleFailure();
    return;
  }

  consecutiveFailures = 0;
  pollIntervalMs = nextPollMs;

  // 4) Apply the backend's decision through the local failsafes
  applyCommand(pumpCommand, reason.c_str());

  if (lastTankDistanceCm >= 0.0f) {
    Serial.printf("[telemetry] soil %.1f%%  tank %.1f%% (%.1f cm)  temp %.1f°C  rh %.1f%%  → pump %s (%s)%s\n",
                  soil, tankLevel, lastTankDistanceCm, temperature, humidity,
                  pumpRunning ? "ON" : "OFF", reason.c_str(),
                  localLockout ? "  [local lockout]" : "");
  } else {
    Serial.printf("[telemetry] soil %.1f%%  tank %.1f%% (-- cm)  temp %.1f°C  rh %.1f%%  → pump %s (%s)%s\n",
                  soil, tankLevel, temperature, humidity, pumpRunning ? "ON" : "OFF", reason.c_str(),
                  localLockout ? "  [local lockout]" : "");
  }
}
