import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, Copy, Eye, Plus, RefreshCw, Search, Trash2, Wrench } from 'lucide-react';
import { useLocation } from 'react-router-dom';
import DateTimePicker from '../components/DateTimePicker';
import PageHero from '../components/PageHero';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../components/ui/ActionIconButton';
import { CrudModal } from '../components/ui/CrudModal';
import { FormSection } from '../components/ui/FormLayout';
import { SelectField, TextField } from '../components/ui/FormField';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import Pagination from '../components/Pagination';
import { ListSearchInput, ListToolbar } from '../components/ui/TableListControls';
import { TableExportMenu, type TableExportData } from '../components/ui/TableExportMenu';
import { VirtualDataTable, type VirtualColumnDef } from '../components/ui/VirtualDataTable';
import { useIsMobile } from '../hooks/useIsMobile';
import type {
  AlertMaintenanceCondition,
  AlertMaintenanceConditionField,
  AlertMaintenanceConditionLogic,
  AlertMaintenanceConditionOperator,
  AlertMaintenanceSuppressedAlertsResponse,
  AlertMaintenanceWindow,
  Device,
  User,
} from '../types';
import { ApiError, authHeaders } from '../api/http';
import {
  cancelAlertMaintenanceWindow,
  createAlertMaintenanceWindow,
  deleteAlertMaintenanceWindow,
  listAlertMaintenanceSuppressedAlerts,
  listAlertMaintenanceWindows,
} from './alertMaintenanceApi';
import {
  alertPanelClass,
  alertPrimaryButtonClass,
  ALERT_SEVERITY_OPTIONS,
  AlertPageCommonProps,
  buildEmptyMaintenanceCondition,
  buildDefaultMaintenanceForm,
  formatTs,
  maintenanceBadgeClass,
  maintenanceStatusLabel,
  MaintenanceFormState,
  severityLabel,
} from './alertManagementShared';
import { fetchAllPaginatedItems } from '../utils/pagination';

type RuntimeFilter = 'all' | AlertMaintenanceWindow['runtime_status'];
type MaintenanceLoadIssue = 'auth' | 'permission' | 'request';

const CONDITION_LOGIC_OPTIONS: Array<{ value: AlertMaintenanceConditionLogic; zh: string; en: string }> = [
  { value: 'all', zh: '满足全部', en: 'Match All' },
  { value: 'any', zh: '满足任意', en: 'Match Any' },
  { value: 'none', zh: '都不满足', en: 'Match None' },
];

const CONDITION_OPERATOR_OPTIONS: Array<{ value: AlertMaintenanceConditionOperator; zh: string; en: string }> = [
  { value: 'contains', zh: '包含', en: 'Contains' },
  { value: 'equals', zh: '等于', en: 'Equals' },
  { value: 'not_contains', zh: '不包含', en: 'Does Not Contain' },
  { value: 'not_equals', zh: '不等于', en: 'Not Equal' },
  { value: 'regex', zh: '正则表达式', en: 'Regex' },
];

const FIELD_META: Record<AlertMaintenanceConditionField, { zh: string; en: string; phZh: string; phEn: string }> = {
  alert_description: { zh: '告警描述', en: 'Alert Description', phZh: '例如 Interface Down / CPU High', phEn: 'Example: Interface Down / CPU High' },
  alert_ip: { zh: '告警IP', en: 'Alert IP', phZh: '例如 10.0.0.5', phEn: 'Example: 10.0.0.5' },
  alert_level: { zh: '告警等级', en: 'Alert Level', phZh: '例如 critical / major / warning', phEn: 'Example: critical / major / warning' },
};

const maintenanceIssueForError = (error: unknown): MaintenanceLoadIssue =>
  error instanceof ApiError && error.status === 401 ? 'auth' : error instanceof ApiError && error.status === 403 ? 'permission' : 'request';

const maintenanceErrorMessage = (error: unknown, language: string, action: 'load' | 'create' | 'cancel' | 'delete') => {
  const zh = language === 'zh';
  if (error instanceof ApiError && error.status === 401) return zh ? '登录状态已失效，请重新登录后重试。' : 'Your session expired. Sign in again and retry.';
  if (error instanceof ApiError && error.status === 403) {
    return action === 'load'
      ? (zh ? '你没有权限查看维护期。' : 'You do not have permission to view maintenance windows.')
      : (zh ? '你没有权限执行此维护期操作。' : 'You do not have permission to perform this maintenance action.');
  }
  if (error instanceof Error && error.message) return error.message;
  const fallback = {
    zh: { load: '加载维护期失败', create: '创建维护期失败', cancel: '取消维护期失败', delete: '删除维护期失败' },
    en: { load: 'Failed to load maintenance windows', create: 'Failed to create maintenance window', cancel: 'Failed to cancel maintenance window', delete: 'Failed to delete maintenance window' },
  };
  return fallback[zh ? 'zh' : 'en'][action];
};

const normalizeConditions = (source?: AlertMaintenanceCondition[] | null) => {
  const items = (source || []) .filter((i): i is AlertMaintenanceCondition => Boolean(i?.field && i?.operator))
    .map((i) => ({ field: i.field, operator: i.operator, value: i.value || '' }));
  return items.length ? items : [buildEmptyMaintenanceCondition()];
};

