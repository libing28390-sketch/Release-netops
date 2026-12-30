/** Administrator: sales ownership of WAN services, assignment history and monitoring evidence sources. */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUpRight, Gauge, History, Pencil, Plus, Radar, RefreshCw, UserCheck } from 'lucide-react';
import { DataTable } from '../../components/DataTable';
import Pagination from '../../components/Pagination';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { EmptyState } from '../../components/ui/EmptyState';
import { SelectField, TextField } from '../../components/ui/FormField';
import { PageHeader } from '../../components/ui/PageHeader';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { TableActionCell, TableActionHeader } from '../../components/ui/TableActionColumn';
import { ListSearchInput, ListToolbar } from '../../components/ui/TableListControls';
import { TicketDialog } from '../../components/tickets/TicketUI';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { useIsMobile } from '../../hooks/useIsMobile';
import { formatBandwidth } from '../../domain/businessProfile';
import { businessApi, type AssignmentHistoryRow, type EvidenceSourceRow, type SalesOption, type ServiceChangeRow, type ServiceOwnerRow } from './api';
import { BUSINESS_DIALOG_CLASS, FailureState, InlineError, LoadingState, PageShell, Section, StaleNotice, usePagedList } from './components';
import { formatDateTime, serviceTypeLabel } from './labels';
import { useAdminSubmit, type AdminPageProps } from './adminForms';

const ownerError = (code: string | undefined, zh: boolean, onConflict?: () => void) => {
  if (code !== 'ASSIGNMENT_VERSION_CONFLICT') return undefined;
  onConflict?.();
  return zh ? '负责人已被其他人修改，已刷新，请重新操作。' : 'The owner changed meanwhile; reloaded.';
};

