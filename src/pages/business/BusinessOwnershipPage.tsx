/** Administrator: sales ownership of WAN services, assignment history and monitoring evidence sources. */
import React, { useCallback, useEffect, useState } from 'react';
import { History, Pencil, Radar, RefreshCw, UserCheck } from 'lucide-react';
import { ApiError } from '../../api/http';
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
import {
  businessApi, errorCode, type AssignmentHistoryRow, type EvidenceSourceRow, type SalesOption, type ServiceOwnerRow,
} from './api';
import { FailureState, InlineError, LoadingState, PageShell, Section, StaleNotice, usePagedList } from './components';
import { formatDateTime, serviceTypeLabel } from './labels';

interface Props {
  language: string;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

const message = (error: unknown, zh: boolean) => {
  if (errorCode(error) === 'ASSIGNMENT_VERSION_CONFLICT') return zh ? '负责人已被其他人修改，已刷新，请重新操作。' : 'The owner changed meanwhile; reloaded.';
  return error instanceof ApiError ? error.message : String(error);
};

const BusinessOwnershipPage: React.FC<Props> = ({ language, showToast }) => {
  const zh = language === 'zh';
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [owner, setOwner] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [options, setOptions] = useState<SalesOption[]>([]);
  const [editing, setEditing] = useState<ServiceOwnerRow | null>(null);
  const [viewing, setViewing] = useState<ServiceOwnerRow | null>(null);

  const { data, phase, stale, reload } = usePagedList<ServiceOwnerRow>(
    (signal) => businessApi.services({ search, owner, page, page_size: pageSize }, signal),
    [search, owner, page, pageSize],
  );
  useEffect(() => { businessApi.salesOptions().then((body) => setOptions(body.items)).catch(() => setOptions([])); }, []);
  const rows = data?.items || [];

  return (
    <PageShell label={zh ? '业务归属' : 'Business ownership'}>
      <PageHeader
        title={zh ? '业务归属' : 'Business ownership'}
        description={zh ? '为每条专线业务指定负责销售；销售只能看到自己负责的业务。分配、转交、解除都需要填写原因并留痕。' : 'Assign a sales owner per service; every change needs a reason and is kept in history.'}
        actions={<ActionButton icon={RefreshCw} onClick={() => void reload()}>{zh ? '刷新' : 'Refresh'}</ActionButton>}
      />
      <div className="overflow-hidden rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] shadow-sm">
        <ListToolbar className="p-3 sm:p-4">
          <ListSearchInput language={language} value={searchInput} className="min-w-[260px] flex-1"
            aria-label={zh ? '搜索业务编号、名称、客户或销售' : 'Search'} placeholder={zh ? '业务编号 / 名称 / 客户 / 销售' : 'Code / name / customer / sales'}
            onChange={(e) => setSearchInput(e.target.value)} onSearch={() => { setPage(1); setSearch(searchInput.trim()); }}
            onClear={() => { setSearchInput(''); setSearch(''); setPage(1); }} />
          <select aria-label={zh ? '归属状态' : 'Ownership'} value={owner} onChange={(e) => { setOwner(e.target.value); setPage(1); }}
            className="rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)]">
            <option value="">{zh ? '全部归属' : 'All'}</option>
            <option value="assigned">{zh ? '已分配' : 'Assigned'}</option>
            <option value="unassigned">{zh ? '未分配' : 'Unassigned'}</option>
          </select>
          <span className="text-xs text-[var(--ui-fg-muted)]">{zh ? `共 ${data?.total ?? 0} 条` : `${data?.total ?? 0} total`}</span>
        </ListToolbar>
        {stale && <StaleNotice zh={zh} onRetry={() => void reload()} />}
        {phase === 'loading' && <LoadingState zh={zh} />}
        {phase !== 'loading' && phase !== 'ready' && <FailureState failure={phase} zh={zh} onRetry={() => void reload()} />}
        {phase === 'ready' && rows.length === 0 && <EmptyState className="m-4" icon={UserCheck} title={zh ? '没有符合条件的业务' : 'No services'} description={zh ? '专线业务在专线中心维护，或在开通实施归档后自动生成。' : 'Services come from the WAN center or from archived activations.'} />}
        {phase === 'ready' && rows.length > 0 && (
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
        <div className="border-t border-[var(--ui-border)]">
          <Pagination currentPage={page} itemsPerPage={pageSize} totalItems={data?.total || 0} onPageChange={setPage}
            onItemsPerPageChange={(size) => { setPageSize(size); setPage(1); }} language={language} alwaysVisible />
        </div>
      </div>

      {editing && (
        <AssignDialog row={editing} options={options} language={language} onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); showToast(zh ? '负责人已更新' : 'Owner updated', 'success'); void reload(); }}
          onConflict={() => void reload()} />
      )}
      {viewing && <ServiceInfoDialog row={viewing} language={language} onClose={() => setViewing(null)} showToast={showToast} />}
    </PageShell>
  );
};

