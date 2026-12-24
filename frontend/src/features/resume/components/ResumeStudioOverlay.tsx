import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowRight,
  Check,
  CheckCircle2,
  FileText,
  Keyboard,
  Loader2,
  PenLine,
  RotateCcw,
  Sparkles,
  X,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { ResumeClarification, ResumeResponse, ResumeUserInputRequest } from '@/lib/types';
import { cn } from '@/lib/utils';

export type StudioStage = 'preparing' | 'asking' | 'generating' | 'completed' | 'error';

export type StudioAnswerSummary = {
  questionId: string;
  question: string;
  answer: string;
  skipped: boolean;
};

type ResumeStudioOverlayProps = {
  stage: StudioStage;
  targetRole: string;
  targetCompany?: string;
  plan: string[];
  questions: ResumeUserInputRequest[];
  baseMarkdown: string;
  finalResult: ResumeResponse | null;
  error?: string | null;
  progressLabel?: string;
  onComplete: (clarifications: ResumeClarification[]) => void;
  onExit: () => void;
  onRetry: () => void;
};

type ActiveEdit = {
  key: number;
  lineIndex: number;
  oldLine: string;
  newLine: string;
};

type LineDiffOp = { type: 'same' | 'add' | 'del'; text: string };

const FIELD_LABELS: Record<string, string> = {
  projectName: '项目定位',
  responsibilities: '个人贡献',
  techStack: '技术细节',
  results: '成果证据',
};

const PREPARE_MESSAGES = ['正在读懂你的项目与经历', '正在对照目标岗位的要求', '正在定位值得追问的细节'];

function stripInline(value: string): string {
  return value
    .replace(/^\s*(?:[-*+]|\d+[.)])\s+/, '')
    .replace(/^#{1,6}\s+/, '')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .trim();
}

function normalizeLine(value: string): string {
  return stripInline(value).replace(/[^\p{L}\p{N}]+/gu, '').toLowerCase();
}

