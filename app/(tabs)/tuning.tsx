import { Ionicons } from '@expo/vector-icons';
import { useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  ScrollView,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { useSettings } from '@/contexts/SettingsContext';
import {
  api,
  CalibrationData,
  DirectionalStepResult,
  MicTestResult,
} from '@/services/api';

const CHANNELS = [
  { idx: 0, label: 'CH0', dirText: 'North', dirShort: '0° North', degrees: 0 },
  { idx: 1, label: 'CH1', dirText: 'South-East', dirShort: '120° SE', degrees: 120 },
  { idx: 2, label: 'CH2', dirText: 'South-West', dirShort: '240° SW', degrees: 240 },
];

const DEFAULT_GAINS = [1, 1, 1];

function formatGain(g: number): string {
  return `${g.toFixed(2)}x`;
}

function loudestIdx(values: number[] | undefined): number {
  if (!values || values.length === 0) return -1;
  let max = -Infinity;
  let idx = -1;
  values.forEach((v, i) => {
    if (v > max) {
      max = v;
      idx = i;
    }
  });
  return idx;
}

export default function TuningScreen() {
  const { baseUrl, loaded } = useSettings();

  const [calibration, setCalibration] = useState<CalibrationData | null>(null);
  const [calibLoading, setCalibLoading] = useState(false);
  const [calibError, setCalibError] = useState<string | null>(null);

  const [stepResults, setStepResults] = useState<(DirectionalStepResult | null)[]>([
    null,
    null,
    null,
  ]);
  const [recordingStep, setRecordingStep] = useState<number | null>(null);
  const [computing, setComputing] = useState(false);
  const [gainsBefore, setGainsBefore] = useState<number[] | null>(null);

  const [test, setTest] = useState<MicTestResult | null>(null);
  const [testing, setTesting] = useState(false);

  const [resetting, setResetting] = useState(false);

  const loadCalibration = useCallback(async () => {
    if (!baseUrl) {
      setCalibError('Pi address not set. Configure it in Settings.');
      setCalibration(null);
      return;
    }
    setCalibError(null);
    try {
      const c = await api.getCalibration(baseUrl);
      setCalibration(c);
    } catch (err: any) {
      setCalibError(err?.message ?? 'Failed to load calibration');
    }
  }, [baseUrl]);

  useFocusEffect(
    useCallback(() => {
      if (!loaded) return;
      setCalibLoading(true);
      loadCalibration().finally(() => setCalibLoading(false));
    }, [loaded, loadCalibration]),
  );

  const recordStep = async (step: number) => {
    if (!baseUrl) {
      Alert.alert('No Pi', 'Set the Pi IP in Settings first.');
      return;
    }
    setRecordingStep(step);
    try {
      const r = await api.directionalStep(baseUrl, step);
      setStepResults((prev) => {
        const next = [...prev];
        next[step] = r;
        return next;
      });
    } catch (err: any) {
      Alert.alert('Recording failed', err?.message ?? 'Could not reach the Pi.');
    } finally {
      setRecordingStep(null);
    }
  };

  const allStepsDone = stepResults.every((r) => r != null);

  const applyCalibration = async () => {
    if (!baseUrl || !allStepsDone) return;
    setComputing(true);
    setGainsBefore(calibration?.gains ?? DEFAULT_GAINS);
    try {
      const r = await api.directionalCompute(baseUrl);
      setCalibration(r.calibration);
      Alert.alert('Calibration applied', r.message ?? 'Gains updated.');
    } catch (err: any) {
      Alert.alert('Compute failed', err?.message ?? 'Unknown error');
    } finally {
      setComputing(false);
    }
  };

  const runTest = async () => {
    if (!baseUrl) {
      Alert.alert('No Pi', 'Set the Pi IP in Settings first.');
      return;
    }
    setTesting(true);
    try {
      setTest(await api.testMicLevels(baseUrl));
    } catch (err: any) {
      Alert.alert('Test failed', err?.message ?? 'Could not reach the Pi.');
    } finally {
      setTesting(false);
    }
  };

  const confirmReset = () => {
    Alert.alert(
      'Reset calibration?',
      'All channel gains will return to 1.00x and step results will be cleared.',
      [
        { text: 'Cancel', style: 'cancel' },
        { text: 'Reset', style: 'destructive', onPress: doReset },
      ],
    );
  };

  const doReset = async () => {
    if (!baseUrl) return;
    setResetting(true);
    try {
      const r = await api.resetCalibration(baseUrl);
      setCalibration(r.calibration);
      setStepResults([null, null, null]);
      setTest(null);
      setGainsBefore(null);
    } catch (err: any) {
      Alert.alert('Reset failed', err?.message ?? 'Unknown error');
    } finally {
      setResetting(false);
    }
  };

  const completedCount = stepResults.filter((r) => r != null).length;
  const gainsLine =
    calibration?.gains && calibration.gains.length
      ? CHANNELS.map((c) => `${c.label}: ${formatGain(calibration.gains[c.idx] ?? 1)}`).join('  ')
      : '—';

  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <ScrollView contentContainerStyle={styles.container}>
        <Text style={styles.title}>Tuning</Text>

        {/* Section 1: Status */}
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>Current Status</Text>
          {calibLoading ? (
            <ActivityIndicator color="#2F5233" />
          ) : calibError ? (
            <Text style={styles.errorText}>{calibError}</Text>
          ) : (
            <>
              <View
                style={[
                  styles.badge,
                  calibration?.calibrated ? styles.badgeOk : styles.badgeWarn,
                ]}>
                <Ionicons
                  name={calibration?.calibrated ? 'checkmark-circle' : 'alert-circle'}
                  size={16}
                  color={calibration?.calibrated ? '#1B5E20' : '#7A4F1F'}
                />
                <Text
                  style={[
                    styles.badgeText,
                    { color: calibration?.calibrated ? '#1B5E20' : '#7A4F1F' },
                  ]}>
                  {calibration?.calibrated ? 'Calibrated ✓' : 'Not calibrated'}
                </Text>
              </View>
              <Text style={styles.gainsLine}>{gainsLine}</Text>
              {calibration?.timestamp ? (
                <Text style={styles.dim}>Last set: {calibration.timestamp}</Text>
              ) : null}
            </>
          )}
        </View>

        {/* Section 2: Directional wizard */}
        <View style={styles.card}>
          <View style={styles.wizardHeader}>
            <Text style={styles.sectionTitle}>Directional Calibration</Text>
            <Text style={styles.progressText}>{completedCount} / 3</Text>
          </View>
          <View style={styles.dotRow}>
            {CHANNELS.map((c) => {
              const r = stepResults[c.idx];
              const dotStyle = !r
                ? styles.dotPending
                : r.correct
                  ? styles.dotOk
                  : styles.dotWarn;
              return <View key={c.idx} style={[styles.dot, dotStyle]} />;
            })}
          </View>

          {CHANNELS.map((c) => (
            <StepCard
              key={c.idx}
              channel={c}
              result={stepResults[c.idx]}
              recording={recordingStep === c.idx}
              disabled={recordingStep != null && recordingStep !== c.idx}
              onRecord={() => recordStep(c.idx)}
            />
          ))}

          <TouchableOpacity
            style={[
              styles.primaryBtn,
              { marginTop: 6 },
              (!allStepsDone || computing) && styles.btnDisabled,
            ]}
            onPress={applyCalibration}
            disabled={!allStepsDone || computing}>
            {computing ? (
              <ActivityIndicator color="#FFF" />
            ) : (
              <Ionicons name="checkmark-done" size={18} color="#FFF" />
            )}
            <Text style={styles.primaryBtnText}>
              {computing ? 'Applying...' : 'Apply Calibration'}
            </Text>
          </TouchableOpacity>

          {gainsBefore && calibration?.gains && !computing && (
            <View style={styles.compareBox}>
              <Text style={styles.compareTitle}>Before → After</Text>
              {CHANNELS.map((c) => (
                <Text key={c.idx} style={styles.compareRow}>
                  {c.label}: {formatGain(gainsBefore[c.idx] ?? 1)} →{' '}
                  {formatGain(calibration.gains[c.idx] ?? 1)}
                </Text>
              ))}
            </View>
          )}
        </View>

        {/* Section 3: Quick test */}
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>Quick Test</Text>
          <Text style={styles.helper}>3-second capture to verify the calibrated levels.</Text>
          <TouchableOpacity
            style={[styles.primaryBtn, testing && styles.btnDisabled]}
            onPress={runTest}
            disabled={testing}>
            {testing ? (
              <ActivityIndicator color="#FFF" />
            ) : (
              <Ionicons name="pulse" size={18} color="#FFF" />
            )}
            <Text style={styles.primaryBtnText}>{testing ? 'Testing...' : 'Test Levels'}</Text>
          </TouchableOpacity>

          {test && (
            <View style={{ marginTop: 6 }}>
              <RmsBars title="Raw" values={test.raw_rms} />
              <RmsBars title="Calibrated" values={test.calibrated_rms} />
            </View>
          )}
        </View>

        {/* Section 4: Reset */}
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>Reset</Text>
          <Text style={styles.helper}>Restore all gains to 1.00x and clear step results.</Text>
          <TouchableOpacity
            style={[styles.dangerBtn, resetting && styles.btnDisabled]}
            onPress={confirmReset}
            disabled={resetting}>
            {resetting ? (
              <ActivityIndicator color="#FFF" />
            ) : (
              <Ionicons name="trash-outline" size={18} color="#FFF" />
            )}
            <Text style={styles.primaryBtnText}>Reset Calibration</Text>
          </TouchableOpacity>
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

type Channel = (typeof CHANNELS)[number];

function StepCard({
  channel,
  result,
  recording,
  disabled,
  onRecord,
}: {
  channel: Channel;
  result: DirectionalStepResult | null;
  recording: boolean;
  disabled: boolean;
  onRecord: () => void;
}) {
  const borderColor = !result ? '#B7B19A' : result.correct ? '#3B7A3F' : '#C9A93A';
  return (
    <View style={[styles.stepCard, { borderLeftColor: borderColor }]}>
      <View style={styles.stepHeader}>
        <View style={styles.arrowWrap}>
          <Ionicons
            name="arrow-up"
            size={22}
            color="#2F5233"
            style={{ transform: [{ rotate: `${channel.degrees}deg` }] }}
          />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={styles.stepTitle}>
            Step {channel.idx + 1} of 3: Mic {channel.idx} ({channel.dirShort})
          </Text>
          <Text style={styles.stepInstr}>
            Play a sound from the Mic {channel.idx} direction ({channel.dirText},{' '}
            {channel.degrees}°).
          </Text>
        </View>
      </View>

      <TouchableOpacity
        style={[
          styles.recordBtn,
          (recording || disabled) && styles.btnDisabled,
          result ? styles.recordBtnDone : null,
        ]}
        onPress={onRecord}
        disabled={recording || disabled}>
        {recording ? (
          <ActivityIndicator color="#FFF" />
        ) : (
          <Ionicons name={result ? 'refresh' : 'mic'} size={16} color="#FFF" />
        )}
        <Text style={styles.recordBtnText}>
          {recording ? 'Recording 5s...' : result ? 'Record Again' : 'Record'}
        </Text>
      </TouchableOpacity>

      {result && (
        <View style={{ marginTop: 12 }}>
          <RmsBars values={result.rms} highlight={result.loudest_channel} />
          <View
            style={[
              styles.resultLine,
              result.correct ? styles.resultOk : styles.resultWarn,
            ]}>
            <Ionicons
              name={result.correct ? 'checkmark-circle' : 'warning'}
              size={16}
              color={result.correct ? '#1B5E20' : '#7A4F1F'}
            />
            <Text
              style={[
                styles.resultText,
                { color: result.correct ? '#1B5E20' : '#7A4F1F' },
              ]}>
              {result.message ||
                (result.correct
                  ? `CH${result.loudest_channel} loudest as expected`
                  : `Expected CH${result.expected_loudest}, got CH${result.loudest_channel}`)}
            </Text>
          </View>
        </View>
      )}
    </View>
  );
}

function RmsBars({
  title,
  values,
  highlight,
}: {
  title?: string;
  values: number[] | undefined;
  highlight?: number;
}) {
  if (!values || values.length === 0) return null;
  const loud = highlight ?? loudestIdx(values);
  const max = Math.max(...values, 0.0001);
  return (
    <View style={{ marginTop: title ? 14 : 0 }}>
      {title ? <Text style={styles.subHeader}>{title}</Text> : null}
      {values.map((v, idx) => {
        const meta = CHANNELS[idx];
        const pct = Math.round((v / max) * 100);
        const isLoud = idx === loud;
        return (
          <View key={idx} style={styles.barRow}>
            <Text style={[styles.barLabel, isLoud && styles.barLabelBold]}>
              CH{idx} {meta ? `(${meta.dirShort})` : ''} {isLoud ? '★' : ''}
            </Text>
            <View style={styles.barTrack}>
              <View
                style={[styles.barFill, { width: `${pct}%` }, isLoud && styles.barFillLoud]}
              />
            </View>
            <Text style={styles.barValue}>{v.toFixed(4)}</Text>
          </View>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: '#B8E6D5' },
  container: { padding: 20, paddingBottom: 40 },
  title: { fontSize: 28, fontWeight: '800', color: '#2F5233', marginBottom: 16 },
  card: {
    backgroundColor: '#F5DEB3',
    borderRadius: 14,
    padding: 16,
    marginBottom: 14,
  },
  sectionTitle: { fontSize: 17, fontWeight: '700', color: '#2F5233', marginBottom: 8 },
  helper: { color: '#5C4A2A', marginBottom: 12 },
  badge: {
    flexDirection: 'row',
    gap: 6,
    alignItems: 'center',
    alignSelf: 'flex-start',
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
    marginBottom: 8,
  },
  badgeOk: { backgroundColor: '#D6E9C6' },
  badgeWarn: { backgroundColor: '#F2DDB6' },
  badgeText: { fontWeight: '700', fontSize: 12 },
  gainsLine: { color: '#2F5233', fontWeight: '600', fontSize: 14 },
  dim: { marginTop: 4, color: '#5C4A2A', fontSize: 12 },
  errorText: { color: '#A33' },

  wizardHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 4,
  },
  progressText: { color: '#5C4A2A', fontWeight: '700' },
  dotRow: { flexDirection: 'row', gap: 8, marginBottom: 14 },
  dot: { flex: 1, height: 6, borderRadius: 3 },
  dotPending: { backgroundColor: '#D9C39A' },
  dotOk: { backgroundColor: '#3B7A3F' },
  dotWarn: { backgroundColor: '#C9A93A' },

  stepCard: {
    backgroundColor: '#FFF7E0',
    borderRadius: 10,
    borderLeftWidth: 5,
    padding: 12,
    marginBottom: 10,
  },
  stepHeader: { flexDirection: 'row', alignItems: 'flex-start', gap: 10 },
  arrowWrap: {
    width: 36,
    height: 36,
    borderRadius: 18,
    backgroundColor: '#E0CBA0',
    alignItems: 'center',
    justifyContent: 'center',
  },
  stepTitle: { fontSize: 14, fontWeight: '800', color: '#2F5233' },
  stepInstr: { fontSize: 12, color: '#5C4A2A', marginTop: 2 },

  recordBtn: {
    flexDirection: 'row',
    gap: 6,
    backgroundColor: '#2F5233',
    paddingVertical: 9,
    paddingHorizontal: 14,
    borderRadius: 8,
    alignSelf: 'flex-start',
    marginTop: 12,
    alignItems: 'center',
  },
  recordBtnDone: { backgroundColor: '#5C7A60' },
  recordBtnText: { color: '#FFF', fontWeight: '700', fontSize: 13 },

  resultLine: {
    flexDirection: 'row',
    gap: 6,
    marginTop: 10,
    padding: 8,
    borderRadius: 6,
    alignItems: 'center',
  },
  resultOk: { backgroundColor: '#D6E9C6' },
  resultWarn: { backgroundColor: '#F2DDB6' },
  resultText: { fontSize: 12, fontWeight: '600', flexShrink: 1 },

  primaryBtn: {
    flexDirection: 'row',
    gap: 8,
    backgroundColor: '#2F5233',
    paddingVertical: 12,
    borderRadius: 10,
    alignItems: 'center',
    justifyContent: 'center',
  },
  primaryBtnText: { color: '#FFF', fontWeight: '700', fontSize: 15 },
  dangerBtn: {
    flexDirection: 'row',
    gap: 8,
    backgroundColor: '#A33',
    paddingVertical: 12,
    borderRadius: 10,
    alignItems: 'center',
    justifyContent: 'center',
  },
  btnDisabled: { opacity: 0.5 },

  subHeader: {
    fontSize: 12,
    fontWeight: '700',
    color: '#5C4A2A',
    textTransform: 'uppercase',
    letterSpacing: 0.5,
    marginBottom: 6,
  },
  barRow: { flexDirection: 'row', alignItems: 'center', marginBottom: 6, gap: 8 },
  barLabel: { width: 110, fontSize: 12, color: '#2F5233' },
  barLabelBold: { fontWeight: '800' },
  barTrack: {
    flex: 1,
    height: 10,
    backgroundColor: '#E0CBA0',
    borderRadius: 5,
    overflow: 'hidden',
  },
  barFill: { height: '100%', backgroundColor: '#2F5233' },
  barFillLoud: { backgroundColor: '#C04A2D' },
  barValue: { width: 60, textAlign: 'right', fontSize: 11, color: '#5C4A2A' },

  compareBox: {
    marginTop: 12,
    backgroundColor: '#FFF7E0',
    borderRadius: 8,
    padding: 10,
  },
  compareTitle: { fontWeight: '700', color: '#2F5233', marginBottom: 4 },
  compareRow: { color: '#5C4A2A', fontSize: 13 },
});
