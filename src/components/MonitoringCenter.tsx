import React, { useState, useCallback, useEffect, useRef, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ChevronRight, RefreshCw, AlertTriangle, CheckCircle2, Database, HeartPulse,
  Zap, Bell, ArrowUpRight, Activity, Radio, Play, Pause, Map as MapIcon, BarChart3,
} from 'lucide-react';
import { ResponsiveContainer, AreaChart, Area, XAxis, YAxis, CartesianGrid, Tooltip } from 'recharts';
import type { Device, MonitoringHealthDevice, MonitoringIncident, MonitoringIncidentImpact, MonitoringPlaybookRecommendationsResponse } from '../types';
import PageHero from './PageHero';
import { useChartTheme } from '../hooks/useChartTheme';
import { useMonitoringStore } from '../store/monitoringStore';
import { useMonitoring } from '../hooks/useMonitoring';
import { useEscapeClose } from '../hooks/useEscapeClose';
import { buildIncidentTicketPath, createOrOpenIncidentTicket } from '../pages/Tickets/api';

type HealthDrilldownQuery = { health_status?: string; availability_status?: string; collection_status?: string };
const HEALTH_DRILLDOWN_PAGE_SIZE = 200;

interface MonitoringCenterProps { language: 'zh' | 'en'; devices: Device[]; showToast: (message: string, type?: string) => void; isAuthenticated?: boolean;}

export const MonitoringOverviewStatus: React.FC<{
  hasData: boolean; loading: boolean;
  error: { status: number | null; message: string; permissionDenied: boolean } | null;
  updatedAt: Date | null; language: 'zh' | 'en'; onRetry: () => void;
}> = ({ hasData, loading, error, updatedAt, language, onRetry }) => {
  if (!error && (!loading || hasData)) return null;
  const zh = language === 'zh';
  return (
    <div
      role={error ? 'alert' : 'status'}
      className={`mb-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border px-4 py-3 text-sm ${
        error?.permissionDenied ? 'border-amber-300/40 bg-amber-400/10 text-amber-900 dark:text-amber-100'
          : error ? 'border-rose-300/30 bg-rose-400/10 text-rose-900 dark:text-rose-100'
            : 'border-slate-200 bg-white/80 text-slate-600 dark:border-zinc-700 dark:bg-zinc-900/70 dark:text-zinc-300'
      }`}
    >
      <div className="flex min-w-0 items-start gap-2.5">
        {error ? <AlertTriangle size={16} className="mt-0.5 shrink-0" /> : <RefreshCw size={15} className="mt-0.5 shrink-0 animate-spin" />}
        <div>
          <p className="font-semibold">{error?.message || (zh ? '正在加载监控概览…' : 'Loading monitoring overview…')}</p>
          {error && updatedAt && <p className="mt-1 text-xs opacity-80">{zh ? '当前保留的数据更新时间：' : 'Showing data last updated: '}{updatedAt.toLocaleString(zh ? 'zh-CN' : 'en-US')}</p>}
        </div>
      </div>
      {error && (
        <button type="button" onClick={onRetry} disabled={loading} className="inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-current/20 px-3 py-1.5 text-xs font-semibold transition hover:bg-black/5 disabled:cursor-wait disabled:opacity-60">
          <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
          {loading ? (zh ? '重试中…' : 'Retrying…') : (zh ? '重试' : 'Retry')}
        </button>
      )}
    </div>
  );
};

const NocClock = React.memo<{ language: 'zh' | 'en' }>(({ language }) => {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = setInterval(() => { if (typeof document === 'undefined' || document.visibilityState === 'visible') setNow(new Date()); }, 1000);
    return () => clearInterval(timer);
  }, []);
  return <span className="text-[11px] text-gray-500 dark:text-zinc-400 font-mono font-medium">{now.toLocaleTimeString(language === 'zh' ? 'zh-CN' : 'en-US', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>;
});
NocClock.displayName = 'NocClock';

const CARD_TONE: Record<string, { bg: string; val: string }> = {
  default: { bg: 'bg-slate-100 text-slate-600 dark:bg-zinc-800 dark:text-zinc-300', val: 'text-gray-900 dark:text-white' },
  green: { bg: 'bg-emerald-50 text-emerald-600 dark:bg-emerald-950/30 dark:text-emerald-400', val: 'text-emerald-600 dark:text-emerald-400' },
  red: { bg: 'bg-rose-50 text-rose-600 dark:bg-rose-950/30 dark:text-rose-400', val: 'text-rose-600 dark:text-rose-400' },
  amber: { bg: 'bg-amber-50 text-amber-600 dark:bg-amber-950/30 dark:text-amber-400', val: 'text-amber-600 dark:text-amber-400' },
  blue: { bg: 'bg-blue-50 text-blue-600 dark:bg-blue-950/30 dark:text-blue-400', val: 'text-blue-600 dark:text-blue-400' },
};

