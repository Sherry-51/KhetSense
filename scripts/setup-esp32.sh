#!/usr/bin/env bash
# Update Wi-Fi credentials and the backend address, then compile and flash the ESP32.
# Set SERVER_URL to use a specific backend, e.g. http://192.168.1.50:8000.
set -euo pipefail

# Paths / tools (override if needed)
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$ROOT/firmware/khetsense_esp32/config.h"
BUILD_DIR="${BUILD_DIR:-/tmp/opencode/esp32-build}"
FQBN="esp32:esp32:esp32"

if [[ -z "${SERIAL_PORT:-}" ]]; then
  shopt -s nullglob
  serial_ports=(/dev/ttyUSB[0-9]* /dev/ttyACM[0-9]*)
  shopt -u nullglob
  case "${#serial_ports[@]}" in
    0)
      echo "No USB serial port detected. Reconnect the ESP32 and check 'journalctl -k -n 30' for USB errors." >&2
      exit 1
      ;;
    1) SERIAL_PORT="${serial_ports[0]}" ;;
    *)
      printf 'Multiple USB serial ports detected. Set SERIAL_PORT to the ESP32 port:\n' >&2
      printf '  %s\n' "${serial_ports[@]}" >&2
      exit 1
      ;;
  esac
fi
if [[ ! -e "$SERIAL_PORT" ]]; then
  echo "Serial port $SERIAL_PORT not found — cannot upload." >&2
  exit 1
fi
if [[ ! -r "$SERIAL_PORT" || ! -w "$SERIAL_PORT" ]]; then
  echo "No read/write access to $SERIAL_PORT. On this system, use a shell with the uucp group active." >&2
  exit 1
fi

# Locate arduino-cli (env override, PATH, common locations), else auto-download.
if [[ -z "${ARDUINO_CLI:-}" ]]; then
  if command -v arduino-cli >/dev/null 2>&1; then
    ARDUINO_CLI="$(command -v arduino-cli)"
  elif [[ -x "/tmp/opencode/bin/arduino-cli" ]]; then
    ARDUINO_CLI="/tmp/opencode/bin/arduino-cli"
  elif [[ -x "$HOME/.local/bin/arduino-cli" ]]; then
    ARDUINO_CLI="$HOME/.local/bin/arduino-cli"
  fi
fi

if [[ -z "${ARDUINO_CLI:-}" || ! -x "$ARDUINO_CLI" ]]; then
  echo "arduino-cli not found — downloading it to /tmp/opencode/bin/…"
  case "$(uname -m)" in
    x86_64) arch="Linux_64bit" ;;
    aarch64|arm64) arch="Linux_ARM64" ;;
    armv7l) arch="Linux_ARMv7" ;;
    i386|i686) arch="Linux_32bit" ;;
    *) echo "Unsupported architecture: $(uname -m)" >&2; exit 1 ;;
  esac
  mkdir -p /tmp/opencode/bin
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/arduino-cli.tar.gz" "https://downloads.arduino.cc/arduino-cli/arduino-cli_latest_${arch}.tar.gz"
  tar -xzf "$tmp/arduino-cli.tar.gz" -C "$tmp" arduino-cli
  install -m 0755 "$tmp/arduino-cli" /tmp/opencode/bin/arduino-cli
  rm -rf "$tmp"
  ARDUINO_CLI="/tmp/opencode/bin/arduino-cli"
fi

if [[ -z "${SERVER_URL:-}" ]]; then
  lan_ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')" || lan_ip=""
  if [[ -z "$lan_ip" ]]; then
    lan_ip="$(ip -4 -o addr show scope global 2>/dev/null | awk '{sub(/\/.*/, "", $4); print $4; exit}')" || lan_ip=""
  fi
  if [[ -z "$lan_ip" ]]; then
    echo "Could not detect the laptop's LAN IP. Set SERVER_URL to the backend URL and rerun." >&2
    exit 1
  fi
  SERVER_URL="http://${lan_ip}:8000"
fi

# Create config.h from the example if missing (preserves existing custom values otherwise)
if [[ ! -f "$CONFIG" ]]; then
  echo "config.h not found — copying from config.h.example"
  cp "$ROOT/firmware/khetsense_esp32/config.h.example" "$CONFIG"
fi

# Ask for the new credentials
read -rp "Wi-Fi SSID: " WIFI_SSID
IFS= read -rsp "Wi-Fi password: " WIFI_PASSWORD
printf '\n'

# Update the three connection settings without replacing other configuration.
WIFI_SSID="$WIFI_SSID" WIFI_PASSWORD="$WIFI_PASSWORD" SERVER_URL="$SERVER_URL" \
  python3 - "$CONFIG" <<'PY'
import json
import os
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
config = path.read_text()
for name in ("WIFI_SSID", "WIFI_PASSWORD", "SERVER_URL"):
    pattern = rf'(^[ \t]*static const char \*{name}[ \t]*=[ \t]*)"(?:[^"\\]|\\.)*"'
    value = json.dumps(os.environ[name], ensure_ascii=False)
    config, count = re.subn(pattern, lambda match: match[1] + value, config, flags=re.MULTILINE)
    if count != 1:
        raise SystemExit(f"Expected one {name} setting in {path}")
path.write_text(config)
PY

echo "Updated $CONFIG (server: $SERVER_URL)"

# Compile
export ARDUINO_DIRECTORIES_DATA="$HOME/.arduino15"
export ARDUINO_DIRECTORIES_USER="$HOME/Arduino"
echo "Compiling firmware…"
"$ARDUINO_CLI" compile --fqbn "$FQBN" --build-path "$BUILD_DIR" "$ROOT/firmware/khetsense_esp32"

# Upload (requires the ESP32 USB connected)
if [[ ! -e "$SERIAL_PORT" ]]; then
  echo "Serial port $SERIAL_PORT not found — cannot upload." >&2
  exit 1
fi
echo "Uploading to $SERIAL_PORT…"
upload_log="$(mktemp)"
trap 'rm -f "$upload_log"' EXIT
if "$ARDUINO_CLI" upload -p "$SERIAL_PORT" --fqbn "$FQBN" --input-dir "$BUILD_DIR" 2>&1 | tee "$upload_log"; then
  echo "Done. The ESP32 will reconnect to the new Wi-Fi network."
else
  upload_status=$?
  if grep -qF '[Errno 5]' "$upload_log"; then
    echo "Serial I/O error on $SERIAL_PORT. Close any serial monitor, unplug and reconnect the ESP32, then retry. If it repeats, try another USB port or data cable." >&2
  fi
  exit "$upload_status"
fi
