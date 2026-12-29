import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import CmdbManagementTab, { calculatePageCount } from './CmdbManagementTab';
import { jsonResponse, stubFetchRoutes } from '../test/http';

const ok = (data: unknown = [], status = 200) => jsonResponse({ success: true, data }, status);
const pagedResponse = (items: unknown[], total: number, page: number, pageSize = 10) => ok({
  items, total, page, page_size: pageSize, total_pages: Math.max(1, Math.ceil(total / pageSize)),
});
const detailsResponse = (portRows: unknown[], extra: Record<string, unknown> = {}) => jsonResponse({
  success: true, data: { port_detail_rows: portRows, endpoint_details: [], meta: extra }, message: '',
});
const vlanRow = (id: string, vlanId: number, name: string) => ({
  id, vlan_id: vlanId, name, site_id: 'site-a', site_name: 'Site A', status: 'active',
  prefixes: '', gateway: '', port_count: 0, device_count: 0,
});
const renderCmdb = (cmdbPage?: 'vlans' | 'interfaces' | 'vlan-business', role = 'Administrator', extra?: React.ReactNode) => render(
  <MemoryRouter>
    <CmdbManagementTab language="en" {...(cmdbPage ? { cmdbPage } : {})} currentUser={{ role }} />
    {extra}
  </MemoryRouter>,
);
const resetFetch = () => stubFetchRoutes(() => ok([]));

