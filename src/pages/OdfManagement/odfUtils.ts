export type OdfAllocationStatus = 'idle' | 'occupied' | 'reserved';
export type OdfLegacyPortStatus = 'idle' | 'occupied' | 'reserved' | 'fault';

export interface OdfTraySummary {
  id: string;
  tray_no: number;
  tray_code: string;
  label: string;
  port_count: number;
  fiber_mode: string;
  connector_type: string;
  occupied_count: number;
  reserved_count: number;
  fault_count: number;
  idle_count?: number;
  allocatable_count?: number;
  ports?: OdfPortRecord[];
}

export interface OdfPortRecord {
  id: string;
  frame_id: string;
  tray_id: string;
  tray_no: number;
  tray_code?: string;
  port_no: number;
  port_code: string;
  status: OdfLegacyPortStatus;
  allocation_state?: OdfAllocationStatus;
  allocation_status?: OdfAllocationStatus;
  fault_flag?: boolean;
  is_fault?: boolean;
  fault_status?: string;
  fault_reason?: string;
  signal_status?: 'unmonitored' | 'healthy' | 'degraded' | 'los' | string;
  monitoring_status?: string;
  fiber_type: string;
  connector_type: string;
  a_device_id: string;
  a_device_name: string;
  a_interface_name: string;
  a_rack_name: string;
  z_endpoint_type: 'device' | 'odf' | 'carrier' | 'other';
  z_device_id: string;
  z_device_name: string;
  z_interface_name: string;
  z_odf_frame_id: string;
  z_odf_port_code: string;
  z_peer_label: string;
  cable_tag: string;
  circuit_id: string;
  attenuation_db: number | null;
  remarks: string;
  updated_by?: string;
  updated_at?: string;
  frame_name?: string;
  site_id?: string;
  site_name?: string;
  site_label?: string;
  room?: string;
}

export interface OdfMetricsScope { unit?: string; capacity_basis?: string; utilization_formula?: string; occupied_cores?: number; patch_cord_count?: number; note?: string;}

export interface OdfFrameSummary {
  id: string;
  site_id: string;
  site_code?: string;
  site_name?: string;
  site_label: string;
  frame_code: string;
  name: string;
  vendor: string;
  model: string;
  floor: string;
  room: string;
  row: string;
  rack_id: string;
  tray_count: number;
  ports_per_tray: number;
  design_cores?: number;
  installed_cores?: number;
  total_cores: number;
  occupied_cores: number;
  reserved_cores: number;
  fault_cores: number;
  occupied_and_fault_cores?: number;
  idle_cores: number;
  allocatable_cores?: number;
  patch_cord_count?: number;
  utilization_pct: number | null;
  metrics_scope?: OdfMetricsScope;
  connector_type: string;
  fiber_mode: string;
  status: string;
  remarks: string;
  trays: OdfTraySummary[];
  active_links?: OdfPortRecord[];
}

export interface OdfStats {
  total_frames: number;
  total_trays: number;
  design_cores?: number;
  installed_cores?: number;
  total_cores: number;
  occupied_cores: number;
  reserved_cores: number;
  fault_cores: number;
  occupied_and_fault_cores?: number;
  idle_cores: number;
  allocatable_cores?: number;
  patch_cord_count?: number;
  utilization_pct: number | null;
  metrics_scope?: OdfMetricsScope;
}

export interface ResolvedPortState { allocation: OdfAllocationStatus; hasFault: boolean; faultReason: string; isMonitored: boolean; monitoringStatus: string;}

export type PortAllocationDim = 'free' | 'occupied' | 'reserved';
export type PortOpsDim = 'normal' | 'fault';
export type PortMonitorDim = 'unmonitored' | 'healthy' | 'abnormal';

export interface PortThreeDimState { allocation: PortAllocationDim; ops: PortOpsDim; monitor: PortMonitorDim;}

export interface OdfSiteOption { id: string; site_code?: string; site_name?: string;}

export interface OdfPortModuleGroup { moduleIndex: number; startPortNo: number; endPortNo: number; ports: OdfPortRecord[];}

export interface OdfRoomTreeNode { roomKey: string; roomName: string; frames: OdfFrameSummary[]; totalCores: number; occupiedCores: number; faultCores: number;}

export interface OdfSiteTreeNode { siteId: string; siteName: string; rooms: OdfRoomTreeNode[]; frameCount: number; totalCores: number; occupiedCores: number; faultCores: number;}

export interface OdfAffectedTrayItem { tray_no?: number; tray_code?: string; active_port_count?: number;}

