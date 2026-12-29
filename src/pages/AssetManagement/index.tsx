import React, { useState, useEffect, useCallback, useMemo } from 'react';
import type { Terminal as XTerm } from 'xterm';
import type { FitAddon } from 'xterm-addon-fit';
import {
  Package, Plus, Trash2, X, RefreshCw, Pencil, Copy, Server, Router, AlertTriangle,
  SlidersHorizontal, Upload, FileText, Layers, AlertCircle, CheckCircle2, Info,
  Flame, Lock, Terminal, Loader2, Shield, MonitorSpeaker,
} from 'lucide-react';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { TableActionCell, TableActionHeader } from '../../components/ui/TableActionColumn';
import type * as XLSXTypes from 'xlsx';
import { useVirtualizer } from '@tanstack/react-virtual';
import Pagination from '../../components/Pagination';
import { DataTable, DataTableFrame } from '../../components/DataTable';
import PageHero from '../../components/PageHero';
import TagFilterDropdown from '../../components/TagFilterDropdown';
import { ColumnSettingsButton, ListSearchInput, ListToolbar } from '../../components/ui/TableListControls';
import { ApiError, apiRequest, authHeaders } from '../../api/http';
import { fetchAssetImportJob, getAssetImportJobBatchId, type AssetImportJob } from '../../api/assetImportJobs';
import { useSystem } from '../../hooks/useSystem';
import { useEscapeClose } from '../../hooks/useEscapeClose';
import { useFocusTrap } from '../../hooks/useFocusTrap';
import { useIsMobile } from '../../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { formatTerminalAgentError, getLocalTerminalConfig, launchTerminalAgent, TERMINAL_APP_LABELS } from '../../utils/localTerminal';
import DeviceMfaModal from '../AccessCenterTab/components/DeviceMfaModal';
import { useInventoryStore } from '../../store/inventoryStore';
import type { TagDefinition } from '../../types';
import { Asset, AssetSummary, AssetManagementTabProps } from './types';
import StackMembersModal from './StackMembersModal';
import {
  STATUSES, TYPES, LIFECYCLE_STATUSES, EMPTY_FORM, VENDOR_PLATFORMS, SERVER_PLATFORMS,
  COL_MAP, IMPORT_VALUE_MAP, NETWORK_IMPORT_PLATFORM_VALUES, NETWORK_IMPORT_VENDOR_VALUES,
  NETWORK_TOPOLOGY_ROLE_OPTIONS, TOPOLOGY_FUNCTION_OPTIONS, TOPOLOGY_ZONE_OPTIONS,
  SSH_ALGORITHM_PROFILE_VALUES, isNetworkVendor, isCiscoNetworkPlatform, isValidVendorPlatform,
  normalizeImportedVendor, normalizeImportedPlatform, isValidIpAddress,
} from './constants';
import { typeMeta } from './helpers';
import { getMissingAssetRequiredFields, assetRequiredFieldLabel } from './requiredFields';
import type { ImportRowOrigin, ManagementMethodImportRow, RemoteDesktopProfileImportRow, TelemetrySubscriptionImportRow } from './importUtils';
import { DeleteConfirmModal } from './components/DeleteConfirmModal';
import { AssetImportValidationModal, MissingRackInfo, RackResolution } from './components/AssetImportValidationModal';
import { TerminalAccessModal } from './components/TerminalAccessModal';
import { AssetDetailDrawer } from './components/AssetDetailDrawer';
import { AssetModal } from './components/AssetModal';
import { assetCategoryLabel, buildAssetExportData, fetchAllAssetPages, type AssetExportColumnKey } from './exportUtils';
import { deviceRoleLabel } from '../../domain/deviceLabels';

type AssetImportSkippedItem = {asset_tag?: string; hostname?: string; reason?: string; existing_hostname?: string; duplicate_labels?: string[]; duplicate_values?: string[];};
type BatchTakeoverResult = {
  id: string; hostname?: string; management_ip?: string;
  status: 'blocked_credential' | 'triggered' | 'running' | 'completed' | 'failed' | 'error' | 'timeout' | string;
  message?: string; credential_name?: string; device_count?: number; device_names?: string[];
};
type BatchSnmpSyncResult = {
  asset_id: string; device_id?: string; hostname?: string; management_ip?: string;
  status: 'synced' | 'partial' | 'failed' | 'skipped'; message?: string;
  hostname_sync?: { status?: string; hostname?: string; error?: string };
  detected_model?: string; synced_model?: string; model_source?: string;
  serial_sync?: { status?: string; members_count?: number; message?: string; synced_serial_number?: string };
  rack_sync?: { status?: string; message?: string };
};
type AssetColumnKey = Exclude<AssetExportColumnKey, 'ssh_algorithm_profile'>;
type AssetLoadIssue = { status: number | null; message: string; permissionDenied: boolean };
type SyncRow = {
  device_id: string; row: number; status?: string; hostname_status: string; hostname?: string;
  model_status: string; model?: string; rack_status?: string;
};

function ImportSyncResults({ rows, zh, live }: { rows: SyncRow[]; zh: boolean; live: boolean }) {
  const [limit, setLimit] = useState(25);
  const [failedOnly, setFailedOnly] = useState(false);
  const failed = (row: SyncRow) => row.hostname_status !== 'synced' || row.model_status === 'unresolved' || row.rack_status === 'failed';
  const visible = failedOnly ? rows.filter(failed) : rows;
  return <details className="rounded-xl border border-slate-200 p-3 text-xs dark:border-zinc-700">
    <summary className="cursor-pointer font-medium">{live ? (zh ? '最近的 SNMP 同步结果' : 'Recent SNMP results') : (zh ? 'SNMP 同步明细' : 'SNMP results')} ({rows.length})</summary>
    <label className="my-2 flex items-center gap-2"><input type="checkbox" checked={failedOnly} onChange={e => setFailedOnly(e.target.checked)} />{zh ? '仅看异常' : 'Issues only'}</label>
    <div className="max-h-60 overflow-auto">
      {visible.slice(0, limit).map(row => <div key={row.device_id} className={failed(row) ? 'py-1 text-amber-700 dark:text-amber-300' : 'py-1'}>
        {zh ? `第 ${row.row} 行` : `Row ${row.row}`} · {zh ? '主机名' : 'Hostname'} {row.hostname || (zh ? '未同步' : 'not updated')}
        {' · '}{zh ? '型号' : 'Model'} {row.model || (row.model_status === 'skipped' ? '—' : (zh ? '未识别' : 'unresolved'))}
        {row.model_status === 'kept' && (zh ? '（保留原值）' : ' (kept)')}
        {row.rack_status === 'failed' && (zh ? ' · 机柜同步失败' : ' · rack sync failed')}
        {row.status && row.status !== 'identified' && ` · ${row.status}`}
      </div>)}
      {visible.length > limit && <button type="button" onClick={() => setLimit(n => n + 50)}>{zh ? '查看更多' : 'Show more'}</button>}
    </div>
  </details>;
}

type ImportJobProgress = { batchId: string; status: string; processed: number; total: number };
type AssetColumnDefinition = { key: AssetColumnKey; zh: string; en: string; width: string };
type AssetColumnVisibility = Record<AssetColumnKey, boolean>;
type AssetTerminalTarget = { accessLevel: 'normal' | 'admin'; device: { hostname: string; ip_address: string; management_port: number } };

const IMPORT_JOB_POLL_INTERVAL_MS = 3_000;
const IMPORT_JOB_POLL_TIMEOUT_MS = 10 * 60_000;
const IMPORT_JOB_MAX_CONSECUTIVE_ERRORS = 3;
const ASSET_COLUMN_STORAGE_KEY = 'netops:assets:columns:v1';
const FALLBACK_TEMPLATE_DATE_FORMAT = 'yyyy/mm/dd';

const ASSET_COLUMN_DEFS: AssetColumnDefinition[] = [
  { key: 'hostname', zh: '设备', en: 'Device', width: 'min-w-[150px]' },
  { key: 'asset_tag', zh: '资产编号', en: 'Asset tag', width: 'min-w-[130px]' },
  { key: 'asset_type', zh: '资产类型', en: 'Asset type', width: 'min-w-[110px]' },
  { key: 'is_dumb_device', zh: '哑设备', en: 'Dumb Device', width: 'w-[84px]' },
  { key: 'device_category', zh: '设备类别', en: 'Device category', width: 'min-w-[120px]' },
  { key: 'device_role', zh: '设备角色', en: 'Device role', width: 'min-w-[110px]' },
  { key: 'site', zh: '站点', en: 'Site', width: 'min-w-[120px]' },
  { key: 'rack', zh: '机柜', en: 'Rack', width: 'min-w-[110px]' },
  { key: 'rack_unit', zh: 'U位', en: 'Rack U', width: 'w-20' },
  { key: 'status', zh: '在线状态', en: 'Status', width: 'w-[90px]' },
  { key: 'tags', zh: '标签', en: 'Tags', width: 'min-w-[120px]' },
  { key: 'vendor', zh: '厂商', en: 'Vendor', width: 'w-24' },
  { key: 'model', zh: '型号', en: 'Model', width: 'min-w-[110px]' },
  { key: 'serial_number', zh: '序列号', en: 'Serial', width: 'min-w-[130px]' },
  { key: 'management_ip', zh: '管理IP', en: 'Management IP', width: 'w-[120px]' },
  { key: 'lifecycle', zh: '资产状态', en: 'Asset status', width: 'w-[90px]' },
  { key: 'created_at', zh: '创建时间', en: 'Created', width: 'min-w-[145px]' },
  { key: 'updated_at', zh: '更新时间', en: 'Updated', width: 'min-w-[145px]' },
];

const LEGACY_DEFAULT_ASSET_COLUMNS: AssetColumnVisibility = {
  hostname: true, asset_tag: false, asset_type: true, is_dumb_device: false, device_category: false, device_role: false,
  site: false, rack: true, rack_unit: true, status: true, tags: false, vendor: false, model: false,
  serial_number: false, management_ip: true, lifecycle: false, created_at: true, updated_at: true,
};
const DEFAULT_ASSET_COLUMNS: AssetColumnVisibility = {
  hostname: true, asset_tag: true, asset_type: true, is_dumb_device: true, device_category: true, device_role: true,
  site: true, rack: false, rack_unit: false, status: true, tags: false, vendor: true, model: true,
  serial_number: true, management_ip: true, lifecycle: true, created_at: false, updated_at: false,
};

const NETWORK_TEMPLATE_ROLES = new Set<string>(NETWORK_TOPOLOGY_ROLE_OPTIONS.map(o => o.value));
const NETWORK_TEMPLATE_CATEGORIES = new Set(['switch', 'router', 'firewall', 'load_balancer', 'wireless_controller', 'wireless_ap', 'sdwan_edge', 'vpn_gateway', 'other_network']);
const SERVER_TEMPLATE_ROLES = new Set(['application_server', 'database_server', 'web_server', 'file_server', 'middleware_server', 'virtual_host', 'storage', 'backup_server', 'other_server']);
const SERVER_TEMPLATE_CATEGORIES = new Set(['rack_server', 'blade_server', 'tower_server', 'high_density', 'gpu_server', 'storage_server', 'virtual_host', 'other_server']);

const formatImportJobSummaryDetails = (summary: Record<string, unknown>): string[] =>
  Object.entries(summary) .filter(([, v]) => ['string', 'number', 'boolean'].includes(typeof v) && String(v).trim() !== '') .slice(0, 8)
    .map(([k, v]) => `${k}: ${String(v)}`);

const getAssetLoadIssue = (error: unknown, language: string, resource: string): AssetLoadIssue => {
  const status = error instanceof ApiError ? error.status : null;
  const zh = language === 'zh';
  const message = status === 401
    ? (zh ? '登录状态已失效，请重新登录后重试。' : 'Your session has expired. Sign in again and retry.')
    : status === 403
      ? (zh ? `你没有权限查看${resource}。` : `You do not have permission to view ${resource.toLowerCase()}.`)
      : (zh ? `${resource}加载失败，请重试。` : `Unable to load ${resource.toLowerCase()}. Retry to check again.`);
  return { status, message, permissionDenied: status === 401 || status === 403 };
};

const isGenericAssetValidationSummary = (value: unknown): boolean =>
  typeof value === 'string' && /^(?:保存校验失败，请检查填写内容。?|validation failed\. check the form and retry\.?)$/i.test(value.trim());

const formatAssetValidationDetail = (value: unknown): string => {
  if (typeof value === 'string') {
    const m = value.trim();
    return m && !isGenericAssetValidationSummary(m) ? m : '';
  }
  if (Array.isArray(value)) {
    return value.map(item => {
      if (typeof item === 'string') return formatAssetValidationDetail(item);
      if (!item || typeof item !== 'object') return '';
      const v = item as { loc?: unknown; msg?: unknown; message?: unknown; detail?: unknown };
      const field = Array.isArray(v.loc) ? v.loc.map(String).filter(p => p && p !== 'body').join('.') : '';
      const reason = formatAssetValidationDetail(v.msg ?? v.message ?? v.detail);
      return reason ? (field ? `${field}：${reason}` : reason) : '';
    }).filter(Boolean).join('；');
  }
  if (value && typeof value === 'object') {
    const d = value as { detail?: unknown; message?: unknown; details?: unknown; errors?: unknown };
    const nested = d.details && typeof d.details === 'object' ? (d.details as { errors?: unknown }).errors : d.errors;
    return formatAssetValidationDetail(nested) || formatAssetValidationDetail(d.detail) || formatAssetValidationDetail(d.message);
  }
  return '';
};

const getAssetSaveErrorMessage = (error: unknown, language: string, secretValues: string[]) => {
  const zh = language === 'zh';
  const reqSuffix = (id?: string) => (id ? ` (${zh ? '请求编号' : 'Request ID'}: ${id})` : '');
  if (error instanceof ApiError) {
    if (error.status === 401) return zh ? '登录状态已失效，请重新登录后再保存。' : 'Your session has expired. Sign in again before saving.';
    if (error.status === 403) return zh ? '你没有权限保存资产。' : 'You do not have permission to save assets.';
    if (error.status === 400 || error.status === 422) {
      let detail = formatAssetValidationDetail(error.detail) || formatAssetValidationDetail(error.message)
        || (zh ? `服务端未返回具体校验原因（HTTP ${error.status}）` : `The server returned no validation detail (HTTP ${error.status})`);
      if (error.requestId && !detail.includes(error.requestId)) detail += reqSuffix(error.requestId);
      for (const secret of secretValues.filter(Boolean)) detail = detail.split(secret).join('[已隐藏]');
      return detail;
    }
    if (error.status >= 500) return `${zh ? '服务暂时不可用，请稍后重试。' : 'The service is temporarily unavailable. Retry shortly.'}${reqSuffix(error.requestId)}`;
    return `${zh ? '保存失败，请重试。' : 'Save failed. Retry.'}${reqSuffix(error.requestId)}`;
  }
  return zh ? '网络错误，资产未保存。请检查连接后重试。' : 'Network error. The asset was not saved. Check your connection and retry.';
};

const loadAssetColumnVisibility = (): AssetColumnVisibility => {
  try {
    const stored = window.localStorage.getItem(ASSET_COLUMN_STORAGE_KEY);
    const saved = stored ? JSON.parse(stored) as Record<string, unknown> : {};
    if (stored && ASSET_COLUMN_DEFS.every(({ key }) => (key === 'is_dumb_device' && !(key in saved)) || saved[key] === LEGACY_DEFAULT_ASSET_COLUMNS[key])) return { ...DEFAULT_ASSET_COLUMNS };
    return Object.fromEntries(ASSET_COLUMN_DEFS.map(({ key }) => [key, typeof saved[key] === 'boolean' ? saved[key] : DEFAULT_ASSET_COLUMNS[key]])) as AssetColumnVisibility;
  } catch {
    return { ...DEFAULT_ASSET_COLUMNS };
  }
};

const toFallbackTemplateExcelSerial = (value: unknown): number | null => {
  if (value instanceof Date) return (Date.UTC(value.getUTCFullYear(), value.getUTCMonth(), value.getUTCDate()) - Date.UTC(1899, 11, 30)) / 86400000;
  const m = String(value ?? '').trim().match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
  if (!m) return null;
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const ts = Date.UTC(y, mo - 1, d);
  const parsed = new Date(ts);
  return parsed.getUTCFullYear() === y && parsed.getUTCMonth() === mo - 1 && parsed.getUTCDate() === d ? (ts - Date.UTC(1899, 11, 30)) / 86400000 : null;
};

const formatFallbackTemplateDateColumns = (XLSX: typeof XLSXTypes, ws: XLSXTypes.WorkSheet, headers: string[]) => {
  const dateCols = headers.map((h, i) => ({ h, i })).filter(({ h }) => ['购买日期', '保修到期', 'Purchase Date', 'Warranty Expiry'].includes(h));
  const range = ws['!ref'] ? XLSX.utils.decode_range(ws['!ref']) : null;
  if (!range || !dateCols.length) return;
  for (const { i } of dateCols) {
    for (let r = range.s.r + 1; r <= range.e.r; r += 1) {
      const cell = ws[XLSX.utils.encode_cell({ r, c: i })];
      if (!cell || cell.v === '' || cell.v == null) continue;
      const serial = typeof cell.v === 'number' ? cell.v : toFallbackTemplateExcelSerial(cell.v);
      if (serial == null || !Number.isFinite(serial)) continue;
      cell.v = serial; cell.t = 'n'; cell.z = FALLBACK_TEMPLATE_DATE_FORMAT;
    }
  }
};

const formatExcelDate = (val: any): string => {
  if (val instanceof Date) return val.toISOString().split('T')[0];
  const str = String(val).trim();
  if (!str) return '';
  if (/^\d+(\.\d+)?$/.test(str)) {
    const num = Number(str);
    if (num > 0) {
      const d = new Date(1899, 11, 30);
      d.setDate(d.getDate() + num);
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    }
  }
  const parts = str.split(/[-/.]/);
  if (parts.length === 3) {
    if (parts[0].length === 4) return `${parts[0]}-${parts[1].padStart(2, '0')}-${parts[2].padStart(2, '0')}`;
    if (parts[2].length === 4) {
      const parsed = new Date(str);
      if (!isNaN(parsed.getTime())) return `${parsed.getFullYear()}-${String(parsed.getMonth() + 1).padStart(2, '0')}-${String(parsed.getDate()).padStart(2, '0')}`;
    }
  }
  return str;
};

const normalizeWebProfile = (profile: any, defaultName = '', keepId = true) => ({
  ...(keepId && profile.id ? { id: profile.id } : {}),
  profile_name: String(profile.profile_name || '').trim() || defaultName,
  target_host: String(profile.target_host || '').trim(),
  scheme: profile.scheme === 'http' ? 'http' : 'https',
  port: parseInt(String(profile.port), 10) || (profile.scheme === 'http' ? 80 : 443),
  path: String(profile.path || '/').trim() || '/',
  enabled: profile.enabled !== false,
  credential_mode: profile.credential_mode === 'independent' ? 'independent' : 'inherit_asset',
  normal_username: String(profile.normal_username || '').trim(),
  normal_password: String(profile.normal_password || ''),
  admin_username: String(profile.admin_username || '').trim(),
  admin_password: String(profile.admin_password || ''),
  credential_id: String(profile.credential_id || '').trim(),
  admin_credential_id: String(profile.admin_credential_id || '').trim(),
});

const DISALLOWED_ACCESS_EXACT_FIELDS = new Set([
  'snmp_collection_enabled', 'snmp_community', 'community', 'snmp_credential_id',
  'snmp_credential_name', 'snmp_port', 'snmp_optical_power_mode', 'snmp_community_set',
  'username', 'password', 'normal_username', 'normal_password',
  'admin_username', 'admin_password', 'enable_password',
  'credential_id', 'admin_credential_id', 'ssh_algorithm_profile',
  'winrm_enabled', 'winrm_port', 'winrm_auth_mode', 'winrm_tls_mode',
  'winrm_cert_fingerprint', 'web_profiles', 'remote_desktop_profiles',
  'telemetry_config', 'telemetry_enabled', 'auth_model', 'takeover_exempt_reason',
  'auto_rotate', 'enable_rotation', 'password_rotation',
  'ssh_key', 'ssh_private_key', 'ssh_password', 'ssh_username', 'ssh_port', 'ssh_user',
]);
const DISALLOWED_ACCESS_PREFIXES = ['snmp_v3_', 'snmp_', 'ssh_', 'telemetry_', 'winrm_', 'auto_rotate', 'pam_', 'rotation_'];
const DISALLOWED_ACCESS_SUBSTRINGS = ['password', 'secret', 'private_key', 'snmp_community', 'community'];

const stripDisallowedAccessFields = (payload: Record<string, unknown>): Record<string, unknown> => {
  const cleaned: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(payload)) {
    const norm = key.trim().toLowerCase();
    if (
      DISALLOWED_ACCESS_EXACT_FIELDS.has(norm)
      || DISALLOWED_ACCESS_PREFIXES.some(prefix => norm.startsWith(prefix))
      || DISALLOWED_ACCESS_SUBSTRINGS.some(sub => norm.includes(sub))
    ) {
      continue;
    }
    cleaned[key] = value;
  }
  return cleaned;
};

const DISALLOWED_DCIM_FIELDS = new Set([
  'rack', 'rack_unit', 'rack_id', 'rack_position', 'rack_mount_kind',
  'rack_height_u', 'rack_placement_status', 'rack_placement_source',
  'rack_dimension_status', 'rack_location_note', 'rack_model_key', 'planned_start_u',
]);

const stripDisallowedDcimFields = (payload: Record<string, unknown>): Record<string, unknown> => {
  const cleaned: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(payload)) {
    if (DISALLOWED_DCIM_FIELDS.has(key.trim().toLowerCase())) continue;
    cleaned[key] = value;
  }
  return cleaned;
};

const formatAssetRackUnit = (raw?: string | null): string => {
  const trimmed = String(raw ?? '').trim();
  if (!trimmed) return '—';
  if (/^\d+(?:-\d+)?$/.test(trimmed)) return `U${trimmed}`;
  return trimmed;
};

