#!/usr/bin/env python3
"""Desk test for the speed path: CAN frame -> TelemetryData -> `TEL:` line.

Reverse used to arrive at both displays as a *positive* speed, which then made
the gear estimator pick 1st gear. Two separate defects did that:

* the 0x201 speed field was decoded only around its +100 km/h bias, so a
  two's-complement negative was read as +228..+555 km/h; and
* `esp32_serial_handler` clamped the value to 0 before it went on the wire, so
  the ESP32 could never have shown a negative even if the decode produced one.

This pins both, plus the rounding rule, with no Pi, no car and no python-can:

    python3 test_can_speed.py
    pytest test_can_speed.py
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from can_handler import CANParser, GearEstimator, CANHandler  # noqa: E402
from esp32_serial_handler import format_telemetry_line  # noqa: E402


# -- helpers ----------------------------------------------------------------

def frame_201(raw):
    """An 8-byte 0x201-shaped frame with `raw` in the speed field (bytes 4-5)."""
    return bytes([0x0E, 0xA0, 0x00, 0x00, (raw >> 8) & 0xFF, raw & 0xFF, 0x00, 0x00])


class FakeTelemetry:
    """Just the attributes `format_telemetry_line` touches."""

    def __init__(self, **kwargs):
        self.rpm = 900
        self.speed_kmh = 0
        self.gear = 0
        self.gear_estimated = False
        self.clutch_engaged = False
        self.gear_color = 'green'
        self.is_in_neutral = True
        self.is_in_reverse = False
        self.throttle_percent = 0
        self.brake_percent = 0
        self.coolant_temp_f = 190
        self.oil_status = True
        self.fuel_level_percent = 60.0
        self.voltage = 13.8
        self.instant_mpg = 0.0
        self.instant_mpg_valid = False
        self.average_mpg = 26.0
        self.range_miles = 250
        self.maf = 0.0
        self.maf_timestamp = 0.0
        for key, value in kwargs.items():
            setattr(self, key, value)


BIAS = CANParser.SPEED_RAW_ZERO


# -- decode: forward --------------------------------------------------------

def test_forward_speeds_are_unchanged():
    assert CANParser.parse_speed(frame_201(BIAS)) == 0
    assert CANParser.parse_speed(frame_201(BIAS + 100)) == 1
    assert CANParser.parse_speed(frame_201(BIAS + 5000)) == 50
    assert CANParser.parse_speed(frame_201(BIAS + 10000)) == 100
    assert CANParser.parse_speed(frame_201(BIAS + 22000)) == 220


def test_short_frame_is_zero():
    assert CANParser.parse_speed(b'\x00' * 5) == 0


# -- decode: reverse --------------------------------------------------------

def test_reverse_below_the_bias_is_negative():
    # -1 km/h floors to -1, not 0; that truncation is what lost slow reverse.
    assert CANParser.parse_speed(frame_201(BIAS - 40)) == -1
    assert CANParser.parse_speed(frame_201(BIAS - 100)) == -1
    assert CANParser.parse_speed(frame_201(BIAS - 500)) == -5
    assert CANParser.parse_speed(frame_201(BIAS - 1200)) == -12


def test_twos_complement_reverse_is_negative():
    """A plain signed negative (0x8000 and up) must not read as a fast forward.

    Read as unsigned around the bias, 0xFE0C (-5 km/h) came out as +555 km/h,
    which is the "reverse shows a positive speed" report.
    """
    assert CANParser.parse_speed(frame_201(0xFE0C)) == -5      # -5.00 km/h
    assert CANParser.parse_speed(frame_201(0xFF9C)) == -1      # -1.00 km/h
    assert CANParser.parse_speed(frame_201(0xFF06)) == -3      # -2.50 -> floor -3
    assert CANParser.parse_speed(frame_201(0xFFFF)) == -1      # -0.01 -> floor -1


def test_negative_readings_never_lose_the_reverse_sign():
    # Below the 100 km/h zero point the speed is negative. A blanked/clamped field
    # decodes far below zero, and a signed negative does too: the magnitude is
    # clamped, but the sign is the only reverse signal this car has, so it is kept.
    assert CANParser.parse_speed(frame_201(0x0000)) == -1       # -100 km/h -> clamped
    assert CANParser.parse_speed(frame_201(0x0001)) == -1       # -99.99 km/h -> clamped
    assert CANParser.parse_speed(frame_201(0x8000)) == -1       # -327.68 signed -> clamped
    assert CANParser.parse_speed(frame_201(0xA6F6)) == -1       # -227.94 signed -> clamped
    # A forward reading still has to be physically possible.
    assert CANParser.parse_speed(frame_201(0x7FFF)) == 227


def test_reverse_direction_reaches_the_gear_estimator():
    """The estimator must answer -1 (reverse) for a negative speed, not 1."""
    est = GearEstimator()
    gear, _clutch, confidence, recommended, _colour = est.estimate_gear(-3.0, 900, False)
    assert gear == -1, "negative speed must be reverse"
    assert recommended == -1
    assert confidence == 1.0


def test_negative_speed_means_reverse_only_while_in_gear():
    """Reverse is negative speed while in gear; rolling backwards in N is neutral."""
    est = GearEstimator()
    assert est.estimate_gear(-2.0, 900, False)[0] == -1
    assert est.estimate_gear(-2.0, 900, True)[0] == 0


# -- wire format ------------------------------------------------------------

def test_reverse_speed_survives_to_the_wire():
    t = FakeTelemetry(speed_kmh=-3, gear=-1, is_in_reverse=True)
    fields = format_telemetry_line(t).strip().split(':')[1].split(',')
    assert len(fields) == 19, "field count is a contract with display/src/main.cpp"
    assert fields[1] == '-3', "the ESP32 must receive the signed speed"
    assert fields[2] == '-1', "gear -1 is what draws the R"
    assert fields[15] == '1', "the explicit reverse flag still travels"


def test_the_can_live_flag_is_the_last_field():
    """Field 19: the ESP32's boot screen waits for the bus, not for the Pi link."""
    off = FakeTelemetry(can_live=False)
    on = FakeTelemetry(can_live=True)
    assert format_telemetry_line(off).strip().split(',')[-1] == '0'
    assert format_telemetry_line(on).strip().split(',')[-1] == '1'
    # A stand-in without the attribute still produces a well-formed 19-field line.
    plain = FakeTelemetry()
    assert len(format_telemetry_line(plain).strip().split(':')[1].split(',')) == 19


