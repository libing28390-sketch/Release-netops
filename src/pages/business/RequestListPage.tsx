/** List page for resource checks or activations (todo / mine / all), with detail dialog. */
import React, { useCallback, useState } from 'react';
import { ClipboardCheck, Eye, Plus, RefreshCw, Rocket, Search } from 'lucide-react';
import { DataTable } from '../../components/DataTable';
import Pagination from '../../components/Pagination';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { EmptyState } from '../../components/ui/EmptyState';
import { PageHeader } from '../../components/ui/PageHeader';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { TableActionCell, TableActionHeader } from '../../components/ui/TableActionColumn';
import { ListSearchInput, ListToolbar } from '../../components/ui/TableListControls';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { useIsMobile } from '../../hooks/useIsMobile';
import { formatBandwidth } from '../../domain/businessProfile';
import { businessApi, type BusinessKind, type BusinessRequestRow, type RequestScope } from './api';
import { FailureState, LoadingState, PageShell, ScopeTabs, StaleNotice, usePagedList } from './components';
import { STEP_LABELS, businessTypeLabel, checkStateLabel, checkTone, formatDate, formatDateTime, stepLabel, stepStateLabel, workflowStateLabel, workflowTone } from './labels';
import RequestDetailDialog from './RequestDetailDialog';
import ResourceCheckDialog from './ResourceCheckDialog';

const STEPS_BY_KIND: Record<BusinessKind, string[]> = {
  resource_check: ['network_check', 'engineering_check', 'leader_approval'],
  activation: ['commercial_review', 'engineering_build', 'network_config', 'acceptance', 'commercial_archive'],
};

interface Props { language: string; kind: BusinessKind; canCreate?: boolean; defaultScope?: RequestScope; onOpenChecks?: () => void; onToast?: (message: string) => void;}

