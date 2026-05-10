// assets/test-data/test_scenarios.ts

export type TestDetection = {
  species: string;
  scientific: string;
  confidence: number;
  start_s: number;
  end_s: number;
  source_channel: number;
  doa_degrees: number | null;
  secondary_doa: number | null;
  direction: string;
};

export type TestScenario = {
  id: string;
  label: string;
  expected_direction: string;
  expected_doa: number;
  /** Per-channel RMS measured from each mic{i}.wav (linear amplitude, 0..1). */
  mic_rms: [number, number, number];
  detections: TestDetection[];
  channel_results: Record<
    string,
    {
      label: string;
      direction: number;
      num_detections: number;
      top_species: string;
      top_confidence: number;
    }
  >;
};

export const TEST_SCENARIOS: TestScenario[] = [
  {
    id: '0',
    label: 'Sound from CH0 (0° North)',
    expected_direction: 'North',
    expected_doa: 90,
    mic_rms: [0.002231, 0.001735, 0.001911],
    detections: [
      {
        species: 'Northern Cardinal',
        scientific: 'Cardinalis cardinalis',
        confidence: 0.7743,
        start_s: 3.0,
        end_s: 6.0,
        source_channel: 0,
        doa_degrees: 90.0,
        secondary_doa: 30.0,
        direction: 'North',
      },
      {
        species: 'Crissal Thrasher',
        scientific: 'Toxostoma crissale',
        confidence: 0.6618,
        start_s: 9.0,
        end_s: 12.0,
        source_channel: 1,
        doa_degrees: 30.0,
        secondary_doa: 90.0,
        direction: 'North-East',
      },
      {
        species: 'American Robin',
        scientific: 'Turdus migratorius',
        confidence: 0.3018,
        start_s: 0.0,
        end_s: 3.0,
        source_channel: 0,
        doa_degrees: 90.0,
        secondary_doa: 30.0,
        direction: 'North',
      },
      {
        species: 'Northern Cardinal',
        scientific: 'Cardinalis cardinalis',
        confidence: 0.2562,
        start_s: 6.0,
        end_s: 9.0,
        source_channel: 0,
        doa_degrees: 30.0,
        secondary_doa: 330.0,
        direction: 'North-East',
      },
    ],
    channel_results: {
      ch0: {
        label: 'Mic0 (0° North)',
        direction: 0,
        num_detections: 3,
        top_species: 'Northern Cardinal',
        top_confidence: 0.7743,
      },
      ch1: {
        label: 'Mic1 (120° SE)',
        direction: 120,
        num_detections: 1,
        top_species: 'Crissal Thrasher',
        top_confidence: 0.6618,
      },
      ch2: {
        label: 'Mic2 (240° SW)',
        direction: 240,
        num_detections: 0,
        top_species: 'No detection',
        top_confidence: 0,
      },
    },
  },
  {
    id: '1',
    label: 'Sound from CH1 (120° SE)',
    expected_direction: 'South-East',
    expected_doa: 330,
    mic_rms: [0.006252, 0.008293, 0.006120],
    detections: [
      {
        species: 'Sinaloa Wren',
        scientific: 'Thryophilus sinaloa',
        confidence: 0.2751,
        start_s: 0.0,
        end_s: 3.0,
        source_channel: 1,
        doa_degrees: 30.0,
        secondary_doa: 90.0,
        direction: 'North-East',
      },
    ],
    channel_results: {
      ch0: {
        label: 'Mic0 (0° North)',
        direction: 0,
        num_detections: 0,
        top_species: 'No detection',
        top_confidence: 0,
      },
      ch1: {
        label: 'Mic1 (120° SE)',
        direction: 120,
        num_detections: 1,
        top_species: 'Sinaloa Wren',
        top_confidence: 0.2751,
      },
      ch2: {
        label: 'Mic2 (240° SW)',
        direction: 240,
        num_detections: 0,
        top_species: 'No detection',
        top_confidence: 0,
      },
    },
  },
  {
    id: '2',
    label: 'Sound from CH2 (240° SW)',
    expected_direction: 'South-West',
    expected_doa: 210,
    mic_rms: [0.006316, 0.005136, 0.006777],
    detections: [
      {
        species: 'Northern Cardinal',
        scientific: 'Cardinalis cardinalis',
        confidence: 0.582,
        start_s: 0.0,
        end_s: 3.0,
        source_channel: 0,
        doa_degrees: 30.0,
        secondary_doa: null,
        direction: 'North-East',
      },
      {
        species: 'Northern Cardinal',
        scientific: 'Cardinalis cardinalis',
        confidence: 0.3023,
        start_s: 3.0,
        end_s: 6.0,
        source_channel: 1,
        doa_degrees: 30.0,
        secondary_doa: null,
        direction: 'North-East',
      },
    ],
    channel_results: {
      ch0: {
        label: 'Mic0 (0° North)',
        direction: 0,
        num_detections: 1,
        top_species: 'Northern Cardinal',
        top_confidence: 0.582,
      },
      ch1: {
        label: 'Mic1 (120° SE)',
        direction: 120,
        num_detections: 1,
        top_species: 'Northern Cardinal',
        top_confidence: 0.3023,
      },
      ch2: {
        label: 'Mic2 (240° SW)',
        direction: 240,
        num_detections: 0,
        top_species: 'No detection',
        top_confidence: 0,
      },
    },
  },
];