const AlertMaintenanceTab: React.FC<AlertPageCommonProps> = ({ language, currentUsername, currentRole, showToast }) => {
  const canManage = currentRole === 'Administrator' || currentRole === 'Operator';
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const L = <T,>(z: T, e: T): T => (zh ? z : e);
  const location = useLocation();
  const [devices, setDevices] = useState<Device[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [windows, setWindows] = useState<AlertMaintenanceWindow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadIssue, setLoadIssue] = useState<MaintenanceLoadIssue | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [searchQuery, setSearchQuery] = useState('');
  const [draftSearch, setDraftSearch] = useState('');
  const listRequest = useRef<AbortController | null>(null);
  useEffect(() => {
    if (draftSearch === searchQuery) return;
    const timer = window.setTimeout(() => { setPage(1); setSearchQuery(draftSearch); }, 250);
    return () => window.clearTimeout(timer);
  }, [draftSearch, searchQuery]);
  useEffect(() => () => listRequest.current?.abort(), []);
  const [statusFilter, setStatusFilter] = useState<RuntimeFilter>('all');
  const [showMaintenanceModal, setShowMaintenanceModal] = useState(false);
  const [showAssetPicker, setShowAssetPicker] = useState(false);
  const [assetSearchQuery, setAssetSearchQuery] = useState('');
  const [assetSearchResults, setAssetSearchResults] = useState<Device[]>([]);
  const [assetSearchLoading, setAssetSearchLoading] = useState(false);
  const [assetPickerSelection, setAssetPickerSelection] = useState<string[]>([]);
  const [maintenanceSubmitting, setMaintenanceSubmitting] = useState(false);
  const [maintenanceForm, setMaintenanceForm] = useState<MaintenanceFormState>(buildDefaultMaintenanceForm(null));
  const [maintenanceCancelingId, setMaintenanceCancelingId] = useState<string | null>(null);
  const [selectedWindowId, setSelectedWindowId] = useState<string | null>(null);
  const [suppressedData, setSuppressedData] = useState<AlertMaintenanceSuppressedAlertsResponse | null>(null);
  const [suppressedLoading, setSuppressedLoading] = useState(false);
  const [suppressedError, setSuppressedError] = useState<string | null>(null);
  const queriedIps = useRef<Set<string>>(new Set());
  const selectedWindow = useMemo(() => windows.find((w) => w.id === selectedWindowId) || null, [selectedWindowId, windows]);
  const suppressedSequence = useRef(0);
  const loadSuppressedAlerts = async (windowId: string) => {
    const seq = ++suppressedSequence.current;
    setSuppressedData(null);
    setSuppressedLoading(true);
    setSuppressedError(null);
    try {
      const data = await listAlertMaintenanceSuppressedAlerts(windowId, 50);
      if (seq === suppressedSequence.current) setSuppressedData(data);
    } catch (error) {
      if (seq !== suppressedSequence.current) return;
      setSuppressedData(null);
      setSuppressedError(error instanceof Error && error.message ? error.message : L('加载被屏蔽告警失败', 'Failed to load suppressed alerts'));
    } finally {
      if (seq === suppressedSequence.current) setSuppressedLoading(false);
    }
  };
  useEffect(() => {
    if (!selectedWindowId) {
      setSuppressedData(null);
      setSuppressedError(null);
      return;
    }
    void loadSuppressedAlerts(selectedWindowId);
    return () => { suppressedSequence.current += 1; };
  }, [selectedWindowId]);
  const assetByIp = useMemo(() => new Map(devices.filter((d) => Boolean(d.ip_address)).map((d) => [d.ip_address, d])), [devices]);
  const selectedAssets = useMemo(() => maintenanceForm.target_ips.map((ip) => assetByIp.get(ip)).filter(Boolean) as Device[], [assetByIp, maintenanceForm.target_ips]);
  const pickerSelectedAssets = useMemo(() => assetPickerSelection.map((ip) => assetByIp.get(ip)).filter(Boolean) as Device[], [assetByIp, assetPickerSelection]);
  const fieldLabel = (f: AlertMaintenanceConditionField) => (FIELD_META[f] ? L(FIELD_META[f].zh, FIELD_META[f].en) : f);
  const logicLabel = (logic?: AlertMaintenanceConditionLogic) => {
    const opt = CONDITION_LOGIC_OPTIONS.find((o) => o.value === logic);
    return opt ? L(opt.zh, opt.en) : L('满足全部', 'Match All');
  };
  const condSummary = (c: AlertMaintenanceCondition) => {
    const op = CONDITION_OPERATOR_OPTIONS.find((o) => o.value === c.operator);
    return `${fieldLabel(c.field)} ${op ? L(op.zh, op.en) : c.operator} ${c.value || '--'}`;
  };
  const mergeDeviceCache = (items: Device[]) => {
    if (!items.length) return;
    setDevices((prev) => {
      const merged = new Map(prev.map((d) => [d.ip_address || d.id, d]));
      items.forEach((d) => merged.set(d.ip_address || d.id, d));
      return Array.from(merged.values());
    });
  };
  const fetchLightDevices = async (search: string, pageSizeVal = 20): Promise<Device[]> => {
    const params = new URLSearchParams({ mode: 'light', page: '1', page_size: String(pageSizeVal), sort_key: 'hostname', sort_direction: 'asc', search });
    const resp = await fetch(`/api/devices?${params.toString()}`, { headers: authHeaders() });
    if (!resp.ok) throw new Error('Failed to load devices');
    const data = await resp.json();
    return Array.isArray(data) ? data : (Array.isArray(data.items) ? data.items : []);
  };
  const ensureDevicesLoaded = async (targetIps: string[]) => {
    const missing = targetIps.filter((ip) => ip && !assetByIp.has(ip) && !queriedIps.current.has(ip));
    if (!missing.length) return;
    missing.forEach((ip) => queriedIps.current.add(ip));
    await Promise.all(missing.map((ip) => fetchLightDevices(ip, 20).then(mergeDeviceCache).catch(() => {})));
  };
  const loadMaintenanceWindows = async () => {
    listRequest.current?.abort();
    const controller = new AbortController();
    listRequest.current = controller;
    setLoading(true);
    try {
      const params = new URLSearchParams({ page: String(page), page_size: String(pageSize), status: statusFilter, search: searchQuery });
      const data = await listAlertMaintenanceWindows(params, controller.signal);
      if (controller.signal.aborted) return;
      const items = data.items || [];
      setWindows(items);
      setTotal(data.total && data.total > 0 ? data.total : items.length);
      setLoadIssue(null);
      if (selectedWindowId && !items.some((i) => i.id === selectedWindowId)) setSelectedWindowId(null);
    } catch (error) {
      if (controller.signal.aborted) return;
      setWindows([]); setTotal(0); setSelectedWindowId(null);
      console.error(error);
      setLoadIssue(maintenanceIssueForError(error));
      showToast(maintenanceErrorMessage(error, language, 'load'), 'error');
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  };
  useEffect(() => { if (!canManage) return; fetch('/api/users', { headers: authHeaders() }).then((r) => (r.ok ? r.json() : [])).then(setUsers).catch(() => {}); }, [canManage]);
  useEffect(() => { void loadMaintenanceWindows(); }, [page, pageSize, searchQuery, statusFilter]);
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    if (!canManage || params.get('open') !== '1') return;
    const next = buildDefaultMaintenanceForm(null);
    next.name = params.get('name') || next.name;
    const targetIp = params.get('target_ip') || '';
    const titlePattern = params.get('title_pattern') || '';
    const messagePattern = params.get('message_pattern') || '';
    if (targetIp && !titlePattern && !messagePattern) {
      next.selection_mode = 'resources'; next.target_ips = [targetIp]; next.target_ip = targetIp;
    } else {
      next.selection_mode = 'conditions'; next.condition_logic = 'all';
      next.match_conditions = normalizeConditions([
        titlePattern ? { field: 'alert_description', operator: 'contains', value: titlePattern } : null,
        messagePattern ? { field: 'alert_description', operator: 'contains', value: messagePattern } : null,
        targetIp ? { field: 'alert_ip', operator: 'equals', value: targetIp } : null,
      ].filter(Boolean) as AlertMaintenanceCondition[]);
    }
    setMaintenanceForm(next);
    setShowMaintenanceModal(true);
  }, [location.search, canManage]);
  useEffect(() => {
    if (!showAssetPicker || !assetSearchQuery.trim()) {
      setAssetSearchResults([]); setAssetSearchLoading(false); return;
    }
    let active = true;
    setAssetSearchLoading(true);
    const timer = window.setTimeout(() => {
      fetchLightDevices(assetSearchQuery.trim(), 50) .then((items) => { if (active) { setAssetSearchResults(items); mergeDeviceCache(items); } })
        .catch(() => { if (active) { setAssetSearchResults([]); showToast(L('搜索资产失败', 'Failed to search devices'), 'error'); } })
        .finally(() => { if (active) setAssetSearchLoading(false); });
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [assetSearchQuery, showAssetPicker]);
  useEffect(() => { void ensureDevicesLoaded(maintenanceForm.target_ips); }, [maintenanceForm.target_ips]);
  useEffect(() => { void ensureDevicesLoaded(windows.flatMap((w) => w.target_ips || (w.target_ip ? [w.target_ip] : []))); }, [windows]);
  const updateField = <K extends keyof MaintenanceFormState>(key: K, value: MaintenanceFormState[K]) => setMaintenanceForm((prev) => ({ ...prev, [key]: value }));
  const applySelectedAssets = (targetIps: string[]) => {
    const unique = Array.from(new Set(targetIps.map((ip) => ip.trim()).filter(Boolean)));
    setMaintenanceForm((prev) => ({ ...prev, target_ips: unique, target_ip: unique[0] || '' }));
  };
  const handleCreateMaintenance = async () => {
    const activeConditions = maintenanceForm.match_conditions.filter((i) => i.value.trim());
    if (maintenanceForm.selection_mode === 'resources' && !maintenanceForm.target_ips.length) {
      showToast(L('请至少选择一个资源对象', 'Select at least one resource object'), 'error'); return;
    }
    if (maintenanceForm.selection_mode === 'conditions' && !activeConditions.length) {
      showToast(L('请至少填写一个条件定义', 'Add at least one condition'), 'error'); return;
    }
    setMaintenanceSubmitting(true);
    try {
      const toIso = (v: string) => { const d = new Date(v); return Number.isNaN(d.getTime()) ? v : d.toISOString(); };
      await createAlertMaintenanceWindow({
        ...maintenanceForm,
        target_ip: maintenanceForm.target_ips[0] || '',
        starts_at: toIso(maintenanceForm.starts_at),
        ends_at: toIso(maintenanceForm.ends_at),
        created_by: currentUsername,
      });
      showToast(L('维护窗已创建', 'Maintenance window created'), 'success');
      setShowMaintenanceModal(false);
      setPage(1);
      await loadMaintenanceWindows();
    } catch (error) {
      showToast(maintenanceErrorMessage(error, language, 'create'), 'error');
    } finally {
      setMaintenanceSubmitting(false);
    }
  };
  const handleWindowAction = async (windowId: string, action: 'cancel' | 'delete') => {
    if (!canManage) return;
    setMaintenanceCancelingId(windowId);
    try {
      if (action === 'cancel') {
        await cancelAlertMaintenanceWindow(windowId, currentUsername);
        showToast(L('维护窗已取消', 'Maintenance window cancelled'), 'success');
      } else {
        await deleteAlertMaintenanceWindow(windowId, currentUsername);
        showToast(L('维护窗已删除', 'Maintenance window deleted'), 'success');
        setSelectedWindowId((prev) => (prev === windowId ? null : prev));
      }
      await loadMaintenanceWindows();
    } catch (error) {
      showToast(maintenanceErrorMessage(error, language, action), 'error');
    } finally {
      setMaintenanceCancelingId(null);
    }
  };
  const handleCopyWindow = (win: AlertMaintenanceWindow) => {
    const next = buildDefaultMaintenanceForm(null);
    next.name = L(`${win.name} 副本`, `${win.name} Copy`);
    next.selection_mode = win.selection_mode || 'resources';
    next.condition_logic = win.condition_logic || 'all';
    next.target_ips = win.target_ips || (win.target_ip ? [win.target_ip] : []);
    next.target_ip = next.target_ips[0] || win.target_ip || '';
    next.match_conditions = normalizeConditions(win.match_conditions);
    next.reason = win.reason || '';
    next.notify_user_ids = win.notify_user_ids || [];
    setMaintenanceForm(next);
    setSelectedWindowId(null);
    setShowMaintenanceModal(true);
    showToast(L('已打开复制维护期窗口', 'Opened duplicated maintenance window'), 'success');
  };
  const exportAllMaintenanceWindows = async (): Promise<TableExportData> => {
    const items = await fetchAllPaginatedItems<AlertMaintenanceWindow>(
      '/api/alerts/maintenance-windows',
      new URLSearchParams({ status: statusFilter, search: searchQuery }),
      100,
    );
    return {
      headers: L(['维护名称', '原因', '作用范围', '开始时间', '结束时间', '状态', '已屏蔽告警', '创建人'], ['Name', 'Reason', 'Scope', 'Start Time', 'End Time', 'Status', 'Suppressed Alerts', 'Created By']),
      rows: items.map((win) => {
        const targets = win.target_ips || (win.target_ip ? [win.target_ip] : []);
        const scope = (win.selection_mode || 'resources') === 'resources'
          ? [targets[0] || '--', assetByIp.get(targets[0] || '')?.hostname || (targets.length > 1 ? `+${targets.length - 1}` : '--')].filter(Boolean).join(' — ')
          : (() => {
              const conds = (win.match_conditions || []).filter((i) => i.value.trim());
              return [logicLabel(win.condition_logic), conds[0] ? condSummary(conds[0]) : '--', conds.length > 1 ? `+${conds.length - 1}` : ''].filter(Boolean).join(' — ');
            })();
        return [win.name || '', win.reason || L('未填写原因', 'No reason'), scope, formatTs(win.starts_at), formatTs(win.ends_at), maintenanceStatusLabel(win.runtime_status, language), String(win.suppressed_count ?? 0), win.created_by || ''];
      }),
    };
  };
  const loadErrorText = loadIssue === 'auth'
    ? L('登录状态已失效，请重新登录后重试。', 'Your session expired. Sign in again and retry.')
    : loadIssue === 'permission'
      ? L('你没有权限查看维护期。', 'You do not have permission to view maintenance windows.')
      : loadIssue === 'request'
        ? L('加载维护期失败，请重试。', 'Unable to load maintenance windows. Retry.')
        : null;
  const columns = useMemo<VirtualColumnDef<AlertMaintenanceWindow>[]>(() => [
    {
      key: 'name', header: L('维护期', 'Window'), minWidth: 160,
      renderCell: (win) => (
        <button title={L(`查看维护窗 ${win.name}`, `View maintenance window ${win.name}`)} onClick={() => setSelectedWindowId(win.id)} className="group rounded text-left">
          <p className="max-w-[220px] truncate text-sm font-semibold text-[#164e63] group-hover:text-[var(--ui-accent)] dark:text-[var(--app-text)]">{win.name}</p>
        </button>
      ),
    },
    {
      key: 'scope', header: L('执行目标', 'Execution Target'), minWidth: 200,
      renderCell: (win) => {
        if ((win.selection_mode || 'resources') === 'resources') {
          const targets = win.target_ips || (win.target_ip ? [win.target_ip] : []);
          const first = targets[0] || '--';
          return (
            <div className="max-w-[240px]">
              <div className="break-words font-mono text-xs">{first}</div>
              <div className="mt-0.5 text-xs text-black/40">{assetByIp.get(first)?.hostname || (targets.length > 1 ? `+${targets.length - 1}` : '--')}</div>
            </div>
          );
        }
        const active = (win.match_conditions || []).filter((i) => i.value.trim());
        return (
          <div className="max-w-[240px] space-y-0.5">
            <div className="text-xs font-semibold text-[#164e63] dark:text-[var(--app-text)]">{logicLabel(win.condition_logic)}</div>
            <div className="line-clamp-1 text-xs text-black/45">{active[0] ? condSummary(active[0]) : '--'}{active.length > 1 ? ` +${active.length - 1}` : ''}</div>
          </div>
        );
      },
    },
    {
      key: 'window_time', header: L('维护时段', 'Schedule'), minWidth: 160,
      renderCell: (win) => (
        <div className="whitespace-nowrap text-xs tabular-nums text-[var(--ui-fg-muted)]">
          <div>{formatTs(win.starts_at)}</div>
          <div className="text-[11px] opacity-75">→ {formatTs(win.ends_at)}</div>
        </div>
      ),
    },
    {
      key: 'status', header: L('状态', 'Status'),
      renderCell: (win) => <span className={`inline-flex rounded-full px-2.5 py-0.5 text-[11px] font-bold uppercase ${maintenanceBadgeClass(win.runtime_status)}`}>{maintenanceStatusLabel(win.runtime_status, language)}</span>,
    },
    {
      key: 'suppressed_count', header: L('已屏蔽告警', 'Suppressed'),
      renderCell: (win) => {
        const count = win.suppressed_count ?? 0;
        return (
          <button
            type="button"
            onClick={() => setSelectedWindowId(win.id)}
            title={L('点击查看被该维护期屏蔽的告警', 'View alerts suppressed by this window')}
            className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-semibold tabular-nums transition-colors ${
              count > 0
                ? 'bg-amber-500/15 text-amber-700 hover:bg-amber-500/25 dark:text-amber-300'
                : 'bg-black/[0.04] text-[var(--ui-fg-muted)] hover:bg-black/[0.08] dark:bg-white/[0.06]'
            }`}
          >
            {count > 0 ? L(`${count} 条`, `${count}`) : '0'}
          </button>
        );
      },
    },
    {
      key: 'actions', header: L('操作', 'Actions'), isAction: true, align: 'right', width: 112,
      headerClassName: 'sticky right-0 z-[2] bg-slate-50 dark:bg-slate-800 shadow-[-1px_0_0_rgba(148,163,184,0.2)]',
      className: 'sticky right-0 z-[1] bg-white dark:bg-slate-900 shadow-[-1px_0_0_rgba(148,163,184,0.2)]',
      renderCell: (win) => (
        <ActionIconGroup label={L('维护窗操作', 'Maintenance window actions')}>
          <ActionIconButton icon={Eye} label={L(`查看维护窗 ${win.name}`, `View maintenance window ${win.name}`)} size="sm" onClick={() => setSelectedWindowId(win.id)} />
          <ActionIconButton disabled={!canManage} icon={Copy} label={L(`复制维护窗 ${win.name}`, `Copy maintenance window ${win.name}`)} size="sm" variant="accent" onClick={() => handleCopyWindow(win)} />
          <ActionIconButton icon={Trash2} label={L(`删除维护窗 ${win.name}`, `Delete maintenance window ${win.name}`)} size="sm" variant="danger" onClick={() => void handleWindowAction(win.id, 'delete')} disabled={!canManage || maintenanceCancelingId === win.id} />
        </ActionIconGroup>
      ),
    },
  ], [assetByIp, canManage, language, maintenanceCancelingId, zh]);
  return (
    <>
      <div className="flex-1 flex flex-col overflow-hidden min-h-0">
        <PageHero
          icon={Wrench}
          eyebrow={L('告警中心', 'Alerts')}
          title={L('维护期', 'Maintenance Windows')}
          actions={
            <button disabled={!canManage} onClick={() => { setMaintenanceForm(buildDefaultMaintenanceForm(null)); setAssetPickerSelection([]); setAssetSearchQuery(''); setAssetSearchResults([]); setShowMaintenanceModal(true); }} className={alertPrimaryButtonClass}>
              <Plus size={14} />{L('新建维护期', 'New Window')}
            </button>
          }
        />
        <div className="flex-1 flex flex-col overflow-hidden px-3 py-3 sm:px-6 sm:py-5 min-h-0">
          <div className={`${alertPanelClass} flex-1 min-h-0 flex flex-col overflow-hidden`}>
            <ListToolbar className="min-w-0 flex-wrap items-center gap-2 border-b border-black/5 px-3 py-3 sm:px-4">
              <ListSearchInput
                language={language} className="min-w-0 w-full flex-1 sm:min-w-[200px] sm:max-w-[300px]"
                aria-label={L('搜索维护期名称、资源 IP、描述、执行目标或创建人', 'Search maintenance window name, resource IP, description, execution target, or creator')}
                value={draftSearch} onChange={(e) => setDraftSearch(e.target.value)} onClear={() => { setPage(1); setDraftSearch(''); setSearchQuery(''); }}
                placeholder={L('搜索名称、IP、目标', 'Search name, IP, target')}
              />
              <select
                aria-label={L('按状态筛选维护期', 'Filter maintenance windows by status')} title={L('按状态筛选维护期', 'Filter maintenance windows by status')}
                value={statusFilter} onChange={(e) => { setPage(1); setStatusFilter(e.target.value as RuntimeFilter); }}
                className="h-9 min-w-0 flex-1 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 text-xs text-[var(--ui-fg)] outline-none sm:flex-none"
              >
                <option value="all">{L('全部状态', 'All Status')}</option>
                <option value="active">{L('生效中', 'Active')}</option>
                <option value="scheduled">{L('待生效', 'Scheduled')}</option>
                <option value="expired">{L('已过期', 'Expired')}</option>
                <option value="cancelled">{L('已取消', 'Cancelled')}</option>
              </select>
              <div className="ml-auto flex shrink-0 items-center gap-1.5">
                <TableExportMenu filename="alert-maintenance-windows" language={zh ? 'zh' : 'en'} disabled={loading || windows.length === 0} exportData={exportAllMaintenanceWindows} className="shrink-0" buttonSize="sm" buttonClassName="h-9 w-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)]" />
                <ActionIconButton icon={RefreshCw} label={L('刷新维护期列表', 'Refresh maintenance windows')} size="sm" iconClassName={loading ? 'animate-spin' : ''} className="h-9 w-9 shrink-0 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)]" onClick={() => void loadMaintenanceWindows()} />
              </div>
            </ListToolbar>
            {isMobile ? (
              <div className="flex flex-1 min-h-0 flex-col">
                <div className="flex-1 min-h-0 overflow-y-auto px-3 py-3">
                  {loading && windows.length === 0 ? (
                    <div className="px-4 py-12 text-center text-sm text-[var(--ui-fg-muted)]">{L('正在加载维护期...', 'Loading maintenance windows...')}</div>
                  ) : loadErrorText ? (
                    <div role="alert" className="flex flex-col items-center gap-2 px-4 py-10 text-center text-sm text-rose-700">
                      <span className="font-semibold">{loadErrorText}</span>
                      <button type="button" onClick={() => void loadMaintenanceWindows()} className="min-h-10 rounded-lg border border-rose-300 px-3 py-1.5 text-xs font-semibold hover:bg-rose-50">{L('重试', 'Retry')}</button>
                    </div>
                  ) : windows.length > 0 ? (
                    <MobileCardList>
                      {windows.map((win) => {
                        const targets = win.target_ips || (win.target_ip ? [win.target_ip] : []);
                        const activeConds = (win.match_conditions || []).filter((i) => i.value.trim());
                        const scopeText = (win.selection_mode || 'resources') === 'resources'
                          ? `${targets[0] || '--'}${assetByIp.get(targets[0] || '')?.hostname ? ` (${assetByIp.get(targets[0] || '')?.hostname})` : targets.length > 1 ? ` +${targets.length - 1}` : ''}`
                          : `${logicLabel(win.condition_logic)} · ${activeConds[0] ? condSummary(activeConds[0]) : '--'}${activeConds.length > 1 ? ` +${activeConds.length - 1}` : ''}`;
                        const suppressedCount = win.suppressed_count ?? 0;
                        return (
                          <MobileCard
                            key={win.id}
                            title={
                              <button type="button" onClick={() => setSelectedWindowId(win.id)} className="break-words text-left text-[#164e63] dark:text-[var(--app-text)]">
                                {win.name}
                              </button>
                            }
                            badge={<span className={`inline-flex whitespace-nowrap rounded-full px-2.5 py-0.5 text-[11px] font-bold uppercase ${maintenanceBadgeClass(win.runtime_status)}`}>{maintenanceStatusLabel(win.runtime_status, language)}</span>}
                            actions={
                              <>
                                <button type="button" onClick={() => setSelectedWindowId(win.id)} className="inline-flex min-h-10 flex-1 items-center justify-center gap-1.5 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 text-xs font-semibold text-[var(--ui-fg)]">
                                  <Eye size={14} />{L('查看', 'View')}
                                </button>
                                <button type="button" disabled={!canManage} onClick={() => handleCopyWindow(win)} className="inline-flex min-h-10 flex-1 items-center justify-center gap-1.5 rounded-lg border border-cyan-200 bg-cyan-50 px-3 text-xs font-semibold text-cyan-800 disabled:opacity-45">
                                  <Copy size={14} />{L('复制', 'Copy')}
                                </button>
                                <button type="button" disabled={!canManage || maintenanceCancelingId === win.id} onClick={() => void handleWindowAction(win.id, 'delete')} className="inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 text-xs font-semibold text-rose-700 disabled:opacity-45">
                                  <Trash2 size={14} />{L('删除', 'Delete')}
                                </button>
                              </>
                            }
                          >
                            <MobileCardField label={L('执行目标', 'Target')} value={scopeText} />
                            <MobileCardField label={L('开始时间', 'Start')} value={formatTs(win.starts_at)} />
                            <MobileCardField label={L('结束时间', 'End')} value={formatTs(win.ends_at)} />
                            <MobileCardField
                              label={L('已屏蔽告警', 'Suppressed')}
                              value={
                                <button type="button" onClick={() => setSelectedWindowId(win.id)} className="font-semibold text-amber-700 underline-offset-2 hover:underline dark:text-amber-300">
                                  {suppressedCount > 0 ? L(`${suppressedCount} 条`, `${suppressedCount}`) : '0'}
                                </button>
                              }
                            />
                          </MobileCard>
                        );
                      })}
                    </MobileCardList>
                  ) : (
                    <div className="px-4 py-12 text-center text-sm text-[var(--ui-fg-muted)]">{L('当前没有维护窗。', 'No maintenance windows found.')}</div>
                  )}
                </div>
                <div className="shrink-0 border-t border-[var(--ui-border)] px-3 pt-2.5 pb-[calc(0.625rem+var(--safe-bottom))]">
                  <Pagination currentPage={page} totalItems={total} itemsPerPage={pageSize} onItemsPerPageChange={(v) => { setPage(1); setPageSize(v); }} onPageChange={setPage} language={language} alwaysVisible compactWhenSinglePage />
                </div>
              </div>
            ) : (
            <div className="flex-1 min-h-0 overflow-hidden px-2 pb-2">
              <VirtualDataTable
                rows={windows}
                columns={columns}
                getRowKey={(win) => win.id}
                language={language}
                loading={loading}
                error={loadErrorText}
                onRetry={() => void loadMaintenanceWindows()}
                emptyTitle={L('当前没有维护窗。', 'No maintenance windows found.')}
                pagination={{currentPage: page, totalItems: total, itemsPerPage: pageSize, onItemsPerPageChange: (v) => { setPage(1); setPageSize(v); }, onPageChange: setPage,}}
              />
            </div>
            )}
          </div>
        </div>
      </div>
      {/* Create Maintenance Window Modal */}
      <CrudModal
        open={showMaintenanceModal}
        onClose={() => setShowMaintenanceModal(false)}
        title={L('新建维护期', 'New Maintenance Window')}
        language={language}
        size="xl"
        submitting={maintenanceSubmitting}
        submitLabel={maintenanceSubmitting ? L('创建中...', 'Creating...') : L('创建维护期', 'Create Window')}
        onSubmit={handleCreateMaintenance}
      >
        <div className="space-y-4">
          <FormSection title={L('维护期设置', 'Window Settings')} contentClassName="grid grid-cols-1 gap-4 md:grid-cols-2">
            <TextField label={L('维护名称', 'Window Name')} value={maintenanceForm.name} onChange={(v) => updateField('name', v)} />
            <div className="text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]">
              <span>{L('覆盖方式', 'Targeting Mode')}</span>
              <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-2">
                {([
                  { mode: 'conditions' as const, zh: '条件定义', en: 'Condition Rules', descZh: '按多行条件定义匹配范围', descEn: 'Build the scope with multiple condition rows' },
                  { mode: 'resources' as const, zh: '资源对象', en: 'Resource Objects', descZh: '按资源勾选多个设备', descEn: 'Select multiple devices by checkbox' },
                ]).map((opt) => (
                  <button
                    key={opt.mode} type="button" aria-pressed={maintenanceForm.selection_mode === opt.mode}
                    onClick={() => setMaintenanceForm((p) => ({ ...p, selection_mode: opt.mode, target_ip: opt.mode === 'resources' ? (p.target_ips[0] || p.target_ip) : p.target_ip }))}
                    className={`rounded-lg border px-3 py-2.5 text-left transition-colors ${maintenanceForm.selection_mode === opt.mode ? 'border-[var(--ui-accent)] bg-[var(--ui-accent-subtle)] text-[var(--ui-accent)]' : 'border-[var(--ui-border)] bg-[var(--ui-surface)] text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface-muted)]'}`}
                  >
                    <span className="block text-sm font-semibold">{L(opt.zh, opt.en)}</span>
                    <span className="mt-1 block text-xs font-normal text-[var(--ui-fg-muted)]">{L(opt.descZh, opt.descEn)}</span>
                  </button>
                ))}
              </div>
            </div>
          </FormSection>
          {maintenanceForm.selection_mode === 'conditions' ? (
            <FormSection title={L('条件定义', 'Condition Rules')}>
              <div className="mb-3 flex flex-wrap items-end gap-3">
                <SelectField
                  label={L('组合逻辑', 'Condition Logic')} value={maintenanceForm.condition_logic}
                  onChange={(v) => updateField('condition_logic', v as AlertMaintenanceConditionLogic)}
                  options={CONDITION_LOGIC_OPTIONS.map((o) => ({ value: o.value, label: L(o.zh, o.en) }))}
                  language={zh ? 'zh' : 'en'} hidePlaceholder className="min-w-0 w-full sm:min-w-[180px] sm:w-auto"
                />
                <ActionButton icon={Plus} variant="default" onClick={() => setMaintenanceForm((p) => ({ ...p, match_conditions: [...p.match_conditions, buildEmptyMaintenanceCondition()] }))}>
                  {L('添加条件', 'Add Condition')}
                </ActionButton>
              </div>
              <div className="overflow-hidden rounded-lg border border-[var(--ui-border)]">
                {maintenanceForm.match_conditions.map((condition, index) => (
                  <div key={`${condition.field}-${index}`} className="grid grid-cols-1 gap-3 border-b border-[var(--ui-border)] p-3 last:border-b-0 lg:grid-cols-[minmax(150px,1fr)_minmax(150px,1fr)_minmax(200px,1.5fr)_auto] lg:items-end">
                    <SelectField
                      label={L('字段', 'Field')} value={condition.field}
                      onChange={(v) => setMaintenanceForm((p) => ({ ...p, match_conditions: p.match_conditions.map((c, i) => (i === index ? { ...c, field: v as AlertMaintenanceConditionField } : c)) }))}
                      options={(['alert_description', 'alert_ip', 'alert_level'] as const).map((f) => ({ value: f, label: fieldLabel(f) }))}
                      language={zh ? 'zh' : 'en'} hidePlaceholder
                    />
                    <SelectField
                      label={L('运算符', 'Operator')} value={condition.operator}
                      onChange={(v) => setMaintenanceForm((p) => ({ ...p, match_conditions: p.match_conditions.map((c, i) => (i === index ? { ...c, operator: v as AlertMaintenanceConditionOperator } : c)) }))}
                      options={CONDITION_OPERATOR_OPTIONS.map((o) => ({ value: o.value, label: L(o.zh, o.en) }))}
                      language={zh ? 'zh' : 'en'} hidePlaceholder
                    />
                    {condition.field === 'alert_level' ? (
                      <SelectField
                        label={L('匹配值', 'Value')} value={condition.value}
                        onChange={(v) => setMaintenanceForm((p) => ({ ...p, match_conditions: p.match_conditions.map((c, i) => (i === index ? { ...c, value: v } : c)) }))}
                        options={ALERT_SEVERITY_OPTIONS.map((s) => ({ value: s, label: severityLabel(s, language) }))}
                        language={zh ? 'zh' : 'en'} placeholder={L('选择告警等级', 'Select Severity')}
                      />
                    ) : (
                      <TextField
                        label={L('匹配值', 'Value')} value={condition.value}
                        onChange={(v) => setMaintenanceForm((p) => ({ ...p, match_conditions: p.match_conditions.map((c, i) => (i === index ? { ...c, value: v } : c)) }))}
                        placeholder={FIELD_META[condition.field] ? L(FIELD_META[condition.field].phZh, FIELD_META[condition.field].phEn) : ''}
                      />
                    )}
                    <ActionIconButton
                      type="button" icon={Trash2} label={L('删除当前条件', 'Remove condition')} variant="danger" className="lg:mb-0.5"
                      onClick={() => setMaintenanceForm((p) => {
                        const next = p.match_conditions.filter((_, i) => i !== index);
                        return { ...p, match_conditions: next.length ? next : [buildEmptyMaintenanceCondition()] };
                      })}
                    />
                  </div>
                ))}
              </div>
            </FormSection>
          ) : (
            <FormSection title={L('资源对象', 'Resource Objects')}>
              <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
                <span className="text-sm text-[var(--ui-fg-muted)]">{L(`已关联 ${selectedAssets.length} 个资源对象`, `${selectedAssets.length} resources selected`)}</span>
                <ActionButton icon={Search} variant="default" onClick={() => { setAssetPickerSelection(maintenanceForm.target_ips); setAssetSearchQuery(''); setAssetSearchResults([]); setShowAssetPicker(true); }}>
                  {L('关联资源', 'Link Resources')}
                </ActionButton>
              </div>
              {selectedAssets.length ? (
                <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                  {selectedAssets.map((device) => (
                    <div key={device.id} className="min-w-0 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2.5">
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <p className="truncate text-sm font-semibold text-[var(--ui-fg)]">{device.hostname || L('未命名资产', 'Unnamed Asset')}</p>
                          <p className="mt-1 break-all font-mono text-xs text-[var(--ui-fg-muted)]">{device.ip_address}</p>
                        </div>
                        <ActionIconButton type="button" icon={Trash2} label={L(`移除 ${device.hostname || device.ip_address}`, `Remove ${device.hostname || device.ip_address}`)} variant="danger" size="sm" onClick={() => applySelectedAssets(maintenanceForm.target_ips.filter((ip) => ip !== device.ip_address))} />
                      </div>
                      <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-[var(--ui-fg-muted)]">
                        <span>{`SN ${device.sn || '--'}`}</span>
                        <span>{L(`站点 ${device.site || '未分组'}`, `Site ${device.site || 'Unassigned'}`)}</span>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-sm text-[var(--ui-fg-muted)]">{L('尚未选择资源对象。', 'No resource objects selected yet.')}</p>
              )}
            </FormSection>
          )}
          <FormSection title={L('维护时段', 'Schedule')} contentClassName="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="min-w-0 text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]">
              <span>{L('开始时间', 'Start Time')}</span>
              <DateTimePicker value={maintenanceForm.starts_at} onChange={(v) => updateField('starts_at', v)} language={language} className="mt-1" />
            </div>
            <div className="min-w-0 text-[var(--ui-text-label)] font-medium text-[var(--ui-fg-muted)]">
              <span>{L('结束时间', 'End Time')}</span>
              <DateTimePicker value={maintenanceForm.ends_at} onChange={(v) => updateField('ends_at', v)} language={language} className="mt-1" />
            </div>
          </FormSection>
          <FormSection title={L('维护原因', 'Reason')}>
            <TextField label={L('原因说明', 'Reason details')} value={maintenanceForm.reason} onChange={(v) => updateField('reason', v)} multiline rows={3} controlClassName="min-h-[96px] resize-y" />
          </FormSection>
          <FormSection title={L('通知联系人', 'Notify Contacts')} description={L(`已选 ${maintenanceForm.notify_user_ids.length} 人`, `${maintenanceForm.notify_user_ids.length} selected`)}>
            <div className="grid max-h-[200px] grid-cols-1 gap-2 overflow-auto md:grid-cols-2">
              {users.map((user) => {
                const uid = String(user.id);
                const checked = maintenanceForm.notify_user_ids.includes(uid);
                return (
                  <label key={uid} className="flex cursor-pointer items-center gap-3 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-sm text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface-muted)]">
                    <input type="checkbox" checked={checked} onChange={(e) => updateField('notify_user_ids', e.target.checked ? [...maintenanceForm.notify_user_ids, uid] : maintenanceForm.notify_user_ids.filter((id) => id !== uid))} className="accent-[var(--ui-accent)]" />
                    <span>{user.username}</span>
                  </label>
                );
              })}
            </div>
          </FormSection>
        </div>
      </CrudModal>
      {/* Asset Picker Modal */}
      <CrudModal
        open={showAssetPicker}
        onClose={() => { setShowAssetPicker(false); setAssetSearchQuery(''); setAssetSearchResults([]); }}
        title={L('关联资源', 'Link Resources')}
        language={language}
        size="lg"
        submitLabel={L('确认关联', 'Confirm Selection')}
        onSubmit={() => {
          applySelectedAssets(assetPickerSelection);
          setShowAssetPicker(false); setAssetSearchQuery(''); setAssetSearchResults([]);
          showToast(L('资源对象已更新', 'Resource objects updated'), 'success');
        }}
      >
        <div className="space-y-4">
          <ListSearchInput
            language={language} className="w-full" autoFocus
            aria-label={L('搜索设备名称、序列号或管理 IP', 'Search device name, serial number, or management IP')}
            value={assetSearchQuery} onChange={(e) => setAssetSearchQuery(e.target.value)}
            placeholder={L('输入设备名称、SN 或管理 IP', 'Search by device name, serial number, or management IP')}
          />
          <div className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-3 flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm font-semibold text-[var(--ui-fg)]">{L(`已选资源 ${assetPickerSelection.length} 个`, `${assetPickerSelection.length} resources selected`)}</p>
            {pickerSelectedAssets.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {pickerSelectedAssets.map((d) => <span key={d.id} className="inline-flex items-center rounded-full border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-1 text-xs font-semibold text-[var(--ui-fg-muted)]">{d.hostname || d.ip_address}</span>)}
              </div>
            )}
          </div>
          <div className="overflow-hidden rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)]">
            {!assetSearchQuery.trim() ? (
              <div className="px-5 py-10 text-center text-sm text-[var(--ui-fg-muted)]">{L('输入关键字后开始搜索设备。', 'Enter a keyword to search devices.')}</div>
            ) : assetSearchLoading ? (
              <div role="status" className="px-5 py-10 text-center text-sm text-[var(--ui-fg-muted)]">{L('正在搜索资产...', 'Searching devices...')}</div>
            ) : assetSearchResults.length > 0 ? (
              <div className="max-h-[420px] overflow-auto p-2">
                {assetSearchResults.map((device) => {
                  const checked = assetPickerSelection.includes(device.ip_address);
                  return (
                    <label key={device.id} className={`flex cursor-pointer items-start gap-3 border-b border-[var(--ui-border)] px-3 py-2.5 last:border-b-0 ${checked ? 'bg-[var(--ui-accent-subtle)]' : 'hover:bg-[var(--ui-surface-muted)]'}`}>
                      <input type="checkbox" checked={checked} onChange={() => setAssetPickerSelection((p) => (p.includes(device.ip_address) ? p.filter((x) => x !== device.ip_address) : [...p, device.ip_address]))} className="mt-1 accent-[var(--ui-accent)]" />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0">
                            <p className="truncate text-sm font-semibold text-[var(--ui-fg)]">{device.hostname || L('未命名资产', 'Unnamed Asset')}</p>
                            <p className="mt-1 break-all font-mono text-xs text-[var(--ui-fg-muted)]">{device.ip_address}</p>
                          </div>
                          {checked && <Check size={16} className="text-[var(--ui-accent)]" />}
                        </div>
                        <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-[var(--ui-fg-muted)]">
                          <span>{`SN ${device.sn || '--'}`}</span>
                          <span>{L(`站点 ${device.site || '未分组'}`, `Site ${device.site || 'Unassigned'}`)}</span>
                          <span>{L(`平台 ${device.platform || '--'}`, `Platform ${device.platform || '--'}`)}</span>
                        </div>
                      </div>
                    </label>
                  );
                })}
              </div>
            ) : (
              <div className="px-5 py-10 text-center text-sm text-[var(--ui-fg-muted)]">{L('没有搜索到匹配设备。', 'No matching devices found.')}</div>
            )}
          </div>
        </div>
      </CrudModal>
      {/* Window Detail Modal */}
      <CrudModal
        open={Boolean(selectedWindow)}
        onClose={() => setSelectedWindowId(null)}
        title={selectedWindow?.name || ''}
        description={selectedWindow ? (
          <span className={`inline-flex rounded-full px-2 py-1 text-xs font-semibold ${maintenanceBadgeClass(selectedWindow.runtime_status)}`}>
            {maintenanceStatusLabel(selectedWindow.runtime_status, language)}
          </span>
        ) : undefined}
        language={language}
        size="lg"
        hideSubmit
        cancelLabel={L('关闭', 'Close')}
        footerExtra={selectedWindow ? (
          <div className="flex flex-wrap items-center gap-2">
            <ActionButton icon={Copy} variant="accent" size="md" onClick={() => handleCopyWindow(selectedWindow)}>{L('复制信息', 'Copy')}</ActionButton>
            {selectedWindow.runtime_status !== 'expired' && selectedWindow.runtime_status !== 'cancelled' && (
              <ActionButton variant="default" onClick={() => void handleWindowAction(selectedWindow.id, 'cancel')} disabled={!canManage || maintenanceCancelingId === selectedWindow.id}>{L('取消维护期', 'Cancel')}</ActionButton>
            )}
            <ActionButton icon={Trash2} variant="danger" size="md" onClick={() => void handleWindowAction(selectedWindow.id, 'delete')} disabled={!canManage || maintenanceCancelingId === selectedWindow.id}>{L('删除', 'Delete')}</ActionButton>
          </div>
        ) : undefined}
      >
        {selectedWindow && (
          <div className="space-y-4">
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <FormSection title={L('时间信息', 'Schedule')} className="!mt-0">
                <div className="space-y-2 text-sm text-[var(--ui-fg)]">
                  <p><span className="text-[var(--ui-fg-muted)]">{L('覆盖方式', 'Mode')}:</span> {selectedWindow.selection_mode === 'conditions' ? L('条件定义', 'Condition Rules') : L('资源对象', 'Resource Objects')}</p>
                  {selectedWindow.selection_mode === 'conditions' && <p><span className="text-[var(--ui-fg-muted)]">{L('组合逻辑', 'Condition Logic')}:</span> {logicLabel(selectedWindow.condition_logic)}</p>}
                  <p><span className="text-[var(--ui-fg-muted)]">{L('开始', 'Start')}:</span> {formatTs(selectedWindow.starts_at)}</p>
                  <p><span className="text-[var(--ui-fg-muted)]">{L('结束', 'End')}:</span> {formatTs(selectedWindow.ends_at)}</p>
                  <p><span className="text-[var(--ui-fg-muted)]">{L('创建人', 'Created By')}:</span> {selectedWindow.created_by}</p>
                </div>
              </FormSection>
              <FormSection title={L('命中范围', 'Scope Detail')} className="!mt-0">
                {selectedWindow.selection_mode === 'conditions' ? (
                  <div className="space-y-2 text-sm text-[var(--ui-fg)]">
                    {(selectedWindow.match_conditions || []).filter((i) => i.value.trim()).map((c, idx) => <p key={`${c.field}-${idx}`}>{condSummary(c)}</p>)}
                    <p><span className="text-[var(--ui-fg-muted)]">{L('当前屏蔽中', 'Currently Suppressed')}:</span> {suppressedData ? suppressedData.active_count : (selectedWindow.suppressed_count ?? 0)}</p>
                  </div>
                ) : (
                  <div className="space-y-2 text-sm text-[var(--ui-fg)]">
                    {(selectedWindow.target_ips || (selectedWindow.target_ip ? [selectedWindow.target_ip] : [])).map((ip) => (
                      <p key={ip}><span className="font-mono">{ip}</span>{assetByIp.get(ip)?.hostname ? ` / ${assetByIp.get(ip)?.hostname}` : ''}</p>
                    ))}
                    <p><span className="text-[var(--ui-fg-muted)]">{L('资源数量', 'Resource Count')}:</span> {(selectedWindow.target_ips || (selectedWindow.target_ip ? [selectedWindow.target_ip] : [])).length}</p>
                    <p><span className="text-[var(--ui-fg-muted)]">{L('当前屏蔽中', 'Currently Suppressed')}:</span> {suppressedData ? suppressedData.active_count : (selectedWindow.suppressed_count ?? 0)}</p>
                  </div>
                )}
              </FormSection>
            </div>
            <FormSection
              title={L('被屏蔽的告警', 'Suppressed Alerts')}
              description={suppressedData
                ? L(`当前屏蔽中 ${suppressedData.active_count} 条，累计命中 ${suppressedData.total} 条`, `${suppressedData.active_count} active suppressed, ${suppressedData.total} total matched`)
                : L('展示命中该维护期的活跃及已恢复告警记录。', 'Active and resolved alerts suppressed by this maintenance window.')}
            >
              <div className="mb-2 flex items-center justify-end">
                <ActionButton
                  type="button"
                  icon={RefreshCw}
                  variant="default"
                  size="sm"
                  onClick={() => void loadSuppressedAlerts(selectedWindow.id)}
                  disabled={suppressedLoading}
                >
                  {L('刷新', 'Refresh')}
                </ActionButton>
              </div>
              {suppressedLoading ? (
                <p className="py-4 text-center text-sm text-[var(--ui-fg-muted)]">{L('正在加载被屏蔽的告警...', 'Loading suppressed alerts...')}</p>
              ) : suppressedError ? (
                <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-300">
                  {suppressedError}
                </div>
              ) : suppressedData && suppressedData.items.length > 0 ? (
                <div className="max-h-[260px] divide-y divide-[var(--ui-border)] overflow-auto rounded-lg border border-[var(--ui-border)]">
                  {suppressedData.items.map((alert) => {
                    const sev = (alert.severity || 'warning').toLowerCase();
                    const sevClass = sev === 'critical'
                      ? 'bg-red-500/15 text-red-700 dark:text-red-300'
                      : sev === 'major'
                        ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                        : 'bg-sky-500/15 text-sky-700 dark:text-sky-300';
                    const isResolved = Boolean(alert.resolved_at);
                    return (
                      <div key={alert.id} className="flex flex-col gap-1 px-3 py-2.5 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex min-w-0 items-center gap-2">
                            <span className={`inline-flex shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${sevClass}`}>
                              {severityLabel(alert.severity, language)}
                            </span>
                            <span className="truncate font-semibold text-[var(--ui-fg)]">{alert.title}</span>
                          </div>
                          <span className={`inline-flex shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                            isResolved
                              ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                              : 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                          }`}>
                            {isResolved ? L('维护期内已恢复', 'Resolved in Window') : L('已屏蔽', 'Suppressed')}
                          </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-[var(--ui-fg-muted)]">
                          <span>{alert.hostname || '--'}</span>
                          {alert.ip_address && <span className="font-mono">{alert.ip_address}</span>}
                          {alert.interface_name && <span className="font-mono">{alert.interface_name}</span>}
                          <span className="tabular-nums">{formatTs(alert.created_at)}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <p className="py-4 text-center text-sm text-[var(--ui-fg-muted)]">{L('当前没有被该维护期屏蔽的告警。', 'No alerts have been suppressed by this maintenance window yet.')}</p>
              )}
            </FormSection>
            <FormSection title={L('维护原因', 'Reason')}>
              <div className="text-sm leading-6 text-[var(--ui-fg)]">{selectedWindow.reason || L('未填写维护原因。', 'No maintenance reason provided.')}</div>
            </FormSection>
          </div>
        )}
      </CrudModal>
    </>
  );
};

export default AlertMaintenanceTab;

