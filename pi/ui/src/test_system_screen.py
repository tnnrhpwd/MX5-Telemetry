#!/usr/bin/env python3
"""Desk tests for the cached System-screen diagnostics.

The System page used to spawn df/hostname/vcgencmd on every 60 FPS render. These
pin the shared collector's shape and the one-second cache without needing a Pi.
"""

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import main  # noqa: E402


def test_collect_system_metrics_has_stable_keys_and_sane_defaults():
    metrics = main.collect_system_metrics()
    for key in ('cpu_temp_c', 'cpu_temp_f', 'mem_used_pct', 'mem_available_mb',
                'disk_total', 'disk_used_pct', 'uptime_secs', 'ip_addr', 'throttle'):
        assert key in metrics, "missing %r" % key
    assert metrics['uptime_secs'] >= 0
    assert metrics['disk_used_pct'] >= 0
    assert 0.0 <= metrics['mem_used_pct'] <= 100.0


def test_system_metrics_are_cached_between_frames():
    app = object.__new__(main.PiDisplayApp)
    app._system_metrics_cache = None
    app._system_metrics_at = 0.0
    calls = []
    original = main.collect_system_metrics
    main.collect_system_metrics = lambda: calls.append(1) or {'marker': len(calls)}
    try:
        first = app._get_system_metrics()
        second = app._get_system_metrics()
        assert first is second
        assert len(calls) == 1
    finally:
        main.collect_system_metrics = original


def test_system_metrics_refresh_after_the_ttl():
    app = object.__new__(main.PiDisplayApp)
    app._system_metrics_cache = {'stale': True}
    app._system_metrics_at = time.monotonic() - (main.SYSTEM_METRICS_INTERVAL + 0.1)
    calls = []
    original = main.collect_system_metrics
    main.collect_system_metrics = lambda: calls.append(1) or {'fresh': True}
    try:
        assert app._get_system_metrics() == {'fresh': True}
        assert len(calls) == 1
    finally:
        main.collect_system_metrics = original


def test_non_led_settings_round_trip_through_the_state_file():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, 'settings.json')
        original = main.Settings()
        original.brightness = 42
        original.use_mph = False
        original.theme_scheme = 'ocean'
        original.demo_mode = True  # deliberately not persisted
        main.save_persisted_settings(path, original)

        restored = main.Settings()
        applied = main.load_persisted_settings(path, restored)
        assert 'brightness' in applied
        assert restored.brightness == 42
        assert restored.use_mph is False
        assert restored.theme_scheme == 'ocean'
        assert restored.demo_mode is False


def test_a_corrupt_or_wrong_type_setting_file_does_not_crash_startup():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, 'settings.json')
        with open(path, 'w') as f:
            f.write('{"brightness": "not-a-number", "volume": 33, "theme_dark": "false"}')
        restored = main.Settings()
        applied = main.load_persisted_settings(path, restored)
        assert restored.brightness == 80
        assert restored.volume == 33
        assert restored.theme_dark is False
        assert 'brightness' not in applied

        with open(path, 'w') as f:
            f.write('not json')
        assert main.load_persisted_settings(path, main.Settings()) == []


def main_runner():
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith('test_') and callable(fn)]
    failures = []
    for name, fn in tests:
        try:
            fn()
            print("  PASS  %s" % name)
        except Exception as e:
            failures.append(name)
            print("  FAIL  %s: %s: %s" % (name, type(e).__name__, e))
    print("\n%d/%d passed" % (len(tests) - len(failures), len(tests)))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main_runner())
