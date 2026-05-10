import { Ionicons } from '@expo/vector-icons';
import { useMemo, useState } from 'react';
import {
  Dimensions,
  ScrollView,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { TEST_SCENARIOS, TestDetection, TestScenario } from '@/assets/test-data/test_scenarios';
import { amplitudeDoa, cardinalLabel, mathToCompass } from '@/services/api';

const { width } = Dimensions.get('window');
const COMPASS_SIZE = Math.min(width * 0.55, 240);

const MATCH_TOLERANCE_DEG = 45;

function angularDiff(a: number, b: number): number {
  const d = Math.abs(((a - b) % 360 + 360) % 360);
  return Math.min(d, 360 - d);
}

export default function TestScreen() {
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const scenario = useMemo(
    () => TEST_SCENARIOS.find((s) => s.id === selectedId) ?? null,
    [selectedId],
  );

  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <ScrollView contentContainerStyle={styles.container}>
        <Text style={styles.title}>Test</Text>
        <Text style={styles.sub}>
          Offline replay using bundled recordings. No Pi connection needed.
        </Text>

        <Text style={styles.sectionTitle}>Pick a scenario</Text>
        {TEST_SCENARIOS.map((s) => {
          const active = s.id === selectedId;
          return (
            <TouchableOpacity
              key={s.id}
              style={[styles.pickCard, active && styles.pickCardActive]}
              onPress={() => setSelectedId(s.id)}
              activeOpacity={0.85}>
              <Ionicons
                name={active ? 'radio-button-on' : 'radio-button-off'}
                size={20}
                color={active ? '#2F5233' : '#7A8B7E'}
              />
              <View style={{ flex: 1 }}>
                <Text style={styles.pickLabel}>{s.label}</Text>
                <Text style={styles.pickHint}>
                  Expected: {s.expected_direction} ({s.expected_doa}° math)
                </Text>
              </View>
            </TouchableOpacity>
          );
        })}

        {scenario && <ScenarioResult scenario={scenario} />}
      </ScrollView>
    </SafeAreaView>
  );
}