def test_forward_speed_on_the_wire():
    t = FakeTelemetry(speed_kmh=50, gear=3)
    fields = format_telemetry_line(t).strip().split(':')[1].split(',')
    assert fields[1] == '50'
    assert fields[15] == '0'


def test_negative_zero_never_goes_on_the_wire():
    """-0.0 formats as "-0", which reads as a sign while meaning nothing."""
    t = FakeTelemetry(speed_kmh=-0.0, gear=0, is_in_reverse=True)
    fields = format_telemetry_line(t).strip().split(':')[1].split(',')
    assert fields[1] == '0'


# -- live handler behavior -------------------------------------------------

class FakeMsg:
    def __init__(self, arbitration_id, data):
        self.arbitration_id = arbitration_id
        self.data = data


def make_handler(**kwargs):
    """A real CANHandler over a fake telemetry object; no bus is opened."""
    return CANHandler(FakeTelemetry(**kwargs))


def test_a_silent_bus_clears_the_reverse_state():
    """Unplugging CAN while reversing used to leave `R` and a negative speed up."""
    t = FakeTelemetry(speed_kmh=-3, gear=-1, is_in_reverse=True, clutch_engaged=True)
    h = make_handler()
    h.telemetry = t
    h.speed_timestamp = time.time() - 5.0
    h._reverse_hold_until = time.time() + 10.0

    h._apply_staleness()

    assert t.speed_kmh == 0, "a frozen reverse speed must decay"
    assert t.gear == 0
    assert t.is_in_reverse is False
    assert t.clutch_engaged is False
    assert h._reverse_hold_until == 0, "the hold timer must not outlive the data"


