#!/usr/bin/env python3
"""
MX5 Telemetry - Raspberry Pi Display Application

This is the production display application for the Raspberry Pi 4B.
UI is identical to the simulator at tools/simulators/ui_simulator/combined_simulator.py

Hardware:
    - Raspberry Pi 4B
    - 800x480 HDMI Display (7" or similar)
    - Connected to Arduino via serial for telemetry data
    - SWC buttons via GPIO or CAN bus

Screens (synchronized with ESP32):
    1. Overview    - Gear, speed, TPMS summary, alerts
    2. RPM/Speed   - Primary driving data
    3. TPMS        - Tire pressure and temperatures
    4. Engine      - Coolant, oil, fuel, voltage
    5. G-Force     - Lateral and longitudinal G
    6. Settings    - Configuration options

Usage:
    python3 main.py              # Normal mode (data source set in Settings)
    python3 main.py --fullscreen # Fullscreen mode for production
    python3 main.py -f           # Fullscreen shortcut
    
    Data source (Demo/CAN Bus) is configured in Settings > Data Source

Requirements:
    pip install pygame

Compatible with pygame 1.9.x and 2.x
"""

import os
# Set SDL audio driver before importing pygame (fixes HDMI audio on Pi)
os.environ.setdefault('SDL_AUDIODRIVER', 'alsa')

import pygame
import pygame.sndarray
import math
import subprocess
import sys
import json
import time
import threading
import argparse
from enum import Enum, auto
from dataclasses import dataclass, field
from typing import List, Tuple, Optional

# The console output uses check marks and arrows. A non-UTF-8 console (for
# example Windows cp1252) would otherwise abort startup on the first print.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, ValueError, OSError):
        pass

# Try to import numpy for sound generation
try:
    import numpy as np
    NUMPY_AVAILABLE = True
except ImportError:
    NUMPY_AVAILABLE = False
    print("Warning: numpy not installed. Sound effects disabled.")

# Try to import CAN handler (optional on non-Pi systems)
try:
    from can_handler import CANHandler, CAN_AVAILABLE, GearEstimator
except ImportError:
    CAN_AVAILABLE = False
    CANHandler = None
    GearEstimator = None

# Try to import SWC handler for steering wheel controls
try:
    from swc_handler import SWCHandler, ButtonEvent, BUTTON_NAMES
    SWC_AVAILABLE = True
except ImportError:
    SWC_AVAILABLE = False
    SWCHandler = None

# Try to import ESP32 serial handler (optional on non-Pi systems)
try:
    from esp32_serial_handler import ESP32SerialHandler, SERIAL_AVAILABLE
except ImportError:
    SERIAL_AVAILABLE = False
    ESP32SerialHandler = None

# Try to import web remote server
try:
    from web_server import WebRemoteServer
    WEB_SERVER_AVAILABLE = True
except ImportError:
    WEB_SERVER_AVAILABLE = False
    WebRemoteServer = None
    print("Warning: flask/flask-socketio not installed. Web remote disabled.")

# Try to import MPG calculator
try:
    from mpg_calculator import MPGCalculator
    MPG_CALCULATOR_AVAILABLE = True
except ImportError:
    MPG_CALCULATOR_AVAILABLE = False
    MPGCalculator = None
    print("Warning: mpg_calculator not found. MPG features disabled.")

# Instantaneous MPG from MAF. Stdlib-only and unprefixed on purpose: it holds no
# persisted state, so unlike the fuel-level calculator above there is no reason for
# it to ever be unavailable - and the INST MPG card must not go blank because a
# different feature failed to import.
from instant_mpg import InstantMPG, MAX_MAF_AGE_SEC, MPG_PER_GPS_AIR
from settings_schema import SETTING_RANGES, parse_setting_value

# Try to import ADS1115 voltage monitor (optional on non-Pi systems)
try:
    from voltage_monitor import VoltageMonitor, ADS1115_AVAILABLE
except ImportError:
    ADS1115_AVAILABLE = False
    VoltageMonitor = None

# =============================================================================
# CONSTANTS
# =============================================================================

# Display size - will be updated at runtime based on actual display
# These are defaults, actual values set in PiDisplayApp.__init__
PI_WIDTH = 800
PI_HEIGHT = 480

# Modern Color Palette (matching simulator exactly)
COLOR_BG = (12, 12, 18)
COLOR_BG_DARK = (8, 8, 12)
COLOR_BG_CARD = (22, 22, 32)
COLOR_BG_ELEVATED = (32, 32, 45)
COLOR_WHITE = (245, 245, 250)
COLOR_GRAY = (140, 140, 160)
COLOR_DARK_GRAY = (55, 55, 70)
COLOR_RED = (255, 70, 85)
COLOR_GREEN = (50, 215, 130)
COLOR_SUCCESS = (50, 215, 130)  # Alias for green - used in diagnostics
COLOR_BLUE = (65, 135, 255)
COLOR_YELLOW = (255, 210, 60)
COLOR_ORANGE = (255, 140, 50)
COLOR_CYAN = (50, 220, 255)
COLOR_ACCENT = (100, 140, 255)
COLOR_PURPLE = (175, 130, 255)
COLOR_PINK = (255, 100, 180)
COLOR_TEAL = (45, 200, 190)

# =============================================================================
# ENUMS AND DATA CLASSES
# =============================================================================

class ButtonEvent(Enum):
    """Button events - cruise control buttons only (volume buttons not on CAN bus)"""
    NONE = auto()
    ON_OFF = auto()      # Select / Enter / Confirm edit
    CANCEL = auto()      # Back / Exit edit mode
    RES_PLUS = auto()    # UP - Previous page / Navigate up / Increase value
    SET_MINUS = auto()   # DOWN - Next page / Navigate down / Decrease value


class Screen(Enum):
    OVERVIEW = 0
    RPM_SPEED = 1
    TPMS = 2
    ENGINE = 3
    GFORCE = 4
    DIAGNOSTICS = 5
    SYSTEM = 6
    SETTINGS = 7


SCREEN_NAMES = {
    Screen.OVERVIEW: "Overview",
    Screen.RPM_SPEED: "RPM / Speed",
    Screen.TPMS: "Tire Pressure",
    Screen.ENGINE: "Engine",
    Screen.GFORCE: "G-Force",
    Screen.DIAGNOSTICS: "Diagnostics",
    Screen.SYSTEM: "System",
    Screen.SETTINGS: "Settings",
}


@dataclass
class TelemetryData:
    rpm: int = 0
    speed_kmh: int = 0
    gear: int = 0
    gear_estimated: bool = False  # True if gear was estimated from speed/RPM ratio
    clutch_engaged: bool = False  # True if clutch appears to be pressed
    recommended_gear: int = 1     # Suggested gear for current speed (1-6)
    gear_color: str = 'green'     # Color indicator: red/blue/green/yellow/cyan
    is_in_neutral: bool = False   # True if CAN neutral signal detected
    is_in_reverse: bool = False   # negative speed with the range not reporting neutral
    speed_raw: int = 0            # Raw 0x201 speed field, for diagnosing reverse (see ISSUE-14)
    transmission_range: int = -1  # Raw 0x231 range code; 0 = neutral, -1 = not seen yet
    throttle_percent: int = 0
    brake_percent: int = 0
    coolant_temp_f: int = 0
    intake_temp_f: int = 0
    ambient_temp_f: int = 0
    maf: float = 0.0  # Mass air flow (g/s) via OBD-II PID 0x10
    maf_timestamp: float = 0.0  # time.time() of last valid MAF sample (staleness guard)
    fuel_level_percent: float = 0.0
    # Plain 60 s rolling mean of the fuel level, without the display deadband.
    # The fuel accounting needs this; the panel keeps `fuel_level_percent`.
    fuel_level_average: float = 0.0
    voltage: float = 0.0
    tire_pressure: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    tire_temp: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    tpms_last_update_str: List[str] = field(default_factory=lambda: ["--:--:--", "--:--:--", "--:--:--", "--:--:--"])  # HH:MM:SS per tire
    tpms_connected: bool = False  # True if TPMS data has been received
    g_lateral: float = 0.0
    g_longitudinal: float = 0.0
    # Raw ESP32 IMU fields (QMI8658). Declared here so a fresh TelemetryData
    # swapped in on data-source change still has the full contract.
    g_vertical: float = 0.0
    gyro_x: float = 0.0
    gyro_y: float = 0.0
    gyro_z: float = 0.0
    linear_accel_x: float = 0.0
    linear_accel_y: float = 0.0
    orientation_pitch: float = 0.0
    orientation_roll: float = 0.0
    lap_time_ms: int = 0
    best_lap_ms: int = 0
    
    # MPG and range data (calculated by MPGCalculator)
    instant_mpg: float = 0.0
    instant_mpg_valid: bool = False  # False = no MAF/speed reading (show "--")
    average_mpg: float = 0.0
    # 'maf', 'fuel_gauge' or 'estimated' (the EPA figure, no measurement yet)
    average_mpg_source: str = 'estimated'
    range_miles: int = 0
    # True while the CAN bus is delivering frames (or demo mode stands in for it).
    # The ESP32's boot screen waits for this, not for the link being up.
    can_live: bool = False
    
    # Diagnostics data
    check_engine_light: bool = False
    abs_warning: bool = False
    traction_control_off: bool = False
    traction_control_active: bool = False
    oil_status: bool = False  # TRUE = oil present, FALSE = no oil/warning
    battery_warning: bool = False
    door_ajar: bool = False
    seatbelt_warning: bool = False
    airbag_warning: bool = False
    brake_warning: bool = False
    high_beam_on: bool = False
    fog_light_on: bool = False
    
    # Headlight indicators
    headlights_on: bool = False      # Low beams active
    high_beams_on: bool = False      # High beams active
    
    # DTC codes
    dtc_codes: List[str] = field(default_factory=list)
    dtc_count: int = 0
    
    # Wheel slip (for traction display)
    wheel_slip: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])


def display_speed_value(speed_kmh, use_mph):
    """Speed as it should be printed, with the sign kept.

    int() truncates toward zero, so a -0.4 km/h reverse reading printed as 0 and
    the car looked stopped. Negatives are floored, which is what the ESP32 and the
    phone do, so all three screens show the same number.
    """
    speed = speed_kmh * 0.621371 if use_mph else speed_kmh
    return int(math.floor(speed)) if speed < 0 else int(speed)


# LED Sequence modes (must match Arduino enum)
LED_SEQ_CENTER_OUT = 1      # Default: Fill from edges toward center (mirrored)
LED_SEQ_LEFT_TO_RIGHT = 2   # Fill left to right (double resolution)
LED_SEQ_RIGHT_TO_LEFT = 3   # Fill right to left
LED_SEQ_CENTER_IN = 4       # Fill from center outward to edges
LED_SEQ_COUNT = 4           # Total number of sequences

LED_SEQUENCE_NAMES = {
    LED_SEQ_CENTER_OUT: "Center-Out",
    LED_SEQ_LEFT_TO_RIGHT: "Left-Right",
    LED_SEQ_RIGHT_TO_LEFT: "Right-Left",
    LED_SEQ_CENTER_IN: "Center-In",
}


@dataclass
class Settings:
    brightness: int = 80
    volume: int = 70  # Sound effects volume (0-100)
    shift_rpm: int = 6500
    redline_rpm: int = 7200
    use_mph: bool = True
    tire_low_psi: float = 28.0
    tire_high_psi: float = 36.0
    coolant_warn_f: int = 220
    demo_mode: bool = False  # False = use real CAN data, True = simulated data
    led_sequence: int = LED_SEQ_CENTER_OUT  # LED sequence mode (1-4)
    # LED strip color configuration, forwarded verbatim to the Arduino.
    #
    # The phone owns the theme palette, so it sends the ramp rather than the Pi keeping
    # a second copy of every scheme. Empty means "never received": the strip then keeps
    # its own compiled-in default instead of being reset by a Pi restart.
    led_ramp: str = ""              # "<rpm>:<rrggbb>,..."; first stop = Start RPM, last = Full at
    led_theme_dim: int = -1         # -1 = unset, 1 = dimmer (dark mode), 0 = full brightness
    led_brightness: int = -1        # -1 = leave the strip alone, else 0-255
    # Behavior that used to be compiled into the Nano. Kept here as well so the phone can
    # read back what it set, and so state/led_settings.json can restore it after a reboot.
    led_enabled: int = 1            # 0 = strip dark
    led_color_mode: int = 0         # 0 = position (flowing gradient), 1 = rpm (one wash)
    led_shift_rpm: int = 6300       # 0 disables the shift light
    led_shift_hz: int = 8           # flashes per second while shifting
    led_shift_color: str = "ff0000"  # rrggbb
    clutch_display_mode: int = 0  # 0=Gear#(colored), 1='C', 2='S', 3='-'
    # Theme mirrored from the phone app so the round display can match it.
    # The phone is authoritative. Empty means "never received": the Pi then sends
    # nothing, so a Pi restart cannot overwrite the display's own persisted theme
    # (which is what a default would do) and a display that has never seen a phone
    # keeps its dark default.
    theme_scheme: str = ""
    theme_dark: bool = True
    # The Custom scheme's two seed colours, "rrggbb". Sent to the display with
    # the THEME line only while theme_scheme is "custom".
    theme_color_a: str = ""
    theme_color_b: str = ""
    # Overview page colours: 0 = default semantic colours, 1 = follow the scheme.
    overview_follow_scheme: int = 0


# Non-LED settings persisted to state/settings.json. LED keys have their own
# state/led_settings.json handled by apply_led_settings(). demo_mode is deliberately
# not persisted: a bench demo left enabled should not make the next car boot fake.
SETTINGS_PERSISTED_KEYS = (
    'brightness', 'volume', 'shift_rpm', 'redline_rpm', 'use_mph',
    'tire_low_psi', 'tire_high_psi', 'coolant_warn_f',
    'clutch_display_mode', 'theme_scheme', 'theme_dark',
    'theme_color_a', 'theme_color_b', 'overview_follow_scheme',
)


def default_settings_path() -> str:
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
    return os.path.join(repo_root, 'state', 'settings.json')


def settings_payload(settings) -> dict:
    return {key: getattr(settings, key) for key in SETTINGS_PERSISTED_KEYS}


def load_persisted_settings(path: str, settings) -> list:
    """Merge persisted non-LED settings into `settings`; return applied keys."""
    try:
        with open(path, 'r') as f:
            stored = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(stored, dict):
        return []
    defaults = Settings()
    applied = []
    for key in SETTINGS_PERSISTED_KEYS:
        if key not in stored:
            continue
        raw = stored[key]
        default = getattr(defaults, key)
        try:
            if isinstance(default, bool):
                if isinstance(raw, str):
                    value = raw.strip().lower() in ('1', 'true', 'yes', 'on')
                else:
                    value = bool(raw)
            elif isinstance(default, int):
                value = int(raw)
            elif isinstance(default, float):
                value = float(raw)
            elif isinstance(default, str):
                value = str(raw)
            else:
                continue
            if key in SETTING_RANGES or key == 'coolant_warn_f':
                value = parse_setting_value(key, value)
        except (TypeError, ValueError):
            continue
        setattr(settings, key, value)
        applied.append(key)
    return applied


def save_persisted_settings(path: str, settings) -> dict:
    payload = settings_payload(settings)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + '.tmp'
    with open(temp, 'w') as f:
        json.dump(payload, f, indent=2)
    os.replace(temp, path)
    return payload


# =============================================================================
# SOUND MANAGER
# =============================================================================

class SoundManager:
    """Manages UI sound effects using pygame.mixer"""
    
    def __init__(self, volume: int = 70):
        """Initialize sound system"""
        self._volume = volume / 100.0
        self._enabled = True
        self._sounds = {}
        self._stereo = False
        
        if not NUMPY_AVAILABLE:
            print("Sound effects disabled (numpy not available)")
            self._enabled = False
            return
        
        try:
            # Check if mixer is already initialized by pygame.init()
            mixer_info = pygame.mixer.get_init()
            print(f"Mixer already init: {mixer_info}")
            
            if mixer_info:
                # Mixer already initialized - reinit with low-latency settings
                pygame.mixer.quit()
                pygame.mixer.init(frequency=22050, size=-16, channels=2, buffer=256)
                mixer_info = pygame.mixer.get_init()
                print(f"Mixer reinitialized: {mixer_info}")
            else:
                pygame.mixer.init(frequency=22050, size=-16, channels=2, buffer=256)
                mixer_info = pygame.mixer.get_init()
                print(f"Mixer initialized: {mixer_info}")
            # Always derive stereo from the mixer's *new* format, not the one that was
            # open before the reinit (a mono default would otherwise give mono buffers
            # to a stereo mixer).
            self._stereo = bool(mixer_info and mixer_info[2] == 2)
            self._generate_sounds()
            print(f"Sound effects enabled: {len(self._sounds)} sounds, stereo={self._stereo}, volume={self._volume}")
        except Exception as e:
            print(f"Sound init failed: {e}")
            self._enabled = False
    
    def _make_sound(self, wave: 'np.ndarray') -> pygame.mixer.Sound:
        """Create sound from wave array, handling mono/stereo conversion"""
        if self._stereo:
            # Convert mono to stereo by duplicating channel
            stereo_wave = np.column_stack((wave, wave))
            return pygame.sndarray.make_sound(stereo_wave)
        return pygame.sndarray.make_sound(wave)
    
    def _generate_sounds(self):
        """Generate modern UI sound effects programmatically"""
        sample_rate = 22050
        
        # Navigate sound - modern soft pop with harmonics
        duration = 0.06
        t = np.linspace(0, duration, int(sample_rate * duration), False)
        # Layer multiple frequencies for richer sound
        wave = (np.sin(2 * np.pi * 1400 * t) * 0.15 +  # High
                np.sin(2 * np.pi * 700 * t) * 0.2 +    # Mid
                np.sin(2 * np.pi * 350 * t) * 0.1)     # Low warmth
        # Snappy attack, quick decay
        envelope = np.exp(-t * 50) * (1 - np.exp(-t * 500))
        wave = (wave * envelope * 32767).astype(np.int16)
        self._sounds['navigate'] = self._make_sound(wave)
        
        # Select sound - satisfying two-tone confirmation (like modern UI)
        duration = 0.12
        t = np.linspace(0, duration, int(sample_rate * duration), False)
        # Rising two-note chime
        freq1 = 880  # A5
        freq2 = 1320  # E6 (perfect fifth up)
        # First note then second
        wave1 = np.sin(2 * np.pi * freq1 * t) * np.exp(-t * 25)
        wave2 = np.sin(2 * np.pi * freq2 * t) * np.exp(-(t - 0.04) * 20) * (t > 0.04)
        wave = (wave1 * 0.25 + wave2 * 0.2)
        # Add subtle harmonics
        wave += np.sin(2 * np.pi * freq1 * 2 * t) * 0.05 * np.exp(-t * 30)
        envelope = 1 - np.exp(-t * 200)  # Quick attack
        wave = (wave * envelope * 32767).astype(np.int16)
        self._sounds['select'] = self._make_sound(wave)
        
        # Adjust sound - subtle tick with body
        duration = 0.04
        t = np.linspace(0, duration, int(sample_rate * duration), False)
        # Crisp tick with subtle sub
        wave = (np.sin(2 * np.pi * 1800 * t) * 0.15 +
                np.sin(2 * np.pi * 900 * t) * 0.1 +
                np.sin(2 * np.pi * 300 * t) * 0.08)
        envelope = np.exp(-t * 80) * (1 - np.exp(-t * 800))
        wave = (wave * envelope * 32767).astype(np.int16)
        self._sounds['adjust'] = self._make_sound(wave)
        
        # Back/cancel sound - soft descending whoosh
        duration = 0.1
        t = np.linspace(0, duration, int(sample_rate * duration), False)
        # Smooth frequency sweep down
        freq_start, freq_end = 800, 300
        freq = freq_start + (freq_end - freq_start) * (t / duration) ** 0.7
        phase = 2 * np.pi * np.cumsum(freq) / sample_rate
        wave = np.sin(phase) * 0.2
        # Add noise for "whoosh" texture
        noise = np.random.randn(len(t)) * 0.03
        wave += noise * np.exp(-t * 30)
        envelope = np.sin(np.pi * t / duration) ** 0.5
        wave = (wave * envelope * 32767).astype(np.int16)
        self._sounds['back'] = self._make_sound(wave)
        
        # Error sound - gentle warning pulse
        duration = 0.2
        t = np.linspace(0, duration, int(sample_rate * duration), False)
        # Two quick low pulses
        freq = 280
        pulse1 = np.sin(2 * np.pi * freq * t) * (t < 0.08) * np.exp(-((t - 0.04) ** 2) * 500)
        pulse2 = np.sin(2 * np.pi * freq * 0.9 * t) * (t > 0.1) * np.exp(-((t - 0.14) ** 2) * 500)
        wave = (pulse1 + pulse2) * 0.3
        # Add harmonics for character
        wave += np.sin(2 * np.pi * freq * 2 * t) * 0.1 * (pulse1 + pulse2) / 0.3
        wave = (wave * 32767).astype(np.int16)
        self._sounds['error'] = self._make_sound(wave)
        
        self._update_volumes()
    
    def _update_volumes(self):
        """Update volume for all sounds"""
        for sound in self._sounds.values():
            sound.set_volume(self._volume)
    
    def set_volume(self, volume: int):
        """Set volume (0-100)"""
        self._volume = max(0, min(100, volume)) / 100.0
        self._update_volumes()
    
    def play(self, sound_name: str):
        """Play a sound effect"""
        if self._enabled and sound_name in self._sounds and self._volume > 0:
            print(f"Playing sound: {sound_name}")  # Debug
            self._sounds[sound_name].play()


