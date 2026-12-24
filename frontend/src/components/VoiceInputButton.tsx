import { useEffect, useRef, useState } from 'react';
import { AlertCircle, Loader2, Mic, MicOff } from 'lucide-react';
import { Button } from './ui/button';
import { VoiceInput, getVoiceInputConfig, isVoiceInputSupported, type VoiceInputStatus } from '../lib/voiceInput';

type VoiceInputButtonProps = {
  onTranscription: (text: string) => void;
  disabled?: boolean;
};

export function VoiceInputButton({ onTranscription, disabled }: VoiceInputButtonProps) {
  const [status, setStatus] = useState<VoiceInputStatus>('idle');
  const [error, setError] = useState<string | null>(null);
  const voiceRef = useRef<VoiceInput | null>(null);
  const supported = isVoiceInputSupported();

  useEffect(() => {
    return () => {
      voiceRef.current?.destroy();
    };
  }, []);

  function handleToggle() {
    if (status === 'idle' || status === 'processing') {
      startRecording();
    } else {
      stopRecording();
    }
  }

  function startRecording() {
    setError(null);
    const config = getVoiceInputConfig();
    if (!config.appId || !config.apiKey || !config.apiSecret) {
      setError('语音服务未配置，请检查 .env 文件');
      return;
    }

    try {
      const voice = new VoiceInput(config, {
        onResult: (text) => {
          onTranscription(text);
          setStatus('idle');
        },
        onError: (msg) => {
          setError(msg);
          setStatus('idle');
        },
        onStatusChange: setStatus,
        onInterimResult: () => {},
      });

      voiceRef.current = voice;
      voice.startRecording().catch((err) => {
        setError(String(err));
        setStatus('idle');
      });
    } catch (err) {
      setError(String(err));
      setStatus('idle');
    }
  }

  function stopRecording() {
    voiceRef.current?.stopRecording();
  }

  const isDisabled = disabled || !supported;
  const isRecording = status === 'recording';
  const isLoading = status === 'processing';

  return (
    <div className="relative">
      <Button
        type="button"
        variant={isRecording ? 'default' : error ? 'ghost' : 'outline'}
        size="icon"
        className={
          'h-[44px] w-[44px] shrink-0 rounded-2xl transition-all ' +
          (isRecording
            ? 'bg-red-500 text-white shadow-lg shadow-red-500/40 hover:bg-red-400 animate-pulse'
            : error
              ? 'text-red-500 ring-1 ring-red-300'
              : '')
        }
        onClick={handleToggle}
        disabled={isDisabled || isLoading}
        title={
          !supported
            ? '浏览器不支持语音输入'
            : error
              ? error
              : isRecording
                ? '点击停止录音'
                : '点击开始语音输入'
        }
      >
        {isLoading ? (
          <Loader2 className="size-4 animate-spin" />
        ) : isRecording ? (
          <MicOff className="size-4" />
        ) : (
          <Mic className="size-4" />
        )}
      </Button>
      {error && (
        <div className="absolute left-1/2 top-full z-50 mt-1 w-56 -translate-x-1/2 rounded-lg border border-red-200 bg-white px-3 py-2 text-xs text-red-600 shadow-lg">
          <div className="flex items-start gap-1.5">
            <AlertCircle className="mt-0.5 size-3 shrink-0" />
            <span>{error}</span>
          </div>
        </div>
      )}
    </div>
  );
}