import React, { useEffect, useRef, useState } from 'react';
import { AlertCircle, Loader2, Plus, Save, ShieldCheck, Trash2 } from 'lucide-react';
import { ApiError } from '../../../api/http';
import {
  createSshAccessProfile,
  deleteSshAccessProfile,
  listSshAccessProfiles,
  updateSshAccessProfile,
  type SshAccessProfile,
  type SshAccessProfileInput,
} from '../../../api/pamSsh';

interface SshProfileDraft {
  key: string;
  id?: string;
  profile_name: string;
  target_host: string;
  port: string;
  enabled: boolean;
}

interface SshProfileEditorProps {
  assetId: string;
  language: string;
}

const toDraft = (profile: SshAccessProfile): SshProfileDraft => ({
  key: profile.id,
  id: profile.id,
  profile_name: profile.profile_name || 'SSH',
  target_host: profile.target_host || '',
  port: String(profile.port || 22),
  enabled: profile.enabled !== false,
});

function errorMessage(error: unknown, isZh: boolean): string {
  if (error instanceof ApiError && error.status === 401) return isZh ? '登录状态已失效，请重新登录后重试。' : 'Your session has expired. Sign in again and retry.';
  if (error instanceof ApiError && error.status === 403) return isZh ? '你没有权限读取或修改 SSH 入口。' : 'You do not have permission to view or edit SSH entries.';
  return error instanceof Error ? error.message : (isZh ? 'SSH 入口请求失败。' : 'SSH profile request failed.');
}

