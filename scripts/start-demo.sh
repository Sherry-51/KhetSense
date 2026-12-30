#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# KhetSense one-command local demo
#
#   ./scripts/start-demo.sh              # backend + simulator, LAN-visible
#   ./scripts/start-demo.sh --rebuild    # force a fresh dashboard build
#   ./scripts/start-demo.sh --no-sim     # backend only (e.g. real ESP32)
#   ./scripts/start-demo.sh --port 8080  # different port (also: PORT=8080)
#   ./scripts/start-demo.sh --no-https   # skip the HTTPS proxy (see below)
#
# First run syncs Python dependencies (uv), builds the dashboard (npm) if
# backend/app/static/index.html is missing, then starts uvicorn on 0.0.0.0 and
# the device simulator. Press Ctrl+C to stop everything cleanly.
#
# HTTPS proxy: browsers only allow full PWA installation ("Install app" +
# offline service worker) on secure origins. On a LAN IP plain HTTP is not a
# secure origin, so the script also starts a TLS proxy (socat) on HTTPS_PORT
# (default 8443) backed by a local KhetSense CA. Install the CA on the phone
# once (http://<lan-ip>:8000/khetsense-ca.crt), then open https://<lan-ip>:8443/.
# ESP32/simulator keep using plain HTTP on PORT.
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$ROOT/backend"
DASHBOARD_DIR="$ROOT/dashboard"
PORT="${PORT:-8000}"
HOST="${HOST:-0.0.0.0}"
SIM_INTERVAL="${SIM_INTERVAL:-2}"
HTTPS_MODE="${HTTPS:-1}"
HTTPS_PORT="${HTTPS_PORT:-8443}"
RUN_SIM=1
REBUILD=0
LOG_DIR="${TMPDIR:-/tmp}/khetsense-demo"

usage() {
  cat <<'EOF'
Usage: ./scripts/start-demo.sh [options]

Options:
  --rebuild      Force a fresh dashboard build (npm run build)
  --no-sim       Do not start the simulator (use with a real ESP32)
  --sim         Force the simulator on (overrides SIMULATION_ENABLED=false in backend/.env)
  --no-https     Do not start the local HTTPS proxy (PWA install needs it)
  --port <port>  Backend port (default: 8000, or $PORT)
  -h, --help     Show this help

Environment:
  HOST           Bind address (default: 0.0.0.0 so phones/ESP32 can connect)
  SIMULATION_ENABLED in backend/.env controls the default (false = actual server only).
  SIM_INTERVAL   Simulator telemetry interval in seconds (default: 2)
  HTTPS=0        Same as --no-https
  HTTPS_PORT     TLS proxy port for the installable PWA (default: 8443)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --rebuild) REBUILD=1 ;;
    --no-sim) RUN_SIM=0 ;;
    --sim) RUN_SIM=1 ;;
    --no-https) HTTPS_MODE=0 ;;
    --port)
      PORT="${2:?--port needs a value}"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

# Default the simulator off when backend/.env sets SIMULATION_ENABLED=false
# (the "actual" server configuration). --sim can force it on.
if [[ "$RUN_SIM" -eq 1 && -f "$BACKEND_DIR/.env" ]]; then
  if grep -q '^SIMULATION_ENABLED=false' "$BACKEND_DIR/.env"; then
    RUN_SIM=0
  fi
fi

# ── Pre-flight ───────────────────────────────────────────────────────────────
for tool in uv python3; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "✗ '$tool' is required but was not found on PATH." >&2
    exit 1
  fi
done

HEALTH_URL="http://127.0.0.1:${PORT}/api/health"
if python3 -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=1).read()' "$HEALTH_URL" >/dev/null 2>&1; then
  echo "✗ Something is already serving ${HEALTH_URL}."
  echo "  Stop it first, or choose another port with --port <port>."
  exit 1
fi

mkdir -p "$LOG_DIR"

echo "→ Syncing backend dependencies…"
(cd "$BACKEND_DIR" && uv sync --quiet)

if [[ "$REBUILD" -eq 1 || ! -f "$BACKEND_DIR/app/static/index.html" ]]; then
  if ! command -v npm >/dev/null 2>&1; then
    echo "✗ 'npm' is required to build the dashboard, and backend/app/static/index.html is missing." >&2
    exit 1
  fi
  echo "→ Building dashboard…"
  (
    cd "$DASHBOARD_DIR"
    if [[ ! -d node_modules ]]; then
      npm ci --no-audit --no-fund
    fi
    npm run build
  )
fi

# ── LAN IP (for the phone URLs and the HTTPS certificate) ────────────────────
lan_ip="$(hostname -I 2>/dev/null | awk '{print $1}')" || lan_ip=""
if [[ -z "$lan_ip" ]]; then
  # GNU hostname -I is not available everywhere (e.g. some minimal distros); ask the
  # kernel for the source address of the default route, then fall back to interface list.
  lan_ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')" || lan_ip=""
