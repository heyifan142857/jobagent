import { useState } from 'react';
import type { ResumeClarification, ResumeUserInputRequest } from '@/lib/types';

const fields: Record<string, string> = {
  projectName: '项目叫什么名字？',
  responsibilities: '你具体承担了什么工作？',
  techStack: '实际使用了哪些技术？',
  results: '有哪些可以确认的成果？',
};

export type Choice = 'write' | 'source' | 'guide' | 'skip' | 'creative';
export type Answer = { choice?: Choice; text: string; label?: string };

export function useResumeAnswers(questions: ResumeUserInputRequest[], index: number) {
  // Older messages group all missing project fields into a single request.
  const items = questions.flatMap((q) =>
    q.fields.length > 1
      ? q.fields.map((field) => ({ ...q, fields: [field], question: fields[field] || q.message }))
      : [q],
  );
  const [answers, setAnswers] = useState<Record<number, Answer>>({});
  const item = items[index];
  const answer = answers[index] ?? { text: '' };
  const update = (change: Partial<Answer>) => setAnswers((prev) => ({ ...prev, [index]: { ...answer, ...change } }));
  function valueOf(a?: Answer) {
    if (!a || a.choice === 'skip') return '';
    return (a.choice === 'source' ? (a.label ?? '') : a.text).trim();
  }
  function confirmed(skipCurrent = false): ResumeClarification[] {
    return items.slice(0, index + (skipCurrent ? 0 : 1)).flatMap((q, i) => {
      const entry = answers[i];
      const value = valueOf(entry);
      if (entry?.choice === 'creative') {
        return [
          {
            questionId: q.id || 'question-' + i,
            field: q.fields[0],
            answer: value || '结合原文合理创作补充具体细节与量化指标',
            projectKey: q.projectKey || (q.type === 'missing_project' ? 'new:main-project' : undefined),
            projectIndex: q.projectIndex,
            projectName: q.projectName,
            originalText: q.anchorText,
            creative: true,
          },
        ];
      }
      if (!value) return [];
      return [
        {
          questionId: q.id || 'question-' + i,
          field: q.fields[0],
          answer: value,
          projectKey: q.projectKey || (q.type === 'missing_project' ? 'new:main-project' : undefined),
          projectIndex: q.projectIndex,
          projectName: q.projectName,
          originalText: q.anchorText,
        },
      ];
    });
  }
  const value = valueOf(answer);
  const ready = answer.choice === 'creative' || !!value || answer.choice === 'skip' || !item?.fields.length;
  return { items, item, answer, value, ready, update, confirmed };
}
