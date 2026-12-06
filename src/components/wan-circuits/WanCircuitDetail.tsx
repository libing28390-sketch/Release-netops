import React, { useEffect, useMemo, useState } from 'react';
import { ExternalLink, Gauge, Link2, Network, Pencil, Save, ShieldCheck, X } from 'lucide-react';
import { Area, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { WanCircuitHistoryResponse, WanCircuitItem, WanCircuitSlaPolicyPayload, WanCircuitSlaResponse } from '../../types/wan-circuits';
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

export const WanCircuitDetail: React.FC<Props> = ({ item, history, sla, language, loading, historyLoading, slaLoading, historyError, slaError, error, forbidden, canEdit, onRetry, onSaveSlaPolicy, savingSlaPolicy }) => {
  const zh = language === 'zh';
  const trafficInterfaceLabel = item?.interface_name || item?.endpoints?.find((endpoint) => endpoint.side === 'A')?.endpoint_name || (zh ? 'A 端接口' : 'A endpoint interface');
  const chartData = useMemo(() => (history?.history || []).map((sample) => ({
    time: new Date(sample.sampled_at).toLocaleTimeString(zh ? 'zh-CN' : 'en-US', { hour: '2-digit', minute: '2-digit' }),
    received: sample.download_bps == null ? null : sample.download_bps / 1_000_000,
    sent: sample.upload_bps == null ? null : sample.upload_bps / 1_000_000,
    outboundErrors: sample.out_error_rate,
    inboundErrors: sample.in_error_rate,
    outboundDiscards: sample.out_discard_rate,
    inboundDiscards: sample.in_discard_rate,
  })), [history, zh]);
  const trafficSeries = [
    { key: 'received', label: zh ? '线路下行' : 'Circuit download', color: '#15803d', unit: 'Mbps', axis: 'traffic' },
    { key: 'sent', label: zh ? '线路上行' : 'Circuit upload', color: '#2563eb', unit: 'Mbps', axis: 'traffic' },
    { key: 'outboundErrors', label: zh ? 'A 端出方向错误包' : 'A endpoint outbound errors', color: '#ea580c', unit: zh ? '包/秒' : 'pkts/s', axis: 'packets' },
    { key: 'inboundErrors', label: zh ? 'A 端入方向错误包' : 'A endpoint inbound errors', color: '#dc2626', unit: zh ? '包/秒' : 'pkts/s', axis: 'packets' },
    { key: 'outboundDiscards', label: zh ? 'A 端出方向丢弃包' : 'A endpoint outbound discards', color: '#c2410c', unit: zh ? '包/秒' : 'pkts/s', axis: 'packets' },
    { key: 'inboundDiscards', label: zh ? 'A 端入方向丢弃包' : 'A endpoint inbound discards', color: '#7c3aed', unit: zh ? '包/秒' : 'pkts/s', axis: 'packets' },
  ] as const;
  const hasTrafficData = chartData.some((sample) => trafficSeries.some(({ key }) => Number.isFinite(sample[key] as number)));
  const sharedTrafficScope = item?.endpoints?.some((endpoint) => endpoint.measurement_scope === 'shared_interface') === true;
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
  if (error) return <ErrorState title={zh ? '线路详情加载失败' : 'Circuit details failed to load'} message={error} onAction={onRetry} actionLabel={zh ? '重试' : 'Retry'} />;
  if (!item) return <div className={`${alertPanelClass} flex min-h-48 items-center justify-center p-8 text-sm text-[var(--muted-text)]`}>{zh ? '选择一条线路查看详情' : 'Select a circuit to view details'}</div>;

  const current = item.current;
  const status = item.health_status || current?.health_status || 'unknown';
  const sharedEndpointSides = (item.endpoints || [])
    .filter((endpoint) => endpoint.measurement_scope === 'shared_interface')
    .map((endpoint) => endpoint.side);
  const downEndpointSides = [
    { side: 'A', status: current?.oper_status || item.oper_status },
    { side: 'Z', status: current?.z_oper_status || item.z_oper_status },
  ].filter((endpoint) => String(endpoint.status || '').toLowerCase() === 'down').map((endpoint) => endpoint.side);
  const showSignal = (value?: string | null) => formatSignal(value, zh);
  const grafanaUrl = safeExternalUrl(item.grafana_url);
  const diagnosticsUrl = safeExternalUrl(item.diagnostics_url);
  const availability = sla?.availability;
  const slots = sla?.slots;
  const slotDistribution = typeof slots === 'object' && slots !== null ? slots : null;
  return (
    <section className="space-y-4" aria-label={zh ? '线路监控' : 'Circuit monitoring'}>
      <div className={`${alertPanelClass} p-5`}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2"><h2 className="truncate text-lg font-bold text-[var(--heading-text)]">{item.link_name || item.id}</h2><span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${circuitStatusBadgeClass(status)}`}>{circuitStatusLabel(status, zh)}</span></div>
            <p className="mt-1 text-sm text-[var(--muted-text)]">{item.site_name || item.site_id || '--'} · {item.provider || (zh ? '运营商未填写' : 'Provider not set')} · {circuitServiceTypeLabel(item.service_type, zh)} · {circuitBusinessPurposeLabel(item.business_purpose, zh)}</p>
            {item.service_type === 'unknown' && item.link_type && <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">{zh ? '历史线路类型（原始值，未推断）' : 'Legacy circuit type (original, not inferred)'}: {item.link_type}</p>}
          </div>
          <div className="flex flex-wrap gap-2">{grafanaUrl && <ActionLink href={grafanaUrl} target="_blank" rel="noreferrer" icon={ExternalLink} variant="default" size="sm">Grafana</ActionLink>}{diagnosticsUrl && <ActionLink href={diagnosticsUrl} target="_blank" rel="noreferrer" icon={Network} variant="default" size="sm">{zh ? '设备诊断' : 'Diagnostics'}</ActionLink>}</div>
        </div>
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
          <Metric icon={Link2} label={zh ? '线路编号' : 'Circuit number'} value={item.circuit_number || '--'} />
          <Metric icon={Gauge} label={zh ? 'A 端口状态' : 'A endpoint port'} value={`${showSignal(current?.admin_status || item.admin_status)} / ${showSignal(current?.oper_status || item.oper_status)}`} />
          <Metric icon={Gauge} label={zh ? 'Z 端口状态' : 'Z endpoint port'} value={`${showSignal(current?.z_admin_status || item.z_admin_status)} / ${showSignal(current?.z_oper_status || item.z_oper_status)}`} />
          <Metric icon={Network} label={zh ? '线路传输状态' : 'Transport status'} value={showSignal(current?.transport_status || item.transport_status)} />
          <Metric icon={ShieldCheck} label={zh ? '应用状态' : 'Application status'} value={showSignal(current?.application_status || item.application_status)} />
          <Metric icon={Network} label={zh ? '线路下行' : 'Circuit download'} value={formatRateMbps(current?.download_bps ?? item.download_bps)} />
          <Metric icon={Network} label={zh ? '线路上行' : 'Circuit upload'} value={formatRateMbps(current?.upload_bps ?? item.upload_bps)} />
          <Metric icon={ShieldCheck} label={zh ? '配置版本' : 'Configuration version'} value={item.configuration_version == null ? '--' : String(item.configuration_version)} />
          <Metric icon={Network} label={zh ? '最新采集' : 'Last collection'} value={formatDate(current?.last_success_at || item.last_success_at || current?.sampled_at || item.sampled_at, zh)} />
        </div>
        {item.health_status_reason && <div className={`mt-3 rounded-lg border px-4 py-3 text-sm leading-6 ${status === 'unavailable' ? 'border-rose-200 bg-rose-50/70 text-rose-800 dark:border-rose-900/60 dark:bg-rose-950/20 dark:text-rose-200' : 'border-amber-200 bg-amber-50/70 text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-200'}`}><span className="font-semibold">{zh ? '状态判定依据：' : 'Reason: '}</span>{circuitHealthReasonLabel(item.health_status_reason, zh)}</div>}
      </div>

      {(sharedEndpointSides.length > 0 || downEndpointSides.length > 0) && <div className="space-y-2">
        {sharedEndpointSides.length > 0 && <div className="rounded-lg border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm leading-6 text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-200">
          {zh
            ? `${sharedEndpointSides.join('、')} 端口与其他业务共享。设备只提供端口合计流量，无法分摊到本线路，因此线路级流量、利用率和容量告警不可用。`
            : `Endpoint ${sharedEndpointSides.join(', ')} shares its port with other traffic. The device reports aggregate port traffic, so circuit-level rates, utilization and capacity alerts are unavailable.`}
        </div>}
        {downEndpointSides.length > 0 && <div className="rounded-lg border border-rose-200 bg-rose-50/70 px-4 py-3 text-sm leading-6 text-rose-800 dark:border-rose-900/60 dark:bg-rose-950/20 dark:text-rose-200">
          {zh ? `${downEndpointSides.join('、')} 端口当前为 DOWN，线路状态判定为不可用。` : `Endpoint ${downEndpointSides.join(', ')} is DOWN, so the circuit is unavailable.`}
        </div>}
      </div>}

      <div className="grid gap-3">
        <div className={`${alertPanelClass} p-5`}>
          <div className="flex flex-wrap items-start justify-between gap-2"><div><h3 className="text-base font-bold text-[var(--heading-text)]">{zh ? '专线流量与接口计数器' : 'Circuit traffic and interface counters'}</h3><p className="mt-1 text-xs text-[var(--muted-text)]">{item.link_name || item.circuit_number || '--'} · {trafficInterfaceLabel} · {history ? `${formatDate(history.start_time, zh)} – ${formatDate(history.end_time, zh)}` : (historyError || (zh ? '历史数据不可用' : 'History unavailable'))}</p><p className="mt-1 text-[11px] text-[var(--muted-text)]">{zh ? 'A/Z 接口状态用于判定线路可用性；流量曲线展示线路上下行，错误/丢弃来自 A 端接口计数器。无流量不判为故障。' : 'A/Z interface states determine availability. Traffic shows circuit directions; error/discard rates come from A-end counters. No traffic is not a fault.'}</p></div>{historyLoading && <span className="text-sm text-[var(--muted-text)]">{zh ? '加载中…' : 'Loading…'}</span>}</div>
          {sharedTrafficScope ? <div className="mt-4 rounded-lg border border-dashed border-amber-300 bg-amber-50/70 px-4 py-3 text-sm leading-6 text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-200">{zh ? '端口与其他业务共享，计数器是聚合流量，不能归属到这条专线。' : 'This interface is shared; its aggregate counters cannot be attributed to this circuit.'}</div> : <>
            <div className={hasTrafficData ? "mt-4 h-72 w-full min-w-0" : "mt-4"}>{historyLoading ? <LoadingState label={zh ? '加载历史样本…' : 'Loading samples…'} /> : hasTrafficData ? <ResponsiveContainer width="100%" height="100%" minWidth={1} minHeight={1} initialDimension={{ width: 320, height: 288 }}><ComposedChart data={chartData} margin={{ top: 8, right: 12, left: -14, bottom: 0 }}><CartesianGrid strokeDasharray="3 3" stroke="var(--ui-border)" /><XAxis dataKey="time" tick={{ fontSize: 10 }} minTickGap={28} /><YAxis yAxisId="traffic" domain={[0, 'auto']} tickFormatter={(value) => `${Number(value).toFixed(0)} Mbps`} tick={{ fontSize: 10 }} /><YAxis yAxisId="packets" orientation="right" domain={[0, 'auto']} unit={zh ? '包/秒' : 'pkts/s'} tick={{ fontSize: 10 }} /><Tooltip formatter={(value, name) => { const series = trafficSeries.find((entry) => entry.label === String(name)); return [`${Number(value).toFixed(series?.axis === 'traffic' ? 2 : 3)} ${series?.unit || ''}`, name]; }} /><Area yAxisId="traffic" type="monotone" dataKey="received" name={trafficSeries[0].label} stroke={trafficSeries[0].color} fill={trafficSeries[0].color} fillOpacity={0.16} connectNulls={false} /><Area yAxisId="traffic" type="monotone" dataKey="sent" name={trafficSeries[1].label} stroke={trafficSeries[1].color} fill={trafficSeries[1].color} fillOpacity={0.12} connectNulls={false} /><Line yAxisId="packets" type="monotone" dataKey="outboundErrors" name={trafficSeries[2].label} stroke={trafficSeries[2].color} strokeWidth={1.5} dot={false} connectNulls={false} /><Line yAxisId="packets" type="monotone" dataKey="inboundErrors" name={trafficSeries[3].label} stroke={trafficSeries[3].color} strokeWidth={1.5} dot={false} connectNulls={false} /><Line yAxisId="packets" type="monotone" dataKey="outboundDiscards" name={trafficSeries[4].label} stroke={trafficSeries[4].color} strokeWidth={1.5} dot={false} connectNulls={false} /><Line yAxisId="packets" type="monotone" dataKey="inboundDiscards" name={trafficSeries[5].label} stroke={trafficSeries[5].color} strokeWidth={1.5} dot={false} connectNulls={false} /></ComposedChart></ResponsiveContainer> : <div className="flex items-center justify-center rounded-lg border border-dashed border-[var(--ui-border)] px-4 py-3 text-center text-sm text-[var(--muted-text)]">{zh ? '当前时间范围内暂无有效流量速率样本。首个计数器快照只建立计算基线。' : 'No valid traffic rate samples in this window. The first counter snapshot only establishes a baseline.'}</div>}</div>
            {hasTrafficData && <div className="mt-3 overflow-x-auto"><div className="min-w-[700px]"><div className="grid grid-cols-[minmax(190px,1.5fr)_repeat(4,minmax(90px,1fr))] gap-2 border-b border-[var(--ui-border)] pb-2 text-[10px] font-semibold text-[var(--muted-text)]"><span>{zh ? '接口指标' : 'Interface metric'}</span><span>{zh ? '最新' : 'Latest'}</span><span>{zh ? '最小' : 'Min'}</span><span>{zh ? '平均' : 'Average'}</span><span>{zh ? '最大' : 'Max'}</span></div>{trafficSeries.map((series) => { const stats = trafficStats(series.key); return <div key={series.key} className="grid grid-cols-[minmax(190px,1.5fr)_repeat(4,minmax(90px,1fr))] items-center gap-2 border-b border-[var(--ui-border)]/60 py-1.5 text-[11px] tabular-nums text-[var(--ui-fg)]"><span className="flex items-center gap-2"><i className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ backgroundColor: series.color }} /><span className="truncate">{series.label}</span></span><span>{formatTrafficStat(stats.latest, series.unit)}</span><span>{formatTrafficStat(stats.min, series.unit)}</span><span>{formatTrafficStat(stats.average, series.unit)}</span><span>{formatTrafficStat(stats.max, series.unit)}</span></div>; })}</div></div>}
          </>}
          {history && <div className="mt-3 grid gap-2 text-[11px] text-[var(--muted-text)] sm:grid-cols-3"><span>{zh ? '样本' : 'Samples'}：{history.history?.length || 0}</span><span>{zh ? '分辨率' : 'Resolution'}：{history.resolution ? `${history.resolution}s` : '--'}</span><span>{zh ? '事件' : 'Events'}：{history.events?.length || 0}</span></div>}
          {history?.events?.length ? <div className="mt-3 space-y-1">{history.events.slice(0, 5).map((event) => <div key={event.id} className="flex flex-wrap items-center gap-2 rounded-lg bg-[var(--ui-surface-muted)] px-3 py-2 text-[11px]"><span className={`rounded-full px-2 py-0.5 font-semibold ${circuitSeverityClass(event.status)}`}>{event.status}</span><span className="font-medium text-[var(--heading-text)]">{event.title}</span><span className="text-[var(--muted-text)]">{formatDate(event.started_at, zh)}</span></div>)}</div> : null}
        </div>

        <div className={`${alertPanelClass} p-5`}>
          <div className="flex items-start justify-between gap-2"><div><h3 className="text-base font-bold text-[var(--heading-text)]">{zh ? 'SLA 覆盖' : 'SLA coverage'}</h3><p className="mt-1 text-xs text-[var(--muted-text)]">{sla?.window_start && sla.window_end ? `${formatDate(sla.window_start, zh)} – ${formatDate(sla.window_end, zh)}` : (zh ? '窗口不可用' : 'Window unavailable')}</p></div><div className="flex items-center gap-2">{slaLoading && <span className="text-sm text-[var(--muted-text)]">{zh ? '加载中…' : 'Loading…'}</span>}{canEdit && onSaveSlaPolicy && !editingSlaPolicy && <ActionButton icon={Pencil} size="sm" onClick={() => setEditingSlaPolicy(true)}>{zh ? '编辑策略' : 'Edit policy'}</ActionButton>}</div></div>
          {slaLoading ? <div className="mt-4"><LoadingState label={zh ? '加载 SLA…' : 'Loading SLA…'} /></div> : sla?.status === 'available' ? <div className="mt-4 space-y-4"><div className="rounded-lg bg-[var(--ui-surface-muted)] p-4"><p className="text-xs text-[var(--muted-text)]">{zh ? '可用性估计' : 'Availability estimate'}</p><p className="mt-1 text-2xl font-bold text-[var(--heading-text)]">{formatPercent(availability?.value ?? sla.availability_pct)}</p><p className="mt-1 text-xs text-[var(--muted-text)]">{zh ? '置信区间' : 'Confidence interval'}：{formatPercent(availability?.lower_bound)} – {formatPercent(availability?.upper_bound)}</p></div><div><p className="mb-2 text-xs font-semibold text-[var(--heading-text)]">{zh ? '覆盖数据' : 'Coverage data'} · {formatPercent(sla.coverage_pct)}</p>{slotDistribution ? <div className="grid grid-cols-2 gap-2 text-xs text-[var(--muted-text)]"><span>↑ {slotDistribution.up ?? 0}</span><span>↓ {slotDistribution.down ?? 0}</span><span>? {slotDistribution.unknown ?? 0}</span><span>⚙ {slotDistribution.maintenance ?? 0}</span></div> : <div className="text-xs text-[var(--muted-text)]">{zh ? '覆盖槽位' : 'Coverage slots'}：{typeof slots === 'number' ? slots : '--'}</div>}</div></div> : <div className="mt-4 rounded-lg border border-dashed border-amber-300 bg-amber-50/70 p-4 text-sm leading-6 text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-200"><p className="font-semibold">{zh ? 'SLA 数据不足' : 'Insufficient SLA data'}</p><p className="mt-1">{slaReasonLabel(slaError, sla, zh)}</p><p className="mt-2 text-xs">{zh ? '接口 UP 只代表接口状态，不能替代端到端可用性。' : 'Interface UP does not establish end-to-end availability.'}</p></div>}
          {canEdit && editingSlaPolicy && onSaveSlaPolicy && <form onSubmit={submitPolicy} className="mt-4 space-y-3 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-3"><div className="flex items-center justify-between gap-2"><div><p className="text-xs font-bold text-[var(--heading-text)]">{zh ? 'SLA 策略' : 'SLA policy'}</p><p className="mt-1 text-[10px] text-[var(--muted-text)]">{zh ? '策略保存成功不代表当前 SLA 已达标。' : 'Saving a policy does not mean the current SLA is passing.'}</p></div><ActionButton icon={X} size="sm" onClick={() => setEditingSlaPolicy(false)}>{zh ? '取消' : 'Cancel'}</ActionButton></div><div className="grid gap-2 sm:grid-cols-2">{([['availability_target_pct', zh ? '可用性目标 %' : 'Availability target %'], ['latency_target_ms', zh ? '延迟目标 ms（可空）' : 'Latency target ms (optional)'], ['loss_target_pct', zh ? '丢包目标 %（可空）' : 'Loss target % (optional)'], ['measurement_window_days', zh ? '测量窗口天数' : 'Measurement window days'], ['minimum_coverage_pct', zh ? '最低覆盖 %' : 'Minimum coverage %'], ['minimum_rtt_samples', zh ? '最少 RTT 样本' : 'Minimum RTT samples'], ['minimum_loss_packets', zh ? '最少丢包样本' : 'Minimum loss packets'], ['timezone', zh ? '时区' : 'Timezone']] as const).map(([key, label]) => <label key={key} className="text-[11px] font-semibold text-[var(--muted-text)]">{label}<input type={key === 'timezone' ? 'text' : 'number'} value={formPolicyValue(policyForm, key)} onChange={(event) => updatePolicy(key, event.target.value)} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]" /></label>)}<label className="text-[11px] font-semibold text-[var(--muted-text)]">{zh ? '可用性规则' : 'Availability rule'}<select value={policyForm.availability_rule} onChange={(event) => updatePolicy('availability_rule', event.target.value as PolicyForm['availability_rule'])} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]"><option value="any_success">any_success</option><option value="all_success">all_success</option></select></label><label className="flex items-end gap-2 pb-2 text-[11px] font-semibold text-[var(--muted-text)]"><input type="checkbox" checked={policyForm.maintenance_excluded} onChange={(event) => updatePolicy('maintenance_excluded', event.target.checked)} />{zh ? '排除维护窗口' : 'Exclude maintenance'}</label></div><div className="flex justify-end"><ActionButton icon={Save} variant="accent" type="submit" disabled={savingSlaPolicy}>{savingSlaPolicy ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存策略' : 'Save policy')}</ActionButton></div></form>}
        </div>
      </div>

      <div className={`${alertPanelClass} p-4`}><h3 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '端点与合同' : 'Endpoints and contract'}</h3><div className="mt-3 grid gap-3 md:grid-cols-2">{item.endpoints?.length === 2 ? item.endpoints.map((endpoint) => <EndpointCard key={endpoint.id || endpoint.side} endpoint={endpoint} language={language} />) : <div className="rounded-lg border border-dashed border-[var(--ui-border)] p-3 text-xs text-[var(--muted-text)]">{zh ? '后端未返回完整 A/Z 端点，无法确认端到端路径。' : 'The API did not return a complete A/Z pair; the end-to-end path cannot be confirmed.'}</div>}</div><div className="mt-3 grid gap-2 text-xs text-[var(--muted-text)] sm:grid-cols-3"><span>{zh ? '下行合同' : 'Download contract'}：{item.contracted_download_bps ? `${(item.contracted_download_bps / 1_000_000).toFixed(0)} Mbps` : '--'}</span><span>{zh ? '上行合同' : 'Upload contract'}：{item.contracted_upload_bps ? `${(item.contracted_upload_bps / 1_000_000).toFixed(0)} Mbps` : '--'}</span><span>{zh ? 'SLA 目标' : 'SLA target'}：{formatPercent(item.sla_target_pct)}</span></div></div>
    </section>
  );
};

const Metric: React.FC<{ icon: React.ComponentType<{ size?: number; className?: string }>; label: string; value: string }> = ({ icon: Icon, label, value }) => <div className="rounded-lg bg-[var(--ui-surface-muted)] p-3"><div className="flex items-center gap-2 text-xs text-[var(--muted-text)]"><Icon size={14} />{label}</div><div className="mt-1.5 truncate text-sm font-semibold text-[var(--heading-text)]" title={value}>{value}</div></div>;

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
  const signal = (value?: string) => formatSignal(value, zh);
  return <div className="rounded-lg border border-[var(--ui-border)] p-4 text-sm"><div className="flex items-center justify-between gap-2"><span className="font-semibold text-[var(--heading-text)]">{endpoint.side} · {managed ? (zh ? '托管' : 'Managed') : (zh ? '非托管' : 'Unmanaged')}</span><span className="text-xs text-[var(--muted-text)]">{endpoint.measurement_scope === 'shared_interface' ? (zh ? '共享接口' : 'Shared interface') : endpoint.measurement_scope === 'dedicated' ? (zh ? '专用接口' : 'Dedicated interface') : (zh ? '测量范围未知' : 'Scope unknown')}</span></div><div className="mt-3 grid gap-1.5 leading-5 text-[var(--muted-text)]"><span>{zh ? '站点' : 'Site'}：{endpoint.site_name || endpoint.site_id || '--'}</span>{managed ? <><span>{zh ? '设备' : 'Device'}：{endpoint.device_id || '--'}</span><span>{zh ? '接口' : 'Interface'}：{endpoint.interface_id || '--'} · ifIndex {endpoint.if_index ?? '--'}</span></> : <span>{zh ? '端点名称' : 'Endpoint name'}：{endpoint.endpoint_name || '--'}</span>}<span>{zh ? '端口状态' : 'Port status'}：{signal(sample?.admin_status)} / {signal(sample?.oper_status)}</span><span>{zh ? '采集状态' : 'Collection status'}：{signal(sample?.collection_status)}</span><span>{zh ? '端点角色' : 'Endpoint role'}：{roleLabels[role] || String(role)}</span><span>{zh ? '责任域' : 'Management domain'}：{domainLabels[domain] || String(domain)}</span>{endpoint.vrf_name && <span>VRF：{endpoint.vrf_name}</span>}{endpoint.peer_ip && <span>{zh ? '对端 IP' : 'Peer IP'}：{endpoint.peer_ip}</span>}{endpoint.vlan_id != null && <span>VLAN：{endpoint.vlan_id}</span>}<span>{zh ? '计数器方向' : 'Counter orientation'}：{endpoint.counter_orientation}</span><span>{zh ? '绑定版本' : 'Binding version'}：{endpoint.binding_version ?? '--'}</span><span>{zh ? '测量版本' : 'Measurement version'}：{endpoint.measurement_binding_version ?? '--'}</span>{sample?.sampled_at && <span>{zh ? '采样时间' : 'Sampled'}：{formatDate(sample.sampled_at, zh)}</span>}{endpoint.measurement_scope === 'shared_interface' && <p className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-700 dark:bg-amber-950/20 dark:text-amber-200">{zh ? '共享物理接口：SNMP 计数器是聚合值，线路级利用率/容量告警已停用。' : 'Shared physical interface: SNMP counters are aggregate values; circuit-level utilisation and capacity alerts are disabled.'}</p>}</div></div>;
};

const formPolicyValue = (form: PolicyForm, key: Exclude<keyof PolicyForm, 'availability_rule' | 'maintenance_excluded'>) => String(form[key]);
