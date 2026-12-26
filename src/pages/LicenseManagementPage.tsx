import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Eye,
  FileKey2,
  KeyRound,
  Lock,
  PauseCircle,
  PlayCircle,
  RefreshCw,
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
  const [activating, setActivating] = useState(false);
  const [togglingModule, setTogglingModule] = useState<string | null>(null);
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
  const pendingModules = new Set((lic?.pending_modules || []).map((m) => m.toLowerCase()));
  const pausedModules = new Set((lic?.admin_paused_modules || []).map((m) => m.toLowerCase()));
  const hasAll = activeModules.has('*') || activeModules.has('all');
  const isModuleUnlocked = (key: string) => hasAll || activeModules.has(key);
  const isModulePending = (key: string) => !isModuleUnlocked(key) && pendingModules.has(key);
  const isModulePaused = (key: string) => !isModuleUnlocked(key) && !isModulePending(key) && pausedModules.has(key);
  const isV2Active = lic?.policy_version === 2 && lic?.valid;
  const unlockedPaidCount = PAID_MODULE_LIST.filter((m) => isModuleUnlocked(m.key)).length;
  const pendingPaidCount = PAID_MODULE_LIST.filter((m) => isModulePending(m.key)).length;
  const pausedPaidCount = PAID_MODULE_LIST.filter((m) => isModulePaused(m.key)).length;

  const handleCopyMachineId = async () => {
    const mid = lic?.machine_id || '';
    if (!mid) return;
    try {
      await navigator.clipboard.writeText(mid);
      setCopiedMid(true);
      setTimeout(() => setCopiedMid(false), 1800);
    } catch {
      /* noop */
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

  const handleActivate = async () => {
    const trimmed = licenseInput.trim();
    if (!trimmed) {
      setFeedback({
        type: 'err',
        text: isZh ? '请先上传 .lic 授权文件或粘贴完整授权文本。' : 'Upload or paste a signed .lic document first.',
      });
      return;
    }
    setActivating(true);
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
        setFeedback({ type: 'err', text: formatLicenseActionError(code, msg, isZh) });
        return;
      }
      if (body?.data) {
        setLiveLicense(body.data);
        setSharedLicenseData(body.data, { broadcast: true });
      }
      await refreshSystemInfoBroadcast();
      setLicenseInput('');
      setPreviewData(null);
      setCurrentPassword('');
      setFeedback({
        type: 'ok',
        text: isZh ? '商业授权验签通过并已生效（未勾选的新增模块保持待激活）。' : 'License verified and activated (unchecked new modules remain pending).',
      });
    } catch {
      setFeedback({
        type: 'err',
        text: isZh ? '网络异常，激活请求失败。' : 'Network error during license activation.',
      });
    } finally {
      setActivating(false);
    }
  };

  const handleToggleAdminModule = async (modKey: string, nextEnabled: boolean) => {
    setTogglingModule(modKey);
    setFeedback(null);
    try {
      const token = localStorage.getItem('netops_token') || '';
      const resp = await fetch('/api/system/license/modules', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          module: modKey,
          enabled: nextEnabled,
          current_password: currentPassword,
        }),
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const { code, msg } = extractApiError(body, isZh ? '模块开关更新失败。' : 'Failed to toggle module state.');
        setFeedback({ type: 'err', text: formatLicenseActionError(code, msg, isZh) });
        return;
      }
      if (body?.data) {
        setLiveLicense(body.data);
        setSharedLicenseData(body.data, { broadcast: true });
      }
      await refreshSystemInfoBroadcast();
      setCurrentPassword('');
      setFeedback({
        type: 'ok',
        text: nextEnabled
          ? (isZh ? `模块「${moduleLabel(modKey, true)}」已启用并生效。` : `Module "${moduleLabel(modKey, false)}" enabled.`)
          : (isZh ? `模块「${moduleLabel(modKey, true)}」已暂停，相关数据已保留。` : `Module "${moduleLabel(modKey, false)}" paused; data preserved.`),
      });
    } catch {
      setFeedback({
        type: 'err',
        text: isZh ? '网络异常，模块状态未变更。' : 'Network error; module state unchanged.',
      });
    } finally {
      setTogglingModule(null);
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
    <div className="h-full overflow-y-auto bg-[var(--app-bg)] px-5 py-5 sm:px-7">
      <div className="mx-auto max-w-[1360px] space-y-5">
        {/* Page Header */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-600 text-white shadow-sm">
              <ShieldCheck size={20} />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-[var(--text-primary)]">
                {isZh ? '系统授权管理' : 'License Management'}
              </h1>
              <p className="text-xs text-[var(--muted-text)]">
                {isZh
                  ? '查看本机唯一机器码、当前授权/试用状态、模块解锁范围与离线证书激活'
                  : 'Inspect host machine fingerprint, license/trial entitlements, quotas, and offline .lic activation'}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => void loadLiveLicense()}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--header-border)] bg-[var(--card-bg)] px-3.5 py-2 text-xs font-semibold text-[var(--text-primary)] transition-colors hover:bg-[var(--app-hover-bg)] disabled:opacity-50"
          >
            <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
            {isZh ? '刷新授权状态' : 'Refresh'}
          </button>
        </div>

        {/* Hero Row: License Certificate Card + Host Machine Fingerprint Card */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          {/* Left: Current Authorization Status */}
          <div
            className={`lg:col-span-7 rounded-2xl border p-5 sm:p-6 relative overflow-hidden ${
              tier === 'commercial'
                ? 'border-slate-800 bg-gradient-to-br from-slate-900 via-blue-950 to-slate-900 text-white shadow-md'
                : tier === 'trial'
                  ? 'border-sky-200 bg-gradient-to-br from-sky-50 via-white to-blue-50 text-slate-900 dark:border-sky-500/30 dark:from-slate-900 dark:to-sky-950/60 dark:text-white'
                  : 'border-amber-200 bg-gradient-to-br from-amber-50 via-white to-orange-50/70 text-slate-900 dark:border-amber-500/30 dark:from-slate-900 dark:to-amber-950/40 dark:text-white'
            }`}
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex items-center gap-2.5 flex-wrap">
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-bold ${
                    tier === 'commercial'
                      ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-400/30'
                      : tier === 'trial'
                        ? 'bg-sky-500/15 text-sky-700 dark:text-sky-300 border border-sky-400/30'
                        : 'bg-amber-500/15 text-amber-800 dark:text-amber-300 border border-amber-400/30'
                  }`}
                >
                  {tier === 'commercial' ? (
                    <CheckCircle2 size={13} />
                  ) : tier === 'trial' ? (
                    <Sparkles size={13} />
                  ) : (
                    <AlertTriangle size={13} />
                  )}
                  {tier === 'commercial'
                    ? isZh ? '商业授权生效中' : 'Commercial Active'
                    : tier === 'trial'
                      ? isZh ? '30 天全功能免费试用' : '30-Day Free Trial'
                      : isZh ? '基础免费版 · 高级已锁定' : 'Basic (Free) · Paid Locked'}
                </span>
                {lic?.license_id && (
                  <span
                    className={`rounded-md px-2 py-0.5 font-mono text-[11px] font-semibold ${
                      tier === 'commercial'
                        ? 'bg-white/10 text-blue-200'
                        : 'bg-black/5 text-slate-600 dark:bg-white/10 dark:text-slate-300'
                    }`}
                  >
                    {lic.license_id}
                  </span>
                )}
                {effectiveState && (
                  <span
                    data-testid="license-effective-state"
                    className={`rounded-md px-2 py-0.5 font-mono text-[11px] font-semibold ${
                      tier === 'commercial'
                        ? 'bg-white/10 text-slate-100'
                        : 'bg-black/5 text-slate-700 dark:bg-white/10 dark:text-slate-200'
                    }`}
                  >
                    {effectiveState}
                  </span>
                )}
                {typeof lic?.policy_revision === 'number' && (
                  <span
                    data-testid="license-policy-revision"
                    className={`rounded-md px-2 py-0.5 font-mono text-[11px] font-semibold ${
                      tier === 'commercial'
                        ? 'bg-white/10 text-blue-100'
                        : 'bg-black/5 text-slate-600 dark:bg-white/10 dark:text-slate-300'
                    }`}
                  >
                    rev {lic.policy_revision}
                  </span>
                )}
              </div>
              <div className="text-right">
                <div className={`text-[11px] ${tier === 'commercial' ? 'text-slate-400' : 'text-[var(--muted-text)]'}`}>
                  {tier === 'free' ? (isZh ? '免费设备上限' : 'Free Cap') : isZh ? '剩余有效期' : 'Remaining'}
                </div>
                <div className="text-xl font-extrabold tabular-nums tracking-tight">
                  {tier === 'free'
                    ? isZh ? `${lic?.device_limit ?? 50} 台` : `${lic?.device_limit ?? 50} devs`
                    : isZh ? `${lic?.days_remaining ?? 0} 天` : `${lic?.days_remaining ?? 0}d`}
                </div>
              </div>
            </div>

            <div className="mt-4">
              <div className="text-xl font-bold tracking-tight">
                {tier === 'commercial'
                  ? lic?.company || lic?.customer_id || 'Enterprise Customer'
                  : tier === 'trial'
                    ? isZh ? '初次部署 30 天全功能免费体验' : 'Initial 30-Day Full-Feature Trial'
                    : isZh ? '基础免费版 (Basic)' : 'Basic Free Edition'}
              </div>
              <p className={`mt-1.5 text-xs leading-relaxed ${tier === 'commercial' ? 'text-slate-300' : 'text-[var(--muted-text)]'}`}>
                {tier === 'commercial'
                  ? isZh
                    ? `授权版本：${lic?.edition || 'Enterprise'} · 已解锁 ${unlockedPaidCount}/${PAID_MODULE_LIST.length} 个高级收费模块`
                    : `Edition: ${lic?.edition || 'Enterprise'} · ${unlockedPaidCount}/${PAID_MODULE_LIST.length} paid modules unlocked`
                  : tier === 'trial'
                    ? isZh
                      ? `当前全部 ${PAID_MODULE_LIST.length} 大高级模块均已开放体验；试用截止后自动降级为基础免费版（限 50 台设备）。`
                      : `All ${PAID_MODULE_LIST.length} paid modules are open during trial; degrades to Basic (50 devices) after expiry.`
                    : formatLicenseErrorMessage(lic?.error_code, lic?.error, isZh)}
              </p>
            </div>

            <div
              className={`mt-5 grid grid-cols-2 gap-3 border-t pt-4 sm:grid-cols-4 ${
                tier === 'commercial' ? 'border-white/10' : 'border-slate-200/80 dark:border-white/10'
              }`}
            >
              <div>
                <div className={`text-[11px] ${tier === 'commercial' ? 'text-slate-400' : 'text-[var(--muted-text)]'}`}>
                  {isZh ? '版本等级' : 'Edition'}
                </div>
                <div className="mt-0.5 text-xs font-bold">{lic?.edition || 'Basic'}</div>
              </div>
              <div>
                <div className={`text-[11px] ${tier === 'commercial' ? 'text-slate-400' : 'text-[var(--muted-text)]'}`}>
                  {tier === 'trial' ? (isZh ? '试用开始' : 'Trial Start') : isZh ? '签发时间' : 'Issued'}
                </div>
                <div className="mt-0.5 font-mono text-[11px] font-semibold">
                  {formatIsoDate(tier === 'trial' ? lic?.trial_started_at : lic?.issued_at)}
                </div>
              </div>
              <div>
                <div className={`text-[11px] ${tier === 'commercial' ? 'text-slate-400' : 'text-[var(--muted-text)]'}`}>
                  {tier === 'trial' ? (isZh ? '试用截止' : 'Trial Ends') : isZh ? '到期时间' : 'Expires'}
                </div>
                <div className="mt-0.5 font-mono text-[11px] font-semibold">
                  {formatIsoDate(tier === 'trial' ? lic?.trial_expires_at || lic?.expire_at : lic?.expire_at)}
                </div>
              </div>
              <div>
                <div className={`text-[11px] ${tier === 'commercial' ? 'text-slate-400' : 'text-[var(--muted-text)]'}`}>
                  {isZh ? '当前系统版本' : 'System Version'}
                </div>
                <div className="mt-0.5 font-mono text-xs font-semibold">
                  v{lic?.current_version || systemInfo?.version || '-'}
                  {lic?.max_version ? ` / ≤v${lic.max_version}` : ''}
                </div>
              </div>
            </div>
          </div>

          {/* Right: Dedicated Host Machine Fingerprint Card */}
          <div className="lg:col-span-5 flex flex-col justify-between rounded-2xl border border-[var(--header-border)] bg-[var(--card-bg)] p-5 sm:p-6 shadow-xs">
            <div>
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-300">
                    <KeyRound size={17} />
                  </span>
                  <div>
                    <h2 className="text-sm font-bold text-[var(--text-primary)]">
                      {isZh ? '本机唯一机器码' : 'Unique Host Machine ID'}
                    </h2>
                    <p className="text-[11px] text-[var(--muted-text)]">
                      {isZh ? '用于绑定本部署实例的离线商业授权证书' : 'Binds commercial .lic files to this deployment'}
                    </p>
                  </div>
                </div>
              </div>

              <div className="mt-4 rounded-xl border border-blue-200/80 bg-blue-50/50 p-3.5 dark:border-blue-500/25 dark:bg-blue-500/10">
                <div className="text-[10px] font-bold uppercase tracking-wider text-blue-600/80 dark:text-blue-300">
                  MACHINE FINGERPRINT
                </div>
                <div className="mt-1.5 flex items-center justify-between gap-2">
                  <code className="break-all font-mono text-sm font-extrabold tracking-wide text-slate-900 select-all dark:text-cyan-200">
                    {lic?.machine_id || 'NXM-...'}
                  </code>
                </div>
              </div>
              {isAdmin && (lic?.deployment_id || (lic?.issue_seq != null && lic.issue_seq > 0)) && (
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--header-border)] bg-[var(--app-bg)] px-3 py-1.5 font-mono text-[10px] text-[var(--muted-text)]">
                  <span>{isZh ? '部署标识: ' : 'Deployment: '}<strong className="select-all text-[var(--text-primary)]">{lic?.deployment_id || '-'}</strong></span>
                  <span>{isZh ? '当前序号: ' : 'issue_seq: '}<strong className="text-[var(--text-primary)]">#{lic?.issue_seq ?? 0}</strong></span>
                </div>
              )}

              <button
                type="button"
                onClick={handleCopyMachineId}
                className={`mt-3 inline-flex w-full items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-xs font-bold transition-all ${
                  copiedMid
                    ? 'bg-emerald-600 text-white'
                    : 'bg-blue-600 text-white hover:bg-blue-700 shadow-xs'
                }`}
              >
                {copiedMid ? <Check size={15} /> : <Copy size={15} />}
                {copiedMid
                  ? isZh ? '已复制本机机器码 ✓' : 'Machine ID Copied ✓'
                  : isZh ? '一键复制本机机器码' : 'Copy Machine ID'}
              </button>
            </div>

            <div className="mt-4 grid grid-cols-3 gap-2 border-t border-[var(--header-border)] pt-3.5 text-center text-[11px] text-[var(--muted-text)]">
              <div className="rounded-lg bg-[var(--app-bg)] px-2 py-1.5">
                <div className="font-bold text-[var(--text-primary)]">① 复制机器码</div>
                <div className="mt-0.5 text-[10px]">唯一且升级不变</div>
              </div>
              <div className="rounded-lg bg-[var(--app-bg)] px-2 py-1.5">
                <div className="font-bold text-[var(--text-primary)]">② 厂商签发</div>
                <div className="mt-0.5 text-[10px]">获取离线 .lic</div>
              </div>
              <div className="rounded-lg bg-[var(--app-bg)] px-2 py-1.5">
                <div className="font-bold text-[var(--text-primary)]">③ 预览激活</div>
                <div className="mt-0.5 text-[10px]">确认后生效</div>
              </div>
            </div>
          </div>
        </div>

        {/* Quota Usage Strip */}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {quotaCards.map((q) => {
            const isUnavailable = q.current === null;
            const safeCurrent = q.current ?? 0;
            const pct = !isUnavailable && q.limit !== null && q.limit > 0 ? Math.min(100, Math.round((safeCurrent / q.limit) * 100)) : 0;
            const isFull = !isUnavailable && q.limit !== null && safeCurrent >= q.limit;
            return (
              <div
                key={q.label}
                className="rounded-xl border border-[var(--header-border)] bg-[var(--card-bg)] p-4 shadow-xs"
              >
                <div className="flex items-center justify-between text-xs text-[var(--muted-text)]">
                  <span className="font-medium">{q.label}</span>
                  {q.limit !== null && !isUnavailable && (
                    <span
                      className={`font-mono text-[11px] font-bold ${
                        isFull ? 'text-rose-600' : pct >= 80 ? 'text-amber-600' : 'text-blue-600'
                      }`}
                    >
                      {pct}%
                    </span>
                  )}
                </div>
                <div className="mt-1.5 flex items-baseline gap-1.5">
                  <span className={`font-extrabold tabular-nums ${isUnavailable ? 'text-sm text-rose-600 dark:text-rose-400' : 'text-2xl text-[var(--text-primary)]'}`}>
                    {isUnavailable ? (isZh ? '读取失败' : 'Read failed') : safeCurrent}
                  </span>
                  <span className="text-xs text-[var(--muted-text)]">
                    / {q.limit === null ? (isZh ? '不限' : 'Unlimited') : `${q.limit} ${q.unit}`}
                  </span>
                </div>
                <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-white/10">
                  <div
                    className={`h-full rounded-full transition-all ${
                      isUnavailable
                        ? 'bg-rose-400/50'
                        : q.limit === null
                          ? 'bg-emerald-500/50'
                          : isFull
                            ? 'bg-rose-500'
                            : pct >= 80
                              ? 'bg-amber-500'
                              : 'bg-blue-600'
                    }`}
                    style={{ width: isUnavailable ? '100%' : q.limit === null ? '100%' : `${Math.max(pct, safeCurrent > 0 ? 5 : 0)}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>

        {/* Bottom Workspace: Module Entitlements (Left) + Offline Activation (Right) */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 items-start">
          {/* Left: Module Entitlement Matrix */}
          <div className="lg:col-span-7 rounded-2xl border border-[var(--header-border)] bg-[var(--card-bg)] p-5 shadow-xs">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-bold text-[var(--text-primary)]">
                  {isZh ? '功能模块授权清单' : 'Module Entitlements'}
                </h3>
                <p className="mt-0.5 text-xs text-[var(--muted-text)]">
                  {isZh
                    ? `高级模块：已启用 ${unlockedPaidCount} / ${PAID_MODULE_LIST.length}${pendingPaidCount > 0 ? ` · 待激活 ${pendingPaidCount}` : ''}${pausedPaidCount > 0 ? ` · 已暂停 ${pausedPaidCount}` : ''}；基础免费模块永久开放`
                    : `Paid modules: ${unlockedPaidCount}/${PAID_MODULE_LIST.length} active${pendingPaidCount > 0 ? ` · ${pendingPaidCount} pending` : ''}${pausedPaidCount > 0 ? ` · ${pausedPaidCount} paused` : ''}; base modules always included`}
                </p>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {PAID_MODULE_LIST.map((mod) => {
                const unlocked = isModuleUnlocked(mod.key);
                const pending = isModulePending(mod.key);
                const paused = isModulePaused(mod.key);
                const canToggleMod = isAdmin && isV2Active && purchasedModules.has(mod.key);
                return (
                  <div
                    key={mod.key}
                    className={`flex flex-col justify-between gap-2.5 rounded-xl border p-3.5 transition-colors ${
                      unlocked
                        ? 'border-emerald-200/90 bg-emerald-50/40 dark:border-emerald-500/25 dark:bg-emerald-500/[0.06]'
                        : pending
                          ? 'border-amber-200/90 bg-amber-50/40 dark:border-amber-500/25 dark:bg-amber-500/[0.06]'
                          : paused
                            ? 'border-slate-300/90 bg-slate-50/70 dark:border-slate-600/50 dark:bg-slate-800/40'
                            : 'border-[var(--header-border)] bg-[var(--app-bg)]/60 opacity-85'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="text-xs font-bold text-[var(--text-primary)]">
                          {isZh ? mod.zh : mod.en}
                        </div>
                        <p className="mt-1 text-[11px] leading-relaxed text-[var(--muted-text)]">
                          {isZh ? mod.descZh : mod.descEn}
                        </p>
                      </div>
                      <span
                        data-testid={`module-badge-${mod.key}`}
                        className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                          unlocked
                            ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300'
                            : pending
                              ? 'bg-amber-100 text-amber-800 dark:bg-amber-500/20 dark:text-amber-300'
                              : paused
                                ? 'bg-slate-200 text-slate-700 dark:bg-slate-700 dark:text-slate-200'
                                : 'bg-slate-200/80 text-slate-600 dark:bg-white/10 dark:text-slate-400'
                        }`}
                      >
                        {unlocked ? (
                          <CheckCircle2 size={11} />
                        ) : pending ? (
                          <Clock size={11} />
                        ) : paused ? (
                          <PauseCircle size={11} />
                        ) : (
                          <Lock size={11} />
                        )}
                        {unlocked
                          ? isZh ? '已解锁' : 'Active'
                          : pending
                            ? isZh ? '待激活' : 'Pending'
                            : paused
                              ? isZh ? '已暂停' : 'Paused'
                              : isZh ? '未授权' : 'Locked'}
                      </span>
                    </div>
                    {canToggleMod && (
                      <div className="flex items-center justify-end border-t border-black/5 pt-2 dark:border-white/10">
                        <button
                          type="button"
                          disabled={togglingModule === mod.key}
                          onClick={() => void handleToggleAdminModule(mod.key, !unlocked)}
                          className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-semibold transition-colors disabled:opacity-50 ${
                            unlocked
                              ? 'border-amber-300 bg-white text-amber-800 hover:bg-amber-50 dark:border-amber-500/40 dark:bg-slate-900 dark:text-amber-300'
                              : 'border-emerald-300 bg-emerald-600 text-white hover:bg-emerald-700 dark:border-emerald-500/40'
                          }`}
                        >
                          {unlocked ? <PauseCircle size={12} /> : <PlayCircle size={12} />}
                          {togglingModule === mod.key
                            ? (isZh ? '提交中…' : 'Updating…')
                            : mod.key === 'dcim'
                              ? (unlocked ? (isZh ? '暂停 DCIM 模块' : 'Pause DCIM') : (isZh ? '启用 DCIM 模块' : 'Enable DCIM'))
                              : (unlocked ? (isZh ? `暂停 ${mod.key.toUpperCase()} 模块` : `Pause ${mod.key}`) : (isZh ? `启用 ${mod.key.toUpperCase()} 模块` : `Enable ${mod.key}`))}
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>

            <div className="mt-4 rounded-xl border border-[var(--header-border)] bg-[var(--app-bg)] p-3.5">
              <div className="text-xs font-bold text-[var(--text-primary)]">
                {isV2Active
                  ? (isZh ? '基础核心模块（v2 按证书显式清单启用）' : 'Base Modules (explicitly granted in v2)')
                  : (isZh ? '基础免费版永久包含（试用期满后仍可使用，上限 50 台设备）' : 'Base Free Tier (Always Included, up to 50 devices)')}
              </div>
              <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                {BASE_MODULE_LIST.map((b) => {
                  const unlocked = isV2Active ? isModuleUnlocked(b.key) : true;
                  const pending = isV2Active && isModulePending(b.key);
                  const paused = isV2Active && isModulePaused(b.key);
                  const canToggleBase = isAdmin && isV2Active && b.key !== 'cmdb' && purchasedModules.has(b.key);
                  return (
                    <div key={b.key} className="flex items-start justify-between gap-2 text-[11px]">
                      <div className="flex items-start gap-2 min-w-0">
                        {unlocked ? (
                          <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-emerald-600" />
                        ) : pending ? (
                          <Clock size={13} className="mt-0.5 shrink-0 text-amber-600" />
                        ) : paused ? (
                          <PauseCircle size={13} className="mt-0.5 shrink-0 text-slate-500" />
                        ) : (
                          <Lock size={13} className="mt-0.5 shrink-0 text-slate-400" />
                        )}
                        <div className="min-w-0">
                          <span className="font-semibold text-[var(--text-primary)]">{isZh ? b.zh : b.en}</span>
                          <span className="ml-1 text-[var(--muted-text)]">· {isZh ? b.descZh : b.descEn}</span>
                        </div>
                      </div>
                      {canToggleBase && (
                        <button
                          type="button"
                          disabled={togglingModule === b.key}
                          onClick={() => void handleToggleAdminModule(b.key, !unlocked)}
                          className="shrink-0 rounded border border-[var(--header-border)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--text-primary)] hover:border-blue-400 disabled:opacity-50"
                        >
                          {togglingModule === b.key ? (isZh ? '提交中' : '...') : unlocked ? (isZh ? '暂停' : 'Pause') : (isZh ? '启用' : 'Enable')}
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>

          {/* Right: Offline .lic Preview & Activation */}
          <div className="lg:col-span-5 rounded-2xl border border-[var(--header-border)] bg-[var(--card-bg)] p-5 shadow-xs">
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
                    <div className="grid grid-cols-2 gap-2 text-[11px] text-[var(--muted-text)]">
                      <div>{isZh ? '客户：' : 'Customer: '}<span className="font-semibold text-[var(--text-primary)]">{previewData.customer || '-'}</span></div>
                      <div>{isZh ? '版本：' : 'Edition: '}<span className="font-semibold text-[var(--text-primary)]">{previewData.edition || '-'}</span></div>
                      <div className="col-span-2">{isZh ? '到期：' : 'Expires: '}<span className="font-mono font-semibold text-[var(--text-primary)]">{formatIsoDate(previewData.expire_at)}</span></div>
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
                        <div className="grid grid-cols-2 gap-1.5">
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

                {/* Re-authentication password input (shared for activation & admin module toggles) */}
                <div className="space-y-2 rounded-xl border border-[var(--header-border)] bg-[var(--app-bg)]/60 p-3">
                  <div className="text-[11px] font-semibold text-[var(--text-primary)]">
                    {isZh ? '管理员密码确认（激活 / 模块启停必填）' : 'Administrator Password Confirmation (required for activate / toggle)'}
                  </div>
                  <label className="block">
                    <span className="mb-1 block text-[10px] text-[var(--muted-text)]">{isZh ? '管理员密码' : 'Current Password'}</span>
                    <input
                      type="password"
                      autoComplete="current-password"
                      value={currentPassword}
                      onChange={(e) => setCurrentPassword(e.target.value)}
                      placeholder={isZh ? '输入登录密码' : 'Enter password'}
                      className="w-full rounded-lg border border-[var(--header-border)] bg-[var(--card-bg)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] focus:border-blue-500 focus:outline-none"
                    />
                  </label>
                </div>

                <button
                  type="button"
                  disabled={activating || !licenseInput.trim()}
                  onClick={() => void handleActivate()}
                  className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm transition-colors hover:bg-blue-700 disabled:opacity-50"
                >
                  <ShieldCheck size={15} />
                  {activating
                    ? isZh ? '正在校验数字签名...' : 'Verifying signature...'
                    : isZh ? '确认并激活授权' : 'Confirm & Activate License'}
                </button>

                {feedback && (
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

                <div className="flex items-center gap-1.5 pt-1 text-[11px] text-[var(--muted-text)]">
                  <Clock size={12} className="shrink-0" />
                  <span>{isZh ? '离线非对称验签，激活后所有已勾选模块即时生效，无需重启服务。' : 'Offline Ed25519 verification; selected modules take effect immediately.'}</span>
                </div>
              </div>
            ) : (
              <div className="mt-4 rounded-xl border border-[var(--header-border)] bg-[var(--app-bg)] p-4 text-xs text-[var(--muted-text)] leading-relaxed">
                {isZh
                  ? '您当前为非管理员账号，可查看上方本机机器码与模块授权状态。如需导入或续费商业授权，请联系系统管理员（Administrator）登录此页面操作。'
                  : 'You can inspect the host machine ID and active entitlements above. Contact an Administrator to import or renew a license.'}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default LicenseManagementPage;