# =============================================================================
# MAIN APPLICATION
# =============================================================================

class TransitionType(Enum):
    """Page transition animation types"""
    NONE = auto()
    SLIDE_LEFT = auto()   # Going to next screen
    SLIDE_RIGHT = auto()  # Going to previous screen
    FADE = auto()         # Fade transition
    ZOOM = auto()         # Zoom effect


# Loop rate for headless mode. Nothing is drawn there, so this only paces the
# housekeeping: the MPG calculator, the lap timer and the touch/serial checks. The ESP32
# forward has its own wall-clock cadence below, so it does not depend on this rate.
HEADLESS_HZ = 10

# ESP32 telemetry cadence: 30 Hz, which is what the old "every 2 frames at 60 fps"
# counter actually produced. Time-based so it survives a change of loop rate.
ESP32_TX_INTERVAL = 1.0 / 30.0

SYSTEM_METRICS_INTERVAL = 1.0


def collect_system_metrics():
    """Read Pi diagnostics (CPU temp, memory, disk, uptime, IP, throttle).

    This opens /proc and runs three small commands (`df`, `hostname -I`,
    `vcgencmd`). It used to run inside `_render_system` on every 60 FPS frame,
    which meant ~180 subprocesses a second while the System page was open.
    The caller caches the result; one collection per second is plenty.
    """
    metrics = {
        'cpu_temp_c': 0.0,
        'cpu_temp_f': 0.0,
        'mem_used_pct': 0.0,
        'mem_available_mb': 0.0,
        'disk_total': '?',
        'disk_used_pct': 0,
        'uptime_secs': 0,
        'ip_addr': 'N/A',
        'throttle': None,
    }

    try:
        with open('/sys/class/thermal/thermal_zone0/temp', 'r') as f:
            cpu_temp_c = int(f.read().strip()) / 1000.0
            metrics['cpu_temp_c'] = cpu_temp_c
            metrics['cpu_temp_f'] = cpu_temp_c * 9.0 / 5.0 + 32.0
    except (OSError, ValueError):
        pass

    try:
        with open('/proc/meminfo', 'r') as f:
            mem = {}
            for line in f:
                key, _, rest = line.partition(':')
                parts = rest.split()
                if parts and parts[0].isdigit():
                    mem[key.strip()] = int(parts[0]) / 1024.0  # MB
        total = mem.get('MemTotal', 0.0)
        available = mem.get('MemAvailable', mem.get('MemFree', 0.0))
        if total > 0:
            metrics['mem_used_pct'] = max(0.0, min(100.0, (1 - available / total) * 100.0))
            metrics['mem_available_mb'] = available
    except (OSError, ValueError):
        pass

    if os.name != 'nt':
        try:
            result = subprocess.run(['df', '-h', '/'], capture_output=True, text=True, timeout=0.5)
            lines = result.stdout.strip().splitlines()
            if len(lines) > 1:
                parts = lines[1].split()
                if len(parts) >= 5:
                    metrics['disk_total'] = parts[1]
                    metrics['disk_used_pct'] = int(parts[4].replace('%', ''))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    try:
        with open('/proc/uptime', 'r') as f:
            metrics['uptime_secs'] = int(float(f.read().split()[0]))
    except (OSError, ValueError, IndexError):
        pass

    if os.name != 'nt':
        try:
            result = subprocess.run(['hostname', '-I'], capture_output=True, text=True, timeout=0.5)
            address = result.stdout.strip().split()
            if address:
                metrics['ip_addr'] = address[0]
        except (OSError, subprocess.SubprocessError):
            pass

        try:
            result = subprocess.run(['vcgencmd', 'get_throttled'], capture_output=True, text=True, timeout=0.5)
            if '=' in result.stdout:
                metrics['throttle'] = int(result.stdout.strip().split('=')[1], 16)
        except (OSError, ValueError, subprocess.SubprocessError, IndexError):
            pass

    return metrics


