import type { Device } from '../types';
import { resolveRouteModule } from './licenseModules';

export type TopologyQuickOpRole = 'Viewer' | 'Operator' | 'Administrator';
export type TopologyQuickOpSideEffect = 'readonly' | 'controlled_entry';
export type TopologyQuickOpId =
  | 'asset_details'
  | 'interfaces'
  | 'neighbors'
  | 'monitoring'
  | 'alerts'
  | 'ssh_terminal'
  | 'configuration'
  | 'config_backup'
  | 'diagnostics';

export type TopologyQuickOpModuleKey =
  | 'cmdb'
  | 'topology'
  | 'monitoring'
  | 'terminal_basic'
  | 'config_basic'
  | 'automation'
  | 'ipam';

export interface TopologyQuickOpTarget {
  /** Safe SPA route path including strictly sanitized query parameters (stable device ID only). */
  path: string;
  /** Base SPA pathname without query string (matches src/domain/licenseModules.ts). */
  routePath: string;
  /** Strictly non-sensitive query parameter map. */
  query: Readonly<Record<string, string>>;
  /** Stable device identifier passed to target module. */
  deviceId: string;
  /** Non-sensitive navigation state payload. */
  navState: Readonly<{
    deviceId: string;
    section: TopologyQuickOpId;
    source: 'topology';
    isUnmanaged: boolean;
  }>;
  /** Always false: opening quick-ops or navigating MUST NEVER auto-execute commands or probes. */
  autoExecute: false;
  /** Hint for callers that open terminal workspace in a separate tab. */
  openInNewTab: boolean;
}

export interface TopologyQuickOpActionDefinition {
  id: TopologyQuickOpId;
  labelZh: string;
  labelEn: string;
  targetModule: TopologyQuickOpModuleKey;
  routePath: string;
  minRole: TopologyQuickOpRole;
  requiresManaged: boolean;
  sideEffect: TopologyQuickOpSideEffect;
  buildTarget: (device: Pick<Device, 'id' | 'is_unmanaged'>) => TopologyQuickOpTarget;
}

export interface TopologyQuickOpResolvedAction {
  id: TopologyQuickOpId;
  labelZh: string;
  labelEn: string;
  targetModule: TopologyQuickOpModuleKey;
  minRole: TopologyQuickOpRole;
  requiresManaged: boolean;
  sideEffect: TopologyQuickOpSideEffect;
  target: TopologyQuickOpTarget;
}

export interface ResolveTopologyQuickOpsParams {
  device: Pick<Device, 'id' | 'is_unmanaged' | 'connected_device_ids'> | null | undefined;
  userRole?: string | null;
  hasModule: (moduleKey: string) => boolean;
  allowedDeviceIds?: ReadonlySet<string> | readonly string[] | null;
}

export interface ResolveTopologyQuickOpsResult {
  actions: TopologyQuickOpResolvedAction[];
  isUnmanaged: boolean;
  outOfScope: boolean;
  unauthorizedRole: boolean;
}

export interface TopologyZoomTransform {
  x: number;
  y: number;
  k: number;
}

export interface TopologyReturnTagCondition {
  key: string;
  operator?: string;
  value?: string;
}

export interface TopologyReturnTagGroup {
  id?: string;
  operator?: string;
  conditions: TopologyReturnTagCondition[];
}

export interface TopologyReturnTagFilter {
  groups: TopologyReturnTagGroup[];
}

export interface TopologyReturnContext {
  siteFilter: string;
  searchTerm: string;
  tagFilter: TopologyReturnTagFilter | null;
  viewMode: string;
  sitePresentation?: 'full' | 'grouped';
  zoomTransform: TopologyZoomTransform | null;
  selectedDeviceId: string | null;
  selectedLinkKey: string | null;
  timestamp: number;
  sourceActionId?: TopologyQuickOpId;
}

