import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';

export type ThemeMode = 'light' | 'dark' | 'system';
export type AccentColor = 'amber' | 'emerald' | 'blue' | 'rose';
export type FontScale = 'compact' | 'standard' | 'large';
export type EnterKeyBehavior = 'enter' | 'mod-enter';

export type AppSettings = {
  theme: ThemeMode;
  accent: AccentColor;
  fontScale: FontScale;
  reduceMotion: boolean;
  enterKeyBehavior: EnterKeyBehavior;
  autoScrollChat: boolean;
  autoCollapseTrace: boolean;
};

export const SETTINGS_STORAGE_KEY = 'jobagent_settings';

export const DEFAULT_SETTINGS: AppSettings = {
  theme: 'system',
  accent: 'amber',
  fontScale: 'standard',
  reduceMotion: false,
  enterKeyBehavior: 'enter',
  autoScrollChat: true,
  autoCollapseTrace: true,
};

const APPEARANCE_KEYS: Array<keyof AppSettings> = ['theme', 'accent', 'fontScale', 'reduceMotion'];

type BrandPalette = Record<'50' | '100' | '200' | '300' | '400' | '500' | '600' | '700' | '800' | '900', string>;

export const ACCENT_OPTIONS: Array<{
  value: AccentColor;
  label: string;
  description: string;
  swatch: string;
  contrast: string;
  palette: BrandPalette;
}> = [
  {
    value: 'amber',
    label: '琥珀金',
    description: '温暖活力，默认品牌色',
    swatch: '#f59e0b',
    contrast: '#0f172a',
    palette: {
      '50': '#fffbeb',
      '100': '#fef3c7',
      '200': '#fde68a',
      '300': '#fcd34d',
      '400': '#fbbf24',
      '500': '#f59e0b',
      '600': '#d97706',
      '700': '#b45309',
      '800': '#92400e',
      '900': '#78350f',
    },
  },
  {
    value: 'emerald',
    label: '翡翠绿',
    description: '清爽自然，沉稳护眼',
    swatch: '#10b981',
    contrast: '#052e16',
    palette: {
      '50': '#ecfdf5',
      '100': '#d1fae5',
      '200': '#a7f3d0',
      '300': '#6ee7b7',
      '400': '#34d399',
      '500': '#10b981',
      '600': '#059669',
      '700': '#047857',
      '800': '#065f46',
      '900': '#064e3b',
    },
  },
  {
    value: 'blue',
    label: '晴空蓝',
    description: '理性专注，接近代码工具',
    swatch: '#3b82f6',
    contrast: '#ffffff',
    palette: {
      '50': '#eff6ff',
      '100': '#dbeafe',
      '200': '#bfdbfe',
      '300': '#93c5fd',
      '400': '#60a5fa',
      '500': '#3b82f6',
      '600': '#2563eb',
      '700': '#1d4ed8',
      '800': '#1e40af',
      '900': '#1e3a8a',
    },
  },
  {
    value: 'rose',
    label: '玫瑰红',
    description: '鲜明柔和，富有表现力',
    swatch: '#f43f5e',
    contrast: '#ffffff',
    palette: {
      '50': '#fff1f2',
      '100': '#ffe4e6',
      '200': '#fecdd3',
      '300': '#fda4af',
      '400': '#fb7185',
      '500': '#f43f5e',
      '600': '#e11d48',
      '700': '#be123c',
      '800': '#9f1239',
      '900': '#881337',
    },
  },
];

function isThemeMode(value: unknown): value is ThemeMode {
  return value === 'light' || value === 'dark' || value === 'system';
}

export function normalizeSettings(raw: unknown): AppSettings {
  const record = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {};
  return {
    theme: isThemeMode(record.theme) ? record.theme : DEFAULT_SETTINGS.theme,
    accent: ACCENT_OPTIONS.some((option) => option.value === record.accent)
      ? (record.accent as AccentColor)
      : DEFAULT_SETTINGS.accent,
    fontScale:
      record.fontScale === 'compact' || record.fontScale === 'standard' || record.fontScale === 'large'
        ? record.fontScale
        : DEFAULT_SETTINGS.fontScale,
    reduceMotion: typeof record.reduceMotion === 'boolean' ? record.reduceMotion : DEFAULT_SETTINGS.reduceMotion,
    enterKeyBehavior: record.enterKeyBehavior === 'mod-enter' ? 'mod-enter' : DEFAULT_SETTINGS.enterKeyBehavior,
    autoScrollChat:
      typeof record.autoScrollChat === 'boolean' ? record.autoScrollChat : DEFAULT_SETTINGS.autoScrollChat,
    autoCollapseTrace:
      typeof record.autoCollapseTrace === 'boolean' ? record.autoCollapseTrace : DEFAULT_SETTINGS.autoCollapseTrace,
  };
}

