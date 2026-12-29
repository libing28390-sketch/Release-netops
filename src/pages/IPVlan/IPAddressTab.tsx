import { fetchPoolOptions, ipamLookupPages } from './ipamLookupPages';
import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { MapPin, Plus, Trash2, Search, Pencil, LoaderCircle, Upload, BookOpen, SlidersHorizontal, X } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import PageHero from '../../components/PageHero';
import { ActionIconButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { TableExportMenu } from '../../components/ui/TableExportMenu';
import { VirtualDataTable, type VirtualColumnDef } from '../../components/ui/VirtualDataTable';
import { CrudModal } from '../../components/ui/CrudModal';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import Pagination from '../../components/Pagination';
import { useIsMobile } from '../../hooks/useIsMobile';
import { authHeaders as httpAuthHeaders } from '../../api/http';
import { cachedIpamFetchJson } from './ipamReferenceCache';
import { formatMacAddress } from '../../utils/resourceFormatters';
import { buildVisibleIpamExportData, fetchAllIpamExportItems } from './ipamExport';
import { buildIPAddressInventoryQuery } from './ipAddressQuery';
import {
  getIPAddressRegisteredPrefixLabel,
  getIPAddressObservationStatus,
  getIPAddressSourceLabel,
  getIPAddressTimestampPresentation,
  formatIPAddressLocalTime,
} from './ipAddressTablePresentation';
import IpamQuickStartGuide from './IpamQuickStartGuide';
import IPAddressDetailDrawer from './IPAddressDetailDrawer';
import { DeviceInterfaceSelect } from './DeviceInterfaceSelect';
import { IPAddressImportModal } from './IPAddressImportModal';
import { describeInterfaceLiveness, type InterfaceLiveness } from './interfaceLiveness';

interface IPAddress {
  id: string; revision: number; subnet_id: string; address: string; hostname: string; device_id: string;
  interface_id?: string; interface_name: string; mac_address: string; device_type: string; purpose?: string;
  classification_inferred?: boolean; interface_mac?: string; interface_mac_source?: string;
  interface_mac_conflict?: string[]; interface_liveness?: InterfaceLiveness; status: string;
  description: string; info_point?: string; department?: string; owner?: string;
  expires_at?: string; last_seen: string; created_at: string; updated_at: string;
  site_id?: string; site_name?: string; subnet_prefix?: string; observed_prefix?: string;
  prefix_match_status?: 'global_default' | 'vrf_unavailable' | 'unmatched' | 'scope_pending' | 'matched';
  interface_admin_status?: string; interface_oper_status?: string; subnet_name?: string; network_type?: string;
  source?: 'manual' | 'manual+discovered' | 'discovered' | 'prefix_gateway' | 'interface_cli';
  source_type?: string; has_interface_observation?: boolean; is_discovered?: boolean;
  is_prefix_gateway?: boolean; is_virtual_gateway?: boolean; discovered_last_seen?: string;
  available_after?: string; switch_name?: string; switch_port?: string; observed_switch_name?: string;
  observed_switch_port?: string; observed_hostname?: string; observed_mac_address?: string;
  observed_source_device_name?: string; observed_source_type?: string; observed_context_type?: string;
  observed_context_key?: string; observed_arp_interface?: string; context_type?: string;
  matched_prefix_id?: string; prefix_candidate?: boolean; local_context_key?: string; scope_status?: string; address_space_id?: string; vlan?: string;
  vlan_number?: string; vlan_name?: string; vrf_name?: string;
  observed_vlan?: string; observed_switch_id?: string; bound_device_hostname?: string;
  asset_match?: 'management_ip' | 'business_ip' | 'ambiguous';
  linked_asset_id?: string; asset_tag?: string; asset_serial_number?: string; asset_hostname?: string;
  asset_vendor?: string; asset_model?: string; asset_management_ip?: string; asset_business_ip?: string;
  observed_asset_tag?: string; observed_asset_serial_number?: string; observed_asset_hostname?: string;
  observed_asset_vendor?: string; observed_asset_model?: string; observed_asset_management_ip?: string;
  observed_asset_business_ip?: string;
}

interface IPAddressPoolOption {
  id: string; name: string; start_ip: string; end_ip: string; status: string; management_mode: string;
  allocation_allowed: boolean | number; mark_populated: boolean | number; policy_pending: boolean | number;
}
interface DeviceCandidate {
  id: string; hostname?: string; ip_address?: string; asset_id?: string; asset_tag?: string;
  asset_serial_number?: string; asset_hostname?: string; asset_vendor?: string; asset_model?: string;
  asset_management_ip?: string; asset_business_ip?: string; asset_type?: string;
}
interface SiteSummary { id: string; name: string; code: string; count: number; ip_count?: number }
interface IPAddressInventorySummary { pending_candidates?: number; total: number; active_count: number; reserved_count: number; deprecated_count: number; vlan_count: number; gateways: number; virtual_gateways: number; prefixes: number; manual: number; interface_observed: number; discovered: number }
interface Prefix {
  id: string; prefix: string; name: string; site_id?: string; parent_prefix_id?: string | null;
  status?: string; network_type?: string; gateway?: string; vrf_id?: string; vrf_name?: string; vlan_id?: string; vlan_display_name?: string;
}
interface IPAddressTabProps { language: string; t: (key: string) => string; currentUserRole?: string }

const MAX_PREFIX_OPTIONS = 100;

const toDateTimeLocalValue = (raw?: string | null): string => {
  if (!raw) return '';
  const trimmed = String(raw).trim();
  if (!trimmed) return '';
  if (/(?:Z|[+-]\d{2}:?\d{2})$/i.test(trimmed)) {
    const dt = new Date(trimmed);
    if (!Number.isNaN(dt.getTime())) {
      const pad = (n: number) => String(n).padStart(2, '0');
      return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
    }
  }
  const match = trimmed.match(/^(\d{4}-\d{2}-\d{2})[T\s](\d{2}:\d{2})/);
  return match ? `${match[1]}T${match[2]}` : '';
};

const isEnabledFlag = (v: unknown) => v === true || v === 1;
const isDisabledFlag = (v: unknown) => v === false || v === 0;

export function filterAllocatableAddressPools(value: unknown): IPAddressPoolOption[] {
  return (Array.isArray(value) ? value : []).filter((item): item is IPAddressPoolOption => {
    if (!item || typeof item !== 'object') return false;
    const p = item as Partial<IPAddressPoolOption>;
    return Boolean(p.id) && String(p.status || '').toLowerCase() === 'active'
      && p.management_mode === 'local_static' && isEnabledFlag(p.allocation_allowed)
      && isDisabledFlag(p.mark_populated) && isDisabledFlag(p.policy_pending);
  }).map(p => ({
    ...p, id: String(p.id), name: String(p.name || p.id),
    start_ip: String(p.start_ip || ''), end_ip: String(p.end_ip || ''),
    status: String(p.status || ''), management_mode: String(p.management_mode || ''),
  }));
}

export function buildNextAvailableIpUrl(prefixId: string, poolId = ''): string {
  const qs = poolId ? `?${new URLSearchParams({ pool_id: poolId })}` : '';
  return `/api/ipam/subnets/${encodeURIComponent(prefixId)}/next-available-ip${qs}`;
}

export class RegisteredAddressLookupError extends Error {
  constructor(readonly reason: 'invalid_request' | 'invalid_response' | 'missing' | 'ambiguous' | 'http', readonly status?: number) {
    super(reason);
    this.name = 'RegisteredAddressLookupError';
  }
}

export async function fetchRegisteredAddressForEdit(
  row: Pick<IPAddress, 'id' | 'subnet_id' | 'address'>,
  options: { headers?: HeadersInit; signal?: AbortSignal; fetcher?: typeof fetch } = {},
): Promise<IPAddress> {
  if (!row.id || !row.subnet_id || !row.address) throw new RegisteredAddressLookupError('invalid_request');
  const query = new URLSearchParams({ site_id: 'all', registered_only: 'true', prefix_id: row.subnet_id, q: row.address });
  for await (const page of ipamLookupPages('/api/ipam/addresses', query, options)) {
    if (!page.items) {
      if (page.status) throw new RegisteredAddressLookupError('http', page.status);
      throw new RegisteredAddressLookupError('invalid_response');
    }
    const matches = page.items.filter((i): i is IPAddress => !!i && typeof i === 'object' && 'id' in i && i.id === row.id);
    if (matches.length > 1) throw new RegisteredAddressLookupError('ambiguous');
    if (!matches.length) continue;
    if (!Number.isSafeInteger(matches[0].revision) || matches[0].revision < 1) throw new RegisteredAddressLookupError('invalid_response');
    return matches[0];
  }
  throw new RegisteredAddressLookupError('missing');
}

export function getIPAddressReadOnlyDisplayFields(address: Pick<IPAddress,
  'hostname' | 'observed_hostname' | 'switch_name' | 'observed_switch_name' | 'bound_device_hostname'
  | 'switch_port' | 'observed_switch_port' | 'interface_name' | 'mac_address' | 'observed_mac_address'
>) {
  return {
    hostname: address.hostname || address.observed_hostname || '',
    switchName: address.observed_switch_name || address.switch_name || address.bound_device_hostname || '',
    switchPort: address.observed_switch_port || address.switch_port || address.interface_name || '',
    macAddress: address.mac_address || address.observed_mac_address || '',
  };
}

export function getIPAddressDeviceAssignmentDisplay(address: Pick<IPAddress,
  'device_id' | 'bound_device_hostname' | 'asset_hostname' | 'asset_match' | 'asset_tag' | 'observed_switch_name' | 'switch_name' | 'source' | 'is_discovered'
>, zh: boolean): string {
  const isObs = address.is_discovered || address.source === 'discovered' || address.source === 'interface_cli';
  const inferred = !address.device_id && !isObs && address.asset_match;
  const assetName = inferred === 'ambiguous' ? (zh ? '资产待确认' : 'Ambiguous asset')
    : inferred ? address.asset_hostname || address.asset_tag || (zh ? '已匹配资产' : 'Matched asset') : '';
  const assigned = isObs ? (zh ? '未登记' : 'Unregistered') : address.device_id ? (address.bound_device_hostname || address.asset_hostname || address.device_id) : assetName || (zh ? '未绑定' : 'Unassigned');
  const sw = address.observed_switch_name || address.switch_name || '';
  if (address.source === 'interface_cli') {
    return `${zh ? '采集设备' : 'Collected device'}: ${address.bound_device_hostname || sw || address.device_id || '-'} · ${zh ? 'IPAM 未登记' : 'Not registered in IPAM'}`;
  }
  return sw ? `${zh ? '登记' : 'Assigned'}: ${assigned} · ${zh ? '接入' : 'Access'}: ${sw}` : (address.device_id ? assigned : assetName || '-');
}

export function observedPrefixScopeLabel(status: IPAddress['prefix_match_status'], zh: boolean): string {
  const map: Record<string, [string, string]> = {
    vrf_unavailable: ['VRF 待确认', 'VRF needs confirmation'],
    scope_pending: ['地址空间待确认', 'Address space needs confirmation'],
    unmatched: ['未匹配网段', 'No matching prefix'],
    matched: ['已匹配地址空间内网段', 'Matching prefix in address space'],
    global_default: ['全局/默认', 'Global/default'],
  };
  return (map[status || ''] || map.scope_pending)[zh ? 0 : 1];
}

export function formatPendingDiscoveryWarning(count: number, zh: boolean): string {
  const n = Number.isFinite(count) ? Math.max(0, Math.trunc(count)) : 0;
  if (!n) return '';
  return zh
    ? `当前页面中另有 ${n} 个 VRF 待确认的观测 IP 已临时保留；刷新当前采集数据或确认归属后会重新计算。`
    : `${n} IP observations currently shown are temporarily reserved while their VRF is unconfirmed. Availability is recalculated after the current data refreshes or scope is confirmed.`;
}

const ROLE_OPTIONS = [
  { value: 'gateway', zh: '网关', en: 'Gateway' }, { value: 'server', zh: '服务器', en: 'Server' },
  { value: 'device', zh: '网络设备', en: 'Network Device' }, { value: 'vip', zh: 'VIP', en: 'VIP' },
  { value: 'physical', zh: '物理接口', en: 'Physical Interface' }, { value: 'interface', zh: '设备接口', en: 'Device Interface' },
  { value: 'loopback', zh: '环回接口', en: 'Loopback Interface' }, { value: 'vlan', zh: 'VLAN接口', en: 'VLAN Interface' },
  { value: 'tunnel', zh: '隧道接口', en: 'Tunnel Interface' }, { value: 'transit', zh: '互联接口', en: 'Transit Link' },
  { value: 'host', zh: '普通主机', en: 'Host' },
];
const STATUS_OPTIONS = [
  { value: 'active', zh: '使用中', en: 'Active' }, { value: 'reserved', zh: '已保留', en: 'Reserved' },
  { value: 'released', zh: '已释放', en: 'Released' }, { value: 'deprecated', zh: '已弃用', en: 'Deprecated' },
  { value: 'available', zh: '空闲', en: 'Available' },
];
const IP_PURPOSE_OPTIONS = [
  { value: 'management', zh: '管理地址', en: 'Management' }, { value: 'business', zh: '业务地址', en: 'Business' },
  { value: 'infrastructure', zh: '基础设施', en: 'Infrastructure' }, { value: 'transit', zh: '设备互联', en: 'Transit' },
  { value: 'loopback', zh: 'Loopback', en: 'Loopback' }, { value: 'vip', zh: 'VIP / 服务地址', en: 'VIP / Service' },
  { value: 'dhcp', zh: 'DHCP 动态地址', en: 'DHCP' }, { value: 'temporary', zh: '临时 / 测试', en: 'Temporary / Test' },
  { value: 'other', zh: '其他', en: 'Other' },
];
const PREFIX_PURPOSE_MAP: Record<string, string> = {
  management: 'management', server: 'business', user: 'business', user_access: 'business', dmz: 'business',
  wireless: 'business', voice: 'business', storage: 'business', container: 'business', vpn: 'business',
  network_service: 'infrastructure', transit: 'transit', p2p: 'transit', wan: 'transit', loopback: 'loopback', vip: 'vip',
};
const ROLE_TONE: Record<string, string> = {
  gateway: 'bg-amber-50 text-amber-600 border border-amber-500/10',
  server: 'bg-blue-50 text-blue-600 border border-blue-500/10',
  device: 'bg-purple-50 text-purple-600 border border-purple-500/10',
  vip: 'bg-pink-50 text-pink-600 border border-pink-500/10',
  loopback: 'bg-cyan-50 text-cyan-600 border border-cyan-500/10',
};
const inferIpPurpose = (nt?: string) => PREFIX_PURPOSE_MAP[String(nt || '').trim().toLowerCase()] || 'other';
const defaultRoleForPurpose = (p: string) => ({ management: 'device', business: 'server', infrastructure: 'gateway', transit: 'transit', loopback: 'loopback', vip: 'vip' }[p] || 'host');
const purposeLabel = (v: string | undefined, zh: boolean) => { const o = IP_PURPOSE_OPTIONS.find(i => i.value === v); return o ? (zh ? o.zh : o.en) : (v || (zh ? '未分类' : 'Unclassified')); };
const roleLabel = (v: string, zh: boolean) => { const o = ROLE_OPTIONS.find(x => x.value === v); return o ? (zh ? o.zh : o.en) : (v || '').toUpperCase(); };
const statusLabel = (v: string, zh: boolean) => { const o = STATUS_OPTIONS.find(x => x.value === v); return o ? (zh ? o.zh : o.en) : (v || '').toUpperCase(); };
const prefixMaskLength = (p: string) => { const n = Number.parseInt(p.split('/')[1] || '', 10); return Number.isFinite(n) ? n : -1; };
const isHostRoutePrefix = (p: string) => { const m = prefixMaskLength(p); return p.includes(':') ? m === 128 : m === 32; };
const assetInfoLabel = (a: IPAddress, zh: boolean) => [a.asset_tag ? `${zh ? '编号' : 'Tag'}: ${a.asset_tag}` : '', a.asset_serial_number ? `${zh ? '序列号' : 'Serial'}: ${a.asset_serial_number}` : ''].filter(Boolean).join(' · ') || '-';
const deviceDisplayLabel = (d: DeviceCandidate) => { const h = d.hostname || d.asset_hostname || d.ip_address || d.id; const a = d.asset_tag || d.asset_hostname || ''; return a && a !== h ? `${a} · ${h}` : h; };
const deviceCandidateFromAddress = (a: IPAddress): DeviceCandidate | null => (a.device_id ? {
  id: a.device_id, hostname: a.bound_device_hostname || a.asset_hostname, ip_address: a.asset_management_ip || a.asset_business_ip,
  asset_id: a.linked_asset_id, asset_tag: a.asset_tag, asset_serial_number: a.asset_serial_number, asset_hostname: a.asset_hostname,
  asset_vendor: a.asset_vendor, asset_model: a.asset_model, asset_management_ip: a.asset_management_ip, asset_business_ip: a.asset_business_ip,
} : null);

function supportsMatrix(prefix: Prefix) {
  const mask = prefixMaskLength(prefix.prefix);
  return prefix.status !== 'container' && !prefix.prefix.includes(':') && mask >= 24 && mask <= 30;
}

const PrefixSearchSelect: React.FC<{ prefixes: Prefix[]; value: string; onChange: (id: string) => void; zh: boolean }> = ({ prefixes, value, onChange, zh }) => {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const wrapRef = useRef<HTMLDivElement>(null);
  const selected = useMemo(() => prefixes.find(p => p.id === value), [prefixes, value]);
  const depthById = useMemo(() => {
    const byId = new Map(prefixes.map(p => [p.id, p]));
    const depths = new Map<string, number>();
    for (const p of prefixes) {
      let d = 0;
      let pid = p.parent_prefix_id;
      const seen = new Set<string>();
      while (pid && byId.has(pid) && !seen.has(pid) && d < 6) {
        seen.add(pid);
        d += 1;
        pid = byId.get(pid)?.parent_prefix_id;
      }
      depths.set(p.id, d);
    }
    return depths;
  }, [prefixes]);
  useEffect(() => {
    const onDown = (e: MouseEvent) => { if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) { setOpen(false); setQuery(''); } };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, []);
  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return prefixes.filter(p => !q || p.prefix.toLowerCase().includes(q) || (p.name || '').toLowerCase().includes(q));
  }, [prefixes, query]);
  const { cap, host, capRendered, hostRendered, truncatedCount } = useMemo(() => {
    const capItems = visible.filter(p => !isHostRoutePrefix(p.prefix));
    const hostItems = visible.filter(p => isHostRoutePrefix(p.prefix));
    const nextCap = capItems.slice(0, MAX_PREFIX_OPTIONS);
    const nextHost = hostItems.slice(0, Math.max(0, MAX_PREFIX_OPTIONS - nextCap.length));
    return {
      cap: capItems,
      host: hostItems,
      capRendered: nextCap,
      hostRendered: nextHost,
      truncatedCount: visible.length - (nextCap.length + nextHost.length),
    };
  }, [visible]);
  const renderGroup = (title: string, totalCount: number, items: Prefix[]) => (
    <>
      <div className="sticky top-0 bg-slate-50 px-3 py-1.5 text-[10px] font-bold uppercase tracking-wider text-slate-400">{title} · {totalCount}</div>
      {items.map(p => {
        const d = depthById.get(p.id) ?? 0;
        return (
          <button type="button" key={p.id} onClick={() => { onChange(p.id); setOpen(false); setQuery(''); }} className={`flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-cyan-50 ${p.id === value ? 'bg-cyan-50 font-bold text-cyan-700' : 'text-gray-700'}`}>
            <span className="shrink-0" style={{ width: `${d * 12}px` }} />{d > 0 && <span className="text-gray-300">└</span>}
            <span className="font-mono font-semibold">{p.prefix}</span>
            {p.name && <span className="truncate text-gray-400">({p.name})</span>}
          </button>
        );
      })}
    </>
  );
  return (
    <div ref={wrapRef} className="relative min-w-[200px]">
      <div className="relative">
        <Search size={13} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
        <input type="search" value={open ? query : selected ? `${selected.prefix}${selected.name ? ` (${selected.name})` : ''}` : ''} onChange={e => { setQuery(e.target.value); setOpen(true); }} onFocus={() => { setOpen(true); setQuery(''); }} placeholder={zh ? '搜索 CIDR 或名称...' : 'Search CIDR or name...'} className="h-8 w-full rounded-lg border border-slate-200/80 bg-white pl-8 pr-2.5 text-xs font-medium text-slate-700 outline-none focus:border-cyan-500" />
      </div>
      {open && (
        <div className="absolute left-0 z-50 mt-1 max-h-80 w-full min-w-[320px] overflow-auto rounded-xl border border-slate-200 bg-white py-1 shadow-xl">
          {value && (
            <button type="button" onClick={() => { onChange(''); setOpen(false); setQuery(''); }} className="flex w-full items-center gap-2 border-b border-slate-100 px-3 py-1.5 text-left text-xs font-semibold text-slate-500 hover:bg-slate-50">
              {zh ? '全部网段' : 'All prefixes'}
            </button>
          )}
          {capRendered.length > 0 && renderGroup(zh ? '容量与业务网段' : 'Capacity & business prefixes', cap.length, capRendered)}
          {hostRendered.length > 0 && renderGroup(zh ? '主机路由（不计容量）' : 'Host routes (excluded from capacity)', host.length, hostRendered)}
          {truncatedCount > 0 && (
            <div className="border-t border-slate-100 px-3 py-2 text-center text-[10px] text-slate-400">
              {zh ? `仅显示前 ${MAX_PREFIX_OPTIONS} 项，另有 ${truncatedCount} 项，请输入关键字缩小范围` : `Showing first ${MAX_PREFIX_OPTIONS} of ${visible.length}; type to narrow`}
            </div>
          )}
          {visible.length === 0 && <div className="px-4 py-5 text-center text-xs text-gray-400">{zh ? '没有匹配的 Prefix' : 'No matching prefix'}</div>}
        </div>
      )}
    </div>
  );
};

