import { useCallback, useState, type Dispatch, type SetStateAction } from 'react';
import { useStore } from 'zustand';
import { createStore, type StoreApi } from 'zustand/vanilla';

type SessionValues = Record<string, unknown>;
type SessionStore = StoreApi<SessionValues>;

const storesByStorage = new WeakMap<Storage, SessionStore>();
let memoryStore: SessionStore | null = null;

function getSessionStorage(): Storage | null {
  return typeof window === 'undefined' ? null : window.sessionStorage;
}

function parseStored(raw: string | null): unknown {
  if (raw === null) return undefined;
  try {
    return JSON.parse(raw);
  } catch {
    return undefined;
  }
}

function resolveInitialValue<T>(initialValue: T | (() => T)): T {
  return typeof initialValue === 'function' ? (initialValue as () => T)() : initialValue;
}

function getStoreForStorage(storage: Storage): SessionStore {
  let store = storesByStorage.get(storage);
  if (!store) {
    const initialValues: SessionValues = {};
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (key) {
        const value = parseStored(storage.getItem(key));
        if (value !== undefined) {
          initialValues[key] = value;
        }
      }
    }
    store = createStore<SessionValues>()(() => initialValues);
    storesByStorage.set(storage, store);
  }
  return store;
}

function getSessionStore(): SessionStore {
  const storage = getSessionStorage();
  if (storage) {
    return getStoreForStorage(storage);
  }
  memoryStore ??= createStore<SessionValues>()(() => ({}));
  return memoryStore;
}

function ensureKey(store: SessionStore, key: string, initialValue: unknown): void {
  if (Object.prototype.hasOwnProperty.call(store.getState(), key)) {
    return;
  }
  const stored = parseStored(getSessionStorage()?.getItem(key) ?? null);
  store.setState({ [key]: stored !== undefined ? stored : resolveInitialValue(initialValue) });
}

export function readSessionState<T>(key: string, initialValue: T | (() => T)): T {
  const stored = parseStored(getSessionStorage()?.getItem(key) ?? null);
  return (stored !== undefined ? stored : resolveInitialValue(initialValue)) as T;
}

export function applySessionStateChanges(patch: Record<string, unknown>, removeKeys: readonly string[] = []): void {
  const storage = getSessionStorage();
  const statePatch: SessionValues = { ...patch };

  for (const key of removeKeys) {
    storage?.removeItem(key);
    statePatch[key] = undefined;
  }
  if (storage) {
    for (const [key, value] of Object.entries(patch)) {
      try {
        storage.setItem(key, JSON.stringify(value));
      } catch {
        // Storage can fail in private mode or when quota is exceeded.
      }
    }
  }
  getSessionStore().setState(statePatch);
}

export function setSessionStates(patch: Record<string, unknown>): void {
  applySessionStateChanges(patch);
}

export function removeSessionStates(keys: readonly string[]): void {
  applySessionStateChanges({}, keys);
}

export function removeSessionState(key: string) {
  removeSessionStates([key]);
}

export function listSessionStateKeys(): string[] {
  const keys = new Set<string>(Object.keys(getSessionStore().getState()));
  const storage = getSessionStorage();
  if (storage) {
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (key) keys.add(key);
    }
  }
  return Array.from(keys);
}

export function useSessionState<T>(key: string, initialValue: T | (() => T)): [T, Dispatch<SetStateAction<T>>] {
  const store = getSessionStore();
  ensureKey(store, key, initialValue);
  const stored = useStore(store, (state) => state[key]);
  const [fallback] = useState(() => resolveInitialValue(initialValue));
  const value = (stored !== undefined ? stored : fallback) as T;

  const setValue = useCallback<Dispatch<SetStateAction<T>>>(
    (action) => {
      const raw = store.getState()[key];
      const current = (raw !== undefined ? raw : fallback) as T;
      const next = typeof action === 'function' ? (action as (prev: T) => T)(current) : action;
      applySessionStateChanges({ [key]: next });
    },
    [store, key, fallback],
  );

  return [value, setValue];
}
