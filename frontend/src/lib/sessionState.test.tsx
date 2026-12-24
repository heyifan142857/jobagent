import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { readSessionState, setSessionStates, useSessionState } from './sessionState';

describe('useSessionState', () => {
  it('keeps sibling components in sync and persists writes immediately', () => {
    function Writer() {
      const [value, setValue] = useSessionState('shared-test-key', '');
      return (
        <button type="button" onClick={() => setValue((prev) => `${prev}a`)}>
          append-{value}
        </button>
      );
    }
    function Reader() {
      const [value] = useSessionState('shared-test-key', '');
      return <span data-testid="reader">{value}</span>;
    }

    render(
      <>
        <Writer />
        <Reader />
      </>,
    );

    const button = screen.getByRole('button');
    act(() => {
      fireEvent.click(button);
      fireEvent.click(button);
    });

    expect(screen.getByTestId('reader')).toHaveTextContent('aa');
    expect(readSessionState('shared-test-key', '')).toBe('aa');
  });

  it('notifies mounted subscribers when external batch actions update keys', () => {
    function Consumer() {
      const [value] = useSessionState('jobagent:start:targetRole', '');
      return <span data-testid="role-value">{value || 'empty'}</span>;
    }

    render(<Consumer />);
    expect(screen.getByTestId('role-value')).toHaveTextContent('empty');

    act(() => {
      setSessionStates({ 'jobagent:start:targetRole': '后端开发工程师' });
    });

    expect(screen.getByTestId('role-value')).toHaveTextContent('后端开发工程师');
    expect(readSessionState('jobagent:start:targetRole', '')).toBe('后端开发工程师');
  });
});
