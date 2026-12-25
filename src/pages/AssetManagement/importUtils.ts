import type * as XLSX from 'xlsx';
import { isValidIpAddress } from './constants';

export type ManagementMethodImportRow = {
  rowNumber: number;
  assetTag: string;
  hostname: string;
  method: 'ssh' | 'netconf' | 'web' | 'http' | 'https' | 'none';
  profileName: string;
  port: string;
  path: string;
  enabled: boolean;
  credentialMode: 'inherit_asset' | 'independent';
  normalUsername: string;
  normalPassword: string;
  adminUsername: string;
  adminPassword: string;
  credentialId: string;
  adminCredentialId: string;
};

export const ASSET_INFO_SHEET_RE = /^(资产信息|asset[ _-]?(information|info|inventory|master))$/i;
export const NETWORK_ASSET_SHEET_RE = /^(网络设备|网络设备信息|network[ _-]?(devices?|equipment|assets?))$/i;
export const SERVER_ASSET_SHEET_RE = /^(服务器|服务器信息|servers?|server[ _-]?(information|assets?))$/i;
export const MANAGEMENT_ENTRY_SHEET_RE = /^(管理入口|管理方式|management[ _-]?(entries|entry|methods?)|access[ _-]?entries)$/i;
export const REMOTE_DESKTOP_PROFILE_SHEET_RE = /^(远程桌面|远程桌面配置|remote[ _-]?desktop([ _-]?(profiles?|configuration))?)$/i;
export const TELEMETRY_SUBSCRIPTION_SHEET_RE = /^(Telemetry采集|Telemetry订阅|遥测采集|telemetry[ _-]?(subscriptions?|collection))$/i;
// Backward-compatible export for older callers and imported workbooks.
export const MANAGEMENT_METHOD_SHEET_RE = MANAGEMENT_ENTRY_SHEET_RE;

export type AssetSheetType = 'network_device' | 'server';

export type RemoteDesktopProfileImportRow = {
  rowNumber: number;
  assetTag: string;
  hostname: string;
  protocol: 'rdp' | 'vnc';
  profileName: string;
  enabled: boolean;
  port: number | null;
  normalCredentialId: string;
  adminCredentialId: string;
  rdpDomain: string;
  rdpSecurityMode: 'any' | 'nla' | 'tls' | 'rdp';
  rdpCertFingerprint: string;
  clipboardEnabled: boolean;
};

export type TelemetrySubscriptionImportRow = {
  rowNumber: number;
  assetTag: string;
  profileId: string;
  collectorId: string;
  tlsProfileId: string;
  deviceSourceAddress?: string;
  allowedSourceIps: string[];
  configEnabled: boolean;
  subscriptionName: string;
  templateId: string;
  templateVersion: number;
  intervalSeconds: number;
  pathFilters: string[];
};

export const assetTypeForSheetName = (name: string): AssetSheetType | null => {
  const normalized = name.trim();
  if (NETWORK_ASSET_SHEET_RE.test(normalized)) return 'network_device';
  if (SERVER_ASSET_SHEET_RE.test(normalized)) return 'server';
  return null;
};

export type ImportColumnMeta = { colLetter: string; header: string };
export type ImportRowOrigin = { sheet: string; excelRow: number; columnsByField: Record<string, ImportColumnMeta> };

export const ASSET_FIELD_LABELS: Record<string, { zh: string; en: string }> = {
  asset_tag: { zh: '资产编号', en: 'Asset Tag' },
  hostname: { zh: '主机名', en: 'Hostname' },
  management_ip: { zh: '管理 IP', en: 'Management IP' },
  business_ip: { zh: '业务 IP', en: 'Business IP' },
  mac_address: { zh: 'MAC 地址', en: 'MAC Address' },
  asset_type: { zh: '资产类型', en: 'Asset Type' },
  vendor: { zh: '厂商', en: 'Vendor' },
  platform: { zh: '平台', en: 'Platform' },
  model: { zh: '型号', en: 'Model' },
  serial_number: { zh: '序列号', en: 'Serial Number' },
  site_id: { zh: '站点/数据中心', en: 'Site/Datacenter' },
  datacenter: { zh: '站点/数据中心', en: 'Site/Datacenter' },
  rack: { zh: '机柜', en: 'Rack' },
  rack_id: { zh: '机柜', en: 'Rack' },
  rack_unit: { zh: '起始 U 位', en: 'Rack Unit' },
  planned_start_u: { zh: '起始 U 位', en: 'Planned Start U' },
  u_height: { zh: '设备高度 (U)', en: 'U Height' },
  device_role: { zh: '设备角色', en: 'Device Role' },
  device_category: { zh: '设备类别', en: 'Device Category' },
  function: { zh: '网络功能', en: 'Function' },
  zone: { zh: '安全区域', en: 'Zone' },
  status: { zh: '在线状态', en: 'Status' },
  lifecycle_status: { zh: '生命周期状态', en: 'Lifecycle Status' },
  asset_origin: { zh: '设备来源', en: 'Asset Origin' },
  takeover_exempt_reason: { zh: '免上收原因', en: 'Takeover Exemption Reason' },
  connection_method: { zh: '管理协议', en: 'Connection Method' },
  management_port: { zh: '管理端口', en: 'Management Port' },
  ssh_algorithm_profile: { zh: 'SSH 算法策略', en: 'SSH Algorithm Profile' },
  normal_username: { zh: '普通用户名', en: 'Normal Username' },
  normal_password: { zh: '普通密码', en: 'Normal Password' },
  admin_username: { zh: '特权用户名', en: 'Admin Username' },
  admin_password: { zh: '特权密码', en: 'Admin Password' },
  enable_password: { zh: 'Enable 密码', en: 'Enable Password' },
  credential_id: { zh: '绑定普通凭据', en: 'Normal Credential' },
  admin_credential_id: { zh: '绑定特权凭据', en: 'Admin Credential' },
  snmp_port: { zh: 'SNMP 端口', en: 'SNMP Port' },
  snmp_community: { zh: 'SNMP 社区名', en: 'SNMP Community' },
  snmp_credential_name: { zh: 'SNMP 凭据名称', en: 'SNMP Credential Name' },
  snmp_credential_id: { zh: 'SNMP 凭据 ID', en: 'SNMP Credential ID' },
  purchase_date: { zh: '采购日期', en: 'Purchase Date' },
  warranty_expiry: { zh: '过保日期', en: 'Warranty Expiry' },
  power_watts: { zh: '额定功率', en: 'Power (W)' },
  tag_codes: { zh: '标签', en: 'Tags' },
  web_profiles: { zh: '管理入口 (Web)', en: 'Web Management Profiles' },
  remote_desktop_profiles: { zh: '远程桌面配置', en: 'Remote Desktop Profiles' },
  telemetry_config: { zh: 'Telemetry 采集配置', en: 'Telemetry Config' },
};

export const colIndexToExcelLetter = (index: number): string => {
  let n = Math.max(0, Math.floor(index));
  let letters = '';
  do {
    letters = String.fromCharCode(65 + (n % 26)) + letters;
    n = Math.floor(n / 26) - 1;
  } while (n >= 0);
  return letters;
};

const excelLetterToColIndex = (letters: string): number => {
  let idx = 0;
  const upper = letters.toUpperCase();
  for (let i = 0; i < upper.length; i += 1) {
    idx = idx * 26 + (upper.charCodeAt(i) - 64);
  }
  return idx - 1;
};

