/** Administrator: customer records used by resource checks and services. */
import React, { useState } from 'react';
import { Building2, Pencil, Plus, RefreshCw, Search } from 'lucide-react';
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
import { businessApi, type Customer } from './api';
import { BUSINESS_DIALOG_CLASS, FailureState, InlineError, LoadingState, PageShell, StaleNotice, usePagedList } from './components';
import { useAdminSubmit, type AdminPageProps } from './adminForms';

const CustomersPage: React.FC<AdminPageProps> = ({ language, showToast }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [editing, setEditing] = useState<Customer | 'new' | null>(null);
  const { data, phase, stale, reload } = usePagedList<Customer>( (signal) => businessApi.customers({ search, page, page_size: pageSize }, signal), [search, page, pageSize]);
  const rows = data?.items || [];
  return (
    <PageShell label={zh ? '客户管理' : 'Customers'}>
      <PageHeader
        title={zh ? '客户管理' : 'Customers'}
        description={zh ? '维护客户档案。销售提交资源核查时可选择已有客户，专线业务按客户归档。' : 'Customer records used by checks and services.'}
        actions={<>
          <ActionButton icon={RefreshCw} onClick={() => void reload()}>{zh ? '刷新' : 'Refresh'}</ActionButton>
          <ActionButton variant="primary" icon={Plus} onClick={() => setEditing('new')}>{zh ? '新建客户' : 'New customer'}</ActionButton>
        </>}
      />
      <div className="overflow-hidden rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] shadow-sm">
        <ListToolbar className="p-3 sm:p-4">
          <ListSearchInput language={language} value={searchInput} className="w-full min-w-0 sm:min-w-[240px] sm:flex-1"
            aria-label={zh ? '搜索客户名称或编码' : 'Search'} placeholder={zh ? '客户名称 / 编码' : 'Name / code'}
            onChange={(e) => setSearchInput(e.target.value)} onSearch={() => { setPage(1); setSearch(searchInput.trim()); }}
            onClear={() => { setSearchInput(''); setSearch(''); setPage(1); }} />
          <ActionButton icon={Search} className="min-h-[44px] sm:min-h-0" onClick={() => { setPage(1); setSearch(searchInput.trim()); }}>{zh ? '搜索' : 'Search'}</ActionButton>
          {phase === 'ready' && data && (
            <span className="ml-auto text-xs tabular-nums text-[var(--ui-fg-muted)]">{zh ? `共 ${data.total} 个客户` : `${data.total} customers`}</span>
          )}
        </ListToolbar>
        {stale && <StaleNotice zh={zh} onRetry={() => void reload()} />}
        {phase === 'loading' && <LoadingState zh={zh} />}
        {phase !== 'loading' && phase !== 'ready' && <FailureState failure={phase} zh={zh} onRetry={() => void reload()} />}
        {phase === 'ready' && rows.length === 0 && (
          <EmptyState className="m-4" icon={Building2}
            title={search ? (zh ? '没有匹配的客户' : 'No matching customers') : (zh ? '还没有客户' : 'No customers yet')}
            description={search
              ? (zh ? '尝试更换关键词，或清空搜索查看全部客户。' : 'Try another keyword or clear search to view all customers.')
              : (zh ? '点击右上角“新建客户”维护档案，供资源核查与专线业务选择。' : 'Use New customer above to add records for checks and services.')}
            action={search ? <ActionButton onClick={() => { setSearchInput(''); setSearch(''); setPage(1); }}>{zh ? '清空搜索' : 'Clear search'}</ActionButton> : undefined} />
        )}
        {phase === 'ready' && rows.length > 0 && isMobile && (
          <MobileCardList className="p-3">
            {rows.map((row) => (
              <MobileCard
                key={row.id}
                title={row.name}
                subtitle={<span className="font-mono text-[11px]">{row.customer_code}</span>}
                badge={<StatusBadge tone={row.status === 'active' ? 'success' : 'neutral'} dot>{row.status === 'active' ? (zh ? '启用' : 'Active') : (zh ? '停用' : 'Inactive')}</StatusBadge>}
                actions={(
                  <ActionButton
                    size="sm"
                    icon={Pencil}
                    className="min-h-[44px]"
                    aria-label={zh ? `编辑 ${row.name}` : `Edit ${row.name}`}
                    onClick={() => setEditing(row)}
                  >
                    {zh ? '编辑' : 'Edit'}
                  </ActionButton>
                )}
              >
                <MobileCardField label={zh ? '联系人' : 'Contact'} value={row.contact_name || '—'} />
                <MobileCardField label={zh ? '联系电话' : 'Phone'} value={row.contact_phone || '—'} />
              </MobileCard>
            ))}
          </MobileCardList>
        )}
        {phase === 'ready' && rows.length > 0 && !isMobile && (
          <div className="overflow-x-auto">
            <DataTable unstyled className="nx-data-table min-w-[720px] text-[13px]" exportConfig={{ filename: 'business-customers', language: zh ? 'zh' : 'en' }}>
              <thead className="border-b border-[var(--ui-border)] bg-[var(--ui-surface-muted)]">
                <tr className="text-xs text-[var(--ui-fg-muted)]">
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '客户编码' : 'Code'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '客户名称' : 'Name'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '联系人' : 'Contact'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '联系电话' : 'Phone'}</th>
                  <th className="px-4 py-3 text-center font-semibold">{zh ? '状态' : 'Status'}</th>
                  <TableActionHeader className="px-4 py-3 text-center font-semibold">{zh ? '操作' : 'Actions'}</TableActionHeader>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ui-border)]">
                {rows.map((row) => (
                  <tr key={row.id} className="hover:bg-[var(--ui-surface-muted)]">
                    <td className="px-4 py-3 font-mono text-xs">{row.customer_code}</td>
                    <td className="px-4 py-3 font-medium">{row.name}</td>
                    <td className="px-4 py-3">{row.contact_name || '—'}</td>
                    <td className="px-4 py-3">{row.contact_phone || '—'}</td>
                    <td className="px-4 py-3 text-center"><StatusBadge tone={row.status === 'active' ? 'success' : 'neutral'} dot>{row.status === 'active' ? (zh ? '启用' : 'Active') : (zh ? '停用' : 'Inactive')}</StatusBadge></td>
                    <TableActionCell className="px-4 py-3 text-center">
                      <ActionIconGroup label={zh ? '客户操作' : 'Actions'}>
                        <ActionIconButton icon={Pencil} label={zh ? `编辑 ${row.name}` : `Edit ${row.name}`} onClick={() => setEditing(row)} />
                      </ActionIconGroup>
                    </TableActionCell>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          </div>
        )}
        {phase === 'ready' && (rows.length > 0 || page > 1) && (
          <div className="border-t border-[var(--ui-border)]">
            <Pagination currentPage={page} itemsPerPage={pageSize} totalItems={data?.total || 0} onPageChange={setPage}
              onItemsPerPageChange={(size) => { setPageSize(size); setPage(1); }} language={language} alwaysVisible />
          </div>
        )}
      </div>
      {editing && (
        <CustomerDialog customer={editing === 'new' ? null : editing} language={language} onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); showToast(zh ? '客户已保存' : 'Customer saved', 'success'); void reload(); }} />
      )}
    </PageShell>
  );
};

