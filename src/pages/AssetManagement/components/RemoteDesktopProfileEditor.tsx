import React, { useEffect, useRef, useState } from 'react';
import { AlertCircle, Loader2, Monitor, Plus, Save, ShieldCheck, Trash2 } from 'lucide-react';
import { ApiError } from '../../../api/http';
import {
  createRemoteDesktopProfile,
  deleteRemoteDesktopProfile,
  listRemoteDesktopProfiles,
  updateRemoteDesktopProfile,
  type RemoteDesktopProfileInput,
} from '../../../api/pamRemoteDesktop';
import type { RemoteDesktopProfile, RemoteDesktopProtocol, RemoteDesktopSecurityMode } from '../types';

interface CredentialOption {
  id: string;
  name?: string;
  credential_name?: string;
  account_role?: string;
}

interface RemoteDesktopProfileEditorProps {
  assetId: string;
  credentials: CredentialOption[];
  language: string;
  managementIp?: string;
}

interface ProfileDraft {
  key: string;
  id?: string;
  protocol: RemoteDesktopProtocol;
  profile_name: string;
  target_host: string;
  port: string;
  enabled: boolean;
  normal_credential_id: string;
  admin_credential_id: string;
  rdp_domain: string;
  rdp_security_mode: RemoteDesktopSecurityMode;
  rdp_cert_fingerprint: string;
}

function defaultDraft(protocol: RemoteDesktopProtocol, key: string): ProfileDraft {
  return {
    key,
    protocol,
    profile_name: protocol === 'rdp' ? 'RDP' : 'VNC',
    target_host: '',
    port: protocol === 'rdp' ? '3389' : '5900',
    enabled: true,
    normal_credential_id: '',
    admin_credential_id: '',
    rdp_domain: '',
    rdp_security_mode: 'nla',
    rdp_cert_fingerprint: '',
  };
}

function toDraft(profile: RemoteDesktopProfile): ProfileDraft {
  const key = String(profile.id || `${profile.protocol}-${profile.profile_name}`);
  return {
    ...defaultDraft(profile.protocol, key),
    id: profile.id,
    profile_name: profile.profile_name || profile.protocol.toUpperCase(),
    target_host: profile.target_host || '',
    port: String(profile.port || (profile.protocol === 'rdp' ? 3389 : 5900)),
    enabled: profile.enabled !== false,
    normal_credential_id: profile.normal_credential_id || '',
    admin_credential_id: profile.admin_credential_id || '',
    rdp_domain: profile.rdp_domain || '',
    rdp_security_mode: profile.rdp_security_mode || 'nla',
    rdp_cert_fingerprint: profile.rdp_cert_fingerprint || '',
  };
}

function toInput(draft: ProfileDraft): RemoteDesktopProfileInput {
  return {
    protocol: draft.protocol,
    profile_name: draft.profile_name.trim(),
    target_host: draft.target_host.trim(),
    port: Number(draft.port),
    enabled: draft.enabled,
    normal_credential_id: draft.normal_credential_id || null,
    admin_credential_id: draft.admin_credential_id || null,
    ...(draft.protocol === 'rdp' ? {
      rdp_domain: draft.rdp_domain.trim(),
      rdp_security_mode: draft.rdp_security_mode,
      rdp_cert_fingerprint: draft.rdp_cert_fingerprint.trim().toUpperCase(),
    } : {}),
  };
}

function getErrorStatus(error: unknown): number | null {
  return error instanceof ApiError ? error.status : null;
}

function getErrorMessage(error: unknown, isZh: boolean): string {
  if (error instanceof ApiError && error.status === 403) return isZh ? '你没有权限读取或修改远程桌面配置。' : 'You do not have permission to view or edit remote desktop profiles.';
  if (error instanceof ApiError && error.status === 401) return isZh ? '登录状态已失效，请重新登录后重试。' : 'Your session has expired. Sign in again and retry.';
  return error instanceof Error ? error.message : (isZh ? '远程桌面配置请求失败。' : 'Remote desktop profile request failed.');
}

