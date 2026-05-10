export type StatusValue =
  | 'idle'
  | 'recording'
  | 'analyzing'
  | 'localizing'
  | 'done'
  | 'error';

export type StatusResponse = {
  status: StatusValue;
  message?: string;
  progress?: number;
};

export type Localization = {
  direction: string;
  direction_degrees: number;
  distance: string;
  loudest_channel: number;
  rms_values: number[];
};

export type Detection = {
  species: string;
  confidence: number;
  channel?: number;
  start_time?: string;
  end_time?: string;
};

export type ChannelResult = {
  file: string;
  rms: number;
  detections: Detection[];
  top_species: string;
  top_confidence: number;
};

export type ResultData = {
  species: string;
  confidence: number;
  top5: Detection[];
  analyzed_channel: number;
  localization: Localization;
  channel_results: Record<string, ChannelResult>;
  all_detections: Detection[];
  timestamp: string;
  wav_files: string[];
};

export type CalibrationData = {
  gains: number[];
  calibrated: boolean;
  raw_rms?: number[];
  reference_rms?: number;
  timestamp?: string;
};

export type MicTestResult = {
  raw_rms: number[];
  calibrated_rms: number[];
  current_gains: number[];
  calibrated: boolean;
};

export type DirectionalStepResult = {
  step: number;
  rms: number[];
  loudest_channel: number;
  expected_loudest: number;
  correct: boolean;
  message: string;
};

export type DirectionalComputeResult = {
  message: string;
  calibration: CalibrationData;
};

const DEFAULT_TIMEOUT_MS = 60000;

type RequestOpts = RequestInit & { timeoutMs?: number };

async function request<T>(baseUrl: string, path: string, opts?: RequestOpts): Promise<T> {
  if (!baseUrl) throw new Error('Pi address not configured. Set the IP in Settings.');

  const { timeoutMs = DEFAULT_TIMEOUT_MS, ...init } = opts ?? {};
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const url = `${baseUrl}${path}`;

  try {
    const res = await fetch(url, {
      ...init,
      signal: controller.signal,
      headers: {
        Accept: 'application/json',
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        ...(init.headers || {}),
      },
    });
    if (!res.ok) {
      let body = '';
      try {
        body = (await res.text()).slice(0, 300);
      } catch {
        // ignore body read failures
      }
      const detail = body ? ` - ${body}` : '';
      console.warn(`[api] ${init.method ?? 'GET'} ${url} -> ${res.status}${detail}`);
      throw new Error(`HTTP ${res.status}${detail}`);
    }
    return (await res.json()) as T;
  } catch (err: any) {
    if (err.name === 'AbortError') {
      throw new Error(`Request timed out after ${Math.round(timeoutMs / 1000)}s`);
    }
    if (err?.message?.startsWith('HTTP ')) throw err;
    console.warn(`[api] ${init.method ?? 'GET'} ${url} failed:`, err?.message ?? err);
    throw new Error(err?.message ?? 'Network error');
  } finally {
    clearTimeout(timer);
  }
}

export const api = {
  startRecording: (baseUrl: string) =>
    request<{ message: string; status: string; duration: number }>(baseUrl, '/record', { method: 'POST' }),

  status: (baseUrl: string) => request<StatusResponse>(baseUrl, '/status'),

  results: (baseUrl: string) => request<ResultData>(baseUrl, '/results'),

  history: (baseUrl: string, limit?: number) =>
    request<ResultData[]>(baseUrl, `/history${limit ? `?limit=${limit}` : ''}`),

  health: async (baseUrl: string) => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);
    try {
      const res = await fetch(`${baseUrl}/health`, { signal: controller.signal });
      return res.ok;
    } finally {
      clearTimeout(timer);
    }
  },

  testMicLevels: (baseUrl: string) =>
    request<MicTestResult>(baseUrl, '/calibrate/test', {
      method: 'POST',
      timeoutMs: 30000,
    }),

  startCalibration: (baseUrl: string) =>
    request<{ message: string }>(baseUrl, '/calibrate', { method: 'POST' }),

  getCalibration: (baseUrl: string) => request<CalibrationData>(baseUrl, '/calibration'),

  resetCalibration: (baseUrl: string) =>
    request<{ message: string; calibration: CalibrationData }>(baseUrl, '/calibration', {
      method: 'DELETE',
    }),

  setManualGains: (baseUrl: string, gains: number[]) =>
    request<{ message: string; calibration: CalibrationData }>(baseUrl, '/calibrate/manual', {
      method: 'POST',
      body: JSON.stringify({ gains }),
    }),

  // /calibrate/directional is synchronous: it blocks the HTTP response
  // for the full 5s record + a little processing. Give it a generous
  // explicit timeout so it can never be cut short by the global default.
  directionalStep: (baseUrl: string, step: number) =>
    request<DirectionalStepResult>(baseUrl, '/calibrate/directional', {
      method: 'POST',
      body: JSON.stringify({ step }),
      timeoutMs: 30000,
    }),

  directionalCompute: (baseUrl: string) =>
    request<DirectionalComputeResult>(baseUrl, '/calibrate/directional', {
      method: 'POST',
      body: JSON.stringify({ step: 'compute' }),
      timeoutMs: 15000,
    }),
};

export function toNumber(v: unknown): number | null {
  if (typeof v === 'number' && Number.isFinite(v)) return v;
  if (typeof v === 'string') {
    const n = Number(v);
    if (Number.isFinite(n)) return n;
  }
  return null;
}

/** Mic outward angles in MATH convention (CCW from East / +x). Matches bird_doa.py. */
export const MIC_ANGLES_MATH: [number, number, number] = [90, 330, 210];

export type AmplitudeDoaResult = {
  /** Math-convention degrees in [0, 360), or null if all mics are silent. */
  direction: number | null;
  /** [0, 1]: 1 = sharply pointed, 0 = isotropic / equal energy on all mics. */
  directionality: number;
};

/**
 * Energy-weighted vector sum on the unit circle. Mirrors `amplitude_doa.py`.
 * Use this when GCC-PHAT can't resolve direction (e.g. low sample rate or
 * tiny mic spacing).
 */
export function amplitudeDoa(
  rms: number[],
  angles: number[] = MIC_ANGLES_MATH,
): AmplitudeDoaResult {
  if (rms.length !== angles.length) return { direction: null, directionality: 0 };
  const weights = rms.map((r) => r * r);
  const total = weights.reduce((a, b) => a + b, 0);
  if (total < 1e-12) return { direction: null, directionality: 0 };
  let x = 0;
  let y = 0;
  weights.forEach((w, i) => {
    const rad = (angles[i] * Math.PI) / 180;
    x += w * Math.cos(rad);
    y += w * Math.sin(rad);
  });
  const direction = ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
  const directionality = Math.sqrt(x * x + y * y) / total;
  return { direction, directionality };
}

/** Convert math-convention degrees (CCW from East) to compass (CW from North). */
export function mathToCompass(mathDeg: number): number {
  return (((90 - mathDeg) % 360) + 360) % 360;
}

export function cardinalLabel(deg: number): string {
  const normalized = ((deg % 360) + 360) % 360;
  const dirs = [
    'North',
    'North-East',
    'East',
    'South-East',
    'South',
    'South-West',
    'West',
    'North-West',
  ];
  const idx = Math.round(normalized / 45) % 8;
  return dirs[idx];
}