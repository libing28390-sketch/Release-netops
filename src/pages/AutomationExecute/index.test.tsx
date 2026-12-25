import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Device } from '../../types';
import type { AutomationExecuteTabProps, QuickOpsCapabilitiesData, QuickQueryRunOptions } from './types';
import { AutomationExecuteTab } from './index';
import { jsonResponse, stubFetchRoutes } from '../../test/http';

vi.mock('motion/react', () => ({
  AnimatePresence: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  motion: {
    div: React.forwardRef<HTMLDivElement, React.HTMLAttributes<HTMLDivElement> & { initial?: unknown; animate?: unknown; exit?: unknown; transition?: unknown }>(
      ({ children, initial: _i, animate: _a, exit: _e, transition: _t, ...props }, ref) => <div ref={ref} {...props}>{children}</div>,
    ),
  },
}));
vi.mock('../../components/PageHero', () => ({ default: () => <header /> }));
vi.mock('./components/DeviceSelectionStep', () => ({
  DeviceSelectionStep: ({ showSelectedDrawer, setShowSelectedDrawer, onOpenQuickOps }: { showSelectedDrawer: boolean; setShowSelectedDrawer: (v: boolean) => void; onOpenQuickOps?: () => void }) => (
    <div>
      <button type="button" onClick={() => setShowSelectedDrawer(true)}>Open selected devices</button>
      {onOpenQuickOps && <button type="button" onClick={onOpenQuickOps}>Open Quick Ops</button>}
      {showSelectedDrawer && <p>Selected-device drawer open</p>}
    </div>
  ),
}));
vi.mock('./components/ScenarioSelectionStep', () => ({ ScenarioSelectionStep: () => null }));
vi.mock('./components/ParameterConfigStep', () => ({
  ParameterConfigStep: ({ setConfirmAction, setConfirmModalOpen }: { setConfirmAction: (a: 'validate' | 'apply') => void; setConfirmModalOpen: (o: boolean) => void }) => (
    <button type="button" onClick={() => { setConfirmAction('apply'); setConfirmModalOpen(true); }}>Request confirmation</button>
  ),
}));
vi.mock('./components/ExecutionResultsStep', () => ({ ExecutionResultsStep: () => null }));
vi.mock('./components/QuickQueryOverlay', () => ({
  QuickQueryOverlay: ({ isOpen, hasTargets, capabilities, onRunQuickQuery }: { isOpen: boolean; hasTargets: boolean; capabilities: QuickOpsCapabilitiesData | null; onRunQuickQuery: (l: string, c: string, cat?: string, role?: string, opts?: QuickQueryRunOptions) => void }) =>
    (isOpen && hasTargets) ? (
      <div>
        <p>Quick ops overlay open</p>
        {(capabilities?.actions || []).filter((a) => a.support_status !== 'none').map((action) => (
          <button key={action.operational_category} type="button" onClick={() => onRunQuickQuery(action.label_zh, action.sample_command, action.operational_category, 'normal', { targetDeviceIds: action.supported_device_ids, actionCode: action.action_code })}>
            {action.label_zh}
          </button>
        ))}
      </div>
    ) : null,
}));
vi.mock('./components/QuickQueryResultOverlay', () => ({ QuickQueryResultOverlay: () => null }));
vi.mock('./components/TextFSMDebugger', () => ({ TextFSMDebugger: () => null }));

const device = { id: 'device-1', hostname: 'router-1', ip_address: '192.0.2.1', status: 'online' } as Device;
const noop = vi.fn();
const makeAction = (operational_category: string, action_code: string, icon: string, label_zh: string, label_en: string, sample_command: string) => ({
  operational_category, action_code, group: 'route', icon, label_zh, label_en, channel: 'cli' as const,
  support_status: 'all' as const, supported_count: 1, total_count: 1, supported_device_ids: ['device-1'],
  unsupported_devices: [], sample_command, commands_by_device: { 'device-1': sample_command },
  sources: ['platform_registry'], runtime_detected: false,
});
const mockCapabilitiesResponse: QuickOpsCapabilitiesData = {
  devices: [{ id: 'device-1', hostname: 'router-1', ip_address: '192.0.2.1', platform: 'h3c_comware_v7', profile_platform_code: 'h3c_comware', role: 'core', is_server: false, registry_bound: true }],
  actions: [
    makeAction('bgp_routes', 'get_bgp_routes', '🛤️', 'BGP路由', 'BGP Routes', 'display bgp routing-table ipv4'),
    makeAction('isis', 'get_isis_neighbors', '🧭', 'IS-IS邻居', 'IS-IS Neighbors', 'display isis peer'),
  ],
  published_commands: [], runtime_capability_count: 0,
};

