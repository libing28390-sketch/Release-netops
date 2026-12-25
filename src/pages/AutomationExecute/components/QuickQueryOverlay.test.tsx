import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Device } from '../../../types';
import type { QuickOpsCapabilitiesData } from '../types';
import { QuickQueryOverlay } from './QuickQueryOverlay';

vi.mock('motion/react', () => ({
  AnimatePresence: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  motion: { div: ({ children, initial: _i, animate: _a, exit: _e, ...props }: React.HTMLAttributes<HTMLDivElement> & Record<string, unknown>) => <div {...props}>{children}</div> },
}));

const devices = [
  { id: 'dev-1', hostname: 'core-sw-1', ip_address: '10.0.0.1', status: 'online', platform: 'huawei_vrp', role: 'core' } as Device,
  { id: 'dev-2', hostname: 'acc-sw-2', ip_address: '10.0.0.2', status: 'online', platform: 'huawei_vrp', role: 'access' } as Device,
];
const unsupportedRole = { device_id: 'dev-2', hostname: 'acc-sw-2', reason: '设备角色 (access) 不适用该查询', source: 'role_policy' as const, runtime_detected: false };
const makeAction = (overrides: Record<string, unknown>) => ({
  group: 'route', channel: 'cli' as const, total_count: 2, unsupported_devices: [],
  sources: ['platform_registry'], runtime_detected: false, ...overrides,
}) as QuickOpsCapabilitiesData['actions'][number];
const capabilities: QuickOpsCapabilitiesData = {
  devices: [
    { id: 'dev-1', hostname: 'core-sw-1', ip_address: '10.0.0.1', platform: 'huawei_vrp', profile_platform_code: 'huawei_vrp', role: 'core', is_server: false, registry_bound: true },
    { id: 'dev-2', hostname: 'acc-sw-2', ip_address: '10.0.0.2', platform: 'huawei_vrp', profile_platform_code: 'huawei_vrp', role: 'access', is_server: false, registry_bound: true },
  ],
  actions: [
    makeAction({ operational_category: 'interfaces', action_code: 'get_interface_brief', group: 'net', icon: '📡', label_zh: '接口状态', label_en: 'Interfaces', support_status: 'all', supported_count: 2, supported_device_ids: ['dev-1', 'dev-2'], sample_command: 'display interface brief', commands_by_device: { 'dev-1': 'display interface brief', 'dev-2': 'display interface brief' } }),
    makeAction({ operational_category: 'bgp', action_code: 'get_bgp_neighbors', icon: '🌐', label_zh: 'BGP邻居', label_en: 'BGP Neighbors', support_status: 'partial', supported_count: 1, supported_device_ids: ['dev-1'], unsupported_devices: [unsupportedRole], sample_command: 'display bgp peer', commands_by_device: { 'dev-1': 'display bgp peer' } }),
    makeAction({ operational_category: 'bfd', action_code: 'get_bfd_sessions', icon: '⚡', label_zh: 'BFD会话', label_en: 'BFD Sessions', support_status: 'none', supported_count: 0, supported_device_ids: [], unsupported_devices: [{ device_id: 'dev-1', hostname: 'core-sw-1', reason: '设备侧未开启该功能', source: 'runtime', runtime_detected: true, error_snippet: 'Error: BFD is not enabled.' }, unsupportedRole], sample_command: '', commands_by_device: {}, sources: [], runtime_detected: true }),
  ],
  published_commands: [{ command: 'display interface brief', action_code: 'get_interface_brief', name_zh: '接口状态', name_en: 'Interface Status', supported_device_ids: ['dev-1', 'dev-2'], supported_count: 2, total_count: 2 }],
  runtime_capability_count: 1,
};
const renderOverlay = (overrides: Partial<React.ComponentProps<typeof QuickQueryOverlay>> = {}) => {
  const onRunQuickQuery = vi.fn();
  const onReprobeCapabilities = vi.fn();
  render(<QuickQueryOverlay isZh isOpen onClose={vi.fn()} targetDevices={devices} handleClearSelection={vi.fn()} capabilities={capabilities} capabilitiesLoading={false} capabilitiesError="" onRefreshCapabilities={vi.fn()} onReprobeCapabilities={onReprobeCapabilities} quickQueryRunning={false} onRunQuickQuery={onRunQuickQuery} hasTargets {...overrides} />);
  return { onRunQuickQuery, onReprobeCapabilities };
};

afterEach(() => cleanup());

describe('QuickQueryOverlay capability-driven 3-state UX', () => {
  it('renders full, partial (1/2) and collapsed unsupported states and skips unsupported devices on click', () => {
    const { onRunQuickQuery, onReprobeCapabilities } = renderOverlay();
    expect(screen.getByText('接口状态')).toBeTruthy();
    expect(screen.getByText('1/2 台支持')).toBeTruthy();
    fireEvent.click(screen.getByText('BGP邻居'));
    expect(onRunQuickQuery).toHaveBeenCalledWith('BGP邻居', 'display bgp peer', 'bgp', 'normal', expect.objectContaining({ targetDeviceIds: ['dev-1'], actionCode: 'get_bgp_neighbors', skippedDevices: [expect.objectContaining({ device_id: 'dev-2', hostname: 'acc-sw-2' })] }));
    expect(screen.queryByText('BFD会话')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /当前设备不支持（1 项）/ }));
    expect(screen.getByText('BFD会话')).toBeTruthy();
    expect(screen.getByText('运行时学习')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '重新检测' }));
    expect(onReprobeCapabilities).toHaveBeenCalledWith('get_bfd_sessions');
  });

  it('warns and disables running an unpublished command on bound devices', () => {
    const { onRunQuickQuery } = renderOverlay();
    const input = screen.getByPlaceholderText(/display interface brief/);
    fireEvent.change(input, { target: { value: 'df -h' } });
    expect(screen.getByText(/不在当前设备已发布平台动作白名单中/)).toBeTruthy();
    expect((screen.getByRole('button', { name: '执行查询' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onRunQuickQuery).not.toHaveBeenCalled();
  });

  it('hides stale capability cards while capabilitiesLoading is true', () => {
    renderOverlay({ capabilitiesLoading: true });
    expect(screen.getByText(/正在检测所选设备的真实支持能力/)).toBeTruthy();
    expect(screen.queryByText('接口状态')).toBeNull();
  });
});
