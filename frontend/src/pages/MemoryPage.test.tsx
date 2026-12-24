import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryPage } from './MemoryPage';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function parseBody(init?: RequestInit): unknown {
  return JSON.parse(typeof init?.body === 'string' ? init.body : '{}') as unknown;
}

it('clears only after confirmation and reloads the current profile', async () => {
  let cleared = false;
  const fetcher = vi.fn((input: string, init?: RequestInit) => {
    if (input.includes('/memory/clear')) {
      expect(parseBody(init)).toEqual({ confirm: true, expectedUserId: 'default-user' });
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

it('sends one batch and preserves both drafts if another editor changed a field', async () => {
  const patches: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string, init?: RequestInit) => {
      if (init?.method === 'PATCH') {
        patches.push(parseBody(init));
        return Response.json({ detail: '画像已在其他地方修改' }, { status: 409 });
      }
      if (input.includes('/memory/profile')) {
        return Response.json({ profile: { userId: 'person:Lin', basicInfo: { name: 'Lin' }, skills: ['Java'] } });
      }
      return Response.json({ items: [] });
    }),
  );
  render(<MemoryPage />);
  fireEvent.change(await screen.findByDisplayValue('Java'), { target: { value: 'Rust' } });
  fireEvent.change(screen.getByDisplayValue('Lin'), { target: { value: '林' } });
  fireEvent.click(screen.getByRole('button', { name: '保存全部 (2)' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('画像已在其他地方修改');
  expect(patches).toEqual([
    {
      expectedUserId: 'person:Lin',
      changes: [
        expect.objectContaining({ path: 'basicInfo.name', expectedValue: 'Lin', value: '林' }),
        expect.objectContaining({ path: 'skills', expectedValue: ['Java'], value: ['Rust'] }),
      ],
    },
  ]);
  expect(screen.getByDisplayValue('Rust')).toBeInTheDocument();
  expect(screen.getByDisplayValue('林')).toBeInTheDocument();
});


it('bulk-writes legacy pending suggestions and hides pending section when empty', async () => {
  let remaining = [
    { id: 1, userId: 'default-user', sourceType: 'resume_upload', operation: 'update', path: 'skills', oldValue: [], newValue: ['Go'], reason: '旧建议', evidence: [], status: 'pending' },
  ];
  const fetcher = vi.fn((input: string, init?: RequestInit) => {
    if (input.includes('/memory/pending/accept-all') && init?.method === 'POST') {
      remaining = [];
      return Response.json({ acceptedCount: 1, conflictIds: [] });
    }
    if (input.includes('/memory/profile')) {
      return Response.json({ profile: { userId: 'default-user', basicInfo: {}, skills: [] }, notes: [], config: { profile_write: true } });
    }
    if (input.includes('/memory/pending')) return Response.json({ items: remaining });
    if (input.includes('/memory/events')) return Response.json({ items: [] });
    return Response.json({ items: [] });
  });
  vi.stubGlobal('fetch', fetcher);

  render(<MemoryPage />);
  fireEvent.click(await screen.findByRole('button', { name: '更新历史' }));
  const bulk = await screen.findByRole('button', { name: '一键全部写入' });
  fireEvent.click(bulk);
  await screen.findByText('已自动写入 1 条历史记忆建议。');
  await waitFor(() => expect(screen.queryByRole('button', { name: '一键全部写入' })).toBeNull());
});
