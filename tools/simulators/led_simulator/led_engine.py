"""A faithful Python port of the LED rendering in arduino/src/main.cpp.

Why a port rather than a reimplementation
-----------------------------------------
The simulator's job is to tell you what the strip *will* do, so it has to be the same
program, not a lookalike. Every function here mirrors a specific function in the firmware,
and the arithmetic is kept in the same order with the same types. That is why the render
path is integer: the firmware does its interpolation in fixed point because it runs 20
times per repaint on an AVR with no FPU, and a float port would disagree with it by a
rounding step that is invisible in a screenshot and wrong in the numbers.

The rpm filter is the one place a `float` survives, and there `_f32()` keeps the 32-bit
rounding of the C `float`.

What is *not* ported: anything that only exists to save cycles on a 16 MHz AVR. The
`currentRPM == lastRenderedRPM` repaint gate, `showIfChanged()` and the haphazard
`stripForceShow` flag are performance hacks with no visual effect, so `frame()` simply
computes the frame. The one place they are visible is the shift light, which changes with
*time* rather than rpm and therefore has to bypass the gate - that is mirrored.

Reference: arduino/src/main.cpp, functions `rampColorAtRpm`, `barRank`, `barSlots`,
`renderBar`, `drawCanOffline`, `drawSelfTest`, `updateErrorAnimation`, `updateLEDs`.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field, replace
from typing import List, Optional, Sequence, Tuple

RGB = Tuple[int, int, int]

# -- hardware -----------------------------------------------------------------

# LED_COUNT is a build flag on the Nano (see LED_REVAMP_PLAN.md §12), so it is a
# parameter everywhere rather than a module constant.
DEFAULT_LED_COUNT = 20

# LEDSequence, in the same order and with the same values as the firmware enum.
SEQ_CENTER_OUT = 1
SEQ_LEFT_TO_RIGHT = 2
SEQ_RIGHT_TO_LEFT = 3
SEQ_CENTER_IN = 4

SEQUENCE_NAMES = {
    SEQ_CENTER_OUT: "Center out",
    SEQ_LEFT_TO_RIGHT: "Left to right",
    SEQ_RIGHT_TO_LEFT: "Right to left",
    SEQ_CENTER_IN: "Center in",
}

SELF_TEST_NONE = 0
SELF_TEST_SWEEP = 1
SELF_TEST_IDENTIFY = 2

SELF_TEST_MS = 4000
IDENTIFY_MS = 3000

# Boot animation (drawBootAnimation): the shared score with the ESP32's boot animation
# (the BOOT_T_* constants in display/src/ui_core/ui_core.cpp), which ends at 32 s, plus a
# 10 s standby-lap coda that mirrors the display's wait-screen comet.
BOOT_ANIM_MS = 42000
BOOT_T_IGNITE_END = 900
BOOT_T_COMET_END = 9900
BOOT_COMET_PERIOD = 2000
BOOT_COMET_REACH_Q = 640
BOOT_T_PULSE_END = 10500
BOOT_T_FILL_END = 26400
BOOT_T_HOLD_END = 27000
BOOT_T_SETTLE_END = 29000
BOOT_T_HEART_END = 32000
BOOT_HEART_PERIOD = 1000
BOOT_LAP_PERIOD = 3400
BOOT_LAP_REACH_Q = 900
BOOT_LAP_BASE = 26
BOOT_HANDOFF_MS = 900
BOOT_LIVE_WINDOW_MS = 1000
BOOT_COOL: RGB = (110, 190, 255)

# The ramp the firmware boots with (`rampStops[]`). The last stop is also the rpm at
# which the strip is completely full. One channel is zero in every stop so the bar stays
# at 100% saturation between stops as well as on them.
DEFAULT_RAMP: Tuple[Tuple[int, RGB], ...] = (
    (0, (0, 0, 255)),        # idle - blue
    (1400, (0, 220, 255)),   # pulling away - cyan
    (2800, (0, 215, 0)),     # economical cruise - green
    (4500, (255, 213, 0)),   # waking up - yellow
    (5800, (255, 128, 0)),   # spirited - orange
    (6800, (255, 0, 0)),     # redline - red
)

# `uint8_t scale = themeDim ? 170 : 255;` - dark mode is dimmer by design.
DIM_SCALE = 170

# Where the phone puts each of its six ramp stops inside "full at". Used by
# LedScreen.pushRamp() so the simulator's "Full at" slider produces exactly the RAMP:
# payload the app would send.
STOP_FRACTIONS: Tuple[float, ...] = (0.0, 0.21, 0.41, 0.66, 0.85, 1.0)

# RPM smoothing (RPM_SNAP_DELTA / RPM_ALPHA_RISING / RPM_ALPHA_FALLING).
RPM_SNAP_DELTA = 250
RPM_ALPHA_RISING = 1.0
RPM_ALPHA_FALLING = 0.75

# Sub-frame prediction between CAN broadcasts, and the slope an engine could plausibly
# produce. `EXTRAPOLATE_MS = 0` reproduces "hold the last reading".
EXTRAPOLATE_MS = 60       # ceiling on the horizon; one measured sample period is the norm
MAX_SLOPE = 20            # rpm per millisecond
MIN_SAMPLE_GAP = 4        # shorter than this is quantisation, not a rate
MAX_SAMPLE_GAP = 100      # longer than this and the link stalled


def _f32(value: float) -> float:
    """Round a Python float to float32, which is what a C `float` on the AVR is."""
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _byte(value: float) -> int:
    """C `(uint8_t)` cast: truncate toward zero, then wrap to 0-255.

    Kept for the brightness path, which is still a float multiply in the NeoPixel library.
    """
    return int(value) & 0xFF


def _u16(value: int) -> int:
    """C `(uint16_t)` cast."""
    return int(value) & 0xFFFF


# -- color -------------------------------------------------------------------


def ramp_color_at_rpm(rpm: int, ramp: Sequence[Tuple[int, RGB]]) -> RGB:
    """Mirror of `rampColorAtRpm()`: piecewise-linear lookup over the stops.

    Fixed point, matching the firmware: `t` is how far the rpm sits between two stops in
    1/65536ths, and each channel is interpolated in the colour domain and rounded. The
    firmware does this in integers because it runs once per LED per repaint on an AVR with
    no FPU; doing it in float here would be the port quietly diverging.
    """
    rpm = _u16(rpm)
    if not ramp:
        return (0, 0, 0)
    if rpm <= ramp[0][0]:
        return tuple(ramp[0][1])  # type: ignore[return-value]

    for index in range(1, len(ramp)):
        if rpm > ramp[index][0]:
            continue
        a_rpm, a_rgb = ramp[index - 1]
        z_rpm, z_rgb = ramp[index]
        span = z_rpm - a_rpm
        # uint16_t t = span ? ((((uint32_t)(rpm - a.rpm) * 65535) + (span >> 1)) / span) : 65535;
        t = ((((rpm - a_rpm) * 65535) + (span >> 1)) // span) if span else 65535
        out = []
        for channel in range(3):
            start = a_rgb[channel]
            delta = z_rgb[channel] - start
            # (uint8_t)((a * 65536 + (z - a) * t + 32768) >> 16)
            out.append((start * 65536 + delta * t + 32768) >> 16)
        return (out[0], out[1], out[2])

    return tuple(ramp[-1][1])  # type: ignore[return-value]


def hex_of(rgb: RGB) -> str:
    return "%02x%02x%02x" % (rgb[0], rgb[1], rgb[2])


def rgb_of_hex(text: str) -> RGB:
    text = text.strip().lstrip("#")
    if len(text) != 6:
        raise ValueError("expected rrggbb, got %r" % text)
    value = int(text, 16)
    return ((value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF)


def parse_ramp(text: str) -> Tuple[Tuple[int, RGB], ...]:
    """Parse the firmware's `RAMP:<rpm>:<rrggbb>,...` payload.

    The same rules the Pi enforces before forwarding: 2-6 stops, a run of digits for the
    rpm, six hex digits for the color. Ordering is *not* checked, because neither the Pi
    nor the firmware checks it - a descending table is legal, just mostly unreachable
    (see `ramp_color_at_rpm`).
    """
    stops = []
    for part in (piece for piece in text.split(",") if piece.strip()):
        rpm_text, _, color = part.strip().partition(":")
        if not rpm_text.isdigit():
            raise ValueError("ramp rpm %r is not a run of digits" % rpm_text)
        stops.append((int(rpm_text), rgb_of_hex(color)))
    if not 2 <= len(stops) <= 6:
        raise ValueError("a ramp needs 2-6 stops, got %d" % len(stops))
    return tuple(stops)


def format_ramp(ramp: Sequence[Tuple[int, RGB]]) -> str:
    return ",".join("%d:%s" % (rpm, hex_of(rgb)) for rpm, rgb in ramp)


def ramp_from_fractions(full_rpm: int,
                        colors: Sequence[RGB],
                        start_rpm: int = 0) -> Tuple[Tuple[int, RGB], ...]:
    """The ramp `LedScreen.pushRamp()` builds from Start RPM, Full at and six colors.

    Mirrors the app: the first stop is the start RPM, the last is the full RPM, and the
    stops between are placed at STOP_FRACTIONS of that span, rounded to 100 rpm.
    """
    fractions = STOP_FRACTIONS[:len(colors)]
    span = full_rpm - start_rpm
    stops: List[Tuple[int, RGB]] = []
    for index, color in enumerate(colors):
        if index == 0:
            rpm = start_rpm
        elif index == len(colors) - 1:
            rpm = full_rpm
        else:
            rpm = round((start_rpm + span * fractions[index]) / 100.0) * 100
        stops.append((int(rpm), tuple(color)))
    return tuple(stops)


# -- geometry -----------------------------------------------------------------


def bar_rank(index: int, sequence: int, led_count: int = DEFAULT_LED_COUNT) -> int:
    """Mirror of `barRank()`: this LED's slot from the root of the fill."""
    half = led_count // 2
    if sequence == SEQ_LEFT_TO_RIGHT:
        return index
    if sequence == SEQ_RIGHT_TO_LEFT:
        return (led_count - 1) - index
    if sequence == SEQ_CENTER_IN:
        return (half - 1 - index) if index < half else (index - half)
    return index if index < half else (led_count - 1) - index


