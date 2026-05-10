#!/usr/bin/env python3
"""
BirdNET-Pi API Server
Mirrors birding.sh pipeline exactly:
  1. record_3ch → mic0.wav, mic1.wav, mic2.wav, mics.wav
  2. highpass_filter.py per channel → filt0.wav, filt1.wav, filt2.wav
  3. birdnet_analyzer.analyze per filtered channel → CSV results
  4. merge_birdnet.py → merged.csv
  5. bird_doa.py (reads filt0/1/2.wav internally) → doas.csv

Mic layout (matching bird_doa.py):
  - CH0: 0° (North)
  - CH1: 120° (South-East)
  - CH2: 240° (South-West)

Run:
  python3 birdnet_server.py
"""

import os
import json
import subprocess
import threading
import csv
from datetime import datetime
from flask import Flask, jsonify, request

app = Flask(__name__)

# ── Config ─────────────────────────────────────────────────────────────────────
BIRDNET_DIR     = "/home/banana/birdnet"
RECORD_BIN      = os.path.join(BIRDNET_DIR, "record_3ch")
VENV_PYTHON     = os.path.join(BIRDNET_DIR, ".venv/bin/python3.11")
SYSTEM_PYTHON   = "python3"
RECORDINGS_DIR  = os.path.join(BIRDNET_DIR, "new_recs")
RESULTS_DIR     = os.path.join(BIRDNET_DIR, "results")
HISTORY_FILE    = os.path.join(RESULTS_DIR, "history.json")
CALIBRATION_FILE = os.path.join(RESULTS_DIR, "calibration.json")

# Mic directions (compass convention, matching bird_doa.py)
MIC_LABELS = ["Mic0 (0° North)", "Mic1 (120° SE)", "Mic2 (240° SW)"]
MIC_DIRS = [0, 120, 240]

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

