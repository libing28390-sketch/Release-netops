import type { TableExportData } from '../components/ui/TableExportMenu';
import type { AuditEvent } from '../types';

export interface AuditExportFormatters {
  timestamp: (value: string) => string;
  summary: (value: string) => string;
  eventType: (value: string) => string;
  category: (value: string) => string;
  status: (value: string) => string;
  severity: (value: AuditEvent['severity']) => string;
  unknownTarget: string;
  sourceIp?: (event: AuditEvent) => string;
}

export const getAuditExportHeaders = (language: string) => language === 'zh'
  ? ['时间', '摘要', '事件类型', '分类', '目标', '用户', '来源 IP', '状态', '严重度']
  : ['Timestamp', 'Summary', 'Event Type', 'Category', 'Target', 'User', 'Source IP', 'Status', 'Severity'];

export function buildAuditExportData(
  events: AuditEvent[],
  language: string,
  formatters: AuditExportFormatters,
): TableExportData {
  return {
    headers: getAuditExportHeaders(language),
    rows: events.map((event) => [
      formatters.timestamp(event.created_at),
      formatters.summary(event.summary),
      formatters.eventType(event.event_type),
      formatters.category(event.category),
      event.target_name || formatters.unknownTarget,
      event.actor_username || 'system',
      formatters.sourceIp ? formatters.sourceIp(event) : formatAuditSourceIp(event, language),
      formatters.status(event.status),
      formatters.severity(event.severity),
    ]),
  };
}

/** Never present an unresolved or proxy-only address as the real client. */
export function formatAuditSourceIp(event: Pick<AuditEvent, 'source_ip' | 'ip_source'>, language: string): string {
  const ip = (event.source_ip || '').trim();
  if (!ip) return language === 'zh' ? '未知' : 'Unknown';
  if (event.ip_source === 'unknown') return language === 'zh' ? `${ip}（来源未确认）` : `${ip} (unverified)`;
  return ip;
}
