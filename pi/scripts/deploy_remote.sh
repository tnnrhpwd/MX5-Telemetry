#!/usr/bin/env bash
# MX5 Telemetry remote deploy.
#
# Runs on the Raspberry Pi as one transaction instead of four separate SSH calls:
#   1. git pull once
#   2. install the current systemd units and CAN setup script
#   3. build changed firmware BEFORE stopping the display service
#   4. stop the display once, flash the ESP32 and/or Nano, then restart all services
#   5. verify display, Bluetooth agent, adapter class/name, SDP and BLE advertising
#
# Called by scripts/push-hardware.ps1 (copied to /tmp first so it works even when
# the checkout on the Pi has not received the new script yet). Every setting is an
# environment variable so the caller can describe exactly what to do:
#
#   MX5_FLASH_ESP32=1      compile and flash display firmware over USB
#   MX5_FLASH_ARDUINO=1    compile and flash the Nano wired to the Pi
#   MX5_ESP32_PORT         default /dev/ttyACM0
#   MX5_ARDUINO_PORT       default /dev/ttyUSB0
#   MX5_PULL=1             git pull --ff-only first (default 1)
#   MX5_INSTALL_DEPS=0     pip install pi/ui/requirements.txt (default 0)
#   MX5_HEALTH_WAIT=40     seconds to wait for health readiness (default 40)
#   MX5_EXPECT_SHA         commit PC planned to deploy; Pi fails if HEAD differs
#   MX5_EXPECT_BRANCH      branch PC is deploying; Pi fails if on another branch
#   MX5_REPO               default $HOME/MX5-Telemetry
set -uo pipefail

REPO="${MX5_REPO:-$HOME/MX5-Telemetry}"
FLASH_ESP32="${MX5_FLASH_ESP32:-0}"
FLASH_ARDUINO="${MX5_FLASH_ARDUINO:-0}"
ESP32_PORT="${MX5_ESP32_PORT:-/dev/ttyACM0}"
ARDUINO_PORT="${MX5_ARDUINO_PORT:-/dev/ttyUSB0}"
PULL="${MX5_PULL:-1}"
INSTALL_DEPS="${MX5_INSTALL_DEPS:-0}"
HEALTH_WAIT="${MX5_HEALTH_WAIT:-40}"
EXPECT_SHA="${MX5_EXPECT_SHA:-}"
EXPECT_BRANCH="${MX5_EXPECT_BRANCH:-}"
case "$HEALTH_WAIT" in ''|*[!0-9]*) HEALTH_WAIT=40 ;; esac

log()  { printf '[deploy] %s\n' "$*"; }
fail() { printf '[deploy] FAIL %s\n' "$*" >&2; }

SELF="$(readlink -f "$0" 2>/dev/null || printf '%s' "$0")"
DELETE_SELF=0
case "$SELF" in
    /tmp/mx5-deploy-remote-*.sh) DELETE_SELF=1 ;;
esac
early_cleanup() {
    local rc=$?
    if [ "$DELETE_SELF" = "1" ]; then
        rm -f -- "$SELF" 2>/dev/null || true
    fi
    exit "$rc"
}
trap early_cleanup EXIT

# Never let two deploys pull, stop the display and flash the same Pi at once.
if command -v flock >/dev/null 2>&1; then
    exec 9>/tmp/mx5-deploy.lock
    if ! flock -n 9; then
        fail "another deployment is already running on this Pi (/tmp/mx5-deploy.lock)"
        exit 1
    fi
else
    log "WARN flock not found; continuing without the remote deploy lock"
fi

cd "$REPO" || { fail "repo not found: $REPO"; exit 1; }

if [ "$PULL" = "1" ] || [ -n "$EXPECT_SHA" ]; then
    command -v git >/dev/null 2>&1 || { fail "git not found on the Pi"; exit 1; }
fi

if [ -n "$EXPECT_BRANCH" ]; then
    CURRENT_BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    if [ "$CURRENT_BRANCH" != "$EXPECT_BRANCH" ]; then
        fail "Pi checkout is on '$CURRENT_BRANCH' but this deploy is for '$EXPECT_BRANCH'. Check out the right branch on the Pi first."
        exit 1
    fi
