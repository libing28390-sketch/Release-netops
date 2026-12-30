/** Shared building blocks for the business operations pages (built on the common UI kit). */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, Ban, Lock, LoaderCircle, RefreshCw, SearchX, type LucideIcon } from 'lucide-react';
import { ActionButton } from '../../components/ui/ActionIconButton';
import { EmptyState } from '../../components/ui/EmptyState';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { ticketSurfaceClass } from '../../components/tickets/TicketUI';
import { classifyFailure, type LoadFailure, type Paged, type TimelineEvent } from './api';
import { eventLabel, formatDateTime, stepLabel } from './labels';

export const BUSINESS_DIALOG_CLASS = 'w-full max-h-[min(92dvh,900px)]! [&>.nx-form-dialog-footer]:pb-[var(--safe-bottom)]';

export const PageShell: React.FC<{ children: React.ReactNode; label: string }> = ({ children, label }) => (
  <div className="h-full overflow-auto px-3 py-3 sm:px-6 sm:py-5" aria-label={label}> <div className="w-full space-y-4 pb-[calc(2rem+var(--safe-bottom))]">{children}</div> </div>
);

export const Section: React.FC<{
  title: React.ReactNode;
  icon?: LucideIcon;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}> = ({ title, icon: Icon, actions, children, className = '' }) => (
  <section className={`${ticketSurfaceClass} p-3.5 ${className}`}>
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
      <div className="flex min-w-0 items-center gap-2">
        {Icon && <Icon size={14} className="text-[var(--ui-fg-muted)]" aria-hidden="true" />}
        <h3 className="text-[var(--ui-text-label)] font-semibold text-[var(--ui-fg)]">{title}</h3>
      </div>
      {actions}
    </div>
    {children}
  </section>
);

const FAILURE_COPY: Record<LoadFailure, { icon: LucideIcon; zh: [string, string]; en: [string, string] }> = {
  forbidden: { icon: Lock, zh: ['无权访问', '当前账号没有查看这部分内容的权限，或登录已失效。'], en: ['Access denied', 'This account may not view this content, or the session expired.'] },
  disabled: { icon: Ban, zh: ['业务运营未开放', '管理员尚未开放销售入口，请联系管理员在「流程配置」中开启。'], en: ['Not enabled', 'An administrator has not enabled business operations yet.'] },
  not_found: { icon: SearchX, zh: ['内容不存在', '记录不存在，或你没有查看权限。'], en: ['Not found', 'The record does not exist or you may not view it.'] },
  error: { icon: AlertTriangle, zh: ['加载失败', '请稍后重试；如果持续失败，请联系管理员。'], en: ['Could not load', 'Try again later; contact an administrator if it keeps failing.'] },
};

export const FailureState: React.FC<{ failure: LoadFailure; zh: boolean; onRetry?: () => void; className?: string }> = ({ failure, zh, onRetry, className = 'm-4' }) => {
  const copy = FAILURE_COPY[failure];
  const [title, description] = zh ? copy.zh : copy.en;
  return (
    <div role="alert">
      <EmptyState icon={copy.icon} title={title} description={description} className={className}
        action={onRetry && (failure === 'error' || failure === 'forbidden')
          ? <ActionButton icon={RefreshCw} onClick={onRetry}>{zh ? '重试' : 'Retry'}</ActionButton> : undefined} />
    </div>
  );
};

export const LoadingState: React.FC<{ zh: boolean; label?: string }> = ({ zh, label }) => (
  <p role="status" aria-live="polite" className="flex items-center justify-center gap-2 py-16 text-[var(--ui-text-body)] text-[var(--ui-fg-muted)]">
    <LoaderCircle size={15} className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
    {label || (zh ? '加载中…' : 'Loading…')}
  </p>
);

/** Refresh failed but older data is still on screen: say so, never hide it silently. */
export const StaleNotice: React.FC<{ zh: boolean; onRetry: () => void }> = ({ zh, onRetry }) => (
  <div role="alert" className="flex flex-wrap items-center gap-3 border-b border-[var(--ui-danger)] bg-[var(--ui-danger-subtle)] px-4 py-2 text-[var(--ui-text-body)] text-[var(--ui-danger)]">
    <span className="min-w-0 flex-1">{zh ? '刷新失败，当前显示的内容可能已过期。' : 'Refresh failed; the data shown may be out of date.'}</span>
    <ActionButton size="sm" onClick={onRetry}>{zh ? '重试' : 'Retry'}</ActionButton>
  </div>
);

export const InlineError: React.FC<{ message: string }> = ({ message }) => (
  <p role="alert" className="rounded-lg border border-[var(--ui-danger)] bg-[var(--ui-danger-subtle)] px-3 py-2 text-[var(--ui-text-body)] text-[var(--ui-danger)]">{message}</p>
);

export const Notice: React.FC<{ children: React.ReactNode; tone?: 'warning' | 'accent' }> = ({ children, tone = 'warning' }) => (
  <p className={`flex items-start gap-2 rounded-lg px-2.5 py-2 text-[var(--ui-text-caption)] leading-4 ${tone === 'warning' ? 'bg-[var(--ui-warning-subtle)] text-[var(--ui-warning)]' : 'bg-[var(--ui-accent-subtle)] text-[var(--ui-accent)]'}`}>
    <AlertTriangle size={13} className="mt-0.5 shrink-0" aria-hidden="true" />
    <span>{children}</span>
  </p>
);

