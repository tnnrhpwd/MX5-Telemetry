#!/usr/bin/env bash
# MX5 Telemetry Pi health check.
#
# Verifies the services the car depends on and whether the Bluetooth link is
# actually ready for the phone. Readiness follows the running app's MX5_BT mode:
#   both  BLE advertising + adapter powered/class/name (SPP SDP reported as WARN)
#   ble   the same BLE requirements, no SDP requirement
#   spp   adapter powered/class/name + SPP SDP record, no BLE requirement
# Exit status is 0 only when READY is yes. Used by deploy_remote.sh after a deploy
# and safe to run by hand over SSH at any time.
set -u

FAIL=0
READY=1
ok()        { printf '  OK   %s\n' "$*"; }
warn()      { printf '  WARN %s\n' "$*"; }
fail()      { printf '  FAIL %s\n' "$*"; FAIL=1; READY=0; }
not_ready() { printf '  WARN %s\n' "$*"; READY=0; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

detect_mode() {
    local pid env mode
    pid="$(systemctl show -p MainPID --value mx5-display.service 2>/dev/null | tr -d '[:space:]' || true)"
    if [ -z "$pid" ] || [ "$pid" = "0" ]; then
        pid="$(pgrep -f 'python.*main.py' 2>/dev/null | head -1 || true)"
    fi
    mode=""
    if [ -n "$pid" ] && [ -r "/proc/$pid/environ" ]; then
        env="$(tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null || true)"
        mode="$(printf '%s\n' "$env" | sed -n 's/^MX5_BT=//p' | head -1)"
    fi
    mode="$(printf '%s' "$mode" | tr '[:upper:]' '[:lower:]')"
    case "$mode" in
        spp|ble) printf '%s' "$mode" ;;
        *) printf 'both' ;;
    esac
}
MODE="$(detect_mode)"

detect_bt_name() {
    local pid env name
    pid="$(systemctl show -p MainPID --value mx5-display.service 2>/dev/null | tr -d '[:space:]' || true)"
    if [ -z "$pid" ] || [ "$pid" = "0" ]; then
        pid="$(pgrep -f 'python.*main.py' 2>/dev/null | head -1 || true)"
    fi
    name=""
    if [ -n "$pid" ] && [ -r "/proc/$pid/environ" ]; then
        env="$(tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null || true)"
        name="$(printf '%s\n' "$env" | sed -n 's/^MX5_BT_NAME=//p' | head -1)"
    fi
    printf '%s' "${name:-MX5 Pi Link}"
}
BT_NAME="$(detect_bt_name)"

check_active() {
    local unit="$1" label="$2" required="${3:-1}"
    if systemctl is-active --quiet "$unit" 2>/dev/null; then
        ok "$label is active ($unit)"
    elif [ "$required" = "1" ]; then
        fail "$label is not active ($unit)"
    else
        warn "$label is not active ($unit)"
    fi
}

case "$MODE" in
    both) MODE_LABEL="SPP + BLE" ;;
    ble)  MODE_LABEL="BLE only" ;;
    spp)  MODE_LABEL="SPP only" ;;
esac

echo "MX5 Pi health"
echo "  Mode: $MODE ($MODE_LABEL)"
check_active mx5-display.service "Display app"
check_active mx5-bt-agent.service "Bluetooth agent"
check_active bluetooth.service "bluetoothd"

if systemctl list-unit-files bluetooth.service 2>/dev/null | grep -q '^bluetooth\.service'; then
    :
elif ! systemctl is-active --quiet bluetooth.service 2>/dev/null; then
    warn "bluetooth.service unit not found; check BlueZ installation"
fi

if command -v bluetoothctl >/dev/null 2>&1; then
    BT_SHOW="$(bluetoothctl show 2>/dev/null || true)"
    if printf '%s\n' "$BT_SHOW" | grep -q 'Powered: yes'; then
        ok "Bluetooth adapter is powered"
    else
        fail "Bluetooth adapter is not powered (bluetoothctl power on)"
    fi
    if printf '%s\n' "$BT_SHOW" | grep -q 'Pairable: yes'; then
        ok "Bluetooth adapter is pairable"
    else
        warn "Bluetooth adapter is not pairable (bluetoothctl pairable on)"
    fi
    if printf '%s\n' "$BT_SHOW" | grep -q 'Discoverable: yes'; then
        ok "Bluetooth adapter is discoverable"
    else
        warn "Bluetooth adapter is not discoverable (bluetoothctl discoverable on)"
    fi
    CLASS="$(printf '%s\n' "$BT_SHOW" | sed -n 's/^[[:space:]]*Class: //p' | head -1)"
    # bluetoothctl prints the class as a full 32-bit hex value (0x00120103), so compare
    # numerically instead of matching the 6-digit text.
    CLASS_DEC="$(printf '%d' "$CLASS" 2>/dev/null || true)"
    if [ -n "$CLASS_DEC" ] && [ "$CLASS_DEC" -eq $(( 0x120103 )) ]; then
        ok "Adapter device class is 0x120103"
    else
        not_ready "Adapter device class is ${CLASS:-unknown}; mx5-bt-agent re-asserts 0x120103"
    fi
    if printf '%s\n' "$BT_SHOW" | grep -qiF "$BT_NAME"; then
        ok "Adapter name matches $BT_NAME"
    else
        not_ready "Adapter name does not contain '$BT_NAME'; mx5-bt-agent re-asserts it"
    fi
