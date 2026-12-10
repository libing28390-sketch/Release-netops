/** Business workbench: counts that link into the lists, my pending steps, my open requests. */
import React, { useEffect, useState } from 'react';
import { ClipboardCheck, Inbox, RefreshCw, Rocket } from 'lucide-react';
import { ActionButton } from '../../components/ui/ActionIconButton';
import { DataTable } from '../../components/DataTable';
import { EmptyState } from '../../components/ui/EmptyState';
import { PageHeader } from '../../components/ui/PageHeader';
import { Panel, PanelHeader } from '../../components/ui/Panel';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { SummaryBar } from '../../components/ui/SummaryBar';
import { businessApi, classifyFailure, type BusinessRequestRow, type LoadFailure, type WorkbenchSummary } from './api';
import { FailureState, LoadingState, PageShell, usePagedList } from './components';
import { formatDateTime, stepLabel, workflowStateLabel, workflowTone } from './labels';
import RequestDetailDialog from './RequestDetailDialog';

export type WorkbenchTarget = 'checks' | 'activations' | 'services';

interface Props {
  language: string;
  onNavigate?: (target: WorkbenchTarget) => void;
}

const RowsTable: React.FC<{ rows: BusinessRequestRow[]; zh: boolean; onOpen: (id: string) => void; showStep?: boolean }> = ({ rows, zh, onOpen, showStep }) => (
  <div className="overflow-x-auto">
    <DataTable unstyled className="nx-data-table min-w-[720px] text-[13px]">
      <thead className="border-b border-[var(--ui-border)] bg-[var(--ui-surface-muted)]">
        <tr className="text-xs text-[var(--ui-fg-muted)]">
          <th className="px-4 py-2.5 text-left font-semibold">{zh ? '单据' : 'Request'}</th>
          <th className="px-4 py-2.5 text-left font-semibold">{zh ? '客户' : 'Customer'}</th>
          <th className="px-4 py-2.5 text-left font-semibold">{showStep ? (zh ? '待办步骤' : 'Step') : (zh ? '状态' : 'State')}</th>
          <th className="px-4 py-2.5 text-left font-semibold">{showStep ? (zh ? '到达时间' : 'Since') : (zh ? '当前部门' : 'Group')}</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-[var(--ui-border)]">
        {rows.map((row) => (
          <tr key={row.id} className="cursor-pointer hover:bg-[var(--ui-surface-muted)]" onClick={() => onOpen(row.id)}>
            <td className="px-4 py-2.5">
              <button type="button" className="font-medium text-[var(--ui-fg)] hover:text-[var(--ui-accent)]" onClick={(e) => { e.stopPropagation(); onOpen(row.id); }}>{row.title}</button>
              <div className="mt-0.5 font-mono text-[11px] text-[var(--ui-fg-muted)]">{row.request_number}</div>
            </td>
            <td className="px-4 py-2.5">{row.customer_name || '—'}</td>
            <td className="px-4 py-2.5">
              {showStep
                ? <StatusBadge tone="accent" dot>{stepLabel(row.current_step, zh)}{row.current_step_state === 'in_progress' ? (zh ? ' · 处理中' : ' · in progress') : ''}</StatusBadge>
                : <StatusBadge tone={workflowTone(row.workflow_state)} dot>{workflowStateLabel(row.workflow_state, zh)}</StatusBadge>}
            </td>
            <td className="whitespace-nowrap px-4 py-2.5 text-xs text-[var(--ui-fg-muted)]">
              {showStep ? formatDateTime(row.current_step_since) : (row.current_group_name || '—')}
            </td>
          </tr>
        ))}
      </tbody>
    </DataTable>
  </div>
);

