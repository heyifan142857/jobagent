import type {
  ChatResponse,
  ChatSessionDetail,
  ChatSessionSummary,
  AgentToolInfo,
  InterviewResponse,
  InterviewSessionSummary,
  JobSummary,
  MatchResponse,
  OverviewResponse,
  PendingMemoryUpdate,
  RagCollectionInfo,
  RagImportTask,
  ResumeAsset,
  ResumeResponse,
  ResumeUploadPreviewResponse,
  ResumeUploadResponse,
  RewriteReviewItemResponse,
  RuntimeStatus,
  TraceStep,
  UserProfile,
  UserProfileEvent,
  WorkflowResponse,
} from './types';

const CONFIGURED_API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '');
// 开发环境统一走 Vite /api 代理（支持局域网/手机访问且不触发浏览器跨域）；生产环境默认同源 /api，可通过 VITE_API_BASE_URL 指定独立后端域名
const API_BASE = import.meta.env.DEV ? '' : CONFIGURED_API_BASE;
const DEFAULT_TIMEOUT_MS = 90_000;
const UPLOAD_TIMEOUT_MS = 120_000;
const STREAM_CONNECT_TIMEOUT_MS = 60_000;
const NETWORK_ERROR_MESSAGE = '无法连接到后端服务，请确认后端服务已启动后重试。';
const UPLOAD_NETWORK_ERROR_MESSAGE = '上传请求无法连接到后端服务，请确认 Backend 已启动后重试。';
const TIMEOUT_ERROR_MESSAGE = '请求超时，请检查后端服务状态后重试。';

type GuardedRequestInit = RequestInit & {
  timeoutMs?: number;
  upload?: boolean;
};

export type StreamOptions<T> = {
  onTraceStep?: (step: TraceStep) => void;
  onDelta?: (delta: string) => void;
  onResult?: (result: T) => void;
  onError?: (message: string) => void;
  signal?: AbortSignal;
};

type StreamPayload<T> = {
  event: string;
  traceStep?: TraceStep;
  delta?: string;
  result?: T;
  message?: string;
};

export type AuthUser = {
  id: string;
  username: string;
  displayName: string;
  role: string;
};

export async function fetchCurrentUser(): Promise<AuthUser> {
  const response = await apiFetch(`${API_BASE}/api/auth/me`, { timeoutMs: 15_000 });
  const payload = await handleResponse<{ user: AuthUser }>(response);
  return payload.user;
}

export async function loginAccount(username: string, password: string): Promise<AuthUser> {
  const response = await apiFetch(`${API_BASE}/api/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
    timeoutMs: 15_000,
  });
  const payload = await handleResponse<{ user: AuthUser }>(response);
  return payload.user;
}

export async function registerAccount(username: string, password: string, displayName?: string): Promise<AuthUser> {
  const response = await apiFetch(`${API_BASE}/api/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password, displayName: displayName || undefined }),
    timeoutMs: 15_000,
  });
  const payload = await handleResponse<{ user: AuthUser }>(response);
  return payload.user;
}

export async function logoutAccount(): Promise<void> {
  const response = await apiFetch(`${API_BASE}/api/auth/logout`, { method: 'POST', timeoutMs: 15_000 });
  await handleResponse<{ ok: boolean }>(response);
}

export function isAbortError(error: unknown): boolean {
  return (
    typeof error === 'object' &&
    error !== null &&
    'name' in error &&
    (error as { name?: unknown }).name === 'AbortError'
  );
}

function createAbortError(): Error {
  return new DOMException('请求已取消', 'AbortError');
}

