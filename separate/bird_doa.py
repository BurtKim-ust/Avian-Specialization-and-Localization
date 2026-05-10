"""
Bird Direction-of-Arrival (DOA) Estimation & Source Separation
==============================================================
Python conversion of the original MATLAB script.

Dependencies:
    pip install numpy scipy soundfile pandas

Usage:
    from bird_doa import loc_save_clips
    loc_save_clips("array_recording.wav", "birdnet_results.csv", "output_table.csv")
"""

import os
import numpy as np
import pandas as pd
import soundfile as sf
from scipy.signal import find_peaks, peak_widths, lfilter, butter, sosfilt
import re

# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def loc_save_clips(array_file: str, birdnet_csv: str, table_file: str) -> None:
    """
    Read a multi-channel WAV, parse BirdNET detections, estimate the
    direction-of-arrival (DOA) for each detection, and write a summary CSV.

    Parameters
    ----------
    array_file  : path to the 3-channel microphone array WAV
    birdnet_csv : path to the BirdNET output CSV
    table_file  : path for the output summary CSV
    """

    signal0, fs = sf.read('./new_recs/filt0.wav')
    signal1, fs = sf.read('./new_recs/filt1.wav')
    signal2, fs = sf.read('./new_recs/filt2.wav')

    # Time between sequential SPI reads (measure or calculate)
    #spi_bytes    = 3
    spi_clock_hz = 3_600_000
    #inter_ch_delay_samples = (spi_bytes * 8 / spi_clock_hz) * fs  # ~0.133 at 20 kHz
    inter_ch_delay_samples = (1/3)  # ~0.133 at 20 kHz

    signal2 = fractional_delay(signal2, inter_ch_delay_samples * 0)
    signal1 = fractional_delay(signal1, inter_ch_delay_samples * 1)
    signal0 = fractional_delay(signal0, inter_ch_delay_samples * 2)

    raw_sigs = np.column_stack([signal0, signal1, signal2])  # shape: (n_samples, 3)

    #raw_sigs, fs = sf.read(array_file, always_2d=True)

    
    # In gccphat_doa_and_separate, before the frame loop:
    x = bandpass(raw_sigs, 500, 8000, fs)   # stay below spatial Nyquist

    
    t_start, t_end, species, confidence, src_mic = find_bird(birdnet_csv, conf_thresh=0.2)

    final_doa = np.zeros((len(species), 2))
    for i in range(len(species)):
        clip_start = max(0, int(t_start[i] * fs))
        clip_end   = min(int(t_end[i] * fs), len(raw_sigs) - 1)
        clip       = x[clip_start:clip_end, :]
        final_doa[i, :] = gccphat_doa_and_separate(clip, fs, i + 1, src_mic[i])

    T = pd.DataFrame({
        "species":       species,
        "best_doa":      final_doa[:, 0],
        "secondary_doa": final_doa[:, 1],
        "confidence":    confidence,
        "source_mic":    src_mic,
    })
    T.to_csv(table_file, index=False)
    print(f"\nSummary table written to: {table_file}")


from scipy.signal import butter, sosfilt

def bandpass(sig, lo, hi, fs):
    sos = butter(6, [lo, hi], btype='band', fs=fs, output='sos')
    return sosfilt(sos, sig, axis=0)


