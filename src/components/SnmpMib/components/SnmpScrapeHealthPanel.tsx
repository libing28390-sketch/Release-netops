import React from 'react';
import { AlertTriangle, ArrowRight, CheckCircle2, Clock, HelpCircle, Lightbulb, ShieldAlert, XCircle } from 'lucide-react';
import { useIsMobile } from '../../../hooks/useIsMobile';

export interface ScrapeHealthStage {
  stage_no: number;
  key: string;
  title: string;
  status: 'ok' | 'warn' | 'error' | 'unknown';
  summary: string;
  metric_text: string;
}

export interface ScrapeHealthVerdict {
  level: 'ok' | 'warn' | 'error';
  bottleneck_stage: number | null;
  headline: string;
  plain_reason: string;
  steps: string[];
}

export interface ScrapeHealthModuleRow {
  module: string;
  module_label: string;
  up: number;
  duration_s: number | null;
  timeout_s: number | null;
  timeout_ratio_pct: number | null;
  samples: number | null;
  response_bytes: number | null;
  availability_1h_pct: number | null;
}

export interface ScrapeHealthResult {
  device_id: string;
  hostname: string;
  ip_address: string;
  status: 'ok' | 'warn' | 'error' | 'not_scheduled' | 'unavailable';
  message: string;
  stages: ScrapeHealthStage[];
  verdict: ScrapeHealthVerdict | null;
  modules: ScrapeHealthModuleRow[];
  evaluated_at: string;
}

interface SnmpScrapeHealthPanelProps {
  zh: boolean;
  loading: boolean;
  error: string;
  result: ScrapeHealthResult | null;
}

const formatBytes = (bytes: number | null): string => {
  if (bytes === null || bytes === undefined) return '—';
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
};

const stagePalette = (status: ScrapeHealthStage['status']) => {
  if (status === 'error') {
    return {
      card: 'border-rose-300 bg-rose-50/70 dark:border-rose-800/70 dark:bg-rose-950/30',
      badge: 'bg-rose-100 text-rose-700 dark:bg-rose-900/60 dark:text-rose-200',
      icon: XCircle,
      iconColor: 'text-rose-600 dark:text-rose-400',
      label: '异常瓶颈',
    };
  }
  if (status === 'warn') {
    return {
      card: 'border-amber-300 bg-amber-50/70 dark:border-amber-800/70 dark:bg-amber-950/30',
      badge: 'bg-amber-100 text-amber-800 dark:bg-amber-900/60 dark:text-amber-200',
      icon: AlertTriangle,
      iconColor: 'text-amber-600 dark:text-amber-400',
      label: '偏慢 / 抖动',
    };
  }
  if (status === 'unknown') {
    return {
      card: 'border-slate-200 bg-slate-50/70 dark:border-white/10 dark:bg-white/[.03]',
      badge: 'bg-slate-100 text-slate-600 dark:bg-white/10 dark:text-slate-300',
      icon: HelpCircle,
      iconColor: 'text-slate-500 dark:text-slate-400',
      label: '暂无样本',
    };
  }
  return {
    card: 'border-emerald-200/90 bg-emerald-50/50 dark:border-emerald-800/60 dark:bg-emerald-950/20',
    badge: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/60 dark:text-emerald-200',
    icon: CheckCircle2,
    iconColor: 'text-emerald-600 dark:text-emerald-400',
    label: '正常',
  };
};

