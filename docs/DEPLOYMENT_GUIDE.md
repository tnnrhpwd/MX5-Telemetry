# MX5 Telemetry - Complete Deployment Guide

## � Quick Reference

**Raspberry Pi Network Access:**
- **Home WiFi:** `ssh pi@192.168.1.23` or `ssh pi@mx5pi.local`
- **Phone Hotspot:** `ssh pi@10.62.26.67`
- **Web Interface:** `http://<pi-ip>:5000` (e.g., http://192.168.1.23:5000 or http://10.62.26.67:5000)

**Quick Deploy:** `.\scripts\push-hardware.ps1` — commits + pushes, then builds and installs
on the Android phone, the Nano, the ESP32 and the Pi in one go (auto-detects the Pi on
either network).

---

## �📋 Table of Contents

1. [System Overview](#system-overview)
2. [Hardware Setup](#hardware-setup)
3. [Building Firmware](#building-firmware)
4. [Deployment Methods](#deployment-methods)
5. [Raspberry Pi Setup](#raspberry-pi-setup)
6. [Verification & Testing](#verification--testing)
7. [Troubleshooting](#troubleshooting)

---

## System Overview

The MX5 Telemetry system uses **three devices** working together:

| Device | Purpose | Location | Connection |
|--------|---------|----------|------------|
| **Raspberry Pi 4B** | CAN hub + settings cache + web/Bluetooth remote host | Hidden (console/trunk) | MCP2515 (HS + MS CAN) |
| **ESP32-S3 Round Display** | Gauge display + BLE TPMS + G-force IMU | **Stock oil gauge hole** | Serial from Pi |
| **Arduino Nano** | RPM LED strip controller | Gauge cluster bezel | Direct HS-CAN + Serial from Pi |

### Data Flow Summary

```
OBD-II Port
    │
    ├─── HS-CAN (500k) ──┬──► Pi MCP2515 #1 ──► Pi processes all data
    │                    │
    │                    └──► Arduino MCP2515 ──► RPM → LED strip (direct, <1ms)
    │
    └─── MS-CAN (125k) ──────► Pi MCP2515 #2 ──► Steering wheel buttons
    
Pi (Central Hub)
    │
    ├──► ESP32-S3 (Serial) ──► Telemetry + SWC buttons + settings sync
    │    ◄─── ESP32-S3 ◄───── TPMS + G-force data
    │
    ├──► Arduino (Serial) ───► LED sequence selection + settings sync
    │
    └──► Phone (Android Auto / web) ─────► Full dashboard display
```

---

## Hardware Setup

### Prerequisites

- **VS Code** with PlatformIO extension installed
- **Arduino Nano** (CH340 or FTDI) with USB cable
- **ESP32-S3** (Waveshare 1.85" Round Display) with USB-C cable
- **Raspberry Pi 4B** - Network IPs:
  - **Home WiFi:** 192.168.1.23 or mx5pi.local
  - **Phone Hotspot:** 10.62.26.67
- **MCP2515 CAN modules** (3x - two for Pi, one for Arduino)
- **OBD-II breakout or splitter** for CAN bus access

### Physical Connections

See [hardware/HARDWARE.md](hardware/HARDWARE.md) for complete wiring diagrams, parts list, TPMS setup, and steering wheel control programming.

---

## Building Firmware

### Physical Setup

| Device | Upload Method | Connection | Physical Location |
|--------|---------------|------------|-------------------|
| **Arduino Nano** | **Local USB if detected on PC, otherwise remote via Pi** | USB-C to PC (`COMx`) or Pi (`/dev/ttyUSB0`) | In car normally on Pi; can plug into PC to flash |
| **ESP32-S3** | **Remote** (via Pi SSH) | USB-C to Pi (`/dev/ttyACM0`) | Permanently connected to Pi |
| **Pi App** | **Remote** (SSH) | Network | Home: 192.168.1.23, Hotspot: 10.62.26.67 |

### Method 0: One Command (Recommended) ⭐⭐

```powershell
.\scripts\push-hardware.ps1
```

| Phase | Target | What happens |
|------|--------|--------------|
| 1 | git | Uncommitted work is committed and pushed once (the Pi deploys by pulling) |
| 2a | Android (parallel) | Both flavors built in one Gradle call; `MX5 Remote` installed with fastdeploy; `MX5 Drive` handed to the phone's system installer with Play attribution (confirm the Install/Update prompt once). In a full deploy a missing/unauthorized phone or unconfirmed prompt is a failure (non-zero exit) |
| 2b | Remote (one SSH) | `deploy_remote.sh` gets a normalized LF copy in `/tmp` with a unique name and takes a Pi `flock`. Before touching anything it verifies branch, clean checkout, `git pull --ff-only`, exact planned commit SHA, PlatformIO/serial ports when flashing and passwordless sudo. Then installs+enables `mx5-display`, `mx5-bt-agent`, `mx5-can` units + CAN script, builds ESP32/Nano **before** stopping, stops display once, flashes selected firmware (trap restores on abort), restarts **CAN → Bluetooth agent → display**, and requires `mx5-health.sh` to report `Ready: yes` (up to 40 s) |
| 3 | Arduino Nano (local, if on PC) | Flashed over this PC's COM port after the Android worker starts and before the remote transaction; if no local Nano is detected it is flashed via the Pi automatically |

Devices whose sources did not change since the previous successful push are skipped
(bookkeeping in the gitignored `.push-state.json`). Each phase and summary row reports
its elapsed time. Exit code is 0 only when every selected component succeeded.
`AGENTS.md` at the repo root is the complete agent deploy runbook, including the
pre-deploy checklist and troubleshooting table.

**Android Auto / MX5 Drive:** the drive flavor is a Car App Library app, and Android
Auto rejects sideloaded templated apps unless the install source traces to Google Play.
`push-hardware.ps1` launches `InstallDriveActivity` in the parked app, which invokes the
system package installer with `com.android.vending` attribution; tap **Install/Update**
on the phone once. The script waits up to 180 s and verifies `installerPackageName`.
No Play Console account or internal test track is needed. If you skip the prompt it
falls back to a normal adb install so the parked app still updates, but the deploy is
marked **FAILED** and state is not recorded: rerun `-Targets android -NoGit` (or the
full deploy) and tap Install/Update; Android Auto may hide MX5 Drive until then.

For the phone alone (iterating on the Android UI, without committing or touching the car):

```powershell
.\scripts\push-hardware.ps1 -Targets android -NoGit
```

It builds both flavors in one Gradle invocation. `MX5 Remote` installs with
`--fastdeploy` (falling back to `--no-streaming`); `MX5 Drive` uses the Play-attributed
system-installer helper (tap Install/Update once). Each phase and summary line reports
its elapsed time, so a slow deploy immediately shows whether Gradle, `adb`, or the
remote transaction is the cost. A warm Gradle build is ~2 s and each 5 MB APK should
install in a few seconds over USB; `adb devices` must show the phone as `device` (not
`unauthorized`). `-Targets android -Force -NoGit` rebuilds and reinstalls the phone only.

Useful switches:

| Switch | Effect |
|--------|--------|
| `-DryRun` | Print every command, change nothing |
| `-Targets android,esp32` | Update only the named devices (`android`, `arduino`, `esp32`, `pi`) |
| `-Force` | Reflash even when nothing changed |
| `-NoGit` | Do not commit or push. Remote targets are refused if the tree is dirty or `HEAD` is not `origin/<branch>`; Android-only (`-Targets android -NoGit`) still works from a dirty tree |
| `-PiHost 10.62.26.67` | Skip auto-discovery; `user@host` is accepted |
| `-AdbSerial <serial>` | Pick a phone when several are attached |
| `-ArduinoPort COM5` | Pick the Nano's local COM port explicitly (auto-detection only accepts known USB-serial adapters) |
| `-RemoteArduino` / `-RemoteArduinoPort /dev/ttyUSB1` | Flash the Nano wired to the Pi and optionally override its device path (default `/dev/ttyUSB0`) instead of the local one |
| `-Esp32Port /dev/ttyACM1` | If the ESP32 enumerates somewhere other than `/dev/ttyACM0` |
| `-InstallPiDeps` | Also `pip install -r pi/ui/requirements.txt` on the Pi (failure fails the deploy) |

Health verification follows the Pi app's `MX5_BT` mode: `both` requires adapter
powered/class/name + BLE advertising (SPP SDP is reported as a warning if missing);
`ble` does not require SDP; `spp` requires SDP and does not wait for BLE. The script
prints `Mode: ...` and `Ready: yes/no`; it exits non-zero when not ready.

`.\pi\scripts\flash_all_updates.ps1` still works — it forwards to the same script.

### Method 1: VS Code Tasks (Recommended) ⭐

Press `Ctrl+Shift+P` → "Tasks: Run Task". All deploy tasks now go through
`scripts/push-hardware.ps1`, so they get the same preflight, locking, restart order
and health check as the command line:

#### Deploy
- **Push to Hardware (All)** - runs `scripts/push-hardware.ps1` (Android + Nano + ESP32 + Pi)
- **Deploy All: Android + Nano + ESP32 + Pi** - same full deploy with the explicit label

#### Remote Deployment (ESP32 / Nano / Pi)
- **Pi: Flash ESP32 (Remote)** - `-Targets esp32 -Force`
- **Pi: Flash Arduino (Remote)** - `-Targets arduino -RemoteArduino -Force`
- **Pi: Git Pull & Restart UI** - `-Targets pi -Force`

#### Local Upload (Arduino Only)
- **PlatformIO: Upload Arduino** - manual single-board upload (prefer the deploy script)
- **PlatformIO: Upload and Monitor Arduino** - manual upload + serial monitor

### Method 2: Command Line

#### Arduino Nano (Local - Plug into PC)

The Arduino must be physically connected to your PC:

```powershell
# Find COM port (Windows)
Get-WmiObject Win32_SerialPort | Select-Object DeviceID, Description

# Build and upload
pio run -d arduino --target upload

# Or specify COM port explicitly
pio run -d arduino --target upload --upload-port COM3

# Upload and monitor in one command
pio run -d arduino --target upload && pio device monitor -b 115200
```

**Troubleshooting Arduino Upload:**
- "avrdude: stk500_recv(): programmer is not responding" → Close Serial Monitor, try different USB port, or press reset button during upload
- "Access denied" on COM port → Close any program using the port (including Serial Monitor)
- Old bootloader (clone Nanos): Add `board_upload.speed = 57600` to `arduino/platformio.ini`

#### ESP32-S3 Display (Remote via Pi)

The ESP32 is permanently connected to the Pi. Always use the deploy script: it copies
the remote transaction, normalizes line endings, locks, pulls the exact planned commit,
stops the display to free `/dev/ttyACM0`, flashes, restarts CAN → agent → display and
waits for health.

```powershell
.\scripts\push-hardware.ps1 -Targets esp32 -Force
```

**Troubleshooting ESP32 Upload:**
- Upload fails → Hold BOOT button on ESP32 while clicking upload, release when upload starts
- Check the script's reported serial device list and pass `-Esp32Port /dev/ttyACMx` if needed
- Still failing → Try a different USB-C cable (some are charge-only)

#### Pi Application (Remote Update)

```powershell
.\scripts\push-hardware.ps1 -Targets pi -Force
```

This installs/enables the three units, restarts CAN → Bluetooth agent → display and
requires `mx5-health.sh` to report `Ready: yes`. Do not restart only
`mx5-display` by hand during a deploy; the health check and unit sync would be skipped.

#### Full Deploy (All in One)

```powershell
.\scripts\push-hardware.ps1
```

### Expected Memory Usage

| Device | RAM Usage | Flash Usage |
|--------|-----------|-------------|
| Arduino Nano | ~35% (700 bytes) | ~45% (14KB) |
| ESP32-S3 | ~25% | ~60% |

---

## Deployment Methods

### 🚀 Quick Deploy Tasks (VS Code)

The workspace includes preconfigured tasks for rapid deployment:

| Task | What It Does | When To Use |
|------|--------------|-------------|
| `Push to Hardware (All)` | Full Android + Nano + ESP32 + Pi deploy via `push-hardware.ps1` | Default deploy |
| `Deploy All: Android + Nano + ESP32 + Pi` | Same full deploy (explicit label) | Default deploy |
| `Pi: Flash ESP32 (Remote)` | `push-hardware.ps1 -Targets esp32 -Force` | ESP32 display changes only |
| `Pi: Flash Arduino (Remote)` | `push-hardware.ps1 -Targets arduino -RemoteArduino -Force` | Pi-side Nano changes only |
| `Pi: Git Pull & Restart UI` | `push-hardware.ps1 -Targets pi -Force` | Pi code/unit changes only |
| `Pi: SSH Connect` | Opens SSH session | Manual Pi debugging |
| `Pi: View Display Logs` | Streams display service logs | Troubleshooting Pi display |

### Manual Deployment Commands

#### SSH to Pi
```bash
# Home network:
ssh pi@192.168.1.23
# Or hostname: ssh pi@mx5pi.local

# Phone hotspot:
ssh pi@10.62.26.67
```

#### Update Pi & Restart Display
```bash
ssh pi@192.168.1.23 'cd ~/MX5-Telemetry && git pull && sudo systemctl restart mx5-display'
```

#### Flash ESP32 via Pi
```bash
ssh pi@192.168.1.23 'cd ~/MX5-Telemetry && git pull && ~/.local/bin/pio run -d display --target upload'
```

#### View Pi Display Logs
```bash
ssh pi@192.168.1.23 'journalctl -u mx5-display -f'
```

---

## Raspberry Pi Setup

### Remote Access Configuration

| Setting | Value |
|---------|-------|
| **IP Address (Home WiFi)** | `192.168.1.23` |
| **IP Address (S25 Hotspot)** | `10.62.26.67` |
| **User** | `pi` |
| **SSH (Home)** | `ssh pi@192.168.1.23` |
| **SSH (Hotspot)** | `ssh pi@10.62.26.67` |
| **Project Path** | `~/MX5-Telemetry` |
| **Display Service** | `mx5-display.service` (systemd) |

### Pi Display Service

The Pi runs the telemetry display as a systemd service:

```bash
# Check status
sudo systemctl status mx5-display

# Restart after code changes
sudo systemctl restart mx5-display

# View logs
journalctl -u mx5-display -f

# Enable on boot
sudo systemctl enable mx5-display
```

### Settings Cache

The Pi persists user settings and syncs them to the ESP32 and Arduino on startup:
- Brightness (10-100%) and volume
- Shift/redline RPM and warning thresholds
- Units (mph/km/h, °F)
- Theme and LED strip palette/sequence/brightness/shift behavior

Files (gitignored, under the repo root on the Pi):
- `~/MX5-Telemetry/state/settings.json` — non-LED settings (`demo_mode` is not persisted)
- `~/MX5-Telemetry/state/led_settings.json` — LED strip settings

All writers validate the shared ranges; see `pi/ui/src/settings_schema.py`.

### Boot Config Reference (`/boot/firmware/config.txt`)

Key settings for the dual MCP2515 CAN controllers (HDMI to the Pioneer head unit is
retired; the in-motion display is the Android Auto app):

```ini
# CAN bus (dual MCP2515 - HS-CAN + MS-CAN)
dtparam=spi=on
dtoverlay=mcp2515-can0,oscillator=8000000,interrupt=25
dtoverlay=mcp2515-can1,oscillator=8000000,interrupt=24
```

On Bookworm the config file is `/boot/firmware/config.txt`. Run
`sudo bash pi/setup_can_bus.sh` once; it backs up and edits the right file for the OS
and installs the canonical `pi/mx5-can-setup.sh` + `pi/mx5-can.service`.

---

## Verification & Testing

### Arduino Nano Verification

1. LEDs should show startup animation (rainbow scan)
2. Open Serial Monitor at **115200 baud** (if ENABLE_SERIAL_DEBUG is true)
3. Without CAN bus connected, LEDs will show error animation after 3 seconds
4. Connect to vehicle - LEDs should start responding to RPM

**Expected LED Behavior:**
- Blue zone: 0-1999 RPM (idle)
- Green zone: 2000-2999 RPM (cruising)
- Yellow zone: 3000-4499 RPM (normal driving)
- Orange zone: 4500-5499 RPM (spirited)
- Red zone: 5500+ RPM (high RPM)

### ESP32-S3 Display Verification

1. Power on - should show boot screen
2. Display should show telemetry data within 2 seconds
3. Touch screen to cycle through 8 screens
4. Check TPMS data is receiving (if sensors installed)

**8 Screens:**
0. Overview - Dashboard summary
1. RPM/Speed - Large gauges
2. TPMS - Tire pressure
3. Engine - Temperature/voltage
4. G-Force - IMU data
5. Diagnostics - Warnings
6. System - ESP32 status
7. Settings - Configuration

### Raspberry Pi Display Verification

1. Check the Pi app service and web/Bluetooth remote (HDMI is retired)
2. Should mirror same 8-screen layout as ESP32
3. Test steering wheel button navigation
4. Verify CAN bus status on System screen

**Check CAN Status:**
```bash
ssh pi@192.168.1.23 'candump can1'  # HS-CAN (500k, transmit enabled for OBD-II)
ssh pi@192.168.1.23 'candump can0'  # MS-CAN (125k, listen-only)
```

### System Integration Test

1. **Power on vehicle** - All devices should initialize
2. **Check Arduino LEDs** - Should respond to engine RPM
3. **Check ESP32 display** - Should show telemetry
4. **Check Pi display** - Should show synchronized data
5. **Test steering wheel buttons** - Should navigate screens on both displays
6. **Test TPMS** - Should show tire pressures (if sensors installed)
7. **Test G-Force** - Drive and check lateral/longitudinal forces

---

## Troubleshooting

### Arduino Issues

| Problem | Solution |
|---------|----------|
| LEDs not lighting | Check power (5V/GND), LED data pin (D5) |
| Error animation (red flash) | CAN not connected - check MCP2515 wiring |
| Wrong RPM display | Verify CAN ID 0x201 and RPM formula (÷4) |
| No serial output | Ensure `ENABLE_SERIAL_DEBUG` is true in code |

### ESP32-S3 Issues

| Problem | Solution |
|---------|----------|
| Blank display | Check USB-C power, try reflashing firmware |
| No touch response | Calibrate touch or use keyboard in demo mode |
| No TPMS data | Check BLE sensors are powered and paired |
| Serial errors | Check baud rate (115200), swap TX/RX if needed |

### Raspberry Pi Issues

| Problem | Solution |
|---------|----------|
| Web remote unreachable | Check `systemctl status mx5-display`, `MX5_WEB_TOKEN`/`MX5_WEB_HOST` and port 5000 |
| CAN not working | Run `sudo systemctl restart mx5-can`, then `ip -details link show can1` (HS) and `can0` (MS) |
| Display service crashed | `sudo systemctl restart mx5-display` |
| Can't SSH | Check Pi is on network, verify IP address |

### CAN Bus Issues

| Problem | Solution |
|---------|----------|
| No CAN data | Check OBD-II wiring (pins 6,14=HS / 3,11=MS) |
| Intermittent data | Check termination, reduce wire length |
| Wrong data values | Verify CAN IDs match your vehicle year |

### Complete System Reset

If all else fails:

```bash
# On Arduino
# 1. Re-upload firmware via USB
pio run -d arduino --target upload

# On ESP32
# 2. Reflash ESP32 via Pi
ssh pi@192.168.1.23 'cd ~/MX5-Telemetry && ~/.local/bin/pio run -d display --target upload'

# On Pi
# 3. Restart Pi display service
ssh pi@192.168.1.23 'sudo systemctl restart mx5-display'

# 4. Check logs
ssh pi@192.168.1.23 'journalctl -u mx5-display -f'
```

---

## Next Steps

After successful deployment:

1. **Test drive** - Verify all systems work in real-world conditions
2. **Adjust settings** - Use Settings screen (Screen 7) to customize
3. **Monitor stability** - Check logs after first few drives
4. **Fine-tune** - Adjust shift RPM, warning thresholds, brightness

For detailed system architecture and feature documentation, see:
- [ARCHITECTURE.md](ARCHITECTURE.md) - System architecture & design decisions
- [hardware/HARDWARE.md](hardware/HARDWARE.md) - Complete hardware guide

---

**Last Updated:** December 29, 2025
