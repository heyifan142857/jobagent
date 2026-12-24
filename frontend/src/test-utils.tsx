import { render, screen, type RenderOptions } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, type MemoryRouterProps } from 'react-router-dom';
import type { ReactElement, ReactNode } from 'react';
import { ChatProvider } from './lib/chatContext';

type RenderWithRouterOptions = Omit<RenderOptions, 'wrapper'> & {
  routerProps?: MemoryRouterProps;
};

export function renderWithRouter(
  ui: ReactElement,
  { routerProps, ...options }: RenderWithRouterOptions = {},
) {
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <MemoryRouter {...routerProps}>
        <ChatProvider>{children}</ChatProvider>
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
