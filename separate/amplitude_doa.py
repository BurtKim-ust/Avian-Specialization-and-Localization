"""
Amplitude-based Direction-of-Arrival.

Given per-mic RMS values and the math-convention angle of each mic, compute
a direction estimate as the energy-weighted vector sum of the mic positions
on the unit circle. This is an alternative to GCC-PHAT (`bird_doa.py`) that
does not depend on sub-sample timing and therefore works fine at low sample
rates or small mic spacings, where GCC-PHAT loses angular resolution.

Conventions
-----------
- Angles are in MATH convention: degrees CCW from +x (East). Mic 0 is at 90 deg
  (North/top) for the standard equilateral layout.
- Returned direction is also math-convention degrees in [0, 360).
- The "directionality" return value is in [0, 1]: 1 = sharply pointed,
  0 = isotropic / equal energy on all mics.

Usage (CLI)
-----------
    python3 amplitude_doa.py path/to/mic0.wav path/to/mic1.wav path/to/mic2.wav
"""

from __future__ import annotations

import math
import sys
import wave
import struct
from typing import Iterable, Optional, Sequence, Tuple


# Default mic layout matches bird_doa.py / birdnet_server.py
DEFAULT_MIC_ANGLES_MATH = (90.0, 330.0, 210.0)


def wav_rms(path: str) -> float:
    """Compute RMS of a 16-bit PCM mono/multi-channel WAV, normalised to [0, 1]."""
    with wave.open(path, "r") as w:
        nframes = w.getnframes()
        nch = w.getnchannels()
        sampwidth = w.getsampwidth()
        if sampwidth != 2:
            raise ValueError(f"{path}: only 16-bit PCM supported (got {sampwidth*8}-bit)")
        raw = w.readframes(nframes)
        total = nframes * nch
        samples = struct.unpack(f"<{total}h", raw)
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768.0


def amplitude_doa(
    rms_values: Sequence[float],
    mic_angles_math_deg: Sequence[float] = DEFAULT_MIC_ANGLES_MATH,
    gains: Optional[Sequence[float]] = None,
    weight: str = "energy",
) -> Tuple[Optional[float], float, list[float]]:
    """
    Estimate the source direction from per-mic loudness.

    Parameters
    ----------
    rms_values
        Linear-amplitude RMS for each mic, same order as `mic_angles_math_deg`.
    mic_angles_math_deg
        Each mic's outward-facing angle in math convention (CCW from +x).
    gains
        Optional per-mic calibration multipliers; applied to RMS before
        weighting. Use the same `gains` your calibration system stores.
    weight
        "energy" (default): weight by RMS**2 — sharper, follows acoustic energy.
        "amplitude": weight by RMS — softer, more tolerant of one dominant mic.

    Returns
    -------
    (direction_math_deg, directionality, calibrated_rms)
        direction is None when total energy is essentially zero.
        directionality is in [0, 1] (1 = sharp, 0 = isotropic).
        calibrated_rms is the gain-adjusted RMS per channel.
    """
    if len(rms_values) != len(mic_angles_math_deg):
        raise ValueError("rms_values and mic_angles must have the same length")

    if gains is None:
        cal_rms = [float(r) for r in rms_values]
    else:
        if len(gains) != len(rms_values):
            raise ValueError("gains length must match rms_values")
        cal_rms = [float(r) * float(g) for r, g in zip(rms_values, gains)]

    if weight == "energy":
        weights = [r * r for r in cal_rms]
    elif weight == "amplitude":
        weights = [abs(r) for r in cal_rms]
    else:
        raise ValueError(f"unknown weight={weight!r}")

    total = sum(weights)
    if total < 1e-12:
        return None, 0.0, cal_rms

    x = 0.0
    y = 0.0
    for w, ang in zip(weights, mic_angles_math_deg):
        rad = math.radians(ang)
        x += w * math.cos(rad)
        y += w * math.sin(rad)

    direction = math.degrees(math.atan2(y, x)) % 360.0
    directionality = math.sqrt(x * x + y * y) / total
    return direction, directionality, cal_rms


def math_to_compass(deg: float) -> float:
    return (90.0 - deg) % 360.0


def cardinal(compass_deg: float) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int(round(compass_deg / 45)) % 8]


def _cli(argv: Iterable[str]) -> int:
    args = list(argv)
    if len(args) < 1:
        print(__doc__)
        return 1
    if len(args) != 3:
        print("Usage: amplitude_doa.py mic0.wav mic1.wav mic2.wav", file=sys.stderr)
        return 2

    rms = [wav_rms(p) for p in args]
    direction, directionality, cal = amplitude_doa(rms)
    print(f"RMS:         {[f'{r:.6f}' for r in rms]}")
    if direction is None:
        print("All mics effectively silent — no direction.")
        return 0
    comp = math_to_compass(direction)
    print(f"Direction:   {direction:6.1f} deg math  =  {comp:6.1f} deg compass  ({cardinal(comp)})")
    print(f"Directionality: {directionality:.3f}  (1.0 = sharp, 0.0 = isotropic)")
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
