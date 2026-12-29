import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle, BookOpen, Check, Copy, ExternalLink, Eye, FileCode2, KeyRound,
  Layers, Link2, Loader2, Plug, Plus, RefreshCw, RotateCw, ScrollText, Search,
  ShieldAlert, ShieldOff, X,
} from 'lucide-react';
import PageHero from '../components/PageHero';
import { ApiError } from '../api/http';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import { useIsMobile } from '../hooks/useIsMobile';
import {
  createOpenApiClient, listExternalMappings, listOpenApiAuditLogs, listOpenApiClients,
  listOpenApiImportJobItems, listOpenApiImportJobs, OPEN_API_SCOPE_OPTIONS,
  revokeOpenApiClient, rotateOpenApiClientKey,
  type ExternalResourceMapping, type ExternalResourceType, type ImportJobResourceType,
  type OpenAPIAuditLog, type OpenAPIClient, type OpenAPIImportJob, type OpenAPIImportJobItem,
} from '../api/openApiAdmin';

export type OpenPlatformTab = 'clients' | 'mappings' | 'import-jobs' | 'audit-logs' | 'api-docs';
type ToastTone = 'success' | 'error' | 'warning' | 'info';
export interface OpenPlatformPageProps {
  language: string;
  showToast?: (message: string, tone?: ToastTone) => void;
}

const INPUT_CLASS = 'w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700 outline-none transition placeholder:text-slate-400 focus:border-cyan-400 focus:ring-2 focus:ring-cyan-100';
const LABEL_CLASS = 'mb-1 block text-xs font-semibold text-slate-600';
const DEFAULT_CREATE_FORM = {
  name: '', source_code: '', scopes: ['assets:read', 'master_data:read'] as string[],
  allowed_site_ids: '', writable_fields: '', rate_limit_rpm: 120, max_active_jobs: 2,
  allowed_cidrs: '', expires_at: '',
};
const EMPTY_MAPPING_FILTERS = { resource_type: '' as ExternalResourceType | '', source_code: '', external_id: '' };
const EMPTY_JOB_FILTERS = { source_code: '', resource_type: '' as ImportJobResourceType | '', status: '', dry_run: '' as '' | 'true' | 'false' };
const EMPTY_AUDIT_FILTERS = { request_id: '', source_code: '', client_id: '' };

const formatDateTime = (v?: string | null): string => {
  if (!v) return '—';
  const dt = new Date(v);
  return Number.isNaN(dt.getTime()) ? v : dt.toLocaleString();
};
const splitCsv = (raw: string): string[] => raw.split(/[\n,]/).map((s) => s.trim()).filter(Boolean);
const getClientStatus = (c: OpenAPIClient): 'active' | 'revoked' | 'expired' => {
  if (!c.is_active || c.revoked_at) return 'revoked';
  if (c.expires_at) {
    const exp = Date.parse(c.expires_at);
    if (!Number.isNaN(exp) && exp <= Date.now()) return 'expired';
  }
  return 'active';
};
const JOB_STATUS_STYLE: Record<string, string> = {
  completed: 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200',
  partial_failed: 'bg-amber-50 text-amber-700 ring-1 ring-amber-200',
  failed: 'bg-rose-50 text-rose-700 ring-1 ring-rose-200',
  running: 'bg-sky-50 text-sky-700 ring-1 ring-sky-200',
};
const getJobStatusStyle = (status: string) => JOB_STATUS_STYLE[status] ?? 'bg-slate-100 text-slate-600 ring-1 ring-slate-200';
const getHttpStatusStyle = (code?: number) => {
  if (!code) return 'bg-slate-100 text-slate-600';
  if (code >= 200 && code < 300) return 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200';
  if (code >= 400 && code < 500) return 'bg-amber-50 text-amber-700 ring-1 ring-amber-200';
  return 'bg-rose-50 text-rose-700 ring-1 ring-rose-200';
};

const FilterField: React.FC<{ id: string; label: string; className: string; children: React.ReactNode }> = ({ id, label, className, children }) => (
  <div className={className}>
    <label htmlFor={id} className={LABEL_CLASS}>{label}</label>
    {children}
  </div>
);

const ModalDialog: React.FC<{ label: string; maxWidth?: string; children: React.ReactNode }> = ({ label, maxWidth = 'max-w-xl', children }) => (
  <div className="fixed inset-0 z-50 flex items-end justify-center bg-slate-900/50 p-0 sm:items-center sm:p-4" role="dialog" aria-modal="true" aria-label={label}>
    <div className={`max-h-[92dvh] w-full max-w-full overflow-y-auto rounded-t-2xl bg-white pb-[env(safe-area-inset-bottom,0px)] shadow-xl sm:rounded-2xl sm:pb-0 ${maxWidth}`}>{children}</div>
  </div>
);