describe('CMDB import dialog interaction', () => {
  beforeEach(() => { resetFetch(); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('exposes the credential import dialog and closes it with Escape', async () => {
    renderCmdb();
    const uploadButton = within(await screen.findByRole('group', { name: 'Credential import and export' })).getByRole('button', { name: 'Import' });
    expect(uploadButton.title).toBe('Upload credentials');
    const file = new File(['not a valid workbook'], 'credentials.csv', { type: 'text/csv' });
    Object.defineProperty(file, 'arrayBuffer', { value: async () => new ArrayBuffer(0) });
    const fileInput = document.querySelector<HTMLInputElement>('input[type="file"]');
    if (!fileInput) throw new Error('Missing credential file input');
    const chooseFile = vi.fn();
    fileInput.addEventListener('click', chooseFile);
    fireEvent.click(uploadButton);
    expect(chooseFile).toHaveBeenCalledTimes(1);
    fireEvent.change(fileInput, { target: { files: [file] } });
    const dialog = await screen.findByRole('dialog', { name: 'Upload Credentials' });
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    await within(dialog).findByText(/validation issue\(s\) found/);
    expect(within(dialog).getByRole('button', { name: 'Confirm import' }).hasAttribute('disabled')).toBe(true);
    screen.getByRole('button', { name: 'Cancel' }).focus();
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Upload Credentials' })).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(uploadButton));
  });

  it('shows SNMP bindings as collection credentials without SSH binding actions', async () => {
    const credential = {
      id: 'cred-snmp', credential_name: 'snmp-ro', credential_type: 'snmpv2', username: '',
      account_role: 'snmp', account_role_label: 'SNMP 采集', device_count: 1,
      devices: [{ id: 'device-ac11', hostname: 'AC_11', ip_address: '192.0.2.11', binding_role: 'snmp' }],
      devices_truncated: false, enable_password_supported: false,
    };
    stubFetchRoutes((url) => (url.endsWith('/api/credentials') ? ok([credential]) : ok([])));
    const CurrentPath = () => <output>{useLocation().pathname}</output>;
    renderCmdb(undefined, 'Administrator', <CurrentPath />);
    const row = within(await screen.findByRole('row', { name: /snmp-ro/ }));
    expect(row.getByText('SNMP Collection')).toBeTruthy();
    expect(row.queryByText('SNMP v2c Community')).toBeNull();
    for (const label of ['SNMP', 'Normal', 'Priv']) expect(screen.queryByRole('button', { name: label })).toBeNull();
    fireEvent.click(row.getByRole('button', { name: '1 device' }));
    const popover = await screen.findByRole('region', { name: 'Associated devices' });
    const device = within(popover).getByRole('button', { name: 'AC_11' });
    expect(device.title).toBe('AC_11 (SNMP)');
    fireEvent.click(device);
    expect(await screen.findByText('/assets/network-devices')).toBeTruthy();
    expect(screen.queryByRole('dialog', { name: 'Manage device credential binding' })).toBeNull();
  });

  it('localizes credential type options and switches merged CMDB sub-tabs', async () => {
    renderCmdb();
    fireEvent.click(await screen.findByRole('button', { name: 'New Credential' }));
    const dialog = await screen.findByRole('dialog', { name: /New/ });
    const typeSelect = within(dialog).getByDisplayValue('SSH Password') as HTMLSelectElement;
    expect(Array.from(typeSelect.options).map(o => o.textContent)).toEqual([
      'SSH Password', 'SSH Key', 'SNMP v2c', 'SNMP v3', 'API Token',
    ]);
    cleanup();

    renderCmdb('vlans');
    expect(await screen.findByRole('tab', { name: 'VLANs' })).toBeTruthy();
    expect(screen.getByRole('tab', { name: 'Business Bindings' })).toBeTruthy();
    expect(screen.queryByText('Asset Hierarchy')).toBeNull();
    fireEvent.click(screen.getByRole('tab', { name: 'Business Bindings' }));
    expect(screen.getByRole('tab', { name: 'Business Bindings' }).getAttribute('aria-selected')).toBe('true');
    cleanup();

    renderCmdb('interfaces');
    expect(await screen.findByRole('tab', { name: 'Interfaces' })).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: 'VRFs' }));
    expect(screen.getByRole('tab', { name: 'VRFs' }).getAttribute('aria-selected')).toBe('true');
  });

  it('opens a searchable server-paginated modal when a credential has more than 10 bound devices', async () => {
    const devicePageRequests: URL[] = [];
    const credential = {
      id: 'cred-large', credential_name: 'campus-ssh', credential_type: 'ssh_password', username: 'ops',
      account_role: 'normal', device_count: 1000, devices_truncated: true,
      devices: Array.from({ length: 5 }, (_, i) => ({ id: `dev-${i}`, hostname: `sw-${i}`, ip_address: `10.0.0.${i + 1}`, binding_role: 'normal' })),
    };
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/credentials') return ok([credential]);
      if (parsed.pathname === '/api/credentials/cred-large/devices') {
        devicePageRequests.push(parsed);
        const q = parsed.searchParams.get('q') || '';
        const items = q
          ? [{ id: 'dev-999', hostname: 'core-999', ip_address: '10.0.9.99', binding_role: 'normal' }]
          : [{ id: 'dev-0', hostname: 'sw-000', ip_address: '10.0.0.1', binding_role: 'normal' }];
        return pagedResponse(items, q ? 1 : 1000, Number(parsed.searchParams.get('page') || 1), 20);
      }
      return ok([]);
    });
    renderCmdb();
    fireEvent.click(await screen.findByRole('button', { name: '1000 devices' }));
    const dialog = await screen.findByRole('dialog', { name: 'campus-ssh · Associated Devices' });
    expect(await within(dialog).findByText('sw-000')).toBeTruthy();
    expect(devicePageRequests[0].searchParams.get('page_size')).toBe('20');
    fireEvent.change(within(dialog).getByRole('searchbox', { name: 'Search associated devices' }), { target: { value: 'core-999' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Search' }));
    expect(await within(dialog).findByText('core-999')).toBeTruthy();
    expect(devicePageRequests[1].searchParams.get('q')).toBe('core-999');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Manage' }));
    expect(await screen.findByRole('dialog', { name: 'Manage device credential binding' })).toBeTruthy();
  });
});