const resolveSheetHeaderCells = (
  worksheet: XLSX.WorkSheet | undefined,
  fallbackHeaders: string[],
): { headerRow: number; headers: Array<{ colLetter: string; header: string }> } => {
  const ref = typeof worksheet?.['!ref'] === 'string' ? worksheet['!ref'].trim() : '';
  const match = ref.match(/^([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?$/i);
  if (match && worksheet) {
    const startCol = excelLetterToColIndex(match[1]);
    const headerRow = Math.max(1, Number.parseInt(match[2], 10));
    const endCol = match[3] ? excelLetterToColIndex(match[3]) : startCol;
    const headers: Array<{ colLetter: string; header: string }> = [];
    for (let c = startCol; c <= endCol; c += 1) {
      const colLetter = colIndexToExcelLetter(c);
      const cell = worksheet[`${colLetter}${headerRow}`] as XLSX.CellObject | undefined;
      const rawVal = cell?.w ?? cell?.v ?? '';
      const header = String(rawVal).trim();
      if (header) headers.push({ colLetter, header });
    }
    if (headers.length > 0) return { headerRow, headers };
  }
  return {
    headerRow: 1,
    headers: fallbackHeaders.map((header, idx) => ({ colLetter: colIndexToExcelLetter(idx), header: String(header).trim() })),
  };
};

export const buildColumnMetaMap = (
  worksheet: XLSX.WorkSheet | undefined,
  fallbackHeaders: string[],
  colMap: Record<string, string>,
  normalizeHeader: (header: string) => string,
): { headerRow: number; columnsByField: Record<string, ImportColumnMeta> } => {
  const { headerRow, headers } = resolveSheetHeaderCells(worksheet, fallbackHeaders);
  const columnsByField: Record<string, ImportColumnMeta> = {};
  headers.forEach(({ colLetter, header }) => {
    const field = colMap[normalizeHeader(header)];
    if (field && !columnsByField[field]) {
      columnsByField[field] = { colLetter, header };
    }
  });
  return { headerRow, columnsByField };
};

const buildHeaderMetaByTitle = (
  worksheet: XLSX.WorkSheet | undefined,
  fallbackHeaders: string[],
): { headerRow: number; byHeader: Map<string, ImportColumnMeta> } => {
  const { headerRow, headers } = resolveSheetHeaderCells(worksheet, fallbackHeaders);
  const byHeader = new Map<string, ImportColumnMeta>();
  headers.forEach(({ colLetter, header }) => {
    if (!byHeader.has(header)) byHeader.set(header, { colLetter, header });
  });
  return { headerRow, byHeader };
};

const formatAliasColumnRef = (
  byHeader: Map<string, ImportColumnMeta>,
  aliases: string[],
  rowNumber: number,
  fallbackLabel: string,
): string => {
  const matchedHeader = aliases.find((alias) => byHeader.has(alias));
  const meta = matchedHeader ? byHeader.get(matchedHeader) : undefined;
  if (meta) return `${meta.colLetter}列「${meta.header}」（${meta.colLetter}${rowNumber}）`;
  return `「${fallbackLabel}」`;
};

export const formatImportFieldRef = (
  field: string,
  origin: ImportRowOrigin | undefined,
  language: string,
  fallbackLabel?: string,
): string => {
  const zh = language === 'zh';
  const cleanField = String(field || '').trim();
  const baseField = cleanField.split(/[.\[]/, 1)[0] || cleanField;
  const meta = origin?.columnsByField[cleanField] || origin?.columnsByField[baseField];
  if (meta && origin) {
    return zh
      ? `${meta.colLetter}列「${meta.header}」（${meta.colLetter}${origin.excelRow}）`
      : `column ${meta.colLetter} "${meta.header}" (${meta.colLetter}${origin.excelRow})`;
  }
  const label = fallbackLabel || ASSET_FIELD_LABELS[baseField]?.[zh ? 'zh' : 'en'] || cleanField;
  if (!label) return '';
  return zh ? `「${label}」` : `"${label}"`;
};

export const MAX_IMPORT_ERROR_DETAILS = 20;

export const limitImportErrorDetails = (details: ReadonlyArray<string>, zh: boolean, limit = MAX_IMPORT_ERROR_DETAILS): string[] => {
  if (details.length <= limit) return [...details];
  const remaining = details.length - limit;
  return [
    ...details.slice(0, limit),
    zh ? `另有 ${remaining} 条错误未展开` : `${remaining} more error(s) not shown`,
  ];
};

export const normalizeImportHeader = (header: string): string => header.trim().replace(/\s*\*+\s*$/, '').trim();

const HEADER_ALIASES: Record<string, string[]> = {
  assetTag: ['资产编号（手工填写）', '资产编号（关联键）', '资产编号', 'Asset Tag (manual)', 'Asset Tag (link key)', 'Asset Tag', 'asset_tag'],
  hostname: ['主机名（手工填写/核对）', '主机名（自动带出/仅核对）', '主机名（仅核对）', '主机名（核对）', '主机名', 'Hostname (manual/check)', 'Hostname (auto/check)', 'Hostname (check)', 'Hostname', 'hostname'],
  method: ['管理协议（每行一个）', '管理协议（SSH/NETCONF/HTTP/HTTPS/NONE）', '管理协议（SSH/HTTP/HTTPS/NONE）', '管理协议', '管理方式', '协议', 'Management Protocol (one per row)', 'Management Protocol (SSH/NETCONF/HTTP/HTTPS/NONE)', 'Management Protocol (SSH/HTTP/HTTPS/NONE)', 'Management Method', 'Method', 'Protocol'],
  profileName: ['入口显示名称（仅展示）', '登录方式（可不填）', '入口名称', '名称', 'Entry Display Name (label only)', 'Login Method (optional)', 'Entry Name', 'Profile Name', 'Name'],
  port: ['端口（可留空自动默认）', '端口（可留空）', '端口', 'Port (blank = default)', 'Port'],
  path: ['登录路径（Web填写，如 /login）', '登录路径（仅 HTTP/HTTPS）', '登录路径', '路径', 'Login Path (Web only)', 'Login Path (HTTP/HTTPS only)', 'Login Path', 'Path'],
  enabled: ['是否启用', '启用', 'Enabled'],
  credentialMode: ['凭据模式（默认继承资产）', '凭据模式', 'Credential Mode (default: inherit asset)', 'Credential Mode'],
  normalUsername: ['普通用户（可选）', '普通用户', 'Normal User (optional)', 'Normal User', 'normal_username'],
  normalPassword: ['普通密码（不建议填写）', '普通密码', 'Normal Password (avoid)', 'Normal Password', 'normal_password'],
  adminUsername: ['特权用户（可选）', '特权用户', 'Admin User (optional)', 'Admin User', 'admin_username'],
  adminPassword: ['特权密码（不建议填写）', '特权密码', 'Admin Password (avoid)', 'Admin Password', 'admin_password'],
  credentialId: ['绑定凭据（推荐）', '绑定凭据', 'Credential ID (recommended)', 'Credential', 'credential_id'],
  adminCredentialId: ['绑定特权凭据（推荐）', '绑定特权凭据', 'Admin Credential ID (recommended)', 'Admin Credential', 'admin_credential_id'],
};

const cellValue = (row: Record<string, unknown>, field: keyof typeof HEADER_ALIASES): string => {
  const alias = HEADER_ALIASES[field].find(header => Object.prototype.hasOwnProperty.call(row, header));
  return alias ? String(row[alias] ?? '').trim() : '';
};

const normalizeMethod = (value: string): ManagementMethodImportRow['method'] | null => {
  const normalized = value.trim().toLowerCase();
  if (normalized === 'ssh') return 'ssh';
  if (normalized === 'netconf') return 'netconf';
  if (normalized === 'http') return 'http';
  if (normalized === 'https') return 'https';
  if (['web', 'web管理', 'web管理入口', 'web management', 'web only', '仅 web（http/https）', '仅web（http/https）'].includes(normalized)) return 'web';
  if (['none', '无', '不启用'].includes(normalized)) return 'none';
  return null;
};

const normalizeProfileLabel = (value: string): string => value.trim().toLowerCase().replace(/\s+/g, '');

// The entry label is display-only, but it still needs to describe the
// selected protocol. Keep the generic Web label accepted for older files;
// the downloadable template now narrows the Excel list to the matching label.
const MANAGEMENT_PROFILE_LABELS: Record<ManagementMethodImportRow['method'], string[]> = {
  ssh: ['命令行管理', 'ssh终端 + web ssh', 'ssh终端/web ssh', 'web ssh', 'cli management', 'cli management entry', 'ssh terminal + web ssh',],
  netconf: ['netconf管理', 'netconf management'],
  web: ['web管理', 'web管理入口', 'web management', 'web management entry'],
  http: ['http管理', 'web管理', 'web管理入口', 'http management', 'web management', 'web management entry'],
  https: ['https管理', 'web管理', 'web管理入口', 'https management', 'web management', 'web management entry'],
  none: ['无登录入口', 'no login entry'],
};

const MANAGEMENT_PROFILE_DEFAULT_LABEL: Record<ManagementMethodImportRow['method'], string> = {
  ssh: '命令行管理',
  netconf: 'NETCONF管理',
  web: 'Web管理',
  http: 'HTTP管理',
  https: 'HTTPS管理',
  none: '无登录入口',
};

const isCompatibleManagementProfile = (
  method: ManagementMethodImportRow['method'],
  profileName: string,
): boolean => {
  if (!profileName) return true;
  const accepted = MANAGEMENT_PROFILE_LABELS[method].map(normalizeProfileLabel);
  return accepted.includes(normalizeProfileLabel(profileName));
};

const normalizeEnabled = (value: string): boolean => { if (!value) return true; return !['0', 'false', 'no', 'n', '否', '禁用'].includes(value.trim().toLowerCase()); };

const REMOTE_DESKTOP_HEADER_ALIASES: Record<keyof Omit<RemoteDesktopProfileImportRow, 'rowNumber' | 'enabled' | 'clipboardEnabled' | 'port' | 'protocol' | 'rdpSecurityMode'>, string[]> = {
  assetTag: ['资产编号 *', '资产编号（关联键）', '资产编号', 'Asset Tag *', 'Asset Tag (link key)', 'Asset Tag', 'asset_tag'],
  hostname: ['主机名 *', '主机名（关联键）', '主机名', 'Hostname *', 'Hostname (link key)', 'Hostname', 'hostname'],
  profileName: ['配置名称', '入口名称', 'Profile Name', 'Entry Name', 'Name'],
  // Preserve older workbooks that explicitly overrode remote desktop credentials.
  normalCredentialId: ['远程桌面普通凭据 ID（可选覆盖）', '绑定普通凭据 ID', '绑定普通凭据ID（可留空继承资产）', '普通凭据 ID', '普通凭据ID', '普通凭据（ID）', 'Remote Desktop Normal Credential ID (optional override)', 'Normal Credential ID', 'Credential ID'],
  adminCredentialId: ['远程桌面管理员凭据 ID（可选覆盖）', '绑定管理员凭据 ID', '绑定管理员凭据ID（可选）', '管理员凭据 ID', '管理员凭据ID', '管理员凭据（ID）', 'Remote Desktop Admin Credential ID (optional override)', 'Admin Credential ID', 'Admin Credential'],
  rdpDomain: ['RDP 域（可选）', 'RDP 域', 'RDP域', 'RDP Domain', 'Domain'],
  rdpCertFingerprint: ['RDP 证书 SHA-256 指纹（可选）', 'RDP 证书 SHA-256 指纹', 'RDP证书指纹', 'RDP Certificate SHA-256 Fingerprint', 'Certificate Fingerprint'],
};

const REMOTE_DESKTOP_SCALAR_HEADERS: Record<'protocol' | 'enabled' | 'port' | 'rdpSecurityMode' | 'clipboardEnabled', string[]> = {
  protocol: ['远程桌面协议 *', '远程桌面协议（RDP/VNC）', '远程桌面协议', '协议', 'Protocol *', 'Protocol (RDP/VNC)', 'Remote Desktop Protocol *', 'Remote Desktop Protocol', 'Protocol'],
  enabled: ['是否启用', '启用', 'Enabled'],
  port: ['端口（可留空用默认值）', '端口（可留空）', '端口', 'Port (blank = default)', 'Port'],
  rdpSecurityMode: ['RDP 安全模式（可留空默认 NLA）', 'RDP 安全模式', 'RDP安全模式', 'RDP Security Mode (blank = NLA)', 'RDP Security Mode'],
  clipboardEnabled: ['允许剪贴板', '是否允许剪贴板', '剪贴板启用', 'Clipboard Enabled', 'Allow Clipboard'],
};

const remoteDesktopCellValue = (
  row: Record<string, unknown>,
  aliases: string[],
): string => {
  const header = aliases.find(candidate => Object.prototype.hasOwnProperty.call(row, candidate));
  return header ? String(row[header] ?? '').trim() : '';
};

const normalizeRemoteDesktopProtocol = (value: string): 'rdp' | 'vnc' | null => {
  const normalized = value.trim().toLowerCase();
  if (normalized === 'rdp' || normalized === '远程桌面（rdp）') return 'rdp';
  if (normalized === 'vnc' || normalized === '虚拟网络计算（vnc）') return 'vnc';
  return null;
};

const normalizeRdpSecurityMode = (value: string): RemoteDesktopProfileImportRow['rdpSecurityMode'] | null => {
  const normalized = value.trim().toLowerCase();
  if (!normalized || normalized === 'nla') return 'nla';
  if (normalized === 'any' || normalized === '自动') return 'any';
  if (normalized === 'tls') return 'tls';
  if (normalized === 'rdp') return 'rdp';
  return null;
};

const normalizeOptionalBoolean = (value: string): boolean => {
  if (!value) return false;
  return !['0', 'false', 'no', 'n', '否', '禁用', '关闭'].includes(value.trim().toLowerCase());
};

const TELEMETRY_HEADERS = {
  assetTag: ['资产编号 *', '资产编号', 'Asset Tag *', 'Asset Tag', 'asset_tag'],
  profileId: ['协议档 ID *', '协议档ID *', '协议档 ID', 'Profile ID', 'profile_id'],
  collectorId: ['采集器 ID *', '采集器ID *', '采集器 ID', 'Collector ID', 'collector_id'],
  tlsProfileId: ['TLS 配置 ID *', 'TLS配置ID *', 'TLS 配置 ID', 'TLS Profile ID', 'tls_profile_id'],
  deviceSourceAddress: ['设备上送源 IP（可选）', '设备上送源IP（可选）', '设备上送源 IP', 'Device Source IP', 'device_source_address'],
  allowedSourceIps: ['接收端允许来源 IP *', '接收端允许来源IP *', '接收端允许来源 IP（可选）', '接收端允许来源 IP', '允许来源 IP *', '允许来源IP *', '允许来源 IP', 'Receiver Allowed Source IPs', 'Allowed Source IPs', 'allowed_sources'],
  configEnabled: ['启用设备配置', '设备配置启用', 'Config Enabled'],
  subscriptionName: ['订阅名称 *', '订阅名称', 'Subscription Name *', 'Subscription Name'],
  templateId: ['模板 ID *', '模板ID *', '模板 ID', 'Template ID', 'template_id'],
  templateVersion: ['模板版本 *', '模板版本', 'Template Version', 'template_version'],
  intervalSeconds: ['周期秒 *', '采样周期秒 *', '采样周期（秒）*', 'Interval Seconds', 'interval_seconds'],
  pathFilters: ['采集路径（可选）', '采集路径', 'Path Filters', 'path_filters'],
} satisfies Record<string, string[]>;

const normalizeTelemetryConfigEnabled = (value: string): boolean => {
  if (!value.trim()) return false;
  return !['0', 'false', 'no', 'n', 'off', '否', '禁用', '关闭', '停用'].includes(value.trim().toLowerCase());
};

const telemetryCell = (row: Record<string, unknown>, field: keyof typeof TELEMETRY_HEADERS): string => {
  const header = TELEMETRY_HEADERS[field].find((candidate) => Object.prototype.hasOwnProperty.call(row, candidate));
  return header ? String(row[header] ?? '').trim() : '';
};

export async function parseTelemetrySubscriptionSheet(
  worksheet: XLSX.WorkSheet,
): Promise<{ rows: TelemetrySubscriptionImportRow[]; errors: string[] }> {
  const XLSX = await import('xlsx');
  const rawRows = XLSX.utils.sheet_to_json<Record<string, unknown>>(worksheet, { defval: '' });
  const { headerRow, byHeader } = buildHeaderMetaByTitle(worksheet, Object.keys(rawRows[0] || {}));
  const rows: TelemetrySubscriptionImportRow[] = [];
  const errors: string[] = [];
  rawRows.forEach((raw, index) => {
    const rowNumber = headerRow + index + 1;
    const values = {
      assetTag: telemetryCell(raw, 'assetTag'),
      profileId: telemetryCell(raw, 'profileId'),
      collectorId: telemetryCell(raw, 'collectorId'),
      tlsProfileId: telemetryCell(raw, 'tlsProfileId'),
      deviceSourceAddress: telemetryCell(raw, 'deviceSourceAddress'),
      subscriptionName: telemetryCell(raw, 'subscriptionName'),
      templateId: telemetryCell(raw, 'templateId'),
      templateVersion: telemetryCell(raw, 'templateVersion'),
      intervalSeconds: telemetryCell(raw, 'intervalSeconds'),
    };
    if (Object.values(values).every((value) => !value)) return;
    const labels = {
      assetTag: '资产编号', profileId: '协议档 ID', collectorId: '采集器 ID', tlsProfileId: 'TLS 配置 ID',
      subscriptionName: '订阅名称', templateId: '模板 ID', templateVersion: '模板版本', intervalSeconds: '采样周期',
    } as const;
    const required = ['assetTag', 'profileId', 'collectorId', 'tlsProfileId', 'subscriptionName', 'templateId', 'templateVersion', 'intervalSeconds'] as const;
    const missing = required.filter((key) => !values[key]);
    if (missing.length) {
      errors.push(`Telemetry 采集第 ${rowNumber} 行：缺少必填字段 ${missing.map((key) => formatAliasColumnRef(byHeader, TELEMETRY_HEADERS[key], rowNumber, labels[key])).join('、')}`);
      return;
    }
    const rowErrors: string[] = [];
    const templateVersion = Number(values.templateVersion);
    const intervalSeconds = Number(values.intervalSeconds);
    if (!Number.isInteger(templateVersion) || templateVersion < 1) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, TELEMETRY_HEADERS.templateVersion, rowNumber, '模板版本')} 必须为正整数`);
    }
    if (!Number.isInteger(intervalSeconds) || intervalSeconds < 5 || intervalSeconds > 86400) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, TELEMETRY_HEADERS.intervalSeconds, rowNumber, '采样周期')} 必须是 5 到 86400 秒的整数`);
    }
    if (values.deviceSourceAddress && !isValidIpAddress(values.deviceSourceAddress)) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, TELEMETRY_HEADERS.deviceSourceAddress, rowNumber, '设备上送源 IP')} 格式不正确`);
    }
    const allowedSourceIps = parseList(telemetryCell(raw, 'allowedSourceIps'));
    if (!allowedSourceIps.length) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, TELEMETRY_HEADERS.allowedSourceIps, rowNumber, '接收端允许来源 IP')} 至少填写一个白名单地址`);
    } else if (allowedSourceIps.some((ip) => !isValidIpAddress(ip))) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, TELEMETRY_HEADERS.allowedSourceIps, rowNumber, '接收端允许来源 IP')} 存在无效地址`);
    }
    if (rowErrors.length > 0) {
      errors.push(`Telemetry 采集第 ${rowNumber} 行：${rowErrors.join('；')}`);
      return;
    }
    rows.push({
      rowNumber,
      assetTag: values.assetTag,
      profileId: values.profileId,
      collectorId: values.collectorId,
      tlsProfileId: values.tlsProfileId,
      deviceSourceAddress: values.deviceSourceAddress,
      allowedSourceIps,
      configEnabled: normalizeTelemetryConfigEnabled(telemetryCell(raw, 'configEnabled')),
      subscriptionName: values.subscriptionName,
      templateId: values.templateId,
      templateVersion,
      intervalSeconds,
      pathFilters: parseList(telemetryCell(raw, 'pathFilters')),
    });
  });
  return { rows, errors };
}

function parseList(value: string): string[] {
  return [...new Set(value.split(/[\n,;]+/).map((item) => item.trim()).filter(Boolean))];
}

export function mergeTelemetrySubscriptions(
  assets: Record<string, any>[],
  subscriptions: TelemetrySubscriptionImportRow[],
): { assets: Record<string, any>[]; errors: string[] } {
  const errors: string[] = [];
  const byAssetTag = new Map<string, Record<string, any>>();
  assets.forEach((asset) => { const tag = String(asset.asset_tag || '').trim().toLowerCase(); if (tag) byAssetTag.set(tag, asset); });
  const grouped = new Map<Record<string, any>, TelemetrySubscriptionImportRow[]>();
  subscriptions.forEach((subscription) => {
    const asset = byAssetTag.get(subscription.assetTag.toLowerCase());
    if (!asset) {
      errors.push(`Telemetry 采集第 ${subscription.rowNumber} 行：找不到资产编号 ${subscription.assetTag}`);
      return;
    }
    const vendor = String(asset.vendor || '').toLowerCase();
    if (asset.asset_type !== 'network_device' || (!vendor.includes('huawei') && !vendor.includes('h3c'))) {
      errors.push(`${subscription.assetTag}：首发 Telemetry 只允许关联华为或华三网络设备`);
      return;
    }
    const existing = grouped.get(asset) || [];
    const config = existing[0];
    if (config && (
      config.profileId !== subscription.profileId
      || config.collectorId !== subscription.collectorId
      || config.tlsProfileId !== subscription.tlsProfileId
      || config.deviceSourceAddress !== subscription.deviceSourceAddress
      || config.configEnabled !== subscription.configEnabled
      || config.allowedSourceIps.join(',') !== subscription.allowedSourceIps.join(',')
    )) {
      errors.push(`${subscription.assetTag}：同一设备的 Telemetry 协议档、采集器、TLS、设备上送源 IP、接收端允许来源 IP 和启用状态必须一致`);
      return;
    }
    if (existing.some((item) => item.subscriptionName.toLowerCase() === subscription.subscriptionName.toLowerCase())) {
      errors.push(`${subscription.assetTag}：存在重复的 Telemetry 订阅名称“${subscription.subscriptionName}”`);
      return;
    }
    existing.push(subscription);
    grouped.set(asset, existing);
  });
  grouped.forEach((items, asset) => {
    const config = items[0];
    asset.telemetry_config = {
      profile_id: config.profileId,
      collector_id: config.collectorId,
      tls_profile_id: config.tlsProfileId,
      device_source_address: config.deviceSourceAddress || null,
      allowed_sources: config.allowedSourceIps,
      enabled: config.configEnabled,
      revision: 1,
      subscriptions: items.map((item) => ({
        name: item.subscriptionName,
        template_id: item.templateId,
        template_version: item.templateVersion,
        interval_seconds: item.intervalSeconds,
        path_filters: item.pathFilters,
      })),
    };
  });
  return { assets, errors };
}

export async function parseRemoteDesktopProfileSheet(
  worksheet: XLSX.WorkSheet,
): Promise<{ rows: RemoteDesktopProfileImportRow[]; errors: string[] }> {
  const XLSX = await import('xlsx');
  const rawRows = XLSX.utils.sheet_to_json<Record<string, unknown>>(worksheet, { defval: '' });
  const { headerRow, byHeader } = buildHeaderMetaByTitle(worksheet, Object.keys(rawRows[0] || {}));
  const rows: RemoteDesktopProfileImportRow[] = [];
  const errors: string[] = [];
  rawRows.forEach((raw, index) => {
    const rowNumber = headerRow + index + 1;
    const assetTag = remoteDesktopCellValue(raw, REMOTE_DESKTOP_HEADER_ALIASES.assetTag);
    const hostname = remoteDesktopCellValue(raw, REMOTE_DESKTOP_HEADER_ALIASES.hostname);
    const protocolValue = remoteDesktopCellValue(raw, REMOTE_DESKTOP_SCALAR_HEADERS.protocol);
    if (!assetTag && !hostname && !protocolValue) return;
    const rowErrors: string[] = [];
    if (!assetTag && !hostname) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, REMOTE_DESKTOP_HEADER_ALIASES.assetTag, rowNumber, '资产编号')} 与 ${formatAliasColumnRef(byHeader, REMOTE_DESKTOP_HEADER_ALIASES.hostname, rowNumber, '主机名')} 至少填写一项`);
    }
    const protocol = normalizeRemoteDesktopProtocol(protocolValue);
    if (!protocol) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, REMOTE_DESKTOP_SCALAR_HEADERS.protocol, rowNumber, '远程桌面协议')} 必须填写 RDP 或 VNC`);
    }
    const portValue = remoteDesktopCellValue(raw, REMOTE_DESKTOP_SCALAR_HEADERS.port);
    const port = portValue ? Number(portValue) : null;
    if (port !== null && (!Number.isInteger(port) || port < 1 || port > 65535)) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, REMOTE_DESKTOP_SCALAR_HEADERS.port, rowNumber, '端口')} 必须是 1 到 65535 的整数`);
    }
    const rdpSecurityMode = normalizeRdpSecurityMode( remoteDesktopCellValue(raw, REMOTE_DESKTOP_SCALAR_HEADERS.rdpSecurityMode), );
    if (!rdpSecurityMode) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, REMOTE_DESKTOP_SCALAR_HEADERS.rdpSecurityMode, rowNumber, 'RDP 安全模式')} 必须是 any、nla、tls 或 rdp`);
    }
    const rdpCertFingerprint = remoteDesktopCellValue(raw, REMOTE_DESKTOP_HEADER_ALIASES.rdpCertFingerprint).replace(/\s+/g, '').toUpperCase();
    if (protocol === 'rdp' && rdpCertFingerprint && !/^[0-9A-F]{64}$/.test(rdpCertFingerprint)) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, REMOTE_DESKTOP_HEADER_ALIASES.rdpCertFingerprint, rowNumber, 'RDP 证书 SHA-256 指纹')} 必须是 64 位十六进制 SHA-256 值`);
    }
    if (rowErrors.length > 0 || !protocol || !rdpSecurityMode) {
      errors.push(`远程桌面第 ${rowNumber} 行：${rowErrors.join('；')}`);
      return;
    }
    rows.push({
      rowNumber,
      assetTag,
      hostname,
      protocol,
      profileName: remoteDesktopCellValue(raw, REMOTE_DESKTOP_HEADER_ALIASES.profileName),
      enabled: normalizeEnabled(remoteDesktopCellValue(raw, REMOTE_DESKTOP_SCALAR_HEADERS.enabled)),
      port,
      normalCredentialId: remoteDesktopCellValue(raw, REMOTE_DESKTOP_HEADER_ALIASES.normalCredentialId),
      adminCredentialId: remoteDesktopCellValue(raw, REMOTE_DESKTOP_HEADER_ALIASES.adminCredentialId),
      rdpDomain: remoteDesktopCellValue(raw, REMOTE_DESKTOP_HEADER_ALIASES.rdpDomain),
      rdpSecurityMode,
      rdpCertFingerprint: protocol === 'rdp' ? rdpCertFingerprint : '',
      clipboardEnabled: normalizeOptionalBoolean(remoteDesktopCellValue(raw, REMOTE_DESKTOP_SCALAR_HEADERS.clipboardEnabled)),
    });
  });
  return { rows, errors };
}

