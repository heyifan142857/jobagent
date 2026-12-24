import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react';
import { removeSessionFile } from './fileSession';
import type { ChatAction, ChatResponse, TraceStep } from './types';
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

export type ChatContextValue = {
  messages: MessageMeta[];
  setMessages: React.Dispatch<React.SetStateAction<MessageMeta[]>>;
  profile: ProfileState;
  setProfile: React.Dispatch<React.SetStateAction<ProfileState>>;
  resumeText: string | null;
  setResumeText: React.Dispatch<React.SetStateAction<string | null>>;
  sessionId: number | null;
  setSessionId: React.Dispatch<React.SetStateAction<number | null>>;
  streamTrace: TraceStep[];
  setStreamTrace: React.Dispatch<React.SetStateAction<TraceStep[]>>;
  chatDurationMs: number | null;
  setChatDurationMs: React.Dispatch<React.SetStateAction<number | null>>;
  loading: boolean;
  setLoading: React.Dispatch<React.SetStateAction<boolean>>;
  uploadingResume: boolean;
  setUploadingResume: React.Dispatch<React.SetStateAction<boolean>>;
  input: string;
  setInput: React.Dispatch<React.SetStateAction<string>>;
  pendingViews: PendingView[];
  setPendingViews: React.Dispatch<React.SetStateAction<PendingView[]>>;
  agentPreferences: AgentPreferences;
  setAgentPreferences: React.Dispatch<React.SetStateAction<AgentPreferences>>;
  clearAll: () => void;
  /** 对话内同步简历到一键开始/简历页后递增，供各页在已挂载时拉取 sessionStorage */
  workflowResumeSyncTick: number;
  bumpWorkflowResumeSync: () => void;
};

const ChatContext = createContext<ChatContextValue | null>(null);

const STORAGE_KEY = 'jobagent_chat_state';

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

type PersistedState = {
  messages: MessageMeta[];
  profile: ProfileState;
  resumeText: string | null;
  sessionId: number | null;
  input: string;
  pendingViews: PendingView[];
  agentPreferences: AgentPreferences;
  workflowResumeSyncTick?: number;
  chatDurationMs?: number | null;
};

function serializeState(state: PersistedState): string {
  const serializable: PersistedState = {
    messages: state.messages,
    profile: state.profile,
    resumeText: state.resumeText,
    sessionId: state.sessionId,
    input: state.input,
    pendingViews: state.pendingViews,
    agentPreferences: state.agentPreferences,
    workflowResumeSyncTick: state.workflowResumeSyncTick,
    chatDurationMs: state.chatDurationMs ?? null,
  };
  return JSON.stringify(serializable);
}

function loadState(): PersistedState | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (!raw) {
      return null;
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
      workflowResumeSyncTick: parsed.workflowResumeSyncTick,
      chatDurationMs: parsed.chatDurationMs ?? null,
    };
  } catch {
    return null;
  }
}

export function ChatProvider({ children }: { children: ReactNode }) {
  const [saved] = useState<PersistedState | null>(() => loadState());
  const [messages, setMessages] = useState<MessageMeta[]>(() => saved?.messages ?? []);
  const [profile, setProfile] = useState<ProfileState>(() => normalizeProfile(saved?.profile));
  const [resumeText, setResumeText] = useState<string | null>(() => saved?.resumeText ?? null);
  const [sessionId, setSessionId] = useState<number | null>(() => saved?.sessionId ?? null);
  const [streamTrace, setStreamTrace] = useState<TraceStep[]>([]);
  const [chatDurationMs, setChatDurationMs] = useState<number | null>(() => saved?.chatDurationMs ?? null);
  const [loading, setLoading] = useState(false);
  const [uploadingResume, setUploadingResume] = useState(false);
  const [input, setInput] = useState(() => saved?.input ?? '');
  const [pendingViews, setPendingViews] = useState<PendingView[]>(() => saved?.pendingViews ?? []);
  const [agentPreferences, setAgentPreferences] = useState<AgentPreferences>(
    () => saved?.agentPreferences ?? DEFAULT_AGENT_PREFERENCES,
  );
  const [workflowResumeSyncTick, setWorkflowResumeSyncTick] = useState(() => saved?.workflowResumeSyncTick ?? 0);

  const bumpWorkflowResumeSync = useCallback(() => {
    setWorkflowResumeSyncTick((n) => n + 1);
  }, []);

  useEffect(() => {
    const state: PersistedState = {
      messages,
      profile,
      resumeText,
      sessionId,
      input,
      pendingViews,
      agentPreferences,
      workflowResumeSyncTick,
      chatDurationMs,
    };
    try {
      window.sessionStorage.setItem(STORAGE_KEY, serializeState(state));
    } catch {
      // quota exceeded, ignore
    }
  }, [agentPreferences, input, messages, profile, resumeText, sessionId, pendingViews, workflowResumeSyncTick, chatDurationMs]);

  const clearAll = useCallback(() => {
    setMessages([]);
    setProfile(DEFAULT_PROFILE);
    setResumeText(null);
    setSessionId(null);
    setStreamTrace([]);
    setChatDurationMs(null);
    setInput('');
    setPendingViews([]);
    setAgentPreferences(DEFAULT_AGENT_PREFERENCES);
    setWorkflowResumeSyncTick(0);
    clearAllWorkflowSessionStorage();
    removeSessionFile('jobagent:start:selectedUploadFile');
    removeSessionFile('jobagent:resume:selectedUploadFile');
    removeSessionFile('jobagent:interview:selectedUploadFile');
    try {
      window.sessionStorage.removeItem(STORAGE_KEY);
      window.localStorage.removeItem(STORAGE_KEY);
    } catch {
      // ignore
    }
  }, []);

  return (
    <ChatContext.Provider
      value={{
        messages,
        setMessages,
        profile,
        setProfile,
        resumeText,
        setResumeText,
        sessionId,
        setSessionId,
        streamTrace,
        setStreamTrace,
        chatDurationMs,
        setChatDurationMs,
        loading,
        setLoading,
        uploadingResume,
        setUploadingResume,
        input,
        setInput,
        pendingViews,
        setPendingViews,
        agentPreferences,
        setAgentPreferences,
        clearAll,
        workflowResumeSyncTick,
        bumpWorkflowResumeSync,
      }}
    >
      {children}
    </ChatContext.Provider>
  );
}

export function useChatContext(): ChatContextValue {
  const ctx = useContext(ChatContext);
  if (!ctx) {
    throw new Error('useChatContext must be used within a ChatProvider');
  }
  return ctx;
}

export function useChatProfile(): { profile: ProfileState; resumeText: string | null } {
  const ctx = useContext(ChatContext);
  if (!ctx) {
    return { profile: DEFAULT_PROFILE, resumeText: null };
  }
  return { profile: ctx.profile, resumeText: ctx.resumeText };
}