export const WorkbenchPage: React.FC<Props> = ({ language, onNavigate }) => {
  const zh = language === 'zh';
  const [summary, setSummary] = useState<WorkbenchSummary | null>(null);
  const [summaryFailure, setSummaryFailure] = useState<LoadFailure | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const todo = usePagedList((signal) => businessApi.listRequests({ scope: 'todo', page_size: 10 }, signal), [], { pollMs: 60_000 });
  const mine = usePagedList((signal) => businessApi.listRequests({ scope: 'mine', state: 'open', page_size: 10 }, signal), [], { pollMs: 60_000 });

  const loadSummary = () => businessApi.workbenchSummary()
    .then((body) => { setSummary(body); setSummaryFailure(null); })
    .catch((error) => setSummaryFailure(classifyFailure(error)));
  useEffect(() => { void loadSummary(); }, []);

  const reloadAll = () => { void loadSummary(); void todo.reload(); void mine.reload(); };
  const link = (label: string, target: WorkbenchTarget) => onNavigate
    ? <button type="button" className="underline-offset-2 hover:text-[var(--ui-accent)] hover:underline" onClick={() => onNavigate(target)}>{label}</button>
    : label;

  if (summaryFailure === 'disabled' || summaryFailure === 'forbidden') {
    return <PageShell label={zh ? '业务工作台' : 'Business workbench'}><FailureState failure={summaryFailure} zh={zh} onRetry={reloadAll} /></PageShell>;
  }

  return (
    <PageShell label={zh ? '业务工作台' : 'Business workbench'}>
      <PageHeader
        title={zh ? '业务工作台' : 'Business workbench'}
        description={zh ? '你所在责任组的待办步骤，以及你发起、仍在进行中的核查和开通。' : 'Steps waiting for your groups and the requests you started.'}
        actions={<ActionButton icon={RefreshCw} onClick={reloadAll}>{zh ? '刷新' : 'Refresh'}</ActionButton>}
      />
      {summary && (
        <SummaryBar label={zh ? '业务概况' : 'Summary'} items={[
          { key: 'pending', value: summary.pending_for_me, label: zh ? '需我处理' : 'waiting for me', tone: summary.pending_for_me ? 'warning' : 'neutral' },
          { key: 'checks', value: summary.open_checks, label: link(zh ? '核查进行中' : 'open checks', 'checks'), tone: 'accent' },
          { key: 'acts', value: summary.open_activations, label: link(zh ? '开通进行中' : 'open activations', 'activations'), tone: 'accent' },
          ...(summary.my_services !== null ? [
            { key: 'services', value: summary.my_services, label: link(zh ? '我的线路' : 'my services', 'services') },
            { key: 'abnormal', value: summary.abnormal_services ?? 0, label: zh ? '异常线路' : 'abnormal', tone: (summary.abnormal_services ? 'danger' : 'success') as 'danger' | 'success' },
          ] : []),
        ]} />
      )}

      <Panel className="overflow-hidden" aria-label={zh ? '待我处理' : 'Waiting for me'}>
        <PanelHeader title={zh ? '待我处理' : 'Waiting for me'} description={zh ? '轮到你所在责任组的步骤；认领后其他组员不能再处理。' : 'Claim a step before working on it.'}
          actions={onNavigate && <ActionButton size="sm" onClick={() => onNavigate('checks')}>{zh ? '全部核查' : 'All checks'}</ActionButton>} />
        {todo.phase === 'loading' && <LoadingState zh={zh} />}
        {todo.phase !== 'loading' && todo.phase !== 'ready' && <FailureState failure={todo.phase} zh={zh} onRetry={() => void todo.reload()} />}
        {todo.phase === 'ready' && (todo.data?.items.length
          ? <RowsTable rows={todo.data.items} zh={zh} onOpen={setOpenId} showStep />
          : <EmptyState className="m-4" icon={Inbox} title={zh ? '没有待你处理的步骤' : 'Nothing waiting for you'} description={zh ? '如果你应当处理某类工单，请让管理员把你加入对应责任组。' : 'Ask an administrator to add you to the right group.'} />)}
      </Panel>

      <Panel className="overflow-hidden" aria-label={zh ? '我发起的' : 'Started by me'}>
        <PanelHeader title={zh ? '我发起的（进行中）' : 'Started by me (open)'}
          actions={onNavigate && <ActionButton size="sm" icon={Rocket} onClick={() => onNavigate('activations')}>{zh ? '开通实施' : 'Activations'}</ActionButton>} />
        {mine.phase === 'loading' && <LoadingState zh={zh} />}
        {mine.phase !== 'loading' && mine.phase !== 'ready' && <FailureState failure={mine.phase} zh={zh} onRetry={() => void mine.reload()} />}
        {mine.phase === 'ready' && (mine.data?.items.length
          ? <RowsTable rows={mine.data.items} zh={zh} onOpen={setOpenId} />
          : <EmptyState className="m-4" icon={ClipboardCheck} title={zh ? '没有进行中的单据' : 'No open requests'} />)}
      </Panel>

      {openId && <RequestDetailDialog requestId={openId} language={language} onClose={() => setOpenId(null)} onChanged={reloadAll} onOpenRequest={setOpenId} />}
    </PageShell>
  );
};

export default WorkbenchPage;