fi
if [[ -z "$lan_ip" ]]; then
  lan_ip="$(ip -4 -o addr show scope global 2>/dev/null | awk '{sub(/\/.*/,"",$4); print $4; exit}')" || lan_ip=""
fi
if [[ -z "$lan_ip" ]]; then
  lan_ip="$(ipconfig getifaddr en0 2>/dev/null || true)"
fi

# ── Process management ───────────────────────────────────────────────────────
BACKEND_PID=""
SIM_PID=""
HTTPS_PID=""
TLS_DIR="$BACKEND_DIR/data/tls"

cleanup() {
  trap - EXIT INT TERM
  echo
  echo "→ Stopping KhetSense…"
  if [[ -n "$SIM_PID" ]] && kill -0 "$SIM_PID" 2>/dev/null; then
    kill "$SIM_PID" 2>/dev/null || true
  fi
  if [[ -n "$HTTPS_PID" ]] && kill -0 "$HTTPS_PID" 2>/dev/null; then
    kill "$HTTPS_PID" 2>/dev/null || true
  fi
  if [[ -n "$BACKEND_PID" ]] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill "$BACKEND_PID" 2>/dev/null || true
  fi
  [[ -n "$SIM_PID" ]] && wait "$SIM_PID" 2>/dev/null || true
  [[ -n "$HTTPS_PID" ]] && wait "$HTTPS_PID" 2>/dev/null || true
  [[ -n "$BACKEND_PID" ]] && wait "$BACKEND_PID" 2>/dev/null || true
  echo "Done."
}
trap cleanup EXIT INT TERM

# ── HTTPS proxy helpers ──────────────────────────────────────────────────────
# Browsers require a secure context (HTTPS) for service workers and full PWA
# installation. A local CA signs a certificate for this machine's LAN IP; the
# proxy just wraps TCP, so REST and WebSocket pass through unchanged.
ensure_tls_certs() {
  local ip="$1" san_file="$TLS_DIR/san.cnf" need_server=0
  mkdir -p "$TLS_DIR"
  chmod 700 "$TLS_DIR"

  if [[ ! -s "$TLS_DIR/ca.crt" || ! -s "$TLS_DIR/ca.key" ]]; then
    echo "→ Creating local HTTPS certificate authority (one-time)…"
    openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650 \
      -keyout "$TLS_DIR/ca.key" -out "$TLS_DIR/ca.crt" \
      -subj "/CN=KhetSense Local CA/O=KhetSense" \
      -addext "basicConstraints=critical,CA:TRUE" \
      -addext "keyUsage=critical,keyCertSign,cRLSign" >/dev/null 2>&1
    chmod 600 "$TLS_DIR/ca.key"
  fi

  if [[ -s "$TLS_DIR/server.crt" && -s "$TLS_DIR/server.key" ]]; then
    if ! openssl x509 -in "$TLS_DIR/server.crt" -noout -ext subjectAltName 2>/dev/null | grep -q "IP Address:${ip}"; then
      need_server=1
    fi
  else
    need_server=1
  fi

  if [[ "$need_server" -eq 1 ]]; then
    {
      echo "[req]"
      echo "distinguished_name = dn"
      echo "prompt = no"
      echo "[dn]"
      echo "CN = khetsense.local"
      echo "O = KhetSense"
      echo "[v3]"
      echo "basicConstraints = CA:FALSE"
      echo "keyUsage = critical, digitalSignature, keyEncipherment"
      echo "extendedKeyUsage = serverAuth"
      echo "subjectAltName = @alt"
      echo "[alt]"
      echo "DNS.1 = localhost"
      echo "DNS.2 = khetsense.local"
      echo "IP.1 = 127.0.0.1"
      if [[ -n "$ip" ]]; then
        echo "IP.2 = ${ip}"
      fi
    } >"$san_file"
    openssl req -newkey rsa:2048 -nodes -sha256 \
      -keyout "$TLS_DIR/server.key" -out "$TLS_DIR/server.csr" \
      -config "$san_file" >/dev/null 2>&1
    openssl x509 -req -in "$TLS_DIR/server.csr" -sha256 -days 825 \
      -CA "$TLS_DIR/ca.crt" -CAkey "$TLS_DIR/ca.key" -CAcreateserial \
      -out "$TLS_DIR/server.crt" \
      -extfile "$san_file" -extensions v3 >/dev/null 2>&1
    rm -f "$TLS_DIR/server.csr"
    chmod 600 "$TLS_DIR/server.key"
  fi
}

