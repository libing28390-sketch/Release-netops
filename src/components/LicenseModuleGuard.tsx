import React, { useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Check, Copy, KeyRound, LayoutDashboard, Lock } from 'lucide-react';
import { useSystem } from '../hooks/useSystem';
import {
  BASE_MODULE_LIST,
  PAID_MODULE_BY_KEY,
  formatLicenseErrorMessage,
  resolveFirstPermittedRoute,
  resolveRouteModule,
} from '../domain/licenseModules';

interface LicenseModuleGuardProps {
  language: 'zh' | 'en';
  children: React.ReactNode;
}

const LicenseModuleGuard: React.FC<LicenseModuleGuardProps> = ({ language, children }) => {
  const location = useLocation();
  const navigate = useNavigate();
  const { systemInfo, loading, hasModule, isReadOnlyModule, isMinimalRecovery, isExpiredReadonly } = useSystem();
  const [copied, setCopied] = useState(false);

  const requiredModule = resolveRouteModule(location.pathname);
  const isZh = language === 'zh';

  if (requiredModule && loading && !systemInfo) {
    return (
      <div role="status" className="flex flex-1 items-center justify-center p-6 text-xs text-[var(--muted-text)]">
        {isZh ? '正在校验授权权限…' : 'Checking license entitlements…'}
      </div>
    );
  }

  const moduleAllowed = requiredModule
    ? (hasModule(requiredModule) || isReadOnlyModule(requiredModule))
    : true;
  if (!requiredModule || moduleAllowed) {
    return <>{children}</>;
  }

  const lic = systemInfo?.license;
  const baseMeta = BASE_MODULE_LIST.find((m) => m.key === requiredModule);
  const meta = PAID_MODULE_BY_KEY[requiredModule] || baseMeta;
  const moduleName = meta ? (isZh ? meta.zh : meta.en) : requiredModule.toUpperCase();
  const moduleDesc = meta ? (isZh ? meta.descZh : meta.descEn) : '';
  const reason = isMinimalRecovery
    ? formatLicenseErrorMessage(lic?.error_code || 'LICENSE_RECOVERY_MODE', lic?.error, isZh)
    : isExpiredReadonly
      ? formatLicenseErrorMessage(lic?.error_code || 'LICENSE_EXPIRED_READONLY', lic?.error, isZh)
      : lic?.degraded_to_free
        ? formatLicenseErrorMessage(lic.error_code, lic.error, isZh)
        : isZh
          ? `当前商业授权未包含「${moduleName}」模块，如需使用请升级授权证书。`
          : `Your active license does not include "${moduleName}".`;
  const fallbackRoute = resolveFirstPermittedRoute({
    hasModule,
    isReadOnlyModule,
    isMinimalRecovery,
    isExpiredReadonly,
  });

  const handleCopyMid = async () => {
    if (!lic?.machine_id) return;
    try {
      await navigator.clipboard.writeText(lic.machine_id);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      /* noop */
    }
  };

  return (
    <div className="flex flex-1 items-center justify-center overflow-auto p-6 bg-[var(--app-bg)]">
      <div className="w-full max-w-lg rounded-2xl border border-[var(--header-border)] bg-[var(--card-bg)] p-7 shadow-sm text-center">
        <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-amber-500/12 text-amber-600 dark:text-amber-400">
          <Lock size={28} />
        </div>
        <h2 className="text-lg font-bold text-[var(--text-primary)]">
          {isZh ? `${moduleName} 未授权` : `${moduleName} Locked`}
        </h2>
        {moduleDesc && (
          <p className="mt-1.5 text-xs text-[var(--muted-text)]">{moduleDesc}</p>
        )}
        <div className="mt-4 rounded-xl border border-amber-200/80 bg-amber-50/70 px-4 py-3 text-xs leading-relaxed text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
          {reason}
        </div>
        {lic?.machine_id && (
          <div className="mt-4 flex items-center justify-center gap-2 text-xs">
            <span className="text-[var(--muted-text)]">{isZh ? '本机机器码：' : 'Machine ID:'}</span>
            <code className="rounded-md border border-[var(--header-border)] bg-[var(--sidebar-bg)] px-2 py-1 font-mono font-semibold text-[var(--text-primary)]">
              {lic.machine_id}
            </code>
            <button
              type="button"
              onClick={handleCopyMid}
              className="inline-flex items-center gap-1 rounded-md border border-[var(--header-border)] px-2 py-1 font-medium text-[var(--muted-text)] hover:text-[var(--text-primary)]"
            >
              {copied ? <Check size={12} className="text-emerald-500" /> : <Copy size={12} />}
              {copied ? (isZh ? '已复制' : 'Copied') : isZh ? '复制' : 'Copy'}
            </button>
          </div>
        )}
        <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
          <button
            type="button"
            onClick={() => navigate('/management/license')}
            className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm transition-colors hover:bg-blue-700"
          >
            <KeyRound size={14} />
            {isZh ? '前往授权管理激活 (.lic)' : 'Open License Management'}
          </button>
          {fallbackRoute !== '/management/license' && (
            <button
              type="button"
              onClick={() => navigate(fallbackRoute)}
              className="inline-flex items-center gap-2 rounded-xl border border-[var(--header-border)] px-4 py-2.5 text-xs font-semibold text-[var(--text-primary)] hover:bg-[var(--sidebar-bg)]"
            >
              <LayoutDashboard size={14} />
              {isZh ? '返回可用首页' : 'Back to Available Home'}
            </button>
          )}
        </div>
      </div>
    </div>
  );
};

export default LicenseModuleGuard;
