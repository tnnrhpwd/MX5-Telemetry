#!/usr/bin/env python3
"""Behaviour tests for the web adapter and LinkService validation.

Covers the HTTP-specific bugs that the transport-neutral protocol tests cannot:
malformed bodies should be 400s, never Flask 415s or internal-error 500s.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ['MX5_WEB_TOKEN'] = 'behavior-token'
os.environ['MX5_WEB_SECRET_KEY'] = 'behavior-secret-key'

from test_link_protocol import FakeDisplayApp  # noqa: E402
from link_service import LinkService  # noqa: E402
from web_server import WebRemoteServer  # noqa: E402

AUTH = {'Authorization': 'Bearer behavior-token'}


def _client():
    app = FakeDisplayApp()
    return app, WebRemoteServer(app).app.test_client()


def test_led_command_without_json_returns_400_not_415():
    app, client = _client()
    response = client.post('/api/led/command', headers=AUTH, data='command=SELFTEST')
    assert response.status_code == 400, response.status_code
    payload = response.get_json()
    assert payload['success'] is False
    assert app.led_commands == []


def test_non_object_json_body_returns_400_instead_of_crashing():
    app, client = _client()
    response = client.post('/api/settings/update', headers=AUTH, json=['brightness', 50])
    assert response.status_code == 400, response.status_code
    payload = response.get_json()
    assert payload['success'] is False
    assert app.settings.brightness == 80

    response = client.post('/api/led/command', headers=AUTH, json=['SELFTEST'])
    assert response.status_code == 400, response.status_code
    assert app.led_commands == []


def test_led_command_with_json_still_works():
    app, client = _client()
    response = client.post('/api/led/command', headers=AUTH,
                           json={'command': 'SELFTEST'})
    assert response.status_code == 200
    assert app.led_commands == ['SELFTEST']


def test_invalid_numeric_setting_returns_400_and_leaves_value_unchanged():
    app, client = _client()
    response = client.post('/api/settings/update', headers=AUTH,
                           json={'name': 'brightness', 'value': 'not-a-number'})
    assert response.status_code == 400, response.status_code
    payload = response.get_json()
    assert payload['success'] is False
    assert 'Invalid value' in payload['error']
    assert app.settings.brightness == 80


def test_invalid_numeric_setting_via_link_service_is_400():
    app = FakeDisplayApp()
    service = LinkService(app)
    payload, status = service.update_setting('volume', 'loud')
    assert status == 400
    assert payload['success'] is False
    assert app.settings.volume == 70


def test_out_of_range_settings_are_refused_and_left_unchanged():
    app = FakeDisplayApp()
    service = LinkService(app)
    before = vars(app.settings).copy()
    rejected = [
        ('brightness', 9), ('brightness', 101), ('volume', -1), ('volume', 101),
        ('shift_rpm', 3999), ('redline_rpm', 8001),
        ('tire_low_psi', 14.9), ('tire_high_psi', 55.1),
        ('coolant_warn', 179), ('clutch_display_mode', 4),
    ]
    for name, value in rejected:
        payload, status = service.update_setting(name, value)
        assert status == 400, (name, value, status)
        assert payload['success'] is False
    assert vars(app.settings) == before


def test_boundary_setting_values_are_accepted():
    app = FakeDisplayApp()
    service = LinkService(app)
    accepted = [
        ('brightness', 10), ('brightness', 100), ('shift_rpm', 4000),
        ('shift_rpm', 7500), ('redline_rpm', 8000), ('tire_low_psi', 15),
        ('tire_high_psi', 55), ('coolant_warn', 260), ('clutch_display_mode', 3),
    ]
    for name, value in accepted:
        payload, status = service.update_setting(name, value)
        assert status == 200, (name, value, status, payload)
        assert payload['success'] is True


def test_unexpected_setting_failure_is_still_an_internal_error():
    app, client = _client()

    def boom():
        raise RuntimeError('sync exploded')

    app._sync_settings_to_esp32 = boom
    response = client.post('/api/settings/update', headers=AUTH,
                           json={'name': 'brightness', 'value': 55})
    assert response.status_code == 500
    payload = response.get_json()
    assert payload['success'] is False
    assert payload['error'] == 'Internal error'


def main():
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
    sys.exit(main())