fi

if [ "$PULL" = "1" ]; then
    DIRTY="$(git status --porcelain --untracked-files=no 2>/dev/null || true)"
    if [ -n "$DIRTY" ]; then
        fail "Pi checkout has uncommitted changes to tracked files; commit or restore them before deploying:"
        printf '%s\n' "$DIRTY" | head -10 >&2
        exit 1
    fi
    log "git pull --ff-only"
    GIT_TERMINAL_PROMPT=0 git pull --ff-only || { fail "git pull failed on the Pi"; exit 1; }
fi

if [ -n "$EXPECT_SHA" ] && [ "$EXPECT_SHA" != "HEAD" ]; then
    ACTUAL_SHA="$(git rev-parse HEAD 2>/dev/null || true)"
    if [ "$ACTUAL_SHA" != "$EXPECT_SHA" ]; then
        fail "Pi checkout is at ${ACTUAL_SHA:-unknown}, expected $EXPECT_SHA. Push/fetch the planned commit first."
        exit 1
    fi
    log "Pi checkout matches planned commit ${ACTUAL_SHA:0:7}"
fi

if [ -x "$HOME/.local/bin/pio" ]; then
    PIO="$HOME/.local/bin/pio"
elif command -v pio >/dev/null 2>&1; then
    PIO="$(command -v pio)"
elif command -v platformio >/dev/null 2>&1; then
    PIO="$(command -v platformio)"
else
    PIO=""
fi

# Check everything that can fail before stopping the display or touching units,
# so a missing tool or wrong serial port never leaves the car halfway deployed.
if [ "$FLASH_ESP32" = "1" ] || [ "$FLASH_ARDUINO" = "1" ]; then
    [ -n "$PIO" ] || { fail "PlatformIO (pio) not found on the Pi"; exit 1; }
fi
if [ "$FLASH_ESP32" = "1" ] && [ ! -e "$ESP32_PORT" ]; then
    fail "ESP32 port $ESP32_PORT not found. Present serial devices: $(ls /dev/ttyACM* /dev/ttyUSB* 2>/dev/null | tr '\n' ' ')"
    exit 1
fi
if [ "$FLASH_ARDUINO" = "1" ] && [ ! -e "$ARDUINO_PORT" ]; then
    fail "Arduino port $ARDUINO_PORT not found. Present serial devices: $(ls /dev/ttyACM* /dev/ttyUSB* 2>/dev/null | tr '\n' ' ')"
    exit 1
fi
if [ "$FLASH_ESP32" = "1" ] && [ "$FLASH_ARDUINO" = "1" ] && [ "$ESP32_PORT" = "$ARDUINO_PORT" ]; then
    fail "ESP32 and Arduino are both configured for $ESP32_PORT; pass -Esp32Port or -RemoteArduinoPort to separate them."
    exit 1
fi

command -v systemctl >/dev/null 2>&1 || { fail "systemctl not found on the Pi"; exit 1; }
command -v sudo >/dev/null 2>&1 || { fail "sudo not found on the Pi"; exit 1; }
sudo -n true 2>/dev/null || { fail "passwordless sudo is required on the Pi for deployment (sudo -n true failed)"; exit 1; }

# Install the service definitions every deploy so a unit-file change reaches the
# running car without a hand copy. daemon-reload is cheap.
for unit in mx5-display.service mx5-bt-agent.service mx5-can.service; do
    if [ -f "$REPO/pi/$unit" ]; then
        sudo install -m 644 "$REPO/pi/$unit" "/etc/systemd/system/$unit" || {
            fail "could not install $unit"; exit 1; }
    fi
done
if [ -f "$REPO/pi/mx5-can-setup.sh" ]; then
    sudo install -m 755 "$REPO/pi/mx5-can-setup.sh" /usr/local/bin/mx5-can-setup.sh || {
        fail "could not install mx5-can-setup.sh"; exit 1; }
