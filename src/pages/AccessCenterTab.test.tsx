import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import AccessCenterTab from './AccessCenterTab';
import { listAccessEndpointSummariesBatch } from '../api/pamAccessEndpoints';
import { ApiError } from '../api/http';
import { parseJsonBody } from '../test/http';

vi.mock('../api/pamAccessEndpoints', () => ({ listAccessEndpointSummariesBatch: vi.fn() }));
vi.mock('framer-motion', () => ({
  AnimatePresence: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  motion: { div: ({ children, ...props }: React.HTMLAttributes<HTMLDivElement>) => <div {...props}>{children}</div> },
}));
vi.mock('../components/PageHero', () => ({ default: ({ title, actions, extras }: { title: string; actions?: React.ReactNode; extras?: React.ReactNode }) => <header><h1>{title}</h1>{actions}{extras}</header> }));
vi.mock('../components/DataTable', () => ({ DataTable: ({ children }: { children: React.ReactNode }) => <table>{children}</table> }));
vi.mock('../components/Pagination', () => ({
  default: ({ onPageChange }: { onPageChange: (page: number) => void }) =>
    <button type="button" onClick={() => onPageChange(2)}>Next test page</button>,
}));
vi.mock('../components/access/TerminalWindow', () => ({ default: () => null }));
vi.mock('./AccessCenterTab/components/DeviceMfaModal', () => ({ default: () => null }));
vi.mock('./AssetManagement/components/WebAccessRequestModal', () => ({ WebAccessRequestModal: () => null }));
vi.mock('./AccessCenterTab/components/WindowsServiceModal', () => ({ default: () => null }));
vi.mock('../components/access/RemoteDesktopAccessModal', () => ({ default: () => null }));

const makeEndpoint = (asset_id: string, overrides: Record<string, unknown> = {}) => ({
  id: `primary-ssh:${asset_id}`, profile_id: '', asset_id, name: 'Primary SSH', protocol: 'ssh',
  host: '192.0.2.1', port: 22, path: '', source_type: 'legacy', access_mode: 'pam_terminal',
  normal_allowed: true, privileged_allowed: false, enabled: true, ...overrides,
});
const renderTab = (devices: any[], showToast = vi.fn()) => render(
  <AccessCenterTab devices={devices} assetsTotal={1} assetsTotalError={null} language="en" showToast={showToast} />,
);

