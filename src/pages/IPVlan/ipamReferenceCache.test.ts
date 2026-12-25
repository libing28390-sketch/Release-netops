import { afterEach, describe, expect, it, vi } from 'vitest';
import { cachedIpamFetchJson, invalidateIpamReferenceCache } from './ipamReferenceCache';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('ipamReferenceCache', () => {
  afterEach(() => {
    invalidateIpamReferenceCache();
    vi.unstubAllGlobals();
  });

  it('caches ok responses, deep-clones results, and deduplicates concurrent in-flight fetches', async () => {
    let resolveFetch!: (value: Response) => void;
    const fetchMock = vi.fn(() => new Promise<Response>((resolve) => { resolveFetch = resolve; }));
    vi.stubGlobal('fetch', fetchMock);

    const p1 = cachedIpamFetchJson<Array<{ id: string }>>('/api/ipam/subnets?include_metrics=false', {
      headers: { Authorization: 'Bearer token-a' },
    });
    const p2 = cachedIpamFetchJson<Array<{ id: string }>>('/api/ipam/subnets?include_metrics=false', {
      headers: { Authorization: 'Bearer token-a' },
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    resolveFetch(jsonResponse([{ id: 's1' }]));
    const [r1, r2] = await Promise.all([p1, p2]);
    expect(r1.ok && r2.ok).toBe(true);
    r1.data!.push({ id: 'mutated' });
    expect(r2.data).toEqual([{ id: 's1' }]);

    const r3 = await cachedIpamFetchJson<Array<{ id: string }>>('/api/ipam/subnets?include_metrics=false', {
      headers: { Authorization: 'Bearer token-a' },
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(r3.data).toEqual([{ id: 's1' }]);
  });

  it('isolates cache by Authorization header and never caches error responses', async () => {
    const fetchMock = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      const auth = new Headers(init?.headers).get('Authorization');
      if (auth === 'Bearer bad') return jsonResponse({ detail: 'forbidden' }, 403);
      return jsonResponse([{ auth }]);
    });
    vi.stubGlobal('fetch', fetchMock);

    const a = await cachedIpamFetchJson('/api/cmdb/sites', { headers: { Authorization: 'Bearer a' } });
    const b = await cachedIpamFetchJson('/api/cmdb/sites', { headers: { Authorization: 'Bearer b' } });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(a.data).toEqual([{ auth: 'Bearer a' }]);
    expect(b.data).toEqual([{ auth: 'Bearer b' }]);

    const err1 = await cachedIpamFetchJson('/api/cmdb/sites', { headers: { Authorization: 'Bearer bad' } });
    const err2 = await cachedIpamFetchJson('/api/cmdb/sites', { headers: { Authorization: 'Bearer bad' } });
    expect(err1.ok).toBe(false);
    expect(err1.status).toBe(403);
    expect(err2.ok).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it('does not abort shared in-flight request when one caller aborts', async () => {
    let resolveFetch!: (value: Response) => void;
    const fetchMock = vi.fn(() => new Promise<Response>((resolve) => { resolveFetch = resolve; }));
    vi.stubGlobal('fetch', fetchMock);

    const c1 = new AbortController();
    const p1 = cachedIpamFetchJson('/api/cmdb/vlans', { signal: c1.signal });
    const p2 = cachedIpamFetchJson('/api/cmdb/vlans');
    c1.abort();
    await expect(p1).rejects.toThrow();

    resolveFetch(jsonResponse([{ id: 'v1' }]));
    const r2 = await p2;
    expect(r2).toEqual({ ok: true, status: 200, data: [{ id: 'v1' }] });
  });

  it('resets cache when globalThis.fetch reference changes and honors prefix invalidation', async () => {
    const fetch1 = vi.fn(async () => jsonResponse([{ n: 1 }]));
    vi.stubGlobal('fetch', fetch1);
    await cachedIpamFetchJson('/api/ipam/address-spaces');
    invalidateIpamReferenceCache('/api/ipam/address-spaces');
    await cachedIpamFetchJson('/api/ipam/address-spaces');
    expect(fetch1).toHaveBeenCalledTimes(2);

    const fetch2 = vi.fn(async () => jsonResponse([{ n: 2 }]));
    vi.stubGlobal('fetch', fetch2);
    const res = await cachedIpamFetchJson('/api/ipam/address-spaces');
    expect(res.data).toEqual([{ n: 2 }]);
    expect(fetch2).toHaveBeenCalledTimes(1);
  });
});