const buildFormFromAsset = (
  a: Asset,
  mode: 'edit' | 'copy',
  options: { deviceAccessAllowed?: boolean; monitoringAllowed?: boolean } = {},
) => {
  const isCopy = mode === 'copy';
  const deviceAccessAllowed = options.deviceAccessAllowed ?? true;
  const monitoringAllowed = options.monitoringAllowed ?? true;
  const raw = a as any;
  return {
    asset_type: a.asset_type,
    asset_tag: isCopy ? (a.asset_tag ? `${a.asset_tag}-${Date.now().toString(36).slice(-4)}` : '') : a.asset_tag,
    serial_number: isCopy ? '' : a.serial_number,
    vendor: a.vendor, model: a.model, hostname: isCopy ? '' : a.hostname,
    site_id: a.site_id || '', rack: a.rack, rack_id: isCopy ? '' : (a.rack_id || ''), rack_unit: isCopy ? '' : a.rack_unit,
    u_height: String(a.u_height ?? 1),
    planned_start_u: a.planned_start_u != null ? String(a.planned_start_u) : '',
    management_ip: isCopy ? '' : a.management_ip, business_ip: isCopy ? '' : a.business_ip,
    mac_address: isCopy ? '' : (a.mac_address || ''),
    physical_location: a.physical_location || '',
    device_role: a.device_role, vlan: a.vlan || '', uplink_switch: a.uplink_switch || '', uplink_port: a.uplink_port || '',
    status: a.status, lifecycle_status: isCopy ? (a.asset_type === 'dumb_device' ? 'production' : 'staging') : (a.lifecycle_status || 'staging'),
    asset_origin: isCopy ? 'new' : (a.asset_origin || 'legacy'), takeover_exempt_reason: '',
    purchase_date: a.purchase_date, warranty_expiry: a.warranty_expiry, department: a.department, notes: a.notes,
    platform: a.asset_type === 'dumb_device' ? '' : (isCopy ? (a.platform || (a.asset_type === 'server' ? 'linux' : 'cisco_ios')) : normalizeImportedPlatform(raw.platform || (a.asset_type === 'server' ? 'linux' : 'cisco_ios'))),
    connection_method: raw.connection_method || (a.asset_type === 'dumb_device' ? 'icmp_only' : 'ssh'),
    ssh_algorithm_profile: (isCopy || !deviceAccessAllowed) ? 'auto' : (a.ssh_algorithm_profile || 'auto'),
    username: deviceAccessAllowed ? (raw.username || '') : '', password: '',
    normal_username: deviceAccessAllowed ? (raw.normal_username || '') : '', normal_password: '',
    admin_username: deviceAccessAllowed ? (raw.admin_username || '') : '', admin_password: '', enable_password: '',
    auth_model: 'dual',
    snmp_community: (isCopy && deviceAccessAllowed) ? (a.snmp_community || '') : '',
    snmp_port: deviceAccessAllowed ? String(raw.snmp_port || '161') : '161',
    snmp_collection_enabled: (deviceAccessAllowed && monitoringAllowed) ? raw.snmp_collection_enabled !== false : false,
    snmp_optical_power_mode: (deviceAccessAllowed && monitoringAllowed) ? (a.snmp_optical_power_mode || 'auto') : 'auto',
    snmp_credential_id: deviceAccessAllowed ? (raw.snmp_credential_id || '') : '',
    snmp_community_set: deviceAccessAllowed ? Boolean(raw.snmp_community_set) : false,
    management_port: String(a.management_port ?? '22'),
    winrm_enabled: deviceAccessAllowed ? Boolean(a.winrm_enabled) : false, winrm_port: String(a.winrm_port ?? 5986),
    winrm_auth_mode: a.winrm_auth_mode || 'ntlm', winrm_tls_mode: a.winrm_tls_mode || 'pin_fingerprint',
    winrm_cert_fingerprint: deviceAccessAllowed ? (a.winrm_cert_fingerprint || '') : '',
    device_category: a.device_category || '', function: a.function || '', zone: a.zone || 'Unknown',
    power_watts: a.power_watts != null ? String(a.power_watts) : '',
    credential_id: deviceAccessAllowed ? (raw.credential_id || '') : '',
    admin_credential_id: deviceAccessAllowed ? (raw.admin_credential_id || '') : '',
    tag_ids: (a.tags || []).filter(t => t.category !== 'system_auto').map(t => t.id),
    web_profiles: deviceAccessAllowed
      ? (a.web_profiles || []).map(p => ({
        ...(isCopy ? {} : p),
        profile_name: p.profile_name, target_host: p.target_host || '', scheme: p.scheme, port: String(p.port), path: p.path, enabled: p.enabled,
        credential_mode: p.credential_mode || 'inherit_asset',
        normal_username: p.normal_username || '', normal_password: '',
        admin_username: p.admin_username || '', admin_password: '',
        credential_id: p.credential_id || '', admin_credential_id: p.admin_credential_id || '',
      }))
      : [],
  };
};

