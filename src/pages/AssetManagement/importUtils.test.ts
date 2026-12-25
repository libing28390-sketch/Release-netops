import { describe, expect, it } from 'vitest';
import * as XLSX from 'xlsx';
import {
  ASSET_INFO_SHEET_RE, NETWORK_ASSET_SHEET_RE, SERVER_ASSET_SHEET_RE, assetTypeForSheetName,
  normalizeImportHeader, MANAGEMENT_ENTRY_SHEET_RE, mergeManagementMethods, parseManagementMethodSheet,
  buildColumnMetaMap, colIndexToExcelLetter, formatAssetImportError, getMissingSnmpCredentialRows, limitImportErrorDetails,
} from './importUtils';

const makeEntry = (overrides: Record<string, unknown> = {}) => ({
  rowNumber: 2, assetTag: 'A-001', hostname: 'a', method: 'none' as const, profileName: '', port: '', path: '',
  enabled: true, credentialMode: 'inherit_asset' as const, normalUsername: '', normalPassword: '',
  adminUsername: '', adminPassword: '', credentialId: '', adminCredentialId: '', ...overrides,
});
const parseAoa = (rows: unknown[][], fallbackAssets?: Array<{ asset_tag: string; hostname: string }>) => parseManagementMethodSheet(XLSX.utils.aoa_to_sheet(rows), fallbackAssets);
const BASE_HEADERS = ['资产编号', '主机名', '管理方式', '入口名称', '端口', '登录路径'];

