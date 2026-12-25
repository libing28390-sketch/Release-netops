import React, { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeftRight, ExternalLink, Gauge, Link2, Network, Pencil, Save, ShieldCheck, X } from 'lucide-react';
import { Area, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { WanCircuitHistoryResponse, WanCircuitItem, WanCircuitSlaPolicyPayload, WanCircuitSlaResponse, WanProbeHistoryPoint, WanProbeHistorySource } from '../../types/wan-circuits';
import { alertPanelClass } from '../shared';
import { ActionButton, ActionLink } from '../ui/ActionIconButton';
import { ErrorState, ForbiddenState, LoadingState } from './WanCircuitStates';
import { circuitBusinessPurposeLabel, circuitHealthReasonLabel, circuitServiceTypeLabel, circuitSeverityClass, circuitStatusBadgeClass, circuitStatusLabel } from './WanCircuitTable';
import type { WanEndpointRole, WanManagementDomain } from '../../types/wan-circuits';

interface Props {
  item: WanCircuitItem | null;
  history: WanCircuitHistoryResponse | null;
  sla: WanCircuitSlaResponse | null;
  language: 'zh' | 'en';
  loading?: boolean;
  historyLoading?: boolean;
  slaLoading?: boolean;
  historyError?: string;
  slaError?: string;
  error?: string;
  forbidden?: boolean;
  canEdit: boolean;
  onRetry?: () => void;
  onSaveSlaPolicy?: (payload: WanCircuitSlaPolicyPayload) => Promise<void>;
  savingSlaPolicy?: boolean;
  historyMinutes?: number;
  onHistoryMinutesChange?: (minutes: number) => void;
  loadProbeHistory?: (source: WanProbeHistorySource, id: string, minutes: number, signal: AbortSignal) => Promise<WanProbeHistoryPoint[]>;
}

const safeExternalUrl = (value?: string | null) => {
  if (!value) return null;
  try {
    const url = new URL(value, window.location.origin);
    if (url.protocol === 'http:' || url.protocol === 'https:') return url.toString();
  } catch { /* invalid links stay hidden */ }
  return null;
};

const formatDate = (value?: string | null, zh = true) => value ? new Date(value).toLocaleString(zh ? 'zh-CN' : 'en-US') : '--';
const formatPercent = (value?: number | null) => value == null ? '--' : `${Number(value).toFixed(2)}%`;
const formatRateMbps = (value?: number | null) => value == null || !Number.isFinite(Number(value)) ? '--' : `${(Number(value) / 1_000_000).toFixed(Number(value) >= 10_000_000 ? 1 : 2)} Mbps`;
const historyRanges = [[15, '15 分钟', '15m'], [60, '1 小时', '1h'], [360, '6 小时', '6h'], [1440, '24 小时', '24h']] as const;
const formatSignal = (value: string | null | undefined, zh: boolean) => {
  const raw = String(value || '').trim();
  if (!raw) return zh ? '未知' : 'Unknown';
  const normalized = raw.toLowerCase().replace(/[\s-]+/g, '_');
  const labels: Record<string, string> = {
    unknown: zh ? '未知' : 'Unknown', up: 'UP', down: 'DOWN',
    success: zh ? '成功' : 'Success', partial: zh ? '部分成功' : 'Partial', failed: zh ? '失败' : 'Failed',
    timeout: zh ? '超时' : 'Timeout', unsupported: zh ? '不支持' : 'Unsupported', not_configured: zh ? '未配置' : 'Not configured',
    auth_failed: zh ? '认证失败' : 'Authentication failed', device_unreachable: zh ? '设备不可达' : 'Device unreachable',
    interface_not_found: zh ? '未找到接口' : 'Interface not found', testing: zh ? '测试中' : 'Testing',
    dormant: zh ? '休眠' : 'Dormant', lower_layer_down: zh ? '下层链路关闭' : 'Lower layer down',
    not_present: zh ? '接口不存在' : 'Not present', administratively_down: zh ? '管理关闭' : 'Administratively down',
  };
  return labels[normalized] || raw;
};
const slaReasonLabel = (error: string | undefined, sla: WanCircuitSlaResponse | null, zh: boolean) => {
  if (error) return error;
  const reasonCode = sla?.reason_code || '';
  if (zh) {
    const labels: Record<string, string> = {
      policy_not_configured: '未配置 SLA 策略，当前无法计算 SLA 覆盖。',
      no_completed_slots: 'SLA 策略已配置，但统计窗口内没有完成的可用性探测时段。请检查探针绑定、执行器和路径核验。',
      path_evidence_not_sla_eligible: '探测结果未验证实际线路路径，不能作为 SLA 证据。',
      path_evidence_unavailable: '没有可用的线路路径核验证据，探测结果不能计入 SLA。',
      path_evidence_unsupported: '当前探测执行器不支持线路路径核验，探测结果不能计入 SLA。',
      path_evidence_invalid: '线路路径核验证据已失效或与当前配置不匹配。',
      unknown_slots_or_insufficient_coverage: '存在未知采样时段或覆盖不足，暂不能得出可靠的 SLA 结论。',
      policy_and_coverage_unavailable: 'SLA 策略和有效覆盖数据均不可用。',
    };
    return labels[reasonCode] || sla?.reason || (reasonCode ? `SLA 原因：${reasonCode}` : '后端未提供覆盖原因');
  }
  return sla?.reason || reasonCode || 'No coverage reason supplied by API';
};
type PolicyForm = {
  availability_target_pct: string;
  latency_target_ms: string;
  loss_target_pct: string;
  measurement_window_days: string;
  minimum_coverage_pct: string;
  minimum_rtt_samples: string;
  minimum_loss_packets: string;
  availability_rule: 'any_success' | 'all_success';
  timezone: string;
  maintenance_excluded: boolean;
};
const defaultPolicyForm = (sla: WanCircuitSlaResponse | null): PolicyForm => {
  const policy = sla?.policy;
  return {
    availability_target_pct: String(policy?.availability_target_pct ?? 99.9), latency_target_ms: policy?.latency_target_ms == null ? '' : String(policy.latency_target_ms), loss_target_pct: policy?.loss_target_pct == null ? '' : String(policy.loss_target_pct),
    measurement_window_days: String(policy?.measurement_window_days ?? 30), minimum_coverage_pct: String(policy?.minimum_coverage_pct ?? 99), minimum_rtt_samples: String(policy?.minimum_rtt_samples ?? 100), minimum_loss_packets: String(policy?.minimum_loss_packets ?? 1000), availability_rule: policy?.availability_rule ?? 'any_success', timezone: policy?.timezone ?? 'Asia/Shanghai', maintenance_excluded: policy?.maintenance_excluded ?? false,
  };
};

export const WanCircuitDetail: React.FC<Props> = ({ item, history, sla, language, loading, historyLoading, slaLoading, historyError, slaError, error, forbidden, canEdit, onRetry, onSaveSlaPolicy, savingSlaPolicy, historyMinutes = 1440, onHistoryMinutesChange, loadProbeHistory }) => {
  const zh = language === 'zh';
  const chartData = useMemo(() => {
    const points = new Map<number, Record<string, number | string | null>>();
    const sides = history?.endpoint_history ?? { A: history?.history ?? [], Z: [] };
    for (const side of ['A', 'Z'] as const) {
      const endpoint = item?.endpoints?.find((entry) => entry.side === side);
      if (endpoint?.endpoint_type === 'unmanaged') continue;
      for (const sample of sides[side]) {
        const time = Date.parse(sample.sampled_at);
        if (!Number.isFinite(time)) continue;
        const values = points.get(time) ?? { time };
        const [received, sent] = endpoint?.counter_orientation === 'reversed' ? [sample.upload_bps, sample.download_bps] : [sample.download_bps, sample.upload_bps];
        values[`${side}Received`] = received == null ? null : received / 1_000_000;
        values[`${side}Sent`] = sent == null ? null : sent / 1_000_000;
        values[`${side}Quality`] = sample.collection_status || '';
        values[`${side}OutErrors`] = sample.out_error_rate ?? null;
        values[`${side}InErrors`] = sample.in_error_rate ?? null;
        values[`${side}OutDiscards`] = sample.out_discard_rate ?? null;
        values[`${side}InDiscards`] = sample.in_discard_rate ?? null;
        points.set(time, values);
      }
    }
    const ordered = [...points.entries()].sort(([left], [right]) => left - right);
    const step = Math.max(1, history?.resolution || 60) * 1_000;
    for (const side of ['A', 'Z'] as const) {
      let previous: number | undefined;
      for (const [time, point] of ordered) {
        if (point[`${side}Quality`] === undefined) continue;
        if (previous !== undefined && time - previous > step * 1.5) {
          const gapTime = previous + step;
          const gap = points.get(gapTime) ?? { time: gapTime };
          for (const suffix of ['Received', 'Sent', 'OutErrors', 'InErrors', 'OutDiscards', 'InDiscards']) {
            gap[`${side}${suffix}`] = null;
          }
          points.set(gapTime, gap);
        }
        previous = time;
      }
    }
    return [...points.entries()].sort(([left], [right]) => left - right).map(([, point]) => point);
  }, [history, item?.endpoints]);
  const [showPacketCounters, setShowPacketCounters] = useState(false);
  const trafficSeries = (['A', 'Z'] as const).flatMap((side) => {
    const prefix = zh ? `${side} 端` : `${side} endpoint`;
    const packets = zh ? '包/秒' : 'pkts/s';
    return [
      { key: `${side}Sent`, label: (side === 'A' ? 'A → Z · ' : 'Z → A · ') + prefix + (zh ? '出' : ' egress'), color: side === 'A' ? '#2563eb' : '#d97706', unit: 'Mbps', axis: 'traffic' },
      { key: `${side}Received`, label: (side === 'A' ? 'Z → A · ' : 'A → Z · ') + prefix + (zh ? '入' : ' ingress'), color: side === 'A' ? '#16a34a' : '#0891b2', unit: 'Mbps', axis: 'traffic' },
      { key: `${side}OutErrors`, label: prefix + (zh ? '出方向错误包' : ' outbound errors'), color: '#ea580c', unit: packets, axis: 'packets' },
      { key: `${side}InErrors`, label: prefix + (zh ? '入方向错误包' : ' inbound errors'), color: '#dc2626', unit: packets, axis: 'packets' },
      { key: `${side}OutDiscards`, label: prefix + (zh ? '出方向丢弃包' : ' outbound discards'), color: '#c2410c', unit: packets, axis: 'packets' },
      { key: `${side}InDiscards`, label: prefix + (zh ? '入方向丢弃包' : ' inbound discards'), color: '#7c3aed', unit: packets, axis: 'packets' },
    ].map((series) => ({ ...series, side }));
  });
  const hasPacketIssues = chartData.some((sample) => trafficSeries.some((s) => s.axis === 'packets' && Number(sample[s.key] || 0) > 0));
  const visibleSeries = useMemo(() => trafficSeries.filter((s) => showPacketCounters || s.axis === 'traffic'), [trafficSeries, showPacketCounters]);
  const hasTrafficData = chartData.some((sample) => trafficSeries.some(({ key }) => Number.isFinite(sample[key] as number)));
  const trafficStats = (key: (typeof trafficSeries)[number]['key']) => {
    const values = chartData.map((sample) => sample[key] as number | null | undefined).filter((value): value is number => value != null && Number.isFinite(value));
    if (!values.length) return { latest: null, min: null, average: null, max: null };
    return {
      latest: values[values.length - 1] ?? null,
      min: Math.min(...values),
      average: values.reduce((sum, value) => sum + value, 0) / values.length,
      max: Math.max(...values),
    };
  };
  const formatTrafficStat = (value: number | null, unit: string) => value == null ? '--' : `${value < 10 ? value.toFixed(2) : value.toFixed(1)} ${unit}`;
  const [editingSlaPolicy, setEditingSlaPolicy] = useState(false);
  const [policyForm, setPolicyForm] = useState<PolicyForm>(() => defaultPolicyForm(sla));
  useEffect(() => { if (!editingSlaPolicy) setPolicyForm(defaultPolicyForm(sla)); }, [editingSlaPolicy, sla]);
  const updatePolicy = (key: keyof PolicyForm, value: string | boolean) => setPolicyForm((current) => ({ ...current, [key]: value } as PolicyForm));
  const submitPolicy = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!onSaveSlaPolicy) return;
    try {
      await onSaveSlaPolicy({
        expected_version: sla?.policy_version ?? 0,
        availability_target_pct: Number(policyForm.availability_target_pct), latency_target_ms: policyForm.latency_target_ms === '' ? null : Number(policyForm.latency_target_ms), loss_target_pct: policyForm.loss_target_pct === '' ? null : Number(policyForm.loss_target_pct),
        measurement_window_days: Number(policyForm.measurement_window_days), minimum_coverage_pct: Number(policyForm.minimum_coverage_pct), minimum_rtt_samples: Number(policyForm.minimum_rtt_samples), minimum_loss_packets: Number(policyForm.minimum_loss_packets), availability_rule: policyForm.availability_rule, timezone: policyForm.timezone, maintenance_excluded: policyForm.maintenance_excluded,
      });
    } catch {
      return;
    }
    setEditingSlaPolicy(false);
  };
  if (loading) return <LoadingState label={zh ? '加载线路详情…' : 'Loading circuit details…'} />;
  if (forbidden) return <ForbiddenState message={zh ? '当前账号没有查看该线路详情的权限。' : 'Your account is not allowed to view this circuit detail.'} />;
  if (error && !item) return <ErrorState title={zh ? '线路详情加载失败' : 'Circuit details failed to load'} message={error} onAction={onRetry} actionLabel={zh ? '重试' : 'Retry'} />;
  if (!item) return <div className={`${alertPanelClass} flex min-h-48 items-center justify-center p-8 text-sm text-[var(--muted-text)]`}>{zh ? '选择一条线路查看详情' : 'Select a circuit to view details'}</div>;
  const current = item.current;
  const status = item.archived_at ? 'archived' : item.health_status || current?.health_status || 'unknown';
  const aPort = item.endpoints?.find((endpoint) => endpoint.side === 'A');
  const zPort = item.endpoints?.find((endpoint) => endpoint.side === 'Z');
  const aSample = aPort?.current;
  const circuitUtilization = aPort?.measurement_scope === 'dedicated' && aSample?.fresh === true && aSample.collection_status === 'success';
  const managedCount = (item.endpoints ?? []).filter((endpoint) => endpoint.endpoint_type === 'managed').length;
  const verifiedPath = item.probe_samples?.some((sample) => !sample.stale && sample.path_status === 'verified' && sample.path_direction === 'bidirectional');
  const sharedEndpointSides = (item.endpoints || []) .filter((endpoint) => endpoint.measurement_scope === 'shared_interface') .map((endpoint) => endpoint.side);
  const showSignal = (value?: string | null) => formatSignal(value, zh);
  const showPort = (endpoint: typeof aPort) => {
    if (endpoint?.endpoint_type !== 'managed') return zh ? '未采集' : 'Not monitored';
    const sample = endpoint.current;
    if (sample?.fresh === false) return zh ? '样本过期' : 'Stale sample';
    if (sample?.collection_status && sample.collection_status !== 'success') return showSignal(sample.collection_status);
    return `${showSignal(sample?.admin_status)} / ${showSignal(sample?.oper_status)}`;
  };
  const grafanaLink = safeExternalUrl(item.grafana_url);
  const grafanaUrl = grafanaLink ? new URL(grafanaLink) : null;
  grafanaUrl?.searchParams.set('from', `now-${historyMinutes}m`);
  grafanaUrl?.searchParams.set('to', 'now');
  const diagnosticsUrl = safeExternalUrl(item.diagnostics_url);
  const availability = sla?.availability;
  const slots = sla?.slots;
  const slotDistribution = typeof slots === 'object' && slots !== null ? slots : null;
  return (
    <section className="space-y-4" aria-label={zh ? '线路监控' : 'Circuit monitoring'}>
      {error && <p role="alert" className="text-sm text-amber-700">{error}</p>}
      <div className={`${alertPanelClass} p-5`}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2"><h2 className="truncate text-lg font-bold text-[var(--heading-text)]">{item.link_name || item.id}</h2><span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${circuitStatusBadgeClass(status)}`}>{item.archived_at ? (zh ? '已归档' : 'Archived') : circuitStatusLabel(status, zh)}</span></div>
            <p className="mt-1 text-sm text-[var(--muted-text)]">{item.site_name || item.site_id || '--'} · {item.provider || (zh ? '运营商未填写' : 'Provider not set')} · {circuitServiceTypeLabel(item.service_type, zh)} · {circuitBusinessPurposeLabel(item.business_purpose, zh)}</p>
            {item.service_type === 'unknown' && item.link_type && <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">{zh ? '历史线路类型（原始值，未推断）' : 'Legacy circuit type (original, not inferred)'}: {item.link_type}</p>}
          </div>
          <div className="flex flex-wrap gap-2">{grafanaUrl && <ActionLink href={grafanaUrl.toString()} target="_blank" rel="noreferrer" icon={ExternalLink} variant="default" size="sm">Grafana</ActionLink>}{diagnosticsUrl && <ActionLink href={diagnosticsUrl} target="_blank" rel="noreferrer" icon={Network} variant="default" size="sm">{zh ? '设备诊断' : 'Diagnostics'}</ActionLink>}</div>
        </div>
        <p className="mt-3 text-xs text-[var(--muted-text)]">
          {managedCount === 2 ? (zh ? '双端纳管' : 'Both endpoints monitored')
            : managedCount === 1 ? (zh ? '单端纳管' : 'One endpoint monitored') : (zh ? '基础探测' : 'Probe only')}
          {item.probe_health?.coverage_percent != null && (
            <>{' · '}{zh ? '有效拨测覆盖' : 'Verified probe coverage'} {formatPercent(item.probe_health.coverage_percent)}</>
          )}
        </p>
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3">
          <Metric icon={Link2} label={zh ? '线路编号' : 'Circuit number'} value={item.circuit_number || '--'} />
          <Metric icon={Gauge} label={zh ? 'A 端口状态' : 'A endpoint port'} value={showPort(aPort)} />
          <Metric icon={Gauge} label={zh ? 'Z 端口状态' : 'Z endpoint port'} value={showPort(zPort)} />
          <Metric icon={Network} label={zh ? '线路传输状态' : 'Transport status'} value={showSignal(current?.transport_status || item.transport_status)} />
          {(() => {
            const appStatus = String(current?.application_status || item.application_status || '').trim().toLowerCase();
            return appStatus && appStatus !== 'unknown'
              ? <Metric icon={ShieldCheck} label={zh ? '应用状态' : 'Application status'} value={showSignal(appStatus)} />
              : null;
          })()}
          {item.probe_health && ((item.probe_health.connectivity && String(item.probe_health.connectivity).toLowerCase() !== 'unknown') || item.probe_health.coverage_percent != null) && (
            <Metric icon={Network} label={zh ? '路径验证拨测' : 'Path-verified probe'} value={`${showSignal(item.probe_health.connectivity)} · ${formatPercent(item.probe_health.coverage_percent)}`} />
          )}
          {circuitUtilization && <Metric icon={Gauge} label={zh ? '合同利用率（下行 / 上行）' : 'Contract utilization (download / upload)'} value={`${formatPercent(aSample.download_util_pct)} / ${formatPercent(aSample.upload_util_pct)}`} />}
          <Metric icon={Network} label={zh ? '最近成功采集' : 'Last successful collection'} value={formatDate(current?.last_success_at || item.last_success_at, zh)} />
        </div>
        {item.health_status_reason && <div className={`mt-3 rounded-lg border px-4 py-3 text-sm leading-6 ${status === 'unavailable' ? 'border-rose-200 bg-rose-50/70 text-rose-800 dark:border-rose-900/60 dark:bg-rose-950/20 dark:text-rose-200' : 'border-amber-200 bg-amber-50/70 text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-200'}`}><span className="font-semibold">{zh ? '状态判定依据：' : 'Reason: '}</span>{circuitHealthReasonLabel(item.health_status_reason, zh)}</div>}
      </div>
      <div className={`${alertPanelClass} p-4`} aria-label={zh ? 'A/Z 线路关系' : 'A/Z circuit relationship'}>
        <div className="grid items-stretch gap-3 md:grid-cols-[minmax(0,1fr)_minmax(9rem,0.55fr)_minmax(0,1fr)]">
          {aPort ? <EndpointCard endpoint={aPort} language={language} /> : <p className="p-3 text-sm">{zh ? 'A 端未配置' : 'Endpoint A unconfigured'}</p>}
          <div className="flex min-w-0 flex-col items-center justify-center gap-2 px-1 py-2 text-center">
            <p className="text-sm font-semibold text-[var(--heading-text)]">{circuitServiceTypeLabel(item.service_type, zh)}</p>
            <div className="flex w-full items-center gap-2 text-[var(--muted-text)]">
              <span className={`flex-1 border-t ${verifiedPath ? 'border-solid' : 'border-dashed'}`} /><ArrowLeftRight size={20} /><span className={`flex-1 border-t ${verifiedPath ? 'border-solid' : 'border-dashed'}`} />
            </div>
            <span className="text-xs text-[var(--muted-text)]">{verifiedPath ? (zh ? '有双向路径证据' : 'Bidirectional path evidence') : (zh ? '逻辑线路 · 路径未验证' : 'Logical circuit · Path unverified')}</span>
          </div>
          {zPort ? <EndpointCard endpoint={zPort} language={language} /> : <p className="p-3 text-sm">{zh ? 'Z 端未配置' : 'Endpoint Z unconfigured'}</p>}
        </div>
      </div>
      {sharedEndpointSides.length > 0 && <div className="rounded-lg border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm leading-6 text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-200">
          {zh
            ? `${sharedEndpointSides.join('、')} 端口与其他业务共享，图中的该端数据为端口合计，无法分摊到本线路。`
            : `Endpoint ${sharedEndpointSides.join(', ')} shares its port with other services. Its charted totals include all traffic on that port.`}
        </div>}
      {item.nqa_results?.length ? (
        <div className={`${alertPanelClass} p-4`}>
          <h3 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '设备侧 NQA / IP SLA' : 'Device NQA / IP SLA'}</h3>
          <ul className="mt-2 divide-y divide-[var(--ui-border)]">
            {item.nqa_results.map((result) => (
              <li key={`${result.adapter}-${result.instance_id}`} className="grid gap-1 py-2 text-xs sm:grid-cols-3">
                <span>{result.adapter} · {result.instance_id} · {result.target_ip}</span>
                <span>{result.fresh
                  ? (result.outcome === 'reply' ? (zh ? '收到应答' : 'Reply received') : (zh ? '探测超时' : 'Probe timed out'))
                  : (zh ? '暂无新鲜测量' : 'No fresh measurement')} · {zh ? '路径未验证' : 'Path unverified'}</span>
                <span className="text-[var(--muted-text)]">{formatDate(result.sampled_at, zh)}
                  {result.fresh && result.rtt_ms != null ? ` · ${result.rtt_ms} ms` : ''}
                  {result.fresh && result.packet_loss_percent != null ? ` · ${zh ? '丢包' : 'Loss'} ${formatPercent(result.packet_loss_percent)}` : ''}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <ProbeEvidence samples={item.probe_samples} zh={zh} />
      <div className="grid gap-3">
        <div className={`${alertPanelClass} p-5`}>
          <div className="flex flex-wrap items-start justify-between gap-2"><div><h3 className="text-base font-bold text-[var(--heading-text)]">{zh ? '专线双向流量' : 'Circuit bidirectional traffic'}</h3><p className="mt-1 text-xs text-[var(--muted-text)]">{item.link_name || item.circuit_number || '--'} · {history ? `${formatDate(history.start_time, zh)} – ${formatDate(history.end_time, zh)}` : (historyError || (zh ? '历史数据不可用' : 'History unavailable'))}{history?.resolution ? ` · ${zh ? `采样粒度 ${history.resolution}s` : `${history.resolution}s step`}` : ''}</p></div>
            <div className="flex flex-wrap items-center gap-2">
              {hasTrafficData && (
                <button
                  type="button"
                  aria-pressed={showPacketCounters}
                  onClick={() => setShowPacketCounters((v) => !v)}
                  className={`rounded-md border px-2.5 py-1 text-xs font-medium transition ${hasPacketIssues ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-[var(--ui-border)] bg-[var(--ui-surface-muted)] text-[var(--muted-text)] hover:text-[var(--heading-text)]'}`}
                >
                  {hasPacketIssues ? (zh ? (showPacketCounters ? '隐藏丢包/错包' : '存在丢包/错包 · 查看') : (showPacketCounters ? 'Hide errors/discards' : 'Errors/discards detected')) : (zh ? (showPacketCounters ? '隐藏丢包/错包' : '丢包/错包 0') : (showPacketCounters ? 'Hide errors/discards' : 'Errors/discards: 0'))}
                </button>
              )}
              {onHistoryMinutesChange && <div className="flex flex-wrap gap-1" aria-label={zh ? '流量时间范围' : 'Traffic time range'}>
                {historyRanges.map(([minutes, chinese, english]) => <button
                  key={minutes} type="button" aria-pressed={historyMinutes === minutes}
                  onClick={() => onHistoryMinutesChange(minutes)}
                  className="rounded-md border border-[var(--ui-border)] px-2 py-1 text-xs aria-pressed:bg-[var(--ui-surface-muted)] aria-pressed:font-semibold"
                >{zh ? chinese : english}</button>)}
              </div>}
            </div>
          </div>
          {historyError && <p role="status" className="mt-2 text-xs text-amber-700">{historyError}</p>}
            <div className={hasTrafficData ? "mt-4 h-72 w-full min-w-0" : "mt-4"}>{historyLoading ? <LoadingState label={zh ? '加载历史样本…' : 'Loading samples…'} /> : hasTrafficData ? <ResponsiveContainer width="100%" height="100%" minWidth={1} minHeight={1} initialDimension={{ width: 320, height: 288 }}><ComposedChart data={chartData} margin={{ top: 8, right: 16, left: 8, bottom: 0 }}><CartesianGrid strokeDasharray="3 3" stroke="var(--ui-border)" /><XAxis dataKey="time" type="number" domain={['dataMin', 'dataMax']} tickFormatter={(time) => new Date(time).toLocaleTimeString(zh ? 'zh-CN' : 'en-US', { hour: '2-digit', minute: '2-digit' })} tick={{ fontSize: 10 }} minTickGap={28} /><YAxis yAxisId="traffic" width={72} domain={[0, 'auto']} tickFormatter={(value) => `${Number(value).toFixed(0)} Mbps`} tick={{ fontSize: 10 }} />{showPacketCounters && <YAxis yAxisId="packets" width={56} orientation="right" domain={[0, 'auto']} unit={zh ? '包/秒' : 'pkts/s'} tick={{ fontSize: 10 }} />}<Tooltip
              content={({ active, label, payload }) => {
                if (!active || !payload?.length) return null;
                const timeText = Number.isFinite(Number(label)) ? formatDate(new Date(Number(label)).toISOString(), zh) : '--';
                const rows = payload
                  .filter((entry) => entry.value != null && Number.isFinite(Number(entry.value)))
                  .map((entry) => {
                    const series = visibleSeries.find((point) => point.key === String(entry.dataKey) || point.label === String(entry.name));
                    const quality = series ? String(entry.payload?.[`${series.side}Quality`] || '').trim().toLowerCase() : '';
                    return { entry, series, quality, num: Number(entry.value) };
                  });
                const trafficRows = rows.filter((r) => !r.series || r.series.axis === 'traffic');
                const packetRows = rows.filter((r) => r.series?.axis === 'packets');
                const nonZeroPackets = packetRows.filter((r) => r.num > 0);
                return (
                  <div className="min-w-[220px] rounded-xl border border-slate-200 bg-white/95 px-3 py-2.5 text-xs shadow-lg backdrop-blur-xs dark:border-zinc-700 dark:bg-zinc-900/95">
                    <div className="mb-1.5 border-b border-slate-100 pb-1 font-mono text-[11px] font-semibold text-slate-600 dark:border-zinc-800 dark:text-zinc-300">
                      {timeText}
                    </div>
                    <div className="space-y-1">
                      {trafficRows.map(({ entry, series, quality, num }) => (
                        <div key={String(entry.dataKey)} className="flex items-center justify-between gap-4 tabular-nums">
                          <span className="flex items-center gap-1.5 text-slate-600 dark:text-zinc-300">
                            <i className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: series?.color || String(entry.color || '#2563eb') }} />
                            <span>{series?.label || String(entry.name)}</span>
                          </span>
                          <span className="font-mono font-semibold text-slate-900 dark:text-zinc-100">
                            {num.toFixed(2)} {series?.unit || 'Mbps'}
                            {quality && quality !== 'success' ? (
                              <span className="ml-1 text-[10px] font-normal text-amber-600 dark:text-amber-400">({formatSignal(quality, zh)})</span>
                            ) : null}
                          </span>
                        </div>
                      ))}
                    </div>
                    {packetRows.length > 0 && (
                      <div className="mt-1.5 border-t border-slate-100 pt-1.5 dark:border-zinc-800">
                        {nonZeroPackets.length > 0 ? (
                          <div className="space-y-1">
                            {nonZeroPackets.map(({ entry, series, num }) => (
                              <div key={String(entry.dataKey)} className="flex items-center justify-between gap-4 tabular-nums">
                                <span className="flex items-center gap-1.5 text-rose-600 dark:text-rose-400">
                                  <i className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: series?.color || '#dc2626' }} />
                                  <span>{series?.label || String(entry.name)}</span>
                                </span>
                                <span className="font-mono font-semibold text-rose-700 dark:text-rose-300">
                                  {num.toFixed(3)} {series?.unit || (zh ? '包/秒' : 'pkts/s')}
                                </span>
                              </div>
                            ))}
                          </div>
                        ) : (
                          <div className="text-[11px] text-slate-400 dark:text-zinc-500">
                            {zh ? '丢包 / 错包：0' : 'Errors / discards: 0'}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              }}
            />{visibleSeries.map((series) => series.axis === 'traffic'
              ? <Area key={series.key} yAxisId="traffic" dataKey={series.key} name={series.label} stroke={series.color} fill={series.color} fillOpacity={0.10} connectNulls={false} />
              : <Line key={series.key} yAxisId="packets" dataKey={series.key} name={series.label} stroke={series.color} strokeDasharray={series.side === 'Z' ? '5 3' : undefined} dot={false} connectNulls={false} />
            )}</ComposedChart></ResponsiveContainer> : <div className="flex items-center justify-center rounded-lg border border-dashed border-[var(--ui-border)] px-4 py-3 text-center text-sm text-[var(--muted-text)]">{zh ? '当前时间范围内暂无有效流量速率样本。首个计数器快照只建立计算基线。' : 'No valid traffic rate samples in this window. The first counter snapshot only establishes a baseline.'}</div>}</div>
            {hasTrafficData && <div className="mt-3 overflow-x-auto"><div className="min-w-[560px]"><div className="grid grid-cols-[minmax(180px,1.5fr)_repeat(4,minmax(80px,1fr))] gap-2 border-b border-[var(--ui-border)] pb-2 text-[10px] font-semibold text-[var(--muted-text)]"><span>{zh ? '流量方向' : 'Direction'}</span><span>{zh ? '最新' : 'Latest'}</span><span>{zh ? '最小' : 'Min'}</span><span>{zh ? '平均' : 'Average'}</span><span>{zh ? '最大' : 'Max'}</span></div>{visibleSeries.map((series) => { const stats = trafficStats(series.key); return <div key={series.key} className="grid grid-cols-[minmax(180px,1.5fr)_repeat(4,minmax(80px,1fr))] items-center gap-2 border-b border-[var(--ui-border)]/60 py-1.5 text-[11px] tabular-nums text-[var(--ui-fg)]"><span className="flex items-center gap-2"><i className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ backgroundColor: series.color }} /><span className="truncate">{series.label}</span></span><span>{formatTrafficStat(stats.latest, series.unit)}</span><span>{formatTrafficStat(stats.min, series.unit)}</span><span>{formatTrafficStat(stats.average, series.unit)}</span><span>{formatTrafficStat(stats.max, series.unit)}</span></div>; })}</div></div>}
          {item.traffic_comparison && (
            <div className="mt-3 space-y-1 text-xs text-[var(--muted-text)]">
              <p>{item.traffic_comparison.status === 'comparable'
                ? (zh ? '双端速率窗口可比较' : 'Endpoint rate windows are comparable')
                : (zh ? '双端速率窗口暂不可比较' : 'Endpoint rate windows cannot be compared yet')}
                {item.traffic_comparison.max_skew_seconds != null ? ` · ${zh ? '最大时差' : 'Max skew'} ${item.traffic_comparison.max_skew_seconds}s` : ''}
              </p>
              {Object.entries(item.traffic_comparison.directions ?? {}).map(([direction, rates]) => (
                <p key={direction}>{direction === 'a_to_z' ? 'A → Z' : 'Z → A'} · {formatRateMbps(rates.egress_bps)} / {formatRateMbps(rates.ingress_bps)}</p>
              ))}
            </div>
          )}
          {history && <div className="mt-3 grid gap-2 text-[11px] text-[var(--muted-text)] sm:grid-cols-3"><span>{zh ? '样本' : 'Samples'}：{history.endpoint_history ? history.endpoint_history.A.length + history.endpoint_history.Z.length : history.history?.length || 0}</span><span>{zh ? '分辨率' : 'Resolution'}：{history.resolution ? `${history.resolution}s` : '--'}</span><span>{zh ? '事件' : 'Events'}：{history.events?.length || 0}</span></div>}
          {history?.events?.length ? <div className="mt-3 space-y-1">{history.events.slice(0, 5).map((event) => <div key={event.id} className="flex flex-wrap items-center gap-2 rounded-lg bg-[var(--ui-surface-muted)] px-3 py-2 text-[11px]"><span className={`rounded-full px-2 py-0.5 font-semibold ${circuitSeverityClass(event.status)}`}>{event.status}</span><Link className="font-medium text-[var(--heading-text)] underline" to={`?evidence=${encodeURIComponent(`event:${event.id}`)}`}>{event.title}</Link><span className="text-[var(--muted-text)]">{formatDate(event.started_at, zh)}</span></div>)}</div> : null}
        </div>
        {loadProbeHistory && <ProbeHistory item={item} history={history} minutes={historyMinutes} zh={zh} load={loadProbeHistory} />}
        <div className={`${alertPanelClass} p-5`}>
          <div className="flex items-start justify-between gap-2"><div><h3 className="text-base font-bold text-[var(--heading-text)]">{zh ? 'SLA 覆盖' : 'SLA coverage'}</h3><p className="mt-1 text-xs text-[var(--muted-text)]">{sla?.window_start && sla.window_end ? `${formatDate(sla.window_start, zh)} – ${formatDate(sla.window_end, zh)}` : (zh ? '窗口不可用' : 'Window unavailable')}</p></div><div className="flex items-center gap-2">{slaLoading && <span className="text-sm text-[var(--muted-text)]">{zh ? '加载中…' : 'Loading…'}</span>}{canEdit && onSaveSlaPolicy && !editingSlaPolicy && <ActionButton icon={Pencil} size="sm" onClick={() => setEditingSlaPolicy(true)}>{zh ? '编辑策略' : 'Edit policy'}</ActionButton>}</div></div>
          {slaLoading ? <div className="mt-4"><LoadingState label={zh ? '加载 SLA…' : 'Loading SLA…'} /></div> : sla?.status === 'available' ? <div className="mt-4 space-y-4"><div className="rounded-lg bg-[var(--ui-surface-muted)] p-4"><p className="text-xs text-[var(--muted-text)]">{zh ? '可用性估计' : 'Availability estimate'}</p><p className="mt-1 text-2xl font-bold text-[var(--heading-text)]">{formatPercent(availability?.value ?? sla.availability_pct)}</p><p className="mt-1 text-xs text-[var(--muted-text)]">{zh ? '置信区间' : 'Confidence interval'}：{formatPercent(availability?.lower_bound)} – {formatPercent(availability?.upper_bound)}</p></div><div><p className="mb-2 text-xs font-semibold text-[var(--heading-text)]">{zh ? '覆盖数据' : 'Coverage data'} · {formatPercent(sla.coverage_pct)}</p>{slotDistribution ? <div className="grid grid-cols-2 gap-2 text-xs text-[var(--muted-text)]"><span>↑ {slotDistribution.up ?? 0}</span><span>↓ {slotDistribution.down ?? 0}</span><span>? {slotDistribution.unknown ?? 0}</span><span>⚙ {slotDistribution.maintenance ?? 0}</span></div> : <div className="text-xs text-[var(--muted-text)]">{zh ? '覆盖槽位' : 'Coverage slots'}：{typeof slots === 'number' ? slots : '--'}</div>}</div></div> : <div className="mt-4 rounded-lg border border-dashed border-amber-300 bg-amber-50/70 p-4 text-sm leading-6 text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-200"><p className="font-semibold">{zh ? 'SLA 数据不足' : 'Insufficient SLA data'}</p><p className="mt-1">{slaReasonLabel(slaError, sla, zh)}</p><p className="mt-2 text-xs">{zh ? '接口 UP 只代表接口状态，不能替代端到端可用性。' : 'Interface UP does not establish end-to-end availability.'}</p></div>}
          {canEdit && editingSlaPolicy && onSaveSlaPolicy && <form onSubmit={submitPolicy} className="mt-4 space-y-3 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-3"><div className="flex items-center justify-between gap-2"><div><p className="text-xs font-bold text-[var(--heading-text)]">{zh ? 'SLA 策略' : 'SLA policy'}</p><p className="mt-1 text-[10px] text-[var(--muted-text)]">{zh ? '策略保存成功不代表当前 SLA 已达标。' : 'Saving a policy does not mean the current SLA is passing.'}</p></div><ActionButton icon={X} size="sm" onClick={() => setEditingSlaPolicy(false)}>{zh ? '取消' : 'Cancel'}</ActionButton></div><div className="grid gap-2 sm:grid-cols-2">{([['availability_target_pct', zh ? '可用性目标 %' : 'Availability target %'], ['latency_target_ms', zh ? '延迟目标 ms（可空）' : 'Latency target ms (optional)'], ['loss_target_pct', zh ? '丢包目标 %（可空）' : 'Loss target % (optional)'], ['measurement_window_days', zh ? '测量窗口天数' : 'Measurement window days'], ['minimum_coverage_pct', zh ? '最低覆盖 %' : 'Minimum coverage %'], ['minimum_rtt_samples', zh ? '最少 RTT 样本' : 'Minimum RTT samples'], ['minimum_loss_packets', zh ? '最少丢包样本' : 'Minimum loss packets'], ['timezone', zh ? '时区' : 'Timezone']] as const).map(([key, label]) => <label key={key} className="text-[11px] font-semibold text-[var(--muted-text)]">{label}<input type={key === 'timezone' ? 'text' : 'number'} value={formPolicyValue(policyForm, key)} onChange={(event) => updatePolicy(key, event.target.value)} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]" /></label>)}<label className="text-[11px] font-semibold text-[var(--muted-text)]">{zh ? '可用性规则' : 'Availability rule'}<select value={policyForm.availability_rule} onChange={(event) => updatePolicy('availability_rule', event.target.value as PolicyForm['availability_rule'])} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]"><option value="any_success">any_success</option><option value="all_success">all_success</option></select></label><label className="flex items-end gap-2 pb-2 text-[11px] font-semibold text-[var(--muted-text)]"><input type="checkbox" checked={policyForm.maintenance_excluded} onChange={(event) => updatePolicy('maintenance_excluded', event.target.checked)} />{zh ? '排除维护窗口' : 'Exclude maintenance'}</label></div><div className="flex justify-end"><ActionButton icon={Save} variant="accent" type="submit" disabled={savingSlaPolicy}>{savingSlaPolicy ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存策略' : 'Save policy')}</ActionButton></div></form>}
        </div>
      </div>
      <div className={`${alertPanelClass} p-4`}><h3 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '合同带宽' : 'Contract capacity'}</h3><div className="mt-3 grid gap-2 text-xs text-[var(--muted-text)] sm:grid-cols-3"><span>{zh ? '下行合同' : 'Download contract'}：{item.contracted_download_bps ? `${(item.contracted_download_bps / 1_000_000).toFixed(0)} Mbps` : '--'}</span><span>{zh ? '上行合同' : 'Upload contract'}：{item.contracted_upload_bps ? `${(item.contracted_upload_bps / 1_000_000).toFixed(0)} Mbps` : '--'}</span><span>{zh ? 'SLA 目标' : 'SLA target'}：{formatPercent(item.sla_target_pct)}</span></div></div>
    </section>
  );
};

const Metric: React.FC<{ icon: React.ComponentType<{ size?: number; className?: string }>; label: string; value: string }> = ({ icon: Icon, label, value }) => <div className="rounded-lg bg-[var(--ui-surface-muted)] p-3"><div className="flex items-center gap-2 text-xs text-[var(--muted-text)]"><Icon size={14} />{label}</div><div className="mt-1.5 truncate text-sm font-semibold text-[var(--heading-text)]" title={value}>{value}</div></div>;

const probeMeasures = [ ['latency_ms', '时延', 'Latency', 'ms'], ['packet_loss_percent', '丢包率', 'Packet loss', '%'], ['rtt_jitter_ms', '抖动', 'Jitter', 'ms'], ] as const;

function ProbeHistory({ item, history, minutes, zh, load }: {
  item: WanCircuitItem;
  history: WanCircuitHistoryResponse | null;
  minutes: number;
  zh: boolean;
  load: NonNullable<Props['loadProbeHistory']>;
}) {
  const [selection, setSelection] = useState('');
  const [metric, setMetric] = useState<(typeof probeMeasures)[number][0]>('latency_ms');
  const [result, setResult] = useState<{ key: string; points?: WanProbeHistoryPoint[]; error?: string }>();
  const options = [
    ...(item.nqa_results ?? []).flatMap((row) => row.binding_id && row.binding_current !== false
      ? [{ source: 'nqa' as const, id: row.binding_id, label: `${row.adapter} · ${row.instance_id} · ${row.target_ip}` }] : []),
    ...(item.probe_samples ?? []).map((row) => ({ source: 'probe' as const, id: row.context_id, label: `${row.protocol} · ${row.target_host} · ${row.executor_id}` })),
  ];
  const selected = options.find(({ source, id }) => `${source}:${id}` === selection);
  const source = selected?.source;
  const seriesId = selected?.id;
  const key = `${selection}:${minutes}`;
  useEffect(() => {
    if (!source || !seriesId) return;
    const controller = new AbortController();
    void load(source, seriesId, minutes, controller.signal).then((points) => { if (!controller.signal.aborted) setResult({ key, points }); }).catch(() => {
      if (!controller.signal.aborted) setResult({ key, error: zh ? '质量历史加载失败' : 'Probe history failed to load' });
    });
    return () => controller.abort();
  }, [history, key, load, minutes, seriesId, source, zh]);
  if (!options.length) return null;
  const activeResult = result?.key === key ? result : undefined;
  const measures = probeMeasures.filter(([field]) => field === 'latency_ms' || activeResult?.points?.some((point) => point[field] != null));
  const [field, labelZh, labelEn, unit] = measures.find(([name]) => name === metric) ?? measures[0];
  return <section className={`${alertPanelClass} p-4`}>
    <h3 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '逐探测质量趋势' : 'Probe quality by series'}</h3>
    <div className="mt-3 flex flex-wrap gap-2">
      <select aria-label={zh ? '探测序列' : 'Probe series'} value={selected ? selection : ''} onChange={(event) => { setSelection(event.target.value); setMetric('latency_ms'); }} className="max-w-full rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] p-1.5 text-xs">
        <option value="">{zh ? '选择探测序列' : 'Select a probe series'}</option>
        {options.map(({ source: kind, id, label }) => <option key={`${kind}:${id}`} value={`${kind}:${id}`}>{label}</option>)}
      </select>
      {selected && measures.length > 1 && <select aria-label={zh ? '质量指标' : 'Quality measure'} value={field} onChange={(event) => setMetric(event.target.value as typeof metric)} className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] p-1.5 text-xs">
        {measures.map(([value, chinese, english]) => <option key={value} value={value}>{zh ? chinese : english}</option>)}
      </select>}
    </div>
    {selected && <p className="mt-2 break-all text-xs text-[var(--muted-text)]">{zh ? 'Grafana 序列' : 'Grafana series'} · <code>{item.id}</code> / <code>{selected.source}</code> / <code>{selected.id}</code></p>}
    {selected && (activeResult?.error ? <p role="alert" className="mt-2 text-xs text-amber-700">{activeResult.error}</p>
      : !activeResult?.points ? <LoadingState label={zh ? '加载质量历史…' : 'Loading probe history…'} />
      : !activeResult.points.some((point) => point[field] != null) ? <p className="mt-2 text-xs text-[var(--muted-text)]">{zh ? '当前范围没有该指标的有效样本。' : 'No valid measurement for this metric in the selected window.'}</p>
      : <div className="mt-3 h-48 min-w-0"><ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 320, height: 192 }}>
        <ComposedChart data={activeResult.points}>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--ui-border)" />
          <XAxis dataKey="bucket_at" minTickGap={28} tick={{ fontSize: 10 }} tickFormatter={(time) => new Date(time).toLocaleTimeString(zh ? 'zh-CN' : 'en-US', { hour: '2-digit', minute: '2-digit' })} />
          <YAxis domain={[0, unit === '%' ? 100 : 'auto']} unit={unit} tick={{ fontSize: 10 }} />
          <Tooltip labelFormatter={(time, payload) => formatDate(payload?.[0]?.payload?.timestamp ?? String(time), zh)} formatter={(value, name, entry) => [`${value} ${unit} · ${formatSignal(entry.payload?.status, zh)}`, name]} />
          <Line dataKey={field} name={zh ? labelZh : labelEn} stroke="#0e7490" connectNulls={false} isAnimationActive={false} dot={{ r: 2 }} />
        </ComposedChart>
      </ResponsiveContainer></div>)}
  </section>;
}