export interface TopologyReturnContextInput {
  siteFilter?: string | null;
  searchTerm?: string | null;
  tagFilter?: unknown;
  viewMode?: string | null;
  sitePresentation?: 'full' | 'grouped' | string | null;
  zoomTransform?: Partial<TopologyZoomTransform> | null;
  selectedDeviceId?: string | null;
  selectedLinkKey?: string | null;
  timestamp?: number;
  sourceActionId?: TopologyQuickOpId;
}

export interface TopologyReturnValidationNotice {
  code: 'target_unavailable' | 'link_unavailable' | 'selection_unavailable';
  zh: string;
  en: string;
  message: string;
}

export interface TopologyReturnValidationResult {
  selectedDeviceId: string | null;
  selectedLinkKey: string | null;
  deviceCleared: boolean;
  linkCleared: boolean;
  notice: TopologyReturnValidationNotice | null;
}

const ROLE_LEVELS: Readonly<Record<TopologyQuickOpRole, number>> = {
  Viewer: 1,
  Operator: 2,
  Administrator: 3,
};

const FORBIDDEN_SECRET_KEY_RE =
  /(pass(word)?|pwd|secret|token|community|credential|auth|cookie|bearer|private[_-]?key|api[_-]?key|snmp_comm|enable_pass)/i;

const FORBIDDEN_SECRET_VALUE_RE =
  /(?:^|[\s?&;])(?:password|passwd|pwd|secret|token|snmp_community|community|authorization|bearer|api_key|private_key)\s*[:=]/i;

const RETURN_CONTEXT_STORAGE_PREFIX = 'nexora.topology.quickops.return.v1';
const DEFAULT_RETURN_CONTEXT_TTL_MS = 30 * 60 * 1000;

const inMemoryReturnContexts = new Map<string, TopologyReturnContext>();

export function normalizeTopologyQuickOpRole(role?: string | null): TopologyQuickOpRole | null {
  const normalized = String(role || '').trim().toLowerCase();
  if (normalized === 'administrator' || normalized === 'admin') return 'Administrator';
  if (normalized === 'operator') return 'Operator';
  if (normalized === 'viewer') return 'Viewer';
  return null;
}

export function hasTopologyQuickOpRole(
  userRole: string | null | undefined,
  minRole: TopologyQuickOpRole,
): boolean {
  const resolved = normalizeTopologyQuickOpRole(userRole);
  if (!resolved) return false;
  return ROLE_LEVELS[resolved] >= ROLE_LEVELS[minRole];
}

export function isUnmanagedTopologyDevice(
  device: Pick<Device, 'id' | 'is_unmanaged'> | null | undefined,
): boolean {
  if (!device) return false;
  if (device.is_unmanaged === true) return true;
  const id = String(device.id || '').trim();
  return id.startsWith('unmanaged::');
}

function sanitizeStableId(rawId: unknown): string {
  const cleaned = String(rawId ?? '').trim();
  if (!cleaned) {
    throw new Error('Quick-ops target requires a non-empty stable device ID');
  }
  if (cleaned.length > 256 || /[\r\n\0]/.test(cleaned) || FORBIDDEN_SECRET_VALUE_RE.test(cleaned)) {
    throw new Error('Quick-ops target device ID failed safety validation');
  }
  return cleaned;
}

function sanitizeSafeQuery(entries: Record<string, string>): Readonly<Record<string, string>> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(entries)) {
    const k = String(key || '').trim();
    const v = String(value ?? '').trim();
    if (!k || !v) continue;
    if (FORBIDDEN_SECRET_KEY_RE.test(k) || FORBIDDEN_SECRET_VALUE_RE.test(v)) {
      throw new Error(`Forbidden sensitive field rejected in quick-ops query: ${k}`);
    }
    out[k] = v;
  }
  return Object.freeze(out);
}