describe('CMDB server-side pagination', () => {
  beforeEach(() => { resetFetch(); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('calculates page count from the server total, not the current page rows', () => {
    expect(calculatePageCount(25, 10)).toBe(3);
    expect(calculatePageCount(0, 10)).toBe(1);
    expect(calculatePageCount(25, 0)).toBe(1);
  });

  it('keeps VLAN page 2 selected and submits search only when requested', async () => {
    const vlanRequests: URL[] = [];
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname !== '/api/cmdb/vlans') return ok([]);
      vlanRequests.push(parsed);
      const page = Number(parsed.searchParams.get('page') || 1);
      const query = parsed.searchParams.get('q') || '';
      const row = query ? vlanRow('vlan-search', 42, 'VLAN search result') : vlanRow(`vlan-page-${page}`, page * 10, `VLAN page ${page}`);
      return pagedResponse([row], query ? 1 : 25, page, Number(parsed.searchParams.get('page_size') || 10));
    });
    renderCmdb('vlans');
    expect(await screen.findByText('VLAN page 1')).toBeTruthy();
    expect(vlanRequests).toHaveLength(1);
    expect(vlanRequests[0].searchParams.get('page_size')).toBe('10');
    fireEvent.click(screen.getByTitle('Next page'));
    expect(await screen.findByText('VLAN page 2')).toBeTruthy();
    await waitFor(() => expect(screen.getByRole('spinbutton', { name: 'Current page' })).toHaveProperty('value', '2'));
    expect(vlanRequests.map(url => url.searchParams.get('page'))).toEqual(['1', '2']);
    fireEvent.change(screen.getByRole('textbox', { name: 'Search VLAN ID or name' }), { target: { value: '42' } });
    expect(vlanRequests).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByText('VLAN search result')).toBeTruthy();
    await waitFor(() => expect(vlanRequests).toHaveLength(3));
    expect(vlanRequests[2].searchParams.get('q')).toBe('42');
    expect(vlanRequests[2].searchParams.get('page')).toBe('1');
    fireEvent.click(screen.getByRole('button', { name: 'Refresh VLAN list' }));
    await waitFor(() => expect(vlanRequests).toHaveLength(4));
    expect(vlanRequests[3].searchParams.get('q')).toBe('42');
    expect(vlanRequests[3].searchParams.get('page')).toBe('1');
  });

  it('keeps interface server pages intact without applying client-side slicing', async () => {
    const interfaceRequests: URL[] = [];
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname !== '/api/cmdb/interfaces') return ok([]);
      interfaceRequests.push(parsed);
      const page = Number(parsed.searchParams.get('page') || 1);
      return pagedResponse([{
        id: `interface-${page}`, device_hostname: 'router-a', device_ip: '192.0.2.10',
        interface_name: `Ethernet1/0/${page}`, interface_ip: `192.0.2.${page}/24`, oper_status: 'up', admin_status: 'up',
      }], 25, page);
    });
    renderCmdb('interfaces', 'Viewer');
    expect(await screen.findByText('Ethernet1/0/1')).toBeTruthy();
    fireEvent.click(screen.getByTitle('Next page'));
    expect(await screen.findByText('Ethernet1/0/2')).toBeTruthy();
    await waitFor(() => expect(screen.getByRole('spinbutton', { name: 'Current page' })).toHaveProperty('value', '2'));
    expect(interfaceRequests.map(url => url.searchParams.get('page'))).toEqual(['1', '2']);
    expect(interfaceRequests.every(url => url.searchParams.get('has_ip') === 'true')).toBe(true);
  });

  it('cancels an older VLAN search without allowing it to replace the latest result', async () => {
    const vlanRequests: URL[] = [];
    let oldSearchSignal: AbortSignal | undefined;
    let resolveOldSearch: ((response: Response) => void) | undefined;
    stubFetchRoutes((_url, init, parsed) => {
      if (parsed.pathname !== '/api/cmdb/vlans') return ok([]);
      vlanRequests.push(parsed);
      const query = parsed.searchParams.get('q') || '';
      if (query === 'older') {
        oldSearchSignal = init?.signal as AbortSignal | undefined;
        return new Promise<Response>(resolve => { resolveOldSearch = resolve; });
      }
      return pagedResponse([query ? vlanRow(`vlan-${query}`, 42, `VLAN ${query} result`) : vlanRow('vlan-base', 1, 'VLAN initial result')], 1, 1);
    });
    renderCmdb('vlans');
    expect(await screen.findByText('VLAN initial result')).toBeTruthy();
    const searchInput = screen.getByRole('textbox', { name: 'Search VLAN ID or name' });
    fireEvent.change(searchInput, { target: { value: 'older' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() => expect(vlanRequests).toHaveLength(2));
    fireEvent.change(searchInput, { target: { value: 'newer' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByText('VLAN newer result')).toBeTruthy();
    expect(oldSearchSignal?.aborted).toBe(true);
    resolveOldSearch?.(pagedResponse([vlanRow('vlan-older', 41, 'VLAN older result')], 1, 1));
    await waitFor(() => expect(screen.getByText('VLAN newer result')).toBeTruthy());
    expect(screen.queryByText('VLAN older result')).toBeNull();
  });

  it('uses the vlan-business tab contract and loads VLAN choices only when its form opens', async () => {
    const bindingRequests: URL[] = [];
    const vlanRequests: URL[] = [];
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/cmdb/vlan-business-bindings') {
        bindingRequests.push(parsed);
        const page = Number(parsed.searchParams.get('page') || 1);
        return pagedResponse([{
          id: `binding-${page}`, vlan_id: page * 10, site_id: 'site-a', site_name: 'Site A',
          business_system: page === 1 ? 'Finance platform' : 'Payroll platform',
          department: 'Finance', owner: 'Operator', status: 'active',
        }], 25, page);
      }
      if (parsed.pathname === '/api/cmdb/vlans') {
        vlanRequests.push(parsed);
        return pagedResponse([vlanRow('vlan-form', 10, 'Form VLAN')], 1, 1, 100);
      }
      return ok([]);
    });
    renderCmdb('vlan-business');
    expect(await screen.findByText('Finance platform')).toBeTruthy();
    expect(bindingRequests).toHaveLength(1);
    expect(bindingRequests[0].pathname).toBe('/api/cmdb/vlan-business-bindings');
    expect(bindingRequests[0].searchParams.get('page')).toBe('1');
    expect(bindingRequests[0].searchParams.get('page_size')).toBe('10');
    expect(vlanRequests).toHaveLength(0);
    fireEvent.click(screen.getByTitle('Next page'));
    expect(await screen.findByText('Payroll platform')).toBeTruthy();
    await waitFor(() => expect(screen.getByRole('spinbutton', { name: 'Current page' })).toHaveProperty('value', '2'));
    expect(bindingRequests.map(url => url.searchParams.get('page'))).toEqual(['1', '2']);
    fireEvent.change(screen.getByRole('textbox', { name: 'Search VLAN business bindings' }), { target: { value: 'Payroll' } });
    expect(bindingRequests).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() => expect(bindingRequests).toHaveLength(3));
    expect(bindingRequests[2].searchParams.get('q')).toBe('Payroll');
    expect(bindingRequests[2].searchParams.get('page')).toBe('1');
    fireEvent.change(screen.getByRole('combobox', { name: 'Binding status' }), { target: { value: 'active' } });
    await waitFor(() => expect(bindingRequests).toHaveLength(4));
    expect(bindingRequests[3].searchParams.get('q')).toBe('Payroll');
    expect(bindingRequests[3].searchParams.get('status')).toBe('active');
    fireEvent.click(screen.getByRole('button', { name: 'New' }));
    await waitFor(() => expect(vlanRequests).toHaveLength(1));
    expect(vlanRequests[0].searchParams.get('page')).toBe('1');
    expect(vlanRequests[0].searchParams.get('page_size')).toBe('100');
    expect(vlanRequests[0].searchParams.get('site_id')).toBe('unassigned');
    const dialog = screen.getByRole('dialog', { name: /New Record/ });
    fireEvent.change(within(dialog).getByRole('searchbox', { name: 'Search VLAN ID or name' }), { target: { value: '20' } });
    expect(vlanRequests).toHaveLength(1);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Search' }));
    await waitFor(() => expect(vlanRequests).toHaveLength(2));
    expect(vlanRequests[1].searchParams.get('q')).toBe('20');
    expect(vlanRequests[1].searchParams.get('site_id')).toBe('unassigned');
  });

  it('shows loading and permission errors for the VLAN list', async () => {
    let resolveVlanRequest: ((response: Response) => void) | undefined;
    stubFetchRoutes((_url, _init, parsed) => (parsed.pathname === '/api/cmdb/vlans'
      ? new Promise<Response>(resolve => { resolveVlanRequest = resolve; })
      : ok([])));
    const view = renderCmdb('vlans', 'Viewer');
    expect(await screen.findByText('Loading VLAN data...')).toBeTruthy();
    resolveVlanRequest?.(jsonResponse({ success: false, detail: 'Insufficient permission for VLAN inventory' }, 403));
    expect(await screen.findByText('Insufficient permission for VLAN inventory')).toBeTruthy();
    view.unmount();
  });
});

