import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import GrafanaDashboardPage, {
  buildGrafanaDashboardUrl,
  DEFAULT_GRAFANA_REFRESH_RATE,
  GRAFANA_DASHBOARDS,
  GRAFANA_DASHBOARD_CATEGORIES,
  normalizeOutboundDashboardVariables,
} from './GrafanaDashboardPage';

beforeEach(() => {
  window.history.replaceState({}, '', '/monitor/dashboards?dashboard=nexora-windows-metrics');
  localStorage.setItem('netops_token', 'grafana-page-category-test');
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    headers: { get: () => 'application/json' },
    json: async () => ({ database: 'ok' }),
  } as unknown as Response));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  window.history.replaceState({}, '', '/');
});

describe('Grafana dashboard refresh default', () => {
  it('defaults embedded dashboards to one minute', () => {
    expect(DEFAULT_GRAFANA_REFRESH_RATE).toBe('1m');
    const url = buildGrafanaDashboardUrl({
      selectedDashboard: 'nexora-network-overview',
      theme: 'light',
      timeRangeOverride: null,
      refreshRate: DEFAULT_GRAFANA_REFRESH_RATE,
    });
    expect(new URLSearchParams(url.split('?')[1].replace('&kiosk', '')).get('refresh')).toBe('1m');
  });

  it('omits the Grafana refresh parameter when automatic refresh is off', () => {
    const url = buildGrafanaDashboardUrl({
      selectedDashboard: 'nexora-network-device',
      theme: 'dark',
      timeRangeOverride: '24h',
      refreshRate: 'off',
      assetId: 'asset-1',
    });
    const params = new URLSearchParams(url.split('?')[1].replace('&kiosk', ''));

    expect(params.has('refresh')).toBe(false);
    expect(params.get('from')).toBe('now-24h');
    expect(params.get('var-asset_id')).toBe('asset-1');
  });

  it('uses explicit prompts instead of restoring remembered device and interface filters', () => {
    const url = buildGrafanaDashboardUrl({
      selectedDashboard: 'nexora-network-outbound',
      theme: 'light',
      timeRangeOverride: null,
      refreshRate: '1m',
    });
    const params = new URLSearchParams(url.split('?')[1].replace('&kiosk', ''));

    expect(params.get('var-device')).toBe('请选择设备');
    expect(params.get('var-interface')).toBe('请选择接口');
    expect(params.get('var-interface_role')).toBe('$__all');
  });

  it('removes placeholder values when a real device or interface is selected', () => {
    expect(normalizeOutboundDashboardVariables({
      device: ['请选择设备', 's6850_18'],
      interface: ['请选择接口', 'Bridge-Aggregation2'],
    })).toMatchObject({
      device: ['s6850_18'],
      interface: ['Bridge-Aggregation2'],
    });
  });

  it('preserves selected outbound filters when the parent dashboard controls reload Grafana', () => {
    const url = buildGrafanaDashboardUrl({
      selectedDashboard: 'nexora-network-outbound',
      theme: 'dark',
      timeRangeOverride: '24h',
      refreshRate: 'off',
      outboundVariables: {
        site: ['WH-DC-01'],
        vendor: ['$__all'],
        role: ['$__all'],
        device: ['s6850_18'],
        interface_role: ['$__all'],
        interface: ['Bridge-Aggregation2'],
      },
    });
    const params = new URLSearchParams(url.split('?')[1].replace('&kiosk', ''));

    expect(params.get('var-site')).toBe('WH-DC-01');
    expect(params.get('var-device')).toBe('s6850_18');
    expect(params.get('var-interface')).toBe('Bridge-Aggregation2');
  });
});

describe('Grafana dashboard categories', () => {
  it('groups every top-level dashboard once and leaves interface detail out', () => {
    const groupedUids = GRAFANA_DASHBOARD_CATEGORIES.flatMap(category => category.dashboardUids);

    expect(GRAFANA_DASHBOARD_CATEGORIES.map(category => [category.labelZh, category.labelEn])).toEqual([
      ['网络', 'Network'],
      ['链路质量', 'Link Quality'],
      ['主机', 'Hosts'],
      ['平台健康', 'Platform Health'],
      ['实时遥测', 'Real-time Telemetry'],
    ]);
    expect(groupedUids).toHaveLength(GRAFANA_DASHBOARDS.length);
    expect(new Set(groupedUids).size).toBe(GRAFANA_DASHBOARDS.length);
    expect([...groupedUids].sort()).toEqual(GRAFANA_DASHBOARDS.map(dashboard => dashboard.uid).sort());
    expect(groupedUids).not.toContain('nexora-interface-detail');
  });

  it('opens the URL-selected dashboard and supports accessible category and dashboard selection', async () => {
    render(
      <MemoryRouter>
        <GrafanaDashboardPage language="en" />
      </MemoryRouter>,
    );

    const tablist = await screen.findByRole('tablist', { name: 'Dashboard categories' });
    expect(tablist).toBeTruthy();
    const hostsTab = screen.getByRole('tab', { name: 'Hosts' });
    const dashboardSelect = screen.getByRole('combobox', { name: 'Select dashboard' }) as HTMLSelectElement;
    expect(hostsTab.getAttribute('aria-selected')).toBe('true');
    expect(dashboardSelect.value).toBe('nexora-windows-metrics');
    expect(screen.getByTitle('Grafana monitoring dashboard').getAttribute('src')).toContain('nexora-windows-metrics');

    fireEvent.keyDown(hostsTab, { key: 'ArrowRight' });
    expect(screen.getByRole('tab', { name: 'Platform Health' }).getAttribute('aria-selected')).toBe('true');
    expect(dashboardSelect.value).toBe('nexora-monitoring-health');

    fireEvent.click(screen.getByRole('tab', { name: 'Link Quality' }));
    fireEvent.change(dashboardSelect, { target: { value: 'nexora-outbound-probe-quality' } });
    expect(dashboardSelect.value).toBe('nexora-outbound-probe-quality');
    expect(screen.getByTitle('Grafana monitoring dashboard').getAttribute('src')).toContain('nexora-outbound-probe-quality');
    expect(screen.getByRole('link', { name: 'Open in New Tab' }).getAttribute('href')).toContain('nexora-outbound-probe-quality');
  });
});