function ScenarioResult({ scenario }: { scenario: TestScenario }) {
  const sortedDetections = useMemo(
    () => [...scenario.detections].sort((a, b) => b.confidence - a.confidence),
    [scenario.detections],
  );
  const top = sortedDetections[0];
  const top5 = sortedDetections.slice(0, 5);

  const expectedMath = scenario.expected_doa;

  // Method A: GCC-PHAT — top detection's doa_degrees from bird_doa.py.
  const gccMath = top?.doa_degrees ?? null;
  const gccDiff = gccMath != null ? angularDiff(gccMath, expectedMath) : null;
  const gccMatch = gccDiff != null && gccDiff <= MATCH_TOLERANCE_DEG;

  // Method B: Amplitude — vector sum on the unit circle weighted by RMS².
  const amp = useMemo(() => amplitudeDoa([...scenario.mic_rms]), [scenario.mic_rms]);
  const ampDiff = amp.direction != null ? angularDiff(amp.direction, expectedMath) : null;
  const ampMatch = ampDiff != null && ampDiff <= MATCH_TOLERANCE_DEG;

  // Loudest channel from actual RMS, not detection confidence.
  const loudest = useMemo(() => {
    const max = Math.max(...scenario.mic_rms);
    return scenario.mic_rms.indexOf(max);
  }, [scenario.mic_rms]);

  const overallMatch = ampMatch && (gccMatch || gccMath == null);

  return (
    <>
      <View style={styles.card}>
        <Text style={styles.cardLabel}>Top Detection</Text>
        <Text style={styles.species}>{top?.species ?? 'No detection'}</Text>
        {top?.scientific ? <Text style={styles.scientific}>{top.scientific}</Text> : null}
        <Text style={styles.confidence}>
          {top ? `${Math.round(top.confidence * 100)}% confidence` : '—'}
        </Text>
        <Text style={styles.dim}>
          Loudest mic by RMS: CH{loudest >= 0 ? loudest : '?'}
        </Text>
      </View>

      <View style={styles.card}>
        <View style={styles.methodHeader}>
          <Text style={styles.sectionTitle}>GCC-PHAT (timing)</Text>
          <Badge ok={gccMatch} missing={gccMath == null} />
        </View>
        <Compass mathDeg={gccMath} />
        <Text style={styles.dirText}>
          {gccMath != null
            ? `${cardinalLabel(mathToCompass(gccMath))} — ${Math.round(
                mathToCompass(gccMath),
              )}° compass (${Math.round(gccMath)}° math)`
            : 'No DOA available'}
        </Text>
        {gccDiff != null && (
          <Text style={styles.dim}>diff vs expected: {Math.round(gccDiff)}°</Text>
        )}
      </View>

      <View style={styles.card}>
        <View style={styles.methodHeader}>
          <Text style={styles.sectionTitle}>Amplitude (loudness)</Text>
          <Badge ok={ampMatch} missing={amp.direction == null} />
        </View>
        <Compass mathDeg={amp.direction} />
        <Text style={styles.dirText}>
          {amp.direction != null
            ? `${cardinalLabel(mathToCompass(amp.direction))} — ${Math.round(
                mathToCompass(amp.direction),
              )}° compass (${Math.round(amp.direction)}° math)`
            : 'All mics silent'}
        </Text>
        <Text style={styles.dim}>
          Directionality: {amp.directionality.toFixed(2)} (1.0 = sharp, 0 = isotropic)
        </Text>
        {ampDiff != null && (
          <Text style={styles.dim}>diff vs expected: {Math.round(ampDiff)}°</Text>
        )}
      </View>

      <View style={[styles.card, overallMatch ? styles.cardOk : styles.cardWarn]}>
        <Text style={styles.sectionTitle}>Validation</Text>
        <Row
          icon="flag-outline"
          label="Expected"
          value={`${scenario.expected_direction} (${expectedMath}° math)`}
        />
        <Row
          icon="time-outline"
          label="GCC-PHAT"
          value={
            gccMath != null
              ? `${Math.round(gccMath)}° math · diff ${Math.round(gccDiff ?? 0)}°  ${gccMatch ? '✓' : '✗'}`
              : 'n/a'
          }
        />
        <Row
          icon="volume-high-outline"
          label="Amplitude"
          value={
            amp.direction != null
              ? `${Math.round(amp.direction)}° math · diff ${Math.round(ampDiff ?? 0)}°  ${ampMatch ? '✓' : '✗'}`
              : 'n/a'
          }
        />
        {top?.secondary_doa != null && (
          <Row
            icon="git-branch-outline"
            label="GCC secondary"
            value={`${Math.round(top.secondary_doa)}° math`}
          />
        )}
      </View>

      <View style={styles.card}>
        <Text style={styles.sectionTitle}>Per-channel RMS</Text>
        {scenario.mic_rms.map((rms, idx) => {
          const key = `ch${idx}`;
          const meta = scenario.channel_results[key];
          const isLoud = idx === loudest;
          const max = Math.max(...scenario.mic_rms, 1e-9);
          const pct = Math.round((rms / max) * 100);
          return (
            <View key={key} style={styles.chRow}>
              <Text style={[styles.chLabel, isLoud && styles.chLabelBold]}>
                {meta?.label ?? `CH${idx}`} {isLoud ? '★' : ''}
              </Text>
              <View style={styles.chBarTrack}>
                <View
                  style={[
                    styles.chBarFill,
                    { width: `${pct}%` },
                    isLoud && styles.chBarLoud,
                  ]}
                />
              </View>
              <Text style={styles.chMeta}>{rms.toFixed(5)}</Text>
            </View>
          );
        })}
        <Text style={[styles.dim, { marginTop: 8 }]}>
          {scenario.channel_results &&
            Object.entries(scenario.channel_results).map(([k, c]) => `${k.toUpperCase()}: ${c.num_detections} det`).join(' · ')}
        </Text>
      </View>

      {top5.length > 0 && (
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>Top {top5.length} Detections</Text>
          {top5.map((d, i) => (
            <DetectionRow key={i} index={i} det={d} />
          ))}
        </View>
      )}
    </>
  );
}