def test_fresh_speed_is_left_alone():
    t = FakeTelemetry(speed_kmh=-3, gear=-1, is_in_reverse=True)
    h = make_handler()
    h.telemetry = t
    h.speed_timestamp = time.time()

    h._apply_staleness()

    assert t.speed_kmh == -3
    assert t.gear == -1
    assert t.is_in_reverse is True


def test_the_range_frame_alone_does_not_clear_reverse():
    """0x231 arrives independently of 0x201 and used to clear the reverse flag.

    Two writers at different rates is what made the phone flicker between R and N
    while the ESP kept showing R: the phone reads the flag, the ESP also reads
    `gear == -1`. Only the engine frame's estimator may change the answer.

    What 0x231 *does* own is the neutral bit, and negative speed in neutral is not reverse
    (see `test_negative_speed_means_reverse_only_while_in_gear`), so the next engine frame
    is allowed to answer N. That is the owner's rule, not a second writer arriving at its
    own rate.
    """
    t = FakeTelemetry(speed_kmh=-3, gear=-1, is_in_reverse=True, is_in_neutral=False)
    h = make_handler()
    h.telemetry = t
    h._update_gear_estimation()
    assert t.is_in_reverse is True

    # 0x231 claiming neutral (byte 1 == 0x04 is the neutral/park marker)
    h._process_hs_message(FakeMsg(0x231, bytes([0x00, 0x04, 0x00, 0x00, 0, 0, 0, 0])))

    assert t.is_in_neutral is True, "the neutral bit is still taken from 0x231"
    assert t.is_in_reverse is True, "but 0x231 must not be allowed to clear reverse itself"
    assert t.gear == -1

    # On the next engine frame the neutral bit wins: negative speed in N is not reverse.
    h._update_gear_estimation()
    assert t.is_in_reverse is False
    assert t.gear == 0


# -- transmission range / the discrete reverse path -------------------------

def test_range_codes_are_reported():
    assert CANParser.parse_range(bytes([0x07, 0x00, 0, 0, 0, 0, 0, 0])) == 7
    assert CANParser.parse_range(bytes([0x0B, 0x00, 0, 0, 0, 0, 0, 0])) == 11
    # Byte 1 == 0x04 is the neutral/park marker, whatever byte 0 says
    assert CANParser.parse_range(bytes([0x03, 0x04, 0, 0, 0, 0, 0, 0])) == 0
    assert CANParser.parse_range(b'') is None


def test_range_wire_payload_is_nibble_masked():
    # Upper nibble of byte 0 carries something else; only the low nibble is range
    assert CANParser.parse_range(bytes([0xF7, 0x00, 0, 0, 0, 0, 0, 0])) == 7


def test_gear_stays_unknown_until_a_reverse_code_is_configured():
    """An unconfigured range code must never be read as reverse."""
    assert CANParser.REVERSE_RANGE_CODES == frozenset(), \
        "shipping a guess here would put a confident R on screen while driving"
    assert CANParser.parse_gear(bytes([0x07, 0x00, 0, 0, 0, 0, 0, 0])) is None
    assert CANParser.parse_gear(bytes([0x00, 0x00, 0, 0, 0, 0, 0, 0])) == 0


def test_a_configured_range_code_drives_reverse_without_a_speed_sign():
    """With the observed code filled in, reverse no longer needs the speed sign.

    This is the escape hatch for ISSUE-14 if the PCM clamps the speed field at
    its centre: one constant, and 0x231 decides.
    """
    saved = CANParser.REVERSE_RANGE_CODES
    CANParser.REVERSE_RANGE_CODES = frozenset({7})
    try:
        assert CANParser.parse_gear(bytes([0x07, 0x00, 0, 0, 0, 0, 0, 0])) == -1

        t = FakeTelemetry(speed_kmh=4, gear=1, is_in_reverse=False)
        h = make_handler()
        h.telemetry = t
        h._process_hs_message(FakeMsg(0x231, bytes([0x07, 0x00, 0, 0, 0, 0, 0, 0])))
        h._update_gear_estimation()

        assert t.transmission_range == 7
        assert t.is_in_reverse is True, "reverse must not depend on the sign of the speed"
        assert t.gear == -1
    finally:
        CANParser.REVERSE_RANGE_CODES = saved