function buildQuickOpTarget(
  routePath: string,
  section: TopologyQuickOpId,
  device: Pick<Device, 'id' | 'is_unmanaged'>,
  options: { extraQuery?: Record<string, string>; openInNewTab?: boolean } = {},
): TopologyQuickOpTarget {
  const deviceId = sanitizeStableId(device.id);
  const query = sanitizeSafeQuery({
    device_id: deviceId,
    ...(options.extraQuery || {}),
  });
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    params.set(key, value);
  }
  const qs = params.toString();
  const path = qs ? `${routePath}?${qs}` : routePath;
  return Object.freeze({
    path,
    routePath,
    query,
    deviceId,
    navState: Object.freeze({
      deviceId,
      section,
      source: 'topology' as const,
      isUnmanaged: isUnmanagedTopologyDevice(device),
    }),
    autoExecute: false as const,
    openInNewTab: Boolean(options.openInNewTab),
  });
}

/**
 * Authoritative first-batch quick-ops registry per Plan §5.2 TOPO-PR06.
 * Every targetModule matches src/domain/licenseModules.ts (resolveRouteModule).
 * Controlled entrypoints ONLY navigate to existing guarded pages and NEVER auto-execute.
 */
export const TOPOLOGY_QUICK_OPS_ACTIONS: readonly TopologyQuickOpActionDefinition[] = Object.freeze([
  {
    id: 'asset_details',
    labelZh: '资产详情',
    labelEn: 'Asset details',
    targetModule: 'cmdb',
    routePath: '/assets/network-devices',
    minRole: 'Viewer',
    requiresManaged: true,
    sideEffect: 'readonly',
    buildTarget: (device) => buildQuickOpTarget('/assets/network-devices', 'asset_details', device),
  },
  {
    id: 'interfaces',
    labelZh: '接口列表',
    labelEn: 'Interfaces',
    targetModule: 'cmdb',
    routePath: '/cmdb/interfaces',
    minRole: 'Viewer',
    requiresManaged: true,
    sideEffect: 'readonly',
    buildTarget: (device) => buildQuickOpTarget('/cmdb/interfaces', 'interfaces', device),
  },
  {
    id: 'neighbors',
    labelZh: '邻居视图',
    labelEn: 'Neighbors',
    targetModule: 'topology',
    routePath: '/monitor/topology',
    minRole: 'Viewer',
    requiresManaged: false,
    sideEffect: 'readonly',
    buildTarget: (device) =>
      buildQuickOpTarget('/monitor/topology', 'neighbors', device, {
        extraQuery: { focus: 'neighbors' },
      }),
  },
  {
    id: 'monitoring',
    labelZh: '监控上下文',
    labelEn: 'Monitoring',
    targetModule: 'monitoring',
    routePath: '/monitor/telemetry',
    minRole: 'Viewer',
    requiresManaged: true,
    sideEffect: 'readonly',
    buildTarget: (device) => buildQuickOpTarget('/monitor/telemetry', 'monitoring', device),
  },
  {
    id: 'alerts',
    labelZh: '告警上下文',
    labelEn: 'Alerts',
    targetModule: 'monitoring',
    routePath: '/alerts/desk',
    minRole: 'Viewer',
    requiresManaged: true,
    sideEffect: 'readonly',
    buildTarget: (device) => buildQuickOpTarget('/alerts/desk', 'alerts', device),
  },
  {
    id: 'ssh_terminal',
    labelZh: 'SSH 终端',
    labelEn: 'SSH / Terminal',
    targetModule: 'terminal_basic',
    routePath: '/access/workspace',
    minRole: 'Operator',
    requiresManaged: true,
    sideEffect: 'controlled_entry',
    buildTarget: (device) =>
      buildQuickOpTarget('/access/workspace', 'ssh_terminal', device, {
        openInNewTab: true,
      }),
  },
  {
    id: 'configuration',
    labelZh: '配置管理',
    labelEn: 'Configuration',
    targetModule: 'automation',
    routePath: '/config/templates',
    minRole: 'Operator',
    requiresManaged: true,
    sideEffect: 'controlled_entry',
    buildTarget: (device) => buildQuickOpTarget('/config/templates', 'configuration', device),
  },
  {
    id: 'config_backup',
    labelZh: '配置备份',
    labelEn: 'Config backup',
    targetModule: 'config_basic',
    routePath: '/config/backup',
    minRole: 'Operator',
    requiresManaged: true,
    sideEffect: 'controlled_entry',
    buildTarget: (device) => buildQuickOpTarget('/config/backup', 'config_backup', device),
  },
  {
    id: 'diagnostics',
    labelZh: 'SNMP 诊断',
    labelEn: 'Diagnostics',
    targetModule: 'monitoring',
    routePath: '/monitor/snmp-walk',
    minRole: 'Operator',
    requiresManaged: true,
    sideEffect: 'controlled_entry',
    buildTarget: (device) => buildQuickOpTarget('/monitor/snmp-walk', 'diagnostics', device),
  },
]);

