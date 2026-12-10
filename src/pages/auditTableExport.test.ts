import { describe, expect, it } from 'vitest';
import { buildAuditExportData, formatAuditSourceIp, getAuditExportHeaders } from './auditTableExport';
import type { AuditEvent } from '../types';

const base: AuditEvent = {
  id: '1', event_type: 'LOGIN_FAILED', category: 'identity', severity: 'medium', status: 'failed',
  summary: 'bad password', created_at: '2026-12-10T05:00:00Z', actor_username: 'mallory',
};

const formatters = {
  timestamp: (v: string) => v, summary: (v: string) => v, eventType: (v: string) => v,
  category: (v: string) => v, status: (v: string) => v, severity: (v: AuditEvent['severity']) => v,
  unknownTarget: '未知',
};

describe('audit source IP', () => {
  it('shows a verified address as is', () => {
    expect(formatAuditSourceIp({ source_ip: '203.0.113.7', ip_source: 'trusted_proxy' }, 'zh')).toBe('203.0.113.7');
  });

  it('marks proxy-only or unresolved addresses instead of presenting them as the client', () => {
    expect(formatAuditSourceIp({ source_ip: '172.18.0.5', ip_source: 'unknown' }, 'zh')).toBe('172.18.0.5（来源未确认）');
    expect(formatAuditSourceIp({ source_ip: '', ip_source: null }, 'en')).toBe('Unknown');
  });

  it('exports the source IP column next to the user', () => {
    const headers = getAuditExportHeaders('zh');
    const data = buildAuditExportData([{ ...base, source_ip: '203.0.113.7', ip_source: 'direct' }], 'zh', formatters);
    const column = headers.indexOf('来源 IP');
    expect(column).toBe(headers.indexOf('用户') + 1);
    expect(data.rows[0][column]).toBe('203.0.113.7');
    expect(data.rows[0]).toHaveLength(headers.length);
  });
});
