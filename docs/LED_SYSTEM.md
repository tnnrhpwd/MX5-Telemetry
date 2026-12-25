# Arduino LED System - Complete Guide

This document covers the complete LED RPM visualization system running on the Arduino Nano.

> ⚠️ **Being replaced.** The behavior below is what the firmware did before the revamp.
> The strip now takes its color ramp at runtime from the Pi (`RAMP:`) so it can follow the
> phone's theme, reports health once a second (`STATUS:`), and can be driven without the
> engine (`DEMO:<rpm>`). The authoritative specification is
> [LED_REVAMP_PLAN.md](LED_REVAMP_PLAN.md); this page describes the states and sequences,
> which are unchanged in spirit.

---

## System Overview

The Arduino Nano controls a WS2812B LED strip (20 LEDs) around the gauge cluster, providing real-time RPM visualization with **<1ms latency** from CAN bus to LED update.

**Architecture:**
- **Arduino Nano** - Mounted behind gauge cluster, reads HS-CAN directly
- **MCP2515 Module** - CAN interface (shared HS-CAN bus with Pi)
- **WS2812B Strip** - 20 RGB LEDs forming mirrored progress bar
- **Serial Link** - Receives settings/commands from Raspberry Pi

---

## Startup animation (power-on → live bar)

From power-on the strip plays a 42 s sequence, the first 32 s of which is **the same
score as the round display's boot animation** (`BOOT_T_*` in `arduino/src/main.cpp` and
in `display/src/ui_core/ui_core.cpp` — same boundaries, so both devices change beat
together):

| Time | Beat |
|------|------|
| 0 – 0.9 s | Ignite: the "system" blue blooms from the centre LED(s) outward, then dims |
| 0.9 – 9.9 s | Comet: a bright core ping-pongs centre ↔ edge (2 s period) — the Miata turntable on the display |
| 9.9 – 10.5 s | One flash across the whole strip — the display's impact |
| 10.5 – 26.4 s | Fill: the configured ramp fills the bar root → tip, head hot — the display's ring sweep |
| 26.4 – 27 s | Hold at full — the lock pulse |
| 27 – 29 s | Settle: fades out |
| 29 – 32 s | Heartbeat in the bottom ramp colour on the root LED(s) — the wordmark / READY |
| 32 – 42 s | Standby lap: the ramp on a dim outline with a comet lapping the bar every 3.4 s — the comet on the display's wait screen |

It ends **early as soon as there is a real reading** — a fresh `0x201` *and* a non-zero
rpm, i.e. the engine is actually turning — or a bench `DEMO:`, and at 42 s regardless. It
does *not* end on the Pi's first serial command (the Pi's config lands while the car is
still waking), and it does *not* end on 0x201 alone: that frame arrives at ignition-on
with rpm 0, whose bar is the two-LED idle marker, so cutting on it ended the animation
within a second of power-on and left the strip on its blue edges for the whole boot.

**Hand-off** (`drawBootTransition()`, 900 ms): the bar grows out of the 0% mark to the
live reading behind a white-hot leading edge that cools as it goes. Its last frame is
pixel-identical to what `renderBar()` draws next, so the switch to the live bar is
invisible. The display plays its own 900 ms hand-off (blinds closing and opening) at the
same moment, because both are gated on the same event.

---

## LED States & Visual Patterns

### 🔴 Standby State (CAN Disconnected)
**Triggers:** Speed = 0, RPM = 0 (engine off or CAN not connected)

**Visual:** Cylon scanner effect with breathing background
- Bright dot sweeps back and forth
- Dim red background pulses (3-second cycle)
- Scanner head: bright white-red (255, 60, 30)
- Update rate: 50ms per position

### 🔵 Idle / Pull-Away (0-1399 RPM)
**Purpose:** Idle and just moving off

**Visual:** Blue → cyan gradient, mirrored center-out fill
- Shows engine "breathing" while stationary
- Useful for rev-matching, launch control

### 🟢 Cruise / Economical (1400-2799 RPM)
**Purpose:** Best fuel economy and thermal efficiency band

**Visual:** Cyan → green gradient
- The band normal driving lives in
- Encourages eco-friendly driving

### 🟡 Waking Up (2800-4499 RPM)
**Purpose:** Spirited driving zone

**Visual:** Green → yellow gradient
- Approaching peak torque use
- Warning that the top of the range is coming

### 🟠 Spirited (4500-5799 RPM)
**Purpose:** High RPM warning

