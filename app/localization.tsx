import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Dimensions,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { useSettings } from '@/contexts/SettingsContext';
import { api, StatusResponse, StatusValue } from '@/services/api';

const { height } = Dimensions.get('window');

const STATUS_LABEL: Record<StatusValue, string> = {
  idle: 'Ready',
  recording: 'Recording...',
  analyzing: 'Analyzing...',
  localizing: 'Localizing...',
  done: 'Done',
  error: 'Error',
};

export default function LocalizationScreen() {
  const router = useRouter();
  const { baseUrl } = useSettings();

  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, []);

  const stopPolling = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  const startRecording = async () => {
    if (!baseUrl) {
      Alert.alert('No Pi configured', 'Set the Pi IP in Settings first.');
      return;
    }
    setBusy(true);
    setStatus({ status: 'recording', message: 'Starting...', progress: 0 });

    try {
      await api.startRecording(baseUrl);
    } catch (err: any) {
      stopPolling();
      setBusy(false);
      setStatus(null);
      Alert.alert('Recording failed', err?.message ?? 'Could not reach the Pi.');
      return;
    }

    pollRef.current = setInterval(async () => {
      try {
        const s = await api.status(baseUrl);
        setStatus(s);
        if (s.status === 'done') {
          stopPolling();
          setBusy(false);
          router.replace('/results');
        } else if (s.status === 'error') {
          stopPolling();
          setBusy(false);
          Alert.alert('Pi reported an error', s.message ?? 'Unknown error');
        }
      } catch (err: any) {
        stopPolling();
        setBusy(false);
        Alert.alert('Lost connection', err?.message ?? 'Could not reach the Pi.');
      }
    }, 1000);
  };

  const progress = Math.max(0, Math.min(100, status?.progress ?? 0));
  const label = status ? STATUS_LABEL[status.status] : 'Tap to start';

  return (
    <SafeAreaView style={styles.safe}>
      <View style={styles.container}>
        <Text style={styles.heading}>Listen for Birds</Text>
        <Text style={styles.sub}>
          12-second capture from 4 microphones, then analysis and direction-of-arrival.
        </Text>

        <TouchableOpacity
          style={[styles.recordBtn, busy && styles.recordBtnBusy]}
          onPress={startRecording}
          disabled={busy}
          activeOpacity={0.85}>
          {busy ? (
            <ActivityIndicator color="#FFF" size="large" />
          ) : (
            <Ionicons name="mic" size={height * 0.09} color="#FFF" />
          )}
          <Text style={styles.recordLabel}>{busy ? 'Working...' : 'Record'}</Text>
        </TouchableOpacity>

        <View style={styles.statusBox}>
          <Text style={styles.statusLabel}>{label}</Text>
          {status?.message ? <Text style={styles.statusMsg}>{status.message}</Text> : null}
          <View style={styles.progressTrack}>
            <View style={[styles.progressFill, { width: `${progress}%` }]} />
          </View>
          <Text style={styles.progressText}>{progress}%</Text>
        </View>
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: '#B8E6D5' },
  container: {
    flex: 1,
    paddingHorizontal: 24,
    paddingTop: 24,
    alignItems: 'center',
  },
  heading: {
    fontSize: 26,
    fontWeight: '700',
    color: '#2F5233',
  },
  sub: {
    marginTop: 8,
    color: '#3D5A45',
    textAlign: 'center',
    paddingHorizontal: 12,
  },
  recordBtn: {
    marginTop: 48,
    width: height * 0.22,
    height: height * 0.22,
    borderRadius: height * 0.22,
    backgroundColor: '#2F5233',
    alignItems: 'center',
    justifyContent: 'center',
    shadowColor: '#000',
    shadowOpacity: 0.2,
    shadowOffset: { width: 0, height: 4 },
    shadowRadius: 6,
    elevation: 4,
  },
  recordBtnBusy: { backgroundColor: '#5C7A60' },
  recordLabel: {
    color: '#FFF',
    marginTop: 8,
    fontWeight: '700',
    fontSize: 16,
  },
  statusBox: {
    marginTop: 40,
    width: '100%',
    backgroundColor: '#F5DEB3',
    borderRadius: 14,
    padding: 18,
  },
  statusLabel: {
    fontSize: 18,
    fontWeight: '700',
    color: '#2F5233',
  },
  statusMsg: {
    marginTop: 4,
    color: '#5C4A2A',
  },
  progressTrack: {
    marginTop: 14,
    height: 10,
    backgroundColor: '#E0CBA0',
    borderRadius: 5,
    overflow: 'hidden',
  },
  progressFill: {
    height: '100%',
    backgroundColor: '#2F5233',
  },
  progressText: {
    marginTop: 6,
    fontSize: 12,
    color: '#5C4A2A',
    alignSelf: 'flex-end',
  },
});
