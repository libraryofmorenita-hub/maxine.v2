"""The three wearable sensor drivers, exercised against a fake I2C bus.

These modules compiled and shipped untested because they import `machine`.
Everything asserted here is register-level behaviour from the datasheets, so a
failure means the driver is wrong, not that the hardware is unplugged.
"""
import sys, os
import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "firmware", "wearable"))

import fake_machine
sys.modules.setdefault("machine", fake_machine)

from fake_machine import FakeI2C
from sensors.motion import MPU6050, ADDR as IMU_ADDR
from sensors import temperature
from sensors.max30102 import MAX30102, ADDR as PULSE_ADDR, PART_ID, FIFO_WR, FIFO_RD, FIFO_DATA


# ── MPU-6050 ──────────────────────────────────────────────────────────

def imu_bus(accel_bytes=b"\x00\x00\x00\x00\x40\x00"):
    return FakeI2C({IMU_ADDR: {0x3B: accel_bytes}})


def test_imu_wakes_the_device_and_sets_two_g_and_the_low_pass():
    bus = imu_bus()
    MPU6050(bus)
    assert bus.wrote(IMU_ADDR, 0x6B) == 0x00, "must clear SLEEP or every reading is zero"
    assert bus.wrote(IMU_ADDR, 0x1C) == 0x00, "+/-2 g, which the 16384 scale assumes"
    assert bus.wrote(IMU_ADDR, 0x1A) == 0x05, "10 Hz low-pass, for respiration"


def test_imu_scales_one_g_correctly():
    # 0x4000 = 16384 = exactly 1 g on the +/-2 g range.
    z = MPU6050(imu_bus(b"\x00\x00\x00\x00\x40\x00")).accel()[2]
    assert z == pytest.approx(1.0)


def test_imu_reads_negative_acceleration_as_negative():
    # 0xC000 is -16384 in two's complement, so -1 g. Getting the sign wrong
    # here would read an upside-down chest as a still one.
    x = MPU6050(imu_bus(b"\xC0\x00\x00\x00\x00\x00")).accel()[0]
    assert x == pytest.approx(-1.0)


def test_imu_reads_the_axes_in_order():
    bus = imu_bus(b"\x40\x00\x20\x00\xC0\x00")
    assert MPU6050(bus).accel() == pytest.approx((1.0, 0.5, -1.0))


def test_imu_reads_six_bytes_from_the_accel_block():
    bus = imu_bus()
    MPU6050(bus).accel()
    assert (IMU_ADDR, 0x3B, 6) in bus.reads


# ── MLX90614 ──────────────────────────────────────────────────────────

def test_temperature_converts_raw_counts_to_celsius():
    # 0.02 K per count, minus absolute zero. 15000 counts -> 26.85 C.
    bus = FakeI2C({temperature.ADDR: {temperature.T_OBJ: bytes([15000 & 0xFF, 15000 >> 8, 0])}})
    assert temperature.read_c(bus) == pytest.approx(15000 * 0.02 - 273.15)


def test_temperature_reads_little_endian():
    # The MLX returns LSB first. Byte-swapping would put skin temperature in
    # the hundreds and the AD monitor would never see a real turn.
    raw = 0x3A1C
    bus = FakeI2C({temperature.ADDR: {temperature.T_OBJ: bytes([0x1C, 0x3A, 0])}})
    assert temperature.read_c(bus) == pytest.approx(raw * 0.02 - 273.15)


def test_temperature_returns_none_when_the_sensor_flags_an_error():
    # High bit set is the sensor's own error flag. Returning a number here
    # would feed a fabricated temperature into the dysreflexia watch.
    bus = FakeI2C({temperature.ADDR: {temperature.T_OBJ: b"\x00\x80\x00"}})
    assert temperature.read_c(bus) is None


def test_a_plausible_skin_temperature_round_trips():
    counts = int((33.5 + 273.15) / 0.02)
    bus = FakeI2C({temperature.ADDR: {temperature.T_OBJ: bytes([counts & 0xFF, counts >> 8, 0])}})
    assert temperature.read_c(bus) == pytest.approx(33.5, abs=0.02)


# ── MAX30102 ──────────────────────────────────────────────────────────

def pulse_bus(part_id=0x15, wr=0, rd=0, fifo=b"\x00\x00\x00\x00\x00\x00"):
    return FakeI2C({PULSE_ADDR: {PART_ID: bytes([part_id]), FIFO_WR: bytes([wr]),
                                 FIFO_RD: bytes([rd]), FIFO_DATA: fifo}})


def test_pulse_sensor_refuses_to_start_on_a_wrong_part_id():
    # A missing or mis-wired sensor must fail loudly at init rather than
    # quietly returning zeros that look like a flatline.
    with pytest.raises(OSError):
        MAX30102(pulse_bus(part_id=0x00))


