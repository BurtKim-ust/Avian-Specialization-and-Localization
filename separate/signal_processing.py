#!/usr/bin/env python3
"""
Bird audio signal processing pipeline.
Cleans up noisy MCP3008 recordings for better BirdNET detection.

Pipeline:
  1. Bandpass filter (1000-8000 Hz) - isolate bird call frequencies
  2. Spectral noise subtraction (Wiener filter) - remove background noise
  3. Noise gate - silence quiet portions
  4. Normalize - bring signal to usable level

Usage:
  from signal_processing import clean_audio, process_recording
  
  # Process a single file
  clean_audio("noisy.wav", "clean.wav")
  
  # Process entire 3-channel recording
  process_recording("mics.wav", output_dir="cleaned/")
"""

import numpy as np
from scipy import signal as sig
from scipy.io import wavfile
import os


# ── Configuration ──────────────────────────────────────────────────────────────
BIRD_FREQ_LOW = 1000        # Hz - lower bound of bird calls
BIRD_FREQ_HIGH = 8000       # Hz - upper bound of most bird calls
HIGHPASS_FREQ = 950          # Hz - initial high-pass to remove rumble
FILTER_ORDER = 4             # Butterworth filter order

# Spectral subtraction parameters
FRAME_SIZE = 1024            # FFT frame size
HOP_SIZE = 256               # frame hop (75% overlap)
NOISE_ESTIMATE_SEC = 0.5     # seconds of quietest audio to use for noise estimation
SUBTRACTION_FACTOR = 2.0     # how aggressively to subtract noise (1.0=gentle, 3.0=aggressive)
SPECTRAL_FLOOR = 0.01        # minimum gain (prevents musical noise artifacts)

# Noise gate
NOISE_GATE_THRESHOLD_DB = -40  # dB below peak to gate
NOISE_GATE_ATTACK_MS = 5      # ms fade in
NOISE_GATE_RELEASE_MS = 50    # ms fade out

# Normalization
TARGET_PEAK = 0.8            # target peak amplitude after normalization


def bandpass_filter(audio, sr, low=BIRD_FREQ_LOW, high=BIRD_FREQ_HIGH, order=FILTER_ORDER):
    """Apply bandpass Butterworth filter."""
    nyq = sr / 2.0
    low_n = max(low / nyq, 0.001)
    high_n = min(high / nyq, 0.999)
    sos = sig.butter(order, [low_n, high_n], btype='band', output='sos')
    return sig.sosfiltfilt(sos, audio)


def highpass_filter(audio, sr, freq=HIGHPASS_FREQ, order=FILTER_ORDER):
    """Apply high-pass Butterworth filter."""
    nyq = sr / 2.0
    norm_freq = freq / nyq
    if not (0.0 < norm_freq < 1.0):
        return audio
    sos = sig.butter(order, norm_freq, btype='high', output='sos')
    return sig.sosfiltfilt(sos, audio)


