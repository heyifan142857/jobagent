import { useState } from 'react';
import { Check, Loader2, PencilLine } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ResumeAnswerField } from '@/features/resume/components/ResumeAnswerField';
import { useResumeAnswers } from '@/features/resume/useResumeAnswers';
import type { ResumeClarification, ResumeUserInputRequest } from '@/lib/types';

type Props = {
  questions: ResumeUserInputRequest[];
  busy: boolean;
  error: string | null;
  onSubmit: (answers: ResumeClarification[]) => void;
};

export function ResumeQuestions({ questions, busy, error, onSubmit }: Props) {
  const [index, setIndex] = useState(0);
  const { items, item, answer, update, ready, confirmed } = useResumeAnswers(questions, index);
  if (!item || item.type === 'plan') {
    return (
      <div className="mt-3">
        <Button disabled={busy} onClick={() => onSubmit([])}>
          按现有内容优化
        </Button>
        {error}
      </div>
    );
  }
  const last = index === items.length - 1;
  function next() {
    if (!ready || busy) return;
    if (last) onSubmit(confirmed());
    else setIndex(index + 1);
  }
  return (
    <section
      aria-label="简历补充问题"
      className="mt-3 min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-xs dark:border-slate-700 dark:bg-slate-900"
    >
      <div className="mb-3 flex items-center gap-2 text-xs font-medium text-brand-700 dark:text-brand-300">
        <PencilLine className="size-4" />
        {item.fields[0] === 'fact' ? '核实简历事实' : '确认项目细节'}
        <span className="ml-auto tabular-nums text-slate-500">
          {index + 1} / {items.length}
        </span>
      </div>
      <p className="mb-2 text-sm font-semibold leading-6 text-slate-900 dark:text-white">
        {item.question || item.message}
      </p>
      <ResumeAnswerField item={item} answer={answer} update={update} disabled={busy} onConfirm={next} />
      {error && (
        <p role="alert" className="mt-2 text-xs text-rose-600">
          {error}
        </p>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {index > 0 && (
          <Button size="sm" variant="outline" disabled={busy} onClick={() => setIndex(index - 1)}>
            上一题
          </Button>
        )}
        {!last && (
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => onSubmit(confirmed())}>
            跳过剩余问题
          </Button>
        )}
        <Button className="ml-auto" size="sm" variant="accent" disabled={busy || !ready} onClick={next}>
          {busy ? <Loader2 className="size-4 animate-spin" /> : last && <Check className="size-4" />}
          {busy ? '正在改写' : last ? '确认并改写' : '下一题'}
        </Button>
      </div>
    </section>
  );
}
