import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity, Boxes, CheckCircle2, CircleAlert, CloudCog, Copy, Database, Eye, Gauge, Layers3, MoreHorizontal,
  Pencil, Plus, RefreshCw, RotateCcw, Save, Search, ShieldCheck, SlidersHorizontal, TestTube2, Trash2, X,
} from 'lucide-react';
import PageHero from './PageHero';
import Pagination from './Pagination';
import { TableExportMenu } from './ui/TableExportMenu';
import { ListSearchInput, ListToolbar } from './ui/TableListControls';
import { useEscapeClose } from '../hooks/useEscapeClose';
import { buildMonitoringCollectorExportData, buildMonitoringHealthExportData, buildMonitoringModuleExportData, buildMonitoringPlanExportData } from './MonitoringManagementPage.export';

export type MonitoringManagementMode = 'plans' | 'modules' | 'collectors' | 'health';
interface MonitoringManagementPageProps { language: 'zh' | 'en'; mode: MonitoringManagementMode; showToast: (message: string, type?: string) => void; }
interface ModuleRow { id: string; module_key: string; display_name: string; vendor?: string; cli_platform?: string; feature_domain?: string; metric_group?: string; walk_fingerprint?: string; enabled?: boolean | number; built_in?: boolean | number; }
interface VariantRow {
  id: string; module_id: string; variant_key: string; display_name: string; max_repetitions?: number; retries?: number; request_timeout_ms?: number; scrape_timeout_ms?: number;
  supported_platforms?: string[]; supported_models?: string[]; supported_version_scope?: string[]; status?: string; enabled?: boolean | number;
  oid_config?: Record<string, unknown>; oid_config_json?: string; mib_bundle_id?: string; generator_version?: string; generator_config_hash?: string; mib_hash?: string;
}
type CollectorProbeState = 'NOT_INITIALIZED' | 'CONFIG_PENDING' | 'SERVICE_OFFLINE' | 'NO_TARGETS' | 'WAITING_FOR_TARGETS' | 'WAITING_FIRST_SCRAPE' | 'HEALTHY' | 'DEGRADED' | 'FAILED' | 'UNKNOWN' | 'DISABLED';
interface CollectorProbe {
  state?: CollectorProbeState; checked_at?: string | null; target_count?: number | null; healthy_count?: number | null; failed_count?: number | null; waiting_count?: number | null;
  last_scrape_at?: string | null; error_code?: string | null;
  hardware_poller?: { state?: string; last_completed_at?: string | null; last_successful?: number; last_failed?: number; queue?: { pending?: number; running?: number; failed?: number; completed?: number } } | null;
}
interface CollectorConfigVersionRow { id: string; collector_id: string; config_version: number; status: string; checksum?: string; created_at?: string | null; applied_at?: string | null; rolled_back_at?: string | null; manifest?: { assignment_count?: number; server_target_count?: number }; }
interface CollectorRow {
  id: string; name: string; code: string; site_id?: string; management_address?: string; remote_write_endpoint?: string; status?: string; runtime_status?: string;
  runtime_probe?: string; runtime_checked_at?: string | null; runtime_components?: Record<string, string>; last_heartbeat_at?: string | null; collector_type?: string;
  enabled?: boolean | number; last_config_version?: number | null; last_config_status?: string; last_config_applied_at?: string | null; max_concurrency?: number; collection_probe?: CollectorProbe | null;
}
interface PlanRow {
  id: string; name: string; cli_platform?: string; description?: string;
  config?: { modules?: Array<Record<string, unknown>>; target_ips?: string[]; target_scope?: Record<string, unknown> };
  enabled?: boolean | number; created_at?: string; updated_at?: string; is_canonical?: boolean;
  coverage?: { target_count?: number; unmatched_online_devices?: number; variant_hits?: Record<string, number> };
}
interface PlanTestResult { valid?: boolean; errors?: string[]; warnings?: string[]; module_count?: number; target_count?: number | null; targets?: Array<{ id?: string; hostname?: string; ip_address?: string; platform?: string }>; }
type TargetScopeMode = 'all' | 'composite' | 'ip' | 'model' | 'site' | 'role' | 'tag';
interface TargetScopeForm { mode: TargetScopeMode; site: string; role: string; category: string; platform: string; model: string; ips: string; tagIds: string; }
interface PlanFormState { name: string; cli_platform: string; description: string; config: string; enabled: boolean; }
interface ScopeOption { value: string; label?: string; count?: number; }
interface ScopeOptions { sites: ScopeOption[]; roles: ScopeOption[]; categories: ScopeOption[]; platforms: ScopeOption[]; }
interface PlanModuleEntry { module: string; variant: string; enabled: boolean; interval: string; scrape_timeout: string; vendor?: string | string[]; platform?: string | string[]; }
interface HealthItem { assignment_id?: string; asset_id?: string; collector_id?: string; module_variant_id?: string; status?: string; error_code?: string | null; age_seconds?: number | null; interval_seconds?: number; device_health?: string; last_attempt_at?: string | null; duration_ms?: number | null; consecutive_failures?: number; }
interface HealthPayload { items?: HealthItem[]; summary?: { total?: number; healthy?: number; health_ratio?: number; by_status?: Record<string, number> }; }
interface StorageProtectionSettings { managed: boolean; min_free_disk_space_bytes: number; active_min_free_disk_space_bytes: number | null; runtime_state: string; runtime_error_code?: string | null; last_restart_at?: string | null; env_sync_ready: boolean; env_sync_state: string; env_sync_request_id?: string | null; env_sync_error_code?: string | null; request_id?: string | null; }
type VariantJsonValidation = { state: 'idle' | 'valid' | 'invalid'; message: string; config?: Record<string, unknown> };
type MonitoringAction = (path: string, method?: string, body?: unknown) => Promise<boolean>;
type CollectorRequestResult = { ok: true; payload: Record<string, unknown> } | { ok: false; error: string; status?: number; detail?: unknown };
type CollectorRequest = (path: string, method?: string, body?: unknown) => Promise<CollectorRequestResult>;
type MonitoringApiRequest = (path: string, init?: RequestInit) => Promise<unknown>;
type CollectorOperationKind = 'compile' | 'publish' | 'rollback' | 'validate' | 'test';
type CollectorNotice = { tone: 'loading' | 'success' | 'warning' | 'error'; message: string };

const EMPTY_TARGET_SCOPE: TargetScopeForm = { mode: 'all', site: '', role: '', category: '', platform: '', model: '', ips: '', tagIds: '' };
const sanitizeSecondsDigits = (raw: string) => String(raw || '').replace(/\D+/g, '');
const parseDurationToSecondsDigits = (raw: unknown, fallback: string) => {
  const txt = String(raw ?? '').trim();
  const m = txt.match(/^(\d+(?:\.\d+)?)\s*([smh]?)$/i);
  if (!m) return fallback;
  const unit = ({ '': 1, s: 1, m: 60, h: 3600 } as Record<string, number>)[m[2].toLowerCase()] || 1;
  const secs = Math.round(Number(m[1]) * unit);
  return Number.isFinite(secs) && secs > 0 ? String(secs) : fallback;
};
const MODULE_FORM_DEFAULT = { module_key: '', display_name: '', vendor: 'generic', cli_platform: 'generic', feature_domain: '', metric_group: 'interface', walk_fingerprint: '', description: '', enabled: true };
const VARIANT_FORM_DEFAULT = { variant_key: '', display_name: '', max_repetitions: '25', retries: '2', request_timeout_ms: '45000', scrape_timeout_ms: '45000', supported_platforms: '', supported_models: '', supported_version_scope: '', status: 'DRAFT', enabled: true, oid_config: '{\n  "walk": [],\n  "get": [],\n  "metrics": []\n}' };
const COLLECTOR_FORM_DEFAULT = { name: '', code: '', site_id: '', collector_type: 'LOCAL', management_address: '', remote_write_endpoint: '', enabled: true };
type VariantFormState = typeof VARIANT_FORM_DEFAULT;

