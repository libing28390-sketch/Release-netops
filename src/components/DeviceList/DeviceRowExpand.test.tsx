import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { Device } from '../../types';
import DeviceRowExpand from './DeviceRowExpand';

afterEach(cleanup);

describe('DeviceRowExpand health score', () => {
  it('shows unavailable when no health score is available instead of displaying zero', () => {
    const device = {
      id: 'device-unknown-health',
      hostname: 'edge-01',
      ip_address: '192.0.2.1',
      status: 'online',
      health_status: 'unknown',
      health_score_available: false,
      health_score: null,
      health_summary: '',
      open_alert_count: 0,
      compliance: 'unknown',
      connection_method: 'ssh',
      model: '',
      sn: '',
      version: '',
      uptime: '',
      cpu_history: [],
      memory_history: [],
    } as unknown as Device;

    render(<DeviceRowExpand device={device} language="zh" deviceConnectionChecks={{}} />);

    expect(screen.getByText('待核验')).toBeTruthy();
    expect(screen.getByText('暂无数据')).toBeTruthy();
    expect(screen.queryByText('评分: 0')).toBeNull();
  });
});
