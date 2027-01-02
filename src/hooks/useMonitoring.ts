import { useCallback, useEffect, useRef, useState } from 'react';
import { useMonitoringStore } from '../store/monitoringStore';
import { apiRequest, authHeaders, buildQueryString } from '../api/http';
import type { OutboundTarget } from '../types/outbound';
import type {
  DeviceHealthHistoryResponse,
  MonitoringHealthDevicesResponse,
  MonitoringIncident,
  MonitoringIncidentImpact,
  MonitoringIncidentListResponse,
  MonitoringPlaybookRecommendationsResponse,
} from '../types';

interface UseMonitoringProps { isAuthenticated: boolean; activeTab: string; language: string; pollOutbound?: boolean; healthHistoryRange?: number; pageManaged?: boolean; pollHost?: boolean; autoRefresh?: boolean; }

const isAbortError = (error: unknown): boolean => Boolean(error && typeof error === 'object' && (error as { name?: string }).name === 'AbortError');

const monFetch = async <T = any>(url: string, init: RequestInit = {}, fallbackError = 'Request failed'): Promise<T> => {
  const hasJsonBody = typeof init.body === 'string' && init.body.length > 0;
  const resp = await fetch(url, {
    ...init,
    headers: { ...authHeaders(hasJsonBody || init.method === 'POST' || init.method === 'PATCH'), ...(init.headers as Record<string, string> | undefined) },
  });
  const payload = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const detail = payload?.detail?.message || payload?.detail;
    const error = new Error(detail ? String(detail) : fallbackError) as Error & { status: number };
    error.status = resp.status;
    throw error;
  }
  return payload as T;
};

const monFetchNullable = async <T = any>(url: string, signal?: AbortSignal): Promise<T | null> => {
  try {
    const resp = await fetch(url, { signal, headers: authHeaders() });
    return resp.ok ? (await resp.json()) as T : null;
  } catch (error) {
    if (isAbortError(error)) return null;
    return null;
  }
};

/**
 * Visibility-aware polling effect with automatic AbortController cancellation.
 * Immediately invokes `run(signal, true)` when active, and pauses interval ticks while `document.hidden === true`.
 */
