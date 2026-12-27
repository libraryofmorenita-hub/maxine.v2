"""The bedside e-paper adapter.

Screen already degrades to the serial console when the panel driver is
missing, so it runs on a laptop untouched. That made it testable all along,
and it was still untested: the formatting, the fault lines and the refresh
guard are what a nurse actually reads.
"""
import sys, os

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "firmware", "bedside"))

from display.epaper import Screen, fmt, W, H


def test_falls_back_to_the_console_without_a_panel():
    # The whole point of the fallback: bedside logic runs on a bare board.
    assert Screen().epd is None


def test_frame_buffer_size_matches_the_panel():
    # 400x300 one bit per pixel. A mismatch here corrupts the whole frame.
    assert W * H // 8 == 15000


# ── fmt ───────────────────────────────────────────────────────────────

def test_fmt_shows_dashes_for_missing_values():
    # A missing vital must never print as 0, which reads as a real reading.
    assert fmt(None, " bpm") == "--"


def test_fmt_rounds_to_the_requested_places():
    assert fmt(36.64, " C", 1) == "36.6 C"
    assert fmt(72.4, " bpm") == "72 bpm"


def test_fmt_keeps_zero_as_a_number():
    # 0 is falsy; a truthiness check instead of an is-None check would hide it.
    assert fmt(0, " /min") == "0 /min"


# ── show ──────────────────────────────────────────────────────────────

def lines(capsys):
    return capsys.readouterr().out.strip().split("\n")


def test_show_prints_every_vital_and_the_state(capsys):
    Screen().show({"hr": 72, "sbp": 128, "dbp": 82, "temp_c": 36.64, "resp": 14},
                  "calm", [])
    out = lines(capsys)
    assert out[0] == "HR   72 bpm"
    assert out[1] == "BP   128/82"
    assert out[2] == "TEMP 36.6 C"
    assert out[3] == "RESP 14 /min"
    assert "STATE: CALM" in out


def test_show_dashes_an_empty_reading_set(capsys):
    Screen().show({}, "calm", [])
    out = lines(capsys)
    assert out[0] == "HR   --"
    assert out[1] == "BP   --"
    assert out[2] == "TEMP --"
    assert out[3] == "RESP --"


def test_show_lists_each_fault(capsys):
    Screen().show({}, "alert", [("link", "no packet for 20 s"),
                                ("temperature", "sensor fault")])
    out = lines(capsys)
    assert "! link: no packet for 20 s" in out
    assert "! temperature: sensor fault" in out


def test_show_skips_a_repeat_frame(capsys):
    # E-paper refresh is slow and wears the panel, so an unchanged frame must
    # not be redrawn. This is the only reason the display is usable at all.
    s = Screen()
    d = {"hr": 72, "temp_c": 36.6}
    s.show(d, "calm", [])
    capsys.readouterr()
    s.show(d, "calm", [])
    assert capsys.readouterr().out == ""


def test_show_redraws_when_a_value_changes(capsys):
    s = Screen()
    s.show({"hr": 72}, "calm", [])
    capsys.readouterr()
    s.show({"hr": 73}, "calm", [])
    assert "HR   73 bpm" in capsys.readouterr().out


def test_show_redraws_when_only_the_state_changes(capsys):
    # The vitals can sit still while the monitor escalates. Missing this would
    # leave a stale CALM on screen during an alert.
    s = Screen()
    d = {"hr": 72}
    s.show(d, "calm", [])
    capsys.readouterr()
    s.show(d, "alerting", [])
    assert "STATE: ALERTING" in capsys.readouterr().out


def test_show_redraws_when_a_fault_appears(capsys):
    s = Screen()
    d = {"hr": 72}
    s.show(d, "calm", [])
    capsys.readouterr()
    s.show(d, "calm", [("link", "no packet for 20 s")])
    assert "! link: no packet for 20 s" in capsys.readouterr().out


@pytest.mark.parametrize("reading", ({"sbp": 128}, {"dbp": 82}))
def test_a_half_populated_pressure_shows_dashes(reading, capsys):
    # Fixed Dec 27 2026. The guard tested sbp and then indexed both, so a
    # reading with one half raised KeyError and took down the display task.
    # main.py sets the pair together, so it could not happen from there, and
    # it would have bitten anyone setting either half elsewhere. Half a blood
    # pressure is not a reading, so it prints as missing.
    Screen().show(reading, "calm", [])
    assert lines(capsys)[1] == "BP   --"


def test_both_halves_still_print_together(capsys):
    Screen().show({"sbp": 128, "dbp": 82}, "calm", [])
    assert lines(capsys)[1] == "BP   128/82"
