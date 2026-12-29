import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, ChevronDown, Eye, Info, Plus, RefreshCw, Search, Terminal, X } from 'lucide-react';
import EndpointRegistrationDialog from './EndpointRegistrationDialog';
import { Link } from 'react-router-dom';
import PageHero from '../../components/PageHero';
import Pagination from '../../components/Pagination';
import { DataTable, DataTableFrame } from '../../components/DataTable';
import { ActionIconButton } from '../../components/ui/ActionIconButton';
import { TableActionCell, TableActionHeader } from '../../components/ui/TableActionColumn';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { useEscapeClose } from '../../hooks/useEscapeClose';
import { useIsMobile } from '../../hooks/useIsMobile';
import { fetchAllIpamExportItems } from './ipamExport';
import {
  buildDiscoveredEndpointQuery,
  canRegisterEndpoint,
  getEndpointClassLabel,
  getEndpointClassReason,
  getDiscoveryCollectionStatusLabel,
  getDiscoveryEvidenceLabel,
  getDiscoveryObservationSourceLabel,
  getDiscoveryPathLabel,
  getDiscoveryRegistrationLabel,
  getDiscoveryScopeGuidance,
  normalizeDiscoveryOptions,
  type DiscoveredEndpointFilters,
  type DiscoveredEndpointRow,
  type DiscoveryFilterOption,
} from './ipamDiscoveryPresentation';

interface DiscoveryObservation {
  source_type?: string;
  source_device_id?: string | null;
  source_device_name?: string | null;
  interface_name?: string | null;
  vlan?: string | null;
  ip?: string | null;
  mac?: string | null;
  observed_at?: string | null;
  projected_at?: string | null;
  source_version?: string | null;
  coverage_status?: string | null;
  timestamp_status?: string | null;
}

interface DiscoveryDetail extends DiscoveredEndpointRow { observations?: DiscoveryObservation[]; evidence?: unknown;}

interface DeviceOption extends DiscoveryFilterOption { label: string;}

interface DiscoveredEndpointsTabProps { language: string; t: (key: string) => string; currentUserRole?: string;}

const initialFilters: DiscoveredEndpointFilters = {
  siteId: '',
  vrfId: '',
  deviceId: '',
  query: '',
  kind: 'ip',
  networkScope: 'all',
  endpointClass: 'terminal',
  evidenceStatus: '',
  registrationStatus: '',
  page: 1,
  pageSize: 20,
};

const asRecord = (value: unknown): Record<string, unknown> | null =>
  typeof value === 'object' && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : null;

const authorizationError = (status: number, zh: boolean): string => {
  if (status === 401) return zh ? '登录状态已失效，请重新登录。' : 'Your session expired. Sign in again.';
  if (status === 403) return zh ? '当前账号没有权限查看发现终端。' : 'You do not have permission to view discovered endpoints.';
  return '';
};

function normalizeEndpoint(value: unknown): DiscoveredEndpointRow | null {
  const row = asRecord(value);
  if (!row || typeof row.id !== 'string' || !row.id) return null;
  const nullableText = (key: string): string | null => typeof row[key] === 'string' && (row[key] as string).trim() ? row[key] as string : null;
  const textArray = (key: string): string[] => Array.isArray(row[key])
    ? (row[key] as unknown[]).filter((value): value is string => typeof value === 'string' && value.trim().length > 0)
    : [];
  const nonNegativeInteger = (key: string): number | undefined =>
    typeof row[key] === 'number' && Number.isInteger(row[key]) && (row[key] as number) >= 0
      ? row[key] as number
      : undefined;
  return {
    id: row.id,
    ip: nullableText('ip'),
    mac: nullableText('mac'),
    tenant_id: nullableText('tenant_id'),
    site_id: nullableText('site_id'),
    site_name: nullableText('site_name'),
    vrf_id: nullableText('vrf_id'),
    address_space_id: nullableText('address_space_id'),
    address_space_name: nullableText('address_space_name'),
    address_space_kind: nullableText('address_space_kind') || undefined,
    vrf_name: nullableText('vrf_name'),
    vrf_context_status: nullableText('vrf_context_status') || undefined,
    vrf_context_inferred: row.vrf_context_inferred === true,
    scope_status: typeof row.scope_status === 'string' ? row.scope_status : undefined,
    registration_status: typeof row.registration_status === 'string' ? row.registration_status : undefined,
    subnet_id: nullableText('subnet_id'),
    subnet_prefix: nullableText('subnet_prefix'),
    suggested_subnet_id: nullableText('suggested_subnet_id'),
    suggested_subnet_prefix: nullableText('suggested_subnet_prefix'),
    source_device_id: nullableText('source_device_id'),
    source_device_name: nullableText('source_device_name'),
    source_device_ids: textArray('source_device_ids'),
    source_device_names: textArray('source_device_names'),
    switch_id: nullableText('switch_id'),
    switch_name: nullableText('switch_name'),
    switch_port: nullableText('switch_port'),
    vlan: nullableText('vlan'),
    observed_at: nullableText('observed_at'),
    mac_observed_at: nullableText('mac_observed_at'),
    projected_at: nullableText('projected_at'),
    evidence_status: typeof row.evidence_status === 'string' ? row.evidence_status : undefined,
    collection_status: nullableText('collection_status') || undefined,
    generation: nonNegativeInteger('generation'),
    latest_attempt_generation: nonNegativeInteger('latest_attempt_generation'),
    last_success_generation: nonNegativeInteger('last_success_generation'),
    last_success_at: nullableText('last_success_at'),
    hostname: nullableText('hostname'),
    source_type: nullableText('source_type') || undefined,
    observation_source: nullableText('observation_source') || undefined,
    path_ambiguity: row.path_ambiguity === true,
    path_ambiguity_reason: nullableText('path_ambiguity_reason') || undefined,
    path_classification: nullableText('path_classification') || undefined,
    path_evidence: nullableText('path_evidence') || undefined,
    aggregation_name: nullableText('aggregation_name') || undefined,
    aggregation_protocol: nullableText('aggregation_protocol') || undefined,
    topology_link_kind: nullableText('topology_link_kind') || undefined,
    virtual_gateway_mac: row.virtual_gateway_mac === true,
    endpoint_class: nullableText('endpoint_class') || undefined,
    endpoint_class_reason: nullableText('endpoint_class_reason') || undefined,
  };
}