export default function RemoteDesktopProfileEditor({ assetId, credentials, language, managementIp }: RemoteDesktopProfileEditorProps) {
  const isZh = language === 'zh';
  const tempId = useRef(0);
  const [drafts, setDrafts] = useState<ProfileDraft[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [retryCount, setRetryCount] = useState(0);
  const [saving, setSaving] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState<Record<string, boolean>>({});

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setLoading(true);
    setLoadError(null);
    const loadProfiles = async () => {
      try {
        const profiles = await listRemoteDesktopProfiles(assetId, controller.signal);
        if (active) setDrafts(profiles.filter(profile => profile.protocol === 'rdp' || profile.protocol === 'vnc').map(toDraft));
      } catch (error: unknown) {
        if (active && !(error instanceof DOMException && error.name === 'AbortError')) setLoadError(error);
      } finally {
        if (active) setLoading(false);
      }
    };
    void loadProfiles();
    return () => {
      active = false;
      controller.abort();
    };
  }, [assetId, retryCount]);

  const permissionDenied = getErrorStatus(loadError) === 401 || getErrorStatus(loadError) === 403;
  const updateDraft = (key: string, patch: Partial<ProfileDraft>) => {
    setDrafts(current => current.map(item => item.key === key ? { ...item, ...patch } : item));
    setErrors(current => ({ ...current, [key]: '' }));
    setSaved(current => ({ ...current, [key]: false }));
  };

  const addProfile = (protocol: RemoteDesktopProtocol) => {
    const key = `new-${protocol}-${++tempId.current}`;
    setDrafts(current => [...current, { ...defaultDraft(protocol, key), profile_name: `${protocol.toUpperCase()} ${current.filter(item => item.protocol === protocol).length + 1}` }]);
  };

  const saveProfile = async (draft: ProfileDraft) => {
    const port = Number(draft.port);
    if (!draft.profile_name.trim()) {
      setErrors(current => ({ ...current, [draft.key]: isZh ? '请填写配置名称。' : 'Enter a profile name.' }));
      return;
    }
    if (!Number.isInteger(port) || port < 1 || port > 65535) {
      setErrors(current => ({ ...current, [draft.key]: isZh ? '端口必须是 1 到 65535 之间的整数。' : 'Port must be an integer from 1 to 65535.' }));
      return;
    }
    const fingerprint = draft.rdp_cert_fingerprint.trim();
    if (draft.protocol === 'rdp' && fingerprint && !/^[0-9A-Fa-f]{64}$/.test(fingerprint)) {
      setErrors(current => ({ ...current, [draft.key]: isZh ? 'RDP 证书指纹必须是 64 位十六进制 SHA-256 值。' : 'RDP certificate fingerprint must be a 64-character hexadecimal SHA-256 value.' }));
      return;
    }

    setSaving(draft.key);
    setErrors(current => ({ ...current, [draft.key]: '' }));
    setSaved(current => ({ ...current, [draft.key]: false }));
    try {
      const input = toInput({ ...draft, port: String(port) });
      const profile = draft.id
        ? await updateRemoteDesktopProfile(assetId, draft.id, input)
        : await createRemoteDesktopProfile(assetId, input);
      const nextDraft = toDraft(profile);
      setDrafts(current => current.map(item => item.key === draft.key ? nextDraft : item));
      setSaved(current => ({ ...current, [nextDraft.key]: true }));
    } catch (error) {
      setErrors(current => ({ ...current, [draft.key]: getErrorMessage(error, isZh) }));
    } finally {
      setSaving(null);
    }
  };

  const removeProfile = async (draft: ProfileDraft) => {
    if (!draft.id) {
      setDrafts(current => current.filter(item => item.key !== draft.key));
      setErrors(current => { const next = { ...current }; delete next[draft.key]; return next; });
      return;
    }
    setDeleting(draft.key);
    setErrors(current => ({ ...current, [draft.key]: '' }));
    try {
      await deleteRemoteDesktopProfile(assetId, draft.id);
      setDrafts(current => current.filter(item => item.key !== draft.key));
    } catch (error) {
      setErrors(current => ({ ...current, [draft.key]: getErrorMessage(error, isZh) }));
    } finally {
      setDeleting(null);
    }
  };

  const updateCredential = (draft: ProfileDraft, level: 'normal' | 'admin', value: string) => {
    updateDraft(draft.key, level === 'normal' ? { normal_credential_id: value } : { admin_credential_id: value });
  };
  const credentialLabel = (credential: CredentialOption) => credential.name || credential.credential_name || credential.id;

  const renderCredentialSelect = (draft: ProfileDraft, level: 'normal' | 'admin', index: number) => {
    const label = level === 'normal' ? (isZh ? '普通凭据' : 'Normal credential') : (isZh ? '管理员凭据' : 'Administrator credential');
    const value = level === 'normal' ? draft.normal_credential_id : draft.admin_credential_id;
    return (
      <label className="block min-w-0">
        <span className="mb-1 block text-[10px] font-medium text-slate-500">{label}</span>
        <select aria-label={`${draft.protocol.toUpperCase()} ${label} ${index + 1}`} value={value} onChange={event => updateCredential(draft, level, event.target.value)} disabled={loading || permissionDenied || saving === draft.key || deleting === draft.key} className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-700 outline-none focus:border-cyan-400 disabled:bg-slate-50">
          <option value="">{isZh ? '继承资产对应凭据' : 'Inherit asset credential'}</option>
          {credentials.map(credential => <option key={credential.id} value={credential.id}>{credentialLabel(credential)}</option>)}
        </select>
      </label>
    );
  };

  const renderProfile = (draft: ProfileDraft, index: number) => {
    const protocol = draft.protocol;
    const busy = saving === draft.key || deleting === draft.key;
    return (
      <section key={draft.key} aria-label={`${protocol.toUpperCase()} profile ${index + 1}`} className="rounded-xl border border-slate-200 bg-white p-3.5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2">
            <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${protocol === 'rdp' ? 'bg-violet-50 text-violet-600' : 'bg-blue-50 text-blue-600'}`}><Monitor size={15} /></span>
            <div className="min-w-0">
              <h4 className="truncate text-xs font-bold text-slate-800">{draft.profile_name || protocol.toUpperCase()} <span className="text-slate-400">· {protocol.toUpperCase()}</span></h4>
              <p className="text-[10px] text-slate-400">{draft.id ? (isZh ? '已保存入口' : 'Saved entry') : (isZh ? '尚未保存' : 'Unsaved entry')}</p>
            </div>
          </div>
          <label className="inline-flex items-center gap-2 text-[10px] font-semibold text-slate-600">
            <input type="checkbox" checked={draft.enabled} onChange={event => updateDraft(draft.key, { enabled: event.target.checked })} disabled={loading || permissionDenied || busy} className="rounded border-slate-300 text-cyan-600 focus:ring-cyan-500" />
            {isZh ? '启用入口' : 'Enable entry'}
          </label>
        </div>

        <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="block min-w-0">
            <span className="mb-1 block text-[10px] font-medium text-slate-500">{isZh ? '配置名称' : 'Profile name'}</span>
            <input aria-label={`${protocol.toUpperCase()} profile name ${index + 1}`} value={draft.profile_name} onChange={event => updateDraft(draft.key, { profile_name: event.target.value })} disabled={loading || permissionDenied || busy} maxLength={120} className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-700 outline-none focus:border-cyan-400 disabled:bg-slate-50" />
          </label>
          <label className="block min-w-0">
            <span className="mb-1 block text-[10px] font-medium text-slate-500">{isZh ? '目标主机（选填）' : 'Target host (optional)'}</span>
            <input aria-label={`${protocol.toUpperCase()} target host ${index + 1}`} value={draft.target_host} onChange={event => updateDraft(draft.key, { target_host: event.target.value })} disabled={loading || permissionDenied || busy} maxLength={255} placeholder={managementIp || (isZh ? '留空使用管理 IP' : 'Use management IP')} autoComplete="off" spellCheck={false} className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-700 outline-none focus:border-cyan-400 disabled:bg-slate-50" />
          </label>
          <label className="block min-w-0">
            <span className="mb-1 block text-[10px] font-medium text-slate-500">{isZh ? '目标端口' : 'Target port'}</span>
            <input aria-label={`${protocol.toUpperCase()} target port ${index + 1}`} type="number" min={1} max={65535} step={1} value={draft.port} onChange={event => updateDraft(draft.key, { port: event.target.value })} disabled={loading || permissionDenied || busy} className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-700 outline-none focus:border-cyan-400 disabled:bg-slate-50" />
          </label>
          {renderCredentialSelect(draft, 'normal', index)}
          {renderCredentialSelect(draft, 'admin', index)}
          {protocol === 'rdp' && (
            <>
              <label className="block min-w-0">
                <span className="mb-1 block text-[10px] font-medium text-slate-500">{isZh ? 'Windows 域（可选）' : 'Windows domain (optional)'}</span>
                <input value={draft.rdp_domain} onChange={event => updateDraft(draft.key, { rdp_domain: event.target.value })} disabled={loading || permissionDenied || busy} maxLength={120} className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-700 outline-none focus:border-cyan-400 disabled:bg-slate-50" />
              </label>
              <label className="block min-w-0">
                <span className="mb-1 block text-[10px] font-medium text-slate-500">{isZh ? '安全协商' : 'Security negotiation'}</span>
                <select value={draft.rdp_security_mode} onChange={event => updateDraft(draft.key, { rdp_security_mode: event.target.value as RemoteDesktopSecurityMode })} disabled={loading || permissionDenied || busy} className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-700 outline-none focus:border-cyan-400 disabled:bg-slate-50">
                  <option value="nla">NLA</option><option value="tls">TLS</option><option value="rdp">RDP</option><option value="any">{isZh ? '自动协商' : 'Any'}</option>
                </select>
              </label>
              <label className="block min-w-0 sm:col-span-2">
                <span className="mb-1 block text-[10px] font-medium text-slate-500">{isZh ? 'RDP 证书 SHA-256 指纹（可选）' : 'RDP certificate SHA-256 fingerprint (optional)'}</span>
                <input value={draft.rdp_cert_fingerprint} onChange={event => updateDraft(draft.key, { rdp_cert_fingerprint: event.target.value })} disabled={loading || permissionDenied || busy} maxLength={64} autoComplete="off" spellCheck={false} className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 font-mono text-xs text-slate-700 outline-none focus:border-cyan-400 disabled:bg-slate-50" />
                <span className="mt-1 block text-[10px] leading-4 text-slate-400">{isZh ? '填写 64 位十六进制 SHA-256。设置后仅接受匹配证书；留空时仍执行系统证书校验，不会忽略证书错误。' : 'Enter 64 hexadecimal SHA-256 characters. When set, only a matching certificate is accepted; blank keeps system certificate validation enabled.'}</span>
              </label>
            </>
          )}
        </div>
        {protocol === 'vnc' && <p className="mt-2 text-[10px] leading-4 text-slate-400">{isZh ? 'VNC 凭据可以只包含密码；不要求用户名。' : 'VNC credentials may contain only a password; a username is not required.'}</p>}
        {errors[draft.key] && <p role="alert" className="mt-2 flex items-start gap-1.5 text-[10px] text-rose-600"><AlertCircle size={13} className="mt-0.5 shrink-0" />{errors[draft.key]}</p>}
        {saved[draft.key] && <p role="status" className="mt-2 flex items-center gap-1.5 text-[10px] text-emerald-700"><ShieldCheck size={13} />{isZh ? '远程桌面入口已保存。' : 'Remote desktop entry saved.'}</p>}
        {deleting === draft.key && <p role="status" className="mt-2 text-[10px] text-slate-400">{isZh ? '正在删除入口…' : 'Removing entry…'}</p>}
        <div className="mt-3 flex justify-end gap-2">
          {draft.id && <button type="button" onClick={() => void removeProfile(draft)} disabled={loading || permissionDenied || busy} aria-label={isZh ? `删除 ${draft.profile_name}` : `Remove ${draft.profile_name}`} className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 px-3 py-2 text-[10px] font-bold text-rose-700 hover:bg-rose-50 disabled:opacity-50"><Trash2 size={13} />{isZh ? '删除' : 'Remove'}</button>}
          {!draft.id && <button type="button" onClick={() => void removeProfile(draft)} disabled={busy} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-2 text-[10px] font-bold text-slate-600 hover:bg-slate-50 disabled:opacity-50"><Trash2 size={13} />{isZh ? '移除' : 'Discard'}</button>}
          <button type="button" onClick={() => void saveProfile(draft)} disabled={loading || permissionDenied || busy} className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-700 px-3 py-2 text-[10px] font-bold text-white transition hover:bg-cyan-600 disabled:cursor-not-allowed disabled:opacity-50">
            {saving === draft.key ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />}{saving === draft.key ? (isZh ? '保存中…' : 'Saving…') : (isZh ? '保存入口' : 'Save entry')}
          </button>
        </div>
      </section>
    );
  };

  return (
    <section className="col-span-2 rounded-xl border border-violet-100 bg-violet-50/35 p-3.5" aria-labelledby="remote-desktop-profile-editor-title">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-2">
          <Monitor size={15} className="mt-0.5 shrink-0 text-violet-600" />
          <div>
            <h3 id="remote-desktop-profile-editor-title" className="text-[11px] font-bold text-slate-800">{isZh ? 'RDP / VNC 远程桌面入口' : 'RDP / VNC remote desktop entries'}</h3>
            <p className="mt-0.5 text-[10px] leading-4 text-slate-500">{isZh ? '同一资产可配置多个 RDP 或 VNC 入口；主机、端口和凭据引用保存在服务器。密码不会显示在表单中。' : 'An asset can have multiple RDP or VNC entries. Hosts, ports, and credential references stay on the server; passwords are never displayed.'}</p>
          </div>
        </div>
        <div className="flex shrink-0 gap-1.5">
          <button type="button" onClick={() => addProfile('rdp')} disabled={loading || permissionDenied} className="inline-flex min-h-8 items-center gap-1 rounded-lg border border-violet-200 bg-white px-2.5 text-[10px] font-bold text-violet-800 hover:bg-violet-50 disabled:opacity-50"><Plus size={12} />RDP</button>
          <button type="button" onClick={() => addProfile('vnc')} disabled={loading || permissionDenied} className="inline-flex min-h-8 items-center gap-1 rounded-lg border border-blue-200 bg-white px-2.5 text-[10px] font-bold text-blue-800 hover:bg-blue-50 disabled:opacity-50"><Plus size={12} />VNC</button>
        </div>
      </div>

      {loading && <div role="status" className="flex items-center gap-2 rounded-lg bg-white px-3 py-3 text-xs text-slate-500"><Loader2 size={14} className="animate-spin text-cyan-600" />{isZh ? '正在加载远程桌面入口…' : 'Loading remote desktop entries…'}</div>}
      {!loading && loadError && (
        <div role="alert" className={`rounded-lg border px-3 py-3 text-xs ${permissionDenied ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-rose-200 bg-rose-50 text-rose-700'}`}>
          <div className="flex items-start gap-2"><AlertCircle size={15} className="mt-0.5 shrink-0" /><p>{getErrorMessage(loadError, isZh)}</p></div>
          {!permissionDenied && <button type="button" onClick={() => setRetryCount(count => count + 1)} className="ml-6 mt-2 font-bold underline underline-offset-2">{isZh ? '重试' : 'Retry'}</button>}
        </div>
      )}
      {!loading && !loadError && drafts.length === 0 && <p className="rounded-lg border border-dashed border-violet-200 bg-white/70 px-3 py-4 text-center text-xs text-slate-500">{isZh ? '尚无 RDP / VNC 入口。可按需要添加一个或多个。' : 'No RDP or VNC entries yet. Add one or more as needed.'}</p>}
      {!loading && !loadError && drafts.length > 0 && <div className="space-y-3">{drafts.map(renderProfile)}</div>}
    </section>
  );
}
