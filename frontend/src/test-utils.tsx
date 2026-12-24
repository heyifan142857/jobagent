import { render, screen, type RenderOptions } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, type MemoryRouterProps } from 'react-router-dom';
import type { ReactElement, ReactNode } from 'react';
import { ChatProvider } from './lib/chatContext';
import { SettingsProvider } from './lib/settings';

type RenderWithRouterOptions = Omit<RenderOptions, 'wrapper'> & {
  routerProps?: MemoryRouterProps;
};

export function renderWithRouter(ui: ReactElement, { routerProps, ...options }: RenderWithRouterOptions = {}) {
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <MemoryRouter {...routerProps}>
        <SettingsProvider>
          <ChatProvider>{children}</ChatProvider>
        </SettingsProvider>
      </MemoryRouter>
    );
  }

  return render(ui, { wrapper: Wrapper, ...options });
}

export async function chooseSearchableOption(label: string, optionName: string) {
  const input = await screen.findByLabelText(label);
  await userEvent.click(input);
  await userEvent.clear(input);
  await userEvent.type(input, optionName);
  await userEvent.click(await screen.findByRole('option', { name: optionName }));
}

export function requestUrl(input: unknown): string {
  if (typeof input === 'string') return input;
  if (input instanceof URL) return input.href;
  if (typeof input === 'object' && input !== null && 'url' in input) {
    const url = (input as { url?: unknown }).url;
    if (typeof url === 'string') return url;
  }
  return '';
}

export function requestBody<T = Record<string, unknown>>(init: unknown): T {
  if (typeof init !== 'object' || init === null || !('body' in init)) {
    return {} as T;
  }
  const body = (init as { body?: unknown }).body;
  if (typeof body !== 'string' || !body) {
    return {} as T;
  }
  return JSON.parse(body) as T;
}
