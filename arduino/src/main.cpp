/*
 * ============================================================================
 * MX5-Telemetry Single Arduino - Optimized CAN + LED Controller
 * ============================================================================
 * 
 * MAXIMUM PERFORMANCE single Arduino solution for Mazda Miata NC telemetry.
 * Combines CAN bus reading and LED strip control on a single Arduino Nano
 * for minimum latency and maximum responsiveness.
 * 
 * ADVANTAGES OVER DUAL ARDUINO:
 * âœ… Zero RPM data corruption (no serial link)
 * âœ… <1ms CAN-to-LED latency (was ~70ms with serial)
 * âœ… 100Hz LED update rate (was 10Hz)
 * âœ… Simpler wiring (no inter-Arduino connection)
 * âœ… Lower power consumption
 * 
 * OPTIMIZATIONS APPLIED:
 * 1. Hardware interrupt for CAN message reception (D2/INT0)
 * 2. Direct port manipulation for LED timing
 * 3. Inline LED update (no function call overhead)
 * 4. Minimal RAM usage with register variables
 * 5. Loop unrolling for critical paths
 * 6. Zero-copy CAN message parsing
 * 
 * LED SEQUENCES (configurable via serial):
 * 1. Center-Out (default): LEDs fill from both edges toward center
 * 2. Left-to-Right: LEDs fill from left to right (2x resolution)
 * 3. Right-to-Left: LEDs fill from right to left
 * 4. Center-In: LEDs fill from center outward to edges
 * 
 * HARDWARE:
 * - Arduino Nano V3.0 (ATmega328P, 16MHz, 5V logic)
 * - MCP2515 CAN Controller + TJA1050 (500 kbaud, 8MHz crystal)
 * - WS2812B LED Strip (20 LEDs)
 * - Optional: Brightness potentiometer on A6
 * - Optional: Haptic motor on D3
 * 
 * PINS:
 * - D2: MCP2515 INT (hardware interrupt - CRITICAL for performance)
 * - D3: Serial RX from Pi/ESP32 (SoftwareSerial for LED sequence commands)
 * - D4: Serial TX to Pi/ESP32 (SoftwareSerial - optional feedback)
 * - D5: WS2812B LED Data
 * - D10: MCP2515 CS (SPI)
 * - D11: MOSI (SPI)
 * - D12: MISO (SPI)
 * - D13: SCK (SPI)
 * - A6: Brightness potentiometer (optional)
 * 
 * VERSION: 1.1.0 - Added LED Sequence Selection with EEPROM persistence
 * DATE: December 16, 2025
 * LICENSE: MIT
 * ============================================================================
 */

#include <Arduino.h>
#include <SPI.h>
#include <mcp_can.h>
#include <Adafruit_NeoPixel.h>
#include <EEPROM.h>
#include <avr/wdt.h>

// ============================================================================
// CONFIGURATION - Tune these for your setup
// ============================================================================

// Pin definitions
#define CAN_CS_PIN          10      // MCP2515 Chip Select (SPI)
#define CAN_INT_PIN         2       // MCP2515 Interrupt (MUST be D2 for INT0)
#define LED_DATA_PIN        5       // WS2812B Data Pin
#define HAPTIC_PIN          6       // Haptic motor PWM (optional) - moved from D3
#define BRIGHTNESS_POT_PIN  A6      // Brightness potentiometer (optional)

// Serial communication pins (for LED sequence commands from Pi/ESP32)
#define SERIAL_RX_PIN       3       // Receive commands from Pi/ESP32
#define SERIAL_TX_PIN       4       // Send acknowledgments (optional)

// LED strip configuration  
#ifndef LED_COUNT
#define LED_COUNT           20      // Number of LEDs in strip
#endif

// Feature toggles - disable to save flash/RAM
#define ENABLE_HAPTIC       false   // Haptic motor feedback at redline
#define ENABLE_BRIGHTNESS   true    // Potentiometer brightness control
#define ENABLE_SERIAL_DEBUG false   // USB serial debugging (disable for production)
#define ENABLE_SERIAL_CMD   true    // Serial commands from Pi/ESP32 for LED sequence

// CAN bus configuration
#define CAN_SPEED           CAN_500KBPS  // MX-5 NC HS-CAN bus speed
#define CAN_CRYSTAL         MCP_8MHZ     // MCP2515 crystal frequency

// Mazda-specific CAN IDs (NC Miata 2006-2015)
#define MAZDA_RPM_CAN_ID    0x201   // Engine RPM broadcast ID (speed is in the same frame;
                                    // the strip only needs bytes 0-1, the Pi decodes the rest)

// RPM limits. The color zones themselves are no longer compile-time constants - they
// live in `rampStops[]`, which the Pi can replace at runtime (see RUNTIME COLOR RAMP).
// These two remain because they are limits, not preferences.
#define RPM_MAX             6800    // default rpm at which the strip is completely full
#define RPM_REDLINE         6800    // Trigger haptic pulse

// Timing configuration (microseconds for precision)
#define CAN_POLL_INTERVAL   2000    // Fallback poll every 2ms if an interrupt is missed
#define CAN_MAX_FRAMES      8       // Frames drained per pass before yielding to rendering
#define LED_UPDATE_INTERVAL 4000    // Repaint cadence between CAN frames (250Hz)
// The repaint cadence is what makes the prediction visible: at the old 10 ms the bar took
// one interpolated step between broadcasts, at 4 ms it sweeps. It costs only the render
// when nothing changed, because showIfChanged() drops identical frames.
#define BRIGHTNESS_INTERVAL 50000   // Read pot every 50ms (20Hz)
#define TIMEOUT_MS          3000    // Error mode if no CAN data for 3 seconds

// EEPROM addresses for persistent settings
#define EEPROM_MAGIC_ADDR   0       // Magic byte to check if EEPROM is initialized
#define EEPROM_SEQ_ADDR     1       // LED sequence setting (1 byte)
#define EEPROM_MAGIC_VALUE  0xA5    // Magic value to verify EEPROM is initialized

// ============================================================================
// LED SEQUENCE MODES
// ============================================================================
enum LEDSequence {
    SEQ_CENTER_OUT = 1,     // Default: Fill from edges toward center (mirrored)
    SEQ_LEFT_TO_RIGHT = 2,  // Fill left to right (double resolution)
    SEQ_RIGHT_TO_LEFT = 3,  // Fill right to left
    SEQ_CENTER_IN = 4,      // Fill from center outward to edges
    SEQ_COUNT = 4           // Total number of sequences
};

// ============================================================================
// GLOBAL OBJECTS & STATE
// ============================================================================

MCP_CAN canBus(CAN_CS_PIN);
Adafruit_NeoPixel strip(LED_COUNT, LED_DATA_PIN, NEO_GRB + NEO_KHZ800);

// ----------------------------------------------------------------------------
// Frame pacing
//
// strip.show() is the slow part of every update: on a 16 MHz AVR it pushes the
// whole strip out with interrupts disabled, so calling it when nothing changed
// costs latency and masks the CAN interrupt for no benefit. Every renderer writes
// into the pixel buffer and calls showIfChanged(), which compares against what was
// last transmitted and skips the transfer when the frame is identical.
// ----------------------------------------------------------------------------
static uint32_t lastShown[LED_COUNT] = {0};
static bool stripForceShow = true;   // set when brightness changes, which pixel values don't show

inline void showIfChanged() {
    bool changed = stripForceShow;
    stripForceShow = false;

    for (uint8_t i = 0; i < LED_COUNT; i++) {
        uint32_t c = strip.getPixelColor(i);
        if (c != lastShown[i]) {
            lastShown[i] = c;
            changed = true;
        }
    }

    if (changed) strip.show();
}

// Runtime color ramp. Declared up here because the serial command handler (below)
// rewrites it - the table used to be five `#define`s, which meant reflashing to change
// a color. The last stop doubles as the "full illumination" rpm.
struct RampStop {
    uint16_t rpm;
    uint8_t  r, g, b;
};

#define RAMP_STOP_COUNT 6

// Every stop sits on a face of the RGB cube (min channel 0), which is what "saturated"
// means for an 8-bit LED. That is not decoration: the bar's colour is interpolated between
// these stops in RGB, so a stop with a raised min channel is a stop the whole segment
// either side of it drifts through - which is how the previous green (50,215,130) and
// yellow (255,210,60) produced a bar that measured 50% saturation at 3300 rpm and read as
// washed out. With a zero channel on both ends of every segment, the interpolated colour
// keeps that channel at zero and the whole bar stays at 100%.
RampStop rampStops[RAMP_STOP_COUNT] = {
    {    0,   0,   0, 255 },   // idle - blue
    { 1400,   0, 220, 255 },   // pulling away - cyan
    { 2800,   0, 215,   0 },   // economical cruise - green
    { 4500, 255, 213,   0 },   // waking up - yellow
    { 5800, 255, 128,   0 },   // spirited - orange
    { 6800, 255,   0,   0 },   // redline - red
};

uint8_t  rampStopCount = RAMP_STOP_COUNT;
uint16_t rpmFull = 6800;          // rpm at which the strip is completely full
uint8_t  themeDim = 0;            // 0 = full brightness ramp, 1 = dark-mode (dimmed)

// Behavior the phone can change at runtime. These were compile-time constants, so
// changing any of them meant a reflash - and there was no way at all to switch the strip
// off, which is the first thing anyone wants when the LEDs are distracting at night.
bool     stripEnabled = true;     // false = strip dark; CAN decoding and settings untouched
uint8_t  colorMode    = 0;        // 0 = position (flowing ramp), 1 = rpm (one wash of color)
uint16_t shiftRpm     = 6300;     // 0 disables the shift light
uint8_t  shiftHz      = 8;        // flashes per second while shifting
uint8_t  shiftR = 255, shiftG = 0, shiftB = 0;

// Bench helpers: SELFTEST walks the strip a pixel at a time so a dead LED or a broken
// data line shows up as a gap, and IDENTIFY blinks the whole strip so you can tell which
// one you are editing. Both time out on their own, so a forgotten command cannot leave
// the strip stuck in a test pattern.
#define SELF_TEST_NONE      0
#define SELF_TEST_SWEEP     1
#define SELF_TEST_IDENTIFY  2
#define SELF_TEST_MS        4000UL
#define IDENTIFY_MS         3000UL
uint8_t  selfTestMode = SELF_TEST_NONE;
unsigned long selfTestStart = 0;