const BusinessOwnershipPage: React.FC<AdminPageProps> = ({ language, showToast }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [owner, setOwner] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [options, setOptions] = useState<SalesOption[]>([]);
  const [optionsError, setOptionsError] = useState<string>('');
  const [editing, setEditing] = useState<ServiceOwnerRow | null>(null);
  const [viewing, setViewing] = useState<ServiceOwnerRow | null>(null);
  const optionsSeq = useRef(0);
  const optionsAbort = useRef<AbortController | null>(null);
  const { data, phase, stale, reload } = usePagedList<ServiceOwnerRow>(
    (signal) => businessApi.services({ search, owner, page, page_size: pageSize }, signal),
    [search, owner, page, pageSize],
  );
  const loadSalesOptions = useCallback(async () => {
    const seq = ++optionsSeq.current;
    optionsAbort.current?.abort();
    const controller = new AbortController();
    optionsAbort.current = controller;
    setOptionsError('');
    try {
      const body = await businessApi.salesOptions(controller.signal);
      if (seq !== optionsSeq.current || controller.signal.aborted) return;
      setOptions(body.items);
    } catch (error) {
      if (seq !== optionsSeq.current || controller.signal.aborted || (error as { name?: string })?.name === 'AbortError') return;
      setOptions([]);
      setOptionsError(error instanceof Error ? error.message : (zh ? '销售人员列表加载失败' : 'Failed to load sales accounts'));
    }
  }, [zh]);
  useEffect(() => {
    void loadSalesOptions();
    return () => { optionsSeq.current += 1; optionsAbort.current?.abort(); };
  }, [loadSalesOptions]);
  const rows = data?.items || [];
  useEffect(() => {
    if (phase === 'ready' && !stale && data && rows.length === 0 && page > 1) {
      setPage(Math.min(page - 1, Math.max(1, Math.ceil((data.total || 0) / pageSize))));
    }
  }, [data, page, pageSize, phase, rows.length, stale]);
  return (
    <PageShell label={zh ? '业务归属' : 'Business ownership'}>
      <PageHeader
        title={zh ? '业务归属' : 'Business ownership'}
        description={zh ? '为每条专线业务指定负责销售；销售只能看到自己负责的业务。分配、转交、解除都需要填写原因并留痕。' : 'Assign a sales owner per service; every change needs a reason and is kept in history.'}
        actions={<ActionButton icon={RefreshCw} onClick={() => void reload()}>{zh ? '刷新' : 'Refresh'}</ActionButton>}
      />
      <div className="overflow-hidden rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] shadow-sm">
        <ListToolbar className="p-3 sm:p-4">
          <ListSearchInput language={language} value={searchInput} className="w-full min-w-0 sm:min-w-[260px] sm:flex-1"
            aria-label={zh ? '搜索业务编号、名称、客户或销售' : 'Search'} placeholder={zh ? '业务编号 / 名称 / 客户 / 销售' : 'Code / name / customer / sales'}
            onChange={(e) => setSearchInput(e.target.value)} onSearch={() => { setPage(1); setSearch(searchInput.trim()); }}
            onClear={() => { setSearchInput(''); setSearch(''); setPage(1); }} />
          <select aria-label={zh ? '归属状态' : 'Ownership'} value={owner} onChange={(e) => { setOwner(e.target.value); setPage(1); }}
            className="min-h-[44px] w-full rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)] sm:min-h-0 sm:w-auto">
            <option value="">{zh ? '全部归属' : 'All'}</option>
            <option value="assigned">{zh ? '已分配' : 'Assigned'}</option>
            <option value="unassigned">{zh ? '未分配' : 'Unassigned'}</option>
          </select>
          <span className="text-xs text-[var(--ui-fg-muted)]">{zh ? `共 ${data?.total ?? 0} 条` : `${data?.total ?? 0} total`}</span>
        </ListToolbar>
        {optionsError && (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ui-danger)] bg-[var(--ui-danger-subtle)] px-4 py-2 text-xs text-[var(--ui-danger)]">
            <span>{zh ? `销售账号列表加载失败：${optionsError}` : `Failed to load sales accounts: ${optionsError}`}</span>
            <ActionButton size="sm" onClick={() => void loadSalesOptions()}>{zh ? '重试' : 'Retry'}</ActionButton>
          </div>
        )}
        {stale && <StaleNotice zh={zh} onRetry={() => void reload()} />}
        {phase === 'loading' && <LoadingState zh={zh} />}
        {phase !== 'loading' && phase !== 'ready' && <FailureState failure={phase} zh={zh} onRetry={() => void reload()} />}
        {phase === 'ready' && rows.length === 0 && <EmptyState className="m-4" icon={UserCheck} title={zh ? '没有符合条件的业务' : 'No services'} description={zh ? '专线业务在专线中心维护，或在开通实施归档后自动生成。' : 'Services come from the WAN center or from archived activations.'} />}
        {phase === 'ready' && rows.length > 0 && isMobile && (
          <MobileCardList className="p-3">
            {rows.map((row) => (
              <MobileCard
                key={row.id}
                title={row.name}
                subtitle={<span className="font-mono text-[11px]">{row.service_code} · {serviceTypeLabel(row.service_type, zh)}</span>}
                badge={row.sales_user_id
                  ? (row.sales_status !== 'active'
                    ? <StatusBadge tone="danger">{zh ? '账号已停用，需转交' : 'Disabled — hand over'}</StatusBadge>
                    : <StatusBadge tone="success">{zh ? '已分配' : 'Assigned'}</StatusBadge>)
                  : <StatusBadge tone="warning">{zh ? '未分配' : 'Unassigned'}</StatusBadge>}
                actions={(
                  <>
                    <ActionButton
                      size="sm"
                      icon={Pencil}
                      className="min-h-[44px]"
                      aria-label={row.sales_user_id ? (zh ? `转交或解除 ${row.service_code}` : 'Transfer / clear') : (zh ? `分配 ${row.service_code}` : 'Assign')}
                      onClick={() => setEditing(row)}
                    >
                      {row.sales_user_id ? (zh ? '转交/解除' : 'Transfer') : (zh ? '分配' : 'Assign')}
                    </ActionButton>
                    <ActionButton
                      size="sm"
                      icon={History}
                      className="min-h-[44px]"
                      aria-label={zh ? `归属历史与监控来源 ${row.service_code}` : 'History & sources'}
                      onClick={() => setViewing(row)}
                    >
                      {zh ? '历史与来源' : 'History'}
                    </ActionButton>
                  </>
                )}
              >
                <MobileCardField label={zh ? '客户' : 'Customer'} value={row.customer_name || (zh ? '未关联' : 'Not linked')} />
                <MobileCardField label={zh ? '负责销售' : 'Sales owner'} value={row.sales_user_id ? (row.sales_name || '—') : (zh ? '未分配' : 'Unassigned')} />
                <MobileCardField label={zh ? '分配时间' : 'Assigned'} value={formatDateTime(row.assigned_at)} />
              </MobileCard>
            ))}
          </MobileCardList>
        )}
        {phase === 'ready' && rows.length > 0 && !isMobile && (
          <div className="overflow-x-auto">
            <DataTable unstyled className="nx-data-table min-w-[900px] text-[13px]" exportConfig={{ filename: 'business-ownership', language: zh ? 'zh' : 'en' }}>
              <thead className="sticky top-0 z-10 border-b border-[var(--ui-border)] bg-[var(--ui-surface-muted)]">
                <tr className="text-xs text-[var(--ui-fg-muted)]">
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '业务' : 'Service'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '类型' : 'Type'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '客户' : 'Customer'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '负责销售' : 'Sales owner'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '分配时间' : 'Assigned'}</th>
                  <TableActionHeader className="px-4 py-3 text-center font-semibold">{zh ? '操作' : 'Actions'}</TableActionHeader>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ui-border)]">
                {rows.map((row) => (
                  <tr key={row.id} className="transition-colors hover:bg-[var(--ui-surface-muted)]">
                    <td className="px-4 py-3">
                      <div className="font-medium">{row.name}</div>
                      <div className="mt-0.5 font-mono text-[11px] text-[var(--ui-fg-muted)]">{row.service_code}</div>
                    </td>
                    <td className="px-4 py-3">{serviceTypeLabel(row.service_type, zh)}</td>
                    <td className="px-4 py-3">{row.customer_name || <span className="text-[var(--ui-fg-muted)]">{zh ? '未关联' : 'Not linked'}</span>}</td>
                    <td className="px-4 py-3">
                      {row.sales_user_id
                        ? <span className="inline-flex items-center gap-2">{row.sales_name}{row.sales_status !== 'active' && <StatusBadge tone="danger">{zh ? '账号已停用，需转交' : 'Disabled — hand over'}</StatusBadge>}</span>
                        : <StatusBadge tone="warning">{zh ? '未分配' : 'Unassigned'}</StatusBadge>}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-[var(--ui-fg-muted)]">{formatDateTime(row.assigned_at)}</td>
                    <TableActionCell className="px-4 py-3 text-center">
                      <ActionIconGroup label={zh ? '业务操作' : 'Actions'}>
                        <ActionIconButton icon={Pencil} label={row.sales_user_id ? (zh ? `转交或解除 ${row.service_code}` : 'Transfer / clear') : (zh ? `分配 ${row.service_code}` : 'Assign')} onClick={() => setEditing(row)} />
                        <ActionIconButton icon={History} label={zh ? `归属历史与监控来源 ${row.service_code}` : 'History & sources'} onClick={() => setViewing(row)} />
                      </ActionIconGroup>
                    </TableActionCell>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          </div>
        )}
        {phase === 'ready' && data && (rows.length > 0 || page > 1) && (
          <div className="border-t border-[var(--ui-border)]">
            <Pagination currentPage={page} itemsPerPage={pageSize} totalItems={data.total} onPageChange={setPage}
              onItemsPerPageChange={(size) => { setPageSize(size); setPage(1); }} language={language} alwaysVisible />
          </div>
        )}
      </div>
      {editing && (
        <AssignDialog key={editing.id} row={editing} options={options} optionsError={optionsError} onRetryOptions={() => void loadSalesOptions()} language={language} onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); showToast(zh ? '负责人已更新' : 'Owner updated', 'success'); void reload(); }}
          onConflict={() => void reload()} />
      )}
      {viewing && <ServiceInfoDialog row={viewing} language={language} onClose={() => setViewing(null)} showToast={showToast} />}
    </PageShell>
  );
};