fi
sudo systemctl daemon-reload || { fail "systemctl daemon-reload failed"; exit 1; }
sudo systemctl enable mx5-display.service mx5-bt-agent.service mx5-can.service >/dev/null 2>&1 || {
    fail "could not enable mx5-display/mx5-bt-agent/mx5-can services"; exit 1; }

if [ "$INSTALL_DEPS" = "1" ]; then
    log "Installing Pi Python requirements"
    if ! python3 -m pip install -r "$REPO/pi/ui/requirements.txt"; then
        if ! python3 -m pip install --break-system-packages -r "$REPO/pi/ui/requirements.txt"; then
            fail "pip install of Pi Python requirements failed"; exit 1
        fi
    fi
fi

# Build before touching the display service: compiling does not need the serial
# port, and the car keeps its display working while the compiler runs.
if [ "$FLASH_ESP32" = "1" ]; then
    log "Building ESP32-S3 display firmware"
    "$PIO" run -d display || { fail "ESP32 firmware build failed"; exit 1; }
fi
if [ "$FLASH_ARDUINO" = "1" ]; then
    log "Building Arduino Nano firmware"
    "$PIO" run -d arduino -e nano || { fail "Arduino firmware build failed"; exit 1; }
fi

STOPPED=0
restart_services() {
    local rc=0
    # CAN first, then the Bluetooth agent, then the display that consumes both.
    if ! sudo systemctl restart mx5-can.service; then
        fail "mx5-can.service failed to restart"
        rc=1
    fi
    if ! sudo systemctl restart mx5-bt-agent.service; then
        fail "mx5-bt-agent.service failed to restart"
        rc=1
    fi
    if ! sudo systemctl restart mx5-display.service; then
        fail "mx5-display.service failed to restart"
        rc=1
    fi
    return "$rc"
}

cleanup() {
    rc=$?
    if [ "$STOPPED" = "1" ]; then
        log "Restoring services after aborted flash"
        restart_services || true
    fi
    if [ "$DELETE_SELF" = "1" ]; then
        rm -f -- "$SELF" 2>/dev/null || true
    fi
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

if [ "$FLASH_ESP32" = "1" ] || [ "$FLASH_ARDUINO" = "1" ]; then
    log "Stopping mx5-display.service so the serial ports are free"
    STOPPED=1
    sudo systemctl stop mx5-display.service || { fail "could not stop mx5-display.service"; exit 1; }
fi

if [ "$FLASH_ESP32" = "1" ]; then
    log "Flashing ESP32-S3 over $ESP32_PORT"
    sudo fuser -k "$ESP32_PORT" >/dev/null 2>&1 || true
    sleep 2
    "$PIO" run -d display --target upload --upload-port "$ESP32_PORT" || {
        fail "ESP32 flash failed on $ESP32_PORT"; exit 1; }
    log "ESP32-S3 flashed"
fi

if [ "$FLASH_ARDUINO" = "1" ]; then
    log "Flashing Arduino Nano over $ARDUINO_PORT"
    sudo fuser -k "$ARDUINO_PORT" >/dev/null 2>&1 || true
    sleep 1
    "$PIO" run -d arduino -e nano --target upload --upload-port "$ARDUINO_PORT" || {
        fail "Arduino flash failed on $ARDUINO_PORT"; exit 1; }
    log "Arduino Nano flashed"
fi

log "Restarting CAN, Bluetooth agent and display services"
if ! restart_services; then
    exit 1
fi
STOPPED=0

HEALTH="$REPO/pi/scripts/mx5-health.sh"
if [ ! -f "$HEALTH" ]; then
    fail "missing health check script: $HEALTH"
    exit 1
fi
DEADLINE=$((SECONDS + HEALTH_WAIT))
OUT=""
RC=1
while :; do
    OUT="$(bash "$HEALTH" 2>&1)"; RC=$?
    if [ "$RC" -eq 0 ]; then
        break
    fi
    [ "$SECONDS" -ge "$DEADLINE" ] && break
    sleep 1
done
printf '%s\n' "$OUT"
if [ "$RC" -ne 0 ]; then
    fail "Pi health check did not report ready after restart (waited ${HEALTH_WAIT}s)"
    exit 1
fi

log "Remote deploy complete"
exit 0