export function mergeRemoteDesktopProfiles(
  assets: Record<string, any>[],
  profiles: RemoteDesktopProfileImportRow[],
): { assets: Record<string, any>[]; errors: string[] } {
  const errors: string[] = [];
  const byAssetTag = new Map<string, Record<string, any>>();
  const byHostname = new Map<string, Record<string, any>>();
  assets.forEach(asset => {
    const assetTag = String(asset.asset_tag || '').trim().toLowerCase();
    const hostname = String(asset.hostname || '').trim().toLowerCase();
    if (assetTag) byAssetTag.set(assetTag, asset);
    if (hostname) byHostname.set(hostname, asset);
  });
  const grouped = new Map<Record<string, any>, RemoteDesktopProfileImportRow[]>();
  profiles.forEach(profile => {
    const asset = (profile.assetTag && byAssetTag.get(profile.assetTag.toLowerCase())) || (profile.hostname && byHostname.get(profile.hostname.toLowerCase()));
    if (!asset) {
      errors.push(`远程桌面第 ${profile.rowNumber} 行：找不到对应资产 ${profile.assetTag || profile.hostname}`);
      return;
    }
    const existing = grouped.get(asset) || [];
    if (existing.some(item => item.protocol === profile.protocol)) {
      errors.push(`${asset.asset_tag || asset.hostname}：远程桌面配置中存在重复的 ${profile.protocol.toUpperCase()} 行`);
      return;
    }
    existing.push(profile);
    grouped.set(asset, existing);
  });
  grouped.forEach((assetProfiles, asset) => {
    asset.remote_desktop_profiles = assetProfiles.map(profile => ({
      protocol: profile.protocol,
      profile_name: profile.profileName,
      enabled: profile.enabled,
      port: profile.port,
      normal_credential_id: profile.normalCredentialId || null,
      admin_credential_id: profile.adminCredentialId || null,
      rdp_domain: profile.rdpDomain,
      rdp_security_mode: profile.rdpSecurityMode,
      rdp_cert_fingerprint: profile.rdpCertFingerprint,
      clipboard_enabled: profile.clipboardEnabled,
    }));
  });
  return { assets, errors };
}