function toAllowedIdSet(
  allowedDeviceIds?: ReadonlySet<string> | readonly string[] | null,
): ReadonlySet<string> | null {
  if (allowedDeviceIds == null) return null;
  if (allowedDeviceIds instanceof Set) return allowedDeviceIds;
  return new Set(allowedDeviceIds);
}

function isDeviceWithinScope(
  device: Pick<Device, 'id' | 'is_unmanaged' | 'connected_device_ids'>,
  allowedSet: ReadonlySet<string> | null,
  isUnmanaged: boolean,
): boolean {
  if (allowedSet === null) return true;
  if (allowedSet.size === 0) return false;
  if (allowedSet.has(device.id)) return true;
  if (isUnmanaged) {
    const connected = device.connected_device_ids;
    if (Array.isArray(connected) && connected.length > 0) {
      return connected.some((id) => allowedSet.has(id));
    }
    return false;
  }
  return false;
}

/**
 * Filter quick-ops strictly by:
 * 1. Valid device & stable ID
 * 2. Device authorization scope (`allowedDeviceIds`)
 * 3. Role hierarchy (`Viewer` < `Operator` < `Administrator`)
 * 4. Managed vs unmanaged status
 * 5. Active module license (`hasModule` checked against both action.targetModule and resolveRouteModule)
 */
export function resolveTopologyQuickOpsActions(
  params: ResolveTopologyQuickOpsParams,
): ResolveTopologyQuickOpsResult {
  const { device, userRole, hasModule, allowedDeviceIds } = params;
  if (!device || !String(device.id || '').trim()) {
    return {
      actions: [],
      isUnmanaged: false,
      outOfScope: true,
      unauthorizedRole: false,
    };
  }

  const isUnmanaged = isUnmanagedTopologyDevice(device);
  const resolvedRole = normalizeTopologyQuickOpRole(userRole);
  if (!resolvedRole) {
    return {
      actions: [],
      isUnmanaged,
      outOfScope: false,
      unauthorizedRole: true,
    };
  }

  const allowedSet = toAllowedIdSet(allowedDeviceIds);
  if (!isDeviceWithinScope(device, allowedSet, isUnmanaged)) {
    return {
      actions: [],
      isUnmanaged,
      outOfScope: true,
      unauthorizedRole: false,
    };
  }

  const resolved: TopologyQuickOpResolvedAction[] = [];
  for (const action of TOPOLOGY_QUICK_OPS_ACTIONS) {
    if (action.requiresManaged && isUnmanaged) continue;
    if (!hasTopologyQuickOpRole(resolvedRole, action.minRole)) continue;
    const routeModule = resolveRouteModule(action.routePath);
    if (!hasModule(action.targetModule)) continue;
    if (routeModule && routeModule !== action.targetModule && !hasModule(routeModule)) continue;

    try {
      const target = action.buildTarget(device);
      resolved.push({
        id: action.id,
        labelZh: action.labelZh,
        labelEn: action.labelEn,
        targetModule: action.targetModule,
        minRole: action.minRole,
        requiresManaged: action.requiresManaged,
        sideEffect: action.sideEffect,
        target,
      });
    } catch {
      // Fail closed if device ID or payload violates safety checks.
      continue;
    }
  }

  return {
    actions: resolved,
    isUnmanaged,
    outOfScope: false,
    unauthorizedRole: false,
  };
}

