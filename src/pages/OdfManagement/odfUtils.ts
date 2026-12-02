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
  /** Decoupled allocation state from backend (ODF-003) */
  allocation_state?: OdfAllocationStatus;
  allocation_status?: OdfAllocationStatus;
  /** Decoupled fault flag from backend (ODF-003) */
  fault_flag?: boolean;
  is_fault?: boolean;
  fault_status?: string;
  fault_reason?: string;
  /** Passive optical signal status from backend (ODF-003) */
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

export interface OdfMetricsScope {
  unit?: string;
  capacity_basis?: string;
  utilization_formula?: string;
  occupied_cores?: number;
  patch_cord_count?: number;
  note?: string;
}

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

export interface ResolvedPortState {
  allocation: OdfAllocationStatus;
  hasFault: boolean;
  faultReason: string;
  isMonitored: boolean;
  monitoringStatus: string;
}

export type PortAllocationDim = 'free' | 'occupied' | 'reserved';
export type PortOpsDim = 'normal' | 'fault';
export type PortMonitorDim = 'unmonitored' | 'healthy' | 'abnormal';

export interface PortThreeDimState {
  allocation: PortAllocationDim;
  ops: PortOpsDim;
  monitor: PortMonitorDim;
}

export interface OdfSiteOption {
  id: string;
  site_code?: string;
  site_name?: string;
}

export interface OdfPortModuleGroup {
  moduleIndex: number;
  startPortNo: number;
  endPortNo: number;
  ports: OdfPortRecord[];
}

export interface OdfRoomTreeNode {
  roomKey: string;
  roomName: string;
  frames: OdfFrameSummary[];
  totalCores: number;
  occupiedCores: number;
  faultCores: number;
}

export interface OdfSiteTreeNode {
  siteId: string;
  siteName: string;
  rooms: OdfRoomTreeNode[];
  frameCount: number;
  totalCores: number;
  occupiedCores: number;
  faultCores: number;
}

export interface OdfAffectedTrayItem {
  tray_no?: number;
  tray_code?: string;
  active_port_count?: number;
}

export interface OdfConnectedPortItem {
  tray_no?: number;
  port_no?: number;
  port_code?: string;
  allocation_state?: string;
  fault_flag?: boolean;
  cable_tag?: string;
  circuit_id?: string;
}

export interface OdfDependencyDetails {
  frame_id?: string;
  frame_name?: string;
  affected_trays?: Array<string | OdfAffectedTrayItem>;
  connected_ports?: Array<string | OdfConnectedPortItem>;
  reserved_ports?: Array<string | OdfConnectedPortItem>;
  patch_cords?: string[];
  occupied_count?: number;
  reserved_count?: number;
  fault_with_connection_count?: number;
  inbound_reference_count?: number;
  active_links_count?: number;
  [key: string]: unknown;
}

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
    const msg =
      typeof d.message === 'string' && d.message.trim()
        ? d.message
        : `HTTP ${status}`;
    const code = typeof d.code === 'string' ? d.code : undefined;
    const rawDetails =
      d.details && typeof d.details === 'object'
        ? (d.details as OdfDependencyDetails)
        : (d as OdfDependencyDetails);
    return new OdfApiError(msg, status, code, rawDetails);
  }
  if (typeof detail === 'string' && detail.trim()) {
    return new OdfApiError(detail, status);
  }
  if (typeof obj.message === 'string' && obj.message.trim()) {
    return new OdfApiError(obj.message, status);
  }
  return new OdfApiError(`HTTP ${status}`, status);
}

/**
 * ODF-001/002: Safe utilization formatter. Never returns NaN or Infinity.
 * Returns "—" when denominator is 0 or invalid.
 */
