import React, { useEffect, useState, useCallback, useMemo, useRef } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  CalendarClock, Plus, Trash2, RotateCcw, Zap, Pencil, Shield, Database, Activity,
  Power, PowerOff, RefreshCw, Eye, Lock, ChevronUp, Settings2, Terminal,
} from 'lucide-react';
import { authHeaders as sharedAuthHeaders } from '../../api/http';
import { fetchAllPaginatedItems } from '../../utils/pagination';
import { ActionIconButton } from '../../components/ui/ActionIconButton';
import { CrudModal } from '../../components/ui/CrudModal';
import { TableActionCell, TableActionHeader } from '../../components/ui/TableActionColumn';
import { useEscapeClose } from '../../hooks/useEscapeClose';
import { useIsMobile } from '../../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import Pagination from '../../components/Pagination';
import { DataTable } from '../../components/DataTable';
import PageHero from '../../components/PageHero';
import { hasTagFilterConditions, parseTagFilter, type TagFilterConfig, EMPTY_TAG_FILTER, serializeTagFilter } from '../../components/TagConditionPicker';
import { ColumnSettingsButton, ListSearchInput, ListToolbar, TableHeaderMultiSelectFilter } from '../../components/ui/TableListControls';
import { loadVisibleColumnKeys, saveVisibleColumnKeys, type ColumnPreferenceDefinition } from '../../components/ui/columnPreferences';
import {
  ScheduledJob, EligibleApprover, SystemScheduledJob, FormState, ValidatedDevice, ScheduledJobsTabProps,
  type ApprovalVerificationMethod, type CollectionPlanFilters, type ScheduledJobAuthorizationGrantInput,
  type ScheduledJobRun, type ScheduledJobRunsResponse,
} from './types';
import { INITIAL_FORM, ACTION_TYPES } from './constants';
import { describeCron, describeScope } from './helpers';
import { CandidateModal } from './components/CandidateModal';
import CountdownText from './components/CountdownText';
import { DeleteApprovalModal } from './components/DeleteApprovalModal';
import { JobDetailModal } from './components/JobDetailModal';
import { JobModal } from './components/JobModal';

type ScheduledJobOperation = 'CREATE' | 'UPDATE' | 'ENABLE' | 'DISABLE' | 'DELETE';
type ApprovalStatus = 'idle' | 'sending' | 'sent' | 'verifying' | 'verified';
type CategoryKey = 'all' | 'system' | 'backup' | 'nsot' | 'inspection' | 'command' | 'script_run';

interface ScheduledJobOperationManifest {
  operation: ScheduledJobOperation; job_id: string; job_type: 'cron' | 'once'; name: string; action: string;
  scope: { type: string; filter: string }; cron_expr: string; scheduled_at: string; check_items: string[];
  commands: string; script_id: string; is_config: 0 | 1; use_admin_creds: 0 | 1; enabled: boolean;
  config_reason: string; authorization_grant?: ScheduledJobAuthorizationGrantInput;
}

interface ApprovalFlowState {
  approver: string; method: ApprovalVerificationMethod; token: string; seq: string; code: string;
  status: ApprovalStatus; countdown: number; deadline: number; error: string;
  manifest: ScheduledJobOperationManifest | null;
}

const EMPTY_APPROVAL: ApprovalFlowState = { approver: '', method: 'mfa', token: '', seq: '', code: '', status: 'idle', countdown: 0, deadline: 0, error: '', manifest: null, };

class ScheduledJobRequestError extends Error {
  constructor(message: string, readonly status: number) { super(message); this.name = 'ScheduledJobRequestError'; }
}

const SCHEDULED_JOB_COLUMN_STORAGE_KEY = 'netops:scheduled-jobs:columns:v1';
const SCHEDULED_JOB_COLUMN_DEFS: readonly ColumnPreferenceDefinition<'name' | 'target' | 'schedule' | 'status' | 'updatedBy' | 'updatedAt' | 'actions'>[] = [
  { key: 'name', defaultVisible: true }, { key: 'target', defaultVisible: true }, { key: 'schedule', defaultVisible: true },
  { key: 'status', defaultVisible: true }, { key: 'updatedBy', defaultVisible: false }, { key: 'updatedAt', defaultVisible: true },
  { key: 'actions', defaultVisible: true, required: true, isAction: true },
];

const formatJobDateTime = (value?: string | null): string => {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return '—';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
};

const defaultValidUntilIso = () => { const d = new Date(Date.now() + 365 * 24 * 60 * 60 * 1000); d.setSeconds(0, 0); return d.toISOString().replace(/\.\d{3}Z$/, 'Z'); };

const sameManifest = (l: ScheduledJobOperationManifest | null, r: ScheduledJobOperationManifest) => l !== null && JSON.stringify(l) === JSON.stringify(r);