describe('AccessCenterTab controls', () => {
  beforeEach(() => { vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 200 }))); });
  afterEach(() => { cleanup(); localStorage.removeItem('local_terminal_path'); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

  it('recovers from a vanished page and reuses the current signed-in identity', async () => {
    vi.mocked(listAccessEndpointSummariesBatch).mockResolvedValue([]);
    const devices = Array.from({length: 21}, (_, i) => ({
      id: 'id-' + i, asset_id: 'asset-' + i, hostname: 'host-' + i, ip_address: '192.0.2.1', status: 'pending',
    }));
    const page = (items: any[]) => <AccessCenterTab devices={items} assetsTotal={items.length}
      username="operator" assetsTotalError={null} language="en" showToast={vi.fn()} />;
    const view = render(page(devices));
    fireEvent.click(screen.getByText('Next test page'));
    expect(await screen.findByText('host-20')).toBeTruthy();
    view.rerender(page(devices.slice(0, 1)));
    expect(await screen.findByText('host-0')).toBeTruthy();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('offers retry instead of showing old devices after a list failure', async () => {
    vi.mocked(listAccessEndpointSummariesBatch).mockResolvedValue([]);
    const retry = vi.fn();
    render(<AccessCenterTab devices={[{ id: 'old', hostname: 'stale-host' } as any]} assetsTotal={1}
      devicesError="service unavailable" onRetryDevices={retry} language="en" assetsTotalError={null} showToast={vi.fn()} />);
    expect(await screen.findByText('Filtered results unavailable')).toBeTruthy();
    expect(screen.queryByText('stale-host')).toBeNull();
    fireEvent.click(screen.getByText('Retry'));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it('uses endpoint summaries for allowed SSH actions and shows connection actions directly in the table', async () => {
    const showToast = vi.fn();
    vi.mocked(listAccessEndpointSummariesBatch).mockResolvedValue([makeEndpoint('asset-1', { privileged_allowed: true }) as any]);
    renderTab([{ id: 'device-1', asset_id: 'asset-1', hostname: 'router-1', ip_address: '192.0.2.1', status: 'online', platform: 'Cisco IOS', connection_method: 'ssh', normal_username: 'netops', admin_username: 'admin', vendor: 'Cisco', site_name: 'DC 1' }], showToast);
    expect(screen.getByRole('searchbox', { name: 'Search name, IP, role, or site' })).toBeTruthy();
    const allFilter = screen.getByRole('button', { name: 'ALL' });
    const sshFilter = screen.getByRole('button', { name: 'SSH' });
    expect(allFilter.getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(sshFilter);
    expect(sshFilter.getAttribute('aria-pressed')).toBe('true');
    expect(allFilter.getAttribute('aria-pressed')).toBe('false');
    expect(screen.getByText('CMDB counts physical assets; the list counts logical devices. Online state, configured entries, and connection success are separate.')).toBeTruthy();
    const quickConnect = await screen.findByRole('button', { name: 'Connect to router-1 via Web SSH' }) as HTMLButtonElement;
    const localSsh = screen.getByRole('button', { name: 'Connect to router-1 via local SSH' });
    expect(localSsh.closest('tr')).toBe(quickConnect.closest('tr'));
    expect(quickConnect.disabled).toBe(false);
    expect(screen.getByRole('columnheader', { name: 'Access entry' })).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Connect' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /more connection options/i })).toBeNull();
    const row = within(quickConnect.closest('tr')!);
    expect(row.getByRole('button', { name: 'Open a privileged browser terminal for router-1' })).toBeTruthy();
    expect(row.getByRole('button', { name: 'Open a local terminal for router-1 with privileged credentials' })).toBeTruthy();
    let failFirstRequest!: (error: Error) => void;
    const firstRequest = new Promise<Response>((_resolve, reject) => { failFirstRequest = reject; });
    let firstSshRequest = true;
    const fetchSession = vi.spyOn(globalThis, 'fetch').mockImplementation(async url => {
      if (String(url) === '/api/pam/sessions' && firstSshRequest) { firstSshRequest = false; return firstRequest; }
      return Response.json({ success: true, client_side: false });
    });
    fireEvent.click(quickConnect);
    fireEvent.click(quickConnect);
    expect(fetchSession).toHaveBeenCalledWith('/api/pam/sessions', expect.objectContaining({ method: 'POST', body: expect.stringContaining('"asset_id":"asset-1"') }));
    const sessionCalls = () => fetchSession.mock.calls.filter(([url]) => String(url) === '/api/pam/sessions');
    const body = parseJsonBody(sessionCalls()[0]?.[1]);
    expect(body).toMatchObject({ access_level: 'normal', reason: '' });
    expect(body.ssh_profile_id).toBeUndefined();
    expect(body.request_id).toMatch(/^pam-ssh_/);
    expect(body.host).toBeUndefined();
    expect(body.port).toBeUndefined();
    expect(sessionCalls()).toHaveLength(1);
    failFirstRequest(new Error('connection interrupted'));
    await waitFor(() => expect(showToast).toHaveBeenCalledWith('Session request failed', 'error'));
    fireEvent.click(quickConnect);
    expect(sessionCalls()).toHaveLength(2);
    expect(sessionCalls()[1]?.[1]?.body).toBe(sessionCalls()[0]?.[1]?.body);
    localStorage.setItem('local_terminal_path', 'C:/Terminal/Xshell.exe');
    fireEvent.click(localSsh);
    expect(fetchSession).toHaveBeenCalledWith('/api/system/launch-terminal', expect.objectContaining({ method: 'POST', body: expect.stringContaining('"access_level":"normal"') }));
  });

  it('keeps unknown availability separate and exposes multiple endpoints with backend permission gating', async () => {
    vi.mocked(listAccessEndpointSummariesBatch).mockResolvedValue([
      makeEndpoint('asset-2', { host: '192.0.2.22' }),
      makeEndpoint('asset-2', { id: 'ssh-profile-2', profile_id: 'ssh-profile-2', name: 'Backup SSH', host: 'ssh-alt.example.test', port: 2222, source_type: 'ssh_profile' }),
      makeEndpoint('asset-2', { id: 'ssh-profile-disabled', profile_id: 'ssh-profile-disabled', name: 'Disabled SSH', host: '192.0.2.22', port: 2200, source_type: 'ssh_profile', normal_allowed: false, enabled: false }),
    ] as any);
    renderTab([{ id: 'device-unknown', asset_id: 'asset-2', hostname: 'edge-unknown', ip_address: '192.0.2.22', status: 'pending', availability_status: 'unknown', platform: 'Cisco IOS', connection_method: 'ssh' }]);
    expect(screen.getByText('Unknown')).toBeTruthy();
    expect(screen.queryByText('Offline')).toBeNull();
    expect(screen.getAllByText(/SSH/).length).toBeGreaterThan(1);
    expect(await screen.findByRole('button', { name: 'Connect to edge-unknown via Web SSH' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Connect to edge-unknown via Web SSH · Backup SSH' })).toBeTruthy();
    const disabledLabel = screen.getByText(/SSH · Disabled SSH ·/);
    expect(within(disabledLabel.parentElement!).getByText('Disabled')).toBeTruthy();
    expect(within(disabledLabel.parentElement!).queryByRole('button')).toBeNull();
    expect(screen.queryByRole('button', { name: /privileged browser terminal/i })).toBeNull();
    const backupLabel = screen.getByText(/SSH · Backup SSH · ssh-alt.example.test:2222/);
    expect(within(backupLabel.parentElement!).getByRole('button', { name: 'Connect to edge-unknown via Web SSH · Backup SSH' })).toBeTruthy();
  });

  it('announces batch loading and distinguishes permission failure from no configured entries', async () => {
    vi.mocked(listAccessEndpointSummariesBatch).mockImplementation(() => new Promise(() => {}));
    const { rerender } = renderTab([{ id: 'device-3', asset_id: 'asset-3', hostname: 'edge-3', ip_address: '192.0.2.3', status: 'pending', connection_method: 'ssh' }]);
    expect(screen.getAllByRole('status').some(item => item.textContent?.includes('Loading access entries in batches'))).toBe(true);
    vi.mocked(listAccessEndpointSummariesBatch).mockRejectedValue(new ApiError(403, 'Forbidden'));
    rerender(<AccessCenterTab devices={[{ id: 'device-4', asset_id: 'asset-4', hostname: 'edge-4', ip_address: '192.0.2.4', status: 'pending', connection_method: 'ssh' }]} assetsTotal={1} assetsTotalError={null} language="en" showToast={vi.fn()} />);
    expect((await screen.findByRole('alert')).textContent).toContain('You do not have permission to read access entries');
    expect(screen.queryByRole('button', { name: /Connect to edge-4/ })).toBeNull();
  });
});
