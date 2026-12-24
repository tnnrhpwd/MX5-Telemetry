# MX5 Telemetry Documentation

Documentation index for the MX5 Telemetry system (2008 Mazda MX-5 NC: Raspberry Pi 4B
hub, ESP32-S3 round display, Arduino Nano LED strip, Android `MX5 Remote` + `MX5 Drive`).

## Start here

| Document | What it covers |
|---|---|
| [AGENTS.md](../AGENTS.md) | Project map, owner decisions, deploy runbook, Bluetooth FMEA, verification rules |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Device architecture, screen layout, data flow |
| [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) | Deploy workflow, flags, VS Code tasks, troubleshooting |
| [hardware/HARDWARE.md](hardware/HARDWARE.md) | Parts, wiring, TPMS, steering-wheel controls |
| [CAN_MANUAL.md](CAN_MANUAL.md) | CAN IDs, byte maps, scaling, speed offset and reverse rule |
| [BLUETOOTH_LINK.md](BLUETOOTH_LINK.md) | Phone link architecture (HTTP → SPP → BLE), protocol, failure modes |
| [LED_SYSTEM.md](LED_SYSTEM.md) | LED behaviour, ramp/start RPM settings, simulator |
| [KNOWN_ISSUES.md](KNOWN_ISSUES.md) | In-car issues, resolutions, remaining risks |
| [IN_CAR_FINDINGS_2026-11-26.md](IN_CAR_FINDINGS_2026-11-26.md) | Latest in-car findings round |

## Development and reference

| Document | What it covers |
|---|---|
| [development/DEVELOPMENT_GUIDE.md](development/DEVELOPMENT_GUIDE.md) | Local development, analysis, debugging, tests |
| [GEAR_ESTIMATION.md](GEAR_ESTIMATION.md) | Gear/RPM estimation model |
| [LED_REVAMP_PLAN.md](LED_REVAMP_PLAN.md) | LED protocol/config design notes |
| [PLANNED_IMPROVEMENTS.md](PLANNED_IMPROVEMENTS.md) | Hardware improvement backlog |
| [TROUBLESHOOTING_CAN_INTERFACES.md](TROUBLESHOOTING_CAN_INTERFACES.md) | CAN interface bring-up and fixes |
| [CC1101_BENCH_TEST.md](CC1101_BENCH_TEST.md) | CC1101 bench tooling notes |
| [pi/ui/WEB_REMOTE.md](../pi/ui/WEB_REMOTE.md) | Pi web remote setup and API |
| [android/README.md](../android/README.md) | Android flavors and browser preview |
| [display/README.md](../display/README.md) | ESP32-S3 display firmware |

## Quick commands

### Full car deploy (one command)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\push-hardware.ps1
```

Commits/pushes the working tree, builds and installs both Android APKs, runs one locked
Pi SSH transaction (pull, units, build, flash ESP32/Nano, restart CAN → agent →
display, require `mx5-health.sh` `Ready: yes`). See [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md)
for flags and troubleshooting.

### Phone only (leave tree uncommitted)

```powershell
.\scripts\push-hardware.ps1 -Targets android -NoGit
```

### Simulators

```powershell
# LED strip simulator
.\venv\Scripts\python.exe tools\simulators\led_simulator\led_simulator_v3.py

# Android browser preview (live reload; phone shell in Edge DevTools phone sizes)
.\venv\Scripts\python.exe android\mimic\serve.py --port 5051
```

### Tests

```powershell
.\venv\Scripts\python.exe pi\ui\src\test_link_protocol.py
.\venv\Scripts\python.exe pi\ui\src\test_web_server_behavior.py
.\venv\Scripts\python.exe tools\simulators\led_simulator\test_led_engine.py
```

Firmware builds: `pio run -d display` and `pio run -d arduino -e nano`.
Android: `cd android; .\gradlew.bat :mx5-remote:assembleParkedDebug :mx5-remote:assembleDriveDebug`.

## Archive

Older documentation lives under [archive/](archive/) for historical reference only.