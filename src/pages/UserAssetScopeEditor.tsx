import React, { useEffect, useMemo, useState } from 'react';
import { listSites } from '../api/cmdb';
import { getUserResourceScopes, replaceUserResourceScopes, type UserResourceScope } from '../api/userScopes';
import type { Site } from '../types/cmdb';

type AssetScopeMode = 'all' | 'sites' | 'none' | 'custom';

interface UserAssetScopeEditorProps { userId: string; isZh: boolean;}

const actionsFor = (scope: UserResourceScope): string[] => {
  if (Array.isArray(scope.actions)) return scope.actions.map((action) => String(action).toLowerCase());
  try {
    const parsed = JSON.parse(scope.actions_json || '[]');
    return Array.isArray(parsed) ? parsed.map((action) => String(action).toLowerCase()) : [];
  } catch {
    return [];
  }
};

const grantsAssetView = (scope: UserResourceScope): boolean => {
  const actions = actionsFor(scope);
  return actions.includes('*') || actions.includes('view') || actions.includes('read');
};

const assetViewRows = (scopes: UserResourceScope[]): UserResourceScope[] => scopes.filter((scope) => (
  (scope.resource_type === 'asset' || scope.resource_type === '*') && grantsAssetView(scope)
));

const detectMode = (scopes: UserResourceScope[], scopeMode: string): AssetScopeMode => {
  const grants = assetViewRows(scopes);
  if (grants.some((scope) => scope.resource_type === '*')) return 'custom';
  if (grants.some((scope) => scope.scope_type === 'global' || scope.scope_type === 'tenant')) return 'all';
  if (grants.length > 0 && grants.every((scope) => scope.scope_type === 'site')) return 'sites';
  if (grants.length > 0) return 'custom';
  return scopeMode === 'restricted' ? 'none' : 'all';
};

const hasUnsupportedAssetGrant = (scopes: UserResourceScope[]): boolean => assetViewRows(scopes).some((scope) => {
  if (scope.resource_type === '*') return true;
  const actions = actionsFor(scope);
  if (actions.includes('*')) return true;
  if (actions.some((action) => action === 'view' || action === 'read')) {
    return scope.scope_type !== 'site' && scope.scope_type !== 'tenant' && scope.scope_type !== 'global' || actions.some((action) => action !== 'view' && action !== 'read');
  }
  return false;
});

const viewActions = new Set(['view', 'read']);

function replaceAssetViewScopes(
  scopes: UserResourceScope[],
  mode: Exclude<AssetScopeMode, 'custom'>,
  selectedSiteIds: string[],
  tenantId: string,
): UserResourceScope[] {
  const otherResources = scopes.filter((scope) => scope.resource_type !== 'asset');
  const assetByScope = new Map<string, UserResourceScope>();
  for (const scope of scopes.filter((item) => item.resource_type === 'asset')) {
    const remainingActions = actionsFor(scope).filter((action) => !viewActions.has(action));
    if (remainingActions.length === 0) continue;
    const key = `${scope.scope_type}\u0000${scope.scope_id}`;
    const previous = assetByScope.get(key);
    assetByScope.set(key, { ...scope, actions: [...new Set([...(previous?.actions || []), ...remainingActions])], });
  }
  const desiredScopes: UserResourceScope[] = [];
  if (mode === 'all') {
    desiredScopes.push({ resource_type: 'asset', scope_type: 'tenant', scope_id: tenantId, actions: ['view'] });
  } else if (mode === 'sites') {
    for (const siteId of selectedSiteIds) {
      desiredScopes.push({ resource_type: 'asset', scope_type: 'site', scope_id: siteId, actions: ['view'] });
    }
  }
  for (const scope of desiredScopes) {
    const key = `${scope.scope_type}\u0000${scope.scope_id}`;
    const previous = assetByScope.get(key);
    assetByScope.set(key, { ...previous, ...scope, actions: [...new Set([...(previous?.actions || []), 'view'])], });
  }
  return [...otherResources, ...assetByScope.values()];
}

