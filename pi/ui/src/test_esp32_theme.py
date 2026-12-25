#!/usr/bin/env python3
"""Desk tests for the Pi -> ESP32 theme and Overview-colour serial lines."""

import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from esp32_serial_handler import ESP32SerialHandler  # noqa: E402
from main import Settings  # noqa: E402


class _FakeSerial:
    def __init__(self):
        self.frames = []

    def write(self, payload):
        self.frames.append(payload.decode('utf-8'))
        return len(payload)


def _handler():
    handler = object.__new__(ESP32SerialHandler)
    handler.serial_conn = _FakeSerial()
    handler._running = True
    handler.connected = True
    handler._write_lock = threading.Lock()
    handler.last_tx_time = 0
    return handler


def test_custom_theme_line_carries_both_colour_seeds():
    handler = _handler()
    handler.send_theme('custom', True, 'FF0000', 'ff0000')
    assert handler.serial_conn.frames == ['THEME:custom,1,ff0000,ff0000\n']


def test_preset_theme_line_stays_a_two_field_message():
    handler = _handler()
    handler.send_theme('ocean', False, 'ff0000', 'ff0000')
    assert handler.serial_conn.frames == ['THEME:ocean,0\n']


def test_custom_theme_with_a_bad_colour_drops_the_colours_not_the_line():
    handler = _handler()
    handler.send_theme('custom', True, 'red', 'ff0000')
    assert handler.serial_conn.frames == ['THEME:custom,1\n']


def test_send_all_settings_forwards_custom_colours_and_overview_mode():
    handler = _handler()
    settings = Settings()
    settings.theme_scheme = 'custom'
    settings.theme_dark = True
    settings.theme_color_a = '112233'
    settings.theme_color_b = '445566'
    settings.overview_follow_scheme = 1

    # send_setting only needs the same fields send_theme does.
    handler.send_all_settings(settings)

    frames = handler.serial_conn.frames
    assert 'SET:overview_follow_scheme=1\n' in frames, frames
    assert frames[-1] == 'THEME:custom,1,112233,445566\n', frames


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_')]
    for test in tests:
        test()
        print('  PASS  %s' % test.__name__)
    print('\n%d/%d passed' % (len(tests), len(tests)))


if __name__ == '__main__':
    main()