const AssignDialog: React.FC<{
  row: ServiceOwnerRow; options: SalesOption[]; optionsError?: string; onRetryOptions?: () => void; language: string; onClose: () => void; onSaved: () => void; onConflict: () => void;
}> = ({ row, options, optionsError, onRetryOptions, language, onClose, onSaved, onConflict }) => {
  const zh = language === 'zh';
  const [target, setTarget] = useState(row.sales_user_id || '');
  const [reason, setReason] = useState('');
  const unchanged = target === (row.sales_user_id || '');
  const { busy, error, submit: save } = useAdminSubmit(
    !reason.trim() && (zh ? '请填写原因。' : 'A reason is required.'),
    async () => {
      await businessApi.assign(row.id, { sales_user_id: target || null, expected_assignment_id: row.assignment_id || null, reason: reason.trim() });
      onSaved();
    },
    (code) => ownerError(code, zh, onConflict),
  );
  const selectOptions = useMemo(() => {
    const base = options.map((o) => ({ value: o.id, label: o.display_name }));
    if (row.sales_user_id && !options.some((o) => o.id === row.sales_user_id)) {
      base.unshift({
        value: row.sales_user_id,
        label: `${row.sales_name || row.sales_user_id}${zh ? '（已停用）' : ' (inactive)'}`,
      });
    }
    return base;
  }, [options, row.sales_name, row.sales_user_id, zh]);
  return (
    <TicketDialog title={row.sales_user_id ? (zh ? '转交或解除负责销售' : 'Transfer or clear owner') : (zh ? '分配负责销售' : 'Assign owner')}
      description={`${row.service_code} · ${row.name}`} onClose={onClose} closeDisabled={busy} language={language} widthClassName="max-w-lg" className={BUSINESS_DIALOG_CLASS} bodyClassName="space-y-4"
      actions={<><ActionButton onClick={onClose} disabled={busy}>{zh ? '取消' : 'Cancel'}</ActionButton><ActionButton variant="primary" disabled={busy || unchanged || !reason.trim()} onClick={() => void save()}>{zh ? '保存' : 'Save'}</ActionButton></>}>
      <SelectField label={zh ? '负责销售' : 'Sales owner'} value={target} onChange={setTarget} language={zh ? 'zh' : 'en'} disabled={busy}
        placeholder={zh ? '（解除，不分配）' : '(clear)'} options={selectOptions}
        helperText={!optionsError && options.length === 0 ? (zh ? '还没有可用的销售账号：请在用户管理中新建账号类型为“销售人员”的用户。' : 'No sales accounts yet; create one in Users.') : undefined}
        helperTone={!optionsError && options.length === 0 ? 'warning' : 'neutral'} />
      {optionsError && (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--ui-danger)] bg-[var(--ui-danger-subtle)] px-3 py-2 text-xs text-[var(--ui-danger)]">
          <span>{zh ? `销售账号加载失败：${optionsError}` : `Failed to load sales accounts: ${optionsError}`}</span>
          {onRetryOptions && <ActionButton size="sm" onClick={onRetryOptions}>{zh ? '重试' : 'Retry'}</ActionButton>}
        </div>
      )}
      <TextField label={zh ? '原因（必填）' : 'Reason (required)'} value={reason} onChange={setReason} multiline rows={2} disabled={busy} />
      {error && <InlineError message={error} />}
    </TicketDialog>
  );
};

