#!/usr/bin/env python3
"""
BirdNET-Pi API Server
Runs on the Raspberry Pi, accepts commands from the mobile app.

Endpoints:
  POST /record        - Start a 12-second recording from 4 mics
  GET  /status        - Check if recording/analysis is in progress
  GET  /results       - Get the latest detection results
  GET  /history       - Get past detection records

Install:
  pip install flask --break-system-packages

Run:
  python3 birdnet_server.py
"""

import os
import json
import subprocess
import threading
import glob
from datetime import datetime
from flask import Flask, jsonify, request

app = Flask(__name__)

# ── Config ─────────────────────────────────────────────────────────────────────
RECORD_BIN      = "/home/banana/BirdNET-Pi/birdnet_record"
RECORDINGS_DIR  = "/home/banana/BirdSongs/Recordings"
RESULTS_DIR     = "/home/banana/BirdSongs/Results"
HISTORY_FILE    = os.path.join(RESULTS_DIR, "history.json")

# BirdNET-Pi paths
BIRDNET_VENV_PYTHON = "/home/banana/BirdNET-Pi/birdnet/bin/python3"
BIRDNET_SCRIPTS_DIR = "/home/banana/BirdNET-Pi/scripts"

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

# ── BirdNET analysis helper ───────────────────────────────────────────────────
ANALYZE_SCRIPT = """
import sys
import json
import os
sys.path.insert(0, '{scripts_dir}')
os.chdir('{scripts_dir}')

from utils.analysis import load_global_model, readAudioData, analyzeAudioData
from utils.helpers import get_settings

conf = get_settings()
lat = float(conf.get('LATITUDE', 0))
lon = float(conf.get('LONGITUDE', 0))

import datetime
week = datetime.datetime.now().isocalendar()[1]

model = load_global_model()
wav_file = sys.argv[1]
min_conf = float(sys.argv[2]) if len(sys.argv) > 2 else 0.1

# Read audio
overlap = float(conf.get('OVERLAP', 0.0))
sample_rate = int(conf.get('SAMPLE_RATE', 48000))
chunk_duration = float(conf.get('RECORDING_LENGTH', 15)) if float(conf.get('RECORDING_LENGTH', 15)) >= 3 else 3.0
# For short files, use 3 second chunks
chunk_duration = 3.0

chunks = readAudioData(wav_file, overlap, sample_rate, chunk_duration)

# Analyze
detections_raw = []
model.set_meta_data(lat, lon, week)

for chunk in chunks:
    p = model.predict(chunk)
    detections_raw.append(p)

# Collect results above threshold
results = []
time_offset = 0.0
for det_list in detections_raw:
    if det_list:
        for species_name, confidence in det_list.items() if isinstance(det_list, dict) else det_list:
            if isinstance(det_list, dict):
                break
            if confidence >= min_conf:
                results.append({{
                    "species": species_name,
                    "confidence": round(float(confidence), 4),
                    "time_offset": round(time_offset, 2)
                }})
    time_offset += chunk_duration

# Also try dict format
if not results:
    time_offset = 0.0
    for det in detections_raw:
        if isinstance(det, dict):
            for species_name, confidence in det.items():
                if float(confidence) >= min_conf:
                    results.append({{
                        "species": species_name,
                        "confidence": round(float(confidence), 4),
                        "time_offset": round(time_offset, 2)
                    }})
        elif isinstance(det, list):
            for item in det:
                if isinstance(item, tuple) and len(item) == 2:
                    species_name, confidence = item
                    if float(confidence) >= min_conf:
                        results.append({{
                            "species": str(species_name),
                            "confidence": round(float(confidence), 4),
                            "time_offset": round(time_offset, 2)
                        }})
        time_offset += chunk_duration

# Sort by confidence descending
results.sort(key=lambda x: x["confidence"], reverse=True)
print(json.dumps(results))
"""

