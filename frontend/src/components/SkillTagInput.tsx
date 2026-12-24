import { useDeferredValue, useMemo, useState } from 'react';
import { Plus, X } from 'lucide-react';

import { cn, uniqueValues } from '../lib/utils';
import { Button } from './ui/button';
import { Label } from './ui/label';

type SkillTagInputProps = {
  label: string;
  value: string[];
  suggestions: string[];
  placeholder?: string;
  hint?: string;
  onChange: (nextValue: string[]) => void;
};

export function SkillTagInput({
  label,
  value,
  suggestions,
  placeholder = '输入后按回车，或从下面选择',
  hint,
  onChange,
}: SkillTagInputProps) {
  const [query, setQuery] = useState('');
  const deferredQuery = useDeferredValue(query);

  const filteredSuggestions = useMemo(() => {
    const selected = new Set(value.map((item) => item.toLowerCase()));
    return suggestions
      .filter((item) => !selected.has(item.toLowerCase()))
      .filter((item) => !deferredQuery.trim() || item.toLowerCase().includes(deferredQuery.trim().toLowerCase()))
      .slice(0, 8);
  }, [deferredQuery, suggestions, value]);

  function addSkill(skill: string) {
    const trimmed = skill.trim();
    if (!trimmed) {
      return;
    }
    onChange(uniqueValues([...value, trimmed]));
    setQuery('');
  }

  function removeSkill(skill: string) {
    onChange(value.filter((item) => item !== skill));
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <Label>{label}</Label>
        {hint ? <span className="text-xs text-slate-400">{hint}</span> : null}
      </div>

      <div className="rounded-[28px] border border-slate-200 bg-white/85 p-3 shadow-sm shadow-slate-100">
        <div className="flex flex-wrap gap-2">
          {value.length ? (
            value.map((skill) => (
              <button
                key={skill}
                type="button"
                onClick={() => removeSkill(skill)}
                className="inline-flex items-center gap-1 rounded-full bg-slate-950 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-slate-800"
              >
                {skill}
                <X className="size-3.5" />
              </button>
            ))
          ) : (
            <span className="rounded-full bg-slate-100 px-3 py-1.5 text-xs text-slate-400">还没有选择技能标签</span>
          )}
        </div>

        <div className="mt-3 flex flex-col gap-3 md:flex-row">
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault();
                addSkill(query);
              }
            }}
            placeholder={placeholder}
            className="h-11 flex-1 rounded-2xl border border-slate-200 bg-slate-50 px-4 text-sm text-slate-900 outline-none transition focus:border-slate-400 focus:ring-4 focus:ring-slate-200/60"
          />
          <Button type="button" variant="secondary" onClick={() => addSkill(query)}>
            <Plus className="size-4" />
            添加技能
          </Button>
        </div>

        {filteredSuggestions.length ? (
          <div className="mt-4 flex flex-wrap gap-2">
            {filteredSuggestions.map((skill) => (
              <button
                key={skill}
                type="button"
                onClick={() => addSkill(skill)}
                className={cn(
                  'rounded-full border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-600 transition',
                  'hover:border-slate-400 hover:bg-slate-50 hover:text-slate-900',
                )}
              >
                {skill}
              </button>
            ))}
          </div>
        ) : null}
      </div>
    </div>
  );
}
