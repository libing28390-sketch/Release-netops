import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import ModuleSubNav from './ModuleSubNav';

vi.mock('../hooks/useSystem', () => ({ useSystem: () => ({ systemInfo: { version: 'test' } }) }));

function CurrentRoute() {
  const location = useLocation();
  return <output data-testid="route">{location.pathname}{location.search}</output>;
}

afterEach(cleanup);

function setup() {
  render(<MemoryRouter initialEntries={['/ipam/prefixes?prefix_id=prefix-example']}> <ModuleSubNav language="zh" userRole="Administrator" /> <CurrentRoute /> </MemoryRouter>);
  return within(screen.getByRole('navigation'));
}

describe('IPAM module navigation', () => {
  it('keeps daily IPAM tasks visible and advanced configuration collapsed', () => {
    const nav = setup();
    const workspace = nav.getByRole('button', { name: '地址空间' });
    const advanced = nav.getByRole('button', { name: '高级配置' });
    expect(workspace.getAttribute('aria-expanded')).toBe('true');
    expect(advanced.getAttribute('aria-expanded')).toBe('false');
    expect(nav.queryByRole('button', { name: 'VIP 虚地址' })).toBeNull();
    fireEvent.click(advanced);
    fireEvent.click(nav.getByRole('button', { name: '地址池' }));
    expect(screen.getByTestId('route').textContent).toBe('/ipam/pools?prefix_id=prefix-example');
    expect(nav.getByRole('button', { name: 'DHCP 租约' })).toBeTruthy();
    fireEvent.click(workspace);
    expect(nav.getByRole('button', { name: 'VIP 虚地址' })).toBeTruthy();
    expect(nav.queryByRole('button', { name: 'IP 地址' })).toBeNull();
    fireEvent.click(nav.getByRole('button', { name: '异常治理' }));
    expect(screen.getByTestId('route').textContent).toBe('/ipam/reconciliation');
    fireEvent.click(nav.getByRole('button', { name: '容量分析' }));
    expect(screen.getByTestId('route').textContent).toBe('/ipam/utilization');
  });
  it('opens advanced configuration for a direct VIP link', () => {
    render(<MemoryRouter initialEntries={['/ipam/vips']}><ModuleSubNav language="zh" userRole="Administrator" /></MemoryRouter>);
    expect(screen.getByRole('button', { name: 'VIP 虚地址' })).toBeTruthy();
  });
  it('shows Copilot to a Viewer only when the dedicated account grant is enabled', () => {
    const { unmount } = render(
      <MemoryRouter initialEntries={['/ai/copilot']}> <ModuleSubNav language="zh" userRole="Viewer" currentUser={{ role: 'Viewer', ai_copilot_enabled: true }} /> </MemoryRouter>,
    );
    expect(screen.getByRole('button', { name: 'Copilot 对话' })).toBeTruthy();
    unmount();
    render(
      <MemoryRouter initialEntries={['/ai/copilot']}> <ModuleSubNav language="zh" userRole="Viewer" currentUser={{ role: 'Viewer', ai_copilot_enabled: false }} /> </MemoryRouter>,
    );
    expect(screen.queryByRole('button', { name: 'Copilot 对话' })).toBeNull();
  });
  it('moves IP addresses into the workspace while preserving prefix context', () => {
    const nav = setup();
    const workspace = nav.getByRole('button', { name: '地址空间' });
    const region = document.getElementById(workspace.getAttribute('aria-controls')!);
    expect(region).toBeTruthy();
    fireEvent.click(within(region!).getByRole('button', { name: 'IP 地址' }));
    expect(screen.getByTestId('route').textContent).toBe('/ipam/ips?prefix_id=prefix-example');
    expect(workspace.getAttribute('aria-expanded')).toBe('true');
    expect(nav.getByRole('button', { name: '网段规划' })).toBeTruthy();
  });
  it('groups endpoint discovery and location separately from the address space', () => {
    const nav = setup();
    const tools = nav.getByRole('button', { name: '终端与定位' });
    const region = within(document.getElementById(tools.getAttribute('aria-controls')!)!);
    const endpoints = region.getByRole('button', { name: '发现终端' });
    expect(region.getByRole('button', { name: 'IP 定位' })).toBeTruthy();
    expect(region.queryByRole('button', { name: 'IP 地址' })).toBeNull();
    fireEvent.click(endpoints);
    expect(screen.getByTestId('route').textContent).toBe('/ipam/endpoints');
  });
  it('highlights only the matching monitoring report child on sibling report routes', () => {
    render(<MemoryRouter initialEntries={['/monitor/reports/devices']}><ModuleSubNav language="zh" userRole="Administrator" /></MemoryRouter>);
    const nav = within(screen.getByRole('navigation'));
    const interfacesBtn = nav.getByRole('button', { name: '全网接口流量与利用率' });
    const devicesBtn = nav.getByRole('button', { name: '网络设备运行与资源' });
    expect(devicesBtn.style.fontWeight).toBe('600');
    expect(interfacesBtn.style.fontWeight).toBe('400');
  });
  it('allows dragging the right edge separator to resize and persists width', () => {
    localStorage.removeItem('nexora_module_nav_width');
    const { container } = render(<MemoryRouter initialEntries={['/monitor/reports/devices']}><ModuleSubNav language="zh" userRole="Administrator" /></MemoryRouter>);
    const aside = container.querySelector('aside') as HTMLElement;
    const handle = screen.getByRole('separator');
    expect(aside.style.width).toBe('224px');
    fireEvent.mouseDown(handle, { clientX: 224 });
    fireEvent.mouseMove(window, { clientX: 284 });
    fireEvent.mouseUp(window);
    expect(aside.style.width).toBe('284px');
    expect(localStorage.getItem('nexora_module_nav_width')).toBe('284');
    fireEvent.doubleClick(handle);
    expect(aside.style.width).toBe('224px');
  });
});

