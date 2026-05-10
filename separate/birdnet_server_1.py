#!/usr/bin/env python3
"""
BirdNET-Pi API Server
Runs on the Raspberry Pi, accepts commands from the mobile app.

Endpoints:
  POST /record        - Start a 12-second recording from 4 mics
  GET  /status        - Check if recording/analysis is in progress
  GET  /results       - Get the latest detection results
  GET  /history       - Get past detection records
  GET  /recordings    - List available recordings

Install:
  pip install flask --break-system-packages
  sudo apt install octave

Run:
  python3 birdnet_server.py
"""

import os
import json
import subprocess
import threading
import time
import glob
from datetime import datetime
from flask import Flask, jsonify, request

app = Flask(__name__)

# ── Config ─────────────────────────────────────────────────────────────────────
RECORD_BIN      = "/home/birdnet/BirdNET-Pi/birdnet_record"
RECORDINGS_DIR  = "/home/birdnet/BirdSongs/Recordings"
RESULTS_DIR     = "/home/birdnet/BirdSongs/Results"
BIRDNET_ANALYZE = "/home/birdnet/BirdNET-Pi/scripts/birdnet_analysis.py"
OCTAVE_SCRIPT   = "/home/birdnet/BirdNET-Pi/localization.m"
HISTORY_FILE    = os.path.join(RESULTS_DIR, "history.json")

# ── State ──────────────────────────────────────────────────────────────────────
state = {
    "status": "idle",           # idle, recording, analyzing, localizing, done, error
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

# ── Ensure directories exist ──────────────────────────────────────────────────
os.makedirs(RECORDINGS_DIR, exist_ok=True)
os.makedirs(RESULTS_DIR, exist_ok=True)

# ── History management ─────────────────────────────────────────────────────────
def load_history():
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "r") as f:
            return json.load(f)
    return []

def save_to_history(result):
    history = load_history()
    history.insert(0, result)  # newest first
    # Keep last 100 records
    history = history[:100]
    with open(HISTORY_FILE, "w") as f:
        json.dump(history, f, indent=2)

