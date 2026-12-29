import React from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AutomationHistoryTab from './index';
import type { AutomationHistoryTabProps, PlaybookExecution } from './types';

const stubMatchMedia = (matches: boolean) => {
  vi.stubGlobal('matchMedia', vi.fn((query: string) => ({
    matches: query === '(max-width: 767px)' ? matches : false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(() => false),
  })));
};

const sampleExecution: PlaybookExecution = {
  id: 'exec-1',
  scenario_name: '核心交换机巡检批次',
  status: 'success',
  created_at: '2026-10-16T08:00:00Z',
  total_devices: 12,
  success_count: 11,
  failed_count: 1,
  author: 'ops-alice',
};

const buildProps = (overrides: Partial<AutomationHistoryTabProps> = {}): AutomationHistoryTabProps => ({
  t: (key) => key,
  language: 'zh',
  devices: [],
  playbookExecutions: [sampleExecution],
  playbookHistoryTotal: 1,
  playbookHistoryPage: 1,
  playbookHistoryStatusFilter: 'all',
  playbookHistoryScenarioSearch: '',
  activeExecutionId: null,
  executionStatus: 'idle',
  wsMessages: [],
  selectedExecutionLoading: false,
  selectedExecutionDetail: null,
  selectedExecDevices: [],
  selectedExecDevicesTotal: 0,
  selectedExecDevicesPage: 1,
  selectedExecDevicesStatusFilter: 'all',
  selectedExecDevicesLoading: false,
  selectedDeviceDetail: null,
  selectedDeviceDetailLoading: false,
  onRefreshHistory: vi.fn(),
  onScenarioSearchChange: vi.fn(),
  onHistoryPageChange: vi.fn(),
  onHistoryStatusFilterChange: vi.fn(),
  onSelectExecution: vi.fn(),
  onDeleteExecution: vi.fn(),
  onExecDevicesStatusFilterChange: vi.fn(),
  onExecDevicesPageChange: vi.fn(),
  onSelectExecDevice: vi.fn(),
  onCloseDeviceDetail: vi.fn(),
  onRerun: vi.fn(),
  ...overrides,
});

describe('AutomationHistoryTab mobile adaptation', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('renders mobile cards instead of the wide desktop table below 768px', async () => {
    stubMatchMedia(true);
    const onSelectExecution = vi.fn();
    const user = userEvent.setup();
    render(<AutomationHistoryTab {...buildProps({ onSelectExecution })} />);

    expect(screen.getByTestId('automation-history-mobile-list')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByText('核心交换机巡检批次')).toBeTruthy();
    expect(screen.getByText('ops-alice')).toBeTruthy();
    expect(screen.getByText('12')).toBeTruthy();

    await user.click(screen.getByRole('button', { name: '查看执行详情' }));
    expect(onSelectExecution).toHaveBeenCalledWith(sampleExecution);
  });

  it('keeps the desktop table at or above 768px', () => {
    stubMatchMedia(false);
    render(<AutomationHistoryTab {...buildProps()} />);

    expect(screen.queryByTestId('automation-history-mobile-list')).toBeNull();
    expect(screen.getByRole('table')).toBeTruthy();
  });
});