async function apiFetch(input: RequestInfo | URL, init?: GuardedRequestInit): Promise<Response> {
  const { timeoutMs = DEFAULT_TIMEOUT_MS, upload = false, ...requestInit } = init ?? {};
  const controller = new AbortController();
  let timedOut = false;
  const timer =
    timeoutMs > 0
      ? setTimeout(() => {
          timedOut = true;
          controller.abort();
        }, timeoutMs)
      : null;
  const callerSignal = requestInit.signal;
  const onCallerAbort = () => controller.abort();

  if (callerSignal) {
    if (callerSignal.aborted) {
      controller.abort();
    } else {
      callerSignal.addEventListener('abort', onCallerAbort, { once: true });
    }
  }

  try {
    const response = await fetch(input, {
      ...requestInit,
      credentials: 'include',
      signal: controller.signal,
    });
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    if (
      response.status === 401 &&
      !url.includes('/api/auth/login') &&
      !url.includes('/api/auth/register') &&
      !url.includes('/api/auth/me')
    ) {
      window.dispatchEvent(new CustomEvent('jobagent:unauthorized'));
    }
    return response;
  } catch (error) {
    if (callerSignal?.aborted) {
      throw isAbortError(error) ? error : createAbortError();
    }
    if (timedOut) {
      throw new Error(TIMEOUT_ERROR_MESSAGE);
    }
    throw new Error(upload ? UPLOAD_NETWORK_ERROR_MESSAGE : NETWORK_ERROR_MESSAGE);
  } finally {
    if (timer !== null) {
      clearTimeout(timer);
    }
    callerSignal?.removeEventListener('abort', onCallerAbort);
  }
}

function apiUpload(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  return apiFetch(input, { ...init, timeoutMs: UPLOAD_TIMEOUT_MS, upload: true });
}

async function handleResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    throw new Error(await readErrorMessage(response));
  }
  return response.json() as Promise<T>;
}

async function readErrorMessage(response: Response): Promise<string> {
  const contentType = response.headers.get('content-type') ?? '';
  if (contentType.includes('application/json')) {
    const payload = (await response.json().catch(() => null)) as { message?: string; detail?: string } | null;
    if (payload?.message) {
      return payload.message;
    }
    if (payload?.detail) {
      return payload.detail;
    }
  }

  const text = await response.text().catch(() => '');
  if ([502, 503, 504].includes(response.status)) {
    return '服务暂时不可用，请确认 Backend 和 Agent Service 已启动后重试。';
  }
  return text.trim() || '请求失败';
}