// ---------------------------------------------------------------------------
// Boot animation: power-on until the engine is actually reporting
//
// The strip has no configuration until the Pi has booted, and the Pi's config arrives
// long before the engine does: at ignition-on the Pi is up in ~35 s while 0x201 only
// starts once the car is awake. Ending the animation on the Pi's first serial line
// therefore left the strip sitting on its idle marker for the rest of the boot.
//
// So this runs a startup sequence for the same BOOT_ANIM_MS as the ESP32's own boot
// animation (UI_BOOT_ANIM_MS in display/src/ui_core/ui_core.cpp), with the same phase
// boundaries, and ends when there is a real reading to display - 0x201 arriving, which
// the Nano decodes itself - or when BOOT_ANIM_MS passes, whichever comes first. It then
// hands over to the live bar with drawBootTransition(). Frames are a pure function of
// the elapsed time; see drawBootAnimation().
//
// The score is shared with the round display (display/src/ui_core/ui_core.cpp, the
// BOOT_T_* constants there): the same ignite at 0.9 s, the same orbit/comet, the same
// flash at 9.9 s, a fill that starts at 10.5 s and ends at 26.4 s, the lock at 27.0 s,
// the settle to 29.0 s and the intro proper ending at 32.0 s (the ESP's "READY"). The
// LED then keeps going for a 10 s coda - the standby lap - which mirrors the comet that
// laps the dial on the display's wait screen, so the two panels stay one show.
// ---------------------------------------------------------------------------
#define BOOT_ANIM_MS        42000UL
#define BOOT_T_IGNITE_END     900UL   // glow blooms from the centre, then dims out
#define BOOT_T_COMET_END     9900UL   // a comet spins centre <-> edge (the Miata turntable)
#define BOOT_COMET_PERIOD    2000UL   // one there-and-back
#define BOOT_COMET_REACH_Q    640UL   // 2.5 LEDs of glow either side of the core
#define BOOT_T_PULSE_END    10500UL   // one flash across the whole strip
#define BOOT_T_FILL_END     26400UL   // the ramp fills the bar centre-out (the sweep)
#define BOOT_T_HOLD_END     27000UL   // holds at full (the lock)
#define BOOT_T_SETTLE_END   29000UL   // fades out
#define BOOT_T_HEART_END    32000UL   // the intro proper ends here (the ESP's READY)
#define BOOT_HEART_PERIOD    1000UL   // a slow heartbeat in the bottom ramp colour
#define BOOT_LAP_PERIOD      3400UL   // one lap of the standby comet (BOOT_COMET_MS on the display)
#define BOOT_LAP_REACH_Q      900UL   // 3.5 LEDs of glow either side of its head
#define BOOT_LAP_BASE          26     // dim ramp outline the lap runs along
#define BOOT_HANDOFF_MS       900UL   // animation -> live bar transition
#define BOOT_LIVE_WINDOW_MS  1000UL   // an engine frame this recent counts as "the engine is talking"
#define BOOT_COOL_R           110     // "system" colour for the ignition / comet / pulse
#define BOOT_COOL_G           190
#define BOOT_COOL_B           255
bool     bootAnimActive = true;
unsigned long bootAnimStart = 0;
bool     bootTransitionActive = false;
unsigned long bootTransitionStart = 0;

// Use USB Serial for commands from Pi
#if ENABLE_SERIAL_CMD
#define cmdSerial Serial
#endif

// State variables - volatile for interrupt safety
volatile uint16_t g_rpm = 0;
volatile uint8_t g_canDataReceived = 0;  // Flag set by interrupt

// Non-volatile state
uint16_t currentRPM = 0;
float smoothedRPM = 0.0f;  // Exponential moving average for smooth transitions
uint8_t currentBrightness = 255;
bool potEnabled = true;   // false once the app sets a brightness: the pot would fight it
bool errorMode = false;
bool canInitialized = false;

// RPM smoothing configuration - asymmetric + snap for maximum responsiveness.
// Rising revs track the engine one-to-one (no lag at the shift point); falling
// revs keep a light filter so the strip does not trail pixels when the throttle
// closes. Large deltas snap instantly.
#define RPM_SNAP_DELTA     250     // RPM jump that bypasses the filter entirely
#define RPM_ALPHA_RISING   1.00f   // Throttle-on: no filtering at all
#define RPM_ALPHA_FALLING  0.75f   // Lift-off: light settle, still quick
#define DIM_SCALE          170     // dark-mode brightness, 170/255 of full

// How far ahead the bar may be drawn from the last two engine samples.
//
// The ECU broadcasts 0x201 far slower than the strip can repaint, so holding the last
// reading makes the bar a staircase of one step per broadcast. Carrying the slope forward
// turns that into continuous motion, and since the bar otherwise lags by about half a
// period on average, that much lead cancels it.
//
// The horizon is *one measured sample period*, not this number: predicting for less than
// the inter-sample gap leaves the bar frozen at the end of every period, which reads as a
// stutter followed by a jump. RPM_EXTRAPOLATE_MS is only the ceiling, and RPM_MAX_SLOPE is
// the second bound, so a shift or a stalled link cannot send the bar somewhere the engine
// never was. 0 disables prediction and the bar simply holds the last reading.
//
// 60, not 40: the ceiling has to be at or above the real broadcast period, and the 50 Hz
// figure the old value was chosen against came from a bench model. 60 ms covers down to
// 16 Hz; the measured `PER=` field in the STATUS line says whether this car needs more.
#define RPM_EXTRAPOLATE_MS 60      // ceiling on the horizon, in ms

// Bars faster than this are not an engine: it caps how far the prediction may run.
#define RPM_MAX_SLOPE      20      // rpm per millisecond (20,000 rpm per second)

// A sample gap this short is quantisation, not a rate; this long means the link stalled.
#define RPM_MIN_SAMPLE_GAP 4
#define RPM_MAX_SAMPLE_GAP 100

static uint16_t rpmLast = 0;          // most recent filtered sample
static uint16_t rpmPrev = 0;          // the one before it, for the slope
static unsigned long rpmLastMs = 0;
static unsigned long rpmPrevMs = 0;
static bool rpmHaveHistory = false;

// LED sequence setting (persisted in EEPROM)
uint8_t ledSequence = SEQ_CENTER_OUT;  // Default: center-out (mirrored)

// Last RPM actually painted onto the strip. updateLEDs() runs after every CAN
// read, but the bar can only change when the RPM does; this lets it skip the
// per-LED maths entirely otherwise.
static uint16_t lastRenderedRPM = 0xFFFF;

// Serial command buffer
#if ENABLE_SERIAL_CMD
// 128, not 32: a full RAMP: line is six "<rpm>:<rrggbb>" pairs, which is ~76 characters,
// and the old 32-byte buffer silently truncated it. The parser then saw a partial ramp
// and accepted a two-stop table ending at 1400 rpm - which looked like a working command
// and quietly capped the strip at 1400 rpm.
char cmdBuffer[128];
uint8_t cmdIndex = 0;
unsigned long lastCmdByteMs = 0;

// True while a command line is arriving, so the strip can hold its repaint.
//
// strip.show() clocks 20 LEDs out with interrupts disabled for ~0.6 ms, and the AVR's
// USART buffers only two bytes. A CFG:/RAMP: line is 60+ bytes, i.e. ~6 ms of wire
// time at 115200 - longer than the gap between repaints at 250 Hz - so a repaint
// during a line costs whole characters, and the corrupted line is ignored (or answered
// ERR:RAMP). That is how the Pi's config burst left the strip on its default blue ramp.
// Holding the paint while bytes are in flight costs at most one frame.
//
// A partial line is only "in flight" while bytes keep arriving: a line that lost its
// newline must not freeze the strip.
inline bool serialLineInFlight() {
    if (cmdSerial.available() > 0) return true;
    return cmdIndex > 0 && (millis() - lastCmdByteMs) < 30;
}
#else
inline bool serialLineInFlight() { return false; }
#endif

// Bench override: `DEMO:<rpm>` forces the RPM the strip renders, `DEMO:OFF` clears it.
//
// This exists so the strip can be validated with the engine off. The alternative -
// transmitting a synthetic 0x201 frame - would put fake RPM and speed on the car's bus
// where the cluster, ABS and transmission controllers can read it, which is not
// something a diagnostic should ever do. The override only changes what the LED code
// draws; CAN decoding is untouched, and it clears itself after a minute so a forgotten
// command cannot leave a fake tachometer behind.
bool demoForced = false;
uint16_t demoRPM = 0;
unsigned long demoExpiresAt = 0;
#define DEMO_TIMEOUT_MS 60000UL

// CAN diagnostics reported in the STATUS line
unsigned long lastCanIdSeen = 0;
uint16_t frameCount = 0;         // wraps every ~65k frames; only the 1 Hz delta is used

// Latency evidence, reported in the STATUS line once a second.
//
// These exist because the strip "feels laggy" is not a measurement. `PER` is the
// measured 0x201 inter-arrival period - the floor under every other latency in the
// chain - and `LAG` is the worst loop iteration in the last second, which is where
// a blocking Serial write or a slow render would show up. Together they separate
// "the ECU is slow", "the loop is blocked" and "it is just 10 coarse ranks".
unsigned long enginePeriodSum = 0;   // microseconds, summed over the last second
uint16_t enginePeriodCount = 0;
unsigned long maxLoopMicros = 0;     // worst loop iteration since the last STATUS

// Timing
unsigned long lastCANPoll = 0;
unsigned long lastLEDUpdate = 0;
unsigned long lastBrightnessRead = 0;
unsigned long lastCANData = 0;
unsigned long lastEngineFrame = 0;   // last 0x201, which is what the timeout watches
unsigned long prevEngineMicros = 0;  // previous 0x201 arrival, for the reported period

// Animation state for error mode
uint8_t errorScanPosition = 0;
int8_t errorScanDirection = 1;
unsigned long lastErrorAnimation = 0;

// Error display debounce - only show error after continuous timeout
bool displayErrorMode = false;  // Actually show error animation
unsigned long errorStartTime = 0;  // When error condition started
#define ERROR_DEBOUNCE_MS 3000  // 3 seconds before showing error animation

// ---------------------------------------------------------------------------
// Persistent LED configuration
//
// The ramp, brightness and dim flag used to vanish on every power cycle because only
// the fill sequence was stored. They now live in EEPROM behind a magic byte and a CRC,
// so a half-written block (brown-out while saving) is rejected and the firmware keeps
// its compiled-in defaults instead of showing garbage.
//
// EEPROM is rated ~100k writes and is only written on an explicit CFG:save, so dragging
// a brightness slider on the phone cannot wear it out.
// ---------------------------------------------------------------------------
// The magic value is also the layout version. It is bumped whenever the block changes
// shape, so a block written by an older firmware is rejected outright rather than being
// read with the wrong offsets.
#define EEPROM_CFG_MAGIC_ADDR   2
#define EEPROM_CFG_MAGIC_VALUE  0x5B
#define EEPROM_CFG_ADDR         3
#define EEPROM_CFG_STOP_BYTES   5                       // rpm lo, rpm hi, r, g, b
#define EEPROM_CFG_EXT_ADDR     (EEPROM_CFG_ADDR + 5 + RAMP_STOP_COUNT * EEPROM_CFG_STOP_BYTES)
#define EEPROM_CFG_EXT_BYTES    8                       // en, mode, shift lo/hi, hz, scol rgb
#define EEPROM_CFG_BODY_BYTES   (5 + RAMP_STOP_COUNT * EEPROM_CFG_STOP_BYTES \
                                 + EEPROM_CFG_EXT_BYTES)  // 5 header + 30 stops + 8
#define EEPROM_CFG_CRC_ADDR     (EEPROM_CFG_ADDR + EEPROM_CFG_BODY_BYTES)

void saveLedConfig();
bool loadLedConfig();

// ============================================================================
// FORWARD DECLARATIONS
// ============================================================================