describe('Mobile drawer navigation (<768px)', () => {
  it('renders an overlay drawer with close button and version footer instead of the 48px rail', () => {
    const onClose = vi.fn();
    const prevWidth = window.innerWidth;
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 375 });
    try {
      const { container } = render(
        <MemoryRouter initialEntries={['/ipam/prefixes?prefix_id=prefix-example']}>
          <ModuleSubNav language="zh" userRole="Administrator" isMobile onClose={onClose} />
          <CurrentRoute />
        </MemoryRouter>,
      );
      const aside = container.querySelector('aside') as HTMLElement;
      expect(aside.getAttribute('role')).toBe('dialog');
      expect(aside.getAttribute('aria-modal')).toBe('true');
      expect(aside.className).toContain('fixed');
      expect(aside.className).toContain('w-[min(85vw,300px)]');
      expect(aside.style.width).not.toBe('48px');
      expect(screen.queryByRole('separator')).toBeNull();
      expect(screen.getByRole('button', { name: '关闭导航' })).toBeTruthy();
      expect(aside.textContent).toContain('vtest');
      expect(aside.querySelector('[class*="calc(0.75rem+var(--safe-bottom))"]')).toBeTruthy();
      const backdrop = screen.getByTestId('mobile-nav-backdrop');
      expect(backdrop).toBeTruthy();
      expect(backdrop.className).toContain('z-[45]');
    } finally {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: prevWidth });
    }
  });

  it('supports nested submenu expansion and auto-closes only on leaf route click', () => {
    const onClose = vi.fn();
    render(
      <MemoryRouter initialEntries={['/ipam/prefixes?prefix_id=prefix-example']}>
        <ModuleSubNav language="zh" userRole="Administrator" isMobile onClose={onClose} />
        <CurrentRoute />
      </MemoryRouter>,
    );
    const nav = within(screen.getByRole('navigation'));
    const advanced = nav.getByRole('button', { name: '高级配置' });
    fireEvent.click(advanced);
    expect(advanced.getAttribute('aria-expanded')).toBe('true');
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.click(nav.getByRole('button', { name: '地址池' }));
    expect(screen.getByTestId('route').textContent).toBe('/ipam/pools?prefix_id=prefix-example');
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('calls onClose on backdrop click, Escape key, and header close button', () => {
    const onClose = vi.fn();
    render(
      <MemoryRouter initialEntries={['/ipam/prefixes']}>
        <ModuleSubNav language="zh" userRole="Administrator" isMobile onClose={onClose} />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('mobile-nav-backdrop'));
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: '关闭导航' }));
    expect(onClose).toHaveBeenCalledTimes(3);
  });
});

