import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Device } from '../types';
import TopologyUplinkGroups, { buildTopologyUplinkGrouping } from './TopologyUplinkGroups';

vi.mock('../hooks/useTopologyIcons', () => ({ useTopologyIcons: () => ({ customIconUrl: () => undefined }), }));

afterEach(cleanup);

const device = (id: string, role: string, hostname = id): Device => ({
  id,
  hostname,
  ip_address: `192.0.2.${id.length}`,
  platform: 'test',
  status: 'online',
  compliance: 'unknown',
  sn: '',
  model: '',
  version: '',
  role,
  site: 'test',
  uptime: '',
  connection_method: 'none',
  config_history: [],
});

const physicalLink = (
  source_device_id: string,
  target_device_id: string,
  source_port = '',
  target_port = '',
) => ({source_device_id, target_device_id, source_port, target_port, relation_type: 'PHYSICAL', inferred: false,});

describe('TopologyUplinkGroups', () => {
  it('shows a single access device directly while retaining both physical uplinks', () => {
    const devices = [ device('dist-b', 'distribution', '汇聚二'), device('access-1', 'access', '接入一'), device('dist-a', 'distribution', '汇聚一'), ];
    const links = [
      physicalLink('access-1', 'dist-b'),
      physicalLink('dist-a', 'access-1'),
      { ...physicalLink('access-1', 'dist-b'), id: 'inferred', relation_type: 'HIERARCHICAL', inferred: true },
    ];
    const grouping = buildTopologyUplinkGrouping(devices, links);
    expect(grouping.accessGroups).toHaveLength(1);
    expect(grouping.accessGroups[0].parents.map((parent) => parent.id)).toEqual(['dist-a', 'dist-b']);
    expect(grouping.accessGroups[0].devices.map((item) => item.id)).toEqual(['access-1']);
    const onNodeClick = vi.fn();
    const { container } = render(<TopologyUplinkGroups devices={devices} links={links} language="zh" onNodeClick={onNodeClick} />);
    const group = container.querySelector<HTMLElement>('[data-uplink-group]')!;
    expect(group.textContent).toContain('2 路上联');
    expect(group.textContent).not.toMatch(/汇聚一|汇聚二/);
    expect(group.querySelector('[aria-expanded]')).toBeNull();
    fireEvent.click(within(group).getByRole('button', { name: '接入一' }));
    expect(onNodeClick).toHaveBeenCalledWith(devices[1]);
  });
  it('expands a multi-device access group by its member count', () => {
    const devices = [ device('dist-a', 'distribution', '汇聚一'), device('access-1', 'access', '接入一'), device('access-2', 'access', '接入二'), ];
    const links = [physicalLink('dist-a', 'access-1'), physicalLink('dist-a', 'access-2')];
    render(<TopologyUplinkGroups devices={devices} links={links} language="zh" selectedNodeId="dist-a" onNodeClick={vi.fn()} />);
    const group = screen.getByRole('button', { name: '2 台接入设备' });
    expect(group.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(group);
    expect(screen.getByRole('button', { name: '接入一' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '接入二' })).toBeTruthy();
  });
  it('keeps inferred-only relationships under uplink pending and lists APs by wired parent', () => {
    const devices = [
      device('access-1', 'access', '接入一'),
      device('ap-1', 'wireless_ap', 'AP 一'),
      device('wlc-1', 'wireless_controller', '控制器一'),
      device('access-2', 'access', '接入二'),
    ];
    const links = [
      { ...physicalLink('access-2', 'access-1'), relation_type: 'HIERARCHICAL', inferred: true },
      { ...physicalLink('access-2', 'access-1'), inferred: true },
      physicalLink('ap-1', 'access-1', 'GigabitEthernet0/0/8', 'GigabitEthernet0/0/18'),
    ];
    const grouping = buildTopologyUplinkGrouping(devices, links);
    expect(grouping.inferredLinkCount).toBe(1);
    expect(grouping.accessGroups.find((group) => group.parents.length === 0)?.devices).toHaveLength(2);
    expect(grouping.upstreams.get('ap-1')?.map((parent) => parent.device.hostname)).toEqual(['接入一']);
    render(<TopologyUplinkGroups devices={devices} links={links} language="zh" onNodeClick={vi.fn()} />);
    expect(screen.getAllByText('上联待确认').length).toBeGreaterThan(0);
    expect(screen.getByRole('region', { name: '无线控制器' }).textContent).toContain('控制器一');
    const apGroup = screen.getByRole('button', { name: '接入组无线 AP · 1 AP' });
    expect(apGroup.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByRole('button', { name: 'AP 一' })).toBeTruthy();
    fireEvent.click(apGroup);
    expect(apGroup.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByRole('button', { name: 'AP 一' })).toBeNull();
    const pending = grouping.accessGroups.find((group) => group.parents.length === 0);
    expect(pending?.devices.map((item) => item.id)).toEqual(['access-1', 'access-2']);
  });
  it('shows selected-device parent ports and routes device clicks to production selection', () => {
    const switchDevice = device('access-1', 'access', '接入一');
    const ap = device('ap-1', 'wireless_ap', 'AP 一');
    const onNodeClick = vi.fn();
    render(
      <TopologyUplinkGroups
        devices={[switchDevice, ap]}
        links={[physicalLink('ap-1', 'access-1', 'GigabitEthernet0/0/8', 'Ten-GigabitEthernet1/0/1')]}
        language="zh"
        selectedNodeId="ap-1"
        onNodeClick={onNodeClick}
      />,
    );
    expect(screen.getByRole('complementary', { name: '设备详情' }).textContent).toContain('Ten-GigabitEthernet1/0/1 ↔ GigabitEthernet0/0/8');
    const topologyCanvas = screen.getByRole('region', { name: '上联分组拓扑画布' });
    const parentButton = within(topologyCanvas).getByRole('button', { name: '接入一' });
    expect(parentButton.getAttribute('data-uplink-parent')).toBe('true');
    fireEvent.click(parentButton);
    expect(onNodeClick).toHaveBeenCalledWith(switchDevice);
  });

  it('keeps the detail drawer closed when selectedNodeId is null or missing and supports closing & workspace login', () => {
    const fw = { ...device('fw-1', 'firewall', '出口防火墙'), model: 'USG6600', uptime: '12 days 04:10:00.00', cpu_usage: 23.4, memory_usage: 51.2 };
    const core = device('core-1', 'core', '核心一');
    const onCloseDetail = vi.fn();
    const onOpenWorkspace = vi.fn();
    const { rerender } = render(
      <TopologyUplinkGroups
        devices={[fw, core]}
        links={[physicalLink('core-1', 'fw-1')]}
        language="zh"
        selectedNodeId={null}
        onNodeClick={vi.fn()}
        onCloseDetail={onCloseDetail}
        onOpenWorkspace={onOpenWorkspace}
      />,
    );
    expect(screen.queryByRole('complementary', { name: '设备详情' })).toBeNull();
    expect(screen.getByText('防火墙 · 1 台')).toBeTruthy();

    rerender(
      <TopologyUplinkGroups
        devices={[fw, core]}
        links={[physicalLink('core-1', 'fw-1')]}
        language="zh"
        selectedNodeId="non-existent"
        onNodeClick={vi.fn()}
        onCloseDetail={onCloseDetail}
        onOpenWorkspace={onOpenWorkspace}
      />,
    );
    expect(screen.queryByRole('complementary', { name: '设备详情' })).toBeNull();

    rerender(
      <TopologyUplinkGroups
        devices={[fw, core]}
        links={[physicalLink('core-1', 'fw-1')]}
        language="zh"
        selectedNodeId="fw-1"
        onNodeClick={vi.fn()}
        onCloseDetail={onCloseDetail}
        onOpenWorkspace={onOpenWorkspace}
      />,
    );
    const drawer = screen.getByRole('complementary', { name: '设备详情' });
    expect(drawer.textContent).toContain('TEST / USG6600');
    expect(drawer.textContent).toContain('23.4%');
    expect(drawer.textContent).toContain('51.2%');
    fireEvent.click(within(drawer).getByRole('button', { name: '登录' }));
    expect(onOpenWorkspace).toHaveBeenCalledWith(fw);
    fireEvent.click(within(drawer).getByRole('button', { name: '关闭设备详情' }));
    expect(onCloseDetail).toHaveBeenCalledTimes(1);
  });

  it('derives mixed edge band title from edge device roles', () => {
    const devices = [device('fw-1', 'firewall', '防火墙一'), device('rtr-1', 'router', '路由器一')];
    render(<TopologyUplinkGroups devices={devices} links={[]} language="zh" onNodeClick={vi.fn()} />);
    expect(screen.getByText('路由器 / 防火墙 · 2 台')).toBeTruthy();
  });

  it('groups large distribution layers (>6 devices with core/edge uplinks) into collapsible cards', () => {
    const coreA = device('core-a', 'core', '核心A');
    const coreB = device('core-b', 'core', '核心B');
    const dists = Array.from({ length: 8 }, (_, i) => device(`dist-${i + 1}`, 'distribution', `汇聚${i + 1}`));
    const links = [
      ...dists.slice(0, 5).map((d) => physicalLink(d.id, coreA.id)),
      ...dists.slice(5).map((d) => physicalLink(d.id, coreB.id)),
    ];
    const onNodeClick = vi.fn();
    render(
      <TopologyUplinkGroups
        devices={[coreA, coreB, ...dists]}
        links={links}
        language="zh"
        selectedNodeId={null}
        onNodeClick={onNodeClick}
      />,
    );
    const group5 = screen.getByRole('button', { name: '5 台汇聚设备' });
    const group3 = screen.getByRole('button', { name: '3 台汇聚设备' });
    expect(group5.getAttribute('aria-expanded')).toBe('false');
    expect(group3.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByRole('button', { name: '汇聚1' })).toBeNull();

    fireEvent.click(group5);
    expect(group5.getAttribute('aria-expanded')).toBe('true');
    const dist1Btn = screen.getByRole('button', { name: '汇聚1' });
    fireEvent.click(dist1Btn);
    expect(onNodeClick).toHaveBeenCalledWith(dists[0]);
  });

  it('clears linkTooltip on scroll, resize, layout shift, filter/prop change, Escape, and cleans up on unmount', () => {
    const core = device('core-1', 'core', '核心一');
    const dist = device('dist-1', 'distribution', '汇聚一');
    const acc1 = device('acc-1', 'access', '接入一');
    const acc2 = device('acc-2', 'access', '接入二');
    const devices = [core, dist, acc1, acc2];
    const links = [
      physicalLink(dist.id, core.id),
      physicalLink(acc1.id, dist.id),
      physicalLink(acc2.id, dist.id),
    ];

    const addSpy = vi.spyOn(window, 'addEventListener');
    const removeSpy = vi.spyOn(window, 'removeEventListener');

    const { container, rerender, unmount } = render(
      <TopologyUplinkGroups devices={devices} links={links} language="zh" onNodeClick={vi.fn()} />,
    );

    const svg = container.querySelector('svg.topology-uplink-wires') as SVGSVGElement;
    vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
      x: 0, y: 0, left: 0, top: 0, right: 1000, bottom: 500, width: 1000, height: 500, toJSON: () => ({}),
    });

    const hoverFirstWire = () => {
      const hit = container.querySelector('.topology-uplink-wire-hit')!;
      fireEvent.pointerEnter(hit, { clientX: 220, clientY: 160 });
      expect(screen.getByRole('tooltip')).toBeTruthy();
    };

    // 1. Canvas scroll clears tooltip
    hoverFirstWire();
    const canvas = screen.getByRole('region', { name: '上联分组拓扑画布' });
    fireEvent.scroll(canvas);
    expect(screen.queryByRole('tooltip')).toBeNull();

    // 2. Window resize clears tooltip
    hoverFirstWire();
    fireEvent.resize(window);
    expect(screen.queryByRole('tooltip')).toBeNull();

    // 3. Layout shift (expanding access group) clears tooltip
    hoverFirstWire();
    fireEvent.click(screen.getByRole('button', { name: '2 台接入设备' }));
    expect(screen.queryByRole('tooltip')).toBeNull();

    // 4. Switching link color mode clears tooltip
    hoverFirstWire();
    fireEvent.change(screen.getByLabelText('链路着色'), { target: { value: 'load' } });
    expect(screen.queryByRole('tooltip')).toBeNull();

    // 5. Filter / props change clears tooltip
    hoverFirstWire();
    rerender(<TopologyUplinkGroups devices={[core, dist]} links={[physicalLink(dist.id, core.id)]} language="zh" onNodeClick={vi.fn()} />);
    expect(screen.queryByRole('tooltip')).toBeNull();

    // 6. Escape clears tooltip
    const svg2 = container.querySelector('svg.topology-uplink-wires') as SVGSVGElement;
    vi.spyOn(svg2, 'getBoundingClientRect').mockReturnValue({
      x: 0, y: 0, left: 0, top: 0, right: 1000, bottom: 500, width: 1000, height: 500, toJSON: () => ({}),
    });
    hoverFirstWire();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('tooltip')).toBeNull();

    // 7. Unmount while tooltip is open removes window listeners cleanly
    hoverFirstWire();
    const resizeAdds = addSpy.mock.calls.filter(([t]) => t === 'resize').length;
    unmount();
    const resizeRemoves = removeSpy.mock.calls.filter(([t]) => t === 'resize').length;
    expect(resizeRemoves).toBe(resizeAdds);

    addSpy.mockRestore();
    removeSpy.mockRestore();
  });

  it('closes the desktop detail drawer when Escape is pressed', () => {
    const core = device('core-1', 'core', '核心一');
    const onCloseDetail = vi.fn();
    render(
      <TopologyUplinkGroups
        devices={[core]}
        links={[]}
        language="en"
        selectedNodeId="core-1"
        onNodeClick={vi.fn()}
        onCloseDetail={onCloseDetail}
      />,
    );
    expect(screen.getByRole('complementary', { name: 'Device details' })).toBeTruthy();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onCloseDetail).toHaveBeenCalledTimes(1);
  });

  it('triggers onDeviceContextMenu on right-click and keyboard (ContextMenu / Shift+F10) on device cards and expanded group members', () => {
    const core = device('core-1', 'core', '核心一');
    const acc1 = device('acc-1', 'access', '接入一');
    const acc2 = device('acc-2', 'access', '接入二');
    const onDeviceContextMenu = vi.fn();

    render(
      <TopologyUplinkGroups
        devices={[core, acc1, acc2]}
        links={[physicalLink(acc1.id, core.id), physicalLink(acc2.id, core.id)]}
        language="zh"
        onNodeClick={vi.fn()}
        onDeviceContextMenu={onDeviceContextMenu}
      />,
    );

    const coreBtn = screen.getByRole('button', { name: '核心一' });
    expect(coreBtn.getAttribute('aria-haspopup')).toBe('menu');

    // Right-click triggers menu with pointer coordinates
    fireEvent.contextMenu(coreBtn, { clientX: 320, clientY: 180 });
    expect(onDeviceContextMenu).toHaveBeenNthCalledWith(1, core, { x: 320, y: 180 });

    // Keyboard ContextMenu key triggers menu anchored to element rect
    vi.spyOn(coreBtn, 'getBoundingClientRect').mockReturnValue({
      x: 100, y: 50, left: 100, top: 50, right: 240, bottom: 92, width: 140, height: 42, toJSON: () => ({}),
    });
    fireEvent.keyDown(coreBtn, { key: 'ContextMenu' });
    expect(onDeviceContextMenu).toHaveBeenNthCalledWith(2, core, { x: 170, y: 92 });

    // Expand access group and trigger Shift+F10 on member row
    fireEvent.click(screen.getByRole('button', { name: '2 台接入设备' }));
    const acc1Btn = screen.getByRole('button', { name: '接入一' });
    vi.spyOn(acc1Btn, 'getBoundingClientRect').mockReturnValue({
      x: 40, y: 200, left: 40, top: 200, right: 180, bottom: 236, width: 140, height: 36, toJSON: () => ({}),
    });
    fireEvent.keyDown(acc1Btn, { key: 'F10', shiftKey: true });
    expect(onDeviceContextMenu).toHaveBeenNthCalledWith(3, acc1, { x: 110, y: 236 });
  });
});