describe('asset management method import', () => {
  it('turns reserved-site import errors into actionable localized guidance', () => {
    const result = formatAssetImportError({ code: 'ASSET_SITE_INVALID', reason: 'reserved_system_site', row: 3, asset_label: 'edge-03', site_label: 'site-default', message: 'internal message should not be rendered' }, 'zh');
    expect(result.text).toContain('第 3 条');
    expect(result.text).toContain('edge-03');
    expect(result.text).toContain('系统保留站点');
    expect(result.text).not.toContain('site-default');
    expect(result.details?.[0]).toContain('站点/数据中心');
  });

  it('keeps English import guidance available for non-Chinese users', () => {
    const result = formatAssetImportError({ code: 'ASSET_SITE_INVALID', reason: 'unknown_site', row: 2, asset_label: 'server-02', site_label: 'missing-site', message: '未在 CMDB 站点中找到' }, 'en');
    expect(result.text).toContain('item 2');
    expect(result.text).toContain('missing-site');
    expect(result.details?.[0]).toContain('Site/Datacenter');
  });

  it('localizes every structured SNMP credential error without exposing raw messages', () => {
    for (const code of ['ASSET_SNMP_CREDENTIAL_NOT_FOUND', 'ASSET_SNMP_CREDENTIAL_TYPE_UNSUPPORTED', 'ASSET_SNMP_CREDENTIAL_INCOMPLETE', 'ASSET_SNMP_CREDENTIAL_UNREADABLE', 'ASSET_SNMP_CREDENTIAL_ALGORITHM_UNSUPPORTED', 'ASSET_SNMP_COMMUNITY_STORAGE_UNAVAILABLE']) {
      const detail = { code, row: 4, asset_tag: 'EDGE-004', message: 'SNMP backend failure included secret-community-value' };
      const [zh, en] = [formatAssetImportError(detail, 'zh'), formatAssetImportError(detail, 'en')];
      expect(zh.text).toContain('第 4 条');
      expect(zh.text).toContain('EDGE-004');
      expect(zh.details?.[0]).toBeTruthy();
      expect(en.text).toContain('item 4');
      expect(en.text).toContain('EDGE-004');
      expect(en.details?.[0]).toBeTruthy();
      expect(JSON.stringify([zh, en])).not.toContain('secret-community-value');
    }
  });

  it('reads atomic SNMP errors from nested details.code/message', () => {
    const result = formatAssetImportError({
      message: 'outer message should not be used',
      details: { code: 'ASSET_SNMP_CREDENTIAL_TYPE_UNSUPPORTED', message: 'unsupported SNMP credential type: private-community-value', row: 2, hostname: 'switch-02' },
    }, 'en');
    expect(result.text).toContain('item 2');
    expect(result.text).toContain('switch-02');
    expect(result.text).toContain('not a supported SNMP credential type');
    expect(JSON.stringify(result)).not.toContain('private-community-value');
    expect(result.details?.[0]).toContain('credential center');
  });

  it('maps legacy SNMP reason strings and suppresses unknown raw SNMP errors', () => {
    const legacy = formatAssetImportError({ reason: 'snmpv3_auth_unsupported', message: '当前识别探测不支持该 SNMPv3 认证算法' }, 'zh');
    expect(legacy.text).toContain('不支持的算法');
    expect(legacy.details?.[0]).toContain('认证和加密算法');
    const unknown = formatAssetImportError({ message: 'SNMP request rejected for community secret-community-value' }, 'en');
    expect(unknown.text).toBe('SNMP credential validation failed.');
    expect(JSON.stringify(unknown)).not.toContain('secret-community-value');
  });

  it('finds only eligible network rows without explicit SNMP credentials', () => {
    const assets: Record<string, unknown>[] = [
      { asset_type: 'network_device', asset_tag: 'EDGE-001', hostname: 'edge-01', management_ip: '192.0.2.1' },
      { asset_type: 'network_device', asset_tag: 'EDGE-002', management_ip: '192.0.2.2', snmp_collection_enabled: false },
      { asset_type: 'server', asset_tag: 'SRV-003', management_ip: '192.0.2.3' },
      { asset_type: 'network_device', asset_tag: 'EDGE-004', management_ip: '   ' },
      { asset_type: 'network_device', asset_tag: 'EDGE-005', management_ip: '192.0.2.5', snmp_community: 'secret-community-value' },
      { asset_type: 'network_device', hostname: 'edge-06', management_ip: '192.0.2.6', snmp_credential_name: '   ' },
      { asset_type: 'network_device', asset_tag: 'EDGE-007', management_ip: '192.0.2.7', community: 'community-secret' },
      { asset_type: 'network_device', asset_tag: 'EDGE-008', management_ip: '192.0.2.8', snmp_credential_id: 'credential-8' },
      { asset_type: 'network_device', asset_tag: 'EDGE-009', management_ip: '192.0.2.9' },
    ];
    const rows = getMissingSnmpCredentialRows(assets, new Set([1, 9]));
    expect(rows).toEqual([{ row: 1, identity: 'EDGE-001' }, { row: 9, identity: 'EDGE-009' }]);
    expect(getMissingSnmpCredentialRows(assets)).toEqual([{ row: 1, identity: 'EDGE-001' }, { row: 6, identity: 'edge-06' }, { row: 9, identity: 'EDGE-009' }]);
    expect(getMissingSnmpCredentialRows(assets, new Set())).toEqual([]);
    expect(JSON.stringify(rows)).not.toContain('secret');
  });

  it('recognizes the new sheet names and keeps the old management sheet compatible', () => {
    expect(ASSET_INFO_SHEET_RE.test('资产信息')).toBe(true);
    expect(NETWORK_ASSET_SHEET_RE.test('网络设备')).toBe(true);
    expect(SERVER_ASSET_SHEET_RE.test('服务器')).toBe(true);
    expect(assetTypeForSheetName('Network Devices')).toBe('network_device');
    expect(assetTypeForSheetName('Servers')).toBe('server');
    expect(normalizeImportHeader('资产编号 *')).toBe('资产编号');
    for (const name of ['管理入口', '管理方式', 'Management Entries']) expect(MANAGEMENT_ENTRY_SHEET_RE.test(name)).toBe(true);
  });

  it('maps SSH-only, Web-only and combined assets without duplicating assets', async () => {
    const parsed = await parseAoa([
      ['资产编号', '主机名（核对）', '管理方式', '入口名称', '端口', '登录路径', '是否启用'],
      ['A-001', 'a', 'SSH', '命令行管理', 22, '', '是'],
      ['B-001', 'b', 'HTTPS', 'Web管理', 443, '/login', '是'],
      ['C-001', 'c', 'SSH', '命令行管理', 22, '', '是'],
      ['C-001', 'c', 'HTTP', 'HTTP管理', 80, '/', '否'],
      ['C-001', 'c', 'HTTPS', 'HTTPS管理', 443, '/', '是'],
    ]);
    expect(parsed.errors).toEqual([]);
    const merged = mergeManagementMethods([{ asset_tag: 'A-001', hostname: 'a' }, { asset_tag: 'B-001', hostname: 'b' }, { asset_tag: 'C-001', hostname: 'c' }], parsed.rows);
    expect(merged.errors).toEqual([]);
    expect(merged.assets).toHaveLength(3);
    expect(merged.assets[0]).toMatchObject({ connection_method: 'ssh', management_port: '22', web_profiles: [] });
    expect(merged.assets[1]).toMatchObject({ connection_method: 'web', management_port: 0 });
    expect(merged.assets[1].web_profiles).toHaveLength(1);
    expect(merged.assets[2].connection_method).toBe('ssh');
    expect(merged.assets[2].web_profiles).toHaveLength(2);
    expect(merged.assets[2].web_profiles.find((item: any) => item.scheme === 'http').enabled).toBe(false);
  });

  it('accepts the manual-entry headers used by the downloadable template', async () => {
    const parsed = await parseAoa([
      ['资产编号（手工填写）', '主机名（手工填写/核对）', '管理协议（每行一个）', '入口显示名称（仅展示）', '端口（可留空自动默认）', '登录路径（Web填写，如 /login）', '是否启用', '凭据模式（默认继承资产）', '普通用户（可选）', '普通密码（不建议填写）', '特权用户（可选）', '特权密码（不建议填写）', '绑定凭据（推荐）', '绑定特权凭据（推荐）'],
      ['WEB-001', 'web-01', 'HTTPS', 'HTTPS管理', 443, '/login', '是', '继承资产凭据', '', '', '', '', 'cred-web', 'cred-web-admin'],
    ]);
    expect(parsed.errors).toEqual([]);
    expect(parsed.rows[0]).toMatchObject({ assetTag: 'WEB-001', hostname: 'web-01', method: 'https', profileName: 'HTTPS管理', port: '443', path: '/login', credentialId: 'cred-web', adminCredentialId: 'cred-web-admin' });
  });

  it('reads the short management protocol header without accepting an empty protocol', async () => {
    const parsed = await parseAoa([
      ['资产编号', '主机名', '管理协议', '端口', '登录路径', '是否启用', '凭据模式', '绑定凭据', '绑定特权凭据', '备注'],
      ['NET-001', 'switch-01', 'SSH', 2222, '', '是', '继承资产凭据'],
      ['NET-002', 'switch-02', '', 22],
    ]);
    expect(parsed.rows).toHaveLength(1);
    expect(parsed.rows[0]).toMatchObject({ assetTag: 'NET-001', method: 'ssh', port: '2222' });
    expect(parsed.errors).toEqual(['管理入口第 3 行 C列「管理协议」（C3）：不支持的管理方式“空”']);
  });

  it('accepts the compact template and treats Web SSH as an SSH display label', async () => {
    const parsed = await parseAoa([
      ['资产编号', '主机名', '管理协议（SSH/HTTP/HTTPS/NONE）', '登录方式（可不填）', '端口（可留空）', '登录路径（仅 HTTP/HTTPS）', '说明（可不填）'],
      ['SSH-004', 'ssh-04', 'SSH', 'SSH终端 + Web SSH', 22, '', 'SSH 一行即可'],
    ]);
    expect(parsed.errors).toEqual([]);
    expect(parsed.rows[0]).toMatchObject({ method: 'ssh', profileName: 'SSH终端 + Web SSH', port: '22', path: '' });
    const merged = mergeManagementMethods([{ asset_tag: 'SSH-004', hostname: 'ssh-04' }], parsed.rows);
    expect(merged.errors).toEqual([]);
    expect(merged.assets[0]).toMatchObject({ connection_method: 'ssh', management_port: '22' });
  });

  it('keeps a single SSH management row for the split asset sheets', async () => {
    const parsed = await parseAoa([['资产编号', '主机名', '管理协议（SSH/NETCONF/HTTP/HTTPS/NONE）', '入口显示名称（仅展示）'], ['NET-SPLIT-001', 'core-split-01', 'SSH', '命令行管理']]);
    expect(parsed.errors).toEqual([]);
    const merged = mergeManagementMethods([{ asset_tag: 'NET-SPLIT-001', hostname: 'core-split-01', asset_type: 'network_device' }], parsed.rows, { requireEntryForAllAssets: true });
    expect(merged.errors).toEqual([]);
    expect(merged.assets[0]).toMatchObject({ connection_method: 'ssh', management_port: '22' });
  });

  it('accepts the full English protocol/path headers and preserves NETCONF paths', async () => {
    const parsed = await parseAoa([
      ['Asset Tag (manual)', 'Hostname (manual/check)', 'Management Protocol (SSH/NETCONF/HTTP/HTTPS/NONE)', 'Entry Display Name (label only)', 'Port (blank = default)', 'Login Path (HTTP/HTTPS only)', 'Enabled'],
      ['WEB-003', 'web-03', 'HTTPS', 'HTTPS management', 443, '/custom', 'yes'],
      ['NET-003', 'net-03', 'NETCONF', 'NETCONF management', 830, '', 'yes'],
    ]);
    expect(parsed.errors).toEqual([]);
    expect(parsed.rows).toHaveLength(2);
    expect(parsed.rows[0]).toMatchObject({ method: 'https', path: '/custom', port: '443' });
    expect(parsed.rows[1]).toMatchObject({ method: 'netconf', path: '', port: '830' });
  });

  it('accepts the generic Web管理 entry and defaults it to HTTPS', async () => {
    const parsed = await parseAoa([['资产编号', '主机名', '管理方式', '端口', '是否启用'], ['WEB-002', 'web-02', 'Web管理', '', '是']]);
    expect(parsed.errors).toEqual([]);
    expect(parsed.rows[0].method).toBe('web');
    const merged = mergeManagementMethods([{ asset_tag: 'WEB-002', hostname: 'web-02' }], parsed.rows);
    expect(merged.errors).toEqual([]);
    expect(merged.assets[0]).toMatchObject({ connection_method: 'web', management_port: 0 });
    expect(merged.assets[0].web_profiles[0]).toMatchObject({ scheme: 'https', port: 443, profile_name: 'Web管理' });
  });

  it('keeps SSH rows on the CLI label and applies SSH defaults when later fields are blank', async () => {
    const invalid = await parseAoa([BASE_HEADERS, ['SSH-001', 'ssh-01', 'SSH', 'HTTP管理', 443, '/login']]);
    expect(invalid.rows).toEqual([]);
    expect(invalid.errors[0]).toContain('入口显示名称应为“命令行管理”');
    const invalidPath = await parseAoa([BASE_HEADERS, ['SSH-003', 'ssh-03', 'SSH', '命令行管理', 22, '/login']]);
    expect(invalidPath.rows).toEqual([]);
    expect(invalidPath.errors[0]).toContain('不应填写登录路径');
    const valid = await parseAoa([[...BASE_HEADERS, '凭据模式'], ['SSH-002', 'ssh-02', 'SSH', '', '', '', '']]);
    expect(valid.errors).toEqual([]);
    expect(valid.rows[0]).toMatchObject({ method: 'ssh', credentialMode: 'inherit_asset', path: '' });
    const merged = mergeManagementMethods([{ asset_tag: 'SSH-002', hostname: 'ssh-02' }], valid.rows);
    expect(merged.errors).toEqual([]);
    expect(merged.assets[0]).toMatchObject({ connection_method: 'ssh', management_port: '22' });
  });

  it('requires an explicit management entry for every asset in the unified template', () => {
    const merged = mergeManagementMethods([{ asset_tag: 'A-001', hostname: 'a' }, { asset_tag: 'B-001', hostname: 'b' }], [makeEntry()], { requireEntryForAllAssets: true });
    expect(merged.assets[0]).toMatchObject({ connection_method: 'none', management_port: 0 });
    expect(merged.errors).toEqual(['B-001：请在“管理入口”中至少配置一行；没有登录入口时填写 NONE']);
  });

  it('resolves uncalculated formula cells in 管理入口 from fallbackAssets and skips trailing template rows', async () => {
    const ws = XLSX.utils.aoa_to_sheet([
      ['资产编号', '主机名', '管理协议（SSH/NETCONF/HTTP/HTTPS/NONE）', '端口（可留空自动默认）', '是否启用'],
      ['', '', 'SSH', 22, '是'], ['', '', 'SSH', 22, '是'], ['', '', 'SSH', 22, '是'],
    ]);
    for (const row of [2, 3, 4]) {
      ws[`A${row}`] = { t: 's', f: "IF(ROW()-1<=2,INDEX('网络设备'!$C$2:$C$2000,ROW()-1),\"\")" } as XLSX.CellObject;
      ws[`B${row}`] = { t: 's', f: "IF(ROW()-1<=2,INDEX('网络设备'!$B$2:$B$2000,ROW()-1),\"\")" } as XLSX.CellObject;
    }
    const parsed = await parseManagementMethodSheet(ws, [{ asset_tag: 'NET-WH-001', hostname: 'R1' }, { asset_tag: 'NET-WH-002', hostname: 'R2' }]);
    expect(parsed.errors).toEqual([]);
    expect(parsed.rows).toHaveLength(2);
    expect(parsed.rows[0]).toMatchObject({ assetTag: 'NET-WH-001', hostname: 'R1', method: 'ssh', port: '22' });
    expect(parsed.rows[1]).toMatchObject({ assetTag: 'NET-WH-002', hostname: 'R2', method: 'ssh', port: '22' });
  });

  it('defaults unconfigured assets to SSH:22 when defaultSshForMissingAssets is enabled', () => {
    const merged = mergeManagementMethods([{ asset_tag: 'A-001', hostname: 'a' }, { asset_tag: 'B-001', hostname: 'b' }], [makeEntry()], { defaultSshForMissingAssets: true });
    expect(merged.errors).toEqual([]);
    expect(merged.assets[0]).toMatchObject({ connection_method: 'none', management_port: 0 });
    expect(merged.assets[1]).toMatchObject({ connection_method: 'ssh', management_port: '22', web_profiles: [] });
  });

  it('resolves exact Excel column letters beyond Z and maps 422 errors to sheet, row, and cell', () => {
    expect(colIndexToExcelLetter(0)).toBe('A');
    expect(colIndexToExcelLetter(25)).toBe('Z');
    expect(colIndexToExcelLetter(26)).toBe('AA');
    const ws = XLSX.utils.aoa_to_sheet([['资产编号', '主机名', '管理 IP', 'MAC 地址'], ['NET-01', 'sw-01', '10.0.0.1', 'BAD-MAC']]);
    const meta = buildColumnMetaMap(ws, [], { '资产编号': 'asset_tag', '主机名': 'hostname', '管理 IP': 'management_ip', 'MAC 地址': 'mac_address' }, normalizeImportHeader);
    expect(meta.headerRow).toBe(1);
    expect(meta.columnsByField.mac_address).toEqual({ colLetter: 'D', header: 'MAC 地址' });
    const origin = { sheet: '网络设备', excelRow: 5, columnsByField: meta.columnsByField };
    const feedback = formatAssetImportError({ detail: 'ignored summary' }, 'zh', { errors: [{ loc: ['body', 0, 'mac_address'], msg: 'Value error, MAC 格式无效' }], rowOrigins: [origin] });
    expect(feedback.text).toContain('共 1 处错误');
    expect(feedback.details).toEqual(['网络设备 第 5 行 D列「MAC 地址」（D5）：MAC 格式无效']);
    const rackFeedback = formatAssetImportError({ code: 'ASSET_RACK_NOT_FOUND', row: 1, field: 'rack', message: '站点内找不到机柜 R-99' }, 'zh', { field: 'rack', rowOrigins: [{ sheet: '网络设备', excelRow: 5, columnsByField: { rack: { colLetter: 'G', header: '机柜' } } }] });
    expect(rackFeedback.text).toBe('G列「机柜」（G5）：站点内找不到机柜 R-99');
    expect(limitImportErrorDetails(Array.from({ length: 23 }, (_, i) => `err-${i}`), true)).toHaveLength(21);
    expect(limitImportErrorDetails(Array.from({ length: 23 }, (_, i) => `err-${i}`), true)[20]).toBe('另有 3 条错误未展开');
  });
});
