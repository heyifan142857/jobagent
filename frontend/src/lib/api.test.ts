import { afterEach, describe, expect, it, vi } from 'vitest';

import { extractResumeUploadPreview, fetchJobs, isAbortError, sendChatStream } from './api';

const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

function streamResponse(chunks: string[]) {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return new Response(stream, { status: 200, headers: { 'Content-Type': 'application/x-ndjson' } });
}

describe('api request layer', () => {
  it('turns plain fetch network failures into friendly Chinese errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(fetchJobs()).rejects.toThrow('无法连接到后端服务，请确认后端服务已启动后重试。');
  });

  it('keeps upload-specific network error message for upload endpoints', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(extractResumeUploadPreview(new File(['cv'], 'cv.txt'))).rejects.toThrow(
      '上传请求无法连接到后端服务，请确认 Backend 已启动后重试。',
    );
  });

  it('aborts requests that exceed timeout and reports a timeout message', async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      'fetch',
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
        });
      }),
    );

    const pending = fetchJobs();
    const assertion = expect(pending).rejects.toThrow('请求超时，请检查后端服务状态后重试。');
    await vi.advanceTimersByTimeAsync(90_000);
    await assertion;
  });

  it('does not turn caller cancellation into a timeout or network error', async () => {
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
        });
      }),
    );

    const pending = sendChatStream({ message: 'hi' }, { signal: controller.signal });
    controller.abort();

    await expect(pending).rejects.toSatisfy(isAbortError);
  });

  it('parses NDJSON across split chunks, skips keep-alives, and reads trailing buffer without newline', async () => {
    const deltas: string[] = [];
    let resultMessage = '';
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          streamResponse([
            '{"event":"delta","delta":"你',
            '好"}\n\nping\n: keep-alive\n{"event":"delta","delta":"吗"}\n',
            '{"event":"result","result":{"message":"你好吗"}}',
          ]),
        ),
    );

    await sendChatStream(
      { message: 'test' },
      {
        onDelta: (delta) => deltas.push(delta),
        onResult: (result) => {
          resultMessage = result.message;
        },
      },
    );

    expect(deltas).toEqual(['你好', '吗']);
    expect(resultMessage).toBe('你好吗');
  });

  it('throws backend error event messages', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(streamResponse(['{"event":"error","message":"后端炸了"}\n'])));
    await expect(sendChatStream({ message: 'hi' }, {})).rejects.toThrow('后端炸了');
  });

  it('stops consuming a stream when its signal is aborted mid-delta', async () => {
    const controller = new AbortController();
    let cancelled = false;
    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(streamController) {
        streamController.enqueue(encoder.encode('{"event":"delta","delta":"部分"}\n'));
      },
      cancel() {
        cancelled = true;
      },
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(stream)));

    const deltas: string[] = [];
    const pending = sendChatStream(
      { message: 'hi' },
      {
        signal: controller.signal,
        onDelta: (delta) => {
          deltas.push(delta);
          controller.abort();
        },
      },
    );

    await expect(pending).rejects.toSatisfy(isAbortError);
    expect(deltas).toEqual(['部分']);
    expect(cancelled).toBe(true);
  });
});
