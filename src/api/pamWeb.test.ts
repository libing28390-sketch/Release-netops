import { afterEach, describe, expect, it, vi } from 'vitest';
import { createPamWebSession } from './pamWeb';

describe('createPamWebSession', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('submits the selected Web profile ID without target coordinates', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({ session_id: 'web-session-1', session_token: 'opaque-token', expires_at: '2030-01-01T00:00:00Z' }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    await createPamWebSession({ assetId: 'asset-1', profileId: 'web-profile-1', accessLevel: 'normal', reason: '', requestId: 'pam-web-request-1' });

    const request = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
    expect(request).toMatchObject({ asset_id: 'asset-1', web_profile_id: 'web-profile-1', access_level: 'normal', request_id: 'pam-web-request-1' });
    expect(request).not.toHaveProperty('target_host');
    expect(request).not.toHaveProperty('port');
  });
});
