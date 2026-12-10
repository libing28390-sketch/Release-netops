/** List page for resource checks or activations (todo / mine / all), with detail dialog. */
import React, { useCallback, useState } from 'react';
import { ClipboardCheck, Eye, Plus, RefreshCw, Rocket } from 'lucide-react';
import { DataTable } from '../../components/DataTable';
import Pagination from '../../components/Pagination';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { EmptyState } from '../../components/ui/EmptyState';
import { PageHeader } from '../../components/ui/PageHeader';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { TableActionCell, TableActionHeader } from '../../components/ui/TableActionColumn';
import { ListSearchInput, ListToolbar } from '../../components/ui/TableListControls';
import { formatBandwidth } from '../../domain/businessProfile';
import { businessApi, type BusinessKind, type BusinessRequestRow, type RequestScope } from './api';
import { FailureState, LoadingState, PageShell, ScopeTabs, StaleNotice, usePagedList } from './components';
import {
  STEP_LABELS, businessTypeLabel, checkStateLabel, checkTone, formatDate, formatDateTime, stepLabel, workflowStateLabel, workflowTone,
} from './labels';
import RequestDetailDialog from './RequestDetailDialog';
import ResourceCheckDialog from './ResourceCheckDialog';

const STEPS_BY_KIND: Record<BusinessKind, string[]> = {
  resource_check: ['network_check', 'engineering_check', 'leader_approval'],
  activation: ['commercial_review', 'engineering_build', 'network_config', 'acceptance', 'commercial_archive'],
};

interface Props {
  language: string;
  kind: BusinessKind;
  canCreate?: boolean;
  defaultScope?: RequestScope;
  onToast?: (message: string) => void;
}