function ProbeEvidence({ samples, zh }: { samples: WanCircuitItem['probe_samples']; zh: boolean }) {
  if (!samples?.length) return null;
  const icmp = samples.filter((sample) => sample.protocol === 'ICMP_PING');
  const services = samples.filter((sample) => sample.protocol !== 'ICMP_PING');
  return (
    <div className={`${alertPanelClass} grid gap-4 p-4`}>
      {([{ label: 'ICMP', records: icmp }, { label: zh ? 'TCP / 应用探测' : 'TCP / application probes', records: services }])
        .filter(({ records }) => records.length).map(({ label, records }) => (
          <section key={label}>
            <h3 className="text-sm font-bold text-[var(--heading-text)]">{label}</h3>
            {records.map((record) => (
              <details key={record.context_id} className="mt-2 rounded-lg border border-[var(--ui-border)] px-3 py-2 text-xs">
                <summary className="cursor-pointer">
                  {record.protocol} · {record.target_host}
                  {' · '}{record.stale ? (zh ? '数据过期' : 'Stale')
                    : record.success === true ? (zh ? '收到应答' : 'Reply received')
                    : record.success === false ? (zh ? '探测未通过' : 'Probe failed') : formatSignal(record.execution_status, zh)}
                  {' · '}{record.path_status === 'verified' && record.path_direction === 'bidirectional'
                    ? (zh ? '双向路径已验证' : 'Bidirectional path verified')
                    : record.path_status === 'expired' ? (zh ? '路径证据过期' : 'Path evidence expired')
                    : record.path_status === 'verified' && record.path_direction === 'forward_only'
                      ? (zh ? '仅正向路径证据' : 'Forward path evidence only')
                      : (zh ? '路径未验证' : 'Path unverified')}
                </summary>
                <dl className="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-[var(--muted-text)]">
                  <dt>{zh ? '执行位置' : 'Executor'}</dt><dd className="break-all">{record.executor_type} {record.executor_id}</dd>
                  <dt>{zh ? '时间' : 'Time'}</dt><dd>{formatDate(record.finished_at, zh)}</dd>
                  <dt>{zh ? '源地址 / VRF' : 'Source / VRF'}</dt><dd>{record.source_ip || '--'} / {record.vrf_name || '--'}</dd>
                  <dt>{zh ? '路径证据有效期' : 'Path evidence expiry'}</dt><dd>{formatDate(record.path_expires_at, zh)}</dd>
                  <dt>{zh ? 'RTT / 建连或应用时延' : 'RTT / connection or application latency'}</dt><dd>{record.latency_ms == null ? '--' : `${record.latency_ms} ms`}</dd>
                  {record.protocol === 'ICMP_PING' && <>
                    <dt>{zh ? '发包 / 回包' : 'Sent / received'}</dt><dd>{record.sent_count ?? '--'} / {record.received_count ?? '--'}</dd>
                    <dt>{zh ? '丢包' : 'Loss'}</dt><dd>{formatPercent(record.packet_loss_percent)}</dd>
                  </>}
                  {record.error_type && <><dt>{zh ? '错误原因' : 'Error reason'}</dt><dd>{record.error_type}</dd></>}
                </dl>
              </details>
            ))}
          </section>
        ))}
    </div>
  );
}