const DataTableSection: React.FC<{
  isZh: boolean; loading: boolean; error: string | null; onRetry?: () => void;
  empty: boolean; emptyText: string; headers: Array<{ label: string; right?: boolean }>;
  compact?: boolean; isMobile?: boolean; mobileContent?: React.ReactNode; children: React.ReactNode;
}> = ({ isZh, loading, error, onRetry, empty, emptyText, headers, compact, isMobile, mobileContent, children }) => (
  <>
    {error && (
      <div className="m-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-700 sm:m-4">
        <span>{error}</span>
        {onRetry && (
          <button type="button" onClick={onRetry} className="min-h-[36px] rounded-lg bg-white px-2.5 py-1 font-semibold text-rose-700 ring-1 ring-rose-200 hover:bg-rose-50 sm:min-h-0">
            {isZh ? '重试' : 'Retry'}
          </button>
        )}
      </div>
    )}
    {loading ? (
      <div className={`flex items-center justify-center ${compact ? 'py-8 text-xs' : 'py-12 text-sm'} text-slate-400`}>
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        {isZh ? (compact ? '加载明细中...' : '加载中...') : (compact ? 'Loading items...' : 'Loading...')}
      </div>
    ) : empty && !error ? (
      <div className={`${compact ? 'py-8 text-xs' : 'py-12 text-sm'} text-center text-slate-400`}>{emptyText}</div>
    ) : !empty ? (
      isMobile && mobileContent ? (
        <div className="p-3">{mobileContent}</div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-100 bg-slate-50/80 text-slate-500">
              <tr>
                {headers.map((h) => (
                  <th key={h.label} className={`px-4 ${compact ? 'py-2.5' : 'py-3'} font-semibold${h.right ? ' text-right' : ''}`}>{h.label}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">{children}</tbody>
          </table>
        </div>
      )
    ) : null}
  </>
);

const CLIENT_STATUS_META = {
  active: ['bg-emerald-50 text-emerald-700 ring-emerald-200', '已启用', 'Active'],
  revoked: ['bg-rose-50 text-rose-700 ring-rose-200', '已吊销', 'Revoked'],
  expired: ['bg-amber-50 text-amber-700 ring-amber-200', '已过期', 'Expired'],
} as const;

const OpenPlatformPage: React.FC<OpenPlatformPageProps> = ({ language, showToast }) => {
  const isZh = language === 'zh';
  const isMobile = useIsMobile();
  const [activeTab, setActiveTab] = useState<OpenPlatformTab>('clients');
  const [forbidden, setForbidden] = useState(false);

  const [clients, setClients] = useState<OpenAPIClient[]>([]);
  const [clientsLoading, setClientsLoading] = useState(false);
  const [clientsError, setClientsError] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState(DEFAULT_CREATE_FORM);
  const [createSubmitting, setCreateSubmitting] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [oneTimeKeyDialog, setOneTimeKeyDialog] = useState<{ title: string; clientName: string; sourceCode: string; apiKey: string } | null>(null);
  const [copiedKey, setCopiedKey] = useState(false);
  const [revokeTarget, setRevokeTarget] = useState<OpenAPIClient | null>(null);
  const [actionClientId, setActionClientId] = useState<string | null>(null);

  const [mappings, setMappings] = useState<ExternalResourceMapping[]>([]);
  const [mappingsLoading, setMappingsLoading] = useState(false);
  const [mappingsError, setMappingsError] = useState<string | null>(null);
  const [mappingFilters, setMappingFilters] = useState(EMPTY_MAPPING_FILTERS);

  const [jobs, setJobs] = useState<OpenAPIImportJob[]>([]);
  const [jobsLoading, setJobsLoading] = useState(false);
  const [jobsError, setJobsError] = useState<string | null>(null);
  const [jobFilters, setJobFilters] = useState(EMPTY_JOB_FILTERS);
  const [selectedBatchId, setSelectedBatchId] = useState<string | null>(null);
  const [jobItems, setJobItems] = useState<OpenAPIImportJobItem[]>([]);
  const [jobItemsLoading, setJobItemsLoading] = useState(false);
  const [jobItemsError, setJobItemsError] = useState<string | null>(null);
  const [jobItemActionFilter, setJobItemActionFilter] = useState('');

  const [auditLogs, setAuditLogs] = useState<OpenAPIAuditLog[]>([]);
  const [auditLoading, setAuditLoading] = useState(false);
  const [auditError, setAuditError] = useState<string | null>(null);
  const [auditFilters, setAuditFilters] = useState(EMPTY_AUDIT_FILTERS);
  const [diffLog, setDiffLog] = useState<OpenAPIAuditLog | null>(null);

  const [showSwaggerEmbed, setShowSwaggerEmbed] = useState(false);
  const [copiedSnippet, setCopiedSnippet] = useState<string | null>(null);

  const notify = useCallback((msg: string, tone: ToastTone = 'info') => { showToast?.(msg, tone); }, [showToast]);
  const handleApiError = useCallback((err: unknown, setter: (msg: string | null) => void) => {
    if (err instanceof ApiError && err.status === 403) { setForbidden(true); setter(null); return; }
    setter(err instanceof Error ? err.message : isZh ? '请求失败，请稍后重试。' : 'Request failed.');
  }, [isZh]);

  const runLoad = useCallback(async <T,>(
    fetcher: () => Promise<T>,
    setLoading: (v: boolean) => void,
    setError: (v: string | null) => void,
    onData: (d: T) => void,
  ) => {
    setLoading(true);
    setError(null);
    try { onData(await fetcher()); }
    catch (err) { handleApiError(err, setError); }
    finally { setLoading(false); }
  }, [handleApiError]);

  const loadClients = useCallback(() => runLoad(listOpenApiClients, setClientsLoading, setClientsError, setClients), [runLoad]);
  const loadMappings = useCallback((f = mappingFilters) => runLoad(
    () => listExternalMappings({ resource_type: f.resource_type || undefined, source_code: f.source_code.trim() || undefined, external_id: f.external_id.trim() || undefined }),
    setMappingsLoading, setMappingsError, setMappings,
  ), [runLoad, mappingFilters]);
  const loadImportJobs = useCallback((f = jobFilters) => runLoad(
    () => listOpenApiImportJobs({
      source_code: f.source_code.trim() || undefined, resource_type: f.resource_type || undefined,
      status: f.status || undefined, dry_run: f.dry_run === '' ? undefined : f.dry_run === 'true',
    }),
    setJobsLoading, setJobsError, setJobs,
  ), [runLoad, jobFilters]);
  const loadImportJobItems = useCallback((batchId: string, action = jobItemActionFilter) => runLoad(
    () => listOpenApiImportJobItems(batchId, { action: action || undefined }),
    setJobItemsLoading, setJobItemsError, (res) => setJobItems(res.items ?? []),
  ), [runLoad, jobItemActionFilter]);
  const loadAuditLogs = useCallback((f = auditFilters) => runLoad(
    () => listOpenApiAuditLogs({
      request_id: f.request_id.trim() || undefined, source_code: f.source_code.trim() || undefined, client_id: f.client_id.trim() || undefined,
    }),
    setAuditLoading, setAuditError, setAuditLogs,
  ), [runLoad, auditFilters]);

  const refreshCurrentTab = () => {
    const loaders: Partial<Record<OpenPlatformTab, () => Promise<void>>> = {
      clients: loadClients, mappings: loadMappings, 'import-jobs': loadImportJobs, 'audit-logs': loadAuditLogs,
    };
    void loaders[activeTab]?.();
  };

  useEffect(() => {
    if (!forbidden && activeTab !== 'api-docs') refreshCurrentTab();
  }, [activeTab, forbidden]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleCopyText = useCallback(async (text: string, onCopied?: () => void) => {
    try {
      await navigator.clipboard?.writeText(text);
      onCopied?.();
      notify(isZh ? '已复制到剪贴板' : 'Copied to clipboard', 'success');
    } catch {
      notify(isZh ? '复制失败，请手动复制' : 'Copy failed, please copy manually', 'warning');
    }
  }, [isZh, notify]);

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreateError(null);
    const name = createForm.name.trim(), sourceCode = createForm.source_code.trim();
    if (!name || !sourceCode) { setCreateError(isZh ? '请填写客户端名称和来源标识。' : 'Name and source code are required.'); return; }
    if (!createForm.scopes.length) { setCreateError(isZh ? '请至少选择一个权限范围。' : 'Select at least one scope.'); return; }
    setCreateSubmitting(true);
    try {
      const result = await createOpenApiClient({
        name, source_code: sourceCode, scopes: createForm.scopes,
        allowed_site_ids: splitCsv(createForm.allowed_site_ids), writable_fields: splitCsv(createForm.writable_fields),
        rate_limit_rpm: Number(createForm.rate_limit_rpm) || 120, max_active_jobs: Number(createForm.max_active_jobs) || 2,
        allowed_cidrs: splitCsv(createForm.allowed_cidrs), expires_at: createForm.expires_at.trim() || null,
      });
      setCreateOpen(false);
      setCreateForm(DEFAULT_CREATE_FORM);
      setCopiedKey(false);
      setOneTimeKeyDialog({ title: isZh ? 'API 客户端已创建' : 'API Client Created', clientName: result.client.name, sourceCode: result.client.source_code, apiKey: result.api_key });
      setClients((prev) => [result.client, ...prev]);
      notify(isZh ? '客户端创建成功，请立即保存明文密钥' : 'Client created. Save the API key now.', 'success');
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : isZh ? '创建失败' : 'Failed to create client');
    } finally { setCreateSubmitting(false); }
  };

  const handleRotateKey = async (client: OpenAPIClient) => {
    setActionClientId(client.id);
    try {
      const result = await rotateOpenApiClientKey(client.id);
      setClients((prev) => prev.map((c) => (c.id === client.id ? result.client : c)));
      setCopiedKey(false);
      setOneTimeKeyDialog({ title: isZh ? 'API 密钥已轮换' : 'API Key Rotated', clientName: result.client.name, sourceCode: result.client.source_code, apiKey: result.api_key });
      notify(isZh ? '密钥已轮换，旧密钥立即失效' : 'Key rotated. Previous key is now invalid.', 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : isZh ? '轮换失败' : 'Failed to rotate key', 'error');
    } finally { setActionClientId(null); }
  };

  const handleConfirmRevoke = async () => {
    if (!revokeTarget) return;
    setActionClientId(revokeTarget.id);
    try {
      const updated = await revokeOpenApiClient(revokeTarget.id);
      setClients((prev) => prev.map((c) => (c.id === revokeTarget.id ? updated : c)));
      setRevokeTarget(null);
      notify(isZh ? '客户端已吊销并立即生效' : 'Client revoked immediately.', 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : isZh ? '吊销失败' : 'Failed to revoke client', 'error');
    } finally { setActionClientId(null); }
  };

  const tabs: Array<{ id: OpenPlatformTab; label: string; icon: React.ComponentType<{ className?: string }> }> = useMemo(() => [
    { id: 'clients', label: isZh ? 'API 客户端' : 'API Clients', icon: KeyRound },
    { id: 'mappings', label: isZh ? '外部资产映射' : 'External Mappings', icon: Link2 },
    { id: 'import-jobs', label: isZh ? '导入任务' : 'Import Jobs', icon: Layers },
    { id: 'audit-logs', label: isZh ? '调用审计' : 'Audit Logs', icon: ScrollText },
    { id: 'api-docs', label: isZh ? 'API 文档' : 'API Docs', icon: BookOpen },
  ], [isZh]);

  const origin = typeof window !== 'undefined' && window.location?.origin ? window.location.origin : 'https://nexora.example.com';
  const docSnippets = [
    {
      id: 'me',
      title: isZh ? '1. 预检当前客户端身份与权限（GET /api/v1/me）' : '1. Preflight Identity Check (GET /api/v1/me)',
      code: `curl -sS "${origin}/api/v1/me" \\\n  -H "Authorization: Bearer <API_KEY>" \\\n  -H "X-Request-Id: req_preflight_001"`,
    },
    {
      id: 'batch',
      title: isZh ? '2. 批量资产预检（POST /api/v1/assets/batch-upsert）' : '2. Batch Asset Dry-Run (POST /api/v1/assets/batch-upsert)',
      code: `curl -sS -X POST "${origin}/api/v1/assets/batch-upsert" \\\n  -H "Authorization: Bearer <API_KEY>" \\\n  -H "Idempotency-Key: 8ed03071-7691-4538-889d-98136928da29" \\\n  -H "X-Request-Id: req_sync_001" \\\n  -H "Content-Type: application/json" \\\n  -d '{\n    "dry_run": true,\n    "on_conflict": "update",\n    "enrollment_mode": "inventory_only",\n    "items": [\n      {\n        "row": 1,\n        "external_id": "10587",\n        "asset_type": "network_device",\n        "hostname": "BJ-Core-SW01",\n        "management_ip": "10.1.1.2",\n        "site_name": "北京数据中心"\n      }\n    ]\n  }'`,
    },
  ];
  const protocolHeaders = [
    ['Authorization', isZh ? 'Bearer <API_KEY>（nxk_live_* 机器密钥）' : 'Bearer <API_KEY> (nxk_live_* machine key)'],
    ['Idempotency-Key', isZh ? '写入类 POST 必传（推荐 UUIDv4），7 天内防重' : 'Required on write POSTs (UUIDv4), 7-day dedup'],
    ['X-Request-Id', isZh ? '可选透传追踪 ID，响应头原样回传并记入审计' : 'Optional trace ID echoed in responses & audit logs'],
    ['If-Match', isZh ? '单条 PATCH 携带强 ETag，并发冲突返回 412' : 'Strong ETag required on PATCH; returns 412 on mismatch'],
  ];

  const toggleScope = (scope: string) => setCreateForm((p) => ({
    ...p, scopes: p.scopes.includes(scope) ? p.scopes.filter((s) => s !== scope) : [...p.scopes, scope],
  }));

  return (
    <div className="flex h-full flex-col overflow-hidden bg-slate-50/70">
      <PageHero
        icon={Plug}
        title={isZh ? '开放平台' : 'Open Platform'}
        subtitle={isZh
          ? '管理外部系统 API 客户端、外部资源映射、异步导入任务、调用审计与 OpenAPI v1 文档'
          : 'Manage machine API clients, external resource mappings, async import jobs, audit logs, and OpenAPI v1 documentation'}
        actions={!forbidden && (
          <div className="flex flex-wrap items-center gap-2">
            {activeTab !== 'api-docs' && (
              <button type="button" onClick={refreshCurrentTab} className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 sm:min-h-0">
                <RefreshCw className="h-3.5 w-3.5" />{isZh ? '刷新' : 'Refresh'}
              </button>
            )}
            {activeTab === 'clients' && (
              <button type="button" onClick={() => { setCreateError(null); setCreateOpen(true); }} className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl bg-cyan-600 px-3.5 py-2 text-xs font-semibold text-white shadow-sm transition hover:bg-cyan-700 sm:min-h-0">
                <Plus className="h-3.5 w-3.5" />{isZh ? '新建客户端' : 'New Client'}
              </button>
            )}
          </div>
        )}
        extras={
          <div role="tablist" aria-label={isZh ? '开放平台功能导航' : 'Open Platform Sections'} className="flex flex-wrap gap-1.5">
            {tabs.map(({ id, label, icon: Icon }) => {
              const selected = activeTab === id;
              return (
                <button key={id} type="button" role="tab" aria-selected={selected} onClick={() => setActiveTab(id)}
                  className={`inline-flex min-h-[40px] items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-semibold transition sm:min-h-0 ${selected ? 'bg-cyan-600 text-white shadow-sm' : 'bg-slate-100/80 text-slate-600 hover:bg-slate-200/70 hover:text-slate-900'}`}>
                  <Icon className="h-3.5 w-3.5" />{label}
                </button>
              );
            })}
          </div>
        }
      />

      <div className="flex-1 overflow-y-auto px-3 pt-4 pb-[calc(1.25rem+var(--safe-bottom))] sm:p-6">
        {forbidden ? (
          <div className="mx-auto max-w-xl rounded-2xl border border-rose-200 bg-white p-6 text-center shadow-sm">
            <ShieldAlert className="mx-auto mb-3 h-10 w-10 text-rose-500" />
            <h2 className="text-base font-semibold text-slate-900">
              {isZh ? '你没有管理开放平台的权限。' : 'You do not have permission to manage Open Platform.'}
            </h2>
            <p className="mt-1 text-sm text-slate-500">
              {isZh
                ? '仅系统管理员（Administrator）可以创建、轮换、吊销 API 客户端或查看开放平台审计日志。'
                : 'Only Administrators can manage Open Platform clients, mappings, import jobs, and audit logs.'}
            </p>
          </div>
        ) : (
          <div className="mx-auto max-w-7xl space-y-4">
            {activeTab === 'clients' && (
              <section className="rounded-2xl border border-slate-200/80 bg-white shadow-sm">
                <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
                  <div>
                    <h2 className="text-sm font-semibold text-slate-900">{isZh ? 'API 客户端列表' : 'API Clients'}</h2>
                    <p className="text-xs text-slate-500">
                      {isZh ? 'API Key 仅在创建或轮换时展示一次，服务端仅保存不可逆哈希值。吊销立即生效。' : 'Plaintext API keys are shown once on creation or rotation. Revocation takes effect immediately.'}
                    </p>
                  </div>
                  <span className="text-xs text-slate-400">{isZh ? `共 ${clients.length} 个` : `${clients.length} total`}</span>
                </div>
                <DataTableSection isZh={isZh} loading={clientsLoading} error={clientsError} onRetry={() => void loadClients()}
                  isMobile={isMobile}
                  mobileContent={(
                    <MobileCardList>
                      {clients.map((client) => {
                        const status = getClientStatus(client), busy = actionClientId === client.id;
                        const [cls, zhLabel, enLabel] = CLIENT_STATUS_META[status];
                        return (
                          <MobileCard
                            key={client.id}
                            title={client.name}
                            subtitle={<span className="font-mono break-all">{client.source_code}</span>}
                            badge={<span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ${cls}`}>{isZh ? zhLabel : enLabel}</span>}
                            actions={(
                              <>
                                <button type="button" disabled={busy || status === 'revoked'} onClick={() => void handleRotateKey(client)}
                                  className="inline-flex min-h-[40px] items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40">
                                  <RotateCw className="h-3.5 w-3.5" />{isZh ? '轮换密钥' : 'Rotate'}
                                </button>
                                <button type="button" disabled={busy || status === 'revoked'} onClick={() => setRevokeTarget(client)}
                                  className="inline-flex min-h-[40px] items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-semibold text-rose-700 transition hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-40">
                                  <ShieldOff className="h-3.5 w-3.5" />{isZh ? '吊销' : 'Revoke'}
                                </button>
                              </>
                            )}
                          >
                            <MobileCardField label={isZh ? '密钥前缀' : 'Key Prefix'} value={<span className="font-mono break-all">{client.key_prefix}***</span>} />
                            <MobileCardField label={isZh ? '权限范围' : 'Scopes'} value={<span className="inline-flex flex-wrap justify-end gap-1">{client.scopes.map((s) => <span key={s} className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">{s}</span>)}</span>} />
                            <MobileCardField label={isZh ? '有效期' : 'Expires'} value={client.expires_at ? formatDateTime(client.expires_at) : isZh ? '长期有效' : 'Never'} />
                            <MobileCardField label={isZh ? '最近调用' : 'Last Used'} value={formatDateTime(client.last_used_at)} />
                          </MobileCard>
                        );
                      })}
                    </MobileCardList>
                  )}
                  empty={!clients.length} emptyText={isZh ? '暂无 API 客户端，点击右上角「新建客户端」开始集成。' : 'No API clients yet.'}
                  headers={[
                    { label: isZh ? '客户端 / 来源' : 'Client / Source' }, { label: isZh ? '密钥前缀' : 'Key Prefix' },
                    { label: isZh ? '权限范围' : 'Scopes' }, { label: isZh ? '状态' : 'Status' },
                    { label: isZh ? '有效期' : 'Expires' }, { label: isZh ? '最近调用' : 'Last Used' },
                    { label: isZh ? '操作' : 'Actions', right: true },
                  ]}>
                  {clients.map((client) => {
                    const status = getClientStatus(client), busy = actionClientId === client.id;
                    const [cls, zhLabel, enLabel] = CLIENT_STATUS_META[status];
                    return (
                      <tr key={client.id} className="hover:bg-slate-50/70">
                        <td className="px-4 py-3">
                          <div className="font-semibold text-slate-900">{client.name}</div>
                          <div className="mt-0.5 font-mono text-[11px] text-slate-500">{client.source_code}</div>
                        </td>
                        <td className="px-4 py-3 font-mono text-slate-700">{client.key_prefix}***</td>
                        <td className="px-4 py-3">
                          <div className="flex max-w-xs flex-wrap gap-1">
                            {client.scopes.map((s) => <span key={s} className="rounded-md bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600">{s}</span>)}
                          </div>
                        </td>
                        <td className="px-4 py-3"><span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ${cls}`}>{isZh ? zhLabel : enLabel}</span></td>
                        <td className="px-4 py-3 text-slate-600">{client.expires_at ? formatDateTime(client.expires_at) : isZh ? '长期有效' : 'Never'}</td>
                        <td className="px-4 py-3 text-slate-600">{formatDateTime(client.last_used_at)}</td>
                        <td className="px-4 py-3 text-right">
                          <div className="inline-flex items-center gap-1.5">
                            <button type="button" disabled={busy || status === 'revoked'} onClick={() => void handleRotateKey(client)}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40">
                              <RotateCw className="h-3 w-3" />{isZh ? '轮换密钥' : 'Rotate'}
                            </button>
                            <button type="button" disabled={busy || status === 'revoked'} onClick={() => setRevokeTarget(client)}
                              className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1 text-[11px] font-semibold text-rose-700 transition hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-40">
                              <ShieldOff className="h-3 w-3" />{isZh ? '吊销' : 'Revoke'}
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </DataTableSection>
              </section>
            )}

            {activeTab === 'mappings' && (
              <section className="rounded-2xl border border-slate-200/80 bg-white shadow-sm">
                <form onSubmit={(e) => { e.preventDefault(); void loadMappings(mappingFilters); }} className="flex flex-wrap items-end gap-3 border-b border-slate-100 p-3.5 sm:p-4">
                  <FilterField id="mapping-resource-type" label={isZh ? '资源类型' : 'Resource Type'} className="w-full sm:w-36">
                    <select id="mapping-resource-type" value={mappingFilters.resource_type} onChange={(e) => setMappingFilters((p) => ({ ...p, resource_type: e.target.value as ExternalResourceType | '' }))} className={INPUT_CLASS}>
                      <option value="">{isZh ? '全部类型' : 'All types'}</option>
                      <option value="asset">{isZh ? '资产 (asset)' : 'Asset'}</option>
                      <option value="site">{isZh ? '站点 (site)' : 'Site'}</option>
                      <option value="rack">{isZh ? '机柜 (rack)' : 'Rack'}</option>
                    </select>
                  </FilterField>
                  <FilterField id="mapping-source-code" label={isZh ? '来源标识' : 'Source Code'} className="w-full sm:w-48">
                    <input id="mapping-source-code" type="text" value={mappingFilters.source_code} onChange={(e) => setMappingFilters((p) => ({ ...p, source_code: e.target.value }))} placeholder="zabbix-bj / netbox-prod" className={INPUT_CLASS} />
                  </FilterField>
                  <FilterField id="mapping-external-id" label={isZh ? '外部 ID' : 'External ID'} className="w-full sm:w-52">
                    <input id="mapping-external-id" type="text" value={mappingFilters.external_id} onChange={(e) => setMappingFilters((p) => ({ ...p, external_id: e.target.value }))} placeholder="10587" className={INPUT_CLASS} />
                  </FilterField>
                  <div className="flex w-full items-center gap-2 sm:w-auto">
                    <button type="submit" className="inline-flex min-h-[40px] flex-1 items-center justify-center gap-1.5 rounded-xl bg-cyan-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-cyan-700 sm:min-h-0 sm:flex-none"><Search className="h-3.5 w-3.5" />{isZh ? '筛选映射' : 'Filter'}</button>
                    <button type="button" onClick={() => { setMappingFilters(EMPTY_MAPPING_FILTERS); void loadMappings(EMPTY_MAPPING_FILTERS); }} className="min-h-[40px] rounded-xl border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-50 sm:min-h-0">{isZh ? '重置' : 'Reset'}</button>
                  </div>
                </form>
                <DataTableSection isZh={isZh} loading={mappingsLoading} error={mappingsError} onRetry={() => void loadMappings()}
                  isMobile={isMobile}
                  mobileContent={(
                    <MobileCardList>
                      {mappings.map((m) => (
                        <MobileCard
                          key={m.id}
                          title={<span className="font-mono break-all">{m.external_id}</span>}
                          subtitle={<span className="font-mono break-all">{m.source_code}</span>}
                          badge={<span className="rounded-md bg-cyan-50 px-2 py-0.5 font-mono text-[11px] font-semibold text-cyan-700 ring-1 ring-cyan-200">{m.resource_type}</span>}
                        >
                          <MobileCardField label={isZh ? 'Nexora 公开 ID' : 'Resource Public ID'} value={<span className="font-mono break-all">{m.resource_public_id}</span>} />
                          <MobileCardField label={isZh ? '最近同步时间' : 'Last Synced'} value={formatDateTime(m.last_synced_at)} />
                        </MobileCard>
                      ))}
                    </MobileCardList>
                  )}
                  empty={!mappings.length} emptyText={isZh ? '暂无符合条件的外部资源映射记录。' : 'No external resource mappings found.'}
                  headers={[
                    { label: isZh ? '资源类型' : 'Type' }, { label: isZh ? '来源标识' : 'Source' },
                    { label: isZh ? '外部 ID' : 'External ID' }, { label: isZh ? 'Nexora 公开 ID' : 'Resource Public ID' },
                    { label: isZh ? '最近同步时间' : 'Last Synced' },
                  ]}>
                  {mappings.map((m) => (
                    <tr key={m.id} className="hover:bg-slate-50/70">
                      <td className="px-4 py-3"><span className="rounded-md bg-cyan-50 px-2 py-0.5 font-mono text-[11px] font-semibold text-cyan-700 ring-1 ring-cyan-200">{m.resource_type}</span></td>
                      <td className="px-4 py-3 font-mono text-slate-700">{m.source_code}</td>
                      <td className="px-4 py-3 font-mono font-semibold text-slate-900">{m.external_id}</td>
                      <td className="px-4 py-3 font-mono text-slate-600">{m.resource_public_id}</td>
                      <td className="px-4 py-3 text-slate-600">{formatDateTime(m.last_synced_at)}</td>
                    </tr>
                  ))}
                </DataTableSection>
              </section>
            )}

            {activeTab === 'import-jobs' && (
              <div className="space-y-4">
                <section className="rounded-2xl border border-slate-200/80 bg-white shadow-sm">
                  <form onSubmit={(e) => { e.preventDefault(); void loadImportJobs(jobFilters); }} className="flex flex-wrap items-end gap-3 border-b border-slate-100 p-3.5 sm:p-4">
                    <FilterField id="jobs-source-code" label={isZh ? '来源标识' : 'Source Code'} className="w-full sm:w-44">
                      <input id="jobs-source-code" type="text" value={jobFilters.source_code} onChange={(e) => setJobFilters((p) => ({ ...p, source_code: e.target.value }))} placeholder="zabbix-bj" className={INPUT_CLASS} />
                    </FilterField>
                    <FilterField id="jobs-resource-type" label={isZh ? '资源类型' : 'Resource'} className="w-full sm:w-36">
                      <select id="jobs-resource-type" value={jobFilters.resource_type} onChange={(e) => setJobFilters((p) => ({ ...p, resource_type: e.target.value as ImportJobResourceType | '' }))} className={INPUT_CLASS}>
                        <option value="">{isZh ? '全部' : 'All'}</option>
                        {(['asset', 'site', 'rack', 'tag'] as const).map((t) => <option key={t} value={t}>{t}</option>)}
                      </select>
                    </FilterField>
                    <FilterField id="jobs-dry-run" label={isZh ? '执行模式' : 'Mode'} className="w-full sm:w-36">
                      <select id="jobs-dry-run" value={jobFilters.dry_run} onChange={(e) => setJobFilters((p) => ({ ...p, dry_run: e.target.value as '' | 'true' | 'false' }))} className={INPUT_CLASS}>
                        <option value="">{isZh ? '全部模式' : 'All modes'}</option>
                        <option value="true">{isZh ? '仅预检 (dry_run)' : 'Dry Run'}</option>
                        <option value="false">{isZh ? '正式写入' : 'Live Apply'}</option>
                      </select>
                    </FilterField>
                    <button type="submit" className="inline-flex min-h-[40px] w-full items-center justify-center gap-1.5 rounded-xl bg-cyan-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-cyan-700 sm:min-h-0 sm:w-auto"><Search className="h-3.5 w-3.5" />{isZh ? '查询任务' : 'Search'}</button>
                  </form>
                  <DataTableSection isZh={isZh} loading={jobsLoading} error={jobsError} onRetry={() => void loadImportJobs()}
                    isMobile={isMobile}
                    mobileContent={(
                      <MobileCardList>
                        {jobs.map((job) => (
                          <MobileCard
                            key={job.batch_id}
                            title={<span className="font-mono break-all">{job.batch_id}</span>}
                            subtitle={`${job.source_code} · ${job.resource_type}`}
                            badge={<span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ${getJobStatusStyle(job.status)}`}>{job.status}</span>}
                            actions={(
                              <button type="button" onClick={() => { setSelectedBatchId(job.batch_id); setJobItemActionFilter(''); void loadImportJobItems(job.batch_id, ''); }}
                                className="inline-flex min-h-[40px] items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50">
                                <Eye className="h-3.5 w-3.5" />{isZh ? '查看明细' : 'Inspect'}
                              </button>
                            )}
                          >
                            <MobileCardField label={isZh ? '模式 / 尝试' : 'Mode / Attempt'} value={`${job.dry_run ? (isZh ? '预检' : 'Dry Run') : (isZh ? '正式写入' : 'Apply')} #${job.attempt}`} />
                            <MobileCardField label={isZh ? '汇总计数' : 'Summary'} value={<span className="font-mono text-[11px]">{isZh ? '共' : 'T'}:{job.summary.total} · +{job.summary.created} · ~{job.summary.updated} · ={job.summary.unchanged} · !{job.summary.conflicts} · ×{job.summary.failed + job.summary.invalid}</span>} />
                            <MobileCardField label={isZh ? '创建时间' : 'Created'} value={formatDateTime(job.created_at)} />
                          </MobileCard>
                        ))}
                      </MobileCardList>
                    )}
                    empty={!jobs.length} emptyText={isZh ? '暂无 Open API 导入任务记录。' : 'No Open API import jobs found.'}
                    headers={[
                      { label: isZh ? '批次号' : 'Batch ID' }, { label: isZh ? '来源 / 类型' : 'Source / Type' },
                      { label: isZh ? '模式 / 尝试' : 'Mode / Attempt' }, { label: isZh ? '状态' : 'Status' },
                      { label: isZh ? '汇总计数' : 'Summary' }, { label: isZh ? '创建时间' : 'Created' },
                      { label: isZh ? '明细' : 'Items', right: true },
                    ]}>
                    {jobs.map((job) => (
                      <tr key={job.batch_id} className="hover:bg-slate-50/70">
                        <td className="px-4 py-3 font-mono font-semibold text-slate-900">{job.batch_id}</td>
                        <td className="px-4 py-3">
                          <div className="font-mono text-slate-700">{job.source_code}</div>
                          <div className="text-[11px] text-slate-400">{job.resource_type}</div>
                        </td>
                        <td className="px-4 py-3">
                          <span className={`mr-1.5 rounded-md px-1.5 py-0.5 text-[11px] font-semibold ring-1 ${job.dry_run ? 'bg-violet-50 text-violet-700 ring-violet-200' : 'bg-cyan-50 text-cyan-700 ring-cyan-200'}`}>
                            {job.dry_run ? (isZh ? '预检' : 'Dry Run') : isZh ? '正式写入' : 'Apply'}
                          </span>
                          <span className="text-[11px] text-slate-500">#{job.attempt}</span>
                        </td>
                        <td className="px-4 py-3"><span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ${getJobStatusStyle(job.status)}`}>{job.status}</span></td>
                        <td className="px-4 py-3 font-mono text-[11px] text-slate-600">
                          {isZh ? '共' : 'T'}:{job.summary.total} · +{job.summary.created} · ~{job.summary.updated} · ={job.summary.unchanged} · !{job.summary.conflicts} · ×{job.summary.failed + job.summary.invalid}
                        </td>
                        <td className="px-4 py-3 text-slate-600">{formatDateTime(job.created_at)}</td>
                        <td className="px-4 py-3 text-right">
                          <button type="button" onClick={() => { setSelectedBatchId(job.batch_id); setJobItemActionFilter(''); void loadImportJobItems(job.batch_id, ''); }}
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50">
                            <Eye className="h-3 w-3" />{isZh ? '查看明细' : 'Inspect'}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </DataTableSection>
                </section>

                {selectedBatchId && (
                  <section className="rounded-2xl border border-slate-200/80 bg-white shadow-sm">
                    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-5 py-3">
                      <h3 className="text-xs font-semibold text-slate-900">
                        {isZh ? '批次逐行明细：' : 'Batch Items: '}<span className="font-mono text-cyan-700">{selectedBatchId}</span>
                      </h3>
                      <div className="flex items-center gap-2">
                        <select aria-label={isZh ? '按结果过滤明细' : 'Filter items by action'} value={jobItemActionFilter}
                          onChange={(e) => { setJobItemActionFilter(e.target.value); void loadImportJobItems(selectedBatchId, e.target.value); }}
                          className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-700">
                          <option value="">{isZh ? '全部动作' : 'All actions'}</option>
                          {(['create', 'update', 'unchanged', 'conflict', 'invalid', 'failed'] as const).map((a) => <option key={a} value={a}>{a}</option>)}
                        </select>
                        <button type="button" onClick={() => setSelectedBatchId(null)} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600" aria-label={isZh ? '关闭明细' : 'Close items'}>
                          <X className="h-4 w-4" />
                        </button>
                      </div>
                    </div>
                    <DataTableSection isZh={isZh} loading={jobItemsLoading} error={jobItemsError} compact
                      isMobile={isMobile}
                      mobileContent={(
                        <MobileCardList>
                          {jobItems.map((item) => (
                            <MobileCard
                              key={item.id}
                              title={<span className="font-mono break-all">#{item.row} · {item.external_id || '—'}</span>}
                              badge={<span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-700">{item.action || '—'}</span>}
                            >
                              <MobileCardField label={isZh ? '阶段状态' : 'Stages'} value={<span className="font-mono text-[11px] break-all">inv:{item.stage_inventory} / id:{item.stage_identify} / mon:{item.stage_monitor}</span>} />
                              <MobileCardField label={isZh ? '错误码 / 说明' : 'Code / Message'} value={<span className="break-words">{item.code ? `${item.code}: ` : ''}{item.message || '—'}</span>} />
                            </MobileCard>
                          ))}
                        </MobileCardList>
                      )}
                      empty={!jobItems.length} emptyText={isZh ? '无匹配的逐行明细。' : 'No matching items.'}
                      headers={[
                        { label: isZh ? '行号' : 'Row' }, { label: isZh ? '外部 ID' : 'External ID' },
                        { label: isZh ? '结果' : 'Action' }, { label: isZh ? '阶段状态' : 'Stages' },
                        { label: isZh ? '错误码 / 说明' : 'Code / Message' },
                      ]}>
                      {jobItems.map((item) => (
                        <tr key={item.id}>
                          <td className="px-4 py-2.5 font-mono text-slate-500">{item.row}</td>
                          <td className="px-4 py-2.5 font-mono text-slate-900">{item.external_id || '—'}</td>
                          <td className="px-4 py-2.5 font-mono font-semibold text-slate-700">{item.action || '—'}</td>
                          <td className="px-4 py-2.5 font-mono text-[11px] text-slate-500">inv:{item.stage_inventory} / id:{item.stage_identify} / mon:{item.stage_monitor}</td>
                          <td className="px-4 py-2.5 text-slate-600">
                            {item.code && <span className="mr-1.5 rounded bg-rose-50 px-1.5 py-0.5 font-mono text-[11px] text-rose-700">{item.code}</span>}
                            {item.message || '—'}
                          </td>
                        </tr>
                      ))}
                    </DataTableSection>
                  </section>
                )}
              </div>
            )}

            {activeTab === 'audit-logs' && (
              <section className="rounded-2xl border border-slate-200/80 bg-white shadow-sm">
                <form onSubmit={(e) => { e.preventDefault(); void loadAuditLogs(auditFilters); }} className="flex flex-wrap items-end gap-3 border-b border-slate-100 p-3.5 sm:p-4">
                  <FilterField id="audit-request-id" label="Request ID" className="w-full sm:w-56">
                    <input id="audit-request-id" type="text" value={auditFilters.request_id} onChange={(e) => setAuditFilters((p) => ({ ...p, request_id: e.target.value }))} placeholder="req_01JFX8M2K7Q9" className={INPUT_CLASS} />
                  </FilterField>
                  <FilterField id="audit-source-code" label={isZh ? '来源标识' : 'Source Code'} className="w-full sm:w-44">
                    <input id="audit-source-code" type="text" value={auditFilters.source_code} onChange={(e) => setAuditFilters((p) => ({ ...p, source_code: e.target.value }))} placeholder="zabbix-bj" className={INPUT_CLASS} />
                  </FilterField>
                  <FilterField id="audit-client-id" label={isZh ? '客户端 ID' : 'Client ID'} className="w-full sm:w-48">
                    <input id="audit-client-id" type="text" value={auditFilters.client_id} onChange={(e) => setAuditFilters((p) => ({ ...p, client_id: e.target.value }))} placeholder="client uuid" className={INPUT_CLASS} />
                  </FilterField>
                  <div className="flex w-full items-center gap-2 sm:w-auto">
                    <button type="submit" className="inline-flex min-h-[40px] flex-1 items-center justify-center gap-1.5 rounded-xl bg-cyan-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-cyan-700 sm:min-h-0 sm:flex-none"><Search className="h-3.5 w-3.5" />{isZh ? '筛选审计' : 'Filter Logs'}</button>
                    <button type="button" onClick={() => { setAuditFilters(EMPTY_AUDIT_FILTERS); void loadAuditLogs(EMPTY_AUDIT_FILTERS); }} className="min-h-[40px] rounded-xl border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-50 sm:min-h-0">{isZh ? '重置' : 'Reset'}</button>
                  </div>
                </form>
                <DataTableSection isZh={isZh} loading={auditLoading} error={auditError} onRetry={() => void loadAuditLogs()}
                  isMobile={isMobile}
                  mobileContent={(
                    <MobileCardList>
                      {auditLogs.map((log, idx) => (
                        <MobileCard
                          key={log.id || `${log.request_id}-${idx}`}
                          title={<span className="font-mono break-all">{log.request_id}</span>}
                          subtitle={formatDateTime(log.created_at)}
                          badge={<span className={`inline-flex rounded-md px-2 py-0.5 font-mono text-[11px] font-semibold ${getHttpStatusStyle(log.status_code)}`}>{log.status_code ?? '—'}</span>}
                          actions={(
                            <button type="button" onClick={() => setDiffLog(log)} className="inline-flex min-h-[40px] items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50">
                              <Eye className="h-3.5 w-3.5" />{isZh ? '查看差异' : 'View Diff'}
                            </button>
                          )}
                        >
                          <MobileCardField label={isZh ? '来源 / 客户端' : 'Source / Client'} value={<span className="font-mono break-all">{log.source_code || '—'} / {log.client_id || '—'}</span>} />
                          <MobileCardField label={isZh ? '接口路径' : 'Method / Path'} value={<span className="font-mono break-all">{log.method || 'GET'} {log.path || log.operation || '—'}</span>} />
                          <MobileCardField label={isZh ? '结果' : 'Result'} value={log.result || '—'} />
                        </MobileCard>
                      ))}
                    </MobileCardList>
                  )}
                  empty={!auditLogs.length} emptyText={isZh ? '暂无符合条件的开放平台调用审计记录。' : 'No audit logs found.'}
                  headers={[
                    { label: isZh ? '时间' : 'Timestamp' }, { label: 'Request ID' },
                    { label: isZh ? '来源 / 客户端' : 'Source / Client' }, { label: isZh ? '接口路径' : 'Method / Path' },
                    { label: isZh ? '状态码' : 'Status' }, { label: isZh ? '结果' : 'Result' },
                    { label: isZh ? '脱敏差异' : 'Diff', right: true },
                  ]}>
                  {auditLogs.map((log, idx) => (
                    <tr key={log.id || `${log.request_id}-${idx}`} className="hover:bg-slate-50/70">
                      <td className="px-4 py-3 text-slate-600">{formatDateTime(log.created_at)}</td>
                      <td className="px-4 py-3 font-mono text-slate-700">{log.request_id}</td>
                      <td className="px-4 py-3">
                        <div className="font-mono text-slate-800">{log.source_code || '—'}</div>
                        <div className="font-mono text-[11px] text-slate-400">{log.client_id || '—'}</div>
                      </td>
                      <td className="px-4 py-3 font-mono text-slate-700">
                        <span className="mr-1.5 font-semibold text-cyan-700">{log.method || 'GET'}</span>{log.path || log.operation || '—'}
                      </td>
                      <td className="px-4 py-3"><span className={`inline-flex rounded-md px-2 py-0.5 font-mono text-[11px] font-semibold ${getHttpStatusStyle(log.status_code)}`}>{log.status_code ?? '—'}</span></td>
                      <td className="px-4 py-3 text-slate-600">{log.result || '—'}</td>
                      <td className="px-4 py-3 text-right">
                        <button type="button" onClick={() => setDiffLog(log)} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50">
                          <Eye className="h-3 w-3" />{isZh ? '查看差异' : 'View Diff'}
                        </button>
                      </td>
                    </tr>
                  ))}
                </DataTableSection>
              </section>
            )}

            {activeTab === 'api-docs' && (
              <div className="space-y-4">
                <section className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div>
                      <h2 className="text-sm font-semibold text-slate-900">{isZh ? 'OpenAPI v1 独立契约文档' : 'OpenAPI v1 Reference'}</h2>
                      <p className="mt-1 text-xs text-slate-500">
                        {isZh ? '开放平台运行于独立 /api/v1 子应用，与内部管理接口完全隔离，公开文档仅暴露已授权的外部集成路由。' : 'Mounted on an isolated /api/v1 sub-application, exposing only public Open Platform routes.'}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <a href="/api/v1/docs" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-cyan-700">
                        <ExternalLink className="h-3.5 w-3.5" />{isZh ? '打开 Swagger UI (/api/v1/docs)' : 'Open Swagger UI (/api/v1/docs)'}
                      </a>
                      <a href="/api/v1/openapi.json" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50">
                        <FileCode2 className="h-3.5 w-3.5" />{isZh ? '下载 OpenAPI JSON' : 'OpenAPI JSON'}
                      </a>
                      <button type="button" onClick={() => setShowSwaggerEmbed((v) => !v)} className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100">
                        {showSwaggerEmbed ? (isZh ? '收起内嵌预览' : 'Hide Embedded Docs') : isZh ? '内嵌预览 Swagger' : 'Embed Swagger Preview'}
                      </button>
                    </div>
                  </div>
                  {showSwaggerEmbed && (
                    <div className="mt-4 overflow-hidden rounded-xl border border-slate-200">
                      <iframe title="Nexora Open API v1 Swagger UI" src="/api/v1/docs" className="h-[560px] w-full bg-white" />
                    </div>
                  )}
                </section>
                <section className="grid gap-4 lg:grid-cols-2">
                  {docSnippets.map((snip) => (
                    <div key={snip.id} className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
                      <div className="mb-2.5 flex items-center justify-between">
                        <h3 className="text-xs font-semibold text-slate-900">{snip.title}</h3>
                        <button type="button" onClick={() => void handleCopyText(snip.code, () => { setCopiedSnippet(snip.id); setTimeout(() => setCopiedSnippet(null), 2000); })}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-semibold text-slate-600 hover:bg-slate-50">
                          {copiedSnippet === snip.id ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}{isZh ? '复制' : 'Copy'}
                        </button>
                      </div>
                      <pre className="overflow-x-auto rounded-xl bg-slate-900 p-3.5 font-mono text-[11px] leading-relaxed text-slate-100">{snip.code}</pre>
                    </div>
                  ))}
                </section>
                <section className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
                  <h3 className="mb-3 text-xs font-semibold text-slate-900">{isZh ? '协议头与幂等约定' : 'Protocol Headers & Conventions'}</h3>
                  <div className="grid gap-3 text-xs text-slate-600 sm:grid-cols-2 lg:grid-cols-4">
                    {protocolHeaders.map(([name, desc]) => (
                      <div key={name} className="rounded-xl bg-slate-50 p-3">
                        <div className="font-mono font-semibold text-slate-800">{name}</div>
                        <p className="mt-1 text-[11px]">{desc}</p>
                      </div>
                    ))}
                  </div>
                </section>
              </div>
            )}
          </div>
        )}
      </div>

      {createOpen && (
        <ModalDialog label={isZh ? '新建 API 客户端' : 'Create API Client'}>
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
            <h3 className="text-sm font-semibold text-slate-900">{isZh ? '新建 API 客户端' : 'New API Client'}</h3>
            <button type="button" onClick={() => setCreateOpen(false)} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"><X className="h-4 w-4" /></button>
          </div>
          <form onSubmit={(e) => void handleCreateSubmit(e)} className="space-y-4 p-5">
            {createError && <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">{createError}</div>}
            <div className="grid gap-3 sm:grid-cols-2">
              <FilterField id="client-name" label={isZh ? '客户端名称 *' : 'Client Name *'} className="">
                <input id="client-name" type="text" required value={createForm.name} onChange={(e) => setCreateForm((p) => ({ ...p, name: e.target.value }))} placeholder={isZh ? '如：北京 Zabbix 同步' : 'e.g. Beijing Zabbix Sync'} className={INPUT_CLASS} />
              </FilterField>
              <FilterField id="client-source-code" label={isZh ? '来源标识 (source_code) *' : 'Source Code *'} className="">
                <input id="client-source-code" type="text" required value={createForm.source_code} onChange={(e) => setCreateForm((p) => ({ ...p, source_code: e.target.value }))} placeholder="zabbix-bj" className={INPUT_CLASS} />
              </FilterField>
            </div>
            <div>
              <div className={LABEL_CLASS}>{isZh ? '授权范围 (Scopes) *' : 'Scopes *'}</div>
              <div className="grid grid-cols-1 gap-1.5 rounded-xl border border-slate-200 bg-slate-50/70 p-3 sm:grid-cols-2">
                {OPEN_API_SCOPE_OPTIONS.map((opt) => (
                  <label key={opt.value} className="flex cursor-pointer items-center gap-2 text-xs text-slate-700">
                    <input type="checkbox" checked={createForm.scopes.includes(opt.value)} onChange={() => toggleScope(opt.value)} className="rounded border-slate-300 text-cyan-600 focus:ring-cyan-500" />
                    <span>{isZh ? opt.labelZh : opt.labelEn}</span>
                    <span className="font-mono text-[10px] text-slate-400">({opt.value})</span>
                  </label>
                ))}
              </div>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <FilterField id="client-rate-limit" label={isZh ? '限流 (次/分钟)' : 'Rate Limit (RPM)'} className="">
                <input id="client-rate-limit" type="number" min={1} max={10000} value={createForm.rate_limit_rpm} onChange={(e) => setCreateForm((p) => ({ ...p, rate_limit_rpm: Number(e.target.value) }))} className={INPUT_CLASS} />
              </FilterField>
              <FilterField id="client-max-jobs" label={isZh ? '最大并发导入任务' : 'Max Active Jobs'} className="">
                <input id="client-max-jobs" type="number" min={1} max={50} value={createForm.max_active_jobs} onChange={(e) => setCreateForm((p) => ({ ...p, max_active_jobs: Number(e.target.value) }))} className={INPUT_CLASS} />
              </FilterField>
              <FilterField id="client-allowed-sites" label={isZh ? '允许站点 ID（逗号分隔，留空不限）' : 'Allowed Site IDs (CSV)'} className="">
                <input id="client-allowed-sites" type="text" value={createForm.allowed_site_ids} onChange={(e) => setCreateForm((p) => ({ ...p, allowed_site_ids: e.target.value }))} placeholder="site-bj, site-sh" className={INPUT_CLASS} />
              </FilterField>
              <FilterField id="client-writable-fields" label={isZh ? '可写字段白名单（逗号分隔）' : 'Writable Fields (CSV)'} className="">
                <input id="client-writable-fields" type="text" value={createForm.writable_fields} onChange={(e) => setCreateForm((p) => ({ ...p, writable_fields: e.target.value }))} placeholder="management_ip, tag_names" className={INPUT_CLASS} />
              </FilterField>
              <FilterField id="client-allowed-cidrs" label={isZh ? 'IP 白名单 CIDR（可选）' : 'Allowed CIDRs (Optional)'} className="">
                <input id="client-allowed-cidrs" type="text" value={createForm.allowed_cidrs} onChange={(e) => setCreateForm((p) => ({ ...p, allowed_cidrs: e.target.value }))} placeholder="10.0.0.0/8" className={INPUT_CLASS} />
              </FilterField>
              <FilterField id="client-expires-at" label={isZh ? '过期时间 ISO（可选）' : 'Expires At ISO (Optional)'} className="">
                <input id="client-expires-at" type="text" value={createForm.expires_at} onChange={(e) => setCreateForm((p) => ({ ...p, expires_at: e.target.value }))} placeholder="2027-12-31T23:59:59Z" className={INPUT_CLASS} />
              </FilterField>
            </div>
            <div className="flex justify-end gap-2 border-t border-slate-100 pt-4">
              <button type="button" onClick={() => setCreateOpen(false)} className="rounded-xl border border-slate-200 px-4 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-50">{isZh ? '取消' : 'Cancel'}</button>
              <button type="submit" disabled={createSubmitting} className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-600 px-4 py-2 text-xs font-semibold text-white hover:bg-cyan-700 disabled:opacity-50">
                {createSubmitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}{isZh ? '创建并生成密钥' : 'Create & Generate Key'}
              </button>
            </div>
          </form>
        </ModalDialog>
      )}

      {oneTimeKeyDialog && (
        <ModalDialog label={oneTimeKeyDialog.title} maxWidth="max-w-lg">
          <div className="p-5">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-100 text-amber-700"><AlertTriangle className="h-5 w-5" /></div>
              <div className="min-w-0 flex-1">
                <h3 className="text-sm font-semibold text-slate-900">{oneTimeKeyDialog.title}</h3>
                <p className="mt-1 text-xs text-slate-600">{oneTimeKeyDialog.clientName} ({oneTimeKeyDialog.sourceCode})</p>
              </div>
            </div>
            <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50/80 px-3.5 py-2.5 text-xs text-amber-800">
              {isZh ? '此 API Key 仅展示一次，关闭后系统无法再次查看明文。请立即复制并妥善保存。' : 'This API Key is shown only once and cannot be retrieved again after closing. Copy and store it securely now.'}
            </div>
            <div className="mt-3 flex flex-col items-stretch gap-2 rounded-xl border border-slate-200 bg-slate-900 px-3.5 py-3 sm:flex-row sm:items-center">
              <code className="flex-1 break-all font-mono text-xs text-emerald-300" data-testid="one-time-api-key">{oneTimeKeyDialog.apiKey}</code>
              <button type="button" onClick={() => void handleCopyText(oneTimeKeyDialog.apiKey, () => setCopiedKey(true))}
                className="inline-flex min-h-[40px] shrink-0 items-center justify-center gap-1 rounded-lg bg-slate-800 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-700 sm:min-h-0">
                {copiedKey ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
                {copiedKey ? (isZh ? '已复制' : 'Copied') : isZh ? '复制密钥' : 'Copy Key'}
              </button>
            </div>
            <div className="mt-5 flex justify-end">
              <button type="button" onClick={() => { setOneTimeKeyDialog(null); setCopiedKey(false); }} className="rounded-xl bg-cyan-600 px-4 py-2 text-xs font-semibold text-white hover:bg-cyan-700">
                {isZh ? '我已妥善保存，关闭' : 'I have saved it, close'}
              </button>
            </div>
          </div>
        </ModalDialog>
      )}

      {revokeTarget && (
        <ModalDialog label={isZh ? '确认吊销客户端' : 'Confirm Revoke Client'} maxWidth="max-w-md">
          <div className="p-5">
            <h3 className="text-sm font-semibold text-slate-900">{isZh ? '确认吊销 API 客户端' : 'Revoke API Client'}</h3>
            <p className="mt-2 text-xs leading-relaxed text-slate-600">
              {isZh
                ? `确定吊销客户端「${revokeTarget.name}」(${revokeTarget.source_code}) 吗？吊销后立即生效，该客户端的所有开放 API 调用将被拒绝（401）。`
                : `Revoke client "${revokeTarget.name}" (${revokeTarget.source_code})? Revocation takes effect immediately and all future requests will receive 401.`}
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <button type="button" onClick={() => setRevokeTarget(null)} className="rounded-xl border border-slate-200 px-4 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-50">{isZh ? '取消' : 'Cancel'}</button>
              <button type="button" disabled={actionClientId === revokeTarget.id} onClick={() => void handleConfirmRevoke()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50">
                {actionClientId === revokeTarget.id && <Loader2 className="h-3.5 w-3.5 animate-spin" />}{isZh ? '确认吊销' : 'Confirm Revoke'}
              </button>
            </div>
          </div>
        </ModalDialog>
      )}

      {diffLog && (
        <ModalDialog label={isZh ? '脱敏差异详情' : 'Redacted Diff'} maxWidth="max-w-2xl">
          <div className="p-5">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div>
                <h3 className="text-sm font-semibold text-slate-900">{isZh ? '脱敏差异详情' : 'Redacted Audit Diff'}</h3>
                <p className="mt-0.5 font-mono text-[11px] text-slate-500">{diffLog.request_id} · {diffLog.method} {diffLog.path}</p>
              </div>
              <button type="button" onClick={() => setDiffLog(null)} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"><X className="h-4 w-4" /></button>
            </div>
            <pre className="mt-4 overflow-x-auto rounded-xl bg-slate-900 p-4 font-mono text-xs leading-relaxed text-slate-100">{JSON.stringify(diffLog.diff_json ?? {}, null, 2)}</pre>
          </div>
        </ModalDialog>
      )}
    </div>
  );
};

export default OpenPlatformPage;