**Visual:** Yellow → orange gradient
- Prepare to shift

### 🔴 Redline (5800-6800+ RPM)
**Purpose:** Redline / shift light

**Visual:** Orange → red gradient, fully red at 6800
- The top of the strip is the shift light
- Optional haptic feedback

> **Zones are anchored to the engine, not to round numbers.** The strip only
> reaches full red at the real redline (~6800 RPM). It used to saturate at 6200,
> which left the last 600 RPM of the range showing nothing new.

---

## Visual Behavior Modes

The LED strip supports 4 different fill patterns (selectable via Pi):

### Mode 1: Center-Out (Default)
LEDs fill from **edges toward center** (mirrored progress bar)
```
0%:   ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫
50%:  ▓ ▓ ▓ ▓ ▓ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ▓ ▓ ▓ ▓ ▓
100%: ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓
```
- Symmetric, easy to read peripherally
- Default pattern

### Mode 2: Left-to-Right
LEDs fill from **left to right** (traditional progress bar)
```
0%:   ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫
50%:  ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫
100%: ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓
```
- 2x effective resolution (no center split)
- Familiar progress bar style

### Mode 3: Right-to-Left
LEDs fill from **right to left** (reversed progress bar)
```
0%:   ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫
50%:  ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓
100%: ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓
```
- Mirror of left-to-right
- Alternative visualization

### Mode 4: Center-In
LEDs fill from **center toward edges** (inverse mirrored)
```
0%:   ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫ ⚫
50%:  ⚫ ⚫ ⚫ ⚫ ⚫ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ⚫ ⚫ ⚫ ⚫ ⚫
100%: ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓ ▓
```
- Inverse of default
- Unique visual style

**Switching Modes:**
Send `SEQ:n\n` command via serial from Pi (n = 1-4)

---

## Smoothing Features (Implemented ✅)

### Fractional LED Brightness
Instead of discrete on/off steps, LEDs use sub-LED resolution:
- At 2000 RPM → 8.0 LEDs (8 full brightness)
- At 2155 RPM → 8.5 LEDs (8 full + 1 at 50%)
- At 2310 RPM → 9.0 LEDs (9 full brightness)

**Result:** 2x effective resolution (~40 visual steps from 20 LEDs)

### Smooth Color Gradients
The strip is a **positional gradient**, not a single color that changes hue:
each LED is assigned the color of its own place on the RPM scale
(`scaleColorAt()` in `arduino/src/main.cpp`). As RPM rises, more of that fixed
ramp lights up instead of the whole bar recolouring at once.

- Blue → cyan → green → yellow → orange → red, continuously interpolated
- The leading edge always shows the color of the RPM it represents
- The top of the strip is red at the redline, which is what makes it a shift light

**Anti-Flicker Threshold:** 5% minimum brightness prevents LED flickering

### Latency and frame pacing
- LEDs are painted immediately after a CAN frame is decoded, not on a separate
  10 ms timer, so there is no extra tick of delay.
- Rising RPM is unfiltered (`RPM_ALPHA_RISING = 1.0`); falling RPM keeps a light
  settle filter so the bar does not trail.
- `strip.show()` is only called when a pixel actually changed
  (`showIfChanged()`), because the transfer is the expensive, interrupt-masking
  part of every frame.

---

## Performance Specifications

### Single Arduino Performance (Current Implementation)

| Metric | Value | Notes |
|--------|-------|-------|
| **CAN→LED Latency** | <1ms | Hardware interrupt-driven |
| **LED Update Rate** | 100 Hz | 10ms update interval |
| **Data Corruption** | None | Direct CAN, no serial link |
| **RPM Accuracy** | Perfect | Direct CAN read |
| **CPU Usage** | ~35% | Plenty of headroom |
| **Flash Usage** | ~45% | 20-30KB of 32KB |

### Why Direct CAN is Critical

Arduino reads RPM directly from HS-CAN instead of via serial from Pi:

| Factor | Direct CAN ✅ | Serial from Pi |
|--------|-------------|----------------|
| **Latency** | <1ms | ~170ms |
| **Update Rate** | 100 Hz | 6-10 Hz |
| **EMI Resistance** | Excellent (differential) | Poor (single-ended) |
| **Reliability** | Proven in engine bay | Corruption risk |
| **Independence** | Works if Pi offline | Requires Pi |

**Decision:** Arduino keeps its own MCP2515 on shared HS-CAN bus for time-critical RPM display.

---

## Hardware Configuration

### Arduino Pin Assignments