export function loadSettings(): AppSettings {
  try {
    const raw = window.localStorage.getItem(SETTINGS_STORAGE_KEY);
    return raw ? normalizeSettings(JSON.parse(raw)) : DEFAULT_SETTINGS;
  } catch {
    return DEFAULT_SETTINGS;
  }
}

export function resolveThemeMode(theme: ThemeMode, systemDark: boolean): 'light' | 'dark' {
  if (theme === 'system') return systemDark ? 'dark' : 'light';
  return theme;
}

function prefersDarkNow(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(prefers-color-scheme: dark)').matches
    : false;
}

export function applyAppearanceToDocument(settings: AppSettings, systemDark: boolean): 'light' | 'dark' {
  if (typeof document === 'undefined') return 'light';
  const resolved = resolveThemeMode(settings.theme, systemDark);
  const root = document.documentElement;
  root.classList.toggle('dark', resolved === 'dark');
  root.classList.toggle('reduce-motion', settings.reduceMotion);
  root.style.colorScheme = resolved;
  root.style.fontSize = settings.fontScale === 'compact' ? '14px' : settings.fontScale === 'large' ? '17px' : '';

  const accent = ACCENT_OPTIONS.find((option) => option.value === settings.accent) ?? ACCENT_OPTIONS[0];
  if (settings.accent === 'amber') {
    for (const shade of Object.keys(accent.palette)) {
      root.style.removeProperty(`--color-brand-${shade}`);
    }
    root.style.removeProperty('--brand-contrast');
  } else {
    for (const [shade, color] of Object.entries(accent.palette)) {
      root.style.setProperty(`--color-brand-${shade}`, color);
    }
    root.style.setProperty('--brand-contrast', accent.contrast);
  }

  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute('content', resolved === 'dark' ? '#020617' : '#f8fafc');
  return resolved;
}

type SettingsContextValue = {
  settings: AppSettings;
  resolvedTheme: 'light' | 'dark';
  systemDark: boolean;
  updateSettings: (patch: Partial<AppSettings>) => void;
  resetAppearance: () => void;
  resetSettings: () => void;
};

const noopUpdate: (patch: Partial<AppSettings>) => void = () => undefined;

const SettingsContext = createContext<SettingsContextValue>({
  settings: DEFAULT_SETTINGS,
  resolvedTheme: 'light',
  systemDark: false,
  updateSettings: noopUpdate,
  resetAppearance: () => undefined,
  resetSettings: () => undefined,
});

export function SettingsProvider({ children }: { children: ReactNode }) {
  const [settings, setSettings] = useState<AppSettings>(() => loadSettings());
  const [systemDark, setSystemDark] = useState<boolean>(() => prefersDarkNow());

  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return undefined;
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = (event: MediaQueryListEvent) => setSystemDark(event.matches);
    setSystemDark(media.matches);
    media.addEventListener?.('change', onChange);
    return () => media.removeEventListener?.('change', onChange);
  }, []);

  const resolvedTheme = resolveThemeMode(settings.theme, systemDark);

  useLayoutEffect(() => {
    applyAppearanceToDocument(settings, systemDark);
  }, [settings, systemDark]);

  useEffect(() => {
    try {
      window.localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(settings));
    } catch {
      // Ignore storage quota / private browsing errors.
    }
  }, [settings]);

  useEffect(() => {
    function onStorage(event: StorageEvent) {
      if (event.key !== SETTINGS_STORAGE_KEY) return;
      try {
        setSettings(event.newValue ? normalizeSettings(JSON.parse(event.newValue)) : DEFAULT_SETTINGS);
      } catch {
        // Ignore malformed cross-tab storage events.
      }
    }
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  const updateSettings = useCallback((patch: Partial<AppSettings>) => {
    setSettings((current) => normalizeSettings({ ...current, ...patch }));
  }, []);

  const resetAppearance = useCallback(() => {
    const patch: Partial<AppSettings> = {};
    for (const key of APPEARANCE_KEYS) {
      (patch as Record<string, unknown>)[key] = DEFAULT_SETTINGS[key];
    }
    updateSettings(patch);
  }, [updateSettings]);

  const resetSettings = useCallback(() => {
    setSettings(DEFAULT_SETTINGS);
  }, []);

  const value = useMemo<SettingsContextValue>(
    () => ({ settings, resolvedTheme, systemDark, updateSettings, resetAppearance, resetSettings }),
    [resolvedTheme, resetAppearance, resetSettings, settings, systemDark, updateSettings],
  );

  return <SettingsContext.Provider value={value}>{children}</SettingsContext.Provider>;
}

export function useSettings(): SettingsContextValue {
  return useContext(SettingsContext);
}
