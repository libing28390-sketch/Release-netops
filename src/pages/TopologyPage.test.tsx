import React from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Device } from '../types';
import { EMPTY_TAG_FILTER } from '../components/TagConditionPicker';
import { clearTopologyReturnContext, saveTopologyReturnContext } from '../domain/topologyQuickOps';
import TopologyPage from './TopologyPage';

const graphSpy = vi.fn();
const uplinkGroupsSpy = vi.fn();
const impactPanelSpy = vi.fn();
const pathPanelSpy = vi.fn();

vi.mock('../components/TopologyGraph', () => ({
  default: (props: Record<string, unknown>) => {
    graphSpy(props);
    return <div data-testid="mock-topology-graph" />;
  },
}));

vi.mock('../components/TopologyUplinkGroups', () => ({
  default: (props: Record<string, unknown>) => {
    uplinkGroupsSpy(props);
    return <div data-testid="mock-topology-uplink-groups" />;
  },
}));

vi.mock('../components/TopologyImpactPanel', () => ({
  default: (props: Record<string, unknown>) => {
    impactPanelSpy(props);
    if (!props.open) return null;
    return (
      <div data-testid="mock-topology-impact-panel">
        <button
          type="button"
          onClick={() => (props.onHighlightChange as (h: unknown) => void)?.({
            targetIds: ['core-1'],
            directAdjacentIds: ['acc-1'],
            potentialImpactIds: [],
            alternatePathIds: [],
            insufficientEvidenceIds: [],
          })}
        >
          emit-impact-highlight
        </button>
        <button type="button" onClick={() => (props.onClose as () => void)?.()}>
          close-impact-panel
        </button>
      </div>
    );
  },
}));

vi.mock('../components/TopologyPathPanel', () => ({
  default: (props: Record<string, unknown>) => {
    pathPanelSpy(props);
    if (!props.open) return null;
    return (
      <div data-testid="mock-topology-path-panel" data-has-ipam={String(Boolean(props.hasIpamModule))}>
        <button
          type="button"
          onClick={() => (props.onHighlightChange as (h: unknown) => void)?.({
            hopDeviceIds: ['core-1', 'acc-1'],
            hopEdgeKeys: ['e1'],
            complete: true,
            stopReason: null,
          })}
        >
          emit-path-highlight
        </button>
        <button type="button" onClick={() => (props.onClose as () => void)?.()}>
          close-path-panel
        </button>
      </div>
    );
  },
}));

vi.mock('../hooks/useTopologyGenerationStatus', () => ({
  useTopologyGenerationStatus: () => ({ refresh: vi.fn() }),
}));

afterEach(() => {
  cleanup();
  graphSpy.mockReset();
  uplinkGroupsSpy.mockReset();
  impactPanelSpy.mockReset();
  pathPanelSpy.mockReset();
  clearTopologyReturnContext('test-user');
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
    expect(screen.queryByRole('button', { name: '关闭发现结果提示' })).toBeNull();
    const partial = { ...baseRun, id: 'run-2', status: 'partial', partial_devices: 1, success_devices: 8 };
    rerender(<TopologyPage {...createBaseProps({ topologyDiscoveryProgress: partial })} />);
    fireEvent.click(screen.getByRole('button', { name: '关闭发现结果提示' }));
    expect(screen.queryByText('拓扑发现完成，有异常')).toBeNull();
    rerender(<TopologyPage {...createBaseProps({ topologyDiscoveryProgress: { ...partial, id: 'run-3' } })} />);
    expect(screen.getByText('拓扑发现完成，有异常')).toBeTruthy();
  });
});


