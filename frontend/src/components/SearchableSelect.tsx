import { useDeferredValue, useId, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, Search, X } from 'lucide-react';

import { cn } from '../lib/utils';

export type SearchableSelectOption = {
  value: string;
  label: string;
  keywords?: string[];
};

type SearchableSelectProps = {
  id: string;
  value: string;
  options: Array<string | SearchableSelectOption>;
  placeholder: string;
  emptyMessage?: string;
  onChange: (value: string) => void;
  onOpen?: () => void;
  onInputChange?: (value: string) => void;
  allowCustomValue?: boolean;
  disabled?: boolean;
  clearable?: boolean;
  size?: 'md' | 'sm';
  className?: string;
};

function normalizeOption(option: string | SearchableSelectOption): SearchableSelectOption {
  return typeof option === 'string' ? { value: option, label: option } : option;
}

function normalizeSearch(value: string) {
  return value.trim().toLowerCase();
}

function compactSearch(value: string) {
  return normalizeSearch(value).replace(/\s+/g, '');
}

function matchesQuery(option: SearchableSelectOption, query: string) {
  const normalizedQuery = normalizeSearch(query);
  if (!normalizedQuery) {
    return true;
  }

  const compactQuery = compactSearch(query);
  return [option.label, option.value, ...(option.keywords ?? [])].some((part) => {
    const normalizedPart = normalizeSearch(part);
    return normalizedPart.includes(normalizedQuery) || compactSearch(part).includes(compactQuery);
  });
}