const AssignDialog: React.FC<{
  row: ServiceOwnerRow; options: SalesOption[]; language: string; onClose: () => void; onSaved: () => void; onConflict: () => void;
}> = ({ row, options, language, onClose, onSaved, onConflict }) => {
  const zh = language === 'zh';
  const [target, setTarget] = useState(row.sales_user_id || '');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const unchanged = target === (row.sales_user_id || '');
  const save = async () => {
    if (!reason.trim()) { setError(zh ? '请填写原因。' : 'A reason is required.'); return; }
    setBusy(true);
    setError('');
    try {
      await businessApi.assign(row.id, { sales_user_id: target || null, expected_assignment_id: row.assignment_id || null, reason: reason.trim() });
      onSaved();
    } catch (exc) {
      setError(message(exc, zh));
      if (errorCode(exc) === 'ASSIGNMENT_VERSION_CONFLICT') onConflict();
    } finally {
      setBusy(false);
    }
  };
  return (
    <TicketDialog title={row.sales_user_id ? (zh ? '转交或解除负责销售' : 'Transfer or clear owner') : (zh ? '分配负责销售' : 'Assign owner')}
      description={`${row.service_code} · ${row.name}`} onClose={onClose} closeDisabled={busy} language={language} widthClassName="max-w-lg" bodyClassName="space-y-4"
      actions={<><ActionButton onClick={onClose} disabled={busy}>{zh ? '取消' : 'Cancel'}</ActionButton><ActionButton variant="primary" disabled={busy || unchanged || !reason.trim()} onClick={() => void save()}>{zh ? '保存' : 'Save'}</ActionButton></>}>
      <SelectField label={zh ? '负责销售' : 'Sales owner'} value={target} onChange={setTarget} language={zh ? 'zh' : 'en'} disabled={busy}
        placeholder={zh ? '（解除，不分配）' : '(clear)'} options={options.map((o) => ({ value: o.id, label: o.display_name }))}
        helperText={options.length === 0 ? (zh ? '还没有可用的销售账号：请在用户管理中新建账号类型为“销售人员”的用户。' : 'No sales accounts yet; create one in Users.') : undefined}
        helperTone={options.length === 0 ? 'warning' : 'neutral'} />
      <TextField label={zh ? '原因（必填）' : 'Reason (required)'} value={reason} onChange={setReason} multiline rows={2} disabled={busy} />
      {error && <InlineError message={error} />}
    </TicketDialog>
  );
};

const PATH_SCOPES: Record<string, [string, string]> = {
  ce_pe: ['CE–PE 接入段', 'CE–PE access'],
  ce_ce: ['CE–CE 端到端', 'CE–CE'],
  end_to_end: ['端到端', 'End to end'],
};