function InlineText({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return (
    <>
      {parts.map((part, index) => {
        if (part.startsWith('**') && part.endsWith('**')) {
          return (
            <strong key={index} className="font-semibold text-slate-900">
              {part.slice(2, -2)}
            </strong>
          );
        }
        if (part.startsWith('`') && part.endsWith('`')) {
          return (
            <code key={index} className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[0.88em] text-slate-700">
              {part.slice(1, -1)}
            </code>
          );
        }
        return <span key={index}>{part}</span>;
      })}
    </>
  );
}

function findTargetLineIndex(lines: string[], question: ResumeUserInputRequest | undefined): number {
  if (!question) return -1;
  const anchor = normalizeLine(question.anchorText || '');
  if (anchor.length >= 2) {
    const exact = lines.findIndex((line) => normalizeLine(line) === anchor);
    if (exact >= 0) return exact;
    const partial = lines.findIndex((line) => {
      const normalized = normalizeLine(line);
      return normalized.length > 3 && (normalized.includes(anchor) || anchor.includes(normalized));
    });
    if (partial >= 0) return partial;
  }

  if (question.projectName) {
    const headingIndex = lines.findIndex((line) => line.includes(question.projectName!));
    if (headingIndex >= 0) {
      const field = question.fields[0];
      for (let i = headingIndex + 1; i < Math.min(lines.length, headingIndex + 14); i += 1) {
        if (/^#{2,3}\s/.test(lines[i].trim())) break;
        if (field === 'techStack' && lines[i].trim().startsWith('`')) return i;
        if (/^\s*[-*]\s+/.test(lines[i])) return i;
      }
      return headingIndex;
    }
  }

  const projectHeading = lines.findIndex((line) => /^##\s+项目/.test(line.trim()));
  if (projectHeading >= 0) {
    for (let i = projectHeading + 1; i < lines.length; i += 1) {
      if (/^##\s+/.test(lines[i].trim())) break;
      if (/^\s*[-*]\s+/.test(lines[i])) return i;
    }
  }
  return lines.findIndex((line) => /^\s*[-*]\s+/.test(line));
}

function ensurePeriod(value: string): string {
  const trimmed = value.trim();
  return /[。！？.!?]$/.test(trimmed) ? trimmed : `${trimmed}。`;
}

function buildLocalPreviewEdit(
  markdown: string,
  question: ResumeUserInputRequest,
  answer: string,
): { markdown: string; edit: Omit<ActiveEdit, 'key'> } {
  const lines = markdown.split('\n');
  const anchor = normalizeLine(question.anchorText || '');
  const matchedIndex =
    anchor.length >= 2
      ? lines.findIndex((line) => {
          const normalized = normalizeLine(line);
          return normalized === anchor || (normalized.length > 3 && (normalized.includes(anchor) || anchor.includes(normalized)));
        })
      : -1;
  const targetIndex =
    matchedIndex >= 0
      ? matchedIndex
      : Math.max(0, question.projectName ? lines.findIndex((line) => line.includes(question.projectName!)) : 0);
  const field = question.fields[0] || '';
  const cleanAnswer = answer.trim();
  const originalLine = matchedIndex >= 0 ? lines[matchedIndex] || '' : question.anchorText || question.projectName || '';
  const bulletPrefix = originalLine.match(/^\s*[-*]\s+/)?.[0] ?? '- ';

  if (field === 'projectName') {
    const replacement = `### ${cleanAnswer}`;
    if (targetIndex < lines.length) lines[targetIndex] = replacement;
    else lines.push('', '## 项目', replacement);
    return {
      markdown: lines.join('\n'),
      edit: { lineIndex: targetIndex, oldLine: originalLine, newLine: replacement },
    };
  }

  if (field === 'techStack') {
    let insertAt = targetIndex + 1;
    for (let i = targetIndex + 1; i < Math.min(lines.length, targetIndex + 10); i += 1) {
      if (/^#{2,3}\s/.test(lines[i].trim())) break;
      if (lines[i].trim().startsWith('`')) {
        insertAt = i + 1;
        break;
      }
    }
    const newLine = `- **技术细节**：${cleanAnswer}`;
    lines.splice(insertAt, 0, newLine);
    return { markdown: lines.join('\n'), edit: { lineIndex: insertAt, oldLine: '', newLine } };
  }

  const isBullet = matchedIndex >= 0 && /^\s*[-*]\s+/.test(originalLine);
  const oldBody = stripInline(originalLine).replace(/[。；;\s]+$/, '');
  let newBody = cleanAnswer;
  if (field === 'results' && isBullet && oldBody && !oldBody.includes(cleanAnswer)) {
    newBody = `${oldBody}，${cleanAnswer.replace(/^[，,；;\s]+/, '')}`;
  }
  const newLine = `${bulletPrefix}${ensurePeriod(newBody)}`;
  if (isBullet || originalLine.trim().startsWith('-')) {
    lines[targetIndex] = newLine;
    return { markdown: lines.join('\n'), edit: { lineIndex: targetIndex, oldLine: originalLine, newLine } };
  }
  let insertAt = targetIndex + 1;
  if (matchedIndex < 0) {
    while (insertAt < lines.length && !/^#{2,3}\s/.test(lines[insertAt].trim())) insertAt += 1;
  }
  lines.splice(insertAt, 0, newLine);
  return { markdown: lines.join('\n'), edit: { lineIndex: insertAt, oldLine: '', newLine } };
}

function diffMiddle(oldText: string, newText: string) {
  const oldBody = stripInline(oldText);
  const newBody = stripInline(newText);
  let prefix = 0;
  while (prefix < oldBody.length && prefix < newBody.length && oldBody[prefix] === newBody[prefix]) prefix += 1;
  let suffix = 0;
  while (
    suffix < oldBody.length - prefix &&
    suffix < newBody.length - prefix &&
    oldBody[oldBody.length - 1 - suffix] === newBody[newBody.length - 1 - suffix]
  ) {
    suffix += 1;
  }
  return {
    prefix: oldBody.slice(0, prefix),
    removed: oldBody.slice(prefix, oldBody.length - suffix),
    added: newBody.slice(prefix, newBody.length - suffix),
    suffix: suffix ? oldBody.slice(oldBody.length - suffix) : '',
  };
}

function computeLineDiff(before: string, after: string): LineDiffOp[] {
  const a = before
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
  const b = after
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
  const table: number[][] = Array.from({ length: a.length + 1 }, () => Array.from({ length: b.length + 1 }, () => 0));
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      table[i][j] = a[i] === b[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
    }
  }
  const ops: LineDiffOp[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) {
      ops.push({ type: 'same', text: a[i] });
      i += 1;
      j += 1;
    } else if (i < a.length && (j >= b.length || table[i + 1][j] >= table[i][j + 1])) {
      ops.push({ type: 'del', text: a[i] });
      i += 1;
    } else if (j < b.length) {
      ops.push({ type: 'add', text: b[j] });
      j += 1;
    }
  }
  return ops;
}

function PreviewLine({
  line,
  highlighted,
  lineRef,
}: {
  line: string;
  highlighted?: boolean;
  lineRef?: (element: HTMLElement | null) => void;
}) {
  const trimmed = line.trim();
  const highlightClass = highlighted ? 'studio-line-highlight' : undefined;
  if (!trimmed) return <div className="h-2.5" aria-hidden="true" />;
  if (trimmed.startsWith('### ')) {
    return (
      <h3 ref={lineRef} className={cn('mt-4 rounded-lg px-2 py-1 text-[15px] font-semibold text-slate-900', highlightClass)}>
        <InlineText text={trimmed.slice(4)} />
      </h3>
    );
  }
  if (trimmed.startsWith('## ')) {
    return (
      <h2
        ref={lineRef}
        className={cn(
          'mt-6 mb-2 border-b border-slate-200 px-2 pb-2 text-base font-semibold tracking-tight text-slate-900 first:mt-0',
          highlightClass,
        )}
      >
        <InlineText text={trimmed.slice(3)} />
      </h2>
    );
  }
  if (trimmed.startsWith('# ')) {
    return (
      <h1 ref={lineRef} className={cn('mb-3 px-2 text-2xl font-bold tracking-tight text-slate-950', highlightClass)}>
        <InlineText text={trimmed.slice(2)} />
      </h1>
    );
  }
  const bullet = trimmed.match(/^[-*]\s+(.*)$/);
  if (bullet) {
    return (
      <div ref={lineRef} className={cn('flex gap-2.5 rounded-lg px-2 py-1 text-[14px] leading-7 text-slate-700', highlightClass)}>
        <span className="mt-[11px] size-1.5 shrink-0 rounded-full bg-brand-500/80" />
        <div className="min-w-0 flex-1 break-words">
          <InlineText text={bullet[1]} />
        </div>
      </div>
    );
  }
  if (trimmed.startsWith('`') && trimmed.endsWith('`')) {
    return (
      <div ref={lineRef} className={cn('my-1 flex flex-wrap gap-1.5 px-2 py-1', highlightClass)}>
        {trimmed
          .slice(1, -1)
          .split(/[、,，]/)
          .filter(Boolean)
          .map((tag) => (
            <span key={tag} className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
              {tag.trim()}
            </span>
          ))}
      </div>
    );
  }
  return (
    <p ref={lineRef} className={cn('my-1 rounded-lg px-2 py-0.5 text-[14px] leading-7 text-slate-700', highlightClass)}>
      <InlineText text={trimmed} />
    </p>
  );
}

function LiveEditBlock({ edit, typedCount }: { edit: ActiveEdit; typedCount: number }) {
  const diff = diffMiddle(edit.oldLine, edit.newLine);
  const striking = typedCount < 0;
  const visibleAdded = striking ? '' : diff.added.slice(0, typedCount);
  const isBullet = /^\s*[-*]/.test(edit.newLine);

  return (
    <div className="studio-diff-card my-2 rounded-xl border border-brand-200/80 bg-brand-50/40 dark:border-brand-500/30 px-3 py-2">
      <div className="mb-1.5 flex items-center gap-2 text-[11px] font-medium tracking-wide text-brand-700">
        <Sparkles className="size-3" />
        {striking ? '正在替换空泛表述' : typedCount < diff.added.length ? '正在写入你确认的事实' : '已并入简历草稿'}
      </div>
      <div className={cn('text-[14px] leading-7 break-words', isBullet && 'pl-1')}>
        {striking ? (
          <span className="studio-diff-strike text-slate-600">{stripInline(edit.oldLine) || ' '}</span>
        ) : (
          <>
            {diff.prefix && <span className="text-slate-700">{diff.prefix}</span>}
            {diff.removed ? <del className="studio-diff-remove mr-1 px-1">{diff.removed}</del> : null}
            <ins className="studio-diff-add px-0.5 no-underline">
              {visibleAdded}
            </ins>
            {typedCount < diff.added.length ? <span className="studio-caret" aria-hidden="true" /> : null}
            {typedCount >= diff.added.length && diff.suffix ? <span className="text-slate-700">{diff.suffix}</span> : null}
          </>
        )}
      </div>
    </div>
  );
}

export function ResumeStudioOverlay({
  stage,
  targetRole,
  targetCompany,
  plan,
  questions,
  baseMarkdown,
  finalResult,
  error,
  progressLabel,
  onComplete,
  onExit,
  onRetry,
}: ResumeStudioOverlayProps) {
  const [currentIndex, setCurrentIndex] = useState(0);
  const [draft, setDraft] = useState('');
  const [summaries, setSummaries] = useState<StudioAnswerSummary[]>([]);
  const [markdown, setMarkdown] = useState(baseMarkdown || '');
  const [activeEdit, setActiveEdit] = useState<ActiveEdit | null>(null);
  const [typedCount, setTypedCount] = useState(-1);
  const [diffSource, setDiffSource] = useState<string | null>(null);
  const [prepareMessageIndex, setPrepareMessageIndex] = useState(0);
  const baseInitializedRef = useRef(Boolean(baseMarkdown));
  const completedOnceRef = useRef(false);
  const editKeyRef = useRef(0);
  const lineElementRef = useRef<HTMLElement | null>(null);
  const questionCardRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    if (stage === 'asking' && !baseInitializedRef.current) {
      baseInitializedRef.current = true;
      setMarkdown(baseMarkdown);
    }
  }, [stage, baseMarkdown]);

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, []);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onExit();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onExit]);

  useEffect(() => {
    if (stage !== 'preparing') return;
    const timer = window.setInterval(() => setPrepareMessageIndex((index) => (index + 1) % PREPARE_MESSAGES.length), 850);
    return () => window.clearInterval(timer);
  }, [stage]);

  const activeQuestion = stage === 'asking' ? questions[currentIndex] : undefined;
  const lines = useMemo(() => markdown.split('\n'), [markdown]);
  const highlightIndex = useMemo(
    () => (activeQuestion ? findTargetLineIndex(lines, activeQuestion) : -1),
    [activeQuestion, lines],
  );

  useEffect(() => {
    if (highlightIndex < 0 || activeEdit) return;
    const node = lineElementRef.current;
    node?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
  }, [highlightIndex, activeEdit]);

  useEffect(() => {
    if (stage !== 'asking') return;
    questionCardRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
    if (window.innerWidth >= 1024) {
      textareaRef.current?.focus({ preventScroll: true });
    }
  }, [currentIndex, stage]);

  useEffect(() => {
    if (!activeEdit) return;
    setTypedCount(-1);
    const diff = diffMiddle(activeEdit.oldLine, activeEdit.newLine);
    let intervalId = 0;
    const startDelay = window.setTimeout(() => {
      setTypedCount(0);
      intervalId = window.setInterval(() => {
        setTypedCount((count) => {
          const next = count + Math.max(2, Math.ceil(diff.added.length / 24));
          if (next >= diff.added.length) {
            window.clearInterval(intervalId);
            return diff.added.length;
          }
          return next;
        });
      }, 32);
    }, 520);
    const finishTimer = window.setTimeout(() => setActiveEdit(null), 2100);
    return () => {
      window.clearTimeout(startDelay);
      window.clearInterval(intervalId);
      window.clearTimeout(finishTimer);
    };
  }, [activeEdit]);

  useEffect(() => {
    if (stage !== 'completed' || !finalResult || completedOnceRef.current) return;
    completedOnceRef.current = true;
    const finalMarkdown = finalResult.optimizedResume?.markdown || finalResult.reviewPreviewResume?.markdown || '';
    setDiffSource(markdown);
    const timer = window.setTimeout(() => {
      if (finalMarkdown) setMarkdown(finalMarkdown);
      setDiffSource(null);
      setActiveEdit(null);
    }, 2300);
    return () => window.clearTimeout(timer);
    // Snapshot the locally edited draft once when the final response arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stage, finalResult]);

  const finalOps = useMemo(
    () => (diffSource !== null && finalResult ? computeLineDiff(diffSource, finalResult.optimizedResume?.markdown || '') : []),
    [diffSource, finalResult],
  );

  const totalQuestions = Math.max(questions.length, 1);
  const answeredCount = summaries.length;
  const questionProgress =
    stage === 'completed' ? 100 : stage === 'generating' ? 92 : stage === 'asking' ? Math.round((answeredCount / totalQuestions) * 100) : 6;
  const field = activeQuestion?.fields[0] || '';

  function commitAnswer(skip: boolean) {
    if (!activeQuestion || stage !== 'asking') return;
    const value = draft.trim();
    if (!skip && !value && field) return;
    const questionId = activeQuestion.id || `question-${currentIndex}`;
    const effectiveAnswer = skip ? '' : value || '按优化计划直接开始';
    const summary: StudioAnswerSummary = {
      questionId,
      question: activeQuestion.question || activeQuestion.message,
      answer: effectiveAnswer,
      skipped: skip,
    };
    const nextSummaries = [...summaries, summary];
    setSummaries(nextSummaries);

    if (!skip && value) {
      const result = buildLocalPreviewEdit(markdown, activeQuestion, value);
      setMarkdown(result.markdown);
      editKeyRef.current += 1;
      setActiveEdit({ ...result.edit, key: editKeyRef.current });
    } else {
      setActiveEdit(null);
    }

    setDraft('');
    if (currentIndex + 1 < questions.length) {
      setCurrentIndex((index) => index + 1);
      return;
    }

    const clarifications: ResumeClarification[] = nextSummaries
      .filter((item) => !item.skipped)
      .map((item) => {
        const sourceQuestion = questions.find((q, index) => (q.id || `question-${index}`) === item.questionId);
        const rawAnswer = item.answer === '按优化计划直接开始' ? '' : item.answer;
        return {
          questionId: item.questionId,
          field: sourceQuestion?.fields[0] || '',
          answer: rawAnswer,
          projectKey: sourceQuestion?.projectKey,
          projectName: sourceQuestion?.projectName,
          projectIndex: sourceQuestion?.projectIndex,
          originalText: sourceQuestion?.anchorText,
        };
      })
      .filter((item) => item.answer.trim());
    onComplete(clarifications);
  }

  const generationSteps = [
    { label: '整合你确认的经历与证据', threshold: 0 },
    { label: '按岗位重点改写项目表达', threshold: 1 },
    { label: '核对数字、技术与事实依据', threshold: 2 },
    { label: '完成排版与 ATS 可读性检查', threshold: 3 },
  ];
  const activeGenerationStep =
    stage === 'completed' ? 4 : progressLabel?.includes('事实') || progressLabel?.includes('校验') ? 2 : progressLabel?.includes('ATS') ? 3 : 1;

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label="简历共创工作区"
      className="studio-shell fixed inset-0 z-[120] flex flex-col overflow-hidden text-slate-900 dark:text-slate-100"
    >
      <div className="pointer-events-none absolute inset-0 overflow-hidden" aria-hidden="true">
        <div className="studio-orb studio-orb-one" />
        <div className="studio-orb studio-orb-two" />
      </div>

      <header className="relative z-10 flex shrink-0 items-center justify-between gap-4 border-b border-slate-200/80 bg-white/75 px-5 py-3.5 backdrop-blur-xl dark:border-slate-800 dark:bg-slate-900/80 md:px-8">
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-brand-500 text-[var(--brand-contrast)] shadow-sm">
            <Sparkles className="size-5" />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="truncate text-base font-semibold tracking-tight">简历共创</h1>
              <span className="hidden rounded-full bg-brand-50 px-2.5 py-0.5 text-xs font-medium text-brand-700 dark:bg-brand-500/15 dark:text-brand-300 sm:inline-flex">
                {targetRole}
                {targetCompany ? ` · ${targetCompany}` : ''}
              </span>
            </div>
            <p className="truncate text-xs text-slate-500 dark:text-slate-400">
              {stage === 'preparing' && '先理解，再提问'}
              {stage === 'asking' && '只问你确认过的事实，其余交给我'}
              {stage === 'generating' && '正在把你的回答变成有依据的表达'}
              {stage === 'completed' && '终版已完成全部检查'}
              {stage === 'error' && '这次生成没有完成'}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          {stage === 'completed' && (
            <Button variant="accent" className="shadow-sm" onClick={onExit}>
              查看最终简历
              <ArrowRight className="size-4" />
            </Button>
          )}
          <Button variant="ghost" className="text-slate-600 hover:bg-slate-200/60 hover:text-slate-950 dark:text-slate-300" onClick={onExit}>
            <X className="size-4" />
            <span className="hidden sm:inline">退出全屏</span>
          </Button>
        </div>
      </header>

      {stage === 'preparing' && (
        <div className="relative z-10 flex flex-1 items-center justify-center px-6">
          <div className="w-full max-w-xl text-center">
            <div className="relative mx-auto mb-10 h-44 w-64">
              <div className="studio-ring absolute inset-0 m-auto size-40 rounded-full border border-brand-300/50" />
              <div className="studio-ring studio-ring-delayed absolute inset-0 m-auto size-52 rounded-full border border-dashed border-brand-300/40" />
              <div className="studio-sheet studio-sheet-back absolute top-5 left-1/2 h-36 w-28 -translate-x-[68%] -rotate-12 rounded-xl border border-slate-200 bg-white/80 shadow-lg" />
              <div className="studio-sheet studio-sheet-mid absolute top-4 left-1/2 h-36 w-28 -translate-x-[32%] rotate-12 rounded-xl border border-slate-200 bg-white/90 shadow-xl" />
              <div className="studio-sheet-front absolute top-1 left-1/2 h-40 w-32 -translate-x-1/2 rounded-xl bg-white p-4 text-left shadow-2xl ring-1 ring-slate-900/10">
                <div className="mb-3 h-2 w-12 rounded-full bg-slate-900" />
                <div className="space-y-2">
                  <div className="h-1.5 w-full rounded-full bg-slate-200" />
                  <div className="h-1.5 w-4/5 rounded-full bg-slate-200" />
                  <div className="h-1.5 w-11/12 rounded-full bg-brand-300" />
                  <div className="h-1.5 w-3/5 rounded-full bg-slate-200" />
                  <div className="h-1.5 w-full rounded-full bg-brand-200" />
                </div>
                <div className="studio-scan-line absolute inset-x-3 h-8 rounded bg-gradient-to-b from-transparent via-brand-200/45 to-transparent" />
              </div>
            </div>
            <p className="text-xs font-semibold tracking-[0.22em] text-brand-700 uppercase">Resume Intelligence</p>
            <h2 key={prepareMessageIndex} className="ja-detail-in mt-3 text-2xl font-semibold tracking-tight md:text-3xl">
              {PREPARE_MESSAGES[prepareMessageIndex]}
            </h2>
            <p className="mt-3 text-sm text-slate-500">先补齐能证明的事实，再动笔改写，让每一句话都经得起面试追问。</p>
            <div className="mx-auto mt-8 h-1.5 max-w-sm overflow-hidden rounded-full bg-slate-200/80">
              <div className="agent-progress-bar h-full w-1/2 rounded-full bg-gradient-to-r from-brand-400 to-brand-600" />
            </div>
          </div>
        </div>
      )}

      {(stage === 'asking' || stage === 'generating' || stage === 'completed' || stage === 'error') && (
        <div className="relative z-10 flex min-h-0 flex-1 flex-col lg:flex-row">
          <section className="flex max-h-[52vh] min-h-0 w-full shrink-0 flex-col border-b border-slate-200 bg-white/55 backdrop-blur-sm lg:max-h-none lg:w-[43%] lg:border-r lg:border-b-0 xl:w-[42%] dark:border-slate-800 dark:bg-slate-900/45">
            <div className="border-b border-slate-200/70 px-5 pt-4 pb-3.5 md:px-8 dark:border-slate-800/80">
              <div className="flex items-center justify-between text-xs font-medium">
                <span className="text-slate-700 dark:text-slate-200">
                  {stage === 'asking' && `问题 ${Math.min(currentIndex + 1, totalQuestions)} / ${totalQuestions}`}
                  {stage === 'generating' && '正在生成终版简历'}
                  {stage === 'completed' && '全部任务已完成'}
                  {stage === 'error' && '生成中断'}
                </span>
                <span className="tabular-nums text-slate-500">{questionProgress}%</span>
              </div>
              <div
                role="progressbar"
                aria-label="简历共创进度"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={questionProgress}
                className="mt-2.5 h-1.5 overflow-hidden rounded-full bg-slate-200/90 dark:bg-slate-800"
              >
                <div
                  className="h-full rounded-full bg-gradient-to-r from-brand-400 via-brand-500 to-brand-600 transition-all duration-500 ease-out"
                  style={{ width: `${questionProgress}%` }}
                />
              </div>
            </div>

            {stage === 'asking' && activeQuestion && (
              <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5 md:px-8">
                {currentIndex === 0 && plan.length > 0 && (
                  <details className="group mb-5 rounded-2xl border border-slate-200/90 bg-white/80 px-4 py-3 open:bg-white dark:border-slate-800 dark:bg-slate-900">
                    <summary className="cursor-pointer list-none text-xs font-medium text-slate-600 select-none dark:text-slate-300">
                      <span className="inline-flex items-center gap-2">
                        <FileText className="size-3.5 text-brand-600" />
                        本次优化计划 · {plan.length} 个重点
                        <span className="ml-auto text-slate-400 group-open:hidden">展开</span>
                      </span>
                    </summary>
                    <ul className="mt-3 space-y-2 border-t border-slate-100 pt-3 text-xs leading-5 text-slate-600 dark:border-slate-800 dark:text-slate-300">
                      {plan.map((item, index) => (
                        <li key={`${index}-${item}`} className="flex gap-2">
                          <Check className="mt-0.5 size-3.5 shrink-0 text-emerald-600" />
                          <span>{item}</span>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}

                {summaries.slice(-3).map((item) => (
                  <div key={item.questionId} className="mb-4 space-y-2 opacity-75">
                    <div className="flex items-center gap-2 text-xs text-slate-500">
                      <CheckCircle2 className="size-3.5 text-emerald-500" />
                      <span className="line-clamp-1">{item.question}</span>
                    </div>
                    <div className="ml-8 rounded-2xl rounded-tr-sm bg-slate-900 px-4 py-2.5 text-xs leading-6 text-white dark:bg-slate-800">
                      {item.skipped ? '暂时跳过，不补充这一项' : item.answer}
                    </div>
                  </div>
                ))}

                <div key={activeQuestion.id || currentIndex} ref={questionCardRef} className="ja-bubble-assistant scroll-mt-4">
                  <div className="mb-3 flex flex-wrap items-center gap-2">
                    <span className="rounded-full bg-brand-50 px-2.5 py-1 text-xs font-semibold text-brand-700 dark:bg-brand-500/15 dark:text-brand-300">
                      {FIELD_LABELS[field] || '优化确认'}
                    </span>
                    {activeQuestion.projectName && (
                      <span className="max-w-full truncate text-xs text-slate-500">关联：{activeQuestion.projectName}</span>
                    )}
                  </div>
                  <h2 className="text-xl leading-8 font-semibold tracking-tight text-slate-950 md:text-[22px] md:leading-9 dark:text-white">
                    {activeQuestion.question || activeQuestion.message}
                  </h2>
                  {activeQuestion.hint && (
                    <p className="mt-2.5 text-sm leading-6 text-slate-500 dark:text-slate-400">{activeQuestion.hint}</p>
                  )}
                  {activeQuestion.anchorText && (
                    <div className="mt-4 hidden rounded-xl border border-brand-200/70 bg-brand-50/70 px-3.5 py-2.5 text-xs leading-6 text-slate-600 sm:block dark:border-brand-500/20 dark:bg-brand-500/5 dark:text-slate-300">
                      <span className="mr-2 font-medium text-brand-800 dark:text-brand-300">原文对应</span>
                      {activeQuestion.anchorText}
                    </div>
                  )}

                  {field ? (
                    <div className="mt-5">
                      <div className="mb-2 flex items-center justify-between">
                        <label htmlFor="studio-answer" className="text-xs font-medium text-slate-700 dark:text-slate-200">
                          你的回答
                        </label>
                        <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                          <Keyboard className="size-3" /> Ctrl + Enter 提交
                        </span>
                      </div>
                      <textarea
                        ref={textareaRef}
                        id="studio-answer"
                        rows={3}
                        value={draft}
                        placeholder={activeQuestion.placeholder || '写下你确定的事实，越具体越好…'}
                        onChange={(event) => setDraft(event.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && draft.trim()) {
                            event.preventDefault();
                            commitAnswer(false);
                          }
                        }}
                        className="w-full resize-none rounded-2xl border border-slate-200 bg-white px-4 py-3.5 text-sm leading-7 text-slate-900 shadow-xs transition placeholder:text-slate-400 focus:border-brand-400 focus:ring-4 focus:ring-brand-500/15 focus:outline-none dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                      />
                    </div>
                  ) : (
                    <div className="mt-5 rounded-2xl border border-emerald-200/80 bg-emerald-50/70 px-4 py-3 text-xs leading-6 text-emerald-900 dark:border-emerald-500/20 dark:bg-emerald-500/10 dark:text-emerald-200">
                      已确认的原文会保留，所有改写还会经过一次事实校验。
                    </div>
                  )}

                  <div className="mt-4 flex flex-wrap items-center gap-2.5 pb-4">
                    {field ? (
                      <Button
                        size="lg"
                        variant="accent"
                        className="shadow-md shadow-brand-500/15"
                        disabled={!draft.trim()}
                        onClick={() => commitAnswer(false)}
                      >
                        {currentIndex + 1 === questions.length ? '完成补充，开始优化' : '确认，下一题'}
                        <ArrowRight className="size-4" />
                      </Button>
                    ) : (
                      <Button
                        size="lg"
                        variant="accent"
                        className="shadow-md shadow-brand-500/15"
                        onClick={() => commitAnswer(false)}
                      >
                        按计划开始优化
                        <ArrowRight className="size-4" />
                      </Button>
                    )}
                    {field && (
                      <Button size="lg" variant="ghost" className="text-slate-500 hover:text-slate-900" onClick={() => commitAnswer(true)}>
                        {currentIndex + 1 === questions.length ? '跳过这题并完成' : '没有数据，跳过'}
                      </Button>
                    )}
                  </div>
                  <p className="hidden pb-2 text-[11px] leading-5 text-slate-400 sm:block">
                    你的回答会先并入右侧对应位置，完成所有问题后统一精修。
                  </p>
                </div>
              </div>
            )}

            {(stage === 'generating' || stage === 'completed') && (
              <div className="min-h-0 flex-1 overflow-y-auto px-5 py-7 md:px-8">
                <div className="mb-7 flex items-center gap-4">
                  <div
                    className={cn(
                      'flex size-12 items-center justify-center rounded-2xl shadow-sm',
                      stage === 'completed' ? 'bg-emerald-500 text-white' : 'bg-brand-100 text-brand-700',
                    )}
                  >
                    {stage === 'completed' ? <Check className="size-6" /> : <PenLine className="size-5 animate-pulse" />}
                  </div>
                  <div>
                    <h2 className="text-lg font-semibold tracking-tight">
                      {stage === 'completed' ? '这份简历已经准备好了' : progressLabel || '正在精修你的简历'}
                    </h2>
                    <p className="mt-0.5 text-xs text-slate-500">
                      已采纳 {summaries.filter((s) => !s.skipped).length} 条补充，跳过 {summaries.filter((s) => s.skipped).length} 条
                    </p>
                  </div>
                </div>

                <div className="space-y-2.5">
                  {generationSteps.map((item) => {
                    const done = stage === 'completed' || activeGenerationStep > item.threshold;
                    const active = stage === 'generating' && activeGenerationStep === item.threshold;
                    return (
                      <div
                        key={item.label}
                        className={cn(
                          'flex items-center gap-3 rounded-xl border px-3.5 py-3 text-sm transition-all duration-300',
                          done && 'border-emerald-200/70 bg-emerald-50/55 text-emerald-950 dark:border-emerald-500/20 dark:bg-emerald-500/10 dark:text-emerald-100',
                          active && 'border-brand-200 bg-white text-slate-900 shadow-sm dark:border-brand-500/30 dark:bg-slate-900 dark:text-white',
                          !done && !active && 'border-transparent bg-white/40 text-slate-400 dark:bg-slate-900/30',
                        )}
                      >
                        {done ? (
                          <CheckCircle2 className="size-4 shrink-0 text-emerald-500" />
                        ) : active ? (
                          <Loader2 className="size-4 shrink-0 animate-spin text-brand-500" />
                        ) : (
                          <span className="size-4 shrink-0 rounded-full border border-slate-300 dark:border-slate-700" />
                        )}
                        <span>{item.label}</span>
                      </div>
                    );
                  })}
                </div>

                {summaries.some((item) => !item.skipped) && (
                  <div className="mt-7">
                    <p className="mb-3 text-xs font-medium text-slate-500">本次确认的事实来源</p>
                    <div className="space-y-2">
                      {summaries
                        .filter((item) => !item.skipped)
                        .slice(0, 4)
                        .map((item) => (
                          <div key={item.questionId} className="rounded-xl bg-white/80 px-3.5 py-2.5 text-xs leading-5 text-slate-600 ring-1 ring-slate-200/60 dark:bg-slate-900/70 dark:text-slate-300 dark:ring-slate-800">
                            <span className="text-slate-400">{FIELD_LABELS[questions.find((q, i) => (q.id || `question-${i}`) === item.questionId)?.fields[0] || ''] || '补充'} · </span>
                            {item.answer}
                          </div>
                        ))}
                    </div>
                  </div>
                )}
                {stage === 'completed' && (
                  <Button className="mt-7 w-full" variant="outline" onClick={onExit}>
                    立即返回结果页
                    <ArrowRight className="size-4" />
                  </Button>
                )}
              </div>
            )}

            {stage === 'error' && (
              <div className="flex flex-1 items-center px-6 py-8">
                <div className="w-full rounded-3xl border border-rose-200 bg-white p-6 shadow-sm dark:border-rose-500/25 dark:bg-slate-900">
                  <p className="text-lg font-semibold text-rose-700 dark:text-rose-300">没有顺利完成这次优化</p>
                  <p role="alert" className="mt-2 text-sm leading-6 text-slate-600 dark:text-slate-300">
                    {error || '服务暂时不可用，请稍后重试。'}
                  </p>
                  <div className="mt-5 flex flex-wrap gap-3">
                    <Button onClick={onRetry}>
                      <RotateCcw className="size-4" />
                      重新尝试
                    </Button>
                    <Button variant="outline" onClick={onExit}>
                      返回编辑
                    </Button>
                  </div>
                </div>
              </div>
            )}
          </section>

          <section className="flex min-h-0 flex-1 flex-col studio-desk">
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 px-5 py-3.5 md:px-7">
              <div className="flex items-center gap-2.5">
                <span
                  className={cn(
                    'size-2 rounded-full',
                    stage === 'completed' ? 'bg-emerald-500' : 'animate-pulse bg-brand-500',
                  )}
                />
                <span className="text-xs font-medium text-slate-700 dark:text-slate-200">
                  {stage === 'completed'
                    ? '优化终稿 · 已通过事实与格式检查'
                    : stage === 'generating'
                      ? '正在写入优化内容'
                      : summaries.length
                        ? `实时草稿 · 已并入 ${summaries.filter((s) => !s.skipped).length} 处补充`
                        : '原始简历预览'}
                </span>
              </div>
              <div className="flex items-center gap-2 text-[11px] text-slate-500">
                <span className="inline-flex items-center gap-1 rounded-full bg-white/80 px-2 py-1 shadow-2xs dark:bg-slate-900">
                  <span className="size-2 rounded-full bg-emerald-400" /> 新增 / 优化
                </span>
                <span className="inline-flex items-center gap-1 rounded-full bg-white/80 px-2 py-1 shadow-2xs dark:bg-slate-900">
                  <span className="size-2 rounded-full bg-rose-400" /> 替换
                </span>
              </div>
            </div>

            <div className="studio-paper-scroll min-h-0 flex-1 overflow-y-auto px-4 pb-12 md:px-8 lg:px-10">
              <article className="studio-paper mx-auto w-full max-w-[780px] rounded-sm bg-white px-6 py-8 shadow-[0_20px_55px_-28px_rgba(15,23,42,0.28),0_2px_8px_rgba(15,23,42,0.04)] ring-1 ring-slate-900/5 md:px-11 md:py-11 dark:bg-slate-900 dark:ring-slate-800">
                {diffSource !== null ? (
                  <div className="space-y-0.5">
                    {finalOps.map((op, index) =>
                      op.type === 'same' ? (
                        <PreviewLine key={`${index}-${op.text}`} line={op.text} />
                      ) : (
                        <div
                          key={`${index}-${op.type}-${op.text}`}
                          className={cn(
                            'studio-final-diff-line rounded-lg px-2.5 py-1 text-sm leading-7 break-words',
                            op.type === 'add'
                              ? 'bg-emerald-50 text-emerald-950 ring-1 ring-emerald-200/60 dark:bg-emerald-500/10 dark:text-emerald-100'
                              : 'text-rose-500/70 line-through decoration-rose-400',
                          )}
                          style={{ animationDelay: `${Math.min(index * 38, 1500)}ms` }}
                        >
                          {op.type === 'add' ? '+ ' : '− '}
                          {stripInline(op.text)}
                        </div>
                      ),
                    )}
                  </div>
                ) : (
                  lines.map((line, index) => {
                    if (activeEdit && index === activeEdit.lineIndex) {
                      return <LiveEditBlock key={`edit-${activeEdit.key}`} edit={activeEdit} typedCount={typedCount} />;
                    }
                    return (
                      <PreviewLine
                        key={`${index}-${line}`}
                        line={line}
                        highlighted={stage === 'asking' && index === highlightIndex}
                        lineRef={
                          stage === 'asking' && index === highlightIndex
                            ? (element) => {
                                lineElementRef.current = element;
                              }
                            : undefined
                        }
                      />
                    );
                  })
                )}

                {stage === 'generating' && (
                  <div className="mt-6 flex items-center gap-2 rounded-xl bg-slate-50 px-3 py-2.5 text-xs text-slate-500 dark:bg-slate-800/60 dark:text-slate-300">
                    <Loader2 className="size-3.5 animate-spin text-brand-500" />
                    正在对照原文证据逐段精修，右侧将在终稿通过检查后展示完整变化
                  </div>
                )}
              </article>
            </div>
          </section>
        </div>
      )}
    </div>,
    document.body,
  );
}