# ── Recording + Analysis pipeline ─────────────────────────────────────────────
def run_pipeline():
    """Run the full pipeline: record → BirdNET → localization"""
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        with state_lock:
            state["current_timestamp"] = timestamp

        rec_dir = os.path.join(RECORDINGS_DIR, timestamp)
        os.makedirs(rec_dir, exist_ok=True)

        # ── Step 1: Record 12s from 4 channels ───────────────────────────
        set_status("recording", "Recording 12 seconds from 4 microphones...", 10)

        result = subprocess.run(
            ["sudo", RECORD_BIN, rec_dir],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0:
            set_error(f"Recording failed: {result.stderr}")
            return

        # Verify WAV files exist
        wav_files = sorted(glob.glob(os.path.join(rec_dir, "*.wav")))
        if len(wav_files) < 4:
            set_error(f"Expected 4 WAV files, got {len(wav_files)}")
            return

        print(f"Recorded: {wav_files}")

        # ── Step 2: Run BirdNET analysis on each channel ─────────────────
        set_status("analyzing", "Running BirdNET species identification...", 40)

        detections = []
        best_detection = None
        best_confidence = 0.0

        for wav_file in wav_files:
            try:
                # Use BirdNET-Analyzer command line
                analyze_result = subprocess.run(
                    ["python3", "-m", "birdnet_analyzer",
                     "--i", wav_file,
                     "--o", rec_dir,
                     "--min_conf", "0.25"],
                    capture_output=True, text=True, timeout=60,
                    cwd="/home/birdnet/BirdNET-Pi"
                )

                # Try to parse BirdNET output
                result_file = wav_file.replace(".wav", ".BirdNET.selection.table.txt")
                if os.path.exists(result_file):
                    with open(result_file, "r") as f:
                        lines = f.readlines()
                        for line in lines[1:]:  # skip header
                            parts = line.strip().split("\t")
                            if len(parts) >= 9:
                                species = parts[8] if len(parts) > 8 else "Unknown"
                                confidence = float(parts[9]) if len(parts) > 9 else 0.0
                                channel = os.path.basename(wav_file).split("_ch")[1].replace(".wav", "")
                                det = {
                                    "species": species,
                                    "confidence": confidence,
                                    "channel": int(channel),
                                    "file": os.path.basename(wav_file),
                                }
                                detections.append(det)
                                if confidence > best_confidence:
                                    best_confidence = confidence
                                    best_detection = det
            except Exception as e:
                print(f"BirdNET error on {wav_file}: {e}")

        # ── Step 3: Run Octave localization ──────────────────────────────
        set_status("localizing", "Computing sound source localization...", 70)

        localization = {"direction": None, "distance": None, "loudest_channel": None}

        if os.path.exists(OCTAVE_SCRIPT):
            try:
                # Pass the recording directory to the Octave script
                oct_result = subprocess.run(
                    ["octave", "--no-gui", "--eval",
                     f"cd('{rec_dir}'); run('{OCTAVE_SCRIPT}')"],
                    capture_output=True, text=True, timeout=30
                )
                # Parse Octave output — expects JSON on stdout
                output = oct_result.stdout.strip()
                if output:
                    # Try to find JSON in the output
                    for line in output.split("\n"):
                        line = line.strip()
                        if line.startswith("{"):
                            try:
                                localization = json.loads(line)
                            except json.JSONDecodeError:
                                pass
                    if localization["direction"] is None:
                        print(f"Octave output: {output}")
            except Exception as e:
                print(f"Localization error: {e}")
        else:
            # Fallback: simple amplitude-based direction
            rms_values = []
            for wav_file in wav_files:
                try:
                    result = subprocess.run(
                        ["sox", wav_file, "-n", "stat"],
                        capture_output=True, text=True
                    )
                    for line in result.stderr.split("\n"):
                        if "RMS" in line and "amplitude" in line:
                            rms = float(line.split()[-1])
                            rms_values.append(rms)
                            break
                except:
                    rms_values.append(0.0)

            if rms_values:
                loudest = rms_values.index(max(rms_values))
                directions = ["North", "East", "South", "West"]
                localization = {
                    "direction": directions[loudest] if loudest < 4 else "Unknown",
                    "distance": "nearby" if max(rms_values) > 0.1 else "far",
                    "loudest_channel": loudest,
                    "rms_values": rms_values,
                }

        # ── Step 4: Compile results ──────────────────────────────────────
        set_status("done", "Analysis complete", 100)

        final_result = {
            "timestamp": timestamp,
            "species": best_detection["species"] if best_detection else "No bird detected",
            "confidence": best_confidence,
            "detections": detections,
            "localization": localization,
            "recordings_dir": rec_dir,
            "wav_files": [os.path.basename(f) for f in wav_files],
        }

        # Save result
        result_path = os.path.join(RESULTS_DIR, f"{timestamp}_result.json")
        with open(result_path, "w") as f:
            json.dump(final_result, f, indent=2)

        save_to_history(final_result)
        set_result(final_result)

        print(f"Pipeline complete: {final_result['species']} "
              f"(confidence: {final_result['confidence']:.2f})")

    except Exception as e:
        set_error(str(e))
        print(f"Pipeline error: {e}")


# ── API Endpoints ──────────────────────────────────────────────────────────────

@app.route("/record", methods=["POST"])
def start_recording():
    """Start a 12-second recording and analysis pipeline."""
    with state_lock:
        if state["status"] in ("recording", "analyzing", "localizing"):
            return jsonify({
                "error": "Recording already in progress",
                "status": state["status"]
            }), 409

    # Run pipeline in background thread
    thread = threading.Thread(target=run_pipeline, daemon=True)
    thread.start()

    return jsonify({
        "message": "Recording started",
        "status": "recording",
        "duration": 12,
    })


@app.route("/status", methods=["GET"])
def get_status():
    """Check current status of recording/analysis."""
    with state_lock:
        return jsonify({
            "status": state["status"],
            "message": state["message"],
            "progress": state["progress"],
            "timestamp": state["current_timestamp"],
        })


@app.route("/results", methods=["GET"])
def get_results():
    """Get the latest detection result."""
    with state_lock:
        if state["latest_result"]:
            return jsonify(state["latest_result"])
        return jsonify({"message": "No results yet"}), 404


@app.route("/history", methods=["GET"])
def get_history():
    """Get past detection records."""
    limit = request.args.get("limit", 20, type=int)
    history = load_history()
    return jsonify(history[:limit])


@app.route("/recordings", methods=["GET"])
def list_recordings():
    """List available recording directories."""
    dirs = sorted(glob.glob(os.path.join(RECORDINGS_DIR, "*")), reverse=True)
    recordings = []
    for d in dirs[:20]:
        if os.path.isdir(d):
            wavs = glob.glob(os.path.join(d, "*.wav"))
            recordings.append({
                "timestamp": os.path.basename(d),
                "files": len(wavs),
                "path": d,
            })
    return jsonify(recordings)


@app.route("/health", methods=["GET"])
def health():
    """Health check endpoint."""
    spi_ok = os.path.exists("/dev/spidev0.0")
    return jsonify({
        "status": "ok",
        "spi": spi_ok,
        "time": datetime.now().isoformat(),
    })


if __name__ == "__main__":
    print("BirdNET-Pi API Server")
    print(f"Recordings: {RECORDINGS_DIR}")
    print(f"Results: {RESULTS_DIR}")
    print("Starting on port 5000...")
    app.run(host="0.0.0.0", port=5000, debug=False)
