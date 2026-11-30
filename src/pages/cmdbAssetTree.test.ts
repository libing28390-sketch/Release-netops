import { describe, expect, it } from 'vitest';
import { buildCmdbAssetTree, type TreeRow } from './cmdbAssetTree';

describe('buildCmdbAssetTree', () => {
  it('sums the root and branch counts across sites and categories', () => {
    const rows: TreeRow[] = [
      {
        site_id: 'site-a',
        site_name: 'Site A',
        asset_type: 'network_device',
        device_category: 'switch',
        device_role: 'core',
        online_status: 'online',
        asset_count: 3,
      },
      {
        site_id: 'site-a',
        site_name: 'Site A',
        asset_type: 'server',
        device_category: 'server',
        device_role: 'unassigned',
        online_status: 'offline',
        asset_count: 2,
      },
      {
        site_id: 'site-b',
        site_name: 'Site B',
        asset_type: 'other',
        device_category: 'other',
        device_role: 'unassigned',
        online_status: 'pending',
        asset_count: 4,
      },
    ];

    const [root] = buildCmdbAssetTree(rows, true);

    expect(root.count).toBe(9);
    expect(root.children.map((site) => site.count)).toEqual([5, 4]);
    expect(root.children[0].children.map((type) => type.count)).toEqual([3, 2]);
  });
});
