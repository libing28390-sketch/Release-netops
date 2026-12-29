import { DataTable } from './DataTable';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Router, Search, RefreshCw, Cpu, MemoryStick, Thermometer, Wind, Zap,
  Activity, Clock, AlertTriangle, CheckCircle2, Database, Eye,
  ChevronLeft, ChevronRight, Network, FileSpreadsheet,
} from 'lucide-react';
import { ResponsiveContainer, AreaChart, Area, XAxis, YAxis, Tooltip, CartesianGrid, Brush } from 'recharts';
import type { Device } from '../types';
import PageHero from './PageHero';
import { useChartTheme } from '../hooks/useChartTheme';
import { useMonitoringStore } from '../store/monitoringStore';
import { VirtualizedDeviceList } from './VirtualizedDeviceList';
import type { TableExportData } from './ui/TableExportMenu';
import { formatUptimeSeconds } from '../utils/formatUptimeSeconds';
import { monitoringReportExportEndpoints } from '../api/monitoringReports';
import { fmtFullTime, formatSampleTime, MonitoringTimeControls, NETWORK_RANGES } from './MonitoringTimeControls';
import { useIsMobile } from '../hooks/useIsMobile';
import { MobileBottomSheet } from './ui/MobileBottomSheet';
import { MobileCard, MobileCardField, MobileCardList } from './ui/MobileCardList';

interface NetworkMonitoringProps {
  language: 'zh' | 'en';
  devices: Device[];
  showToast: (message: string, type?: string) => void;
  isAuthenticated?: boolean;
  currentUserRole?: string;
  onOpenSnmpWalk?: (device: Device) => void;
}

interface AlertItem { id: string; created_at: string; resolved_at: string | null; severity: string; title: string; message: string;}

interface CollectionStatusItem {
  collector: string;
  status: string;
  effective_status: string;
  last_attempt_at?: string | null;
  last_success_at?: string | null;
  consecutive_failures: number;
  coverage_total: number;
  coverage_supported: number;
  error_code?: string;
  error_message?: string;
  age_seconds?: number | null;
}

interface CollectionDiagnosticResult { status: string; checks: Record<string, { status: string; code?: string; port?: number; error?: string }>;}

interface MonitoringDevicePage {
  items?: Array<Partial<Device> & Pick<Device, 'id' | 'hostname' | 'ip_address'>>;
  total?: number;
  page?: number;
  page_size?: number;
  site_options?: Array<{ id: string; name: string; device_count?: number }>;
}

type MetricProvider = 'native' | 'shadow' | 'victoriametrics';

const isServerDevice = (d: any): boolean => {
  if (!d) return false;
  const serverKeywords = ['linux', 'ubuntu', 'centos', 'debian', 'redhat', 'rocky', 'alma', 'server'];
  const p = (d.platform || '').toLowerCase();
  if (serverKeywords.some((kw) => p.includes(kw))) return true;
  const category = (d.device_category || '').toLowerCase();
  const role = (d.role || '').toLowerCase();
  const assetType = (d.asset_type || '').toLowerCase();
  return category.includes('server') || role.includes('server') || assetType.includes('server');
};

const authHeaders = (): Record<string, string> => {
  const token = localStorage.getItem('netops_token');
  return token ? { Authorization: `Bearer ${token}` } : {};
};

// Keep the realtime view tight enough for quick SNMP verification. The
// backend collector runs on roughly a 60-second cycle, while this page polls
// every 30 seconds, so a one-minute window is sufficient without showing
// stale samples as current data.
const REALTIME_WINDOW_MINUTES = 1;

const HARDWARE_METRICS = [
  { key: 'cpu_usage', icon: Cpu, color: 'text-blue-500', zh: 'CPU 使用率', en: 'CPU', unit: '%' },
  { key: 'memory_usage', icon: MemoryStick, color: 'text-purple-500', zh: '内存使用率', en: 'Memory', unit: '%' },
  { key: 'temp', icon: Thermometer, color: 'text-amber-500', zh: '设备温度', en: 'Temperature', unit: '°C' },
  { key: 'fan_status', icon: Wind, color: 'text-emerald-500', zh: '风扇状态', en: 'Fan Status', unit: null },
  { key: 'psu_status', icon: Zap, color: 'text-orange-500', zh: '电源状态', en: 'Power (PSU)', unit: null },
] as const;

const fmtRate = (bps?: number) => {
  if (bps == null || !Number.isFinite(bps) || bps < 0) return '-';
  if (bps >= 1_000_000_000) return `${(bps / 1_000_000_000).toFixed(2)} Gbps`;
  if (bps >= 1_000_000) return `${(bps / 1_000_000).toFixed(2)} Mbps`;
  if (bps >= 1_000) return `${(bps / 1_000).toFixed(1)} Kbps`;
  return `${bps.toFixed(0)} bps`;
};

