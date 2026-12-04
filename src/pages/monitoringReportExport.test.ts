import { describe, expect, it } from 'vitest';
import { buildMonitoringReportExportData, formatPps, toNullableNumber } from './monitoringReportExport';

describe('monitoring report export values', () => {
  it.each([
    [null, null],
    [undefined, null],
    ['', null],
    ['   ', null],
    [Number.NaN, null],
    [Number.POSITIVE_INFINITY, null],
    [true, null],
    [0, 0],
    ['0', 0],
    ['12.5', 12.5],
  ])('converts %s without treating missing or invalid values as zero', (value, expected) => {
    expect(toNullableNumber(value)).toBe(expected);
  });

  it('keeps measured zero distinct from missing and preserves small pps values', () => {
    expect(formatPps(0)).toBe('0.00 pps');
    expect(formatPps('0')).toBe('0.00 pps');
    expect(formatPps(0.005)).toBe('<0.01 pps');
    expect(formatPps(null)).toBe('—');
    expect(formatPps(Number.POSITIVE_INFINITY)).toBe('—');
  });

  it('exports interface status, split error/discard rates, units and quality fields', () => {
    const data = buildMonitoringReportExportData([
      {
        id: 'if-1', hostname: 'core-1', vendor: 'Cisco', ip_address: '192.0.2.1', site_name: 'DC-1', role: 'core',
        interface_name: 'Gi0/1', description: 'uplink', admin_status: 'UP', oper_status: 'DOWN', speed_str: '1 Gbps',
        in_bps_str: '10 Mbps', out_bps_str: '20 Mbps', max_util: 80, error_rate_pps: 0.2, discard_rate_pps: 0,
        errors_5m: 1, discards_5m: 0, alert_level: 'WARNING', advice: 'Inspect link',
        utilization_quality: 'partial', error_rate_quality: 'current', discard_rate_quality: 'current',
        sample_quality: 'partial', sample_time: '2026-09-28T00:00:00Z', queried_at: '2026-09-28T00:01:00Z',
      },
      { id: 'if-2', hostname: 'core-2', max_util: null, alert_level: 'NORMAL', total_errors: 0 },
    ], 'interfaces', 'en');

    expect(data.headers).toContain('Admin status');
    expect(data.headers).toContain('Error rate');
    expect(data.headers).toContain('Discard rate');
    expect(data.rows[0]).toEqual(expect.arrayContaining([
      'core-1', 'UP', 'DOWN', '10 Mbps', '20 Mbps', '80.0%', '0.20 pps', '0.00 pps', '1', '0', 'PARTIAL',
    ]));
    expect(data.rows[1]).toContain('NOT_ASSESSED');
    expect(data.rows[1]).not.toContain('0.0 pps');
  });

  it('exports device metric quality separately and keeps partial risk visible', () => {
    const data = buildMonitoringReportExportData([
      {
        hostname: 'sw-1', ip_address: '192.0.2.3', vendor: 'Cisco', platform: 'ios', site_name: 'DC-1', role: 'core',
        status: 'ONLINE', cpu_usage: 0, memory_usage: null, temperature_str: '35 C', risk_level: 'PARTIAL_DATA',
        advice: 'Memory is unavailable', sample_quality: 'PARTIAL',
        metric_quality: { cpu_usage: 'CURRENT', memory_usage: 'NO_DATA', temperature: 'STALE' },
      },
    ], 'devices', 'zh');

    expect(data.headers).toContain('CPU 质量');
    expect(data.headers).toContain('内存质量');
    expect(data.rows[0]).toContain('0.0%');
    expect(data.rows[0]).toContain('CURRENT');
    expect(data.rows[0]).toContain('NO_DATA');
    expect(data.rows[0]).toContain('PARTIAL_DATA');
    expect(data.rows[0]).not.toContain('正常');
  });

  it('exports ICMP loss separately from probe failure and execution errors', () => {
    const data = buildMonitoringReportExportData([
      {
        name: 'WAN-1', isp: 'ISP-A', target: '198.51.100.1', target_type: 'ICMP', active_str: 'Enabled',
        latency_ms: 12, packet_loss: 1, probe_failure_pct: 5, attempts: 20, measured_runs: 10,
        packets_sent: 100, packets_received: 99, execution_error_count: 2, status: 'STALE',
        probe_status: 'SUCCESS', sample_quality: 'STALE',
      },
    ], 'outbound', 'en', { resource_coverage_pct: 50 });

    expect(data.headers).toContain('Measured ICMP packet loss');
    expect(data.headers).toContain('Probe failure rate');
    expect(data.headers).toContain('Measured runs');
    expect(data.headers).toContain('Packets sent');
    expect(data.headers).toContain('Packets received');
    expect(data.headers).toContain('Probe sample coverage');
    expect(data.headers).toContain('Execution errors');
    expect(data.rows[0]).toEqual(expect.arrayContaining(['1.0%', '5.0%', '20', '10', '2', 'STALE']));
    expect(data.rows[0]).toEqual(expect.arrayContaining(['100', '99', 'STALE', 'SUCCESS', '50.0%']));
    expect(data.headers).not.toContain('Measured packets');
    expect(data.headers).not.toContain('Link health');
    expect(data.rows[0]).toHaveLength(data.headers.length);
  });
});