// ---------------------------------------------------------------------------
// Return-Context Snapshot, Restore & Target Validation (No Secrets Persisted)
// ---------------------------------------------------------------------------

function hashScopeIdentity(identity?: string | null): string {
  const raw = String(identity || '').trim() || 'anonymous';
  let h1 = 0x811c9dc5;
  let h2 = 0x9e3779b9;
  for (let i = 0; i < raw.length; i += 1) {
    const code = raw.charCodeAt(i);
    h1 = Math.imul(h1 ^ code, 0x01000193);
    h2 = Math.imul(h2 ^ (code + i), 0x85ebca6b);
  }
  return `${(h1 >>> 0).toString(36)}-${(h2 >>> 0).toString(36)}`;
}

function getReturnContextStorageKey(userIdentity?: string | null): string {
  return `${RETURN_CONTEXT_STORAGE_PREFIX}.${hashScopeIdentity(userIdentity)}`;
}

function sanitizeSafeText(value: unknown, fallback = '', maxLen = 256): string {
  if (typeof value !== 'string') return fallback;
  const trimmed = value.trim();
  if (!trimmed || trimmed.length > maxLen || FORBIDDEN_SECRET_VALUE_RE.test(trimmed)) {
    return fallback;
  }
  return trimmed;
}

function sanitizeOptionalId(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed || trimmed.length > 512 || /[\r\n\0]/.test(trimmed) || FORBIDDEN_SECRET_VALUE_RE.test(trimmed)) {
    return null;
  }
  return trimmed;
}

function sanitizeZoomTransform(value: unknown): TopologyZoomTransform | null {
  if (!value || typeof value !== 'object') return null;
  const raw = value as Partial<TopologyZoomTransform>;
  if (
    typeof raw.x !== 'number' || !Number.isFinite(raw.x)
    || typeof raw.y !== 'number' || !Number.isFinite(raw.y)
    || typeof raw.k !== 'number' || !Number.isFinite(raw.k) || raw.k <= 0
  ) {
    return null;
  }
  return { x: raw.x, y: raw.y, k: raw.k };
}

function sanitizeTagFilter(value: unknown): TopologyReturnTagFilter | null {
  if (!value || typeof value !== 'object') return null;
  const groupsRaw = (value as { groups?: unknown }).groups;
  if (!Array.isArray(groupsRaw)) return null;
  const groups: TopologyReturnTagGroup[] = [];
  for (const group of groupsRaw.slice(0, 20)) {
    if (!group || typeof group !== 'object') continue;
    const g = group as Record<string, unknown>;
    const conditionsRaw = Array.isArray(g.conditions) ? g.conditions : [];
    const conditions: TopologyReturnTagCondition[] = [];
    for (const cond of conditionsRaw.slice(0, 50)) {
      if (!cond || typeof cond !== 'object') continue;
      const c = cond as Record<string, unknown>;
      const key = sanitizeSafeText(c.key, '', 128);
      if (!key || FORBIDDEN_SECRET_KEY_RE.test(key)) continue;
      const item: TopologyReturnTagCondition = { key };
      const operator = sanitizeSafeText(c.operator, '', 32);
      if (operator) item.operator = operator;
      const val = sanitizeSafeText(c.value, '', 256);
      if (val) item.value = val;
      conditions.push(item);
    }
    const cleanGroup: TopologyReturnTagGroup = { conditions };
    const id = sanitizeSafeText(g.id, '', 64);
    if (id) cleanGroup.id = id;
    const operator = sanitizeSafeText(g.operator, '', 32);
    if (operator) cleanGroup.operator = operator;
    groups.push(cleanGroup);
  }
  return { groups };
}

