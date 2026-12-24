import { useEffect, useState } from 'react';
import { changeMemoryNote, type MemoryNote } from '../lib/api';
import { Button } from './ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from './ui/card';
import { Input } from './ui/input';
import { Textarea } from './ui/textarea';

function localDate(seconds: number | null) {
  if (!seconds) return '';
  const date = new Date(seconds * 1000);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

type Props = {
  sessionId: number | null;
  owner: string;
  notes: MemoryNote[];
  onChange: (notes: MemoryNote[]) => void;
};

export function MemoryNotes({ sessionId, owner, notes, onChange }: Props) {
  const [editing, setEditing] = useState<number>();
  const [content, setContent] = useState('');
  const [expiry, setExpiry] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [now, setNow] = useState(Date.now);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 15000);
    return () => window.clearInterval(timer);
  }, []);
  const active = notes.filter((note) => !note.expiresAt || note.expiresAt * 1000 > now);

  function edit(note?: MemoryNote) {
    setEditing(note?.id);
    setContent(note?.content ?? '');
    setExpiry(localDate(note?.expiresAt ?? null));
    setError('');
  }

  async function save(forgetId?: number) {
    if (forgetId && !window.confirm('忘记这条记忆？已保存的聊天记录会保留。')) return;
    setBusy(true);
    setError('');
    try {
      const result = await changeMemoryNote(
        sessionId,
        owner,
        forgetId
          ? { id: forgetId, forget: true }
          : { id: editing, content: content.trim(), expiresAt: expiry ? new Date(expiry).getTime() / 1000 : null },
      );
      onChange(result.notes);
      if (!forgetId || editing === forgetId) edit();
    } catch (err) {
      setError(err instanceof Error ? err.message : '操作失败，请重试');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>独立记忆</CardTitle>
        <CardDescription>记录希望助手记住的偏好或近期安排。到期或忘记后，后续对话不再加载这条记忆。</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        <Textarea
          aria-label="记忆内容"
          placeholder="例如，面试练习时先让我回答，再给提示。"
          maxLength={300}
          disabled={busy}
          value={content}
          onChange={(e) => setContent(e.target.value)}
        />
        <div className="flex flex-wrap items-end gap-3">
          <label className="grid gap-1 text-xs text-slate-600">
            到期时间（本地时间，留空长期保留）
            <Input type="datetime-local" disabled={busy} value={expiry} onChange={(e) => setExpiry(e.target.value)} />
          </label>
          <Button disabled={busy || !content.trim()} onClick={() => void save()}>
            {editing ? '保存修改' : '添加记忆'}
          </Button>
          {editing && (
            <Button variant="outline" disabled={busy} onClick={() => edit()}>
              取消
            </Button>
          )}
        </div>
        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}
        {!active.length && <p className="text-sm text-slate-500">暂无有效记忆。</p>}
        {active.map((note) => (
          <div key={note.id} className="flex flex-wrap items-center gap-2 border-t pt-3">
            <div className="min-w-0 flex-1">
              <p className="whitespace-pre-wrap break-words text-sm">{note.content}</p>
              <p className="mt-1 text-xs text-slate-500">
                手动记录 · {note.expiresAt ? localDate(note.expiresAt).replace('T', ' ') + ' 到期' : '长期保留'}
              </p>
            </div>
            <Button size="sm" variant="outline" disabled={busy} onClick={() => edit(note)}>
              编辑
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={busy}
              className="text-red-600"
              onClick={() => void save(note.id)}
            >
              忘记
            </Button>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