export const SnmpScrapeHealthPanel: React.FC<SnmpScrapeHealthPanelProps> = ({ zh, loading, error, result }) => {
  const isMobile = useIsMobile();
  if (error) {
    return (
      <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-700 dark:border-rose-900/60 dark:bg-rose-950/30 dark:text-rose-200">
        {error}
      </div>
    );
  }
  if (loading) {
    return (
      <div className="mt-3 flex items-center justify-center gap-2 rounded-lg border border-black/8 bg-white/60 py-10 text-xs text-black/55 dark:border-white/10 dark:bg-white/[.02] dark:text-white/55">
        <Clock size={14} className="animate-spin" />
        {zh ? '正在从时序库拉取该设备的 4 阶段采集健康数据…' : 'Analyzing 4-stage SNMP scrape health from VictoriaMetrics…'}
      </div>
    );
  }
  if (!result) {
    return (
      <div className="mt-3 rounded-lg border border-dashed border-black/10 bg-white/40 px-4 py-8 text-center text-xs text-black/50 dark:border-white/10 dark:bg-white/[.02] dark:text-white/50">
        {zh
          ? '选择设备后点击右上角「开始采集健康诊断」，自动分析哪一个阶段慢或失败，并给出通俗排查步骤。'
          : 'Select a device and click “Run scrape health diagnosis” to locate slow/failing stages with plain troubleshooting steps.'}
      </div>
    );
  }
  if (result.status === 'not_scheduled' || result.status === 'unavailable') {
    return (
      <div className="mt-3 flex items-start gap-2.5 rounded-lg border border-amber-200 bg-amber-50/80 px-4 py-3.5 text-xs text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-100">
        <ShieldAlert size={16} className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" />
        <div>
          <p className="font-semibold">{result.status === 'unavailable' ? (zh ? '无法获取采集健康数据' : 'Metrics unavailable') : (zh ? '尚未发现该设备的采集记录' : 'No scrape records yet')}</p>
          <p className="mt-1 leading-5 opacity-85">{result.message}</p>
        </div>
      </div>
    );
  }

  const verdict = result.verdict;
  const verdictTone = verdict?.level === 'error'
    ? 'border-rose-300 bg-rose-50/80 text-rose-950 dark:border-rose-800/70 dark:bg-rose-950/35 dark:text-rose-100'
    : verdict?.level === 'warn'
      ? 'border-amber-300 bg-amber-50/80 text-amber-950 dark:border-amber-800/70 dark:bg-amber-950/35 dark:text-amber-100'
      : 'border-emerald-300 bg-emerald-50/70 text-emerald-950 dark:border-emerald-800/70 dark:bg-emerald-950/25 dark:text-emerald-100';

  return (
    <div className="mt-3 space-y-3.5">
      {verdict && (
        <div className={`rounded-xl border p-4 ${verdictTone}`}>
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="flex items-start gap-2.5">
              <Lightbulb size={18} className="mt-0.5 shrink-0" />
              <div>
                <p className="text-sm font-bold">{verdict.headline}</p>
                <p className="mt-1 text-xs leading-5 opacity-90">{verdict.plain_reason}</p>
              </div>
            </div>
            {verdict.bottleneck_stage !== null && (
              <span className="shrink-0 rounded-full bg-black/10 px-2.5 py-0.5 text-[11px] font-semibold dark:bg-white/15">
                {zh ? `主要瓶颈：第 ${verdict.bottleneck_stage} 阶段` : `Bottleneck: Stage ${verdict.bottleneck_stage}`}
              </span>
            )}
          </div>
          {verdict.steps.length > 0 && (
            <div className="mt-3 rounded-lg bg-white/75 p-3 dark:bg-black/25">
              <p className="text-[11px] font-semibold uppercase tracking-wide opacity-75">
                {zh ? '建议排查步骤' : 'Recommended troubleshooting steps'}
              </p>
              <ol className="mt-1.5 list-decimal space-y-1 pl-4 text-xs leading-5">
                {verdict.steps.map((step, idx) => (
                  <li key={idx}>{step}</li>
                ))}
              </ol>
            </div>
          )}
        </div>
      )}

      <div>
        <p className="mb-2 text-xs font-semibold text-black/75 dark:text-white/80">
          {zh ? '四阶段采集链路诊断（从左到右定位卡点）' : '4-Stage SNMP Collection Pipeline'}
        </p>
        <div className="grid grid-cols-1 gap-2.5 lg:grid-cols-4">
          {result.stages.map((stage, idx) => {
            const palette = stagePalette(stage.status);
            const Icon = palette.icon;
            const isBottleneck = verdict?.bottleneck_stage === stage.stage_no;
            return (
              <div key={stage.key} className="relative flex items-stretch gap-2">
                <div className={`flex-1 rounded-xl border p-3 transition ${palette.card} ${isBottleneck ? 'ring-2 ring-rose-500/50 dark:ring-rose-400/50' : ''}`}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-xs font-bold text-black/85 dark:text-white/90">
                      <Icon size={14} className={palette.iconColor} />
                      {stage.stage_no}. {stage.title}
                    </span>
                    <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${palette.badge}`}>
                      {palette.label}
                    </span>
                  </div>
                  <p className="mt-2 font-mono text-[11px] font-semibold text-black/80 dark:text-white/85">
                    {stage.metric_text}
                  </p>
                  <p className="mt-1 text-[11px] leading-4 text-black/65 dark:text-white/65">
                    {stage.summary}
                  </p>
                </div>
                {idx < result.stages.length - 1 && (
                  <div className="hidden items-center text-black/25 dark:text-white/25 lg:flex" aria-hidden="true">
                    <ArrowRight size={14} />
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {result.modules.length > 0 && (
        <div className="overflow-hidden rounded-xl border border-black/8 bg-white/75 dark:border-white/10 dark:bg-white/[.02]">
          <div className="border-b border-black/6 px-3.5 py-2 text-xs font-semibold text-black/75 dark:border-white/8 dark:text-white/80">
            {zh ? `该设备各采集模块明细（共 ${result.modules.length} 个）` : `Per-Module Scrape Breakdown (${result.modules.length})`}
          </div>
          {isMobile ? (
            <div className="divide-y divide-black/6 dark:divide-white/8">
              {result.modules.map((mod) => {
                const ratio = mod.timeout_ratio_pct ?? 0;
                const ratioCls = ratio >= 90 ? 'font-bold text-rose-600 dark:text-rose-400'
                  : ratio >= 70 ? 'font-semibold text-amber-600 dark:text-amber-400'
                    : 'text-emerald-700 dark:text-emerald-400';
                return (
                  <div key={mod.module} className="space-y-2 p-3 text-xs">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="truncate font-semibold text-black/85 dark:text-white/90">{mod.module_label}</div>
                        {mod.module_label !== mod.module && (
                          <div className="truncate font-mono text-[10px] text-black/45 dark:text-white/45">{mod.module}</div>
                        )}
                      </div>
                      <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${mod.up === 1 ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/50 dark:text-emerald-300' : 'bg-rose-100 text-rose-700 dark:bg-rose-900/50 dark:text-rose-300'}`}>
                        {mod.up === 1 ? (zh ? '正常' : 'UP') : (zh ? '失败' : 'DOWN')}
                      </span>
                    </div>
                    <div className="grid grid-cols-2 gap-2 rounded-lg bg-black/[.025] p-2 font-mono text-[11px] dark:bg-white/[.03]">
                      <div>
                        <span className="block font-sans text-[10px] text-black/45 dark:text-white/45">{zh ? '耗时 / 上限' : 'Duration'}</span>
                        {mod.duration_s !== null ? `${mod.duration_s.toFixed(2)}s` : '—'} / {mod.timeout_s !== null ? `${mod.timeout_s}s` : '—'}
                      </div>
                      <div className={ratioCls}>
                        <span className="block font-sans text-[10px] font-normal text-black/45 dark:text-white/45">{zh ? '超时占比' : 'Timeout %'}</span>
                        {mod.timeout_ratio_pct !== null ? `${mod.timeout_ratio_pct.toFixed(1)}%` : '—'}
                      </div>
                      <div>
                        <span className="block font-sans text-[10px] text-black/45 dark:text-white/45">{zh ? '样本 / 响应体' : 'Samples / Size'}</span>
                        {mod.samples ?? '—'} · {formatBytes(mod.response_bytes)}
                      </div>
                      <div>
                        <span className="block font-sans text-[10px] text-black/45 dark:text-white/45">{zh ? '近1h可用率' : '1h Avail'}</span>
                        {mod.availability_1h_pct !== null ? `${mod.availability_1h_pct.toFixed(1)}%` : '—'}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
          <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-black/6 text-[11px] text-black/50 dark:border-white/8 dark:text-white/50">
                <th className="px-3.5 py-2 font-medium">{zh ? '采集模块' : 'Module'}</th>
                <th className="px-3 py-2 font-medium">{zh ? '状态' : 'State'}</th>
                <th className="px-3 py-2 font-medium">{zh ? '耗时 / 超时上限' : 'Duration / Timeout'}</th>
                <th className="px-3 py-2 font-medium">{zh ? '超时占比' : 'Timeout %'}</th>
                <th className="px-3 py-2 font-medium">{zh ? '样本数' : 'Samples'}</th>
                <th className="px-3 py-2 font-medium">{zh ? '响应体' : 'Payload'}</th>
                <th className="px-3 py-2 font-medium">{zh ? '近1h可用率' : '1h Avail'}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-black/6 dark:divide-white/8">
              {result.modules.map((mod) => {
                const ratio = mod.timeout_ratio_pct ?? 0;
                const ratioCls = ratio >= 90 ? 'font-bold text-rose-600 dark:text-rose-400'
                  : ratio >= 70 ? 'font-semibold text-amber-600 dark:text-amber-400'
                    : 'text-emerald-700 dark:text-emerald-400';
                return (
                  <tr key={mod.module} className="hover:bg-black/[.02] dark:hover:bg-white/[.03]">
                    <td className="px-3.5 py-2 font-medium text-black/85 dark:text-white/90">
                      <div>{mod.module_label}</div>
                      {mod.module_label !== mod.module && (
                        <div className="font-mono text-[10px] text-black/45 dark:text-white/45">{mod.module}</div>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${mod.up === 1 ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/50 dark:text-emerald-300' : 'bg-rose-100 text-rose-700 dark:bg-rose-900/50 dark:text-rose-300'}`}>
                        {mod.up === 1 ? (zh ? '正常' : 'UP') : (zh ? '失败' : 'DOWN')}
                      </span>
                    </td>
                    <td className="px-3 py-2 font-mono tabular-nums">
                      {mod.duration_s !== null ? `${mod.duration_s.toFixed(2)}s` : '—'}
                      <span className="text-black/40 dark:text-white/40"> / {mod.timeout_s !== null ? `${mod.timeout_s}s` : '—'}</span>
                    </td>
                    <td className={`px-3 py-2 font-mono tabular-nums ${ratioCls}`}>
                      {mod.timeout_ratio_pct !== null ? `${mod.timeout_ratio_pct.toFixed(1)}%` : '—'}
                    </td>
                    <td className="px-3 py-2 font-mono tabular-nums">{mod.samples ?? '—'}</td>
                    <td className="px-3 py-2 font-mono tabular-nums">{formatBytes(mod.response_bytes)}</td>
                    <td className="px-3 py-2 font-mono tabular-nums">
                      {mod.availability_1h_pct !== null ? `${mod.availability_1h_pct.toFixed(1)}%` : '—'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          </div>
          )}
        </div>
      )}
    </div>
  );
};