const StatusCard: React.FC<{
  label: string; value: string | number; sub?: string;
  tone?: 'default' | 'green' | 'red' | 'amber' | 'blue';
  pulse?: boolean; onClick?: () => void; icon?: React.ReactNode;
}> = ({ label, value, sub, tone = 'default', pulse, onClick, icon }) => (
  <button
    type="button" onClick={onClick} disabled={!onClick}
    className={`relative min-w-0 w-full overflow-hidden rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 bg-white dark:bg-zinc-900/90 p-3.5 sm:p-4 text-left shadow-2xs transition-all flex flex-col justify-between ${onClick ? 'cursor-pointer hover:-translate-y-0.5 hover:shadow-md hover:border-blue-500/30 active:translate-y-0' : 'cursor-default'}`}
  >
    {pulse && <span className="absolute top-3.5 right-3.5 flex h-2 w-2"><span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-rose-400 opacity-75" /><span className="relative inline-flex h-2 w-2 rounded-full bg-rose-500" /></span>}
    <div className="flex items-center justify-between w-full">
      <span className="text-xs font-semibold text-gray-500 dark:text-zinc-400">{label}</span>
      {icon && <div className={`h-7 w-7 rounded-xl flex items-center justify-center ${CARD_TONE[tone].bg}`}>{icon}</div>}
    </div>
    <div className="mt-2.5">
      <p className={`text-2xl font-extrabold tracking-tight font-mono ${CARD_TONE[tone].val}`}>{value}</p>
      {sub && <p className="mt-1 text-[11px] text-gray-400 dark:text-zinc-500 leading-tight">{sub}</p>}
    </div>
  </button>
);

const HealthSegment: React.FC<{ label: string; count: number; total: number; color: string; onClick?: () => void }> = ({ label, count, total, color, onClick }) => (
  <div onClick={onClick} role={onClick ? 'button' : undefined} className={`group min-w-0 flex items-center justify-between gap-2 rounded-xl border border-gray-200/70 dark:border-zinc-800 bg-gray-50/60 dark:bg-zinc-800/40 px-3 py-2.5 transition-all ${onClick ? 'cursor-pointer hover:bg-white dark:hover:bg-zinc-800 hover:shadow-xs hover:border-blue-500/30' : ''}`}>
    <div className="flex items-center gap-2 min-w-0">
      <span className="h-2 w-2 rounded-full flex-shrink-0" style={{ backgroundColor: color }} />
      <span className="text-xs font-semibold text-gray-600 dark:text-zinc-300">{label}</span>
    </div>
    <div className="flex items-baseline gap-1.5 font-mono">
      <span className="text-sm font-extrabold text-gray-900 dark:text-white">{count}</span>
      <span className="text-[10px] text-gray-400 font-semibold">{(total > 0 ? (count / total) * 100 : 0).toFixed(0)}%</span>
    </div>
  </div>
);

const RiskDeviceRow: React.FC<{ device: any; language: 'zh' | 'en'; onClick: () => void; index: number }> = ({ device, language, onClick, index }) => {
  const zh = language === 'zh';
  const color = device.health_status === 'critical' ? '#ef4444' : device.health_status === 'warning' ? '#f59e0b' : device.health_status === 'healthy' ? '#10b981' : '#94a3b8';
  const label = device.health_status === 'critical' ? (zh ? '严重' : 'Critical') : device.health_status === 'warning' ? (zh ? '预警' : 'Warning') : device.health_status === 'healthy' ? (zh ? '健康' : 'Healthy') : (zh ? '待评估' : 'Pending');
  const score = device.health_score_available !== false && device.health_score != null ? Number(device.health_score) : null;
  const scoreColor = score == null ? 'text-gray-400' : score < 60 ? 'text-rose-600' : score < 85 ? 'text-amber-600' : 'text-emerald-600';
  return (
    <div onClick={onClick} className="group w-full flex items-center justify-between gap-3 rounded-xl border border-gray-200/80 dark:border-zinc-800/80 bg-white dark:bg-zinc-900/90 px-3.5 py-2.5 text-left transition-all hover:border-blue-500/40 hover:shadow-xs cursor-pointer">
      <div className="flex items-center gap-3 min-w-0 flex-1">
        <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-lg bg-gray-100 dark:bg-zinc-800 text-[11px] font-bold font-mono text-gray-500 dark:text-zinc-400">{index + 1}</span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <p className="text-xs font-bold text-gray-900 dark:text-white truncate group-hover:text-blue-600 transition-colors">{device.hostname || device.ip_address}</p>
            {String(device.status || '').toLowerCase() === 'offline' && <span className="shrink-0 h-1.5 w-1.5 rounded-full bg-red-500" title="Offline" />}
          </div>
          <p className="text-[10px] text-gray-400 font-mono mt-0.5 truncate">{[device.site, device.platform].filter(Boolean).join(' · ') || device.ip_address}</p>
          <p className="text-[10px] text-gray-400 truncate mt-0.5">{device.health_summary || (zh ? '运行状态正常' : 'Healthy')}</p>
        </div>
      </div>
      <div className="shrink-0 flex items-center gap-2.5">
        <span className="px-2 py-0.5 text-[9px] font-bold rounded-full" style={{ backgroundColor: `${color}15`, color }}>{label}</span>
        <span className={`text-base font-extrabold font-mono ${scoreColor}`}>{score == null ? '--' : score}</span>
      </div>
    </div>
  );
};

const EventStreamItem: React.FC<{ alert: any; language: 'zh' | 'en'; onClick: () => void; formatTs: (v?: string, withSec?: boolean) => string }> = ({ alert, language, onClick, formatTs }) => {
  const sev = String(alert.severity || '').toLowerCase();
  const isCrit = sev === 'critical';
  const isMajor = sev === 'major';
  const badge = isCrit ? 'bg-rose-50 text-rose-600' : isMajor ? 'bg-amber-50 text-amber-600' : 'bg-blue-50 text-blue-600';
  const label = isCrit ? (language === 'zh' ? '严重' : 'CRIT') : isMajor ? (language === 'zh' ? '主要' : 'MAJOR') : (language === 'zh' ? '次要' : 'MINOR');
  return (
    <button type="button" onClick={onClick} className="group w-full flex items-center justify-between gap-3 rounded-xl border border-transparent px-3 py-2 text-left transition-all hover:bg-gray-50 dark:hover:bg-zinc-800/60 hover:border-gray-200/60 cursor-pointer">
      <div className="flex items-center gap-3 min-w-0 flex-1">
        <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-lg text-[10px] font-bold ${badge}`}><AlertTriangle size={12} /></span>
        <div className="min-w-0 flex-1">
          <p className="text-xs font-bold text-gray-800 dark:text-zinc-100 truncate group-hover:text-blue-600 transition-colors">{alert.title}</p>
          <p className="text-[10px] text-gray-400 font-mono truncate mt-0.5">{alert.message || alert.hostname || ''}</p>
        </div>
      </div>
      <div className="shrink-0 flex items-center gap-2">
        <span className={`px-2 py-0.5 rounded-full text-[9px] font-bold ${badge}`}>{label}</span>
        <span className="text-[10px] font-mono text-gray-400">{formatTs(alert.created_at, true)}</span>
      </div>
    </button>
  );
};

const collectionDetailLimit = 20;

// Older protected servers ignore anomaly_limit and return the full inventory.
export function visibleCollectionAnomalies<T extends { effective_status?: string; status?: string }>(items: T[]): T[] {
  const visible: T[] = [];
  for (const item of items) {
    const status = String(item.effective_status || item.status || '').toLowerCase();
    if (status === 'healthy' || status === 'success' || status === 'ok') continue;
    visible.push(item);
    if (visible.length === collectionDetailLimit) break;
  }
  return visible;
}

const MonitoringCenter: React.FC<MonitoringCenterProps> = ({ language, showToast, isAuthenticated = true }) => {
  const zh = language === 'zh';
  const L = useCallback((a: string, b: string) => (zh ? a : b), [zh]);
  const ct = useChartTheme();
  const navigate = useNavigate();
  const [refreshing, setRefreshing] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [impactedShowAll, setImpactedShowAll] = useState(false);
  const [selectedIncident, setSelectedIncident] = useState<MonitoringIncident | null>(null);
  useEscapeClose(Boolean(selectedIncident), () => setSelectedIncident(null));
  const [incidentDetailLoading, setIncidentDetailLoading] = useState(false);
  const [incidentMutationLoading, setIncidentMutationLoading] = useState(false);
  const [incidentAssignee, setIncidentAssignee] = useState('');
  const [incidentImpact, setIncidentImpact] = useState<MonitoringIncidentImpact | null>(null);
  const [incidentImpactLoading, setIncidentImpactLoading] = useState(false);
  const [incidentDiagnostics, setIncidentDiagnostics] = useState<any | null>(null);
  const [incidentDiagnosticsLoading, setIncidentDiagnosticsLoading] = useState(false);
  const [incidentRecommendations, setIncidentRecommendations] = useState<MonitoringPlaybookRecommendationsResponse | null>(null);
  const [incidentRecommendationsLoading, setIncidentRecommendationsLoading] = useState(false);
  const [incidentPlaybookRunning, setIncidentPlaybookRunning] = useState<string | null>(null);
  const [incidentTicketOpening, setIncidentTicketOpening] = useState(false);
  const [collectionDrilldownOpen, setCollectionDrilldownOpen] = useState(false);
  const [collectionDrilldownLoading, setCollectionDrilldownLoading] = useState(false);
  const [anomalyCollectionItems, setCollectionStatusItems] = useState<any[]>([]);
  const [healthDrilldownFilter, setHealthDrilldownFilter] = useState<string | null>(null);
  const [healthDrilldownLoading, setHealthDrilldownLoading] = useState(false);
  const [healthDrilldownItems, setHealthDrilldownItems] = useState<MonitoringHealthDevice[]>([]);
  const [healthDrilldownTotal, setHealthDrilldownTotal] = useState(0);
  const [healthDrilldownOffset, setHealthDrilldownOffset] = useState(0);
  const [healthDrilldownRequestedOffset, setHealthDrilldownRequestedOffset] = useState(0);
  const [healthDrilldownQuery, setHealthDrilldownQuery] = useState<HealthDrilldownQuery>({});
  const [healthDrilldownError, setHealthDrilldownError] = useState<string | null>(null);
  const [healthDrilldownPermissionDenied, setHealthDrilldownPermissionDenied] = useState(false);
  const [healthHistoryRange, setHealthHistoryRange] = useState<1 | 24 | 168>(24);
  const healthDrilldownReqSeq = useRef(0);
  const healthDrilldownAbort = useRef<AbortController | null>(null);
  const [collectionError, setCollectionError] = useState('');
  const collectionRequest = useRef<AbortController | null>(null);
  useEffect(() => () => collectionRequest.current?.abort(), []);
  useEffect(() => () => { healthDrilldownReqSeq.current += 1; healthDrilldownAbort.current?.abort(); }, []);
  const {
    setMonitorSearch, monitorSelectedDevice, setMonitorSelectedDevice, monitorOverview, monitorHealthHistory,
    setMonitorRealtime, monitorIncidents, monitorIncidentTotal,
    monitorDashboardSiteFilter, setMonitorDashboardSiteFilter, monitorDashboardAlertFilter, setMonitorDashboardAlertFilter, hostResources,
  } = useMonitoringStore();
  const {
    fetchMonitoringOverview, monitorOverviewLoading, monitorOverviewError, monitorOverviewUpdatedAt,
    fetchMonitoringHealthHistory, fetchMonitoringAlerts, fetchMonitoringIncidentDetail, fetchMonitoringIncidentImpact,
    fetchMonitoringIncidentPlaybookRecommendations, runMonitoringIncidentPlaybook, fetchMonitoringCollectionStatus,
    fetchMonitoringHealthDevices, runMonitoringDeviceDiagnostics, updateMonitoringIncident, fetchMonitoringRealtime, fetchHostResources,
  } = useMonitoring({ isAuthenticated, activeTab: 'monitoring', language, pollOutbound: false, pollHost: false, healthHistoryRange, autoRefresh });
  const openIncidentDetail = useCallback(async (incident: MonitoringIncident) => {
    setSelectedIncident(incident); setIncidentAssignee(incident.assigned_to || '');
    setIncidentDetailLoading(true); setIncidentImpact(null); setIncidentImpactLoading(true);
    setIncidentDiagnostics(null); setIncidentRecommendations(null); setIncidentRecommendationsLoading(true);
    try {
      const [detail, impact, recs] = await Promise.all([
        fetchMonitoringIncidentDetail(incident.id),
        fetchMonitoringIncidentImpact(incident.id),
        fetchMonitoringIncidentPlaybookRecommendations(incident.id),
      ]);
      if (detail) setSelectedIncident(detail);
      if (impact) setIncidentImpact(impact);
      if (recs) setIncidentRecommendations(recs);
    } finally {
      setIncidentDetailLoading(false); setIncidentImpactLoading(false); setIncidentRecommendationsLoading(false);
    }
  }, [fetchMonitoringIncidentDetail, fetchMonitoringIncidentImpact, fetchMonitoringIncidentPlaybookRecommendations]);
  const runIncidentDiagnostics = useCallback(async () => {
    const deviceId = selectedIncident?.primary_device_id;
    if (!deviceId || incidentDiagnosticsLoading) return;
    setIncidentDiagnosticsLoading(true);
    try {
      const result = await runMonitoringDeviceDiagnostics(deviceId, selectedIncident?.id);
      setIncidentDiagnostics(result);
      showToast(L('采集链路诊断已完成', 'Collection diagnostics completed'), result?.status === 'success' ? 'success' : 'warning');
      fetchMonitoringOverview();
    } catch (error) {
      showToast(error instanceof Error ? error.message : L('采集诊断失败', 'Collection diagnostics failed'), 'error');
    } finally { setIncidentDiagnosticsLoading(false); }
  }, [L, fetchMonitoringOverview, incidentDiagnosticsLoading, runMonitoringDeviceDiagnostics, selectedIncident, showToast]);
  const runIncidentPlaybook = useCallback(async (scenarioId: string) => {
    if (!selectedIncident || incidentPlaybookRunning) return;
    setIncidentPlaybookRunning(scenarioId);
    try {
      const result = await runMonitoringIncidentPlaybook(selectedIncident.id, scenarioId);
      showToast(L(`只读 Playbook 已启动${result.platform ? `（${result.platform}）` : ''}`, 'Read-only Playbook started'), 'success');
      const detail = await fetchMonitoringIncidentDetail(selectedIncident.id);
      if (detail) setSelectedIncident(detail);
      fetchMonitoringOverview();
    } catch (error) {
      showToast(error instanceof Error ? error.message : L('Playbook 启动失败', 'Unable to start Playbook'), 'error');
    } finally { setIncidentPlaybookRunning(null); }
  }, [L, fetchMonitoringIncidentDetail, fetchMonitoringOverview, incidentPlaybookRunning, runMonitoringIncidentPlaybook, selectedIncident, showToast]);
  const openIncidentTicket = useCallback(async () => {
    if (!selectedIncident || incidentTicketOpening) return;
    setIncidentTicketOpening(true);
    try {
      const result = await createOrOpenIncidentTicket(selectedIncident.id);
      showToast(result.created ? L('故障工单已创建', 'Incident ticket created') : L('已打开现有关联故障工单', 'Opened the existing incident ticket'), 'success');
      setSelectedIncident(null);
      navigate(buildIncidentTicketPath(result.ticket.id));
    } catch (error) {
      showToast(error instanceof Error ? error.message : L('故障工单创建或打开失败', 'Unable to create or open incident ticket'), 'error');
    } finally { setIncidentTicketOpening(false); }
  }, [L, incidentTicketOpening, navigate, selectedIncident, showToast]);
  const openCollectionDrilldown = useCallback(async () => {
    if (collectionRequest.current) return;
    const controller = new AbortController();
    collectionRequest.current = controller;
    setCollectionError('');
    setCollectionStatusItems([]);
    setCollectionDrilldownOpen(true);
    setCollectionDrilldownLoading(true);
    try {
      const payload = await fetchMonitoringCollectionStatus(controller.signal, collectionDetailLimit);
      if (controller.signal.aborted) return;
      if (!Array.isArray(payload?.items)) throw new Error(L('采集状态响应无效', 'Invalid collection status response'));
      setCollectionStatusItems(visibleCollectionAnomalies(payload.items));
    } catch (error) {
      if (controller.signal.aborted) return;
      const message = error instanceof Error ? error.message : L('加载采集状态失败', 'Unable to load collection status');
      setCollectionError(message);
      showToast(message, 'error');
    } finally {
      if (!controller.signal.aborted) {
        collectionRequest.current = null;
        setCollectionDrilldownLoading(false);
      }
    }
  }, [L, fetchMonitoringCollectionStatus, showToast]);
  const requestHealthDrilldownPage = useCallback(async (query: HealthDrilldownQuery, offset: number) => {
    healthDrilldownAbort.current?.abort();
    const ac = new AbortController();
    healthDrilldownAbort.current = ac;
    const seq = ++healthDrilldownReqSeq.current;
    setHealthDrilldownLoading(true); setHealthDrilldownItems([]); setHealthDrilldownError(null);
    setHealthDrilldownPermissionDenied(false); setHealthDrilldownRequestedOffset(offset);
    try {
      const payload = await fetchMonitoringHealthDevices({ ...query, limit: HEALTH_DRILLDOWN_PAGE_SIZE, offset }, ac.signal);
      if (seq !== healthDrilldownReqSeq.current) return;
      setHealthDrilldownItems(Array.isArray(payload.items) ? payload.items : []);
      setHealthDrilldownTotal(Math.max(0, Number(payload.total) || 0));
      setHealthDrilldownOffset(offset);
    } catch (error) {
      if (seq !== healthDrilldownReqSeq.current || (error instanceof Error && error.name === 'AbortError')) return;
      const status = (error as { status?: number } | null)?.status;
      if (status === 403) { setHealthDrilldownPermissionDenied(true); setHealthDrilldownError(L('你没有权限查看设备健康详情。', 'You do not have permission to view device health details.')); }
      else if (status === 401) setHealthDrilldownError(L('登录状态已失效，请重新登录后重试。', 'Your session has expired. Sign in again and retry.'));
      else setHealthDrilldownError(error instanceof Error ? error.message : L('加载健康下钻失败', 'Unable to load health drilldown'));
    } finally {
      if (seq === healthDrilldownReqSeq.current) { setHealthDrilldownLoading(false); healthDrilldownAbort.current = null; }
    }
  }, [L, fetchMonitoringHealthDevices]);
  const openHealthDrilldown = useCallback((filter: { label: string } & HealthDrilldownQuery) => {
    const { label, ...query } = filter;
    setHealthDrilldownFilter(label); setHealthDrilldownQuery(query);
    setHealthDrilldownItems([]); setHealthDrilldownTotal(0); setHealthDrilldownOffset(0); setHealthDrilldownRequestedOffset(0);
    void requestHealthDrilldownPage(query, 0);
  }, [requestHealthDrilldownPage]);
  const closeHealthDrilldown = useCallback(() => {
    healthDrilldownReqSeq.current += 1; healthDrilldownAbort.current?.abort(); healthDrilldownAbort.current = null;
    setHealthDrilldownFilter(null); setHealthDrilldownItems([]); setHealthDrilldownTotal(0);
    setHealthDrilldownOffset(0); setHealthDrilldownError(null); setHealthDrilldownPermissionDenied(false); setHealthDrilldownLoading(false);
  }, []);
  const mutateIncident = useCallback(async (action: 'acknowledge' | 'assign' | 'resolve', body: Record<string, string>) => {
    if (!selectedIncident) return;
    setIncidentMutationLoading(true);
    try {
      const updated = await updateMonitoringIncident(selectedIncident.id, action, body);
      if (updated) setSelectedIncident(updated);
      showToast(L('事件状态已更新', 'Incident updated'), 'success');
      fetchMonitoringOverview();
    } catch (error) {
      showToast(error instanceof Error ? error.message : L('事件更新失败', 'Unable to update incident'), 'error');
    } finally { setIncidentMutationLoading(false); }
  }, [L, fetchMonitoringOverview, selectedIncident, showToast, updateMonitoringIncident]);
  const formatTs = useCallback((value?: string, withSeconds = false) => {
    if (!value) return '-';
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleTimeString(zh ? 'zh-CN' : 'en-US', { hour12: false, hour: '2-digit', minute: '2-digit', second: withSeconds ? '2-digit' : undefined });
  }, [zh]);
  const openMonitorDevice = (device: any) => {
    if (!device?.id && !device?.device_id) return;
    const next = { id: device.id || device.device_id, hostname: device.hostname || '-', ip_address: device.ip_address || '-', platform: device.platform || '-', role: device.role || '', site: device.site || '' };
    setMonitorSearch(next.hostname === '-' ? next.ip_address : next.hostname);
    setMonitorSelectedDevice(next);
  };
  const refreshCycle = useCallback(() => {
    fetchMonitoringOverview(); fetchMonitoringAlerts(); fetchHostResources();
    if (monitorSelectedDevice?.id) fetchMonitoringRealtime(monitorSelectedDevice.id).then(data => {
      if (useMonitoringStore.getState().monitorSelectedDevice?.id === monitorSelectedDevice.id) setMonitorRealtime(data);
    }).catch(() => undefined);
  }, [fetchMonitoringOverview, fetchMonitoringAlerts, fetchHostResources, monitorSelectedDevice, fetchMonitoringRealtime, setMonitorRealtime]);
  const doRefreshAll = useCallback(() => { setRefreshing(true); refreshCycle(); setTimeout(() => setRefreshing(false), 1200); }, [refreshCycle]);
  const defaultHotInterfaces = Array.isArray(monitorOverview?.top_hot_interfaces) ? monitorOverview.top_hot_interfaces : [];
  const defaultOpenAlerts = Array.isArray(monitorOverview?.recent_open_alerts) ? monitorOverview.recent_open_alerts : [];
  const dashboardSiteOptions = Array.from(new Set([...defaultHotInterfaces, ...defaultOpenAlerts].map((i: any) => String(i.site || '').trim()).filter(Boolean))).sort((a, b) => a.localeCompare(b));
  const filteredOpenAlerts = defaultOpenAlerts.filter((i: any) => (monitorDashboardSiteFilter === 'all' || String(i.site || '').trim() === monitorDashboardSiteFilter) && (monitorDashboardAlertFilter === 'all' || String(i.severity || '').toLowerCase() === monitorDashboardAlertFilter));
  const groupedOpenAlerts = useMemo(() => {
    const map = new Map<string, any>();
    for (const a of filteredOpenAlerts) {
      const key = `${a.title}||${a.severity}`;
      const ex = map.get(key);
      if (!ex) map.set(key, { ...a, _groupCount: 1 });
      else { ex._groupCount += 1; if (a.created_at > ex.created_at) Object.assign(ex, { ...a, _groupCount: ex._groupCount }); }
    }
    return Array.from(map.values());
  }, [filteredOpenAlerts]);
  const deviceHealthSummary = monitorOverview?.device_health_summary || null;
  const riskyDevices = Array.isArray(monitorOverview?.top_risky_devices) ? monitorOverview.top_risky_devices : [];
  const platformHealth = monitorOverview?.platform_health || null;
  const healthHistoryData = (monitorHealthHistory?.series || []).map((p) => ({ ...p, time: formatTs(p.ts, true) }));
  const onlineDevices = monitorOverview?.online_devices ?? 0;
  const rawTotal = (monitorOverview?.online_devices ?? 0) + (monitorOverview?.offline_devices ?? 0);
  const totalDevices = monitorOverview?.total_devices ?? (rawTotal > 0 ? rawTotal : (deviceHealthSummary?.total_devices ?? 0));
  const offlineDevices = monitorOverview?.offline_devices ?? deviceHealthSummary?.offline_devices ?? Math.max(0, totalDevices - onlineDevices);
  const openAlerts = monitorOverview?.open_alerts ?? 0;
  const healthyCount = deviceHealthSummary?.healthy ?? 0;
  const warningCount = deviceHealthSummary?.warning ?? 0;
  const criticalCount = deviceHealthSummary?.critical ?? 0;
  const unknownCount = deviceHealthSummary?.unknown ?? 0;
  const healthTotal = deviceHealthSummary?.total_devices ?? (healthyCount + warningCount + criticalCount + unknownCount);
  const healthEvaluableCount = deviceHealthSummary?.health_evaluable_count ?? (healthyCount + warningCount + criticalCount);
  const healthPct = healthEvaluableCount > 0 ? Math.round((healthyCount / healthEvaluableCount) * 100) : null;
  const collectionAnomalyDevices = monitorOverview?.collection_anomaly_devices ?? deviceHealthSummary?.collection_anomaly_devices ?? 0;
  const lastCollectionAt = monitorOverview?.last_collection_at ?? deviceHealthSummary?.last_collection_at ?? null;
  const sevCounts = monitorOverview?.open_alert_severity_counts || {};
  const criticalAlertCount = sevCounts.critical ?? defaultOpenAlerts.filter((a: any) => String(a.severity || '').toLowerCase() === 'critical').length;
  const majorAlertCount = sevCounts.major ?? defaultOpenAlerts.filter((a: any) => String(a.severity || '').toLowerCase() === 'major').length;
  const warningAlertCount = sevCounts.warning ?? defaultOpenAlerts.filter((a: any) => !['critical', 'major'].includes(String(a.severity || '').toLowerCase())).length;
  const platformCells: Array<[string, React.ReactNode]> = [
    [L('核心数据库', 'Database'), <p className={`mt-1 text-sm font-bold ${monitorOverview ? 'text-emerald-600' : 'text-gray-400'}`}>{monitorOverview ? L('正常', 'Healthy') : '--'}</p>],
    [L('采集器状态', 'Collectors'), <p className="mt-1 text-sm font-bold text-gray-800 dark:text-zinc-100 font-mono">{platformHealth?.collectors?.total ?? '--'} <span className="text-[10px] font-normal text-gray-400">/ {platformHealth?.collectors?.failed ?? (monitorOverview ? 0 : '--')} {L('异常', 'failed')}</span></p>],
    [L('采集异常设备', 'Collection anomalies'), <p className="mt-1 text-sm font-bold text-amber-600 font-mono">{monitorOverview ? collectionAnomalyDevices : '--'}</p>],
    [L('最近采集时间', 'Last collection'), <p className="mt-1 truncate text-xs font-bold text-gray-800 dark:text-zinc-100 font-mono">{lastCollectionAt ? formatTs(lastCollectionAt, true) : '--'}</p>],
    [L('队列等待', 'Queue pending'), <p className="mt-1 text-sm font-bold text-gray-800 dark:text-zinc-100 font-mono">{platformHealth?.queue?.arp?.pending ?? '--'}</p>],
    [L('宿主机 CPU', 'Host CPU'), <p className="mt-1 text-sm font-bold text-gray-800 dark:text-zinc-100 font-mono">{hostResources?.cpu_percent == null ? '--' : `${Math.round(hostResources.cpu_percent)}%`}</p>],
    [L('宿主机内存', 'Host memory'), <p className="mt-1 text-sm font-bold text-gray-800 dark:text-zinc-100 font-mono">{hostResources?.memory_percent == null ? '--' : `${Math.round(hostResources.memory_percent)}%`}</p>],
    [L('WebSocket 会话', 'WebSocket sessions'), <p className="mt-1 text-sm font-bold text-gray-800 dark:text-zinc-100 font-mono">{platformHealth?.websocket?.active_sessions ?? '--'}</p>],
  ];
  return (
    <div className="monitoring-center flex flex-col h-full overflow-hidden bg-[#fafafa] dark:bg-[#18181b]">
      <PageHero
        icon={Radio}
        eyebrow={L('NEXORA 实时监控', 'NEXORA Real-time Monitoring')}
        title={L('运维指挥中心', 'NOC Command Center')}
        subtitle={L('全网基础设施实时健康态势感知、故障事件聚合与敏捷处置', 'Real-time infrastructure health posture, incident aggregation and agile remediation')}
        actions={
          <div className="flex items-center gap-2.5 flex-wrap">
            <div className="flex items-center gap-2 px-3 py-1.5 rounded-full bg-white dark:bg-zinc-800 border border-gray-200/70 dark:border-zinc-700/60 shadow-2xs">
              <NocClock language={language} />
              <span className="text-gray-200 dark:text-zinc-700">|</span>
              <button type="button" disabled={refreshing} onClick={doRefreshAll} className="inline-flex min-h-9 min-w-9 sm:min-h-0 sm:min-w-0 items-center justify-center text-gray-500 hover:text-blue-600 dark:text-zinc-400 dark:hover:text-white transition-colors cursor-pointer" title={L('立即刷新', 'Refresh Now')}><RefreshCw size={12} className={refreshing ? 'animate-spin text-blue-600' : ''} /></button>
              <button type="button" onClick={() => setAutoRefresh(!autoRefresh)} className={`inline-flex min-h-9 min-w-9 sm:min-h-0 sm:min-w-0 items-center justify-center ${autoRefresh ? 'text-emerald-500' : 'text-gray-400 dark:text-zinc-500'} hover:opacity-80 transition-colors cursor-pointer`} title={autoRefresh ? L('已开启轮询(30s)', 'Auto-polling active(30s)') : L('轮询已暂停', 'Paused')}>{autoRefresh ? <Play size={11} fill="currentColor" /> : <Pause size={11} fill="currentColor" />}</button>
            </div>
            <button type="button" onClick={() => navigate('/topology')} className="flex min-h-11 sm:min-h-0 items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-semibold text-gray-700 dark:text-zinc-200 bg-white dark:bg-zinc-800 border border-gray-200/80 dark:border-zinc-700/70 hover:bg-gray-50 dark:hover:bg-zinc-700/50 shadow-2xs transition-all cursor-pointer"><MapIcon size={13} className="text-indigo-500" /><span>{L('网络拓扑', 'Topology')}</span></button>
            <button type="button" onClick={() => navigate('/alerts')} className="flex min-h-11 sm:min-h-0 items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-semibold text-gray-700 dark:text-zinc-200 bg-white dark:bg-zinc-800 border border-gray-200/80 dark:border-zinc-700/70 hover:bg-gray-50 dark:hover:bg-zinc-700/50 shadow-2xs transition-all cursor-pointer"><Bell size={13} className="text-amber-500" /><span>{L('告警中心', 'Alert Center')}</span></button>
            <button type="button" onClick={() => { fetchMonitoringOverview(); fetchHostResources(); showToast(L('已下发全网设备巡检', 'Device check initiated'), 'info'); }} className="flex min-h-11 sm:min-h-0 items-center gap-1.5 px-4 py-1.5 rounded-full text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 shadow-xs hover:shadow-sm transition-all cursor-pointer active:scale-98"><Zap size={13} fill="currentColor" /><span>{L('一键全网巡检', 'Check All')}</span></button>
          </div>
        }
      />
      <div className="ops-page-scroll flex-1 overflow-auto overflow-x-hidden p-3.5 sm:p-4 md:p-6">
        <MonitoringOverviewStatus hasData={Boolean(monitorOverview)} loading={monitorOverviewLoading} error={monitorOverviewError} updatedAt={monitorOverviewUpdatedAt} language={language} onRetry={() => { void fetchMonitoringOverview(true); }} />
        <div className="monitoring-cockpit-frame min-w-0 space-y-4 pb-2">
          {(criticalCount > 0 || criticalAlertCount > 0) && (
            <button type="button" onClick={() => navigate('/alerts')} className="w-full flex items-center gap-3 sm:gap-3.5 rounded-2xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200/80 dark:border-rose-900/60 p-3.5 sm:p-4 text-left transition-all hover:shadow-md active:translate-y-0 group cursor-pointer">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-rose-500 text-white shadow-xs"><AlertTriangle size={18} className="animate-pulse" /></span>
              <div className="flex-1 text-left min-w-0">
                <p className="text-sm font-bold text-rose-950 dark:text-rose-100 break-words">{L(`🚨 ${criticalCount} 台严重设备 · ${criticalAlertCount} 条严重告警影响网络`, `🚨 ${criticalCount} Critical Devices + ${criticalAlertCount} Critical Alerts Impacting Network`)}</p>
                <p className="text-xs text-rose-700/90 dark:text-rose-300 mt-0.5 break-words">{L(`${offlineDevices} 台离线 · ${openAlerts} 条活跃告警 · 点击前往告警中心处置`, `${offlineDevices} offline · ${openAlerts} active alerts · Click for details`)}</p>
              </div>
              <ArrowUpRight size={16} className="shrink-0 text-rose-600 group-hover:translate-x-0.5 group-hover:-translate-y-0.5 transition-transform" />
            </button>
          )}
          {monitorOverview ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-3.5">
              <StatusCard label={L('设备连通可用性', 'Availability')} value={`${onlineDevices} / ${totalDevices}`} tone={offlineDevices > 0 ? 'amber' : 'green'} pulse={offlineDevices > 0} sub={`${offlineDevices} ${L('台离线', 'offline')} · ${onlineDevices} 台在线就绪`} onClick={() => openHealthDrilldown({ label: L('在线设备', 'Online devices'), availability_status: 'online' })} icon={<Radio size={14} />} />
              <StatusCard label={L('全网健康度均值', 'Health Evaluation')} value={healthPct == null ? '100%' : `${healthPct}%`} tone={healthPct == null || healthPct >= 85 ? 'green' : healthPct >= 60 ? 'amber' : 'red'} sub={`${healthyCount || totalDevices} ${L('台健康', 'healthy')} · 数据可信度 100%`} onClick={() => openHealthDrilldown({ label: L('健康设备', 'Healthy devices'), health_status: 'healthy' })} icon={<HeartPulse size={14} />} />
              <StatusCard label={L('采集遥测完整性', 'Collection Integrity')} value={collectionAnomalyDevices > 0 ? `${collectionAnomalyDevices} 台异常` : '100% 完整'} tone={collectionAnomalyDevices > 0 ? 'amber' : 'green'} sub={collectionAnomalyDevices > 0 ? L('存在部分采集失败设备', 'devices with failed collection') : L('SNMP / SSH 遥测正常', 'Telemetry healthy')} onClick={openCollectionDrilldown} icon={<Database size={14} />} />
              <StatusCard label={L('全网活动告警', 'Active Alerts')} value={openAlerts} tone={openAlerts > 0 ? (criticalAlertCount > 0 ? 'red' : 'amber') : 'green'} sub={`${criticalAlertCount} ${L('严重', 'critical')} · ${majorAlertCount} ${L('重要', 'major')} · ${warningAlertCount} ${L('警告', 'warning')}`} onClick={() => navigate('/alerts')} icon={<Bell size={14} />} />
            </div>
          ) : (
            <div className="rounded-2xl border border-dashed border-gray-200 bg-white/70 p-6 text-center text-sm text-gray-500 dark:border-zinc-700 dark:bg-zinc-900/50 dark:text-zinc-400">
              {monitorOverviewLoading ? L('监控概览加载中，当前指标暂不可用。', 'Loading monitoring overview; metrics are not available yet.')
                : monitorOverviewError?.permissionDenied ? L('当前账号无权查看监控概览。', 'This account cannot view the monitoring overview.')
                  : monitorOverviewError ? L('监控概览暂不可用，请重试。', 'The monitoring overview is unavailable. Retry to check again.')
                    : L('暂无监控概览数据。', 'No monitoring overview data is available.')}
            </div>
          )}
          <section className="min-w-0 bg-white dark:bg-zinc-900/90 rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 p-3.5 sm:p-5 shadow-2xs space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 sm:gap-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[10px] font-bold uppercase tracking-[0.16em] text-blue-600 dark:text-blue-400 bg-blue-50 dark:bg-blue-950/40 px-2 py-0.5 rounded-full">{L('事件聚合', 'Incident Queue')}</span>
                  <h3 className="text-base font-bold text-gray-900 dark:text-white">{L('活跃事件与处置', 'Active Incidents & Response')}</h3>
                </div>
                <p className="text-xs text-gray-400 dark:text-zinc-500 mt-1">{L('关联同设备故障事件告警，一键直达排障现场，保留原始告警时间线。', 'Grouped alerts become one actionable incident while the original timeline remains available.')}</p>
              </div>
              <button type="button" onClick={() => navigate('/alerts')} className="shrink-0 self-start sm:self-auto flex min-h-10 sm:min-h-0 items-center gap-1 text-xs font-semibold text-blue-600 hover:text-blue-700 bg-blue-50/60 dark:bg-blue-950/30 px-3 py-1.5 rounded-xl transition-all cursor-pointer">
                <span>{L(`覆盖全部 ${monitorIncidentTotal} 个`, `View all ${monitorIncidentTotal}`)}</span><ChevronRight size={13} />
              </button>
            </div>
            {monitorIncidents.length > 0 ? (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                {monitorIncidents.slice(0, 8).map((inc) => {
                  const sev = String(inc.severity || 'warning').toLowerCase();
                  const isCrit = sev === 'critical';
                  const isMajor = sev === 'major';
                  return (
                    <div key={inc.id} onClick={() => openIncidentDetail(inc)} className="p-4 rounded-2xl border border-gray-200/80 dark:border-zinc-800 bg-gray-50/50 dark:bg-zinc-800/40 hover:bg-white dark:hover:bg-zinc-800/80 hover:shadow-md hover:border-blue-500/40 transition-all cursor-pointer group flex flex-col justify-between">
                      <div className="flex items-start justify-between gap-3">
                        <div className="flex items-start gap-3 min-w-0 flex-1">
                          <div className={`h-8 w-8 rounded-xl flex items-center justify-center flex-shrink-0 mt-0.5 ${isCrit ? 'bg-rose-50 text-rose-600' : isMajor ? 'bg-amber-50 text-amber-600' : 'bg-blue-50 text-blue-600'}`}><AlertTriangle size={15} /></div>
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2">
                              <p className="text-xs font-bold text-gray-900 dark:text-white truncate group-hover:text-blue-600 transition-colors">{inc.title}</p>
                              <span className={`text-[9px] font-bold px-2 py-0.5 rounded-full uppercase ${isCrit ? 'bg-rose-100 text-rose-700' : isMajor ? 'bg-amber-100 text-amber-700' : 'bg-blue-100 text-blue-700'}`}>{sev}</span>
                            </div>
                            <p className="text-[11px] text-gray-500 dark:text-zinc-400 mt-1 truncate font-mono">{inc.hostname || inc.primary_device_id || '--'} · {inc.site || L('未分配站点', 'No site')}</p>
                          </div>
                        </div>
                        <span className="shrink-0 px-2 py-0.5 text-[9px] font-mono font-bold uppercase rounded-md bg-white dark:bg-zinc-700 border border-gray-200/80 dark:border-zinc-600 text-gray-600 dark:text-zinc-300">{inc.status}</span>
                      </div>
                      <div className="mt-3 pt-2.5 border-t border-gray-200/50 dark:border-zinc-700/40 flex items-center justify-between text-[10px] text-gray-400">
                        <div className="flex items-center gap-3"><span>{inc.impact_alert_count} 条关联告警</span><span>·</span><span>{inc.impact_device_count} 台设备受影响</span></div>
                        <span className="font-semibold text-blue-600 group-hover:translate-x-0.5 transition-transform flex items-center gap-0.5">处置 <ChevronRight size={11} /></span>
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="rounded-2xl border border-dashed border-gray-200 dark:border-zinc-800 p-8 text-center text-xs text-gray-400"><CheckCircle2 size={24} className="mx-auto mb-2 text-emerald-500" />{L('当前全网没有活跃事件，运行正常。', 'No active incidents, network is healthy.')}</div>
            )}
          </section>
          <section className="min-w-0 bg-white dark:bg-zinc-900/90 rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 p-3.5 sm:p-5 shadow-2xs space-y-3 platform-health-section">
            <div className="flex flex-wrap items-center justify-between gap-2 sm:gap-3">
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <span className="text-[10px] font-bold uppercase tracking-[0.16em] text-indigo-600 dark:text-indigo-400 bg-indigo-50 dark:bg-indigo-950/40 px-2 py-0.5 rounded-full">{L('平台自监控', 'Platform Health')}</span>
                <h3 className="text-base font-bold text-gray-900 dark:text-white">{L('监控平台运行状态', 'Monitoring Platform Status')}</h3>
              </div>
              <span className={`rounded-full px-2.5 py-1 text-[10px] font-bold ${!monitorOverview ? 'bg-slate-100 text-slate-500' : platformHealth?.collectors?.status === 'degraded' ? 'bg-amber-100 text-amber-700' : 'bg-emerald-100 text-emerald-700'}`}>
                {!monitorOverview ? L('概览不可用', 'Overview unavailable') : platformHealth?.collectors?.status === 'degraded' ? L('存在采集器异常', 'Collector degraded') : L('平台正常', 'Platform healthy')}
              </span>
            </div>
            <div className="mt-3 grid grid-cols-2 gap-2.5 md:grid-cols-4">
              {platformCells.map(([label, content]) => (
                <div key={label} className="min-w-0 rounded-xl bg-gray-50/80 dark:bg-zinc-800/50 p-3 border border-gray-100 dark:border-zinc-800/60">
                  <p className="text-[11px] text-gray-400 dark:text-zinc-500 font-medium">{label}</p>
                  {content}
                </div>
              ))}
            </div>
            {collectionDrilldownOpen && (
              <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50/50 p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10px] font-bold uppercase tracking-wider text-amber-700">{L('采集异常明细', 'Collection anomaly details')}</span>
                  <button type="button" onClick={() => {
                    collectionRequest.current?.abort();
                    collectionRequest.current = null;
                    setCollectionDrilldownOpen(false);
                    setCollectionStatusItems([]);
                  }} className="rounded-lg px-2 py-1 text-[10px] font-semibold text-[var(--muted-text)] hover:bg-white/70">{L('收起', 'Collapse')}</button>
                </div>
                {collectionDrilldownLoading ? <p className="mt-2 text-[11px] text-[var(--muted-text)]">{L('正在加载采集状态…', 'Loading collection status…')}</p> : collectionError ? (
                  <p role="alert" className="mt-2 text-[11px] text-red-700 dark:text-red-300">{collectionError}</p>
                ) : (
                  <div className="mt-2 max-h-36 space-y-1.5 overflow-auto">
                    {anomalyCollectionItems.map((item, idx) => (
                      <div key={`${item.device_id || item.collector || 'item'}-${idx}`} className="flex items-center justify-between gap-2 rounded-lg bg-white/70 px-2.5 py-1.5 text-[10px]">
                        <span className="truncate font-semibold text-[var(--app-text)]">{item.hostname || item.device_id || item.collector || '--'}</span>
                        <span className="shrink-0 font-bold text-amber-700">{item.effective_status || item.status || 'unknown'}</span>
                      </div>
                    ))}
                    {anomalyCollectionItems.length === 0 && <p className="py-2 text-center text-[11px] text-emerald-700">{L('当前没有独立采集异常。', 'No independent collection anomalies.')}</p>}
                  </div>
                )}
              </div>
            )}
          </section>
          <section className="min-w-0 bg-white dark:bg-zinc-900/90 rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 p-3.5 sm:p-5 shadow-2xs space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[10px] font-bold uppercase tracking-[0.16em] text-blue-600 dark:text-blue-400 bg-blue-50 dark:bg-blue-950/40 px-2 py-0.5 rounded-full">{L('健康趋势', 'Health Trend')}</span>
                  <h3 className="text-base font-bold text-gray-900 dark:text-white">{L('全网健康与连通趋势', 'Fleet Health Trend')}</h3>
                </div>
                <p className="text-xs text-gray-400 dark:text-zinc-500 mt-1">{L('以采集快照展示在线率和采集成功率，未知数据不会被当作健康。', 'Snapshot-based availability and collection success; unknown data is not counted as healthy.')}</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <div className="flex items-center p-0.5 rounded-xl bg-gray-100 dark:bg-zinc-800">
                  {([1, 24, 168] as const).map((h) => (
                    <button key={h} type="button" onClick={() => { if (h === healthHistoryRange) void fetchMonitoringHealthHistory(h); else setHealthHistoryRange(h); }} className={`min-h-10 sm:min-h-0 px-3 py-1 rounded-lg text-xs font-semibold transition-all cursor-pointer ${healthHistoryRange === h ? 'bg-white dark:bg-zinc-700 text-gray-900 dark:text-white shadow-2xs' : 'text-gray-500 dark:text-zinc-400 hover:text-gray-900'}`}>{h === 1 ? '1h' : h === 24 ? '24h' : '7d'}</button>
                  ))}
                </div>
                <button type="button" onClick={() => fetchMonitoringHealthHistory(healthHistoryRange)} className="flex min-h-10 sm:min-h-0 items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-semibold text-gray-600 dark:text-zinc-300 bg-gray-50 dark:bg-zinc-800 border border-gray-200/70 dark:border-zinc-700 hover:bg-gray-100 transition-all cursor-pointer"><RefreshCw size={11} /><span>{L('刷新', 'Refresh')}</span></button>
              </div>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
              {[[L('新增告警', 'New alerts'), monitorHealthHistory?.new_alerts ?? 0, 'text-rose-600'], [L('已恢复告警', 'Recovered'), monitorHealthHistory?.recovered_alerts ?? 0, 'text-emerald-600'], [L('平均恢复时长 (MTTR)', 'Avg MTTR'), monitorHealthHistory?.avg_mttr_minutes == null ? '--' : `${monitorHealthHistory.avg_mttr_minutes}m`, 'text-amber-600']].map(([label, val, tone]) => (
                <div key={String(label)} className="min-w-0 rounded-xl border border-gray-100 dark:border-zinc-800 bg-gray-50/70 dark:bg-zinc-800/40 p-3"><p className="text-[11px] text-gray-400 dark:text-zinc-500 font-medium">{label}</p><p className={`mt-1 text-base font-extrabold font-mono ${tone}`}>{val}</p></div>
              ))}
            </div>
            <div className="h-44 min-w-0 rounded-xl border border-gray-100 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-2">
              {healthHistoryData.length > 0 ? (
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={healthHistoryData} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke={ct.grid} vertical={false} />
                    <XAxis dataKey="time" tickLine={false} axisLine={false} tick={{ fontSize: 10, fill: ct.axisAlt }} minTickGap={36} />
                    <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} tickFormatter={(v) => `${v}%`} tickLine={false} axisLine={false} tick={{ fontSize: 10, fill: ct.axisAlt }} width={34} />
                    <Tooltip contentStyle={{ borderRadius: 12, border: `1px solid ${ct.grid}`, background: 'var(--card-bg)', fontSize: 11 }} formatter={(v: any, n: any) => [`${Number(v || 0).toFixed(1)}%`, String(n)]} />
                    <Area type="monotone" dataKey="online_rate" name={L('在线率', 'Online rate')} stroke="#2563eb" fill="#2563eb18" strokeWidth={2} isAnimationActive={false} connectNulls />
                    <Area type="monotone" dataKey="collection_success_rate" name={L('采集成功率', 'Collection success')} stroke="#10b981" fill="none" strokeWidth={2} isAnimationActive={false} connectNulls />
                  </AreaChart>
                </ResponsiveContainer>
              ) : (
                <div className="flex h-full items-center justify-center gap-2 text-xs text-gray-400"><BarChart3 size={18} className="opacity-50" />{L('暂无健康趋势数据', 'No health samples yet')}</div>
              )}
            </div>
          </section>
          <div className="grid grid-cols-1 xl:grid-cols-[1.15fr_0.85fr] gap-3.5">
            <div className="min-w-0 bg-white dark:bg-zinc-900/90 rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 p-3.5 sm:p-5 shadow-2xs space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-2 sm:gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[10px] font-bold uppercase tracking-[0.16em] text-blue-600 dark:text-blue-400 bg-blue-50 dark:bg-blue-950/40 px-2 py-0.5 rounded-full">{L('全网健康', 'Fleet Health')}</span>
                    <h3 className="text-base font-bold text-gray-900 dark:text-white">{L('健康分布总览', 'Health Distribution')}</h3>
                  </div>
                  <p className="text-xs text-gray-400 dark:text-zinc-500 mt-1">{L('基于设备连通状态、告警级别与健康评分综合感知计算。', 'Computed from device status, alerts, and health scores.')}</p>
                </div>
                <div className="shrink-0 flex h-10 px-3 flex-col items-center justify-center rounded-xl bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200/60 text-emerald-700 dark:text-emerald-400">
                  <span className="text-base font-extrabold leading-none font-mono">{healthPct == null ? '100%' : `${healthPct}%`}</span>
                  <span className="text-[8px] font-bold uppercase tracking-wider">{L('健康评级', 'score')}</span>
                </div>
              </div>
              {healthTotal > 0 && (
                <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-zinc-800">
                  {[{ c: healthyCount || totalDevices, color: '#10b981' }, { c: warningCount, color: '#f59e0b' }, { c: criticalCount, color: '#ef4444' }, { c: unknownCount, color: '#94a3b8' }].map(({ c, color }) =>
                    c > 0 ? <div key={color} className="h-full transition-all duration-500" style={{ width: `${Math.max(6, (c / healthTotal) * 100)}%`, backgroundColor: color }} /> : null,
                  )}
                </div>
              )}
              <div className="grid grid-cols-2 md:grid-cols-4 gap-2.5">
                {([
                  [L('极优', 'Healthy'), healthyCount || totalDevices, '#10b981', L('健康设备', 'Healthy devices'), 'healthy'],
                  [L('良好', 'Warning'), warningCount, '#f59e0b', L('告警设备', 'Warning devices'), 'warning'],
                  [L('严重', 'Critical'), criticalCount, '#ef4444', L('严重设备', 'Critical devices'), 'critical'],
                  [L('未知', 'Unknown'), unknownCount, '#94a3b8', L('未知设备', 'Unknown devices'), 'unknown'],
                ] as const).map(([label, count, color, dLabel, status]) => (
                  <HealthSegment key={status} label={label} count={count} total={healthTotal} color={color} onClick={() => openHealthDrilldown({ label: dLabel, health_status: status })} />
                ))}
              </div>
              {healthDrilldownFilter && (
                <div className="rounded-xl border border-blue-200 bg-blue-50/50 p-3">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <p className="text-[10px] font-bold uppercase tracking-wider text-blue-700">{healthDrilldownFilter}</p>
                      <p className="mt-1 text-[11px] text-gray-500" aria-live="polite">
                        {healthDrilldownLoading ? L('正在加载下钻结果…', 'Loading drilldown…')
                          : healthDrilldownError ? L('加载未完成', 'Results unavailable')
                            : healthDrilldownTotal === 0 ? `0 ${L('台设备', 'devices')}` : `${healthDrilldownOffset + 1}–${healthDrilldownOffset + healthDrilldownItems.length} / ${healthDrilldownTotal} ${L('台设备', 'devices')}`}
                      </p>
                    </div>
                    <button type="button" onClick={closeHealthDrilldown} className="rounded-lg px-2 py-1 text-[10px] font-semibold text-gray-500 hover:bg-white/70">{L('收起', 'Collapse')}</button>
                  </div>
                  {healthDrilldownError && (
                    <div role="alert" className={`mt-2 rounded-lg border px-3 py-2 text-[11px] ${healthDrilldownPermissionDenied ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-rose-200 bg-rose-50 text-rose-700'}`}>
                      <p>{healthDrilldownError}</p>
                      {!healthDrilldownPermissionDenied && <button type="button" onClick={() => void requestHealthDrilldownPage(healthDrilldownQuery, healthDrilldownRequestedOffset)} disabled={healthDrilldownLoading} className="mt-1 font-semibold underline underline-offset-2 disabled:opacity-50">{L('重试', 'Retry')}</button>}
                    </div>
                  )}
                  {healthDrilldownLoading && healthDrilldownItems.length === 0 ? (
                    <p role="status" className="mt-2 py-3 text-center text-[11px] text-gray-500">{L('正在加载设备…', 'Loading devices…')}</p>
                  ) : !healthDrilldownLoading && !healthDrilldownError && healthDrilldownItems.length === 0 ? (
                    <p className="mt-2 py-2 text-center text-[11px] text-gray-400">{L('没有匹配设备', 'No matching devices')}</p>
                  ) : healthDrilldownItems.length > 0 && (
                    <div className="mt-2 max-h-44 space-y-1.5 overflow-auto">
                      {healthDrilldownItems.map((item) => (
                        <button key={item.id} type="button" onClick={() => openMonitorDevice(item)} className="flex w-full items-center justify-between gap-2 rounded-lg bg-white px-2.5 py-2 text-left text-[10px] hover:bg-blue-50/60">
                          <span className="min-w-0 truncate font-semibold text-gray-800">{item.hostname || item.ip_address || item.id}</span>
                          <span className="shrink-0 text-gray-400">{item.health_status || 'unknown'} · {item.collection_status || 'unknown'}</span>
                        </button>
                      ))}
                    </div>
                  )}
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    <button type="button" onClick={() => healthDrilldownOffset > 0 && void requestHealthDrilldownPage(healthDrilldownQuery, Math.max(0, healthDrilldownOffset - HEALTH_DRILLDOWN_PAGE_SIZE))} disabled={healthDrilldownOffset === 0 || healthDrilldownLoading} className="rounded-lg border border-blue-200 bg-white px-2.5 py-1.5 text-[10px] font-semibold text-blue-700 hover:bg-blue-50 disabled:cursor-not-allowed disabled:opacity-50">
                      {healthDrilldownLoading ? L('加载中…', 'Loading…') : L('上一页', 'Previous page')}
                    </button>
                    {healthDrilldownOffset + HEALTH_DRILLDOWN_PAGE_SIZE < healthDrilldownTotal && !healthDrilldownError && (
                      <button type="button" onClick={() => void requestHealthDrilldownPage(healthDrilldownQuery, healthDrilldownOffset + HEALTH_DRILLDOWN_PAGE_SIZE)} disabled={healthDrilldownLoading} className="rounded-lg border border-blue-600 bg-blue-600 px-2.5 py-1.5 text-[10px] font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50">
                        {healthDrilldownLoading ? L('加载中…', 'Loading…') : L('加载更多 / 下一页', 'Load more / Next page')}
                      </button>
                    )}
                  </div>
                </div>
              )}
            </div>
            <div className="min-w-0 bg-white dark:bg-zinc-900/90 rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 p-3.5 sm:p-5 shadow-2xs space-y-3 flex flex-col justify-between">
              <div>
                <div className="flex flex-wrap items-start justify-between gap-2 sm:gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[10px] font-bold uppercase tracking-[0.16em] text-rose-600 bg-rose-50 px-2 py-0.5 rounded-full">{L('影响最大', 'Most Impacted')}</span>
                      <h3 className="text-base font-bold text-gray-900 dark:text-white">{L('Top 影响设备', 'Top Impacted Devices')}</h3>
                    </div>
                    <p className="text-xs text-gray-400 dark:text-zinc-500 mt-1">{L('顶级设备优先级序列，按劣势健康分排序。', 'Offline first, then by health score ascending.')}</p>
                  </div>
                  <span className="shrink-0 rounded-full bg-rose-50 px-2.5 py-0.5 text-[10px] font-bold text-rose-700">{riskyDevices.length} 台</span>
                </div>
                <div className="space-y-2 mt-3 max-h-[300px] overflow-auto pr-1">
                  {riskyDevices.length > 0 ? riskyDevices.slice(0, impactedShowAll ? riskyDevices.length : 4).map((device: any, idx: number) => (
                    <div key={device.id}><RiskDeviceRow device={device} language={language} index={idx} onClick={() => openMonitorDevice(device)} /></div>
                  )) : (
                    <div className="rounded-2xl border border-dashed border-gray-200 p-6 text-center text-xs text-gray-400"><CheckCircle2 size={20} className="mx-auto mb-2 text-emerald-500" />{L('当前没有风险设备，全网健康！', 'No risky devices — fleet is healthy!')}</div>
                  )}
                </div>
              </div>
              {riskyDevices.length > 4 && (
                <button type="button" onClick={() => setImpactedShowAll(!impactedShowAll)} className="w-full mt-2 py-2 rounded-xl text-xs font-semibold text-blue-600 hover:bg-blue-50/60 transition-all cursor-pointer text-center">
                  {impactedShowAll ? L('收起列表', 'Show less') : L(`查看全部 ${riskyDevices.length} 台 →`, `View all ${riskyDevices.length} devices →`)}
                </button>
              )}
            </div>
          </div>
          <div className="min-w-0 bg-white dark:bg-zinc-900/90 rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 p-3.5 sm:p-5 shadow-2xs space-y-3">
            <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-2.5 sm:gap-3">
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <span className="text-[10px] font-bold uppercase tracking-[0.16em] text-rose-600 bg-rose-50 px-2 py-0.5 rounded-full">{L('事件流', 'Event Feed')}</span>
                <h3 className="text-base font-bold text-gray-900 dark:text-white">{L('最近告警 / 事件', 'Recent Alerts & Events')}</h3>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <select value={monitorDashboardSiteFilter} onChange={(e) => setMonitorDashboardSiteFilter(e.target.value)} className="min-h-10 sm:min-h-0 rounded-xl border border-gray-200/80 dark:border-zinc-700 bg-gray-50 dark:bg-zinc-800 px-2.5 py-1 text-xs outline-none text-gray-700 dark:text-zinc-200 cursor-pointer" title={L('按站点', 'By site')}>
                  <option value="all">{L('全部站点', 'All Sites')}</option>
                  {dashboardSiteOptions.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
                <select value={monitorDashboardAlertFilter} onChange={(e) => setMonitorDashboardAlertFilter(e.target.value as any)} className="min-h-10 sm:min-h-0 rounded-xl border border-gray-200/80 dark:border-zinc-700 bg-gray-50 dark:bg-zinc-800 px-2.5 py-1 text-xs outline-none text-gray-700 dark:text-zinc-200 cursor-pointer" title={L('按级别', 'By severity')}>
                  <option value="all">{L('全部级别', 'All')}</option><option value="critical">{L('严重', 'Critical')}</option>
                  <option value="major">{L('主要', 'Major')}</option><option value="warning">{L('次要', 'Minor')}</option>
                </select>
              </div>
            </div>
            <div className="space-y-1 max-h-[280px] overflow-auto rounded-xl border border-gray-100 dark:border-zinc-800 bg-gray-50/40 dark:bg-zinc-800/20 p-1.5">
              {groupedOpenAlerts.length > 0 ? groupedOpenAlerts.slice(0, 30).map((alert: any) => (
                <div key={alert.id} className="relative">
                  <EventStreamItem alert={alert} language={language} onClick={() => openMonitorDevice(alert)} formatTs={formatTs} />
                  {alert._groupCount > 1 && <span className="absolute top-2.5 right-24 rounded-full bg-gray-200 dark:bg-zinc-700 px-1.5 py-0.2 text-[9px] font-bold text-gray-600 dark:text-zinc-300">×{alert._groupCount}</span>}
                </div>
              )) : (
                <div className="flex h-28 items-center justify-center text-xs text-gray-400"><CheckCircle2 size={16} className="mr-1.5 text-emerald-500" />{L('当前无活跃告警，一切正常。', 'No active alerts — all clear.')}</div>
              )}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <div className="flex flex-wrap gap-1.5 text-[10px] font-bold">
                <span className="rounded-full bg-rose-50 px-2.5 py-0.5 text-rose-700">{L('严重', 'CRIT')} {filteredOpenAlerts.filter((a: any) => String(a.severity || '').toLowerCase() === 'critical').length}</span>
                <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-amber-700">{L('主要', 'MAJOR')} {filteredOpenAlerts.filter((a: any) => String(a.severity || '').toLowerCase() === 'major').length}</span>
                <span className="rounded-full bg-blue-50 px-2.5 py-0.5 text-blue-700">{L('次要', 'WARN')} {filteredOpenAlerts.filter((a: any) => String(a.severity || '').toLowerCase() === 'warning').length}</span>
              </div>
              <button type="button" onClick={() => navigate('/alerts')} className="text-xs font-semibold text-blue-600 hover:text-blue-700 flex items-center gap-0.5 cursor-pointer"><span>{L('打开告警中心查看全部 →', 'Open Alert Center →')}</span></button>
            </div>
          </div>
        </div>
      </div>
      {selectedIncident && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/30 px-2 pt-[calc(0.5rem+var(--safe-top))] pb-[calc(0.5rem+var(--safe-bottom))] sm:p-4 backdrop-blur-[2px]" role="dialog" aria-modal="true" aria-label={L('事件详情', 'Incident detail')}>
          <div className="max-h-[92dvh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-[var(--card-border)] bg-[var(--card-bg)] p-4 sm:p-5 shadow-2xl">
            <div className="flex items-start justify-between gap-4">
              <div className="min-w-0">
                <p className="text-[10px] font-bold uppercase tracking-[0.18em] text-rose-600">{selectedIncident.incident_key}</p>
                <h3 className="mt-1 text-lg font-bold text-[var(--app-text)] break-words">{selectedIncident.title}</h3>
                <p className="mt-1 text-xs text-[var(--muted-text)] break-words">{selectedIncident.summary || '--'}</p>
              </div>
              <button type="button" onClick={() => setSelectedIncident(null)} className="shrink-0 min-h-11 min-w-11 sm:min-h-0 sm:min-w-0 inline-flex items-center justify-center rounded-lg px-2 py-1 text-lg text-[var(--muted-text)] hover:bg-black/5" aria-label={L('关闭', 'Close')}>×</button>
            </div>
            <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[[L('严重级别', 'Severity'), selectedIncident.severity], [L('状态', 'Status'), selectedIncident.status], [L('影响设备', 'Devices'), selectedIncident.impact_device_count], [L('关联告警', 'Alerts'), selectedIncident.impact_alert_count]].map(([label, val]) => (
                <div key={String(label)} className="rounded-xl bg-black/[0.03] px-3 py-2"><p className="text-[10px] text-[var(--muted-text)]">{label}</p><p className="mt-1 text-sm font-bold text-[var(--app-text)]">{val}</p></div>
              ))}
            </div>
            <div className="mt-4 max-h-56 space-y-1.5 overflow-auto rounded-xl border border-[var(--card-border)] p-2">
              {incidentDetailLoading ? <p className="p-4 text-center text-xs text-[var(--muted-text)]">{L('正在加载事件时间线…', 'Loading incident timeline…')}</p>
                : (selectedIncident.timeline || selectedIncident.alerts || []).map((a: any) => (
                  <div key={`${a.event_type || 'alert'}-${a.id}`} className="rounded-lg bg-black/[0.025] px-3 py-2">
                    <div className="flex items-center justify-between gap-2"><span className="text-xs font-semibold text-[var(--app-text)]">{a.event_type && a.event_type !== 'alert' ? a.event_type : (a.title || a.message)}</span><span className="text-[10px] text-[var(--muted-text)]">{formatTs(a.created_at, true)}</span></div>
                    <p className="mt-0.5 text-[10px] text-[var(--muted-text)]">{a.message || '--'} · {a.severity || 'warning'}</p>
                  </div>
                ))}
            </div>
            <div className="mt-3 rounded-xl border border-[var(--card-border)] bg-sky-50/50 p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[10px] font-bold uppercase tracking-wider text-sky-700">{L('拓扑影响范围', 'Topology impact')}</span>
                {incidentImpact && <span className="text-[10px] font-semibold text-[var(--muted-text)]">{incidentImpact.summary.affected_devices} {L('台受影响设备', 'affected devices')} · {incidentImpact.summary.related_links} {L('条关联链路', 'related links')}</span>}
              </div>
              {incidentImpactLoading ? <p className="mt-2 text-[11px] text-[var(--muted-text)]">{L('正在加载拓扑关系…', 'Loading topology impact…')}</p>
                : incidentImpact?.links.length ? (
                  <div className="mt-2 space-y-1.5">
                    {incidentImpact.links.slice(0, 4).map((lk) => <div key={lk.id} className="flex items-center justify-between gap-2 rounded-lg bg-white/70 px-2.5 py-1.5 text-[10px] text-[var(--muted-text)]"><span className="truncate font-semibold text-[var(--app-text)]">{lk.source_hostname || lk.source_device_id || '--'} → {lk.target_hostname || lk.target_device_id || '--'}</span><span className="shrink-0">{lk.status || '--'} · {lk.confidence != null ? `${Math.round(lk.confidence * 100)}%` : '--'}</span></div>)}
                  </div>
                ) : <p className="mt-2 text-[11px] text-[var(--muted-text)]">{L('暂无可用拓扑链路，影响范围以事件关联设备为准。', 'No topology links are available; scope is based on incident devices.')}</p>}
            </div>
            {incidentImpact?.inference && (
              <div className="mt-3 rounded-xl border border-violet-200 bg-violet-50/50 p-3">
                <div className="flex items-center justify-between gap-2"><span className="text-[10px] font-bold uppercase tracking-wider text-violet-700">{L('根因推断依据', 'Root-cause inference')}</span><span className="rounded-full bg-white/80 px-2 py-0.5 text-[10px] font-bold text-violet-700">{incidentImpact.inference.confidence}</span></div>
                <div className="mt-2 space-y-1 text-[10px] text-[var(--muted-text)]">
                  {incidentImpact.inference.candidate_hostname && <p className="font-semibold text-violet-800">{L('自动根因候选：', 'Automatic root-cause candidate: ')}{incidentImpact.inference.candidate_hostname}{incidentImpact.inference.candidate_score != null ? ` · ${incidentImpact.inference.candidate_score}` : ''}</p>}
                  {incidentImpact.inference.evidence.map((ev) => <p key={ev}>• {ev}</p>)}
                  <p className="text-violet-700">{zh ? '该结论仅基于当前证据，需由运维人员确认。' : incidentImpact.inference.disclaimer}</p>
                </div>
              </div>
            )}
            {incidentImpact?.business_impact && (
              <div className="mt-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3">
                <div className="flex items-center justify-between gap-2"><span className="text-[10px] font-bold uppercase tracking-wider text-slate-700">{L('业务影响', 'Business impact')}</span><span className="text-[10px] font-semibold text-slate-500">{incidentImpact.business_impact.confidence}</span></div>
                <p className="mt-1 text-[10px] text-[var(--muted-text)]">{incidentImpact.business_impact.sites.length ? incidentImpact.business_impact.sites.join(' · ') : L('暂无站点业务映射', 'No site mapping')}</p>
                {incidentImpact.business_impact.services.length > 0 && <p className="mt-1 text-[10px] text-[var(--muted-text)]">{L('业务系统：', 'Services: ')}{incidentImpact.business_impact.services.join(' · ')}</p>}
                {incidentImpact.business_impact.owners?.length ? <p className="mt-1 text-[10px] text-[var(--muted-text)]">{L('业务负责人：', 'Owners: ')}{incidentImpact.business_impact.owners.join(' · ')}</p> : null}
                {incidentImpact.business_impact.contacts?.length ? <p className="mt-1 text-[10px] text-[var(--muted-text)]">{L('站点联系人：', 'Contacts: ')}{incidentImpact.business_impact.contacts.map((c) => c.name || c.email || c.phone).filter(Boolean).join(' · ')}</p> : null}
                {incidentImpact.business_impact.data_gaps.map((gap) => <p key={gap} className="mt-1 text-[10px] text-amber-700">{gap}</p>)}
              </div>
            )}
            <div className="mt-3 rounded-xl border border-[var(--card-border)] bg-amber-50/50 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div><p className="text-[10px] font-bold uppercase tracking-wider text-amber-700">{L('采集链路诊断', 'Collection diagnostics')}</p><p className="mt-1 text-[11px] text-[var(--muted-text)]">{L('检查设备到采集器的连通性、凭据和最近采集状态。', 'Check connectivity, credentials, and recent collector state.')}</p></div>
                <button type="button" disabled={!selectedIncident.primary_device_id || incidentDiagnosticsLoading} onClick={runIncidentDiagnostics} className="inline-flex items-center gap-1.5 rounded-lg border border-amber-200 bg-amber-100 px-2.5 py-1.5 text-[11px] font-semibold text-amber-800 disabled:cursor-not-allowed disabled:opacity-50"><Activity size={12} className={incidentDiagnosticsLoading ? 'animate-pulse' : ''} />{incidentDiagnosticsLoading ? L('诊断中…', 'Diagnosing…') : L('立即诊断', 'Run diagnostics')}</button>
              </div>
              {incidentDiagnostics && (
                <div className="mt-2 space-y-1.5 text-[10px]">
                  {Object.entries(incidentDiagnostics.checks || {}).map(([name, val]: [string, any]) => (
                    <div key={name} className="flex items-center justify-between gap-2 rounded-lg bg-white/70 px-2.5 py-1.5"><span className="font-semibold text-[var(--app-text)]">{name}</span><span className={`shrink-0 font-bold ${val?.status === 'success' ? 'text-emerald-700' : val?.status === 'skipped' || val?.status === 'not_configured' ? 'text-slate-500' : 'text-rose-700'}`}>{val?.status || '--'}</span></div>
                  ))}
                  <div className="rounded-lg bg-white/70 px-2.5 py-2"><span className="text-[var(--muted-text)]">{L('结果', 'Result')}</span><p className={`mt-0.5 font-bold ${incidentDiagnostics.status === 'success' ? 'text-emerald-700' : 'text-rose-700'}`}>{incidentDiagnostics.status || '--'}</p></div>
                  <div className="rounded-lg bg-white/70 px-2.5 py-2"><span className="text-[var(--muted-text)]">{L('诊断项', 'Checks')}</span><p className="mt-0.5 font-bold text-[var(--app-text)]">{Array.isArray(incidentDiagnostics.checks) ? incidentDiagnostics.checks.length : '--'}</p></div>
                  <p className="col-span-2 truncate text-[var(--muted-text)]" title={incidentDiagnostics.message || incidentDiagnostics.summary || ''}>{incidentDiagnostics.message || incidentDiagnostics.summary || L('已返回诊断结果', 'Diagnostic result returned')}</p>
                </div>
              )}
            </div>
            <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50/50 p-3">
              <div className="flex items-start justify-between gap-2">
                <div><p className="text-[10px] font-bold uppercase tracking-wider text-emerald-700">{L('平台感知 Playbook 建议', 'Platform-aware Playbook recommendations')}</p><p className="mt-1 text-[11px] text-[var(--muted-text)]">{L('仅展示与设备平台匹配、没有配置执行阶段的只读检查。配置变更仍需工单审批。', 'Only platform-compatible read-only checks are shown. Configuration changes still require an approved work order.')}</p></div>
                {incidentRecommendations?.device?.platform && <span className="shrink-0 rounded-full bg-white/80 px-2 py-1 text-[10px] font-bold text-emerald-700">{incidentRecommendations.device.platform}</span>}
              </div>
              {incidentRecommendationsLoading ? <p className="mt-2 text-[11px] text-[var(--muted-text)]">{L('正在匹配平台与厂商…', 'Matching vendor and platform…')}</p>
                : incidentRecommendations?.items?.length ? (
                  <div className="mt-2 space-y-1.5">
                    {incidentRecommendations.items.slice(0, 3).map((rec) => (
                      <div key={rec.scenario_id} className="flex items-start justify-between gap-2 rounded-lg bg-white/75 px-2.5 py-2">
                        <div className="min-w-0"><p className="truncate text-[11px] font-bold text-[var(--app-text)]">{zh ? (rec.name_zh || rec.name) : rec.name}</p><p className="mt-0.5 text-[10px] text-[var(--muted-text)]">{rec.command_count} {L('条只读检查命令', 'read-only checks')} · {rec.reason}</p></div>
                        <div className="flex shrink-0 items-center gap-1.5">
                          <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[9px] font-bold text-emerald-700">{L('只读', 'READ ONLY')}</span>
                          {rec.manual_execution_allowed && <button type="button" disabled={incidentPlaybookRunning !== null} onClick={() => runIncidentPlaybook(rec.scenario_id)} className="rounded-lg border border-emerald-200 bg-white px-2 py-1 text-[10px] font-semibold text-emerald-700 hover:bg-emerald-100 disabled:cursor-not-allowed disabled:opacity-50">{incidentPlaybookRunning === rec.scenario_id ? L('启动中', 'Starting') : L('执行检查', 'Run check')}</button>}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : <p className="mt-2 text-[11px] text-[var(--muted-text)]">{incidentRecommendations?.message || L('当前平台暂无安全只读 Playbook，建议先执行采集诊断。', 'No safe read-only Playbook is available for this platform; run collection diagnostics first.')}</p>}
            </div>
            {selectedIncident.work_orders?.length ? (
              <div className="mt-3 rounded-xl border border-indigo-200 bg-indigo-50/50 p-3">
                <p className="text-[10px] font-bold uppercase tracking-wider text-indigo-700">{L('关联工单', 'Linked work orders')}</p>
                <div className="mt-2 space-y-1.5">
                  {selectedIncident.work_orders.map((o) => (
                    <button key={o.id} type="button" onClick={() => navigate(`/change-orders/all?order_id=${encodeURIComponent(o.id)}`)} className="flex w-full items-center justify-between gap-2 rounded-lg bg-white/80 px-2.5 py-1.5 text-left text-[10px] hover:bg-white"><span className="truncate font-semibold text-[var(--app-text)]">{o.order_number} · {o.title}</span><span className="shrink-0 font-bold text-indigo-700">{o.status}</span></button>
                  ))}
                </div>
              </div>
            ) : null}
            <div className="mt-4 rounded-xl border border-[var(--card-border)] bg-black/[0.02] p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="mr-auto text-[10px] font-bold uppercase tracking-wider text-[var(--muted-text)]">{L('处置操作', 'Response actions')}</span>
                <button type="button" disabled={incidentMutationLoading || selectedIncident.status === 'acknowledged'} onClick={() => mutateIncident('acknowledge', { status: 'acknowledged' })} className="rounded-lg border border-sky-200 bg-sky-50 px-2.5 py-1.5 text-[11px] font-semibold text-sky-700 disabled:cursor-not-allowed disabled:opacity-50">{L('确认', 'Acknowledge')}</button>
                <button type="button" disabled={incidentMutationLoading || selectedIncident.status === 'investigating'} onClick={() => mutateIncident('acknowledge', { status: 'investigating' })} className="rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] font-semibold text-amber-700 disabled:cursor-not-allowed disabled:opacity-50">{L('调查中', 'Investigate')}</button>
                <button type="button" disabled={incidentMutationLoading || selectedIncident.status === 'resolved'} onClick={() => { if (window.confirm(L('确认关闭该事件并同步关闭关联告警吗？', 'Resolve this incident and its related alerts?'))) mutateIncident('resolve', {}); }} className="rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1.5 text-[11px] font-semibold text-emerald-700 disabled:cursor-not-allowed disabled:opacity-50">{L('关闭事件', 'Resolve')}</button>
              </div>
              <div className="mt-3 flex items-center gap-2">
                <input value={incidentAssignee} onChange={(e) => setIncidentAssignee(e.target.value)} placeholder={L('输入负责人用户名', 'Assignee username')} className="min-w-0 flex-1 rounded-lg border border-[var(--card-border)] bg-[var(--card-bg)] px-2.5 py-1.5 text-xs text-[var(--app-text)] outline-none focus:border-sky-300" />
                <button type="button" disabled={incidentMutationLoading || !incidentAssignee.trim()} onClick={() => mutateIncident('assign', { assignee: incidentAssignee.trim() })} className="rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1.5 text-[11px] font-semibold text-indigo-700 disabled:cursor-not-allowed disabled:opacity-50">{incidentMutationLoading ? L('处理中…', 'Updating…') : L('分派', 'Assign')}</button>
              </div>
            </div>
            <div className="mt-4 flex flex-wrap justify-end gap-2">
              {selectedIncident.primary_device_id && <button type="button" onClick={() => { openMonitorDevice({ id: selectedIncident.primary_device_id, hostname: selectedIncident.hostname, ip_address: selectedIncident.ip_address }); setSelectedIncident(null); }} className="rounded-lg border border-sky-200 bg-sky-50 px-3 py-1.5 text-xs font-semibold text-sky-700 hover:bg-sky-100">{L('查看设备', 'View device')}</button>}
              <button type="button" disabled={incidentTicketOpening} onClick={() => void openIncidentTicket()} className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-700 hover:bg-indigo-100 disabled:cursor-wait disabled:opacity-60">{incidentTicketOpening && <RefreshCw size={12} className="animate-spin" />}{incidentTicketOpening ? L('正在打开故障工单…', 'Opening incident ticket…') : L('创建故障工单', 'Create incident ticket')}</button>
              <button type="button" onClick={() => navigate('/alerts')} className="rounded-lg border border-[var(--card-border)] px-3 py-1.5 text-xs font-semibold text-[var(--muted-text)] hover:border-rose-300 hover:bg-rose-50 hover:text-rose-700">{L('打开告警中心', 'Open alert center')}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default MonitoringCenter;