export function formatUtilizationPct(occupied: number, total: number): string {
  if (!Number.isFinite(total) || total <= 0 || !Number.isFinite(occupied)) {
    return '—';
  }
  const pct = Math.max(0, Math.min(100, (occupied / total) * 100));
  const rounded = Math.round(pct * 10) / 10;
  return `${Number.isInteger(rounded) ? rounded.toFixed(0) : rounded.toFixed(1)}%`;
}

export function computeUtilizationBarWidth(occupied: number, total: number): number {
  if (!Number.isFinite(total) || total <= 0 || !Number.isFinite(occupied)) {
    return 0;
  }
  return Math.max(0, Math.min(100, (occupied / total) * 100));
}

export function aggregateFramesStats(frames: OdfFrameSummary[]): OdfStats {
  let totalTrays = 0;
  let totalCores = 0;
  let occupiedCores = 0;
  let reservedCores = 0;
  let faultCores = 0;
  let idleCores = 0;
  let allocatableCores = 0;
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
    utilization_pct:
      totalCores > 0 ? Math.round((occupiedCores / totalCores) * 1000) / 10 : null,
  };
}

/**
 * ODF-003: Check whether a port carries an active connection/binding payload.
 */
export function hasPortConnection(port: Partial<OdfPortRecord>): boolean {
  return Boolean(
    port.a_device_id?.trim() ||
      port.a_device_name?.trim() ||
      port.a_interface_name?.trim() ||
      port.z_device_id?.trim() ||
      port.z_device_name?.trim() ||
      port.z_interface_name?.trim() ||
      port.z_odf_frame_id?.trim() ||
      port.z_odf_port_code?.trim() ||
      port.z_peer_label?.trim() ||
      port.cable_tag?.trim() ||
      port.circuit_id?.trim(),
  );
}

/**
 * ODF-003: Resolve decoupled allocation state + independent fault overlay + passive monitoring honesty.
 * Ensures occupied + fault coexist cleanly without fault wiping out occupancy.
 */
export function resolvePortState(port: Partial<OdfPortRecord>): ResolvedPortState {
  const rawAlloc = port.allocation_state || port.allocation_status;
  let allocation: OdfAllocationStatus;
  if (rawAlloc === 'idle' || rawAlloc === 'occupied' || rawAlloc === 'reserved') {
    allocation = rawAlloc;
  } else if (port.status === 'occupied' || port.status === 'reserved') {
    allocation = port.status;
  } else if (port.status === 'fault') {
    allocation = hasPortConnection(port) ? 'occupied' : 'idle';
  } else {
    allocation = 'idle';
  }

  const normalizedFaultStatus = String(port.fault_status || '').trim().toLowerCase();
  const hasFault = Boolean(
    port.fault_flag === true ||
      port.is_fault === true ||
      (port.fault_flag === undefined && port.is_fault === undefined && port.status === 'fault') ||
      (normalizedFaultStatus &&
        normalizedFaultStatus !== 'none' &&
        normalizedFaultStatus !== 'normal' &&
        normalizedFaultStatus !== 'clear' &&
        normalizedFaultStatus !== 'ok'),
  );

  const monitoringStatus = String(port.signal_status || port.monitoring_status || 'unmonitored')
    .trim()
    .toLowerCase();
  const isMonitored = Boolean(
    monitoringStatus &&
      monitoringStatus !== 'unmonitored' &&
      monitoringStatus !== 'unknown' &&
      monitoringStatus !== 'none',
  );

  return {
    allocation,
    hasFault,
    faultReason: String(port.fault_reason || '').trim(),
    isMonitored,
    monitoringStatus: isMonitored ? monitoringStatus : 'unmonitored',
  };
}

/**
 * ODF-004: Concise peer summary for port matrix tiles (`设备/接口` or `—`).
 */
