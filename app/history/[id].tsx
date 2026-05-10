import { useLocalSearchParams } from 'expo-router';
import { useMemo } from 'react';
import { Dimensions, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { cardinalLabel, ResultData, toNumber } from '@/services/api';

const { width } = Dimensions.get('window');
const COMPASS_SIZE = Math.min(width * 0.55, 240);

function formatTs(ts: string) {
  const d = new Date(ts);
  if (isNaN(d.getTime())) return ts;
  return d.toLocaleString();
}

export default function HistoryDetailScreen() {
  const { data } = useLocalSearchParams<{ data?: string }>();

  const item = useMemo<ResultData | null>(() => {
    if (!data) return null;
    try {
      return JSON.parse(data) as ResultData;
    } catch {
      return null;
    }
  }, [data]);

  if (!item) {
    return (
      <SafeAreaView style={styles.safe}>
        <View style={styles.center}>
          <Text style={styles.dim}>Could not load detection.</Text>
        </View>
      </SafeAreaView>
    );
  }

  const dirNum = toNumber(item.localization?.direction_degrees);
  const distNum = toNumber(item.localization?.distance);
  const confNum = toNumber(item.confidence) ?? 0;
  const rotation = dirNum ?? 0;
  const dirLabel = item.localization?.direction || (dirNum != null ? cardinalLabel(dirNum) : null);
  const detectionList = item.all_detections ?? [];

  return (
    <SafeAreaView style={styles.safe}>
      <ScrollView contentContainerStyle={{ padding: 20 }}>
        <View style={styles.card}>
          <Text style={styles.species}>{item.species ?? 'Unknown'}</Text>
          <Text style={styles.confidence}>
            {Math.round(confNum * 100)}% confidence
          </Text>
          <Text style={styles.ts}>{formatTs(item.timestamp)}</Text>
        </View>

        <View style={styles.compassWrap}>
          <View style={styles.compass}>
            <Text style={[styles.mark, { top: 6 }]}>N</Text>
            <Text style={[styles.mark, { right: 10, top: COMPASS_SIZE / 2 - 9 }]}>E</Text>
            <Text style={[styles.mark, { bottom: 6 }]}>S</Text>
            <Text style={[styles.mark, { left: 10, top: COMPASS_SIZE / 2 - 9 }]}>W</Text>
            <View style={[styles.needle, { transform: [{ rotate: `${rotation}deg` }] }]}>
              <View style={styles.arrow} />
              <View style={styles.stem} />
            </View>
            <View style={styles.dot} />
          </View>
          <Text style={styles.dirText}>
            {dirLabel
              ? `${dirLabel}${dirNum != null ? `, ${Math.round(dirNum)}°` : ''}`
              : 'Direction unavailable'}
          </Text>
          <Text style={styles.dim}>
            {distNum != null
              ? `~${distNum.toFixed(1)} m`
              : item.localization?.distance
                ? `~${item.localization.distance}`
                : 'Distance unavailable'}
          </Text>
        </View>

        {detectionList.length > 0 && (
          <View style={styles.detections}>
            <Text style={styles.sectionTitle}>All Detections</Text>
            {detectionList.map((d, i) => (
              <View key={i} style={styles.detectionRow}>
                <Text style={styles.detectionSpecies}>{d.species ?? 'Unknown'}</Text>
                <Text style={styles.detectionConf}>
                  {d.confidence != null ? `${Math.round(d.confidence * 100)}%` : '—'}
                </Text>
              </View>
            ))}
          </View>
        )}
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: '#B8E6D5' },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  card: {
    backgroundColor: '#F5DEB3',
    borderRadius: 16,
    padding: 18,
    alignItems: 'center',
  },
  species: { fontSize: 24, fontWeight: '800', color: '#2F5233', textAlign: 'center' },
  confidence: { marginTop: 4, color: '#5C4A2A', fontSize: 15 },
  ts: { marginTop: 6, color: '#7A6A4A', fontSize: 12 },
  compassWrap: { marginTop: 24, alignItems: 'center' },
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
  dirText: { marginTop: 12, fontSize: 18, fontWeight: '700', color: '#2F5233' },
  dim: { marginTop: 4, color: '#3D5A45' },
  detections: {
    marginTop: 28,
    backgroundColor: '#F5DEB3',
    borderRadius: 14,
    padding: 16,
  },
  sectionTitle: { fontSize: 16, fontWeight: '700', color: '#2F5233', marginBottom: 8 },
  detectionRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    paddingVertical: 6,
    borderBottomWidth: 1,
    borderBottomColor: '#E0CBA0',
  },
  detectionSpecies: { color: '#2F5233', fontWeight: '600' },
  detectionConf: { color: '#5C4A2A' },
});