const makeProps = (handleClearSelection = vi.fn(), overrides: Partial<AutomationExecuteTabProps> = {}): AutomationExecuteTabProps => ({
  t: (key) => key, language: 'en', sectionHeaderRowClass: '', devices: [device], rememberedBatchDevices: [device],
  selectedDevice: null, batchMode: true, batchDeviceIds: [device.id], automationSearch: '', scenarioSearch: '',
  savedQueries: [], filteredScenarios: [], quickPlaybookScenario: null, quickPlaybookVars: {},
  quickPlaybookPlatform: 'cisco_ios', quickPlaybookDryRun: false, quickPlaybookConcurrency: 1,
  quickPlaybookPreview: null, quickRiskConfirmed: false, hasQuickTargets: false, quickMissingRequiredFields: [],
  quickHasMixedPlatforms: false, quickPlatformMismatch: false, isQuickPlaybookRunning: false,
  quickExecutionResult: null, executionStatus: '', wsCompleteMsg: null, deviceStatusMap: {},
  quickQueryRunning: false, quickQueryOutput: '', quickQueryLabel: '', quickQueryStructured: null,
  quickQueryView: 'terminal', quickQueryMaximized: false, quickQueryCommands: [],
  quickQueryTable: { category: {}, records: [], columns: [] },
  onNavigate: noop, onAutomationSearchChange: noop, onScenarioSearchChange: noop, onToggleBatchMode: noop,
  onToggleBatchDevice: noop, onRememberDevice: noop, onSelectDevice: noop, handleClearSelection,
  onOpenCustomCommandModal: noop, onOpenScenario: noop, onClearScenario: noop, onQuickPlaybookVarChange: noop,
  onQuickPlaybookConcurrencyChange: noop, onQuickRiskConfirmedChange: noop, onRunValidation: noop, onRunApply: noop,
  onRunQuickQuery: noop, onResetQuickQuery: noop, onQuickQueryViewChange: noop, onQuickQueryMaximizedChange: noop,
  onOpenCommandPreview: noop, onExportQuickQueryTable: noop, copyTextWithFallback: vi.fn().mockResolvedValue(true),
  showToast: vi.fn(), onResetExecutionState: noop, getPlatformLabel: (p) => p, ...overrides,
});

describe('AutomationExecuteTab Escape & Capability-driven Quick Ops behavior', () => {
  beforeEach(() => {
    stubFetchRoutes((url) => url.includes('/api/devices/quick-ops-capabilities')
      ? jsonResponse({ success: true, data: mockCapabilitiesResponse })
      : jsonResponse({ items: [], total: 0, page: 1, page_size: 20 }));
  });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('closes the selected-device drawer before clearing selected devices', () => {
    const clearSelection = vi.fn();
    render(<AutomationExecuteTab {...makeProps(clearSelection)} />);
    expect(screen.queryByText('Quick ops overlay open')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Open selected devices' }));
    expect(screen.getByText('Selected-device drawer open')).toBeTruthy();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByText('Selected-device drawer open')).toBeNull();
    expect(clearSelection).not.toHaveBeenCalled();
  });

  it('closes QuickQueryOverlay on Escape without clearing selected devices', async () => {
    const clearSelection = vi.fn();
    render(<AutomationExecuteTab {...makeProps(clearSelection)} />);
    fireEvent.click(screen.getByRole('button', { name: 'Open Quick Ops' }));
    expect(screen.getByText('Quick ops overlay open')).toBeTruthy();
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByText('Quick ops overlay open')).toBeNull());
    expect(clearSelection).not.toHaveBeenCalled();
  });

  it('opens the apply confirmation as a labelled modal and restores trigger focus on Escape', async () => {
    const onRunApply = vi.fn();
    render(<AutomationExecuteTab {...makeProps(vi.fn(), {
      quickPlaybookScenario: { id: 'scenario-1', risk: 'medium', name: 'Update interface description', name_zh: '更新接口描述', description: 'Update an interface description', variables: [] },
      onRunApply,
    })} />);
    const trigger = screen.getByRole('button', { name: 'Request confirmation' });
    trigger.focus();
    fireEvent.click(trigger);
    expect(screen.getByRole('dialog', { name: 'Confirm Apply' }).getAttribute('aria-modal')).toBe('true');
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(trigger));
    expect(onRunApply).not.toHaveBeenCalled();
  });

  it('loads backend capabilities when opening Quick Ops and executes supported actions', async () => {
    const onRunQuickQuery = vi.fn();
    render(<AutomationExecuteTab {...makeProps(vi.fn(), {
      selectedDevice: { ...device, platform: 'h3c_comware_v7', vendor: 'H3C', role: 'core' },
      batchMode: false, batchDeviceIds: [], onRunQuickQuery,
    })} />);
    fireEvent.click(screen.getByRole('button', { name: 'Open Quick Ops' }));
    fireEvent.click(await screen.findByRole('button', { name: 'BGP路由' }));
    fireEvent.click(await screen.findByRole('button', { name: 'IS-IS邻居' }));
    expect(onRunQuickQuery).toHaveBeenNthCalledWith(1, 'BGP路由', 'display bgp routing-table ipv4', 'bgp_routes', 'normal', expect.objectContaining({ targetDeviceIds: ['device-1'], actionCode: 'get_bgp_routes' }));
    expect(onRunQuickQuery).toHaveBeenNthCalledWith(2, 'IS-IS邻居', 'display isis peer', 'isis', 'normal', expect.objectContaining({ targetDeviceIds: ['device-1'], actionCode: 'get_isis_neighbors' }));
  });
});
