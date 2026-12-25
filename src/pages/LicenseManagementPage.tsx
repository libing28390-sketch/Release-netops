import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  FileKey2,
  KeyRound,
  Lock,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Upload,
} from 'lucide-react';
import { useSystem, type SystemLicenseInfo } from '../hooks/useSystem';
import {
  BASE_MODULE_LIST,
  PAID_MODULE_LIST,
  formatLicenseErrorMessage,
} from '../domain/licenseModules';

interface LicenseManagementPageProps {
  language: string;
  currentUser?: { role?: string; username?: string } | null;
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
  const [activating, setActivating] = useState(false);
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
  const hasAll = activeModules.has('*') || activeModules.has('all');
  const isModuleUnlocked = (key: string) => hasAll || activeModules.has(key);
  const unlockedPaidCount = PAID_MODULE_LIST.filter((m) => isModuleUnlocked(m.key)).length;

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

  const readSelectedFile = (file: File) => {
    const reader = new FileReader();
    reader.onload = () => {
      const content = String(reader.result || '');
      setLicenseInput(content);
      setFeedback(null);
      if (isAdmin && content.trim().startsWith('{')) {
        void handleActivate(content);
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

  const handleActivate = async (overrideContent?: string) => {
    const trimmed = (typeof overrideContent === 'string' ? overrideContent : licenseInput).trim();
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
      const resp = await fetch('/api/system/license/activate', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ license_content: trimmed }),
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const detail = body?.detail;
        const code = typeof detail === 'object' ? detail?.code : '';
        const msg = typeof detail === 'object' ? detail?.message : String(detail || body?.message || '');
        setFeedback({ type: 'err', text: formatLicenseErrorMessage(code, msg, isZh) });
        return;
      }
      if (body?.data) setLiveLicense(body.data);
      await fetchSystemInfo(true);
      setLicenseInput('');
      setFeedback({
        type: 'ok',
        text: isZh ? '商业授权 Ed25519 验签通过并已立即生效！' : 'Commercial license verified and activated immediately!',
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

  const quotaCards = [
    {
      label: isZh ? '纳管设备' : 'Managed Devices',
      current: lic?.device_current ?? 0,
      limit: lic?.device_limit ?? null,
      unit: isZh ? '台' : '',
    },
    {
      label: isZh ? '站点数量' : 'Sites',
      current: lic?.site_current ?? 0,
      limit: lic?.site_limit ?? null,
      unit: isZh ? '个' : '',
    },
    {
      label: isZh ? '机柜数量' : 'Racks',
      current: lic?.rack_current ?? 0,
      limit: lic?.rack_limit ?? null,
      unit: isZh ? '台' : '',
    },
    {
      label: isZh ? 'ODF 配线架' : 'ODF Frames',
      current: lic?.odf_frame_current ?? 0,
      limit: lic?.odf_frame_limit ?? null,
      unit: isZh ? '架' : '',
    },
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
              <div className="flex items-center gap-2.5">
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
                <div className="font-bold text-[var(--text-primary)]">③ 导入激活</div>
                <div className="mt-0.5 text-[10px]">即时生效免重启</div>
              </div>
            </div>
          </div>
        </div>

        {/* Quota Usage Strip */}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {quotaCards.map((q) => {
            const pct = q.limit !== null && q.limit > 0 ? Math.min(100, Math.round((q.current / q.limit) * 100)) : 0;
            const isFull = q.limit !== null && q.current >= q.limit;
            return (
              <div
                key={q.label}
                className="rounded-xl border border-[var(--header-border)] bg-[var(--card-bg)] p-4 shadow-xs"
              >
                <div className="flex items-center justify-between text-xs text-[var(--muted-text)]">
                  <span className="font-medium">{q.label}</span>
                  {q.limit !== null && (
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
                  <span className="text-2xl font-extrabold tabular-nums text-[var(--text-primary)]">
                    {q.current}
                  </span>
                  <span className="text-xs text-[var(--muted-text)]">
                    / {q.limit === null ? (isZh ? '不限' : 'Unlimited') : `${q.limit} ${q.unit}`}
                  </span>
                </div>
                <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-white/10">
                  <div
                    className={`h-full rounded-full transition-all ${
                      q.limit === null
                        ? 'bg-emerald-500/50'
                        : isFull
                          ? 'bg-rose-500'
                          : pct >= 80
                            ? 'bg-amber-500'
                            : 'bg-blue-600'
                    }`}
                    style={{ width: q.limit === null ? '100%' : `${Math.max(pct, q.current > 0 ? 5 : 0)}%` }}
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
                    ? `高级收费模块已解锁 ${unlockedPaidCount} / ${PAID_MODULE_LIST.length} 项；基础免费模块永久开放`
                    : `${unlockedPaidCount} of ${PAID_MODULE_LIST.length} paid modules unlocked; base modules always free`}
                </p>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {PAID_MODULE_LIST.map((mod) => {
                const unlocked = isModuleUnlocked(mod.key);
                return (
                  <div
                    key={mod.key}
                    className={`flex items-start justify-between gap-3 rounded-xl border p-3.5 transition-colors ${
                      unlocked
                        ? 'border-emerald-200/90 bg-emerald-50/40 dark:border-emerald-500/25 dark:bg-emerald-500/[0.06]'
                        : 'border-[var(--header-border)] bg-[var(--app-bg)]/60 opacity-85'
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-bold text-[var(--text-primary)]">
                        {isZh ? mod.zh : mod.en}
                      </div>
                      <p className="mt-1 text-[11px] leading-relaxed text-[var(--muted-text)]">
                        {isZh ? mod.descZh : mod.descEn}
                      </p>
                    </div>
                    <span
                      className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                        unlocked
                          ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300'
                          : 'bg-slate-200/80 text-slate-600 dark:bg-white/10 dark:text-slate-400'
                      }`}
                    >
                      {unlocked ? <CheckCircle2 size={11} /> : <Lock size={11} />}
                      {unlocked ? (isZh ? '已解锁' : 'Active') : isZh ? '未授权' : 'Locked'}
                    </span>
                  </div>
                );
              })}
            </div>

            <div className="mt-4 rounded-xl border border-[var(--header-border)] bg-[var(--app-bg)] p-3.5">
              <div className="text-xs font-bold text-[var(--text-primary)]">
                {isZh ? '基础免费版永久包含（试用期满后仍可使用，上限 50 台设备）' : 'Base Free Tier (Always Included, up to 50 devices)'}
              </div>
              <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                {BASE_MODULE_LIST.map((b) => (
                  <div key={b.key} className="flex items-start gap-2 text-[11px]">
                    <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-emerald-600" />
                    <div>
                      <span className="font-semibold text-[var(--text-primary)]">{isZh ? b.zh : b.en}</span>
                      <span className="ml-1 text-[var(--muted-text)]">· {isZh ? b.descZh : b.descEn}</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>

          {/* Right: Offline .lic Activation */}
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
                    ? isZh ? '上传或粘贴厂商签发的 .lic 证书文本，Ed25519 本地验签后原子生效' : 'Upload or paste signed .lic document to activate atomically'
                    : isZh ? '仅系统管理员（Administrator）可执行授权激活与更新' : 'Only Administrators can import or update licenses'}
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
                    {isZh ? '点击选择或拖拽 .lic 授权文件到此区域' : 'Click or drop a .lic file here'}
                  </div>
                  <div className="mt-0.5 text-[11px] text-[var(--muted-text)]">
                    {isZh ? '支持 .lic / .json 文本证书（最大 64 KB）' : 'Supports .lic / .json files (up to 64 KB)'}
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
                      if (feedback) setFeedback(null);
                    }}
                    rows={6}
                    placeholder='{"format":"nexora-license-v1","alg":"Ed25519","payload":"...","signature":"..."}'
                    className="w-full rounded-xl border border-[var(--header-border)] bg-[var(--app-bg)] p-3 font-mono text-[11px] text-[var(--text-primary)] placeholder:text-[var(--muted-text)]/60 focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                  />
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
                    : isZh ? '验证并立即激活授权' : 'Verify & Activate License'}
                </button>

                {feedback && (
                  <div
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
                  <span>{isZh ? '离线非对称验签，激活后所有模块即时解锁，无需重启服务。' : 'Offline Ed25519 verification; unlocks immediately with zero restart.'}</span>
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
