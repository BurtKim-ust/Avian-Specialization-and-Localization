#!/usr/bin/env python3
"""
GCC-PHAT Direction of Arrival estimation using 3 microphones.

Mic arrangement (equilateral triangle):
  - Mic 0: facing 0° (North)
  - Mic 1: facing 240° (South-West)
  - Mic 2: facing 120° (South-East)

Usage:
  from localization import estimate_doa
  result = estimate_doa("mic0.wav", "mic1.wav", "mic2.wav")
  print(result)  # {"direction_degrees": 45.2, "direction": "North-East", ...}
"""

import numpy as np
from scipy.io import wavfile
from scipy.signal import resample

# ── Configuration ──────────────────────────────────────────────────────────────
MIC_SPACING = 0.10          # triangle side length in metres
SPEED_OF_SOUND = 343.0      # m/s
UPSAMPLE_FACTOR = 8         # sub-sample TDOA precision
THETA_SCAN = np.arange(0, 360, 0.5)  # angular scan resolution


def load_wav_mono(path):
    """Load WAV file as mono float64 array."""
    sr, data = wavfile.read(path)
    if data.ndim > 1:
        data = data.mean(axis=1)
    return sr, data.astype(np.float64)


def gcc_phat(sig1, sig2, fs, upsample=UPSAMPLE_FACTOR, max_delay_s=None):
    """
    Compute GCC-PHAT cross-correlation between two signals.
    Returns the time delay (in seconds) of sig2 relative to sig1.
    Positive delay means sig2 received the signal later.
    """
    n = len(sig1) + len(sig2) - 1
    nfft = 2 ** int(np.ceil(np.log2(n)))

    # Upsample for sub-sample precision
    sig1_up = resample(sig1, len(sig1) * upsample)
    sig2_up = resample(sig2, len(sig2) * upsample)
    fs_up = fs * upsample

    nfft_up = 2 ** int(np.ceil(np.log2(len(sig1_up) + len(sig2_up) - 1)))

    S1 = np.fft.fft(sig1_up, nfft_up)
    S2 = np.fft.fft(sig2_up, nfft_up)

    # GCC-PHAT: normalize by magnitude
    XC = S1 * np.conj(S2)
    XC_phat = XC / (np.abs(XC) + 1e-10)
    xc = np.real(np.fft.ifft(XC_phat))
    xc = np.fft.fftshift(xc)

    center = len(xc) // 2

    # Limit search range based on max possible delay
    if max_delay_s is not None:
        max_lag = int(max_delay_s * fs_up) + 1
    else:
        max_lag = int((MIC_SPACING / SPEED_OF_SOUND) * fs_up * 2) + 1

    search_start = max(0, center - max_lag)
    search_end = min(len(xc), center + max_lag + 1)

    peak_idx = search_start + np.argmax(xc[search_start:search_end])
    delay_samples = peak_idx - center
    delay_seconds = delay_samples / fs_up

    return delay_seconds, xc, center


