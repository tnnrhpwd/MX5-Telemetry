#!/bin/bash
# =============================================================================
# MX5 Telemetry - Raspberry Pi CAN Bus Setup Script
# =============================================================================
# Configures the Pi 4B device-tree overlays for the dual MCP2515 modules and
# installs the canonical CAN setup script + systemd unit from this repository.
#
# Hardware mapping (actual system):
#   HS-CAN 500 kbps -> can1 (spi0.0, CE0, INT GPIO25) - transmit enabled for OBD-II requests
#   MS-CAN 125 kbps -> can0 (spi0.1, CE1, INT GPIO24) - listen-only
#
# Run with: sudo bash pi/setup_can_bus.sh
# =============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "=============================================="
echo "MX5 Telemetry - Pi CAN Bus Setup"
echo "=============================================="

if [ "$EUID" -ne 0 ]; then
    echo "ERROR: Please run as root (sudo bash pi/setup_can_bus.sh)"
    exit 1
fi

# Pi OS Bookworm puts config under /boot/firmware; older images use /boot.
BOOT_CONFIG="/boot/config.txt"
if [ -f "/boot/firmware/config.txt" ]; then
    BOOT_CONFIG="/boot/firmware/config.txt"
fi
BACKUP_FILE="${BOOT_CONFIG}.backup.$(date +%Y%m%d_%H%M%S)"

echo ""
echo "[1/5] Backing up $BOOT_CONFIG to $BACKUP_FILE..."
cp "$BOOT_CONFIG" "$BACKUP_FILE"
echo "      OK Backup created"

if grep -q "MX5-Telemetry CAN Bus Configuration" "$BOOT_CONFIG"; then
    echo ""
    echo "[!] MX5 CAN configuration already exists in $BOOT_CONFIG; skipping overlay edit."
else
    echo ""
    echo "[2/5] Adding CAN bus configuration to $BOOT_CONFIG..."
    cat >> "$BOOT_CONFIG" << 'EOF'

# =============================================================================
# MX5-Telemetry CAN Bus Configuration
# Added by setup_can_bus.sh
# =============================================================================

# Enable SPI for CAN bus
dtparam=spi=on

# MCP2515 CAN Module #1 (CE0, INT on GPIO 25)
dtoverlay=mcp2515-can0,oscillator=8000000,interrupt=25

# MCP2515 CAN Module #2 (CE1, INT on GPIO 24)
dtoverlay=mcp2515-can1,oscillator=8000000,interrupt=24

# Enable GPIO UART for Arduino serial communication (optional bench path)
enable_uart=1

# Disable Bluetooth to free up UART (optional; NOT enabled - Bluetooth link uses it)
# dtoverlay=disable-bt
EOF
    echo "      OK Configuration added to $BOOT_CONFIG"
fi

if [ ! -f "$SCRIPT_DIR/mx5-can-setup.sh" ] || [ ! -f "$SCRIPT_DIR/mx5-can.service" ]; then
    echo "ERROR: canonical pi/mx5-can-setup.sh or pi/mx5-can.service is missing from $SCRIPT_DIR"
    exit 1
fi

echo ""
echo "[3/5] Installing canonical CAN setup script and systemd unit..."
install -m 755 "$SCRIPT_DIR/mx5-can-setup.sh" /usr/local/bin/mx5-can-setup.sh
install -m 644 "$SCRIPT_DIR/mx5-can.service" /etc/systemd/system/mx5-can.service
echo "      OK Installed /usr/local/bin/mx5-can-setup.sh"
echo "      OK Installed /etc/systemd/system/mx5-can.service"

echo ""
echo "[4/5] Enabling mx5-can.service..."
systemctl daemon-reload
systemctl enable mx5-can.service
echo "      OK Enabled mx5-can.service"

echo ""
echo "[5/5] Checking for can-utils..."
if ! command -v candump >/dev/null 2>&1; then
    echo "      Installing can-utils..."
    apt-get update -qq
    apt-get install -y can-utils
    echo "      OK can-utils installed"
else
    echo "      OK can-utils already installed"
fi

echo ""
echo "=============================================="
echo "Setup Complete!"
echo "=============================================="
echo "  HS-CAN: can1 @ 500 kbps, transmit enabled (needed for OBD-II MAF/ambient requests)"
echo "  MS-CAN: can0 @ 125 kbps, listen-only"
echo "  systemd: mx5-can.service runs /usr/local/bin/mx5-can-setup.sh on boot"
echo ""
echo "Next steps:"
echo "  1. Reboot the Pi: sudo reboot"
echo "  2. Verify: ip -details link show can1; ip -details link show can0"
echo "  3. With ignition on: candump can1 | head; candump can0 | head"
echo "  4. Deploy updates with scripts/push-hardware.ps1 (installs the same files)"