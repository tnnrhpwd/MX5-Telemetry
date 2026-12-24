# MX5 Telemetry System

Real-time telemetry and visual feedback for a 2008 Mazda MX-5 NC: a Raspberry Pi 4B
CAN hub, an ESP32-S3 round display, an Arduino Nano LED strip controller, and two
Android surfaces (a parked dashboard and the Android Auto `MX5 Drive` app).

## System at a glance

| Device | Role | Connection |
|---|---|---|
| **Raspberry Pi 4B** | CAN hub, settings cache, web remote, Bluetooth link, optional local pygame display | Dual MCP2515 (HS-CAN 500k + MS-CAN 125k) |
| **ESP32-S3 round display** | Gauge screen, BLE TPMS receiver, QMI8658 IMU | USB serial from the Pi (`/dev/ttyACM0`) |
| **Arduino Nano** | Direct HS-CAN RPM/shift LED strip controller | USB serial from the Pi (`/dev/ttyUSB0`) or local USB while flashing |
| **Android phone** | `MX5 Remote` (parked dashboard) + `MX5 Drive` (Android Auto templates) | USB tether HTTP, Bluetooth SPP, or Bluetooth LE fallback |

The Pi-to-phone link tries **USB tether HTTP → Bluetooth SPP → Bluetooth LE** and
falls back automatically. The HDMI/Pioneer route is retired; the in-motion surface is
`MX5 Drive` on Android Auto. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and
[docs/BLUETOOTH_LINK.md](docs/BLUETOOTH_LINK.md).

## Deploy to the car

One command handles Android, the Pi, the ESP32, and the Nano:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\push-hardware.ps1
```

Before running: phone plugged in, unlocked, USB debugging authorized; Pi powered and
reachable (`192.168.1.23` on home Wi-Fi, `10.62.26.67` on hotspot, or `-PiHost`); ESP32
and car Nano wired to the Pi (or the Nano plugged into the PC). The default deploy
commits and pushes the whole working tree, builds the Android flavors in parallel with
the Pi transaction, flashes changed firmware, restarts services in dependency order
(CAN → Bluetooth agent → display), and requires the Pi health check to report
`Ready: yes`.

When the phone shows the **MX5 Drive** system installer prompt, tap **Install/Update**
once (up to 180 s wait). This gives the app Play install attribution without a Play
Console account, which Android Auto requires for templated apps.

Common flags:

```powershell
.\scripts\push-hardware.ps1 -DryRun                 # print the plan, change nothing
.\scripts\push-hardware.ps1 -Targets android -NoGit # phone only, leave tree uncommitted
.\scripts\push-hardware.ps1 -Targets esp32,pi -Force
.\scripts\push-hardware.ps1 -RemoteArduino          # flash the Nano wired to the Pi
```

Run `Get-Help .\scripts\push-hardware.ps1 -Detailed` for all options. The complete
agent runbook, failure-mode notes, and troubleshooting live in [AGENTS.md](AGENTS.md)
and [docs/DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md).

## Web remote and browser preview

- **Pi web remote:** `http://<pi-ip>:5000` (set `MX5_WEB_TOKEN` to expose it on the
  LAN; without a token it binds to localhost only). See [pi/ui/WEB_REMOTE.md](pi/ui/WEB_REMOTE.md).
- **Android UI preview in a browser:** `python android/mimic/serve.py --port 5051`
  serves the phone/mimic layout with live reload and a phone shell when Edge DevTools
  uses phone dimensions. See [android/README.md](android/README.md).

## Repository layout

```text
MX5-Telemetry/
├── android/          # MX5 Remote + MX5 Drive Gradle project, browser mimic
├── arduino/          # Nano PlatformIO firmware (direct CAN + LED strip)
├── display/          # ESP32-S3 PlatformIO firmware (round display, TPMS/IMU)
├── pi/               # Pi Python app, web remote, Bluetooth link, systemd units/scripts
├── lib/              # Shared Arduino/C++ libraries
├── test/             # Shared firmware native tests
├── tools/            # Simulators, CAN probe utilities, CC1101 tools, hardware checks
├── scripts/          # push-hardware.ps1 + env backup/restore + secret guard
├── docs/             # Architecture, CAN, hardware, LED, deployment, known issues
├── state/            # Runtime state (gitignored)
└── data/             # Runtime data (gitignored, keep data/.gitkeep)
```

## Documentation

| Document | What it covers |
|---|---|
| [AGENTS.md](AGENTS.md) | Project map, owner decisions, deploy runbook, Bluetooth FMEA, verification rules |
| [docs/README.md](docs/README.md) | Documentation index |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Device architecture and data flow |
| [docs/CAN_MANUAL.md](docs/CAN_MANUAL.md) | CAN IDs, byte layouts, scaling, reverse speed rule |
| [docs/BLUETOOTH_LINK.md](docs/BLUETOOTH_LINK.md) | SPP/BLE link architecture, failure modes, protocol |
| [docs/DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md) | Deploy methods, tasks, troubleshooting |
| [docs/LED_SYSTEM.md](docs/LED_SYSTEM.md) | LED states, ramp/start RPM settings, simulator |
| [docs/hardware/HARDWARE.md](docs/hardware/HARDWARE.md) | Parts, wiring, TPMS and steering-wheel hardware |
| [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) | In-car findings and resolutions |
| [docs/IN_CAR_FINDINGS_2026-11-26.md](docs/IN_CAR_FINDINGS_2026-11-26.md) | Latest in-car findings round |
| [display/README.md](display/README.md) | ESP32-S3 display details |
| [SECURITY.md](SECURITY.md) | Access control, secret handling, rotation/purge notes |

## Tests and validation

Pure Python unit tests are standalone scripts and also run in CI
(`.github/workflows/firmware-build.yml`). Examples:

```powershell
.\venv\Scripts\python.exe pi\ui\src\test_link_protocol.py
.\venv\Scripts\python.exe pi\ui\src\test_web_server_behavior.py
.\venv\Scripts\python.exe tools\simulators\led_simulator\test_led_engine.py
```

Firmware builds: `pio run -d arduino -e nano` and `pio run -d display`.
Android builds/lint: `cd android; .\gradlew.bat :mx5-remote:assembleParkedDebug :mx5-remote:assembleDriveDebug`.
Manual audio check (`pi/ui/src/sound_check.py`) and the local preview server
(`pi/ui/dev_web_remote.py`) are intentionally not named `test_*.py`.

## License

MIT License — see [LICENSE](LICENSE).