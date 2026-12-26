import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AlertTriangle, KeyRound, Sparkles, X } from 'lucide-react';
import { useSystem } from '../hooks/useSystem';

interface LicenseBannerProps {
  language: 'zh' | 'en';
}

const LicenseBanner: React.FC<LicenseBannerProps> = ({ language }) => {
  const navigate = useNavigate();
  const { systemInfo, isMinimalRecovery, isExpiredReadonly } = useSystem();
  const [dismissed, setDismissed] = useState(false);
  const lic = systemInfo?.license;
  if (!lic) return null;

  const isZh = language === 'zh';
  const tier = lic.tier || (lic.trial_active ? 'trial' : lic.valid ? 'commercial' : 'free');
  const isTrial = tier === 'trial';
  const isDegraded = Boolean(lic.degraded_to_free || (!lic.valid && tier === 'free'));
  const isExpiringSoon = tier === 'commercial' && typeof lic.days_remaining === 'number' && lic.days_remaining <= 15;
  const mustShow = isMinimalRecovery || isExpiredReadonly || isDegraded;

  if (!isTrial && !mustShow && !isExpiringSoon) return null;
  if (dismissed && !mustShow) return null;

  const isWarning = mustShow || isExpiringSoon;
  const days = lic.days_remaining ?? 0;

  return (
    <div
      role="status"
      className={`flex items-center justify-between gap-3 px-4 py-1.5 text-xs border-b ${
        isWarning
          ? 'bg-amber-50 text-amber-900 border-amber-200 dark:bg-amber-500/15 dark:text-amber-200 dark:border-amber-500/30'
          : 'bg-sky-50 text-sky-900 border-sky-200 dark:bg-sky-500/15 dark:text-sky-200 dark:border-sky-500/30'
      }`}
    >
      <div className="flex items-center gap-2 min-w-0">
        {isWarning ? (
          <AlertTriangle size={14} className="shrink-0 text-amber-600 dark:text-amber-400" />
        ) : (
          <Sparkles size={14} className="shrink-0 text-sky-600 dark:text-sky-400" />
        )}
        <span className="truncate font-medium">
          {isMinimalRecovery
            ? isZh
              ? '系统尚未激活有效授权，当前运行于最小恢复模式，请导入商业授权证书 (.lic)。'
              : 'No active license. Running in minimal recovery mode; import a commercial .lic file.'
            : isExpiredReadonly
              ? isZh
                ? '商业授权已到期，当前运行于只读保护模式（仅 CMDB 只读查询），写入与外部采集已暂停。'
                : 'License expired. Running in read-only mode (CMDB read-only); writes and collection are paused.'
              : isDegraded
                ? isZh
                  ? lic.error_code === 'LICENSE_EXPIRED'
                    ? '商业授权已到期，已自动降级为基础免费版（限 50 台设备），高级模块已锁定。'
                    : '30 天全功能免费试用已结束，当前运行于基础免费版（限 50 台设备），高级模块已锁定。'
                  : 'Trial/License ended. Running in Basic (Free, up to 50 devices); paid modules are locked.'
                : isTrial
                  ? isZh
                    ? `全功能免费试用中 · 剩余 ${days} 天（到期后自动切回基础免费版，高级模块将锁定）`
                    : `30-Day Free Trial active · ${days} day(s) remaining`
                  : isZh
                    ? `商业授权将在 ${days} 天后到期，请提前续费以避免高级模块锁定。`
                    : `Commercial license expires in ${days} day(s).`}
        </span>
      </div>
      <div className="flex items-center gap-2 shrink-0">
        <button
          type="button"
          onClick={() => navigate('/management/license')}
          className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-bold transition-colors ${
            isWarning
              ? 'bg-amber-600 text-white hover:bg-amber-700'
              : 'bg-sky-600 text-white hover:bg-sky-700'
          }`}
        >
          <KeyRound size={12} />
          {mustShow
            ? isZh
              ? '导入授权解锁'
              : 'Activate License'
            : isZh
              ? '查看 / 导入授权'
              : 'Manage License'}
        </button>
        {!mustShow && (
          <button
            type="button"
            aria-label={isZh ? '关闭提示' : 'Dismiss'}
            onClick={() => setDismissed(true)}
            className="rounded p-0.5 opacity-70 hover:opacity-100"
          >
            <X size={14} />
          </button>
        )}
      </div>
    </div>
  );
};

export default LicenseBanner;