const authHeaders = (): Record<string, string> => { const t = localStorage.getItem('netops_token'); return t ? { Authorization: `Bearer ${t}` } : {}; };
const enabled = (v: unknown) => v === true || v === 1 || v === '1';
const formatGiB = (b: number | null | undefined) => (typeof b === 'number' && Number.isFinite(b) && b >= 0 ? `${(b / (1024 ** 3)).toFixed(2)} GiB` : '—');
const formatPlanDate = (v: string | undefined, zh: boolean) => { if (!v) return '—'; const d = new Date(v); return Number.isNaN(d.getTime()) ? '—' : new Intl.DateTimeFormat(zh ? 'zh-CN' : 'en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }).format(d); };
const safeCollectorErrorCode = (v: unknown) => { const n = String(v || '').trim().toUpperCase(); return /^[A-Z0-9][A-Z0-9_:-]{0,63}$/.test(n) ? n : '—'; };

const variantOidConfig = (v: VariantRow): Record<string, unknown> => {
  if (v.oid_config && typeof v.oid_config === 'object') return v.oid_config;
  try { const p = JSON.parse(String(v.oid_config_json || '{}')); return p && typeof p === 'object' ? p : {}; } catch { return {}; }
};
const variantOidCount = (v: VariantRow) => {
  const c = variantOidConfig(v);
  return { walks: Array.isArray(c.walk) ? c.walk.length : 0, gets: Array.isArray(c.get) ? c.get.length : 0, metrics: Array.isArray(c.metrics) ? c.metrics.length : 0 };
};
const variantToForm = (v: VariantRow): VariantFormState => ({
  ...VARIANT_FORM_DEFAULT, variant_key: v.variant_key || '', display_name: v.display_name || '',
  max_repetitions: String(v.max_repetitions ?? 25), retries: String(v.retries ?? 2),
  request_timeout_ms: String(v.request_timeout_ms ?? 45000), scrape_timeout_ms: String(v.scrape_timeout_ms ?? 45000),
  supported_platforms: (v.supported_platforms || []).join(', '), supported_models: (v.supported_models || []).join(', '),
  supported_version_scope: (v.supported_version_scope || []).join(', '), status: String(v.status || 'DRAFT'),
  enabled: enabled(v.enabled), oid_config: JSON.stringify(variantOidConfig(v), null, 2),
});

const parseVariantOidConfig = (raw: string, zh: boolean): VariantJsonValidation => {
  let parsed: unknown;
  try { parsed = JSON.parse(raw || '{}'); } catch (r) { const d = r instanceof Error ? r.message : String(r); return { state: 'invalid', message: zh ? `JSON 格式错误：${d}` : `Invalid JSON: ${d}` }; }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return { state: 'invalid', message: zh ? 'JSON 顶层必须是对象。' : 'The JSON root must be an object.' };
  const cfg = parsed as Record<string, unknown>;
  for (const k of ['walk', 'get', 'metrics'] as const) if (cfg[k] !== undefined && !Array.isArray(cfg[k])) return { state: 'invalid', message: zh ? `${k} 必须是数组。` : `${k} must be an array.` };
  const walks = Array.isArray(cfg.walk) ? cfg.walk : [], gets = Array.isArray(cfg.get) ? cfg.get : [], metrics = Array.isArray(cfg.metrics) ? cfg.metrics : [];
  if (!walks.length && !gets.length) return { state: 'invalid', message: zh ? '至少配置一个 walk 或 get OID。' : 'Configure at least one walk or get OID.' };
  if (!metrics.length) return { state: 'invalid', message: zh ? '至少配置一个指标。' : 'Configure at least one metric.' };
  const oidRe = /^(?:\.?\d+(?:\.\d+)+|[A-Za-z][A-Za-z0-9_-]*::[A-Za-z][A-Za-z0-9_-]*(?:\.\d+)*)$/, nameRe = /^[a-zA-Z_:][a-zA-Z0-9_:]*$/;
  const badOid = [...walks, ...gets].find((v) => typeof v !== 'string' || !oidRe.test(v.trim()));
  if (badOid !== undefined) return { state: 'invalid', message: zh ? `OID 格式无效：${String(badOid)}` : `Invalid OID: ${String(badOid)}` };
  if (metrics.some((m) => !m || typeof m !== 'object' || Array.isArray(m) || typeof (m as any).name !== 'string' || !nameRe.test((m as any).name.trim()) || typeof (m as any).oid !== 'string' || !oidRe.test((m as any).oid.trim()))) {
    return { state: 'invalid', message: zh ? '每个指标都必须包含合法的 name 和 OID。' : 'Each metric must include a valid name and OID.' };
  }
  return { state: 'valid', config: cfg, message: zh ? `JSON 格式正确 · ${walks.length + gets.length} 个 OID · ${metrics.length} 个指标` : `JSON is valid · ${walks.length + gets.length} OIDs · ${metrics.length} metrics` };
};

const statusTone = (status?: string) => {
  const n = String(status || '').toUpperCase();
  if (['OK', 'ONLINE', 'PUBLISHED', 'APPLIED', 'SUCCESS', 'PASS', 'TESTED'].includes(n)) return 'text-emerald-700 bg-emerald-50 border-emerald-200';
  if (['FAILED', 'OFFLINE', 'MISMATCH', 'ERROR'].includes(n)) return 'text-rose-700 bg-rose-50 border-rose-200';
  return 'text-amber-700 bg-amber-50 border-amber-200';
};
const STATUS_ZH: Record<string, string> = { PUBLISHED: '已发布', TESTED: '已测试', DRAFT: '草稿', ENABLED: '已启用', DISABLED: '已停用', ONLINE: '在线', OFFLINE: '离线', OK: '正常', PASS: '通过', SUCCESS: '成功', FAILED: '失败', ERROR: '异常', UNKNOWN: '未知', COMPILED: '已编译', APPLIED: '已应用' };
const displayStatus = (s: string | undefined, zh: boolean) => { const n = String(s || '').toUpperCase(); return zh ? (STATUS_ZH[n] || n || '未知') : (n || 'UNKNOWN'); };
const displayCollectorType = (t: string | undefined, zh: boolean) => { const n = String(t || 'LOCAL').toUpperCase(); return zh ? (({ LOCAL: '本地', REMOTE: '远程', EDGE: '边缘' } as Record<string, string>)[n] || n) : n; };
const collectorProbeTone = (state: unknown) => {
  const n = String(state || '').trim().toUpperCase();
  if (n === 'HEALTHY') return 'border-emerald-200 bg-emerald-50 text-emerald-700';
  if (n === 'DEGRADED') return 'border-amber-200 bg-amber-50 text-amber-700';
  if (['SERVICE_OFFLINE', 'FAILED'].includes(n)) return 'border-rose-200 bg-rose-50 text-rose-700';
  if (['UNKNOWN', 'DISABLED'].includes(n)) return 'border-slate-200 bg-slate-50 text-slate-600';
  return 'border-blue-200 bg-blue-50 text-blue-700';
};
const PROBE_LABELS: Record<string, [string, string]> = {
  NOT_INITIALIZED: ['待初始化', 'Setup pending'], CONFIG_PENDING: ['待同步', 'Sync pending'], SERVICE_OFFLINE: ['服务离线', 'Service offline'],
  NO_TARGETS: ['无目标', 'No targets'], WAITING_FOR_TARGETS: ['待采集', 'Waiting'], WAITING_FIRST_SCRAPE: ['待采集', 'Waiting'],
  HEALTHY: ['采集正常', 'Healthy'], DEGRADED: ['部分异常', 'Degraded'], FAILED: ['采集失败', 'Failed'], UNKNOWN: ['状态未知', 'Unknown'], DISABLED: ['已停用', 'Disabled'],
};
const summarizeCollector = (c: CollectorRow, zh: boolean) => {
  const state = enabled(c.enabled) ? String(c.collection_probe?.state || 'UNKNOWN').trim().toUpperCase() : 'DISABLED';
  const cnt = (v: number | null | undefined) => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? Math.trunc(v) : null);
  const tot = cnt(c.collection_probe?.target_count), ok = cnt(c.collection_probe?.healthy_count), fail = cnt(c.collection_probe?.failed_count);
  const detail = state === 'HEALTHY' && tot !== null ? (zh ? `${ok ?? tot} 个目标正常` : `${ok ?? tot} targets healthy`)
    : state === 'DEGRADED' && tot !== null ? (zh ? `${ok ?? 0}/${tot} 正常 · ${fail ?? 0} 异常` : `${ok ?? 0}/${tot} healthy · ${fail ?? 0} failed`)
    : state === 'FAILED' && fail !== null ? (zh ? `${fail} 个目标失败` : `${fail} targets failed`) : '';
  return { label: (PROBE_LABELS[state] || PROBE_LABELS.UNKNOWN)[zh ? 0 : 1], detail, tone: collectorProbeTone(state) };
};

const getScopeInfo = (plan: PlanRow, zh: boolean): [string, string] => {
  const s = plan.config?.target_scope;
  if (!s) return [zh ? '全部在线设备' : 'All online devices', zh ? '未设置额外筛选条件' : 'No additional filters'];
  const m = String(s.mode || ''), vals = (Array.isArray(s.values) ? s.values : [s.value]).filter(Boolean);
  if (m === 'ip') return [zh ? `指定 ${Array.isArray(s.values) ? s.values.length : 0} 个地址` : `${Array.isArray(s.values) ? s.values.length : 0} addresses`, (Array.isArray(s.values) ? s.values : []).join(', ') || (zh ? '未填写地址' : 'No addresses')];
  if (m === 'model') return [zh ? `按型号：${vals.join(', ') || '—'}` : `Models: ${vals.join(', ') || '—'}`, vals.join(', ') || (zh ? '未填写型号' : 'No models')];
  if (m === 'site') return [`${zh ? '站点' : 'Site'}: ${String(s.value || '—')}`, String(s.value || '—')];
  if (m === 'role') return [`${zh ? '角色' : 'Role'}: ${String(s.value || '—')}`, String(s.value || '—')];
  if (m === 'tag') return [zh ? '按标签匹配' : 'Tag matching', (Array.isArray(s.tag_ids) ? s.tag_ids : []).join(', ') || (zh ? '未填写标签' : 'No tags')];
  if (m === 'composite') {
    const f = s.filters && typeof s.filters === 'object' ? s.filters as Record<string, unknown> : {};
    return [zh ? '复合条件筛选' : 'Combined filters', Object.entries(f).filter(([, v]) => v).map(([k, v]) => `${k}: ${String(v)}`).join(' · ') || (zh ? '未填写筛选条件' : 'No filters')];
  }
  return [zh ? '全部在线设备' : 'All online devices', zh ? '全部在线设备' : 'All online devices'];
};
const planScopeLabel = (plan: PlanRow, zh: boolean) => getScopeInfo(plan, zh)[0];
const planScopeDetails = (plan: PlanRow, zh: boolean) => getScopeInfo(plan, zh)[1];

function usePagedList<T>(items: T[], resetDeps: unknown[]) {
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const totalPages = Math.max(1, Math.ceil(items.length / pageSize));
  useEffect(() => { setPage(1); }, [pageSize, ...resetDeps]);
  useEffect(() => { setPage((c) => Math.min(c, totalPages)); }, [totalPages]);
  return { page, setPage, pageSize, setPageSize, paged: items.slice((page - 1) * pageSize, page * pageSize) };
}

const VariantMetaText: React.FC<{ variant: VariantRow; zh: boolean }> = ({ variant: v, zh }) => {
  const oc = variantOidCount(v);
  return <p className="mt-2 text-[10px] text-slate-500">{v.request_timeout_ms}ms 请求 · {v.scrape_timeout_ms}ms 采集 · 最大重复 {v.max_repetitions} · OID {oc.walks + oc.gets} · 指标 {oc.metrics} · {v.mib_bundle_id || (zh ? '自定义 OID' : 'Custom OID')}</p>;
};
const VariantCard: React.FC<{ variant: VariantRow; zh: boolean; actions: React.ReactNode; showScope?: boolean }> = ({ variant: v, zh, actions, showScope }) => (
  <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
    <div className="flex items-start justify-between gap-2">
      <div className="min-w-0"><p className="text-xs font-bold text-slate-800">{v.display_name}</p><p className="mt-1 font-mono text-[10px] text-cyan-700">{v.variant_key}</p></div>
      <div className="flex shrink-0 flex-wrap items-center justify-end gap-1.5">{actions}</div>
    </div>
    <VariantMetaText variant={v} zh={zh} />
    {showScope && (v.supported_platforms?.length || v.supported_models?.length || v.supported_version_scope?.length) && (
      <div className="mt-2 flex flex-wrap gap-1 text-[9px]">
        <span className="font-semibold text-slate-500">{zh ? '适配：' : 'Scope:'}</span>
        {v.supported_platforms?.map((x) => <span key={`p-${x}`} className="rounded bg-cyan-500/10 px-1.5 py-0.5 font-mono text-cyan-700">{x}</span>)}
        {v.supported_models?.map((x) => <span key={`m-${x}`} className="rounded bg-violet-500/10 px-1.5 py-0.5 font-mono text-violet-700">{x}</span>)}
        {v.supported_version_scope?.map((x) => <span key={`v-${x}`} className="rounded bg-amber-500/10 px-1.5 py-0.5 font-mono text-amber-700">{x}</span>)}
      </div>
    )}
    <OidConfigPreview variant={v} zh={zh} />
  </div>
);
const StatusFilterSelect: React.FC<{ zh: boolean; value: 'all' | 'enabled' | 'disabled'; onChange: (v: 'all' | 'enabled' | 'disabled') => void }> = ({ zh, value, onChange }) => (
  <select value={value} onChange={(e) => onChange(e.target.value as 'all' | 'enabled' | 'disabled')} className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700">
    <option value="all">{zh ? '全部状态' : 'All status'}</option><option value="enabled">{zh ? '已启用' : 'Enabled'}</option><option value="disabled">{zh ? '已停用' : 'Disabled'}</option>
  </select>
);
const ModalBackdrop: React.FC<{ closeLabel: string; onClose: () => void; children: React.ReactNode }> = ({ closeLabel, onClose, children }) => (
  <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/35 p-2 sm:p-4">
    <button type="button" aria-label={closeLabel} onClick={onClose} className="absolute inset-0 cursor-default" />
    {children}
  </div>
);

const MonitoringManagementPage: React.FC<MonitoringManagementPageProps> = ({ language, mode, showToast }) => {
  const zh = language === 'zh';
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const loadController = useRef<AbortController | null>(null);
  const [modules, setModules] = useState<ModuleRow[]>([]);
  const [variants, setVariants] = useState<VariantRow[]>([]);
  const [collectors, setCollectors] = useState<CollectorRow[]>([]);
  const [plans, setPlans] = useState<PlanRow[]>([]);
  const [planPreview, setPlanPreview] = useState<PlanRow | null>(null);
  const [planTestResults, setPlanTestResults] = useState<Record<string, PlanTestResult>>({});
  const [testingPlanId, setTestingPlanId] = useState<string | null>(null);
  const [applyingPlanId, setApplyingPlanId] = useState<string | null>(null);
  const [scopeOptions, setScopeOptions] = useState<ScopeOptions>({ sites: [], roles: [], categories: [], platforms: [] });
  const [health, setHealth] = useState<HealthPayload>({});
  const [editingPlanId, setEditingPlanId] = useState<string | null>(null);
  const [planEditorOpen, setPlanEditorOpen] = useState(false);
  const [planModuleEntries, setPlanModuleEntries] = useState<PlanModuleEntry[]>([]);
  const [planFormError, setPlanFormError] = useState('');
  const [targetScope, setTargetScope] = useState<TargetScopeForm>({ ...EMPTY_TARGET_SCOPE });
  const [planForm, setPlanForm] = useState<PlanFormState>({ name: '', cli_platform: '', description: '', config: '{\n  "modules": []\n}', enabled: true });

  const request = useCallback(async (path: string, init?: RequestInit) => {
    const res = await fetch(path, { ...init, headers: { ...authHeaders(), ...(init?.headers || {}), ...(init?.body ? { 'Content-Type': 'application/json' } : {}) } });
    const payload = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(typeof payload?.detail === 'string' ? payload.detail : JSON.stringify(payload?.detail || payload || res.statusText)) as Error & { status?: number; detail?: unknown };
      err.status = res.status; err.detail = payload?.detail; throw err;
    }
    return payload;
  }, []);

  const load = useCallback(async (options: { silent?: boolean } = {}) => {
    const isCol = mode === 'collectors', silent = options.silent === true && isCol;
    if (silent && loadController.current) return;
    loadController.current?.abort();
    const controller = new AbortController();
    loadController.current = controller;
    const { signal } = controller;
    const read = (path: string) => request(path, { signal });
    if (!silent) { setLoading(true); setError(''); }
    try {
      if (mode === 'modules') {
        const [m, v] = await Promise.all([read('/api/monitoring/modules'), read('/api/monitoring/module-variants')]);
        if (signal.aborted) return;
        setModules(Array.isArray(m?.items) ? m.items : []); setVariants(Array.isArray(v?.items) ? v.items : []);
      } else if (isCol) {
        const p = await read('/api/monitoring/collectors');
        if (signal.aborted) return;
        setCollectors(Array.isArray(p?.items) ? p.items : []); setError('');
      } else if (mode === 'plans') {
        const [p, opt, m, v] = await Promise.all([read('/api/monitoring/collection-plans'), read('/api/collection-plans/bulk-options'), read('/api/monitoring/modules'), read('/api/monitoring/module-variants')]);
        if (signal.aborted) return;
        setPlans(Array.isArray(p?.items) ? p.items : []); setModules(Array.isArray(m?.items) ? m.items : []); setVariants(Array.isArray(v?.items) ? v.items : []);
        const d = opt?.data || opt || {};
        setScopeOptions({ sites: Array.isArray(d.sites) ? d.sites : [], roles: Array.isArray(d.roles) ? d.roles : [], categories: Array.isArray(d.categories) ? d.categories : [], platforms: Array.isArray(d.platforms) ? d.platforms : [] });
      } else {
        const result = await read('/api/monitoring/collection-health');
        if (signal.aborted) return;
        setHealth(result);
      }
    } catch (r) {
      if (signal.aborted) return;
      const st = typeof r === 'object' && r !== null && 'status' in r ? Number((r as { status?: unknown }).status) : undefined;
      if (st === 401 || st === 403) { setCollectors([]); setPlans([]); setModules([]); setVariants([]); setHealth({}); }
      setError(st === 401 ? (zh ? '登录状态已失效，请重新登录。' : 'Your session has expired. Sign in again.') : st === 403 ? (zh ? '没有查看此监控数据的权限。' : 'You do not have permission to view this monitoring data.') : r instanceof Error ? r.message : String(r));
    } finally {
      if (loadController.current === controller) {
        loadController.current = null;
        if (!silent) setLoading(false);
      }
    }
  }, [mode, request, zh]);

  useEffect(() => {
    void load();
    return () => { loadController.current?.abort(); loadController.current = null; };
  }, [load]);
  useEffect(() => {
    if (mode !== 'collectors') return;
    const t = window.setInterval(() => { if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return; void load({ silent: true }); }, 30_000);
    return () => window.clearInterval(t);
  }, [load, mode]);

  const runAction = useCallback(async (path: string, method = 'POST', body?: unknown) => {
    try { await request(path, { method, body: body === undefined ? undefined : JSON.stringify(body) }); showToast(zh ? '操作已完成' : 'Action completed', 'success'); await load(); return true; }
    catch (r) { showToast(r instanceof Error ? r.message : String(r), 'error'); return false; }
  }, [load, request, showToast, zh]);

  const runCollectorRequest = useCallback(async (path: string, method = 'POST', body?: unknown): Promise<CollectorRequestResult> => {
    try { const payload = await request(path, { method, body: body === undefined ? undefined : JSON.stringify(body) }); await load(); return { ok: true, payload: payload && typeof payload === 'object' ? payload as Record<string, unknown> : {} }; }
    catch (r) { const e = r as Error & { status?: number; detail?: unknown }; return { ok: false, error: r instanceof Error ? r.message : String(r), status: e?.status, detail: e?.detail }; }
  }, [load, request]);

  const resetPlanForm = () => { setEditingPlanId(null); setPlanEditorOpen(false); setTargetScope({ ...EMPTY_TARGET_SCOPE }); setPlanModuleEntries([]); setPlanFormError(''); setPlanForm({ name: '', cli_platform: '', description: '', config: '{\n  "modules": []\n}', enabled: true }); };
  const editPlan = (plan: PlanRow) => {
    setEditingPlanId(plan.id); setPlanEditorOpen(true); setPlanFormError('');
    setPlanModuleEntries(Array.isArray(plan.config?.modules) ? plan.config.modules.map((e) => ({ module: String(e.module || e.module_key || ''), variant: String(e.variant || e.variant_key || ''), enabled: e.enabled !== false, interval: parseDurationToSecondsDigits(e.interval ?? e.interval_seconds, '60'), scrape_timeout: parseDurationToSecondsDigits(e.scrape_timeout ?? e.scrape_timeout_seconds, '45'), vendor: e.vendor as string | string[] | undefined, platform: e.platform as string | string[] | undefined })) : []);
    const raw = plan.config?.target_scope as Record<string, unknown> | undefined, legacyIps = plan.config?.target_ips || [], sm = String(raw?.mode || (legacyIps.length ? 'ip' : 'all')) as TargetScopeMode, f = (raw?.filters as Record<string, unknown> | undefined) || {};
    setPlanForm({ name: plan.name || '', cli_platform: plan.cli_platform || '', description: plan.description || '', config: JSON.stringify(plan.config || { modules: [] }, null, 2), enabled: enabled(plan.enabled) });
    const rawModels = sm === 'model' ? (Array.isArray(raw?.values) ? raw.values.join(', ') : String(raw?.value || '')) : String(f.model || '');
    setTargetScope({ mode: ['all', 'composite', 'ip', 'model', 'site', 'role', 'tag'].includes(sm) ? sm : 'all', site: String(sm === 'site' ? (raw?.value || '') : (f.site || '')), role: String(sm === 'role' ? (raw?.value || '') : (f.role || '')), category: String(f.category || ''), platform: String(f.platform || ''), model: rawModels, ips: Array.isArray(raw?.values) && sm === 'ip' ? raw.values.join('\n') : legacyIps.join('\n'), tagIds: Array.isArray(raw?.tag_ids) ? raw.tag_ids.join(',') : '' });
  };
  const serializeTargetScope = () => {
    const split = (s: string) => s.split(/[\n,;]+/).map((v) => v.trim()).filter(Boolean);
    if (targetScope.mode === 'ip') { const values = split(targetScope.ips); return values.length ? { mode: 'ip', values } : undefined; }
    if (targetScope.mode === 'model') { const values = split(targetScope.model); return values.length ? { mode: 'model', values } : undefined; }
    if (targetScope.mode === 'site' && targetScope.site) return { mode: 'site', value: targetScope.site };
    if (targetScope.mode === 'role' && targetScope.role) return { mode: 'role', value: targetScope.role };
    if (targetScope.mode === 'tag') { const tag_ids = split(targetScope.tagIds); return tag_ids.length ? { mode: 'tag', tag_ids, match_mode: 'all' } : undefined; }
    if (targetScope.mode === 'composite') { const filters = { site: targetScope.site, role: targetScope.role, category: targetScope.category, platform: targetScope.platform, model: targetScope.model.trim() }; return Object.values(filters).some(Boolean) ? { mode: 'composite', filters } : undefined; }
    return undefined;
  };
  const savePlan = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      if (!planModuleEntries.length) throw new Error(zh ? '至少添加一个采集模块。' : 'Add at least one collection module.');
      const parseIntSec = (v: string) => (/^\d+$/.test(String(v || '').trim()) ? Number(String(v).trim()) : NaN);
      const serializedModules = planModuleEntries.map((x) => {
        const iv = parseIntSec(x.interval);
        const to = parseIntSec(x.scrape_timeout);
        if (!x.module || !x.variant || !Number.isInteger(iv) || !Number.isInteger(to) || iv < 1 || to < 1 || to >= iv) {
          throw new Error(zh ? '请检查模块、Variant、采集间隔与超时：只允许正整数秒，且超时必须小于采集间隔。' : 'Check module, variant, interval, and timeout: positive integer seconds only, and timeout must be less than interval.');
        }
        return { ...x, interval: `${iv}s`, scrape_timeout: `${to}s` };
      });
      const config = { modules: serializedModules, ...(JSON.parse(planForm.config || '{}') || {}) };
      config.modules = serializedModules; delete config.target_ips; delete config.target_scope;
      const scope = serializeTargetScope();
      if (!editingPlanId && targetScope.mode !== 'all' && !scope) {
        throw new Error(zh ? '请填写目标设备筛选条件（例如型号关键字或 IP 地址）。' : 'Please specify target device criteria (e.g. model pattern or IP addresses).');
      }
      if (scope) config.target_scope = scope;
      const saved = await request(editingPlanId ? `/api/monitoring/collection-plans/${editingPlanId}` : '/api/monitoring/collection-plans', { method: editingPlanId ? 'PUT' : 'POST', body: JSON.stringify({ ...planForm, config }) });
      const savedId = String(saved?.id || editingPlanId || '');
      if (!savedId) throw new Error(zh ? '保存成功但未返回计划 ID。' : 'The saved plan did not return an id.');
      try { await request(`/api/monitoring/collection-plans/${encodeURIComponent(savedId)}/apply`, { method: 'POST' }); showToast(zh ? '计划已保存并生效' : 'Plan saved and applied', 'success'); }
      catch (ar) { const m = ar instanceof Error ? ar.message : String(ar); showToast(zh ? `计划已保存，但生效失败：${m}` : `Plan saved, but apply failed: ${m}`, 'error'); }
      await load(); resetPlanForm();
    } catch (r) { const m = r instanceof Error ? r.message : (zh ? 'Plan 配置无效' : 'Plan configuration is invalid'); setPlanFormError(m); showToast(m, 'error'); }
  };
  const compileTestPlan = async (planId: string) => {
    setTestingPlanId(planId);
    try {
      const r = await request(`/api/monitoring/collection-plans/${planId}/compile-test`, { method: 'POST' });
      setPlanTestResults((p) => ({ ...p, [planId]: r }));
      if (r?.valid) {
        const warnCnt = Array.isArray(r?.warnings) ? r.warnings.length : 0;
        showToast(warnCnt > 0 ? (zh ? `校验通过（含 ${warnCnt} 条已停用旧模块提示）` : `Validation passed (${warnCnt} deprecation notices)`) : (zh ? '计划编译校验通过' : 'Plan validation passed'), 'success');
      } else {
        const firstErr = Array.isArray(r?.errors) && r.errors.length ? `：${r.errors.slice(0, 2).join(', ')}` : '';
        showToast(zh ? `计划校验发现 ${r?.errors?.length || 1} 项问题${firstErr}` : `Plan validation found ${r?.errors?.length || 1} issue(s)${firstErr}`, 'error');
      }
    } catch (r) { const m = r instanceof Error ? r.message : String(r); setPlanTestResults((p) => ({ ...p, [planId]: { valid: false, errors: [m] } })); showToast(m, 'error'); }
    finally { setTestingPlanId(null); }
  };
  const applyPlan = async (planId: string) => {
    setApplyingPlanId(planId);
    try {
      const r = await request(`/api/monitoring/collection-plans/${encodeURIComponent(planId)}/apply`, { method: 'POST' });
      const cols = Array.isArray(r?.collectors) ? r.collectors : [];
      const versions = cols.map((c: any) => (c?.config_version != null ? `v${c.config_version}` : '')).filter(Boolean).join('/');
      const totalTasks = cols.reduce((acc: number, c: any) => acc + Number(c?.assignment_count || 0), 0);
      const summary = cols.length > 0 ? (zh ? `计划已发布生效：${cols.length} 个采集器${versions ? ` · ${versions}` : ''} · ${totalTasks} 个采集任务` : `Plan published: ${cols.length} collector(s)${versions ? ` · ${versions}` : ''} · ${totalTasks} tasks`) : (zh ? '计划已发布生效' : 'Plan published');
      showToast(summary, 'success');
      await load();
    } catch (r) {
      const m = r instanceof Error ? r.message : (typeof r === 'object' && r !== null ? JSON.stringify(r) : String(r));
      showToast(zh ? `发布生效失败：${m}` : `Publish failed: ${m}`, 'error');
    } finally { setApplyingPlanId(null); }
  };
  const viewPlan = async (plan: PlanRow) => {
    try { const r = await request(`/api/monitoring/collection-plans/${encodeURIComponent(plan.id)}/preview`); setPlanPreview(r?.plan || plan); }
    catch (r) { showToast(r instanceof Error ? r.message : String(r), 'error'); }
  };
  const deletePlan = async (plan: PlanRow) => {
    if (!window.confirm(zh ? `确定删除“${plan.name}”吗？该计划生成的采集分配也会一并删除。` : `Delete “${plan.name}”? Its generated collection assignments will also be removed.`)) return;
    try {
      await request(`/api/monitoring/collection-plans/${plan.id}`, { method: 'DELETE' });
      if (editingPlanId === plan.id) resetPlanForm();
      if (planPreview?.id === plan.id) setPlanPreview(null);
      showToast(zh ? '计划已删除' : 'Plan deleted', 'success'); await load();
    } catch (r) { showToast(r instanceof Error ? r.message : String(r), 'error'); }
  };
  const planVariantOptions = (mk: string) => { if (!mk) return []; const mr = modules.find((i) => i.module_key === mk || i.id === mk); return variants.filter((i) => !mr || i.module_id === mr.id); };

  const heroMap: Record<MonitoringManagementMode, [React.ComponentType<any>, string, string, string, string]> = {
    modules: [Boxes, '模块目录', 'Module Catalog', '管理 SNMP 采集模块、采集版本与发布状态', 'Manage SNMP collection modules, variants, and publication state'],
    collectors: [CloudCog, '采集器管理', 'Collectors', '管理采集器连接、配置发布与实际采集状态', 'Manage collector connections, configuration, and collection status'],
    plans: [Layers3, '采集计划', 'Collection Plans', '从 CMDB 采集计划生成采集分配', 'Compile assignments from CMDB collection plans'],
    health: [Gauge, '采集健康', 'Collection Health', '区分设备健康与采集链路健康', 'Separate device health from collection health'],
  };
  const [HeroIcon, tZh, tEn, sZh, sEn] = heroMap[mode];

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <PageHero
        icon={HeroIcon} title={zh ? tZh : tEn} subtitle={zh ? sZh : sEn}
        actions={
          <div className="flex items-center gap-2">
            {mode === 'plans' && <button type="button" onClick={() => { resetPlanForm(); setPlanEditorOpen(true); }} className="inline-flex items-center gap-2 rounded-xl bg-cyan-600 px-3 py-2 text-xs font-bold text-white shadow-sm hover:bg-cyan-700"><Plus size={14} />{zh ? '新建例外计划' : 'New exception plan'}</button>}
            <button type="button" onClick={() => void load()} disabled={loading} className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 shadow-sm hover:border-cyan-300 disabled:opacity-50"><RefreshCw size={14} className={loading ? 'animate-spin' : ''} />{zh ? '刷新' : 'Refresh'}</button>
          </div>
        }
      />
      <div className="min-h-0 flex-1 overflow-auto p-6">
        {error && mode !== 'collectors' && <div className="mb-4 flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-700"><CircleAlert size={16} className="mt-0.5 shrink-0" /><span>{error}</span></div>}
        {mode === 'plans' && <PlanSection zh={zh} plans={plans} loading={loading} planTestResults={planTestResults} testingPlanId={testingPlanId} applyingPlanId={applyingPlanId} editPlan={editPlan} viewPlan={viewPlan} planPreview={planPreview} closePlanPreview={() => setPlanPreview(null)} deletePlan={deletePlan} compileTestPlan={compileTestPlan} applyPlan={applyPlan} savePlan={savePlan} editingPlanId={editingPlanId} planEditorOpen={planEditorOpen} resetPlanForm={resetPlanForm} planForm={planForm} setPlanForm={setPlanForm} targetScope={targetScope} setTargetScope={setTargetScope} scopeOptions={scopeOptions} planModuleEntries={planModuleEntries} addPlanModule={() => setPlanModuleEntries((p) => [...p, { module: '', variant: '', enabled: true, interval: '60', scrape_timeout: '45' }])} updatePlanModule={(i, patch) => setPlanModuleEntries((p) => p.map((e, idx) => idx === i ? { ...e, ...patch } : e))} removePlanModule={(i) => setPlanModuleEntries((p) => p.filter((_, idx) => idx !== i))} planFormError={planFormError} serializeTargetScope={serializeTargetScope} modules={modules} planVariantOptions={planVariantOptions} />}
        {mode === 'modules' && <ModuleCatalogSection zh={zh} modules={modules} variants={variants} loading={loading} runAction={runAction} showToast={showToast} />}
        {mode === 'collectors' && <CollectorManagementSection zh={zh} collectors={collectors} loading={loading} errorMessage={error} runCollectorRequest={runCollectorRequest} apiRequest={request} />}
        {mode === 'health' && <CollectionHealthSection zh={zh} health={health} loading={loading} />}
      </div>
    </div>
  );
};