function Badge({ ok, missing }: { ok: boolean; missing?: boolean }) {
  if (missing) {
    return (
      <View style={[styles.miniBadge, styles.miniBadgeNeutral]}>
        <Text style={styles.miniBadgeText}>n/a</Text>
      </View>
    );
  }
  return (
    <View style={[styles.miniBadge, ok ? styles.miniBadgeOk : styles.miniBadgeBad]}>
      <Ionicons
        name={ok ? 'checkmark' : 'close'}
        size={12}
        color={ok ? '#1B5E20' : '#7A1F1F'}
      />
      <Text style={[styles.miniBadgeText, { color: ok ? '#1B5E20' : '#7A1F1F' }]}>
        {ok ? 'match' : 'miss'}
      </Text>
    </View>
  );
}

function Compass({ mathDeg }: { mathDeg: number | null }) {
  const compassDeg = mathDeg != null ? mathToCompass(mathDeg) : 0;
  return (
    <View style={styles.compassWrap}>
      <View style={styles.compass}>
        <Text style={[styles.mark, { top: 6 }]}>N</Text>
        <Text style={[styles.mark, { right: 10, top: COMPASS_SIZE / 2 - 9 }]}>E</Text>
        <Text style={[styles.mark, { bottom: 6 }]}>S</Text>
        <Text style={[styles.mark, { left: 10, top: COMPASS_SIZE / 2 - 9 }]}>W</Text>
        <View
          style={[
            styles.needle,
            mathDeg == null && { opacity: 0.25 },
            { transform: [{ rotate: `${compassDeg}deg` }] },
          ]}>
          <View style={styles.arrow} />
          <View style={styles.stem} />
        </View>
        <View style={styles.dot} />
      </View>
    </View>
  );
}

function Row({ icon, label, value }: { icon: any; label: string; value: string }) {
  return (
    <View style={styles.kvRow}>
      <Ionicons name={icon} size={14} color="#5C4A2A" />
      <Text style={styles.kvLabel}>{label}</Text>
      <Text style={styles.kvValue}>{value}</Text>
    </View>
  );
}

