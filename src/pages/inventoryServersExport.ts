import type { TableExportData } from '../components/ui/TableExportMenu';
import { deviceRoleLabel } from '../domain/deviceLabels';

export type ServerQuickFilter = 'all' | 'offline' | 'warning' | 'healthy';

export type ServerExportColumnKey =
  | 'hostname' | 'management_ip' | 'device_role' | 'vendor' | 'model'
  | 'site_name' | 'rack' | 'rack_unit' | 'status' | 'ping' | 'ssh' | 'department';

export interface ServerExportRecord {
  id: string;
  hostname?: string | null;
  management_ip?: string | null;
  device_role?: string | null;
  vendor?: string | null;
  model?: string | null;
  site_id?: string | null;
  site_name?: string | null;
  rack?: string | null;
  rack_unit?: string | number | null;
  status?: string | null;
  department?: string | null;
}

export interface ServerVerificationExport { ping?: boolean | number | null; ssh?: boolean | number | null; }

export interface ServerExportOptions {
  language: string;
  quickFilter: ServerQuickFilter;
  statusFilter?: string;
  vendorFilter?: string;
  siteIdFilter?: string;
  assetType?: 'server' | 'dumb_device';
  visibleColumns?: readonly ServerExportColumnKey[];
  siteNameById?: ReadonlyMap<string, string>;
  sortConfig?: { key: string; direction: 'asc' | 'desc' } | null;
  verification?: Record<string, ServerVerificationExport | undefined>;
}

const ALL_COLUMN_KEYS: readonly ServerExportColumnKey[] = [
  'hostname', 'management_ip', 'device_role', 'vendor', 'model',
  'site_name', 'rack', 'rack_unit', 'status', 'ping', 'ssh', 'department',
];

const COLUMN_HEADERS: Record<ServerExportColumnKey, { zh: string; en: string }> = {
  hostname: { zh: '主机名', en: 'Hostname' },
  management_ip: { zh: '管理 IP', en: 'Management IP' },
  device_role: { zh: '设备角色', en: 'Device role' },
  vendor: { zh: '厂商', en: 'Vendor' },
  model: { zh: '型号', en: 'Model' },
  site_name: { zh: '站点', en: 'Site' },
  rack: { zh: '机柜', en: 'Rack' },
  rack_unit: { zh: 'U 位', en: 'Rack Unit' },
  status: { zh: '状态', en: 'Status' },
  ping: { zh: 'Ping', en: 'Ping' },
  ssh: { zh: 'SSH', en: 'SSH' },
  department: { zh: '部门', en: 'Department' },
};

const STATUS_LABELS: Record<string, { zh: string; en: string }> = {
  active: { zh: '在用', en: 'Active' },
  inactive: { zh: '停用', en: 'Inactive' },
  maintenance: { zh: '维护中', en: 'Maintenance' },
  decommissioned: { zh: '已退役', en: 'Retired' },
};

const QUICK_STATUS: Record<Exclude<ServerQuickFilter, 'all'>, string> = {
  offline: 'inactive',
  warning: 'maintenance',
  healthy: 'active',
};

const display = (value: unknown, fallback = '—') =>
  value === null || value === undefined || value === '' ? fallback : String(value);
const verificationLabel = (value: boolean | number | null | undefined) =>
  value === true || value === 1 ? 'OK' : value === false || value === 0 ? 'FAIL' : '—';

export function resolveServerSiteName(
  record: Pick<ServerExportRecord, 'site_id' | 'site_name'>,
  siteNameById?: ReadonlyMap<string, string>,
): string {
  const direct = typeof record.site_name === 'string' ? record.site_name.trim() : '';
  if (direct) return direct;
  const sid = typeof record.site_id === 'string' ? record.site_id.trim() : '';
  if (sid && siteNameById) return siteNameById.get(sid) || '';
  return '';
}

export function filterInventoryServers<T extends ServerExportRecord>(
  records: T[],
  options: Pick<ServerExportOptions, 'quickFilter' | 'statusFilter' | 'vendorFilter' | 'siteIdFilter'>,
): T[] {
  return records.filter((record) => {
    if (options.statusFilter && options.statusFilter !== 'all' && record.status !== options.statusFilter) return false;
    if (options.vendorFilter && record.vendor !== options.vendorFilter) return false;
    if (options.siteIdFilter && options.siteIdFilter !== 'all' && record.site_id !== options.siteIdFilter) return false;
    return options.quickFilter === 'all' || record.status === QUICK_STATUS[options.quickFilter as Exclude<ServerQuickFilter, 'all'>];
  });
}

export function buildInventoryServersExportData(
  records: ServerExportRecord[],
  options: ServerExportOptions,
): TableExportData {
  const zh = options.language === 'zh';
  const isDumb = options.assetType === 'dumb_device';
  const requestedKeys = options.visibleColumns ? options.visibleColumns : ALL_COLUMN_KEYS;
  const activeKeys = requestedKeys.filter((key) => !isDumb || key !== 'ssh');
  const headers = activeKeys.map((key) => (zh ? COLUMN_HEADERS[key].zh : COLUMN_HEADERS[key].en));
  const filtered = filterInventoryServers(records, options);
  const sorted = options.sortConfig
    ? [...filtered].sort((left, right) => {
      const key = options.sortConfig!.key;
      const getSortVal = (row: ServerExportRecord) => (
        key === 'site_name'
          ? resolveServerSiteName(row, options.siteNameById)
          : String((row as unknown as Record<string, unknown>)[key] ?? '')
      );
      const result = getSortVal(left).localeCompare(getSortVal(right));
      return options.sortConfig!.direction === 'asc' ? result : -result;
    })
    : filtered;
  const valueFor = (record: ServerExportRecord, key: ServerExportColumnKey): string => {
    if (key === 'hostname') return display(record.hostname, 'Unknown');
    if (key === 'management_ip') return display(record.management_ip, '0.0.0.0');
    if (key === 'device_role') return deviceRoleLabel(record.device_role, zh ? 'zh' : 'en');
    if (key === 'vendor') return display(record.vendor);
    if (key === 'model') return display(record.model);
    if (key === 'site_name') return display(resolveServerSiteName(record, options.siteNameById));
    if (key === 'rack') return display(record.rack);
    if (key === 'rack_unit') {
      return record.rack_unit === null || record.rack_unit === undefined || record.rack_unit === '' ? '—' : `U${record.rack_unit}`;
    }
    if (key === 'status') {
      const status = STATUS_LABELS[record.status || 'decommissioned'] || STATUS_LABELS.decommissioned;
      return zh ? status.zh : status.en;
    }
    const verification = options.verification?.[record.id];
    if (key === 'ping') return verificationLabel(verification?.ping);
    if (key === 'ssh') return verificationLabel(verification?.ssh);
    return display(record.department);
  };
  return {
    headers,
    rows: sorted.map((record) => activeKeys.map((key) => valueFor(record, key))),
  };
}
