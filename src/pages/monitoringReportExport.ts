import type { TableExportData } from '../components/ui/TableExportMenu';

export type MonitoringReportTab = 'interfaces' | 'devices' | 'outbound';

const unavailable = '—';

export const toNullableNumber = (value: unknown): number | null => {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null;
  if (typeof value !== 'string' || value.trim() === '') return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
};

const metric = (value: unknown, suffix = '', decimals = 1): string => {
  const number = toNullableNumber(value);
  return number === null ? unavailable : `${number.toFixed(decimals)}${suffix}`;
};

export const formatPps = (value: unknown): string => {
  const number = toNullableNumber(value);
  if (number === null) return unavailable;
  if (number > 0 && number < 0.01) return '<0.01 pps';
  return `${number.toFixed(2)} pps`;
};

const sampleTime = (value: unknown, language: 'zh' | 'en'): string => {
  if (typeof value !== 'string' || !value.trim()) return unavailable;
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime()) ? value : timestamp.toLocaleString(language === 'zh' ? 'zh-CN' : 'en-US');
};

const qualityFor = (value: unknown, fallback: unknown = 'unknown'): string => {
  const quality = String(value || fallback || 'unknown').trim().toUpperCase();
  return quality || 'UNKNOWN';
};

export function buildMonitoringReportExportData(
  items: Array<Record<string, any>>,
  tab: MonitoringReportTab,
  language: 'zh' | 'en',
  summary: Record<string, any> = {},
): TableExportData {
  const zh = language === 'zh';

  if (tab === 'interfaces') {
    return {
      headers: zh
        ? ['设备名称', '厂商', '管理 IP', '站点', '角色', '接口名称', '管理状态', '运行状态', '物理速率', '入方向流量', '出方向流量', '峰值带宽利用率', '错误速率', '丢弃速率', '错误增量(5m)', '丢弃增量(5m)', '预警等级', '处置建议', '利用率质量', '错误质量', '丢弃质量', '数据质量', '采样时间', '查询时间']
        : ['Device name', 'Vendor', 'Management IP', 'Site', 'Role', 'Interface', 'Admin status', 'Oper status', 'Physical speed', 'Inbound traffic', 'Outbound traffic', 'Peak bandwidth utilization', 'Error rate', 'Discard rate', 'Errors (5m)', 'Discards (5m)', 'Alert level', 'Advice', 'Utilization quality', 'Error quality', 'Discard quality', 'Data quality', 'Sample time', 'Queried at'],
      rows: items.map((item) => {
        const maxUtil = toNullableNumber(item.max_util);
        const utilizationQuality = qualityFor(item.utilization_quality, item.sample_quality);
        const alert = maxUtil === null
          ? 'NOT_ASSESSED'
          : String(item.alert_level || 'UNKNOWN').toUpperCase();
        return [
          item.hostname || '', item.vendor || '', item.ip_address || '', item.site_name || '', item.role || '',
          item.interface_name || '', item.admin_status || 'UNKNOWN', item.oper_status || 'UNKNOWN', item.speed_str ?? unavailable,
          item.in_bps_str ?? unavailable, item.out_bps_str ?? unavailable,
          maxUtil === null ? unavailable : `${maxUtil.toFixed(1)}%`,
          formatPps(item.error_rate_pps), formatPps(item.discard_rate_pps),
          metric(item.errors_5m, '', 0), metric(item.discards_5m, '', 0), alert,
          maxUtil === null ? (zh ? '利用率暂不可评估' : 'Utilization not assessed') : (item.advice || ''),
          utilizationQuality,
          qualityFor(item.error_rate_quality, item.error_quality),
          qualityFor(item.discard_rate_quality, item.error_quality),
          qualityFor(item.sample_quality), sampleTime(item.sample_time, language), sampleTime(item.queried_at, language),
        ];
      }),
    };
  }

  if (tab === 'devices') {
    return {
      headers: zh
        ? ['设备名称', '管理 IP', '厂商', '平台', '站点', '角色', '在线状态', 'CPU 使用率', 'CPU 质量', '内存利用率', '内存质量', '温度', '温度质量', '资源风险', '评估建议', '数据质量', '采样时间', '查询时间']
        : ['Hostname', 'Management IP', 'Vendor', 'Platform', 'Site', 'Role', 'Online status', 'CPU usage', 'CPU quality', 'Memory usage', 'Memory quality', 'Temperature', 'Temperature quality', 'Resource risk', 'Assessment advice', 'Data quality', 'Sample time', 'Queried at'],
      rows: items.map((item) => {
        const cpu = toNullableNumber(item.cpu_usage);
        const mem = toNullableNumber(item.memory_usage);
        const quality = qualityFor(item.sample_quality);
        const risk = String(item.risk_level || 'UNKNOWN').toUpperCase();
        const notAssessed = ['NO_DATA', 'UNKNOWN', 'STALE', 'ERROR', 'AMBIGUOUS'].includes(risk)
          || (cpu === null && mem === null);
        return [
          item.hostname || '', item.ip_address || '', item.vendor || '', item.platform || '', item.site_name || '', item.role || '',
          item.status || 'UNKNOWN', metric(cpu, '%'), qualityFor(item.metric_quality?.cpu_usage),
          metric(mem, '%'), qualityFor(item.metric_quality?.memory_usage), item.temperature_str ?? unavailable,
          qualityFor(item.metric_quality?.temperature), risk,
          notAssessed ? (zh ? '资源状态暂不可评估' : 'Resource status not assessed') : (item.advice || ''),
          quality, sampleTime(item.sample_time, language), sampleTime(item.queried_at, language),
        ];
      }),
    };
  }

  return {
    headers: zh
      ? ['探针名称', '运营商', '探测地址', '协议类型', '启用状态', '延迟', 'ICMP 实测丢包率', '探测失败率', '探测次数', '已测运行数', '发送包数', '接收包数', '执行错误', '目标探测状态', '最新探测结果', '数据质量', '采样时间', '统计窗口', '目标样本覆盖率']
      : ['Probe name', 'ISP', 'Target address', 'Protocol', 'Active status', 'Latency', 'Measured ICMP packet loss', 'Probe failure rate', 'Attempts', 'Measured runs', 'Packets sent', 'Packets received', 'Execution errors', 'Probe status', 'Latest probe result', 'Sample quality', 'Sample time', 'Window', 'Probe sample coverage'],
    rows: items.map((item) => [
      item.name || '', item.isp || '', item.target || '', item.target_type || '', item.active_str || '',
      metric(item.latency_ms, ' ms'), metric(item.packet_loss, '%'), metric(item.probe_failure_pct, '%'),
      metric(item.attempts ?? item.attempt_count, '', 0), metric(item.measured_runs, '', 0),
      metric(item.packets_sent, '', 0), metric(item.packets_received, '', 0), metric(item.execution_error_count, '', 0),
      item.status ?? unavailable, item.probe_status ?? unavailable, qualityFor(item.sample_quality),
      sampleTime(item.sampled_at ?? item.sample_time, language), item.window_start && item.window_end
        ? `${sampleTime(item.window_start, language)} – ${sampleTime(item.window_end, language)}`
        : unavailable,
      metric(summary.resource_coverage_pct, '%'),
    ]),
  };
}
