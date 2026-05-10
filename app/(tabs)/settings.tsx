import { Ionicons } from '@expo/vector-icons';
import { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { useSettings } from '@/contexts/SettingsContext';
import { api } from '@/services/api';

type TestState =
  | { kind: 'idle' }
  | { kind: 'testing' }
  | { kind: 'success'; ms: number }
  | { kind: 'fail'; message: string };

export default function SettingsScreen() {
  const { ip, port, baseUrl, setIp, setPort, loaded } = useSettings();

  const [ipDraft, setIpDraft] = useState(ip);
  const [portDraft, setPortDraft] = useState(port);
  const [saved, setSaved] = useState(false);
  const [test, setTest] = useState<TestState>({ kind: 'idle' });

  useEffect(() => {
    if (loaded) {
      setIpDraft(ip);
      setPortDraft(port);
    }
  }, [loaded, ip, port]);

  const dirty = ipDraft !== ip || portDraft !== port;

  const save = async () => {
    await Promise.all([setIp(ipDraft.trim()), setPort(portDraft.trim() || '5000')]);
    setSaved(true);
    setTimeout(() => setSaved(false), 1500);
  };

  const runTest = async () => {
    const target = ipDraft.trim()
      ? `http://${ipDraft.trim()}:${(portDraft.trim() || '5000')}`
      : baseUrl;
    if (!target) {
      setTest({ kind: 'fail', message: 'Enter a Pi IP address first.' });
      return;
    }
    setTest({ kind: 'testing' });
    const start = Date.now();
    try {
      const ok = await api.health(target);
      if (ok) setTest({ kind: 'success', ms: Date.now() - start });
      else setTest({ kind: 'fail', message: 'Pi responded but not OK' });
    } catch (err: any) {
      setTest({ kind: 'fail', message: err?.message ?? 'Could not connect' });
    }
  };

  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        style={{ flex: 1 }}>
        <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
          <Text style={styles.title}>Settings</Text>
          <Text style={styles.sub}>Connect to your Raspberry Pi over Tailscale.</Text>

          <View style={styles.field}>
            <Text style={styles.label}>Pi IP address</Text>
            <TextInput
              style={styles.input}
              value={ipDraft}
              onChangeText={setIpDraft}
              placeholder="100.x.x.x"
              placeholderTextColor="#9AA89C"
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="numbers-and-punctuation"
            />
          </View>

          <View style={styles.field}>
            <Text style={styles.label}>Port</Text>
            <TextInput
              style={styles.input}
              value={portDraft}
              onChangeText={setPortDraft}
              placeholder="5000"
              placeholderTextColor="#9AA89C"
              keyboardType="number-pad"
            />
          </View>

          <TouchableOpacity
            style={[styles.primaryBtn, !dirty && styles.btnDisabled]}
            onPress={save}
            disabled={!dirty}>
            <Ionicons name="save-outline" size={18} color="#FFF" />
            <Text style={styles.primaryBtnText}>{saved ? 'Saved!' : 'Save'}</Text>
          </TouchableOpacity>

          <TouchableOpacity style={styles.secondaryBtn} onPress={runTest}>
            {test.kind === 'testing' ? (
              <ActivityIndicator color="#2F5233" />
            ) : (
              <Ionicons name="pulse" size={18} color="#2F5233" />
            )}
            <Text style={styles.secondaryBtnText}>
              {test.kind === 'testing' ? 'Testing...' : 'Test Connection'}
            </Text>
          </TouchableOpacity>

          {test.kind === 'success' && (
            <View style={[styles.banner, styles.bannerOk]}>
              <Ionicons name="checkmark-circle" size={20} color="#1B5E20" />
              <Text style={styles.bannerOkText}>Connected ({test.ms} ms)</Text>
            </View>
          )}
          {test.kind === 'fail' && (
            <View style={[styles.banner, styles.bannerErr]}>
              <Ionicons name="close-circle" size={20} color="#7A1F1F" />
              <Text style={styles.bannerErrText}>{test.message}</Text>
            </View>
          )}

          <View style={styles.infoCard}>
            <Text style={styles.infoTitle}>Current target</Text>
            <Text style={styles.infoVal}>{baseUrl || 'Not configured'}</Text>
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: '#B8E6D5' },
  container: { padding: 20 },
  title: { fontSize: 28, fontWeight: '800', color: '#2F5233' },
  sub: { color: '#3D5A45', marginTop: 4, marginBottom: 18 },
  field: { marginBottom: 14 },
  label: { color: '#2F5233', fontWeight: '700', marginBottom: 6 },
  input: {
    backgroundColor: '#FFF',
    borderRadius: 10,
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 16,
    borderWidth: 1,
    borderColor: '#D9C39A',
    color: '#2F5233',
  },
  primaryBtn: {
    flexDirection: 'row',
    gap: 8,
    backgroundColor: '#2F5233',
    paddingVertical: 14,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: 8,
  },
  primaryBtnText: { color: '#FFF', fontWeight: '700', fontSize: 16 },
  btnDisabled: { opacity: 0.5 },
  secondaryBtn: {
    flexDirection: 'row',
    gap: 8,
    paddingVertical: 12,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: 12,
    borderWidth: 1.5,
    borderColor: '#2F5233',
  },
  secondaryBtnText: { color: '#2F5233', fontWeight: '700', fontSize: 15 },
  banner: {
    flexDirection: 'row',
    gap: 8,
    alignItems: 'center',
    padding: 12,
    borderRadius: 10,
    marginTop: 14,
  },
  bannerOk: { backgroundColor: '#D6E9C6' },
  bannerOkText: { color: '#1B5E20', fontWeight: '600' },
  bannerErr: { backgroundColor: '#F2C6C6' },
  bannerErrText: { color: '#7A1F1F', fontWeight: '600', flexShrink: 1 },
  infoCard: {
    marginTop: 24,
    padding: 14,
    backgroundColor: '#F5DEB3',
    borderRadius: 12,
  },
  infoTitle: { color: '#5C4A2A', fontSize: 12, textTransform: 'uppercase', letterSpacing: 0.5 },
  infoVal: { marginTop: 4, color: '#2F5233', fontWeight: '700', fontSize: 15 },
});
