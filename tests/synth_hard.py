"""Realistic corruptions of the synthetic signals.

synth.py produces clean signals, which is why every vitals test passes. A
wrist on a moving body, under a strap that slides, in a cold crawlspace,
produces none of these conditions. These generators add the artifacts that
actually show up in PPG and chest accelerometry, so the algorithms can be
measured where they will really run.

Everything here is seeded and deterministic.
"""
import math
import random

from synth import ppg, chest


def motion_bursts(xs, fs, bursts=3, seconds=1.2, amplitude=3.0, seed=11):
    """Large low-frequency excursions, as when the arm swings or the body shifts.

    This is the dominant PPG artifact in the field and it is far larger than
    the pulse itself, which is why amplitude alone cannot be trusted.
    """
    rnd = random.Random(seed)
    out = list(xs)
    n = len(out)
    width = int(seconds * fs)
    for _ in range(bursts):
        start = rnd.randrange(0, max(1, n - width))
        f = rnd.uniform(0.5, 2.5)
        for i in range(width):
            if start + i < n:
                env = math.sin(math.pi * i / width)      # smooth in and out
                out[start + i] += amplitude * env * math.sin(2 * math.pi * f * i / fs)
    return out


def strap_slide(xs, fs, decay_to=0.25):
    """Amplitude falls away as the sensor loses contact pressure.

    The pulse is still there, at a fraction of the amplitude a fixed
    threshold expects.
    """
    n = len(xs)
    return [x * (1.0 - (1.0 - decay_to) * (i / n)) for i, x in enumerate(xs)]


def dropout(xs, fs, at=0.4, seconds=2.0):
    """The sensor leaves the skin. Flat, with a little electrical noise."""
    out = list(xs)
    start = int(at * len(out))
    rnd = random.Random(13)
    for i in range(int(seconds * fs)):
        if start + i < len(out):
            out[start + i] = rnd.gauss(0, 0.01)
    return out


def baseline_wander(xs, fs, hz=0.08, amplitude=2.0):
    """Slow drift from breathing, posture and temperature."""
    return [x + amplitude * math.sin(2 * math.pi * hz * i / fs) for i, x in enumerate(xs)]


def dicrotic_heavy(bpm, seconds, fs=50, seed=1):
    """A PPG with a pronounced dicrotic notch.

    The secondary bump of the arterial waveform is a real feature, not noise.
    When it grows it looks like a second beat, and a peak counter reports
    double the true rate.
    """
    rnd = random.Random(seed)
    out, phase = [], 0.0
    for i in range(int(seconds * fs)):
        phase += bpm / 60.0 / fs
        p = phase % 1.0
        beat = math.exp(-((p - 0.2) ** 2) / 0.004) + 0.85 * math.exp(-((p - 0.5) ** 2) / 0.006)
        out.append(beat + rnd.gauss(0, 0.03))
    return out


def noisy(bpm, seconds, fs=50, noise=0.5, seed=7):
    """A poor but usable signal. Cold fingers, dark skin, loose fit."""
    return ppg(bpm, seconds, fs=fs, noise=noise, seed=seed)


# ── chest / respiration ───────────────────────────────────────────────

def cardiac_ripple(xs, fs, bpm=70, amplitude=0.004, seed=17):
    """The heartbeat rides on the chest accelerometer.

    At 70 bpm this is 1.17 Hz against a breathing rate near 0.25 Hz, so any
    method that counts crossings without filtering counts heartbeats.
    """
    return [x + amplitude * math.sin(2 * math.pi * bpm / 60.0 * i / fs)
            for i, x in enumerate(xs)]


def shallow(xs, factor=0.2):
    """Shallow breathing. The rate is unchanged and the amplitude is not."""
    return [x * factor for x in xs]


def chest_motion(xs, fs, seconds=3.0, amplitude=0.05, at=0.3, seed=19):
    """The patient rolls over. Orders of magnitude above the breathing signal."""
    rnd = random.Random(seed)
    out = list(xs)
    start = int(at * len(out))
    width = int(seconds * fs)
    for i in range(width):
        if start + i < len(out):
            env = math.sin(math.pi * i / width)
            out[start + i] += amplitude * env * rnd.gauss(0, 1)
    return out


def apnea(xs, fs, at=0.45, seconds=8.0):
    """Breathing stops. The signal goes quiet and the rate is undefined.

    Reporting a confident rate through an apnea is the dangerous failure.
    """
    out = list(xs)
    start = int(at * len(out))
    rnd = random.Random(23)
    for i in range(int(seconds * fs)):
        if start + i < len(out):
            out[start + i] = rnd.gauss(0, 0.0005)
    return out