const EndpointCard: React.FC<{ endpoint: NonNullable<WanCircuitItem['endpoints']>[number]; language: 'zh' | 'en' }> = ({ endpoint, language }) => {
  const zh = language === 'zh';
  const managed = endpoint.endpoint_type === 'managed';
  const roleLabels: Record<WanEndpointRole, string> = {
    unknown: zh ? '未确认' : 'Unknown', ce: 'CE', pe: 'PE', internet_edge: zh ? '互联网边缘' : 'Internet edge',
    isp_gateway: zh ? '运营商网关' : 'ISP gateway', wan_edge: 'WAN edge', dc_edge: zh ? '数据中心边缘' : 'Data center edge',
    cloud_gateway: zh ? '云网关' : 'Cloud gateway', handoff: zh ? '交接点' : 'Handoff',
  };
  const domainLabels: Record<WanManagementDomain, string> = {
    unknown: zh ? '未确认' : 'Unknown', enterprise: zh ? '企业' : 'Enterprise', provider: zh ? '服务提供商' : 'Provider', partner: zh ? '合作方' : 'Partner',
  };
  const role = endpoint.endpoint_role || 'unknown';
  const domain = endpoint.management_domain || 'unknown';
  const sample = endpoint.current;
  const sampledAt = sample?.sampled_at ? Date.parse(sample.sampled_at) : NaN;
  const ageMinutes = Number.isFinite(sampledAt) ? Math.floor((Date.now() - sampledAt) / 60_000) : null;
  const flags = typeof sample?.quality_flags === 'object' ? sample.quality_flags : undefined;
  const counterReset = Object.entries(flags ?? {}).some(([key, value]) => key.endsWith('_counter_reset') && value === true);
  const usable = sample?.fresh !== false && sample?.collection_status === 'success';
  const scope = endpoint.measurement_scope;
  const collection = sample?.fresh === false ? (zh ? '样本过期' : 'Stale sample') : formatSignal(sample?.collection_status, zh);
  return (
    <div className="rounded-lg border border-[var(--ui-border)] p-4 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold text-[var(--heading-text)]">{endpoint.side} · {managed ? (zh ? '托管' : 'Managed') : (zh ? '非托管' : 'Unmanaged')}</span>
        <span className="text-xs text-[var(--muted-text)]">
          {scope === 'shared_interface' ? (zh ? '共享接口' : 'Shared interface')
            : scope === 'dedicated' ? (zh ? '专用接口' : 'Dedicated interface') : (zh ? '测量范围未知' : 'Scope unknown')}
        </span>
      </div>
      <div className="mt-3 grid gap-1.5 leading-5 text-[var(--muted-text)]">
        <span>{zh ? '站点' : 'Site'}：{endpoint.site_name || endpoint.site_id || '--'}</span>
        {managed ? <>
          <span>
            {zh ? '设备' : 'Device'}：
            {endpoint.device_id ? (
              <Link
                className="underline font-medium text-[var(--heading-text)]"
                to={`?evidence=device:${endpoint.side}`}
                title={endpoint.device_ip ? `${endpoint.device_name || endpoint.device_id} (${endpoint.device_ip})` : (endpoint.device_name || endpoint.device_id)}
              >
                {endpoint.device_name || endpoint.device_id}
              </Link>
            ) : '--'}
          </span>
          <span>
            {zh ? '接口' : 'Interface'}：
            {endpoint.interface_id ? (
              <Link
                className="underline"
                to={`?evidence=interface:${endpoint.side}`}
                title={endpoint.if_index != null ? `ifIndex ${endpoint.if_index}` : undefined}
              >
                {endpoint.interface_name || endpoint.endpoint_name || endpoint.interface_id}
              </Link>
            ) : '--'}
          </span>
          {!usable && <span>{zh ? '采集状态' : 'Collection status'}：{collection}</span>}
          {usable && <span>{zh ? '端口状态' : 'Port status'}：{formatSignal(sample?.admin_status, zh)} / {formatSignal(sample?.oper_status, zh)}</span>}
          {usable && <span>{zh ? '实时流量' : 'Traffic'}：↓ {formatRateMbps(sample?.download_bps)} · ↑ {formatRateMbps(sample?.upload_bps)}</span>}
          {sample?.sampled_at && <span>{zh ? '最近采样' : 'Sampled'}：{formatDate(sample.sampled_at, zh)}
            {ageMinutes !== null && ageMinutes >= 0 && (zh ? ` · ${ageMinutes} 分钟前` : ` · ${ageMinutes} min ago`)}</span>}
          {counterReset && <span>{zh ? '计数器重置' : 'Counter reset'}</span>}
          {endpoint.counter_orientation === 'reversed' && <span>{zh ? '计数器方向' : 'Counter orientation'}：{zh ? '反向 (reversed)' : 'reversed'}</span>}
        </> : <>
          <span>{zh ? '端点名称' : 'Endpoint name'}：{endpoint.endpoint_name || '--'}</span>
          <span>{zh ? '接口与流量未采集' : 'Port and traffic not monitored'}</span>
        </>}
        {role !== 'unknown' && <span>{zh ? '端点角色' : 'Endpoint role'}：{roleLabels[role] || String(role)}</span>}
        {domain !== 'unknown' && <span>{zh ? '责任域' : 'Management domain'}：{domainLabels[domain] || String(domain)}</span>}
        {endpoint.vrf_name && <span>VRF：{endpoint.vrf_name}</span>}
        {endpoint.peer_ip && <span>{zh ? '对端 IP' : 'Peer IP'}：{endpoint.peer_ip}</span>}
        {endpoint.vlan_id != null && <span>VLAN：{endpoint.vlan_id}</span>}
        {scope === 'shared_interface' && <p className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-700 dark:bg-amber-950/20 dark:text-amber-200">{zh ? '共享物理接口：SNMP 计数器是聚合值，线路级利用率/容量告警已停用。' : 'Shared physical interface: SNMP counters are aggregate values; circuit-level utilisation and capacity alerts are disabled.'}</p>}
      </div>
    </div>
  );
};

const formPolicyValue = (form: PolicyForm, key: Exclude<keyof PolicyForm, 'availability_rule' | 'maintenance_excluded'>) => String(form[key]);