void updateErrorAnimation();
void drawBootAnimation(unsigned long t);
void drawBootTransition(unsigned long t, uint16_t rpm);
void loadSettingsFromEEPROM();
void saveSettingsToEEPROM();
void handleSerialCommands();
void setLEDSequence(uint8_t seq);

// ============================================================================
// CAN INTERRUPT HANDLER - Triggered on MCP2515 INT pin falling edge
// ============================================================================
// This ISR is called when MCP2515 has a message ready. We just set a flag
// and read the message in the main loop to avoid SPI in interrupt context.
// ============================================================================

void canInterrupt() {
    g_canDataReceived = 1;
}

// ============================================================================
// EEPROM FUNCTIONS - Persist LED sequence setting across power cycles
// ============================================================================

void loadSettingsFromEEPROM() {
    // Check if EEPROM has been initialized
    if (EEPROM.read(EEPROM_MAGIC_ADDR) != EEPROM_MAGIC_VALUE) {
        // First boot - initialize with defaults
        EEPROM.write(EEPROM_MAGIC_ADDR, EEPROM_MAGIC_VALUE);
        EEPROM.write(EEPROM_SEQ_ADDR, SEQ_CENTER_OUT);
        ledSequence = SEQ_CENTER_OUT;
        #if ENABLE_SERIAL_DEBUG
        Serial.println(F("EEPROM init: defaults"));
        #endif
    } else {
        // Load saved sequence
        uint8_t savedSeq = EEPROM.read(EEPROM_SEQ_ADDR);
        if (savedSeq >= 1 && savedSeq <= SEQ_COUNT) {
            ledSequence = savedSeq;
        } else {
            ledSequence = SEQ_CENTER_OUT;
        }
        #if ENABLE_SERIAL_DEBUG
        Serial.print(F("EEPROM load: seq="));
        Serial.println(ledSequence);
        #endif
    }
}

void saveSettingsToEEPROM() {
    // Only write if value changed (EEPROM has limited write cycles)
    if (EEPROM.read(EEPROM_SEQ_ADDR) != ledSequence) {
        EEPROM.write(EEPROM_SEQ_ADDR, ledSequence);
        #if ENABLE_SERIAL_DEBUG
        Serial.print(F("EEPROM save: seq="));
        Serial.println(ledSequence);
        #endif
    }
}

void saveLedConfig() {
    uint8_t crc = 0;
    EEPROM.update(EEPROM_CFG_ADDR + 0, rampStopCount);   crc ^= rampStopCount;
    EEPROM.update(EEPROM_CFG_ADDR + 1, themeDim);        crc ^= themeDim;
    EEPROM.update(EEPROM_CFG_ADDR + 2, currentBrightness); crc ^= currentBrightness;
    EEPROM.update(EEPROM_CFG_ADDR + 3, lowByte(rpmFull));  crc ^= lowByte(rpmFull);
    EEPROM.update(EEPROM_CFG_ADDR + 4, highByte(rpmFull)); crc ^= highByte(rpmFull);

    for (uint8_t i = 0; i < RAMP_STOP_COUNT; i++) {
        const uint8_t base = EEPROM_CFG_ADDR + 5 + i * EEPROM_CFG_STOP_BYTES;
        const uint8_t vals[EEPROM_CFG_STOP_BYTES] = {
            lowByte(rampStops[i].rpm), highByte(rampStops[i].rpm),
            rampStops[i].r, rampStops[i].g, rampStops[i].b
        };
        for (uint8_t k = 0; k < EEPROM_CFG_STOP_BYTES; k++) {
            EEPROM.update(base + k, vals[k]);
            crc ^= vals[k];
        }
    }

    const uint8_t ext[EEPROM_CFG_EXT_BYTES] = {
        (uint8_t)(stripEnabled ? 1 : 0), colorMode,
        lowByte(shiftRpm), highByte(shiftRpm),
        shiftHz, shiftR, shiftG, shiftB
    };
    for (uint8_t k = 0; k < EEPROM_CFG_EXT_BYTES; k++) {
        EEPROM.update(EEPROM_CFG_EXT_ADDR + k, ext[k]);
        crc ^= ext[k];
    }

    EEPROM.update(EEPROM_CFG_CRC_ADDR, crc);
    EEPROM.update(EEPROM_CFG_MAGIC_ADDR, EEPROM_CFG_MAGIC_VALUE);
}

bool loadLedConfig() {
    if (EEPROM.read(EEPROM_CFG_MAGIC_ADDR) != EEPROM_CFG_MAGIC_VALUE) {
        return false;   // never saved
    }

    uint8_t crc = 0;
    for (uint8_t a = EEPROM_CFG_ADDR; a < EEPROM_CFG_CRC_ADDR; a++) {
        crc ^= EEPROM.read(a);
    }
    if (crc != EEPROM.read(EEPROM_CFG_CRC_ADDR)) {
        return false;   // torn or corrupted write
    }

    const uint8_t count = EEPROM.read(EEPROM_CFG_ADDR + 0);
    if (count < 2 || count > RAMP_STOP_COUNT) return false;

    const uint16_t full = (uint16_t)EEPROM.read(EEPROM_CFG_ADDR + 3)
                        | ((uint16_t)EEPROM.read(EEPROM_CFG_ADDR + 4) << 8);
    if (full < 2000 || full > 8000) return false;

    const uint16_t shift = (uint16_t)EEPROM.read(EEPROM_CFG_EXT_ADDR + 2)
                         | ((uint16_t)EEPROM.read(EEPROM_CFG_EXT_ADDR + 3) << 8);
    if (shift != 0 && (shift < 2000 || shift > 8000)) return false;
    const uint8_t hz = EEPROM.read(EEPROM_CFG_EXT_ADDR + 4);
    if (hz < 2 || hz > 15) return false;

    // Everything checks out, so commit. Validation happens before any assignment so a
    // rejected block cannot leave the live configuration half-updated.
    rampStopCount = count;
    themeDim = EEPROM.read(EEPROM_CFG_ADDR + 1) ? 1 : 0;
    currentBrightness = EEPROM.read(EEPROM_CFG_ADDR + 2);
    rpmFull = full;
    stripEnabled = EEPROM.read(EEPROM_CFG_EXT_ADDR + 0) != 0;
    colorMode = EEPROM.read(EEPROM_CFG_EXT_ADDR + 1) ? 1 : 0;
    shiftRpm = shift;
    shiftHz = hz;
    shiftR = EEPROM.read(EEPROM_CFG_EXT_ADDR + 5);
    shiftG = EEPROM.read(EEPROM_CFG_EXT_ADDR + 6);
    shiftB = EEPROM.read(EEPROM_CFG_EXT_ADDR + 7);
    for (uint8_t i = 0; i < RAMP_STOP_COUNT; i++) {
        const uint8_t base = EEPROM_CFG_ADDR + 5 + i * EEPROM_CFG_STOP_BYTES;
        rampStops[i].rpm = (uint16_t)EEPROM.read(base)
                         | ((uint16_t)EEPROM.read(base + 1) << 8);
        rampStops[i].r = EEPROM.read(base + 2);
        rampStops[i].g = EEPROM.read(base + 3);
        rampStops[i].b = EEPROM.read(base + 4);
    }
    return true;
}

// Print the live configuration so the Pi (or a person with a terminal) can see exactly
// what the strip is using, including whether it survived a power cycle.
inline void printHex2(uint8_t value) {
    if (value < 0x10) cmdSerial.print('0');
    cmdSerial.print(value, HEX);
}

void printLedConfig() {
    cmdSerial.print(F("CFG:seq="));
    cmdSerial.print(ledSequence);
    cmdSerial.print(F(",full="));
    cmdSerial.print(rpmFull);
    cmdSerial.print(F(",start="));
    cmdSerial.print(rampStops[0].rpm);
    cmdSerial.print(F(",dim="));
    cmdSerial.print(themeDim);
    cmdSerial.print(F(",bright="));
    cmdSerial.print(currentBrightness);
    cmdSerial.print(F(",stops="));
    cmdSerial.print(rampStopCount);
    cmdSerial.print(F(",ramp="));
    for (uint8_t i = 0; i < rampStopCount; i++) {
        if (i) cmdSerial.print(',');
        cmdSerial.print(rampStops[i].rpm);
        cmdSerial.print(':');
        printHex2(rampStops[i].r);
        printHex2(rampStops[i].g);
        printHex2(rampStops[i].b);
    }
    cmdSerial.print(F(",en="));
    cmdSerial.print(stripEnabled ? 1 : 0);
    cmdSerial.print(F(",mode="));
    cmdSerial.print(colorMode);
    cmdSerial.print(F(",shift="));
    cmdSerial.print(shiftRpm);
    cmdSerial.print(F(",hz="));
    cmdSerial.print(shiftHz);
    cmdSerial.print(F(",scol="));
    printHex2(shiftR);
    printHex2(shiftG);
    printHex2(shiftB);
    cmdSerial.println();
}

void setLEDSequence(uint8_t seq) {
    if (seq >= 1 && seq <= SEQ_COUNT) {
        ledSequence = seq;
        // The whole strip is laid out differently, so repaint from scratch even if
        // the RPM has not changed.
        lastRenderedRPM = 0xFFFF;
        saveSettingsToEEPROM();
        
        #if ENABLE_SERIAL_CMD
        // Send acknowledgment
        cmdSerial.print(F("OK:SEQ:"));
        cmdSerial.println(ledSequence);
        #endif
        
        #if ENABLE_SERIAL_DEBUG
        Serial.print(F("Seq changed: "));
        Serial.println(ledSequence);
        #endif
    }
}

// ============================================================================
// SERIAL COMMAND HANDLER - Process commands from Pi/ESP32
// ============================================================================
// Protocol:
//   SEQ:1  - Set LED sequence to Center-Out (default)
//   SEQ:2  - Set LED sequence to Left-to-Right (2x resolution)
//   SEQ:3  - Set LED sequence to Right-to-Left
//   SEQ:4  - Set LED sequence to Center-In
//   SEQ?   - Query current sequence (responds with SEQ:n)
// ============================================================================

