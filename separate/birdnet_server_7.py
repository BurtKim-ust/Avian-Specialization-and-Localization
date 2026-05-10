#!/usr/bin/env python3
"""
BirdNET-Pi API Server
Integrates Anna's full pipeline:
  1. Record 3-channel interleaved WAV
  2. High-pass filter at 950 Hz
  3. Split into separate mono channels
  4. Run BirdNET on each channel
  5. Merge results (keep highest confidence per time slot)
  6. Run GCC-PHAT DOA per detection

Files needed in same directory:
  - tf_patch.py
  - bird_doa.py
  - highpass_filter.py
  - merge_birdnet.py

Run:
  python3 birdnet_server.py
"""

import tf_patch  # must be before birdnet import
import os
import json
import subprocess
import threading
import glob
import datetime as dt
from datetime import datetime
import numpy as np
import pandas as pd
from scipy.io import wavfile
from flask import Flask, jsonify, request
from signal_processing import process_recording

app = Flask(__name__)

# ── Config ─────────────────────────────────────────────────────────────────────
RECORD_BIN      = "/home/banana/BirdNET-Pi/record_3ch"
RECORDINGS_DIR  = "/home/banana/BirdSongs/Recordings"
RESULTS_DIR     = "/home/banana/BirdSongs/Results"
HISTORY_FILE    = os.path.join(RESULTS_DIR, "history.json")
CALIBRATION_FILE = os.path.join(RESULTS_DIR, "calibration.json")

LATITUDE  = 40.7178
LONGITUDE = -74.0431

# ── Load BirdNET models ───────────────────────────────────────────────────────
import birdnet
from bird_doa import gccphat_doa_and_separate

print("Loading BirdNET models...")
acoustic_model = birdnet.load("acoustic", "2.4", "tf")
geo_model = birdnet.load("geo", "2.4", "tf")

week = dt.datetime.now().isocalendar()[1]
local_preds = geo_model.predict(LATITUDE, LONGITUDE, week=week)
LOCAL_SPECIES = local_preds.to_dataframe()['species_name'].tolist()
print(f"BirdNET loaded. {len(LOCAL_SPECIES)} local species for week {week}.")

# ── Calibration ────────────────────────────────────────────────────────────────
def load_calibration():
    if os.path.exists(CALIBRATION_FILE):
        with open(CALIBRATION_FILE, "r") as f:
            return json.load(f)
    return {"gains": [1.0, 1.0, 1.0], "calibrated": False}

def save_calibration(cal_data):
    with open(CALIBRATION_FILE, "w") as f:
        json.dump(cal_data, f, indent=2)

calibration = load_calibration()
print(f"Calibration: gains={calibration['gains']}")

# ── State ──────────────────────────────────────────────────────────────────────
state = {
    "status": "idle",
    "message": "",
    "current_timestamp": None,
    "latest_result": None,
    "progress": 0,
}
state_lock = threading.Lock()

def set_status(status, message="", progress=0):
    with state_lock:
        state["status"] = status
        state["message"] = message
        state["progress"] = progress

def set_result(result):
    with state_lock:
        state["latest_result"] = result
        state["status"] = "done"
        state["progress"] = 100

def set_error(message):
    with state_lock:
        state["status"] = "error"
        state["message"] = message

os.makedirs(RECORDINGS_DIR, exist_ok=True)
os.makedirs(RESULTS_DIR, exist_ok=True)

# ── History ────────────────────────────────────────────────────────────────────
def load_history():
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "r") as f:
            return json.load(f)
    return []

def save_to_history(result):
    history = load_history()
    history.insert(0, result)
    history = history[:100]
    with open(HISTORY_FILE, "w") as f:
        json.dump(history, f, indent=2)

# ── Audio helpers ──────────────────────────────────────────────────────────────
def highpass_filter(input_path, output_path, corner_freq=950.0, order=4):
    """Apply high-pass Butterworth filter to multi-channel WAV."""
    from scipy import signal as sig
    sample_rate, audio = wavfile.read(input_path)
    original_dtype = audio.dtype
    audio_float = audio.astype(np.float64)

    nyquist = sample_rate / 2.0
    normalised = corner_freq / nyquist
    if not (0.0 < normalised < 1.0):
        print(f"  Warning: corner freq {corner_freq} Hz out of range, skipping filter")
        return input_path

    sos = sig.butter(order, normalised, btype="high", output="sos")

    if audio_float.ndim == 1:
        filtered = sig.sosfiltfilt(sos, audio_float)
    else:
        filtered = np.empty_like(audio_float)
        for ch in range(audio_float.shape[1]):
            filtered[:, ch] = sig.sosfiltfilt(sos, audio_float[:, ch])

    if np.issubdtype(original_dtype, np.integer):
        info = np.iinfo(original_dtype)
        filtered = np.clip(filtered, info.min, info.max)

    filtered = filtered.astype(original_dtype)
    wavfile.write(output_path, sample_rate, filtered)
    print(f"  Filtered: {output_path}")
    return output_path


