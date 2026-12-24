import { renderHook, act } from '@testing-library/react';
import type { ReactNode } from 'react';

import { DEFAULT_SETTINGS, SettingsProvider, useSettings } from './settings';

describe('SettingsProvider', () => {
  it('loads normalized settings and persists updates to localStorage', () => {
    window.localStorage.setItem('jobagent_settings', JSON.stringify({ theme: 'dark', enterKeyBehavior: 'mod-enter' }));
    const wrapper = ({ children }: { children: ReactNode }) => <SettingsProvider>{children}</SettingsProvider>;
    const { result } = renderHook(() => useSettings(), { wrapper });

    expect(result.current.settings.theme).toBe('dark');
    expect(result.current.settings.enterKeyBehavior).toBe('mod-enter');
    expect(result.current.settings.autoScrollChat).toBe(true);

    act(() => result.current.updateSettings({ fontScale: 'compact' }));
    const saved = JSON.parse(window.localStorage.getItem('jobagent_settings') || '{}') as Record<string, unknown>;
    expect(saved.fontScale).toBe('compact');
  });

  it('resetSettings restores defaults and removes dark class', () => {
    const wrapper = ({ children }: { children: ReactNode }) => <SettingsProvider>{children}</SettingsProvider>;
    const { result } = renderHook(() => useSettings(), { wrapper });

    act(() => result.current.updateSettings({ theme: 'dark' }));
    expect(document.documentElement.classList.contains('dark')).toBe(true);

    act(() => result.current.resetSettings());
    expect(result.current.settings).toEqual(DEFAULT_SETTINGS);
    expect(document.documentElement.classList.contains('dark')).toBe(false);
  });
});
