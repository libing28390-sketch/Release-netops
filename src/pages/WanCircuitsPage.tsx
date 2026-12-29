import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Cable, Pencil, Plus, RefreshCw, Search, Trash2, X } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import PageHero from '../components/PageHero';
import Pagination from '../components/Pagination';
import { ActionButton } from '../components/ui/ActionIconButton';
import { FormDialogShell } from '../components/ui/FormLayout';
import { useEscapeClose } from '../hooks/useEscapeClose';
import { sectionToolbarClass } from '../components/shared';
import { useCoreApp } from '../contexts/AppDomainContext';
import type { WanCircuitDetailResponse, WanCircuitFormPayload, WanCircuitHistoryResponse, WanCircuitItem, WanCircuitListResponse, WanCircuitOptionQuery, WanCircuitOptions, WanCircuitSlaPolicyPayload, WanCircuitSlaResponse, WanProbeHistoryPoint, WanProbeHistorySource } from '../types/wan-circuits';
import type { WanBusinessPurpose, WanServiceType } from '../types/wan';
import { WanCircuitTable } from '../components/wan-circuits/WanCircuitTable';
import { WanCircuitDetail } from '../components/wan-circuits/WanCircuitDetail';
import { WanCircuitEvidence } from '../components/wan-circuits/WanCircuitEvidence';
import { WanCircuitForm } from '../components/wan-circuits/WanCircuitForm';
import { WanProbeBindingsPanel } from '../components/wan-circuits/WanProbeBindingsPanel';
import { WanServiceOverviewPanel } from '../components/wan-circuits/WanServiceOverviewPanel';
import { EmptyState, ErrorState, ForbiddenState, LoadingState } from '../components/wan-circuits/WanCircuitStates';

const DEFAULT_OPTIONS: WanCircuitOptions = { devices: [], interfaces: [], sites: [] };
const pageSizeOptions = [10, 20, 50, 100];
const LIST_FILTER_DEBOUNCE_MS = 180;
const WAN_REFRESH_MS = 60_000;
const serviceTypeFilters: WanServiceType[] = ['dia', 'broadband', 'mpls_l3vpn', 'mpls_l2vpn', 'ethernet_private', 'cloud_private', 'dark_fiber', 'other', 'unknown'];
const businessPurposeFilters: WanBusinessPurpose[] = ['internet_access', 'branch_interconnect', 'dc_interconnect', 'cloud_interconnect', 'other', 'unknown'];
const evidenceFilters = [
  { key: 'health_status', label: ['线路状态', 'Circuit status'], options: [['healthy', '接口侧正常', 'Interfaces healthy'], ['unavailable', '不可用', 'Unavailable'], ['unknown', '未知', 'Unknown']] },
  { key: 'monitoring_mode', label: ['监控模式', 'Monitoring mode'], options: [['dual_endpoint', '双端纳管', 'Dual endpoint'], ['single_endpoint', '单端纳管', 'Single endpoint'], ['probe_only', '基础探测', 'Probe only']] },
  { key: 'endpoint_coverage', label: ['SNMP 采样覆盖', 'SNMP sample coverage'], options: [['full', '纳管端均有新鲜样本', 'All managed endpoints fresh'], ['partial', '部分纳管端有新鲜样本', 'Some managed endpoints fresh'], ['none', '无新鲜样本', 'No fresh samples']] },
] as const;

const serviceTypeLabel = (value: WanServiceType, zh: boolean) => ({
  dia: zh ? '互联网专线' : 'DIA',
  broadband: zh ? '宽带' : 'Broadband',
  mpls_l3vpn: 'MPLS L3VPN',
  mpls_l2vpn: 'MPLS L2VPN',
  ethernet_private: zh ? '以太网专线' : 'Private Ethernet',
  cloud_private: zh ? '云专线' : 'Cloud private link',
  dark_fiber: zh ? '裸光纤' : 'Dark fiber',
  other: zh ? '其他' : 'Other',
  unknown: zh ? '待确认' : 'Unknown',
})[value];

const businessPurposeLabel = (value: WanBusinessPurpose, zh: boolean) => ({
  internet_access: zh ? '互联网接入' : 'Internet access',
  branch_interconnect: zh ? '分支互联' : 'Branch interconnect',
  dc_interconnect: zh ? '数据中心互联' : 'Data center interconnect',
  cloud_interconnect: zh ? '云互联' : 'Cloud interconnect',
  other: zh ? '其他' : 'Other',
  unknown: zh ? '待确认' : 'Unknown',
})[value];