const PATH_SCOPES: Record<string, [string, string]> = { ce_pe: ['CE–PE 接入段', 'CE–PE access'], ce_ce: ['CE–CE 端到端', 'CE–CE'], end_to_end: ['端到端', 'End to end'], };
const CHANGE_TYPE_LABELS: Record<string, [string, string, 'accent' | 'success' | 'warning' | 'danger' | 'neutral']> = {
  activation: ['首次开通', 'Activation', 'success'],
  upgrade: ['升速扩容', 'Upgrade', 'accent'],
  downgrade: ['降速调整', 'Downgrade', 'warning'],
  relocate: ['线路改址', 'Relocate', 'accent'],
  suspend: ['停机保号', 'Suspend', 'warning'],
  resume: ['恢复开通', 'Resume', 'success'],
  retire: ['拆机退租', 'Retire', 'danger'],
  other: ['其他变更', 'Other', 'neutral'],
};
const BW_QUICK = ['50', '100', '200', '500', '1000', '10000'] as const;

const ServiceInfoDialog: React.FC<{ row: ServiceOwnerRow; language: string; onClose: () => void; showToast: AdminPageProps['showToast'] }> = ({ row, language, onClose, showToast }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const [history, setHistory] = useState<AssignmentHistoryRow[] | null>(null);
  const [sources, setSources] = useState<EvidenceSourceRow[] | null>(null);
  const [changes, setChanges] = useState<ServiceChangeRow[]>([]);
  const [changesError, setChangesError] = useState('');
  const [showChangeForm, setShowChangeForm] = useState(false);
  const [changeForm, setChangeForm] = useState({ change_type: 'upgrade', down: '200', up: '200', effective_date: new Date().toISOString().slice(0, 10), ticket_ref: '', reason: '' });
  const [failed, setFailed] = useState(false);
  const [form, setForm] = useState({ source_kind: 'line_probe', source_ref: '', path_scope: 'ce_pe', direction: 'round_trip', freshness: '300' });
  const loadSeq = useRef(0);
  const loadAbort = useRef<AbortController | null>(null);
  const load = useCallback(async () => {
    const seq = ++loadSeq.current;
    loadAbort.current?.abort();
    const controller = new AbortController();
    loadAbort.current = controller;
    try {
      const [h, s] = await Promise.all([
        businessApi.assignmentHistory(row.id, controller.signal),
        businessApi.evidenceSources(row.id, controller.signal),
      ]);
      if (seq !== loadSeq.current || controller.signal.aborted) return;
      setHistory(h.items);
      setSources(s.items);
      setFailed(false);
      setChangesError('');
      businessApi.serviceChanges(row.id, controller.signal)
        .then((c) => {
          if (seq !== loadSeq.current || controller.signal.aborted) return;
          setChanges(c.items || []);
          setChangesError('');
        })
        .catch((err: unknown) => {
          if (seq !== loadSeq.current || controller.signal.aborted || (err as { name?: string })?.name === 'AbortError') return;
          setChanges([]);
          setChangesError(err instanceof Error ? err.message : (zh ? '变更履历加载失败' : 'Failed to load change history'));
        });
    } catch (err) {
      if (seq !== loadSeq.current || controller.signal.aborted || (err as { name?: string })?.name === 'AbortError') return;
      setFailed(true);
    }
  }, [row.id, zh]);
  useEffect(() => {
    void load();
    return () => {
      loadSeq.current += 1;
      loadAbort.current?.abort();
    };
  }, [load]);
  const validateChangeForm = (): string | false => {
    if (!changeForm.reason.trim()) return zh ? '请填写变更原因。' : 'Reason is required.';
    const isBw = changeForm.change_type === 'activation' || changeForm.change_type === 'upgrade' || changeForm.change_type === 'downgrade';
    if (isBw) {
      for (const [label, raw] of [[zh ? '下行带宽' : 'Downstream', changeForm.down], [zh ? '上行带宽' : 'Upstream', changeForm.up]] as const) {
        if (!raw.trim()) continue;
        const bps = Math.round(Number(raw) * 1_000_000);
        if (!Number.isFinite(bps) || bps <= 0 || bps > 400_000_000_000) {
          return zh ? `${label}必须是 1 bps 至 400 Gbps 之间的有效数字。` : `${label} must be between 1 bps and 400 Gbps.`;
        }
      }
    }
    return false;
  };
  const { busy: changeBusy, error: changeError, submit: submitChange } = useAdminSubmit(
    validateChangeForm(),
    async () => {
      const isBwChange = changeForm.change_type === 'activation' || changeForm.change_type === 'upgrade' || changeForm.change_type === 'downgrade';
      const downBps = isBwChange && changeForm.down.trim() ? Math.round(Number(changeForm.down) * 1_000_000) : null;
      const upBps = isBwChange && changeForm.up.trim() ? Math.round(Number(changeForm.up) * 1_000_000) : null;
      await businessApi.addServiceChange(row.id, {
        change_type: changeForm.change_type,
        after_down_bps: downBps,
        after_up_bps: upBps,
        effective_date: changeForm.effective_date.trim(),
        ticket_ref: changeForm.ticket_ref.trim(),
        reason: changeForm.reason.trim(),
      });
      showToast(zh ? '已记录专线变更履历' : 'Service change recorded', 'success');
      setChangeForm((f) => ({ ...f, reason: '', ticket_ref: '' }));
      setShowChangeForm(false);
      await load();
    },
    () => undefined,
  );
  const freshnessNum = Number(form.freshness);
  const validateSourceForm = !form.source_ref.trim()
    ? (zh ? '请填写来源编号。' : 'Source reference is required.')
    : (!Number.isInteger(freshnessNum) || freshnessNum < 30 || freshnessNum > 86400)
      ? (zh ? '有效期必须是 30 到 86400 之间的整数秒。' : 'Freshness must be an integer between 30 and 86400 seconds.')
      : false;
  const { busy, error, submit: register } = useAdminSubmit(
    validateSourceForm,
    async () => {
      await businessApi.addEvidenceSource(row.id, { source_kind: form.source_kind, source_ref: form.source_ref.trim(), path_scope: form.path_scope, direction: form.direction, freshness_window_sec: freshnessNum });
      showToast(zh ? '已登记监控来源' : 'Source registered', 'success');
      setForm((f) => ({ ...f, source_ref: '' }));
      await load();
    },
    () => undefined,
  );
  return (
    <TicketDialog title={`${row.service_code} · ${row.name}`} description={zh ? '生命周期变更履历、归属历史与监控数据来源' : 'Lifecycle change history, ownership and monitoring sources'}
      onClose={onClose} closeDisabled={busy || changeBusy} language={language} widthClassName="max-w-4xl" className={BUSINESS_DIALOG_CLASS} bodyClassName="space-y-4">
      {failed && <FailureState failure="error" zh={zh} onRetry={() => void load()} />}
      {!failed && !history && <LoadingState zh={zh} />}
      {history && (
        <Section
          title={zh ? '带宽与生命周期变更履历' : 'Bandwidth & lifecycle change history'}
          icon={Gauge}
          actions={<ActionButton size="sm" variant={showChangeForm ? 'default' : 'primary'} icon={Plus} onClick={() => setShowChangeForm((v) => !v)}>{showChangeForm ? (zh ? '收起表单' : 'Hide form') : (zh ? '登记升降速 / 变更' : 'Record change')}</ActionButton>}
        >
          {showChangeForm && (
            <div className="mb-4 grid grid-cols-1 gap-3 rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface-muted)]/30 p-3.5 sm:grid-cols-2">
              <SelectField label={zh ? '变更类型' : 'Change type'} value={changeForm.change_type} onChange={(v) => setChangeForm({ ...changeForm, change_type: v })} language={zh ? 'zh' : 'en'} disabled={changeBusy}
                options={Object.entries(CHANGE_TYPE_LABELS).map(([value, [zhL, enL]]) => ({ value, label: zh ? zhL : enL }))} />
              <div>
                <label className="mb-1 block text-xs font-medium text-[var(--ui-fg-muted)]">{zh ? '生效日期' : 'Effective date'}</label>
                <input
                  type="date"
                  value={changeForm.effective_date}
                  disabled={changeBusy}
                  onChange={(e) => setChangeForm({ ...changeForm, effective_date: e.target.value })}
                  className="min-h-[44px] w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 text-xs text-[var(--ui-fg)] outline-none focus:border-[var(--ui-accent)] sm:min-h-[38px]"
                />
              </div>
              {(changeForm.change_type === 'activation' || changeForm.change_type === 'upgrade' || changeForm.change_type === 'downgrade') && (
                <>
                  <div className="flex flex-wrap items-center gap-1.5 sm:col-span-2">
                    <span className="text-[11px] text-[var(--ui-fg-muted)]">{zh ? '目标对称带宽快捷选择：' : 'Target bandwidth:'}</span>
                    {BW_QUICK.map((mbps) => (
                      <button key={mbps} type="button" disabled={changeBusy}
                        onClick={() => setChangeForm((cur) => ({ ...cur, down: mbps, up: mbps }))}
                        className={`rounded-full border px-2.5 py-1 text-[11px] font-medium sm:py-0.5 ${changeForm.down === mbps && changeForm.up === mbps ? 'border-[var(--ui-accent)] bg-[var(--ui-accent-subtle)] text-[var(--ui-accent)]' : 'border-[var(--ui-border)] bg-[var(--ui-surface)] text-[var(--ui-fg-muted)] hover:text-[var(--ui-fg)]'}`}>
                        {Number(mbps) >= 1000 ? `${Number(mbps) / 1000}G` : `${mbps}M`}
                      </button>
                    ))}
                  </div>
                  <TextField label={zh ? '变更后下行 (Mbps)' : 'New down (Mbps)'} type="number" min={1} max={400000} value={changeForm.down} onChange={(v) => setChangeForm({ ...changeForm, down: v })} disabled={changeBusy} />
                  <TextField label={zh ? '变更后上行 (Mbps)' : 'New up (Mbps)'} type="number" min={1} max={400000} value={changeForm.up} onChange={(v) => setChangeForm({ ...changeForm, up: v })} disabled={changeBusy} />
                </>
              )}
              <TextField label={zh ? '关联工单 / 变更单号（选填）' : 'Ticket / change order ref (optional)'} value={changeForm.ticket_ref} onChange={(v) => setChangeForm({ ...changeForm, ticket_ref: v })} disabled={changeBusy} placeholder="CO-20261214-001" />
              <TextField label={zh ? '变更原因 *' : 'Reason (required)'} value={changeForm.reason} onChange={(v) => setChangeForm({ ...changeForm, reason: v })} disabled={changeBusy} placeholder={zh ? '例如：客户业务增长，由 100M 扩容至 200M' : 'e.g. Customer upgrade 100M -> 200M'} />
              {changeError && <div className="sm:col-span-2"><InlineError message={changeError} /></div>}
              <div className="flex flex-wrap justify-end gap-2 sm:col-span-2">
                <ActionButton onClick={() => setShowChangeForm(false)} disabled={changeBusy}>{zh ? '取消' : 'Cancel'}</ActionButton>
                <ActionButton variant="primary" disabled={changeBusy || !changeForm.reason.trim()} onClick={() => void submitChange()}>{zh ? '保存变更记录' : 'Save change'}</ActionButton>
              </div>
            </div>
          )}
          {changesError ? (
            <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--ui-danger)] bg-[var(--ui-danger-subtle)] px-3 py-2 text-xs text-[var(--ui-danger)]">
              <span>{zh ? `变更履历加载失败：${changesError}` : `Failed to load change history: ${changesError}`}</span>
              <ActionButton size="sm" onClick={() => void load()}>{zh ? '重试' : 'Retry'}</ActionButton>
            </div>
          ) : changes.length > 0 ? (
            <ol className="space-y-0" aria-label={zh ? '专线变更时间线' : 'Service change timeline'}>
              {changes.map((c) => {
                const [zhL, enL, tone] = CHANGE_TYPE_LABELS[c.change_type] || CHANGE_TYPE_LABELS.other;
                const hasBw = c.before_down_bps || c.after_down_bps;
                return (
                  <li key={c.id} className="relative border-l border-[var(--ui-border)] pb-3.5 pl-4 last:border-l-transparent last:pb-0">
                    <span className="absolute -left-[4.5px] top-1.5 h-2 w-2 rounded-full bg-[var(--ui-accent)]" aria-hidden="true" />
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <StatusBadge tone={tone} dot>{zh ? zhL : enL}</StatusBadge>
                      {hasBw && (
                        <span className="inline-flex items-center gap-1 rounded-md bg-[var(--ui-surface-muted)] px-2 py-0.5 font-mono text-[11px] font-semibold text-[var(--ui-fg)]">
                          {c.before_down_bps ? formatBandwidth(c.before_down_bps, zh) : (zh ? '初始' : 'Initial')}
                          <ArrowUpRight size={12} className="text-[var(--ui-accent)]" aria-hidden="true" />
                          {c.after_down_bps ? formatBandwidth(c.after_down_bps, zh) : '—'}
                        </span>
                      )}
                      {c.effective_date && <span className="text-[var(--ui-fg-muted)]">{zh ? `生效 ${c.effective_date}` : `Effective ${c.effective_date}`}</span>}
                      {c.ticket_ref && <span className="font-mono text-[11px] text-[var(--ui-fg-muted)]">#{c.ticket_ref}</span>}
                    </div>
                    <p className="mt-1 text-xs text-[var(--ui-fg)]">{c.reason}</p>
                    <p className="mt-0.5 text-[11px] text-[var(--ui-fg-muted)]">{c.actor_username} · {formatDateTime(c.created_at)}</p>
                  </li>
                );
              })}
            </ol>
          ) : (
            <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">
              {zh ? '暂无升降速或规格变更记录。点击右上角“登记升降速 / 变更”记录每次 100M→200M 扩容与调整。' : 'No bandwidth or lifecycle changes recorded yet.'}
            </p>
          )}
        </Section>
      )}
      {history && (
        <Section title={zh ? '归属历史' : 'Ownership history'} icon={History}>
          {history.length ? (
            isMobile ? (
              <MobileCardList>
                {history.map((h) => (
                  <MobileCard
                    key={h.id}
                    title={h.sales_name || h.sales_user_id}
                    badge={!h.revoked_at ? <StatusBadge tone="success">{zh ? '当前' : 'Current'}</StatusBadge> : undefined}
                  >
                    <MobileCardField label={zh ? '分配' : 'Assigned'} value={`${formatDateTime(h.assigned_at)} · ${h.assigned_by}`} />
                    <MobileCardField label={zh ? '原因' : 'Reason'} value={h.reason || '—'} />
                    {h.revoked_at && (
                      <MobileCardField label={zh ? '结束' : 'Ended'} value={`${formatDateTime(h.revoked_at)} · ${h.revoked_by || ''}${h.revoke_reason ? ` · ${h.revoke_reason}` : ''}`} />
                    )}
                  </MobileCard>
                ))}
              </MobileCardList>
            ) : (
            <div className="overflow-x-auto">
              <DataTable density="compact" className="min-w-[640px] text-[13px]">
                <thead><tr><th scope="col">{zh ? '销售' : 'Sales'}</th><th scope="col">{zh ? '分配' : 'Assigned'}</th><th scope="col">{zh ? '原因' : 'Reason'}</th><th scope="col">{zh ? '结束' : 'Ended'}</th></tr></thead>
                <tbody>
                  {history.map((h) => (
                    <tr key={h.id}>
                      <td>{h.sales_name || h.sales_user_id}{!h.revoked_at && <StatusBadge tone="success" className="ml-2">{zh ? '当前' : 'Current'}</StatusBadge>}</td>
                      <td className="whitespace-nowrap text-xs">{formatDateTime(h.assigned_at)} · {h.assigned_by}</td>
                      <td className="max-w-[260px] break-words text-xs">{h.reason || '—'}</td>
                      <td className="text-xs">{h.revoked_at ? `${formatDateTime(h.revoked_at)} · ${h.revoked_by || ''}${h.revoke_reason ? ` · ${h.revoke_reason}` : ''}` : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </DataTable>
            </div>
            )
          ) : <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '从未分配过负责销售。' : 'Never assigned.'}</p>}
        </Section>
      )}
      {sources && (
        <Section title={zh ? '监控数据来源' : 'Monitoring sources'} icon={Radar}>
          {sources.length ? (
            <ul className="divide-y divide-[var(--ui-border)]">
              {sources.map((s) => (
                <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-[var(--ui-text-body)]">
                  <span className="min-w-0 break-words"><span className="font-semibold">{s.source_kind === 'nqa' ? 'NQA' : (zh ? '线路探测' : 'Line probe')}</span> · <span className="break-all font-mono">{s.source_ref}</span> · {(PATH_SCOPES[s.path_scope] || [s.path_scope, s.path_scope])[zh ? 0 : 1]}</span>
                  <span className="flex flex-wrap items-center gap-2 text-xs text-[var(--ui-fg-muted)]">
                    {s.current && s.enabled ? <StatusBadge tone="success">{zh ? '生效' : 'Active'}</StatusBadge> : <StatusBadge>{zh ? '配置已变更，停用' : 'Stale config'}</StatusBadge>}
                    {s.approved_by} · {formatDateTime(s.approved_at)}
                  </span>
                </li>
              ))}
            </ul>
          ) : <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '未登记来源时，销售看到“监控未配置”，不会显示任何数值。' : 'Without a source, sales see “monitoring not configured”.'}</p>}
          <div className="mt-3 grid grid-cols-1 gap-3 border-t border-[var(--ui-border)] pt-3 sm:grid-cols-2">
            <SelectField label={zh ? '来源类型' : 'Kind'} value={form.source_kind} onChange={(v) => setForm({ ...form, source_kind: v })} language={zh ? 'zh' : 'en'} disabled={busy}
              options={[{ value: 'line_probe', label: zh ? '线路探测（line probe）' : 'Line probe' }, { value: 'nqa', label: 'NQA' }]} />
            <TextField label={zh ? '来源编号（探测任务/NQA 测试 ID）' : 'Source ID'} value={form.source_ref} onChange={(v) => setForm({ ...form, source_ref: v })} disabled={busy} />
            <SelectField label={zh ? '测量路径' : 'Path scope'} value={form.path_scope} onChange={(v) => setForm({ ...form, path_scope: v })} language={zh ? 'zh' : 'en'} disabled={busy}
              options={Object.entries(PATH_SCOPES).map(([value, label]) => ({ value, label: label[zh ? 0 : 1] }))} />
            <TextField label={zh ? '数据新鲜度窗口（秒）' : 'Freshness window (s)'} type="number" min={30} max={86400} value={form.freshness} onChange={(v) => setForm({ ...form, freshness: v })} disabled={busy} />
            {error && <div className="sm:col-span-2"><InlineError message={error} /></div>}
            <div className="flex justify-end sm:col-span-2"><ActionButton variant="primary" disabled={busy || !form.source_ref.trim()} onClick={() => void register()}>{zh ? '登记来源' : 'Register'}</ActionButton></div>
          </div>
        </Section>
      )}
    </TicketDialog>
  );
};

export default BusinessOwnershipPage;

