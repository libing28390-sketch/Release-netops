import { afterEach, describe, expect, it, vi } from 'vitest';
import { createPamRemoteDesktopSession } from './pamRemoteDesktop';

describe('createPamRemoteDesktopSession', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('submits profile ID and request ID without endpoint coordinates', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({
      session_id: 'rdp-session-1',
      session_token: 'opaque-token',
      expires_at: '2030-01-01T00:00:00Z',
      protocol: 'rdp',
      connect: { ws_url: '/ws/remote-desktop/rdp-session-1' },
    }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    await createPamRemoteDesktopSession({
      assetId: 'asset-1', profileId: 'profile-1', protocol: 'rdp', accessLevel: 'normal', reason: 'Maintenance', requestId: 'pam-rdp-request-1',
    });

    const request = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
    expect(request).toMatchObject({
      asset_id: 'asset-1', profile_id: 'profile-1', protocol: 'rdp', access_level: 'normal', reason: 'Maintenance', request_id: 'pam-rdp-request-1',
    });
    expect(request).not.toHaveProperty('target_host');
    expect(request).not.toHaveProperty('host');
    expect(request).not.toHaveProperty('port');
    expect(request).not.toHaveProperty('credential_id');
  });
});
