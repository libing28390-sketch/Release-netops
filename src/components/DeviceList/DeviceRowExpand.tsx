import React from 'react';
import type { Device, DeviceConnectionCheckSummary } from '../../types';
import { HEALTH_CFG, CHECK_BADGE, formatCheckTime } from './StatusBadge';
import Sparkline from '../Sparkline';
import { extractSoftwareMajorVersion, getDevicePlatformAdaptation } from '../../utils/platformVersion';

const localizeHealthSummary = (value: unknown, zh: boolean) => {
  const raw = String(value ?? '').trim();
  if (!zh || !raw) return raw;
  if (/^no (?:active )?health issues detected$/i.test(raw) || /^no material health issue is currently detected\.?$/i.test(raw)) {
    return '当前没有发现活动健康问题';
  }
  if (/^fan status indicates a hardware failure$/i.test(raw)) return '风扇状态显示存在硬件故障';
  if (/^power supply status indicates a failure$/i.test(raw)) return '电源状态显示存在故障';
  if (/^no recent telemetry is available for health evaluation$/i.test(raw)) return '暂无近期遥测数据，无法评估健康状态';
  const alertMatch = raw.match(/^(\d+)\s+(critical|major|minor)\s+alert\(s\)\s+(?:are still open|remain active)$/i);
  if (alertMatch) {
    const level = ({ critical: '严重', major: '重要', minor: '一般' } as Record<string, string>)[alertMatch[2].toLowerCase()] || '';
    return `${alertMatch[1]} 条${level}告警未关闭`;
  }
  const flapMatch = raw.match(/^(\d+)\s+interface\(s\)\s+are flapping$/i);
  if (flapMatch) return `${flapMatch[1]} 个接口存在震荡`;
  const utilMatch = raw.match(/^(\d+)\s+interface\(s\)\s+exceed 85% utilization$/i);
  if (utilMatch) return `${utilMatch[1]} 个接口利用率超过 85%`;
  const errMatch = raw.match(/^(\d+)\s+interface\(s\)\s+report errors or discards$/i);
  if (errMatch) return `${errMatch[1]} 个接口存在错包或丢包`;
  const collectorMatch = raw.match(/^collector status is\s+(\S+)$/i);
  if (collectorMatch) return `采集状态异常（${collectorMatch[1]}）`;
  return raw;
};

const complianceLabel = (value: unknown, zh: boolean) => {
  const raw = String(value ?? '').trim().toLowerCase();
  if (!zh) return raw || 'unknown';
  return ({ compliant: '合规', 'non-compliant': '不合规', unknown: '未知', } as Record<string, string>)[raw] || String(value ?? '未知');
};

interface DeviceRowExpandProps { device: Device; language: string; deviceConnectionChecks: Record<string, DeviceConnectionCheckSummary>;}

