import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import RemoteDesktopProfileEditor from './RemoteDesktopProfileEditor';
import { createRemoteDesktopProfile, listRemoteDesktopProfiles, updateRemoteDesktopProfile } from '../../../api/pamRemoteDesktop';

vi.mock('../../../api/pamRemoteDesktop', () => ({
  createRemoteDesktopProfile: vi.fn(),
  deleteRemoteDesktopProfile: vi.fn(),
  listRemoteDesktopProfiles: vi.fn(),
  updateRemoteDesktopProfile: vi.fn(),
}));

describe('RemoteDesktopProfileEditor', () => {
  beforeEach(() => vi.mocked(listRemoteDesktopProfiles).mockResolvedValue([]));
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('loads multiple same-protocol entries and updates the selected profile by ID', async () => {
    vi.mocked(listRemoteDesktopProfiles).mockResolvedValue([
      { id: 'rdp-1', asset_id: 'asset-1', protocol: 'rdp', profile_name: 'Console A', target_host: 'bmc-a.example.test', port: 3389, enabled: true },
      { id: 'rdp-2', asset_id: 'asset-1', protocol: 'rdp', profile_name: 'Console B', target_host: 'bmc-b.example.test', port: 3390, enabled: true },
      { id: 'vnc-1', asset_id: 'asset-1', protocol: 'vnc', profile_name: 'Lab VNC', target_host: 'lab.example.test', port: 5901, enabled: false },
    ]);
    vi.mocked(updateRemoteDesktopProfile).mockResolvedValue({ id: 'rdp-2', asset_id: 'asset-1', protocol: 'rdp', profile_name: 'Console B', target_host: 'jump-b.example.test', port: 3391, enabled: true });
    render(<RemoteDesktopProfileEditor assetId="asset-1" credentials={[]} language="en" managementIp="192.0.2.1" />);

    const secondRdp = await screen.findByRole('region', { name: 'RDP profile 2' });
    expect(within(secondRdp).getByDisplayValue('Console B')).toBeTruthy();
    expect(screen.getByRole('region', { name: 'VNC profile 3' })).toBeTruthy();
    fireEvent.change(within(secondRdp).getByRole('textbox', { name: 'RDP target host 2' }), { target: { value: 'jump-b.example.test' } });
    fireEvent.change(within(secondRdp).getByRole('spinbutton', { name: 'RDP target port 2' }), { target: { value: '3391' } });
    fireEvent.click(within(secondRdp).getByRole('button', { name: 'Save entry' }));

    await waitFor(() => expect(updateRemoteDesktopProfile).toHaveBeenCalledWith('asset-1', 'rdp-2', expect.objectContaining({
      protocol: 'rdp', profile_name: 'Console B', target_host: 'jump-b.example.test', port: 3391, enabled: true,
    })));
    expect(screen.getByRole('region', { name: 'VNC profile 3' }).textContent).toContain('VNC');
  });

  it('creates a new profile through the collection POST', async () => {
    vi.mocked(createRemoteDesktopProfile).mockResolvedValue({ id: 'vnc-new', asset_id: 'asset-1', protocol: 'vnc', profile_name: 'VNC 1', target_host: 'vnc.example.test', port: 5900, enabled: true });
    render(<RemoteDesktopProfileEditor assetId="asset-1" credentials={[]} language="en" />);
    fireEvent.click(await screen.findByRole('button', { name: 'VNC' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'VNC profile name 1' }), { target: { value: 'Lab VNC' } });
    fireEvent.change(screen.getByRole('textbox', { name: 'VNC target host 1' }), { target: { value: 'vnc.example.test' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save entry' }));
    await waitFor(() => expect(createRemoteDesktopProfile).toHaveBeenCalledWith('asset-1', expect.objectContaining({
      protocol: 'vnc', profile_name: 'Lab VNC', target_host: 'vnc.example.test', port: 5900,
    })));
  });

});