const ScheduledJobsTab: React.FC<ScheduledJobsTabProps> = ({ language, showToast }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const L = <T,>(a: T, b: T): T => (zh ? a : b);
  const navigate = useNavigate();
  const location = useLocation();
  const jsonHeaders = useMemo(() => sharedAuthHeaders(true), []);
  const [jobs, setJobs] = useState<ScheduledJob[]>([]);
  const jobsRequestSequence = useRef(0);
  const [systemJobs, setSystemJobs] = useState<SystemScheduledJob[]>([]);
  const [loading, setLoading] = useState(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [total, setTotal] = useState(0);
  const [jobActionCounts, setJobActionCounts] = useState<Record<string, number>>({});
  const [visibleJobColumnKeys, setVisibleJobColumnKeys] = useState(() => loadVisibleColumnKeys(SCHEDULED_JOB_COLUMN_STORAGE_KEY, SCHEDULED_JOB_COLUMN_DEFS));
  const [jobStatusFilters, setJobStatusFilters] = useState<string[]>([]);
  const visibleJobColumnSet = useMemo(() => new Set<string>(visibleJobColumnKeys), [visibleJobColumnKeys]);
  const [showAddJob, setShowAddJob] = useState(false);
  const [detailJob, setDetailJob] = useState<ScheduledJob | null>(null);
  const [editingJob, setEditingJob] = useState<ScheduledJob | null>(null);
  const [presetOpen, setPresetOpen] = useState(false);
  const [deleteConfirmId, setDeleteConfirmId] = useState<string | null>(null);
  useEscapeClose(Boolean(deleteConfirmId), () => setDeleteConfirmId(null));
  const [form, setForm] = useState<FormState>({ ...INITIAL_FORM });
  const [tagFilter, setTagFilter] = useState<TagFilterConfig>({ ...EMPTY_TAG_FILTER });
  const [ipDevices, setIpDevices] = useState<ValidatedDevice[]>([]);
  const [ipInput, setIpInput] = useState('');
  const [ipValidating, setIpValidating] = useState(false);
  const [ipError, setIpError] = useState('');
  const [candidateModalOpen, setCandidateModalOpen] = useState(false);
  const [candidateList, setCandidateList] = useState<Array<{ ip: string; hostname: string; tags: any[]; selected: boolean }>>([]);
  const [approvers, setApprovers] = useState<EligibleApprover[]>([]);
  const [approverLoadStatus, setApproverLoadStatus] = useState<'idle' | 'loading' | 'loaded' | 'error'>('idle');
  const [approval, setApproval] = useState<ApprovalFlowState>(EMPTY_APPROVAL);
  const [delApproval, setDelApproval] = useState<ApprovalFlowState>(EMPTY_APPROVAL);
  const [disableTarget, setDisableTarget] = useState<ScheduledJob | null>(null);
  const [disableOperation, setDisableOperation] = useState<'ENABLE' | 'DISABLE'>('DISABLE');
  const [disableReason, setDisableReason] = useState('');
  const [disableSubmitting, setDisableSubmitting] = useState(false);
  const [deleteApprovalOpen, setDeleteApprovalOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<ScheduledJob | null>(null);
  const [deleteReason, setDeleteReason] = useState('');
  const [enablingJobId, setEnablingJobId] = useState<string | null>(null);
  const [availableScripts, setAvailableScripts] = useState<{ id: string; name: string; status: string; category: string; platform?: string; version?: string; parent_script_id?: string; script_type?: string }[]>([]);
  const [scriptSearch, setScriptSearch] = useState('');
  const [showScriptDropdown, setShowScriptDropdown] = useState(false);
  const [devices, setDevices] = useState<any[]>([]);
  const [deviceLoadStatus, setDeviceLoadStatus] = useState<'idle' | 'loading' | 'loaded' | 'error'>('idle');
  const [activeCategory, setActiveCategory] = useState<CategoryKey>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [appliedSearch, setAppliedSearch] = useState('');
  const [systemCollapsed, setSystemCollapsed] = useState(true);
  const approvalVerifyInFlightRef = useRef(false);
  const deleteVerifyInFlightRef = useRef(false);
  const routedEditJobIdRef = useRef('');
  const openEditModalRef = useRef<(job: ScheduledJob) => void>(() => {});
  const showToastRef = useRef(showToast);
  const zhRef = useRef(zh);
  const isEditMode = editingJob !== null;
  const patchApproval = useCallback((p: Partial<ApprovalFlowState>) => setApproval((s) => ({ ...s, ...p })), []);
  const patchDelApproval = useCallback((p: Partial<ApprovalFlowState>) => setDelApproval((s) => ({ ...s, ...p })), []);
  const resetApprovalFlow = useCallback(() => patchApproval({ token: '', seq: '', code: '', status: 'idle', countdown: 0, deadline: 0, error: '', manifest: null }), [patchApproval]);
  const resetDeleteApprovalFlow = useCallback(() => patchDelApproval({ token: '', seq: '', code: '', status: 'idle', countdown: 0, deadline: 0, error: '', manifest: null }), [patchDelApproval]);
  const expireApprovalCountdown = useCallback(() => patchApproval({ countdown: 0, deadline: 0 }), [patchApproval]);
  const expireDeleteCountdown = useCallback(() => patchDelApproval({ countdown: 0, deadline: 0 }), [patchDelApproval]);
  const filteredSystemJobs = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return systemJobs.filter((sj) => !q || (zh ? sj.name_zh : sj.name_en).toLowerCase().includes(q) || (zh ? sj.description_zh : sj.description_en).toLowerCase().includes(q));
  }, [systemJobs, searchQuery, zh]);
  const exportSystemJobs = () => ({
    headers: [L('任务名称', 'Job Name'), L('任务说明', 'Description'), L('触发发条 (CRON)', 'Trigger'), L('预计下次执行', 'Next Run')],
    rows: filteredSystemJobs.map((j) => [
      zh ? j.name_zh : j.name_en, zh ? j.description_zh : j.description_en, j.trigger || 'CRON Daemon',
      j.next_run_at ? new Date(j.next_run_at).toLocaleString(zh ? 'zh-CN' : 'en-US', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '',
    ]),
  });
  const stats = useMemo(() => {
    const c = (t: string) => jobActionCounts[t] ?? jobs.filter((j) => j.action_type === t).length;
    return { backupCnt: c('backup'), nsotCnt: c('nsot'), inspCnt: c('inspection'), commandCnt: c('command'), scriptCnt: c('script_run') };
  }, [jobs, jobActionCounts]);
  useEffect(() => { saveVisibleColumnKeys(SCHEDULED_JOB_COLUMN_STORAGE_KEY, SCHEDULED_JOB_COLUMN_DEFS, visibleJobColumnKeys); }, [visibleJobColumnKeys]);
  const fetchJobs = useCallback(async () => {
    const seq = ++jobsRequestSequence.current;
    setLoading(true);
    try {
      const params = new URLSearchParams({ job_type: 'cron', page: String(page), page_size: String(pageSize) });
      if (appliedSearch.trim()) params.set('keyword', appliedSearch.trim());
      if (activeCategory !== 'all' && activeCategory !== 'system') params.set('action_type', activeCategory);
      if (jobStatusFilters.length === 1) params.set('enabled', jobStatusFilters[0] === 'enabled' ? '1' : '0');
      const r = await fetch(`/api/scheduled-jobs?${params.toString()}`, { headers: jsonHeaders });
      if (r.ok && seq === jobsRequestSequence.current) {
        const d = (await r.json()).data || {};
        setJobs(d.items || []); setTotal(d.total || 0);
        setJobActionCounts(d.action_counts && typeof d.action_counts === 'object' ? d.action_counts : {});
      }
    } finally { if (seq === jobsRequestSequence.current) setLoading(false); }
  }, [jsonHeaders, page, pageSize, appliedSearch, activeCategory, jobStatusFilters]);
  const fetchScheduledJobDetail = useCallback(async (jobId: string, signal: AbortSignal): Promise<ScheduledJob> => {
    const r = await fetch(`/api/scheduled-jobs/${encodeURIComponent(jobId)}`, { headers: jsonHeaders, signal });
    const p = await r.json().catch(() => null) as { data?: ScheduledJob; detail?: string; message?: string } | null;
    const detail = p?.data || p as ScheduledJob | null;
    if (!r.ok || !detail || typeof detail !== 'object' || !('id' in detail))
      throw new ScheduledJobRequestError(p?.detail || p?.message || L('无法加载定时作业详情。', 'Unable to load scheduled job details.'), r.status);
    return detail;
  }, [jsonHeaders, zh]);
  const fetchScheduledJobRuns = useCallback(async (jobId: string, pageNumber: number, perPage: number, signal: AbortSignal): Promise<ScheduledJobRunsResponse> => {
    const r = await fetch(`/api/scheduled-jobs/${encodeURIComponent(jobId)}/runs?page=${pageNumber}&per_page=${perPage}`, { headers: jsonHeaders, signal });
    const p = await r.json().catch(() => null) as ({ data?: Partial<ScheduledJobRunsResponse>; detail?: string; message?: string } & Partial<ScheduledJobRunsResponse>) | null;
    const d = p?.data || p;
    if (!r.ok || !d || !Array.isArray(d.items))
      throw new ScheduledJobRequestError(p?.detail || p?.message || L('无法加载作业运行记录。', 'Unable to load scheduled job runs.'), r.status);
    return { items: d.items as ScheduledJobRun[], total: Number(d.total) || 0, page: Number(d.page) || pageNumber, per_page: Number(d.per_page) || perPage, total_pages: Number(d.total_pages) || 0 };
  }, [jsonHeaders, zh]);
  const resolveScheduledJobRun = useCallback(async (jobId: string, runId: string, body: { outcome: 'succeeded' | 'partial_failure' | 'failed'; note: string }): Promise<ScheduledJobRun> => {
    const r = await fetch(`/api/scheduled-jobs/${encodeURIComponent(jobId)}/runs/${encodeURIComponent(runId)}/resolve`, { method: 'POST', headers: jsonHeaders, body: JSON.stringify(body) });
    const p = await r.json().catch(() => null) as { run?: ScheduledJobRun; data?: { run?: ScheduledJobRun }; detail?: string; message?: string } | null;
    const run = p?.run || p?.data?.run;
    if (!r.ok || !run) throw new ScheduledJobRequestError(p?.detail || p?.message || L('人工核实未能保存。', 'Manual outcome could not be saved.'), r.status);
    return run;
  }, [jsonHeaders, zh]);
  const fetchSystemJobs = useCallback(async () => {
    try { const r = await fetch('/api/scheduled-jobs/system', { headers: jsonHeaders }); if (r.ok) { const j = await r.json(); setSystemJobs(Array.isArray(j) ? j : (j?.data?.items || (Array.isArray(j?.data) ? j.data : []))); } } catch { /* ignore */ }
  }, [jsonHeaders]);
  const fetchApprovers = useCallback(async () => {
    setApproverLoadStatus('loading');
    try {
      const r = await fetch('/api/config-approval/approvers', { headers: jsonHeaders }); if (!r.ok) throw new Error('failed');
      const j = await r.json(); const users = Array.isArray(j) ? j : j?.data;
      if (!Array.isArray(users)) throw new Error('invalid');
      setApprovers(users); setApproverLoadStatus('loaded');
    } catch { setApproverLoadStatus('error'); }
  }, [jsonHeaders]);
  const fetchCronPreview = useCallback(async (cronExpr: string, signal: AbortSignal): Promise<string[]> => {
    const r = await fetch('/api/scheduled-jobs/cron-preview', { method: 'POST', headers: jsonHeaders, signal, body: JSON.stringify({ cron_expr: cronExpr }) });
    const p = await r.json().catch(() => null) as { success?: boolean; data?: { occurrences?: unknown }; detail?: string; message?: string } | null;
    if (!r.ok || !p || p.success !== true) {
      const msg = r.status === 401 ? L('登录状态已失效，请重新登录后查看执行时间。', 'Your session has expired. Sign in again to preview execution times.')
        : r.status === 403 ? L('当前账号没有预览定时作业的权限。', 'You do not have permission to preview this schedule.')
        : p?.detail || p?.message || L('无法预览执行时间。', 'Unable to preview execution times.');
      throw Object.assign(new Error(msg), { status: r.status });
    }
    const occ = p.data?.occurrences;
    if (!Array.isArray(occ) || occ.some((v) => typeof v !== 'string')) throw new Error(L('服务器返回的执行时间格式无效。', 'The server returned invalid execution times.'));
    return occ.slice(0, 10);
  }, [jsonHeaders, zh]);
  const fetchDevices = useCallback(async () => {
    setDeviceLoadStatus('loading');
    try { setDevices(await fetchAllPaginatedItems('/api/devices', new URLSearchParams({ mode: 'light' }), 500)); setDeviceLoadStatus('loaded'); }
    catch { setDeviceLoadStatus('error'); }
  }, []);
  const fetchScripts = useCallback(async () => {
    try { const r = await fetch('/api/scripts', { headers: jsonHeaders }); if (r.ok) { const j = await r.json(); const d = j.data?.items || j.data || j; setAvailableScripts(Array.isArray(d) ? d.filter((s: any) => s.status === 'released') : []); } } catch { /* ignore */ }
  }, [jsonHeaders]);
  useEffect(() => { void fetchJobs(); }, [fetchJobs]);
  useEffect(() => { const t = window.setTimeout(() => { setPage(1); setAppliedSearch(searchQuery.trim()); }, 250); return () => window.clearTimeout(t); }, [searchQuery]);
  useEffect(() => { void fetchSystemJobs(); }, [fetchSystemJobs]);
  useEffect(() => { if (showAddJob || editingJob) void fetchDevices(); }, [showAddJob, editingJob, fetchDevices]);
  useEffect(() => { if (showAddJob || disableTarget?.id) void fetchApprovers(); }, [showAddJob, disableTarget?.id, fetchApprovers]);
  useEffect(() => {
    const needs = editingJob?.action_type === 'script_run' || editingJob?.action_type === 'inspection' || detailJob?.action_type === 'script_run' || detailJob?.action_type === 'inspection';
    if ((showAddJob || detailJob?.id) && needs) void fetchScripts();
  }, [showAddJob, editingJob?.id, editingJob?.action_type, detailJob?.id, detailJob?.action_type, fetchScripts]);
  const selectApprover = (username: string) => {
    const methods = approvers.find((i) => i.username === username)?.verification_methods || [];
    patchApproval({ approver: username, method: methods.includes(approval.method) ? approval.method : (methods[0] || 'mfa'), token: '', seq: '', code: '', status: 'idle', countdown: 0, deadline: 0, error: '', manifest: null });
  };
  const selectDeleteApprover = (username: string) => {
    const methods = approvers.find((i) => i.username === username)?.verification_methods || [];
    patchDelApproval({ approver: username, method: methods.includes(delApproval.method) ? delApproval.method : (methods[0] || 'mfa'), token: '', seq: '', code: '', status: 'idle', countdown: 0, deadline: 0, error: '', manifest: null });
  };
  const pickDefaultApprover = (preferred?: string | null) => {
    const chosen = (preferred ? approvers.find((i) => i.username === preferred) : undefined) || approvers[0];
    patchApproval({ approver: chosen?.username || preferred || '', method: chosen?.verification_methods?.[0] || 'email' });
  };
  const hydrateLatestTicketDefault = () => {
    void fetch('/api/tickets?page=1&page_size=5', { headers: jsonHeaders }).then((r) => (r.ok ? r.json() : null)).then((p) => {
      const items = p?.data?.items || p?.items || (Array.isArray(p) ? p : []);
      const first = Array.isArray(items) ? items[0] : null;
      const srcId = String(first?.source_id || first?.service_request_id || first?.id || '').trim();
      if (!srcId) return;
      const srcType = first.source_type === 'service_request' || first.type === 'service_request' ? 'service_request' : 'incident';
      setForm((prev) => prev.authorization_grant.ticket_id ? prev : { ...prev, authorization_grant: { ...prev.authorization_grant, ticket_source_type: srcType, ticket_id: srcId } });
    }).catch(() => {});
  };
  const toggleAddJob = () => {
    if (showAddJob) {
      if (approval.status === 'sending' || approval.status === 'verifying') return;
      setShowAddJob(false); setEditingJob(null); setEnablingJobId(null);
    } else {
      setForm({ ...INITIAL_FORM, authorization_grant: { ...INITIAL_FORM.authorization_grant, valid_until: defaultValidUntilIso(), max_runs: '0', max_targets: '0', ticket_source_type: 'service_request' } });
      setTagFilter({ ...EMPTY_TAG_FILTER }); setIpDevices([]); setIpInput(''); setScriptSearch(''); setShowScriptDropdown(false);
      pickDefaultApprover(); resetApprovalFlow(); hydrateLatestTicketDefault();
      setEditingJob(null); setShowAddJob(true);
    }
  };
  const openEditModal = (job: ScheduledJob) => {
    if (job.authorization_mode === 'system') { showToast(L('系统内置作业由平台托管，此处仅可查看。', 'This built-in job is platform-managed and can only be viewed here.'), 'info'); return; }
    setEditingJob(job);
    setForm({
      name: job.name, action_type: job.action_type, cron_expr: job.cron_expr, device_scope: job.device_scope, device_filter: job.device_filter,
      commands: job.commands || '', script_id: job.script_id || '', is_config: !!job.is_config, config_reason: job.config_reason || '',
      use_admin_creds: !!job.use_admin_creds,
      major_type: ['backup', 'nsot', 'inspection', 'bgp_neighbors', 'ospf_neighbors'].includes(job.action_type) ? 'collection' : 'change',
      enabled: Number(job.enabled) === 1 || job.status === 'reauthorization_required',
      authorization_grant: {
        valid_until: job.authorization_grant?.valid_until || defaultValidUntilIso(), max_runs: '0', max_targets: '0',
        ticket_source_type: job.authorization_grant?.ticket_source_type === 'service_request' ? 'service_request' : 'incident',
        ticket_id: job.authorization_grant?.ticket_id || '', change_order_id: job.authorization_grant?.change_order_id || '',
      },
    });
    setTagFilter(job.device_scope === 'tag' ? parseTagFilter(job.device_filter) : { ...EMPTY_TAG_FILTER });
    if (job.device_scope === 'ip' && job.device_filter) {
      const ips = job.device_filter.split(/[,\n;]+/).map((s) => s.trim()).filter(Boolean);
      setIpDevices(ips.map((ip) => ({ ip, hostname: '', tags: [] })));
      ips.forEach((ipAddr) => {
        void fetch(`/api/devices?search=${encodeURIComponent(ipAddr)}&mode=light&page_size=10`, { headers: jsonHeaders })
          .then((r) => (r.ok ? r.json() : null)).then((j) => {
            const dev = (j?.data?.items || j?.data || []).find((d: { ip_address: string }) => d.ip_address === ipAddr);
            if (dev) setIpDevices((prev) => prev.map((d) => d.ip === ipAddr ? { ...d, hostname: dev.hostname || '', tags: (dev.tags || []).map((t: any) => ({ id: t.id, label: t.label, label_zh: t.label_zh, color: t.color || '#94a3b8' })) } : d));
          }).catch(() => {});
      });
    } else setIpDevices([]);
    setIpInput(''); setScriptSearch(job.script_id ? (availableScripts.find((s) => s.id === job.script_id)?.name || job.script_id) : '');
    pickDefaultApprover(job.approved_by); resetApprovalFlow(); setShowAddJob(true);
    void fetchScheduledJobDetail(job.id, new AbortController().signal).then((full) => {
      if (!full?.authorization_grant) { hydrateLatestTicketDefault(); return; }
      const g = full.authorization_grant;
      setEditingJob((prev) => (prev && prev.id === full.id ? { ...prev, ...full } : prev));
      setForm((prev) => ({
        ...prev, authorization_grant: {
          valid_until: g.valid_until || prev.authorization_grant.valid_until || defaultValidUntilIso(), max_runs: '0', max_targets: '0',
          ticket_source_type: g.ticket_source_type === 'service_request' ? 'service_request' : 'incident',
          ticket_id: g.ticket_id || prev.authorization_grant.ticket_id || '', change_order_id: g.change_order_id || prev.authorization_grant.change_order_id || '',
        },
      }));
      if (full.approved_by) pickDefaultApprover(full.approved_by);
    }).catch(() => hydrateLatestTicketDefault());
  };
  useEffect(() => { openEditModalRef.current = openEditModal; showToastRef.current = showToast; zhRef.current = zh; });
  useEffect(() => {
    const jobId = new URLSearchParams(location.search).get('edit_id') || '';
    if (!jobId || routedEditJobIdRef.current === jobId) return;
    routedEditJobIdRef.current = jobId;
    let active = true;
    void (async () => {
      try {
        const r = await fetch(`/api/scheduled-jobs/${encodeURIComponent(jobId)}`, { headers: jsonHeaders });
        const p = await r.json().catch(() => null) as { data?: ScheduledJob; detail?: string; message?: string } | null;
        if (!r.ok || !p?.data) throw new Error(p?.detail || p?.message || (zhRef.current ? '无法读取该定时作业。' : 'Unable to load this scheduled job.'));
        if (active) openEditModalRef.current(p.data);
      } catch (e) {
        if (active) showToastRef.current(e instanceof Error ? e.message : (zhRef.current ? '打开编辑窗口失败' : 'Unable to open the editor'), 'error');
      } finally {
        if (active) {
          const params = new URLSearchParams(location.search); params.delete('edit_id');
          navigate({ pathname: location.pathname, search: params.toString() ? `?${params.toString()}` : '' }, { replace: true });
        }
        routedEditJobIdRef.current = '';
      }
    })();
    return () => { active = false; };
  }, [jsonHeaders, location.pathname, location.search, navigate]);
  const closeModal = () => { setShowAddJob(false); setEditingJob(null); setEnablingJobId(null); setPresetOpen(false); };
  const resolveFilter = (): string => form.device_scope === 'tag' ? serializeTagFilter(tagFilter) : form.device_scope === 'ip' ? ipDevices.map((d) => d.ip).join(',') : form.device_filter;
  const buildFormManifest = (operation: 'CREATE' | 'UPDATE'): ScheduledJobOperationManifest => {
    const action = form.action_type.trim(); const isNsot = action === 'nsot';
    const jobType: 'cron' | 'once' = operation === 'CREATE' ? 'cron' : editingJob?.job_type === 'once' ? 'once' : 'cron';
    const filter = resolveFilter().trim();
    return {
      operation, job_id: editingJob?.id || '', job_type: jobType, name: form.name.trim(), action,
      scope: { type: form.device_scope.trim(), filter },
      cron_expr: jobType === 'once' ? String(editingJob?.cron_expr || '').trim() : form.cron_expr.trim(),
      scheduled_at: jobType === 'once' ? String(editingJob?.scheduled_at || '').trim() : '',
      check_items: [], commands: isNsot ? '' : form.commands, script_id: isNsot ? '' : form.script_id.trim(),
      is_config: !isNsot && form.is_config ? 1 : 0, use_admin_creds: !isNsot && form.use_admin_creds ? 1 : 0,
      enabled: Boolean(form.enabled), config_reason: form.config_reason.trim(),
      authorization_grant: {
        valid_until: String(form.authorization_grant.valid_until || '').trim(), max_runs: Number(form.authorization_grant.max_runs),
        max_targets: Number(form.authorization_grant.max_targets), scope: { type: form.device_scope.trim(), filter },
        ticket_source_type: form.authorization_grant.ticket_source_type, ticket_id: form.authorization_grant.ticket_id.trim(),
        ...(form.authorization_grant.change_order_id.trim() ? { change_order_id: form.authorization_grant.change_order_id.trim() } : {}),
      },
    };
  };
  const buildJobManifest = (operation: ScheduledJobOperation, job: ScheduledJob): ScheduledJobOperationManifest => {
    const action = String(job.action_type || '');
    const rawItems = (job as ScheduledJob & { check_items?: string[] }).check_items;
    const checkItems = action === 'inspection' && Array.isArray(rawItems) ? rawItems.map((i) => String(i).trim()).filter(Boolean) : [];
    return {
      operation, job_id: String(job.id), job_type: job.job_type === 'once' ? 'once' : 'cron', name: String(job.name || ''), action,
      scope: { type: String(job.device_scope || ''), filter: String(job.device_filter || '') },
      cron_expr: String(job.cron_expr || ''), scheduled_at: String(job.scheduled_at || ''), check_items: checkItems,
      commands: action === 'inspection' && checkItems.length > 0 ? checkItems.join(',') : String(job.commands || ''),
      script_id: String(job.script_id || ''), is_config: Number(job.is_config) === 1 ? 1 : 0, use_admin_creds: Number(job.use_admin_creds) === 1 ? 1 : 0,
      enabled: operation === 'ENABLE' ? true : operation === 'DISABLE' ? false : Number(job.enabled) === 1, config_reason: String(job.config_reason || ''),
      ...(job.authorization_grant?.valid_until && job.authorization_grant?.ticket_id ? {
        authorization_grant: {
          valid_until: job.authorization_grant.valid_until, max_runs: Number(job.authorization_grant.max_runs), max_targets: Number(job.authorization_grant.max_targets),
          scope: { type: String(job.device_scope || ''), filter: String(job.device_filter || '') },
          ticket_source_type: job.authorization_grant.ticket_source_type, ticket_id: String(job.authorization_grant.ticket_id || ''),
          ...(job.authorization_grant.change_order_id ? { change_order_id: job.authorization_grant.change_order_id } : {}),
        },
      } : {}),
    };
  };
  const validateForm = (): string | null => {
    if (!form.name.trim()) return L('请填写作业名称', 'Please enter job name');
    if (!form.action_type) return L('请选择作业类型', 'Please select a job type');
    if (form.action_type === 'command' && !form.commands.trim()) return L('请输入要执行的命令', 'Enter the commands to run');
    if (form.action_type === 'script_run' && !form.script_id.trim()) return L('请选择一个已发布的自动化脚本', 'Select a released automation script');
    if (form.script_id.trim() && form.action_type !== 'command' && form.action_type !== 'script_run') return L('当前作业类型不能关联自动化脚本', 'This job type cannot use an automation script');
    if (form.is_config && form.action_type !== 'command' && form.action_type !== 'script_run') return L('配置变更模式只能用于命令或脚本作业', 'Configuration-change mode is only available for command or script jobs');
    if (form.is_config && !form.config_reason.trim()) return L('请填写配置变更原因', 'Enter the configuration change reason');
    if (!form.cron_expr.trim()) return L('请配置调度时间(Cron)', 'Please configure schedule (Cron)');
    const g = form.authorization_grant; const exp = new Date(g.valid_until);
    if (!g.valid_until || Number.isNaN(exp.getTime())) return L('请设置有效的授权到期时间', 'Enter a valid authorization expiry time');
    if (exp.getTime() <= Date.now()) return L('授权到期时间必须晚于当前时间', 'Authorization expiry must be in the future');
    if (!g.ticket_id.trim()) return L('请关联工单', 'Link a ticket');
    const parts = form.cron_expr.trim().split(/\s+/);
    if (parts.length !== 5 || parts.some((p) => !p)) return L('Cron 表达式格式不完整(需 5 段)', 'Cron expression must have 5 fields');
    if (!form.device_scope) return L('请选择设备范围', 'Please select device scope');
    if (form.device_scope === 'ip' && ipDevices.length === 0) return L('请至少添加一个目标 IP / 设备', 'Please add at least one target IP / device');
    if (form.device_scope === 'tag' && !hasTagFilterConditions(tagFilter)) return L('请配置至少一个标签条件', 'Please configure at least one tag condition');
    if ((form.device_scope === 'site' || form.device_scope === 'role') && !form.device_filter.trim()) return L('请填写过滤条件', 'Please enter filter condition');
    return null;
  };
  const requestApproval = async () => {
    if (!disableTarget && editingJob?.authorization_mode === 'system') { showToast(L('系统内置作业由平台托管，此处仅可查看。', 'This built-in job is platform-managed and can only be viewed here.'), 'info'); return; }
    if (!approval.approver || ['sending', 'verifying', 'verified'].includes(approval.status) || (approval.status === 'sent' && approval.countdown > 0)) return;
    if (!disableTarget) { const err = validateForm(); if (err) { showToast(err, 'error'); return; } }
    const op: ScheduledJobOperation = disableTarget ? disableOperation : (isEditMode ? 'UPDATE' : 'CREATE');
    const manifest = disableTarget ? buildJobManifest(op, disableTarget) : buildFormManifest(isEditMode ? 'UPDATE' : 'CREATE');
    const approvalType = (disableTarget?.job_type === 'once' || (!disableTarget && isEditMode && editingJob?.job_type === 'once')) ? 'execution_plan' : 'scheduled_job';
    patchApproval({ status: 'sending', code: '', error: '' });
    try {
      const al = ACTION_TYPES.find((a) => a.value === manifest.action);
      const r = await fetch('/api/config-approval/request', {
        method: 'POST', headers: jsonHeaders,
        body: JSON.stringify({
          approver_username: approval.approver,
          config_reason: disableTarget ? (disableReason.trim() || `${L(op === 'ENABLE' ? '启用定时作业' : '停用定时作业', op === 'ENABLE' ? 'Enable scheduled job' : 'Disable scheduled job')}: ${manifest.name}`) : (manifest.config_reason || `${L(isEditMode ? '修改定时作业' : '创建定时作业', isEditMode ? 'Update job' : 'Create job')}: ${manifest.name}`),
          device_hostname: manifest.scope.type === 'all' ? L('全部设备', 'All devices') : manifest.scope.filter,
          command_preview: '', approval_type: approvalType, verification_method: approval.method, operation_manifest: manifest,
          ...(manifest.authorization_grant ? { authorization_grant: manifest.authorization_grant } : {}),
          extra_fields: {
            action_type: zh ? (al?.labelZh || manifest.action) : (al?.labelEn || manifest.action),
            schedule_desc: describeCron(manifest.cron_expr, zh), operation: op,
            ...(manifest.authorization_grant ? {
              authorization_valid_until: manifest.authorization_grant.valid_until, authorization_max_runs: manifest.authorization_grant.max_runs,
              authorization_max_targets: manifest.authorization_grant.max_targets,
              authorization_scope: `${manifest.authorization_grant.scope.type}: ${manifest.authorization_grant.scope.filter || L('无附加过滤', 'no additional filter')}`,
              authorization_ticket: `${manifest.authorization_grant.ticket_source_type}:${manifest.authorization_grant.ticket_id}`,
              authorization_change_order: manifest.authorization_grant.change_order_id || L('未关联', 'Not linked'),
            } : {}),
          },
        }),
      });
      const j = await r.json();
      if (r.ok && j.success) {
        const seq = String(j.approval_seq || '').trim();
        patchApproval({ token: j.approval_token, seq, manifest, status: 'sent', countdown: 300, deadline: Date.now() + 300_000 });
        const seqTag = seq ? L(`（序号 #${seq}）`, ` (#${seq})`) : '';
        showToast(approval.method === 'mfa' ? L('请输入审批人 MFA 验证器中的动态码', 'Enter the approver’s authenticator code') : approval.method === 'email' ? L(`邮箱验证码已发送至审批人${seqTag}`, `Email code sent to approver${seqTag}`) : L(`飞书验证码已发送至审批人${seqTag}`, `Feishu code sent to approver${seqTag}`), 'success');
      } else patchApproval({ status: 'idle', error: j.detail || j.message || 'Failed' });
    } catch { patchApproval({ status: 'idle', error: L('发送验证码失败', 'Failed to send code') }); }
  };
  const runVerifyFlow = async (
    flow: ApprovalFlowState, patch: (p: Partial<ApprovalFlowState>) => void,
    inFlightRef: React.MutableRefObject<boolean>, approvalType: string, successMsg: string, code: string,
  ) => {
    if (inFlightRef.current || flow.status !== 'sent' || !flow.token || code.length !== 6 || !flow.manifest) return;
    inFlightRef.current = true; patch({ status: 'verifying', error: '' });
    try {
      const r = await fetch('/api/config-approval/verify', {
        method: 'POST', headers: jsonHeaders,
        body: JSON.stringify({ approval_token: flow.token, code, approval_type: approvalType, operation_manifest: flow.manifest, ...(flow.manifest.authorization_grant ? { authorization_grant: flow.manifest.authorization_grant } : {}) }),
      });
      const j = await r.json();
      if (r.ok && j.success) { patch({ status: 'verified', countdown: 0, deadline: 0 }); showToast(successMsg, 'success'); }
      else patch({ status: 'sent', error: j.detail || j.message || 'Invalid code' });
    } catch { patch({ status: 'sent', error: L('验证失败', 'Verification failed') }); }
    finally { inFlightRef.current = false; }
  };
  const verifyApproval = (code = approval.code) => runVerifyFlow(
    approval, patchApproval, approvalVerifyInFlightRef,
    (disableTarget?.job_type === 'once' || (!disableTarget && isEditMode && editingJob?.job_type === 'once')) ? 'execution_plan' : 'scheduled_job',
    L('审批验证通过', 'Approval verified'), code,
  );
  const requestDeleteApproval = async () => {
    if (!delApproval.approver || !deleteTarget || ['sending', 'verifying', 'verified'].includes(delApproval.status) || (delApproval.status === 'sent' && delApproval.countdown > 0)) return;
    const manifest = buildJobManifest('DELETE', deleteTarget);
    patchDelApproval({ status: 'sending', code: '', error: '' });
    try {
      const r = await fetch('/api/config-approval/request', {
        method: 'POST', headers: jsonHeaders,
        body: JSON.stringify({
          approver_username: delApproval.approver, config_reason: deleteReason || `${L('删除定时作业', 'Delete scheduled job')}: ${deleteTarget.name}`,
          device_hostname: deleteTarget.device_scope === 'all' ? L('全部设备', 'All devices') : deleteTarget.device_filter,
          command_preview: '', approval_type: deleteTarget.job_type === 'once' ? 'execution_plan' : 'scheduled_job_delete',
          verification_method: delApproval.method, operation_manifest: manifest, extra_fields: { action_type: 'DELETE', job_name: deleteTarget.name },
        }),
      });
      const j = await r.json();
      if (r.ok && j.success) {
        const seq = String(j.approval_seq || '').trim();
        patchDelApproval({ token: j.approval_token, seq, manifest, status: 'sent', countdown: 300, deadline: Date.now() + 300_000 });
        const suf = seq ? L(` [序号 #${seq}]`, ` [Seq #${seq}]`) : '';
        showToast(delApproval.method === 'mfa' ? L('请输入审批人 MFA 验证器中的动态码', 'Enter the approver’s authenticator code') : delApproval.method === 'email' ? `${L('删除审批邮箱验证码已发送', 'Delete approval email sent')}${suf}` : `${L('删除审批飞书验证码已发送', 'Delete approval code sent to Feishu')}${suf}`, 'success');
      } else patchDelApproval({ status: 'idle', error: j.detail || j.message || 'Failed' });
    } catch { patchDelApproval({ status: 'idle', error: L('发送验证码失败', 'Failed to send code') }); }
  };
  const verifyDeleteApproval = (code = delApproval.code) => {
    if (!deleteTarget) return Promise.resolve();
    return runVerifyFlow(
      delApproval, patchDelApproval, deleteVerifyInFlightRef,
      deleteTarget.job_type === 'once' ? 'execution_plan' : 'scheduled_job_delete',
      L('删除审批验证通过', 'Delete approval verified'), code,
    );
  };
  const executeDeleteJob = async () => {
    if (!deleteTarget || delApproval.status !== 'verified') return;
    const manifest = buildJobManifest('DELETE', deleteTarget);
    if (!sameManifest(delApproval.manifest, manifest)) { resetDeleteApprovalFlow(); patchDelApproval({ error: L('作业信息已变化，请重新申请删除审批。', 'The job details changed. Request delete approval again.') }); return; }
    try {
      const r = await fetch(`/api/scheduled-jobs/${deleteTarget.id}?approval_token=${encodeURIComponent(delApproval.token)}&approval_code=${encodeURIComponent(delApproval.code)}`, {
        method: 'DELETE', headers: jsonHeaders, body: JSON.stringify({ operation_manifest: manifest }),
      });
      const j = await r.json();
      if (r.ok && j.success) { setDeleteApprovalOpen(false); setDeleteTarget(null); void fetchJobs(); showToast(L('定时作业已删除', 'Job successfully deleted'), 'success'); }
      else patchDelApproval({ error: j.detail || j.message || 'Deletion failed' });
    } catch { patchDelApproval({ error: L('删除请求操作失败', 'Deletion failed') }); }
  };
  const validateAndAddIps = async (raw: string) => {
    const queries = raw.split(/[,;\s]+/).map((s) => s.trim()).filter(Boolean);
    if (!queries.length) return;
    setIpError(''); setIpValidating(true);
    const map: Record<string, { ip: string; hostname: string; tags: any[]; selected: boolean }> = {};
    try {
      for (const q of queries) {
        let found = false;
        const r = await fetch(`/api/devices?search=${encodeURIComponent(q)}&mode=light&page_size=50`, { headers: jsonHeaders });
        if (r.ok) {
          const j = await r.json(); const items = Array.isArray(j) ? j : (j.items || j.data?.items || j.data || []);
          if (items.length > 0) {
            found = true;
            for (const dev of items) if (dev.ip_address && !ipDevices.some((e) => e.ip === dev.ip_address)) {
              map[dev.ip_address] = { ip: dev.ip_address, hostname: dev.hostname || '', tags: (dev.tags || []).map((t: any) => ({ id: t.id, label: t.label, label_zh: t.label_zh, color: t.color || '#94a3b8' })), selected: false };
            }
          }
        }
        if (!found) {
          try {
            const ar = await fetch(`/api/assets?q=${encodeURIComponent(q)}&page_size=50`, { headers: jsonHeaders });
            if (ar.ok) {
              const aj = await ar.json(); const assets = Array.isArray(aj) ? aj : (aj.items || aj.data?.items || aj.data || []);
              if (assets.length > 0) { found = true; for (const a of assets) { const ip = a.management_ip || a.business_ip || q; if (ip && !ipDevices.some((e) => e.ip === ip)) map[ip] = map[ip] || { ip, hostname: a.hostname || '', tags: [], selected: false }; } }
            }
          } catch { /* ignore */ }
        }
        if (!found && !ipDevices.some((e) => e.ip === q)) map[q] = map[q] || { ip: q, hostname: '', tags: [], selected: false };
      }
      const list = Object.values(map);
      if (list.length > 0) { setCandidateList(list); setCandidateModalOpen(true); }
      else setIpError(L('输入的 IP 或查询目标已全部添加或无匹配结果', 'All queried IPs are already added or no results'));
    } catch { setIpError(L('查询设备失败', 'Device lookup failed')); }
    finally { setIpValidating(false); }
  };
  const fetchCurrentJob = async (id: string): Promise<ScheduledJob | null> => {
    try {
      const r = await fetch(`/api/scheduled-jobs/${encodeURIComponent(id)}`, { headers: jsonHeaders });
      const p = await r.json().catch(() => null) as { data?: ScheduledJob; detail?: string; message?: string } | null;
      if (!r.ok || !p?.data) throw new Error(p?.detail || p?.message || L('无法读取当前作业配置。', 'Unable to load the current job details.'));
      return p.data;
    } catch (e) { showToast(e instanceof Error ? e.message : L('无法读取当前作业配置。', 'Unable to load the current job details.'), 'error'); return null; }
  };
  const openDeleteApproval = async (job: ScheduledJob) => {
    if (job.authorization_mode === 'system') { showToast(L('系统内置作业由平台托管，此处仅可查看。', 'This built-in job is platform-managed and can only be viewed here.'), 'info'); return; }
    const cur = await fetchCurrentJob(job.id); if (!cur) return;
    setDeleteConfirmId(null); setDeleteTarget(cur); setDeleteReason(`${L('申请删除作业', 'Delete job')}: ${cur.name}`);
    setDelApproval(EMPTY_APPROVAL); void fetchApprovers(); setDeleteApprovalOpen(true);
  };
  const submitJob = async (mode: 'CREATE' | 'UPDATE') => {
    if (mode === 'UPDATE' && (!editingJob || editingJob.authorization_mode === 'system')) {
      if (editingJob?.authorization_mode === 'system') showToast(L('系统内置作业由平台托管，此处仅可查看。', 'This built-in job is platform-managed and can only be viewed here.'), 'info');
      return;
    }
    const err = validateForm(); if (err) { showToast(err, 'error'); return; }
    if (approval.status !== 'verified') { showToast(L('请先发送验证码并完成审批验证', 'Please complete approval verification first'), 'error'); return; }
    const manifest = buildFormManifest(mode);
    if (!sameManifest(approval.manifest, manifest)) { resetApprovalFlow(); showToast(L('作业配置已变化，请重新申请审批', 'The job configuration changed. Request approval again.'), 'error'); return; }
    try {
      const r = await fetch(mode === 'CREATE' ? '/api/scheduled-jobs' : `/api/scheduled-jobs/${editingJob!.id}`, {
        method: mode === 'CREATE' ? 'POST' : 'PUT', headers: jsonHeaders,
        body: JSON.stringify({
          ...(mode === 'CREATE' ? form : {}), name: manifest.name, action_type: manifest.action, cron_expr: manifest.cron_expr,
          scheduled_at: manifest.scheduled_at, job_type: manifest.job_type, device_scope: manifest.scope.type, device_filter: manifest.scope.filter,
          script_id: manifest.script_id, commands: manifest.commands, check_items: manifest.check_items, is_config: manifest.is_config,
          config_reason: manifest.config_reason, use_admin_creds: manifest.use_admin_creds, enabled: manifest.enabled,
          authorization_grant: manifest.authorization_grant, approval_token: approval.token, approval_code: approval.code, operation_manifest: manifest,
        }),
      });
      const j = await r.json();
      if (r.ok && j.success) { closeModal(); void fetchJobs(); showToast(mode === 'CREATE' ? L('定时作业已创建', 'Scheduled job created') : L('作业已更新', 'Job updated'), 'success'); }
      else { if (r.status === 403) resetApprovalFlow(); showToast(j.detail || j.message || 'Failed', 'error'); }
    } catch { showToast(mode === 'CREATE' ? L('创建失败', 'Create failed') : L('操作失败', 'Operation failed'), 'error'); }
  };
  const executeDisableJob = async () => {
    if (!disableTarget || approval.status !== 'verified') return;
    const manifest = buildJobManifest(disableOperation, disableTarget);
    if (!sameManifest(approval.manifest, manifest)) { resetApprovalFlow(); patchApproval({ error: L('作业信息已变化，请重新申请停用审批。', 'The job details changed. Request disable approval again.') }); return; }
    setDisableSubmitting(true); patchApproval({ error: '' });
    try {
      const r = await fetch(`/api/scheduled-jobs/${encodeURIComponent(disableTarget.id)}/toggle`, {
        method: 'PUT', headers: jsonHeaders,
        body: JSON.stringify({ enabled: disableOperation === 'ENABLE', approval_token: approval.token, approval_code: approval.code, operation_manifest: manifest }),
      });
      const p = await r.json().catch(() => null) as { success?: boolean; detail?: string; message?: string } | null;
      if (!r.ok || p?.success === false) throw new Error(p?.detail || p?.message || L(disableOperation === 'ENABLE' ? '无法启用作业。' : '无法停用作业。', disableOperation === 'ENABLE' ? 'Unable to enable job.' : 'Unable to disable job.'));
      setDisableTarget(null); setDisableReason(''); resetApprovalFlow(); void fetchJobs();
      showToast(disableOperation === 'ENABLE' ? L('作业已启用', 'Job enabled') : L('作业已停用', 'Job disabled'), 'success');
    } catch (e) { patchApproval({ error: e instanceof Error ? e.message : L('操作失败', 'Operation failed') }); }
    finally { setDisableSubmitting(false); }
  };
  const toggleJobEnabled = async (job: ScheduledJob) => {
    if (job.authorization_mode === 'system') { showToast(L('系统内置作业由平台托管，此处仅可查看。', 'This built-in job is platform-managed and can only be viewed here.'), 'info'); return; }
    const cur = await fetchCurrentJob(job.id); if (!cur) return;
    const op: 'ENABLE' | 'DISABLE' = Number(cur.enabled) ? 'DISABLE' : 'ENABLE';
    setApproval(EMPTY_APPROVAL); setDisableOperation(op);
    setDisableReason(`${L(op === 'ENABLE' ? '启用定时作业' : '停用定时作业', op === 'ENABLE' ? 'Enable scheduled job' : 'Disable scheduled job')}: ${cur.name}`);
    setDisableTarget(cur);
  };
  const categoryTabs: Array<{ key: CategoryKey; label: string; count: number; icon?: React.ComponentType<{ size?: number; className?: string }>; dividerBefore?: boolean }> = [
    { key: 'all', label: L('用户作业', 'User Jobs'), count: total },
    { key: 'system', label: L('系统计划', 'System Schedules'), count: systemJobs.length },
    { key: 'backup', label: L('配置采集', 'Backup'), count: stats.backupCnt, icon: Database, dividerBefore: true },
    { key: 'nsot', label: 'NSOT', count: stats.nsotCnt, icon: RefreshCw },
    { key: 'inspection', label: L('智能巡检', 'Inspection'), count: stats.inspCnt, icon: Activity },
    { key: 'command', label: L('命令执行', 'Commands'), count: stats.commandCnt, icon: Terminal },
    { key: 'script_run', label: L('自动化脚本', 'Scripts'), count: stats.scriptCnt, icon: Zap },
  ];
  const categoryTitleMap: Record<Exclude<CategoryKey, 'system'>, string> = {
    all: L('用户自定义作业', 'User-defined Jobs'), backup: L('配置自动备份作业', 'Config Backup Jobs'),
    nsot: L('NSOT 网络事实库采集作业', 'NSOT Facts Collection Jobs'), inspection: L('智能巡检作业', 'Smart Inspection Jobs'),
    command: L('命令执行作业', 'Command Jobs'), script_run: L('自动化脚本作业', 'Automated Script Jobs'),
  };
  const closeDisableModal = () => { setDisableTarget(null); setDisableReason(''); resetApprovalFlow(); };
  return (
    <div className="h-full flex flex-col overflow-hidden">
      <PageHero
        icon={CalendarClock}
        title={L('定时作业', 'Scheduled Jobs')}
        subtitle={L('创建和管理周期性执行的自动化作业，需审批人验证码授权', 'Create and manage periodic automation jobs with approver verification')}
        actions={
          <button onClick={() => { void fetchJobs(); void fetchSystemJobs(); }} disabled={loading} className="inline-flex h-8 items-center gap-1 rounded-xl border border-black/8 bg-white px-3 text-[11px] font-medium text-blue-700 transition-all hover:bg-blue-50 hover:border-blue-200">
            <RotateCcw size={12} className={loading ? 'animate-spin' : ''} />{L('刷新', 'Refresh')}
          </button>
        }
      />
      <div className="relative min-h-0 flex-1 overflow-auto px-2 py-3 sm:px-3 lg:px-4">
        <div className={`space-y-4 transition-opacity duration-150 ${showAddJob ? 'pointer-events-none' : ''}`} aria-hidden={showAddJob} inert={showAddJob}>
          <ListToolbar
            className="flex-col md:flex-row md:items-center justify-between bg-slate-100/90 p-1.5 rounded-2xl border border-slate-200/80 shadow-inner"
            leadingAction={!showAddJob ? (
              <button type="button" onClick={toggleAddJob} className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm transition hover:bg-blue-700 active:scale-[0.98]">
                <Plus size={15} />{L('新建', 'New')}
              </button>
            ) : undefined}
          >
            <div className="flex w-full md:w-auto max-w-full items-center gap-1 overflow-x-auto custom-scrollbar py-0.5">
              {categoryTabs.map(({ key, label, count, icon: Icon, dividerBefore }) => (
                <React.Fragment key={key}>
                  {dividerBefore && <div className="w-px h-5 bg-slate-300/60 mx-1" />}
                  <button
                    onClick={() => { setPage(1); setActiveCategory(key); if (key === 'system') setSystemCollapsed(false); }}
                    className={`min-h-9 sm:min-h-0 flex items-center gap-2 px-3 sm:px-3.5 py-2 rounded-xl text-xs font-bold transition-all whitespace-nowrap shrink-0 ${activeCategory === key ? 'bg-white text-blue-700 shadow-sm border border-blue-100' : 'text-slate-600 hover:text-slate-900 hover:bg-white/60'}`}
                  >
                    {Icon && <Icon size={13} className={activeCategory === key ? 'text-blue-600' : 'text-slate-400'} />}
                    <span>{label}</span>
                    <span className={Icon ? 'text-[10px] opacity-60 font-mono' : `px-2 py-0.5 rounded-full text-[10px] ${activeCategory === key ? 'bg-blue-100 text-blue-800 font-mono' : 'bg-slate-200/80 text-slate-600'}`}>{count}</span>
                  </button>
                </React.Fragment>
              ))}
            </div>
            <ListSearchInput language={language} className="md:max-w-xs" value={searchQuery} onChange={(e) => setSearchQuery(e.target.value)} placeholder={L('按名称、脚本ID或命令搜索...', 'Search by name, command...')} onClear={() => setSearchQuery('')} />
            <ColumnSettingsButton
              columns={[
                { key: 'name', label: L('作业名称', 'Job name') }, { key: 'script', label: L('关联脚本', 'Script') }, { key: 'target', label: L('任务对象', 'Target') },
                { key: 'schedule', label: L('执行周期', 'Schedule') }, { key: 'status', label: L('状态', 'Status') }, { key: 'updatedBy', label: L('修改人', 'Modified by') },
                { key: 'updatedAt', label: L('修改时间', 'Modified at') }, { key: 'actions', label: L('操作', 'Actions'), required: true, isAction: true },
              ]}
              visibleKeys={visibleJobColumnKeys}
              defaultVisibleKeys={SCHEDULED_JOB_COLUMN_DEFS.filter((c) => c.defaultVisible).map((c) => c.key)}
              onApply={(keys) => setVisibleJobColumnKeys(keys as typeof visibleJobColumnKeys)}
              language={language}
              label={L('列设置', 'Columns')}
            />
          </ListToolbar>
          {activeCategory === 'system' && (
            <div className="rounded-2xl border border-slate-200/80 bg-white shadow-sm overflow-hidden">
              <div onClick={() => setSystemCollapsed(!systemCollapsed)} className="px-5 py-3.5 bg-slate-50/50 hover:bg-slate-50 border-b border-slate-100 flex items-center justify-between cursor-pointer select-none">
                <div className="flex items-center gap-2.5">
                  <div className="w-7 h-7 rounded-lg bg-slate-200/50 flex items-center justify-center text-slate-600 shrink-0"><Lock size={14} /></div>
                  <div>
                    <h4 className="text-xs font-bold text-slate-700 flex items-center gap-2">
                      <span>{L('系统业务计划', 'System Business Schedules')}</span>
                      <span className="px-2 py-0.5 rounded-full bg-slate-200/70 text-slate-700 text-[10px] font-mono">{filteredSystemJobs.length} {L('项', 'items')}</span>
                    </h4>
                    <p className="text-[10px] text-slate-400 mt-0.5">{L('仅展示需要业务关注的计划；采集与同步守护任务由平台托管', 'Operator-facing schedules only; collectors and sync daemons are platform-managed')}</p>
                  </div>
                </div>
                <button className="text-slate-400 hover:text-slate-600 p-1"><ChevronUp size={16} className={`transition-transform duration-200 ${systemCollapsed ? 'rotate-180' : ''}`} /></button>
              </div>
              {!systemCollapsed && (
                isMobile ? (
                  <div className="p-3">
                    <MobileCardList>
                      {filteredSystemJobs.map((sj) => {
                        const Icon = sj.action_type === 'backup' ? Database : sj.action_type === 'inspection' ? Activity : sj.action_type === 'password_rotation' ? Shield : CalendarClock;
                        const tone = sj.action_type === 'inspection' ? 'bg-emerald-50 text-emerald-600 border-emerald-100' : sj.action_type === 'backup' ? 'bg-indigo-50 text-indigo-600 border-indigo-100' : sj.action_type === 'password_rotation' ? 'bg-amber-50 text-amber-600 border-amber-100' : 'bg-cyan-50 text-cyan-600 border-cyan-100';
                        const nextAt = sj.next_run_at ? new Date(sj.next_run_at).toLocaleString(zh ? 'zh-CN' : 'en-US', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '-';
                        return (
                          <MobileCard
                            key={sj.id}
                            title={(
                              <span className="inline-flex items-center gap-2">
                                <span className={`w-6 h-6 rounded flex items-center justify-center shrink-0 border ${tone}`}><Icon size={13} /></span>
                                <span>{zh ? sj.name_zh : sj.name_en}</span>
                              </span>
                            )}
                            subtitle={zh ? sj.description_zh : sj.description_en}
                            actions={sj.deep_link ? <ActionIconButton icon={Settings2} label={L('配置规则', 'Configure rule')} variant="accent" className="min-h-9 min-w-9" onClick={() => navigate(sj.deep_link!)} /> : <span className="text-[11px] text-slate-400 italic">{L('内核保护', 'Kernel Protected')}</span>}
                          >
                            <MobileCardField label={L('触发发条', 'Trigger')} value={<span className="bg-cyan-50 px-2 py-0.5 rounded border border-cyan-100 font-mono text-[11px] text-cyan-700">{sj.trigger || 'CRON Daemon'}</span>} />
                            {nextAt !== '-' && <MobileCardField label={L('下次执行', 'Next Run')} value={<span className="font-mono text-[11px]">{nextAt}</span>} />}
                          </MobileCard>
                        );
                      })}
                    </MobileCardList>
                  </div>
                ) : (
                <div className="overflow-x-auto">
                  <DataTable className="text-left" exportConfig={{ filename: 'scheduled-jobs-system', language: zh ? 'zh' : 'en', disabled: filteredSystemJobs.length === 0, exportData: exportSystemJobs }}>
                    <thead>
                      <tr className="border-b border-slate-100 text-[11px] font-bold text-slate-400 bg-slate-50/40 uppercase tracking-wider">
                        <th className="py-2.5 px-4">{L('任务名称', 'Job Name')}</th><th className="py-2.5 px-4">{L('任务说明', 'Description')}</th>
                        <th className="py-2.5 px-4">{L('触发发条 (CRON)', 'Trigger')}</th><th className="py-2.5 px-4">{L('预计下次执行', 'Next Run')}</th>
                        <TableActionHeader className="py-2.5 px-4">{L('规则配置管理', 'Management')}</TableActionHeader>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 text-xs">
                      {filteredSystemJobs.map((sj) => {
                        const Icon = sj.action_type === 'backup' ? Database : sj.action_type === 'inspection' ? Activity : sj.action_type === 'password_rotation' ? Shield : CalendarClock;
                        const tone = sj.action_type === 'inspection' ? 'bg-emerald-50 text-emerald-600 border-emerald-100' : sj.action_type === 'backup' ? 'bg-indigo-50 text-indigo-600 border-indigo-100' : sj.action_type === 'password_rotation' ? 'bg-amber-50 text-amber-600 border-amber-100' : 'bg-cyan-50 text-cyan-600 border-cyan-100';
                        const nextAt = sj.next_run_at ? new Date(sj.next_run_at).toLocaleString(zh ? 'zh-CN' : 'en-US', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '-';
                        return (
                          <tr key={sj.id} className="hover:bg-slate-50/80 transition-colors">
                            <td className="py-3 px-4 font-bold text-slate-800 min-w-[180px]"><div className="flex items-center gap-2"><div className={`w-6 h-6 rounded flex items-center justify-center shrink-0 border ${tone}`}><Icon size={13} /></div><span className="font-bold text-xs text-slate-800">{zh ? sj.name_zh : sj.name_en}</span></div></td>
                            <td className="py-3 px-4 text-slate-600 max-w-[280px] truncate" title={zh ? sj.description_zh : sj.description_en}>{zh ? sj.description_zh : sj.description_en}</td>
                            <td className="py-3 px-4 font-mono text-[11px] text-cyan-700 font-medium"><span className="bg-cyan-50 px-2 py-0.5 rounded border border-cyan-100">{sj.trigger || 'CRON Daemon'}</span></td>
                            <td className="py-3 px-4 font-mono text-[11px] text-slate-500">{nextAt !== '-' && <span className="inline-flex items-center gap-1.5"><span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse shrink-0" />{nextAt}</span>}</td>
                            <TableActionCell className="py-3 px-4">{sj.deep_link ? <ActionIconButton icon={Settings2} label={L('配置规则', 'Configure rule')} variant="accent" onClick={() => navigate(sj.deep_link!)} /> : <span className="text-[11px] text-slate-400 italic">{L('内核保护', 'Kernel Protected')}</span>}</TableActionCell>
                          </tr>
                        );
                      })}
                    </tbody>
                  </DataTable>
                </div>
                )
              )}
            </div>
          )}
          {activeCategory !== 'system' && (
            <>
              <div className="flex items-center gap-3 px-1 pt-2">
                <h3 className="text-xs font-bold uppercase tracking-widest text-slate-500 flex items-center gap-2">
                  <span>{categoryTitleMap[activeCategory]}</span>
                  <span className="px-2 py-0.5 rounded-full bg-slate-200/70 text-slate-700 text-[10px] font-mono">{jobs.length} {L('项', 'items')}</span>
                </h3>
                <div className="flex-1 h-px bg-slate-200" />
                {searchQuery && <span className="text-xs text-cyan-600 font-semibold bg-cyan-50 px-2.5 py-0.5 rounded-full border border-cyan-100">{L(`过滤出 ${jobs.length} 项`, `Filtered ${jobs.length}`)}</span>}
              </div>
              {loading ? (
                <div className="flex items-center justify-center py-16 text-slate-400"><RotateCcw size={16} className="animate-spin mr-2 text-cyan-600" /><span className="text-xs">{L('数据加载中...', 'Loading jobs...')}</span></div>
              ) : jobs.length > 0 && isMobile ? (
                <div data-testid="scheduled-jobs-mobile-list">
                  <MobileCardList>
                    {jobs.map((job) => {
                      const isEnabled = !!job.enabled;
                      const isSystemManaged = job.authorization_mode === 'system';
                      let scopeDesc = describeScope(job.device_scope, job.device_filter, zh);
                      if (job.device_scope === 'composite') {
                        try { const f: unknown = JSON.parse(job.device_filter || '{}'); if (f && typeof f === 'object' && !Array.isArray(f) && (f as CollectionPlanFilters).platform) scopeDesc = `${scopeDesc} · ${(f as CollectionPlanFilters).platform}`; } catch { /* ignore */ }
                      }
                      const scriptLabel = job.script_id ? (availableScripts.find((s) => s.id === job.script_id)?.name || job.script_id) : '';
                      return (
                        <MobileCard
                          key={job.id}
                          title={job.name || '—'}
                          subtitle={scriptLabel || undefined}
                          badge={<span className={`inline-flex whitespace-nowrap rounded-full px-2.5 py-1 text-[11px] font-bold ${isEnabled ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600'}`}>{isEnabled ? L('已启用', 'Enabled') : L('已停用', 'Disabled')}</span>}
                          onClick={() => setDetailJob(job)}
                          actions={(
                            <>
                              <ActionIconButton icon={Eye} label={L('查看详情', 'View details')} className="min-h-9 min-w-9" onClick={() => setDetailJob(job)} />
                              {!isSystemManaged && (
                                <>
                                  <ActionIconButton icon={Pencil} label={L('编辑作业', 'Edit job')} className="min-h-9 min-w-9" onClick={() => openEditModal(job)} />
                                  <ActionIconButton icon={isEnabled ? PowerOff : Power} label={isEnabled ? L('停用作业', 'Disable job') : L('启用作业', 'Enable job')} variant={isEnabled ? 'default' : 'success'} className="min-h-9 min-w-9" onClick={() => void toggleJobEnabled(job)} />
                                  {deleteConfirmId === job.id ? (
                                    <div className="flex items-center gap-1.5">
                                      <button onClick={() => void openDeleteApproval(job)} className="min-h-9 px-2.5 py-1.5 rounded-xl bg-rose-600 text-white text-xs font-bold hover:bg-rose-700 shadow-sm">{L('确认删除', 'Confirm')}</button>
                                      <button onClick={() => setDeleteConfirmId(null)} className="min-h-9 px-2.5 py-1.5 rounded-xl border border-slate-200 text-xs font-semibold text-slate-600 hover:bg-slate-100">{L('取消', 'Cancel')}</button>
                                    </div>
                                  ) : <ActionIconButton icon={Trash2} label={L('删除作业', 'Delete job')} variant="danger" className="min-h-9 min-w-9" onClick={() => setDeleteConfirmId(job.id)} />}
                                </>
                              )}
                            </>
                          )}
                        >
                          <MobileCardField label={L('任务对象', 'Target')} value={scopeDesc} />
                          <MobileCardField label={L('执行周期', 'Schedule')} value={<code className="rounded-md border border-cyan-100 bg-cyan-50 px-2 py-0.5 font-mono text-[11px] font-semibold text-cyan-800">{job.cron_expr || '—'}</code>} />
                          <MobileCardField label={L('修改时间', 'Modified At')} value={<span className="font-mono text-[11px]">{formatJobDateTime(job.updated_at || job.created_at)}</span>} />
                        </MobileCard>
                      );
                    })}
                  </MobileCardList>
                </div>
              ) : jobs.length > 0 ? (
                <div className="flex-1 overflow-auto max-h-[calc(100vh-320px)] rounded-2xl border border-slate-200 bg-white shadow-sm custom-scrollbar">
                  <DataTable className="w-full min-w-[1060px] text-left" exportConfig={{ filename: 'scheduled-jobs', language: zh ? 'zh' : 'en', disabled: jobs.length === 0 }}>
                    <thead className="sticky top-0 z-10 bg-slate-50 text-[11px] font-bold text-slate-500 shadow-[0_1px_0_rgba(15,23,42,0.08)]">
                      <tr>
                        {visibleJobColumnSet.has('name') && <th className="px-4 py-3">{L('作业名称', 'Job Name')}</th>}
                        {visibleJobColumnSet.has('script') && <th className="px-4 py-3">{L('关联脚本', 'Script')}</th>}
                        {visibleJobColumnSet.has('target') && <th className="px-4 py-3">{L('任务对象', 'Target')}</th>}
                        {visibleJobColumnSet.has('schedule') && <th className="px-4 py-3">{L('执行周期（Crontab）', 'Schedule (Crontab)')}</th>}
                        {visibleJobColumnSet.has('status') && <th className="px-4 py-3"><span className="inline-flex items-center">{L('状态', 'Status')}<TableHeaderMultiSelectFilter label={L('状态', 'Status')} language={language} options={[{ value: 'enabled', label: L('已启用', 'Enabled') }, { value: 'disabled', label: L('已停用', 'Disabled') }]} selectedValues={jobStatusFilters} onApply={(v) => { setPage(1); setJobStatusFilters(v); }} /></span></th>}
                        {visibleJobColumnSet.has('updatedBy') && <th className="px-4 py-3">{L('修改人', 'Modified By')}</th>}
                        {visibleJobColumnSet.has('updatedAt') && <th className="px-4 py-3">{L('修改时间', 'Modified At')}</th>}
                        <TableActionHeader className="whitespace-nowrap px-4 py-3">{L('操作', 'Actions')}</TableActionHeader>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 text-xs">
                      {jobs.map((job) => {
                        const isEnabled = !!job.enabled;
                        const isSystemManaged = job.authorization_mode === 'system';
                        let scopeDesc = describeScope(job.device_scope, job.device_filter, zh);
                        if (job.device_scope === 'composite') {
                          try { const f: unknown = JSON.parse(job.device_filter || '{}'); if (f && typeof f === 'object' && !Array.isArray(f) && (f as CollectionPlanFilters).platform) scopeDesc = `${scopeDesc} · ${(f as CollectionPlanFilters).platform}`; } catch { /* ignore */ }
                        }
                        const scriptLabel = job.script_id ? (availableScripts.find((s) => s.id === job.script_id)?.name || job.script_id) : '';
                        return (
                          <tr key={job.id} onClick={() => setDetailJob(job)} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setDetailJob(job); } }} tabIndex={0} data-selected={detailJob?.id === job.id || undefined} aria-selected={detailJob?.id === job.id} className="cursor-pointer transition-colors hover:bg-blue-50/40 focus:outline-none focus-visible:bg-blue-50/50">
                            {visibleJobColumnSet.has('name') && <td className="max-w-[220px] px-4 py-3.5 font-semibold text-slate-800"><span className="block truncate" title={job.name}>{job.name || '—'}</span></td>}
                            {visibleJobColumnSet.has('script') && <td className="max-w-[240px] px-4 py-3.5 text-slate-600">{scriptLabel ? <span className="inline-block max-w-full truncate rounded-md border border-blue-100 bg-blue-50/70 px-2 py-0.5 text-[11px] font-medium text-blue-700" title={scriptLabel}>{scriptLabel}</span> : <span className="text-slate-400">—</span>}</td>}
                            {visibleJobColumnSet.has('target') && <td className="max-w-[230px] px-4 py-3.5 text-slate-600"><span className="block truncate" title={scopeDesc}>{scopeDesc}</span></td>}
                            {visibleJobColumnSet.has('schedule') && <td className="px-4 py-3.5"><code className="whitespace-nowrap rounded-md border border-cyan-100 bg-cyan-50 px-2 py-1 font-mono text-[11px] font-semibold text-cyan-800" title={describeCron(job.cron_expr, zh)}>{job.cron_expr || '—'}</code></td>}
                            {visibleJobColumnSet.has('status') && <td className="px-4 py-3.5"><span className={`inline-flex whitespace-nowrap rounded-full px-2.5 py-1 text-[11px] font-bold ${isEnabled ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600'}`}>{isEnabled ? L('已启用', 'Enabled') : L('已停用', 'Disabled')}</span></td>}
                            {visibleJobColumnSet.has('updatedBy') && <td className="px-4 py-3.5 font-medium text-slate-600">{job.updated_by || job.created_by || '—'}</td>}
                            {visibleJobColumnSet.has('updatedAt') && <td className="whitespace-nowrap px-4 py-3.5 font-mono text-[11px] text-slate-600">{formatJobDateTime(job.updated_at || job.created_at)}</td>}
                            <TableActionCell className="whitespace-nowrap px-4 py-3.5" label={L(`定时作业操作：${job.name}`, `Scheduled job actions: ${job.name}`)} onClick={(e) => e.stopPropagation()}>
                              <ActionIconButton icon={Eye} label={L('查看详情', 'View details')} onClick={() => setDetailJob(job)} />
                              {!isSystemManaged && (
                                <>
                                  <ActionIconButton icon={Pencil} label={L('编辑作业', 'Edit job')} onClick={() => openEditModal(job)} />
                                  <ActionIconButton icon={isEnabled ? PowerOff : Power} label={isEnabled ? L('停用作业', 'Disable job') : L('启用作业', 'Enable job')} variant={isEnabled ? 'default' : 'success'} onClick={() => void toggleJobEnabled(job)} />
                                  {deleteConfirmId === job.id ? (
                                    <div className="flex items-center gap-1.5 ml-1">
                                      <button onClick={() => void openDeleteApproval(job)} className="px-2.5 py-1.5 rounded-xl bg-rose-600 text-white text-xs font-bold hover:bg-rose-700 shadow-sm">{L('确认删除', 'Confirm')}</button>
                                      <button onClick={() => setDeleteConfirmId(null)} className="px-2.5 py-1.5 rounded-xl border border-slate-200 text-xs font-semibold text-slate-600 hover:bg-slate-100">{L('取消', 'Cancel')}</button>
                                    </div>
                                  ) : <ActionIconButton icon={Trash2} label={L('删除作业', 'Delete job')} variant="danger" onClick={() => setDeleteConfirmId(job.id)} />}
                                </>
                              )}
                            </TableActionCell>
                          </tr>
                        );
                      })}
                    </tbody>
                  </DataTable>
                </div>
              ) : (
                <div className="rounded-3xl border-2 border-dashed border-slate-200/80 p-16 text-center bg-white/50">
                  <div className="w-16 h-16 rounded-2xl bg-cyan-50 text-cyan-600 flex items-center justify-center mx-auto mb-4 border border-cyan-100 shadow-sm"><CalendarClock size={32} /></div>
                  <p className="text-base text-slate-800 font-bold">{L('未找到符合条件的定时作业', 'No matching scheduled jobs')}</p>
                  <p className="text-xs text-slate-500 mt-1 mb-6 max-w-md mx-auto leading-relaxed">{L('当前分类或搜索条件下暂无匹配的周期性自动化作业。您可以点击上方重置筛选，或立即创建每日备份与智能巡检任务。', 'No scheduled jobs found matching current filters. Create a new recurring job anytime.')}</p>
                  <button onClick={toggleAddJob} className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-blue-600 text-white text-xs font-bold hover:bg-blue-700 shadow shadow-blue-600/20"><Plus size={16} />{L('新建', 'New')}</button>
                </div>
              )}
            </>
          )}
          {total > 0 && <div className="mt-auto pt-4 border-t border-black/5 bg-white"><Pagination currentPage={page} totalItems={total} itemsPerPage={pageSize} onPageChange={setPage} onItemsPerPageChange={setPageSize} language={language} /></div>}
        </div>
      </div>
      {showAddJob && (
        <JobModal
          isOpen={showAddJob} onClose={closeModal} isEditMode={isEditMode} enablingJobId={enablingJobId} editingJob={editingJob}
          form={form} setForm={setForm} tagFilter={tagFilter} setTagFilter={setTagFilter}
          ipInput={ipInput} setIpInput={setIpInput} ipValidating={ipValidating} ipError={ipError} setIpError={setIpError}
          ipDevices={ipDevices} removeIpDevice={(ip) => setIpDevices((p) => p.filter((d) => d.ip !== ip))} validateAndAddIps={validateAndAddIps}
          presetOpen={presetOpen} setPresetOpen={setPresetOpen} scriptSearch={scriptSearch} setScriptSearch={setScriptSearch}
          showScriptDropdown={showScriptDropdown} setShowScriptDropdown={setShowScriptDropdown} availableScripts={availableScripts} fetchScripts={fetchScripts}
          approverUsername={approval.approver} setApproverUsername={selectApprover} approvers={approvers} approverLoadStatus={approverLoadStatus} refreshApprovers={fetchApprovers}
          approvalMethod={approval.method} setApprovalMethod={(m) => patchApproval({ method: m, token: '', seq: '', code: '', status: 'idle', countdown: 0, deadline: 0, error: '', manifest: null })}
          approvalStatus={approval.status} approvalCountdown={approval.countdown} approvalDeadline={approval.deadline} onApprovalCountdownExpire={expireApprovalCountdown}
          approvalCode={approval.code} approvalSeq={approval.seq} setApprovalCode={(code) => patchApproval({ code })} approvalError={approval.error} setApprovalError={(error) => patchApproval({ error })}
          requestApproval={requestApproval} verifyApproval={verifyApproval} fetchCronPreview={fetchCronPreview}
          submitForm={() => { const err = validateForm(); if (err) { showToast(err, 'error'); return; } void submitJob(isEditMode ? 'UPDATE' : 'CREATE'); }}
          language={language} devices={devices} deviceLoadStatus={deviceLoadStatus} refreshDevices={fetchDevices}
        />
      )}
      <JobDetailModal
        isOpen={!!detailJob} onClose={() => setDetailJob(null)} detailJob={detailJob}
        openScriptManagement={(id) => { setDetailJob(null); navigate({ pathname: '/automation/scripts', search: `?q=${encodeURIComponent(id)}` }); }}
        availableScripts={availableScripts} openEditModal={openEditModal}
        fetchScheduledJobDetail={fetchScheduledJobDetail} fetchScheduledJobRuns={fetchScheduledJobRuns} resolveScheduledJobRun={resolveScheduledJobRun} language={language}
      />
      <CrudModal
        open={Boolean(disableTarget)}
        onClose={closeDisableModal}
        title={disableOperation === 'ENABLE' ? L('启用作业审批', 'Enable Job Approval') : L('停用作业审批', 'Disable Job Approval')}
        description={disableTarget?.name}
        size="sm"
        language={language}
        submitting={approval.status === 'sending' || approval.status === 'verifying' || disableSubmitting}
        submitDisabled={approval.status !== 'verified' || disableSubmitting}
        submitLabel={disableSubmitting ? (disableOperation === 'ENABLE' ? L('正在启用...', 'Enabling...') : L('正在停用...', 'Disabling...')) : (disableOperation === 'ENABLE' ? L('确认启用作业', 'Confirm enable') : L('确认停用作业', 'Confirm disable'))}
        error={approval.error || null}
        onSubmit={executeDisableJob}
      >
        {disableTarget && (
          <div className="space-y-3 text-xs text-slate-700">
            <div className="rounded-xl border border-slate-100 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
              <div className="truncate font-semibold text-slate-800">{disableTarget.action_type} · {disableTarget.device_scope}</div>
              <div className="mt-0.5 font-mono">{disableTarget.cron_expr}</div>
            </div>
            <label className="block space-y-1.5">
              <span className="font-semibold">{L('操作原因', 'Reason')}</span>
              <input value={disableReason} onChange={(e) => setDisableReason(e.target.value)} disabled={approval.status !== 'idle'} className="w-full rounded-xl border border-slate-200 px-3 py-2 outline-none disabled:bg-slate-50" />
            </label>
            {approval.status === 'idle' && (
              <>
                <label className="block space-y-1.5">
                  <span className="font-semibold">{L('选择审批人', 'Approver')}</span>
                  <select value={approval.approver} onChange={(e) => selectApprover(e.target.value)} className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 outline-none">
                    <option value="">{L('选择审批人...', 'Select approver...')}</option>
                    {approvers.map((a) => <option key={a.id} value={a.username}>{a.username}</option>)}
                  </select>
                  {approverLoadStatus === 'loading' && <span className="block text-slate-500">{L('正在加载审批人…', 'Loading approvers…')}</span>}
                  {approverLoadStatus === 'error' && <span className="flex items-center justify-between gap-2 text-rose-700">{L('审批人加载失败，可能是登录或权限问题。', 'Approver loading failed.')}<button type="button" onClick={fetchApprovers} className="shrink-0 font-semibold underline">{L('重试', 'Retry')}</button></span>}
                  {approverLoadStatus === 'loaded' && approvers.length === 0 && <span className="block text-amber-700">{L('当前没有可用审批人。', 'No eligible approvers are available.')}</span>}
                </label>
                {approval.method && (approvers.find((i) => i.username === approval.approver)?.verification_methods.length || 0) > 0 && (
                  <label className="block space-y-1.5">
                    <span className="font-semibold">{L('验证方式', 'Verification method')}</span>
                    <select value={approval.method} onChange={(e) => patchApproval({ method: e.target.value as ApprovalVerificationMethod, token: '', seq: '', code: '', status: 'idle', countdown: 0, deadline: 0, error: '', manifest: null })} className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 outline-none">
                      {approvers.find((i) => i.username === approval.approver)?.verification_methods.map((m) => <option key={m} value={m}>{m === 'mfa' ? 'MFA' : m === 'email' ? L('邮箱', 'Email') : 'Feishu'}</option>)}
                    </select>
                  </label>
                )}
                <button type="button" onClick={() => void requestApproval()} disabled={!approval.approver || !disableReason.trim()} className={`w-full rounded-xl px-4 py-2.5 font-bold text-white disabled:opacity-40 ${disableOperation === 'ENABLE' ? 'bg-cyan-600 hover:bg-cyan-700' : 'bg-amber-600 hover:bg-amber-700'}`}>{L('发送审批验证码', 'Request approval code')}</button>
              </>
            )}
            {approval.status === 'sending' && <div className="rounded-xl bg-slate-50 px-3 py-2 text-slate-600">{L('正在发送验证码...', 'Sending approval code...')}</div>}
            {(approval.status === 'sent' || approval.status === 'verifying') && (
              <div className="space-y-2 rounded-xl border border-slate-100 bg-slate-50 p-3">
                <label className="block font-semibold" htmlFor="scheduled-job-disable-code">{approval.method === 'mfa' ? L('输入审批人的 6 位 MFA 动态码', 'Enter approver’s 6-digit MFA code') : L('输入 6 位工单验证码', 'Enter the 6-digit approval code')}</label>
                <div className="flex gap-2">
                  <input id="scheduled-job-disable-code" value={approval.code} disabled={approval.status === 'verifying'} onChange={(e) => { const c = e.target.value.replace(/\D/g, '').slice(0, 6); patchApproval({ code: c, error: '' }); if (c.length === 6) void verifyApproval(c); }} inputMode="numeric" maxLength={6} className="w-36 rounded-xl border border-slate-200 px-3 py-1.5 text-center font-mono tracking-[0.25em] outline-none focus:border-emerald-500 disabled:bg-slate-100" />
                  {approval.status === 'verifying' && <span className="text-[11px] text-cyan-700">{L('正在验证…', 'Verifying…')}</span>}
                </div>
                {approval.countdown > 0 && <CountdownText deadline={approval.deadline} onExpire={expireApprovalCountdown}>{(s) => <p className="text-slate-500">{L('验证码有效期', 'Code expires in')} {Math.floor(s / 60)}:{String(s % 60).padStart(2, '0')}</p>}</CountdownText>}
              </div>
            )}
            {approval.status === 'verified' && <div className="rounded-xl border border-emerald-100 bg-emerald-50 px-3 py-2 font-semibold text-emerald-800">{L('审批验证通过。', 'Approval verified.')}</div>}
          </div>
        )}
      </CrudModal>
      <DeleteApprovalModal
        isOpen={deleteApprovalOpen} onClose={() => setDeleteApprovalOpen(false)} deleteTarget={deleteTarget}
        deleteReason={deleteReason} setDeleteReason={setDeleteReason} deleteApprover={delApproval.approver} setDeleteApprover={selectDeleteApprover}
        deleteApprovalMethod={delApproval.method} setDeleteApprovalMethod={(m) => patchDelApproval({ method: m, token: '', seq: '', code: '', status: 'idle', countdown: 0, deadline: 0, error: '', manifest: null })}
        deleteStatus={delApproval.status} deleteCountdown={delApproval.countdown} deleteDeadline={delApproval.deadline} onDeleteCountdownExpire={expireDeleteCountdown}
        deleteCode={delApproval.code} setDeleteCode={(code) => patchDelApproval({ code })} deleteError={delApproval.error} setDeleteError={(error) => patchDelApproval({ error })}
        approvers={approvers} approverLoadStatus={approverLoadStatus} refreshApprovers={fetchApprovers}
        requestDeleteApproval={requestDeleteApproval} verifyDeleteApproval={verifyDeleteApproval} executeDeleteJob={executeDeleteJob} language={language}
      />
      <CandidateModal
        isOpen={candidateModalOpen} onClose={() => setCandidateModalOpen(false)} candidateList={candidateList}
        toggleCandidateSelected={(idx) => setCandidateList((p) => p.map((c, i) => (i === idx ? { ...c, selected: !c.selected } : c)))}
        toggleAllCandidates={() => { const allSel = candidateList.length > 0 && candidateList.every((c) => c.selected); setCandidateList((p) => p.map((c) => ({ ...c, selected: !allSel }))); }}
        confirmAddCandidates={() => {
          const sel = candidateList.filter((c) => c.selected); if (!sel.length) return;
          setIpDevices((prev) => { const next = [...prev]; for (const c of sel) if (!next.some((e) => e.ip === c.ip)) next.push({ ip: c.ip, hostname: c.hostname, tags: c.tags }); return next; });
          setIpInput(''); setCandidateModalOpen(false); setCandidateList([]);
        }}
        language={language}
      />
    </div>
  );
};

export default ScheduledJobsTab;

