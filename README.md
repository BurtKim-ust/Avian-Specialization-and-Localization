# bird_watcher
Cooper Union 2026 Senior Project
Mobile companion app for a senior project on bird detection and direction-of-arrival
(DOA) estimation. The app talks to a Raspberry Pi running BirdNET and a 3-mic array
over the local network. You tap Record, the Pi captures 12 seconds, runs BirdNET
on the loudest channel, computes a direction, and the app draws it on a compass.

The Pi side lives in `separate/` (Flask + Python). The app side is Expo Router.

## What it does

Most of the time you'll just hit the Localization button, wait for the recording,
and look at the result. There's also a History tab to scroll past detections, a
Tuning tab for calibrating per-mic gains, a Settings tab to point the app at a
different Pi, and a Test tab that replays bundled recordings so you can poke at
the UI without the hardware.

The Results screen shows two compasses stacked. The red needle is GCC-PHAT
(time-of-arrival) coming from `bird_doa.py`. The blue needle is amplitude-based
DOA — an energy-weighted vector sum of the mic levels — computed in the app from
the per-channel RMS the Pi already returns. With our current array (2 cm
equilateral, 18.6 kHz sample rate) GCC-PHAT doesn't have enough timing resolution
to be reliable, so the blue needle is usually the one to trust. See `separate/amplitude_doa.py`
for the equivalent Python and `test/run_local_doa.py` for an offline harness.

## Running the app

```bash
npm install
npx expo start
```

Go to Settings and put in the Pi's IP

## Running the Pi server

```bash
ssh banana@<pi-ip>
python3 /home/banana/birdnet/birdnet_server.py
```

The Pi's mic geometry is in two places: `separate/bird_doa.py` (math angles, used
by SRP-PHAT) and `birdnet_server.py:MIC_DIRS` (compass angles, used as a fallback
and by the channel-result labels). 
CH0 at 0° (North), CH1 at 120° (SE), CH2 at 240° (SW). 

## Repo layout

```
app/                    Expo Router screens
  (tabs)/               Tab screens — Home, History, Tuning, Settings, Test
  localization.tsx      Recording screen (the screen the Home button opens)
  results.tsx           Two-compass post-recording screen
  history/[id].tsx      Detail view for a past detection
contexts/               SettingsContext
services/api.ts         Fetch wrapper, types, helpers
assets/test-data/       Bundled scenarios for the Test tab
separate/               Pi-side Python (Flask server, bird_doa.py, amplitude_doa.py)
test/                   Recorded test data + offline DOA harness
```