export function getPortPeerSummary(port: OdfPortRecord): { primary: string; secondary: string } {
  if (port.a_device_name) {
    return {
      primary: port.a_device_name,
      secondary: port.a_interface_name || '',
    };
  }
  if (port.z_endpoint_type === 'device' && port.z_device_name) {
    return {
      primary: port.z_device_name,
      secondary: port.z_interface_name || '',
    };
  }
  if (port.z_peer_label) {
    return {
      primary: port.z_peer_label,
      secondary: port.z_odf_port_code || '',
    };
  }
  if (port.z_odf_port_code) {
    return {
      primary: port.z_odf_port_code,
      secondary: '',
    };
  }
  if (port.circuit_id) {
    return {
      primary: port.circuit_id,
      secondary: '',
    };
  }
  return { primary: '—', secondary: '' };
}

export interface TraceMatchGroup {
  groupKey: string;
  frameId: string;
  frameName: string;
  siteLabel: string;
  room: string;
  hits: OdfPortRecord[];
}

const INTERNAL_SITE_CODE_RE = /^SITE-[A-Za-z0-9_-]{4,}$/i;
const TRAILING_SITE_CODE_RE = /\s*[\[(（]?\s*SITE-[A-Za-z0-9_-]{4,}\s*[\])）]?\s*$/i;

/**
 * P0-01: Resolve human-friendly site display name.
 * Always prefers `site_name`, strips internal `SITE-*` suffixes from `site_label`,
 * and falls back to `site_code` ONLY when no human name is available.
 */
export function getDisplaySiteName(
  source: {
    site_id?: string;
    site_name?: string;
    site_label?: string;
    site_code?: string;
  } | null | undefined,
  sitesById?: ReadonlyMap<string, OdfSiteOption>,
  fallback = '',
): string {
  if (!source) return fallback;
  const directName = String(source.site_name || '').trim();
  if (directName) return directName;

  if (source.site_id && sitesById) {
    const matched = sitesById.get(source.site_id);
    const matchedName = String(matched?.site_name || '').trim();
    if (matchedName) return matchedName;
  }

  const rawLabel = String(source.site_label || '').trim();
  if (rawLabel) {
    const stripped = rawLabel.replace(TRAILING_SITE_CODE_RE, '').trim();
    if (stripped && !INTERNAL_SITE_CODE_RE.test(stripped)) {
      return stripped;
    }
    if (!INTERNAL_SITE_CODE_RE.test(rawLabel)) {
      return rawLabel;
    }
  }

  const fallbackCode = String(source.site_code || rawLabel || '').trim();
  return fallbackCode || fallback;
}

/**
 * P0-05: Classify a port into 3 strictly independent dimensions:
 * 1. allocation: 'free' | 'occupied' | 'reserved'
 * 2. ops: 'normal' | 'fault'
 * 3. monitor: 'unmonitored' | 'healthy' | 'abnormal'
 * Passive unmonitored fiber ALWAYS resolves to 'unmonitored' (never 'healthy').
 */
export function classifyPortThreeDimState(port: Partial<OdfPortRecord>): PortThreeDimState {
  const resolved = resolvePortState(port);
  const allocation: PortAllocationDim =
    resolved.allocation === 'idle' ? 'free' : resolved.allocation;
  const ops: PortOpsDim = resolved.hasFault ? 'fault' : 'normal';

  let monitor: PortMonitorDim;
  if (!resolved.isMonitored) {
    monitor = 'unmonitored';
  } else if (
    resolved.monitoringStatus === 'healthy' ||
    resolved.monitoringStatus === 'normal' ||
    resolved.monitoringStatus === 'ok' ||
    resolved.monitoringStatus === 'up' ||
    resolved.monitoringStatus === 'good'
  ) {
    monitor = 'healthy';
  } else {
    monitor = 'abnormal';
  }

  return { allocation, ops, monitor };
}

/**
 * P0-05: Available/allocatable cores guarantee: total = occupied + reserved + available.
 * Operational fault count is orthogonal and NEVER subtracted from available capacity.
 */