interface PlanSectionProps {
  zh: boolean; plans: PlanRow[]; loading: boolean; planTestResults: Record<string, PlanTestResult>; testingPlanId: string | null; applyingPlanId: string | null; editPlan: (p: PlanRow) => void; viewPlan: (p: PlanRow) => Promise<void>;
  planPreview: PlanRow | null; closePlanPreview: () => void; deletePlan: (p: PlanRow) => Promise<void>; compileTestPlan: (id: string) => Promise<void>; applyPlan: (id: string) => Promise<void>;
  savePlan: (e: React.FormEvent) => Promise<void>; editingPlanId: string | null; planEditorOpen: boolean; resetPlanForm: () => void; planForm: PlanFormState;
  setPlanForm: React.Dispatch<React.SetStateAction<PlanFormState>>; targetScope: TargetScopeForm; setTargetScope: React.Dispatch<React.SetStateAction<TargetScopeForm>>;
  scopeOptions: ScopeOptions; planModuleEntries: PlanModuleEntry[]; addPlanModule: () => void; updatePlanModule: (i: number, v: Partial<PlanModuleEntry>) => void;
  removePlanModule: (i: number) => void; planFormError: string; serializeTargetScope: () => Record<string, unknown> | undefined; modules: ModuleRow[]; planVariantOptions: (mk: string) => VariantRow[];
}