const DeviceRowExpand: React.FC<DeviceRowExpandProps> = ({device, language, deviceConnectionChecks,}) => {
  const zh = language === 'zh';
  const check = deviceConnectionChecks[device.id];
  const badge = check ? (CHECK_BADGE[check.status] || CHECK_BADGE.fail) : null;
  const h = HEALTH_CFG[device.health_status || 'unknown'] || HEALTH_CFG.unknown;
  const healthScore = device.health_score;
  const hasHealthScore = device.health_score_available === true && healthScore !== null && healthScore !== undefined && Number.isFinite(Number(healthScore));
  const actualSoftwareMajor = extractSoftwareMajorVersion(device.version);
  const adaptation = getDevicePlatformAdaptation(device, zh ? 'zh' : 'en');
  const bindingMismatch = adaptation.explicit && actualSoftwareMajor !== null && adaptation.major !== null && actualSoftwareMajor !== adaptation.major;
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-x-6 gap-y-3 px-4 sm:px-6 py-4 bg-black/[.015] dark:bg-white/[.02] border-t border-black/4 dark:border-white/6 text-[11px]">
      {/* Col 1: Hardware */}
      <div>
        <span className="text-[9px] uppercase tracking-wider font-semibold text-black/30 dark:text-white/25 block mb-1.5"> {zh ? '硬件' : 'Hardware'} </span>
        <div className="space-y-0.5">
          <p className="text-black/65 dark:text-white/65"> {zh ? '型号' : 'Model'}: <span className="font-medium">{device.model || (zh ? '待核验' : 'Unverified')}</span> </p>
          <p className="text-black/65 dark:text-white/65"> SN: <span className="font-mono font-medium">{device.sn || 'N/A'}</span> </p>
          <p className="text-black/65 dark:text-white/65"> {zh ? '运行时间' : 'Uptime'}: <span className="font-medium">{device.uptime || 'N/A'}</span> </p>
        </div>
      </div>
      {/* Col 2: Software */}
      <div>
        <span className="text-[9px] uppercase tracking-wider font-semibold text-black/30 dark:text-white/25 block mb-1.5"> {zh ? '软件' : 'Software'} </span>
        <div className="space-y-0.5">
          <p className="text-black/65 dark:text-white/65">
            {zh ? '设备软件' : 'Device software'}: <span className="font-medium">{device.version || 'N/A'}</span>
            {actualSoftwareMajor !== null && <span className="ml-1 text-black/40 dark:text-white/35">(V{actualSoftwareMajor})</span>}
          </p>
          <p className={`truncate ${bindingMismatch ? 'text-amber-700 dark:text-amber-300' : 'text-cyan-700 dark:text-cyan-300'}`} title={adaptation.label || (zh ? '待自动识别' : 'Awaiting detection')}>
              {adaptation.explicit ? (zh ? '解析驱动' : 'Parser driver') : (zh ? '默认解析驱动' : 'Default driver')}: <span className="font-medium">{adaptation.label || (zh ? '待自动识别' : 'Awaiting detection')}</span>
              {adaptation.version && !['common', 'unknown'].includes(adaptation.version.toLowerCase()) && <span className="ml-1 font-semibold">({adaptation.version.toUpperCase()})</span>}
              {bindingMismatch && <span className="ml-1 font-semibold">· {zh ? '版本不一致' : 'Mismatch'}</span>}
          </p>
          <p className="text-black/65 dark:text-white/65"> {zh ? '协议' : 'Method'}: <span className="font-medium uppercase">{device.connection_method || 'ssh'}</span> </p>
          <p className="text-black/65 dark:text-white/65">
            {zh ? '合规' : 'Compliance'}:
            <span className={`ml-1 font-medium ${
              device.compliance === 'compliant' ? 'text-emerald-600 dark:text-emerald-400'
              : device.compliance === 'non-compliant' ? 'text-red-500 dark:text-red-400'
              : 'text-black/40 dark:text-white/40'
            }`}>
              {complianceLabel(device.compliance, zh)}
            </span>
          </p>
        </div>
      </div>
      {/* Col 3: Health */}
      <div>
        <span className="text-[9px] uppercase tracking-wider font-semibold text-black/30 dark:text-white/25 block mb-1.5"> {zh ? '健康详情' : 'Health Detail'} </span>
        <p className="text-black/65 dark:text-white/65">
          {zh ? '评分' : 'Score'}: <span className="font-semibold">{hasHealthScore ? Math.max(0, Math.min(100, Number(healthScore))) : (zh ? '暂无数据' : 'Unavailable')}</span>
          <span className={`ml-1.5 inline-flex items-center px-1.5 py-0.5 rounded border text-[9px] font-bold uppercase ${h.bg} ${h.border} ${h.text}`}>
            {zh ? h.labelZh : h.labelEn}
          </span>
        </p>
        <p className="text-black/45 dark:text-white/40 mt-0.5 line-clamp-2"> {localizeHealthSummary(device.health_summary, zh) || (zh ? '暂无摘要' : 'No summary')} </p>
        <div className="flex gap-3 mt-1 text-[10px] text-black/40 dark:text-white/35">
          <span>{zh ? '告警' : 'Alerts'} {Number(device.open_alert_count || 0)}</span>
          <span>{zh ? '接口Down' : 'IF Down'} {Number(device.interface_down_count || 0)}</span>
        </div>
      </div>
      {/* Col 4: Trends & Uptime */}
      <div>
        <span className="text-[9px] uppercase tracking-wider font-semibold text-black/30 dark:text-white/25 block mb-1.5"> {zh ? '趋势' : 'Trends'} </span>
        {device.cpu_history && device.cpu_history.length > 0 ? (
          <>
            <div className="flex items-center gap-2 mb-1.5">
              <span className="text-[9px] font-semibold text-black/40 dark:text-white/40 w-8">CPU</span>
              <Sparkline data={device.cpu_history} color="#00bceb" />
            </div>
            <div className="flex items-center gap-2">
              <span className="text-[9px] font-semibold text-black/40 dark:text-white/40 w-8">MEM</span>
              <Sparkline data={device.memory_history || []} color="#10b981" />
            </div>
          </>
        ) : (
          <p className="text-[10px] text-black/20 dark:text-white/15">{zh ? '暂无趋势数据' : 'No trend data'}</p>
        )}
        {check && badge && (
          <div className="mt-1.5 flex items-center gap-1.5">
            <span className={`inline-flex items-center px-1.5 py-0.5 rounded border text-[9px] font-bold uppercase ${badge.cls}`}>
              {zh ? badge.zh : badge.en}
            </span>
            <span className="text-[9px] text-black/30 dark:text-white/25"> {formatCheckTime(check.checked_at, language)} </span>
          </div>
        )}
      </div>
    </div>
  );
};

export default DeviceRowExpand;

