import React, { useEffect, useState, useCallback, useMemo, useRef } from 'react';
import { authHeaders as sharedAuthHeaders } from '../../api/http';
import { useLocation, useNavigate } from 'react-router-dom';
import { CalendarClock, Plus, RotateCcw } from 'lucide-react';
import PageHero from '../../components/PageHero';
import { ActionButton } from '../../components/ui/ActionIconButton';
import { ColumnSettingsButton, ListSearchInput, ListToolbar } from '../../components/ui/TableListControls';
import { loadVisibleColumnKeys, saveVisibleColumnKeys, type ColumnPreferenceDefinition } from '../../components/ui/columnPreferences';
import { useSystem } from '../../hooks/useSystem';
import { useScheduleTargets } from '../../hooks/useScheduleTargets';
import type { ExecutionScheduleTabProps, ScheduledJob, FormState, EligibleApprover, UnifiedExecutionLog, InspSubTab, InspDetailTab, PlaybookExecutionApproval, ConfigBackupRunDetail, ConfigBackupRunDevice, BackupDetailStatus } from './types';
import { INITIAL_FORM } from './constants';
import { serializeTagFilter, EMPTY_TAG_FILTER } from '../../components/TagConditionPicker';
import { fmtDateTime } from './helpers';
import ScheduleEditor from './components/ScheduleEditor';
import ScheduleList from './components/ScheduleList';
import ScheduleDetail from './components/ScheduleDetail';
import HistoryList from './components/HistoryList';
import ExecutionDetail from './components/ExecutionDetail';
import CandidateModal from './components/CandidateModal';

type ExecutionScheduleOperation = 'CREATE' | 'ENABLE' | 'DISABLE' | 'DELETE';
type ExecutionScheduleColumnKey = 'name' | 'target' | 'execution' | 'status' | 'scheduledAt' | 'creator' | 'actions';
interface ExecutionScheduleOperationManifest {
  operation: ExecutionScheduleOperation; job_id: string; job_type: 'cron' | 'once'; name: string; action: string;
  scope: { type: string; filter: string }; cron_expr: string; scheduled_at: string; check_items: string[];
  commands: string; script_id: string; is_config: 0 | 1; use_admin_creds: 0 | 1; enabled: boolean; config_reason: string;
}
interface PendingScheduleOperation { operation: 'ENABLE' | 'DISABLE' | 'DELETE'; job: ScheduledJob; }

const COL_STORAGE_KEY = 'netops:execution-schedule:columns:v1';
const COL_DEFS: readonly ColumnPreferenceDefinition<ExecutionScheduleColumnKey>[] = [
  { key: 'name', defaultVisible: true }, { key: 'target', defaultVisible: true }, { key: 'execution', defaultVisible: true },
  { key: 'status', defaultVisible: true }, { key: 'scheduledAt', defaultVisible: true }, { key: 'creator', defaultVisible: true },
  { key: 'actions', defaultVisible: true, required: true, isAction: true },
];
const COL_LABELS: Record<ExecutionScheduleColumnKey, [string, string]> = {
  name: ['计划名称', 'Plan name'], target: ['对象', 'Target'], execution: ['执行方式', 'Execution'],
  status: ['状态', 'Status'], scheduledAt: ['计划执行时间', 'Scheduled at'], creator: ['创建人', 'Creator'], actions: ['操作', 'Actions'],
};
const OP_REASON_LABELS: Record<'ENABLE' | 'DISABLE' | 'DELETE', [string, string]> = {
  ENABLE: ['启用执行计划', 'Enable execution schedule'], DISABLE: ['停用执行计划', 'Disable execution schedule'], DELETE: ['删除执行计划', 'Delete execution schedule'],
};
const TIME_RANGES: Array<['1h' | '4h' | '12h' | '1d' | '3d' | 'custom', string, string]> = [
  ['1h', '1小时', '1 Hour'], ['4h', '4小时', '4 Hours'], ['12h', '12小时', '12 Hours'],
  ['1d', '1天', '1 Day'], ['3d', '3天', '3 Days'], ['custom', '自定义', 'Custom'],
];

const normalizeCheckItems = (items: unknown): string[] => (Array.isArray(items) ? items : String(items || '').split(/[,\n]+/)).map((i) => String(i).trim()).filter(Boolean);
const escapeHtml = (v: unknown): string => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
const downloadBlob = (blob: Blob, filename: string) => {
  const url = URL.createObjectURL(blob);
  Object.assign(document.createElement('a'), { href: url, download: filename }).click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
};
const sanitizeSegment = (v: unknown, fb: string, max = 72) => String(v ?? '').normalize('NFKC').replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').replace(/\s+/g, '_').replace(/_+/g, '_').replace(/^[._]+|[._]+$/g, '').slice(0, max) || fb;
const formatFileTs = (v?: string | null) => {
  const p = v ? new Date(v) : new Date(), d = Number.isNaN(p.getTime()) ? new Date() : p, pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}_${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
};
const buildReportFilename = (opts: { systemName?: string; source: string; taskName?: string; startedAt?: string | null; runId: string; extension: string; zh: boolean }) => {
  const type = opts.source === 'config_backup' ? (opts.zh ? '配置备份' : 'ConfigBackup') : opts.source === 'playbook' ? (opts.zh ? '自动化作业' : 'AutomationJob') : (opts.zh ? '网络巡检' : 'NetworkInspection');
  return [sanitizeSegment(opts.systemName, 'Nexora', 40), type, sanitizeSegment(opts.taskName, opts.zh ? '未命名作业' : 'UntitledJob'), formatFileTs(opts.startedAt), sanitizeSegment(String(opts.runId || '').replace(/-/g, '').slice(0, 8), 'record', 8)].join('_') + `.${sanitizeSegment(opts.extension, 'xlsx', 8).toLowerCase()}`;
};
const normalizeHistoryItem = (item: any, zh: boolean): UnifiedExecutionLog => {
  const source: UnifiedExecutionLog['source'] = item?.source === 'config_backup' ? 'config_backup' : item?.source === 'playbook' ? 'playbook' : 'inspection';
  const id = String(item?.id || item?.backup_run_id || ''), endedAt = item?.ended_at || item?.completed_at || null;
  const dur = item?.duration_ms == null || item.duration_ms === '' ? null : Number(item.duration_ms);
  return {
    id, source, ...(source === 'config_backup' ? { backup_run_id: String(item?.backup_run_id || id) } : {}),
    started_at: String(item?.started_at || item?.created_at || ''), ended_at: endedAt == null ? null : String(endedAt),
    duration_ms: dur != null && Number.isFinite(dur) ? dur : null,
    trigger_type: (['manual', 'plan', 'job'].includes(item?.trigger_type) ? item.trigger_type : 'manual') as UnifiedExecutionLog['trigger_type'],
    status: String(item?.status || 'unknown'), total_devices: Number(item?.total_devices || 0), success_count: Number(item?.success_count || 0),
    failed_count: Number(item?.failed_count || 0), partial_count: Number(item?.partial_count || 0), skipped_count: Number(item?.skipped_count || 0),
    created_by: String(item?.created_by || (source === 'inspection' ? 'system' : 'admin')),
    name: String(item?.name || item?.scenario_name || item?.schedule_name || (source === 'config_backup' ? (zh ? '配置备份批次' : 'Configuration backup batch') : source === 'playbook' ? (zh ? '快捷命令执行' : 'Quick Playbook') : (zh ? '网络巡检' : 'Network Inspection'))),
  };
};
const check401 = (r: Response, zh: boolean) => {
  if (r.status === 401) { window.dispatchEvent(new Event('netops:auth-expired')); throw new Error(zh ? '登录状态已过期，请重新登录' : 'Your session has expired. Sign in again.'); }
};

