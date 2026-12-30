/** Personal work queues for business operations. Opening a row never claims it. */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, ArrowUpRight, ChevronRight, ClipboardCheck, Globe, Inbox, RefreshCw, Rocket, Settings2, type LucideIcon } from 'lucide-react';
import { ActionButton } from '../../components/ui/ActionIconButton';
import { EmptyState } from '../../components/ui/EmptyState';
import { PageHeader } from '../../components/ui/PageHeader';
import { Panel, PanelHeader } from '../../components/ui/Panel';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { useIsMobile } from '../../hooks/useIsMobile';
import { businessApi, classifyFailure, type BusinessKind, type BusinessRequestRow, type LoadFailure, type WorkbenchSummary } from './api';
import { FailureState, LoadingState, PageShell, StaleNotice, segmentedClass, usePagedList } from './components';
import { formatDateTime, stepLabel, stepStateLabel, workflowStateLabel, workflowTone } from './labels';
import RequestDetailDialog from './RequestDetailDialog';

export type WorkbenchTarget = 'checks' | 'activations' | 'services';

interface Props { language: string; onNavigate?: (target: WorkbenchTarget) => void; onOpenSettings?: () => void; }

type Queue = ReturnType<typeof usePagedList<BusinessRequestRow>>;

function parseIsoUtc(iso?: string | null): number {
  if (!iso) return NaN;
  const raw = String(iso).trim();
  if (!raw) return NaN;
  const normalized = raw.includes('T') && !raw.endsWith('Z') && !/[+-]\d{2}:?\d{2}$/.test(raw) ? `${raw}Z` : raw;
  return Date.parse(normalized);
}

function dwellDays(iso?: string | null): number {
  const ts = parseIsoUtc(iso);
  if (!Number.isFinite(ts)) return 0;
  return Math.max(0, Math.floor((Date.now() - ts) / 86_400_000));
}

