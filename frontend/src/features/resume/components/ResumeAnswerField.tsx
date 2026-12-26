import { useId, type Ref } from 'react';
import { Textarea } from '@/components/ui/textarea';
import type { ResumeUserInputRequest } from '@/lib/types';
import { cn } from '@/lib/utils';
import type { Answer, Choice } from '../useResumeAnswers';

const skipLabels: Record<string, string> = {
  fact: '暂不确认，跳过',
  projectName: '暂不提供项目名称',
  responsibilities: '保留原有职责描述',
  techStack: '不添加新的技术',
  results: '没有可靠数据，不补写指标',
};

type Props = {
  item: ResumeUserInputRequest;
  answer: Answer;
  update: (change: Partial<Answer>) => void;
  onConfirm: () => void;
  inputRef?: Ref<HTMLTextAreaElement>;
  label?: string;
  disabled?: boolean;
  separateSkip?: boolean;
};

export function ResumeAnswerField({
  item,
  answer,
  update,
  onConfirm,
  inputRef,
  label = '填写补充内容',
  disabled,
  separateSkip,
}: Props) {
  const group = useId();
  const field = item.fields[0];
  const choices: [Choice, string][] = (item.answerOptions ?? []).map((label) => ['source', label]);
  for (const prompt of item.followUpPrompts ?? []) choices.push(['guide', prompt]);
  choices.push(['creative', '让 AI 结合原文帮我补写（允许合理创作指标）']);
  choices.push(['write', '自己填写']);
  if (!separateSkip) choices.push(['skip', skipLabels[field] || '跳过这个问题']);
  const guided = answer.choice === 'guide';
  return (
    <fieldset disabled={disabled} className="min-w-0 space-y-2">
      <legend className="sr-only">{label}</legend>
      {item.anchorText && !item.answerOptions?.includes(item.anchorText) && (
        <blockquote className="mb-3 border-l-2 border-brand-300 pl-3 text-xs leading-5 text-slate-500 dark:text-slate-400">
          {item.anchorText}
        </blockquote>
      )}
      <p className="text-xs text-slate-500 dark:text-slate-400">
        {field === 'fact'
          ? '选择原句表示确认属实，也可以填写更正后的完整表述。'
          : '补充内容会和原文结合成一句，不会直接覆盖原文；想省事也可以交给 AI 结合原文补写。'}
      </p>
      {choices.map(([key, label]) => (
        <label
          key={key + label}
          className={cn(
            'flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2.5 text-sm',
            answer.choice === key && (key === 'write' || key === 'creative' || answer.label === label)
              ? 'border-brand-400 bg-brand-50 dark:bg-brand-500/10'
              : 'border-slate-200 hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800',
          )}
        >
          <input
            type="radio"
            name={group}
            checked={answer.choice === key && (key === 'write' || key === 'creative' || answer.label === label)}
            onChange={() =>
              update({
                choice: key,
                label,
                text: key === 'guide' && answer.label !== label ? '' : answer.text,
              })
            }
          />
          <span className="min-w-0 break-words">{label}</span>
          {key === 'creative' && (
            <span aria-hidden className="ml-auto shrink-0 text-xs text-brand-600 dark:text-brand-300">
              AI 补写
            </span>
          )}
          {key === 'guide' && (
            <span aria-hidden className="ml-auto shrink-0 text-xs text-slate-500">
              需填写
            </span>
          )}
        </label>
      ))}
      <Textarea
        ref={inputRef}
        aria-label={label}
        className="min-h-20"
        onKeyDown={(e) => {
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) {
            e.preventDefault();
            onConfirm();
          }
        }}
        rows={3}
        placeholder={
          answer.choice === 'creative'
            ? '可选：告诉 AI 想突出的方向（如“突出缓存优化”），也可以留空直接确认'
            : guided
              ? answer.label + '，可结合实际情况补充'
              : item.placeholder || '补充要点即可，系统会与原文结合；也可选择上方 AI 补写'
        }
        value={answer.choice === 'source' ? answer.label : answer.choice === 'skip' ? '' : answer.text}
        onChange={(e) =>
          update({
            choice: guided ? 'guide' : answer.choice === 'creative' ? 'creative' : 'write',
            text: e.target.value,
          })
        }
      />
      {item.hint && <p className="text-xs leading-5 text-slate-500 dark:text-slate-400">{item.hint}</p>}
    </fieldset>
  );
}