export const RequestListPage: React.FC<Props> = ({ language, kind, canCreate = false, defaultScope, onOpenChecks, onToast }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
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
  const filtered = state !== 'open' || Boolean(search);
  const resetFilters = () => { setSearchInput(''); setSearch(''); setState('open'); setPage(1); };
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
          ? (zh ? '查看当前责任组与核查结论。审核通过后，在有效期内发起开通。' : 'Track the current owner and outcome. Start activation while the approval is valid.')
          : (zh ? '从已通过的核查发起，跟进施工、验收和归档。' : 'Track approved requests through build, acceptance and archiving.')}
        info={STEPS_BY_KIND[kind].map(key => stepLabel(key, zh)).join(' → ')}
        infoLabel={zh ? '查看处理流程' : 'View workflow'}
        actions={(
          <>
            <ActionButton icon={RefreshCw} iconClassName={phase === 'loading' ? 'animate-spin motion-reduce:animate-none' : undefined} onClick={() => void reload()}>{zh ? '刷新' : 'Refresh'}</ActionButton>
            {canCreate && isCheck && <ActionButton variant="primary" icon={Plus} onClick={() => setCreating(true)}>{zh ? '新建资源核查' : 'New check'}</ActionButton>}
          </>
        )}
      />
      <div className="@container overflow-hidden rounded-xl border border-line bg-surface">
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
          <ListSearchInput language={language} value={searchInput} className="w-full min-w-0! sm:flex-1 sm:basis-60"
            aria-label={zh ? '搜索编号、标题或客户' : 'Search number, title or customer'} placeholder={zh ? '搜索编号、标题或客户' : 'Search number, title or customer'}
            onChange={(event) => setSearchInput(event.target.value)}
            onKeyDown={(event) => { if (event.key === 'Enter' && !event.nativeEvent.isComposing) applySearch(); }}
            onClear={() => { setSearchInput(''); setSearch(''); setPage(1); }} />
          <ActionButton icon={Search} className="min-h-[44px] sm:min-h-0" onClick={applySearch}>{zh ? '搜索' : 'Search'}</ActionButton>
          <select aria-label={zh ? '按状态筛选' : 'Filter by state'} value={state} onChange={(e) => { setState(e.target.value); setPage(1); }}
            className="min-h-[44px] w-full rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)] sm:min-h-0 sm:w-auto">
            {stateOptions.map((option) => <option key={option.value || 'all'} value={option.value}>{option.label}</option>)}
          </select>
          {filtered && <ActionButton className="min-h-[44px] sm:min-h-0" onClick={resetFilters}>{zh ? '重置筛选' : 'Reset filters'}</ActionButton>}
          {phase === 'ready' && data && !stale && (
            <span role="status" className="ml-auto text-xs tabular-nums text-fg-muted">
              {zh ? `共 ${data.total} 条 · 每 60 秒刷新` : `${data.total} total · refreshes every 60 s`}
            </span>
          )}
        </ListToolbar>
        {phase === 'ready' && stale && <StaleNotice zh={zh} onRetry={() => void reload()} />}
        {phase === 'loading' && <LoadingState zh={zh} />}
        {phase !== 'loading' && phase !== 'ready' && <FailureState failure={phase} zh={zh} onRetry={() => void reload()} />}
        {phase === 'ready' && !stale && rows.length === 0 && (
          <EmptyState className="m-4" icon={isCheck ? ClipboardCheck : Rocket}
            title={!filtered && scope === 'todo' ? (zh ? '没有待你处理的单据' : 'Nothing waiting for you') : (zh ? '没有符合条件的单据' : 'No matching requests')}
            description={filtered
              ? (zh ? '换个关键词，或重置筛选查看进行中的单据。' : 'Try another keyword or reset filters to see open requests.')
              : scope === 'todo'
              ? (zh ? '只有轮到你所在责任组的步骤才会出现在这里。' : 'Only steps owned by your groups appear here.')
              : (zh ? '切换到全部状态查看已结束的单据。' : 'Select All states to include closed requests.')}
            action={!filtered ? (
              <div className="flex flex-wrap items-center justify-center gap-2">
                <ActionButton onClick={() => { setState(''); setPage(1); }}>{zh ? '查看全部状态' : 'Show all states'}</ActionButton>
                {!isCheck && onOpenChecks && <ActionButton variant="primary" icon={ClipboardCheck} onClick={onOpenChecks}>{zh ? '前往资源核查' : 'Go to resource checks'}</ActionButton>}
              </div>
            ) : undefined} />
        )}
        {phase === 'ready' && rows.length > 0 && isMobile && (
          <MobileCardList className="p-3">
            {rows.map((row) => (
              <MobileCard
                key={row.id}
                onClick={() => setOpenId(row.id)}
                title={row.title}
                subtitle={(
                  <span className="inline-flex flex-wrap gap-x-2 gap-y-0.5 text-[11px]">
                    <span className="break-all font-mono font-semibold">{row.request_number}</span>
                    <span>{zh ? `申请人：${row.requester_username || '—'}` : `By ${row.requester_username || '—'}`}</span>
                  </span>
                )}
                badge={<StatusBadge tone={workflowTone(row.workflow_state)} dot>{workflowStateLabel(row.workflow_state, zh)}</StatusBadge>}
                actions={(
                  <ActionButton
                    size="sm"
                    icon={Eye}
                    className="min-h-[44px]"
                    aria-label={zh ? `查看 ${row.request_number}` : `View ${row.request_number}`}
                    onClick={(e) => { e.stopPropagation(); setOpenId(row.id); }}
                  >
                    {zh ? '查看详情' : 'View'}
                  </ActionButton>
                )}
              >
                <MobileCardField label={zh ? '客户' : 'Customer'} value={row.customer_name || '—'} />
                <MobileCardField
                  label={zh ? '业务' : 'Service'}
                  value={`${businessTypeLabel(row.business_type, zh)} · ${formatBandwidth(row.bandwidth_down_bps, zh)}${row.expected_activation_date ? ` · ${zh ? '期望' : 'by'} ${formatDate(row.expected_activation_date)}` : ''}`}
                />
                <MobileCardField
                  label={zh ? '当前处理' : 'Handling'}
                  value={row.current_step
                    ? [row.current_group_name || stepLabel(row.current_step, zh), row.assignee_name, row.current_step_state && stepStateLabel(row.current_step_state, zh)].filter(Boolean).join(' · ')
                    : '—'}
                />
                <MobileCardField
                  label={isCheck ? (zh ? '核查结论' : 'Result') : (zh ? '来源核查' : 'Source check')}
                  value={isCheck
                    ? (row.check_state
                      ? <span className="inline-flex flex-wrap items-center justify-end gap-1.5"><StatusBadge tone={checkTone(row.check_state)}>{checkStateLabel(row.check_state, zh)}</StatusBadge>{row.valid_until && <span className="text-[11px] text-[var(--ui-fg-muted)]">{zh ? '至 ' : 'Until '}{formatDate(row.valid_until)}</span>}</span>
                      : '—')
                    : <span className="font-mono text-xs">{row.source_check_number || '—'}</span>}
                />
                <MobileCardField label={zh ? '更新时间' : 'Updated'} value={formatDateTime(row.updated_at)} />
              </MobileCard>
            ))}
          </MobileCardList>
        )}
        {phase === 'ready' && rows.length > 0 && !isMobile && (
          <div className="overflow-x-auto">
            <DataTable unstyled aria-label={title} className="nx-data-table text-[13px] @max-[64rem]:block @max-[64rem]:min-w-0!
                @max-[64rem]:[&_thead]:block @max-[64rem]:[&_thead_tr]:block @max-[64rem]:[&_th:not(:last-child)]:sr-only
                @max-[64rem]:[&_th:last-child]:block @max-[64rem]:[&_th:last-child]:w-full! @max-[64rem]:[&_th:last-child]:py-2!
                @max-[64rem]:[&_tbody]:block @max-[64rem]:[&_tbody_tr]:grid @max-[64rem]:[&_tbody_tr]:grid-cols-[minmax(0,1fr)_auto]
                @max-[64rem]:[&_tbody_tr]:gap-y-2 @max-[64rem]:[&_tbody_tr]:p-4
                @max-[64rem]:[&_td]:col-span-2 @max-[64rem]:[&_td]:min-w-0 @max-[64rem]:[&_td]:min-h-0!
                @max-[64rem]:[&_td]:max-w-none! @max-[64rem]:[&_td]:p-0! @max-[64rem]:[&_td]:whitespace-normal!
                @max-[64rem]:[&_td:first-child]:col-span-1 @max-[64rem]:[&_td:last-child]:col-span-1 @max-[64rem]:[&_td:last-child]:col-start-2
                @max-[64rem]:[&_td:last-child]:row-start-1 @max-[64rem]:[&_td]:text-left!
                @max-[64rem]:[&_td[data-label]]:before:mr-2 @max-[64rem]:[&_td[data-label]]:before:text-xs
                @max-[64rem]:[&_td[data-label]]:before:text-fg-muted @max-[64rem]:[&_td[data-label]]:before:content-[attr(data-label)]"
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
                      <button type="button" aria-haspopup="dialog" className="block max-w-full truncate text-left font-semibold text-fg hover:text-accent focus-visible:ring-2 focus-visible:ring-accent @max-[64rem]:whitespace-normal @max-[64rem]:break-words" title={row.title}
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
                    <td data-label={zh ? '当前状态' : 'Status'} className="px-4 py-3 text-center"><StatusBadge tone={workflowTone(row.workflow_state)} dot>{workflowStateLabel(row.workflow_state, zh)}</StatusBadge></td>
                    <td className="px-4 py-3">
                      {row.current_step ? (
                        <>
                          <div className="max-w-[200px] truncate font-medium" title={row.current_group_name || ''}>{row.current_group_name || stepLabel(row.current_step, zh)}</div>
                          <div className="mt-1 text-xs text-[var(--ui-fg-muted)]">
                            {[row.assignee_name, row.current_step_state && stepStateLabel(row.current_step_state, zh)].filter(Boolean).join(' · ') || '—'}
                          </div>
                        </>
                      ) : <span className="text-xs text-[var(--ui-fg-muted)]">—</span>}
                    </td>
                    <td data-label={isCheck ? (zh ? '核查结论' : 'Result') : (zh ? '来源核查' : 'Source check')} className="px-4 py-3">
                      {isCheck
                        ? (row.check_state
                          ? <><StatusBadge tone={checkTone(row.check_state)}>{checkStateLabel(row.check_state, zh)}</StatusBadge>
                            {row.valid_until && <div className="mt-1 text-xs text-[var(--ui-fg-muted)]">{zh ? '有效期至 ' : 'Until '}{formatDate(row.valid_until)}</div>}</>
                          : <span className="text-xs text-[var(--ui-fg-muted)]">—</span>)
                        : <span className="font-mono text-xs">{row.source_check_number || '—'}</span>}
                    </td>
                    <td data-label={zh ? '更新' : 'Updated'} className="whitespace-nowrap px-4 py-3 text-xs text-[var(--ui-fg-muted)]">{formatDateTime(row.updated_at)}</td>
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
        {phase === 'ready' && data && (rows.length > 0 || page > 1) && (
          <div className="[&_.nx-table-pagination>div]:flex-wrap">
            <Pagination currentPage={page} itemsPerPage={pageSize} totalItems={data.total} onPageChange={setPage}
              onItemsPerPageChange={(size) => { setPageSize(size); setPage(1); }} language={language} alwaysVisible />
          </div>
        )}
      </div>
      {openId && <RequestDetailDialog requestId={openId} language={language} onClose={() => setOpenId(null)} onChanged={() => void reload()} onOpenRequest={setOpenId} />}
      {creating && (
        <ResourceCheckDialog language={language} onClose={() => setCreating(false)}
          onCreated={(id, number) => {
            setCreating(false);
            if (scope === 'mine' && state === 'open' && !search && page === 1) {
              void reload();
            } else {
              setScope('mine');
              setState('open');
              setSearchInput('');
              setSearch('');
              setPage(1);
            }
            onToast?.(zh ? `已提交资源核查 ${number}` : `Resource check ${number} submitted`);
            setOpenId(id);
          }} />
      )}
    </PageShell>
  );
};

export default RequestListPage;