const authHeaders = (json = false): Record<string, string> => {
  const token = localStorage.getItem('netops_token');
  return { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(json ? { 'Content-Type': 'application/json' } : {}) };
};

const errorText = (value: unknown): string => {
  if (typeof value === 'string') return value.trim();
  if (Array.isArray(value)) return value.map(errorText).filter(Boolean).join(' · ');
  if (!value || typeof value !== 'object') return '';
  const entry = value as { message?: unknown; msg?: unknown; loc?: unknown };
  const message = errorText(entry.message) || errorText(entry.msg);
  const field = Array.isArray(entry.loc) ? entry.loc.slice(1).join('.') : '';
  return message && field ? `${field}: ${message}` : message;
};

const responseError = async (response: Response, fallback: string) => {
  let detail = '';
  try {
    const body = await response.json() as { detail?: unknown; message?: unknown } | null;
    detail = errorText(body?.detail) || errorText(body?.message);
  } catch { /* non-json error */ }
  const error = new Error(detail || `${fallback} (HTTP ${response.status})`);
  (error as Error & { status?: number }).status = response.status;
  return error;
};

const isForbidden = (error: unknown) => (error as Error & { status?: number })?.status === 403;

export const WanCircuitsPage: React.FC = () => {
  const { language, showToast, currentUser } = useCoreApp();
  const canEditWan = currentUser.role === 'Administrator' || currentUser.role === 'Operator';
  const location = useLocation();
  const navigate = useNavigate();
  const zh = language === 'zh';
  const [items, setItems] = useState<WanCircuitItem[]>([]);
  const [total, setTotal] = useState(0);
  const [summary, setSummary] = useState<Record<string, number | string | null>>({});
  const [options, setOptions] = useState<WanCircuitOptions>(DEFAULT_OPTIONS);
  const [optionsError, setOptionsError] = useState('');
  const [optionsLoading, setOptionsLoading] = useState(true);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [keyword, setKeyword] = useState('');
  const [siteId, setSiteId] = useState('');
  const [serviceType, setServiceType] = useState<WanServiceType | ''>('');
  const [businessPurpose, setBusinessPurpose] = useState<WanBusinessPurpose | ''>('');
  const [provider, setProvider] = useState('');
  const [evidenceFilterValues, setEvidenceFilterValues] = useState({ health_status: '', monitoring_mode: '', endpoint_coverage: '' });
  const [appliedKeyword, setAppliedKeyword] = useState('');
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState('');
  const [forbidden, setForbidden] = useState(false);
  const detailDialogRef = useRef<HTMLDivElement>(null);
  const [detail, setDetail] = useState<WanCircuitItem | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailRefreshing, setDetailRefreshing] = useState(false);
  const [detailReloadToken, setDetailReloadToken] = useState(0);
  const detailRequestId = useRef('');
  const [detailError, setDetailError] = useState('');
  const [detailForbidden, setDetailForbidden] = useState(false);
  const [history, setHistory] = useState<WanCircuitHistoryResponse | null>(null);
  const [historyMinutes, setHistoryMinutes] = useState(60);
  const [sla, setSla] = useState<WanCircuitSlaResponse | null>(null);
  const [historyError, setHistoryError] = useState('');
  const [slaError, setSlaError] = useState('');
  const [formItem, setFormItem] = useState<WanCircuitItem | null | undefined>(undefined);
  const [deleteItem, setDeleteItem] = useState<WanCircuitItem | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [saving, setSaving] = useState(false);
  const [savingSlaPolicy, setSavingSlaPolicy] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);
  const [viewMode, setViewMode] = useState<'circuits' | 'services'>(() => (
    location.pathname === '/monitor/circuits' && new URLSearchParams(location.search).get('view') === 'services'
      ? 'services'
      : 'circuits'
  ));
  const selectedId = useMemo(() => {
    const match = location.pathname.match(/^\/monitor\/circuits\/([^/]+)$/);
    return match ? decodeURIComponent(match[1]) : '';
  }, [location.pathname]);
  const evidenceSelection = new URLSearchParams(location.search).get('evidence');
  const loadProbeHistory = useCallback(async (source: WanProbeHistorySource, id: string, minutes: number, signal: AbortSignal) => {
    const query = new URLSearchParams({ source, series_id: id, history_minutes: String(minutes) });
    const url = `/api/monitoring/wan-links/${encodeURIComponent(selectedId)}/probe-history?${query}`;
    const response = await fetch(url, { headers: authHeaders(), signal });
    if (!response.ok) throw await responseError(response, zh ? '质量历史加载失败' : 'Probe history failed to load');
    return (await response.json() as { points: WanProbeHistoryPoint[] }).points;
  }, [selectedId, zh]);
  const loadOptions = useCallback(async (signal: AbortSignal) => {
    setOptionsLoading(true);
    setOptionsError('');
    const response = await fetch('/api/monitoring/wan-options?mode=sites', { headers: authHeaders(), signal });
    if (!response.ok) throw await responseError(response, zh ? '线路选项加载失败' : 'Circuit options failed to load');
    const body = await response.json() as WanCircuitOptions;
    if (signal.aborted) return;
    if (!Array.isArray(body?.sites)) throw new Error(zh ? '站点选项响应格式无效' : 'Invalid site options response');
    setOptions(body);
    setOptionsLoading(false);
  }, [zh]);
  const loadCandidateOptions = useCallback(async (query: WanCircuitOptionQuery, signal?: AbortSignal) => {
    const params = new URLSearchParams({ mode: query.mode });
    if ('site_id' in query && query.site_id) params.set('site_id', query.site_id);
    if ('device_id' in query && query.device_id) params.set('device_id', query.device_id);
    if ('page' in query) params.set('page', String(query.page));
    if ('page_size' in query) params.set('page_size', String(query.page_size));
    if ('keyword' in query && query.keyword) params.set('keyword', query.keyword);
    if (query.mode === 'devices') {
      params.set('service_type', query.service_type);
      params.set('recommended_only', String(query.recommended_only));
    }
    const response = await fetch(`/api/monitoring/wan-options?${params.toString()}`, { headers: authHeaders(), signal });
    if (!response.ok) throw await responseError(response, zh ? '设备或接口候选加载失败' : 'Device or interface options failed to load');
    return await response.json() as WanCircuitOptions;
  }, [zh]);
  useEffect(() => {
    if (selectedId) {
      setViewMode('circuits');
      return;
    }
    setViewMode(new URLSearchParams(location.search).get('view') === 'services' ? 'services' : 'circuits');
  }, [location.search, selectedId]);
  useEffect(() => {
    const controller = new AbortController();
    void loadOptions(controller.signal).catch((error: unknown) => {
      if (controller.signal.aborted) return;
      setOptionsLoading(false);
      setOptionsError(isForbidden(error)
        ? (zh ? '当前账号无权读取站点候选。' : 'Your account cannot read site options.')
        : error instanceof Error ? error.message : (zh ? '线路选项加载失败' : 'Circuit options failed to load'));
    });
    return () => controller.abort();
  }, [loadOptions, reloadToken, zh]);
  const loadList = useCallback(async (signal: AbortSignal, background: boolean) => {
    if (!background) {
      setListLoading(true); setListError(''); setForbidden(false);
    }
    const query = new URLSearchParams({ page: String(page), page_size: String(Math.min(100, Math.max(10, pageSize))) });
    if (appliedKeyword.trim()) query.set('keyword', appliedKeyword.trim());
    if (siteId) query.set('site_id', siteId);
    if (serviceType) query.set('service_type', serviceType);
    if (businessPurpose) query.set('business_purpose', businessPurpose);
    if (provider.trim()) query.set('provider', provider.trim());
    for (const { key } of evidenceFilters) {
      if (evidenceFilterValues[key]) query.set(key, evidenceFilterValues[key]);
    }
    const response = await fetch(`/api/monitoring/wan-links?${query.toString()}`, { headers: authHeaders(), signal });
    if (!response.ok) throw await responseError(response, zh ? '专线列表加载失败' : 'Circuit list failed to load');
    const body = await response.json() as WanCircuitListResponse;
    if (signal.aborted) return;
    if (!Array.isArray(body?.items) || !Number.isSafeInteger(body.total) || body.total < 0) {
      throw new Error(zh ? '专线列表响应格式无效' : 'Invalid circuit list response');
    }
    const lastPage = Math.max(1, Math.ceil(body.total / pageSize));
    if (page > lastPage) { setPage(lastPage); return; }
    setItems(body.items); setTotal(body.total); setSummary(body.summary || {});
    setListError(''); setForbidden(false);
    setListLoading(false);
  }, [appliedKeyword, businessPurpose, evidenceFilterValues, page, pageSize, provider, serviceType, siteId, zh]);
  useEffect(() => {
    const controller = new AbortController();
    let loading = false;
    setListLoading(true); setListError(''); setForbidden(false);
    const read = async (background: boolean) => {
      if (loading || controller.signal.aborted) return;
      loading = true;
      try {
        await loadList(controller.signal, background);
      } catch (error) {
        if (controller.signal.aborted) return;
        setListLoading(false);
        if (isForbidden(error)) { setItems([]); setSummary({}); setTotal(0); setForbidden(true); }
        else setListError(error instanceof Error ? error.message : (zh ? '专线列表加载失败' : 'Circuit list failed to load'));
      } finally {
        loading = false;
      }
    };
    const timer = window.setTimeout(() => { void read(false); }, LIST_FILTER_DEBOUNCE_MS);
    const poller = window.setInterval(() => { if (!document.hidden && viewMode === 'circuits') void read(true); }, WAN_REFRESH_MS);
    return () => { window.clearTimeout(timer); window.clearInterval(poller); controller.abort(); };
  }, [loadList, reloadToken, viewMode, zh]);
  useEffect(() => {
    if (!selectedId) {
      detailRequestId.current = '';
      return;
    }
    const controller = new AbortController();
    let refreshing = false;
    const switching = detailRequestId.current !== selectedId;
    detailRequestId.current = selectedId;
    if (switching) {
      setDetail(null);
      setHistory(null);
      setSla(null);
    }
    setDetailLoading(switching);
    setDetailRefreshing(true);
    setDetailError(''); setDetailForbidden(false); setHistoryError(''); setSlaError('');
    const endpoint = `/api/monitoring/wan-links/${encodeURIComponent(selectedId)}`;
    const read = async <T,>(suffix: string, fallback: string): Promise<T> => {
      const response = await fetch(endpoint + suffix, { headers: authHeaders(), signal: controller.signal });
      if (!response.ok) throw await responseError(response, fallback);
      return await response.json() as T;
    };
    const loadDetail = async () => {
      if (refreshing || controller.signal.aborted) return;
      refreshing = true;
      setDetailRefreshing(true);
      const related = Promise.allSettled([
        read<WanCircuitHistoryResponse>(`/history?history_minutes=${historyMinutes}`, zh ? '历史数据不可用' : 'History unavailable'),
        read<WanCircuitSlaResponse>('/sla?window=24h', zh ? 'SLA 覆盖数据不可用' : 'SLA coverage is unavailable'),
      ]);
      try {
        const body = await read<WanCircuitDetailResponse>('', zh ? '线路详情加载失败' : 'Circuit details failed to load');
        if (controller.signal.aborted) return;
        setDetail(body.item);
        setDetailLoading(false);
      } catch (error) {
        if (controller.signal.aborted) return;
        setDetailLoading(false);
        setDetailRefreshing(false);
        if (isForbidden(error) || (error as { status?: number })?.status === 404) {
          setDetail(null); setHistory(null); setSla(null); setDetailForbidden(true);
        } else {
          setDetailError(errorText(error) || (zh ? '线路详情加载失败' : 'Circuit details failed to load'));
        }
        await related;
        refreshing = false;
        return;
      }
      const [historyResult, slaResult] = await related;
      if (controller.signal.aborted) return;
      setDetailRefreshing(false);
      refreshing = false;
      setDetailError('');
      setDetailForbidden(false);
      if (historyResult.status === 'fulfilled') {
        setHistory(historyResult.value);
        setHistoryError('');
      }
      else {
        if (isForbidden(historyResult.reason)) setHistory(null);
        setHistoryError(errorText(historyResult.reason) || (zh ? '历史数据不可用' : 'History unavailable'));
      }
      if (slaResult.status === 'fulfilled') {
        setSla(slaResult.value);
        setSlaError('');
      }
      else {
        if (isForbidden(slaResult.reason)) setSla(null);
        setSlaError(errorText(slaResult.reason) || (zh ? 'SLA 覆盖数据不可用' : 'SLA coverage is unavailable'));
      }
    };
    void loadDetail();
    const timer = window.setInterval(() => { if (!document.hidden) void loadDetail(); }, WAN_REFRESH_MS);
    return () => { window.clearInterval(timer); controller.abort(); };
  }, [detailReloadToken, historyMinutes, selectedId, zh]);
  const selectedListItem = useMemo(() => items.find((item) => item.id === selectedId) || null, [items, selectedId]);
  const triggerReload = () => setReloadToken((value) => value + 1);
  const refreshDetail = () => setDetailReloadToken((value) => value + 1);
  const applySearch = (event: React.FormEvent) => { event.preventDefault(); setPage(1); setAppliedKeyword(keyword); };
  const selectCircuit = (item: WanCircuitItem) => navigate(`/monitor/circuits/${encodeURIComponent(item.id)}`);
  const closeCircuitDetail = useCallback(() => { navigate('/monitor/circuits'); }, [navigate]);
  const closeDelete = useCallback(() => { if (!deleting) setDeleteItem(null); }, [deleting]);
  useEscapeClose(Boolean(deleteItem) && !deleting, closeDelete);
  useEffect(() => {
    if (!selectedId || formItem !== undefined || deleteItem) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const previousOverflow = document.body.style.overflow;
    const focusDialog = window.requestAnimationFrame(() => detailDialogRef.current?.focus());
    document.body.style.overflow = 'hidden';
    const handleDialogKeys = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeCircuitDetail();
        return;
      }
      if (event.key !== 'Tab') return;
      const focusable = detailDialogRef.current?.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      if (!focusable?.length) {
        event.preventDefault();
        detailDialogRef.current?.focus();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', handleDialogKeys);
    return () => {
      window.cancelAnimationFrame(focusDialog);
      document.removeEventListener('keydown', handleDialogKeys);
      document.body.style.overflow = previousOverflow;
      if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true });
    };
  }, [closeCircuitDetail, deleteItem, formItem, selectedId]);
  const openEdit = (item: WanCircuitItem) => { if (canEditWan) setFormItem(item); };
  const openDelete = (item: WanCircuitItem) => { if (!canEditWan) return; setDeleteError(''); setDeleteItem(item); };
  const openCreate = () => { if (canEditWan) setFormItem(null); };
  const changeView = (next: 'circuits' | 'services') => {
    setFormItem(undefined);
    setViewMode(next);
    const search = next === 'services' ? '?view=services' : '';
    const target = `/monitor/circuits${search}`;
    if (`${location.pathname}${location.search}` !== target) navigate(target);
  };
  const refreshDeviceInterfaces = useCallback(async (deviceId: string, action: 'create' | 'update') => {
    const query = new URLSearchParams({ action });
    const response = await fetch(
      `/api/monitoring/wan-options/devices/${encodeURIComponent(deviceId)}/interfaces/refresh?${query.toString()}`,
      { method: 'POST', headers: authHeaders() },
    );
    if (!response.ok) throw await responseError(response, zh ? '自动读取设备端口失败' : 'Failed to refresh device ports');
    const body = await response.json() as { interfaces?: WanCircuitOptions['interfaces'] };
    const refreshedInterfaces = Array.isArray(body.interfaces) ? body.interfaces : [];
    setOptions((current) => ({ ...current, interfaces: [ ...current.interfaces.filter((entry) => entry.device_id !== deviceId), ...refreshedInterfaces, ], }));
  }, [zh]);
  const saveCircuit = async (payload: WanCircuitFormPayload) => {
    if (!canEditWan) return;
    setSaving(true);
    try {
      const id = typeof payload.id === 'string' ? payload.id : '';
      const response = await fetch(id ? `/api/monitoring/wan-links/${encodeURIComponent(id)}` : '/api/monitoring/wan-links', { method: id ? 'PATCH' : 'POST', headers: authHeaders(true), body: JSON.stringify(payload) });
      if (!response.ok) throw await responseError(response, zh ? '线路保存失败' : 'Circuit save failed');
      const body = await response.json() as { item?: WanCircuitItem };
      const savedId = id || body.item?.id || '';
      setFormItem(undefined); showToast(zh ? '线路已保存' : 'Circuit saved', 'success'); triggerReload();
      if (savedId === selectedId) refreshDetail();
      else if (savedId) navigate(`/monitor/circuits/${encodeURIComponent(savedId)}`);
    } catch (error) { showToast(error instanceof Error ? error.message : (zh ? '线路保存失败' : 'Circuit save failed'), 'error'); } finally { setSaving(false); }
  };
  const deleteCircuit = async () => {
    if (!deleteItem || !canEditWan || deleting) return;
    setDeleting(true);
    setDeleteError('');
    try {
      const response = await fetch(`/api/monitoring/wan-links/${encodeURIComponent(deleteItem.id)}`, { method: 'DELETE', headers: authHeaders() });
      if (!response.ok) throw await responseError(response, zh ? '线路删除失败' : 'Circuit deletion failed');
      if (selectedId === deleteItem.id) closeCircuitDetail();
      if (items.some((item) => item.id === deleteItem.id)) setPage((current) => Math.min(current, Math.max(1, Math.ceil((total - 1) / pageSize))));
      setDeleteItem(null);
      triggerReload();
      showToast(zh ? '线路已删除，历史记录已保留' : 'Circuit removed and history retained', 'success');
    } catch (error) {
      setDeleteError(error instanceof Error ? error.message : (zh ? '线路删除失败' : 'Circuit deletion failed'));
    } finally {
      setDeleting(false);
    }
  };
  const saveSlaPolicy = async (payload: WanCircuitSlaPolicyPayload) => {
    if (!canEditWan || !selectedId) return;
    setSavingSlaPolicy(true);
    try {
      const response = await fetch(`/api/monitoring/wan-links/${encodeURIComponent(selectedId)}/sla-policy`, { method: 'PUT', headers: authHeaders(true), body: JSON.stringify(payload) });
      if (!response.ok) throw await responseError(response, zh ? 'SLA 策略保存失败' : 'SLA policy save failed');
      showToast(zh ? 'SLA 策略已保存；达标状态仍以采样证据为准' : 'SLA policy saved; pass status still depends on sampling evidence', 'success');
      refreshDetail();
    } catch (error) {
      showToast(error instanceof Error ? error.message : (zh ? 'SLA 策略保存失败' : 'SLA policy save failed'), 'error');
      throw error;
    } finally { setSavingSlaPolicy(false); }
  };
  const displayedSummary = [
    [zh ? '线路总数' : 'Circuits', summary.total ?? total],
    [zh ? '接口侧正常' : 'Interfaces healthy', summary.healthy ?? items.filter((item) => item.health_status === 'healthy').length],
    [zh ? '需关注' : 'Attention', summary.risky ?? summary.degraded ?? items.filter((item) => item.health_status === 'degraded' || item.health_status === 'critical').length],
    [zh ? '未知' : 'Unknown', summary.unknown ?? '--'],
  ];
  return (
    <div className="flex h-full min-h-0 flex-col overflow-auto" style={{ background: 'var(--app-bg)' }}>
      <PageHero icon={Cable} title={zh ? '专线中心' : 'WAN circuits'} subtitle={zh ? '接入线路与逻辑服务分视图管理' : 'Separate views for access circuits and logical services'} actions={viewMode === 'circuits' ? <><ActionButton icon={RefreshCw} variant="default" size="sm" onClick={triggerReload} disabled={listLoading}>{zh ? '刷新' : 'Refresh'}</ActionButton>{canEditWan && <ActionButton icon={Plus} variant="primary" size="sm" onClick={openCreate}>{zh ? '注册线路' : 'Register circuit'}</ActionButton>}</> : undefined} />
      <main className="min-h-0 flex-1 space-y-4 p-4 md:p-6">
        <div role="tablist" aria-label={zh ? 'WAN 视图' : 'WAN views'} className="inline-flex rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] p-1">
          <button type="button" role="tab" aria-selected={viewMode === 'circuits'} onClick={() => changeView('circuits')} className={`rounded-lg px-3 py-2 text-xs font-semibold ${viewMode === 'circuits' ? 'bg-[var(--ui-accent)] text-white' : 'text-[var(--muted-text)] hover:bg-[var(--ui-surface-muted)]'}`}>{zh ? '接入线路' : 'Access circuits'}</button>
          <button type="button" role="tab" aria-selected={viewMode === 'services'} onClick={() => changeView('services')} className={`rounded-lg px-3 py-2 text-xs font-semibold ${viewMode === 'services' ? 'bg-[var(--ui-accent)] text-white' : 'text-[var(--muted-text)] hover:bg-[var(--ui-surface-muted)]'}`}>{zh ? '逻辑服务' : 'Logical services'}</button>
        </div>
        {viewMode === 'services'
          ? <WanServiceOverviewPanel language={language} canEdit={canEditWan} sites={options.sites} showToast={showToast} />
          : forbidden ? <ForbiddenState message={zh ? '当前账号没有访问专线中心的权限。' : 'Your account is not allowed to access WAN circuits.'} /> : <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{displayedSummary.map(([label, value]) => <div key={String(label)} className="rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] p-3 shadow-sm"><div className="text-[11px] text-[var(--muted-text)]">{label}</div><div className="mt-1 text-xl font-bold text-[var(--heading-text)]">{value ?? '--'}</div></div>)}</div>
          <form onSubmit={applySearch} className={`${sectionToolbarClass} flex-wrap`}>
            <label className="flex min-w-0 sm:min-w-[220px] flex-1 items-center gap-2 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2"><Search size={15} className="text-[var(--muted-text)]" aria-hidden="true" /><input type="search" value={keyword} onChange={(event) => setKeyword(event.target.value)} placeholder={zh ? '搜索线路、编号或运营商' : 'Search circuit, number or provider'} className="min-w-0 flex-1 bg-transparent text-xs text-[var(--ui-fg)] outline-none" /></label>
            <select value={siteId} onChange={(event) => { setSiteId(event.target.value); setPage(1); }} disabled={optionsLoading || Boolean(optionsError)} className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]" aria-label={zh ? '站点筛选' : 'Filter by site'}>
              <option value="">{optionsError ? (zh ? '站点不可用' : 'Sites unavailable') : zh ? '全部站点' : 'All sites'}</option>
              {options.sites.map((site) => <option key={site.id} value={site.id}>{site.site_name}</option>)}
            </select>
            <select value={serviceType} onChange={(event) => { setServiceType(event.target.value as WanServiceType | ''); setPage(1); }} className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]" aria-label={zh ? '接入服务类型筛选' : 'Filter by service type'}>
              <option value="">{zh ? '全部接入服务' : 'All service types'}</option>
              {serviceTypeFilters.map((value) => <option key={value} value={value}>{serviceTypeLabel(value, zh)}</option>)}
            </select>
            <select value={businessPurpose} onChange={(event) => { setBusinessPurpose(event.target.value as WanBusinessPurpose | ''); setPage(1); }} className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]" aria-label={zh ? '业务用途筛选' : 'Filter by business purpose'}>
              <option value="">{zh ? '全部业务用途' : 'All business purposes'}</option>
              {businessPurposeFilters.map((value) => <option key={value} value={value}>{businessPurposeLabel(value, zh)}</option>)}
            </select>
            <input type="search" value={provider} onChange={(event) => { setProvider(event.target.value); setPage(1); }} placeholder={zh ? '运营商全称' : 'Exact provider name'} aria-label={zh ? '运营商筛选' : 'Filter by provider'} className="w-full sm:w-36 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]" />
            {evidenceFilters.map(({ key, label, options: values }) => <select key={key} value={evidenceFilterValues[key]} onChange={(event) => { setEvidenceFilterValues({ ...evidenceFilterValues, [key]: event.target.value }); setPage(1); }} aria-label={label[zh ? 0 : 1]} className="max-w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]">
              <option value="">{label[zh ? 0 : 1]}{zh ? ' · 全部' : ' · All'}</option>
              {values.map(([value, labelZh, labelEn]) => <option key={value} value={value}>{zh ? labelZh : labelEn}</option>)}
            </select>)}
            <select value={pageSize} onChange={(event) => { setPageSize(Math.min(100, Math.max(10, Number(event.target.value)))); setPage(1); }} className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]" aria-label={zh ? '每页条数' : 'Items per page'}>{pageSizeOptions.map((size) => <option key={size} value={size}>{size} / {zh ? '页' : 'page'}</option>)}</select>
          </form>
          {optionsError && <div role="alert" className="flex items-center justify-between gap-3 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900"><span>{optionsError}</span><button type="button" className="font-semibold underline" onClick={triggerReload}>{zh ? '重试' : 'Retry'}</button></div>}
          <div className="min-w-0 space-y-2">
            {listLoading ? <LoadingState label={zh ? '加载专线列表…' : 'Loading circuits…'} /> : listError ? <ErrorState title={zh ? '专线列表加载失败' : 'Circuit list failed to load'} message={listError} onAction={triggerReload} actionLabel={zh ? '重试' : 'Retry'} /> : items.length === 0 ? <EmptyState title={zh ? '暂无专线' : 'No circuits'} message={zh ? '请注册线路或调整筛选条件。' : 'Register a circuit or adjust the filters.'} /> : <><WanCircuitTable items={items} selectedId={selectedId} language={language} canEdit={canEditWan} onSelect={selectCircuit} onEdit={openEdit} onDelete={openDelete} /><Pagination currentPage={page} totalItems={total} onPageChange={setPage} itemsPerPage={pageSize} onItemsPerPageChange={(size) => { setPageSize(Math.min(100, Math.max(10, size))); setPage(1); }} language={language} alwaysVisible itemLabel={zh ? '条线路' : 'circuits'} /></>}
          </div>
          {selectedId && <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 p-2 backdrop-blur-[2px] sm:p-6" onMouseDown={(event) => { if (event.target === event.currentTarget) closeCircuitDetail(); }}>
            <div ref={detailDialogRef} role="dialog" aria-modal="true" aria-labelledby="wan-circuit-detail-title" tabIndex={-1} className="flex max-h-[92dvh] w-full max-w-7xl flex-col overflow-hidden rounded-2xl border border-[var(--ui-border)] bg-[var(--ui-surface)] pb-[var(--safe-bottom)] shadow-2xl outline-none">
              <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--ui-border)] px-4 py-3 sm:px-5">
                <h2 id="wan-circuit-detail-title" className="text-base font-semibold text-[var(--heading-text)]">{zh ? '线路详情' : 'Circuit details'}</h2>
                <div className="flex flex-wrap justify-end gap-2">
                  {canEditWan && detail?.id === selectedId && !detail.archived_at && <>
                    <ActionButton icon={Pencil} size="sm" onClick={() => openEdit(detail)}>{zh ? '编辑线路' : 'Edit circuit'}</ActionButton>
                    <ActionButton icon={Trash2} size="sm" variant="danger" onClick={() => openDelete(detail)}>{zh ? '删除线路' : 'Delete circuit'}</ActionButton>
                  </>}
                  <ActionButton icon={RefreshCw} size="sm" disabled={detailRefreshing} onClick={refreshDetail}>{zh ? '刷新详情' : 'Refresh details'}</ActionButton>
                  <ActionButton icon={X} size="sm" onClick={closeCircuitDetail}>{zh ? '关闭详情' : 'Close details'}</ActionButton>
                </div>
              </div>
              <div key={selectedId} className="min-h-0 space-y-4 overflow-y-auto p-4 sm:p-5">
                {detail?.id === selectedId && evidenceSelection && <WanCircuitEvidence key={evidenceSelection} linkId={selectedId} selection={evidenceSelection} zh={zh} />}
                <WanCircuitDetail item={detail?.id === selectedId ? detail : detailError ? null : selectedListItem} history={detail?.id === selectedId ? history : null} sla={detail?.id === selectedId ? sla : null} language={language} loading={detailLoading} forbidden={detailForbidden} error={detailError} canEdit={canEditWan && !detail?.archived_at} onRetry={refreshDetail} historyMinutes={historyMinutes} onHistoryMinutesChange={setHistoryMinutes} loadProbeHistory={loadProbeHistory} historyLoading={detailRefreshing && !history} slaLoading={detailRefreshing && !sla} historyError={historyError} slaError={slaError} onSaveSlaPolicy={canEditWan ? saveSlaPolicy : undefined} savingSlaPolicy={savingSlaPolicy} />
                {detail?.id === selectedId && <WanProbeBindingsPanel linkId={selectedId} language={language} canEdit={canEditWan && !detail.archived_at} showToast={showToast} />}
              </div>
            </div>
          </div>}
        </>}
      </main>
      {formItem !== undefined && <WanCircuitForm item={formItem} options={options} language={language} saving={saving} onLoadOptions={loadCandidateOptions} onRefreshDeviceInterfaces={refreshDeviceInterfaces} onSubmit={saveCircuit} onClose={() => setFormItem(undefined)} />}
      {deleteItem && <div className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-950/45 p-4">
        <FormDialogShell title={zh ? '删除线路' : 'Delete circuit'} language={language} widthClassName="max-w-md" onClose={closeDelete} closeDisabled={deleting} actions={<>
          <button type="button" autoFocus disabled={deleting} onClick={closeDelete} className="rounded-lg border border-[var(--ui-border)] px-3 py-1.5 text-sm">{zh ? '取消' : 'Cancel'}</button>
          <ActionButton icon={Trash2} variant="danger" size="sm" disabled={deleting} onClick={() => void deleteCircuit()}>{deleting ? (zh ? '删除中…' : 'Deleting…') : (zh ? '确认删除' : 'Confirm delete')}</ActionButton>
        </>}>
          <p className="text-sm">{zh ? `删除「${deleteItem.link_name}」会将它移出专线列表并停止采集。已采集的样本和告警记录会保留。` : `Removing “${deleteItem.link_name}” stops collection and removes it from the circuit list. Existing samples and alerts are retained.`}</p>
          {deleteError && <p role="alert" className="mt-2 text-sm text-rose-700">{deleteError}</p>}
        </FormDialogShell>
      </div>}
    </div>
  );
};

export default WanCircuitsPage;

