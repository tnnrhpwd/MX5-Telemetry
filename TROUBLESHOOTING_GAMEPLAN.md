# MX5 Telemetry — Troubleshooting Game Plan

**Current runbook.** Start with [AGENTS.md](AGENTS.md) for the deploy flow and
[KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) for open car findings. The old 2024 HDMI/Pioneer
investigation is historical only — the HDMI route is retired; in-motion display is
`MX5 Drive` on Android Auto.

## Fast triage by symptom

| Symptom | First check | Reference |
|---|---|---|
| Deploy failed | Read the `Failures:` list from `scripts/push-hardware.ps1`; rerun with `-DryRun` to see the plan | [AGENTS.md](AGENTS.md), [DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md) |
| Phone app does not update | `adb devices`; unlock phone, accept USB debugging; for full deploy the phone is required | [DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md) |
| `MX5 Drive` missing in Android Auto | Confirm Play-attributed install (`installerPackageName=com.android.vending`); rerun `-Targets android -NoGit` and tap Install/Update | [AGENTS.md](AGENTS.md) |
| Pi unreachable | Ping `192.168.1.23` / `10.62.26.67`, check SSH key login, pass `-PiHost` | [NETWORK_INFO.md](NETWORK_INFO.md) |
| Pi health not ready | `bash ~/MX5-Telemetry/pi/scripts/mx5-health.sh`; note `Mode:` and first FAIL/WARN | [DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md) |
| Bluetooth drops / reconnects slowly | Check adapter powered/class/name, SDP record, BLE ad, phone permission for both packages | [BLUETOOTH_LINK.md](docs/BLUETOOTH_LINK.md) |
| CAN data missing / reverse wrong | Check `can1` (HS 500k, listen-only off) and `can0` (MS 125k, listen-only on) | [TROUBLESHOOTING_CAN_INTERFACES.md](docs/TROUBLESHOOTING_CAN_INTERFACES.md), [CAN_MANUAL.md](docs/CAN_MANUAL.md) |
| LED strip laggy / wrong colours | Check Nano STATUS line, ramp/Start RPM settings, run LED simulator | [LED_SYSTEM.md](docs/LED_SYSTEM.md) |
| Web remote unreachable | Confirm `MX5_WEB_TOKEN` and `MX5_WEB_PORT`; no token binds localhost only | [pi/ui/WEB_REMOTE.md](pi/ui/WEB_REMOTE.md), [SECURITY.md](SECURITY.md) |
| Pi undervoltage / reboots | `vcgencmd get_throttled`; check 5V supply and cable | [KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) |

## Useful read-only commands

```powershell
# On the PC
.\scripts\push-hardware.ps1 -DryRun
adb devices
adb shell dumpsys package com.mx5.remote.drive | Select-String 'installerPackageName|lastUpdateTime'
```

```bash
# On the Pi
cd ~/MX5-Telemetry
bash pi/scripts/mx5-health.sh
systemctl status mx5-can mx5-bt-agent mx5-display
journalctl -u mx5-display -n 80 --no-pager
ip -details link show can1
ip -details link show can0
vcgencmd get_throttled
```

## Historical

The 2024 HDMI/Pioneer diagnostic notes were moved to
[docs/archive/TROUBLESHOOTING_GAMEPLAN_2024.md](docs/archive/TROUBLESHOOTING_GAMEPLAN_2024.md).
They are not current since the HDMI input was retired.