export default function SshProfileEditor({ assetId, language }: SshProfileEditorProps) {
  const isZh = language === 'zh';
  const tempId = useRef(0);
  const [drafts, setDrafts] = useState<SshProfileDraft[]>([]);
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
    listSshAccessProfiles(assetId, controller.signal)
      .then(profiles => {
        if (active) setDrafts(profiles.map(toDraft));
      })
      .catch((error: unknown) => {
        if (active && !(error instanceof DOMException && error.name === 'AbortError')) setLoadError(error);
      })
      .finally(() => { if (active) setLoading(false); });
    return () => {
      active = false;
      controller.abort();
    };
  }, [assetId, retryCount]);

  const permissionDenied = loadError instanceof ApiError && (loadError.status === 401 || loadError.status === 403);
  const updateDraft = (key: string, patch: Partial<SshProfileDraft>) => {
    setDrafts(current => current.map(item => item.key === key ? { ...item, ...patch } : item));
    setErrors(current => ({ ...current, [key]: '' }));
    setSaved(current => ({ ...current, [key]: false }));
  };

  const addProfile = () => {
    const key = `new-${++tempId.current}`;
      setDrafts(current => [...current, { key, profile_name: isZh ? '备用 SSH' : 'Additional SSH', target_host: '', port: '2222', enabled: true }]);
  };

  const saveProfile = async (draft: SshProfileDraft) => {
    const port = Number(draft.port);
    if (!draft.profile_name.trim()) {
      setErrors(current => ({ ...current, [draft.key]: isZh ? '请填写入口名称。' : 'Enter an entry name.' }));
      return;
    }
    if (!Number.isInteger(port) || port < 1 || port > 65535) {
      setErrors(current => ({ ...current, [draft.key]: isZh ? '端口必须是 1 到 65535 之间的整数。' : 'Port must be an integer from 1 to 65535.' }));
      return;
    }

    const input: SshAccessProfileInput = { profile_name: draft.profile_name.trim(), target_host: draft.target_host.trim(), port, enabled: draft.enabled };
    setSaving(draft.key);
    setErrors(current => ({ ...current, [draft.key]: '' }));
    setSaved(current => ({ ...current, [draft.key]: false }));
    try {
      const profile = draft.id
        ? await updateSshAccessProfile(assetId, draft.id, input)
        : await createSshAccessProfile(assetId, input);
      const nextDraft = toDraft(profile);
      setDrafts(current => current.map(item => item.key === draft.key ? nextDraft : item));
      setSaved(current => ({ ...current, [nextDraft.key]: true }));
    } catch (error) {
      setErrors(current => ({ ...current, [draft.key]: errorMessage(error, isZh) }));
    } finally {
      setSaving(null);
    }
  };

  const removeProfile = async (draft: SshProfileDraft) => {
    if (!draft.id) {
      setDrafts(current => current.filter(item => item.key !== draft.key));
      setErrors(current => { const next = { ...current }; delete next[draft.key]; return next; });
      return;
    }
    setDeleting(draft.key);
    setErrors(current => ({ ...current, [draft.key]: '' }));
    try {
      await deleteSshAccessProfile(assetId, draft.id);
      setDrafts(current => current.filter(item => item.key !== draft.key));
    } catch (error) {
      setErrors(current => ({ ...current, [draft.key]: errorMessage(error, isZh) }));
    } finally {
      setDeleting(null);
    }
  };

  return (
    <section className="col-span-2 rounded-xl border border-cyan-100 bg-cyan-50/35 p-3.5" aria-labelledby="ssh-profile-editor-title">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-2">
          <ShieldCheck size={15} className="mt-0.5 shrink-0 text-cyan-700" />
          <div>
            <h3 id="ssh-profile-editor-title" className="text-[11px] font-bold text-slate-800">{isZh ? '附加 SSH 入口' : 'Additional SSH entries'}</h3>
            <p className="mt-0.5 text-[10px] leading-4 text-slate-500">
              {isZh
                ? `目标主机可单独指定；留空时沿用主 SSH 目标（设备 IP 优先，其次资产管理 IP）。主 SSH 仍使用主通道端口。`
                : 'Set a target host per entry, or leave it blank to follow the primary SSH target (device IP first, then asset management IP). Primary SSH keeps using the primary channel port.'}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={addProfile}
          disabled={loading || permissionDenied || Boolean(loadError)}
          className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-cyan-200 bg-white px-2.5 text-[10px] font-bold text-cyan-800 hover:bg-cyan-50 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Plus size={13} />{isZh ? '添加 SSH 入口' : 'Add SSH entry'}
        </button>
      </div>

      {loading && <div role="status" className="flex items-center gap-2 rounded-lg bg-white px-3 py-2.5 text-xs text-slate-500"><Loader2 size={14} className="animate-spin text-cyan-600" />{isZh ? '正在加载 SSH 入口…' : 'Loading SSH entries…'}</div>}
      {!loading && loadError && (
        <div role="alert" className={`rounded-lg border px-3 py-2.5 text-xs ${permissionDenied ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-rose-200 bg-rose-50 text-rose-700'}`}>
          <div className="flex items-start gap-2"><AlertCircle size={14} className="mt-0.5 shrink-0" />{errorMessage(loadError, isZh)}</div>
          {!permissionDenied && <button type="button" onClick={() => setRetryCount(count => count + 1)} className="ml-5 mt-1 font-bold underline underline-offset-2">{isZh ? '重试' : 'Retry'}</button>}
        </div>
      )}
      {!loading && !loadError && drafts.length === 0 && <p className="rounded-lg border border-dashed border-cyan-200 bg-white/70 px-3 py-3 text-xs text-slate-500">{isZh ? '没有附加 SSH 入口。主 SSH 仍使用资产的管理 IP 和主通道端口。' : 'No additional SSH entries. Primary SSH continues to use the asset management IP and primary channel port.'}</p>}
      {!loading && !loadError && drafts.length > 0 && (
        <div className="space-y-2">
          {drafts.map(draft => {
            const isSaving = saving === draft.key;
            const isDeleting = deleting === draft.key;
            return (
              <div key={draft.key} className="grid grid-cols-1 items-end gap-2 rounded-lg border border-slate-200 bg-white p-2.5 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.25fr)_7rem_auto_auto]">
                <label className="block min-w-0">
                  <span className="mb-1 block text-[10px] font-medium text-slate-500">{isZh ? '入口名称' : 'Entry name'}</span>
                  <input aria-label={isZh ? 'SSH 入口名称' : 'SSH entry name'} value={draft.profile_name} maxLength={120} onChange={event => updateDraft(draft.key, { profile_name: event.target.value })} disabled={permissionDenied || isSaving || isDeleting} className="h-9 w-full rounded-lg border border-slate-200 px-2.5 text-xs outline-none focus:border-cyan-400 disabled:bg-slate-50" />
                </label>
                <label className="block min-w-0">
                  <span className="mb-1 block text-[10px] font-medium text-slate-500">{isZh ? '目标主机' : 'Target host'}</span>
                  <input aria-label={isZh ? 'SSH 目标主机' : 'SSH target host'} value={draft.target_host} maxLength={255} placeholder={isZh ? '留空使用主 SSH 目标' : 'Use primary SSH target'} onChange={event => updateDraft(draft.key, { target_host: event.target.value })} disabled={permissionDenied || isSaving || isDeleting} className="h-9 w-full rounded-lg border border-slate-200 px-2.5 text-xs outline-none focus:border-cyan-400 disabled:bg-slate-50" />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[10px] font-medium text-slate-500">{isZh ? '端口' : 'Port'}</span>
                  <input aria-label={isZh ? 'SSH 端口' : 'SSH port'} type="number" min={1} max={65535} step={1} value={draft.port} onChange={event => updateDraft(draft.key, { port: event.target.value })} disabled={permissionDenied || isSaving || isDeleting} className="h-9 w-full rounded-lg border border-slate-200 px-2.5 text-xs outline-none focus:border-cyan-400 disabled:bg-slate-50" />
                </label>
                <label className="flex h-9 items-center gap-2 px-1 text-[10px] font-semibold text-slate-600">
                  <input type="checkbox" checked={draft.enabled} onChange={event => updateDraft(draft.key, { enabled: event.target.checked })} disabled={permissionDenied || isSaving || isDeleting} className="rounded border-slate-300 text-cyan-600 focus:ring-cyan-500" />
                  {isZh ? '启用' : 'Enabled'}
                </label>
                <div className="flex justify-end gap-1.5">
                  {draft.id && <button type="button" onClick={() => void removeProfile(draft)} disabled={permissionDenied || isSaving || isDeleting} aria-label={isZh ? `删除 ${draft.profile_name}` : `Remove ${draft.profile_name}`} className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-rose-200 text-rose-600 hover:bg-rose-50 disabled:opacity-50"><Trash2 size={14} /></button>}
                  {!draft.id && <button type="button" onClick={() => void removeProfile(draft)} disabled={isSaving} aria-label={isZh ? '取消新 SSH 入口' : 'Cancel new SSH entry'} className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 text-slate-500 hover:bg-slate-50 disabled:opacity-50"><Trash2 size={14} /></button>}
                  <button type="button" onClick={() => void saveProfile(draft)} disabled={permissionDenied || isSaving || isDeleting} className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-cyan-700 px-3 text-[10px] font-bold text-white hover:bg-cyan-600 disabled:cursor-not-allowed disabled:opacity-50">
                    {isSaving ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />}{isSaving ? (isZh ? '保存中' : 'Saving') : (isZh ? '保存' : 'Save')}
                  </button>
                </div>
                {errors[draft.key] && <p role="alert" className="flex items-start gap-1.5 text-[10px] text-rose-600 sm:col-span-5"><AlertCircle size={12} className="mt-0.5 shrink-0" />{errors[draft.key]}</p>}
                {saved[draft.key] && <p role="status" className="flex items-center gap-1.5 text-[10px] text-emerald-700 sm:col-span-5"><ShieldCheck size={12} />{isZh ? '入口已保存。' : 'Entry saved.'}</p>}
                {isDeleting && <span className="text-[10px] text-slate-400 sm:col-span-5">{isZh ? '正在删除…' : 'Removing…'}</span>}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
