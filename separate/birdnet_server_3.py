#!/usr/bin/env python3
"""
BirdNET-Pi API Server
Uses the official 'birdnet' pip package for species identification.

Install:
  pip install birdnet flask --break-system-packages
  sudo apt install libsndfile1

Run:
  python3 birdnet_server.py
"""

import tf_patch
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
def analyze_wav(wav_file, min_conf=0.1):
    try:
        result = acoustic_model.predict(
            wav_file,
            default_confidence_threshold=min_conf,
        )

        results = []
        for item in result:
            # item is (input, start_time, end_time, species_name, confidence)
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

        # ── Step 2: BirdNET analysis on each channel ─────────────────────
        set_status("analyzing", "Running BirdNET on all channels...", 30)

        channel_results = {}
        all_detections = []
        best_detection = None
        best_confidence = 0.0

        for idx, wav_file in enumerate(wav_files):
            ch_name = f"ch{idx}"
            progress = 30 + int((idx + 1) / len(wav_files) * 40)
            set_status("analyzing", f"Analyzing channel {idx}...", progress)

            detections = analyze_wav(wav_file, min_conf=0.1)
            rms = get_rms(wav_file)

            channel_results[ch_name] = {
                "file": os.path.basename(wav_file),
                "rms": round(rms, 6),
                "detections": detections,
                "top_species": detections[0]["species"] if detections else "No detection",
                "top_confidence": detections[0]["confidence"] if detections else 0.0,
            }

            for det in detections:
                det["channel"] = idx
                all_detections.append(det)
                if det["confidence"] > best_confidence:
                    best_confidence = det["confidence"]
                    best_detection = det

            print(f"  CH{idx}: {len(detections)} detections, RMS={rms:.6f}")
            for d in detections[:3]:
                print(f"    {d['species']}: {d['confidence']:.4f}")

        # ── Step 3: Localization ──────────────────────────────────────────
        set_status("localizing", "Computing localization...", 80)

        rms_values = [channel_results[f"ch{i}"]["rms"] for i in range(len(wav_files))]
        loudest = rms_values.index(max(rms_values))
        directions = ["North", "East", "South", "West"]

        localization = {
            "direction": directions[loudest] if loudest < len(directions) else "Unknown",
            "direction_degrees": loudest * 90,
            "distance": "nearby" if max(rms_values) > 0.05 else "far",
            "loudest_channel": loudest,
            "rms_values": rms_values,
        }

        # ── Step 4: Compile results ──────────────────────────────────────
        final_result = {
            "timestamp": timestamp,
            "species": best_detection["species"] if best_detection else "No bird detected",
            "confidence": round(best_confidence, 4),
            "channel_results": channel_results,
            "all_detections": sorted(all_detections, key=lambda x: x["confidence"], reverse=True),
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
        print(f"  Direction: {localization['direction']} (CH{loudest})")
        for i in range(len(wav_files)):
            ch = channel_results[f"ch{i}"]
            print(f"  CH{i}: {ch['top_species']} ({ch['top_confidence']:.4f}) RMS={ch['rms']:.6f}")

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