def run_birdnet_on_file(wav_file, min_conf=0.1):
    """Run BirdNET analysis on a single WAV file, return list of detections."""
    script = ANALYZE_SCRIPT.format(scripts_dir=BIRDNET_SCRIPTS_DIR)

    try:
        result = subprocess.run(
            [BIRDNET_VENV_PYTHON, "-c", script, wav_file, str(min_conf)],
            capture_output=True, text=True, timeout=60,
            cwd=BIRDNET_SCRIPTS_DIR
        )

        if result.returncode != 0:
            print(f"BirdNET error on {wav_file}: {result.stderr}")
            return []

        # Find JSON line in output
        for line in result.stdout.strip().split("\n"):
            line = line.strip()
            if line.startswith("["):
                try:
                    return json.loads(line)
                except json.JSONDecodeError:
                    pass

        print(f"BirdNET no JSON output for {wav_file}: {result.stdout}")
        return []

    except subprocess.TimeoutExpired:
        print(f"BirdNET timeout on {wav_file}")
        return []
    except Exception as e:
        print(f"BirdNET exception on {wav_file}: {e}")
        return []

# ── RMS helper ─────────────────────────────────────────────────────────────────
def get_rms(wav_file):
    """Get RMS amplitude of a WAV file using sox."""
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
        set_status("recording", "Recording 12 seconds from 4 microphones...", 10)

        result = subprocess.run(
            ["sudo", RECORD_BIN, rec_dir],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0:
            set_error(f"Recording failed: {result.stderr}")
            return

        wav_files = sorted(glob.glob(os.path.join(rec_dir, "*.wav")))
        if len(wav_files) < 4:
            set_error(f"Expected 4 WAV files, got {len(wav_files)}")
            return

        print(f"Recorded: {[os.path.basename(f) for f in wav_files]}")

        # ── Step 2: BirdNET analysis on each channel ─────────────────────
        set_status("analyzing", "Running BirdNET on all 4 channels...", 30)

        channel_results = {}
        all_detections = []
        best_detection = None
        best_confidence = 0.0

        for idx, wav_file in enumerate(wav_files):
            ch_name = f"ch{idx}"
            progress = 30 + int((idx + 1) / len(wav_files) * 40)
            set_status("analyzing", f"Analyzing channel {idx} ({os.path.basename(wav_file)})...", progress)

            detections = run_birdnet_on_file(wav_file, min_conf=0.1)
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

        # ── Step 3: Localization (amplitude-based fallback) ──────────────
        set_status("localizing", "Computing localization...", 80)

        rms_values = [channel_results[f"ch{i}"]["rms"] for i in range(4)]
        loudest = rms_values.index(max(rms_values))
        directions = ["North", "East", "South", "West"]

        localization = {
            "direction": directions[loudest] if loudest < 4 else "Unknown",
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

        # Save
        result_path = os.path.join(RESULTS_DIR, f"{timestamp}_result.json")
        with open(result_path, "w") as f:
            json.dump(final_result, f, indent=2)

        save_to_history(final_result)
        set_result(final_result)

        print(f"\nPipeline complete:")
        print(f"  Best: {final_result['species']} ({final_result['confidence']:.4f})")
        print(f"  Direction: {localization['direction']} (CH{loudest})")
        print(f"  Per-channel summary:")
        for i in range(4):
            ch = channel_results[f"ch{i}"]
            print(f"    CH{i}: {ch['top_species']} ({ch['top_confidence']:.4f}) RMS={ch['rms']:.6f}")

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

    return jsonify({
        "message": "Recording started",
        "status": "recording",
        "duration": 12,
    })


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
        "time": datetime.now().isoformat(),
    })


if __name__ == "__main__":
    print("BirdNET-Pi API Server")
    print(f"Recordings: {RECORDINGS_DIR}")
    print(f"Results: {RESULTS_DIR}")
    print(f"BirdNET Python: {BIRDNET_VENV_PYTHON}")
    print("Starting on port 5000...")
    app.run(host="0.0.0.0", port=5000, debug=False)
