import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle, Check, Copy, KeyRound, Loader2, Play, Plus, RefreshCw,
  RotateCw, ShieldAlert, Trash2, X,
} from 'lucide-react';
import ApiExplorerTab from '../components/openPlatform/ApiExplorerTab';
import { ApiError } from '../api/http';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import { useIsMobile } from '../hooks/useIsMobile';
import {
  createOpenApiClient, listOpenApiClients, OPEN_API_SCOPE_OPTIONS,
  revokeOpenApiClient, rotateOpenApiClientKey, type OpenAPIClient,
} from '../api/openApiAdmin';

export type OpenPlatformTab = 'clients' | 'explorer';
type ToastTone = 'success' | 'error' | 'warning' | 'info';

export interface OpenPlatformPageProps {
  language: string;
  showToast?: (message: string, tone?: ToastTone) => void;
}

const INPUT_CLASS = 'w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700 outline-none transition placeholder:text-slate-400 focus:border-[#0052D9] focus:ring-2 focus:ring-blue-100';
const LABEL_CLASS = 'mb-1 block text-xs font-semibold text-slate-600';
const DEFAULT_CREATE_FORM = {
  name: '',
  source_code: '',
  scopes: ['assets:read', 'master_data:read'] as string[],
  allowed_site_ids: '',
  writable_fields: '',
  rate_limit_rpm: 120,
  max_active_jobs: 2,
  allowed_cidrs: '',
  expires_at: '',
};

const formatDateTime = (v?: string | null): string => {
  if (!v) return '—';
  const dt = new Date(v);
  return Number.isNaN(dt.getTime()) ? v : dt.toLocaleString();
};
const splitCsv = (raw: string): string[] => raw.split(/[\n,]/).map((s) => s.trim()).filter(Boolean);
const getClientStatus = (c: OpenAPIClient): 'active' | 'revoked' | 'expired' => {
  if (!c.is_active || c.revoked_at) return 'revoked';
  if (c.expires_at) {
    const dt = new Date(c.expires_at);
    if (!Number.isNaN(dt.getTime()) && dt.getTime() < Date.now()) return 'expired';
  }
  return 'active';
};
const CLIENT_STATUS_META: Record<'active' | 'revoked' | 'expired', [string, string, string]> = {
  active: ['bg-emerald-50 text-emerald-700 ring-emerald-200', '启用中', 'Active'],
  revoked: ['bg-rose-50 text-rose-700 ring-rose-200', '已吊销', 'Revoked'],
  expired: ['bg-amber-50 text-amber-700 ring-amber-200', '已过期', 'Expired'],
};

function ModalDialog({ label, maxWidth = 'max-w-lg', children }: { label: string; maxWidth?: string; children: React.ReactNode }) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[1px]">
      <div role="dialog" aria-modal="true" aria-label={label} className={`w-full ${maxWidth} overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl`}>
        {children}
      </div>
    </div>
  );
}