describe('CMDB VLAN lazy details', () => {
  beforeEach(() => { localStorage.setItem('netops_token', 'test-vlan-token'); resetFetch(); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); localStorage.removeItem('netops_token'); });
  const openDetailsFor = (name: string) => {
    const row = screen.getByText(name).closest('tr');
    expect(row).toBeTruthy();
    fireEvent.click(within(row as HTMLElement).getByRole('button', { name: 'View details' }));
  };

  it('loads detail data on demand with the scoped authenticated request and reuses it on reopen', async () => {
    const detailRequests: Array<{ url: URL; init?: RequestInit }> = [];
    let resolveDetails: ((response: Response) => void) | undefined;
    const row = { ...vlanRow('vlan-lazy', 37, 'Lazy VLAN'), device_id: 'device-a' };
    stubFetchRoutes((_url, init, parsed) => {
      if (parsed.pathname === '/api/cmdb/vlans') return pagedResponse([row], 1, 1);
      if (parsed.pathname.startsWith('/api/cmdb/vlans/') && parsed.pathname.endsWith('/details')) {
        detailRequests.push({ url: parsed, init });
        return new Promise<Response>(resolve => { resolveDetails = resolve; });
      }
      return ok([]);
    });
    renderCmdb('vlans');
    expect(await screen.findByText('Lazy VLAN')).toBeTruthy();
    expect(detailRequests).toHaveLength(0);
    openDetailsFor('Lazy VLAN');
    expect(await screen.findByText('Loading VLAN details...')).toBeTruthy();
    expect(detailRequests).toHaveLength(1);
    expect(detailRequests[0].url.pathname).toBe('/api/cmdb/vlans/vlan-lazy/details');
    expect(detailRequests[0].url.searchParams.get('site_id')).toBe('site-a');
    expect(detailRequests[0].url.searchParams.get('device_id')).toBe('device-a');
    expect((detailRequests[0].init?.headers as Record<string, string>).Authorization).toBe('Bearer test-vlan-token');
    resolveDetails?.(detailsResponse([{ device_hostname: 'switch-lazy', interface_name: 'GigabitEthernet0/1', description: 'uplink' }], { detail_count: 1 }));
    expect(await screen.findByText('GigabitEthernet0/1')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    openDetailsFor('Lazy VLAN');
    expect(await screen.findByText('GigabitEthernet0/1')).toBeTruthy();
    expect(detailRequests).toHaveLength(1);
  });

  it('shows permission errors, retries, and distinguishes a successful empty response', async () => {
    let detailRequestCount = 0;
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/cmdb/vlans') return pagedResponse([vlanRow('vlan-retry', 41, 'Retry VLAN')], 1, 1);
      if (parsed.pathname.endsWith('/details')) {
        detailRequestCount += 1;
        return detailRequestCount === 1
          ? jsonResponse({ success: false, detail: 'Insufficient permission to view VLAN details' }, 403)
          : detailsResponse([]);
      }
      return ok([]);
    });
    renderCmdb('vlans');
    expect(await screen.findByText('Retry VLAN')).toBeTruthy();
    openDetailsFor('Retry VLAN');
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.getByText('You do not have permission to view this VLAN’s details.')).toBeTruthy();
    expect(screen.getByText('Insufficient permission to view VLAN details')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('No interface or ARP/MAC details')).toBeTruthy();
    expect(detailRequestCount).toBe(2);
  });

  it('requests full VLAN details for export while keeping the ordinary list light', async () => {
    const vlanRequests: URL[] = [];
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/cmdb/vlans') {
        vlanRequests.push(parsed);
        return pagedResponse([vlanRow('vlan-export', 44, 'Export VLAN')], 1, Number(parsed.searchParams.get('page') || 1), Number(parsed.searchParams.get('page_size') || 10));
      }
      return ok([]);
    });
    renderCmdb('vlans');
    expect(await screen.findByText('Export VLAN')).toBeTruthy();
    expect(vlanRequests[0].searchParams.get('include_details')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Export table' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Export CSV (.csv)' }));
    await waitFor(() => expect(vlanRequests.some(url => url.searchParams.get('include_details') === 'true')).toBe(true));
    expect(vlanRequests.filter(url => url.searchParams.get('include_details') === 'true')).toHaveLength(1);
  });

  it('aborts and ignores a previous VLAN response after closing and opening another row', async () => {
    let firstRequestSignal: AbortSignal | undefined;
    let resolveFirstDetails: ((response: Response) => void) | undefined;
    stubFetchRoutes((_url, init, parsed) => {
      if (parsed.pathname === '/api/cmdb/vlans') return pagedResponse([vlanRow('vlan-first', 51, 'First VLAN'), vlanRow('vlan-second', 52, 'Second VLAN')], 2, 1);
      if (parsed.pathname.endsWith('/vlan-first/details')) {
        firstRequestSignal = init?.signal as AbortSignal | undefined;
        return new Promise<Response>(resolve => { resolveFirstDetails = resolve; });
      }
      if (parsed.pathname.endsWith('/vlan-second/details')) return detailsResponse([{ interface_name: 'Second interface' }]);
      return ok([]);
    });
    renderCmdb('vlans');
    expect(await screen.findByText('First VLAN')).toBeTruthy();
    openDetailsFor('First VLAN');
    expect(await screen.findByText('Loading VLAN details...')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(firstRequestSignal?.aborted).toBe(true);
    openDetailsFor('Second VLAN');
    expect(await screen.findByText('Second interface')).toBeTruthy();
    resolveFirstDetails?.(detailsResponse([{ interface_name: 'Stale first interface' }]));
    expect(screen.queryByText('Stale first interface')).toBeNull();
    expect(screen.getByText('Second interface')).toBeTruthy();
  });
});

