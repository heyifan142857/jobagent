import { useId, useState } from 'react';
import { Check, Loader2, PencilLine } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import type { ResumeClarification, ResumeUserInputRequest } from '@/lib/types';
import { cn } from '@/lib/utils';

type Props = {
  questions: ResumeUserInputRequest[];
  busy: boolean;
  error: string | null;
  onSubmit: (answers: ResumeClarification[]) => void;
};

const fields: Record<string, string> = {
  projectName: '项目叫什么名字？',
  responsibilities: '你具体承担了什么工作？',
  techStack: '实际使用了哪些技术？',
  results: '有哪些可以确认的成果？',
};

const skipLabels: Record<string, string> = {
  projectName: '暂不提供项目名称',
  responsibilities: '保留原有职责描述',
  techStack: '不添加新的技术',
  results: '没有可靠数据，不补写指标',
};

type Choice = 'write' | 'source' | 'guide' | 'skip';
type Answer = { choice?: Choice; text: string; label?: string };

export function ResumeQuestions({ questions, busy, error, onSubmit }: Props) {
  // Older messages group all missing project fields into a single request.
  const items = questions.flatMap((q) =>
    q.fields.length > 1
      ? q.fields.map((field) => ({ ...q, fields: [field], question: fields[field] || q.message }))
      : [q],
  );
  const group = useId();
  const [index, setIndex] = useState(0);
  const [answers, setAnswers] = useState<Record<number, Answer>>({});
  const item = items[index];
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
  const field = item.fields[0];
  const answer = answers[index] ?? { text: '' };
  const last = index === items.length - 1;
  const update = (change: Partial<Answer>) => setAnswers((prev) => ({ ...prev, [index]: { ...answer, ...change } }));
  const choices: [Choice, string][] = (item.answerOptions ?? []).map((label) => ['source', label]);
  for (const prompt of item.followUpPrompts ?? []) choices.push(['guide', prompt]);
  choices.push(['write', '自己填写'], ['skip', skipLabels[field] || '跳过这个问题']);
  const guided = answer.choice === 'guide';
  const needsText = guided || answer.choice === 'write';
  function submit(skipRemaining = false) {
    const confirmed = items.flatMap((q, i) => {
      if (skipRemaining && i > index) return [];
      const a = answers[i];
      const value = a?.choice === 'source' ? a.label : a && a.choice !== 'skip' ? a.text.trim() : '';
      if (!value) return [];
      return [
        {
          questionId: q.id || 'chat-' + i,
          field: q.fields[0],
          answer: value,
          projectKey: q.projectKey || (q.type === 'missing_project' ? 'new:main-project' : undefined),
          projectIndex: q.projectIndex,
          projectName: q.projectName,
          originalText: q.anchorText,
        },
      ];
    });
    onSubmit(confirmed);
  }
  return (
    <section
      aria-label="简历补充问题"
      className="mt-3 min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-xs dark:border-slate-700 dark:bg-slate-900"
    >
      <div className="mb-3 flex items-center gap-2 text-xs font-medium text-brand-700 dark:text-brand-300">
        <PencilLine className="size-4" />
        确认项目细节
        <span className="ml-auto tabular-nums text-slate-500">
          {index + 1} / {items.length}
        </span>
      </div>
      <fieldset disabled={busy} className="min-w-0 space-y-2">
        <legend className="mb-2 text-sm font-semibold leading-6 text-slate-900 dark:text-white">
          {item.question || item.message}
        </legend>
        {item.anchorText && !item.answerOptions?.includes(item.anchorText) && (
          <blockquote className="mb-3 border-l-2 border-brand-300 pl-3 text-xs leading-5 text-slate-500 dark:text-slate-400">
            {item.anchorText}
          </blockquote>
        )}
        {!!item.answerOptions?.length && (
          <p className="text-xs text-slate-500 dark:text-slate-400">可选用项目原文，也可以补充其他事实。</p>
        )}
        {choices.map(([key, label]) => (
          <label
            key={key + label}
            className={cn(
              'flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2.5 text-sm',
              answer.choice === key && (key === 'write' || answer.label === label)
                ? 'border-brand-400 bg-brand-50 dark:bg-brand-500/10'
                : 'border-slate-200 hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800',
            )}
          >
            <input
              type="radio"
              name={group}
              checked={answer.choice === key && (key === 'write' || answer.label === label)}
              onChange={() =>
                update({
                  choice: key,
                  label,
                  text: key === 'guide' && answer.label !== label ? '' : answer.text,
                })
              }
            />
            <span className="min-w-0 break-words">{label}</span>
            {key === 'guide' && (
              <span aria-hidden className="ml-auto shrink-0 text-xs text-slate-500">
                需填写
              </span>
            )}
          </label>
        ))}
        <Textarea
          aria-label="填写补充内容"
          rows={3}
          placeholder={
            guided ? answer.label + '，只填写实际情况' : item.placeholder || '填写能确认的事实，或选择上方选项'
          }
          value={answer.choice === 'source' ? answer.label : answer.choice === 'skip' ? '' : answer.text}
          onChange={(e) => update({ choice: guided ? 'guide' : 'write', text: e.target.value })}
        />
        {item.hint && <p className="text-xs leading-5 text-slate-500 dark:text-slate-400">{item.hint}</p>}
      </fieldset>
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
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => submit(true)}>
            跳过剩余问题
          </Button>
        )}
        <Button
          className="ml-auto"
          size="sm"
          variant="accent"
          disabled={busy || !answer.choice || (needsText && !answer.text.trim())}
          onClick={() => (last ? submit() : setIndex(index + 1))}
        >
          {busy ? <Loader2 className="size-4 animate-spin" /> : last && <Check className="size-4" />}
          {busy ? '正在改写' : last ? '确认并改写' : '下一题'}
        </Button>
      </div>
    </section>
  );
}