def test_pulse_sensor_accepts_the_real_part_id():
    assert MAX30102(pulse_bus()).fs == 25


def test_pulse_sensor_resets_then_enters_spo2_mode():
    bus = pulse_bus()
    MAX30102(bus)
    modes = [d[0] for a, r, d in bus.writes if r == 0x09]
    assert modes[0] == 0x40, "reset first"
    assert modes[-1] == 0x03, "SpO2 mode last, so both LEDs run"


def test_pulse_sensor_clears_all_three_fifo_pointers():
    bus = pulse_bus()
    MAX30102(bus)
    for reg in (FIFO_WR, 0x05, FIFO_RD):
        assert bus.wrote(PULSE_ADDR, reg) == 0, "a stale pointer reads garbage on first poll"


def test_pulse_sensor_sets_both_led_currents():
    bus = pulse_bus()
    MAX30102(bus, led_current=0x30)
    assert bus.wrote(PULSE_ADDR, 0x0C) == 0x30
    assert bus.wrote(PULSE_ADDR, 0x0D) == 0x30


def test_fifo_config_matches_the_sample_rate_the_driver_reports():
    # SPO2_CFG 0x27 is 100 samples per second; 0x08 averages 4. fs = 25.
    bus = pulse_bus()
    s = MAX30102(bus)
    assert bus.wrote(PULSE_ADDR, 0x0A) == 0x27
    assert s.fs == 25


def test_fifo_keeps_the_newest_samples_when_it_fills():
    # Decided Dec 27 2026. The driver wrote 0x4F while commenting "rollover
    # on", and bit 4 was clear, so rollover was off and a full FIFO dropped
    # NEW samples and kept stale ones.
    #
    # The sample loop polls every 40 ms against 25 samples a second, so a
    # 32-deep FIFO never fills in normal running. It fills when the loop
    # stalls, during a BLE write or a GC pause. With rollover off, a stall
    # keeps the samples from BEFORE it and the write pointer stops advancing,
    # so the count goes wrong too. A rolling 10 s heart rate window wants the
    # newest samples, so rollover is on.
    bus = pulse_bus()
    MAX30102(bus)
    cfg = bus.wrote(PULSE_ADDR, 0x08)
    assert cfg == 0x5F
    assert (cfg >> 5) & 0b111 == 0b010, "4-sample average"
    assert (cfg >> 4) & 1 == 1, "rollover on: a full FIFO sheds the oldest"
    assert cfg & 0b1111 == 15, "almost-full at 15"


def ready(sensor, bus, wr, rd, fifo=b"\x00\x00\x00\x00\x00\x00"):
    """Set the FIFO pointers AFTER construction.

    __init__ zeroes all three pointers, which is the right thing to do, so a
    fixture that sets them first has them wiped before read() ever runs.
    """
    bus.registers[PULSE_ADDR][FIFO_WR] = bytes([wr])
    bus.registers[PULSE_ADDR][FIFO_RD] = bytes([rd])
    bus.registers[PULSE_ADDR][FIFO_DATA] = fifo
    return sensor


def test_init_clears_the_pointers_even_if_the_chip_had_stale_ones():
    # Written as a fixture bug first: the driver really does wipe them.
    bus = pulse_bus(wr=9, rd=4)
    s = MAX30102(bus)
    assert s.read() == [], "stale pointers must not survive a reset"


def test_reads_every_pending_sample():
    bus = pulse_bus()
    s = ready(MAX30102(bus), bus, wr=3, rd=0)
    assert len(s.read()) == 3


def test_reads_nothing_when_the_pointers_agree():
    bus = pulse_bus()
    s = ready(MAX30102(bus), bus, wr=7, rd=7)
    assert s.read() == []


def test_handles_the_fifo_pointer_wrapping_round():
    # Write pointer has wrapped past the 32-sample FIFO. 30, 31, 0, 1 is four
    # samples; without the mask this reads as a negative count and loses them.
    bus = pulse_bus()
    s = ready(MAX30102(bus), bus, wr=2, rd=30)
    assert len(s.read()) == 4


def test_unpacks_red_and_ir_as_eighteen_bit_values():
    # Six bytes: three per channel, top six bits ignored.
    bus = pulse_bus()
    s = ready(MAX30102(bus), bus, wr=1, rd=0, fifo=b"\x03\xFF\xFF\x00\x12\x34")
    red, ir = s.read()[0]
    assert red == 0x3FFFF, "full scale"
    assert ir == 0x01234


def test_masks_off_the_unused_high_bits():
    # 0xFF in the top byte must not leak into the sample value.
    bus = pulse_bus()
    s = ready(MAX30102(bus), bus, wr=1, rd=0, fifo=b"\xFF\x00\x01\xFF\x00\x02")
    red, ir = s.read()[0]
    assert red == 0x30001
    assert ir == 0x30002