async function handleStreamResponse<T>(response: Response, options: StreamOptions<T> = {}): Promise<T> {
  if (!response.ok) {
    throw new Error(await readErrorMessage(response));
  }

  if (!response.body) {
    throw new Error('当前环境不支持流式响应');
  }

  const signal = options.signal;
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let finalResult: T | null = null;

  const handleLine = (line: string) => {
    const trimmed = line.trim();
    if (!trimmed || !trimmed.startsWith('{')) {
      return;
    }
    let payload: StreamPayload<T>;
    try {
      payload = JSON.parse(trimmed) as StreamPayload<T>;
    } catch {
      throw new Error('服务返回了格式错误的流数据');
    }
    if (payload.event === 'trace' && payload.traceStep) {
      options.onTraceStep?.(payload.traceStep);
      return;
    }
    if (payload.event === 'delta') {
      options.onDelta?.(payload.delta ?? '');
      return;
    }
    if (payload.event === 'result' && payload.result) {
      finalResult = payload.result;
      options.onResult?.(payload.result);
      return;
    }
    if (payload.event === 'error') {
      const message = payload.message ?? '请求失败';
      options.onError?.(message);
      throw new Error(message);
    }
  };

  const onAbort = () => {
    void reader.cancel().catch(() => undefined);
  };

  if (signal?.aborted) {
    onAbort();
    throw createAbortError();
  }
  signal?.addEventListener('abort', onAbort, { once: true });

  try {
    while (true) {
      if (signal?.aborted) {
        throw createAbortError();
      }
      const { done, value } = await reader.read();
      if (signal?.aborted) {
        throw createAbortError();
      }
      if (done) {
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() ?? '';
      for (const line of lines) {
        handleLine(line);
      }
    }

    buffer += decoder.decode();
    if (buffer.trim()) {
      handleLine(buffer);
    }
  } catch (error) {
    if (signal?.aborted) {
      throw createAbortError();
    }
    throw error;
  } finally {
    signal?.removeEventListener('abort', onAbort);
    try {
      reader.releaseLock();
    } catch {
      // stream already cancelled or released
    }
  }

  if (!finalResult) {
    throw new Error('服务端未返回完整结果');
  }

  return finalResult;
}

export async function fetchOverview(): Promise<OverviewResponse> {
  return handleResponse(await apiFetch(`${API_BASE}/api/workflows/overview`));
}

export async function fetchRuntimeStatus(): Promise<RuntimeStatus> {
  const payload = await handleResponse<{
    llmConfigured?: boolean | string;
    llmModel?: string;
    zizaiJobsEnabled?: boolean | string;
    zizaiConfigured?: boolean | string;
    zizaiMissing?: boolean | string;
    zizaiProvider?: string;
    zizaiApiBaseUrl?: string;
  }>(await apiFetch(`${API_BASE}/api/runtime`));
  const zizaiJobsEnabled = payload.zizaiJobsEnabled === true || payload.zizaiJobsEnabled === 'true';
  const zizaiConfigured = payload.zizaiConfigured === true || payload.zizaiConfigured === 'true';
  return {
    llmConfigured: payload.llmConfigured === true || payload.llmConfigured === 'true',
    llmModel: payload.llmModel ?? '',
    zizaiJobsEnabled,
    zizaiConfigured,
    zizaiMissing:
      payload.zizaiMissing === true || payload.zizaiMissing === 'true' || (zizaiJobsEnabled && !zizaiConfigured),
    zizaiProvider: payload.zizaiProvider ?? 'zizaiwork',
    zizaiApiBaseUrl: payload.zizaiApiBaseUrl ?? '',
  };
}

export async function fetchMemoryConfig(): Promise<{ sharedMemory: boolean; profileWrite: boolean }> {
  const payload = await handleResponse<{ config?: { shared_memory?: boolean; profile_write?: boolean } }>(
    await apiFetch(`${API_BASE}/api/memory/config`),
  );
  return { sharedMemory: payload.config?.shared_memory ?? true, profileWrite: payload.config?.profile_write ?? true };
}

export async function updateMemoryConfig(config: {
  sharedMemory?: boolean;
  profileWrite?: boolean;
}): Promise<{ sharedMemory: boolean; profileWrite: boolean }> {
  const body: Record<string, boolean> = {};
  if (typeof config.sharedMemory === 'boolean') body.shared_memory = config.sharedMemory;
  if (typeof config.profileWrite === 'boolean') body.profile_write = config.profileWrite;
  const payload = await handleResponse<{ config?: { shared_memory?: boolean; profile_write?: boolean } }>(
    await apiFetch(`${API_BASE}/api/memory/config`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  );
  return {
    sharedMemory: payload.config?.shared_memory ?? config.sharedMemory ?? true,
    profileWrite: payload.config?.profile_write ?? config.profileWrite ?? true,
  };
}

function memoryScope(sessionId?: number | null) {
  return sessionId == null ? '' : `?sessionId=${sessionId}`;
}

export async function fetchMemoryProfile(sessionId?: number | null): Promise<{
  notes: MemoryNote[];
  profile: UserProfile;
  config: { shared_memory?: boolean; profile_write?: boolean };
}> {
  return handleResponse(await apiFetch(`${API_BASE}/api/memory/profile${memoryScope(sessionId)}`));
}

export async function saveProfileFields(
  sessionId: number | null,
  expectedUserId: string,
  changes: { path: string; value: unknown; expectedValue: unknown; reason: string }[],
): Promise<{ profile: UserProfile; events: UserProfileEvent[] }> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/memory/profile${memoryScope(sessionId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ expectedUserId, changes }),
    }),
  );
}

