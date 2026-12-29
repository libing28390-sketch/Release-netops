import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Device } from '../types';
import TopologyDeviceContextMenu from './TopologyDeviceContextMenu';

const makeDevice = (overrides: Partial<Device> = {}): Device => ({
  id: 'dev-sw-01',
  hostname: 'ACCESS-SW-01',
  ip_address: '10.20.1.10',
  platform: 'cisco_ios',
  status: 'online',
  compliance: 'compliant',
  sn: 'SN-100',
  model: 'C9300',
  version: '17.6',
  role: 'access',
  site: 'site-a',
  site_id: 'site-a',
  uptime: '3 days',
  connection_method: 'ssh',
  config_history: [],
  password: 'NeverExposePassword',
  snmp_community: 'NeverExposeCommunity',
  ...overrides,
});

const hasModules = (mods: string[]) => {
  const set = new Set(mods);
  return (mod: string) => set.has(mod);
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('TopologyDeviceContextMenu', () => {
  it('renders authorized actions for Viewer vs Operator, supports zh/en labels, and fires zero requests on open', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const onSelectAction = vi.fn();
    const onClose = vi.fn();
    const dev = makeDevice();
    const allModules = hasModules([
      'cmdb',
      'topology',
      'monitoring',
      'terminal_basic',
      'config_basic',
      'automation',
    ]);

    const { rerender } = render(
      <TopologyDeviceContextMenu
        device={dev}
        position={{ x: 100, y: 120 }}
        userRole="Viewer"
        hasModule={allModules}
        allowedDeviceIds={[dev.id]}
        language="zh"
        onSelectAction={onSelectAction}
        onClose={onClose}
      />,
    );

    const menu = screen.getByRole('menu');
    expect(menu.getAttribute('data-device-id')).toBe(dev.id);
    const viewerItems = screen.getAllByRole('menuitem');
    expect(viewerItems.map((el) => el.getAttribute('data-quick-op-id'))).toEqual([
      'asset_details',
      'interfaces',
      'neighbors',
      'monitoring',
      'alerts',
    ]);
    expect(screen.queryByRole('menuitem', { name: /SSH/ })).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();

    // Re-render as Operator in English -> controlled entrypoints appear.
    rerender(
      <TopologyDeviceContextMenu
        device={dev}
        position={{ x: 100, y: 120 }}
        userRole="Operator"
        hasModule={allModules}
        allowedDeviceIds={[dev.id]}
        language="en"
        onSelectAction={onSelectAction}
        onClose={onClose}
      />,
    );
    const opItems = screen.getAllByRole('menuitem');
    expect(opItems.map((el) => el.getAttribute('data-quick-op-id'))).toEqual([
      'asset_details',
      'interfaces',
      'neighbors',
      'monitoring',
      'alerts',
      'ssh_terminal',
      'configuration',
      'config_backup',
      'diagnostics',
    ]);
    expect(screen.getByRole('separator')).toBeTruthy();
    expect(menu.textContent).toContain('SSH / Terminal');
    expect(menu.textContent).not.toContain('NeverExposePassword');
    expect(menu.textContent).not.toContain('NeverExposeCommunity');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('supports full keyboard navigation (ArrowDown/ArrowUp/Home/End/Enter/Escape) and outside-click close', () => {
    const onSelectAction = vi.fn();
    const onClose = vi.fn();
    const dev = makeDevice();

    render(
      <TopologyDeviceContextMenu
        device={dev}
        position={{ x: 120, y: 140 }}
        userRole="Viewer"
        hasModule={hasModules(['cmdb', 'topology'])}
        allowedDeviceIds={[dev.id]}
        language="en"
        onSelectAction={onSelectAction}
        onClose={onClose}
      />,
    );

    const menu = screen.getByRole('menu');
    const items = screen.getAllByRole('menuitem');
    expect(items).toHaveLength(3);
    expect(document.activeElement).toBe(items[0]);

    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(items[1]);

    fireEvent.keyDown(menu, { key: 'End' });
    expect(document.activeElement).toBe(items[2]);

    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(items[0]);

    fireEvent.keyDown(menu, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(items[2]);

    fireEvent.keyDown(menu, { key: 'Home' });
    expect(document.activeElement).toBe(items[0]);

    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    fireEvent.keyDown(menu, { key: 'Enter' });
    expect(onSelectAction).toHaveBeenCalledTimes(1);
    expect(onSelectAction.mock.calls[0][0].id).toBe('interfaces');
    expect(onSelectAction.mock.calls[0][0].target.autoExecute).toBe(false);
    expect(onSelectAction.mock.calls[0][1]).toBe(dev);
    expect(onClose).toHaveBeenCalledTimes(1);

    // Escape closes menu
    onClose.mockClear();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);

    // Outside click closes menu
    onClose.mockClear();
    fireEvent.mouseDown(document.body);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('shows explicit read-only unmanaged-neighbor notice and hides all managed actions', () => {
    const unmanaged = makeDevice({
      id: 'unmanaged::lldp-peer-01',
      hostname: 'EXT-PEER-01',
      is_unmanaged: true,
      connected_device_ids: ['dev-core-01'],
    });
    const onSelectAction = vi.fn();

    render(
      <TopologyDeviceContextMenu
        device={unmanaged}
        position={{ x: 200, y: 180 }}
        userRole="Administrator"
        hasModule={hasModules(['cmdb', 'topology', 'monitoring', 'terminal_basic', 'config_basic', 'automation'])}
        allowedDeviceIds={['dev-core-01']}
        language="zh"
        onSelectAction={onSelectAction}
        onClose={vi.fn()}
      />,
    );

    expect(screen.getByTestId('topology-context-menu-unmanaged-notice').textContent).toContain('未纳管邻居');
    const items = screen.getAllByRole('menuitem');
    expect(items.map((el) => el.getAttribute('data-quick-op-id'))).toEqual(['neighbors']);
  });

  it('renders empty state with zero action buttons and zero requests when device is out of scope or unauthorized', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const dev = makeDevice({ id: 'dev-secret-site' });
    const onSelectAction = vi.fn();

    render(
      <TopologyDeviceContextMenu
        device={dev}
        position={{ x: 50, y: 50 }}
        userRole="Administrator"
        hasModule={hasModules(['cmdb', 'topology', 'monitoring', 'terminal_basic'])}
        allowedDeviceIds={['dev-other-site']}
        language="en"
        onSelectAction={onSelectAction}
        onClose={vi.fn()}
      />,
    );

    expect(screen.queryAllByRole('menuitem')).toHaveLength(0);
    expect(screen.getByTestId('topology-context-menu-empty').textContent).toContain('outside your authorized scope');
    expect(onSelectAction).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('clamps menu coordinates inside the viewport bounds', () => {
    Object.defineProperty(window, 'innerWidth', { value: 800, configurable: true });
    Object.defineProperty(window, 'innerHeight', { value: 600, configurable: true });

    render(
      <TopologyDeviceContextMenu
        device={makeDevice()}
        position={{ x: 790, y: 590 }}
        userRole="Viewer"
        hasModule={hasModules(['cmdb', 'topology'])}
        allowedDeviceIds={['dev-sw-01']}
        language="zh"
        onSelectAction={vi.fn()}
        onClose={vi.fn()}
      />,
    );

    const menu = screen.getByRole('menu');
    const left = parseFloat(menu.style.left);
    const top = parseFloat(menu.style.top);
    expect(left).toBeLessThanOrEqual(800 - 256 - 8);
    expect(top).toBeLessThanOrEqual(600 - 280 - 8);
    expect(left).toBeGreaterThanOrEqual(8);
    expect(top).toBeGreaterThanOrEqual(8);
  });
});
