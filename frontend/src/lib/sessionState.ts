import { useEffect, useState, type Dispatch, type SetStateAction } from 'react';

function resolveInitialValue<T>(initialValue: T | (() => T)) {
  return typeof initialValue === 'function' ? (initialValue as () => T)() : initialValue;
}

function getSessionStorage() {
  return typeof window === 'undefined' ? null : window.sessionStorage;
}

export function readSessionState<T>(key: string, initialValue: T | (() => T)): T {
  try {
    const raw = getSessionStorage()?.getItem(key);
    if (!raw) {
      return resolveInitialValue(initialValue);
    }
    return JSON.parse(raw) as T;
  } catch {
    return resolveInitialValue(initialValue);
  }
}

export function useSessionState<T>(key: string, initialValue: T | (() => T)): [T, Dispatch<SetStateAction<T>>] {
  const [value, setValue] = useState<T>(() => readSessionState(key, initialValue));

  useEffect(() => {
    try {
      getSessionStorage()?.setItem(key, JSON.stringify(value));
    } catch {
      // Storage can fail in private mode or when quota is exceeded.
    }
  }, [key, value]);

  return [value, setValue];
}

export function removeSessionState(key: string) {
  try {
    getSessionStorage()?.removeItem(key);
  } catch {
    // ignore
  }
}
