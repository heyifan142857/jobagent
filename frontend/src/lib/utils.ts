import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

import type { ResumeSnapshot, TraceStep } from './types';

export function extractResumeSnapshot(trace: TraceStep[]): ResumeSnapshot | null {
  // Iterate trace in reverse — return the most recent snapshot found
  for (let i = trace.length - 1; i >= 0; i--) {
    const meta = trace[i].metadata;
    if (meta?.resumeSnapshot) {
      return meta.resumeSnapshot as ResumeSnapshot;
    }
  }
  return null;
}

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatDuration(durationMs?: number | null) {
  if (!durationMs || Number.isNaN(durationMs) || durationMs <= 0) {
    return '0s';
  }

  const totalSeconds = Math.max(1, Math.ceil(durationMs / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;

  if (!minutes) {
    return `${seconds}s`;
  }

  return `${minutes}m ${seconds}s`;
}

export function uniqueValues(values: string[]) {
  return Array.from(new Set(values.map((value) => value.trim()).filter(Boolean)));
}

export function upsertTraceStep(currentTrace: TraceStep[], incomingStep: TraceStep) {
  const duplicateIndex = currentTrace.findIndex(
    (item) =>
      item.step === incomingStep.step &&
      item.status === incomingStep.status &&
      item.summary === incomingStep.summary &&
      JSON.stringify(item.toolCalls ?? []) === JSON.stringify(incomingStep.toolCalls ?? []) &&
      JSON.stringify(item.metadata ?? {}) === JSON.stringify(incomingStep.metadata ?? {}),
  );

  if (duplicateIndex !== -1) {
    return currentTrace;
  }

  // 对于 running 状态的步骤，尝试替换已有的同名 running/pending 步骤
  // 对于 completed 状态的步骤，尝试替换已有的同名 running 步骤
  // 如果没有可替换的，则追加（支持循环中多次出现同名步骤，如 agent.think）
  const sameStepIndex = currentTrace.findIndex(
    (item) => item.step === incomingStep.step && (item.status === 'running' || item.status === 'pending'),
  );

  if (sameStepIndex !== -1) {
    const nextTrace = [...currentTrace];
    nextTrace[sameStepIndex] = incomingStep;
    return nextTrace;
  }

  return [...currentTrace, incomingStep];
}

export function finalizeTrace(currentTrace: TraceStep[], finalTrace: TraceStep[]) {
  if (finalTrace.length) {
    return finalTrace;
  }

  return currentTrace.map((step) => {
    if (step.status !== 'running' && step.status !== 'pending') {
      return step;
    }
    return {
      ...step,
      status: 'completed' as const,
      summary: step.summary.replace(/^正在/, '已'),
    };
  });
}

export function toDisplayString(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return JSON.stringify(value) ?? '';
}
