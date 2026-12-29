import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RackInfraTreePanel } from './RackInfraTreePanel';
import { RackDeviceDrawer, RackDeviceListSidebar } from './RackDeviceDrawer';
import { RackSingleViewPanel } from './RackSingleViewPanel';
import type { RackLayout, RackSummary } from '../types';

vi.mock('../../../hooks/useSystem', () => ({
  useSystem: () => ({ hasModule: () => false, isExpiredReadonly: false }),
}));

vi.mock('./DevicePortMatrix', () => ({
  DevicePortMatrix: () => <div data-testid="mock-port-matrix" />,
}));

vi.mock('./RackElevation', () => ({
  default: () => <div data-testid="mock-rack-elevation" />,
}));

const mockMatchMedia = (matches: boolean) => {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
};

const sampleRack: RackSummary = {
  id: 'r-1',
  name: 'RACK-A01',
  total_u: 42,
  used_u: 2,
  available_u: 40,
  device_count: 1,
  power_used_watts: 350,
  power_capacity_watts: 5000,
  site_id: 's-1',
  site_label: 'HQ',
  location_id: 'loc-1',
} as RackSummary;

const sampleLayout: RackLayout = {
  id: 'r-1',
  name: 'RACK-A01',
  total_u: 42,
  total_used: 2,
  available_u: 40,
  devices: [
    {
      id: 'd-1',
      name: 'CORE-SW-01',
      device_role: 'core',
      vendor: 'Cisco',
      model: 'N9K-C93180YC',
      start_u: 40,
      height_u: 2,
      u_height: 2,
      position: 'front',
      mount_kind: 'u_mount',
      status: 'active',
      power_watts: 350,
    },
  ],
} as RackLayout;

describe('Batch 5 RackManagement mobile adaptation (<768px)', () => {
  beforeEach(() => {
    mockMatchMedia(true);
  });

  afterEach(() => {
    cleanup();
  });

  it('renders RackInfraTreePanel inside MobileBottomSheet on mobile viewports', () => {
    const onCollapse = vi.fn();
    render(
      <RackInfraTreePanel
        zh
        viewMode="room-overview"
        treeSearch=""
        onTreeSearchChange={vi.fn()}
        onCollapse={onCollapse}
        selectedSiteId=""
        selectedLocationId=""
        unassignedOnlySiteId=""
        selectedRackId=""
        totalRacksCount={1}
        locations={[]}
        locationById={new Map()}
        siteNameById={new Map()}
        planByLocationId={new Map()}
        racks={[sampleRack]}
        unifiedTreeRows={[]}
        collapsedTreeKeys={new Set()}
        treeDragSource={null}
        treeDropHoverKey=""
        onToggleTreeKey={vi.fn()}
        onSetDragSource={vi.fn()}
        onSetDropHoverKey={vi.fn()}
        onRequestRelocation={vi.fn()}
        onSelectAll={vi.fn()}
        onSelectSite={vi.fn()}
        onSelectUnassigned={vi.fn()}
        onSelectLocation={vi.fn()}
        onSelectRack={vi.fn()}
        onOpenNewRoomModal={vi.fn()}
        onOpenNewRackFor={vi.fn()}
        onOpenEditLocation={vi.fn()}
        onRequestDeleteLocation={vi.fn()}
        onOpenEditRack={vi.fn()}
        onDeleteRack={vi.fn()}
        formatLocationPath={(loc) => loc.name}
      />,
    );

    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(screen.getByTestId('rack-infra-tree-mobile-sheet')).toBeTruthy();
    fireEvent.click(screen.getByLabelText('收起资源树'));
    expect(onCollapse).toHaveBeenCalledTimes(1);
  });

  it('renders RackDeviceDrawer and RackDeviceListSidebar in MobileBottomSheet on mobile viewports', () => {
    const onClose = vi.fn();
    render(
      <RackDeviceDrawer
        zh
        viewMode="2d"
        layout={sampleLayout}
        rackVM={null}
        selectedRack={sampleRack}
        selectedRackId="r-1"
        selectedDeviceId="d-1"
        racks={[sampleRack]}
        drawerAssetDetail={null}
        drawerAssetLoading={false}
        drawerStackMembers={[]}
        drawerStackMembersLoading={false}
        showRelocatePanel={false}
        relocateForm={{ rack_id: 'r-1', start_u: 40, position: 'front' }}
        relocateSaving={false}
        relocateError=""
        onClose={onClose}
        onSetViewMode={vi.fn()}
        onDeviceMove={vi.fn()}
        onJumpToPlacement={vi.fn()}
        onToggleRelocatePanel={vi.fn()}
        onChangeRelocateForm={vi.fn()}
        onClearRelocateError={vi.fn()}
        onCancelRelocate={vi.fn()}
        onSaveRelocation={vi.fn()}
        onRemoveDevice={vi.fn()}
      />,
    );

    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(screen.getByTestId('rack-device-drawer-mobile-sheet')).toBeTruthy();
    fireEvent.click(screen.getByLabelText('关闭设备详情'));
    expect(onClose).toHaveBeenCalledTimes(1);

    cleanup();
    const onCloseList = vi.fn();
    render(
      <RackDeviceListSidebar
        zh
        layout={sampleLayout}
        rackVM={null}
        selectedDeviceId="d-1"
        onSelectDevice={vi.fn()}
        onClose={onCloseList}
      />,
    );
    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(screen.getByTestId('rack-device-list-mobile-sheet')).toBeTruthy();
    fireEvent.click(screen.getByLabelText('收起设备清单'));
    expect(onCloseList).toHaveBeenCalledTimes(1);
  });

  it('toggles between Canvas and MobileCardList views in RackSingleViewPanel on mobile', () => {
    const onDeviceSelect = vi.fn();
    render(
      <RackSingleViewPanel
        zh
        viewMode="2d"
        viewSide="front"
        selectedRack={sampleRack}
        siteLabelText="HQ"
        layout={sampleLayout}
        rackVM={null}
        selectedDeviceId={null}
        drawerVisible={false}
        rackScale={1}
        collapseEmpty={false}
        showDeviceList={false}
        isRackFullscreen={false}
        rackScrollRef={React.createRef<HTMLDivElement>()}
        onSetViewSide={vi.fn()}
        onZoomIn={vi.fn()}
        onZoomOut={vi.fn()}
        onResetZoom={vi.fn()}
        onFitToScreen={vi.fn()}
        onScrollToDevices={vi.fn()}
        onToggleCollapseEmpty={vi.fn()}
        onToggleDeviceList={vi.fn()}
        onDownloadRack={vi.fn()}
        onOpenInstallDevice={vi.fn()}
        onOpenInstallDeviceAtU={vi.fn()}
        onDeviceMove={vi.fn(async () => {})}
        onDeviceSelect={onDeviceSelect}
        onFallbackTo2D={vi.fn()}
        onToggleFullscreen={vi.fn()}
      />,
    );

    expect(screen.getByTestId('mock-rack-elevation')).toBeTruthy();
    fireEvent.click(screen.getByTestId('rack-single-mobile-list-btn'));
    expect(screen.getByTestId('rack-single-mobile-list')).toBeTruthy();
    expect(screen.getByText('CORE-SW-01')).toBeTruthy();
    fireEvent.click(screen.getByText('CORE-SW-01'));
    expect(onDeviceSelect).toHaveBeenCalledWith('d-1');
    fireEvent.click(screen.getByTestId('rack-single-mobile-canvas-btn'));
    expect(screen.getByTestId('mock-rack-elevation')).toBeTruthy();
  });
});