export async function updateMemoryProfile(
  payload: {
    expectedUserId?: string;
    path: string;
    value?: unknown;
    operation?: 'add' | 'update' | 'remove' | 'merge';
    reason?: string;
  },
  sessionId?: number | null,
): Promise<{ profile: UserProfile; event: UserProfileEvent }> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/memory/profile${memoryScope(sessionId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function fetchMemoryEvents(limit = 50, sessionId?: number | null): Promise<UserProfileEvent[]> {
  const payload = await handleResponse<{ items: UserProfileEvent[] }>(
    await apiFetch(
      `${API_BASE}/api/memory/events?limit=${encodeURIComponent(String(limit))}${sessionId == null ? '' : '&sessionId=' + sessionId}`,
    ),
  );
  return payload.items;
}

export async function fetchAgentTools(): Promise<AgentToolInfo[]> {
  const payload = await handleResponse<{ tools: AgentToolInfo[] }>(await apiFetch(`${API_BASE}/api/tools/agent`));
  return payload.tools;
}

export async function updateAgentTool(toolName: string, enabled: boolean): Promise<AgentToolInfo> {
  const payload = await handleResponse<{ tool: AgentToolInfo }>(
    await apiFetch(`${API_BASE}/api/tools/agent/${encodeURIComponent(toolName)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    }),
  );
  return payload.tool;
}

export async function fetchRagCollections(): Promise<RagCollectionInfo[]> {
  const payload = await handleResponse<{ collections: RagCollectionInfo[] }>(
    await apiFetch(`${API_BASE}/api/rag/collections`),
  );
  return payload.collections;
}

export async function updateRagCollection(collectionName: string, enabled: boolean): Promise<RagCollectionInfo> {
  const payload = await handleResponse<{ collection: RagCollectionInfo }>(
    await apiFetch(`${API_BASE}/api/rag/collections/${encodeURIComponent(collectionName)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    }),
  );
  return payload.collection;
}

export async function updateRagCollectionDetails(
  collectionName: string,
  payload: { description?: string; topics?: string },
): Promise<RagCollectionInfo> {
  const result = await handleResponse<{ collection: RagCollectionInfo }>(
    await apiFetch(`${API_BASE}/api/rag/collections/${encodeURIComponent(collectionName)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
  return result.collection;
}

export async function deleteRagCollection(collectionName: string): Promise<{ name: string; deleted: boolean }> {
  const payload = await handleResponse<{ collection: { name: string; deleted: boolean } }>(
    await apiFetch(`${API_BASE}/api/rag/collections/${encodeURIComponent(collectionName)}`, {
      method: 'DELETE',
    }),
  );
  return payload.collection;
}

export async function fetchRagImportTasks(): Promise<RagImportTask[]> {
  const payload = await handleResponse<{ tasks: RagImportTask[] }>(await apiFetch(`${API_BASE}/api/rag/imports`));
  return payload.tasks;
}

export async function fetchRagImportTask(taskId: string): Promise<RagImportTask> {
  const payload = await handleResponse<{ task: RagImportTask }>(
    await apiFetch(`${API_BASE}/api/rag/imports/${encodeURIComponent(taskId)}`),
  );
  return payload.task;
}

export async function createRagDocumentImport(payload: {
  collectionName: string;
  description?: string;
  topics?: string;
  rebuild?: boolean;
  files: File[];
}): Promise<RagImportTask> {
  const formData = new FormData();
  formData.append('collectionName', payload.collectionName);
  formData.append('description', payload.description ?? '');
  formData.append('topics', payload.topics ?? '');
  formData.append('rebuild', payload.rebuild ? 'true' : 'false');
  payload.files.forEach((file) => formData.append('files', file));
  const result = await handleResponse<{ task: RagImportTask }>(
    await apiUpload(`${API_BASE}/api/rag/imports`, {
      method: 'POST',
      body: formData,
    }),
  );
  return result.task;
}

export async function createRagUrlImport(payload: {
  collectionName: string;
  description?: string;
  topics?: string;
  rebuild?: boolean;
  urls: string[];
}): Promise<RagImportTask> {
  const result = await handleResponse<{ task: RagImportTask }>(
    await apiFetch(`${API_BASE}/api/rag/imports`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
  return result.task;
}

export async function fetchJobs(query?: string) {
  const url = new URL(`${API_BASE}/api/jobs/search`, window.location.origin);
  if (query) {
    url.searchParams.set('q', query);
  }
  return handleResponse<JobSummary[]>(await apiFetch(`${API_BASE}${url.pathname}${url.search}`));
}

export async function fetchExternalJobs(query: string, limit = 12) {
  const url = new URL(`${API_BASE}/api/jobs/external-search`, window.location.origin);
  url.searchParams.set('q', query);
  url.searchParams.set('limit', String(limit));
  return handleResponse<{ jobs: JobSummary[]; count: number; query: string; warnings: string[] }>(
    await apiFetch(`${API_BASE}${url.pathname}${url.search}`),
  );
}

export async function runFullWorkflow(payload: unknown): Promise<WorkflowResponse> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/workflows/full-cycle`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function runFullWorkflowStream(payload: unknown, options: StreamOptions<WorkflowResponse>) {
  return handleStreamResponse(
    await apiFetch(`${API_BASE}/api/workflows/full-cycle/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: options.signal,
      timeoutMs: STREAM_CONNECT_TIMEOUT_MS,
    }),
    options,
  );
}

export async function runMatch(payload: unknown): Promise<MatchResponse> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/jobs/match`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function runMatchStream(payload: unknown, options: StreamOptions<MatchResponse>) {
  return handleStreamResponse(
    await apiFetch(`${API_BASE}/api/jobs/match/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: options.signal,
      timeoutMs: STREAM_CONNECT_TIMEOUT_MS,
    }),
    options,
  );
}

export async function parseResumeUpload(
  file: File,
  targetRole?: string,
  sessionId?: number | null,
  options?: { quick?: boolean },
): Promise<ResumeUploadResponse> {
  const formData = new FormData();
  formData.append('file', file);
  if (targetRole) {
    formData.append('targetRole', targetRole);
  }
  if (sessionId) {
    formData.append('sessionId', String(sessionId));
  }
  if (options?.quick) {
    formData.append('quick', 'true');
  }
  return handleResponse(
    await apiUpload(`${API_BASE}/api/resumes/parse-upload`, {
      method: 'POST',
      body: formData,
    }),
  );
}

export async function fetchResumeUploadStatus(uploadTaskId: string): Promise<{
  taskId: string;
  status: string;
  sessionId?: number | null;
  assetId?: number | null;
  error?: string | null;
}> {
  return handleResponse(await apiFetch(`${API_BASE}/api/resumes/upload-status/${encodeURIComponent(uploadTaskId)}`));
}

export async function extractResumeUploadPreview(
  file: File,
  targetRole?: string,
): Promise<ResumeUploadPreviewResponse> {
  const formData = new FormData();
  formData.append('file', file);
  if (targetRole) {
    formData.append('targetRole', targetRole);
  }
  return handleResponse(
    await apiUpload(`${API_BASE}/api/resumes/extract-upload-preview`, {
      method: 'POST',
      body: formData,
    }),
  );
}

export async function generateResume(payload: unknown): Promise<ResumeResponse> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/resumes/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function generateResumeStream(payload: unknown, options: StreamOptions<ResumeResponse>) {
  return handleStreamResponse(
    await apiFetch(`${API_BASE}/api/resumes/generate/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: options.signal,
      timeoutMs: STREAM_CONNECT_TIMEOUT_MS,
    }),
    options,
  );
}

export async function rewriteReviewItem(payload: { reviewSessionId: string; itemId: string; supplementText: string }) {
  return handleResponse<RewriteReviewItemResponse>(
    await apiFetch(`${API_BASE}/api/resumes/review-item/rewrite`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export type PdfOptions = {
  pdfFont?: 'sans' | 'wenkai';
  pdfSize?: number;
  pdfMargin?: number;
};

export async function exportResume(payload: PdfOptions & { title: string; markdown: string; format: 'DOCX' | 'PDF' }) {
  const response = await apiFetch(`${API_BASE}/api/resumes/export`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw new Error(await readErrorMessage(response));
  }

  const disposition = response.headers.get('content-disposition') ?? '';
  const fileName = parseDownloadFileName(disposition) ?? `${payload.title}.${payload.format.toLowerCase()}`;
  return {
    fileName,
    blob: await response.blob(),
  };
}

export async function fetchResumeAssets(options?: {
  candidateId?: number | null;
  includeArchived?: boolean;
  limit?: number;
}): Promise<ResumeAsset[]> {
  const params = new URLSearchParams();
  params.set('limit', String(options?.limit ?? 20));
  if (options?.candidateId != null) {
    params.set('candidateId', String(options.candidateId));
  }
  if (options?.includeArchived) {
    params.set('includeArchived', 'true');
  }
  return handleResponse(await apiFetch(`${API_BASE}/api/resumes?${params.toString()}`));
}

export async function deleteAllResumeAssets(): Promise<{ deletedCount: number }> {
  return handleResponse(await apiFetch(`${API_BASE}/api/resumes`, { method: 'DELETE' }));
}

export async function fetchResumeAsset(assetId: number): Promise<ResumeAsset> {
  return handleResponse(await apiFetch(`${API_BASE}/api/resumes/${assetId}`));
}

export async function updateResumeAsset(
  assetId: number,
  payload: { title?: string; targetRole?: string; markdown?: string },
): Promise<ResumeAsset> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/resumes/${assetId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function setDefaultResumeAsset(assetId: number): Promise<ResumeAsset> {
  return handleResponse(await apiFetch(`${API_BASE}/api/resumes/${assetId}/default`, { method: 'POST' }));
}

export async function archiveResumeAsset(assetId: number): Promise<ResumeAsset> {
  return handleResponse(await apiFetch(`${API_BASE}/api/resumes/${assetId}/archive`, { method: 'POST' }));
}

export async function restoreResumeAsset(assetId: number): Promise<ResumeAsset> {
  return handleResponse(await apiFetch(`${API_BASE}/api/resumes/${assetId}/restore`, { method: 'POST' }));
}

function parseDownloadFileName(contentDisposition: string) {
  const utf8Match = contentDisposition.match(/filename\*=UTF-8''([^;]+)/i);
  if (utf8Match?.[1]) {
    return decodeURIComponent(utf8Match[1].trim().replace(/^"|"$/g, ''));
  }

  const asciiMatch = contentDisposition.match(/filename="?([^";]+)"?/i);
  return asciiMatch?.[1] ? asciiMatch[1].trim() : null;
}

export async function startInterview(payload: unknown): Promise<InterviewResponse> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/interviews/start`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function startInterviewStream(payload: unknown, options: StreamOptions<InterviewResponse>) {
  return handleStreamResponse(
    await apiFetch(`${API_BASE}/api/interviews/start/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: options.signal,
      timeoutMs: STREAM_CONNECT_TIMEOUT_MS,
    }),
    options,
  );
}

export async function replyInterview(sessionId: number, payload: unknown): Promise<InterviewResponse> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/interviews/${sessionId}/reply`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function fetchInterviewSessions(options?: {
  candidateId?: number | null;
  status?: string;
  includeArchived?: boolean;
  limit?: number;
}): Promise<InterviewSessionSummary[]> {
  const params = new URLSearchParams();
  params.set('limit', String(options?.limit ?? 20));
  if (options?.candidateId != null) {
    params.set('candidateId', String(options.candidateId));
  }
  if (options?.status) {
    params.set('status', options.status);
  }
  if (options?.includeArchived) {
    params.set('includeArchived', 'true');
  }
  return handleResponse(await apiFetch(`${API_BASE}/api/interviews?${params.toString()}`));
}

export async function fetchInterviewSession(sessionId: number): Promise<InterviewResponse> {
  return handleResponse(await apiFetch(`${API_BASE}/api/interviews/${sessionId}`));
}

export async function updateInterviewSession(
  sessionId: number,
  payload: { title?: string; tags?: string[] },
): Promise<InterviewResponse> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/interviews/${sessionId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function archiveInterviewSession(sessionId: number): Promise<InterviewResponse> {
  return handleResponse(await apiFetch(`${API_BASE}/api/interviews/${sessionId}/archive`, { method: 'POST' }));
}

export async function restoreInterviewSession(sessionId: number): Promise<InterviewResponse> {
  return handleResponse(await apiFetch(`${API_BASE}/api/interviews/${sessionId}/restore`, { method: 'POST' }));
}

export async function replyInterviewStream(
  sessionId: number,
  payload: unknown,
  options: StreamOptions<InterviewResponse>,
) {
  return handleStreamResponse(
    await apiFetch(`${API_BASE}/api/interviews/${sessionId}/reply/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: options.signal,
      timeoutMs: STREAM_CONNECT_TIMEOUT_MS,
    }),
    options,
  );
}

/** 不提交当前输入框答案，与对话内「结束面试」一致：有作答则补点评与复盘，否则标记放弃。 */
export async function earlyExitInterview(
  sessionId: number,
  payload?: { conversationSessionId?: number },
): Promise<InterviewResponse> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/interviews/${sessionId}/early-exit`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload ?? {}),
    }),
  );
}

export async function sendChat(payload: unknown): Promise<ChatResponse> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function sendChatStream(payload: unknown, options: StreamOptions<ChatResponse>) {
  return handleStreamResponse(
    await apiFetch(`${API_BASE}/api/chat/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: options.signal,
      timeoutMs: STREAM_CONNECT_TIMEOUT_MS,
    }),
    options,
  );
}

