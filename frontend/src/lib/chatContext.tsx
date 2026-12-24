import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  type Dispatch,
  type ReactNode,
  type SetStateAction,
} from 'react';
import { useStore } from 'zustand';
import { useShallow } from 'zustand/react/shallow';
import { createStore, type StoreApi } from 'zustand/vanilla';

import { clearSessionFiles } from './fileSession';
import type { ChatAction, ChatResponse, ResumeUploadResponse, TraceStep } from './types';
import { clearAllWorkflowSessionStorage } from './syncWorkflowStoresFromChatResume';

export type MessageMeta = {
  role: 'user' | 'assistant';
  content: string;
  actions?: ChatAction[];
  activeSpecialist?: ChatResponse['activeSpecialist'];
  matchData?: ChatResponse['match'];
  resumeData?: ChatResponse['resume'];
  interviewData?: ChatResponse['interview'];
  sources?: ChatResponse['sources'];
  streaming?: boolean;
  trace?: TraceStep[];
  traceDurationMs?: number | null;
  traceStartedAt?: number;
  traceOutcome?: 'completed' | 'stopped' | 'error';
};

export type AgentPreferences = {
  crossSessionRetrievalEnabled: boolean;
};

export type ProfileState = {
  name: string;
  targetRole: string;
  skills: string[];
  uploadFileName?: string;
  resumeUploaded: boolean;
};

export type PendingView = {
  type: 'match' | 'resume' | 'interview';
  label: string;
};

type ChatData = {
  messages: MessageMeta[];
  profile: ProfileState;
  resumeText: string | null;
  sessionId: number | null;
  streamTrace: TraceStep[];
  chatDurationMs: number | null;
  loading: boolean;
  uploadingResume: boolean;
  input: string;
  pendingViews: PendingView[];
  agentPreferences: AgentPreferences;
  workflowResumeSyncTick: number;
};

type ChatActions = {
  setMessages: Dispatch<SetStateAction<MessageMeta[]>>;
  setProfile: Dispatch<SetStateAction<ProfileState>>;
  setResumeText: Dispatch<SetStateAction<string | null>>;
  setSessionId: Dispatch<SetStateAction<number | null>>;
  setStreamTrace: Dispatch<SetStateAction<TraceStep[]>>;
  setChatDurationMs: Dispatch<SetStateAction<number | null>>;
  setLoading: Dispatch<SetStateAction<boolean>>;
  setUploadingResume: Dispatch<SetStateAction<boolean>>;
  setInput: Dispatch<SetStateAction<string>>;
  setPendingViews: Dispatch<SetStateAction<PendingView[]>>;
  setAgentPreferences: Dispatch<SetStateAction<AgentPreferences>>;
  clearAll: () => void;
  bumpWorkflowResumeSync: () => void;
};

export type ChatContextValue = ChatData & ChatActions;

type ChatStore = StoreApi<ChatData>;

const ChatStoreContext = createContext<ChatStore | null>(null);
let fallbackChatStore: ChatStore | null = null;

const STORAGE_KEY = 'jobagent_chat_state';
const PERSIST_DEBOUNCE_MS = 120;

const DEFAULT_AGENT_PREFERENCES: AgentPreferences = {
  crossSessionRetrievalEnabled: true,
};

const DEFAULT_PROFILE: ProfileState = {
  name: '',
  targetRole: '',
  skills: [],
  uploadFileName: undefined,
  resumeUploaded: false,
};

function normalizeProfile(profile?: Partial<ProfileState> | null): ProfileState {
  return {
    name: profile?.name ?? '',
    targetRole: profile?.targetRole ?? '',
    skills: Array.from(new Set((profile?.skills ?? []).map((skill) => String(skill).trim()).filter(Boolean))),
    uploadFileName: profile?.uploadFileName,
    resumeUploaded: profile?.resumeUploaded ?? false,
  };
}

type PersistedState = Omit<ChatData, 'streamTrace' | 'loading' | 'uploadingResume' | 'workflowResumeSyncTick'>;

function snapshotForPersist(state: ChatData): PersistedState {
  return {
    messages: state.messages,
    profile: state.profile,
    resumeText: state.resumeText,
    sessionId: state.sessionId,
    input: state.input,
    pendingViews: state.pendingViews,
    agentPreferences: state.agentPreferences,
    chatDurationMs: state.chatDurationMs ?? null,
  };
}

function writePersisted(state: ChatData): void {
  try {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(snapshotForPersist(state)));
  } catch {
    // quota exceeded, ignore
  }
}

function loadState(): Partial<ChatData> {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (!raw) {
      return {};
    }
    const parsed = JSON.parse(raw) as Partial<PersistedState>;
    return {
      messages: parsed.messages ?? [],
      profile: normalizeProfile(parsed.profile),
      resumeText: parsed.resumeText ?? null,
      sessionId: parsed.sessionId ?? null,
      input: parsed.input ?? '',
      pendingViews: parsed.pendingViews ?? [],
      agentPreferences: parsed.agentPreferences ?? DEFAULT_AGENT_PREFERENCES,
      chatDurationMs: parsed.chatDurationMs ?? null,
    };
  } catch {
    return {};
  }
}

function applySet<T>(action: SetStateAction<T>, current: T): T {
  return typeof action === 'function' ? (action as (prev: T) => T)(current) : action;
}