def estimate_noise_spectrum(audio, sr, frame_size=FRAME_SIZE, hop_size=HOP_SIZE,
                             noise_sec=NOISE_ESTIMATE_SEC):
    """
    Estimate noise power spectrum from the quietest portions of the signal.
    """
    window = np.hanning(frame_size + 1)[:-1]  # periodic Hann
    n_frames = (len(audio) - frame_size) // hop_size + 1

    if n_frames < 2:
        return np.zeros(frame_size // 2 + 1)

    # Compute energy per frame
    frame_energy = np.zeros(n_frames)
    for i in range(n_frames):
        start = i * hop_size
        frame = audio[start:start + frame_size]
        frame_energy[i] = np.mean(frame ** 2)

    # Use quietest 20% of frames (or at least noise_sec worth)
    min_noise_frames = max(2, int(noise_sec * sr / hop_size))
    n_noise_frames = max(min_noise_frames, n_frames // 5)
    noise_frame_indices = np.argsort(frame_energy)[:n_noise_frames]

    # Average noise power spectrum
    noise_psd = np.zeros(frame_size // 2 + 1)
    for idx in noise_frame_indices:
        start = idx * hop_size
        frame = audio[start:start + frame_size] * window
        spectrum = np.fft.rfft(frame)
        noise_psd += np.abs(spectrum) ** 2

    noise_psd /= len(noise_frame_indices)
    return noise_psd


def spectral_subtract(audio, sr, frame_size=FRAME_SIZE, hop_size=HOP_SIZE,
                       sub_factor=SUBTRACTION_FACTOR, floor=SPECTRAL_FLOOR):
    """
    Wiener-style spectral noise subtraction.
    Estimates noise from quiet portions, then subtracts it from the signal.
    """
    if len(audio) < frame_size * 2:
        return audio

    window = np.hanning(frame_size + 1)[:-1]
    noise_psd = estimate_noise_spectrum(audio, sr, frame_size, hop_size)

    # STFT
    n_frames = (len(audio) - frame_size) // hop_size + 1
    output = np.zeros(len(audio))
    window_sum = np.zeros(len(audio))

    for i in range(n_frames):
        start = i * hop_size
        frame = audio[start:start + frame_size] * window
        spectrum = np.fft.rfft(frame)

        # Wiener gain
        sig_psd = np.abs(spectrum) ** 2
        clean_psd = np.maximum(sig_psd - sub_factor * noise_psd, 0)
        gain = clean_psd / (clean_psd + noise_psd + 1e-10)

        # Apply spectral floor to prevent musical noise
        gain = np.maximum(gain, floor)

        # Apply gain and reconstruct
        clean_spectrum = spectrum * gain
        clean_frame = np.fft.irfft(clean_spectrum, n=frame_size)

        output[start:start + frame_size] += clean_frame * window
        window_sum[start:start + frame_size] += window ** 2

    # Normalize by window overlap
    window_sum = np.maximum(window_sum, 1e-10)
    output /= window_sum

    return output


def noise_gate(audio, sr, threshold_db=NOISE_GATE_THRESHOLD_DB,
               attack_ms=NOISE_GATE_ATTACK_MS, release_ms=NOISE_GATE_RELEASE_MS):
    """
    Apply a noise gate that silences audio below a threshold.
    Uses smooth attack/release to avoid clicks.
    """
    peak = np.max(np.abs(audio))
    if peak < 1e-10:
        return audio

    threshold_linear = peak * (10 ** (threshold_db / 20))

    # Compute envelope using RMS in short frames
    env_frame = int(0.01 * sr)  # 10ms frames
    envelope = np.zeros(len(audio))
    for i in range(0, len(audio) - env_frame, env_frame // 2):
        rms = np.sqrt(np.mean(audio[i:i + env_frame] ** 2))
        envelope[i:i + env_frame] = np.maximum(envelope[i:i + env_frame], rms)

    # Create gate mask
    gate = (envelope > threshold_linear).astype(np.float64)

    # Smooth with attack/release
    attack_samples = max(1, int(attack_ms * sr / 1000))
    release_samples = max(1, int(release_ms * sr / 1000))

    smoothed = np.zeros_like(gate)
    smoothed[0] = gate[0]

    for i in range(1, len(gate)):
        if gate[i] > smoothed[i - 1]:
            # Attack (opening)
            alpha = 1.0 / attack_samples
            smoothed[i] = smoothed[i - 1] + alpha * (gate[i] - smoothed[i - 1])
        else:
            # Release (closing)
            alpha = 1.0 / release_samples
            smoothed[i] = smoothed[i - 1] + alpha * (gate[i] - smoothed[i - 1])

    return audio * smoothed


def normalize(audio, target_peak=TARGET_PEAK):
    """Normalize audio to target peak amplitude."""
    peak = np.max(np.abs(audio))
    if peak < 1e-10:
        return audio
    return audio * (target_peak / peak)


def clean_audio(input_path, output_path, sr_override=None):
    """
    Full signal processing pipeline for a single mono WAV file.
    
    Steps:
      1. High-pass filter at 950 Hz
      2. Bandpass filter 1000-8000 Hz
      3. Spectral noise subtraction
      4. Noise gate
      5. Normalize
    """
    sr, data = wavfile.read(input_path)
    if sr_override:
        sr = sr_override

    # Convert to float64
    if data.dtype == np.int16:
        audio = data.astype(np.float64) / 32768.0
    elif data.dtype == np.int32:
        audio = data.astype(np.float64) / 2147483648.0
    else:
        audio = data.astype(np.float64)

    # Handle stereo
    if audio.ndim > 1:
        audio = audio.mean(axis=1)

    original_rms = np.sqrt(np.mean(audio ** 2))

    # Step 1: High-pass filter
    audio = highpass_filter(audio, sr)

    # Step 2: Bandpass filter
    audio = bandpass_filter(audio, sr)

    # Step 3: Spectral noise subtraction
    audio = spectral_subtract(audio, sr)

    # Step 4: Noise gate
    audio = noise_gate(audio, sr)

    # Step 5: Normalize
    audio = normalize(audio)

    cleaned_rms = np.sqrt(np.mean(audio ** 2))
    print(f"  Cleaned {os.path.basename(input_path)}: "
          f"RMS {original_rms:.6f} -> {cleaned_rms:.6f}")

    # Save as 16-bit WAV
    audio_int = np.clip(audio * 32767, -32768, 32767).astype(np.int16)
    wavfile.write(output_path, sr, audio_int)

    return output_path


def process_recording(multichannel_wav, output_dir):
    """
    Process a multi-channel recording:
      1. Split into mono channels
      2. Clean each channel
      3. Return paths to cleaned files
    """
    os.makedirs(output_dir, exist_ok=True)

    sr, data = wavfile.read(multichannel_wav)

    if data.ndim == 1:
        channels = [data]
    else:
        channels = [data[:, ch] for ch in range(data.shape[1])]

    # Save and clean each channel
    cleaned_paths = []
    for ch_idx, ch_data in enumerate(channels):
        # Save raw mono
        raw_path = os.path.join(output_dir, f"mic{ch_idx}_raw.wav")
        wavfile.write(raw_path, sr, ch_data)

        # Clean
        clean_path = os.path.join(output_dir, f"mic{ch_idx}.wav")
        clean_audio(raw_path, clean_path)
        cleaned_paths.append(clean_path)

    # Also save a cleaned multi-channel version for DOA
    cleaned_multi = os.path.join(output_dir, "mics_cleaned.wav")
    cleaned_data = []
    for cp in cleaned_paths:
        _, cd = wavfile.read(cp)
        cleaned_data.append(cd)

    if len(cleaned_data) > 1:
        multi = np.column_stack(cleaned_data)
        wavfile.write(cleaned_multi, sr, multi)
        print(f"  Saved cleaned multi-channel: {cleaned_multi}")

    return cleaned_paths, cleaned_multi


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        print("Usage: python3 signal_processing.py input.wav output.wav")
        print("   or: python3 signal_processing.py multichannel.wav output_dir/")
        sys.exit(1)

    if os.path.isdir(sys.argv[2]) or sys.argv[2].endswith("/"):
        process_recording(sys.argv[1], sys.argv[2])
    else:
        clean_audio(sys.argv[1], sys.argv[2])