const OpenPlatformPage: React.FC<OpenPlatformPageProps> = ({ language, showToast }) => {
  const isZh = language === 'zh';
  const isMobile = useIsMobile();
  const notify = useCallback(
    (msg: string, tone: ToastTone = 'info') => { showToast?.(msg, tone); },
    [showToast],
  );

  const [activeTab, setActiveTab] = useState<OpenPlatformTab>('clients');
  const [forbidden, setForbidden] = useState(false);

  const [clients, setClients] = useState<OpenAPIClient[]>([]);
  const [clientsLoading, setClientsLoading] = useState(false);
  const [clientsError, setClientsError] = useState<string | null>(null);

  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState(DEFAULT_CREATE_FORM);
  const [createSubmitting, setCreateSubmitting] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const [oneTimeKeyDialog, setOneTimeKeyDialog] = useState<{
    title: string;
    clientId: string;
    clientName: string;
    sourceCode: string;
    apiKey: string;
  } | null>(null);
  const [copiedKey, setCopiedKey] = useState(false);
  const [copiedClientId, setCopiedClientId] = useState(false);
  const [explorerInjectedKey, setExplorerInjectedKey] = useState('');
  const [explorerInjectedVersion, setExplorerInjectedVersion] = useState(0);

  const [revokeTarget, setRevokeTarget] = useState<OpenAPIClient | null>(null);
  const [actionClientId, setActionClientId] = useState<string | null>(null);

  const handleApiError = useCallback((err: unknown, fallback: string, setErr: (msg: string | null) => void) => {
    if (err instanceof ApiError && err.status === 403) {
      setForbidden(true);
      setErr(null);
      return;
    }
    setErr(err instanceof Error ? err.message : fallback);
  }, []);

  const loadClients = useCallback(async () => {
    setClientsLoading(true);
    setClientsError(null);
    try {
      const list = await listOpenApiClients();
      setClients(list.filter((c) => c.is_active && !c.revoked_at && c.source_code !== 'api_explorer_debug'));
    } catch (err) {
      handleApiError(err, isZh ? '加载 API 客户端失败' : 'Failed to load API clients', setClientsError);
    } finally {
      setClientsLoading(false);
    }
  }, [handleApiError, isZh]);

  useEffect(() => {
    void loadClients();
  }, [loadClients]);

  const handleCopyText = useCallback(async (text: string, onCopied?: () => void) => {
    try {
      await navigator.clipboard?.writeText(text);
      onCopied?.();
      notify(isZh ? '已复制到剪贴板' : 'Copied to clipboard', 'success');
    } catch {
      notify(isZh ? '复制失败，请手动复制' : 'Copy failed; copy manually', 'error');
    }
  }, [isZh, notify]);

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreateError(null);
    const name = createForm.name.trim();
    const sourceCode = createForm.source_code.trim();
    if (!name || !sourceCode) {
      setCreateError(isZh ? '请填写客户端名称和来源标识。' : 'Name and source code are required.');
      return;
    }
    if (!createForm.scopes.length) {
      setCreateError(isZh ? '请至少选择一个权限范围。' : 'Select at least one scope.');
      return;
    }
    setCreateSubmitting(true);
    try {
      const result = await createOpenApiClient({
        name,
        source_code: sourceCode,
        scopes: createForm.scopes,
        allowed_site_ids: splitCsv(createForm.allowed_site_ids),
        writable_fields: splitCsv(createForm.writable_fields),
        rate_limit_rpm: Number(createForm.rate_limit_rpm) || 120,
        max_active_jobs: Number(createForm.max_active_jobs) || 2,
        allowed_cidrs: splitCsv(createForm.allowed_cidrs),
        expires_at: createForm.expires_at.trim() || null,
      });
      setCreateOpen(false);
      setCreateForm(DEFAULT_CREATE_FORM);
      setCopiedKey(false);
      setCopiedClientId(false);
      setOneTimeKeyDialog({
        title: isZh ? 'API 客户端已创建' : 'API Client Created',
        clientId: result.client.id,
        clientName: result.client.name,
        sourceCode: result.client.source_code,
        apiKey: result.api_key,
      });
      setClients((prev) => [result.client, ...prev]);
      notify(isZh ? '客户端创建成功，请立即保存明文密钥' : 'Client created. Save the API key now.', 'success');
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : isZh ? '创建失败' : 'Failed to create client');
    } finally {
      setCreateSubmitting(false);
    }
  };

  const handleRotateKey = async (client: OpenAPIClient) => {
    setActionClientId(client.id);
    try {
      const result = await rotateOpenApiClientKey(client.id);
      setClients((prev) => prev.map((c) => (c.id === client.id ? result.client : c)));
      setCopiedKey(false);
      setCopiedClientId(false);
      setOneTimeKeyDialog({
        title: isZh ? 'API 密钥已轮换' : 'API Key Rotated',
        clientId: result.client.id,
        clientName: result.client.name,
        sourceCode: result.client.source_code,
        apiKey: result.api_key,
      });
      notify(isZh ? '密钥已轮换，旧密钥立即失效' : 'Key rotated. Previous key is now invalid.', 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : isZh ? '轮换失败' : 'Failed to rotate key', 'error');
    } finally {
      setActionClientId(null);
    }
  };

  const handleConfirmRevoke = async () => {
    if (!revokeTarget) return;
    const targetId = revokeTarget.id;
    setActionClientId(targetId);
    try {
      await revokeOpenApiClient(targetId);
      setClients((prev) => prev.filter((c) => c.id !== targetId));
      setRevokeTarget(null);
      notify(isZh ? '客户端已删除，密钥立即失效' : 'Client deleted and key invalidated immediately.', 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : isZh ? '删除失败' : 'Failed to delete client', 'error');
    } finally {
      setActionClientId(null);
    }
  };

  const toggleScope = (scope: string) => setCreateForm((p) => ({
    ...p,
    scopes: p.scopes.includes(scope) ? p.scopes.filter((s) => s !== scope) : [...p.scopes, scope],
  }));

  const tabs: Array<{ id: OpenPlatformTab; label: string; icon: React.ComponentType<{ className?: string }> }> = [
    { id: 'clients', label: isZh ? 'API 客户端' : 'API Clients', icon: KeyRound },
    { id: 'explorer', label: 'API Explorer', icon: Play },
  ];

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-slate-50/70">
      {/* Compact Single-Row TCE-Style Top Bar */}
      <header className="flex h-12 shrink-0 items-center justify-between border-b border-slate-200 bg-white px-4">
        <div role="tablist" aria-label={isZh ? '开放平台导航' : 'Open Platform Sections'} className="flex h-full items-center gap-1">
          {tabs.map(({ id, label, icon: Icon }) => {
            const selected = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setActiveTab(id)}
                className={`inline-flex h-full items-center gap-1.5 border-b-2 px-3 text-xs font-semibold transition ${
                  selected
                    ? 'border-[#0052D9] text-[#0052D9]'
                    : 'border-transparent text-slate-600 hover:text-slate-900'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            );
          })}
        </div>
        {!forbidden && activeTab === 'clients' && (
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void loadClients()}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-xs font-medium text-slate-700 transition hover:bg-slate-50"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              {isZh ? '刷新' : 'Refresh'}
            </button>
            <button
              type="button"
              onClick={() => { setCreateError(null); setCreateOpen(true); }}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#0052D9] px-3 text-xs font-semibold text-white transition hover:bg-[#003CAB]"
            >
              <Plus className="h-3.5 w-3.5" />
              {isZh ? '新建客户端' : 'New Client'}
            </button>
          </div>
        )}
      </header>

      {/* Main Content */}
      {forbidden ? (
        <div className="flex flex-1 items-center justify-center p-6">
          <div className="w-full max-w-md rounded-2xl border border-rose-200 bg-white p-6 text-center shadow-sm">
            <ShieldAlert className="mx-auto mb-3 h-10 w-10 text-rose-500" />
            <h2 className="text-base font-semibold text-slate-900">
              {isZh ? '你没有管理开放平台的权限。' : 'You do not have permission to manage Open Platform.'}
            </h2>
            <p className="mt-1 text-sm text-slate-500">
              {isZh ? '仅系统管理员（Administrator）可以管理开放平台 API 客户端。' : 'Only Administrators can manage Open Platform API clients.'}
            </p>
          </div>
        </div>
      ) : activeTab === 'explorer' ? (
        <div className="min-h-0 w-full max-w-none flex-1 bg-white [&>section]:xl:h-full [&>section]:xl:min-h-0">
          <ApiExplorerTab
            injectedApiKey={explorerInjectedKey}
            injectedKeyVersion={explorerInjectedVersion}
            showToast={(msg, tone) => notify(msg, tone)}
          />
        </div>
      ) : (
        <div className="min-h-0 w-full max-w-none flex-1 overflow-y-auto p-3 sm:p-4">
          <section className="w-full rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3">
              <div>
                <h1 className="text-sm font-semibold text-slate-900">{isZh ? 'API 客户端列表' : 'API Clients'}</h1>
                <p className="text-xs text-slate-500">
                  {isZh ? 'API Key 仅在创建或轮换时展示一次，服务端仅保存不可逆哈希值。删除后密钥立即失效。' : 'Plaintext API keys are shown once on creation or rotation. Deletion invalidates the key immediately.'}
                </p>
              </div>
              <span className="text-xs text-slate-400">{isZh ? `共 ${clients.length} 个` : `${clients.length} total`}</span>
            </div>

            {clientsLoading ? (
              <div className="flex items-center justify-center py-12 text-xs text-slate-500">
                <Loader2 className="mr-2 h-4 w-4 animate-spin text-[#0052D9]" />
                {isZh ? '加载中...' : 'Loading...'}
              </div>
            ) : clientsError ? (
              <div className="flex flex-col items-center justify-center gap-2 py-12 text-xs text-rose-600">
                <span>{clientsError}</span>
                <button type="button" onClick={() => void loadClients()} className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">
                  {isZh ? '重试' : 'Retry'}
                </button>
              </div>
            ) : !clients.length ? (
              <div className="py-12 text-center text-xs text-slate-400">
                {isZh ? '暂无 API 客户端，点击右上角「新建客户端」开始集成。' : 'No API clients yet.'}
              </div>
            ) : isMobile ? (
              <div className="p-3">
                <MobileCardList>
                  {clients.map((client) => {
                    const status = getClientStatus(client);
                    const busy = actionClientId === client.id;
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
                              <Trash2 className="h-3.5 w-3.5" />{isZh ? '删除' : 'Delete'}
                            </button>
                          </>
                        )}
                      >
                        <MobileCardField label={isZh ? 'Client ID（API ID）' : 'Client ID'} value={<span className="font-mono break-all text-slate-700">{client.id}</span>} />
                        <MobileCardField label={isZh ? '密钥前缀' : 'Key Prefix'} value={<span className="font-mono break-all">{client.key_prefix}***</span>} />
                        <MobileCardField label={isZh ? '权限范围' : 'Scopes'} value={<span className="inline-flex flex-wrap justify-end gap-1">{client.scopes.map((s) => <span key={s} className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">{s}</span>)}</span>} />
                        <MobileCardField label={isZh ? '有效期' : 'Expires'} value={client.expires_at ? formatDateTime(client.expires_at) : isZh ? '长期有效' : 'Never'} />
                        <MobileCardField label={isZh ? '最近调用' : 'Last Used'} value={formatDateTime(client.last_used_at)} />
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-100 bg-slate-50/70 text-[11px] font-semibold text-slate-500">
                    <tr>
                      <th className="px-4 py-2.5">{isZh ? '客户端 / 来源' : 'Client / Source'}</th>
                      <th className="px-4 py-2.5">{isZh ? '密钥前缀' : 'Key Prefix'}</th>
                      <th className="px-4 py-2.5">{isZh ? '权限范围' : 'Scopes'}</th>
                      <th className="px-4 py-2.5">{isZh ? '状态' : 'Status'}</th>
                      <th className="px-4 py-2.5">{isZh ? '有效期' : 'Expires'}</th>
                      <th className="px-4 py-2.5">{isZh ? '最近调用' : 'Last Used'}</th>
                      <th className="px-4 py-2.5 text-right">{isZh ? '操作' : 'Actions'}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {clients.map((client) => {
                      const status = getClientStatus(client);
                      const busy = actionClientId === client.id;
                      const [cls, zhLabel, enLabel] = CLIENT_STATUS_META[status];
                      return (
                        <tr key={client.id} className="hover:bg-slate-50/70">
                          <td className="px-4 py-3">
                            <div className="font-semibold text-slate-900">{client.name}</div>
                            <div className="mt-0.5 font-mono text-[11px] text-slate-500">{client.source_code}</div>
                            <div className="mt-0.5 font-mono text-[10px] text-slate-400">
                              <span className="select-none">ID: </span>
                              <span className="select-all">{client.id}</span>
                            </div>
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
                                <Trash2 className="h-3 w-3" />{isZh ? '删除' : 'Delete'}
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {/* Create Client Modal */}
      {createOpen && (
        <ModalDialog label={isZh ? '新建 API 客户端' : 'Create API Client'} maxWidth="max-w-xl">
          <form onSubmit={(e) => void handleCreateSubmit(e)} className="flex max-h-[90vh] flex-col">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
              <div>
                <h3 className="text-sm font-semibold text-slate-900">{isZh ? '新建 API 客户端（生成外部接入密钥）' : 'Create API Client'}</h3>
                <p className="mt-0.5 text-[11px] text-slate-500">
                  {isZh ? '为 Zabbix、CMDB 或脚本创建独立 API Key，方便按系统隔离权限与限流。' : 'Create a dedicated API key for an external integration.'}
                </p>
              </div>
              <button type="button" aria-label={isZh ? '关闭' : 'Close'} onClick={() => setCreateOpen(false)} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
              {createError && <div className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">{createError}</div>}
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor="create-client-name" className={LABEL_CLASS}>
                    {isZh ? '客户端名称' : 'Client Name'} <span className="text-rose-600">必填 *</span>
                  </label>
                  <input id="create-client-name" type="text" value={createForm.name} onChange={(e) => setCreateForm((p) => ({ ...p, name: e.target.value }))} placeholder="例如：Zabbix 资产同步" className={INPUT_CLASS} />
                </div>
                <div>
                  <label htmlFor="create-source-code" className={LABEL_CLASS}>
                    {isZh ? '来源标识（英文代号）' : 'Source Code'} <span className="text-rose-600">必填 *</span>
                  </label>
                  <input id="create-source-code" type="text" value={createForm.source_code} onChange={(e) => setCreateForm((p) => ({ ...p, source_code: e.target.value }))} placeholder="例如：zabbix_sync" className={`${INPUT_CLASS} font-mono`} />
                </div>
              </div>
              <div>
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-slate-600">
                    {isZh ? '授权权限' : 'Scopes'} <span className="text-rose-600">必填 *</span>
                  </span>
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setCreateForm((p) => ({ ...p, scopes: ['assets:read', 'master_data:read', 'credentials:read'] }))}
                      className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-slate-600 hover:border-[#0052D9] hover:text-[#0052D9]"
                    >
                      只读同步（推荐 Zabbix）
                    </button>
                    <button
                      type="button"
                      onClick={() => setCreateForm((p) => ({ ...p, scopes: ['assets:read', 'assets:write', 'master_data:read', 'master_data:write', 'tags:create', 'import_jobs:read', 'import_jobs:write'] }))}
                      className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-slate-600 hover:border-[#0052D9] hover:text-[#0052D9]"
                    >
                      读写同步
                    </button>
                    <button
                      type="button"
                      onClick={() => setCreateForm((p) => ({ ...p, scopes: OPEN_API_SCOPE_OPTIONS.map((o) => o.value) }))}
                      className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-slate-600 hover:border-[#0052D9] hover:text-[#0052D9]"
                    >
                      全部权限
                    </button>
                  </div>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {OPEN_API_SCOPE_OPTIONS.map((opt) => {
                    const checked = createForm.scopes.includes(opt.value);
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        title={opt.value}
                        onClick={() => toggleScope(opt.value)}
                        className={`rounded-lg border px-2.5 py-1 text-[12px] font-medium transition ${
                          checked ? 'border-[#0052D9] bg-[#EBF3FF] text-[#0052D9]' : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
                        }`}
                      >
                        {isZh ? opt.labelZh : opt.labelEn}
                      </button>
                    );
                  })}
                </div>
              </div>
              <details className="rounded-xl border border-slate-200 bg-slate-50/70">
                <summary className="cursor-pointer select-none px-3.5 py-2 text-xs font-medium text-slate-600 hover:text-slate-900">
                  {isZh ? '高级安全与限流设置（可选，一般保持默认即可）' : 'Advanced Security & Rate Limits (Optional)'}
                </summary>
                <div className="space-y-3 border-t border-slate-200 bg-white p-3.5">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label htmlFor="create-rpm" className={LABEL_CLASS}>{isZh ? '每分钟限流（次/分）' : 'Rate Limit (RPM)'}</label>
                      <input id="create-rpm" type="number" min={1} max={10000} value={createForm.rate_limit_rpm} onChange={(e) => setCreateForm((p) => ({ ...p, rate_limit_rpm: Number(e.target.value) }))} className={INPUT_CLASS} />
                    </div>
                    <div>
                      <label htmlFor="create-max-jobs" className={LABEL_CLASS}>{isZh ? '批量任务并发上限' : 'Max Active Jobs'}</label>
                      <input id="create-max-jobs" type="number" min={1} max={50} value={createForm.max_active_jobs} onChange={(e) => setCreateForm((p) => ({ ...p, max_active_jobs: Number(e.target.value) }))} className={INPUT_CLASS} />
                    </div>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label htmlFor="create-sites" className={LABEL_CLASS}>{isZh ? '限定访问站点（留空表示不限）' : 'Allowed Site IDs'}</label>
                      <input id="create-sites" type="text" value={createForm.allowed_site_ids} onChange={(e) => setCreateForm((p) => ({ ...p, allowed_site_ids: e.target.value }))} placeholder="留空表示全部站点" className={`${INPUT_CLASS} font-mono`} />
                    </div>
                    <div>
                      <label htmlFor="create-cidrs" className={LABEL_CLASS}>{isZh ? 'IP 白名单 CIDR（留空表示不限）' : 'Allowed CIDRs'}</label>
                      <input id="create-cidrs" type="text" value={createForm.allowed_cidrs} onChange={(e) => setCreateForm((p) => ({ ...p, allowed_cidrs: e.target.value }))} placeholder="如 198.51.100.0/24" className={`${INPUT_CLASS} font-mono`} />
                    </div>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label htmlFor="create-fields" className={LABEL_CLASS}>{isZh ? '允许修改的资产字段（逗号分隔）' : 'Writable Fields'}</label>
                      <input id="create-fields" type="text" value={createForm.writable_fields} onChange={(e) => setCreateForm((p) => ({ ...p, writable_fields: e.target.value }))} placeholder="如 notes, department" className={`${INPUT_CLASS} font-mono`} />
                    </div>
                    <div>
                      <label htmlFor="create-expires" className={LABEL_CLASS}>{isZh ? '密钥过期时间（留空表示长期有效）' : 'Expires At (ISO-8601)'}</label>
                      <input id="create-expires" type="text" value={createForm.expires_at} onChange={(e) => setCreateForm((p) => ({ ...p, expires_at: e.target.value }))} placeholder="如 2027-12-31T23:59:59Z" className={`${INPUT_CLASS} font-mono`} />
                    </div>
                  </div>
                </div>
              </details>
            </div>
            <div className="flex justify-end gap-2 border-t border-slate-100 px-5 py-3">
              <button type="button" onClick={() => setCreateOpen(false)} className="rounded-xl border border-slate-200 px-3.5 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-50">
                {isZh ? '取消' : 'Cancel'}
              </button>
              <button type="submit" disabled={createSubmitting} className="inline-flex items-center gap-1.5 rounded-xl bg-[#0052D9] px-4 py-2 text-xs font-semibold text-white hover:bg-[#003CAB] disabled:opacity-50">
                {createSubmitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {isZh ? '创建并生成密钥' : 'Create & Generate Key'}
              </button>
            </div>
          </form>
        </ModalDialog>
      )}

      {/* One-time API Key Dialog */}
      {oneTimeKeyDialog && (
        <ModalDialog label={oneTimeKeyDialog.title} maxWidth="max-w-lg">
          <div className="p-5">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-100 text-amber-700">
                <AlertTriangle className="h-5 w-5" />
              </div>
              <div className="min-w-0 flex-1">
                <h3 className="text-sm font-semibold text-slate-900">{oneTimeKeyDialog.title}</h3>
                <p className="mt-1 text-xs text-slate-600">{oneTimeKeyDialog.clientName} ({oneTimeKeyDialog.sourceCode})</p>
              </div>
            </div>
            <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50/80 px-3.5 py-2.5 text-xs text-amber-800">
              {isZh ? '此 API Key 仅展示一次，关闭后系统无法再次查看明文。请立即复制并妥善保存。' : 'This API Key is shown only once and cannot be retrieved again after closing.'}
            </div>
            <div className="mt-3 space-y-1.5">
              <div className="text-[11px] font-semibold text-slate-600">{isZh ? 'Client ID（API ID，可随时在列表中查看）' : 'Client ID (API ID)'}</div>
              <div className="flex flex-col items-stretch gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 sm:flex-row sm:items-center">
                <code className="flex-1 break-all font-mono text-xs text-slate-800" data-testid="one-time-client-id">{oneTimeKeyDialog.clientId}</code>
                <button type="button" onClick={() => void handleCopyText(oneTimeKeyDialog.clientId, () => setCopiedClientId(true))}
                  className="inline-flex min-h-[36px] shrink-0 items-center justify-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100 sm:min-h-0">
                  {copiedClientId ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                  {copiedClientId ? (isZh ? '已复制' : 'Copied') : isZh ? '复制 ID' : 'Copy ID'}
                </button>
              </div>
            </div>
            <div className="mt-3 space-y-1.5">
              <div className="text-[11px] font-semibold text-slate-600">{isZh ? 'API Key（一次性明文密钥）' : 'API Key (One-time secret)'}</div>
              <div className="flex flex-col items-stretch gap-2 rounded-xl border border-slate-200 bg-slate-900 px-3.5 py-3 sm:flex-row sm:items-center">
                <code className="flex-1 break-all font-mono text-xs text-emerald-300" data-testid="one-time-api-key">{oneTimeKeyDialog.apiKey}</code>
                <button type="button" onClick={() => void handleCopyText(oneTimeKeyDialog.apiKey, () => setCopiedKey(true))}
                  className="inline-flex min-h-[40px] shrink-0 items-center justify-center gap-1 rounded-lg bg-slate-800 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-700 sm:min-h-0">
                  {copiedKey ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
                  {copiedKey ? (isZh ? '已复制' : 'Copied') : isZh ? '复制密钥' : 'Copy Key'}
                </button>
              </div>
            </div>
            <div className="mt-5 flex flex-wrap justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  const keyToInject = oneTimeKeyDialog.apiKey;
                  setExplorerInjectedKey(keyToInject);
                  setExplorerInjectedVersion((v) => v + 1);
                  setOneTimeKeyDialog(null);
                  setCopiedKey(false);
                  setCopiedClientId(false);
                  setActiveTab('explorer');
                }}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#0052D9]/30 bg-[#EEF4FF] px-3.5 py-2 text-xs font-semibold text-[#0052D9] hover:bg-blue-100/70"
              >
                <Play className="h-3.5 w-3.5" />
                {isZh ? '在 API Explorer 中调试' : 'Debug in API Explorer'}
              </button>
              <button
                type="button"
                onClick={() => { setOneTimeKeyDialog(null); setCopiedKey(false); setCopiedClientId(false); }}
                className="rounded-xl bg-[#0052D9] px-4 py-2 text-xs font-semibold text-white hover:bg-[#003CAB]"
              >
                {isZh ? '我已妥善保存，关闭' : 'I have saved it, close'}
              </button>
            </div>
          </div>
        </ModalDialog>
      )}

      {/* Delete Confirmation Dialog */}
      {revokeTarget && (
        <ModalDialog label={isZh ? '确认删除客户端' : 'Confirm Delete'} maxWidth="max-w-md">
          <div className="p-5">
            <h3 className="text-sm font-semibold text-slate-900">{isZh ? '确认删除客户端' : 'Confirm Delete'}</h3>
            <p className="mt-2 text-xs leading-relaxed text-slate-600">
              {isZh
                ? `即将删除「${revokeTarget.name}」（${revokeTarget.source_code}）。删除后立即生效，该密钥将无法继续访问任何 Open API。`
                : `Delete "${revokeTarget.name}" (${revokeTarget.source_code})? This takes effect immediately.`}
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <button type="button" onClick={() => setRevokeTarget(null)} className="rounded-xl border border-slate-200 px-3.5 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-50">
                {isZh ? '取消' : 'Cancel'}
              </button>
              <button type="button" disabled={actionClientId === revokeTarget.id} onClick={() => void handleConfirmRevoke()} className="rounded-xl bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50">
                {isZh ? '确认删除' : 'Confirm Delete'}
              </button>
            </div>
          </div>
        </ModalDialog>
      )}
    </div>
  );
};

export default OpenPlatformPage;