def bar_slots(sequence: int, led_count: int = DEFAULT_LED_COUNT) -> int:
    """Mirror of `barSlots()`: how many LEDs the fill has to cross."""
    if sequence in (SEQ_LEFT_TO_RIGHT, SEQ_RIGHT_TO_LEFT):
        return led_count
    return led_count // 2


def predict_rpm(now_ms: int, last: int, prev: int, last_ms: int, prev_ms: int,
                have_history: bool, full_rpm: int = 6800) -> int:
    """Mirror of `predictRPM()`: where to draw the bar now, not where the engine last was.

    The strip carries the last sample's slope forward for at most one measured sample
    period so the bar sweeps between CAN broadcasts instead of stepping once per frame.
    Every guard in the firmware is here too, because the interesting behaviour is all in
    the guards: no history, a stale sample, a gap too short to trust, a stalled link, or a
    slope no engine could produce all fall back to holding the last reading.
    """
    if EXTRAPOLATE_MS <= 0:
        return last
    if not have_history or now_ms < last_ms:
        return last

    sample_gap = last_ms - prev_ms
    if sample_gap < MIN_SAMPLE_GAP or sample_gap > MAX_SAMPLE_GAP:
        return last

    # One period of lead, never more than the ceiling.
    horizon = min(sample_gap, EXTRAPOLATE_MS)
    gap = now_ms - last_ms
    if gap > horizon:
        return last

    # rpm per millisecond, in 1/16ths so the integer division keeps its resolution
    slope16 = trunc_div((last - prev) * 16, sample_gap)
    limit16 = MAX_SLOPE * 16
    slope16 = max(-limit16, min(limit16, slope16))

    predicted = last + trunc_div(slope16 * gap, 16)
    return max(0, min(full_rpm, predicted))


