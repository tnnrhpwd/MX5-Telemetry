# MX5 Telemetry — agent guide

**Start here before touching code or the car.** This file is the map and the deploy
runbook for `MX5-Telemetry`. Read [`SECURITY.md`](SECURITY.md) before deploying and
[`docs/CAN_MANUAL.md`](docs/CAN_MANUAL.md) before changing any CAN decode.

For deeper material: [`docs/README.md`](docs/README.md) is the docs index;
[`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md) is the work queue and the record of
owner decisions; [`docs/IN_CAR_FINDINGS_2026-11-26.md`](docs/IN_CAR_FINDINGS_2026-11-26.md)
is the last full in-car audit. `docs/archive/` is historical, not current.

---

## What this project is

A 2008 Mazda MX-5 NC with real-time telemetry and driver feedback:

| Device | Hardware | Role | Connected by |
|---|---|---|---|
| **Raspberry Pi 4B** | dual MCP2515 (HS-CAN 500k + MS-CAN 125k), USB serial, optional Wi-Fi | Reads CAN, runs the Python app, serves the phone app over USB tether / Wi-Fi / Bluetooth, drives the round display and LED strip | Phone USB/Wi-Fi/BT, ESP32 USB, Nano USB |
| **ESP32-S3 1.85" round display** | Waveshare ST77916 + BLE TPMS + IMU | Gauge screen in the stock oil-gauge hole; forwards TPMS + G-force to the Pi | Permanently wired USB to the Pi (`/dev/ttyACM0`) |
| **Arduino Nano** | MCP2515 + 20-LED WS2812 strip | Direct-CAN RPM/shift LED strip | USB to the Pi (`/dev/ttyUSB0`) in the car, or to the PC while flashing locally |
| **Android phone** | `MX5 Remote` (parked) + `MX5 Drive` (Car App Library) | Full interactive dashboard when stopped; host-drawn glanceable telemetry in motion | `PiClient` tries USB/HTTP, Wi-Fi HTTP, SPP and BLE |
| **Pioneer AVH-W4500NEX** | Android Auto head unit | Projects the phone apps | Phone via Android Auto |

**Owner decisions locked in (do not re-ask):**

- **Reverse gear:** there is no reverse signal on the bus. `0x201` speed is
  `(speed_kmh + 100) * 100`; any negative decoded speed while in gear is reverse.
  Negative speed in neutral (`is_in_neutral` / `gear == 0`) is neutral. Same rule in
  Pi `can_handler.py`, ESP32 `ui_core.cpp`, Android `Telemetry.isReverse()`, simulators.
- **HDMI / Pioneer screen:** HDMI route is retired; the in-motion screen is the phone
  Android Auto app. Do not spend time on HDMI.
- **High beam bit:** unreliable; owner said ignore it. Do not wire it into alerts.
- **BLE broadcast policy / encryption:** accepted as-is; pairing is auto-accepted and
  auth is the shared token in the link protocol.
- **Average MPG source:** MAF when valid, with the calculator fallbacks already in
  `mpg_calculator.py`; keep `average_mpg_source` exposed.
- **MPG reset:** present in Android Settings (Trip Computer) and web Settings
  (`POST /api/mpg/reset`).
- **Car App Library:** `androidx.car.app:app:1.7.0`.
- **RPM / G-Force squeeze:** fixed by moving bars/buttons under the left column and
  filling the right column with four tiles.
- **LED ramp:** Start RPM and Full at are both user-settable (`rampStops[0].rpm` is the
  start; default 0 keeps the idle marker, start > 0 is dark below it). Every ramp stop
  and the shift light use an arbitrary HSV color picker (any hue/saturation/brightness)
  on Android; the top Brightness slider is the master global scale over per-stop
  brightness. Firmware, simulator, Pi parser and mimic stay in sync via
  `tools/simulators/led_simulator/test_settings_parity.py`, `wire_check.py` and
  `parity_check.py`.
- **Settings scheme picker:** all 12 schemes plus **Custom** live in one 3-column grid at
  the top of Settings (`SettingsScreen.schemePicker` + mimic `.scheme-grid`). Custom
  reveals two HSV seed-colour rows (`theme_color_a` / `theme_color_b`, mirrored to the
  Pi/ESP32 in the `THEME:` line). The drawer Scheme row and car-canvas Scheme chip open
  Settings instead of cycling one click at a time.
- **Overview colour mode:** Settings → Overview page has `overview_follow_scheme`
  (0 Default / 1 Follow scheme). Follow repaints every Overview reading from the
  scheme's two seeds on both the Android Overview and the ESP32 Overview — oil, battery
  and every gear-ladder RPM figure included, at any level or band; only hot-coolant,
  low-fuel/range and MPG warnings keep semantic colours. Default keeps the original
  palette and every semantic colour. The background stays the mode's dark/light surface.
- **Status hierarchy:** the label is the loud element, the state is a small tinted pill.
  Status tiles use `Ui.Stat.asStatus()` (System, Roof firmware/port/state, Engine oil,
  TPMS seen); warning lamps use the `DiagnosticsScreen.Lamp` / mimic `.lamp` row with a
  dot, bold lamp name and quiet OK label. Numeric measurements keep the big value.
- **Deploy Play Console:** not needed. The drive APK is installed through the parked
  app's system-installer helper with `com.android.vending` attribution; see below.

---

## Repo map

| Path | What lives there |
|---|---|
| `pi/ui/src/main.py` | Pi display app entry, telemetry loop, pygame rendering, settings, OBD/MAF, demo mode. Headless/socket modes honour `MX5_HEADLESS`, `MX5_BT`, `MX5_WEB_*` env vars. |
| `pi/ui/src/can_handler.py` | All CAN decode, gear estimation, reverse rule, message dispatch. `docs/CAN_MANUAL.md` is its contract. |
| `pi/ui/src/link_service.py` | Single implementation of every remote read/command (`/api/*` and Bluetooth line protocol share it). |
| `pi/ui/src/settings_schema.py` | Shared setting type/range validation used by the Pi API, persistence and ESP32 sync; keep Android/web/mimic/ESP32 UI bounds in sync with `SETTING_RANGES`. |
| `pi/ui/src/web_server.py` | Flask + Socket.IO adapter over `LinkService`. Fail-closed: no `MX5_WEB_TOKEN` = loopback only; token set = can bind LAN. |
| `pi/ui/templates/index.html`, `pi/ui/static/app.js`, `style.css` | Phone web remote. Clicking a page chip changes the Pi screen AND renders that page's live telemetry from `/api/telemetry`. Settings/Roof panels stay below. |
| `pi/ui/src/bt_link.py`, `bt_spp_server.py`, `bt_ble_server.py` | Bluetooth transports: SPP (needs SDP record) and BLE GATT via `bless`; no SPP when SDP is unavailable — BLE still works. |
| `pi/mx5-bt-agent.py` | Auto-accept BlueZ pairing agent, holds adapter class `0x120103` and name `MX5 Pi Link`, watches BLE advertising and republishes SPP SDP. Runs as `mx5-bt-agent.service`. |
| `pi/mx5-display.service` | Pi app systemd unit. Starts `/home/pi/MX5-Telemetry/pi/ui/src/main.py --fullscreen`; `MX5_WEB_TOKEN` belongs in `pi/.web-env`. |
| `pi/mx5-can-setup.sh` | Installed to `/usr/local/bin/mx5-can-setup.sh`; sets HS=can1 500k **listen-only off** (OBD-II requests need TX), MS=can0 125k listen-only. |
| `pi/mx5-can.service` | Tracked oneshot unit for the installed CAN setup script; installed, enabled and restarted first on every Pi deploy. |
| `pi/setup_can_bus.sh` | First-time Pi overlay setup (handles Bookworm `/boot/firmware/config.txt`); installs the canonical `mx5-can-setup.sh` and `mx5-can.service` from this repo. |
| `pi/scripts/enable_listen_only.sh` | **Retired** safety stub — exits with instructions instead of putting HS-CAN listen-only (which breaks MAF/ambient OBD polling). |
| `state/settings.json`, `state/led_settings.json` | Gitignored runtime persistence: non-LED settings (brightness, volume, units, thresholds, theme) and LED strip settings; restored on Pi boot. |
| `display/` | ESP32-S3 PlatformIO project (`env:esp32s3_display`), `src/ui_core.cpp` shared display logic, `src/main.cpp`; built/flashed remotely on the Pi via its USB. |
| `arduino/` | Nano PlatformIO project (`env:nano`), direct CAN + LED strip; built/flashed locally or via the Pi. |
| `android/mx5-remote/` | Gradle module with two flavors: `parked` (`com.mx5.remote`, full dashboard, `appCategory=game`) and `drive` (`com.mx5.remote.drive`, `CarAppService` `category.IOT`, host templates). Shared source; flavor manifests under `src/parked` / `src/drive`. |
| `android/mimic/` | Browser mimic of the car panel (700×367 dp) and phone shell for layout checks; `mimic.js` + `mimic.css` mirror the Java screens and share the portfolio-inspired editorial glass design tokens (`Palette.java` / `Ui.java` → `tokens.js`). Serve with `python android/mimic/serve.py --port 5051`: no-store headers plus live reload — edits to preview files reload open browsers, and edits to `Palette.java` / `Ui.java` re-run `extract_tokens.py` before reloading. |
| `scripts/push-hardware.ps1` | **The deploy command.** End-to-end git sync, parallel Android + remote transaction, change detection, strict failure accounting, timings, summary. |
| `pi/scripts/deploy_remote.sh` | One locked SSH transaction run on the Pi: branch/clean/SHA preflight, pull once, install+enable 3 units, build first, stop display once, flash ESP32/Nano, restart CAN→agent→display, require health-ready. |
| `pi/scripts/mx5-health.sh` | Read-only Pi readiness check: services, mode-aware adapter/SPP/BLE checks (`MX5_BT`), CAN interfaces up, throttle warning, installed CAN script freshness; exits 0 only with `Ready: yes`. |
| `docs/` | `DEPLOYMENT_GUIDE.md`, `CAN_MANUAL.md`, `KNOWN_ISSUES.md`, `BLUETOOTH_LINK.md`, `ARCHITECTURE.md`, `hardware/HARDWARE.md`, `development/DEVELOPMENT_GUIDE.md`. |
| `tools/simulators/` | Native/desktop simulators, LED simulator + parity checks, `esp32_live_simulator.py`. |
| `test/`, `pi/ui/src/test_*.py`, `pi/test_bt_agent.py` | Python unit/parity tests (run with `venv\Scripts\python.exe`). |

---

## Bluetooth link — reliability contract and FMEA

The phone reaches the Pi over `HTTP (USB tether) -> Bluetooth SPP -> Bluetooth LE` in
`PiClient.java`; the Pi serves the same JSON-line protocol in
`pi/ui/src/link_service.py` / `link_protocol.py` over `bt_spp_server.py` and
`bt_ble_server.py`, supervised by `bt_link.py` and kept discoverable by
`mx5-bt-agent.py`. Full protocol and operating detail: `docs/BLUETOOTH_LINK.md`.

**Invariants (do not regress):**
- **One radio, many fallbacks:** never hammer `connectGatt()`/RFCOMM in a tight retry
  loop. Per-transport cooldowns (10–60 s) and the total-failure backoff (2–10 s) exist
  because Android's Bluetooth stack starts refusing connections after connection storms.
  A transport whose cooldown is active is only retried when everything else is cooling
  down; user **Reconnect** clears all history.
- **Refused is not failed:** an `ok:false` from the Pi (bad value, wrong token) must never
  demote the transport or trigger fallback. Only socket/transport exceptions do.
- **Failures are bounded:** every connect/write/reply has a deadline (SPP connect 6 s,
  write 2.5 s, reply 3 s / roof 8 s; BLE open budget 9 s). A dead link must never hold
  `PiClient.request()` for ever; a peer disconnect wakes any waiter immediately.
- **Sessions start clean:** a reconnect closes the previous socket/GATT client, retires
  GATT clients gracefully to avoid status 133, discards partial lines, and sends `hello`
  again. The Pi requires `hello` first; five bad tokens closes the link.
- **The Pi recovers itself:** `BtLink` retries failed transports with exponential backoff
  and restarts a dead loop; the agent re-asserts adapter class/name and SPP SDP every
  10 s/60 s and is the last resort for a missing BLE advertisement (after 180 s).
- **Permissions are per package:** Android 12+ `BLUETOOTH_CONNECT` must be granted to
  **both** MX5 Remote (`com.mx5.remote`) and MX5 Drive (`com.mx5.remote.drive`); open
  MX5 Drive once on the phone after installing it.

**Failure mode analysis (FMEA):**

| Component | Failure mode / symptom | Root cause | Fix / control in the tree |
|---|---|---|---|
| Android protocol | MPG reset or LED Self-test/Identify fails over Bluetooth while working over cable | `BtTransport.buildRequest()` had no mapping for `/api/mpg/reset` or `/api/led/command`, so it threw `No Bluetooth op` | Both paths mapped to `mpg.reset` and `led.command`; the Pi accepts both `value` and HTTP-style `command` |
| Android SPP | Reconnect works once, then fails or leaves the Pi holding an old RFCOMM session | A dead reader thread made `isOpen()` false; `open()` replaced `socket`/`reader` fields without closing the dead socket, and the old reader could feed late bytes into the new session | `open()` calls `closePipe()` first; socket fields are `volatile`; each reader checks it still owns the socket; disconnect/EOF queues a close sentinel |
| Android BtTransport | A dropped link still costs the full 3 s reply timeout before failover; stale queued replies slow the wake-up | `clearReceived()` emptied the queue but did not wake `receiveLine()` blocked in `poll(timeout)`; `notifyClosed()` left queued replies ahead of the sentinel | `notifyClosed()` clears partial bytes/queued replies under the framing lock and offers an empty sentinel; `receiveLine()` treats it as `Bluetooth link closed`; SPP EOF/disconnect/close and BLE disconnect/close call it |
| Android PiClient | `System` screen keeps showing a stale `Last error: ...` after the link recovered | The sticky-transport success path never cleared `lastError` | Sticky success and refusal clear `lastError` and `retryAfter`; `configure`/`setBluetooth` reset total-failure backoff |
| Android PiClient | Crash or half-built chain when Connect/permission grant coincides with polling | `chain` was an `ArrayList` mutated on the UI path while the poll thread iterated it; `failStreak` was not volatile | `chain` is an immutable volatile snapshot replaced whole by `rebuildChain()`; `rebuildChain`/`setBluetooth` reset counters atomically enough for readers; `failStreak` volatile |
| Android MainActivity | Tapping Connect or granting Bluetooth permission can freeze the UI for a connect timeout; two quick reconnects can apply out of order | `applyConnection()` and `onRequestPermissionsResult()` called `pi.setBluetooth()` on the UI thread (closing an in-flight transport waits on its I/O lock); separate threads could interleave old/new config | Both submit to one `pi-bt-control` single-thread executor, read the latest prefs when they run, and post UI updates to the main handler |
| Android SPP | Secure SPP retries stale SDP every reconnect | `preferInsecure` only persisted per process/device after first failure; secure attempt is retried after a process restart | Existing learned fallback kept; timeouts are not retried insecure to avoid doubling waits |
| Android BLE | Status 133 / 201 refusals on reconnect or writes; permission revocation throws unchecked exceptions | Old GATT clients left connected, writes as requests without callbacks, default transport selection can pick BR/EDR, and SecurityException was caught only around `connectGatt` | Retire old GATT client before `connectGatt(..., TRANSPORT_LE)`; use `WRITE_TYPE_NO_RESPONSE` with pacing and 201/pre-33 retry; require `GATT_SUCCESS` for connected; `open()` catches SecurityException and cleans up; writes convert it to IOException; MTU 517 requested after subscription; chunk shrink handled server-side |
| Pi BLE replies | Phone left at MTU 23 re-tests 180→90→45→22→20 on every poll; transient D-Bus refusal drops a reply | No memory of the negotiated chunk ceiling; no retry before shrinking | `BleServer` remembers the learned `_tx_chunk` across replies and resets it on session reset; retries a refused notification twice before halving |
| Android dev/ops | MX5 Drive has no Bluetooth although MX5 Remote works | Separate package has its own runtime permission; head-unit launch cannot raise a dialog | Open MX5 Drive once on the phone; `System` reports "Needs the Nearby devices permission" when missing |
| Pi protocol | One malformed/oversized request or unserialisable reply kills the session | Exceptions escaped `LinkSession.feed()` and closed the SPP peer / errored BLE; oversized line cap missed unfinished lines | `LinkSession` catches per line, bounds both complete and unfinished lines with resync, returns `ok:false`; `StreamLink` resets session on disconnect |
| Pi SPP | New connection gets no answer while an old peer is silent; new peer can be reaped by a concurrent accept | Single inline peer loop; accept thread blocked in `recv()`; peer added to set before its thread started | Per-peer thread/session, 1 s read timeout, idle reaper, newcomer reclaims longest-idle slot; peer thread starts under `_peers_lock`; accept loop holds a local listener reference across `stop()` |
| Pi SPP startup | `sdptool` missing or SDP record lost after `bluetoothd` restart → Android "service discovery failed" | BlueZ SDP is volatile and `bluez-tools` may be absent | `SppServer.start()` refuses to claim success without SDP; BLE has no SDP; agent republishes every 60 s with backoff |
| Pi SPP startup | `stop()` then `start()` leaves server deaf | `stop()` closed the listener but kept the reference, so `start()` did not rebind | `stop()` clears an owned listener; `is_alive()` reports dead loops; `BtLink` stops and recreates |
| Pi BLE | Registration timeout leaves an orphan registration thread that can later advertise; `stop()` cannot cancel the 5 s retry sleep | `BleServer.start()` raised on timeout without stopping its thread; `_main` retry loop ignored `_stop` | `start()` calls `stop()` on timeout/error/stop; `_main` checks `_stop` before each attempt and sleeps in 0.1 s slices so `stop()` lands promptly |
| Pi BtLink | A failed slow BLE start retries immediately every tick; half-started transport leaks | Backoff was measured from before a blocking `start()`; exception path set reference to `None` without `stop()` | Backoff measured from failure completion; `_start_spp`/`_start_ble` stop partial transports; `_ensure` serialised with an RLock |
| Pi agent | Advertisement watchdog stops trying after 3 restarts even if it recovered and later fails again | `_adv["restarts"]` never reset when `ActiveInstances > 0` | Restart budget resets whenever an advertisement is observed |
| Pi auth | Wrong token causes reconnect storm or accepts commands without token; old failures linger after a valid hello | Refusal treated as transport failure; missing token defaulted open; `_hello` did not clear `_auth_failures` on success | Refusal pauses transport 10 s; wrong token never falls back; no token refuses to start radio unless explicit `MX5_BT_ALLOW_NO_TOKEN=1`; successful hello resets the failure counter |
| Pi/Android power | Stale half-open link after phone sleep / Pi reboot; battery drain | No idle staleness policy; app polls forever on a dead socket | Android closes links unproven for 60 s before next request; resume clears backoff; Pi SPP reclaims silent peers after `MX5_BT_IDLE_TIMEOUT` (300 s) |
| Android UI/services | App appears broken after a bad link until restart | Failure history and socket not reset on demand | `Reconnect` on System closes every transport and clears failure history; `refreshNow`/resume clears timers without dropping the working transport |

Other known operating constraints are in `docs/BLUETOOTH_LINK.md` ("When it does not
work"): `FastConnectable`/`AutoEnable`/`JustWorksRepairing` in `/etc/bluetooth/main.conf`,
PulseAudio headset profile conflict, RFCOMM channel 3 SAP collision, `bless` version
pin, and `DiscoverableTimeout = 0`.

---

## Deploying to the car — the fast path

**Run the script; do not hand-run a long chain of builds, flashes and SSH calls, and do
not run the full test suite before a deploy.** The script does change detection,
builds in parallel, hard-validates every step and verifies the Pi is ready. Only run
targeted tests for code you changed.

### Agent quick start (tomorrow)

1. **Check the physical setup first:**
   - Phone plugged into the PC (or `adb connect` done), **unlocked**, USB debugging
     authorized (`adb devices` shows `device`). It will show one Install/Update prompt
     for MX5 Drive — be ready to tap it.
   - Pi powered and on the same network (home `192.168.1.23`, hotspot
     `10.62.26.67`, or pass `-PiHost user@host`). SSH key login works without a prompt.
   - ESP32 and the car Nano are wired to the Pi (or the Nano is plugged into the PC;
     the script auto-detects a known USB-serial Nano).
   - If the deploy should include remote devices, the working tree is about to be
     **committed and pushed** by the script (`git add -A`). Check `git status --short`
     if unsure.
2. **Run the one command from the repo root:**
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\push-hardware.ps1
   ```
   (`.\scripts\push-hardware.ps1` works too when execution policy allows it.)
3. **Tap Install/Update on the phone** when MX5 Drive's system prompt appears (max 180 s
   wait; unlock the phone before starting). The phone build/install runs in parallel
   with the Pi transaction; the script prints a watch-the-phone warning before starting
   it, while the detailed Android log appears when the Pi finishes.
4. **Success criteria:** script exits `0`, ends with `Everything is on the hardware`,
   and the summary shows:
   - `Android   INSTALLED (parked + drive)`
   - `Arduino   UPLOADED (...)` (local COM or via Pi)
   - `ESP32     UPLOADED (via pi@...)`
   - `Pi        UPDATED + RESTARTED (...) + BT READY`
   If anything says `FAILED`, the script exits `1` and prints a `Failures:` list. Do not
   report success until exit code is `0` and all four rows are green.
5. **Never run a full test suite, manual SSH chain, or separate flash scripts as part
   of deploying.** Change detection skips unchanged components (`.push-state.json`);
   `-Force` reflashes.

Other useful commands:

```powershell
# Print the entire plan and commands without committing or touching hardware
.\scripts\push-hardware.ps1 -DryRun

# Phone only, leave working tree uncommitted (fast UI iteration; no phone = build-only)
.\scripts\push-hardware.ps1 -Targets android -NoGit

# Remote only, reflash everything and restart/health-check the Pi
.\scripts\push-hardware.ps1 -Targets pi,esp32,arduino -Force

# Pi app only, force unit install/restart/health (no firmware flash)
.\scripts\push-hardware.ps1 -Targets pi -Force
```

### Ideal process flow the script implements

1. **Local planning (instant):** resolves Gradle/JDK/Android SDK, PlatformIO, `adb`,
   and whether a known USB-serial Nano is on this PC (`pio device list`; an unknown
   lone COM port is never guessed) or on the Pi. Pi discovery probes TCP/22 with a
   900 ms timeout per candidate (`-PiHost` pins one; `user@host` is accepted).
2. **Git sync once (default):** commits the whole working tree and pushes to the
   current branch so the Pi can pull the exact commit. With `-NoGit`, nothing is
   committed or pushed: remote targets are refused if the tree is dirty or if `HEAD`
   differs from `origin/<branch>`. `-Targets android -NoGit` works from a dirty tree
   and records a `dirty` state sentinel so the next clean deploy cannot skip the
   reinstall.
3. **Two parallel branches** (unless `-NoParallel`):
   - **Android (PC):** one Gradle call builds `parked` + `drive`; installs both on the
     phone. `parked` uses `adb install --fastdeploy` with `--no-streaming` fallback.
     `drive` uses the Play-attribution helper (below). In a full deploy, a missing/
     unauthorized phone, missing `adb`, failed install or unconfirmed MX5 Drive prompt
     is a **failure** (non-zero exit), not a silent warning.
   - **Remote (one SSH transaction):** `push-hardware.ps1` sends a **normalized LF**
     copy of `deploy_remote.sh` under a unique `/tmp/mx5-deploy-remote-<id>.sh` (so
     the Pi checkout does not need the new script yet and a CRLF PC checkout cannot
     break bash). The transaction is locked with `flock`, then on the Pi:
     1. **Preflight before any side effect:** verifies current branch equals
        `-Branch`/PC branch, Pi checkout has no uncommitted changes to tracked files,
        `git pull --ff-only` (no credential prompt), `HEAD` equals the exact commit
        SHA the PC planned, `pio` exists when flashing, each requested serial port
        exists and two targets do not share a port, and passwordless `sudo -n true`
        works. Any failure stops here, before stopping the car display or installing
        units.
     2. Installs `mx5-display.service`, `mx5-bt-agent.service`, the tracked
        `mx5-can.service`, and `/usr/local/bin/mx5-can-setup.sh` from the pulled
        commit; `daemon-reload`; `enable` all three units.
     3. Optionally `pip install -r pi/ui/requirements.txt` with
        `-InstallPiDeps` (failure is fatal, no silent continue).
     4. Builds ESP32 and/or Nano firmware **before stopping anything** (compile does
        not need the serial port, so the display stays live while compiling).
     5. On an EXIT/INT/TERM trap, stops `mx5-display.service` **once** (sets the
        restore flag first), frees the port with `fuser`, flashes ESP32 on
        `/dev/ttyACM0` and/or remote Nano on `/dev/ttyUSB0` (override with
        `-Esp32Port` / `-RemoteArduinoPort`). An aborted flash restores services.
     6. Restarts services in dependency order: **`mx5-can` → `mx5-bt-agent` →
        `mx5-display`**.
     7. Runs `mx5-health.sh` until `Ready: yes` or 40 s. Health detects the running
        app's `MX5_BT` mode: `both` waits for adapter powered/class/name + BLE
        advertising (SPP SDP is a WARN if missing, since BLE works); `ble` same
        without SDP; `spp` waits for adapter class/name + SPP SDP and does not wait
        for BLE. Services inactive, adapter not powered, class/name mismatch or the
        required transport missing make health exit 1 → deploy fails with the report.
     8. Deletes its `/tmp` script on exit.
4. **Local Nano (if plugged into the PC):** flashed over its COM port after the
   Android worker starts and before the remote transaction begins (Android overlaps
   both; local Nano and remote are sequential). If the local upload fails the deploy
   is failed; use `-RemoteArduino` to flash the Pi-side Nano instead.
5. **Summary & state:** per-component status + timings; exit `1` if any failure.
   `.push-state.json` records the last successful commit SHA per component (only the
   parent process writes it; the parallel Android child never does), so unchanged
   components are skipped next time (`-Force` overrides). Dirty `-NoGit` builds record
   `dirty` rather than a commit, forcing a reinstall once the tree is clean again.

Expected timings on this machine: warm Gradle ~1–3 s; each APK install a few seconds
plus up to 180 s only if the phone prompt is ignored; Pi pull/install/restart/health
~5–30 s; ESP32/Nano PlatformIO compile on the Pi is the main variable (incremental
seconds–minutes; Linux first build can be several minutes). Android overlaps the Pi
work. The old "30 minutes" was an agent running the whole test suite and manual
multi-step deploys, not the build.

### Android Auto — no Play Console required

Android Auto rejects a Car App Library app unless its recorded install source is
Google Play (`CAR.AUTH: ... isPackageAllowed=false`). `adb install` records
`com.android.shell`; the developer **Unknown sources** toggle does not cover templated
apps.

The `parked` app ships `InstallDriveActivity` + `StagedApkProvider` (parked-only
sources). `push-hardware.ps1`:

1. installs the updated `parked` APK normally;
2. grants `REQUEST_INSTALL_PACKAGES` app-op to `com.mx5.remote`;
3. pushes `mx5-drive.apk` to
   `/sdcard/Android/data/com.mx5.remote/files/install/mx5-drive.apk`;
4. starts `com.mx5.remote/.InstallDriveActivity`, which hands the APK to the **system
   package installer** with `EXTRA_INSTALLER_PACKAGE_NAME=com.android.vending`,
   `NOT_UNKNOWN_SOURCE`, Play referrer/originating URI, and (API 34+)
   `REQUEST_UPDATE_OWNERSHIP`;
5. **the phone shows the normal Android install/update prompt — tap Install/Update
   once.** The script waits up to 180 s and confirms
   `installerPackageName=com.android.vending` plus a changed `lastUpdateTime`.

If the prompt is not confirmed, the script falls back to a normal adb install so the
parked/phone app still updates, but marks Android **FAILED** (MX5 Drive Play
attribution not confirmed) and exits non-zero without recording success state. Rerun
`-Targets android -NoGit` (or the full deploy) and tap Install/Update. Do not
reintroduce Play Console as a requirement.

On the head unit, if the tile still does not open, capture the evidence:
`adb logcat -d | Select-String -Pattern 'CAR.AUTH|PlayGearheadService|GH\.'` — a
`GH.` line for `com.mx5.remote.drive` means the host enumerated it; a
`CAR.AUTH ... isPackageAllowed=false` means attribution was not accepted. Check
`adb shell dumpsys package com.mx5.remote.drive | Select-String 'installerPackageName|lastUpdateTime'`.

### Deployment flags

| Flag | Effect |
|---|---|
| `-Targets all|android|arduino|esp32|pi` | Select components; default `all`. |
| `-NoGit` | Do not commit/push. Remote targets are refused if the tree is dirty or `HEAD` is not `origin/<branch>`; `-Targets android -NoGit` works from a dirty tree for local APKs. |
| `-Force` | Deploy/reflash selected components even if unchanged. |
| `-DryRun` | Print commands/plan, make no changes (no commit, no device, no flash). |
| `-NoParallel` | Run Android after the remote transaction instead of alongside it. |
| `-PiHost <host|user@host>` | Pin Pi address (otherwise tries `PI_HOST`, `192.168.1.23`, `mx5pi.local`, `10.62.26.67`). |
| `-PiUser <user>` | SSH user when `-PiHost` has no `@`; default `pi`. |
| `-AdbSerial <serial>` | Choose a phone when several are attached. |
| `-ArduinoPort COM5` | Explicit local Nano COM port; otherwise only a detected CH340/FTDI/USB-serial Nano is used. |
| `-RemoteArduino` / `-RemoteArduinoPort /dev/ttyUSB1` | Flash the Nano through the Pi and optionally override its device path (default `/dev/ttyUSB0`). Automatic when no local Nano is detected. |
| `-Esp32Port /dev/ttyACM1` | ESP32 serial port on the Pi (default `/dev/ttyACM0`). |
| `-InstallPiDeps` | Also `pip install -r pi/ui/requirements.txt` on the Pi; failure fails deploy. |
| `-CommitMessage <msg>` | Override the auto-generated git commit message. |

### Troubleshooting deploy

| Symptom | What to do |
|---|---|
| `FAILED (no phone)` / `FAILED (phone unauthorized)` in a full deploy | `adb devices`; plug USB and unlock phone, accept the USB debugging RSA prompt, or `adb connect <ip>:<port>`. Rerun the deploy. (`-Targets android` alone with no phone just builds APKs and exits 0 with `BUILT (no device)`.) |
| MX5 Drive Play attribution not confirmed | Unlock phone, rerun `-Targets android -NoGit`, tap **Install/Update** on the system prompt. Check `adb shell dumpsys package com.mx5.remote.drive | Select-String 'installerPackageName|lastUpdateTime'` (must be `com.android.vending`). |
| Pi unreachable | PC and Pi on same network/hotspot; ping `192.168.1.23` or `10.62.26.67`; pass `-PiHost 192.168.1.23` (or `-PiHost pi@host`). Check SSH key login works without a password. |
| `Pi checkout has uncommitted changes to tracked files` / wrong branch / `Pi checkout is at ..., expected ...` | On the Pi: `cd ~/MX5-Telemetry && git status --short`; commit/stash/restore local changes and `git checkout <branch>`. The PC already committed/pushed the planned commit; rerun deploy (or `-Targets pi,esp32,arduino`). |
| `ESP32 port ... not found` / `Arduino port ... not found` | The script prints present `/dev/ttyACM*`/`/dev/ttyUSB*`. Re-seat USB, then rerun with `-Esp32Port` / `-RemoteArduinoPort`. Do not leave two targets on one port. |
| `PlatformIO (pio) not found on the Pi` | Flash via `~/.local/bin/pio` on the Pi; deploy from PC only updates Pi (units/restart) if no firmware target changed. Reinstall PlatformIO on the Pi when flashing. |
| `passwordless sudo is required on the Pi` | Configure sudoers NOPASSWD for the `pi` deploy user; the remote script cannot answer prompts over SSH. |
| ESP32 flash fails | Hold BOOT while esptool connects; check `-Esp32Port`; script stops display and frees the port with `fuser`; an aborted flash restores services. Retry `-Targets esp32 -Force`. |
| Nano flash fails | Local: close Serial Monitor, `-ArduinoPort COMx`, hold RESET on clone Nano. Remote: `-RemoteArduinoPort /dev/ttyUSBx`, check port exists; retry `-Targets arduino -RemoteArduino -Force`. |
| Pi health not ready / Bluetooth not ready | Log in and run `bash ~/MX5-Telemetry/pi/scripts/mx5-health.sh`. It prints `Mode: both|spp|ble` and `Ready: yes/no`. Check `systemctl status mx5-display mx5-bt-agent mx5-can`, adapter powered, class `0x120103`, name `MX5 Pi Link`; agent re-asserts class/name every 10 s and republishes SDP. BLE needs `bless` on the Pi (`MX5_BT=both` default). In `spp` mode BLE is not required; in `ble` mode SDP is not required. |
| Pi service crashed / not active | `ssh pi@192.168.1.23 'journalctl -u mx5-display -n 60 --no-pager'`; `systemctl status mx5-can mx5-bt-agent mx5-display`. |
| Two agents/deploys running | The Pi takes `/tmp/mx5-deploy.lock` and refuses a concurrent transaction. Let the first finish, then rerun; do not delete the lock file. |
| Working tree must stay uncommitted | Do **not** run the default deploy or any remote target with `-NoGit`; use `-Targets android -NoGit` only, or commit/push first. |

---

## Verification rules for agents

- **Touching the deploy path:** PowerShell parse check, `-DryRun` for the selected
  targets, `bash -n pi/scripts/deploy_remote.sh pi/scripts/mx5-health.sh`, and
  `-Targets android -NoGit` (no phone is fine for that build-only path; both APKs
  build). A full deploy without a phone is expected to exit 1. Do not flash hardware
  without the user's request. Keep shell scripts LF (`.gitattributes` enforces it and
  `push-hardware.ps1` normalizes the copied remote script).
- **Python changes:** run the test file(s) covering the change with
  `.\venv\Scripts\python.exe pi\ui\src\test_<name>.py` (e.g. `test_can_speed.py` for CAN/reverse,
  `test_link_protocol.py` / `test_web_server_behavior.py` for remote API; `test_web_server_parity.py`
  only dumps a snapshot for diffing). Run
  `.\venv\Scripts\python.exe scripts\check_hardcoded_secrets.py` if adding test
  fixtures/tokens. `sound_check.py` is a manual audio check (needs an audio device, not
  part of the automated set); `dev_web_remote.py` is a manual preview server.
- **Android:** `$env:ANDROID_HOME="$env:LOCALAPPDATA\Android\Sdk"`,
  `$env:JAVA_HOME="C:\Program Files\Microsoft\jdk-21.0.10.7-hotspot"`, then
  `& "$env:LOCALAPPDATA\Android\gradle-8.11.1\bin\gradle.bat" -p android :mx5-remote:assembleParkedDebug :mx5-remote:assembleDriveDebug :mx5-remote:lintParkedDebug`.
- **Firmware:** `pio run -d display` and `pio run -d arduino -e nano` (PlatformIO at
  `%USERPROFILE%\.platformio\penv\Scripts\pio.exe`); native UI simulator under
  `tools/simulators/native/` when C++ UI logic changes. CI runs the pure Python unit
  tests from `.github/workflows/firmware-build.yml`; keep that explicit list in sync
  when adding a test file.
- **Web UI:** `node --check pi/ui/static/app.js`; when touching layout, render against
  the live server/headless Chrome and verify every page chip changes page content.
- **Proportional:** no full-suite sweep for docs/CSS; report unrelated pre-existing
  failures in one line and move on.
- **Do not commit or push** unless the user asks or a deploy explicitly needs it; the
  deploy script's default `git add -A` commits the whole working tree, so confirm the
  tree is intended for commit (or use `-NoGit`) before running a default deploy.

---

## CAN facts worth not re-deriving

`docs/CAN_MANUAL.md` is authoritative; these are the highlights:

- **Speed:** `0x201` bytes 4-5, `raw/100 - 100` km/h. Raw is unsigned with a +100 offset;
  the sign exists only after subtraction. Negative while in gear = reverse. Do not
  infer reverse from RPM/speed ratio. One rule per platform.
- **RPM** `0x201` bytes 0-1 `/4`; **pedal** `0x201` byte 6 `×0.5%`; **throttle valve**
  `0x200` byte 7 or `0x215` byte 6 (`×100/255`).
- **Wheel speeds** `0x4B0`: four big-endian 16-bit fields, same `0.01,-100` offset.
- **Coolant** `0x420` byte 0 `raw - 40 °C`; also `0x240` byte 1. **Intake air** `0x240`
  byte 4 `raw - 40 °C` (OBD-II PID 0x0F fallback).
- **Fuel level** `0x430` byte 0 `×100/255 %` (cluster).
- **Brake** (DSC cars, 2007+): `0x085` bytes 0-1 big-endian, percent
  `clamp(0.2*(raw-102), 0, 100)`, brake switch byte 2 bit 0. `0x212` is a 10 Hz
  body-status frame and is kept as a fallback only.
- **Steering angle** (DSC): `0x081` bytes 2-3 signed, positive = right.
- **Clutch/neutral** `0x231`: byte 1 bit 7 = clutch switch; neutral detection is
  conservative (`parse_range`; `REVERSE_RANGE_CODES` deliberately empty).
- **OBD-II** requests on `0x7DF` → responses on `0x7E8`: PID 0x10 MAF, PID 0x0F IAT,
  PID 0x46 ambient air temperature.
- Online references: RaceChrono MX-5 NC CAN DB
  (<https://github.com/timurrrr/RaceChronoDiyBleDevice/blob/master/can_db/mazda_mx5_nc.md>),
  AiM MX-5 NC DBC in `billyjack2/CAN-DBC-Collection` (`MAZDA/SPEC_MX5_NC/can1v3.dbc`).
  The car has been hardware-tested for thousands of hours — do not label working
  signals "needs hardware verification" just because they are not in a single source.

---

## Web remote quick reference

The Pi app starts the web server automatically. For local/phone viewing without CAN
hardware:

```powershell
$env:MX5_HEADLESS='1'; $env:MX5_BT='off'; $env:SDL_VIDEODRIVER='dummy'; $env:SDL_AUDIODRIVER='dummy'
$env:MX5_WEB_HOST='0.0.0.0'; $env:MX5_WEB_PORT='5050'; $env:MX5_WEB_TOKEN='<pick-a-token>'
.\venv\Scripts\python.exe pi\ui\src\main.py
```

Open `http://<pc-lan-ip>:5050/?token=<token>`; the token is saved to `localStorage`
and stripped from the URL. Page chips render live telemetry pages (Overview, RPM,
TPMS, Engine, G-Force, Diagnostics, System, Settings) and also change the Pi display
screen. Never put a real token in docs or commits; omit `MX5_WEB_TOKEN` for
loopback-only access.