const ExecutionScheduleCoordinator: React.FC<ExecutionScheduleTabProps> = ({ language, showToast, initialTab, devices }) => {
  const { systemInfo } = useSystem();
  const navigate = useNavigate();
  const location = useLocation();
  const zh = language === 'zh';
  const historyQuery = useMemo(() => new URLSearchParams(location.search), [location.search]);
  const historySourceFilter = historyQuery.get('source') || 'all', historyStatusFilter = historyQuery.get('status') || 'all', historyWindowHours = Number(historyQuery.get('window_hours') || 0);

  const [inspSchedules, setInspSchedules] = useState<ScheduledJob[]>([]);
  const [inspSchedulesLoading, setInspSchedulesLoading] = useState(false);
  const [inspSchedulesError, setInspSchedulesError] = useState('');
  const [inspSchedulePage, setInspSchedulePage] = useState(1);
  const [inspSchedulePageSize, setInspSchedulePageSize] = useState(10);
  const [inspScheduleTotal, setInspScheduleTotal] = useState(0);
  const [showAddInspSchedule, setShowAddInspSchedule] = useState(false);
  const [visibleScheduleColumnKeys, setVisibleScheduleColumnKeys] = useState(() => loadVisibleColumnKeys(COL_STORAGE_KEY, COL_DEFS));
  const visibleScheduleColumnSet = useMemo(() => new Set<string>(visibleScheduleColumnKeys), [visibleScheduleColumnKeys]);
  const [form, setForm] = useState<FormState>({ ...INITIAL_FORM });
  const [tagFilter, setTagFilter] = useState<any>({ ...EMPTY_TAG_FILTER });
  const [availableScripts, setAvailableScripts] = useState<{ id: string; name: string; status: string; category: string }[]>([]);
  const [scriptSearch, setScriptSearch] = useState('');
  const [showScriptDropdown, setShowScriptDropdown] = useState(false);
  const [inspectionItems, setInspectionItems] = useState<any[]>([]);
  const [inspectionItemsLoading, setInspectionItemsLoading] = useState(false);
  const [selectedSchedule, setSelectedSchedule] = useState<ScheduledJob | null>(null);
  const [showScheduleDetail, setShowScheduleDetail] = useState(false);
  const [inspRunsLoading, setInspRunsLoading] = useState(false);
  const [inspRunsError, setInspRunsError] = useState('');
  const [inspRunPage, setInspRunPage] = useState(1);
  const [inspRunPageSize, setInspRunPageSize] = useState(10);
  const [inspRunTotal, setInspRunTotal] = useState(0);
  const [inspSubTab, setInspSubTab] = useState<InspSubTab>(initialTab || 'schedules');
  const [timeRange, setTimeRange] = useState<'1h' | '4h' | '12h' | '1d' | '3d' | 'custom'>('1d');
  const [nameFilterInput, setNameFilterInput] = useState('');
  const [searchName, setSearchName] = useState('');
  const [customStart, setCustomStart] = useState('');
  const [customEnd, setCustomEnd] = useState('');
  const futureSchedulesCtrlRef = useRef<AbortController | null>(null);
  const executionHistoryCtrlRef = useRef<AbortController | null>(null);
  const backupDetailCtrlRef = useRef<AbortController | null>(null);
  const selectedLogReqIdRef = useRef(0);

  const [unifiedLogs, setUnifiedLogs] = useState<UnifiedExecutionLog[]>([]);
  const [executionTypeFilter, setExecutionTypeFilter] = useState<'all' | 'manual' | 'plan' | 'job'>('all');
  const [executionHistorySearch, setExecutionHistorySearch] = useState('');
  const [selectedLog, setSelectedLog] = useState<UnifiedExecutionLog | null>(null);
  const [isDetailModalOpen, setIsDetailModalOpen] = useState(false);
  const [logDetailLoading, setLogDetailLoading] = useState(false);
  const [backupRunDetail, setBackupRunDetail] = useState<ConfigBackupRunDetail | null>(null);
  const [backupRunError, setBackupRunError] = useState('');
  const [backupDevicePage, setBackupDevicePage] = useState(1);
  const [backupDeviceStatusFilter, setBackupDeviceStatusFilter] = useState<BackupDetailStatus>('all');
  const [selectedInspDeviceId, setSelectedInspDeviceId] = useState<string | null>(null);
  const [collapsedCmds, setCollapsedCmds] = useState<Record<string, boolean>>({});
  const [inspParseResults, setInspParseResults] = useState<Record<string, { loading: boolean; data: any; error: string }>>({});
  const [inspCopiedKey, setInspCopiedKey] = useState<string | null>(null);
  const [inspDetailTab, setInspDetailTab] = useState<InspDetailTab>('analysis');
  const [inspParseViewMode, setInspParseViewMode] = useState<Record<string, 'raw' | 'parsed'>>({});
  const [trendData, setTrendData] = useState<{ deviceId: string; metric: string; series: any[]; firstInspection?: boolean } | null>(null);
  const [trendLoading, setTrendLoading] = useState(false);
  const [inspectionDetail, setInspectionDetail] = useState<any>(null);
  const [pbDetail, setPbDetail] = useState<any>(null);
  const [pbDevices, setPbDevices] = useState<any[]>([]);
  const [selectedPbDevice, setSelectedPbDevice] = useState<any>(null);
  const [pbDeviceDetail, setPbDeviceDetail] = useState<any>(null);
  const [pbApprovals, setPbApprovals] = useState<PlaybookExecutionApproval[]>([]);
  const [pbApprovalsLoading, setPbApprovalsLoading] = useState(false);
  const [pbApprovalActionId, setPbApprovalActionId] = useState('');
  const [pbApprovalError, setPbApprovalError] = useState('');

  const [approvers, setApprovers] = useState<EligibleApprover[]>([]);
  const [approverUsername, setApproverUsername] = useState('');
  const [approvalToken, setApprovalToken] = useState('');
  const [approvalCode, setApprovalCode] = useState('');
  const [approvalStatus, setApprovalStatus] = useState<'idle' | 'sending' | 'sent' | 'verified'>('idle');
  const [approvalError, setApprovalError] = useState('');
  const [approvalManifest, setApprovalManifest] = useState<ExecutionScheduleOperationManifest | null>(null);
  const [pendingOp, setPendingOp] = useState<PendingScheduleOperation | null>(null);
  const [opReason, setOpReason] = useState('');
  const [opLoading, setOpLoading] = useState(false);

  const authHeaders = useMemo(() => sharedAuthHeaders(true), []);
  const targets = useScheduleTargets({ authHeaders, zh, jobType: 'once' });
  useEffect(() => { saveVisibleColumnKeys(COL_STORAGE_KEY, COL_DEFS, visibleScheduleColumnKeys); }, [visibleScheduleColumnKeys]);

  const fetchInspectionItems = useCallback(async () => {
    setInspectionItemsLoading(true);
    try {
      const r = await fetch('/api/inspections/items/all', { headers: authHeaders });
      if (r.ok) { const j = await r.json(); setInspectionItems(j.items || []); if (!form.check_items.length && j.items?.length) setForm((f) => ({ ...f, check_items: j.items.map((i: any) => i.name) })); }
    } catch { /* ignore */ } finally { setInspectionItemsLoading(false); }
  }, [authHeaders, form.check_items.length]);

  const fetchInspSchedules = useCallback(async () => {
    futureSchedulesCtrlRef.current?.abort();
    const ctrl = new AbortController(); futureSchedulesCtrlRef.current = ctrl;
    setInspSchedulesLoading(true); setInspSchedulesError('');
    try {
      const p = new URLSearchParams({ time_range: timeRange, page: String(inspSchedulePage), page_size: String(inspSchedulePageSize) });
      if (searchName.trim()) p.append('query', searchName.trim());
      if (timeRange === 'custom') { if (customStart) p.append('start_time', new Date(customStart).toISOString()); if (customEnd) p.append('end_time', new Date(customEnd).toISOString()); }
      const r = await fetch(`/api/scheduled-jobs/future?${p}`, { headers: authHeaders, signal: ctrl.signal });
      check401(r, zh);
      if (r.status === 403) throw new Error(zh ? '没有查看执行计划的权限' : 'You do not have permission to view schedules.');
      if (!r.ok) throw new Error(zh ? `执行计划请求失败 (${r.status})` : `Schedule request failed (${r.status})`);
      const data = (await r.json()).data || {}, items = Array.isArray(data.items) ? data.items : [], total = Number(data.total || 0);
      if (!ctrl.signal.aborted) {
        setInspSchedules(items); setInspScheduleTotal(total);
        const last = Math.max(1, Math.ceil(total / inspSchedulePageSize));
        if (inspSchedulePage > last) setInspSchedulePage(last);
      }
    } catch (c) {
      if (!ctrl.signal.aborted) { setInspSchedules([]); setInspScheduleTotal(0); setInspSchedulesError(c instanceof Error ? c.message : (zh ? '加载执行计划失败，请重试' : 'Failed to load schedules. Try again.')); }
    } finally { if (!ctrl.signal.aborted) setInspSchedulesLoading(false); }
  }, [authHeaders, zh, timeRange, searchName, customStart, customEnd, inspSchedulePage, inspSchedulePageSize]);

  const fetchScripts = useCallback(async () => {
    try {
      const r = await fetch('/api/scripts', { headers: authHeaders });
      if (r.ok) { const d = await r.json(), arr = Array.isArray(d) ? d : (d.items || d.data || []); setAvailableScripts(arr.map((s: any) => ({ id: s.id, name: s.name, status: s.status, category: s.category || 'automation' }))); }
    } catch { /* ignore */ }
  }, [authHeaders]);

  const resolveFilter = () => form.device_scope === 'tag' ? serializeTagFilter(tagFilter) : form.device_scope === 'ip' ? targets.ipDevices.map((d) => d.ip).join(',') : form.device_filter;
  const buildManifest = (op: ExecutionScheduleOperation, job?: ScheduledJob): ExecutionScheduleOperationManifest => {
    const src = job || form, action = String(src.action_type || '').trim();
    const checkItems = action === 'inspection' ? normalizeCheckItems(src.check_items) : [];
    const commands = action === 'inspection' && checkItems.length ? checkItems.join(',') : String(src.commands || '');
    return {
      operation: op, job_id: job ? String(job.id) : '', job_type: job?.job_type === 'cron' ? 'cron' : 'once', name: String(src.name || '').trim(), action,
      scope: { type: String(src.device_scope || '').trim(), filter: (job ? String(job.device_filter || '') : resolveFilter()).trim() },
      cron_expr: job ? String(job.cron_expr || '').trim() : '', scheduled_at: String(src.scheduled_at || '').trim(), check_items: checkItems, commands,
      script_id: String(src.script_id || '').trim(), is_config: Number(src.is_config) === 1 ? 1 : 0, use_admin_creds: Number(src.use_admin_creds) === 1 ? 1 : 0,
      enabled: job ? (op === 'ENABLE' ? true : op === 'DISABLE' ? false : Number(job.enabled) === 1) : true, config_reason: String(src.config_reason || '').trim(),
    };
  };
  const sameManifest = (l: ExecutionScheduleOperationManifest | null, r: ExecutionScheduleOperationManifest) => l !== null && JSON.stringify(l) === JSON.stringify(r);

  const fetchInspRuns = useCallback(async () => {
    executionHistoryCtrlRef.current?.abort();
    const ctrl = new AbortController(); executionHistoryCtrlRef.current = ctrl;
    setInspRunsLoading(true); setInspRunsError('');
    try {
      const p = new URLSearchParams({ page: String(inspRunPage), page_size: String(inspRunPageSize), trigger_type: executionTypeFilter, source: historySourceFilter, status: historyStatusFilter, window_hours: String(Number.isInteger(historyWindowHours) && historyWindowHours > 0 ? historyWindowHours : 0) });
      if (executionHistorySearch.trim()) p.set('query', executionHistorySearch.trim());
      const r = await fetch(`/api/inspections/execution-history?${p}`, { headers: authHeaders, signal: ctrl.signal });
      check401(r, zh);
      if (r.status === 403) throw new Error(zh ? '没有查看执行历史的权限' : 'You do not have permission to view execution history.');
      if (!r.ok) throw new Error(zh ? `执行历史请求失败 (${r.status})` : `Execution history request failed (${r.status})`);
      const pl = await r.json(), data = pl.data || pl, items = Array.isArray(data.items) ? data.items : [];
      if (ctrl.signal.aborted) return;
      const total = Number(data.total || 0);
      setUnifiedLogs(items.map((i: any) => normalizeHistoryItem(i, zh))); setInspRunTotal(total);
      const last = Math.max(1, Math.ceil(total / inspRunPageSize));
      if (inspRunPage > last) setInspRunPage(last);
    } catch (c) {
      if (!ctrl.signal.aborted) { setUnifiedLogs([]); setInspRunTotal(0); setInspRunsError(c instanceof Error ? c.message : (zh ? '加载执行历史失败，请重试' : 'Failed to load execution history. Try again.')); }
    } finally { if (!ctrl.signal.aborted) setInspRunsLoading(false); }
  }, [authHeaders, zh, inspRunPage, inspRunPageSize, executionTypeFilter, executionHistorySearch, historySourceFilter, historyStatusFilter, historyWindowHours]);

  const loadAllExecutionLogs = useCallback(async (): Promise<UnifiedExecutionLog[]> => {
    const all: UnifiedExecutionLog[] = []; let page = 1, total = Infinity;
    while (all.length < total) {
      const p = new URLSearchParams({ page: String(page), page_size: '100', trigger_type: 'all', source: historySourceFilter, status: historyStatusFilter, window_hours: String(Number.isInteger(historyWindowHours) && historyWindowHours > 0 ? historyWindowHours : 0) });
      const r = await fetch(`/api/inspections/execution-history?${p}`, { headers: authHeaders });
      check401(r, zh);
      if (!r.ok) throw new Error(zh ? `执行历史导出失败 (${r.status})` : `Failed to load history for export (${r.status})`);
      const pl = await r.json(), data = pl.data || pl, items = Array.isArray(data.items) ? data.items : [];
      all.push(...items.map((i: any) => normalizeHistoryItem(i, zh)));
      const rt = data.total == null ? NaN : Number(data.total);
      total = Number.isFinite(rt) ? rt : all.length + (items.length === 100 ? 1 : 0);
      if (!items.length || all.length >= total) break;
      page += 1;
    }
    return all;
  }, [authHeaders, zh, historySourceFilter, historyStatusFilter, historyWindowHours]);

  const loadBackupRunDetails = useCallback(async (log: UnifiedExecutionLog, page = 1, status: BackupDetailStatus = 'all') => {
    const runId = log.backup_run_id || log.id;
    if (!runId || log.source !== 'config_backup') return;
    backupDetailCtrlRef.current?.abort();
    const ctrl = new AbortController(); backupDetailCtrlRef.current = ctrl;
    setLogDetailLoading(true); setBackupRunError('');
    try {
      const r = await fetch(`/api/configs/backup-runs/${encodeURIComponent(runId)}?${new URLSearchParams({ page: String(page), page_size: '100', status })}`, { headers: authHeaders, signal: ctrl.signal });
      check401(r, zh);
      if (r.status === 403) throw new Error(zh ? '没有查看此配置备份批次的权限' : 'You do not have permission to view this backup batch.');
      const pl = await r.json().catch(() => ({}));
      if (!r.ok) { const d = pl?.detail?.message || pl?.detail || pl?.message; throw new Error(typeof d === 'string' ? d : (zh ? `备份批次详情加载失败 (${r.status})` : `Failed to load backup batch details (${r.status})`)); }
      if (ctrl.signal.aborted) return;
      const devs = Array.isArray(pl?.devices) ? pl.devices : [];
      setBackupRunDetail({ run: pl?.run && typeof pl.run === 'object' ? pl.run : {}, devices: devs, total: Number(pl?.total ?? devs.length), page: Number(pl?.page ?? page), page_size: Number(pl?.page_size ?? 100) });
      setBackupDevicePage(Number(pl?.page ?? page)); setBackupDeviceStatusFilter(status);
    } catch (c) {
      if (!ctrl.signal.aborted) { setBackupRunDetail(null); setBackupRunError(c instanceof Error ? c.message : (zh ? '备份批次详情加载失败，请重试' : 'Failed to load backup batch details. Try again.')); }
    } finally { if (backupDetailCtrlRef.current === ctrl) setLogDetailLoading(false); }
  }, [authHeaders, zh]);

  useEffect(() => {
    if (!isDetailModalOpen && !showScheduleDetail) return;
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.preventDefault(); if (isDetailModalOpen) setIsDetailModalOpen(false); if (showScheduleDetail) setShowScheduleDetail(false); } };
    window.addEventListener('keydown', h); return () => window.removeEventListener('keydown', h);
  }, [isDetailModalOpen, showScheduleDetail]);

  const handleSelectLog = async (log: UnifiedExecutionLog) => {
    const reqId = ++selectedLogReqIdRef.current;
    backupDetailCtrlRef.current?.abort(); backupDetailCtrlRef.current = null;
    setSelectedLog(log); setIsDetailModalOpen(true); setLogDetailLoading(true);
    setBackupRunDetail(null); setBackupRunError(''); setBackupDevicePage(1); setBackupDeviceStatusFilter('all');
    setInspectionDetail(null); setPbDetail(null); setPbDevices([]); setSelectedPbDevice(null); setPbDeviceDetail(null); setPbApprovals([]); setPbApprovalError('');
    try {
      if (log.source === 'config_backup') {
        await loadBackupRunDetails(log, 1, 'all');
      } else if (log.source === 'inspection') {
        const r = await fetch(`/api/inspections/${log.id}`, { headers: authHeaders });
        if (r.ok && reqId === selectedLogReqIdRef.current) { const j = await r.json(); setInspectionDetail(j.data); if (j.data?.results?.length) setSelectedInspDeviceId(j.data.results[0].device_id); }
      } else {
        const pbR = await fetch(`/api/playbooks/${log.id}`, { headers: authHeaders });
        if (pbR.ok && reqId === selectedLogReqIdRef.current) setPbDetail(await pbR.json());
        if (reqId !== selectedLogReqIdRef.current) return;
        if (log.status === 'awaiting_approval') {
          setPbApprovalsLoading(true);
          try {
            const ar = await fetch(`/api/playbooks/${log.id}/approvals`, { headers: authHeaders });
            if (ar.ok) setPbApprovals((await ar.json()).data || []); else setPbApprovalError(zh ? '审批记录加载失败' : 'Failed to load approval gates');
          } catch { setPbApprovalError(zh ? '审批记录加载失败' : 'Failed to load approval gates'); } finally { setPbApprovalsLoading(false); }
        }
        const dr = await fetch(`/api/playbooks/${log.id}/devices?page=1&page_size=100`, { headers: authHeaders });
        if (dr.ok && reqId === selectedLogReqIdRef.current) {
          const j = await dr.json(), devs = Array.isArray(j) ? j : (j.items || []);
          setPbDevices(devs);
          if (devs.length) {
            setSelectedPbDevice(devs[0].device_id);
            const detR = await fetch(`/api/playbooks/${log.id}/devices/${devs[0].device_id}`, { headers: authHeaders });
            if (detR.ok) setPbDeviceDetail(await detR.json());
          }
        }
      }
    } catch (e) { console.error(e); } finally { if (reqId === selectedLogReqIdRef.current) setLogDetailLoading(false); }
  };

  useEffect(() => { if (!isDetailModalOpen) { backupDetailCtrlRef.current?.abort(); backupDetailCtrlRef.current = null; } }, [isDetailModalOpen]);

  const handlePlaybookApproval = async (approval: PlaybookExecutionApproval, decision: 'approve' | 'reject') => {
    if (!selectedLog || selectedLog.source !== 'playbook' || approval.status !== 'PENDING') return;
    const reason = decision === 'reject' ? window.prompt(zh ? '请输入拒绝原因' : 'Reason for rejection') : '';
    if (decision === 'reject' && reason === null) return;
    setPbApprovalActionId(approval.id); setPbApprovalError('');
    try {
      const r = await fetch(`/api/playbooks/${encodeURIComponent(selectedLog.id)}/approvals/${encodeURIComponent(approval.id)}/${decision}`, { method: 'POST', headers: authHeaders, body: JSON.stringify({ reason: reason || '' }) });
      const pl = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(pl?.detail?.message || pl?.detail || (zh ? '审批操作失败' : 'Approval decision failed'));
      setPbApprovals((cur) => cur.map((i) => i.id === approval.id ? (pl.data?.approval || { ...i, status: decision === 'approve' ? 'APPROVED' : 'REJECTED' }) : i));
      if (pl.data?.execution_status) setSelectedLog((cur) => cur ? { ...cur, status: pl.data.execution_status } : cur);
      await fetchInspRuns();
      showToast(zh ? (decision === 'approve' ? '审批已通过，执行已恢复' : '审批已拒绝') : (decision === 'approve' ? 'Approval granted; execution resumed' : 'Approval rejected'), decision === 'approve' ? 'success' : 'info');
    } catch (c) { setPbApprovalError(c instanceof Error ? c.message : (zh ? '审批操作失败' : 'Approval decision failed')); }
    finally { setPbApprovalActionId(''); setPbApprovalsLoading(false); }
  };

  const handleParseInspCmd = useCallback(async (blockKey: string, platform: string, command: string, rawOutput: string) => {
    setInspParseResults((p) => ({ ...p, [blockKey]: { loading: true, data: null, error: '' } }));
    setInspParseViewMode((p) => ({ ...p, [blockKey]: 'parsed' }));
    try {
      const r = await fetch('/api/inspections/parse-output', { method: 'POST', headers: { ...authHeaders, 'Content-Type': 'application/json' }, body: JSON.stringify({ platform, command, output: rawOutput }) });
      const j = await r.json();
      setInspParseResults((p) => ({ ...p, [blockKey]: j.success && j.data?.count > 0 ? { loading: false, data: j.data, error: '' } : { loading: false, data: null, error: j.has_template === false ? (zh ? `未找到 ${platform} / ${command} 的解析模板` : `No template for ${platform} / ${command}`) : (j.message || (zh ? '解析无结果' : 'No parse results')) } }));
    } catch { setInspParseResults((p) => ({ ...p, [blockKey]: { loading: false, data: null, error: zh ? '解析请求失败' : 'Parse request failed' } })); }
  }, [authHeaders, zh]);

  const fetchTrend = useCallback(async (deviceId: string, metric: string) => {
    setTrendLoading(true);
    try {
      const r = await fetch(`/api/inspections/device/${deviceId}/trend?metric=${encodeURIComponent(metric)}&days=30`, { headers: authHeaders });
      const j = r.ok ? await r.json() : null;
      setTrendData({ deviceId, metric, series: j?.series || [], firstInspection: j?.first_inspection });
    } catch { setTrendData({ deviceId, metric, series: [] }); } finally { setTrendLoading(false); }
  }, [authHeaders]);

  const handleSelectPbDevice = async (deviceId: string) => {
    setSelectedPbDevice(deviceId); setPbDeviceDetail(null);
    try { const r = await fetch(`/api/playbooks/${selectedLog?.id}/devices/${deviceId}`, { headers: authHeaders }); if (r.ok) setPbDeviceDetail(await r.json()); } catch (e) { console.error(e); }
  };

  useEffect(() => { if (initialTab) setInspSubTab(initialTab); setInspRunPage(1); setInspSchedulePage(1); }, [initialTab]);
  useEffect(() => { if (inspSubTab === 'schedules') { void fetchInspSchedules(); return () => futureSchedulesCtrlRef.current?.abort(); } }, [inspSubTab, fetchInspSchedules]);
  useEffect(() => { if (inspSubTab === 'history') { void fetchInspRuns(); return () => executionHistoryCtrlRef.current?.abort(); } }, [inspSubTab, fetchInspRuns]);
  useEffect(() => { void fetchInspectionItems(); }, [fetchInspectionItems]);
  useEffect(() => {
    if (!showAddInspSchedule && !pendingOp) return;
    fetch('/api/config-approval/approvers', { headers: authHeaders }).then((r) => r.ok ? r.json() : []).then((j) => setApprovers(Array.isArray(j) ? j : (Array.isArray(j.data) ? j.data : []))).catch(() => {});
  }, [showAddInspSchedule, pendingOp, authHeaders]);

  const resetApproval = () => { setApprovalStatus('idle'); setApproverUsername(''); setApprovalToken(''); setApprovalCode(''); setApprovalError(''); setApprovalManifest(null); };
  const closePendingOp = () => { if (approvalStatus === 'sending' || opLoading) return; setPendingOp(null); resetApproval(); setOpReason(''); };

  const requestApproval = async () => {
    if (!approverUsername) return;
    const manifest = pendingOp ? buildManifest(pendingOp.operation, pendingOp.job) : buildManifest('CREATE');
    const defReason = `${pendingOp ? OP_REASON_LABELS[pendingOp.operation][zh ? 0 : 1] : (zh ? '创建执行计划' : 'Create execution schedule')}: ${manifest.name}`;
    setApprovalStatus('sending'); setApprovalError('');
    try {
      const r = await fetch('/api/config-approval/request', {
        method: 'POST', headers: authHeaders,
        body: JSON.stringify({
          approver_username: approverUsername, config_reason: pendingOp ? (opReason.trim() || defReason) : (manifest.config_reason || defReason),
          device_hostname: manifest.scope.type === 'all' ? (zh ? '全部设备' : 'All devices') : (manifest.scope.filter || manifest.scope.type),
          command_preview: manifest.commands || manifest.check_items.join(','), approval_type: 'execution_plan', operation_manifest: manifest,
          extra_fields: { action_type: manifest.action, schedule_desc: manifest.scheduled_at ? fmtDateTime(manifest.scheduled_at, zh) : (zh ? '未设定' : 'Not set'), operation: manifest.operation },
        }),
      });
      const j = await r.json();
      if (r.ok && j.success) { setApprovalToken(j.approval_token); setApprovalManifest(manifest); setApprovalStatus('sent'); showToast(zh ? '验证码已发送至审批人' : 'Code sent to approver', 'success'); }
      else { setApprovalStatus('idle'); setApprovalError(j.detail || j.message || 'Failed'); }
    } catch { setApprovalStatus('idle'); setApprovalError(zh ? '发送验证码失败' : 'Failed to send code'); }
  };

  const verifyApproval = async () => {
    if (!approvalToken || !approvalCode || !approvalManifest) return;
    try {
      const r = await fetch('/api/config-approval/verify', { method: 'POST', headers: authHeaders, body: JSON.stringify({ approval_token: approvalToken, code: approvalCode, approval_type: 'execution_plan', operation_manifest: approvalManifest }) });
      const j = await r.json();
      if (r.ok && j.success) { setApprovalStatus('verified'); showToast(zh ? '审批验证通过' : 'Approval verified', 'success'); }
      else setApprovalError(j.detail || j.message || 'Invalid code');
    } catch { setApprovalError(zh ? '验证失败' : 'Verification failed'); }
  };

  const addInspSchedule = async () => {
    if (!form.name.trim() || !form.scheduled_at) return showToast(zh ? '请填写计划名称和执行时间' : 'Name and execution time are required', 'error');
    if (form.action_type === 'script_run' && !form.script_id) return showToast(zh ? '请选择一个要执行的脚本' : 'Please select a script to execute', 'error');
    if (approvalStatus !== 'verified') return showToast(zh ? '请先发送验证码并完成审批验证' : 'Please complete approval verification first', 'error');
    try {
      const m = buildManifest('CREATE');
      if (!sameManifest(approvalManifest, m)) { resetApproval(); return showToast(zh ? '计划配置已变化，请重新申请审批' : 'The schedule configuration changed. Request approval again.', 'error'); }
      const r = await fetch('/api/scheduled-jobs', {
        method: 'POST', headers: authHeaders,
        body: JSON.stringify({ name: m.name, action_type: m.action, job_type: m.job_type, scheduled_at: m.scheduled_at, cron_expr: m.cron_expr, device_scope: m.scope.type, device_filter: m.scope.filter, script_id: m.script_id, commands: m.commands, is_config: m.is_config, config_reason: m.config_reason, use_admin_creds: m.use_admin_creds, enabled: m.enabled, approval_token: approvalToken, approval_code: approvalCode, description: form.description.trim(), check_items: m.check_items, operation_manifest: m }),
      });
      if (r.ok) {
        setShowAddInspSchedule(false); setForm({ ...INITIAL_FORM }); targets.setIpDevices([]); setTagFilter({ ...EMPTY_TAG_FILTER });
        resetApproval(); setOpReason(''); setInspSchedulePage(1); void fetchInspSchedules();
        showToast(zh ? '执行计划已创建' : 'Execution schedule created', 'success');
      } else { const j = await r.json(); showToast(j.detail || j.message || 'Failed', 'error'); }
    } catch { showToast(zh ? '创建失败' : 'Create failed', 'error'); }
  };

  const startScheduleOperation = async (operation: 'ENABLE' | 'DISABLE' | 'DELETE', id: string) => {
    setOpLoading(true);
    let job: ScheduledJob | null = null;
    try {
      const r = await fetch(`/api/scheduled-jobs/${encodeURIComponent(id)}`, { headers: authHeaders });
      const pl = await r.json().catch(() => null);
      if (!r.ok || !pl?.data) throw new Error(pl?.detail || pl?.message || (zh ? '无法读取当前计划配置。' : 'Unable to load the current schedule details.'));
      job = pl.data;
    } catch (c) { showToast(c instanceof Error ? c.message : (zh ? '无法读取当前计划配置。' : 'Unable to load the current schedule details.'), 'error'); }
    finally { setOpLoading(false); }
    if (!job) return;
    const curOp = operation === 'DELETE' ? 'DELETE' : Number(job.enabled) ? 'DISABLE' : 'ENABLE';
    resetApproval(); setOpReason(`${OP_REASON_LABELS[curOp][zh ? 0 : 1]}: ${job.name}`); setPendingOp({ operation: curOp, job }); setShowScheduleDetail(false);
  };

  const executePendingOp = async () => {
    if (!pendingOp || approvalStatus !== 'verified') return;
    const { operation, job } = pendingOp, manifest = buildManifest(operation, job);
    if (!sameManifest(approvalManifest, manifest)) { resetApproval(); setApprovalError(zh ? '计划信息已变化，请重新申请审批。' : 'The schedule details changed. Request approval again.'); return; }
    setOpLoading(true); setApprovalError('');
    try {
      const url = operation === 'DELETE' ? `/api/scheduled-jobs/${encodeURIComponent(job.id)}?approval_token=${encodeURIComponent(approvalToken)}&approval_code=${encodeURIComponent(approvalCode)}` : `/api/scheduled-jobs/${encodeURIComponent(job.id)}/toggle`;
      const r = await fetch(url, { method: operation === 'DELETE' ? 'DELETE' : 'PUT', headers: authHeaders, body: JSON.stringify(operation === 'DELETE' ? { operation_manifest: manifest } : { enabled: operation === 'ENABLE', approval_token: approvalToken, approval_code: approvalCode, operation_manifest: manifest }) });
      const pl = await r.json().catch(() => null);
      if (!r.ok || pl?.success === false) throw new Error(pl?.detail || pl?.message || (zh ? '操作失败。' : 'Operation failed.'));
      setPendingOp(null); setShowScheduleDetail(false); resetApproval(); setOpReason(''); void fetchInspSchedules();
      showToast(operation === 'DELETE' ? (zh ? '计划已删除' : 'Schedule deleted') : operation === 'ENABLE' ? (zh ? '计划已启用' : 'Schedule enabled') : (zh ? '计划已停用' : 'Schedule disabled'), 'success');
    } catch (c) { setApprovalError(c instanceof Error ? c.message : (zh ? '操作失败。' : 'Operation failed.')); }
    finally { setOpLoading(false); }
  };

  const fetchAllBackupDevices = async (runId: string): Promise<{ run: ConfigBackupRunDetail['run']; devices: ConfigBackupRunDevice[] }> => {
    const devs: ConfigBackupRunDevice[] = []; let run: ConfigBackupRunDetail['run'] = {}, total = Infinity, page = 1;
    while (devs.length < total) {
      const r = await fetch(`/api/configs/backup-runs/${encodeURIComponent(runId)}?${new URLSearchParams({ page: String(page), page_size: '100', status: 'all' })}`, { headers: authHeaders });
      check401(r, zh);
      const pl = await r.json().catch(() => ({}));
      if (!r.ok) { const d = pl?.detail?.message || pl?.detail || pl?.message; throw new Error(typeof d === 'string' ? d : r.status === 403 ? (zh ? '没有导出此配置备份批次的权限' : 'You do not have permission to export this backup batch.') : (zh ? `备份批次导出失败 (${r.status})` : `Failed to export backup batch (${r.status})`)); }
      const data = pl?.data && Array.isArray(pl.data.devices) ? pl.data : pl, items = Array.isArray(data?.devices) ? data.devices as ConfigBackupRunDevice[] : [];
      if (data?.run && typeof data.run === 'object') run = data.run;
      devs.push(...items);
      const rt = data?.total == null ? NaN : Number(data.total);
      total = Number.isFinite(rt) ? rt : devs.length + (items.length === 100 ? 1 : 0);
      if (!items.length || devs.length >= total) break;
      page += 1;
    }
    return { run, devices: devs };
  };

  const handleExportReport = async (logId: string, format: string, source = 'inspection', taskName = '', startedAt?: string) => {
    if (source === 'config_backup') {
      const pw = format === 'pdf' ? window.open('', '_blank') : null;
      if (format === 'pdf' && !pw) return showToast(zh ? '浏览器拦截了打印窗口，请允许弹出窗口后重试' : 'The browser blocked the print window. Allow pop-ups and try again.', 'error');
      try {
        const log = unifiedLogs.find((i) => i.source === 'config_backup' && (i.id === logId || i.backup_run_id === logId));
        const runId = log?.backup_run_id || log?.id || logId;
        const { run, devices: devRes } = await fetchAllBackupDevices(runId);
        const bLog = log || normalizeHistoryItem({ ...run, id: runId, source: 'config_backup' }, zh);
        const dateLabel = bLog.started_at ? new Date(bLog.started_at).toLocaleString(zh ? 'zh-CN' : 'en-US') : '--';
        const k = (z: string, e: string) => (zh ? z : e);
        const summary: Record<string, unknown> = { [k('批次 ID', 'Batch ID')]: runId, [k('批次名称', 'Batch Name')]: bLog.name, [k('执行时间', 'Started At')]: dateLabel, [k('状态', 'Status')]: bLog.status, [k('总设备数', 'Total Devices')]: bLog.total_devices, [k('成功设备数', 'Successful Devices')]: bLog.success_count, [k('失败设备数', 'Failed Devices')]: bLog.failed_count, [k('部分完成设备数', 'Partial Devices')]: bLog.partial_count || 0, [k('跳过设备数', 'Skipped Devices')]: bLog.skipped_count || 0, [k('执行人', 'Operator')]: bLog.created_by };
        const devHeaders = zh ? ['设备名称', '设备 ID', 'IP 地址', '状态', '原因', '详细说明', '耗时(ms)'] : ['Device', 'Device ID', 'IP Address', 'Status', 'Reason', 'Detail', 'Duration (ms)'];
        const devRows = devRes.map((d) => {
          const low = String(d.status || '').toLowerCase(), fail = ['failed', 'unknown', 'unreachable', 'error'].includes(low);
          return Object.fromEntries(devHeaders.map((h, i) => [h, [d.hostname || '--', d.device_id || '--', d.ip_address || '--', d.status || 'unknown', fail || low === 'skipped' ? d.reason || '' : '', fail ? d.detail || '' : '', d.duration_ms ?? ''][i]]));
        });
        const html = `<!doctype html><html><head><meta charset="utf-8"><title>${escapeHtml(bLog.name)}</title><style>body{font:13px Arial,sans-serif;color:#172033;margin:28px}h1{font-size:20px}h2{font-size:15px;margin-top:28px}table{width:100%;border-collapse:collapse;margin-top:10px}th,td{border:1px solid #d8dee9;padding:7px;text-align:left;vertical-align:top;word-break:break-word}th{background:#f1f5f9}@media print{body{margin:12mm}tr{break-inside:avoid}}</style></head><body><h1>${escapeHtml(bLog.name)}</h1><h2>${k('批次汇总', 'Batch summary')}</h2><table><thead><tr>${Object.keys(summary).map((x) => `<th>${escapeHtml(x)}</th>`).join('')}</tr></thead><tbody><tr>${Object.values(summary).map((x) => `<td>${escapeHtml(x)}</td>`).join('')}</tr></tbody></table><h2>${k('设备结果', 'Device results')} (${devRows.length})</h2><table><thead><tr>${devHeaders.map((x) => `<th>${escapeHtml(x)}</th>`).join('')}</tr></thead><tbody>${devRows.map((row) => `<tr>${Object.values(row).map((x) => `<td>${escapeHtml(x)}</td>`).join('')}</tr>`).join('')}</tbody></table></body></html>`;
        const fname = buildReportFilename({ systemName: systemInfo?.system_name, source: 'config_backup', taskName: bLog.name, startedAt: bLog.started_at, runId, extension: format, zh });
        const prefix = fname.slice(0, fname.lastIndexOf('.'));
        if (format === 'xlsx') { const XLSX = await import('xlsx'), wb = XLSX.utils.book_new(); XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet([summary]), k('批次汇总', 'Batch Summary')); XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(devRows, { header: devHeaders }), k('设备结果', 'Device Results')); XLSX.writeFile(wb, `${prefix}.xlsx`); }
        else if (format === 'json') downloadBlob(new Blob([JSON.stringify({ batch: summary, devices: devRows }, null, 2)], { type: 'application/json;charset=utf-8' }), `${prefix}.json`);
        else if (format === 'html') downloadBlob(new Blob([html], { type: 'text/html;charset=utf-8' }), `${prefix}.html`);
        else if (format === 'pdf' && pw) { pw.document.open(); pw.document.write(html); pw.document.close(); window.setTimeout(() => { pw.focus(); pw.print(); }, 300); }
      } catch (c) { pw?.close(); console.error('Config backup batch export failed:', c); showToast(c instanceof Error ? c.message : (zh ? `${format.toUpperCase()} 导出失败` : `${format.toUpperCase()} export failed`), 'error'); }
      return;
    }
    try {
      const r = await fetch(`/api/inspections/${logId}/export?format=${format}${source === 'playbook' ? '&source=playbook' : ''}`, { headers: authHeaders });
      if (r.ok) downloadBlob(await r.blob(), buildReportFilename({ systemName: systemInfo?.system_name, source, taskName, startedAt, runId: logId, extension: ['xlsx', 'html', 'pdf'].includes(format) ? format : 'json', zh }));
      else showToast(zh ? `${format.toUpperCase()} 导出失败 (${r.status})` : `${format.toUpperCase()} export failed (${r.status})`, 'error');
    } catch (e) { console.error(`Export ${format} failed:`, e); showToast(zh ? `${format.toUpperCase()} 导出异常` : `${format.toUpperCase()} export error`, 'error'); }
  };

  const copyInspText = (text: string, key: string) => {
    navigator.clipboard.writeText(text).catch(() => { const ta = Object.assign(document.createElement('textarea'), { value: text }); document.body.appendChild(ta); ta.select(); document.execCommand('copy'); document.body.removeChild(ta); });
    setInspCopiedKey(key); setTimeout(() => setInspCopiedKey(null), 2000);
  };

  return (
    <div className="nx-page-shell flex h-full flex-col overflow-hidden">
      <PageHero
        icon={CalendarClock}
        title={inspSubTab === 'history' ? (zh ? '执行历史' : 'Execution History') : (zh ? '执行计划' : 'Execution Schedules')}
        subtitle={inspSubTab === 'history' ? (zh ? '查看和追溯自动化执行历史' : 'View and trace automation execution history') : (zh ? '创建指定时间范围内执行的一次性巡检计划' : 'Create one-time inspection plans within a specified time window')}
        actions={inspSubTab === 'history' ? <ActionButton onClick={fetchInspRuns} disabled={inspRunsLoading} icon={RotateCcw} iconClassName={inspRunsLoading ? 'animate-spin' : undefined} variant="accent" size="md">{zh ? '刷新记录' : 'Refresh'}</ActionButton> : undefined}
      />
      <div className={`flex-1 min-h-0 overflow-auto px-3 py-3 sm:px-6 sm:py-5 space-y-4 ${inspSubTab === 'history' ? 'flex flex-col' : ''}`}>
        {inspSubTab === 'schedules' && (
          <div className="space-y-4">
            {showAddInspSchedule ? (
              <ScheduleEditor
                zh={zh} language={language} form={form} setForm={setForm} ipInput={targets.ipInput} setIpInput={targets.setIpInput} ipDevices={targets.ipDevices} ipValidating={targets.ipValidating} ipError={targets.ipError} setIpError={targets.setIpError}
                onValidateIps={targets.validateAndAddIps} onRemoveIpDevice={targets.removeIpDevice} tagFilter={tagFilter} setTagFilter={setTagFilter} availableScripts={availableScripts} scriptSearch={scriptSearch} setScriptSearch={setScriptSearch}
                showScriptDropdown={showScriptDropdown} setShowScriptDropdown={setShowScriptDropdown} onFetchScripts={fetchScripts} inspectionItems={inspectionItems} inspectionItemsLoading={inspectionItemsLoading}
                approvers={approvers} approverUsername={approverUsername} setApproverUsername={setApproverUsername} approvalStatus={approvalStatus} approvalError={approvalError} approvalCode={approvalCode} setApprovalCode={setApprovalCode}
                setApprovalError={setApprovalError} onRequestApproval={requestApproval} onVerifyApproval={verifyApproval} onResetApproval={resetApproval} onSubmit={addInspSchedule} onCancel={() => setShowAddInspSchedule(false)}
              />
            ) : (
              <>
                <ListToolbar className="flex-col items-stretch border border-black/5 bg-white p-3 shadow-sm sm:flex-row sm:items-center" leadingAction={<button type="button" onClick={() => setShowAddInspSchedule(true)} className="inline-flex min-h-9 items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-xs font-bold text-white shadow-sm transition hover:bg-blue-700 active:scale-[0.98]"><Plus size={15} />{zh ? '新建' : 'New'}</button>}>
                  <div className="flex min-w-0 flex-1 flex-wrap items-center justify-start sm:justify-end gap-2 2xl:flex-nowrap">
                    <ListSearchInput language={language} aria-label={zh ? '搜索计划名称' : 'Search plan name'} className="w-full sm:w-auto sm:max-w-[280px]" placeholder={zh ? '搜索计划名称...' : 'Search by name...'} value={nameFilterInput} onChange={(e) => setNameFilterInput(e.target.value)} onClear={() => setNameFilterInput('')} onSearch={() => { setInspSchedulePage(1); setSearchName(nameFilterInput); }} />
                    <div className="flex max-w-full shrink-0 items-center gap-1 overflow-x-auto rounded-lg bg-slate-100 p-1">
                      {TIME_RANGES.map(([range, z, e]) => (
                        <button key={range} type="button" aria-pressed={timeRange === range} onClick={() => { setInspSchedulePage(1); setTimeRange(range); if (range !== 'custom') { setCustomStart(''); setCustomEnd(''); } }} className={`min-h-9 sm:min-h-0 whitespace-nowrap rounded-md px-2.5 py-1.5 text-[13px] font-semibold transition-colors ${timeRange === range ? 'bg-white text-blue-700 shadow-sm' : 'text-slate-600 hover:bg-white/70 hover:text-blue-700'}`}>{zh ? z : e}</button>
                      ))}
                    </div>
                    {timeRange === 'custom' && (
                      <div className="flex w-full sm:w-auto min-w-0 flex-wrap items-center gap-1.5">
                        <input type="datetime-local" aria-label={zh ? '开始时间' : 'Start time'} value={customStart} onChange={(e) => { setInspSchedulePage(1); setCustomStart(e.target.value); }} className="w-full sm:w-[190px] rounded-md border border-slate-200 px-2.5 py-2 text-[13px] font-mono text-slate-700 outline-none focus-visible:border-blue-500 focus-visible:ring-2 focus-visible:ring-blue-500/30" />
                        <span className="hidden sm:inline shrink-0 text-slate-400 text-sm">—</span>
                        <input type="datetime-local" aria-label={zh ? '结束时间' : 'End time'} value={customEnd} onChange={(e) => { setInspSchedulePage(1); setCustomEnd(e.target.value); }} className="w-full sm:w-[190px] rounded-md border border-slate-200 px-2.5 py-2 text-[13px] font-mono text-slate-700 outline-none focus-visible:border-blue-500 focus-visible:ring-2 focus-visible:ring-blue-500/30" />
                      </div>
                    )}
                    <button type="button" onClick={() => { setInspSchedulePage(1); setNameFilterInput(''); setSearchName(''); setTimeRange('1d'); setCustomStart(''); setCustomEnd(''); }} className="min-h-10 rounded-md border border-slate-200 px-3 py-2 text-[13px] font-semibold text-slate-600 transition-colors hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/30">{zh ? '重置' : 'Reset'}</button>
                    <ColumnSettingsButton columns={COL_DEFS.map((c) => ({ key: c.key, label: COL_LABELS[c.key][zh ? 0 : 1], required: c.required, isAction: c.isAction }))} visibleKeys={visibleScheduleColumnKeys} defaultVisibleKeys={COL_DEFS.filter((c) => c.defaultVisible).map((c) => c.key)} onApply={(k) => setVisibleScheduleColumnKeys(k as ExecutionScheduleColumnKey[])} language={language} label={zh ? '列设置' : 'Columns'} />
                  </div>
                </ListToolbar>
                <ScheduleList
                  zh={zh} language={language} schedules={inspSchedules} visibleColumnKeys={visibleScheduleColumnSet} loading={inspSchedulesLoading} total={inspScheduleTotal} page={inspSchedulePage} pageSize={inspSchedulePageSize} error={inspSchedulesError}
                  onPageChange={setInspSchedulePage} onPageSizeChange={(s) => { setInspSchedulePageSize(s); setInspSchedulePage(1); }}
                  onSelect={async (sch) => { try { const r = await fetch(`/api/scheduled-jobs/${sch.job_id || sch.id}`, { headers: authHeaders }); if (r.ok) { const j = await r.json(); if (j.success) { setSelectedSchedule(j.data); setShowScheduleDetail(true); } } } catch (e) { console.error(e); } }}
                  onToggleEnabled={(sch) => { void startScheduleOperation(Number(sch.enabled) ? 'DISABLE' : 'ENABLE', sch.job_id || sch.id); }}
                  onEdit={(sch) => navigate(`/automation/scheduled-jobs?edit_id=${encodeURIComponent(sch.job_id || sch.id)}`)}
                  onDelete={(id) => { void startScheduleOperation('DELETE', id); }} onRetry={fetchInspSchedules}
                />
              </>
            )}
          </div>
        )}
        {inspSubTab === 'history' && (
          <>
            {(historySourceFilter !== 'all' || historyStatusFilter !== 'all' || historyWindowHours > 0) && (
              <div className="flex items-center justify-between gap-3 rounded-lg border border-cyan-100 bg-cyan-50 px-3 py-2 text-xs text-cyan-900">
                <span>{zh ? '当前筛选：失败 Playbook · 近 24 小时' : 'Filtered: failed playbooks · last 24 hours'}</span>
                <button type="button" onClick={() => navigate('/automation/history')} className="font-semibold underline underline-offset-2">{zh ? '清除筛选' : 'Clear filter'}</button>
              </div>
            )}
            <HistoryList
              zh={zh} language={language} loading={inspRunsLoading} errorMessage={inspRunsError} logs={unifiedLogs} total={inspRunTotal} page={inspRunPage} pageSize={inspRunPageSize}
              onPageChange={setInspRunPage} onPageSizeChange={(s) => { setInspRunPageSize(s); setInspRunPage(1); }} searchQuery={executionHistorySearch}
              onSearchChange={(q) => { setExecutionHistorySearch(q); setInspRunPage(1); }} executionTypeFilter={executionTypeFilter}
              onFilterChange={(f) => { setExecutionTypeFilter(f); setInspRunPage(1); }} onSelectLog={handleSelectLog} onExport={handleExportReport} loadAllLogs={loadAllExecutionLogs}
            />
          </>
        )}
      </div>

      {pendingOp && (
        <div className="fixed inset-0 z-[120] flex items-center justify-center p-2 sm:p-4" role="dialog" aria-modal="true">
          <button type="button" aria-label={zh ? '关闭审批窗口' : 'Close approval dialog'} className="absolute inset-0 bg-slate-950/50 backdrop-blur-sm" onClick={closePendingOp} />
          <div className="relative flex max-h-[92dvh] w-full max-w-lg flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
            <div className={`shrink-0 flex items-center justify-between rounded-t-2xl border-b px-4 sm:px-6 py-4 ${pendingOp.operation === 'DELETE' ? 'border-rose-100 bg-rose-50' : 'border-cyan-100 bg-cyan-50'}`}>
              <div>
                <h3 className={`text-sm font-bold ${pendingOp.operation === 'DELETE' ? 'text-rose-800' : 'text-cyan-900'}`}>
                  {pendingOp.operation === 'DELETE' ? (zh ? '删除执行计划审批' : 'Delete Schedule Approval') : pendingOp.operation === 'ENABLE' ? (zh ? '启用执行计划审批' : 'Enable Schedule Approval') : (zh ? '停用执行计划审批' : 'Disable Schedule Approval')}
                </h3>
                <p className="mt-1 text-xs text-slate-600">{pendingOp.job.name}</p>
              </div>
              <button type="button" className="rounded-lg px-2 py-1 text-slate-400 hover:bg-white/70 hover:text-slate-700 disabled:opacity-40" disabled={approvalStatus === 'sending' || opLoading} onClick={closePendingOp}>×</button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto space-y-4 px-4 sm:px-6 py-5 text-xs text-slate-700">
              <div className="rounded-xl border border-slate-100 bg-slate-50 p-3 font-mono text-[11px] text-slate-600">
                <div>ID: {pendingOp.job.id}</div><div>{pendingOp.job.action_type} · {pendingOp.job.device_scope}</div><div>{pendingOp.job.scheduled_at || pendingOp.job.cron_expr}</div>
              </div>
              {approvalStatus !== 'verified' && (
                <>
                  <label className="block space-y-1.5"><span className="font-semibold">{zh ? '操作原因' : 'Reason'}</span><input value={opReason} onChange={(e) => setOpReason(e.target.value)} disabled={approvalStatus !== 'idle'} className="w-full rounded-xl border border-slate-200 px-3 py-2 outline-none focus:border-cyan-500 disabled:bg-slate-50" /></label>
                  <label className="block space-y-1.5">
                    <span className="font-semibold">{zh ? '选择审批人' : 'Approver'}</span>
                    <select value={approverUsername} onChange={(e) => setApproverUsername(e.target.value)} disabled={approvalStatus !== 'idle'} className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 outline-none focus:border-cyan-500 disabled:bg-slate-50">
                      <option value="">{zh ? '选择审批人...' : 'Select approver...'}</option>
                      {approvers.map((a) => <option key={a.id} value={a.username}>{a.username}</option>)}
                    </select>
                    {approvers.length === 0 && <span className="block text-amber-700">{zh ? '当前没有可用审批人。' : 'No eligible approvers are available.'}</span>}
                  </label>
                  <button type="button" onClick={requestApproval} disabled={!approverUsername || !opReason.trim() || approvalStatus !== 'idle' || opLoading} className="w-full rounded-xl bg-cyan-800 px-4 py-2.5 font-bold text-white transition hover:bg-cyan-900 disabled:cursor-not-allowed disabled:opacity-40">{approvalStatus === 'sending' ? (zh ? '正在发送...' : 'Sending...') : (zh ? '发送审批验证码' : 'Request approval code')}</button>
                </>
              )}
              {approvalStatus === 'sent' && (
                <div className="space-y-2 rounded-xl border border-slate-100 bg-slate-50 p-3">
                  <label className="block font-semibold" htmlFor="execution-schedule-approval-code">{zh ? '输入 6 位审批验证码' : 'Enter the 6-digit approval code'}</label>
                  <div className="flex gap-2">
                    <input id="execution-schedule-approval-code" value={approvalCode} onChange={(e) => { setApprovalCode(e.target.value.replace(/\D/g, '').slice(0, 6)); setApprovalError(''); }} inputMode="numeric" maxLength={6} className="w-36 rounded-xl border border-slate-200 px-3 py-2 text-center font-mono tracking-[0.25em] outline-none focus:border-emerald-500" />
                    <button type="button" onClick={verifyApproval} disabled={approvalCode.length !== 6} className="rounded-xl bg-emerald-600 px-4 py-2 font-bold text-white hover:bg-emerald-700 disabled:opacity-40">{zh ? '验证' : 'Verify'}</button>
                  </div>
                </div>
              )}
              {approvalStatus === 'verified' && <div className="rounded-xl border border-emerald-100 bg-emerald-50 px-3 py-2 font-semibold text-emerald-800">{zh ? '审批验证通过。' : 'Approval verified.'}</div>}
              {approvalError && <div role="alert" className="rounded-xl bg-rose-50 px-3 py-2 text-rose-700">{approvalError}</div>}
            </div>
            <div className="shrink-0 flex flex-wrap justify-end gap-2 border-t border-slate-100 px-4 sm:px-6 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:py-4">
              <button type="button" onClick={closePendingOp} disabled={approvalStatus === 'sending' || opLoading} className="rounded-xl border border-slate-200 px-4 py-2 font-semibold text-slate-600 hover:bg-slate-50 disabled:opacity-40">{zh ? '取消' : 'Cancel'}</button>
              <button type="button" onClick={executePendingOp} disabled={approvalStatus !== 'verified' || opLoading} className={`rounded-xl px-4 py-2 font-bold text-white disabled:cursor-not-allowed disabled:opacity-40 ${pendingOp.operation === 'DELETE' ? 'bg-rose-600 hover:bg-rose-700' : pendingOp.operation === 'ENABLE' ? 'bg-emerald-600 hover:bg-emerald-700' : 'bg-amber-600 hover:bg-amber-700'}`}>
                {opLoading ? (zh ? '正在处理...' : 'Working...') : pendingOp.operation === 'DELETE' ? (zh ? '确认删除' : 'Confirm delete') : pendingOp.operation === 'ENABLE' ? (zh ? '确认启用' : 'Confirm enable') : (zh ? '确认停用' : 'Confirm disable')}
              </button>
            </div>
          </div>
        </div>
      )}

      <ScheduleDetail zh={zh} open={showScheduleDetail} schedule={selectedSchedule} onClose={() => { setSelectedSchedule(null); setShowScheduleDetail(false); }} onToggleEnabled={(sch) => { void startScheduleOperation(Number(sch.enabled) ? 'DISABLE' : 'ENABLE', sch.job_id || sch.id); setSelectedSchedule((p) => p ? { ...p, enabled: p.enabled ? 0 : 1 } : null); }} onDelete={(id) => { void startScheduleOperation('DELETE', id); setShowScheduleDetail(false); }} onScheduleUpdate={setSelectedSchedule} />
      <ExecutionDetail
        zh={zh} open={isDetailModalOpen} selectedLog={selectedLog} logDetailLoading={logDetailLoading}
        onClose={() => { backupDetailCtrlRef.current?.abort(); backupDetailCtrlRef.current = null; selectedLogReqIdRef.current += 1; setIsDetailModalOpen(false); }}
        inspectionDetail={inspectionDetail} selectedInspDeviceId={selectedInspDeviceId} setSelectedInspDeviceId={setSelectedInspDeviceId}
        collapsedCmds={collapsedCmds} toggleCmdCollapse={(c) => setCollapsedCmds((p) => ({ ...p, [c]: !p[c] }))}
        expandAllCmds={(cmds) => setCollapsedCmds(Object.fromEntries(cmds.map((c) => [c, false])))}
        collapseAllCmds={(cmds) => setCollapsedCmds(Object.fromEntries(cmds.map((c) => [c, true])))}
        inspParseResults={inspParseResults} inspCopiedKey={inspCopiedKey} inspDetailTab={inspDetailTab} setInspDetailTab={setInspDetailTab}
        inspParseViewMode={inspParseViewMode} setInspParseViewMode={setInspParseViewMode} trendData={trendData} trendLoading={trendLoading} setTrendData={setTrendData}
        onParseCmd={handleParseInspCmd} onCopyText={copyInspText} onFetchTrend={fetchTrend} setCollapsedCmds={setCollapsedCmds} setInspParseResults={setInspParseResults}
        pbDetail={pbDetail} pbDevices={pbDevices} pbApprovals={pbApprovals} pbApprovalsLoading={pbApprovalsLoading} pbApprovalActionId={pbApprovalActionId} pbApprovalError={pbApprovalError}
        onPlaybookApproval={handlePlaybookApproval} selectedPbDevice={selectedPbDevice} pbDeviceDetail={pbDeviceDetail} onSelectPbDevice={handleSelectPbDevice}
        backupRunDetail={backupRunDetail} backupRunError={backupRunError} backupDevicePage={backupDevicePage} backupDeviceStatusFilter={backupDeviceStatusFilter}
        onBackupDevicePageChange={(p) => { if (selectedLog?.source === 'config_backup') { setBackupDevicePage(p); void loadBackupRunDetails(selectedLog, p, backupDeviceStatusFilter); } }}
        onBackupDeviceStatusFilterChange={(st) => { if (selectedLog?.source === 'config_backup') { setBackupDeviceStatusFilter(st); setBackupDevicePage(1); void loadBackupRunDetails(selectedLog, 1, st); } }}
        onRetryBackupRunDetails={() => { if (selectedLog?.source === 'config_backup') void loadBackupRunDetails(selectedLog, backupDevicePage, backupDeviceStatusFilter); }}
        devices={devices}
      />
      <CandidateModal zh={zh} open={targets.candidateModalOpen} candidates={targets.candidateList} onClose={() => { targets.setCandidateModalOpen(false); targets.setCandidateList([]); }} onToggle={targets.toggleCandidateSelected} onToggleAll={targets.toggleAllCandidates} onConfirm={targets.confirmAddCandidates} />
    </div>
  );
};

export default ExecutionScheduleCoordinator;
