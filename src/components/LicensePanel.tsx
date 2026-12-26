import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  KeyRound,
  Lock,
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

interface LicensePanelProps {
  language: string;
  resolvedTheme: 'light' | 'dark';
  currentRole: string;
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

const LicensePanel: React.FC<LicensePanelProps> = ({ language, resolvedTheme, currentRole }) => {
  const isZh = language === 'zh';
  const isDark = resolvedTheme === 'dark';
  const isAdmin = currentRole === 'Administrator';
  const { systemInfo, fetchSystemInfo } = useSystem();

  const [liveLicense, setLiveLicense] = useState<SystemLicenseInfo | null>(
    () => systemInfo?.license ?? null,
  );
  const [refreshing, setRefreshing] = useState(false);
  const [copiedMid, setCopiedMid] = useState(false);
  const [licenseInput, setLicenseInput] = useState('');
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
  const hasAll = activeModules.has('*') || activeModules.has('all');
  const isModuleUnlocked = (key: string) => hasAll || activeModules.has(key);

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

  const handleSelectFile = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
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
    event.target.value = '';
  };

  const handleActivate = async (overrideContent?: string) => {
    const trimmed = (typeof overrideContent === 'string' ? overrideContent : licenseInput).trim();
    if (!trimmed) {
      setFeedback({
        type: 'err',
        text: isZh ? '请先上传 .lic 授权文件或粘贴完整授权内容。' : 'Please upload or paste a .lic file first.',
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
        setFeedback({
          type: 'err',
          text: formatLicenseErrorMessage(code, msg, isZh),
        });
        return;
      }
      if (body?.data) {
        setLiveLicense(body.data);
        setSharedLicenseData(body.data, { broadcast: true });
      }
      await refreshSystemInfoBroadcast();
      setLicenseInput('');
      setFeedback({
        type: 'ok',
        text: isZh ? '商业授权校验通过并已立即生效！' : 'License verified and activated immediately!',
      });
    } catch {
      setFeedback({
        type: 'err',
        text: isZh ? '网络异常，激活请求失败。' : 'Network error while activating license.',
      });
    } finally {
      setActivating(false);
    }
  };

  const usageError = Boolean(lic?.usage_error || systemInfo?.usage_error);
  const effectiveState = resolveEffectiveState(lic);
  const quotaCards = [
    {
      label: isZh ? '纳管设备' : 'Devices',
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

  const cardBg = isDark
    ? 'border-white/10 bg-white/[0.03]'
    : 'border-slate-200/90 bg-white';
  const mutedText = isDark ? 'text-white/55' : 'text-slate-500';

  return (
    <div className="space-y-4">
      {/* Status Overview Banner */}
      <div
        className={`rounded-xl border p-4 ${
          tier === 'commercial'
            ? isDark
              ? 'border-emerald-500/30 bg-emerald-500/10'
              : 'border-emerald-200 bg-emerald-50/70'
            : tier === 'trial'
              ? isDark
                ? 'border-sky-500/30 bg-sky-500/10'
                : 'border-sky-200 bg-sky-50/70'
              : isDark
                ? 'border-amber-500/30 bg-amber-500/10'
                : 'border-amber-200 bg-amber-50/80'
        }`}
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <div
              className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${
                tier === 'commercial'
                  ? 'bg-emerald-500/20 text-emerald-600 dark:text-emerald-300'
                  : tier === 'trial'
                    ? 'bg-sky-500/20 text-sky-600 dark:text-sky-300'
                    : 'bg-amber-500/20 text-amber-600 dark:text-amber-300'
              }`}
            >
              {tier === 'commercial' ? (
                <ShieldCheck size={20} />
              ) : tier === 'trial' ? (
                <Sparkles size={20} />
              ) : (
                <AlertTriangle size={20} />
              )}
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h4 className="text-sm font-bold">
                  {tier === 'commercial'
                    ? isZh
                      ? `商业授权已激活 · ${lic?.edition || 'Enterprise'}`
                      : `Commercial License Active · ${lic?.edition || 'Enterprise'}`
                    : tier === 'trial'
                      ? isZh
                        ? `30 天全功能免费试用中 · 剩余 ${lic?.days_remaining ?? 0} 天`
                        : `30-Day Free Trial Active · ${lic?.days_remaining ?? 0} day(s) left`
                      : isZh
                        ? '基础免费版 · 高级模块已锁定'
                        : 'Basic (Free) Tier · Paid Modules Locked'}
                </h4>
                {lic?.license_id && (
                  <span
                    className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                      isDark ? 'bg-white/10 text-white/75' : 'bg-white/80 text-slate-600 border border-slate-200'
                    }`}
                  >
                    {lic.license_id}
                  </span>
                )}
                {effectiveState && (
                  <span
                    data-testid="license-effective-state"
                    className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                      isDark ? 'bg-white/10 text-white/80' : 'bg-white/80 text-slate-700 border border-slate-200'
                    }`}
                  >
                    {effectiveState}
                  </span>
                )}
                {typeof lic?.policy_revision === 'number' && (
                  <span
                    data-testid="license-policy-revision"
                    className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                      isDark ? 'bg-white/10 text-white/70' : 'bg-white/80 text-slate-600 border border-slate-200'
                    }`}
                  >
                    rev {lic.policy_revision}
                  </span>
                )}
              </div>
              <p className={`mt-1 text-xs leading-relaxed ${isDark ? 'text-white/70' : 'text-slate-600'}`}>
                {tier === 'commercial'
                  ? isZh
                    ? `授权客户：${lic?.company || lic?.customer_id || '-'} · 到期时间：${formatIsoDate(lic?.expire_at)}（剩余 ${lic?.days_remaining ?? 0} 天）`
                    : `Customer: ${lic?.company || lic?.customer_id || '-'} · Expires: ${formatIsoDate(lic?.expire_at)} (${lic?.days_remaining ?? 0}d left)`
                  : tier === 'trial'
                    ? isZh
                      ? `试用截止时间：${formatIsoDate(lic?.trial_expires_at || lic?.expire_at)}。到期后自动切回基础免费版（限 50 台设备），高级收费模块将锁定。`
                      : `Trial ends ${formatIsoDate(lic?.trial_expires_at || lic?.expire_at)}. Downgrades to Basic (Free, 50 devices) afterward.`
                    : formatLicenseErrorMessage(lic?.error_code, lic?.error, isZh)}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => void loadLiveLicense()}
            disabled={refreshing}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-colors ${
              isDark
                ? 'border-white/15 bg-white/5 text-white/80 hover:bg-white/10'
                : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
            }`}
          >
            <RefreshCw size={13} className={refreshing ? 'animate-spin' : ''} />
            {isZh ? '刷新状态' : 'Refresh'}
          </button>
        </div>
      </div>

      {/* Host Machine Fingerprint */}
      <div className={`rounded-xl border p-4 ${cardBg}`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="flex items-center gap-1.5 text-xs font-bold">
              <KeyRound size={14} className={isDark ? 'text-sky-400' : 'text-blue-600'} />
              <span>{isZh ? '本机主机指纹（机器码）' : 'Host Machine Fingerprint'}</span>
            </div>
            <p className={`mt-0.5 text-[11px] ${mutedText}`}>
              {isZh
                ? '采购或续费授权时，请复制下方机器码发送给厂商以生成绑定本机的离线 .lic 证书。'
                : 'Send this fingerprint to the vendor to issue a host-bound offline .lic certificate.'}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <code
              className={`rounded-lg border px-2.5 py-1.5 font-mono text-xs font-semibold select-all ${
                isDark
                  ? 'border-white/10 bg-slate-900/70 text-cyan-300'
                  : 'border-slate-200 bg-slate-50 text-slate-800'
              }`}
            >
              {lic?.machine_id || 'NXM-...'}
            </code>
            <button
              type="button"
              onClick={handleCopyMachineId}
              className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-colors ${
                copiedMid
                  ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-600 dark:text-emerald-300'
                  : isDark
                    ? 'border-white/15 bg-white/5 text-white/85 hover:bg-white/10'
                    : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
              }`}
            >
              {copiedMid ? <Check size={13} /> : <Copy size={13} />}
              {copiedMid ? (isZh ? '已复制' : 'Copied') : isZh ? '复制' : 'Copy'}
            </button>
          </div>
        </div>
      </div>

      {/* Quotas */}
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        {quotaCards.map((q) => {
          const isUnavailable = q.current === null;
          const safeCurrent = q.current ?? 0;
          const pct = !isUnavailable && q.limit !== null && q.limit > 0 ? Math.min(100, Math.round((safeCurrent / q.limit) * 100)) : 0;
          const isFull = !isUnavailable && q.limit !== null && safeCurrent >= q.limit;
          return (
            <div key={q.label} className={`rounded-xl border p-3 ${cardBg}`}>
              <div className={`text-[11px] font-medium ${mutedText}`}>{q.label}</div>
              <div className="mt-1 flex items-baseline gap-1">
                <span className={`text-base font-bold tabular-nums ${isUnavailable ? 'text-rose-600 dark:text-rose-400 text-xs' : ''}`}>
                  {isUnavailable ? (isZh ? '读取失败' : 'Read failed') : safeCurrent}
                </span>
                <span className={`text-xs ${mutedText}`}>
                  / {q.limit === null ? (isZh ? '不限' : 'Unlimited') : `${q.limit}${q.unit}`}
                </span>
              </div>
              {q.limit !== null && !isUnavailable && (
                <div className={`mt-2 h-1.5 w-full overflow-hidden rounded-full ${isDark ? 'bg-white/10' : 'bg-slate-100'}`}>
                  <div
                    className={`h-full rounded-full transition-all ${
                      isFull ? 'bg-rose-500' : pct >= 80 ? 'bg-amber-500' : 'bg-blue-500'
                    }`}
                    style={{ width: `${Math.max(pct, safeCurrent > 0 ? 6 : 0)}%` }}
                  />
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Module Matrix */}
      <div className={`rounded-xl border p-4 ${cardBg}`}>
        <div className="mb-2.5 flex items-center justify-between">
          <span className="text-xs font-bold">{isZh ? '高级收费模块授权状态' : 'Paid Module Entitlements'}</span>
          <span className={`text-[11px] ${mutedText}`}>
            {isZh ? '基础免费功能（台账/基础监控/基础备份/普通终端/工单）永久可用' : 'Base Free features remain available'}
          </span>
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {PAID_MODULE_LIST.map((mod) => {
            const unlocked = isModuleUnlocked(mod.key);
            return (
              <div
                key={mod.key}
                className={`flex items-start justify-between gap-2 rounded-lg border px-3 py-2 ${
                  unlocked
                    ? isDark
                      ? 'border-emerald-500/25 bg-emerald-500/[0.06]'
                      : 'border-emerald-200/80 bg-emerald-50/40'
                    : isDark
                      ? 'border-white/10 bg-white/[0.02] opacity-75'
                      : 'border-slate-200 bg-slate-50/70 opacity-80'
                }`}
              >
                <div className="min-w-0">
                  <div className="text-xs font-semibold truncate">{isZh ? mod.zh : mod.en}</div>
                  <div className={`mt-0.5 text-[10px] leading-snug ${mutedText}`}>{isZh ? mod.descZh : mod.descEn}</div>
                </div>
                <span
                  className={`mt-0.5 inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                    unlocked
                      ? isDark
                        ? 'bg-emerald-500/20 text-emerald-300'
                        : 'bg-emerald-100 text-emerald-700'
                      : isDark
                        ? 'bg-white/10 text-white/50'
                        : 'bg-slate-200 text-slate-600'
                  }`}
                >
                  {unlocked ? <CheckCircle2 size={11} /> : <Lock size={11} />}
                  {unlocked ? (isZh ? '已解锁' : 'Active') : isZh ? '未授权' : 'Locked'}
                </span>
              </div>
            );
          })}
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-1.5 pt-2.5 border-t border-slate-200/60 dark:border-white/10">
          <span className={`text-[11px] font-semibold mr-1 ${mutedText}`}>{isZh ? '基础免费包含：' : 'Base Included:'}</span>
          {BASE_MODULE_LIST.map((b) => (
            <span
              key={b.key}
              className={`rounded-md px-2 py-0.5 text-[10px] font-medium ${
                isDark ? 'bg-white/10 text-white/75' : 'bg-slate-100 text-slate-700'
              }`}
            >
              {isZh ? b.zh : b.en}
            </span>
          ))}
        </div>
      </div>

      {/* Offline License Activation (Admin only) */}
      <div className={`rounded-xl border p-4 ${cardBg}`}>
        <div className="flex flex-wrap items-center justify-between gap-2 mb-2.5">
          <div>
            <div className="text-xs font-bold">{isZh ? '导入离线商业授权 (.lic)' : 'Activate Offline License (.lic)'}</div>
            <p className={`mt-0.5 text-[11px] ${mutedText}`}>
              {isAdmin
                ? isZh
                  ? '选择或粘贴厂商签发的 .lic 证书文本，系统将校验 Ed25519 数字签名后原子生效。'
                  : 'Upload or paste the signed .lic file to verify and activate immediately.'
                : isZh
                  ? '仅系统管理员（Administrator）可导入或更新商业授权证书。'
                  : 'Only Administrators can import or update commercial license files.'}
            </p>
          </div>
          {isAdmin && (
            <>
              <input
                ref={fileInputRef}
                type="file"
                accept=".lic,.json,.txt"
                onChange={handleSelectFile}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold transition-colors ${
                  isDark
                    ? 'border-cyan-400/30 bg-cyan-500/15 text-cyan-300 hover:bg-cyan-500/25'
                    : 'border-blue-200 bg-blue-50 text-blue-700 hover:bg-blue-100'
                }`}
              >
                <Upload size={13} />
                {isZh ? '选择 .lic 文件' : 'Choose .lic File'}
              </button>
            </>
          )}
        </div>

        {isAdmin && (
          <>
            <textarea
              value={licenseInput}
              onChange={(e) => {
                setLicenseInput(e.target.value);
                if (feedback) setFeedback(null);
              }}
              rows={5}
              placeholder='{"format":"nexora-license-v1","alg":"Ed25519","payload":"...","signature":"..."}'
              className={`w-full rounded-lg border p-2.5 font-mono text-[11px] focus:outline-none focus:ring-2 focus:ring-blue-500/30 ${
                isDark
                  ? 'border-white/15 bg-slate-900/70 text-white placeholder:text-white/25'
                  : 'border-slate-200 bg-slate-50/60 text-slate-900 placeholder:text-slate-400'
              }`}
            />
            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2">
              <span className={`inline-flex items-center gap-1 text-[11px] ${mutedText}`}>
                <Clock size={12} />
                {isZh ? '无需重启后端，导入后所有模块权限即时生效' : 'Takes effect immediately with zero restart'}
              </span>
              <button
                type="button"
                disabled={activating || !licenseInput.trim()}
                onClick={() => void handleActivate()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-bold text-white shadow-sm transition-colors hover:bg-blue-700 disabled:opacity-50"
              >
                <ShieldCheck size={14} />
                {activating
                  ? isZh
                    ? '验签激活中...'
                    : 'Verifying...'
                  : isZh
                    ? '验证并激活授权'
                    : 'Verify & Activate'}
              </button>
            </div>
            {feedback && (
              <div
                className={`mt-3 rounded-lg border px-3 py-2 text-xs font-medium ${
                  feedback.type === 'ok'
                    ? isDark
                      ? 'border-emerald-500/30 bg-emerald-500/15 text-emerald-300'
                      : 'border-emerald-200 bg-emerald-50 text-emerald-700'
                    : isDark
                      ? 'border-rose-500/30 bg-rose-500/15 text-rose-300'
                      : 'border-rose-200 bg-rose-50 text-rose-700'
                }`}
              >
                {feedback.text}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
};

export default LicensePanel;
