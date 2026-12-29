import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { ShieldCheck, Plus, Trash2, Search, Pencil, Link2 } from 'lucide-react';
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

interface VIP {
  id: string; revision: number; address: string; vip_type: string;
  device_id: string | null; device_name: string | null;
  backup_device_id: string | null; backup_device_name: string | null;
  interface_name: string; description: string; real_servers: string; status: string;
  prefix_id: string | null; prefix_name?: string | null; prefix_cidr: string | null;
  address_space_id: string | null; address_space_name: string | null;
  scope_pending: boolean | number; tenant_name: string | null;
}

interface PrefixOption { id: string; prefix: string; name?: string }
interface SearchableOption { value: string; label: string; searchText?: string; disabled?: boolean }

const SearchablePicker: React.FC<{
  id: string; ariaLabel: string; value: string; options: SearchableOption[];
  placeholder: string; noResultsLabel: string; disabled?: boolean; onChange: (v: string) => void;
}> = ({ id, ariaLabel, value, options, placeholder, noResultsLabel, disabled = false, onChange }) => {
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const selected = value ? options.find((o) => o.value === value) || null : null;
  const filtered = useMemo(() => {
    const q = query.trim().toLocaleLowerCase();
    const enabled = options.filter((o) => !o.disabled);
    return q ? enabled.filter((o) => `${o.label} ${o.searchText || ''}`.toLocaleLowerCase().includes(q)) : enabled;
  }, [options, query]);
  useEffect(() => { setQuery(''); setOpen(false); setActiveIndex(-1); }, [value]);
  const select = (opt: SearchableOption) => { onChange(opt.value); setQuery(''); setOpen(false); setActiveIndex(-1); };
  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (!open) { setOpen(true); setActiveIndex(filtered.length ? 0 : -1); }
      else setActiveIndex((c) => (!filtered.length ? -1 : c < 0 ? 0 : Math.min(c + 1, filtered.length - 1)));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (!open) { setOpen(true); setActiveIndex(filtered.length ? filtered.length - 1 : -1); }
      else setActiveIndex((c) => (!filtered.length ? -1 : c <= 0 ? filtered.length - 1 : c - 1));
    } else if (e.key === 'Enter' && open) {
      e.preventDefault();
      const opt = filtered[activeIndex] || (filtered.length === 1 ? filtered[0] : null);
      if (opt) select(opt);
    } else if (e.key === 'Escape' && open) {
      e.preventDefault();
      setOpen(false);
      setActiveIndex(-1);
    }
  };
  return (
    <div className="relative" onBlur={(e) => { const next = e.relatedTarget; if (!(next instanceof Node) || !e.currentTarget.contains(next)) { setOpen(false); setActiveIndex(-1); if (!value) setQuery(''); } }}>
      <Search size={14} aria-hidden="true" className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
      <input
        id={id} type="text" role="combobox" aria-label={ariaLabel} aria-autocomplete="list" aria-expanded={open && !disabled}
        aria-controls={open ? `${id}-options` : undefined} aria-activedescendant={open && activeIndex >= 0 ? `${id}-option-${activeIndex}` : undefined}
        autoComplete="off" value={open ? query : selected?.label || query} placeholder={placeholder} disabled={disabled}
        onFocus={(e) => { setActiveIndex(-1); setOpen(true); if (value) { setQuery(''); e.currentTarget.select(); } }}
        onClick={() => { if (!disabled) setOpen(true); }}
        onChange={(e) => { setQuery(e.target.value); setOpen(true); setActiveIndex(-1); }}
        onKeyDown={handleKeyDown}
        className="w-full rounded-xl border border-gray-200 bg-gray-50/50 py-2.5 pl-9 pr-9 text-xs font-medium outline-none focus:border-cyan-400 focus:bg-white disabled:opacity-60"
      />
      {open && !disabled && (
        <div id={`${id}-options`} role="listbox" aria-label={ariaLabel} className="absolute left-0 top-full z-[60] mt-1 max-h-56 w-full overflow-y-auto rounded-xl border border-gray-200 bg-white py-1 shadow-xl">
          {filtered.length ? filtered.map((opt, idx) => (
            <div key={`${opt.value}-${idx}`} id={`${id}-option-${idx}`} role="option" aria-selected={opt.value === value} className={`cursor-pointer px-3 py-2 text-xs ${idx === activeIndex ? 'bg-cyan-50 text-cyan-800' : 'text-gray-700 hover:bg-gray-50'}`} onMouseDown={(e) => e.preventDefault()} onMouseEnter={() => setActiveIndex(idx)} onClick={() => select(opt)}>
              {opt.label}
            </div>
          )) : <div role="status" className="px-3 py-2 text-xs text-gray-500">{noResultsLabel}</div>}
        </div>
      )}
    </div>
  );
};

interface VIPManagementTabProps {
  language: string;
  t: (key: string) => string;
  prefixId?: string;
  prefixScope?: { id: string; prefix: string; name?: string; tenant_id?: string | null } | null;
  currentUserRole?: string;
}