export function SearchableSelect({
  id,
  value,
  options,
  placeholder,
  emptyMessage = '没有匹配项',
  onChange,
  onOpen,
  onInputChange,
  allowCustomValue = false,
  disabled = false,
  clearable = true,
  size = 'md',
  className,
}: SearchableSelectProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const openRef = useRef(false);
  const reactId = useId().replace(/:/g, '');
  const listboxId = `${id}-${reactId}-listbox`;
  const [open, setOpen] = useState(false);
  const [draftValue, setDraftValue] = useState<string | null>(null);
  const deferredQuery = useDeferredValue(draftValue ?? '');
  const [activeIndex, setActiveIndex] = useState(0);

  const normalizedOptions = useMemo(() => options.map(normalizeOption), [options]);
  const selectedOption = normalizedOptions.find((option) => option.value === value);
  const selectedLabel = selectedOption?.label ?? value;
  const displayValue = draftValue ?? selectedLabel;

  const filteredOptions = useMemo(
    () => normalizedOptions.filter((option) => matchesQuery(option, deferredQuery)).slice(0, 40),
    [deferredQuery, normalizedOptions],
  );
  const safeActiveIndex = filteredOptions.length ? Math.min(Math.max(activeIndex, 0), filteredOptions.length - 1) : -1;

  function openDropdown() {
    if (disabled) {
      return;
    }
    if (!openRef.current) {
      openRef.current = true;
      onOpen?.();
    }
    setOpen(true);
  }

  function closeDropdown() {
    openRef.current = false;
    setOpen(false);
    setDraftValue(null);
  }

  function selectOption(option: SearchableSelectOption) {
    onChange(option.value);
    openRef.current = false;
    setDraftValue(null);
    setOpen(false);
  }

  function commitDraftValue() {
    const nextValue = (draftValue ?? '').trim();
    if (!allowCustomValue || !nextValue) {
      closeDropdown();
      return;
    }
    onChange(nextValue);
    openRef.current = false;
    setDraftValue(null);
    setOpen(false);
  }

  function clearSelection() {
    onChange('');
    openRef.current = false;
    setDraftValue(null);
    setOpen(false);
    inputRef.current?.focus();
  }

  return (
    <div
      className={cn('w-full', className)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          commitDraftValue();
        }
      }}
    >
      <div className="relative">
        <Search
          className={cn(
            'pointer-events-none absolute top-1/2 -translate-y-1/2 text-slate-400',
            size === 'sm' ? 'left-3 size-3.5' : 'left-4 size-4',
          )}
        />
        <input
          ref={inputRef}
          id={id}
          type="text"
          role="combobox"
          aria-autocomplete="list"
          aria-controls={listboxId}
          aria-expanded={open}
          aria-activedescendant={open && safeActiveIndex >= 0 ? `${listboxId}-option-${safeActiveIndex}` : undefined}
          value={displayValue}
          disabled={disabled}
          placeholder={placeholder}
          onFocus={openDropdown}
          onClick={openDropdown}
          onChange={(event) => {
            setDraftValue(event.target.value);
            onInputChange?.(event.target.value);
            setActiveIndex(0);
            openDropdown();
          }}
          onKeyDown={(event) => {
            if (event.key === 'ArrowDown') {
              event.preventDefault();
              const wasOpen = open;
              openDropdown();
              setActiveIndex((current) => (filteredOptions.length ? (wasOpen ? current + 1 : 0) % filteredOptions.length : -1));
            }
            if (event.key === 'ArrowUp') {
              event.preventDefault();
              const wasOpen = open;
              openDropdown();
              setActiveIndex((current) =>
                filteredOptions.length ? (wasOpen ? current - 1 + filteredOptions.length : filteredOptions.length - 1) % filteredOptions.length : -1,
              );
            }
            if (event.key === 'Enter' && open && safeActiveIndex >= 0 && filteredOptions[safeActiveIndex]) {
              event.preventDefault();
              selectOption(filteredOptions[safeActiveIndex]);
            }
            if (event.key === 'Enter' && (!open || safeActiveIndex < 0 || !filteredOptions[safeActiveIndex])) {
              event.preventDefault();
              commitDraftValue();
            }
            if (event.key === 'Escape') {
              event.preventDefault();
              closeDropdown();
            }
          }}
          className={cn(
            'w-full border border-slate-200 bg-white/90 text-slate-950 shadow-sm shadow-slate-100 outline-none transition placeholder:text-slate-400 focus:border-slate-400 focus:ring-4 focus:ring-slate-200/60 disabled:cursor-not-allowed disabled:opacity-50',
            size === 'sm'
              ? 'h-9 rounded-xl py-2 pl-9 pr-9 text-xs'
              : 'h-12 rounded-2xl py-3 pl-11 pr-11 text-sm',
          )}
        />
        {clearable && value ? (
          <button
            type="button"
            aria-label="清除选择"
            className={cn(
              'absolute top-1/2 -translate-y-1/2 rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-700',
              size === 'sm' ? 'right-2 p-1' : 'right-3 p-1.5',
            )}
            onMouseDown={(event) => event.preventDefault()}
            onClick={clearSelection}
          >
            <X className={size === 'sm' ? 'size-3.5' : 'size-4'} />
          </button>
        ) : (
          <ChevronDown
            className={cn(
              'pointer-events-none absolute top-1/2 -translate-y-1/2 text-slate-400',
              size === 'sm' ? 'right-3 size-3.5' : 'right-4 size-4',
            )}
          />
        )}
      </div>

      {open ? (
        <div
          id={listboxId}
          role="listbox"
          className={cn(
            'mt-2 max-h-64 overflow-y-auto border border-slate-200 bg-white/95 shadow-xl shadow-slate-200/70 backdrop-blur',
            size === 'sm' ? 'rounded-xl p-1.5' : 'rounded-2xl p-2',
          )}
        >
          {filteredOptions.length ? (
            filteredOptions.map((option, index) => {
              const selected = option.value === value;
              const active = index === safeActiveIndex;
              return (
                <button
                  key={`${option.value}-${index}`}
                  id={`${listboxId}-option-${index}`}
                  type="button"
                  role="option"
                  aria-selected={selected}
                  className={cn(
                    'flex w-full items-center justify-between gap-3 rounded-xl text-left transition',
                    size === 'sm' ? 'px-2.5 py-2 text-xs' : 'px-3 py-2.5 text-sm',
                    selected ? 'bg-slate-950 text-white' : 'text-slate-700 hover:bg-slate-100 hover:text-slate-950',
                    active && !selected ? 'bg-slate-100 text-slate-950' : '',
                  )}
                  onMouseEnter={() => setActiveIndex(index)}
                  onMouseDown={(event) => {
                    event.preventDefault();
                    selectOption(option);
                  }}
                >
                  <span className="min-w-0 flex-1 truncate">{option.label}</span>
                  {selected ? <Check className="size-4 shrink-0" /> : null}
                </button>
              );
            })
          ) : (
            <p className={cn('px-3 py-2 text-slate-400', size === 'sm' ? 'text-xs' : 'text-sm')}>{emptyMessage}</p>
          )}
        </div>
      ) : null}
    </div>
  );
}
