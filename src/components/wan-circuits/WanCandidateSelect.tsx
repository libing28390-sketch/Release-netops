import React, { useId, useRef, useState } from 'react';
import { ChevronDown } from 'lucide-react';
import type { FormSelectOption } from '../ui/FormField';

interface Props {
  label: string;
  value: string;
  query: string;
  options: FormSelectOption[];
  onSearch: (query: string) => void;
  onChange: (value: string) => void;
  onMore?: () => void;
  disabled?: boolean;
  loading: boolean;
  language: 'zh' | 'en';
  placeholder: string;
  helperText?: React.ReactNode;
  warning?: boolean;
}

export function WanCandidateSelect({ label, value, query, options, onSearch, onChange, onMore, disabled, loading, language, placeholder, helperText, warning }: Props) {
  const zh = language === 'zh';
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const expanded = open && !disabled;
  const selectedLabel = options.find((option) => option.value === value)?.label || '';
  const close = () => { setOpen(false); setActive(-1); };
  const choose = (option: FormSelectOption) => { onChange(option.value); close(); };

  return <div className="relative min-w-0 flex-1 text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]"
    onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) close(); }}>
    <label htmlFor={id}>{label}</label>
    <div className="relative">
      <input ref={input} id={id} role="combobox" autoComplete="off" aria-autocomplete="list" aria-expanded={expanded}
        aria-controls={expanded ? `${id}-options` : undefined}
        aria-activedescendant={expanded && !loading && options[active] ? `${id}-option-${active}` : undefined}
        aria-describedby={helperText ? `${id}-help` : undefined}
        disabled={disabled} placeholder={placeholder} value={expanded ? query : selectedLabel}
        onFocus={() => setOpen(true)} onClick={() => setOpen(true)}
        onChange={(event) => { setOpen(true); setActive(-1); onSearch(event.target.value); }}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing) return;
          if (event.key === 'Escape' && expanded) {
            event.preventDefault();
            close();
          } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            setOpen(true);
            if (!loading && options.length) {
              const next = event.key === 'ArrowDown'
                ? Math.min(active + 1, options.length - 1)
                : active <= 0 ? options.length - 1 : active - 1;
              setActive(next);
              document.getElementById(`${id}-option-${next}`)?.scrollIntoView?.({ block: 'nearest' });
            }
          } else if (event.key === 'Enter' && expanded) {
            event.preventDefault();
            if (!loading && options[active]) choose(options[active]);
          }
        }}
        className="mt-1 min-h-[var(--ui-control-height)] w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] py-2 pl-3 pr-8 text-[var(--ui-text-body)] text-[var(--ui-fg)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] disabled:opacity-70" />
      <ChevronDown size={15} aria-hidden="true" className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2" />
    </div>
    {expanded && <div className="absolute z-20 mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] p-1 shadow-lg">
      <ul id={`${id}-options`} role="listbox" aria-label={label} aria-busy={loading} className="max-h-44 overflow-auto">
        {!loading && options.map((option, index) => <li key={option.value} id={`${id}-option-${index}`} role="option"
          aria-selected={option.value === value}
          onMouseDown={(event) => event.preventDefault()} onClick={() => choose(option)}
          className={`cursor-pointer break-words rounded px-2 py-1.5 text-[var(--ui-text-body)] hover:bg-[var(--ui-surface-muted)] ${active === index ? 'bg-[var(--ui-surface-muted)]' : ''}`}>{option.label}</li>)}
      </ul>
      {(loading || (!warning && !options.length)) && <p role="status" className="px-2 py-1.5">{loading ? (zh ? '加载中…' : 'Loading…') : (zh ? '没有匹配结果' : 'No matching results')}</p>}
      {!loading && warning && <p className="px-2 py-1.5 text-[var(--ui-warning)]">{helperText}</p>}
      {!loading && onMore && <button type="button" className="px-2 py-1.5 text-[var(--ui-accent)]" onClick={() => { input.current?.focus(); onMore(); }}>{zh ? '加载更多' : 'Load more'}</button>}
    </div>}
    {helperText && <p id={`${id}-help`} role={warning ? 'alert' : undefined} className={`mt-1 text-[var(--ui-text-caption)] font-normal leading-4 ${warning ? 'text-[var(--ui-warning)]' : ''}`}>{helperText}</p>}
  </div>;
}