export function getFrameAvailableCores(
  frame: Pick<OdfFrameSummary, 'total_cores' | 'occupied_cores' | 'reserved_cores'>,
): number {
  const total = Number(frame.total_cores || 0);
  const occupied = Number(frame.occupied_cores || 0);
  const reserved = Number(frame.reserved_cores || 0);
  return Math.max(0, total - occupied - reserved);
}

export function getTrayAvailableCount(
  tray: Pick<OdfTraySummary, 'port_count' | 'occupied_count' | 'reserved_count'>,
): number {
  const total = Number(tray.port_count || 0);
  const occupied = Number(tray.occupied_count || 0);
  const reserved = Number(tray.reserved_count || 0);
  return Math.max(0, total - occupied - reserved);
}

function extractTrayNumericOrder(tray: Pick<OdfTraySummary, 'tray_no' | 'tray_code'>): number | null {
  if (typeof tray.tray_no === 'number' && Number.isFinite(tray.tray_no)) {
    return tray.tray_no;
  }
  const match = String(tray.tray_code || '').match(/(\d+)/);
  return match ? Number(match[1]) : null;
}

/**
 * P0-02: Sort trays top-to-bottom like a physical ODF patch frame (e.g. A15..A01, A12..A01, A06..A01).
 * Dynamically handles any tray count (including 0 trays) without hardcoding 15.
 */
export function sortOdfTraysForRackView<
  T extends Pick<OdfTraySummary, 'tray_no' | 'tray_code'>,
>(trays: readonly T[] | null | undefined): T[] {
  if (!trays || trays.length === 0) return [];
  return [...trays].sort((a, b) => {
    const numA = extractTrayNumericOrder(a);
    const numB = extractTrayNumericOrder(b);
    if (numA !== null && numB !== null && numA !== numB) {
      return numB - numA;
    }
    return String(b.tray_code || '').localeCompare(String(a.tray_code || ''), undefined, {
      numeric: true,
      sensitivity: 'base',
    });
  });
}

/**
 * P0-03: Dynamically group tray ports into physical cassette/module boxes.
 * Supports 12, 16, 18, 24, 48, 72+ core trays without hardcoding 48 cores.
 */
export function groupTrayPortsByModule(
  ports: readonly OdfPortRecord[] | null | undefined,
  portsPerModule?: number,
): OdfPortModuleGroup[] {
  if (!ports || ports.length === 0) return [];
  const sorted = [...ports].sort((a, b) => a.port_no - b.port_no);
  const total = sorted.length;

  let groupSize: number;
  if (typeof portsPerModule === 'number' && Number.isFinite(portsPerModule) && portsPerModule >= 1) {
    groupSize = Math.floor(portsPerModule);
  } else if (total <= 8) {
    groupSize = total;
  } else if (total % 12 === 0) {
    groupSize = 12;
  } else if (total % 8 === 0) {
    groupSize = 8;
  } else if (total % 6 === 0) {
    groupSize = 6;
  } else {
    groupSize = 12;
  }

  const groups: OdfPortModuleGroup[] = [];
  for (let i = 0; i < sorted.length; i += groupSize) {
    const slice = sorted.slice(i, i + groupSize);
    groups.push({
      moduleIndex: groups.length + 1,
      startPortNo: slice[0].port_no,
      endPortNo: slice[slice.length - 1].port_no,
      ports: slice,
    });
  }
  return groups;
}

/**
 * P0-01: Build hierarchical Site -> Room -> ODF tree using human `site_name` only.
 */