else
    not_ready "bluetoothctl not installed; cannot inspect the adapter"
fi

if [ "$MODE" = "ble" ]; then
    ok "SPP not required (MX5_BT=ble)"
elif command -v sdptool >/dev/null 2>&1; then
    if sdptool browse local 2>/dev/null | grep -qi '1101'; then
        ok "SPP service record is published"
    elif [ "$MODE" = "spp" ]; then
        not_ready "SPP service record is not visible yet (MX5_BT=spp)"
    else
        warn "SPP service record is not visible yet (BLE still works while SDP catches up)"
    fi
elif [ "$MODE" = "spp" ]; then
    not_ready "sdptool not installed; SPP cannot publish a service record"
else
    warn "sdptool not installed; SPP unavailable, BLE still works"
fi

if [ "$MODE" = "spp" ]; then
    ok "BLE not required (MX5_BT=spp)"
elif command -v busctl >/dev/null 2>&1; then
    ACTIVE_ADV="$(busctl --system get-property org.bluez /org/bluez/hci0 \
        org.bluez.LEAdvertisingManager1 ActiveInstances 2>/dev/null \
        | awk '{print $2}' | tr -d '"' || true)"
    case "${ACTIVE_ADV:-}" in
        ''|*[!0-9]*) not_ready "Could not read BLE advertising state" ;;
        *)
            if [ "$ACTIVE_ADV" -gt 0 ]; then
                ok "BLE advertisement is registered (ActiveInstances=$ACTIVE_ADV)"
            else
                not_ready "No BLE advertisement yet (ActiveInstances=0); display app may still be starting"
            fi
            ;;
    esac
else
    not_ready "busctl not installed; cannot read BLE advertising state"
fi

if command -v bluetoothctl >/dev/null 2>&1; then
    CONNECTED="$(bluetoothctl devices Connected 2>/dev/null | grep '^Device ' || true)"
    if [ -n "$CONNECTED" ]; then
        ok "Bluetooth client connected: $(printf '%s' "$CONNECTED" | head -1)"
    else
        warn "No Bluetooth client connected right now; Pi is ready for the phone"
    fi
fi

if [ -f /usr/local/bin/mx5-can-setup.sh ]; then
    if [ "/usr/local/bin/mx5-can-setup.sh" -ot "$REPO_ROOT/pi/mx5-can-setup.sh" ]; then
        warn "Installed /usr/local/bin/mx5-can-setup.sh is older than the repo copy"
    fi
fi

if command -v ip >/dev/null 2>&1; then
    for spec in "can1:HS-CAN" "can0:MS-CAN"; do
        iface="${spec%%:*}"
        label="${spec#*:}"
        if ip link show "$iface" >/dev/null 2>&1; then
            FLAGS="$(ip -o link show "$iface" 2>/dev/null | sed -n 's/.*<\([^>]*\)>.*/\1/p')"
            if printf ',%s,' "$FLAGS" | grep -q ',UP,'; then
                ok "$label interface $iface is up"
            else
                warn "$label interface $iface is present but down"
            fi
        else
            warn "$label interface $iface is missing (check MCP2515 overlay/wiring)"
        fi
    done
fi

if command -v vcgencmd >/dev/null 2>&1; then
    THROTTLED="$(vcgencmd get_throttled 2>/dev/null || true)"
    case "$THROTTLED" in
        ''|*=0x0) : ;;
        *) warn "Pi power throttle flags: $THROTTLED (check 5V supply/cable)" ;;
    esac
fi

if [ "$FAIL" -eq 0 ] && [ "$READY" -eq 1 ]; then
    echo "  Ready: yes"
    echo "  Result: HEALTHY"
    exit 0
fi
echo "  Ready: no"
echo "  Result: NEEDS_ATTENTION"
exit 1