def trunc_div(a: int, b: int) -> int:
    """C integer division: truncates toward zero, unlike Python's `//` on negatives."""
    quotient = abs(a) // abs(b)
    return quotient if (a < 0) == (b < 0) else -quotient


def fill_units_q(rpm: int, slots: int, full_rpm: int, start_rpm: int = 0) -> int:
    """Fill length in 1/256ths of an LED: 256 at start_rpm, `slots * 256` at full_rpm.

    Below start_rpm the bar is dark (0). With the default start of 0 this is the original
    formula: one LED at idle up to every slot at full_rpm. The fractional part is the
    dimmed tip LED, so this is the bar's real resolution.
    """
    step = slots - 1 if slots > 1 else 0
    if rpm < start_rpm:
        return 0
    rpm = min(rpm, full_rpm)
    if start_rpm >= full_rpm:
        return slots * 256
    return 256 + ((rpm - start_rpm) * step * 256) // (full_rpm - start_rpm)


def fill_units(rpm: int, slots: int, full_rpm: int, start_rpm: int = 0) -> float:
    """The same number as a float, for the readout."""
    return fill_units_q(rpm, slots, full_rpm, start_rpm) / 256.0


# -- rendering ----------------------------------------------------------------


@dataclass
class LedConfig:
    """A mirror of the Nano's live LED state (the `CFG:`/`RAMP:` settings)."""

    led_count: int = DEFAULT_LED_COUNT
    sequence: int = SEQ_CENTER_OUT
    color_mode: int = 0            # 0 = gradient (per-LED), 1 = wash (whole bar)
    full_rpm: int = 6800
    theme_dim: bool = False
    enabled: bool = True
    brightness: int = 255
    shift_rpm: int = 6300          # 0 disables the shift light
    shift_hz: int = 8
    shift_color: RGB = (255, 0, 0)
    ramp: Tuple[Tuple[int, RGB], ...] = DEFAULT_RAMP

    def with_ramp_from_colours(self, colors: Sequence[RGB]) -> "LedConfig":
        start = self.ramp[0][0] if self.ramp else 0
        return replace(self, ramp=ramp_from_fractions(self.full_rpm, colors, start))


