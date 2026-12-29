import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Building2,
  Cable,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Eye,
  FileKey2,
  KeyRound,
  Layers,
  Lock,
  RefreshCw,
  Server,
  ShieldCheck,
  Sparkles,
  Upload,
} from 'lucide-react';
import {
  setSharedLicenseData,
  refreshSystemInfoBroadcast,
  resolveEffectiveState,
  useSystem,
  type SystemLicenseInfo,
} from '../hooks/useSystem';
import {
  BASE_MODULE_LIST,
  PAID_MODULE_LIST,
  formatLicenseErrorMessage,
} from '../domain/licenseModules';

interface LicenseManagementPageProps {
  language: string;
  currentUser?: { role?: string; username?: string } | null;
}

interface LicensePreviewData {
  valid: boolean;
  error_code?: string | null;
  error_message?: string | null;
  policy_version?: number;
  license_id?: string | null;
  customer?: string | null;
  edition?: string | null;
  expire_at?: string | null;
  deployment_id?: string | null;
  issue_seq?: number | null;
  purchased_modules?: string[];
  current_modules?: string[];
  added_modules?: string[];
  removed_modules?: string[];
  default_enabled_modules?: string[];
  default_pending_modules?: string[];
  quotas?: Record<string, number | null>;
  current_quotas?: Record<string, number | null>;
  warnings?: string[];
  mfa_required?: boolean;
}

const formatIsoDate = (iso?: string | null): string => {
  if (!iso) return '-';
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
};

const formatQuotaValue = (val: number | null | undefined, isZh: boolean): string => {
  if (val === null || val === undefined) return isZh ? '不限' : 'Unlimited';
  return String(val);
};

const formatLicenseActionError = (code: string, message: string, isZh: boolean): string => {
  switch (code) {
    case 'REAUTH_REQUIRED':
      return isZh
        ? '请输入当前管理员登录密码完成重新身份验证。'
        : 'Enter the current Administrator password to re-authenticate.';
    case 'LICENSE_AUDIT_UNAVAILABLE':
      return isZh
        ? '授权审计日志写入失败，变更已回滚，请检查数据库状态后重试。'
        : 'License audit log write failed; the change was rolled back.';
    default:
      return formatLicenseErrorMessage(code, message, isZh);
  }
};

const MODULE_LABEL_BY_KEY: Record<string, { zh: string; en: string }> = Object.fromEntries(
  [...BASE_MODULE_LIST, ...PAID_MODULE_LIST].map((m) => [m.key, { zh: m.zh, en: m.en }]),
);

const moduleLabel = (key: string, isZh: boolean): string => {
  const entry = MODULE_LABEL_BY_KEY[key.toLowerCase()];
  if (!entry) return key;
  return isZh ? entry.zh : entry.en;
};