export async function fetchChatSessions(limit = 20, includeArchived = false): Promise<ChatSessionSummary[]> {
  return handleResponse(
    await apiFetch(
      `${API_BASE}/api/chat/sessions?limit=${limit}&includeArchived=${includeArchived ? 'true' : 'false'}`,
    ),
  );
}

export async function fetchChatSession(sessionId: number): Promise<ChatSessionDetail> {
  return handleResponse(await apiFetch(`${API_BASE}/api/chat/sessions/${sessionId}`));
}

export async function createChatSession(): Promise<ChatSessionDetail> {
  return handleResponse(await apiFetch(`${API_BASE}/api/chat/sessions`, { method: 'POST' }));
}

export async function updateChatSessionResume(
  sessionId: number,
  payload: { mode: 'auto' | 'manual' | 'none'; assetId?: number | null },
): Promise<ChatSessionDetail> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/chat/sessions/${sessionId}/resume`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function updateChatSession(
  sessionId: number,
  payload: {
    title?: string;
    pinned?: boolean;
    stage?: string | null;
    tags?: string[];
    memorySharingEnabled?: boolean;
    profileWriteEnabled?: boolean;
  },
): Promise<ChatSessionSummary> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/chat/sessions/${sessionId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function archiveChatSession(sessionId: number): Promise<void> {
  await handleResponse(
    await apiFetch(`${API_BASE}/api/chat/sessions/${sessionId}/archive`, {
      method: 'POST',
    }),
  );
}

export async function deleteAllChatSessions(): Promise<{ deletedCount: number }> {
  return handleResponse(await apiFetch(`${API_BASE}/api/chat/sessions`, { method: 'DELETE' }));
}

export async function deleteChatSession(sessionId: number): Promise<void> {
  await handleResponse(
    await apiFetch(`${API_BASE}/api/chat/sessions/${sessionId}`, {
      method: 'DELETE',
    }),
  );
}

export async function restoreChatSession(sessionId: number): Promise<void> {
  await handleResponse(
    await apiFetch(`${API_BASE}/api/chat/sessions/${sessionId}/restore`, {
      method: 'POST',
    }),
  );
}

export async function fetchPendingMemoryUpdates(params?: {
  sessionId?: number | null;
  evidence?: string;
  sourceType?: string;
}): Promise<PendingMemoryUpdate[]> {
  const qs = new URLSearchParams();
  if (params?.sessionId != null) qs.set('sessionId', String(params.sessionId));
  if (params?.evidence) qs.set('evidence', params.evidence);
  if (params?.sourceType) qs.set('sourceType', params.sourceType);
  const url = `${API_BASE}/api/memory/pending${qs.toString() ? `?${qs}` : ''}`;
  const payload = await handleResponse<{ items: PendingMemoryUpdate[] }>(await apiFetch(url));
  return payload.items;
}

export async function fetchPendingMemoryUpdate(
  updateId: number,
  sessionId?: number | null,
): Promise<PendingMemoryUpdate> {
  const payload = await handleResponse<{ item: PendingMemoryUpdate }>(
    await apiFetch(`${API_BASE}/api/memory/pending/${updateId}${memoryScope(sessionId)}`),
  );
  return payload.item;
}

export async function acceptAllPendingMemoryUpdates(sessionId?: number | null): Promise<{
  acceptedCount: number;
  conflictIds: number[];
}> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/memory/pending/accept-all${memoryScope(sessionId)}`, { method: 'POST' }),
  );
}