start_https_proxy() {
  HTTPS_READY=0
  if [[ "$HTTPS_MODE" != "1" ]]; then
    return
  fi
  if ! command -v openssl >/dev/null 2>&1 || ! command -v socat >/dev/null 2>&1; then
    echo "→ HTTPS proxy skipped (requires 'openssl' and 'socat')."
    return
  fi
  if ! ensure_tls_certs "$lan_ip"; then
    echo "→ HTTPS proxy skipped (certificate setup failed)."
    return
  fi
  # Let the phone download the public CA certificate from the plain HTTP server.
  cp "$TLS_DIR/ca.crt" "$BACKEND_DIR/app/static/khetsense-ca.crt" 2>/dev/null || true
  socat "OPENSSL-LISTEN:${HTTPS_PORT},reuseaddr,fork,cert=${TLS_DIR}/server.crt,key=${TLS_DIR}/server.key,verify=0" \
    "TCP:127.0.0.1:${PORT}" >"$LOG_DIR/https.log" 2>&1 &
  HTTPS_PID=$!
  for _ in $(seq 1 25); do
    if ! kill -0 "$HTTPS_PID" 2>/dev/null; then
      break
    fi
    if python3 - "$HTTPS_PORT" <<'PY' >/dev/null 2>&1
import ssl, sys, urllib.request
ctx = ssl._create_unverified_context()
urllib.request.urlopen(f"https://127.0.0.1:{sys.argv[1]}/api/health", context=ctx, timeout=1).read()
PY
    then
      HTTPS_READY=1
      break
    fi
    sleep 0.2
  done
  if [[ "$HTTPS_READY" -ne 1 ]]; then
    echo "→ HTTPS proxy failed on port ${HTTPS_PORT} (see ${LOG_DIR}/https.log)."
    if kill -0 "$HTTPS_PID" 2>/dev/null; then
      kill "$HTTPS_PID" 2>/dev/null || true
    fi
    HTTPS_PID=""
  fi
}

# ── Backend ──────────────────────────────────────────────────────────────────
echo "→ Starting backend on ${HOST}:${PORT} (log: ${LOG_DIR}/backend.log)…"
(
  cd "$BACKEND_DIR"
  exec .venv/bin/python -m uvicorn app.main:app --host "$HOST" --port "$PORT"
) >"$LOG_DIR/backend.log" 2>&1 &
BACKEND_PID=$!

ready=0
for _ in $(seq 1 80); do
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    break
  fi
  if python3 -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=1).read()' "$HEALTH_URL" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 0.25
done

if [[ "$ready" -ne 1 ]]; then
  echo "✗ Backend failed to start. Last lines of ${LOG_DIR}/backend.log:" >&2
  tail -n 25 "$LOG_DIR/backend.log" >&2 || true
  exit 1
fi

# ── HTTPS proxy (installable PWA) ────────────────────────────────────────────
start_https_proxy

# ── Simulator ────────────────────────────────────────────────────────────────
if [[ "$RUN_SIM" -eq 1 ]]; then
  python3 "$ROOT/simulator/sim.py" --server "http://127.0.0.1:${PORT}" --interval "$SIM_INTERVAL" &
  SIM_PID=$!
fi

# ── Banner ───────────────────────────────────────────────────────────────────
echo
echo "🌱 KhetSense demo is running"
echo
echo "   Dashboard : http://localhost:${PORT}/"
if [[ -n "$lan_ip" && "$HOST" != "127.0.0.1" && "$HOST" != "localhost" ]]; then
  echo "   On phone  : http://${lan_ip}:${PORT}/   (same Wi-Fi as this laptop)"
  if [[ "$HTTPS_READY" -eq 1 ]]; then
    echo "   Install app: https://${lan_ip}:${HTTPS_PORT}/   (full PWA install, needs the CA below)"
    echo "   CA cert   : http://${lan_ip}:${PORT}/khetsense-ca.crt   (trust it once on the phone)"
  fi
elif [[ "$HTTPS_READY" -eq 1 ]]; then
  echo "   Install app: https://localhost:${HTTPS_PORT}/   (full PWA install)"
fi
echo "   API docs  : http://localhost:${PORT}/docs"
echo "   Health    : ${HEALTH_URL}"
echo "   Backend   : ${LOG_DIR}/backend.log"
if [[ "$RUN_SIM" -eq 1 ]]; then
  echo "   Simulator : running every ${SIM_INTERVAL}s (set SIM_INTERVAL to change)"
else
  echo "   Simulator : disabled (SIMULATION_ENABLED=false in backend/.env) — waiting for a real device"
fi
echo
echo "   Press Ctrl+C to stop."
echo

# Stay attached to the backend. If the simulator exits on its own, the backend keeps
# serving the dashboard (device shows "offline") and a simulator can be restarted in
# another terminal; Ctrl+C (INT/TERM) runs the cleanup trap and stops both processes.
wait "$BACKEND_PID" || true
