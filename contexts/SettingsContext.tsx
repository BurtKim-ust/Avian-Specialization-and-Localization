import AsyncStorage from '@react-native-async-storage/async-storage';
import { createContext, ReactNode, useContext, useEffect, useState } from 'react';

type Settings = {
  ip: string;
  port: string;
};

type SettingsContextValue = Settings & {
  baseUrl: string;
  loaded: boolean;
  setIp: (ip: string) => Promise<void>;
  setPort: (port: string) => Promise<void>;
};

const STORAGE_KEY = '@bird_watcher/settings';
const DEFAULT_SETTINGS: Settings = { ip: '172.20.10.3', port: '5000' };

const SettingsContext = createContext<SettingsContextValue | undefined>(undefined);

export function SettingsProvider({ children }: { children: ReactNode }) {
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const raw = await AsyncStorage.getItem(STORAGE_KEY);
        if (raw) {
          const parsed = JSON.parse(raw) as Partial<Settings>;
          setSettings({
            ip: parsed.ip ?? '',
            port: parsed.port ?? '5000',
          });
        }
      } finally {
        setLoaded(true);
      }
    })();
  }, []);

  const persist = async (next: Settings) => {
    setSettings(next);
    await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  };

  const setIp = (ip: string) => persist({ ...settings, ip });
  const setPort = (port: string) => persist({ ...settings, port });

  const baseUrl = settings.ip ? `http://${settings.ip}:${settings.port || '5000'}` : '';

  return (
    <SettingsContext.Provider value={{ ...settings, baseUrl, loaded, setIp, setPort }}>
      {children}
    </SettingsContext.Provider>
  );
}

export function useSettings() {
  const ctx = useContext(SettingsContext);
  if (!ctx) throw new Error('useSettings must be used inside SettingsProvider');
  return ctx;
}