const DATE_FMT_WITH_SECONDS = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
});

const DATE_FMT_COMPACT = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

const formatObserved = (value: string | null | undefined, includeSeconds = true): string => {
  if (!value) return '—';
  const text = value.trim();
  let normalized = text;
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    normalized = `${text}T00:00:00+08:00`;
  } else if (!text.includes('T')) {
    normalized = text.replace(' ', 'T');
  }
  const hasTimezone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(normalized);
  const date = new Date(hasTimezone ? normalized : `${normalized}+08:00`);
  if (Number.isNaN(date.getTime())) return value;
  const parts = (includeSeconds ? DATE_FMT_WITH_SECONDS : DATE_FMT_COMPACT).formatToParts(date);
  const part = (type: string) => parts.find((item) => item.type === type)?.value || '';
  const dateText = `${part('year')}-${part('month')}-${part('day')} ${part('hour')}:${part('minute')}`;
  return includeSeconds ? `${dateText}:${part('second')}` : dateText;
};

const formatObservedCompact = (value: string | null | undefined): string => formatObserved(value, false);

const DiscoveredEndpointsTab: React.FC<DiscoveredEndpointsTabProps> = ({ language, currentUserRole }) => {
  const isMobile = useIsMobile();
  const zh = language === 'zh';
  const normalizedRole = (currentUserRole || '').trim().toLowerCase();
  const canWrite = !currentUserRole || normalizedRole === 'administrator' || normalizedRole === 'admin' || normalizedRole === 'operator';
  const listRequestRef = useRef<AbortController | null>(null);
  const detailRequestRef = useRef<AbortController | null>(null);
  const requestSequence = useRef(0);
  const listInFlight = useRef(false);
  const [filters, setFilters] = useState(initialFilters);
  const [searchDraft, setSearchDraft] = useState('');
  const [items, setItems] = useState<DiscoveredEndpointRow[]>([]);
  const [total, setTotal] = useState(0);
  const [sites, setSites] = useState<DiscoveryFilterOption[]>([]);
  const [vrfs, setVrfs] = useState<DiscoveryFilterOption[]>([]);
  const [devices, setDevices] = useState<DeviceOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [selected, setSelected] = useState<DiscoveredEndpointRow | null>(null);
  const [detail, setDetail] = useState<DiscoveryDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [registerItem, setRegisterItem] = useState<DiscoveredEndpointRow | null>(null);
  const [registrationNotice, setRegistrationNotice] = useState('');
  useEffect(() => {
    if (!registrationNotice) return;
    const timer = window.setTimeout(() => setRegistrationNotice(''), 8000);
    return () => window.clearTimeout(timer);
  }, [registrationNotice]);
  useEscapeClose(Boolean(selected), () => setSelected(null));
  const authHeaders = useCallback((): Record<string, string> => {
    const token = localStorage.getItem('netops_token');
    return token ? { Authorization: `Bearer ${token}` } : {};
  }, []);
  const loadList = useCallback(async (silent = false) => {
    listRequestRef.current?.abort();
    const controller = new AbortController();
    listRequestRef.current = controller;
    const currentRequest = ++requestSequence.current;
    listInFlight.current = true;
    if (!silent) setLoading(true);
    setLoadError('');
    const query = buildDiscoveredEndpointQuery(filters);
    try {
      const response = await fetch(`/api/ipam/endpoints?${query.toString()}`, {headers: authHeaders(), signal: controller.signal,});
      if (controller.signal.aborted || currentRequest !== requestSequence.current) return;
      if (!response.ok) {
        const message = authorizationError(response.status, zh);
        setLoadError(message || (zh ? '加载发现终端失败，请稍后重试。' : 'Failed to load discovered endpoints. Retry shortly.'));
        const denied = response.status === 401 || response.status === 403;
        if (denied) {
          detailRequestRef.current?.abort();
          setSelected(null); setDetail(null); setRegisterItem(null);
          setRegistrationNotice('');
          setSites([]); setVrfs([]); setDevices([]);
        }
        if (!silent || denied) {
          setItems([]);
          setTotal(0);
        }
        return;
      }
      const payload = asRecord(await response.json()) || {};
      if (controller.signal.aborted || currentRequest !== requestSequence.current) return;
      const newTotal = typeof payload.total === 'number' && payload.total >= 0 ? payload.total : 0;
      const maxPage = Math.max(1, Math.ceil(newTotal / Math.max(1, filters.pageSize)));
      if (filters.page > maxPage) {
        setFilters((current) => (current.page === maxPage ? current : { ...current, page: maxPage }));
        return;
      }
      const rawItems = Array.isArray(payload.items) ? payload.items : [];
      const nextSites = normalizeDiscoveryOptions(payload.sites, ['id', 'site_id'], ['name', 'site_name', 'label']);
      const nextVrfs = normalizeDiscoveryOptions(payload.vrfs, ['id', 'vrf_id'], ['name', 'vrf_name', 'label']);
      const nextDevices = normalizeDiscoveryOptions(payload.devices, ['id', 'device_id', 'source_device_id'], ['name', 'device_name', 'source_device_name', 'hostname'])
        .map((device) => ({ ...device, label: device.name }));
      setItems(rawItems.map(normalizeEndpoint).filter((row): row is DiscoveredEndpointRow => row !== null));
      setTotal(newTotal);
      setSites(nextSites);
      setVrfs(nextVrfs);
      setDevices(nextDevices);
      setFilters((current) => {
        const siteStale = Boolean(current.siteId) && nextSites.length > 0 && !nextSites.some((s) => s.id === current.siteId);
        const vrfStale = Boolean(current.vrfId) && nextVrfs.length > 0 && !nextVrfs.some((v) => v.id === current.vrfId);
        const devStale = Boolean(current.deviceId) && nextDevices.length > 0 && !nextDevices.some((d) => d.id === current.deviceId);
        if (!siteStale && !vrfStale && !devStale) return current;
        return {
          ...current,
          siteId: siteStale ? '' : current.siteId,
          vrfId: vrfStale ? '' : current.vrfId,
          deviceId: devStale ? '' : current.deviceId,
          page: 1,
        };
      });
    } catch (error) {
      if (controller.signal.aborted || currentRequest !== requestSequence.current) return;
      setLoadError(zh ? '网络错误，无法加载发现终端。' : 'Network error while loading discovered endpoints.');
      if (!silent) {
        setItems([]);
        setTotal(0);
      }
    } finally {
      if (currentRequest === requestSequence.current) listInFlight.current = false;
      if (!silent && !controller.signal.aborted && currentRequest === requestSequence.current) setLoading(false);
    }
  }, [authHeaders, filters, zh]);
  useEffect(() => {
    void loadList();
    const timer = window.setInterval(() => { if (document.visibilityState === 'visible' && !listInFlight.current) void loadList(true); }, 60000);
    return () => { window.clearInterval(timer); listRequestRef.current?.abort(); };
  }, [loadList]);
  useEffect(() => {
    detailRequestRef.current?.abort();
    if (!selected) {
      setDetail(null);
      setDetailError('');
      setDetailLoading(false);
      return;
    }
    // Render the selected row directly — all detail modal fields are already present
    // in the paginated list response, avoiding an uncached full-DB backend projection scan.
    setDetail(selected);
    setDetailError('');
    setDetailLoading(false);
  }, [selected]);
  const updateFilter = <K extends keyof DiscoveredEndpointFilters>(key: K, value: DiscoveredEndpointFilters[K]) => {
    setFilters((current) => {
      if (key === 'networkScope') {
        return { ...current, networkScope: value as DiscoveredEndpointFilters['networkScope'], siteId: '', vrfId: '', deviceId: '', page: 1 };
      }
      return { ...current, [key]: value, page: 1 };
    });
  };
  const updateScopeStatusFilter = (key: 'evidenceStatus' | 'registrationStatus', value: string) => {
    setFilters((current) => ({ ...current, [key]: value, networkScope: value === 'scope_pending' && current.kind !== 'mac' ? 'all' : current.networkScope, page: 1, }));
  };
  const applySearch = () => updateFilter('query', searchDraft);
  const visibleRows = useMemo(() => items, [items]);
  const advancedFilterCount = [
    filters.vrfId,
    filters.evidenceStatus,
    filters.registrationStatus,
    filters.endpointClass !== initialFilters.endpointClass,
    filters.kind !== initialFilters.kind,
    filters.kind !== 'mac' && filters.networkScope !== initialFilters.networkScope,
  ].filter(Boolean).length;
  const exportAll = useCallback(async () => {
    const rows = await fetchAllIpamExportItems<DiscoveredEndpointRow>('/api/ipam/endpoints', buildDiscoveredEndpointQuery(filters));
    return {
      headers: ['IP', 'MAC', zh ? '终端类型' : 'Host type', zh ? '说明' : 'Notes', zh ? '来源' : 'Source', zh ? 'IPAM 主机名' : 'IPAM hostname', zh ? 'IPAM 登记' : 'IPAM registration', zh ? '站点' : 'Site', 'VRF', 'VLAN', zh ? '采集设备' : 'Collector device', zh ? '接入接口 / 路径' : 'Access port / path', zh ? '采集时间' : 'Collected at', zh ? '采集情况' : 'Collection condition'],
      rows: rows.map(item => [item.ip || '', item.mac || '', getEndpointClassLabel(item.endpoint_class, zh), getEndpointClassReason(item.endpoint_class_reason, zh), getDiscoveryObservationSourceLabel(item.observation_source, item.source_type, zh), item.hostname?.trim() || '', item.registration_status ? `${(item.registration_status === 'scope_pending' ? (zh ? '未登记' : 'Unregistered') : getDiscoveryRegistrationLabel(item.registration_status, zh))} ${item.scope_status === 'scope_pending' ? (zh ? '网络归属待确认' : 'Network assignment pending') : ''} ${item.subnet_prefix || ''}`.trim() : item.subnet_prefix || '', item.site_name || '', item.vrf_context_inferred ? '' : item.vrf_name || '', item.vlan || '', item.source_device_names?.join('、') || item.source_device_name || item.switch_name || '', [item.switch_port || '', getDiscoveryPathLabel(item, zh), item.path_ambiguity ? (zh ? '路径有歧义' : 'Path ambiguous') : ''].filter(Boolean).join(' · '), item.observed_at || '', item.evidence_status ? getDiscoveryEvidenceLabel(item.evidence_status, zh) : '']),
    };
  }, [filters, zh]);
  const detailScopeGuidance = detail ? getDiscoveryScopeGuidance(detail, zh) : null;
  return (
    <div className="flex h-full min-h-0 flex-col gap-3 overflow-y-auto px-4 py-4 font-sans text-[var(--ui-text-body)] leading-relaxed sm:px-6">
      <PageHero
        compact
        icon={Terminal}
        title={zh ? '发现终端' : 'Discovered Endpoints'}
        subtitle={zh ? '查终端 IP、MAC 和接入端口，需要纳管的地址可登记到 IPAM。' : 'Find host IPs, MACs, and access ports, then register addresses in IPAM.'}
        actions={<Link className="text-[var(--ui-text-body)] font-medium text-[var(--ui-accent)] hover:underline" to="/ipam/ips">{zh ? 'IPAM 台账' : 'IPAM ledger'}</Link>}
      />
      {registrationNotice && <div role="status" className="rounded-lg bg-emerald-50 p-3 text-xs text-emerald-800">{registrationNotice}<button type="button" className="ml-3 underline" onClick={() => setRegistrationNotice('')}>{zh ? '关闭' : 'Dismiss'}</button></div>}
      <div className="flex flex-shrink-0 flex-col gap-2 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3">
        <div className="grid grid-cols-1 items-end gap-2 md:grid-cols-2 xl:grid-cols-[minmax(160px,1fr)_minmax(180px,1.2fr)_minmax(380px,3fr)]">
        <label className="flex min-w-0 flex-col gap-1 text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]">
          {zh ? '站点' : 'Site'}
          <select aria-label={zh ? '站点筛选' : 'Filter by site'} value={filters.siteId} onChange={(event) => setFilters((current) => ({ ...current, siteId: event.target.value, vrfId: '', deviceId: '', page: 1 }))} className="h-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-[var(--ui-text-body)] text-[var(--ui-fg)]">
            <option value="">{zh ? '全部站点' : 'All sites'}</option>
            {sites.map((site) => <option key={site.id} value={site.id}>{site.name}</option>)}
          </select>
        </label>
        <label className="flex min-w-0 flex-col gap-1 text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]">
          {zh ? '来源设备' : 'Source device'}
          <select aria-label={zh ? '来源设备筛选' : 'Filter by source device'} value={filters.deviceId} onChange={(event) => updateFilter('deviceId', event.target.value)} className="h-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-[var(--ui-text-body)] text-[var(--ui-fg)]">
            <option value="">{zh ? '全部设备' : 'All devices'}</option>
            {devices.map((device) => <option key={device.id} value={device.id}>{device.label}</option>)}
          </select>
        </label>
        <form onSubmit={(event) => { event.preventDefault(); applySearch(); }} className="flex min-w-0 flex-wrap items-end gap-1.5 sm:flex-nowrap xl:self-end">
          <label className="relative min-w-[160px] flex-1">
            <span className="sr-only">{zh ? '搜索 IP、MAC 或设备' : 'Search IP, MAC, or device'}</span>
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-[var(--muted-text)]" />
            <input value={searchDraft} onChange={(event) => setSearchDraft(event.target.value)} placeholder={zh ? '搜索 IP、MAC、设备...' : 'Search IP, MAC, device...'} className="h-9 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] pl-9 pr-3 text-[var(--ui-text-body)] text-[var(--ui-fg)]" />
          </label>
          <button type="submit" className="h-9 shrink-0 rounded-lg bg-[var(--ui-accent)] px-3 text-[var(--ui-text-body)] font-semibold text-white">{zh ? '搜索' : 'Search'}</button>
          <button type="button" onClick={() => void loadList()} disabled={loading} className="h-9 shrink-0 rounded-lg border border-[var(--ui-border)] px-2.5 text-[var(--ui-text-body)] text-[var(--ui-fg-muted)] disabled:opacity-50">{zh ? '刷新' : 'Refresh'}</button>
          <button type="button" onClick={() => { setSearchDraft(''); setFilters(initialFilters); }} className="h-9 shrink-0 rounded-lg border border-[var(--ui-border)] px-2.5 text-[var(--ui-text-body)] text-[var(--ui-fg-muted)]">{zh ? '重置' : 'Reset'}</button>
        </form>
        </div>
        {filters.kind !== 'mac' && filters.networkScope === 'business_vlan' && (
          <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">
            {zh
              ? '这里只看已归入业务网段的 IP。找不到终端时，切回“全部采集结果”；网络归属尚未确认的记录也在那里。'
              : 'Only IPs in managed business networks are shown. Switch to All collected records to include hosts whose network is still unresolved.'}
          </p>
        )}
        <details className="group border-t border-[var(--ui-border)] pt-2">
          <summary className="flex w-fit cursor-pointer list-none items-center gap-2 text-[var(--ui-text-label)] font-semibold text-[var(--ui-fg-muted)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ui-accent)]">
            {zh ? '更多筛选' : 'More filters'}
            {advancedFilterCount > 0 && <span className="rounded-full bg-[var(--ui-accent)]/10 px-1.5 py-0.5 text-[var(--ui-text-caption)] text-[var(--ui-accent)]">{advancedFilterCount}</span>}
            <ChevronDown size={14} className="transition-transform group-open:rotate-180" />
          </summary>
          <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
            <label className="flex min-w-0 flex-col gap-1 text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]">
              {zh ? '查看内容' : 'Show'}
              <select aria-label={zh ? '查看内容筛选' : 'Filter by record type'} value={filters.kind} onChange={(event) => updateFilter('kind', event.target.value as DiscoveredEndpointFilters['kind'])} className="h-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-[var(--ui-text-body)] text-[var(--ui-fg)]">
                <option value="ip">{zh ? 'IP 记录' : 'IP records'}</option>
                <option value="mac">{zh ? '仅有 MAC' : 'MAC addresses only'}</option>
                <option value="all">{zh ? '全部记录' : 'All record types'}</option>
              </select>
            </label>
            <label className="flex min-w-0 flex-col gap-1 text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]">
              {zh ? '网段范围' : 'Network filter'}
              <select aria-label={zh ? '网段范围筛选' : 'Filter by network'} value={filters.kind === 'mac' ? 'all' : filters.networkScope} disabled={filters.kind === 'mac'} onChange={(event) => updateFilter('networkScope', event.target.value as DiscoveredEndpointFilters['networkScope'])} className="h-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-[var(--ui-text-body)] text-[var(--ui-fg)] disabled:opacity-60">
                <option value="business_vlan">{zh ? '仅已纳管业务网段' : 'Managed business networks only'}</option>
                <option value="all">{zh ? '全部采集结果' : 'All collected records'}</option>
              </select>
            </label>
            <label className="flex min-w-0 flex-col gap-1 text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]">
              {zh ? '终端类型' : 'Host type'}
              <select aria-label={zh ? '终端类型筛选' : 'Filter by host classification'} value={filters.endpointClass} onChange={(event) => updateFilter('endpointClass', event.target.value as DiscoveredEndpointFilters['endpointClass'])} className="h-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-[var(--ui-text-body)] text-[var(--ui-fg)]">
                <option value="all">{zh ? '终端和设备 IP' : 'Hosts and device IPs'}</option>
                <option value="terminal">{zh ? '仅终端 IP（默认）' : 'Host IPs only (default)'}</option>
                <option value="access_host">{zh ? '已定位接入口' : 'Access port located'}</option>
                <option value="candidate">{zh ? '接入口待定位' : 'Port not yet located'}</option>
                <option value="infrastructure">{zh ? '基础设施 IP' : 'Infrastructure IPs'}</option>
              </select>
            </label>
            <label className="flex min-w-0 flex-col gap-1 text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]">
              VRF
              <select aria-label={zh ? 'VRF筛选' : 'Filter by VRF'} value={filters.vrfId} onChange={(event) => updateFilter('vrfId', event.target.value)} className="h-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-[var(--ui-text-body)] text-[var(--ui-fg)]">
                <option value="">{zh ? '全部 VRF' : 'All VRFs'}</option>
                {vrfs.map((vrf) => <option key={vrf.id} value={vrf.id}>{vrf.id === '__unknown__' ? (zh ? '网络归属待确认' : 'Network assignment pending') : vrf.name}</option>)}
              </select>
            </label>
            <label className="flex min-w-0 flex-col gap-1 text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]">
              {zh ? '采集情况' : 'Collection condition'}
              <select aria-label={zh ? '采集情况筛选' : 'Filter by evidence status'} value={filters.evidenceStatus} onChange={(event) => updateScopeStatusFilter('evidenceStatus', event.target.value)} className="h-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-[var(--ui-text-body)] text-[var(--ui-fg)]">
                <option value="">{zh ? '全部状态' : 'All statuses'}</option>
                <option value="recent">{zh ? '最近采集' : 'Recent'}</option>
                <option value="stale">{zh ? '采集记录较旧' : 'Older collection data'}</option>
                <option value="scope_pending">{zh ? '网络归属待确认' : 'Network assignment pending'}</option>
                <option value="conflict">{zh ? 'IP/MAC 冲突' : 'IP/MAC conflict'}</option>
              </select>
            </label>
            <label className="flex min-w-0 flex-col gap-1 text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]">
              {zh ? 'IPAM 登记状态' : 'IPAM registration'}
              <select aria-label={zh ? '登记状态筛选' : 'Filter by registration'} value={filters.registrationStatus} onChange={(event) => updateScopeStatusFilter('registrationStatus', event.target.value)} className="h-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-[var(--ui-text-body)] text-[var(--ui-fg)]">
                <option value="">{zh ? '全部登记状态' : 'All registration states'}</option>
                <option value="registered">{zh ? '已登记' : 'Registered'}</option>
                <option value="unregistered">{zh ? '未登记' : 'Unregistered'}</option>
                <option value="scope_pending">{zh ? '网络归属待确认' : 'Network assignment pending'}</option>
              </select>
            </label>
          </div>
        </details>
      </div>
      {loadError && <div role="alert" className="flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2.5 text-[var(--ui-text-body)] text-rose-800"><AlertTriangle size={15} /> <span className="flex-1">{loadError}</span><button type="button" onClick={() => void loadList()} className="font-bold underline">{zh ? '重试' : 'Retry'}</button></div>}
      <DataTableFrame className="flex min-h-[280px] flex-1 flex-col">
        <div className="flex items-center justify-between border-b border-[var(--ui-border)] px-4 py-2.5 text-[var(--ui-text-body)]">
          <strong className="text-[var(--ui-fg)]">{zh ? '查询结果' : 'Results'} <span className="ml-1 tabular-nums text-[var(--ui-fg-muted)]">{total.toLocaleString()}</span></strong>
          <span className="inline-flex items-center gap-1 text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]"><Info size={12} />{zh ? '采集记录不代表当前在线' : 'Collection records do not indicate current online status'}</span>
        </div>
        <div className="min-h-0 flex-1 overflow-auto">
          {loading ? (
            <div className="flex h-full min-h-40 items-center justify-center gap-2 text-[var(--ui-text-body)] text-[var(--muted-text)]"><RefreshCw size={14} className="animate-spin" />{zh ? '正在加载采集记录…' : 'Loading existing discovery records…'}</div>
          ) : loadError && visibleRows.length === 0 ? (
            <div className="flex h-full min-h-40 items-center justify-center text-[var(--ui-text-body)] text-[var(--muted-text)]">{zh ? '无法显示列表，请修复错误后重试。' : 'The list is unavailable. Retry after resolving the error.'}</div>
          ) : isMobile ? (
            <div className="p-2.5">
              {visibleRows.length ? (
                <MobileCardList>
                  {visibleRows.map((item) => {
                    const scopeGuidance = (item.scope_status === 'scope_pending' || item.scope_status === 'conflict') ? getDiscoveryScopeGuidance(item, zh) : null;
                    return (
                      <MobileCard
                        key={item.id}
                        title={<span className="break-all font-mono">{item.ip || item.mac || '—'}</span>}
                        subtitle={item.ip && item.mac ? <span className="break-all font-mono">{item.mac}</span> : undefined}
                        badge={<span className="inline-flex rounded-full bg-[var(--ui-surface-muted)] px-2 py-0.5 text-[10px] font-semibold text-[var(--ui-fg)]">{getEndpointClassLabel(item.endpoint_class, zh)}</span>}
                        onClick={() => setSelected(item)}
                        actions={
                          <div className="flex items-center gap-1">
                            <ActionIconButton
                              icon={Eye}
                              label={zh ? (scopeGuidance ? '查看归属说明' : '查看详情') : (scopeGuidance ? 'View assignment explanation' : 'View details')}
                              onClick={() => setSelected(item)}
                            />
                            {canWrite && canRegisterEndpoint(item) && <ActionIconButton icon={Plus} label={zh ? '登记到 IPAM' : 'Register in IPAM'} onClick={() => setRegisterItem(item)} />}
                          </div>
                        }
                      >
                        {(item.site_name || (!item.vrf_context_inferred && item.vrf_name) || item.vlan) && (
                          <MobileCardField label={zh ? '网络位置' : 'Location'} value={[item.site_name, !item.vrf_context_inferred ? item.vrf_name : '', item.vlan ? `VLAN ${item.vlan}` : ''].filter(Boolean).join(' · ')} />
                        )}
                        <MobileCardField label={zh ? '采集来源' : 'Source'} value={getDiscoveryObservationSourceLabel(item.observation_source, item.source_type, zh)} />
                        {(item.switch_port || getDiscoveryPathLabel(item, zh)) && (
                          <MobileCardField label={zh ? '接入接口' : 'Port / path'} value={[item.switch_port, getDiscoveryPathLabel(item, zh)].filter(Boolean).join(' · ')} />
                        )}
                        {item.registration_status && item.registration_status !== 'scope_pending' && (
                          <MobileCardField label={zh ? 'IPAM 台账' : 'Ledger'} value={getDiscoveryRegistrationLabel(item.registration_status, zh)} />
                        )}
                        {item.observed_at && (
                          <MobileCardField label={zh ? '最近采集' : 'Collected'} value={<span className="tabular-nums">{formatObservedCompact(item.observed_at)}</span>} />
                        )}
                        {scopeGuidance && (
                          <div className={`rounded-lg px-2 py-1.5 text-[11px] ${item.scope_status === 'conflict' ? 'bg-rose-50 text-rose-700' : 'bg-amber-50 text-amber-800'}`}>
                            {scopeGuidance.title}{' '}
                            <Link
                              className="font-semibold text-[var(--ui-accent)] hover:underline"
                              to={item.scope_status === 'conflict' ? '/ipam/prefixes' : (item.source_device_id ? `/ipam/routing-contexts?device_id=${encodeURIComponent(item.source_device_id)}` : '/ipam/routing-contexts')}
                            >
                              {zh ? (item.scope_status === 'conflict' ? '核对网段' : '核对设备归属') : (item.scope_status === 'conflict' ? 'Review prefix' : 'Review device scope')}
                            </Link>
                          </div>
                        )}
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              ) : (
                <div className="py-12 text-center text-[var(--ui-text-body)] text-[var(--ui-fg-muted)]">{zh ? '没有符合条件的记录，请调整筛选或重置。' : 'No discovery records match the current filters. Clear or change the filters.'}</div>
              )}
            </div>
          ) : (
            <DataTable className="min-w-[1080px] text-[var(--ui-text-body)] text-left [&_td]:align-top [&_td]:leading-relaxed" exportConfig={{ filename: 'ipam-discovered-endpoints', exportData: exportAll, language: zh ? 'zh' : 'en', disabled: loading || visibleRows.length === 0 }}>
              <thead><tr>
                <th>IP</th>
                <th>MAC</th>
                <th>{zh ? '终端类型' : 'Host type'}</th>
                <th>{zh ? '网络位置' : 'Network location'}</th>
                <th>{zh ? '采集来源' : 'Collection source'}</th>
                <th>{zh ? 'IPAM 台账' : 'IPAM ledger'}</th>
                <th>{zh ? '接入接口 / 路径' : 'Access port / path'}</th>
                <th>{zh ? '最近采集时间' : 'Last collected'}</th>
                <TableActionHeader>{zh ? '操作' : 'Actions'}</TableActionHeader>
              </tr></thead>
              <tbody>
                {visibleRows.length ? visibleRows.map((item) => (
                  <tr key={item.id}>
                    <td className="font-mono font-medium">{item.ip || ''}</td>
                    <td className="font-mono">{item.mac || ''}</td>
                    <td className="font-medium">{getEndpointClassLabel(item.endpoint_class, zh)}</td>
                    <td>
                      {item.site_name && <div>{item.site_name}</div>}
                      <div className="text-[var(--ui-text-label)] text-[var(--ui-fg-muted)]">
                        {!item.vrf_context_inferred && item.vrf_name && <span>{item.vrf_name}</span>}
                        {!item.vrf_context_inferred && item.vrf_name && item.vlan && <span> · </span>}
                        {item.vlan && <span>VLAN {item.vlan}</span>}
                      </div>
                    </td>
                    <td>
                      <div>{getDiscoveryObservationSourceLabel(item.observation_source, item.source_type, zh)}</div>
                      {(item.source_device_names?.length || item.source_device_name || item.switch_name) && <div className="text-[var(--ui-text-label)] text-[var(--ui-fg-muted)]">{item.source_device_names?.join('、') || item.source_device_name || item.switch_name}</div>}
                    </td>
                    <td>
                      {item.registration_status && item.registration_status !== 'scope_pending' && <div>{getDiscoveryRegistrationLabel(item.registration_status, zh)}</div>}
                      {(item.scope_status === 'scope_pending' || item.scope_status === 'conflict') && (
                        <div
                          className={item.scope_status === 'conflict' ? 'text-[var(--ui-text-caption)] text-rose-700' : 'text-[var(--ui-text-caption)] text-amber-700'}
                          title={getDiscoveryScopeGuidance(item, zh)?.explanation}
                        >
                          {getDiscoveryScopeGuidance(item, zh)?.title}{' '}
                          <Link
                            className="text-[var(--ui-accent)] hover:underline"
                            to={item.scope_status === 'conflict' ? '/ipam/prefixes' : (item.source_device_id ? `/ipam/routing-contexts?device_id=${encodeURIComponent(item.source_device_id)}` : '/ipam/routing-contexts')}
                          >
                            {zh ? (item.scope_status === 'conflict' ? '核对网段' : '核对设备归属') : (item.scope_status === 'conflict' ? 'Review prefix' : 'Review device scope')}
                          </Link>
                        </div>
                      )}
                      {item.hostname?.trim() && <div className="text-[var(--ui-text-label)] text-[var(--ui-fg-muted)]">{item.hostname.trim()}</div>}
                      {item.subnet_prefix && <div className="font-mono text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{item.subnet_prefix}</div>}
                    </td>
                    <td>
                      <div>{item.switch_port || ''}{item.path_ambiguity && <span className="ml-1 rounded bg-amber-100 px-1 text-[var(--ui-text-label)] text-amber-800" title={item.path_ambiguity_reason}>{zh ? '路径歧义' : 'Path ambiguous'}</span>}</div>
                      {getDiscoveryPathLabel(item, zh) && <div className="text-[var(--ui-text-label)] text-[var(--ui-fg-muted)]" title={item.path_evidence || undefined}>{getDiscoveryPathLabel(item, zh)}</div>}
                    </td>
                    <td title={item.observed_at ? formatObserved(item.observed_at) : undefined} className="tabular-nums">{item.observed_at ? formatObservedCompact(item.observed_at) : ''}</td>
                    <TableActionCell>
                      <div className="flex justify-end gap-1">
                        <ActionIconButton
                          icon={Eye}
                          label={zh ? (item.scope_status === 'scope_pending' || item.scope_status === 'conflict' ? '查看归属说明' : '查看详情') : (item.scope_status === 'scope_pending' || item.scope_status === 'conflict' ? 'View assignment explanation' : 'View details')}
                          onClick={() => setSelected(item)}
                        />
                        {canWrite && canRegisterEndpoint(item) && <ActionIconButton icon={Plus} label={zh ? '登记到 IPAM' : 'Register in IPAM'} onClick={() => setRegisterItem(item)} />}
                      </div>
                    </TableActionCell>
                  </tr>
                )) : (
                  <tr><td colSpan={9} className="py-12 text-center text-[var(--ui-text-body)] text-[var(--ui-fg-muted)]">{zh ? '没有符合条件的记录，请调整筛选或重置。' : 'No discovery records match the current filters. Clear or change the filters.'}</td></tr>
                )}
              </tbody>
            </DataTable>
          )}
        </div>
        {(total > filters.pageSize || filters.page > 1) && <Pagination currentPage={filters.page} totalItems={total} itemsPerPage={filters.pageSize} onPageChange={(page) => setFilters((current) => ({ ...current, page }))} onItemsPerPageChange={(pageSize) => setFilters((current) => ({ ...current, page: 1, pageSize }))} language={language} />}
      </DataTableFrame>
      {registerItem && <EndpointRegistrationDialog key={registerItem.id} item={registerItem} zh={zh} onClose={() => setRegisterItem(null)} onRegistered={() => {
        setRegistrationNotice(zh ? `已登记 IP ${registerItem.ip}，可在 IPAM 台账补充用途、设备和接口。` : `Registered ${registerItem.ip}. Edit its purpose, device, and interface in the IPAM ledger.`);
        setRegisterItem(null);
        void loadList();
      }} />}
      {selected && (
        <div className="fixed inset-0 z-[80] flex items-center justify-center bg-black/45 p-3" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setSelected(null); }}>
          <section role="dialog" aria-modal="true" aria-labelledby="endpoint-detail-title" className="flex max-h-[92dvh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-[var(--ui-border)] bg-[var(--ui-surface)] shadow-2xl">
            <header className="flex items-start justify-between gap-3 border-b border-[var(--ui-border)] px-4 py-3.5 sm:px-5 sm:py-4">
              <div><h2 id="endpoint-detail-title" className="text-base font-bold text-[var(--ui-fg)]">{zh ? '终端详情' : 'Endpoint details'}</h2></div>
              <button type="button" aria-label={zh ? '关闭详情' : 'Close detail'} onClick={() => setSelected(null)} className="flex min-h-[44px] min-w-[44px] items-center justify-center rounded-lg text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface-muted)] md:min-h-0 md:min-w-0 md:p-2"><X size={16} /></button>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto px-4 pt-4 pb-[calc(1rem+var(--safe-bottom))] sm:p-5">
              {detailLoading && <div className="flex items-center gap-2 py-6 text-[var(--ui-text-body)] text-[var(--ui-fg-muted)]"><RefreshCw size={14} className="animate-spin" />{zh ? '正在加载证据…' : 'Loading evidence…'}</div>}
              {detailError && <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-[var(--ui-text-body)] text-rose-800">{detailError}</div>}
              {detail && (
                <>
                  {detailScopeGuidance && (
                    <div
                      role="note"
                      className={`mb-4 rounded-xl border p-4 ${detailScopeGuidance.kind === 'conflict' ? 'border-rose-200 bg-rose-50 text-rose-900' : 'border-amber-200 bg-amber-50 text-amber-900'}`}
                    >
                      <div className="flex items-start gap-2">
                        <Info size={16} className="mt-0.5 shrink-0" />
                        <div>
                          <strong>{detailScopeGuidance.title}</strong>
                          <p className="mt-1">{detailScopeGuidance.explanation}</p>
                          <p className="mt-1">{detailScopeGuidance.nextStep}</p>
                          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-semibold">
                            <Link
                              className="underline"
                              to={detail.source_device_id || selected?.source_device_id
                                ? `/ipam/routing-contexts?device_id=${encodeURIComponent(detail.source_device_id || selected?.source_device_id || '')}`
                                : '/ipam/routing-contexts'}
                            >
                              {zh ? '设备 VRF 映射' : 'Device VRF mapping'}
                            </Link>
                            <Link className="underline" to="/ipam/prefixes"> {zh ? 'IPAM 网段归属' : 'IPAM prefix assignment'} </Link>
                          </div>
                        </div>
                      </div>
                    </div>
                  )}
                  <dl className="grid grid-cols-1 gap-4 text-[var(--ui-text-body)] sm:grid-cols-2">
                    {[
                      ['IP', detail.ip || ''],
                      ['MAC', detail.mac || ''],
                      [zh ? '终端类型' : 'Host type', getEndpointClassLabel(detail.endpoint_class, zh)],
                      [zh ? '说明' : 'Notes', getEndpointClassReason(detail.endpoint_class_reason, zh)],
                      ['VLAN', detail.vlan || ''],
                      [zh ? '站点' : 'Site', detail.site_name || ''],
                      [zh ? '来源设备' : 'Source device', detail.source_device_names?.join('、') || detail.source_device_name || ''],
                      [zh ? '关联交换机' : 'Related switch', detail.switch_name || ''],
                      [zh ? '接入接口' : 'Access port', detail.switch_port || ''],
                      [zh ? '接入路径' : 'Access path', getDiscoveryPathLabel(detail, zh)],
                      [zh ? '网络归属' : 'Network assignment', detail.scope_status === 'resolved' ? (zh ? '已确认' : 'Confirmed') : detail.scope_status === 'scope_pending' ? (zh ? '网络归属待确认' : 'Network assignment pending') : detail.scope_status === 'conflict' ? (zh ? '归属信息不一致' : 'Assignment mismatch') : (zh ? '待核实' : 'Needs review')],
                      [zh ? '来源' : 'Source', getDiscoveryObservationSourceLabel(detail.observation_source, detail.source_type, zh)],
                      ...(detail.generation !== undefined ? [[zh ? '当前数据批次' : 'Current successful generation', String(detail.generation)]] : []),
                      ...(detail.last_success_generation !== undefined ? [[zh ? '上次成功批次' : 'Last successful generation', String(detail.last_success_generation)]] : []),
                      ...(detail.latest_attempt_generation !== undefined ? [[zh ? '最近采集批次' : 'Latest attempt generation', String(detail.latest_attempt_generation)]] : []),
                      ...(detail.collection_status ? [[zh ? '最新采集状态' : 'Latest collection status', getDiscoveryCollectionStatusLabel(detail.collection_status, zh)]] : []),
                      ...(detail.last_success_at ? [[zh ? '最近成功时间' : 'Last successful collection', formatObserved(detail.last_success_at)]] : []),
                      [zh ? '最近采集时间' : 'Last collected', detail.observed_at ? formatObserved(detail.observed_at) : ''],
                    ].map(([label, value]) => (
                      <div key={label}><dt className="text-[var(--ui-text-label)] text-[var(--ui-fg-muted)]">{label}</dt><dd className="mt-1 break-words font-medium">{value}</dd></div>
                    ))}
                  </dl>
                </>
              )}
            </div>
          </section>
        </div>
      )}
    </div>
  );
};

export default DiscoveredEndpointsTab;