const NetworkMonitoring: React.FC<NetworkMonitoringProps> = ({language, devices, showToast, isAuthenticated = true, currentUserRole = '', onOpenSnmpWalk,}) => {
  const zh = language === 'zh';
  const ct = useChartTheme();
  const [searchInput, setSearchInput] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [deviceRows, setDeviceRows] = useState<Device[]>([]);
  const [deviceTotal, setDeviceTotal] = useState(0);
  const [devicePage, setDevicePage] = useState(1);
  const [deviceListLoading, setDeviceListLoading] = useState(false);
  const [deviceListError, setDeviceListError] = useState('');
  const [siteOptions, setSiteOptions] = useState<Array<{ id: string; name: string; device_count?: number }>>([]);
  const devicePageSize = 30;
  // Read ?q= URL param on mount to pre-fill search (deep-link from NPA hop popover)
  useEffect(() => {
    try {
      const params = new URLSearchParams(window.location.search);
      const q = params.get('q');
      if (q) {
        setSearchInput(q);
        setSearchQuery(q.trim());
      }
    } catch { /* ignore */ }
  }, []);
  const [realtimeData, setRealtimeData] = useState<any>(null);
  const [trendSeries, setTrendSeries] = useState<any[]>([]);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [collectionStatus, setCollectionStatus] = useState<CollectionStatusItem[]>([]);
  const [diagnosticResult, setDiagnosticResult] = useState<CollectionDiagnosticResult | null>(null);
  const [diagnosticsLoading, setDiagnosticsLoading] = useState(false);
  const [dataError, setDataError] = useState('');
  const [alertTotal, setAlertTotal] = useState(0);
  const [alertsPage, setAlertsPage] = useState(1);
  const [exportingExcel, setExportingExcel] = useState(false);
  const isMobile = useIsMobile();
  const [devicePickerOpen, setDevicePickerOpen] = useState(false);
  const handleExportInterfacesExcel = async () => {
    setExportingExcel(true);
    try {
      const token = localStorage.getItem('netops_token');
      const headers: Record<string, string> = {};
      if (token) headers['Authorization'] = `Bearer ${token}`;
      const res = await fetch(`${monitoringReportExportEndpoints.interfaces}?format=xlsx`, { headers, credentials: 'same-origin' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const disposition = res.headers.get('Content-Disposition') || '';
      let filename = `nexora_interfaces_${new Date().toISOString().slice(0, 10)}.xlsx`;
      const match = disposition.match(/filename="?([^"]+)"?/);
      if (match && match[1]) filename = match[1];
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
      showToast(zh ? `已成功导出报表：${filename}` : `Exported: ${filename}`, 'success');
    } catch (e: any) {
      showToast(zh ? `导出失败: ${e?.message || '网络异常'}` : `Export error: ${e?.message}`, 'error');
    } finally {
      setExportingExcel(false);
    }
  };
  const [alertsSeverity, setAlertsSeverity] = useState('all');
  const [alertsPhase, setAlertsPhase] = useState('all');
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [rangeHours, setRangeHours] = useState<number>(24);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [metricProvider, setMetricProvider] = useState<MetricProvider>('native');
  const [providerStatus, setProviderStatus] = useState<'loading' | 'ready' | 'unavailable'>('loading');
  // Docker advertises the active provider through the backend environment;
  // resolve it once so the page does not silently keep using Native after a
  // VictoriaMetrics deployment.
  useEffect(() => {
    if (!isAuthenticated) {
      setProviderStatus('unavailable');
      return;
    }
    const controller = new AbortController();
    fetch('/api/monitoring/provider', { headers: authHeaders(), signal: controller.signal })
      .then(async (response) => {
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload?.detail || 'provider discovery failed');
        return payload;
      })
      .then((payload) => {
        const provider = String(payload?.provider || '').toLowerCase() as MetricProvider;
        if (['native', 'shadow', 'victoriametrics'].includes(provider)) setMetricProvider(provider);
        setProviderStatus('ready');
      })
      .catch((error) => {
        if (!(error instanceof DOMException && error.name === 'AbortError')) setProviderStatus('unavailable');
      });
    return () => controller.abort();
  }, [isAuthenticated]);
  // Trend plot configuration
  const [trendInterface, setTrendInterface] = useState<string>('');
  const [trendMetrics, setTrendMetrics] = useState<string[]>(['in_bps', 'out_bps']);
  // Filters
  const [siteFilter, setSiteFilter] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<'all' | 'online' | 'offline'>('all');
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const pollCycleRef = useRef(0);
  const networkDevicesRef = useRef<Device[]>([]);
  const deviceListRequestRef = useRef(0);
  const deviceTelemetryCacheRef = useRef<Map<string, { ts: number; provider: MetricProvider; realtime: any; collectionStatus: CollectionStatusItem[]; }>>(new Map());
  const networkDevices = useMemo(() => (devices || []).filter((d) => !isServerDevice(d)), [devices]);
  // The shared inventory is refreshed independently from this page's
  // server-paginated list. Keep it only as an outage fallback; it must not be
  // a dependency of the list request or every telemetry refresh will restart
  // the left-hand loading state.
  useEffect(() => { networkDevicesRef.current = networkDevices; }, [networkDevices]);
  const uniqueSites = useMemo(() => {
    const sites = new Map<string, string>();
    networkDevices.forEach((d) => { const key = String(d.site_id || d.site || '').trim(); if (key) sites.set(key, d.site || key); });
    return Array.from(sites.entries()) .map(([id, name]) => ({ id, name })) .sort((left, right) => left.name.localeCompare(right.name));
  }, [networkDevices]);
  const availableSites = siteOptions.length > 0 ? siteOptions : uniqueSites;
  // Search and filtering are server-side.  Only one bounded page is kept in
  // the browser, which avoids rendering/fetching the complete inventory.
  useEffect(() => {
    if (!isAuthenticated) {
      setDeviceRows([]);
      setDeviceTotal(0);
      setDeviceListError('');
      setDeviceListLoading(false);
      return;
    }
    const controller = new AbortController();
    const requestId = ++deviceListRequestRef.current;
    const params = new URLSearchParams({ q: searchQuery, site_id: siteFilter, status: statusFilter, page: String(devicePage), page_size: String(devicePageSize), });
    setDeviceListLoading(true);
    setDeviceListError('');
    fetch(`/api/monitoring/network-devices?${params.toString()}`, {headers: authHeaders(), signal: controller.signal,})
      .then(async (response) => {
        const payload = await response.json().catch(() => ({} as MonitoringDevicePage));
        if (!response.ok) throw new Error(payload && 'detail' in payload ? String((payload as any).detail) : 'device list fetch failed');
        return payload as MonitoringDevicePage;
      })
      .then((payload) => {
        if (requestId !== deviceListRequestRef.current) return;
        const items = Array.isArray(payload.items) ? payload.items as Device[] : [];
        setDeviceRows(items);
        setDeviceTotal(Number(payload.total) || 0);
        if (Array.isArray(payload.site_options)) setSiteOptions(payload.site_options);
        setSelectedId((current) => items.some((item) => item.id === current) ? current : (items[0]?.id || null));
      })
      .catch((error) => {
        if (error instanceof DOMException && error.name === 'AbortError') return;
        if (requestId !== deviceListRequestRef.current) return;
        setDeviceListError(error instanceof Error ? error.message : 'device list fetch failed');
        // Keep the page usable during a temporary API failure.
        const fallbackStart = (devicePage - 1) * devicePageSize;
        const fallback = networkDevicesRef.current.slice(fallbackStart, fallbackStart + devicePageSize);
        setDeviceRows(fallback);
        setDeviceTotal(networkDevicesRef.current.length);
        setSelectedId((current) => fallback.some((item) => item.id === current) ? current : (fallback[0]?.id || null));
      })
      .finally(() => {
        if (requestId === deviceListRequestRef.current) setDeviceListLoading(false);
      });
    return () => controller.abort();
  }, [devicePage, devicePageSize, isAuthenticated, searchQuery, siteFilter, statusFilter]);
  const selectedDevice = useMemo( () => deviceRows.find((d) => d.id === selectedId) || null, [deviceRows, selectedId], );
  const canRunSnmpWalk = ['administrator', 'operator'].includes(String(currentUserRole).trim().toLowerCase());
  const selectDevice = useCallback((deviceId: string | null) => {
    setSelectedId((prev) => { if (prev !== deviceId) { setTrendInterface(''); setAlertsPage(1); setDiagnosticResult(null); } return deviceId; });
  }, []);
  const { monitorSelectedDevice, setMonitorSelectedDevice } = useMonitoringStore();
  // Sync selected device from topology redirects (Zustand store)
  useEffect(() => {
    if (monitorSelectedDevice && !isServerDevice(monitorSelectedDevice)) {
      selectDevice(monitorSelectedDevice.id);
      setMonitorSelectedDevice(null);
    }
  }, [monitorSelectedDevice, selectDevice, setMonitorSelectedDevice]);
  // Auto-select first network device once data is available
  useEffect(() => { if (!selectedId && deviceRows.length > 0) { setSelectedId(deviceRows[0].id); } }, [deviceRows, selectedId]);
  const fetchRealtime = useCallback(async (deviceId: string, signal?: AbortSignal) => {
    const params = new URLSearchParams({ window_minutes: String(REALTIME_WINDOW_MINUTES), limit: '1000', });
    if (metricProvider) {
      params.set('provider', metricProvider);
    }
    const resp = await fetch(`/api/monitoring/device/${deviceId}/realtime?${params.toString()}`, {headers: authHeaders(), signal,});
    if (!resp.ok) throw new Error('realtime fetch failed');
    return resp.json();
  }, [metricProvider]);
  const fetchTrend = useCallback(async (deviceId: string, hours: number, interfaceName?: string, signal?: AbortSignal) => {
    const resolution = hours <= 24 ? '1m' : '5m';
    const params = new URLSearchParams({ range_hours: String(hours), resolution, });
    if (interfaceName) {
      params.set('interface_name', interfaceName);
    }
    params.set('provider', metricProvider);
    const resp = await fetch(`/api/monitoring/device/${deviceId}/trend?${params.toString()}`, {headers: authHeaders(), signal,});
    if (!resp.ok) throw new Error('trend fetch failed');
    const payload = await resp.json();
    if (payload?.status === 'error') throw new Error(payload?.error || 'metric provider query failed');
    return Array.isArray(payload?.series) ? payload.series : [];
  }, [metricProvider]);
  const fetchAlerts = useCallback(async (deviceId: string, page: number, severity: string, phase: string, signal?: AbortSignal) => {
    const params = new URLSearchParams({ device_id: deviceId, page: String(page), page_size: '10', severity, phase, });
    const resp = await fetch(`/api/monitoring/alerts?${params.toString()}`, {headers: authHeaders(), signal,});
    if (!resp.ok) throw new Error('alerts fetch failed');
    return resp.json();
  }, []);
  const exportAllAlerts = useCallback(async (): Promise<TableExportData> => {
    const headers = [zh ? '发生时间' : 'Time', zh ? '级别' : 'Severity', zh ? '状态' : 'Phase', zh ? '告警项' : 'Title', zh ? '详情' : 'Message', zh ? '恢复时间' : 'Recovered At'];
    if (!selectedId) return { headers, rows: [] };
    const pageSize = 100;
    const allAlerts: AlertItem[] = [];
    let total = Number.POSITIVE_INFINITY;
    for (let page = 1; allAlerts.length < total; page += 1) {
      const params = new URLSearchParams({ device_id: selectedId, page: String(page), page_size: String(pageSize), severity: alertsSeverity, phase: alertsPhase, });
      const response = await fetch(`/api/monitoring/alerts?${params.toString()}`, { headers: authHeaders() });
      if (!response.ok) throw new Error(zh ? '导出告警列表失败' : 'Failed to fetch alerts for export');
      const payload = await response.json() as { items?: AlertItem[]; total?: number };
      const pageItems = Array.isArray(payload.items) ? payload.items : [];
      allAlerts.push(...pageItems);
      total = Number.isFinite(Number(payload.total)) ? Number(payload.total) : allAlerts.length;
      if (pageItems.length === 0 && allAlerts.length < total) {
        throw new Error(zh ? `告警导出不完整：已读取 ${allAlerts.length} / ${total} 条` : `Alert export incomplete: fetched ${allAlerts.length} of ${total} rows`);
      }
    }
    if (allAlerts.length < total) throw new Error(zh ? `告警导出不完整：已读取 ${allAlerts.length} / ${total} 条` : `Alert export incomplete: fetched ${allAlerts.length} of ${total} rows`);
    return {
      headers,
      rows: allAlerts.map((alert) => {
        const severity = String(alert.severity || '').toLowerCase();
        const resolved = Boolean(alert.resolved_at);
        return [
          fmtFullTime(alert.created_at),
          severity === 'critical' ? (zh ? '严重' : 'Critical') : severity === 'major' ? (zh ? '主要' : 'Major') : (zh ? '次要' : 'Minor'),
          resolved ? (zh ? '已恢复' : 'Recovered') : (zh ? '告警中' : 'Active'),
          alert.title || '',
          alert.message || '',
          alert.resolved_at ? fmtFullTime(alert.resolved_at) : '-',
        ];
      }),
    };
  }, [alertsPhase, alertsSeverity, selectedId, zh]);
  const fetchCollectionStatus = useCallback(async (deviceId: string, signal?: AbortSignal) => {
    const resp = await fetch(`/api/monitoring/device/${deviceId}/collection-status`, {headers: authHeaders(), signal,});
    if (!resp.ok) throw new Error('collection status fetch failed');
    const payload = await resp.json();
    return Array.isArray(payload?.items) ? payload.items : [];
  }, []);
  const runCollectionDiagnostics = useCallback(async () => {
    if (!selectedId || diagnosticsLoading) return;
    setDiagnosticsLoading(true);
    try {
      const response = await fetch(`/api/monitoring/device/${selectedId}/diagnostics`, {method: 'POST', headers: { ...authHeaders(), 'Content-Type': 'application/json' },});
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload?.detail || 'collection_diagnostics_failed');
      setDiagnosticResult(payload);
      setCollectionStatus(await fetchCollectionStatus(selectedId));
      showToast(zh ? '采集链路诊断完成。' : 'Collection path diagnostics completed.', payload.status === 'success' ? 'success' : 'error');
    } catch (error) {
      showToast(zh ? `诊断失败：${error instanceof Error ? error.message : '连接错误'}` : `Diagnostics failed: ${error instanceof Error ? error.message : 'connection error'}`, 'error');
    } finally {
      setDiagnosticsLoading(false);
    }
  }, [diagnosticsLoading, fetchCollectionStatus, selectedId, showToast, zh]);
  // Load full telemetry bundle (used for manual refresh & 30s auto-refresh)
  const loadDeviceData = useCallback(async (deviceId: string, hours: number, iface: string, page: number, sev: string, ph: string, showSpinner = true, signal?: AbortSignal, includeTrend = true) => {
    if (showSpinner) setLoading(true);
    try {
      const [rt, tr, al, cs] = await Promise.all([
        fetchRealtime(deviceId, signal),
        includeTrend ? fetchTrend(deviceId, hours, iface, signal) : Promise.resolve(null),
        fetchAlerts(deviceId, page, sev, ph, signal),
        fetchCollectionStatus(deviceId, signal),
      ]);
      setRealtimeData(rt);
      if (Array.isArray(tr)) setTrendSeries(tr);
      setAlerts(Array.isArray(al?.items) ? al.items : []);
      setAlertTotal(typeof al?.total === 'number' ? al.total : 0);
      setCollectionStatus(cs);
      deviceTelemetryCacheRef.current.set(deviceId, { ts: Date.now(), provider: metricProvider, realtime: rt, collectionStatus: cs, });
      setDataError('');
    } catch (e) {
      if (!(e instanceof DOMException && e.name === 'AbortError')) {
        setDataError(e instanceof Error ? e.message : 'monitoring data fetch failed');
      }
    } finally {
      if (showSpinner) setLoading(false);
    }
  }, [fetchRealtime, fetchTrend, fetchAlerts, fetchCollectionStatus, metricProvider]);
  // 1) Core device telemetry (realtime + collection-status) with 15s SWR cache.
  //    Decoupled from alerts pagination and trend range/interface selectors so
  //    paging alerts or changing trend range never re-fetches realtime snapshots.
  useEffect(() => {
    if (!isAuthenticated || !selectedId) {
      setRealtimeData(null);
      setTrendSeries([]);
      setAlerts([]);
      setAlertTotal(0);
      setCollectionStatus([]);
      setDiagnosticResult(null);
      setDataError('');
      return;
    }
    const controller = new AbortController();
    const cached = deviceTelemetryCacheRef.current.get(selectedId);
    const cacheValid = Boolean(cached && cached.provider === metricProvider && (Date.now() - cached.ts) < 15_000);
    if (cacheValid && cached) {
      setRealtimeData(cached.realtime);
      setCollectionStatus(cached.collectionStatus);
      setDataError('');
    } else {
      setLoading(true);
    }
    Promise.all([ fetchRealtime(selectedId, controller.signal), fetchCollectionStatus(selectedId, controller.signal), ])
      .then(([rt, cs]) => {
        setRealtimeData(rt);
        setCollectionStatus(cs);
        deviceTelemetryCacheRef.current.set(selectedId, { ts: Date.now(), provider: metricProvider, realtime: rt, collectionStatus: cs, });
        setDataError('');
      })
      .catch((e) => {
        if (!(e instanceof DOMException && e.name === 'AbortError')) {
          setDataError(e instanceof Error ? e.message : 'monitoring data fetch failed');
        }
      })
      .finally(() => {
        if (!cacheValid) setLoading(false);
      });
    return () => controller.abort();
  }, [isAuthenticated, selectedId, metricProvider, fetchRealtime, fetchCollectionStatus]);
  // 2) Trend series — only refetches when device, time range, interface, or provider changes.
  useEffect(() => {
    if (!isAuthenticated || !selectedId) return;
    const controller = new AbortController();
    fetchTrend(selectedId, rangeHours, trendInterface, controller.signal) .then((tr) => { if (Array.isArray(tr)) setTrendSeries(tr); })
      .catch((e) => {
        if (!(e instanceof DOMException && e.name === 'AbortError')) {
          setDataError(e instanceof Error ? e.message : 'trend fetch failed');
        }
      });
    return () => controller.abort();
  }, [isAuthenticated, selectedId, rangeHours, trendInterface, fetchTrend]);
  // 3) Device alert timeline — only refetches when device or alert filters/page change.
  useEffect(() => {
    if (!isAuthenticated || !selectedId) return;
    const controller = new AbortController();
    fetchAlerts(selectedId, alertsPage, alertsSeverity, alertsPhase, controller.signal)
      .then((al) => {
        setAlerts(Array.isArray(al?.items) ? al.items : []);
        setAlertTotal(typeof al?.total === 'number' ? al.total : 0);
      })
      .catch((e) => {
        if (!(e instanceof DOMException && e.name === 'AbortError')) {
          setDataError(e instanceof Error ? e.message : 'alerts fetch failed');
        }
      });
    return () => controller.abort();
  }, [isAuthenticated, selectedId, alertsPage, alertsSeverity, alertsPhase, fetchAlerts]);
  // Auto-refresh polling (every 30 seconds for realtime and alerts, 60 seconds for trend).
  // Pauses automatically while the browser tab is hidden to avoid background load.
  useEffect(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
    if (!isAuthenticated || !autoRefresh || !selectedId) return;
    pollRef.current = setInterval(async () => {
      if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return;
      try {
        pollCycleRef.current += 1;
        await loadDeviceData( selectedId, rangeHours, trendInterface, alertsPage, alertsSeverity, alertsPhase, false, undefined, pollCycleRef.current % 2 === 0);
      } catch {
        /* ignore */
      }
    }, 30000);
    return () => { if (pollRef.current) clearInterval(pollRef.current); };
  }, [autoRefresh, isAuthenticated, selectedId, rangeHours, trendInterface, alertsPage, alertsSeverity, alertsPhase, loadDeviceData]);
  const doRefresh = useCallback(async () => {
    if (!selectedId) return;
    setRefreshing(true);
    try {
      await loadDeviceData( selectedId, rangeHours, trendInterface, alertsPage, alertsSeverity, alertsPhase, false);
      showToast(zh ? '数据刷新成功' : 'Data refreshed successfully', 'success');
    } catch {
      showToast(zh ? '刷新失败' : 'Refresh failed', 'error');
    } finally {
      setTimeout(() => setRefreshing(false), 600);
    }
  }, [selectedId, rangeHours, trendInterface, alertsPage, alertsSeverity, alertsPhase, loadDeviceData, showToast, zh]);
  // Derived Trend Chart Data
  const trendData = useMemo(() => {
    return trendSeries.map((p: any) => ({
      ts: p.ts ?? p.ts_minute ?? p.ts_hour,
      in_bps: p.in_bps ?? p.total_in_bps ?? null,
      out_bps: p.out_bps ?? p.total_out_bps ?? null,
      in_pkts: p.in_pkts ?? p.total_in_pkts ?? null,
      out_pkts: p.out_pkts ?? p.total_out_pkts ?? null,
      errors: p.errors ?? p.total_errors ?? null,
      drops: p.drops ?? p.total_drops ?? null,
      crc_errors: p.crc_errors ?? p.total_crc_errors ?? null,
    }));
  }, [trendSeries]);
  const trendMetricDefs = [
    { key: 'in_bps', label: zh ? '入流量' : 'IN Throughput', short: 'IN', color: '#2563eb', unit: 'bps' },
    { key: 'out_bps', label: zh ? '出流量' : 'OUT Throughput', short: 'OUT', color: '#ea580c', unit: 'bps' },
    { key: 'in_pkts', label: zh ? '入包数' : 'IN Packets', short: 'IN Pkts', color: '#7c3aed', unit: 'pps' },
    { key: 'out_pkts', label: zh ? '出包数' : 'OUT Packets', short: 'OUT Pkts', color: '#0891b2', unit: 'pps' },
    { key: 'errors', label: zh ? '错包数' : 'Errors', short: 'Errors', color: '#dc2626', unit: 'cnt' },
    { key: 'drops', label: zh ? '丢包数' : 'Drops', short: 'Drops', color: '#16a34a', unit: 'cnt' },
    { key: 'crc_errors', label: zh ? 'CRC/FCS' : 'CRC/FCS', short: 'CRC', color: '#b91c1c', unit: 'cnt' },
  ] as const;
  const trendMetricMap = Object.fromEntries(trendMetricDefs.map((d) => [d.key, d]));
  const selectedMetricDefs = trendMetricDefs.filter((d) => trendMetrics.includes(d.key));
  const hasThroughputMetric = selectedMetricDefs.some((d) => d.unit === 'bps');
  const hasCountMetric = selectedMetricDefs.some((d) => d.unit !== 'bps');
  const toggleTrendMetric = (metricKey: string) => { setTrendMetrics((prev) => prev.includes(metricKey) ? prev.filter((k) => k !== metricKey) : [...prev, metricKey]); };
  const hardwareStatus = (value: unknown) => {
    const code = String(value).toLowerCase();
    if (['warning', 'warn', 'degraded'].includes(code)) {
      return { tone: 'text-amber-500', label: zh ? '警告' : 'WARN' };
    }
    if (['fail', 'failed', 'error', 'down', 'false', '0'].includes(code)) {
      return { tone: 'text-red-500', label: zh ? '故障' : 'FAIL' };
    }
    if (['ok', 'normal', 'up', 'healthy', 'true', '1'].includes(code)) {
      return { tone: 'text-emerald-500', label: zh ? '正常' : 'OK' };
    }
    const unknown = value == null || value === '' || ['unknown', 'unavailable', 'unsupported'].includes(code);
    return { tone: 'text-slate-500', label: unknown ? (zh ? '未知' : 'Unknown') : String(value).toUpperCase() };
  };
  const fmtTime = (ts?: string) => formatSampleTime(ts, rangeHours);
  const upInterfaces = useMemo(() => {
    const list = realtimeData?.latest_interfaces || [];
    return list.filter((it: any) => String(it.status || '').toLowerCase() === 'up');
  }, [realtimeData]);
  const interfaceOptions = useMemo(() => { return upInterfaces.map((it: any) => String(it.interface_name || '')).filter(Boolean); }, [upInterfaces]);
  const latestTrendPoint = trendData.length > 0 ? trendData[trendData.length - 1] : null;
  const snapshotDevice = realtimeData?.device || selectedDevice;
  const lastSampleAt = realtimeData?.updated_at || realtimeData?.timestamp;
  const collectionLabel = (collector: string) => ({
    reachability: zh ? '可达性' : 'Reachability',
    snmp_metrics: zh ? 'SNMP 整机' : 'SNMP Metrics',
    snmp_interfaces: zh ? 'SNMP 接口' : 'SNMP Interfaces',
    snmp_inventory: zh ? 'SNMP 资产' : 'SNMP Inventory',
    topology_lldp: zh ? 'LLDP 拓扑' : 'LLDP Topology',
    arp: zh ? 'ARP 邻居' : 'ARP Neighbor',
    diagnostics: zh ? '诊断状态' : 'Diagnostics',
    dns: zh ? 'DNS 解析' : 'DNS Resolve',
    ssh_tcp: zh ? 'SSH 连通' : 'SSH TCP',
    snmp_udp: zh ? 'SNMP UDP' : 'SNMP UDP',
  }[collector] || collector);
  const collectionStatusLabel = (status: string) => ({
    success: zh ? '成功' : 'Success',
    stale: zh ? '已过期' : 'Stale',
    skipped: zh ? '已跳过' : 'Skipped',
    not_configured: zh ? '未配置' : 'Not configured',
    failed: zh ? '失败' : 'Failed',
  }[status] || status);
  const collectionTone = (status: string) => {
    if (status === 'success') return 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-400 border border-emerald-200/80 dark:border-emerald-800/60';
    if (status === 'stale') return 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-400 border border-amber-200/80 dark:border-amber-800/60';
    if (status === 'skipped') return 'bg-gray-100 text-gray-600 dark:bg-zinc-800 dark:text-zinc-400 border border-gray-200/80 dark:border-zinc-700';
    return 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-400 border border-rose-200/80 dark:border-rose-800/60';
  };
  const submitDeviceSearch = (event: React.FormEvent<HTMLFormElement>) => { event.preventDefault(); setDevicePage(1); setSearchQuery(searchInput.trim()); };
  const handleDeviceSearchKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      setDevicePage(1);
      setSearchQuery(searchInput.trim());
    }
  };
  const totalDevicePages = Math.max(1, Math.ceil(deviceTotal / devicePageSize));
  const pageStart = deviceTotal === 0 ? 0 : (devicePage - 1) * devicePageSize + 1;
  const pageEnd = Math.min(deviceTotal, devicePage * devicePageSize);
  return (
    <div className="network-monitoring-page flex flex-col h-full overflow-hidden">
      <PageHero
        icon={Router}
        title={zh ? '网络监控' : 'Network Monitoring'}
        subtitle={zh ? '网络交换机/路由器性能遥测 · 接口 SNMP 流量分析' : 'Network switch/router telemetry · Interface SNMP traffic analysis'}
        actions={
          <div className="flex items-center gap-2">
            <label className="flex items-center gap-1.5 rounded-xl border border-gray-200/70 bg-white px-2.5 py-1.5 text-xs font-semibold text-gray-600 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300">
              <Database size={12} className="text-cyan-600" />
              <span className="sr-only">{zh ? '指标后端' : 'Metric provider'}</span>
              <select
                value={metricProvider}
                onChange={(event) => setMetricProvider(event.target.value as MetricProvider)}
                className="bg-transparent text-xs font-semibold outline-none cursor-pointer"
                aria-label={zh ? '指标后端' : 'Metric provider'}
              >
                <option value="native">{zh ? '原生遥测' : 'Native'}</option>
                <option value="shadow">{zh ? '对比模式' : 'Shadow'}</option>
                <option value="victoriametrics">VictoriaMetrics</option>
              </select>
              <span className={`hidden text-[10px] font-bold sm:inline ${providerStatus === 'ready' ? 'text-emerald-600' : providerStatus === 'loading' ? 'text-amber-600' : 'text-rose-600'}`} title={zh ? '后端指标数据源状态' : 'Metric provider status'}>{providerStatus === 'loading' ? (zh ? '读取中' : 'Loading') : providerStatus === 'ready' ? (zh ? '已配置' : 'Configured') : (zh ? '不可用' : 'Unavailable')}</span>
            </label>
            <MonitoringTimeControls
              ranges={NETWORK_RANGES} rangeHours={rangeHours} setRangeHours={setRangeHours}
              autoRefresh={autoRefresh} setAutoRefresh={setAutoRefresh}
              refreshing={refreshing} onRefresh={doRefresh} zh={zh}
            />
            <button
              type="button"
              disabled={exportingExcel}
              onClick={handleExportInterfacesExcel}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold border border-emerald-600/30 bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-100 transition-all cursor-pointer"
              title={zh ? '导出包含多工作表（接口状态、流量统计、高负荷预警、错包排行）的专业 Excel 报表' : 'Export interfaces multi-sheet Excel'}
            >
              <FileSpreadsheet size={13} className={exportingExcel ? 'animate-spin' : 'text-emerald-600 dark:text-emerald-400'} />
              <span>{exportingExcel ? (zh ? '正在导出…' : 'Exporting…') : zh ? '导出 Excel' : 'Export Excel'}</span>
            </button>
            <a
              href="/monitor/grafana"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold border border-cyan-500/20 bg-cyan-500/10 text-cyan-700 dark:text-cyan-300 hover:bg-cyan-500/20 transition-all cursor-pointer"
              title={zh ? '在 Grafana 中查看全网接口与设备时序大盘' : 'View Grafana dashboards'}
            >
              <Activity size={13} />
              <span>{zh ? 'Grafana 监控大盘' : 'Grafana Dashboard'}</span>
            </a>
          </div>
        }
      />
      <div className="ops-page-scroll flex-1 overflow-hidden flex flex-col md:flex-row">
        {/* ── Left: Switch list (inline on >=768px, bottom sheet on <768px) ── */}
        {isMobile ? (
          <>
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-gray-200/70 dark:border-zinc-800/80 bg-gray-50/40 dark:bg-zinc-900/30 px-3 py-2">
              <button
                type="button"
                onClick={() => setDevicePickerOpen(true)}
                className="flex min-h-[40px] min-w-0 flex-1 items-center gap-2 rounded-xl border border-gray-200/80 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-3 py-1.5 text-left text-xs shadow-2xs"
              >
                <Router size={14} className="shrink-0 text-blue-600 dark:text-blue-400" />
                <span className="min-w-0 flex-1 truncate font-semibold text-gray-800 dark:text-zinc-100">
                  {selectedDevice ? `${selectedDevice.hostname || selectedDevice.ip_address}` : (zh ? '选择网络设备' : 'Select switch')}
                </span>
                <span className="shrink-0 text-[10px] font-medium text-blue-600 dark:text-blue-400">{zh ? '切换' : 'Switch'}</span>
              </button>
              <span className="shrink-0 text-[11px] tabular-nums text-gray-400">{deviceTotal}</span>
            </div>
            <MobileBottomSheet
              open={devicePickerOpen}
              onClose={() => setDevicePickerOpen(false)}
              title={zh ? '选择网络设备' : 'Select network device'}
              subtitle={deviceListLoading ? (zh ? '正在加载设备…' : 'Loading…') : `${deviceTotal} ${zh ? '台在管网络设备' : 'switches'}`}
            >
              <div className="space-y-2.5">
                <form onSubmit={submitDeviceSearch} className="relative">
                  <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" size={13} />
                  <input
                    type="search"
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    onKeyDown={handleDeviceSearchKeyDown}
                    placeholder={zh ? '输入设备名 / IP...' : 'Search switch / IP...'}
                    className="w-full pl-8 pr-3 py-2 bg-white dark:bg-zinc-800 border border-gray-200/80 dark:border-zinc-700 rounded-xl text-xs outline-none focus:border-blue-500 text-gray-800 dark:text-zinc-100 placeholder-gray-400"
                  />
                </form>
                <select
                  value={siteFilter}
                  onChange={(e) => { setSiteFilter(e.target.value); setDevicePage(1); }}
                  className="w-full bg-white dark:bg-zinc-800 border border-gray-200/80 dark:border-zinc-700 rounded-xl px-2.5 py-2 text-xs outline-none text-gray-700 dark:text-zinc-200"
                >
                  <option value="all">{zh ? '全部区域' : 'All Sites'}</option>
                  {availableSites.map((site) => ( <option key={site.id} value={site.id}>{site.name}</option> ))}
                </select>
                <div className="flex rounded-xl bg-gray-200/60 dark:bg-zinc-800 p-0.5">
                  {(['all', 'online', 'offline'] as const).map((status) => (
                    <button
                      key={status}
                      type="button"
                      onClick={() => { setStatusFilter(status); setDevicePage(1); }}
                      className={`flex-1 py-1.5 rounded-lg text-[11px] font-semibold transition-all ${statusFilter === status ? 'bg-white dark:bg-zinc-700 text-gray-900 dark:text-white shadow-2xs' : 'text-gray-500 dark:text-zinc-400'}`}
                    >
                      {status === 'all' && (zh ? '全部' : 'All')}
                      {status === 'online' && (zh ? '在线' : 'Online')}
                      {status === 'offline' && (zh ? '离线' : 'Offline')}
                    </button>
                  ))}
                </div>
                <div className="space-y-1.5">
                  {deviceRows.length === 0 ? (
                    <p className="py-6 text-center text-xs text-gray-400">{deviceListLoading ? (zh ? '加载中…' : 'Loading…') : (zh ? '无匹配设备' : 'No match')}</p>
                  ) : deviceRows.map((dev) => {
                    const online = String(dev.status || '').toLowerCase() === 'online';
                    const active = selectedId === dev.id;
                    return (
                      <button
                        key={dev.id}
                        type="button"
                        onClick={() => { selectDevice(dev.id); setDevicePickerOpen(false); }}
                        className={`w-full flex items-center gap-2.5 rounded-xl border px-3 py-2.5 text-left ${active ? 'border-blue-500/50 bg-blue-50/70 dark:bg-blue-950/40 text-blue-700 dark:text-blue-300' : 'border-gray-200/70 dark:border-zinc-700 bg-white dark:bg-zinc-800/40'}`}
                      >
                        <div className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-xl ${active ? 'bg-blue-600 text-white' : 'bg-gray-100 dark:bg-zinc-700 text-gray-500 dark:text-zinc-400'}`}>
                          <Router size={14} />
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-1.5">
                            <p className="truncate text-xs font-bold">{dev.hostname || dev.ip_address}</p>
                            <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${online ? 'bg-emerald-500' : 'bg-gray-300'}`} />
                          </div>
                          <p className="truncate text-[10px] font-mono text-gray-400 mt-0.5">{dev.ip_address}</p>
                        </div>
                      </button>
                    );
                  })}
                </div>
                <div className="flex items-center justify-between gap-2 border-t border-gray-200/70 dark:border-zinc-800/80 pt-2">
                  <span className="text-[10px] tabular-nums text-gray-400">{pageStart}-{pageEnd} / {deviceTotal || 0}</span>
                  <div className="flex items-center gap-1">
                    <button type="button" aria-label={zh ? '上一页' : 'Previous page'} disabled={devicePage <= 1 || deviceListLoading} onClick={() => setDevicePage((page) => Math.max(1, page - 1))} className="rounded-lg p-1.5 text-gray-400 disabled:opacity-35"><ChevronLeft size={14} /></button>
                    <span className="min-w-[40px] text-center text-[10px] font-semibold tabular-nums text-gray-500">{devicePage} / {totalDevicePages}</span>
                    <button type="button" aria-label={zh ? '下一页' : 'Next page'} disabled={devicePage >= totalDevicePages || deviceListLoading} onClick={() => setDevicePage((page) => Math.min(totalDevicePages, page + 1))} className="rounded-lg p-1.5 text-gray-400 disabled:opacity-35"><ChevronRight size={14} /></button>
                  </div>
                </div>
              </div>
            </MobileBottomSheet>
          </>
        ) : (
        <div className="w-[270px] shrink-0 border-r border-gray-200/70 dark:border-zinc-800/80 bg-gray-50/40 dark:bg-zinc-900/30 flex flex-col overflow-hidden">
          <div className="p-3 border-b border-gray-200/70 dark:border-zinc-800/80 space-y-2.5">
            <form onSubmit={submitDeviceSearch} className="relative">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" size={13} />
              <input
                type="search"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                onKeyDown={handleDeviceSearchKeyDown}
                placeholder={zh ? '输入设备名 / IP...' : 'Search switch / IP...'}
                className="w-full pl-8 pr-3 py-1.5 bg-white dark:bg-zinc-800 border border-gray-200/80 dark:border-zinc-700 rounded-xl text-xs outline-none focus:border-blue-500 text-gray-800 dark:text-zinc-100 placeholder-gray-400 shadow-2xs"
              />
            </form>
            <select
              value={siteFilter}
              onChange={(e) => { setSiteFilter(e.target.value); setDevicePage(1); }}
              className="w-full bg-white dark:bg-zinc-800 border border-gray-200/80 dark:border-zinc-700 rounded-xl px-2.5 py-1.5 text-xs outline-none text-gray-700 dark:text-zinc-200 focus:border-blue-500 shadow-2xs cursor-pointer"
            >
              <option value="all">{zh ? '全部区域' : 'All Sites'}</option>
              {availableSites.map((site) => ( <option key={site.id} value={site.id}>{site.name}</option> ))}
            </select>
            <div className="flex rounded-xl bg-gray-200/60 dark:bg-zinc-800 p-0.5">
              {(['all', 'online', 'offline'] as const).map((status) => (
                <button
                  key={status}
                  type="button"
                  onClick={() => { setStatusFilter(status); setDevicePage(1); }}
                  className={`flex-1 py-1 rounded-lg text-[11px] font-semibold transition-all cursor-pointer ${statusFilter === status ? 'bg-white dark:bg-zinc-700 text-gray-900 dark:text-white shadow-2xs' : 'text-gray-500 dark:text-zinc-400 hover:text-gray-800'}`}
                >
                  {status === 'all' && (zh ? '全部' : 'All')}
                  {status === 'online' && (zh ? '在线' : 'Online')}
                  {status === 'offline' && (zh ? '离线' : 'Offline')}
                </button>
              ))}
            </div>
            <div className="flex items-center justify-between text-[11px] font-medium text-gray-400 px-0.5">
              <span>{deviceListLoading ? (zh ? '正在加载设备…' : 'Loading…') : `${deviceTotal} ${zh ? '台在管网络设备' : 'switches'}`}</span>
            </div>
            {deviceListError && <p className="truncate text-[9px] text-amber-700" title={deviceListError}>{zh ? '列表接口暂时不可用，显示本地缓存' : 'List API unavailable; showing local fallback'}</p>}
          </div>
          <div className="min-h-0 flex-1 flex flex-col p-2">
            <VirtualizedDeviceList
              items={deviceRows}
              getKey={(dev) => dev.id}
              empty={<p className="p-4 text-center text-xs text-gray-400">{deviceListLoading ? (zh ? '加载中…' : 'Loading…') : (zh ? '无匹配设备' : 'No match')}</p>}
              renderItem={(dev) => {
                const online = String(dev.status || '').toLowerCase() === 'online';
                const active = selectedId === dev.id;
                return (
                  <button
                    type="button"
                    onClick={() => selectDevice(dev.id)}
                    className={`w-full flex items-center gap-2.5 rounded-2xl border px-3 py-2.5 text-left transition-all cursor-pointer mb-1.5 ${active ? 'border-blue-500/50 bg-blue-50/70 dark:bg-blue-950/40 text-blue-700 dark:text-blue-300 shadow-2xs' : 'border-transparent bg-white/70 dark:bg-zinc-800/40 hover:border-gray-20 dark:hover:border-zinc-700 hover:bg-white'}`}
                  >
                    <div className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-xl ${active ? 'bg-blue-600 text-white' : 'bg-gray-100 dark:bg-zinc-700 text-gray-500 dark:text-zinc-400'}`}>
                      <Router size={14} />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-1.5">
                        <p className={`truncate text-xs font-bold ${active ? 'text-blue-900 dark:text-blue-100' : 'text-gray-800 dark:text-zinc-200'}`}>
                          {dev.hostname || dev.ip_address}
                        </p>
                        <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${online ? 'bg-emerald-500' : 'bg-gray-300'}`} />
                      </div>
                      <p className="truncate text-[10px] font-mono text-gray-400 mt-0.5">{dev.ip_address}</p>
                    </div>
                  </button>
                );
              }}
            />
            <div className="flex items-center justify-between gap-2 border-t border-gray-200/70 dark:border-zinc-800/80 px-2 py-2 mt-auto">
              <span className="text-[10px] tabular-nums text-gray-400"> {pageStart}-{pageEnd} / {deviceTotal || 0} </span>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  aria-label={zh ? '上一页' : 'Previous page'}
                  disabled={devicePage <= 1 || deviceListLoading}
                  onClick={() => setDevicePage((page) => Math.max(1, page - 1))}
                  className="rounded-lg p-1 text-gray-400 hover:bg-gray-100 dark:hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-35 cursor-pointer"
                >
                  <ChevronLeft size={13} />
                </button>
                <span className="min-w-[40px] text-center text-[10px] font-semibold tabular-nums text-gray-500"> {devicePage} / {totalDevicePages} </span>
                <button
                  type="button"
                  aria-label={zh ? '下一页' : 'Next page'}
                  disabled={devicePage >= totalDevicePages || deviceListLoading}
                  onClick={() => setDevicePage((page) => Math.min(totalDevicePages, page + 1))}
                  className="rounded-lg p-1 text-gray-400 hover:bg-gray-100 dark:hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-35 cursor-pointer"
                >
                  <ChevronRight size={13} />
                </button>
              </div>
            </div>
          </div>
        </div>
        )}
        {/* ── Right: Telemetry details ── */}
        <div className="flex-1 overflow-auto p-3 sm:p-5 space-y-4">
          {!selectedDevice ? (
            <div className="flex h-full items-center justify-center text-sm text-gray-400">
              {deviceListLoading
                ? (zh ? '正在加载网络设备…' : 'Loading network devices…')
                : deviceTotal === 0
                  ? (zh ? '暂无符合条件的网络设备' : 'No matching network devices')
                  : (zh ? '从左侧选择一台网络设备' : 'Select a network device from the left')}
            </div>
          ) : (
            <>
              {/* Header card */}
              <div className="bg-white dark:bg-zinc-900/90 border border-gray-200/70 dark:border-zinc-800/80 flex flex-wrap items-center justify-between gap-3 rounded-2xl p-4 shadow-2xs">
                <div className="flex items-center gap-3.5">
                  <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-50 dark:bg-blue-950/40 text-blue-600 dark:text-blue-400">
                    <Router size={18} />
                  </div>
                  <div>
                    <div className="flex items-center gap-2">
                      <p className="text-base font-bold text-gray-900 dark:text-white">{selectedDevice.hostname || selectedDevice.ip_address}</p>
                      {selectedDevice.sys_name && selectedDevice.sys_name !== selectedDevice.hostname && (
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded-md bg-amber-50 text-amber-700 border border-amber-200 dark:bg-amber-950/40 dark:text-amber-400 dark:border-amber-800/60" title={zh ? 'SNMP 报告的系统名称' : 'SNMP sysName'}>
                          sysName: {selectedDevice.sys_name}
                        </span>
                      )}
                    </div>
                    <p className="text-xs font-mono text-gray-400 mt-0.5"> {selectedDevice.ip_address} · {selectedDevice.platform || 'SNMP Agent'} </p>
                  </div>
                </div>
                <div className="flex items-center gap-3">
                  {canRunSnmpWalk && (
                    <button
                      type="button"
                      onClick={() => onOpenSnmpWalk?.(selectedDevice)}
                      title={zh ? '使用该设备已关联的 SNMP 凭据执行只读 Walk' : 'Run a read-only walk with this device’s linked SNMP credential'}
                      className="flex items-center gap-1.5 rounded-xl border border-cyan-200 bg-cyan-50/80 px-3 py-1.5 text-xs font-semibold text-cyan-800 transition hover:bg-cyan-100 dark:border-cyan-900/70 dark:bg-cyan-950/35 dark:text-cyan-200 dark:hover:bg-cyan-950/55"
                    >
                      <Database size={12} />
                      <span>SNMP Walk</span>
                    </button>
                  )}
                  <div className="flex items-center gap-2 text-xs text-gray-400">
                    <Clock size={13} />
                    {lastSampleAt ? (zh ? `最近采样 ${fmtTime(lastSampleAt)}` : `Last sample ${fmtTime(lastSampleAt)}`) : (zh ? '等待数据' : 'Awaiting data')}
                  </div>
                </div>
              </div>
              {dataError && (
                <div className="rounded-2xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-800 dark:bg-amber-950/40 dark:text-amber-300">
                  {zh ? '本次刷新失败，当前保留上一次有效数据：' : 'Refresh failed; the last valid snapshot is retained: '}{dataError}
                </div>
              )}
              {/* Diagnostics Matrix */}
              <div className="bg-white dark:bg-zinc-900/90 border border-gray-200/70 dark:border-zinc-800/80 rounded-2xl p-4 shadow-2xs">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="text-[10px] font-bold uppercase tracking-[0.16em] text-blue-600 bg-blue-50 px-2 py-0.5 rounded-full"> {zh ? '采集遥测' : 'Telemetry'} </span>
                    <h3 className="text-sm font-bold text-gray-900 dark:text-white"> {zh ? '采集链路与微观诊断' : 'Collection Health & Diagnostics'} </h3>
                  </div>
                  <button
                    type="button"
                    onClick={runCollectionDiagnostics}
                    disabled={diagnosticsLoading}
                    className="flex items-center gap-1.5 px-3 py-1 rounded-xl text-xs font-semibold border border-blue-200 bg-blue-50 text-blue-700 hover:bg-blue-100 transition cursor-pointer disabled:cursor-wait disabled:opacity-60"
                  >
                    <Activity size={12} className={diagnosticsLoading ? 'animate-pulse' : ''} />
                    {diagnosticsLoading ? (zh ? '诊断中…' : 'Diagnosing…') : (zh ? '诊断采集链路' : 'Diagnose Collection')}
                  </button>
                </div>
                {collectionStatus.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-gray-200 dark:border-zinc-800 p-6 text-center text-xs text-gray-400">
                    {zh ? '尚无采集状态；等待下一轮后台采集或执行 SNMP 测试。' : 'No collector state yet. Wait for the next poll or run an SNMP test.'}
                  </div>
                ) : (
                  <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
                    {collectionStatus.map((item) => (
                      <div key={item.collector} className="rounded-xl border border-gray-100 dark:border-zinc-800 bg-gray-50/70 dark:bg-zinc-800/40 p-2.5 flex flex-col justify-between">
                        <div className="flex items-center justify-between gap-1.5">
                          <span className="truncate text-xs font-bold text-gray-800 dark:text-zinc-200">{collectionLabel(item.collector)}</span>
                          <span className={`shrink-0 px-1.5 py-0.2 rounded-md text-[11px] font-bold ${collectionTone(item.effective_status)}`}>
                            {collectionStatusLabel(item.effective_status)}
                          </span>
                        </div>
                        <p className="mt-1.5 truncate text-[10px] text-gray-400 font-mono">
                          {item.last_success_at
                            ? `${zh ? '成功于' : 'Success'} ${fmtTime(item.last_success_at)}`
                            : (item.error_code || (zh ? '尚未成功' : 'No sample'))}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
              {/* Hardware Performance Snapshot */}
              <div className="bg-white dark:bg-zinc-900/90 border border-gray-200/70 dark:border-zinc-800/80 rounded-2xl p-4 shadow-2xs">
                <div className="flex items-center gap-2 mb-3">
                  <span className="text-[10px] font-bold uppercase tracking-[0.16em] text-purple-600 bg-purple-50 px-2 py-0.5 rounded-full"> SNMP </span>
                  <h3 className="text-sm font-bold text-gray-900 dark:text-white"> {zh ? '最新整机状态快照' : 'Latest Hardware Status Snapshot'} </h3>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
                  {HARDWARE_METRICS.map(({ key, icon: Icon, color, zh: nameZh, en: nameEn, unit }) => {
                    const value = snapshotDevice?.[key];
                    const status = unit === null ? hardwareStatus(value) : null;
                    return (
                      <div key={key} className="flex flex-col items-center justify-center p-3.5 rounded-xl border border-gray-100 dark:border-zinc-800 bg-gray-50/70 dark:bg-zinc-800/40">
                        <Icon size={18} className={`${color} mb-1.5`} />
                        <span className="text-[10px] font-semibold text-gray-400">{zh ? nameZh : nameEn}</span>
                        {status ? (
                          <p className={`text-xs font-bold mt-1 px-2 py-0.5 rounded-md ${status.tone}`}>{status.label}</p>
                        ) : (
                          <p className="text-xl font-extrabold text-gray-900 dark:text-white mt-0.5 font-mono">
                            {value != null && Number.isFinite(Number(value)) ? `${value}${unit}` : '--'}
                          </p>
                        )}
                      </div>
                    );
                  })}
                  <div className="flex flex-col items-center justify-center p-3.5 rounded-xl border border-gray-100 dark:border-zinc-800 bg-gray-50/70 dark:bg-zinc-800/40">
                    <Clock size={18} className="text-cyan-500 mb-1.5" />
                    <span className="text-[10px] font-semibold text-gray-400">{zh ? '系统运行时长' : 'System Uptime'}</span>
                    <p className="text-sm font-extrabold text-gray-900 dark:text-white mt-1 font-mono">
                      {formatUptimeSeconds(snapshotDevice?.uptime_seconds, zh ? 'zh' : 'en')}
                    </p>
                  </div>
                </div>
              </div>
              {/* Interface Table */}
              <div className="bg-white dark:bg-zinc-900/90 border border-gray-200/70 dark:border-zinc-800/80 rounded-2xl p-4 shadow-2xs">
                <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-[10px] font-bold uppercase tracking-[0.16em] text-blue-600 bg-blue-50 px-2 py-0.5 rounded-full"> SNMP </span>
                      <h3 className="text-sm font-bold text-gray-900 dark:text-white"> {zh ? '接口流量与错误包统计' : 'Interfaces & Realtime Telemetry'} </h3>
                    </div>
                    <p className="text-[11px] text-gray-400 mt-0.5">
                      {zh
                        ? `仅显示最近 ${REALTIME_WINDOW_MINUTES} 分钟内的 UP 接口；IN/OUT 速率使用 SNMP Counter64 计算，分栏显示丢弃与 CRC 错误。`
                        : `UP interfaces sampled within the last ${REALTIME_WINDOW_MINUTES} minute; IN/OUT rates use SNMP Counter64 byte counters.`}
                    </p>
                  </div>
                  {realtimeData?.summary && (
                    <div className="text-xs font-mono text-gray-500 flex items-center gap-3">
                      <span className="text-blue-600">IN: {fmtRate(Number(realtimeData.summary.in_bps || 0))}</span>
                      <span className="text-orange-600">OUT: {fmtRate(Number(realtimeData.summary.out_bps || 0))}</span>
                      {realtimeData.summary.errors > 0 && <span className="text-rose-500 font-bold">{zh ? '错误' : 'Errors'}: {realtimeData.summary.errors}</span>}
                    </div>
                  )}
                </div>
                {isMobile ? (
                  upInterfaces.length === 0 ? (
                    <div className="rounded-xl border border-gray-100 dark:border-zinc-800 px-4 py-8 text-center text-xs text-gray-400">
                      {zh ? '暂无 UP 接口实时样本' : 'No realtime UP interface samples yet'}
                    </div>
                  ) : (
                    <MobileCardList>
                      {upInterfaces.map((it: any, idx: number) => (
                        <MobileCard
                          key={`${it.interface_name}-${idx}`}
                          title={<span className="font-mono text-xs">{it.interface_name}</span>}
                          badge={<span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300"><span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />UP</span>}
                        >
                          <MobileCardField label="IN / OUT" value={<span className="font-mono"><span className="text-blue-600 dark:text-blue-400">{fmtRate(it.in_bps)}</span> / <span className="text-orange-600 dark:text-orange-400">{fmtRate(it.out_bps)}</span></span>} />
                          <MobileCardField label="BW%" value={<span className="font-mono">{Number(it.bw_in_pct || 0).toFixed(1)}% / {Number(it.bw_out_pct || 0).toFixed(1)}%</span>} />
                          <MobileCardField label="Errors (IN/OUT/CRC)" value={<span className="font-mono text-gray-500">{Number(it.in_errors || 0)} / {Number(it.out_errors || 0)} / {Number(it.fcs_errors || 0)}</span>} />
                        </MobileCard>
                      ))}
                    </MobileCardList>
                  )
                ) : (
                <div className="max-h-[260px] overflow-auto border border-gray-100 dark:border-zinc-800 rounded-xl">
                  <DataTable unstyled exportConfig={{ filename: 'network-interface-health' }} className="nx-data-table nx-data-table--compact">
                    <thead className="bg-gray-50 dark:bg-zinc-800 sticky top-0 backdrop-blur-md">
                      <tr>
                        <th className="px-4 py-2.5 text-left text-[10px] uppercase tracking-wider text-gray-400">{zh ? '接口' : 'Interface'}</th>
                        <th className="px-4 py-2.5 text-left text-[10px] uppercase tracking-wider text-gray-400">{zh ? '状态' : 'Status'}</th>
                        <th className="px-4 py-2.5 text-right text-[10px] uppercase tracking-wider text-gray-400">IN</th>
                        <th className="px-4 py-2.5 text-right text-[10px] uppercase tracking-wider text-gray-400">OUT</th>
                        <th className="px-4 py-2.5 text-right text-[10px] uppercase tracking-wider text-gray-400">IN BW%</th>
                        <th className="px-4 py-2.5 text-right text-[10px] uppercase tracking-wider text-gray-400">OUT BW%</th>
                        <th className="px-4 py-2.5 text-right text-[10px] uppercase tracking-wider text-gray-400">IN errors</th>
                        <th className="px-4 py-2.5 text-right text-[10px] uppercase tracking-wider text-gray-400">OUT errors</th>
                        <th className="px-4 py-2.5 text-right text-[10px] uppercase tracking-wider text-gray-400">CRC/FCS errors</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-100 dark:divide-zinc-800">
                      {upInterfaces.map((it: any, idx: number) => {
                        return (
                          <tr key={`${it.interface_name}-${idx}`} className="hover:bg-gray-50/70 dark:hover:bg-zinc-800/40">
                            <td className="px-4 py-2 font-mono text-gray-900 dark:text-white font-semibold">{it.interface_name}</td>
                            <td className="px-4 py-2">
                              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-bold text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300">
                                <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                                {zh ? 'UP' : 'UP'}
                              </span>
                            </td>
                            <td className="px-4 py-2 text-right font-mono text-blue-600 dark:text-blue-400"> <div>{fmtRate(it.in_bps)}</div> </td>
                            <td className="px-4 py-2 text-right font-mono text-orange-600 dark:text-orange-400"> <div>{fmtRate(it.out_bps)}</div> </td>
                            <td className="px-4 py-2 text-right font-mono text-gray-800 dark:text-zinc-200">{`${Number(it.bw_in_pct || 0).toFixed(1)}%`}</td>
                            <td className="px-4 py-2 text-right font-mono text-gray-800 dark:text-zinc-200">{`${Number(it.bw_out_pct || 0).toFixed(1)}%`}</td>
                            <td className="px-4 py-2 text-right font-mono text-gray-400">{Number(it.in_errors || 0)}</td>
                            <td className="px-4 py-2 text-right font-mono text-gray-400">{Number(it.out_errors || 0)}</td>
                            <td className="px-4 py-2 text-right font-mono text-gray-400">{Number(it.fcs_errors || 0)}</td>
                          </tr>
                        );
                      })}
                      {upInterfaces.length === 0 && (
                        <tr> <td colSpan={9} className="px-4 py-8 text-center text-xs text-gray-400"> {zh ? '暂无 UP 接口实时样本' : 'No realtime UP interface samples yet'} </td> </tr>
                      )}
                    </tbody>
                  </DataTable>
                </div>
                )}
              </div>
              {/* Trend Chart */}
              <div className="bg-white dark:bg-zinc-900/90 border border-gray-200/70 dark:border-zinc-800/80 rounded-2xl p-4 shadow-2xs space-y-3">
                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-[10px] font-bold uppercase tracking-[0.16em] text-blue-600 bg-blue-50 px-2 py-0.5 rounded-full"> {zh ? '性能趋势' : 'Trends'} </span>
                      <h3 className="text-sm font-bold text-gray-900 dark:text-white">{zh ? '流量与包速率趋势' : 'Performance Trends'}</h3>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <select
                      value={trendInterface}
                      onChange={(e) => setTrendInterface(e.target.value)}
                      className="rounded-xl border border-gray-200/80 dark:border-zinc-700 bg-gray-50 dark:bg-zinc-800 px-2.5 py-1 text-xs outline-none text-gray-700 dark:text-zinc-200 cursor-pointer"
                      title={zh ? '接口选择' : 'Select Interface'}
                    >
                      <option value="">{zh ? '整机吞吐量' : 'Device Total'}</option>
                      {interfaceOptions.map((name: string) => ( <option key={name} value={name}>{name}</option> ))}
                    </select>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {trendMetricDefs.map((m) => {
                    const active = trendMetrics.includes(m.key);
                    return (
                      <button
                        key={m.key}
                        type="button"
                        onClick={() => toggleTrendMetric(m.key)}
                        className={`inline-flex items-center gap-1.5 rounded-xl px-2.5 py-1 text-xs font-semibold transition-all cursor-pointer ${active ? 'bg-gray-900 text-white dark:bg-white dark:text-zinc-900 shadow-2xs' : 'bg-gray-100 dark:bg-zinc-800 text-gray-600 dark:text-zinc-300 hover:bg-gray-200'}`}
                      >
                        <span className={`h-1.5 w-1.5 rounded-full ${!active ? 'bg-gray-400' : 'bg-current'}`} />
                        {m.short}
                      </button>
                    );
                  })}
                </div>
                <div className="h-[240px] min-h-[240px] min-w-0 rounded-xl border border-gray-100 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-2">
                  {loading && trendData.length === 0 ? (
                    <div className="h-full flex flex-col items-center justify-center gap-2 text-xs text-gray-400">
                      <RefreshCw size={18} className="animate-spin text-blue-600" />
                      {zh ? '加载遥测趋势...' : 'Loading trends...'}
                    </div>
                  ) : trendData.length === 0 ? (
                    <div className="h-full flex flex-col items-center justify-center gap-2 text-center text-xs text-gray-400">
                      <Database size={22} className="opacity-40" />
                      <p className="font-medium">{zh ? '暂无流量趋势数据' : 'No trend data yet'}</p>
                    </div>
                  ) : (
                    <ResponsiveContainer width="100%" height="100%" minWidth={240} minHeight={200}>
                      <AreaChart data={trendData} margin={{ top: 8, right: 16, left: 8, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="2 4" vertical={false} stroke={ct.gridAlt} />
                        <XAxis dataKey="ts" axisLine={false} tickLine={false} tick={{ fontSize: 9, fill: ct.axisAlt }} tickFormatter={(v) => fmtTime(String(v))} minTickGap={40} />
                        {hasThroughputMetric && (
                          <YAxis
                            yAxisId="throughput"
                            width={75}
                            axisLine={false}
                            tickLine={false}
                            tick={{ fontSize: 9, fill: ct.axisAlt }}
                            tickFormatter={(v) => fmtRate(Number(v))}
                          />
                        )}
                        {hasCountMetric && (
                          <YAxis
                            yAxisId="count"
                            width={60}
                            orientation="right"
                            axisLine={false}
                            tickLine={false}
                            tick={{ fontSize: 9, fill: ct.axisAlt }}
                            tickFormatter={(v) => Number(v || 0).toLocaleString()}
                          />
                        )}
                        <Tooltip
                          contentStyle={{ borderRadius: 12, border: 'none', padding: '8px 12px', background: ct.tooltipBg, color: ct.tooltipText, boxShadow: ct.tooltipShadow, fontSize: '11px' }}
                          labelFormatter={(v) => fmtFullTime(String(v))}
                          formatter={(v: any, _n: any, entry: any) => {
                            const mk = String(entry?.dataKey || '');
                            const def = trendMetricMap[mk as keyof typeof trendMetricMap];
                            if (v == null || !Number.isFinite(Number(v))) return ['--', def?.short || mk];
                            if (def?.unit === 'bps') return [fmtRate(Number(v)), def.short];
                            return [Number(v).toLocaleString() + ` ${def?.unit || ''}`, def?.short || mk];
                          }}
                        />
                        {selectedMetricDefs.map((m) => (
                          <Area
                            key={m.key}
                            type="monotone"
                            dataKey={m.key}
                            yAxisId={m.unit === 'bps' ? 'throughput' : 'count'}
                            stroke={m.color}
                            fill={`${m.color}14`}
                            strokeWidth={1.8}
                            name={m.short}
                            isAnimationActive={false}
                            connectNulls
                          />
                        ))}
                      </AreaChart>
                    </ResponsiveContainer>
                  )}
                </div>
              </div>
              {/* Alert History Timeline */}
              <div className="bg-white dark:bg-zinc-900/90 border border-gray-200/70 dark:border-zinc-800/80 rounded-2xl overflow-hidden shadow-2xs">
                <div className="px-4 py-3 border-b border-gray-200/70 dark:border-zinc-800/80 flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="text-sm font-bold text-gray-900 dark:text-white">{zh ? '设备告警时间线' : 'Device Alert Timeline'}</h3>
                    <p className="text-xs text-gray-400">{zh ? '当前设备发生的活跃与历史告警记录' : 'Active and history alerts for this device'}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    <select
                      value={alertsSeverity}
                      onChange={(e) => { setAlertsSeverity(e.target.value); setAlertsPage(1); }}
                      className="bg-gray-50 dark:bg-zinc-800 border border-gray-200 dark:border-zinc-700 rounded-xl px-2.5 py-1 text-xs outline-none text-gray-700 dark:text-zinc-200 cursor-pointer"
                    >
                      <option value="all">{zh ? '全部级别' : 'All Severities'}</option>
                      <option value="critical">{zh ? '严重' : 'Critical'}</option>
                      <option value="major">{zh ? '主要' : 'Major'}</option>
                      <option value="warning">{zh ? '次要' : 'Minor'}</option>
                    </select>
                    <select
                      value={alertsPhase}
                      onChange={(e) => { setAlertsPhase(e.target.value); setAlertsPage(1); }}
                      className="bg-gray-50 dark:bg-zinc-800 border border-gray-200 dark:border-zinc-700 rounded-xl px-2.5 py-1 text-xs outline-none text-gray-700 dark:text-zinc-200 cursor-pointer"
                    >
                      <option value="all">{zh ? '全部阶段' : 'All Phases'}</option>
                      <option value="active">{zh ? '告警中' : 'Active'}</option>
                      <option value="recovered">{zh ? '已恢复' : 'Recovered'}</option>
                    </select>
                  </div>
                </div>
                {isMobile ? (
                  <div className="p-3">
                    {alerts.length === 0 ? (
                      <p className="py-8 text-center text-xs text-gray-400">{zh ? '暂无告警记录' : 'No alerts recorded'}</p>
                    ) : (
                      <MobileCardList>
                        {alerts.map((a) => {
                          const sev = String(a.severity).toLowerCase();
                          const isRecovered = a.resolved_at !== null;
                          return (
                            <MobileCard
                              key={a.id}
                              title={a.title}
                              subtitle={fmtFullTime(a.created_at)}
                              badge={
                                <span className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${sev === 'critical' ? 'bg-rose-50 text-rose-700' : sev === 'major' ? 'bg-amber-50 text-amber-700' : 'bg-blue-50 text-blue-700'}`}>
                                  {sev === 'critical' ? (zh ? '严重' : 'Critical') : sev === 'major' ? (zh ? '主要' : 'Major') : (zh ? '次要' : 'Minor')}
                                </span>
                              }
                            >
                              <MobileCardField label={zh ? '状态' : 'Phase'} value={<span className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${isRecovered ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'}`}>{isRecovered ? (zh ? '已恢复' : 'Recovered') : (zh ? '告警中' : 'Active')}</span>} />
                              {a.message && <p className="text-xs text-gray-500 dark:text-zinc-400 break-words">{a.message}</p>}
                              {a.resolved_at && <MobileCardField label={zh ? '恢复时间' : 'Recovered'} value={fmtFullTime(a.resolved_at)} />}
                            </MobileCard>
                          );
                        })}
                      </MobileCardList>
                    )}
                  </div>
                ) : (
                <div className="overflow-auto max-h-[240px]">
                  <DataTable unstyled exportConfig={{ filename: 'network-alert-events', language: zh ? 'zh' : 'en', disabled: loading || !alertTotal, exportData: exportAllAlerts }} className="nx-data-table nx-data-table--compact">
                    <thead className="bg-gray-50 dark:bg-zinc-800 sticky top-0">
                      <tr>
                        <th className="px-4 py-2 text-left text-[10px] uppercase tracking-wider text-gray-400">{zh ? '发生时间' : 'Time'}</th>
                        <th className="px-4 py-2 text-left text-[10px] uppercase tracking-wider text-gray-400">{zh ? '级别' : 'Severity'}</th>
                        <th className="px-4 py-2 text-left text-[10px] uppercase tracking-wider text-gray-400">{zh ? '状态' : 'Phase'}</th>
                        <th className="px-4 py-2 text-left text-[10px] uppercase tracking-wider text-gray-400">{zh ? '告警项' : 'Title'}</th>
                        <th className="px-4 py-2 text-left text-[10px] uppercase tracking-wider text-gray-400">{zh ? '详情' : 'Message'}</th>
                        <th className="px-4 py-2 text-left text-[10px] uppercase tracking-wider text-gray-400">{zh ? '恢复时间' : 'Recovered At'}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-100 dark:divide-zinc-800">
                      {alerts.map((a) => {
                        const sev = String(a.severity).toLowerCase();
                        const isRecovered = a.resolved_at !== null;
                        return (
                          <tr key={a.id} className="hover:bg-gray-50/70 dark:hover:bg-zinc-800/40">
                            <td className="px-4 py-2 text-gray-400 whitespace-nowrap">{fmtFullTime(a.created_at)}</td>
                            <td className="px-4 py-2">
                              <span className={`text-[11px] font-bold px-2 py-0.5 rounded-full ${sev === 'critical' ? 'bg-rose-50 text-rose-700' : sev === 'major' ? 'bg-amber-50 text-amber-700' : 'bg-blue-50 text-blue-700'}`}>
                                {sev === 'critical' ? (zh ? '严重' : 'Critical') : sev === 'major' ? (zh ? '主要' : 'Major') : (zh ? '次要' : 'Minor')}
                              </span>
                            </td>
                            <td className="px-4 py-2">
                              <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-bold ${isRecovered ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'}`}>
                                {isRecovered ? (zh ? '已恢复' : 'Recovered') : (zh ? '告警中' : 'Active')}
                              </span>
                            </td>
                            <td className="px-4 py-2 font-semibold text-gray-800 dark:text-zinc-200 max-w-[150px] truncate">{a.title}</td>
                            <td className="px-4 py-2 text-gray-400 max-w-[200px] truncate">{a.message}</td>
                            <td className="px-4 py-2 text-gray-400 whitespace-nowrap">{a.resolved_at ? fmtFullTime(a.resolved_at) : '-'}</td>
                          </tr>
                        );
                      })}
                      {alerts.length === 0 && (
                        <tr> <td colSpan={6} className="px-4 py-8 text-center text-xs text-gray-400"> {zh ? '暂无告警记录' : 'No alerts recorded'} </td> </tr>
                      )}
                    </tbody>
                  </DataTable>
                </div>
                )}
                {alertTotal > 10 && (
                  <div className="flex flex-col gap-3 px-5 py-3 border-t border-gray-200/70 dark:border-zinc-800/80 lg:flex-row lg:items-center lg:justify-between">
                    <p className="text-[10px] font-bold uppercase text-gray-400 tracking-widest">
                      {zh ? `第 ${(alertsPage - 1) * 10 + 1}-${Math.min(alertsPage * 10, alertTotal)} 条 / 共 ${alertTotal} 条` : `${(alertsPage - 1) * 10 + 1}-${Math.min(alertsPage * 10, alertTotal)} / ${alertTotal}`}
                    </p>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={alertsPage === 1}
                        onClick={() => setAlertsPage((p) => p - 1)}
                        className="inline-flex h-7 items-center gap-1 rounded-lg border border-gray-200/80 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-2 text-[11px] font-semibold text-gray-600 dark:text-zinc-300 hover:bg-gray-50 transition-all cursor-pointer disabled:opacity-30"
                      >
                        <ChevronLeft size={13} />
                      </button>
                      <span className="text-xs font-bold px-2 text-gray-700 dark:text-zinc-300">{alertsPage} / {Math.ceil(alertTotal / 10)}</span>
                      <button
                        type="button"
                        disabled={alertsPage >= Math.ceil(alertTotal / 10)}
                        onClick={() => setAlertsPage((p) => p + 1)}
                        className="inline-flex h-7 items-center gap-1 rounded-lg border border-gray-200/80 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-2 text-[11px] font-semibold text-gray-600 dark:text-zinc-300 hover:bg-gray-50 transition-all cursor-pointer disabled:opacity-30"
                      >
                        <ChevronRight size={13} />
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

export default NetworkMonitoring;