function sanitizeReturnContext(input: TopologyReturnContextInput): TopologyReturnContext {
  const sitePresentation =
    input.sitePresentation === 'full' || input.sitePresentation === 'grouped'
      ? input.sitePresentation
      : undefined;
  const timestamp =
    typeof input.timestamp === 'number' && Number.isFinite(input.timestamp) && input.timestamp > 0
      ? input.timestamp
      : Date.now();
  const validActionIds = new Set<string>(TOPOLOGY_QUICK_OPS_ACTIONS.map((a) => a.id));
  const sourceActionId =
    input.sourceActionId && validActionIds.has(input.sourceActionId)
      ? input.sourceActionId
      : undefined;

  const clean: TopologyReturnContext = {
    siteFilter: sanitizeSafeText(input.siteFilter, 'all', 128),
    searchTerm: sanitizeSafeText(input.searchTerm, '', 256),
    tagFilter: sanitizeTagFilter(input.tagFilter),
    viewMode: sanitizeSafeText(input.viewMode, 'site', 64),
    zoomTransform: sanitizeZoomTransform(input.zoomTransform),
    selectedDeviceId: sanitizeOptionalId(input.selectedDeviceId),
    selectedLinkKey: sanitizeOptionalId(input.selectedLinkKey),
    timestamp,
  };
  if (sitePresentation) clean.sitePresentation = sitePresentation;
  if (sourceActionId) clean.sourceActionId = sourceActionId;
  return clean;
}