export const RequestListPage: React.FC<Props> = ({ language, kind, canCreate = false, defaultScope, onToast }) => {
  const zh = language === 'zh';
  const isCheck = kind === 'resource_check';
  const [scope, setScope] = useState<RequestScope>(defaultScope || (canCreate ? 'mine' : 'todo'));
  const [state, setState] = useState('open');
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [openId, setOpenId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const { data, phase, stale, reload } = usePagedList<BusinessRequestRow>(
    (signal) => businessApi.listRequests({ kind, scope, state, search, page, page_size: pageSize }, signal),
    [kind, scope, state, search, page, pageSize],
    { pollMs: 60_000 },
  );
  const rows = data?.items || [];
  const title = isCheck ? (zh ? '资源核查' : 'Resource checks') : (zh ? '开通实施' : 'Activations');
  const applySearch = useCallback(() => { setPage(1); setSearch(searchInput.trim()); }, [searchInput]);

  const stateOptions = [
    { value: 'open', label: zh ? '进行中' : 'Open' },
    { value: 'closed', label: zh ? '已结束' : 'Closed' },
    { value: '', label: zh ? '全部状态' : 'All states' },
    { value: 'returned', label: zh ? '已退回待补充' : 'Returned' },
    ...STEPS_BY_KIND[kind].map((key) => ({ value: key, label: `${STEP_LABELS[key][zh ? 0 : 1]}${zh ? '中' : ''}` })),
  ];

  return (
    <PageShell label={title}>
      <PageHeader
        title={title}
        description={isCheck
          ? (zh ? '销售提交需求，网络资源组、工程组核查，领导审核；通过后在有效期内可发起开通。' : 'Sales submit, network and engineering check, a leader approves.')
          : (zh ? '从有效的核查结果发起：商务审核 → 工程施工 → 网络配置 → 测试验收 → 商务归档，归档后自动生成专线业务并归属销售。' : 'Commercial review → build → network config → acceptance → archive; archiving publishes the service.')}
        actions={(
          <>
            <ActionButton icon={RefreshCw} iconClassName={phase === 'loading' ? 'animate-spin motion-reduce:animate-none' : undefined} onClick={() => void reload()}>{zh ? '刷新' : 'Refresh'}</ActionButton>
            {canCreate && isCheck && <ActionButton variant="primary" icon={Plus} onClick={() => setCreating(true)}>{zh ? '新建资源核查' : 'New check'}</ActionButton>}
          </>
        )}
      />

      <div className="overflow-hidden rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] shadow-sm">
        <ScopeTabs<RequestScope>
          label={zh ? '视图' : 'View'}
          value={scope}
          onChange={(key) => { setScope(key); setPage(1); }}
          tabs={[
            { key: 'todo', label: zh ? '待我处理' : 'Waiting for me' },
            { key: 'mine', label: zh ? '我发起的' : 'Started by me' },
            { key: 'all', label: zh ? '我可见的全部' : 'All visible' },
          ]}
        />
        <ListToolbar className="p-3 sm:p-4">
          <ListSearchInput language={language} value={searchInput} className="min-w-[240px] flex-1"
            aria-label={zh ? '搜索编号、标题或客户' : 'Search number, title or customer'} placeholder={zh ? '搜索编号、标题或客户' : 'Search number, title or customer'}
            onChange={(event) => setSearchInput(event.target.value)} onSearch={applySearch}
            onClear={() => { setSearchInput(''); setSearch(''); setPage(1); }} />
          <select aria-label={zh ? '按状态筛选' : 'Filter by state'} value={state} onChange={(e) => { setState(e.target.value); setPage(1); }}
            className="rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)]">
            {stateOptions.map((option) => <option key={option.value || 'all'} value={option.value}>{option.label}</option>)}
          </select>
          <span className="text-xs text-[var(--ui-fg-muted)]">{zh ? `共 ${data?.total ?? 0} 条 · 每 60 秒刷新` : `${data?.total ?? 0} total · refreshes every 60 s`}</span>
        </ListToolbar>

        {stale && <StaleNotice zh={zh} onRetry={() => void reload()} />}
        {phase === 'loading' && <LoadingState zh={zh} />}
        {phase !== 'loading' && phase !== 'ready' && <FailureState failure={phase} zh={zh} onRetry={() => void reload()} />}
        {phase === 'ready' && rows.length === 0 && (
          <EmptyState className="m-4" icon={isCheck ? ClipboardCheck : Rocket}
            title={scope === 'todo' ? (zh ? '没有待你处理的单据' : 'Nothing waiting for you') : (zh ? '没有符合条件的单据' : 'No matching requests')}
            description={scope === 'todo'
              ? (zh ? '只有轮到你所在责任组的步骤才会出现在这里。' : 'Only steps owned by your groups appear here.')
              : (zh ? '可调整状态筛选或搜索条件。' : 'Adjust the filters.')}
            action={canCreate && isCheck ? <ActionButton variant="primary" icon={Plus} onClick={() => setCreating(true)}>{zh ? '新建资源核查' : 'New check'}</ActionButton> : undefined} />
        )}
        {phase === 'ready' && rows.length > 0 && (
          <div className="overflow-x-auto">
            <DataTable unstyled className="nx-data-table min-w-[980px] text-[13px]"
              exportConfig={{ filename: isCheck ? 'resource-checks' : 'activations', language: zh ? 'zh' : 'en', disabled: rows.length === 0 }}>
              <thead className="sticky top-0 z-10 border-b border-[var(--ui-border)] bg-[var(--ui-surface-muted)]">
                <tr className="text-xs text-[var(--ui-fg-muted)]">
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '单据' : 'Request'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '客户 · 业务' : 'Customer · service'}</th>
                  <th className="px-4 py-3 text-center font-semibold">{zh ? '状态' : 'State'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '当前处理' : 'Current handling'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{isCheck ? (zh ? '核查结论' : 'Result') : (zh ? '来源核查' : 'Source check')}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '更新时间' : 'Updated'}</th>
                  <TableActionHeader className="px-4 py-3 text-center font-semibold">{zh ? '操作' : 'Actions'}</TableActionHeader>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ui-border)]">
                {rows.map((row) => (
                  <tr key={row.id} onClick={() => setOpenId(row.id)} className="cursor-pointer transition-colors hover:bg-[var(--ui-surface-muted)]">
                    <td className="max-w-[340px] px-4 py-3">
                      <button type="button" className="block max-w-full truncate text-left font-medium text-[var(--ui-fg)] hover:text-[var(--ui-accent)]" title={row.title}
                        onClick={(e) => { e.stopPropagation(); setOpenId(row.id); }}>{row.title}</button>
                      <span className="mt-1 flex flex-wrap gap-x-2 text-[11px] text-[var(--ui-fg-muted)]">
                        <span className="font-mono font-semibold">{row.request_number}</span>
                        <span>{zh ? `申请人：${row.requester_username || '—'}` : `By ${row.requester_username || '—'}`}</span>
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <div className="max-w-[220px] truncate font-medium" title={row.customer_name}>{row.customer_name || '—'}</div>
                      <div className="mt-1 text-xs text-[var(--ui-fg-muted)]">
                        {businessTypeLabel(row.business_type, zh)} · {formatBandwidth(row.bandwidth_down_bps, zh)}
                        {row.expected_activation_date ? ` · ${zh ? '期望' : 'by'} ${formatDate(row.expected_activation_date)}` : ''}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-center"><StatusBadge tone={workflowTone(row.workflow_state)} dot>{workflowStateLabel(row.workflow_state, zh)}</StatusBadge></td>
                    <td className="px-4 py-3">
                      {row.current_step ? (
                        <>
                          <div className="max-w-[200px] truncate font-medium" title={row.current_group_name || ''}>{row.current_group_name || stepLabel(row.current_step, zh)}</div>
                          <div className="mt-1 text-xs text-[var(--ui-fg-muted)]">
                            {stepLabel(row.current_step, zh)} · {row.assignee_name ? (zh ? `${row.assignee_name} 处理中` : `${row.assignee_name}`) : (zh ? '待认领' : 'Unclaimed')}
                          </div>
                        </>
                      ) : <span className="text-xs text-[var(--ui-fg-muted)]">—</span>}
                    </td>
                    <td className="px-4 py-3">
                      {isCheck
                        ? (row.check_state && row.check_state !== 'not_approved'
                          ? <><StatusBadge tone={checkTone(row.check_state)}>{checkStateLabel(row.check_state, zh)}</StatusBadge>
                            {row.valid_until && <div className="mt-1 text-xs text-[var(--ui-fg-muted)]">{zh ? '有效期至 ' : 'Until '}{formatDate(row.valid_until)}</div>}</>
                          : <span className="text-xs text-[var(--ui-fg-muted)]">{zh ? '尚未审核' : 'Pending'}</span>)
                        : <span className="font-mono text-xs">{row.source_check_number || '—'}</span>}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-[var(--ui-fg-muted)]">{formatDateTime(row.updated_at)}</td>
                    <TableActionCell className="px-4 py-3 text-center">
                      <ActionIconGroup label={zh ? '单据操作' : 'Actions'}>
                        <ActionIconButton icon={Eye} label={zh ? `查看 ${row.request_number}` : `View ${row.request_number}`} onClick={(e) => { e.stopPropagation(); setOpenId(row.id); }} />
                      </ActionIconGroup>
                    </TableActionCell>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          </div>
        )}
        <div className="border-t border-[var(--ui-border)]">
          <Pagination currentPage={page} itemsPerPage={pageSize} totalItems={data?.total || 0} onPageChange={setPage}
            onItemsPerPageChange={(size) => { setPageSize(size); setPage(1); }} language={language} alwaysVisible />
        </div>
      </div>

      {openId && <RequestDetailDialog requestId={openId} language={language} onClose={() => setOpenId(null)} onChanged={() => void reload()} onOpenRequest={setOpenId} />}
      {creating && (
        <ResourceCheckDialog language={language} onClose={() => setCreating(false)}
          onCreated={(id, number) => {
            setCreating(false);
            setScope('mine');
            void reload();
            onToast?.(zh ? `已提交资源核查 ${number}` : `Resource check ${number} submitted`);
            setOpenId(id);
          }} />
      )}
    </PageShell>
  );
};

export default RequestListPage;
