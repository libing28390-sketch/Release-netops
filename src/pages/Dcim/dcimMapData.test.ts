import { describe, expect, it } from 'vitest';
import { loadMapRacks } from './dcimMapData';
import type { RackSummary } from '../RackManagement/types';

const racks = Array.from({ length: 501 }, (_, i) => ({ id: String(i) } as RackSummary));
describe('DCIM map rack snapshots', () => {
  it('collects all pages and preserves order', async () => {
    const result = await loadMapRacks(async (page, size) => ({
      page, page_size: size, total: racks.length, items: racks.slice((page - 1) * size, page * size),
    }));
    expect(result).toEqual(racks);
  });
  it('accepts an explicitly empty snapshot', async () => {
    expect(await loadMapRacks(async () => ({ page: 1, page_size: 500, total: 0, items: [] }))).toEqual([]);
  });
  it.each(['missing', 'duplicate', 'changed', 'failed'])('rejects a %s second page', async (mode) => {
    await expect(loadMapRacks(async (page, size) => {
      if (page === 2 && mode === 'failed') throw new Error('offline');
      return {
        page, page_size: size, total: page === 2 && mode === 'changed' ? 500 : 501,
        items: page === 1 ? racks.slice(0, size) : mode === 'duplicate' ? [racks[0]] : [],
      };
    })).rejects.toThrow();
  });
});
