"""Shared range validation for settings that have a physical meaning.

The web page, the Android app, the ESP32 touch panel and the Pi's own buttons all
edit the same settings. Each used to carry its own idea of the allowed range, and
they drifted (brightness was 10-255 on the web, 0-100 in the app, 10-100 on the
panel). These bounds are the single authority; every writer parses through here.
"""

import math

# API / persisted names -> inclusive (minimum, maximum).
SETTING_RANGES = {
    'brightness': (10, 100),
    'volume': (0, 100),
    'shift_rpm': (4000, 7500),
    'redline_rpm': (5000, 8000),
    'tire_low_psi': (15.0, 40.0),
    'tire_high_psi': (25.0, 55.0),
    'coolant_warn': (180, 260),
    'clutch_display_mode': (0, 3),
    # 0 = semantic Overview colours (default), 1 = follow the active colour scheme.
    'overview_follow_scheme': (0, 1),
}

_FLOAT_SETTINGS = {'tire_low_psi', 'tire_high_psi'}
_ALIASES = {'coolant_warn_f': 'coolant_warn'}


def parse_setting_value(name, value):
    """Return ``value`` coerced to the setting's type and checked against its range.

    Raises ``ValueError`` for a non-numeric value, NaN/infinity, or a value outside
    the range. Names without a declared range raise ``KeyError``.
    """
    key = _ALIASES.get(name, name)
    low, high = SETTING_RANGES[key]
    try:
        parsed = float(value) if key in _FLOAT_SETTINGS else int(value)
    except (TypeError, ValueError):
        raise ValueError('Invalid value for %s' % name)
    if isinstance(parsed, float) and not math.isfinite(parsed):
        raise ValueError('Invalid value for %s' % name)
    if not low <= parsed <= high:
        raise ValueError('%s must be between %s and %s' % (key, low, high))
    return parsed