def split_channels(multichannel_wav, output_dir):
    """Split a multi-channel WAV into separate mono WAV files."""
    sr, data = wavfile.read(multichannel_wav)
    if data.ndim == 1:
        # Already mono
        out_path = os.path.join(output_dir, "mic0.wav")
        wavfile.write(out_path, sr, data)
        return [out_path]

    n_channels = data.shape[1]
    paths = []
    for ch in range(n_channels):
        out_path = os.path.join(output_dir, f"mic{ch}.wav")
        wavfile.write(out_path, sr, data[:, ch])
        paths.append(out_path)
        print(f"  Split: {out_path}")
    return paths


def get_rms(wav_file):
    try:
        sr, data = wavfile.read(wav_file)
        data = data.astype(np.float64)
        if data.ndim > 1:
            data = data.mean(axis=1)
        # Normalize int16 to -1..1
        if np.issubdtype(type(data[0]), np.integer):
            data = data / 32768.0
        return float(np.sqrt(np.mean(data ** 2)))
    except:
        return 0.0

# ── BirdNET analysis ──────────────────────────────────────────────────────────
def analyze_wav(wav_file, min_conf=0.01):
    """Run BirdNET on a single WAV file, return list of detections."""
    try:
        result = acoustic_model.predict(
            wav_file,
            default_confidence_threshold=min_conf,
            custom_species_list=LOCAL_SPECIES,
        )

        results = []
        for item in result:
            inp, start, end, species, conf = item
            results.append({
                "species": species,
                "confidence": round(float(conf), 4),
                "start_s": round(float(start), 2),
                "end_s": round(float(end), 2),
            })

        results.sort(key=lambda x: x["confidence"], reverse=True)
        return results

    except Exception as e:
        print(f"  BirdNET error on {wav_file}: {e}")
        return []


def merge_detections(all_channel_detections):
    """
    Merge detections from all channels.
    For each time slot, keep only the detection with highest confidence.
    """
    all_dets = []
    for ch_idx, dets in enumerate(all_channel_detections):
        for det in dets:
            det_copy = dict(det)
            det_copy["source_channel"] = ch_idx
            all_dets.append(det_copy)

    if not all_dets:
        return []

    # Group by time slot
    from collections import defaultdict
    slots = defaultdict(list)
    for det in all_dets:
        key = (det["start_s"], det["end_s"])
        slots[key].append(det)

    # Keep highest confidence per slot
    merged = []
    for key, dets in slots.items():
        best = max(dets, key=lambda x: x["confidence"])
        merged.append(best)

    merged.sort(key=lambda x: x["confidence"], reverse=True)
    return merged

# ── Record helper ──────────────────────────────────────────────────────────────
def do_recording(rec_dir, duration=12):
    """Run the recording binary."""
    os.makedirs(rec_dir, exist_ok=True)
    result = subprocess.run(
        ["sudo", RECORD_BIN, str(duration)],
        capture_output=True, text=True, timeout=duration + 15,
        cwd=rec_dir
    )
    if result.returncode != 0:
        raise RuntimeError(f"Recording failed: {result.stderr}")
    return rec_dir