#if ENABLE_SERIAL_CMD
void handleSerialCommands() {
    while (cmdSerial.available()) {
        lastCmdByteMs = millis();
        char c = cmdSerial.read();
        
        if (c == '\n' || c == '\r') {
            if (cmdIndex > 0) {
                cmdBuffer[cmdIndex] = '\0';
                
                // Parse command
                if (strncmp(cmdBuffer, "SEQ:", 4) == 0) {
                    // Set sequence: SEQ:1, SEQ:2, etc.
                    int seq = atoi(cmdBuffer + 4);
                    setLEDSequence(seq);
                }
                else if (strcmp(cmdBuffer, "SEQ?") == 0) {
                    // Query current sequence
                    cmdSerial.print(F("SEQ:"));
                    cmdSerial.println(ledSequence);
                }
                else if (strcmp(cmdBuffer, "PING") == 0) {
                    // Health check
                    cmdSerial.println(F("PONG"));
                }
                else if (strncmp(cmdBuffer, "RAMP:", 5) == 0) {
                    // RAMP:<rpm>:<rrggbb>,<rpm>:<rrggbb>,...  (first stop = start, last = "full")
                    // Parsed into a staging table and copied in only once the whole line has
                    // been accepted: writing straight into rampStops[] meant a malformed
                    // command left the live ramp partly rewritten, a mixture of old and new
                    // that no command ever asked for.
                    RampStop staged[RAMP_STOP_COUNT];
                    uint8_t count = 0;
                    // True only while the line ends exactly at a stop boundary. A payload
                    // cut short (a dropped byte on the serial link) used to be accepted as
                    // the stops that happened to arrive first: the six-stop ramp became a
                    // legal two-stop table ending at 1400 rpm, which capped the strip at
                    // 1400 and coloured it from the wrong stops.
                    bool complete = false;
                    char* p = cmdBuffer + 5;
                    while (*p && count < RAMP_STOP_COUNT) {
                        uint16_t rpm = 0;
                        while (*p >= '0' && *p <= '9') { rpm = (uint16_t)(rpm * 10 + (*p - '0')); p++; }
                        if (*p != ':') break;
                        p++;
                        uint32_t rgb = 0;
                        uint8_t digits = 0;
                        while (digits < 6 && *p) {
                            char c = *p;
                            uint8_t v;
                            if (c >= '0' && c <= '9')      v = (uint8_t)(c - '0');
                            else if (c >= 'A' && c <= 'F') v = (uint8_t)(c - 'A' + 10);
                            else if (c >= 'a' && c <= 'f') v = (uint8_t)(c - 'a' + 10);
                            else break;
                            rgb = (rgb << 4) | v;
                            p++;
                            digits++;
                        }
                        if (digits != 6) break;
                        staged[count].rpm = rpm;
                        staged[count].r = (uint8_t)(rgb >> 16);
                        staged[count].g = (uint8_t)(rgb >> 8);
                        staged[count].b = (uint8_t)rgb;
                        count++;
                        if (*p == ',') {
                            p++;
                            complete = (*p == '\0');
                        } else {
                            complete = (*p == '\0');
                            break;
                        }
                    }
                    if (count >= RAMP_STOP_COUNT && *p != '\0') complete = false;
                    if (complete && count >= 2) {
                        for (uint8_t i = 0; i < count; i++) {
                            rampStops[i] = staged[i];
                        }
                        rampStopCount = count;
                        rpmFull = rampStops[count - 1].rpm;
                        lastRenderedRPM = 0xFFFF;   // force a repaint
                        cmdSerial.println(F("OK:RAMP"));
                    } else {
                        cmdSerial.println(F("ERR:RAMP"));
                    }
                }
                else if (strncmp(cmdBuffer, "CFG:", 4) == 0) {
                    // CFG:bright=<0-255>,theme=<0|1>,full=<rpm>
                    char* p = cmdBuffer + 4;
                    while (*p) {
                        if (strncmp(p, "bright=", 7) == 0) {
                            int v = atoi(p + 7);
                            if (v < 0) v = 0;
                            if (v > 255) v = 255;
                            currentBrightness = (uint8_t)v;
                            strip.setBrightness(currentBrightness);
                            potEnabled = false;      // app owns brightness now
                            stripForceShow = true;
                        } else if (strncmp(p, "theme=", 6) == 0) {
                            themeDim = (atoi(p + 6) != 0) ? 1 : 0;
                            lastRenderedRPM = 0xFFFF;
                        } else if (strncmp(p, "full=", 5) == 0) {
                            int v = atoi(p + 5);
                            if (v < 2000) v = 2000;
                            if (v > 8000) v = 8000;
                            rpmFull = (uint16_t)v;
                            if (rampStops[0].rpm > rpmFull) rampStops[0].rpm = rpmFull;
                            lastRenderedRPM = 0xFFFF;
                        } else if (strncmp(p, "start=", 6) == 0) {
                            int v = atoi(p + 6);
                            if (v < 0) v = 0;
                            if (v > 8000) v = 8000;
                            if (v > (int)rpmFull) v = (int)rpmFull;
                            rampStops[0].rpm = (uint16_t)v;
                            lastRenderedRPM = 0xFFFF;
                        } else if (strncmp(p, "pot=", 4) == 0) {
                            potEnabled = (atoi(p + 4) != 0);
                        } else if (strncmp(p, "en=", 3) == 0) {
                            stripEnabled = (atoi(p + 3) != 0);
                            lastRenderedRPM = 0xFFFF;
                        } else if (strncmp(p, "mode=", 5) == 0) {
                            colorMode = (atoi(p + 5) != 0) ? 1 : 0;
                            lastRenderedRPM = 0xFFFF;
                        } else if (strncmp(p, "shift=", 6) == 0) {
                            int v = atoi(p + 6);
                            if (v != 0 && v < 2000) v = 2000;
                            if (v > 8000) v = 8000;
                            shiftRpm = (uint16_t)v;
                            lastRenderedRPM = 0xFFFF;
                        } else if (strncmp(p, "hz=", 3) == 0) {
                            int v = atoi(p + 3);
                            if (v < 2) v = 2;
                            if (v > 15) v = 15;
                            shiftHz = (uint8_t)v;
                        } else if (strncmp(p, "scol=", 5) == 0) {
                            uint32_t rgb = 0;
                            uint8_t digits = 0;
                            char* q = p + 5;
                            while (digits < 6 && *q) {
                                char c = *q;
                                uint8_t d;
                                if (c >= '0' && c <= '9')      d = (uint8_t)(c - '0');
                                else if (c >= 'A' && c <= 'F') d = (uint8_t)(c - 'A' + 10);
                                else if (c >= 'a' && c <= 'f') d = (uint8_t)(c - 'a' + 10);
                                else break;
                                rgb = (rgb << 4) | d;
                                q++;
                                digits++;
                            }
                            if (digits == 6) {
                                shiftR = (uint8_t)(rgb >> 16);
                                shiftG = (uint8_t)(rgb >> 8);
                                shiftB = (uint8_t)rgb;
                                lastRenderedRPM = 0xFFFF;
                            }
                        } else if (strncmp(p, "save", 4) == 0) {
                            // Explicit, not automatic: a brightness slider drag must not
                            // burn EEPROM write cycles.
                            saveLedConfig();
                            cmdSerial.println(F("OK:SAVE"));
                        } else if (strncmp(p, "reset", 5) == 0) {
                            // Soft reboot, so a save can be proved to survive one.
                            cmdSerial.println(F("OK:RESET"));
                            cmdSerial.flush();
                            delay(50);
                            wdt_enable(WDTO_15MS);
                            for (;;) { }
                        }
                        char* comma = strchr(p, ',');
                        if (!comma) break;
                        p = comma + 1;
                    }
                    cmdSerial.println(F("OK:CFG"));
                }
                else if (strcmp(cmdBuffer, "CFG?") == 0) {
                    printLedConfig();
                }
                else if (strncmp(cmdBuffer, "DEMO:", 5) == 0) {
                    // Bench override, see demoForced. "DEMO:OFF" hands control back to CAN.
                    if (strcmp(cmdBuffer + 5, "OFF") == 0) {
                        demoForced = false;
                        cmdSerial.println(F("OK:DEMO_OFF"));
                    } else {
                        uint16_t rpm = (uint16_t)atoi(cmdBuffer + 5);
                        if (rpm > RPM_MAX) rpm = RPM_MAX;
                        demoRPM = rpm;
                        demoForced = true;
                        demoExpiresAt = millis() + DEMO_TIMEOUT_MS;
                        cmdSerial.print(F("OK:DEMO:"));
                        cmdSerial.println(demoRPM);
                    }
                }
                else if (strcmp(cmdBuffer, "SELFTEST") == 0) {
                    selfTestMode = SELF_TEST_SWEEP;
                    selfTestStart = millis();
                    cmdSerial.println(F("OK:SELFTEST"));
                }
                else if (strcmp(cmdBuffer, "IDENTIFY") == 0) {
                    selfTestMode = SELF_TEST_IDENTIFY;
                    selfTestStart = millis();
                    cmdSerial.println(F("OK:IDENTIFY"));
                }
                
                cmdIndex = 0;
            }
        } else if (cmdIndex < sizeof(cmdBuffer) - 1) {
            cmdBuffer[cmdIndex++] = c;
        }
    }
}
#endif

// ============================================================================
// CAN BUS FUNCTIONS
// ============================================================================

bool initCAN() {
    #if ENABLE_SERIAL_DEBUG
    Serial.print(F("CAN init... "));
    #endif
    
    if (canBus.begin(MCP_ANY, CAN_SPEED, CAN_CRYSTAL) != CAN_OK) {
        #if ENABLE_SERIAL_DEBUG
        Serial.println(F("FAIL"));
        #endif
        return false;
    }
    
    // Set masks to accept all messages (no filtering)
    canBus.init_Mask(0, 0, 0x00000000);
    canBus.init_Mask(1, 0, 0x00000000);
    
    // LISTEN-ONLY mode: Does NOT send ACKs or any data on the CAN bus
    // The car's ECU and other modules already ACK each other - we just eavesdrop
    canBus.setMode(MCP_LISTENONLY);
    
    // Attach hardware interrupt for message reception.
    //
    // INPUT_PULLUP, not INPUT: the MCP2515's INT output is open drain, so without a
    // pull-up the line floats whenever it is not actively driven low. A module with a
    // 10k resistor on board works either way; one without would leave the interrupt
    // never firing, and the strip would quietly fall back to polling - working, but a
    // poll interval behind the bus on every frame.
    pinMode(CAN_INT_PIN, INPUT_PULLUP);
    attachInterrupt(digitalPinToInterrupt(CAN_INT_PIN), canInterrupt, FALLING);
    
    #if ENABLE_SERIAL_DEBUG
    Serial.println(F("OK"));
    #endif
    
    return true;
}

