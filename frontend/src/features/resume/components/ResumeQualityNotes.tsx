import type { ResumeResponse } from '@/lib/types';

export function ResumeQualityNotes({ result }: { result: ResumeResponse }) {
  const issues = result.factChecks?.filter((item) => !item.passed) ?? [];
  const warnings = result.warnings ?? [];
  if (!issues.length && !warnings.length) return null;
  return (
    <details className="my-2 rounded-xl bg-amber-50 px-4 py-3 text-xs leading-5 text-amber-950 dark:bg-amber-950/40 dark:text-amber-100">
      <summary className="cursor-pointer font-medium">
        {issues.length > 0 ? `改写中发现 ${issues.length} 处事实疑点` : '简历检查提示'}
        {warnings.length > 0 && ' · 请核对检查范围'}
      </summary>
      <ul className="mt-2 space-y-2 break-words">
        {issues.map((item, index) => (
          <li key={index}>
            <p>待核对的改写「{item.optimizedSentence}」</p>
            <p>{item.message}</p>
            {item.originalText && <p>对应原文「{item.originalText}」</p>}
          </li>
        ))}
        {warnings.map((warning, index) => <li key={index}>{warning}</li>)}
      </ul>
    </details>
  );
}
