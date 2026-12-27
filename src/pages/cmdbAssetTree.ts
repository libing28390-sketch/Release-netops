import { deviceCategoryLabel } from '../domain/deviceLabels';

export interface TreeRow { site_id: string; site_name: string; asset_type: string; device_category: string; device_role: string; online_status: string; asset_count: number;}

export interface TreeNode {
  id: string;
  label: string;
  kind: 'root' | 'site' | 'type' | 'category' | 'role';
  count: number;
  branch?: Partial<Pick<TreeRow, 'site_id' | 'asset_type' | 'device_category' | 'device_role'>>;
  children: TreeNode[];
}

export const CMDB_ASSET_TYPE_LABELS: Record<string, [string, string]> = {
  network_device: ['网络设备', 'Network devices'],
  server: ['服务器', 'Servers'],
  other: ['其他资产', 'Other assets'],
};

function labelOf(map: Record<string, [string, string]>, value: string, zh: boolean): string {
  return map[value]?.[zh ? 0 : 1] || value || (zh ? '未分配' : 'Unassigned');
}

export function buildCmdbAssetTree(rows: TreeRow[], zh: boolean): TreeNode[] {
  const root: TreeNode = { id: 'root', label: zh ? '全部资产' : 'All assets', kind: 'root', count: 0, children: [], };
  const findOrCreate = (
    parent: TreeNode,
    id: string,
    label: string,
    kind: TreeNode['kind'],
    branch: TreeNode['branch'],
    count: number,
  ) => {
    let node = parent.children.find((item) => item.id === id);
    if (!node) {
      node = { id, label, kind, branch, count: 0, children: [] };
      parent.children.push(node);
    }
    node.count += count;
    return node;
  };
  rows.forEach((row) => {
    root.count += row.asset_count;
    const siteId = !row.site_id || row.site_id === 'unassigned' ? 'unassigned' : row.site_id;
    const site = findOrCreate(
      root,
      `site:${siteId}`,
      siteId === 'unassigned' && !row.site_name ? (zh ? '未分配站点' : 'Unassigned site') : (row.site_name || (zh ? '未分配站点' : 'Unassigned site')),
      'site',
      { site_id: siteId },
      row.asset_count,
    );
    const type = findOrCreate(
      site,
      `${site.id}:type:${row.asset_type}`,
      labelOf(CMDB_ASSET_TYPE_LABELS, row.asset_type, zh),
      'type',
      { site_id: siteId, asset_type: row.asset_type },
      row.asset_count,
    );
    const category = findOrCreate(
      type,
      `${type.id}:category:${row.device_category}`,
      deviceCategoryLabel(row.device_category, zh ? 'zh' : 'en'),
      'category',
      {site_id: siteId, asset_type: row.asset_type, device_category: row.device_category,},
      row.asset_count,
    );
    const role = !row.device_role || row.device_role === 'unassigned' ? 'unassigned' : row.device_role;
    findOrCreate(
      category,
      `${category.id}:role:${role}`,
      role === 'unassigned' ? (zh ? '未分配角色' : 'Unassigned role') : role,
      'role',
      {site_id: siteId, asset_type: row.asset_type, device_category: row.device_category, device_role: role,},
      row.asset_count,
    );
  });
  return [root];
}

