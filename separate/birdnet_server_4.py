#!/usr/bin/env python3
"""
BirdNET-Pi API Server
Uses the official 'birdnet' pip package for species identification.
Analyzes only the loudest channel (by RMS) and returns top 5 results.

Install:
  pip install birdnet flask --break-system-packages
  sudo apt install libsndfile1

Run:
  python3 birdnet_server.py
"""

import tf_patch  # must be before birdnet import
import os
import json
import subprocess
import threading
import glob
from datetime import datetime
from flask import Flask, jsonify, request

app = Flask(__name__)

# ── Config ─────────────────────────────────────────────────────────────────────
RECORD_BIN      = "/home/banana/BirdNET-Pi/record_mics_4ch"
RECORDINGS_DIR  = "/home/banana/BirdSongs/Recordings"
RESULTS_DIR     = "/home/banana/BirdSongs/Results"
HISTORY_FILE    = os.path.join(RESULTS_DIR, "history.json")

# Location (update to your location)
LATITUDE  = 40.7178
LONGITUDE = -74.0431

# ── Load BirdNET model once at startup ─────────────────────────────────────────
import birdnet

print("Loading BirdNET acoustic model...")
acoustic_model = birdnet.load("acoustic", "2.4", "tf")
print("BirdNET model loaded.")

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

# ── BirdNET analysis ──────────────────────────────────────────────────────────
def analyze_wav(wav_file, min_conf=0.01):
    try:
        result = acoustic_model.predict(
            wav_file,
            default_confidence_threshold=min_conf,
        )

        results = []
        for item in result:
            inp, start, end, species, conf = item
            results.append({
                "species": species,
                "confidence": round(float(conf), 4),
                "start_time": str(start),
                "end_time": str(end),
            })

        results.sort(key=lambda x: x["confidence"], reverse=True)
        return results

    except Exception as e:
        print(f"BirdNET error on {wav_file}: {e}")
        import traceback
        traceback.print_exc()
        return []

# ── RMS helper ─────────────────────────────────────────────────────────────────
def get_rms(wav_file):
    try:
        result = subprocess.run(
            ["sox", wav_file, "-n", "stat"],
            capture_output=True, text=True
        )
        for line in result.stderr.split("\n"):
            if "RMS" in line and "amplitude" in line and "delta" not in line:
                return float(line.split()[-1])
    except:
        pass
    return 0.0

