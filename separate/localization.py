#!/usr/bin/env python3
"""
GCC-PHAT Direction of Arrival estimation using 3 microphones.
Detects the bird chirp onset first, then runs TDOA on that segment.

Mic arrangement (equilateral triangle):
  - Mic 0: facing 0° (North)
  - Mic 1: facing 240° (South-West)
  - Mic 2: facing 120° (South-East)

The direction is determined by which mic receives the signal FIRST.
"""

import numpy as np
from scipy.io import wavfile
from scipy.signal import resample, butter, sosfilt

# ── Configuration ──────────────────────────────────────────────────────────────
MIC_SPACING = 0.10          # triangle side length in metres
SPEED_OF_SOUND = 343.0      # m/s
UPSAMPLE_FACTOR = 8         # sub-sample TDOA precision
THETA_SCAN = np.arange(0, 360, 0.5)

# Onset detection parameters
ONSET_FRAME_MS = 20         # frame size for energy calculation
ONSET_HOP_MS = 5            # hop between frames
ONSET_THRESHOLD = 3.0       # energy must be this many times above noise floor
CHIRP_WINDOW_S = 0.5        # seconds of audio around chirp to use for TDOA

# Bandpass filter for bird frequencies
BIRD_FREQ_LOW = 1000        # Hz
BIRD_FREQ_HIGH = 8000       # Hz


def load_wav_mono(path):
    """Load WAV file as mono float64 array."""
    sr, data = wavfile.read(path)
    if data.ndim > 1:
        data = data.mean(axis=1)
    return sr, data.astype(np.float64)


def bandpass_filter(signal, fs, low=BIRD_FREQ_LOW, high=BIRD_FREQ_HIGH, order=4):
    """Apply bandpass filter to isolate bird call frequencies."""
    nyq = fs / 2
    low_n = max(low / nyq, 0.001)
    high_n = min(high / nyq, 0.999)
    sos = butter(order, [low_n, high_n], btype='band', output='sos')
    return sosfilt(sos, signal)