// Fast inline CAN message reading - optimized for RPM extraction
inline void readCANMessages() {
    unsigned long rxId;
    uint8_t len;
    uint8_t rxBuf[8];

    // Read what is there, but no more than this per pass. Draining without a bound would
    // let a stuck flag (or a pathological burst) starve the renderer and the serial port;
    // stopping early re-raises the flag instead, so the rest is picked up on the next
    // iteration with a frame painted in between.
    uint8_t drained = 0;
    while (drained < CAN_MAX_FRAMES && canBus.checkReceive() == CAN_MSGAVAIL) {
        drained++;
        if (canBus.readMsgBuf(&rxId, &len, rxBuf) == CAN_OK) {
            // Any valid CAN message received - clear ALL error flags
            lastCANData = millis();
            errorMode = false;
            displayErrorMode = false;  // Immediately stop error animation

            // Diagnostics: which ids and how many frames actually reach the controller.
            // A strip that stays blue because its own CAN link is silent looks identical
            // to one that is being told "0 rpm", and these two numbers are the difference.
            lastCanIdSeen = rxId & 0x7FFFFFFF;
            frameCount++;

            // Parse Mazda RPM message (ID 0x201)
            // Format: bytes 0-1 = RPM * 4 (big endian)
            // Mask out extended ID flag (bit 31) for comparison
            unsigned long canId = rxId & 0x7FFFFFFF;
            if (canId == MAZDA_RPM_CAN_ID && len >= 2) {
                uint16_t rawRPM = ((uint16_t)rxBuf[0] << 8) | rxBuf[1];
                uint16_t instantRPM = rawRPM >> 2;  // Divide by 4 using bit shift
                
                // Asymmetric adaptive smoothing: track rising RPM fast (so the
                // tach sweeps up instantly when you open the throttle), settle
                // falling RPM smoothly, and snap straight to the reading on big
                // deltas (gear changes). Equivalent to an EMA but the alpha is
                // chosen per-sample based on direction and magnitude.
                if (smoothedRPM == 0.0f) {
                    smoothedRPM = instantRPM;  // Initialize on first reading
                } else {
                    float delta = (float)instantRPM - smoothedRPM;
                    float absDelta = delta < 0.0f ? -delta : delta;

                    if (absDelta >= RPM_SNAP_DELTA) {
                        // Gear change / hard throttle stab - zero lag
                        smoothedRPM = instantRPM;
                    } else {
                        float alpha = (delta >= 0.0f) ? RPM_ALPHA_RISING : RPM_ALPHA_FALLING;
                        smoothedRPM += alpha * delta;
                    }
                }
                
                currentRPM = (uint16_t)(smoothedRPM + 0.5f);  // Round to nearest integer

                // Keep one step of history so updateLEDs() can carry the slope forward
                // between broadcasts. Timestamped here, where the sample actually lands.
                rpmPrev = rpmLast;
                rpmPrevMs = rpmLastMs;
                rpmLast = currentRPM;
                rpmLastMs = millis();
                if (rpmPrevMs) {
                    rpmHaveHistory = true;
                }

                // Timed by the *engine* frame, not by any frame: the strip's job is to
                // mirror the engine, and a bus that is alive with 0x201 missing is the
                // failure the error pattern exists for. The Pi's captured telemetry shows
                // 0x201 arriving at ignition-on with rpm 0, so an engine-off car still
                // reads as healthy.
                lastEngineFrame = millis();

                // Measured broadcast period. This is the floor under the whole chain -
                // the strip cannot be fresher than the ECU's frame rate - so it is
                // reported rather than assumed. A gap over 250 ms is a stall, not a
                // period, and would poison the average.
                const unsigned long engineNow = micros();
                if (prevEngineMicros != 0) {
                    const unsigned long period = engineNow - prevEngineMicros;
                    if (period > 0 && period < 250000UL && enginePeriodCount < 0xFFFF) {
                        enginePeriodSum += period;
                        enginePeriodCount++;
                    }
                }
                prevEngineMicros = engineNow;
            }
        }
    }

    // Stopped early: there is more waiting, so ask for another pass rather than letting
    // these frames age behind a repaint.
    if (drained == CAN_MAX_FRAMES) {
        g_canDataReceived = 1;
    }

    // Do not clear g_canDataReceived here: it is cleared before the drain in loop(), so a
    // frame arriving mid-drain still leaves the flag set for the next pass.
}

// ============================================================================
// LED FUNCTIONS - Highly optimized for speed
// ============================================================================

// Fast RGB color set without function call overhead
#define SET_LED(idx, r, g, b) strip.setPixelColor(idx, strip.Color(r, g, b))
#define CLEAR_LED(idx) strip.setPixelColor(idx, 0)

// RUNTIME COLOR RAMP
// ============================================================================
// The ramp used to be five `#define`s compiled into the color maths, so changing a
// zone meant reflashing. It is now a small table (rpm, color) that the Pi can replace
// at runtime, which is what lets the strip follow the phone's theme, or a hand-picked
// set of colors, without a rebuild. The last stop is also the "full illumination" rpm.

inline void rampColorAtRpm(uint16_t rpm, uint8_t* r, uint8_t* g, uint8_t* b) {
    if (rpm <= rampStops[0].rpm) {
        *r = rampStops[0].r; *g = rampStops[0].g; *b = rampStops[0].b;
        return;
    }
    for (uint8_t i = 1; i < rampStopCount; i++) {
        if (rpm > rampStops[i].rpm) continue;
        const RampStop& a = rampStops[i - 1];
        const RampStop& z = rampStops[i];
        uint16_t span = z.rpm - a.rpm;
        // Fixed point, not float: this runs once per LED per repaint on a 16 MHz AVR with
        // no FPU, where every float multiply is a call into avr-libc's software routines.
        // `t` is how far the rpm sits between the two stops, in 1/65536ths. Scaled by
        // 65535 rather than shifted by 16: a full-span t would otherwise come out as
        // 65536 and wrap to zero in the uint16, snapping the last stop back to the one
        // before it.
        uint16_t t = span
                     ? (uint16_t)((((uint32_t)(rpm - a.rpm) * 65535UL) + (span >> 1)) / span)
                     : 65535;
        // Interpolate in the colour domain so the value is never negative and the +half
        // is a plain round-to-nearest: (a + (z - a) * t), rounded.
        *r = (uint8_t)(((int32_t)a.r * 65536L
                        + (int32_t)((int16_t)z.r - (int16_t)a.r) * (int32_t)t + 32768L) >> 16);
        *g = (uint8_t)(((int32_t)a.g * 65536L
                        + (int32_t)((int16_t)z.g - (int16_t)a.g) * (int32_t)t + 32768L) >> 16);
        *b = (uint8_t)(((int32_t)a.b * 65536L
                        + (int32_t)((int16_t)z.b - (int16_t)a.b) * (int32_t)t + 32768L) >> 16);
        return;
    }
    *r = rampStops[rampStopCount - 1].r;
    *g = rampStops[rampStopCount - 1].g;
    *b = rampStops[rampStopCount - 1].b;
}

// Where this LED sits along the current fill direction, in LED slots from the root.
// Mirrored sequences have two LEDs per rank, so the "length" is half the strip.
inline uint8_t barRank(uint8_t index) {
    const uint8_t half = LED_COUNT / 2;
    switch (ledSequence) {
        case SEQ_LEFT_TO_RIGHT: return index;
        case SEQ_RIGHT_TO_LEFT: return (LED_COUNT - 1) - index;
        case SEQ_CENTER_IN:     return (index < half) ? (uint8_t)(half - 1 - index)
                                                      : (uint8_t)(index - half);
        case SEQ_CENTER_OUT:
        default:                return (index < half) ? index
                                                      : (uint8_t)((LED_COUNT - 1) - index);
    }
}

inline uint8_t barSlots() {
    return (ledSequence == SEQ_LEFT_TO_RIGHT || ledSequence == SEQ_RIGHT_TO_LEFT)
           ? (uint8_t)LED_COUNT : (uint8_t)(LED_COUNT / 2);
}

// Where the bar should be drawn *now*, which is not always where the engine last was.
//
// Pure function of the sample history so it can be compared against the port directly.
// Returns `last` whenever predicting is unsafe: no history, a stalled or absurd sample gap,
// a sample already older than the horizon, or a slope beyond what an engine can do.
inline uint16_t predictRPM(unsigned long now_ms, uint16_t last, uint16_t prev,
                           unsigned long last_ms, unsigned long prev_ms, bool have_history) {
    #if RPM_EXTRAPOLATE_MS <= 0
    (void)now_ms; (void)prev; (void)last_ms; (void)prev_ms; (void)have_history;
    return last;
    #else
    if (!have_history || now_ms < last_ms) {
        return last;
    }
    const unsigned long sample_gap = last_ms - prev_ms;
    if (sample_gap < RPM_MIN_SAMPLE_GAP || sample_gap > RPM_MAX_SAMPLE_GAP) {
        return last;                       // too close to trust, or the link stalled
    }
    // One period of lead, never more: short of it the bar stalls at the end of every
    // period, longer than it and the lead outlives the evidence.
    unsigned long horizon = sample_gap;
    if (horizon > (unsigned long)RPM_EXTRAPOLATE_MS) {
        horizon = (unsigned long)RPM_EXTRAPOLATE_MS;
    }
    const unsigned long gap = now_ms - last_ms;
    if (gap > horizon) {
        return last;                       // stale: hold, do not run away
    }
    // rpm per millisecond, in 1/16ths so the integer division does not round it to zero.
    int32_t slope16 = ((int32_t)last - (int32_t)prev) * 16L / (int32_t)sample_gap;
    const int32_t limit16 = RPM_MAX_SLOPE * 16L;
    if (slope16 > limit16) slope16 = limit16;
    if (slope16 < -limit16) slope16 = -limit16;

    int32_t predicted = (int32_t)last + (slope16 * (int32_t)gap) / 16L;
    if (predicted < 0) predicted = 0;
    if (predicted > (int32_t)rpmFull) predicted = (int32_t)rpmFull;
    return (uint16_t)predicted;
    #endif
}

// The bar's length for an rpm at or above the start, in 1/256ths of an LED: 256 (one
// LED) at the start RPM up to `slots` at Full at. Fixed point for the same reason as
// rampColorAtRpm() - this is the hot loop.
inline uint16_t barFillQ(uint16_t rpm) {
    const uint16_t rpmStart = rampStops[0].rpm;
    const uint8_t slots = barSlots();
    if (rpmStart >= rpmFull) return (uint16_t)((uint16_t)slots * 256);
    const uint16_t step = (slots > 1) ? (uint16_t)(slots - 1) : 0;
    if (rpm > rpmFull) rpm = rpmFull;
    return (uint16_t)(256UL + ((uint32_t)(rpm - rpmStart) * step * 256UL)
                              / (uint16_t)(rpmFull - rpmStart));
}

// Render the bar at a fill length rather than at an rpm.
//
// `rpm` still decides the colours (each lit LED samples its share of it); `fill_q` is how
// long the bar is, so the boot hand-off can grow it from the 0% mark to the live length.
// `tip_hot` (0 = off) mixes the leading LED toward white - the transition's "the reading
// is arriving" edge.
inline void renderBarFill(uint16_t rpm, uint16_t fill_q, uint8_t tip_hot) {
    const uint16_t rpmStart = rampStops[0].rpm;
    const uint8_t full = (uint8_t)(fill_q >> 8);
    const uint8_t frac_q = (uint8_t)(fill_q & 0xFF);
    // Distance from the root of the bar to its tip, in 1/256ths of an LED.
    const uint16_t span_q = (fill_q > 256) ? (uint16_t)(fill_q - 256) : 256;
    // Dark mode is 170/255 of full brightness, folded into the per-LED gain below so the
    // loop divides once per LED instead of once per channel.
    const uint8_t theme_scale = themeDim ? DIM_SCALE : 255;

    for (uint8_t i = 0; i < LED_COUNT; i++) {
        uint8_t rank = barRank(i);
        uint8_t level;                      // 0-255, where 255 is a fully lit LED

        if (rank < full) {
            level = 255;
        } else if (rank == full && frac_q >= 13) {   // the 0.05-of-an-LED gate
            level = frac_q;
        } else {
            CLEAR_LED(i);
            continue;
        }

        // This LED's position along the lit bar, 0-65535 (65536 at the very tip, so the
        // leading LED samples the present rpm exactly). A rank can exceed the span when the
        // tip is fractional, so it is clamped: past the tip there is no colour to find.
        uint32_t p_q = ((uint32_t)rank << 24) / span_q;
        if (p_q > 65536UL) p_q = 65536UL;

        uint8_t r, g, b;
        // Position mode samples each LED's share of the current rpm *above the start*,
        // so the gradient always spans Start RPM -> Full at across the lit bar (with
        // start 0 this is the original p_q * rpm). Rpm mode paints the whole bar the
        // color of the present rpm - the legacy look, one wash instead of a gradient.
        const uint16_t sample = colorMode
            ? rpm
            : (uint16_t)(rpmStart + (((uint32_t)p_q * (uint32_t)(rpm - rpmStart)) >> 16));
        rampColorAtRpm(sample, &r, &g, &b);
        if (tip_hot && rank == full) {
            r = (uint8_t)(r + (((uint16_t)(255 - r) * tip_hot) >> 8));
            g = (uint8_t)(g + (((uint16_t)(255 - g) * tip_hot) >> 8));
            b = (uint8_t)(b + (((uint16_t)(255 - b) * tip_hot) >> 8));
        }

        const uint8_t gain = (uint8_t)(((uint16_t)level * theme_scale) / 255);
        SET_LED(i,
                (uint8_t)(((uint16_t)r * gain + 127) / 255),
                (uint8_t)(((uint16_t)g * gain + 127) / 255),
                (uint8_t)(((uint16_t)b * gain + 127) / 255));
    }
    showIfChanged();
}