# ── CSV parsers ────────────────────────────────────────────────────────────────
def parse_birdnet_csv(csv_path):
    detections = []
    if not os.path.exists(csv_path):
        return detections
    try:
        with open(csv_path, 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                row_lower = {k.strip().lower(): v for k, v in row.items()}
                det = {
                    "species": row_lower.get("common name", row_lower.get("common_name", "Unknown")),
                    "scientific": row_lower.get("scientific name", row_lower.get("scientific_name", "")),
                    "confidence": float(row_lower.get("confidence", 0)),
                    "start_s": float(row_lower.get("start (s)", row_lower.get("start", 0))),
                    "end_s": float(row_lower.get("end (s)", row_lower.get("end", 0))),
                }
                detections.append(det)
    except Exception as e:
        print(f"  Error parsing {csv_path}: {e}")
    return detections

def parse_doa_csv(csv_path):
    results = []
    if not os.path.exists(csv_path):
        return results
    try:
        with open(csv_path, 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                best = row.get("best_doa", "").strip()
                sec = row.get("secondary_doa", "").strip()
                results.append({
                    "species": row.get("species", "Unknown"),
                    "best_doa": float(best) if best and best != "nan" else None,
                    "secondary_doa": float(sec) if sec and sec != "nan" else None,
                    "confidence": float(row.get("confidence", 0)),
                    "source_mic": int(row.get("source_mic", 0)),
                })
    except Exception as e:
        print(f"  Error parsing DOA CSV: {e}")
    return results

def parse_merged_csv(csv_path):
    """Parse merged CSV. Returns detections in CSV order (NOT sorted)."""
    detections = []
    if not os.path.exists(csv_path):
        return detections
    try:
        with open(csv_path, 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                row_clean = {k.strip(): v for k, v in row.items()}
                det = {
                    "species": row_clean.get("Common name", "Unknown"),
                    "scientific": row_clean.get("Scientific name", ""),
                    "confidence": float(row_clean.get("Confidence", 0)),
                    "start_s": float(row_clean.get("Start (s)", 0)),
                    "end_s": float(row_clean.get("End (s)", 0)),
                    "source_channel": int(row_clean.get("Source File Index", 0)),
                }
                detections.append(det)
    except Exception as e:
        print(f"  Error parsing merged CSV: {e}")
    # DO NOT sort here — must stay in CSV order for DOA index matching
    return detections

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

# ── Run command helper ─────────────────────────────────────────────────────────
def run_cmd(cmd, timeout=120, cwd=None):
    cwd = cwd or BIRDNET_DIR
    print(f"  Running: {' '.join(cmd)}")
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd
        )
        if result.returncode != 0:
            print(f"  Error: {result.stderr[:500]}")
        return result.returncode == 0, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        print(f"  Command timed out after {timeout}s")
        return False, "", "Timeout"
    except Exception as e:
        print(f"  Exception: {e}")
        return False, "", str(e)

# ── Pipeline (mirrors birding.sh) ─────────────────────────────────────────────
def run_pipeline():
    global calibration
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        with state_lock:
            state["current_timestamp"] = timestamp

        # File paths
        mic0_wav = os.path.join(RECORDINGS_DIR, "mic0.wav")
        mic1_wav = os.path.join(RECORDINGS_DIR, "mic1.wav")
        mic2_wav = os.path.join(RECORDINGS_DIR, "mic2.wav")
        mics_wav = os.path.join(RECORDINGS_DIR, "mics.wav")
        filt0_wav = os.path.join(RECORDINGS_DIR, "filt0.wav")
        filt1_wav = os.path.join(RECORDINGS_DIR, "filt1.wav")
        filt2_wav = os.path.join(RECORDINGS_DIR, "filt2.wav")
        merged_csv = os.path.join(RESULTS_DIR, "merged.csv")
        doas_csv = os.path.join(RESULTS_DIR, "doas.csv")

        # Clean up old results
        for f in [filt0_wav, filt1_wav, filt2_wav, merged_csv, doas_csv]:
            if os.path.exists(f):
                os.remove(f)
        for old_csv in ["filt0.BirdNET.results.csv", "filt1.BirdNET.results.csv", "filt2.BirdNET.results.csv"]:
            p = os.path.join(RESULTS_DIR, old_csv)
            if os.path.exists(p):
                os.remove(p)

        # ── Step 1: Record ────────────────────────────────────────────────
        # record_3ch saves: mic0.wav, mic1.wav, mic2.wav (mono) + mics.wav (interleaved)
        set_status("recording", "Recording 12 seconds from 3 microphones...", 5)
        ok, out, err = run_cmd(["sudo", RECORD_BIN, "12"], timeout=30)
        if not ok:
            set_error(f"Recording failed: {err}")
            return

        for f in [mic0_wav, mic1_wav, mic2_wav, mics_wav]:
            if not os.path.exists(f):
                set_error(f"Recording missing: {os.path.basename(f)}")
                return
        print(f"  Recorded: mic0.wav, mic1.wav, mic2.wav, mics.wav")

        # ── Step 2: High-pass filter per channel (like birding.sh) ────────
        set_status("analyzing", "Applying high-pass filter (950 Hz)...", 15)

        for mic_in, filt_out in [(mic0_wav, filt0_wav), (mic1_wav, filt1_wav), (mic2_wav, filt2_wav)]:
            ok, _, _ = run_cmd([
                SYSTEM_PYTHON, os.path.join(BIRDNET_DIR, "highpass_filter.py"),
                mic_in, filt_out
            ])
            if not ok or not os.path.exists(filt_out):
                print(f"  Filter failed for {filt_out}, copying raw")
                import shutil
                shutil.copy2(mic_in, filt_out)

        # ── Step 3: Measure RMS ───────────────────────────────────────────
        rms_values = []
        for filt_file in [filt0_wav, filt1_wav, filt2_wav]:
            rms = get_rms(filt_file)
            rms_values.append(rms)
            print(f"  {os.path.basename(filt_file)}: RMS={rms:.6f}")

        # ── Step 4: BirdNET analysis per filtered channel ─────────────────
        set_status("analyzing", "Running BirdNET on 3 channels...", 30)

        channel_results = {}
        for idx, filt_file in enumerate([filt0_wav, filt1_wav, filt2_wav]):
            progress = 30 + int((idx + 1) / 3 * 30)
            set_status("analyzing", f"BirdNET analyzing {MIC_LABELS[idx]}...", progress)

            # BirdNET names output based on input filename: filt0.BirdNET.results.csv
            csv_path = os.path.join(RESULTS_DIR, f"filt{idx}.BirdNET.results.csv")

            ok, out, err = run_cmd([
                VENV_PYTHON, "-m", "birdnet_analyzer.analyze",
                filt_file, "--output", RESULTS_DIR + "/", "--rtype", "csv"
            ], timeout=60)

            dets = parse_birdnet_csv(csv_path)
            channel_results[f"ch{idx}"] = {
                "file": os.path.basename(filt_file),
                "label": MIC_LABELS[idx],
                "direction": MIC_DIRS[idx],
                "rms": round(rms_values[idx], 6),
                "num_detections": len(dets),
                "top_species": dets[0]["species"] if dets else "No detection",
                "top_confidence": dets[0]["confidence"] if dets else 0.0,
                "detections": dets[:5],
            }

            print(f"  {MIC_LABELS[idx]}: {len(dets)} detections")
            for d in dets[:3]:
                print(f"    {d['species']}: {d['confidence']:.4f}")

        # ── Step 5: Merge results (like birding.sh) ───────────────────────
        set_status("analyzing", "Merging detections...", 65)

        filt0_csv = os.path.join(RESULTS_DIR, "filt0.BirdNET.results.csv")
        filt1_csv = os.path.join(RESULTS_DIR, "filt1.BirdNET.results.csv")
        filt2_csv = os.path.join(RESULTS_DIR, "filt2.BirdNET.results.csv")

        run_cmd([
            SYSTEM_PYTHON, os.path.join(BIRDNET_DIR, "merge_birdnet.py"),
            filt0_csv, filt1_csv, filt2_csv,
            "-o", merged_csv
        ])

        merged = parse_merged_csv(merged_csv)

        print(f"\n  Merged: {len(merged)} detections")
        for i, d in enumerate(merged[:5]):
            print(f"    {i+1}. {d['species']}: {d['confidence']:.4f} (CH{d.get('source_channel', '?')})")

        # ── Step 6: DOA estimation (bird_doa.py reads filt0/1/2.wav internally) ──
        set_status("localizing", "Computing direction of arrival...", 80)

        run_cmd([
            SYSTEM_PYTHON, os.path.join(BIRDNET_DIR, "bird_doa.py"),
            mics_wav, merged_csv, doas_csv
        ], timeout=120)

        doa_results = parse_doa_csv(doas_csv)
        print(f"  DOA results: {len(doa_results)} entries")
        for doa in doa_results:
            print(f"    {doa['species']}: {doa['best_doa']}° (source_mic={doa['source_mic']})")

        # ── Step 7: Match DOA to detections (by index — same order) ───────
        for i, det in enumerate(merged):
            if i < len(doa_results):
                doa = doa_results[i]
                if doa["best_doa"] is not None:
                    compass_deg = (90 - doa["best_doa"]) % 360
                    det["doa_degrees"] = round(compass_deg, 2)
                    det["secondary_doa"] = round((90 - doa["secondary_doa"]) % 360, 2) if doa["secondary_doa"] is not None else None
                    det["source_mic"] = doa["source_mic"]
                    dirs = ["North", "North-East", "East", "South-East",
                            "South", "South-West", "West", "North-West"]
                    det["direction"] = dirs[int(round(compass_deg / 45)) % 8]
                    print(f"    Matched: {det['species']} → {compass_deg}° ({det['direction']})")
                else:
                    det["doa_degrees"] = None
                    det["direction"] = "Unknown"
            else:
                det["doa_degrees"] = None
                det["direction"] = "Unknown"

        # ── Step 8: Sort by confidence and compile results ────────────────
        merged.sort(key=lambda x: x["confidence"], reverse=True)
        top5 = merged[:5]

        best_det = top5[0] if top5 else None
        if best_det and best_det.get("doa_degrees") is not None:
            dirs = ["North", "North-East", "East", "South-East",
                    "South", "South-West", "West", "North-West"]
            localization = {
                "direction_degrees": best_det["doa_degrees"],
                "direction": dirs[int(round(best_det["doa_degrees"] / 45)) % 8],
                "secondary_doa": best_det.get("secondary_doa"),
                "loudest_channel": int(rms_values.index(max(rms_values))),
                "source_channel": best_det.get("source_channel"),
                "rms_values": [round(r, 6) for r in rms_values],
                "distance": "nearby" if max(rms_values) > 0.05 else "far",
            }
        else:
            loudest = int(rms_values.index(max(rms_values)))
            dirs = ["North", "North-East", "East", "South-East",
                    "South", "South-West", "West", "North-West"]
            localization = {
                "direction_degrees": MIC_DIRS[loudest],
                "direction": dirs[int(round(MIC_DIRS[loudest] / 45)) % 8],
                "loudest_channel": loudest,
                "rms_values": [round(r, 6) for r in rms_values],
                "distance": "nearby" if max(rms_values) > 0.05 else "far",
            }

        final_result = {
            "timestamp": timestamp,
            "species": top5[0]["species"] if top5 else "No bird detected",
            "confidence": round(top5[0]["confidence"], 4) if top5 else 0.0,
            "top5": top5,
            "analyzed_channels": 3,
            "channel_results": channel_results,
            "all_detections": merged,
            "localization": localization,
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
        print(f"{'='*50}")

    except Exception as e:
        set_error(str(e))
        print(f"Pipeline error: {e}")
        import traceback
        traceback.print_exc()


# ── Calibration endpoints ──────────────────────────────────────────────────────
def run_calibration_step(step):
    """Record 5s and measure RMS per channel."""
    ok, out, err = run_cmd(["sudo", RECORD_BIN, "5"], timeout=15)
    if not ok:
        raise RuntimeError(f"Recording failed: {err}")

    mic_files = [
        os.path.join(RECORDINGS_DIR, f"mic{ch}.wav") for ch in range(3)
    ]
    rms_values = [get_rms(f) for f in mic_files]
    return rms_values


@app.route("/calibrate/directional", methods=["POST"])
def directional_calibration():
    global calibration
    data = request.get_json() or {}
    step = data.get("step")

    cal_store_file = os.path.join(RESULTS_DIR, "directional_cal_temp.json")

    if step in [0, 1, 2]:
        try:
            print(f"\nDirectional cal step {step}: sound from {MIC_LABELS[step]}")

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
                "step": step, "rms": rms_values,
                "loudest_channel": loudest, "expected_loudest": step,
                "correct": correct,
                "message": f"CH{loudest} was loudest" + (" ✓" if correct else f" (expected CH{step})"),
                "mic_labels": MIC_LABELS,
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

        own_rms = [cal_temp[f"step{i}"]["rms"][i] for i in range(3)]
        max_own = max(own_rms)
        if max_own < 1e-10:
            return jsonify({"error": "Signal too weak"}), 400

        gains = [round(max_own / (r + 1e-10), 4) for r in own_rms]
        calibration = {
            "gains": gains, "calibrated": True, "method": "directional",
            "own_rms": [round(r, 6) for r in own_rms],
            "timestamp": datetime.now().isoformat(),
        }
        save_calibration(calibration)
        if os.path.exists(cal_store_file):
            os.remove(cal_store_file)

        return jsonify({"message": "Calibration complete", "calibration": calibration})
    else:
        return jsonify({"error": "Send step 0, 1, 2, or 'compute'"}), 400


@app.route("/calibrate/test", methods=["POST"])
def test_mic_levels():
    try:
        rms_values = run_calibration_step(-1)
        cal_gains = calibration.get("gains", [1.0, 1.0, 1.0])
        calibrated_rms = [round(r * cal_gains[i], 6) for i, r in enumerate(rms_values)]
        return jsonify({
            "raw_rms": [round(r, 6) for r in rms_values],
            "calibrated_rms": calibrated_rms,
            "current_gains": cal_gains,
            "calibrated": calibration.get("calibrated", False),
            "mic_labels": MIC_LABELS,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── Standard endpoints ─────────────────────────────────────────────────────────

@app.route("/record", methods=["POST"])
def start_recording():
    with state_lock:
        if state["status"] in ("recording", "analyzing", "localizing"):
            return jsonify({"error": "Already in progress", "status": state["status"]}), 409
    thread = threading.Thread(target=run_pipeline, daemon=True)
    thread.start()
    return jsonify({"message": "Recording started", "status": "recording", "duration": 12})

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
        "calibrated": True, "manual": True, "timestamp": datetime.now().isoformat(),
    }
    save_calibration(calibration)
    return jsonify({"message": "Saved", "calibration": calibration})

@app.route("/status", methods=["GET"])
def get_status():
    with state_lock:
        return jsonify({
            "status": state["status"], "message": state["message"],
            "progress": state["progress"], "timestamp": state["current_timestamp"],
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
        "calibrated": calibration.get("calibrated", False),
        "mic_labels": MIC_LABELS,
        "mic_directions": MIC_DIRS,
        "time": datetime.now().isoformat(),
    })


if __name__ == "__main__":
    print("BirdNET-Pi API Server (Anna's pipeline)")
    print(f"Record bin: {RECORD_BIN}")
    print(f"BirdNET venv: {VENV_PYTHON}")
    print(f"Recordings: {RECORDINGS_DIR}")
    print(f"Results: {RESULTS_DIR}")
    print(f"Mic layout: {MIC_LABELS}")
    print(f"Calibration: {calibration}")
    print("Starting on port 5000...")
    app.run(host="0.0.0.0", port=5000, debug=False)