| Pin | Function | Connection |
|-----|----------|------------|
| **D2** | CAN INT | MCP2515 INT (hardware interrupt) |
| **D5** | LED Data | WS2812B Data In (+ 330Ω resistor) |
| **D10** | CAN CS | MCP2515 CS (SPI chip select) |
| **D11** | SPI MOSI | MCP2515 SI |
| **D12** | SPI MISO | MCP2515 SO |
| **D13** | SPI SCK | MCP2515 SCK |
| **D0** | Serial RX | Pi GPIO 14 (settings commands) |
| **5V** | Power | VCC from 12V→5V buck converter |
| **GND** | Ground | Common ground |

### WS2812B LED Strip Wiring

```
Arduino D5 ──[ 330Ω ]──► LED Strip DIN
Arduino 5V ────────────► LED Strip VCC (+ 100µF cap)
Arduino GND ───────────► LED Strip GND
```

**Power Requirements:**
- 20 LEDs × 60mA max = 1.2A max current
- Typical usage: ~400-600mA
- Use adequate 5V power supply

### CAN Bus Connection

```
MCP2515 CANH ──► OBD-II Pin 6 (HS-CAN High)
MCP2515 CANL ──► OBD-II Pin 14 (HS-CAN Low)
```

**Shared Bus:** Pi MCP2515 #1 also connects to same pins (multi-drop OK)

---

## Serial Protocol (Pi ↔ Arduino)