const UserAssetScopeEditor: React.FC<UserAssetScopeEditorProps> = ({ userId, isZh }) => {
  const [scopes, setScopes] = useState<UserResourceScope[]>([]);
  const [sites, setSites] = useState<Site[]>([]);
  const [tenantId, setTenantId] = useState('');
  const [mode, setMode] = useState<AssetScopeMode>('none');
  const [selectedSiteIds, setSelectedSiteIds] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError('');
    setSaved(false);
    Promise.all([getUserResourceScopes(userId), listSites()])
      .then(([scopeResponse, siteRows]) => {
        if (!active) return;
        const rows = scopeResponse.items || [];
        setScopes(rows);
        setTenantId(scopeResponse.target?.tenant_id || '');
        setSites(siteRows || []);
        setMode(detectMode(rows, scopeResponse.target?.scope_mode || 'legacy'));
        setSelectedSiteIds(rows .filter((scope) => scope.resource_type === 'asset' && scope.scope_type === 'site' && grantsAssetView(scope)) .map((scope) => scope.scope_id));
      })
      .catch((loadError) => {
        if (!active) return;
        setError(loadError instanceof Error ? loadError.message : (isZh ? '读取站点授权失败' : 'Failed to load site scopes'));
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [userId, isZh]);
  const relevantSites = useMemo(() => ( tenantId ? sites.filter((site) => site.tenant_id === tenantId) : sites ), [sites, tenantId]);
  const unsupported = hasUnsupportedAssetGrant(scopes) || mode === 'custom';
  const save = async () => {
    if (unsupported) return;
    if (mode === 'all' && !tenantId) {
      setError(isZh ? '该账号没有所属租户，无法安全授予全部站点范围。' : 'This account has no tenant; all-site access cannot be assigned safely.');
      return;
    }
    if (mode === 'sites' && selectedSiteIds.length === 0) {
      setError(isZh ? '请至少选择一个站点，或选择“不开放资产查看”。' : 'Select at least one site or choose “No asset access”.');
      return;
    }
    setSaving(true);
    setError('');
    setSaved(false);
    try {
      const nextScopes = replaceAssetViewScopes(scopes, mode, selectedSiteIds, tenantId);
      const savedScopes = await replaceUserResourceScopes(userId, nextScopes);
      setScopes(savedScopes);
      setMode(detectMode(savedScopes, 'restricted'));
      setSelectedSiteIds(savedScopes .filter((scope) => scope.resource_type === 'asset' && scope.scope_type === 'site' && grantsAssetView(scope)) .map((scope) => scope.scope_id));
      setSaved(true);
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : (isZh ? '保存站点授权失败' : 'Failed to save site scopes'));
    } finally {
      setSaving(false);
    }
  };
  const toggleSite = (siteId: string, checked: boolean) => {
    setSelectedSiteIds((current) => checked ? [...new Set([...current, siteId])] : current.filter((id) => id !== siteId));
    setSaved(false);
  };
  return (
    <fieldset className="rounded-xl border border-black/10 bg-slate-50/60 p-3 sm:p-4">
      <legend className="px-1 text-xs font-semibold text-black/60">{isZh ? '资产与 Copilot 设备范围' : 'Asset and Copilot device scope'}</legend>
      <p className="mb-3 text-[11px] text-black/50">
        {isZh ? '此设置限制该账号可查看的资产和 Copilot 可查询的设备；其他资源授权保持不变。' : 'This limits visible assets and devices available to Copilot. Other resource scopes are preserved.'}
      </p>
      {loading ? (
        <p className="text-xs text-black/45">{isZh ? '正在读取授权…' : 'Loading scopes…'}</p>
      ) : unsupported ? (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          {isZh ? '该账号包含通配或设备组资产授权。为避免缩小站点设置时意外扩大或丢失权限，请在完整资源范围管理中调整。' : 'This account has wildcard or device-group asset grants. Edit its full resource scopes to avoid changing access unexpectedly.'}
        </div>
      ) : (
        <>
          <div className="space-y-2">
            <label className="flex min-h-[40px] cursor-pointer items-center gap-2.5 text-xs text-black/75 sm:min-h-0 sm:items-start sm:gap-2">
              <input type="radio" name={`asset-scope-${userId}`} checked={mode === 'all'} onChange={() => { setMode('all'); setSaved(false); }} />
              <span>{isZh ? '全部所属租户站点' : 'All sites in the user’s tenant'}</span>
            </label>
            <label className="flex min-h-[40px] cursor-pointer items-center gap-2.5 text-xs text-black/75 sm:min-h-0 sm:items-start sm:gap-2">
              <input type="radio" name={`asset-scope-${userId}`} checked={mode === 'sites'} onChange={() => { setMode('sites'); setSaved(false); }} />
              <span>{isZh ? '限定到指定站点' : 'Limit to selected sites'}</span>
            </label>
            {mode === 'sites' && (
              <div className="ml-0 max-h-44 space-y-1 overflow-y-auto rounded-lg border border-black/10 bg-white p-2 sm:ml-6 sm:max-h-36">
                {relevantSites.length === 0 ? (
                  <p className="px-2 py-1 text-xs text-black/40">{isZh ? '没有可授权的站点' : 'No sites available'}</p>
                ) : relevantSites.map((site) => (
                  <label key={site.id} className="flex min-h-[40px] cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-xs hover:bg-black/[0.03] sm:min-h-0">
                    <input type="checkbox" checked={selectedSiteIds.includes(site.id)} onChange={(event) => toggleSite(site.id, event.target.checked)} />
                    <span className="min-w-0 break-words">{site.site_name}</span>
                    <span className="ml-auto shrink-0 break-all text-[10px] text-black/40">{site.site_code}</span>
                  </label>
                ))}
              </div>
            )}
            <label className="flex min-h-[40px] cursor-pointer items-center gap-2.5 text-xs text-black/75 sm:min-h-0 sm:items-start sm:gap-2">
              <input type="radio" name={`asset-scope-${userId}`} checked={mode === 'none'} onChange={() => { setMode('none'); setSaved(false); }} />
              <span>{isZh ? '不开放资产查看' : 'No asset access'}</span>
            </label>
          </div>
          {error && <p role="alert" className="mt-3 text-xs text-red-600">{error}</p>}
          {saved && <p role="status" className="mt-3 text-xs text-emerald-700">{isZh ? '资产范围已保存' : 'Asset scope saved'}</p>}
          <div className="mt-3 flex justify-end">
            <button
              type="button"
              onClick={() => void save()}
              disabled={saving || loading || unsupported}
              className="min-h-[40px] w-full rounded-lg bg-slate-900 px-3 py-2 text-xs font-medium text-white transition hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-45 sm:min-h-0 sm:w-auto"
            >
              {saving ? (isZh ? '保存中…' : 'Saving…') : (isZh ? '保存资产范围' : 'Save asset scope')}
            </button>
          </div>
        </>
      )}
    </fieldset>
  );
};

export default UserAssetScopeEditor;

