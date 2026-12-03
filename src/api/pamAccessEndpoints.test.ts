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
