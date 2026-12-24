import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryPage } from './MemoryPage';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('clears only after confirmation and reloads the current profile', async () => {
  let cleared = false;
  const fetcher = vi.fn(async (input: string, init?: RequestInit) => {
    if (input.includes('/memory/clear')) {
      expect(JSON.parse(String(init?.body))).toEqual({ confirm: true, expectedUserId: 'default-user' });
      cleared = true;
      return Response.json({ cleared: true });
    }
    if (input.includes('/memory/profile')) {
      return Response.json({ profile: { userId: 'default-user', basicInfo: {}, skills: cleared ? [] : ['Java'] } });
    }
    return Response.json({ items: [] });
  });
  vi.stubGlobal('fetch', fetcher);
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  render(<MemoryPage />);
  await screen.findByDisplayValue('Java');
  const clear = screen.getByRole('button', { name: '一键清空记忆' });
  fireEvent.click(clear);
  expect(confirm).toHaveBeenCalledOnce();
  expect(cleared).toBe(false);
  fireEvent.click(clear);
  await screen.findByText('已清空当前画像的长期记忆。');
  await waitFor(() => expect(screen.queryByDisplayValue('Java')).toBeNull());
  expect(cleared).toBe(true);
});
