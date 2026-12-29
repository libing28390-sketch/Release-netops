import { DataTable } from '../components/DataTable';
import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { Server, Cpu, ChevronDown, ChevronUp, CheckCircle2, XCircle, AlertTriangle, Activity, RefreshCw, Settings2, X } from 'lucide-react';
import Pagination from '../components/Pagination';
import PageHero from '../components/PageHero';
import { ActionIconButton } from '../components/ui/ActionIconButton';
import { CrudModal } from '../components/ui/CrudModal';
import { ColumnSettingsButton, ListSearchInput, ListToolbar } from '../components/ui/TableListControls';
import { authHeaders } from '../api/http';
import { fetchAllPaginatedItems } from '../utils/pagination';
import {
  buildInventoryServersExportData,
  resolveServerSiteName,
  type ServerExportColumnKey,
} from './inventoryServersExport';
import { deviceRoleLabel } from '../domain/deviceLabels';

import { TableActionCell, TableActionHeader } from '../components/ui/TableActionColumn';
import { useIsMobile } from '../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
/* ═══════════════════════════════════════════════════════
   Types
   ═══════════════════════════════════════════════════════ */

interface ServerAsset {
  id: string; asset_type: string; asset_tag: string; serial_number: string;
  vendor: string; model: string; hostname: string; site_id: string; site_name: string;
  rack: string; rack_unit: string; management_ip: string; business_ip: string;
  device_role: string; vlan: string; uplink_switch: string; uplink_port: string;
  status: string; purchase_date: string;
  warranty_expiry: string; department: string; notes: string;
  created_at: string; updated_at: string;
}

interface SiteOption { id: string; site_code?: string; site_name?: string; }

type ServerColumnKey = ServerExportColumnKey;
type ServerColumnVisibility = Record<ServerColumnKey, boolean>;

const SERVER_COLUMN_DEFS: Array<{ key: ServerColumnKey; zh: string; en: string }> = [
  { key: 'hostname', zh: '主机名', en: 'Hostname' },
  { key: 'management_ip', zh: '管理 IP', en: 'Management IP' },
  { key: 'device_role', zh: '设备角色', en: 'Device role' },
  { key: 'vendor', zh: '厂商', en: 'Vendor' },
  { key: 'model', zh: '型号', en: 'Model' },
  { key: 'site_name', zh: '站点', en: 'Site' },
  { key: 'rack', zh: '机柜', en: 'Rack' },
  { key: 'rack_unit', zh: 'U 位', en: 'Rack unit' },
  { key: 'status', zh: '状态', en: 'Status' },
  { key: 'ping', zh: 'Ping', en: 'Ping' },
  { key: 'ssh', zh: 'SSH', en: 'SSH' },
  { key: 'department', zh: '部门', en: 'Department' },
];

const LEGACY_DEFAULT_SERVER_COLUMNS: Record<string, boolean> = {
  hostname: true,
  management_ip: true,
  device_role: false,
  vendor: false,
  model: false,
  datacenter: false,
  rack: false,
  rack_unit: false,
  status: true,
  ping: false,
  ssh: false,
  department: false,
};

const DEFAULT_SERVER_COLUMNS: ServerColumnVisibility = {
  hostname: true,
  management_ip: true,
  device_role: true,
  vendor: true,
  model: true,
  site_name: true,
  rack: true,
  rack_unit: true,
  status: true,
  ping: true,
  ssh: true,
  department: true,
};

const SERVER_COLUMN_STORAGE_KEY = 'netops:inventory-servers:columns:v1';

const loadServerColumnVisibility = (): ServerColumnVisibility => {
  try {
    const stored = window.localStorage.getItem(SERVER_COLUMN_STORAGE_KEY);
    const saved = stored ? JSON.parse(stored) as Record<string, unknown> : {};
    const isLegacyDefault = stored && Object.entries(LEGACY_DEFAULT_SERVER_COLUMNS)
      .every(([key, value]) => saved[key] === value);
    if (isLegacyDefault) return { ...DEFAULT_SERVER_COLUMNS };
    return Object.fromEntries(SERVER_COLUMN_DEFS.map(({ key }) => {
      const raw = key === 'site_name' && typeof saved.site_name !== 'boolean' ? saved.datacenter : saved[key];
      return [key, typeof raw === 'boolean' ? raw : DEFAULT_SERVER_COLUMNS[key]];
    })) as ServerColumnVisibility;
  } catch {
    return { ...DEFAULT_SERVER_COLUMNS };
  }
};

const extractResponseError = async (resp: Response, fallback: string): Promise<string> => {
  const body = await resp.json().catch(() => null);
  const detail = typeof body?.detail === 'string'
    ? body.detail
    : typeof body?.message === 'string'
      ? body.message
      : '';
  return detail || fallback;
};

const SEARCH_DEBOUNCE_MS = 250;

interface Props {
  language: string;
  t: (key: string) => string;
  setActiveTab?: (tab: string) => void;
  setSelectedDevice?: (device: any) => void;
  assetType?: 'server' | 'dumb_device';
  currentUserRole?: string;
}

/* ═══════════════════════════════════════════════════════
   Constants
   ═══════════════════════════════════════════════════════ */

