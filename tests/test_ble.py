"""The BLE peripheral and central, against a fake bluetooth stack.

Both modules are protocol glue: an advertising payload, IRQ dispatch, and some
handle arithmetic. None of it needs a radio, but all of it was unreachable
because `import bluetooth` fails off the board.
"""
import sys, os

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "firmware", "wearable"))

import fake_bluetooth
sys.modules.setdefault("bluetooth", fake_bluetooth)

import ble_protocol
from ble_peripheral import VitalsPeripheral, _adv
from ble.ble_central import VitalsCentral

_IRQ_CONNECT, _IRQ_DISCONNECT = 1, 2
_SCAN_RESULT, _CONNECT, _DISCONNECT = 5, 7, 8
_CHAR_RESULT, _NOTIFY = 11, 18


# ── advertising payload ───────────────────────────────────────────────

def test_advertising_payload_is_well_formed():
    # Two AD structures: flags (type 0x01), then complete local name (0x09).
    # A malformed payload means the bedside unit never finds the wearable.
    p = _adv("MAXINE-W")
    assert p[0] == 2 and p[1] == 0x01 and p[2] == 6, "flags: LE general discoverable"
    assert p[3] == len("MAXINE-W") + 1, "length byte counts the type byte too"
    assert p[4] == 0x09, "complete local name"
    assert p[5:] == b"MAXINE-W"


def test_advertising_payload_fits_the_legacy_limit():
    # Legacy advertising carries 31 bytes. The name is the only variable part.
    assert len(_adv("MAXINE-W")) <= 31


# ── peripheral ────────────────────────────────────────────────────────

def test_peripheral_activates_and_advertises_on_construction():
    p = VitalsPeripheral("MAXINE-W")
    assert p.ble.is_active
    assert p.ble.did("gap_advertise"), "a peripheral nobody can see is useless"
    interval, payload = p.ble.did("gap_advertise")[0]
    assert payload == _adv("MAXINE-W")
    assert interval == 500000


def test_peripheral_registers_two_characteristics():
    p = VitalsPeripheral("MAXINE-W")
    assert p.vitals != p.command, "vitals and command must be separate handles"


def test_peripheral_tracks_connections():
    p = VitalsPeripheral("MAXINE-W")
    p.ble.fire(_IRQ_CONNECT, (7,))
    assert p.conns == {7}
    p.ble.fire(_IRQ_CONNECT, (9,))
    assert p.conns == {7, 9}
    p.ble.fire(_IRQ_DISCONNECT, (7,))
    assert p.conns == {9}


def test_peripheral_re_advertises_after_a_disconnect():
    # Without this the wearable goes silent for good after one dropout.
    p = VitalsPeripheral("MAXINE-W")
    before = len(p.ble.did("gap_advertise"))
    p.ble.fire(_IRQ_CONNECT, (7,))
    p.ble.fire(_IRQ_DISCONNECT, (7,))
    assert len(p.ble.did("gap_advertise")) == before + 1


def test_peripheral_discarding_an_unknown_connection_does_not_raise():
    p = VitalsPeripheral("MAXINE-W")
    p.ble.fire(_IRQ_DISCONNECT, (99,))   # never connected
    assert p.conns == set()


def test_send_writes_the_value_then_notifies_every_subscriber():
    p = VitalsPeripheral("MAXINE-W")
    p.ble.fire(_IRQ_CONNECT, (7,))
    p.ble.fire(_IRQ_CONNECT, (9,))
    packet = ble_protocol.encode(1, hr=72, temp_c=36.6, resp=14,
                                 motion_g=0.01, battery=90)
    p.send(packet)
    assert p.ble.did("gatts_write")[-1] == (p.vitals, bytes(packet))
    notified = {c for c, h in p.ble.did("gatts_notify")}
    assert notified == {7, 9}


def test_send_with_nobody_connected_still_writes_the_value():
    # A later reader should get the most recent vitals even with no subscriber.
    p = VitalsPeripheral("MAXINE-W")
    p.send(ble_protocol.encode(0, hr=60, battery=100))
    assert p.ble.did("gatts_write")
    assert p.ble.did("gatts_notify") == []


