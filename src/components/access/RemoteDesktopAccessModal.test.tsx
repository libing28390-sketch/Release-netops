import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import RemoteDesktopAccessModal from './RemoteDesktopAccessModal';
import { createPamRemoteDesktopSession } from '../../api/pamRemoteDesktop';

vi.mock('../../api/pamRemoteDesktop', async importOriginal => {
  const actual = await importOriginal<typeof import('../../api/pamRemoteDesktop')>();
  return { ...actual, createPamRemoteDesktopSession: vi.fn() };
});
vi.mock('./RemoteDesktopClient', () => ({ default: () => <div>Remote desktop client</div> }));

describe('RemoteDesktopAccessModal endpoint contract', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  const props = (allowPrivileged: boolean) => ({
    assetId: 'asset-1',
    hostname: 'server-1',
    ipAddress: 'rdp-gateway.example.test',
    protocol: 'rdp' as const,
    profile: { id: 'rdp-profile-7', asset_id: 'asset-1', protocol: 'rdp' as const, profile_name: 'Jump host', target_host: 'rdp-gateway.example.test', port: 3390, enabled: true },
    allowPrivileged,
    language: 'en',
    onClose: vi.fn(),
  });

  it('hides privileged escalation when the endpoint summary disallows it and submits profile ID only', async () => {
    vi.mocked(createPamRemoteDesktopSession).mockResolvedValue({
      session_id: 'session-1',
      session_token: 'opaque-token',
      expires_at: '2030-01-01T00:00:00Z',
      protocol: 'rdp',
      connect: { ws_url: '/ws/remote-desktop/session-1' },
    });
    render(<RemoteDesktopAccessModal {...props(false)} />);

    expect(screen.getByText('Jump host · rdp-gateway.example.test:3390 · RDP')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Administrator/ })).toBeNull();
    fireEvent.change(screen.getByRole('textbox', { name: /Purpose/ }), { target: { value: 'Maintenance' } });
    fireEvent.click(screen.getByRole('button', { name: 'Request & connect' }));

    expect(await screen.findByText('Remote desktop client')).toBeTruthy();
    expect(createPamRemoteDesktopSession).toHaveBeenCalledWith(expect.objectContaining({
      assetId: 'asset-1',
      profileId: 'rdp-profile-7',
      protocol: 'rdp',
      accessLevel: 'normal',
      reason: 'Maintenance',
      requestId: expect.stringMatching(/^pam-rdp_/),
    }));
    const request = vi.mocked(createPamRemoteDesktopSession).mock.calls[0][0];
    expect(request).not.toHaveProperty('target_host');
    expect(request).not.toHaveProperty('port');
  });

  it('retains the MFA-gated administrator choice only when the endpoint allows it', () => {
    render(<RemoteDesktopAccessModal {...props(true)} />);
    expect(screen.getByRole('button', { name: /Administrator/ })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Administrator/ }));
    expect(screen.getByLabelText(/Fixed PIN/)).toBeTruthy();
    expect(screen.getByLabelText('Authenticator code')).toBeTruthy();
  });
});