function createChatActions(store: ChatStore): ChatActions {
  return {
    setMessages: (action) => store.setState((s) => ({ messages: applySet(action, s.messages) })),
    setProfile: (action) => store.setState((s) => ({ profile: applySet(action, s.profile) })),
    setResumeText: (action) => store.setState((s) => ({ resumeText: applySet(action, s.resumeText) })),
    setSessionId: (action) => store.setState((s) => ({ sessionId: applySet(action, s.sessionId) })),
    setStreamTrace: (action) => store.setState((s) => ({ streamTrace: applySet(action, s.streamTrace) })),
    setChatDurationMs: (action) => store.setState((s) => ({ chatDurationMs: applySet(action, s.chatDurationMs) })),
    setLoading: (action) => store.setState((s) => ({ loading: applySet(action, s.loading) })),
    setUploadingResume: (action) => store.setState((s) => ({ uploadingResume: applySet(action, s.uploadingResume) })),
    setInput: (action) => store.setState((s) => ({ input: applySet(action, s.input) })),
    setPendingViews: (action) => store.setState((s) => ({ pendingViews: applySet(action, s.pendingViews) })),
    setAgentPreferences: (action) =>
      store.setState((s) => ({ agentPreferences: applySet(action, s.agentPreferences) })),
    clearAll: () => {
      clearAllWorkflowSessionStorage();
      clearSessionFiles();
      try {
        window.sessionStorage.removeItem(STORAGE_KEY);
        window.localStorage.removeItem(STORAGE_KEY);
      } catch {
        // ignore
      }
      store.setState({
        messages: [],
        profile: DEFAULT_PROFILE,
        resumeText: null,
        sessionId: null,
        streamTrace: [],
        chatDurationMs: null,
        loading: false,
        uploadingResume: false,
        input: '',
        pendingViews: [],
        agentPreferences: DEFAULT_AGENT_PREFERENCES,
        workflowResumeSyncTick: 0,
      });
    },
    bumpWorkflowResumeSync: () => store.setState((s) => ({ workflowResumeSyncTick: s.workflowResumeSyncTick + 1 })),
  };
}

export function ChatProvider({ children }: { children: ReactNode }) {
  const [store] = useState<ChatStore>(() =>
    createStore<ChatData>()(() => ({
      messages: [],
      profile: DEFAULT_PROFILE,
      resumeText: null,
      sessionId: null,
      streamTrace: [],
      chatDurationMs: null,
      loading: false,
      uploadingResume: false,
      input: '',
      pendingViews: [],
      agentPreferences: DEFAULT_AGENT_PREFERENCES,
      workflowResumeSyncTick: 0,
      ...loadState(),
    })),
  );

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    const schedulePersist = () => {
      if (store.getState().loading) {
        return;
      }
      if (timer !== null) {
        clearTimeout(timer);
      }
      timer = setTimeout(() => {
        timer = null;
        writePersisted(store.getState());
      }, PERSIST_DEBOUNCE_MS);
    };
    const unsubscribe = store.subscribe((state, prev) => {
      if (state.loading) {
        if (timer !== null) {
          clearTimeout(timer);
          timer = null;
        }
        return;
      }
      if (
        state.messages !== prev.messages ||
        state.profile !== prev.profile ||
        state.resumeText !== prev.resumeText ||
        state.sessionId !== prev.sessionId ||
        state.input !== prev.input ||
        state.pendingViews !== prev.pendingViews ||
        state.agentPreferences !== prev.agentPreferences ||
        state.chatDurationMs !== prev.chatDurationMs ||
        prev.loading !== state.loading
      ) {
        schedulePersist();
      }
    });

    return () => {
      if (timer !== null) {
        clearTimeout(timer);
      }
      unsubscribe();
      if (!store.getState().loading) {
        writePersisted(store.getState());
      }
    };
  }, [store]);

  return <ChatStoreContext.Provider value={store}>{children}</ChatStoreContext.Provider>;
}

function useChatStoreApi(): ChatStore {
  const fromContext = useContext(ChatStoreContext);
  if (fromContext) {
    return fromContext;
  }
  fallbackChatStore ??= createStore<ChatData>()(() => ({
    messages: [],
    profile: DEFAULT_PROFILE,
    resumeText: null,
    sessionId: null,
    streamTrace: [],
    chatDurationMs: null,
    loading: false,
    uploadingResume: false,
    input: '',
    pendingViews: [],
    agentPreferences: DEFAULT_AGENT_PREFERENCES,
    workflowResumeSyncTick: 0,
  }));
  return fallbackChatStore;
}

export function useChatContext(): ChatContextValue {
  const store = useChatStoreApi();
  const state = useStore(store);
  const actions = useMemo(() => createChatActions(store), [store]);
  return useMemo(() => ({ ...state, ...actions }), [state, actions]);
}

export function useChatProfile(): { profile: ProfileState; resumeText: string | null } {
  const store = useChatStoreApi();
  return useStore(
    store,
    useShallow((s) => ({ profile: s.profile, resumeText: s.resumeText })),
  );
}

export function useWorkflowResumeSyncTick(): number {
  const store = useChatStoreApi();
  return useStore(store, (s) => s.workflowResumeSyncTick);
}

export function useChatSessionId(): number | null {
  const store = useChatStoreApi();
  return useStore(store, (s) => s.sessionId);
}

export function useChatResumeSync(): {
  getChatSessionId: () => number | null;
  syncUploadedResume: (result: ResumeUploadResponse, fileName: string) => void;
  clearChatResume: () => void;
} {
  const store = useChatStoreApi();
  return useMemo(
    () => ({
      getChatSessionId: () => store.getState().sessionId,
      syncUploadedResume: (result, fileName) => {
        store.setState((s) => ({
          sessionId: result.sessionId ?? s.sessionId,
          resumeText: result.extractedText,
          profile: {
            ...s.profile,
            uploadFileName: fileName,
            resumeUploaded: true,
          },
        }));
      },
      clearChatResume: () => {
        store.setState((s) => ({
          resumeText: null,
          profile: {
            ...s.profile,
            uploadFileName: undefined,
            resumeUploaded: false,
          },
        }));
      },
    }),
    [store],
  );
}
