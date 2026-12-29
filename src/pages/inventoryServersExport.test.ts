import { describe, expect, it } from 'vitest';
import { buildInventoryServersExportData, filterInventoryServers } from './inventoryServersExport';

const servers = [
  { id: 'db-row-1', hostname: 'web-01', management_ip: '10.0.0.1', device_role: 'web', vendor: 'Dell', model: 'R650', site_id: 'site-a', site_name: 'Site A', rack: 'r1', rack_unit: 12, status: 'active', department: 'IT' },
  { id: 'db-row-2', hostname: 'web-02', management_ip: '10.0.0.2', device_role: 'web', vendor: 'Dell', model: 'R650', site_id: 'site-a', site_name: 'Site A', rack: 'r1', rack_unit: 13, status: 'inactive', department: 'IT' },
  { id: 'db-row-3', hostname: 'db-01', management_ip: '10.0.0.3', device_role: 'database', vendor: 'HP', model: 'DL380', site_id: 'site-b', site_name: 'Site B', rack: 'r2', rack_unit: 4, status: 'active', department: 'Ops' },
];

describe('buildInventoryServersExportData', () => {
  it('splits visible composite server fields and excludes the internal ID', () => {
    const data = buildInventoryServersExportData(servers.slice(0, 2), { language: 'zh', quickFilter: 'all' });
    expect(data.headers).toEqual(['主机名', '管理 IP', '设备角色', '厂商', '型号', '站点', '机柜', 'U 位', '状态', 'Ping', 'SSH', '部门']);
    expect(data.rows[0]).toEqual(['web-01', '10.0.0.1', 'Web 服务器', 'Dell', 'R650', 'Site A', 'r1', 'U12', '在用', '—', '—', 'IT']);
    expect(data.rows[0]).not.toContain('db-row-1');
  });

  it('exports every input row after applying the active quick filter and sort', () => {
    const data = buildInventoryServersExportData(servers.slice(0, 2), {
      language: 'en',
      quickFilter: 'offline',
      sortConfig: { key: 'hostname', direction: 'desc' },
      verification: { 'db-row-2': { ping: true, ssh: false } },
    });
    expect(data.rows).toHaveLength(1);
    expect(data.rows[0]).toEqual(['web-02', '10.0.0.2', 'Web server', 'Dell', 'R650', 'Site A', 'r1', 'U13', 'Inactive', 'OK', 'FAIL', 'IT']);
  });

  it('applies status, vendor, and site_id filters together', () => {
    const matches = filterInventoryServers(servers, { quickFilter: 'all', statusFilter: 'inactive', vendorFilter: 'Dell', siteIdFilter: 'site-a' });
    expect(matches.map((server) => server.hostname)).toEqual(['web-02']);
  });

  it('respects visibleColumns and omits SSH for dumb devices', () => {
    const data = buildInventoryServersExportData(servers.slice(0, 1), {
      language: 'en',
      quickFilter: 'all',
      assetType: 'dumb_device',
      visibleColumns: ['hostname', 'site_name', 'ssh', 'ping'],
      verification: { 'db-row-1': { ping: true, ssh: true } },
    });
    expect(data.headers).toEqual(['Hostname', 'Site', 'Ping']);
    expect(data.rows[0]).toEqual(['web-01', 'Site A', 'OK']);
  });
});
