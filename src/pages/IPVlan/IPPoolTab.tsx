import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { Package, Plus, Trash2, Search, Pencil } from 'lucide-react';
import PageHero from '../../components/PageHero';
import { ActionIconButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { CrudModal } from '../../components/ui/CrudModal';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { TableExportMenu } from '../../components/ui/TableExportMenu';
import { VirtualDataTable, type VirtualColumnDef } from '../../components/ui/VirtualDataTable';
import Pagination from '../../components/Pagination';
import { useIsMobile } from '../../hooks/useIsMobile';
import { authHeaders } from '../../api/http';
import { buildVisibleIpamExportData, fetchAllIpamExportItems } from './ipamExport';
import { cachedIpamFetchJson } from './ipamReferenceCache';

type IPPoolManagementMode = 'local_static' | 'reserved' | 'external_dhcp' | 'external_other';

interface IPPool {
  id: string;
  revision: number;
  name: string;
  prefix_id: string;
  prefix: string;
  prefix_name: string | null;
  start_ip: string;
  end_ip: string;
  description: string;
  status: string;
  management_mode: IPPoolManagementMode | null;
  allocation_allowed: boolean | number | null;
  mark_populated: boolean | number | null;
  mark_utilized: boolean | number | null;
  policy_pending?: boolean;
  tenant_id: string;
  tenant_name: string | null;
  total_ips: number;
  used_ips: number;
  utilization: number;
}

interface Prefix { id: string; prefix: string; name: string; tenant_id?: string;}

const isEnabled = (v: boolean | number | null | undefined) => v === true || v === 1;
const isActivePool = (s: string | null | undefined) => String(s || '').trim().toLowerCase() === 'active';

const poolStatusLabel = (status: string | null | undefined, zh: boolean) => {
  const n = String(status || '').trim().toLowerCase();
  if (n === 'active') return zh ? '启用' : 'Active';
  if (n === 'reserved') return zh ? '保留' : 'Reserved';
  if (n === 'deprecated') return zh ? '已弃用' : 'Deprecated';
  return zh ? '未知' : 'Unknown';
};

const poolModeLabel = (mode: IPPoolManagementMode | null | undefined, zh: boolean) => {
  if (mode === 'local_static') return zh ? '本地静态' : 'Local static';
  if (mode === 'reserved') return zh ? '保留范围' : 'Reserved range';
  if (mode === 'external_dhcp') return zh ? '外部 DHCP' : 'External DHCP';
  if (mode === 'external_other') return zh ? '外部管理' : 'Externally managed';
  return zh ? '策略待确认' : 'Policy pending';
};

const localAllocationLabel = (
  pool: Pick<IPPool, 'management_mode' | 'allocation_allowed' | 'mark_populated' | 'policy_pending' | 'status'>,
  zh: boolean,
) => {
  if (pool.policy_pending || !pool.management_mode) return zh ? '受限' : 'Restricted';
  if (!isActivePool(pool.status)) return zh ? '暂停' : 'Paused';
  if (pool.management_mode === 'local_static' && isEnabled(pool.allocation_allowed) && !isEnabled(pool.mark_populated)) {
    return zh ? '允许' : 'Allowed';
  }
  return zh ? '受限' : 'Restricted';
};

const getUtilColor = (u: number) => (u < 60 ? 'from-emerald-400 to-green-500' : u < 80 ? 'from-amber-400 to-orange-500' : 'from-rose-400 to-red-500');

const getStatusPresentation = (status: string) => {
  const n = String(status || '').toLowerCase();
  if (n === 'active') return { badge: 'bg-emerald-50 text-emerald-700 border-emerald-500/10', dot: 'bg-emerald-500' };
  if (n === 'reserved') return { badge: 'bg-amber-50 text-amber-700 border-amber-500/10', dot: 'bg-amber-500' };
  if (n === 'deprecated' || n === 'released') return { badge: 'bg-slate-100 text-slate-600 border-slate-300', dot: 'bg-slate-400' };
  return { badge: 'bg-slate-50 text-slate-600 border-slate-300', dot: 'bg-slate-400' };
};

interface IPPoolTabProps { language: string; t: (key: string) => string; prefixId?: string; embedded?: boolean; currentUserRole?: string; }

const INPUT_CLS = 'w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 outline-none focus:border-cyan-400 focus:bg-white transition-all font-medium bg-gray-50/50';
const LABEL_CLS = 'text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1';

const unwrapList = <T,>(payload: unknown): T[] => {
  if (Array.isArray(payload)) return payload as T[];
  if (!payload || typeof payload !== 'object') return [];
  const root = payload as { data?: unknown; items?: unknown };
  if (Array.isArray(root.items)) return root.items as T[];
  if (Array.isArray(root.data)) return root.data as T[];
  if (root.data && typeof root.data === 'object') return unwrapList<T>(root.data);
  return [];
};

const IPPoolTab: React.FC<IPPoolTabProps> = ({ language, prefixId = '', embedded = false, currentUserRole }) => {
  const isMobile = useIsMobile();
  const zh = language === 'zh';
  const normalizedRole = (currentUserRole || '').trim().toLowerCase();
  const isAdmin = !currentUserRole || normalizedRole === 'administrator' || normalizedRole === 'admin';
  const canWrite = isAdmin || normalizedRole === 'operator';
  const tableRef = useRef<HTMLTableElement>(null);
  const [pools, setPools] = useState<IPPool[]>([]);
  const [prefixes, setPrefixes] = useState<Prefix[]>([]);
  const [prefixLoadError, setPrefixLoadError] = useState('');
  const [loading, setLoading] = useState(true);
  const hasLoadedPools = useRef(false);
  const poolRequestRef = useRef<AbortController | null>(null);
  const poolRequestSeq = useRef(0);
  const prefixRequestRef = useRef<AbortController | null>(null);
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [pageState, setPageState] = useState({ page: 1, prefixId, q: '' });
  const page = pageState.prefixId === prefixId && pageState.q === debouncedSearch ? pageState.page : 1;
  const setPage = useCallback((nextPage: number) => {
    setPageState({ page: nextPage, prefixId, q: debouncedSearch });
  }, [prefixId, debouncedSearch]);
  const [pageSize, setPageSize] = useState(10);
  const [totalPools, setTotalPools] = useState(0);
  const [loadError, setLoadError] = useState('');
  const [showAddEdit, setShowAddEdit] = useState(false);
  const [editingPool, setEditingPool] = useState<IPPool | null>(null);
  const [showAdvancedFields, setShowAdvancedFields] = useState(false);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [form, setForm] = useState({
    name: '',
    prefix_id: '',
    start_ip: '',
    end_ip: '',
    description: '',
    status: 'active',
    management_mode: '' as IPPoolManagementMode | '',
    allocation_allowed: false,
    mark_populated: false,
    mark_utilized: false,
  });
  const [errorMsg, setErrorMsg] = useState('');
  const pendingCreateRequest = useRef<{ fingerprint: string; key: string } | null>(null);
  const tableContainerRef = useRef<HTMLDivElement>(null);
  const getCreateIdempotencyKey = (payload: unknown) => {
    const fingerprint = JSON.stringify(payload);
    if (!pendingCreateRequest.current || pendingCreateRequest.current.fingerprint !== fingerprint) {
      pendingCreateRequest.current = {
        fingerprint,
        key: globalThis.crypto?.randomUUID?.() || `ipam-${Date.now()}-${Math.random().toString(36).slice(2)}`,
      };
    }
    return pendingCreateRequest.current.key;
  };
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [search]);
  const loadPrefixes = useCallback(async (forceRefresh = false) => {
    prefixRequestRef.current?.abort();
    const controller = new AbortController();
    prefixRequestRef.current = controller;
    setPrefixLoadError('');
    try {
      const result = await cachedIpamFetchJson('/api/ipam/subnets?include_metrics=false', {
        headers: authHeaders(),
        signal: controller.signal,
        forceRefresh,
      });
      if (controller.signal.aborted || prefixRequestRef.current !== controller) return;
      if (!result.ok) {
        setPrefixes([]);
        setPrefixLoadError(
          result.status === 401
            ? (zh ? '登录已过期，无法加载所属网段。' : 'Your session has expired; parent prefixes could not be loaded.')
            : result.status === 403
              ? (zh ? '当前账号没有查看所属网段的权限。' : 'You do not have permission to view parent prefixes.')
              : (zh ? '加载所属网段失败，请重试。' : 'Failed to load parent prefixes. Please retry.'),
        );
        return;
      }
      setPrefixes(unwrapList<Prefix>(result.data));
    } catch (e) {
      if (controller.signal.aborted || (e instanceof DOMException && e.name === 'AbortError')) return;
      console.error(e);
      setPrefixLoadError(zh ? '加载所属网段失败，请重试。' : 'Failed to load parent prefixes. Please retry.');
    } finally {
      if (prefixRequestRef.current === controller) prefixRequestRef.current = null;
    }
  }, [zh]);
  const loadData = useCallback(async () => {
    poolRequestRef.current?.abort();
    const controller = new AbortController();
    poolRequestRef.current = controller;
    const seq = ++poolRequestSeq.current;
    if (!hasLoadedPools.current) setLoading(true);
    setLoadError('');
    let poolsLoaded = false;
    try {
      const poolQuery = new URLSearchParams({ q: debouncedSearch, page: String(page), page_size: String(pageSize) });
      if (prefixId) poolQuery.set('prefix_id', prefixId);
      const poolRes = await fetch(`/api/ipam/pools?${poolQuery.toString()}`, { headers: authHeaders(), signal: controller.signal });
      if (controller.signal.aborted || seq !== poolRequestSeq.current) return;
      if (!poolRes.ok) {
        setPools([]);
        setTotalPools(0);
        setLoadError(
          poolRes.status === 401
            ? (zh ? '登录已过期，请重新登录后重试。' : 'Your session has expired. Sign in and retry.')
            : poolRes.status === 403
              ? (zh ? '当前账号没有查看地址池的权限。' : 'You do not have permission to view IP pools.')
              : (zh ? '加载地址池失败，请重试。' : 'Failed to load IP pools. Please retry.'),
        );
      } else {
        const payload = await poolRes.json().catch(() => null);
        if (controller.signal.aborted || seq !== poolRequestSeq.current) return;
        const data = payload?.data && !Array.isArray(payload.data) ? payload.data : payload;
        const nextItems = Array.isArray(data) ? data : (Array.isArray(data?.items) ? data.items : []);
        const nextTotal = Array.isArray(data) ? data.length : Number(data?.total || 0);
        const maxPage = Math.max(1, Math.ceil(nextTotal / Math.max(1, pageSize)));
        if (page > maxPage) {
          setPage(maxPage);
          return;
        }
        setPools(nextItems);
        setTotalPools(nextTotal);
        poolsLoaded = true;
      }
    } catch (e) {
      if (controller.signal.aborted || seq !== poolRequestSeq.current || (e instanceof DOMException && e.name === 'AbortError')) return;
      console.error(e);
      setPools([]);
      setTotalPools(0);
      setLoadError(zh ? '加载地址池失败，请检查网络后重试。' : 'Failed to load IP pools. Check the connection and retry.');
    } finally {
      if (poolsLoaded) hasLoadedPools.current = true;
      if (!controller.signal.aborted && seq === poolRequestSeq.current) setLoading(false);
    }
  }, [debouncedSearch, page, pageSize, prefixId, setPage, zh]);
  useEffect(() => {
    void loadData();
    return () => { poolRequestRef.current?.abort(); };
  }, [loadData]);
  useEffect(() => {
    void loadPrefixes();
    return () => { prefixRequestRef.current?.abort(); };
  }, [loadPrefixes]);
  useEffect(() => {
    if (showAddEdit && prefixes.length === 0) void loadPrefixes();
  }, [showAddEdit, prefixes.length, loadPrefixes]);
  const openForm = useCallback((poolItem: IPPool | null = null) => {
    if (!canWrite) return;
    setErrorMsg('');
    setShowAdvancedFields(Boolean(poolItem));
    pendingCreateRequest.current = null;
    setEditingPool(poolItem);
    setForm(
      poolItem
        ? {
            name: poolItem.name,
            prefix_id: poolItem.prefix_id,
            start_ip: poolItem.start_ip,
            end_ip: poolItem.end_ip,
            description: poolItem.description || '',
            status: poolItem.status || '',
            management_mode: poolItem.management_mode || '',
            allocation_allowed: poolItem.management_mode === 'local_static' && isEnabled(poolItem.allocation_allowed),
            mark_populated: isEnabled(poolItem.mark_populated),
            mark_utilized: isEnabled(poolItem.mark_utilized),
          }
        : {
            name: '',
            prefix_id: prefixId || '',
            start_ip: '',
            end_ip: '',
            description: '',
            status: 'active',
            management_mode: '',
            allocation_allowed: false,
            mark_populated: false,
            mark_utilized: false,
          },
    );
    setShowAddEdit(true);
  }, [canWrite, prefixId]);
  const handleSave = async () => {
    if (!canWrite || saving) return;
    setErrorMsg('');
    if (!form.name || !form.prefix_id || !form.start_ip || !form.end_ip) {
      setErrorMsg(zh ? '请填写所有必填字段' : 'Please fill all required fields');
      return;
    }
    if (!form.management_mode) {
      setErrorMsg(zh ? '请选择地址池管理方式' : 'Select a pool management mode');
      return;
    }
    if (!form.status) {
      setErrorMsg(zh ? '请选择地址池生命周期状态' : 'Select a pool lifecycle status');
      return;
    }
    setSaving(true);
    try {
      const url = editingPool ? `/api/ipam/pools/${editingPool.id}` : '/api/ipam/pools';
      const requestBody = {
        ...form,
        allocation_allowed: form.management_mode === 'local_static' && form.allocation_allowed,
        ...(editingPool ? { expected_revision: editingPool.revision } : {}),
      };
      const res = await fetch(url, {
        method: editingPool ? 'PUT' : 'POST',
        headers: {'Content-Type': 'application/json', ...authHeaders(), ...(!editingPool ? { 'Idempotency-Key': getCreateIdempotencyKey(requestBody) } : {}),},
        body: JSON.stringify(requestBody),
      });
      if (res.ok) {
        if (!editingPool) pendingCreateRequest.current = null;
        setShowAddEdit(false);
        setEditingPool(null);
        void loadData();
      } else {
        const err = await res.json().catch(() => ({}));
        setErrorMsg(typeof err?.detail === 'string' && err.detail.trim() ? err.detail : (zh ? '操作失败' : 'Operation failed'));
      }
    } catch {
      setErrorMsg(zh ? '网络请求错误' : 'Network request error');
    } finally {
      setSaving(false);
    }
  };
  const handleDelete = async (id: string) => {
    if (!canWrite || deleting) return;
    const pool = pools.find((item) => item.id === id);
    if (!pool) return;
    setDeleting(true);
    setDeleteError('');
    try {
      const query = new URLSearchParams({ expected_revision: String(pool.revision) });
      const res = await fetch(`/api/ipam/pools/${encodeURIComponent(id)}?${query.toString()}`, { method: 'DELETE', headers: authHeaders() });
      if (res.ok) {
        setShowDeleteConfirm(null);
        if (pools.length === 1 && page > 1) setPage(page - 1);
        else void loadData();
      } else {
        const err = await res.json().catch(() => ({}));
        setDeleteError(typeof err?.detail === 'string' && err.detail.trim() ? err.detail : (zh ? '删除失败，请重试。' : 'Failed to delete pool. Please retry.'));
      }
    } catch (e) {
      console.error(e);
      setDeleteError(zh ? '网络请求错误，删除未完成。' : 'Network error. Deletion was not completed.');
    } finally {
      setDeleting(false);
    }
  };
  const formatPoolPolicyText = useCallback((p: IPPool) => {
    const mode = poolModeLabel(p.management_mode, zh);
    const pending = Boolean(p.policy_pending) || !p.management_mode;
    const details = [
      `${zh ? '本地分配' : 'Local allocation'}: ${localAllocationLabel(p, zh)}`,
      `${zh ? '单 IP 登记' : 'Single IP registration'}: ${isEnabled(p.mark_populated) ? (zh ? '禁止' : 'Blocked') : (zh ? '未禁止' : 'Not blocked')}`,
      `${zh ? '计入整段利用率' : 'Count full range'}: ${isEnabled(p.mark_utilized) ? (zh ? '是' : 'Yes') : (zh ? '否' : 'No')}`,
    ];
    const warning = pending
      ? (zh ? '策略未确认，分配受限' : 'Policy pending; allocations are restricted')
      : isActivePool(p.status)
        ? ''
        : (zh
          ? `生命周期状态为${poolStatusLabel(p.status, zh)}，当前暂停分配`
          : `Lifecycle status is ${poolStatusLabel(p.status, zh)}; allocation is paused`);
    return [mode, ...details, warning].filter(Boolean).join(' · ');
  }, [zh]);
  const exportData = useCallback(async () => {
    const params = new URLSearchParams({ q: search.trim() });
    if (prefixId) params.set('prefix_id', prefixId);
    const allPools = await fetchAllIpamExportItems<IPPool>('/api/ipam/pools', params);
    const tableEl = tableContainerRef.current?.querySelector('table') ?? tableRef.current;
    return buildVisibleIpamExportData(tableEl, [
      { header: zh ? '地址池名称' : 'Pool Name', value: (p) => p.name },
      { header: zh ? '所属前缀' : 'Parent Prefix', value: (p) => p.prefix || '-' },
      { header: zh ? '起始IP' : 'Start IP', value: (p) => p.start_ip },
      { header: zh ? '结束IP' : 'End IP', value: (p) => p.end_ip },
      { header: zh ? '管理/分配策略' : 'Management / Allocation', value: (p) => formatPoolPolicyText(p) },
      { header: zh ? '已用IP数' : 'Used IPs', value: (p) => p.used_ips },
      { header: zh ? '总IP数' : 'Total IPs', value: (p) => p.total_ips },
      { header: zh ? '状态' : 'Status', value: (p) => String(p.status || 'unknown').toUpperCase() },
      { header: zh ? '利用率' : 'Utilization', value: (p) => `${p.utilization}%` },
    ], allPools);
  }, [formatPoolPolicyText, prefixId, search, zh]);
  const columns = useMemo<VirtualColumnDef<IPPool>[]>(() => [
    { key: 'name', header: zh ? '地址池名称' : 'Pool Name', renderCell: (n) => <span className="text-sm font-semibold text-gray-800">{n.name}</span> },
    { key: 'prefix', header: zh ? '所属前缀' : 'Parent Prefix', renderCell: (n) => <span className="text-xs font-mono font-bold text-cyan-600">{n.prefix}</span> },
    { key: 'start_ip', header: zh ? '起始IP' : 'Start IP', renderCell: (n) => <span className="font-mono text-xs text-gray-700">{n.start_ip}</span> },
    { key: 'end_ip', header: zh ? '结束IP' : 'End IP', renderCell: (n) => <span className="font-mono text-xs text-gray-700">{n.end_ip}</span> },
    {
      key: 'policy',
      header: zh ? '管理/分配策略' : 'Management / Allocation',
      className: 'min-w-56',
      renderCell: (n) => {
        const policyPending = Boolean(n.policy_pending) || !n.management_mode;
        const lifecyclePaused = !isActivePool(n.status);
        return (
          <div className="space-y-1.5 text-[10px]">
            <span data-export-primary className="sr-only">{formatPoolPolicyText(n)}</span>
            <span className={`inline-flex rounded-full border px-2 py-0.5 font-bold ${policyPending ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-slate-200 bg-slate-50 text-slate-700'}`}>
              {poolModeLabel(n.management_mode, zh)}
            </span>
            <div className="flex flex-wrap gap-x-2 gap-y-0.5 text-gray-600">
              <span>{zh ? '本地分配' : 'Local allocation'}: {localAllocationLabel(n, zh)}</span>
              <span>{zh ? '单 IP 登记' : 'Single IP registration'}: {isEnabled(n.mark_populated) ? (zh ? '禁止' : 'Blocked') : (zh ? '未禁止' : 'Not blocked')}</span>
              <span>{zh ? '计入整段利用率' : 'Count full range'}: {isEnabled(n.mark_utilized) ? (zh ? '是' : 'Yes') : (zh ? '否' : 'No')}</span>
            </div>
            {policyPending && <div className="font-semibold text-amber-700">{zh ? '策略未确认，分配受限' : 'Policy pending; allocations are restricted'}</div>}
            {!policyPending && lifecyclePaused && (
              <div className="font-semibold text-amber-700">
                {zh ? `生命周期状态为${poolStatusLabel(n.status, zh)}，当前暂停分配` : `Lifecycle status is ${poolStatusLabel(n.status, zh)}; allocation is paused`}
              </div>
            )}
          </div>
        );
      },
    },
    { key: 'used_ips', header: zh ? '已用IP数' : 'Used IPs', renderCell: (n) => <span className="text-xs text-gray-600 font-semibold">{n.used_ips}</span> },
    { key: 'total_ips', header: zh ? '总IP数' : 'Total IPs', renderCell: (n) => <span className="text-xs text-gray-600 font-semibold">{n.total_ips}</span> },
    {
      key: 'status',
      header: zh ? '状态' : 'Status',
      renderCell: (n) => {
        const pres = getStatusPresentation(n.status);
        return (
          <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border text-[11px] font-bold ${pres.badge}`}>
            <span className={`w-1 h-1 rounded-full ${pres.dot}`} />
            {String(n.status || 'unknown').toUpperCase()}
          </span>
        );
      },
    },
    {
      key: 'utilization',
      header: zh ? '利用率' : 'Utilization',
      renderCell: (n) => (
        <div className="flex flex-col gap-1 w-24">
          <span className="text-xs font-semibold tabular-nums text-[var(--ui-fg)]">{n.utilization}%</span>
          <div className="w-full h-1.5 bg-gray-100 rounded-full overflow-hidden">
            <div className={`h-full rounded-full bg-gradient-to-r ${getUtilColor(n.utilization)}`} style={{ width: `${n.utilization}%` }} />
          </div>
        </div>
      ),
    },
    {
      key: 'actions',
      header: zh ? '操作' : 'Actions',
      align: 'right',
      renderCell: (n) => canWrite ? (
        <ActionIconGroup label={zh ? '地址池操作' : 'Pool actions'}>
          <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => openForm(n)} />
          <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setDeleteError(''); setShowDeleteConfirm(n.id); }} />
        </ActionIconGroup>
      ) : null,
    },
  ], [canWrite, formatPoolPolicyText, openForm, zh]);
  const activePrefix = prefixId ? prefixes.find((item) => item.id === prefixId) : undefined;
  const searchInput = (
    <div className={`relative w-full ${embedded ? 'md:w-72' : 'md:w-64'}`}>
      <Search size={14} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-gray-400" />
      <input
        type="search"
        value={search}
        onChange={(e) => { setSearch(e.target.value); }}
        placeholder={zh ? '搜索地址池名称、网段...' : 'Search pools...'}
        className={`w-full pl-10 pr-4 ${embedded ? 'py-2' : 'py-1.5'} text-xs rounded-xl border border-black/5 bg-gray-50/50 outline-none focus:border-cyan-400 focus:bg-white transition-all font-medium`}
      />
    </div>
  );
  const headerActions = (
    <div className="flex items-center gap-2">
      <TableExportMenu tableRef={tableRef} exportData={exportData} filename="ipam-address-pools" language={zh ? 'zh' : 'en'} disabled={loading || pools.length === 0} />
      {canWrite && (
        <button
          type="button"
          onClick={() => openForm(null)}
          className={`flex items-center gap-1.5 ${embedded ? 'px-3' : 'px-4'} py-2 bg-gradient-to-r from-cyan-500 to-blue-600 hover:from-cyan-600 hover:to-blue-700 text-white rounded-xl text-xs font-bold shadow-lg shadow-cyan-500/20 active:scale-95 transition-all`}
        >
          <Plus size={14} />
          {zh ? '创建地址池' : 'Create Pool'}
        </button>
      )}
    </div>
  );
  return (
    <div className={embedded ? 'w-full min-h-0 flex flex-col gap-3' : 'flex-1 flex flex-col h-full overflow-hidden px-4 py-3 sm:px-6 sm:py-5 space-y-4'}>
      {embedded ? (
        <div className="shrink-0 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-bold text-gray-900">{zh ? '地址池 / 分配范围' : 'Address Pools / Allocation Ranges'}</h3>
              <p className="mt-1 text-[10px] text-gray-500"> {zh ? '管理当前网段中的连续地址范围。' : 'Manage contiguous address ranges within this prefix.'} </p>
            </div>
            {headerActions}
          </div>
          {searchInput}
        </div>
      ) : (
        <PageHero
          icon={Package}
          title={zh ? 'IP地址池管理' : 'IP Pool Management'}
          subtitle={zh ? '登记网段内的连续 IP 范围并查看利用率；此处不配置或下发 DHCP 租约' : 'Record IP ranges and utilization; DHCP lease assignment is not configured here.'}
          actions={headerActions}
          extras={searchInput}
        />
      )}
      {loadError && (
        <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-xs font-semibold text-rose-700">
          <span>{loadError}</span>
          <button type="button" onClick={loadData} className="shrink-0 rounded-lg bg-white px-3 py-1.5 text-rose-700 shadow-sm hover:bg-rose-100"> {zh ? '重试' : 'Retry'} </button>
        </div>
      )}
      <div ref={tableContainerRef} className={`flex-1 min-h-0 ${isMobile ? 'flex flex-col gap-2.5 overflow-hidden' : `bg-white ${embedded ? 'rounded-2xl' : 'rounded-[28px]'} border border-black/5 shadow-[0_16px_36px_rgba(11,35,64,0.06)] overflow-hidden flex flex-col`}`}>
        {isMobile ? (
          <>
            <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
              {loading && pools.length === 0 ? (
                <div className="flex min-h-[160px] items-center justify-center rounded-xl border border-black/5 bg-white text-xs text-gray-500">{zh ? '加载中...' : 'Loading...'}</div>
              ) : pools.length === 0 ? (
                <div className="flex min-h-[160px] items-center justify-center rounded-xl border border-black/5 bg-white px-4 text-center text-xs text-gray-500">{zh ? '暂无地址范围记录' : 'No address ranges configured'}</div>
              ) : (
                <MobileCardList>
                  {pools.map((n) => {
                    const pres = getStatusPresentation(n.status);
                    const policyPending = Boolean(n.policy_pending) || !n.management_mode;
                    const lifecyclePaused = !isActivePool(n.status);
                    return (
                      <MobileCard
                        key={n.id}
                        title={n.name}
                        subtitle={<span className="font-mono text-cyan-700">{n.prefix || '—'}</span>}
                        badge={
                          <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold ${pres.badge}`}>
                            <span className={`h-1.5 w-1.5 rounded-full ${pres.dot}`} />
                            {String(n.status || 'unknown').toUpperCase()}
                          </span>
                        }
                        actions={canWrite ? (
                          <ActionIconGroup label={zh ? '地址池操作' : 'Pool actions'}>
                            <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => openForm(n)} />
                            <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setDeleteError(''); setShowDeleteConfirm(n.id); }} />
                          </ActionIconGroup>
                        ) : undefined}
                      >
                        <MobileCardField label={zh ? '地址范围' : 'Range'} value={<span className="font-mono">{n.start_ip} – {n.end_ip}</span>} />
                        <MobileCardField label={zh ? '管理方式' : 'Mode'} value={poolModeLabel(n.management_mode, zh)} />
                        <MobileCardField label={zh ? '本地分配' : 'Allocation'} value={localAllocationLabel(n, zh)} />
                        <MobileCardField label={zh ? '容量' : 'Usage'} value={<span className="tabular-nums">{n.used_ips} / {n.total_ips} ({n.utilization}%)</span>} />
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-gray-100">
                          <div className={`h-full rounded-full bg-gradient-to-r ${getUtilColor(n.utilization)}`} style={{ width: `${n.utilization}%` }} />
                        </div>
                        {policyPending && <p className="text-[11px] font-semibold text-amber-700">{zh ? '策略未确认，分配受限' : 'Policy pending; allocations are restricted'}</p>}
                        {!policyPending && lifecyclePaused && <p className="text-[11px] font-semibold text-amber-700">{zh ? `生命周期状态为${poolStatusLabel(n.status, zh)}，当前暂停分配` : `Lifecycle status is ${poolStatusLabel(n.status, zh)}; allocation is paused`}</p>}
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              )}
            </div>
            <div className="shrink-0 rounded-xl border border-black/5 bg-white px-2 py-1.5">
              <Pagination
                currentPage={page}
                totalItems={totalPools}
                itemsPerPage={pageSize}
                onPageChange={setPage}
                onItemsPerPageChange={(size) => { setPageSize(size); setPage(1); }}
                language={language}
                alwaysVisible
              />
            </div>
          </>
        ) : (
          <VirtualDataTable<IPPool>
            rows={pools}
            columns={columns}
            getRowKey={(node) => node.id}
            language={language}
            loading={loading}
            emptyTitle={zh ? '暂无地址范围记录' : 'No address ranges configured'}
            className="flex-1 min-h-0"
            pagination={{
              currentPage: page,
              totalItems: totalPools,
              itemsPerPage: pageSize,
              onPageChange: setPage,
              onItemsPerPageChange: (size) => { setPageSize(size); setPage(1); },
              alwaysVisible: true,
            }}
          />
        )}
      </div>
      <CrudModal
        open={showAddEdit}
        onClose={() => { setShowAddEdit(false); setEditingPool(null); }}
        title={editingPool ? (zh ? '编辑地址池' : 'Edit IP Pool') : (zh ? '新建地址池' : 'Create IP Pool')}
        description={zh ? '登记一个 IP 地址范围并统计使用情况' : 'Record an IP range and track its utilization.'}
        language={language}
        size="md"
        submitting={saving}
        submitLabel={zh ? '确认保存' : 'Save'}
        cancelLabel={zh ? '取消' : 'Cancel'}
        error={errorMsg || null}
        onSubmit={handleSave}
      >
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="sm:col-span-2 rounded-xl border border-cyan-100 bg-cyan-50/60 px-3.5 py-3 text-xs leading-relaxed text-cyan-900">
              {zh
                ? '明确地址范围由谁管理、本地是否允许分配，以及范围是否计入利用率。外部 DHCP 租约不会在此配置。'
                : 'Set who manages the range, whether local allocation is allowed, and how utilization is counted. DHCP leases are not configured here.'}
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <label htmlFor="pool-name" className={LABEL_CLS}>{zh ? '地址池名称 *' : 'Pool Name *'}</label>
              <input id="pool-name" type="text" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder={zh ? '例如：办公区静态分配范围' : 'e.g. Office static allocation range'} className={INPUT_CLS} />
            </div>
            {!prefixId ? (
              <div className="space-y-1.5 sm:col-span-2">
                <label htmlFor="pool-prefix" className={LABEL_CLS}>{zh ? '所属网段 *' : 'Prefix *'}</label>
                <select id="pool-prefix" value={form.prefix_id} onChange={(e) => setForm({ ...form, prefix_id: e.target.value })} className={INPUT_CLS}>
                  <option value="">{zh ? '请选择网段' : 'Select a prefix'}</option>
                  {prefixes.map((item) => (
                    <option key={item.id} value={item.id}>{item.prefix} {item.name ? `(${item.name})` : ''}</option>
                  ))}
                </select>
                {prefixLoadError && (
                  <div role="alert" className="flex items-center justify-between gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-[10px] font-semibold text-rose-700">
                    <span>{prefixLoadError}</span>
                    <button type="button" onClick={() => void loadPrefixes(true)} className="rounded bg-white px-2 py-0.5 text-rose-700 shadow-sm">{zh ? '重试' : 'Retry'}</button>
                  </div>
                )}
              </div>
            ) : (
              <div className="sm:col-span-2 rounded-xl border border-gray-200 bg-gray-50 px-4 py-3">
                <div className="text-[10px] font-semibold text-gray-400">{zh ? '所属网段' : 'Prefix'}</div>
                <div className="mt-1 font-mono text-sm font-bold text-gray-800">
                  {activePrefix?.prefix || prefixId}
                  {activePrefix?.name && <span className="ml-2 font-sans text-xs font-medium text-gray-500">{activePrefix.name}</span>}
                </div>
              </div>
            )}
            <div className="space-y-1.5">
              <label htmlFor="pool-start-ip" className={LABEL_CLS}>{zh ? '起始 IP 地址 *' : 'Start IP *'}</label>
              <input id="pool-start-ip" type="text" value={form.start_ip} onChange={(e) => setForm({ ...form, start_ip: e.target.value })} placeholder="e.g. 10.1.1.100" className={INPUT_CLS} />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="pool-end-ip" className={LABEL_CLS}>{zh ? '结束 IP 地址 *' : 'End IP *'}</label>
              <input id="pool-end-ip" type="text" value={form.end_ip} onChange={(e) => setForm({ ...form, end_ip: e.target.value })} placeholder="e.g. 10.1.1.200" className={INPUT_CLS} />
            </div>
            {editingPool && (Boolean(editingPool.policy_pending) || !editingPool.management_mode) && (
              <div role="status" className="sm:col-span-2 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-3 text-xs leading-relaxed text-amber-900">
                {zh
                  ? '此地址池的管理策略尚未确认，因此本地分配受限。请选择并保存明确策略后再使用。'
                  : 'This pool has no confirmed management policy, so local allocation is restricted. Select and save an explicit policy before using it.'}
              </div>
            )}
            {!isActivePool(form.status) && (
              <div role="status" className="sm:col-span-2 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-3 text-xs leading-relaxed text-amber-900">
                {zh
                  ? `当前生命周期状态为${poolStatusLabel(form.status, zh)}，此状态下地址池暂停参与分配。管理方式和分配策略会保留；将状态改为启用后才会生效。`
                  : `The current lifecycle status is ${poolStatusLabel(form.status, zh)}. Allocation is paused while the pool is not active. Its management mode and allocation policy are preserved and take effect only when status is set to Active.`}
              </div>
            )}
            <div className="space-y-1.5 sm:col-span-2">
              <label htmlFor="pool-management-mode" className={LABEL_CLS}>{zh ? '管理方式 *' : 'Management Mode *'}</label>
              <select
                id="pool-management-mode"
                value={form.management_mode}
                onChange={(e) => {
                  const mode = e.target.value as IPPoolManagementMode | '';
                  setForm((c) => ({ ...c, management_mode: mode, allocation_allowed: mode === 'local_static' ? c.allocation_allowed : false }));
                }}
                className={INPUT_CLS}
              >
                <option value="">{zh ? '请选择管理方式' : 'Select a management mode'}</option>
                <option value="local_static">{zh ? '本地静态分配' : 'Local static allocation'}</option>
                <option value="reserved">{zh ? '保留范围' : 'Reserved range'}</option>
                <option value="external_dhcp">{zh ? '外部 DHCP 管理' : 'Managed by external DHCP'}</option>
                <option value="external_other">{zh ? '其他外部系统管理' : 'Managed by another external system'}</option>
              </select>
              <p className="ml-1 text-[10px] leading-relaxed text-gray-500">
                {zh ? '管理方式决定范围的所有权；它与利用率统计和单 IP 登记规则分开设置。' : 'Management mode describes who controls the range; utilization and single-IP registration are configured separately.'}
              </p>
            </div>
            <label className={`sm:col-span-2 flex items-start gap-3 rounded-xl border px-3.5 py-3 ${form.management_mode === 'local_static' ? 'border-gray-200 bg-white' : 'border-gray-100 bg-gray-50'}`}>
              <input
                type="checkbox"
                checked={form.management_mode === 'local_static' && form.allocation_allowed}
                disabled={form.management_mode !== 'local_static'}
                onChange={(e) => setForm((c) => ({ ...c, allocation_allowed: e.target.checked }))}
                aria-label={zh ? '允许本地静态分配' : 'Allow local static allocation'}
                className="mt-0.5 accent-cyan-600 disabled:cursor-not-allowed"
              />
              <span className="space-y-0.5">
                <span className="block text-xs font-semibold text-gray-800">{zh ? '允许本地静态分配' : 'Allow local static allocation'}</span>
                <span className="block text-[10px] leading-relaxed text-gray-500">
                  {form.management_mode === 'local_static'
                    ? (zh ? '只有本地静态范围可以开启；默认关闭。' : 'Only local static ranges can enable this; default is off.')
                    : (zh ? '保留或外部管理范围不允许本地静态分配。' : 'Reserved and externally managed ranges cannot be allocated locally.')}
                </span>
              </span>
            </label>
            <label className="sm:col-span-2 flex items-start gap-3 rounded-xl border border-gray-200 bg-white px-3.5 py-3">
              <input
                type="checkbox"
                checked={form.mark_populated}
                onChange={(e) => setForm((c) => ({ ...c, mark_populated: e.target.checked }))}
                aria-label={zh ? '禁止在范围内创建单个 IP 地址' : 'Prevent individual IP registration in this range'}
                className="mt-0.5 accent-cyan-600"
              />
              <span className="space-y-0.5">
                <span className="block text-xs font-semibold text-gray-800">{zh ? '禁止创建单个 IP 地址' : 'Prevent individual IP registration'}</span>
                <span className="block text-[10px] leading-relaxed text-gray-500">
                  {zh ? '独立控制范围内是否允许逐个登记 IP。' : 'Independently controls whether individual IPs can be registered in this range.'}
                </span>
              </span>
            </label>
            <label className="sm:col-span-2 flex items-start gap-3 rounded-xl border border-gray-200 bg-white px-3.5 py-3">
              <input
                type="checkbox"
                checked={form.mark_utilized}
                onChange={(e) => setForm((c) => ({ ...c, mark_utilized: e.target.checked }))}
                aria-label={zh ? '利用率按整个地址范围计入' : 'Count the full range as utilized'}
                className="mt-0.5 accent-cyan-600"
              />
              <span className="space-y-0.5">
                <span className="block text-xs font-semibold text-gray-800">{zh ? '利用率按整个范围计入' : 'Count the full range as utilized'}</span>
                <span className="block text-[10px] leading-relaxed text-gray-500">
                  {zh ? '只影响利用率统计，不会自动开启或关闭本地分配。' : 'Affects utilization reporting only; it does not enable or disable allocation.'}
                </span>
              </span>
            </label>
            {showAdvancedFields && (
              <>
                <div className="space-y-1.5">
                  <label htmlFor="pool-status" className={LABEL_CLS}>{zh ? '生命周期状态' : 'Lifecycle Status'}</label>
                  <select id="pool-status" value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })} className={INPUT_CLS}>
                    {!form.status && <option value="">{zh ? '请选择生命周期状态' : 'Select a lifecycle status'}</option>}
                    <option value="active">{zh ? '启用' : 'Active'}</option>
                    <option value="reserved">{zh ? '保留' : 'Reserved'}</option>
                    <option value="deprecated">{zh ? '已弃用' : 'Deprecated'}</option>
                  </select>
                </div>
                <div className="space-y-1.5 sm:col-span-2">
                  <label className={LABEL_CLS}>{zh ? '备注' : 'Notes'}</label>
                  <textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} placeholder={zh ? '可补充说明该地址范围的用途' : 'Optional notes about this range'} rows={2} className={`${INPUT_CLS} resize-none`} />
                </div>
              </>
            )}
          </div>
          <button
            type="button"
            onClick={() => setShowAdvancedFields((c) => !c)}
            className="w-full rounded-xl border border-dashed border-gray-200 bg-gray-50 px-3 py-2.5 text-xs font-semibold text-gray-600 hover:border-cyan-200 hover:bg-cyan-50/40 hover:text-cyan-700 transition-colors"
            aria-expanded={showAdvancedFields}
          >
            {showAdvancedFields ? (zh ? '收起可选设置' : 'Hide optional settings') : (zh ? '可选设置：状态、备注' : 'Optional settings: status and notes')}
          </button>
        </div>
      </CrudModal>
      <CrudModal
        open={Boolean(showDeleteConfirm)}
        onClose={() => { setShowDeleteConfirm(null); setDeleteError(''); }}
        title={zh ? '删除地址池？' : 'Delete IP Pool?'}
        language={language}
        size="sm"
        submitting={deleting}
        error={deleteError || null}
        submitLabel={zh ? '确定删除' : 'Delete'}
        cancelLabel={zh ? '取消' : 'Cancel'}
        onSubmit={() => { if (showDeleteConfirm) void handleDelete(showDeleteConfirm); }}
      >
        <p className="text-xs text-gray-500 leading-relaxed">
          {zh ? '确定要删除此地址范围记录吗？删除后只会移除范围记录，不会删除网段中已登记的 IP 地址。' : 'Delete this address range record? Only the range will be removed; registered IP addresses in the prefix remain.'}
        </p>
      </CrudModal>
    </div>
  );
};

export default IPPoolTab;

