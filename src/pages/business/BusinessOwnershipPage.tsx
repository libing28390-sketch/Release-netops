import React, { useCallback, useEffect, useRef, useState } from 'react';
import { authHeaders } from '../../api/http';

interface OwnedService {
  id: string;
  service_code: string;
  name: string;
  status: string;
  customer_name?: string | null;
  assignment_id?: string | null;
  sales_user_id?: string | null;
  sales_name?: string | null;
  sales_status?: string | null;
}

interface SalesOption {
  id: string;
  display_name: string;
}

interface Props {
  language: string;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

const PAGE_SIZE = 20;

async function errorMessage(response: Response, zh: boolean): Promise<string> {
  try {
    const body = await response.json();
    const detail = body?.detail;
    if (detail?.code === 'ASSIGNMENT_VERSION_CONFLICT') {
      return zh ? '负责人已被其他人修改，已刷新，请重新操作。' : 'Owner changed meanwhile; reloaded, please retry.';
    }
    if (typeof detail === 'string') return detail;
    if (typeof detail?.message === 'string') return detail.message;
  } catch {
    // fall through
  }
  return zh ? '操作失败' : 'Operation failed';
}

/** Administrator page: business-ops switch and sales ownership of services. */
const BusinessOwnershipPage: React.FC<Props> = ({ language, showToast }) => {
  const zh = language === 'zh';
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [items, setItems] = useState<OwnedService[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [owner, setOwner] = useState('');
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [options, setOptions] = useState<SalesOption[]>([]);
  const [editing, setEditing] = useState<OwnedService | null>(null);
  const [target, setTarget] = useState('');
  const [reason, setReason] = useState('');
  const [saving, setSaving] = useState(false);
  const seq = useRef(0);

  const load = useCallback(async () => {
    const current = ++seq.current;
    setLoading(true);
    const params = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) });
    if (query) params.set('search', query);
    if (owner) params.set('owner', owner);
    try {
      const response = await fetch(`/api/business/services?${params}`, { headers: authHeaders() });
      if (current !== seq.current) return;
      if (!response.ok) throw new Error(String(response.status));
      const body = await response.json();
      setItems(body.items || []);
      setTotal(body.total || 0);
      setFailed(false);
    } catch {
      if (current === seq.current) setFailed(true);
    } finally {
      if (current === seq.current) setLoading(false);
    }
  }, [page, query, owner]);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    void (async () => {
      try {
        const [settings, sales] = await Promise.all([
          fetch('/api/business/settings', { headers: authHeaders() }),
          fetch('/api/business/sales-options', { headers: authHeaders() }),
        ]);
        if (settings.ok) setEnabled(Boolean((await settings.json()).enabled));
        if (sales.ok) setOptions((await sales.json()).items || []);
      } catch {
        // the list shows its own error state
      }
    })();
  }, []);

  const toggle = async () => {
    if (enabled === null) return;
    const response = await fetch('/api/business/settings', {
      method: 'PUT', headers: authHeaders(true), body: JSON.stringify({ enabled: !enabled }),
    });
    if (response.ok) {
      setEnabled(!enabled);
      showToast(zh ? (!enabled ? '已开放销售入口' : '已关闭销售入口') : (!enabled ? 'Sales entry enabled' : 'Sales entry disabled'), 'success');
    } else {
      showToast(await errorMessage(response, zh), 'error');
    }
  };

  const openEditor = (item: OwnedService) => {
    setEditing(item);
    setTarget(item.sales_user_id || '');
    setReason('');
  };

  const save = async () => {
    if (!editing || !reason.trim()) return;
    setSaving(true);
    try {
      const response = await fetch(`/api/business/services/${encodeURIComponent(editing.id)}/sales-assignment`, {
        method: 'PUT',
        headers: authHeaders(true),
        body: JSON.stringify({
          sales_user_id: target || null,
          expected_assignment_id: editing.assignment_id || null,
          reason: reason.trim(),
        }),
      });
      if (response.ok) {
        showToast(zh ? '负责人已更新' : 'Owner updated', 'success');
        setEditing(null);
      } else {
        showToast(await errorMessage(response, zh), 'error');
      }
    } finally {
      setSaving(false);
      void load();
    }
  };

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="flex h-full flex-col overflow-auto px-6 py-5">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold">{zh ? '业务归属' : 'Business ownership'}</h1>
          <p className="text-xs text-[var(--ui-fg-muted)]">
            {zh ? '为专线业务指定负责销售。销售只能看到自己负责的业务。' : 'Assign a sales owner to each service. Sales only see their own services.'}
          </p>
        </div>
        <label className="flex items-center gap-2 rounded-lg border border-[var(--ui-border)] px-3 py-2 text-sm">
          <input type="checkbox" checked={Boolean(enabled)} disabled={enabled === null} onChange={() => void toggle()} />
          {zh ? '开放销售入口' : 'Enable sales entry'}
        </label>
      </div>

      <form
        className="mb-3 flex flex-wrap items-center gap-2"
        onSubmit={(event) => { event.preventDefault(); setPage(1); setQuery(search.trim()); }}
      >
        <input
          aria-label={zh ? '搜索' : 'Search'}
          value={search}
          maxLength={100}
          onChange={(event) => setSearch(event.target.value)}
          placeholder={zh ? '业务编号 / 名称 / 客户 / 销售' : 'Code / name / customer / sales'}
          className="w-72 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-sm"
        />
        <select
          aria-label={zh ? '归属状态' : 'Ownership'}
          value={owner}
          onChange={(event) => { setPage(1); setOwner(event.target.value); }}
          className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-sm"
        >
          <option value="">{zh ? '全部' : 'All'}</option>
          <option value="assigned">{zh ? '已分配' : 'Assigned'}</option>
          <option value="unassigned">{zh ? '未分配' : 'Unassigned'}</option>
        </select>
        <button type="submit" className="rounded-lg bg-[var(--ui-accent)] px-3 py-2 text-sm font-semibold text-white">{zh ? '搜索' : 'Search'}</button>
      </form>

      {failed && <p role="alert" className="text-sm text-red-600">{zh ? '加载失败。' : 'Failed to load.'}</p>}
      <div className="overflow-x-auto rounded-xl border border-[var(--ui-border)]">
        <table className="w-full text-left text-sm">
          <thead className="bg-[var(--ui-surface-muted)] text-xs text-[var(--ui-fg-muted)]">
            <tr>
              <th className="px-4 py-3">{zh ? '业务编号' : 'Code'}</th>
              <th className="px-4 py-3">{zh ? '名称' : 'Name'}</th>
              <th className="px-4 py-3">{zh ? '客户' : 'Customer'}</th>
              <th className="px-4 py-3">{zh ? '负责销售' : 'Sales owner'}</th>
              <th className="px-4 py-3">{zh ? '操作' : 'Action'}</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.id} className="border-t border-[var(--ui-border)]">
                <td className="px-4 py-3 font-mono text-xs">{item.service_code}</td>
                <td className="px-4 py-3">{item.name}</td>
                <td className="px-4 py-3">{item.customer_name || (zh ? '未关联' : 'Not linked')}</td>
                <td className="px-4 py-3">
                  {item.sales_user_id
                    ? <>{item.sales_name}{item.sales_status !== 'active' && <span className="ml-1 text-xs text-red-600">{zh ? '（账号已停用，需转交）' : '(disabled, hand over)'}</span>}</>
                    : <span className="text-[var(--ui-fg-muted)]">{zh ? '未分配' : 'Unassigned'}</span>}
                </td>
                <td className="px-4 py-3">
                  <button type="button" className="text-[var(--ui-accent)] underline" onClick={() => openEditor(item)}>
                    {item.sales_user_id ? (zh ? '转交 / 解除' : 'Transfer / clear') : (zh ? '分配' : 'Assign')}
                  </button>
                </td>
              </tr>
            ))}
            {!loading && items.length === 0 && !failed && (
              <tr><td colSpan={5} className="px-4 py-8 text-center text-[var(--ui-fg-muted)]">{zh ? '没有业务。' : 'No services.'}</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {totalPages > 1 && (
        <nav className="mt-3 flex items-center gap-2 text-sm">
          <button type="button" disabled={page <= 1} onClick={() => setPage(page - 1)} className="rounded border px-2 py-1 disabled:opacity-40">{zh ? '上一页' : 'Previous'}</button>
          <span>{page} / {totalPages}</span>
          <button type="button" disabled={page >= totalPages} onClick={() => setPage(page + 1)} className="rounded border px-2 py-1 disabled:opacity-40">{zh ? '下一页' : 'Next'}</button>
        </nav>
      )}

      {editing && (
        <div role="dialog" aria-label={zh ? '设置负责销售' : 'Set sales owner'} className="fixed inset-0 z-50 flex items-center justify-center bg-black/30">
          <div className="w-full max-w-md space-y-3 rounded-xl bg-[var(--ui-surface)] p-6 shadow-xl">
            <h2 className="font-semibold">{editing.name}</h2>
            <label className="block text-sm">
              {zh ? '负责销售' : 'Sales owner'}
              <select
                aria-label={zh ? '负责销售' : 'Sales owner'}
                value={target}
                onChange={(event) => setTarget(event.target.value)}
                className="mt-1 w-full rounded-lg border border-[var(--ui-border)] px-3 py-2"
              >
                <option value="">{zh ? '（解除，不分配）' : '(clear)'}</option>
                {options.map((option) => <option key={option.id} value={option.id}>{option.display_name}</option>)}
              </select>
            </label>
            <label className="block text-sm">
              {zh ? '原因（必填）' : 'Reason (required)'}
              <input
                aria-label={zh ? '原因' : 'Reason'}
                value={reason}
                maxLength={500}
                onChange={(event) => setReason(event.target.value)}
                className="mt-1 w-full rounded-lg border border-[var(--ui-border)] px-3 py-2"
              />
            </label>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setEditing(null)} className="rounded border px-3 py-1.5 text-sm">{zh ? '取消' : 'Cancel'}</button>
              <button
                type="button"
                disabled={saving || !reason.trim() || target === (editing.sales_user_id || '')}
                onClick={() => void save()}
                className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-40"
              >
                {zh ? '保存' : 'Save'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default BusinessOwnershipPage;