export function buildOdfResourceTree(
  sites: readonly OdfSiteOption[],
  frames: readonly OdfFrameSummary[],
  searchQuery = '',
  siteFilter = '',
): OdfSiteTreeNode[] {
  const sitesById = new Map<string, OdfSiteOption>();
  for (const s of sites || []) {
    sitesById.set(s.id, s);
  }

  const q = searchQuery.trim().toLowerCase();
  const filteredFrames = (frames || []).filter(frame => {
    if (siteFilter && frame.site_id !== siteFilter) {
      return false;
    }
    if (!q) return true;
    const siteName = getDisplaySiteName(frame, sitesById);
    const haystack = [
      frame.name,
      frame.frame_code,
      siteName,
      frame.room,
      frame.floor,
      frame.row,
      frame.vendor,
      frame.model,
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase();
    return haystack.includes(q);
  });

  const siteMap = new Map<
    string,
    {
      siteId: string;
      siteName: string;
      roomMap: Map<string, OdfRoomTreeNode>;
      frameCount: number;
      totalCores: number;
      occupiedCores: number;
      faultCores: number;
    }
  >();

  for (const frame of filteredFrames) {
    const siteId = frame.site_id || '__unassigned_site__';
    const siteName = getDisplaySiteName(frame, sitesById);
    const roomName = String(frame.room || '').trim();
    const roomKey = `${siteId}::${roomName || '__unassigned_room__'}`;

    let siteBucket = siteMap.get(siteId);
    if (!siteBucket) {
      siteBucket = {
        siteId,
        siteName,
        roomMap: new Map(),
        frameCount: 0,
        totalCores: 0,
        occupiedCores: 0,
        faultCores: 0,
      };
      siteMap.set(siteId, siteBucket);
    }

    let roomBucket = siteBucket.roomMap.get(roomKey);
    if (!roomBucket) {
      roomBucket = {
        roomKey,
        roomName,
        frames: [],
        totalCores: 0,
        occupiedCores: 0,
        faultCores: 0,
      };
      siteBucket.roomMap.set(roomKey, roomBucket);
    }

    roomBucket.frames.push(frame);
    roomBucket.totalCores += Number(frame.total_cores || 0);
    roomBucket.occupiedCores += Number(frame.occupied_cores || 0);
    roomBucket.faultCores += Number(frame.fault_cores || 0);

    siteBucket.frameCount += 1;
    siteBucket.totalCores += Number(frame.total_cores || 0);
    siteBucket.occupiedCores += Number(frame.occupied_cores || 0);
    siteBucket.faultCores += Number(frame.fault_cores || 0);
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
        .map(room => ({
          ...room,
          frames: [...room.frames].sort((a, b) =>
            String(a.name || '').localeCompare(String(b.name || ''), undefined, {
              numeric: true,
              sensitivity: 'base',
            }),
          ),
        }))
        .sort((a, b) => {
          if (!a.roomName && b.roomName) return 1;
          if (a.roomName && !b.roomName) return -1;
          return a.roomName.localeCompare(b.roomName, undefined, { numeric: true, sensitivity: 'base' });
        }),
    }))
    .sort((a, b) => {
      if (!a.siteName && b.siteName) return 1;
      if (a.siteName && !b.siteName) return -1;
      return a.siteName.localeCompare(b.siteName, undefined, { numeric: true, sensitivity: 'base' });
    });
}

/**
 * ODF-011: Group multi-match search results by Site / ODF Frame for clear disambiguation.
 */
export function groupTraceHits(
  hits: OdfPortRecord[],
  framesById: Map<string, OdfFrameSummary>,
): { groups: TraceMatchGroup[]; needsDisambiguation: boolean } {
  const map = new Map<string, TraceMatchGroup>();
  for (const hit of hits) {
    const frame = framesById.get(hit.frame_id);
    const frameName = hit.frame_name || frame?.name || hit.frame_id;
    const siteLabel =
      getDisplaySiteName(hit) || getDisplaySiteName(frame) || '';
    const room = hit.room || frame?.room || '';
    const key = `${siteLabel}::${hit.frame_id}`;
    let group = map.get(key);
    if (!group) {
      group = {
        groupKey: key,
        frameId: hit.frame_id,
        frameName,
        siteLabel,
        room,
        hits: [],
      };
      map.set(key, group);
    }
    group.hits.push(hit);
  }
  return {
    groups: Array.from(map.values()),
    needsDisambiguation: hits.length > 1,
  };
}