const STATUSES = [
  { value: 'active',         zh: '在用',   en: 'Active',      dot: 'bg-emerald-500', badge: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/20' },
  { value: 'inactive',       zh: '停用',   en: 'Inactive',     dot: 'bg-red-400',     badge: 'bg-red-500/10 text-red-600 dark:text-red-400 border-red-500/20' },
  { value: 'maintenance',    zh: '维护中', en: 'Maintenance', dot: 'bg-amber-500',   badge: 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/20' },
  { value: 'decommissioned', zh: '已退役', en: 'Retired',     dot: 'bg-slate-400',   badge: 'bg-slate-500/10 text-slate-500 dark:text-slate-400 border-slate-500/20' },
] as const;

const PAGE_SIZE = 10;

const statusMeta = (v: string) => STATUSES.find(s => s.value === v) || { zh: '未知', en: 'Unknown', dot: 'bg-slate-400', badge: 'text-slate-500' };

/* ═══════════════════════════════════════════════════════
   SortHeader
   ═══════════════════════════════════════════════════════ */

const SortHeader: React.FC<{
  col: string;
  sortConfig: { key: string; direction: 'asc' | 'desc' } | null;
  onSort: (key: string) => void;
  children: React.ReactNode;
  className?: string;
}> = ({ col, sortConfig, onSort, children, className = '' }) => {
  const active = sortConfig?.key === col;
  return (
    <th
      className={`px-3 py-2.5 text-[10px] font-bold uppercase tracking-wider cursor-pointer select-none transition-colors
        ${active ? 'text-[#00bceb]' : 'text-black/35 dark:text-white/30 hover:text-black/55 dark:hover:text-white/55'} ${className}`}
      onClick={() => onSort(col)}
    >
      <span className="inline-flex items-center gap-0.5"> {children} {active && (sortConfig?.direction === 'asc' ? <ChevronUp size={10} /> : <ChevronDown size={10} /> )} </span>
    </th>
  );
};

/* ═══════════════════════════════════════════════════════
   QuickTag
   ═══════════════════════════════════════════════════════ */

const QuickTag: React.FC<{
  icon: React.ReactNode; label: string; count: number; active: boolean;
  tone: string; onClick: () => void;
}> = ({ icon, label, count, active, tone, onClick }) => (
  <button
    onClick={onClick}
    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-[11px] font-medium
      border transition-all select-none whitespace-nowrap cursor-pointer
      ${active ? tone : 'bg-transparent border-black/6 dark:border-white/8 text-black/45 dark:text-white/40 hover:border-black/12 dark:hover:border-white/15'}`}
  >
    {icon}
    {label}
    <span className={`ml-0.5 tabular-nums ${active ? 'opacity-90' : 'opacity-50'}`}>{count}</span>
  </button>
);

/* ═══════════════════════════════════════════════════════
   Detail Modal
   ═══════════════════════════════════════════════════════ */

const ReadonlyField: React.FC<{ label: string; value: string }> = ({ label, value }) => (
  <div>
    <label className="block text-[10px] font-semibold uppercase tracking-wider text-black/35 dark:text-white/30 mb-1">{label}</label>
    <div className="px-3 py-2 text-xs text-black/70 dark:text-white/70 bg-black/[.02] dark:bg-white/[.03]
      border border-black/6 dark:border-white/8 rounded-lg min-h-[36px] flex items-center">
      {value || '—'}
    </div>
  </div>
);

/* ═══════════════════════════════════════════════════════
   Main Component
   ═══════════════════════════════════════════════════════ */

const InventoryServersTab: React.FC<Props> = ({
  language,
  t: _t,
  setActiveTab,
  setSelectedDevice,
  assetType = 'server',
  currentUserRole,
}) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const isDumb = assetType === 'dumb_device';
  const canWrite = !currentUserRole || currentUserRole === 'Operator' || currentUserRole === 'Administrator';
  const canDelete = !currentUserRole || currentUserRole === 'Administrator';
  /* ─── State ─── */
  const [servers, setServers]           = useState<ServerAsset[]>([]);
  const [total, setTotal]               = useState(0);
  const [page, setPage]                 = useState(1);
  const [pageSize, setPageSize]         = useState(PAGE_SIZE);
  const [loading, setLoading]           = useState(true);
  const [error, setError]               = useState('');
  const [search, setSearch]             = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [vendorFilter, setVendorFilter] = useState('');
  const [siteIdFilter, setSiteIdFilter] = useState('');
  const [siteOptions, setSiteOptions]   = useState<SiteOption[]>([]);
  const [columns, setColumns]           = useState<ServerColumnVisibility>(() => loadServerColumnVisibility());
  const [sortConfig, setSortConfig]     = useState<{ key: string; direction: 'asc' | 'desc' } | null>(null);
  const [selectedIds, setSelectedIds]   = useState<Set<string>>(new Set());
  const [statusCounts, setStatusCounts] = useState<Record<string, number>>({});
  const [vendorOptions, setVendorOptions] = useState<string[]>([]);
  const selectStatus = (value: string) => {
    setStatusFilter(value);
    setPage(1);
    setSelectedIds(new Set());
  };
  const [detailServer, setDetailServer] = useState<ServerAsset | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ServerAsset | null>(null);
  const [deleteError, setDeleteError]   = useState('');
  const [deleting, setDeleting]         = useState(false);
  const [verifyingIds, setVerifyingIds] = useState<Set<string>>(new Set());
  const [verifyResults, setVerifyResults] = useState<Record<string, any>>({});
  const listAbortRef = useRef<AbortController | null>(null);
  const listSeqRef = useRef(0);
  const deletingRef = useRef(false);

  const visibleServerColumns = useMemo(
    () => SERVER_COLUMN_DEFS.filter((column) => columns[column.key] && (!isDumb || column.key !== 'ssh')),
    [columns, isDumb],
  );
  const visibleServerKeys = useMemo(() => visibleServerColumns.map(({ key }) => key), [visibleServerColumns]);
  const siteNameById = useMemo(
    () => new Map(siteOptions.map((site) => [String(site.id), String(site.site_name || site.site_code || site.id)])),
    [siteOptions],
  );

  useEffect(() => {
    try {
      window.localStorage.setItem(SERVER_COLUMN_STORAGE_KEY, JSON.stringify(columns));
    } catch {
      // Browser storage may be disabled; the in-memory selection still works.
    }
  }, [columns]);

  useEffect(() => {
    const trimmed = search.trim();
    if (!trimmed) {
      setDebouncedSearch('');
      setPage(1);
      setSelectedIds(new Set());
      return undefined;
    }
    const timer = window.setTimeout(() => {
      setDebouncedSearch(trimmed);
      setPage(1);
      setSelectedIds(new Set());
    }, SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    setPage(1);
    setSelectedIds(new Set());
    setDetailServer(null);
    setDeleteTarget(null);
    setDeleteError('');
    setStatusFilter('all');
    setVendorFilter('');
    setVerifyResults({});
    setError('');
  }, [assetType]);

  /* ─── Site filter catalog ─── */
  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/cmdb/sites', { headers: authHeaders(), signal: controller.signal })
      .then(async (resp) => {
        if (!resp.ok) throw new Error(await extractResponseError(resp, `HTTP ${resp.status}`));
        const json = await resp.json();
        if (controller.signal.aborted) return;
        const payload = json?.data ?? json;
        const items = Array.isArray(payload) ? payload : (Array.isArray(payload?.items) ? payload.items : []);
        const normalized = items
          .filter((item: any) => item && item.id)
          .map((item: any) => ({
            id: String(item.id),
            site_code: typeof item.site_code === 'string' ? item.site_code : '',
            site_name: typeof item.site_name === 'string' ? item.site_name : '',
          }))
          .sort((a: SiteOption, b: SiteOption) => (a.site_name || a.site_code || a.id).localeCompare(b.site_name || b.site_code || b.id));
        setSiteOptions(normalized);
      })
      .catch((err) => {
        if (controller.signal.aborted || err?.name === 'AbortError') return;
        setSiteOptions([]);
      });
    return () => controller.abort();
  }, []);

  /* ─── Data Fetching ─── */
  const fetchServers = useCallback(async () => {
    listAbortRef.current?.abort();
    const controller = new AbortController();
    listAbortRef.current = controller;
    const seq = ++listSeqRef.current;
    setLoading(true);
    setError('');
    try {
      const p = new URLSearchParams({
        asset_type: assetType,
        status: statusFilter,
        vendor: vendorFilter,
        site_id: siteIdFilter,
        q: debouncedSearch,
        page: page.toString(),
        page_size: pageSize.toString(),
        include_facets: 'true',
        sort_key: sortConfig?.key || '',
        sort_direction: sortConfig?.direction || 'asc',
      });
      const r = await fetch(`/api/assets?${p}`, { headers: authHeaders(), signal: controller.signal });
      if (seq !== listSeqRef.current || controller.signal.aborted) return;
      if (!r.ok) {
        const msg = await extractResponseError(
          r,
          zh
            ? `加载${isDumb ? '哑设备' : '服务器'}列表失败（HTTP ${r.status}）`
            : `Failed to load ${isDumb ? 'dumb devices' : 'servers'} (HTTP ${r.status})`,
        );
        if (seq !== listSeqRef.current || controller.signal.aborted) return;
        setServers([]);
        setTotal(0);
        setError(msg);
        return;
      }
      const data = await r.json();
      if (seq !== listSeqRef.current || controller.signal.aborted) return;
      if (!Array.isArray(data?.items)) throw new Error(zh ? '资产列表响应无效' : 'Invalid asset list');
      setStatusCounts(data.status_counts || {});
      setVendorOptions(Array.isArray(data.vendors) ? data.vendors : []);
      if (!data.items.length && page > 1 && data.total > 0) {
        setPage(Math.ceil(data.total / pageSize));
        return;
      }
      setServers(data.items);
      setTotal(Number(data?.total || 0));
    } catch (err) {
      if (seq !== listSeqRef.current || controller.signal.aborted || (err as Error)?.name === 'AbortError') return;
      setServers([]);
      setTotal(0);
      setError(
        err instanceof Error && err.message
          ? err.message
          : (zh ? '网络错误，无法加载列表' : 'Network error while loading assets'),
      );
    } finally {
      if (seq === listSeqRef.current && !controller.signal.aborted) {
        setLoading(false);
      }
    }
  }, [assetType, debouncedSearch, isDumb, page, pageSize, siteIdFilter, sortConfig, statusFilter, vendorFilter, zh]);

  useEffect(() => {
    void fetchServers();
    return () => {
      listAbortRef.current?.abort();
      listSeqRef.current += 1;
    };
  }, [fetchServers]);

  const handleSort = useCallback((key: string) => {
    setPage(1);
    setSelectedIds(new Set());
    setSortConfig(prev => ({ key, direction: prev?.key === key && prev.direction === 'asc' ? 'desc' : 'asc' }));
  }, []);
  const displayRows = servers;
  const counts: Record<string, number> = error ? {} : statusCounts;
  const allCount = Object.values(counts).reduce((sum, count) => sum + count, 0);

  const exportData = useCallback(async () => {
    const params = new URLSearchParams({
      asset_type: assetType,
      status: statusFilter,
      vendor: vendorFilter,
      site_id: siteIdFilter,
      q: debouncedSearch,
    });
    const allFilteredServers = await fetchAllPaginatedItems<ServerAsset>('/api/assets', params, 1000);
    return buildInventoryServersExportData(allFilteredServers, {
      language,
      quickFilter: 'all',
      statusFilter,
      vendorFilter,
      siteIdFilter,
      assetType,
      visibleColumns: visibleServerKeys,
      siteNameById,
      sortConfig,
      verification: verifyResults,
    });
  }, [assetType, debouncedSearch, language, siteIdFilter, siteNameById, sortConfig, statusFilter, vendorFilter, verifyResults, visibleServerKeys]);

  /* ─── Actions ─── */
  const handleDelete = async (server: ServerAsset) => {
    if (!canDelete || deletingRef.current) return;
    deletingRef.current = true;
    setDeleting(true);
    setDeleteError('');
    setError('');
    try {
      const r = await fetch(`/api/assets/${encodeURIComponent(server.id)}`, { method: 'DELETE', headers: authHeaders() });
      if (!r.ok) {
        const msg = await extractResponseError(r, zh ? `删除失败（HTTP ${r.status}）` : `Delete failed (HTTP ${r.status})`);
        setDeleteError(msg);
        setError(msg);
        return;
      }
      setDeleteTarget(null);
      setDeleteError('');
      setSelectedIds(prev => {
        if (!prev.has(server.id)) return prev;
        const next = new Set(prev);
        next.delete(server.id);
        return next;
      });
      await fetchServers();
    } catch (err) {
      const msg = err instanceof Error && err.message ? err.message : (zh ? '网络错误，删除失败' : 'Network error while deleting');
      setDeleteError(msg);
      setError(msg);
    } finally {
      deletingRef.current = false;
      setDeleting(false);
    }
  };

  // Batch delete action is removed from UI; keep handler fail-closed for safety if re-wired.
  const handleDeleteSelected = async () => {
    if (!canDelete || deletingRef.current || selectedIds.size === 0) return;
    deletingRef.current = true;
    setDeleting(true);
    setError('');
    const failures: string[] = [];
    try {
      for (const id of selectedIds) {
        try {
          const r = await fetch(`/api/assets/${encodeURIComponent(id)}`, { method: 'DELETE', headers: authHeaders() });
          if (!r.ok) {
            failures.push(await extractResponseError(r, `${id}: HTTP ${r.status}`));
          }
        } catch (err) {
          failures.push(err instanceof Error && err.message ? `${id}: ${err.message}` : `${id}: network error`);
        }
      }
      setSelectedIds(new Set());
      if (failures.length > 0) {
        setError(zh ? `部分记录删除失败（${failures.length}）：${failures[0]}` : `Failed to delete ${failures.length} item(s): ${failures[0]}`);
      }
      await fetchServers();
    } finally {
      deletingRef.current = false;
      setDeleting(false);
    }
  };
  void handleDeleteSelected;

  const handleVerify = async (server: ServerAsset) => {
    if (!canWrite) return;
    setError('');
    setVerifyingIds(prev => new Set(prev).add(server.id));
    try {
      const r = await fetch(`/api/assets/${encodeURIComponent(server.id)}/verify`, { headers: authHeaders() });
      if (!r.ok) {
        const msg = await extractResponseError(
          r,
          zh ? `连接测试失败（HTTP ${r.status}）` : `Connection test failed (HTTP ${r.status})`,
        );
        setError(msg);
        return;
      }
      const data = await r.json();
      setVerifyResults(prev => ({ ...prev, [server.id]: data }));
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : (zh ? '网络错误，连接测试失败' : 'Network error during connection test'),
      );
    } finally {
      setVerifyingIds(prev => { const next = new Set(prev); next.delete(server.id); return next; });
    }
  };

  const handleManage = (server: ServerAsset) => {
    if (!canWrite) return;
    if (setSelectedDevice && setActiveTab) {
      setSelectedDevice({
        id: server.id,
        hostname: server.hostname || server.management_ip,
        ip_address: server.management_ip,
        vendor: server.vendor || 'Linux',
        platform: 'linux',
        role: server.device_role || 'server',
        status: server.status,
      });
      setActiveTab('automation');
    }
  };

  /* ─── Selection ─── */
  const allChecked = displayRows.length > 0 && displayRows.every(s => selectedIds.has(s.id));
  const someChecked = selectedIds.size > 0 && !allChecked;
  const handleSelectAll = (checked: boolean) => { if (checked) { setSelectedIds(new Set(displayRows.map(s => s.id))); } else { setSelectedIds(new Set()); } };
  const handlePageChange = (nextPage: number) => { setPage(nextPage); setSelectedIds(new Set()); };
  const handleItemsPerPageChange = (nextSize: number) => { setPageSize(nextSize); setPage(1); setSelectedIds(new Set()); };

  /* ─── Unique filter options ─── */
  const vendors = useMemo(() => {
    const set = new Set(vendorOptions.length ? vendorOptions : servers.map(s => s.vendor).filter(Boolean));
    if (vendorFilter) set.add(vendorFilter);
    return [...set];
  }, [servers, vendorFilter, vendorOptions]);

  return (
    <div className="flex flex-col h-full overflow-hidden">
      <PageHero
        icon={isDumb ? Cpu : Server}
        title={isDumb ? (zh ? '哑设备' : 'Dumb Devices') : (zh ? '服务器管理' : 'Server Management')}
        subtitle={isDumb ? undefined : (zh ? '管理和查看数据中心服务器资产。' : 'Manage and view datacenter server assets.')}
      />
      <div className="flex-1 overflow-x-hidden overflow-y-auto px-3.5 pt-4 pb-[calc(1rem+var(--safe-bottom))] space-y-4 sm:px-6 sm:py-5">
      {error && (
        <div role="alert" className="flex items-center justify-between gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs font-medium text-rose-700 dark:border-rose-900/60 dark:bg-rose-950/30 dark:text-rose-300">
          <span>{error}</span>
          <button type="button" onClick={() => setError('')} aria-label={zh ? '关闭错误提示' : 'Dismiss error'} className="shrink-0 cursor-pointer hover:opacity-75">
            <X size={14} />
          </button>
        </div>
      )}
      {/* ════ Toolbar: Search + Filters ════ */}
      <ListToolbar className="flex-col gap-3 p-3 rounded-xl border border-black/5 dark:border-white/8 bg-[var(--card-bg)] 2xl:flex-row 2xl:items-center">
        <ListSearchInput
            language={language}
            className="w-full 2xl:min-w-[220px] 2xl:max-w-[320px]"
            aria-label={zh ? '搜索 IP、主机名或序列号' : 'Search IP, hostname, or serial number'}
            placeholder={zh ? '搜索 IP / 主机名 / SN …' : 'Search IP / hostname / SN …'}
            value={search}
            onChange={e => setSearch(e.target.value)}
            onClear={() => { setSearch(''); setDebouncedSearch(''); setPage(1); setSelectedIds(new Set()); }}
          />
        <div className="flex flex-wrap items-center gap-2 2xl:flex-nowrap">
          <select value={statusFilter} onChange={e => { setStatusFilter(e.target.value); setPage(1); setSelectedIds(new Set()); }}
            title={zh ? '按状态筛选' : 'Filter by status'}
            className="shrink-0 px-2.5 py-1.5 text-[11px] border border-black/6 dark:border-white/8 rounded-lg bg-transparent
              outline-none text-black/55 dark:text-white/55 focus:border-[#00bceb]/40">
            <option value="all">{zh ? '全部状态' : 'All Status'}</option>
            {STATUSES.map(s => ( <option key={s.value} value={s.value}>{zh ? s.zh : s.en}</option> ))}
          </select>
          {vendors.length > 0 && (
            <select value={vendorFilter} onChange={e => { setVendorFilter(e.target.value); setPage(1); setSelectedIds(new Set()); }}
              title={zh ? '按厂商筛选' : 'Filter by vendor'}
              className="shrink-0 px-2.5 py-1.5 text-[11px] border border-black/6 dark:border-white/8 rounded-lg bg-transparent
                outline-none text-black/55 dark:text-white/55 focus:border-[#00bceb]/40">
              <option value="">{zh ? '全部厂商' : 'All Vendors'}</option>
              {vendors.map(v => <option key={v} value={v}>{v}</option>)}
            </select>
          )}
          {siteOptions.length > 0 && (
            <select value={siteIdFilter} onChange={e => { setSiteIdFilter(e.target.value); setPage(1); setSelectedIds(new Set()); }}
              title={zh ? '按站点筛选' : 'Filter by site'}
              className="shrink-0 px-2.5 py-1.5 text-[11px] border border-black/6 dark:border-white/8 rounded-lg bg-transparent
                outline-none text-black/55 dark:text-white/55 focus:border-[#00bceb]/40">
              <option value="">{zh ? '全部站点' : 'All Sites'}</option>
              {siteOptions.map(site => <option key={site.id} value={site.id}>{site.site_name || site.site_code || site.id}</option>)}
            </select>
          )}
          <div className="flex flex-wrap items-center gap-1.5 2xl:flex-nowrap 2xl:shrink-0">
            <QuickTag icon={<Server size={11} />} label={zh ? '全部' : 'All'} count={allCount || total}
              active={statusFilter === 'all'}
              tone="bg-[#00bceb]/10 border-[#00bceb]/25 text-[#0096bd] dark:text-[#5dd8f0] dark:border-[#00bceb]/20"
              onClick={() => selectStatus('all')} />
            <QuickTag icon={<XCircle size={11} />} label={zh ? '停用' : 'Inactive'} count={counts.inactive ?? 0}
              active={statusFilter === 'inactive'}
              tone="bg-red-500/10 border-red-500/25 text-red-600 dark:text-red-400 dark:border-red-500/20"
              onClick={() => selectStatus(statusFilter === 'inactive' ? 'all' : 'inactive')} />
            <QuickTag icon={<AlertTriangle size={11} />} label={zh ? '维护中' : 'Maintenance'} count={counts.maintenance ?? 0}
              active={statusFilter === 'maintenance'}
              tone="bg-amber-500/10 border-amber-500/25 text-amber-600 dark:text-amber-400 dark:border-amber-500/20"
              onClick={() => selectStatus(statusFilter === 'maintenance' ? 'all' : 'maintenance')} />
            <QuickTag icon={<CheckCircle2 size={11} />} label={zh ? '在用' : 'Active'} count={counts.active ?? 0}
              active={statusFilter === 'active'}
              tone="bg-emerald-500/10 border-emerald-500/25 text-emerald-600 dark:text-emerald-400 dark:border-emerald-500/20"
              onClick={() => selectStatus(statusFilter === 'active' ? 'all' : 'active')} />
          </div>
          {!isMobile && (
            <ColumnSettingsButton
              columns={[
                ...SERVER_COLUMN_DEFS.filter(column => !isDumb || column.key !== 'ssh').map(column => ({
                  key: column.key,
                  label: zh ? column.zh : column.en,
                  required: visibleServerKeys.length === 1 && visibleServerKeys[0] === column.key,
                })),
                ...(canWrite ? [{ key: 'actions', label: zh ? '操作' : 'Actions', required: true, isAction: true }] : []),
              ]}
              visibleKeys={[...visibleServerKeys, ...(canWrite ? ['actions'] : [])]}
              defaultVisibleKeys={[
                ...SERVER_COLUMN_DEFS.filter(({ key }) => DEFAULT_SERVER_COLUMNS[key] && (!isDumb || key !== 'ssh')).map(({ key }) => key),
                ...(canWrite ? ['actions'] : []),
              ]}
              onApply={visibleKeys => setColumns(Object.fromEntries(SERVER_COLUMN_DEFS.map(({ key }) => [key, visibleKeys.includes(key)])) as ServerColumnVisibility)}
              language={language}
              label={zh ? '列设置' : 'Columns'}
            />
          )}
          <button
            type="button"
            onClick={() => void fetchServers()}
            disabled={loading}
            title={zh ? '刷新服务器列表' : 'Refresh server list'}
            aria-label={zh ? '刷新服务器列表' : 'Refresh server list'}
            className="flex min-h-10 min-w-10 shrink-0 items-center justify-center p-1.5 border border-black/6 dark:border-white/8 rounded-lg text-black/55 dark:text-white/55 hover:bg-black/[.02] dark:hover:bg-white/[.03] cursor-pointer disabled:cursor-wait sm:min-h-0 sm:min-w-0"
          >
            <RefreshCw size={13} className={loading ? 'animate-spin' : undefined} />
          </button>
        </div>
      </ListToolbar>
      {/* ════ Batch selection status ════ */}
      {selectedIds.size > 0 && (
          <div className="flex items-center justify-end gap-2">
            <span className="text-[11px] font-medium text-black/45 dark:text-white/40 tabular-nums"> {selectedIds.size} {zh ? '已选' : 'selected'} </span>
            {/* Batch delete removed — use Asset Management for CRUD */}
          </div>
      )}
      {/* ════ Table ════ */}
      <div className="rounded-xl border border-black/5 dark:border-white/8 bg-[var(--card-bg)] overflow-hidden">
        {isMobile ? (
          <div className="p-3 space-y-2.5">
            {loading && displayRows.length === 0 ? (
              <div className="py-12 text-center">
                <div className="mb-2 inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#00bceb]/30 border-t-[#00bceb]" />
                <p className="text-sm text-black/35 dark:text-white/30">{zh ? '加载中…' : 'Loading servers...'}</p>
              </div>
            ) : displayRows.length === 0 ? (
              <div className="py-12 text-center">
                <Server size={28} className="mx-auto mb-2 text-black/15 dark:text-white/15" />
                <p className="text-sm text-black/35 dark:text-white/30">{isDumb ? (zh ? '没有匹配的哑设备' : 'No dumb devices found.') : (zh ? '没有匹配的服务器' : 'No servers found for current filters.')}</p>
              </div>
            ) : (
              <>
                <div className="flex items-center justify-between px-1 text-xs text-black/45 dark:text-white/40">
                  <label className="flex min-h-9 cursor-pointer items-center gap-2">
                    <input
                      type="checkbox"
                      title={zh ? '选择全部' : 'Select all'}
                      className="h-4 w-4 rounded border-black/20 text-[#00bceb] focus:ring-[#00bceb] dark:border-white/20"
                      checked={allChecked}
                      ref={(el) => { if (el) el.indeterminate = someChecked; }}
                      onChange={e => handleSelectAll(e.target.checked)}
                    />
                    <span>{zh ? '全选本页' : 'Select page'}</span>
                  </label>
                  <span className="font-mono tabular-nums">{displayRows.length} / {total}</span>
                </div>
                <MobileCardList>
                  {displayRows.map(server => {
                    const selected = selectedIds.has(server.id);
                    const st = statusMeta(server.status);
                    const siteLabel = resolveServerSiteName(server, siteNameById);
                    const rackLabel = [server.rack, server.rack_unit ? `U${server.rack_unit}` : ''].filter(Boolean).join(' · ');
                    const verifyResult = verifyResults[server.id];
                    const verificationSucceeded = isDumb ? Boolean(verifyResult?.ping) : Boolean(verifyResult?.ping && verifyResult?.ssh);
                    return (
                      <MobileCard
                        key={server.id}
                        onClick={() => setDetailServer(server)}
                        className={selected ? 'border-[#00bceb]/50 ring-2 ring-[#00bceb]/20' : ''}
                        title={
                          <div className="flex items-center gap-2">
                            <input
                              type="checkbox"
                              title={`Select ${server.hostname || server.management_ip}`}
                              className="h-4 w-4 shrink-0 rounded border-black/20 text-[#00bceb] focus:ring-[#00bceb] dark:border-white/20"
                              checked={selected}
                              onClick={e => e.stopPropagation()}
                              onChange={e => {
                                setSelectedIds(prev => { const next = new Set(prev); if (e.target.checked) next.add(server.id); else next.delete(server.id); return next; });
                              }}
                            />
                            <span className="min-w-0 truncate">{server.hostname || 'Unknown'}</span>
                          </div>
                        }
                        subtitle={<span className="font-mono">{server.management_ip || '0.0.0.0'}</span>}
                        badge={
                          <span className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${st.badge}`}>
                            <span className={`h-1.5 w-1.5 rounded-full ${st.dot}`} />
                            {zh ? st.zh : st.en}
                          </span>
                        }
                        actions={canWrite ? (
                          <div className="flex items-center gap-1.5">
                            {!isDumb && (
                              <ActionIconButton
                                icon={Settings2}
                                label={zh ? '配置连接' : 'Configure connection'}
                                variant="accent"
                                onClick={(e) => { e.stopPropagation(); handleManage(server); }}
                              />
                            )}
                            <ActionIconButton
                              icon={verifyingIds.has(server.id) ? RefreshCw : Activity}
                              iconClassName={verifyingIds.has(server.id) ? 'animate-spin' : undefined}
                              label={zh ? '测试连接' : 'Test connection'}
                              variant={verifyResult ? (verificationSucceeded ? 'success' : 'danger') : 'accent'}
                              disabled={verifyingIds.has(server.id)}
                              onClick={(e) => { e.stopPropagation(); void handleVerify(server); }}
                            />
                          </div>
                        ) : undefined}
                      >
                        <MobileCardField label={zh ? '设备角色' : 'Role'} value={server.device_role ? deviceRoleLabel(server.device_role, zh ? 'zh' : 'en') : '—'} />
                        <MobileCardField label={zh ? '厂商 / 型号' : 'Vendor / Model'} value={[server.vendor, server.model].filter(Boolean).join(' · ') || '—'} />
                        <MobileCardField label={zh ? '站点 / 机柜' : 'Site / Rack'} value={rackLabel ? `${siteLabel || '—'} (${rackLabel})` : (siteLabel || '—')} />
                        {server.department && <MobileCardField label={zh ? '部门' : 'Dept'} value={server.department} />}
                        {verifyResult && (
                          <MobileCardField
                            label={isDumb ? 'Ping' : 'Ping / SSH'}
                            value={isDumb ? (verifyResult.ping ? 'OK' : 'FAIL') : `${verifyResult.ping ? 'OK' : 'FAIL'} / ${verifyResult.ssh ? 'OK' : 'FAIL'}`}
                          />
                        )}
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              </>
            )}
          </div>
        ) : (
        <div className="overflow-x-auto">
          <DataTable unstyled exportConfig={{ filename: isDumb ? 'inventory-dumb-devices' : 'inventory-servers', exportData }} className="nx-data-table w-full min-w-[760px] text-left">
            <thead>
              <tr className="bg-black/[.02] dark:bg-white/[.02] border-b border-black/5 dark:border-white/6">
                <th className="px-3 py-2.5 w-9">
                  <input
                    type="checkbox"
                    title={zh ? '选择全部' : 'Select all'}
                    className="rounded border-black/20 dark:border-white/20 text-[#00bceb] focus:ring-[#00bceb] focus:ring-offset-0"
                    checked={allChecked}
                    ref={(el) => { if (el) el.indeterminate = someChecked; }}
                    onChange={e => handleSelectAll(e.target.checked)}
                  />
                </th>
                <SortHeader col="hostname" sortConfig={sortConfig} onSort={handleSort} className={columns.hostname ? '' : 'hidden'}>{zh ? '主机名' : 'Hostname'}</SortHeader>
                <th hidden={!columns.management_ip} className="px-3 py-2.5 text-[10px] font-bold uppercase tracking-wider text-black/35 dark:text-white/30">{zh ? '管理 IP' : 'Management IP'}</th>
                <th hidden={!columns.device_role} className="px-3 py-2.5 text-[10px] font-bold uppercase tracking-wider text-black/35 dark:text-white/30">{zh ? '设备角色' : 'Device role'}</th>
                <SortHeader col="vendor" sortConfig={sortConfig} onSort={handleSort} className={columns.vendor ? '' : 'hidden'}>{zh ? '厂商' : 'Vendor'}</SortHeader>
                <th hidden={!columns.model} className="px-3 py-2.5 text-[10px] font-bold uppercase tracking-wider text-black/35 dark:text-white/30">{zh ? '型号' : 'Model'}</th>
                <SortHeader col="site_name" sortConfig={sortConfig} onSort={handleSort} className={columns.site_name ? '' : 'hidden'}>{zh ? '站点' : 'Site'}</SortHeader>
                <th hidden={!columns.rack} className="px-3 py-2.5 text-[10px] font-bold uppercase tracking-wider text-black/35 dark:text-white/30">{zh ? '机柜' : 'Rack'}</th>
                <th hidden={!columns.rack_unit} className="px-3 py-2.5 text-[10px] font-bold uppercase tracking-wider text-black/35 dark:text-white/30">{zh ? 'U 位' : 'Rack Unit'}</th>
                <SortHeader col="status" sortConfig={sortConfig} onSort={handleSort} className={columns.status ? '' : 'hidden'}>{zh ? '状态' : 'Status'}</SortHeader>
                <th hidden={!columns.ping} className="px-3 py-2.5 text-[10px] font-bold uppercase tracking-wider text-black/35 dark:text-white/30">Ping</th>
                <th hidden={isDumb || !columns.ssh} className="px-3 py-2.5 text-[10px] font-bold uppercase tracking-wider text-black/35 dark:text-white/30">SSH</th>
                <th hidden={!columns.department} className="px-3 py-2.5 text-[10px] font-bold uppercase tracking-wider text-black/35 dark:text-white/30">{zh ? '部门' : 'Dept'}</th>
                {canWrite && (
                  <TableActionHeader className="sticky right-0 z-20 bg-[var(--card-bg)] px-3 py-2.5 text-[10px] font-bold uppercase tracking-wider text-black/35 dark:text-white/30 text-right pr-4">
                    {zh ? '操作' : 'Actions'}
                  </TableActionHeader>
                )}
              </tr>
            </thead>
            <tbody>
              {displayRows.map(server => {
                const selected = selectedIds.has(server.id);
                const activeRow = selected || detailServer?.id === server.id;
                const st = statusMeta(server.status);
                const siteLabel = resolveServerSiteName(server, siteNameById);
                const verifyResult = verifyResults[server.id];
                const verificationSucceeded = isDumb ? Boolean(verifyResult?.ping) : Boolean(verifyResult?.ping && verifyResult?.ssh);
                return (
                  <tr
                    key={server.id}
                    data-selected={activeRow || undefined}
                    aria-selected={activeRow}
                    onClick={() => setDetailServer(server)}
                    className={`border-b border-black/[.04] dark:border-white/[.04] transition-colors cursor-pointer
                      hover:bg-black/[.02] dark:hover:bg-white/[.025] group
                      ${selected ? 'bg-[#00bceb]/[.04] dark:bg-[#00bceb]/[.06]' : ''}`}
                  >
                    {/* Checkbox */}
                    <td className="px-3 py-2" onClick={e => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        title={`Select ${server.hostname || server.management_ip}`}
                        className="rounded border-black/20 dark:border-white/20 text-[#00bceb] focus:ring-[#00bceb] focus:ring-offset-0"
                        checked={selected}
                        onChange={e => {
                          setSelectedIds(prev => { const next = new Set(prev); if (e.target.checked) next.add(server.id); else next.delete(server.id); return next; });
                        }}
                      />
                    </td>
                    <td hidden={!columns.hostname} className="px-3 py-2">
                      <div className="text-left">
                        <span className="text-[12px] font-semibold text-black/80 dark:text-white/85 group-hover:text-[#00bceb] transition-colors">
                          {server.hostname || 'Unknown'}
                        </span>
                      </div>
                    </td>
                    <td hidden={!columns.management_ip} className="px-3 py-2 text-[10px] font-mono text-black/55 dark:text-white/55">{server.management_ip || '0.0.0.0'}</td>
                    <td hidden={!columns.device_role} className="px-3 py-2">
                      {server.device_role ? (
                        <span className="inline-block text-[9px] font-semibold uppercase px-1.5 py-0.5 rounded bg-black/[.04] dark:bg-white/6 text-black/45 dark:text-white/45">
                          {deviceRoleLabel(server.device_role, zh ? 'zh' : 'en')}
                        </span>
                      ) : '—'}
                    </td>
                    <td hidden={!columns.vendor} className="px-3 py-2"><span className="text-[11px] font-medium text-black/65 dark:text-white/65">{server.vendor || '—'}</span></td>
                    <td hidden={!columns.model} className="px-3 py-2 text-[10px] text-black/45 dark:text-white/45">{server.model || '—'}</td>
                    <td hidden={!columns.site_name} className="px-3 py-2 text-[11px] text-black/55 dark:text-white/55">{siteLabel || '—'}</td>
                    <td hidden={!columns.rack} className="px-3 py-2 text-[10px] text-black/45 dark:text-white/45">{server.rack || '—'}</td>
                    <td hidden={!columns.rack_unit} className="px-3 py-2 text-[10px] text-black/45 dark:text-white/45">{server.rack_unit ? `U${server.rack_unit}` : '—'}</td>
                    <td hidden={!columns.status} className="px-3 py-2">
                      <div className="flex flex-col gap-1.5">
                        <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-semibold border self-start ${st.badge}`}>
                          <span className={`w-1.5 h-1.5 rounded-full ${st.dot}`} />
                          {zh ? st.zh : st.en}
                        </span>
                      </div>
                    </td>
                    <td hidden={!columns.ping} className="px-3 py-2 text-[10px] font-semibold text-black/55 dark:text-white/55" title={verifyResults[server.id]?.ping_error || undefined}>
                      {verifyResults[server.id] ? (verifyResults[server.id].ping ? 'OK' : 'FAIL') : '—'}
                    </td>
                    <td hidden={isDumb || !columns.ssh} className="px-3 py-2 text-[10px] font-semibold text-black/55 dark:text-white/55" title={verifyResults[server.id]?.ssh_error || undefined}>
                      {verifyResults[server.id] ? (verifyResults[server.id].ssh ? 'OK' : 'FAIL') : '—'}
                    </td>
                    <td hidden={!columns.department} className="px-3 py-2"> <span className="text-[11px] text-black/55 dark:text-white/55">{server.department || '—'}</span> </td>
                    {/* Actions */}
                    {canWrite && (
                      <TableActionCell className="sticky right-0 z-10 bg-[var(--card-bg)] px-3 py-2" onClick={e => e.stopPropagation()} label={isDumb ? (zh ? '哑设备操作' : 'Dumb device actions') : (zh ? '服务器操作' : 'Server actions')}>
                        {!isDumb && (
                          <ActionIconButton
                            icon={Settings2}
                            label={zh ? '配置连接' : 'Configure connection'}
                            variant="accent"
                            onClick={(e) => { e.stopPropagation(); handleManage(server); }}
                          />
                        )}
                        <ActionIconButton
                          icon={verifyingIds.has(server.id) ? RefreshCw : Activity}
                          iconClassName={verifyingIds.has(server.id) ? 'animate-spin' : undefined}
                          label={zh ? '测试连接' : 'Test connection'}
                          tooltip={verifyResult
                            ? (verificationSucceeded ? (zh ? '上次连接测试成功；点击重新测试' : 'Last connection test succeeded; click to retest') : (zh ? '上次连接测试失败；点击重新测试' : 'Last connection test failed; click to retest'))
                            : (zh ? '测试连接' : 'Test connection')}
                          variant={verifyResult ? (verificationSucceeded ? 'success' : 'danger') : 'accent'}
                          disabled={verifyingIds.has(server.id)}
                          onClick={(e) => { e.stopPropagation(); void handleVerify(server); }}
                        />
                      </TableActionCell>
                    )}
                  </tr>
                );
              })}
              {/* Empty state */}
              {!loading && displayRows.length === 0 && (
                <tr>
                  <td colSpan={visibleServerColumns.length + (canWrite ? 2 : 1)} className="px-6 py-12 text-center">
                    <Server size={28} className="mx-auto mb-2 text-black/15 dark:text-white/15" />
                    <p className="text-sm text-black/35 dark:text-white/30"> {isDumb ? (zh ? '没有匹配的哑设备' : 'No dumb devices found.') : (zh ? '没有匹配的服务器' : 'No servers found for current filters.')} </p>
                  </td>
                </tr>
              )}
              {/* Loading state */}
              {loading && displayRows.length === 0 && (
                <tr>
                  <td colSpan={visibleServerColumns.length + (canWrite ? 2 : 1)} className="px-6 py-12 text-center">
                    <div className="inline-block w-5 h-5 border-2 border-[#00bceb]/30 border-t-[#00bceb] rounded-full animate-spin mb-2" />
                    <p className="text-sm text-black/35 dark:text-white/30"> {zh ? '加载中…' : 'Loading servers...'} </p>
                  </td>
                </tr>
              )}
            </tbody>
          </DataTable>
        </div>
        )}
        <Pagination
          currentPage={page}
          totalItems={total}
          itemsPerPage={pageSize}
          onItemsPerPageChange={handleItemsPerPageChange}
          onPageChange={handlePageChange}
          language={language}
        />
      </div>
      <CrudModal
        open={Boolean(detailServer)}
        onClose={() => setDetailServer(null)}
        title={detailServer ? (detailServer.hostname || detailServer.management_ip || 'Unknown') : ''}
        description={detailServer ? (zh ? statusMeta(detailServer.status).zh : statusMeta(detailServer.status).en) : undefined}
        language={language}
        size="lg"
        hideSubmit
        cancelLabel={zh ? '关闭' : 'Close'}
      >
        {detailServer && (
          <div className="grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-2">
            {[
              [zh ? '主机名' : 'Hostname', detailServer.hostname],
              [zh ? '管理 IP' : 'Management IP', detailServer.management_ip],
              [zh ? '业务 IP' : 'Business IP', detailServer.business_ip],
              [zh ? '资产编号' : 'Asset Tag', detailServer.asset_tag],
              [zh ? '序列号' : 'Serial Number', detailServer.serial_number],
              [zh ? '厂商' : 'Vendor', detailServer.vendor],
              [zh ? '型号' : 'Model', detailServer.model],
              [zh ? '状态' : 'Status', zh ? statusMeta(detailServer.status).zh : statusMeta(detailServer.status).en],
              [zh ? '站点' : 'Site', resolveServerSiteName(detailServer, siteNameById)],
              [zh ? '机柜 / U位' : 'Rack / U', [detailServer.rack, detailServer.rack_unit].filter(Boolean).join(' / ') || '—'],
              [zh ? '设备角色' : 'Device role', deviceRoleLabel(detailServer.device_role, zh ? 'zh' : 'en')],
              [zh ? '部门' : 'Department', detailServer.department],
              ['VLAN', detailServer.vlan],
              [zh ? '上联交换机' : 'Uplink Switch', detailServer.uplink_switch],
              [zh ? '上联端口' : 'Uplink Port', detailServer.uplink_port],
              [zh ? '采购日期' : 'Purchase Date', detailServer.purchase_date],
              [zh ? '保修到期' : 'Warranty Expiry', detailServer.warranty_expiry],
              [zh ? '备注' : 'Notes', detailServer.notes],
            ].map(([label, value]) => <ReadonlyField key={label} label={label} value={value} />)}
          </div>
        )}
      </CrudModal>
      <CrudModal
        open={Boolean(deleteTarget) && canDelete}
        onClose={() => { if (!deleting) { setDeleteTarget(null); setDeleteError(''); } }}
        title={zh ? '确认删除' : 'Confirm Delete'}
        description={zh ? '此操作不可撤销' : 'This action cannot be undone'}
        language={language}
        size="sm"
        submitting={deleting}
        error={deleteError || null}
        submitLabel={deleting ? (zh ? '删除中…' : 'Deleting…') : (zh ? '确认删除' : 'Delete')}
        cancelLabel={zh ? '取消' : 'Cancel'}
        onSubmit={() => { if (deleteTarget) void handleDelete(deleteTarget); }}
      >
        {deleteTarget && (
          <p className="text-xs text-black/60 dark:text-white/55">
            {zh ? '确定要删除服务器 ' : 'Are you sure you want to delete server '}
            <span className="font-semibold">{deleteTarget.hostname || deleteTarget.management_ip}</span>
            {zh ? ' 吗？' : '?'}
          </p>
        )}
      </CrudModal>
      </div>
    </div>
  );
};

export default InventoryServersTab;