def bar_fill_q(rpm: int, cfg: LedConfig) -> int:
    """Mirror of `barFillQ()`: the bar's length for an rpm at or above the start, in 1/256ths."""
    start_rpm = cfg.ramp[0][0] if cfg.ramp else 0
    slots = bar_slots(cfg.sequence, cfg.led_count)
    if start_rpm >= cfg.full_rpm:
        return slots * 256
    step = slots - 1 if slots > 1 else 0
    rpm = min(rpm, cfg.full_rpm)
    return 256 + ((rpm - start_rpm) * step * 256) // (cfg.full_rpm - start_rpm)


def render_bar_fill(rpm: int, fill_q: int, tip_hot: int, cfg: LedConfig) -> List[RGB]:
    """Mirror of `renderBarFill()`: the bar at a fill length, coloured by `rpm`."""
    start_rpm = cfg.ramp[0][0] if cfg.ramp else 0
    full = fill_q >> 8
    frac_q = fill_q & 0xFF
    span_q = (fill_q - 256) if fill_q > 256 else 256
    theme_scale = DIM_SCALE if cfg.theme_dim else 255

    frame: List[RGB] = [(0, 0, 0)] * cfg.led_count
    for index in range(cfg.led_count):
        rank = bar_rank(index, cfg.sequence, cfg.led_count)
        if rank < full:
            level = 255
        elif rank == full and frac_q >= 13:      # the 0.05-of-an-LED gate
            level = frac_q
        else:
            continue

        # (uint32_t)rank << 24 / span_q, clamped to 65536 so the tip samples rpm exactly
        p_q = min(65536, (rank << 24) // span_q)

        # Position mode samples each LED's share of the current rpm above the start, so
        # the gradient spans Start -> Full across the lit bar; wash mode paints the whole
        # bar the color of the present rpm.
        sample = rpm if cfg.color_mode else start_rpm + ((p_q * (rpm - start_rpm)) >> 16)
        r, g, b = ramp_color_at_rpm(_u16(sample), cfg.ramp)
        if tip_hot and rank == full:
            r = r + (((255 - r) * tip_hot) >> 8)
            g = g + (((255 - g) * tip_hot) >> 8)
            b = b + (((255 - b) * tip_hot) >> 8)

        gain = (level * theme_scale) // 255
        frame[index] = (min(255, (r * gain + 127) // 255),
                        min(255, (g * gain + 127) // 255),
                        min(255, (b * gain + 127) // 255))
    return frame


def render_bar(rpm: int, cfg: LedConfig) -> List[RGB]:
    """Mirror of `renderBar()`: the flowing color bar, dark below the ramp's start RPM."""
    start_rpm = cfg.ramp[0][0] if cfg.ramp else 0
    if rpm < start_rpm:
        return [(0, 0, 0)] * cfg.led_count
    if start_rpm >= cfg.full_rpm:
        rpm = start_rpm
    elif rpm > cfg.full_rpm:
        rpm = cfg.full_rpm
    return render_bar_fill(rpm, bar_fill_q(rpm, cfg), 0, cfg)


def boot_transition_frame(t: int, rpm: int, cfg: LedConfig) -> List[RGB]:
    """Mirror of `drawBootTransition(t, rpm)`: the boot animation resolving into the live bar.

    The bar grows from the 0% mark to the live reading behind a white-hot leading edge;
    the last frame is pixel-identical to `render_bar()`.
    """
    start_rpm = cfg.ramp[0][0] if cfg.ramp else 0
    target = rpm
    if target < start_rpm:
        target = start_rpm
    if start_rpm >= cfg.full_rpm:
        target = start_rpm
    elif target > cfg.full_rpm:
        target = cfg.full_rpm

    # Ease-out cubic over 1024 steps: out of the mark quickly, settling on the reading.
    p = (t * 1024) // BOOT_HANDOFF_MS
    if p > 1024:
        p = 1024
    back = 1024 - p
    q = 1024 - ((back * back * back) >> 20)      # 0 .. 1024

    target_fill = bar_fill_q(target, cfg)
    fill_q = 256 + (((target_fill - 256) * q + 512) // 1024)
    tip_hot = 255 - (255 * q) // 1024
    return render_bar_fill(target, fill_q, tip_hot, cfg)


def idle_frame(sequence: int, color: RGB = (0, 0, 255),
               led_count: int = DEFAULT_LED_COUNT) -> List[RGB]:
    """Mirror of the `currentRPM == 0` branch: one pixel per fill direction, in `color`.

    The firmware draws this marker in the first ramp stop's colour (the bottom of the
    ramp), which defaults to blue but follows the ramp the phone sets.
    """
    frame: List[RGB] = [(0, 0, 0)] * led_count
    if sequence == SEQ_LEFT_TO_RIGHT:
        frame[0] = color
    elif sequence == SEQ_RIGHT_TO_LEFT:
        frame[led_count - 1] = color
    elif sequence == SEQ_CENTER_IN:
        frame[led_count // 2] = color
    else:
        frame[0] = color
        frame[led_count - 1] = color
    return frame


def shift_frame(now_ms: int, cfg: LedConfig) -> List[RGB]:
    """Mirror of the shift-light overlay: the whole strip blinks as one."""
    half_period = 500 // (cfg.shift_hz if cfg.shift_hz else 1)
    on = ((now_ms // half_period) & 1) == 0
    color = tuple(cfg.shift_color) if on else (0, 0, 0)
    return [color] * cfg.led_count  # type: ignore[list-item]


def can_offline_frame(now_ms: int, led_count: int = DEFAULT_LED_COUNT) -> List[RGB]:
    """Mirror of `drawCanOffline()`: two orange edge pixels, blinking at 1 Hz."""
    frame: List[RGB] = [(0, 0, 0)] * led_count
    if ((now_ms // 500) & 1) != 0:
        frame[0] = (255, 80, 0)
        frame[led_count - 1] = (255, 80, 0)
    return frame


def self_test_frame(elapsed_ms: int, mode: int,
                    led_count: int = DEFAULT_LED_COUNT) -> List[RGB]:
    """Mirror of `drawSelfTest()`: a white sweep, or the identify blink."""
    frame: List[RGB] = [(0, 0, 0)] * led_count
    if mode == SELF_TEST_IDENTIFY:
        color: RGB = (255, 0, 255) if ((elapsed_ms // 125) & 1) == 0 else (0, 0, 0)
        return [color] * led_count
    if mode == SELF_TEST_SWEEP:
        lit = int((elapsed_ms * led_count) / SELF_TEST_MS) + 1
        for index in range(led_count):
            if index < lit:
                frame[index] = (255, 255, 255)
    return frame


def boot_anim_frame(t: int, cfg: "LedConfig") -> List[RGB]:
    """Mirror of `drawBootAnimation()`: the 22 s power-on sequence.

    ignite -> comet -> pulse -> fill (the configured ramp) -> hold -> settle -> heartbeat,
    a frame per elapsed millisecond `t`, using the same barRank()/barSlots() geometry as
    the real bar.
    """
    count = cfg.led_count
    frame: List[RGB] = [(0, 0, 0)] * count
    slots = bar_slots(cfg.sequence, count)
    last_rank = (slots - 1) if slots > 1 else 1

    def cool(level: int) -> RGB:
        return ((BOOT_COOL[0] * level) // 255,
                (BOOT_COOL[1] * level) // 255,
                (BOOT_COOL[2] * level) // 255)

    if t < BOOT_T_IGNITE_END:
        full_q = last_rank * 256
        radius_q = (t * full_q) // 700 if t < 700 else full_q
        level = 255 if t < 700 else ((BOOT_T_IGNITE_END - t) * 255) // (BOOT_T_IGNITE_END - 700)
        colour = cool(level)
        for i in range(count):
            if bar_rank(i, cfg.sequence, count) * 256 <= radius_q:
                frame[i] = colour
        return frame

    if t < BOOT_T_COMET_END:
        u = (t - BOOT_T_IGNITE_END) % BOOT_COMET_PERIOD
        half = BOOT_COMET_PERIOD // 2
        p = u if u < half else BOOT_COMET_PERIOD - u
        pos_q = (p * last_rank * 256) // half
        for i in range(count):
            rank_q = bar_rank(i, cfg.sequence, count) * 256
            d_q = rank_q - pos_q if rank_q > pos_q else pos_q - rank_q
            if d_q < BOOT_COMET_REACH_Q:
                frame[i] = cool(255 - (d_q * 255) // BOOT_COMET_REACH_Q)
        return frame

    if t < BOOT_T_PULSE_END:
        u = t - BOOT_T_COMET_END
        level = ((u if u < 300 else 600 - u) * 255) // 300
        return [cool(level)] * count

    if t < BOOT_T_SETTLE_END:
        fade = 255
        if t < BOOT_T_FILL_END:
            fill_q = 256 + ((t - BOOT_T_PULSE_END) * (slots * 256 - 256)) // (BOOT_T_FILL_END - BOOT_T_PULSE_END)
        else:
            fill_q = slots * 256
            if t >= BOOT_T_HOLD_END:
                fade = ((BOOT_T_SETTLE_END - t) * 255) // (BOOT_T_SETTLE_END - BOOT_T_HOLD_END)
        start_rpm = cfg.ramp[0][0] if cfg.ramp else 0
        span_rpm = (cfg.full_rpm - start_rpm) if cfg.full_rpm > start_rpm else 0
        for i in range(count):
            rank = bar_rank(i, cfg.sequence, count)
            rank_q = rank * 256
            if rank_q + 128 >= fill_q:
                continue
            frac_q = (rank * 65536) // (slots - 1) if slots > 1 else 0
            sample = start_rpm + ((span_rpm * frac_q) >> 16)
            r, g, b = ramp_color_at_rpm(sample, cfg.ramp)
            ahead = fill_q - rank_q
            level = 255 if ahead >= 256 else ahead
            level = (level * fade) // 255
            frame[i] = ((r * level) // 255, (g * level) // 255, (b * level) // 255)
        return frame

    if t < BOOT_T_HEART_END:
        u = (t - BOOT_T_SETTLE_END) % BOOT_HEART_PERIOD
        half = BOOT_HEART_PERIOD // 2
        p = u if u < half else BOOT_HEART_PERIOD - u
        level = (p * 255) // half
        base = cfg.ramp[0][1] if cfg.ramp else (0, 0, 0)
        colour = ((base[0] * level) // 255, (base[1] * level) // 255, (base[2] * level) // 255)
        for i in range(count):
            if bar_rank(i, cfg.sequence, count) == 0:
                frame[i] = colour
        return frame

    # Standby lap: the same lap the display's wait screen runs, in the ramp's own colours
    # on the dim ramp outline.
    u = (t - BOOT_T_HEART_END) % BOOT_LAP_PERIOD
    half = BOOT_LAP_PERIOD // 2
    p = u if u < half else BOOT_LAP_PERIOD - u
    pos_q = (p * last_rank * 256) // half
    start_rpm = cfg.ramp[0][0] if cfg.ramp else 0
    span_rpm = (cfg.full_rpm - start_rpm) if cfg.full_rpm > start_rpm else 0
    for i in range(count):
        rank = bar_rank(i, cfg.sequence, count)
        rank_q = rank * 256
        d_q = rank_q - pos_q if rank_q > pos_q else pos_q - rank_q
        frac_q = (rank * 65536) // (slots - 1) if slots > 1 else 0
        sample = start_rpm + ((span_rpm * frac_q) >> 16)
        r, g, b = ramp_color_at_rpm(_u16(sample), cfg.ramp)
        level = BOOT_LAP_BASE
        if d_q < BOOT_LAP_REACH_Q:
            head = 255 - (d_q * 255) // BOOT_LAP_REACH_Q
            if head > level:
                level = head
        frame[i] = ((r * level) // 255, (g * level) // 255, (b * level) // 255)
    return frame


def error_frame(now_ms: int, position: int, direction: int,
                led_count: int = DEFAULT_LED_COUNT) -> Tuple[List[RGB], int, int]:
    """Mirror of the scanner drawing in `updateErrorAnimation()`.

    Returns (frame, position, direction) so a caller that only wants the picture does not
    have to thread the animation state itself.
    """
    base = 20 + 30 * (1 if (now_ms // 100) % 10 > 5 else 0)
    frame: List[RGB] = [(0, 0, 0)] * led_count
    for index in range(led_count):
        distance = abs(index - position)
        if distance == 0:
            frame[index] = (255, 80, 40)
        elif distance <= 3:
            trail = 200 - distance * 50
            frame[index] = (trail, trail // 8, 0)
        else:
            frame[index] = (base, 0, 0)
    return frame, position, direction


def advance_scanner(now_ms: int, last_ms: int, position: int, direction: int,
                    led_count: int = DEFAULT_LED_COUNT) -> Tuple[int, int, int]:
    """The 30 ms step of `updateErrorAnimation()`. Returns (last_ms, position, direction)."""
    if now_ms - last_ms < 30:
        return last_ms, position, direction
    position += direction
    if position >= led_count - 1:
        position = led_count - 1
        direction = -1
    elif position == 0:
        direction = 1
    return now_ms, position, direction


def apply_brightness(frame: Sequence[RGB], brightness: int) -> List[RGB]:
    """What `show()` transmits after `setBrightness()`.

    The library stores `b + 1` and scales `(v * stored) >> 8`, with the whole scale step
    skipped when the stored value is 0 - which is what `b = 255` produces, so 255 is
    "no scaling" rather than "almost no scaling".
    """
    stored = (brightness + 1) & 0xFF
    if stored == 0:
        return [tuple(rgb) for rgb in frame]  # type: ignore[misc]
    return [((r * stored) >> 8, (g * stored) >> 8, (b * stored) >> 8)
            for r, g, b in frame]


def smooth_rpm(smoothed: float, reading: float) -> float:
    """Mirror of the asymmetric filter in `readCANMessages()`."""
    if smoothed == 0.0:
        return reading
    delta = _f32(reading - smoothed)
    abs_delta = -delta if delta < 0.0 else delta
    if abs_delta >= RPM_SNAP_DELTA:
        return reading
    alpha = RPM_ALPHA_RISING if delta >= 0.0 else RPM_ALPHA_FALLING
    return _f32(smoothed + _f32(alpha * delta))


# -- stateful engine ----------------------------------------------------------


@dataclass
class LedEngine:
    """Stateful mirror of `updateLEDs()` plus the state it reads.

    `frame()` is the whole of `updateLEDs()`: test pattern, enable, CAN state, error
    animation, shift light, idle, then the bar - in that order, because that order is
    the precedence the firmware documents in LED_REVAMP_PLAN.md §6.1.
    """

    cfg: LedConfig = field(default_factory=LedConfig)
    can_initialized: bool = True
    error_mode: bool = False
    rpm: int = 0
    smoothed_rpm: float = 0.0
    # `DEMO:<rpm>`: an explicit operator override. It outranks the fault patterns the same
    # way SELFTEST does, because the reason to use it is a bench with no bus to listen to.
    demo_rpm: Optional[int] = None
    self_test_mode: int = SELF_TEST_NONE
    self_test_started: int = 0
    boot_anim_active: bool = False
    boot_anim_started: int = 0
    boot_transition_active: bool = False
    boot_transition_started: int = 0
    # `lastEngineFrame`: when a 0x201 frame last landed. `None` = none has (the boot
    # animation then runs its full length unless a DEMO is forcing an rpm).
    last_engine_frame_ms: Optional[int] = None
    _scan_position: int = 0
    _scan_direction: int = 1
    _scan_last: int = 0

    # -- driving the thing ---------------------------------------------------

    def feed_rpm(self, reading: int) -> None:
        """Mirror of one 0x201 decode, including the smoothing filter."""
        self.smoothed_rpm = smooth_rpm(self.smoothed_rpm, float(reading))
        self.rpm = int(self.smoothed_rpm + 0.5)

    def set_rpm(self, rpm: int) -> None:
        """Jump the rpm filter straight to a value - what a slider drag should do."""
        self.rpm = int(rpm)
        self.smoothed_rpm = float(rpm)

    def start_self_test(self, mode: int, now_ms: int) -> None:
        self.self_test_mode = mode
        self.self_test_started = now_ms

    def _self_test_running(self, now_ms: int) -> bool:
        if self.self_test_mode == SELF_TEST_NONE:
            return False
        elapsed = now_ms - self.self_test_started
        limit = IDENTIFY_MS if self.self_test_mode == SELF_TEST_IDENTIFY else SELF_TEST_MS
        if elapsed > limit:
            self.self_test_mode = SELF_TEST_NONE
            return False
        return True

    def boot_live_data(self, now_ms: int) -> bool:
        """Mirror of `bootHasLiveData()`: a real reading is on hand.

        A running engine is the test - a fresh 0x201 *and* a non-zero rpm. 0x201 alone is
        not enough: it arrives at ignition-on with rpm 0, whose frame is the two-LED idle
        marker, so the animation ended within a second of power-on and the strip sat on
        its blue edges for the whole boot. A DEMO outranks it because that is how the bar
        is shown without a bus. A stamp of 0 is "no frame yet" (the stamp is a millis
        value that starts at zero), exactly as `lastEngineFrame` is in the firmware.
        """
        if self.demo_rpm is not None:
            return True
        return (self.can_initialized and bool(self.last_engine_frame_ms)
                and self.rpm > 0
                and (now_ms - self.last_engine_frame_ms) < BOOT_LIVE_WINDOW_MS)

    # -- the frame -----------------------------------------------------------

    def frame(self, now_ms: int) -> List[RGB]:
        cfg = self.cfg
        count = cfg.led_count

        if self._self_test_running(now_ms):
            return self_test_frame(now_ms - self.self_test_started,
                                   self.self_test_mode, count)

        # DEMO is an operator request, so it is evaluated before everything else: on a
        # bench with no CAN controller, or with the engine off and no 0x201, those patterns
        # would otherwise hide the very thing the command exists to show. It overwrites
        # `rpm`, exactly as the firmware overwrites `currentRPM`, so the boot family and
        # the shift light below still react to the demo value.
        if self.demo_rpm is not None:
            self.rpm = self.demo_rpm

        if self.boot_anim_active:
            elapsed = now_ms - self.boot_anim_started
            if elapsed < BOOT_ANIM_MS and not self.boot_live_data(now_ms):
                return boot_anim_frame(elapsed, cfg)
            self.boot_anim_active = False
            self.boot_transition_active = True
            self.boot_transition_started = now_ms
        if self.boot_transition_active:
            elapsed = now_ms - self.boot_transition_started
            if elapsed < BOOT_HANDOFF_MS:
                return boot_transition_frame(elapsed, self.rpm, cfg)
            self.boot_transition_active = False

        if not cfg.enabled:
            return [(0, 0, 0)] * count

        if not self.can_initialized and self.demo_rpm is None:
            return can_offline_frame(now_ms, count)

        if self.error_mode and self.demo_rpm is None:
            self._scan_last, self._scan_position, self._scan_direction = advance_scanner(
                now_ms, self._scan_last, self._scan_position, self._scan_direction, count)
            frame, _, _ = error_frame(now_ms, self._scan_position,
                                      self._scan_direction, count)
            return frame

        if cfg.shift_rpm != 0 and self.rpm >= cfg.shift_rpm:
            return shift_frame(now_ms, cfg)

        start_rpm = cfg.ramp[0][0] if cfg.ramp else 0
        if self.rpm == 0 and start_rpm == 0:
            return idle_frame(cfg.sequence, cfg.ramp[0][1] if cfg.ramp else (0, 0, 255),
                              count)
        # Mirror of the clamp in updateLEDs(): below the start RPM the bar holds its
        # shortest form - the first LED in the bottom stop's colour, the 0% mark.
        return render_bar(max(self.rpm, start_rpm), cfg)

    def shown(self, now_ms: int) -> List[RGB]:
        """The frame as transmitted: the same pixels after the brightness scale."""
        return apply_brightness(self.frame(now_ms), self.cfg.brightness)

    def describe(self, now_ms: int) -> dict:
        """The numbers behind the current frame, for the simulator's readouts."""
        cfg = self.cfg
        slots = bar_slots(cfg.sequence, cfg.led_count)
        start_rpm = cfg.ramp[0][0] if cfg.ramp else 0
        fill = fill_units(self.rpm, slots, cfg.full_rpm, start_rpm)
        span = max(1, cfg.full_rpm - start_rpm)
        shifting = cfg.shift_rpm != 0 and self.rpm >= cfg.shift_rpm
        return {
            "rpm": self.rpm,
            "smoothed": self.smoothed_rpm,
            "slots": slots,
            "fill": fill,
            "filled_units": int(fill),
            "fraction_of_full": max(0.0, min(1.0, (self.rpm - start_rpm) / span)),
            "tip_colour": ramp_color_at_rpm(min(max(self.rpm, start_rpm), cfg.full_rpm),
                                            cfg.ramp),
            "shifting": shifting,
            "sequence": SEQUENCE_NAMES.get(cfg.sequence, "?"),
            "mode": "wash" if cfg.color_mode else "gradient",
        }
