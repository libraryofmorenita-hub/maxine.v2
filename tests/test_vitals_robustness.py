"""The vitals algorithms under realistic signal conditions.

test_vitals.py feeds clean synthetic signals and passes comfortably. A wrist
on a moving body, under a strap that slides, reads nothing like that. These
tests measure the same functions against the artifacts that actually occur,
and pin both what holds up and what does not.

The most important test in this file is the apnea group at the bottom. It
documents a gap rather than asserting correct behaviour, and it is written to
fail loudly the day someone closes that gap, so the decision gets made on
purpose.
"""
import sys, os, math, random

import pytest

sys.path.insert(0, os.path.dirname(__file__))

import vitals
from synth import ppg, chest
import synth_hard as H

RATES = (48, 62, 75, 95, 110)


# ── what holds up ─────────────────────────────────────────────────────

@pytest.mark.parametrize("bpm", RATES)
def test_heart_rate_survives_baseline_wander(bpm):
    # detrend() earns its place here: slow drift from posture and
    # temperature does not move the answer.
    hr = vitals.heart_rate(H.baseline_wander(ppg(bpm, 10), 50), 50)
    assert hr is not None and abs(hr - bpm) < 3


@pytest.mark.parametrize("bpm", RATES)
def test_heart_rate_survives_a_sliding_strap(bpm):
    # Amplitude falls to a quarter across the window. The hysteresis in
    # find_beats is relative, so the pulse is still found.
    hr = vitals.heart_rate(H.strap_slide(ppg(bpm, 10), 50), 50)
    assert hr is not None and abs(hr - bpm) < 3


@pytest.mark.parametrize("bpm", RATES)
def test_heart_rate_survives_a_two_second_dropout(bpm):
    # Losing skin contact for 2 s of 10 leaves enough beats to time.
    hr = vitals.heart_rate(H.dropout(ppg(bpm, 10), 50), 50)
    assert hr is not None and abs(hr - bpm) < 3


@pytest.mark.parametrize("brpm", (8, 12, 16, 22))
def test_respiration_rejects_the_heartbeat(brpm):
    # A 70 bpm cardiac ripple is 1.17 Hz against breathing near 0.25 Hz.
    # The 1 s moving average removes it, so crossings count breaths.
    r = vitals.respiration_rate(H.cardiac_ripple(chest(brpm, 60), 25), 25)
    assert r is not None and abs(r - brpm) < 1.5


@pytest.mark.parametrize("brpm", (8, 12, 16, 22))
def test_respiration_survives_shallow_breathing(brpm):
    # Amplitude drops to a fifth. The hysteresis is a fraction of the
    # window's own amplitude, so shallow breaths still register.
    r = vitals.respiration_rate(H.shallow(chest(brpm, 60)), 25)
    assert r is not None and abs(r - brpm) < 1.5


@pytest.mark.parametrize("brpm", (8, 12, 16, 22))
def test_respiration_survives_a_roll_over(brpm):
    r = vitals.respiration_rate(H.chest_motion(chest(brpm, 60), 25), 25)
    assert r is not None and abs(r - brpm) < 1.5


# ── the motion gate, which is a safety mechanism ──────────────────────

def imu_window(moving, seed=5):
    rnd = random.Random(seed)
    w = [1.0 + rnd.gauss(0, 0.004) for _ in range(125)]   # 5 s at 25 Hz
    if moving:
        for i in range(40, 95):
            w[i] += 0.30 * math.sin(2 * math.pi * 1.5 * i / 25)
    return w


def test_motion_gate_opens_when_the_body_is_still():
    assert vitals.motion_level(imu_window(False), 25) <= 0.05


def test_motion_gate_shuts_when_the_body_moves():
    # main.py sends no heart rate while this is above 0.05. Lowering the
    # threshold past this point would let corrupted rates through.
    assert vitals.motion_level(imu_window(True), 25) > 0.05


def test_motion_corrupts_heart_rate_which_is_why_the_gate_exists():
    # Documents the size of the error the gate protects against. The damage
    # is rate-dependent: a motion burst near the true rate's own frequency
    # does little, while 62 bpm reads as roughly double. That unpredictability
    # is the argument for gating on the IMU instead of trusting the PPG.
    errors = {}
    for bpm in RATES:
        hr = vitals.heart_rate(H.motion_bursts(ppg(bpm, 10), 50), 50)
        assert hr is not None, "it fails confidently, which is the danger"
        errors[bpm] = abs(hr - bpm)
    assert max(errors.values()) > 50, f"worst case should be severe: {errors}"
    assert errors[62] > 50, f"62 bpm roughly doubles: {errors}"


# ── where it is weak ──────────────────────────────────────────────────

def test_heart_rate_degrades_on_a_poorly_perfused_signal():
    # Cold hands, loose fit, or darker skin on an optical sensor. The FDA's
    # 2024 analysis found pulse oximeters read differently across skin tone,
    # so a low-amplitude PPG is a population issue and not an edge case.
    # Errors here reach tens of bpm and some windows return None.
    errs, nones = [], 0
    for bpm in RATES:
        hr = vitals.heart_rate(H.noisy(bpm, 10), 50)
        if hr is None:
            nones += 1
        else:
            errs.append(abs(hr - bpm))
    assert nones > 0 or max(errs) > 10, "current behaviour: noise is not handled"


def test_a_strong_dicrotic_notch_can_silence_the_reading():
    # The secondary arterial bump is a real waveform feature. When it grows,
    # find_beats either double-counts or rejects the window.
    results = [vitals.heart_rate(H.dicrotic_heavy(bpm, 10), 50) for bpm in RATES]
    assert any(r is None for r in results), "current behaviour: some windows drop out"


# ── the gap that matters ──────────────────────────────────────────────
#
# respiration_rate() reports the MEDIAN interval between breaths. A stretch
# with no breathing produces one long interval, which the median discards as
# an outlier. The function therefore reports the rate of the breathing that
# happened and says nothing about the breathing that stopped.
#
# supervisor.py cannot cover this. It faults a channel that sends NO value
# for 60 s, and this channel keeps sending a confident, plausible number.
#
# MAXINE is a research prototype and is not on a patient, so nothing is at
# risk today. These tests pin the current behaviour so the gap is visible,
# and they are written to FAIL once apnea detection lands, which forces the
# clinical decision to be made deliberately.

@pytest.mark.parametrize("seconds", (8, 15, 30))
def test_apnea_is_currently_invisible(seconds):
    signal = H.apnea(chest(14, 60), 25, at=0.35, seconds=seconds)
    reported = vitals.respiration_rate(signal, 25)
    assert reported is not None, "it reports rather than abstaining"
    assert abs(reported - 14) < 1.5, (
        "A 30 s stop inside a 60 s window still reads as normal breathing. "
        "When apnea detection lands this assertion should fail: change it then."
    )


def test_the_median_is_what_hides_the_gap():
    # Direct demonstration, independent of the apnea helper. Breath intervals
    # of 4 s with one 30 s gap: the mean moves a long way, the median does not.
    intervals = [4.0] * 10 + [30.0] + [4.0] * 10
    assert vitals.median(intervals) == 4.0
    assert vitals.mean(intervals) > 5.0


def test_total_silence_is_still_caught():
    # The one case that does abstain: a flat signal has no amplitude, so the
    # amp <= 1e-6 guard fires. Apnea inside a breathing window is the gap.
    assert vitals.respiration_rate([0.0] * 1500, 25) is None