const CustomerDialog: React.FC<{ customer: Customer | null; language: string; onClose: () => void; onSaved: () => void }> = ({ customer, language, onClose, onSaved }) => {
  const zh = language === 'zh';
  const [form, setForm] = useState({
    code: customer?.customer_code || '', name: customer?.name || '', contact: customer?.contact_name || '',
    phone: customer?.contact_phone || '', status: customer?.status || 'active',
  });
  const { busy, error, submit: save } = useAdminSubmit(
    (!form.code.trim() || !form.name.trim()) && (zh ? '客户编码和名称必填。' : 'Code and name are required.'),
    async () => {
      const fields = { name: form.name.trim(), contact_name: form.contact.trim(), contact_phone: form.phone.trim() };
      if (customer) {
        await businessApi.updateCustomer(customer.id, { ...fields, status: form.status });
      } else {
        await businessApi.createCustomer({ ...fields, customer_code: form.code.trim() });
      }
      onSaved();
    },
    (code) => code === 'CUSTOMER_CODE_EXISTS' ? (zh ? '客户编码已存在。' : 'Customer code exists.') : undefined,
  );
  return (
    <TicketDialog title={customer ? (zh ? '编辑客户' : 'Edit customer') : (zh ? '新建客户' : 'New customer')} onClose={onClose} closeDisabled={busy}
      language={language} widthClassName="max-w-xl" className={BUSINESS_DIALOG_CLASS} bodyClassName="grid grid-cols-1 gap-4 sm:grid-cols-2"
      actions={<><ActionButton onClick={onClose} disabled={busy}>{zh ? '取消' : 'Cancel'}</ActionButton><ActionButton variant="primary" disabled={busy} onClick={() => void save()}>{zh ? '保存' : 'Save'}</ActionButton></>}>
      <TextField label={zh ? '客户编码（必填）' : 'Code (required)'} value={form.code} onChange={(v) => setForm({ ...form, code: v })} disabled={busy || Boolean(customer)}
        helperText={customer ? (zh ? '编码创建后不能修改。' : 'Code cannot change.') : undefined} />
      <TextField label={zh ? '客户名称（必填）' : 'Name (required)'} value={form.name} onChange={(v) => setForm({ ...form, name: v })} disabled={busy} />
      <TextField label={zh ? '联系人' : 'Contact'} value={form.contact} onChange={(v) => setForm({ ...form, contact: v })} disabled={busy} />
      <TextField label={zh ? '联系电话' : 'Phone'} value={form.phone} onChange={(v) => setForm({ ...form, phone: v })} disabled={busy} />
      {customer && <SelectField label={zh ? '状态' : 'Status'} value={form.status} onChange={(v) => setForm({ ...form, status: v as 'active' | 'inactive' })} language={zh ? 'zh' : 'en'} disabled={busy}
        options={[{ value: 'active', label: zh ? '启用' : 'Active' }, { value: 'inactive', label: zh ? '停用' : 'Inactive' }]} />}
      {error && <div className="sm:col-span-2"><InlineError message={error} /></div>}
    </TicketDialog>
  );
};

export default CustomersPage;