function readSessionStorageSafe(key: string): string | null {
  if (typeof window === 'undefined' || !window.sessionStorage) return null;
  try {
    return window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeSessionStorageSafe(key: string, value: string): void {
  if (typeof window === 'undefined' || !window.sessionStorage) return;
  try {
    window.sessionStorage.setItem(key, value);
  } catch {
    // Ignore storage quota or private-mode restrictions; in-memory fallback remains active.
  }
}

function removeSessionStorageSafe(key: string): void {
  if (typeof window === 'undefined' || !window.sessionStorage) return;
  try {
    window.sessionStorage.removeItem(key);
  } catch {
    // Ignore storage errors.
  }
}

/**
 * Save a strictly sanitized, non-sensitive topology view snapshot scoped to user identity.
 * NEVER stores credentials, tokens, SNMP communities, or raw user secrets.
 */
export function saveTopologyReturnContext(
  input: TopologyReturnContextInput,
  userIdentity?: string | null,
): TopologyReturnContext {
  const key = getReturnContextStorageKey(userIdentity);
  const sanitized = sanitizeReturnContext(input);
  inMemoryReturnContexts.set(key, sanitized);
  writeSessionStorageSafe(key, JSON.stringify(sanitized));
  return sanitized;
}

export function peekTopologyReturnContext(
  userIdentity?: string | null,
  options: { maxAgeMs?: number; now?: number } = {},
): TopologyReturnContext | null {
  const key = getReturnContextStorageKey(userIdentity);
  const maxAgeMs = options.maxAgeMs ?? DEFAULT_RETURN_CONTEXT_TTL_MS;
  const now = options.now ?? Date.now();

  let candidate: TopologyReturnContext | null = inMemoryReturnContexts.get(key) ?? null;
  if (!candidate) {
    const raw = readSessionStorageSafe(key);
    if (raw) {
      try {
        const parsed = JSON.parse(raw) as TopologyReturnContextInput;
        candidate = sanitizeReturnContext(parsed);
      } catch {
        removeSessionStorageSafe(key);
        return null;
      }
    }
  }

  if (!candidate) return null;
  if (now - candidate.timestamp > maxAgeMs || candidate.timestamp > now + 60_000) {
    clearTopologyReturnContext(userIdentity);
    return null;
  }
  return candidate;
}

/**
 * Read and consume (one-shot) the saved topology return context for the given user identity.
 */
export function consumeTopologyReturnContext(
  userIdentity?: string | null,
  options: { maxAgeMs?: number; now?: number } = {},
): TopologyReturnContext | null {
  const snapshot = peekTopologyReturnContext(userIdentity, options);
  clearTopologyReturnContext(userIdentity);
  return snapshot;
}

export function clearTopologyReturnContext(userIdentity?: string | null): void {
  const key = getReturnContextStorageKey(userIdentity);
  inMemoryReturnContexts.delete(key);
  removeSessionStorageSafe(key);
}

export function clearAllTopologyReturnContexts(): void {
  inMemoryReturnContexts.clear();
  if (typeof window === 'undefined' || !window.sessionStorage) return;
  try {
    const keysToRemove: string[] = [];
    for (let i = 0; i < window.sessionStorage.length; i += 1) {
      const k = window.sessionStorage.key(i);
      if (k && k.startsWith(`${RETURN_CONTEXT_STORAGE_PREFIX}.`)) {
        keysToRemove.push(k);
      }
    }
    keysToRemove.forEach((k) => window.sessionStorage.removeItem(k));
  } catch {
    // Ignore storage errors.
  }
}

/**
 * Validate a restored selection against the currently authorized/existing topology objects.
 * If the target device was deleted or user permissions were revoked mid-session, clears
 * the selection cleanly and returns an explicit, non-leaking notice for the UI.
 */
export function validateTopologyReturnSelection(args: {
  context: Pick<TopologyReturnContext, 'selectedDeviceId' | 'selectedLinkKey'> | null | undefined;
  availableDeviceIds: ReadonlySet<string> | readonly string[];
  availableLinkKeys?: ReadonlySet<string> | readonly string[] | null;
  language?: string;
}): TopologyReturnValidationResult {
  const { context, availableDeviceIds, availableLinkKeys, language = 'zh' } = args;
  if (!context) {
    return {
      selectedDeviceId: null,
      selectedLinkKey: null,
      deviceCleared: false,
      linkCleared: false,
      notice: null,
    };
  }

  const deviceSet = availableDeviceIds instanceof Set ? availableDeviceIds : new Set(availableDeviceIds);
  const linkSet =
    availableLinkKeys == null
      ? null
      : availableLinkKeys instanceof Set
        ? availableLinkKeys
        : new Set(availableLinkKeys);

  let selectedDeviceId = context.selectedDeviceId ?? null;
  let selectedLinkKey = context.selectedLinkKey ?? null;
  let deviceCleared = false;
  let linkCleared = false;

  if (selectedDeviceId && !deviceSet.has(selectedDeviceId)) {
    selectedDeviceId = null;
    deviceCleared = true;
  }

  if (selectedLinkKey) {
    if (linkSet !== null && !linkSet.has(selectedLinkKey)) {
      selectedLinkKey = null;
      linkCleared = true;
    } else if (linkSet === null && deviceCleared) {
      selectedLinkKey = null;
      linkCleared = true;
    }
  }

  let notice: TopologyReturnValidationNotice | null = null;
  const isZh = language === 'zh';
  if (deviceCleared && linkCleared) {
    const zh = '原选中设备及链路已不存在或当前账号已无访问权限，已自动清除选中状态。';
    const en = 'The previously selected device and link are no longer available or access was revoked. Selection has been cleared.';
    notice = { code: 'selection_unavailable', zh, en, message: isZh ? zh : en };
  } else if (deviceCleared) {
    const zh = '原选中设备已不存在或当前账号已无访问权限，已自动清除选中状态。';
    const en = 'The previously selected device is no longer available or access was revoked. Selection has been cleared.';
    notice = { code: 'target_unavailable', zh, en, message: isZh ? zh : en };
  } else if (linkCleared) {
    const zh = '原选中链路已不存在或当前账号已无访问权限，已自动清除选中状态。';
    const en = 'The previously selected link is no longer available or access was revoked. Selection has been cleared.';
    notice = { code: 'link_unavailable', zh, en, message: isZh ? zh : en };
  }

  return {
    selectedDeviceId,
    selectedLinkKey,
    deviceCleared,
    linkCleared,
    notice,
  };
}