// The hand-off: the boot animation resolves into the live bar.
//
// The bar grows out of the 0% mark to the length the engine is asking for, in the live
// colours, behind a white-hot leading edge that cools as it goes. The last frame is
// pixel-identical to renderBar()'s first frame, so production takes over invisibly.
void drawBootTransition(unsigned long t, uint16_t rpm) {
    const uint16_t rpmStart = rampStops[0].rpm;
    uint16_t target = rpm;
    if (target < rpmStart) target = rpmStart;
    if (rpmStart >= rpmFull) target = rpmStart;
    else if (target > rpmFull) target = rpmFull;

    // Ease-out cubic over 1024 steps: out of the mark quickly, settling on the reading.
    uint32_t p = (uint32_t)t * 1024UL / BOOT_HANDOFF_MS;
    if (p > 1024UL) p = 1024UL;
    const uint32_t back = 1024UL - p;
    const uint32_t q = 1024UL - ((back * back * back) >> 20);    // 0 .. 1024

    const uint16_t target_fill = barFillQ(target);
    const uint16_t fill_q = (uint16_t)(256UL
        + ((uint32_t)(target_fill - 256UL) * q + 512UL) / 1024UL);
    const uint8_t tip_hot = (uint8_t)(255UL - (255UL * q) / 1024UL);
    renderBarFill(target, fill_q, tip_hot);
}

// Draw the bar for `rpm`.
//
// Color is sampled from each LED's *share of the current rpm*, not from a fixed
// position on the strip. That is the difference between a static rainbow that grows and
// a ramp that flows: the tip is always the color of the present rpm, the root stays at
// the bottom of the ramp, and every LED in between shifts continuously as the engine
// revs. It also removes the old single-frame jump when the leading edge crossed a zone.
inline void renderBar(uint16_t rpm) {
    // The first ramp stop is the start RPM: the first LED lights at exactly that engine
    // speed and nothing is lit below it. updateLEDs() clamps anything below the start to
    // the start itself, so a slow engine shows that single LED rather than a dark strip;
    // this function keeps the honest "nothing below the start" contract for a direct call.
    // Keeping the value in rampStops[0] means the ramp payload, EEPROM block and
    // simulator all carry it without a second field.
    const uint16_t rpmStart = rampStops[0].rpm;
    if (rpmStart >= rpmFull) {
        if (rpm < rpmStart) {
            strip.clear();
            showIfChanged();
            return;
        }
        rpm = rpmStart;
    } else {
        if (rpm < rpmStart) {
            strip.clear();
            showIfChanged();
            return;
        }
        if (rpm > rpmFull) rpm = rpmFull;
    }
    renderBarFill(rpm, barFillQ(rpm), 0);
}

// CAN-offline pattern: two edge pixels blinking orange once a second.
//
// This exists because "the CAN controller never came up" used to look *exactly* like a
// healthy engine at 0 rpm: both ended in a two-pixel idle state, and the build
// ships with serial debug off, so nothing anywhere said which one it was. Diagnosing
// "the strip is always blue" then means guessing at wiring instead of reading the strip.
inline void drawCanOffline() {
    bool on = ((millis() / 500) & 1) != 0;
    strip.clear();
    if (on) {
        SET_LED(0, 255, 80, 0);
        SET_LED(LED_COUNT - 1, 255, 80, 0);
    }
    showIfChanged();
}

// Bench test patterns, driven by SELFTEST and IDENTIFY. Returns false when the pattern
// has finished, so updateLEDs() falls back to the normal renderer.
inline bool drawSelfTest(unsigned long now) {
    const unsigned long elapsed = now - selfTestStart;

    if (selfTestMode == SELF_TEST_IDENTIFY) {
        if (elapsed > IDENTIFY_MS) {
            selfTestMode = SELF_TEST_NONE;
            lastRenderedRPM = 0xFFFF;
            return false;
        }
        bool on = ((elapsed / 125) & 1) == 0;
        for (uint8_t i = 0; i < LED_COUNT; i++) {
            if (on) SET_LED(i, 255, 0, 255); else CLEAR_LED(i);
        }
        showIfChanged();
        return true;
    }

    // Sweep: fill in white one pixel at a time. A pixel that never lights is a dead LED or
    // a broken data line, which is the one thing no amount of config can work around.
    if (elapsed > SELF_TEST_MS) {
        selfTestMode = SELF_TEST_NONE;
        lastRenderedRPM = 0xFFFF;
        return false;
    }
    const uint8_t lit = (uint8_t)((elapsed * LED_COUNT) / SELF_TEST_MS) + 1;
    for (uint8_t i = 0; i < LED_COUNT; i++) {
        if (i < lit) SET_LED(i, 255, 255, 255); else CLEAR_LED(i);
    }
    showIfChanged();
    return true;
}

// Is there a real reading to display yet?
//
// A running engine, not just a bus: 0x201 arrives the moment the ignition is on, with rpm
// 0 at ACC, and the bar's frame for rpm 0 is the two-LED idle marker - which read as "the
// animation was skipped and the strip is stuck on its blue edges for the whole boot".
// The strip has nothing to show until the engine is turning, so that is the test: a fresh
// 0x201 *and* a non-zero rpm. A bench DEMO is live by definition - it is the only way to
// see the bar without a bus.
inline bool bootHasLiveData() {
    if (demoForced) return true;
    return canInitialized && lastEngineFrame != 0
           && currentRPM > 0
           && (millis() - lastEngineFrame) < BOOT_LIVE_WINDOW_MS;
}

// Main LED update - inline for maximum speed
inline void updateLEDs() {
    // Test patterns outrank everything: they are only ever running because someone asked
    // for them, including when the strip is switched off.
    if (selfTestMode != SELF_TEST_NONE && drawSelfTest(millis())) {
        return;
    }

    // Bench override: the strip renders this RPM instead of the engine's. It only
    // changes what is drawn - CAN decoding above is untouched - and it self-clears so a
    // forgotten command cannot leave a fake tachometer on the strip. Applied before the
    // boot family so a DEMO ends the animation on the frame of the rpm it is showing,
    // not on the 0 rpm the engine is actually at.
    if (demoForced) {
        if (millis() > demoExpiresAt) {
            demoForced = false;
            lastRenderedRPM = 0xFFFF;   // hand the strip back to whatever is really there
        } else {
            currentRPM = demoRPM;
        }
    }

    // Boot animation: what the strip shows from power-on until the engine is reporting
    // (or BOOT_ANIM_MS passes, whichever comes first). Then the hand-off: the bar grows
    // out of the 0% mark to the live reading, and its last frame is the frame the normal
    // renderer draws next, so the change is invisible. A full repaint is forced at each
    // step so nothing from the previous frames survives.
    if (bootAnimActive) {
        const unsigned long t = millis() - bootAnimStart;
        if (t < BOOT_ANIM_MS && !bootHasLiveData()) {
            drawBootAnimation(t);
            lastRenderedRPM = 0xFFFF;
            return;
        }
        bootAnimActive = false;
        bootTransitionActive = true;
        bootTransitionStart = millis();
        lastRenderedRPM = 0xFFFF;
    }
    if (bootTransitionActive) {
        const unsigned long t = millis() - bootTransitionStart;
        if (t < BOOT_HANDOFF_MS) {
            drawBootTransition(t, currentRPM);
            lastRenderedRPM = 0xFFFF;
            return;
        }
        bootTransitionActive = false;
        lastRenderedRPM = 0xFFFF;
    }

    // Switched off from the phone. The strip is cleared once (showIfChanged() then sees no
    // difference) and re-enabling forces a full repaint through lastRenderedRPM.
    if (!stripEnabled) {
        strip.clear();
        lastRenderedRPM = 0xFFFF;
        showIfChanged();
        return;
    }

    // Checked before the error animation: a controller that never initialized is a
    // different fault from a bus that went quiet, and they get different patterns. Both
    // yield to the bench override above, which exists precisely for the case where there
    // is no bus to listen to.
    if (!canInitialized && !demoForced) {
        drawCanOffline();
        return;
    }


    if (displayErrorMode && !demoForced) {
        updateErrorAnimation();
        // Force a repaint when error mode ends: the scanner pattern must not be
        // mistaken for "already rendered this RPM".
        lastRenderedRPM = 0xFFFF;
        return;
    }

    // Recomputing 20 LED colors is not free on a 16 MHz AVR, and this runs after
    // every CAN read - which happens at the frame rate, not at the LED rate. The
    // bar can only change when the drawn RPM changes, so that is the gate - and the
    // drawn RPM is the predicted one, so the gate has to watch that rather than the
    // sample. The shift light is the exception: it flashes with time, not with rpm, so it
    // must repaint regardless.
    const bool shifting = shiftRpm != 0 && currentRPM >= shiftRpm;
    uint16_t paintRPM = shifting
        ? currentRPM
        : predictRPM(millis(), currentRPM, rpmPrev, rpmLastMs, rpmPrevMs, rpmHaveHistory);
    // Below the configured start RPM the bar is not dark: it holds its shortest form -
    // the first LED of the fill, in the bottom stop's colour, the 0% mark. That is
    // exactly what renderBar() draws *at* the start RPM, so the bar is simply clamped
    // there: an unlit strip reads as switched off, not as "below the start".
    const uint16_t rampStart = rampStops[0].rpm;
    if (rampStart > 0 && paintRPM < rampStart) {
        paintRPM = rampStart;
    }
    if (paintRPM == lastRenderedRPM && !stripForceShow && !shifting) {
        return;
    }
    lastRenderedRPM = paintRPM;

    // Shift light: the whole strip flashes the configured color at the configured rate.
    if (shifting) {
        const uint16_t halfPeriod = 500 / (shiftHz ? shiftHz : 1);
        const bool on = ((millis() / halfPeriod) & 1) == 0;
        for (uint8_t i = 0; i < LED_COUNT; i++) {
            if (on) SET_LED(i, shiftR, shiftG, shiftB); else CLEAR_LED(i);
        }
        showIfChanged();
        return;
    }
    
    // Below the configured start RPM the bar has already been clamped to the start, so
    // this branch is only about a start of 0: the original idle marker, RPM = 0 showing
    // one LED per sequence in the bottom stop's color - it is the first stop of the
    // ramp, not a fixed blue, so an all-red ramp shows red at idle instead of blue pixels.
    if (rampStart == 0 && currentRPM == 0) {
        strip.clear();
        const uint8_t idleR = rampStops[0].r;
        const uint8_t idleG = rampStops[0].g;
        const uint8_t idleB = rampStops[0].b;
        switch (ledSequence) {
            case SEQ_LEFT_TO_RIGHT:
                SET_LED(0, idleR, idleG, idleB);  // Left edge only
                break;
            case SEQ_RIGHT_TO_LEFT:
                SET_LED(LED_COUNT - 1, idleR, idleG, idleB);  // Right edge only
                break;
            case SEQ_CENTER_IN:
                SET_LED(LED_COUNT / 2, idleR, idleG, idleB);  // Center only
                break;
            case SEQ_CENTER_OUT:
            default:
                SET_LED(0, idleR, idleG, idleB);
                SET_LED(LED_COUNT - 1, idleR, idleG, idleB);  // Both edges
                break;
        }
        showIfChanged();
        return;
    }
    
    // Dispatch to the shared renderer. The four sequences only differ in the order the
    // LEDs fill, which barRank() encodes, so there is one code path for color and fill.
    renderBar(paintRPM);
    
    // Haptic feedback at redline
    #if ENABLE_HAPTIC
    // Blocking on purpose before the CAN path was interrupt-driven. It is left as-is
    // because the motor is not fitted, but a 50 ms stall now costs the bar a repaint and
    // several frames of staleness: make this non-blocking before switching it on.
    if (currentRPM >= RPM_REDLINE) {
        static unsigned long lastHapticPulse = 0;
        if (millis() - lastHapticPulse >= 500) {
            analogWrite(HAPTIC_PIN, 128);
            delay(50);
            analogWrite(HAPTIC_PIN, 0);
            lastHapticPulse = millis();
        }
    }
    #endif
}