const AssetManagementTab: React.FC<AssetManagementTabProps> = ({ language, currentUser }) => {
  const { systemInfo, hasModule, isReadOnlyModule, isExpiredReadonly } = useSystem();
  const dcimAllowed = hasModule('dcim');
  const monitoringAllowed = hasModule('monitoring');
  const pamAllowed = hasModule('pam');
  const deviceAccessAllowed = (
    monitoringAllowed
    || pamAllowed
    || hasModule('ipam')
    || hasModule('topology')
    || hasModule('config_basic')
    || hasModule('terminal_basic')
    || hasModule('automation')
  );
  const requireManagementIp = monitoringAllowed || pamAllowed;
  const terminalAllowed = hasModule('terminal_basic') || pamAllowed;
  const readOnlyAssets = isExpiredReadonly && isReadOnlyModule('cmdb') && !hasModule('cmdb');
  const userRole = currentUser?.role;
  const isViewerRole = userRole === 'Viewer';
  const canWriteAssets = !readOnlyAssets && !isViewerRole;
  const canDeleteAssets = !readOnlyAssets && (!userRole || userRole === 'Administrator');
  const refreshSharedAssetTotal = useInventoryStore(state => state.fetchAssetsTotal);
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const [assets, setAssets] = useState<Asset[]>([]);
  const [sites, setSites] = useState<Array<{ id: string; site_name: string; site_code: string }>>([]);
  const [summary, setSummary] = useState<AssetSummary | null>(null);
  const [summaryError, setSummaryError] = useState<AssetLoadIssue | null>(null);
  const [sitesError, setSitesError] = useState<AssetLoadIssue | null>(null);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [loading, setLoading] = useState(true);
  const [assetError, setAssetError] = useState<AssetLoadIssue | null>(null);
  const [assetsLastLoadedAt, setAssetsLastLoadedAt] = useState<Date | null>(null);
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [vendorFilter, setVendorFilter] = useState('all');
  const [dcFilter, setDcFilter] = useState('all');
  const [deptFilter, setDeptFilter] = useState('all');
  const [severityFilter, setSeverityFilter] = useState('all');
  const [lifecycleFilter, setLifecycleFilter] = useState('all');
  const [deviceCategoryFilter, setDeviceCategoryFilter] = useState('');
  const [tagFilter, setTagFilter] = useState<string[]>([]);
  const [assetColumns, setAssetColumns] = useState<AssetColumnVisibility>(() => loadAssetColumnVisibility());
  const [terminalSession, setTerminalSession] = useState<(AssetTerminalTarget & { token: string; title: string }) | null>(null);
  const [localTerminalMfa, setLocalTerminalMfa] = useState<{ target: AssetTerminalTarget; fixedPin: string; code: string; visible: boolean } | null>(null);
  const [terminalInput, setTerminalInput] = useState('');
  const [terminals, setTerminals] = useState<Record<string, { term: XTerm; fit: FitAddon }>>({});
  const [approvalData, setApprovalData] = useState({ ticket: '', reason: '', mfa: '' });
  const [isApproved, setIsApproved] = useState(false);
  const [terminalTarget, setTerminalTarget] = useState<Asset | null>(null);
  const [terminalAccessLevel, setTerminalAccessLevel] = useState<'normal' | 'admin'>('normal');
  const [terminalReason, setTerminalReason] = useState('');
  const [terminalRequesting, setTerminalRequesting] = useState(false);
  const [feedbackMsg, setFeedbackMsg] = useState<{ type: 'success' | 'error' | 'warning' | 'info'; text: string; description?: string; details?: string[] } | null>(null);
  const [importInProgress, setImportInProgress] = useState(false);
  const [batchDeleting, setBatchDeleting] = useState(false);
  const [batchSnmpSyncing, setBatchSnmpSyncing] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [drawerAsset, setDrawerAsset] = useState<Asset | null>(null);
  const [detailRefreshKey, setDetailRefreshKey] = useState(0);
  const [stackModal, setStackModal] = useState<{ mode: 'import' | 'members'; asset?: Asset | null } | null>(null);
  const [showModal, setShowModal] = useState(false);
  const [editingAsset, setEditingAsset] = useState<Asset | null>(null);
  const [form, setForm] = useState({ ...EMPTY_FORM });
  const [saving, setSaving] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<Asset | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [showProductionConfirm, setShowProductionConfirm] = useState(false);
  const [showBatchTakeoverConfirm, setShowBatchTakeoverConfirm] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);
  const [showEnableSecret, setShowEnableSecret] = useState(false);
  const [showAdvancedFilter, setShowAdvancedFilter] = useState(false);
  const [rotatingAssetId, setRotatingAssetId] = useState<string | null>(null);
  const [batchTakeoverResults, setBatchTakeoverResults] = useState<BatchTakeoverResult[]>([]);
  const [batchSnmpSyncResults, setBatchSnmpSyncResults] = useState<BatchSnmpSyncResult[]>([]);
  const [syncRows, setSyncRows] = useState<SyncRow[]>([]);
  const [importJobProgress, setImportJobProgress] = useState<ImportJobProgress | null>(null);
  const [allRacks, setAllRacks] = useState<any[]>([]);
  const [showValidationModal, setShowValidationModal] = useState(false);
  const [missingRacks, setMissingRacks] = useState<MissingRackInfo[]>([]);
  const [pendingImportPayload, setPendingImportPayload] = useState<any[]>([]);
  const [pendingImportRowOrigins, setPendingImportRowOrigins] = useState<ImportRowOrigin[]>([]);
  const [validationModalSaving, setValidationModalSaving] = useState(false);
  const [allTags, setAllTags] = useState<TagDefinition[]>([]);
  const assetScrollContainerRef = React.useRef<HTMLDivElement>(null);
  const assetFetchSequenceRef = React.useRef(0);
  const assetFetchAbortRef = React.useRef<AbortController | null>(null);
  const summaryFetchSequenceRef = React.useRef(0);
  const localTerminalLaunching = React.useRef(false);
  const terminalWsRef = React.useRef<WebSocket | null>(null);
  const terminalInitializingRef = React.useRef<Set<string>>(new Set());
  const editFormBaselineRef = React.useRef<Record<string, any> | null>(null);
  const saveInFlightRef = React.useRef(false);
  const batchTakeoverDialogRef = React.useRef<HTMLDivElement>(null);
  const batchTakeoverDialogTitleId = React.useId();
  const batchTakeoverDialogDescriptionId = React.useId();
  const fileInputRef = React.useRef<HTMLInputElement>(null);
  const importInProgressRef = React.useRef(false);
  const importLifetimeRef = React.useRef(0);
  const importPollRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const snmpEnrichmentRefreshRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const snmpEnrichmentRefreshActiveRef = React.useRef(false);
  const importJobPollRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const importJobPollTokenRef = React.useRef(0);
  const importJobRefreshRef = React.useRef<(listOnly?: boolean) => Promise<unknown>>(async () => undefined);
  const rotationPollRef = React.useRef<any>(null);
  const batchTakeoverPollRef = React.useRef<any>(null);
  const visibleAssetColumns = ASSET_COLUMN_DEFS.filter(c => assetColumns[c.key]);
  const importJobPercent = importJobProgress && importJobProgress.total > 0
    ? Math.max(0, Math.min(100, Math.round((importJobProgress.processed / importJobProgress.total) * 100)))
    : 0;
  useEscapeClose(showBatchTakeoverConfirm, () => setShowBatchTakeoverConfirm(false));
  useFocusTrap(batchTakeoverDialogRef, showBatchTakeoverConfirm, '[data-batch-takeover-cancel]');
  const launchAssetTerminal = async (target: AssetTerminalTarget, mfa?: { fixedPin: string; code: string }) => {
    if (!terminalAllowed || localTerminalLaunching.current) return;
    if (target.accessLevel === 'admin' && !mfa) { setLocalTerminalMfa({ target, fixedPin: '', code: '', visible: false }); return; }
    const { app, path } = getLocalTerminalConfig();
    localTerminalLaunching.current = true; setLocalTerminalMfa(null);
    try {
      const response = await fetch('/api/system/launch-terminal', {
        method: 'POST', headers: authHeaders(true),
        body: JSON.stringify({ app_type: app, path, host: target.device.ip_address, access_level: target.accessLevel, ...(mfa ? { fixed_pin: mfa.fixedPin, mfa_code: mfa.code } : {}) }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.success) {
        setFeedbackMsg({ type: 'error', text: result.error || result.detail || (zh ? '无法创建本地终端会话' : 'Unable to create the local terminal session') });
        return;
      }
      if (result.client_side) await launchTerminalAgent(result.session_token, app, path, result.terminal_mode);
      setTerminalSession((cur) => (cur === target ? null : cur));
    } catch (error) {
      setFeedbackMsg({ type: 'error', text: formatTerminalAgentError(error, zh) });
    } finally { localTerminalLaunching.current = false; }
  };
  const initTerminal = (container: HTMLDivElement, id: string) => {
    if (terminals[id] || terminalInitializingRef.current.has(id)) return;
    terminalInitializingRef.current.add(id);
    void Promise.all([import('xterm'), import('xterm-addon-fit'), import('xterm/css/xterm.css')]).then(([{ Terminal: XTermCtor }, { FitAddon }]) => {
      if (!container.isConnected) return;
      const term = new XTermCtor({ cursorBlink: true, fontSize: 12, fontFamily: 'JetBrains Mono, Menlo, Monaco, Consolas, "Courier New", monospace', theme: { background: '#0b1220', foreground: '#dbeafe', cursor: '#00bceb' } });
      const fitAddon = new FitAddon();
      term.loadAddon(fitAddon); term.open(container); fitAddon.fit();
      term.onData(data => { if (terminalWsRef.current?.readyState === WebSocket.OPEN) terminalWsRef.current.send(data); });
      setTerminals(prev => ({ ...prev, [id]: { term, fit: fitAddon } }));
    }).finally(() => { terminalInitializingRef.current.delete(id); });
  };
  const fetchAllRacks = useCallback(async () => {
    if (!dcimAllowed) {
      setAllRacks([]);
      return;
    }
    try {
      const data = await apiRequest<{ success?: boolean; data?: unknown }>('/api/racks');
      if (data.success && Array.isArray(data.data)) setAllRacks(data.data);
      else throw new Error('Invalid rack lookup response');
    } catch (error) { setFeedbackMsg({ type: 'error', text: getAssetLoadIssue(error, language, zh ? '机柜选项' : 'Rack options').message }); }
  }, [dcimAllowed, language, zh]);
  useEffect(() => { void fetchAllRacks(); }, [fetchAllRacks]);
  useEffect(() => {
    apiRequest<{ data?: unknown }>('/api/tags/definitions')
      .then(p => { if (!Array.isArray(p?.data)) throw new Error('Invalid tag lookup response'); setAllTags(p.data as TagDefinition[]); })
      .catch(error => setFeedbackMsg({ type: 'error', text: getAssetLoadIssue(error, language, zh ? '标签选项' : 'Tag options').message }));
  }, [language, zh]);
  useEffect(() => { try { window.localStorage.setItem(ASSET_COLUMN_STORAGE_KEY, JSON.stringify(assetColumns)); } catch { /* ignore */ } }, [assetColumns]);
  useEffect(() => () => {
    importLifetimeRef.current += 1; summaryFetchSequenceRef.current += 1; assetFetchSequenceRef.current += 1;
    assetFetchAbortRef.current?.abort(); assetFetchAbortRef.current = null;
    importInProgressRef.current = false;
    if (importPollRef.current) clearTimeout(importPollRef.current);
    if (snmpEnrichmentRefreshRef.current) clearTimeout(snmpEnrichmentRefreshRef.current);
    snmpEnrichmentRefreshActiveRef.current = false; importJobPollTokenRef.current += 1;
    if (importJobPollRef.current) clearTimeout(importJobPollRef.current);
    importJobPollRef.current = null;
    if (rotationPollRef.current) clearInterval(rotationPollRef.current);
    if (batchTakeoverPollRef.current) clearInterval(batchTakeoverPollRef.current);
  }, []);
  const fetchSummary = useCallback(async () => {
    const seq = ++summaryFetchSequenceRef.current;
    try {
      const request = apiRequest<AssetSummary>('/api/assets/summary');
      void refreshSharedAssetTotal(undefined, request);
      const payload = await request;
      if (seq !== summaryFetchSequenceRef.current) return;
      setSummary(payload); setSummaryError(null);
    } catch (error) {
      if (seq === summaryFetchSequenceRef.current) setSummaryError(getAssetLoadIssue(error, language, zh ? '资产概览' : 'asset summary'));
    }
  }, [language, refreshSharedAssetTotal, zh]);
  const fetchSites = useCallback(async () => {
    try {
      const payload = await apiRequest<{ data?: unknown }>('/api/cmdb/sites');
      if (!Array.isArray(payload?.data)) throw new Error('Invalid site lookup response');
      setSites(payload.data as Array<{ id: string; site_name: string; site_code: string }>); setSitesError(null);
    } catch (error) { setSitesError(getAssetLoadIssue(error, language, zh ? '站点选项' : 'site options')); }
  }, [language, zh]);
  const buildAssetParams = useCallback((requestedPage: number, requestedPageSize: number) => {
    const params = new URLSearchParams({ page: String(requestedPage), page_size: String(requestedPageSize) });
    if (debouncedSearch.trim()) params.set('q', debouncedSearch.trim());
    if (typeFilter !== 'all') params.set('asset_type', typeFilter);
    if (statusFilter !== 'all') params.set('status', statusFilter);
    if (vendorFilter !== 'all') params.set('vendor', vendorFilter);
    if (dcFilter !== 'all') params.set('site_id', dcFilter);
    if (deptFilter !== 'all') params.set('department', deptFilter);
    if (deviceCategoryFilter) params.set('device_category', deviceCategoryFilter);
    if (lifecycleFilter !== 'all') params.set('lifecycle_status', lifecycleFilter);
    if (severityFilter !== 'all') params.set('severity', severityFilter);
    if (tagFilter.length > 0) params.set('tag_ids', tagFilter.join(','));
    return params;
  }, [debouncedSearch, typeFilter, statusFilter, vendorFilter, dcFilter, deptFilter, deviceCategoryFilter, lifecycleFilter, severityFilter, tagFilter]);
  const lastAssetQuery = React.useRef('');
  const fetchAssets = useCallback(async ({ silent = false }: { silent?: boolean } = {}) => {
    const seq = ++assetFetchSequenceRef.current;
    const query = buildAssetParams(page, pageSize).toString();
    const clearList = () => {
      setAssets([]);
      setTotal(0);
      setSelectedIds(new Set());
      setAssetsLastLoadedAt(null);
    };
    if (lastAssetQuery.current !== query) clearList();
    assetFetchAbortRef.current?.abort();
    const controller = new AbortController();
    assetFetchAbortRef.current = controller;
    if (!silent) setLoading(true);
    setAssetError(null);
    try {
      const payload = await apiRequest<{ items?: unknown; total?: unknown }>(
        `/api/assets?${query}`,
        { signal: controller.signal },
      );
      if (controller.signal.aborted || seq !== assetFetchSequenceRef.current) return;
      if (!Array.isArray(payload.items)) throw new Error('Invalid asset list response');
      const nextItems = payload.items as Asset[];
      const nextTotal = Number(payload.total) || 0;
      if (page > 1 && nextItems.length === 0 && nextTotal > 0) {
        setTotal(nextTotal);
        setPage(Math.max(1, Math.ceil(nextTotal / pageSize)));
        return;
      }
      lastAssetQuery.current = query;
      setAssets(nextItems);
      setTotal(nextTotal);
      setAssetsLastLoadedAt(new Date());
      setDrawerAsset(prev => {
        if (!prev) return prev;
        const refreshed = nextItems.find(item => item.id === prev.id);
        return refreshed ?? prev;
      });
    } catch (error) {
      if (controller.signal.aborted || (error instanceof Error && error.name === 'AbortError')) return;
      if (seq !== assetFetchSequenceRef.current) return;
      const issue = getAssetLoadIssue(error, language, zh ? '资产列表' : 'asset list');
      if (issue.permissionDenied) {
        clearList();
        setDrawerAsset(null);
      }
      setAssetError(issue);
    } finally {
      if (assetFetchAbortRef.current === controller) assetFetchAbortRef.current = null;
      if (seq === assetFetchSequenceRef.current) setLoading(false);
    }
  }, [buildAssetParams, language, page, pageSize, zh]);
  useEffect(() => { importJobRefreshRef.current = listOnly => listOnly
    ? fetchAssets({ silent: true })
    : Promise.all([fetchAssets({ silent: true }), fetchSummary()]); }, [fetchAssets, fetchSummary]);
  const stopImportJobPolling = useCallback(() => {
    importJobPollTokenRef.current += 1;
    if (importJobPollRef.current) clearTimeout(importJobPollRef.current);
    importJobPollRef.current = null; setImportJobProgress(null);
  }, []);
  const startImportJobPolling = useCallback((batchId: string) => {
    stopImportJobPolling();
    const token = importJobPollTokenRef.current;
    const startedAt = Date.now();
    let consecutiveErrors = 0;
    let lastProcessed = 0;
    setSyncRows([]);
    const isActive = () => token === importJobPollTokenRef.current;
    const finish = () => { importJobPollTokenRef.current += 1; if (importJobPollRef.current) clearTimeout(importJobPollRef.current); importJobPollRef.current = null; setImportJobProgress(null); };
    const refreshList = () => { void importJobRefreshRef.current().catch(() => undefined); };
    const schedule = () => { if (isActive()) importJobPollRef.current = setTimeout(() => { importJobPollRef.current = null; void poll(); }, IMPORT_JOB_POLL_INTERVAL_MS); };
    const poll = async () => {
      if (!isActive()) return;
      if (Date.now() - startedAt >= IMPORT_JOB_POLL_TIMEOUT_MS) {
        finish();
        setFeedbackMsg({ type: 'info', text: zh ? '后台识别仍在进行，已停止自动跟踪，可稍后刷新资产列表查看结果' : 'Background identification is still running; automatic tracking stopped. Refresh the asset list later to view the results.' });
        return;
      }
      let job: AssetImportJob;
      try { job = await fetchAssetImportJob(batchId); } catch (error) {
        if (!isActive()) return;
        if (error instanceof ApiError && error.status === 404) {
          finish(); refreshList();
          setFeedbackMsg({ type: 'warning', text: zh ? '未找到后台识别任务，已停止跟踪并刷新资产列表' : 'The background identification job was not found; tracking stopped and the asset list was refreshed.' });
          return;
        }
        if (++consecutiveErrors >= IMPORT_JOB_MAX_CONSECUTIVE_ERRORS) {
          finish();
          setFeedbackMsg({ type: 'warning', text: zh ? '无法获取后台识别进度，已停止跟踪，可稍后刷新资产列表查看结果' : 'Unable to read background identification progress; tracking stopped. Refresh the asset list later to view the results.' });
          return;
        }
        schedule(); return;
      }
      if (!isActive()) return;
      consecutiveErrors = 0;
      if (Array.isArray(job.summary.sync_rows)) setSyncRows(job.summary.sync_rows as SyncRow[]);
      const summaryDetails = formatImportJobSummaryDetails(job.summary);
      if (job.status === 'completed') {
        finish(); refreshList();
        setFeedbackMsg({ type: job.failed > 0 ? 'warning' : 'success', text: zh ? `后台识别完成：成功 ${job.succeeded} 台，失败 ${job.failed} 台` : `Background identification completed: ${job.succeeded} succeeded, ${job.failed} failed`, details: summaryDetails.length ? summaryDetails : undefined });
        return;
      }
      if (job.status === 'failed' || job.status === 'interrupted') {
        finish(); refreshList();
        const details = [...(job.error ? [job.error] : []), ...summaryDetails].slice(0, 8);
        setFeedbackMsg({ type: 'warning', text: zh ? `后台识别${job.status === 'interrupted' ? '已中断' : '失败'}：已处理 ${job.processed}/${job.total}，成功 ${job.succeeded} 台，失败 ${job.failed} 台` : `Background identification ${job.status === 'interrupted' ? 'was interrupted' : 'failed'}: ${job.processed}/${job.total} processed, ${job.succeeded} succeeded, ${job.failed} failed`, details: details.length ? details : undefined });
        return;
      }
      if (job.processed > lastProcessed && !assetFetchAbortRef.current) {
        lastProcessed = job.processed;
        void importJobRefreshRef.current(true).catch(() => undefined);
      }
      setImportJobProgress({ batchId, status: job.status, processed: job.processed, total: job.total });
      schedule();
    };
    setImportJobProgress({ batchId, status: 'pending', processed: 0, total: 0 });
    schedule();
  }, [stopImportJobPolling, zh]);
  const exportAssetData = useCallback(async () => {
    const allAssets = await fetchAllAssetPages(async (reqPage, reqPageSize) => {
      const response = await fetch(`/api/assets?${buildAssetParams(reqPage, reqPageSize)}`, { headers: authHeaders() });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || payload.message || (zh ? '读取完整资产清单失败' : 'Failed to load the complete asset list'));
      if (!Array.isArray(payload.items)) throw new Error(zh ? '资产清单响应格式无效' : 'Invalid asset list response');
      return { items: payload.items as Asset[], total: Number(payload.total) || 0 };
    });
    return buildAssetExportData(allAssets, ASSET_COLUMN_DEFS, zh ? 'zh' : 'en');
  }, [buildAssetParams, zh]);
  useEffect(() => { void fetchSummary(); }, [fetchSummary]);
  useEffect(() => { void fetchSites(); }, [fetchSites]);
  useEffect(() => { void fetchAssets(); }, [fetchAssets]);
  useEffect(() => {
    if (search === '') {
      setDebouncedSearch(prev => (prev === '' ? prev : ''));
      setPage(prev => (prev === 1 ? prev : 1));
      return;
    }
    const timer = setTimeout(() => {
      setDebouncedSearch(prev => (prev === search ? prev : search));
      setPage(prev => (prev === 1 ? prev : 1));
    }, 250);
    return () => clearTimeout(timer);
  }, [search]);
  useEffect(() => {
    setSelectedIds(prev => (prev.size === 0 ? prev : new Set()));
  }, [page, pageSize, debouncedSearch, typeFilter, statusFilter, vendorFilter, dcFilter, deptFilter, deviceCategoryFilter, lifecycleFilter, severityFilter, tagFilter]);
  const withPageReset = <T,>(setter: React.Dispatch<React.SetStateAction<T>>) => (next: T) => { setter(next); setPage(1); };
  useEffect(() => {
    if (!feedbackMsg || rotatingAssetId || (importInProgress && feedbackMsg.type === 'info') || (batchSnmpSyncing && feedbackMsg.type === 'info')) return;
    if ((feedbackMsg.type === 'warning' || feedbackMsg.type === 'error') && feedbackMsg.details?.length) return;
    const t = setTimeout(() => setFeedbackMsg(null), feedbackMsg.type === 'error' || feedbackMsg.type === 'warning' ? 10000 : 5000);
    return () => clearTimeout(t);
  }, [feedbackMsg, importInProgress, rotatingAssetId, batchSnmpSyncing]);
  const vendorList = useMemo(() => (summary?.by_vendor ? Object.keys(summary.by_vendor).sort() : []), [summary]);
  const dcList = useMemo(() => sites.map(s => ({ value: s.id, label: s.site_name || s.site_code || s.id })).sort((a, b) => a.label.localeCompare(b.label)), [sites]);
  const deptList = useMemo(() => (summary?.by_department ? Object.keys(summary.by_department).sort() : []), [summary]);
  const criticalCount = summary?.by_severity?.critical ?? 0;
  const majorCount = summary?.by_severity?.major ?? 0;
  const warningCount = summary?.by_severity?.warning ?? 0;
  const healthyCount = summary?.by_severity?.healthy ?? 0;
  const totalCount = summary ? (summary.total ?? ((summary.by_type?.network_device ?? 0) + (summary.by_type?.server ?? 0) + (summary.by_type?.dumb_device ?? 0))) : 0;
  const displayAssets = assets;
  const shouldVirtualizeAssets = displayAssets.length > 60;
  const assetRowVirtualizer = useVirtualizer({
    count: shouldVirtualizeAssets ? displayAssets.length : 0,
    getScrollElement: () => assetScrollContainerRef.current,
    estimateSize: () => 48, overscan: 12,
  });
  const hasFilters = Boolean(search.trim() || typeFilter !== 'all' || statusFilter !== 'all' || tagFilter.length > 0 || vendorFilter !== 'all' || dcFilter !== 'all' || deptFilter !== 'all' || lifecycleFilter !== 'all' || deviceCategoryFilter || severityFilter !== 'all');
  const advancedFilterCount = [vendorFilter !== 'all', dcFilter !== 'all', deptFilter !== 'all', lifecycleFilter !== 'all', Boolean(deviceCategoryFilter)].filter(Boolean).length;
  const clearAllFilters = () => { setSearch(''); setDebouncedSearch(''); setTypeFilter('all'); setStatusFilter('all'); setTagFilter([]); setVendorFilter('all'); setDcFilter('all'); setDeptFilter('all'); setLifecycleFilter('all'); setDeviceCategoryFilter(''); setSeverityFilter('all'); setPage(1); };
  const openAdd = () => {
    setEditingAsset(null); editFormBaselineRef.current = null;
    setForm({
      ...EMPTY_FORM,
      snmp_collection_enabled: monitoringAllowed,
      snmp_optical_power_mode: monitoringAllowed ? EMPTY_FORM.snmp_optical_power_mode : 'auto',
    });
    setModalError(null); setShowEnableSecret(false); setShowModal(true);
  };
  const openEdit = (a: Asset) => {
    setEditingAsset(a); setModalError(null);
    setShowEnableSecret(deviceAccessAllowed && (!!(a as any).enable_password_set || !!(a as any).enable_password));
    const editForm = buildFormFromAsset(a, 'edit', { deviceAccessAllowed, monitoringAllowed });
    editFormBaselineRef.current = { ...editForm, tag_ids: [...editForm.tag_ids], web_profiles: editForm.web_profiles.map((p: any) => ({ ...p })) };
    setForm(editForm); setShowModal(true);
  };
  const openCopy = (a: Asset) => {
    setEditingAsset(null); editFormBaselineRef.current = null;
    setForm(buildFormFromAsset(a, 'copy', { deviceAccessAllowed, monitoringAllowed }));
    setModalError(null); setShowModal(true);
  };
  const startRotationPoll = useCallback((assetId: string) => {
    if (!pamAllowed) return;
    if (rotationPollRef.current) clearInterval(rotationPollRef.current);
    setRotatingAssetId(assetId);
    setFeedbackMsg({ type: 'info', text: zh ? '⏳ 口令上收中，上收成功后将自动投产...' : '⏳ Taking over credentials. Production status will be applied after success...' });
    let attempts = 0;
    const stop = (msg: { type: 'success' | 'warning'; text: string }, refresh: boolean) => {
      clearInterval(rotationPollRef.current); rotationPollRef.current = undefined; setRotatingAssetId(null);
      setFeedbackMsg(msg); if (refresh) void fetchAssets();
    };
    rotationPollRef.current = setInterval(async () => {
      attempts++;
      try {
        const r = await fetch(`/api/assets/${assetId}/rotation-status`, { headers: authHeaders() });
        if (!r.ok) return;
        const d = await r.json();
        if (d.rotation_status === 'completed') stop({ type: 'success', text: zh ? '✅ 已投产，默认口令已自动修改上收。' : '✅ Marked as production. Password auto-rotated.' }, true);
        else if (d.rotation_status === 'failed') stop({ type: 'warning', text: zh ? '⚠️ 口令自动轮换失败，投产已回滚。' : '⚠️ Auto-rotation failed, production reverted.' }, true);
        else if (attempts >= 60) stop({ type: 'warning', text: zh ? '口令上收超时，请稍后到凭据管理页面确认。' : 'Rotation timed out. Please check credentials page later.' }, false);
      } catch { /* ignore */ }
    }, 2000);
  }, [zh, fetchAssets]);
  const doSave = async (overrides: Record<string, unknown> = {}) => {
    if (saveInFlightRef.current) return;
    saveInFlightRef.current = true; setSaving(true); setModalError(null);
    try {
      const url = editingAsset ? `/api/assets/${editingAsset.id}` : '/api/assets';
      const plannedRaw = String(form.planned_start_u ?? '').trim();
      const plannedNum = plannedRaw ? parseInt(plannedRaw, 10) : NaN;
      const planned_start_u = !Number.isNaN(plannedNum) && plannedNum >= 1 && plannedNum <= 60 ? plannedNum : null;
      let normalizedPlatform = normalizeImportedPlatform(form.platform);
      if (form.asset_type === 'dumb_device') {
        normalizedPlatform = '';
      } else if (form.asset_type === 'server') {
        if (!SERVER_PLATFORMS.some(p => p.value === normalizedPlatform)) normalizedPlatform = 'linux';
      } else if (form.asset_type === 'network_device') {
        const vp = VENDOR_PLATFORMS[normalizeImportedVendor(String(form.vendor || ''))] || [];
        if (vp.length > 0 && !vp.some(p => p.value === normalizedPlatform)) normalizedPlatform = vp[0].value;
      }
      const reqSsh = String(overrides.ssh_algorithm_profile ?? form.ssh_algorithm_profile ?? 'auto');
      const normalizedSshProfile = SSH_ALGORITHM_PROFILE_VALUES.includes(reqSsh as typeof SSH_ALGORITHM_PROFILE_VALUES[number]) ? reqSsh : 'auto';
      const defaultProfileName = form.asset_type === 'server' ? 'BMC' : 'Web管理';
      const effectiveRack = String(overrides.rack ?? form.rack ?? '').trim();
      const effectiveRackIdRaw = 'rack_id' in overrides ? overrides.rack_id : form.rack_id;
      const normalizedRackId = effectiveRack ? (String(effectiveRackIdRaw ?? '').trim() || null) : null;
      const payload = {
        ...form, ...overrides, platform: normalizedPlatform, ssh_algorithm_profile: normalizedSshProfile,
        rack_id: normalizedRackId,
        u_height: Math.max(1, Math.min(60, parseInt(String(form.u_height), 10) || 1)),
        planned_start_u, power_watts: parseInt(String(form.power_watts), 10) || 0,
        winrm_port: parseInt(String(form.winrm_port), 10) || 5986,
        enable_password: isCiscoNetworkPlatform(form.asset_type, normalizedPlatform) ? (form.enable_password || '').trim() : '',
        web_profiles: (form.web_profiles || []).map((p: any) => normalizeWebProfile(p, defaultProfileName, true)),
      };
      const requestPayload: Record<string, unknown> = { ...payload };
      const baseline = editingAsset ? editFormBaselineRef.current : null;
      if (baseline) {
        const same = (field: string, v: unknown, o: unknown) =>
          field === 'power_watts' ? Number(v || 0) === Number(o || 0) : ((v == null || v === '') && (o == null || o === '')) || String(v) === String(o);
        const normProfiles = (ps: any[]) => (ps || []).map(p => ({ ...normalizeWebProfile(p, '', true), id: String(p.id || ''), port: String(normalizeWebProfile(p).port) }));
        if (JSON.stringify((form.tag_ids || []).map(String).sort()) === JSON.stringify((baseline.tag_ids || []).map(String).sort())) delete requestPayload.tag_ids;
        if (JSON.stringify(normProfiles(form.web_profiles || [])) === JSON.stringify(normProfiles(baseline.web_profiles || []))) delete requestPayload.web_profiles;
        const overrideFields = new Set(Object.keys(overrides));
        for (const [field, value] of Object.entries(payload)) {
          if (field !== 'tag_ids' && field !== 'web_profiles' && !overrideFields.has(field) && field in baseline && same(field, value, baseline[field])) {
            delete requestPayload[field];
          }
        }
      }
      let finalPayload = deviceAccessAllowed ? requestPayload : stripDisallowedAccessFields(requestPayload);
      if (!dcimAllowed) finalPayload = stripDisallowedDcimFields(finalPayload);
      const data = await apiRequest<any>(url, { method: editingAsset ? 'PUT' : 'POST', body: JSON.stringify(finalPayload) });
      setShowModal(false); setShowProductionConfirm(false);
      setDetailRefreshKey(k => k + 1);
      void fetchAssets({ silent: true });
      const summaryFields = ['asset_type', 'status', 'lifecycle_status', 'vendor', 'platform', 'site_id', 'department'] as const;
      if (!editingAsset || summaryFields.some(f => String((payload as Record<string, unknown>)[f] ?? '') !== String((editingAsset as unknown as Record<string, unknown>)[f] ?? ''))) void fetchSummary();
      if (data?.rotation_pending && editingAsset) startRotationPoll(editingAsset.id);
      else if (data?.legacy_exempt) setFeedbackMsg({ type: 'success', text: zh ? '存量设备已免上收投产，可使用普通账号执行只读任务。' : 'Legacy device marked as production without takeover; read-only tasks remain available.' });
      else if (data?.password_rotated) setFeedbackMsg({ type: 'success', text: zh ? '已投产，默认口令已自动修改上收。' : 'Marked as production. Default password has been auto-rotated.' });
      else if (data?.lifecycle_reverted && data?.rotation_detail) { setFeedbackMsg({ type: 'warning', text: zh ? `口令自动轮换失败，投产已回滚: ${data.rotation_detail}` : `Auto-rotation failed, production transition reverted: ${data.rotation_detail}` }); void fetchAssets({ silent: true }); }
      else if (data?.rotation_detail) setFeedbackMsg({ type: 'warning', text: zh ? `已投产，但口令自动轮换失败: ${data.rotation_detail}` : `Marked as production, but auto-rotation failed: ${data.rotation_detail}` });
    } catch (error) {
      setShowProductionConfirm(false);
      setModalError(getAssetSaveErrorMessage(error, language, [
        String(form.password || ''), String(form.normal_password || ''), String(form.admin_password || ''),
        String(form.enable_password || ''), String(form.snmp_community || ''),
        ...(Array.isArray(form.web_profiles) ? form.web_profiles.flatMap((p: any) => [String(p.normal_password || ''), String(p.admin_password || '')]) : []),
      ]));
    } finally { saveInFlightRef.current = false; setSaving(false); }
  };
  const handleSave = async () => {
    const missing = getMissingAssetRequiredFields(form, { requireManagementIp });
    if (!editingAsset && missing.length > 0) {
      const labels = missing.map(f => assetRequiredFieldLabel(f, language)).join(zh ? '、' : ', ');
      setModalError(zh ? `请填写必填项：${labels}` : `Required fields: ${labels}`); return;
    }
    const mgmtIp = String(form.management_ip || '').trim();
    const isProdEdit = Boolean(editingAsset) && String(editingAsset?.lifecycle_status || '').trim().toLowerCase() === 'production';
    if ((!editingAsset || isProdEdit) && mgmtIp && !isValidIpAddress(mgmtIp)) {
      setModalError(zh ? `管理IP "${mgmtIp}" 格式不正确，请输入有效的 IPv4 或 IPv6 地址` : `Management IP "${mgmtIp}" is not a valid IP address`); return;
    }
    const bizIp = String(form.business_ip || '').trim();
    if (bizIp && !isValidIpAddress(bizIp)) {
      setModalError(zh ? `业务IP "${bizIp}" 格式不正确，请输入有效的 IPv4 或 IPv6 地址` : `Business IP "${bizIp}" is not a valid IP address`); return;
    }
    const oldLifecycle = editingAsset ? (editingAsset.lifecycle_status || 'staging') : 'staging';
    if (requireManagementIp && editingAsset && form.asset_type !== 'dumb_device' && form.lifecycle_status === 'production' && oldLifecycle !== 'production') {
      setModalError(null); setShowProductionConfirm(true); return;
    }
    await doSave();
  };
  const handleDelete = async () => {
    if (!deleteTarget) return;
    setDeleteError(null);
    try {
      await apiRequest(`/api/assets/${deleteTarget.id}`, { method: 'DELETE' });
      setDeleteTarget(null); void fetchAssets(); void fetchSummary();
      if (drawerAsset?.id === deleteTarget.id) setDrawerAsset(null);
    } catch (error) { setDeleteError(error instanceof Error ? error.message : (zh ? '删除资产失败' : 'Failed to delete asset')); }
  };
  const toggle = (id: string) => setSelectedIds(p => { const n = new Set(p); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const toggleAll = () => setSelectedIds(p => (displayAssets.length > 0 && displayAssets.every(a => p.has(a.id)) ? new Set() : new Set(displayAssets.map(a => a.id))));
  const clearSel = () => setSelectedIds(new Set());
  const handleBatchSnmpSync = async () => {
    if (!monitoringAllowed || readOnlyAssets || selectedIds.size === 0 || batchSnmpSyncing || batchDeleting) return;
    const assetIds = Array.from(selectedIds);
    setBatchSnmpSyncing(true); setBatchSnmpSyncResults([]);
    setFeedbackMsg({
      type: 'info',
      text: zh ? `正在重新同步 ${assetIds.length} 台设备的主机名和型号…` : `Retrying hostname and model sync for ${assetIds.length} device(s)…`,
      description: zh ? '型号查询会逐台进行；设备较多时请等待结果完成。' : 'Model queries run one device at a time; larger selections may take longer.',
    });
    try {
      const response = await fetch('/api/assets/batch-snmp-sync', { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ asset_ids: assetIds }) });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = typeof payload?.detail === 'string' ? payload.detail : typeof payload?.detail?.message === 'string' ? payload.detail.message : payload?.message;
        throw new Error(detail || (zh ? '手动同步请求失败，请稍后重试。' : 'Manual sync failed. Please retry shortly.'));
      }
      const results = Array.isArray(payload?.results) ? payload.results as BatchSnmpSyncResult[] : [];
      setBatchSnmpSyncResults(results);
      const byId = new Map(results.map(i => [i.asset_id, i]));
      setSelectedIds(new Set(assetIds.filter(id => byId.get(id)?.status !== 'synced')));
      const countFor = (s: BatchSnmpSyncResult['status']) => Number.isFinite(Number(payload?.[s])) ? Number(payload[s]) : results.filter(i => i.status === s).length;
      const [synced, partial, failed, skipped] = (['synced', 'partial', 'failed', 'skipped'] as const).map(countFor);
      const hasIncomplete = partial > 0 || failed > 0 || skipped > 0;
      setFeedbackMsg({
        type: hasIncomplete ? 'warning' : 'success',
        text: zh ? `同步完成：成功 ${synced} 台，部分完成 ${partial} 台，失败 ${failed} 台，跳过 ${skipped} 台。` : `Sync complete: ${synced} synced, ${partial} partial, ${failed} failed, ${skipped} skipped.`,
        description: hasIncomplete ? (zh ? '未完成的设备仍保持勾选，可检查原因后再次重试。' : 'Incomplete devices remain selected so you can review and retry them.') : undefined,
      });
      setDetailRefreshKey(k => k + 1);
      await Promise.all([fetchAssets({ silent: true }), fetchSummary()]);
    } catch (error) {
      setFeedbackMsg({ type: 'error', text: error instanceof Error ? error.message : (zh ? '手动同步失败，请检查网络后重试。' : 'Manual sync failed. Check the connection and retry.') });
      await fetchAssets({ silent: true });
    } finally { setBatchSnmpSyncing(false); }
  };
  const handleBatchDelete = async () => {
    if (selectedIds.size === 0 || batchDeleting || batchSnmpSyncing) return;
    if (!confirm(zh ? '确定删除选中的资产吗？' : 'Delete selected assets?')) return;
    const assetIds = Array.from(selectedIds);
    setBatchDeleting(true);
    setFeedbackMsg({ type: 'info', text: zh ? `正在删除 ${assetIds.length} 台资产…` : `Deleting ${assetIds.length} asset(s)…` });
    try {
      const response = await fetch('/api/assets/batch-delete', { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ asset_ids: assetIds }) });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result?.detail || result?.message || (zh ? '批量删除失败' : 'Batch delete failed'));
      const failedItems = Array.isArray(result.failed_items) ? result.failed_items as Array<{ asset_id?: string; message?: string }> : [];
      const failedCount = Number(result.failed ?? failedItems.length) || 0;
      const deletedCount = Number(result.deleted) || 0;
      const details = failedItems.slice(0, 8).map(i => `${i.asset_id || ''}${i.asset_id && i.message ? '：' : ''}${i.message || (zh ? '删除失败' : 'Delete failed')}`);
      setFeedbackMsg({
        type: failedCount > 0 ? 'warning' : 'success',
        text: zh ? `删除完成：成功 ${deletedCount} 台，失败 ${failedCount} 台` : `Delete complete: ${deletedCount} deleted, ${failedCount} failed`,
        details: details.length ? details : undefined,
      });
      setSelectedIds(new Set(failedItems.map(i => i.asset_id).filter((id): id is string => Boolean(id))));
      if (drawerAsset && assetIds.includes(drawerAsset.id) && !failedItems.some(i => i.asset_id === drawerAsset.id)) setDrawerAsset(null);
      await Promise.all([fetchAssets({ silent: true }), fetchSummary()]);
    } catch (error) {
      setFeedbackMsg({ type: 'error', text: error instanceof Error ? error.message : (zh ? '批量删除失败' : 'Batch delete failed') });
      await fetchAssets({ silent: true });
    } finally { setBatchDeleting(false); }
  };
  const handleBatchTakeover = async () => {
    if (!pamAllowed || readOnlyAssets || selectedIds.size === 0 || batchSnmpSyncing) return;
    setLoading(true);
    try {
      const r = await fetch('/api/assets/takeover/batch', { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ asset_ids: Array.from(selectedIds) }) });
      if (r.ok) {
        const data = await r.json();
        const results = Array.isArray(data.results) ? data.results as BatchTakeoverResult[] : [];
        setBatchTakeoverResults(results.map(i => (i.status === 'triggered' ? { ...i, status: 'running' } : i)));
        const triggered = results.filter(i => i.status === 'triggered');
        setFeedbackMsg(null);
        if (batchTakeoverPollRef.current) clearInterval(batchTakeoverPollRef.current);
        if (triggered.length) {
          const startedAt = Date.now();
          batchTakeoverPollRef.current = setInterval(async () => {
            const snapshots = await Promise.all(triggered.map(async item => {
              try {
                const res = await fetch(`/api/assets/${encodeURIComponent(item.id)}/rotation-status`, { headers: authHeaders() });
                const sd = await res.json().catch(() => ({}));
                const rs = String(sd.rotation_status || '').toLowerCase();
                if (rs === 'completed') return { ...item, status: 'completed', message: zh ? '口令上收成功，设备已投产' : 'Takeover completed; device is in production' };
                if (rs === 'failed') return { ...item, status: 'failed', message: sd.takeover_error || (zh ? '口令上收失败，已回滚' : 'Takeover failed and was rolled back') };
                return { ...item, status: 'running', message: zh ? '后台处理中...' : 'Processing in background...' };
              } catch {
                return { ...item, status: 'running', message: zh ? '正在等待设备返回结果...' : 'Waiting for device result...' };
              }
            }));
            setBatchTakeoverResults(prev => { const m = new Map(snapshots.map(i => [i.id, i])); return prev.map(i => m.get(i.id) || i); });
            const done = snapshots.every(i => i.status === 'completed' || i.status === 'failed');
            if (done || Date.now() - startedAt > 120000) {
              clearInterval(batchTakeoverPollRef.current); batchTakeoverPollRef.current = undefined;
              if (!done) setBatchTakeoverResults(prev => prev.map(i => (i.status === 'running' ? { ...i, status: 'timeout', message: zh ? '等待超时，请查看后端日志和设备状态' : 'Polling timed out; check backend logs and device status' } : i)));
              void fetchAssets();
            }
          }, 2000);
        }
        clearSel(); void fetchAssets();
      } else {
        const data = await r.json().catch(() => ({}));
        setFeedbackMsg({ type: 'error', text: data?.detail || (zh ? '批量上收请求失败' : 'Batch takeover request failed') });
      }
    } catch { setFeedbackMsg({ type: 'error', text: zh ? '批量操作失败' : 'Batch operation failed' }); }
    setLoading(false);
  };
  const batchTakeoverDisplayResults = useMemo(() => {
    const rows: BatchTakeoverResult[] = [];
    const blockedGroups = new Map<string, BatchTakeoverResult>();
    batchTakeoverResults.forEach(res => {
      if (res.status !== 'blocked_credential') { rows.push(res); return; }
      const key = res.credential_name || 'bound-credential';
      const existing = blockedGroups.get(key);
      if (existing) { existing.device_count = (existing.device_count || 1) + 1; existing.device_names = [...(existing.device_names || []), res.hostname || res.id]; }
      else blockedGroups.set(key, { ...res, id: `blocked:${key}`, device_count: 1, device_names: [res.hostname || res.id] });
    });
    return [...rows, ...blockedGroups.values()];
  }, [batchTakeoverResults]);
  const requestTerminalAccess = async () => {
    if (!pamAllowed || !terminalTarget) return;
    setTerminalRequesting(true);
    try {
      const r = await fetch('/api/pam/access-request', {
        method: 'POST', headers: authHeaders(true),
        body: JSON.stringify({
          asset_id: terminalTarget.id, access_level: terminalAccessLevel,
          reason: terminalReason.trim() || (terminalAccessLevel === 'normal' ? 'Direct access' : ''),
          requester_username: localStorage.getItem('netops_user') || 'unknown',
          ticket_id: approvalData.ticket, mfa_code: approvalData.mfa,
        }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) { setFeedbackMsg({ type: 'error', text: (data?.detail || (zh ? '申请失败' : 'Request failed')) as string }); return; }
      if (data.status === 'approved' || (terminalAccessLevel === 'admin' && isApproved)) {
        if (terminalAccessLevel === 'admin' && data.status !== 'approved') {
          await fetch(`/api/pam/access-requests/${data.request_id}/approve`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reviewer_username: 'system', comment: `MFA Verified: ${approvalData.ticket}`, ttl_minutes: 60 }) });
        }
        const sr = await fetch('/api/pam/terminal-session', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ request_id: data.request_id }) });
        const sd = await sr.json().catch(() => ({}));
        if (sr.ok && sd?.session_token) {
          setTerminalInput('');
          setTerminalSession({
            token: sd.session_token, title: `${sd.connect?.username || '-'}@${sd.connect?.host || '-'}:${sd.connect?.port || 22}`,
            accessLevel: terminalAccessLevel,
            device: { hostname: terminalTarget.hostname, ip_address: terminalTarget.management_ip, management_port: Number(terminalTarget.management_port || 22) || 22 },
          });
          setTerminalTarget(null); setTerminalReason(''); setApprovalData({ ticket: '', reason: '', mfa: '' }); setIsApproved(false);
        } else setFeedbackMsg({ type: 'error', text: (sd?.detail || (zh ? '终端会话创建失败' : 'Failed to create terminal session')) as string });
      } else {
        setFeedbackMsg({ type: 'info', text: zh ? `已提交申请，单号 ${data.request_id}，等待审批。` : `Request ${data.request_id} submitted, waiting for approval.` });
        setTerminalTarget(null);
      }
    } catch { setFeedbackMsg({ type: 'error', text: zh ? '网络异常' : 'Network error' }); }
    finally { setTerminalRequesting(false); }
  };
  const sendTerminalInput = () => {
    if (!terminalInput.trim()) return;
    if (terminalWsRef.current?.readyState !== WebSocket.OPEN) { setFeedbackMsg({ type: 'warning', text: zh ? '终端连接未就绪' : 'Terminal not ready' }); return; }
    terminalWsRef.current.send(`${terminalInput}\n`); setTerminalInput('');
  };
  const captureImportLifetime = () => { const lt = importLifetimeRef.current; return () => lt === importLifetimeRef.current; };
  const doImport = async (payload: any[], rowOrigins: ImportRowOrigin[] = []) => {
    setShowValidationModal(false);
    if (importInProgressRef.current) return;
    const isCurrent = captureImportLifetime();
    stopImportJobPolling();
    snmpEnrichmentRefreshActiveRef.current = false;
    if (snmpEnrichmentRefreshRef.current) clearTimeout(snmpEnrichmentRefreshRef.current);
    snmpEnrichmentRefreshRef.current = null;
    importInProgressRef.current = true; setImportInProgress(true);
    setFeedbackMsg({
      type: 'info', text: zh ? `正在导入 ${payload.length} 行` : `Importing ${payload.length} row(s)`,
      description: zh ? '已完成的资产会自动显示在列表中' : 'Completed assets will appear in the list automatically.',
    });
    let shouldRefreshAfterSnmpEnrichment = false;
    let pendingSnmpEnrichmentCount = 0;
    let importJobBatchId: string | null = null;
    const scheduleImportListRefresh = () => {
      if (!isCurrent() || !importInProgressRef.current) return;
      importPollRef.current = setTimeout(() => {
        importPollRef.current = null;
        if (!isCurrent() || !importInProgressRef.current) return;
        void fetchAssets({ silent: true }).finally(scheduleImportListRefresh);
      }, 1200);
    };
    scheduleImportListRefresh();
    try {
      const { formatAssetImportError, getMissingSnmpCredentialRows, limitImportErrorDetails } = await import('./importUtils');
      if (!isCurrent()) return;
      let requestPayload = deviceAccessAllowed
        ? payload
        : payload.map(row => stripDisallowedAccessFields(row as Record<string, unknown>));
      if (!dcimAllowed) {
        requestPayload = requestPayload.map(row => stripDisallowedDcimFields(row as Record<string, unknown>));
      }
      const r = await fetch('/api/assets/import?detailed=true', { method: 'POST', headers: authHeaders(true), body: JSON.stringify(requestPayload) });
      if (!isCurrent()) return;
      if (!r.ok) {
        const error = await r.json().catch(() => null);
        if (isCurrent()) {
          setFeedbackMsg({
            type: 'error',
            ...formatAssetImportError(error?.detail ?? error, language, {
              errors: error?.error?.details?.errors ?? error?.errors,
              rowOrigins,
            }),
          });
        }
        return;
      }
      const res = await r.json();
      if (!isCurrent()) return;
      const skippedItems = Array.isArray(res.skipped_items) ? res.skipped_items as AssetImportSkippedItem[] : [];
      const failedItems = Array.isArray(res.failed_items) ? res.failed_items as Array<Record<string, unknown>> : [];
      const skippedDetails = skippedItems.slice(0, 8).map(item => {
        const identity = [item.asset_tag, item.hostname].filter(Boolean).join(' / ') || 'Unknown row';
        const existingZh = item.existing_hostname ? `（现有设备：${item.existing_hostname}）` : '';
        const existingEn = item.existing_hostname ? ` (existing device: ${item.existing_hostname})` : '';
        if (item.reason === 'duplicate_asset_tag') return zh ? `${identity}：资产编号已存在${existingZh}` : `${identity}: asset tag already exists${existingEn}`;
        if (item.reason === 'duplicate_identity') {
          const fields = (item.duplicate_labels || []).map((l, idx) => `${l}「${item.duplicate_values?.[idx] || ''}」`).join('、');
          return zh ? `${identity}：${fields || '主机名/资产编号/序列号/管理IP'}已存在${existingZh}` : `${identity}: ${fields || 'hostname/asset tag/serial number/management IP'} already exists${existingEn}`;
        }
        return zh ? `${identity}：导入规则跳过` : `${identity}: skipped by import rule`;
      });
      if (res.skipped > skippedDetails.length) skippedDetails.push(zh ? `另有 ${res.skipped - skippedDetails.length} 条跳过记录未展开` : `${res.skipped - skippedDetails.length} more skipped rows are not shown`);
      const skippedCount = Number(res.skipped || 0);
      const failedCount = Number(res.failed ?? failedItems.length ?? 0);
      const failedDetails = limitImportErrorDetails(failedItems.map(item => {
        const rowNum = Number(item.row || 0);
        const origin = rowNum > 0 ? rowOrigins[rowNum - 1] : undefined;
        const identity = [item.asset_tag, item.hostname].filter(Boolean).join(' / ');
        const formatted = formatAssetImportError(
          { code: item.code, message: item.message, field: item.field, row: item.row, asset_tag: item.asset_tag, hostname: item.hostname },
          language,
          { field: item.field, rowOrigins },
        );
        const reason = [formatted.text, ...(formatted.details || [])].join(' ');
        const rowText = origin
          ? (zh ? `${origin.sheet} 第 ${origin.excelRow} 行` : `${origin.sheet} row ${origin.excelRow}`)
          : (zh ? `第 ${rowNum || '?'} 行` : `Row ${rowNum || '?'}`);
        return zh ? `${rowText}${identity ? `（${identity}）` : ''}：${reason}` : `${rowText}${identity ? ` (${identity})` : ''}: ${reason}`;
      }), zh);
      const resultRows = Array.isArray(res.results) ? res.results as Array<Record<string, unknown>> : undefined;
      const platformBindingResults = (resultRows || []).flatMap(item => {
        const b = item.snmp_identification as Record<string, unknown> | undefined;
        if (!b || typeof b !== 'object') return [];
        const status = String(b.platform_binding_status || '').trim().toLowerCase();
        return ['auto_bound', 'suggested', 'unbound', 'skipped'].includes(status)
          ? [{ row: Number(item.row || 0), status, profile: String(b.platform_profile_name || b.platform_profile_id || '').trim(), message: String(b.platform_binding_message || '').trim() }]
          : [];
      });
      const platformBindingDetails = platformBindingResults.slice(0, 8).map(({ row, status, profile, message }) => {
        const rNum = row || '?';
        const d = message ? `：${message}` : '';
        if (status === 'auto_bound') return zh ? `第 ${rNum} 行：已通过 SNMP 自动绑定平台${profile ? `「${profile}」` : ''}` : `Row ${rNum}: platform automatically bound from SNMP${profile ? ` (${profile})` : ''}`;
        if (status === 'suggested') return zh ? `第 ${rNum} 行：已找到平台候选${profile ? `「${profile}」` : ''}，需要人工确认${d}` : `Row ${rNum}: platform candidate${profile ? ` (${profile})` : ''} needs manual confirmation${d}`;
        if (status === 'unbound') return zh ? `第 ${rNum} 行：未自动绑定平台${d || '：请在网络设备页手动绑定'}` : `Row ${rNum}: platform was not auto-bound${d || '; bind it from Network Devices'}`;
        return zh ? `第 ${rNum} 行：跳过自动平台绑定${d}` : `Row ${rNum}: automatic platform binding was skipped${d}`;
      });
      const platformBindingNeedsAction = platformBindingResults.some(i => i.status === 'suggested' || i.status === 'unbound');
      const serialSyncRows = (resultRows || []).flatMap(item => {
        const ss = (item.snmp_identification as Record<string, unknown> | undefined)?.serial_sync as Record<string, unknown> | undefined;
        return ss && typeof ss === 'object' ? [{ row: Number(item.row || 0), hostname: String(item.hostname || item.asset_tag || ''), status: String(ss.status || ''), message: String(ss.message || '') }] : [];
      });
      const serialRefreshRows = serialSyncRows.filter(i => i.status === 'pending');
      const snmpSummary = res.snmp_identification && typeof res.snmp_identification === 'object' ? res.snmp_identification as Record<string, unknown> : {};
      pendingSnmpEnrichmentCount = Math.max(serialRefreshRows.length, Number(snmpSummary.pending || 0));
      shouldRefreshAfterSnmpEnrichment = pendingSnmpEnrichmentCount > 0;
      const serialRefreshDetails = serialRefreshRows.slice(0, 8).map(i => zh ? `第 ${i.row || '?'} 行${i.hostname ? `（${i.hostname}）` : ''}：正在使用已登记的 SNMP 配置重新采集整机 SN` : `Row ${i.row || '?'}${i.hostname ? ` (${i.hostname})` : ''}: refreshing chassis serials with the asset's saved SNMP profile`);
      const serialSyncSkippedDetails = serialSyncRows.filter(i => i.status === 'skipped' && i.message).slice(0, 8).map(i => zh ? `第 ${i.row || '?'} 行${i.hostname ? `（${i.hostname}）` : ''}：${i.message}` : `Row ${i.row || '?'}${i.hostname ? ` (${i.hostname})` : ''}: ${i.message}`);
      const createdRows = resultRows ? new Set(resultRows.filter(i => i.status === 'created').map(i => Number(i.row))) : undefined;
      const missingSnmpRows = deviceAccessAllowed && Number(res.created) > 0 ? getMissingSnmpCredentialRows(requestPayload, createdRows) : [];
      const missingSnmpDetails = missingSnmpRows.map(i => zh ? `第 ${i.row} 条（${i.identity}）：未填写 SNMP 社区名或 SNMPv2/v3 Profile，主机名和型号无法自动同步。请补充其中一项；SSH 登录凭据不能代替 SNMP 凭据。` : `Item ${i.row} (${i.identity}): no SNMP Community or SNMPv2/v3 profile was supplied, so hostname and model cannot sync automatically. Configure either one; SSH credentials do not replace SNMP credentials.`);
      const importDetails = [...failedDetails, ...missingSnmpDetails, ...platformBindingDetails, ...serialRefreshDetails, ...serialSyncSkippedDetails, ...skippedDetails];
      const telemetrySummary = res.telemetry_setup && typeof res.telemetry_setup === 'object' ? res.telemetry_setup as Record<string, unknown> : {};
      const telemetryResults = Array.isArray(telemetrySummary.items) ? telemetrySummary.items as Array<Record<string, unknown>> : [];
      const telemetryFailed = telemetryResults.filter(i => i.status === 'failed' || i.status === 'partial');
      const telemetryPending = Number(telemetrySummary.pending || 0);
      telemetryFailed.slice(0, 4).forEach(i => {
        const id = String(i.asset_tag || i.device_id || '');
        importDetails.push(zh ? `第 ${Number(i.row || '?')} 行${id ? `（${id}）` : ''}：Telemetry 配置登记失败：${String(i.message || '请检查采集器、证书和模板引用')}` : `Row ${Number(i.row || '?')}${id ? ` (${id})` : ''}: Telemetry setup failed: ${String(i.message || 'Check collector, TLS and template references')}`);
      });
      if (telemetryPending > 0) importDetails.push(zh ? `Telemetry 配置正在后台登记 ${telemetryPending} 台；订阅保持停用，需人工配置设备侧协议后再启用。` : `Telemetry setup is registering ${telemetryPending} device(s) in the background; subscriptions stay disabled until device-side configuration is completed.`);
      const missingSnmpSummary = missingSnmpRows.length > 0 ? (zh ? `；${missingSnmpRows.length} 台设备缺少 SNMP Community/Profile，无法自动同步主机名和型号` : `; ${missingSnmpRows.length} device(s) lack SNMP Community/Profile, so hostname and model cannot sync automatically`) : '';
      const telemetrySetupSummary = telemetryPending > 0
        ? (zh ? `；Telemetry 正在后台登记 ${telemetryPending} 台` : `; Telemetry setup pending for ${telemetryPending} device(s)`)
        : telemetryResults.length > 0 ? (zh ? `；Telemetry 已登记 ${Number(telemetrySummary.registered || 0)} 台，失败 ${Number(telemetrySummary.failed || 0)} 台` : `; Telemetry registered ${Number(telemetrySummary.registered || 0)}, failed ${Number(telemetrySummary.failed || 0)}`) : '';
      const enrichmentPending = Boolean(res.enrichment_pending);
      importJobBatchId = getAssetImportJobBatchId(res);
      const pendingEnrichmentSummary = serialRefreshRows.length > 0
        ? (zh ? '；重复资产正在使用已登记的 SNMP 配置重新采集整机 SN，列表会在采集期间自动刷新' : '; duplicate assets are refreshing chassis serials with their saved SNMP profile; the list will refresh during collection')
        : shouldRefreshAfterSnmpEnrichment ? (zh ? '；SNMP 身份和序列号正在后台采集，资产列表会自动刷新' : '; SNMP identity and chassis serials are collecting in the background; the asset list will refresh automatically')
        : enrichmentPending && importJobBatchId ? (zh ? '；设备名称、SNMP 身份和平台绑定正在后台识别，完成后资产列表会自动刷新' : '; device names, SNMP identity, and platform binding are being identified in the background; the asset list will refresh when finished')
        : enrichmentPending && missingSnmpRows.length === 0 ? (zh ? '；设备名称、SNMP 身份和平台绑定将在后台继续处理，稍后刷新网络设备页查看' : '; device names, SNMP identity, and platform binding will continue in the background; refresh Network Devices later to view them')
        : '';
      setFeedbackMsg({
        type: skippedCount > 0 || failedCount > 0 || missingSnmpRows.length > 0 || platformBindingNeedsAction || telemetryFailed.length > 0 ? 'warning' : 'success',
        text: zh ? `导入完成：新增 ${res.created} 条，跳过 ${skippedCount} 条，失败 ${failedCount} 条${missingSnmpSummary}${telemetrySetupSummary}${pendingEnrichmentSummary}` : `Import done: ${res.created} created, ${skippedCount} skipped, ${failedCount} failed${missingSnmpSummary}${telemetrySetupSummary}${pendingEnrichmentSummary}`,
        details: importDetails.length > 0 ? limitImportErrorDetails(importDetails, zh, Math.max(20, failedDetails.length)) : undefined,
      });
    } catch {
      if (isCurrent()) setFeedbackMsg({ type: 'error', text: zh ? '连接失败，导入未完成' : 'Connection failed, import incomplete' });
    } finally {
      if (isCurrent()) {
        importInProgressRef.current = false;
        if (importPollRef.current) clearTimeout(importPollRef.current);
        importPollRef.current = null; setImportInProgress(false);
        await Promise.all([fetchAssets({ silent: true }), fetchSummary(), fetchAllRacks()]);
        if (isCurrent() && importJobBatchId) startImportJobPolling(importJobBatchId);
        if (isCurrent() && shouldRefreshAfterSnmpEnrichment) {
          snmpEnrichmentRefreshActiveRef.current = true;
          const delays = [1_500, 4_000, 10_000, 20_000, 40_000, ...Array(Math.max(0, Math.ceil(pendingSnmpEnrichmentCount / 5) - 1)).fill(60_000)];
          let attempt = 0;
          const scheduleRefresh = () => {
            if (!isCurrent() || !snmpEnrichmentRefreshActiveRef.current) return;
            if (attempt >= delays.length) { snmpEnrichmentRefreshActiveRef.current = false; return; }
            snmpEnrichmentRefreshRef.current = setTimeout(() => {
              if (!isCurrent()) return;
              snmpEnrichmentRefreshRef.current = null;
              void fetchAssets({ silent: true }).finally(() => { attempt += 1; scheduleRefresh(); });
            }, delays[attempt]);
          };
          scheduleRefresh();
        }
      }
    }
  };
  const handleValidationConfirm = async (resolutions: Record<string, RackResolution>) => {
    setValidationModalSaving(true);
    try {
      const finalPayload: any[] = [];
      const finalOrigins: ImportRowOrigin[] = [];
      pendingImportPayload.forEach((row, index) => {
        const res = resolutions[`${row.site_id || row.datacenter || ''}|${row.rack || ''}`];
        if (res?.action === 'skip') return;
        const origin = pendingImportRowOrigins[index];
        if (res?.action === 'map') finalPayload.push({ ...row, rack_id: res.targetRack });
        else if (res?.action === 'unplaced') finalPayload.push({ ...row, rack: '', rack_id: null, rack_unit: '', planned_start_u: null });
        else finalPayload.push(row);
        if (origin) finalOrigins.push(origin);
      });
      if (finalPayload.length > 0) await doImport(finalPayload, finalOrigins);
      else setFeedbackMsg({ type: 'info', text: zh ? '所有异常行已被跳过，未导入任何数据' : 'All exception rows were skipped, no data imported' });
      setShowValidationModal(false);
    } catch (err: any) {
      setShowValidationModal(false);
      setFeedbackMsg({ type: 'error', text: err.message || (zh ? '处理异常失败' : 'Failed to process import validation') });
    } finally { setValidationModalSaving(false); }
  };
  const handleImport = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const isCurrent = captureImportLifetime();
    const reader = new FileReader();
    reader.onload = async (ev) => {
      if (!isCurrent()) return;
      try {
        const [XLSX, u] = await Promise.all([import('xlsx'), import('./importUtils')]);
        if (!isCurrent()) return;
        const wb = XLSX.read(new Uint8Array(ev.target?.result as ArrayBuffer), { type: 'array' });
        const mapped: Record<string, string>[] = [];
        const rowOrigins: ImportRowOrigin[] = [];
        const managementMethods: ManagementMethodImportRow[] = [];
        const remoteDesktopProfiles: RemoteDesktopProfileImportRow[] = [];
        const telemetrySubscriptions: TelemetrySubscriptionImportRow[] = [];
        const managementMethodErrors: string[] = [], remoteDesktopProfileErrors: string[] = [], telemetrySubscriptionErrors: string[] = [];
        const templateMismatchRows: string[] = [], snmpPreflightErrors: string[] = [], sshProfilePreflightErrors: string[] = [];
        const managementEntrySheets: Array<(typeof wb.Sheets)[string]> = [];
        for (const name of wb.SheetNames) {
          const ws = wb.Sheets[name];
          if (u.MANAGEMENT_ENTRY_SHEET_RE.test(name.trim())) { managementEntrySheets.push(ws); continue; }
          if (u.REMOTE_DESKTOP_PROFILE_SHEET_RE.test(name.trim())) {
            const parsed = await u.parseRemoteDesktopProfileSheet(ws);
            remoteDesktopProfiles.push(...parsed.rows); remoteDesktopProfileErrors.push(...parsed.errors); continue;
          }
          if (u.TELEMETRY_SUBSCRIPTION_SHEET_RE.test(name.trim())) {
            const parsed = await u.parseTelemetrySubscriptionSheet(ws);
            telemetrySubscriptions.push(...parsed.rows); telemetrySubscriptionErrors.push(...parsed.errors); continue;
          }
          const raw = XLSX.utils.sheet_to_json<Record<string, string>>(ws, { defval: '' });
          const { headerRow, columnsByField } = u.buildColumnMetaMap(ws, Object.keys(raw[0] || {}), COL_MAP, u.normalizeImportHeader);
          const sheetAssetType = u.assetTypeForSheetName(name);
          const isUnifiedAssetSheet = u.ASSET_INFO_SHEET_RE.test(name.trim());
          for (const [rowIndex, row] of raw.entries()) {
            const excelRow = headerRow + rowIndex + 1;
            const origin: ImportRowOrigin = { sheet: name, excelRow, columnsByField };
            const colRef = (field: string, fallback?: string) => u.formatImportFieldRef(field, origin, language, fallback);
            const obj: Record<string, string> = {};
            for (const [col, val] of Object.entries(row)) {
              const key = COL_MAP[u.normalizeImportHeader(col)];
              if (!key) continue;
              let v = String(val).trim();
              const valueMap = IMPORT_VALUE_MAP[key];
              if (valueMap) v = valueMap[v] || valueMap[v.toLowerCase()] || v;
              if (key === 'platform') v = normalizeImportedPlatform(v);
              if (key === 'asset_type') {
                const lv = v.toLowerCase();
                if (lv.includes('dumb') || lv.includes('哑终端') || lv.includes('非网管')) v = 'dumb_device';
                else if (lv.includes('server') || lv.includes('服务器')) v = 'server';
                else if (lv.includes('network') || lv.includes('网络') || lv.includes('switch') || lv.includes('router')) v = 'network_device';
              } else if (key === 'purchase_date' || key === 'warranty_expiry') v = formatExcelDate(val);
              obj[key] = v;
            }
            if (!(obj.hostname || obj.asset_tag || obj.management_ip)) continue;
            const rowPrefix = `${name} ${zh ? '第' : 'row '}${excelRow}${zh ? '行：' : ': '}`;
            let rowHasMismatch = false;
            let rowHasSnmpErr = false;
            let rowHasSshErr = false;
            if (obj.snmp_port) {
              const port = Number(obj.snmp_port);
              if (!Number.isInteger(port) || port < 1 || port > 65535) {
                snmpPreflightErrors.push(`${rowPrefix}${colRef('snmp_port')} ${zh ? 'SNMP端口必须是 1 到 65535 的整数' : 'must be an integer between 1 and 65535'}`);
                rowHasSnmpErr = true;
              }
            }
            if (obj.ssh_algorithm_profile && !SSH_ALGORITHM_PROFILE_VALUES.includes(obj.ssh_algorithm_profile as typeof SSH_ALGORITHM_PROFILE_VALUES[number])) {
              sshProfilePreflightErrors.push(`${rowPrefix}${colRef('ssh_algorithm_profile')} ${zh ? `SSH算法策略“${obj.ssh_algorithm_profile}”不受支持，请使用 auto、modern、legacy_compat 或 legacy_break_glass` : `unsupported SSH algorithm profile "${obj.ssh_algorithm_profile}"`}`);
              rowHasSshErr = true;
            }
            const missingFields = getMissingAssetRequiredFields(obj, { requireManagementIp });
            if (missingFields.length > 0) {
              const missingLabels = missingFields.map(f => colRef(f, assetRequiredFieldLabel(f, language))).join(zh ? '、' : ', ');
              templateMismatchRows.push(`${rowPrefix}${zh ? '必填项缺失：' : 'missing required fields: '}${missingLabels}`);
              rowHasMismatch = true;
            }
            if (obj.management_ip && !isValidIpAddress(obj.management_ip)) {
              templateMismatchRows.push(`${rowPrefix}${colRef('management_ip')} ${zh ? `管理 IP 格式不正确（当前值“${obj.management_ip}”）` : `invalid Management IP ("${obj.management_ip}")`}`);
              rowHasMismatch = true;
            }
            if (!obj.asset_type) {
              if (isUnifiedAssetSheet) {
                templateMismatchRows.push(`${rowPrefix}${colRef('asset_type')} ${zh ? '资产类型必填，请选择“服务器”或“网络设备”' : 'Asset Type is required ("server" or "network_device")'}`);
                rowHasMismatch = true;
              } else {
                obj.asset_type = sheetAssetType || 'server';
              }
            }
            const effectiveAssetType = obj.asset_type || sheetAssetType || 'server';
            const rowIsNet = effectiveAssetType === 'network_device';
            const rowIsDumb = effectiveAssetType === 'dumb_device';
            if (sheetAssetType && obj.asset_type && obj.asset_type !== sheetAssetType) {
              templateMismatchRows.push(`${rowPrefix}${colRef('asset_type')} ${zh ? `该工作表只允许导入${sheetAssetType === 'network_device' ? '网络设备' : '服务器'}，当前资产类型不匹配` : `sheet only allows ${sheetAssetType}`}`);
              rowHasMismatch = true;
            }
            if (!rowIsDumb) {
              if (rowIsNet && obj.vendor && !isNetworkVendor(obj.vendor)) {
                templateMismatchRows.push(`${rowPrefix}${colRef('vendor')} ${zh ? `网络设备厂商“${obj.vendor}”不在网络/安全设备厂商列表中` : `network vendor "${obj.vendor}" is not supported`}`);
                rowHasMismatch = true;
              } else if (rowIsNet && obj.vendor) {
                obj.vendor = normalizeImportedVendor(obj.vendor);
              }
              if (obj.platform && !isValidVendorPlatform(effectiveAssetType, obj.vendor || '', obj.platform)) {
                templateMismatchRows.push(`${rowPrefix}${colRef('platform')} ${zh ? `平台“${obj.platform}”不属于厂商“${obj.vendor || '当前选择'}”，请按厂商下拉选项填写` : `platform "${obj.platform}" does not match vendor "${obj.vendor || 'selected'}"`}`);
                rowHasMismatch = true;
              }
              if (obj.device_role && !(rowIsNet ? NETWORK_TEMPLATE_ROLES : SERVER_TEMPLATE_ROLES).has(obj.device_role)) {
                templateMismatchRows.push(`${rowPrefix}${colRef('device_role')} ${zh ? `设备角色“${obj.device_role}”不属于${rowIsNet ? '网络设备' : '服务器'}` : `device role "${obj.device_role}" is invalid for ${effectiveAssetType}`}`);
                rowHasMismatch = true;
              }
              if (obj.device_category && !(rowIsNet ? NETWORK_TEMPLATE_CATEGORIES : SERVER_TEMPLATE_CATEGORIES).has(obj.device_category)) {
                templateMismatchRows.push(`${rowPrefix}${colRef('device_category')} ${zh ? `设备类别“${obj.device_category}”不属于${rowIsNet ? '网络设备' : '服务器'}` : `device category "${obj.device_category}" is invalid for ${effectiveAssetType}`}`);
                rowHasMismatch = true;
              }
            }
            if (obj.snmp_credential_name && obj.snmp_credential_id) {
              snmpPreflightErrors.push(`${rowPrefix}${colRef('snmp_credential_name')} / ${colRef('snmp_credential_id')} ${zh ? 'SNMP凭据名称与SNMP凭据ID不能同时填写，请只保留一个' : 'cannot specify both SNMP credential name and ID'}`);
              rowHasSnmpErr = true;
            }
            if (rowHasMismatch || rowHasSnmpErr || rowHasSshErr) continue;
            if (!obj.planned_start_u && obj.rack_unit && /^\d+$/.test(obj.rack_unit)) obj.planned_start_u = obj.rack_unit;
            else if (!obj.rack_unit && obj.planned_start_u && /^\d+$/.test(obj.planned_start_u)) obj.rack_unit = obj.planned_start_u;
            if (deviceAccessAllowed) obj.ssh_algorithm_profile = obj.ssh_algorithm_profile || 'auto';
            mapped.push(obj);
            rowOrigins.push(origin);
          }
        }
        if (deviceAccessAllowed) {
          for (const ws of managementEntrySheets) {
            const parsed = await u.parseManagementMethodSheet(ws, mapped);
            managementMethods.push(...parsed.rows); managementMethodErrors.push(...parsed.errors);
          }
        }
        const allPreflightErrors = [...snmpPreflightErrors, ...sshProfilePreflightErrors, ...templateMismatchRows];
        if (allPreflightErrors.length > 0) {
          const text = snmpPreflightErrors.length > 0 && sshProfilePreflightErrors.length === 0 && templateMismatchRows.length === 0
            ? (zh ? 'SNMP 凭据预检失败，请修正后重新导入' : 'SNMP credential preflight failed; fix the rows and retry')
            : sshProfilePreflightErrors.length > 0 && snmpPreflightErrors.length === 0 && templateMismatchRows.length === 0
              ? (zh ? 'SSH 算法策略预检失败，请修正后重新导入' : 'SSH algorithm profile preflight failed; fix the rows and retry')
              : (zh ? `资产导入校验失败（共 ${allPreflightErrors.length} 处错误），请按工作表/行/列修正后重新导入` : `Asset import validation failed (${allPreflightErrors.length} error(s)). Fix the sheet/row/column listed below and retry.`);
          setFeedbackMsg({ type: 'error', text, details: u.limitImportErrorDetails(allPreflightErrors, zh) });
          return;
        }
        let preparedAssets: Record<string, unknown>[];
        if (deviceAccessAllowed) {
          const merged = u.mergeManagementMethods(mapped, managementMethods, { defaultSshForMissingAssets: true });
          const remoteDesktopMerged = u.mergeRemoteDesktopProfiles(merged.assets, remoteDesktopProfiles);
          const telemetryMerged = u.mergeTelemetrySubscriptions(remoteDesktopMerged.assets, telemetrySubscriptions);
          const methodErrors = [...managementMethodErrors, ...merged.errors, ...remoteDesktopProfileErrors, ...remoteDesktopMerged.errors, ...telemetrySubscriptionErrors, ...telemetryMerged.errors];
          if (methodErrors.length > 0) { setFeedbackMsg({ type: 'error', text: zh ? '导入工作表配置存在错误，请检查管理入口、远程桌面或 Telemetry 采集工作表' : 'Import worksheet configuration has errors; check the management entry, remote desktop, or Telemetry collection sheet', details: u.limitImportErrorDetails(methodErrors, zh) }); return; }
          preparedAssets = telemetryMerged.assets;
        } else {
          preparedAssets = mapped.map(row => stripDisallowedAccessFields(row));
        }
        if (!mapped.length) { setFeedbackMsg({ type: 'error', text: zh ? '未找到有效 data 行' : 'No valid rows found' }); return; }
        if (!dcimAllowed) {
          preparedAssets = preparedAssets.map(row => stripDisallowedDcimFields(row));
          await doImport(preparedAssets, rowOrigins);
          return;
        }
        const existingRackKeys = new Set<string>();
        allRacks.forEach(rack => {
          [rack.site_id, rack.site_code, rack.site_name, rack.datacenter].filter(Boolean).forEach(siteAlias => {
            [rack.id, rack.rack_code, rack.name, rack.rack_name].filter(Boolean).forEach(ref => {
              existingRackKeys.add(`${String(siteAlias).trim().toLowerCase()}\u0000${String(ref).trim()}`);
            });
          });
        });
        const missingMap: Record<string, { datacenter: string; rack: string; rowCount: number }> = {};
        mapped.forEach(row => {
          if (!row.rack) return;
          const dcName = row.site_id || row.datacenter || '';
          if (!existingRackKeys.has(`${String(dcName).trim().toLowerCase()}\u0000${String(row.rack).trim()}`)) {
            const key = `${dcName}|${row.rack}`;
            missingMap[key] = { datacenter: dcName, rack: row.rack, rowCount: (missingMap[key]?.rowCount || 0) + 1 };
          }
        });
        const missingList = Object.values(missingMap);
        if (missingList.length > 0) { setPendingImportPayload(preparedAssets); setPendingImportRowOrigins(rowOrigins); setMissingRacks(missingList); setShowValidationModal(true); }
        else await doImport(preparedAssets, rowOrigins);
      } catch { if (isCurrent()) setFeedbackMsg({ type: 'error', text: zh ? '文件解析失败' : 'Failed to parse' }); }
    };
    reader.readAsArrayBuffer(file);
    e.target.value = '';
  };
  const handleDownloadTemplate = async () => {
    const downloadBlob = (blob: Blob) => {
      const url = URL.createObjectURL(blob);
      const a = Object.assign(document.createElement('a'), { href: url, download: zh ? '资产导入模板.xlsx' : 'asset_import_template.xlsx' });
      document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
    };
    if (requireManagementIp) {
      for (const [url, opts] of [['/api/assets/import-template', { headers: authHeaders(), cache: 'no-store' as RequestCache }], ['/templates/asset_import_template.xlsx', { cache: 'no-store' as RequestCache }]] as const) {
        try { const r = await fetch(url, opts); if (r.ok) { downloadBlob(await r.blob()); return; } } catch { /* fallback */ }
      }
    }
    const XLSX = await import('xlsx');
    const wb = XLSX.utils.book_new();
    const guideRows = !requireManagementIp
      ? (zh
        ? [['资产导入填写说明（台账模式）'], ['项目', '怎么填', '说明'], ['网络设备 / 服务器', '每台设备一行', '按工作表填写“网络设备”或“服务器”，仅资产类型与资产编号必填；管理 IP 可留空。'], ['机柜与 U 位', '选填', '如需机柜编排，请先导入站点和机柜后填写站点、机柜名称/编码及起始 U 位。'], ['重复资产', '自动跳过', '主机名、资产编号、序列号或管理 IP 重复时跳过整行，不覆盖旧资产。']]
        : [['Asset Import Instructions (Ledger Mode)'], ['Item', 'How to fill', 'Description'], ['Network Devices / Servers', 'One row per device', 'Keep each sheet to its matching Asset Type; only Asset Type and Asset Tag are required (Management IP is optional).'], ['Rack & U position', 'Optional', 'Import sites and racks first if using DCIM placement; fill site, rack name/code, and starting U.'], ['Duplicate assets', 'Skipped', 'Rows matching an existing hostname, asset tag, serial number, or management IP are skipped.']])
      : (zh
        ? [['资产导入填写说明'], ['项目', '怎么填', '说明'], ['网络设备 / 服务器', '每台设备一行', '按工作表填写“网络设备”或“服务器”，必填资产编号、有效管理 IP、录入来源与投产状态。'], ['机柜与 U 位', '选填', '先导入站点和机柜，填写站点、已有机柜名称/编码及起始 U 位；机房由机柜读取。'], ['主机名 / SN / 型号', '选填', '网络设备配置完整 SNMP Profile 后可自动补齐；堆叠成员分别保存。'], ['管理入口 / 远程桌面', '按需填写', 'SSH 填一行自动提供 SSH 与 Web SSH；RDP/VNC 默认继承资产凭据，勿在表格填写密码。'], ['重复资产', '自动跳过', '主机名、资产编号、序列号或管理 IP 重复时跳过整行，不覆盖旧资产。']]
        : [['Asset Import Instructions'], ['Item', 'How to fill', 'Description'], ['Network Devices / Servers', 'One row per device', 'Keep each sheet to its matching Asset Type; Asset Tag, valid Management IP, Origin, and Lifecycle are required.'], ['Rack & U position', 'Optional', 'Import sites and racks first; enter site, rack name/code, and starting U.'], ['Hostname / SN / Model', 'Optional', 'Valid SNMP profiles can auto-collect network hostname/model; stack members are stored separately.'], ['Management / Remote Desktop', 'Optional', 'One SSH row provides SSH and Web SSH; RDP/VNC inherit asset credentials (avoid passwords in sheets).'], ['Duplicate assets', 'Skipped', 'Rows matching an existing hostname, asset tag, serial number, or management IP are skipped.']]);
    const wsGuide = XLSX.utils.aoa_to_sheet(guideRows);
    wsGuide['!cols'] = [{ wch: 28 }, { wch: 18 }, { wch: 72 }];
    XLSX.utils.book_append_sheet(wb, wsGuide, zh ? '填写说明' : 'Instructions');
    const rawAssetHeaders = zh
      ? ['资产类型', '主机名', '资产编号', '序列号', '厂商', '型号', '平台', 'SSH算法策略', '管理IP', '业务IP', '状态', '设备角色', '设备类别', '录入来源（必填：新设备或存量设备）', 'VLAN', '上联交换机', '上联端口', '站点', '机柜', 'U位', 'U高度', '规划起始U', '功耗(W)', 'SNMP社区名', 'SNMP端口', '普通用户', '特权用户', '普通密码', '特权密码', 'Enable密码', '绑定凭据', '绑定特权凭据', 'SNMP凭据名称（选填）', '标签代码', '部门', '购买日期', '投产状态', '免上收投产原因', '保修到期', '备注', '功能', '区域']
      : ['Asset Type', 'Hostname', 'Asset Tag', 'Serial Number', 'Vendor', 'Model', 'Platform', 'SSH Algorithm Profile', 'Mgmt IP', 'Business IP', 'Status', 'Device Role', 'Device Category', 'Asset Origin (Required: new or legacy)', 'VLAN', 'Uplink Switch', 'Uplink Port', 'Site', 'Rack', 'Rack Unit', 'U Height', 'Planned Start U', 'Power(W)', 'SNMP Community', 'SNMP Port', 'Normal User', 'Admin User', 'Normal Password', 'Admin Password', 'Enable Secret', 'Credential', 'Admin Credential', 'SNMP Credential Name (optional)', 'Tags', 'Department', 'Purchase Date', 'Lifecycle', 'Takeover Exemption Reason', 'Warranty Expiry', 'Notes', 'Function', 'Zone'];
    const reqSet = !requireManagementIp
      ? new Set(zh ? ['资产类型', '资产编号'] : ['Asset Type', 'Asset Tag'])
      : new Set(zh ? ['资产类型', '资产编号', '管理IP', '录入来源（必填：新设备或存量设备）', '投产状态', '免上收投产原因'] : ['Asset Type', 'Asset Tag', 'Mgmt IP', 'Asset Origin (Required: new or legacy)', 'Lifecycle', 'Takeover Exemption Reason']);
    const netIdx = requireManagementIp
      ? [0, 1, 2, 3, 4, 5, 6, 8, 10, 11, 12, 13, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41]
      : [0, 1, 2, 3, 4, 5, 6, 8, 10, 11, 12, 17, 18, 19, 20, 21, 22, 33, 34, 35, 36, 38, 39, 40, 41];
    const srvIdx = requireManagementIp
      ? [0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 25, 26, 27, 28, 30, 31, 33, 34, 35, 36, 37, 38, 39, 40, 41]
      : [0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 33, 34, 35, 36, 38, 39, 40, 41];
    const netHeaders = netIdx.map(i => rawAssetHeaders[i]);
    if (requireManagementIp) {
      netHeaders[25] = zh ? '绑定普通用户凭据' : 'Normal Credential';
      netHeaders[27] = zh ? 'SNMP凭据名称（选填）' : 'SNMP Credential Name (optional)';
    }
    const srvHeaders = srvIdx.map(i => rawAssetHeaders[i]);
    const markReq = (hs: string[]) => hs.map(h => (reqSet.has(h) ? `${h} *` : h));
    const examples = zh
      ? [
        ['网络设备', 'core-sw-01', 'NET-BJ-001', 'FCW2345L0AB', 'Cisco', 'C9300-48P', 'Cisco IOS', 'auto', requireManagementIp ? '10.0.0.1' : '', '', '在用', '核心层', '交换机', '存量设备', '', '', '', 'BJ-DC1', 'A-02', '40', '1', '40', '', '', '161', 'user', 'admin', '', '', '', 'cred-cisco-core', 'cred-cisco-admin', '', 'vendor.cisco,platform.cisco_ios', 'IT部', '2023-06-01', '已投产', '存量设备已在线运行', '2027-06-01', requireManagementIp ? 'A：只支持 SSH' : '无 IP 静态台账示例', '园区核心', '生产区'],
        ['网络设备', 'web-fw-01', 'NET-BJ-002', 'HS20260813A1', 'Hillstone', 'Hillstone E-Series', 'Hillstone StoneOS', 'auto', requireManagementIp ? '10.0.0.2' : '', '', '在用', '防火墙', '防火墙', '新设备', '', '', '', 'BJ-DC1', 'A-02', '38', '2', '38', '', '', '161', '', '', '', '', '', '', '', 'cred-snmp-edge', 'vendor.hillstone', 'IT部', '2026-08-13', '待投产', '', '2029-08-13', requireManagementIp ? 'B：同时支持 HTTP 和 HTTPS' : '静态台账示例', '互联网边界', 'DMZ 区'],
        ['服务器', 'web-srv-01', 'SRV-BJ-001', 'CZJ2345G0HN', 'Dell', 'PowerEdge R750', 'Linux (Generic)', 'auto', requireManagementIp ? '10.0.1.10' : '', '192.168.1.10', '在用', '业务服务器', '机架式服务器', '新设备', 'VLAN100', 'core-sw-01', 'Gi0/1', 'BJ-DC1', 'A-01', '12', '1', '12', '200', '', '', 'ops', 'root', '', '', '', 'cred-server-ops', '', '', 'platform.linux', 'IT部', '2026-08-13', '待投产', '', '2029-08-13', requireManagementIp ? 'C：SSH + HTTPS' : '静态台账示例', '服务器接入', '生产区'],
      ]
      : [
        ['network_device', 'core-sw-01', 'NET-BJ-001', 'FCW2345L0AB', 'Cisco', 'C9300-48P', 'cisco_ios', 'auto', requireManagementIp ? '10.0.0.1' : '', '', 'active', 'core', 'switch', 'legacy', '', '', '', 'BJ-DC1', 'A-02', '40', '1', '40', '', '', '161', 'user', 'admin', '', '', '', 'cred-cisco-core', 'cred-cisco-admin', '', 'vendor.cisco,platform.cisco_ios', 'IT Dept', '2023-06-01', 'production', 'Existing production device', '2027-06-01', requireManagementIp ? 'A: SSH only' : 'No-IP ledger example', 'Campus Core', 'Production'],
        ['network_device', 'web-fw-01', 'NET-BJ-002', 'HS20260813A1', 'Hillstone', 'Hillstone E-Series', 'hillstone_stoneos', 'auto', requireManagementIp ? '10.0.0.2' : '', '', 'active', 'firewall', 'firewall', 'new', '', '', '', 'BJ-DC1', 'A-02', '38', '2', '38', '', '', '161', '', '', '', '', '', '', '', 'cred-snmp-edge', 'vendor.hillstone', 'IT Dept', '2026-08-13', 'staging', '', '2029-08-13', requireManagementIp ? 'B: HTTP + HTTPS' : 'Static ledger example', 'Internet Edge', 'DMZ'],
        ['server', 'web-srv-01', 'SRV-BJ-001', 'CZJ2345G0HN', 'Dell', 'PowerEdge R750', 'linux', 'auto', requireManagementIp ? '10.0.1.10' : '', '192.168.1.10', 'active', 'application_server', 'rack_server', 'new', 'VLAN100', 'core-sw-01', 'Gi0/1', 'BJ-DC1', 'A-01', '12', '1', '12', '200', '', '', 'ops', 'root', '', '', '', 'cred-server-ops', '', '', 'platform.linux', 'IT Dept', '2026-08-13', 'staging', '', '2029-08-13', requireManagementIp ? 'C: SSH + HTTPS' : 'Static ledger example', 'Server Access', 'Production'],
      ];
    const appendSheet = (name: string, hs: string[], rows: (string | number)[][]) => {
      const sheet = XLSX.utils.aoa_to_sheet([hs, ...rows]);
      formatFallbackTemplateDateColumns(XLSX, sheet, hs);
      sheet['!cols'] = hs.map((_, i) => ({ wch: i === 0 || i === 2 ? 18 : 16 }));
      XLSX.utils.book_append_sheet(wb, sheet, name);
    };
    appendSheet(zh ? '网络设备' : 'Network Devices', markReq(netHeaders), examples.filter(r => r[0] === (zh ? '网络设备' : 'network_device')).map(r => netIdx.map(i => r[i] ?? '')));
    appendSheet(zh ? '服务器' : 'Servers', markReq(srvHeaders), examples.filter(r => r[0] === (zh ? '服务器' : 'server')).map(r => srvIdx.map(i => r[i] ?? '')));
    if (requireManagementIp) {
      const methodHeaders = zh
        ? ['资产编号', '主机名', '管理协议（SSH/NETCONF/HTTP/HTTPS/NONE）', '端口（可留空自动默认）', '登录路径（Web填写，如 /login）', '是否启用', '凭据模式（默认继承资产）', '绑定凭据（推荐）', '绑定特权凭据（推荐）', '备注（填写场景）']
        : ['Asset Tag', 'Hostname', 'Management Protocol (SSH/NETCONF/HTTP/HTTPS/NONE)', 'Port (blank = default)', 'Login Path (Web only)', 'Enabled', 'Credential Mode (default: inherit asset)', 'Credential ID (recommended)', 'Admin Credential ID (recommended)', 'Notes (scenario)'];
      XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet([methodHeaders, ['NET-BJ-001', 'core-sw-01', 'SSH', 22, '', zh ? '是' : 'yes', zh ? '继承资产凭据' : 'inherit_asset', '', '', zh ? 'SSH 自动提供终端与 Web SSH' : 'One SSH row provides SSH and Web SSH'], ['NET-BJ-002', 'web-fw-01', 'HTTPS', 443, '/admin/login', zh ? '是' : 'yes', zh ? '继承资产凭据' : 'inherit_asset', '', '', zh ? 'HTTPS 示例' : 'HTTPS example']]), zh ? '管理入口' : 'Management Entries');
      const rdHeaders = zh ? ['资产编号 *', '主机名 *', '远程桌面协议 *', '是否启用', '端口', 'RDP 域', 'RDP 安全模式', 'RDP 证书 SHA-256 指纹', '允许剪贴板', '配置名称'] : ['Asset Tag *', 'Hostname *', 'Protocol *', 'Enabled', 'Port', 'RDP Domain', 'RDP Security Mode', 'RDP Certificate SHA-256 Fingerprint', 'Clipboard Enabled', 'Profile Name'];
      XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet([rdHeaders, ['SRV-BJ-001', 'web-srv-01', 'RDP', zh ? '是' : 'yes', 3389, '', 'nla', '', zh ? '否' : 'no', 'RDP'], ['SRV-BJ-001', 'web-srv-01', 'VNC', zh ? '是' : 'yes', 5900, '', '', '', zh ? '否' : 'no', 'VNC']]), zh ? '远程桌面' : 'Remote Desktop');
    }
    const optRows = [
      zh ? ['分类类型', '参数名称', '标准填写值', '说明'] : ['Category', 'Field Name', 'Standard Value', 'Description'],
      ...NETWORK_IMPORT_VENDOR_VALUES.map(v => [zh ? '网络/安全设备' : 'Network/Security', zh ? '厂商' : 'Vendor', v, IMPORT_VALUE_MAP.vendor[v] || v]),
      ...NETWORK_IMPORT_PLATFORM_VALUES.map(v => [zh ? '网络/安全设备' : 'Network/Security', zh ? '平台' : 'Platform', v, IMPORT_VALUE_MAP.platform[v] || v]),
      ...NETWORK_TOPOLOGY_ROLE_OPTIONS.map(o => [zh ? '网络/安全设备' : 'Network/Security', zh ? '设备角色' : 'Device Role', zh ? o.label.zh : o.value, zh ? o.value : o.label.en]),
      ...TOPOLOGY_FUNCTION_OPTIONS.map(o => [zh ? '通用' : 'Common', zh ? '功能' : 'Function', zh ? o.label.zh : o.value, zh ? o.value : o.label.en]),
      ...TOPOLOGY_ZONE_OPTIONS.map(o => [zh ? '通用' : 'Common', zh ? '区域' : 'Zone', zh ? o.label.zh : o.value, zh ? o.value : o.label.en]),
    ];
    XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(optRows), zh ? '参数可选值参考' : 'Option Reference');
    XLSX.writeFile(wb, zh ? '资产导入模板.xlsx' : 'asset_import_template.xlsx');
  };
  const renderAssetCell = (column: AssetColumnKey, a: Asset): React.ReactNode => {
    const langKey = zh ? 'zh' : 'en';
    const onlineStatus = !monitoringAllowed
      ? (a.online_status === 'online' || a.online_status === 'offline' ? 'unmonitored' : (a.online_status || 'unmonitored'))
      : (a.online_status || 'pending');
    const onlineMeta = onlineStatus === 'online'
      ? { label: zh ? '在线' : 'Online', badge: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300', dot: 'bg-emerald-500' }
      : onlineStatus === 'offline'
        ? { label: zh ? '离线' : 'Offline', badge: 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300', dot: 'bg-rose-500' }
        : onlineStatus === 'unmonitored' || onlineStatus === 'unknown'
          ? { label: zh ? '未监控' : 'Unmonitored', badge: 'bg-slate-100 text-slate-600 dark:bg-zinc-800 dark:text-zinc-300', dot: 'bg-slate-400' }
          : { label: zh ? '待确认' : 'Pending', badge: 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300', dot: 'bg-amber-400' };
    switch (column) {
      case 'hostname': return <span className="font-bold text-xs text-gray-900 dark:text-white leading-tight">{a.hostname || '—'}</span>;
      case 'asset_tag': return <span className="font-mono text-xs text-gray-600 dark:text-zinc-400">{a.asset_tag || '—'}</span>;
      case 'asset_type': {
      const Icon = typeMeta(a.asset_type).icon;
      const badgeCls = a.asset_type === 'dumb_device'
        ? 'bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-300'
        : 'bg-blue-50 dark:bg-blue-950/40 text-blue-700 dark:text-blue-300';
      return <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[10px] font-semibold ${badgeCls}`}><Icon size={11} />{typeMeta(a.asset_type).label[langKey]}</span>;
    }
      case 'is_dumb_device': {
        const isDumb = a.asset_type === 'dumb_device';
        return isDumb
          ? <span data-testid="dumb-device-badge" className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] font-semibold bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-300 border border-amber-200/70 dark:border-amber-800/60 whitespace-nowrap">{zh ? '是' : 'Yes'}</span>
          : <span className="text-xs text-gray-400 dark:text-zinc-500">{zh ? '否' : 'No'}</span>;
      }
      case 'device_category': return <span className="text-xs text-gray-700 dark:text-zinc-300">{assetCategoryLabel(a.device_category, langKey)}</span>;
      case 'device_role': return <span className="text-xs text-gray-600 dark:text-zinc-400">{deviceRoleLabel(a.device_role, langKey)}</span>;
      case 'site': return <span className="text-xs font-medium text-gray-800 dark:text-zinc-200 truncate block">{a.site_name || a.site_code || '—'}</span>;
      case 'rack': return <span className="font-mono text-xs text-gray-600 dark:text-zinc-400">{a.rack || '—'}</span>;
      case 'rack_unit': return <span className="font-mono text-xs text-gray-600 dark:text-zinc-400">{formatAssetRackUnit(a.rack_unit)}</span>;
      case 'status': return <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold ${onlineMeta.badge}`}><span className={`h-1.5 w-1.5 rounded-full ${onlineMeta.dot}`} />{onlineMeta.label}</span>;
      case 'tags': return a.tags?.length ? (
        <div className="flex flex-wrap items-center gap-1 max-w-[200px]">
          {a.tags.slice(0, 3).map(tag => (
            <span key={tag.id} className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[9px] font-semibold whitespace-nowrap" style={{ color: tag.color || '#2563eb', backgroundColor: `${tag.color || '#2563eb'}15` }}>
              <span className="h-1 w-1 rounded-full" style={{ backgroundColor: tag.color || '#2563eb' }} />{zh ? (tag.label_zh || tag.label) : tag.label}
            </span>
          ))}
          {a.tags.length > 3 && <span className="text-[9px] font-mono text-gray-400">+{a.tags.length - 3}</span>}
        </div>
      ) : <span className="text-gray-300 dark:text-zinc-600">—</span>;
      case 'vendor': return <span className="text-xs font-semibold text-gray-700 dark:text-zinc-300">{a.vendor || '—'}</span>;
      case 'model': return <span className="text-xs text-gray-600 dark:text-zinc-400">{a.model || '—'}</span>;
      case 'serial_number': return (
        <div className="text-xs text-gray-600 dark:text-zinc-400">
          <span className="font-mono">{a.serial_number || (a.chassis_members?.length === 1 ? a.chassis_members[0].serial_number : '—')}</span>
          {(a.chassis_members?.length || 0) > 1 && <div className="mt-0.5 text-[11px]">{zh ? `${a.chassis_members!.length} 个机箱 SN · 详情查看` : `${a.chassis_members!.length} chassis SNs · See details`}</div>}
        </div>
      );
      case 'management_ip': return <span className="font-mono text-xs font-semibold text-gray-800 dark:text-zinc-200">{a.management_ip || '—'}</span>;
      case 'lifecycle': {
        if (rotatingAssetId === a.id) return <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-blue-50 text-blue-700 text-[10px] font-semibold"><Loader2 size={10} className="animate-spin" />{zh ? '上收中' : 'Rotating'}</span>;
        const lcStyles: Record<string, [string, string]> = {
          production: ['bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300', 'bg-emerald-500'],
          decommissioned: ['bg-gray-100 text-gray-600 dark:bg-zinc-800 dark:text-zinc-400', 'bg-gray-400'],
          maintenance: ['bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300', 'bg-amber-500'],
        };
        const [badgeCls, dotCls] = lcStyles[a.lifecycle_status] || ['bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300', 'bg-blue-500'];
        return <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold ${badgeCls}`}><span className={`h-1.5 w-1.5 rounded-full ${dotCls}`} />{LIFECYCLE_STATUSES.find(l => l.value === a.lifecycle_status)?.label[langKey] || (zh ? '待投产' : 'Staging')}</span>;
      }
      case 'created_at': return <span className="text-xs font-mono text-gray-400 tabular-nums">{a.created_at?.replace('T', ' ').slice(0, 19) || '—'}</span>;
      case 'updated_at': return <span className="text-xs font-mono text-gray-400 tabular-nums">{a.updated_at?.replace('T', ' ').slice(0, 19) || '—'}</span>;
    }
  };
  const renderFilterSelect = (f: { val: string; set: (v: string) => void; label: string; opts: Array<{ v: string; l: string }> }, shrink = false) => (
    <select key={f.label} value={f.val} onChange={e => f.set(e.target.value)} title={f.label} className={`${shrink ? 'shrink-0 ' : ''}px-3 py-1.5 rounded-xl border text-xs outline-none cursor-pointer transition-all ${f.val !== 'all' ? 'bg-blue-50 border-blue-200 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300 font-semibold' : 'bg-gray-50 dark:bg-zinc-800 border-gray-200/80 dark:border-zinc-700 text-gray-600 dark:text-zinc-300'}`}>
      <option value="all">{f.label}</option>
      {f.opts.map(o => <option key={o.v} value={o.v}>{o.l}</option>)}
    </select>
  );
  const bentoCards = [
    { key: 'all', value: summary ? totalCount : '—', label: zh ? '全部资产' : 'All Assets', sub: zh ? '全部' : 'ALL', Icon: Package, pill: 'bg-slate-100 dark:bg-zinc-800 text-slate-700 dark:text-zinc-300 border-slate-200/80 dark:border-zinc-700/80', iconBg: 'bg-slate-100 dark:bg-zinc-800 text-slate-600 dark:text-zinc-300', activeBorder: 'border-blue-500 ring-2 ring-blue-500/20 shadow-sm', bar: 'bg-blue-500', filterVal: 'all' },
    ...(monitoringAllowed ? [
      { key: 'critical', value: summary ? criticalCount : '—', label: zh ? '严重故障' : 'Critical', sub: 'P1', Icon: Flame, pill: 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300 border-rose-200/80 dark:border-rose-900/50', iconBg: 'bg-rose-50 dark:bg-rose-950/50 text-rose-600 dark:text-rose-400', activeBorder: 'border-rose-500 ring-2 ring-rose-500/20', bar: 'bg-rose-500', filterVal: 'critical', pulse: true },
      { key: 'major', value: summary ? majorCount : '—', label: zh ? '重要问题' : 'Major Issues', sub: 'P2', Icon: AlertTriangle, pill: 'bg-orange-50 text-orange-700 dark:bg-orange-950/40 dark:text-orange-300 border-orange-200/80 dark:border-orange-900/50', iconBg: 'bg-orange-50 dark:bg-orange-950/50 text-orange-600 dark:text-orange-400', activeBorder: 'border-orange-500 ring-2 ring-orange-500/20', bar: 'bg-orange-500', filterVal: 'major' },
      { key: 'warning', value: summary ? warningCount : '—', label: zh ? '需要关注' : 'Warning', sub: 'P3', Icon: AlertCircle, pill: 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300 border-amber-200/80 dark:border-amber-900/50', iconBg: 'bg-amber-50 dark:bg-amber-950/50 text-amber-600 dark:text-amber-400', activeBorder: 'border-amber-500 ring-2 ring-amber-500/20', bar: 'bg-amber-500', filterVal: 'warning' },
      { key: 'healthy', value: summary ? healthyCount : '—', label: zh ? '运行正常' : 'Healthy', sub: zh ? '正常' : 'OK', Icon: CheckCircle2, pill: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300 border-emerald-200/80 dark:border-emerald-900/50', iconBg: 'bg-emerald-50 dark:bg-emerald-950/50 text-emerald-600 dark:text-emerald-400', activeBorder: 'border-emerald-500 ring-2 ring-emerald-500/20', bar: 'bg-emerald-500', filterVal: 'healthy' },
    ] : []),
  ];
  const toolbarIconActions = [
    { key: 'refresh', icon: RefreshCw, title: zh ? '刷新' : 'Refresh', aria: zh ? '刷新资产' : 'Refresh assets', onClick: () => { void fetchAssets(); void fetchSummary(); } },
    ...(canWriteAssets ? [
      { key: 'template', icon: FileText, title: zh ? '下载模板' : 'Template', aria: zh ? '下载模板' : 'Download template', onClick: handleDownloadTemplate },
      { key: 'import', icon: Upload, title: zh ? '导入' : 'Import', aria: zh ? '导入资产' : 'Import assets', onClick: () => fileInputRef.current?.click() },
      ...(monitoringAllowed ? [{ key: 'stack', icon: Layers, title: zh ? '堆叠成员导入' : 'Import stack members', aria: zh ? '堆叠成员导入' : 'Import stack members', onClick: () => setStackModal({ mode: 'import', asset: null }) }] : []),
    ] : []),
  ];
  return (
    <div className="flex flex-col h-full overflow-hidden">
      <PageHero
        icon={Package}
        title={zh ? '资产管理' : 'Asset Management'}
        subtitle={zh ? '设备台账 · 资产生命周期 · 网络设备导入时通过 SNMP 校准主机名' : 'Device inventory and lifecycle · SNMP hostname sync runs during network device import'}
      />
      <div ref={assetScrollContainerRef} className="flex-1 overflow-x-hidden overflow-y-auto px-3.5 pt-3.5 pb-[calc(0.875rem+var(--safe-bottom))] space-y-3.5 sm:p-5 sm:space-y-4">
        <input ref={fileInputRef} type="file" accept=".xlsx,.xls,.csv" className="hidden" onChange={handleImport} />
        {([['summary', summaryError, fetchSummary], ['sites', sitesError, fetchSites]] as const).map(([key, issue, retry]) => issue ? (
          <div key={key} role="alert" className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 text-xs ${issue.permissionDenied ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-rose-200 bg-rose-50 text-rose-800'}`}>
            <span>{issue.message}</span>
            <button type="button" onClick={() => { void retry(); }} className="rounded-lg border border-current/20 px-3 py-1.5 font-semibold hover:bg-black/5">{zh ? '重试' : 'Retry'}</button>
          </div>
        ) : null)}
        {importJobProgress && (
          <div role="status" aria-live="polite" data-testid="asset-import-job-progress" className="flex flex-wrap items-center gap-3 rounded-xl border border-sky-200 bg-sky-50 px-4 py-2.5 text-xs text-sky-800 dark:border-sky-800 dark:bg-sky-950/60 dark:text-sky-200">
            <Loader2 size={14} className="shrink-0 animate-spin" aria-hidden="true" />
            <span className="font-semibold">
              {importJobProgress.total > 0
                ? (zh ? `后台识别中 ${importJobProgress.processed}/${importJobProgress.total}（${importJobPercent}%）` : `Background identification ${importJobProgress.processed}/${importJobProgress.total} (${importJobPercent}%)`)
                : importJobProgress.status === 'pending' ? (zh ? '后台识别排队中…' : 'Background identification queued…') : (zh ? '后台识别中…' : 'Background identification in progress…')}
            </span>
            {importJobProgress.total > 0 && (
              <div className="h-1.5 min-w-[120px] flex-1 overflow-hidden rounded-full bg-sky-100 dark:bg-sky-900" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={importJobPercent} data-testid="asset-import-job-percent">
                <div className="h-full rounded-full bg-sky-500 transition-[width] duration-300" style={{ width: `${importJobPercent}%` }} />
              </div>
            )}
            <span className="text-[11px] opacity-80">{zh ? '有新结果时自动刷新当前页' : 'This page refreshes as results arrive.'}</span>
          </div>
        )}
        {syncRows.length > 0 && <ImportSyncResults rows={syncRows} zh={zh} live={!!importJobProgress} />}
        {feedbackMsg && (
          <div
            role={importInProgress && feedbackMsg.type === 'info' ? 'status' : 'alert'}
            aria-live={importInProgress && feedbackMsg.type === 'info' ? 'polite' : 'assertive'}
            className={`fixed right-6 top-20 z-[220] flex w-[min(560px,calc(100vw-2rem))] items-start gap-3 px-4 py-3 rounded-xl border shadow-lg backdrop-blur-sm ${
              feedbackMsg.type === 'success' ? 'bg-emerald-50/95 border-emerald-200 text-emerald-800 dark:bg-emerald-950/90 dark:text-emerald-200 dark:border-emerald-800'
                : feedbackMsg.type === 'warning' ? 'bg-amber-50/95 border-amber-200 text-amber-800 dark:bg-amber-950/90 dark:text-amber-200 dark:border-amber-800'
                : feedbackMsg.type === 'info' ? (importInProgress ? 'bg-slate-50/95 border-slate-200 text-slate-700 dark:bg-zinc-900/95 dark:text-zinc-100 dark:border-zinc-700' : 'bg-blue-50/95 border-blue-200 text-blue-800 dark:bg-blue-950/90 dark:text-blue-200 dark:border-blue-800')
                : 'bg-rose-50/95 border-rose-200 text-rose-800 dark:bg-rose-950/90 dark:text-rose-200 dark:border-rose-800'
            }`}
          >
            {feedbackMsg.type === 'success' ? <CheckCircle2 size={18} className="text-emerald-500 shrink-0 mt-0.5" />
              : feedbackMsg.type === 'warning' ? <AlertTriangle size={18} className="text-amber-500 shrink-0 mt-0.5" />
              : feedbackMsg.type === 'info' ? (importInProgress || rotatingAssetId ? <Loader2 size={17} className="text-sky-600 dark:text-sky-400 shrink-0 animate-spin mt-0.5" /> : <Info size={18} className="text-blue-500 shrink-0 mt-0.5" />)
              : <AlertCircle size={18} className="text-rose-500 shrink-0 mt-0.5" />}
            <div className="flex-1 min-w-0">
              <div className={importInProgress && feedbackMsg.type === 'info' ? 'text-sm font-semibold leading-5' : 'text-sm font-bold'}>{feedbackMsg.text}</div>
              {feedbackMsg.description && <div className="mt-0.5 text-xs font-normal leading-4 text-slate-500 dark:text-zinc-400">{feedbackMsg.description}</div>}
              {importInProgress && feedbackMsg.type === 'info' && <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200/90 dark:bg-zinc-700" aria-hidden="true"><div className="h-full w-2/5 animate-pulse rounded-full bg-sky-500" /></div>}
              {feedbackMsg.details?.length ? <ul className="mt-1 max-h-52 space-y-0.5 overflow-auto text-xs font-normal leading-4 opacity-90">{feedbackMsg.details.map((d, i) => <li key={`${d}-${i}`}>{d}</li>)}</ul> : null}
            </div>
            <button onClick={() => setFeedbackMsg(null)} className="p-1 rounded-lg hover:bg-black/5 dark:hover:bg-white/10 transition-colors cursor-pointer"><X size={14} /></button>
          </div>
        )}
        {batchTakeoverResults.length > 0 && (
          <div className="rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 bg-white dark:bg-zinc-900/90 shadow-2xs overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 dark:border-zinc-800 bg-gray-50/70 dark:bg-zinc-800/40 px-4 py-3">
              <div>
                <div className="text-xs font-bold text-gray-900 dark:text-white">{zh ? '批量口令上收结果' : 'Batch takeover results'}</div>
                <div className="mt-0.5 text-[11px] text-gray-400">{zh ? '绑定凭据的设备已在任务创建前拦截，不会修改设备口令。' : 'Credential-bound devices are blocked before task creation and will not be modified.'}</div>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs font-semibold">
                {([['running', zh ? '处理中' : 'Running', 'text-blue-600 dark:text-blue-400'], ['completed', zh ? '成功' : 'Completed', 'text-emerald-600 dark:text-emerald-400'], ['failed', zh ? '失败' : 'Failed', 'text-rose-600 dark:text-rose-400'], ['blocked_credential', zh ? '已拦截' : 'Blocked', 'text-amber-600 dark:text-amber-400']] as const).map(([key, label, cls]) => (
                  <span key={key} className={cls}>{label} {batchTakeoverResults.filter(r => r.status === key).length}</span>
                ))}
              </div>
            </div>
            <div className="max-h-56 overflow-auto divide-y divide-gray-100 dark:divide-zinc-800">
              {batchTakeoverDisplayResults.map(result => {
                const sm = result.status === 'completed' ? { label: zh ? '成功' : 'Completed', cls: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300', Icon: CheckCircle2 }
                  : ['failed', 'error', 'timeout'].includes(result.status) ? { label: result.status === 'timeout' ? (zh ? '超时' : 'Timeout') : (zh ? '失败' : 'Failed'), cls: 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300', Icon: AlertCircle }
                  : result.status === 'blocked_credential' ? { label: zh ? '绑定凭据，未执行' : 'Blocked', cls: 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300', Icon: Lock }
                  : { label: zh ? '处理中' : 'Running', cls: 'bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300', Icon: Loader2 };
                return (
                  <div key={result.id} className="flex flex-wrap items-center gap-3 px-4 py-2.5 text-xs">
                    <div className="min-w-[170px] flex-1">
                      <div className="font-bold text-gray-800 dark:text-zinc-200">{result.status === 'blocked_credential' ? (zh ? `${result.device_count || 1} 台设备` : `${result.device_count || 1} devices`) : (result.hostname || result.id)}</div>
                      <div className="font-mono text-xs text-gray-400">{result.status === 'blocked_credential' ? (result.device_names || []).slice(0, 3).join('、') + ((result.device_count || 0) > 3 ? ` +${(result.device_count || 0) - 3}` : '') : (result.management_ip || '—')}</div>
                    </div>
                    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[10px] font-semibold ${sm.cls}`}><sm.Icon size={12} className={result.status === 'running' ? 'animate-spin' : ''} />{sm.label}</span>
                    <div className="min-w-[260px] flex-[2] text-gray-500 dark:text-zinc-400">
                      {result.status === 'blocked_credential' && result.credential_name ? <span className="font-medium text-amber-700 dark:text-amber-300">{zh ? '关联凭据：' : 'Credential: '}{result.credential_name} · </span> : null}
                      {result.message || '—'}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
        {batchSnmpSyncResults.length > 0 && (
          <section aria-label={zh ? '手动 SNMP 同步结果' : 'Manual SNMP sync results'} className="rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 bg-white dark:bg-zinc-900/90 shadow-2xs overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 dark:border-zinc-800 bg-gray-50/70 dark:bg-zinc-800/40 px-4 py-3">
              <div>
                <div className="text-xs font-bold text-gray-900 dark:text-white">{zh ? '手动同步结果' : 'Manual sync results'}</div>
                <div className="mt-0.5 text-[11px] text-gray-500 dark:text-zinc-400">{zh ? '主机名和型号分别显示；失败或部分完成的设备会保持勾选，方便再次重试。设备较多时同步会需要更久。' : 'Hostname and model are reported separately. Failed or partial devices remain selected for another retry; larger batches take longer.'}</div>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs font-semibold">
                {([['synced', zh ? '成功' : 'Synced', 'text-emerald-600 dark:text-emerald-400'], ['partial', zh ? '部分完成' : 'Partial', 'text-amber-600 dark:text-amber-400'], ['failed', zh ? '失败' : 'Failed', 'text-rose-600 dark:text-rose-400'], ['skipped', zh ? '跳过' : 'Skipped', 'text-slate-500 dark:text-zinc-400']] as const).map(([key, label, cls]) => (
                  <span key={key} className={cls}>{label} {batchSnmpSyncResults.filter(r => r.status === key).length}</span>
                ))}
              </div>
            </div>
            <div role="list" className="max-h-72 overflow-auto divide-y divide-gray-100 dark:divide-zinc-800">
              {batchSnmpSyncResults.map(result => {
                const sm = result.status === 'synced' ? { label: zh ? '成功' : 'Synced', cls: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300', Icon: CheckCircle2 }
                  : result.status === 'partial' ? { label: zh ? '部分完成' : 'Partial', cls: 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300', Icon: AlertTriangle }
                  : result.status === 'skipped' ? { label: zh ? '已跳过' : 'Skipped', cls: 'bg-slate-100 text-slate-600 dark:bg-zinc-800 dark:text-zinc-300', Icon: Info }
                  : { label: zh ? '失败' : 'Failed', cls: 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300', Icon: AlertCircle };
                const details = [result.message, result.hostname_sync?.error, result.serial_sync?.message, (result.rack_sync?.status === 'failed' || result.rack_sync?.status === 'unresolved') ? result.rack_sync.message : ''].filter((d, i, arr): d is string => Boolean(d) && arr.indexOf(d) === i);
                return (
                  <div key={result.asset_id} role="listitem" className="flex flex-wrap items-start gap-3 px-4 py-3 text-xs">
                    <div className="min-w-[180px] flex-1">
                      <div className="font-bold text-gray-800 dark:text-zinc-200">{result.hostname_sync?.hostname || result.hostname || '—'}</div>
                      <div className="mt-0.5 font-mono text-[11px] text-gray-400 dark:text-zinc-500">{result.management_ip || result.asset_id}</div>
                    </div>
                    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-[10px] font-semibold ${sm.cls}`}><sm.Icon size={12} />{sm.label}</span>
                    <div className="min-w-[180px] flex-1 text-gray-600 dark:text-zinc-300">
                      <div className="font-semibold">{zh ? '型号：' : 'Model: '}{result.synced_model || result.detected_model || (zh ? '未获取' : 'Not detected')}</div>
                      {details.map((d, i) => <div key={`${d}-${i}`} className="mt-0.5 leading-4 text-gray-500 dark:text-zinc-400">{d}</div>)}
                    </div>
                  </div>
                );
              })}
            </div>
            <div className="flex justify-end border-t border-gray-100 px-4 py-2 dark:border-zinc-800">
              <button type="button" onClick={() => setBatchSnmpSyncResults([])} className="rounded-lg px-2 py-1 text-[11px] font-semibold text-gray-500 hover:bg-gray-100 hover:text-gray-700 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-200">{zh ? '关闭结果' : 'Dismiss results'}</button>
            </div>
          </section>
        )}
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-2.5 sm:gap-3.5">
          {bentoCards.map(c => {
            const isActive = severityFilter === c.filterVal;
            const num = typeof c.value === 'number' ? c.value : 0;
            const pct = summary && totalCount > 0 ? Math.round((num / totalCount) * 100) : 0;
            return (
              <button key={c.key} type="button" onClick={() => { setSeverityFilter(c.filterVal === 'all' ? 'all' : isActive ? 'all' : c.filterVal); setPage(1); }} className={`group relative min-w-0 rounded-2xl border p-3 sm:p-4 text-left transition-all duration-200 bg-white dark:bg-zinc-900/90 shadow-2xs cursor-pointer ${isActive ? `${c.activeBorder} shadow-sm` : 'border-gray-200/70 dark:border-zinc-800/80 hover:border-gray-300 dark:hover:border-zinc-700 hover:shadow-xs'}`}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[9px] font-bold tracking-wider uppercase font-mono ${c.pill}`}>{c.sub}</span>
                      <span className="truncate text-xs font-semibold text-gray-500 dark:text-zinc-400">{c.label}</span>
                    </div>
                    <div className="mt-2.5 flex items-baseline gap-2">
                      <span className="text-xl sm:text-2xl font-black tabular-nums tracking-tight font-mono text-gray-900 dark:text-white">{c.value}</span>
                      {totalCount > 0 && <span className="text-xs font-mono text-gray-400">({pct}%)</span>}
                    </div>
                  </div>
                  <div className={`flex h-8 w-8 sm:h-9 sm:w-9 shrink-0 items-center justify-center rounded-xl transition-transform group-hover:scale-105 ${c.iconBg}`}>
                    <c.Icon size={18} className={summary && c.value !== 0 && c.pulse ? 'animate-pulse' : ''} />
                  </div>
                </div>
                <div className="mt-3 h-1 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-zinc-800">
                  <div className={`h-full rounded-full transition-all duration-500 ${c.bar}`} style={{ width: `${Math.max(num > 0 ? 6 : 0, pct)}%` }} />
                </div>
              </button>
            );
          })}
        </div>
        <div className="bg-white dark:bg-zinc-900/90 border border-gray-200/70 dark:border-zinc-800/80 rounded-2xl shadow-2xs overflow-hidden">
          {assetError && (
            <div role="alert" className={`flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3 text-xs ${assetError.permissionDenied ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-rose-200 bg-rose-50 text-rose-800'}`}>
              <div>
                <p className="font-semibold">{assetError.message}</p>
                {assetsLastLoadedAt && <p className="mt-1 opacity-80">{zh ? '保留的资产列表更新时间：' : 'Showing asset data last updated: '}{assetsLastLoadedAt.toLocaleString(zh ? 'zh-CN' : 'en-US')}</p>}
              </div>
              <button type="button" onClick={() => { void fetchAssets(); }} className="rounded-lg border border-current/20 px-3 py-1.5 font-semibold hover:bg-black/5">{zh ? '重试' : 'Retry'}</button>
            </div>
          )}
          <div className="border-b border-gray-100 dark:border-zinc-800 px-3 py-2.5 sm:px-4">
            <ListToolbar
              className="2xl:flex-nowrap"
              leadingAction={canWriteAssets ? <button type="button" onClick={openAdd} className="flex min-h-10 items-center gap-1.5 px-3 py-1.5 rounded-xl bg-blue-600 text-white text-xs font-semibold hover:bg-blue-700 shadow-2xs transition-all cursor-pointer whitespace-nowrap sm:min-h-0" title={zh ? '新建' : 'New'}><Plus size={13} /><span>{zh ? '新建' : 'New'}</span></button> : undefined}
            >
              <ListSearchInput language={language} className="w-full sm:w-auto sm:min-w-[220px] sm:max-w-[320px]" aria-label={zh ? '搜索 IP、主机名、资产编号或序列号' : 'Search IP, hostname, asset tag, or serial'} value={search} onChange={e => setSearch(e.target.value)} placeholder={zh ? '搜索 IP / 主机名 / 资产编号 / 序列号...' : 'Search IP / hostname / tag / serial...'} onClear={() => { setSearch(''); setDebouncedSearch(''); setPage(1); }} />
              {[
                { val: typeFilter, set: withPageReset(setTypeFilter), label: zh ? '类型' : 'Type', opts: TYPES.map(t => ({ v: t.value, l: t.label[zh ? 'zh' : 'en'] })) },
                { val: statusFilter, set: withPageReset(setStatusFilter), label: zh ? '状态' : 'Status', opts: [...STATUSES.map(s => ({ v: s.value, l: s.label[zh ? 'zh' : 'en'] })), ...(monitoringAllowed ? [{ v: 'online', l: zh ? '在线' : 'Online' }, { v: 'offline', l: zh ? '离线' : 'Offline' }, { v: 'pending', l: zh ? '待确认' : 'Pending' }] : [])] },
              ].map(f => renderFilterSelect(f, true))}
              <TagFilterDropdown allTags={allTags} selectedTagIds={tagFilter} onChange={withPageReset(setTagFilter)} language={language} />
              <button type="button" onClick={() => setShowAdvancedFilter(p => !p)} className={`flex min-h-10 items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs font-semibold transition-all cursor-pointer sm:min-h-0 ${showAdvancedFilter || advancedFilterCount > 0 ? 'bg-blue-50 border-blue-200 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300' : 'bg-gray-50 dark:bg-zinc-800 border-gray-200/80 dark:border-zinc-700 text-gray-600 dark:text-zinc-300 hover:bg-gray-100'}`} title={zh ? '高级筛选' : 'Advanced Filters'}>
                <SlidersHorizontal size={12} /><span>{zh ? '高级筛选' : 'Filters'}</span>
                {advancedFilterCount > 0 && <span className="h-4 min-w-[16px] inline-flex items-center justify-center rounded-full bg-blue-600 text-white text-[9px] font-bold font-mono">{advancedFilterCount}</span>}
              </button>
              {(hasFilters || severityFilter !== 'all') && <button type="button" onClick={clearAllFilters} className="min-h-10 text-xs font-semibold text-blue-600 hover:underline ml-1 cursor-pointer whitespace-nowrap sm:min-h-0">{zh ? '重置筛选' : 'Reset'}</button>}
              {!isMobile && (
                <ColumnSettingsButton
                  columns={[...ASSET_COLUMN_DEFS.map(c => ({ key: c.key, label: zh ? c.zh : c.en })), { key: 'actions', label: zh ? '操作' : 'Actions', required: true, isAction: true }]}
                  visibleKeys={[...visibleAssetColumns.map(c => c.key), 'actions']}
                  defaultVisibleKeys={[...ASSET_COLUMN_DEFS.filter(c => DEFAULT_ASSET_COLUMNS[c.key]).map(c => c.key), 'actions']}
                  onApply={(keys) => setAssetColumns(Object.fromEntries(ASSET_COLUMN_DEFS.map(({ key }) => [key, keys.includes(key)])) as AssetColumnVisibility)}
                  language={language} label={zh ? '列设置' : 'Columns'}
                />
              )}
              {selectedIds.size > 0 && (canWriteAssets || canDeleteAssets) && (
                <div className="flex w-full flex-wrap items-center gap-1.5 sm:w-auto sm:shrink-0 sm:pl-2 sm:border-l sm:border-gray-200 dark:sm:border-zinc-700">
                  <span className="text-xs font-bold text-blue-600 dark:text-blue-400 font-mono px-2 py-0.5 rounded-full bg-blue-50 dark:bg-blue-950/40">{selectedIds.size} {zh ? '已选' : 'selected'}</span>
                  {canWriteAssets && monitoringAllowed && (
                    <button type="button" onClick={() => { void handleBatchSnmpSync(); }} disabled={batchSnmpSyncing || batchDeleting} className="flex min-h-10 items-center gap-1 px-2.5 py-1 rounded-xl bg-sky-50 text-sky-700 hover:bg-sky-100 text-xs font-semibold transition-all cursor-pointer whitespace-nowrap disabled:cursor-not-allowed disabled:opacity-55 sm:min-h-0 dark:bg-sky-950/40 dark:text-sky-300 dark:hover:bg-sky-900/60" title={zh ? '重新读取所选设备的 SNMP 主机名和型号' : 'Read SNMP hostnames and models again for selected devices'}>
                      {batchSnmpSyncing ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
                      {batchSnmpSyncing ? (zh ? '同步中…' : 'Syncing…') : (zh ? '手动同步名称/型号' : 'Retry name/model sync')}
                    </button>
                  )}
                  {canDeleteAssets && pamAllowed && (
                    <button type="button" onClick={() => { if (selectedIds.size > 0) setShowBatchTakeoverConfirm(true); }} disabled={batchSnmpSyncing || batchDeleting} className="flex min-h-10 items-center gap-1 px-2.5 py-1 rounded-xl bg-blue-50 text-blue-600 hover:bg-blue-100 text-xs font-semibold transition-all cursor-pointer whitespace-nowrap disabled:cursor-not-allowed disabled:opacity-55 sm:min-h-0">
                      <Shield size={12} />{zh ? '批量上收' : 'Takeover'}
                    </button>
                  )}
                  {canDeleteAssets && (
                    <ActionButton icon={Trash2} variant="danger" size="sm" onClick={handleBatchDelete} disabled={batchDeleting || batchSnmpSyncing}>
                      {batchDeleting ? (zh ? '删除中…' : 'Deleting…') : (zh ? '批量删除' : 'Delete selected')}
                    </ActionButton>
                  )}
                  <button type="button" onClick={clearSel} className="flex min-h-10 min-w-10 items-center justify-center p-1 text-gray-400 hover:text-gray-600 rounded-lg hover:bg-gray-100 cursor-pointer sm:min-h-0 sm:min-w-0" title={zh ? '清除选择' : 'Clear selection'} aria-label={zh ? '清除选择' : 'Clear selection'} disabled={batchSnmpSyncing}><X size={12} /></button>
                </div>
              )}
              <div className="flex shrink-0 items-center gap-2">
                <div className="flex items-center gap-1 sm:border-l sm:border-gray-200 dark:sm:border-zinc-700 sm:pl-2">
                  {toolbarIconActions.map(({ key, icon: Icon, title, aria, onClick }) => (
                    <button key={key} type="button" onClick={onClick} className="flex min-h-10 min-w-10 items-center justify-center p-1.5 rounded-xl border border-gray-200/80 dark:border-zinc-700 bg-white dark:bg-zinc-800 text-gray-600 dark:text-zinc-300 hover:bg-gray-50 hover:text-blue-600 transition-all cursor-pointer sm:min-h-0 sm:min-w-0" title={title} aria-label={aria}><Icon size={13} /></button>
                  ))}
                </div>
              </div>
              <span className="shrink-0 text-xs font-mono text-gray-400 tabular-nums whitespace-nowrap">{zh ? `共 ${total} 条资产` : `${total} assets`}</span>
            </ListToolbar>
            {showAdvancedFilter && (
              <div className="overflow-hidden">
                <div className="flex flex-wrap items-center gap-2 pt-2.5 mt-2.5 border-t border-gray-100 dark:border-zinc-800">
                  <span className="text-xs font-medium text-gray-400 mr-1">{zh ? '高级筛选:' : 'Filters:'}</span>
                  {[
                    { val: vendorFilter, set: withPageReset(setVendorFilter), label: zh ? '厂商' : 'Vendor', opts: vendorList.map(v => ({ v, l: v })), hide: !vendorList.length },
                    { val: dcFilter, set: withPageReset(setDcFilter), label: zh ? '站点' : 'Site', opts: dcList.map(d => ({ v: d.value, l: d.label })), hide: !dcList.length },
                    { val: deptFilter, set: withPageReset(setDeptFilter), label: zh ? '业务部门' : 'Department', opts: deptList.map(d => ({ v: d, l: d })), hide: !deptList.length },
                    { val: lifecycleFilter, set: withPageReset(setLifecycleFilter), label: zh ? '生命周期' : 'Lifecycle', opts: LIFECYCLE_STATUSES.map(s => ({ v: s.value, l: s.label[zh ? 'zh' : 'en'] })), hide: false },
                  ].filter(f => !f.hide).map(f => renderFilterSelect(f))}
                </div>
              </div>
            )}
          </div>
          {isMobile ? (
            <div className="p-3 space-y-2.5">
              {loading && assets.length === 0 ? (
                <div className="py-16 text-center text-gray-400">
                  <RefreshCw size={18} className="mx-auto mb-2 animate-spin text-blue-500" />
                  <p className="text-xs font-medium">{zh ? '加载资产中...' : 'Loading...'}</p>
                </div>
              ) : assetError && displayAssets.length === 0 ? (
                <div className="py-16 text-center text-sm text-rose-600">
                  {assetError.permissionDenied ? (zh ? '无权查看资产列表。' : 'You do not have permission to view the asset list.') : (zh ? '资产列表加载失败，请使用上方按钮重试。' : 'The asset list could not be loaded. Use the retry button above.')}
                </div>
              ) : displayAssets.length === 0 ? (
                <div className="py-14 text-center">
                  <div className="relative mx-auto mb-3 h-16 w-16"><div className="absolute inset-0 flex items-center justify-center rounded-2xl bg-blue-50 dark:bg-blue-950/40"><Package size={28} className="text-blue-500" /></div></div>
                  <p className="mb-1 text-sm font-bold text-gray-800 dark:text-zinc-200">{hasFilters || severityFilter !== 'all' ? (zh ? '暂无匹配当前筛选条件的资产' : 'No assets match the filters') : (zh ? '暂无资产数据' : 'No asset records')}</p>
                  <p className="mx-auto mb-4 max-w-xs text-xs leading-relaxed text-gray-400">{hasFilters || severityFilter !== 'all' ? (zh ? '请尝试重置筛选或切换严重级别分类' : 'Try resetting the filters or switching the severity category') : (zh ? '添加网络设备和服务器，自动发现拓扑，连接监控系统' : 'Add devices, discover topology, connect monitoring')}</p>
                  <div className="flex flex-wrap items-center justify-center gap-2">
                    {hasFilters || severityFilter !== 'all' ? (
                      <button type="button" onClick={clearAllFilters} className="flex min-h-10 items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2 text-xs font-bold text-white hover:bg-blue-700"><RefreshCw size={13} />{zh ? '重置所有筛选' : 'Reset All Filters'}</button>
                    ) : canWriteAssets ? (
                      <>
                        <button type="button" onClick={openAdd} className="flex min-h-10 items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2 text-xs font-bold text-white hover:bg-blue-700"><Plus size={13} />{zh ? '新建' : 'New'}</button>
                        <button type="button" onClick={() => fileInputRef.current?.click()} className="flex min-h-10 items-center gap-1.5 rounded-xl border border-gray-200 px-4 py-2 text-xs font-semibold text-gray-600 hover:bg-gray-50 dark:border-zinc-700 dark:text-zinc-300"><Upload size={12} />{zh ? '导入 Excel' : 'Import Excel'}</button>
                      </>
                    ) : null}
                  </div>
                </div>
              ) : (
                <>
                  <div className="flex items-center justify-between px-1 text-xs text-gray-500 dark:text-zinc-400">
                    <label className="flex min-h-9 cursor-pointer items-center gap-2">
                      <input type="checkbox" checked={displayAssets.length > 0 && displayAssets.every(a => selectedIds.has(a.id))} onChange={toggleAll} disabled={batchSnmpSyncing} className="h-4 w-4 rounded border-gray-300 accent-blue-600" />
                      <span>{zh ? '全选本页' : 'Select page'}</span>
                    </label>
                    <span className="font-mono tabular-nums">{displayAssets.length} / {total}</span>
                  </div>
                  <MobileCardList>
                    {displayAssets.map(a => {
                      const sel = selectedIds.has(a.id);
                      const rackLoc = [a.rack, formatAssetRackUnit(a.rack_unit) !== '—' ? formatAssetRackUnit(a.rack_unit) : ''].filter(Boolean).join(' · ') || '—';
                      const vendorModel = [a.vendor, a.model].filter(Boolean).join(' ') || '—';
                      return (
                        <MobileCard
                          key={a.id}
                          onClick={() => setDrawerAsset(a)}
                          className={sel ? 'ring-2 ring-blue-500/30 border-blue-300 dark:border-blue-700' : ''}
                          title={
                            <div className="flex items-center gap-2">
                              <input
                                type="checkbox"
                                checked={sel}
                                disabled={batchSnmpSyncing}
                                aria-label={zh ? `选择 ${a.hostname || a.asset_tag}` : `Select ${a.hostname || a.asset_tag}`}
                                onClick={e => e.stopPropagation()}
                                onChange={() => toggle(a.id)}
                                className="h-4 w-4 shrink-0 rounded border-gray-300 accent-blue-600"
                              />
                              <span className="min-w-0 truncate">{a.hostname || a.asset_tag || '—'}</span>
                            </div>
                          }
                          subtitle={<span className="font-mono">{a.management_ip || a.asset_tag || '—'}</span>}
                          badge={renderAssetCell('status', a)}
                          actions={
                            <ActionIconGroup label={zh ? '资产操作' : 'Asset actions'}>
                              {terminalAllowed && !readOnlyAssets && a.management_ip && a.connection_method?.toLowerCase() === 'ssh' && (currentUser?.role === 'Operator' || currentUser?.role === 'Administrator') && (
                                <ActionIconButton icon={Terminal} label={zh ? '特权本地 SSH' : 'Privileged local SSH'} onClick={() => void launchAssetTerminal({ accessLevel: 'admin', device: { hostname: a.hostname, ip_address: a.management_ip, management_port: Number(a.management_port || 22) || 22 } })} />
                              )}
                              {a.asset_type === 'network_device' && canWriteAssets && <ActionIconButton icon={Layers} label={zh ? '堆叠成员' : 'Stack members'} onClick={() => setStackModal({ mode: 'members', asset: a })} />}
                              {canWriteAssets && <ActionIconButton icon={Copy} label={zh ? '复制' : 'Copy'} variant="accent" onClick={() => openCopy(a)} />}
                              {canWriteAssets && <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => openEdit(a)} />}
                              {canDeleteAssets && <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setDeleteError(null); setDeleteTarget(a); }} />}
                            </ActionIconGroup>
                          }
                        >
                          <MobileCardField label={zh ? '资产编号' : 'Asset Tag'} value={renderAssetCell('asset_tag', a)} />
                          <MobileCardField label={zh ? '类型' : 'Type'} value={renderAssetCell('asset_type', a)} />
                          <MobileCardField label={zh ? '厂商 / 型号' : 'Vendor / Model'} value={vendorModel} />
                          <MobileCardField label={zh ? '站点 / 机柜' : 'Site / Rack'} value={`${a.site_name || a.site_code || '—'} · ${rackLoc}`} />
                          <MobileCardField label={zh ? '生命周期' : 'Lifecycle'} value={renderAssetCell('lifecycle', a)} />
                          {a.tags?.length ? <MobileCardField label={zh ? '标签' : 'Tags'} value={renderAssetCell('tags', a)} /> : null}
                        </MobileCard>
                      );
                    })}
                  </MobileCardList>
                </>
              )}
            </div>
          ) : (
          <DataTableFrame className="rounded-none border-0 shadow-none">
            <DataTable className="text-xs" exportConfig={{ filename: 'assets', language: zh ? 'zh' : 'en', disabled: loading || displayAssets.length === 0, exportData: exportAssetData }}>
              <thead>
                <tr className="border-b border-gray-100 dark:border-zinc-800 bg-gray-50/50 dark:bg-zinc-800/40">
                  <th className="w-8 px-3 py-3 text-center"><input type="checkbox" checked={displayAssets.length > 0 && displayAssets.every(a => selectedIds.has(a.id))} onChange={toggleAll} disabled={batchSnmpSyncing} className="h-3.5 w-3.5 rounded border-gray-300 accent-blue-600 cursor-pointer disabled:cursor-not-allowed" /></th>
                  {visibleAssetColumns.map(c => <th key={c.key} className={`text-left px-3 py-3 text-[11px] font-bold uppercase tracking-wider text-gray-400 ${c.width}`}>{zh ? c.zh : c.en}</th>)}
                  <TableActionHeader className="w-24 px-3 py-3 text-[11px] font-bold uppercase tracking-wider text-gray-400 pr-4">{zh ? '操作' : 'Actions'}</TableActionHeader>
                </tr>
              </thead>
              <tbody>
                {loading && assets.length === 0 ? (
                  <tr><td colSpan={visibleAssetColumns.length + 2} className="text-center py-20 text-gray-400"><RefreshCw size={18} className="mx-auto mb-2 animate-spin text-blue-500" /><p className="text-xs font-medium">{zh ? '加载资产中...' : 'Loading...'}</p></td></tr>
                ) : assetError && displayAssets.length === 0 ? (
                  <tr><td colSpan={visibleAssetColumns.length + 2} className="py-20 text-center text-sm text-rose-600">{assetError.permissionDenied ? (zh ? '无权查看资产列表。' : 'You do not have permission to view the asset list.') : (zh ? '资产列表加载失败，请使用上方按钮重试。' : 'The asset list could not be loaded. Use the retry button above.')}</td></tr>
                ) : displayAssets.length === 0 ? (
                  <tr><td colSpan={visibleAssetColumns.length + 2} className="py-20">
                    <div className="text-center max-w-lg mx-auto">
                      <div className="relative h-20 w-20 mx-auto mb-4"><div className="absolute inset-0 rounded-2xl bg-blue-50 dark:bg-blue-950/40 flex items-center justify-center"><Package size={32} className="text-blue-500" /></div></div>
                      <p className="text-base font-bold text-gray-800 dark:text-zinc-200 mb-1">{hasFilters || severityFilter !== 'all' ? (zh ? '暂无匹配当前筛选条件的资产' : 'No assets match the filters') : (zh ? '暂无资产数据' : 'No asset records')}</p>
                      <p className="text-xs text-gray-400 mb-5 leading-relaxed max-w-sm mx-auto">{hasFilters || severityFilter !== 'all' ? (zh ? '请尝试重置筛选或切换严重级别分类' : 'Try resetting the filters or switching the severity category') : (zh ? '添加网络设备和服务器，自动发现拓扑，连接监控系统' : 'Add devices, discover topology, connect monitoring')}</p>
                      <div className="flex items-center justify-center gap-2 flex-wrap">
                        {hasFilters || severityFilter !== 'all' ? (
                          <button type="button" onClick={clearAllFilters} className="flex items-center gap-1.5 px-4 py-2 rounded-xl bg-blue-600 text-white text-xs font-bold hover:bg-blue-700 shadow-2xs cursor-pointer"><RefreshCw size={13} />{zh ? '重置所有筛选' : 'Reset All Filters'}</button>
                        ) : canWriteAssets ? (
                          <>
                            <button onClick={openAdd} className="flex items-center gap-1.5 px-4 py-2 rounded-xl bg-blue-600 text-white text-xs font-bold hover:bg-blue-700 shadow-2xs cursor-pointer"><Plus size={13} />{zh ? '新建' : 'New'}</button>
                            <button onClick={() => fileInputRef.current?.click()} className="flex items-center gap-1.5 px-4 py-2 rounded-xl border border-gray-200 dark:border-zinc-700 text-gray-600 dark:text-zinc-300 text-xs font-semibold hover:bg-gray-50 cursor-pointer"><Upload size={12} />{zh ? '导入 Excel' : 'Import Excel'}</button>
                          </>
                        ) : null}
                      </div>
                    </div>
                  </td></tr>
                ) : (() => {
                  const renderAssetRow = (a: Asset) => {
                    const sel = selectedIds.has(a.id);
                    const isDrawerTarget = drawerAsset?.id === a.id;
                    return (
                      <tr key={a.id} data-selected={sel || isDrawerTarget || undefined} aria-selected={sel || isDrawerTarget} onClick={() => setDrawerAsset(a)} className={`border-b border-gray-100 dark:border-zinc-800 cursor-pointer transition-colors ${sel ? 'bg-blue-50/50 dark:bg-blue-950/20' : isDrawerTarget ? 'bg-gray-50 dark:bg-zinc-800/40' : 'hover:bg-gray-50/70 dark:hover:bg-zinc-800/30'}`}>
                        <td className="px-3 py-2.5 text-right" onClick={e => e.stopPropagation()}><input type="checkbox" checked={sel} onChange={() => toggle(a.id)} disabled={batchSnmpSyncing} className="h-3.5 w-3.5 rounded border-gray-300 accent-blue-600 cursor-pointer disabled:cursor-not-allowed" /></td>
                        {visibleAssetColumns.map(c => <td key={c.key} className="px-3 py-2.5 text-xs">{renderAssetCell(c.key, a)}</td>)}
                        <TableActionCell className="px-3 py-2.5 whitespace-nowrap" onClick={e => e.stopPropagation()}>
                          <ActionIconGroup label={zh ? '资产操作' : 'Asset actions'}>
                            {terminalAllowed && !readOnlyAssets && a.management_ip && a.connection_method?.toLowerCase() === 'ssh' && (currentUser?.role === 'Operator' || currentUser?.role === 'Administrator') && (
                              <ActionIconButton icon={Terminal} label={zh ? '特权本地 SSH' : 'Privileged local SSH'} onClick={() => void launchAssetTerminal({ accessLevel: 'admin', device: { hostname: a.hostname, ip_address: a.management_ip, management_port: Number(a.management_port || 22) || 22 } })} />
                            )}
                            {a.asset_type === 'network_device' && canWriteAssets && <ActionIconButton icon={Layers} label={zh ? '堆叠成员' : 'Stack members'} onClick={() => setStackModal({ mode: 'members', asset: a })} />}
                            {canWriteAssets && <ActionIconButton icon={Copy} label={zh ? '复制' : 'Copy'} variant="accent" onClick={() => openCopy(a)} />}
                            {canWriteAssets && <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => openEdit(a)} />}
                            {canDeleteAssets && <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setDeleteError(null); setDeleteTarget(a); }} />}
                          </ActionIconGroup>
                        </TableActionCell>
                      </tr>
                    );
                  };
                  if (!shouldVirtualizeAssets) return displayAssets.map(renderAssetRow);
                  const virtualItems = assetRowVirtualizer.getVirtualItems();
                  const paddingTop = virtualItems.length > 0 ? virtualItems[0].start : 0;
                  const paddingBottom = virtualItems.length > 0 ? Math.max(0, assetRowVirtualizer.getTotalSize() - virtualItems[virtualItems.length - 1].end) : 0;
                  return (
                    <>
                      {paddingTop > 0 && <tr aria-hidden="true"><td colSpan={visibleAssetColumns.length + 2} style={{ height: `${paddingTop}px`, padding: 0, border: 0 }} /></tr>}
                      {virtualItems.map(v => { const row = displayAssets[v.index]; return row ? renderAssetRow(row) : null; })}
                      {paddingBottom > 0 && <tr aria-hidden="true"><td colSpan={visibleAssetColumns.length + 2} style={{ height: `${paddingBottom}px`, padding: 0, border: 0 }} /></tr>}
                    </>
                  );
                })()}
              </tbody>
            </DataTable>
          </DataTableFrame>
          )}
          <Pagination currentPage={page} totalItems={total} onPageChange={setPage} itemsPerPage={pageSize} onItemsPerPageChange={withPageReset(setPageSize)} language={language} alwaysVisible />
        </div>
        {terminalSession && (
          <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-2 backdrop-blur-sm sm:p-4" onClick={() => setTerminalSession(null)}>
            <div className="bg-[#0b1220] rounded-2xl w-full max-w-[900px] h-[min(560px,92dvh)] max-h-[92dvh] border border-white/10 shadow-2xl flex flex-col overflow-hidden" onClick={e => e.stopPropagation()}>
              <div className="min-h-10 shrink-0 border-b border-white/10 px-3 py-1.5 flex items-center justify-between gap-2 text-white/80 text-xs">
                <div className="min-w-0 truncate font-semibold">{terminalSession.title}</div>
                <div className="flex shrink-0 items-center gap-2">
                  <button onClick={() => void launchAssetTerminal(terminalSession)} className="text-[10px] bg-emerald-500/20 text-emerald-400 px-2 py-1 rounded-lg hover:bg-emerald-500/30 transition-all flex items-center gap-1 cursor-pointer">
                    <MonitorSpeaker size={10} />
                    {(() => { const appName = TERMINAL_APP_LABELS[getLocalTerminalConfig().app] || 'Terminal'; return zh ? `${appName} 调起` : `Launch ${appName}`; })()}
                  </button>
                  <button onClick={() => setTerminalSession(null)} aria-label={zh ? '关闭终端' : 'Close terminal'} className="flex min-h-9 min-w-9 items-center justify-center text-white/50 hover:text-white cursor-pointer sm:min-h-0 sm:min-w-0"><X size={14} /></button>
                </div>
              </div>
              <div className="flex-1 min-h-0 bg-black/20 relative overflow-hidden"><div ref={el => el && initTerminal(el, 'asset-terminal')} className="absolute inset-0 p-2" /></div>
              <div className="shrink-0 border-t border-white/10 px-3 pt-2 pb-[calc(0.5rem+var(--safe-bottom))] sm:py-2 flex items-center gap-2">
                <input value={terminalInput} onChange={e => setTerminalInput(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') sendTerminalInput(); }} placeholder={zh ? '输入命令并回车' : 'Type command and press Enter'} className="min-w-0 flex-1 h-10 sm:h-8 bg-black/30 border border-white/15 rounded-lg px-2 text-xs text-white outline-none" />
                <button onClick={sendTerminalInput} className="h-10 sm:h-8 shrink-0 px-3 rounded-lg bg-blue-600 text-white text-xs font-bold hover:bg-blue-700 cursor-pointer">{zh ? '发送' : 'Send'}</button>
              </div>
            </div>
          </div>
        )}
      </div>
      <AssetDetailDrawer isOpen={!!drawerAsset} onClose={() => setDrawerAsset(null)} drawerAsset={drawerAsset} language={language} refreshKey={detailRefreshKey} />
      {showBatchTakeoverConfirm && (
        <div className="fixed inset-0 z-[230] flex items-center justify-center p-2 sm:p-4">
          <div className="absolute inset-0 bg-slate-950/45 backdrop-blur-sm" onClick={() => setShowBatchTakeoverConfirm(false)} />
          <div ref={batchTakeoverDialogRef} role="alertdialog" aria-modal="true" aria-labelledby={batchTakeoverDialogTitleId} aria-describedby={batchTakeoverDialogDescriptionId} className="nx-form-dialog-surface relative max-h-[92dvh] w-full max-w-md overflow-y-auto p-5 shadow-2xl">
            <div className="flex items-start gap-3">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-cyan-50 text-cyan-600"><Shield size={18} /></div>
              <div>
                <h3 id={batchTakeoverDialogTitleId} className="text-base font-bold">{zh ? '确认批量口令上收' : 'Confirm batch takeover'}</h3>
                <p id={batchTakeoverDialogDescriptionId} className="mt-1 text-xs leading-5 text-[var(--ui-fg-muted)]">{zh ? `将检查并处理已选择的 ${selectedIds.size} 台资产。已绑定凭据的设备会自动跳过，不会修改设备口令。` : `The selected ${selectedIds.size} asset(s) will be checked and processed. Credential-bound devices will be skipped without changing their passwords.`}</p>
              </div>
            </div>
            <div className="mt-4 rounded-xl border border-[var(--ui-border)] bg-[var(--ui-accent-subtle)] px-3 py-2 text-[11px] leading-5 text-[var(--ui-fg)]">{zh ? '未绑定凭据的设备才会进入后台上收，并在下方显示逐设备结果。' : 'Only unbound devices enter the background takeover task; per-device results will appear below.'}</div>
            <div className="nx-form-dialog-footer -mx-5 -mb-5 mt-5 flex justify-end gap-2 px-5 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:py-3">
              <button type="button" data-batch-takeover-cancel onClick={() => setShowBatchTakeoverConfirm(false)} className="nx-dialog-action-secondary min-h-10 rounded-xl border px-4 py-2 text-sm font-semibold sm:min-h-0">{zh ? '取消' : 'Cancel'}</button>
              <button type="button" onClick={() => { setShowBatchTakeoverConfirm(false); void handleBatchTakeover(); }} className="nx-dialog-action-primary inline-flex min-h-10 items-center gap-1.5 rounded-xl border px-4 py-2 text-sm font-semibold sm:min-h-0"><Shield size={14} />{zh ? '确认上收' : 'Start takeover'}</button>
            </div>
          </div>
        </div>
      )}
      <DeleteConfirmModal isOpen={!!deleteTarget} onClose={() => { setDeleteTarget(null); setDeleteError(null); }} deleteTarget={deleteTarget} handleDelete={handleDelete} error={deleteError} language={language} />
      <TerminalAccessModal isOpen={!!terminalTarget} onClose={() => setTerminalTarget(null)} terminalTarget={terminalTarget} terminalAccessLevel={terminalAccessLevel} setTerminalAccessLevel={setTerminalAccessLevel} approvalData={approvalData} setApprovalData={setApprovalData} terminalReason={terminalReason} setTerminalReason={setTerminalReason} terminalRequesting={terminalRequesting} systemInfo={systemInfo} requestTerminalAccess={requestTerminalAccess} setIsApproved={setIsApproved} language={language} />
      {localTerminalMfa && (
        <DeviceMfaModal
          isZh={zh} target={{ device: localTerminalMfa.target.device, appType: 'xshell', identity: 'privileged' }}
          fixedPin={localTerminalMfa.fixedPin} dynamicCode={localTerminalMfa.code} showFixedPin={localTerminalMfa.visible}
          onFixedPinChange={(fixedPin) => setLocalTerminalMfa({ ...localTerminalMfa, fixedPin })}
          onDynamicCodeChange={(code) => setLocalTerminalMfa({ ...localTerminalMfa, code })}
          onToggleFixedPin={() => setLocalTerminalMfa({ ...localTerminalMfa, visible: !localTerminalMfa.visible })}
          onClose={() => setLocalTerminalMfa(null)}
          onVerify={() => void launchAssetTerminal(localTerminalMfa.target, localTerminalMfa)}
        />
      )}
      <AssetModal isOpen={showModal} onClose={() => setShowModal(false)} isEditMode={!!editingAsset} editingAsset={editingAsset} form={form} setForm={setForm} saving={saving} modalError={modalError} setModalError={setModalError} showEnableSecret={showEnableSecret} setShowEnableSecret={setShowEnableSecret} showProductionConfirm={showProductionConfirm} setShowProductionConfirm={setShowProductionConfirm} handleSave={handleSave} doSave={doSave} language={language} setFeedbackMsg={setFeedbackMsg} allTags={allTags} initialSites={sites} initialRacks={allRacks} />
      <AssetImportValidationModal isOpen={showValidationModal} onClose={() => setShowValidationModal(false)} language={language} missingRacks={missingRacks} existingRacks={allRacks} onConfirm={handleValidationConfirm} saving={validationModalSaving} />
      {stackModal && <StackMembersModal mode={stackModal.mode} asset={stackModal.asset} language={language} monitoringAllowed={monitoringAllowed} onClose={() => setStackModal(null)} onChanged={() => { setDetailRefreshKey(k => k + 1); void fetchAssets(); }} />}
    </div>
  );
};

export default AssetManagementTab;

