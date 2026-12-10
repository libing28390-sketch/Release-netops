import React, { useState, useEffect, useCallback, useMemo } from 'react';
import type { Terminal as XTerm } from 'xterm';
import type { FitAddon } from 'xterm-addon-fit';
import {
  Package, Plus, Trash2, Search, X, RefreshCw, Download, Pencil, Copy,
  Server, Router, AlertTriangle, SlidersHorizontal,
  Wifi, Upload, FileText, Layers,
  AlertCircle, CheckCircle2, Info,
  Flame, Lock, Terminal, Eye, EyeOff, Loader2, Shield, User, MonitorSpeaker
} from 'lucide-react';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { TableActionCell, TableActionHeader } from '../../components/ui/TableActionColumn';
import type * as XLSXTypes from 'xlsx';
import { AnimatePresence, motion } from 'motion/react';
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
import { formatTerminalAgentError, getLocalTerminalConfig, launchTerminalAgent, TERMINAL_APP_LABELS } from '../../utils/localTerminal';
import DeviceMfaModal from '../AccessCenterTab/components/DeviceMfaModal';
import { useInventoryStore } from '../../store/inventoryStore';
import type { TagDefinition } from '../../types';

import { Asset, AssetSummary, AssetManagementTabProps } from './types';
import StackMembersModal from './StackMembersModal';
import {
  STATUSES,
  TYPES,
  LIFECYCLE_STATUSES,
  EMPTY_FORM,
  VENDOR_PLATFORMS,
  SERVER_PLATFORMS,
  ALL_PLATFORMS,
  COL_MAP,
  IMPORT_VALUE_MAP,
  NETWORK_IMPORT_PLATFORM_VALUES,
  NETWORK_IMPORT_VENDOR_VALUES,
  NETWORK_TOPOLOGY_ROLE_OPTIONS,
  TOPOLOGY_FUNCTION_OPTIONS,
  TOPOLOGY_ZONE_OPTIONS,
  SSH_ALGORITHM_PROFILE_VALUES,
  isNetworkVendor,
  isCiscoNetworkPlatform,
  isValidVendorPlatform,
  normalizeImportedVendor,
  normalizeImportedPlatform,
  isValidIpAddress,
} from './constants';
import { statusMeta, typeMeta } from './helpers';
import { getMissingAssetRequiredFields, assetRequiredFieldLabel } from './requiredFields';
import type {
  ManagementMethodImportRow,
  RemoteDesktopProfileImportRow,
  TelemetrySubscriptionImportRow,
} from './importUtils';

import { DeleteConfirmModal } from './components/DeleteConfirmModal';
import { AssetImportValidationModal, MissingRackInfo, RackResolution } from './components/AssetImportValidationModal';
import { TerminalAccessModal } from './components/TerminalAccessModal';
import { AssetDetailDrawer } from './components/AssetDetailDrawer';
import { AssetModal } from './components/AssetModal';
import { assetCategoryLabel, buildAssetExportData, fetchAllAssetPages, type AssetExportColumnKey } from './exportUtils';
import { deviceRoleLabel } from '../../domain/deviceLabels';

type AssetImportSkippedItem = {
  asset_tag?: string;
  hostname?: string;
  reason?: string;
  existing_hostname?: string;
  duplicate_labels?: string[];
  duplicate_values?: string[];
};

type BatchTakeoverResult = {
  id: string;
  hostname?: string;
  management_ip?: string;
  status: 'blocked_credential' | 'triggered' | 'running' | 'completed' | 'failed' | 'error' | 'timeout' | string;
  message?: string;
  credential_name?: string;
  device_count?: number;
  device_names?: string[];
};

type BatchSnmpSyncResult = {
  asset_id: string;
  device_id?: string;
  hostname?: string;
  management_ip?: string;
  status: 'synced' | 'partial' | 'failed' | 'skipped';
  message?: string;
  hostname_sync?: { status?: string; hostname?: string; error?: string };
  detected_model?: string;
  synced_model?: string;
  model_source?: string;
  serial_sync?: { status?: string; members_count?: number; message?: string; synced_serial_number?: string };
  rack_sync?: { status?: string; message?: string };
};


type AssetColumnKey = Exclude<AssetExportColumnKey, 'ssh_algorithm_profile'>;

type AssetLoadIssue = {
  status: number | null;
  message: string;
  permissionDenied: boolean;
};

// Background enrichment job polling after an asset import (review item #28).
const IMPORT_JOB_POLL_INTERVAL_MS = 3_000;
const IMPORT_JOB_POLL_TIMEOUT_MS = 10 * 60_000;
const IMPORT_JOB_MAX_CONSECUTIVE_ERRORS = 3;

type ImportJobProgress = {
  batchId: string;
  status: string;
  processed: number;
  total: number;
};

const formatImportJobSummaryDetails = (summary: Record<string, unknown>): string[] => Object.entries(summary)
  .filter(([, value]) => ['string', 'number', 'boolean'].includes(typeof value) && String(value).trim() !== '')
  .slice(0, 8)
  .map(([key, value]) => `${key}: ${String(value)}`);

const getAssetLoadIssue = (error: unknown, language: string, resource: string): AssetLoadIssue => {
  const status = error instanceof ApiError ? error.status : null;
  const zh = language === 'zh';
  const permissionDenied = status === 401 || status === 403;
  const message = status === 401
    ? (zh ? '登录状态已失效，请重新登录后重试。' : 'Your session has expired. Sign in again and retry.')
    : status === 403
      ? (zh ? `你没有权限查看${resource}。` : `You do not have permission to view ${resource.toLowerCase()}.`)
      : (zh ? `${resource}加载失败，请重试。` : `Unable to load ${resource.toLowerCase()}. Retry to check again.`);
  return { status, message, permissionDenied };
};

const isGenericAssetValidationSummary = (value: unknown): boolean => typeof value === 'string'
  && /^(?:保存校验失败，请检查填写内容。?|validation failed\. check the form and retry\.?)$/i.test(value.trim());

const formatAssetValidationDetail = (value: unknown): string => {
  if (typeof value === 'string') {
    const message = value.trim();
    return message && !isGenericAssetValidationSummary(message) ? message : '';
  }
  if (Array.isArray(value)) {
    const messages = value.map(item => {
      if (typeof item === 'string') return formatAssetValidationDetail(item);
      if (!item || typeof item !== 'object') return '';
      const validation = item as { loc?: unknown; msg?: unknown; message?: unknown; detail?: unknown };
      const field = Array.isArray(validation.loc)
        ? validation.loc.map(String).filter(part => part && part !== 'body').join('.')
        : '';
      const reason = formatAssetValidationDetail(validation.msg ?? validation.message ?? validation.detail);
      return reason ? (field ? `${field}：${reason}` : reason) : '';
    }).filter(Boolean);
    return messages.join('；');
  }
  if (value && typeof value === 'object') {
    const detail = value as { detail?: unknown; message?: unknown; details?: unknown; errors?: unknown };
    const nested = detail.details && typeof detail.details === 'object'
      ? (detail.details as { errors?: unknown }).errors
      : detail.errors;
    const fieldErrors = formatAssetValidationDetail(nested);
    if (fieldErrors) return fieldErrors;
    const nestedDetail = formatAssetValidationDetail(detail.detail);
    if (nestedDetail) return nestedDetail;
    return formatAssetValidationDetail(detail.message);
  }
  return '';
};

const getAssetSaveErrorMessage = (error: unknown, language: string, secretValues: string[]) => {
  const zh = language === 'zh';
  if (error instanceof ApiError && error.status === 401) return zh ? '登录状态已失效，请重新登录后再保存。' : 'Your session has expired. Sign in again before saving.';
  if (error instanceof ApiError && error.status === 403) return zh ? '你没有权限保存资产。' : 'You do not have permission to save assets.';
  if (error instanceof ApiError && (error.status === 400 || error.status === 422)) {
    let detail = formatAssetValidationDetail(error.detail)
      || formatAssetValidationDetail(error.message)
      || (zh ? `服务端未返回具体校验原因（HTTP ${error.status}）` : `The server returned no validation detail (HTTP ${error.status})`);
    if (error.requestId && !detail.includes(error.requestId)) {
      detail = `${detail} (${zh ? '请求编号' : 'Request ID'}: ${error.requestId})`;
    }
    for (const secret of secretValues.filter(Boolean)) detail = detail.split(secret).join('[已隐藏]');
    return detail;
  }
  if (error instanceof ApiError && error.status >= 500) {
    return `${zh ? '服务暂时不可用，请稍后重试。' : 'The service is temporarily unavailable. Retry shortly.'}${error.requestId ? ` (${zh ? '请求编号' : 'Request ID'}: ${error.requestId})` : ''}`;
  }
  if (error instanceof ApiError) return `${zh ? '保存失败，请重试。' : 'Save failed. Retry.'}${error.requestId ? ` (${zh ? '请求编号' : 'Request ID'}: ${error.requestId})` : ''}`;
  return zh ? '网络错误，资产未保存。请检查连接后重试。' : 'Network error. The asset was not saved. Check your connection and retry.';
};

type AssetColumnDefinition = {
  key: AssetColumnKey;
  zh: string;
  en: string;
  width: string;
};