const DeviceSearchSelect: React.FC<{ value: string; onChange: (id: string) => void; zh: boolean; authHeaders: () => Record<string, string>; initialDevice: DeviceCandidate | null }> = ({ value, onChange, zh, authHeaders, initialDevice }) => {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [devices, setDevices] = useState<DeviceCandidate[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [retryCount, setRetryCount] = useState(0);
  const [selectedDevice, setSelectedDevice] = useState<DeviceCandidate | null>(initialDevice);
  const wrapRef = useRef<HTMLDivElement>(null);
  const reqRef = useRef<AbortController | null>(null);
  const selected = value ? devices.find(d => d.id === value) || (selectedDevice?.id === value ? selectedDevice : null) || (initialDevice?.id === value ? initialDevice : null) || { id: value } : null;
  const display = selected ? `${deviceDisplayLabel(selected)}${selected.ip_address && selected.hostname ? ` (${selected.ip_address})` : ''}` : '';
  useEffect(() => {
    const onDoc = (e: MouseEvent) => { if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) { setOpen(false); setQuery(''); } };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, []);
  useEffect(() => {
    if (!value || selectedDevice?.id === value) return;
    const hit = devices.find(d => d.id === value);
    if (hit) setSelectedDevice(hit);
  }, [devices, selectedDevice?.id, value]);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    reqRef.current?.abort(); reqRef.current = controller;
    setLoading(true); setLoadError(''); setDevices([]);
    const timer = window.setTimeout(async () => {
      const p = new URLSearchParams({ mode: 'light', page: '1', page_size: '50' });
      if (query.trim()) p.set('search', query.trim());
      try {
        const res = await fetch(`/api/devices?${p}`, { headers: authHeaders(), signal: controller.signal });
        if (controller.signal.aborted || reqRef.current !== controller) return;
        if (!res.ok) {
          setLoadError(res.status === 401 ? (zh ? '登录已过期，请重新登录后重试。' : 'Your session has expired. Sign in and retry.') : res.status === 403 ? (zh ? '当前账号没有查看设备的权限。' : 'You do not have permission to view devices.') : (zh ? '加载设备列表失败，请重试。' : 'Failed to load devices. Please retry.'));
          return;
        }
        const data = await res.json();
        if (controller.signal.aborted || reqRef.current !== controller) return;
        setDevices(Array.isArray(data) ? data : (Array.isArray(data?.items) ? data.items : []));
      } catch {
        if (!controller.signal.aborted && reqRef.current === controller) setLoadError(zh ? '加载设备列表失败，请检查网络后重试。' : 'Failed to load devices. Check the connection and retry.');
      } finally {
        if (!controller.signal.aborted && reqRef.current === controller) { reqRef.current = null; setLoading(false); }
      }
    }, 250);
    return () => { window.clearTimeout(timer); controller.abort(); if (reqRef.current === controller) reqRef.current = null; };
  }, [open, query, retryCount, authHeaders, zh]);
  return (
    <div className="relative" ref={wrapRef}>
      <input type="search" value={open ? query : display} onChange={e => { setQuery(e.target.value); if (!open) setOpen(true); }} onFocus={() => { setOpen(true); setQuery(''); }} placeholder={zh ? '搜索资产编号 / 序列号 / 主机名 / IP...' : 'Search asset tag / serial / hostname / IP...'} className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium outline-none focus:border-cyan-400 focus:bg-white" />
      {open && (
        <div className="absolute z-50 mt-1 max-h-56 w-full overflow-auto rounded-xl border border-gray-200 bg-white py-1 shadow-xl">
          <div onClick={() => { setSelectedDevice(null); onChange(''); setOpen(false); setQuery(''); }} className="cursor-pointer px-4 py-2 text-xs text-gray-400 hover:bg-gray-50">{zh ? '— 不绑定设备 —' : '— None —'}</div>
          {devices.map(d => (
            <div key={d.id} onClick={() => { setSelectedDevice(d); onChange(d.id); setOpen(false); setQuery(''); }} className={`cursor-pointer px-4 py-2 text-xs hover:bg-cyan-50 ${d.id === value ? 'bg-cyan-50/60 font-bold text-cyan-700' : 'text-gray-700'}`}>
              <div className="truncate font-semibold">{deviceDisplayLabel(d)}</div>
              <div className="mt-0.5 truncate text-[10px] text-gray-400">{d.ip_address || (zh ? '未填写管理IP' : 'No management IP')}{d.asset_serial_number ? ` · SN ${d.asset_serial_number}` : ''}</div>
            </div>
          ))}
          {loading && <div className="px-4 py-3 text-center text-xs text-gray-400">{zh ? '正在加载设备...' : 'Loading devices...'}</div>}
          {!loading && loadError && (
            <div role="alert" className="px-4 py-3 text-center">
              <div className="text-xs text-rose-600">{loadError}</div>
              <button type="button" onClick={() => setRetryCount(c => c + 1)} className="mt-2 text-xs font-bold text-cyan-700">{zh ? '重试' : 'Retry'}</button>
            </div>
          )}
          {!loading && !loadError && !devices.length && <div className="px-4 py-3 text-center text-xs text-gray-400">{query.trim() ? (zh ? '没有匹配的设备' : 'No matching devices') : (zh ? '暂无可关联设备' : 'No devices available')}</div>}
        </div>
      )}
    </div>
  );
};