The full command set is specified in
[LED_REVAMP_PLAN.md §5](LED_REVAMP_PLAN.md#5-phase-2--settings-protocol-pi--nano); this
table is the quick reference. Every line is `\n`-terminated and every command replies.

### Commands (Pi → Arduino)

| Command | Format | Description | Example |
|---------|--------|-------------|---------|
| **Set Sequence** | `SEQ:n` | Select LED pattern (1-4) | `SEQ:2` |
| **Query Sequence** | `SEQ?` | Get current pattern | `SEQ?` |
| **Ping** | `PING` | Connection test and identity check | `PING` |
| **Color ramp** | `RAMP:<rpm>:<rrggbb>,…` | 2–6 stops; the **first stop is Start RPM** (the first LED lights there and below it stays at that single LED in S1's colour), the **last stop is Full at RPM**, and the stops between sit at fixed fractions of that span. Colors are arbitrary 24-bit `rrggbb`, so each stop carries its own hue, saturation and brightness. | `RAMP:2000:0000ff,3000:00dcff,6800:ff0000` |
| **Configuration** | `CFG:<k>=<v>,…` | `bright` 0-255 (master global scale), `theme` 0/1, `full` rpm, `start` rpm, `pot` 0/1, `en` 0/1, `mode` 0/1, `shift` rpm (0 = off), `hz` 2-15, `scol` rrggbb | `CFG:en=1,mode=0,shift=6300,hz=8,scol=ff0000` |
| **Query config** | `CFG?` | Prints the live configuration as one `CFG:` line | `CFG?` |
| **Persist** | `CFG:save` | Writes the config block to EEPROM (explicit, so a slider drag cannot wear it) | `CFG:save` |
| **Reset** | `CFG:reset` | Watchdog reboot, proves a save survived a power cycle | `CFG:reset` |
| **Bench rpm** | `DEMO:<rpm>` / `DEMO:OFF` | Render this rpm without CAN; self-clears after 60 s | `DEMO:2500` |
| **Self test** | `SELFTEST` | Lights every pixel in turn, so a dead LED shows as a gap | `SELFTEST` |
| **Identify** | `IDENTIFY` | Blinks the whole strip for 3 s | `IDENTIFY` |

### Responses (Arduino → Pi)

| Response | Format | Description | Example |
|----------|--------|-------------|---------|
| **Acknowledge** | `OK:<what>` / `ERR:<what>` | Command result | `OK:CFG`, `ERR:RAMP` |
| **Sequence** | `SEQ:n` | Current sequence | `SEQ:1` |
| **Pong** | `PONG` | Alive response | `PONG` |
| **Config** | `CFG:seq=…,full=…,start=…,dim=…,bright=…,stops=…,ramp=…,en=…,mode=…,shift=…,hz=…,scol=…` | Live configuration | see `CFG?` |
| **Status** | `STATUS:CAN=1,RPM=812,SEQ=1,ERR=0,FPS=320,LAST=0x201,FULL=6800,START=0,DIM=0,EN=1,MODE=0,SHIFT=6300,HZ=8,PER=20000,LAG=3100` | Once a second; the only way to tell a dead strip from a real 0 rpm. `PER` is the measured 0x201 period in µs and `LAG` the worst loop iteration in the last second — together they separate "the ECU is slow", "the loop is blocked" and "10 ranks just look coarse" | |

**Baud Rate:** 115200 bps. It was 9600, which could not carry the ~130-byte `STATUS:` line
without filling the AVR's transmit ring and blocking the LED loop for about 50 ms of every
second. This carries settings and diagnostics only — rpm is decoded by the Nano from CAN, so
it never goes over this link.

**Acknowledgements are mandatory, and the strip holds its repaint while a line arrives.**
`strip.show()` clocks the 20 LEDs out with interrupts disabled for ~0.6 ms, and the AVR's
USART buffers only two bytes, so a byte that lands during a repaint is dropped. A
`CFG:`/`RAMP:` line is 60+ bytes (~6 ms of wire time) — longer than the gap between
repaints — so any repaint during a line used to corrupt it silently: the Pi's connect burst
(SEQ + CFG + RAMP) landed right as the Nano restarted its boot animation, and the strip sat
on the default blue ramp for the whole drive. Two controls now prevent that:

- the firmware skips `updateLEDs()` while `cmdSerial` has unread bytes or a partial line
  (`serialLineInFlight()` in `arduino/src/main.cpp`), so a repaint cannot collide with a
  line in flight;
- the Pi waits for `OK:CFG` / `OK:RAMP` (or `ERR:RAMP`) and resends the pair up to 4 times
  (`_led_send_verified()` in `pi/ui/src/main.py`); the settings are only remembered as
  "already sent" after the acknowledgement, so a lost line is retried on the next update.

A first byte that arrives *while* a `show()` is already running is still lost — that is
what the resend covers.

---

## Configuration (arduino/src/main.cpp)

### LED Configuration

```cpp
#define LED_COUNT           20      // Number of LEDs in strip
#define LED_DATA_PIN        5       // WS2812B Data Pin
#define ENABLE_BRIGHTNESS   true    // Potentiometer control
```

### RPM Thresholds (Color Scale)

The zone boundaries are **not** compile-time constants any more: they live in the runtime
ramp table (`rampStops[]`), which the Pi replaces with `RAMP:`. The ramp itself is the
engine's, not the theme's — blue/cyan at idle, green through the economical band, yellow,
orange, and red at the redline, in every scheme and mode. The theme reaches the strip only
through brightness (`CFG:theme=1` dims it in dark mode); deriving the colors from a scheme
made the ramp washed out in dark mode, left most schemes with no red on the bar, and is what
turned the redline LED pink.

```cpp
#define RPM_MAX             6800    // default rpm at which the strip is completely full
#define RPM_REDLINE         6800    // Optional haptic trigger
```

The defaults below are what the firmware boots with, and they are also what the app's
`LED STRIP` screen starts from:

| RPM | Default color | Why |
|-----|----------------|-----|
| 0 | `#0000ff` | idle |
| 1400 | `#00dcff` | pulling away |
| 2800 | `#00d700` | economical cruise |
| 4500 | `#ffd500` | waking up |
| 5800 | `#ff8000` | spirited |
| 6800 | `#ff0000` | redline |

Every stop has one channel at zero by default. That is what keeps the default bar
saturated, but it is no longer a restriction on custom ramps: the app's LED Strip editor
opens a full HSV picker (Hue 0–360, Saturation 0–100, Brightness 0–100) for every stop and
for the shift light, so the user can set any RGB color at any of the six percentage points
(S1 at Start RPM, S2–S5 at 21/41/66/85 % of the Start→Full span, S6 at Full at). A stop's
Brightness is its HSV Value and is stored in the `rrggbb` color itself, so it interpolates
with the rest of the ramp. The **Brightness** slider in the Strip section is the master
global scale (`led_brightness` → NeoPixel `setBrightness`): changing it scales every stop,
while the per-stop brightness values stay in the ramp. The old fixed eight-dot swatch row
is gone.

The "Start RPM" slider (0–7900 rpm, default 0) sets the first stop: at it the first LED
lights, and the last stop is Full at RPM (default 6800). Below the start the bar is not
dark — it holds that shortest form, the first LED of the fill in S1's color (the 0% mark,
one LED per fill direction, two for center-out), which is exactly what the bar looks like
at the start RPM. An unlit strip reads as switched off rather than as "below the start".
A start of 0 still has its separate idle marker at 0 rpm: the same one LED per fill
direction in S1's color. Start and Full are kept at least 100 rpm apart in the editor, and
the firmware stores the start in the first ramp stop so the existing `RAMP:` line and
EEPROM block carry it without a new field.

### CAN Configuration

```cpp
#define CAN_CS_PIN          10      // MCP2515 Chip Select
#define CAN_INT_PIN         2       // MCP2515 Interrupt (MUST be D2)
#define CAN_SPEED           CAN_500KBPS  // MX-5 NC HS-CAN
#define CAN_CRYSTAL         MCP_8MHZ
#define MAZDA_RPM_CAN_ID    0x201   // Engine RPM message
```

---

## LED Simulator

[`tools/simulators/led_simulator/led_simulator_v3.py`](../tools/simulators/led_simulator/led_simulator_v3.py)
shows the strip without the hardware: drag the rpm and the bar follows. It is not a
lookalike — every frame comes from
[`led_engine.py`](../tools/simulators/led_simulator/led_engine.py), a line-by-line port
of the rendering in [`arduino/src/main.cpp`](../arduino/src/main.cpp), so the ramp, the
fill geometry, the fractional tip, the dim scale and the brightness math are the same code.

**What it can show:** every fill pattern, gradient vs wash, the "Start RPM" and "Full at"
scale, all six ramp stops (including custom colors/brightness), dark-mode dimming, the
shift light, the CAN-offline pattern, the error scanner, self test and identify.

**Usage:**
```bash
python tools/simulators/led_simulator/led_simulator_v3.py
python tools/simulators/led_simulator/led_simulator_v3.py --leds 30   # longer strip
python tools/simulators/led_simulator/led_simulator_v3.py --pi 192.168.42.100:5000
                                                        # start from the car's settings
```

Windows: [`LED_Simulator.bat`](../tools/simulators/led_simulator/LED_Simulator.bat)
(double-click) or
[`run_simulator.bat`](../tools/simulators/led_simulator/run_simulator.bat) (keeps the
console). See [the simulator README](../tools/simulators/led_simulator/README.md).

**Keep it honest:** after changing `arduino/src/main.cpp`, mirror the change in
`led_engine.py` and run
`python tools/simulators/led_simulator/test_led_engine.py`. Those 57 tests encode the
firmware's arithmetic, so a failure means the simulator has drifted from the strip.

---

## Troubleshooting

### LEDs Show Error Animation (Red Flash)
- **Cause:** CAN bus not connected or no data
- **Fix:** Check MCP2515 wiring, verify OBD-II connection
- **Verify:** Should show standby animation if wiring is correct

### LEDs Not Responding to RPM
- **Cause:** Wrong CAN message ID or formula
- **Fix:** Verify CAN ID 0x201 on HS-CAN, check RPM formula (÷4)
- **Test:** Use candump to verify CAN traffic

### LEDs Flickering
- **Cause:** Insufficient power or bad ground
- **Fix:** Check 5V power supply, add 100µF capacitor
- **Verify:** Voltage should be stable 4.8-5.2V

### Serial Commands Not Working
- **Cause:** Wrong baud rate or disconnected serial
- **Fix:** Verify 115200 baud, check TX/RX wiring
- **Test:** Send `PING\n`, should respond `PONG\n`

### Wrong Colors Displayed
- **Cause:** Incorrect RPM thresholds in code
- **Fix:** Adjust RPM_ZONE_* constants in main.cpp
- **Rebuild:** Recompile and upload firmware

### Strip Stays on the Default Blue Ramp After a Reboot
- **Cause:** The Pi's connect burst (SEQ + CFG + RAMP) lost bytes to a repaint, so the
  Nano kept its default ramp. Check the Pi log: `LED strip did not acknowledge ...` or
  `never acknowledged` means the resend did not get through either.
- **Test:** `CFG?` on the port must report the ramp you set (`ramp=0:FF0000,...`);
  `ramp=0:0000FF,...` is the default.
- **Fix:** Confirm both sides are on the current firmware/app — the firmware holds its
  repaint while a line arrives (`serialLineInFlight()`), the Pi resends until `OK:RAMP`.

---

## See Also

- [ARCHITECTURE.md](ARCHITECTURE.md) - Complete system design
- [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) - Build, flash & deploy guide
- [hardware/HARDWARE.md](hardware/HARDWARE.md) - Complete wiring and parts
- [LED simulator README](../tools/simulators/led_simulator/README.md) - LED simulator documentation

---

**Last Updated:** December 29, 2025