const LicenseManagementPage: React.FC<LicenseManagementPageProps> = ({ language, currentUser }) => {
  const isZh = language === 'zh';
  const isAdmin = (currentUser?.role || '') === 'Administrator';
  const { systemInfo, fetchSystemInfo } = useSystem();

  const [liveLicense, setLiveLicense] = useState<SystemLicenseInfo | null>(
    () => systemInfo?.license ?? null,
  );
  const [refreshing, setRefreshing] = useState(false);
  const [copiedMid, setCopiedMid] = useState(false);
  const [licenseInput, setLicenseInput] = useState('');
  const [dragging, setDragging] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [previewData, setPreviewData] = useState<LicensePreviewData | null>(null);
  const [selectedEnableModules, setSelectedEnableModules] = useState<string[]>(['cmdb']);
  const [currentPassword, setCurrentPassword] = useState('');
  const [authModalMode, setAuthModalMode] = useState<'activate' | 'modules' | null>(null);
  const [authModalError, setAuthModalError] = useState('');
  const [draftModules, setDraftModules] = useState<string[] | null>(null);
  const [activating, setActivating] = useState(false);
  const [applyingModules, setApplyingModules] = useState(false);
  const [showUnpurchased, setShowUnpurchased] = useState(false);
  const [workspaceTab, setWorkspaceTab] = useState<'modules' | 'import'>('modules');
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const loadLiveLicense = async () => {
    setRefreshing(true);
    try {
      const token = localStorage.getItem('netops_token') || '';
      const resp = await fetch('/api/system/license', {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (resp.ok) {
        const body = await resp.json();
        if (body?.data) {
          setLiveLicense(body.data);
          setSharedLicenseData(body.data);
          return;
        }
      }
      const info = await fetchSystemInfo(true);
      if (info?.license) setLiveLicense(info.license);
    } catch {
      if (systemInfo?.license) setLiveLicense(systemInfo.license);
    } finally {
      setRefreshing(false);
    }
  };

  useEffect(() => {
    void loadLiveLicense();
  }, []);

  const lic = liveLicense || systemInfo?.license;
  const tier = lic?.tier || (lic?.trial_active ? 'trial' : lic?.valid ? 'commercial' : 'free');
  const activeModules = new Set((lic?.modules || []).map((m) => m.toLowerCase()));
  const purchasedModules = new Set((lic?.purchased_modules || []).map((m) => m.toLowerCase()));
  const hasAll = activeModules.has('*') || activeModules.has('all');
  const isV2Active = lic?.policy_version === 2 && lic?.valid;
  const isModuleUnlocked = (key: string) => hasAll || activeModules.has(key);
  const allModuleMeta = [
    ...BASE_MODULE_LIST.map((m) => ({ ...m, group: 'base' as const })),
    ...PAID_MODULE_LIST.map((m) => ({ ...m, group: 'paid' as const })),
  ];
  const coreModule = allModuleMeta.find((m) => m.key === 'cmdb')!;
  const optionalModuleMeta = allModuleMeta.filter((m) => m.key !== 'cmdb');
  const purchasedOptionalModules = isV2Active
    ? optionalModuleMeta.filter((m) => purchasedModules.has(m.key))
    : optionalModuleMeta;
  const unpurchasedOptionalModules = isV2Active
    ? optionalModuleMeta.filter((m) => !purchasedModules.has(m.key))
    : [];
  const effectiveOptionalEnabled = new Set(
    draftModules !== null
      ? draftModules.map((k) => k.toLowerCase())
      : purchasedOptionalModules.filter((m) => isModuleUnlocked(m.key)).map((m) => m.key),
  );
  const pendingEnableKeys = isV2Active
    ? purchasedOptionalModules.filter((m) => !isModuleUnlocked(m.key) && effectiveOptionalEnabled.has(m.key)).map((m) => m.key)
    : [];
  const pendingDisableKeys = isV2Active
    ? purchasedOptionalModules.filter((m) => isModuleUnlocked(m.key) && !effectiveOptionalEnabled.has(m.key)).map((m) => m.key)
    : [];
  const hasDraftChanges = pendingEnableKeys.length > 0 || pendingDisableKeys.length > 0;
  const enabledTotalCount = (isV2Active ? (isModuleUnlocked('cmdb') ? 1 : 0) : 1)
    + purchasedOptionalModules.filter((m) => isModuleUnlocked(m.key)).length;
  const purchasedTotalCount = (isV2Active ? (purchasedModules.has('cmdb') ? 1 : 0) : 1)
    + purchasedOptionalModules.length;
  const disabledTotalCount = Math.max(0, purchasedTotalCount - enabledTotalCount);
  const unlockedPaidCount = PAID_MODULE_LIST.filter((m) => isModuleUnlocked(m.key)).length;

  const handleCopyMachineId = async () => {
    const mid = lic?.machine_id || '';
    if (!mid) return;
    let copied = false;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(mid);
        copied = true;
      }
    } catch {
      copied = false;
    }
    if (!copied) {
      try {
        const ta = document.createElement('textarea');
        ta.value = mid;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        copied = document.execCommand('copy');
        document.body.removeChild(ta);
      } catch {
        copied = false;
      }
    }
    if (copied) {
      setCopiedMid(true);
      setTimeout(() => setCopiedMid(false), 1800);
    } else {
      setFeedback({
        type: 'err',
        text: isZh ? '当前浏览器阻止了自动复制，请直接选中机器码按 Ctrl+C 复制。' : 'Clipboard blocked; please select the Machine ID and press Ctrl+C.',
      });
    }
  };

  const extractApiError = (body: any, fallbackMsg: string): { code: string; msg: string } => {
    const detail = body?.detail;
    const errObj = body?.error;
    const code = String(
      (typeof detail === 'object' ? detail?.code : '')
      || (typeof errObj === 'object' ? errObj?.code : '')
      || '',
    );
    const msg = String(
      (typeof detail === 'object' ? detail?.message : detail)
      || (typeof errObj === 'object' ? errObj?.message : '')
      || body?.message
      || fallbackMsg,
    );
    return { code, msg };
  };

  const handlePreview = async (overrideContent?: string) => {
    const trimmed = (typeof overrideContent === 'string' ? overrideContent : licenseInput).trim();
    if (!trimmed) {
      setFeedback({
        type: 'err',
        text: isZh ? '请先上传 .lic 授权文件或粘贴完整授权文本。' : 'Upload or paste a signed .lic document first.',
      });
      return;
    }
    setPreviewing(true);
    setFeedback(null);
    try {
      const token = localStorage.getItem('netops_token') || '';
      const resp = await fetch('/api/system/license/preview', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ license_content: trimmed }),
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const { code, msg } = extractApiError(body, isZh ? '预览校验失败。' : 'Preview validation failed.');
        setPreviewData(null);
        setFeedback({ type: 'err', text: formatLicenseActionError(code, msg, isZh) });
        return;
      }
      const data = (body?.data ?? body) as LicensePreviewData;
      setPreviewData(data);
      if (data?.valid) {
        const defaults = Array.isArray(data.default_enabled_modules)
          ? data.default_enabled_modules.map((m) => String(m).toLowerCase())
          : ['cmdb'];
        const nextSet = new Set(defaults);
        nextSet.add('cmdb');
        setSelectedEnableModules(Array.from(nextSet));
      } else {
        setFeedback({
          type: 'err',
          text: formatLicenseActionError(data?.error_code || '', data?.error_message || '', isZh),
        });
      }
    } catch {
      setPreviewData(null);
      setFeedback({
        type: 'err',
        text: isZh ? '网络异常，无法预览授权变更。' : 'Network error during license preview.',
      });
    } finally {
      setPreviewing(false);
    }
  };

  const readSelectedFile = (file: File) => {
    const reader = new FileReader();
    reader.onload = () => {
      const content = String(reader.result || '');
      setLicenseInput(content);
      setPreviewData(null);
      setFeedback(null);
      if (isAdmin && content.trim()) {
        void handlePreview(content);
      }
    };
    reader.readAsText(file, 'utf-8');
  };

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (file) readSelectedFile(file);
    event.target.value = '';
  };

  const handleDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    if (!isAdmin) return;
    const file = event.dataTransfer.files?.[0];
    if (file) readSelectedFile(file);
  };

  const togglePreviewModule = (modKey: string) => {
    const norm = modKey.toLowerCase();
    if (norm === 'cmdb') return;
    setSelectedEnableModules((prev) => (
      prev.includes(norm) ? prev.filter((k) => k !== norm) : [...prev, norm]
    ));
  };

  const toggleDraftModule = (modKey: string) => {
    const norm = modKey.toLowerCase();
    if (!isAdmin || !isV2Active || norm === 'cmdb' || !purchasedModules.has(norm)) return;
    setFeedback(null);
    const next = new Set(effectiveOptionalEnabled);
    if (next.has(norm)) next.delete(norm);
    else next.add(norm);
    setDraftModules(Array.from(next));
  };

  const openPasswordModal = (mode: 'activate' | 'modules') => {
    setAuthModalError('');
    setCurrentPassword('');
    setAuthModalMode(mode);
  };

  const closePasswordModal = () => {
    if (activating || applyingModules) return;
    setAuthModalMode(null);
    setAuthModalError('');
    setCurrentPassword('');
  };

  const handleActivate = async () => {
    const trimmed = licenseInput.trim();
    if (!trimmed) {
      setFeedback({
        type: 'err',
        text: isZh ? '请先上传 .lic 授权文件或粘贴完整授权文本。' : 'Upload or paste a signed .lic document first.',
      });
      setAuthModalMode(null);
      return;
    }
    if (!currentPassword.trim()) {
      setAuthModalError(isZh ? '请输入管理员登录密码。' : 'Enter the current Administrator password.');
      return;
    }
    setActivating(true);
    setAuthModalError('');
    setFeedback(null);
    try {
      const token = localStorage.getItem('netops_token') || '';
      const payload: Record<string, unknown> = {
        license_content: trimmed,
        current_password: currentPassword,
      };
      if (previewData?.valid && previewData.policy_version === 2) {
        payload.enable_modules = Array.from(new Set(['cmdb', ...selectedEnableModules]));
      }
      const resp = await fetch('/api/system/license/activate', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify(payload),
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const { code, msg } = extractApiError(body, isZh ? '激活失败。' : 'Activation failed.');
        const text = formatLicenseActionError(code, msg, isZh);
        if (code === 'REAUTH_REQUIRED') {
          setAuthModalError(text);
        } else {
          setAuthModalMode(null);
          setFeedback({ type: 'err', text });
        }
        return;
      }
      if (body?.data) {
        setLiveLicense(body.data);
        setSharedLicenseData(body.data, { broadcast: true });
      }
      await refreshSystemInfoBroadcast();
      setLicenseInput('');
      setPreviewData(null);
      setDraftModules(null);
      setCurrentPassword('');
      setAuthModalMode(null);
      setFeedback({
        type: 'ok',
        text: isZh ? '商业授权验签通过，已按你的勾选即时生效。' : 'License verified and activated with selected modules.',
      });
    } catch {
      setAuthModalError(isZh ? '网络异常，激活请求失败。' : 'Network error during license activation.');
    } finally {
      setActivating(false);
    }
  };

  const handleApplyModuleChanges = async () => {
    const queue: Array<{ key: string; enabled: boolean }> = [
      ...pendingEnableKeys.map((key) => ({ key, enabled: true })),
      ...pendingDisableKeys.map((key) => ({ key, enabled: false })),
    ];
    if (queue.length === 0) {
      setAuthModalMode(null);
      return;
    }
    if (!currentPassword.trim()) {
      setAuthModalError(isZh ? '请输入管理员登录密码。' : 'Enter the current Administrator password.');
      return;
    }
    setApplyingModules(true);
    setAuthModalError('');
    setFeedback(null);
    const token = localStorage.getItem('netops_token') || '';
    const succeeded: Array<{ key: string; enabled: boolean }> = [];
    let latestLicense: SystemLicenseInfo | null = null;
    try {
      for (const item of queue) {
        const resp = await fetch('/api/system/license/modules', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            ...(token ? { Authorization: `Bearer ${token}` } : {}),
          },
          body: JSON.stringify({
            module: item.key,
            enabled: item.enabled,
            current_password: currentPassword,
          }),
        });
        const body = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          const { code, msg } = extractApiError(body, isZh ? '模块开关更新失败。' : 'Failed to toggle module state.');
          const text = formatLicenseActionError(code, msg, isZh);
          if (succeeded.length > 0 && latestLicense) {
            setLiveLicense(latestLicense);
            setSharedLicenseData(latestLicense, { broadcast: true });
            await refreshSystemInfoBroadcast();
          }
          if (code === 'REAUTH_REQUIRED' && succeeded.length === 0) {
            setAuthModalError(text);
          } else {
            setAuthModalMode(null);
            setFeedback({
              type: 'err',
              text: succeeded.length > 0
                ? (isZh ? `已更新 ${succeeded.length} 项，但「${moduleLabel(item.key, true)}」失败：${text}` : `Updated ${succeeded.length}, failed on ${moduleLabel(item.key, false)}: ${text}`)
                : text,
            });
          }
          return;
        }
        if (body?.data) latestLicense = body.data;
        succeeded.push(item);
      }
      if (latestLicense) {
        setLiveLicense(latestLicense);
        setSharedLicenseData(latestLicense, { broadcast: true });
      }
      await refreshSystemInfoBroadcast();
      setDraftModules(null);
      setCurrentPassword('');
      setAuthModalMode(null);
      const enNames = succeeded.filter((s) => s.enabled).map((s) => moduleLabel(s.key, isZh));
      const disNames = succeeded.filter((s) => !s.enabled).map((s) => moduleLabel(s.key, isZh));
      const parts: string[] = [];
      if (enNames.length) parts.push(isZh ? `已启用：${enNames.join('、')}` : `Enabled: ${enNames.join(', ')}`);
      if (disNames.length) parts.push(isZh ? `已停用：${disNames.join('、')}` : `Paused: ${disNames.join(', ')}`);
      setFeedback({ type: 'ok', text: parts.join('；') || (isZh ? '模块状态已更新。' : 'Module state updated.') });
    } catch {
      if (succeeded.length > 0 && latestLicense) {
        setLiveLicense(latestLicense);
        setSharedLicenseData(latestLicense, { broadcast: true });
        await refreshSystemInfoBroadcast();
      }
      setAuthModalError(isZh ? '网络异常，请检查状态后重试。' : 'Network error; please retry.');
    } finally {
      setApplyingModules(false);
    }
  };

  const usageError = Boolean(lic?.usage_error || systemInfo?.usage_error);
  const effectiveState = resolveEffectiveState(lic);
  const quotaCards = [
    {
      label: isZh ? '纳管设备' : 'Managed Devices',
      current: usageError || lic?.device_current == null ? null : lic.device_current,
      limit: lic?.device_limit ?? null,
      unit: isZh ? '台' : '',
    },
    {
      label: isZh ? '站点数量' : 'Sites',
      current: usageError || lic?.site_current == null ? null : lic.site_current,
      limit: lic?.site_limit ?? null,
      unit: isZh ? '个' : '',
    },
    {
      label: isZh ? '机柜数量' : 'Racks',
      current: usageError || lic?.rack_current == null ? null : lic.rack_current,
      limit: lic?.rack_limit ?? null,
      unit: isZh ? '台' : '',
    },
    {
      label: isZh ? 'ODF 配线架' : 'ODF Frames',
      current: usageError || lic?.odf_frame_current == null ? null : lic.odf_frame_current,
      limit: lic?.odf_frame_limit ?? null,
      unit: isZh ? '架' : '',
    },
  ];

  const previewAddedSet = new Set((previewData?.added_modules || []).map((m) => m.toLowerCase()));
  const previewPendingSet = new Set((previewData?.default_pending_modules || []).map((m) => m.toLowerCase()));
  const quotaKeys: Array<{ key: string; zh: string; en: string }> = [
    { key: 'max_devices', zh: '设备上限', en: 'Max Devices' },
    { key: 'max_sites', zh: '站点上限', en: 'Max Sites' },
    { key: 'max_racks', zh: '机柜上限', en: 'Max Racks' },
    { key: 'max_odf_frames', zh: 'ODF 上限', en: 'Max ODF Frames' },
  ];

  return (
    <div className="h-full overflow-y-auto bg-[var(--app-bg)] px-3 pt-4 pb-[calc(1rem+var(--safe-bottom))] sm:px-5 sm:pb-4">
      <div className="w-full space-y-4">
        {/* Compact Header */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-600/10 text-blue-600 dark:bg-blue-500/20 dark:text-blue-300">
              <ShieldCheck size={17} />
            </span>
            <h1 className="text-base font-bold tracking-tight text-[var(--text-primary)]">
              {isZh ? '系统授权管理' : 'License Management'}
            </h1>
          </div>
          <button
            type="button"
            onClick={() => void loadLiveLicense()}
            disabled={refreshing}
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border border-[var(--header-border)] bg-[var(--card-bg)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] transition-colors hover:bg-[var(--app-hover-bg)] disabled:opacity-50 sm:min-h-0"
          >
            <RefreshCw size={13} className={refreshing ? 'animate-spin' : ''} />
            {isZh ? '刷新状态' : 'Refresh'}
          </button>
        </div>

        {/* Summary Row: Refined Certificate Hero Card + Sleek Machine Fingerprint Card */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          {/* Left: Current Authorization Status */}
          <div
            className={`relative overflow-hidden lg:col-span-7 rounded-2xl border p-5 shadow-xs ${
              tier === 'commercial'
                ? 'border-emerald-200/80 bg-gradient-to-br from-emerald-50/70 via-[var(--card-bg)] to-teal-50/40 dark:border-emerald-500/25 dark:from-emerald-950/30 dark:via-[var(--card-bg)] dark:to-teal-950/20'
                : tier === 'trial'
                  ? 'border-sky-200/80 bg-gradient-to-br from-sky-50/70 via-[var(--card-bg)] to-blue-50/40 dark:border-sky-500/25 dark:from-sky-950/30 dark:via-[var(--card-bg)] dark:to-blue-950/20'
                  : 'border-amber-200/80 bg-gradient-to-br from-amber-50/70 via-[var(--card-bg)] to-orange-50/30 dark:border-amber-500/25 dark:from-amber-950/30 dark:via-[var(--card-bg)] dark:to-orange-950/20'
            }`}
          >
            <ShieldCheck
              size={110}
              aria-hidden="true"
              className={`pointer-events-none absolute -right-4 -top-4 opacity-[0.06] ${
                tier === 'commercial' ? 'text-emerald-600' : tier === 'trial' ? 'text-sky-600' : 'text-amber-600'
              }`}
            />
            <div className="relative flex items-start justify-between gap-4">
              <div className="min-w-0 space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-bold shadow-2xs ${
                      tier === 'commercial'
                        ? 'bg-emerald-600 text-white'
                        : tier === 'trial'
                          ? 'bg-sky-600 text-white'
                          : 'bg-amber-500 text-white'
                    }`}
                  >
                    {tier === 'commercial' ? (
                      <CheckCircle2 size={12} />
                    ) : tier === 'trial' ? (
                      <Sparkles size={12} />
                    ) : (
                      <AlertTriangle size={12} />
                    )}
                    {tier === 'commercial'
                      ? isZh ? '商业授权生效中' : 'Commercial Active'
                      : tier === 'trial'
                        ? isZh ? '30 天全功能免费试用' : '30-Day Free Trial'
                        : isZh ? '基础免费版 · 高级已锁定' : 'Basic (Free) · Paid Locked'}
                  </span>
                  {lic?.license_id && (
                    <span className="break-all rounded-md border border-[var(--header-border)] bg-[var(--card-bg)]/80 px-2 py-0.5 font-mono text-[11px] text-[var(--muted-text)]">
                      {lic.license_id}
                    </span>
                  )}
                </div>
                <div className="truncate text-xl font-bold tracking-tight text-[var(--text-primary)]">
                  {tier === 'commercial'
                    ? lic?.company || lic?.customer_id || 'Enterprise Customer'
                    : tier === 'trial'
                      ? isZh ? '初次部署 30 天全功能免费体验' : 'Initial 30-Day Full-Feature Trial'
                      : isZh ? '基础免费版 (Basic)' : 'Basic Free Edition'}
                </div>
                <p className="text-xs text-[var(--muted-text)]">
                  {tier === 'commercial'
                    ? isZh
                      ? `${lic?.edition || 'Enterprise'} · 已解锁 ${unlockedPaidCount}/${PAID_MODULE_LIST.length} 个高级模块`
                      : `Edition: ${lic?.edition || 'Enterprise'} · ${unlockedPaidCount}/${PAID_MODULE_LIST.length} paid modules unlocked`
                    : tier === 'trial'
                      ? isZh
                        ? `全部 ${PAID_MODULE_LIST.length} 大高级模块开放体验；到期降级为基础免费版（限 50 台设备）。`
                        : `All ${PAID_MODULE_LIST.length} paid modules open during trial; degrades to Basic (50 devices) after expiry.`
                      : formatLicenseErrorMessage(lic?.error_code, lic?.error, isZh)}
                </p>
              </div>
              <div
                className={`shrink-0 rounded-2xl border px-4 py-2.5 text-center backdrop-blur-xs ${
                  tier === 'commercial'
                    ? 'border-emerald-200/80 bg-white/80 dark:border-emerald-500/30 dark:bg-emerald-500/10'
                    : tier === 'trial'
                      ? 'border-sky-200/80 bg-white/80 dark:border-sky-500/30 dark:bg-sky-500/10'
                      : 'border-amber-200/80 bg-white/80 dark:border-amber-500/30 dark:bg-amber-500/10'
                }`}
              >
                <div className="text-[10px] font-medium text-[var(--muted-text)]">
                  {tier === 'free' ? (isZh ? '设备上限' : 'Free Cap') : isZh ? '剩余有效期' : 'Remaining'}
                </div>
                <div
                  className={`mt-0.5 text-2xl font-extrabold tabular-nums tracking-tight ${
                    tier === 'commercial'
                      ? 'text-emerald-700 dark:text-emerald-300'
                      : tier === 'trial'
                        ? 'text-sky-700 dark:text-sky-300'
                        : 'text-amber-700 dark:text-amber-300'
                  }`}
                >
                  {tier === 'free' ? `${lic?.device_limit ?? 50}` : `${lic?.days_remaining ?? 0}`}
                  <span className="ml-0.5 text-xs font-semibold opacity-75">
                    {tier === 'free' ? (isZh ? '台' : 'devs') : (isZh ? '天' : 'd')}
                  </span>
                </div>
              </div>
            </div>

            <div className="relative mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
              <div className="rounded-xl border border-[var(--header-border)]/70 bg-[var(--card-bg)]/80 px-3 py-2">
                <div className="text-[10px] text-[var(--muted-text)]">{isZh ? '版本等级' : 'Edition'}</div>
                <div className="mt-0.5 text-xs font-bold text-[var(--text-primary)]">{lic?.edition || 'Basic'}</div>
              </div>
              <div className="rounded-xl border border-[var(--header-border)]/70 bg-[var(--card-bg)]/80 px-3 py-2">
                <div className="text-[10px] text-[var(--muted-text)]">
                  {tier === 'trial' ? (isZh ? '试用开始' : 'Trial Start') : isZh ? '签发时间' : 'Issued'}
                </div>
                <div className="mt-0.5 font-mono text-[11px] font-medium text-[var(--text-primary)]">
                  {formatIsoDate(tier === 'trial' ? lic?.trial_started_at : lic?.issued_at)}
                </div>
              </div>
              <div className="rounded-xl border border-[var(--header-border)]/70 bg-[var(--card-bg)]/80 px-3 py-2">
                <div className="text-[10px] text-[var(--muted-text)]">
                  {tier === 'trial' ? (isZh ? '试用截止' : 'Trial Ends') : isZh ? '到期时间' : 'Expires'}
                </div>
                <div className="mt-0.5 font-mono text-[11px] font-medium text-[var(--text-primary)]">
                  {formatIsoDate(tier === 'trial' ? lic?.trial_expires_at || lic?.expire_at : lic?.expire_at)}
                </div>
              </div>
              <div className="rounded-xl border border-[var(--header-border)]/70 bg-[var(--card-bg)]/80 px-3 py-2">
                <div className="flex items-center justify-between gap-1 text-[10px] text-[var(--muted-text)]">
                  <span>{isZh ? '系统版本' : 'Version'}</span>
                  {(effectiveState || typeof lic?.policy_revision === 'number') && (
                    <span className="font-mono text-[9px] opacity-80">
                      {effectiveState && <span data-testid="license-effective-state">{effectiveState}</span>}
                      {effectiveState && typeof lic?.policy_revision === 'number' ? ' · ' : ''}
                      {typeof lic?.policy_revision === 'number' && <span data-testid="license-policy-revision">rev {lic.policy_revision}</span>}
                    </span>
                  )}
                </div>
                <div className="mt-0.5 font-mono text-[11px] font-semibold text-[var(--text-primary)]">
                  v{lic?.current_version || systemInfo?.version || '-'}
                  {lic?.max_version ? ` / ≤v${lic.max_version}` : ''}
                </div>
              </div>
            </div>
          </div>

          {/* Right: Sleek Host Machine Fingerprint Card */}
          <div className="lg:col-span-5 flex flex-col justify-between rounded-2xl border border-[var(--header-border)] bg-[var(--card-bg)] p-5 shadow-xs">
            <div className="space-y-3.5">
              <div className="flex items-center gap-2.5">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-300">
                  <KeyRound size={15} />
                </span>
                <div>
                  <h2 className="text-sm font-bold text-[var(--text-primary)]">
                    {isZh ? '本机唯一机器码' : 'Unique Host Machine ID'}
                  </h2>
                  <p className="text-[11px] text-[var(--muted-text)]">
                    {isZh ? '签发离线商业证书 (.lic) 时绑定此硬件指纹' : 'Bind offline .lic files to this fingerprint'}
                  </p>
                </div>
              </div>

              <div className="rounded-xl border border-slate-800/10 bg-slate-900 px-4 py-3 dark:border-white/10">
                <code className="block break-all font-mono text-[13px] font-semibold tracking-wider text-emerald-300 select-all">
                  {lic?.machine_id || 'NXM-...'}
                </code>
              </div>

              <button
                type="button"
                onClick={handleCopyMachineId}
                className={`inline-flex min-h-[38px] w-full items-center justify-center gap-1.5 rounded-xl border px-3.5 py-2 text-xs font-semibold transition-all sm:min-h-0 ${
                  copiedMid
                    ? 'border-emerald-300 bg-emerald-50 text-emerald-700 dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300'
                    : 'border-blue-200 bg-blue-50/70 text-blue-700 hover:border-blue-400 hover:bg-blue-100/70 dark:border-blue-500/30 dark:bg-blue-500/10 dark:text-blue-300'
                }`}
              >
                {copiedMid ? <Check size={14} /> : <Copy size={14} />}
                {copiedMid
                  ? isZh ? '已复制本机机器码' : 'Machine ID Copied'
                  : isZh ? '一键复制本机机器码' : 'Copy Machine ID'}
              </button>
            </div>

            {isAdmin && (lic?.deployment_id || (lic?.issue_seq != null && lic.issue_seq > 0)) && (
              <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--header-border)] pt-2.5 font-mono text-[10px] text-[var(--muted-text)]">
                <span className="break-all">{isZh ? '部署标识: ' : 'Deployment: '}<strong className="select-all text-[var(--text-primary)]">{lic?.deployment_id || '-'}</strong></span>
                <span>{isZh ? '序号: ' : 'seq: '}<strong className="text-[var(--text-primary)]">#{lic?.issue_seq ?? 0}</strong></span>
              </div>
            )}
          </div>
        </div>

        {/* Elevated Quota KPI Cards with colored icons */}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {quotaCards.map((q, idx) => {
            const isUnavailable = q.current === null;
            const safeCurrent = q.current ?? 0;
            const hasLimit = q.limit !== null;
            const pct = !isUnavailable && hasLimit && q.limit! > 0 ? Math.min(100, Math.round((safeCurrent / q.limit!) * 100)) : 0;
            const isFull = !isUnavailable && hasLimit && safeCurrent >= q.limit!;
            const iconMeta = [
              { Icon: Server, cls: 'bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-300' },
              { Icon: Building2, cls: 'bg-emerald-50 text-emerald-600 dark:bg-emerald-500/15 dark:text-emerald-300' },
              { Icon: Layers, cls: 'bg-violet-50 text-violet-600 dark:bg-violet-500/15 dark:text-violet-300' },
              { Icon: Cable, cls: 'bg-amber-50 text-amber-600 dark:bg-amber-500/15 dark:text-amber-300' },
            ][idx % 4];
            const CardIcon = iconMeta.Icon;
            return (
              <div key={q.label} className="rounded-2xl border border-[var(--header-border)] bg-[var(--card-bg)] p-4 shadow-xs transition-shadow hover:shadow-sm">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-[var(--muted-text)]">{q.label}</span>
                  <span className={`flex h-7 w-7 items-center justify-center rounded-lg ${iconMeta.cls}`}>
                    <CardIcon size={14} />
                  </span>
                </div>
                <div className="mt-2 flex items-baseline justify-between gap-2">
                  <div className="flex items-baseline gap-1.5">
                    <span className={`font-extrabold tabular-nums ${isUnavailable ? 'text-xs text-rose-600 dark:text-rose-400' : 'text-2xl text-[var(--text-primary)]'}`}>
                      {isUnavailable ? (isZh ? '读取失败' : 'Read failed') : safeCurrent}
                    </span>
                    <span className="text-xs text-[var(--muted-text)]">
                      / {hasLimit ? `${q.limit} ${q.unit}` : (isZh ? '不限' : 'Unlimited')}
                    </span>
                  </div>
                  {hasLimit && !isUnavailable && (
                    <span
                      className={`font-mono text-[10px] font-bold ${
                        isFull ? 'text-rose-600' : pct >= 80 ? 'text-amber-600' : 'text-blue-600'
                      }`}
                    >
                      {pct}%
                    </span>
                  )}
                </div>
                {(hasLimit || isUnavailable) && (
                  <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-white/10">
                    <div
                      className={`h-full rounded-full transition-all ${
                        isUnavailable ? 'bg-rose-400/50' : isFull ? 'bg-rose-500' : pct >= 80 ? 'bg-amber-500' : 'bg-blue-600'
                      }`}
                      style={{ width: isUnavailable ? '100%' : `${Math.max(pct, safeCurrent > 0 ? 4 : 0)}%` }}
                    />
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {/* Bottom Workspace Tabs: Module Switches | Offline .lic Import */}
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--header-border)]">
            <div role="tablist" aria-label={isZh ? '授权操作切换' : 'License Workspace'} className="flex items-center gap-1">
              <button
                type="button"
                role="tab"
                aria-selected={workspaceTab === 'modules'}
                onClick={() => setWorkspaceTab('modules')}
                className={`border-b-2 px-4 py-2 text-xs font-bold transition-colors ${
                  workspaceTab === 'modules'
                    ? 'border-blue-600 text-blue-600 dark:text-blue-400'
                    : 'border-transparent text-[var(--muted-text)] hover:text-[var(--text-primary)]'
                }`}
              >
                {isZh ? `模块开关 (${enabledTotalCount}/${purchasedTotalCount})` : `Modules (${enabledTotalCount}/${purchasedTotalCount})`}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={workspaceTab === 'import'}
                onClick={() => setWorkspaceTab('import')}
                className={`border-b-2 px-4 py-2 text-xs font-bold transition-colors ${
                  workspaceTab === 'import'
                    ? 'border-blue-600 text-blue-600 dark:text-blue-400'
                    : 'border-transparent text-[var(--muted-text)] hover:text-[var(--text-primary)]'
                }`}
              >
                {isZh ? '导入 / 续费授权 (.lic)' : 'Import / Renew (.lic)'}
              </button>
            </div>
          </div>

          {workspaceTab === 'modules' && (
          <div className="rounded-2xl border border-[var(--header-border)] bg-[var(--card-bg)] shadow-xs overflow-hidden">
            {/* Fixed-height toolbar: zero layout jump when toggling switches */}
            <div className="sticky top-0 z-10 flex min-h-[60px] flex-wrap items-center justify-between gap-3 border-b border-[var(--header-border)] bg-[var(--card-bg)]/95 px-5 py-3 backdrop-blur-sm">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-sm font-bold text-[var(--text-primary)]">
                    {isZh ? '功能模块开关' : 'Module Switches'}
                  </h3>
                  {hasDraftChanges && (
                    <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-bold text-amber-800 dark:bg-amber-500/20 dark:text-amber-200">
                      {pendingEnableKeys.length > 0 && <span>{isZh ? `待启用 ${pendingEnableKeys.length}` : `+${pendingEnableKeys.length}`}</span>}
                      {pendingEnableKeys.length > 0 && pendingDisableKeys.length > 0 && <span>·</span>}
                      {pendingDisableKeys.length > 0 && <span>{isZh ? `待停用 ${pendingDisableKeys.length}` : `-${pendingDisableKeys.length}`}</span>}
                    </span>
                  )}
                </div>
                <p className="mt-0.5 text-[11px] text-[var(--muted-text)]">
                  {isV2Active
                    ? (isZh
                      ? `当前生效：已启用 ${enabledTotalCount} / ${purchasedTotalCount} · 已停用 ${disabledTotalCount}${unpurchasedOptionalModules.length > 0 ? ` · 未购买 ${unpurchasedOptionalModules.length}` : ''}`
                      : `Active: ${enabledTotalCount} / ${purchasedTotalCount} · Paused ${disabledTotalCount}${unpurchasedOptionalModules.length > 0 ? ` · Locked ${unpurchasedOptionalModules.length}` : ''}`)
                    : (isZh
                      ? `高级模块：已启用 ${unlockedPaidCount} / ${PAID_MODULE_LIST.length}；基础模块默认包含`
                      : `Paid modules: ${unlockedPaidCount} / ${PAID_MODULE_LIST.length} active; base modules included`)}
                </p>
              </div>
              {isAdmin && isV2Active && purchasedOptionalModules.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setDraftModules(purchasedOptionalModules.map((m) => m.key))}
                    className="rounded-lg border border-[var(--header-border)] bg-[var(--app-bg)] px-2.5 py-1.5 text-[11px] font-semibold text-[var(--text-primary)] hover:border-blue-400"
                  >
                    {isZh ? '全部开启' : 'Enable all'}
                  </button>
                  <button
                    type="button"
                    onClick={() => setDraftModules([])}
                    className="rounded-lg border border-[var(--header-border)] bg-[var(--app-bg)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--muted-text)] hover:border-slate-400"
                  >
                    {isZh ? '全部停用' : 'Disable all'}
                  </button>
                  <span className="h-4 w-px bg-[var(--header-border)]" aria-hidden="true" />
                  <button
                    type="button"
                    disabled={!hasDraftChanges}
                    onClick={() => setDraftModules(null)}
                    className="rounded-lg border border-[var(--header-border)] bg-[var(--card-bg)] px-3 py-1.5 text-[11px] font-semibold text-[var(--muted-text)] hover:text-[var(--text-primary)] disabled:opacity-40"
                  >
                    {isZh ? '撤销' : 'Reset'}
                  </button>
                  <button
                    type="button"
                    disabled={!hasDraftChanges}
                    onClick={() => openPasswordModal('modules')}
                    className="rounded-lg bg-blue-600 px-3.5 py-1.5 text-[11px] font-bold text-white shadow-sm transition-colors hover:bg-blue-700 disabled:bg-slate-200 disabled:text-slate-500 disabled:shadow-none dark:disabled:bg-white/10 dark:disabled:text-slate-500"
                  >
                    {hasDraftChanges
                      ? (isZh ? `保存变更 (${pendingEnableKeys.length + pendingDisableKeys.length})` : `Save (${pendingEnableKeys.length + pendingDisableKeys.length})`)
                      : (isZh ? '保存变更' : 'Save')}
                  </button>
                </div>
              )}
            </div>

            {feedback && authModalMode === null && (
              <div
                role="alert"
                className={`mx-5 mt-3 rounded-xl border px-3.5 py-2.5 text-xs font-medium leading-relaxed ${
                  feedback.type === 'ok'
                    ? 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-500/30 dark:bg-emerald-500/15 dark:text-emerald-200'
                    : 'border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-500/30 dark:bg-rose-500/15 dark:text-rose-200'
                }`}
              >
                {feedback.text}
              </div>
            )}

            <div className="grid grid-cols-1 gap-3 p-4 md:grid-cols-2">
              {/* Core required module card */}
              <div className="flex items-center justify-between gap-3 rounded-xl border border-emerald-200/80 bg-emerald-50/35 px-4 py-3 dark:border-emerald-500/25 dark:bg-emerald-500/[0.06]">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-bold text-[var(--text-primary)]">{isZh ? coreModule.zh : coreModule.en}</span>
                    <span className="rounded-md bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300">
                      {isZh ? '核心必开' : 'Required'}
                    </span>
                  </div>
                  <p className="mt-1 truncate text-[11px] text-[var(--muted-text)]" title={isZh ? coreModule.descZh : coreModule.descEn}>
                    {isZh ? coreModule.descZh : coreModule.descEn}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-2.5">
                  <span data-testid="module-badge-cmdb" className="inline-flex items-center gap-1 whitespace-nowrap rounded-full bg-emerald-100 px-2.5 py-0.5 text-[10px] font-bold text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300">
                    <CheckCircle2 size={11} />
                    {isZh ? '已启用' : 'Active'}
                  </span>
                  <span className="inline-flex h-5 w-9 items-center justify-center rounded-full bg-slate-100 text-slate-400 dark:bg-white/10 dark:text-slate-500" title={isZh ? '核心模块不可停用' : 'Core module cannot be paused'}>
                    <Lock size={11} />
                  </span>
                </div>
              </div>

              {/* Optional purchased modules: sleek 2-column card grid */}
              {purchasedOptionalModules.map((mod) => {
                const liveEnabled = isV2Active ? isModuleUnlocked(mod.key) : (mod.group === 'base' || isModuleUnlocked(mod.key));
                const enabledDraft = isV2Active ? effectiveOptionalEnabled.has(mod.key) : liveEnabled;
                const changed = isV2Active && enabledDraft !== liveEnabled;
                const interactive = isAdmin && isV2Active;
                return (
                  <div
                    key={mod.key}
                    className={`flex items-center justify-between gap-3 rounded-xl border px-4 py-3 transition-all ${
                      changed
                        ? (enabledDraft
                          ? 'border-emerald-300 bg-emerald-50/70 dark:border-emerald-500/40 dark:bg-emerald-500/15'
                          : 'border-rose-300 bg-rose-50/60 dark:border-rose-500/40 dark:bg-rose-500/15')
                        : enabledDraft
                          ? 'border-[var(--header-border)] bg-[var(--card-bg)] hover:border-emerald-300/80 hover:shadow-2xs'
                          : 'border-[var(--header-border)] bg-[var(--app-bg)]/50 opacity-85 hover:opacity-100'
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-bold text-[var(--text-primary)]">{isZh ? mod.zh : mod.en}</span>
                        <span
                          className={`rounded-md px-1.5 py-0.5 text-[10px] font-medium ${
                            mod.group === 'base'
                              ? 'bg-slate-100 text-slate-600 dark:bg-white/10 dark:text-slate-300'
                              : 'bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-300'
                          }`}
                        >
                          {mod.group === 'base' ? (isZh ? '基础' : 'Base') : (isZh ? '高级' : 'Enterprise')}
                        </span>
                      </div>
                      <p className="mt-1 truncate text-[11px] text-[var(--muted-text)]" title={isZh ? mod.descZh : mod.descEn}>
                        {isZh ? mod.descZh : mod.descEn}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-2.5">
                      <span
                        data-testid={`module-badge-${mod.key}`}
                        className={`inline-flex whitespace-nowrap rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                          changed
                            ? (enabledDraft
                              ? 'bg-emerald-600 text-white'
                              : 'bg-rose-600 text-white')
                            : liveEnabled
                              ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300'
                              : 'bg-slate-200 text-slate-600 dark:bg-slate-700 dark:text-slate-300'
                        }`}
                      >
                        {changed
                          ? (enabledDraft ? (isZh ? '已停用 → 启用' : 'Paused → Enable') : (isZh ? '已启用 → 停用' : 'Active → Pause'))
                          : liveEnabled
                            ? (isZh ? '已启用' : 'Active')
                            : (isZh ? '已停用' : 'Paused')}
                      </span>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={enabledDraft}
                        aria-label={isZh ? mod.zh : mod.en}
                        disabled={!interactive}
                        onClick={() => toggleDraftModule(mod.key)}
                        className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full p-0.5 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 disabled:cursor-not-allowed disabled:opacity-60 ${
                          enabledDraft
                            ? 'bg-emerald-600'
                            : 'bg-slate-300 dark:bg-slate-600'
                        }`}
                      >
                        <span
                          className={`h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${
                            enabledDraft ? 'translate-x-4' : 'translate-x-0'
                          }`}
                        />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>

            {unpurchasedOptionalModules.length > 0 && (
              <div className="border-t border-[var(--header-border)] bg-[var(--app-bg)]/40 px-5 py-3">
                <button
                  type="button"
                  onClick={() => setShowUnpurchased((prev) => !prev)}
                  className="flex w-full items-center justify-between text-left text-xs font-semibold text-[var(--muted-text)] hover:text-[var(--text-primary)]"
                >
                  <span className="inline-flex items-center gap-1.5">
                    <Lock size={12} />
                    {isZh ? `未购买模块（${unpurchasedOptionalModules.length}）` : `Unpurchased Modules (${unpurchasedOptionalModules.length})`}
                  </span>
                  <span>{showUnpurchased ? (isZh ? '收起' : 'Hide') : (isZh ? '展开' : 'Show')}</span>
                </button>
                {showUnpurchased && (
                  <div className="mt-2.5 divide-y divide-[var(--header-border)] rounded-xl border border-[var(--header-border)] bg-[var(--card-bg)]/70">
                    {unpurchasedOptionalModules.map((mod) => (
                      <div key={mod.key} className="flex items-center justify-between gap-3 px-4 py-2.5 opacity-75">
                        <div className="min-w-0">
                          <div className="text-xs font-semibold text-[var(--text-primary)]">{isZh ? mod.zh : mod.en}</div>
                          <p className="mt-0.5 truncate text-[11px] text-[var(--muted-text)]">{isZh ? mod.descZh : mod.descEn}</p>
                        </div>
                        <span data-testid={`module-badge-${mod.key}`} className="inline-flex shrink-0 items-center gap-1 rounded-full bg-slate-200/80 px-2.5 py-0.5 text-[10px] font-semibold text-slate-600 dark:bg-white/10 dark:text-slate-400">
                          <Lock size={10} />
                          {isZh ? '未购买' : 'Locked'}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
          )}

          {workspaceTab === 'import' && (
          <div className="w-full rounded-2xl border border-[var(--header-border)] bg-[var(--card-bg)] p-5 shadow-xs">
            <div className="flex items-center gap-2.5">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600 dark:bg-indigo-500/15 dark:text-indigo-300">
                <FileKey2 size={17} />
              </span>
              <div>
                <h3 className="text-sm font-bold text-[var(--text-primary)]">
                  {isZh ? '离线导入商业授权 (.lic)' : 'Activate Offline License (.lic)'}
                </h3>
                <p className="text-[11px] text-[var(--muted-text)]">
                  {isAdmin
                    ? isZh ? '上传或粘贴 .lic 后先预览模块与配额变更，确认无误再激活' : 'Upload or paste .lic to preview module & quota diffs before activation'
                    : isZh ? '仅系统管理员（Administrator）可执行授权激活与模块开关' : 'Only Administrators can import licenses or toggle modules'}
                </p>
              </div>
            </div>

            {isAdmin ? (
              <div className="mt-4 space-y-3">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".lic,.json,.txt"
                  onChange={handleFileChange}
                  className="hidden"
                />
                <div
                  onClick={() => fileInputRef.current?.click()}
                  onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={handleDrop}
                  className={`cursor-pointer rounded-xl border-2 border-dashed p-5 text-center transition-colors ${
                    dragging
                      ? 'border-blue-500 bg-blue-50/70 dark:bg-blue-500/10'
                      : 'border-slate-300 bg-[var(--app-bg)]/60 hover:border-blue-400 dark:border-white/15'
                  }`}
                >
                  <Upload size={22} className="mx-auto text-blue-600 dark:text-blue-400" />
                  <div className="mt-2 text-xs font-bold text-[var(--text-primary)]">
                    {isZh ? '点击选择或拖拽 .lic 授权文件到此区域（仅预览）' : 'Click or drop a .lic file here (preview only)'}
                  </div>
                  <div className="mt-0.5 text-[11px] text-[var(--muted-text)]">
                    {isZh ? '支持 .lic / .json 文本证书（不会自动激活）' : 'Supports .lic / .json files (never auto-activates)'}
                  </div>
                </div>

                <div>
                  <label className="mb-1.5 block text-xs font-semibold text-[var(--text-primary)]">
                    {isZh ? '或直接粘贴 .lic 证书内容' : 'Or paste .lic JSON content'}
                  </label>
                  <textarea
                    value={licenseInput}
                    onChange={(e) => {
                      setLicenseInput(e.target.value);
                      if (previewData) setPreviewData(null);
                      if (feedback) setFeedback(null);
                    }}
                    rows={5}
                    placeholder='{"format":"nexora-license-v2","alg":"Ed25519","payload":"...","signature":"..."}'
                    className="w-full rounded-xl border border-[var(--header-border)] bg-[var(--app-bg)] p-3 font-mono text-[11px] text-[var(--text-primary)] placeholder:text-[var(--muted-text)]/60 focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                  />
                </div>

                <button
                  type="button"
                  disabled={previewing || !licenseInput.trim()}
                  onClick={() => void handlePreview()}
                  className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-blue-300 bg-blue-50 px-4 py-2 text-xs font-bold text-blue-700 transition-colors hover:bg-blue-100 disabled:opacity-50 dark:border-blue-500/40 dark:bg-blue-500/15 dark:text-blue-200"
                >
                  <Eye size={14} />
                  {previewing
                    ? isZh ? '正在解析预览...' : 'Previewing...'
                    : isZh ? '预览授权变更' : 'Preview Changes'}
                </button>

                {previewData && previewData.valid && (
                  <div
                    data-testid="license-preview-card"
                    className="space-y-3 rounded-xl border border-indigo-200 bg-indigo-50/50 p-3.5 text-xs dark:border-indigo-500/35 dark:bg-indigo-950/30"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <span className="font-bold text-indigo-900 dark:text-indigo-200">
                        {isZh ? '变更预览' : 'Change Preview'} · v{previewData.policy_version ?? 1}
                      </span>
                      {previewData.license_id && (
                        <span className="rounded bg-white/80 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-indigo-700 dark:bg-white/10 dark:text-indigo-200">
                          {previewData.license_id}
                          {previewData.issue_seq != null ? ` #${previewData.issue_seq}` : ''}
                        </span>
                      )}
                    </div>
                    <div className="grid grid-cols-1 gap-2 text-[11px] text-[var(--muted-text)] sm:grid-cols-2">
                      <div>{isZh ? '客户：' : 'Customer: '}<span className="break-words font-semibold text-[var(--text-primary)]">{previewData.customer || '-'}</span></div>
                      <div>{isZh ? '版本：' : 'Edition: '}<span className="font-semibold text-[var(--text-primary)]">{previewData.edition || '-'}</span></div>
                      <div className="sm:col-span-2">{isZh ? '到期：' : 'Expires: '}<span className="font-mono font-semibold text-[var(--text-primary)]">{formatIsoDate(previewData.expire_at)}</span></div>
                    </div>

                    {Array.isArray(previewData.purchased_modules) && previewData.purchased_modules.length > 0 && (
                      <div className="space-y-1.5 border-t border-indigo-200/70 pt-2 dark:border-indigo-500/20">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="text-[11px] font-semibold text-[var(--text-primary)]">
                            {isZh ? '勾选本次要立即启用的模块（新增模块默认不启用）：' : 'Select modules to enable now (new modules default pending):'}
                          </div>
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => {
                                const all = previewData.purchased_modules!.map((m) => m.toLowerCase());
                                setSelectedEnableModules(Array.from(new Set(['cmdb', ...all])));
                              }}
                              className="rounded border border-indigo-300 bg-white px-2 py-0.5 text-[10px] font-semibold text-indigo-700 hover:bg-indigo-100 dark:border-indigo-500/40 dark:bg-slate-900 dark:text-indigo-200"
                            >
                              {isZh ? '全选' : 'Select all'}
                            </button>
                            <button
                              type="button"
                              onClick={() => setSelectedEnableModules(['cmdb'])}
                              className="rounded border border-[var(--header-border)] bg-white px-2 py-0.5 text-[10px] font-medium text-[var(--muted-text)] hover:bg-slate-100 dark:bg-slate-900"
                            >
                              {isZh ? '取消全选' : 'Clear'}
                            </button>
                          </div>
                        </div>
                        <div className="space-y-1">
                          {previewData.purchased_modules.map((rawKey) => {
                            const key = rawKey.toLowerCase();
                            const locked = key === 'cmdb';
                            const isAdded = previewAddedSet.has(key) || previewPendingSet.has(key);
                            const checked = locked || selectedEnableModules.includes(key);
                            return (
                              <label key={key} className="flex cursor-pointer items-center justify-between gap-2 rounded-lg bg-white/75 px-2.5 py-1.5 text-[11px] dark:bg-slate-900/60">
                                <span className="inline-flex items-center gap-2">
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    disabled={locked}
                                    onChange={() => togglePreviewModule(key)}
                                    className="h-3.5 w-3.5 accent-blue-600"
                                  />
                                  <span className="font-semibold text-[var(--text-primary)]">{moduleLabel(key, isZh)}</span>
                                  <span className="font-mono text-[10px] text-[var(--muted-text)]">({key})</span>
                                </span>
                                {locked ? (
                                  <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-bold text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300">
                                    {isZh ? '基础必选' : 'Required'}
                                  </span>
                                ) : isAdded ? (
                                  <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-800 dark:bg-amber-500/20 dark:text-amber-300">
                                    {isZh ? '新增 · 默认待激活' : 'New · Pending'}
                                  </span>
                                ) : null}
                              </label>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {Array.isArray(previewData.removed_modules) && previewData.removed_modules.length > 0 && (
                      <div className="rounded-lg border border-rose-200 bg-rose-50/70 px-2.5 py-1.5 text-[11px] text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-200">
                        {isZh ? '本次将移除授权模块：' : 'Modules to be removed: '}
                        <span className="font-mono font-semibold">{previewData.removed_modules.join(', ')}</span>
                      </div>
                    )}

                    {previewData.quotas && (
                      <div className="space-y-1 border-t border-indigo-200/70 pt-2 text-[11px] dark:border-indigo-500/20">
                        <div className="font-semibold text-[var(--text-primary)]">{isZh ? '配额变更' : 'Quota Changes'}</div>
                        <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                          {quotaKeys.map(({ key, zh: lblZh, en: lblEn }) => {
                            const nextVal = previewData.quotas?.[key];
                            const curVal = previewData.current_quotas?.[key];
                            if (nextVal === undefined && curVal === undefined) return null;
                            return (
                              <div key={key} className="rounded bg-white/75 px-2 py-1 font-mono text-[10px] dark:bg-slate-900/60">
                                <span className="font-sans text-[var(--muted-text)]">{isZh ? lblZh : lblEn}: </span>
                                {formatQuotaValue(curVal, isZh)} → <strong className="text-[var(--text-primary)]">{formatQuotaValue(nextVal, isZh)}</strong>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {Array.isArray(previewData.warnings) && previewData.warnings.length > 0 && (
                      <ul className="space-y-0.5 rounded-lg border border-amber-200 bg-amber-50/70 px-2.5 py-1.5 text-[11px] text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
                        {previewData.warnings.map((w, i) => <li key={`${w}-${i}`}>• {w}</li>)}
                      </ul>
                    )}
                  </div>
                )}

                <button
                  type="button"
                  disabled={activating || !licenseInput.trim()}
                  onClick={() => openPasswordModal('activate')}
                  className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm transition-colors hover:bg-blue-700 disabled:opacity-50"
                >
                  <ShieldCheck size={15} />
                  {previewData?.valid && previewData.policy_version === 2
                    ? (isZh ? '确认勾选并激活授权' : 'Confirm Selection & Activate')
                    : (isZh ? '确认并激活授权' : 'Confirm & Activate License')}
                </button>

                <div className="flex items-center gap-1.5 pt-1 text-[11px] text-[var(--muted-text)]">
                  <Clock size={12} className="shrink-0" />
                  <span>{isZh ? '上传或粘贴 .lic 并预览勾选后，点击上方按钮弹窗验证密码即可生效。' : 'Upload or paste a .lic file, preview and select modules, then click above to verify password.'}</span>
                </div>
                {feedback && authModalMode === null && (
                  <div
                    role="alert"
                    className={`rounded-xl border px-3.5 py-2.5 text-xs font-medium leading-relaxed ${
                      feedback.type === 'ok'
                        ? 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-500/30 dark:bg-emerald-500/15 dark:text-emerald-200'
                        : 'border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-500/30 dark:bg-rose-500/15 dark:text-rose-200'
                    }`}
                  >
                    {feedback.text}
                  </div>
                )}
              </div>
            ) : (
              <div className="mt-4 rounded-xl border border-[var(--header-border)] bg-[var(--app-bg)] p-4 text-xs text-[var(--muted-text)] leading-relaxed">
                {isZh
                  ? '您当前为非管理员账号，可查看上方本机机器码与模块授权状态。如需导入或续费商业授权，请联系系统管理员（Administrator）登录此页面操作。'
                  : 'You can inspect the host machine ID and active entitlements above. Contact an Administrator to import or renew a license.'}
              </div>
            )}
          </div>
          )}
        </div>
      </div>

      {/* Password Confirmation Modal (shown only after user confirms selection) */}
      {authModalMode !== null && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={isZh ? '管理员密码确认' : 'Administrator Password Confirmation'}
          className="fixed inset-0 z-50 flex items-end justify-center bg-slate-900/50 p-0 backdrop-blur-[1px] sm:items-center sm:p-4"
        >
          <div className="max-h-[92dvh] w-full max-w-full overflow-y-auto space-y-4 rounded-t-2xl border border-[var(--header-border)] bg-[var(--card-bg)] px-5 pt-5 pb-[calc(1.25rem+var(--safe-bottom))] shadow-xl sm:max-w-md sm:rounded-2xl sm:pb-5">
            <div className="space-y-2">
              <h3 className="text-sm font-bold text-[var(--text-primary)]">
                {authModalMode === 'activate'
                  ? (isZh ? '验证管理员密码并激活授权' : 'Verify Password to Activate License')
                  : (isZh ? '验证管理员密码并保存模块变更' : 'Verify Password to Save Module Changes')}
              </h3>
              {authModalMode === 'activate' ? (
                <p className="text-xs text-[var(--muted-text)]">
                  {previewData?.valid && previewData.policy_version === 2
                    ? (isZh
                      ? `本次将立即启用以下 ${Array.from(new Set(['cmdb', ...selectedEnableModules])).length} 个模块：`
                      : `Will enable ${Array.from(new Set(['cmdb', ...selectedEnableModules])).length} module(s):`)
                    : (isZh ? '请输入当前管理员登录密码以完成离线授权激活。' : 'Enter the current Administrator password to activate.')}
                </p>
              ) : (
                <div className="space-y-2 text-[11px]">
                  {pendingEnableKeys.length > 0 && (
                    <div>
                      <div className="mb-1 font-semibold text-emerald-700 dark:text-emerald-300">
                        {isZh ? `将启用（${pendingEnableKeys.length}）：` : `Enable (${pendingEnableKeys.length}):`}
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {pendingEnableKeys.map((k) => (
                          <span key={k} className="rounded-full bg-emerald-100 px-2 py-0.5 font-semibold text-emerald-800 dark:bg-emerald-500/20 dark:text-emerald-200">
                            {moduleLabel(k, isZh)}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  {pendingDisableKeys.length > 0 && (
                    <div>
                      <div className="mb-1 font-semibold text-rose-700 dark:text-rose-300">
                        {isZh ? `将停用（${pendingDisableKeys.length}）：` : `Pause (${pendingDisableKeys.length}):`}
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {pendingDisableKeys.map((k) => (
                          <span key={k} className="rounded-full bg-rose-100 px-2 py-0.5 font-semibold text-rose-800 dark:bg-rose-500/20 dark:text-rose-200">
                            {moduleLabel(k, isZh)}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
              {authModalMode === 'activate' && previewData?.valid && previewData.policy_version === 2 && (
                <div className="flex flex-wrap gap-1.5 text-[11px]">
                  {Array.from(new Set(['cmdb', ...selectedEnableModules])).map((k) => (
                    <span key={k} className="rounded-full bg-emerald-100 px-2 py-0.5 font-semibold text-emerald-800 dark:bg-emerald-500/20 dark:text-emerald-200">
                      {moduleLabel(k, isZh)}
                    </span>
                  ))}
                </div>
              )}
            </div>

            <form
              className="space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (authModalMode === 'activate') void handleActivate();
                else void handleApplyModuleChanges();
              }}
            >
              <label className="block">
                <span className="mb-1 block text-xs font-semibold text-[var(--text-primary)]">
                  {isZh ? '管理员登录密码' : 'Administrator Password'}
                </span>
                <input
                  type="password"
                  autoFocus
                  autoComplete="current-password"
                  value={currentPassword}
                  onChange={(e) => { setCurrentPassword(e.target.value); if (authModalError) setAuthModalError(''); }}
                  placeholder={isZh ? '输入当前管理员密码' : 'Enter password'}
                  className="w-full rounded-lg border border-[var(--header-border)] bg-[var(--app-bg)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                />
              </label>

              {authModalError && (
                <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/15 dark:text-rose-200">
                  {authModalError}
                </div>
              )}

              <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                <button
                  type="button"
                  disabled={activating || applyingModules}
                  onClick={closePasswordModal}
                  className="min-h-[40px] rounded-lg border border-[var(--header-border)] px-3.5 py-2 text-xs font-semibold text-[var(--muted-text)] hover:text-[var(--text-primary)] disabled:opacity-50 sm:min-h-0"
                >
                  {isZh ? '返回修改' : 'Back'}
                </button>
                <button
                  type="submit"
                  disabled={activating || applyingModules || !currentPassword.trim()}
                  className="min-h-[40px] rounded-lg bg-blue-600 px-4 py-2 text-xs font-bold text-white hover:bg-blue-700 disabled:opacity-50 sm:min-h-0"
                >
                  {activating || applyingModules
                    ? (isZh ? '正在提交…' : 'Applying…')
                    : (isZh ? '确认提交' : 'Confirm')}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};

export default LicenseManagementPage;
