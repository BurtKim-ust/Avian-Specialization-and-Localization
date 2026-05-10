"""
Local DOA harness — runs bird_doa.py against test/0, test/1, test/2 and
compares the computed DOA to the expected mic-direction for each scenario.

Run from anywhere:
    python3 C:/senior_project/bird_watcher/test/run_local_doa.py
"""

import os
import sys
import math
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
SEPARATE = os.path.normpath(os.path.join(HERE, "..", "separate"))
sys.path.insert(0, SEPARATE)

from bird_doa import loc_save_clips  # noqa: E402
from amplitude_doa import amplitude_doa, wav_rms, DEFAULT_MIC_ANGLES_MATH  # noqa: E402


# Mic directions in MATH convention (CCW from +x), exactly as bird_doa.py uses them.
MIC_MATH_DEG = {0: 90.0, 1: 330.0, 2: 210.0}
MIC_LABEL = {0: "CH0 (top / North)", 1: "CH1 (bottom-right / SE)", 2: "CH2 (bottom-left / SW)"}

MATCH_TOLERANCE_DEG = 45.0


def math_to_compass(deg: float) -> float:
    return (90.0 - deg) % 360.0


def cardinal(compass_deg: float) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int(round(compass_deg / 45)) % 8]


def angular_diff(a: float, b: float) -> float:
    d = abs((a - b) % 360.0)
    return min(d, 360.0 - d)


def run_scenario(scenario_id: int):
    folder = os.path.join(HERE, str(scenario_id))
    array = os.path.join(folder, "mics.wav")
    merged = os.path.join(folder, "merged.csv")
    out = os.path.join(folder, "doas_local.csv")

    if not os.path.exists(array) or not os.path.exists(merged):
        print(f"[scenario {scenario_id}] missing files — skipping")
        return None

    expected_math = MIC_MATH_DEG[scenario_id]

    print(f"\n{'=' * 64}")
    print(f"Scenario {scenario_id}: sound from {MIC_LABEL[scenario_id]}")
    print(f"  Expected DOA: {expected_math:.0f} deg math "
          f"= {math_to_compass(expected_math):.0f} deg compass = {cardinal(math_to_compass(expected_math))}")
    print(f"{'=' * 64}")

    print("Running bird_doa.loc_save_clips ...", flush=True)
    loc_save_clips(array, merged, out)

    df = pd.read_csv(out)
    if df.empty:
        print("  No detections returned.")
        return None

    print()
    print(f"  {'#':>2}  {'Species':<22} {'Conf':>6}  {'best_doa':>9}  {'compass':>8}  {'card':>5}  {'diff vs exp':>13}")
    print(f"  {'-' * 76}")
    for i, row in df.iterrows():
        b = row.get("best_doa")
        if pd.isna(b):
            print(f"  {i+1:>2}  {row['species'][:22]:<22} {row['confidence']:>6.3f}    n/a       n/a    n/a            n/a")
            continue
        comp = math_to_compass(float(b))
        card = cardinal(comp)
        diff = angular_diff(float(b), expected_math)
        marker = " OK" if diff <= MATCH_TOLERANCE_DEG else " X "
        print(f"  {i+1:>2}  {row['species'][:22]:<22} {row['confidence']:>6.3f}  "
              f"{b:>7.1f} deg  {comp:>6.1f} deg  {card:>5}  {diff:>10.1f} deg{marker}")

    # Aggregate: confidence-weighted vector mean of all DOAs
    weights, x, y = 0.0, 0.0, 0.0
    for _, row in df.iterrows():
        b = row.get("best_doa")
        if pd.isna(b):
            continue
        w = float(row["confidence"])
        rad = math.radians(float(b))
        x += w * math.cos(rad)
        y += w * math.sin(rad)
        weights += w
    if weights > 0:
        agg_math = math.degrees(math.atan2(y, x)) % 360.0
        diff = angular_diff(agg_math, expected_math)
        comp = math_to_compass(agg_math)
        verdict = "MATCH" if diff <= MATCH_TOLERANCE_DEG else "MISMATCH"
        print(f"\n  GCC-PHAT aggregate (weighted vector mean): {agg_math:.1f} deg math = "
              f"{comp:.1f} deg compass = {cardinal(comp)}  "
              f"(diff {diff:.1f} deg -> {verdict})")

    # ── Amplitude-based DOA on the same scenario ─────────────────────────
    rms_values = [
        wav_rms(os.path.join(folder, f"mic{i}.wav")) for i in range(3)
    ]
    amp_dir, dirness, _ = amplitude_doa(rms_values, DEFAULT_MIC_ANGLES_MATH)
    print(f"\n  Per-mic RMS: " + "  ".join(
        f"CH{i}={r:.6f}" for i, r in enumerate(rms_values)
    ))
    if amp_dir is None:
        print("  Amplitude DOA: all mics silent")
    else:
        amp_diff = angular_diff(amp_dir, expected_math)
        amp_comp = math_to_compass(amp_dir)
        amp_verdict = "MATCH" if amp_diff <= MATCH_TOLERANCE_DEG else "MISMATCH"
        print(f"  Amplitude DOA: {amp_dir:.1f} deg math = "
              f"{amp_comp:.1f} deg compass = {cardinal(amp_comp)}  "
              f"(diff {amp_diff:.1f} deg, directionality {dirness:.2f} -> {amp_verdict})")
    return df


def main():
    for sid in (0, 1, 2):
        run_scenario(sid)


if __name__ == "__main__":
    main()