const normalizeCredentialMode = (value: string): 'inherit_asset' | 'independent' => {
  const normalized = value.trim().toLowerCase();
  return ['独立凭据', '独立web凭据', 'independent', 'override'].includes(normalized) ? 'independent' : 'inherit_asset';
};

export async function parseManagementMethodSheet(
  worksheet: XLSX.WorkSheet,
  fallbackAssets?: Array<{ asset_tag?: string; hostname?: string }>,
): Promise<{ rows: ManagementMethodImportRow[]; errors: string[] }> {
  const XLSX = await import('xlsx');
  const rawRows = XLSX.utils.sheet_to_json<Record<string, unknown>>(worksheet, { defval: '' });
  const { headerRow, byHeader } = buildHeaderMetaByTitle(worksheet, Object.keys(rawRows[0] || {}));
  const rows: ManagementMethodImportRow[] = [];
  const errors: string[] = [];
  rawRows.forEach((raw, index) => {
    const rowNumber = headerRow + index + 1;
    let assetTag = cellValue(raw, 'assetTag');
    let hostname = cellValue(raw, 'hostname');
    const methodValue = cellValue(raw, 'method');
    if (!assetTag && !hostname && !methodValue) return;
    if (!assetTag && !hostname) {
      // Downloaded templates re-saved by openpyxl strip cached values from Excel formulas
      // in A2:B2000. When the cell carries an uncalculated formula, resolve identity from
      // the parsed asset sheets in the exact same row order and skip trailing template rows.
      const cellA = worksheet[`A${rowNumber}`] as XLSX.CellObject | undefined;
      const cellB = worksheet[`B${rowNumber}`] as XLSX.CellObject | undefined;
      const hasUncalculatedFormula = Boolean((cellA?.f && cellA?.v == null) || (cellB?.f && cellB?.v == null));
      if (hasUncalculatedFormula && fallbackAssets) {
        const matchedAsset = fallbackAssets[index];
        if (!matchedAsset) {
          return;
        }
        assetTag = String(matchedAsset.asset_tag || '').trim();
        hostname = String(matchedAsset.hostname || '').trim();
      }
      if (!assetTag && !hostname) {
        errors.push(`管理入口第 ${rowNumber} 行：${formatAliasColumnRef(byHeader, HEADER_ALIASES.assetTag, rowNumber, '资产编号')} 与 ${formatAliasColumnRef(byHeader, HEADER_ALIASES.hostname, rowNumber, '主机名')} 至少填写一项`);
        return;
      }
    }
    const method = normalizeMethod(methodValue);
    if (!method) {
      errors.push(`管理入口第 ${rowNumber} 行 ${formatAliasColumnRef(byHeader, HEADER_ALIASES.method, rowNumber, '管理协议')}：不支持的管理方式“${methodValue || '空'}”`);
      return;
    }
    const rowErrors: string[] = [];
    const profileName = cellValue(raw, 'profileName');
    if (!isCompatibleManagementProfile(method, profileName)) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, HEADER_ALIASES.profileName, rowNumber, '入口显示名称')}：协议“${methodValue}”的入口显示名称应为“${MANAGEMENT_PROFILE_DEFAULT_LABEL[method]}”，当前为“${profileName}”`);
    }
    const path = cellValue(raw, 'path');
    if (path && ['ssh', 'netconf', 'none'].includes(method)) {
      rowErrors.push(`${formatAliasColumnRef(byHeader, HEADER_ALIASES.path, rowNumber, '登录路径')}：协议“${methodValue}”不应填写登录路径“${path}”，请留空`);
    }
    if (rowErrors.length > 0) {
      errors.push(`管理入口第 ${rowNumber} 行：${rowErrors.join('；')}`);
      return;
    }
    rows.push({
      rowNumber,
      assetTag,
      hostname,
      method,
      profileName,
      port: cellValue(raw, 'port'),
      path,
      enabled: normalizeEnabled(cellValue(raw, 'enabled')),
      credentialMode: normalizeCredentialMode(cellValue(raw, 'credentialMode')),
      normalUsername: cellValue(raw, 'normalUsername'),
      normalPassword: cellValue(raw, 'normalPassword'),
      adminUsername: cellValue(raw, 'adminUsername'),
      adminPassword: cellValue(raw, 'adminPassword'),
      credentialId: cellValue(raw, 'credentialId'),
      adminCredentialId: cellValue(raw, 'adminCredentialId'),
    });
  });
  return { rows, errors };
}

export function mergeManagementMethods(
  assets: Record<string, any>[],
  methods: ManagementMethodImportRow[],
  options: { requireEntryForAllAssets?: boolean; defaultSshForMissingAssets?: boolean } = {},
): { assets: Record<string, any>[]; errors: string[] } {
  const errors: string[] = [];
  const byAssetTag = new Map<string, Record<string, any>>();
  const byHostname = new Map<string, Record<string, any>>();
  assets.forEach(asset => {
    const assetTag = String(asset.asset_tag || '').trim().toLowerCase();
    const hostname = String(asset.hostname || '').trim().toLowerCase();
    if (assetTag) byAssetTag.set(assetTag, asset);
    if (hostname) byHostname.set(hostname, asset);
  });
  const grouped = new Map<Record<string, any>, ManagementMethodImportRow[]>();
  methods.forEach(method => {
    const asset = (method.assetTag && byAssetTag.get(method.assetTag.toLowerCase())) || (method.hostname && byHostname.get(method.hostname.toLowerCase()));
    if (!asset) {
      errors.push(`管理入口第 ${method.rowNumber} 行：找不到对应资产 ${method.assetTag || method.hostname}`);
      return;
    }
    const existing = grouped.get(asset) || [];
    existing.push(method);
    grouped.set(asset, existing);
  });
  if (options.defaultSshForMissingAssets) {
    assets.forEach(asset => {
      if (!grouped.has(asset)) {
        asset.connection_method = asset.connection_method || 'ssh';
        asset.management_port = asset.management_port || '22';
        asset.web_profiles = Array.isArray(asset.web_profiles) ? asset.web_profiles : [];
      }
    });
  } else if (options.requireEntryForAllAssets) {
    assets.forEach(asset => {
      if (!grouped.has(asset)) {
        errors.push(`${asset.asset_tag || asset.hostname || '未命名资产'}：请在“管理入口”中至少配置一行；没有登录入口时填写 NONE`);
      }
    });
  }
  grouped.forEach((assetMethods, asset) => {
    const terminalMethods = assetMethods.filter(item => item.enabled && (item.method === 'ssh' || item.method === 'netconf'));
    if (terminalMethods.length > 1) {
      errors.push(`${asset.asset_tag || asset.hostname}：当前版本只能配置一个 SSH/NETCONF 主通道`);
      return;
    }
    const terminal = terminalMethods[0];
    if (terminal) {
      asset.connection_method = terminal.method;
      asset.management_port = terminal.port || (terminal.method === 'netconf' ? '830' : '22');
      if (terminal.normalUsername) asset.normal_username = terminal.normalUsername;
      if (terminal.normalPassword) asset.normal_password = terminal.normalPassword;
      if (terminal.adminUsername) asset.admin_username = terminal.adminUsername;
      if (terminal.adminPassword) asset.admin_password = terminal.adminPassword;
      if (terminal.credentialId) asset.credential_id = terminal.credentialId;
      if (terminal.adminCredentialId) asset.admin_credential_id = terminal.adminCredentialId;
    } else {
      asset.connection_method = assetMethods.some(item => item.enabled && (item.method === 'web' || item.method === 'http' || item.method === 'https'))
        ? 'web'
        : 'none';
      asset.management_port = 0;
    }
    const webProfiles = assetMethods .filter(item => item.method === 'web' || item.method === 'http' || item.method === 'https')
      .map(item => {
        const enteredPort = Number.parseInt(item.port, 10);
        const scheme = item.method === 'web' ? (enteredPort === 80 ? 'http' : 'https') : item.method;
        return {
          profile_name: item.profileName || (item.method === 'web' ? 'Web管理' : scheme === 'https' ? 'HTTPS管理' : 'HTTP管理'),
          scheme,
          port: enteredPort || (scheme === 'https' ? 443 : 80),
          path: item.path || '/',
          enabled: item.enabled,
          credential_mode: item.credentialMode,
          normal_username: item.normalUsername,
          normal_password: item.normalPassword,
          admin_username: item.adminUsername,
          admin_password: item.adminPassword,
          credential_id: item.credentialId,
          admin_credential_id: item.adminCredentialId,
        };
      });
    const duplicateKeys = new Set<string>();
    for (const profile of webProfiles) {
      const key = `${profile.scheme}:${profile.port}:${profile.path}`;
      if (duplicateKeys.has(key)) {
        errors.push(`${asset.asset_tag || asset.hostname}：存在重复的 Web 管理方式 ${key}`);
      }
      duplicateKeys.add(key);
    }
    asset.web_profiles = webProfiles;
  });
  return { assets, errors };
}

export type AssetImportFeedback = {text: string; details?: string[];};

const isRecord = (value: unknown): value is Record<string, unknown> => ( Boolean(value) && typeof value === 'object' && !Array.isArray(value) );

const stringValue = (value: unknown): string => ( typeof value === 'string' ? value.trim() : String(value ?? '').trim() );

const hasImportValue = (value: unknown): boolean => {
  if (typeof value === 'string') return value.trim().length > 0;
  if (typeof value === 'number') return Number.isFinite(value);
  return value === true;
};

const safeIdentityValue = (value: unknown): string => ( typeof value === 'string' || typeof value === 'number' ? String(value).trim() : '' );

/**
 * Return network-device import rows which are eligible for SNMP but have no
 * explicit SNMP credential. Row numbers match the 1-based API asset list.
 */
export const getMissingSnmpCredentialRows = (
  assets: ReadonlyArray<Record<string, unknown>>,
  createdRows?: ReadonlySet<number>,
): Array<{ row: number; identity: string }> => {
  const rows: Array<{ row: number; identity: string }> = [];
  assets.forEach((asset, index) => {
    const row = index + 1;
    if (createdRows && !createdRows.has(row)) return;
    if (stringValue(asset.asset_type) !== 'network_device') return;
    if (!safeIdentityValue(asset.management_ip)) return;
    if (asset.snmp_collection_enabled === false) return;
    if ([asset.snmp_community, asset.community, asset.snmp_credential_id, asset.snmp_credential_name, ].some(hasImportValue)) return;
    const identity = [asset.asset_tag, asset.hostname, asset.management_ip] .map(safeIdentityValue) .find(Boolean) || safeIdentityValue(asset.management_ip);
    rows.push({ row, identity });
  });
  return rows;
};

const safeSiteLabel = (value: unknown, zh: boolean): string => {
  const raw = stringValue(value);
  if (!raw) {
    return zh ? '未提供' : 'not provided';
  }
  if (['site-default', 'default_site', 'default site'].includes(raw.toLowerCase())) {
    return zh ? '系统默认站点' : 'system default site';
  }
  return raw.replace(/\bsite-default\b|\bdefault_site\b/gi, zh ? '系统默认站点' : 'system default site');
};

type SnmpImportErrorCopy = { zh: { text: string; detail: string }; en: { text: string; detail: string } };

const SNMP_IMPORT_ERROR_COPY: Record<string, SnmpImportErrorCopy> = {
  ASSET_SNMP_CREDENTIAL_NOT_FOUND: {
    zh: {text: '绑定的 SNMP 凭据未找到。', detail: '请在凭据中心确认凭据名称或 ID，并选择仍然存在的 SNMP 凭据。',},
    en: {text: 'The bound SNMP credential was not found.', detail: 'Check the credential name or ID in the credential center and select an existing SNMP credential.',},
  },
  ASSET_SNMP_CREDENTIAL_TYPE_UNSUPPORTED: {
    zh: {text: '绑定项不是受支持的 SNMP 凭据类型。', detail: '请改为选择凭据中心中的 SNMPv2 或 SNMPv3 凭据。',},
    en: {text: 'The bound item is not a supported SNMP credential type.', detail: 'Select an SNMPv2 or SNMPv3 credential from the credential center.',},
  },
  ASSET_SNMP_CREDENTIAL_INCOMPLETE: {
    zh: {text: '绑定的 SNMP 凭据配置不完整，无法用于采集或识别。', detail: '请在凭据中心补齐所需字段：SNMPv2 需要社区名；SNMPv3 需要与安全级别对应的用户及认证/加密字段。',},
    en: {
      text: 'The bound SNMP credential is incomplete and cannot be used for collection or identification.',
      detail: 'Complete the profile in the credential center: SNMPv2 requires a community; SNMPv3 requires the user and authentication/privacy fields for its security level.',
    },
  },
  ASSET_SNMP_CREDENTIAL_UNREADABLE: {
    zh: {text: '系统无法安全读取绑定的 SNMP 凭据。', detail: '请在凭据中心重新保存该凭据；如果问题仍然存在，请联系管理员检查凭据加密存储。',},
    en: {
      text: 'The bound SNMP credential could not be read safely.',
      detail: 'Save the credential again in the credential center. If the issue persists, ask an administrator to check credential encryption storage.',
    },
  },
  ASSET_SNMP_CREDENTIAL_ALGORITHM_UNSUPPORTED: {
    zh: {text: '绑定的 SNMPv3 凭据使用了当前识别流程不支持的算法。', detail: '请在凭据中心为 SNMPv3 凭据选择受支持的认证和加密算法后重试。',},
    en: {
      text: 'The bound SNMPv3 credential uses an algorithm unsupported by the identification flow.',
      detail: 'Choose supported authentication and privacy algorithms for the SNMPv3 credential, then retry.',
    },
  },
  ASSET_SNMP_COMMUNITY_STORAGE_UNAVAILABLE: {
    zh: {text: '系统暂时无法安全保存 SNMP 社区凭据。', detail: '请稍后重试；如果问题仍然存在，请联系管理员检查凭据加密存储服务。',},
    en: {
      text: 'SNMP community credentials cannot be stored securely right now.',
      detail: 'Retry later. If the issue persists, ask an administrator to check the credential encryption storage service.',
    },
  },
};

const LEGACY_SNMP_IMPORT_ERROR_CODES: Record<string, string> = {
  CREDENTIAL_MISSING: 'ASSET_SNMP_CREDENTIAL_NOT_FOUND',
  MISSING_CREDENTIALS: 'ASSET_SNMP_CREDENTIAL_NOT_FOUND',
  SNMP_CREDENTIAL_MISSING: 'ASSET_SNMP_CREDENTIAL_NOT_FOUND',
  CREDENTIAL_TYPE_UNSUPPORTED: 'ASSET_SNMP_CREDENTIAL_TYPE_UNSUPPORTED',
  CREDENTIAL_INCOMPLETE: 'ASSET_SNMP_CREDENTIAL_INCOMPLETE',
  SNMPV3_AUTH_UNSUPPORTED: 'ASSET_SNMP_CREDENTIAL_ALGORITHM_UNSUPPORTED',
  SNMPV3_PRIV_UNSUPPORTED: 'ASSET_SNMP_CREDENTIAL_ALGORITHM_UNSUPPORTED',
  CREDENTIAL_UNREADABLE: 'ASSET_SNMP_CREDENTIAL_UNREADABLE',
  SNMP_COMMUNITY_STORAGE_UNAVAILABLE: 'ASSET_SNMP_COMMUNITY_STORAGE_UNAVAILABLE',
};

const normalizeErrorCode = (value: unknown): string => stringValue(value).toUpperCase().replace(/[^A-Z0-9]+/g, '_');

const getSnmpImportErrorCode = (codeValues: unknown[], message: string): string | null => {
  for (const value of codeValues) {
    const code = normalizeErrorCode(value);
    if (SNMP_IMPORT_ERROR_COPY[code]) return code;
    if (LEGACY_SNMP_IMPORT_ERROR_CODES[code]) return LEGACY_SNMP_IMPORT_ERROR_CODES[code];
  }
  const candidates = codeValues.map(stringValue).filter(Boolean).concat(message);
  for (const candidate of candidates) {
    if (/snmpv3_(?:auth|priv)_unsupported|(?:authentication|privacy|auth|priv).{0,24}(?:algorithm|protocol).{0,20}(?:unsupported|not supported)|(?:unsupported|not supported).{0,24}(?:snmpv3|authentication|privacy|auth|priv).{0,20}(?:algorithm|protocol)|(?:unsupported|not supported).{0,20}algorithm|(?:算法|认证算法|加密算法).{0,12}不支持|不支持.{0,16}(?:SNMPv3|认证算法|加密算法|算法)/i.test(candidate)) {
      return 'ASSET_SNMP_CREDENTIAL_ALGORITHM_UNSUPPORTED';
    }
    if (/snmp_community_storage_unavailable|community.{0,24}storage.{0,20}(?:unavailable|not available|failed)|storage.{0,24}(?:unavailable|not available|failed).{0,20}community|credential encryption key.{0,20}(?:missing|not configured)|(?:SNMP社区|community).{0,20}(?:加密存储|保存).{0,12}(?:不可用|失败)/i.test(candidate)) {
      return 'ASSET_SNMP_COMMUNITY_STORAGE_UNAVAILABLE';
    }
    if (/credential_unreadable|(?:credential|secret|profile).{0,24}(?:unreadable|could not be read|failed to decrypt|could not decrypt)|(?:could not decrypt|failed to decrypt|decryption failed).{0,24}(?:credential|secret|snmp)|(?:凭据|密钥).{0,12}(?:无法读取|解密失败)/i.test(candidate)) {
      return 'ASSET_SNMP_CREDENTIAL_UNREADABLE';
    }
    if (/credential_type_unsupported|(?:credential|profile).{0,24}(?:type )?(?:unsupported|not supported)|(?:unsupported|not supported).{0,24}(?:credential|profile) type|当前凭据类型不支持\s*SNMP/i.test(candidate)) {
      return 'ASSET_SNMP_CREDENTIAL_TYPE_UNSUPPORTED';
    }
    if (/credential_incomplete|(?:credential|profile|fields?).{0,24}(?:incomplete|missing required)|SNMPv2 credentials require an SNMP community|SNMP community (?:is )?(?:missing|required)|SNMPv3 requires a bound credential profile|SNMP\s*凭据字段不完整|SNMPv2\s*凭据.*社区名/i.test(candidate)) {
      return 'ASSET_SNMP_CREDENTIAL_INCOMPLETE';
    }
    if (/missing_credentials|credential_missing|snmp_credential_missing|no usable snmp credentials?|(?:snmp )?(?:credential|profile).{0,24}(?:not found|does not exist|is missing|unavailable)|(?:not found|does not exist|missing).{0,24}(?:snmp )?(?:credential|profile)|未配置\s*SNMP\s*凭据|绑定的\s*SNMP\s*凭据已不存在|SNMP凭据.{0,12}(?:不存在|未找到)/i.test(candidate)) {
      return 'ASSET_SNMP_CREDENTIAL_NOT_FOUND';
    }
  }
  return null;
};

export type FormatAssetImportErrorOptions = {
  field?: unknown;
  errors?: unknown;
  rowOrigins?: ReadonlyArray<ImportRowOrigin>;
};

const extractValidationErrorList = (detail: unknown, extraErrors?: unknown): Array<{ loc: unknown[]; msg: string }> => {
  const candidates: unknown[] = [extraErrors];
  if (Array.isArray(detail)) candidates.push(detail);
  if (isRecord(detail)) {
    candidates.push(detail.errors);
    if (isRecord(detail.details)) candidates.push(detail.details.errors);
    if (isRecord(detail.error) && isRecord(detail.error.details)) candidates.push(detail.error.details.errors);
    if (isRecord(detail.detail)) candidates.push(detail.detail.errors);
    if (Array.isArray(detail.detail)) candidates.push(detail.detail);
  }
  for (const list of candidates) {
    if (!Array.isArray(list) || list.length === 0) continue;
    const parsed = list.flatMap((entry) => {
      if (!isRecord(entry)) return [];
      const rawMsg = stringValue(entry.msg ?? entry.message ?? entry.detail);
      if (!rawMsg) return [];
      const cleanMsg = rawMsg.startsWith('Value error, ') ? rawMsg.slice('Value error, '.length) : rawMsg;
      const loc = Array.isArray(entry.loc) ? entry.loc : [];
      return [{ loc, msg: cleanMsg }];
    });
    if (parsed.length > 0) return parsed;
  }
  return [];
};

/**
 * Convert the structured import error contract into a localized toast model.
 * Keep this tolerant of older deployments that returned a string or omitted
 * the reason fields, while never rendering internal site identifiers.
 */
export const formatAssetImportError = (
  detail: unknown,
  language: string,
  options?: FormatAssetImportErrorOptions,
): AssetImportFeedback => {
  const zh = language === 'zh';
  const validationErrors = extractValidationErrorList(detail, options?.errors);
  if (validationErrors.length > 0) {
    const formattedItems = validationErrors.map(({ loc, msg }) => {
      const filtered = loc.map((seg) => String(seg)).filter((seg) => seg && seg !== 'body');
      const hasRowIdx = filtered.length > 0 && /^\d+$/.test(filtered[0]);
      const payloadIdx = hasRowIdx ? Number.parseInt(filtered[0], 10) : null;
      const fieldPath = (hasRowIdx ? filtered.slice(1) : filtered).join('.');
      const origin = payloadIdx !== null ? options?.rowOrigins?.[payloadIdx] : undefined;
      const safeMsg = msg.replace(/\bsite-default\b|\bdefault_site\b/gi, zh ? '系统默认站点' : 'system default site');
      const rowPart = origin
        ? (zh ? `${origin.sheet} 第 ${origin.excelRow} 行` : `${origin.sheet} row ${origin.excelRow}`)
        : payloadIdx !== null
          ? (zh ? `第 ${payloadIdx + 1} 条` : `item ${payloadIdx + 1}`)
          : '';
      const fieldPart = fieldPath ? formatImportFieldRef(fieldPath, origin, language) : '';
      const prefix = [rowPart, fieldPart].filter(Boolean).join(' ');
      return prefix ? `${prefix}：${safeMsg}` : safeMsg;
    });
    return {
      text: zh
        ? `资产导入校验失败（共 ${validationErrors.length} 处错误），请按工作表/行/列修正后重试`
        : `Asset import validation failed (${validationErrors.length} error(s)). Fix the columns listed below and retry.`,
      details: limitImportErrorDetails(formattedItems, zh),
    };
  }
  const root = isRecord(detail) ? detail : {};
  const nested = isRecord(root.details) ? root.details : {};
  const nestedDetail = isRecord(root.detail) ? root.detail : {};
  const source = stringValue(nested.reason) ? nested : root;
  const rawMessage = typeof nested.message === 'string'
    ? nested.message
    : typeof nestedDetail.message === 'string'
      ? nestedDetail.message
      : typeof root.message === 'string'
        ? root.message
        : typeof detail === 'string'
          ? detail
          : '';
  const reason = stringValue(source.reason);
  const code = getSnmpImportErrorCode([ nested.code, nested.reason, nestedDetail.code, root.code, reason, ], rawMessage);
  const looksReserved = reason === 'reserved_system_site' || /system default site|site-default|default_site/i.test(rawMessage);
  const row = Number(nested.row ?? source.row ?? root.row);
  const hasRow = Number.isInteger(row) && row > 0;
  const origin = hasRow ? options?.rowOrigins?.[row - 1] : undefined;
  const rowLabelZh = origin ? `${origin.sheet} 第 ${origin.excelRow} 行` : (hasRow ? `第 ${row} 条` : '');
  const rowLabelEn = origin ? `${origin.sheet} row ${origin.excelRow}` : (hasRow ? `item ${row}` : '');
  const fieldKey = stringValue(options?.field ?? nested.field ?? nestedDetail.field ?? source.field ?? root.field);
  const fieldRef = fieldKey ? formatImportFieldRef(fieldKey, origin, language) : '';
  const fieldDetail = fieldRef ? (zh ? `涉及列：${fieldRef}` : `Column: ${fieldRef}`) : '';
  const assetLabel = stringValue(nested.asset_label || nested.asset_tag || nested.hostname || nested.management_ip
    || source.asset_label || source.asset_tag || source.hostname || source.management_ip
    || root.asset_label || root.asset_tag || root.hostname || root.management_ip);
  const siteLabel = safeSiteLabel(source.site_label, zh);
  if (code && SNMP_IMPORT_ERROR_COPY[code]) {
    const copy = SNMP_IMPORT_ERROR_COPY[code][zh ? 'zh' : 'en'];
    const subjectZh = assetLabel ? `资产“${assetLabel}”` : '该资产';
    const subjectEn = assetLabel ? `asset “${assetLabel}”` : 'this asset';
    return {
      text: zh
        ? `导入失败${rowLabelZh ? `：${rowLabelZh}` : ''}${subjectZh}：${copy.text}`
        : `Import failed${rowLabelEn ? ` (${rowLabelEn})` : ''} for ${subjectEn}: ${copy.text}`,
      details: fieldDetail ? [copy.detail, fieldDetail] : [copy.detail],
    };
  }
  if (looksReserved) {
    const subjectZh = assetLabel ? `资产“${assetLabel}”` : '该资产';
    const subjectEn = assetLabel ? `asset “${assetLabel}”` : 'this asset';
    return {
      text: zh
        ? `导入失败${rowLabelZh ? `：${rowLabelZh}` : ''}${subjectZh}的站点“${siteLabel}”是系统保留站点，不能作为业务资产归属。`
        : `Import failed${rowLabelEn ? ` (${rowLabelEn})` : ''}: the site “${siteLabel}” for ${subjectEn} is reserved and cannot be assigned to a business asset.`,
      details: [
        zh ? '请在 CMDB 站点管理中选择实际业务站点；如果资产暂时没有站点，请清空“站点/数据中心”列。' : 'Choose a real CMDB site, or clear the Site/Datacenter column when the asset is not assigned to a site.',
        ...(fieldDetail ? [fieldDetail] : []),
      ],
    };
  }
  if (reason === 'unknown_site') {
    const subjectZh = assetLabel ? `资产“${assetLabel}”` : '该资产';
    const subjectEn = assetLabel ? `asset “${assetLabel}”` : 'this asset';
    return {
      text: zh
        ? `导入失败${rowLabelZh ? `：${rowLabelZh}` : ''}${subjectZh}的站点“${siteLabel}”未在 CMDB 中找到。`
        : `Import failed${rowLabelEn ? ` (${rowLabelEn})` : ''}: the site “${siteLabel}” for ${subjectEn} was not found in CMDB.`,
      details: [
        zh
          ? '请填写已存在的站点 ID、编码或名称；如果资产暂时没有站点，请清空“站点/数据中心”列。'
          : 'Enter an existing site ID, code or name, or clear the Site/Datacenter column when the asset is not assigned to a site.',
        ...(fieldDetail ? [fieldDetail] : []),
      ],
    };
  }
  if (/(?:snmp|community|团体字|社区名)/i.test(rawMessage)) {
    return {
      text: zh ? 'SNMP 凭据验证失败。' : 'SNMP credential validation failed.',
      details: [
        zh ? '请检查所选 SNMP 凭据是否存在、类型正确且配置完整，然后重试。' : 'Check that the selected SNMP credential exists, has a supported type, and is complete, then retry.',
        ...(fieldDetail ? [fieldDetail] : []),
      ],
    };
  }
  const fallback = rawMessage.replace(/\bsite-default\b|\bdefault_site\b/gi, zh ? '系统默认站点' : 'system default site');
  const fallbackText = fallback || (zh ? '资产导入失败，请检查导入数据后重试。' : 'Asset import failed. Check the import data and try again.');
  return { text: fieldRef ? `${fieldRef}：${fallbackText}` : fallbackText };
};