const ServiceInfoDialog: React.FC<{ row: ServiceOwnerRow; language: string; onClose: () => void; showToast: Props['showToast'] }> = ({ row, language, onClose, showToast }) => {
  const zh = language === 'zh';
  const [history, setHistory] = useState<AssignmentHistoryRow[] | null>(null);
  const [sources, setSources] = useState<EvidenceSourceRow[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [form, setForm] = useState({ source_kind: 'line_probe', source_ref: '', path_scope: 'ce_pe', direction: 'round_trip', freshness: '300' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const load = useCallback(async () => {
    try {
      const [h, s] = await Promise.all([businessApi.assignmentHistory(row.id), businessApi.evidenceSources(row.id)]);
      setHistory(h.items);
      setSources(s.items);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, [row.id]);
  useEffect(() => { void load(); }, [load]);
  const register = async () => {
    if (!form.source_ref.trim()) { setError(zh ? '请填写来源编号。' : 'Source reference is required.'); return; }
    setBusy(true);
    setError('');
    try {
      await businessApi.addEvidenceSource(row.id, { source_kind: form.source_kind, source_ref: form.source_ref.trim(), path_scope: form.path_scope, direction: form.direction, freshness_window_sec: Number(form.freshness) || 300 });
      showToast(zh ? '已登记监控来源' : 'Source registered', 'success');
      setForm((f) => ({ ...f, source_ref: '' }));
      await load();
    } catch (exc) {
      setError(message(exc, zh));
    } finally {
      setBusy(false);
    }
  };
  return (
    <TicketDialog title={`${row.service_code} · ${row.name}`} description={zh ? '归属历史与销售可见的监控数据来源' : 'Ownership history and monitoring sources'}
      onClose={onClose} language={language} widthClassName="max-w-4xl" bodyClassName="space-y-4">
      {failed && <FailureState failure="error" zh={zh} onRetry={() => void load()} />}
      {!failed && !history && <LoadingState zh={zh} />}
      {history && (
        <Section title={zh ? '归属历史' : 'Ownership history'} icon={History}>
          {history.length ? (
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
          ) : <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '从未分配过负责销售。' : 'Never assigned.'}</p>}
        </Section>
      )}
      {sources && (
        <Section title={zh ? '监控数据来源' : 'Monitoring sources'} icon={Radar}>
          {sources.length ? (
            <ul className="divide-y divide-[var(--ui-border)]">
              {sources.map((s) => (
                <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-[var(--ui-text-body)]">
                  <span><span className="font-semibold">{s.source_kind === 'nqa' ? 'NQA' : (zh ? '线路探测' : 'Line probe')}</span> · <span className="font-mono">{s.source_ref}</span> · {(PATH_SCOPES[s.path_scope] || [s.path_scope, s.path_scope])[zh ? 0 : 1]}</span>
                  <span className="flex items-center gap-2 text-xs text-[var(--ui-fg-muted)]">
                    {s.current && s.enabled ? <StatusBadge tone="success">{zh ? '生效' : 'Active'}</StatusBadge> : <StatusBadge>{zh ? '配置已变更，停用' : 'Stale config'}</StatusBadge>}
                    {s.approved_by} · {formatDateTime(s.approved_at)}
                  </span>
                </li>
              ))}
            </ul>
          ) : <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '未登记来源时，销售看到“监控未配置”，不会显示任何数值。' : 'Without a source, sales see “monitoring not configured”.'}</p>}
          <div className="mt-3 grid grid-cols-1 gap-3 border-t border-[var(--ui-border)] pt-3 md:grid-cols-2">
            <SelectField label={zh ? '来源类型' : 'Kind'} value={form.source_kind} onChange={(v) => setForm({ ...form, source_kind: v })} language={zh ? 'zh' : 'en'} disabled={busy}
              options={[{ value: 'line_probe', label: zh ? '线路探测（line probe）' : 'Line probe' }, { value: 'nqa', label: 'NQA' }]} />
            <TextField label={zh ? '来源编号（探测任务/NQA 测试 ID）' : 'Source ID'} value={form.source_ref} onChange={(v) => setForm({ ...form, source_ref: v })} disabled={busy} />
            <SelectField label={zh ? '测量路径' : 'Path scope'} value={form.path_scope} onChange={(v) => setForm({ ...form, path_scope: v })} language={zh ? 'zh' : 'en'} disabled={busy}
              options={Object.entries(PATH_SCOPES).map(([value, label]) => ({ value, label: label[zh ? 0 : 1] }))} />
            <TextField label={zh ? '数据新鲜度窗口（秒）' : 'Freshness window (s)'} type="number" min={30} max={86400} value={form.freshness} onChange={(v) => setForm({ ...form, freshness: v })} disabled={busy} />
            {error && <div className="md:col-span-2"><InlineError message={error} /></div>}
            <div className="flex justify-end md:col-span-2"><ActionButton variant="primary" disabled={busy || !form.source_ref.trim()} onClick={() => void register()}>{zh ? '登记来源' : 'Register'}</ActionButton></div>
          </div>
        </Section>
      )}
    </TicketDialog>
  );
};

export default BusinessOwnershipPage;