describe('CMDB observed-only row actions', () => {
  beforeEach(() => { resetFetch(); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('shows interface profile editing only for shared interface rows', async () => {
    stubFetchRoutes((_url, _init, parsed) => (parsed.pathname === '/api/cmdb/interfaces'
      ? pagedResponse([
          { id: 'shared-interface-1', profile_editable: true, device_hostname: 'router-a', device_ip: '192.0.2.10', interface_name: 'Ethernet1/0/1' },
          { id: 'cmdb-interface-observed:router-a:Ethernet1/0/2', profile_editable: false, device_hostname: 'router-a', device_ip: '192.0.2.10', interface_name: 'Ethernet1/0/2' },
        ], 2, 1)
      : ok([])));
    renderCmdb('interfaces');
    const sharedRow = (await screen.findByText('Ethernet1/0/1')).closest('tr');
    const observedRow = screen.getByText('Ethernet1/0/2').closest('tr');
    expect(sharedRow).toBeTruthy();
    expect(observedRow).toBeTruthy();
    expect(within(sharedRow as HTMLElement).getByRole('button', { name: 'Edit monitoring profile' })).toBeTruthy();
    expect(within(observedRow as HTMLElement).queryByRole('button', { name: 'Edit monitoring profile' })).toBeNull();
  });

  it('keeps VLAN details visible and hides edits for CLI-only VLAN rows', async () => {
    stubFetchRoutes((_url, _init, parsed) => (parsed.pathname === '/api/cmdb/vlans'
      ? pagedResponse([vlanRow('vlan-shared', 10, 'Shared VLAN'), { ...vlanRow('vlan-observed', 20, 'Observed VLAN'), cmdb_observed_only: true }], 2, 1)
      : ok([])));
    renderCmdb('vlans');
    const sharedRow = (await screen.findByText('Shared VLAN')).closest('tr');
    const observedRow = screen.getByText('Observed VLAN').closest('tr');
    expect(sharedRow).toBeTruthy();
    expect(observedRow).toBeTruthy();
    for (const name of ['View details', 'Edit', 'Delete']) expect(within(sharedRow as HTMLElement).getByRole('button', { name })).toBeTruthy();
    expect(within(observedRow as HTMLElement).getByRole('button', { name: 'View details' })).toBeTruthy();
    for (const name of ['Edit', 'Delete']) expect(within(observedRow as HTMLElement).queryByRole('button', { name })).toBeNull();
  });

  it.each(['automatic', 'manual'] as const)('dismisses the terminal notice (%s) while retaining collection details after a later start fails', async (dismissal) => {
    const terminalJob = {
      job_id: 'interface-job-final', status: 'succeeded', total_targets: 2, success_count: 2, failed_count: 0,
      target_status_counts: { queued: 0, running: 0, succeeded: 2, failed: 0, timeout: 0, cancelled: 0 }, targets: [],
    };
    let launchAttempts = 0;
    stubFetchRoutes((_url, init, parsed) => {
      if (parsed.pathname === '/api/cmdb/interfaces/sync' && init?.method === 'POST') {
        launchAttempts += 1;
        return launchAttempts > 1
          ? jsonResponse({ detail: 'Permission denied' }, 403)
          : ok({ job_id: terminalJob.job_id, job: { ...terminalJob, status: 'running', success_count: 0, target_status_counts: { queued: 1, running: 1, succeeded: 0, failed: 0, timeout: 0, cancelled: 0 } } }, 202);
      }
      if (parsed.pathname === `/api/cmdb/interfaces/sync/${terminalJob.job_id}`) return ok(terminalJob);
      if (parsed.pathname === '/api/cmdb/interfaces') return pagedResponse([], 0, 1);
      return ok([]);
    });
    renderCmdb('interfaces');
    fireEvent.click(await screen.findByRole('button', { name: 'Collect Interfaces' }));
    expect(await screen.findByText('Completed 2 / 2')).toBeTruthy();
    expect(screen.getByText('Interface collection finished: 2 succeeded, 0 failed.')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'View details' })).toBeTruthy();
    if (dismissal === 'manual') {
      fireEvent.click(screen.getByRole('button', { name: 'Dismiss notification' }));
      expect(screen.queryByText('Interface collection finished: 2 succeeded, 0 failed.')).toBeNull();
    } else {
      await waitFor(() => { expect(screen.queryByText('Interface collection finished: 2 succeeded, 0 failed.')).toBeNull(); }, { timeout: 10000 });
    }
    expect(screen.getByText('Completed 2 / 2')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Collect Interfaces' }));
    expect(await screen.findByText('Permission denied')).toBeTruthy();
    expect(screen.getByText('Completed 2 / 2')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss collection result' }));
    expect(screen.queryByText('Completed 2 / 2')).toBeNull();
    expect(screen.getByText('Permission denied')).toBeTruthy();
  }, 15000);
});

describe('CMDB RBAC, error visibility, lazy loading, and export regressions', () => {
  beforeEach(() => { resetFetch(); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('shows errors on credentials, omits snmp from role dropdown, and skips sites/vrfs fetches', async () => {
    const requestedPaths: string[] = [];
    stubFetchRoutes((_url, _init, parsed) => {
      requestedPaths.push(parsed.pathname);
      if (parsed.pathname === '/api/credentials') return jsonResponse({ success: false, detail: 'Credential list denied' }, 403);
      return ok([]);
    });
    renderCmdb(undefined, 'Administrator');
    expect((await screen.findByRole('alert')).textContent).toContain('Credential list denied');
    expect(requestedPaths).not.toContain('/api/cmdb/sites');
    expect(requestedPaths).not.toContain('/api/cmdb/vrfs');
    fireEvent.click(screen.getByRole('button', { name: 'New Credential' }));
    const dialog = await screen.findByRole('dialog', { name: /New/ });
    const roleSelect = within(dialog).getByDisplayValue('Normal account') as HTMLSelectElement;
    expect(Array.from(roleSelect.options).map(o => o.value)).not.toContain('snmp');
  });

  it('keeps confirmDelete open with deleteError when deletion fails and enforces Operator/Viewer RBAC', async () => {
    stubFetchRoutes((_url, init, parsed) => {
      if (parsed.pathname === '/api/cmdb/vrfs' && (!init?.method || init.method === 'GET')) {
        return pagedResponse([{ id: 'vrf-1', vrf_name: 'corp', rd: '65000:1' }], 1, 1);
      }
      if (parsed.pathname === '/api/cmdb/vrfs/vrf-1' && init?.method === 'DELETE') {
        return jsonResponse({ success: false, detail: 'VRF is still referenced' }, 409);
      }
      return ok([]);
    });
    renderCmdb('interfaces', 'Administrator');
    fireEvent.click(await screen.findByRole('tab', { name: 'VRFs' }));
    await screen.findByText('corp');
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    const dialog = await screen.findByRole('dialog', { name: 'Confirm Delete' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
    expect(await within(dialog).findByText('VRF is still referenced')).toBeTruthy();
    expect(screen.getByRole('dialog', { name: 'Confirm Delete' })).toBeTruthy();
    cleanup();

    renderCmdb('interfaces', 'Operator');
    fireEvent.click(await screen.findByRole('tab', { name: 'VRFs' }));
    await screen.findByText('corp');
    expect(screen.getByRole('button', { name: 'Edit' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
    cleanup();

    renderCmdb('interfaces', 'Viewer');
    fireEvent.click(await screen.findByRole('tab', { name: 'VRFs' }));
    await screen.findByText('corp');
    expect(screen.queryByRole('button', { name: 'New' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Auto-Discover VRFs' })).toBeNull();
  });

  it('exports VLANs using applied vlanSearchQuery rather than unsubmitted input', async () => {
    const vlanRequests: URL[] = [];
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/cmdb/vlans') {
        vlanRequests.push(parsed);
        return pagedResponse([vlanRow('vlan-1', 10, 'VLAN 10')], 1, 1);
      }
      return ok([]);
    });
    renderCmdb('vlans', 'Administrator');
    await screen.findByText('VLAN 10');
    fireEvent.change(screen.getByRole('textbox', { name: 'Search VLAN ID or name' }), { target: { value: 'draft-not-submitted' } });
    fireEvent.click(screen.getByRole('button', { name: 'Export table' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Export CSV (.csv)' }));
    await waitFor(() => expect(vlanRequests.some(url => url.searchParams.get('include_details') === 'true')).toBe(true));
    const exportReq = vlanRequests.find(url => url.searchParams.get('include_details') === 'true');
    expect(exportReq?.searchParams.get('q')).toBe('');
  });

  it('renders mobile card views without wide tables on <768px viewports', async () => {
    vi.stubGlobal('matchMedia', vi.fn((query: string) => ({
      matches: query.includes('max-width: 767px'),
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })));
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/credentials') {
        return ok([{
          id: 'cred-mob', credential_name: 'mob-ssh', credential_type: 'ssh_password', username: 'netops',
          account_role: 'normal', device_count: 2, devices: [], devices_truncated: false, enable_password_supported: false,
        }]);
      }
      if (parsed.pathname === '/api/cmdb/vlans') {
        return pagedResponse([vlanRow('vlan-mob', 120, 'Prod-Web')], 1, 1);
      }
      return ok([]);
    });

    renderCmdb(undefined, 'Administrator');
    expect(await screen.findByText('mob-ssh')).toBeTruthy();
    expect(document.querySelector('table')).toBeNull();
    expect(screen.getByText('netops')).toBeTruthy();
    cleanup();

    renderCmdb('vlans', 'Administrator');
    expect(await screen.findByText(/Prod-Web/)).toBeTruthy();
    expect(document.querySelector('table')).toBeNull();
    expect(screen.getByRole('button', { name: 'View details' })).toBeTruthy();
  });
});
