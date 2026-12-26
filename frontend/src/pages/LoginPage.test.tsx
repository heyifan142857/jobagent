import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '@/lib/authContext';
import { requestUrl } from '@/test-utils';
import { LoginPage } from './LoginPage';

const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();

function jsonResponse(payload: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(payload), { status, headers: { 'Content-Type': 'application/json' } }),
  );
}

function renderLogin(initialEntry = '/login') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/chat" element={<div>聊天主页</div>} />
          <Route path="/memory" element={<div>记忆页</div>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('LoginPage', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
  });

  it('shows server error message when login fails', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/auth/me')) return jsonResponse({ detail: '请先登录' }, 401);
      if (url.includes('/api/auth/login')) return jsonResponse({ detail: '用户名或密码错误' }, 401);
      return jsonResponse({});
    });
    renderLogin();

    await userEvent.type(await screen.findByLabelText('用户名'), 'alice');
    await userEvent.type(screen.getByLabelText('密码'), 'password123');
    await userEvent.click(screen.getByRole('button', { name: '登录' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('用户名或密码错误');
    const loginCall = fetchMock.mock.calls.find(([input]) => requestUrl(input).includes('/api/auth/login'));
    expect(loginCall?.[1]?.credentials).toBe('include');
  });

  it('logs in and navigates to original target', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/auth/me')) return jsonResponse({ detail: '请先登录' }, 401);
      if (url.includes('/api/auth/login')) {
        return jsonResponse({ user: { id: 'u1', username: 'alice', displayName: 'Alice', role: 'user' } });
      }
      return jsonResponse({});
    });
    renderLogin('/login?redirect=/memory');

    await userEvent.type(await screen.findByLabelText('用户名'), 'alice');
    await userEvent.type(screen.getByLabelText('密码'), 'password123');
    await userEvent.click(screen.getByRole('button', { name: '登录' }));

    await waitFor(() => expect(screen.getByText('记忆页')).toBeInTheDocument());
  });

  it('toggles password visibility without submitting the form', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/auth/me')) return jsonResponse({ detail: '请先登录' }, 401);
      return jsonResponse({});
    });
    renderLogin();

    const passwordInput = await screen.findByLabelText('密码');
    expect(passwordInput).toHaveAttribute('type', 'password');

    await userEvent.type(passwordInput, 'password123');
    await userEvent.click(screen.getByRole('button', { name: '显示密码' }));
    expect(passwordInput).toHaveAttribute('type', 'text');

    await userEvent.click(screen.getByRole('button', { name: '隐藏密码' }));
    expect(passwordInput).toHaveAttribute('type', 'password');
    expect(fetchMock.mock.calls.some(([input]) => requestUrl(input).includes('/api/auth/login'))).toBe(false);
  });
});