/** Activity log in the same style as the ticket center. */
export const Timeline: React.FC<{ events: TimelineEvent[]; zh: boolean }> = ({ events, zh }) => (
  events.length ? (
    <ol className="space-y-0" aria-label={zh ? '处理记录' : 'Activity'}>
      {events.map((event) => {
        const step = typeof event.details?.step_key === 'string' ? stepLabel(event.details.step_key, zh) : '';
        const summary = event.summary && event.summary !== event.event_type ? event.summary : '';
        return (
          <li key={event.id} className="relative border-l border-[var(--ui-border)] pb-3 pl-3 last:border-l-transparent last:pb-0">
            <span className="absolute -left-[4px] top-1 h-2 w-2 rounded-full bg-[var(--ui-accent)]" aria-hidden="true" />
            <p className="break-words text-[var(--ui-text-body)] font-medium text-[var(--ui-fg)]">
              {eventLabel(event.event_type, zh)}{step ? ` · ${step}` : ''}
            </p>
            {summary && <p className="mt-0.5 whitespace-pre-wrap break-words text-[var(--ui-text-body)] text-[var(--ui-fg-muted)]">{summary}</p>}
            <p className="mt-0.5 text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">
              {event.actor_username || (zh ? '系统' : 'System')} · {formatDateTime(event.created_at)}
            </p>
          </li>
        );
      })}
    </ol>
  ) : <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '暂无处理记录。' : 'No activity yet.'}</p>
);

export const Badge = StatusBadge;

export type ListPhase = 'loading' | 'ready' | LoadFailure;

/**
 * Paged list loader: drops responses that a newer search/page superseded,
 * keeps old rows on a failed refresh (stale), and can poll only while the
 * page is visible.
 */
export function usePagedList<T>(
  fetcher: (signal: AbortSignal) => Promise<Paged<T>>,
  deps: React.DependencyList,
  options: { pollMs?: number } = {},
) {
  const [data, setData] = useState<Paged<T> | null>(null);
  const [phase, setPhase] = useState<ListPhase>('loading');
  const [stale, setStale] = useState(false);
  const seq = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const hasData = useRef(false);
  const prevRun = useRef<typeof fetcher | null>(null);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const run = useCallback(fetcher, deps);
  const load = useCallback(async (isFilterChange = false) => {
    const id = ++seq.current;
    controller.current?.abort();
    const ctrl = new AbortController();
    controller.current = ctrl;
    if (isFilterChange || !hasData.current) {
      if (isFilterChange) hasData.current = false;
      setPhase('loading');
      setStale(false);
    }
    try {
      const body = await run(ctrl.signal);
      if (id !== seq.current) return;
      hasData.current = true;
      setData(body);
      setPhase('ready');
      setStale(false);
    } catch (error) {
      if (id !== seq.current || (error as { name?: string })?.name === 'AbortError') return;
      const failure = classifyFailure(error);
      if (hasData.current && failure === 'error') {
        setStale(true);
      } else {
        hasData.current = false;
        setStale(false);
        setPhase(failure);
      }
    }
  }, [run]);
  useEffect(() => {
    const changed = prevRun.current !== null && prevRun.current !== run;
    prevRun.current = run;
    void load(changed);
    return () => { seq.current += 1; controller.current?.abort(); };
  }, [load, run]);
  useEffect(() => {
    if (!options.pollMs) return undefined;
    const timer = window.setInterval(() => { if (document.visibilityState === 'visible') void load(false); }, options.pollMs);
    return () => window.clearInterval(timer);
  }, [load, options.pollMs]);
  const reload = useCallback(() => load(false), [load]);
  return { data, phase, stale, reload };
}

export const segmentedClass = (active: boolean) => `min-h-[36px] whitespace-nowrap rounded-lg px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] sm:min-h-0 ${active
  ? 'bg-[var(--ui-accent-subtle)] text-[var(--ui-accent)]'
  : 'text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface-muted)] hover:text-[var(--ui-fg)]'}`;

/** Tabs row used above list tables (same look as the change-order sub tabs). */
export const ScopeTabs = <K extends string>({ tabs, value, onChange, label }: {
  tabs: { key: K; label: string; count?: number | null }[];
  value: K;
  onChange: (key: K) => void;
  label: string;
}) => (
  <div role="tablist" aria-label={label} className="flex items-center gap-1 overflow-x-auto border-b border-[var(--ui-border)] px-2 pt-2 sm:px-4 sm:pt-3">
    {tabs.map((tab) => (
      <button key={tab.key} type="button" role="tab" aria-selected={value === tab.key} onClick={() => onChange(tab.key)}
        className={`-mb-px min-h-[44px] shrink-0 whitespace-nowrap rounded-t-xl border-b-2 px-3 py-2 text-sm font-medium transition-all sm:min-h-0 sm:px-4 ${value === tab.key
          ? 'border-[var(--ui-accent)] bg-[var(--ui-accent-subtle)] text-[var(--ui-accent)]'
          : 'border-transparent text-[var(--ui-fg-muted)] hover:text-[var(--ui-fg)]'}`}>
        {tab.label}
        {typeof tab.count === 'number' && <span className="ml-1.5 rounded-full bg-[var(--ui-surface-muted)] px-1.5 py-0.5 text-[11px] tabular-nums">{tab.count}</span>}
      </button>
    ))}
  </div>
);