# ── Pipeline ───────────────────────────────────────────────────────────────────
def run_pipeline():
    global calibration
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        with state_lock:
            state["current_timestamp"] = timestamp

        rec_dir = os.path.join(RECORDINGS_DIR, timestamp)

        # ── Step 1: Record 3-channel interleaved WAV ──────────────────────
        set_status("recording", "Recording 12 seconds from 3 microphones...", 10)
        do_recording(rec_dir, 12)

        # Find the recorded file (mics.wav from record_3ch)
        raw_wav = os.path.join(rec_dir, "mics.wav")
        if not os.path.exists(raw_wav):
            # Fallback: look for any wav
            wavs = glob.glob(os.path.join(rec_dir, "*.wav"))
            if wavs:
                raw_wav = wavs[0]
            else:
                set_error("No WAV file found after recording")
                return

        print(f"Recorded: {raw_wav}")

        # ── Step 2: Signal processing (filter + denoise + split) ──────────
        set_status("analyzing", "Cleaning audio (filter + denoise)...", 20)
        
        # Apply calibration gains to raw recording first
        cal_gains = calibration.get("gains", [1.0, 1.0, 1.0])
        if calibration.get("calibrated"):
            sr, data = wavfile.read(raw_wav)
            data_float = data.astype(np.float64)
            if data_float.ndim == 2:
                for ch in range(min(data_float.shape[1], len(cal_gains))):
                    data_float[:, ch] *= cal_gains[ch]
                data_float = np.clip(data_float, -32768, 32767)
                wavfile.write(raw_wav, sr, data_float.astype(np.int16))
                print(f"  Calibration applied: {cal_gains}")

        # Clean all channels: bandpass + spectral subtraction + noise gate + normalize
        mono_files, cleaned_multi = process_recording(raw_wav, rec_dir)
        print(f"  Cleaned {len(mono_files)} channels")
        
        # Use cleaned multi-channel for DOA later
        filtered_wav = cleaned_multi

        # ── Step 5: Measure RMS per channel ───────────────────────────────
        rms_values = []
        for mf in mono_files:
            rms = get_rms(mf)
            rms_values.append(rms)
            print(f"  {os.path.basename(mf)}: RMS={rms:.6f}")

        # ── Step 6: Run BirdNET on each channel separately ────────────────
        set_status("analyzing", "Running BirdNET on all 3 channels...", 35)

        all_channel_detections = []
        channel_results = {}

        for idx, mono_file in enumerate(mono_files):
            progress = 35 + int((idx + 1) / len(mono_files) * 25)
            set_status("analyzing", f"BirdNET analyzing CH{idx}...", progress)

            dets = analyze_wav(mono_file, min_conf=0.01)
            all_channel_detections.append(dets)

            channel_results[f"ch{idx}"] = {
                "file": os.path.basename(mono_file),
                "rms": round(rms_values[idx], 6),
                "num_detections": len(dets),
                "top_species": dets[0]["species"] if dets else "No detection",
                "top_confidence": dets[0]["confidence"] if dets else 0.0,
                "detections": dets[:5],  # top 5 per channel
            }

            print(f"  CH{idx}: {len(dets)} detections")
            for d in dets[:3]:
                print(f"    {d['species']}: {d['confidence']:.4f}")

        # ── Step 7: Merge results (best confidence per time slot) ─────────
        set_status("analyzing", "Merging detections across channels...", 65)
        merged = merge_detections(all_channel_detections)
        top5 = merged[:5]

        print(f"\n  Merged: {len(merged)} unique detections")
        print(f"  Top 5:")
        for i, d in enumerate(top5):
            print(f"    {i+1}. {d['species']}: {d['confidence']:.4f} (from CH{d['source_channel']})")

        # ── Step 8: DOA per detection using GCC-PHAT ──────────────────────
        set_status("localizing", "Computing direction per detection (GCC-PHAT)...", 75)

        import soundfile as sf
        raw_sigs, fs = sf.read(filtered_wav, always_2d=True)

        for det in merged:
            try:
                clip_start = max(0, int(det["start_s"] * fs))
                clip_end = min(int(det["end_s"] * fs), len(raw_sigs) - 1)
                clip = raw_sigs[clip_start:clip_end, :]

                if clip.shape[0] < 4096:
                    # Pad short clips
                    pad = np.zeros((4096 - clip.shape[0], clip.shape[1]))
                    clip = np.concatenate([clip, pad], axis=0)

                doa_angles = gccphat_doa_and_separate(
                    clip, fs,
                    index=merged.index(det) + 1,
                    best_mic=det["source_channel"]
                )

                det["doa_degrees"] = round(float(doa_angles[0]), 2) if not np.isnan(doa_angles[0]) else None
                det["secondary_doa"] = round(float(doa_angles[1]), 2) if len(doa_angles) > 1 and not np.isnan(doa_angles[1]) else None

                if det["doa_degrees"] is not None:
                    dirs = ["North", "North-East", "East", "South-East",
                            "South", "South-West", "West", "North-West"]
                    det["direction"] = dirs[int(round(det["doa_degrees"] / 45)) % 8]
                else:
                    det["direction"] = "Unknown"

                print(f"    {det['species']}: DOA={det['doa_degrees']}° ({det['direction']})")

            except Exception as e:
                print(f"    DOA error for {det['species']}: {e}")
                det["doa_degrees"] = None
                det["direction"] = "Unknown"

        # ── Step 9: Overall localization from best detection ──────────────
        best_det = top5[0] if top5 else None
        if best_det and best_det.get("doa_degrees") is not None:
            localization = {
                "direction_degrees": best_det["doa_degrees"],
                "direction": best_det.get("direction", "Unknown"),
                "secondary_doa": best_det.get("secondary_doa"),
                "loudest_channel": int(np.argmax(rms_values)),
                "source_channel": best_det.get("source_channel"),
                "rms_values": [round(r, 6) for r in rms_values],
                "distance": "nearby" if max(rms_values) > 0.05 else "far",
            }
        else:
            loudest = int(np.argmax(rms_values))
            mic_dirs = [0, 240, 120]
            dirs = ["North", "North-East", "East", "South-East",
                    "South", "South-West", "West", "North-West"]
            localization = {
                "direction_degrees": mic_dirs[loudest],
                "direction": dirs[int(round(mic_dirs[loudest] / 45)) % 8],
                "loudest_channel": loudest,
                "rms_values": [round(r, 6) for r in rms_values],
                "distance": "nearby" if max(rms_values) > 0.05 else "far",
            }

        # ── Step 10: Compile results ──────────────────────────────────────
        final_result = {
            "timestamp": timestamp,
            "species": top5[0]["species"] if top5 else "No bird detected",
            "confidence": round(top5[0]["confidence"], 4) if top5 else 0.0,
            "top5": top5,
            "analyzed_channels": len(mono_files),
            "channel_results": channel_results,
            "all_detections": merged,
            "localization": localization,
            "recordings_dir": rec_dir,
            "calibration_applied": calibration.get("calibrated", False),
        }

        result_path = os.path.join(RESULTS_DIR, f"{timestamp}_result.json")
        with open(result_path, "w") as f:
            json.dump(final_result, f, indent=2)

        save_to_history(final_result)
        set_result(final_result)

        print(f"\n{'='*50}")
        print(f"Pipeline complete:")
        print(f"  Species: {final_result['species']} ({final_result['confidence']:.4f})")
        print(f"  Direction: {localization.get('direction_degrees', '?')}° ({localization.get('direction', '?')})")
        print(f"  Source channel: CH{localization.get('source_channel', '?')}")
        print(f"{'='*50}")

    except Exception as e:
        set_error(str(e))
        print(f"Pipeline error: {e}")
        import traceback
        traceback.print_exc()