def fractional_delay(x: np.ndarray, d: float, n: int = 64) -> np.ndarray:
    """
    Apply a fractional delay of d samples to signal x using
    sinc interpolation with a Hann window.
    
    Parameters
    ----------
    x : 1D float array
    d : delay in samples (can be fractional)
    n : filter length (must be even)
    
    Returns
    -------
    y : delayed signal, same length as x
    """
    ns     = np.arange(-n // 2, n // 2 + 1)   # symmetric tap indices
    h      = np.sinc(ns - d) * np.hanning(n + 1)
    h     /= h.sum()                            # normalise gain

    y      = lfilter(h, 1.0, x)
    # Compensate for the filter's group delay (n//2 samples)
    y      = np.concatenate([y[n // 2 + 1:], np.zeros(n // 2 + 1)])
    return y


    
# ---------------------------------------------------------------------------
# GCC-PHAT DOA estimation + delay-and-sum source separation
# ---------------------------------------------------------------------------

def gccphat_doa_and_separate(x: np.ndarray, fs: int,
                              index: int, best_mic: int = 0) -> np.ndarray:
    """
    Estimate up to `num_src` directions of arrival using SRP-PHAT.

    Parameters
    ----------
    x        : (N, 3) float64 audio array (3 channels)
    fs       : sample rate (Hz)
    index    : detection index (used in log output)
    best_mic : 0-based index of the mic that had the strongest signal

    Returns
    -------
    doa_angles : length-`num_src` array of azimuth estimates (degrees),
                 NaN-padded if fewer sources are found.
    """
    # ------------------------------------------------------------------ #
    # Parameters
    # ------------------------------------------------------------------ #
    side_len    = 0.02    # equilateral triangle side length (m)
    c           = 343.0   # speed of sound (m/s)
    frame_len   = 4096    # analysis frame length (samples)
    hop_size    = 2048    # frame hop — 50 % overlap
    az_res      = 0.5     # DOA scan resolution (degrees)
    num_src     = 2       # max sources to find
    peak_thresh = 0.35    # min normalised SRP peak height
    # ------------------------------------------------------------------ #

    # ------------------------------------------------------------------ #
    # 1. Mic positions — equilateral triangle, centred at origin
    # ------------------------------------------------------------------ #
    r = side_len / np.sqrt(3)
    mic_pos = r * np.array([
        [np.cos(np.radians(90)),  np.sin(np.radians(90))],    # Mic 0 — top
        [np.cos(np.radians(330)), np.sin(np.radians(330))],   # Mic 1 — bottom-right
        [np.cos(np.radians(210)), np.sin(np.radians(210))],   # Mic 2 — bottom-left
    ])

    # ------------------------------------------------------------------ #
    # 2. Validate input
    # ------------------------------------------------------------------ #
    if x.shape[1] < 3:
        raise ValueError("Need at least 3 channels.")
    x = x[:, :3].astype(np.float64)
    num_samples = x.shape[0]

    if num_samples < frame_len:
        print(f"  [clip {index}] Too short for analysis ({num_samples} samples), skipping.")
        return np.full(num_src, np.nan)

    # ------------------------------------------------------------------ #
    # 3. Mic pairs
    # ------------------------------------------------------------------ #
    pairs     = np.array([[0, 1], [0, 2], [1, 2]])
    num_pairs = len(pairs)

    # ------------------------------------------------------------------ #
    # 4. Steering delays for full azimuth scan
    # ------------------------------------------------------------------ #
    az_scan    = np.arange(0, 360, az_res)
    num_angles = len(az_scan)
    cos_az     = np.cos(np.radians(az_scan))
    sin_az     = np.sin(np.radians(az_scan))

    steer_delay = np.zeros((num_pairs, num_angles))
    for p, (m1, m2) in enumerate(pairs):
        d_vec = mic_pos[m1] - mic_pos[m2]
        steer_delay[p] = -(d_vec[0] * cos_az + d_vec[1] * sin_az) / c

    NFFT = 2 * frame_len

    # Precompute GCC lookup indices — shape (num_pairs, num_angles)
    idx_gcc = np.mod(np.round(steer_delay * fs).astype(int), NFFT)

    # ------------------------------------------------------------------ #
    # 5. SRP-PHAT accumulation
    #
    # FIX 1: use a periodic Hann window (matches MATLAB's hann(N,'periodic')).
    #         np.hanning(N) is symmetric with zeros at both ends — that
    #         mismatch introduced a spectral-leakage bias symmetric about
    #         the array's vertical axis, pinning peaks to 60° and 120°.
    #
    # FIX 2: window is now applied consistently here AND in the separation
    #         pass (it was missing from the accumulation pass before).
    #
    # FIX 3: SRP lookup is fully vectorised — no inner Python loop over
    #         angles, which also removes the per-frame idx_gcc recompute.
    # ------------------------------------------------------------------ #
    win        = np.hanning(frame_len + 1)[:-1]   # periodic Hann
    num_frames = (num_samples - frame_len) // hop_size + 1
    srp_accum  = np.zeros(num_angles)

    for f in range(num_frames):
        if f % 20 == 0:
            print(".", end="", flush=True)
        start = f * hop_size
        frame = x[start: start + frame_len, :]        # (frame_len, 3)

        gcc = np.zeros((NFFT, num_pairs))
        for p, (m1, m2) in enumerate(pairs):
            X1 = np.fft.fft(frame[:, m1] * win, n=NFFT)
            X2 = np.fft.fft(frame[:, m2] * win, n=NFFT)
            G  = X1 * np.conj(X2)
            gcc[:, p] = np.real(np.fft.ifft(G / (np.abs(G) + 1e-10)))

        # gcc[idx_gcc, pair_axis] → (num_pairs, num_angles), sum over pairs
        srp_accum += gcc[idx_gcc, np.arange(num_pairs)[:, None]].sum(axis=0)

    # ------------------------------------------------------------------ #
    # 6. Detect DOA peaks
    # ------------------------------------------------------------------ #
    denom    = srp_accum.max() - srp_accum.min() + 1e-10
    srp_norm = (srp_accum - srp_accum.min()) / denom

    min_dist = max(1, round(15 / az_res))
    locs, props = find_peaks(srp_norm,
                             height=peak_thresh,
                             distance=min_dist)

    if len(locs) > 0:
        order      = np.argsort(props["peak_heights"])[::-1]
        locs       = locs[order[:num_src]]
        widths, _, _, _ = peak_widths(srp_norm, locs)
        #avg_locs   = np.floor(widths / 2).astype(int)
        #new_locs   = np.floor(avg_locs / 2 * (num_angles / 360)).astype(int) + locs
        #new_locs   = np.clip(new_locs, 0, num_angles - 1)  # guard against out-of-bounds
        #doa_angles = az_scan[new_locs]
        doa_angles = az_scan[locs]
    else:
        doa_angles = np.array([])

    num_found = len(doa_angles)

    # ------------------------------------------------------------------ #
    # 7. Order peaks so the one closest to best_mic faces first
    # ------------------------------------------------------------------ #
    mic_facing = np.array([90.0, 330.0, 210.0])   # outward azimuth per mic

    if num_found >= 2:
        ang_to_mic = np.abs(doa_angles - mic_facing[best_mic])
        ang_to_mic = np.minimum(ang_to_mic, 360 - ang_to_mic)
        if ang_to_mic[0] > ang_to_mic[1]:
            doa_angles = doa_angles[::-1]

    # Pad to fixed length
    result = np.full(num_src, np.nan)
    result[:num_found] = doa_angles
    return result


# ---------------------------------------------------------------------------
# BirdNET CSV parser
# ---------------------------------------------------------------------------

def find_bird(birdnet_csv: str, conf_thresh: float = 0.2):
    """
    Parse a BirdNET output CSV and return detections above `conf_thresh`.

    Returns
    -------
    t_start, t_end : float arrays of segment start/end times (seconds)
    species        : string array of common names
    confidence     : float array of confidence scores
    src_mic        : int array of source mic indices
    """
    df = pd.read_csv(birdnet_csv)
    df.columns = [c.lower().replace(" ", "_") for c in df.columns]

    def _col(keywords):
        for kw in keywords:
            matches = [c for c in df.columns if kw in c]
            if matches:
                return matches[0]
        raise KeyError(f"No column matching any of {keywords}")

    start_col = _col(["start"])
    end_col   = _col(["end"])
    conf_col  = _col(["conf"])
    name_col  = _col(["common", "species"])
    src_col   = _col(["source_file_index", "source"])

    t_start    = df[start_col].to_numpy(dtype=float)
    t_end      = df[end_col].to_numpy(dtype=float)
    confidence = df[conf_col].to_numpy(dtype=float)
    species    = df[name_col].astype(str).to_numpy()
    src_mic    = df[src_col].to_numpy(dtype=int)

    keep = confidence >= conf_thresh
    return t_start[keep], t_end[keep], species[keep], confidence[keep], src_mic[keep]


# ---------------------------------------------------------------------------
# CLI convenience
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Bird DOA estimation")
    parser.add_argument("array_file",  help="3-channel microphone array WAV")
    parser.add_argument("birdnet_csv", help="BirdNET output CSV")
    parser.add_argument("table_file",  help="Output summary CSV path")
    args = parser.parse_args()

    loc_save_clips(args.array_file, args.birdnet_csv, args.table_file)