// Error animation - Cylon scanner effect
void updateErrorAnimation() {
    unsigned long now = millis();
    
    // Update scanner position every 30ms
    if (now - lastErrorAnimation >= 30) {
        lastErrorAnimation = now;
        errorScanPosition += errorScanDirection;
        
        if (errorScanPosition >= LED_COUNT - 1) {
            errorScanPosition = LED_COUNT - 1;
            errorScanDirection = -1;
        } else if (errorScanPosition == 0) {
            errorScanDirection = 1;
        }
    }
    
    // Pulsing background
    uint8_t baseBrightness = 20 + 30 * ((now / 100) % 10 > 5 ? 1 : 0);
    
    // Draw scanner
    for (uint8_t i = 0; i < LED_COUNT; i++) {
        uint8_t dist = abs((int8_t)i - (int8_t)errorScanPosition);
        
        if (dist == 0) {
            SET_LED(i, 255, 80, 40);  // Scanner head - bright
        } else if (dist <= 3) {
            uint8_t trail = 200 - (dist * 50);
            SET_LED(i, trail, trail / 8, 0);  // Trail
        } else {
            SET_LED(i, baseBrightness, 0, 0);  // Background pulse
        }
    }
    
    strip.show();
}

// ============================================================================
// BRIGHTNESS CONTROL (Optional)
// ============================================================================

#if ENABLE_BRIGHTNESS
inline void updateBrightness() {
    // Once the app has taken ownership of brightness, stop reading the pot: it is
    // unconnected on this build (the pin floats), so it would otherwise fight the app
    // with a random value.
    if (!potEnabled) return;
    
    // Read potentiometer and invert (clockwise = brighter)
    int potValue = 1023 - analogRead(BRIGHTNESS_POT_PIN);
    uint8_t newBrightness = potValue >> 2;  // 0-1023 â†’ 0-255
    
    // Only update if changed significantly (avoid flicker)
    if (abs((int16_t)newBrightness - (int16_t)currentBrightness) > 2) {
        currentBrightness = newBrightness;
        strip.setBrightness(currentBrightness);
        stripForceShow = true;   // pixel values are unchanged, but the output is not
    }
}
#endif

// ============================================================================
// BOOT ANIMATION
// ============================================================================
//
// One frame at elapsed time t (0 .. BOOT_ANIM_MS - 1), pure in t for a given configuration
// so the simulator can seek it and parity can compare every pixel:
//     ignite -> comet -> pulse -> fill (the ramp) -> hold -> settle -> heartbeat
//     -> standby lap.
// Uses the same barRank()/barSlots() geometry as the real bar, so the sequence fills the
// strip the way the selected sequence does.
void drawBootAnimation(unsigned long t) {
    strip.clear();
    const uint8_t slots = barSlots();
    const uint8_t last_rank = (slots > 1) ? (uint8_t)(slots - 1) : 1;

    if (t < BOOT_T_IGNITE_END) {
        // A glow blooms from the centre outward, then dims out.
        const uint32_t full_q = (uint32_t)last_rank * 256UL;
        const uint32_t radius_q = (t < 700UL) ? (uint32_t)t * full_q / 700UL : full_q;
        const uint8_t level = (t < 700UL) ? 255
            : (uint8_t)((BOOT_T_IGNITE_END - t) * 255UL / (BOOT_T_IGNITE_END - 700UL));
        for (uint8_t i = 0; i < LED_COUNT; i++) {
            if ((uint32_t)barRank(i) * 256UL <= radius_q) {
                SET_LED(i, (uint8_t)((uint16_t)BOOT_COOL_R * level / 255),
                           (uint8_t)((uint16_t)BOOT_COOL_G * level / 255),
                           (uint8_t)((uint16_t)BOOT_COOL_B * level / 255));
            }
        }
        showIfChanged();
        return;
    }

    if (t < BOOT_T_COMET_END) {
        // A bright core with a short glow either side sweeps centre -> edge -> centre.
        const uint32_t u = (t - BOOT_T_IGNITE_END) % BOOT_COMET_PERIOD;
        const uint32_t half = BOOT_COMET_PERIOD / 2;
        const uint32_t p = (u < half) ? u : BOOT_COMET_PERIOD - u;
        const uint32_t pos_q = p * ((uint32_t)last_rank * 256UL) / half;
        for (uint8_t i = 0; i < LED_COUNT; i++) {
            const uint32_t rank_q = (uint32_t)barRank(i) * 256UL;
            const uint32_t d_q = (rank_q > pos_q) ? rank_q - pos_q : pos_q - rank_q;
            if (d_q < BOOT_COMET_REACH_Q) {
                const uint8_t level = (uint8_t)(255UL - d_q * 255UL / BOOT_COMET_REACH_Q);
                SET_LED(i, (uint8_t)((uint16_t)BOOT_COOL_R * level / 255),
                           (uint8_t)((uint16_t)BOOT_COOL_G * level / 255),
                           (uint8_t)((uint16_t)BOOT_COOL_B * level / 255));
            }
        }
        showIfChanged();
        return;
    }

    if (t < BOOT_T_PULSE_END) {
        // One flash across the whole strip.
        const uint32_t u = t - BOOT_T_COMET_END;
        const uint8_t level = (uint8_t)(((u < 300UL) ? u : (600UL - u)) * 255UL / 300UL);
        for (uint8_t i = 0; i < LED_COUNT; i++) {
            SET_LED(i, (uint8_t)((uint16_t)BOOT_COOL_R * level / 255),
                       (uint8_t)((uint16_t)BOOT_COOL_G * level / 255),
                       (uint8_t)((uint16_t)BOOT_COOL_B * level / 255));
        }
        showIfChanged();
        return;
    }

    if (t < BOOT_T_SETTLE_END) {
        // The configured ramp sweeps the bar in centre-out, holds at full, then fades.
        uint32_t fill_q;
        uint8_t fade = 255;
        if (t < BOOT_T_FILL_END) {
            fill_q = 256UL + (uint32_t)(t - BOOT_T_PULSE_END)
                     * ((uint32_t)slots * 256UL - 256UL)
                     / (BOOT_T_FILL_END - BOOT_T_PULSE_END);
        } else {
            fill_q = (uint32_t)slots * 256UL;
            if (t >= BOOT_T_HOLD_END) {
                fade = (uint8_t)((BOOT_T_SETTLE_END - t) * 255UL
                                 / (BOOT_T_SETTLE_END - BOOT_T_HOLD_END));
            }
        }
        const uint16_t start_rpm = rampStops[0].rpm;
        const uint16_t span_rpm = (rpmFull > start_rpm) ? (uint16_t)(rpmFull - start_rpm) : 0;
        for (uint8_t i = 0; i < LED_COUNT; i++) {
            const uint8_t rank = barRank(i);
            const uint32_t rank_q = (uint32_t)rank * 256UL;
            if (rank_q + 128UL >= fill_q) continue;
            const uint32_t frac_q = (slots > 1) ? ((uint32_t)rank * 65536UL) / (slots - 1) : 0;
            const uint16_t sample = (uint16_t)(start_rpm + (((uint32_t)span_rpm * frac_q) >> 16));
            uint8_t r, g, b;
            rampColorAtRpm(sample, &r, &g, &b);
            const uint32_t ahead = fill_q - rank_q;
            uint16_t level = (ahead >= 256UL) ? 255 : (uint16_t)ahead;
            level = (uint16_t)(level * fade / 255);
            SET_LED(i, (uint8_t)((uint16_t)r * level / 255),
                       (uint8_t)((uint16_t)g * level / 255),
                       (uint8_t)((uint16_t)b * level / 255));
        }
        showIfChanged();
        return;
    }

    if (t < BOOT_T_HEART_END) {
        // Heartbeat: the bottom ramp colour breathes on the centre LED(s).
        const uint32_t u = (t - BOOT_T_SETTLE_END) % BOOT_HEART_PERIOD;
        const uint32_t half = BOOT_HEART_PERIOD / 2;
        const uint32_t p = (u < half) ? u : BOOT_HEART_PERIOD - u;
        const uint8_t level = (uint8_t)(p * 255UL / half);
        for (uint8_t i = 0; i < LED_COUNT; i++) {
            if (barRank(i) == 0) {
                SET_LED(i, (uint8_t)((uint16_t)rampStops[0].r * level / 255),
                           (uint8_t)((uint16_t)rampStops[0].g * level / 255),
                           (uint8_t)((uint16_t)rampStops[0].b * level / 255));
            }
        }
        showIfChanged();
        return;
    }

    // Standby lap (BOOT_T_HEART_END .. BOOT_ANIM_MS): the intro is over and the strip is
    // waiting for the engine, exactly as the round display's wait screen is. That screen
    // keeps a comet lapping the dial every BOOT_COMET_MS; this is the same lap on the bar,
    // in the ramp's own colours on the dim ramp outline - so the two panels stay one show
    // until the engine speaks.
    {
        const uint32_t u = (t - BOOT_T_HEART_END) % BOOT_LAP_PERIOD;
        const uint32_t half = BOOT_LAP_PERIOD / 2;
        const uint32_t p = (u < half) ? u : BOOT_LAP_PERIOD - u;
        const uint32_t pos_q = p * ((uint32_t)last_rank * 256UL) / half;
        const uint16_t start_rpm = rampStops[0].rpm;
        const uint16_t span_rpm = (rpmFull > start_rpm) ? (uint16_t)(rpmFull - start_rpm) : 0;
        for (uint8_t i = 0; i < LED_COUNT; i++) {
            const uint8_t rank = barRank(i);
            const uint32_t rank_q = (uint32_t)rank * 256UL;
            const uint32_t d_q = (rank_q > pos_q) ? rank_q - pos_q : pos_q - rank_q;
            const uint32_t frac_q = (slots > 1) ? ((uint32_t)rank * 65536UL) / (slots - 1) : 0;
            const uint16_t sample = (uint16_t)(start_rpm + (((uint32_t)span_rpm * frac_q) >> 16));
            uint8_t r, g, b;
            rampColorAtRpm(sample, &r, &g, &b);
            uint16_t level = BOOT_LAP_BASE;
            if (d_q < BOOT_LAP_REACH_Q) {
                const uint16_t head = (uint16_t)(255UL - d_q * 255UL / BOOT_LAP_REACH_Q);
                if (head > level) level = head;
            }
            SET_LED(i, (uint8_t)((uint16_t)r * level / 255),
                       (uint8_t)((uint16_t)g * level / 255),
                       (uint8_t)((uint16_t)b * level / 255));
        }
        showIfChanged();
    }
}

