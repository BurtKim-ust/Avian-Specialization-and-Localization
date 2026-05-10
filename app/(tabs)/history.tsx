import { Ionicons } from '@expo/vector-icons';
import { useFocusEffect, useRouter } from 'expo-router';
import { useCallback, useState } from 'react';
import {
  ActivityIndicator,
  FlatList,
  RefreshControl,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { useSettings } from '@/contexts/SettingsContext';
import { api, cardinalLabel, ResultData, toNumber } from '@/services/api';

function formatTs(ts: string) {
  const d = new Date(ts);
  if (isNaN(d.getTime())) return ts;
  return d.toLocaleString();
}

export default function HistoryScreen() {
  const router = useRouter();
  const { baseUrl, loaded } = useSettings();
  const [items, setItems] = useState<ResultData[]>([]);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    if (!baseUrl) {
      setError('Pi address not set. Configure it in Settings.');
      setItems([]);
      return;
    }
    try {
      const list = await api.history(baseUrl, 50);
      setItems(list);
    } catch (err: any) {
      setError(err?.message ?? 'Failed to load history');
    }
  }, [baseUrl]);

  useFocusEffect(
    useCallback(() => {
      if (!loaded) return;
      setLoading(true);
      load().finally(() => setLoading(false));
    }, [load, loaded]),
  );

  const onRefresh = async () => {
    setRefreshing(true);
    await load();
    setRefreshing(false);
  };

  const renderItem = ({ item, index }: { item: ResultData; index: number }) => {
    const dirNum = toNumber(item.localization?.direction_degrees);
    const confNum = toNumber(item.confidence) ?? 0;
    const labelText = item.localization?.direction || (dirNum != null ? cardinalLabel(dirNum) : null);
    const dirLabel = labelText
      ? `${labelText}${dirNum != null ? ` (${Math.round(dirNum)}°)` : ''}`
      : 'No direction';
    return (
      <TouchableOpacity
        style={styles.row}
        onPress={() =>
          router.push({
            pathname: '/history/[id]',
            params: { id: String(index), data: JSON.stringify(item) },
          })
        }>
        <View style={styles.rowMain}>
          <Text style={styles.species}>{item.species ?? 'Unknown'}</Text>
          <Text style={styles.meta}>
            {Math.round(confNum * 100)}% • {dirLabel}
          </Text>
          <Text style={styles.ts}>{formatTs(item.timestamp)}</Text>
        </View>
        <Ionicons name="chevron-forward" size={22} color="#5C7A60" />
      </TouchableOpacity>
    );
  };

  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <View style={styles.header}>
        <Text style={styles.title}>History</Text>
      </View>

      {loading && items.length === 0 ? (
        <View style={styles.center}>
          <ActivityIndicator size="large" color="#2F5233" />
        </View>
      ) : error ? (
        <View style={styles.center}>
          <Ionicons name="cloud-offline-outline" size={42} color="#A33" />
          <Text style={styles.errorText}>{error}</Text>
          <TouchableOpacity style={styles.retryBtn} onPress={onRefresh}>
            <Text style={styles.retryText}>Retry</Text>
          </TouchableOpacity>
        </View>
      ) : items.length === 0 ? (
        <View style={styles.center}>
          <Ionicons name="leaf-outline" size={42} color="#5C7A60" />
          <Text style={styles.dim}>No detections yet</Text>
        </View>
      ) : (
        <FlatList
          data={items}
          keyExtractor={(_, i) => String(i)}
          renderItem={renderItem}
          contentContainerStyle={{ padding: 16 }}
          ItemSeparatorComponent={() => <View style={{ height: 10 }} />}
          refreshControl={
            <RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor="#2F5233" />
          }
        />
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: '#B8E6D5' },
  header: { paddingHorizontal: 20, paddingTop: 16, paddingBottom: 8 },
  title: { fontSize: 28, fontWeight: '800', color: '#2F5233' },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 24 },
  row: {
    backgroundColor: '#F5DEB3',
    borderRadius: 12,
    padding: 14,
    flexDirection: 'row',
    alignItems: 'center',
  },
  rowMain: { flex: 1 },
  species: { fontSize: 17, fontWeight: '700', color: '#2F5233' },
  meta: { marginTop: 2, color: '#5C4A2A' },
  ts: { marginTop: 4, color: '#7A6A4A', fontSize: 12 },
  dim: { marginTop: 8, color: '#3D5A45' },
  errorText: { marginTop: 10, color: '#A33', textAlign: 'center' },
  retryBtn: {
    marginTop: 14,
    paddingHorizontal: 18,
    paddingVertical: 10,
    borderRadius: 10,
    backgroundColor: '#2F5233',
  },
  retryText: { color: '#FFF', fontWeight: '700' },
});
