import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Device } from '../types';
import { EMPTY_TAG_FILTER } from '../components/TagConditionPicker';
import TopologyPage from './TopologyPage';

const uplinkGroupsSpy = vi.fn();

vi.mock('../components/TopologyGraph', () => ({
  default: () => <div data-testid="mock-topology-graph" />,
}));

vi.mock('../components/TopologyUplinkGroups', () => ({
  default: (props: Record<string, unknown>) => {
    uplinkGroupsSpy(props);
    return <div data-testid="mock-topology-uplink-groups" />;
  },
}));

vi.mock('../hooks/useTopologyGenerationStatus', () => ({
  useTopologyGenerationStatus: () => ({ refresh: vi.fn() }),
}));

afterEach(() => {
  cleanup();
  uplinkGroupsSpy.mockReset();
});

const makeDevice = (id: string, role: string, siteId = 'site-a'): Device => ({
  id,
  hostname: id,
  ip_address: `10.0.0.${id.length}`,
  platform: 'huawei_vrp',
  status: 'online',
  compliance: 'compliant',
  sn: '',
  model: '',
  version: '',
  role,
  site: siteId,
  site_id: siteId,
  uptime: '',
  connection_method: 'ssh',
  config_history: [],
});

const createBaseProps = (overrides: Partial<React.ComponentProps<typeof TopologyPage>> = {}): React.ComponentProps<typeof TopologyPage> => ({
  language: 'zh',
  topologyDiscoveryRunning: false,
  topologyDiscoveryProgress: null,
  topologyDiscoveryDevices: [],
  topologySites: [{ id: 'site-a', name: 'Site A' }, { id: 'site-b', name: 'Site B' }],
  topologyDataError: '',
  topologyStats: { nodeCount: 0, linkCount: 0, siteCount: 1, atRiskCount: 0, orphanCount: 0 },
  topologyLinkStats: { up: 12, degraded: 2, down: 1, stale: 3 },
  topologySearch: '',
  topologySiteFilter: 'all',
  topologyGraphView: 'all',
  topologyTagFilter: EMPTY_TAG_FILTER,
  topologyRoleFilter: 'all',
  topologyStatusFilter: 'all',
  topologyLinkStatusFilter: 'all',
  topologyProtocolFilter: 'all',
  topologySiteOptions: [{ id: 'site-a', name: 'Site A' }, { id: 'site-b', name: 'Site B' }],
  topologyTagOptions: [],
  topologyTagCandidateDevices: [],
  topologyRoleOptions: ['core', 'distribution', 'access'],
  topologyVisibleDevices: [],
  topologyVisibleLinks: [],
  selectedTopologyDeviceId: null,
  selectedTopologyLinkKey: null,
  selectedTopologyDevice: null,
  selectedTopologyLink: null,
  topologyNeighborDevices: [],
  topologyDeviceLinks: [],
  topologyPriorityDevices: [],
  topologyOrphanDevices: [],
  topologyCanvasRef: React.createRef<HTMLDivElement>(),
  onRefreshTopologyData: vi.fn(),
  onTriggerDiscovery: vi.fn(),
  onCancelDiscovery: vi.fn(),
  onExportMap: vi.fn(),
  onTopologySearchChange: vi.fn(),
  onTopologySiteFilterChange: vi.fn(),
  onTopologyGraphViewChange: vi.fn(),
  onTopologyTagFilterChange: vi.fn(),
  onTopologyRoleFilterChange: vi.fn(),
  onTopologyStatusFilterChange: vi.fn(),
  onTopologyLinkStatusFilterChange: vi.fn(),
  onTopologyProtocolFilterChange: vi.fn(),
  onSelectTopologyDevice: vi.fn(),
  onSelectTopologyLink: vi.fn(),
  onConfirmTopologyRelation: vi.fn(async () => {}),
  loadTopologyHistory: vi.fn(async () => []),
  onOpenWorkspace: vi.fn(),
  onOpenDeviceDetail: vi.fn(),
  onOpenMonitoring: vi.fn(),
  hideStaleLinks: true,
  onHideStaleLinksChange: vi.fn(),
  hideOrphanDevices: false,
  onHideOrphanDevicesChange: vi.fn(),
  formatTopologyPort: (v) => v || '',
  formatTopologyInterfaceTelemetry: () => '',
  formatTopologyLastSeen: () => '',
  formatTopologyOperationalState: (v) => v || '',
  formatTopologyEvidenceLabel: (v) => v || '',
  getTopologyOperationalTone: () => ({ badge: '', panel: '' }),
  ...overrides,
});