def test_legacy_throttle_reads_byte_7_of_0x200():
    """S1's 0x200 map puts throttle valve position in byte 7, not byte 4."""
    data = bytes([0, 0, 0, 0, 0, 0, 0, 0x80])
    assert CANParser.parse_throttle(data) == int(0x80 * 100 / 255)
    assert CANParser.parse_throttle(bytes([0, 0, 0, 0, 0xFF, 0, 0, 0])) == 0
    assert CANParser.parse_throttle(bytes([0] * 7)) == 0


def test_wheel_speeds_remove_the_same_offset_as_vehicle_speed():
    """0x4B0 uses the 0x201 0.01 km/h field with the same +100 km/h offset."""
    data = bytes([0x27, 0x10,   # FL: 10000 -> 0 km/h
                  0x4E, 0x20,   # FR: 20000 -> 100 km/h
                  0x3A, 0x98,   # RL: 15000 -> 50 km/h
                  0x30, 0xD4])  # RR: 12500 -> 25 km/h
    assert CANParser.parse_wheel_speeds(data) == (0.0, 100.0, 50.0, 25.0)
    assert CANParser.parse_wheel_speeds(b'\x00' * 7) == (0, 0, 0, 0)


def test_the_raw_speed_field_is_recorded():
    """The raw value is what settles ISSUE-14, so it has to reach the JSON."""
    assert CANParser.parse_speed_raw(frame_201(0x2710)) == 0x2710
    assert CANParser.parse_speed_raw(frame_201(0x251C)) == 0x251C
    assert CANParser.parse_speed_raw(b'\x00' * 4) is None


def test_brake_pressure_uses_the_dsc_0x085_decode():
    # 0x085 bytes 0-1: 102 is released, each count above is 0.2 %.
    assert CANParser.parse_brake_percent(bytes([0x00, 0x66, 0x00, 0, 0, 0, 0, 0])) == 0.0
    assert CANParser.parse_brake_percent(bytes([0x00, 0x00, 0x00, 0, 0, 0, 0, 0])) == 0.0  # 99 -> clamped
    assert CANParser.parse_brake_percent(bytes([0x01, 0x2E, 0x00, 0, 0, 0, 0, 0])) == 40.0  # 302
    assert CANParser.parse_brake_percent(bytes([0xFF, 0xFF, 0x00, 0, 0, 0, 0, 0])) == 100.0
    assert CANParser.parse_brake_switch(bytes([0, 0, 0x01, 0, 0, 0, 0, 0])) is True
    assert CANParser.parse_brake_switch(bytes([0, 0, 0x00, 0, 0, 0, 0, 0])) is False


def test_intake_and_ambient_temperatures_use_documented_sources():
    # 0x240 byte 4 is intake air, raw - 40 = °C -> 68 °F at raw 60.
    assert CANParser.parse_intake_temp_240(bytes([0, 0, 0, 0, 60, 0, 0, 0])) == 68
    assert CANParser.parse_intake_temp_240(bytes([0, 0, 0, 0])) is None
    # OBD-II PID 0x46 response: [len, 0x41, PID, A]; A - 40 = °C -> 68 °F at A 60.
    assert CANParser.parse_ambient_temp_obd(bytes([0x03, 0x41, 0x46, 60, 0, 0, 0, 0])) == 68
    assert CANParser.parse_ambient_temp_obd(bytes([0x03, 0x41, 0x0F, 60, 0, 0, 0, 0])) is None


def test_steering_angle_uses_dsc_0x081_signed_bytes_2_and_3():
    assert CANParser.parse_steering_angle(bytes([0, 0, 0x00, 0x64])) == 100.0
    assert CANParser.parse_steering_angle(bytes([0, 0, 0xFF, 0x9C])) == -100.0


# -- runner -----------------------------------------------------------------

def _main():
    failures = 0
    for name, fn in sorted(globals().items()):
        if not name.startswith('test_') or not callable(fn):
            continue
        try:
            fn()
            print(f"  ok   {name}")
        except AssertionError as exc:
            failures += 1
            print(f"  FAIL {name}: {exc}")
    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(_main())
