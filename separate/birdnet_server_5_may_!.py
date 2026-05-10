#!/usr/bin/env python3
"""
BirdNET-Pi API Server
Uses official 'birdnet' package + GCC-PHAT localization.

Files needed in same directory:
  - tf_patch.py
  - localization.py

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
from flask import Flask, jsonify, request

app = Flask(__name__)

# ── Config ─────────────────────────────────────────────────────────────────────
RECORD_BIN      = "/home/banana/BirdNET-Pi/record_mics_4ch"
RECORDINGS_DIR  = "/home/banana/BirdSongs/Recordings"
RESULTS_DIR     = "/home/banana/BirdSongs/Results"
HISTORY_FILE    = os.path.join(RESULTS_DIR, "history.json")

LATITUDE  = 40.7178
LONGITUDE = -74.0431

# ── Load BirdNET models at startup ─────────────────────────────────────────────
import birdnet
from localization import estimate_doa

print("Loading BirdNET models...")
acoustic_model = birdnet.load("acoustic", "2.4", "tf")
geo_model = birdnet.load("geo", "2.4", "tf")

# Get local species list
week = dt.datetime.now().isocalendar()[1]
local_preds = geo_model.predict(LATITUDE, LONGITUDE, week=week)
LOCAL_SPECIES = local_preds.to_dataframe()['species_name'].tolist()
print(f"BirdNET loaded. {len(LOCAL_SPECIES)} local species for week {week}.")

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
            custom_species_list=LOCAL_SPECIES,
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
        set_status("analyzing", "Measuring mic levels...", 25)

        rms_values = []
        for wav_file in wav_files:
            rms = get_rms(wav_file)
            rms_values.append(rms)
            print(f"  {os.path.basename(wav_file)}: RMS={rms:.6f}")

        loudest = rms_values.index(max(rms_values))
        loudest_file = wav_files[loudest]
        print(f"  Loudest: CH{loudest} ({os.path.basename(loudest_file)})")

        # ── Step 3: BirdNET on loudest channel ────────────────────────────
        set_status("analyzing", f"Running BirdNET on CH{loudest} (loudest)...", 40)

        detections = analyze_wav(loudest_file, min_conf=0.01)
        top5 = detections[:5]

        print(f"\n  Top 5 detections from CH{loudest}:")
        for i, d in enumerate(top5):
            print(f"    {i+1}. {d['species']}: {d['confidence']:.4f}")

        # ── Step 4: GCC-PHAT Localization using mics 0, 1, 2 ─────────────
        set_status("localizing", "Computing direction of arrival (GCC-PHAT)...", 70)

        # Find mic0, mic1, mic2 files
        mic_files = {}
        for wav_file in wav_files:
            basename = os.path.basename(wav_file)
            for i in range(3):
                if f"mic{i}" in basename:
                    mic_files[i] = wav_file

        if len(mic_files) >= 3:
            try:
                localization = estimate_doa(
                    mic_files[0], mic_files[1], mic_files[2]
                )
                # Add distance estimate from RMS
                localization["distance"] = "nearby" if max(rms_values) > 0.05 else "far"
                localization["rms_values"] = [round(r, 6) for r in rms_values]
                print(f"\n  DOA: {localization['direction_degrees']}° ({localization['direction']})")
            except Exception as e:
                print(f"  Localization error: {e}")
                import traceback
                traceback.print_exc()
                localization = {
                    "direction_degrees": loudest * 120,
                    "direction": ["North", "South-West", "South-East"][loudest] if loudest < 3 else "Unknown",
                    "distance": "nearby" if max(rms_values) > 0.05 else "far",
                    "loudest_channel": loudest,
                    "rms_values": [round(r, 6) for r in rms_values],
                    "error": str(e),
                }
        else:
            print(f"  Not enough mic files for localization (found {len(mic_files)})")
            localization = {
                "direction_degrees": 0,
                "direction": "Unknown",
                "distance": "far",
                "loudest_channel": loudest,
                "rms_values": [round(r, 6) for r in rms_values],
            }

        # ── Step 5: Compile results ──────────────────────────────────────
        set_status("done", "Analysis complete", 95)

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
        print(f"  Species: {final_result['species']} ({final_result['confidence']:.4f})")
        print(f"  Direction: {localization.get('direction_degrees', '?')}° ({localization.get('direction', '?')})")
        print(f"  Analyzed: CH{loudest}")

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
        "local_species": len(LOCAL_SPECIES),
        "time": datetime.now().isoformat(),
    })


if __name__ == "__main__":
    print("BirdNET-Pi API Server")
    print(f"Location: {LATITUDE}, {LONGITUDE}")
    print(f"Local species: {len(LOCAL_SPECIES)}")
    print(f"Recordings: {RECORDINGS_DIR}")
    print(f"Results: {RESULTS_DIR}")
    print("Starting on port 5000...")
    app.run(host="0.0.0.0", port=5000, debug=False)