it('dismisses the SNMP warning through polling and shows new or recurring failures', () => {
  const failed = { ...makeDevice('core1', 'core'), topology_collection_protocol_results: { snmp: { status: 'failed', detail: 'timeout' } } };
  const healthy = makeDevice('core2', 'core');
  const page = (...devices: Device[]) => <TopologyPage {...createBaseProps({ topologyVisibleDevices: devices })} />;
  const { rerender } = render(page(failed, healthy));
  const dismiss = () => fireEvent.click(screen.getByRole('button', { name: '关闭采集异常与邻居提示' }));
  expect(screen.getByText(/SNMP 超时/)).toBeTruthy();
  dismiss();
  rerender(page(healthy, { ...failed }));
  expect(screen.queryByText('需要关注')).toBeNull();
  rerender(page({ ...failed, topology_collection_protocol_results: { snmp: { status: 'failed', detail: 'authentication failed' } } }));
  expect(screen.getByText(/SNMP 认证失败/)).toBeTruthy();
  dismiss();
  rerender(page(healthy));
  rerender(page(failed));
  expect(screen.getByText('需要关注')).toBeTruthy();
});

describe('TopologyPage PR03 interaction fixes', () => {
  it('keeps diagnostics dismissed across 10 polls and zh<->en language switches, but re-shows on new issue or new discovery run without mutating state', () => {
    const failedA: Device = {
      ...makeDevice('core-1', 'core'),
      topology_collection_status: 'failed',
      topology_collection_error_code: 'snmp_timeout',
      topology_collection_protocol_results: {
        snmp: { status: 'failed', detail: 'SNMP timed out' },
        ssh: { status: 'partial', detail: 'partial neighbor output' },
      },
    };
    const unmatched: Device = {
      ...makeDevice('unmatched-1', 'external'),
      is_unmanaged: true,
      topology_match_reason_code: 'cli_system_name_not_found_in_cmdb',
    };
    const healthy = makeDevice('core-2', 'core');
    const onRefresh = vi.fn();
    const onTrigger = vi.fn();
    const run1 = {
      id: 'run-1',
      status: 'partial',
      total_devices: 3,
      processed_devices: 3,
      success_devices: 2,
      partial_devices: 1,
      failed_devices: 0,
      progress_percent: 100,
    };

    const { rerender } = render(
      <TopologyPage
        {...createBaseProps({
          language: 'zh',
          topologyDiscoveryProgress: run1,
          topologyVisibleDevices: [failedA, unmatched, healthy],
          onRefreshTopologyData: onRefresh,
          onTriggerDiscovery: onTrigger,
        })}
      />,
    );

    expect(screen.getByText('需要关注')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '关闭采集异常与邻居提示' }));
    expect(screen.queryByText('需要关注')).toBeNull();
    expect(onRefresh).not.toHaveBeenCalled();
    expect(onTrigger).not.toHaveBeenCalled();
    expect(failedA.topology_collection_status).toBe('failed');

    // 10 consecutive polls with reordered cloned device arrays must stay dismissed
    for (let poll = 0; poll < 10; poll += 1) {
      const devices = poll % 2 === 0
        ? [{ ...healthy }, { ...unmatched }, { ...failedA, topology_collection_protocol_results: { ...failedA.topology_collection_protocol_results } }]
        : [{ ...failedA }, { ...healthy }, { ...unmatched }];
      rerender(
        <TopologyPage
          {...createBaseProps({
            language: 'zh',
            topologyDiscoveryProgress: { ...run1 },
            topologyVisibleDevices: devices,
          })}
        />,
      );
      expect(screen.queryByText('需要关注')).toBeNull();
    }

    // Switching zh -> en -> zh must NOT re-open dismissed banner
    rerender(
      <TopologyPage
        {...createBaseProps({
          language: 'en',
          topologyDiscoveryProgress: { ...run1 },
          topologyVisibleDevices: [failedA, unmatched, healthy],
        })}
      />,
    );
    expect(screen.queryByText('Needs attention')).toBeNull();

    rerender(
      <TopologyPage
        {...createBaseProps({
          language: 'zh',
          topologyDiscoveryProgress: { ...run1 },
          topologyVisibleDevices: [failedA, unmatched, healthy],
        })}
      />,
    );
    expect(screen.queryByText('需要关注')).toBeNull();

    // New discovery run must re-show the banner
    rerender(
      <TopologyPage
        {...createBaseProps({
          language: 'en',
          topologyDiscoveryProgress: { ...run1, id: 'run-2' },
          topologyVisibleDevices: [failedA, unmatched, healthy],
        })}
      />,
    );
    expect(screen.getByText('Needs attention')).toBeTruthy();
    expect(screen.getByText(/SNMP timed out, SSH partially failed/)).toBeTruthy();
  });

  it('shows explicit non-fabricating truncation warning when topologyDataTruncated is true', () => {
    const { rerender } = render(<TopologyPage {...createBaseProps({ language: 'zh', topologyDataTruncated: false })} />);
    expect(screen.queryByTestId('topology-truncation-banner')).toBeNull();

    rerender(
      <TopologyPage
        {...createBaseProps({
          language: 'zh',
          topologyDataTruncated: true,
          topologyTruncationInfo: { linksTruncated: true, linksLimit: 20000, graphTruncated: false, graphLimit: null },
        })}
      />,
    );
    const zhBanner = screen.getByTestId('topology-truncation-banner');
    expect(zhBanner.textContent).toContain('拓扑数据已截断');
    expect(zhBanner.textContent).toContain('链路上限 20000');

    rerender(
      <TopologyPage
        {...createBaseProps({
          language: 'en',
          topologyDataTruncated: true,
          topologyTruncationInfo: { linksTruncated: false, linksLimit: null, graphTruncated: true, graphLimit: 20000 },
        })}
      />,
    );
    const enBanner = screen.getByTestId('topology-truncation-banner');
    expect(enBanner.textContent).toContain('Topology data truncated');
    expect(enBanner.textContent).toContain('graph limit 20000');
  });

  it('never hides >500 or skipped discovery anomalies and supports load-more pagination & error feedback', () => {
    const loadMore = vi.fn(async () => true);
    const progress = {
      id: 'run-500',
      status: 'completed',
      total_devices: 700,
      processed_devices: 700,
      success_devices: 150,
      partial_devices: 300,
      failed_devices: 240,
      skipped_devices: 10,
      progress_percent: 100,
    };

    const { rerender } = render(
      <TopologyPage
        {...createBaseProps({
          language: 'zh',
          topologyDiscoveryProgress: progress,
          topologyDiscoveryDevices: [
            { device_id: 'dev-1', hostname: 'sw-1', ip_address: '10.0.0.1', status: 'failed', error_code: 'snmp_timeout' },
            { device_id: 'dev-2', hostname: 'sw-2', ip_address: '10.0.0.2', status: 'skipped', error_code: 'topology_license_denied' },
          ],
          topologyDiscoveryDevicePagination: { limit: 500, offset: 0, total: 700, has_more: true, loaded: 500 },
          topologyDiscoveryHasMoreDevices: true,
          loadMoreTopologyDiscoveryDevices: loadMore,
        })}
      />,
    );

    // Must NOT show clean compact banner when failed/partial/skipped > 0
    expect(screen.queryByTestId('topology-discovery-compact-banner')).toBeNull();
    expect(screen.getByText(/跳过 10/)).toBeTruthy();

    const details = screen.getByTestId('topology-discovery-anomalies-details');
    expect(details.textContent).toContain('sw-1');
    expect(details.textContent).toContain('sw-2');
    expect(details.textContent).toContain('topology_license_denied');
    expect(details.textContent).toContain('已加载 500 / 700');

    const loadMoreBtn = screen.getByRole('button', { name: '加载更多异常明细' });
    fireEvent.click(loadMoreBtn);
    expect(loadMore).toHaveBeenCalledTimes(1);

    // Loading state disables button; error state surfaces failure explicitly
    rerender(
      <TopologyPage
        {...createBaseProps({
          language: 'en',
          topologyDiscoveryProgress: progress,
          topologyDiscoveryDevices: [],
          topologyDiscoveryDevicePagination: { limit: 500, offset: 0, total: 700, has_more: true, loaded: 500 },
          topologyDiscoveryHasMoreDevices: true,
          topologyDiscoveryLoadingMore: true,
          topologyDiscoveryLoadMoreError: 'network timeout',
          loadMoreTopologyDiscoveryDevices: loadMore,
        })}
      />,
    );
    expect(screen.queryByTestId('topology-discovery-compact-banner')).toBeNull();
    expect(screen.getByRole('alert').textContent).toContain('network timeout');
    expect((screen.getByRole('button', { name: 'Loading...' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('closes Tag Picker on outside click, Escape key, and mutually excludes More Filters', () => {
    render(<TopologyPage {...createBaseProps({ language: 'zh' })} />);

    const tagBtn = screen.getByRole('button', { name: /标签/ });
    const moreBtn = screen.getByRole('button', { name: /更多筛选/ });

    // Open Tag Picker -> Escape closes it
    fireEvent.click(tagBtn);
    expect(screen.getByText(/标签条件（支持嵌套/)).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByText(/标签条件（支持嵌套/)).toBeNull();

    // Open Tag Picker -> inside click keeps open, outside mousedown closes it
    fireEvent.click(tagBtn);
    const popoverHeading = screen.getByText(/标签条件（支持嵌套/);
    fireEvent.mouseDown(popoverHeading);
    expect(screen.getByText(/标签条件（支持嵌套/)).toBeTruthy();
    fireEvent.mouseDown(document.body);
    expect(screen.queryByText(/标签条件（支持嵌套/)).toBeNull();

    // Opening More Filters closes Tag Picker and vice versa
    fireEvent.click(tagBtn);
    expect(screen.getByText(/标签条件（支持嵌套/)).toBeTruthy();
    fireEvent.click(moreBtn);
    expect(screen.queryByText(/标签条件（支持嵌套/)).toBeNull();
    expect(screen.getByLabelText('有线与无线设备')).toBeTruthy();
    fireEvent.click(tagBtn);
    expect(screen.queryByLabelText('有线与无线设备')).toBeNull();
    expect(screen.getByText(/标签条件（支持嵌套/)).toBeTruthy();
  });

  it('guards document.exitFullscreen safely and supports fullscreen toggle in Uplink Groups mode', async () => {
    const largeSiteDevices = Array.from({ length: 13 }, (_, idx) => makeDevice(`acc-${idx + 1}`, 'access', 'site-a'));
    const canvasRef = React.createRef<HTMLDivElement>();
    const exitFullscreenMock = vi.fn().mockRejectedValue(new Error('not fullscreen'));
    const requestFullscreenMock = vi.fn().mockRejectedValue(new Error('blocked'));

    const origFullscreenElDesc = Object.getOwnPropertyDescriptor(document, 'fullscreenElement');
    const origExitFullscreen = document.exitFullscreen;
    let currentFullscreenEl: Element | null = null;
    Object.defineProperty(document, 'fullscreenElement', {
      configurable: true,
      get: () => currentFullscreenEl,
    });
    Object.defineProperty(document, 'exitFullscreen', {
      configurable: true,
      writable: true,
      value: exitFullscreenMock,
    });

    try {
      const props = createBaseProps({
        language: 'zh',
        topologyCanvasRef: canvasRef,
        topologyVisibleDevices: largeSiteDevices,
      });
      const { rerender } = render(<TopologyPage {...props} />);

      // Switch into site-a (defaults to Uplink Groups)
      fireEvent.change(screen.getByTitle('按站点筛选拓扑'), { target: { value: 'site-a' } });
      rerender(<TopologyPage {...props} topologySiteFilter="site-a" />);

      canvasRef.current!.requestFullscreen = requestFullscreenMock;

      // Entering fullscreen calls requestFullscreen and does NOT call exitFullscreen when fullscreenElement is null
      const enterBtn = screen.getByRole('button', { name: '全屏显示' });
      fireEvent.click(enterBtn);
      expect(requestFullscreenMock).toHaveBeenCalledTimes(1);
      expect(exitFullscreenMock).not.toHaveBeenCalled();

      // Simulate browser entering fullscreen
      currentFullscreenEl = canvasRef.current;
      fireEvent(document, new Event('fullscreenchange'));

      const exitBtn = screen.getByRole('button', { name: '退出全屏' });
      fireEvent.click(exitBtn);
      expect(exitFullscreenMock).toHaveBeenCalledTimes(1);

      // Allow rejected promises to settle without unhandled rejection
      await Promise.resolve();
    } finally {
      if (origFullscreenElDesc) Object.defineProperty(document, 'fullscreenElement', origFullscreenElDesc);
      else delete (document as unknown as Record<string, unknown>).fullscreenElement;
      Object.defineProperty(document, 'exitFullscreen', {
        configurable: true,
        writable: true,
        value: origExitFullscreen,
      });
    }
  });
});

describe('TopologyPage P1 integration (PR05-PR08)', () => {
  it('keeps smartDetailMode=false by default and toggles cleanly to/from baseline', () => {
    const devices = [makeDevice('core-1', 'core', 'site-a'), makeDevice('acc-1', 'access', 'site-a')];
    const props = createBaseProps({ topologyVisibleDevices: devices });
    const { rerender } = render(<TopologyPage {...props} />);

    fireEvent.change(screen.getByTitle('按站点筛选拓扑'), { target: { value: 'site-a' } });
    rerender(<TopologyPage {...props} topologySiteFilter="site-a" />);

    const toggle = screen.getByTestId('topology-smart-detail-toggle');
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    expect(graphSpy.mock.calls.at(-1)?.[0]?.smartDetailMode).toBe(false);

    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    expect(graphSpy.mock.calls.at(-1)?.[0]?.smartDetailMode).toBe(true);

    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    expect(graphSpy.mock.calls.at(-1)?.[0]?.smartDetailMode).toBe(false);
  });

  it('wires PR06 context menu to both TopologyGraph and TopologyUplinkGroups, enforces role/license, saves return context, and notifies when restored target is deleted/revoked', () => {
    const devA = makeDevice('core-1', 'core', 'site-a');
    const largeDevices = [
      devA,
      ...Array.from({ length: 13 }, (_, idx) => makeDevice(`acc-${idx + 1}`, 'access', 'site-a')),
    ];
    const onNavigateQuickOp = vi.fn();
    const onSelectDevice = vi.fn();
    const onSelectLink = vi.fn();
    const onSiteFilterChange = vi.fn();
    const onShowToast = vi.fn();

    const props = createBaseProps({
      language: 'zh',
      userRole: 'Viewer',
      userIdentity: 'test-user',
      hasModule: (mod) => mod === 'cmdb' || mod === 'topology',
      topologyVisibleDevices: largeDevices,
      onNavigateQuickOp,
      onSelectTopologyDevice: onSelectDevice,
      onSelectTopologyLink: onSelectLink,
      onTopologySiteFilterChange: onSiteFilterChange,
      onShowToast,
    });
    const { rerender, unmount } = render(<TopologyPage {...props} />);

    // Enter site-a (large site -> grouped)
    fireEvent.change(screen.getByTitle('按站点筛选拓扑'), { target: { value: 'site-a' } });
    rerender(<TopologyPage {...props} topologySiteFilter="site-a" />);

    // Both TopologyGraph and TopologyUplinkGroups receive onDeviceContextMenu
    const graphHandler = graphSpy.mock.calls.at(-1)?.[0]?.onDeviceContextMenu as ((d: Device, pos: { x: number; y: number }) => void) | undefined;
    const groupHandler = uplinkGroupsSpy.mock.calls.at(-1)?.[0]?.onDeviceContextMenu as ((d: Device, pos: { x: number; y: number }) => void) | undefined;
    expect(typeof graphHandler).toBe('function');
    expect(typeof groupHandler).toBe('function');

    // Open context menu via uplink groups handler
    act(() => {
      groupHandler?.(devA, { x: 120, y: 160 });
    });
    expect(screen.getByRole('menu')).toBeTruthy();
    // Viewer + cmdb+topology only: Asset details visible, Operator SSH/Config hidden
    const assetDetailsItem = screen.getByRole('menuitem', { name: /资产详情/ });
    expect(assetDetailsItem).toBeTruthy();
    expect(screen.queryByRole('menuitem', { name: /SSH/ })).toBeNull();
    expect(screen.queryByRole('menuitem', { name: /告警/ })).toBeNull();

    // Clicking Asset details navigates safely and persists return context
    fireEvent.click(assetDetailsItem);
    expect(onNavigateQuickOp).toHaveBeenCalledWith(
      '/assets/network-devices?device_id=core-1',
      expect.objectContaining({ openInNewTab: false }),
    );
    unmount();

    // Simulate returning when target device `core-1` has been deleted or revoked from scope,
    // including restoring tagFilter and sticking restored sitePresentation='full' even on a large site,
    // and deferring selection validation until topologySiteFilter matches restored siteFilter.
    saveTopologyReturnContext({
      siteFilter: 'site-a',
      searchTerm: 'core',
      tagFilter: { groups: [{ operator: 'and', conditions: [{ key: 'tag_id', operator: 'and', value: 'tag-prod' }] }] },
      viewMode: 'site',
      sitePresentation: 'full',
      selectedDeviceId: 'deleted-or-revoked-id',
      selectedLinkKey: null,
    }, 'test-user');

    const onTagFilterChange = vi.fn();
    const returnProps = createBaseProps({
      language: 'zh',
      userIdentity: 'test-user',
      topologySiteFilter: 'all',
      topologyVisibleDevices: Array.from({ length: 13 }, (_, idx) => makeDevice(`rem-${idx + 1}`, 'access', 'site-a')),
      onTopologySiteFilterChange: onSiteFilterChange,
      onTopologyTagFilterChange: onTagFilterChange,
      onSelectTopologyDevice: onSelectDevice,
      onSelectTopologyLink: onSelectLink,
      onShowToast,
    });
    const { rerender: rerenderReturn } = render(<TopologyPage {...returnProps} />);

    expect(onSiteFilterChange).toHaveBeenCalledWith('site-a');
    expect(onTagFilterChange).toHaveBeenCalledWith(
      expect.objectContaining({
        expression: expect.objectContaining({ tag_ids: ['tag-prod'] }),
      }),
    );
    // Validation waits until topologySiteFilter catches up to 'site-a' (no premature false notice)
    expect(screen.queryByTestId('topology-return-context-notice')).toBeNull();

    // Parent applies site-a -> validation runs cleanly and restored sitePresentation='full' sticks
    rerenderReturn(<TopologyPage {...returnProps} topologySiteFilter="site-a" />);
    expect(onSelectDevice).toHaveBeenCalledWith(null);
    expect(screen.getByTestId('topology-return-context-notice')).toBeTruthy();
    expect(screen.getByRole('button', { name: '完整拓扑' }).getAttribute('aria-pressed')).toBe('true');
    expect(onShowToast).toHaveBeenCalled();
  });

  it('prioritizes selected link edge over source device in PR07 ImpactPanel when a link is selected', () => {
    const devices = [makeDevice('core-1', 'core', 'site-a'), makeDevice('acc-1', 'access', 'site-a')];
    const link = {
      id: 'edge-123',
      link_key: 'core-1::gi0/1--acc-1::gi0/1',
      source_device_id: 'core-1',
      target_device_id: 'acc-1',
      evidence_sources: ['lldp'],
    };
    const props = createBaseProps({
      language: 'zh',
      topologySiteFilter: 'site-a',
      topologyVisibleDevices: devices,
      topologyVisibleLinks: [link],
      selectedTopologyDeviceId: 'core-1',
      selectedTopologyDevice: devices[0],
      selectedTopologyLinkKey: link.link_key,
      selectedTopologyLink: link,
    });
    const { rerender } = render(<TopologyPage {...props} />);
    fireEvent.change(screen.getByTitle('按站点筛选拓扑'), { target: { value: 'site-a' } });
    rerender(<TopologyPage {...props} topologySiteFilter="site-a" />);

    fireEvent.click(screen.getByTestId('topology-impact-toggle'));
    const lastImpactProps = impactPanelSpy.mock.calls.at(-1)?.[0];
    expect(lastImpactProps?.targetEdgeId).toBe('edge-123');
    expect(lastImpactProps?.targetDeviceId).toBeNull();
    expect(lastImpactProps?.targetLabel).toBe(link.link_key);
  });

  it('wires PR07 ImpactPanel & PR08 PathPanel highlights (with real hasIpamModule) and clears them on close, site change, and auth change', () => {
    const devices = [makeDevice('core-1', 'core', 'site-a'), makeDevice('acc-1', 'access', 'site-a')];
    const baseProps = createBaseProps({
      language: 'zh',
      userIdentity: 'test-user',
      authRevisionKey: 'rev-1',
      hasModule: (mod) => mod === 'cmdb' || mod === 'topology',
      topologyVisibleDevices: devices,
      selectedTopologyDeviceId: 'core-1',
      selectedTopologyDevice: devices[0],
    });
    const { rerender } = render(<TopologyPage {...baseProps} />);

    fireEvent.change(screen.getByTitle('按站点筛选拓扑'), { target: { value: 'site-a' } });
    rerender(<TopologyPage {...baseProps} topologySiteFilter="site-a" />);

    // Open Impact Panel -> emit highlight -> verify passed to TopologyGraph
    fireEvent.click(screen.getByTestId('topology-impact-toggle'));
    expect(screen.getByTestId('mock-topology-impact-panel')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'emit-impact-highlight' }));
    expect(graphSpy.mock.calls.at(-1)?.[0]?.impactHighlight).toEqual(
      expect.objectContaining({ targetIds: ['core-1'], directAdjacentIds: ['acc-1'] }),
    );

    // Close Impact Panel -> highlight cleared
    fireEvent.click(screen.getByRole('button', { name: 'close-impact-panel' }));
    expect(screen.queryByTestId('mock-topology-impact-panel')).toBeNull();
    expect(graphSpy.mock.calls.at(-1)?.[0]?.impactHighlight).toBeNull();

    // Open Path Panel -> verify hasIpamModule=false under cmdb+topology -> emit highlight
    fireEvent.click(screen.getByTestId('topology-path-toggle'));
    const pathPanel = screen.getByTestId('mock-topology-path-panel');
    expect(pathPanel.getAttribute('data-has-ipam')).toBe('false');
    fireEvent.click(screen.getByRole('button', { name: 'emit-path-highlight' }));
    expect(graphSpy.mock.calls.at(-1)?.[0]?.pathHighlight).toEqual(
      expect.objectContaining({ hopDeviceIds: ['core-1', 'acc-1'], complete: true }),
    );

    // Auth/license revision change clears panel & highlight immediately
    rerender(
      <TopologyPage
        {...baseProps}
        topologySiteFilter="site-a"
        authRevisionKey="rev-2"
        hasModule={(mod) => mod === 'cmdb' || mod === 'topology' || mod === 'ipam'}
      />,
    );
    expect(screen.queryByTestId('mock-topology-path-panel')).toBeNull();
    expect(graphSpy.mock.calls.at(-1)?.[0]?.pathHighlight).toBeNull();

    // Re-opening Path Panel with ipam enabled forwards hasIpamModule=true, and site switch clears it
    fireEvent.click(screen.getByTestId('topology-path-toggle'));
    expect(screen.getByTestId('mock-topology-path-panel').getAttribute('data-has-ipam')).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'emit-path-highlight' }));
    expect(graphSpy.mock.calls.at(-1)?.[0]?.pathHighlight).not.toBeNull();

    rerender(
      <TopologyPage
        {...baseProps}
        topologySiteFilter="site-b"
        authRevisionKey="rev-2"
        hasModule={(mod) => mod === 'cmdb' || mod === 'topology' || mod === 'ipam'}
      />,
    );
    expect(screen.queryByTestId('mock-topology-path-panel')).toBeNull();
    expect(graphSpy.mock.calls.at(-1)?.[0]?.pathHighlight).toBeNull();
  });
});
