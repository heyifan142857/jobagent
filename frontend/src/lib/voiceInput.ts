export type VoiceInputStatus = 'idle' | 'recording' | 'processing';

type VoiceInputCallbacks = {
  onResult: (text: string) => void;
  onError: (error: string) => void;
  onStatusChange: (status: VoiceInputStatus) => void;
  onInterimResult?: (text: string) => void;
};

type XfSegment = { bg: number; cw: { w: string; sc?: number }[] };

type XfResult = {
  sn: number;
  ls: boolean;
  ws: XfSegment[];
  pgs?: 'apd' | 'rpl';
  rg?: number[];
};

type XfData = {
  result: XfResult;
  status: number;
};

type XfResponse = {
  code: number;
  message: string;
  sid?: string;
  data?: XfData;
};

function int16ToBase64(samples: Int16Array): string {
  const bytes = new Uint8Array(samples.buffer, samples.byteOffset, samples.byteLength);
  let binary = '';
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

function extractTextFromResult(result: XfResult): string {
  return result.ws.map((seg) => seg.cw.map((c) => c.w).join('')).join('');
}

export class VoiceInput {
  private ws: WebSocket | null = null;
  private audioCtx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private scriptNode: ScriptProcessorNode | null = null;
  private sourceNode: MediaStreamAudioSourceNode | null = null;
  private callbacks: VoiceInputCallbacks;
  private status: VoiceInputStatus = 'idle';
  private textSegments: { sn: number; text: string }[] = [];
  private audioQueue: Int16Array[] = [];
  private sendingTimer: ReturnType<typeof setInterval> | null = null;
  private wsConnected = false;
  private sendEnabled = false;

  private readonly appId: string;
  private readonly apiKey: string;
  private readonly apiSecret: string;

  constructor(config: { appId: string; apiKey: string; apiSecret: string }, callbacks: VoiceInputCallbacks) {
    this.appId = config.appId;
    this.apiKey = config.apiKey;
    this.apiSecret = config.apiSecret;
    this.callbacks = callbacks;
  }

  private setStatus(status: VoiceInputStatus) {
    this.status = status;
    this.callbacks.onStatusChange(status);
  }

  getStatus(): VoiceInputStatus {
    return this.status;
  }

  private async generateAuthUrl(): Promise<string> {
    const host = 'iat-api.xfyun.cn';
    const date = new Date().toUTCString();
    const requestLine = 'GET /v2/iat HTTP/1.1';
    const signatureOrigin = `host: ${host}\ndate: ${date}\n${requestLine}`;

    const encoder = new TextEncoder();
    const key = await crypto.subtle.importKey(
      'raw',
      encoder.encode(this.apiSecret),
      { name: 'HMAC', hash: 'SHA-256' },
      false,
      ['sign'],
    );
    const signatureBytes = await crypto.subtle.sign('HMAC', key, encoder.encode(signatureOrigin));
    const signature = arrayBufferToBase64(signatureBytes);

    const authorizationOrigin = `api_key="${this.apiKey}", algorithm="hmac-sha256", headers="host date request-line", signature="${signature}"`;
    const authorization = btoa(authorizationOrigin);

    const params = new URLSearchParams({ authorization, date, host });
    return `wss://${host}/v2/iat?${params.toString()}`;
  }

  private connectWebSocket(): Promise<void> {
    return new Promise((resolve, reject) => {
      this.generateAuthUrl()
        .then((url) => {
          this.ws = new WebSocket(url);
          this.ws.onopen = () => {
            this.wsConnected = true;
            resolve();
          };
          this.ws.onmessage = (event) => {
            this.handleMessage(event.data);
          };
          this.ws.onerror = () => {
            if (!this.wsConnected) {
              reject(new Error('WebSocket 连接失败'));
            }
          };
          this.ws.onclose = (event) => {
            this.wsConnected = false;
            if (event.code !== 1000 && this.status !== 'idle') {
              this.handleError('连接断开: ' + event.reason);
            }
          };
        })
        .catch(reject);
    });
  }

  private handleMessage(data: string) {
    try {
      const resp: XfResponse = JSON.parse(data);
      if (resp.code !== 0) {
        this.handleError(`讯飞 API 错误 (${resp.code}): ${resp.message}`);
        return;
      }
      if (!resp.data || !resp.data.result) return;

      const result = resp.data.result;
      const text = extractTextFromResult(result);

      if (result.pgs === 'rpl' && result.rg) {
        const [start, end] = result.rg;
        this.textSegments = this.textSegments.filter(
          (seg) => seg.sn < start || seg.sn > end,
        );
        if (text) {
          this.textSegments.push({ sn: result.sn, text });
        }
      } else if (result.pgs === 'apd' || !result.pgs) {
        this.textSegments.push({ sn: result.sn, text });
      }

      this.textSegments.sort((a, b) => a.sn - b.sn);
      const fullText = this.textSegments.map((seg) => seg.text).join('');

      if (result.ls) {
        this.callbacks.onResult(fullText);
      } else {
        this.callbacks.onInterimResult?.(fullText);
      }
    } catch {
      this.handleError('结果解析失败');
    }
  }

  private sendAudioFrame(status: number, audioBase64?: string) {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;

    const frame: Record<string, unknown> = {
      data: {
        status,
        format: 'audio/L16;rate=16000',
        encoding: 'raw',
      },
    };

    if (status === 0 || status === 1) {
      if (audioBase64) {
        (frame.data as Record<string, unknown>).audio = audioBase64;
      }
    }

    if (status === 0) {
      frame.common = { app_id: this.appId };
      frame.business = {
        language: 'zh_cn',
        domain: 'iat',
        accent: 'mandarin',
        dwa: 'wpgs',
        ptt: 1,
      };
    }

    this.ws.send(JSON.stringify(frame));
  }

  private startSending() {
    const FRAME_SIZE = 640;
    this.sendingTimer = setInterval(() => {
      if (this.audioQueue.length === 0) return;

      let samples = this.audioQueue.shift()!;
      while (samples.length >= FRAME_SIZE) {
        const frame = samples.slice(0, FRAME_SIZE);
        samples = samples.slice(FRAME_SIZE);
        const base64 = int16ToBase64(frame);
        this.sendAudioFrame(1, base64);
      }
      if (samples.length > 0) {
        this.audioQueue.unshift(samples);
      }
    }, 40);
  }

  private handleError(msg: string) {
    this.callbacks.onError(msg);
    void this.destroy();
  }

  async startRecording() {
    if (this.status !== 'idle') return;
    this.setStatus('recording');
    this.textSegments = [];
    this.audioQueue = [];
    this.sendEnabled = true;

    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          sampleRate: { ideal: 16000 },
          echoCancellation: true,
          noiseSuppression: true,
        },
      });

      const sampleRate = this.stream.getAudioTracks()[0].getSettings?.().sampleRate ?? 48000;
      this.audioCtx = new AudioContext({ sampleRate: Math.min(sampleRate, 48000) });
      this.sourceNode = this.audioCtx.createMediaStreamSource(this.stream);
      this.scriptNode = this.audioCtx.createScriptProcessor(4096, 1, 1);

      this.scriptNode.onaudioprocess = (event) => {
        if (!this.sendEnabled) return;
        const inputData = event.inputBuffer.getChannelData(0);
        const inputSampleRate = this.audioCtx!.sampleRate;

        let samples: Float32Array;
        if (inputSampleRate !== 16000) {
          const ratio = inputSampleRate / 16000;
          const newLength = Math.floor(inputData.length / ratio);
          samples = new Float32Array(newLength);
          for (let i = 0; i < newLength; i++) {
            const srcIndex = Math.floor(i * ratio);
            samples[i] = inputData[Math.min(srcIndex, inputData.length - 1)];
          }
        } else {
          samples = inputData;
        }

        const int16 = new Int16Array(samples.length);
        for (let i = 0; i < samples.length; i++) {
          const s = Math.max(-1, Math.min(1, samples[i]));
          int16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
        }
        this.audioQueue.push(int16);
      };

      this.sourceNode.connect(this.scriptNode);
      this.scriptNode.connect(this.audioCtx.destination);

      await this.connectWebSocket();
      this.sendAudioFrame(0, '');
      this.startSending();
    } catch (err) {
      if (err instanceof DOMException && err.name === 'NotAllowedError') {
        this.handleError('麦克风权限被拒绝，请在浏览器设置中允许麦克风访问');
      } else {
        this.handleError('启动录音失败: ' + (err instanceof Error ? err.message : String(err)));
      }
    }
  }

  stopRecording() {
    if (this.status !== 'recording') return;
    this.sendEnabled = false;
    this.setStatus('processing');

    if (this.sendingTimer) {
      clearInterval(this.sendingTimer);
      this.sendingTimer = null;
    }

    while (this.audioQueue.length > 0) {
      const samples = this.audioQueue.shift()!;
      if (samples.length > 0) {
        const base64 = int16ToBase64(samples);
        this.sendAudioFrame(1, base64);
      }
    }

    this.sendAudioFrame(2);
  }

  destroy() {
    this.sendEnabled = false;
    this.setStatus('idle');

    if (this.sendingTimer) {
      clearInterval(this.sendingTimer);
      this.sendingTimer = null;
    }

    if (this.scriptNode) {
      this.scriptNode.disconnect();
      this.scriptNode = null;
    }
    if (this.sourceNode) {
      this.sourceNode.disconnect();
      this.sourceNode = null;
    }
    if (this.audioCtx) {
      void this.audioCtx.close();
      this.audioCtx = null;
    }
    if (this.stream) {
      this.stream.getTracks().forEach((t) => t.stop());
      this.stream = null;
    }
    if (this.ws) {
      this.ws.close(1000);
      this.ws = null;
      this.wsConnected = false;
    }
  }
}

export function getVoiceInputConfig() {
  return {
    appId: import.meta.env.VITE_XF_APPID ?? '',
    apiKey: import.meta.env.VITE_XF_API_KEY ?? '',
    apiSecret: import.meta.env.VITE_XF_API_SECRET ?? '',
  };
}

export function isVoiceInputSupported(): boolean {
  return !!(
    typeof navigator.mediaDevices?.getUserMedia === 'function' &&
    window.AudioContext &&
    window.WebSocket &&
    crypto.subtle
  );
}