const ASSET_COLUMN_DEFS: AssetColumnDefinition[] = [
  { key: 'hostname', zh: '设备', en: 'Device', width: 'min-w-[150px]' },
  { key: 'asset_tag', zh: '资产编号', en: 'Asset tag', width: 'min-w-[130px]' },
  { key: 'asset_type', zh: '资产类型', en: 'Asset type', width: 'min-w-[110px]' },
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

const LEGACY_DEFAULT_ASSET_COLUMNS: Record<AssetColumnKey, boolean> = {
  hostname: true,
  asset_tag: false,
  asset_type: true,
  device_category: false,
  device_role: false,
  site: false,
  rack: true,
  rack_unit: true,
  status: true,
  tags: false,
  vendor: false,
  model: false,
  serial_number: false,
  management_ip: true,
  lifecycle: false,
  created_at: true,
  updated_at: true,
};

const DEFAULT_ASSET_COLUMNS: Record<AssetColumnKey, boolean> = {
  hostname: true,
  asset_tag: true,
  asset_type: true,
  device_category: true,
  device_role: true,
  site: true,
  rack: false,
  rack_unit: false,
  status: true,
  tags: false,
  vendor: true,
  model: true,
  serial_number: true,
  management_ip: true,
  lifecycle: true,
  created_at: false,
  updated_at: false,
};

type AssetColumnVisibility = Record<AssetColumnKey, boolean>;

const ASSET_COLUMN_STORAGE_KEY = 'netops:assets:columns:v1';

const loadAssetColumnVisibility = (): AssetColumnVisibility => {
  try {
    const stored = window.localStorage.getItem(ASSET_COLUMN_STORAGE_KEY);
    const saved = stored ? JSON.parse(stored) as Record<string, unknown> : {};
    const isLegacyDefault = stored && ASSET_COLUMN_DEFS.every(({ key }) => saved[key] === LEGACY_DEFAULT_ASSET_COLUMNS[key]);
    if (isLegacyDefault) return { ...DEFAULT_ASSET_COLUMNS };
    return Object.fromEntries(ASSET_COLUMN_DEFS.map(({ key }) => [
      key,
      typeof saved[key] === 'boolean' ? saved[key] : DEFAULT_ASSET_COLUMNS[key],
    ])) as AssetColumnVisibility;
  } catch {
    return { ...DEFAULT_ASSET_COLUMNS };
  }
};

const NETWORK_TEMPLATE_ROLES = new Set<string>(NETWORK_TOPOLOGY_ROLE_OPTIONS.map(option => option.value));
const NETWORK_TEMPLATE_CATEGORIES = new Set([
  'switch', 'router', 'firewall', 'load_balancer', 'wireless_controller', 'wireless_ap', 'sdwan_edge', 'vpn_gateway', 'other_network',
]);
const SERVER_TEMPLATE_ROLES = new Set([
  'application_server', 'database_server', 'web_server', 'file_server', 'middleware_server',
  'virtual_host', 'storage', 'backup_server', 'other_server',
]);
const SERVER_TEMPLATE_CATEGORIES = new Set([
  'rack_server', 'blade_server', 'tower_server', 'high_density', 'gpu_server', 'storage_server', 'virtual_host', 'other_server',
]);

const FALLBACK_TEMPLATE_DATE_FORMAT = 'yyyy/mm/dd';

const toFallbackTemplateExcelSerial = (value: unknown): number | null => {
  if (value instanceof Date) {
    return (Date.UTC(value.getUTCFullYear(), value.getUTCMonth(), value.getUTCDate()) - Date.UTC(1899, 11, 30)) / 86400000;
  }
  const match = String(value ?? '').trim().match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const timestamp = Date.UTC(year, month - 1, day);
  const parsed = new Date(timestamp);
  if (parsed.getUTCFullYear() !== year || parsed.getUTCMonth() !== month - 1 || parsed.getUTCDate() !== day) return null;
  return (timestamp - Date.UTC(1899, 11, 30)) / 86400000;
};

const formatFallbackTemplateDateColumns = (
  XLSX: typeof XLSXTypes,
  worksheet: XLSXTypes.WorkSheet,
  headers: string[],
) => {
  const dateColumns = headers
    .map((header, index) => ({ header, index }))
    .filter(({ header }) => ['购买日期', '保修到期', 'Purchase Date', 'Warranty Expiry'].includes(header));
  const range = worksheet['!ref'] ? XLSX.utils.decode_range(worksheet['!ref']) : null;
  if (!range || dateColumns.length === 0) return;

  for (const { index } of dateColumns) {
    for (let rowIndex = range.s.r + 1; rowIndex <= range.e.r; rowIndex += 1) {
      const address = XLSX.utils.encode_cell({ r: rowIndex, c: index });
      const cell = worksheet[address];
      if (!cell || cell.v === '' || cell.v == null) continue;
      const serial = typeof cell.v === 'number' ? cell.v : toFallbackTemplateExcelSerial(cell.v);
      if (serial == null || !Number.isFinite(serial)) continue;
      cell.v = serial;
      cell.t = 'n';
      cell.z = FALLBACK_TEMPLATE_DATE_FORMAT;
    }
  }
};

type AssetTerminalTarget = {
  accessLevel: 'normal' | 'admin';
  device: { hostname: string; ip_address: string; management_port: number };
};

const AssetManagementTab: React.FC<AssetManagementTabProps> = ({ language, setActiveTab, currentUser }) => {
  const { systemInfo } = useSystem();
  const refreshSharedAssetTotal = useInventoryStore(state => state.fetchAssetsTotal);
  const zh = language === 'zh';
  const goTo = (tab: string) => setActiveTab?.(tab);

  /* ─── State ─── */
  const [assets, setAssets]             = useState<Asset[]>([]);
  const [sites, setSites]               = useState<Array<{ id: string; site_name: string; site_code: string }>>([]);
  const [summary, setSummary]           = useState<AssetSummary | null>(null);
  const [summaryError, setSummaryError] = useState<AssetLoadIssue | null>(null);
  const [sitesError, setSitesError] = useState<AssetLoadIssue | null>(null);
  const [total, setTotal]               = useState(0);
  const [page, setPage]                 = useState(1);
  const [pageSize, setPageSize]         = useState(10);
  const [loading, setLoading]           = useState(true);
  const [assetError, setAssetError] = useState<AssetLoadIssue | null>(null);
  const [assetsLastLoadedAt, setAssetsLastLoadedAt] = useState<Date | null>(null);
  const assetScrollContainerRef = React.useRef<HTMLDivElement>(null);
  const assetFetchSequenceRef = React.useRef(0);
  const summaryFetchSequenceRef = React.useRef(0);

  const [search, setSearch]             = useState('');
  const [typeFilter, setTypeFilter]     = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [vendorFilter, setVendorFilter] = useState('all');
  const [dcFilter, setDcFilter]         = useState('all');
  const [deviceCategoryFilter, setDeviceCategoryFilter] = useState('');
  const [tagFilter, setTagFilter]       = useState<string[]>([]);
  const [terminalSession, setTerminalSession] = useState<(AssetTerminalTarget & { token: string; title: string }) | null>(null);
  const [localTerminalMfa, setLocalTerminalMfa] = useState<{ target: AssetTerminalTarget; fixedPin: string; code: string; visible: boolean } | null>(null);
  const localTerminalLaunching = React.useRef(false);
  const [terminalLines, setTerminalLines] = useState<string>('');
  const [terminalInput, setTerminalInput] = useState('');
  const terminalWsRef = React.useRef<WebSocket | null>(null);
  const [terminals, setTerminals] = useState<Record<string, { term: XTerm; fit: FitAddon }>>({});
  const terminalInitializingRef = React.useRef<Set<string>>(new Set());
  const [showApprovalModal, setShowApprovalModal] = useState(false);
  const [approvalData, setApprovalData] = useState({ ticket: '', reason: '', mfa: '' });
  const [isApproved, setIsApproved] = useState(false);

  /* ─── Terminal/PAM State ─── */
  const [terminalTarget, setTerminalTarget] = useState<Asset | null>(null);
  const [terminalAccessLevel, setTerminalAccessLevel] = useState<'normal' | 'admin'>('normal');
  const [terminalReason, setTerminalReason] = useState('');
  const [terminalRequesting, setTerminalRequesting] = useState(false);

  const launchAssetTerminal = async (target: AssetTerminalTarget, mfa?: { fixedPin: string; code: string }) => {
    if (localTerminalLaunching.current) return;
    if (target.accessLevel === 'admin' && !mfa) {
      setLocalTerminalMfa({ target, fixedPin: '', code: '', visible: false });
      return;
    }
    const { app, path } = getLocalTerminalConfig();
    localTerminalLaunching.current = true;
    setLocalTerminalMfa(null);
    try {
      const response = await fetch('/api/system/launch-terminal', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({
          app_type: app,
          path,
          host: target.device.ip_address,
          access_level: target.accessLevel,
          ...(mfa ? { fixed_pin: mfa.fixedPin, mfa_code: mfa.code } : {}),
        }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.success) {
        setFeedbackMsg({ type: 'error', text: result.error || result.detail || (zh ? '无法创建本地终端会话' : 'Unable to create the local terminal session') });
        return;
      }
      if (result.client_side) {
        await launchTerminalAgent(result.session_token, app, path, result.terminal_mode);
      }
      setTerminalSession((current) => current === target ? null : current);
    } catch (error) {
      setFeedbackMsg({ type: 'error', text: formatTerminalAgentError(error, zh) });
    } finally {
      localTerminalLaunching.current = false;
    }
  };

  const initTerminal = (container: HTMLDivElement, id: string) => {
    if (terminals[id] || terminalInitializingRef.current.has(id)) return;
    terminalInitializingRef.current.add(id);
    void Promise.all([
      import('xterm'),
      import('xterm-addon-fit'),
      import('xterm/css/xterm.css'),
    ]).then(([{ Terminal: XTerm }, { FitAddon }]) => {
      if (!container.isConnected) return;
      const term = new XTerm({
        cursorBlink: true,
        fontSize: 12,
        fontFamily: 'JetBrains Mono, Menlo, Monaco, Consolas, "Courier New", monospace',
        theme: { background: '#0b1220', foreground: '#dbeafe', cursor: '#00bceb' },
      });
      const fitAddon = new FitAddon();
      term.loadAddon(fitAddon);
      term.open(container);
      fitAddon.fit();

      term.onData(data => {
        if (terminalWsRef.current?.readyState === WebSocket.OPEN) {
          terminalWsRef.current.send(data);
        }
      });

      setTerminals(prev => ({ ...prev, [id]: { term, fit: fitAddon } }));
    }).finally(() => {
      terminalInitializingRef.current.delete(id);
    });
  };

  const [feedbackMsg, setFeedbackMsg] = useState<{
    type: 'success' | 'error' | 'warning' | 'info';
    text: string;
    description?: string;
    details?: string[];
  } | null>(null);
  const [importInProgress, setImportInProgress] = useState(false);
  const [batchDeleting, setBatchDeleting] = useState(false);
  const [batchSnmpSyncing, setBatchSnmpSyncing] = useState(false);
  const [deptFilter, setDeptFilter]     = useState('all');
  const [severityFilter, setSeverityFilter] = useState<string>('all');
  const [lifecycleFilter, setLifecycleFilter] = useState('all');
  const [assetColumns, setAssetColumns] = useState<AssetColumnVisibility>(() => loadAssetColumnVisibility());
  const visibleAssetColumns = ASSET_COLUMN_DEFS.filter(column => assetColumns[column.key]);

  const [selectedIds, setSelectedIds]   = useState<Set<string>>(new Set());
  const [drawerAsset, setDrawerAsset]   = useState<Asset | null>(null);
  const [stackModal, setStackModal]     = useState<{ mode: 'import' | 'members'; asset?: Asset | null } | null>(null);

  const [showModal, setShowModal]       = useState(false);
  const [editingAsset, setEditingAsset] = useState<Asset | null>(null);
  const [form, setForm]                 = useState({ ...EMPTY_FORM });
  const editFormBaselineRef = React.useRef<Record<string, any> | null>(null);
  const [saving, setSaving]             = useState(false);
  const saveInFlightRef = React.useRef(false);
  const [deleteTarget, setDeleteTarget] = useState<Asset | null>(null);
  const [deleteError, setDeleteError]   = useState<string | null>(null);
  const [showProductionConfirm, setShowProductionConfirm] = useState(false);
  const [showBatchTakeoverConfirm, setShowBatchTakeoverConfirm] = useState(false);
  const batchTakeoverDialogRef = React.useRef<HTMLDivElement>(null);
  const batchTakeoverDialogTitleId = React.useId();
  const batchTakeoverDialogDescriptionId = React.useId();
  const [modalError, setModalError] = useState<string | null>(null);
  const [showEnableSecret, setShowEnableSecret] = useState(false);
  const [showAdvancedFilter, setShowAdvancedFilter] = useState(false);
  const [rotatingAssetId, setRotatingAssetId] = useState<string | null>(null);
  const [batchTakeoverResults, setBatchTakeoverResults] = useState<BatchTakeoverResult[]>([]);
  const [batchSnmpSyncResults, setBatchSnmpSyncResults] = useState<BatchSnmpSyncResult[]>([]);
  const fileInputRef = React.useRef<HTMLInputElement>(null);
  const importInProgressRef = React.useRef(false);
  const importPollRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const snmpEnrichmentRefreshRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const snmpEnrichmentRefreshActiveRef = React.useRef(false);
  const [importJobProgress, setImportJobProgress] = useState<ImportJobProgress | null>(null);
  const importJobPercent = importJobProgress && importJobProgress.total > 0
    ? Math.max(0, Math.min(100, Math.round((importJobProgress.processed / importJobProgress.total) * 100)))
    : 0;
  const importJobPollRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const importJobPollTokenRef = React.useRef(0);
  const importJobRefreshRef = React.useRef<() => Promise<unknown>>(async () => undefined);
  const rotationPollRef = React.useRef<any>(null);
  const batchTakeoverPollRef = React.useRef<any>(null);

  const [allRacks, setAllRacks] = useState<any[]>([]);
  const [showValidationModal, setShowValidationModal] = useState(false);
  const [missingRacks, setMissingRacks] = useState<MissingRackInfo[]>([]);
  const [pendingImportPayload, setPendingImportPayload] = useState<any[]>([]);
  const [validationModalSaving, setValidationModalSaving] = useState(false);
  const [allTags, setAllTags] = useState<TagDefinition[]>([]);
  useEscapeClose(showBatchTakeoverConfirm, () => setShowBatchTakeoverConfirm(false));
  useFocusTrap(batchTakeoverDialogRef, showBatchTakeoverConfirm, '[data-batch-takeover-cancel]');
  const fetchAllRacks = useCallback(async () => {
    try {
      const data = await apiRequest<{ success?: boolean; data?: unknown }>('/api/racks');
      if (data.success && Array.isArray(data.data)) setAllRacks(data.data);
      else throw new Error('Invalid rack lookup response');
    } catch (error) {
      setFeedbackMsg({ type: 'error', text: getAssetLoadIssue(error, language, zh ? '机柜选项' : 'Rack options').message });
    }
  }, [language, zh]);

  useEffect(() => {
    fetchAllRacks();
  }, [fetchAllRacks]);

  useEffect(() => {
    apiRequest<{ data?: unknown }>('/api/tags/definitions')
      .then(payload => {
        if (!Array.isArray(payload?.data)) throw new Error('Invalid tag lookup response');
        setAllTags(payload.data as TagDefinition[]);
      })
      .catch(error => setFeedbackMsg({ type: 'error', text: getAssetLoadIssue(error, language, zh ? '标签选项' : 'Tag options').message }));
  }, [language, zh]);

  useEffect(() => {
    try {
      window.localStorage.setItem(ASSET_COLUMN_STORAGE_KEY, JSON.stringify(assetColumns));
    } catch {
      // Browser storage may be disabled; the in-memory selection still works.
    }
  }, [assetColumns]);

  useEffect(() => () => {
    if (importPollRef.current) clearTimeout(importPollRef.current);
    if (snmpEnrichmentRefreshRef.current) clearTimeout(snmpEnrichmentRefreshRef.current);
    snmpEnrichmentRefreshActiveRef.current = false;
    importJobPollTokenRef.current += 1;
    if (importJobPollRef.current) clearTimeout(importJobPollRef.current);
    importJobPollRef.current = null;
    if (rotationPollRef.current) clearInterval(rotationPollRef.current);
    if (batchTakeoverPollRef.current) clearInterval(batchTakeoverPollRef.current);
  }, []);

  const fetchSummary = useCallback(async () => {
    const requestSequence = ++summaryFetchSequenceRef.current;
    try {
      const payload = await apiRequest<AssetSummary>('/api/assets/summary');
      if (requestSequence !== summaryFetchSequenceRef.current) return;
      setSummary(payload);
      void refreshSharedAssetTotal();
      setSummaryError(null);
    } catch (error) {
      if (requestSequence === summaryFetchSequenceRef.current) {
        setSummaryError(getAssetLoadIssue(error, language, zh ? '资产概览' : 'asset summary'));
      }
    }
  }, [language, refreshSharedAssetTotal, zh]);

  const fetchSites = useCallback(async () => {
    try {
      const payload = await apiRequest<{ data?: unknown }>('/api/cmdb/sites');
      if (!Array.isArray(payload?.data)) throw new Error('Invalid site lookup response');
      setSites(payload.data as Array<{ id: string; site_name: string; site_code: string }>);
      setSitesError(null);
    } catch (error) {
      setSitesError(getAssetLoadIssue(error, language, zh ? '站点选项' : 'site options'));
    }
  }, [language, zh]);

  const buildAssetParams = useCallback((requestedPage: number, requestedPageSize: number) => {
    const params = new URLSearchParams({
      page: String(requestedPage),
      page_size: String(requestedPageSize),
    });
    if (search.trim()) params.set('q', search.trim());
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
  }, [search, typeFilter, statusFilter, vendorFilter, dcFilter, deptFilter, deviceCategoryFilter, lifecycleFilter, severityFilter, tagFilter]);

  const fetchAssets = useCallback(async ({ silent = false }: { silent?: boolean } = {}) => {
    const requestSequence = ++assetFetchSequenceRef.current;
    if (!silent) setLoading(true);
    setAssetError(null);
    try {
      const params = buildAssetParams(page, pageSize);
      const payload = await apiRequest<{ items?: unknown; total?: unknown }>(`/api/assets?${params}`);
      if (!Array.isArray(payload.items)) throw new Error('Invalid asset list response');
      if (requestSequence !== assetFetchSequenceRef.current) return;
      setAssets(payload.items as Asset[]);
      setTotal(Number(payload.total) || 0);
      setAssetsLastLoadedAt(new Date());
    } catch (error) {
      if (requestSequence === assetFetchSequenceRef.current) {
        setAssetError(getAssetLoadIssue(error, language, zh ? '资产列表' : 'asset list'));
      }
    } finally {
      if (!silent && requestSequence === assetFetchSequenceRef.current) setLoading(false);
    }
  }, [buildAssetParams, language, page, pageSize, zh]);

  useEffect(() => {
    importJobRefreshRef.current = () => Promise.all([fetchAssets({ silent: true }), fetchSummary()]);
  }, [fetchAssets, fetchSummary]);

  const stopImportJobPolling = useCallback(() => {
    importJobPollTokenRef.current += 1;
    if (importJobPollRef.current) clearTimeout(importJobPollRef.current);
    importJobPollRef.current = null;
    setImportJobProgress(null);
  }, []);

  const startImportJobPolling = useCallback((batchId: string) => {
    stopImportJobPolling();
    const token = importJobPollTokenRef.current;
    const startedAt = Date.now();
    let consecutiveErrors = 0;
    const isActive = () => token === importJobPollTokenRef.current;
    const finish = () => {
      importJobPollTokenRef.current += 1;
      if (importJobPollRef.current) clearTimeout(importJobPollRef.current);
      importJobPollRef.current = null;
      setImportJobProgress(null);
    };
    const refreshList = () => { void importJobRefreshRef.current().catch(() => undefined); };
    const schedule = () => {
      if (!isActive()) return;
      importJobPollRef.current = setTimeout(() => {
        importJobPollRef.current = null;
        void poll();
      }, IMPORT_JOB_POLL_INTERVAL_MS);
    };
    const poll = async () => {
      if (!isActive()) return;
      if (Date.now() - startedAt >= IMPORT_JOB_POLL_TIMEOUT_MS) {
        finish();
        setFeedbackMsg({
          type: 'info',
          text: zh
            ? '后台识别仍在进行，已停止自动跟踪，可稍后刷新资产列表查看结果'
            : 'Background identification is still running; automatic tracking stopped. Refresh the asset list later to view the results.',
        });
        return;
      }
      let job: AssetImportJob;
      try {
        job = await fetchAssetImportJob(batchId);
      } catch (error) {
        if (!isActive()) return;
        if (error instanceof ApiError && error.status === 404) {
          finish();
          refreshList();
          setFeedbackMsg({
            type: 'warning',
            text: zh
              ? '未找到后台识别任务，已停止跟踪并刷新资产列表'
              : 'The background identification job was not found; tracking stopped and the asset list was refreshed.',
          });
          return;
        }
        consecutiveErrors += 1;
        if (consecutiveErrors >= IMPORT_JOB_MAX_CONSECUTIVE_ERRORS) {
          finish();
          setFeedbackMsg({
            type: 'warning',
            text: zh
              ? '无法获取后台识别进度，已停止跟踪，可稍后刷新资产列表查看结果'
              : 'Unable to read background identification progress; tracking stopped. Refresh the asset list later to view the results.',
          });
          return;
        }
        schedule();
        return;
      }
      if (!isActive()) return;
      consecutiveErrors = 0;
      const summaryDetails = formatImportJobSummaryDetails(job.summary);
      if (job.status === 'completed') {
        finish();
        refreshList();
        setFeedbackMsg({
          type: job.failed > 0 ? 'warning' : 'success',
          text: zh
            ? `后台识别完成：成功 ${job.succeeded} 台，失败 ${job.failed} 台`
            : `Background identification completed: ${job.succeeded} succeeded, ${job.failed} failed`,
          details: summaryDetails.length > 0 ? summaryDetails : undefined,
        });
        return;
      }
      if (job.status === 'failed' || job.status === 'interrupted') {
        finish();
        refreshList();
        const details = [...(job.error ? [job.error] : []), ...summaryDetails].slice(0, 8);
        setFeedbackMsg({
          type: 'warning',
          text: zh
            ? `后台识别${job.status === 'interrupted' ? '已中断' : '失败'}：已处理 ${job.processed}/${job.total}，成功 ${job.succeeded} 台，失败 ${job.failed} 台`
            : `Background identification ${job.status === 'interrupted' ? 'was interrupted' : 'failed'}: ${job.processed}/${job.total} processed, ${job.succeeded} succeeded, ${job.failed} failed`,
          details: details.length > 0 ? details : undefined,
        });
        return;
      }
      setImportJobProgress({ batchId, status: job.status, processed: job.processed, total: job.total });
      schedule();
    };
    setImportJobProgress({ batchId, status: 'pending', processed: 0, total: 0 });
    schedule();
  }, [stopImportJobPolling, zh]);

  const exportAssetData = useCallback(async () => {
    const allAssets = await fetchAllAssetPages(async (requestedPage, requestedPageSize) => {
      const params = buildAssetParams(requestedPage, requestedPageSize);
      const response = await fetch(`/api/assets?${params}`, { headers: authHeaders() });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(payload.detail || payload.message || (zh ? '读取完整资产清单失败' : 'Failed to load the complete asset list'));
      }
      if (!Array.isArray(payload.items)) {
        throw new Error(zh ? '资产清单响应格式无效' : 'Invalid asset list response');
      }
      return { items: payload.items as Asset[], total: Number(payload.total) || 0 };
    });

    return buildAssetExportData(allAssets, ASSET_COLUMN_DEFS, zh ? 'zh' : 'en');
  }, [buildAssetParams, severityFilter, zh]);

  useEffect(() => { fetchSummary(); }, [fetchSummary]);
  useEffect(() => { fetchSites(); }, [fetchSites]);
  useEffect(() => { fetchAssets(); }, [fetchAssets]);
  useEffect(() => { setPage(1); }, [search, typeFilter, statusFilter, vendorFilter, dcFilter, deptFilter, deviceCategoryFilter, lifecycleFilter, tagFilter, pageSize, severityFilter]);

  useEffect(() => {
    if (!feedbackMsg) return;
    if (rotatingAssetId) return;
    if (importInProgress && feedbackMsg.type === 'info') return;
    if (batchSnmpSyncing && feedbackMsg.type === 'info') return;
    if ((feedbackMsg.type === 'warning' || feedbackMsg.type === 'error') && feedbackMsg.details?.length) return;
    const t = setTimeout(() => setFeedbackMsg(null), feedbackMsg.type === 'error' || feedbackMsg.type === 'warning' ? 10000 : 5000);
    return () => clearTimeout(t);
  }, [feedbackMsg, importInProgress, rotatingAssetId, batchSnmpSyncing]);

  const vendorList = useMemo(() => summary?.by_vendor ? Object.keys(summary.by_vendor).sort() : [], [summary]);
  const dcList = useMemo(
    () => sites
      .map(site => ({ value: site.id, label: site.site_name || site.site_code || site.id }))
      .sort((a, b) => a.label.localeCompare(b.label)),
    [sites],
  );
  const deptList   = useMemo(() => summary?.by_department ? Object.keys(summary.by_department).sort() : [], [summary]);

  const criticalCount  = summary?.by_severity?.critical ?? 0;
  const majorCount     = summary?.by_severity?.major ?? 0;
  const warningCount   = summary?.by_severity?.warning ?? 0;
  const healthyCount   = summary?.by_severity?.healthy ?? 0;
  const totalCount     = summary
    ? (summary.by_type?.network_device ?? 0) + (summary.by_type?.server ?? 0)
    : 0;

  const displayAssets = assets;
  const shouldVirtualizeAssets = displayAssets.length > 60;
  const assetRowVirtualizer = useVirtualizer({
    count: shouldVirtualizeAssets ? displayAssets.length : 0,
    getScrollElement: () => assetScrollContainerRef.current,
    estimateSize: () => 48,
    overscan: 12,
  });

  const hasFilters = Boolean(
    search.trim() ||
    typeFilter !== 'all' ||
    statusFilter !== 'all' ||
    tagFilter.length > 0 ||
    vendorFilter !== 'all' ||
    dcFilter !== 'all' ||
    deptFilter !== 'all' ||
    lifecycleFilter !== 'all' ||
    deviceCategoryFilter ||
    severityFilter !== 'all'
  );

  const advancedFilterCount = [
    vendorFilter !== 'all',
    dcFilter !== 'all',
    deptFilter !== 'all',
    lifecycleFilter !== 'all',
    Boolean(deviceCategoryFilter),
  ].filter(Boolean).length;

  const clearAllFilters = () => {
    setSearch('');
    setTypeFilter('all');
    setStatusFilter('all');
    setTagFilter([]);
    setVendorFilter('all');
    setDcFilter('all');
    setDeptFilter('all');
    setLifecycleFilter('all');
    setDeviceCategoryFilter('');
    setSeverityFilter('all');
  };

  const openAdd = () => {
    setEditingAsset(null);
    editFormBaselineRef.current = null;
    setForm({ ...EMPTY_FORM, snmp_collection_enabled: true });
    setModalError(null);
    setShowEnableSecret(false);
    setShowModal(true);
  };

  const openEdit = (a: Asset) => {
    setEditingAsset(a);
    setModalError(null);
    setShowEnableSecret(!!(a as any).enable_password_set || !!(a as any).enable_password);
    const editForm = {
      asset_type: a.asset_type, asset_tag: a.asset_tag, serial_number: a.serial_number,
      vendor: a.vendor, model: a.model, hostname: a.hostname, site_id: a.site_id || '',
      rack: a.rack, rack_unit: a.rack_unit,
      u_height: String(a.u_height ?? 1),
      planned_start_u: a.planned_start_u != null && a.planned_start_u !== undefined ? String(a.planned_start_u) : '',
      management_ip: a.management_ip,
      business_ip: a.business_ip, device_role: a.device_role,
      vlan: a.vlan || '', uplink_switch: a.uplink_switch || '', uplink_port: a.uplink_port || '',
      status: a.status, lifecycle_status: a.lifecycle_status || 'staging', asset_origin: a.asset_origin || 'legacy', takeover_exempt_reason: '',
      purchase_date: a.purchase_date, warranty_expiry: a.warranty_expiry,
      department: a.department, notes: a.notes,
      platform: normalizeImportedPlatform((a as any).platform || (a.asset_type === 'server' ? 'linux' : 'cisco_ios')),
      connection_method: (a as any).connection_method || 'ssh',
      ssh_algorithm_profile: a.ssh_algorithm_profile || 'auto',
      username: (a as any).username || '',
      password: '',
      normal_username: (a as any).normal_username || '',
      normal_password: '',
      admin_username: (a as any).admin_username || '',
      admin_password: '',
      enable_password: '',
      auth_model: 'dual',
      // Asset responses expose only a configured flag; never hydrate a secret
      // into an editable field, so an untouched save cannot echo it back.
      snmp_community: '',
      snmp_port: String((a as any).snmp_port || '161'),
      snmp_collection_enabled: (a as any).snmp_collection_enabled !== false,
      snmp_optical_power_mode: a.snmp_optical_power_mode || 'auto',
      snmp_credential_id: (a as any).snmp_credential_id || '',
      snmp_community_set: Boolean((a as any).snmp_community_set),
      management_port: String(a.management_port ?? '22'),
      winrm_enabled: Boolean(a.winrm_enabled),
      winrm_port: String(a.winrm_port ?? 5986),
      winrm_auth_mode: a.winrm_auth_mode || 'ntlm',
      winrm_tls_mode: a.winrm_tls_mode || 'pin_fingerprint',
      winrm_cert_fingerprint: a.winrm_cert_fingerprint || '',
      device_category: a.device_category || '',
      function: a.function || '',
      zone: a.zone || 'Unknown',
      power_watts: a.power_watts != null ? String(a.power_watts) : '',
      credential_id: (a as any).credential_id || '',
      admin_credential_id: (a as any).admin_credential_id || '',
      tag_ids: (a.tags || []).filter(tag => tag.category !== 'system_auto').map(tag => tag.id),
      web_profiles: (a.web_profiles || []).map(profile => ({
        ...profile,
        port: String(profile.port),
        normal_password: '',
        admin_password: '',
      })),
    };
    editFormBaselineRef.current = {
      ...editForm,
      tag_ids: [...editForm.tag_ids],
      web_profiles: editForm.web_profiles.map((profile: any) => ({ ...profile })),
    };
    setForm(editForm);
    setShowModal(true);
  };

  const startRotationPoll = useCallback((assetId: string) => {
    if (rotationPollRef.current) clearInterval(rotationPollRef.current);
    setRotatingAssetId(assetId);
    setFeedbackMsg({ type: 'info', text: zh ? '⏳ 口令上收中，上收成功后将自动投产...' : '⏳ Taking over credentials. Production status will be applied after success...' });
    let attempts = 0;
    rotationPollRef.current = setInterval(async () => {
      attempts++;
      try {
        const r = await fetch(`/api/assets/${assetId}/rotation-status`, { headers: authHeaders() });
        if (!r.ok) return;
        const d = await r.json();
        if (d.rotation_status === 'completed') {
          clearInterval(rotationPollRef.current);
          rotationPollRef.current = undefined;
          setRotatingAssetId(null);
          setFeedbackMsg({ type: 'success', text: zh ? '✅ 已投产，默认口令已自动修改上收。' : '✅ Marked as production. Password auto-rotated.' });
          fetchAssets();
        } else if (d.rotation_status === 'failed') {
          clearInterval(rotationPollRef.current);
          rotationPollRef.current = undefined;
          setRotatingAssetId(null);
          setFeedbackMsg({ type: 'warning', text: zh ? '⚠️ 口令自动轮换失败，投产已回滚。' : '⚠️ Auto-rotation failed, production reverted.' });
          fetchAssets();
        } else if (attempts >= 60) {
          clearInterval(rotationPollRef.current);
          rotationPollRef.current = undefined;
          setRotatingAssetId(null);
          setFeedbackMsg({ type: 'warning', text: zh ? '口令上收超时，请稍后到凭据管理页面确认。' : 'Rotation timed out. Please check credentials page later.' });
        }
      } catch { /* ignore network blips */ }
    }, 2000);
  }, [zh, fetchAssets]);

  const doSave = async (overrides: Record<string, unknown> = {}) => {
    if (saveInFlightRef.current) return;
    saveInFlightRef.current = true;
    setSaving(true);
    setModalError(null);
    try {
      const url = editingAsset ? `/api/assets/${editingAsset.id}` : '/api/assets';
      const plannedRaw = String(form.planned_start_u ?? '').trim();
      let planned_start_u: number | null = null;
      if (plannedRaw) {
        const n = parseInt(plannedRaw, 10);
        if (!Number.isNaN(n) && n >= 1 && n <= 60) planned_start_u = n;
      }
      // Guard: a server must never carry a network-device platform (e.g. stale
      // cisco_ios). If the stored value isn't a valid server platform, coerce
      // it to a sane Linux default so we don't persist an inconsistent platform.
      let normalizedPlatform = normalizeImportedPlatform(form.platform);
      if (form.asset_type === 'server') {
        const serverValues = SERVER_PLATFORMS.map(p => p.value);
        if (!serverValues.includes(normalizedPlatform)) {
          normalizedPlatform = 'linux';
        }
      } else if (form.asset_type === 'network_device') {
        const vendorPlatforms = VENDOR_PLATFORMS[normalizeImportedVendor(String(form.vendor || ''))] || [];
        if (vendorPlatforms.length > 0 && !vendorPlatforms.some(p => p.value === normalizedPlatform)) {
          normalizedPlatform = vendorPlatforms[0].value;
        }
      }
      const requestedSshProfile = String(overrides.ssh_algorithm_profile ?? form.ssh_algorithm_profile ?? 'auto');
      const normalizedSshProfile = SSH_ALGORITHM_PROFILE_VALUES.includes(requestedSshProfile as typeof SSH_ALGORITHM_PROFILE_VALUES[number])
        ? requestedSshProfile
        : 'auto';
      const payload = {
        ...form,
        ...overrides,
        platform: normalizedPlatform,
        ssh_algorithm_profile: normalizedSshProfile,
        u_height: Math.max(1, Math.min(60, parseInt(String(form.u_height), 10) || 1)),
        planned_start_u,
        power_watts: parseInt(String(form.power_watts), 10) || 0,
        winrm_port: parseInt(String(form.winrm_port), 10) || 5986,
        enable_password: isCiscoNetworkPlatform(form.asset_type, normalizedPlatform)
          ? (form.enable_password || '').trim()
          : '',
        web_profiles: (form.web_profiles || []).map((profile: any) => ({
          ...(profile.id ? { id: profile.id } : {}),
          profile_name: String(profile.profile_name || '').trim() || (form.asset_type === 'server' ? 'BMC' : 'Web管理'),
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
        })),
      };
      const requestPayload: Record<string, unknown> = { ...payload };
      const baseline = editingAsset ? editFormBaselineRef.current : null;
      if (baseline) {
        const sameFormValue = (field: string, value: unknown, original: unknown) => {
          if (field === 'power_watts') return Number(value || 0) === Number(original || 0);
          if ((value == null || value === '') && (original == null || original === '')) return true;
          return String(value) === String(original);
        };
        const normalizeProfiles = (profiles: any[]) => (profiles || []).map(profile => ({
          id: String(profile.id || ''),
          profile_name: String(profile.profile_name || '').trim(),
          scheme: profile.scheme === 'http' ? 'http' : 'https',
          port: String(parseInt(String(profile.port), 10) || (profile.scheme === 'http' ? 80 : 443)),
          path: String(profile.path || '/').trim() || '/',
          enabled: profile.enabled !== false,
          credential_mode: profile.credential_mode === 'independent' ? 'independent' : 'inherit_asset',
          normal_username: String(profile.normal_username || '').trim(),
          normal_password: String(profile.normal_password || ''),
          admin_username: String(profile.admin_username || '').trim(),
          admin_password: String(profile.admin_password || ''),
          credential_id: String(profile.credential_id || '').trim(),
          admin_credential_id: String(profile.admin_credential_id || '').trim(),
        }));
        const currentTagIds = (form.tag_ids || []).map(String).sort();
        const originalTagIds = (baseline.tag_ids || []).map(String).sort();
        if (JSON.stringify(currentTagIds) === JSON.stringify(originalTagIds)) {
          delete requestPayload.tag_ids;
        }
        if (JSON.stringify(normalizeProfiles(form.web_profiles || [])) === JSON.stringify(normalizeProfiles(baseline.web_profiles || []))) {
          delete requestPayload.web_profiles;
        }
        const overrideFields = new Set(Object.keys(overrides));
        for (const [field, value] of Object.entries(payload)) {
          if (field === 'tag_ids' || field === 'web_profiles' || overrideFields.has(field)) continue;
          if (field in baseline && sameFormValue(field, value, baseline[field])) {
            delete requestPayload[field];
          }
        }
      }
      const data = await apiRequest<any>(url, {
        method: editingAsset ? 'PUT' : 'POST',
        body: JSON.stringify(requestPayload),
      });
      setShowModal(false);
      setShowProductionConfirm(false);
      void fetchAssets({ silent: true });
      const summaryFields = ['asset_type', 'status', 'lifecycle_status', 'vendor', 'platform', 'site_id', 'department'] as const;
      const summaryChanged = !editingAsset || summaryFields.some(field =>
        String((payload as Record<string, unknown>)[field] ?? '') !== String((editingAsset as unknown as Record<string, unknown>)[field] ?? '')
      );
      if (summaryChanged) void fetchSummary();
      if (data?.rotation_pending && editingAsset) {
        startRotationPoll(editingAsset.id);
      } else if (data?.legacy_exempt) {
        setFeedbackMsg({ type: 'success', text: zh ? '存量设备已免上收投产，可使用普通账号执行只读任务。' : 'Legacy device marked as production without takeover; read-only tasks remain available.' });
      } else if (data?.password_rotated) {
        setFeedbackMsg({ type: 'success', text: zh ? '已投产，默认口令已自动修改上收。' : 'Marked as production. Default password has been auto-rotated.' });
      } else if (data?.lifecycle_reverted && data?.rotation_detail) {
        setFeedbackMsg({ type: 'warning', text: zh ? `口令自动轮换失败，投产已回滚: ${data.rotation_detail}` : `Auto-rotation failed, production transition reverted: ${data.rotation_detail}` });
        void fetchAssets({ silent: true });
      } else if (data?.rotation_detail) {
        setFeedbackMsg({ type: 'warning', text: zh ? `已投产，但口令自动轮换失败: ${data.rotation_detail}` : `Marked as production, but auto-rotation failed: ${data.rotation_detail}` });
      }
    } catch (error) {
      setShowProductionConfirm(false);
      setModalError(getAssetSaveErrorMessage(error, language, [
        String(form.password || ''),
        String(form.normal_password || ''),
        String(form.admin_password || ''),
        String(form.enable_password || ''),
        String(form.snmp_community || ''),
        ...(Array.isArray(form.web_profiles) ? form.web_profiles.flatMap((profile: any) => [String(profile.normal_password || ''), String(profile.admin_password || '')]) : []),
      ]));
    } finally {
      saveInFlightRef.current = false;
      setSaving(false);
    }
  };

  const handleSave = async () => {
    const missingFields = getMissingAssetRequiredFields(form);
    if (!editingAsset && missingFields.length > 0) {
      const labels = missingFields.map(field => assetRequiredFieldLabel(field, language)).join(zh ? '、' : ', ');
      setModalError(zh ? `请填写必填项：${labels}` : `Required fields: ${labels}`);
      return;
    }
    const mgmtIp = String(form.management_ip || '').trim();
    const isProductionEdit = Boolean(editingAsset)
      && String(editingAsset?.lifecycle_status || '').trim().toLowerCase() === 'production';
    if ((!editingAsset || isProductionEdit) && mgmtIp && !isValidIpAddress(mgmtIp)) {
      setModalError(zh ? `管理IP "${mgmtIp}" 格式不正确，请输入有效的 IPv4 或 IPv6 地址` : `Management IP "${mgmtIp}" is not a valid IP address`);
      return;
    }
    const bizIp = String(form.business_ip || '').trim();
    if (bizIp && !isValidIpAddress(bizIp)) {
      setModalError(zh ? `业务IP "${bizIp}" 格式不正确，请输入有效的 IPv4 或 IPv6 地址` : `Business IP "${bizIp}" is not a valid IP address`);
      return;
    }
    const oldLifecycle = editingAsset ? (editingAsset.lifecycle_status || 'staging') : 'staging';
    if (editingAsset && form.lifecycle_status === 'production' && oldLifecycle !== 'production') {
      const onboardingStatus = String(editingAsset.onboarding_status || 'pending_credentials').trim().toLowerCase();
      if (!['verified', 'active'].includes(onboardingStatus)) {
        setModalError(null);
        setShowProductionConfirm(true);
        return;
      }
      setShowProductionConfirm(true);
      return;
    }
    await doSave();
  };

  const openCopy = (a: Asset) => {
    setEditingAsset(null);
    editFormBaselineRef.current = null;
    const copyTag = a.asset_tag ? `${a.asset_tag}-${Date.now().toString(36).slice(-4)}` : '';
    setForm({
      asset_type: a.asset_type, asset_tag: copyTag, serial_number: '',
      vendor: a.vendor, model: a.model, hostname: '', site_id: a.site_id || '',
      rack: a.rack, rack_unit: '', u_height: String(a.u_height ?? 1), planned_start_u: a.planned_start_u != null ? String(a.planned_start_u) : '', management_ip: '',
      business_ip: '', device_role: a.device_role,
      vlan: a.vlan || '', uplink_switch: a.uplink_switch || '', uplink_port: a.uplink_port || '',
      status: a.status, lifecycle_status: 'staging', asset_origin: 'new', takeover_exempt_reason: '',
      purchase_date: a.purchase_date, warranty_expiry: a.warranty_expiry,
      department: a.department, notes: a.notes,
      platform: a.platform || (a.asset_type === 'server' ? 'linux' : 'cisco_ios'),
      connection_method: a.connection_method || 'ssh',
      ssh_algorithm_profile: 'auto',
      username: a.username || '',
      password: '',
      normal_username: (a as any).normal_username || '',
      normal_password: '',
      admin_username: (a as any).admin_username || '',
      admin_password: '',
      enable_password: '',
      auth_model: 'dual',
      snmp_community: a.snmp_community || '',
      snmp_port: String(a.snmp_port || '161'),
      snmp_collection_enabled: (a as any).snmp_collection_enabled !== false,
      snmp_optical_power_mode: a.snmp_optical_power_mode || 'auto',
      snmp_credential_id: (a as any).snmp_credential_id || '',
      snmp_community_set: Boolean((a as any).snmp_community_set),
      management_port: String(a.management_port ?? '22'),
      winrm_enabled: Boolean(a.winrm_enabled),
      winrm_port: String(a.winrm_port ?? 5986),
      winrm_auth_mode: a.winrm_auth_mode || 'ntlm',
      winrm_tls_mode: a.winrm_tls_mode || 'pin_fingerprint',
      winrm_cert_fingerprint: a.winrm_cert_fingerprint || '',
      device_category: a.device_category || '',
      function: a.function || '',
      zone: a.zone || 'Unknown',
      power_watts: a.power_watts != null ? String(a.power_watts) : '',
      credential_id: (a as any).credential_id || '',
      admin_credential_id: (a as any).admin_credential_id || '',
      tag_ids: (a.tags || []).filter(tag => tag.category !== 'system_auto').map(tag => tag.id),
      web_profiles: (a.web_profiles || []).map(profile => ({
        profile_name: profile.profile_name,
        scheme: profile.scheme,
        port: String(profile.port),
        path: profile.path,
        enabled: profile.enabled,
        credential_mode: profile.credential_mode || 'inherit_asset',
        normal_username: profile.normal_username || '',
        normal_password: '',
        admin_username: profile.admin_username || '',
        admin_password: '',
        credential_id: profile.credential_id || '',
        admin_credential_id: profile.admin_credential_id || '',
      })),
    });
    setModalError(null);
    setShowModal(true);
  };

  const handleDelete = async () => {
    if (!deleteTarget) return;
    setDeleteError(null);
    try {
      await apiRequest(`/api/assets/${deleteTarget.id}`, { method: 'DELETE' });
      setDeleteTarget(null);
      fetchAssets();
      fetchSummary();
      if (drawerAsset?.id === deleteTarget.id) setDrawerAsset(null);
    } catch (error) {
      setDeleteError(error instanceof Error ? error.message : (zh ? '删除资产失败' : 'Failed to delete asset'));
    }
  };

  const toggle    = (id: string) => setSelectedIds(p => { const n = new Set(p); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const toggleAll = () => setSelectedIds(p => p.size === displayAssets.length ? new Set() : new Set(displayAssets.map(a => a.id)));
  const clearSel  = () => setSelectedIds(new Set());

  const handleBatchSnmpSync = async () => {
    if (selectedIds.size === 0 || batchSnmpSyncing || batchDeleting) return;
    const assetIds = Array.from(selectedIds);
    setBatchSnmpSyncing(true);
    setBatchSnmpSyncResults([]);
    setFeedbackMsg({
      type: 'info',
      text: zh
        ? `正在重新同步 ${assetIds.length} 台设备的主机名和型号…`
        : `Retrying hostname and model sync for ${assetIds.length} device(s)…`,
      description: zh ? '型号查询会逐台进行；设备较多时请等待结果完成。' : 'Model queries run one device at a time; larger selections may take longer.',
    });

    try {
      const response = await fetch('/api/assets/batch-snmp-sync', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({ asset_ids: assetIds }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = typeof payload?.detail === 'string'
          ? payload.detail
          : typeof payload?.detail?.message === 'string'
            ? payload.detail.message
            : payload?.message;
        throw new Error(detail || (zh ? '手动同步请求失败，请稍后重试。' : 'Manual sync failed. Please retry shortly.'));
      }

      const results = Array.isArray(payload?.results)
        ? payload.results as BatchSnmpSyncResult[]
        : [];
      setBatchSnmpSyncResults(results);
      const resultsByAssetId = new Map(results.map(item => [item.asset_id, item]));
      setSelectedIds(new Set(assetIds.filter(assetId => resultsByAssetId.get(assetId)?.status !== 'synced')));

      const countFor = (status: BatchSnmpSyncResult['status']) => results.filter(item => item.status === status).length;
      const synced = Number.isFinite(Number(payload?.synced)) ? Number(payload.synced) : countFor('synced');
      const partial = Number.isFinite(Number(payload?.partial)) ? Number(payload.partial) : countFor('partial');
      const failed = Number.isFinite(Number(payload?.failed)) ? Number(payload.failed) : countFor('failed');
      const skipped = Number.isFinite(Number(payload?.skipped)) ? Number(payload.skipped) : countFor('skipped');
      const hasIncomplete = partial > 0 || failed > 0 || skipped > 0;
      setFeedbackMsg({
        type: hasIncomplete ? 'warning' : 'success',
        text: zh
          ? `同步完成：成功 ${synced} 台，部分完成 ${partial} 台，失败 ${failed} 台，跳过 ${skipped} 台。`
          : `Sync complete: ${synced} synced, ${partial} partial, ${failed} failed, ${skipped} skipped.`,
        description: hasIncomplete
          ? (zh ? '未完成的设备仍保持勾选，可检查原因后再次重试。' : 'Incomplete devices remain selected so you can review and retry them.')
          : undefined,
      });
      await Promise.all([fetchAssets({ silent: true }), fetchSummary()]);
    } catch (error) {
      setFeedbackMsg({
        type: 'error',
        text: error instanceof Error
          ? error.message
          : (zh ? '手动同步失败，请检查网络后重试。' : 'Manual sync failed. Check the connection and retry.'),
      });
      await fetchAssets({ silent: true });
    } finally {
      setBatchSnmpSyncing(false);
    }
  };

  const handleBatchDelete = async () => {
    if (selectedIds.size === 0 || batchDeleting || batchSnmpSyncing) return;
    if (!confirm(zh ? '确定删除选中的资产吗？' : 'Delete selected assets?')) return;
    const assetIds = Array.from(selectedIds);
    setBatchDeleting(true);
    setFeedbackMsg({
      type: 'info',
      text: zh ? `正在删除 ${assetIds.length} 台资产…` : `Deleting ${assetIds.length} asset(s)…`,
    });
    try {
      const response = await fetch('/api/assets/batch-delete', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({ asset_ids: assetIds }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(result?.detail || result?.message || (zh ? '批量删除失败' : 'Batch delete failed'));
      }

      const failedItems = Array.isArray(result.failed_items) ? result.failed_items as Array<{ asset_id?: string; message?: string }> : [];
      const failedCount = Number(result.failed ?? failedItems.length) || 0;
      const deletedCount = Number(result.deleted) || 0;
      const details = failedItems.slice(0, 8).map(item =>
        `${item.asset_id || ''}${item.asset_id && item.message ? '：' : ''}${item.message || (zh ? '删除失败' : 'Delete failed')}`,
      );
      setFeedbackMsg({
        type: failedCount > 0 ? 'warning' : 'success',
        text: zh
          ? `删除完成：成功 ${deletedCount} 台，失败 ${failedCount} 台`
          : `Delete complete: ${deletedCount} deleted, ${failedCount} failed`,
        details: details.length > 0 ? details : undefined,
      });
      setSelectedIds(new Set(failedItems.map(item => item.asset_id).filter((id): id is string => Boolean(id))));
      if (drawerAsset && assetIds.includes(drawerAsset.id) && !failedItems.some(item => item.asset_id === drawerAsset.id)) {
        setDrawerAsset(null);
      }
      await Promise.all([fetchAssets({ silent: true }), fetchSummary()]);
    } catch (error) {
      setFeedbackMsg({
        type: 'error',
        text: error instanceof Error ? error.message : (zh ? '批量删除失败' : 'Batch delete failed'),
      });
      await fetchAssets({ silent: true });
    } finally {
      setBatchDeleting(false);
    }
  };

  const handleBatchTakeover = async () => {
    if (selectedIds.size === 0 || batchSnmpSyncing) return;

    setLoading(true);
    try {
      const r = await fetch('/api/assets/takeover/batch', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({ asset_ids: Array.from(selectedIds) })
      });
      if (r.ok) {
        const data = await r.json();
        const results = Array.isArray(data.results) ? data.results as BatchTakeoverResult[] : [];
        setBatchTakeoverResults(results.map(item => item.status === 'triggered' ? { ...item, status: 'running' } : item));

        const blocked = results.filter(item => item.status === 'blocked_credential');
        const triggered = results.filter(item => item.status === 'triggered');
        const failedToStart = results.filter(item => item.status === 'error');
        // The result panel is the persistent status surface. Avoid stacking a
        // large fixed warning toast on top of it, especially when many devices
        // are blocked by the same shared credential.
        setFeedbackMsg(null);

        if (batchTakeoverPollRef.current) clearInterval(batchTakeoverPollRef.current);
        if (triggered.length) {
          const startedAt = Date.now();
          batchTakeoverPollRef.current = setInterval(async () => {
            const snapshots = await Promise.all(triggered.map(async item => {
              try {
                const response = await fetch(`/api/assets/${encodeURIComponent(item.id)}/rotation-status`, { headers: authHeaders() });
                const statusData = await response.json().catch(() => ({}));
                const rotationStatus = String(statusData.rotation_status || '').toLowerCase();
                if (rotationStatus === 'completed') return { ...item, status: 'completed', message: zh ? '口令上收成功，设备已投产' : 'Takeover completed; device is in production', rotation_status: rotationStatus };
                if (rotationStatus === 'failed') return { ...item, status: 'failed', message: statusData.takeover_error || (zh ? '口令上收失败，已回滚' : 'Takeover failed and was rolled back'), rotation_status: rotationStatus };
                return { ...item, status: 'running', message: zh ? '后台处理中...' : 'Processing in background...', rotation_status: rotationStatus };
              } catch {
                return { ...item, status: 'running', message: zh ? '正在等待设备返回结果...' : 'Waiting for device result...' };
              }
            }));
            setBatchTakeoverResults(previous => {
              const snapshotById = new Map(snapshots.map(item => [item.id, item]));
              return previous.map(item => snapshotById.get(item.id) || item);
            });
            const done = snapshots.every(item => item.status === 'completed' || item.status === 'failed');
            if (done || Date.now() - startedAt > 120000) {
              clearInterval(batchTakeoverPollRef.current);
              batchTakeoverPollRef.current = undefined;
              if (!done) {
                setBatchTakeoverResults(previous => previous.map(item => item.status === 'running'
                  ? { ...item, status: 'timeout', message: zh ? '等待超时，请查看后端日志和设备状态' : 'Polling timed out; check backend logs and device status' }
                  : item));
              }
              fetchAssets();
            }
          }, 2000);
        }
        clearSel();
        fetchAssets();
      } else {
        const data = await r.json().catch(() => ({}));
        setFeedbackMsg({ type: 'error', text: data?.detail || (zh ? '批量上收请求失败' : 'Batch takeover request failed') });
      }
    } catch (e) {
      setFeedbackMsg({ type: 'error', text: zh ? '批量操作失败' : 'Batch operation failed' });
    }
    setLoading(false);
  };

  const requestBatchTakeover = () => {
    if (selectedIds.size > 0) setShowBatchTakeoverConfirm(true);
  };

  const batchTakeoverDisplayResults = useMemo(() => {
    const rows: BatchTakeoverResult[] = [];
    const blockedGroups = new Map<string, BatchTakeoverResult>();
    batchTakeoverResults.forEach(result => {
      if (result.status !== 'blocked_credential') {
        rows.push(result);
        return;
      }
      const key = result.credential_name || 'bound-credential';
      const existing = blockedGroups.get(key);
      if (existing) {
        existing.device_count = (existing.device_count || 1) + 1;
        existing.device_names = [...(existing.device_names || []), result.hostname || result.id];
      } else {
        blockedGroups.set(key, { ...result, id: `blocked:${key}`, device_count: 1, device_names: [result.hostname || result.id] });
      }
    });
    return [...rows, ...blockedGroups.values()];
  }, [batchTakeoverResults]);

  const requestTerminalAccess = async () => {
    if (!terminalTarget) return;
    setTerminalRequesting(true);
    try {
      const requester = localStorage.getItem('netops_user') || 'unknown';
      const r = await fetch('/api/pam/access-request', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({
          asset_id: terminalTarget.id,
          access_level: terminalAccessLevel,
          reason: terminalReason.trim() || (terminalAccessLevel === 'normal' ? 'Direct access' : ''),
          requester_username: requester,
          ticket_id: approvalData.ticket,
          mfa_code: approvalData.mfa
        }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        setFeedbackMsg({ type: 'error', text: (data?.detail || (zh ? '申请失败' : 'Request failed')) as string });
        return;
      }

      if (data.status === 'approved' || (terminalAccessLevel === 'admin' && isApproved)) {
        if (terminalAccessLevel === 'admin' && data.status !== 'approved') {
           await fetch(`/api/pam/access-requests/${data.request_id}/approve`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reviewer_username: 'system', comment: `MFA Verified: ${approvalData.ticket}`, ttl_minutes: 60 }),
          });
        }

        const sr = await fetch('/api/pam/terminal-session', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ request_id: data.request_id }),
        });
        const sd = await sr.json().catch(() => ({}));
        if (sr.ok && sd?.session_token) {
          const connHint = `${sd.connect?.username || '-'}@${sd.connect?.host || '-'}:${sd.connect?.port || 22}`;
          setTerminalLines('');
          setTerminalInput('');
          setTerminalSession({
            token: sd.session_token,
            title: connHint,
            accessLevel: terminalAccessLevel,
            device: {
              hostname: terminalTarget.hostname,
              ip_address: terminalTarget.management_ip,
              management_port: Number(terminalTarget.management_port || 22) || 22,
            },
          });
          setTerminalTarget(null);
          setTerminalReason('');
          setApprovalData({ ticket: '', reason: '', mfa: '' });
          setIsApproved(false);
        } else {
          setFeedbackMsg({ type: 'error', text: (sd?.detail || (zh ? '终端会话创建失败' : 'Failed to create terminal session')) as string });
        }
      } else {
        setFeedbackMsg({
          type: 'info',
          text: zh ? `已提交申请，单号 ${data.request_id}，等待审批。` : `Request ${data.request_id} submitted, waiting for approval.`,
        });
        setTerminalTarget(null);
      }
    } catch (e) {
      setFeedbackMsg({ type: 'error', text: zh ? '网络异常' : 'Network error' });
    } finally {
      setTerminalRequesting(false);
    }
  };

  const sendTerminalInput = () => {
    const text = terminalInput;
    if (!text.trim()) return;
    const ws = terminalWsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      setFeedbackMsg({ type: 'warning', text: zh ? '终端连接未就绪' : 'Terminal not ready' });
      return;
    }
    ws.send(`${text}\n`);
    setTerminalInput('');
  };

  const doImport = async (payload: any[]) => {
    // Keep failures visible above the validation dialog and page content.
    setShowValidationModal(false);
    if (importInProgressRef.current) return;
    // A new import supersedes any background job still being tracked.
    stopImportJobPolling();
    snmpEnrichmentRefreshActiveRef.current = false;
    if (snmpEnrichmentRefreshRef.current) clearTimeout(snmpEnrichmentRefreshRef.current);
    snmpEnrichmentRefreshRef.current = null;
    importInProgressRef.current = true;
    setImportInProgress(true);
    setFeedbackMsg({
      type: 'info',
      text: zh ? `正在导入 ${payload.length} 行` : `Importing ${payload.length} row(s)`,
      description: zh
        ? '已完成的资产会自动显示在列表中'
        : 'Completed assets will appear in the list automatically.',
    });
    let shouldRefreshAfterSnmpEnrichment = false;
    let pendingSnmpEnrichmentCount = 0;
    let importJobBatchId: string | null = null;
    const scheduleImportListRefresh = () => {
      if (!importInProgressRef.current) return;
      importPollRef.current = setTimeout(() => {
        importPollRef.current = null;
        if (!importInProgressRef.current) return;
        void fetchAssets({ silent: true }).finally(scheduleImportListRefresh);
      }, 1200);
    };
    scheduleImportListRefresh();
    try {
      const { formatAssetImportError, getMissingSnmpCredentialRows } = await import('./importUtils');
      const r = await fetch('/api/assets/import?detailed=true', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify(payload),
      });
      if (!r.ok) {
        const error = await r.json().catch(() => null);
        const formatted = formatAssetImportError(error?.detail, language);
        setFeedbackMsg({ type: 'error', ...formatted });
        return;
      }

      const res = await r.json();
      const skippedItems = Array.isArray(res.skipped_items) ? res.skipped_items as AssetImportSkippedItem[] : [];
      const failedItems = Array.isArray(res.failed_items) ? res.failed_items as Array<Record<string, unknown>> : [];
      const skippedDetails = skippedItems.slice(0, 8).map((item) => {
        const identity = [item.asset_tag, item.hostname].filter(Boolean).join(' / ') || 'Unknown row';
        if (item.reason === 'duplicate_asset_tag') {
          const existing = item.existing_hostname ? `（现有设备：${item.existing_hostname}）` : '';
          return zh
            ? `${identity}：资产编号已存在${existing}`
            : `${identity}: asset tag already exists${item.existing_hostname ? ` (existing device: ${item.existing_hostname})` : ''}`;
        }
        if (item.reason === 'duplicate_identity') {
          const fields = (item.duplicate_labels || []).map((label, index) =>
            `${label}「${item.duplicate_values?.[index] || ''}」`,
          ).join('、');
          const existing = item.existing_hostname ? `（现有设备：${item.existing_hostname}）` : '';
          return zh
            ? `${identity}：${fields || '主机名/资产编号/序列号/管理IP'}已存在${existing}`
            : `${identity}: ${fields || 'hostname/asset tag/serial number/management IP'} already exists${item.existing_hostname ? ` (existing device: ${item.existing_hostname})` : ''}`;
        }
        return zh ? `${identity}：导入规则跳过` : `${identity}: skipped by import rule`;
      });
      if (res.skipped > skippedDetails.length) {
        skippedDetails.push(zh
          ? `另有 ${res.skipped - skippedDetails.length} 条跳过记录未展开`
          : `${res.skipped - skippedDetails.length} more skipped rows are not shown`);
      }
      const skippedCount = Number(res.skipped || 0);
      const failedCount = Number(res.failed ?? failedItems.length ?? 0);
      const failedDetails = failedItems.slice(0, 8).map((item) => {
        const identity = [item.asset_tag, item.hostname].filter(Boolean).join(' / ');
        const row = Number(item.row || 0);
        const formatted = formatAssetImportError({ code: item.code, message: item.message }, language);
        const reason = [formatted.text, ...(formatted.details || [])].join(' ');
        return zh
          ? `第 ${row || '?'} 行${identity ? `（${identity}）` : ''}：${reason}`
          : `Row ${row || '?'}${identity ? ` (${identity})` : ''}: ${reason}`;
      });
      const resultRows = Array.isArray(res.results) ? res.results as Array<Record<string, unknown>> : undefined;
      const platformBindingResults: Array<{
        row: number;
        platform_binding_status: string;
        platform_profile_name?: unknown;
        platform_profile_id?: unknown;
        platform_binding_message?: unknown;
      }> = (resultRows || []).flatMap((item) => {
        const identity = item.snmp_identification;
        if (!identity || typeof identity !== 'object') return [];
        const binding = identity as Record<string, unknown>;
        const status = String(binding.platform_binding_status || '').trim().toLowerCase();
        if (!['auto_bound', 'suggested', 'unbound', 'skipped'].includes(status)) return [];
        return [{
          row: Number(item.row || 0),
          platform_binding_status: status,
          platform_profile_name: binding.platform_profile_name,
          platform_profile_id: binding.platform_profile_id,
          platform_binding_message: binding.platform_binding_message,
        }];
      });
      const platformBindingDetails = platformBindingResults.slice(0, 8).map((item) => {
        const row = item.row || '?';
        const profile = String(item.platform_profile_name || item.platform_profile_id || '').trim();
        const message = String(item.platform_binding_message || '').trim();
        const detail = message ? `：${message}` : '';
        if (item.platform_binding_status === 'auto_bound') {
          return zh
            ? `第 ${row} 行：已通过 SNMP 自动绑定平台${profile ? `「${profile}」` : ''}`
            : `Row ${row}: platform automatically bound from SNMP${profile ? ` (${profile})` : ''}`;
        }
        if (item.platform_binding_status === 'suggested') {
          return zh
            ? `第 ${row} 行：已找到平台候选${profile ? `「${profile}」` : ''}，需要人工确认${detail}`
            : `Row ${row}: platform candidate${profile ? ` (${profile})` : ''} needs manual confirmation${detail}`;
        }
        if (item.platform_binding_status === 'unbound') {
          return zh
          ? `第 ${row} 行：未自动绑定平台${detail || '：请在网络设备页手动绑定'}`
            : `Row ${row}: platform was not auto-bound${detail || '; bind it from Network Devices'}`;
        }
        return zh
          ? `第 ${row} 行：跳过自动平台绑定${detail}`
          : `Row ${row}: automatic platform binding was skipped${detail}`;
      });
      const platformBindingNeedsAction = platformBindingResults.some((item) => (
        item.platform_binding_status === 'suggested' || item.platform_binding_status === 'unbound'
      ));
      const serialSyncRows = (resultRows || []).flatMap((item) => {
        const identity = item.snmp_identification;
        if (!identity || typeof identity !== 'object') return [];
        const serialSync = (identity as Record<string, unknown>).serial_sync;
        if (!serialSync || typeof serialSync !== 'object') return [];
        const details = serialSync as Record<string, unknown>;
        return [{
          row: Number(item.row || 0),
          hostname: String(item.hostname || item.asset_tag || ''),
          status: String(details.status || ''),
          message: String(details.message || ''),
        }];
      });
      const serialRefreshRows = serialSyncRows.filter(item => item.status === 'pending');
      const snmpSummary = res.snmp_identification && typeof res.snmp_identification === 'object'
        ? res.snmp_identification as Record<string, unknown>
        : {};
      pendingSnmpEnrichmentCount = Math.max(serialRefreshRows.length, Number(snmpSummary.pending || 0));
      shouldRefreshAfterSnmpEnrichment = pendingSnmpEnrichmentCount > 0;
      const serialRefreshDetails = serialRefreshRows.slice(0, 8).map((item) => zh
        ? `第 ${item.row || '?'} 行${item.hostname ? `（${item.hostname}）` : ''}：正在使用已登记的 SNMP 配置重新采集整机 SN`
        : `Row ${item.row || '?'}${item.hostname ? ` (${item.hostname})` : ''}: refreshing chassis serials with the asset's saved SNMP profile`);
      const serialSyncSkippedDetails = serialSyncRows
        .filter(item => item.status === 'skipped' && item.message)
        .slice(0, 8)
        .map((item) => zh
          ? `第 ${item.row || '?'} 行${item.hostname ? `（${item.hostname}）` : ''}：${item.message}`
          : `Row ${item.row || '?'}${item.hostname ? ` (${item.hostname})` : ''}: ${item.message}`);
      const createdRows = resultRows
        ? new Set(resultRows.filter(item => item.status === 'created').map(item => Number(item.row)))
        : undefined;
      const missingSnmpRows = Number(res.created) > 0 ? getMissingSnmpCredentialRows(payload, createdRows) : [];
      const missingSnmpDetails = missingSnmpRows.map(item => zh
        ? `第 ${item.row} 条（${item.identity}）：未填写 SNMP 社区名或 SNMPv2/v3 Profile，主机名和型号无法自动同步。请补充其中一项；SSH 登录凭据不能代替 SNMP 凭据。`
        : `Item ${item.row} (${item.identity}): no SNMP Community or SNMPv2/v3 profile was supplied, so hostname and model cannot sync automatically. Configure either one; SSH credentials do not replace SNMP credentials.`);
      const importDetails = [...failedDetails, ...missingSnmpDetails, ...platformBindingDetails, ...serialRefreshDetails, ...serialSyncSkippedDetails, ...skippedDetails];
      const telemetrySummary = res.telemetry_setup && typeof res.telemetry_setup === 'object'
        ? res.telemetry_setup as Record<string, unknown>
        : {};
      const telemetryResults = Array.isArray(telemetrySummary.items)
        ? telemetrySummary.items as Array<Record<string, unknown>>
        : [];
      const telemetryFailed = telemetryResults.filter((item) => item.status === 'failed' || item.status === 'partial');
      const telemetryPending = Number(telemetrySummary.pending || 0);
      telemetryFailed.slice(0, 4).forEach((item) => {
        const identity = String(item.asset_tag || item.device_id || '');
        importDetails.push(zh
          ? `第 ${Number(item.row || '?')} 行${identity ? `（${identity}）` : ''}：Telemetry 配置登记失败：${String(item.message || '请检查采集器、证书和模板引用')}`
          : `Row ${Number(item.row || '?')}${identity ? ` (${identity})` : ''}: Telemetry setup failed: ${String(item.message || 'Check collector, TLS and template references')}`);
      });
      if (telemetryPending > 0) {
        importDetails.push(zh
          ? `Telemetry 配置正在后台登记 ${telemetryPending} 台；订阅保持停用，需人工配置设备侧协议后再启用。`
          : `Telemetry setup is registering ${telemetryPending} device(s) in the background; subscriptions stay disabled until device-side configuration is completed.`);
      }
      const missingSnmpSummary = missingSnmpRows.length > 0
        ? (zh
          ? `；${missingSnmpRows.length} 台设备缺少 SNMP Community/Profile，无法自动同步主机名和型号`
          : `; ${missingSnmpRows.length} device(s) lack SNMP Community/Profile, so hostname and model cannot sync automatically`)
        : '';
      const telemetrySetupSummary = telemetryPending > 0
        ? (zh ? `；Telemetry 正在后台登记 ${telemetryPending} 台` : `; Telemetry setup pending for ${telemetryPending} device(s)`)
        : telemetryResults.length > 0
          ? (zh
            ? `；Telemetry 已登记 ${Number(telemetrySummary.registered || 0)} 台，失败 ${Number(telemetrySummary.failed || 0)} 台`
            : `; Telemetry registered ${Number(telemetrySummary.registered || 0)}, failed ${Number(telemetrySummary.failed || 0)}`)
          : '';
      const enrichmentPending = Boolean(res.enrichment_pending);
      // Newer backends return a batch id for the background enrichment job; older ones do not.
      importJobBatchId = getAssetImportJobBatchId(res);
      const pendingEnrichmentSummary = serialRefreshRows.length > 0
        ? (zh
          ? '；重复资产正在使用已登记的 SNMP 配置重新采集整机 SN，列表会在采集期间自动刷新'
          : '; duplicate assets are refreshing chassis serials with their saved SNMP profile; the list will refresh during collection')
        : shouldRefreshAfterSnmpEnrichment
          ? (zh
            ? '；SNMP 身份和序列号正在后台采集，资产列表会自动刷新'
            : '; SNMP identity and chassis serials are collecting in the background; the asset list will refresh automatically')
        : enrichmentPending && importJobBatchId
          ? (zh
            ? '；设备名称、SNMP 身份和平台绑定正在后台识别，完成后资产列表会自动刷新'
            : '; device names, SNMP identity, and platform binding are being identified in the background; the asset list will refresh when finished')
        : enrichmentPending && missingSnmpRows.length === 0
          ? (zh
            ? '；设备名称、SNMP 身份和平台绑定将在后台继续处理，稍后刷新网络设备页查看'
            : '; device names, SNMP identity, and platform binding will continue in the background; refresh Network Devices later to view them')
          : '';
      setFeedbackMsg({
        type: skippedCount > 0 || failedCount > 0 || missingSnmpRows.length > 0 || platformBindingNeedsAction || telemetryFailed.length > 0 ? 'warning' : 'success',
        text: zh
          ? `导入完成：新增 ${res.created} 条，跳过 ${skippedCount} 条，失败 ${failedCount} 条${missingSnmpSummary}${telemetrySetupSummary}${pendingEnrichmentSummary}`
          : `Import done: ${res.created} created, ${skippedCount} skipped, ${failedCount} failed${missingSnmpSummary}${telemetrySetupSummary}${pendingEnrichmentSummary}`,
        details: importDetails.length > 0 ? importDetails.slice(0, 8) : undefined,
      });
    } catch {
      setFeedbackMsg({ type: 'error', text: zh ? '连接失败，导入未完成' : 'Connection failed, import incomplete' });
    } finally {
      importInProgressRef.current = false;
      if (importPollRef.current) clearTimeout(importPollRef.current);
      importPollRef.current = null;
      setImportInProgress(false);
      // A failed detailed import may already have committed earlier rows.
      await Promise.all([fetchAssets({ silent: true }), fetchSummary(), fetchAllRacks()]);
      if (importJobBatchId) startImportJobPolling(importJobBatchId);
      if (shouldRefreshAfterSnmpEnrichment) {
        // The import response can arrive before its post-response SNMP task finishes.
        snmpEnrichmentRefreshActiveRef.current = true;
        const delays = [1_500, 4_000, 10_000, 20_000, 40_000];
        const remainingSnmpWaves = Math.max(0, Math.ceil(pendingSnmpEnrichmentCount / 5) - 1);
        for (let wave = 0; wave < remainingSnmpWaves; wave += 1) delays.push(60_000);
        let attempt = 0;
        const scheduleSnmpEnrichmentRefresh = () => {
          if (!snmpEnrichmentRefreshActiveRef.current) return;
          if (attempt >= delays.length) {
            snmpEnrichmentRefreshActiveRef.current = false;
            return;
          }
          snmpEnrichmentRefreshRef.current = setTimeout(() => {
            snmpEnrichmentRefreshRef.current = null;
            void fetchAssets({ silent: true }).finally(() => {
              attempt += 1;
              scheduleSnmpEnrichmentRefresh();
            });
          }, delays[attempt]);
        };
        scheduleSnmpEnrichmentRefresh();
      }
    }
  };

  const handleValidationConfirm = async (resolutions: Record<string, RackResolution>) => {
    setValidationModalSaving(true);
    try {
      const finalPayload = pendingImportPayload.flatMap(row => {
        const dc = row.site_id || row.datacenter || '';
        const rk = row.rack || '';
        const resolution = resolutions[`${dc}|${rk}`];
        if (resolution?.action === 'skip') return [];
        if (resolution?.action === 'map') return [{ ...row, rack_id: resolution.targetRack }];
        if (resolution?.action === 'unplaced') {
          return [{ ...row, rack: '', rack_id: null, rack_unit: '', planned_start_u: null }];
        }
        return [row];
      });

      if (finalPayload.length > 0) {
        await doImport(finalPayload);
      } else {
        setFeedbackMsg({
          type: 'info',
          text: zh ? '所有异常行已被跳过，未导入任何数据' : 'All exception rows were skipped, no data imported',
        });
      }
      
      setShowValidationModal(false);
    } catch (err: any) {
      setShowValidationModal(false);
      setFeedbackMsg({
        type: 'error',
        text: err.message || (zh ? '处理异常失败' : 'Failed to process import validation'),
      });
    } finally {
      setValidationModalSaving(false);
    }
  };

  const formatExcelDate = (val: any): string => {
    if (val instanceof Date) {
      return val.toISOString().split('T')[0];
    }
    const str = String(val).trim();
    if (!str) return '';
    if (/^\d+(\.\d+)?$/.test(str)) {
      const num = Number(str);
      if (num > 0) {
        const excelEpoch = new Date(1899, 11, 30);
        excelEpoch.setDate(excelEpoch.getDate() + num);
        const y = excelEpoch.getFullYear();
        const m = String(excelEpoch.getMonth() + 1).padStart(2, '0');
        const d = String(excelEpoch.getDate()).padStart(2, '0');
        return `${y}-${m}-${d}`;
      }
    }
    const parts = str.split(/[-/.]/);
    if (parts.length === 3) {
      const y = parts[0];
      const m = parts[1];
      const d = parts[2];
      if (y.length === 4) {
        return `${y}-${m.padStart(2, '0')}-${d.padStart(2, '0')}`;
      } else if (d.length === 4) {
        const parsedDate = new Date(str);
        if (!isNaN(parsedDate.getTime())) {
          const y2 = parsedDate.getFullYear();
          const m2 = String(parsedDate.getMonth() + 1).padStart(2, '0');
          const d2 = String(parsedDate.getDate()).padStart(2, '0');
          return `${y2}-${m2}-${d2}`;
        }
      }
    }
    return str;
  };

  const handleImport = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = async (ev) => {
      try {
        const [XLSX, {
          ASSET_INFO_SHEET_RE,
          MANAGEMENT_ENTRY_SHEET_RE,
          REMOTE_DESKTOP_PROFILE_SHEET_RE,
          TELEMETRY_SUBSCRIPTION_SHEET_RE,
          assetTypeForSheetName,
          normalizeImportHeader,
          mergeManagementMethods,
          mergeRemoteDesktopProfiles,
          mergeTelemetrySubscriptions,
          parseManagementMethodSheet,
          parseRemoteDesktopProfileSheet,
          parseTelemetrySubscriptionSheet,
        }] = await Promise.all([import('xlsx'), import('./importUtils')]);
        const data = new Uint8Array(ev.target?.result as ArrayBuffer);
        const wb = XLSX.read(data, { type: 'array' });
        const mapped: Record<string, string>[] = [];
        const managementMethods: ManagementMethodImportRow[] = [];
        const managementMethodErrors: string[] = [];
        const remoteDesktopProfiles: RemoteDesktopProfileImportRow[] = [];
        const remoteDesktopProfileErrors: string[] = [];
        const telemetrySubscriptions: TelemetrySubscriptionImportRow[] = [];
        const telemetrySubscriptionErrors: string[] = [];
        const templateMismatchRows: string[] = [];
        const snmpPreflightErrors: string[] = [];
        const sshProfilePreflightErrors: string[] = [];
        let hasAssetSheet = false;
        const managementEntrySheets: Array<(typeof wb.Sheets)[string]> = [];
        for (const name of wb.SheetNames) {
          const ws = wb.Sheets[name];
          if (MANAGEMENT_ENTRY_SHEET_RE.test(name.trim())) {
            managementEntrySheets.push(ws);
            continue;
          }
          if (REMOTE_DESKTOP_PROFILE_SHEET_RE.test(name.trim())) {
            const parsed = parseRemoteDesktopProfileSheet(ws);
            remoteDesktopProfiles.push(...parsed.rows);
            remoteDesktopProfileErrors.push(...parsed.errors);
            continue;
          }
          if (TELEMETRY_SUBSCRIPTION_SHEET_RE.test(name.trim())) {
            const parsed = parseTelemetrySubscriptionSheet(ws);
            telemetrySubscriptions.push(...parsed.rows);
            telemetrySubscriptionErrors.push(...parsed.errors);
            continue;
          }
          const raw = XLSX.utils.sheet_to_json<Record<string, string>>(ws, { defval: '' });
          const sheetAssetType = assetTypeForSheetName(name);
          const isUnifiedAssetSheet = ASSET_INFO_SHEET_RE.test(name.trim());
          if (isUnifiedAssetSheet || sheetAssetType) hasAssetSheet = true;
          for (const [rowIndex, row] of raw.entries()) {
            const obj: Record<string, string> = {};
            for (const [col, val] of Object.entries(row)) {
              const key = COL_MAP[normalizeImportHeader(col)];
              if (key) {
                let mappedVal = String(val).trim();
                const valueMap = IMPORT_VALUE_MAP[key];
                if (valueMap) {
                  mappedVal = valueMap[mappedVal] || valueMap[mappedVal.toLowerCase()] || mappedVal;
                }
                if (key === 'platform') {
                  mappedVal = normalizeImportedPlatform(mappedVal);
                }
                if (key === 'asset_type') {
                  const v = mappedVal.toLowerCase();
                  if (v.includes('server') || v.includes('服务器')) mappedVal = 'server';
                  else if (v.includes('network') || v.includes('网络') || v.includes('switch') || v.includes('router')) mappedVal = 'network_device';
                } else if (key === 'purchase_date' || key === 'warranty_expiry') {
                  mappedVal = formatExcelDate(val);
                } else if (key === 'snmp_port' && mappedVal) {
                  const port = Number(mappedVal);
                  if (!Number.isInteger(port) || port < 1 || port > 65535) {
                    snmpPreflightErrors.push(`${name} 第${rowIndex + 2}行：SNMP端口必须是 1 到 65535 的整数`);
                  }
                } else if (key === 'ssh_algorithm_profile' && mappedVal && !SSH_ALGORITHM_PROFILE_VALUES.includes(mappedVal as typeof SSH_ALGORITHM_PROFILE_VALUES[number])) {
                  sshProfilePreflightErrors.push(`${name} 第${rowIndex + 2}行：SSH算法策略“${mappedVal}”不受支持，请使用 auto、modern、legacy_compat 或 legacy_break_glass`);
                }
                obj[key] = mappedVal;
              }
            }
            if (obj.hostname || obj.asset_tag || obj.management_ip) {
              const missingFields = getMissingAssetRequiredFields(obj);
              if (missingFields.length > 0) {
                templateMismatchRows.push(`${name} ${zh ? '第' : 'row '}${rowIndex + 2}${zh ? '行：必填项缺失：' : ': missing required fields: '}${missingFields.map(field => assetRequiredFieldLabel(field, language)).join('、')}`);
                continue;
              }
              if (!isValidIpAddress(obj.management_ip)) {
                templateMismatchRows.push(`${name} ${zh ? '第' : 'row '}${rowIndex + 2}${zh ? '行：管理 IP 格式不正确' : ': invalid Management IP'}`);
                continue;
              }
              if (!obj.asset_type) {
                if (isUnifiedAssetSheet) {
                  templateMismatchRows.push(`${name} 第${rowIndex + 2}行：资产类型必填，请选择“服务器”或“网络设备”`);
                  continue;
                }
                obj.asset_type = sheetAssetType || 'server';
              }
              const rowIsNet = obj.asset_type === 'network_device';
              if (sheetAssetType && obj.asset_type !== sheetAssetType) {
                templateMismatchRows.push(`${name} 第${rowIndex + 2}行：该工作表只允许导入${sheetAssetType === 'network_device' ? '网络设备' : '服务器'}，当前资产类型不匹配`);
                continue;
              }
              if (rowIsNet && obj.vendor && !isNetworkVendor(obj.vendor)) {
                templateMismatchRows.push(`${name} 第${rowIndex + 2}行：网络设备厂商“${obj.vendor}”不在网络/安全设备厂商列表中`);
                continue;
              }
              if (rowIsNet && obj.vendor) {
                obj.vendor = normalizeImportedVendor(obj.vendor);
              }
              if (obj.platform && !isValidVendorPlatform(obj.asset_type, obj.vendor || '', obj.platform)) {
                templateMismatchRows.push(`${name} 第${rowIndex + 2}行：平台“${obj.platform}”不属于厂商“${obj.vendor || '当前选择'}”，请按厂商下拉选项填写`);
                continue;
              }
              const allowedRoles = rowIsNet ? NETWORK_TEMPLATE_ROLES : SERVER_TEMPLATE_ROLES;
              const allowedCategories = rowIsNet ? NETWORK_TEMPLATE_CATEGORIES : SERVER_TEMPLATE_CATEGORIES;
              if (obj.device_role && !allowedRoles.has(obj.device_role)) {
                templateMismatchRows.push(`${name} 第${rowIndex + 2}行：设备角色“${obj.device_role}”不属于${rowIsNet ? '网络设备' : '服务器'}`);
                continue;
              }
              if (obj.device_category && !allowedCategories.has(obj.device_category)) {
                templateMismatchRows.push(`${name} 第${rowIndex + 2}行：设备类别“${obj.device_category}”不属于${rowIsNet ? '网络设备' : '服务器'}`);
                continue;
              }
              if (obj.snmp_credential_name && obj.snmp_credential_id) {
                snmpPreflightErrors.push(`${name} 第${rowIndex + 2}行：SNMP凭据名称与SNMP凭据ID不能同时填写，请只保留一个`);
                continue;
              }
              // An explicit SNMP credential takes precedence at runtime, but
              // a legacy/device-local community remains a valid fallback.
              // Accept both fields so imports can migrate gradually without
              // treating SSH credentials as SNMP credentials.
              // Simplify U-slot input: if user fills only U位 (numeric) or only 规划起始U, sync them automatically
              if (!obj.planned_start_u && obj.rack_unit && /^\d+$/.test(obj.rack_unit)) {
                obj.planned_start_u = obj.rack_unit;
              } else if (!obj.rack_unit && obj.planned_start_u && /^\d+$/.test(obj.planned_start_u)) {
                obj.rack_unit = obj.planned_start_u;
              }
              obj.ssh_algorithm_profile = obj.ssh_algorithm_profile || 'auto';
              mapped.push(obj);
            }
          }
        }
        // Parse management entry sheets AFTER asset sheets so uncalculated formula cells
        // (e.g. from openpyxl-generated templates) resolve cleanly against mapped assets.
        for (const ws of managementEntrySheets) {
          const parsed = parseManagementMethodSheet(ws, mapped);
          managementMethods.push(...parsed.rows);
          managementMethodErrors.push(...parsed.errors);
        }
        if (snmpPreflightErrors.length > 0) {
          setFeedbackMsg({
            type: 'error',
            text: zh ? 'SNMP 凭据预检失败，请修正后重新导入' : 'SNMP credential preflight failed; fix the rows and retry',
            details: snmpPreflightErrors.slice(0, 8),
          });
          return;
        }
        if (sshProfilePreflightErrors.length > 0) {
          setFeedbackMsg({
            type: 'error',
            text: zh ? 'SSH 算法策略预检失败，请修正后重新导入' : 'SSH algorithm profile preflight failed; fix the rows and retry',
            details: sshProfilePreflightErrors.slice(0, 8),
          });
          return;
        }
        if (templateMismatchRows.length > 0) {
          setFeedbackMsg({
            type: 'error',
            text: `${zh ? '资产导入校验失败，请检查：' : 'Asset import validation failed:'} ${templateMismatchRows.slice(0, 3).join('；')}`,
          });
          return;
        }
        const merged = mergeManagementMethods(mapped, managementMethods, {
          defaultSshForMissingAssets: true,
        });
        const remoteDesktopMerged = mergeRemoteDesktopProfiles(merged.assets, remoteDesktopProfiles);
        const telemetryMerged = mergeTelemetrySubscriptions(remoteDesktopMerged.assets, telemetrySubscriptions);
        const methodErrors = [
          ...managementMethodErrors,
          ...merged.errors,
          ...remoteDesktopProfileErrors,
          ...remoteDesktopMerged.errors,
          ...telemetrySubscriptionErrors,
          ...telemetryMerged.errors,
        ];
        if (methodErrors.length > 0) {
          setFeedbackMsg({
            type: 'error',
            text: zh ? '导入工作表配置存在错误，请检查管理入口、远程桌面或 Telemetry 采集工作表' : 'Import worksheet configuration has errors; check the management entry, remote desktop, or Telemetry collection sheet',
            details: methodErrors.slice(0, 8),
          });
          return;
        }
        if (!mapped.length) { setFeedbackMsg({ type: 'error', text: zh ? '未找到有效 data 行' : 'No valid rows found' }); return; }
        
        // Index cabinet names and codes by the same site aliases the server accepts.
        const existingRackKeys = new Set<string>();
        allRacks.forEach((rack) => {
          [rack.site_id, rack.site_code, rack.site_name, rack.datacenter]
            .filter(Boolean)
            .forEach(siteAlias => {
              [rack.id, rack.rack_code, rack.name, rack.rack_name].filter(Boolean).forEach(reference => {
                existingRackKeys.add(`${String(siteAlias).trim().toLowerCase()}\u0000${String(reference).trim()}`);
              });
            });
        });
        const missingMap: Record<string, { datacenter: string; rack: string; rowCount: number }> = {};
        mapped.forEach(row => {
          if (row.rack) {
            const dcName = row.site_id || row.datacenter || '';
            const exists = existingRackKeys.has(`${String(dcName).trim().toLowerCase()}\u0000${String(row.rack).trim()}`);
            if (!exists) {
              const key = `${dcName}|${row.rack}`;
              if (!missingMap[key]) {
                missingMap[key] = { datacenter: dcName, rack: row.rack, rowCount: 0 };
              }
              missingMap[key].rowCount += 1;
            }
          }
        });

        const missingList = Object.values(missingMap);
        if (missingList.length > 0) {
          setPendingImportPayload(telemetryMerged.assets);
          setMissingRacks(missingList);
          setShowValidationModal(true);
        } else {
          await doImport(telemetryMerged.assets);
        }
      } catch { setFeedbackMsg({ type: 'error', text: zh ? '文件解析失败' : 'Failed to parse' }); }
    };
    reader.readAsArrayBuffer(file);
    e.target.value = '';
  };

  const handleDownloadTemplate = async () => {
    const downloadTemplateBlob = (blob: Blob) => {
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = zh ? '资产导入模板.xlsx' : 'asset_import_template.xlsx';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    };

    // The authenticated endpoint adds this vault's complete SNMPv2/v3 profile names to a native
    // Excel dropdown. Keep static and browser-generated fallbacks for older deployments.
    try {
      const response = await fetch('/api/assets/import-template', { headers: authHeaders(), cache: 'no-store' });
      if (response.ok) {
        downloadTemplateBlob(await response.blob());
        return;
      }
    } catch {
      // Fall through to the static distributable template.
    }

    try {
      const response = await fetch('/templates/asset_import_template.xlsx', { cache: 'no-store' });
      if (response.ok) {
        downloadTemplateBlob(await response.blob());
        return;
      }
    } catch {
      // Fall through to the in-browser legacy generator.
    }

    const XLSX = await import('xlsx');
    const wb = XLSX.utils.book_new();

    const guideRows = zh ? [
      ['资产导入填写说明'],
      ['项目', '怎么填', '填写“网络设备”“服务器”“管理入口”，需要远程桌面纳管时再填“远程桌面”；红色 * 表示必填，其它工作表仅供参考。'],
      ['网络设备', '每台设备一行', '只填写网络设备；资产类型固定填写“网络设备”，不要混入服务器。'],
      ['服务器', '每台设备一行', '只填写服务器；资产类型固定填写“服务器”，不要混入网络设备。'],
      ['资产类型', '必填', '按当前工作表填写对应值：“网络设备”或“服务器”。'],
      ['资产编号 / 管理 IP', '必填 *', '每台设备必须填写资产编号和有效管理 IP。'],
      ['机柜与 U 位', '选填', '先导入站点和机柜。上架时填写站点、该站点下已有的机柜名称或编码及起始 U 位；不同于 1U 时填写 U 高度。机房位置从机柜读取。'],
      ['主机名 / 整机 SN / 型号', '选填', '网络设备配置有效 SNMP Profile 后可尝试补齐主机名和型号；H3C 整机 SN 可自动读取，堆叠成员分别保存；其它厂商 SN 按需手工填写。'],
      ['录入来源', '必填', '填写“新设备”或“存量设备”。'],
      ['投产状态', '必填', '新设备填“待投产”；存量设备按实际状态填写。'],
      ['管理入口', '每个资产一行', '资产编号和主机名会从两张资产表自动带出；SSH 只填一行，导入后自动提供“SSH 终端”和“Web SSH”。'],
      ['远程桌面', '必填规则', '* 协议必填；资产编号或主机名至少填写一项，两者可同时填写。'],
      ['示例行', '替换或删除', '示例：SRV-BJ-001 / web-srv-01；导入前按实际情况替换或删除。'],
      ['远程桌面凭据', '继承资产', '导入模板不重复填写凭据；RDP/VNC 使用资产的普通/管理员凭据。需要不同账号时，导入后在远程桌面配置中单独绑定。'],
      ['RDP 域', 'AD 账号需要', 'Windows 域账号示例：CONTOSO；本地账号留空。这里不是 IP、DNS 后缀或站点。'],
      ['RDP 安全模式', '默认 NLA', 'nla 为网络级别身份验证（推荐）；any 自动协商；tls 使用 TLS；rdp 为旧版兼容模式。'],
      ['RDP 证书指纹', '可选', '填目标 RDP 服务器真实证书的 SHA-256（64 位十六进制）；格式示例见参数参考。留空仍校验证书。'],
      ['允许剪贴板', '默认否', '是：允许浏览器和远程桌面双向复制/粘贴；否：禁止双向复制/粘贴。'],
      ['网页管理', '有网页才填', '只有设备自带 HTTP/HTTPS 管理页面才另填 HTTP 或 HTTPS；这不是 Web SSH。'],
      ['没有登录入口', '填 NONE', '协议填 NONE，其它入口信息留空。'],
      ['端口/路径', '可留空', 'SSH 默认 22；HTTP 默认 80；HTTPS 默认 443。SSH 和 Web SSH 不填路径。'],
      ['凭据', '可选', '默认使用资产凭据；填写名称或ID时先确认凭据中心中存在。样例名称需核实或替换，不要填密码。'],
      ['SNMP凭据名称', '选填', '填写凭据中心中已存在且配置完整的 SNMPv2/v3 Profile 名称，须完全一致；Profile 密钥不会写入表格。'],
      ['其它列', '可选', '不需要的字段全部留空。'],
      ['安全提示', '注意', '优先填写绑定凭据，不要在表格中填写密码。'],
      ['重复资产', '会跳过', '主机名、资产编号、序列号或管理 IP 重复时跳过整行，不更新旧资产；修改旧资产请到资产管理编辑。'],
    ] : [
      ['Asset Import Instructions'],
      ['Item', 'How to fill', 'Complete Network Devices, Servers and Management Entries. Fill Remote Desktop only when needed; a red * means required. Other sheets are references.'],
      ['Network Devices', 'One row per device', 'Enter network devices only; keep Asset Type as network_device.'],
      ['Servers', 'One row per device', 'Enter servers only; keep Asset Type as server.'],
      ['Asset Type', 'Required', 'Use the value matching the current sheet: network_device or server.'],
      ['Asset Tag / Management IP', 'Required *', 'Enter an asset tag and a valid management IP for every device.'],
      ['Rack and U position', 'Optional', 'Import sites and racks first. For mounted assets, enter the site, an existing rack name or code at that site, and the starting U. Specify the height for devices taller than 1U. The room is derived from the rack.'],
      ['Hostname / Chassis SN / Model', 'Optional', 'Valid SNMP profiles can help collect network hostname and model. H3C chassis SNs can be collected automatically; stack chassis are stored separately. Enter SNs manually for other vendors.'],
      ['Asset Origin', 'Required', 'Use new or legacy.'],
      ['Lifecycle', 'Required', 'Use staging for new devices; use the actual state for legacy devices.'],
      ['Management Entries', 'One row per asset', 'Asset Tag and Hostname are read from Network Devices and Servers. For SSH, enter one row only; the imported asset automatically provides SSH terminal and Web SSH.'],
      ['Remote Desktop', 'Required fields', '* Protocol is required; enter Asset Tag or Hostname, or both.'],
      ['Example rows', 'Replace or delete', 'Example: SRV-BJ-001 / web-srv-01; replace or delete before import.'],
      ['Remote Desktop credentials', 'Inherit asset', 'The import template does not repeat credential fields. RDP/VNC inherit the asset normal/admin credentials. Bind a different account in the remote desktop profile after import.'],
      ['RDP domain', 'AD accounts', 'Example Windows domain: CONTOSO. Leave blank for a local account. This is not an IP, DNS suffix, or site.'],
      ['RDP security mode', 'NLA by default', 'nla is Network Level Authentication (recommended); any negotiates automatically; tls uses TLS; rdp is legacy compatibility.'],
      ['RDP certificate fingerprint', 'Optional', 'Use the target RDP server certificate SHA-256 (64 hexadecimal characters); format example is in the reference sheet. Blank still validates the certificate.'],
      ['Clipboard access', 'Off by default', 'Yes allows copy/paste both ways between browser and remote desktop; no disables both directions.'],
      ['Device Web Page', 'Only when present', 'Use HTTP or HTTPS only for the device\'s own web page; this is not Web SSH.'],
      ['No Login', 'Use NONE', 'Set the protocol to NONE and leave the remaining entry fields blank.'],
      ['Port / Path', 'Optional', 'Defaults are SSH 22, HTTP 80 and HTTPS 443. Leave SSH and Web SSH paths blank.'],
      ['Credentials', 'Optional', 'Asset credentials are inherited by default. Verify that a bound name or ID exists in the credential center; replace sample names and never enter passwords.'],
      ['SNMP Credential Name', 'Optional', 'Enter an existing, complete SNMPv2/v3 profile name exactly. Profile secrets are never written to the workbook.'],
      ['Other columns', 'Optional', 'Leave fields you do not need blank.'],
      ['Security', 'Important', 'Prefer credential bindings and avoid putting passwords in the sheet.'],
      ['Duplicate assets', 'Skipped', 'Rows matching an existing hostname, asset tag, serial number or management IP are skipped, not updated. Edit existing assets in Asset Management.'],
    ];
    const wsGuide = XLSX.utils.aoa_to_sheet(guideRows);
    wsGuide['!cols'] = [{ wch: 28 }, { wch: 18 }, { wch: 72 }];
    XLSX.utils.book_append_sheet(wb, wsGuide, zh ? '填写说明' : 'Instructions');

    // Keep the fallback workbook on the same named-column contract as the
    // full legacy workbook. Old 41-column files remain valid because parsing
    // is header based; this version additionally exposes SSH policy.
    const rawAssetHeaders = zh
      ? ['资产类型', '主机名', '资产编号', '序列号', '厂商', '型号', '平台', 'SSH算法策略', '管理IP', '业务IP', '状态', '设备角色', '设备类别', '录入来源（必填：新设备或存量设备）', 'VLAN', '上联交换机', '上联端口', '站点', '机柜', 'U位', 'U高度', '规划起始U', '功耗(W)', 'SNMP社区名', 'SNMP端口', '普通用户', '特权用户', '普通密码', '特权密码', 'Enable密码', '绑定凭据', '绑定特权凭据', 'SNMP凭据名称（选填）', '标签代码', '部门', '购买日期', '投产状态', '免上收投产原因', '保修到期', '备注', '功能', '区域']
      : ['Asset Type', 'Hostname', 'Asset Tag', 'Serial Number', 'Vendor', 'Model', 'Platform', 'SSH Algorithm Profile', 'Mgmt IP', 'Business IP', 'Status', 'Device Role', 'Device Category', 'Asset Origin (Required: new or legacy)', 'VLAN', 'Uplink Switch', 'Uplink Port', 'Site', 'Rack', 'Rack Unit', 'U Height', 'Planned Start U', 'Power(W)', 'SNMP Community', 'SNMP Port', 'Normal User', 'Admin User', 'Normal Password', 'Admin Password', 'Enable Secret', 'Credential', 'Admin Credential', 'SNMP Credential Name (optional)', 'Tags', 'Department', 'Purchase Date', 'Lifecycle', 'Takeover Exemption Reason', 'Warranty Expiry', 'Notes', 'Function', 'Zone'];
    const requiredHeaders = zh
      ? new Set(['资产类型', '资产编号', '管理IP', '录入来源（必填：新设备或存量设备）', '投产状态', '免上收投产原因'])
      : new Set(['Asset Type', 'Asset Tag', 'Mgmt IP', 'Asset Origin (Required: new or legacy)', 'Lifecycle', 'Takeover Exemption Reason']);
    // Keep the fallback on the same field order as the user-supplied split
    // workbook. Network sheets omit Business IP; server sheets omit the SNMP
    // community/port, Enable password and SNMP credential fields.
    const networkAssetIndexes = [0, 1, 2, 3, 4, 5, 6, 8, 10, 11, 12, 13, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41];
    const serverAssetIndexes = [0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 25, 26, 27, 28, 30, 31, 33, 34, 35, 36, 37, 38, 39, 40, 41];
    const networkAssetHeaders = networkAssetIndexes.map(index => rawAssetHeaders[index]);
    networkAssetHeaders[25] = zh ? '绑定普通用户凭据' : 'Normal Credential';
    networkAssetHeaders[27] = zh ? 'SNMP凭据名称（选填）' : 'SNMP Credential Name (optional)';
    const serverAssetHeaders = serverAssetIndexes.map(index => rawAssetHeaders[index]);
    const markRequiredHeaders = (headers: string[]) => headers.map(header => requiredHeaders.has(header) ? `${header} *` : header);
    const markedNetworkAssetHeaders = markRequiredHeaders(networkAssetHeaders);
    const markedServerAssetHeaders = markRequiredHeaders(serverAssetHeaders);
    const projectRows = (rows: (string | number)[][], indexes: number[]) => rows.map(row => indexes.map(index => row[index] ?? ''));
    const legacyAssetExamples = zh ? [
      ['网络设备', 'core-sw-01', 'NET-BJ-001', 'FCW2345L0AB', 'Cisco', 'C9300-48P', 'Cisco IOS', 'auto', '10.0.0.1', '', '在用', '核心层', '交换机', '存量设备', '', '', '', 'BJ-DC1', 'A-02', '40', '1', '40', '', '', '161', 'user', 'admin', '', '', '', 'cred-cisco-core', 'cred-cisco-admin', '', 'vendor.cisco,platform.cisco_ios', 'IT部', '2023-06-01', '已投产', '存量设备已在线运行', '2027-06-01', 'A：只支持 SSH', '园区核心', '生产区'],
      ['网络设备', 'web-fw-01', 'NET-BJ-002', 'HS20260813A1', 'Hillstone', 'Hillstone E-Series', 'Hillstone StoneOS', 'auto', '10.0.0.2', '', '在用', '防火墙', '防火墙', '新设备', '', '', '', 'BJ-DC1', 'A-02', '38', '2', '38', '', '', '161', '', '', '', '', '', '', '', 'cred-snmp-edge', 'vendor.hillstone', 'IT部', '2026-08-13', '待投产', '', '2029-08-13', 'B：同时支持 HTTP 和 HTTPS', '互联网边界', 'DMZ 区'],
      ['服务器', 'web-srv-01', 'SRV-BJ-001', 'CZJ2345G0HN', 'Dell', 'PowerEdge R750', 'Linux (Generic)', 'auto', '10.0.1.10', '192.168.1.10', '在用', '业务服务器', '机架式服务器', '新设备', 'VLAN100', 'core-sw-01', 'Gi0/1', 'BJ-DC1', 'A-01', '12', '1', '12', '200', '', '', 'ops', 'root', '', '', '', 'cred-server-ops', '', '', 'platform.linux', 'IT部', '2026-08-13', '待投产', '', '2029-08-13', 'C：SSH + HTTPS（管理入口需两行）', '服务器接入', '生产区'],
    ] : [
      ['network_device', 'core-sw-01', 'NET-BJ-001', 'FCW2345L0AB', 'Cisco', 'C9300-48P', 'cisco_ios', 'auto', '10.0.0.1', '', 'active', 'core', 'switch', 'legacy', '', '', '', 'BJ-DC1', 'A-02', '40', '1', '40', '', '', '161', 'user', 'admin', '', '', '', 'cred-cisco-core', 'cred-cisco-admin', '', 'vendor.cisco,platform.cisco_ios', 'IT Dept', '2023-06-01', 'production', 'Existing production device', '2027-06-01', 'A: SSH only', 'Campus Core', 'Production'],
      ['network_device', 'web-fw-01', 'NET-BJ-002', 'HS20260813A1', 'Hillstone', 'Hillstone E-Series', 'hillstone_stoneos', 'auto', '10.0.0.2', '', 'active', 'firewall', 'firewall', 'new', '', '', '', 'BJ-DC1', 'A-02', '38', '2', '38', '', '', '161', '', '', '', '', '', '', '', 'cred-snmp-edge', 'vendor.hillstone', 'IT Dept', '2026-08-13', 'staging', '', '2029-08-13', 'B: HTTP + HTTPS', 'Internet Edge', 'DMZ'],
      ['server', 'web-srv-01', 'SRV-BJ-001', 'CZJ2345G0HN', 'Dell', 'PowerEdge R750', 'linux', 'auto', '10.0.1.10', '192.168.1.10', 'active', 'application_server', 'rack_server', 'new', 'VLAN100', 'core-sw-01', 'Gi0/1', 'BJ-DC1', 'A-01', '12', '1', '12', '200', '', '', 'ops', 'root', '', '', '', 'cred-server-ops', '', '', 'platform.linux', 'IT Dept', '2026-08-13', 'staging', '', '2029-08-13', 'C: SSH + HTTPS (two entry rows)', 'Server Access', 'Production'],
    ];
    const networkAssetExamples = projectRows(legacyAssetExamples.filter(row => row[0] === (zh ? '网络设备' : 'network_device')), networkAssetIndexes);
    const serverAssetExamples = projectRows(legacyAssetExamples.filter(row => row[0] === (zh ? '服务器' : 'server')), serverAssetIndexes);
    const appendAssetSheet = (sheetName: string, headers: string[], examples: (string | number)[][]) => {
      const sheet = XLSX.utils.aoa_to_sheet([headers, ...examples]);
      formatFallbackTemplateDateColumns(XLSX, sheet, headers);
      sheet['!cols'] = headers.map((_, index) => ({ wch: index === 0 || index === 2 ? 18 : 16 }));
      XLSX.utils.book_append_sheet(wb, sheet, sheetName);
    };
    appendAssetSheet(zh ? '网络设备' : 'Network Devices', markedNetworkAssetHeaders, networkAssetExamples);
    appendAssetSheet(zh ? '服务器' : 'Servers', markedServerAssetHeaders, serverAssetExamples);

    const methodHeaders = zh
      ? ['资产编号', '主机名', '管理协议（SSH/NETCONF/HTTP/HTTPS/NONE）', '端口（可留空自动默认）', '登录路径（Web填写，如 /login）', '是否启用', '凭据模式（默认继承资产）', '绑定凭据（推荐）', '绑定特权凭据（推荐）', '备注（填写场景）']
      : ['Asset Tag', 'Hostname', 'Management Protocol (SSH/NETCONF/HTTP/HTTPS/NONE)', 'Port (blank = default)', 'Login Path (Web only)', 'Enabled', 'Credential Mode (default: inherit asset)', 'Credential ID (recommended)', 'Admin Credential ID (recommended)', 'Notes (scenario)'];
    const methodExamples = zh ? [
      ['', '', 'SSH', 22, '', '是', '继承资产凭据', '', '', 'SSH 一行即可；自动提供 SSH 终端和 Web SSH'],
      ['', '', 'SSH', 22, '', '是', '继承资产凭据', '', '', 'SSH 一行即可；自动提供 SSH 终端和 Web SSH'],
      ['', '', 'SSH', 22, '', '是', '继承资产凭据', '', '', 'SSH 一行即可；自动提供 SSH 终端和 Web SSH'],
      ['', '', 'HTTP', 80, '/login', '是', '继承资产凭据', '', '', 'HTTP 示例：填写设备 Web 登录路径'],
      ['', '', 'HTTPS', 443, '/admin/login', '是', '继承资产凭据', '', '', 'HTTPS 示例：填写设备 Web 登录路径'],
    ] : [
      ['', '', 'SSH', 22, '', 'yes', 'inherit_asset', '', '', 'One SSH row automatically provides both SSH terminal and Web SSH'],
      ['', '', 'SSH', 22, '', 'yes', 'inherit_asset', '', '', 'One SSH row automatically provides both SSH terminal and Web SSH'],
      ['', '', 'SSH', 22, '', 'yes', 'inherit_asset', '', '', 'One SSH row automatically provides both SSH terminal and Web SSH'],
      ['', '', 'HTTP', 80, '/login', 'yes', 'inherit_asset', '', '', 'HTTP example: enter the device Web login path'],
      ['', '', 'HTTPS', 443, '/admin/login', 'yes', 'inherit_asset', '', '', 'HTTPS example: enter the device Web login path'],
    ];
    const wsMethods = XLSX.utils.aoa_to_sheet([methodHeaders, ...methodExamples]);
    wsMethods['!cols'] = [18, 20, 34, 16, 24, 10, 22, 22, 26, 42].map(wch => ({ wch }));
    wsMethods['!rows'] = [{ hpt: 54 }, ...methodExamples.map(() => ({ hpt: 36 }))];
    const networkSheetName = zh ? '网络设备' : 'Network Devices';
    const serverSheetName = zh ? '服务器' : 'Servers';
    const networkAssetCount = `MAX(COUNTA('${networkSheetName}'!$B$2:$B$2000),COUNTA('${networkSheetName}'!$C$2:$C$2000))`;
    const serverAssetCount = `MAX(COUNTA('${serverSheetName}'!$B$2:$B$2000),COUNTA('${serverSheetName}'!$C$2:$C$2000))`;
    const managementIdentityFormula = (column: 'B' | 'C') => `IF(ROW()-1<=${networkAssetCount},INDEX('${networkSheetName}'!$${column}$2:$${column}$2000,ROW()-1),IF(ROW()-1-${networkAssetCount}<=${serverAssetCount},INDEX('${serverSheetName}'!$${column}$2:$${column}$2000,ROW()-1-${networkAssetCount}),""))`;
    const identityExamples = zh
      ? [['NET-BJ-001', 'core-sw-01'], ['NET-BJ-002', 'web-fw-01'], ['SRV-BJ-001', 'web-srv-01']]
      : [['NET-BJ-001', 'core-sw-01'], ['NET-BJ-002', 'web-fw-01'], ['SRV-BJ-001', 'web-srv-01']];
    for (let rowNumber = 2; rowNumber <= identityExamples.length + 1; rowNumber += 1) {
      const example = identityExamples[rowNumber - 2];
      wsMethods[`A${rowNumber}`] = { t: 'str', f: managementIdentityFormula('C'), v: example?.[0] || '' };
      wsMethods[`B${rowNumber}`] = { t: 'str', f: managementIdentityFormula('B'), v: example?.[1] || '' };
    }
    const sampleEntryFormula = (column: 'B' | 'C') => `='${networkSheetName}'!$${column}$2`;
    wsMethods['A5'] = { t: 'str', f: sampleEntryFormula('C'), v: identityExamples[0]?.[0] || '' };
    wsMethods['B5'] = { t: 'str', f: sampleEntryFormula('B'), v: identityExamples[0]?.[1] || '' };
    wsMethods['A6'] = { t: 'str', f: sampleEntryFormula('C'), v: identityExamples[0]?.[0] || '' };
    wsMethods['B6'] = { t: 'str', f: sampleEntryFormula('B'), v: identityExamples[0]?.[1] || '' };
    wsMethods['!ref'] = 'A1:J6';
    XLSX.utils.book_append_sheet(wb, wsMethods, zh ? '管理入口' : 'Management Entries');

    const remoteDesktopHeaders = zh
      ? ['资产编号 *', '主机名 *', '远程桌面协议 *', '是否启用', '端口', 'RDP 域', 'RDP 安全模式', 'RDP 证书 SHA-256 指纹', '允许剪贴板', '配置名称']
      : ['Asset Tag *', 'Hostname *', 'Protocol *', 'Enabled', 'Port', 'RDP Domain', 'RDP Security Mode', 'RDP Certificate SHA-256 Fingerprint', 'Clipboard Enabled', 'Profile Name'];
    const remoteDesktopExamples = zh ? [
      ['SRV-BJ-001', 'web-srv-01', 'RDP', '是', 3389, '', 'nla', '', '否', 'RDP 示例'],
      ['SRV-BJ-001', 'web-srv-01', 'VNC', '是', 5900, '', '', '', '否', 'VNC 控制台'],
    ] : [
      ['SRV-BJ-001', 'web-srv-01', 'RDP', 'yes', 3389, '', 'nla', '', 'no', 'RDP Example'],
      ['SRV-BJ-001', 'web-srv-01', 'VNC', 'yes', 5900, '', '', '', 'no', 'VNC Console'],
    ];
    const wsRemoteDesktop = XLSX.utils.aoa_to_sheet([remoteDesktopHeaders, ...remoteDesktopExamples]);
    wsRemoteDesktop['!cols'] = [18, 20, 22, 11, 13, 17, 25, 34, 16, 24].map(wch => ({ wch }));
    wsRemoteDesktop['!rows'] = [{ hpt: 42 }, ...remoteDesktopExamples.map(() => ({ hpt: 30 }))];
    XLSX.utils.book_append_sheet(wb, wsRemoteDesktop, zh ? '远程桌面' : 'Remote Desktop');

    const optHeaders = zh
      ? ['分类类型', '参数名称 (Field Name)', '标准填写值 (Standard Value)', '值含义说明 (Description)']
      : ['Category', 'Field Name', 'Standard Value', 'Description'];
    const networkVendorRowsZh = NETWORK_IMPORT_VENDOR_VALUES.map(value => [
      '网络/安全设备',
      '厂商 (Vendor)',
      value,
      IMPORT_VALUE_MAP.vendor[value] && IMPORT_VALUE_MAP.vendor[value] !== value
        ? `导入后归一化为 ${IMPORT_VALUE_MAP.vendor[value]}`
        : '网络设备或网络安全厂商',
    ]);
    const networkVendorRowsEn = NETWORK_IMPORT_VENDOR_VALUES.map(value => [
      'Network/Security',
      'Vendor',
      value,
      IMPORT_VALUE_MAP.vendor[value] && IMPORT_VALUE_MAP.vendor[value] !== value
        ? `Normalized to ${IMPORT_VALUE_MAP.vendor[value]}`
        : 'Network or security vendor',
    ]);
    const networkPlatformRowsZh = NETWORK_IMPORT_PLATFORM_VALUES.map(value => [
      '网络/安全设备',
      '平台 (Platform)',
      value,
      IMPORT_VALUE_MAP.platform[value] || value,
    ]);
    const networkPlatformRowsEn = NETWORK_IMPORT_PLATFORM_VALUES.map(value => [
      'Network/Security',
      'Platform',
      value,
      IMPORT_VALUE_MAP.platform[value] || value,
    ]);
    const optRows = zh ? [
      ['通用', '录入来源', '新设备', '新采购或新部署设备；导入时强制以待投产状态入库'],
      ['通用', '录入来源', '存量设备', '历史运行设备补录；允许填写已投产并登记免上收原因'],
      ['通用', '投产状态', '待投产', '尚未完成口令上收'],
      ['通用', '投产状态', '已投产', '已完成上收，或存量设备按豁免方式投产'],
      ['通用', '资产状态', '在用', '资产正在使用'],
      ['通用', '资产状态', '闲置', '资产当前未使用'],
      ['通用', '资产状态', '库存中', '资产位于库存'],
      ['通用', '连接方式', 'SSH', '通过 SSH 管理设备'],
      ['管理入口', '管理方式', 'Web管理', 'Web 管理入口；默认 HTTPS/443，端口填写 80 时按 HTTP 处理'],
      ['管理入口', 'SSH算法策略', '自动', '默认策略：现代算法优先，并兼容安全的旧算法'],
      ['管理入口', 'SSH算法策略', '现代算法', '严格限制为现代算法；设备较旧时可能无法连接'],
      ['管理入口', 'SSH算法策略', '兼容旧算法', '现代算法优先，兼容底层 SSH 库支持的 group1、ssh-rsa、AES-CBC、HMAC-MD5 等旧算法'],
      ['管理入口', 'SSH算法策略', '极旧设备兼容', '紧急 break-glass 模式；可能启用 group1、ssh-dss、MD5、RC4 等高风险算法，必须审计'],
      ['远程桌面', '协议', 'RDP', 'Windows 远程桌面协议；默认端口 3389'],
      ['远程桌面', '协议', 'VNC', '虚拟网络控制台；默认端口 5900'],
      ['远程桌面', '配置名称', '可选', '留空时自动使用 RDP 或 VNC 作为配置名称'],
      ['远程桌面', '凭据来源', '继承资产', 'RDP/VNC 默认使用资产对应凭据；需不同账号时，导入后在远程桌面配置中绑定'],
      ['远程桌面', 'RDP 域', 'CONTOSO', 'Windows AD 域账号示例；本地账号留空'],
      ['远程桌面', 'RDP 安全模式', 'nla', '网络级别身份验证；默认且推荐'],
      ['远程桌面', 'RDP 安全模式', 'any', '自动协商客户端与服务器支持的模式'],
      ['远程桌面', 'RDP 安全模式', 'tls', '使用 TLS 安全模式'],
      ['远程桌面', 'RDP 安全模式', 'rdp', '旧版 RDP 安全模式，仅兼容旧服务器'],
      ['远程桌面', 'RDP 证书 SHA-256 指纹', '0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF', '仅为 64 位格式示例，不是真实服务器指纹；只能填写目标服务器的实际证书指纹'],
      ['远程桌面', '允许剪贴板', '否 / 是', '否禁用双向复制粘贴；是允许浏览器与远程桌面之间复制粘贴；默认否'],
      ['服务器', '厂商 (Vendor)', 'Linux', '通用 Linux 服务器'],
      ['服务器', '厂商 (Vendor)', 'Dell', '戴尔'],
      ['服务器', '厂商 (Vendor)', 'HP', '惠普'],
      ['服务器', '厂商 (Vendor)', 'generic', '其它通用厂商'],
      ['服务器', '平台', 'Linux（通用）', '通用 Linux 服务器'],
      ['服务器', '平台 (Platform)', 'ubuntu', 'Ubuntu'],
      ['服务器', '平台 (Platform)', 'centos', 'CentOS'],
      ['服务器', '平台 (Platform)', 'debian', 'Debian'],
      ['服务器', '平台', '红帽 RHEL', 'Red Hat Enterprise Linux'],
      ['服务器', '平台 (Platform)', 'windows', 'Windows Server'],
      ['服务器', '平台 (Platform)', 'esxi', 'VMware ESXi'],
      ...networkVendorRowsZh,
      ...networkPlatformRowsZh,
      ...NETWORK_TOPOLOGY_ROLE_OPTIONS.map(option => ['网络/安全设备', '设备角色', option.label.zh, option.value]),
      ...TOPOLOGY_FUNCTION_OPTIONS.map(option => ['通用', '功能', option.label.zh, option.value]),
      ...TOPOLOGY_ZONE_OPTIONS.map(option => ['通用', '区域', option.label.zh, option.value]),
      ['服务器', '设备类别', '机架式服务器', '标准机架式服务器'],
      ['服务器', '设备类别', '刀片服务器', '刀片式服务器'],
      ['服务器', '设备类别', '塔式服务器', '塔式服务器'],
      ['服务器', '设备类别', '高密度服务器', '高密度计算节点'],
      ['服务器', '设备类别', 'GPU服务器', 'GPU 计算服务器'],
      ['服务器', '设备类别', '存储服务器', '存储用途服务器'],
      ['服务器', '设备类别', '虚拟化宿主机', '虚拟化平台宿主机'],
      ['网络/安全设备', '设备类别', '交换机', '网络交换设备'],
      ['网络/安全设备', '设备类别', '路由器', '网络路由设备'],
      ['网络/安全设备', '设备类别', '防火墙', '安全防护设备'],
      ['网络/安全设备', '设备类别', '负载均衡', '负载均衡设备'],
      ['网络/安全设备', '设备类别', '无线AP', '无线接入点'],
    ] : [
      ['Common', 'Connection Method', 'SSH', 'Manage the device over SSH'],
      ['Management Entry', 'Management Method', 'Web Management', 'Web entry; defaults to HTTPS/443, or HTTP when port 80 is entered'],
      ['Management Entry', 'SSH Algorithm Profile', 'auto', 'Modern algorithms first, with legacy algorithms supported by the SSH library'],
      ['Management Entry', 'SSH Algorithm Profile', 'modern', 'Strict modern-only policy; older devices may fail to connect'],
      ['Management Entry', 'SSH Algorithm Profile', 'legacy_compat', 'Controlled fallback for group14-sha1, ssh-rsa, AES-CBC and HMAC-SHA1'],
      ['Management Entry', 'SSH Algorithm Profile', 'legacy_break_glass', 'Emergency break-glass mode; may enable group1, ssh-dss, MD5 and RC4. Audit every use'],
      ['Remote Desktop', 'Protocol', 'RDP', 'Windows Remote Desktop; default port 3389'],
      ['Remote Desktop', 'Protocol', 'VNC', 'Virtual Network Computing; default port 5900'],
      ['Remote Desktop', 'Profile Name', 'optional', 'Blank uses RDP or VNC as the profile name'],
      ['Remote Desktop', 'Credential Source', 'inherit asset', 'RDP/VNC use the matching asset credential; bind a different account in the profile after import'],
      ['Remote Desktop', 'RDP Domain', 'CONTOSO', 'Windows AD domain example; leave blank for a local account'],
      ['Remote Desktop', 'RDP Security Mode', 'nla', 'Network Level Authentication; default and recommended'],
      ['Remote Desktop', 'RDP Security Mode', 'any', 'Automatically negotiate a mode supported by client and server'],
      ['Remote Desktop', 'RDP Security Mode', 'tls', 'Use TLS security mode'],
      ['Remote Desktop', 'RDP Security Mode', 'rdp', 'Legacy RDP security mode for older servers only'],
      ['Remote Desktop', 'RDP Certificate SHA-256 Fingerprint', '0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF', '64-character format example only, not a real server fingerprint; use the target server certificate'],
      ['Remote Desktop', 'Clipboard', 'no / yes', 'No disables bidirectional copy/paste; yes enables copying between browser and remote desktop; default is no'],
      ['Common', 'Asset Origin', 'new', 'New device; always imported as staging'],
      ['Common', 'Asset Origin', 'legacy', 'Legacy device; may be imported as production with an exemption reason'],
      ['Server', 'Vendor', 'Linux', 'Linux Server'],
      ['Server', 'Vendor', 'Dell', 'Dell'],
      ['Server', 'Vendor', 'HP', 'HP'],
      ['Server', 'Vendor', 'generic', 'Generic Vendor'],
      ['Server', 'Platform', 'linux', 'Linux (Generic)'],
      ['Server', 'Platform', 'ubuntu', 'Ubuntu'],
      ['Server', 'Platform', 'centos', 'CentOS'],
      ['Server', 'Platform', 'debian', 'Debian'],
      ['Server', 'Platform', 'redhat', 'Red Hat (RHEL)'],
      ['Server', 'Platform', 'windows', 'Windows Server'],
      ['Server', 'Platform', 'esxi', 'VMware ESXi'],
      ...networkVendorRowsEn,
      ...networkPlatformRowsEn,
      ...NETWORK_TOPOLOGY_ROLE_OPTIONS.map(option => ['Network/Security', 'Device Role', option.value, option.label.en]),
      ...TOPOLOGY_FUNCTION_OPTIONS.map(option => ['Common', 'Function', option.value, option.label.en]),
      ...TOPOLOGY_ZONE_OPTIONS.map(option => ['Common', 'Zone', option.value, option.label.en]),
      ['Server', 'Device Category', 'server', 'Server'],
      ['Network/Security', 'Device Category', 'network_device', 'Network Device'],
    ];

    const visibleOptRows = zh
      ? [
        ...optRows.slice(0, 8),
        ...optRows.filter(row => row[0] === '远程桌面'),
        ['管理入口', '浏览器终端', 'Web SSH', 'SSH 只需填一行；导入后同时提供 SSH 终端和 Web SSH，不要另填一行'],
      ]
      : [
        ...optRows.slice(0, 2),
        ['Management Entry', 'Browser Terminal', 'Web SSH', 'One SSH row automatically provides both SSH terminal and Web SSH; do not add another row'],
        ...optRows.slice(2, 8),
        ...optRows.filter(row => row[0] === 'Remote Desktop'),
      ];
    const wsOpt = XLSX.utils.aoa_to_sheet([optHeaders, ...visibleOptRows]);
    wsOpt['!cols'] = [22, 34, 64, 76].map(wch => ({ wch }));
    XLSX.utils.book_append_sheet(wb, wsOpt, zh ? '参数可选值参考' : 'Option Reference');

    XLSX.writeFile(wb, zh ? '资产导入模板.xlsx' : 'asset_import_template.xlsx');
  };

  const typeDisplay = (a: Asset) => typeMeta(a.asset_type).label[zh ? 'zh' : 'en'];

  const categoryDisplay = (a: Asset) => assetCategoryLabel(a.device_category, zh ? 'zh' : 'en');

  const renderAssetCell = (column: AssetColumnKey, a: Asset): React.ReactNode => {
    const onlineStatus = a.online_status || (a.status === 'active' ? 'online' : a.status === 'inactive' ? 'offline' : 'pending');
    const onlineMeta = onlineStatus === 'online'
      ? { label: zh ? '在线' : 'Online', badge: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300', dot: 'bg-emerald-500' }
      : onlineStatus === 'offline'
        ? { label: zh ? '离线' : 'Offline', badge: 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300', dot: 'bg-rose-500' }
        : { label: zh ? '待确认' : 'Pending', badge: 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300', dot: 'bg-amber-400' };
    switch (column) {
      case 'hostname': return <span className="font-bold text-xs text-gray-900 dark:text-white leading-tight">{a.hostname || '—'}</span>;
      case 'asset_tag': return <span className="font-mono text-xs text-gray-600 dark:text-zinc-400">{a.asset_tag || '—'}</span>;
      case 'asset_type': return (
        <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md bg-blue-50 dark:bg-blue-950/40 text-blue-700 dark:text-blue-300 text-[10px] font-semibold">
          {a.asset_type === 'server' ? <Server size={11} /> : <Router size={11} />}
          {typeDisplay(a)}
        </span>
      );
      case 'device_category': return <span className="text-xs text-gray-700 dark:text-zinc-300">{categoryDisplay(a)}</span>;
      case 'device_role': return <span className="text-xs text-gray-600 dark:text-zinc-400">{deviceRoleLabel(a.device_role, zh ? 'zh' : 'en')}</span>;
      case 'site': return (
        <span className="text-xs font-medium text-gray-800 dark:text-zinc-200 truncate block">{a.site_name || a.site_code || '—'}</span>
      );
      case 'rack': return <span className="font-mono text-xs text-gray-600 dark:text-zinc-400">{a.rack || '—'}</span>;
      case 'rack_unit': return <span className="font-mono text-xs text-gray-600 dark:text-zinc-400">{a.rack_unit ? `U${a.rack_unit}` : '—'}</span>;
      case 'status': return (
        <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold ${onlineMeta.badge}`}>
          <span className={`h-1.5 w-1.5 rounded-full ${onlineMeta.dot}`} />
          {onlineMeta.label}
        </span>
      );
      case 'tags': return a.tags?.length ? (
        <div className="flex flex-wrap items-center gap-1 max-w-[200px]">
          {a.tags.slice(0, 3).map(tag => (
            <span key={tag.id} className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[9px] font-semibold whitespace-nowrap" style={{ color: tag.color || '#2563eb', backgroundColor: `${tag.color || '#2563eb'}15` }}>
              <span className="h-1 w-1 rounded-full" style={{ backgroundColor: tag.color || '#2563eb' }} />
              {zh ? (tag.label_zh || tag.label) : tag.label}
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
      case 'lifecycle': return rotatingAssetId === a.id ? (
        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-blue-50 text-blue-700 text-[10px] font-semibold">
          <Loader2 size={10} className="animate-spin" />{zh ? '上收中' : 'Rotating'}
        </span>
      ) : (
        <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold ${
          a.lifecycle_status === 'production' ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300' :
          a.lifecycle_status === 'decommissioned' ? 'bg-gray-100 text-gray-600 dark:bg-zinc-800 dark:text-zinc-400' :
          a.lifecycle_status === 'maintenance' ? 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300' :
          'bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300'
        }`}>
          <span className={`h-1.5 w-1.5 rounded-full ${
            a.lifecycle_status === 'production' ? 'bg-emerald-500' :
            a.lifecycle_status === 'decommissioned' ? 'bg-gray-400' :
            a.lifecycle_status === 'maintenance' ? 'bg-amber-500' :
            'bg-blue-500'
          }`} />
          {LIFECYCLE_STATUSES.find(l => l.value === a.lifecycle_status)?.label[zh ? 'zh' : 'en'] || (zh ? '待投产' : 'Staging')}
        </span>
      );
      case 'created_at': return <span className="text-xs font-mono text-gray-400 tabular-nums">{a.created_at?.replace('T', ' ').slice(0, 19) || '—'}</span>;
      case 'updated_at': return <span className="text-xs font-mono text-gray-400 tabular-nums">{a.updated_at?.replace('T', ' ').slice(0, 19) || '—'}</span>;
    }
  };

  return (
    <div className="flex flex-col h-full overflow-hidden">
      <PageHero
        icon={Package}
        title={zh ? '资产管理' : 'Asset Management'}
        subtitle={zh
          ? '设备台账 · 资产生命周期 · 网络设备导入时通过 SNMP 校准主机名'
          : 'Device inventory and lifecycle · SNMP hostname sync runs during network device import'}
      />

      <div ref={assetScrollContainerRef} className="flex-1 overflow-auto p-5 space-y-4">
        <input ref={fileInputRef} type="file" accept=".xlsx,.xls,.csv" className="hidden" onChange={handleImport} />

        {summaryError && (
          <div role="alert" className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 text-xs ${summaryError.permissionDenied ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-rose-200 bg-rose-50 text-rose-800'}`}>
            <span>{summaryError.message}</span>
            <button type="button" onClick={() => { void fetchSummary(); }} className="rounded-lg border border-current/20 px-3 py-1.5 font-semibold hover:bg-black/5">{zh ? '重试' : 'Retry'}</button>
          </div>
        )}
        {sitesError && (
          <div role="alert" className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 text-xs ${sitesError.permissionDenied ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-rose-200 bg-rose-50 text-rose-800'}`}>
            <span>{sitesError.message}</span>
            <button type="button" onClick={() => { void fetchSites(); }} className="rounded-lg border border-current/20 px-3 py-1.5 font-semibold hover:bg-black/5">{zh ? '重试' : 'Retry'}</button>
          </div>
        )}
        {importJobProgress && (
          <div
            role="status"
            aria-live="polite"
            data-testid="asset-import-job-progress"
            className="flex flex-wrap items-center gap-3 rounded-xl border border-sky-200 bg-sky-50 px-4 py-2.5 text-xs text-sky-800 dark:border-sky-800 dark:bg-sky-950/60 dark:text-sky-200"
          >
            <Loader2 size={14} className="shrink-0 animate-spin" aria-hidden="true" />
            <span className="font-semibold">
              {importJobProgress.total > 0
                ? (zh
                  ? `后台识别中 ${importJobProgress.processed}/${importJobProgress.total}（${importJobPercent}%）`
                  : `Background identification ${importJobProgress.processed}/${importJobProgress.total} (${importJobPercent}%)`)
                : importJobProgress.status === 'pending'
                  ? (zh ? '后台识别排队中…' : 'Background identification queued…')
                  : (zh ? '后台识别中…' : 'Background identification in progress…')}
            </span>
            {importJobProgress.total > 0 && (
              <div className="h-1.5 min-w-[120px] flex-1 overflow-hidden rounded-full bg-sky-100 dark:bg-sky-900" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={importJobPercent} data-testid="asset-import-job-percent">
                <div
                  className="h-full rounded-full bg-sky-500 transition-[width] duration-300"
                  style={{ width: `${importJobPercent}%` }}
                />
              </div>
            )}
            <span className="text-[11px] opacity-80">
              {zh ? '完成后资产列表将自动刷新，可继续其它操作' : 'The asset list refreshes automatically when finished; you can keep working.'}
            </span>
          </div>
        )}

        <AnimatePresence>
          {feedbackMsg && (
            <motion.div
              role={importInProgress && feedbackMsg.type === 'info' ? 'status' : 'alert'}
              aria-live={importInProgress && feedbackMsg.type === 'info' ? 'polite' : 'assertive'}
              initial={{ opacity: 0, y: -12 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -12 }}
              transition={{ duration: 0.25 }}
              className={`fixed right-6 top-20 z-[220] flex w-[min(560px,calc(100vw-2rem))] items-start gap-3 px-4 py-3 rounded-xl border shadow-lg backdrop-blur-sm ${
                feedbackMsg.type === 'success' ? 'bg-emerald-50/95 border-emerald-200 text-emerald-800 dark:bg-emerald-950/90 dark:text-emerald-200 dark:border-emerald-800' :
                feedbackMsg.type === 'warning' ? 'bg-amber-50/95 border-amber-200 text-amber-800 dark:bg-amber-950/90 dark:text-amber-200 dark:border-amber-800' :
                feedbackMsg.type === 'info' ? (importInProgress
                  ? 'bg-slate-50/95 border-slate-200 text-slate-700 dark:bg-zinc-900/95 dark:text-zinc-100 dark:border-zinc-700'
                  : 'bg-blue-50/95 border-blue-200 text-blue-800 dark:bg-blue-950/90 dark:text-blue-200 dark:border-blue-800') :
                'bg-rose-50/95 border-rose-200 text-rose-800 dark:bg-rose-950/90 dark:text-rose-200 dark:border-rose-800'
              }`}
            >
              {feedbackMsg.type === 'success' ? <CheckCircle2 size={18} className="text-emerald-500 shrink-0 mt-0.5" /> :
               feedbackMsg.type === 'warning' ? <AlertTriangle size={18} className="text-amber-500 shrink-0 mt-0.5" /> :
               feedbackMsg.type === 'info' ? (importInProgress || rotatingAssetId
                 ? <Loader2 size={17} className="text-sky-600 dark:text-sky-400 shrink-0 animate-spin mt-0.5" />
                 : <Info size={18} className="text-blue-500 shrink-0 mt-0.5" />) :
               <AlertCircle size={18} className="text-rose-500 shrink-0 mt-0.5" />}
              <div className="flex-1 min-w-0">
                <div className={importInProgress && feedbackMsg.type === 'info' ? 'text-sm font-semibold leading-5' : 'text-sm font-bold'}>
                  {feedbackMsg.text}
                </div>
                {feedbackMsg.description && (
                  <div className="mt-0.5 text-xs font-normal leading-4 text-slate-500 dark:text-zinc-400">
                    {feedbackMsg.description}
                  </div>
                )}
                {importInProgress && feedbackMsg.type === 'info' && (
                  <div
                    className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200/90 dark:bg-zinc-700"
                    aria-hidden="true"
                  >
                    <motion.div
                      className="h-full w-2/5 rounded-full bg-sky-500"
                      initial={{ x: '-100%' }}
                      animate={{ x: '250%' }}
                      transition={{ duration: 1.25, ease: 'easeInOut', repeat: Infinity }}
                    />
                  </div>
                )}
                {feedbackMsg.details?.length ? (
                  <ul className="mt-1 max-h-52 space-y-0.5 overflow-auto text-xs font-normal leading-4 opacity-90">
                    {feedbackMsg.details.map((detail, index) => <li key={`${detail}-${index}`}>{detail}</li>)}
                  </ul>
                ) : null}
              </div>
              <button onClick={() => setFeedbackMsg(null)} className="p-1 rounded-lg hover:bg-black/5 dark:hover:bg-white/10 transition-colors cursor-pointer">
                <X size={14} />
              </button>
            </motion.div>
          )}
        </AnimatePresence>

        {batchTakeoverResults.length > 0 && (
          <div className="rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 bg-white dark:bg-zinc-900/90 shadow-2xs overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 dark:border-zinc-800 bg-gray-50/70 dark:bg-zinc-800/40 px-4 py-3">
              <div>
                <div className="text-xs font-bold text-gray-900 dark:text-white">{zh ? '批量口令上收结果' : 'Batch takeover results'}</div>
                <div className="mt-0.5 text-[11px] text-gray-400">{zh ? '绑定凭据的设备已在任务创建前拦截，不会修改设备口令。' : 'Credential-bound devices are blocked before task creation and will not be modified.'}</div>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs font-semibold">
                {[
                  { key: 'running', label: zh ? '处理中' : 'Running', cls: 'text-blue-600 dark:text-blue-400' },
                  { key: 'completed', label: zh ? '成功' : 'Completed', cls: 'text-emerald-600 dark:text-emerald-400' },
                  { key: 'failed', label: zh ? '失败' : 'Failed', cls: 'text-rose-600 dark:text-rose-400' },
                  { key: 'blocked_credential', label: zh ? '已拦截' : 'Blocked', cls: 'text-amber-600 dark:text-amber-400' },
                ].map(item => {
                  const count = batchTakeoverResults.filter(result => result.status === item.key).length;
                  return <span key={item.key} className={item.cls}>{item.label} {count}</span>;
                })}
              </div>
            </div>
            <div className="max-h-56 overflow-auto divide-y divide-gray-100 dark:divide-zinc-800">
              {batchTakeoverDisplayResults.map(result => {
                const statusMeta = result.status === 'completed'
                  ? { label: zh ? '成功' : 'Completed', cls: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300', Icon: CheckCircle2 }
                  : result.status === 'failed' || result.status === 'error' || result.status === 'timeout'
                    ? { label: result.status === 'timeout' ? (zh ? '超时' : 'Timeout') : (zh ? '失败' : 'Failed'), cls: 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300', Icon: AlertCircle }
                    : result.status === 'blocked_credential'
                      ? { label: zh ? '绑定凭据，未执行' : 'Blocked', cls: 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300', Icon: Lock }
                      : { label: zh ? '处理中' : 'Running', cls: 'bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300', Icon: Loader2 };
                const StatusIcon = statusMeta.Icon;
                return (
                  <div key={result.id} className="flex flex-wrap items-center gap-3 px-4 py-2.5 text-xs">
                    <div className="min-w-[170px] flex-1">
                      <div className="font-bold text-gray-800 dark:text-zinc-200">{result.status === 'blocked_credential' ? (zh ? `${result.device_count || 1} 台设备` : `${result.device_count || 1} devices`) : (result.hostname || result.id)}</div>
                      <div className="font-mono text-xs text-gray-400">{result.status === 'blocked_credential' ? (result.device_names || []).slice(0, 3).join('、') + ((result.device_count || 0) > 3 ? ` +${(result.device_count || 0) - 3}` : '') : (result.management_ip || '—')}</div>
                    </div>
                    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[10px] font-semibold ${statusMeta.cls}`}>
                      <StatusIcon size={12} className={result.status === 'running' ? 'animate-spin' : ''} />
                      {statusMeta.label}
                    </span>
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
          <section
            aria-label={zh ? '手动 SNMP 同步结果' : 'Manual SNMP sync results'}
            className="rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 bg-white dark:bg-zinc-900/90 shadow-2xs overflow-hidden"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 dark:border-zinc-800 bg-gray-50/70 dark:bg-zinc-800/40 px-4 py-3">
              <div>
                <div className="text-xs font-bold text-gray-900 dark:text-white">{zh ? '手动同步结果' : 'Manual sync results'}</div>
                <div className="mt-0.5 text-[11px] text-gray-500 dark:text-zinc-400">
                  {zh ? '主机名和型号分别显示；失败或部分完成的设备会保持勾选，方便再次重试。设备较多时同步会需要更久。' : 'Hostname and model are reported separately. Failed or partial devices remain selected for another retry; larger batches take longer.'}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs font-semibold">
                {([
                  { key: 'synced', label: zh ? '成功' : 'Synced', cls: 'text-emerald-600 dark:text-emerald-400' },
                  { key: 'partial', label: zh ? '部分完成' : 'Partial', cls: 'text-amber-600 dark:text-amber-400' },
                  { key: 'failed', label: zh ? '失败' : 'Failed', cls: 'text-rose-600 dark:text-rose-400' },
                  { key: 'skipped', label: zh ? '跳过' : 'Skipped', cls: 'text-slate-500 dark:text-zinc-400' },
                ] as const).map(item => (
                  <span key={item.key} className={item.cls}>
                    {item.label} {batchSnmpSyncResults.filter(result => result.status === item.key).length}
                  </span>
                ))}
              </div>
            </div>
            <div role="list" className="max-h-72 overflow-auto divide-y divide-gray-100 dark:divide-zinc-800">
              {batchSnmpSyncResults.map(result => {
                const statusMeta = result.status === 'synced'
                  ? { label: zh ? '成功' : 'Synced', cls: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300', Icon: CheckCircle2 }
                  : result.status === 'partial'
                    ? { label: zh ? '部分完成' : 'Partial', cls: 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300', Icon: AlertTriangle }
                    : result.status === 'skipped'
                      ? { label: zh ? '已跳过' : 'Skipped', cls: 'bg-slate-100 text-slate-600 dark:bg-zinc-800 dark:text-zinc-300', Icon: Info }
                      : { label: zh ? '失败' : 'Failed', cls: 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300', Icon: AlertCircle };
                const StatusIcon = statusMeta.Icon;
                const hostname = result.hostname_sync?.hostname || result.hostname || '—';
                const model = result.synced_model || result.detected_model || '';
                const details = [
                  result.message,
                  result.hostname_sync?.error,
                  result.serial_sync?.message,
                  result.rack_sync?.status === 'failed' || result.rack_sync?.status === 'unresolved'
                    ? result.rack_sync.message
                    : '',
                ].filter((detail, index, values): detail is string => Boolean(detail) && values.indexOf(detail) === index);
                return (
                  <div key={result.asset_id} role="listitem" className="flex flex-wrap items-start gap-3 px-4 py-3 text-xs">
                    <div className="min-w-[180px] flex-1">
                      <div className="font-bold text-gray-800 dark:text-zinc-200">{hostname}</div>
                      <div className="mt-0.5 font-mono text-[11px] text-gray-400 dark:text-zinc-500">{result.management_ip || result.asset_id}</div>
                    </div>
                    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-[10px] font-semibold ${statusMeta.cls}`}>
                      <StatusIcon size={12} />
                      {statusMeta.label}
                    </span>
                    <div className="min-w-[180px] flex-1 text-gray-600 dark:text-zinc-300">
                      <div className="font-semibold">{zh ? '型号：' : 'Model: '}{model || (zh ? '未获取' : 'Not detected')}</div>
                      {details.map((detail, index) => (
                        <div key={`${detail}-${index}`} className="mt-0.5 leading-4 text-gray-500 dark:text-zinc-400">{detail}</div>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
            <div className="flex justify-end border-t border-gray-100 px-4 py-2 dark:border-zinc-800">
              <button
                type="button"
                onClick={() => setBatchSnmpSyncResults([])}
                className="rounded-lg px-2 py-1 text-[11px] font-semibold text-gray-500 hover:bg-gray-100 hover:text-gray-700 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
              >
                {zh ? '关闭结果' : 'Dismiss results'}
              </button>
            </div>
          </section>
        )}

        {/* 5-Bento Status Cards */}
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-3.5">
          {([
            {
              key: 'all',
              value: summary ? totalCount : '—',
              label: zh ? '全部资产' : 'All Assets',
              sub: zh ? '全部' : 'ALL',
              Icon: Package,
              pill: 'bg-slate-100 dark:bg-zinc-800 text-slate-700 dark:text-zinc-300 border-slate-200/80 dark:border-zinc-700/80',
              iconBg: 'bg-slate-100 dark:bg-zinc-800 text-slate-600 dark:text-zinc-300',
              activeBorder: 'border-blue-500 ring-2 ring-blue-500/20 shadow-sm',
              filterVal: 'all',
            },
            {
              key: 'critical',
              value: summary ? criticalCount : '—',
              label: zh ? '严重故障' : 'Critical',
              sub: 'P1',
              Icon: Flame,
              pill: 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300 border-rose-200/80 dark:border-rose-900/50',
              iconBg: 'bg-rose-50 dark:bg-rose-950/50 text-rose-600 dark:text-rose-400',
              activeBorder: 'border-rose-500 ring-2 ring-rose-500/20',
              filterVal: 'critical',
              pulse: true,
            },
            {
              key: 'major',
              value: summary ? majorCount : '—',
              label: zh ? '重要问题' : 'Major Issues',
              sub: 'P2',
              Icon: AlertTriangle,
              pill: 'bg-orange-50 text-orange-700 dark:bg-orange-950/40 dark:text-orange-300 border-orange-200/80 dark:border-orange-900/50',
              iconBg: 'bg-orange-50 dark:bg-orange-950/50 text-orange-600 dark:text-orange-400',
              activeBorder: 'border-orange-500 ring-2 ring-orange-500/20',
              filterVal: 'major',
            },
            {
              key: 'warning',
              value: summary ? warningCount : '—',
              label: zh ? '需要关注' : 'Warning',
              sub: 'P3',
              Icon: AlertCircle,
              pill: 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300 border-amber-200/80 dark:border-amber-900/50',
              iconBg: 'bg-amber-50 dark:bg-amber-950/50 text-amber-600 dark:text-amber-400',
              activeBorder: 'border-amber-500 ring-2 ring-amber-500/20',
              filterVal: 'warning',
            },
            {
              key: 'healthy',
              value: summary ? healthyCount : '—',
              label: zh ? '运行正常' : 'Healthy',
              sub: zh ? '正常' : 'OK',
              Icon: CheckCircle2,
              pill: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300 border-emerald-200/80 dark:border-emerald-900/50',
              iconBg: 'bg-emerald-50 dark:bg-emerald-950/50 text-emerald-600 dark:text-emerald-400',
              activeBorder: 'border-emerald-500 ring-2 ring-emerald-500/20',
              filterVal: 'healthy',
            },
          ]).map(c => {
            const isActive = severityFilter === c.filterVal;
            const isEmpty = !summary || c.value === 0;
            const numericValue = typeof c.value === 'number' ? c.value : 0;
            const pct = summary && totalCount > 0 ? Math.round((numericValue / totalCount) * 100) : 0;
            return (
              <button
                key={c.key}
                type="button"
                onClick={() => setSeverityFilter(c.filterVal === 'all' ? 'all' : isActive ? 'all' : c.filterVal)}
                className={`group relative rounded-2xl border p-4 text-left transition-all duration-200 bg-white dark:bg-zinc-900/90 shadow-2xs cursor-pointer ${
                  isActive
                    ? `${c.activeBorder} shadow-sm`
                    : 'border-gray-200/70 dark:border-zinc-800/80 hover:border-gray-300 dark:hover:border-zinc-700 hover:shadow-xs'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-1.5">
                      <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[9px] font-bold tracking-wider uppercase font-mono ${c.pill}`}>
                        {c.sub}
                      </span>
                      <span className="text-xs font-semibold text-gray-500 dark:text-zinc-400">{c.label}</span>
                    </div>
                    <div className="mt-2.5 flex items-baseline gap-2">
                      <span className="text-2xl font-black tabular-nums tracking-tight font-mono text-gray-900 dark:text-white">
                        {c.value}
                      </span>
                      {totalCount > 0 && (
                        <span className="text-xs font-mono text-gray-400">
                          ({pct}%)
                        </span>
                      )}
                    </div>
                  </div>
                  <div className={`flex h-9 w-9 items-center justify-center rounded-xl transition-transform group-hover:scale-105 ${c.iconBg}`}>
                    <c.Icon size={18} className={!isEmpty && (c as any).pulse ? 'animate-pulse' : ''} />
                  </div>
                </div>

                {/* Micro fluid indicator */}
                <div className="mt-3 h-1 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-zinc-800">
                  <div
                    className={`h-full rounded-full transition-all duration-500 ${
                      c.key === 'all' ? 'bg-blue-500' :
                      c.key === 'critical' ? 'bg-rose-500' :
                      c.key === 'major' ? 'bg-orange-500' :
                      c.key === 'warning' ? 'bg-amber-500' :
                      'bg-emerald-500'
                    }`}
                    style={{ width: `${Math.max(numericValue > 0 ? 6 : 0, pct)}%` }}
                  />
                </div>
              </button>
            );
          })}
        </div>

        {/* Main Table Container */}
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
          {/* Search, filters, and actions */}
          <div className="border-b border-gray-100 dark:border-zinc-800 px-4 py-2.5">
            <ListToolbar
              className="2xl:flex-nowrap"
              leadingAction={(
                <button
                  type="button"
                  onClick={openAdd}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-blue-600 text-white text-xs font-semibold hover:bg-blue-700 shadow-2xs transition-all cursor-pointer whitespace-nowrap"
                  title={zh ? '新建' : 'New'}
                >
                  <Plus size={13} />
                  <span>{zh ? '新建' : 'New'}</span>
                </button>
              )}
            >
              <ListSearchInput
                  language={language}
                  className="min-w-[220px] max-w-[320px]"
                  aria-label={zh ? '搜索 IP、主机名、资产编号或序列号' : 'Search IP, hostname, asset tag, or serial'}
                  value={search}
                  onChange={e => setSearch(e.target.value)}
                  placeholder={zh ? '搜索 IP / 主机名 / 资产编号 / 序列号...' : 'Search IP / hostname / tag / serial...'}
                  onClear={() => setSearch('')}
                />

              {([
                { val: typeFilter,   set: setTypeFilter,   label: zh ? '类型' : 'Type',   opts: TYPES.map(t => ({ v: t.value, l: t.label[zh ? 'zh' : 'en'] })) },
                { val: statusFilter, set: setStatusFilter, label: zh ? '状态' : 'Status', opts: [
                  ...STATUSES.map(s => ({ v: s.value, l: s.label[zh ? 'zh' : 'en'] })),
                  { v: 'online', l: zh ? '在线' : 'Online' },
                  { v: 'offline', l: zh ? '离线' : 'Offline' },
                  { v: 'pending', l: zh ? '待确认' : 'Pending' },
                ] },
              ] as const).map(f => (
                <select
                  key={f.label}
                  value={f.val}
                  onChange={e => f.set(e.target.value)}
                  title={f.label}
                  className={`shrink-0 px-3 py-1.5 rounded-xl border text-xs outline-none cursor-pointer transition-all ${
                    f.val !== 'all'
                      ? 'bg-blue-50 border-blue-200 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300 font-semibold'
                      : 'bg-gray-50 dark:bg-zinc-800 border-gray-200/80 dark:border-zinc-700 text-gray-600 dark:text-zinc-300'
                  }`}
                >
                  <option value="all">{f.label}</option>
                  {f.opts.map(o => <option key={o.v} value={o.v}>{o.l}</option>)}
                </select>
              ))}

              <TagFilterDropdown
                allTags={allTags}
                selectedTagIds={tagFilter}
                onChange={setTagFilter}
                language={language}
              />

              <button
                type="button"
                onClick={() => setShowAdvancedFilter(p => !p)}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs font-semibold transition-all cursor-pointer ${
                  showAdvancedFilter || advancedFilterCount > 0
                    ? 'bg-blue-50 border-blue-200 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300'
                    : 'bg-gray-50 dark:bg-zinc-800 border-gray-200/80 dark:border-zinc-700 text-gray-600 dark:text-zinc-300 hover:bg-gray-100'
                }`}
                title={zh ? '高级筛选' : 'Advanced Filters'}
              >
                <SlidersHorizontal size={12} />
                <span>{zh ? '高级筛选' : 'Filters'}</span>
                {advancedFilterCount > 0 && (
                  <span className="h-4 min-w-[16px] inline-flex items-center justify-center rounded-full bg-blue-600 text-white text-[9px] font-bold font-mono">
                    {advancedFilterCount}
                  </span>
                )}
              </button>

              {(hasFilters || severityFilter !== 'all') && (
                <button
                  type="button"
                  onClick={clearAllFilters}
                  className="text-xs font-semibold text-blue-600 hover:underline ml-1 cursor-pointer whitespace-nowrap"
                >
                  {zh ? '重置筛选' : 'Reset'}
                </button>
              )}

              <ColumnSettingsButton
                columns={[...ASSET_COLUMN_DEFS.map(column => ({ key: column.key, label: zh ? column.zh : column.en })), { key: 'actions', label: zh ? '操作' : 'Actions', required: true, isAction: true }]}
                visibleKeys={[...ASSET_COLUMN_DEFS.filter(column => assetColumns[column.key]).map(column => column.key), 'actions']}
                defaultVisibleKeys={[...ASSET_COLUMN_DEFS.filter(column => DEFAULT_ASSET_COLUMNS[column.key]).map(column => column.key), 'actions']}
                onApply={(keys) => setAssetColumns(Object.fromEntries(ASSET_COLUMN_DEFS.map(({ key }) => [key, keys.includes(key)])) as AssetColumnVisibility)}
                language={language}
                label={zh ? '列设置' : 'Columns'}
              />
              <AnimatePresence>
                {selectedIds.size > 0 && (
                  <motion.div
                    initial={{ opacity: 0, scale: 0.95 }}
                    animate={{ opacity: 1, scale: 1 }}
                    exit={{ opacity: 0, scale: 0.95 }}
                    className="flex shrink-0 items-center gap-1.5 pl-2 border-l border-gray-200 dark:border-zinc-700"
                  >
                    <span className="text-xs font-bold text-blue-600 dark:text-blue-400 font-mono px-2 py-0.5 rounded-full bg-blue-50 dark:bg-blue-950/40">
                      {selectedIds.size} {zh ? '已选' : 'selected'}
                    </span>
                    <button
                      type="button"
                      onClick={() => { void handleBatchSnmpSync(); }}
                      disabled={batchSnmpSyncing || batchDeleting}
                      className="flex items-center gap-1 px-2.5 py-1 rounded-xl bg-sky-50 text-sky-700 hover:bg-sky-100 text-xs font-semibold transition-all cursor-pointer whitespace-nowrap disabled:cursor-not-allowed disabled:opacity-55 dark:bg-sky-950/40 dark:text-sky-300 dark:hover:bg-sky-900/60"
                      title={zh ? '重新读取所选设备的 SNMP 主机名和型号' : 'Read SNMP hostnames and models again for selected devices'}
                    >
                      {batchSnmpSyncing
                        ? <Loader2 size={12} className="animate-spin" />
                        : <RefreshCw size={12} />}
                      {batchSnmpSyncing
                        ? (zh ? '同步中…' : 'Syncing…')
                        : (zh ? '手动同步名称/型号' : 'Retry name/model sync')}
                    </button>
                    <button
                      type="button"
                      onClick={requestBatchTakeover}
                      disabled={batchSnmpSyncing || batchDeleting}
                      className="flex items-center gap-1 px-2.5 py-1 rounded-xl bg-blue-50 text-blue-600 hover:bg-blue-100 text-xs font-semibold transition-all cursor-pointer whitespace-nowrap disabled:cursor-not-allowed disabled:opacity-55"
                    >
                      <Shield size={12} />
                      {zh ? '批量上收' : 'Takeover'}
                    </button>
                    <ActionButton icon={Trash2} variant="danger" size="sm" onClick={handleBatchDelete} disabled={batchDeleting || batchSnmpSyncing}>
                      {batchDeleting ? (zh ? '删除中…' : 'Deleting…') : (zh ? '批量删除' : 'Delete selected')}
                    </ActionButton>
                    <button
                      type="button"
                      onClick={clearSel}
                      className="p-1 text-gray-400 hover:text-gray-600 rounded-lg hover:bg-gray-100 cursor-pointer"
                      title={zh ? '清除选择' : 'Clear selection'}
                      aria-label={zh ? '清除选择' : 'Clear selection'}
                      disabled={batchSnmpSyncing}
                    >
                      <X size={12} />
                    </button>
                  </motion.div>
                )}
              </AnimatePresence>

              <div className="flex shrink-0 items-center gap-2">
                <div className="flex items-center gap-1 border-l border-gray-200 dark:border-zinc-700 pl-2">
                  <button
                    type="button"
                    onClick={() => { fetchAssets(); fetchSummary(); }}
                    className="p-1.5 rounded-xl border border-gray-200/80 dark:border-zinc-700 bg-white dark:bg-zinc-800 text-gray-600 dark:text-zinc-300 hover:bg-gray-50 hover:text-blue-600 transition-all cursor-pointer"
                    title={zh ? '刷新' : 'Refresh'}
                    aria-label={zh ? '刷新资产' : 'Refresh assets'}
                  >
                    <RefreshCw size={13} />
                  </button>
                  <button
                    type="button"
                    onClick={handleDownloadTemplate}
                    className="p-1.5 rounded-xl border border-gray-200/80 dark:border-zinc-700 bg-white dark:bg-zinc-800 text-gray-600 dark:text-zinc-300 hover:bg-gray-50 hover:text-blue-600 transition-all cursor-pointer"
                    title={zh ? '下载模板' : 'Template'}
                    aria-label={zh ? '下载模板' : 'Download template'}
                  >
                    <FileText size={13} />
                  </button>
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    className="p-1.5 rounded-xl border border-gray-200/80 dark:border-zinc-700 bg-white dark:bg-zinc-800 text-gray-600 dark:text-zinc-300 hover:bg-gray-50 hover:text-blue-600 transition-all cursor-pointer"
                    title={zh ? '导入' : 'Import'}
                    aria-label={zh ? '导入资产' : 'Import assets'}
                  >
                    <Upload size={13} />
                  </button>
                  <button
                    type="button"
                    onClick={() => setStackModal({ mode: 'import', asset: null })}
                    className="p-1.5 rounded-xl border border-gray-200/80 dark:border-zinc-700 bg-white dark:bg-zinc-800 text-gray-600 dark:text-zinc-300 hover:bg-gray-50 hover:text-blue-600 transition-all cursor-pointer"
                    title={zh ? '堆叠成员导入' : 'Import stack members'}
                    aria-label={zh ? '堆叠成员导入' : 'Import stack members'}
                  >
                    <Layers size={13} />
                  </button>
                </div>
              </div>

              <span className="shrink-0 text-xs font-mono text-gray-400 tabular-nums whitespace-nowrap">
                {zh ? `共 ${total} 条资产` : `${total} assets`}
              </span>
            </ListToolbar>

            <AnimatePresence>
              {showAdvancedFilter && (
                <motion.div
                  initial={{ height: 0, opacity: 0 }}
                  animate={{ height: 'auto', opacity: 1 }}
                  exit={{ height: 0, opacity: 0 }}
                  transition={{ duration: 0.15 }}
                  className="overflow-hidden"
                >
                  <div className="flex flex-wrap items-center gap-2 pt-2.5 mt-2.5 border-t border-gray-100 dark:border-zinc-800">
                    <span className="text-xs font-medium text-gray-400 mr-1">{zh ? '高级筛选:' : 'Filters:'}</span>
                    {([
                      { val: vendorFilter, set: setVendorFilter, label: zh ? '厂商' : 'Vendor', opts: vendorList.map(v => ({ v, l: v })),   hide: !vendorList.length },
                      { val: dcFilter,     set: setDcFilter,     label: zh ? '站点' : 'Site',   opts: dcList.map(d => ({ v: d.value, l: d.label })), hide: !dcList.length },
                      { val: deptFilter,   set: setDeptFilter,   label: zh ? '业务部门' : 'Department', opts: deptList.map(d => ({ v: d, l: d })),  hide: !deptList.length },
                      { val: lifecycleFilter, set: setLifecycleFilter, label: zh ? '生命周期' : 'Lifecycle', opts: LIFECYCLE_STATUSES.map(s => ({ v: s.value, l: s.label[zh ? 'zh' : 'en'] })), hide: false },
                    ] as const).filter(f => !f.hide).map(f => (
                      <select
                        key={f.label}
                        value={f.val}
                        onChange={e => f.set(e.target.value)}
                        title={f.label}
                        className={`px-3 py-1.5 rounded-xl border text-xs outline-none cursor-pointer transition-all ${
                          f.val !== 'all'
                            ? 'bg-blue-50 border-blue-200 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300 font-semibold'
                            : 'bg-gray-50 dark:bg-zinc-800 border-gray-200/80 dark:border-zinc-700 text-gray-600 dark:text-zinc-300'
                        }`}
                      >
                        <option value="all">{f.label}</option>
                        {f.opts.map(o => <option key={o.v} value={o.v}>{o.l}</option>)}
                      </select>
                    ))}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </div>

          <DataTableFrame className="rounded-none border-0 shadow-none">
              <DataTable className="text-xs" exportConfig={{ filename: 'assets', language: zh ? 'zh' : 'en', disabled: loading || displayAssets.length === 0, exportData: exportAssetData }}>
                <thead>
                  <tr className="border-b border-gray-100 dark:border-zinc-800 bg-gray-50/50 dark:bg-zinc-800/40">
                    <th className="w-8 px-3 py-3 text-center">
                      <input type="checkbox" checked={selectedIds.size === displayAssets.length && displayAssets.length > 0} onChange={toggleAll} disabled={batchSnmpSyncing} className="h-3.5 w-3.5 rounded border-gray-300 accent-blue-600 cursor-pointer disabled:cursor-not-allowed" />
                    </th>
                    {visibleAssetColumns.map(column => (
                      <th key={column.key} className={`text-left px-3 py-3 text-[11px] font-bold uppercase tracking-wider text-gray-400 ${column.width}`}>
                        {zh ? column.zh : column.en}
                      </th>
                    ))}
                    <TableActionHeader className="w-24 px-3 py-3 text-[11px] font-bold uppercase tracking-wider text-gray-400 pr-4">{zh ? '操作' : 'Actions'}</TableActionHeader>
                  </tr>
                </thead>
                <tbody>
                  {loading && assets.length === 0 ? (
                    <tr><td colSpan={visibleAssetColumns.length + 2} className="text-center py-20 text-gray-400">
                      <RefreshCw size={18} className="mx-auto mb-2 animate-spin text-blue-500" />
                      <p className="text-xs font-medium">{zh ? '加载资产中...' : 'Loading...'}</p>
                    </td></tr>
                  ) : assetError && displayAssets.length === 0 ? (
                    <tr><td colSpan={visibleAssetColumns.length + 2} className="py-20 text-center text-sm text-rose-600">{assetError.permissionDenied ? (zh ? '无权查看资产列表。' : 'You do not have permission to view the asset list.') : (zh ? '资产列表加载失败，请使用上方按钮重试。' : 'The asset list could not be loaded. Use the retry button above.')}</td></tr>
                  ) : displayAssets.length === 0 ? (
                    <tr><td colSpan={visibleAssetColumns.length + 2} className="py-20">
                      <div className="text-center max-w-lg mx-auto">
                        <div className="relative h-20 w-20 mx-auto mb-4">
                          <div className="absolute inset-0 rounded-2xl bg-blue-50 dark:bg-blue-950/40 flex items-center justify-center">
                            <Package size={32} className="text-blue-500" />
                          </div>
                        </div>
                        <p className="text-base font-bold text-gray-800 dark:text-zinc-200 mb-1">
                          {hasFilters || severityFilter !== 'all' ? (zh ? '暂无匹配当前筛选条件的资产' : 'No assets match the filters') : (zh ? '暂无资产数据' : 'No asset records')}
                        </p>
                        <p className="text-xs text-gray-400 mb-5 leading-relaxed max-w-sm mx-auto">
                          {hasFilters || severityFilter !== 'all' ? (zh ? '请尝试重置筛选或切换严重级别分类' : '添加网络设备和服务器，自动发现拓扑，连接监控系统') : (zh ? '添加网络设备和服务器，自动发现拓扑，连接监控系统' : 'Add devices, discover topology, connect monitoring')}
                        </p>
                        <div className="flex items-center justify-center gap-2 flex-wrap">
                          {hasFilters || severityFilter !== 'all' ? (
                            <button
                              type="button"
                              onClick={clearAllFilters}
                              className="flex items-center gap-1.5 px-4 py-2 rounded-xl bg-blue-600 text-white text-xs font-bold hover:bg-blue-700 shadow-2xs cursor-pointer"
                            >
                              <RefreshCw size={13} />
                              {zh ? '重置所有筛选' : 'Reset All Filters'}
                            </button>
                          ) : (
                            <>
                              <button onClick={openAdd} className="flex items-center gap-1.5 px-4 py-2 rounded-xl bg-blue-600 text-white text-xs font-bold hover:bg-blue-700 shadow-2xs cursor-pointer"><Plus size={13} />{zh ? '新建' : 'New'}</button>
                              <button onClick={() => fileInputRef.current?.click()} className="flex items-center gap-1.5 px-4 py-2 rounded-xl border border-gray-200 dark:border-zinc-700 text-gray-600 dark:text-zinc-300 text-xs font-semibold hover:bg-gray-50 cursor-pointer"><Upload size={12} />{zh ? '导入 Excel' : 'Import Excel'}</button>
                            </>
                          )}
                        </div>
                      </div>
                    </td></tr>
                  ) : (() => {
                    const renderAssetRow = (a: Asset) => {
                    const sel = selectedIds.has(a.id);
                    const isDrawerTarget = drawerAsset?.id === a.id;

                    return (
                      <tr
                        key={a.id}
                        data-selected={sel || isDrawerTarget || undefined}
                        aria-selected={sel || isDrawerTarget}
                        onClick={() => setDrawerAsset(a)}
                        className={`border-b border-gray-100 dark:border-zinc-800 cursor-pointer transition-colors ${sel ? 'bg-blue-50/50 dark:bg-blue-950/20' : isDrawerTarget ? 'bg-gray-50 dark:bg-zinc-800/40' : 'hover:bg-gray-50/70 dark:hover:bg-zinc-800/30'}`}
                      >
                        <td className="px-3 py-2.5 text-right" onClick={e => e.stopPropagation()}>
                          <input type="checkbox" checked={sel} onChange={() => toggle(a.id)} disabled={batchSnmpSyncing} className="h-3.5 w-3.5 rounded border-gray-300 accent-blue-600 cursor-pointer disabled:cursor-not-allowed" />
                        </td>
                        {visibleAssetColumns.map(column => (
                          <td key={column.key} className="px-3 py-2.5 text-xs">
                            {renderAssetCell(column.key, a)}
                          </td>
                        ))}
                        <TableActionCell className="px-3 py-2.5 whitespace-nowrap" onClick={e => e.stopPropagation()}>
                          <ActionIconGroup label={zh ? '资产操作' : 'Asset actions'}>
                            {a.management_ip && a.connection_method?.toLowerCase() === 'ssh' &&
                              (currentUser?.role === 'Operator' || currentUser?.role === 'Administrator') && (
                              <ActionIconButton
                                icon={Terminal}
                                label={zh ? '特权本地 SSH' : 'Privileged local SSH'}
                                onClick={() => void launchAssetTerminal({
                                  accessLevel: 'admin',
                                  device: { hostname: a.hostname, ip_address: a.management_ip, management_port: Number(a.management_port || 22) || 22 },
                                })}
                              />
                            )}
                            {a.asset_type === 'network_device' && (
                              <ActionIconButton
                                icon={Layers}
                                label={zh ? '堆叠成员' : 'Stack members'}
                                onClick={() => setStackModal({ mode: 'members', asset: a })}
                              />
                            )}
                            <ActionIconButton icon={Copy} label={zh ? '复制' : 'Copy'} variant="accent" onClick={() => openCopy(a)} />
                            <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => openEdit(a)} />
                            <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setDeleteError(null); setDeleteTarget(a); }} />
                          </ActionIconGroup>
                        </TableActionCell>
                      </tr>
                    );
                    };
                    if (!shouldVirtualizeAssets) {
                      return displayAssets.map(renderAssetRow);
                    }
                    const virtualItems = assetRowVirtualizer.getVirtualItems();
                    const paddingTop = virtualItems.length > 0 ? virtualItems[0].start : 0;
                    const paddingBottom = virtualItems.length > 0
                      ? Math.max(0, assetRowVirtualizer.getTotalSize() - virtualItems[virtualItems.length - 1].end)
                      : 0;
                    return (
                      <>
                        {paddingTop > 0 && (
                          <tr aria-hidden="true">
                            <td colSpan={visibleAssetColumns.length + 2} style={{ height: `${paddingTop}px`, padding: 0, border: 0 }} />
                          </tr>
                        )}
                        {virtualItems.map((vItem) => {
                          const row = displayAssets[vItem.index];
                          return row ? renderAssetRow(row) : null;
                        })}
                        {paddingBottom > 0 && (
                          <tr aria-hidden="true">
                            <td colSpan={visibleAssetColumns.length + 2} style={{ height: `${paddingBottom}px`, padding: 0, border: 0 }} />
                          </tr>
                        )}
                      </>
                    );
                  })()}
                </tbody>
              </DataTable>
            </DataTableFrame>

            {/* Bottom Pagination */}
            <Pagination
              currentPage={page}
              totalItems={total}
              onPageChange={setPage}
              itemsPerPage={pageSize}
              onItemsPerPageChange={setPageSize}
              language={language}
              alwaysVisible
            />
          </div>

          {terminalSession && (
            <motion.div
              className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-sm"
              initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
              onClick={() => setTerminalSession(null)}
            >
              <motion.div
                className="bg-[#0b1220] rounded-2xl w-[900px] max-w-[95vw] h-[560px] border border-white/10 shadow-2xl flex flex-col overflow-hidden"
                onClick={(e) => e.stopPropagation()}
                initial={{ scale: 0.98, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} exit={{ scale: 0.98, opacity: 0 }}
              >
                <div className="h-10 border-b border-white/10 px-3 flex items-center justify-between text-white/80 text-xs">
                  <div className="font-semibold">{terminalSession.title}</div>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => void launchAssetTerminal(terminalSession)}
className="text-[10px] bg-emerald-500/20 text-emerald-400 px-2 py-0.5 rounded-lg hover:bg-emerald-500/30 transition-all flex items-center gap-1 cursor-pointer"
                    >
                      <MonitorSpeaker size={10} />
                      {(() => {
                        const app = getLocalTerminalConfig().app;
                        const appName = TERMINAL_APP_LABELS[app] || 'Terminal';
                        return zh ? `${appName} 调起` : `Launch ${appName}`;
                      })()}
                    </button>
                    <button onClick={() => setTerminalSession(null)} className="text-white/50 hover:text-white ml-2 cursor-pointer"><X size={14} /></button>
                  </div>
                </div>
                <div className="flex-1 bg-black/20 relative overflow-hidden">
                  <div
                    ref={el => el && initTerminal(el, 'asset-terminal')}
                    className="absolute inset-0 p-2"
                  />
                </div>
                <div className="h-12 border-t border-white/10 px-3 flex items-center gap-2">
                  <input
                    value={terminalInput}
                    onChange={(e) => setTerminalInput(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter') sendTerminalInput(); }}
                    placeholder={zh ? '输入命令并回车' : 'Type command and press Enter'}
                    className="flex-1 h-8 bg-black/30 border border-white/15 rounded-lg px-2 text-xs text-white outline-none"
                  />
                  <button onClick={sendTerminalInput} className="h-8 px-3 rounded-lg bg-blue-600 text-white text-xs font-bold hover:bg-blue-700 cursor-pointer">{zh ? '发送' : 'Send'}</button>
                </div>
              </motion.div>
            </motion.div>
          )}
        </div>

      {/* Drawer */}
      <AssetDetailDrawer
        isOpen={!!drawerAsset}
        onClose={() => setDrawerAsset(null)}
        drawerAsset={drawerAsset}
        language={language}
      />

      {/* Delete Confirmation */}
      {showBatchTakeoverConfirm && (
        <div className="fixed inset-0 z-[230] flex items-center justify-center p-4">
          <div className="absolute inset-0 bg-slate-950/45 backdrop-blur-sm" onClick={() => setShowBatchTakeoverConfirm(false)} />
          <motion.div
            ref={batchTakeoverDialogRef}
            role="alertdialog"
            aria-modal="true"
            aria-labelledby={batchTakeoverDialogTitleId}
            aria-describedby={batchTakeoverDialogDescriptionId}
            initial={{ opacity: 0, scale: 0.96, y: 8 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            className="nx-form-dialog-surface relative w-full max-w-md p-5 shadow-2xl"
          >
            <div className="flex items-start gap-3">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-cyan-50 text-cyan-600"><Shield size={18} /></div>
              <div>
                <h3 id={batchTakeoverDialogTitleId} className="text-base font-bold">{zh ? '确认批量口令上收' : 'Confirm batch takeover'}</h3>
                <p id={batchTakeoverDialogDescriptionId} className="mt-1 text-xs leading-5 text-[var(--ui-fg-muted)]">{zh ? `将检查并处理已选择的 ${selectedIds.size} 台资产。已绑定凭据的设备会自动跳过，不会修改设备口令。` : `The selected ${selectedIds.size} asset(s) will be checked and processed. Credential-bound devices will be skipped without changing their passwords.`}</p>
              </div>
            </div>
            <div className="mt-4 rounded-xl border border-[var(--ui-border)] bg-[var(--ui-accent-subtle)] px-3 py-2 text-[11px] leading-5 text-[var(--ui-fg)]">
              {zh ? '未绑定凭据的设备才会进入后台上收，并在下方显示逐设备结果。' : 'Only unbound devices enter the background takeover task; per-device results will appear below.'}
            </div>
            <div className="nx-form-dialog-footer -mx-5 -mb-5 mt-5 flex justify-end gap-2 px-5 py-3">
              <button type="button" data-batch-takeover-cancel onClick={() => setShowBatchTakeoverConfirm(false)} className="nx-dialog-action-secondary rounded-xl border px-4 py-2 text-sm font-semibold">{zh ? '取消' : 'Cancel'}</button>
              <button type="button" onClick={() => { setShowBatchTakeoverConfirm(false); void handleBatchTakeover(); }} className="nx-dialog-action-primary inline-flex items-center gap-1.5 rounded-xl border px-4 py-2 text-sm font-semibold"><Shield size={14} />{zh ? '确认上收' : 'Start takeover'}</button>
            </div>
          </motion.div>
        </div>
      )}

      <DeleteConfirmModal
        isOpen={!!deleteTarget}
        onClose={() => { setDeleteTarget(null); setDeleteError(null); }}
        deleteTarget={deleteTarget}
        handleDelete={handleDelete}
        error={deleteError}
        language={language}
      />

      {/* Terminal Access */}
      <TerminalAccessModal
        isOpen={!!terminalTarget}
        onClose={() => setTerminalTarget(null)}
        terminalTarget={terminalTarget}
        terminalAccessLevel={terminalAccessLevel}
        setTerminalAccessLevel={setTerminalAccessLevel}
        approvalData={approvalData}
        setApprovalData={setApprovalData}
        terminalReason={terminalReason}
        setTerminalReason={setTerminalReason}
        terminalRequesting={terminalRequesting}
        systemInfo={systemInfo}
        requestTerminalAccess={requestTerminalAccess}
        setIsApproved={setIsApproved}
        language={language}
      />

      {localTerminalMfa && (
        <DeviceMfaModal
          isZh={zh}
          target={{ device: localTerminalMfa.target.device, appType: 'xshell', identity: 'privileged' }}
          fixedPin={localTerminalMfa.fixedPin}
          dynamicCode={localTerminalMfa.code}
          showFixedPin={localTerminalMfa.visible}
          onFixedPinChange={(fixedPin) => setLocalTerminalMfa({ ...localTerminalMfa, fixedPin })}
          onDynamicCodeChange={(code) => setLocalTerminalMfa({ ...localTerminalMfa, code })}
          onToggleFixedPin={() => setLocalTerminalMfa({ ...localTerminalMfa, visible: !localTerminalMfa.visible })}
          onClose={() => setLocalTerminalMfa(null)}
          onVerify={() => void launchAssetTerminal(localTerminalMfa.target, localTerminalMfa)}
        />
      )}

      {/* Create/Edit Asset Modal */}
      <AssetModal
        isOpen={showModal}
        onClose={() => setShowModal(false)}
        isEditMode={!!editingAsset}
        editingAsset={editingAsset}
        form={form}
        setForm={setForm}
        saving={saving}
        modalError={modalError}
        setModalError={setModalError}
        showEnableSecret={showEnableSecret}
        setShowEnableSecret={setShowEnableSecret}
        showProductionConfirm={showProductionConfirm}
        setShowProductionConfirm={setShowProductionConfirm}
        handleSave={handleSave}
        doSave={doSave}
        language={language}
        setFeedbackMsg={setFeedbackMsg}
        allTags={allTags}
      />

      {/* Asset Import Validation Modal */}
      <AssetImportValidationModal
        isOpen={showValidationModal}
        onClose={() => setShowValidationModal(false)}
        language={language}
        missingRacks={missingRacks}
        existingRacks={allRacks}
        onConfirm={handleValidationConfirm}
        saving={validationModalSaving}
      />

      {stackModal && (
        <StackMembersModal
          mode={stackModal.mode}
          asset={stackModal.asset}
          language={language}
          onClose={() => setStackModal(null)}
          onChanged={() => { void fetchAssets(); }}
        />
      )}
    </div>
  );
};

export default AssetManagementTab;
