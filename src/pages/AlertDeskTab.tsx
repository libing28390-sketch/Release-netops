import React, { useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { useSearchParams } from 'react-router-dom';
import {
  Activity, AlertTriangle, Bell, CheckCircle2, CheckSquare, Clock, Eye, ExternalLink,
  MapPin, Network, RefreshCw, Repeat, Search, Square, UserCheck, Wrench, X,
} from 'lucide-react';
import type { AlertDetailResponse, AlertListResponse, AlertRecord } from '../types';
import Pagination from '../components/Pagination';
import { DataTable } from '../components/DataTable';
import PageHero from '../components/PageHero';
import { ActionIconButton, ActionIconGroup } from '../components/ui/ActionIconButton';
import { TableActionCell, TableActionHeader } from '../components/ui/TableActionColumn';
import { ListSearchInput, ListToolbar } from '../components/ui/TableListControls';
import type { TableExportData } from '../components/ui/TableExportMenu';
import { alertWorkflowBadgeClass, severityBadgeClass } from '../components/shared';
import { authHeaders } from '../api/http';
import { useFocusTrap } from '../hooks/useFocusTrap';
import { useIsMobile } from '../hooks/useIsMobile';
import { listSites } from '../api/cmdb';
import { fetchAllPaginatedItems } from '../utils/pagination';
import { alertSiteLabel, buildAlertDeskExportData, buildAlertSiteLabels, getAlertDeskExportHeaders } from './alertTableExport';
import { useAlertSiteLabels } from './useAlertSiteLabels';
import AlertDeskColumnToggle from './AlertDeskColumnToggle';
import { ALERT_DESK_COLUMN_DEFS, loadAlertDeskColumnVisibility, saveAlertDeskColumnVisibility, setAlertDeskColumnVisibility } from './alertDeskColumns';
import {
  alertPanelClass,
  alertSecondaryButtonClass,
  alertTableActionButtonClass,
  AlertPageCommonProps,
  collectorSourceLabel,
  deliveryChannelLabel,
  deliveryErrorLabel,
  deliveryStatusLabel,
  formatDuration,
  formatTs,
  metricTypeLabel,
  severityLabel,
  useAlertOverlayDismiss,
  workflowLabel,
} from './alertManagementShared';

interface AlertDeskTabProps extends AlertPageCommonProps {
  onOpenMaintenanceForAlert?: (alert: AlertRecord | null) => void;
  onNavigateToDevice?: (deviceId: string) => void;
  onNavigateToTopology?: (deviceId: string) => void;
}

interface AlertActivityItem {
  id: string;
  event_type: string;
  from_state?: string | null;
  to_state?: string | null;
  actor_id?: string | null;
  created_at: string;
  metadata?: Record<string, unknown>;
}

const ACTIVITY_EVENT_LABELS: Record<string, [string, string]> = {
  OPENED: ['触发告警', 'Alert triggered'],
  REOPENED: ['告警重新触发', 'Alert reopened'],
  ACKNOWLEDGED: ['已确认知悉', 'Acknowledged'],
  INVESTIGATING: ['已开始排查', 'Investigating'],
  ASSIGNED: ['已分派处理人', 'Assigned'],
  NOTE_UPDATED: ['更新了处理备注', 'Note updated'],
  SUPPRESSED: ['已临时屏蔽', 'Suppressed'],
  RESOLVED: ['已关闭恢复', 'Resolved'],
  AUTO_RESOLVED: ['已自动恢复', 'Auto-resolved'],
  NOTIFICATION_SENT: ['通知已发出', 'Notification sent'],
  NOTIFICATION_FAILED: ['通知发送失败', 'Notification failed'],
  NOTIFICATION_RETRYING: ['通知重试中', 'Notification retrying'],
  ESCALATED: ['告警已升级', 'Escalated'],
};
const ACTIVITY_STATE_LABELS: Record<string, [string, string]> = {
  open: ['待处理', 'Open'],
  acknowledged: ['已确认', 'Acknowledged'],
  investigating: ['排查中', 'Investigating'],
  suppressed: ['已屏蔽', 'Suppressed'],
  resolved: ['已关闭', 'Resolved'],
};
const cleanAuditTs = (raw: string) => formatTs(String(raw || '').replace(/\.\d+(?=[+-]\d{2}|Z|$)/, ''));

type AlertRequestError = 'permission' | 'load';

const STATUS_FILTERS = new Set(['open', 'unresolved', 'acknowledged', 'investigating', 'suppressed', 'all_active']);
const SEVERITY_FILTERS = new Set(['all', 'critical', 'major', 'warning']);
const STATUS_TABS = [
  { value: 'open', zh: '待处理', en: 'Open' },
  { value: 'unresolved', zh: '未恢复', en: 'Unresolved' },
  { value: 'acknowledged', zh: '已确认', en: 'Acknowledged' },
  { value: 'investigating', zh: '处理中', en: 'Investigating' },
  { value: 'suppressed', zh: '维护抑制', en: 'Suppressed' },
  { value: 'all_active', zh: '全部', en: 'All' },
] as const;
const COL_MIN_WIDTHS = [
  'min-w-[160px]', 'min-w-[250px]', 'min-w-[125px]', 'min-w-[88px]', 'min-w-[140px]',
  'min-w-[125px]', 'min-w-[100px]', 'min-w-[120px]', 'min-w-[100px]', 'min-w-[105px]',
  'min-w-[100px]', 'min-w-[180px]', 'min-w-[155px]',
] as const;

const SEVERITY_STYLES: Record<string, { pill: string; dot: string; bar: string; header: string; iconBg: string; icon: string }> = {
  critical: {
    pill: 'bg-rose-50 text-rose-700 border border-rose-200/50 shadow-rose-100',
    dot: 'bg-rose-500 shadow-[0_0_8px_#f43f5e]',
    bar: 'bg-gradient-to-r from-red-500 via-red-400 to-rose-400',
    header: 'bg-gradient-to-b from-red-50/60 to-transparent',
    iconBg: 'bg-red-50 ring-1 ring-red-200/60',
    icon: 'text-red-500',
  },
  major: {
    pill: 'bg-amber-50 text-amber-700 border border-amber-200/50 shadow-amber-100',
    dot: 'bg-amber-500 shadow-[0_0_8px_#f59e0b]',
    bar: 'bg-gradient-to-r from-orange-500 via-orange-400 to-amber-400',
    header: 'bg-gradient-to-b from-orange-50/60 to-transparent',
    iconBg: 'bg-orange-50 ring-1 ring-orange-200/60',
    icon: 'text-orange-500',
  },
  warning: {
    pill: 'bg-blue-50 text-blue-700 border border-blue-200/50 shadow-blue-100',
    dot: 'bg-blue-500 shadow-[0_0_8px_#3b82f6]',
    bar: 'bg-gradient-to-r from-amber-500 via-amber-400 to-yellow-400',
    header: 'bg-gradient-to-b from-amber-50/60 to-transparent',
    iconBg: 'bg-amber-50 ring-1 ring-amber-200/60',
    icon: 'text-amber-500',
  },
  default: {
    pill: 'bg-blue-50 text-blue-700 border border-blue-200/50 shadow-blue-100',
    dot: 'bg-blue-500 shadow-[0_0_8px_#3b82f6]',
    bar: 'bg-gradient-to-r from-slate-400 via-slate-300 to-slate-400',
    header: 'bg-gradient-to-b from-slate-50/60 to-transparent',
    iconBg: 'bg-slate-50 ring-1 ring-slate-200/60',
    icon: 'text-slate-500',
  },
};

function AlertSearch({ language, apply }: { language: string; apply: (value: string) => void }) {
  const [draft, setDraft] = useState('');
  const applied = useRef('');
  useEffect(() => {
    if (draft === applied.current) return;
    const timer = window.setTimeout(() => {
      applied.current = draft;
      apply(draft);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [draft, apply]);
  return (
    <ListSearchInput
      language={language}
      className="w-full min-w-0"
      aria-label={language === 'zh' ? '搜索告警标题、设备、接口或 IP' : 'Search alert title, device, interface, or IP'}
      value={draft}
      onChange={e => setDraft(e.target.value)}
      placeholder={language === 'zh' ? '搜索标题、设备、接口、IP' : 'Search title, device, interface, IP'}
      onClear={() => setDraft('')}
    />
  );
}

const AlertDeskTab: React.FC<AlertDeskTabProps> = ({language, currentUsername, currentRole, showToast, onOpenMaintenanceForAlert, onNavigateToDevice, onNavigateToTopology,}) => {
  const L = <T,>(zh: T, en: T): T => (language === 'zh' ? zh : en);
  const canManage = currentRole === 'Administrator' || currentRole === 'Operator';
  const isMobile = useIsMobile();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedStatus = searchParams.get('status') || '';
  const requestedSeverity = searchParams.get('severity') || '';
  const requestedSiteId = searchParams.get('site_id') || '';
  const [rows, setRows] = useState<AlertRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [listError, setListError] = useState<AlertRequestError | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [statusFilter, setStatusFilter] = useState(() => (STATUS_FILTERS.has(requestedStatus) ? requestedStatus : 'open'));
  const [siteIdFilter, setSiteIdFilter] = useState(() => requestedSiteId || 'all');
  const [severityFilter, setSeverityFilter] = useState(() => (SEVERITY_FILTERS.has(requestedSeverity) ? requestedSeverity : 'all'));
  const [appliedSearch, setAppliedSearch] = useState('');
  const alertsRequestSequence = useRef(0);
  const alertsRequestController = useRef<AbortController | null>(null);
  const [selectedAlertId, setSelectedAlertId] = useState<string | null>(null);
  const selectedAlertRef = useRef(selectedAlertId);
  selectedAlertRef.current = selectedAlertId;
  const [selectedDetail, setSelectedDetail] = useState<AlertDetailResponse | null>(null);
  const [activity, setActivity] = useState<AlertActivityItem[]>([]);
  const [activityError, setActivityError] = useState(false);
  const [activityLoading, setActivityLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<AlertRequestError | null>(null);
  const detailRequestSequence = useRef(0);
  const detailDialogRef = useRef<HTMLDivElement>(null);
  const [detailNote, setDetailNote] = useState('');
  const [assignValue, setAssignValue] = useState('');
  const [actionLoading, setActionLoading] = useState<'ack' | 'assign' | 'note' | 'resolve' | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [statusCounts, setStatusCounts] = useState<Record<string, number>>({});
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [alertColumns, setAlertColumns] = useState(loadAlertDeskColumnVisibility);
  const siteLabels = useAlertSiteLabels();
  const exportHeaders = getAlertDeskExportHeaders(language);
  const visibleAlertColumns = ALERT_DESK_COLUMN_DEFS.flatMap((col, index) => (alertColumns[col.key] ? [{ ...col, index }] : []));
  const allSelected = rows.length > 0 && rows.every((r) => selectedIds.has(r.id));
  useEffect(() => saveAlertDeskColumnVisibility(alertColumns), [alertColumns]);
  useEffect(() => {
    setSiteIdFilter(requestedSiteId || 'all');
    setStatusFilter(STATUS_FILTERS.has(requestedStatus) ? requestedStatus : 'open');
    setSeverityFilter(SEVERITY_FILTERS.has(requestedSeverity) ? requestedSeverity : 'all');
    setPage(1);
  }, [requestedSiteId, requestedStatus, requestedSeverity]);
  const applySearch = React.useCallback((value: string) => {
    setPage(1);
    setAppliedSearch(value);
  }, []);
  useEffect(() => () => { alertsRequestSequence.current += 1; alertsRequestController.current?.abort(); }, []);
  const exportAllAlerts = async (): Promise<TableExportData> => {
    const params = new URLSearchParams({ status: statusFilter, severity: severityFilter, site: 'all', site_id: siteIdFilter, assignee: 'all', include_filters: 'false', search: appliedSearch, });
    const [items, sites] = await Promise.all([ fetchAllPaginatedItems<AlertRecord>('/api/alerts', params, 100), listSites().catch(() => []), ]);
    const exportData = buildAlertDeskExportData(items, language, {
      severity: (v) => severityLabel(v, language),
      workflow: (v) => workflowLabel(v, language),
      metricType: (v) => metricTypeLabel(v, language),
      timestamp: formatTs,
      duration: (v) => formatDuration(v, language),
      unassigned: L('未分派', 'Unassigned'),
    }, buildAlertSiteLabels(sites));
    const idx = visibleAlertColumns.map((c) => c.index);
    return { headers: idx.map((i) => exportData.headers[i]), rows: exportData.rows.map((r) => idx.map((i) => r[i])) };
  };
  const loadAlerts = async (background = false) => {
    if (background && alertsRequestController.current) return;
    alertsRequestController.current?.abort();
    const controller = new AbortController();
    alertsRequestController.current = controller;
    const reqSeq = ++alertsRequestSequence.current;
    if (!background) setLoading(true);
    setListError(null);
    let reqErr: AlertRequestError = 'load';
    try {
      if (!localStorage.getItem('netops_token')) {
        if (reqSeq !== alertsRequestSequence.current) return;
        setRows([]); setTotal(0); setStatusCounts({}); setSelectedIds(new Set()); setListError('permission');
        setSelectedAlertId(null); setSelectedDetail(null); selectedAlertRef.current = null;
        return;
      }
      const params = new URLSearchParams({
        page: String(page), page_size: String(pageSize), status: statusFilter, severity: severityFilter,
        site: 'all', site_id: siteIdFilter, assignee: 'all', include_filters: 'false', search: appliedSearch,
      });
      const resp = await fetch(`/api/alerts?${params.toString()}`, { headers: authHeaders(), signal: controller.signal });
      if (!resp.ok) {
        if (resp.status === 401 || resp.status === 403) reqErr = 'permission';
        throw new Error('Failed to load alerts');
      }
      const data: AlertListResponse = await resp.json();
      if (reqSeq !== alertsRequestSequence.current) return;
      if (!Array.isArray(data.items)) throw new Error('Invalid alert list');
      const items = data.items;
      if (page > 1 && !items.length && data.total <= (page - 1) * pageSize) {
        setPage(Math.max(1, Math.ceil(data.total / pageSize)));
        return;
      }
      setRows(items);
      setTotal(data.total && data.total > 0 ? data.total : items.length);
      setStatusCounts(data.status_counts || {});
      setSelectedIds(prev => background ? new Set([...prev].filter(id => items.some(item => item.id === id))) : new Set());
      if (selectedAlertRef.current && !items.some((item) => item.id === selectedAlertRef.current)) {
        selectedAlertRef.current = null;
        setSelectedAlertId(null);
        setSelectedDetail(null);
      }
    } catch (error) {
      if (controller.signal.aborted || reqSeq !== alertsRequestSequence.current) return;
      console.error(error);
      setRows([]); setTotal(0); setStatusCounts({}); setSelectedIds(new Set());
      setSelectedAlertId(null); setSelectedDetail(null); selectedAlertRef.current = null;
      setListError(reqErr);
      showToast(L('加载告警列表失败', 'Failed to load alerts'), 'error');
    } finally {
      if (reqSeq === alertsRequestSequence.current) {
        alertsRequestController.current = null;
        setLoading(false);
      }
    }
  };
  const loadDetail = async (alertId: string) => {
    const reqSeq = ++detailRequestSequence.current;
    let reqErr: AlertRequestError = 'load';
    setSelectedDetail(null);
    setDetailError(null);
    setDetailLoading(true);
    try {
      const resp = await fetch(`/api/alerts/${alertId}`, { headers: authHeaders() });
      if (!resp.ok) {
        if (resp.status === 401 || resp.status === 403) reqErr = 'permission';
        throw new Error('Failed to load alert detail');
      }
      const data: AlertDetailResponse = await resp.json();
      if (reqSeq !== detailRequestSequence.current) return;
      setSelectedDetail(data);
      setDetailNote(data.item.note || '');
      setAssignValue(data.item.assignee || currentUsername || '');
    } catch (error) {
      if (reqSeq !== detailRequestSequence.current) return;
      console.error(error);
      setDetailError(reqErr);
      showToast(L('加载告警详情失败', 'Failed to load alert detail'), 'error');
    } finally {
      if (reqSeq === detailRequestSequence.current) setDetailLoading(false);
    }
  };
  useEffect(() => { void loadAlerts(); }, [page, pageSize, appliedSearch, severityFilter, statusFilter, siteIdFilter]);
  useEffect(() => {
    if (!selectedAlertId) return;
    void loadDetail(selectedAlertId);
    const controller = new AbortController();
    setActivity([]);
    setActivityError(false);
    setActivityLoading(true);
    fetch(`/api/alerts/${encodeURIComponent(selectedAlertId)}/activity?limit=100`, { headers: authHeaders(), signal: controller.signal })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((p: { items?: AlertActivityItem[] }) => { if (!controller.signal.aborted) setActivity(Array.isArray(p.items) ? p.items : []); })
      .catch(() => { if (!controller.signal.aborted) setActivityError(true); })
      .finally(() => { if (!controller.signal.aborted) setActivityLoading(false); });
    return () => { controller.abort(); detailRequestSequence.current += 1; };
  }, [selectedAlertId]);
  // Visibility-aware auto-refresh polling (pauses when document.hidden === true)
  useEffect(() => {
    if (!autoRefresh) return;
    const timer = window.setInterval(() => { if (typeof document !== 'undefined' && document.hidden) return; void loadAlerts(true); }, 30000);
    return () => window.clearInterval(timer);
  }, [autoRefresh, page, pageSize, appliedSearch, severityFilter, statusFilter, siteIdFilter]);
  const closeDetail = () => {
    detailRequestSequence.current += 1;
    setDetailLoading(false); setDetailError(null); setSelectedAlertId(null); setSelectedDetail(null); setActivity([]);
  };
  useAlertOverlayDismiss(Boolean(selectedAlertId), closeDetail);
  useFocusTrap(detailDialogRef, Boolean(selectedAlertId), '[data-alert-detail-close]');
  const postAction = async (
    url: string,
    body: Record<string, unknown>,
    opts: {loadingKey?: 'ack' | 'assign' | 'note' | 'resolve'; onSuccessMsg: (data: any) => string; errMsg: string; after?: () => Promise<void> | void;},
  ) => {
    if (!canManage || actionLoading) return;
    if (opts.loadingKey) setActionLoading(opts.loadingKey);
    try {
      const resp = await fetch(url, { method: 'POST', headers: authHeaders(true), body: JSON.stringify(body) });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || opts.errMsg);
      showToast(opts.onSuccessMsg(data), 'success');
      await opts.after?.();
    } catch (error: any) {
      showToast(error?.message || opts.errMsg, 'error');
    } finally {
      if (opts.loadingKey) setActionLoading(null);
    }
  };
  const refreshAll = async () => { await loadAlerts(); if (selectedAlertId && selectedAlertRef.current === selectedAlertId) await loadDetail(selectedAlertId); };
  const selectedItem = selectedDetail?.item || null;
  const sevStyle = SEVERITY_STYLES[selectedItem?.severity || 'default'] || SEVERITY_STYLES.default;
  const toggleSelect = (id: string) => setSelectedIds((prev) => { const next = new Set(prev); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  const renderCell = (row: AlertRecord, key: string) => {
    const sev = SEVERITY_STYLES[row.severity] || SEVERITY_STYLES.default;
    switch (key) {
      case 'title':
        return (
          <button onClick={() => setSelectedAlertId(row.id)} className="text-left" title={L(`查看告警 ${row.title}`, `View alert ${row.title}`)}>
            <p data-export-primary title={row.title || '--'} className="max-w-[260px] truncate text-sm font-semibold text-[#164e63]">{row.title || '--'}</p>
          </button>
        );
      case 'message': return <div title={row.message || '--'} className="max-w-[360px] truncate">{row.message || '--'}</div>;
      case 'metricType': return row.metric_type && row.metric_type !== 'unknown' ? metricTypeLabel(row.metric_type, language) : '--';
      case 'occurrences': return row.occurrence_count ?? 1;
      case 'hostname':
        return (
          <div className="flex items-center gap-1.5 whitespace-nowrap">
            <span>{row.hostname || '--'}</span>
            {row.device_id && (
              <div className="flex items-center gap-1">
                <button onClick={() => onNavigateToDevice?.(row.device_id!)} className="text-cyan-500 hover:text-cyan-700 transition-colors p-0.5" title={L('跳转设备详情', 'Jump to device details')}><ExternalLink size={12} /></button>
                <button onClick={() => onNavigateToTopology?.(row.device_id!)} className="text-indigo-500 hover:text-indigo-700 transition-colors p-0.5" title={L('在拓扑图上定位', 'Locate on topology')}><Network size={12} /></button>
              </div>
            )}
          </div>
        );
      case 'ipAddress': return row.ip_address || '--';
      case 'interface': return row.interface_name || '--';
      case 'site': return alertSiteLabel(row, siteLabels, L('未分配站点', 'Unassigned site'));
      case 'severity':
        return (
          <span className={`inline-flex whitespace-nowrap items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-extrabold uppercase shadow-sm ${sev.pill}`}>
            <span className={`w-1.5 h-1.5 rounded-full animate-pulse ${sev.dot}`} />
            {severityLabel(row.severity, language)}
          </span>
        );
      case 'workflow':
        return <span data-export-primary className={`inline-flex whitespace-nowrap rounded-full px-2.5 py-0.5 text-[11px] font-bold uppercase ${alertWorkflowBadgeClass(row.workflow_status)}`}>{workflowLabel(row.workflow_status, language)}</span>;
      case 'assignee': return row.assignee || L('未分派', 'Unassigned');
      case 'createdAt': return formatTs(row.created_at);
      case 'duration': {
        const dur = row.duration_seconds ?? 0;
        const cls = !row.resolved_at && dur > 86400 ? 'font-semibold text-red-600' : !row.resolved_at && dur > 14400 ? 'font-medium text-amber-600' : !row.resolved_at && dur > 3600 ? 'text-amber-500' : 'text-black/40';
        return <span className={`inline-flex items-center gap-1 whitespace-nowrap ${cls}`}>{canManage && !row.resolved_at && dur > 3600 && <Clock size={11} />}{formatDuration(row.duration_seconds, language)}</span>;
      }
      default: return '--';
    }
  };
  return (
    <>
      <div className="flex-1 flex flex-col overflow-hidden min-h-0">
        <PageHero
          icon={Bell}
          eyebrow={L('告警中心', 'Alerts')}
          title={L('当前告警', 'Current Alerts')}
          actions={
            <button
              type="button"
              onClick={() => setAutoRefresh((v) => !v)}
              aria-pressed={autoRefresh}
              className={`${alertSecondaryButtonClass} min-h-9 rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] ${autoRefresh ? '!border-green-400 !bg-green-50 !text-green-700' : ''}`}
              title={autoRefresh ? L('关闭自动刷新', 'Disable auto-refresh') : L('开启自动刷新(30秒)', 'Enable auto-refresh (30s)')}
            >
              <RefreshCw size={14} className={autoRefresh ? 'animate-spin' : ''} style={autoRefresh ? { animationDuration: '3s' } : undefined} />
              {autoRefresh ? L('自动刷新中', 'Auto On') : L('自动刷新', 'Auto')}
            </button>
          }
        />
        <div className="flex-1 flex flex-col overflow-hidden px-3 py-3 sm:px-6 sm:py-5 min-h-0">
          <div className={`${alertPanelClass} flex-1 min-h-0 flex flex-col overflow-hidden`}>
            <ListToolbar className="min-w-0 flex-col items-stretch gap-3 border-b border-black/5 px-4 py-3 sm:px-5 lg:flex-row lg:items-center">
              <div className="grid min-w-0 flex-1 gap-2 lg:grid-cols-[minmax(220px,1fr)_auto]">
                <AlertSearch language={language} apply={applySearch} />
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <select
                    aria-label={L('按级别筛选告警', 'Filter alerts by severity')}
                    title={L('按级别筛选告警', 'Filter alerts by severity')}
                    value={severityFilter}
                    onChange={(e) => { setPage(1); setSeverityFilter(e.target.value); }}
                    className="min-h-9 min-w-0 flex-1 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 text-sm text-[var(--ui-fg)] outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] sm:flex-none"
                  >
                    <option value="all">{L('全部级别', 'All Severity')}</option>
                    {(['critical', 'major', 'warning'] as const).map((s) => ( <option key={s} value={s}>{severityLabel(s, language)}</option> ))}
                  </select>
                  <div role="group" aria-label={L('按处理状态筛选', 'Filter by workflow status')} className="flex min-w-0 flex-1 max-md:!basis-full flex-wrap items-center gap-1 rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-1 sm:flex-none">
                    {STATUS_TABS.map((tab) => (
                      <button
                        key={tab.value}
                        type="button"
                        aria-pressed={statusFilter === tab.value}
                        onClick={() => { setPage(1); setStatusFilter(tab.value); setSelectedIds(new Set()); }}
                        className={`min-h-9 flex-1 max-md:basis-[30%] max-md:px-1 whitespace-nowrap rounded-lg border px-2.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] sm:flex-none ${
                          statusFilter === tab.value
                            ? 'border-[var(--ui-accent)] bg-[var(--ui-accent)] text-white shadow-sm'
                            : 'border-transparent text-[var(--ui-fg-muted)] hover:border-[var(--ui-border)] hover:bg-[var(--ui-surface)] hover:text-[var(--ui-fg)]'
                        }`}
                      >
                        {L(tab.zh, tab.en)}
                        {statusCounts[tab.value] != null && (
                          <span className={`ml-1 inline-flex min-w-[18px] items-center justify-center rounded-full px-1.5 py-0.5 text-[11px] font-bold ${
                            statusFilter === tab.value ? 'bg-white/25 text-white' : 'bg-black/[0.06] text-[var(--ui-fg-muted)]'
                          }`}>
                            {statusCounts[tab.value]}
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                  {siteIdFilter !== 'all' && (
                    <button
                      type="button"
                      onClick={() => {
                        setSiteIdFilter('all'); setPage(1);
                        const next = new URLSearchParams(searchParams); next.delete('site_id'); setSearchParams(next, { replace: true });
                      }}
                      className="h-9 rounded-lg border border-[var(--ui-border)] px-2.5 text-xs font-semibold text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface-muted)]"
                    >
                      {L('清除站点', 'Clear site')}
                    </button>
                  )}
                </div>
              </div>
              <div className="ml-auto flex shrink-0 items-center gap-1.5">
                <ActionIconButton icon={RefreshCw} label={L('刷新告警列表', 'Refresh alert list')} size="sm" iconClassName={loading ? 'animate-spin' : ''} className="h-9 w-9 shrink-0 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)]" onClick={() => void loadAlerts()} />
                {!isMobile && <AlertDeskColumnToggle columns={alertColumns} onChange={(k, v) => setAlertColumns((cur) => setAlertDeskColumnVisibility(cur, k, v))} language={language} />}
              </div>
            </ListToolbar>
            {canManage && selectedIds.size > 0 && (
              <div className="flex flex-wrap items-center gap-2 border-b border-blue-100 bg-blue-50/60 px-3 py-2.5 sm:gap-3 sm:px-5 sm:py-3">
                <span className="text-sm font-medium text-[#164e63]">{L(`已选 ${selectedIds.size} 条`, `${selectedIds.size} selected`)}</span>
                <button
                  onClick={() => void postAction('/api/alerts/batch-ack', { alert_ids: Array.from(selectedIds), actor_username: currentUsername, status: 'acknowledged' }, {
                    loadingKey: 'ack',
                    onSuccessMsg: (d) => L(`已确认 ${d.updated_count || 0} 条告警`, `Acknowledged ${d.updated_count || 0} alerts`),
                    errMsg: L('批量确认失败', 'Batch acknowledge failed'),
                    after: async () => { setSelectedIds(new Set()); await loadAlerts(); },
                  })}
                  className={`${alertTableActionButtonClass} min-h-10 sm:min-h-0`}
                  disabled={actionLoading != null}
                >
                  <CheckCircle2 size={14} />{L('批量确认', 'Batch Ack')}
                </button>
                <button
                  onClick={() => {
                    if (!window.confirm(L(`确定关闭已选的 ${selectedIds.size} 条告警吗？关闭后将移入历史告警。`, `Close ${selectedIds.size} selected alert(s) and move them to history?`))) return;
                    void postAction('/api/alerts/batch-resolve', { alert_ids: Array.from(selectedIds), actor_username: currentUsername }, {
                      loadingKey: 'resolve',
                      onSuccessMsg: (d) => L(`已关闭 ${d.updated_count || 0} 条告警`, `Closed ${d.updated_count || 0} alerts`),
                      errMsg: L('批量关闭失败', 'Batch close failed'),
                      after: async () => { setSelectedIds(new Set()); await loadAlerts(); },
                    });
                  }}
                  className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-700 transition hover:bg-emerald-100 disabled:opacity-40 sm:min-h-0"
                  disabled={actionLoading != null}
                >
                  <CheckSquare size={14} />{L('批量关闭', 'Batch Close')}
                </button>
                <button
                  onClick={() => void postAction('/api/alerts/batch-assign', { alert_ids: Array.from(selectedIds), actor_username: currentUsername, assignee: currentUsername }, {
                    loadingKey: 'assign',
                    onSuccessMsg: (d) => L(`已分派 ${d.updated_count || 0} 条告警给我`, `Assigned ${d.updated_count || 0} alerts to me`),
                    errMsg: L('批量分派失败', 'Batch assign failed'),
                    after: async () => { setSelectedIds(new Set()); await loadAlerts(); },
                  })}
                  className={`${alertTableActionButtonClass} min-h-10 sm:min-h-0`}
                  disabled={actionLoading != null}
                >
                  <UserCheck size={14} />{L('分派给我', 'Assign to Me')}
                </button>
                <button onClick={() => setSelectedIds(new Set())} className="ml-auto min-h-10 px-1 text-sm text-black/40 hover:text-black/60 sm:min-h-0">{L('取消选择', 'Clear')}</button>
              </div>
            )}
            {listError && rows.length > 0 && (
              <div role="alert" className="flex flex-wrap items-center gap-2 border-b border-rose-200 bg-rose-50/80 px-3 py-2.5 text-sm text-rose-800 sm:gap-3 sm:px-5 sm:py-3">
                <span className="min-w-0 flex-1">
                  {listError === 'permission'
                    ? L('无权查看告警，或登录状态已失效。', 'You are not authorized to view alerts, or your session has expired.')
                    : L('告警列表加载失败，当前显示的内容可能已过期。', 'Could not refresh alerts. The displayed results may be stale.')}
                </span>
                <button type="button" onClick={() => void loadAlerts()} className="shrink-0 rounded-lg border border-rose-300 px-3 py-1.5 text-xs font-semibold hover:bg-rose-100">{L('重试', 'Retry')}</button>
              </div>
            )}
            {isMobile ? (
              <div className="flex-1 min-h-0 overflow-y-auto border-b border-black/5 divide-y divide-black/6 pb-safe">
                {loading && rows.length === 0 ? (
                  <div className="px-4 py-12 text-center text-sm text-black/40">{L('正在加载告警...', 'Loading alerts...')}</div>
                ) : listError && rows.length === 0 ? (
                  <div role="alert" className="flex flex-col items-center gap-2 px-4 py-10 text-center text-sm text-rose-700">
                    <span className="font-semibold">
                      {listError === 'permission'
                        ? L('无权查看告警，或登录状态已失效。', 'You are not authorized to view alerts, or your session has expired.')
                        : L('告警列表加载失败。', 'Could not load alerts.')}
                    </span>
                    <button type="button" onClick={() => void loadAlerts()} className="min-h-10 rounded-lg border border-rose-300 px-3 py-1.5 text-xs font-semibold hover:bg-rose-50">{L('重试', 'Retry')}</button>
                  </div>
                ) : rows.length > 0 ? (
                  rows.map((row) => (
                    <div
                      key={row.id}
                      className={`space-y-2.5 p-3.5 ${selectedIds.has(row.id) ? 'bg-blue-50/40' : ''} ${(row.duration_seconds ?? 0) > 86400 && !row.resolved_at ? 'border-l-2 border-l-amber-400' : ''}`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                          {renderCell(row, 'severity')}
                          {renderCell(row, 'workflow')}
                        </div>
                        <div className="shrink-0 text-xs">{renderCell(row, 'duration')}</div>
                      </div>
                      <div className="space-y-1">
                        <button
                          type="button"
                          onClick={() => setSelectedAlertId(row.id)}
                          className="block w-full min-w-0 text-left"
                        >
                          <div className="break-words text-sm font-semibold text-black/85">{row.title}</div>
                        </button>
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-[#164e63]">
                          {renderCell(row, 'hostname')}
                        </div>
                        {row.message && (
                          <button type="button" onClick={() => setSelectedAlertId(row.id)} className="block w-full min-w-0 text-left">
                            <p className="line-clamp-2 break-words text-xs leading-4 text-black/55">{row.message}</p>
                          </button>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        <button
                          type="button"
                          onClick={() => setSelectedAlertId(row.id)}
                          className="inline-flex min-h-10 flex-1 items-center justify-center gap-1.5 rounded-lg border border-black/10 bg-white px-3 text-xs font-semibold text-black/75 active:bg-black/5"
                        >
                          <Eye size={14} />{L('查看详情', 'Details')}
                        </button>
                        {canManage && !row.resolved_at && !['acknowledged', 'investigating', 'suppressed'].includes(row.workflow_status) && (
                          <button
                            type="button"
                            onClick={() => void postAction(`/api/alerts/${row.id}/ack`, { actor_username: currentUsername, status: 'acknowledged' }, {
                              onSuccessMsg: () => L('告警已确认', 'Alert acknowledged'),
                              errMsg: L('确认失败', 'Acknowledge failed'),
                              after: loadAlerts,
                            })}
                            className="inline-flex min-h-10 flex-1 items-center justify-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 text-xs font-semibold text-emerald-700 active:bg-emerald-100"
                          >
                            <CheckCircle2 size={14} />{L('确认', 'Ack')}
                          </button>
                        )}
                        {canManage && !row.resolved_at && (
                          <button
                            type="button"
                            onClick={() => {
                              if (!window.confirm(L(`确定关闭告警“${row.title}”吗？`, `Close alert "${row.title}"?`))) return;
                              void postAction(`/api/alerts/${row.id}/resolve`, { actor_username: currentUsername }, {
                                onSuccessMsg: () => L('告警已关闭', 'Alert closed'),
                                errMsg: L('关闭失败', 'Close failed'),
                                after: loadAlerts,
                              });
                            }}
                            className="inline-flex min-h-10 flex-1 items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 text-xs font-semibold text-slate-700 active:bg-slate-100"
                          >
                            <CheckSquare size={14} />{L('关闭', 'Close')}
                          </button>
                        )}
                        {canManage && !row.resolved_at && row.assignee !== currentUsername && (
                          <button
                            type="button"
                            onClick={() => void postAction(`/api/alerts/${row.id}/assign`, { actor_username: currentUsername, assignee: currentUsername }, {
                              onSuccessMsg: () => L('已分派给我', 'Assigned to me'),
                              errMsg: L('分派失败', 'Assign failed'),
                              after: loadAlerts,
                            })}
                            className="inline-flex min-h-10 flex-1 items-center justify-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3 text-xs font-semibold text-sky-700 active:bg-sky-100"
                          >
                            <UserCheck size={14} />{L('认领', 'Claim')}
                          </button>
                        )}
                      </div>
                    </div>
                  ))
                ) : (
                  <div className="px-4 py-12 text-center text-sm text-black/40">{L('当前筛选条件下没有告警。', 'No alerts found for the current filter.')}</div>
                )}
              </div>
            ) : (
            <div className="alert-management-table-scroll flex-1 min-h-0 overflow-auto custom-scrollbar border-b border-black/5">
              <DataTable className="alert-management-table text-left" exportConfig={{ filename: 'alert-desk', language: language === 'zh' ? 'zh' : 'en', disabled: loading || rows.length === 0, exportData: exportAllAlerts }}>
                <thead className="sticky top-0 z-10">
                  <tr className="border-y border-black/5 bg-[#f8fafc] text-[11px] font-bold uppercase tracking-[0.16em] text-black/40">
                    <th className="w-10 px-3 py-3">
                      <button
                        type="button"
                        disabled={!canManage} onClick={() => setSelectedIds(allSelected ? new Set() : new Set(rows.map((r) => r.id)))}
                        aria-label={L('全选当前页告警', 'Select all alerts on this page')}
                        aria-pressed={allSelected}
                        className="text-black/40 hover:text-black/70"
                        title={L('全选当前页告警', 'Select all alerts on this page')}
                      >
                        {allSelected ? <CheckSquare size={16} /> : <Square size={16} />}
                      </button>
                    </th>
                    {visibleAlertColumns.map(({ key, index }) => (
                      <th key={key} className={`px-5 py-3 ${COL_MIN_WIDTHS[index] || ''}`}>{exportHeaders[index]}</th>
                    ))}
                    <TableActionHeader className="sticky right-0 z-[2] min-w-[96px] whitespace-nowrap bg-[#f8fafc] px-4 py-3 shadow-[-1px_0_0_rgba(148,163,184,0.2)]">{L('操作', 'Action')}</TableActionHeader>
                  </tr>
                </thead>
                <tbody>
                  {loading && rows.length === 0 ? (
                    <tr><td colSpan={visibleAlertColumns.length + 2} className="px-5 py-12 text-center text-sm text-black/40">{L('正在加载告警...', 'Loading alerts...')}</td></tr>
                  ) : listError && rows.length === 0 ? (
                    <tr>
                      <td colSpan={visibleAlertColumns.length + 2} className="px-5 py-12 text-center">
                        <div role="alert" className="mx-auto flex max-w-lg flex-col items-center gap-2 text-sm text-rose-700">
                          <span className="font-semibold">
                            {listError === 'permission'
                              ? L('无权查看告警，或登录状态已失效。', 'You are not authorized to view alerts, or your session has expired.')
                              : L('告警列表加载失败。', 'Could not load alerts.')}
                          </span>
                          <button type="button" onClick={() => void loadAlerts()} className="rounded-lg border border-rose-300 px-3 py-1.5 text-xs font-semibold hover:bg-rose-50">{L('重试', 'Retry')}</button>
                        </div>
                      </td>
                    </tr>
                  ) : rows.length > 0 ? (
                    rows.map((row) => (
                      <tr
                        key={row.id}
                        data-selected={selectedIds.has(row.id) || selectedAlertId === row.id || undefined}
                        aria-selected={selectedIds.has(row.id) || selectedAlertId === row.id}
                        className={`border-b border-black/5 hover:bg-black/[0.02] ${selectedIds.has(row.id) ? 'bg-blue-50/40' : ''} ${(row.duration_seconds ?? 0) > 86400 && !row.resolved_at ? 'border-l-2 border-l-amber-400' : ''}`}
                      >
                        <td className="w-10 px-3 py-4 align-top">
                          <button
                            type="button"
                            disabled={!canManage} onClick={() => toggleSelect(row.id)}
                            aria-label={L(`选择告警 ${row.title}`, `Select alert ${row.title}`)}
                            aria-pressed={selectedIds.has(row.id)}
                            className="text-black/40 hover:text-black/70"
                          >
                            {selectedIds.has(row.id) ? <CheckSquare size={16} /> : <Square size={16} />}
                          </button>
                        </td>
                        {ALERT_DESK_COLUMN_DEFS.map((col, idx) => (
                          <td
                            key={col.key}
                            className={`${alertColumns[col.key] ? '' : 'hidden'} ${COL_MIN_WIDTHS[idx]} ${col.key !== 'title' && col.key !== 'message' ? 'whitespace-nowrap' : ''} px-5 py-4 align-top text-sm ${col.key === 'hostname' ? 'font-semibold text-[#164e63]' : 'text-black/60'}`}
                          >
                            {renderCell(row, col.key)}
                          </td>
                        ))}
                        <TableActionCell className="px-5 py-4 align-top">
                          <ActionIconGroup label={L('告警操作', 'Alert actions')}>
                            <ActionIconButton icon={Eye} label={L(`查看告警 ${row.title}`, `View alert ${row.title}`)} onClick={() => setSelectedAlertId(row.id)} />
                            {canManage && !row.resolved_at && !['acknowledged', 'investigating', 'suppressed'].includes(row.workflow_status) && (
                              <ActionIconButton
                                icon={CheckCircle2}
                                label={L('快速确认', 'Quick Ack')}
                                variant="success"
                                onClick={() => void postAction(`/api/alerts/${row.id}/ack`, { actor_username: currentUsername, status: 'acknowledged' }, {
                                  onSuccessMsg: () => L('告警已确认', 'Alert acknowledged'),
                                  errMsg: L('确认失败', 'Acknowledge failed'),
                                  after: loadAlerts,
                                })}
                              />
                            )}
                            {canManage && !row.resolved_at && (
                              <ActionIconButton
                                icon={CheckSquare}
                                label={L('关闭告警', 'Close alert')}
                                variant="default"
                                onClick={() => {
                                  if (!window.confirm(L(`确定关闭告警“${row.title}”吗？`, `Close alert "${row.title}"?`))) return;
                                  void postAction(`/api/alerts/${row.id}/resolve`, { actor_username: currentUsername }, {
                                    onSuccessMsg: () => L('告警已关闭', 'Alert closed'),
                                    errMsg: L('关闭失败', 'Close failed'),
                                    after: loadAlerts,
                                  });
                                }}
                              />
                            )}
                            {!row.resolved_at && row.assignee !== currentUsername && (
                              <ActionIconButton
                                icon={UserCheck}
                                label={L('分派给我', 'Assign to me')}
                                variant="accent"
                                onClick={() => void postAction(`/api/alerts/${row.id}/assign`, { actor_username: currentUsername, assignee: currentUsername }, {
                                  onSuccessMsg: () => L('已分派给我', 'Assigned to me'),
                                  errMsg: L('分派失败', 'Assign failed'),
                                  after: loadAlerts,
                                })}
                              />
                            )}
                          </ActionIconGroup>
                        </TableActionCell>
                      </tr>
                    ))
                  ) : (
                    <tr><td colSpan={visibleAlertColumns.length + 2} className="px-5 py-12 text-center text-sm text-black/40">{L('当前筛选条件下没有告警。', 'No alerts found for the current filter.')}</td></tr>
                  )}
                </tbody>
              </DataTable>
            </div>
            )}
            <div className="mt-2 px-3 pb-[calc(0.5rem+var(--safe-bottom))] sm:mt-4 sm:px-0 sm:pb-0">
              <Pagination
                currentPage={page}
                totalItems={total}
                itemsPerPage={pageSize}
                onItemsPerPageChange={(v) => { setPage(1); setPageSize(v); }}
                onPageChange={setPage}
                language={language}
              />
            </div>
          </div>
        </div>
      </div>
      <AnimatePresence>
        {selectedAlertId ? (
          <motion.div
            className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 backdrop-blur-[2px] p-0 sm:items-center sm:p-4"
            initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.2, ease: 'easeOut' }}
            onMouseDown={(e) => { if (e.target === e.currentTarget) closeDetail(); }}
          >
            <motion.div
              ref={detailDialogRef}
              role="dialog"
              aria-modal="true"
              aria-label={L('告警详情', 'Alert details')}
              tabIndex={-1}
              className="relative flex max-h-[92dvh] w-full max-w-full flex-col overflow-hidden rounded-t-2xl bg-white/94 dark:bg-[#1e293b]/94 backdrop-blur-xl border border-white/20 dark:border-white/5 shadow-[0_32px_80px_rgba(11,35,64,0.22)] sm:max-h-[92vh] sm:max-w-2xl sm:rounded-[24px]"
              initial={{ y: 24, opacity: 0, scale: 0.97 }} animate={{ y: 0, opacity: 1, scale: 1 }} exit={{ y: 24, opacity: 0, scale: 0.97 }}
              transition={{ duration: 0.25, ease: [0.16, 1, 0.3, 1] }}
            >
              <div className={`h-1.5 w-full shrink-0 ${sevStyle.bar}`} />
              <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
                {detailError ? (
                  <div role="alert" className="flex flex-col items-center gap-3 px-6 py-16 text-center">
                    <span className="text-sm font-semibold text-rose-700">
                      {detailError === 'permission'
                        ? L('无权查看此告警，或登录状态已失效。', 'You are not authorized to view this alert, or your session has expired.')
                        : L('告警详情加载失败。', 'Could not load alert details.')}
                    </span>
                    <div className="flex items-center gap-2">
                      <button type="button" onClick={() => selectedAlertId && void loadDetail(selectedAlertId)} className="rounded-lg border border-rose-300 px-3 py-1.5 text-xs font-semibold text-rose-800 hover:bg-rose-50">{L('重试', 'Retry')}</button>
                      <button type="button" onClick={closeDetail} className="rounded-lg border border-black/10 px-3 py-1.5 text-xs font-semibold text-black/60 hover:bg-black/[0.03]">{L('关闭', 'Close')}</button>
                    </div>
                  </div>
                ) : detailLoading || !selectedItem ? (
                  <div className="flex items-center justify-center py-24">
                    <div className="flex flex-col items-center gap-3">
                      <div className="h-8 w-8 animate-spin rounded-full border-2 border-cyan-200 border-t-cyan-500" />
                      <span role="status" className="text-sm text-black/40">{L('正在加载告警详情...', 'Loading alert details...')}</span>
                    </div>
                  </div>
                ) : (
                  <>
                    <div className={`relative px-4 pt-4 pb-3 sm:px-6 sm:pt-6 sm:pb-4 ${sevStyle.header}`}>
                      <button
                        type="button" data-alert-detail-close
                        title={L('关闭详情', 'Close detail')} aria-label={L('关闭告警详情', 'Close alert details')}
                        onClick={closeDetail}
                        className="absolute right-4 top-4 rounded-lg p-1.5 text-black/30 transition-colors hover:bg-black/5 hover:text-black/60"
                      >
                        <X size={18} />
                      </button>
                      <div className="flex items-start gap-3.5 pr-10">
                        <div className={`mt-1 flex-shrink-0 rounded-xl p-2 ${sevStyle.iconBg}`}>
                          <AlertTriangle size={18} className={sevStyle.icon} />
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className={`inline-flex rounded-md px-2 py-0.5 text-[11px] font-bold uppercase tracking-wider ${severityBadgeClass(selectedItem.severity)}`}>{severityLabel(selectedItem.severity, language)}</span>
                            <span className={`inline-flex rounded-md px-2 py-0.5 text-[11px] font-bold ${alertWorkflowBadgeClass(selectedItem.workflow_status)}`}>{workflowLabel(selectedItem.workflow_status, language)}</span>
                            {selectedItem.metric_type && selectedItem.metric_type !== 'unknown' && (
                              <span className="inline-flex rounded-md bg-cyan-50 px-2 py-0.5 text-[10px] font-semibold text-cyan-700">{metricTypeLabel(selectedItem.metric_type, language)}</span>
                            )}
                            {(selectedItem.occurrence_count ?? 1) > 1 && (
                              <span className="inline-flex items-center gap-1 rounded-md bg-violet-50 px-2 py-0.5 text-[10px] font-bold text-violet-600 ring-1 ring-violet-200/80"><Repeat size={10} />×{selectedItem.occurrence_count}</span>
                            )}
                          </div>
                          <h3 className="mt-2 text-[17px] font-semibold leading-snug text-[#0f2b35]">{selectedItem.title}</h3>
                          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-black/38">
                            {selectedItem.collector_source && selectedItem.collector_source !== 'unknown' && (
                              <span className="inline-flex items-center gap-1"><Activity size={11} />{L(`采集：${collectorSourceLabel(selectedItem.collector_source, language)}`, `Collector: ${collectorSourceLabel(selectedItem.collector_source, language)}`)}</span>
                            )}
                            <span className="inline-flex items-center gap-1"><Clock size={11} />{formatTs(selectedItem.created_at)}</span>
                            {selectedItem.duration_seconds != null && <span className="inline-flex items-center gap-1"><Activity size={11} />{formatDuration(selectedItem.duration_seconds, language)}</span>}
                            {selectedItem.assignee && <span className="inline-flex items-center gap-1"><UserCheck size={11} />{selectedItem.assignee}</span>}
                          </div>
                        </div>
                      </div>
                    </div>
                    <div className="mx-4 border-t border-black/[0.06] sm:mx-6" />
                    <div className="space-y-4 px-4 py-4 sm:px-6 sm:py-5">
                      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                        {[
                          { label: L('IP 地址', 'IP Address'), value: selectedItem.ip_address || '--', tabular: true },
                          {
                            label: L('主机名', 'Hostname'),
                            value: selectedItem.device_id
                              ? <button onClick={() => { closeDetail(); onNavigateToDevice?.(selectedItem.device_id!); }} className="text-[#0e7490] hover:underline">{selectedItem.hostname || '--'}</button>
                              : (selectedItem.hostname || '--'),
                          },
                          { label: L('站点', 'Site'), value: alertSiteLabel(selectedItem, siteLabels, L('未分配站点', 'Unassigned site')) },
                          { label: L('接口', 'Interface'), value: selectedItem.interface_name || '--' },
                        ].map((m) => (
                          <div key={m.label} className="min-w-0 rounded-xl bg-gradient-to-b from-[#f8f9fb] to-[#f4f5f8] px-3 py-2.5 ring-1 ring-black/[0.04]">
                            <p className="text-[10px] font-semibold uppercase tracking-wider text-black/30">{m.label}</p>
                            <p className={`mt-0.5 truncate text-sm font-semibold text-[#164e63] ${m.tabular ? 'tabular-nums' : ''}`}>{m.value}</p>
                          </div>
                        ))}
                      </div>
                      {selectedItem.device_id && (
                        <button onClick={() => { closeDetail(); onNavigateToTopology?.(selectedItem.device_id!); }} className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-50 px-3 py-1.5 text-xs font-semibold text-[#0e7490] ring-1 ring-cyan-200/60 transition-all hover:bg-cyan-100">
                          <MapPin size={12} />{L('在拓扑中定位', 'Locate in Topology')}
                        </button>
                      )}
                      <div>
                        <p className="text-[10px] font-semibold uppercase tracking-wider text-black/30">{L('告警内容', 'Alert Message')}</p>
                        <div className="mt-1.5 rounded-xl border border-black/[0.06] bg-[#fafbfc] p-3.5 text-[13px] leading-relaxed text-black/65">{selectedItem.message}</div>
                      </div>
                      {selectedDetail?.deliveries?.items?.length ? (
                        <div>
                          <p className="text-xs font-semibold text-black/45">{L('通知记录', 'Notifications')}</p>
                          <div className="mt-1.5 grid gap-2 sm:grid-cols-2">
                            {Object.entries(selectedDetail.deliveries.summary || {}).map(([channel, summary]) => {
                              const chLbl = deliveryChannelLabel(channel, language);
                              const stKey = String(summary.status || '').toLowerCase();
                              const stLbl = deliveryStatusLabel(summary.status, language);
                              const errLbl = deliveryErrorLabel(summary.error_code, language);
                              return (
                                <div key={channel} className="rounded-xl border border-black/[0.06] bg-[#fafbfc] px-3 py-2.5">
                                  <div className="flex items-center gap-2">
                                    <span className="text-xs font-semibold text-[#164e63]">{chLbl}</span>
                                    <span className={`rounded-full px-1.5 py-0.5 text-[11px] font-bold ${stKey === 'succeeded' || stKey === 'sent' ? 'bg-emerald-50 text-emerald-700' : stKey === 'failed' ? 'bg-rose-50 text-rose-700' : 'bg-amber-50 text-amber-700'}`}>{stLbl}</span>
                                  </div>
                                  <p className="mt-1 text-[11px] text-black/45">
                                    {L(`已尝试 ${summary.attempt_no || 0} 次`, `${summary.attempt_no || 0} attempt(s)`)}{errLbl ? ` · ${errLbl}` : ''}
                                  </p>
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      ) : null}
                      {!isMobile && canManage && !selectedItem.resolved_at && (
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                          <button
                            disabled={actionLoading != null || ['acknowledged', 'investigating', 'suppressed'].includes(selectedItem.workflow_status)}
                            onClick={() => void postAction(`/api/alerts/${selectedItem.id}/ack`, { actor_username: currentUsername, status: 'acknowledged' }, {
                              loadingKey: 'ack', onSuccessMsg: () => L('已确认知悉', 'Alert acknowledged'), errMsg: L('确认失败', 'Failed to acknowledge'),
                              after: async () => { closeDetail(); await loadAlerts(); },
                            })}
                            className="inline-flex min-h-10 items-center justify-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm font-semibold text-emerald-700 transition-all hover:bg-emerald-100 disabled:opacity-45"
                          >
                            <CheckCircle2 size={15} />{selectedItem.workflow_status === 'acknowledged' ? L('已确认', 'Acknowledged') : L('已知悉', 'Acknowledge')}
                          </button>
                          <button
                            disabled={actionLoading != null}
                            onClick={() => void postAction(`/api/alerts/${selectedItem.id}/resolve`, { actor_username: currentUsername, note: detailNote.trim() }, {
                              loadingKey: 'resolve', onSuccessMsg: () => L('告警已手动关闭', 'Alert closed'), errMsg: L('关闭告警失败', 'Failed to close alert'),
                              after: async () => { closeDetail(); await loadAlerts(); },
                            })}
                            className="inline-flex min-h-10 items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-bold text-white shadow-sm transition-all hover:bg-emerald-700 disabled:opacity-45"
                          >
                            <CheckSquare size={15} />{L('关闭告警', 'Close Alert')}
                          </button>
                          <button
                            disabled={actionLoading != null}
                            onClick={() => onOpenMaintenanceForAlert?.(selectedItem)}
                            className="inline-flex min-h-10 items-center justify-center gap-2 rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] px-4 py-2.5 text-sm font-semibold text-[var(--ui-fg)] transition-all hover:bg-[var(--ui-surface-muted)] disabled:opacity-45"
                          >
                            <Wrench size={15} />{L('临时屏蔽', 'Mute / Suppress')}
                          </button>
                        </div>
                      )}
                      <fieldset disabled={!canManage} className="space-y-3 rounded-xl border border-black/[0.06] bg-[#fafbfc] p-4">
                        <div>
                          <label htmlFor="alert-response-note" className="block text-xs font-semibold text-[var(--ui-fg-muted)]">{L('处理备注', 'Notes')}</label>
                          <textarea
                            id="alert-response-note" value={detailNote} onChange={(e) => setDetailNote(e.target.value)} rows={2}
                            className="mt-1.5 w-full resize-y rounded-lg border border-black/[0.08] bg-white px-3 py-2 text-sm text-[#164e63] outline-none focus:border-cyan-300"
                            placeholder={L('简单记录处理情况或关闭原因（关闭告警时会自动保存）', 'Optional note or reason (saved automatically when closing)')}
                          />
                        </div>
                        <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                          <label htmlFor="alert-assignee" className="shrink-0 text-xs font-semibold text-[var(--ui-fg-muted)]">{L('跟进人', 'Owner')}</label>
                          <input
                            id="alert-assignee" type="text" value={assignValue} onChange={(e) => setAssignValue(e.target.value)}
                            placeholder={L('输入用户名', 'Enter username')}
                            className="min-h-9 min-w-0 flex-1 rounded-lg border border-[var(--ui-border)] bg-white px-3 py-1.5 text-sm text-[var(--ui-fg)] outline-none focus:border-[var(--ui-accent)]"
                          />
                          <div className="flex shrink-0 flex-wrap items-center gap-2">
                            <button
                              disabled={actionLoading === 'assign' || !assignValue.trim()}
                              onClick={() => void postAction(`/api/alerts/${selectedItem.id}/assign`, { actor_username: currentUsername, assignee: assignValue.trim() }, {
                                loadingKey: 'assign', onSuccessMsg: () => L('已更新跟进人', 'Owner updated'), errMsg: L('分派失败', 'Failed to assign'), after: refreshAll,
                              })}
                              className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-cyan-200 bg-white px-3 text-xs font-semibold text-[#0e7490] hover:bg-cyan-50 disabled:opacity-40"
                            >
                              <UserCheck size={13} />{L('分派', 'Assign')}
                            </button>
                            <button
                              disabled={actionLoading === 'note'}
                              onClick={() => void postAction(`/api/alerts/${selectedItem.id}/note`, { actor_username: currentUsername, note: detailNote }, {
                                loadingKey: 'note', onSuccessMsg: () => L('备注已保存', 'Note saved'), errMsg: L('保存备注失败', 'Failed to save note'), after: refreshAll,
                              })}
                              className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#06b6d4] px-3.5 text-xs font-semibold text-white shadow-sm hover:bg-[#0891b2] disabled:opacity-40"
                            >
                              {L('保存备注', 'Save Note')}
                            </button>
                          </div>
                        </div>
                      </fieldset>
                      {selectedDetail?.timeline && selectedDetail.timeline.length > 1 && (
                        <div>
                          <p className="text-[10px] font-semibold uppercase tracking-wider text-black/30">
                            {L('关联告警时间轴', 'Related Alert Timeline')} <span className="ml-1 text-black/20">({selectedDetail.timeline.length})</span>
                          </p>
                          <div className="relative mt-2 max-h-[200px] overflow-y-auto rounded-xl border border-black/[0.06] bg-[#fafbfc]">
                            {selectedDetail.timeline.map((tl, idx) => {
                              const isCurrent = tl.id === selectedItem.id;
                              return (
                                <div key={tl.id} className={`relative flex items-start gap-3 px-4 py-3 ${idx !== selectedDetail.timeline.length - 1 ? 'border-b border-black/[0.04]' : ''} ${isCurrent ? 'bg-cyan-50/40' : ''}`}>
                                  {idx !== selectedDetail.timeline.length - 1 && <div className="absolute left-[22px] top-[26px] bottom-0 w-px bg-black/[0.06]" />}
                                  <div className="relative z-10 mt-1 flex-shrink-0">
                                    <div className={`h-3 w-3 rounded-full ring-2 ring-white ${isCurrent ? 'bg-cyan-500 shadow-[0_0_0_3px_rgba(6,182,212,0.15)]' : tl.resolved_at ? 'bg-emerald-400' : 'bg-black/15'}`} />
                                  </div>
                                  <div className="min-w-0 flex-1">
                                    <div className="flex items-center gap-1.5">
                                      <span className="truncate text-[13px] font-medium text-[#164e63]">{tl.title}</span>
                                      <span className={`inline-flex flex-shrink-0 rounded-md px-1.5 py-0.5 text-[11px] font-bold uppercase ${severityBadgeClass(tl.severity)}`}>{severityLabel(tl.severity, language)}</span>
                                      {isCurrent && <span className="flex-shrink-0 rounded bg-cyan-100 px-1.5 py-0.5 text-[11px] font-bold text-cyan-700">{L('当前', 'Current')}</span>}
                                    </div>
                                    <div className="mt-0.5 flex items-center gap-3 text-[11px] text-black/35">
                                      <span>{formatTs(tl.created_at)}</span>
                                      {tl.resolved_at && <span className="text-emerald-600">{L('已恢复', 'Resolved')}</span>}
                                      {tl.ack_by && <span>{L(`确认: ${tl.ack_by}`, `Ack: ${tl.ack_by}`)}</span>}
                                    </div>
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      )}
                      <div>
                        <p className="text-xs font-semibold text-black/45">{L('处理记录', 'Activity Log')}</p>
                        {activityLoading ? (
                          <p className="mt-2 text-xs text-black/35">{L('加载中...', 'Loading...')}</p>
                        ) : activityError ? (
                          <p role="alert">{L('处理记录加载失败', 'Could not load activity')}</p>
                        ) : activity.length === 0 ? (
                          <p className="mt-2 text-xs text-black/35">{L('暂无处理记录', 'No activity records yet.')}</p>
                        ) : (
                          <div className="mt-2 max-h-40 overflow-y-auto rounded-xl border border-black/[0.06] bg-[#fafbfc]">
                            {activity.map((event) => {
                              const evLbl = ACTIVITY_EVENT_LABELS[String(event.event_type || '').toUpperCase()]?.[language === 'zh' ? 0 : 1] || event.event_type;
                              const fromLbl = event.from_state ? (ACTIVITY_STATE_LABELS[event.from_state.toLowerCase()]?.[language === 'zh' ? 0 : 1] || event.from_state) : '';
                              const toLbl = event.to_state ? (ACTIVITY_STATE_LABELS[event.to_state.toLowerCase()]?.[language === 'zh' ? 0 : 1] || event.to_state) : '';
                              const transition = fromLbl && toLbl ? `${fromLbl} → ${toLbl}` : toLbl || fromLbl;
                              return (
                                <div key={event.id} className="flex items-center justify-between gap-3 border-b border-black/[0.04] px-4 py-2.5 text-xs last:border-b-0">
                                  <span className="font-medium text-[#164e63]">{evLbl}</span>
                                  <span className="text-black/40">{transition ? `${transition} · ` : ''}{cleanAuditTs(event.created_at)}</span>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    </div>
                  </>
                )}
              </div>
              {isMobile && selectedItem && canManage && !selectedItem.resolved_at && !detailError && !detailLoading && (
                <div className="sticky bottom-0 shrink-0 border-t border-black/[0.08] bg-white/95 px-3 pt-2.5 pb-[max(0.75rem,env(safe-area-inset-bottom,0px))] backdrop-blur-md dark:border-white/10 dark:bg-[#1e293b]/95">
                  <div className="grid grid-cols-3 gap-2">
                    <button
                      type="button"
                      disabled={actionLoading != null || ['acknowledged', 'investigating', 'suppressed'].includes(selectedItem.workflow_status)}
                      onClick={() => void postAction(`/api/alerts/${selectedItem.id}/ack`, { actor_username: currentUsername, status: 'acknowledged' }, {
                        loadingKey: 'ack', onSuccessMsg: () => L('已确认知悉', 'Alert acknowledged'), errMsg: L('确认失败', 'Failed to acknowledge'),
                        after: async () => { closeDetail(); await loadAlerts(); },
                      })}
                      className="inline-flex min-h-10 items-center justify-center gap-1 rounded-xl border border-emerald-200 bg-emerald-50 px-2 text-xs font-semibold text-emerald-700 active:bg-emerald-100 disabled:opacity-45"
                    >
                      <CheckCircle2 size={14} />{selectedItem.workflow_status === 'acknowledged' ? L('已确认', 'Acked') : L('已知悉', 'Ack')}
                    </button>
                    <button
                      type="button"
                      disabled={actionLoading != null}
                      onClick={() => void postAction(`/api/alerts/${selectedItem.id}/resolve`, { actor_username: currentUsername, note: detailNote.trim() }, {
                        loadingKey: 'resolve', onSuccessMsg: () => L('告警已手动关闭', 'Alert closed'), errMsg: L('关闭告警失败', 'Failed to close alert'),
                        after: async () => { closeDetail(); await loadAlerts(); },
                      })}
                      className="inline-flex min-h-10 items-center justify-center gap-1 rounded-xl bg-emerald-600 px-2 text-xs font-bold text-white shadow-sm active:bg-emerald-700 disabled:opacity-45"
                    >
                      <CheckSquare size={14} />{L('关闭', 'Close')}
                    </button>
                    <button
                      type="button"
                      disabled={actionLoading != null}
                      onClick={() => onOpenMaintenanceForAlert?.(selectedItem)}
                      className="inline-flex min-h-10 items-center justify-center gap-1 rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-xs font-semibold text-[var(--ui-fg)] active:bg-[var(--ui-surface-muted)] disabled:opacity-45"
                    >
                      <Wrench size={14} />{L('屏蔽', 'Mute')}
                    </button>
                  </div>
                </div>
              )}
            </motion.div>
          </motion.div>
        ) : null}
      </AnimatePresence>
    </>
  );
};

export default AlertDeskTab;