# ── Pipeline ───────────────────────────────────────────────────────────────────
def run_pipeline():
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        with state_lock:
            state["current_timestamp"] = timestamp

        rec_dir = os.path.join(RECORDINGS_DIR, timestamp)
        os.makedirs(rec_dir, exist_ok=True)

        # ── Step 1: Record ────────────────────────────────────────────────
        set_status("recording", "Recording 12 seconds from microphones...", 10)

        result = subprocess.run(
            ["sudo", RECORD_BIN, "12"],
            capture_output=True, text=True, timeout=30,
            cwd=rec_dir
        )
        if result.returncode != 0:
            set_error(f"Recording failed: {result.stderr}")
            return

        wav_files = sorted(glob.glob(os.path.join(rec_dir, "mic*.wav")))
        if not wav_files:
            wav_files = sorted(glob.glob(os.path.join(rec_dir, "*.wav")))
        if not wav_files:
            set_error("No WAV files found after recording")
            return

        print(f"Recorded: {[os.path.basename(f) for f in wav_files]}")

        # ── Step 2: Find loudest channel by RMS ──────────────────────────
        set_status("analyzing", "Finding loudest channel...", 30)

        rms_values = []
        for wav_file in wav_files:
            rms = get_rms(wav_file)
            rms_values.append(rms)
            print(f"  {os.path.basename(wav_file)}: RMS={rms:.6f}")

        loudest = rms_values.index(max(rms_values))
        loudest_file = wav_files[loudest]
        print(f"  Loudest: CH{loudest} ({os.path.basename(loudest_file)}) RMS={rms_values[loudest]:.6f}")

        # ── Step 3: BirdNET analysis on loudest channel only ─────────────
        set_status("analyzing", f"Running BirdNET on CH{loudest} (loudest)...", 50)

        detections = analyze_wav(loudest_file, min_conf=0.01)
        top5 = detections[:5]

        print(f"\n  Top 5 detections from CH{loudest}:")
        for i, d in enumerate(top5):
            print(f"    {i+1}. {d['species']}: {d['confidence']:.4f}")

        # ── Step 4: Localization ──────────────────────────────────────────
        set_status("localizing", "Computing localization...", 80)

        directions = ["North", "East", "South", "West"]
        localization = {
            "direction": directions[loudest] if loudest < len(directions) else "Unknown",
            "direction_degrees": loudest * 90,
            "distance": "nearby" if max(rms_values) > 0.05 else "far",
            "loudest_channel": loudest,
            "rms_values": rms_values,
        }

        # ── Step 5: Compile results ──────────────────────────────────────
        channel_results = {}
        for i, wav_file in enumerate(wav_files):
            channel_results[f"ch{i}"] = {
                "file": os.path.basename(wav_file),
                "rms": round(rms_values[i], 6),
                "detections": detections if i == loudest else [],
                "top_species": top5[0]["species"] if top5 and i == loudest else "Not analyzed",
                "top_confidence": top5[0]["confidence"] if top5 and i == loudest else 0.0,
            }

        final_result = {
            "timestamp": timestamp,
            "species": top5[0]["species"] if top5 else "No bird detected",
            "confidence": round(top5[0]["confidence"], 4) if top5 else 0.0,
            "top5": top5,
            "analyzed_channel": loudest,
            "channel_results": channel_results,
            "all_detections": detections,
            "localization": localization,
            "recordings_dir": rec_dir,
            "wav_files": [os.path.basename(f) for f in wav_files],
        }

        result_path = os.path.join(RESULTS_DIR, f"{timestamp}_result.json")
        with open(result_path, "w") as f:
            json.dump(final_result, f, indent=2)

        save_to_history(final_result)
        set_result(final_result)

        print(f"\nPipeline complete:")
        print(f"  Best: {final_result['species']} ({final_result['confidence']:.4f})")
        print(f"  Analyzed channel: CH{loudest}")
        print(f"  Direction: {localization['direction']} (CH{loudest})")
        print(f"  RMS values: {['CH{}: {:.6f}'.format(i, r) for i, r in enumerate(rms_values)]}")

    except Exception as e:
        set_error(str(e))
        print(f"Pipeline error: {e}")
        import traceback
        traceback.print_exc()


# ── API Endpoints ──────────────────────────────────────────────────────────────

@app.route("/record", methods=["POST"])
def start_recording():
    with state_lock:
        if state["status"] in ("recording", "analyzing", "localizing"):
            return jsonify({
                "error": "Recording already in progress",
                "status": state["status"]
            }), 409

    thread = threading.Thread(target=run_pipeline, daemon=True)
    thread.start()
    return jsonify({"message": "Recording started", "status": "recording", "duration": 12})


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
    history = load_history()
    return jsonify(history[:limit])


@app.route("/health", methods=["GET"])
def health():
    spi_ok = os.path.exists("/dev/spidev0.0")
    return jsonify({
        "status": "ok",
        "spi": spi_ok,
        "birdnet": True,
        "time": datetime.now().isoformat(),
    })


if __name__ == "__main__":
    print("BirdNET-Pi API Server (using official birdnet package)")
    print(f"Location: {LATITUDE}, {LONGITUDE}")
    print(f"Recordings: {RECORDINGS_DIR}")
    print(f"Results: {RESULTS_DIR}")
    print("Starting on port 5000...")
    app.run(host="0.0.0.0", port=5000, debug=False)