// ============================================================================
// SETUP
// ============================================================================

void setup() {
    #if ENABLE_SERIAL_DEBUG
    Serial.begin(115200);
    Serial.println(F("MX5-Single v1.1"));
    #elif ENABLE_SERIAL_CMD
    // Commands from the Pi, and the once-a-second `STATUS:` line back to it.
    //
    // 115200, not 9600. The STATUS line is ~130 bytes; at 9600 baud that is ~135 ms
    // of wire time, and the AVR's 64-byte TX ring means `print()` inside loop()
    // blocks for roughly 50 ms of every second - a visible hitch in the LED
    // output, once a second, that nothing in the latency model accounted for.
    // The bootloader already uploads at this rate on this board, so the link is
    // proven at 115200. The Pi opens the same port at the same rate.
    Serial.begin(115200);
    #endif
    
    // Clear any watchdog reset flag left by CFG:reset, and make sure the watchdog is off:
    // the bootloader does not always clear WDRF, and an armed watchdog would reboot the
    // strip mid-drive.
    MCUSR = 0;
    wdt_disable();
    
    // Load LED sequence from EEPROM
    loadSettingsFromEEPROM();
    
    #if ENABLE_SERIAL_DEBUG
    Serial.print(F("LED Seq: "));
    Serial.println(ledSequence);
    #endif
    
    // Restore the ramp / brightness / dim flag if a complete, CRC-valid block is stored.
    if (loadLedConfig()) {
        potEnabled = false;   // the saved brightness is authoritative, not the floating pot
        #if ENABLE_SERIAL_DEBUG
        Serial.println(F("EEPROM load: LED config restored"));
        #endif
    }
    
    // Initialize serial for LED sequence commands from Pi/ESP32
    #if ENABLE_SERIAL_CMD && !defined(ENABLE_SERIAL_DEBUG)
    // Already initialized Serial above
    #endif
    
    // Initialize haptic motor
    #if ENABLE_HAPTIC
    pinMode(HAPTIC_PIN, OUTPUT);
    analogWrite(HAPTIC_PIN, 0);
    #endif
    
    // Initialize LED strip
    strip.begin();
    strip.setBrightness(currentBrightness);
    strip.clear();
    strip.show();
    
    // The boot animation is drawn from loop() (drawBootAnimation) so it does not hold up
    // the CAN and serial setup; it runs from here until the Pi first speaks or 22 s pass.
    bootAnimStart = millis();
    bootAnimActive = true;
    
    // Initialize CAN bus
    canInitialized = initCAN();
    
    if (!canInitialized) {
        errorMode = true;
        #if ENABLE_SERIAL_DEBUG
        Serial.println(F("CAN init failed!"));
        #endif
    }
    
    lastCANData = millis();
    lastEngineFrame = millis();
    
    #if ENABLE_SERIAL_DEBUG
    Serial.println(F("Ready"));
    #endif
}

// ============================================================================
// MAIN LOOP - Optimized for minimum latency
// ============================================================================

void loop() {
    unsigned long now = micros();
    const unsigned long loopStartUs = now;
    unsigned long nowMs = millis();
    
    // ========================================================================
    // SERIAL COMMAND PROCESSING - Handle LED sequence commands from Pi/ESP32
    // ========================================================================
    #if ENABLE_SERIAL_CMD
    handleSerialCommands();
    #endif
    
    // ========================================================================
    // CAN BUS READING - Highest priority
    // ========================================================================
    // Check if interrupt flagged new data OR poll interval elapsed
    if (g_canDataReceived || (now - lastCANPoll >= CAN_POLL_INTERVAL)) {
        // Cleared *before* reading, not after: a frame that lands while readCANMessages()
        // is draining would otherwise have its interrupt swallowed by the clear at the end,
        // and then sit in the controller until the next fallback poll. Clearing first means
        // the flag is either set by a frame we have not read yet, or clear because we did.
        g_canDataReceived = 0;
        lastCANPoll = now;

        if (canInitialized) {
            readCANMessages();
        }
        // Paint even when the controller never initialized: updateLEDs() then shows the
        // CAN-offline pattern. Skipping the paint here is what left the strip sitting on
        // the startup blues forever with no indication of a fault.
        // Held back while a serial line is arriving - see serialLineInFlight().
        if (!serialLineInFlight()) updateLEDs();
        lastLEDUpdate = now;
    }
    
    // ========================================================================
    // TIMEOUT CHECK - Enter error mode if no CAN data (with debounce)
    // ========================================================================
    // `!canInitialized` deliberately counts as "no data": a controller that never came
    // up would otherwise not trip the watchdog at all, which is how a dead CAN link used
    // to present as a perfectly healthy idle engine. `lastEngineFrame` rather than
    // `lastCANData`: a bus still carrying traffic without 0x201 is exactly the case where
    // the strip would otherwise freeze on its last reading and call itself healthy.
    if (!canInitialized || (nowMs - lastEngineFrame > TIMEOUT_MS)) {
        if (!errorMode) {
            errorMode = true;
            errorStartTime = nowMs;  // Start debounce timer
        }
        // Only show error animation after debounce period (3 seconds)
        if (!displayErrorMode && (nowMs - errorStartTime >= ERROR_DEBOUNCE_MS)) {
            displayErrorMode = true;
            #if ENABLE_SERIAL_DEBUG
            Serial.println(F("Error display ON"));
            #endif
        }
    } else {
        errorMode = false;
        displayErrorMode = false;
    }
    
    // ========================================================================
    // LED UPDATE - 100Hz for smooth animation
    // ========================================================================
    if (now - lastLEDUpdate >= LED_UPDATE_INTERVAL) {
        lastLEDUpdate = now;
        if (!serialLineInFlight()) updateLEDs();
    }
    
    // ========================================================================
    // BRIGHTNESS UPDATE - 20Hz is plenty for potentiometer
    // ========================================================================
    #if ENABLE_BRIGHTNESS
    if (now - lastBrightnessRead >= BRIGHTNESS_INTERVAL) {
        lastBrightnessRead = now;
        updateBrightness();
    }
    #endif
    
    // ========================================================================
    // SERIAL STATUS - once a second, always in the shipped build
    // ========================================================================
    // TX-only, ~130 bytes/s (about 1% of 115200 baud) and buffered by the UART, so it
    // costs nothing in LED latency. It is the only way to tell a working strip from a
    // silent one without a scope: CAN=0 means the MCP2515 never came up, CAN=1 with
    // RPM=0 means the controller is fine but no engine frame is arriving. PER/LAG are
    // the latency evidence described next to their counters.
    #if ENABLE_SERIAL_CMD
    static unsigned long lastStatusReport = 0;
    static uint16_t lastFrameCount = 0;
    if (nowMs - lastStatusReport >= 1000) {
        lastStatusReport = nowMs;
        cmdSerial.print(F("STATUS:CAN="));
        cmdSerial.print(canInitialized ? 1 : 0);
        cmdSerial.print(F(",RPM="));
        cmdSerial.print(currentRPM);
        cmdSerial.print(F(",SEQ="));
        cmdSerial.print(ledSequence);
        cmdSerial.print(F(",ERR="));
        cmdSerial.print(errorMode ? 1 : 0);
        cmdSerial.print(F(",FPS="));
        cmdSerial.print((uint16_t)(frameCount - lastFrameCount));
        lastFrameCount = frameCount;
        cmdSerial.print(F(",LAST=0x"));
        if (lastCanIdSeen < 0x100) cmdSerial.print('0');
        if (lastCanIdSeen < 0x10) cmdSerial.print('0');
        cmdSerial.print(lastCanIdSeen, HEX);
        cmdSerial.print(F(",FULL="));
        cmdSerial.print(rpmFull);
        cmdSerial.print(F(",START="));
        cmdSerial.print(rampStops[0].rpm);
        cmdSerial.print(F(",DIM="));
        cmdSerial.print(themeDim);
        cmdSerial.print(F(",EN="));
        cmdSerial.print(stripEnabled ? 1 : 0);
        cmdSerial.print(F(",MODE="));
        cmdSerial.print(colorMode);
        cmdSerial.print(F(",SHIFT="));
        cmdSerial.print(shiftRpm);
        cmdSerial.print(F(",HZ="));
        cmdSerial.print(shiftHz);
        cmdSerial.print(F(",PER="));
        cmdSerial.print(enginePeriodCount ? (enginePeriodSum / enginePeriodCount) : 0);
        enginePeriodSum = 0;
        enginePeriodCount = 0;
        cmdSerial.print(F(",LAG="));
        cmdSerial.print(maxLoopMicros);
        maxLoopMicros = 0;
        if (demoForced) {
            cmdSerial.print(F(",DEMO="));
            cmdSerial.print(demoRPM);
        }
        cmdSerial.println();
    }
    #endif
    
    // ========================================================================
    // SERIAL DEBUG OUTPUT (if enabled)
    // ========================================================================
    #if ENABLE_SERIAL_DEBUG
    static unsigned long lastDebug = 0;
    if (nowMs - lastDebug >= 1000) {
        lastDebug = nowMs;
        Serial.print(F("RPM:"));
        Serial.print(currentRPM);
        Serial.print(F(" SEQ:"));
        Serial.print(ledSequence);
        Serial.print(F(" ERR:"));
        Serial.println(errorMode ? 'Y' : 'N');
    }
    #endif

    // Worst iteration of the last second. A blocking Serial write or a slow render
    // shows up here and nowhere else, which is what separates "the loop stalls" from
    // "the ECU is slow" and from "ten coarse ranks just look laggy".
    const unsigned long loopUs = micros() - loopStartUs;
    if (loopUs > maxLoopMicros) maxLoopMicros = loopUs;
}
