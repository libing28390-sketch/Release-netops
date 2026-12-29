import { fetchPoolOptions } from './ipamLookupPages';
import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { Clock, Plus, Trash2, Search, Pencil } from 'lucide-react';
import PageHero from '../../components/PageHero';
import { ActionIconButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { CrudModal } from '../../components/ui/CrudModal';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { TableExportMenu } from '../../components/ui/TableExportMenu';
import { VirtualDataTable, type VirtualColumnDef } from '../../components/ui/VirtualDataTable';
import Pagination from '../../components/Pagination';
import { useIsMobile } from '../../hooks/useIsMobile';
import { authHeaders } from '../../api/http';
import { fetchAllIpamExportItems } from './ipamExport';

interface DHCPLease {
  id: string; revision: number; address: string; mac_address: string; hostname: string; dhcp_server: string;
  lease_state: string; source_lease_state?: string; effective_state?: string; is_expired?: boolean;
  blocks_local_allocation?: boolean; lease_start: string; lease_end: string;
  pool_id?: string | null; pool_name?: string | null; address_space_id?: string | null; address_space_name?: string | null;
  scope_pending?: boolean | number; scope_status?: string; created_at: string; updated_at: string;
}

interface ExternalDhcpPoolOption {
  id: string; name: string; address_space_id: string; address_space_name?: string;
  start_ip: string; end_ip: string; management_mode: string; status: string;
  allocation_allowed: boolean | number; mark_populated: boolean | number; policy_pending?: boolean | number;
}

const enabledFlag = (v: unknown) => v === true || v === 1;

export function filterExternalDhcpPools(value: unknown): ExternalDhcpPoolOption[] {
  const rows = Array.isArray(value) ? value : [];
  return rows.filter((item): item is ExternalDhcpPoolOption => {
    if (!item || typeof item !== 'object') return false;
    const p = item as Partial<ExternalDhcpPoolOption>;
    return Boolean(p.id) && String(p.status || '').toLowerCase() === 'active'
      && p.management_mode === 'external_dhcp' && Boolean(p.address_space_id) && !enabledFlag(p.policy_pending);
  }).map((p) => ({
    ...p, id: String(p.id), name: String(p.name || p.id), address_space_id: String(p.address_space_id || ''),
    address_space_name: p.address_space_name ? String(p.address_space_name) : undefined,
    start_ip: String(p.start_ip || ''), end_ip: String(p.end_ip || ''), management_mode: String(p.management_mode || ''), status: String(p.status || ''),
  }));
}

export function formatLocalDateInput(date: Pick<Date, 'getFullYear' | 'getMonth' | 'getDate'>): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

export function getDefaultLeaseDateRange(now: Date): { start: string; end: string } {
  const end = new Date(now.getTime());
  end.setDate(end.getDate() + 7);
  return { start: formatLocalDateInput(now), end: formatLocalDateInput(end) };
}

interface DHCPLeaseTabProps { language: string; t: (key: string) => string; currentUserRole?: string; }

const DHCPLeaseTab: React.FC<DHCPLeaseTabProps> = ({ language, currentUserRole }) => {
  const zh = language === 'zh';
  const normalizedRole = (currentUserRole || '').trim().toLowerCase();
  const isAdmin = !currentUserRole || normalizedRole === 'administrator' || normalizedRole === 'admin';
  const canWrite = isAdmin || normalizedRole === 'operator';
  const canDelete = isAdmin;
  const [leases, setLeases] = useState<DHCPLease[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [stateFilter, setStateFilter] = useState('all');
  const [pageState, setPageState] = useState({ page: 1, q: '', state: 'all' });
  const page = pageState.q === debouncedSearch && pageState.state === stateFilter ? pageState.page : 1;
  const setPage = useCallback((nextPage: number) => {
    setPageState({ page: nextPage, q: debouncedSearch, state: stateFilter });
  }, [debouncedSearch, stateFilter]);
  const [pageSize, setPageSize] = useState(10);
  const [totalLeases, setTotalLeases] = useState(0);
  const [loadError, setLoadError] = useState('');
  const [showAddEdit, setShowAddEdit] = useState(false);
  const [editingLease, setEditingLease] = useState<DHCPLease | null>(null);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const isMobile = useIsMobile();
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [form, setForm] = useState({ address: '', pool_id: '', mac_address: '', hostname: '', dhcp_server: '', lease_state: 'active', lease_start: '', lease_end: '' });
  const [errorMsg, setErrorMsg] = useState('');
  const [externalPools, setExternalPools] = useState<ExternalDhcpPoolOption[]>([]);
  const [isLoadingPools, setIsLoadingPools] = useState(false);
  const [poolLoadError, setPoolLoadError] = useState('');
  const [poolRetryCount, setPoolRetryCount] = useState(0);
  const poolRequest = useRef<AbortController | null>(null);
  const leaseRequestRef = useRef<AbortController | null>(null);
  const leaseRequestSeq = useRef(0);
  const pendingCreateRequest = useRef<{ fingerprint: string; key: string } | null>(null);
  const getCreateIdempotencyKey = (payload: unknown) => {
    const fp = JSON.stringify(payload);
    if (!pendingCreateRequest.current || pendingCreateRequest.current.fingerprint !== fp) {
      pendingCreateRequest.current = { fingerprint: fp, key: globalThis.crypto?.randomUUID?.() || `ipam-${Date.now()}-${Math.random().toString(36).slice(2)}` };
    }
    return pendingCreateRequest.current.key;
  };
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [search]);
  const loadData = useCallback(async () => {
    leaseRequestRef.current?.abort();
    const controller = new AbortController();
    leaseRequestRef.current = controller;
    const seq = ++leaseRequestSeq.current;
    setLoading(true); setLoadError('');
    try {
      const res = await fetch(`/api/ipam/leases?q=${encodeURIComponent(debouncedSearch)}&state=${encodeURIComponent(stateFilter)}&page=${page}&page_size=${pageSize}`, { headers: authHeaders(), signal: controller.signal });
      if (controller.signal.aborted || seq !== leaseRequestSeq.current) return;
      if (!res.ok) {
        setLeases([]);
        setTotalLeases(0);
        setLoadError(res.status === 401 ? (zh ? '登录已过期，请重新登录后重试。' : 'Your session has expired. Sign in and retry.')
          : res.status === 403 ? (zh ? '当前账号没有查看 DHCP 租约的权限。' : 'You do not have permission to view DHCP leases.')
          : (zh ? '加载 DHCP 租约失败，请重试。' : 'Failed to load DHCP leases. Please retry.'));
        return;
      }
      const payload = await res.json().catch(() => null);
      if (controller.signal.aborted || seq !== leaseRequestSeq.current) return;
      const data = payload?.data && !Array.isArray(payload.data) ? payload.data : payload;
      const items = Array.isArray(payload) ? payload : Array.isArray(payload?.data) ? payload.data : Array.isArray(data) ? data : (Array.isArray(data?.items) ? data.items : []);
      const nextTotal = Array.isArray(data) ? items.length : Number(data?.total || payload?.total || items.length);
      const maxPage = Math.max(1, Math.ceil(nextTotal / Math.max(1, pageSize)));
      if (page > maxPage) {
        setPage(maxPage);
        return;
      }
      setLeases(items);
      setTotalLeases(nextTotal);
    } catch (e) {
      if (controller.signal.aborted || seq !== leaseRequestSeq.current || (e instanceof DOMException && e.name === 'AbortError')) return;
      setLeases([]);
      setTotalLeases(0);
      setLoadError(zh ? '加载 DHCP 租约失败，请检查网络后重试。' : 'Failed to load DHCP leases. Check the connection and retry.');
    } finally {
      if (!controller.signal.aborted && seq === leaseRequestSeq.current) setLoading(false);
    }
  }, [debouncedSearch, page, pageSize, setPage, stateFilter, zh]);
  useEffect(() => {
    void loadData();
    return () => { leaseRequestRef.current?.abort(); };
  }, [loadData]);
  useEffect(() => {
    poolRequest.current?.abort(); poolRequest.current = null;
    setExternalPools([]); setPoolLoadError(''); setIsLoadingPools(false);
    if (!showAddEdit) return;
    const controller = new AbortController();
    poolRequest.current = controller;
    setIsLoadingPools(true);
    void (async () => {
      try {
        const { status, rows } = await fetchPoolOptions(new URLSearchParams({ status: 'active', management_mode: 'external_dhcp' }), authHeaders(), controller.signal);
        if (controller.signal.aborted || poolRequest.current !== controller) return;
        if (status >= 400) {
          setExternalPools([]);
          setPoolLoadError(status === 401 ? (zh ? '登录已过期，无法加载外部 DHCP 池，请重新登录后重试。' : 'Your session expired. Sign in to load external DHCP pools.')
            : status === 403 ? (zh ? '当前账号没有查看外部 DHCP 池的权限，已停止池选择。' : 'You do not have permission to view DHCP pools. Pool selection is unavailable.')
            : (zh ? '加载外部 DHCP 池失败，已停止池选择。' : 'Failed to load DHCP pools. Pool selection is unavailable.'));
          return;
        }
        if (!rows) { setExternalPools([]); setPoolLoadError(zh ? '外部 DHCP 池响应无效，已停止池选择。' : 'The DHCP pool response was invalid. Pool selection is unavailable.'); return; }
        const eligible = filterExternalDhcpPools(rows);
        setExternalPools(eligible); setPoolLoadError('');
        setForm((c) => (c.pool_id && eligible.some((p) => p.id === c.pool_id)) || editingLease ? c : { ...c, pool_id: '' });
      } catch {
        if (controller.signal.aborted || poolRequest.current !== controller) return;
        setExternalPools([]);
        setPoolLoadError(zh ? '加载外部 DHCP 池失败，已停止池选择。请检查网络后重试。' : 'Failed to load DHCP pools. Pool selection is unavailable; check the connection and retry.');
      } finally { if (poolRequest.current === controller) { poolRequest.current = null; setIsLoadingPools(false); } }
    })();
    return () => { controller.abort(); if (poolRequest.current === controller) poolRequest.current = null; };
  }, [editingLease, poolRetryCount, showAddEdit, zh]);
  const openForm = useCallback((lease: DHCPLease | null = null) => {
    if (!canWrite) return;
    setErrorMsg(''); pendingCreateRequest.current = null; setEditingLease(lease);
    if (lease) {
      setForm({ address: lease.address, pool_id: lease.pool_id || '', mac_address: lease.mac_address, hostname: lease.hostname || '', dhcp_server: lease.dhcp_server || '', lease_state: lease.lease_state || 'active', lease_start: lease.lease_start || '', lease_end: lease.lease_end || '' });
    } else {
      const r = getDefaultLeaseDateRange(new Date());
      setForm({ address: '', pool_id: '', mac_address: '', hostname: '', dhcp_server: 'Infoblox', lease_state: 'active', lease_start: r.start, lease_end: r.end });
    }
    setShowAddEdit(true);
  }, [canWrite]);
  const handleSave = async () => {
    if (!canWrite || saving) return;
    setErrorMsg('');
    if (!form.address || !form.mac_address) { setErrorMsg(zh ? '请填写所有必填字段' : 'Please fill all required fields'); return; }
    const { pool_id, ...leaseFields } = form;
    const payload = editingLease ? { ...leaseFields, pool_id, expected_revision: editingLease.revision } : pool_id ? { ...leaseFields, pool_id } : leaseFields;
    setSaving(true);
    try {
      const res = await fetch(editingLease ? `/api/ipam/leases/${editingLease.id}` : '/api/ipam/leases', {
        method: editingLease ? 'PUT' : 'POST',
        headers: { ...authHeaders(true), ...(!editingLease ? { 'Idempotency-Key': getCreateIdempotencyKey(payload) } : {}) },
        body: JSON.stringify(payload),
      });
      if (res.ok) { if (!editingLease) pendingCreateRequest.current = null; setShowAddEdit(false); setEditingLease(null); void loadData(); }
      else { const err = await res.json().catch(() => ({})); setErrorMsg(typeof err?.detail === 'string' && err.detail.trim() ? err.detail : (zh ? '操作失败' : 'Operation failed')); }
    } catch { setErrorMsg(zh ? '网络请求错误' : 'Network request error'); }
    finally { setSaving(false); }
  };
  const handleDelete = async (id: string) => {
    if (!canDelete || deleting) return;
    const lease = leases.find((i) => i.id === id);
    if (!lease) return;
    setDeleting(true);
    setDeleteError('');
    try {
      const res = await fetch(`/api/ipam/leases/${encodeURIComponent(id)}?expected_revision=${encodeURIComponent(String(lease.revision))}`, { method: 'DELETE', headers: authHeaders() });
      if (res.ok) {
        setShowDeleteConfirm(null);
        if (leases.length === 1 && page > 1) setPage(page - 1);
        else void loadData();
      } else {
        const err = await res.json().catch(() => ({}));
        setDeleteError(typeof err?.detail === 'string' && err.detail.trim() ? err.detail : (zh ? '删除失败，请重试。' : 'Failed to delete lease. Please retry.'));
      }
    } catch (e) {
      console.error(e);
      setDeleteError(zh ? '网络请求错误，删除未完成。' : 'Network error. Deletion was not completed.');
    } finally {
      setDeleting(false);
    }
  };
  const exportData = useCallback(async () => {
    const all = await fetchAllIpamExportItems<DHCPLease>('/api/ipam/leases', new URLSearchParams({ q: search.trim(), state: stateFilter }));
    return {
      headers: [zh ? '动态分配IP' : 'Assigned IP', zh ? 'MAC地址' : 'MAC Address', zh ? '终端主机名' : 'Client Hostname', zh ? 'DHCP 服务源' : 'DHCP Server', zh ? '地址空间 / DHCP 池' : 'Address Space / DHCP Pool', zh ? '租约状态' : 'Lease State', zh ? '租用生效时间' : 'Lease Started', zh ? '租用过期时间' : 'Lease Expires'],
      rows: all.map((l) => [
        l.address, l.mac_address, l.hostname || '-', l.dhcp_server || '-',
        l.scope_pending || l.scope_status === 'scope_unknown' || !l.address_space_id ? (zh ? '范围待确认' : 'Scope pending') : `${l.address_space_name || l.address_space_id} · ${l.pool_name || l.pool_id || '-'}`,
        (l.effective_state || l.lease_state).toUpperCase(), l.lease_start || '-', l.lease_end || '-',
      ]),
    };
  }, [search, stateFilter, zh]);
  const columns = useMemo<VirtualColumnDef<DHCPLease>[]>(() => [
    { key: 'address', header: zh ? '动态分配IP' : 'Assigned IP', renderCell: (n) => <span className="font-mono font-bold text-xs text-gray-800">{n.address}</span> },
    { key: 'mac_address', header: zh ? 'MAC地址' : 'MAC Address', renderCell: (n) => <span className="font-mono text-xs text-gray-600">{n.mac_address}</span> },
    { key: 'hostname', header: zh ? '终端主机名' : 'Client Hostname', renderCell: (n) => <span className="text-xs font-semibold text-gray-500">{n.hostname || '-'}</span> },
    { key: 'dhcp_server', header: zh ? 'DHCP 服务源' : 'DHCP Server', renderCell: (n) => <span className="text-xs font-bold text-indigo-600">{n.dhcp_server}</span> },
    {
      key: 'scope', header: zh ? '地址空间 / DHCP 池' : 'Address Space / DHCP Pool',
      renderCell: (n) => n.scope_pending || n.scope_status === 'scope_unknown' || !n.address_space_id ? (
        <div className="space-y-0.5">
          <span className="inline-flex rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-800">{zh ? '范围待确认' : 'Scope pending'}</span>
          <div className="text-[10px] text-gray-400">{zh ? '不参与自动分配占用' : 'Does not block auto-allocation'}</div>
        </div>
      ) : (
        <div className="space-y-0.5 text-[10px]">
          <div className="font-semibold text-gray-700">{n.address_space_name || n.address_space_id}</div>
          <div className="text-gray-500">{n.pool_name || n.pool_id || (zh ? '未关联池' : 'No pool')}</div>
        </div>
      ),
    },
    {
      key: 'state', header: zh ? '租约状态' : 'Lease State',
      renderCell: (n) => {
        const eff = (n.effective_state || n.lease_state || 'active').toLowerCase();
        const src = (n.source_lease_state || n.lease_state || 'active').toLowerCase();
        return (
          <div className="flex flex-col items-start gap-0.5">
            <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[10px] font-bold border ${eff === 'active' ? 'bg-emerald-50 text-emerald-600 border-emerald-500/10' : 'bg-rose-50 text-rose-600 border-rose-500/10'}`}>
              <span className={`w-1 h-1 rounded-full ${eff === 'active' ? 'bg-emerald-500' : 'bg-rose-500'}`} />{eff.toUpperCase()}
            </span>
            {eff === 'expired' && src === 'active' && <span className="text-[10px] text-amber-700">{zh ? '已过租期（来源仍标记 ACTIVE）' : 'Past lease_end (source ACTIVE)'}</span>}
          </div>
        );
      },
    },
    { key: 'lease_start', header: zh ? '租用生效时间' : 'Lease Started', renderCell: (n) => <span className="font-mono text-[10px] text-gray-500">{n.lease_start || '-'}</span> },
    { key: 'lease_end', header: zh ? '租用过期时间' : 'Lease Expires', renderCell: (n) => <span className="font-mono text-[10px] text-gray-500">{n.lease_end || '-'}</span> },
    {
      key: 'actions', header: zh ? '操作' : 'Actions', align: 'right',
      renderCell: (n) => (canWrite || canDelete) ? (
        <ActionIconGroup label={zh ? '租约操作' : 'Lease actions'}>
          {canWrite && <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => openForm(n)} />}
          {canDelete && <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setDeleteError(''); setShowDeleteConfirm(n.id); }} />}
        </ActionIconGroup>
      ) : null,
    },
  ], [canDelete, canWrite, openForm, zh]);
  return (
    <div className="flex-1 flex flex-col h-full overflow-hidden px-4 py-3 sm:px-6 sm:py-5 space-y-4">
      <PageHero
        icon={Clock}
        title={zh ? 'DHCP 租约分配管理' : 'DHCP Leases'}
        subtitle={zh ? 'DHCP 租约是外部观测，不等同于静态 IP 归属；仅明确关联到外部 DHCP 池时显示所属地址空间' : 'DHCP leases are external observations, not static IP ownership. Address scope is shown only when linked to an external DHCP pool.'}
        actions={
          <div className="flex items-center gap-2">
            <TableExportMenu exportData={exportData} filename="ipam-dhcp-leases" language={zh ? 'zh' : 'en'} disabled={loading || leases.length === 0} />
            {canWrite && (
              <button type="button" onClick={() => openForm(null)} className="flex items-center gap-1.5 px-4 py-2 bg-gradient-to-r from-cyan-500 to-blue-600 hover:from-cyan-600 hover:to-blue-700 text-white rounded-xl text-xs font-bold shadow-lg shadow-cyan-500/20">
                <Plus size={14} />{zh ? '创建租约' : 'Add Lease'}
              </button>
            )}
          </div>
        }
        extras={
          <div className="flex flex-wrap items-center gap-2 w-full md:w-auto">
            <select value={stateFilter} onChange={(e) => { setStateFilter(e.target.value); }} className="w-full sm:w-auto px-3.5 py-1.5 rounded-xl border border-black/5 bg-white text-xs font-semibold text-gray-500 outline-none">
              <option value="all">{zh ? '所有租约状态' : 'All Lease States'}</option>
              <option value="active">ACTIVE (活跃)</option>
              <option value="expired">EXPIRED (过期)</option>
            </select>
            <div className="relative w-full sm:flex-1 md:w-64">
              <Search size={14} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-gray-400" />
              <input type="search" value={search} onChange={(e) => { setSearch(e.target.value); }} placeholder={zh ? '搜索IP、MAC地址、DHCP服务器...' : 'Search DHCP leases...'} className="w-full pl-10 pr-4 py-1.5 text-xs rounded-xl border border-black/5 bg-gray-50/50 outline-none focus:border-cyan-400 focus:bg-white font-medium" />
            </div>
          </div>
        }
      />
      <div className={`flex-1 min-h-0 overflow-hidden ${isMobile ? 'flex flex-col gap-2.5' : ''}`}>
        {isMobile ? (
          <>
            <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
              {loading && leases.length === 0 ? (
                <div className="flex min-h-[160px] items-center justify-center rounded-xl border border-black/5 bg-white text-xs text-gray-500">{zh ? '加载中...' : 'Loading...'}</div>
              ) : loadError ? (
                <div role="alert" className="flex min-h-[160px] flex-col items-center justify-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 text-center text-xs text-rose-700">
                  <span>{loadError}</span>
                  <button type="button" onClick={loadData} className="rounded-lg bg-white px-3 py-1.5 font-semibold text-rose-700">{zh ? '重试' : 'Retry'}</button>
                </div>
              ) : leases.length === 0 ? (
                <div className="flex min-h-[160px] items-center justify-center rounded-xl border border-black/5 bg-white px-4 text-center text-xs text-gray-500">{zh ? '当前无任何DHCP租约分配数据' : 'No active DHCP lease mappings found'}</div>
              ) : (
                <MobileCardList>
                  {leases.map((n) => {
                    const eff = (n.effective_state || n.lease_state || 'active').toLowerCase();
                    const src = (n.source_lease_state || n.lease_state || 'active').toLowerCase();
                    const scopePending = n.scope_pending || n.scope_status === 'scope_unknown' || !n.address_space_id;
                    return (
                      <MobileCard
                        key={n.id}
                        title={<span className="font-mono">{n.address}</span>}
                        subtitle={<span className="font-mono">{n.mac_address || '—'}</span>}
                        badge={
                          <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold ${eff === 'active' ? 'bg-emerald-50 text-emerald-600 border-emerald-500/10' : 'bg-rose-50 text-rose-600 border-rose-500/10'}`}>
                            <span className={`h-1.5 w-1.5 rounded-full ${eff === 'active' ? 'bg-emerald-500' : 'bg-rose-500'}`} />
                            {eff.toUpperCase()}
                          </span>
                        }
                        actions={(canWrite || canDelete) ? (
                          <ActionIconGroup label={zh ? '租约操作' : 'Lease actions'}>
                            {canWrite && <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => openForm(n)} />}
                            {canDelete && <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setDeleteError(''); setShowDeleteConfirm(n.id); }} />}
                          </ActionIconGroup>
                        ) : undefined}
                      >
                        {n.hostname && <MobileCardField label={zh ? '主机名' : 'Hostname'} value={n.hostname} />}
                        <MobileCardField label={zh ? 'DHCP 服务源' : 'DHCP Server'} value={<span className="text-indigo-600">{n.dhcp_server || '-'}</span>} />
                        <MobileCardField label={zh ? '空间 / 池' : 'Space / Pool'} value={scopePending ? (zh ? '范围待确认' : 'Scope pending') : `${n.address_space_name || n.address_space_id} · ${n.pool_name || n.pool_id || (zh ? '未关联池' : 'No pool')}`} />
                        <MobileCardField label={zh ? '租期' : 'Lease'} value={<span className="font-mono">{n.lease_start || '-'} ~ {n.lease_end || '-'}</span>} />
                        {eff === 'expired' && src === 'active' && <p className="text-[11px] text-amber-700">{zh ? '已过租期（来源仍标记 ACTIVE）' : 'Past lease_end (source ACTIVE)'}</p>}
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              )}
            </div>
            <div className="shrink-0 rounded-xl border border-black/5 bg-white px-2 py-1.5">
              <Pagination currentPage={page} totalItems={totalLeases} itemsPerPage={pageSize} onPageChange={setPage} onItemsPerPageChange={(s) => { setPageSize(s); setPage(1); }} language={language} alwaysVisible />
            </div>
          </>
        ) : (
          <VirtualDataTable
            rows={leases}
            columns={columns}
            getRowKey={(n) => n.id}
            loading={loading}
            error={loadError || null}
            onRetry={loadData}
            language={language}
            emptyTitle={zh ? '当前无任何DHCP租约分配数据' : 'No active DHCP lease mappings found'}
            pagination={{ currentPage: page, totalItems: totalLeases, itemsPerPage: pageSize, onPageChange: setPage, onItemsPerPageChange: (s) => { setPageSize(s); setPage(1); }, alwaysVisible: true }}
          />
        )}
      </div>
      <CrudModal
        open={showAddEdit}
        onClose={() => { setShowAddEdit(false); setEditingLease(null); }}
        title={editingLease ? (zh ? '编辑租约' : 'Edit DHCP Lease') : (zh ? '登记租约' : 'Create DHCP Lease')}
        description={zh ? '输入动态分配IP的MAC物理地址绑定与有效期' : 'Enter MAC bindings and lease durations.'}
        size="md"
        language={language}
        submitting={saving}
        error={errorMsg || null}
        submitLabel={zh ? '确认保存' : 'Save'}
        onSubmit={handleSave}
      >
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-3 text-[11px] leading-relaxed text-slate-700">
            {zh ? '租约是 DHCP 来源观测，不会单独占用静态分配地址；需要明确空间时请选择对应的外部 DHCP 池。' : 'A lease is an observation from DHCP and does not independently reserve a static address. Select its external DHCP pool to assign a known scope.'}
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5 sm:col-span-2">
              <label htmlFor="dhcp-lease-address" className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '分配 IP 地址 *' : 'Assigned IP Address *'}</label>
              <input id="dhcp-lease-address" type="text" value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} placeholder="e.g. 10.1.1.21" className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50 outline-none focus:border-cyan-400 focus:bg-white font-medium" />
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <label htmlFor="dhcp-lease-pool" className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '外部 DHCP 地址池（可选）' : 'External DHCP Pool (optional)'}</label>
              <select id="dhcp-lease-pool" aria-label={zh ? '外部 DHCP 地址池' : 'External DHCP Pool'} value={form.pool_id} disabled={isLoadingPools || Boolean(poolLoadError)} onChange={(e) => setForm((c) => ({ ...c, pool_id: e.target.value }))} className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium disabled:opacity-60">
                <option value="">{zh ? '不关联池（范围待确认）' : 'No pool linked (scope pending)'}</option>
                {form.pool_id && !externalPools.some((p) => p.id === form.pool_id) && <option value={form.pool_id}>{zh ? '现有池关联待核验' : 'Existing Pool link needs review'}</option>}
                {externalPools.map((p) => <option key={p.id} value={p.id}>{p.name} · {p.start_ip} – {p.end_ip}</option>)}
              </select>
              {isLoadingPools && <p role="status" className="ml-1 text-[10px] text-gray-500">{zh ? '正在加载外部 DHCP 池…' : 'Loading external DHCP pools…'}</p>}
              {poolLoadError && (
                <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-[10px] font-semibold text-rose-700">
                  <span>{poolLoadError}</span>
                  <button type="button" onClick={() => setPoolRetryCount((c) => c + 1)} disabled={isLoadingPools} className="rounded-lg bg-white px-2.5 py-1 text-rose-700 shadow-sm">{zh ? '重试' : 'Retry'}</button>
                </div>
              )}
              <p className={`ml-1 text-[10px] ${form.pool_id ? 'text-cyan-700' : 'text-amber-700'}`}>
                {form.pool_id ? (zh ? '租约范围由所选外部 DHCP 池确认；该观测仍不会单独阻止静态分配。' : 'The selected external DHCP pool establishes this observation scope; the lease itself still does not block static allocation.') : (zh ? '未关联外部 DHCP 池时，租约范围保持待确认。' : 'Without an external DHCP pool, lease scope remains pending.')}
              </p>
              {!isLoadingPools && !poolLoadError && externalPools.length === 0 && <p className="ml-1 text-[10px] text-gray-500">{zh ? '当前没有可关联的活动外部 DHCP 池。' : 'No active external DHCP pools are available to link.'}</p>}
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <label htmlFor="dhcp-lease-mac" className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '客户端 MAC 物理地址 *' : 'Client MAC Address *'}</label>
              <input id="dhcp-lease-mac" type="text" value={form.mac_address} onChange={(e) => setForm({ ...form, mac_address: e.target.value })} placeholder="e.g. aa:bb:cc:dd:ee:ff" className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50 outline-none focus:border-cyan-400 focus:bg-white font-medium" />
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '终端主机名' : 'Client Hostname'}</label>
              <input type="text" value={form.hostname} onChange={(e) => setForm({ ...form, hostname: e.target.value })} placeholder="e.g. workstation-john" className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50" />
            </div>
            <div className="space-y-1.5">
              <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? 'DHCP 服务源' : 'DHCP Server'}</label>
              <input type="text" value={form.dhcp_server} onChange={(e) => setForm({ ...form, dhcp_server: e.target.value })} placeholder="e.g. Infoblox" className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50" />
            </div>
            <div className="space-y-1.5">
              <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '租约状态' : 'Lease State'}</label>
              <select value={form.lease_state} onChange={(e) => setForm({ ...form, lease_state: e.target.value })} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50">
                <option value="active">ACTIVE</option><option value="expired">EXPIRED</option>
              </select>
            </div>
            <div className="space-y-1.5">
              <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '租约生效时间' : 'Lease Start'}</label>
              <input type="date" value={form.lease_start} onChange={(e) => setForm({ ...form, lease_start: e.target.value })} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50" />
            </div>
            <div className="space-y-1.5">
              <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '租约失效过期时间' : 'Lease Expires'}</label>
              <input type="date" value={form.lease_end} onChange={(e) => setForm({ ...form, lease_end: e.target.value })} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50" />
            </div>
          </div>
        </div>
      </CrudModal>
      <CrudModal
        open={Boolean(showDeleteConfirm)}
        onClose={() => { setShowDeleteConfirm(null); setDeleteError(''); }}
        title={zh ? '删除租约记录？' : 'Delete Lease?'}
        size="sm"
        language={language}
        submitting={deleting}
        error={deleteError || null}
        submitLabel={zh ? '确定删除' : 'Delete'}
        onSubmit={() => { if (showDeleteConfirm) void handleDelete(showDeleteConfirm); }}
      >
        <p className="text-xs text-gray-500 leading-relaxed">{zh ? '确定要手动删除这行DHCP客户端IP租约记录吗？' : 'Are you sure you want to remove this DHCP host lease record?'}</p>
      </CrudModal>
    </div>
  );
};

export default DHCPLeaseTab;

