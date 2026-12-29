import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import IPAddressTab from './IPAddressTab';
import DiscoveredEndpointsTab from './DiscoveredEndpointsTab';
import IPReconciliationTab from './IPReconciliationTab';
import IPPoolTab from './IPPoolTab';
import DHCPLeaseTab from './DHCPLeaseTab';
import VIPManagementTab from './VIPManagementTab';
import IPAMNativeModelsTab from './IPAMNativeModelsTab';

const mockMatchMedia = (matches: boolean) => {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: query.includes('767px') ? matches : false,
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

const jsonResponse = (body: unknown) =>
  Promise.resolve({
    ok: true,
    status: 200,
    json: async () => body,
    headers: new Headers({ 'content-type': 'application/json' }),
  } as Response);

describe('IPAM mobile card views (<768px)', () => {
  beforeEach(() => {
    localStorage.setItem('netops_token', 'test-token');
    mockMatchMedia(true);
  });

  afterEach(() => {
    cleanup();
    localStorage.removeItem('netops_token');
    vi.unstubAllGlobals();
    mockMatchMedia(false);
  });

  it('renders IPAddressTab as mobile cards instead of table on <768px', async () => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/ipam/addresses')) {
        return jsonResponse({
          items: [{
            id: 'ip-1', revision: 1, subnet_id: 'sub-1', address: '10.1.1.10',
            hostname: 'app-01', device_id: '', interface_name: 'Eth0', mac_address: 'aa:bb:cc:dd:ee:01',
            device_type: 'server', status: 'active', description: '', last_seen: '', created_at: '', updated_at: '',
            subnet_prefix: '10.1.1.0/24', site_name: 'DC1',
          }],
          total: 1, page: 1, page_size: 20, total_pages: 1, has_more: false,
          summary: { total: 1, active_count: 1, reserved_count: 0, deprecated_count: 0, vlan_count: 0, gateways: 0, virtual_gateways: 0, prefixes: 1, manual: 1, interface_observed: 0, discovered: 0 },
        });
      }
      if (url.includes('/api/ipam/subnets')) {
        return jsonResponse({ items: [{ id: 'sub-1', prefix: '10.1.1.0/24', name: 'App' }] });
      }
      if (url.includes('/api/ipam/sites')) return jsonResponse({ items: [] });
      if (url.includes('/api/ipam/departments')) return jsonResponse({ items: [] });
      return jsonResponse({ items: [] });
    }));

    const { container } = render(
      <MemoryRouter initialEntries={['/ipam/ips']}>
        <IPAddressTab language="en" t={(k) => k} />
      </MemoryRouter>,
    );

    expect(await screen.findByText('10.1.1.10')).toBeTruthy();
    expect(container.querySelectorAll('article').length).toBe(1);
    expect(container.querySelector('table')).toBeNull();
  });

  it('renders DiscoveredEndpointsTab as mobile cards on <768px', async () => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/ipam/endpoints')) {
        return jsonResponse({
          items: [{
            id: 'ep-1', ip: '10.2.2.20', mac: 'aa:bb:cc:dd:ee:02',
            endpoint_class: 'access_host', observation_source: 'arp', source_type: 'arp',
            registration_status: 'unregistered', scope_status: 'resolved', site_name: 'DC2',
            switch_port: 'GE1/0/5', observed_at: '2026-12-01T10:00:00Z',
          }],
          total: 1, page: 1, page_size: 20, total_pages: 1,
        });
      }
      return jsonResponse({ items: [] });
    }));

    const { container } = render(
      <MemoryRouter initialEntries={['/ipam/endpoints']}>
        <DiscoveredEndpointsTab language="en" t={(k) => k} />
      </MemoryRouter>,
    );

    expect(await screen.findByText('10.2.2.20')).toBeTruthy();
    expect(container.querySelectorAll('article').length).toBe(1);
    expect(container.querySelector('table')).toBeNull();
  });

  it('renders IPReconciliationTab as mobile cards on <768px', async () => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/ipam/reconciliation')) {
        return jsonResponse({
          summary: { undocumented_count: 1, ipam_address_record_count: 5, active_endpoint_count: 6 },
          undocumented_endpoints: [{
            observation_id: 'obs-1', ip: '10.3.3.30', mac: 'aa:bb:cc:dd:ee:03',
            site_name: 'DC3', vrf_name: 'Global', source_device_name: 'SW-01',
            interface_name: 'GE0/1', subnet_prefix: '10.3.3.0/24', observed_at: '2026-12-01T10:00:00Z',
            scope_status: 'resolved', evidence_status: 'recent',
          }],
          total: 1, page: 1, page_size: 20, total_pages: 1,
        });
      }
      return jsonResponse({ items: [] });
    }));

    const { container } = render(
      <MemoryRouter initialEntries={['/ipam/reconciliation']}>
        <IPReconciliationTab language="en" t={(k) => k} />
      </MemoryRouter>,
    );

    expect(await screen.findByText('10.3.3.30')).toBeTruthy();
    expect(container.querySelectorAll('article').length).toBe(1);
    expect(container.querySelector('table')).toBeNull();
  });

  it('renders IPPoolTab as mobile cards on <768px', async () => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/ipam/pools')) {
        return jsonResponse({
          items: [{
            id: 'pool-1', revision: 1, name: 'Office Pool', prefix_id: 'sub-1', prefix: '10.4.0.0/24',
            prefix_name: 'Office', start_ip: '10.4.0.10', end_ip: '10.4.0.50', description: '',
            status: 'active', management_mode: 'local_static', allocation_allowed: true,
            mark_populated: false, mark_utilized: false, tenant_id: 't1', tenant_name: null,
            total_ips: 41, used_ips: 10, utilization: 24,
          }],
          total: 1, page: 1, page_size: 10, total_pages: 1,
        });
      }
      return jsonResponse({ items: [] });
    }));

    const { container } = render(
      <MemoryRouter initialEntries={['/ipam/pools']}>
        <IPPoolTab language="en" t={(k) => k} />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Office Pool')).toBeTruthy();
    expect(container.querySelectorAll('article').length).toBe(1);
    expect(container.querySelector('table')).toBeNull();
  });

  it('renders DHCPLeaseTab as mobile cards on <768px', async () => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/ipam/leases')) {
        return jsonResponse({
          items: [{
            id: 'lease-1', revision: 1, address: '10.5.0.21', mac_address: 'aa:bb:cc:dd:ee:05',
            hostname: 'pc-01', dhcp_server: 'dhcp-1', lease_state: 'active',
            lease_start: '2026-12-01', lease_end: '2026-12-08',
            scope_pending: false, address_space_id: 'sp-1', address_space_name: 'Global',
            created_at: '', updated_at: '',
          }],
          total: 1, page: 1, page_size: 10, total_pages: 1,
        });
      }
      return jsonResponse({ items: [] });
    }));

    const { container } = render(
      <MemoryRouter initialEntries={['/ipam/dhcp']}>
        <DHCPLeaseTab language="en" t={(k) => k} />
      </MemoryRouter>,
    );

    expect(await screen.findByText('10.5.0.21')).toBeTruthy();
    expect(container.querySelectorAll('article').length).toBe(1);
    expect(container.querySelector('table')).toBeNull();
  });

  it('renders VIPManagementTab as mobile cards on <768px', async () => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/ipam/vips')) {
        return jsonResponse({
          items: [{
            id: 'vip-1', revision: 1, address: '10.6.0.100', vip_type: 'VRRP',
            device_id: 'd1', device_name: 'FW-A', backup_device_id: 'd2', backup_device_name: 'FW-B',
            interface_name: 'Vlan100', description: 'Edge VIP', real_servers: '10.6.0.11', status: 'active',
            prefix_id: 'sub-6', prefix_cidr: '10.6.0.0/24', address_space_id: 'sp-1', address_space_name: 'Global',
            scope_pending: false, tenant_name: null,
          }],
          total: 1, page: 1, page_size: 10, total_pages: 1,
        });
      }
      return jsonResponse({ items: [] });
    }));

    const { container } = render(
      <MemoryRouter initialEntries={['/ipam/vips']}>
        <VIPManagementTab language="en" t={(k) => k} />
      </MemoryRouter>,
    );

    expect(await screen.findByText('10.6.0.100')).toBeTruthy();
    expect(container.querySelectorAll('article').length).toBe(1);
    expect(container.querySelector('table')).toBeNull();
  });

  it('renders IPAMNativeModelsTab VLAN groups as mobile cards on <768px', async () => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/ipam/vlan-groups')) {
        return jsonResponse({
          items: [{
            id: 'vg-1', name: 'DC1-Prod', scope_type: '', scope_id: '', min_vid: 100, max_vid: 200,
            description: 'Prod range', vlan_count: 12,
          }],
        });
      }
      return jsonResponse({ items: [] });
    }));

    const { container } = render(
      <MemoryRouter initialEntries={['/ipam/resources']}>
        <IPAMNativeModelsTab language="en" />
      </MemoryRouter>,
    );

    expect(await screen.findByText('DC1-Prod')).toBeTruthy();
    expect(container.querySelectorAll('article').length).toBe(1);
    expect(container.querySelector('table')).toBeNull();
  });
});