export async function continueResumeInChat(
  sessionId: number,
  payload: { markdown: string; title?: string; targetRole?: string; structuredResume?: unknown },
): Promise<ChatSessionDetail> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/chat/sessions/${sessionId}/continue-resume`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export async function acceptPendingMemoryUpdate(
  updateId: number,
  sessionId?: number | null,
): Promise<PendingMemoryUpdate> {
  const payload = await handleResponse<{ item: PendingMemoryUpdate }>(
    await apiFetch(`${API_BASE}/api/memory/pending/${updateId}/accept${memoryScope(sessionId)}`, { method: 'POST' }),
  );
  return payload.item;
}

export async function rejectPendingMemoryUpdate(
  updateId: number,
  sessionId?: number | null,
): Promise<PendingMemoryUpdate> {
  const payload = await handleResponse<{ item: PendingMemoryUpdate }>(
    await apiFetch(`${API_BASE}/api/memory/pending/${updateId}/reject${memoryScope(sessionId)}`, { method: 'POST' }),
  );
  return payload.item;
}

export async function fetchAllChatSessions(): Promise<ChatSessionSummary[]> {
  return fetchChatSessions(1000, true);
}

/** 结束助手对话侧进行中的模拟面试（与面试页会话并行时，用于同步清除绑定）。 */
export async function abandonChatInterviewSession(sessionId: number): Promise<{ ok: boolean; sessionId: number }> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/chat/sessions/${sessionId}/abandon-interview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    }),
  );
}

export type MemoryNote = { id: number; content: string; expiresAt: number | null; updatedAt: number };

export async function changeMemoryNote(
  sessionId: number | null,
  expectedUserId: string,
  change: { id?: number; content: string; expiresAt: number | null } | { id: number; forget: true },
): Promise<{ notes: MemoryNote[] }> {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/memory/notes${memoryScope(sessionId)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ expectedUserId, ...change }),
    }),
  );
}

export async function clearMemory(sessionId: number | null, expectedUserId: string) {
  return handleResponse(
    await apiFetch(`${API_BASE}/api/memory/clear${memoryScope(sessionId)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ expectedUserId, confirm: true }),
    }),
  );
}