const WorkQueue: React.FC<{
  queue: Queue; kindFilter: 'all' | BusinessKind; onKindFilterChange: (next: 'all' | BusinessKind) => void;
  zh: boolean; isMobile: boolean; pending?: boolean; onOpen: (id: string) => void;
  onNavigate?: (target: WorkbenchTarget) => void; sectionRef?: React.RefObject<HTMLDivElement | null>;
}> = ({ queue, kindFilter, onKindFilterChange, zh, isMobile, pending, onOpen, onNavigate, sectionRef }) => {
  const { data, phase, stale, reload } = queue;
  const title = pending ? (zh ? '待我处理' : 'Waiting for me') : (zh ? '我发起的' : 'Started by me');
  const rows = data?.items || [];
  const retry = () => void reload();
  const hasMore = Boolean(data && data.total > rows.length);
  return (
    <div ref={sectionRef} tabIndex={-1} className="outline-none">
      <Panel className="overflow-hidden" aria-label={title}>
        <PanelHeader
          title={<span className="flex items-center gap-2">
            {title}
            {phase === 'ready' && data && (
              <StatusBadge tone={pending && data.total ? 'warning' : 'neutral'}>
                {hasMore ? `${rows.length} / ${data.total}` : data.total}
              </StatusBadge>
            )}
          </span>}
          description={pending
            ? (zh ? '打开单据查看要求，认领后由你处理。' : 'Review a step before claiming it.')
            : (zh ? '进行中的单据，按当前步骤跟进。' : 'Track open requests and their current owners.')}
          actions={phase === 'ready' && (rows.length > 0 || kindFilter !== 'all') ? (
            <div className="flex flex-wrap items-center gap-1" role="group" aria-label={zh ? '按类型筛选' : 'Filter by type'}>
              {([
                ['all', zh ? '全部' : 'All'],
                ['resource_check', zh ? '核查' : 'Checks'],
                ['activation', zh ? '开通' : 'Activations'],
              ] as const).map(([key, label]) => (
                <button key={key} type="button" onClick={() => onKindFilterChange(key)} className={segmentedClass(kindFilter === key)}>
                  {label}
                </button>
              ))}
            </div>
          ) : undefined}
        />
        {phase === 'loading' && <LoadingState zh={zh} />}
        {phase !== 'loading' && phase !== 'ready' && <FailureState failure={phase} zh={zh} onRetry={retry} />}
        {phase === 'ready' && stale && <StaleNotice zh={zh} onRetry={retry} />}
        {phase === 'ready' && !rows.length && kindFilter === 'all' && !stale && (
          <EmptyState className="m-4" icon={pending ? Inbox : ClipboardCheck}
            title={pending ? (zh ? '没有待你处理的步骤' : 'Nothing waiting for you') : (zh ? '没有进行中的单据' : 'No open requests')}
            description={pending
              ? (zh ? '轮到你所在责任组时，步骤会出现在这里。' : 'Your group’s next steps will appear here.')
              : (zh ? '你提交的核查和开通申请会显示在这里。' : 'Your checks and activations will appear here.')} />
        )}
        {phase === 'ready' && !rows.length && kindFilter !== 'all' && !stale && (
          <EmptyState className="m-4" icon={pending ? Inbox : ClipboardCheck}
            title={zh ? '该分类下暂无单据' : 'No requests in this category'}
            action={<ActionButton onClick={() => onKindFilterChange('all')}>{zh ? '查看全部' : 'Show all'}</ActionButton>} />
        )}
        {phase === 'ready' && rows.length > 0 && isMobile && (
          <MobileCardList className="p-3">
            {rows.map((row) => {
              const Icon = row.business_kind === 'activation' ? Rocket : ClipboardCheck;
              const kind = row.business_kind === 'activation' ? (zh ? '开通' : 'Activation') : (zh ? '核查' : 'Check');
              const days = pending ? dwellDays(row.current_step_since) : 0;
              return (
                <MobileCard
                  key={row.id}
                  onClick={() => onOpen(row.id)}
                  title={row.title}
                  subtitle={(
                    <span className="inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                      <Icon size={13} aria-hidden="true" />
                      <span>{kind}</span>
                      <span className="break-all font-mono">{row.request_number}</span>
                    </span>
                  )}
                  badge={pending ? (
                    <StatusBadge tone="accent" dot>{stepLabel(row.current_step, zh)}</StatusBadge>
                  ) : (
                    <StatusBadge tone={workflowTone(row.workflow_state)} dot>{workflowStateLabel(row.workflow_state, zh)}</StatusBadge>
                  )}
                >
                  <MobileCardField label={zh ? '客户' : 'Customer'} value={row.customer_name || '—'} />
                  <MobileCardField
                    label={pending ? (zh ? '认领状态' : 'Claim') : (zh ? '当前责任组' : 'Group')}
                    value={pending
                      ? (row.assignee_name ? (zh ? `已认领 · ${row.assignee_name}` : `Claimed · ${row.assignee_name}`) : (zh ? '待认领' : 'Unclaimed'))
                      : ([row.current_group_name, row.assignee_name].filter(Boolean).join(' · ') || '—')}
                  />
                  <MobileCardField
                    label={pending ? (zh ? '到达时间' : 'Since') : (zh ? '更新时间' : 'Updated')}
                    value={formatDateTime(pending ? row.current_step_since : row.updated_at)}
                  />
                  {days >= 1 && (
                    <div className="flex justify-end pt-1">
                      <StatusBadge tone={days >= 3 ? 'danger' : 'warning'}>
                        {zh ? `停留 ${days} 天` : `${days}d waiting`}
                      </StatusBadge>
                    </div>
                  )}
                </MobileCard>
              );
            })}
          </MobileCardList>
        )}
        {phase === 'ready' && rows.length > 0 && !isMobile && (
          <ul className="divide-y divide-line">
            {rows.map(row => {
              const Icon = row.business_kind === 'activation' ? Rocket : ClipboardCheck;
              const kind = row.business_kind === 'activation' ? (zh ? '开通' : 'Activation') : (zh ? '核查' : 'Check');
              const days = pending ? dwellDays(row.current_step_since) : 0;
              return (
                <li key={row.id}>
                  <button type="button" aria-haspopup="dialog" onClick={() => onOpen(row.id)}
                    className="group flex w-full min-w-0 items-center gap-3 p-4 text-left hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent">
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-muted">
                        <Icon size={14} aria-hidden="true" />{kind}
                        <span className="break-all font-mono">{row.request_number}</span>
                        <span className="ml-auto">{formatDateTime(pending ? row.current_step_since : row.updated_at)}</span>
                      </span>
                      <span className="mt-1 block break-words text-sm font-semibold text-fg group-hover:text-accent">{row.title}</span>
                      <span className="mt-0.5 block break-words text-xs text-fg-muted">{row.customer_name || '—'}</span>
                      <span className="mt-2 flex flex-wrap items-center gap-2 text-xs text-fg-muted">
                        {pending ? (
                          <StatusBadge tone="accent" dot>{stepLabel(row.current_step, zh)}</StatusBadge>
                        ) : (
                          <StatusBadge tone={workflowTone(row.workflow_state)} dot>{workflowStateLabel(row.workflow_state, zh)}</StatusBadge>
                        )}
                        {pending && (
                          <StatusBadge tone={row.assignee_name ? 'success' : 'warning'}>
                            {row.assignee_name ? (zh ? `已认领 · ${row.assignee_name}` : `Claimed · ${row.assignee_name}`) : (zh ? '待认领' : 'Unclaimed')}
                          </StatusBadge>
                        )}
                        {days >= 1 && (
                          <StatusBadge tone={days >= 3 ? 'danger' : 'warning'}>
                            {zh ? `停留 ${days} 天` : `${days}d waiting`}
                          </StatusBadge>
                        )}
                        {!pending && <span className="break-words">{row.current_group_name}</span>}
                        {!pending && row.assignee_name && <span className="break-words">{row.assignee_name}</span>}
                        {pending && !row.assignee_name && <span className="break-words">{stepStateLabel(row.current_step_state, zh)}</span>}
                      </span>
                    </span>
                    <ChevronRight size={16} aria-hidden="true" className="shrink-0 text-fg-muted group-hover:text-accent" />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
        {phase === 'ready' && hasMore && onNavigate && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-surface-muted/40 px-4 py-2.5 text-xs text-fg-muted">
            <span>{zh ? `仅展示前 ${rows.length} 条（共 ${data?.total} 条）` : `Showing first ${rows.length} of ${data?.total}`}</span>
            <div className="flex items-center gap-2">
              <button type="button" onClick={() => onNavigate('checks')} className="font-medium text-accent hover:underline">{zh ? '全部核查 →' : 'All checks →'}</button>
              <button type="button" onClick={() => onNavigate('activations')} className="font-medium text-accent hover:underline">{zh ? '全部开通 →' : 'All activations →'}</button>
            </div>
          </div>
        )}
      </Panel>
    </div>
  );
};

export const WorkbenchPage: React.FC<Props> = ({ language, onNavigate, onOpenSettings }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const [summary, setSummary] = useState<WorkbenchSummary | null>(null);
  const [summaryFailure, setSummaryFailure] = useState<LoadFailure | null>(null);
  const [setupHint, setSetupHint] = useState<{ unpublished: number; entryDisabled: boolean } | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [todoKind, setTodoKind] = useState<'all' | BusinessKind>('all');
  const [mineKind, setMineKind] = useState<'all' | BusinessKind>('all');
  const pendingRef = useRef<HTMLDivElement>(null);
  const blocked = summaryFailure === 'disabled' || summaryFailure === 'forbidden';
  const todo = usePagedList(
    (signal) => businessApi.listRequests({ scope: 'todo', kind: todoKind === 'all' ? '' : todoKind, page_size: 10 }, signal),
    [todoKind],
    { pollMs: blocked ? 0 : 60_000 },
  );
  const mine = usePagedList(
    (signal) => businessApi.listRequests({ scope: 'mine', state: 'open', kind: mineKind === 'all' ? '' : mineKind, page_size: 10 }, signal),
    [mineKind],
    { pollMs: blocked ? 0 : 60_000 },
  );
  const summarySequence = useRef(0);
  const summaryAbortRef = useRef<AbortController | null>(null);
  const loadSummary = useCallback(async () => {
    summaryAbortRef.current?.abort();
    const controller = new AbortController();
    summaryAbortRef.current = controller;
    const sequence = ++summarySequence.current;
    try {
      const body = await businessApi.workbenchSummary(controller.signal);
      if (sequence !== summarySequence.current) return;
      setSummary(body);
      setSummaryFailure(null);
    } catch (error) {
      if (controller.signal.aborted || sequence !== summarySequence.current) return;
      setSummary(null);
      setSummaryFailure(classifyFailure(error));
    }
  }, []);
  const loadSetupHint = useCallback(() => {
    if (!onOpenSettings) return undefined;
    const controller = new AbortController();
    void Promise.all([businessApi.settings(controller.signal), businessApi.templates(controller.signal)])
      .then(([settings, tpl]) => {
        if (controller.signal.aborted) return;
        const keys = new Set((tpl.items || []).map((t) => t.template_key));
        const unpublished = (['resource_check', 'activation'] as const).filter((k) => !keys.has(k)).length;
        setSetupHint(unpublished > 0 || !settings.enabled ? { unpublished, entryDisabled: !settings.enabled } : null);
      })
      .catch(() => undefined);
    return () => { controller.abort(); };
  }, [onOpenSettings]);
  useEffect(() => {
    void loadSummary();
    const timer = window.setInterval(() => { if (document.visibilityState === 'visible') void loadSummary(); }, 60_000);
    return () => { summarySequence.current++; summaryAbortRef.current?.abort(); window.clearInterval(timer); };
  }, [loadSummary]);
  useEffect(() => loadSetupHint(), [loadSetupHint]);
  const reloadAll = () => { void loadSummary(); void loadSetupHint(); void todo.reload(); void mine.reload(); };
  const title = zh ? '业务工作台' : 'Business workbench';
  if (summaryFailure === 'disabled' || summaryFailure === 'forbidden') {
    return <PageShell label={title}><FailureState failure={summaryFailure} zh={zh} onRetry={reloadAll} /></PageShell>;
  }
  const first = todo.phase === 'ready' && !todo.stale ? todo.data?.items[0] : undefined;
  const metric = (label: string, value: number | null, Icon: LucideIcon, iconClass: string, onClick?: () => void, tone = 'text-fg') => {
    const content = <>
      <span className="flex items-center justify-between gap-2 text-xs font-medium text-fg-muted">
        <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${iconClass}`}>
          <Icon size={14} aria-hidden="true" />
        </span>
        {onClick && <ArrowUpRight size={15} className="shrink-0 opacity-60 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:opacity-100" aria-hidden="true" />}
      </span>
      <span className="mt-2 block text-xs font-medium text-fg-muted">{label}</span>
      <span className={`mt-1 block text-2xl font-bold tracking-tight tabular-nums ${tone}`}>{value ?? '—'}</span>
    </>;
    const cardClass = 'group min-w-0 break-words rounded-xl border border-line bg-surface px-4 py-3.5 shadow-xs transition-all';
    return onClick
      ? <button type="button" className={`${cardClass} text-left hover:border-accent/40 hover:shadow-sm focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent`} onClick={onClick}>{content}</button>
      : <div className={cardClass}>{content}</div>;
  };
  return (
    <PageShell label={title}>
      <PageHeader title={title}
        description={zh ? '处理责任组待办，跟进你发起的核查与开通。' : 'Review your group’s queue and track your own requests.'}
        actions={<>
          <ActionButton icon={RefreshCw} onClick={reloadAll}>{zh ? '刷新' : 'Refresh'}</ActionButton>
          {first
            ? <ActionButton variant="primary" icon={Inbox} aria-haspopup="dialog" onClick={() => setOpenId(first.id)}>{zh ? '查看首条待办' : 'View first task'}</ActionButton>
            : onNavigate && todo.phase === 'ready' && <ActionButton variant="primary" icon={ClipboardCheck} onClick={() => onNavigate('checks')}>{zh ? '前往资源核查' : 'Go to checks'}</ActionButton>}
        </>} />
      {setupHint && onOpenSettings && (
        <div role="status" className="flex flex-wrap items-center gap-3 rounded-xl border border-[var(--ui-warning)]/40 bg-[var(--ui-warning-subtle)] px-4 py-3 text-xs text-[var(--ui-warning)]">
          <AlertTriangle size={15} className="shrink-0" aria-hidden="true" />
          <span className="min-w-0 flex-1 font-medium">
            {setupHint.unpublished > 0
              ? (zh ? `还有 ${setupHint.unpublished} 套业务流程尚未发布，发布并开放销售入口后即可正常流转。` : `${setupHint.unpublished} workflow(s) not published yet. Publish both and enable sales entry to start.`)
              : (zh ? '两套流程已发布，但销售入口尚未开放；开放后销售与业务账号即可提交和跟进。' : 'Both workflows are published, but the sales entry is still disabled.')}
          </span>
          <ActionButton size="sm" variant="primary" icon={Settings2} onClick={onOpenSettings}>{zh ? '前往流程配置' : 'Open workflow settings'}</ActionButton>
        </div>
      )}
      {summaryFailure && <FailureState failure={summaryFailure} zh={zh} onRetry={() => void loadSummary()} />}
      {summary && (
        <section aria-label={zh ? '业务概况' : 'Summary'}
          className={`grid gap-3 ${summary.my_services === null ? 'grid-cols-1 sm:grid-cols-3' : 'grid-cols-2 lg:grid-cols-5'}`}>
          {metric(zh ? '待我处理' : 'Waiting for me', summary.pending_for_me, Inbox, 'bg-amber-500/10 text-amber-600', () => pendingRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), summary.pending_for_me ? 'text-warning' : 'text-fg')}
          {metric(zh ? '核查进行中' : 'Open checks', summary.open_checks, ClipboardCheck, 'bg-sky-500/10 text-sky-600', onNavigate ? () => onNavigate('checks') : undefined)}
          {metric(zh ? '开通进行中' : 'Open activations', summary.open_activations, Rocket, 'bg-indigo-500/10 text-indigo-600', onNavigate ? () => onNavigate('activations') : undefined)}
          {summary.my_services !== null && <>
            {metric(zh ? '我的线路' : 'My services', summary.my_services, Globe, 'bg-teal-500/10 text-teal-600', onNavigate ? () => onNavigate('services') : undefined)}
            {metric(zh ? '异常线路' : 'Abnormal services', summary.abnormal_services, AlertTriangle, 'bg-rose-500/10 text-rose-600', onNavigate ? () => onNavigate('services') : undefined, summary.abnormal_services ? 'text-danger' : 'text-fg')}
          </>}
        </section>
      )}
      <div className="grid items-start gap-4 xl:grid-cols-2">
        <WorkQueue queue={todo} kindFilter={todoKind} onKindFilterChange={setTodoKind} zh={zh} isMobile={isMobile} onOpen={setOpenId} onNavigate={onNavigate} sectionRef={pendingRef} pending />
        <WorkQueue queue={mine} kindFilter={mineKind} onKindFilterChange={setMineKind} zh={zh} isMobile={isMobile} onOpen={setOpenId} onNavigate={onNavigate} />
      </div>
      {openId && <RequestDetailDialog requestId={openId} language={language} onClose={() => setOpenId(null)} onChanged={reloadAll} onOpenRequest={setOpenId} />}
    </PageShell>
  );
};

export default WorkbenchPage;