class PiDisplayApp:
    def __init__(self, fullscreen: bool = False, headless: bool = False):
        global PI_WIDTH, PI_HEIGHT
        self.headless = headless
        if headless:
            # SDL picks its video driver when the video subsystem initializes, so this
            # has to be set before pygame.init(). The dummy driver means no X connection
            # and no HDMI output, but pygame still works, which keeps every caller of
            # pygame that is not drawing happy.
            os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
        pygame.init()
        
        # UI is designed for 800x480, we render to this then scale to display
        PI_WIDTH = 800
        PI_HEIGHT = 480
        
        if headless:
            # Nothing is presented, so the UI is drawn into an offscreen surface that
            # nobody shows. CAN, the web remote, the Bluetooth link and the ESP32
            # forwarder all run on their own threads and do not touch this surface.
            # Depth is explicit because no display mode has been set here, so the default
            # is an 8-bit surface with no palette, and Surface.copy() then raises
            # "Empty destination palette" the first time a screen change is animated.
            self.screen = pygame.Surface((PI_WIDTH, PI_HEIGHT), 0, 32)
            self.display_surface = self.screen
            self.display_width, self.display_height = PI_WIDTH, PI_HEIGHT
            self.scale_output = False
            print("DISPLAY: Headless, no HDMI output (offscreen surface only)")
        elif fullscreen:
            # Get display info before setting mode
            info = pygame.display.Info()
            print(f"DISPLAY: pygame.display.Info() = {info.current_w}x{info.current_h}")
            
            # Fullscreen: auto-detect display resolution and scale UI to fit
            self.display_surface = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
            self.display_width, self.display_height = self.display_surface.get_size()
            print(f"DISPLAY: Fullscreen set to {self.display_width}x{self.display_height}")
            
            # Render to 800x480 surface, then scale to display
            self.screen = pygame.Surface((PI_WIDTH, PI_HEIGHT))
            self.scale_output = True
            print(f"DISPLAY: Rendering UI at {PI_WIDTH}x{PI_HEIGHT}, scaling to {self.display_width}x{self.display_height}")
        else:
            # Windowed mode: render directly at 800x480
            self.screen = pygame.display.set_mode((PI_WIDTH, PI_HEIGHT), 0)
            self.display_surface = self.screen
            self.display_width, self.display_height = PI_WIDTH, PI_HEIGHT
            self.scale_output = False
            print(f"DISPLAY: Windowed mode at {PI_WIDTH}x{PI_HEIGHT}")
        
        pygame.display.set_caption("MX5 Telemetry Display")
        
        # State
        self.current_screen = Screen.OVERVIEW
        self.sleeping = False
        self.demo_rpm_dir = 1
        self.show_exit_dialog = False  # Exit confirmation dialog state
        
        # Keyboard hold detection for navigation lock (SPACE key)
        self.space_key_pressed_time = 0  # Track when SPACE was pressed
        self.space_key_hold_triggered = False  # Prevent multiple triggers
        
        # Page transition animation state
        self.transition_type = TransitionType.NONE
        self.transition_from_screen = Screen.OVERVIEW
        self.transition_to_screen = Screen.OVERVIEW
        self.transition_start_time = 0
        self.transition_duration = 0.2  # 200ms
        self.transition_progress = 0.0
        
        # Offscreen surfaces for transition effects
        self.transition_surface_old = None
        self.transition_surface_new = None
        
        # Lap timer state
        self.lap_timer_running = False
        self.lap_timer_start_time = 0
        
        # Settings navigation
        self.settings_selection = 0
        self.settings_edit_mode = False
        
        # Data
        self.telemetry = TelemetryData()
        self.settings = Settings()  # demo_mode is controlled via settings.demo_mode
        self._settings_last = None
        self._settings_lock = threading.RLock()
        self._load_settings()
        
        # Sound manager
        self.sound = SoundManager(self.settings.volume)
        
        # Load car image for TPMS display
        self.car_image = None
        self.car_image_small = None
        self._load_car_image()
        
        # Fonts
        self.font_huge = pygame.font.Font(None, 120)
        self.font_large = pygame.font.Font(None, 80)
        self.font_medium = pygame.font.Font(None, 56)
        self.font_small = pygame.font.Font(None, 32)
        self.font_tiny = pygame.font.Font(None, 24)
        
        # Clock
        self.clock = pygame.time.Clock()

        # Last time telemetry was pushed to the ESP32, for the wall-clock 30 Hz cadence.
        self._last_esp32_send = 0.0
        
        # Serial connection (for production)
        self.serial_conn = None
        
        # CAN bus handler (for real data from vehicle)
        self.can_handler = None
        
        # SWC handler (steering wheel controls)
        self.swc_handler = SWCHandler() if SWC_AVAILABLE and SWCHandler else None
        
        # ESP32 serial handler (for TPMS + IMU data)
        self.esp32_handler = None
        
        # Arduino serial handler (for LED sequence commands)
        self.arduino_serial = None
        # Last STATUS line reported by the LED strip, for /api/telemetry. None until the
        # strip has answered once.
        self.led_status = None
        self.led_config_line = ""
        # Acks the strip returns for SEQ:/CFG:/RAMP: lines (True = OK, False = ERR:RAMP).
        # The Nano cannot always hear a line: strip.show() runs with interrupts disabled
        # for ~0.6 ms while the AVR's USART holds two bytes, so a line that arrives
        # during a repaint loses characters and is silently ignored - or answered
        # ERR:RAMP. A missing ack is therefore the signal to resend.
        self._led_ack_state = {}
        self._led_ack_event = threading.Event()
        self._led_ack_lock = threading.RLock()
        
        # Web remote server (for phone control)
        self.web_server = None
        self.web_port = 5000
        self.web_host = None
        self._system_metrics_cache = None
        self._system_metrics_at = 0.0
        
        # Bluetooth link (SPP/BLE) for the car app when the USB tether is not connected
        self.bt_link = None
        
        # MPG calculator for fuel efficiency tracking
        self.mpg_calculator = None

        # Instantaneous MPG from mass air flow. Deliberately separate from the
        # calculator above: it only needs the CAN reader's MAF sample.
        self.instant_mpg_calc = InstantMPG()

        # ADS1115 voltage monitor (12V source voltage)
        self.voltage_monitor = None
        
        # Screen names for web interface
        self.screen_names = [s.name for s in Screen]
        
        # Initialize data sources based on settings
        self._init_data_sources()
        
        # Start web remote server
        self._init_web_server()
        
        # Start the Bluetooth link, which shares the web server's LinkService
        self._init_bt_link()
    
    def _init_data_sources(self):
        """Initialize or reinitialize CAN and ESP32 handlers based on demo_mode setting"""
        # Stop existing handlers if running
        if self.can_handler:
            self.can_handler.stop()
            self.can_handler = None
        if self.esp32_handler:
            self.esp32_handler.stop()
            self.esp32_handler = None
        if self.mpg_calculator:
            self.mpg_calculator.stop()
            self.mpg_calculator = None
        if self.voltage_monitor:
            self.voltage_monitor.stop()
            self.voltage_monitor = None
        
        # Initialize MPG calculator (works in both demo and real mode)
        if MPG_CALCULATOR_AVAILABLE and MPGCalculator:
            print("  Initializing MPG calculator...")
            # Repo-relative on every OS; on the Pi this resolves to
            # /home/pi/MX5-Telemetry/data without hardcoding the checkout path.
            data_dir = os.path.abspath(os.path.join(
                os.path.dirname(__file__), '..', '..', '..', 'data'))
            self.mpg_calculator = MPGCalculator(data_dir=data_dir)
            self.mpg_calculator.start()
            print(f"  ✓ MPG calculator started (avg: {self.mpg_calculator.average_mpg:.1f} MPG)")
        
        # Arduino serial (LED strip) is initialized *after* the ESP32 handler: it has to
        # know which port the display owns so it never writes LED commands into the
        # display's telemetry stream. See _init_arduino_serial().
        
        if self.settings.demo_mode:
            print("Data Source: DEMO MODE - using simulated data")
            # Still try to connect ESP32 for display sync even in demo mode
            self._init_esp32_handler()
            try:
                self._init_arduino_serial()
            except Exception as e:
                print(f"  ✗ Arduino serial init failed: {e}")
            return
        
        # Production mode - initialize real data sources
        print("Data Source: CAN BUS - using real vehicle data")
        
        # CAN bus handler
        if CAN_AVAILABLE and CANHandler:
            print("  Initializing CAN bus...")
            self.can_handler = CANHandler(self.telemetry, swc_handler=self.swc_handler)
            if self.can_handler.start():
                print("  ✓ CAN bus connected - reading RPM, speed, gear, temps")
                if self.swc_handler:
                    print("  ✓ Steering wheel controls enabled (MS-CAN)")
            else:
                print("  ✗ CAN bus failed - check MCP2515 wiring")
                self.can_handler = None
        else:
            print("  ✗ CAN library not available - install python-can")
        
        # ESP32 serial handler
        self._init_esp32_handler()

        # ADS1115 voltage monitor (12V source voltage via I2C)
        if ADS1115_AVAILABLE and VoltageMonitor:
            print("  Initializing ADS1115 voltage monitor...")
            self.voltage_monitor = VoltageMonitor(self.telemetry)
            if self.voltage_monitor.start():
                print("  \u2713 ADS1115 voltage monitor started")
            else:
                print("  \u2717 ADS1115 voltage monitor failed")
                self.voltage_monitor = None
    
    def _init_arduino_serial(self):
        """Open the serial link to the Arduino Nano (LED strip control).

        The Nano is on a CH340 USB-serial adapter (``/dev/ttyUSB0``); the ESP32-S3 is
        native USB CDC on ``/dev/ttyACM0``, so the two do not collide. This routine used
        to grab whichever candidate port opened first, which is unsafe: an open tty
        proves nothing, and writing LED commands into another device's stream is worse
        than not writing them at all.

        So a port is only accepted when it answers PING with PONG - the Nano's own
        firmware replies ``PONG`` and ``SEQ:<n>``, which is a positive identity check.
        ``/dev/ttyAMA0`` is deliberately not a candidate: on this install it is the
        Bluetooth HCI, and opening it can disturb the phone link.
        """
        if not SERIAL_AVAILABLE:
            # Serial not available - this is fine, LED sequences just won't sync
            return
        
        # Close existing connection if any
        if self.arduino_serial:
            try:
                self.arduino_serial.close()
            except:
                pass
            self.arduino_serial = None
        
        # USB first (where the Nano actually is), GPIO UART second (bench wiring).
        arduino_ports = ['/dev/ttyUSB0', '/dev/ttyUSB1', '/dev/serial0']
        esp32_port = getattr(self.esp32_handler, 'port', None) if self.esp32_handler else None
        
        failures = []
        for port in arduino_ports:
            if esp32_port and port == esp32_port:
                continue  # that is the display link, not the LED controller
            if not os.path.exists(port):
                continue
            try:
                import serial
                conn = serial.Serial()
                conn.port = port
                # Must match Serial.begin() in arduino/src/main.cpp. 115200, not 9600:
                # the strip's once-a-second STATUS line is ~130 bytes, and at 9600 its
                # UART ring filled and blocked the LED loop for ~50 ms every second.
                conn.baudrate = 115200
                conn.timeout = 0.2    # Short: this runs on the main thread at startup
                conn.write_timeout = 0.2
                # Keep DTR deasserted across the open. On this Nano DTR is wired to the
                # reset line, so a plain open reboots the board - which restarts the LED
                # startup animation and ignores everything sent for the next few seconds.
                # pyserial applies _dtr_state when it opens the handle, so setting it
                # first avoids the reset entirely.
                try:
                    conn._dtr_state = False
                except Exception:
                    pass
                conn.open()
            except Exception as e:
                failures.append(f"{port}: {getattr(e, 'strerror', None) or e}")
                continue
            
            # Still tolerant of a reset: if the board did reboot, it answers as soon as
            # the sketch starts, so keep pinging instead of failing on the first silence.
            if not self._arduino_answers(conn, timeout=6.0):
                conn.close()
                failures.append(f"{port}: opened but did not answer PING")
                continue
            
            self.arduino_serial = conn
            print(f"  ✓ Arduino serial connected on {port} (LED sequence control)")
            # Send current LED sequence setting on connect. The caches are cleared first:
            # the board may have rebooted into its own stored defaults, so an unchanged
            # setting still has to be pushed.
            self._led_config_last = None
            self._led_config_ramp_last = None
            self._led_settings_last = None
            self._load_led_settings()
            # The reader has to be running before the settings are pushed: it is what
            # collects the strip's OK:CFG / OK:RAMP acks the verified send waits for.
            self._start_led_reader(conn)
            self.apply_led_settings(persist=False)
            return
        
        # Not fatal - the strip keeps its own stored sequence - but the cause matters,
        # because a silent failure here looks exactly like "the setting did nothing".
        if failures:
            print("  ✗ Arduino/LED link unavailable - " + "; ".join(failures))

    def _start_led_reader(self, conn):
        """Read the Nano's status lines on a background thread.

        The link was write-only, so the strip could not report anything: no health, no
        version, no error. The firmware now emits `STATUS:` once a second, and this turns
        it into `self.led_status` for `/api/telemetry` and the app's diagnostics row.
        """
        self.led_status = {'connected': True}
        stop = getattr(self, '_led_reader_stop', None)
        if stop is not None:
            stop.set()
        stop = threading.Event()
        self._led_reader_stop = stop

        def run():
            buf = b""
            while not stop.is_set():
                try:
                    chunk = conn.read(64)
                except Exception:
                    break
                if not chunk:
                    continue
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    line = raw.decode('ascii', 'replace').strip()
                    self._handle_led_line(line)
            if getattr(self, '_led_reader_stop', None) is stop:
                self.led_status = {'connected': False}

        threading.Thread(target=run, name="arduino-reader", daemon=True).start()

    def _handle_led_line(self, line: str):
        """Parse one line from the Nano into the status dict."""
        if line.startswith("STATUS:"):
            fields = {}
            for part in line[7:].split(','):
                key, _, value = part.partition('=')
                if key:
                    fields[key.strip()] = value.strip()
            try:
                self.led_status = {
                    'connected': True,
                    'can': fields.get('CAN') == '1',
                    'rpm': int(fields.get('RPM', 0)),
                    'sequence': int(fields.get('SEQ', 0)),
                    'error': fields.get('ERR') == '1',
                    'fps': int(fields.get('FPS', 0)),
                    'last_id': fields.get('LAST', ''),
                    'full_rpm': int(fields.get('FULL', 0)),
                    'start_rpm': int(fields.get('START', 0)),
                    'dim': fields.get('DIM') == '1',
                    'enabled': fields.get('EN', '1') == '1',
                    'color_mode': int(fields.get('MODE', 0)),
                    'shift_rpm': int(fields.get('SHIFT', 0)),
                    'shift_hz': int(fields.get('HZ', 0)),
                    # Latency evidence: the measured 0x201 period and the worst loop
                    # iteration in the last second. Together they say whether the strip
                    # is limited by the ECU, by a blocking write, or by its own
                    # resolution - the three candidates in ISSUE-23.
                    'period_us': int(fields.get('PER', 0)),
                    'max_loop_us': int(fields.get('LAG', 0)),
                    'demo_rpm': int(fields['DEMO']) if 'DEMO' in fields else None,
                    'updated': time.time(),
                }
            except ValueError:
                pass  # a partial line during a reset: keep the previous reading
        elif line.startswith("CFG:"):
            self.led_config_line = line
        elif line.startswith("OK:SEQ:"):
            self._led_ack_state['seq'] = True
            self._led_ack_event.set()
        elif line.startswith("OK:CFG"):
            self._led_ack_state['cfg'] = True
            self._led_ack_event.set()
        elif line.startswith("OK:RAMP"):
            self._led_ack_state['ramp'] = True
            self._led_ack_event.set()
        elif line.startswith("ERR:RAMP"):
            self._led_ack_state['ramp'] = False
            self._led_ack_event.set()

    @staticmethod
    def _arduino_answers(conn, timeout: float = 3.0) -> bool:
        """True when this port answers a PING with PONG within `timeout` seconds.

        Identity check rather than an existence check: both the Nano and the ESP32
        present a plain tty, and writing LED commands into the ESP32's stream is worse
        than not writing them at all. A live board answers on the first try; a board
        that was reset by the open answers once its sketch starts.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                conn.reset_input_buffer()
                conn.write(b"PING\n")
                read_deadline = time.time() + 0.45
                buf = b""
                while time.time() < read_deadline:
                    chunk = conn.read(32)
                    if not chunk:
                        continue
                    buf += chunk
                    if b"PONG" in buf:
                        return True
            except Exception:
                return False
        return False
    
    def _init_esp32_handler(self):
        """Initialize ESP32 serial handler for display sync"""
        if SERIAL_AVAILABLE and ESP32SerialHandler:
            print("  Initializing ESP32 serial...")
            self.esp32_handler = ESP32SerialHandler(
                self.telemetry, 
                on_screen_change=self._on_esp32_screen_change,
                on_setting_change=self._on_esp32_setting_change,
                on_settings_sync=self._on_esp32_settings_sync
            )
            # Set up selection change callback
            self.esp32_handler.on_selection_change = self._on_esp32_selection_change
            if self.esp32_handler.start():
                print("  ✓ ESP32 connected - display sync enabled")
                # Sync initial screen
                self._sync_esp32_screen()
                # Send initial settings to ESP32
                self._sync_settings_to_esp32()
                # Register SWC lock callback to sync lock state to ESP32
                if self.swc_handler:
                    self.swc_handler.add_lock_callback(self._on_nav_lock_changed)
                    print("  ✓ Navigation lock callback registered")
            else:
                print("  ✗ ESP32 serial failed - check USB connection")
                self.esp32_handler = None
        else:
            print("  ✗ Serial library not available - install pyserial")
        
        # Last, now that the ESP32 handler knows which port the display owns.
        try:
            self._init_arduino_serial()
        except Exception as e:
            print(f"  ✗ Arduino serial init failed: {e}")
    
    def _on_nav_lock_changed(self, locked: bool):
        """Callback when navigation lock state changes - sync to ESP32"""
        lock_status = "LOCKED" if locked else "UNLOCKED"
        print(f"Navigation {lock_status}")
        if self.esp32_handler:
            self.esp32_handler.send_nav_lock(locked)
    
    def _init_web_server(self):
        """Initialize web-based remote control server"""
        if WEB_SERVER_AVAILABLE and WebRemoteServer:
            print("  Initializing web remote server...")
            self.web_server = WebRemoteServer(self)
            try:
                port = int(os.environ.get('MX5_WEB_PORT', '5000'))
                if not 1 <= port <= 65535:
                    raise ValueError('port out of range')
            except ValueError:
                print(f"  Invalid MX5_WEB_PORT={os.environ.get('MX5_WEB_PORT')!r}; using 5000")
                port = 5000
            self.web_server.start(port=port)
            self.web_port = port
            self.web_host = getattr(self.web_server, 'host', None)
            print(f"  ✓ Web remote server initialized on port {port}")
        else:
            print("  ✗ Web server not available - install flask and flask-socketio")
    
    def _init_bt_link(self):
        """Start the Bluetooth link, which serves the same operations as the web API.

        Reuses the web server's LinkService when there is one, so both transports act on
        one roof controller and one set of settings rather than each holding its own
        copy. LinkService does not import flask, so Bluetooth still comes up on a Pi with
        no web server installed.

        A failure here is contained: the display, the web page and the USB tether all
        keep working, and the reason is printed rather than raised.
        """
        try:
            from bt_link import BtLink
        except Exception as e:
            print(f"  ✗ Bluetooth link unavailable: {e}")
            self.bt_link = None
            return

        service = getattr(self.web_server, 'link', None) if self.web_server else None
        if service is None:
            try:
                from link_service import LinkService
                service = LinkService(self)
            except Exception as e:
                print(f"  ✗ Bluetooth link unavailable: {e}")
                self.bt_link = None
                return

        self.bt_link = BtLink(service)
        if not self.bt_link.enabled:
            print("  - Bluetooth link disabled (MX5_BT=off)")
            return

        # Start it off the display's critical path.
        #
        # BtLink.start() waits for the BLE advertisement to register, and when a previous
        # instance's advertisement has not been released yet that wait is the full 35s
        # timeout before it gives up. This runs inside __init__, so on those boots the
        # display showed nothing at all for 35s - and it was the boots where the link was
        # already in trouble. The link coming up a second later costs nothing: the phone
        # polls for it.
        threading.Thread(target=self._run_bt_link, name='bt-link-start',
                         daemon=True).start()

    def _run_bt_link(self):
        """Start the transports and report what is actually listening."""
        try:
            if not self.bt_link.start():
                # Not fatal and not final: BtLink supervises itself and retries with
                # backoff, so this is the boot-time state and not the drive-time one.
                print(f"  - Bluetooth link not up yet ({self.bt_link.errors}); "
                      f"retrying in the background")
                return

            # Report what is actually listening, not just what was configured. The two
            # differ: SPP needs an SDP record that this BlueZ cannot publish, so a Pi
            # configured for `both` may be reachable over BLE only.
            detail = self.bt_link.status()
            up = [t for t in ('spp', 'ble') if t in detail]
            print(f"  ✓ Bluetooth link started: {' + '.join(up).upper()} "
                  f"(configured mode={self.bt_link.mode})")
            for transport, why in (self.bt_link.errors or {}).items():
                print(f"    - {transport.upper()} not up: {why}")
        except Exception as e:
            # A link failure must never take the display, the web remote or the tether
            # with it.
            print(f"  ✗ Bluetooth link failed to start: {e}")
    
    def _on_esp32_screen_change(self, screen_index: int):
        """Callback when ESP32 display changes screen via touch (bidirectional sync)"""
        # Map ESP32 screen index to Pi Screen enum
        # ESP32: 0=Overview, 1=RPM, 2=TPMS, 3=Engine, 4=GForce, 5=Diagnostics, 6=System, 7=Settings
        # Pi: 0=Overview, 1=RPM_SPEED, 2=TPMS, 3=ENGINE, 4=GFORCE, 5=DIAGNOSTICS, 6=SYSTEM, 7=SETTINGS
        if 0 <= screen_index <= 7:
            screens = list(Screen)
            if screen_index < len(screens):
                target_screen = screens[screen_index]
                # Only start transition if:
                # 1. Not already on this screen
                # 2. Not currently transitioning (Pi initiated the change)
                # 3. Not transitioning TO this screen already
                if (target_screen != self.current_screen and 
                    not self._is_transitioning() and
                    (not hasattr(self, 'transition_to_screen') or target_screen != self.transition_to_screen)):
                    direction = 'next' if screen_index > self.current_screen.value else 'prev'
                    self._start_transition(target_screen, 
                        TransitionType.SLIDE_LEFT if direction == 'next' else TransitionType.SLIDE_RIGHT)
                    print(f"Pi: Synced to screen {screen_index} ({target_screen.name})")
                else:
                    print(f"Pi: Screen {screen_index} already current/transitioning, skipping")
    
    def _on_esp32_setting_change(self, name: str, value: str):
        """Callback when ESP32 display changes a setting - sync to Pi settings"""
        changed = False
        text = str(value).strip()
        truthy = text.lower() in ("1", "true", "yes", "on")
        try:
            if name == "brightness":
                self.settings.brightness = parse_setting_value(name, text)
                changed = True
            elif name == "volume":
                self.settings.volume = parse_setting_value(name, text)
                self.sound.set_volume(self.settings.volume)
                changed = True
            elif name == "shift_rpm":
                self.settings.shift_rpm = parse_setting_value(name, text)
                changed = True
            elif name == "redline_rpm":
                self.settings.redline_rpm = parse_setting_value(name, text)
                changed = True
            elif name == "use_mph":
                self.settings.use_mph = truthy
                changed = True
            elif name == "tire_low_psi":
                self.settings.tire_low_psi = parse_setting_value(name, text)
                changed = True
            elif name == "tire_high_psi":
                self.settings.tire_high_psi = parse_setting_value(name, text)
                changed = True
            elif name == "coolant_warn":
                self.settings.coolant_warn_f = parse_setting_value(name, text)
                changed = True
            elif name == "clutch_display_mode":
                self.settings.clutch_display_mode = parse_setting_value(name, text)
                changed = True
            elif name == "overview_follow_scheme":
                self.settings.overview_follow_scheme = parse_setting_value(name, text)
                changed = True
            elif name == "demo_mode":
                new_demo = truthy
                if new_demo != self.settings.demo_mode:
                    self.settings.demo_mode = new_demo
                    self._on_data_source_changed()
                changed = True
            elif name == "led_sequence":
                new_seq = int(text)
                if 1 <= new_seq <= LED_SEQ_COUNT:
                    self.settings.led_sequence = new_seq
                    self._send_led_sequence_to_arduino()
                    self._save_led_settings()
                    changed = True
            elif name == "timeout":
                # Screen timeout - Pi doesn't use this currently but store it
                pass
        except (TypeError, ValueError) as e:
            print(f"Pi: Ignoring invalid ESP32 setting {name}={value!r}: {e}")
            return
        
        if changed:
            self._save_settings()
            print(f"Pi: Setting synced from ESP32 - {name}={value}")
    
    def _on_esp32_selection_change(self, index: int):
        """Callback when ESP32 settings selection changes - sync to Pi"""
        if self.current_screen == Screen.SETTINGS:
            items = self._get_settings_items()
            if 0 <= index < len(items):
                self.settings_selection = index
                print(f"Pi: Selection synced from ESP32 - index {index}")
    
    def _sync_selection_to_esp32(self):
        """Send current settings selection to ESP32"""
        if self.esp32_handler and self.esp32_handler.connected:
            self.esp32_handler.send_selection(self.settings_selection)
    
    def _led_send_verified(self, lines, expect, attempts: int = 4, timeout: float = 0.35) -> bool:
        """Write command lines to the strip and wait for its acknowledgements.

        Every SEQ:/CFG:/RAMP: line is answered (OK:SEQ:n, OK:CFG, OK:RAMP or ERR:RAMP),
        but the Nano cannot always hear it: strip.show() holds interrupts off for
        ~0.6 ms while the AVR's USART buffers two bytes, so a line that arrives during
        a repaint loses characters and is ignored. At boot the Pi's burst lands right as
        the board repaints, which left the strip on its default blue ramp for the whole
        drive. The collision cannot be prevented from this side, so confirm the ack and
        resend until it comes back.
        """
        if not (hasattr(self, 'arduino_serial') and self.arduino_serial
                and self.arduino_serial.is_open):
            return False
        payload = ("\n".join(lines) + "\n").encode()
        with self._led_ack_lock:
            for attempt in range(attempts):
                for key in expect:
                    self._led_ack_state[key] = None
                self._led_ack_event.clear()
                try:
                    self.arduino_serial.write(payload)
                except Exception as e:
                    print(f"Pi: Failed to send {lines[0].split(':')[0]} to the strip: {e}")
                    return False
                deadline = time.time() + timeout
                while time.time() < deadline:
                    states = [self._led_ack_state.get(key) for key in expect]
                    if all(state is True for state in states):
                        return True
                    if any(state is False for state in states):
                        break  # ERR:RAMP: the strip received a broken line, resend now
                    self._led_ack_event.wait(0.05)
                if attempt + 1 < attempts:
                    print(f"Pi: LED strip did not acknowledge {lines[0].split(':')[0]} "
                          f"(attempt {attempt + 1}/{attempts}), resending")
            print(f"Pi: WARNING LED strip never acknowledged {'/'.join(expect)}")
            return False

    def _send_led_sequence_to_arduino(self):
        """Send LED sequence command to Arduino via dedicated serial port"""
        if not (hasattr(self, 'arduino_serial') and self.arduino_serial and self.arduino_serial.is_open):
            # Arduino serial not connected - this is normal if not wired up
            return
        if self._led_send_verified([f"SEQ:{self.settings.led_sequence}"], ['seq']):
            print(f"Pi: Sent LED sequence {self.settings.led_sequence} to Arduino")
    
    def _send_led_config(self):
        """Send the ramp / brightness / dimming / behavior configuration to the Arduino.

        The strip's colors used to be compiled in. They are now runtime settings so it
        can follow the phone's theme, which means the Pi has to forward them on connect
        and whenever one changes. A missing link is not an error: the strip simply keeps
        the values it already has.
        """
        if not (hasattr(self, 'arduino_serial') and self.arduino_serial and self.arduino_serial.is_open):
            return
        try:
            cfg = []
            if self.settings.led_theme_dim >= 0:
                cfg.append(f"theme={self.settings.led_theme_dim}")
            if self.settings.led_brightness >= 0:
                cfg.append(f"bright={self.settings.led_brightness}")
            cfg.append(f"en={1 if self.settings.led_enabled else 0}")
            cfg.append(f"mode={1 if self.settings.led_color_mode else 0}")
            cfg.append(f"shift={self.settings.led_shift_rpm}")
            cfg.append(f"hz={self.settings.led_shift_hz}")
            cfg.append(f"scol={self.settings.led_shift_color}")
            line = "CFG:" + ",".join(cfg)
            # The dedupe below still earns its keep - a slider drag produces far more
            # updates than any link should carry - even though 115200 baud now has
            # ~11,520 bytes a second to spend instead of 960.
            ramp_line = f"RAMP:{self.settings.led_ramp}" if self.settings.led_ramp else None
            if (line == getattr(self, '_led_config_last', None)
                    and ramp_line == getattr(self, '_led_config_ramp_last', None)):
                return
            lines = [line] + ([ramp_line] if ramp_line else [])
            expect = ['cfg'] + (['ramp'] if ramp_line else [])
            # Only remembered once the strip confirms it: a line lost to a repaint has
            # to be retried on the next update, not written off as already sent.
            if self._led_send_verified(lines, expect):
                self._led_config_last = line
                self._led_config_ramp_last = ramp_line
                print("Pi: Sent LED configuration to Arduino "
                      f"(ramp={'yes' if self.settings.led_ramp else 'default'}, "
                      f"theme={self.settings.led_theme_dim}, "
                      f"en={self.settings.led_enabled}, "
                      f"shift={self.settings.led_shift_rpm}@{self.settings.led_shift_hz}Hz)")
        except Exception as e:
            print(f"Pi: Failed to send LED configuration: {e}")

    # -- LED settings persistence --------------------------------------------
    #
    # The Pi had no settings file at all, so every restart reverted the strip to whatever
    # the Nano's EEPROM said and the phone's choices looked like they had been ignored.
    # The Nano still persists its own copy; this one restores what the *Pi* should send,
    # so the two agree after a Pi-only reboot.

    @staticmethod
    def _led_settings_path() -> str:
        state_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 '..', '..', '..', 'state')
        return os.path.abspath(os.path.join(state_dir, 'led_settings.json'))

    @staticmethod
    def _settings_path() -> str:
        return default_settings_path()

    def _load_settings(self):
        """Restore brightness/volume/units/theme/etc across Pi restarts."""
        applied = load_persisted_settings(self._settings_path(), self.settings)
        if applied:
            print(f"Pi: Restored {len(applied)} settings from settings.json")
        self._settings_last = settings_payload(self.settings)

    def _save_settings(self):
        """Persist non-LED settings, skipping no-op slider updates."""
        lock = getattr(self, '_settings_lock', None)
        if lock is None:
            lock = self._settings_lock = threading.RLock()
        with lock:
            payload = settings_payload(self.settings)
            if payload == getattr(self, '_settings_last', None):
                return
            try:
                save_persisted_settings(self._settings_path(), self.settings)
                self._settings_last = payload
            except Exception as e:
                print(f"Pi: Could not save settings: {e}")

    LED_PERSISTED_KEYS = (
        'led_enabled', 'led_color_mode', 'led_sequence', 'led_brightness',
        'led_theme_dim', 'led_ramp', 'led_shift_rpm', 'led_shift_hz', 'led_shift_color',
    )

    def _load_led_settings(self):
        """Restore the LED settings from disk, if a previous run wrote any."""
        path = self._led_settings_path()
        try:
            with open(path, 'r') as f:
                stored = json.load(f)
        except FileNotFoundError:
            return
        except Exception as e:
            print(f"Pi: Could not read {path}: {e}")
            return
        if not isinstance(stored, dict):
            print(f"Pi: Ignoring invalid LED settings in {path}: expected an object")
            return
        applied = []
        for key in self.LED_PERSISTED_KEYS:
            if key not in stored:
                continue
            value = stored[key]
            if key in ('led_ramp', 'led_shift_color'):
                if not isinstance(value, str):
                    continue
            elif isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            setattr(self.settings, key, value)
            applied.append(key)
        if applied:
            print(f"Pi: Restored {len(applied)} LED settings from {os.path.basename(path)}")

    def _save_led_settings(self):
        """Write the LED settings so a Pi restart does not undo the app's choices."""
        lock = getattr(self, '_settings_lock', None)
        if lock is None:
            lock = self._settings_lock = threading.RLock()
        with lock:
            payload = {k: getattr(self.settings, k) for k in self.LED_PERSISTED_KEYS}
            # A slider drag calls this on every tick; identical payloads are already on disk.
            if payload == getattr(self, '_led_settings_last', None):
                return
            path = self._led_settings_path()
            temp = path + '.tmp'
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(temp, 'w') as f:
                    json.dump(payload, f, indent=2)
                os.replace(temp, path)
                self._led_settings_last = payload
            except Exception as e:
                print(f"Pi: Could not save LED settings: {e}")

    def apply_led_settings(self, persist: bool = True):
        """Push every LED setting to the strip, and remember it for the next boot."""
        self._send_led_sequence_to_arduino()
        self._send_led_config()
        if persist:
            self._save_led_settings()

    def send_led_command(self, command: str) -> bool:
        """Write one already-validated command line to the strip.

        Used by the bench commands (SELFTEST, IDENTIFY, DEMO) that the app's diagnostics
        group exposes. The reply comes back asynchronously on the reader thread, so this
        only reports whether the bytes reached the port.
        """
        if not (hasattr(self, 'arduino_serial') and self.arduino_serial and self.arduino_serial.is_open):
            return False
        try:
            self.arduino_serial.write((command + "\n").encode())
            return True
        except Exception as e:
            print(f"Pi: Failed to send {command!r} to the strip: {e}")
            return False
    
    def _on_esp32_settings_sync(self, settings_dict: dict):
        """Callback when ESP32 sends all settings - full sync to Pi"""
        for name, value in settings_dict.items():
            self._on_esp32_setting_change(name, value)
        print(f"Pi: Full settings sync from ESP32 complete ({len(settings_dict)} settings)")
    
    def _sync_settings_to_esp32(self):
        """Send all current Pi settings to ESP32 for initial sync"""
        if self.esp32_handler and self.esp32_handler.connected:
            self.esp32_handler.send_all_settings(self.settings)
            print("Pi: Sent initial settings to ESP32")
    
    def _on_data_source_changed(self):
        """Called when demo_mode setting is toggled"""
        # Reset telemetry data when switching modes
        self.telemetry = TelemetryData()
        
        # Reinitialize data sources
        self._init_data_sources()
        
        # Update handlers to use new telemetry object
        if self.can_handler:
            self.can_handler.telemetry = self.telemetry
        if self.esp32_handler:
            self.esp32_handler.telemetry = self.telemetry
    
    def _load_car_image(self):

        """Load and prepare car silhouette image for TPMS display"""
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
        possible_paths = [
            os.path.join(repo_root, 'display', 'output-onlinepngtools.png'),
            os.path.join(repo_root, 'resources', 'car_topdown.png'),
        ]
        
        for path in possible_paths:
            try:
                if os.path.exists(path):
                    # convert_alpha() needs a video mode, which headless mode deliberately
                    # has not set. The loaded PNG already carries per-pixel alpha, so it
                    # can be scaled and blitted directly there.
                    img = pygame.image.load(path)
                    if not self.headless:
                        img = img.convert_alpha()
                    # Scale for full TPMS screen (target ~200px wide)
                    scale = 200 / img.get_width()
                    new_w = 200
                    new_h = int(img.get_height() * scale)
                    self.car_image = pygame.transform.smoothscale(img, (new_w, new_h))
                    
                    # Scale for overview mini TPMS (target ~80px wide)
                    scale_small = 80 / img.get_width()
                    small_w = 80
                    small_h = int(img.get_height() * scale_small)
                    self.car_image_small = pygame.transform.smoothscale(img, (small_w, small_h))
                    
                    print(f"Loaded car image from: {path}")
                    return
            except Exception as e:
                print(f"Failed to load {path}: {e}")
        
        print("Warning: Could not load car image, using rectangle placeholder")
    
    def run(self):
        """Main application loop"""
        running = True
        
        print("=" * 60)
        print("MX5 Telemetry - Raspberry Pi Display")
        print("=" * 60)
        print(f"Render Resolution: {PI_WIDTH}x{PI_HEIGHT}")
        print(f"Display Resolution: {self.display_width}x{self.display_height}")
        print(f"Scale Output: {self.scale_output}")
        print(f"Demo Mode: {self.settings.demo_mode}")
        print()
        print("Controls:")
        print("  Up / W     = Previous screen (RES+)")
        print("  Down / S   = Next screen (SET-)")
        print("  Right / D  = Increase value (VOL+)")
        print("  Left / A   = Decrease value (VOL-)")
        print("  Enter      = Select / Edit (ON/OFF)")
        print("  Esc / B    = Back / Exit (CANCEL)")
        print("  Space      = Toggle sleep mode")
        print("  L          = Toggle navigation lock")
        print("  Q          = Quit")
        print("=" * 60)
        
        while running:
            # Handle events
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    # Track SPACE key press time for 3-second hold detection
                    if event.key == pygame.K_SPACE:
                        self.space_key_pressed_time = time.time()
                        self.space_key_hold_triggered = False
                    
                    # Handle exit confirmation dialog
                    if self.show_exit_dialog:
                        if event.key == pygame.K_y or event.key == pygame.K_RETURN:
                            running = False  # Yes, exit
                        elif event.key == pygame.K_n or event.key == pygame.K_ESCAPE:
                            self.show_exit_dialog = False  # No, cancel
                        continue
                    
                    # ESC key shows exit confirmation
                    if event.key == pygame.K_ESCAPE:
                        self.show_exit_dialog = True
                        continue
                    
                    button = self._key_to_button(event.key)
                    if button == ButtonEvent.NONE:
                        if event.key == pygame.K_q:
                            self.show_exit_dialog = True  # Q also shows confirmation
                    else:
                        # Don't handle ENTER immediately - wait to see if it's held for 3s
                        if button != ButtonEvent.ON_OFF:
                            self._handle_button(button)
                
                elif event.type == pygame.KEYUP:
                    # Handle SPACE key release
                    if event.key == pygame.K_SPACE:
                        try:
                            hold_duration = time.time() - self.space_key_pressed_time if self.space_key_pressed_time > 0 else 0
                            self.space_key_pressed_time = 0
                            
                            print(f"DEBUG: SPACE released, hold_duration={hold_duration:.2f}s, hold_triggered={self.space_key_hold_triggered}")
                            
                            # If released before 3 seconds and not used for lock toggle, treat as normal button press
                            if not self.space_key_hold_triggered and hold_duration < 3.0:
                                print(f"DEBUG: Calling _handle_button(ButtonEvent.ON_OFF)")
                                self._handle_button(ButtonEvent.ON_OFF)
                            
                            self.space_key_hold_triggered = False
                        except Exception as e:
                            print(f"ERROR in SPACE KEYUP handler: {e}")
                            import traceback
                            traceback.print_exc()
            
            # Poll for steering wheel control buttons from CAN bus (MS-CAN)
            if self.swc_handler:
                for swc_button in self.swc_handler.poll_buttons():
                    self._on_swc_button(swc_button)
            
            # Check for SPACE key hold (3 seconds to toggle navigation lock)
            if self.space_key_pressed_time > 0 and not self.space_key_hold_triggered:
                hold_duration = time.time() - self.space_key_pressed_time
                if hold_duration >= 3.0:
                    # Toggle navigation lock
                    if self.swc_handler:
                        self.swc_handler.toggle_nav_lock()
                        self.space_key_hold_triggered = True
            
            # Update data source
            if self.settings.demo_mode and not self.sleeping:
                # Demo mode: simulate data for testing
                self._update_demo()
            # Real mode: CAN handler reads data automatically in background thread
            # Real mode: ESP32 handler receives TPMS/IMU data automatically
            
            # Update MPG calculator with latest telemetry data.
            # speed_kmh is km/h throughout the system; everything MPG-shaped is MPH.
            speed_mph = self.telemetry.speed_kmh * 0.621371
            maf = self.telemetry.maf
            maf_age = time.time() - self.telemetry.maf_timestamp
            maf_fresh = maf_age <= MAX_MAF_AGE_SEC

            if self.mpg_calculator:
                engine_running = self.telemetry.rpm > 0
                
                # Update calculator
                self.mpg_calculator.update(
                    speed_mph=speed_mph,
                    # The averaged tank level, not the hysteresis-filtered one the
                    # panel shows: the deadband is there to stop the number
                    # twitching, and it would be a 1.5% measurement error here.
                    raw_fuel_pct=self.telemetry.fuel_level_average,
                    engine_running=engine_running,
                    maf_gps=maf,
                    maf_fresh=maf_fresh,
                )
                
                # Copy calculated values back to telemetry for display/transmission
                self.telemetry.average_mpg = self.mpg_calculator.average_mpg
                self.telemetry.range_miles = self.mpg_calculator.range_miles
                self.telemetry.average_mpg_source = self.mpg_calculator.average_mpg_source

            # Instantaneous MPG from mass air flow (OBD-II PID 0x10).
            #
            # This used to sit inside the `if self.mpg_calculator:` block above,
            # which made one feature depend on an unrelated one: the calculator's
            # import is optional, and a missing/broken mpg_calculator.py would
            # blank the INST MPG card while the MAF data it needs was arriving
            # perfectly. It is computed here, outside that block, from the sample
            # the CAN reader stores.
            #
            # The formula, the guards and the "no reading vs 0 mpg" distinction
            # all live in instant_mpg.py so they can be tested without a car.
            self.telemetry.instant_mpg = self.instant_mpg_calc.update(
                speed_mph=speed_mph,
                maf_gps=maf,
                maf_age_sec=maf_age,
            )
            self.telemetry.instant_mpg_valid = self.instant_mpg_calc.valid
            
            # Update lap timer if running (independent of demo mode)
            if self.lap_timer_running:
                self.telemetry.lap_time_ms = int(time.time() * 1000 - self.lap_timer_start_time)

            # Is the CAN bus actually talking? The round display's boot screen waits for
            # this (field 19 of the TEL: line) rather than for the Pi link being up: the
            # Pi starts streaming zeros seconds before the first 0x201 lands, and leaving
            # the animation then is what put a dashboard of "--" on the panel. Demo mode
            # counts as live - it is the bench's stand-in for the bus.
            self.telemetry.can_live = bool(
                self.settings.demo_mode
                or (self.can_handler and self.can_handler.is_receiving_data()))
            
            # Forward telemetry to ESP32 at a fixed 30 Hz, independent of frame rate.
            #
            # This used to count frames ("every 2 frames at 60fps"), which quietly became
            # 5 Hz once the loop ran headless at 10 Hz, so the round display's RPM lagged
            # badly behind the engine. A wall-clock interval keeps the rate whatever the
            # loop is doing, which matters because the LED strip reads CAN directly at
            # 100 Hz and is already far ahead of the panel it sits next to.
            if self.esp32_handler and self.esp32_handler.connected:
                now_tx = time.time()
                if now_tx - self._last_esp32_send >= ESP32_TX_INTERVAL:
                    self._last_esp32_send = now_tx
                    self.esp32_handler.send_telemetry()
            
            # Render
            if self.headless:
                # Skip the entire draw and present. This is the part that cost a core:
                # the loop redrew 800x480, scaled it and flipped it every 16 ms whether
                # or not anything had changed. 10 Hz is plenty to pace the housekeeping
                # (MPG maths, lap timer, ESP32 forward tick) that still has to happen.
                self.clock.tick(HEADLESS_HZ)
            else:
                self._render()

                # Draw exit dialog on top if active
                if self.show_exit_dialog:
                    self._render_exit_dialog()

                # Scale render surface to display if needed
                if self.scale_output:
                    scaled = pygame.transform.scale(self.screen, (self.display_width, self.display_height))
                    self.display_surface.blit(scaled, (0, 0))

                pygame.display.flip()
                self.clock.tick(60)  # 60 FPS for smooth G-force ball movement
        
        # Cleanup
        if getattr(self, '_led_reader_stop', None):
            self._led_reader_stop.set()
        if self.arduino_serial:
            try:
                self.arduino_serial.close()
            except Exception:
                pass
            self.arduino_serial = None
        if self.bt_link:
            self.bt_link.stop()
        if self.web_server:
            self.web_server.stop()
        if self.mpg_calculator:
            self.mpg_calculator.stop()
        if self.can_handler:
            self.can_handler.stop()
        if self.esp32_handler:
            self.esp32_handler.stop()
        if self.voltage_monitor:
            self.voltage_monitor.stop()
        pygame.quit()
    
    def _on_swc_button(self, button: ButtonEvent):
        """Callback for steering wheel control button events from CAN bus
        
        NOTE: Only cruise control buttons are available (ON_OFF, CANCEL, RES_PLUS, SET_MINUS).
        Volume/audio buttons are NOT readable on the MS-CAN bus.
        
        Navigation lock: When locked, all button presses are ignored to prevent
        accidental changes while driving. Lock/unlock via 3-second ON_OFF hold.
        """
        if button == ButtonEvent.NONE:
            return
        
        # Check if navigation is locked (ignore all buttons when locked)
        if self.swc_handler and self.swc_handler.is_nav_locked():
            # Silently ignore - lock toggle is handled by swc_handler hold detection
            return
        
        # Route to normal button handler
        self._handle_button(button)
    
    def _key_to_button(self, key) -> ButtonEvent:
        """Map keyboard to SWC buttons (cruise control only)
        
        Navigation scheme:
        - UP: RES_PLUS (previous page)
        - DOWN: SET_MINUS (next page)
        - SPACE: ON_OFF (select / hold 3s to lock)
        """
        mapping = {
            # UP - RES_PLUS: Previous page
            pygame.K_UP: ButtonEvent.RES_PLUS,
            # DOWN - SET_MINUS: Next page
            pygame.K_DOWN: ButtonEvent.SET_MINUS,
            # SELECT - ON_OFF: Select / Hold 3s to toggle lock
            pygame.K_SPACE: ButtonEvent.ON_OFF,
        }
        return mapping.get(key, ButtonEvent.NONE)
    
    def change_screen(self, screen_index: int):
        """Change to a specific screen by index (for web remote API)"""
        screens = list(Screen)
        if 0 <= screen_index < len(screens):
            target_screen = screens[screen_index]
            if target_screen != self.current_screen:
                # Determine direction for transition
                direction = 'next' if screen_index > self.current_screen.value else 'prev'
                self._navigate_to_screen(target_screen, direction)
                # Notify web clients
                if self.web_server:
                    self.web_server.notify_screen_change(screen_index)
            else:
                # Already on this page, but that says nothing about the ESP32: its panel
                # can have been moved by its own touch screen since, and it never reports
                # back. So a request for the page we are already on still has to be
                # forwarded, otherwise picking a page on the phone appears to do nothing
                # whenever the round display had drifted elsewhere.
                self._sync_esp32_screen_for_transition(target_screen)
    
    def _handle_button(self, button: ButtonEvent):
        """Handle button press"""
        if self.current_screen == Screen.SETTINGS:
            self._handle_settings_button(button)
        elif self.current_screen == Screen.RPM_SPEED:
            self._handle_lap_timer_button(button)
        else:
            self._handle_navigation_button(button)
    
    def _handle_navigation_button(self, button: ButtonEvent):
        """Handle normal screen navigation with transitions
        
        Cruise control navigation scheme:
        - RES_PLUS (UP): Previous screen
        - SET_MINUS (DOWN): Next screen
        - ON_OFF: No action (used only for lap timer and settings)
        - CANCEL: Go to Overview screen
        """
        screens = list(Screen)
        
        # ON_OFF button does nothing on navigation screens (only used in settings/lap timer)
        if button == ButtonEvent.ON_OFF:
            print(f"DEBUG: ON_OFF pressed on {self.current_screen.name} - ignoring")
            return
        
        # Determine target screen based on button
        if button == ButtonEvent.RES_PLUS:
            # UP - previous screen
            if self._is_transitioning():
                # Update transition target to previous from current target
                current_idx = screens.index(self.transition_to_screen)
                new_idx = (current_idx - 1) % len(screens)
                self._update_transition_target(screens[new_idx], 'prev')
            else:
                idx = screens.index(self.current_screen)
                idx = (idx - 1) % len(screens)
                self._navigate_to_screen(screens[idx], 'prev')
        elif button == ButtonEvent.SET_MINUS:
            # DOWN - next screen
            if self._is_transitioning():
                # Update transition target to next from current target
                current_idx = screens.index(self.transition_to_screen)
                new_idx = (current_idx + 1) % len(screens)
                self._update_transition_target(screens[new_idx], 'next')
            else:
                idx = screens.index(self.current_screen)
                idx = (idx + 1) % len(screens)
                self._navigate_to_screen(screens[idx], 'next')
        elif button == ButtonEvent.CANCEL:
            # CANCEL - Go back to Overview
            if not self._is_transitioning():
                self._navigate_to_screen(Screen.OVERVIEW, 'prev')
    
    def _update_transition_target(self, new_target: Screen, direction: str):
        """Update the transition target during an active transition"""
        if new_target == self.transition_to_screen:
            return  # Already going there
        
        # Update destination
        self.transition_to_screen = new_target
        
        # Re-render the new destination screen
        saved_screen = self.screen
        self.screen = self.transition_surface_new
        saved_current = self.current_screen
        self.current_screen = new_target
        self._render_screen_content()
        self.current_screen = saved_current
        self.screen = saved_screen
        
        # Sync ESP32 to new target
        self._sync_esp32_screen_for_transition(new_target)
        print(f"Updated transition target to: {new_target.name}")
    
    def _sync_esp32_screen(self):
        """Sync ESP32 display to match Pi screen (all 8 screens)"""
        if self.esp32_handler:
            # Map Pi screens to ESP32 screens (ESP32 has 8 screens: 0-7)
            # Pi: OVERVIEW=0, RPM_SPEED=1, TPMS=2, ENGINE=3, GFORCE=4, DIAGNOSTICS=5, SYSTEM=6, SETTINGS=7
            # ESP: OVERVIEW=0, RPM=1, TPMS=2, ENGINE=3, GFORCE=4, DIAGNOSTICS=5, SYSTEM=6, SETTINGS=7
            screen_idx = self.current_screen.value
            if screen_idx <= 7:
                self.esp32_handler.send_screen_change(screen_idx)
    
    # === PAGE TRANSITION ANIMATION METHODS ===
    
    def _is_transitioning(self) -> bool:
        """Check if a page transition is in progress"""
        return self.transition_type != TransitionType.NONE
    
    def _ease_out_cubic(self, t: float) -> float:
        """Easing function - smooth deceleration"""
        return 1.0 - pow(1.0 - t, 3)
    
    def _ease_in_out_quad(self, t: float) -> float:
        """Easing function - smooth acceleration and deceleration"""
        if t < 0.5:
            return 2 * t * t
        return 1 - pow(-2 * t + 2, 2) / 2
    
    def _start_transition(self, to_screen: Screen, transition_type: TransitionType):
        """Start a page transition animation"""
        if to_screen == self.current_screen:
            return  # No transition needed
        
        # Capture current screen to offscreen surface
        self.transition_surface_old = self.screen.copy()
        
        # Set up transition state
        self.transition_from_screen = self.current_screen
        self.transition_to_screen = to_screen
        self.transition_type = transition_type
        self.transition_start_time = time.time()
        self.transition_progress = 0.0
        
        # Render destination screen to offscreen surface
        self.transition_surface_new = pygame.Surface((PI_WIDTH, PI_HEIGHT))
        saved_screen = self.screen
        self.screen = self.transition_surface_new
        self.current_screen = to_screen
        self._render_screen_content()
        self.current_screen = self.transition_from_screen
        self.screen = saved_screen
        
        print(f"Starting transition: {self.transition_from_screen.name} -> {to_screen.name}")
    
    def _update_transition(self):
        """Update transition animation progress"""
        if self.transition_type == TransitionType.NONE:
            return
        
        elapsed = time.time() - self.transition_start_time
        self.transition_progress = elapsed / self.transition_duration
        
        if self.transition_progress >= 1.0:
            # Transition complete
            self.transition_progress = 1.0
            self.current_screen = self.transition_to_screen
            self.transition_type = TransitionType.NONE
            self.transition_surface_old = None
            self.transition_surface_new = None
            print(f"Transition complete, now on: {self.current_screen.name}")
    
    def _render_transition(self):
        """Render the transition animation effect"""
        if self.transition_type == TransitionType.NONE:
            return
        
        eased = self._ease_out_cubic(self.transition_progress)
        
        if self.transition_type == TransitionType.SLIDE_LEFT:
            # Old screen slides left, new slides in from right
            offset = int(PI_WIDTH * eased)
            if self.transition_surface_old:
                self.screen.blit(self.transition_surface_old, (-offset, 0))
            if self.transition_surface_new:
                self.screen.blit(self.transition_surface_new, (PI_WIDTH - offset, 0))
            # Draw accent line at transition edge
            line_x = PI_WIDTH - offset
            pygame.draw.rect(self.screen, COLOR_ACCENT, (line_x - 2, 0, 4, PI_HEIGHT))
            
        elif self.transition_type == TransitionType.SLIDE_RIGHT:
            # Old screen slides right, new slides in from left
            offset = int(PI_WIDTH * eased)
            if self.transition_surface_old:
                self.screen.blit(self.transition_surface_old, (offset, 0))
            if self.transition_surface_new:
                self.screen.blit(self.transition_surface_new, (offset - PI_WIDTH, 0))
            # Draw accent line at transition edge
            line_x = offset
            pygame.draw.rect(self.screen, COLOR_ACCENT, (line_x - 2, 0, 4, PI_HEIGHT))
            
        elif self.transition_type == TransitionType.FADE:
            # Crossfade between screens
            if self.transition_surface_old:
                self.transition_surface_old.set_alpha(int(255 * (1 - eased)))
                self.screen.blit(self.transition_surface_old, (0, 0))
            if self.transition_surface_new:
                self.transition_surface_new.set_alpha(int(255 * eased))
                self.screen.blit(self.transition_surface_new, (0, 0))
                
        elif self.transition_type == TransitionType.ZOOM:
            # Zoom out old, zoom in new
            if eased < 0.5:
                # First half: zoom out old screen
                scale = 1.0 - eased
                if self.transition_surface_old and scale > 0.1:
                    w = int(PI_WIDTH * scale)
                    h = int(PI_HEIGHT * scale)
                    scaled = pygame.transform.scale(self.transition_surface_old, (w, h))
                    x = (PI_WIDTH - w) // 2
                    y = (PI_HEIGHT - h) // 2
                    self.screen.fill(COLOR_BG_DARK)
                    self.screen.blit(scaled, (x, y))
            else:
                # Second half: zoom in new screen
                scale = (eased - 0.5) * 2
                if self.transition_surface_new:
                    w = int(PI_WIDTH * scale)
                    h = int(PI_HEIGHT * scale)
                    if w > 10 and h > 10:
                        scaled = pygame.transform.scale(self.transition_surface_new, (w, h))
                        x = (PI_WIDTH - w) // 2
                        y = (PI_HEIGHT - h) // 2
                        self.screen.fill(COLOR_BG_DARK)
                        self.screen.blit(scaled, (x, y))
    
    def _render_screen_content(self):
        """Render just the screen content (for transition capture)"""
        self.screen.fill(COLOR_BG_DARK)
        renderers = {
            Screen.OVERVIEW: self._render_overview,
            Screen.RPM_SPEED: self._render_rpm_speed,
            Screen.TPMS: self._render_tpms,
            Screen.ENGINE: self._render_engine,
            Screen.GFORCE: self._render_gforce,
            Screen.DIAGNOSTICS: self._render_diagnostics,
            Screen.SYSTEM: self._render_system,
            Screen.SETTINGS: self._render_settings,
        }
        renderers[self.current_screen]()
        
        # Title bar
        pygame.draw.rect(self.screen, (30, 30, 45), (0, 0, PI_WIDTH, 50))
        title = SCREEN_NAMES[self.current_screen]
        txt = self.font_small.render(title, True, COLOR_WHITE)
        self.screen.blit(txt, (20, 8))
        
        # Screen indicator dots
        screens = list(Screen)
        dot_x = PI_WIDTH - 20 - len(screens) * 18
        for i, scr in enumerate(screens):
            color = COLOR_ACCENT if scr == self.current_screen else COLOR_DARK_GRAY
            pygame.draw.circle(self.screen, color, (dot_x + i * 18, 25), 6)
    
    def _navigate_to_screen(self, to_screen: Screen, direction: str = 'auto'):
        """Navigate to a screen with animation"""
        print(f"DEBUG: _navigate_to_screen called: {self.current_screen.name} -> {to_screen.name}")
        if to_screen == self.current_screen:
            return

        if self.headless:
            # No animation and no drawing. _update_transition() is what actually advances
            # current_screen, and it runs inside _render(), which headless skips: animating
            # here would leave the app stuck on the old screen while the API reported
            # success. Change over immediately, but still tell the ESP32 panel, which is a
            # separate display and is still in use.
            self.transition_type = TransitionType.NONE
            self.transition_progress = 1.0
            self.transition_surface_old = None
            self.transition_surface_new = None
            self.current_screen = to_screen
            try:
                self.sound.play('navigate')
            except Exception:
                # No audio device without the HDMI output; a missing blip must not turn a
                # working screen change into a failed request.
                pass
            self._sync_esp32_screen_for_transition(to_screen)
            print(f"DEBUG: headless screen change completed: {to_screen.name}")
            return
        
        # Determine transition type based on direction
        if direction == 'next' or (direction == 'auto' and to_screen.value > self.current_screen.value):
            trans_type = TransitionType.SLIDE_LEFT
        elif direction == 'prev' or (direction == 'auto' and to_screen.value < self.current_screen.value):
            trans_type = TransitionType.SLIDE_RIGHT
        else:
            trans_type = TransitionType.SLIDE_LEFT
        
        self._start_transition(to_screen, trans_type)
        self.sound.play('navigate')
        self._sync_esp32_screen_for_transition(to_screen)
        print(f"DEBUG: _navigate_to_screen completed")
    
    def _sync_esp32_screen_for_transition(self, to_screen: Screen):
        """Sync ESP32 to destination screen during transition"""
        print(f"DEBUG: _sync_esp32_screen_for_transition called with {to_screen.name} (value={to_screen.value})")
        if self.esp32_handler:
            screen_idx = to_screen.value
            print(f"DEBUG: Sending screen change to ESP32: {screen_idx}")
            if screen_idx <= 7:
                self.esp32_handler.send_screen_change(screen_idx)
    
    # === END TRANSITION METHODS ===
    
    def _handle_lap_timer_button(self, button: ButtonEvent):
        """Handle lap timer controls on RPM/Speed screen
        
        Cruise control navigation:
        - RES_PLUS (UP): Previous screen
        - SET_MINUS (DOWN): Next screen  
        - ON_OFF: Start/Stop lap timer
        - CANCEL: Reset lap timer
        """
        import time
        
        # Ignore input during transitions
        if self._is_transitioning():
            return
        
        # Navigation still works
        if button == ButtonEvent.RES_PLUS:
            # UP - previous screen
            screens = list(Screen)
            idx = screens.index(self.current_screen)
            idx = (idx - 1) % len(screens)
            self._navigate_to_screen(screens[idx], 'prev')
        elif button == ButtonEvent.SET_MINUS:
            # DOWN - next screen
            screens = list(Screen)
            idx = screens.index(self.current_screen)
            idx = (idx + 1) % len(screens)
            self._navigate_to_screen(screens[idx], 'next')
        elif button == ButtonEvent.ON_OFF:
            # Enter/Select - Start/Stop lap timer
            if self.lap_timer_running:
                # Stop timer - record lap if better than best
                if self.telemetry.lap_time_ms > 0:
                    if self.telemetry.best_lap_ms == 0 or self.telemetry.lap_time_ms < self.telemetry.best_lap_ms:
                        self.telemetry.best_lap_ms = self.telemetry.lap_time_ms
                self.lap_timer_running = False
                self.sound.play('select')
            else:
                # Start timer
                self.lap_timer_running = True
                self.lap_timer_start_time = time.time() * 1000
                self.telemetry.lap_time_ms = 0
                self.sound.play('select')
        elif button == ButtonEvent.CANCEL:
            # Cancel/Back - Reset timer
            self.lap_timer_running = False
            self.telemetry.lap_time_ms = 0
            self.sound.play('back')
    
    def _handle_settings_button(self, button: ButtonEvent):
        """Handle settings screen navigation
        
        Cruise control navigation (settings screen):
        
        Normal mode (not editing):
        - RES_PLUS (UP): If at top setting, go to previous page. Otherwise, move selection up.
        - SET_MINUS (DOWN): If at bottom setting, go to next page. Otherwise, move selection down.
        - ON_OFF: Enter edit mode for selected setting
        - CANCEL: Exit to Overview screen
        
        Edit mode:
        - RES_PLUS (UP): Increase setting value
        - SET_MINUS (DOWN): Decrease setting value
        - ON_OFF: Confirm and exit edit mode
        - CANCEL: Cancel and exit edit mode
        """
        # Ignore input during transitions
        if self._is_transitioning():
            return
            
        items = self._get_settings_items()
        
        if self.settings_edit_mode:
            # In edit mode: UP/DOWN adjust value, ON_OFF/CANCEL exit
            if button == ButtonEvent.RES_PLUS:
                # UP - Increase value
                self._adjust_setting(1)
                self.sound.play('adjust')
            elif button == ButtonEvent.SET_MINUS:
                # DOWN - Decrease value
                self._adjust_setting(-1)
                self.sound.play('adjust')
            elif button == ButtonEvent.ON_OFF:
                # Confirm and exit edit mode
                self.settings_edit_mode = False
                self.sound.play('select')
            elif button == ButtonEvent.CANCEL:
                # Cancel and exit edit mode (could restore value, but just exit for now)
                self.settings_edit_mode = False
                self.sound.play('back')
        else:
            # Normal mode: navigate settings list, boundary transitions to pages
            if button == ButtonEvent.RES_PLUS:
                # UP - Move selection up, or go to previous page if at top
                if self.settings_selection > 0:
                    self.settings_selection -= 1
                    self.sound.play('navigate')
                    self._sync_selection_to_esp32()
                else:
                    # At top of settings - go to previous screen
                    screens = list(Screen)
                    idx = screens.index(self.current_screen)
                    idx = (idx - 1) % len(screens)
                    self.settings_selection = 0
                    self._navigate_to_screen(screens[idx], 'prev')
            elif button == ButtonEvent.SET_MINUS:
                # DOWN - Move selection down, or go to next page if at bottom
                if self.settings_selection < len(items) - 1:
                    self.settings_selection += 1
                    self.sound.play('navigate')
                    self._sync_selection_to_esp32()
                else:
                    # At bottom of settings - go to next screen
                    screens = list(Screen)
                    idx = screens.index(self.current_screen)
                    idx = (idx + 1) % len(screens)
                    self.settings_selection = 0
                    self._navigate_to_screen(screens[idx], 'next')
            elif button == ButtonEvent.ON_OFF:
                # Enter edit mode for current setting
                self.settings_edit_mode = True
                self.sound.play('select')
            elif button == ButtonEvent.CANCEL:
                # Exit settings to overview
                self.settings_selection = 0
                self._navigate_to_screen(Screen.OVERVIEW, 'prev')
                self.sound.play('adjust')
    
    def _adjust_setting(self, delta: int):
        """Adjust currently selected setting"""
        sel = self.settings_selection
        # Settings are now 0-indexed without Back button
        if sel == 0:  # Data Source (Demo Mode)
            self.settings.demo_mode = not self.settings.demo_mode
            self._on_data_source_changed()
            self._sync_setting_to_esp32("demo_mode", self.settings.demo_mode)
        elif sel == 1:  # Brightness
            self.settings.brightness = max(10, min(100, self.settings.brightness + delta * 5))
            self._sync_setting_to_esp32("brightness", self.settings.brightness)
        elif sel == 2:  # Volume
            self.settings.volume = max(0, min(100, self.settings.volume + delta * 5))
            self.sound.set_volume(self.settings.volume)
            self._sync_setting_to_esp32("volume", self.settings.volume)
        elif sel == 3:  # Shift RPM
            self.settings.shift_rpm = max(4000, min(7500, self.settings.shift_rpm + delta * 100))
            self._sync_setting_to_esp32("shift_rpm", self.settings.shift_rpm)
        elif sel == 4:  # Redline
            self.settings.redline_rpm = max(5000, min(8000, self.settings.redline_rpm + delta * 100))
            self._sync_setting_to_esp32("redline_rpm", self.settings.redline_rpm)
        elif sel == 5:  # Units
            self.settings.use_mph = not self.settings.use_mph
            self._sync_setting_to_esp32("use_mph", self.settings.use_mph)
        elif sel == 6:  # Low tire PSI
            self.settings.tire_low_psi = max(15, min(40, self.settings.tire_low_psi + delta * 0.5))
            self._sync_setting_to_esp32("tire_low_psi", self.settings.tire_low_psi)
        elif sel == 7:  # Coolant warn
            self.settings.coolant_warn_f = max(180, min(260, self.settings.coolant_warn_f + delta * 5))
            self._sync_setting_to_esp32("coolant_warn", self.settings.coolant_warn_f)
        elif sel == 8:  # LED Sequence
            # Cycle through LED sequences (1-4)
            new_seq = self.settings.led_sequence + delta
            if new_seq > LED_SEQ_COUNT:
                new_seq = 1
            elif new_seq < 1:
                new_seq = LED_SEQ_COUNT
            self.settings.led_sequence = new_seq
            self._sync_setting_to_esp32("led_sequence", self.settings.led_sequence)
            # Also send to Arduino via ESP32 serial handler
            self._send_led_sequence_to_arduino()
            self._save_led_settings()
        elif sel == 9:  # Clutch Display Mode
            # Cycle through modes: 0=Gear#, 1='C', 2='S', 3='-'
            new_mode = self.settings.clutch_display_mode + delta
            if new_mode > 3:
                new_mode = 0
            elif new_mode < 0:
                new_mode = 3
            self.settings.clutch_display_mode = new_mode
            self._sync_setting_to_esp32("clutch_display_mode", self.settings.clutch_display_mode)
        self._save_settings()
    
    def _sync_setting_to_esp32(self, name: str, value):
        """Send a single setting to ESP32 for synchronization"""
        if self.esp32_handler and self.esp32_handler.connected:
            self.esp32_handler.send_setting(name, value)
    
    def _get_settings_items(self):
        """Return list of (name, value, unit) tuples"""
        led_seq_name = LED_SEQUENCE_NAMES.get(self.settings.led_sequence, "Unknown")
        clutch_mode_names = ["Gear#", "'C'", "'S'", "'-'"]
        clutch_mode_name = clutch_mode_names[self.settings.clutch_display_mode] if 0 <= self.settings.clutch_display_mode < 4 else "Unknown"
        return [
            ("Data Source", "DEMO" if self.settings.demo_mode else "CAN BUS", ""),
            ("Brightness", self.settings.brightness, "%"),
            ("Volume", self.settings.volume, "%"),
            ("Shift RPM", self.settings.shift_rpm, ""),
            ("Redline", self.settings.redline_rpm, ""),
            ("Units", "MPH" if self.settings.use_mph else "KMH", ""),
            ("Low Tire PSI", self.settings.tire_low_psi, ""),
            ("Coolant Warn", self.settings.coolant_warn_f, "°F"),
            ("LED Sequence", led_seq_name, f"({self.settings.led_sequence}/{LED_SEQ_COUNT})"),
            ("Clutch Display", clutch_mode_name, f"({self.settings.clutch_display_mode + 1}/4)"),
        ]
    
    def _update_demo(self):
        """Update demo animation with complete simulated data"""
        import time
        t = time.time()
        
        # RPM oscillation
        self.telemetry.rpm += 50 * self.demo_rpm_dir
        if self.telemetry.rpm >= 7200:
            self.demo_rpm_dir = -1
        if self.telemetry.rpm <= 800:
            self.demo_rpm_dir = 1
        
        # Gear based on RPM
        if self.telemetry.rpm < 2000:
            self.telemetry.gear = 1
        elif self.telemetry.rpm < 3500:
            self.telemetry.gear = 2
        elif self.telemetry.rpm < 5000:
            self.telemetry.gear = 3
        elif self.telemetry.rpm < 6000:
            self.telemetry.gear = 4
        else:
            self.telemetry.gear = 5
        
        # Speed implied by the gear and rpm, from the same driveline the estimator
        # uses. This used to be its own table - a wrong 5-speed one (3.136, 1.888, ...)
        # with a made-up "/ 25" divisor - so demo mode showed a speed that contradicted
        # the gear beside it.
        est = getattr(self, '_demo_gear_estimator', None)
        if est is None and GearEstimator is not None:
            est = self._demo_gear_estimator = GearEstimator()
        mph_per_1k = est.MPH_PER_1000_RPM.get(self.telemetry.gear, 0) if est else 0
        # mph = (rpm / 1000) * mph-per-1000-rpm, so 4000 rpm in 1st is ~19 mph.
        self.telemetry.speed_kmh = (int((self.telemetry.rpm / 1000.0) * mph_per_1k / 0.621371)
                                    if mph_per_1k > 0 else 0)
        
        # G-force simulation (from IMU)
        self.telemetry.g_lateral = math.sin(t) * 0.8
        self.telemetry.g_longitudinal = math.cos(t * 1.5) * 0.5
        
        # Throttle/brake simulation
        self.telemetry.throttle_percent = int(50 + math.sin(t * 2) * 50)
        self.telemetry.brake_percent = int(max(0, -math.sin(t * 2) * 30))

        # Mass air flow, and through it the INST MPG card. The demo is not a physics
        # model: it picks a believable economy figure from the throttle (about 34 mpg
        # cruising, about 12 under load) and inverts the MAF formula to get the
        # airflow that would produce it. What matters here is that the card shows a
        # number a driver recognises instead of "--", and that the real MAF -> MPG
        # math and its guards run on the bench - that chain is what has shipped
        # broken before.
        target_mpg = 34.0 - 0.22 * self.telemetry.throttle_percent
        self.telemetry.maf = (MPG_PER_GPS_AIR * abs(self.telemetry.speed_kmh) * 0.621371
                              / max(target_mpg, 8.0))
        self.telemetry.maf_timestamp = time.time()

        # Engine temperatures (simulate warm engine with slight variation)
        self.telemetry.coolant_temp_f = int(195 + math.sin(t * 0.1) * 10)  # 185-205°F
        self.telemetry.oil_temp_f = int(210 + math.sin(t * 0.08) * 15)     # 195-225°F
        self.telemetry.oil_pressure_psi = 45 + math.sin(t * 0.2) * 10      # 35-55 PSI
        self.telemetry.intake_temp_f = int(85 + math.sin(t * 0.05) * 10)   # 75-95°F
        self.telemetry.ambient_temp_f = 72  # Static ambient temp
        
        # Fuel and voltage
        demo_fuel = max(0, 65 - (t % 3600) * 0.001)  # Slowly decreasing
        self.telemetry.fuel_level_percent = demo_fuel
        self.telemetry.fuel_level_average = demo_fuel
        self.telemetry.voltage = 14.2 + math.sin(t * 0.5) * 0.3  # 13.9-14.5V
        
        # TPMS simulation (slight variations in tire pressure/temp)
        base_psi = 32.0
        base_temp = 75.0
        for i in range(4):
            self.telemetry.tire_pressure[i] = base_psi + math.sin(t * 0.1 + i) * 1.5
            self.telemetry.tire_temp[i] = base_temp + math.sin(t * 0.15 + i * 0.5) * 8 + i * 2
        
        # Wheel slip simulation (occasional slip during acceleration)
        for i in range(4):
            if self.telemetry.throttle_percent > 80 and self.telemetry.rpm > 5000:
                self.telemetry.wheel_slip[i] = abs(math.sin(t * 5 + i)) * 15  # 0-15% slip
            else:
                self.telemetry.wheel_slip[i] = 0
        
        # Lap time simulation - only if manual timer is not running
        if not self.lap_timer_running:
            self.telemetry.lap_time_ms += 33
            if self.telemetry.lap_time_ms > 120000:  # 2 minute lap
                # Record best lap occasionally
                if self.telemetry.best_lap_ms == 0 or self.telemetry.lap_time_ms < self.telemetry.best_lap_ms + 5000:
                    self.telemetry.best_lap_ms = 85000 + int(math.sin(t) * 5000)  # ~1:20-1:30
                self.telemetry.lap_time_ms = 0
        
        # Diagnostics simulation (occasional warnings)
        self.telemetry.check_engine_light = False
        self.telemetry.abs_warning = False
        self.telemetry.traction_control_active = self.telemetry.wheel_slip[2] > 5 or self.telemetry.wheel_slip[3] > 5
        self.telemetry.traction_control_off = False
        self.telemetry.oil_status = True  # Always OK in demo mode
        self.telemetry.battery_warning = self.telemetry.voltage < 12.0
        self.telemetry.door_ajar = False
        self.telemetry.seatbelt_warning = False
        self.telemetry.brake_warning = False
        self.telemetry.high_beam_on = False
        self.telemetry.fog_light_on = False
    
    def _get_rpm_color(self, rpm: int) -> Tuple[int, int, int]:
        """Get color based on RPM percentage"""
        pct = rpm / self.settings.redline_rpm
        if pct >= 0.95:
            return COLOR_RED
        elif pct >= 0.85:
            return COLOR_ORANGE
        elif pct >= 0.70:
            return COLOR_YELLOW
        return COLOR_GREEN
    
    def _get_alerts(self) -> List[Tuple[str, Tuple[int, int, int]]]:
        """Get list of active alerts"""
        alerts = []
        
        # Check tire pressures
        tire_names = ["FL", "FR", "RL", "RR"]
        for i, psi in enumerate(self.telemetry.tire_pressure):
            if psi < self.settings.tire_low_psi:
                alerts.append((f"{tire_names[i]} LOW: {psi:.1f} PSI", COLOR_RED))
            elif psi > self.settings.tire_high_psi:
                alerts.append((f"{tire_names[i]} HIGH: {psi:.1f} PSI", COLOR_YELLOW))
        
        # Check temperatures
        if self.telemetry.coolant_temp_f >= self.settings.coolant_warn_f:
            alerts.append((f"COOLANT: {self.telemetry.coolant_temp_f}F", COLOR_RED))
        
        # Check voltage
        if self.telemetry.voltage < 12.0:
            alerts.append((f"LOW VOLTAGE: {self.telemetry.voltage:.1f}V", COLOR_YELLOW))
        
        # Check fuel
        if self.telemetry.fuel_level_percent < 15:
            alerts.append((f"LOW FUEL: {self.telemetry.fuel_level_percent:.0f}%", COLOR_YELLOW))
        
        return alerts
    
    def _draw_arc(self, surface, cx, cy, radius, thickness, start_angle, end_angle, color):
        """Draw a thick arc"""
        start_rad = math.radians(start_angle)
        end_rad = math.radians(end_angle)
        
        steps = int(abs(end_angle - start_angle) / 2)
        if steps < 1:
            steps = 1
        
        for i in range(steps):
            a1 = start_rad + (end_rad - start_rad) * i / steps
            a2 = start_rad + (end_rad - start_rad) * (i + 1) / steps
            
            for t in range(-thickness // 2, thickness // 2 + 1):
                r = radius + t
                x1 = int(cx + math.cos(a1) * r)
                y1 = int(cy + math.sin(a1) * r)
                x2 = int(cx + math.cos(a2) * r)
                y2 = int(cy + math.sin(a2) * r)
                pygame.draw.line(surface, color, (x1, y1), (x2, y2), 1)
    
    # =========================================================================
    # RENDERING
    # =========================================================================
    
    def _render(self):
        """Render current screen"""
        self.screen.fill(COLOR_BG_DARK)
        
        if self.sleeping:
            self._render_sleep()
        elif self._is_transitioning():
            # Update and render transition animation
            self._update_transition()
            self._render_transition()
        else:
            try:
                renderers = {
                    Screen.OVERVIEW: self._render_overview,
                    Screen.RPM_SPEED: self._render_rpm_speed,
                    Screen.TPMS: self._render_tpms,
                    Screen.ENGINE: self._render_engine,
                    Screen.GFORCE: self._render_gforce,
                    Screen.DIAGNOSTICS: self._render_diagnostics,
                    Screen.SYSTEM: self._render_system,
                    Screen.SETTINGS: self._render_settings,
                }
                renderers[self.current_screen]()
            except Exception as e:
                # DEBUG: Show exception on screen
                import traceback
                traceback.print_exc()
                err_txt = self.font_small.render(f"RENDER ERROR: {e}", True, (255, 0, 0))
                self.screen.blit(err_txt, (20, 100))
            
            # Title bar
            pygame.draw.rect(self.screen, (30, 30, 45), (0, 0, PI_WIDTH, 50))
            title = SCREEN_NAMES[self.current_screen]
            txt = self.font_small.render(title, True, COLOR_WHITE)
            self.screen.blit(txt, (20, 8))
            
            # Screen indicator dots
            screens = list(Screen)
            dot_x = PI_WIDTH - 20 - len(screens) * 18
            for i, scr in enumerate(screens):
                color = COLOR_ACCENT if scr == self.current_screen else COLOR_DARK_GRAY
                pygame.draw.circle(self.screen, color, (dot_x + i * 18, 25), 6)
    
    def _render_sleep(self):
        """Render sleep screen"""
        txt = self.font_large.render("SLEEP MODE", True, COLOR_DARK_GRAY)
        self.screen.blit(txt, txt.get_rect(center=(PI_WIDTH // 2, PI_HEIGHT // 2)))
    
    def _render_exit_dialog(self):
        """Render exit confirmation dialog overlay"""
        # Semi-transparent overlay
        overlay = pygame.Surface((PI_WIDTH, PI_HEIGHT), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 180))
        self.screen.blit(overlay, (0, 0))
        
        # Dialog box
        dialog_w, dialog_h = 400, 180
        dialog_x = (PI_WIDTH - dialog_w) // 2
        dialog_y = (PI_HEIGHT - dialog_h) // 2
        
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (dialog_x, dialog_y, dialog_w, dialog_h))
        pygame.draw.rect(self.screen, COLOR_ACCENT, (dialog_x, dialog_y, dialog_w, dialog_h), 3)
        
        # Title
        txt = self.font_medium.render("Exit Application?", True, COLOR_WHITE)
        self.screen.blit(txt, txt.get_rect(center=(PI_WIDTH // 2, dialog_y + 45)))
        
        # Message
        txt = self.font_small.render("Are you sure you want to close?", True, COLOR_GRAY)
        self.screen.blit(txt, txt.get_rect(center=(PI_WIDTH // 2, dialog_y + 90)))
        
        # Buttons hint
        txt = self.font_small.render("Y / Enter = Yes     N / Esc = No", True, COLOR_ACCENT)
        self.screen.blit(txt, txt.get_rect(center=(PI_WIDTH // 2, dialog_y + 140)))
    
    def _render_overview(self):
        """Overview screen - matches simulator exactly"""
        TOP = 55
        
        # Headlight indicators (top right) - only show when active
        indicator_x = PI_WIDTH - 140
        indicator_y = TOP - 40
        
        # Low beam indicator
        if self.telemetry.headlights_on:
            pygame.draw.circle(self.screen, COLOR_GREEN, (indicator_x, indicator_y), 12)
            txt = self.font_tiny.render("LO", True, COLOR_WHITE)
            self.screen.blit(txt, txt.get_rect(center=(indicator_x, indicator_y)))
        
        # High beam indicator
        if self.telemetry.high_beams_on:
            pygame.draw.circle(self.screen, COLOR_BLUE, (indicator_x + 40, indicator_y), 12)
            txt = self.font_tiny.render("HI", True, COLOR_WHITE)
            self.screen.blit(txt, txt.get_rect(center=(indicator_x + 40, indicator_y)))
        
        # Navigation lock indicator (below headlights when locked)
        if self.swc_handler and self.swc_handler.is_nav_locked():
            lock_x = indicator_x + 20
            lock_y = indicator_y + 40
            pygame.draw.circle(self.screen, COLOR_RED, (lock_x, lock_y), 14)
            # Draw lock icon (simplified)
            pygame.draw.rect(self.screen, COLOR_WHITE, (lock_x - 6, lock_y - 2, 12, 8), 2)
            pygame.draw.circle(self.screen, COLOR_WHITE, (lock_x, lock_y - 6), 4, 2)
            txt = self.font_tiny.render("LOCKED", True, COLOR_RED)
            self.screen.blit(txt, (lock_x + 18, lock_y - 6))
        
        # System info (below lock area)
        info_x = indicator_x - 10
        info_y = indicator_y + 80
        
        # Network IP and CPU temperature come from the same 1 s cache as the System
        # page; spawning `hostname -I` from the 60 FPS overview render was costly.
        metrics = self._get_system_metrics()
        ip_addr = metrics['ip_addr']
        cpu_temp_f = metrics['cpu_temp_f']
        txt = self.font_tiny.render(f"IP: {ip_addr}", True, COLOR_GRAY)
        self.screen.blit(txt, (info_x, info_y))
        temp_color = COLOR_RED if cpu_temp_f > 175 else COLOR_YELLOW if cpu_temp_f > 150 else COLOR_GRAY
        txt = self.font_tiny.render(f"CPU: {cpu_temp_f:.0f}°F", True, temp_color)
        self.screen.blit(txt, (info_x, info_y + 15))
        
        left_panel_x = 20
        left_panel_w = 180
        
        # Gear card
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (left_panel_x, TOP, left_panel_w, 150))
        
        rpm_color = self._get_rpm_color(self.telemetry.rpm)
        if self.telemetry.gear == -1:
            gear = "R"
        elif self.telemetry.gear == 0:
            gear = "N"
        else:
            gear = str(self.telemetry.gear)
        
        # Gear glow effect
        glow = pygame.Surface((90, 90), pygame.SRCALPHA)
        pygame.draw.circle(glow, (*rpm_color[:3], 50), (45, 45), 40)
        self.screen.blit(glow, (left_panel_x + left_panel_w//2 - 45, TOP + 5))
        
        txt = self.font_large.render(gear, True, rpm_color)
        self.screen.blit(txt, txt.get_rect(center=(left_panel_x + left_panel_w//2, TOP + 55)))
        
        # Speed below gear
        speed = display_speed_value(self.telemetry.speed_kmh, self.settings.use_mph)
        unit = "MPH" if self.settings.use_mph else "KMH"
        txt = self.font_medium.render(f"{speed:.0f} {unit}", True, COLOR_WHITE)
        self.screen.blit(txt, txt.get_rect(center=(left_panel_x + left_panel_w//2, TOP + 120)))
        
        # RPM bar card
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (left_panel_x, TOP + 160, left_panel_w, 50))
        rpm_pct = min(1.0, self.telemetry.rpm / self.settings.redline_rpm)
        bar_x, bar_y = left_panel_x + 12, TOP + 168
        bar_w = left_panel_w - 24
        pygame.draw.rect(self.screen, COLOR_DARK_GRAY, (bar_x, bar_y, bar_w, 10))
        pygame.draw.rect(self.screen, rpm_color, (bar_x, bar_y, int(bar_w * rpm_pct), 10))
        txt = self.font_tiny.render(f"{self.telemetry.rpm} RPM", True, COLOR_GRAY)
        self.screen.blit(txt, txt.get_rect(center=(left_panel_x + left_panel_w//2, TOP + 195)))
        
        # Key values grid
        # Oil status: TRUE = oil present, FALSE = no oil/warning
        oil_status = "TRUE" if self.telemetry.oil_status else "FALSE"
        oil_color = COLOR_GREEN if self.telemetry.oil_status else COLOR_RED
        
        values = [
            ("COOL", f"{self.telemetry.coolant_temp_f:.0f}", 
             COLOR_RED if self.telemetry.coolant_temp_f == 0 or self.telemetry.coolant_temp_f >= self.settings.coolant_warn_f else COLOR_TEAL),
            ("OIL", oil_status,
             oil_color),
            ("FUEL", f"{self.telemetry.fuel_level_percent:.0f}%",
             COLOR_RED if self.telemetry.fuel_level_percent < 10 else 
             COLOR_YELLOW if self.telemetry.fuel_level_percent < 20 else COLOR_GREEN),
            ("VOLT", f"{self.telemetry.voltage:.1f}V",
             COLOR_RED if self.telemetry.voltage < 12.0 else
             COLOR_YELLOW if self.telemetry.voltage < 13.0 else COLOR_GREEN),
        ]
        
        card_w, card_h = 85, 50
        for i, (label, val, color) in enumerate(values):
            col = i % 2
            row = i // 2
            x = left_panel_x + col * (card_w + 10)
            y = TOP + 210 + row * (card_h + 6)
            
            pygame.draw.rect(self.screen, COLOR_BG_CARD, (x, y, card_w, card_h))
            pygame.draw.rect(self.screen, color, (x, y, 3, card_h))
            
            txt = self.font_tiny.render(label, True, COLOR_GRAY)
            self.screen.blit(txt, (x + 10, y + 5))
            txt = self.font_small.render(val, True, color)
            self.screen.blit(txt, (x + 10, y + 22))
        
        # Center: Modern TPMS diagram with car silhouette
        tpms_cx, tpms_cy = 340, TOP + 160
        
        # Draw car silhouette (small version)
        if self.car_image_small:
            car_rect = self.car_image_small.get_rect(center=(tpms_cx, tpms_cy))
            self.screen.blit(self.car_image_small, car_rect)
            car_w = self.car_image_small.get_width()
            car_h = self.car_image_small.get_height()
        else:
            # Fallback to rectangle
            car_w, car_h = 55, 100
            pygame.draw.rect(self.screen, COLOR_BG_CARD, 
                            (tpms_cx - car_w//2, tpms_cy - car_h//2, car_w, car_h))
        
        box_w, box_h = 60, 65
        tire_offset_x = car_w // 2 + box_w // 2 + 12
        tire_offset_y = car_h // 2 - 10
        
        tire_positions = [
            (0, -tire_offset_x, -tire_offset_y, "FL"),
            (1, tire_offset_x, -tire_offset_y, "FR"),
            (2, -tire_offset_x, tire_offset_y, "RL"),
            (3, tire_offset_x, tire_offset_y, "RR"),
        ]
        
        for idx, dx, dy, name in tire_positions:
            psi = self.telemetry.tire_pressure[idx]
            temp = self.telemetry.tire_temp[idx]
            x = tpms_cx + dx
            y = tpms_cy + dy
            
            if psi < self.settings.tire_low_psi:
                color = COLOR_RED
            elif psi > self.settings.tire_high_psi:
                color = COLOR_YELLOW
            else:
                color = COLOR_GREEN
            
            # Draw centered box
            pygame.draw.rect(self.screen, COLOR_BG_CARD, (x - box_w//2, y - box_h//2, box_w, box_h))
            pygame.draw.rect(self.screen, color, (x - box_w//2, y - box_h//2, 3, box_h))
            
            txt = self.font_tiny.render(name, True, COLOR_GRAY)
            self.screen.blit(txt, txt.get_rect(center=(x, y - 18)))
            txt = self.font_small.render(f"{psi:.0f}", True, color)
            self.screen.blit(txt, txt.get_rect(center=(x, y + 2)))
            txt = self.font_tiny.render(f"{temp:.1f}F", True, COLOR_GRAY)
            self.screen.blit(txt, txt.get_rect(center=(x, y + 20)))
    
    def _render_rpm_speed(self):
        """RPM/Speed screen"""
        TOP = 55
        
        # Left side: RPM gauge
        gauge_cx, gauge_cy = 220, 275
        gauge_r = 160
        
        pygame.draw.circle(self.screen, COLOR_BG_CARD, (gauge_cx, gauge_cy), gauge_r + 12)
        pygame.draw.circle(self.screen, COLOR_BG, (gauge_cx, gauge_cy), gauge_r - 5)
        
        self._draw_arc(self.screen, gauge_cx, gauge_cy, gauge_r, 24, 135, 405, COLOR_DARK_GRAY)
        
        rpm_pct = self.telemetry.rpm / self.settings.redline_rpm
        rpm_angle = min(270, max(0, rpm_pct * 270))
        rpm_color = self._get_rpm_color(self.telemetry.rpm)
        
        if rpm_angle > 0:
            self._draw_arc(self.screen, gauge_cx, gauge_cy, gauge_r, 24, 135, 135 + rpm_angle, rpm_color)
        
        # Shift light
        if self.telemetry.rpm >= self.settings.shift_rpm:
            glow = pygame.Surface((40, 40), pygame.SRCALPHA)
            pygame.draw.circle(glow, (255, 70, 85, 100), (20, 20), 18)
            self.screen.blit(glow, (gauge_cx - 20, gauge_cy - gauge_r - 40))
            pygame.draw.circle(self.screen, COLOR_RED, (gauge_cx, gauge_cy - gauge_r - 20), 14)
        
        # Gear
        pygame.draw.circle(self.screen, COLOR_BG_CARD, (gauge_cx, gauge_cy), 70)
        
        if self.telemetry.gear == -1:
            gear = "R"
        elif self.telemetry.gear == 0:
            gear = "N"
        else:
            gear = str(self.telemetry.gear)
        glow = pygame.Surface((80, 80), pygame.SRCALPHA)
        pygame.draw.circle(glow, (*rpm_color[:3], 40), (40, 40), 35)
        self.screen.blit(glow, (gauge_cx - 40, gauge_cy - 50))
        
        txt = self.font_large.render(gear, True, rpm_color)
        self.screen.blit(txt, txt.get_rect(center=(gauge_cx, gauge_cy - 10)))
        
        txt = self.font_small.render(f"{self.telemetry.rpm} RPM", True, COLOR_GRAY)
        self.screen.blit(txt, txt.get_rect(center=(gauge_cx, gauge_cy + 35)))
        
        # Right side
        right_x = 440
        
        # Speed card
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, TOP, 340, 150))
        
        speed = display_speed_value(self.telemetry.speed_kmh, self.settings.use_mph)
        
        txt = self.font_huge.render(str(speed), True, COLOR_WHITE)
        self.screen.blit(txt, txt.get_rect(center=(right_x + 170, TOP + 60)))
        
        unit = "MPH" if self.settings.use_mph else "KMH"
        txt = self.font_medium.render(unit, True, COLOR_GRAY)
        self.screen.blit(txt, txt.get_rect(center=(right_x + 170, TOP + 120)))
        
        # Throttle/Brake
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, TOP + 165, 165, 80))
        txt = self.font_tiny.render("THROTTLE", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 15, TOP + 172))
        pygame.draw.rect(self.screen, COLOR_DARK_GRAY, (right_x + 15, TOP + 195, 135, 14))
        throttle_w = int(135 * self.telemetry.throttle_percent / 100)
        pygame.draw.rect(self.screen, COLOR_GREEN, (right_x + 15, TOP + 195, throttle_w, 14))
        txt = self.font_small.render(f"{self.telemetry.throttle_percent}%", True, COLOR_GREEN)
        self.screen.blit(txt, (right_x + 15, TOP + 215))
        
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x + 175, TOP + 165, 165, 80))
        txt = self.font_tiny.render("BRAKE", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 190, TOP + 172))
        pygame.draw.rect(self.screen, COLOR_DARK_GRAY, (right_x + 190, TOP + 195, 135, 14))
        brake_w = int(135 * self.telemetry.brake_percent / 100)
        pygame.draw.rect(self.screen, COLOR_RED, (right_x + 190, TOP + 195, brake_w, 14))
        txt = self.font_small.render(f"{self.telemetry.brake_percent}%", True, COLOR_RED)
        self.screen.blit(txt, (right_x + 190, TOP + 215))
        
        # Lap times
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, TOP + 260, 340, 90))
        
        lap_ms = self.telemetry.lap_time_ms
        lap_min = lap_ms // 60000
        lap_sec = (lap_ms % 60000) / 1000
        
        # Show timer status indicator
        status_text = "● RUN" if self.lap_timer_running else "○ STOP"
        status_color = COLOR_GREEN if self.lap_timer_running else COLOR_GRAY
        txt = self.font_tiny.render("CURRENT LAP", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 20, TOP + 270))
        status_txt = self.font_tiny.render(status_text, True, status_color)
        self.screen.blit(status_txt, (right_x + 130, TOP + 270))
        txt = self.font_medium.render(f"{lap_min}:{lap_sec:05.2f}", True, COLOR_WHITE)
        self.screen.blit(txt, (right_x + 20, TOP + 290))
        
        best_ms = self.telemetry.best_lap_ms
        best_min = best_ms // 60000
        best_sec = (best_ms % 60000) / 1000
        
        txt = self.font_tiny.render("BEST", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 220, TOP + 270))
        txt = self.font_medium.render(f"{best_min}:{best_sec:05.2f}", True, COLOR_PURPLE)
        self.screen.blit(txt, (right_x + 190, TOP + 295))
        
        # Lap timer button hints at bottom
        hint_y = PI_HEIGHT - 25
        hint = self.font_tiny.render("ENTER: Start/Stop   B: Reset", True, COLOR_GRAY)
        hint_rect = hint.get_rect(center=(PI_WIDTH // 2, hint_y))
        self.screen.blit(hint, hint_rect)
    
    def _render_tpms(self):
        """TPMS screen - Modern design with car silhouette"""
        TOP = 55
        
        car_cx, car_cy = PI_WIDTH // 2, TOP + (PI_HEIGHT - TOP) // 2
        
        # Draw car silhouette
        if self.car_image:
            car_rect = self.car_image.get_rect(center=(car_cx, car_cy))
            self.screen.blit(self.car_image, car_rect)
            car_w = self.car_image.get_width()
            car_h = self.car_image.get_height()
        else:
            # Fallback to rectangle
            car_w, car_h = 150, 250
            pygame.draw.rect(self.screen, COLOR_BG_CARD, 
                            (car_cx - car_w//2, car_cy - car_h//2, car_w, car_h))
            pygame.draw.rect(self.screen, COLOR_DARK_GRAY, 
                            (car_cx - car_w//2, car_cy - car_h//2, car_w, car_h), 2)
        
        # Tire info card positions around the car
        box_w, box_h = 140, 110
        tire_offset_x = car_w // 2 + box_w // 2 + 30
        tire_offset_y = car_h // 2 - 40
        
        positions = [
            (car_cx - tire_offset_x, car_cy - tire_offset_y, "FL", 0),
            (car_cx + tire_offset_x, car_cy - tire_offset_y, "FR", 1),
            (car_cx - tire_offset_x, car_cy + tire_offset_y, "RL", 2),
            (car_cx + tire_offset_x, car_cy + tire_offset_y, "RR", 3),
        ]
        
        for x, y, label, idx in positions:
            psi = self.telemetry.tire_pressure[idx]
            temp = self.telemetry.tire_temp[idx]
            last_update = self.telemetry.tpms_last_update_str[idx]
            
            # Determine color (neutral when no valid data)
            if psi <= 0:
                color = COLOR_DARK_GRAY
            elif psi < self.settings.tire_low_psi:
                color = COLOR_RED
            elif psi > self.settings.tire_high_psi:
                color = COLOR_YELLOW
            else:
                color = COLOR_GREEN
            
            # Modern card with glow effect
            glow = pygame.Surface((box_w + 8, box_h + 8), pygame.SRCALPHA)
            glow.fill((*color[:3], 30))
            self.screen.blit(glow, (x - box_w//2 - 4, y - box_h//2 - 4))
            
            # Card background
            pygame.draw.rect(self.screen, COLOR_BG_CARD,
                           (x - box_w//2, y - box_h//2, box_w, box_h))
            
            # Color accent bar
            pygame.draw.rect(self.screen, color,
                           (x - box_w//2, y - box_h//2, 5, box_h))
            
            # Label and timestamp on same line
            txt = self.font_small.render(label, True, COLOR_GRAY)
            self.screen.blit(txt, (x - box_w//2 + 12, y - box_h//2 + 5))
            
            # Per-tire timestamp (right side of label)
            timestamp_color = COLOR_GREEN if last_update != "--:--:--" else COLOR_DARK_GRAY
            time_txt = self.font_tiny.render(last_update, True, timestamp_color)
            self.screen.blit(time_txt, (x + box_w//2 - time_txt.get_width() - 8, y - box_h//2 + 8))
            
            # PSI value (large) - show "--" when no valid reading
            psi_text = "--" if psi <= 0 else f"{psi:.1f}"
            txt = self.font_large.render(psi_text, True, color)
            self.screen.blit(txt, txt.get_rect(center=(x + 5, y - 5)))
            
            # Unit label
            txt = self.font_tiny.render("PSI", True, COLOR_GRAY)
            self.screen.blit(txt, txt.get_rect(center=(x + 5, y + 22)))
            
            # Temperature
            txt = self.font_small.render(f"{temp:.1f}°F", True, COLOR_GRAY)
            self.screen.blit(txt, txt.get_rect(center=(x + 5, y + 42)))
        
        # Status bar at bottom
        all_ok = all(
            self.settings.tire_low_psi <= psi <= self.settings.tire_high_psi
            for psi in self.telemetry.tire_pressure
        )
        
        status_color = COLOR_GREEN if all_ok else COLOR_YELLOW
        status_text = "ALL PRESSURES NORMAL" if all_ok else "! CHECK TIRE PRESSURES"
        
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (PI_WIDTH//2 - 150, PI_HEIGHT - 45, 300, 35))
        pygame.draw.rect(self.screen, status_color, (PI_WIDTH//2 - 150, PI_HEIGHT - 45, 5, 35))
        txt = self.font_small.render(status_text, True, status_color)
        self.screen.blit(txt, txt.get_rect(center=(PI_WIDTH//2, PI_HEIGHT - 28)))
    
    def _render_engine(self):
        """Engine screen"""
        TOP = 55
        row1_y = TOP + 110
        row2_y = TOP + 290
        
        # Coolant
        cool = self.telemetry.coolant_temp_f
        cool_color = COLOR_RED if cool >= self.settings.coolant_warn_f else COLOR_TEAL
        self._render_gauge(150, row1_y, "COOLANT", cool, "F", 180, self.settings.coolant_warn_f, 250, cool_color)
        
        # Oil Status (pressure present sensor)
        oil_val = 1 if self.telemetry.oil_status else 0
        oil_color = COLOR_GREEN if self.telemetry.oil_status else COLOR_RED
        self._render_gauge(400, row1_y, "OIL OK", oil_val, "", 0, 0.5, 1, oil_color)
        
        # Fuel
        fuel = self.telemetry.fuel_level_percent
        fuel_color = COLOR_RED if fuel < 15 else (COLOR_YELLOW if fuel < 25 else COLOR_GREEN)
        self._render_gauge_bar(150, row2_y, "FUEL", fuel, "%", fuel_color)
        
        # Voltage
        volt = self.telemetry.voltage
        volt_color = COLOR_RED if volt < 12.0 else (COLOR_YELLOW if volt < 13.0 else COLOR_GREEN)
        self._render_gauge(400, row2_y, "VOLTAGE", volt, "V", 11, 13.5, 15, volt_color)
        
        # Intake
        self._render_gauge(650, row2_y, "INTAKE", self.telemetry.intake_temp_f, "F", 50, 120, 180, COLOR_CYAN)
    
    def _render_gauge(self, cx, cy, label, value, unit, min_v, warn_v, max_v, color):
        """Render a circular gauge"""
        r = 65
        
        pygame.draw.circle(self.screen, COLOR_BG_CARD, (cx, cy), r + 5)
        pygame.draw.circle(self.screen, COLOR_BG, (cx, cy), r - 5)
        
        # Arc background
        self._draw_arc(self.screen, cx, cy, r, 8, 135, 405, COLOR_DARK_GRAY)
        
        # Value arc
        pct = (value - min_v) / (max_v - min_v) if max_v != min_v else 0
        pct = max(0, min(1, pct))
        angle = 270 * pct
        if angle > 0:
            self._draw_arc(self.screen, cx, cy, r, 8, 135, 135 + angle, color)
        
        # Value text
        val_str = f"{value:.1f}" if isinstance(value, float) else str(value)
        txt = self.font_medium.render(val_str, True, color)
        self.screen.blit(txt, txt.get_rect(center=(cx, cy - 5)))
        
        # Label
        txt = self.font_tiny.render(label, True, COLOR_GRAY)
        self.screen.blit(txt, txt.get_rect(center=(cx, cy + 25)))
    
    def _render_gauge_bar(self, cx, cy, label, value, unit, color):
        """Render a horizontal bar gauge"""
        bar_w, bar_h = 120, 20
        
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (cx - 70, cy - 40, 140, 80))
        
        txt = self.font_tiny.render(label, True, COLOR_GRAY)
        self.screen.blit(txt, txt.get_rect(center=(cx, cy - 25)))
        
        pygame.draw.rect(self.screen, COLOR_DARK_GRAY, (cx - bar_w//2, cy - 5, bar_w, bar_h))
        fill_w = int(bar_w * value / 100)
        if fill_w > 0:
            pygame.draw.rect(self.screen, color, (cx - bar_w//2, cy - 5, fill_w, bar_h))
        
        txt = self.font_small.render(f"{value:.0f}{unit}", True, color)
        self.screen.blit(txt, txt.get_rect(center=(cx, cy + 25)))
    
    def _is_imu_data_stale(self, timeout_sec: float = 1.0) -> bool:
        """Check if IMU data is stale (no IMU data received within timeout)"""
        # In demo mode, data is never stale
        if self.settings.demo_mode:
            return False
        # Check if ESP32 handler is connected and receiving IMU data specifically
        if self.esp32_handler and self.esp32_handler.connected:
            # Use last_imu_time (specific to IMU messages) instead of last_rx_time (any message)
            # This prevents false 'no data' when ESP32 sends other messages but IMU rate varies
            return (time.time() - self.esp32_handler.last_imu_time) > timeout_sec
        # No handler = no data
        return True
    
    def _render_gforce(self):
        """
        Tilt/G-Force screen - ball position from orientation, size from forward acceleration
        
        CIRCLE POSITION = Car orientation (tilt from gyroscope integration)
          - Nose DOWN  → circle moves UP (top of screen)
          - Nose UP    → circle moves DOWN (bottom of screen)
          - Roll LEFT  → circle moves LEFT
          - Roll RIGHT → circle moves RIGHT
          - 10 degrees tilt = circle at outer ring edge
        
        CIRCLE SIZE = Forward acceleration (linear accel, gravity-subtracted)
          - Zero acceleration → normal size
          - Acceleration (speeding up) → circle GROWS
          - Deceleration (braking) → circle SHRINKS
        """
        TOP = 55
        
        # Check if IMU data is being received (2 second timeout)
        # ESP32 sends IMU at 10Hz, 2s allows for occasional missed packets
        imu_data_stale = self._is_imu_data_stale(timeout_sec=2.0)
        
        ball_cx, ball_cy = 230, TOP + 180
        ball_r = 155
        
        pygame.draw.circle(self.screen, COLOR_BG_CARD, (ball_cx, ball_cy), ball_r + 8)
        pygame.draw.circle(self.screen, COLOR_BG, (ball_cx, ball_cy), ball_r)
        
        # Draw rings for tilt degrees (2.5°, 5°, 10°)
        # 10° = full radius
        deg_scale = ball_r / 10.0  # pixels per degree
        for deg in [2.5, 5.0, 10.0]:
            r = int(deg * deg_scale)
            pygame.draw.circle(self.screen, COLOR_DARK_GRAY, (ball_cx, ball_cy), r, 1)
        
        pygame.draw.line(self.screen, COLOR_DARK_GRAY,
                        (ball_cx - ball_r, ball_cy), (ball_cx + ball_r, ball_cy), 1)
        pygame.draw.line(self.screen, COLOR_DARK_GRAY,
                        (ball_cx, ball_cy - ball_r), (ball_cx, ball_cy + ball_r), 1)
        
        # Ring labels (degrees)
        for deg, r in [(2.5, int(2.5 * deg_scale)), (5, int(5 * deg_scale)), (10, int(10 * deg_scale))]:
            label = f"{deg}°" if deg == 10 else f"{deg}"
            txt = self.font_tiny.render(label, True, COLOR_DARK_GRAY)
            self.screen.blit(txt, (ball_cx + r + 3, ball_cy - 8))
        
        if imu_data_stale:
            # Show "No Data" message in the G-ball area
            txt = self.font_medium.render("NO DATA", True, COLOR_YELLOW)
            self.screen.blit(txt, txt.get_rect(center=(ball_cx, ball_cy - 15)))
            txt = self.font_tiny.render("Waiting for ESP32 IMU...", True, COLOR_GRAY)
            self.screen.blit(txt, txt.get_rect(center=(ball_cx, ball_cy + 20)))
        else:
            # Ball POSITION from orientation (pitch/roll in degrees)
            # Received from ESP32 via serial: pitch positive = nose UP, roll positive = roll RIGHT
            pitch = getattr(self.telemetry, 'orientation_pitch', 0.0)
            roll = getattr(self.telemetry, 'orientation_roll', 0.0)
            
            # Position mapping (same as ESP32):
            # - Nose DOWN (negative pitch) → ball UP (negative Y offset)
            # - Nose UP (positive pitch) → ball DOWN (positive Y offset)
            # - Roll LEFT (negative roll) → ball LEFT
            # - Roll RIGHT (positive roll) → ball RIGHT
            gx = ball_cx + int(roll * deg_scale)
            gy = ball_cy + int(pitch * deg_scale)  # Nose up = ball down
            
            # Ball SIZE from FORWARD acceleration only (not total magnitude)
            # linear_accel_y = forward acceleration with gravity subtracted
            # Positive = accelerating forward, Negative = braking
            forward_accel = getattr(self.telemetry, 'linear_accel_y', 0.0)
            
            # Normal size 14, grows with accel (+10 pixels per G), shrinks with braking
            ball_size = 14 + int(forward_accel * 10)
            ball_size = max(6, min(24, ball_size))
            
            # Clamp to circle
            dx, dy = gx - ball_cx, gy - ball_cy
            dist = math.sqrt(dx*dx + dy*dy)
            if dist > ball_r - ball_size - 2:
                scale = (ball_r - ball_size - 2) / dist
                gx = ball_cx + int(dx * scale)
                gy = ball_cy + int(dy * scale)
            
            # Color based on forward acceleration direction
            # Red/Orange = acceleration, Green = neutral, Yellow/Cyan = braking
            if forward_accel > 0.3:
                ball_color = COLOR_RED       # Hard acceleration
            elif forward_accel > 0.1:
                ball_color = COLOR_ORANGE    # Light acceleration
            elif forward_accel < -0.3:
                ball_color = COLOR_CYAN      # Hard braking
            elif forward_accel < -0.1:
                ball_color = COLOR_YELLOW    # Light braking
            else:
                ball_color = COLOR_GREEN     # Neutral
            
            # Glow size also scales
            glow_size = ball_size + 10
            glow = pygame.Surface((glow_size * 2, glow_size * 2), pygame.SRCALPHA)
            pygame.draw.circle(glow, (*ball_color[:3], 100), (glow_size, glow_size), glow_size - 5)
            self.screen.blit(glow, (gx - glow_size, gy - glow_size))
            
            pygame.draw.circle(self.screen, ball_color, (gx, gy), ball_size)
            pygame.draw.circle(self.screen, COLOR_WHITE, (gx, gy), ball_size, 2)
        
        # Right panel cards - RAW DATA DISPLAY
        right_x = 440
        card_w = 340
        card_h = 60
        spacing = 8
        
        # Card 1: Accelerometer (raw)
        y = TOP
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, y, card_w, card_h))
        pygame.draw.rect(self.screen, COLOR_CYAN, (right_x, y, 4, card_h))
        txt = self.font_tiny.render("ACCELEROMETER (G)", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 5))
        if not imu_data_stale:
            g_vert = getattr(self.telemetry, 'g_vertical', 0.0)
            txt = self.font_small.render(f"X:{self.telemetry.g_lateral:+.2f}  Y:{self.telemetry.g_longitudinal:+.2f}  Z:{g_vert:+.2f}", True, COLOR_CYAN)
        else:
            txt = self.font_small.render("--", True, COLOR_DARK_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 28))
        
        # Card 2: Gyroscope
        y += card_h + spacing
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, y, card_w, card_h))
        pygame.draw.rect(self.screen, COLOR_ORANGE, (right_x, y, 4, card_h))
        txt = self.font_tiny.render("GYROSCOPE (°/s)", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 5))
        if not imu_data_stale:
            gx = getattr(self.telemetry, 'gyro_x', 0.0)
            gy = getattr(self.telemetry, 'gyro_y', 0.0)
            gz = getattr(self.telemetry, 'gyro_z', 0.0)
            txt = self.font_small.render(f"X:{gx:+.1f}  Y:{gy:+.1f}  Z:{gz:+.1f}", True, COLOR_ORANGE)
        else:
            txt = self.font_small.render("--", True, COLOR_DARK_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 28))
        
        # Card 3: Linear Acceleration (gravity removed)
        y += card_h + spacing
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, y, card_w, card_h))
        pygame.draw.rect(self.screen, COLOR_GREEN, (right_x, y, 4, card_h))
        txt = self.font_tiny.render("LINEAR ACCEL (G)", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 5))
        if not imu_data_stale:
            lin_x = getattr(self.telemetry, 'linear_accel_x', 0.0)
            lin_y = getattr(self.telemetry, 'linear_accel_y', 0.0)
            txt = self.font_small.render(f"X:{lin_x:+.3f}  Y:{lin_y:+.3f}", True, COLOR_GREEN)
        else:
            txt = self.font_small.render("--", True, COLOR_DARK_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 28))
        
        # Card 4: Orientation (from gyro integration)
        y += card_h + spacing
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, y, card_w, card_h))
        pygame.draw.rect(self.screen, COLOR_PURPLE, (right_x, y, 4, card_h))
        txt = self.font_tiny.render("ORIENTATION (°)", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 5))
        if not imu_data_stale:
            pitch = getattr(self.telemetry, 'orientation_pitch', 0.0)
            roll = getattr(self.telemetry, 'orientation_roll', 0.0)
            txt = self.font_small.render(f"Pitch:{pitch:+.1f}  Roll:{roll:+.1f}", True, COLOR_PURPLE)
        else:
            txt = self.font_small.render("--", True, COLOR_DARK_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 28))
        
        # Card 5: Forward Acceleration (what affects ball size)
        y += card_h + spacing
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, y, card_w, card_h))
        pygame.draw.rect(self.screen, COLOR_ACCENT, (right_x, y, 4, card_h))
        txt = self.font_tiny.render("FORWARD ACCEL", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 5))
        if not imu_data_stale:
            forward = getattr(self.telemetry, 'linear_accel_y', 0.0)
            # Color matches ball color logic
            if forward > 0.3:
                fwd_color = COLOR_RED
            elif forward > 0.1:
                fwd_color = COLOR_ORANGE
            elif forward < -0.3:
                fwd_color = COLOR_CYAN
            elif forward < -0.1:
                fwd_color = COLOR_YELLOW
            else:
                fwd_color = COLOR_GREEN
            txt = self.font_medium.render(f"{forward:+.2f}G", True, fwd_color)
        else:
            txt = self.font_medium.render("--", True, COLOR_DARK_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 25))
        
        # IMU source / status
        if imu_data_stale:
            txt = self.font_tiny.render("⚠ ESP32 IMU: No Data", True, COLOR_YELLOW)
        else:
            txt = self.font_tiny.render("Source: QMI8658 IMU (6-axis)", True, COLOR_DARK_GRAY)
        self.screen.blit(txt, txt.get_rect(center=(ball_cx, PI_HEIGHT - 15)))
    
    def _render_diagnostics(self):
        """Diagnostics screen - vehicle warnings, DTCs, and system status"""
        TOP = 55
        
        # Warning colors
        COLOR_WARNING_ON = (255, 50, 50)      # Red when active
        COLOR_WARNING_OFF = (50, 50, 50)      # Dark gray when inactive
        COLOR_CAUTION = (255, 180, 0)         # Amber for cautions
        COLOR_INFO_BLUE = (50, 150, 255)      # Blue for info indicators
        
        # --- Left Column: Warning Indicators (2x4 grid) ---
        left_x = 30
        icon_w, icon_h = 170, 80
        gap = 15
        
        # Warning indicator data: (name, short_label, is_active, severity)
        # severity: 'critical'=red, 'warning'=amber, 'info'=blue
        warnings = [
            ("CHECK ENGINE", "CEL", self.telemetry.check_engine_light, 'critical'),
            ("ABS WARNING", "ABS", self.telemetry.abs_warning, 'critical'),
            ("TRACTION OFF", "TC OFF", self.telemetry.traction_control_off, 'warning'),
            ("OIL PRESSURE", "OIL", not self.telemetry.oil_status, 'critical'),
            ("BATTERY", "BATT", self.telemetry.battery_warning, 'warning'),
            ("BRAKE", "BRAKE", self.telemetry.brake_warning, 'critical'),
            ("AIRBAG", "SRS", self.telemetry.airbag_warning, 'critical'),
            ("SEATBELT", "BELT", self.telemetry.seatbelt_warning, 'warning'),
        ]
        
        for i, (name, short, active, severity) in enumerate(warnings):
            row = i // 2
            col = i % 2
            x = left_x + col * (icon_w + gap)
            y = TOP + row * (icon_h + gap)
            
            # Background
            if active:
                if severity == 'critical':
                    bg_color = (80, 20, 20)
                    border_color = COLOR_WARNING_ON
                elif severity == 'warning':
                    bg_color = (80, 60, 0)
                    border_color = COLOR_CAUTION
                else:
                    bg_color = (20, 50, 80)
                    border_color = COLOR_INFO_BLUE
            else:
                bg_color = COLOR_BG_CARD
                border_color = COLOR_WARNING_OFF
            
            pygame.draw.rect(self.screen, bg_color, (x, y, icon_w, icon_h))
            pygame.draw.rect(self.screen, border_color, (x, y, icon_w, icon_h), 2)
            
            # Icon text (short label)
            icon_color = border_color if active else COLOR_DARK_GRAY
            txt = self.font_small.render(short, True, icon_color)
            self.screen.blit(txt, txt.get_rect(center=(x + icon_w//2, y + 30)))
            
            # Full name below
            txt = self.font_tiny.render(name, True, COLOR_GRAY if not active else border_color)
            self.screen.blit(txt, txt.get_rect(center=(x + icon_w//2, y + 58)))
        
        # --- Middle Column: DTC Codes ---
        mid_x = 390
        dtc_w = 200
        
        # DTC Header
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (mid_x, TOP, dtc_w, 35))
        pygame.draw.rect(self.screen, COLOR_WARNING_ON, (mid_x, TOP, 4, 35))
        txt = self.font_small.render("DTC CODES", True, COLOR_WHITE)
        self.screen.blit(txt, (mid_x + 15, TOP + 8))
        
        # DTC Count badge
        dtc_count = self.telemetry.dtc_count
        count_color = COLOR_WARNING_ON if dtc_count > 0 else COLOR_SUCCESS
        pygame.draw.circle(self.screen, count_color, (mid_x + dtc_w - 25, TOP + 17), 14)
        txt = self.font_small.render(str(dtc_count), True, COLOR_WHITE)
        self.screen.blit(txt, txt.get_rect(center=(mid_x + dtc_w - 25, TOP + 17)))
        
        # DTC List
        dtc_y = TOP + 45
        dtc_item_h = 55
        if dtc_count > 0:
            for i in range(min(dtc_count, 5)):  # Show up to 5 codes
                code = self.telemetry.dtc_codes[i] if i < len(self.telemetry.dtc_codes) else "-----"
                pygame.draw.rect(self.screen, (40, 25, 25), (mid_x, dtc_y + i * dtc_item_h, dtc_w, dtc_item_h - 5))
                pygame.draw.rect(self.screen, COLOR_WARNING_ON, (mid_x, dtc_y + i * dtc_item_h, 3, dtc_item_h - 5))
                
                # Code
                txt = self.font_small.render(code, True, COLOR_WARNING_ON)
                self.screen.blit(txt, (mid_x + 15, dtc_y + i * dtc_item_h + 12))
                
                # Description placeholder
                txt = self.font_tiny.render("Tap to view details", True, COLOR_DARK_GRAY)
                self.screen.blit(txt, (mid_x + 15, dtc_y + i * dtc_item_h + 32))
        else:
            # No codes - show success message
            pygame.draw.rect(self.screen, (20, 40, 20), (mid_x, dtc_y, dtc_w, 80))
            txt = self.font_small.render("NO CODES", True, COLOR_SUCCESS)
            self.screen.blit(txt, txt.get_rect(center=(mid_x + dtc_w//2, dtc_y + 30)))
            txt = self.font_tiny.render("System OK", True, COLOR_SUCCESS)
            self.screen.blit(txt, txt.get_rect(center=(mid_x + dtc_w//2, dtc_y + 55)))
        
        # --- Right Column: Traction & Slip ---
        right_x = 610
        col_w = 170
        
        # Traction Control Status
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, TOP, col_w, 90))
        tc_active = self.telemetry.traction_control_active
        tc_off = self.telemetry.traction_control_off
        
        if tc_off:
            tc_color = COLOR_CAUTION
            tc_status = "DISABLED"
        elif tc_active:
            tc_color = COLOR_INFO_BLUE
            tc_status = "ACTIVE"
        else:
            tc_color = COLOR_SUCCESS
            tc_status = "READY"
        
        pygame.draw.rect(self.screen, tc_color, (right_x, TOP, 4, 90))
        txt = self.font_tiny.render("TRACTION CTRL", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 15, TOP + 10))
        txt = self.font_small.render(tc_status, True, tc_color)
        self.screen.blit(txt, (right_x + 15, TOP + 40))
        
        # Wheel Slip Visualization (mini car top view)
        slip_y = TOP + 110
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, slip_y, col_w, 150))
        pygame.draw.rect(self.screen, COLOR_CYAN, (right_x, slip_y, 4, 150))
        txt = self.font_tiny.render("WHEEL SLIP", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 15, slip_y + 8))
        
        # Mini car outline
        car_cx = right_x + col_w // 2
        car_cy = slip_y + 90
        car_w, car_h = 50, 80
        pygame.draw.rect(self.screen, COLOR_DARK_GRAY, 
                        (car_cx - car_w//2, car_cy - car_h//2, car_w, car_h), 1)
        
        # Wheel positions (FL, FR, RL, RR)
        wheel_pos = [
            (car_cx - 30, car_cy - 25),  # FL
            (car_cx + 30, car_cy - 25),  # FR
            (car_cx - 30, car_cy + 25),  # RL
            (car_cx + 30, car_cy + 25),  # RR
        ]
        wheel_labels = ["FL", "FR", "RL", "RR"]
        
        for i, ((wx, wy), label) in enumerate(zip(wheel_pos, wheel_labels)):
            slip = self.telemetry.wheel_slip[i] if i < len(self.telemetry.wheel_slip) else 0.0
            
            # Color based on slip percentage
            if slip > 15:
                w_color = COLOR_WARNING_ON
            elif slip > 5:
                w_color = COLOR_CAUTION
            else:
                w_color = COLOR_SUCCESS
            
            # Wheel rectangle
            pygame.draw.rect(self.screen, w_color, (wx - 8, wy - 12, 16, 24))
            
            # Slip percentage
            txt = self.font_tiny.render(f"{slip:.0f}%", True, w_color)
            self.screen.blit(txt, txt.get_rect(center=(wx, wy + 22)))
        
        # --- Bottom: Additional Indicators ---
        bottom_y = TOP + 280
        ind_w = 110
        ind_h = 50
        indicators = [
            ("DOOR", self.telemetry.door_ajar, COLOR_CAUTION),
            ("HIGH BEAM", self.telemetry.high_beam_on, COLOR_INFO_BLUE),
            ("FOG LIGHT", self.telemetry.fog_light_on, COLOR_SUCCESS),
        ]
        
        for i, (name, active, color) in enumerate(indicators):
            x = right_x + (i % 2) * (ind_w + 10) - 60
            y = bottom_y + (i // 2) * (ind_h + 5)
            
            bg = (40, 40, 40) if not active else (color[0]//4, color[1]//4, color[2]//4)
            border = COLOR_DARK_GRAY if not active else color
            
            pygame.draw.rect(self.screen, bg, (x, y, ind_w, ind_h))
            pygame.draw.rect(self.screen, border, (x, y, ind_w, ind_h), 1)
            
            txt = self.font_tiny.render(name, True, border if active else COLOR_DARK_GRAY)
            self.screen.blit(txt, txt.get_rect(center=(x + ind_w//2, y + ind_h//2)))
        
        # Status summary at very bottom
        active_warnings = sum([
            self.telemetry.check_engine_light,
            self.telemetry.abs_warning,
            not self.telemetry.oil_status,
            self.telemetry.battery_warning,
            self.telemetry.brake_warning,
            self.telemetry.airbag_warning,
        ])
        
        if active_warnings > 0:
            status_txt = f"{active_warnings} ACTIVE WARNING{'S' if active_warnings > 1 else ''}"
            status_color = COLOR_WARNING_ON
        else:
            status_txt = "ALL SYSTEMS NORMAL"
            status_color = COLOR_SUCCESS
        
        txt = self.font_small.render(status_txt, True, status_color)
        self.screen.blit(txt, txt.get_rect(center=(PI_WIDTH // 2, PI_HEIGHT - 20)))
    
    def _get_system_metrics(self):
        """Return cached Pi diagnostics, refreshed at most once a second."""
        now = time.monotonic()
        if (self._system_metrics_cache is None
                or now - self._system_metrics_at >= SYSTEM_METRICS_INTERVAL):
            self._system_metrics_cache = collect_system_metrics()
            self._system_metrics_at = now
        return self._system_metrics_cache

    def _render_system(self):
        """System screen - Raspberry Pi hardware diagnostics"""
        TOP = 55
        metrics = self._get_system_metrics()

        cpu_temp_c = metrics['cpu_temp_c']
        cpu_temp_f = metrics['cpu_temp_f']
        mem_used_pct = metrics['mem_used_pct']
        mem_available = metrics['mem_available_mb']
        disk_total = metrics['disk_total']
        disk_used_pct = metrics['disk_used_pct']
        uptime_secs = metrics['uptime_secs']
        hours = uptime_secs // 3600
        mins = (uptime_secs % 3600) // 60
        ip_addr = metrics['ip_addr']

        # Card layout - 2 columns, 5 rows (smaller cards to fit)
        card_w = 370
        card_h = 65  # Reduced from 75 to fit 5 rows
        gap = 10     # Reduced gap
        left_x = 20
        right_x = left_x + card_w + gap
        
        # Row 1: CPU Temp and Memory
        y = TOP + 5
        
        # CPU Temperature
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (left_x, y, card_w, card_h))
        temp_color = COLOR_RED if cpu_temp_f > 175 else COLOR_YELLOW if cpu_temp_f > 150 else COLOR_CYAN
        pygame.draw.rect(self.screen, temp_color, (left_x, y, 5, card_h))
        txt = self.font_tiny.render("CPU TEMPERATURE", True, COLOR_GRAY)
        self.screen.blit(txt, (left_x + 15, y + 5))
        txt = self.font_small.render(f"{cpu_temp_f:.1f}°F ({cpu_temp_c:.1f}°C)", True, temp_color)
        self.screen.blit(txt, (left_x + 15, y + 28))
        
        # Memory card
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, y, card_w, card_h))
        pygame.draw.rect(self.screen, COLOR_GREEN, (right_x, y, 5, card_h))

        txt = self.font_tiny.render("MEMORY USAGE", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 5))
        mem_color = COLOR_RED if mem_used_pct > 85 else COLOR_YELLOW if mem_used_pct > 70 else COLOR_GREEN
        txt = self.font_small.render(f"{mem_used_pct:.0f}% ({mem_available:.0f}MB free)", True, mem_color)
        self.screen.blit(txt, (right_x + 15, y + 28))
        
        # Row 2: Disk and Network
        y = TOP + 5 + card_h + gap
        
        # Disk Usage
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (left_x, y, card_w, card_h))
        pygame.draw.rect(self.screen, COLOR_PURPLE, (left_x, y, 5, card_h))
        txt = self.font_tiny.render("DISK USAGE", True, COLOR_GRAY)
        self.screen.blit(txt, (left_x + 15, y + 5))
        disk_pct = disk_used_pct
        disk_color = COLOR_RED if disk_pct > 90 else COLOR_YELLOW if disk_pct > 75 else COLOR_PURPLE
        txt = self.font_small.render(f"{disk_pct}% (Total: {disk_total})", True, disk_color)
        self.screen.blit(txt, (left_x + 15, y + 28))
        
        # Network IP
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, y, card_w, card_h))
        pygame.draw.rect(self.screen, COLOR_ACCENT, (right_x, y, 5, card_h))
        txt = self.font_tiny.render("WEB REMOTE", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 5))
        # Show the address the server is actually reachable at, with its real port.
        web_port = getattr(self, 'web_port', 5000)
        bind = getattr(self, 'web_host', None) or ''
        if self.web_server is None:
            web_url = "N/A"
        elif bind in ('127.0.0.1', 'localhost', '::1'):
            web_url = f"localhost:{web_port}"
        elif bind in ('', '0.0.0.0', '::'):
            web_url = f"{ip_addr}:{web_port}" if ip_addr != "N/A" else "localhost:%d" % web_port
        else:
            web_url = f"{bind}:{web_port}"
        txt = self.font_small.render(web_url, True, COLOR_ACCENT)
        self.screen.blit(txt, (right_x + 15, y + 28))
        
        # Row 3: Uptime and Power Status
        y = TOP + 5 + 2 * (card_h + gap)
        
        # Uptime
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (left_x, y, card_w, card_h))
        pygame.draw.rect(self.screen, COLOR_ORANGE, (left_x, y, 5, card_h))
        txt = self.font_tiny.render("UPTIME", True, COLOR_GRAY)
        self.screen.blit(txt, (left_x + 15, y + 5))
        if hours > 24:
            days = hours // 24
            hrs = hours % 24
            uptime_str = f"{days}d {hrs}h {mins}m"
        else:
            uptime_str = f"{hours}h {mins}m"
        txt = self.font_small.render(uptime_str, True, COLOR_ORANGE)
        self.screen.blit(txt, (left_x + 15, y + 28))
        
        # Power Status (check for undervoltage/throttling)
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, y, card_w, card_h))
        pygame.draw.rect(self.screen, COLOR_YELLOW, (right_x, y, 5, card_h))
        txt = self.font_tiny.render("POWER STATUS", True, COLOR_GRAY)
        self.screen.blit(txt, (right_x + 15, y + 5))
        
        # Throttle flags from the cached metrics read: bit 0 = under-voltage now,
        # bits 1-2 = currently capped/throttled, bits 16-18 = occurred since boot.
        throttle_val = metrics['throttle']
        if throttle_val is None:
            power_status = "5V (est)"
            power_color = COLOR_GREEN
        elif throttle_val & 0x1:
            power_status = "LOW VOLTAGE!"
            power_color = COLOR_RED
        elif throttle_val & 0x6:
            power_status = "THROTTLED"
            power_color = COLOR_YELLOW
        elif throttle_val & 0x70000:
            power_status = "PAST UV/THROTTLE"
            power_color = COLOR_YELLOW
        else:
            power_status = "5V OK"
            power_color = COLOR_GREEN
        
        txt = self.font_small.render(power_status, True, power_color)
        self.screen.blit(txt, (right_x + 15, y + 28))
        
        # Row 4: Display and CAN status
        y = TOP + 5 + 3 * (card_h + gap)
        
        # Display FPS/Status
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (left_x, y, card_w, card_h))
        pygame.draw.rect(self.screen, COLOR_TEAL, (left_x, y, 5, card_h))
        txt = self.font_tiny.render("DISPLAY INFO", True, COLOR_GRAY)
        self.screen.blit(txt, (left_x + 15, y + 5))
        
        fps = self.clock.get_fps()
        txt = self.font_tiny.render(f"FPS: {fps:.1f}  {PI_WIDTH}x{PI_HEIGHT}  {self.current_screen.name}", True, COLOR_TEAL)
        self.screen.blit(txt, (left_x + 15, y + 28))
        
        # CAN Bus Status
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (right_x, y, card_w, card_h))
        
        if self.settings.demo_mode:
            pygame.draw.rect(self.screen, COLOR_ORANGE, (right_x, y, 5, card_h))
            txt = self.font_tiny.render("CAN BUS", True, COLOR_GRAY)
            self.screen.blit(txt, (right_x + 15, y + 5))
            txt = self.font_small.render("DEMO MODE", True, COLOR_ORANGE)
            self.screen.blit(txt, (right_x + 15, y + 28))
        elif self.can_handler and self.can_handler.is_receiving_data():
            pygame.draw.rect(self.screen, COLOR_GREEN, (right_x, y, 5, card_h))
            txt = self.font_tiny.render("CAN BUS", True, COLOR_GRAY)
            self.screen.blit(txt, (right_x + 15, y + 5))
            hs = "HS " if self.can_handler.hs_can else ""
            ms = "MS" if self.can_handler.ms_can else ""
            txt = self.font_small.render(f"OK ({hs}{ms})", True, COLOR_GREEN)
            self.screen.blit(txt, (right_x + 15, y + 28))
        elif self.can_handler and self.can_handler.connected:
            pygame.draw.rect(self.screen, COLOR_YELLOW, (right_x, y, 5, card_h))
            txt = self.font_tiny.render("CAN BUS", True, COLOR_GRAY)
            self.screen.blit(txt, (right_x + 15, y + 5))
            txt = self.font_small.render("WAITING...", True, COLOR_YELLOW)
            self.screen.blit(txt, (right_x + 15, y + 28))
        else:
            pygame.draw.rect(self.screen, COLOR_RED, (right_x, y, 5, card_h))
            txt = self.font_tiny.render("CAN BUS", True, COLOR_GRAY)
            self.screen.blit(txt, (right_x + 15, y + 5))
            txt = self.font_small.render("OFFLINE", True, COLOR_RED)
            self.screen.blit(txt, (right_x + 15, y + 28))
        
        # Row 5: ESP32 Serial Status
        y = TOP + 5 + 4 * (card_h + gap)
        
        # ESP32 Serial Status
        pygame.draw.rect(self.screen, COLOR_BG_CARD, (left_x, y, card_w, card_h))
        
        if self.settings.demo_mode:
            pygame.draw.rect(self.screen, COLOR_ORANGE, (left_x, y, 5, card_h))
            txt = self.font_tiny.render("ESP32 SERIAL (TPMS + IMU)", True, COLOR_GRAY)
            self.screen.blit(txt, (left_x + 15, y + 5))
            txt = self.font_small.render("DEMO MODE", True, COLOR_ORANGE)
            self.screen.blit(txt, (left_x + 15, y + 28))
        elif self.esp32_handler and self.esp32_handler.is_receiving_data():
            pygame.draw.rect(self.screen, COLOR_GREEN, (left_x, y, 5, card_h))
            txt = self.font_tiny.render("ESP32 SERIAL (TPMS + IMU)", True, COLOR_GRAY)
            self.screen.blit(txt, (left_x + 15, y + 5))
            txt = self.font_small.render("RECEIVING DATA", True, COLOR_GREEN)
            self.screen.blit(txt, (left_x + 15, y + 28))
        elif self.esp32_handler and self.esp32_handler.connected:
            pygame.draw.rect(self.screen, COLOR_YELLOW, (left_x, y, 5, card_h))
            txt = self.font_tiny.render("ESP32 SERIAL (TPMS + IMU)", True, COLOR_GRAY)
            self.screen.blit(txt, (left_x + 15, y + 5))
            txt = self.font_small.render("WAITING...", True, COLOR_YELLOW)
            self.screen.blit(txt, (left_x + 15, y + 28))
        else:
            pygame.draw.rect(self.screen, COLOR_RED, (left_x, y, 5, card_h))
            txt = self.font_tiny.render("ESP32 SERIAL (TPMS + IMU)", True, COLOR_GRAY)
            self.screen.blit(txt, (left_x + 15, y + 5))
            txt = self.font_small.render("OFFLINE", True, COLOR_RED)
            self.screen.blit(txt, (left_x + 15, y + 28))
        
        # Bottom status (skip the second card in row 5)
        txt = self.font_tiny.render("Raspberry Pi 4B", True, COLOR_DARK_GRAY)
        self.screen.blit(txt, txt.get_rect(center=(PI_WIDTH // 2, PI_HEIGHT - 10)))

    
    def _render_settings(self):
        """Settings screen with scrolling support"""
        TOP = 55
        BOTTOM_MARGIN = 40
        
        items = self._get_settings_items()
        item_h = 50
        visible_height = PI_HEIGHT - TOP - BOTTOM_MARGIN
        max_visible = visible_height // item_h
        
        # Calculate scroll offset to keep selected item visible
        scroll_offset = 0
        if self.settings_selection >= max_visible:
            scroll_offset = self.settings_selection - max_visible + 1
        
        # Render visible items
        for i, (name, value, unit) in enumerate(items):
            display_index = i - scroll_offset
            y = TOP + display_index * item_h
            
            # Skip items outside visible area
            if y < TOP - item_h or y > PI_HEIGHT - BOTTOM_MARGIN:
                continue
            
            is_selected = i == self.settings_selection
            
            bg_color = COLOR_BG_ELEVATED if is_selected else COLOR_BG_CARD
            pygame.draw.rect(self.screen, bg_color, (40, y, PI_WIDTH - 80, item_h - 5))
            
            if is_selected:
                pygame.draw.rect(self.screen, COLOR_ACCENT, (40, y, 5, item_h - 5))
                if self.settings_edit_mode:
                    pygame.draw.rect(self.screen, COLOR_ACCENT, (40, y, PI_WIDTH - 80, item_h - 5), 2)
            
            color = COLOR_WHITE if is_selected else COLOR_GRAY
            txt = self.font_small.render(name, True, color)
            self.screen.blit(txt, (60, y + 12))
            
            if value != "":
                val_color = COLOR_ACCENT if is_selected else COLOR_WHITE
                txt = self.font_small.render(f"{value}{unit}", True, val_color)
                self.screen.blit(txt, (PI_WIDTH - 60 - txt.get_width(), y + 12))
        
        # Scroll indicators
        if scroll_offset > 0:
            # Up arrow indicator
            pygame.draw.polygon(self.screen, COLOR_GRAY, [
                (PI_WIDTH // 2, TOP - 15),
                (PI_WIDTH // 2 - 10, TOP - 5),
                (PI_WIDTH // 2 + 10, TOP - 5)
            ])
        
        if scroll_offset + max_visible < len(items):
            # Down arrow indicator
            arrow_y = PI_HEIGHT - BOTTOM_MARGIN + 5
            pygame.draw.polygon(self.screen, COLOR_GRAY, [
                (PI_WIDTH // 2, arrow_y + 10),
                (PI_WIDTH // 2 - 10, arrow_y),
                (PI_WIDTH // 2 + 10, arrow_y)
            ])
        
        # Hint at bottom
        current_name = items[self.settings_selection][0] if self.settings_selection < len(items) else ""
        if current_name != "Back":
            hint = "<- VOL+/VOL- to adjust ->" if self.settings_edit_mode else "Press ON/OFF to edit"
            txt = self.font_tiny.render(hint, True, COLOR_DARK_GRAY)
            self.screen.blit(txt, txt.get_rect(center=(PI_WIDTH // 2, PI_HEIGHT - 15)))


# =============================================================================
# MAIN
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="MX5 Telemetry Pi Display")
    parser.add_argument("--fullscreen", "-f", action="store_true", help="Run in fullscreen mode")
    parser.add_argument("--headless", action="store_true",
                        help="Run with no HDMI output. CAN, the web remote, the Bluetooth "
                             "link and the ESP32 forwarder all keep running. Also enabled "
                             "by MX5_HEADLESS=1 in the environment.")
    args = parser.parse_args()

    headless = args.headless or os.environ.get("MX5_HEADLESS", "") not in ("", "0")
    
    print("="*60)
    print("MX5 Telemetry - Raspberry Pi Display")
    print("="*60)
    print("Data source can be changed in Settings > Data Source")
    print("  CAN BUS = Real vehicle data (default)")
    print("  DEMO    = Simulated data for testing")
    print("="*60)
    
    app = PiDisplayApp(fullscreen=args.fullscreen, headless=headless)
    app.run()


if __name__ == "__main__":
    main()
