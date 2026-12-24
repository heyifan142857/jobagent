import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SettingsPage } from './SettingsPage';
import { ChatProvider } from '@/lib/chatContext';
import { requestUrl } from '@/test-utils';
import { SETTINGS_STORAGE_KEY, SettingsProvider } from '@/lib/settings';

const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();

function jsonResponse(payload: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(payload), { status }));
}

function renderSettings(initialEntry = '/settings') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <SettingsProvider>
        <ChatProvider>
          <Routes>
            <Route path="/settings" element={<SettingsPage />} />
          </Routes>
        </ChatProvider>
      </SettingsProvider>
    </MemoryRouter>,
  );
}

describe('SettingsPage', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/runtime')) {
        return jsonResponse({
          llmConfigured: true,
          llmModel: 'test-model',
          zizaiJobsEnabled: false,
          zizaiConfigured: false,
          zizaiMissing: false,
        });
      }
      if (url.includes('/api/tools/agent')) return jsonResponse({ tools: [] });
      if (url.includes('/api/rag/imports')) return jsonResponse({ tasks: [] });
      if (url.includes('/api/rag/collections')) return jsonResponse({ collections: [] });
      return jsonResponse([]);
    });
    document.documentElement.classList.remove('dark', 'reduce-motion');
    document.documentElement.style.fontSize = '';
    document.documentElement.style.colorScheme = 'light';
  });

  it('offers day, night and system theme modes and applies dark mode immediately', async () => {
    renderSettings();
    expect(screen.getByRole('heading', { name: '系统设置' })).toBeInTheDocument();

    const night = screen.getByRole('radio', { name: /黑夜模式/ });
    await userEvent.click(night);
    expect(night).toHaveAttribute('aria-checked', 'true');
    expect(document.documentElement.classList.contains('dark')).toBe(true);

    await waitFor(() => {
      const saved = JSON.parse(window.localStorage.getItem(SETTINGS_STORAGE_KEY) || '{}') as { theme?: string };
      expect(saved.theme).toBe('dark');
    });

    await userEvent.click(screen.getByRole('radio', { name: /白天模式/ }));
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    expect(document.documentElement.style.colorScheme).toBe('light');

    await userEvent.click(screen.getByRole('radio', { name: /跟随系统/ }));
    expect(screen.getByRole('radio', { name: /跟随系统/ })).toHaveAttribute('aria-checked', 'true');
  });

  it('supports accent color, font size and reduce motion preferences', async () => {
    renderSettings();
    await userEvent.click(screen.getByRole('radio', { name: /晴空蓝/ }));
    expect(document.documentElement.style.getPropertyValue('--color-brand-500')).toBe('#3b82f6');
    expect(document.documentElement.style.getPropertyValue('--brand-contrast')).toBe('#ffffff');

    await userEvent.click(screen.getByRole('radio', { name: /大号/ }));
    expect(document.documentElement.style.fontSize).toBe('17px');

    const reduceMotion = screen.getByRole('switch', { name: '减少界面动效' });
    await userEvent.click(reduceMotion);
    expect(document.documentElement.classList.contains('reduce-motion')).toBe(true);

    await userEvent.click(screen.getByRole('button', { name: '恢复默认外观' }));
    expect(document.documentElement.classList.contains('reduce-motion')).toBe(false);
    expect(document.documentElement.style.fontSize).toBe('');
  });

  it('syncs chat preferences including shortcut and trace auto-collapse options', async () => {
    renderSettings();
    await userEvent.click(screen.getByRole('tab', { name: '对话偏好' }));

    await userEvent.click(screen.getByRole('radio', { name: 'Ctrl / ⌘ + Enter 发送' }));
    const autoCollapse = screen.getByRole('switch', { name: '完成后收起 Agent 过程' });
    expect(autoCollapse).toHaveAttribute('aria-checked', 'true');
    await userEvent.click(autoCollapse);
    expect(autoCollapse).toHaveAttribute('aria-checked', 'false');

    await userEvent.click(screen.getByRole('switch', { name: '跨会话记忆读取' }));
    expect(screen.getByRole('switch', { name: '跨会话记忆读取' })).toHaveAttribute('aria-checked', 'false');
  });

  it('embeds tools management inside settings via tab query or legacy /tools entry', async () => {
    renderSettings('/settings?tab=tools');
    expect(await screen.findByText('知识库管理')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: '工具管理' })).toHaveAttribute('aria-selected', 'true');
  });

  it('loads runtime information and shows logo with version badge in the system info tab', async () => {
    renderSettings();
    await userEvent.click(screen.getByRole('tab', { name: '系统信息' }));
    expect(await screen.findByText('test-model')).toBeInTheDocument();
    expect(screen.getByText('已接入')).toBeInTheDocument();
    expect(screen.getByAltText('JobAgent 标志')).toBeInTheDocument();
    expect(screen.getByText('v1.0.0')).toBeInTheDocument();
  });
});
