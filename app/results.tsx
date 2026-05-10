import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Dimensions,
  ScrollView,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { useSettings } from '@/contexts/SettingsContext';
import { amplitudeDoa, api, cardinalLabel, mathToCompass, ResultData, toNumber } from '@/services/api';

const { width } = Dimensions.get('window');
const COMPASS_SIZE = Math.min(width * 0.5, 240);

export default function ResultsScreen() {
  const router = useRouter();
  const { baseUrl } = useSettings();

  const [data, setData] = useState<ResultData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const r = await api.results(baseUrl);
        if (!cancelled) setData(r);
      } catch (err: any) {
        if (!cancelled) setError(err?.message ?? 'Failed to load results');
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [baseUrl]);

  if (loading) {
    return (
      <SafeAreaView style={styles.safe}>
        <View style={styles.center}>
          <ActivityIndicator size="large" color="#2F5233" />
          <Text style={styles.dim}>Loading results...</Text>
        </View>
      </SafeAreaView>
    );
  }

  if (error || !data) {
    return (
      <SafeAreaView style={styles.safe}>
        <View style={styles.center}>
          <Ionicons name="alert-circle-outline" size={48} color="#A33" />
          <Text style={styles.errorText}>{error ?? 'No results available'}</Text>
          <TouchableOpacity style={styles.secondaryBtn} onPress={() => router.back()}>
            <Text style={styles.secondaryBtnText}>Go Back</Text>
          </TouchableOpacity>
        </View>
      </SafeAreaView>
    );
  }

  const { species, confidence, localization, top5, analyzed_channel } = data;
  const dirNum = toNumber(localization?.direction_degrees);
  const confNum = toNumber(confidence) ?? 0;
  const rotation = dirNum ?? 0;
  const dirLabel = localization?.direction || (dirNum != null ? cardinalLabel(dirNum) : null);
  const rmsValues = localization?.rms_values ?? [];

  // Run amplitude DOA in the app from the rms_values the Pi already returns.
  // Independent of GCC-PHAT and works fine at low sample rates / small mic spacing.
  const ampDoa = rmsValues.length === 3 ? amplitudeDoa(rmsValues) : null;
  const ampMath = ampDoa?.direction ?? null;
  const ampCompass = ampMath != null ? mathToCompass(ampMath) : null;

  return (
    <SafeAreaView style={styles.safe}>
      <ScrollView contentContainerStyle={styles.container}>
        {/* Top species card */}
        <View style={styles.card}>
          <Text style={styles.cardLabel}>Top Detection</Text>
          <Text style={styles.species}>
            {species?.split('_').pop() ?? 'No bird detected'}
          </Text>
          <Text style={styles.scientificName}>
            {species?.split('_')[0] ?? ''}
          </Text>
          <Text style={styles.confidence}>{Math.round(confNum * 100)}% confidence</Text>
          <Text style={styles.channelInfo}>
            Analyzed from CH{analyzed_channel ?? '?'} (loudest mic)
          </Text>
        </View>

        {/* Top 5 detections */}
        {top5 && top5.length > 0 && (
          <View style={styles.top5Card}>
            <Text style={styles.sectionTitle}>Top 5 Detections</Text>
            {top5.map((det, idx) => {
              const name = det.species?.split('_').pop() ?? 'Unknown';
              const sci = det.species?.split('_')[0] ?? '';
              const pct = Math.round((det.confidence ?? 0) * 100);
              return (
                <View key={idx} style={styles.detRow}>
                  <View style={styles.detRank}>
                    <Text style={styles.detRankText}>{idx + 1}</Text>
                  </View>
                  <View style={styles.detInfo}>
                    <Text style={styles.detName}>{name}</Text>
                    <Text style={styles.detSci}>{sci}</Text>
                  </View>
                  <View style={styles.detConfWrap}>
                    <View style={[styles.detConfBar, { width: `${pct}%` }]} />
                    <Text style={styles.detConfText}>{pct}%</Text>
                  </View>
                </View>
              );
            })}
          </View>
        )}

        {/* Compass — GCC-PHAT (timing) */}
        <View style={styles.compassWrap}>
          <Text style={styles.sectionTitle}>Direction · GCC-PHAT</Text>
          <View style={styles.compass}>
            <Text style={[styles.compassMark, styles.markN]}>N</Text>
            <Text style={[styles.compassMark, styles.markE]}>E</Text>
            <Text style={[styles.compassMark, styles.markS]}>S</Text>
            <Text style={[styles.compassMark, styles.markW]}>W</Text>
            <View
              style={[
                styles.needle,
                { transform: [{ rotate: `${rotation}deg` }] },
              ]}>
              <View style={styles.needleArrow} />
              <View style={styles.needleStem} />
            </View>
            <View style={styles.compassCenter} />
          </View>
          <Text style={styles.directionText}>
            {dirLabel
              ? `${dirLabel}${dirNum != null ? `, ${Math.round(dirNum)}°` : ''}`
              : 'Direction unavailable'}
          </Text>
          <Text style={styles.dim}>
            {localization?.distance ? `Distance: ${localization.distance}` : ''}
          </Text>
        </View>

        {/* Compass — Amplitude (loudness) */}
        {rmsValues.length === 3 && (
          <View style={styles.compassWrap}>
            <Text style={styles.sectionTitle}>Direction · Amplitude</Text>
            <View style={styles.compass}>
              <Text style={[styles.compassMark, styles.markN]}>N</Text>
              <Text style={[styles.compassMark, styles.markE]}>E</Text>
              <Text style={[styles.compassMark, styles.markS]}>S</Text>
              <Text style={[styles.compassMark, styles.markW]}>W</Text>
              <View
                style={[
                  styles.needle,
                  ampCompass == null && { opacity: 0.25 },
                  { transform: [{ rotate: `${ampCompass ?? 0}deg` }] },
                ]}>
                <View style={[styles.needleArrow, { borderBottomColor: '#1F6FA8' }]} />
                <View style={[styles.needleStem, { backgroundColor: '#1F6FA8' }]} />
              </View>
              <View style={styles.compassCenter} />
            </View>
            <Text style={styles.directionText}>
              {ampMath != null && ampCompass != null
                ? `${cardinalLabel(ampCompass)}, ${Math.round(ampCompass)}°`
                : 'Mics silent'}
            </Text>
            <Text style={styles.dim}>
              Directionality: {ampDoa ? ampDoa.directionality.toFixed(2) : '—'}
            </Text>
          </View>
        )}

        {/* Per-channel RMS levels */}
        {rmsValues.length > 0 && (
          <View style={styles.rmsCard}>
            <Text style={styles.sectionTitle}>Mic Levels</Text>
            {rmsValues.map((rms, idx) => {
              const maxRms = Math.max(...rmsValues, 0.001);
              const pct = Math.round((rms / maxRms) * 100);
              const isLoudest = idx === (localization?.loudest_channel ?? -1);
              return (
                <View key={idx} style={styles.rmsRow}>
                  <Text style={[styles.rmsLabel, isLoudest && styles.rmsLabelBold]}>
                    CH{idx} {isLoudest ? '★' : ''}
                  </Text>
                  <View style={styles.rmsBarTrack}>
                    <View
                      style={[
                        styles.rmsBarFill,
                        { width: `${pct}%` },
                        isLoudest && styles.rmsBarLoudest,
                      ]}
                    />
                  </View>
                  <Text style={styles.rmsValue}>{rms.toFixed(4)}</Text>
                </View>
              );
            })}
          </View>
        )}

        <TouchableOpacity style={styles.primaryBtn} onPress={() => router.replace('/localization')}>
          <Ionicons name="refresh" size={20} color="#FFF" />
          <Text style={styles.primaryBtnText}>Record Again</Text>
        </TouchableOpacity>

        <TouchableOpacity
          style={styles.secondaryBtn}
          onPress={() => Alert.alert('Saved', 'This detection is stored on the Pi history.')}>
          <Ionicons name="bookmark-outline" size={18} color="#2F5233" />
          <Text style={styles.secondaryBtnText}>Save to History</Text>
        </TouchableOpacity>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: '#B8E6D5' },
  container: { padding: 20, alignItems: 'center', paddingBottom: 40 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 24 },

  card: {
    width: '100%',
    backgroundColor: '#F5DEB3',
    borderRadius: 16,
    padding: 20,
    alignItems: 'center',
  },
  cardLabel: { fontSize: 12, color: '#5C4A2A', fontWeight: '600', textTransform: 'uppercase' },
  species: { fontSize: 24, fontWeight: '800', color: '#2F5233', textAlign: 'center', marginTop: 4 },
  scientificName: { fontSize: 14, fontStyle: 'italic', color: '#5C4A2A', marginTop: 2 },
  confidence: { marginTop: 8, fontSize: 18, fontWeight: '700', color: '#2F5233' },
  channelInfo: { marginTop: 4, fontSize: 12, color: '#5C4A2A' },

  sectionTitle: { fontSize: 16, fontWeight: '700', color: '#2F5233', marginBottom: 12 },

  top5Card: {
    width: '100%',
    backgroundColor: '#FFF',
    borderRadius: 16,
    padding: 16,
    marginTop: 16,
  },
  detRow: {
    flexDirection: 'row',
    alignItems: 'center',
    marginBottom: 10,
  },
  detRank: {
    width: 28,
    height: 28,
    borderRadius: 14,
    backgroundColor: '#2F5233',
    alignItems: 'center',
    justifyContent: 'center',
  },
  detRankText: { color: '#FFF', fontWeight: '700', fontSize: 13 },
  detInfo: { flex: 1, marginLeft: 10 },
  detName: { fontSize: 14, fontWeight: '700', color: '#2F5233' },
  detSci: { fontSize: 11, fontStyle: 'italic', color: '#5C4A2A' },
  detConfWrap: {
    width: 70,
    height: 20,
    backgroundColor: '#E8E0D0',
    borderRadius: 4,
    overflow: 'hidden',
    justifyContent: 'center',
  },
  detConfBar: {
    position: 'absolute',
    left: 0,
    top: 0,
    bottom: 0,
    backgroundColor: '#2F5233',
    borderRadius: 4,
  },
  detConfText: { textAlign: 'center', fontSize: 11, fontWeight: '700', color: '#333' },

  compassWrap: { marginTop: 20, alignItems: 'center' },
  compass: {
    width: COMPASS_SIZE,
    height: COMPASS_SIZE,
    borderRadius: COMPASS_SIZE / 2,
    backgroundColor: '#FFF',
    borderWidth: 4,
    borderColor: '#2F5233',
    alignItems: 'center',
    justifyContent: 'center',
    position: 'relative',
  },
  compassMark: { position: 'absolute', fontWeight: '700', color: '#2F5233', fontSize: 16 },
  markN: { top: 8 },
  markE: { right: 10 },
  markS: { bottom: 8 },
  markW: { left: 10 },
  needle: {
    position: 'absolute',
    width: 20,
    height: COMPASS_SIZE * 0.7,
    top: COMPASS_SIZE * 0.15,
    left: (COMPASS_SIZE - 20) / 2,
    alignItems: 'center',
  },
  needleArrow: {
    width: 0, height: 0,
    borderLeftWidth: 10, borderRightWidth: 10, borderBottomWidth: 22,
    borderLeftColor: 'transparent', borderRightColor: 'transparent',
    borderBottomColor: '#C04A2D',
  },
  needleStem: { width: 4, flex: 1, backgroundColor: '#C04A2D' },
  compassCenter: {
    position: 'absolute', width: 14, height: 14, borderRadius: 7, backgroundColor: '#2F5233',
  },
  directionText: { marginTop: 16, fontSize: 20, fontWeight: '700', color: '#2F5233' },

  rmsCard: {
    width: '100%',
    backgroundColor: '#FFF',
    borderRadius: 16,
    padding: 16,
    marginTop: 16,
  },
  rmsRow: { flexDirection: 'row', alignItems: 'center', marginBottom: 8 },
  rmsLabel: { width: 55, fontSize: 13, color: '#5C4A2A' },
  rmsLabelBold: { fontWeight: '700', color: '#2F5233' },
  rmsBarTrack: {
    flex: 1, height: 12, backgroundColor: '#E8E0D0', borderRadius: 6, overflow: 'hidden', marginHorizontal: 8,
  },
  rmsBarFill: { height: '100%', backgroundColor: '#5C7A60', borderRadius: 6 },
  rmsBarLoudest: { backgroundColor: '#2F5233' },
  rmsValue: { width: 55, fontSize: 11, color: '#5C4A2A', textAlign: 'right' },

  dim: { marginTop: 4, color: '#3D5A45' },
  primaryBtn: {
    flexDirection: 'row', gap: 8, marginTop: 28, backgroundColor: '#2F5233',
    paddingVertical: 14, paddingHorizontal: 24, borderRadius: 12, alignItems: 'center',
  },
  primaryBtnText: { color: '#FFF', fontWeight: '700', fontSize: 16 },
  secondaryBtn: {
    flexDirection: 'row', gap: 6, marginTop: 12, paddingVertical: 12, paddingHorizontal: 20,
    borderRadius: 12, borderWidth: 1.5, borderColor: '#2F5233', alignItems: 'center',
  },
  secondaryBtnText: { color: '#2F5233', fontWeight: '700' },
  errorText: { marginTop: 12, color: '#A33', textAlign: 'center' },
});