function DetectionRow({ index, det }: { index: number; det: TestDetection }) {
  return (
    <View style={styles.detRow}>
      <View style={styles.detRank}>
        <Text style={styles.detRankText}>{index + 1}</Text>
      </View>
      <View style={{ flex: 1 }}>
        <Text style={styles.detName}>{det.species}</Text>
        <Text style={styles.detSci}>{det.scientific}</Text>
        <Text style={styles.detMeta}>
          CH{det.source_channel} · {det.start_s.toFixed(0)}–{det.end_s.toFixed(0)}s ·{' '}
          {det.doa_degrees != null
            ? `${cardinalLabel(mathToCompass(det.doa_degrees))} (${Math.round(det.doa_degrees)}° math)`
            : 'no DOA'}
        </Text>
      </View>
      <Text style={styles.detConf}>{Math.round(det.confidence * 100)}%</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: '#B8E6D5' },
  container: { padding: 20, paddingBottom: 40 },
  title: { fontSize: 28, fontWeight: '800', color: '#2F5233' },
  sub: { color: '#3D5A45', marginTop: 4, marginBottom: 18 },

  sectionTitle: { fontSize: 16, fontWeight: '700', color: '#2F5233', marginBottom: 8 },

  pickCard: {
    flexDirection: 'row',
    gap: 12,
    alignItems: 'center',
    padding: 14,
    borderRadius: 12,
    backgroundColor: '#F5DEB3',
    marginBottom: 10,
    borderWidth: 2,
    borderColor: 'transparent',
  },
  pickCardActive: { borderColor: '#2F5233' },
  pickLabel: { fontSize: 15, fontWeight: '700', color: '#2F5233' },
  pickHint: { fontSize: 12, color: '#5C4A2A', marginTop: 2 },

  card: {
    backgroundColor: '#F5DEB3',
    borderRadius: 14,
    padding: 16,
    marginTop: 14,
  },
  cardOk: { backgroundColor: '#D6E9C6' },
  cardWarn: { backgroundColor: '#F2C6C6' },

  cardLabel: {
    fontSize: 11,
    fontWeight: '700',
    color: '#5C4A2A',
    textTransform: 'uppercase',
    letterSpacing: 0.5,
  },
  species: { fontSize: 22, fontWeight: '800', color: '#2F5233', marginTop: 4 },
  scientific: { fontStyle: 'italic', color: '#5C4A2A', marginTop: 2 },
  confidence: { marginTop: 6, color: '#5C4A2A', fontWeight: '600' },
  dim: { marginTop: 4, color: '#3D5A45', fontSize: 12 },

  compassWrap: { alignItems: 'center', paddingVertical: 4 },
  compass: {
    width: COMPASS_SIZE,
    height: COMPASS_SIZE,
    borderRadius: COMPASS_SIZE / 2,
    backgroundColor: '#FFF',
    borderWidth: 4,
    borderColor: '#2F5233',
  },
  mark: { position: 'absolute', fontWeight: '700', color: '#2F5233', alignSelf: 'center' },
  needle: {
    position: 'absolute',
    width: 20,
    height: COMPASS_SIZE * 0.7,
    top: COMPASS_SIZE * 0.15,
    left: (COMPASS_SIZE - 20) / 2,
    alignItems: 'center',
  },
  arrow: {
    width: 0,
    height: 0,
    borderLeftWidth: 9,
    borderRightWidth: 9,
    borderBottomWidth: 20,
    borderLeftColor: 'transparent',
    borderRightColor: 'transparent',
    borderBottomColor: '#C04A2D',
  },
  stem: { width: 4, flex: 1, backgroundColor: '#C04A2D' },
  dot: {
    position: 'absolute',
    top: COMPASS_SIZE / 2 - 7,
    left: COMPASS_SIZE / 2 - 7,
    width: 14,
    height: 14,
    borderRadius: 7,
    backgroundColor: '#2F5233',
  },
  dirText: { textAlign: 'center', marginTop: 10, color: '#2F5233', fontWeight: '600' },

  kvRow: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 4 },
  kvLabel: { color: '#5C4A2A', fontWeight: '700', minWidth: 110, fontSize: 13 },
  kvValue: { color: '#2F5233', flex: 1, fontSize: 13 },
  verdict: {
    flexDirection: 'row',
    gap: 8,
    alignItems: 'center',
    marginTop: 10,
    padding: 8,
    borderRadius: 8,
  },
  verdictOk: { backgroundColor: '#BFDFB1' },
  verdictBad: { backgroundColor: '#E5A8A8' },
  verdictText: { fontWeight: '700' },

  methodHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 6,
  },
  miniBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 3,
    paddingHorizontal: 8,
    paddingVertical: 3,
    borderRadius: 999,
  },
  miniBadgeOk: { backgroundColor: '#D6E9C6' },
  miniBadgeBad: { backgroundColor: '#F2C6C6' },
  miniBadgeNeutral: { backgroundColor: '#E0CBA0' },
  miniBadgeText: { fontWeight: '700', fontSize: 11, color: '#5C4A2A' },

  chRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 6 },
  chLabel: { width: 130, fontSize: 12, color: '#2F5233' },
  chLabelBold: { fontWeight: '800' },
  chBarTrack: {
    flex: 1,
    height: 10,
    backgroundColor: '#E0CBA0',
    borderRadius: 5,
    overflow: 'hidden',
  },
  chBarFill: { height: '100%', backgroundColor: '#2F5233' },
  chBarLoud: { backgroundColor: '#C04A2D' },
  chMeta: { width: 88, textAlign: 'right', fontSize: 11, color: '#5C4A2A' },

  detRow: {
    flexDirection: 'row',
    gap: 10,
    paddingVertical: 8,
    borderBottomWidth: 1,
    borderBottomColor: '#E0CBA0',
    alignItems: 'center',
  },
  detRank: {
    width: 24,
    height: 24,
    borderRadius: 12,
    backgroundColor: '#2F5233',
    alignItems: 'center',
    justifyContent: 'center',
  },
  detRankText: { color: '#FFF', fontWeight: '700', fontSize: 12 },
  detName: { color: '#2F5233', fontWeight: '700' },
  detSci: { color: '#5C4A2A', fontStyle: 'italic', fontSize: 12 },
  detMeta: { color: '#5C4A2A', fontSize: 11, marginTop: 2 },
  detConf: { color: '#2F5233', fontWeight: '800' },
});