def estimate_doa(mic0_path, mic1_path, mic2_path, mic_spacing=MIC_SPACING):
    """
    Estimate direction of arrival using GCC-PHAT with 3 microphones.

    Mic positions (equilateral triangle):
      Mic 0: top        (facing 0°/North)
      Mic 1: bottom-left (facing 240°)
      Mic 2: bottom-right (facing 120°)

    Returns dict with direction info.
    """
    # Load audio
    fs0, sig0 = load_wav_mono(mic0_path)
    fs1, sig1 = load_wav_mono(mic1_path)
    fs2, sig2 = load_wav_mono(mic2_path)

    # Verify sample rates match
    if not (fs0 == fs1 == fs2):
        print(f"Warning: sample rates differ ({fs0}, {fs1}, {fs2}), using {fs0}")

    fs = fs0

    # Trim to same length
    min_len = min(len(sig0), len(sig1), len(sig2))
    sig0 = sig0[:min_len]
    sig1 = sig1[:min_len]
    sig2 = sig2[:min_len]

    # ── Mic positions (equilateral triangle) ──────────────────────────────
    # Same convention as MATLAB code
    r = mic_spacing / np.sqrt(3)
    mic_pos = np.array([
        [r * np.cos(np.radians(90)),  r * np.sin(np.radians(90))],   # Mic 0: top (0°)
        [r * np.cos(np.radians(210)), r * np.sin(np.radians(210))],  # Mic 1: bottom-left (240°)
        [r * np.cos(np.radians(330)), r * np.sin(np.radians(330))],  # Mic 2: bottom-right (120°)
    ])

    # ── Compute TDOA for each mic pair ────────────────────────────────────
    pairs = [(0, 1), (0, 2), (1, 2)]
    signals = [sig0, sig1, sig2]
    tdoa_pair = np.zeros(3)

    max_delay = mic_spacing / SPEED_OF_SOUND * 1.5  # max possible delay + margin

    print(f"Sample rate: {fs} Hz")
    print(f"Signal length: {min_len} samples ({min_len/fs:.2f} s)")
    print(f"Mic spacing: {mic_spacing} m")
    print(f"Max TDOA: {max_delay*1e3:.3f} ms")
    print()

    for p_idx, (m1, m2) in enumerate(pairs):
        delay, xc, center = gcc_phat(signals[m1], signals[m2], fs, max_delay_s=max_delay)
        tdoa_pair[p_idx] = delay
        print(f"  Mic{m1}-Mic{m2}: {delay*1e3:+.4f} ms")

    # ── SRP-PHAT angular scan ─────────────────────────────────────────────
    # Score each candidate angle by how well predicted TDOAs match measured
    srp = np.zeros(len(THETA_SCAN))

    for a_idx, theta in enumerate(THETA_SCAN):
        phi = np.radians(theta)
        u = np.array([np.cos(phi), np.sin(phi)])
        score = 0.0

        for p_idx, (m1, m2) in enumerate(pairs):
            d_vec = mic_pos[m1] - mic_pos[m2]
            tau_pred = np.dot(d_vec, u) / SPEED_OF_SOUND
            residual = tdoa_pair[p_idx] - tau_pred
            score -= residual ** 2

        srp[a_idx] = score

    # Normalize
    srp_norm = (srp - srp.min()) / (srp.max() - srp.min() + 1e-10)

    # ── Find peaks ────────────────────────────────────────────────────────
    best_idx = np.argmax(srp_norm)
    doa_coarse = THETA_SCAN[best_idx]

    # ── Fine refinement around best peak ──────────────────────────────────
    fine_range = np.arange(doa_coarse - 2, doa_coarse + 2, 0.01)
    srp_fine = np.zeros(len(fine_range))

    for a_idx, theta in enumerate(fine_range):
        phi = np.radians(theta)
        u = np.array([np.cos(phi), np.sin(phi)])
        score = 0.0

        for p_idx, (m1, m2) in enumerate(pairs):
            d_vec = mic_pos[m1] - mic_pos[m2]
            tau_pred = np.dot(d_vec, u) / SPEED_OF_SOUND
            score -= (tdoa_pair[p_idx] - tau_pred) ** 2

        srp_fine[a_idx] = score

    best_fine_idx = np.argmax(srp_fine)
    doa_refined = fine_range[best_fine_idx]

    # ── Auto-flip check ───────────────────────────────────────────────────
    # If most TDOAs have the same sign, the source is behind the array
    signs = np.sign(tdoa_pair)
    sign_sum = np.sum(signs)
    if sign_sum > 1:
        print(f"  Flipping DOA by 180° (sign_sum={sign_sum})")
        doa_refined = (doa_refined + 180) % 360

    # ── Uncertainty estimate ──────────────────────────────────────────────
    if 1 < best_fine_idx < len(srp_fine) - 1:
        curv = srp_fine[best_fine_idx - 1] - 2 * srp_fine[best_fine_idx] + srp_fine[best_fine_idx + 1]
        sigma_deg = np.sqrt(-0.5 / (curv + 1e-20)) * 0.01
    else:
        sigma_deg = float('nan')

    # ── RMS per channel (for amplitude-based backup) ──────────────────────
    rms_values = [
        float(np.sqrt(np.mean(sig0 ** 2))),
        float(np.sqrt(np.mean(sig1 ** 2))),
        float(np.sqrt(np.mean(sig2 ** 2))),
    ]

    # ── Cardinal direction ────────────────────────────────────────────────
    normalized = doa_refined % 360
    dirs = ["North", "North-East", "East", "South-East",
            "South", "South-West", "West", "North-West"]
    cardinal = dirs[int(round(normalized / 45)) % 8]

    # ── Results ───────────────────────────────────────────────────────────
    result = {
        "direction_degrees": round(float(doa_refined) % 360, 2),
        "direction": cardinal,
        "coarse_degrees": round(float(doa_coarse) % 360, 2),
        "uncertainty_degrees": round(float(sigma_deg), 2) if not np.isnan(sigma_deg) else None,
        "tdoa_ms": {
            "mic0_mic1": round(float(tdoa_pair[0]) * 1e3, 4),
            "mic0_mic2": round(float(tdoa_pair[1]) * 1e3, 4),
            "mic1_mic2": round(float(tdoa_pair[2]) * 1e3, 4),
        },
        "rms_values": [round(r, 6) for r in rms_values],
        "loudest_channel": int(np.argmax(rms_values)),
        "mic_spacing_m": mic_spacing,
    }

    print(f"\n{'='*40}")
    print(f"  DOA: {result['direction_degrees']}° ({cardinal})")
    print(f"  Uncertainty: ±{result['uncertainty_degrees']}°" if result['uncertainty_degrees'] else "  Uncertainty: N/A")
    print(f"  Loudest mic: CH{result['loudest_channel']}")
    print(f"{'='*40}")

    return result


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 4:
        print("Usage: python3 localization.py mic0.wav mic1.wav mic2.wav [spacing_m]")
        sys.exit(1)

    spacing = float(sys.argv[4]) if len(sys.argv) > 4 else MIC_SPACING
    result = estimate_doa(sys.argv[1], sys.argv[2], sys.argv[3], mic_spacing=spacing)

    import json
    print(json.dumps(result, indent=2))
