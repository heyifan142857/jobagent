import { useState, type ChangeEvent, type DragEvent } from 'react';
import { FileUp } from 'lucide-react';

import { cn } from '../lib/utils';
import { Label } from './ui/label';

type FileDropzoneProps = {
  id: string;
  label: string;
  fileName?: string;
  loading?: boolean;
  helperText?: string;
  idleText?: string;
  accept?: string;
  maxSizeMb?: number;
  onFile: (file: File) => void;
  onError?: (message: string | null) => void;
};

function acceptedFormatsLabel(accept: string) {
  return accept
    .split(',')
    .map((item) => item.trim())
    .filter((item) => item.startsWith('.'))
    .map((item) => item.slice(1).toUpperCase())
    .join(' / ');
}

function isAcceptedFile(file: File, accept: string) {
  const tokens = accept
    .split(',')
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);

  if (!tokens.length) {
    return true;
  }

  const fileName = file.name.toLowerCase();
  const fileType = file.type.toLowerCase();

  return tokens.some((token) => {
    if (token.startsWith('.')) {
      return fileName.endsWith(token);
    }
    if (token.endsWith('/*')) {
      return fileType.startsWith(token.slice(0, -1));
    }
    return fileType === token;
  });
}

export function FileDropzone({
  id,
  label,
  fileName = '',
  loading = false,
  helperText,
  idleText = '点击选择，或拖拽 PDF / DOCX / TXT 到这里',
  accept = '.pdf,.docx,.txt',
  maxSizeMb = 20,
  onFile,
  onError,
}: FileDropzoneProps) {
  const [isDragging, setIsDragging] = useState(false);
  const title = loading ? '正在读取简历…' : fileName || idleText;

  function handleSelectedFile(file?: File) {
    if (!file || loading) {
      return;
    }
    if (!isAcceptedFile(file, accept)) {
      onError?.(`仅支持上传 ${acceptedFormatsLabel(accept)} 格式的简历文件。`);
      return;
    }
    if (file.size > maxSizeMb * 1024 * 1024) {
      onError?.(`简历文件不能超过 ${maxSizeMb}MB，请压缩后重试。`);
      return;
    }
    onError?.(null);
    onFile(file);
  }

  function handleInputChange(event: ChangeEvent<HTMLInputElement>) {
    handleSelectedFile(event.target.files?.[0]);
    event.target.value = '';
  }

  function handleDragOver(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    if (loading) {
      return;
    }
    event.dataTransfer.dropEffect = 'copy';
    setIsDragging(true);
  }

  function handleDragLeave(event: DragEvent<HTMLLabelElement>) {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
      setIsDragging(false);
    }
  }

  function handleDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setIsDragging(false);
    handleSelectedFile(event.dataTransfer.files?.[0]);
  }

  return (
    <div className="space-y-3" data-dropzone>
      <Label htmlFor={id}>{label}</Label>
      <label
        htmlFor={id}
        onDragEnter={handleDragOver}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        className={cn(
          'flex min-h-32 cursor-pointer flex-col items-center justify-center rounded-[28px] border border-dashed px-4 text-center transition',
          'bg-slate-50/90 hover:border-slate-400 hover:bg-white',
          isDragging ? 'border-amber-400 bg-amber-50/80 shadow-lg shadow-amber-200/60' : 'border-slate-300',
          loading && 'cursor-wait opacity-80',
        )}
      >
        <span
          className={cn(
            'mb-3 flex size-11 items-center justify-center rounded-2xl transition',
            isDragging ? 'bg-amber-500 text-slate-950' : 'bg-white text-slate-500 shadow-sm shadow-slate-200',
          )}
        >
          <FileUp className="size-5" />
        </span>
        <span className="text-sm font-medium text-slate-900">{isDragging && !loading ? '松开即可上传文件' : title}</span>
        {helperText ? <span className="mt-2 text-xs text-slate-500">{helperText}</span> : null}
      </label>
      <input id={id} type="file" accept={accept} className="sr-only" onChange={handleInputChange} />
    </div>
  );
}