function useVisibilityPoll(
  enabled: boolean,
  visible: boolean,
  intervalMs: number,
  run: (signal: AbortSignal, initial: boolean) => void | Promise<unknown>,
  deps: readonly unknown[],
  maxPendingMs = 0,
) {
  useEffect(() => {
    if (!enabled) return;
    let controller: AbortController | null = null;
    let pendingUntil = 0;
    const tick = (initial: boolean) => {
      if (Date.now() < pendingUntil) return;
      controller?.abort();
      const current = new AbortController();
      controller = current;
      const request = run(current.signal, initial);
      if (maxPendingMs && request) {
        pendingUntil = Date.now() + maxPendingMs;
        void request.finally(() => {
          if (controller === current) pendingUntil = 0;
        });
      }
    };
    tick(true);
    if (!visible || (typeof document !== 'undefined' && document.hidden)) {
      return () => { controller?.abort(); };
    }
    const timer = window.setInterval(() => { if (typeof document !== 'undefined' && document.hidden) return; tick(false); }, intervalMs);
    return () => { window.clearInterval(timer); controller?.abort(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, visible, intervalMs, maxPendingMs, ...deps]);
}

export const useMonitoring = ({isAuthenticated, activeTab, language, pollOutbound = true, healthHistoryRange = 24, pageManaged = false, pollHost = true, autoRefresh = true}: UseMonitoringProps) => {
  const pageActive = isAuthenticated && activeTab === 'monitoring' && !pageManaged;
  const refreshEnabled = useRef(autoRefresh);
  useEffect(() => { refreshEnabled.current = autoRefresh; }, [autoRefresh]);
  const store = useMonitoringStore();
  const {
    monitorSearch,
    monitorSelectedDevice,
    monitorTrendInterface,
    monitorTrendResolution,
    monitorTrendRange,
    monitorAlertsSeverity,
    monitorAlertsPhase,
    monitorPageVisible,
    outboundHistoryHours,
    setMonitorSearchResults,
    setMonitorSearching,
    setMonitorOverview,
    setMonitorHealthHistory,
    setMonitorRealtime,
    setMonitorTrend,
    setMonitorTrendInterface,
    setMonitorTrendStartInput,
    setMonitorTrendEndInput,
    setMonitorTrendRange,
    setMonitorTrendZoom,
    setMonitorTrendDragStart,
    setMonitorTrendDragEnd,
    setMonitorAlerts,
    setMonitorAlertTotal,
    setMonitorAlertsPage,
    setMonitorIncidents,
    setMonitorIncidentTotal,
    setMonitorLoading,
    setMonitorPageVisible,
    setHostResources,
    setOutboundHealth,
    setOutboundLoading,
    setOutboundTargetHistory,
    setOutboundTargetHistoryLoading,
    resetMonitoringState,
  } = store;
  const monitorRequestEpochRef = useRef(0);
  const overviewRequestSequenceRef = useRef(0);
  const [monitorOverviewLoading, setMonitorOverviewLoading] = useState( isAuthenticated && ['monitoring', 'health'].includes(activeTab), );
  const [monitorOverviewError, setMonitorOverviewError] = useState<{ status: number | null; message: string; permissionDenied: boolean; } | null>(null);
  const [monitorOverviewUpdatedAt, setMonitorOverviewUpdatedAt] = useState<Date | null>(null);
  const fetchMonitoringOverview = useCallback(async (forceRefresh = false, signal?: AbortSignal) => {
    const requestSequence = ++overviewRequestSequenceRef.current;
    const reqEpoch = monitorRequestEpochRef.current;
    setMonitorOverviewLoading(true);
    try {
      const payload = await apiRequest<Record<string, unknown>>(
        `/api/monitoring/overview${forceRefresh ? '?force_refresh=1' : ''}`,
        { signal, priority: forceRefresh ? 'high' : 'auto' },
      );
      if (requestSequence !== overviewRequestSequenceRef.current || reqEpoch !== monitorRequestEpochRef.current) return;
      setMonitorOverview(payload);
      setMonitorOverviewError(null);
      setMonitorOverviewUpdatedAt(new Date());
    } catch (error) {
      if (isAbortError(error) || requestSequence !== overviewRequestSequenceRef.current || reqEpoch !== monitorRequestEpochRef.current) return;
      const status = typeof error === 'object' && error !== null && 'status' in error ? Number((error as { status?: unknown }).status) || null : null;
      const permissionDenied = status === 401 || status === 403;
      const zh = language === 'zh';
      const message = status === 401
        ? (zh ? '登录状态已失效，请重新登录后加载监控数据。' : 'Your session has expired. Sign in again to load monitoring data.')
        : status === 403
          ? (zh ? '你没有权限查看监控概览。' : 'You do not have permission to view the monitoring overview.')
          : (zh ? '无法加载监控概览，请重试。' : 'Unable to load the monitoring overview. Retry to check again.');
      setMonitorOverviewError({ status, message, permissionDenied });
    } finally {
      if (requestSequence === overviewRequestSequenceRef.current && reqEpoch === monitorRequestEpochRef.current) {
        setMonitorOverviewLoading(false);
      }
    }
  }, [language, setMonitorOverview]);
  useEffect(() => () => { overviewRequestSequenceRef.current += 1; }, []);
  const fetchHostResources = useCallback(async (signal?: AbortSignal) => {
    try {
      const resp = await fetch('/api/health/resources', { signal, headers: authHeaders() });
      if (!resp.ok) {
        if (resp.status === 401 || resp.status === 403) setHostResources(null);
        return;
      }
      setHostResources(await resp.json());
    } catch (error) {
      if (isAbortError(error)) return;
    }
  }, [setHostResources]);
  const fetchMonitoringHealthHistory = useCallback(async (rangeHours = 24, signal?: AbortSignal) => {
    const payload = await monFetchNullable<DeviceHealthHistoryResponse>(`/api/device-health/history?range_hours=${rangeHours}`, signal);
    if (payload && !signal?.aborted) setMonitorHealthHistory(payload);
    return payload;
  }, [setMonitorHealthHistory]);
  const fetchMonitoringCollectionStatus = useCallback(
    (signal?: AbortSignal, anomalyLimit?: number) => monFetch<{ items: any[]; summary?: Record<string, unknown> }>(
      '/api/monitoring/collection-status' + (anomalyLimit ? '?anomaly_limit=' + anomalyLimit : ''),
      { signal }, 'Unable to load collection status'),
    [],
  );
  const fetchMonitoringHealthDevices = useCallback(async (filters: {
    health_status?: string;
    availability_status?: string;
    collection_status?: string;
    site?: string;
    role?: string;
    severity?: string;
    problem_type?: string;
    limit?: number;
    offset?: number;
  } = {}, signal?: AbortSignal) => {
    const { limit = 200, offset = 0, ...criteria } = filters;
    const query: Record<string, string | number> = {};
    for (const [key, value] of Object.entries(criteria)) {
      if (value && value !== 'all') query[key] = value;
    }
    query.limit = Math.min(500, Math.max(1, Number.isFinite(limit) ? Math.trunc(limit) : 200));
    query.offset = Math.max(0, Number.isFinite(offset) ? Math.trunc(offset) : 0);
    return monFetch<MonitoringHealthDevicesResponse>(
      `/api/monitoring/health-devices${buildQueryString(query)}`,
      { signal },
      'Unable to load health drilldown',
    );
  }, []);
  const fetchMonitoringIncidentPlaybookRecommendations = useCallback(
    (incidentId: string, signal?: AbortSignal) =>
      incidentId
        ? monFetchNullable<MonitoringPlaybookRecommendationsResponse>(`/api/monitoring/incidents/${encodeURIComponent(incidentId)}/playbook-recommendations`, signal)
        : Promise.resolve(null),
    [],
  );
  const runMonitoringIncidentPlaybook = useCallback(
    (incidentId: string, scenarioId: string, variables: Record<string, unknown> = {}) =>
      monFetch<{ execution_id?: string; status?: string; scenario_id?: string; platform?: string; read_only?: boolean }>(
        `/api/monitoring/incidents/${encodeURIComponent(incidentId)}/playbooks/execute`,
        { method: 'POST', body: JSON.stringify({ scenario_id: scenarioId, variables }) },
        'Unable to start incident Playbook',
      ),
    [],
  );
  const fetchOutboundHealth = useCallback(async (signal?: AbortSignal, historyHours?: number) => {
    const range = historyHours ?? useMonitoringStore.getState().outboundHistoryHours;
    const payload = await monFetchNullable(`/api/monitoring/outbound-status?history_hours=${range}`, signal);
    if (payload) setOutboundHealth(payload);
    return payload;
  }, [setOutboundHealth]);
  const triggerOutboundProbe = useCallback(async () => {
    setOutboundLoading(true);
    try {
      const payload = await monFetch('/api/monitoring/outbound-trigger', { method: 'POST' }, 'Outbound probe failed');
      await fetchOutboundHealth();
      return payload;
    } finally {
      setOutboundLoading(false);
    }
  }, [fetchOutboundHealth, setOutboundLoading]);
  const saveOutboundTarget = useCallback(async (target: Partial<OutboundTarget>) => {
    const payload = await monFetch(
      target.id ? `/api/monitoring/outbound-targets/${encodeURIComponent(target.id)}` : '/api/monitoring/outbound-targets',
      { method: target.id ? 'PATCH' : 'POST', body: JSON.stringify(target) },
      'Unable to save target',
    );
    await fetchOutboundHealth();
    return payload;
  }, [fetchOutboundHealth]);
  const deleteOutboundTarget = useCallback(async (targetId: string) => {
    await monFetch(`/api/monitoring/outbound-targets/${encodeURIComponent(targetId)}`, { method: 'DELETE' }, 'Unable to delete target');
    await fetchOutboundHealth();
  }, [fetchOutboundHealth]);
  const fetchOutboundTargetHistory = useCallback(async (
    targetId: string,
    signal?: AbortSignal,
    historyHours?: number,
    startTime?: string,
    endTime?: string,
  ) => {
    if (!targetId) return null;
    setOutboundTargetHistoryLoading(true);
    try {
      const qs = startTime && endTime
        ? buildQueryString({ start_time: startTime, end_time: endTime })
        : buildQueryString({ history_hours: historyHours ?? useMonitoringStore.getState().outboundHistoryHours });
      const payload = await monFetchNullable(`/api/monitoring/outbound-targets/${encodeURIComponent(targetId)}/history${qs}`, signal);
      if (payload) setOutboundTargetHistory(payload);
      return payload;
    } finally {
      setOutboundTargetHistoryLoading(false);
    }
  }, [setOutboundTargetHistory, setOutboundTargetHistoryLoading]);
  const fetchMonitoringAlerts = useCallback(async (signal?: AbortSignal) => {
    const reqEpoch = monitorRequestEpochRef.current;
    const state = useMonitoringStore.getState();
    const qs = buildQueryString({
      page: state.monitorAlertsPage,
      page_size: state.monitorAlertsPageSize,
      severity: state.monitorAlertsSeverity,
      phase: state.monitorAlertsPhase,
      device_id: state.monitorSelectedDevice?.id,
    });
    const data = await monFetchNullable<{ items?: any[]; total?: number }>(`/api/monitoring/alerts${qs}`, signal);
    if (signal?.aborted || !data || reqEpoch !== monitorRequestEpochRef.current) return;
    setMonitorAlerts(Array.isArray(data.items) ? data.items : []);
    setMonitorAlertTotal(typeof data.total === 'number' ? data.total : 0);
  }, [setMonitorAlerts, setMonitorAlertTotal]);
  const fetchMonitoringIncidents = useCallback(async (signal?: AbortSignal) => {
    const reqEpoch = monitorRequestEpochRef.current;
    const data = await monFetchNullable<MonitoringIncidentListResponse>('/api/monitoring/incidents?status=active&page=1&page_size=8', signal);
    if (signal?.aborted || !data || reqEpoch !== monitorRequestEpochRef.current) return;
    setMonitorIncidents(Array.isArray(data.items) ? data.items : []);
    setMonitorIncidentTotal(typeof data.total === 'number' ? data.total : 0);
  }, [setMonitorIncidentTotal, setMonitorIncidents]);
  const fetchMonitoringIncidentDetail = useCallback(async (incidentId: string, signal?: AbortSignal) => {
    if (!incidentId) return null;
    const payload = await monFetchNullable<{ item?: MonitoringIncident }>(`/api/monitoring/incidents/${encodeURIComponent(incidentId)}`, signal);
    return payload?.item || null;
  }, []);
  const fetchMonitoringIncidentImpact = useCallback(
    (incidentId: string, signal?: AbortSignal) =>
      incidentId
        ? monFetchNullable<MonitoringIncidentImpact>(`/api/monitoring/incidents/${encodeURIComponent(incidentId)}/impact`, signal)
        : Promise.resolve(null),
    [],
  );
  const runMonitoringDeviceDiagnostics = useCallback(
    (deviceId: string, incidentId?: string) =>
      deviceId
        ? monFetch(
            `/api/monitoring/device/${encodeURIComponent(deviceId)}/diagnostics${buildQueryString({ incident_id: incidentId })}`,
            { method: 'POST' },
            'Unable to diagnose collection',
          )
        : Promise.resolve(null),
    [],
  );
  const updateMonitoringIncident = useCallback(async (
    incidentId: string,
    action: 'acknowledge' | 'assign' | 'resolve',
    body: Record<string, string>,
  ) => {
    const payload = await monFetch<{ item?: MonitoringIncident }>(
      `/api/monitoring/incidents/${encodeURIComponent(incidentId)}/${action}`,
      { method: 'POST', body: JSON.stringify(body) },
      'Unable to update incident',
    );
    await fetchMonitoringIncidents();
    return payload.item;
  }, [fetchMonitoringIncidents]);
  const fetchMonitoringRealtime = useCallback(async (deviceId: string, signal?: AbortSignal) => {
    const reqEpoch = monitorRequestEpochRef.current;
    const payload = await monFetch(`/api/monitoring/device/${deviceId}/realtime?window_minutes=15&limit=1000`, { signal }, 'realtime fetch failed');
    if (reqEpoch !== monitorRequestEpochRef.current) throw new Error('stale monitoring realtime response');
    return payload;
  }, []);
  const fetchMonitoringTrend = useCallback(async (
    deviceId: string,
    interfaceName?: string,
    resolution: '1m' | '5m' = '1m',
    range?: { start_time?: string; end_time?: string },
    signal?: AbortSignal,
  ) => {
    const reqEpoch = monitorRequestEpochRef.current;
    const qs = buildQueryString({
      range_hours: 24,
      resolution,
      interface_name: (interfaceName || '').trim() || undefined,
      start_time: range?.start_time,
      end_time: range?.end_time,
    });
    const payload = await monFetch(`/api/monitoring/device/${deviceId}/trend${qs}`, { signal }, 'trend fetch failed');
    if (reqEpoch !== monitorRequestEpochRef.current) throw new Error('stale monitoring trend response');
    return payload;
  }, []);
  // Reset monitoring state when leaving monitoring tab
  useEffect(() => {
    monitorRequestEpochRef.current += 1;
    if (['monitoring', 'outbound-monitoring', 'health'].includes(activeTab)) return;
    resetMonitoringState();
  }, [activeTab, resetMonitoringState]);
  // Page visibility tracking
  useEffect(() => {
    const handleVisibilityChange = () => setMonitorPageVisible(document.visibilityState === 'visible');
    handleVisibilityChange();
    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => document.removeEventListener('visibilitychange', handleVisibilityChange);
  }, [setMonitorPageVisible]);
  // Visibility-aware polling loops (paused automatically when document.hidden === true)
  useVisibilityPoll(isAuthenticated && pollHost, monitorPageVisible, 30000, (s) => fetchHostResources(s), [fetchHostResources]);
  useVisibilityPoll(
    pageActive || (isAuthenticated && activeTab === 'health'),
    monitorPageVisible,
    5000,
    (s, initial) => { if (initial || refreshEnabled.current) return fetchMonitoringOverview(initial, s); },
    [activeTab, fetchMonitoringOverview],
    30000,
  );
  useVisibilityPoll(
    pageActive,
    monitorPageVisible,
    30000,
    (s, initial) => { if (initial || refreshEnabled.current) return fetchMonitoringHealthHistory(healthHistoryRange, s); },
    [activeTab, fetchMonitoringHealthHistory, healthHistoryRange],
  );
  useVisibilityPoll(
    isAuthenticated && pollOutbound && ['monitoring', 'outbound-monitoring'].includes(activeTab),
    monitorPageVisible,
    30000,
    (s) => fetchOutboundHealth(s, useMonitoringStore.getState().outboundHistoryHours),
    [activeTab, fetchOutboundHealth, outboundHistoryHours, pollOutbound],
  );
  useVisibilityPoll(pageActive, monitorPageVisible, 10000, (s, initial) => { if (initial || refreshEnabled.current) return fetchMonitoringAlerts(s); }, [activeTab, fetchMonitoringAlerts]);
  useVisibilityPoll(pageActive, monitorPageVisible, 10000, (s, initial) => { if (initial || refreshEnabled.current) return fetchMonitoringIncidents(s); }, [activeTab, fetchMonitoringIncidents]);
  useEffect(() => { setMonitorAlertsPage(1); }, [monitorAlertsSeverity, monitorAlertsPhase, monitorSelectedDevice?.id, setMonitorAlertsPage]);
  // Debounced device search
  useEffect(() => {
    if (!pageActive) return;
    const q = monitorSearch.trim();
    if (!q) {
      setMonitorSearchResults([]);
      setMonitorSearching(false);
      return;
    }
    let cancelled = false;
    let searchController: AbortController | null = null;
    setMonitorSearching(true);
    const timer = window.setTimeout(async () => {
      try {
        searchController = new AbortController();
        const data = await monFetchNullable<{ items?: any[] }>(`/api/monitoring/search-devices${buildQueryString({ q, limit: 20 })}`, searchController.signal);
        if (!cancelled && data) setMonitorSearchResults(Array.isArray(data.items) ? data.items : []);
      } catch (error) {
        if (!isAbortError(error) && !cancelled) setMonitorSearchResults([]);
      } finally {
        if (!cancelled) setMonitorSearching(false);
      }
    }, 350);
    return () => { cancelled = true; window.clearTimeout(timer); searchController?.abort(); };
  }, [pageActive, monitorSearch, setMonitorSearchResults, setMonitorSearching]);
  const lastDetailDevice = useRef<string | null>(null);
  // Realtime + trend polling for selected device
  useEffect(() => {
    if (pageManaged) return;
    if (!pageActive || !monitorSelectedDevice?.id) {
      lastDetailDevice.current = null;
      setMonitorLoading(false);
      setMonitorRealtime(null);
      setMonitorTrend(null);
      return;
    }
    const id = monitorSelectedDevice.id;
    if (lastDetailDevice.current !== id) {
      lastDetailDevice.current = id;
      setMonitorRealtime(null);
      setMonitorTrend(null);
    }
    const controller = new AbortController();
    const { signal } = controller;
    const load = <T,>(read: () => Promise<T>, apply: (value: T | null) => void) => {
      let pending = false;
      return async (initial: boolean) => {
        if (pending || signal.aborted || (!initial && (!refreshEnabled.current || document.hidden))) return;
        pending = true;
        try {
          const value = await read();
          if (!signal.aborted) apply(value);
        } catch (error) {
          if (initial && !signal.aborted && !isAbortError(error)) apply(null);
        } finally {
          pending = false;
        }
      };
    };
    const realtime = load(() => fetchMonitoringRealtime(id, signal), setMonitorRealtime);
    const trend = load(() => fetchMonitoringTrend(id, monitorTrendInterface, monitorTrendResolution, monitorTrendRange, signal), setMonitorTrend);
    setMonitorLoading(true);
    void Promise.all([realtime(true), trend(true)]).finally(() => {
      if (!signal.aborted) setMonitorLoading(false);
    });
    if (!monitorPageVisible || document.hidden) return () => controller.abort();
    const realtimeTimer = window.setInterval(() => void realtime(false), 5000);
    const trendTimer = window.setInterval(() => void trend(false), 60000);
    return () => {
      controller.abort();
      window.clearInterval(realtimeTimer);
      window.clearInterval(trendTimer);
    };
  }, [
    pageManaged, pageActive, monitorSelectedDevice?.id,
    monitorTrendInterface, monitorTrendResolution,
    monitorTrendRange.start_time, monitorTrendRange.end_time,
    fetchMonitoringRealtime, fetchMonitoringTrend, monitorPageVisible,
    setMonitorRealtime, setMonitorTrend, setMonitorLoading,
  ]);
  useEffect(() => {
    setMonitorTrendInterface('');
    setMonitorTrendStartInput('');
    setMonitorTrendEndInput('');
    setMonitorTrendRange({});
  }, [monitorSelectedDevice?.id, setMonitorTrendInterface, setMonitorTrendStartInput, setMonitorTrendEndInput, setMonitorTrendRange]);
  useEffect(() => {
    setMonitorTrendZoom(null);
    setMonitorTrendDragStart(null);
    setMonitorTrendDragEnd(null);
  }, [monitorSelectedDevice?.id, monitorTrendInterface, monitorTrendResolution, setMonitorTrendZoom, setMonitorTrendDragStart, setMonitorTrendDragEnd]);
  return {
    ...store,
    fetchMonitoringOverview,
    monitorOverviewLoading,
    monitorOverviewError,
    monitorOverviewUpdatedAt,
    fetchMonitoringHealthHistory,
    fetchMonitoringCollectionStatus,
    fetchMonitoringHealthDevices,
    fetchMonitoringAlerts,
    fetchMonitoringIncidents,
    fetchMonitoringIncidentDetail,
    fetchMonitoringIncidentImpact,
    fetchMonitoringIncidentPlaybookRecommendations,
    runMonitoringIncidentPlaybook,
    runMonitoringDeviceDiagnostics,
    updateMonitoringIncident,
    fetchMonitoringRealtime,
    fetchHostResources,
    fetchOutboundHealth,
    triggerOutboundProbe,
    saveOutboundTarget,
    deleteOutboundTarget,
    fetchOutboundTargetHistory,
  };
};

