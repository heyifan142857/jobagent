import { ResumeAnswerField } from './ResumeAnswerField';
import { useResumeAnswers } from '../useResumeAnswers';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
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
  onFinalAnimationSettled?: () => void;
};

type LiveEditPhase = 'mark' | 'delete' | 'type' | 'settle';

type LiveEditState = {
  seq: number;
  lineIndex: number;
  templateLine: string;
  phase: LiveEditPhase;
  prefix: string;
  removedText: string;
  visibleRemoved: string;
  typedText: string;
  suffix: string;
};

type Pace = {
  markMs: number;
  deleteTicks: number;
  deleteMs: number;
  typeTicks: number;
  typeMs: number;
  settleMs: number;
};

type PlanItem = { type: 'same'; count: number } | { type: 'change'; dels: string[]; adds: string[] };

type LocalVisualTask = {
  key: number;
  oldLine: string;
  newLine: string;
  hintIndex: number;
};

const LOCAL_PACE: Pace = { markMs: 260, deleteTicks: 6, deleteMs: 22, typeTicks: 9, typeMs: 30, settleMs: 80 };
const FINAL_PACE: Pace = { markMs: 260, deleteTicks: 7, deleteMs: 22, typeTicks: 12, typeMs: 32, settleMs: 90 };
const FAST_FINAL_PACE: Pace = { markMs: 110, deleteTicks: 5, deleteMs: 16, typeTicks: 8, typeMs: 22, settleMs: 45 };

const FIELD_LABELS: Record<string, string> = {
  fact: '事实核实',
  projectName: '项目定位',
  responsibilities: '个人贡献',
  techStack: '技术细节',
  results: '成果证据',
};

const PREPARE_MESSAGES = ['正在读懂你的项目与经历', '正在对照目标岗位的要求', '正在定位值得追问的细节'];

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms);
  });
}

function stripInline(value: string): string {
  return value
    .replace(/^\s*(?:[-*+]|\d+[.)])\s+/, '')
    .replace(/^#{1,6}\s+/, '')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .trim();
}

