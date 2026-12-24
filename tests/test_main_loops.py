"""The two device entry points.

Both files built their hardware and started their loop at import, so nothing in
them could be reached from a test: 141 lines, including on_packet, which is the
only path from a received packet into the AD monitor and the supervisor. A bug
there makes a silent monitor look like a calm patient, which is the exact
failure supervisor.py exists to prevent.

Importing these modules now works because the asyncio.run call sits behind an
__name__ guard and the fakes stand in for machine and bluetooth.
"""
import sys, os

import pytest

sys.path.insert(0, os.path.dirname(__file__))
for sub in ("shared", "wearable", "bedside"):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "firmware", sub))

import fake_machine, fake_bluetooth
from fake_machine import FakeI2C

# Seed the bus before importing: MAX30102 refuses to construct without a part
# ID, and MPU6050 reads the accel block straight away.
fake_machine.DEFAULT_REGISTERS = {
    0x57: {0xFF: b"\x15", 0x04: b"\x00", 0x06: b"\x00",
           0x07: b"\x00\x00\x00\x00\x00\x00"},
    0x68: {0x3B: b"\x00\x00\x00\x00\x40\x00"},
    0x5A: {0x07: bytes([0x1C, 0x3A, 0x00])},
}
sys.modules.setdefault("machine", fake_machine)
sys.modules.setdefault("bluetooth", fake_bluetooth)

import ble_protocol

FIRMWARE = os.path.join(os.path.dirname(__file__), "..", "firmware")


def load(unit, name):
    """Import firmware/<unit>/main.py under its own module name.

    Both entry points are called main.py, so a plain `import main` picks
    whichever directory sys.path happens to reach first.
    """
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(FIRMWARE, unit, "main.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


wearable = load("wearable", "wearable_main")


def packet(seq=0, **kw):
    kw.setdefault("battery", 90)
    return ble_protocol.encode(seq, **kw)


# ── wearable: battery gauge ───────────────────────────────────────────

def set_adc(raw):
    wearable.battery_adc.raw = raw
    return wearable.battery_pct()


def adc_for(volts):
    """ADC counts for a pack voltage, through the 1:1 divider."""
    return round(volts / 2 / 3.3 * 4095)


def test_battery_reports_full_at_pack_voltage():
    assert set_adc(adc_for(4.2)) == 100


def test_battery_reports_empty_at_the_floor():
    assert set_adc(adc_for(3.3)) == 0


def test_battery_is_linear_in_between():
    assert set_adc(adc_for(3.75)) == pytest.approx(50, abs=1)


def test_battery_never_reports_outside_zero_to_a_hundred():
    # A cell below the floor or a rail above 4.2 must not print -40% or 366%.
    assert set_adc(0) == 0
    assert set_adc(4095) == 100


def test_battery_crosses_the_low_warning_where_the_supervisor_expects():
    # The wearable raises FLAG_LOW_BATTERY at 15% and the supervisor faults at
    # the same number, so the two must agree or the display disagrees with the
    # packet it is showing.
    from supervisor import LOW_BATTERY
    assert LOW_BATTERY == 15
    low = adc_for(3.3 + 0.9 * 0.15)
    assert set_adc(low) == pytest.approx(15, abs=1)


# ── bedside: on_packet, the glue ──────────────────────────────────────

@pytest.fixture
def bedside():
    """A freshly loaded bedside module, so state does not leak between tests.

    main.py keeps latest, prev_seq, the monitor and the supervisor at module
    level, so a shared import would carry one test's packets into the next.
    """
    for name in ("bedside_main", "ad_monitor", "supervisor"):
        sys.modules.pop(name, None)
    mod = load("bedside", "bedside_main")
    mod.cuff.uart = fake_machine.UART()
    return mod


def test_a_good_packet_lands_in_latest(bedside):
    bedside.on_packet(packet(1, hr=72.0, temp_c=36.6, resp=14.0))
    assert bedside.latest["hr"] == pytest.approx(72.0)
    assert bedside.latest["temp_c"] == pytest.approx(36.6)
    assert bedside.latest["seq"] == 1


def test_a_corrupt_packet_changes_nothing(bedside):
    # decode raises ValueError, which on_packet swallows. Anything else here
    # kills the BLE IRQ handler and the link dies silently.
    bedside.on_packet(packet(1, hr=72.0))
    before = dict(bedside.latest)
    bedside.on_packet(b"\x00" * 16)      # CRC will not match
    assert bedside.latest == before


def test_a_short_packet_changes_nothing(bedside):
    bedside.on_packet(b"\x01\x02\x03")
    assert bedside.latest == {}


def test_the_link_is_marked_on_every_packet(bedside):
    # Even a packet carrying no vitals proves the radio is alive.
    bedside.on_packet(packet(1))
    assert "link" in bedside.sup.last_good


def test_a_channel_is_marked_only_when_it_carries_a_value(bedside):
    # Marking a channel for a missing reading would tell the supervisor the
    # sensor is fine while it is in fact dead. This is the core of the design.
    bedside.on_packet(packet(1, hr=72.0))
    assert "heart_rate" in bedside.sup.last_good
    assert "temperature" not in bedside.sup.last_good
    assert "respiration" not in bedside.sup.last_good


def test_every_channel_is_marked_when_all_are_present(bedside):
    bedside.on_packet(packet(1, hr=72.0, temp_c=36.6, resp=14.0))
    for ch in ("heart_rate", "temperature", "respiration", "link"):
        assert ch in bedside.sup.last_good


def test_battery_reaches_the_supervisor(bedside):
    bedside.on_packet(packet(1, hr=72.0, battery=12))
    assert bedside.sup.battery == 12
    assert any(ch == "battery" for ch, _ in bedside.sup.faults(0))


def test_consecutive_packets_report_no_loss(bedside):
    bedside.on_packet(packet(1, hr=72.0))
    bedside.on_packet(packet(2, hr=72.0))
    assert bedside.latest["lost"] == 0


def test_a_gap_in_sequence_is_counted(bedside):
    bedside.on_packet(packet(1, hr=72.0))
    bedside.on_packet(packet(5, hr=72.0))
    assert bedside.latest["lost"] == 3


def test_the_first_packet_reports_no_loss(bedside):
    # prev_seq starts as None; treating that as a gap would report a huge loss
    # the moment the bedside unit powers on.
    bedside.on_packet(packet(400, hr=72.0))
    assert bedside.latest["lost"] == 0


def test_a_corrupt_packet_does_not_advance_the_sequence(bedside):
    # Otherwise one bad packet fabricates a gap in the next good one.
    bedside.on_packet(packet(1, hr=72.0))
    bedside.on_packet(b"\x00" * 16)
    bedside.on_packet(packet(2, hr=72.0))
    assert bedside.latest["lost"] == 0


def test_the_heart_rate_reaches_the_ad_monitor(bedside):
    # The whole reason the bedside unit exists.
    for seq in range(1, 6):
        bedside.on_packet(packet(seq, hr=72.0, temp_c=36.6))
    assert bedside.mon.state is not None


def test_a_sequence_wraparound_is_not_a_huge_loss(bedside):
    # seq is 16 bits. Without the mask, 65535 to 0 reads as -65535 lost.
    bedside.on_packet(packet(65535, hr=72.0))
    bedside.on_packet(packet(0, hr=72.0))
    assert bedside.latest["lost"] == 0