# ── Calibration ────────────────────────────────────────────────────────────────
def run_calibration_step(step):
    """Record 5s for directional calibration."""
    cal_dir = os.path.join(RECORDINGS_DIR,
        f"cal_step{step}_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    do_recording(cal_dir, 5)

    raw_wav = os.path.join(cal_dir, "mics.wav")
    if not os.path.exists(raw_wav):
        wavs = glob.glob(os.path.join(cal_dir, "*.wav"))
        raw_wav = wavs[0] if wavs else None
    if not raw_wav:
        raise RuntimeError("No recording file found")

    # Split and measure RMS
    mono_files = split_channels(raw_wav, cal_dir)
    rms_values = [get_rms(f) for f in mono_files]

    return rms_values


# ── API Endpoints ──────────────────────────────────────────────────────────────

@app.route("/record", methods=["POST"])
def start_recording():
    with state_lock:
        if state["status"] in ("recording", "analyzing", "localizing"):
            return jsonify({"error": "Already in progress", "status": state["status"]}), 409
    thread = threading.Thread(target=run_pipeline, daemon=True)
    thread.start()
    return jsonify({"message": "Recording started", "status": "recording", "duration": 12})


@app.route("/calibrate/directional", methods=["POST"])
def directional_calibration():
    global calibration
    data = request.get_json() or {}
    step = data.get("step")

    cal_store_file = os.path.join(RESULTS_DIR, "directional_cal_temp.json")

    if step in [0, 1, 2]:
        try:
            mic_labels = ["Mic0 (0° North)", "Mic1 (240° SW)", "Mic2 (120° SE)"]
            print(f"\nDirectional cal step {step}: sound from {mic_labels[step]}")

            rms_values = run_calibration_step(step)
            rms_values = [round(r, 6) for r in rms_values]
            print(f"  RMS: {rms_values}")

            if os.path.exists(cal_store_file):
                with open(cal_store_file, "r") as f:
                    cal_temp = json.load(f)
            else:
                cal_temp = {}

            cal_temp[f"step{step}"] = {"rms": rms_values}

            with open(cal_store_file, "w") as f:
                json.dump(cal_temp, f, indent=2)

            loudest = rms_values.index(max(rms_values))
            correct = loudest == step

            return jsonify({
                "step": step,
                "rms": rms_values,
                "loudest_channel": loudest,
                "expected_loudest": step,
                "correct": correct,
                "message": f"CH{loudest} was loudest" + (" ✓" if correct else f" (expected CH{step})"),
            })
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    elif step == "compute":
        if not os.path.exists(cal_store_file):
            return jsonify({"error": "Run steps 0, 1, 2 first"}), 400

        with open(cal_store_file, "r") as f:
            cal_temp = json.load(f)

        missing = [i for i in range(3) if f"step{i}" not in cal_temp]
        if missing:
            return jsonify({"error": f"Missing steps: {missing}"}), 400

        own_rms = []
        for i in range(3):
            rms_list = cal_temp[f"step{i}"]["rms"]
            own_rms.append(rms_list[i] if i < len(rms_list) else 0.001)

        max_own = max(own_rms)
        if max_own < 1e-10:
            return jsonify({"error": "Signal too weak"}), 400

        gains = [round(max_own / (r + 1e-10), 4) for r in own_rms]

        calibration = {
            "gains": gains,
            "calibrated": True,
            "method": "directional",
            "own_rms": [round(r, 6) for r in own_rms],
            "timestamp": datetime.now().isoformat(),
        }
        save_calibration(calibration)

        if os.path.exists(cal_store_file):
            os.remove(cal_store_file)

        print(f"Directional calibration: gains={gains}")
        return jsonify({"message": "Calibration complete", "calibration": calibration})
    else:
        return jsonify({"error": "Send step 0, 1, 2, or 'compute'"}), 400


@app.route("/calibrate/test", methods=["POST"])
def test_mic_levels():
    try:
        rms_values = run_calibration_step(-1)  # just record and measure
        cal_gains = calibration.get("gains", [1.0, 1.0, 1.0])
        calibrated_rms = [round(r * cal_gains[i], 6) if i < len(cal_gains) else r
                          for i, r in enumerate(rms_values)]
        return jsonify({
            "raw_rms": [round(r, 6) for r in rms_values],
            "calibrated_rms": calibrated_rms,
            "current_gains": cal_gains,
            "calibrated": calibration.get("calibrated", False),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/calibration", methods=["GET"])
def get_calibration():
    return jsonify(calibration)


@app.route("/calibration", methods=["DELETE"])
def reset_calibration():
    global calibration
    calibration = {"gains": [1.0, 1.0, 1.0], "calibrated": False}
    save_calibration(calibration)
    return jsonify({"message": "Reset", "calibration": calibration})


@app.route("/calibrate/manual", methods=["POST"])
def manual_calibration():
    global calibration
    data = request.get_json()
    if not data or "gains" not in data or len(data["gains"]) < 3:
        return jsonify({"error": "Need {\"gains\": [g0, g1, g2]}"}), 400

    calibration = {
        "gains": [round(float(g), 4) for g in data["gains"][:3]],
        "calibrated": True,
        "manual": True,
        "timestamp": datetime.now().isoformat(),
    }
    save_calibration(calibration)
    return jsonify({"message": "Saved", "calibration": calibration})


@app.route("/status", methods=["GET"])
def get_status():
    with state_lock:
        return jsonify({
            "status": state["status"],
            "message": state["message"],
            "progress": state["progress"],
            "timestamp": state["current_timestamp"],
        })


@app.route("/results", methods=["GET"])
def get_results():
    with state_lock:
        if state["latest_result"]:
            return jsonify(state["latest_result"])
        return jsonify({"message": "No results yet"}), 404


@app.route("/history", methods=["GET"])
def get_history():
    limit = request.args.get("limit", 20, type=int)
    return jsonify(load_history()[:limit])


@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "spi": os.path.exists("/dev/spidev0.0"),
        "birdnet": True,
        "local_species": len(LOCAL_SPECIES),
        "calibrated": calibration.get("calibrated", False),
        "time": datetime.now().isoformat(),
    })


if __name__ == "__main__":
    print("BirdNET-Pi API Server (Anna's pipeline)")
    print(f"Location: {LATITUDE}, {LONGITUDE}")
    print(f"Local species: {len(LOCAL_SPECIES)}")
    print(f"Calibration: {calibration}")
    print("Starting on port 5000...")
    app.run(host="0.0.0.0", port=5000, debug=False)