export interface OdfConnectedPortItem {
  tray_no?: number;
  port_no?: number;
  port_code?: string;
  allocation_state?: string;
  fault_flag?: boolean;
  cable_tag?: string;
  circuit_id?: string;
}

export interface OdfInboundRefItem { source_frame_id?: string; source_frame_name?: string; source_port_code?: string; target_port_code?: string; cable_tag?: string; }

export interface OdfDependencyDetails {
  frame_id?: string;
  frame_name?: string;
  affected_trays?: Array<string | OdfAffectedTrayItem>;
  connected_ports?: Array<string | OdfConnectedPortItem>;
  reserved_ports?: Array<string | OdfConnectedPortItem>;
  inbound_references?: Array<string | OdfInboundRefItem>;
  patch_cords?: string[];
  occupied_count?: number;
  reserved_count?: number;
  fault_with_connection_count?: number;
  inbound_reference_count?: number;
  active_links_count?: number;
  [key: string]: unknown;
}

export interface TraceMatchGroup { groupKey: string; frameId: string; frameName: string; siteLabel: string; room: string; hits: OdfPortRecord[];}

export class OdfApiError extends Error {
  status: number;
  code?: string;
  details?: OdfDependencyDetails;
  constructor(message: string, status: number, code?: string, details?: OdfDependencyDetails) {
    super(message);
    this.name = 'OdfApiError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function extractOdfApiError(status: number, payload: unknown): OdfApiError {
  const obj = (payload && typeof payload === 'object' ? payload : {}) as Record<string, unknown>;
  const detail = obj.detail;
  if (detail && typeof detail === 'object') {
    const d = detail as Record<string, unknown>;
    const msg = typeof d.message === 'string' && d.message.trim() ? d.message : `HTTP ${status}`;
    const code = typeof d.code === 'string' ? d.code : undefined;
    const rawDetails = (d.details && typeof d.details === 'object' ? d.details : d) as OdfDependencyDetails;
    return new OdfApiError(msg, status, code, rawDetails);
  }
  if (typeof detail === 'string' && detail.trim()) return new OdfApiError(detail, status);
  const errObj = obj.error;
  if (errObj && typeof errObj === 'object') {
    const e = errObj as Record<string, unknown>;
    const msg = typeof e.message === 'string' && e.message.trim() ? e.message : `HTTP ${status}`;
    const code = typeof e.code === 'string' ? e.code : undefined;
    const rawDetails = (e.details && typeof e.details === 'object' ? e.details : undefined) as OdfDependencyDetails | undefined;
    return new OdfApiError(msg, status, code, rawDetails);
  }
  if (typeof obj.message === 'string' && obj.message.trim()) return new OdfApiError(obj.message, status);
  return new OdfApiError(`HTTP ${status}`, status);
}

export function formatUtilizationPct(occupied: number, total: number): string {
  if (!Number.isFinite(total) || total <= 0 || !Number.isFinite(occupied)) return '—';
  const rounded = Math.round(Math.max(0, Math.min(100, (occupied / total) * 100)) * 10) / 10;
  return `${Number.isInteger(rounded) ? rounded.toFixed(0) : rounded.toFixed(1)}%`;
}

export function computeUtilizationBarWidth(occupied: number, total: number): number {
  if (!Number.isFinite(total) || total <= 0 || !Number.isFinite(occupied)) return 0;
  return Math.max(0, Math.min(100, (occupied / total) * 100));
}

export function aggregateFramesStats(frames: OdfFrameSummary[]): OdfStats {
  let totalTrays = 0, totalCores = 0, occupiedCores = 0, reservedCores = 0, faultCores = 0, idleCores = 0, allocatableCores = 0;
  let hasAllocatable = false;
  for (const f of frames) {
    totalTrays += Number(f.tray_count || 0);
    totalCores += Number(f.total_cores || 0);
    occupiedCores += Number(f.occupied_cores || 0);
    reservedCores += Number(f.reserved_cores || 0);
    faultCores += Number(f.fault_cores || 0);
    idleCores += Number(f.idle_cores || 0);
    if (typeof f.allocatable_cores === 'number') {
      hasAllocatable = true;
      allocatableCores += f.allocatable_cores;
    }
  }
  return {
    total_frames: frames.length,
    total_trays: totalTrays,
    total_cores: totalCores,
    occupied_cores: occupiedCores,
    reserved_cores: reservedCores,
    fault_cores: faultCores,
    idle_cores: idleCores,
    allocatable_cores: hasAllocatable ? allocatableCores : idleCores,
    utilization_pct: totalCores > 0 ? Math.round((occupiedCores / totalCores) * 1000) / 10 : null,
  };
}

const PORT_CONN_KEYS = [
  'a_device_id', 'a_device_name', 'a_interface_name',
  'z_device_id', 'z_device_name', 'z_interface_name',
  'z_odf_frame_id', 'z_odf_port_code', 'z_peer_label',
  'cable_tag', 'circuit_id',
] as const;

export function hasPortConnection(port: Partial<OdfPortRecord>): boolean {
  return PORT_CONN_KEYS.some(k => Boolean(port[k]?.trim()));
}

const NON_FAULT_STATUSES = new Set(['', 'none', 'normal', 'clear', 'ok']);
const UNMONITORED_STATUSES = new Set(['', 'unmonitored', 'unknown', 'none']);
const HEALTHY_MONITOR_STATUSES = new Set(['healthy', 'normal', 'ok', 'up', 'good']);

export function resolvePortState(port: Partial<OdfPortRecord>): ResolvedPortState {
  const rawAlloc = port.allocation_state || port.allocation_status;
  let allocation: OdfAllocationStatus = 'idle';
  if (rawAlloc === 'idle' || rawAlloc === 'occupied' || rawAlloc === 'reserved') allocation = rawAlloc;
  else if (port.status === 'occupied' || port.status === 'reserved') allocation = port.status;
  else if (port.status === 'fault') allocation = hasPortConnection(port) ? 'occupied' : 'idle';
  const normalizedFaultStatus = String(port.fault_status || '').trim().toLowerCase();
  const hasFault = Boolean(
    port.fault_flag === true ||
      port.is_fault === true ||
      (port.fault_flag === undefined && port.is_fault === undefined && port.status === 'fault') ||
      !NON_FAULT_STATUSES.has(normalizedFaultStatus),
  );
  const monitoringStatus = String(port.signal_status || port.monitoring_status || 'unmonitored').trim().toLowerCase();
  const isMonitored = !UNMONITORED_STATUSES.has(monitoringStatus);
  return { allocation, hasFault, faultReason: String(port.fault_reason || '').trim(), isMonitored, monitoringStatus: isMonitored ? monitoringStatus : 'unmonitored', };
}

export function getPortPeerSummary(port: OdfPortRecord): { primary: string; secondary: string } {
  if (port.a_device_name) return { primary: port.a_device_name, secondary: port.a_interface_name || '' };
  if (port.z_endpoint_type === 'device' && port.z_device_name) return { primary: port.z_device_name, secondary: port.z_interface_name || '' };
  if (port.z_peer_label) return { primary: port.z_peer_label, secondary: port.z_odf_port_code || '' };
  if (port.z_odf_port_code) return { primary: port.z_odf_port_code, secondary: '' };
  if (port.circuit_id) return { primary: port.circuit_id, secondary: '' };
  return { primary: '—', secondary: '' };
}

const INTERNAL_SITE_CODE_RE = /^SITE-[A-Za-z0-9_-]{4,}$/i;
const TRAILING_SITE_CODE_RE = /\s*[\[(（]?\s*SITE-[A-Za-z0-9_-]{4,}\s*[\])）]?\s*$/i;

export function getDisplaySiteName(
  source: { site_id?: string; site_name?: string; site_label?: string; site_code?: string } | null | undefined,
  sitesById?: ReadonlyMap<string, OdfSiteOption>,
  fallback = '',
): string {
  if (!source) return fallback;
  const directName = String(source.site_name || '').trim();
  if (directName) return directName;
  if (source.site_id && sitesById) {
    const matchedName = String(sitesById.get(source.site_id)?.site_name || '').trim();
    if (matchedName) return matchedName;
  }
  const rawLabel = String(source.site_label || '').trim();
  if (rawLabel) {
    const stripped = rawLabel.replace(TRAILING_SITE_CODE_RE, '').trim();
    if (stripped && !INTERNAL_SITE_CODE_RE.test(stripped)) return stripped;
    if (!INTERNAL_SITE_CODE_RE.test(rawLabel)) return rawLabel;
  }
  return String(source.site_code || rawLabel || '').trim() || fallback;
}

export function classifyPortThreeDimState(port: Partial<OdfPortRecord>): PortThreeDimState {
  const resolved = resolvePortState(port);
  return {
    allocation: resolved.allocation === 'idle' ? 'free' : resolved.allocation,
    ops: resolved.hasFault ? 'fault' : 'normal',
    monitor: !resolved.isMonitored
      ? 'unmonitored'
      : HEALTHY_MONITOR_STATUSES.has(resolved.monitoringStatus)
        ? 'healthy'
        : 'abnormal',
  };
}

export function getFrameAvailableCores(
  frame: Pick<OdfFrameSummary, 'total_cores' | 'occupied_cores' | 'reserved_cores'>,
): number {
  return Math.max(0, Number(frame.total_cores || 0) - Number(frame.occupied_cores || 0) - Number(frame.reserved_cores || 0));
}

export function getTrayAvailableCount(
  tray: Pick<OdfTraySummary, 'port_count' | 'occupied_count' | 'reserved_count'>,
): number {
  return Math.max(0, Number(tray.port_count || 0) - Number(tray.occupied_count || 0) - Number(tray.reserved_count || 0));
}

export const isMultimodeFiber = (mode?: string) => {
  const m = String(mode || '').toUpperCase();
  return m === 'OM4' || m === 'OM3' || m === 'OM5';
};

export const isTrayActive = (t: OdfTraySummary) => (t.occupied_count || 0) > 0 || (t.reserved_count || 0) > 0 || (t.fault_count || 0) > 0;

export const getPortKey = (port: Pick<OdfPortRecord, 'id' | 'frame_id' | 'port_no'> | null | undefined, frameId: string, trayNo: number, fallbackNo?: number) =>
  (port?.id && String(port.id).trim()) || `${port?.frame_id || frameId}:${trayNo}:${port?.port_no ?? fallbackNo ?? 0}`;

const NUMERIC_SORT_OPTS: Intl.CollatorOptions = { numeric: true, sensitivity: 'base' };
const compareLabel = (a: string, b: string) => { if (!a && b) return 1; if (a && !b) return -1; return a.localeCompare(b, undefined, NUMERIC_SORT_OPTS); };

function extractTrayNumericOrder(tray: Pick<OdfTraySummary, 'tray_no' | 'tray_code'>): number | null {
  if (typeof tray.tray_no === 'number' && Number.isFinite(tray.tray_no)) return tray.tray_no;
  const match = String(tray.tray_code || '').match(/(\d+)/);
  return match ? Number(match[1]) : null;
}

export function sortOdfTraysForRackView<T extends Pick<OdfTraySummary, 'tray_no' | 'tray_code'>>(
  trays: readonly T[] | null | undefined,
): T[] {
  if (!trays || trays.length === 0) return [];
  return [...trays].sort((a, b) => {
    const numA = extractTrayNumericOrder(a);
    const numB = extractTrayNumericOrder(b);
    if (numA !== null && numB !== null && numA !== numB) return numB - numA;
    return String(b.tray_code || '').localeCompare(String(a.tray_code || ''), undefined, NUMERIC_SORT_OPTS);
  });
}

export function inferModuleSize(total: number): number {
  if (total <= 8) return Math.max(1, total);
  for (const size of [12, 8, 6]) {
    if (total % size === 0) return size;
  }
  return 12;
}

export function groupTrayPortsByModule(
  ports: readonly OdfPortRecord[] | null | undefined,
  portsPerModule?: number,
): OdfPortModuleGroup[] {
  if (!ports || ports.length === 0) return [];
  const sorted = [...ports].sort((a, b) => a.port_no - b.port_no);
  const groupSize = typeof portsPerModule === 'number' && Number.isFinite(portsPerModule) && portsPerModule >= 1 ? Math.floor(portsPerModule) : inferModuleSize(sorted.length);
  const groups: OdfPortModuleGroup[] = [];
  for (let i = 0; i < sorted.length; i += groupSize) {
    const slice = sorted.slice(i, i + groupSize);
    groups.push({ moduleIndex: groups.length + 1, startPortNo: slice[0].port_no, endPortNo: slice[slice.length - 1].port_no, ports: slice, });
  }
  return groups;
}

export function buildOdfResourceTree(
  sites: readonly OdfSiteOption[],
  frames: readonly OdfFrameSummary[],
  searchQuery = '',
  siteFilter = '',
): OdfSiteTreeNode[] {
  const sitesById = new Map((sites || []).map(s => [s.id, s]));
  const q = searchQuery.trim().toLowerCase();
  const filteredFrames = (frames || []).filter(frame => {
    if (siteFilter && frame.site_id !== siteFilter) return false;
    if (!q) return true;
    const hay = [
      frame.name, frame.frame_code, frame.site_code, getDisplaySiteName(frame, sitesById),
      frame.room, frame.floor, frame.row, frame.vendor, frame.model,
    ].filter(Boolean).join(' ').toLowerCase();
    return hay.includes(q);
  });
  const siteMap = new Map<string, {
    siteId: string; siteName: string; roomMap: Map<string, OdfRoomTreeNode>;
    frameCount: number; totalCores: number; occupiedCores: number; faultCores: number;
  }>();
  for (const frame of filteredFrames) {
    const siteId = frame.site_id || '__unassigned_site__';
    const siteName = getDisplaySiteName(frame, sitesById);
    const roomName = String(frame.room || '').trim();
    const roomKey = `${siteId}::${roomName || '__unassigned_room__'}`;
    let siteBucket = siteMap.get(siteId);
    if (!siteBucket) {
      siteBucket = { siteId, siteName, roomMap: new Map(), frameCount: 0, totalCores: 0, occupiedCores: 0, faultCores: 0 };
      siteMap.set(siteId, siteBucket);
    }
    let roomBucket = siteBucket.roomMap.get(roomKey);
    if (!roomBucket) {
      roomBucket = { roomKey, roomName, frames: [], totalCores: 0, occupiedCores: 0, faultCores: 0 };
      siteBucket.roomMap.set(roomKey, roomBucket);
    }
    const total = Number(frame.total_cores || 0);
    const occ = Number(frame.occupied_cores || 0);
    const flt = Number(frame.fault_cores || 0);
    roomBucket.frames.push(frame);
    roomBucket.totalCores += total;
    roomBucket.occupiedCores += occ;
    roomBucket.faultCores += flt;
    siteBucket.frameCount += 1;
    siteBucket.totalCores += total;
    siteBucket.occupiedCores += occ;
    siteBucket.faultCores += flt;
  }
  return Array.from(siteMap.values())
    .map<OdfSiteTreeNode>(site => ({
      siteId: site.siteId,
      siteName: site.siteName,
      frameCount: site.frameCount,
      totalCores: site.totalCores,
      occupiedCores: site.occupiedCores,
      faultCores: site.faultCores,
      rooms: Array.from(site.roomMap.values())
        .map(room => ({...room, frames: [...room.frames].sort((a, b) => String(a.name || '').localeCompare(String(b.name || ''), undefined, NUMERIC_SORT_OPTS)),}))
        .sort((a, b) => compareLabel(a.roomName, b.roomName)),
    }))
    .sort((a, b) => compareLabel(a.siteName, b.siteName));
}

export function groupTraceHits(
  hits: OdfPortRecord[],
  framesById: Map<string, OdfFrameSummary>,
): { groups: TraceMatchGroup[]; needsDisambiguation: boolean } {
  const map = new Map<string, TraceMatchGroup>();
  for (const hit of hits) {
    const frame = framesById.get(hit.frame_id);
    const frameName = hit.frame_name || frame?.name || hit.frame_id;
    const siteLabel = getDisplaySiteName(hit) || getDisplaySiteName(frame) || '';
    const room = hit.room || frame?.room || '';
    const key = `${siteLabel}::${hit.frame_id}`;
    let group = map.get(key);
    if (!group) {
      group = { groupKey: key, frameId: hit.frame_id, frameName, siteLabel, room, hits: [] };
      map.set(key, group);
    }
    group.hits.push(hit);
  }
  return { groups: Array.from(map.values()), needsDisambiguation: hits.length > 1 };
}

export const ODF_STYLES = {
  muted: { color: 'var(--muted-text)' },
  heading: { color: 'var(--heading-text)' },
  body: { color: 'var(--body-text)' },
  border: { borderColor: 'var(--card-border)' },
  card: { background: 'var(--card-bg)', borderColor: 'var(--card-border)' },
  cardMuted: { borderColor: 'var(--card-border)', background: 'var(--card-bg)', color: 'var(--muted-text)' },
  hover: { borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' },
  hoverMuted: { borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--muted-text)' },
  input: { background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' },
  inputShell: { background: 'var(--input-bg)', borderColor: 'var(--card-border)' },
  borderedMuted: { borderColor: 'var(--card-border)', color: 'var(--muted-text)' },
  borderedBody: { borderColor: 'var(--card-border)', color: 'var(--body-text)' },
} as const;

export const ODF_ALLOCATION_META: Record<
  OdfAllocationStatus,
  { zh: string; en: string; freeEn?: string; dot: string; badge: string }
> = {
  occupied: {zh: '已占用', en: 'Occupied', dot: 'bg-sky-600/85', badge: 'border-sky-500/35 bg-sky-500/10 text-sky-700 dark:text-sky-300',},
  reserved: {zh: '预留', en: 'Reserved', dot: 'bg-amber-400/90', badge: 'border-amber-400/45 bg-amber-400/10 text-amber-700 dark:text-amber-300',},
  idle: {
    zh: '空闲',
    en: 'Idle',
    freeEn: 'Free',
    dot: 'bg-slate-400',
    badge: 'border-slate-300 dark:border-slate-600 bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300',
  },
};

