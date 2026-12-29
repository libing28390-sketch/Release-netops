import { afterEach, describe, expect, it, vi } from 'vitest';
import { listAccessEndpointSummariesBatch } from './pamAccessEndpoints';

describe('listAccessEndpointSummariesBatch', () => {
  afterEach(() => vi.unstubAllGlobals());
  it('deduplicates asset IDs and caps every request at 200 IDs', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({ items: [] }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const ids = Array.from({ length: 205 }, (_, index) => `asset-${index + 1}`);
    ids.push('asset-1', '  ');
    await listAccessEndpointSummariesBatch(ids);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const batchSizes = fetchMock.mock.calls.map(call => {
      const url = new URL(String(call[0]), 'http://localhost');
      return String(url.searchParams.get('asset_ids') || '').split(',').filter(Boolean).length;
    });
    expect(batchSizes).toEqual([200, 5]);
  });
});


it('bounds concurrent batches and preserves input batch order', async () => {
  let active = 0, peak = 0;
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const first = new URL(String(input), 'http://localhost').searchParams.get('asset_ids')!.split(',')[0];
    peak = Math.max(peak, ++active);
    await new Promise(resolve => setTimeout(resolve, first === 'a0' ? 10 : 0));
    active--;
    return new Response(JSON.stringify({ items: [{ asset_id: first }] }));
  });
  vi.stubGlobal('fetch', fetcher);
  try {
    const items = await listAccessEndpointSummariesBatch(Array.from({ length: 10000 }, (_, i) => 'a' + i));
    expect(peak).toBe(4);
    expect(items.map(item => item.asset_id)).toEqual(Array.from({ length: 50 }, (_, i) => 'a' + i * 200));
  } finally {
    vi.unstubAllGlobals();
  }
});

it('stops scheduling further batches when a request fails', async () => {
  const fetcher = vi.fn(async () => new Response('{}', { status: 403 }));
  vi.stubGlobal('fetch', fetcher);
  try {
    await expect(listAccessEndpointSummariesBatch(Array.from({ length: 1500 }, (_, i) => 'a' + i))).rejects.toThrow();
    expect(fetcher).toHaveBeenCalledTimes(4);
  } finally {
    vi.unstubAllGlobals();
  }
});