const unwrapList = <T,>(payload: unknown): T[] => {
  if (Array.isArray(payload)) return payload as T[];
  if (!payload || typeof payload !== 'object') return [];
  const root = payload as { data?: unknown; items?: unknown };
  if (Array.isArray(root.items)) return root.items as T[];
  if (Array.isArray(root.data)) return root.data as T[];
  if (root.data && typeof root.data === 'object') return unwrapList<T>(root.data);
  return [];
};

const VIPManagementTab: React.FC<VIPManagementTabProps> = ({ language, prefixId = '', prefixScope = null, currentUserRole }) => {
  const zh = language === 'zh';
  const normalizedRole = (currentUserRole || '').trim().toLowerCase();
  const isAdmin = !currentUserRole || normalizedRole === 'administrator' || normalizedRole === 'admin';
  const canWrite = isAdmin || normalizedRole === 'operator';
  const [vips, setVips] = useState<VIP[]>([]);
  const [devices, setDevices] = useState<any[]>([]);
  const [prefixes, setPrefixes] = useState<PrefixOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [prefixLoadError, setPrefixLoadError] = useState('');
  const [prefixesLoading, setPrefixesLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState('all');
  const [pageState, setPageState] = useState({ page: 1, prefixId, q: '', vipType: 'all' });
  const page = pageState.prefixId === prefixId && pageState.q === debouncedSearch && pageState.vipType === typeFilter ? pageState.page : 1;
  const setPage = useCallback((nextPage: number) => {
    setPageState({ page: nextPage, prefixId, q: debouncedSearch, vipType: typeFilter });
  }, [prefixId, debouncedSearch, typeFilter]);
  const [pageSize, setPageSize] = useState(10);
  const [totalVips, setTotalVips] = useState(0);
  const [showAddEdit, setShowAddEdit] = useState(false);
  const [editingVip, setEditingVip] = useState<VIP | null>(null);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const isMobile = useIsMobile();
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [form, setForm] = useState({ prefix_id: prefixId, address: '', vip_type: 'F5', device_id: '', backup_device_id: '', interface_name: '', real_servers: '', description: '', status: 'active' });
  const [errorMsg, setErrorMsg] = useState('');
  const pendingCreateRequest = useRef<{ fingerprint: string; key: string } | null>(null);
  const vipRequestRef = useRef<AbortController | null>(null);
  const vipRequestSeq = useRef(0);
  const prefixRequestRef = useRef<AbortController | null>(null);
  const deviceRequestRef = useRef<AbortController | null>(null);
  const prefixPickerOptions = useMemo(() => prefixes.map((p) => {
    const name = p.name?.trim() || '';
    const cidr = p.prefix?.trim() || '';
    const label = name && cidr ? (name.toLocaleLowerCase().includes(cidr.toLocaleLowerCase()) ? name : `${name} · ${cidr}`) : name || cidr || p.id;
    return { value: p.id, label, searchText: [p.id, name, cidr].filter(Boolean).join(' ') };
  }), [prefixes]);
  const devicePickerOptions = useMemo(() => [
    { value: '', label: zh ? '不绑定设备' : 'No device', searchText: '' },
    ...devices.map((d) => {
      const name = String(d.hostname || d.name || d.id || '');
      const addr = String(d.ip_address || d.management_ip || d.ip || '');
      const label = name && addr && !name.toLocaleLowerCase().includes(addr.toLocaleLowerCase()) ? `${name} · ${addr}` : name || addr || String(d.id || '');
      return { value: String(d.id || ''), label, searchText: [d.id, d.hostname, d.name, d.ip_address, d.management_ip, d.ip].filter(Boolean).join(' ') };
    }),
  ], [devices, zh]);
  const backupDevicePickerOptions = useMemo(
    () => devicePickerOptions.map((o) => (o.value && o.value === form.device_id ? { ...o, disabled: true } : o)),
    [devicePickerOptions, form.device_id],
  );
  const vipModeOptions = [
    { value: 'F5', label: 'F5 LTM' }, { value: 'HSRP', label: 'Cisco HSRP' }, { value: 'VRRP', label: 'VRRP' },
    { value: 'anycast', label: zh ? '任播 Anycast' : 'Anycast' }, { value: 'Keepalived', label: 'Keepalived' },
    { value: 'Nginx', label: 'Nginx Proxy' }, { value: 'SLB', label: 'Cloud SLB' },
  ];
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
  const loadDevices = useCallback(async () => {
    deviceRequestRef.current?.abort();
    const controller = new AbortController();
    deviceRequestRef.current = controller;
    try {
      const result = await cachedIpamFetchJson('/api/devices?mode=light', { headers: authHeaders(), signal: controller.signal });
      if (controller.signal.aborted || deviceRequestRef.current !== controller) return;
      if (result.ok) {
        setDevices(unwrapList<any>(result.data));
      } else {
        setDevices([]);
        setLoadError((c) => c || (result.status === 401 ? (zh ? '登录已过期，请重新登录后重试。' : 'Your session has expired. Sign in and retry.')
          : result.status === 403 ? (zh ? '当前账号没有读取设备选项的权限。' : 'You do not have permission to load device options.')
          : (zh ? '加载设备选项失败。' : 'Failed to load device options.')));
      }
    } catch (e) {
      if (controller.signal.aborted || (e instanceof DOMException && e.name === 'AbortError')) return;
      setDevices([]);
    } finally {
      if (deviceRequestRef.current === controller) deviceRequestRef.current = null;
    }
  }, [zh]);
  const loadData = useCallback(async () => {
    vipRequestRef.current?.abort();
    const controller = new AbortController();
    vipRequestRef.current = controller;
    const seq = ++vipRequestSeq.current;
    setLoading(true); setLoadError('');
    try {
      const q = new URLSearchParams({ q: debouncedSearch, vip_type: typeFilter, page: String(page), page_size: String(pageSize) });
      if (prefixId) q.set('prefix_id', prefixId);
      const vipRes = await fetch(`/api/ipam/vips?${q.toString()}`, { headers: authHeaders(), signal: controller.signal });
      if (controller.signal.aborted || seq !== vipRequestSeq.current) return;
      if (vipRes.ok) {
        const payload = await vipRes.json().catch(() => null);
        if (controller.signal.aborted || seq !== vipRequestSeq.current) return;
        const data = payload?.data && !Array.isArray(payload.data) ? payload.data : payload;
        const nextItems = Array.isArray(data) ? data : (Array.isArray(data?.items) ? data.items : []);
        const nextTotal = Array.isArray(data) ? data.length : Number(data?.total || 0);
        const maxPage = Math.max(1, Math.ceil(nextTotal / Math.max(1, pageSize)));
        if (page > maxPage) {
          setPage(maxPage);
          return;
        }
        setVips(nextItems);
        setTotalVips(nextTotal);
      } else {
        setVips([]); setTotalVips(0);
        const err = await vipRes.json().catch(() => null);
        const detail = typeof err?.detail === 'string' ? err.detail : null;
        setLoadError(vipRes.status === 401 ? (zh ? '登录已过期，请重新登录后重试。' : 'Your session has expired. Sign in and retry.')
          : vipRes.status === 403 ? (zh ? '当前账号没有查看 VIP 的权限。' : 'You do not have permission to view VIPs.')
          : (detail || (zh ? '加载 VIP 列表失败，请重试。' : 'Failed to load VIPs. Please retry.')));
      }
    } catch (e) {
      if (controller.signal.aborted || seq !== vipRequestSeq.current || (e instanceof DOMException && e.name === 'AbortError')) return;
      setVips([]); setTotalVips(0);
      setLoadError(zh ? '加载 VIP 配置失败，请检查网络后重试。' : 'Failed to load VIP data. Check the connection and retry.');
    } finally {
      if (!controller.signal.aborted && seq === vipRequestSeq.current) setLoading(false);
    }
  }, [debouncedSearch, page, pageSize, prefixId, setPage, typeFilter, zh]);
  const loadPrefixes = useCallback(async (forceRefresh = false) => {
    if (prefixId) {
      setPrefixes(prefixScope ? [{ id: prefixId, prefix: prefixScope.prefix, name: prefixScope.name }] : []);
      setPrefixLoadError('');
      return;
    }
    prefixRequestRef.current?.abort();
    const controller = new AbortController();
    prefixRequestRef.current = controller;
    setPrefixesLoading(true); setPrefixLoadError('');
    try {
      const result = await cachedIpamFetchJson('/api/ipam/subnets?include_metrics=false', {
        headers: authHeaders(),
        signal: controller.signal,
        forceRefresh,
      });
      if (controller.signal.aborted || prefixRequestRef.current !== controller) return;
      if (!result.ok) {
        setPrefixes([]);
        setPrefixLoadError(result.status === 403 ? (zh ? '当前账号没有查看可用网段的权限。' : 'You do not have permission to view available prefixes.')
          : result.status === 401 ? (zh ? '登录已过期，请重新登录后重试。' : 'Your session has expired. Sign in and retry.')
          : (zh ? '加载网段列表失败，请重试。' : 'Failed to load prefixes. Please retry.'));
        return;
      }
      const items = unwrapList<PrefixOption>(result.data);
      setPrefixes(items.map((i) => ({ ...i, prefix: String(i.prefix || (i as PrefixOption & { prefix_cidr?: string }).prefix_cidr || '') })));
    } catch (err) {
      if (controller.signal.aborted || (err instanceof DOMException && err.name === 'AbortError')) return;
      setPrefixes([]);
      setPrefixLoadError(zh ? '加载网段列表失败，请重试。' : 'Failed to load prefixes. Please retry.');
    } finally {
      if (prefixRequestRef.current === controller) {
        prefixRequestRef.current = null;
        setPrefixesLoading(false);
      }
    }
  }, [prefixId, prefixScope, zh]);
  useEffect(() => {
    void loadData();
    return () => { vipRequestRef.current?.abort(); };
  }, [loadData]);
  useEffect(() => {
    void loadDevices();
    return () => { deviceRequestRef.current?.abort(); };
  }, [loadDevices]);
  useEffect(() => {
    if (prefixId) {
      setPrefixes(prefixScope ? [{ id: prefixId, prefix: prefixScope.prefix, name: prefixScope.name }] : []);
      setPrefixLoadError('');
    } else if (showAddEdit) {
      void loadPrefixes();
    }
    return () => { prefixRequestRef.current?.abort(); };
  }, [loadPrefixes, prefixId, prefixScope, showAddEdit]);
  const openForm = useCallback((vip: VIP | null = null) => {
    if (!canWrite) return;
    setErrorMsg(''); pendingCreateRequest.current = null; setEditingVip(vip);
    setForm(vip ? {
      prefix_id: vip.prefix_id || prefixId || '', address: vip.address, vip_type: vip.vip_type,
      device_id: vip.device_id || '', backup_device_id: vip.backup_device_id || '',
      interface_name: vip.interface_name || '', real_servers: vip.real_servers || '', description: vip.description || '', status: vip.status || 'active',
    } : { prefix_id: prefixId || '', address: '', vip_type: 'F5', device_id: '', backup_device_id: '', interface_name: '', real_servers: '', description: '', status: 'active' });
    setShowAddEdit(true);
  }, [canWrite, prefixId]);
  const handleSave = async () => {
    if (!canWrite || saving) return;
    setErrorMsg('');
    if (form.device_id && form.backup_device_id && form.device_id.trim() === form.backup_device_id.trim()) {
      setErrorMsg(zh ? '绑定控制主设备和备用设备不能选择同一台设备。' : 'The primary and standby devices must be different.');
      return;
    }
    const selectedPrefixId = prefixId || form.prefix_id;
    if (prefixId && !prefixScope) { setErrorMsg(zh ? '当前网段尚未加载完成，请稍后重试。' : 'The current Prefix has not loaded yet. Retry in a moment.'); return; }
    if (!selectedPrefixId) { setErrorMsg(zh ? '请选择明确的归属前缀' : 'Select an explicit Prefix for this VIP'); return; }
    if (!form.address || !form.vip_type) { setErrorMsg(zh ? '请填写所有必填字段' : 'Please fill all required fields'); return; }
    const payload = { ...form, prefix_id: selectedPrefixId, device_id: form.device_id || '', backup_device_id: form.backup_device_id || '', ...(editingVip ? { expected_revision: editingVip.revision } : {}) };
    setSaving(true);
    try {
      const res = await fetch(editingVip ? `/api/ipam/vips/${editingVip.id}` : '/api/ipam/vips', {
        method: editingVip ? 'PUT' : 'POST',
        headers: { ...authHeaders(true), ...(!editingVip ? { 'Idempotency-Key': getCreateIdempotencyKey(payload) } : {}) },
        body: JSON.stringify(payload),
      });
      if (res.ok) { if (!editingVip) pendingCreateRequest.current = null; setShowAddEdit(false); setEditingVip(null); void loadData(); }
      else { const err = await res.json().catch(() => ({})); setErrorMsg(typeof err?.detail === 'string' && err.detail.trim() ? err.detail : (zh ? '操作失败' : 'Operation failed')); }
    } catch { setErrorMsg(zh ? '网络请求错误' : 'Network request error'); }
    finally { setSaving(false); }
  };
  const handleDelete = async (id: string) => {
    if (!canWrite || deleting) return;
    const vip = vips.find((i) => i.id === id);
    if (!vip) return;
    setDeleting(true);
    setDeleteError('');
    try {
      const res = await fetch(`/api/ipam/vips/${encodeURIComponent(id)}?expected_revision=${encodeURIComponent(String(vip.revision))}`, { method: 'DELETE', headers: authHeaders() });
      if (res.ok) {
        setShowDeleteConfirm(null);
        if (vips.length === 1 && page > 1) setPage(page - 1);
        else void loadData();
      } else {
        const err = await res.json().catch(() => ({}));
        setDeleteError(typeof err?.detail === 'string' && err.detail.trim() ? err.detail : (zh ? '删除失败，请重试。' : 'Failed to delete VIP. Please retry.'));
      }
    } catch (e) {
      console.error(e);
      setDeleteError(zh ? '网络请求错误，删除未完成。' : 'Network error. Deletion was not completed.');
    } finally {
      setDeleting(false);
    }
  };
  const tableContainerRef = useRef<HTMLDivElement>(null);
  const deviceNameMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const d of devices) {
      const id = d?.id != null ? String(d.id) : '';
      if (!id) continue;
      const name = String(d.hostname || d.name || d.id || '');
      if (name) map.set(id, name);
    }
    return map;
  }, [devices]);
  const getDeviceName = useCallback((id: string | null, supplied?: string | null) => supplied || (id ? deviceNameMap.get(id) || '-' : '-'), [deviceNameMap]);
  const exportData = useCallback(async () => {
    const params = new URLSearchParams({ q: search.trim(), vip_type: typeFilter, status: 'all' });
    if (prefixId) params.set('prefix_id', prefixId);
    const allVips = await fetchAllIpamExportItems<VIP>('/api/ipam/vips', params);
    const tableEl = tableContainerRef.current?.querySelector('table') ?? null;
    return buildVisibleIpamExportData(tableEl, [
      { header: zh ? '虚拟IP (VIP)' : 'Virtual IP', value: (v) => v.address },
      { header: zh ? '地址空间' : 'Address Space', value: (v) => (v.scope_pending || !v.address_space_id ? (zh ? '范围待确认' : 'Scope pending') : (v.address_space_name || v.address_space_id)) },
      { header: zh ? '所属网段' : 'Network Prefix', value: (v) => v.prefix_cidr || v.prefix_id || '-' },
      { header: zh ? '高可用模式类型' : 'VIP Protocol Type', value: (v) => v.vip_type },
      { header: zh ? '绑定控制设备' : 'Bound Controller', value: (v) => getDeviceName(v.device_id, v.device_name) },
      { header: zh ? '备用/Standby 设备' : 'Standby Device', value: (v) => getDeviceName(v.backup_device_id, v.backup_device_name) },
      { header: zh ? '控制接口' : 'Interface', value: (v) => v.interface_name || '-' },
      { header: zh ? '物理服务器组 (Real Servers)' : 'Underlying Real Servers', value: (v) => v.real_servers || '-' },
      { header: zh ? '状态' : 'Status', value: (v) => v.status.toUpperCase() },
      { header: zh ? '备注说明' : 'Description', value: (v) => v.description || '-' },
    ], allVips);
  }, [getDeviceName, prefixId, search, typeFilter, zh]);
  const columns = useMemo<VirtualColumnDef<VIP>[]>(() => [
    { key: 'address', header: zh ? '虚拟IP (VIP)' : 'Virtual IP', renderCell: (n) => <span className="font-mono font-extrabold text-xs text-gray-800">{n.address}</span> },
    {
      key: 'scope', header: zh ? '地址空间' : 'Address Space',
      renderCell: (n) => n.scope_pending || !n.address_space_id
        ? <span className="inline-flex rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-800">{zh ? '范围待确认' : 'Scope pending'}</span>
        : <span className="text-xs font-semibold text-gray-700">{n.address_space_name || n.address_space_id}</span>,
    },
    { key: 'prefix', header: zh ? '所属网段' : 'Network Prefix', renderCell: (n) => <span className="font-mono text-[10px] text-gray-600">{n.prefix_cidr || n.prefix_id || '-'}</span> },
    { key: 'vip_type', header: zh ? '高可用模式类型' : 'VIP Protocol Type', renderCell: (n) => <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-cyan-50 text-cyan-600 border border-cyan-500/10">{n.vip_type}</span> },
    { key: 'device', header: zh ? '绑定控制设备' : 'Bound Controller', renderCell: (n) => <span className="text-xs font-semibold text-gray-500">{getDeviceName(n.device_id, n.device_name)}</span> },
    { key: 'backup', header: zh ? '备用/Standby 设备' : 'Standby Device', renderCell: (n) => <span className="text-xs font-semibold text-gray-500">{getDeviceName(n.backup_device_id, n.backup_device_name)}</span> },
    { key: 'interface_name', header: zh ? '控制接口' : 'Interface', renderCell: (n) => <span className="text-xs text-gray-600 font-semibold">{n.interface_name || '-'}</span> },
    {
      key: 'real_servers', header: zh ? '物理服务器组 (Real Servers)' : 'Underlying Real Servers',
      renderCell: (n) => n.real_servers ? <div className="flex items-center gap-1"><Link2 size={12} className="text-gray-400" /><span className="font-mono text-xs text-indigo-600 font-semibold bg-indigo-50/50 px-2 py-0.5 rounded-md">{n.real_servers}</span></div> : '-',
    },
    {
      key: 'status', header: zh ? '状态' : 'Status',
      renderCell: (n) => {
        const s = String(n.status || '').toLowerCase();
        const style = s === 'active' ? ['bg-emerald-50 text-emerald-600 border-emerald-500/10', 'bg-emerald-500']
          : s === 'reserved' || s === 'standby' ? ['bg-amber-50 text-amber-700 border-amber-500/10', 'bg-amber-500']
          : ['bg-slate-100 text-slate-600 border-slate-300', 'bg-slate-400'];
        return <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border text-[10px] font-bold ${style[0]}`}><span className={`w-1 h-1 rounded-full ${style[1]}`} />{n.status.toUpperCase()}</span>;
      },
    },
    { key: 'description', header: zh ? '备注说明' : 'Description', renderCell: (n) => <span className="text-xs text-gray-400 max-w-[150px] truncate block">{n.description || '-'}</span> },
    {
      key: 'actions', header: zh ? '操作' : 'Actions', align: 'right',
      renderCell: (n) => canWrite ? (
        <ActionIconGroup label={zh ? 'VIP 操作' : 'VIP actions'}>
          <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => openForm(n)} />
          <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setDeleteError(''); setShowDeleteConfirm(n.id); }} />
        </ActionIconGroup>
      ) : null,
    },
  ], [canWrite, getDeviceName, openForm, zh]);
  return (
    <div className="flex-1 flex flex-col h-full overflow-hidden px-4 py-3 sm:px-6 sm:py-5 space-y-4">
      <PageHero
        icon={ShieldCheck}
        title={zh ? 'Virtual IP (VIP) 虚拟IP管理' : 'Virtual IP (VIP) Management'}
        subtitle={zh ? '统一登记管理网络负载均衡、高可用冗余协议下的虚拟IP（VIP），并关联底层真实物理服务器(Real Servers)' : 'Manage Virtual IPs supporting HSRP, VRRP, Keepalived, or load balancers.'}
        actions={
          <div className="flex items-center gap-2">
            <TableExportMenu exportData={exportData} filename="ipam-vips" language={zh ? 'zh' : 'en'} disabled={loading || vips.length === 0} />
            {canWrite && (
              <button type="button" onClick={() => openForm(null)} disabled={Boolean(prefixId && !prefixScope)} className="flex items-center gap-1.5 px-4 py-2 bg-gradient-to-r from-cyan-500 to-blue-600 hover:from-cyan-600 hover:to-blue-700 text-white rounded-xl text-xs font-bold shadow-lg shadow-cyan-500/20">
                <Plus size={14} />{zh ? '新增虚拟 IP' : 'Create VIP'}
              </button>
            )}
          </div>
        }
        extras={
          <div className="flex flex-wrap items-center gap-2 w-full md:w-auto">
            <select value={typeFilter} onChange={(e) => { setTypeFilter(e.target.value); }} className="w-full sm:w-auto px-3.5 py-1.5 rounded-xl border border-black/5 bg-white text-xs font-semibold text-gray-500 outline-none">
              <option value="all">{zh ? '所有高可用类型' : 'All VIP Types'}</option>
              {vipModeOptions.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
            <div className="relative w-full sm:flex-1 md:w-64">
              <Search size={14} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-gray-400" />
              <input type="search" value={search} onChange={(e) => { setSearch(e.target.value); }} placeholder={zh ? '搜索VIP地址、真实服务器...' : 'Search VIPs...'} className="w-full pl-10 pr-4 py-1.5 text-xs rounded-xl border border-black/5 bg-gray-50/50 outline-none focus:border-cyan-400 focus:bg-white font-medium" />
            </div>
          </div>
        }
      />
      <div ref={tableContainerRef} className={`flex-1 min-h-0 overflow-hidden ${isMobile ? 'flex flex-col gap-2.5' : ''}`}>
        {isMobile ? (
          <>
            <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
              {loading && vips.length === 0 ? (
                <div className="flex min-h-[160px] items-center justify-center rounded-xl border border-black/5 bg-white text-xs text-gray-500">{zh ? '加载中...' : 'Loading...'}</div>
              ) : loadError ? (
                <div role="alert" className="flex min-h-[160px] flex-col items-center justify-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 text-center text-xs text-rose-700">
                  <span>{loadError}</span>
                  <button type="button" onClick={() => void loadData()} className="rounded-lg bg-white px-3 py-1.5 font-semibold text-rose-700">{zh ? '重试' : 'Retry'}</button>
                </div>
              ) : vips.length === 0 ? (
                <div className="flex min-h-[160px] items-center justify-center rounded-xl border border-black/5 bg-white px-4 text-center text-xs text-gray-500">{zh ? '暂无高可用虚拟IP (VIP) 记录' : 'No Virtual IPs configured'}</div>
              ) : (
                <MobileCardList>
                  {vips.map((n) => {
                    const s = String(n.status || '').toLowerCase();
                    const style = s === 'active' ? ['bg-emerald-50 text-emerald-600 border-emerald-500/10', 'bg-emerald-500']
                      : s === 'reserved' || s === 'standby' ? ['bg-amber-50 text-amber-700 border-amber-500/10', 'bg-amber-500']
                      : ['bg-slate-100 text-slate-600 border-slate-300', 'bg-slate-400'];
                    return (
                      <MobileCard
                        key={n.id}
                        title={<span className="font-mono">{n.address}</span>}
                        subtitle={`${n.vip_type}${n.prefix_cidr || n.prefix_id ? ` · ${n.prefix_cidr || n.prefix_id}` : ''}`}
                        badge={
                          <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold ${style[0]}`}>
                            <span className={`h-1.5 w-1.5 rounded-full ${style[1]}`} />
                            {n.status.toUpperCase()}
                          </span>
                        }
                        actions={canWrite ? (
                          <ActionIconGroup label={zh ? 'VIP 操作' : 'VIP actions'}>
                            <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => openForm(n)} />
                            <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setDeleteError(''); setShowDeleteConfirm(n.id); }} />
                          </ActionIconGroup>
                        ) : undefined}
                      >
                        <MobileCardField label={zh ? '地址空间' : 'Space'} value={n.scope_pending || !n.address_space_id ? (zh ? '范围待确认' : 'Scope pending') : (n.address_space_name || n.address_space_id)} />
                        <MobileCardField label={zh ? '主设备' : 'Primary'} value={getDeviceName(n.device_id, n.device_name)} />
                        <MobileCardField label={zh ? '备用设备' : 'Standby'} value={getDeviceName(n.backup_device_id, n.backup_device_name)} />
                        {n.interface_name && <MobileCardField label={zh ? '接口' : 'Interface'} value={n.interface_name} />}
                        {n.real_servers && <MobileCardField label="Real Servers" value={<span className="font-mono text-indigo-600">{n.real_servers}</span>} />}
                        {n.description && <MobileCardField label={zh ? '备注' : 'Notes'} value={n.description} />}
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              )}
            </div>
            <div className="shrink-0 rounded-xl border border-black/5 bg-white px-2 py-1.5">
              <Pagination currentPage={page} totalItems={totalVips} itemsPerPage={pageSize} onPageChange={setPage} onItemsPerPageChange={(s) => { setPageSize(s); setPage(1); }} language={language} alwaysVisible />
            </div>
          </>
        ) : (
          <VirtualDataTable
            rows={vips}
            columns={columns}
            getRowKey={(n) => n.id}
            loading={loading}
            error={loadError || null}
            onRetry={() => void loadData()}
            language={language}
            emptyTitle={zh ? '暂无高可用虚拟IP (VIP) 记录' : 'No Virtual IPs configured'}
            pagination={{ currentPage: page, totalItems: totalVips, itemsPerPage: pageSize, onPageChange: setPage, onItemsPerPageChange: (s) => { setPageSize(s); setPage(1); }, alwaysVisible: true }}
          />
        )}
      </div>
      <CrudModal
        open={showAddEdit}
        onClose={() => { setShowAddEdit(false); setEditingVip(null); }}
        title={editingVip ? (zh ? '编辑虚拟 IP' : 'Edit Virtual IP') : (zh ? '新增虚拟 IP' : 'Create Virtual IP')}
        description={zh ? '声明一个新的VIP并绑定网络设备控制器' : 'Create a new VIP bound to a network device controller.'}
        size="md"
        language={language}
        submitting={saving}
        error={errorMsg || null}
        submitLabel={zh ? '确认保存' : 'Save'}
        onSubmit={handleSave}
      >
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="space-y-1.5 sm:col-span-2">
            <label htmlFor="vip-prefix" className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '归属前缀 *' : 'Parent Prefix *'}</label>
            {prefixId ? (
              <div id="vip-prefix" className="rounded-xl border border-cyan-100 bg-cyan-50/60 px-4 py-2.5 text-xs font-semibold text-cyan-800">{prefixScope?.prefix || prefixLoadError || (zh ? '正在加载当前网段…' : 'Loading current Prefix…')}</div>
            ) : (
              <>
                <SearchablePicker id="vip-prefix" ariaLabel={zh ? '归属前缀' : 'Parent Prefix'} value={form.prefix_id} options={prefixPickerOptions} placeholder={zh ? '搜索前缀名称或 CIDR' : 'Search prefix name or CIDR'} noResultsLabel={zh ? '没有匹配的前缀' : 'No matching prefixes'} disabled={prefixesLoading || Boolean(prefixLoadError)} onChange={(v) => setForm((c) => ({ ...c, prefix_id: v }))} />
                {prefixesLoading && <p role="status" className="ml-1 text-[10px] text-gray-500">{zh ? '正在加载网段…' : 'Loading prefixes…'}</p>}
                {prefixLoadError && (
                  <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-[10px] font-semibold text-rose-700">
                    <span>{prefixLoadError}</span>
                    <button type="button" onClick={() => void loadPrefixes(true)} disabled={prefixesLoading} className="rounded-lg bg-white px-2.5 py-1 text-rose-700 shadow-sm">{zh ? '重试' : 'Retry'}</button>
                  </div>
                )}
              </>
            )}
            {editingVip && (editingVip.scope_pending || !editingVip.address_space_id) && <p role="status" className="ml-1 text-[10px] font-semibold text-amber-700">{zh ? '此 VIP 尚未确认地址空间。请选择有权限的 Prefix 后保存，系统会按该前缀明确归属。' : 'This VIP has no confirmed scope. Select an authorized Prefix and save to establish its scope.'}</p>}
            {!prefixId && form.prefix_id && prefixes.find((p) => p.id === form.prefix_id) && <p className="ml-1 text-[10px] text-cyan-700">{zh ? `VIP 地址必须位于 ${prefixes.find((p) => p.id === form.prefix_id)?.prefix} 内。` : `The VIP address must be inside ${prefixes.find((p) => p.id === form.prefix_id)?.prefix}.`}</p>}
          </div>
          <div className="space-y-1.5 sm:col-span-2">
            <label htmlFor="vip-address" className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '虚拟 IP 地址 (VIP) *' : 'Virtual IP Address *'}</label>
            <input id="vip-address" type="text" value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} placeholder="e.g. 10.1.1.100" className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50 outline-none focus:border-cyan-400 focus:bg-white font-medium" />
          </div>
          <div className="sm:col-span-2 space-y-1.5">
            <div id="ipam-vip-type-label" className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '高可用技术模式 *' : 'VIP Mode *'}</div>
            <div role="radiogroup" aria-labelledby="ipam-vip-type-label" className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {vipModeOptions.map((opt) => (
                <label key={opt.value} className={`flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2 text-xs font-medium ${form.vip_type === opt.value ? 'border-cyan-300 bg-cyan-50 text-cyan-800' : 'border-gray-200 bg-gray-50/50 text-gray-600'}`}>
                  <input type="radio" name="ipam-vip-type" value={opt.value} checked={form.vip_type === opt.value} onChange={() => setForm((c) => ({ ...c, vip_type: opt.value }))} className="accent-cyan-600" />
                  <span>{opt.label}</span>
                </label>
              ))}
            </div>
          </div>
          <div className="space-y-1.5">
            <label htmlFor="vip-bound-device" className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '绑定控制主设备' : 'Bound Device'}</label>
            <SearchablePicker id="vip-bound-device" ariaLabel={zh ? '绑定控制主设备' : 'Bound Device'} value={form.device_id} options={devicePickerOptions} placeholder={zh ? '搜索设备名称或 IP' : 'Search device name or IP'} noResultsLabel={zh ? '没有匹配的设备' : 'No matching devices'} onChange={(v) => setForm((c) => ({ ...c, device_id: v, backup_device_id: v && v === c.backup_device_id ? '' : c.backup_device_id }))} />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="vip-standby-device" className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '备用/Standby 设备' : 'Standby Device'}</label>
            <SearchablePicker id="vip-standby-device" ariaLabel={zh ? '备用/Standby 设备' : 'Standby Device'} value={form.backup_device_id} options={backupDevicePickerOptions} placeholder={zh ? '搜索设备名称或 IP' : 'Search device name or IP'} noResultsLabel={zh ? '没有匹配的设备' : 'No matching devices'} onChange={(v) => setForm((c) => ({ ...c, backup_device_id: v }))} />
          </div>
          <div className="space-y-1.5">
            <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '虚拟/物理控制接口' : 'Interface'}</label>
            <input type="text" value={form.interface_name} onChange={(e) => setForm({ ...form, interface_name: e.target.value })} placeholder="e.g. VIP100" className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50 outline-none focus:border-cyan-400 focus:bg-white font-medium" />
          </div>
          {editingVip && (
            <div className="space-y-1.5">
              <label htmlFor="vip-status" className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '状态' : 'Status'}</label>
              <select id="vip-status" value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50 outline-none focus:border-cyan-400 focus:bg-white font-medium">
                <option value="active">{zh ? '启用 (Active)' : 'Active'}</option>
                <option value="reserved">{zh ? '保留 (Reserved)' : 'Reserved'}</option>
                <option value="standby">{zh ? '备援 (Standby)' : 'Standby'}</option>
                <option value="deprecated">{zh ? '已弃用 (Deprecated)' : 'Deprecated'}</option>
              </select>
            </div>
          )}
          <div className="space-y-1.5 sm:col-span-2">
            <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '底层物理服务器 (Real Servers) IP' : 'Underlying Real Servers'}</label>
            <textarea value={form.real_servers} onChange={(e) => setForm({ ...form, real_servers: e.target.value })} placeholder={zh ? '例如：10.1.1.11, 10.1.1.12' : 'e.g. 10.1.1.11, 10.1.1.12'} rows={2} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50 resize-none" />
          </div>
          <div className="space-y-1.5 sm:col-span-2">
            <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '备注说明' : 'Description'}</label>
            <textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} rows={2} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50 resize-none" />
          </div>
        </div>
      </CrudModal>
      <CrudModal
        open={Boolean(showDeleteConfirm)}
        onClose={() => { setShowDeleteConfirm(null); setDeleteError(''); }}
        title={zh ? '删除虚拟 IP 记录？' : 'Delete VIP?'}
        size="sm"
        language={language}
        submitting={deleting}
        error={deleteError || null}
        submitLabel={zh ? '确定删除' : 'Delete'}
        onSubmit={() => { if (showDeleteConfirm) void handleDelete(showDeleteConfirm); }}
      >
        <p className="text-xs text-gray-500 leading-relaxed">
          {zh ? '确定要删除此负载均衡 VIP 虚拟IP配置记录吗？删除后关联的底层物理服务器映射也会一并清理。' : 'Are you sure you want to delete this Virtual IP? Relational servers mapped below it will also be cleared.'}
        </p>
      </CrudModal>
    </div>
  );
};

export default VIPManagementTab;