function normalizeLine(value: string): string {
  return stripInline(value)
    .replace(/[^\p{L}\p{N}]+/gu, '')
    .toLowerCase();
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

function previewFactEdit(markdown: string, anchor: string | null | undefined, answer: string) {
  if (!anchor || markdown.indexOf(anchor) !== markdown.lastIndexOf(anchor)) return null;
  const lines = markdown.split('\n');
  const lineIndex = lines.findIndex((line) => line.includes(anchor));
  if (lineIndex < 0) return null;
  const oldLine = lines[lineIndex];
  const newLine = oldLine.replace(anchor, () => answer);
  lines[lineIndex] = newLine;
  return { markdown: lines.join('\n'), edit: { lineIndex, oldLine, newLine } };
}

function buildLocalPreviewEdit(
  markdown: string,
  question: ResumeUserInputRequest,
  answer: string,
): { markdown: string; edit: { lineIndex: number; oldLine: string; newLine: string } } {
  const lines = markdown.split('\n');
  const anchor = normalizeLine(question.anchorText || '');
  const exactIndex = anchor.length >= 2 ? lines.findIndex((line) => normalizeLine(line) === anchor) : -1;
  const matchedIndex =
    exactIndex >= 0
      ? exactIndex
      : anchor.length >= 2
        ? lines.findIndex((line) => {
            const normalized = normalizeLine(line);
            return normalized.includes(anchor) || (normalized.length >= 6 && anchor.includes(normalized));
          })
        : -1;
  const targetIndex =
    matchedIndex >= 0
      ? matchedIndex
      : Math.max(0, question.projectName ? lines.findIndex((line) => line.includes(question.projectName!)) : 0);
  const field = question.fields[0] || '';
  const cleanAnswer = answer.trim();
  const originalLine =
    matchedIndex >= 0 ? lines[matchedIndex] || '' : question.anchorText || question.projectName || '';
  const bulletPrefix = originalLine.match(/^\s*[-*]\s+/)?.[0] ?? '- ';

  if (question.type === 'missing_project') {
    let section = lines.findIndex((line) => /^##\s+项目/.test(line));
    if (section < 0) {
      const skills = lines.findIndex((line) => /^##\s+技能/.test(line));
      section = skills < 0 ? lines.length : skills;
      lines.splice(section, 0, '## 项目');
    }
    let lineIndex = section + 1;
    while (lineIndex < lines.length && !/^##\s/.test(lines[lineIndex])) lineIndex += 1;
    const newLine = field === 'projectName' ? `### ${cleanAnswer}` : `- ${cleanAnswer}`;
    lines.splice(lineIndex, 0, newLine);
    return { markdown: lines.join('\n'), edit: { lineIndex, oldLine: '', newLine } };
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
  const cleanPart = cleanAnswer.replace(/^[，,；;\s]+/, '').replace(/[。；\s]+$/, '');
  let newBody = cleanPart;
  if (oldBody && !oldBody.includes(cleanPart) && cleanPart) {
    newBody =
      cleanPart.includes(oldBody) || /^(?:不是|更正|改为|应该是|其实是)/.test(cleanPart)
        ? cleanPart
        : `${oldBody}，${cleanPart}`;
  } else if (oldBody) {
    newBody = oldBody;
  }
  if (field === 'projectName') {
    newBody = cleanAnswer;
  }
  const headingPrefix = originalLine.match(/^\s*#+\s+/)?.[0] ?? '';
  const newLine = isBullet ? `${bulletPrefix}${ensurePeriod(newBody)}` : `${headingPrefix}${ensurePeriod(newBody)}`;
  if (matchedIndex >= 0) {
    lines[matchedIndex] = newLine;
    return { markdown: lines.join('\n'), edit: { lineIndex: matchedIndex, oldLine: originalLine, newLine } };
  }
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

function buildChangePlan(beforeLines: string[], afterLines: string[]): PlanItem[] {
  const a = beforeLines.filter((line) => line.trim()).map((raw) => ({ key: raw.trim(), raw }));
  const b = afterLines.filter((line) => line.trim()).map((raw) => ({ key: raw.trim(), raw }));
  const table: number[][] = Array.from({ length: a.length + 1 }, () => Array.from({ length: b.length + 1 }, () => 0));
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      table[i][j] = a[i].key === b[j].key ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
    }
  }

  const ops: Array<{ type: 'same' | 'del' | 'add'; raw: string }> = [];
  let i = 0;
  let j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i].key === b[j].key) {
      ops.push({ type: 'same', raw: a[i].raw });
      i += 1;
      j += 1;
    } else if (i < a.length && (j >= b.length || table[i + 1][j] >= table[i][j + 1])) {
      ops.push({ type: 'del', raw: a[i].raw });
      i += 1;
    } else if (j < b.length) {
      ops.push({ type: 'add', raw: b[j].raw });
      j += 1;
    }
  }

  const plan: PlanItem[] = [];
  for (const op of ops) {
    const last = plan[plan.length - 1];
    if (op.type === 'same') {
      if (last && last.type === 'same') last.count += 1;
      else plan.push({ type: 'same', count: 1 });
    } else {
      const change = last && last.type === 'change' ? last : { type: 'change' as const, dels: [], adds: [] };
      if (change !== last) plan.push(change);
      if (op.type === 'del') change.dels.push(op.raw);
      else change.adds.push(op.raw);
    }
  }
  return plan;
}

function countChangeSteps(plan: PlanItem[]): number {
  return plan.reduce(
    (sum, item) => (item.type === 'change' ? sum + Math.max(item.dels.length, item.adds.length) : sum),
    0,
  );
}

function skipBlankLines(lines: string[], start: number): number {
  let i = start;
  while (i < lines.length && !lines[i].trim()) i += 1;
  return i;
}

function advancePastSame(lines: string[], start: number, nonEmptyCount: number): number {
  let i = start;
  let seen = 0;
  while (i < lines.length && seen < nonEmptyCount) {
    if (lines[i].trim()) seen += 1;
    i += 1;
  }
  return skipBlankLines(lines, i);
}

async function playModify(
  params: { lineIndex: number; oldLine: string; newLine: string; templateLine: string; pace: Pace; seq: number },
  io: { isCancelled: () => boolean; onState: (state: LiveEditState | null) => void },
): Promise<boolean> {
  const { lineIndex, oldLine, newLine, templateLine, pace, seq } = params;
  const diff = diffMiddle(oldLine, newLine);
  const removedChars = Array.from(diff.removed);
  const addedChars = Array.from(diff.added);
  const base = {
    seq,
    lineIndex,
    templateLine: templateLine || oldLine || newLine,
    prefix: diff.prefix,
    suffix: diff.suffix,
  };
  const emit = (state: LiveEditState) => {
    if (!io.isCancelled()) io.onState(state);
  };

  if (removedChars.length > 0) {
    emit({
      ...base,
      phase: 'mark',
      removedText: diff.removed,
      visibleRemoved: diff.removed,
      typedText: '',
    });
    await sleep(pace.markMs);
    if (io.isCancelled()) return false;

    const chunk = Math.max(1, Math.ceil(removedChars.length / pace.deleteTicks));
    for (let remaining = removedChars.length - chunk; remaining > 0; remaining -= chunk) {
      emit({
        ...base,
        phase: 'delete',
        removedText: diff.removed,
        visibleRemoved: removedChars.slice(0, remaining).join(''),
        typedText: '',
      });
      await sleep(pace.deleteMs);
      if (io.isCancelled()) return false;
    }
    emit({
      ...base,
      phase: 'delete',
      removedText: diff.removed,
      visibleRemoved: '',
      typedText: '',
    });
    await sleep(pace.deleteMs);
    if (io.isCancelled()) return false;
  }

  if (addedChars.length > 0) {
    const chunk = Math.max(1, Math.ceil(addedChars.length / pace.typeTicks));
    emit({
      ...base,
      phase: 'type',
      removedText: '',
      visibleRemoved: '',
      typedText: '',
    });
    await sleep(pace.typeMs);
    if (io.isCancelled()) return false;
    for (let count = chunk; count < addedChars.length + chunk; count += chunk) {
      const clamped = Math.min(count, addedChars.length);
      emit({
        ...base,
        phase: 'type',
        removedText: '',
        visibleRemoved: '',
        typedText: addedChars.slice(0, clamped).join(''),
      });
      if (clamped >= addedChars.length) break;
      await sleep(pace.typeMs);
      if (io.isCancelled()) return false;
    }
  }

  emit({
    ...base,
    phase: 'settle',
    removedText: '',
    visibleRemoved: '',
    typedText: diff.added,
  });
  await sleep(pace.settleMs);
  return !io.isCancelled();
}

function LiveLineBody({ state }: { state: LiveEditState }) {
  const deleting = state.phase === 'mark' || state.phase === 'delete';
  const showCaret = state.phase !== 'settle';

  return (
    <>
      {state.prefix ? <span>{state.prefix}</span> : null}
      {deleting && state.visibleRemoved ? (
        <span className={cn('live-removed', state.phase === 'mark' && 'live-mark-strike')}>{state.visibleRemoved}</span>
      ) : null}
      {!deleting && state.typedText ? <span className="live-added">{state.typedText}</span> : null}
      {showCaret ? <span className="studio-caret" aria-hidden="true" /> : null}
      {state.suffix ? <span>{state.suffix}</span> : null}
    </>
  );
}

function LiveLine({ state }: { state: LiveEditState }) {
  const ref = useRef<HTMLElement | null>(null);
  const trimmed = state.templateLine.trim();
  const highlightClass = 'live-line-wash';

  useEffect(() => {
    ref.current?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
  }, [state.seq]);

  if (trimmed.startsWith('### ')) {
    return (
      <h3
        ref={(node) => {
          ref.current = node;
        }}
        className={cn('mt-4 rounded-[3px] px-2 py-1 text-[15px] font-semibold text-slate-900', highlightClass)}
      >
        <LiveLineBody state={state} />
      </h3>
    );
  }
  if (trimmed.startsWith('## ')) {
    return (
      <h2
        ref={(node) => {
          ref.current = node;
        }}
        className={cn(
          'mt-6 mb-2 border-b border-slate-200 px-2 pb-2 text-base font-semibold tracking-tight text-slate-900 first:mt-0',
          highlightClass,
        )}
      >
        <LiveLineBody state={state} />
      </h2>
    );
  }
  if (trimmed.startsWith('# ')) {
    return (
      <h1
        ref={(node) => {
          ref.current = node;
        }}
        className={cn('mb-3 rounded-[3px] px-2 text-2xl font-bold tracking-tight text-slate-950', highlightClass)}
      >
        <LiveLineBody state={state} />
      </h1>
    );
  }
  if (/^[-*]\s+/.test(trimmed) || state.phase !== 'settle') {
    if (/^[-*]\s+/.test(trimmed)) {
      return (
        <div
          ref={(node) => {
            ref.current = node;
          }}
          className={cn('flex gap-2.5 rounded-[3px] px-2 py-1 text-[14px] leading-7 text-slate-700', highlightClass)}
        >
          <span className="mt-[11px] size-1.5 shrink-0 rounded-full bg-brand-500/80" />
          <div className="min-w-0 flex-1 break-words">
            <LiveLineBody state={state} />
          </div>
        </div>
      );
    }
  }
  return (
    <p
      ref={(node) => {
        ref.current = node;
      }}
      className={cn('my-1 rounded-[3px] px-2 py-0.5 text-[14px] leading-7 text-slate-700', highlightClass)}
    >
      <LiveLineBody state={state} />
    </p>
  );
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
      <h3
        ref={lineRef}
        className={cn('mt-4 rounded-lg px-2 py-1 text-[15px] font-semibold text-slate-900', highlightClass)}
      >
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
      <div
        ref={lineRef}
        className={cn('flex gap-2.5 rounded-lg px-2 py-1 text-[14px] leading-7 text-slate-700', highlightClass)}
      >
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

function prefersReducedMotionNow(): boolean {
  return (
    document.documentElement.classList.contains('reduce-motion') ||
    (typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  );
}

export function ResumeStudioOverlay({
  stage,
  targetRole,
  targetCompany,
  plan,
  questions: requests,
  baseMarkdown,
  finalResult,
  error,
  progressLabel,
  onComplete,
  onExit,
  onRetry,
  onFinalAnimationSettled,
}: ResumeStudioOverlayProps) {
  const [currentIndex, setCurrentIndex] = useState(0);
  const { items: questions, answer, update, ready, value, confirmed } = useResumeAnswers(requests, currentIndex);
  const [summaries, setSummaries] = useState<StudioAnswerSummary[]>([]);
  const [markdown, setMarkdown] = useState(baseMarkdown || '');
  const [liveEdit, setLiveEdit] = useState<LiveEditState | null>(null);
  const [finalSettled, setFinalSettled] = useState(false);
  const [scanLineIndex, setScanLineIndex] = useState(0);
  const [prepareMessageIndex, setPrepareMessageIndex] = useState(0);
  const baseInitializedRef = useRef(Boolean(baseMarkdown));
  const completedOnceRef = useRef(false);
  const editKeyRef = useRef(0);
  const previousDrafts = useRef<string[]>([]);
  const lineElementRef = useRef<HTMLElement | null>(null);
  const questionCardRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const markdownRef = useRef(markdown);
  const logicalMarkdownRef = useRef(baseMarkdown || '');
  const localQueueRef = useRef<LocalVisualTask[]>([]);
  const workerRunningRef = useRef(false);
  const runTokenRef = useRef(0);
  const unmountedRef = useRef(false);
  const settledCallbackRef = useRef(onFinalAnimationSettled);
  useEffect(() => {
    settledCallbackRef.current = onFinalAnimationSettled;
  }, [onFinalAnimationSettled]);

  const commitDisplay = useCallback((next: string) => {
    markdownRef.current = next;
    if (!unmountedRef.current) setMarkdown(next);
  }, []);

  const cancelAllPlayback = useCallback(() => {
    runTokenRef.current += 1;
    localQueueRef.current = [];
    workerRunningRef.current = false;
    if (!unmountedRef.current) setLiveEdit(null);
  }, []);

  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
      runTokenRef.current += 1;
      localQueueRef.current = [];
      workerRunningRef.current = false;
    };
  }, []);

  useEffect(() => {
    if ((stage === 'asking' || stage === 'completed') && !baseInitializedRef.current && baseMarkdown) {
      baseInitializedRef.current = true;
      logicalMarkdownRef.current = baseMarkdown;
      commitDisplay(baseMarkdown);
    }
  }, [stage, baseMarkdown, commitDisplay]);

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
    const timer = window.setInterval(
      () => setPrepareMessageIndex((index) => (index + 1) % PREPARE_MESSAGES.length),
      850,
    );
    return () => window.clearInterval(timer);
  }, [stage]);

  const activeQuestion = stage === 'asking' ? questions[currentIndex] : undefined;
  const lines = useMemo(() => markdown.split('\n'), [markdown]);
  const highlightIndex = useMemo(
    () => (activeQuestion && !liveEdit ? findTargetLineIndex(lines, activeQuestion) : -1),
    [activeQuestion, lines, liveEdit],
  );

  const candidateScanLines = useMemo(
    () => lines.map((line, index) => (/^\s*[-*]\s+/.test(line) ? index : -1)).filter((index) => index >= 0),
    [lines],
  );
  const activeScanIndex =
    stage === 'generating' && candidateScanLines.length > 0
      ? candidateScanLines[scanLineIndex % candidateScanLines.length]
      : -1;

  useEffect(() => {
    if (stage !== 'generating' || prefersReducedMotionNow()) return undefined;
    const timer = window.setInterval(() => setScanLineIndex((index) => index + 1), 1150);
    return () => window.clearInterval(timer);
  }, [stage]);

  useEffect(() => {
    if (highlightIndex < 0 || liveEdit) return;
    const node = lineElementRef.current;
    node?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
  }, [highlightIndex, liveEdit]);

  useEffect(() => {
    if (stage !== 'asking') return;
    questionCardRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
    if (window.innerWidth >= 1024) {
      textareaRef.current?.focus({ preventScroll: true });
    }
  }, [currentIndex, stage]);

  const ensureLocalWorker = useCallback(() => {
    if (workerRunningRef.current) return;
    workerRunningRef.current = true;
    void (async () => {
      const token = runTokenRef.current;
      const io = {
        isCancelled: () => token !== runTokenRef.current || unmountedRef.current,
        onState: (state: LiveEditState | null) => {
          if (!unmountedRef.current) setLiveEdit(state);
        },
      };
      try {
        while (localQueueRef.current.length > 0 && token === runTokenRef.current) {
          const task = localQueueRef.current.shift()!;
          const workLines = markdownRef.current ? markdownRef.current.split('\n') : [];
          const seq = (editKeyRef.current += 1);
          const pace = LOCAL_PACE;

          if (task.oldLine === '') {
            const at = Math.max(0, Math.min(task.hintIndex, workLines.length));
            workLines.splice(at, 0, task.newLine);
            commitDisplay(workLines.join('\n'));
            const ok = await playModify(
              { lineIndex: at, oldLine: '', newLine: task.newLine, templateLine: task.newLine, pace, seq },
              io,
            );
            if (!ok) break;
            if (!io.isCancelled()) setLiveEdit(null);
            continue;
          }

          let lineIndex = workLines.indexOf(task.oldLine);
          if (lineIndex < 0) lineIndex = workLines.findIndex((line) => stripInline(line) === stripInline(task.oldLine));
          if (lineIndex < 0)
            lineIndex = workLines.length ? Math.max(0, Math.min(task.hintIndex, workLines.length - 1)) : -1;
          if (lineIndex < 0) continue;

          workLines[lineIndex] = task.newLine;
          commitDisplay(workLines.join('\n'));
          const ok = await playModify(
            { lineIndex, oldLine: task.oldLine, newLine: task.newLine, templateLine: task.newLine, pace, seq },
            io,
          );
          if (!ok) break;
          if (!io.isCancelled()) setLiveEdit(null);
        }
      } finally {
        if (token === runTokenRef.current) workerRunningRef.current = false;
      }
    })();
  }, [commitDisplay]);

  useEffect(() => {
    if (stage !== 'completed' || !finalResult || completedOnceRef.current) return;
    completedOnceRef.current = true;
    cancelAllPlayback();

    const finalMarkdown =
      finalResult.optimizedResume?.markdown ||
      finalResult.reviewPreviewResume?.markdown ||
      finalResult.targetedResume?.markdown ||
      '';
    const startMarkdown = logicalMarkdownRef.current || markdownRef.current || baseMarkdown || '';

    if (!finalMarkdown || prefersReducedMotionNow()) {
      commitDisplay(finalMarkdown || startMarkdown);
      logicalMarkdownRef.current = finalMarkdown || startMarkdown;
      setLiveEdit(null);
      setFinalSettled(true);
      settledCallbackRef.current?.();
      return;
    }

    const token = runTokenRef.current;
    const io = {
      isCancelled: () => token !== runTokenRef.current || unmountedRef.current,
      onState: (state: LiveEditState | null) => {
        if (!unmountedRef.current) setLiveEdit(state);
      },
    };

    void (async () => {
      const workLines = startMarkdown.trim() ? startMarkdown.split('\n') : [];
      const planItems = buildChangePlan(workLines, finalMarkdown.split('\n'));
      const totalSteps = countChangeSteps(planItems);
      const pace = totalSteps > 10 || !startMarkdown.trim() ? FAST_FINAL_PACE : FINAL_PACE;
      let cursor = 0;
      let seq = 0;

      for (const item of planItems) {
        if (io.isCancelled()) return;
        if (item.type === 'same') {
          cursor = advancePastSame(workLines, cursor, item.count);
          continue;
        }

        const pairs = Math.min(item.dels.length, item.adds.length);
        for (let k = 0; k < pairs; k += 1) {
          if (cursor >= workLines.length) workLines.push('');
          const oldRaw = workLines[cursor];
          workLines[cursor] = item.adds[k];
          commitDisplay(workLines.join('\n'));
          seq += 1;
          const ok = await playModify(
            { lineIndex: cursor, oldLine: oldRaw, newLine: item.adds[k], templateLine: item.adds[k], pace, seq },
            io,
          );
          if (!ok) return;
          setLiveEdit(null);
          cursor = skipBlankLines(workLines, cursor + 1);
        }

        for (let k = pairs; k < item.dels.length; k += 1) {
          if (cursor >= workLines.length) break;
          const oldRaw = workLines[cursor];
          seq += 1;
          const ok = await playModify(
            { lineIndex: cursor, oldLine: oldRaw, newLine: '', templateLine: oldRaw, pace, seq },
            io,
          );
          if (!ok) return;
          workLines.splice(cursor, 1);
          commitDisplay(workLines.join('\n'));
          setLiveEdit(null);
          cursor = skipBlankLines(workLines, cursor);
        }

        for (let k = pairs; k < item.adds.length; k += 1) {
          workLines.splice(cursor, 0, item.adds[k]);
          commitDisplay(workLines.join('\n'));
          seq += 1;
          const ok = await playModify(
            { lineIndex: cursor, oldLine: '', newLine: item.adds[k], templateLine: item.adds[k], pace, seq },
            io,
          );
          if (!ok) return;
          setLiveEdit(null);
          cursor += 1;
        }
        cursor = skipBlankLines(workLines, cursor);
      }

      if (io.isCancelled()) return;
      commitDisplay(finalMarkdown);
      logicalMarkdownRef.current = finalMarkdown;
      setLiveEdit(null);
      setFinalSettled(true);
      settledCallbackRef.current?.();
    })();
  }, [stage, finalResult, baseMarkdown, commitDisplay, cancelAllPlayback]);

  const totalQuestions = Math.max(questions.length, 1);
  const answeredCount = summaries.length;
  const questionProgress =
    stage === 'completed'
      ? 100
      : stage === 'generating'
        ? 92
        : stage === 'asking'
          ? Math.round((answeredCount / totalQuestions) * 100)
          : 6;
  const field = activeQuestion?.fields[0] || '';

  function skipActiveLine() {
    cancelAllPlayback();
    const finalMarkdown =
      finalResult?.optimizedResume?.markdown ||
      finalResult?.reviewPreviewResume?.markdown ||
      finalResult?.targetedResume?.markdown ||
      logicalMarkdownRef.current;
    if (stage === 'completed' && finalMarkdown) {
      commitDisplay(finalMarkdown);
      logicalMarkdownRef.current = finalMarkdown;
      setFinalSettled(true);
      settledCallbackRef.current?.();
    } else {
      commitDisplay(logicalMarkdownRef.current);
    }
  }

  function commitAnswer(skip: boolean) {
    if (!activeQuestion || stage !== 'asking') return;

    const isCreative = !skip && answer.choice === 'creative';
    if (!skip && (!ready || (field && !value && !isCreative))) return;
    if (skip) update({ choice: 'skip', text: '' });

    const currentLogical = logicalMarkdownRef.current || markdownRef.current;
    const questionId = activeQuestion.id || `question-${currentIndex}`;
    const effectiveAnswer = isCreative
      ? value
        ? `让 AI 结合原文补写：${value}`
        : '让 AI 结合原文帮我补写'
      : skip
        ? ''
        : value || '按优化计划直接开始';
    const summary: StudioAnswerSummary = {
      questionId,
      question: activeQuestion.question || activeQuestion.message,
      answer: effectiveAnswer,
      skipped: skip,
    };
    setSummaries([...summaries, summary]);

    if (!skip && value && answer.choice !== 'source' && !isCreative) {
      const result =
        field === 'fact'
          ? previewFactEdit(currentLogical, activeQuestion.anchorText, value)
          : buildLocalPreviewEdit(currentLogical, activeQuestion, value);
      if (result && result.edit.oldLine !== result.edit.newLine) {
        previousDrafts.current[currentIndex] = currentLogical;
        logicalMarkdownRef.current = result.markdown;
        if (prefersReducedMotionNow()) {
          commitDisplay(result.markdown);
        } else {
          localQueueRef.current.push({
            key: (editKeyRef.current += 1),
            oldLine: result.edit.oldLine,
            newLine: result.edit.newLine,
            hintIndex: result.edit.lineIndex,
          });
          ensureLocalWorker();
        }
      } else if (result) {
        previousDrafts.current[currentIndex] = currentLogical;
        logicalMarkdownRef.current = result.markdown;
        commitDisplay(result.markdown);
      }
    }

    if (currentIndex + 1 < questions.length) {
      setCurrentIndex((index) => index + 1);
      return;
    }

    onComplete(confirmed(skip));
  }

  function previousQuestion() {
    if (!currentIndex) return;
    cancelAllPlayback();
    const restored = previousDrafts.current[currentIndex - 1] ?? baseMarkdown;
    logicalMarkdownRef.current = restored;
    commitDisplay(restored);
    setSummaries((current) => current.slice(0, -1));
    setCurrentIndex(currentIndex - 1);
  }

  const generationSteps = [
    { label: '整合你确认的经历与证据', threshold: 0 },
    { label: '按岗位重点改写项目表达', threshold: 1 },
    { label: '核对数字、技术与事实依据', threshold: 2 },
    { label: '完成排版与 ATS 可读性检查', threshold: 3 },
  ];
  const activeGenerationStep =
    stage === 'completed'
      ? 4
      : progressLabel?.includes('事实') || progressLabel?.includes('校验')
        ? 2
        : progressLabel?.includes('ATS')
          ? 3
          : 1;

  const paperStatusText = (() => {
    if (liveEdit) {
      if (liveEdit.phase === 'mark' || liveEdit.phase === 'delete') return '正在删除旧表述…';
      return '正在写入新表述…';
    }
    if (stage === 'completed') {
      return finalSettled ? '优化终稿 · 请核对经历和数据' : '正在对照终稿准备改写…';
    }
    if (stage === 'generating') return progressLabel || '正在对照岗位逐段精修';
    return summaries.length ? `实时草稿 · 已并入 ${summaries.filter((s) => !s.skipped).length} 处补充` : '原始简历预览';
  })();

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label="简历共创工作区"
      className="studio-shell fixed inset-0 z-[120] flex flex-col overflow-hidden text-slate-900 dark:text-slate-100"
    >
      <header className="relative z-10 flex shrink-0 items-center justify-between gap-4 border-b border-[var(--paper-border)] bg-[var(--paper-bg)] px-5 py-3.5 md:px-8">
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex size-10 shrink-0 items-center justify-center rounded-[4px] bg-brand-500 text-[var(--brand-contrast)] shadow-sm">
            <Sparkles className="size-5" />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="desk-serif truncate text-base font-bold">简历共创</h1>
              <span className="hidden rounded-[2px] bg-brand-50 px-2 py-0.5 text-xs font-medium text-brand-700 dark:bg-brand-500/15 dark:text-brand-300 sm:inline-flex">
                {targetRole}
                {targetCompany ? ` · ${targetCompany}` : ''}
              </span>
            </div>
            <p className="truncate text-xs text-slate-500 dark:text-slate-400">
              {stage === 'preparing' && '先理解，再提问'}
              {stage === 'asking' && '只问你确认过的事实，其余交给我'}
              {stage === 'generating' && '正在把你的回答变成有依据的表达'}
              {stage === 'completed' && (finalSettled ? '终版已完成全部改写与检查' : '正在逐行删除旧表述并写入优化稿')}
              {stage === 'error' && '这次生成没有完成'}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          {stage === 'completed' && (
            <Button variant="accent" onClick={onExit}>
              查看最终简历
              <ArrowRight className="size-4" />
            </Button>
          )}
          <Button variant="ghost" onClick={onExit}>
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
            <p className="desk-mono text-xs font-semibold tracking-[0.22em] text-brand-700 uppercase">Resume Desk</p>
            <h2 key={prepareMessageIndex} className="desk-serif ja-detail-in mt-3 text-2xl font-semibold md:text-3xl">
              {PREPARE_MESSAGES[prepareMessageIndex]}
            </h2>
            <p className="mt-3 text-sm text-slate-500">先补齐能证明的事实，再动笔改写，让每一句话都经得起面试追问。</p>
            <div className="mx-auto mt-8 h-1.5 max-w-sm overflow-hidden rounded-full bg-slate-200/80">
              <div className="agent-progress-bar h-full w-1/2 rounded-full bg-brand-500" />
            </div>
          </div>
        </div>
      )}

      {(stage === 'asking' || stage === 'generating' || stage === 'completed' || stage === 'error') && (
        <div className="relative z-10 flex min-h-0 flex-1 flex-col lg:flex-row">
          <section className="flex max-h-[52vh] min-h-0 w-full shrink-0 flex-col border-b border-[var(--paper-border)] bg-[var(--paper-subtle)] lg:max-h-none lg:w-[43%] lg:border-r lg:border-b-0 xl:w-[42%]">
            <div className="border-b border-[var(--paper-border)] px-5 pt-4 pb-3.5 md:px-8">
              <div className="flex items-center justify-between text-xs font-medium">
                <span className="text-slate-700 dark:text-slate-200">
                  {stage === 'asking' && `问题 ${Math.min(currentIndex + 1, totalQuestions)} / ${totalQuestions}`}
                  {stage === 'generating' && '正在生成终版简历'}
                  {stage === 'completed' && (finalSettled ? '全部任务已完成' : '正在原位改写简历')}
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
                  <details className="group mb-5 rounded-[4px] border border-[var(--paper-border)] bg-[var(--paper-bg)] px-4 py-3 open:bg-[var(--paper-bg)]">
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
                    <div className="ml-8 rounded-[4px] bg-slate-900 px-4 py-2.5 text-xs leading-6 text-white dark:bg-slate-800">
                      {item.skipped ? '暂时跳过，不补充这一项' : item.answer}
                    </div>
                  </div>
                ))}

                <div
                  key={activeQuestion.id || currentIndex}
                  ref={questionCardRef}
                  className="ja-bubble-assistant scroll-mt-4"
                >
                  <div className="mb-3 flex flex-wrap items-center gap-2">
                    <span className="rounded-[2px] bg-brand-50 px-2 py-1 text-xs font-semibold text-brand-700 dark:bg-brand-500/15 dark:text-brand-300">
                      {FIELD_LABELS[field] || '优化确认'}
                    </span>
                    {activeQuestion.projectName && (
                      <span className="max-w-full truncate text-xs text-slate-500">
                        关联：{activeQuestion.projectName}
                      </span>
                    )}
                  </div>
                  <h2 className="desk-serif text-xl leading-8 font-semibold text-slate-950 md:text-[22px] md:leading-9 dark:text-white">
                    {activeQuestion.question || activeQuestion.message}
                  </h2>
                  {field ? (
                    <div className="mt-5">
                      <div className="mb-2 flex items-center justify-between">
                        <span className="text-xs font-medium text-slate-700 dark:text-slate-200">你的回答</span>
                        <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                          <Keyboard className="size-3" /> Ctrl + Enter 提交
                        </span>
                      </div>
                      <ResumeAnswerField
                        item={activeQuestion}
                        answer={answer}
                        update={update}
                        inputRef={textareaRef}
                        label="你的回答"
                        separateSkip
                        onConfirm={() => commitAnswer(false)}
                      />
                    </div>
                  ) : (
                    <div className="mt-5 rounded-[4px] border border-emerald-200/80 bg-emerald-50/70 px-4 py-3 text-xs leading-6 text-emerald-900 dark:border-emerald-500/20 dark:bg-emerald-500/10 dark:text-emerald-200">
                      已确认的原文会保留，所有改写还会经过一次事实校验。
                    </div>
                  )}

                  <div className="mt-4 flex flex-wrap items-center gap-2.5 pb-4">
                    {currentIndex > 0 && (
                      <Button size="lg" variant="outline" onClick={previousQuestion}>
                        上一题
                      </Button>
                    )}
                    {field ? (
                      <Button
                        size="lg"
                        variant="accent"
                        disabled={!ready || (Boolean(field) && !value && answer.choice !== 'creative')}
                        onClick={() => commitAnswer(false)}
                      >
                        {currentIndex + 1 === questions.length ? '完成补充，开始优化' : '确认，下一题'}
                        <ArrowRight className="size-4" />
                      </Button>
                    ) : (
                      <Button size="lg" variant="accent" onClick={() => commitAnswer(false)}>
                        按计划开始优化
                        <ArrowRight className="size-4" />
                      </Button>
                    )}
                    {field && (
                      <Button
                        size="lg"
                        variant="ghost"
                        className="text-slate-500 hover:text-slate-900"
                        onClick={() => commitAnswer(true)}
                      >
                        {currentIndex + 1 === questions.length
                          ? '跳过这题并完成'
                          : field === 'fact'
                            ? '暂不确认，跳过'
                            : '没有数据，跳过'}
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
                      'flex size-12 items-center justify-center rounded-[4px] shadow-sm',
                      stage === 'completed' ? 'bg-emerald-500 text-white' : 'bg-brand-100 text-brand-700',
                    )}
                  >
                    {stage === 'completed' ? (
                      <Check className="size-6" />
                    ) : (
                      <PenLine className="size-5 animate-pulse" />
                    )}
                  </div>
                  <div>
                    <h2 className="desk-serif text-lg font-semibold">
                      {stage === 'completed'
                        ? finalSettled
                          ? '这份简历已经准备好了'
                          : '正在逐行写入终稿'
                        : progressLabel || '正在精修你的简历'}
                    </h2>
                    <p className="mt-0.5 text-xs text-slate-500">
                      已采纳 {summaries.filter((s) => !s.skipped).length} 条补充，跳过{' '}
                      {summaries.filter((s) => s.skipped).length} 条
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
                          'flex items-center gap-3 rounded-[4px] border px-3.5 py-3 text-sm transition-all duration-300',
                          done &&
                            'border-emerald-200/70 bg-emerald-50/55 text-emerald-950 dark:border-emerald-500/20 dark:bg-emerald-500/10 dark:text-emerald-100',
                          active &&
                            'border-brand-200 bg-white text-slate-900 shadow-sm dark:border-brand-500/30 dark:bg-slate-900 dark:text-white',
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
                          <div
                            key={item.questionId}
                            className="rounded-[4px] bg-white/80 px-3.5 py-2.5 text-xs leading-5 text-slate-600 ring-1 ring-slate-200/60 dark:bg-slate-900/70 dark:text-slate-300 dark:ring-slate-800"
                          >
                            <span className="text-slate-400">
                              {FIELD_LABELS[
                                questions.find((q, i) => (q.id || `question-${i}`) === item.questionId)?.fields[0] || ''
                              ] || '补充'}{' '}
                              ·{' '}
                            </span>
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
                <div className="w-full rounded-[6px] border border-rose-200 bg-white p-6 shadow-sm dark:border-rose-500/25 dark:bg-slate-900">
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

          <section className="studio-desk flex min-h-0 flex-1 flex-col">
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 px-5 py-3.5 md:px-7">
              <div className="flex items-center gap-2.5">
                <span
                  className={cn(
                    'size-2 rounded-full',
                    stage === 'completed' && finalSettled ? 'bg-emerald-500' : 'animate-pulse bg-brand-500',
                  )}
                />
                <span className="text-xs font-medium text-slate-700 dark:text-slate-200">{paperStatusText}</span>
              </div>
              <div className="flex items-center gap-3 text-[11px] text-slate-500">
                <span className="inline-flex items-center gap-1.5">
                  <span className="live-added inline-block h-2.5 w-4 rounded-[2px]" /> 写入
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="inline-block h-px w-4 bg-[#b54432]" /> 删除
                </span>
                {(liveEdit || (stage === 'completed' && !finalSettled)) && (
                  <button
                    type="button"
                    onClick={skipActiveLine}
                    className="cursor-pointer rounded-[3px] border border-[var(--paper-border-strong)] bg-[var(--paper-bg)] px-2 py-0.5 text-[11px] text-slate-600 hover:bg-[var(--paper-subtle)]"
                  >
                    跳过动画
                  </button>
                )}
              </div>
            </div>

            <div className="studio-paper-scroll min-h-0 flex-1 overflow-y-auto px-4 pb-12 md:px-8 lg:px-10">
              <article className="studio-paper mx-auto w-full max-w-[780px] rounded-sm bg-white px-6 py-8 shadow-[0_20px_55px_-28px_rgba(15,23,42,0.28),0_2px_8px_rgba(15,23,42,0.04)] ring-1 ring-slate-900/5 md:px-11 md:py-11 dark:bg-slate-900 dark:ring-slate-800">
                {lines.map((line, index) => {
                  if (liveEdit && index === liveEdit.lineIndex) {
                    return <LiveLine key={`live-${liveEdit.seq}`} state={liveEdit} />;
                  }
                  return (
                    <PreviewLine
                      key={`${index}-${line}`}
                      line={line}
                      highlighted={stage === 'asking' ? index === highlightIndex : index === activeScanIndex}
                      lineRef={
                        stage === 'asking' && index === highlightIndex
                          ? (element) => {
                              lineElementRef.current = element;
                            }
                          : undefined
                      }
                    />
                  );
                })}

                {stage === 'generating' && (
                  <div className="mt-6 flex items-center gap-2 rounded-[4px] bg-slate-50 px-3 py-2.5 text-xs text-slate-500 dark:bg-slate-800/60 dark:text-slate-300">
                    <Loader2 className="size-3.5 animate-spin text-brand-500" />
                    正在对照原文证据逐段精修，生成完成后会在上方原位播放改写过程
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