const IPAddressTab: React.FC<IPAddressTabProps> = ({ language, currentUserRole }) => {
  const isMobile = useIsMobile();
  const location = useLocation();
  const navigate = useNavigate();
  const zh = language === 'zh';
  const normalizedRole = (currentUserRole || '').trim().toLowerCase();
  const canWrite = !currentUserRole || normalizedRole === 'administrator' || normalizedRole === 'admin' || normalizedRole === 'operator';
  const addressTableRef = useRef<HTMLTableElement>(null);
  const params = new URLSearchParams(location.search);
  const prefixIdParam = params.get('prefix_id') || '';
  const viewParam = params.get('view');
  const includeObservations = viewParam === 'sources' || viewParam === 'all' || (Boolean(prefixIdParam) && !viewParam);
  const setIncludeObservations = (include: boolean) => {
    const next = new URLSearchParams(location.search);
    if (include) next.set('view', 'all');
    else next.set('view', 'registered');
    navigate({ search: next.toString() }, { replace: true });
  };
  const [showGuide, setShowGuide] = useState(false);
  const [showMoreFilters, setShowMoreFilters] = useState(false);
  const [searchInput, setSearchInput] = useState('');
  const [addresses, setAddresses] = useState<IPAddress[]>([]);
  const [prefixes, setPrefixes] = useState<Prefix[]>([]);
  const [sites, setSites] = useState<SiteSummary[]>([]);
  const [vrfs, setVrfs] = useState<string[]>([]);
  const [selectedVrf, setSelectedVrf] = useState('all');
  const [inventorySummary, setInventorySummary] = useState<IPAddressInventorySummary>({ total: 0, active_count: 0, reserved_count: 0, deprecated_count: 0, vlan_count: 0, gateways: 0, virtual_gateways: 0, prefixes: 0, manual: 0, interface_observed: 0, discovered: 0 });
  const [loading, setLoading] = useState(true);
  const [matrixFree, setMatrixFree] = useState<{ prefixId: string; ips: Set<string> } | null>(null);
  const [prefixError, setPrefixError] = useState(false);
  const [inventoryError, setInventoryError] = useState('');
  const [editLookup, setEditLookup] = useState({ loading: false, id: '', error: '' });
  const [filters, setFilters] = useState({ search: '', status: 'all', type: 'all', purpose: 'all', isMatrix: false, page: 1, pageSize: 20 });
  const [totalItems, setTotalItems] = useState(0);
  const selectedPrefixId = prefixIdParam;
  const [selectedSiteId, setSelectedSiteId] = useState('all');
  const activePrefix = prefixes.find(p => p.id === selectedPrefixId) ?? null;
  const [showAddEdit, setShowAddEdit] = useState(false);
  const [showImportModal, setShowImportModal] = useState(false);
  const [editingIP, setEditingIP] = useState<IPAddress | null>(null);
  const [isQuickAllocation, setIsQuickAllocation] = useState(false);
  const [showAdvancedFields, setShowAdvancedFields] = useState(false);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState<string | null>(null);
  const [deleteMode, setDeleteMode] = useState<'release' | 'delete'>('release');
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [detailAddress, setDetailAddress] = useState<IPAddress | null>(null);
  const [form, setForm] = useState({ subnet_id: '', pool_id: '', address: '', hostname: '', device_id: '', interface_id: '', interface_name: '', mac_address: '', device_type: 'server', purpose: 'business', status: 'active', description: '', info_point: '', department: '', owner: '', expires_at: '' });
  const [departmentSuggestions, setDepartmentSuggestions] = useState<string[]>([]);
  const [errorMsg, setErrorMsg] = useState('');
  const [suggestionWarning, setSuggestionWarning] = useState('');
  const [poolState, setPoolState] = useState({ options: [] as IPAddressPoolOption[], loading: false, error: '', retry: 0 });
  const inventoryRequest = useRef<AbortController | null>(null);
  const registeredEditRequest = useRef<AbortController | null>(null);
  const poolRequest = useRef<AbortController | null>(null);
  const suggestRequest = useRef<AbortController | null>(null);
  const pendingCreateRequest = useRef<{ fingerprint: string; key: string } | null>(null);
  const authHeaders = useCallback(() => httpAuthHeaders(false) as Record<string, string>, []);
  const getCreateIdempotencyKey = (payload: unknown) => {
    const fp = JSON.stringify(payload);
    if (!pendingCreateRequest.current || pendingCreateRequest.current.fingerprint !== fp) {
      pendingCreateRequest.current = { fingerprint: fp, key: globalThis.crypto?.randomUUID?.() || `ipam-${Date.now()}-${Math.random().toString(36).slice(2)}` };
    }
    return pendingCreateRequest.current.key;
  };
  useEffect(() => {
    const c = new AbortController();
    setPrefixError(false);
    cachedIpamFetchJson<Prefix[]>('/api/ipam/subnets?include_metrics=false', { headers: authHeaders(), signal: c.signal })
      .then((res) => {
        if (c.signal.aborted) return;
        if (!res.ok || !Array.isArray(res.data)) { setPrefixError(true); return; }
        setPrefixes(res.data);
      }).catch(() => { if (!c.signal.aborted) setPrefixError(true); });
    return () => c.abort();
  }, [authHeaders]);
  const loadData = useCallback(async () => {
    inventoryRequest.current?.abort();
    const controller = new AbortController();
    inventoryRequest.current = controller;
    setMatrixFree(null);
    if (filters.isMatrix && !selectedPrefixId) return;
    setLoading(true);
    setInventoryError('');
    let ok = false;
    try {
      const q = buildIPAddressInventoryQuery({
        includeObservations, siteId: selectedSiteId, prefixId: selectedPrefixId, vrfFilter: selectedVrf,
        search: filters.search, statusFilter: filters.status, typeFilter: filters.type, purposeFilter: filters.purpose, isMatrixView: filters.isMatrix,
      });
      q.set('page_size', String(filters.isMatrix ? 100 : filters.pageSize));
      const loaded: IPAddress[] = [];
      let total = 0, first: any = null, failed = false, curPage = filters.isMatrix ? 1 : filters.page;
      while (true) {
        const rq = new URLSearchParams(q);
        rq.set('page', String(curPage));
        const res = await fetch(`/api/ipam/addresses?${rq}`, { headers: authHeaders(), signal: controller.signal });
        if (controller.signal.aborted) return;
        if (!res.ok) {
          failed = true;
          setInventoryError(res.status === 401 ? (zh ? '登录已过期，请重新登录后重试。' : 'Your session has expired. Sign in and retry.') : res.status === 403 ? (zh ? '当前账号没有查看 IP 清单的权限。' : 'You do not have permission to view the IP inventory.') : (zh ? '加载 IP 地址库存失败，请重试。' : 'Failed to load IP inventory. Please retry.'));
          break;
        }
        const data = await res.json();
        if (Array.isArray(data)) { loaded.push(...data); total = data.length; break; }
        if (!first) first = data;
        const pageItems: IPAddress[] = data.items || [];
        loaded.push(...pageItems);
        total = Number(data.total || 0);
        if (!filters.isMatrix || !data.has_more || !pageItems.length || loaded.length >= total) break;
        curPage += 1;
      }
      if (failed || controller.signal.aborted) return;
      if (filters.isMatrix && selectedPrefixId) {
        const response = await fetch(`/api/ipam/subnets/${encodeURIComponent(selectedPrefixId)}/matrix-availability`, { headers: authHeaders(), signal: controller.signal });
        const policy = response.ok ? await response.json() : null;
        if (controller.signal.aborted) return;
        if (policy?.subnet_id !== selectedPrefixId || !Array.isArray(policy.available)) {
          setInventoryError(zh ? '无法核实可分配地址，请检查网段和地址空间。' : 'Cannot verify availability. Check the prefix and address space.');
          return;
        }
        setMatrixFree({ prefixId: selectedPrefixId, ips: new Set<string>(policy.available) });
      }
      ok = true;
      setAddresses(loaded);
      setTotalItems(total);
      if (first) {
        setSites(first.sites || []);
        setVrfs(Array.isArray(first.vrfs) ? first.vrfs : []);
        setInventorySummary({
          total: Number(first.summary?.total ?? total),
          pending_candidates: Number(first.summary?.pending_candidates || 0),
          active_count: Number(first.summary?.active_count || 0),
          reserved_count: Number(first.summary?.reserved_count || 0),
          deprecated_count: Number(first.summary?.deprecated_count || 0),
          vlan_count: Number(first.summary?.vlan_count || 0),
          gateways: Number(first.summary?.gateways || 0),
          virtual_gateways: Number(first.summary?.virtual_gateways || 0),
          prefixes: Number(first.summary?.prefixes || 0),
          manual: Number(first.summary?.manual || 0),
          interface_observed: Number(first.summary?.interface_observed || 0),
          discovered: Number(first.summary?.discovered || 0),
        });
      }
    } catch {
      if (controller.signal.aborted) return;
      setInventoryError(zh ? '加载 IP 地址库存失败，请重试。' : 'Failed to load IP inventory. Please retry.');
    } finally {
      if (inventoryRequest.current === controller && !controller.signal.aborted) {
        inventoryRequest.current = null;
        if (!ok) {
          setAddresses([]);
          setTotalItems(0);
        }
        setLoading(false);
      }
    }
  }, [selectedPrefixId, selectedSiteId, selectedVrf, filters, includeObservations, authHeaders, zh]);
  useEffect(() => {
    if (searchInput === filters.search) return;
    const ms = searchInput.trim() === '' ? 0 : 200;
    const timer = window.setTimeout(() => {
      setFilters(f => (f.search === searchInput ? f : { ...f, search: searchInput, page: 1 }));
    }, ms);
    return () => window.clearTimeout(timer);
  }, [searchInput, filters.search]);
  useEffect(() => { void loadData(); }, [loadData]);
  useEffect(() => () => {
    inventoryRequest.current?.abort(); inventoryRequest.current = null;
    registeredEditRequest.current?.abort(); registeredEditRequest.current = null;
    poolRequest.current?.abort(); poolRequest.current = null;
    suggestRequest.current?.abort(); suggestRequest.current = null;
  }, []);
  useEffect(() => {
    if (!showAddEdit) {
      suggestRequest.current?.abort();
      suggestRequest.current = null;
    }
  }, [showAddEdit]);
  useEffect(() => {
    suggestRequest.current?.abort();
    suggestRequest.current = null;
  }, [form.subnet_id, form.pool_id]);
  useEffect(() => {
    if (loading || inventoryError || filters.isMatrix) return;
    const totalPages = Math.max(1, Math.ceil(totalItems / filters.pageSize));
    if (filters.page > totalPages) {
      setFilters(f => (f.page > totalPages ? { ...f, page: totalPages } : f));
    }
  }, [loading, inventoryError, filters.isMatrix, filters.page, filters.pageSize, totalItems]);
  // Eligible pools loader
  useEffect(() => {
    poolRequest.current?.abort(); poolRequest.current = null;
    setPoolState(s => ({ ...s, options: [], error: '', loading: false }));
    if (!showAddEdit || editingIP || isQuickAllocation || !form.subnet_id) return undefined;
    const controller = new AbortController();
    poolRequest.current = controller;
    setPoolState(s => ({ ...s, loading: true }));
    const failPool = (msg: string) => { setPoolState(s => ({ ...s, options: [], error: msg })); setForm(c => ({ ...c, pool_id: '' })); };
    void (async () => {
      try {
        const { status, rows } = await fetchPoolOptions(new URLSearchParams({ prefix_id: form.subnet_id }), authHeaders(), controller.signal);
        if (controller.signal.aborted || poolRequest.current !== controller) return;
        if (status >= 400) { failPool(status === 401 ? (zh ? '登录已过期，无法加载地址池，请重新登录后重试。' : 'Your session expired. Sign in to load allocation pools.') : status === 403 ? (zh ? '当前账号没有查看此网段地址池的权限，已停止池选择。' : 'You do not have permission to view pools for this prefix. Pool selection is unavailable.') : (zh ? '加载地址池失败，已停止池选择。请重试。' : 'Failed to load pools. Pool selection is unavailable; retry to continue.')); return; }
        if (!rows) { failPool(zh ? '地址池响应无效，已停止池选择。' : 'The pool response was invalid. Pool selection is unavailable.'); return; }
        const eligible = filterAllocatableAddressPools(rows);
        setPoolState(s => ({ ...s, options: eligible, error: '' }));
        setForm(c => (c.pool_id && eligible.some(p => p.id === c.pool_id) ? c : { ...c, pool_id: '' }));
      } catch {
        if (!controller.signal.aborted && poolRequest.current === controller) failPool(zh ? '加载地址池失败，已停止池选择。请检查网络后重试。' : 'Failed to load pools. Pool selection is unavailable; check the connection and retry.');
      } finally {
        if (poolRequest.current === controller) { poolRequest.current = null; setPoolState(s => ({ ...s, loading: false })); }
      }
    })();
    return () => { controller.abort(); if (poolRequest.current === controller) poolRequest.current = null; };
  }, [authHeaders, editingIP, form.subnet_id, isQuickAllocation, poolState.retry, showAddEdit, zh]);
  const siteScopedPrefixes = useMemo(() => (selectedSiteId === 'all' ? prefixes : prefixes.filter(p => p.site_id === selectedSiteId)), [prefixes, selectedSiteId]);
  const resetAllocationDraft = (subnetId: string) => {
    if (!editingIP) {
      setForm(c => ({ ...c, subnet_id: subnetId, pool_id: '', address: '' }));
      setPoolState(s => ({ ...s, options: [], error: '' }));
      setSuggestionWarning(''); setErrorMsg('');
    }
  };
  useEffect(() => {
    // Navigation, including browser history, invalidates the previous pool and IP.
    resetAllocationDraft(selectedPrefixId);
    setFilters(f => (f.page === 1 ? f : { ...f, page: 1 }));
    setDetailAddress(null);
    if (editingIP || isQuickAllocation) setShowAddEdit(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedPrefixId]);
  const showPrefixAddresses = (id: string) => {
    setSearchInput('');
    setSelectedSiteId('all');
    setSelectedVrf('all');
    setFilters(f => ({ ...f, page: 1, search: '', status: 'all', type: 'all', purpose: 'all', isMatrix: false }));
    setDetailAddress(null);
    navigate(`/ipam/ips?prefix_id=${encodeURIComponent(id)}&view=all`);
  };
  const handlePrefixChange = (id: string, matrix = filters.isMatrix) => {
    const next = siteScopedPrefixes.find(p => p.id === id) || null;
    const keepMatrix = Boolean(matrix && next && supportsMatrix(next));
    setFilters(f => ({ ...f, page: 1, isMatrix: keepMatrix, status: !keepMatrix && f.status === 'available' ? 'all' : f.status }));
    const view = viewParam === 'registered' ? '&view=registered' : '&view=all';
    navigate(id ? `/ipam/ips?prefix_id=${encodeURIComponent(id)}${view}` : '/ipam/ips');
  };
  const handleSiteChange = (id: string) => {
    setSelectedSiteId(id); setFilters(f => ({ ...f, page: 1, isMatrix: false, status: f.status === 'available' ? 'all' : f.status }));
    navigate('/ipam/ips');
  };
  const canUseMatrix = Boolean(activePrefix && supportsMatrix(activePrefix));
  useEffect(() => {
    if (!selectedPrefixId || (activePrefix && !canUseMatrix)) {
      setFilters(f => f.isMatrix ? { ...f, isMatrix: false, status: f.status === 'available' ? 'all' : f.status } : f);
    }
  }, [activePrefix, canUseMatrix, selectedPrefixId]);
  const matrixCandidate = activePrefix ? (canUseMatrix ? activePrefix : null) : siteScopedPrefixes.find(supportsMatrix);
  const matrixData = useMemo(() => {
    if (!filters.isMatrix || !canUseMatrix || !activePrefix || matrixFree?.prefixId !== activePrefix.id || inventoryError || loading) return [];
    const [ipPart, maskPart] = activePrefix.prefix.split('/');
    const mask = Number.parseInt(maskPart, 10), parts = ipPart.split('.').map(Number);
    if (parts.length !== 4 || parts.some(Number.isNaN)) return [];
    const numHosts = Math.pow(2, 32 - mask);
    const rawBase = parts[0] * 16777216 + parts[1] * 65536 + parts[2] * 256 + parts[3];
    const base = rawBase - (rawBase % numHosts);
    const gw = activePrefix.gateway || '';
    const hasFilter = filters.status !== 'all' || filters.type !== 'all' || filters.purpose !== 'all' || Boolean(filters.search.trim());
    const map = new Map(addresses.map(a => [a.address, a]));

    const list: Array<{ ip: string; data: IPAddress | null; status: string; systemReason?: string; isGateway: boolean }> = [];
    for (let i = 0; i < numHosts; i++) {
      const v = base + i;
      const ip = `${Math.floor(v / 16777216) % 256}.${Math.floor(v / 65536) % 256}.${Math.floor(v / 256) % 256}.${v % 256}`;
      const reg = map.get(ip);
      const reusable = reg && ['available', 'released'].includes(reg.status);
      const occ = reusable ? null : (reg || null);
      const boundary = i === 0 || i === numHosts - 1;
      const sys = boundary || (!occ && gw !== ip && !matrixFree.ips.has(ip));
      const isGateway = Boolean(gw && gw === ip && !sys);
      const systemReason = sys && !boundary ? (zh ? '不可分配' : 'Unavailable') : sys ? (i === 0 ? (zh ? '网络地址' : 'Network address') : (zh ? '广播地址' : 'Broadcast address')) : '';
      if (filters.status === 'available' && (occ || isGateway || (!occ && sys) || (filters.search.trim() && !ip.includes(filters.search.trim())))) continue;
      const matched = filters.status === 'available' ? null : occ;
      if (hasFilter && filters.status !== 'available' && !matched) continue;
      list.push({ ip, data: matched, status: matched ? matched.status : isGateway ? 'active' : (!occ && sys) ? 'system' : 'available', systemReason, isGateway });
    }
    return list;
  }, [filters, canUseMatrix, activePrefix, addresses, zh, matrixFree, inventoryError, loading]);
  const exportData = useCallback(async () => {
    const q = buildIPAddressInventoryQuery({ includeObservations, siteId: selectedSiteId, prefixId: selectedPrefixId, vrfFilter: selectedVrf, search: filters.search, statusFilter: filters.status, typeFilter: filters.type, purposeFilter: filters.purpose, isMatrixView: filters.isMatrix });
    const all = await fetchAllIpamExportItems<IPAddress>('/api/ipam/addresses', q);
    return buildVisibleIpamExportData(addressTableRef.current, [
      { header: zh ? 'IP 地址' : 'IP Address', value: n => n.address },
      {
        header: zh ? '归属网段' : 'Prefix / Site',
        value: n => {
          const prefixText = n.source === 'interface_cli' && n.observed_prefix
            ? `${n.subnet_prefix || (zh ? '未关联网段' : 'No linked prefix')} · ${zh ? '接口观察' : 'Observed'} ${n.observed_prefix} · ${observedPrefixScopeLabel(n.prefix_match_status, zh)}`
            : (n.subnet_prefix || (zh ? '未关联网段' : 'No linked prefix'));
          return [prefixText, n.vrf_name ? `VRF ${n.vrf_name}` : '', n.site_name || ''].filter(Boolean).join(' · ');
        },
      },
      {
        header: zh ? 'VLAN / 用途' : 'VLAN / Purpose',
        value: n => {
          const vnum = String(n.vlan_number || n.vlan || n.observed_vlan || '').trim();
          return [vnum ? `VLAN ${vnum}` : '', purposeLabel(n.purpose || inferIpPurpose(n.network_type), zh)].filter(Boolean).join(' · ');
        },
      },
      {
        header: zh ? '资产 / 接口' : 'Asset / Interface',
        value: n => {
          const dev = getIPAddressDeviceAssignmentDisplay(n, zh);
          const ro = getIPAddressReadOnlyDisplayFields(n);
          const mac = formatMacAddress(ro.macAddress || n.interface_mac || '');
          return [dev !== '-' ? dev : '', ro.hostname, n.asset_tag, n.asset_serial_number, ro.switchPort, mac].filter(Boolean).join(' · ') || '-';
        },
      },
      {
        header: zh ? '台账 / 观测' : 'Ledger / Observation',
        value: n => n.prefix_candidate ? (zh ? '归属待确认' : 'Unconfirmed scope') : (getIPAddressObservationStatus(n, zh)?.label || statusLabel(n.status, zh)),
      },
      { header: zh ? '类型' : 'Type', value: n => roleLabel(n.device_type, zh) },
      { header: zh ? '座位号 / 部门 / 使用人' : 'Seat / Dept / Owner', value: n => [n.info_point, n.department, n.owner].map(v => String(v || '').trim()).filter(Boolean).join(' · ') || '-' },
      { header: zh ? '备注' : 'Notes', value: n => n.description || '-' },
      { header: zh ? '更新时间' : 'Updated', value: n => { const ts = getIPAddressTimestampPresentation(n, zh); return ts.value ? `${ts.label}: ${ts.value}` : ts.label; } },
    ], all);
  }, [filters, includeObservations, selectedPrefixId, selectedSiteId, selectedVrf, zh]);
  const openForm = async (ipItem: IPAddress | null = null, quickAllocation = false) => {
    if (!canWrite) return;
    pendingCreateRequest.current = null;
    registeredEditRequest.current?.abort(); registeredEditRequest.current = null;
    suggestRequest.current?.abort(); suggestRequest.current = null;
    setEditLookup({ loading: false, id: '', error: '' });
    setErrorMsg(''); setSuggestionWarning('');
    setIsQuickAllocation(quickAllocation && !ipItem?.id);
    setShowAdvancedFields(Boolean(ipItem?.id));
    setShowAddEdit(false); setEditingIP(null);
    if (ipItem?.id) {
      const controller = new AbortController();
      registeredEditRequest.current = controller;
      setEditLookup({ loading: true, id: ipItem.id, error: '' });
      try {
        const rec = await fetchRegisteredAddressForEdit(ipItem, { headers: authHeaders(), signal: controller.signal });
        if (registeredEditRequest.current !== controller) return;
        const p = inferIpPurpose(rec.network_type || activePrefix?.network_type);
        setEditingIP(rec); setIsQuickAllocation(false); setShowAdvancedFields(true);
        setForm({ subnet_id: rec.subnet_id || selectedPrefixId, pool_id: '', address: rec.address, hostname: rec.hostname || '', device_id: rec.device_id || '', interface_id: rec.interface_id || '', interface_name: rec.interface_name || '', mac_address: rec.mac_address || '', device_type: rec.device_type || defaultRoleForPurpose(p), purpose: rec.purpose || p, status: rec.status || 'active', description: rec.description || '', info_point: rec.info_point || '', department: rec.department || '', owner: rec.owner || '', expires_at: toDateTimeLocalValue(rec.expires_at) });
        setShowAddEdit(true);
      } catch (err) {
        if (controller.signal.aborted || registeredEditRequest.current !== controller) return;
        const reason = err instanceof RegisteredAddressLookupError ? err.reason : '';
        const status = err instanceof RegisteredAddressLookupError ? err.status : undefined;
        setEditLookup(s => ({ ...s, error: status === 401 ? (zh ? '登录已过期，无法读取登记记录，请重新登录后重试。' : 'Your session expired. Sign in and retry loading the registered record.') : status === 403 ? (zh ? '当前账号没有读取此 IP 登记记录的权限。' : 'You do not have permission to read this registered IP record.') : reason === 'missing' ? (zh ? '该 IP 登记记录已不存在或已变更，请刷新清单后重试。' : 'The registered IP record is missing or has changed. Refresh the inventory and retry.') : reason === 'ambiguous' ? (zh ? '无法唯一确认该 IP 登记记录，请刷新清单后重试。' : 'The registered IP record could not be uniquely identified. Refresh the inventory and retry.') : (zh ? '无法加载 IP 登记记录，编辑已停止。请刷新清单后重试。' : 'Failed to load the registered IP record. Editing was stopped; refresh the inventory and retry.') }));
      } finally {
        if (registeredEditRequest.current === controller) { registeredEditRequest.current = null; setEditLookup(s => ({ ...s, loading: false, id: '' })); }
      }
      return;
    }
    const p = inferIpPurpose(ipItem?.network_type || activePrefix?.network_type);
    setForm({ subnet_id: ipItem?.subnet_id || selectedPrefixId, pool_id: '', address: ipItem?.address || '', hostname: ipItem?.hostname || '', device_id: ipItem?.device_id || '', interface_id: ipItem?.interface_id || '', interface_name: ipItem?.interface_name || '', mac_address: ipItem?.mac_address || '', device_type: ipItem?.device_type || defaultRoleForPurpose(p), purpose: ipItem?.purpose || p, status: ipItem?.status && ipItem.status !== 'available' ? ipItem.status : 'active', description: ipItem?.description || '', info_point: ipItem?.info_point || '', department: ipItem?.department || '', owner: ipItem?.owner || '', expires_at: toDateTimeLocalValue(ipItem?.expires_at) });
    setShowAddEdit(true);
  };
  const handleGetSuggestedIP = async () => {
    setErrorMsg(''); setSuggestionWarning('');
    if (!form.subnet_id) { setErrorMsg(zh ? '请先选择一个归属前缀网段' : 'Please select an allocating prefix first'); return; }
    suggestRequest.current?.abort();
    const controller = new AbortController();
    suggestRequest.current = controller;
    try {
      const res = await fetch(buildNextAvailableIpUrl(form.subnet_id, form.pool_id), { headers: authHeaders(), signal: controller.signal });
      if (controller.signal.aborted || suggestRequest.current !== controller) return;
      if (res.ok) {
        const data = await res.json();
        if (controller.signal.aborted || suggestRequest.current !== controller) return;
        setForm(p => ({ ...p, address: data.next_available_ip || '' }));
        setSuggestionWarning(formatPendingDiscoveryWarning(Number(data.pending_discovery_count || 0), zh));
      } else {
        const err = await res.json().catch(() => null);
        if (controller.signal.aborted || suggestRequest.current !== controller) return;
        setErrorMsg(err?.detail || (zh ? '无法获取推荐 IP，网段可能已满。' : 'Failed to fetch suggested IP. Subnet might be full.'));
      }
    } catch {
      if (!controller.signal.aborted && suggestRequest.current === controller) {
        setErrorMsg(zh ? '获取推荐 IP 出错' : 'Error fetching suggested IP');
      }
    } finally {
      if (suggestRequest.current === controller) suggestRequest.current = null;
    }
  };
  const handleSave = async () => {
    if (saving || !canWrite) return;
    setErrorMsg('');
    if (!form.address) { setErrorMsg(zh ? 'IP地址是必填项' : 'IP address is required'); return; }
    if (!form.subnet_id) { setErrorMsg(zh ? '必须选择归属前缀' : 'Prefix is required'); return; }
    setSaving(true);
    try {
      const { pool_id, ...fields } = form;
      const payload = editingIP ? { ...fields, expected_revision: editingIP.revision } : (!isQuickAllocation && pool_id ? { ...fields, pool_id } : fields);
      const res = await fetch(editingIP ? `/api/ipam/addresses/${encodeURIComponent(editingIP.id)}` : `/api/ipam/subnets/${encodeURIComponent(form.subnet_id)}/addresses`, {
        method: editingIP ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders(), ...(!editingIP ? { 'Idempotency-Key': getCreateIdempotencyKey(payload) } : {}) },
        body: JSON.stringify(payload),
      });
      if (res.ok) { if (!editingIP) pendingCreateRequest.current = null; setShowAddEdit(false); void loadData(); }
      else {
        const err = await res.json().catch(() => ({})) as { detail?: unknown };
        const detailText = typeof err.detail === 'string'
          ? err.detail
          : Array.isArray(err.detail)
            ? err.detail.map((item: { msg?: string }) => item?.msg || JSON.stringify(item)).join('；')
            : '';
        setErrorMsg(
          res.status === 401
            ? (zh ? '登录已过期，请重新登录后重试。' : 'Your session has expired. Sign in and retry.')
            : res.status === 403
              ? (zh ? '当前账号没有保存 IP 地址的权限。' : 'You do not have permission to save this IP address.')
              : detailText || (zh ? `操作失败 (HTTP ${res.status})` : `Operation failed (HTTP ${res.status})`),
        );
      }
    } catch { setErrorMsg(zh ? '网络请求出错' : 'Network request error'); }
    finally { setSaving(false); }
  };
  const handleDelete = async (id: string, mode: 'release' | 'delete' = deleteMode) => {
    if (deleting || !canWrite) return;
    const addr = addresses.find(i => i.id === id);
    if (!addr) {
      setDeleteError(zh ? '未在当前列表中找到该 IP 记录，请关闭后刷新重试。' : 'IP record not found in current list. Refresh and retry.');
      return;
    }
    setDeleting(true);
    setDeleteError('');
    try {
      const res = mode === 'delete'
        ? await fetch(`/api/ipam/addresses/${encodeURIComponent(id)}?expected_revision=${encodeURIComponent(String(addr.revision || 1))}`, {
            method: 'DELETE', headers: authHeaders(),
          })
        : await fetch(`/api/ipam/addresses/${encodeURIComponent(id)}/release`, {
            method: 'POST', headers: { 'Content-Type': 'application/json', ...authHeaders() }, body: JSON.stringify({ expected_revision: addr.revision }),
          });
      if (res.ok) {
        setShowDeleteConfirm(null);
        setDeleteError('');
        void loadData();
      } else {
        const err = await res.json().catch(() => ({})) as { detail?: unknown };
        const detailText = typeof err.detail === 'string' ? err.detail : '';
        setDeleteError(
          res.status === 401
            ? (zh ? '登录已过期，请重新登录后重试。' : 'Your session has expired. Sign in and retry.')
            : res.status === 403
              ? (zh ? '当前账号没有释放或删除 IP 地址的权限。' : 'You do not have permission to release or delete this IP address.')
              : detailText || (zh ? `操作失败 (HTTP ${res.status})` : `Operation failed (HTTP ${res.status})`),
        );
      }
    } catch {
      setDeleteError(zh ? '网络请求失败，请检查连接后重试。' : 'Network request failed. Check the connection and retry.');
    } finally {
      setDeleting(false);
    }
  };
  const modalPrefix = useMemo(() => prefixes.find(p => p.id === form.subnet_id) || activePrefix, [prefixes, form.subnet_id, activePrefix]);
  useEffect(() => {
    if (!showAddEdit || !showAdvancedFields) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const qs = new URLSearchParams({ limit: '30' });
        if (form.department.trim()) qs.set('q', form.department.trim());
        const res = await fetch(`/api/ipam/department-suggestions?${qs}`, { headers: authHeaders(), signal: controller.signal });
        if (!res.ok || controller.signal.aborted) return;
        const data = await res.json();
        if (!controller.signal.aborted && Array.isArray(data?.items)) {
          setDepartmentSuggestions(data.items.map(String));
        }
      } catch { /* best-effort autocomplete */ }
    }, 200);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [showAddEdit, showAdvancedFields, form.department, authHeaders]);
  const activeExtraFilterCount = (selectedVrf !== 'all' ? 1 : 0) + (filters.type !== 'all' ? 1 : 0) + (filters.purpose !== 'all' ? 1 : 0);
  const columns = useMemo<VirtualColumnDef<IPAddress>[]>(() => [
    {
      key: 'address', header: zh ? 'IP 地址' : 'IP Address', width: 165, required: true, className: 'font-mono text-xs font-bold',
      renderCell: n => (
        <>
          <button type="button" onClick={() => (n.id && !n.is_discovered && !n.is_virtual_gateway ? setDetailAddress(n) : navigate(`/ipam/locate?ip=${encodeURIComponent(n.address)}`))} className="block break-all text-left text-cyan-700 hover:underline">{n.address}</button>
          <span className={`mt-0.5 inline-flex rounded-full px-1.5 py-0.5 text-[9px] font-bold ${n.source === 'manual+discovered' ? 'bg-emerald-50 text-emerald-600' : n.source === 'prefix_gateway' || (!n.source && n.is_prefix_gateway) ? 'bg-amber-50 text-amber-700' : n.is_discovered || n.source === 'discovered' ? 'bg-cyan-50 text-cyan-600' : 'bg-slate-50 text-slate-500'}`}>
            {getIPAddressSourceLabel(n, zh)}
          </span>
          {includeObservations && (n.is_discovered || n.source === 'manual+discovered') && (
            <details className="mt-1 max-w-xs text-[10px] font-normal text-[var(--ui-fg-muted)]">
              <summary className="cursor-pointer">{zh ? '查看来源依据' : 'Source evidence'}</summary>
              <dl className="mt-1 space-y-1">
                <div><dt className="inline">{zh ? '来源设备：' : 'Source device: '}</dt><dd className="inline">{n.observed_source_device_name || n.bound_device_hostname || n.switch_name || (zh ? '未提供' : 'Not provided')}</dd></div>
                <div><dt className="inline">{zh ? '来源：' : 'Source: '}</dt><dd className="inline">{n.source === 'interface_cli' ? (zh ? '接口采集' : 'Interface collection') : n.observed_source_type?.toUpperCase() || (zh ? '发现缓存' : 'Discovery cache')}</dd></div>
                <div><dt className="inline">{zh ? '设备上下文：' : 'Device context: '}</dt><dd className="inline">{n.local_context_key || n.observed_context_key || (zh ? '未提供' : 'Not provided')}</dd></div>
              </dl>
            </details>
          )}
        </>
      ),
    },
    {
      key: 'prefix', header: zh ? '归属网段' : 'Prefix / Site', width: 200,
      renderCell: n => (
        <div className="space-y-0.5">
          <div className="flex flex-wrap items-center gap-1">
            {n.subnet_id && n.subnet_prefix ? (
              <button type="button" className="font-mono text-[11px] font-semibold text-cyan-700 hover:underline" title={zh ? '查看同网段地址' : 'View prefix addresses'} onClick={() => showPrefixAddresses(n.subnet_id)}>{n.subnet_prefix}</button>
            ) : <span>{getIPAddressRegisteredPrefixLabel(n.subnet_prefix, zh)}</span>}
            {n.vrf_name && (
              <span className="inline-flex rounded border border-indigo-200 bg-indigo-50 px-1 py-0.5 text-[9px] font-bold text-indigo-700" title={`VRF: ${n.vrf_name}`}>
                {n.vrf_name}
              </span>
            )}
          </div>
          <div className="truncate text-[11px] text-slate-400" title={[n.site_name, n.subnet_name].filter(Boolean).join(' · ')}>
            {[n.site_name, n.subnet_name].filter(Boolean).join(' · ') || '—'}
          </div>
        </div>
      ),
    },
    {
      key: 'vlan', defaultVisible: false, header: zh ? 'VLAN / 用途' : 'VLAN / Purpose', width: 155,
      renderCell: n => {
        const vnum = String(n.vlan_number || n.vlan || n.observed_vlan || '').trim();
        const vname = String(n.vlan_name || '').trim();
        return (
          <div className="flex flex-wrap items-center gap-1">
            {vnum && (
              <span className="inline-flex rounded border border-cyan-200 bg-cyan-50 px-1.5 py-0.5 font-mono text-[10px] font-bold text-cyan-800" title={vname || `VLAN ${vnum}`}>
                VLAN {vnum}
              </span>
            )}
            <span className="inline-flex max-w-[110px] truncate rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[10px] font-semibold text-slate-600">{purposeLabel(n.purpose || inferIpPurpose(n.network_type), zh)}</span>
          </div>
        );
      },
    },
    {
      key: 'device_iface', header: zh ? '资产 / 接口' : 'Asset / Interface', exportLabel: zh ? '设备 / 接口 / MAC' : 'Device / Interface / MAC', width: 220,
      renderCell: n => {
        const dev = getIPAddressDeviceAssignmentDisplay(n, zh);
        const ro = getIPAddressReadOnlyDisplayFields(n);
        const primary = dev !== '-' ? dev : (ro.hostname || (zh ? '未绑定' : 'Unassigned'));
        const subHost = !n.asset_match && ro.hostname && ro.hostname !== primary ? ro.hostname : '';
        const port = ro.switchPort || '';
        const storedMac = formatMacAddress(ro.macAddress);
        const mac = storedMac || (n.interface_mac ? formatMacAddress(n.interface_mac) : '');
        const subParts = [
          subHost ? { key: 'host', text: subHost, mono: false } : null,
          port ? { key: 'port', text: port, mono: true } : null,
          mac ? { key: 'mac', text: mac, mono: true } : null,
        ].filter((p): p is { key: string; text: string; mono: boolean } => Boolean(p));
        const subTitle = subParts.map(p => p.text).join(' · ');
        return (
          <div className="min-w-0">
            <div className={`truncate text-xs ${dev === '-' ? 'text-slate-400' : 'font-semibold text-slate-800'}`} title={primary}>
              {primary}
              {n.asset_match && n.asset_match !== 'ambiguous' && <span className="ml-1 text-[10px] font-normal text-slate-500">{zh ? '自动关联' : 'Auto'}</span>}
            </div>
            {subParts.length > 0 ? (
              <div className="mt-0.5 flex flex-wrap items-center gap-x-1 truncate text-[10px] text-slate-400" title={subTitle}>
                {subParts.map((part, idx) => (
                  <React.Fragment key={part.key}>
                    {idx > 0 && <span aria-hidden="true">·</span>}
                    <span className={part.mono ? 'font-mono' : undefined}>{part.text}</span>
                  </React.Fragment>
                ))}
              </div>
            ) : n.interface_mac_conflict && n.interface_mac_conflict.length > 1 ? (
              <div className="mt-0.5 text-[10px] font-semibold text-amber-700">{zh ? `多个 MAC (${n.interface_mac_conflict.length})` : `${n.interface_mac_conflict.length} MACs`}</div>
            ) : null}
          </div>
        );
      },
    },
    {
      key: 'status', header: zh ? '台账 / 观测' : 'Ledger / Observation', width: 118,
      renderCell: n => {
        if (n.prefix_candidate) return <span className="text-xs font-semibold text-amber-700" title={zh ? '同站点且地址在此范围内，尚未确认地址空间' : 'Same site and range, address space unconfirmed'}>{zh ? '归属待确认' : 'Unconfirmed scope'}</span>;
        const obs = getIPAddressObservationStatus(n, zh);
        const liveness = describeInterfaceLiveness(n.interface_liveness, zh);
        return (
          <>
            {obs ? (
              <span className={`inline-flex max-w-[110px] truncate rounded-full border px-1.5 py-0.5 text-[10px] font-bold ${obs.tone === 'success' ? 'border-emerald-200 bg-emerald-50 text-emerald-800' : obs.tone === 'warning' ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-[var(--ui-border)] bg-[var(--ui-surface-muted)] text-[var(--ui-fg-muted)]'}`}>{obs.label}</span>
            ) : (
              <span className={`inline-flex items-center gap-1 rounded-full border px-1.5 py-0.5 text-[10px] font-bold ${n.status === 'active' ? 'border-emerald-500/15 bg-emerald-50 text-emerald-600' : n.status === 'reserved' || n.status === 'released' ? 'border-amber-500/15 bg-amber-50 text-amber-600' : 'border-rose-500/15 bg-rose-50 text-rose-600'}`}>
                {statusLabel(n.status, zh)}
              </span>
            )}
            {liveness && (
              <span data-testid="ip-interface-liveness" data-tone={liveness.tone} className={`mt-0.5 block whitespace-nowrap text-[9px] font-semibold ${liveness.tone === 'current' ? 'text-emerald-700' : liveness.tone === 'stale' ? 'text-[var(--ui-fg-muted)]' : 'text-rose-700'}`} title={liveness.title}>
                {liveness.label}{liveness.ageText ? ` · ${liveness.ageText}` : ''}
              </span>
            )}
          </>
        );
      },
    },
    { key: 'role', header: zh ? '类型' : 'Type', width: 92, defaultVisible: false, renderCell: n => <span className={`inline-block max-w-[84px] truncate rounded-full px-2 py-0.5 text-[10px] font-bold ${ROLE_TONE[n.device_type] || 'bg-emerald-50 text-emerald-600 border border-emerald-500/10'}`}>{roleLabel(n.device_type, zh)}</span> },
    {
      key: 'location_info',
      header: zh ? '座位号 / 部门 / 使用人' : 'Seat / Dept / Owner',
      exportLabel: zh ? '座位号 / 部门 / 使用人' : 'Seat / Dept / Owner',
      width: 160,
      defaultVisible: false,
      className: 'text-xs text-[var(--ui-fg-muted)]',
      renderCell: n => {
        const label = [n.info_point, n.department, n.owner].map(v => String(v || '').trim()).filter(Boolean).join(' · ');
        return <span className="block max-w-[150px] truncate" title={label || '—'}>{label || '—'}</span>;
      },
    },
    { key: 'description', defaultVisible: false, header: zh ? '备注' : 'Notes', width: 150, className: 'text-xs text-[var(--ui-fg-muted)]', renderCell: n => <span className="block max-w-[140px] truncate" title={n.description || '—'}>{n.description || '—'}</span> },
    {
      key: 'timestamp', header: zh ? '更新时间' : 'Updated', width: 145, defaultVisible: false,
      renderCell: n => {
        const ts = getIPAddressTimestampPresentation(n, zh);
        return ts.kind === 'missing'
          ? <span className="text-[10px] text-[var(--ui-fg-muted)]">—</span>
          : <time className="font-mono text-[11px] text-slate-500" dateTime={ts.value.replace(' ', 'T')} title={ts.label}>{formatIPAddressLocalTime(ts.value)}</time>;
      },
    },
    {
      key: '_actions', align: 'right', isAction: true, headerClassName: 'nx-action-column-header', width: 112,
      header: (
        <div className="flex items-center justify-end gap-2">
          <span>{zh ? '操作' : 'Actions'}</span>
          <span data-export="ignore" className="inline-flex">
            <TableExportMenu tableRef={addressTableRef} exportData={exportData} filename="ipam-addresses" language={zh ? 'zh' : 'en'} disabled={loading || !addresses.length} />
          </span>
        </div>
      ),
      renderCell: n => (n.prefix_candidate || (n.is_discovered && !n.subnet_id && !n.matched_prefix_id) ? (
        <button type="button" className="text-xs text-cyan-700 hover:underline" onClick={() => navigate('/ipam/routing-contexts')}>{zh ? '核对映射' : 'Review mapping'}</button>
      ) : !n.is_discovered && !n.is_virtual_gateway ? (
        canWrite ? (
          <ActionIconGroup label={zh ? '地址操作' : 'Address actions'}>
            <ActionIconButton icon={editLookup.id === n.id ? LoaderCircle : Pencil} iconClassName={editLookup.id === n.id ? 'animate-spin' : undefined} label={editLookup.id === n.id ? (zh ? '正在读取记录' : 'Loading record') : (zh ? '编辑' : 'Edit')} disabled={editLookup.id === n.id} onClick={() => void openForm(n)} />
            {!n.is_prefix_gateway && <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setDeleteMode('release'); setDeleteError(''); setShowDeleteConfirm(n.id); }} />}
          </ActionIconGroup>
        ) : (
          <span className="text-[10px] text-slate-400">{zh ? '只读' : 'Read-only'}</span>
        )
      ) : n.is_virtual_gateway ? (
        <span className="text-[10px] font-semibold text-amber-700">{zh ? '网段网关' : 'Gateway'}</span>
      ) : canWrite ? (
        <button
          type="button"
          onClick={() => {
            const matchedPrefixId = n.subnet_id || n.matched_prefix_id;
            if (!matchedPrefixId) return;
            void openForm({
              ...n, id: '', revision: 0, subnet_id: matchedPrefixId,
              hostname: n.hostname || n.observed_hostname || n.bound_device_hostname || '',
              interface_name: n.interface_name || n.observed_switch_port || n.switch_port || '',
              mac_address: n.mac_address || n.observed_mac_address || '',
              status: 'active',
            });
          }}
          className="rounded-lg border border-cyan-200 bg-cyan-50 px-2.5 py-1 text-[11px] font-semibold text-cyan-700 hover:bg-cyan-100"
        >
          {zh ? '一键登记' : 'Register'}
        </button>
      ) : (
        <span className="text-[10px] text-slate-400">{zh ? '只读' : 'Read-only'}</span>
      )),
    },
  ], [addresses.length, loading, canWrite, editLookup.id, exportData, includeObservations, navigate, prefixes, selectedPrefixId, siteScopedPrefixes, zh]); // eslint-disable-line react-hooks/exhaustive-deps
  const statsSummaryBar = (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
      <span className="font-bold text-slate-800 tabular-nums">
        {zh ? '共' : 'Total'} {loading || inventoryError ? '—' : totalItems} {zh ? '条' : ''}
      </span>
      {!loading && !inventoryError && !!inventorySummary.pending_candidates && (
        <span className="text-amber-700">{zh ? '归属待确认' : 'Unconfirmed'} {inventorySummary.pending_candidates}</span>
      )}
      {!loading && !inventoryError && inventorySummary.virtual_gateways > 0 && (
        <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-700">
          {zh ? `含 ${inventorySummary.virtual_gateways} 前缀网关` : `incl. ${inventorySummary.virtual_gateways} gateways`}
        </span>
      )}
      <span className="inline-flex items-center gap-1 text-slate-600 tabular-nums">
        <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
        {zh ? '使用中' : 'Active'} <strong className="text-emerald-700">{loading || inventoryError ? '—' : inventorySummary.active_count}</strong>
      </span>
    </div>
  );
  const viewModeControls = (
    <div className="flex items-center gap-1.5">
      {!filters.isMatrix && <div className="flex items-center rounded-lg border border-slate-200/80 bg-slate-100/80 p-0.5">
        <button type="button" onClick={() => { setIncludeObservations(false); setFilters(f => ({ ...f, page: 1 })); }} title={zh ? '只看已登记地址' : 'Registered ledger only (fast query)'} className={`cursor-pointer rounded-md px-2 py-1 text-[11px] font-semibold transition ${!includeObservations ? 'bg-white text-cyan-700 shadow-2xs' : 'text-slate-500 hover:text-slate-700'}`}>{zh ? '仅已登记' : 'Registered'}</button>
        <button type="button" onClick={() => { setIncludeObservations(true); setFilters(f => ({ ...f, page: 1 })); }} title={zh ? '叠加现网 ARP/接口采集记录与网段前缀网关' : 'Include live observations & prefix gateways'} className={`cursor-pointer rounded-md px-2 py-1 text-[11px] font-semibold transition ${includeObservations ? 'bg-white text-cyan-700 shadow-2xs' : 'text-slate-500 hover:text-slate-700'}`}>{zh ? '全部 IP' : 'All IPs'}</button>
      </div>}
      <div className="flex items-center rounded-lg border border-slate-200/80 bg-slate-100/80 p-0.5">
        <button type="button" onClick={() => setFilters(f => ({ ...f, page: 1, isMatrix: false, status: f.status === 'available' ? 'all' : f.status }))} className={`cursor-pointer rounded-md px-2 py-1 text-[11px] font-semibold transition ${!filters.isMatrix ? 'bg-white text-cyan-700 shadow-2xs' : 'text-slate-500 hover:text-slate-700'}`}>{zh ? '列表' : 'List'}</button>
        <button type="button" disabled={!matrixCandidate} onClick={() => { if (!matrixCandidate) return; if (activePrefix?.id !== matrixCandidate.id) handlePrefixChange(matrixCandidate.id, true); else setFilters(f => ({ ...f, page: 1, isMatrix: true })); }} className={`rounded-md px-2 py-1 text-[11px] font-semibold transition ${filters.isMatrix ? 'cursor-pointer bg-white text-cyan-700 shadow-2xs' : !matrixCandidate ? 'cursor-not-allowed text-slate-300 opacity-50' : 'cursor-pointer text-slate-500 hover:text-slate-700'}`}>{zh ? '矩阵' : 'Matrix'}</button>
      </div>
    </div>
  );
  return (
    <div className="flex h-full min-w-0 flex-1 flex-col space-y-2.5 overflow-hidden max-md:overflow-y-auto px-4 py-3 lg:px-5 lg:py-3.5">
      <PageHero
        compact
        icon={MapPin}
        title={zh ? 'IP 地址管理' : 'IP Address Management'}
        subtitle={zh ? '选择网段查看地址或分配 IP。' : 'Manage formal IP ledger records and allocate available addresses.'}
        actions={
          <div className="flex flex-wrap items-center justify-end gap-2">
            <button type="button" onClick={() => setShowGuide(v => !v)} aria-expanded={showGuide} className={`inline-flex cursor-pointer items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${showGuide ? 'border-cyan-300 bg-cyan-50 text-cyan-700' : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'}`}>
              <BookOpen size={13} />{zh ? '指引' : 'Guide'}
            </button>
            {canWrite && (
              <>
                <button type="button" onClick={() => setShowImportModal(true)} disabled={!prefixes.length} title={!prefixes.length ? (zh ? '请先在网段规划中创建网段' : 'Create a prefix first') : undefined} className={`flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold transition-all ${prefixes.length ? 'cursor-pointer border-slate-200 bg-white text-slate-700 hover:bg-slate-50' : 'cursor-not-allowed border-slate-100 bg-slate-50 text-slate-300'}`}>
                  <Upload size={13} />{zh ? '批量导入' : 'Import'}
                </button>
                <button type="button" onClick={() => void openForm(null)} disabled={!prefixes.length} title={!prefixes.length ? (zh ? '请先在网段规划中创建网段' : 'Create a prefix first') : undefined} className={`flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-bold text-white transition-all ${prefixes.length ? 'cursor-pointer bg-gradient-to-r from-cyan-500 to-blue-600 shadow-sm hover:from-cyan-600 hover:to-blue-700' : 'cursor-not-allowed bg-gray-200'}`}>
                  <Plus size={14} />{zh ? '分配IP地址' : 'Allocate IP'}
                </button>
              </>
            )}
          </div>
        }
      />
      <div className="rounded-xl border border-slate-200/80 bg-white px-3 py-2 shadow-2xs">
        <div className="flex flex-wrap items-center gap-2">
          <select aria-label={zh ? '按站点筛选' : 'Filter by site'} value={selectedSiteId} onChange={e => handleSiteChange(e.target.value)} className="h-8 w-full rounded-lg border border-slate-200/80 bg-white px-2.5 text-xs font-medium text-slate-700 sm:w-auto sm:max-w-[200px]">
            <option value="all">{zh ? `全部站点 (${inventorySummary.prefixes} 网段)` : `All Sites (${inventorySummary.prefixes} prefixes)`}</option>
            {sites.map(s => <option key={s.id} value={s.id}>{s.name} ({s.count})</option>)}
          </select>
          <div className="w-full shrink-0 sm:w-[220px]"><PrefixSearchSelect prefixes={siteScopedPrefixes} value={selectedPrefixId} onChange={handlePrefixChange} zh={zh} /></div>
          <div className="relative min-w-0 w-full flex-1 sm:min-w-[200px]">
            <Search size={13} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
            <input type="search" value={searchInput} onChange={e => setSearchInput(e.target.value)} aria-label={zh ? '搜索 IP、设备、VLAN、VRF、网段、备注' : 'Search IP, device, VLAN, VRF, prefix, notes'} placeholder={zh ? '搜索 IP、设备、VLAN、网段、备注…' : 'Search IP, device, VLAN, prefix…'} className="h-9 sm:h-8 w-full rounded-lg border border-slate-200/80 bg-slate-50/60 pl-8 pr-3 text-xs outline-none focus:border-cyan-500 focus:bg-white" />
          </div>
          <select aria-label={zh ? '按状态筛选 IP 地址' : 'Filter IP addresses by status'} value={filters.status} onChange={e => setFilters(f => ({ ...f, status: e.target.value, page: 1 }))} className="h-9 sm:h-8 rounded-lg border border-slate-200/80 bg-white px-2.5 text-xs font-medium text-slate-700 leading-normal">
            <option value="all">{zh ? '所有状态' : 'All Status'}</option>
            {STATUS_OPTIONS.filter(o => filters.isMatrix || o.value !== 'available').map(o => <option key={o.value} value={o.value}>{zh ? o.zh : o.en}</option>)}
          </select>
          <button
            type="button"
            onClick={() => setShowMoreFilters(v => !v)}
            aria-expanded={showMoreFilters}
            className={`inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition ${showMoreFilters || activeExtraFilterCount > 0 ? 'border-cyan-300 bg-cyan-50 text-cyan-700' : 'border-slate-200/80 bg-white text-slate-600 hover:bg-slate-50'}`}
          >
            <SlidersHorizontal size={12} />
            {zh ? '更多筛选' : 'More'}
            {activeExtraFilterCount > 0 && <span className="rounded-full bg-cyan-600 px-1.5 text-[10px] font-bold text-white">{activeExtraFilterCount}</span>}
          </button>
        </div>
        {showMoreFilters && (
          <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-2">
            <select aria-label={zh ? '按 VRF 筛选' : 'Filter by VRF'} value={selectedVrf} onChange={e => { setSelectedVrf(e.target.value); setFilters(f => ({ ...f, page: 1 })); }} className="h-8 rounded-lg border border-slate-200/80 bg-white px-2.5 text-xs font-medium text-slate-700">
              <option value="all">{zh ? '全部 VRF' : 'All VRFs'}</option>
              <option value="global">{zh ? 'Global（全局）' : 'Global'}</option>
              {vrfs.map(v => <option key={v} value={v}>{v}</option>)}
            </select>
            <select aria-label={zh ? '按类型筛选 IP 地址' : 'Filter IP addresses by role type'} value={filters.type} onChange={e => setFilters(f => ({ ...f, type: e.target.value, page: 1 }))} className="h-8 rounded-lg border border-slate-200/80 bg-white px-2.5 text-xs font-medium text-slate-700">
              <option value="all">{zh ? '所有类型' : 'All Types'}</option>
              {ROLE_OPTIONS.map(o => <option key={o.value} value={o.value}>{zh ? o.zh : o.en}</option>)}
            </select>
            <select aria-label={zh ? '按用途筛选 IP 地址' : 'Filter IP addresses by purpose'} value={filters.purpose} onChange={e => setFilters(f => ({ ...f, purpose: e.target.value, page: 1 }))} className="h-8 rounded-lg border border-slate-200/80 bg-white px-2.5 text-xs font-medium text-slate-700">
              <option value="all">{zh ? '所有用途' : 'All Purposes'}</option>
              {IP_PURPOSE_OPTIONS.map(o => <option key={o.value} value={o.value}>{zh ? o.zh : o.en}</option>)}
            </select>
            {activeExtraFilterCount > 0 && (
              <button type="button" onClick={() => { setSelectedVrf('all'); setFilters(f => ({ ...f, type: 'all', purpose: 'all', page: 1 })); }} className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg px-2 text-xs font-medium text-slate-500 hover:bg-slate-100 hover:text-slate-700">
                <X size={12} />{zh ? '清除' : 'Clear'}
              </button>
            )}
          </div>
        )}
      </div>
      {prefixError && <p role="alert" className="text-xs text-rose-700">{zh ? '网段列表加载失败，请刷新重试。' : 'Could not load prefixes. Refresh to retry.'}</p>}
      {inventoryError && (
        <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-xs font-semibold text-rose-700">
          <span>{inventoryError}</span>
          <button type="button" onClick={() => void loadData()} className="rounded-lg bg-white px-3 py-1.5 text-rose-700">{zh ? '重试' : 'Retry'}</button>
        </div>
      )}
      {editLookup.loading && <div role="status" className="rounded-xl border border-cyan-200 bg-cyan-50 px-4 py-2 text-xs font-semibold text-cyan-800">{zh ? '正在读取正式 IP 登记记录…' : 'Loading the registered IP record…'}</div>}
      {editLookup.error && (
        <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-xs font-semibold text-rose-700">
          <span>{editLookup.error}</span>
          <button type="button" onClick={() => setEditLookup(s => ({ ...s, error: '' }))} className="rounded-lg bg-white px-3 py-1.5 text-rose-700">{zh ? '关闭' : 'Dismiss'}</button>
        </div>
      )}
      {showGuide && (
        <IpamQuickStartGuide zh={zh} loading={loading} prefixCount={inventorySummary.prefixes} addressCount={inventorySummary.manual || totalItems} forceExpanded onDismiss={() => setShowGuide(false)} />
      )}
      <div className="flex min-h-0 max-md:min-h-[22rem] min-w-0 flex-1 flex-col overflow-hidden">
        {filters.isMatrix && canUseMatrix ? (
          <div className="flex-1 overflow-auto rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
              <span className="font-semibold text-slate-700">{activePrefix?.prefix}</span>
              {viewModeControls}
            </div>
            <div className="mb-4 flex flex-wrap items-center justify-between gap-4 border-b border-slate-100 pb-3 text-xs text-slate-500">
              <div className="flex flex-wrap items-center gap-4">
                <span>{zh ? '空闲' : 'Available'}</span><span>{zh ? '使用中' : 'Active'}</span>
                <span>{zh ? '已保留' : 'Reserved'}</span><span>{zh ? '已弃用' : 'Deprecated'}</span>
              </div>
              <span className="font-semibold text-slate-400">{zh ? '灰色不可分配，点击空闲地址分配' : 'Click an occupied IP to view details, or an available IP to allocate'}</span>
            </div>
            <div className="flex flex-wrap gap-2">
              {!loading && !inventoryError && matrixFree && !matrixData.length && <span>{zh ? '无匹配地址' : 'No matching addresses'}</span>}
              {loading && <span>{zh ? '正在核实可用地址…' : 'Checking availability…'}</span>}
              {matrixData.map(cell => {
                const bg = cell.status === 'system' ? 'bg-slate-200 text-slate-400 border-slate-300 cursor-not-allowed'
                  : cell.status === 'active' ? 'bg-emerald-500 text-white border-emerald-600'
                  : cell.status === 'reserved' ? 'bg-amber-500 text-white border-amber-600'
                  : cell.status === 'deprecated' ? 'bg-rose-500 text-white border-rose-600'
                  : 'bg-slate-50 hover:bg-cyan-50 text-slate-500 border-slate-200';
                return (
                  <div
                    key={cell.ip}
                    title={cell.status === 'system' ? `${cell.ip} (${cell.systemReason})` : cell.isGateway ? `${cell.ip} (${zh ? '前缀网关' : 'Prefix gateway'})` : cell.data ? `${cell.ip} (${cell.data.hostname || '-'})` : canWrite ? `${cell.ip} (${zh ? '空闲' : 'Available'})` : `${cell.ip} (${zh ? '空闲（只读）' : 'Available (read-only)'})`}
                    onClick={() => {
                      if (cell.status === 'system') return;
                      if (cell.isGateway) { navigate(`/ipam/locate?ip=${encodeURIComponent(cell.ip)}`); return; }
                      if (cell.data) { if (cell.data.id && !cell.data.is_discovered) setDetailAddress(cell.data); else navigate(`/ipam/locate?ip=${encodeURIComponent(cell.ip)}`); return; }
                      if (!canWrite) return;
                      void openForm({ id: '', revision: 0, subnet_id: selectedPrefixId, address: cell.ip, hostname: '', device_id: '', interface_name: '', mac_address: '', device_type: 'host', purpose: inferIpPurpose(activePrefix?.network_type), status: 'active', description: '', last_seen: '', created_at: '', updated_at: '' }, true);
                    }}
                    className={`flex h-14 w-14 select-none flex-col items-center justify-center rounded-lg border font-mono text-sm font-bold transition-all ${cell.status === 'system' || (!cell.data && !cell.isGateway && !canWrite) ? 'cursor-default' : 'cursor-pointer active:scale-95'} ${bg}`}
                  >
                    <span>.{cell.ip.split('.').pop()}</span>
                    {cell.isGateway && <span className="text-[8px] font-black leading-none">GW</span>}
                  </div>
                );
              })}
            </div>
          </div>
        ) : isMobile ? (
          <div className="flex min-h-0 flex-1 flex-col gap-2.5 overflow-hidden">
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200/80 bg-white px-3 py-2 shadow-2xs">
              {statsSummaryBar}
              {viewModeControls}
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
              {loading && addresses.length === 0 ? (
                <div className="flex min-h-[160px] items-center justify-center rounded-xl border border-slate-200/80 bg-white text-xs text-slate-500">{zh ? '加载中...' : 'Loading...'}</div>
              ) : addresses.length === 0 ? (
                <div className="flex min-h-[160px] flex-col items-center justify-center gap-2 rounded-xl border border-slate-200/80 bg-white px-4 py-6 text-center">
                  <p className="text-xs font-semibold text-slate-700">{includeObservations ? (zh ? '当前范围没有匹配的地址记录' : 'No matching addresses') : (zh ? '当前筛选范围暂无已登记的 IP 记录' : 'No registered IP record in the current scope')}</p>
                  <p className="text-[11px] text-slate-500">{includeObservations ? (zh ? '请核对筛选条件、终端采集和地址空间映射。没有记录不代表网段空闲。' : 'Check filters, collection and address-space mapping. No records does not imply availability.') : (zh ? '切换到「全部 IP」查看采集记录。' : 'Switch to All IPs to see observations.')}</p>
                  <button type="button" onClick={() => navigate('/ipam/endpoints')} className="rounded-lg border border-blue-200 bg-blue-50 px-3 py-1.5 text-[11px] font-semibold text-blue-700 hover:bg-blue-100">{zh ? '前往「发现终端」查看与登记' : 'Go to Discovered Endpoints'}</button>
                </div>
              ) : (
                <MobileCardList>
                  {addresses.map(n => {
                    const obs = getIPAddressObservationStatus(n, zh);
                    const liveness = describeInterfaceLiveness(n.interface_liveness, zh);
                    const dev = getIPAddressDeviceAssignmentDisplay(n, zh);
                    const ro = getIPAddressReadOnlyDisplayFields(n);
                    const mac = formatMacAddress(ro.macAddress) || (n.interface_mac ? formatMacAddress(n.interface_mac) : '');
                    const vnum = String(n.vlan_number || n.vlan || n.observed_vlan || '').trim();
                    const isReview = n.prefix_candidate || (n.is_discovered && !n.subnet_id && !n.matched_prefix_id);
                    const badgeNode = n.prefix_candidate ? (
                      <span className="inline-flex rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-700">{zh ? '归属待确认' : 'Unconfirmed'}</span>
                    ) : obs ? (
                      <span className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-bold ${obs.tone === 'success' ? 'border-emerald-200 bg-emerald-50 text-emerald-800' : obs.tone === 'warning' ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-[var(--ui-border)] bg-[var(--ui-surface-muted)] text-[var(--ui-fg-muted)]'}`}>{obs.label}</span>
                    ) : (
                      <span className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-bold ${n.status === 'active' ? 'border-emerald-500/15 bg-emerald-50 text-emerald-600' : n.status === 'reserved' || n.status === 'released' ? 'border-amber-500/15 bg-amber-50 text-amber-600' : 'border-rose-500/15 bg-rose-50 text-rose-600'}`}>{statusLabel(n.status, zh)}</span>
                    );
                    const actionsNode = isReview ? (
                      <button type="button" className="text-xs font-semibold text-cyan-700 hover:underline" onClick={() => navigate('/ipam/routing-contexts')}>{zh ? '核对映射' : 'Review mapping'}</button>
                    ) : !n.is_discovered && !n.is_virtual_gateway ? (
                      canWrite ? (
                        <ActionIconGroup label={zh ? '地址操作' : 'Address actions'}>
                          <ActionIconButton icon={editLookup.id === n.id ? LoaderCircle : Pencil} iconClassName={editLookup.id === n.id ? 'animate-spin' : undefined} label={editLookup.id === n.id ? (zh ? '正在读取记录' : 'Loading record') : (zh ? '编辑' : 'Edit')} disabled={editLookup.id === n.id} onClick={() => void openForm(n)} />
                          {!n.is_prefix_gateway && <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setDeleteMode('release'); setDeleteError(''); setShowDeleteConfirm(n.id); }} />}
                        </ActionIconGroup>
                      ) : <span className="text-[10px] text-slate-400">{zh ? '只读' : 'Read-only'}</span>
                    ) : n.is_virtual_gateway ? (
                      <span className="text-[10px] font-semibold text-amber-700">{zh ? '网段网关' : 'Gateway'}</span>
                    ) : canWrite ? (
                      <button
                        type="button"
                        onClick={() => {
                          const matchedPrefixId = n.subnet_id || n.matched_prefix_id;
                          if (!matchedPrefixId) return;
                          void openForm({
                            ...n, id: '', revision: 0, subnet_id: matchedPrefixId,
                            hostname: n.hostname || n.observed_hostname || n.bound_device_hostname || '',
                            interface_name: n.interface_name || n.observed_switch_port || n.switch_port || '',
                            mac_address: n.mac_address || n.observed_mac_address || '',
                            status: 'active',
                          });
                        }}
                        className="rounded-lg border border-cyan-200 bg-cyan-50 px-2.5 py-1 text-[11px] font-semibold text-cyan-700 hover:bg-cyan-100"
                      >
                        {zh ? '一键登记' : 'Register'}
                      </button>
                    ) : <span className="text-[10px] text-slate-400">{zh ? '只读' : 'Read-only'}</span>;
                    return (
                      <MobileCard
                        key={n.id}
                        title={<span className="break-all font-mono">{n.address}</span>}
                        subtitle={[n.subnet_prefix || getIPAddressRegisteredPrefixLabel(n.subnet_prefix, zh), n.vrf_name].filter(Boolean).join(' · ') || undefined}
                        badge={badgeNode}
                        onClick={!n.is_discovered && !n.is_virtual_gateway && n.id ? () => setDetailAddress(n) : undefined}
                        actions={actionsNode}
                      >
                        {(ro.hostname || (dev && dev !== '-')) && <MobileCardField label={zh ? '资产 / 主机' : 'Asset / Host'} value={dev !== '-' ? dev : ro.hostname} />}
                        {ro.switchPort && <MobileCardField label={zh ? '接口 / 端口' : 'Interface'} value={<span className="font-mono break-all">{ro.switchPort}</span>} />}
                        {mac && <MobileCardField label="MAC" value={<span className="font-mono break-all">{mac}</span>} />}
                        {vnum && <MobileCardField label="VLAN" value={<span className="font-mono">VLAN {vnum}</span>} />}
                        {n.site_name && <MobileCardField label={zh ? '站点' : 'Site'} value={n.site_name} />}
                        {liveness && (
                          <MobileCardField
                            label={zh ? '存活状态' : 'Liveness'}
                            value={<span className={liveness.tone === 'current' ? 'text-emerald-700' : liveness.tone === 'stale' ? 'text-slate-500' : 'text-rose-700'}>{liveness.label}{liveness.ageText ? ` · ${liveness.ageText}` : ''}</span>}
                          />
                        )}
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              )}
            </div>
            <div className="shrink-0 rounded-xl border border-slate-200/80 bg-white px-2 py-1.5">
              <Pagination currentPage={filters.page} totalItems={totalItems} itemsPerPage={filters.pageSize} onPageChange={p => setFilters(f => ({ ...f, page: p }))} onItemsPerPageChange={s => setFilters(f => ({ ...f, pageSize: s, page: 1 }))} language={language} alwaysVisible />
            </div>
          </div>
        ) : (
          <VirtualDataTable
            tableRef={addressTableRef}
            rows={addresses}
            columns={columns}
            getRowKey={r => r.id}
            language={language}
            loading={loading}
            density="compact"
            toolbarStart={statsSummaryBar}
            toolbarEnd={viewModeControls}
            emptyTitle={includeObservations ? (zh ? '当前范围没有匹配的地址记录' : 'No matching addresses') : (zh ? '当前筛选范围暂无已登记的 IP 记录' : 'No registered IP record in the current scope')}
            emptyDescription={includeObservations ? (zh ? '请核对筛选条件、终端采集和地址空间映射。没有记录不代表网段空闲。' : 'Check filters, collection and address-space mapping. No records does not imply availability.') : (zh ? '切换到「全部 IP」查看采集记录。' : 'Switch to All IPs to see observations.')}
            emptyAction={<button type="button" onClick={() => navigate('/ipam/endpoints')} className="rounded-lg border border-blue-200 bg-blue-50 px-3 py-1.5 text-[11px] font-semibold text-blue-700 hover:bg-blue-100">{zh ? '前往「发现终端」查看与登记' : 'Go to Discovered Endpoints'}</button>}
            pagination={{ currentPage: filters.page, totalItems, itemsPerPage: filters.pageSize, onPageChange: p => setFilters(f => ({ ...f, page: p })), onItemsPerPageChange: s => setFilters(f => ({ ...f, pageSize: s, page: 1 })), alwaysVisible: true }}
            columnPreferencesStorageKey="ipam.addresses.columns.v2"
            className="min-h-0 flex-1"
          />
        )}
      </div>
      <IPAddressDetailDrawer onShowPrefix={showPrefixAddresses} zh={zh} seed={detailAddress} currentUserRole={currentUserRole} authHeaders={authHeaders} onClose={() => setDetailAddress(null)} onDataChanged={() => void loadData()} onEdit={canWrite ? () => { const t = detailAddress; setDetailAddress(null); if (t) void openForm(t); } : undefined} statusLabel={statusLabel} purposeLabel={purposeLabel} roleLabel={roleLabel} />
      <IPAddressImportModal
        open={showImportModal}
        zh={zh}
        language={language}
        prefixes={siteScopedPrefixes}
        defaultPrefixId={selectedPrefixId}
        authHeaders={authHeaders}
        onClose={() => setShowImportModal(false)}
        onImported={() => void loadData()}
      />
      <CrudModal
        open={showAddEdit}
        onClose={() => { if (!saving) { setShowAddEdit(false); setEditingIP(null); } }}
        title={editingIP ? (zh ? '编辑IP记录' : 'Edit IP Address') : isQuickAllocation ? (zh ? '快速分配 IP' : 'Quick Allocate IP') : (zh ? '分配IP地址' : 'Allocate IP Address')}
        description={isQuickAllocation ? (zh ? '矩阵已选定 IP；填写主机名即可，其他信息可按需补充' : 'Matrix selected IP; enter hostname and optional details.') : (zh ? '填写 IP 和主机名即可；设备、接口等信息按需补充' : 'Enter IP and hostname; optional details below.')}
        size="md"
        language={language}
        error={errorMsg || null}
        submitting={saving}
        submitLabel={saving ? (zh ? '保存中…' : 'Saving…') : isQuickAllocation ? (zh ? '确认分配' : 'Allocate') : (zh ? '确定保存' : 'Save')}
        onSubmit={handleSave}
      >
        <div className="space-y-4">
          {suggestionWarning && <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs font-semibold text-amber-800">{suggestionWarning}</div>}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="sm:col-span-2 space-y-1.5">
              <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? '归属网段 *' : 'Prefix *'}</label>
              {editingIP || isQuickAllocation ? (
                <div className="flex items-center justify-between rounded-xl border border-cyan-500/15 bg-cyan-50/50 px-3.5 py-2.5 text-xs">
                  <div>
                    <span className="font-mono font-bold text-cyan-800">{modalPrefix?.prefix || '—'}</span>
                    {modalPrefix?.name && <span className="ml-2 text-slate-500">{modalPrefix.name}</span>}
                  </div>
                  <div className="flex items-center gap-2 text-[11px] text-slate-500">
                    {modalPrefix?.vrf_name && <span className="rounded bg-indigo-50 px-1.5 py-0.5 font-semibold text-indigo-700">VRF: {modalPrefix.vrf_name}</span>}
                    {modalPrefix?.gateway && <span>{zh ? `网关 ${modalPrefix.gateway}` : `GW ${modalPrefix.gateway}`}</span>}
                  </div>
                </div>
              ) : (
                <>
                  <select
                    aria-label={zh ? '选择归属网段' : 'Select prefix'}
                    value={form.subnet_id}
                    onChange={e => {
                      const nextId = e.target.value;
                      const picked = prefixes.find(p => p.id === nextId);
                      setForm(c => ({ ...c, subnet_id: nextId, pool_id: '', address: '', purpose: picked?.network_type ? inferIpPurpose(picked.network_type) : c.purpose }));
                      setSuggestionWarning('');
                      setErrorMsg('');
                    }}
                    className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium"
                  >
                    <option value="">{zh ? '请选择归属网段…' : 'Select a prefix…'}</option>
                    {siteScopedPrefixes.map(p => (
                      <option key={p.id} value={p.id}>
                        {p.prefix}{p.name ? ` · ${p.name}` : ''}{p.vrf_name ? ` [VRF: ${p.vrf_name}]` : ''}{p.vlan_id ? ` [VLAN ${p.vlan_id}]` : ''}
                      </option>
                    ))}
                  </select>
                  {modalPrefix && (
                    <div className="flex flex-wrap items-center gap-2 px-1 text-[11px] text-slate-500">
                      <span>VRF: <strong className="text-indigo-700">{modalPrefix.vrf_name || (zh ? 'Global（全局）' : 'Global')}</strong></span>
                      {modalPrefix.vlan_id && <span>· VLAN: <strong className="text-cyan-700">{modalPrefix.vlan_id}</strong></span>}
                      {modalPrefix.gateway && <span>· {zh ? '网关' : 'GW'}: <strong className="font-mono">{modalPrefix.gateway}</strong></span>}
                    </div>
                  )}
                </>
              )}
            </div>
            {!editingIP && !isQuickAllocation && (
              <div className="sm:col-span-2 space-y-1.5">
                <label htmlFor="ip-address-pool" className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? '分配范围' : 'Allocation Range'}</label>
                <select id="ip-address-pool" aria-label={zh ? '分配范围' : 'Allocation Range'} value={form.pool_id} disabled={poolState.loading || Boolean(poolState.error)} onChange={e => { setForm(c => ({ ...c, pool_id: e.target.value, address: '' })); setSuggestionWarning(''); setErrorMsg(''); }} className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium disabled:opacity-60">
                  <option value="">{zh ? '整个 Prefix（按当前策略计算）' : 'Entire Prefix (apply current range policies)'}</option>
                  {poolState.options.map(p => <option key={p.id} value={p.id}>{p.name} · {p.start_ip} – {p.end_ip}</option>)}
                </select>
                {poolState.loading && <div role="status" className="ml-1 text-[10px] text-gray-500">{zh ? '正在加载此网段的可分配地址池…' : 'Loading eligible pools for this prefix…'}</div>}
                {poolState.error && (
                  <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2 text-[10px] font-semibold text-rose-700">
                    <span>{poolState.error}</span>
                    <button type="button" onClick={() => setPoolState(s => ({ ...s, retry: s.retry + 1 }))} className="shrink-0 rounded-lg bg-white px-2.5 py-1 text-rose-700">{zh ? '重试' : 'Retry'}</button>
                  </div>
                )}
              </div>
            )}
            <div className="sm:col-span-2 space-y-1.5">
              <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? 'IP用途分类' : 'IP Purpose'}</label>
              <select value={form.purpose} onChange={e => setForm({ ...form, purpose: e.target.value })} className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium">
                {IP_PURPOSE_OPTIONS.map(o => <option key={o.value} value={o.value}>{zh ? o.zh : o.en}</option>)}
              </select>
            </div>
            <div className="sm:col-span-2 space-y-1.5">
              <div className="flex items-center justify-between">
                <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? 'IP地址 *' : 'IP Address *'}</label>
                {!editingIP && !isQuickAllocation && <button type="button" onClick={() => void handleGetSuggestedIP()} className="text-[10px] font-extrabold text-cyan-600 hover:text-cyan-800">{zh ? '获取推荐 IP' : 'Get Suggested IP'}</button>}
              </div>
              <input type="text" value={form.address} onChange={e => {
                suggestRequest.current?.abort();
                suggestRequest.current = null;
                setForm({ ...form, address: e.target.value });
                setSuggestionWarning('');
              }} placeholder="e.g. 10.1.1.10" disabled={editingIP !== null || isQuickAllocation} className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium" />
            </div>
            <div className="sm:col-span-2 space-y-1.5">
              <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? 'DNS 主机名 / 域名' : 'DNS Hostname'}</label>
              <input type="text" value={form.hostname} onChange={e => setForm({ ...form, hostname: e.target.value })} placeholder="e.g. app-prod-01.local" className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium" />
            </div>
            {showAdvancedFields && (
              <>
                <div className="space-y-1.5">
                  <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? '关联资产 / 设备' : 'Linked Asset / Device'}</label>
                  <DeviceSearchSelect value={form.device_id} onChange={id => setForm(prev => ({ ...prev, device_id: id, ...(id !== prev.device_id ? { interface_id: '', interface_name: '' } : {}) }))} zh={zh} authHeaders={authHeaders} initialDevice={editingIP?.device_id === form.device_id ? deviceCandidateFromAddress(editingIP) : null} />
                </div>
                <div className="space-y-1.5">
                  <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? '物理 / 虚拟接口' : 'Interface'}</label>
                  <DeviceInterfaceSelect
                    deviceId={form.device_id}
                    interfaceId={form.interface_id}
                    interfaceName={form.interface_name}
                    onChange={({ interface_id, interface_name }) => setForm(prev => ({ ...prev, interface_id, interface_name }))}
                    zh={zh}
                    authHeaders={authHeaders}
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? '座位号 / 信息点号' : 'Seat / Info Point'}</label>
                  <input type="text" maxLength={128} value={form.info_point} onChange={e => setForm({ ...form, info_point: e.target.value })} placeholder={zh ? '如: 99 / 3F-A12' : 'e.g. 99 / 3F-A12'} className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium" />
                </div>
                <div className="space-y-1.5">
                  <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? '部门' : 'Department'}</label>
                  <input type="text" maxLength={128} list="ipam-department-suggestions" value={form.department} onChange={e => setForm({ ...form, department: e.target.value })} placeholder={zh ? '如: 809 / 研发部' : 'e.g. 809 / Engineering'} className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium" />
                  <datalist id="ipam-department-suggestions">
                    {departmentSuggestions.map((dept) => <option key={dept} value={dept} />)}
                  </datalist>
                </div>
                <div className="space-y-1.5">
                  <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? '使用人 / 姓名' : 'Owner / User'}</label>
                  <input type="text" maxLength={128} value={form.owner} onChange={e => setForm({ ...form, owner: e.target.value })} placeholder={zh ? '如: 文煜' : 'e.g. Alice'} className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium" />
                </div>
                <div className="space-y-1.5">
                  <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? 'MAC地址' : 'MAC Address'}</label>
                  <input type="text" value={form.mac_address} onChange={e => setForm({ ...form, mac_address: e.target.value })} placeholder="e.g. aa:bb:cc:dd:ee:ff" className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium" />
                </div>
                <div className="space-y-1.5">
                  <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? 'IP 角色类型' : 'Role Type'}</label>
                  <select value={form.device_type} onChange={e => setForm({ ...form, device_type: e.target.value })} className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium">
                    {ROLE_OPTIONS.map(o => <option key={o.value} value={o.value}>{zh ? o.zh : o.en}</option>)}
                  </select>
                </div>
                <div className="space-y-1.5">
                  <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? 'IP 地址状态' : 'IP Status'}</label>
                  <select value={form.status} onChange={e => setForm({ ...form, status: e.target.value })} className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium">
                    {STATUS_OPTIONS.filter(o => o.value !== 'available' && o.value !== 'released').map(o => <option key={o.value} value={o.value}>{zh ? o.zh : o.en}</option>)}
                  </select>
                </div>
                {(form.status === 'reserved' || form.purpose === 'temporary') && (
                  <div className="space-y-1.5">
                    <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? '预留到期时间（可选）' : 'Reservation expiry (optional)'}</label>
                    <input type="datetime-local" value={form.expires_at} onChange={e => setForm({ ...form, expires_at: e.target.value })} className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium" />
                  </div>
                )}
                <div className="sm:col-span-2 space-y-1.5">
                  <label className="ml-1 text-[10px] font-bold uppercase tracking-wider text-gray-400">{zh ? '备注说明描述' : 'Description'}</label>
                  <textarea value={form.description} onChange={e => setForm({ ...form, description: e.target.value })} rows={2} placeholder={zh ? '在此输入IP的分配用途或绑定详情...' : 'Allocate comments...'} className="w-full resize-none rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 text-xs font-medium" />
                </div>
              </>
            )}
          </div>
          <button type="button" onClick={() => setShowAdvancedFields(c => !c)} aria-expanded={showAdvancedFields} className="w-full rounded-xl border border-dashed border-gray-200 bg-gray-50 px-3 py-2 text-xs font-semibold text-gray-600 hover:border-cyan-200 hover:bg-cyan-50/40">
            {showAdvancedFields ? (zh ? '收起更多属性' : 'Hide additional fields') : (zh ? '其他信息：关联设备、接口、座位号、部门、使用人、MAC、角色、状态、到期时间和备注' : 'More details: device, interface, seat, department, owner, MAC, role, status, expiry and notes')}
          </button>
        </div>
      </CrudModal>
      <CrudModal
        open={Boolean(showDeleteConfirm)}
        onClose={() => { if (!deleting) { setShowDeleteConfirm(null); setDeleteError(''); } }}
        title={deleteMode === 'delete' ? (zh ? '彻底删除 IP 记录？' : 'Delete IP Record?') : (zh ? '回收释放 IP 地址？' : 'Release IP Address?')}
        size="sm"
        language={language}
        error={deleteError || null}
        submitting={deleting}
        submitLabel={deleting ? (zh ? '处理中…' : 'Processing…') : deleteMode === 'delete' ? (zh ? '彻底删除' : 'Delete') : (zh ? '释放IP' : 'Release')}
        onSubmit={() => (showDeleteConfirm ? handleDelete(showDeleteConfirm, deleteMode) : undefined)}
      >
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <button type="button" disabled={deleting} onClick={() => { setDeleteMode('release'); setDeleteError(''); }} className={`rounded-xl border px-3 py-2 text-left text-xs transition ${deleteMode === 'release' ? 'border-cyan-400 bg-cyan-50 font-bold text-cyan-800' : 'border-slate-200 bg-white text-slate-600'}`}>
              <div>{zh ? '回收释放' : 'Release'}</div>
              <div className="mt-0.5 text-[10px] font-normal opacity-80">{zh ? '保留记录并冷却 24h' : '24h cooldown'}</div>
            </button>
            <button type="button" disabled={deleting} onClick={() => { setDeleteMode('delete'); setDeleteError(''); }} className={`rounded-xl border px-3 py-2 text-left text-xs transition ${deleteMode === 'delete' ? 'border-rose-400 bg-rose-50 font-bold text-rose-700' : 'border-slate-200 bg-white text-slate-600'}`}>
              <div>{zh ? '彻底删除' : 'Delete'}</div>
              <div className="mt-0.5 text-[10px] font-normal opacity-80">{zh ? '直接清除（适合删错记录）' : 'Remove immediately'}</div>
            </button>
          </div>
          <p className="text-xs leading-relaxed text-gray-500">
            {deleteMode === 'delete'
              ? (zh ? '将直接从 IPAM 台账中彻底删除这条记录，删除后该地址可立即重新分配。' : 'Permanently removes this record so the IP can be reused immediately.')
              : (zh ? '释放后状态会变为“已释放”，并在 24 小时冷却期后自动可再次分配。' : 'Marks this IP as released with a 24-hour cooldown before reuse.')}
          </p>
        </div>
      </CrudModal>
    </div>
  );
};

export default IPAddressTab;