def find_chirp_onsets(signals, fs):
    """
    Find the strongest chirp onset across all mic signals.
    Returns the sample index of the chirp start.
    
    Uses energy-based onset detection:
    1. Compute short-time energy in frames
    2. Find frames where energy jumps above noise floor
    3. Return the earliest onset of the strongest chirp
    """
    frame_len = int(ONSET_FRAME_MS * fs / 1000)
    hop_len = int(ONSET_HOP_MS * fs / 1000)

    # Sum energy across all mics for robust detection
    combined = np.zeros(len(signals[0]))
    for sig in signals:
        combined += sig ** 2

    # Compute frame energy
    n_frames = (len(combined) - frame_len) // hop_len + 1
    energy = np.zeros(n_frames)
    for i in range(n_frames):
        start = i * hop_len
        energy[i] = np.mean(combined[start:start + frame_len])

    if len(energy) == 0:
        return 0

    # Estimate noise floor from quietest 20% of frames
    sorted_energy = np.sort(energy)
    noise_floor = np.mean(sorted_energy[:max(1, len(sorted_energy) // 5)])

    if noise_floor < 1e-20:
        noise_floor = 1e-10

    # Find onset: first frame where energy exceeds threshold * noise_floor
    threshold = noise_floor * ONSET_THRESHOLD

    # Also compute energy derivative (sudden increases = onsets)
    energy_diff = np.diff(energy, prepend=energy[0])

    # Find all candidate onsets
    onset_frames = []
    for i in range(1, len(energy)):
        if energy[i] > threshold and energy_diff[i] > 0:
            onset_frames.append((i, energy[i]))

    if not onset_frames:
        # Fallback: use the frame with maximum energy
        max_frame = np.argmax(energy)
        onset_sample = max(0, max_frame * hop_len - int(CHIRP_WINDOW_S * fs / 4))
        print(f"  No clear onset found, using max energy at frame {max_frame}")
        return onset_sample

    # Use the onset with highest energy (strongest chirp)
    onset_frames.sort(key=lambda x: x[1], reverse=True)
    best_frame = onset_frames[0][0]

    # Convert to sample index, back up slightly to catch the very start
    onset_sample = max(0, best_frame * hop_len - int(0.02 * fs))

    print(f"  Found {len(onset_frames)} chirp onsets")
    print(f"  Strongest at frame {best_frame} (sample {onset_sample}, t={onset_sample/fs:.3f}s)")
    print(f"  Energy: {onset_frames[0][1]:.2f} (noise floor: {noise_floor:.2f}, ratio: {onset_frames[0][1]/noise_floor:.1f}x)")

    return onset_sample


def extract_chirp_window(signals, onset_sample, fs, window_s=CHIRP_WINDOW_S):
    """Extract a window around the chirp onset from all signals."""
    window_len = int(window_s * fs)
    end_sample = min(onset_sample + window_len, len(signals[0]))
    start_sample = max(0, onset_sample)

    segments = []
    for sig in signals:
        seg = sig[start_sample:end_sample]
        # Apply Hann window to reduce edge effects
        if len(seg) > 0:
            win = np.hanning(len(seg))
            seg = seg * win
        segments.append(seg)

    print(f"  Chirp window: {start_sample}-{end_sample} ({(end_sample-start_sample)/fs*1000:.0f} ms)")
    return segments


def gcc_phat(sig1, sig2, fs, upsample=UPSAMPLE_FACTOR, max_delay_s=None):
    """
    Compute GCC-PHAT cross-correlation between two signals.
    Returns the time delay: positive = sig2 arrives LATER than sig1.
    """
    sig1_up = resample(sig1, len(sig1) * upsample)
    sig2_up = resample(sig2, len(sig2) * upsample)
    fs_up = fs * upsample

    nfft_up = 2 ** int(np.ceil(np.log2(len(sig1_up) + len(sig2_up) - 1)))

    S1 = np.fft.fft(sig1_up, nfft_up)
    S2 = np.fft.fft(sig2_up, nfft_up)

    XC = S1 * np.conj(S2)
    XC_phat = XC / (np.abs(XC) + 1e-10)
    xc = np.real(np.fft.ifft(XC_phat))
    xc = np.fft.fftshift(xc)

    center = len(xc) // 2

    if max_delay_s is not None:
        max_lag = int(max_delay_s * fs_up) + 1
    else:
        max_lag = int((MIC_SPACING / SPEED_OF_SOUND) * fs_up * 2) + 1

    search_start = max(0, center - max_lag)
    search_end = min(len(xc), center + max_lag + 1)

    peak_idx = search_start + np.argmax(xc[search_start:search_end])
    peak_value = xc[peak_idx]
    delay_samples = peak_idx - center
    delay_seconds = delay_samples / fs_up

    return delay_seconds, peak_value


def measure_rms(wav_path):
    """Measure RMS of a WAV file."""
    sr, data = load_wav_mono(wav_path)
    return float(np.sqrt(np.mean(data ** 2)))


def compute_calibration(mic0_path, mic1_path, mic2_path):
    """Compute calibration factors from equidistant recording."""
    rms0 = measure_rms(mic0_path)
    rms1 = measure_rms(mic1_path)
    rms2 = measure_rms(mic2_path)

    rms_values = [rms0, rms1, rms2]
    max_rms = max(rms_values)

    if max_rms < 1e-10:
        return {
            "gains": [1.0, 1.0, 1.0],
            "raw_rms": rms_values,
            "error": "Signal too weak for calibration"
        }

    gains = [max_rms / (r + 1e-10) for r in rms_values]

    return {
        "gains": [round(g, 4) for g in gains],
        "raw_rms": [round(r, 6) for r in rms_values],
        "reference_rms": round(max_rms, 6),
    }


def estimate_doa(mic0_path, mic1_path, mic2_path, mic_spacing=MIC_SPACING, cal_gains=None):
    """
    Estimate direction of arrival using GCC-PHAT.
    
    Process:
    1. Load and bandpass filter all 3 mic signals (1-8kHz bird range)
    2. Detect the chirp onset (energy-based)
    3. Extract a short window around the chirp
    4. Run GCC-PHAT on the chirp window for each mic pair
    5. Determine which mic received the signal first
    6. SRP-PHAT scan to find precise DOA angle
    """
    # Load audio
    fs0, sig0 = load_wav_mono(mic0_path)
    fs1, sig1 = load_wav_mono(mic1_path)
    fs2, sig2 = load_wav_mono(mic2_path)
    fs = fs0

    # Trim to same length
    min_len = min(len(sig0), len(sig1), len(sig2))
    sig0 = sig0[:min_len]
    sig1 = sig1[:min_len]
    sig2 = sig2[:min_len]

    # Apply calibration gains
    if cal_gains and len(cal_gains) == 3:
        sig0 = sig0 * cal_gains[0]
        sig1 = sig1 * cal_gains[1]
        sig2 = sig2 * cal_gains[2]
        print(f"  Calibration applied: gains={cal_gains}")

    # Bandpass filter to bird frequency range
    print(f"  Bandpass filter: {BIRD_FREQ_LOW}-{BIRD_FREQ_HIGH} Hz")
    sig0_f = bandpass_filter(sig0, fs)
    sig1_f = bandpass_filter(sig1, fs)
    sig2_f = bandpass_filter(sig2, fs)

    signals = [sig0_f, sig1_f, sig2_f]

    print(f"  Sample rate: {fs} Hz, Length: {min_len/fs:.2f} s")

    # ── Step 1: Find chirp onset ──────────────────────────────────────────
    print("\n  --- Chirp Detection ---")
    onset_sample = find_chirp_onsets(signals, fs)

    # ── Step 2: Extract chirp window ──────────────────────────────────────
    chirp_segments = extract_chirp_window(signals, onset_sample, fs)

    # Check if segments have enough energy
    seg_rms = [np.sqrt(np.mean(s**2)) for s in chirp_segments]
    print(f"  Chirp segment RMS: CH0={seg_rms[0]:.4f} CH1={seg_rms[1]:.4f} CH2={seg_rms[2]:.4f}")

    if max(seg_rms) < 1e-8:
        print("  WARNING: Chirp segment has no energy, falling back to full signal")
        chirp_segments = signals

    # ── Step 3: GCC-PHAT on chirp segments ────────────────────────────────
    print("\n  --- TDOA (on chirp segment) ---")

    mic_pos = _get_mic_positions(mic_spacing)
    pairs = [(0, 1), (0, 2), (1, 2)]
    tdoa_pair = np.zeros(3)
    gcc_peaks = np.zeros(3)

    max_delay = mic_spacing / SPEED_OF_SOUND * 1.5

    for p_idx, (m1, m2) in enumerate(pairs):
        delay, peak_val = gcc_phat(chirp_segments[m1], chirp_segments[m2], fs, max_delay_s=max_delay)
        tdoa_pair[p_idx] = delay
        gcc_peaks[p_idx] = peak_val
        print(f"  Mic{m1}-Mic{m2}: {delay*1e3:+.4f} ms (peak={peak_val:.4f})")

    # ── Step 4: Determine which mic received signal first ─────────────────
    # Compute absolute arrival time at each mic relative to mic 0
    # tdoa_pair[0] = mic0 - mic1: positive means mic1 received later
    # tdoa_pair[1] = mic0 - mic2: positive means mic2 received later
    arrival_delay = np.array([0.0, tdoa_pair[0], tdoa_pair[1]])
    first_mic = np.argmin(arrival_delay)  # mic with earliest arrival (most negative = first)

    mic_labels = ["Mic0 (0°/North)", "Mic1 (240°/SW)", "Mic2 (120°/SE)"]
    print(f"\n  Arrival delays vs Mic0: {[f'{d*1e3:+.4f}ms' for d in arrival_delay]}")
    print(f"  First arrival: {mic_labels[first_mic]}")

    # ── Step 5: SRP-PHAT angular scan ─────────────────────────────────────
    print("\n  --- SRP-PHAT Scan ---")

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

    srp_norm = (srp - srp.min()) / (srp.max() - srp.min() + 1e-10)

    best_idx = np.argmax(srp_norm)
    doa_coarse = THETA_SCAN[best_idx]

    # ── Step 6: Fine refinement ───────────────────────────────────────────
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
    signs = np.sign(tdoa_pair)
    sign_sum = np.sum(signs)
    if sign_sum > 1:
        print(f"  Flipping DOA by 180° (sign_sum={sign_sum})")
        doa_refined = (doa_refined + 180) % 360

    # ── Uncertainty ───────────────────────────────────────────────────────
    if 1 < best_fine_idx < len(srp_fine) - 1:
        curv = srp_fine[best_fine_idx - 1] - 2 * srp_fine[best_fine_idx] + srp_fine[best_fine_idx + 1]
        sigma_deg = np.sqrt(-0.5 / (curv + 1e-20)) * 0.01
    else:
        sigma_deg = float('nan')

    # ── GCC confidence (average of peak values) ───────────────────────────
    gcc_confidence = float(np.mean(gcc_peaks))

    # ── RMS per channel ──────────────────────────────────────────────────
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

    result = {
        "direction_degrees": round(float(doa_refined) % 360, 2),
        "direction": cardinal,
        "coarse_degrees": round(float(doa_coarse) % 360, 2),
        "uncertainty_degrees": round(float(sigma_deg), 2) if not np.isnan(sigma_deg) else None,
        "first_arrival_mic": int(first_mic),
        "first_arrival_mic_label": mic_labels[first_mic],
        "gcc_confidence": round(gcc_confidence, 4),
        "tdoa_ms": {
            "mic0_mic1": round(float(tdoa_pair[0]) * 1e3, 4),
            "mic0_mic2": round(float(tdoa_pair[1]) * 1e3, 4),
            "mic1_mic2": round(float(tdoa_pair[2]) * 1e3, 4),
        },
        "arrival_delays_ms": {
            "mic0": round(float(arrival_delay[0]) * 1e3, 4),
            "mic1": round(float(arrival_delay[1]) * 1e3, 4),
            "mic2": round(float(arrival_delay[2]) * 1e3, 4),
        },
        "chirp_onset_s": round(onset_sample / fs, 3),
        "rms_values": [round(r, 6) for r in rms_values],
        "loudest_channel": int(np.argmax(rms_values)),
        "mic_spacing_m": mic_spacing,
        "calibrated": cal_gains is not None,
    }

    print(f"\n{'='*50}")
    print(f"  DOA: {result['direction_degrees']}° ({cardinal})")
    print(f"  First arrival: {mic_labels[first_mic]}")
    print(f"  GCC confidence: {gcc_confidence:.4f}")
    print(f"  Chirp detected at: {result['chirp_onset_s']}s")
    if result['uncertainty_degrees']:
        print(f"  Uncertainty: ±{result['uncertainty_degrees']}°")
    print(f"{'='*50}")

    return result


def _get_mic_positions(mic_spacing):
    """Get mic positions for equilateral triangle."""
    r = mic_spacing / np.sqrt(3)
    return np.array([
        [r * np.cos(np.radians(90)),  r * np.sin(np.radians(90))],   # Mic 0
        [r * np.cos(np.radians(210)), r * np.sin(np.radians(210))],  # Mic 1
        [r * np.cos(np.radians(330)), r * np.sin(np.radians(330))],  # Mic 2
    ])


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 4:
        print("Usage: python3 localization.py mic0.wav mic1.wav mic2.wav [spacing_m]")
        sys.exit(1)
    spacing = float(sys.argv[4]) if len(sys.argv) > 4 else MIC_SPACING
    result = estimate_doa(sys.argv[1], sys.argv[2], sys.argv[3], mic_spacing=spacing)
    import json
    print(json.dumps(result, indent=2))