# ── central ───────────────────────────────────────────────────────────

def central():
    got = []
    c = VitalsCentral("MAXINE-W", got.append)
    return c, got


def scan_result(adv, addr=b"\x01\x02\x03\x04\x05\x06", addr_type=0):
    return (addr_type, addr, 0, -50, adv)


def test_central_connects_to_a_matching_advertisement():
    c, _ = central()
    c.start()
    c.ble.fire(_SCAN_RESULT, scan_result(_adv("MAXINE-W")))
    assert c.ble.did("gap_connect"), "matching device must be connected to"
    assert c.ble.did("gap_connect")[0][1] == b"\x01\x02\x03\x04\x05\x06"


def test_central_stops_scanning_once_it_finds_the_wearable():
    c, _ = central()
    c.start()
    c.ble.fire(_SCAN_RESULT, scan_result(_adv("MAXINE-W")))
    assert (None,) in [a[:1] for a in c.ble.did("gap_scan")], "scan must be cancelled"


def test_central_ignores_other_devices():
    c, _ = central()
    c.start()
    c.ble.fire(_SCAN_RESULT, scan_result(_adv("SOMEONE-ELSE")))
    assert c.ble.did("gap_connect") == []


def test_central_ignores_further_results_once_connected():
    # Connecting twice would leave the first link dangling.
    c, _ = central()
    c.start()
    c.ble.fire(_SCAN_RESULT, scan_result(_adv("MAXINE-W")))
    c.ble.fire(_CONNECT, (3,))
    c.ble.fire(_SCAN_RESULT, scan_result(_adv("MAXINE-W"), addr=b"\x09" * 6))
    assert len(c.ble.did("gap_connect")) == 1


def test_central_discovers_characteristics_on_connect():
    c, _ = central()
    c.ble.fire(_CONNECT, (3,))
    assert c.conn == 3
    assert c.ble.did("gattc_discover_characteristics")[0] == (3, 1, 0xFFFF)


def test_central_subscribes_on_the_handle_after_the_value_handle():
    # Notifications are enabled by writing 0x0001 to the CCCD, which this
    # driver assumes sits at value_handle + 1. That assumption is the single
    # most likely reason for a silent link, so it is pinned here.
    c, _ = central()
    c.ble.fire(_CONNECT, (3,))
    c.ble.fire(_CHAR_RESULT,
               (3, 20, 21, 0, fake_bluetooth.UUID(ble_protocol.VITALS_CHAR_UUID)))
    conn, handle, data, mode = c.ble.did("gattc_write")[0]
    assert (conn, handle, data) == (3, 22, b"\x01\x00")
    assert mode == 1, "write with response, so a failure is visible"


def test_central_ignores_characteristics_it_does_not_want():
    c, _ = central()
    c.ble.fire(_CONNECT, (3,))
    c.ble.fire(_CHAR_RESULT, (3, 20, 21, 0, fake_bluetooth.UUID("some-other-uuid")))
    assert c.ble.did("gattc_write") == []


def test_central_hands_each_notification_to_the_callback():
    c, got = central()
    packet = ble_protocol.encode(5, hr=80, battery=55)
    c.ble.fire(_NOTIFY, (3, 21, bytearray(packet)))
    assert got == [bytes(packet)]
    assert ble_protocol.decode(got[0])["hr"] == 80, "and it survives a round trip"


def test_central_rescans_after_a_disconnect():
    # The wearable walks out of range constantly; the link has to come back.
    c, _ = central()
    c.start()
    c.ble.fire(_CONNECT, (3,))
    before = len(c.ble.did("gap_scan"))
    c.ble.fire(_DISCONNECT, (3,))
    assert c.conn is None
    assert len(c.ble.did("gap_scan")) == before + 1


def test_central_can_reconnect_after_dropping_the_link():
    c, _ = central()
    c.start()
    c.ble.fire(_SCAN_RESULT, scan_result(_adv("MAXINE-W")))
    c.ble.fire(_CONNECT, (3,))
    c.ble.fire(_DISCONNECT, (3,))
    c.ble.fire(_SCAN_RESULT, scan_result(_adv("MAXINE-W")))
    assert len(c.ble.did("gap_connect")) == 2