const PlanSection: React.FC<PlanSectionProps> = ({
  zh, plans, loading, planTestResults, testingPlanId, applyingPlanId, editPlan, viewPlan, planPreview, closePlanPreview, deletePlan, compileTestPlan, applyPlan, savePlan,
  editingPlanId, planEditorOpen, resetPlanForm, planForm, setPlanForm, targetScope, setTargetScope, scopeOptions, planModuleEntries,
  addPlanModule, updatePlanModule, removePlanModule, planFormError, serializeTargetScope, modules, planVariantOptions,
}) => {
  useEscapeClose(planEditorOpen, resetPlanForm);
  useEscapeClose(Boolean(planPreview), closePlanPreview);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | 'enabled' | 'disabled'>('all');
  const [openMenuPlanId, setOpenMenuPlanId] = useState<string | null>(null);
  useEffect(() => {
    if (!openMenuPlanId) return;
    const onDocClick = () => setOpenMenuPlanId(null);
    window.addEventListener('click', onDocClick);
    return () => window.removeEventListener('click', onDocClick);
  }, [openMenuPlanId]);
  const q = search.trim().toLowerCase();
  const visiblePlans = plans.filter((p) => (!q || [p.name, p.description, p.cli_platform, planScopeLabel(p, zh)].some((v) => String(v || '').toLowerCase().includes(q))) && (statusFilter === 'all' || (statusFilter === 'enabled' ? enabled(p.enabled) : !enabled(p.enabled))));
  const { page, setPage, pageSize, setPageSize, paged: pagedPlans } = usePagedList(visiblePlans, [search, statusFilter]);
  const enabledCount = plans.filter((p) => enabled(p.enabled)).length;
  const failedCount = plans.filter((p) => planTestResults[p.id]?.valid === false).length;
  const cols = 'min-w-[860px] grid-cols-[minmax(220px,2fr)_minmax(150px,1.2fr)_68px_76px_92px_116px_210px]';

  return (
    <>
      <section className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <PlanStat label={zh ? '全部计划' : 'All plans'} value={plans.length} tone="slate" />
          <PlanStat label={zh ? '已启用' : 'Enabled'} value={enabledCount} tone="emerald" />
          <PlanStat label={zh ? '已停用' : 'Disabled'} value={plans.length - enabledCount} tone="amber" />
          <PlanStat label={zh ? '最近测试异常' : 'Test issues'} value={failedCount} tone="rose" />
        </div>
        <div className="flex flex-col gap-3 rounded-2xl border border-slate-200 bg-white p-3 shadow-sm md:flex-row md:items-center md:justify-between">
          <div className="relative min-w-0 flex-1 md:max-w-md"><Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" /><input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder={zh ? '搜索计划名称、描述或目标范围' : 'Search name, description, or scope'} className="w-full rounded-xl border border-slate-200 bg-slate-50 py-2 pl-9 pr-3 text-xs text-slate-800 outline-none transition focus:border-cyan-400 focus:bg-white" /></div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-500"><SlidersHorizontal size={14} />{zh ? '状态' : 'Status'}</div>
            <StatusFilterSelect zh={zh} value={statusFilter} onChange={setStatusFilter} />
            {(search || statusFilter !== 'all') && <button type="button" onClick={() => { setSearch(''); setStatusFilter('all'); }} className="inline-flex items-center gap-1 rounded-xl px-2.5 py-2 text-xs font-semibold text-slate-500 hover:bg-slate-100"><X size={13} />{zh ? '重置' : 'Reset'}</button>}
            <span className="text-xs text-slate-400">{zh ? `${visiblePlans.length} / ${plans.length} 个计划` : `${visiblePlans.length} / ${plans.length} plans`}</span>
            <TableExportMenu filename="monitoring-collection-plans" language={zh ? 'zh' : 'en'} disabled={loading || visiblePlans.length === 0} exportData={buildMonitoringPlanExportData(visiblePlans, planTestResults, scopeOptions, zh, formatPlanDate)} />
          </div>
        </div>
        <div className="rounded-2xl border border-slate-200 bg-white shadow-sm">
          <div className="nx-scroll-hint-x overflow-x-auto lg:overflow-visible">
          <div className={`grid ${cols} items-center gap-3 rounded-t-2xl border-b border-slate-100 bg-slate-50 px-5 py-3 text-[11px] font-bold tracking-wide text-slate-500`}>
            {([['计划名称', 'Plan'], ['目标范围', 'Target Scope'], ['模块数', 'Modules'], ['状态', 'Status'], ['校验结果', 'Validation'], ['最近更新', 'Updated']] as const).map(([z, e], colIdx) => <span key={e} className={`${colIdx === 0 ? 'nx-mobile-sticky-col -ml-5 pl-5 pr-2 ' : ''}whitespace-nowrap`}>{zh ? z : e}</span>)}
            <span className="whitespace-nowrap text-right">{zh ? '操作' : 'Actions'}</span>
          </div>
          {loading && <div className="flex items-center justify-center gap-2 p-10 text-xs text-slate-400"><RefreshCw size={14} className="animate-spin" />{zh ? '正在加载计划…' : 'Loading plans…'}</div>}
          {!loading && plans.length === 0 && <EmptyState zh={zh} label={zh ? '还没有采集计划，点击右上角新建。' : 'No collection plans yet. Create one to get started.'} />}
          {!loading && plans.length > 0 && visiblePlans.length === 0 && <EmptyState zh={zh} label={zh ? '没有匹配当前筛选条件的计划。' : 'No plans match the current filters.'} />}
          {!loading && pagedPlans.map((plan) => {
            const row = buildMonitoringPlanExportData([plan], planTestResults, scopeOptions, zh, formatPlanDate).rows[0];
            const testRes = planTestResults[plan.id];
            const isTesting = testingPlanId === plan.id;
            const isApplying = applyingPlanId === plan.id;
            const menuOpen = openMenuPlanId === plan.id;
            const scopeDetail = [row[4], row[5], row[6], row[7], row[8]].map((v) => String(v || '')).filter((v) => v && v !== '—' && v !== '-').join(' · ');
            return (
              <div key={plan.id} className="border-b border-slate-100 last:border-0">
                <div className={`grid ${cols} items-center gap-3 px-5 py-4 transition hover:bg-cyan-50/30`}>
                  <div className="nx-mobile-sticky-col -ml-5 min-w-0 pl-5 pr-2">
                    <button type="button" onClick={() => void viewPlan(plan)} className="block max-w-full truncate text-left text-sm font-bold text-slate-900 hover:text-cyan-700" title={String(row[0])}>{String(row[0])}</button>
                    {String(row[1] || '') && <div className="mt-0.5 truncate text-xs text-slate-500" title={String(row[1])}>{String(row[1])}</div>}
                  </div>
                  <div className="min-w-0">
                    <div className="truncate text-xs font-medium text-slate-700" title={String(row[3])}>{String(row[3])}</div>
                    {scopeDetail && <div className="mt-0.5 truncate text-[11px] text-slate-400" title={scopeDetail}>{scopeDetail}</div>}
                  </div>
                  <div className="whitespace-nowrap text-xs font-semibold text-slate-700">{String(row[9])}</div>
                  <div>
                    <span className={`inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold ${enabled(plan.enabled) ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-500'}`}>
                      {String(row[10])}
                    </span>
                  </div>
                  <div>
                    <span className={`inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold ${testRes?.valid === true ? 'bg-emerald-50 text-emerald-700' : testRes?.valid === false ? 'bg-rose-50 text-rose-700' : 'bg-slate-100 text-slate-500'}`}>
                      {String(row[2])}
                    </span>
                  </div>
                  <div className="whitespace-nowrap text-xs text-slate-500" title={String(row[11])}>{String(row[11])}</div>
                  <div className="flex flex-nowrap items-center justify-end gap-1.5">
                    <button type="button" aria-label={zh ? '立即生效' : 'Apply plan'} title={zh ? '编译并下发到采集器' : 'Compile and publish to collectors'} disabled={isApplying || !enabled(plan.enabled)} onClick={() => void applyPlan(plan.id)} className="inline-flex h-8 shrink-0 items-center gap-1 whitespace-nowrap rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 text-xs font-semibold text-emerald-700 hover:border-emerald-300 disabled:opacity-50">{isApplying ? <RefreshCw size={13} className="animate-spin" /> : <CheckCircle2 size={13} />}{isApplying ? (zh ? '发布中' : 'Applying') : (zh ? '发布生效' : 'Publish')}</button>
                    <button type="button" aria-label={zh ? '编辑计划' : 'Edit plan'} title={zh ? '编辑计划' : 'Edit plan'} onClick={() => editPlan(plan)} className="inline-flex h-8 shrink-0 items-center gap-1 whitespace-nowrap rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-semibold text-slate-700 hover:border-cyan-300 hover:text-cyan-700"><Pencil size={13} />{zh ? '编辑' : 'Edit'}</button>
                    <div className="relative" onClick={(e) => e.stopPropagation()}>
                      <button type="button" aria-label={zh ? '更多操作' : 'More actions'} title={zh ? '更多操作' : 'More actions'} onClick={() => setOpenMenuPlanId(menuOpen ? null : plan.id)} className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-600 hover:border-cyan-300 hover:text-cyan-700"><MoreHorizontal size={15} /></button>
                      {menuOpen && (
                        <div className="absolute right-0 top-9 z-30 w-36 rounded-xl border border-slate-200 bg-white p-1 shadow-lg">
                          <button type="button" onClick={() => { setOpenMenuPlanId(null); void viewPlan(plan); }} className="flex w-full items-center gap-2 whitespace-nowrap rounded-lg px-2.5 py-2 text-left text-xs font-medium text-slate-700 hover:bg-slate-50"><Eye size={13} className="text-slate-400" />{zh ? '查看详情' : 'View details'}</button>
                          <button type="button" disabled={isTesting} onClick={() => { setOpenMenuPlanId(null); void compileTestPlan(plan.id); }} className="flex w-full items-center gap-2 whitespace-nowrap rounded-lg px-2.5 py-2 text-left text-xs font-medium text-cyan-700 hover:bg-cyan-50 disabled:opacity-50"><ShieldCheck size={13} />{isTesting ? (zh ? '校验中…' : 'Checking…') : (zh ? '编译校验' : 'Validate')}</button>
                          {!plan.is_canonical && (
                            <button type="button" onClick={() => { setOpenMenuPlanId(null); void deletePlan(plan); }} className="flex w-full items-center gap-2 whitespace-nowrap rounded-lg px-2.5 py-2 text-left text-xs font-medium text-rose-600 hover:bg-rose-50"><Trash2 size={13} />{zh ? '删除计划' : 'Delete'}</button>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
                {((testRes?.errors && testRes.errors.length > 0) || (testRes?.warnings && testRes.warnings.length > 0)) && (
                  <div className={`mx-5 mb-3 rounded-xl border px-3.5 py-2.5 text-xs ${testRes.errors?.length ? 'border-rose-200 bg-rose-50/70 text-rose-800' : 'border-amber-200 bg-amber-50/70 text-amber-800'}`}>
                    {testRes.errors && testRes.errors.length > 0 && (
                      <div>
                        <span className="font-bold">{zh ? '校验异常：' : 'Validation errors: '}</span>
                        <span className="font-mono text-[11px]">{testRes.errors.join(' | ')}</span>
                      </div>
                    )}
                    {testRes.warnings && testRes.warnings.length > 0 && (
                      <div className={testRes.errors?.length ? 'mt-1' : ''}>
                        <span className="font-bold">{zh ? '提示（发布时已自动跳过）：' : 'Notices (skipped on publish): '}</span>
                        <span className="font-mono text-[11px]">{testRes.warnings.join(' | ')}</span>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
          </div>
          {visiblePlans.length > 0 && <Pagination currentPage={page} totalItems={visiblePlans.length} itemsPerPage={pageSize} onPageChange={setPage} onItemsPerPageChange={(s) => { setPageSize(s); setPage(1); }} language={zh ? 'zh' : 'en'} itemLabel={zh ? '个计划' : 'plans'} />}
        </div>
      </section>
      {planEditorOpen && (
        <ModalBackdrop closeLabel={zh ? '关闭编辑器' : 'Close editor'} onClose={resetPlanForm}>
          <form onSubmit={savePlan} className="relative z-10 flex max-h-[min(860px,92dvh)] w-full max-w-3xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
              <div><div className="flex items-center gap-2"><Database size={17} className="text-cyan-600" /><h2 className="text-base font-bold text-slate-900">{editingPlanId ? (zh ? '编辑采集计划' : 'Edit collection plan') : (zh ? '新建例外计划' : 'New exception plan')}</h2></div><p className="mt-1 text-xs text-slate-500">{zh ? '设置采集目标、模块和执行周期' : 'Set collection targets, modules, and schedule'}</p></div>
              <button type="button" onClick={resetPlanForm} className="rounded-lg p-2 text-slate-400 hover:bg-slate-100 hover:text-slate-700"><X size={18} /></button>
            </div>
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-6">
              <section>
                <div className="mb-3 flex items-center justify-between max-md:flex-col max-md:items-start max-md:gap-2">
                  <div><h3 className="text-sm font-bold text-slate-900">{zh ? '基本信息' : 'Basic information'}</h3><p className="mt-0.5 text-xs text-slate-500">{zh ? '例外计划按目标范围自动优先于全局基线生效，未命中设备自动回退基线，不会冲突。' : 'Exception plans automatically take precedence over the baseline; unmatched devices fall back cleanly.'}</p></div>
                  <label className="flex cursor-pointer items-center gap-2 text-xs font-semibold text-slate-600"><input type="checkbox" checked={planForm.enabled} onChange={(e) => setPlanForm({ ...planForm, enabled: e.target.checked })} className="h-4 w-4 accent-cyan-600" />{zh ? '启用计划' : 'Enabled'}</label>
                </div>
                <div className="grid gap-3 sm:grid-cols-2"><Input label={zh ? '计划名称' : 'Plan name'} value={planForm.name} onChange={(v) => setPlanForm({ ...planForm, name: v })} required /><Input label={zh ? '匹配平台（可选，例外计划留空即可）' : 'Platform (optional; leave blank for exceptions)'} value={planForm.cli_platform} onChange={(v) => setPlanForm({ ...planForm, cli_platform: v })} placeholder={zh ? '留空按目标范围精准匹配' : 'Leave blank to match by target scope'} /></div>
                <div className="mt-3"><Input label={zh ? '描述' : 'Description'} value={planForm.description} onChange={(v) => setPlanForm({ ...planForm, description: v })} /></div>
              </section>
              <section>
                <div className="mb-3"><h3 className="text-sm font-bold text-slate-900">{zh ? '目标设备' : 'Target devices'}</h3><p className="mt-0.5 text-xs text-slate-500">{zh ? '优先级：指定 IP > 按设备型号 > 标签/复合筛选 > 站点/角色 > 全局基线。' : 'Precedence: IP list > Device model > Tag/Combined > Site/Role > Baseline.'}</p></div>
                <label className="block text-[10px] font-bold uppercase tracking-wide text-slate-500">{zh ? '目标范围' : 'Target scope'}
                  <select value={targetScope.mode} onChange={(e) => setTargetScope({ ...targetScope, mode: e.target.value as TargetScopeMode })} className="mt-1 w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs font-medium text-slate-800 outline-none focus:border-cyan-400">
                    <option value="all">{zh ? '全部在线设备' : 'All online devices'}</option>
                    <option value="model">{zh ? '按设备型号（支持通配符，如 S930*）' : 'By device model (wildcards supported, e.g. S930*)'}</option>
                    <option value="ip">{zh ? '指定 IP / 设备清单' : 'IP / device list'}</option>
                    <option value="composite">{zh ? '复合筛选（站点 / 角色 / 类型 / 平台 / 型号）' : 'Combined filters (site / role / type / platform / model)'}</option>
                    <option value="site">{zh ? '按单个站点' : 'Single site'}</option>
                    <option value="role">{zh ? '按单个角色' : 'Single role'}</option>
                    <option value="tag">{zh ? '按标签 ID' : 'By tag IDs'}</option>
                  </select>
                </label>
                {targetScope.mode === 'model' && <input type="text" value={targetScope.model} onChange={(e) => setTargetScope({ ...targetScope, model: e.target.value })} placeholder={zh ? '例如：S9300, S9303, *930*（多个用逗号分隔，支持通配符 *）' : 'e.g. S9300, S9303, *930* (comma-separated, supports *)'} className="mt-3 w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5 font-mono text-xs text-slate-800 outline-none focus:border-cyan-400 focus:bg-white" />}
                {targetScope.mode === 'composite' && <div className="mt-3 grid gap-3 rounded-xl border border-slate-100 bg-slate-50 p-3 sm:grid-cols-2">{([['site', zh ? '站点' : 'Site', scopeOptions.sites], ['role', zh ? '角色' : 'Role', scopeOptions.roles], ['category', zh ? '设备类型' : 'Type', scopeOptions.categories], ['platform', zh ? '平台' : 'Platform', scopeOptions.platforms]] as const).map(([k, l, opts]) => <label key={k} className="text-[10px] font-bold text-slate-500">{l}<select value={targetScope[k]} onChange={(e) => setTargetScope({ ...targetScope, [k]: e.target.value })} className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-2 py-2 text-xs font-normal text-slate-700"><option value="">{zh ? '不限' : 'Any'}</option>{opts.map((o) => <option key={o.value} value={o.value}>{o.label || o.value} ({o.count ?? 0})</option>)}</select></label>)}<label className="text-[10px] font-bold text-slate-500 sm:col-span-2">{zh ? '设备型号（可选，支持通配符）' : 'Device model (optional, supports *)'}<input type="text" value={targetScope.model} onChange={(e) => setTargetScope({ ...targetScope, model: e.target.value })} placeholder={zh ? '例如：S9300, S9303, *930*' : 'e.g. S9300, S9303, *930*'} className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 font-mono text-xs font-normal text-slate-700 outline-none focus:border-cyan-400" /></label></div>}
                {targetScope.mode === 'ip' && <textarea value={targetScope.ips} onChange={(e) => setTargetScope({ ...targetScope, ips: e.target.value })} rows={4} placeholder={zh ? '每行一个 IP，必须已存在于 CMDB' : 'One IP per line; must exist in CMDB'} className="mt-3 w-full resize-y rounded-xl border border-slate-200 bg-slate-50 p-3 font-mono text-xs outline-none focus:border-cyan-400" />}
                {targetScope.mode === 'site' && <select value={targetScope.site} onChange={(e) => setTargetScope({ ...targetScope, site: e.target.value })} className="mt-3 w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs"><option value="">{zh ? '请选择站点' : 'Select site'}</option>{scopeOptions.sites.map((o) => <option key={o.value} value={o.value}>{o.label || o.value} ({o.count ?? 0})</option>)}</select>}
                {targetScope.mode === 'role' && <select value={targetScope.role} onChange={(e) => setTargetScope({ ...targetScope, role: e.target.value })} className="mt-3 w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs"><option value="">{zh ? '请选择角色' : 'Select role'}</option>{scopeOptions.roles.map((o) => <option key={o.value} value={o.value}>{o.value} ({o.count ?? 0})</option>)}</select>}
                {targetScope.mode === 'tag' && <textarea value={targetScope.tagIds} onChange={(e) => setTargetScope({ ...targetScope, tagIds: e.target.value })} rows={2} placeholder={zh ? '填写标签 ID，逗号分隔' : 'Tag IDs separated by commas'} className="mt-3 w-full resize-y rounded-xl border border-slate-200 bg-slate-50 p-3 font-mono text-xs outline-none focus:border-cyan-400" />}
              </section>
              <section>
                <div className="mb-3 flex items-end justify-between gap-3">
                  <div><h3 className="text-sm font-bold text-slate-900">{zh ? '采集模块' : 'Collection modules'}</h3><p className="mt-0.5 text-xs text-slate-500">{zh ? 'Variant 是模块针对设备或协议差异的采集实现版本。' : 'A variant is the module implementation for a device or protocol variation.'}</p></div>
                  <button type="button" onClick={addPlanModule} className="inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-cyan-200 bg-cyan-50 px-3 py-2 text-xs font-bold text-cyan-700 hover:border-cyan-300"><Plus size={14} />{zh ? '添加模块' : 'Add module'}</button>
                </div>
                <div className="space-y-3">
                  {planModuleEntries.length === 0 && <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50 p-6 text-center text-xs text-slate-400">{zh ? '还没有模块，请点击“添加模块”。' : 'No modules yet. Click “Add module”.'}</div>}
                  {planModuleEntries.map((entry, idx) => (
                    <div key={`${idx}-${entry.module}`} className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                      <div className="mb-3 flex items-center justify-between">
                        <div className="flex items-center gap-2"><span className="flex h-6 w-6 items-center justify-center rounded-full bg-cyan-100 text-[10px] font-bold text-cyan-700">{idx + 1}</span><span className="text-xs font-bold text-slate-700">{zh ? '采集模块' : 'Module'}</span>{entry.vendor && <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-700">{zh ? '厂商范围' : 'Vendor scope'}: {Array.isArray(entry.vendor) ? entry.vendor.join(', ') : String(entry.vendor)}</span>}</div>
                        <button type="button" onClick={() => removePlanModule(idx)} className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-semibold text-rose-600 hover:bg-rose-50"><Trash2 size={13} />{zh ? '移除' : 'Remove'}</button>
                      </div>
                      <div className="grid gap-3 sm:grid-cols-2">
                        <label className="text-[10px] font-bold text-slate-500">{zh ? '模块' : 'Module'}<select value={entry.module} onChange={(e) => updatePlanModule(idx, { module: e.target.value, variant: '' })} className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2.5 text-xs"><option value="">{zh ? '请选择模块' : 'Select module'}</option>{modules.map((m) => <option key={m.module_key} value={m.module_key}>{m.display_name || m.module_key}</option>)}</select></label>
                        <label className="text-[10px] font-bold text-slate-500">{zh ? '采集版本（Variant）' : 'Collection variant'}<select value={entry.variant} onChange={(e) => updatePlanModule(idx, { variant: e.target.value })} disabled={!entry.module} className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2.5 text-xs disabled:cursor-not-allowed disabled:bg-slate-100"><option value="">{zh ? (entry.module ? '请选择采集版本' : '请先选择模块') : (entry.module ? 'Select collection variant' : 'Select a module first')}</option>{planVariantOptions(entry.module).map((v) => <option key={v.variant_key} value={v.variant_key}>{v.display_name || v.variant_key} · {v.status}</option>)}</select></label>
                        {([['interval', zh ? '采集间隔' : 'Interval', '60'], ['scrape_timeout', zh ? '超时' : 'Timeout', '45']] as const).map(([field, lbl, ph]) => (
                          <label key={field} className="text-[10px] font-bold text-slate-500">
                            {lbl}
                            <div className="mt-1 flex items-center rounded-lg border border-slate-200 bg-white focus-within:border-cyan-400">
                              <input type="text" inputMode="numeric" pattern="[0-9]*" value={entry[field]} onChange={(e) => updatePlanModule(idx, { [field]: sanitizeSecondsDigits(e.target.value) })} placeholder={ph} className="w-full rounded-l-lg bg-transparent px-2.5 py-2 text-xs font-medium text-slate-800 outline-none" />
                              <span className="shrink-0 select-none border-l border-slate-100 px-2.5 text-xs font-semibold text-slate-400">s</span>
                            </div>
                          </label>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
              {planFormError && <div className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">{planFormError}</div>}
              <details className="rounded-xl border border-slate-200 bg-slate-50 p-3"><summary className="cursor-pointer text-xs font-bold text-slate-600">{zh ? '高级配置预览（只读）' : 'Advanced config preview (read-only)'}</summary><pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-white p-3 font-mono text-[10px] leading-5 text-slate-600">{JSON.stringify({ modules: planModuleEntries.map((m) => ({ ...m, interval: m.interval ? `${m.interval}s` : '', scrape_timeout: m.scrape_timeout ? `${m.scrape_timeout}s` : '' })), ...(serializeTargetScope() ? { target_scope: serializeTargetScope() } : {}) }, null, 2)}</pre></details>
            </div>
            <div className="flex items-center justify-end gap-2 border-t border-slate-200 bg-white px-6 pt-4 pb-[calc(1rem+var(--safe-bottom))]">
              <button type="button" onClick={resetPlanForm} className="rounded-xl border border-slate-200 px-4 py-2.5 text-xs font-bold text-slate-600 hover:bg-slate-50">{zh ? '取消' : 'Cancel'}</button>
              <button type="submit" className="inline-flex items-center gap-2 rounded-xl bg-cyan-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-cyan-700"><Save size={14} />{editingPlanId ? (zh ? '保存修改' : 'Save changes') : (zh ? '创建计划' : 'Create plan')}</button>
            </div>
          </form>
        </ModalBackdrop>
      )}
      {planPreview && (
        <ModalBackdrop closeLabel={zh ? '关闭详情' : 'Close details'} onClose={closePlanPreview}>
          <div role="dialog" aria-modal="true" className="relative z-10 flex max-h-[min(860px,92dvh)] w-full max-w-3xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
            <div className="flex items-start justify-between border-b border-slate-200 px-6 py-4">
              <div><p className="text-xs font-semibold text-cyan-700">{zh ? '采集计划详情' : 'Collection plan details'}</p><h2 className="mt-1 text-lg font-bold text-slate-900">{planPreview.name}</h2><p className="mt-1 text-xs text-slate-500">{zh ? '只读查看；字段与编辑计划保持一致。' : 'Read-only view; fields match the editor.'}</p></div>
              <button type="button" onClick={closePlanPreview} className="rounded-lg p-2 text-slate-400 hover:bg-slate-100"><X size={18} /></button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-6"><PlanReadOnlyFields plan={planPreview} zh={zh} /></div>
            <div className="flex justify-end gap-2 border-t border-slate-200 px-6 pt-4 pb-[calc(1rem+var(--safe-bottom))]"><button type="button" onClick={() => { closePlanPreview(); editPlan(planPreview); }} className="inline-flex items-center gap-2 rounded-xl bg-cyan-600 px-4 py-2.5 text-xs font-bold text-white"><Pencil size={14} />{zh ? '编辑计划' : 'Edit plan'}</button></div>
          </div>
        </ModalBackdrop>
      )}
    </>
  );
};

const PlanStat: React.FC<{ label: string; value: number; tone: 'slate' | 'emerald' | 'amber' | 'rose' }> = ({ label, value, tone }) => {
  const tones = { slate: 'bg-slate-50 text-slate-700', emerald: 'bg-emerald-50 text-emerald-700', amber: 'bg-amber-50 text-amber-700', rose: 'bg-rose-50 text-rose-700' };
  return <div className={`rounded-2xl border border-slate-200 px-4 py-3 shadow-sm ${tones[tone]}`}><p className="text-[11px] font-bold opacity-80">{label}</p><p className="mt-1 text-2xl font-extrabold">{value}</p></div>;
};

const CollectionHealthSection: React.FC<{ zh: boolean; health: HealthPayload; loading: boolean }> = ({ zh, health, loading }) => {
  const items = health.items || [];
  const { page, setPage, pageSize, setPageSize, paged: pageItems } = usePagedList(items, [items.length]);
  const exportData = buildMonitoringHealthExportData(items, zh, displayStatus, formatPlanDate);
  const gridCols = 'min-w-[1120px] grid grid-cols-[140px_140px_150px_140px_140px_170px_140px] gap-3';
  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="grid flex-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <PlanStat label={zh ? '采集分配' : 'Assignments'} value={health.summary?.total ?? items.length} tone="slate" />
          <PlanStat label={zh ? '健康分配' : 'Healthy'} value={health.summary?.healthy ?? 0} tone="emerald" />
          <PlanStat label={zh ? '健康率' : 'Health ratio'} value={Math.round((health.summary?.health_ratio || 0) * 100)} tone="emerald" />
          <PlanStat label={zh ? '异常分配' : 'Needs attention'} value={Math.max((health.summary?.total ?? items.length) - (health.summary?.healthy ?? 0), 0)} tone="rose" />
        </div>
        <div className="ml-auto"><TableExportMenu filename="monitoring-collection-health" language={zh ? 'zh' : 'en'} disabled={loading || items.length === 0} exportData={exportData} /></div>
      </div>
      <div className="nx-scroll-hint-x overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
        <div className={`${gridCols} border-b border-slate-100 bg-slate-50 px-5 py-3 text-[10px] font-bold uppercase tracking-wide text-slate-500`}>{exportData.headers.map((h, colIdx) => <span key={h} className={colIdx === 0 ? 'nx-mobile-sticky-col -ml-5 pl-5 pr-2' : undefined}>{h}</span>)}</div>
        {loading && <div className="p-10 text-center text-xs text-slate-400">{zh ? '正在加载采集健康…' : 'Loading collection health…'}</div>}
        {!loading && items.length === 0 && <EmptyState zh={zh} label={zh ? '暂无采集分配数据。' : 'No collection assignments.'} />}
        {!loading && pageItems.map((item) => {
          const row = buildMonitoringHealthExportData([item], zh, displayStatus, formatPlanDate).rows[0];
          return <div key={item.assignment_id} className={`${gridCols} items-center border-b border-slate-100 px-5 py-4 last:border-0 hover:bg-cyan-50/30`}>{row.map((v, i) => <div key={i} className={`${i === 0 ? 'nx-mobile-sticky-col -ml-5 pl-5 pr-2 ' : ''}truncate text-xs text-slate-600`} title={String(v)}>{i < 2 ? <span className={`inline-flex rounded-full border px-2 py-1 text-[10px] font-bold ${statusTone(i === 0 ? item.device_health : item.status)}`}>{String(v)}</span> : String(v)}</div>)}</div>;
        })}
        {items.length > 0 && <Pagination currentPage={page} totalItems={items.length} itemsPerPage={pageSize} onPageChange={setPage} onItemsPerPageChange={(s) => { setPageSize(s); setPage(1); }} language={zh ? 'zh' : 'en'} itemLabel={zh ? '条采集分配' : 'assignments'} />}
      </div>
    </section>
  );
};

const DetailItem: React.FC<{ label: string; value: string }> = ({ label, value }) => <div className="rounded-xl border border-slate-200 bg-slate-50 p-3"><p className="text-[10px] font-bold text-slate-400">{label}</p><p className="mt-1 truncate text-sm font-bold text-slate-800">{value}</p></div>;

const PlanReadOnlyFields: React.FC<{ plan: PlanRow; zh: boolean }> = ({ plan, zh }) => (
  <div className="space-y-5">
    <section>
      <div className="mb-3"><h3 className="text-sm font-bold text-slate-900">{zh ? '基本信息' : 'Basic information'}</h3><p className="mt-0.5 text-xs text-slate-500">{zh ? '与编辑页面保持一致的计划基本信息。' : 'The same plan fields shown in the editor.'}</p></div>
      <div className="grid gap-3 sm:grid-cols-2"><DetailItem label={zh ? '计划名称' : 'Plan name'} value={plan.name || '—'} /><DetailItem label={zh ? '匹配平台' : 'Platform'} value={plan.cli_platform || '—'} /><DetailItem label={zh ? '计划状态' : 'Status'} value={enabled(plan.enabled) ? (zh ? '已启用' : 'Enabled') : (zh ? '已停用' : 'Disabled')} /></div>
      <div className="mt-3 rounded-xl border border-slate-200 bg-slate-50 p-3"><p className="text-[10px] font-bold text-slate-400">{zh ? '描述' : 'Description'}</p><p className="mt-1 whitespace-pre-wrap text-sm text-slate-700">{plan.description || (zh ? '暂无描述' : 'No description')}</p></div>
    </section>
    <section>
      <div className="mb-3"><h3 className="text-sm font-bold text-slate-900">{zh ? '目标设备' : 'Target devices'}</h3><p className="mt-0.5 text-xs text-slate-500">{zh ? '选择计划要作用的设备范围。' : 'Choose which devices this plan applies to.'}</p></div>
      <DetailItem label={zh ? '目标范围' : 'Target scope'} value={planScopeLabel(plan, zh)} />
      <div className="mt-2 rounded-xl border border-slate-200 bg-slate-50 p-3"><p className="text-[10px] font-bold text-slate-400">{zh ? '筛选详情' : 'Filter details'}</p><p className="mt-1 break-words text-xs text-slate-700">{planScopeDetails(plan, zh)}</p></div>
    </section>
    {plan.coverage && (
      <section>
        <div className="mb-3"><h3 className="text-sm font-bold text-slate-900">{zh ? '覆盖预览' : 'Coverage preview'}</h3><p className="mt-0.5 text-xs text-slate-500">{zh ? '在线设备按当前厂商/平台规则命中的 Variant。' : 'Online devices matched by current vendor/platform rules.'}</p></div>
        <div className="grid gap-3 sm:grid-cols-3"><DetailItem label={zh ? '命中设备' : 'Matched devices'} value={String(plan.coverage.target_count ?? 0)} /><DetailItem label={zh ? '未命中设备' : 'Unmatched devices'} value={String(plan.coverage.unmatched_online_devices ?? 0)} /><DetailItem label={zh ? '命中版本' : 'Variant hits'} value={String(Object.keys(plan.coverage.variant_hits || {}).length)} /></div>
      </section>
    )}
    <section>
      <div className="mb-3"><h3 className="text-sm font-bold text-slate-900">{zh ? '采集模块' : 'Collection modules'}</h3><p className="mt-0.5 text-xs text-slate-500">{zh ? 'Variant 是模块针对设备或协议差异的采集实现版本。' : 'A variant is the module implementation for a device or protocol variation.'}</p></div>
      <div className="space-y-2">
        {(plan.config?.modules || []).map((entry, idx) => (
          <div key={idx} className="rounded-xl border border-slate-200 bg-slate-50 p-4">
            <div className="mb-3 flex items-center gap-2"><span className="flex h-6 w-6 items-center justify-center rounded-full bg-cyan-100 text-[10px] font-bold text-cyan-700">{idx + 1}</span><span className="text-xs font-bold text-slate-700">{zh ? '采集模块' : 'Module'}</span>{(entry.vendor || entry.platform) && <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-700">{zh ? '匹配' : 'Match'}: {Array.isArray(entry.vendor) ? entry.vendor.join(', ') : String(entry.vendor || entry.platform)}</span>}</div>
            <div className="grid gap-3 sm:grid-cols-2"><DetailItem label={zh ? '模块' : 'Module'} value={String(entry.module || entry.module_key || '—')} /><DetailItem label={zh ? '采集版本（Variant）' : 'Collection variant'} value={String(entry.variant || entry.variant_key || '—')} /><DetailItem label={zh ? '采集间隔' : 'Interval'} value={String(entry.interval || '—')} /><DetailItem label={zh ? '超时' : 'Timeout'} value={String(entry.scrape_timeout || '—')} /></div>
          </div>
        ))}
        {!(plan.config?.modules || []).length && <div className="rounded-xl border border-dashed border-slate-300 p-6 text-center text-xs text-slate-400">{zh ? '暂无采集模块' : 'No collection modules'}</div>}
      </div>
    </section>
    <details className="rounded-xl border border-slate-200 bg-slate-50 p-3"><summary className="cursor-pointer text-xs font-bold text-slate-600">{zh ? '高级配置预览（只读）' : 'Advanced config preview (read-only)'}</summary><pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-white p-3 font-mono text-[10px] leading-5 text-slate-600">{JSON.stringify(plan.config || {}, null, 2)}</pre></details>
  </div>
);

const OidConfigPreview: React.FC<{ variant: VariantRow; zh: boolean }> = ({ variant, zh }) => (
  <details className="mt-3 rounded-lg border border-slate-200 bg-white">
    <summary className="cursor-pointer list-none px-3 py-2 text-[11px] font-semibold text-cyan-700 marker:hidden">{zh ? '查看 JSON 配置（只读）' : 'View JSON config (read-only)'}</summary>
    <pre className="max-h-72 overflow-auto border-t border-slate-100 bg-slate-950 p-3 text-[10px] leading-5 text-slate-100">{JSON.stringify(variantOidConfig(variant), null, 2)}</pre>
  </details>
);

const ModuleCatalogSection: React.FC<{ zh: boolean; modules: ModuleRow[]; variants: VariantRow[]; loading: boolean; runAction: MonitoringAction; showToast: (m: string, t?: string) => void }> = ({ zh, modules, variants, loading, runAction, showToast }) => {
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | 'enabled' | 'disabled'>('all');
  const [editorOpen, setEditorOpen] = useState(false);
  const [detailOpen, setDetailOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [moduleForm, setModuleForm] = useState({ ...MODULE_FORM_DEFAULT });
  const [variantEditorOpen, setVariantEditorOpen] = useState(false);
  const [variantManagerOpen, setVariantManagerOpen] = useState(false);
  const [variantEditingId, setVariantEditingId] = useState<string | null>(null);
  const [variantForm, setVariantForm] = useState({ ...VARIANT_FORM_DEFAULT });
  const [variantValidation, setVariantValidation] = useState<VariantJsonValidation>({ state: 'idle', message: '' });

  const selectedModule = modules.find((i) => i.id === selectedId) || null;
  const selectedEditorModule = modules.find((i) => i.id === editingId) || null;
  const selectedVariants = variants.filter((i) => i.module_id === (selectedId || editingId));
  const q = search.trim().toLowerCase();
  const visibleModules = modules.filter((m) => (!q || [m.display_name, m.module_key, m.vendor, m.cli_platform, m.metric_group].some((v) => String(v || '').toLowerCase().includes(q))) && (statusFilter === 'all' || (statusFilter === 'enabled' ? enabled(m.enabled) : !enabled(m.enabled))));
  const { page, setPage, pageSize, setPageSize, paged: pagedModules } = usePagedList(visibleModules, [search, statusFilter]);
  const enabledCount = modules.filter((m) => enabled(m.enabled)).length;
  const publishedCount = variants.filter((v) => String(v.status || '').toUpperCase() === 'PUBLISHED').length;
  const moduleExportData = buildMonitoringModuleExportData(visibleModules, variants, zh);

  const openCreate = () => { setEditingId(null); setModuleForm({ ...MODULE_FORM_DEFAULT }); setVariantEditorOpen(false); setVariantManagerOpen(false); setEditorOpen(true); };
  const openEdit = (m: ModuleRow) => { setEditingId(m.id); setModuleForm({ ...MODULE_FORM_DEFAULT, ...m, module_key: m.module_key || '', display_name: m.display_name || '', enabled: enabled(m.enabled) }); setVariantEditorOpen(false); setVariantManagerOpen(false); setEditorOpen(true); };
  const closeEditor = () => { setEditorOpen(false); setEditingId(null); setVariantEditorOpen(false); };
  const openVariantManager = (m: ModuleRow, variant?: VariantRow) => {
    setEditorOpen(false); setDetailOpen(false); setEditingId(null); setSelectedId(m.id); setVariantEditingId(variant?.id ?? null);
    setVariantForm(variant ? variantToForm(variant) : { ...VARIANT_FORM_DEFAULT }); setVariantValidation({ state: 'idle', message: '' });
    setVariantEditorOpen(Boolean(variant)); setVariantManagerOpen(true);
  };
  const closeVariantManager = () => { setVariantManagerOpen(false); setSelectedId(null); setVariantEditingId(null); setVariantEditorOpen(false); setVariantValidation({ state: 'idle', message: '' }); };
  useEscapeClose(editorOpen, closeEditor);
  useEscapeClose(detailOpen, () => setDetailOpen(false));

  const saveModule = async (e: React.FormEvent) => {
    e.preventDefault();
    const body = editingId ? { display_name: moduleForm.display_name, vendor: moduleForm.vendor, cli_platform: moduleForm.cli_platform, feature_domain: moduleForm.feature_domain, metric_group: moduleForm.metric_group, walk_fingerprint: moduleForm.walk_fingerprint, description: moduleForm.description, enabled: moduleForm.enabled } : moduleForm;
    if (await runAction(editingId ? `/api/monitoring/modules/${editingId}` : '/api/monitoring/modules', editingId ? 'PATCH' : 'POST', body)) closeEditor();
  };
  const deleteModule = async (m: ModuleRow) => {
    if (!window.confirm(zh ? `确定删除模块“${m.display_name}”吗？` : `Delete module “${m.display_name}”?`)) return;
    if (await runAction(`/api/monitoring/modules/${m.id}`, 'DELETE')) { setDetailOpen(false); closeEditor(); }
  };
  const validateVariantJson = () => { const r = parseVariantOidConfig(variantForm.oid_config, zh); setVariantValidation({ state: r.state, message: r.message }); showToast(r.message, r.state === 'valid' ? 'success' : 'error'); return r; };
  const formatVariantJson = () => {
    let parsed: unknown;
    try { parsed = JSON.parse(variantForm.oid_config || '{}'); } catch { return validateVariantJson(); }
    const formatted = JSON.stringify(parsed, null, 2), r = parseVariantOidConfig(formatted, zh);
    setVariantForm((c) => ({ ...c, oid_config: formatted })); setVariantValidation({ state: r.state, message: r.message });
    showToast(r.state === 'valid' ? (zh ? 'JSON 已格式化并通过检查' : 'JSON formatted and validated') : r.message, r.state === 'valid' ? 'success' : 'error');
    return r;
  };
  const copyVariantJson = async () => {
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(variantForm.oid_config);
      else {
        const el = Object.assign(document.createElement('textarea'), { value: variantForm.oid_config });
        el.setAttribute('readonly', 'true'); el.style.cssText = 'position:fixed;opacity:0';
        document.body.appendChild(el); el.select(); const ok = document.execCommand('copy'); el.remove();
        if (!ok) throw new Error('Clipboard copy failed');
      }
      showToast(zh ? 'JSON 已复制' : 'JSON copied', 'success');
    } catch { showToast(zh ? '复制失败，请手动选择 JSON 内容。' : 'Copy failed; select the JSON manually.', 'error'); }
  };
  const saveVariant = async (e: React.FormEvent): Promise<boolean> => {
    e.preventDefault();
    const moduleId = editingId || selectedId;
    if (!moduleId) return false;
    const val = parseVariantOidConfig(variantForm.oid_config, zh);
    setVariantValidation({ state: val.state, message: val.message });
    if (!val.config) { showToast(val.message, 'error'); return false; }
    const split = (s: string) => s.split(/[;,\n]/).map((v) => v.trim()).filter(Boolean);
    const body = { module_id: moduleId, variant_key: variantForm.variant_key, display_name: variantForm.display_name, max_repetitions: Number(variantForm.max_repetitions) || 25, retries: Number(variantForm.retries) || 0, request_timeout_ms: Number(variantForm.request_timeout_ms) || 45000, scrape_timeout_ms: Number(variantForm.scrape_timeout_ms) || 45000, supported_platforms: split(variantForm.supported_platforms), supported_models: split(variantForm.supported_models), supported_version_scope: split(variantForm.supported_version_scope), oid_config: val.config, status: variantForm.status, enabled: variantForm.enabled };
    if (await runAction(variantEditingId ? `/api/monitoring/module-variants/${variantEditingId}` : '/api/monitoring/module-variants', variantEditingId ? 'PATCH' : 'POST', variantEditingId ? { ...body, module_id: undefined } : body)) {
      setVariantEditorOpen(false); setVariantEditingId(null); return true;
    }
    return false;
  };
  const deleteVariant = async (v: VariantRow) => { if (window.confirm(zh ? `确定删除采集版本“${v.display_name}”吗？` : `Delete collection variant “${v.display_name}”?`) && await runAction(`/api/monitoring/module-variants/${v.id}`, 'DELETE')) setVariantEditorOpen(false); };
  const cols = 'min-w-[1420px] grid-cols-[180px_180px_130px_150px_150px_110px_110px_160px]';

  return (
    <section className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <PlanStat label={zh ? '全部模块' : 'All modules'} value={modules.length} tone="slate" />
        <PlanStat label={zh ? '已启用' : 'Enabled'} value={enabledCount} tone="emerald" />
        <PlanStat label={zh ? '已停用' : 'Disabled'} value={modules.length - enabledCount} tone="amber" />
        <PlanStat label={zh ? '已发布版本' : 'Published variants'} value={publishedCount} tone="rose" />
      </div>
      <div className="flex flex-col gap-3 rounded-2xl border border-slate-200 bg-white p-3 shadow-sm md:flex-row md:items-center md:justify-between">
        <div className="relative min-w-0 flex-1 md:max-w-md"><Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" /><input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder={zh ? '搜索模块名称、Key、厂商或平台' : 'Search module name, key, vendor, or platform'} className="w-full rounded-xl border border-slate-200 bg-slate-50 py-2 pl-9 pr-3 text-xs outline-none focus:border-cyan-400 focus:bg-white" /></div>
        <div className="flex flex-wrap items-center gap-2">
          <SlidersHorizontal size={14} className="text-slate-400" />
          <StatusFilterSelect zh={zh} value={statusFilter} onChange={setStatusFilter} />
          {(search || statusFilter !== 'all') && <button type="button" onClick={() => { setSearch(''); setStatusFilter('all'); }} className="rounded-xl px-2.5 py-2 text-xs font-semibold text-slate-500 hover:bg-slate-100">{zh ? '重置' : 'Reset'}</button>}
          <button type="button" onClick={openCreate} className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-600 px-3 py-2 text-xs font-bold text-white hover:bg-cyan-700"><Plus size={14} />{zh ? '新建模块' : 'New module'}</button>
          <TableExportMenu filename="monitoring-module-catalog" language={zh ? 'zh' : 'en'} disabled={loading || visibleModules.length === 0} exportData={moduleExportData} />
        </div>
      </div>
      <div className="nx-scroll-hint-x overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
        <div className={`grid ${cols} gap-3 border-b border-slate-100 bg-slate-50 px-5 py-3 text-[10px] font-bold uppercase tracking-wide text-slate-500`}>{moduleExportData.headers.map((h, colIdx) => <span key={h} className={colIdx === 0 ? 'nx-mobile-sticky-col -ml-5 pl-5 pr-2' : undefined}>{h}</span>)}<span className="text-right">{zh ? '操作' : 'Actions'}</span></div>
        {loading && <div className="p-10 text-center text-xs text-slate-400">{zh ? '正在加载模块…' : 'Loading modules…'}</div>}
        {!loading && modules.length === 0 && <EmptyState zh={zh} label={zh ? '还没有模块，点击“新建模块”。' : 'No modules yet. Create one to get started.'} />}
        {!loading && modules.length > 0 && visibleModules.length === 0 && <EmptyState zh={zh} label={zh ? '没有匹配当前筛选条件的模块。' : 'No modules match the current filters.'} />}
        {!loading && pagedModules.map((m) => {
          const row = buildMonitoringModuleExportData([m], variants, zh).rows[0];
          return (
            <div key={m.id} className={`grid ${cols} items-center gap-3 border-b border-slate-100 px-5 py-4 last:border-0 hover:bg-cyan-50/30`}>
              {row.map((v, i) => <div key={i} className={`${i === 0 ? 'nx-mobile-sticky-col -ml-5 pl-5 pr-2 ' : ''}truncate text-xs text-slate-600`} title={String(v)}>{i === 6 ? <span className={`inline-flex rounded-full border px-2 py-1 text-[10px] font-bold ${enabled(m.enabled) ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-slate-200 bg-slate-100 text-slate-500'}`}>{String(v)}</span> : String(v)}</div>)}
              <div className="flex flex-nowrap items-center justify-end gap-1">
                <button type="button" aria-label={zh ? '查看模块' : 'View module'} title={zh ? '查看模块' : 'View module'} onClick={() => { setSelectedId(m.id); setDetailOpen(true); }} className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:border-cyan-300 hover:text-cyan-700"><Eye size={15} /></button>
                <button type="button" aria-label={zh ? '编辑模块' : 'Edit module'} title={zh ? '编辑模块' : 'Edit module'} onClick={() => openEdit(m)} className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:border-cyan-300 hover:text-cyan-700"><Pencil size={15} /></button>
                <button type="button" aria-label={zh ? '管理版本' : 'Manage variants'} title={zh ? '管理版本' : 'Manage variants'} onClick={() => openVariantManager(m)} className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-cyan-200 bg-cyan-50 text-cyan-700 hover:border-cyan-300"><Layers3 size={15} /></button>
                <button type="button" aria-label={zh ? '删除模块' : 'Delete module'} title={zh ? '删除模块' : 'Delete module'} onClick={() => void deleteModule(m)} className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-rose-600 hover:bg-rose-50"><Trash2 size={15} /></button>
              </div>
            </div>
          );
        })}
        <Pagination currentPage={page} totalItems={visibleModules.length} itemsPerPage={pageSize} onPageChange={setPage} onItemsPerPageChange={(s) => { setPageSize(s); setPage(1); }} language={zh ? 'zh' : 'en'} itemLabel={zh ? '个模块' : 'modules'} />
      </div>
      {editorOpen && (
        <ModalBackdrop closeLabel={zh ? '关闭模块编辑器' : 'Close module editor'} onClose={closeEditor}>
          <form onSubmit={saveModule} className="relative z-10 flex max-h-[min(900px,92dvh)] w-full max-w-5xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
              <div><h2 className="text-base font-bold text-slate-900">{editingId ? (zh ? '编辑采集模块' : 'Edit module') : (zh ? '新建采集模块' : 'New module')}</h2><p className="mt-1 text-xs text-slate-500">{zh ? '模块定义采集能力，采集版本定义具体实现。' : 'Modules define capabilities; variants define implementations.'}</p></div>
              <button type="button" onClick={closeEditor} className="rounded-lg p-2 text-slate-400 hover:bg-slate-100"><X size={18} /></button>
            </div>
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-6">
              <section>
                <h3 className="mb-3 text-sm font-bold text-slate-900">{zh ? '基本信息' : 'Basic information'}</h3>
                <div className="grid gap-3 sm:grid-cols-2">
                  {([['module_key', '模块 Key', 'Module key', true], ['display_name', '显示名称', 'Display name', true], ['vendor', '厂商', 'Vendor'], ['cli_platform', '平台', 'Platform'], ['feature_domain', '功能域', 'Feature domain'], ['metric_group', '指标类型', 'Metric group'], ['walk_fingerprint', 'Walk 指纹', 'Walk fingerprint']] as const).map(([k, z, e, req]) => (
                    <Input key={k} label={zh ? z : e} value={moduleForm[k]} onChange={(v) => setModuleForm({ ...moduleForm, [k]: v })} required={Boolean(req)} />
                  ))}
                </div>
                <div className="mt-3"><Input label={zh ? '描述' : 'Description'} value={moduleForm.description} onChange={(v) => setModuleForm({ ...moduleForm, description: v })} /></div>
                <label className="mt-3 flex items-center gap-2 text-xs font-semibold text-slate-600"><input type="checkbox" checked={moduleForm.enabled} onChange={(e) => setModuleForm({ ...moduleForm, enabled: e.target.checked })} className="h-4 w-4 accent-cyan-600" />{zh ? '启用模块' : 'Enabled'}</label>
              </section>
              {editingId && (
                <section className="border-t border-slate-100 pt-5">
                  <div className="mb-3 flex items-end justify-between gap-3">
                    <div><h3 className="text-sm font-bold text-slate-900">{zh ? '采集版本' : 'Collection variants'}</h3><p className="mt-0.5 text-xs text-slate-500">{zh ? '这里只展示版本摘要；新增、修改、校验和发布请进入独立的“管理版本”。' : 'This section is read-only; use “Manage variants” for variant CRUD, validation, and publishing.'}</p></div>
                    <button type="button" onClick={() => { if (selectedEditorModule) openVariantManager(selectedEditorModule); }} className="inline-flex shrink-0 items-center gap-1 rounded-xl border border-cyan-200 bg-cyan-50 px-3 py-2 text-xs font-bold text-cyan-700 hover:border-cyan-300"><Layers3 size={14} />{zh ? '管理版本' : 'Manage variants'}</button>
                  </div>
                  <div className="space-y-2">
                    {variants.filter((i) => i.module_id === editingId).map((v) => (
                      <VariantCard key={v.id} variant={v} zh={zh} actions={<><button type="button" onClick={() => { if (selectedEditorModule) openVariantManager(selectedEditorModule, v); }} className="rounded-lg border border-cyan-200 bg-cyan-50 px-2 py-1 text-[10px] font-bold text-cyan-700 hover:border-cyan-300">{zh ? '编辑 JSON' : 'Edit JSON'}</button><span className="rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[9px] font-bold text-slate-600">{displayStatus(v.status, zh)}</span></>} />
                    ))}
                    {variants.filter((i) => i.module_id === editingId).length === 0 && <div className="rounded-xl border border-dashed border-slate-300 p-5 text-center text-xs text-slate-400">{zh ? '暂无采集版本' : 'No variants yet'}</div>}
                  </div>
                </section>
              )}
            </div>
            <div className="flex justify-end gap-2 border-t border-slate-200 px-6 py-4"><button type="button" onClick={closeEditor} className="rounded-xl border border-slate-200 px-4 py-2.5 text-xs font-bold text-slate-600">{zh ? '取消' : 'Cancel'}</button><button type="submit" className="inline-flex items-center gap-2 rounded-xl bg-cyan-600 px-4 py-2.5 text-xs font-bold text-white"><Save size={14} />{editingId ? (zh ? '保存模块' : 'Save module') : (zh ? '创建模块' : 'Create module')}</button></div>
          </form>
        </ModalBackdrop>
      )}
      {variantManagerOpen && selectedModule && (
        <VariantManagerModal
          zh={zh} module={selectedModule} variants={selectedVariants} form={variantForm} editingId={variantEditingId} editorOpen={variantEditorOpen} validation={variantValidation}
          onClose={closeVariantManager}
          onCreate={() => { setVariantEditingId(null); setVariantForm({ ...VARIANT_FORM_DEFAULT }); setVariantValidation({ state: 'idle', message: '' }); setVariantEditorOpen(true); }}
          onEdit={(v) => { setVariantEditingId(v.id); setVariantForm(variantToForm(v)); setVariantValidation({ state: 'idle', message: '' }); setVariantEditorOpen(true); }}
          onTest={(v) => { void runAction(`/api/monitoring/module-variants/${v.id}/test`); }}
          onPublish={(v) => { void runAction(`/api/monitoring/module-variants/${v.id}/publish`); }}
          onDelete={(v) => { void deleteVariant(v); }}
          onCancelEditor={() => { setVariantEditorOpen(false); setVariantEditingId(null); setVariantValidation({ state: 'idle', message: '' }); }}
          onValidate={validateVariantJson} onFormat={formatVariantJson} onCopy={copyVariantJson}
          onFormChange={(patch) => { setVariantForm((c) => ({ ...c, ...patch })); setVariantValidation({ state: 'idle', message: '' }); }}
          onSave={saveVariant}
          onSaveAndTest={async () => { const id = variantEditingId; if (await saveVariant({ preventDefault: () => undefined } as React.FormEvent) && id) await runAction(`/api/monitoring/module-variants/${id}/test`); }}
        />
      )}
      {detailOpen && selectedModule && (
        <ModalBackdrop closeLabel={zh ? '关闭模块详情' : 'Close module details'} onClose={() => setDetailOpen(false)}>
          <div role="dialog" aria-modal="true" className="relative z-10 flex max-h-[min(860px,92dvh)] w-full max-w-3xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
            <div className="flex items-start justify-between border-b border-slate-200 px-6 py-4">
              <div><p className="text-xs font-semibold text-cyan-700">{zh ? '模块详情' : 'Module details'}</p><h2 className="mt-1 text-lg font-bold text-slate-900">{selectedModule.display_name}</h2><p className="mt-1 font-mono text-xs text-slate-500">{selectedModule.module_key}</p></div>
              <button type="button" onClick={() => setDetailOpen(false)} className="rounded-lg p-2 text-slate-400 hover:bg-slate-100"><X size={18} /></button>
            </div>
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-6">
              <div className="grid gap-3 sm:grid-cols-3"><DetailItem label={zh ? '状态' : 'Status'} value={enabled(selectedModule.enabled) ? (zh ? '已启用' : 'Enabled') : (zh ? '已停用' : 'Disabled')} /><DetailItem label={zh ? '厂商' : 'Vendor'} value={selectedModule.vendor || 'generic'} /><DetailItem label={zh ? '指标类型' : 'Metric group'} value={selectedModule.metric_group || '—'} /></div>
              <div className="rounded-xl border border-cyan-100 bg-cyan-50/60 p-3 text-xs leading-5 text-cyan-900">{zh ? '模块是采集能力定义；OID 与指标配置属于采集版本。版本的“校验 JSON”会检查语法、OID 与指标基本结构，不连接设备。' : 'A module defines a collection capability; OIDs and metrics belong to its variants. “Check OID config” validates JSON structure only and does not connect to a device.'}</div>
              <div>
                <div className="mb-3 flex items-center justify-between"><h3 className="text-sm font-bold text-slate-900">{zh ? '采集版本' : 'Variants'}</h3><span className="text-xs text-slate-400">{selectedVariants.length}</span></div>
                <div className="space-y-2">
                  {selectedVariants.map((v) => <div key={v.id} className="rounded-xl border border-slate-200 bg-slate-50 p-3"><div className="flex items-start justify-between gap-2"><div><p className="text-xs font-bold text-slate-800">{v.display_name}</p><p className="mt-1 font-mono text-[10px] text-cyan-700">{v.variant_key}</p></div><span className={`rounded-full border px-2 py-0.5 text-[9px] font-bold ${statusTone(v.status)}`}>{v.status || 'DRAFT'}</span></div><p className="mt-2 text-[10px] text-slate-500">{v.request_timeout_ms}ms 请求 · {v.scrape_timeout_ms}ms 采集</p><OidConfigPreview variant={v} zh={zh} /></div>)}
                  {selectedVariants.length === 0 && <div className="rounded-xl border border-dashed border-slate-300 p-6 text-center text-xs text-slate-400">{zh ? '暂无采集版本' : 'No variants yet'}</div>}
                </div>
              </div>
            </div>
            <div className="flex justify-end gap-2 border-t border-slate-200 px-6 py-4">
              <button type="button" onClick={() => openVariantManager(selectedModule)} className="inline-flex items-center gap-1.5 rounded-xl border border-cyan-200 bg-cyan-50 px-3 py-2 text-xs font-bold text-cyan-700 hover:border-cyan-300"><Layers3 size={14} />{zh ? '管理版本' : 'Manage variants'}</button>
              <button type="button" onClick={() => { setDetailOpen(false); openEdit(selectedModule); }} className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-600 px-3 py-2 text-xs font-bold text-white"><Pencil size={14} />{zh ? '编辑模块' : 'Edit module'}</button>
            </div>
          </div>
        </ModalBackdrop>
      )}
    </section>
  );
};

const VariantManagerModal: React.FC<{
  zh: boolean; module: ModuleRow; variants: VariantRow[]; form: VariantFormState; editingId: string | null; editorOpen: boolean; validation: VariantJsonValidation;
  onClose: () => void; onCreate: () => void; onEdit: (v: VariantRow) => void; onTest: (v: VariantRow) => void; onPublish: (v: VariantRow) => void; onDelete: (v: VariantRow) => void;
  onCancelEditor: () => void; onValidate: () => void; onFormat: () => void; onCopy: () => void | Promise<void>; onFormChange: (p: Partial<VariantFormState>) => void;
  onSave: (e: React.FormEvent) => void | Promise<unknown>; onSaveAndTest: () => void | Promise<void>;
}> = ({ zh, module, variants, form, editingId, editorOpen, validation, onClose, onCreate, onEdit, onTest, onPublish, onDelete, onCancelEditor, onValidate, onFormat, onCopy, onFormChange, onSave, onSaveAndTest }) => {
  useEscapeClose(true, onClose);
  useEscapeClose(editorOpen, onCancelEditor);
  const jsonStats = useMemo(() => {
    try { const p = JSON.parse(form.oid_config || '{}'); if (!p || typeof p !== 'object' || Array.isArray(p)) return null; return { walks: Array.isArray(p.walk) ? p.walk.length : 0, gets: Array.isArray(p.get) ? p.get.length : 0, metrics: Array.isArray(p.metrics) ? p.metrics.length : 0 }; } catch { return null; }
  }, [form.oid_config]);
  const handleJsonKeyDown: React.KeyboardEventHandler<HTMLTextAreaElement> = (e) => {
    if (e.key !== 'Tab') return;
    e.preventDefault(); const t = e.currentTarget, s = t.selectionStart;
    onFormChange({ oid_config: `${form.oid_config.slice(0, s)}  ${form.oid_config.slice(t.selectionEnd)}` });
    window.requestAnimationFrame(() => { t.selectionStart = s + 2; t.selectionEnd = s + 2; });
  };
  const jsonBorder = validation.state === 'invalid' ? 'border-rose-400 focus:border-rose-300' : validation.state === 'valid' ? 'border-emerald-400 focus:border-emerald-300' : 'border-slate-700 focus:border-cyan-400';

  return (
    <ModalBackdrop closeLabel={zh ? '关闭采集版本管理' : 'Close variant manager'} onClose={onClose}>
      <div role="dialog" aria-modal="true" className="relative z-10 flex max-h-[min(900px,92dvh)] w-full max-w-6xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
        <div className="flex items-start justify-between border-b border-slate-200 px-6 py-4">
          <div><p className="text-xs font-semibold text-cyan-700">{zh ? '采集版本管理' : 'Collection variant manager'}</p><h2 className="mt-1 text-lg font-bold text-slate-900">{module.display_name}</h2><p className="mt-1 font-mono text-xs text-slate-500">{module.module_key}</p></div>
          <button type="button" onClick={onClose} className="rounded-lg p-2 text-slate-400 hover:bg-slate-100"><X size={18} /></button>
        </div>
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-6">
          <section>
            <div className="mb-3 flex items-end justify-between gap-3">
              <div><h3 className="text-sm font-bold text-slate-900">{zh ? '版本列表' : 'Variants'}</h3><p className="mt-0.5 text-xs text-slate-500">{zh ? '每个版本对应一套可发布的 OID 与指标配置。' : 'Each variant is a publishable OID and metric configuration.'}</p></div>
              <button type="button" onClick={onCreate} className="inline-flex shrink-0 items-center gap-1 rounded-xl border border-cyan-200 bg-cyan-50 px-3 py-2 text-xs font-bold text-cyan-700 hover:border-cyan-300"><Plus size={14} />{zh ? '新增版本' : 'New variant'}</button>
            </div>
            <div className="space-y-2">
              {variants.map((v) => (
                <VariantCard key={v.id} variant={v} zh={zh} showScope actions={<>
                  <ActionButton icon={<Pencil size={12} />} label={zh ? '编辑版本' : 'Edit variant'} onClick={() => onEdit(v)} iconOnly />
                  <ActionButton icon={<ShieldCheck size={12} />} label={zh ? '校验 JSON' : 'Validate JSON'} onClick={() => onTest(v)} iconOnly />
                  <ActionButton icon={<CheckCircle2 size={12} />} label={zh ? '发布版本' : 'Publish variant'} onClick={() => onPublish(v)} iconOnly />
                  <ActionButton icon={<Trash2 size={12} />} label={zh ? '删除版本' : 'Delete variant'} onClick={() => onDelete(v)} iconOnly />
                  <span className={`rounded-full border px-2 py-0.5 text-[9px] font-bold ${statusTone(v.status)}`}>{displayStatus(v.status, zh)}</span>
                </>} />
              ))}
              {variants.length === 0 && <div className="rounded-xl border border-dashed border-slate-300 p-6 text-center text-xs text-slate-400">{zh ? '暂无采集版本' : 'No variants yet'}</div>}
            </div>
          </section>
          {editorOpen && (
            <form onSubmit={onSave} className="rounded-xl border border-cyan-200 bg-cyan-50/40 p-4">
              <div className="mb-3"><h3 className="text-sm font-bold text-slate-800">{editingId ? (zh ? '编辑采集版本' : 'Edit variant') : (zh ? '新增采集版本' : 'New variant')}</h3><p className="mt-0.5 text-[11px] text-slate-500">{zh ? 'JSON 是版本的主配置；保存前会校验语法、OID 和指标结构。' : 'JSON is the primary configuration; syntax, OIDs, and metrics are checked before saving.'}</p></div>
              <section className="rounded-xl border border-cyan-200 bg-white p-4 shadow-sm">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div><h4 className="text-sm font-bold text-slate-900">{zh ? 'OID / 指标 JSON' : 'OID / metric JSON'}<span className="ml-2 rounded-full bg-cyan-50 px-2 py-0.5 text-[10px] font-semibold text-cyan-700">{zh ? '主配置' : 'Primary config'}</span></h4><p className="mt-1 text-[11px] text-slate-500">{zh ? '建议使用格式化后的双空格缩进；Tab 键会自动插入两个空格。' : 'Use two-space indentation; Tab inserts two spaces.'}</p></div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button type="button" onClick={onFormat} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1.5 text-[11px] font-bold text-slate-600 hover:border-cyan-300"><RefreshCw size={13} />{zh ? '格式化' : 'Format'}</button>
                    <button type="button" onClick={onValidate} className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-200 bg-cyan-50 px-2.5 py-1.5 text-[11px] font-bold text-cyan-700 hover:border-cyan-300"><ShieldCheck size={13} />{zh ? '校验 JSON' : 'Validate JSON'}</button>
                    <button type="button" onClick={() => void onCopy()} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1.5 text-[11px] font-bold text-slate-600 hover:border-cyan-300"><Copy size={13} />{zh ? '复制' : 'Copy'}</button>
                  </div>
                </div>
                <div className="mt-3 grid gap-4 xl:grid-cols-[minmax(0,1fr)_200px]">
                  <textarea aria-label={zh ? 'OID 与指标 JSON 配置' : 'OID and metric JSON configuration'} value={form.oid_config} onChange={(e) => onFormChange({ oid_config: e.target.value })} onKeyDown={handleJsonKeyDown} rows={30} wrap="off" spellCheck={false} className={`mt-3 min-h-[36rem] w-full resize-y rounded-xl border bg-slate-950 p-4 font-mono text-[12px] leading-6 text-slate-100 shadow-inner outline-none ${jsonBorder}`} />
                  <aside className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-600">
                    <h5 className="text-xs font-bold text-slate-800">{zh ? '结构概览' : 'Structure overview'}</h5>
                    <div className="mt-3 space-y-2">{([['walk', jsonStats?.walks], ['get', jsonStats?.gets], ['metrics', jsonStats?.metrics]] as const).map(([k, v]) => <div key={k} className="flex items-center justify-between"><span>{k}</span><strong className="text-slate-900">{v ?? 0}</strong></div>)}</div>
                    <p className="mt-4 leading-5 text-slate-500">{zh ? 'walk/get 是采集范围，metrics 决定导出的 Prometheus 指标和标签。' : 'walk/get define collection scope; metrics define Prometheus names and labels.'}</p>
                  </aside>
                </div>
                <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                  <span className="text-[11px] text-slate-400">{zh ? '支持数字 OID 或 MIB::对象名；保存和发布时后端会再次严格校验。' : 'Numeric OIDs and MIB::object names are supported; the backend validates again on save and publish.'}</span>
                  {validation.state !== 'idle' && <p role="status" className={validation.state === 'valid' ? 'text-emerald-700' : 'text-rose-700'}>{validation.message}</p>}
                </div>
              </section>
              <details className="mt-4 rounded-xl border border-slate-200 bg-white p-4">
                <summary className="cursor-pointer text-xs font-bold text-slate-700">{zh ? '采集参数与适配范围' : 'Collection parameters and compatibility scope'}</summary>
                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  {([
                    ['variant_key', '版本 Key', 'Variant key', undefined, true], ['display_name', '显示名称', 'Display name', undefined, true],
                    ['supported_platforms', '支持平台（逗号分隔）', 'Supported platforms (comma separated)', 'h3c_comware_v7,h3c_comware_v9'],
                    ['supported_models', '支持型号/系列（逗号分隔）', 'Supported models/series (comma separated)', 'S6800,S10500'],
                    ['supported_version_scope', '支持软件版本（逗号分隔）', 'Supported software versions (comma separated)', 'Comware V7,Comware V9'],
                    ['max_repetitions', '最大重复数', 'Max repetitions'], ['request_timeout_ms', '请求超时（毫秒）', 'Request timeout (ms)'],
                    ['scrape_timeout_ms', '采集超时（毫秒）', 'Scrape timeout (ms)'], ['retries', '重试次数', 'Retries'],
                  ] as const).map(([k, z, e, ph, req]) => <Input key={k} label={zh ? z : e} value={form[k]} onChange={(v) => onFormChange({ [k]: v })} placeholder={ph} required={Boolean(req)} />)}
                </div>
              </details>
              <div className="mt-4 flex justify-end gap-2">
                <button type="button" onClick={onCancelEditor} className="rounded-xl border border-slate-200 px-4 py-2.5 text-xs font-bold text-slate-600">{zh ? '取消' : 'Cancel'}</button>
                <button type="button" onClick={() => void onSaveAndTest()} disabled={!editingId} className="inline-flex items-center gap-1.5 rounded-xl border border-cyan-200 bg-cyan-50 px-4 py-2.5 text-xs font-bold text-cyan-700 hover:border-cyan-300 disabled:cursor-not-allowed disabled:opacity-40"><TestTube2 size={14} />{editingId ? (zh ? '保存并测试' : 'Save & test') : (zh ? '保存后测试' : 'Save before test')}</button>
                <button type="submit" className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-600 px-4 py-2.5 text-xs font-bold text-white"><Save size={14} />{editingId ? (zh ? '保存版本' : 'Save variant') : (zh ? '创建版本' : 'Create variant')}</button>
              </div>
            </form>
          )}
        </div>
        {!editorOpen && <div className="flex justify-end border-t border-slate-200 px-6 py-4"><button type="button" onClick={onClose} className="rounded-xl bg-cyan-600 px-4 py-2.5 text-xs font-bold text-white">{zh ? '完成' : 'Done'}</button></div>}
      </div>
    </ModalBackdrop>
  );
};

const CollectorNoticeView: React.FC<{ notice: CollectorNotice; zh: boolean; onDismiss?: () => void }> = ({ notice, zh, onDismiss }) => {
  const toneClass = { loading: 'border-blue-200 bg-blue-50 text-blue-800', success: 'border-blue-200 bg-blue-50 text-blue-800', warning: 'border-amber-200 bg-amber-50 text-amber-800', error: 'border-rose-200 bg-rose-50 text-rose-800' }[notice.tone];
  return (
    <div role={notice.tone === 'error' ? 'alert' : 'status'} className={`flex items-start justify-between gap-3 rounded-lg border px-3 py-2.5 text-xs leading-5 ${toneClass}`}>
      <div className="flex min-w-0 items-start gap-2">{notice.tone === 'loading' ? <RefreshCw size={14} className="mt-0.5 shrink-0 animate-spin" /> : notice.tone === 'error' ? <CircleAlert size={14} className="mt-0.5 shrink-0" /> : <CheckCircle2 size={14} className="mt-0.5 shrink-0" />}<span>{notice.message}</span></div>
      {onDismiss && <button type="button" onClick={onDismiss} aria-label={zh ? '关闭提示' : 'Dismiss'} className="shrink-0 rounded p-0.5 opacity-70 hover:bg-white/70 hover:opacity-100"><X size={14} /></button>}
    </div>
  );
};

const StorageProtectionSettingsCard: React.FC<{ zh: boolean; apiRequest: MonitoringApiRequest }> = ({ zh, apiRequest }) => {
  const [settings, setSettings] = useState<StorageProtectionSettings | null>(null);
  const [valueGiB, setValueGiB] = useState('10');
  const [loadingSettings, setLoadingSettings] = useState(true);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [saveMessage, setSaveMessage] = useState('');
  const [saveError, setSaveError] = useState(false);
  const hasInitRef = useRef(false), subValRef = useRef<number | null>(null), subReqRef = useRef<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const p = await apiRequest('/api/monitoring/storage-protection') as StorageProtectionSettings;
      setSettings(p); setLoadError('');
      if (!hasInitRef.current) { setValueGiB((p.min_free_disk_space_bytes / (1024 ** 3)).toFixed(2)); hasInitRef.current = true; }
    } catch (e) { setLoadError(e instanceof Error ? e.message : String(e)); }
    finally { setLoadingSettings(false); }
  }, [apiRequest]);
  useEffect(() => { void refresh(); }, [refresh]);

  const rtState = String(settings?.runtime_state || 'UNKNOWN').toUpperCase();
  const envState = String(settings?.env_sync_state || 'UNAVAILABLE').toUpperCase();
  const envPending = Boolean(settings?.env_sync_ready) && envState === 'PENDING';
  const recovering = rtState === 'FAILED' && settings?.runtime_error_code === 'PROCESS_EXITED';
  const restartFailed = rtState === 'FAILED' && !recovering;
  const restartPending = Boolean(settings?.managed) && !restartFailed && (['RESTART_REQUESTED', 'RESTARTING', 'STARTING'].includes(rtState) || recovering || settings?.active_min_free_disk_space_bytes !== settings?.min_free_disk_space_bytes);

  useEffect(() => {
    if (!restartPending && !envPending) return;
    const t = window.setInterval(() => { void refresh(); }, 1000);
    return () => window.clearInterval(t);
  }, [envPending, refresh, restartPending]);

  useEffect(() => {
    const sv = subValRef.current;
    if (sv === null || !settings) return;
    if (restartFailed) { subValRef.current = null; subReqRef.current = null; setSaveMessage(''); setSaveError(false); return; }
    if (!restartPending && rtState === 'RUNNING' && settings.min_free_disk_space_bytes === sv && settings.active_min_free_disk_space_bytes === sv && settings.env_sync_state === 'SYNCED' && settings.env_sync_request_id === subReqRef.current) {
      setSaveMessage(zh ? '已生效。' : 'Applied.'); subValRef.current = null; subReqRef.current = null;
    }
  }, [restartFailed, restartPending, rtState, settings, zh]);

  const numGiB = Number(valueGiB), newBytes = Number.isFinite(numGiB) ? Math.round(numGiB * (1024 ** 3)) : 0;
  const inRange = numGiB >= 0.5 && numGiB <= 16384;
  const hasChanges = Boolean(settings) && (newBytes !== settings?.min_free_disk_space_bytes || restartFailed);
  const save = async () => {
    if (!settings?.managed || !settings.env_sync_ready || !inRange || saving || !hasChanges) return;
    if (!window.confirm(zh ? `设为 ${numGiB.toFixed(2)} GiB 并立即重启 VictoriaMetrics，期间采集写入会短暂停止。继续吗？` : `Set the threshold to ${numGiB.toFixed(2)} GiB. The host .env will be backed up and synchronized before VictoriaMetrics restarts; metric writes will pause briefly. Continue?`)) return;
    setSaving(true); setSaveMessage(''); setSaveError(false);
    try {
      const p = await apiRequest('/api/monitoring/storage-protection', { method: 'PUT', body: JSON.stringify({ min_free_disk_space_bytes: newBytes }) }) as StorageProtectionSettings;
      setSettings(p); setValueGiB((p.min_free_disk_space_bytes / (1024 ** 3)).toFixed(2));
      subValRef.current = p.min_free_disk_space_bytes; subReqRef.current = p.request_id || null;
      setSaveMessage(zh ? '正在同步并重启…' : 'Syncing and restarting…'); await refresh();
    } catch (e) { subValRef.current = null; subReqRef.current = null; setSaveMessage(e instanceof Error ? e.message : String(e)); setSaveError(true); void refresh(); }
    finally { setSaving(false); }
  };

  const stateLabels: Record<string, [string, string]> = { RUNNING: ['运行中', 'Running'], STARTING: ['启动中', 'Starting'], RESTARTING: ['容器重启中', 'Container restarting'], RESTART_REQUESTED: ['等待重启', 'Restart requested'], FAILED: ['启动失败', 'Failed to start'], STOPPING: ['停止中', 'Stopping'], UNMANAGED: ['当前部署不支持页面调整', 'Not managed by this deployment'], UNKNOWN: ['状态未知', 'Unknown'] };
  const stateTone = restartFailed ? 'border-red-200 bg-red-50 text-red-700' : restartPending ? 'border-amber-200 bg-amber-50 text-amber-700' : rtState === 'RUNNING' ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-slate-200 bg-slate-50 text-slate-600';
  const stateText = recovering ? (zh ? '进程异常，自动恢复中' : 'Recovering process') : (stateLabels[rtState] || stateLabels.UNKNOWN)[zh ? 0 : 1];
  const envTone = envState === 'SYNCED' ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : envState === 'FAILED' || envState === 'UNAVAILABLE' ? 'border-red-200 bg-red-50 text-red-700' : 'border-amber-200 bg-amber-50 text-amber-700';
  const envText = envState === 'SYNCED' ? (zh ? '.env 已同步' : '.env synced') : envState === 'PENDING' ? (zh ? '同步中' : 'Syncing') : envState === 'FAILED' ? `${zh ? '同步失败' : 'Sync failed'}${settings?.env_sync_error_code ? ` (${settings.env_sync_error_code})` : ''}` : (zh ? '同步未就绪' : 'Sync unavailable');

  if (!loadingSettings && !loadError && !restartFailed && (!settings?.managed || !settings?.env_sync_ready)) {
    return (
      <details className="rounded-xl border border-slate-200 bg-slate-50/70 px-4 py-2.5 shadow-sm">
        <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-2 text-xs text-slate-600 marker:hidden">
          <span className="flex items-center gap-2"><Database size={15} className="shrink-0 text-slate-500" /><strong className="font-semibold text-slate-800">{zh ? 'VictoriaMetrics 磁盘保护' : 'VictoriaMetrics disk protection'}</strong><span className="rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-600">{!settings?.managed ? (zh ? '当前部署未启用' : 'Not managed here') : (zh ? '主机同步未安装' : 'Host sync not installed')}</span></span>
          <span className="text-[11px] text-slate-500">{zh ? '默认阈值：' : 'Threshold: '}<strong className="font-semibold text-slate-700">{formatGiB(settings?.active_min_free_disk_space_bytes ?? settings?.min_free_disk_space_bytes)}</strong></span>
        </summary>
        <p className="mt-2 border-t border-slate-200/80 pt-2 text-[11px] leading-5 text-slate-500">
          {!settings?.managed ? (zh ? '当前环境未挂载 VictoriaMetrics 运行时配置目录，页面在线调整仅在 Docker 主机部署模式下可用。' : 'VictoriaMetrics runtime configuration directory is not mounted in this environment; in-UI threshold changes are available on Docker hosts.') : (zh ? '当前主机尚未安装 .env 同步服务，请先在 Docker 宿主机运行 install_vm_storage_env_sync.sh 后再通过页面调整磁盘保护阈值。' : 'Host .env synchronization is not installed yet. Run install_vm_storage_env_sync.sh on the Docker host to enable in-UI threshold updates.')}
        </p>
      </details>
    );
  }
  const inputDisabled = loadingSettings || saving || !settings?.managed || !settings?.env_sync_ready || restartPending || envPending;
  return (
    <section className="rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <Database size={16} className="shrink-0 text-blue-600" />
          <h3 className="text-sm font-semibold text-slate-900">{zh ? 'VictoriaMetrics 磁盘保护' : 'VictoriaMetrics disk protection'}</h3>
          <span role="status" aria-live="polite" className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${stateTone}`}>{stateText}</span>
          {settings && !loadingSettings && <span title={zh ? '主机 .env 同步状态' : 'Host .env sync status'} role={envState === 'FAILED' || !settings.env_sync_ready ? 'alert' : 'status'} className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${envTone}`}>{envText}</span>}
        </div>
        <span className="text-xs text-slate-600">{zh ? '当前生效：' : 'Active: '}<strong className="font-semibold text-slate-900">{formatGiB(settings?.active_min_free_disk_space_bytes)}</strong></span>
      </div>
      <div className="mt-2 flex flex-col gap-3 sm:flex-row sm:items-end">
        <label className="block text-xs font-medium text-slate-600">{zh ? '最小剩余空间' : 'Minimum free space'}
          <span className="mt-1 flex w-40 overflow-hidden rounded-md border border-slate-200 focus-within:border-blue-500">
            <input type="number" min="0.5" max="16384" step="0.25" value={valueGiB} onChange={(e) => setValueGiB(e.target.value)} disabled={inputDisabled} className="min-w-0 flex-1 px-2.5 py-1.5 text-sm text-slate-900 outline-none disabled:bg-slate-50 disabled:text-slate-500" />
            <span className="flex items-center border-l border-slate-200 bg-slate-50 px-2 text-xs text-slate-500">GiB</span>
          </span>
        </label>
        <button type="button" aria-label={zh ? '保存并重启 VictoriaMetrics' : 'Save and restart VictoriaMetrics'} onClick={() => void save()} disabled={inputDisabled || !inRange || !hasChanges} className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-md bg-blue-600 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50 sm:ml-auto">
          <RefreshCw size={13} className={saving || restartPending ? 'animate-spin' : ''} />{saving ? (zh ? '保存中…' : 'Saving…') : restartPending ? (zh ? '重启中…' : 'Restarting…') : (zh ? '保存' : 'Save')}
        </button>
      </div>
      <div className="mt-2 flex items-start gap-1.5 text-[11px] leading-4 text-red-700"><CircleAlert size={13} className="mt-0.5 shrink-0" /><p>{zh ? '保存会立即重启 VictoriaMetrics，期间指标写入短暂停止；阈值高于空闲空间时将拒收新指标。' : 'Saving immediately restarts VictoriaMetrics. Metric writes pause briefly; a threshold above free space rejects new metrics.'}</p></div>
      {restartFailed && <p role="alert" className="mt-2 text-xs text-red-700">{zh ? `启动失败（${settings?.runtime_error_code || '未知错误'}），修改数值后可重试。` : `Startup failed (${settings?.runtime_error_code || 'unknown'}); change the value and retry.`}</p>}
      {loadError && <p role="alert" className="mt-2 text-xs text-red-700">{loadError}</p>}
      {saveMessage && <p role={restartFailed || loadError || saveError ? 'alert' : 'status'} className={`mt-2 text-xs ${restartFailed || loadError || saveError ? 'text-red-700' : 'text-blue-700'}`}>{saveMessage}</p>}
      {!inRange && <p className="mt-2 text-xs text-red-700">{zh ? '范围：0.5–16384 GiB。' : 'Range: 0.5–16384 GiB.'}</p>}
    </section>
  );
};

const CollectorManagementSection: React.FC<{ zh: boolean; collectors: CollectorRow[]; loading: boolean; errorMessage: string; runCollectorRequest: CollectorRequest; apiRequest: MonitoringApiRequest }> = ({ zh, collectors, loading, errorMessage, runCollectorRequest, apiRequest }) => {
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | 'enabled' | 'disabled'>('all');
  const [editorOpen, setEditorOpen] = useState(false);
  const [detail, setDetail] = useState<CollectorRow | null>(null);
  const [opsCollector, setOpsCollector] = useState<CollectorRow | null>(null);
  const [configVersions, setConfigVersions] = useState<CollectorConfigVersionRow[]>([]);
  const [configsLoading, setConfigsLoading] = useState(false);
  const [pageNotice, setPageNotice] = useState<CollectorNotice | null>(null);
  const [editorNotice, setEditorNotice] = useState<CollectorNotice | null>(null);
  const [opNotice, setOpNotice] = useState<CollectorNotice | null>(null);
  const [pendingOp, setPendingOp] = useState<CollectorOperationKind | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [remoteWriteRedacted, setRemoteWriteRedacted] = useState(false);
  const [form, setForm] = useState({ ...COLLECTOR_FORM_DEFAULT });

  const formIsLocal = form.collector_type.trim().toUpperCase() === 'LOCAL';
  const showSiteId = !formIsLocal || editingId !== 'collector-local';
  const detailSummary = detail ? summarizeCollector(detail, zh) : null;
  useEscapeClose(editorOpen, () => setEditorOpen(false));
  useEscapeClose(Boolean(detail), () => setDetail(null));
  useEscapeClose(Boolean(opsCollector) && !pendingOp, () => setOpsCollector(null));

  const q = search.trim().toLowerCase();
  const visibleCollectors = collectors.filter((c) => (!q || [c.name, c.code, c.site_id, c.collector_type, c.status, c.collection_probe?.state].some((v) => String(v || '').toLowerCase().includes(q))) && (statusFilter === 'all' || (statusFilter === 'enabled' ? enabled(c.enabled) : !enabled(c.enabled))));
  const { page, setPage, pageSize, setPageSize, paged: pagedCollectors } = usePagedList(visibleCollectors, [search, statusFilter]);
  const exportData = buildMonitoringCollectorExportData(visibleCollectors, zh, displayCollectorType, displayStatus, summarizeCollector);

  useEffect(() => { if (opsCollector) { const l = collectors.find((c) => c.id === opsCollector.id); if (l) setOpsCollector(l); } }, [collectors, opsCollector?.id]);
  useEffect(() => { if (detail) { const l = collectors.find((c) => c.id === detail.id); if (l) setDetail(l); } }, [collectors, detail?.id]);
  const loadConfigs = useCallback(async (id: string) => {
    setConfigsLoading(true);
    try { const p = await apiRequest(`/api/monitoring/collectors/${encodeURIComponent(id)}/configs`) as { items?: CollectorConfigVersionRow[] }; setConfigVersions(Array.isArray(p?.items) ? p.items : []); }
    catch { setConfigVersions([]); } finally { setConfigsLoading(false); }
  }, [apiRequest]);
  useEffect(() => { if (!opsCollector?.id) { setConfigVersions([]); return; } void loadConfigs(opsCollector.id); }, [loadConfigs, opsCollector?.id]);

  const openCreate = () => { setEditingId(null); setRemoteWriteRedacted(false); setEditorNotice(null); setForm({ ...COLLECTOR_FORM_DEFAULT }); setEditorOpen(true); };
  const openEdit = (c: CollectorRow) => {
    const redacted = c.remote_write_endpoint === '[REDACTED]';
    setEditingId(c.id); setRemoteWriteRedacted(redacted); setEditorNotice(null);
    setForm({ ...COLLECTOR_FORM_DEFAULT, name: c.name || '', code: c.code || '', site_id: c.site_id || '', collector_type: c.collector_type || 'LOCAL', management_address: c.management_address || '', remote_write_endpoint: redacted ? '' : c.remote_write_endpoint || '', enabled: enabled(c.enabled) });
    setEditorOpen(true);
  };
  const saveCollector = async (e: React.FormEvent) => {
    e.preventDefault();
    const body: Record<string, unknown> = { name: form.name, collector_type: form.collector_type, enabled: form.enabled };
    if (!editingId) body.code = form.code;
    if (showSiteId) body.site_id = form.site_id;
    if (!formIsLocal) {
      body.management_address = form.management_address;
      if (form.remote_write_endpoint.trim()) body.remote_write_endpoint = form.remote_write_endpoint.trim();
      else if (!editingId) body.remote_write_endpoint = '';
    }
    const res = await runCollectorRequest(editingId ? `/api/monitoring/collectors/${editingId}` : '/api/monitoring/collectors', editingId ? 'PATCH' : 'POST', body);
    if ('payload' in res) {
      setEditorOpen(false); setEditorNotice(null);
      const ss = String(res.payload.configuration_sync || '');
      setPageNotice(ss === 'SCHEDULED'
        ? { tone: 'success', message: form.enabled ? (zh ? '采集器已启用，正在同步采集配置。' : 'Collector enabled; collection config is syncing.') : (zh ? '采集器已停用，正在应用空目标配置。' : 'Collector disabled; an empty target config is being applied.') }
        : ss === 'SCHEDULE_FAILED' ? { tone: 'warning', message: zh ? '启停状态已保存，但未能启动运行配置同步，请检查后端日志。' : 'Enablement was saved, but runtime config sync could not be started. Check the backend logs.' }
        : { tone: 'success', message: editingId ? (zh ? '采集器信息已保存。' : 'Collector details saved.') : (zh ? '采集器记录已创建。' : 'Collector record created.') });
    } else setEditorNotice({ tone: 'error', message: zh ? `保存失败：${res.error}` : `Save failed: ${res.error}` });
  };
  const deleteCollector = async (c: CollectorRow) => {
    if (!window.confirm(zh ? `确定删除采集器“${c.name}”吗？` : `Delete collector “${c.name}”?`)) return;
    const res = await runCollectorRequest(`/api/monitoring/collectors/${c.id}`, 'DELETE');
    if ('payload' in res) { setDetail(null); setOpsCollector(null); setPageNotice({ tone: 'success', message: zh ? '采集器记录已删除。' : 'Collector record deleted.' }); }
    else setPageNotice({ tone: 'error', message: zh ? `删除失败：${res.error}` : `Delete failed: ${res.error}` });
  };
  const formatReloadWarn = (rs: Record<string, unknown>, ver: string, writtenOnly: boolean) => {
    const failed = [rs.snmp_exporter === false ? 'SNMP Exporter' : null, rs.vmagent === false ? 'vmagent' : null].filter(Boolean);
    const comp = failed.length ? failed.join(' / ') : (zh ? '本地采集组件' : 'local collector services');
    return writtenOnly ? (zh ? `配置制品 ${ver} 已写入磁盘，但 ${comp} 热重载待重试（运行状态保持待重载）。` : `Artifact ${ver} was written to disk, but ${comp} reload is pending retry.`)
      : (zh ? `配置 ${ver} 已切换，但 ${comp} 重载失败；请检查运行状态。` : `Config ${ver} switched, but ${comp} reload failed; check runtime status.`);
  };
  const runOp = async (kind: CollectorOperationKind) => {
    if (!opsCollector || pendingOp) return;
    const prompts: Partial<Record<CollectorOperationKind, string>> = {
      compile: zh ? '编译会生成新的配置版本并更新采集分配记录。继续吗？' : 'Compile creates a new config version and updates collection assignments. Continue?',
      publish: zh ? '发布会切换当前监控运行配置。确认继续发布？' : 'Publishing switches the active monitoring runtime configuration. Continue?',
      rollback: zh ? '回滚会恢复上一个已验证的配置版本并触发本地重载。确认继续？' : 'Rollback restores the previous validated config version and reloads local services. Continue?',
    };
    if (prompts[kind] && !window.confirm(prompts[kind])) return;
    const labels: Record<CollectorOperationKind, string> = { compile: zh ? '配置编译' : 'Config compile', publish: zh ? '配置发布' : 'Config publish', rollback: zh ? '配置回滚' : 'Config rollback', validate: zh ? '配置校验' : 'Config validation', test: zh ? '连通性探测' : 'Connectivity test' };
    setPendingOp(kind); setOpNotice({ tone: 'loading', message: zh ? `${labels[kind]}中…` : `${labels[kind]} in progress…` });
    const res = await runCollectorRequest(`/api/monitoring/collectors/${opsCollector.id}/${kind}`);
    if ('error' in res) {
      const det = res.detail && typeof res.detail === 'object' ? res.detail as Record<string, unknown> : null;
      const rs = det?.reload_status && typeof det.reload_status === 'object' ? det.reload_status as Record<string, unknown> : null;
      if (kind === 'publish' && det?.artifact_written === true && rs) {
        const w = formatReloadWarn(rs, det.config_version ? `v${String(det.config_version)}` : '', true);
        setOpNotice({ tone: 'warning', message: w }); setPageNotice({ tone: 'warning', message: w }); void loadConfigs(opsCollector.id); setPendingOp(null); return;
      }
      const m = zh ? `${labels[kind]}失败：${res.error}` : `${labels[kind]} failed: ${res.error}`;
      setOpNotice({ tone: 'error', message: m }); setPageNotice({ tone: 'error', message: m }); setPendingOp(null); return;
    }
    const p = res.payload, st = String(p.status || '').toUpperCase(), ver = p.config_version ? `v${String(p.config_version)}` : '', cnt = typeof p.assignment_count === 'number' ? p.assignment_count : null;
    const rs = p.reload_status && typeof p.reload_status === 'object' ? p.reload_status as Record<string, unknown> : { snmp_exporter: p.snmp_exporter_reload, vmagent: p.vmagent_reload };
    let tone: CollectorNotice['tone'] = 'success', msg = '';
    if (kind === 'compile') {
      msg = st === 'UNCHANGED' ? (zh ? `配置未变化，继续使用 ${ver || '现有版本'}，${cnt ?? 0} 个采集分配。` : `Config unchanged; keeping ${ver || 'the current version'} with ${cnt ?? 0} assignments.`) : (zh ? `配置已编译：${ver || '版本号未知'}，${cnt ?? 0} 个采集分配。` : `Config compiled: ${ver || 'version unknown'}, ${cnt ?? 0} assignments.`);
      void loadConfigs(opsCollector.id);
    } else if (kind === 'publish' || kind === 'rollback') {
      if (rs.snmp_exporter === false || rs.vmagent === false) { tone = 'warning'; msg = formatReloadWarn(rs, ver, false); }
      else msg = kind === 'publish' ? (zh ? `配置发布完成：${ver || '版本号未知'}，状态 ${st || '未知'}。` : `Config publish completed: ${ver || 'version unknown'}, status ${st || 'unknown'}.`) : (zh ? `已回滚到 ${ver || '上一版本'}。` : `Rolled back to ${ver || 'previous version'}.`);
      void loadConfigs(opsCollector.id);
    } else if (kind === 'validate') {
      const valid = Boolean(p.valid), errs = Array.isArray(p.errors) ? p.errors.map(String) : [];
      tone = valid ? 'success' : 'error';
      msg = valid ? (zh ? `配置 ${ver} 校验通过。` : `Config ${ver} validation passed.`) : (zh ? `配置 ${ver} 校验失败：${errs.join(', ') || '未知错误'}` : `Config ${ver} validation failed: ${errs.join(', ') || 'unknown error'}`);
    } else {
      const rts = String(p.runtime_status || st || 'UNKNOWN').toUpperCase();
      const comps = p.runtime_components && typeof p.runtime_components === 'object' ? Object.entries(p.runtime_components as Record<string, unknown>).map(([k, v]) => `${k}=${String(v)}`).join(', ') : '';
      tone = st === 'PASS' ? 'success' : st === 'FAILED' ? 'error' : 'warning';
      msg = zh ? `探测结果：${displayStatus(rts, true)}${comps ? `（${comps}）` : ''}` : `Probe result: ${rts}${comps ? ` (${comps})` : ''}`;
    }
    setOpNotice({ tone, message: msg }); setPageNotice({ tone, message: msg }); setPendingOp(null);
  };

  return (
    <section className="space-y-3">
      {errorMessage && <div role="alert" className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-700"><CircleAlert size={16} className="mt-0.5 shrink-0" /><span>{errorMessage}</span></div>}
      <StorageProtectionSettingsCard zh={zh} apiRequest={apiRequest} />
      <ListToolbar className="flex-col items-stretch rounded-2xl border border-slate-200 bg-white p-3 shadow-sm sm:flex-row sm:items-center" leadingAction={<button type="button" onClick={openCreate} className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-bold text-white hover:bg-blue-700"><Plus size={15} />{zh ? '新建' : 'New'}</button>}>
        <ListSearchInput language={zh ? 'zh' : 'en'} className="w-full sm:max-w-[320px]" aria-label={zh ? '搜索名称、编码、站点或状态' : 'Search name, code, site, or status'} value={search} onChange={(e) => setSearch(e.target.value)} onClear={() => setSearch('')} placeholder={zh ? '搜索名称、编码、站点或状态' : 'Search name, code, site, or status'} />
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <SlidersHorizontal size={14} className="text-slate-400" />
          <StatusFilterSelect zh={zh} value={statusFilter} onChange={setStatusFilter} />
          {(search || statusFilter !== 'all') && <button type="button" onClick={() => { setSearch(''); setStatusFilter('all'); }} className="rounded-xl px-2.5 py-2 text-xs font-semibold text-slate-500 hover:bg-slate-100">{zh ? '重置' : 'Reset'}</button>}
          <TableExportMenu filename="monitoring-collectors" language={zh ? 'zh' : 'en'} disabled={loading || visibleCollectors.length === 0} exportData={exportData} />
        </div>
      </ListToolbar>
      {pageNotice && <CollectorNoticeView notice={pageNotice} zh={zh} onDismiss={() => setPageNotice(null)} />}
      <div className="nx-scroll-hint-x overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
        <div className="grid min-w-[1100px] grid-cols-[1.2fr_1.1fr_0.7fr_1.6fr_0.55fr_1fr] gap-3 border-b border-slate-100 bg-slate-50 px-5 py-3 text-[10px] font-bold uppercase tracking-wide text-slate-500">{exportData.headers.map((h, colIdx) => <span key={h} className={colIdx === 0 ? 'nx-mobile-sticky-col -ml-5 pl-5 pr-2' : undefined}>{h}</span>)}<span className="text-right">{zh ? '操作' : 'Actions'}</span></div>
        {loading && <div className="p-10 text-center text-xs text-slate-400">{zh ? '正在加载采集器…' : 'Loading collectors…'}</div>}
        {!loading && !errorMessage && collectors.length === 0 && <EmptyState zh={zh} label={zh ? '还没有采集器，点击“新建”。' : 'No collectors yet. Create one to get started.'} />}
        {!loading && collectors.length > 0 && visibleCollectors.length === 0 && <EmptyState zh={zh} label={zh ? '没有匹配当前筛选条件的采集器。' : 'No collectors match the current filters.'} />}
        {!loading && pagedCollectors.map((c) => {
          const row = buildMonitoringCollectorExportData([c], zh, displayCollectorType, displayStatus, summarizeCollector).rows[0], summary = summarizeCollector(c, zh);
          return (
            <div key={c.id} className="grid min-w-[1100px] grid-cols-[1.2fr_1.1fr_0.7fr_1.6fr_0.55fr_1fr] items-center gap-3 border-b border-slate-100 px-5 py-4 last:border-0 hover:bg-blue-50/50">
              {row.map((v, i) => <div key={i} className={`${i === 0 ? 'nx-mobile-sticky-col -ml-5 pl-5 pr-2 ' : ''}${i === 3 ? 'min-w-0 text-xs text-slate-600' : 'truncate text-xs text-slate-600'}`} title={i === 3 ? [summary.label, summary.detail].filter(Boolean).join(' · ') : String(v)}>{i === 3 ? <div className="flex min-w-0 items-center gap-2"><span className={`inline-flex shrink-0 rounded-full border px-2 py-1 text-[10px] font-semibold ${summary.tone}`}>{summary.label}</span>{summary.detail && <span className="truncate text-[11px] text-slate-500">{summary.detail}</span>}</div> : String(v)}</div>)}
              <div className="flex flex-nowrap items-center justify-end gap-1">
                <button type="button" aria-label={zh ? '查看采集器详情' : 'View collector details'} title={zh ? '查看采集器详情' : 'View collector details'} onClick={() => setDetail(c)} className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:border-blue-300 hover:text-blue-700"><Eye size={15} /></button>
                <button type="button" aria-label={zh ? '编辑采集器' : 'Edit collector'} title={zh ? '编辑采集器' : 'Edit collector'} onClick={() => openEdit(c)} className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:border-blue-300 hover:text-blue-700"><Pencil size={15} /></button>
                <button type="button" aria-label={zh ? '采集器运维操作' : 'Collector operations'} title={zh ? '采集器运维操作' : 'Collector operations'} onClick={() => { setOpNotice(null); setOpsCollector(c); }} className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:border-blue-300 hover:text-blue-700"><Activity size={15} /></button>
                <button type="button" aria-label={zh ? '删除采集器' : 'Delete collector'} title={zh ? '删除采集器' : 'Delete collector'} onClick={() => void deleteCollector(c)} className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-rose-600 hover:bg-rose-50"><Trash2 size={15} /></button>
              </div>
            </div>
          );
        })}
        <Pagination currentPage={page} totalItems={visibleCollectors.length} itemsPerPage={pageSize} onPageChange={setPage} onItemsPerPageChange={(s) => { setPageSize(s); setPage(1); }} language={zh ? 'zh' : 'en'} itemLabel={zh ? '个采集器' : 'collectors'} />
      </div>
      {editorOpen && (
        <ModalBackdrop closeLabel={zh ? '关闭采集器编辑器' : 'Close collector editor'} onClose={() => setEditorOpen(false)}>
          <form onSubmit={saveCollector} className="relative z-10 flex max-h-[min(720px,92dvh)] w-full max-w-xl flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
              <div><h2 className="text-base font-semibold text-slate-900">{editingId ? (zh ? '编辑采集器' : 'Edit collector') : (zh ? '新建采集器' : 'New collector')}</h2><p className="mt-1 text-xs text-slate-500">{formIsLocal ? (zh ? '使用当前控制节点的本地采集服务。' : 'Uses the local collector services on this control node.') : (zh ? '远程/边缘采集器目前仅登记信息，安装与心跳尚未接入。' : 'Remote/edge collectors are registry records; installation and heartbeat are not connected.')}</p></div>
              <button type="button" onClick={() => setEditorOpen(false)} aria-label={zh ? '关闭' : 'Close'} className="rounded-md p-2 text-slate-400 hover:bg-slate-100"><X size={18} /></button>
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5">
              {editorNotice && <CollectorNoticeView notice={editorNotice} zh={zh} />}
              <div className="grid gap-3 sm:grid-cols-2">
                <Input label={zh ? '名称' : 'Name'} value={form.name} onChange={(v) => setForm({ ...form, name: v })} required />
                <Input label={zh ? '编码' : 'Code'} value={form.code} onChange={(v) => setForm({ ...form, code: v })} required disabled={Boolean(editingId)} />
                <label className="block text-[10px] font-bold uppercase tracking-wide text-slate-500">{zh ? '采集器类型' : 'Collector type'}
                  <select value={form.collector_type} onChange={(e) => setForm({ ...form, collector_type: e.target.value })} className="mt-1 w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-medium text-slate-800 outline-none focus:border-blue-400">
                    <option value="LOCAL">{zh ? '本地' : 'Local'}</option><option value="REMOTE">{zh ? '远程' : 'Remote'}</option><option value="EDGE">{zh ? '边缘' : 'Edge'}</option>
                  </select>
                </label>
                {showSiteId && <Input label={zh ? '站点 ID' : 'Site ID'} value={form.site_id} onChange={(v) => setForm({ ...form, site_id: v })} placeholder={zh ? '可选，留空表示未绑定站点' : 'Optional site identifier'} />}
                {!formIsLocal && <Input label={zh ? '管理地址' : 'Management address'} value={form.management_address} onChange={(v) => setForm({ ...form, management_address: v })} placeholder={zh ? '例如 10.0.0.10' : 'e.g. 10.0.0.10'} />}
                {!formIsLocal && <Input label={zh ? '远程写入地址' : 'Remote write endpoint'} value={form.remote_write_endpoint} onChange={(v) => setForm({ ...form, remote_write_endpoint: v })} placeholder={remoteWriteRedacted ? (zh ? '已配置，留空保持不变' : 'Configured; leave blank to keep') : (editingId ? (zh ? '已配置，留空保持不变' : 'Leave blank to keep the saved endpoint') : 'https://')} />}
              </div>
              <label className="flex items-center gap-2 text-xs font-medium text-slate-600"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} className="h-4 w-4 accent-blue-600" />{zh ? '启用采集器' : 'Enabled'}</label>
            </div>
            <div className="flex justify-end gap-2 border-t border-slate-200 px-5 pt-3 pb-[calc(0.75rem+var(--safe-bottom))]"><button type="button" onClick={() => setEditorOpen(false)} className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-medium text-slate-600">{zh ? '取消' : 'Cancel'}</button><button type="submit" className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-700"><Save size={14} />{editingId ? (zh ? '保存' : 'Save') : (zh ? '新建' : 'Create')}</button></div>
          </form>
        </ModalBackdrop>
      )}
      {detail && detailSummary && (
        <ModalBackdrop closeLabel={zh ? '关闭采集器详情' : 'Close collector details'} onClose={() => setDetail(null)}>
          <div role="dialog" aria-modal="true" aria-labelledby="collector-detail-title" className="relative z-10 flex max-h-[min(680px,92dvh)] w-full max-w-xl flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl">
            <div className="flex items-start justify-between border-b border-slate-200 px-5 py-4">
              <div><h2 id="collector-detail-title" className="text-base font-semibold text-slate-900">{zh ? '采集器详情' : 'Collector details'}</h2><p className="mt-1 text-xs text-slate-500">{detail.name} · <span className="font-mono">{detail.code}</span></p></div>
              <button type="button" onClick={() => setDetail(null)} aria-label={zh ? '关闭' : 'Close'} className="rounded-md p-2 text-slate-400 hover:bg-slate-100"><X size={18} /></button>
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5">
              <div className="flex flex-wrap items-center gap-2"><span className={`inline-flex rounded-full border px-2.5 py-1 text-xs font-semibold ${detailSummary.tone}`}>{detailSummary.label}</span>{detailSummary.detail && <span className="text-xs text-slate-500">{detailSummary.detail}</span>}</div>
              <div className="grid gap-3 sm:grid-cols-2">
                <DetailItem label={zh ? '类型' : 'Type'} value={displayCollectorType(detail.collector_type, zh)} />
                {detail.site_id?.trim() && <DetailItem label={zh ? '站点' : 'Site'} value={detail.site_id} />}
                {detail.management_address?.trim() && <DetailItem label={zh ? '管理地址' : 'Management address'} value={detail.management_address} />}
                {detail.last_config_version && <DetailItem label={zh ? '配置版本' : 'Config version'} value={`v${detail.last_config_version}`} />}
                {detail.last_config_applied_at && <DetailItem label={zh ? '最近生效' : 'Last applied'} value={formatPlanDate(detail.last_config_applied_at, zh)} />}
                {detail.collection_probe?.last_scrape_at && <DetailItem label={zh ? '最近采集' : 'Last scrape'} value={formatPlanDate(detail.collection_probe.last_scrape_at, zh)} />}
                {detail.collection_probe?.error_code && <DetailItem label={zh ? '错误代码' : 'Error code'} value={safeCollectorErrorCode(detail.collection_probe.error_code)} />}
                {detail.collection_probe?.hardware_poller && <DetailItem label={zh ? '硬件轮询器' : 'Hardware poller'} value={`${displayStatus(detail.collection_probe.hardware_poller.state, zh)} · ${detail.collection_probe.hardware_poller.last_successful ?? 0} OK / ${detail.collection_probe.hardware_poller.last_failed ?? 0} ${zh ? '失败' : 'failed'}`} />}
              </div>
              <p className="text-[11px] leading-5 text-slate-500">{zh ? '采集正常表示 vmagent 已成功抓取目标，不代表时序数据已写入 VictoriaMetrics。' : 'Healthy means vmagent scraped its targets; it does not confirm data has been stored in VictoriaMetrics.'}</p>
            </div>
            <div className="flex justify-end border-t border-slate-200 px-5 py-3"><button type="button" onClick={() => setDetail(null)} className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-medium text-slate-600 hover:bg-slate-50">{zh ? '关闭' : 'Close'}</button></div>
          </div>
        </ModalBackdrop>
      )}
      {opsCollector && (
        <ModalBackdrop closeLabel={zh ? '关闭运维操作' : 'Close collector operations'} onClose={() => { if (!pendingOp) setOpsCollector(null); }}>
          <div role="dialog" aria-modal="true" aria-labelledby="collector-operations-title" className="relative z-10 flex max-h-[min(860px,92dvh)] w-full max-w-2xl flex-col overflow-hidden rounded-xl bg-white shadow-xl">
            <div className="flex items-start justify-between border-b border-slate-200 px-6 py-4">
              <div><h2 id="collector-operations-title" className="text-base font-semibold text-slate-900">{zh ? '采集器运维操作' : 'Collector operations'}</h2><p className="mt-1 text-xs text-slate-500">{opsCollector.name} · <span className="font-mono">{opsCollector.code}</span></p></div>
              <button type="button" disabled={Boolean(pendingOp)} onClick={() => setOpsCollector(null)} aria-label={zh ? '关闭' : 'Close'} className="rounded-md p-2 text-slate-400 hover:bg-slate-100 disabled:opacity-40"><X size={18} /></button>
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-6">
              <p className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs leading-5 text-slate-600">
                {opsCollector.collector_type?.toUpperCase() === 'LOCAL' ? (zh ? '采集状态由页面自动探测。编译会检查分配并生成配置版本；发布会切换当前运行配置并热重载本地组件。' : 'Collection state is probed automatically. Compile validates assignments and creates a config version; publish switches active runtime config and reloads local services.') : (zh ? '远程/边缘采集器配置写入独立隔离目录，不会覆盖本地运行态；安装与心跳接入后可拉取对应版本制品。' : 'Remote/edge collector artifacts are isolated in dedicated directories without touching local runtime; external agents can pull versioned artifacts once connected.')}
              </p>
              {opNotice && <CollectorNoticeView notice={opNotice} zh={zh} />}
              <div className="grid gap-2 sm:grid-cols-2">
                {([
                  ['compile', CloudCog, 'text-blue-600', 'hover:border-blue-300 hover:bg-blue-50/40', '编译配置', 'Compile config', '校验分配并生成新版本', 'Validate assignments and create a version', false, ''],
                  ['publish', CheckCircle2, 'text-blue-600', 'hover:border-blue-300 hover:bg-blue-50/40', '发布配置', 'Publish config', '应用最新版本并热重载组件', 'Apply latest version and reload services', false, ''],
                  ['rollback', RotateCcw, 'text-amber-600', 'hover:border-amber-300 hover:bg-amber-50/40', '回滚上一版本', 'Rollback version', '恢复上一已验证配置版本', 'Restore previous validated version', configVersions.length < 2, ''],
                  ['validate', ShieldCheck, 'text-cyan-600', 'hover:border-cyan-300 hover:bg-cyan-50/40', '校验当前配置', 'Validate config', '核验制品清单与文件完整性', 'Verify manifest and artifact integrity', false, ''],
                  ['test', TestTube2, 'text-emerald-600', 'hover:border-emerald-300 hover:bg-emerald-50/40', '连通性探测', 'Probe runtime', '实时检测采集器及组件健康状态', 'Check collector runtime and component health', false, 'sm:col-span-2'],
                ] as const).map(([k, Icon, icls, hcls, tz, te, dz, de, extraDis, span]) => (
                  <button key={k} type="button" disabled={Boolean(pendingOp) || extraDis} onClick={() => void runOp(k)} className={`flex items-center gap-3 rounded-lg border border-slate-200 p-3 text-left ${hcls} ${extraDis ? 'disabled:cursor-not-allowed disabled:opacity-50' : 'disabled:cursor-wait disabled:opacity-60'} ${span}`}>
                    <Icon size={17} className={`shrink-0 ${icls}`} />
                    <span><strong className="block text-xs font-semibold text-slate-800">{zh ? tz : te}</strong><small className="mt-1 block text-[11px] text-slate-500">{zh ? dz : de}</small></span>
                  </button>
                ))}
              </div>
              <section className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                <div className="mb-2 flex items-center justify-between"><h3 className="text-xs font-semibold text-slate-800">{zh ? '配置版本历史' : 'Config version history'}</h3><button type="button" disabled={configsLoading} onClick={() => void loadConfigs(opsCollector.id)} className="inline-flex items-center gap-1 text-[11px] font-medium text-blue-600 hover:text-blue-700 disabled:opacity-50"><RefreshCw size={12} className={configsLoading ? 'animate-spin' : ''} />{zh ? '刷新' : 'Refresh'}</button></div>
                {configsLoading ? <p className="py-3 text-center text-xs text-slate-400">{zh ? '加载版本历史…' : 'Loading history…'}</p> : configVersions.length === 0 ? <p className="py-3 text-center text-xs text-slate-400">{zh ? '暂无配置编译记录。' : 'No compiled config versions yet.'}</p> : (
                  <div className="max-h-48 space-y-1.5 overflow-y-auto">
                    {configVersions.slice(0, 15).map((item) => (
                      <div key={item.id || String(item.config_version)} className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs">
                        <div className="flex items-center gap-2"><span className="font-mono font-bold text-slate-800">v{item.config_version}</span><span className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${statusTone(item.status)}`}>{displayStatus(item.status, zh)}</span>{typeof item.manifest?.assignment_count === 'number' && <span className="text-[11px] text-slate-500">{item.manifest.assignment_count} {zh ? '个分配' : 'assignments'}</span>}</div>
                        <span className="text-[11px] text-slate-400">{formatPlanDate((item.applied_at || item.created_at) ?? undefined, zh)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            </div>
            <div className="flex justify-end border-t border-slate-200 px-6 pt-4 pb-[calc(1rem+var(--safe-bottom))]"><button type="button" disabled={Boolean(pendingOp)} onClick={() => setOpsCollector(null)} className="rounded-lg border border-slate-200 px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40">{zh ? '关闭' : 'Close'}</button></div>
          </div>
        </ModalBackdrop>
      )}
    </section>
  );
};

const Input: React.FC<{ label: string; value: string; onChange: (value: string) => void; required?: boolean; disabled?: boolean; placeholder?: string }> = ({ label, value, onChange, required, disabled, placeholder }) => (
  <label className="block text-[10px] font-bold uppercase tracking-wide text-slate-500">{label}<input required={required} disabled={disabled} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} className="mt-1 w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-medium text-slate-800 outline-none focus:border-cyan-400 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-500" /></label>
);
const ActionButton: React.FC<{ icon: React.ReactNode; label: string; onClick: () => void; iconOnly?: boolean }> = ({ icon, label, onClick, iconOnly = false }) => (
  <button type="button" aria-label={label} title={label} onClick={onClick} className={iconOnly ? 'inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:border-cyan-300 hover:text-cyan-700' : 'inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1.5 text-[10px] font-bold text-slate-600 hover:border-cyan-300 hover:text-cyan-700'}>{icon}{!iconOnly && label}</button>
);
const EmptyState: React.FC<{ zh: boolean; label: string }> = ({ label }) => <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center text-sm text-slate-400">{label}</div>;

export default MonitoringManagementPage;