describe('TopologyPage', () => {
  it('locks outer page height without outer vertical scroll and anchors more-filters dropdown safely', () => {
    const props = createBaseProps({
      topologyVisibleDevices: [makeDevice('core-1', 'core')],
    });
    const { container } = render(<TopologyPage {...props} />);
    const scrollBody = container.querySelector('.ops-page-scroll')!;
    expect(scrollBody.className).toContain('flex-1');
    expect(scrollBody.className).toContain('min-h-0');
    expect(scrollBody.className).toContain('overflow-hidden');
    expect(scrollBody.className).toContain('flex-col');
    expect(scrollBody.className).not.toContain('overflow-auto');

    const canvasCard = props.topologyCanvasRef.current!;
    expect(canvasCard.className).toContain('flex-1');
    expect(canvasCard.className).toContain('min-h-0');
    expect(canvasCard.className).not.toContain('h-[calc(100vh-196px)]');

    fireEvent.click(screen.getByRole('button', { name: /更多筛选/ }));
    const dropdown = screen.getByLabelText('有线与无线设备').closest('div.absolute')!;
    expect(dropdown.className).toContain('right-0');
    expect(dropdown.className).toContain('sm:left-0');
    expect(dropdown.className).toContain('sm:right-auto');
    expect(dropdown.className).toContain('max-w-[calc(100vw-2rem)]');
  });

  it('renders labeled link-status indicators with title and aria-label in zh and en', () => {
    const { rerender } = render(<TopologyPage {...createBaseProps({ language: 'zh' })} />);
    expect(screen.getByLabelText('正常 12').getAttribute('title')).toBe('正常 12');
    expect(screen.getByLabelText('退化 2').getAttribute('title')).toBe('退化 2');
    expect(screen.getByLabelText('中断 1').getAttribute('title')).toBe('中断 1');
    expect(screen.getByLabelText('陈旧 3').getAttribute('title')).toBe('陈旧 3');

    rerender(<TopologyPage {...createBaseProps({ language: 'en' })} />);
    expect(screen.getByLabelText('Up 12').getAttribute('title')).toBe('Up 12');
    expect(screen.getByLabelText('Degraded 2').getAttribute('title')).toBe('Degraded 2');
    expect(screen.getByLabelText('Down 1').getAttribute('title')).toBe('Down 1');
    expect(screen.getByLabelText('Stale 3').getAttribute('title')).toBe('Stale 3');
  });

  it('defaults large single sites (>12 access or >20 wired) to grouped presentation, allows manual switch to full, and forwards onOpenWorkspace', () => {
    const largeSiteDevices = Array.from({ length: 13 }, (_, idx) => makeDevice(`acc-${idx + 1}`, 'access', 'site-a'));
    const onOpenWorkspace = vi.fn();
    const onSiteFilterChange = vi.fn();
    const props = createBaseProps({
      topologyVisibleDevices: largeSiteDevices,
      onOpenWorkspace,
      onTopologySiteFilterChange: onSiteFilterChange,
    });
    const { rerender } = render(<TopologyPage {...props} />);

    // Enter site view via site dropdown
    const siteSelect = screen.getByTitle('按站点筛选拓扑');
    fireEvent.change(siteSelect, { target: { value: 'site-a' } });
    expect(onSiteFilterChange).toHaveBeenCalledWith('site-a');
    rerender(<TopologyPage {...props} topologySiteFilter="site-a" />);

    const groupedBtn = screen.getByRole('button', { name: '上联分组' });
    const fullBtn = screen.getByRole('button', { name: '完整拓扑' });
    expect(groupedBtn.getAttribute('aria-pressed')).toBe('true');
    expect(fullBtn.getAttribute('aria-pressed')).toBe('false');
    expect(screen.getByTestId('mock-topology-uplink-groups')).toBeTruthy();
    expect(uplinkGroupsSpy).toHaveBeenCalledWith(expect.objectContaining({ onOpenWorkspace }));

    // Manual switch back to full must stick even on subsequent rerenders
    fireEvent.click(fullBtn);
    expect(fullBtn.getAttribute('aria-pressed')).toBe('true');
    rerender(<TopologyPage {...props} topologySiteFilter="site-a" topologyVisibleDevices={[...largeSiteDevices]} />);
    expect(fullBtn.getAttribute('aria-pressed')).toBe('true');

    // Switching to a small site defaults back to full
    const smallSiteDevices = [makeDevice('core-b', 'core', 'site-b'), makeDevice('acc-b1', 'access', 'site-b')];
    fireEvent.change(siteSelect, { target: { value: 'site-b' } });
    rerender(<TopologyPage {...props} topologySiteFilter="site-b" topologyVisibleDevices={smallSiteDevices} />);
    expect(screen.getByRole('button', { name: '完整拓扑' }).getAttribute('aria-pressed')).toBe('true');
  });

  it('renders a compact dismissible bar when discovery completes cleanly and keeps full bar while running or partial', () => {
    const baseRun = {
      id: 'run-1',
      status: 'completed',
      progress_percent: 100,
      processed_devices: 9,
      total_devices: 9,
      success_devices: 9,
      partial_devices: 0,
      failed_devices: 0,
    };
    const { rerender } = render(<TopologyPage {...createBaseProps({ topologyDiscoveryProgress: baseRun })} />);
    expect(screen.getByTestId('topology-discovery-compact-banner')).toBeTruthy();
    expect(screen.getByText('拓扑发现已完成')).toBeTruthy();
    expect(screen.getByText('本轮没有采集异常。')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '收起发现完成提示' }));
    expect(screen.queryByTestId('topology-discovery-compact-banner')).toBeNull();

    // New run ID or non-clean status shows again
    rerender(<TopologyPage {...createBaseProps({ topologyDiscoveryProgress: { ...baseRun, id: 'run-2', status: 'running', progress_percent: 50 } })} />);
    expect(screen.queryByTestId('topology-discovery-compact-banner')).toBeNull();
    expect(screen.getByText('拓扑发现任务执行中')).toBeTruthy();
  });
});
