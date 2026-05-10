#!/usr/bin/env python3
"""
BirdNET-Pi API Server
With mic calibration support and GCC-PHAT localization.

Endpoints:
  POST /record                - Record + analyze + localize
  GET  /status                - Poll progress
  GET  /results               - Latest result
  GET  /history               - Past results
  POST /calibrate             - Record calibration sample (place sound equidistant from all mics)
  GET  /calibration           - View current calibration
  DELETE /calibration         - Reset calibration to defaults
  POST /calibrate/manual      - Set gains manually: {"gains": [1.0, 1.2, 0.9]}
  POST /calibrate/test        - 3s test, returns raw + calibrated RMS per channel
  POST /calibrate/directional - Step-by-step per-mic calibration:
                                  {"step": 0|1|2}    -> records 5s, returns RMS + check
                                  {"step": "compute"} -> applies gains from the 3 step recordings
  GET  /health                - Health check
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
CALIBRATION_FILE = os.path.join(RESULTS_DIR, "calibration.json")

LATITUDE  = 40.7178
LONGITUDE = -74.0431

# ── Load BirdNET models ───────────────────────────────────────────────────────
import birdnet
from localization import estimate_doa, compute_calibration, measure_rms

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
print(f"Calibration: gains={calibration['gains']}, calibrated={calibration.get('calibrated', False)}")

# Directional calibration: stores RMS arrays per step (0/1/2). Reset on compute.
# CHANNEL_DIRECTIONS maps channel index -> (label, degrees). Used for messages.
directional_recordings = [None, None, None]
CHANNEL_DIRECTIONS = {
    0: ("North", 0),
    1: ("South-West", 240),
    2: ("South-East", 120),
}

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

# ── Record helper ──────────────────────────────────────────────────────────────
def do_recording(rec_dir, duration=12):
    """Run the recording binary. Returns list of WAV paths or raises."""
    os.makedirs(rec_dir, exist_ok=True)
    result = subprocess.run(
        ["sudo", RECORD_BIN, str(duration)],
        capture_output=True, text=True, timeout=duration + 15,
        cwd=rec_dir
    )
    if result.returncode != 0:
        raise RuntimeError(f"Recording failed: {result.stderr}")

    wav_files = sorted(glob.glob(os.path.join(rec_dir, "mic*.wav")))
    if not wav_files:
        wav_files = sorted(glob.glob(os.path.join(rec_dir, "*.wav")))
    if not wav_files:
        raise RuntimeError("No WAV files found after recording")

    return wav_files

# ── Find mic files ─────────────────────────────────────────────────────────────
def find_mic_files(wav_files):
    """Extract mic0, mic1, mic2 from a list of WAV paths."""
    mic_files = {}
    for wav_file in wav_files:
        basename = os.path.basename(wav_file)
        for i in range(3):
            if f"mic{i}" in basename:
                mic_files[i] = wav_file
    return mic_files

# ── Pipeline ───────────────────────────────────────────────────────────────────
def run_pipeline():
    global calibration
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        with state_lock:
            state["current_timestamp"] = timestamp

        rec_dir = os.path.join(RECORDINGS_DIR, timestamp)

        # ── Step 1: Record ────────────────────────────────────────────────
        set_status("recording", "Recording 12 seconds from microphones...", 10)
        wav_files = do_recording(rec_dir, 12)
        print(f"Recorded: {[os.path.basename(f) for f in wav_files]}")

        # ── Step 2: Measure RMS ───────────────────────────────────────────
        set_status("analyzing", "Measuring mic levels...", 25)

        rms_values = []
        for wav_file in wav_files:
            rms = get_rms(wav_file)
            rms_values.append(rms)
            print(f"  {os.path.basename(wav_file)}: RMS={rms:.6f}")

        # Apply calibration to find true loudest
        cal_gains = calibration.get("gains", [1.0, 1.0, 1.0])
        calibrated_rms = [rms * cal_gains[i] if i < len(cal_gains) else rms
                          for i, rms in enumerate(rms_values)]
        loudest = calibrated_rms.index(max(calibrated_rms))
        loudest_file = wav_files[loudest]
        print(f"  Loudest (calibrated): CH{loudest}")

        # ── Step 3: BirdNET on loudest channel ────────────────────────────
        set_status("analyzing", f"Running BirdNET on CH{loudest}...", 40)

        detections = analyze_wav(loudest_file, min_conf=0.01)
        top5 = detections[:5]

        print(f"\n  Top 5 detections from CH{loudest}:")
        for i, d in enumerate(top5):
            print(f"    {i+1}. {d['species']}: {d['confidence']:.4f}")

        # ── Step 4: GCC-PHAT Localization ─────────────────────────────────
        set_status("localizing", "Computing direction (GCC-PHAT)...", 70)

        mic_files = find_mic_files(wav_files)

        if len(mic_files) >= 3:
            try:
                localization = estimate_doa(
                    mic_files[0], mic_files[1], mic_files[2],
                    cal_gains=cal_gains if calibration.get("calibrated") else None
                )
                localization["distance"] = "nearby" if max(rms_values) > 0.05 else "far"
                localization["rms_values"] = [round(r, 6) for r in rms_values]
            except Exception as e:
                print(f"  Localization error: {e}")
                import traceback
                traceback.print_exc()
                localization = {
                    "direction_degrees": 0,
                    "direction": "Unknown",
                    "distance": "far",
                    "loudest_channel": loudest,
                    "rms_values": [round(r, 6) for r in rms_values],
                    "error": str(e),
                }
        else:
            localization = {
                "direction_degrees": 0,
                "direction": "Unknown",
                "distance": "far",
                "loudest_channel": loudest,
                "rms_values": [round(r, 6) for r in rms_values],
            }

        # ── Step 5: Compile results ──────────────────────────────────────
        channel_results = {}
        for i, wav_file in enumerate(wav_files):
            channel_results[f"ch{i}"] = {
                "file": os.path.basename(wav_file),
                "rms": round(rms_values[i], 6),
                "calibrated_rms": round(calibrated_rms[i], 6) if i < len(calibrated_rms) else 0,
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
            "calibration_applied": calibration.get("calibrated", False),
        }

        result_path = os.path.join(RESULTS_DIR, f"{timestamp}_result.json")
        with open(result_path, "w") as f:
            json.dump(final_result, f, indent=2)

        save_to_history(final_result)
        set_result(final_result)

        print(f"\nPipeline complete:")
        print(f"  Species: {final_result['species']} ({final_result['confidence']:.4f})")
        print(f"  Direction: {localization.get('direction_degrees', '?')}° ({localization.get('direction', '?')})")

    except Exception as e:
        set_error(str(e))
        print(f"Pipeline error: {e}")
        import traceback
        traceback.print_exc()


# ── Calibration pipeline ──────────────────────────────────────────────────────
def run_calibration():
    global calibration
    try:
        set_status("recording", "Recording calibration sample (5 seconds)...", 20)

        cal_dir = os.path.join(RECORDINGS_DIR, "calibration_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
        wav_files = do_recording(cal_dir, 5)

        print(f"Calibration recorded: {[os.path.basename(f) for f in wav_files]}")

        set_status("analyzing", "Computing calibration gains...", 60)

        mic_files = find_mic_files(wav_files)

        if len(mic_files) < 3:
            set_error("Need at least 3 mic files for calibration")
            return

        cal_result = compute_calibration(mic_files[0], mic_files[1], mic_files[2])

        calibration = {
            "gains": cal_result["gains"],
            "raw_rms": cal_result["raw_rms"],
            "reference_rms": cal_result.get("reference_rms", 0),
            "calibrated": True,
            "timestamp": datetime.now().isoformat(),
        }

        save_calibration(calibration)

        print(f"\nCalibration complete:")
        print(f"  Raw RMS:  {cal_result['raw_rms']}")
        print(f"  Gains:    {cal_result['gains']}")

        set_result({
            "calibration": calibration,
            "message": "Calibration complete",
        })

    except Exception as e:
        set_error(f"Calibration failed: {str(e)}")
        print(f"Calibration error: {e}")
        import traceback
        traceback.print_exc()


# ── API Endpoints ──────────────────────────────────────────────────────────────

@app.route("/record", methods=["POST"])
def start_recording():
    with state_lock:
        if state["status"] in ("recording", "analyzing", "localizing"):
            return jsonify({"error": "Already in progress", "status": state["status"]}), 409

    thread = threading.Thread(target=run_pipeline, daemon=True)
    thread.start()
    return jsonify({"message": "Recording started", "status": "recording", "duration": 12})


@app.route("/calibrate", methods=["POST"])
def start_calibration():
    with state_lock:
        if state["status"] in ("recording", "analyzing", "localizing"):
            return jsonify({"error": "Already in progress", "status": state["status"]}), 409

    thread = threading.Thread(target=run_calibration, daemon=True)
    thread.start()
    return jsonify({"message": "Calibration started. Play a steady tone equidistant from all mics.", "status": "recording"})


@app.route("/calibration", methods=["GET"])
def get_calibration():
    return jsonify(calibration)


@app.route("/calibration", methods=["DELETE"])
def reset_calibration():
    global calibration
    calibration = {"gains": [1.0, 1.0, 1.0], "calibrated": False}
    save_calibration(calibration)
    return jsonify({"message": "Calibration reset to defaults", "calibration": calibration})


@app.route("/calibrate/manual", methods=["POST"])
def manual_calibration():
    global calibration
    data = request.get_json()
    if not data or "gains" not in data:
        return jsonify({"error": "Send {\"gains\": [g0, g1, g2]}"}), 400

    gains = data["gains"]
    if not isinstance(gains, list) or len(gains) < 3:
        return jsonify({"error": "Need 3 gain values"}), 400

    calibration = {
        "gains": [round(float(g), 4) for g in gains[:3]],
        "calibrated": True,
        "manual": True,
        "timestamp": datetime.now().isoformat(),
    }
    save_calibration(calibration)
    return jsonify({"message": "Manual calibration saved", "calibration": calibration})


@app.route("/calibrate/directional", methods=["POST"])
def directional_calibration():
    """Step-by-step per-mic calibration.

    Body: {"step": 0|1|2} records 5s and reports which mic was loudest.
    Body: {"step": "compute"} computes gains so each mic's self-direction
          recording produces the same RMS, then saves them.
    """
    global calibration, directional_recordings
    data = request.get_json(silent=True) or {}
    step = data.get("step")

    # ── Compute gains from the 3 stored step recordings ─────────────────────
    if step == "compute":
        if any(r is None for r in directional_recordings):
            done = [i for i, r in enumerate(directional_recordings) if r is not None]
            return jsonify({
                "error": "Need to record all 3 mic directions first",
                "completed_steps": done,
            }), 400

        # self_rms[i] = RMS at mic i when sound came from mic i's direction
        self_rms = [directional_recordings[i][i] for i in range(3)]

        if min(self_rms) <= 0:
            return jsonify({
                "error": "Invalid RMS values (zero or negative)",
                "self_rms": self_rms,
            }), 400

        # Use mean self-RMS as reference; gain = reference / raw_self_rms.
        # This keeps gains roughly centered around 1.0 instead of always >=1
        # (max-reference) or always <=1 (min-reference).
        reference = sum(self_rms) / 3.0
        gains = [round(reference / r, 4) for r in self_rms]

        calibration = {
            "gains": gains,
            "calibrated": True,
            "directional": True,
            "self_rms": [round(r, 6) for r in self_rms],
            "step_recordings": [
                [round(v, 6) for v in row] for row in directional_recordings
            ],
            "timestamp": datetime.now().isoformat(),
        }
        save_calibration(calibration)

        # Reset so the user can redo a directional calibration cleanly.
        directional_recordings = [None, None, None]

        return jsonify({
            "message": "Directional calibration complete",
            "calibration": calibration,
        })

    # ── Otherwise expect step 0/1/2 and record 5 seconds ────────────────────
    if not isinstance(step, int) or step not in (0, 1, 2):
        return jsonify({"error": 'step must be 0, 1, 2, or "compute"'}), 400

    with state_lock:
        if state["status"] in ("recording", "analyzing", "localizing"):
            return jsonify({"error": "Already in progress", "status": state["status"]}), 409

    try:
        dir_label, dir_deg = CHANNEL_DIRECTIONS[step]
        set_status("recording", f"Recording 5s for CH{step} ({dir_label})...", 30)

        rec_dir = os.path.join(
            RECORDINGS_DIR,
            f"directional_step{step}_" + datetime.now().strftime("%Y%m%d_%H%M%S"),
        )
        wav_files = do_recording(rec_dir, 5)

        mic_files = find_mic_files(wav_files)
        if len(mic_files) < 3:
            set_status("idle", "", 0)
            return jsonify({
                "error": f"Need 3 mic files, got {len(mic_files)}",
                "files": [os.path.basename(f) for f in wav_files],
            }), 500

        rms = [round(get_rms(mic_files[i]), 6) for i in range(3)]
        directional_recordings[step] = rms

        loudest = rms.index(max(rms))
        correct = (loudest == step)
        message = (
            f"CH{loudest} was loudest ✓"
            if correct
            else f"Expected CH{step} ({dir_label}) loudest, but CH{loudest} was loudest"
        )

        set_status("idle", "", 0)

        return jsonify({
            "step": step,
            "rms": rms,
            "loudest_channel": loudest,
            "expected_loudest": step,
            "correct": correct,
            "message": message,
        })

    except Exception as e:
        set_status("idle", "", 0)
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/calibrate/test", methods=["POST"])
def test_mic_levels():
    """Quick 3-second recording to show current mic levels without saving calibration."""
    with state_lock:
        if state["status"] in ("recording", "analyzing", "localizing"):
            return jsonify({"error": "Already in progress"}), 409

    try:
        set_status("recording", "Testing mic levels (3 seconds)...", 30)

        test_dir = os.path.join(RECORDINGS_DIR, "mic_test_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
        wav_files = do_recording(test_dir, 3)

        rms_values = []
        for wav_file in wav_files:
            rms = get_rms(wav_file)
            rms_values.append(round(rms, 6))

        cal_gains = calibration.get("gains", [1.0, 1.0, 1.0])
        calibrated_rms = [round(rms * cal_gains[i], 6) if i < len(cal_gains) else rms
                          for i, rms in enumerate(rms_values)]

        set_status("idle", "", 0)

        return jsonify({
            "raw_rms": rms_values,
            "calibrated_rms": calibrated_rms,
            "current_gains": cal_gains,
            "calibrated": calibration.get("calibrated", False),
            "files": [os.path.basename(f) for f in wav_files],
        })

    except Exception as e:
        set_status("idle", "", 0)
        return jsonify({"error": str(e)}), 500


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
        "calibrated": calibration.get("calibrated", False),
        "time": datetime.now().isoformat(),
    })


if __name__ == "__main__":
    print("BirdNET-Pi API Server")
    print(f"Location: {LATITUDE}, {LONGITUDE}")
    print(f"Local species: {len(LOCAL_SPECIES)}")
    print(f"Calibration: {calibration}")
    print("Starting on port 5000...")
    app.run(host="0.0.0.0", port=5000, debug=False)
