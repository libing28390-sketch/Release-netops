import type { RackDevice, RackLayout, RackSummary } from '../types';

export type MetricSource =
  | 'realtime'
  | 'cmdb_calc'
  | 'model_estimate'
  | 'simulation'
  | 'no_data';

export type MetricQuality =
  | 'verified'
  | 'estimated'
  | 'stale'
  | 'simulated'
  | 'missing';

export type MetricScope = 'rack' | 'room' | 'device' | 'simulation';

export type RoomHealthStatus =
  | 'normal'
  | 'warning'
  | 'critical'
  | 'maintenance'
  | 'unknown';

export interface MetricValue<T> {
  value: T | null;
  unit: string;
  source: MetricSource;
  observedAt?: string | null;
  quality: MetricQuality;
  scope: MetricScope;
  formulaNote?: string;
  modelVersion?: string;
}

export interface ReconcilablePlanItem {
  id: string;
  item_type: string;
  label?: string;
  rack_id?: string | null;
  asset_id?: string | null;
}

export type RoomAssetMissingReasonCode =
  | 'unlocated_in_2d_plan'
  | 'no_2d_plan'
  | 'filtered_out'
  | 'unbound_plan_rack'
  | 'duplicate_plan_binding';

export interface RoomAssetMissingReason {
  rackId?: string;
  planItemId?: string;
  name: string;
  code: RoomAssetMissingReasonCode;
  detail: string;
}

export interface RoomAssetReconciliation {
  registeredCount: number;
  locatedCount: number;
  unlocatedRacks: RackSummary[];
  visibleCount: number;
  filteredOutCount: number;
  locatedRackIds: string[];
  unboundPlanItemIds: string[];
  excludedNonRackItemCount: number;
  missingReasons: RoomAssetMissingReason[];
  summaryLabel: string;
}

export interface ReconcileRoomAssetsOptions {
  zh?: boolean;
}

export interface RackTelemetrySample {
  /** Real PDU measured active power in Watts (NOT rated ledger power) */
  measuredPowerW?: number | null;
  /** Real thermal sensor exhaust temperature in Celsius */
  exhaustTempC?: number | null;
  /** Optional real cold-aisle supply sensor temperature in Celsius */
  supplyTempC?: number | null;
  /** ISO-8601 timestamp when telemetry was observed */
  observedAt?: string | null;
  /** Stale threshold in milliseconds (default 15 minutes) */
  staleAfterMs?: number;
}

export interface ComputeRackMetricsOptions {
  telemetry?: RackTelemetrySample | null;
  isSimulation?: boolean;
  /** Reference epoch ms for staleness evaluation (defaults to Date.now()) */
  nowMs?: number;
  /** Default cold-aisle supply air temperature for ASHRAE linear estimate (°C) */
  supplyTempDefaultC?: number;
  /** ASHRAE linear delta-T coefficient (°C per kW, default 6.5) */
  thermalDeltaTCPerKw?: number;
  /** Explicit sensor/monitoring staleness window in ms (default 900_000 = 15 min) */
  staleAfterMs?: number;
  /** Optional monitoring last-seen timestamp for health staleness checks */
  monitoringObservedAt?: string | null;
}

export interface RackMetricsSnapshot {
  rackId: string;
  rackName: string;
  isSimulation: boolean;
  totalU: number;
  usedU: MetricValue<number>;
  freeU: MetricValue<number>;
  maxContiguousFreeU: MetricValue<number>;
  uUtilizationPct: MetricValue<number>;
  ratedPowerW: MetricValue<number>;
  measuredPowerW: MetricValue<number>;
  powerCapacityW: MetricValue<number>;
  powerLoadPct: MetricValue<number>;
  powerDenominatorW: number | null;
  exhaustTempC: MetricValue<number>;
  healthStatus: MetricValue<RoomHealthStatus>;
  thermalHealth: MetricValue<RoomHealthStatus>;
}

export interface SimulatedRackSummary extends RackSummary {
  __simulation: true;
  metricSource: 'simulation';
  simulationBatchId: string;
}

export interface RoomAggregateMetrics {
  mode: 'production' | 'simulation';
  rackCount: number;
  excludedSimulationCount: number;
  simulationIsolated: boolean;
  totalU: number;
  usedU: MetricValue<number>;
  freeU: MetricValue<number>;
  uUtilizationPct: MetricValue<number>;
  ratedPowerW: MetricValue<number>;
  measuredPowerW: MetricValue<number>;
  powerCapacityW: MetricValue<number>;
  powerLoadPct: MetricValue<number>;
  hottestExhaustTempC: MetricValue<number>;
  hottestRackName: string | null;
  healthStatus: MetricValue<RoomHealthStatus>;
  healthCounts: Record<RoomHealthStatus, number>;
}

export const SIMULATION_RACK_ID_PREFIX = 'sim-rack-';
export const PREVIEW_RACK_ID_PREFIX = '__preview__:';
export const DEFAULT_TELEMETRY_STALE_MS = 15 * 60 * 1000;
export const THERMAL_ESTIMATE_MODEL_VERSION = 'ashrae-linear-v1';

const NON_U_MOUNT_KINDS = new Set(['zero_u', 'side_mount', 'floor']);

const HEALTH_RANK: Readonly<Record<RoomHealthStatus, number>> = {
  critical: 4,
  warning: 3,
  normal: 2,
  maintenance: 1,
  unknown: 0,
};

function round1(val: number): number {
  return Math.round(val * 10) / 10;
}

function isFiniteNonNeg(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v) && v >= 0;
}

function isFinitePositive(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v) && v > 0;
}

function isTimestampStale(
  observedAt: string | null | undefined,
  nowMs: number,
  staleAfterMs: number,
): boolean {
  if (!observedAt) return false;
  const parsed = Date.parse(observedAt);
  if (!Number.isFinite(parsed)) return true;
  return nowMs - parsed > staleAfterMs;
}

/**
 * ROOM-014: Identify synthetic / simulation racks so they are never mixed
 * into production CMDB counts, alerts, or optical statistics.
 */
export function isSimulationRack(
  rack: Pick<RackSummary, 'id'> & {
    __simulation?: boolean;
    metricSource?: MetricSource;
  },
): boolean {
  if (!rack) return false;
  if (rack.__simulation === true || rack.metricSource === 'simulation') {
    return true;
  }
  const id = String(rack.id || '');
  return id.startsWith(SIMULATION_RACK_ID_PREFIX) || id.startsWith('demo-rack-');
}

export function isSyntheticPreviewRack(rack: Pick<RackSummary, 'id'>): boolean {
  const id = String(rack?.id || '');
  return id.startsWith(PREVIEW_RACK_ID_PREFIX) || id.startsWith('spatial-preview-');
}

/**
 * ROOM-014: Strip any simulation or synthetic preview racks before running
 * production CMDB statistics, reconciliation, alerting, or optical summaries.
 */
export function filterProductionRacks<T extends Pick<RackSummary, 'id'>>(
  racks: readonly T[],
): T[] {
  const out: T[] = [];
  for (let i = 0; i < racks.length; i++) {
    const r = racks[i];
    if (!r || !r.id) continue;
    if (isSimulationRack(r) || isSyntheticPreviewRack(r)) continue;
    out.push(r);
  }
  return out;
}

/**
 * ROOM-014: Generate an isolated, explicitly tagged simulation rack dataset
 * (e.g. 10 / 100 / 300 / 1000 racks) for performance benchmarking or layout demo.
 * Every item carries `__simulation: true` and `metricSource: 'simulation'`.
 */
export function createSimulationRacks(
  count: number,
  batchId = 'sim-benchmark',
): SimulatedRackSummary[] {
  const safeCount = Math.max(0, Math.floor(Number.isFinite(count) ? count : 0));
  const racks: SimulatedRackSummary[] = new Array(safeCount);
  for (let i = 0; i < safeCount; i++) {
    const ratio = safeCount > 0 ? i / safeCount : 0;
    const zoneTag =
      ratio < 0.2 ? 'CORE' : ratio < 0.64 ? 'SRV' : ratio < 0.82 ? 'FW' : 'APP';
    const powerW =
      zoneTag === 'SRV'
        ? 2800 + (i % 5) * 450
        : zoneTag === 'CORE'
          ? 2200 + (i % 4) * 300
          : 1600 + (i % 3) * 250;
    const usedU = Math.min(40, 12 + ((i * 3) % 26));
    const capacityW = 6000;
    racks[i] = {
      id: `${SIMULATION_RACK_ID_PREFIX}${batchId}-${i + 1}`,
      name: `${zoneTag}-${String(i + 1).padStart(4, '0')}`,
      datacenter: 'SIM-DC-01',
      site_label: 'SIM-DC-01',
      floor: '2F',
      room: '模拟测试机房',
      row: String.fromCharCode(65 + (Math.floor(i / 10) % 26)),
      total_u: 42,
      description: 'Isolated simulation benchmark rack (not persisted to CMDB)',
      status: 'active',
      created_at: '',
      updated_at: '',
      device_count: 10,
      front_used: 10,
      rear_used: 0,
      used_u: usedU,
      available_u: 42 - usedU,
      u_utilization_pct: Math.round((usedU / 42) * 100),
      power_capacity_watts: capacityW,
      power_used_watts: powerW,
      power_utilization_pct: Math.round((powerW / capacityW) * 100),
      monitored_device_count: 0,
      healthy_device_count: 0,
      offline_device_count: 0,
      unknown_monitoring_device_count: 10,
      unlinked_asset_count: 0,
      unmonitored_device_count: 10,
      invalid_device_count: 0,
      health_status: 'unknown',
      data_quality_status: 'complete',
      __simulation: true,
      metricSource: 'simulation',
      simulationBatchId: batchId,
    };
  }
  return racks;
}

/**
 * ROOM-001 & ROOM-003: Honest CMDB <-> 2D Plan <-> 3D Viewport asset reconciliation.
 * - Keyed strictly by canonical CMDB rack ID (`rack.id` matched against `item.rack_id` / `item.asset_id`).
 * - Never fabricates phantom racks to pad counts.
 * - Never counts non-rack plan items (ODF, CRAC, PDU, UPS, wall, column, tray, schematic) as racks.
 * - Excludes simulation/preview placeholders from production CMDB counts.
 */
export function reconcileRoomAssets(
  registeredRacks: readonly RackSummary[],
  planItems: readonly ReconcilablePlanItem[] | null | undefined,
  visibleRackIds?: ReadonlySet<string> | readonly string[] | null,
  opts: ReconcileRoomAssetsOptions = {},
): RoomAssetReconciliation {
  const zh = opts.zh ?? true;

  // 1. Deduplicate authoritative CMDB racks by rack.id (strictly excluding sim/preview items)
  const registeredById = new Map<string, RackSummary>();
  for (let i = 0; i < registeredRacks.length; i++) {
    const rack = registeredRacks[i];
    if (!rack) continue;
    const id = String(rack.id || '').trim();
    if (!id) continue;
    if (isSimulationRack(rack) || isSyntheticPreviewRack(rack)) continue;
    if (!registeredById.has(id)) {
      registeredById.set(id, rack);
    }
  }

  const missingReasons: RoomAssetMissingReason[] = [];
  const locatedIdSet = new Set<string>();
  const unboundPlanItemIds: string[] = [];
  let excludedNonRackItemCount = 0;
  const hasPlan = Array.isArray(planItems);

  // 2. Match strictly `item_type === 'rack'` plan items by CMDB rack ID
  if (hasPlan) {
    for (let i = 0; i < planItems.length; i++) {
      const item = planItems[i];
      if (!item) continue;
      if (item.item_type !== 'rack') {
        excludedNonRackItemCount += 1;
        continue;
      }
      const boundId = String(item.rack_id || item.asset_id || '').trim();
      if (!boundId || !registeredById.has(boundId)) {
        unboundPlanItemIds.push(item.id);
        missingReasons.push({
          planItemId: item.id,
          name: item.label || item.id,
          code: 'unbound_plan_rack',
          detail: zh
            ? `2D 平面图机柜占位「${item.label || item.id}」未绑定当前范围的 CMDB 机柜 ID`
            : `2D plan rack item "${item.label || item.id}" is not bound to a registered CMDB rack ID`,
        });
        continue;
      }
      if (locatedIdSet.has(boundId)) {
        missingReasons.push({
          rackId: boundId,
          planItemId: item.id,
          name: registeredById.get(boundId)?.name || boundId,
          code: 'duplicate_plan_binding',
          detail: zh
            ? `机柜「${registeredById.get(boundId)?.name || boundId}」在 2D 平面图中存在重复绑定，仅计入 1 次`
            : `Rack "${registeredById.get(boundId)?.name || boundId}" has duplicate 2D plan bindings; counted once`,
        });
        continue;
      }
      locatedIdSet.add(boundId);
    }
  }

  // 3. Identify unlocated CMDB racks
  const unlocatedRacks: RackSummary[] = [];
  for (const [id, rack] of registeredById.entries()) {
    if (!locatedIdSet.has(id)) {
      unlocatedRacks.push(rack);
      missingReasons.push({
        rackId: id,
        name: rack.name || id,
        code: hasPlan ? 'unlocated_in_2d_plan' : 'no_2d_plan',
        detail: hasPlan
          ? zh
            ? `机柜「${rack.name || id}」已在 CMDB 登记，但尚未在 2D 平面图定位`
            : `Rack "${rack.name || id}" is registered in CMDB but unlocated in 2D floor plan`
          : zh
            ? `当前机房尚未建立 2D 平面图，机柜「${rack.name || id}」暂无实测坐标`
            : `No 2D floor plan exists yet; rack "${rack.name || id}" has no measured coordinates`,
      });
    }
  }

  const registeredCount = registeredById.size;
  const locatedCount = locatedIdSet.size;
  const locatedRackIds = Array.from(locatedIdSet);

  // 4. Compute visible vs filtered counts strictly against authoritative CMDB IDs
  const baselineIdSet = locatedCount > 0 ? locatedIdSet : new Set(registeredById.keys());
  let visibleCount: number;
  let filteredOutCount: number;

  if (visibleRackIds === undefined || visibleRackIds === null) {
    visibleCount = baselineIdSet.size;
    filteredOutCount = 0;
  } else {
    const rawVisibleSet =
      visibleRackIds instanceof Set
        ? visibleRackIds
        : new Set(Array.from(visibleRackIds, (id) => String(id || '').trim()));
    const visibleRegistered = new Set<string>();
    for (const id of rawVisibleSet) {
      if (registeredById.has(id)) {
        visibleRegistered.add(id);
      }
    }
    visibleCount = visibleRegistered.size;
    filteredOutCount = 0;
    for (const id of baselineIdSet) {
      if (!visibleRegistered.has(id)) {
        filteredOutCount += 1;
        const rack = registeredById.get(id);
        missingReasons.push({
          rackId: id,
          name: rack?.name || id,
          code: 'filtered_out',
          detail: zh
            ? `机柜「${rack?.name || id}」被当前筛选条件隐藏`
            : `Rack "${rack?.name || id}" is hidden by active filters`,
        });
      }
    }
  }

  // 5. Build honest summary label
  let summaryLabel: string;
  if (filteredOutCount > 0 && unlocatedRacks.length === 0) {
    const denom = locatedCount > 0 ? locatedCount : registeredCount;
    summaryLabel = zh
      ? `当前可见 ${visibleCount} / ${locatedCount > 0 ? '已定位' : '已登记'} ${denom}`
      : `Visible ${visibleCount} / ${locatedCount > 0 ? 'Located' : 'Registered'} ${denom}`;
  } else if (filteredOutCount > 0) {
    summaryLabel = zh
      ? `已登记 ${registeredCount} · 已定位 ${locatedCount} · 待定位 ${unlocatedRacks.length} · 当前可见 ${visibleCount}`
      : `Registered ${registeredCount} · Located ${locatedCount} · Unlocated ${unlocatedRacks.length} · Visible ${visibleCount}`;
  } else if (unlocatedRacks.length > 0) {
    summaryLabel = zh
      ? `已登记 ${registeredCount} · 已定位 ${locatedCount} · 待定位 ${unlocatedRacks.length}`
      : `Registered ${registeredCount} · Located ${locatedCount} · Unlocated ${unlocatedRacks.length}`;
  } else {
    summaryLabel = zh
      ? `已登记 ${registeredCount} · 已定位 ${locatedCount}`
      : `Registered ${registeredCount} · Located ${locatedCount}`;
  }

  return {
    registeredCount,
    locatedCount,
    unlocatedRacks,
    visibleCount,
    filteredOutCount,
    locatedRackIds,
    unboundPlanItemIds,
    excludedNonRackItemCount,
    missingReasons,
    summaryLabel,
  };
}

interface UOccupancyResult {
  totalU: number;
  usedU: number;
  freeU: number;
  maxContiguousFreeU: number | null;
  fromIntervals: boolean;
}

function computeDeduplicatedUOccupancy(
  rack: RackSummary,
  layout?: RackLayout | null,
): UOccupancyResult {
  const rawTotalU = layout?.total_u ?? rack.total_u ?? 0;
  const totalU = Math.max(0, Math.floor(Number.isFinite(rawTotalU) ? rawTotalU : 0));

  if (totalU === 0) {
    return { totalU: 0, usedU: 0, freeU: 0, maxContiguousFreeU: 0, fromIntervals: true };
  }

  const devices: RackDevice[] | null = Array.isArray(layout?.devices)
    ? layout!.devices
    : Array.isArray(layout?.placements)
      ? layout!.placements
      : null;

  if (devices !== null) {
    const occupied = new Uint8Array(totalU);
    for (let i = 0; i < devices.length; i++) {
      const dev = devices[i];
      if (!dev) continue;
      if (dev.mount_kind && NON_U_MOUNT_KINDS.has(String(dev.mount_kind))) {
        continue;
      }
      if (dev.placement_status === 'invalid') {
        continue;
      }
      const startU = dev.start_u;
      const heightU = dev.height_u ?? dev.u_height;
      if (
        typeof startU !== 'number' ||
        !Number.isFinite(startU) ||
        startU < 1 ||
        startU > totalU ||
        typeof heightU !== 'number' ||
        !Number.isFinite(heightU) ||
        heightU <= 0
      ) {
        continue;
      }
      const startIdx = Math.floor(startU) - 1;
      const endIdx = Math.min(totalU, startIdx + Math.ceil(heightU));
      for (let u = startIdx; u < endIdx; u++) {
        occupied[u] = 1;
      }
    }

    let usedU = 0;
    let curRun = 0;
    let maxRun = 0;
    for (let u = 0; u < totalU; u++) {
      if (occupied[u] === 1) {
        usedU += 1;
        curRun = 0;
      } else {
        curRun += 1;
        if (curRun > maxRun) maxRun = curRun;
      }
    }
    return {
      totalU,
      usedU,
      freeU: totalU - usedU,
      maxContiguousFreeU: maxRun,
      fromIntervals: true,
    };
  }

  if (layout?.occupancy && (Array.isArray(layout.occupancy.front) || Array.isArray(layout.occupancy.rear))) {
    const occupied = new Uint8Array(totalU);
    const mark = (arr: number[] | undefined) => {
      if (!Array.isArray(arr)) return;
      for (let i = 0; i < arr.length; i++) {
        const slot = Math.floor(arr[i]);
        if (slot >= 1 && slot <= totalU) {
          occupied[slot - 1] = 1;
        }
      }
    };
    mark(layout.occupancy.front);
    mark(layout.occupancy.rear);
    let usedU = 0;
    let curRun = 0;
    let maxRun = 0;
    for (let u = 0; u < totalU; u++) {
      if (occupied[u] === 1) {
        usedU += 1;
        curRun = 0;
      } else {
        curRun += 1;
        if (curRun > maxRun) maxRun = curRun;
      }
    }
    return {
      totalU,
      usedU,
      freeU: totalU - usedU,
      maxContiguousFreeU: maxRun,
      fromIntervals: true,
    };
  }

  // Summary fallback: honest about inability to determine fragmented vs contiguous free U
  const usedU = Math.min(totalU, Math.max(0, Math.round(Number(rack.used_u) || 0)));
  const freeU = Math.max(0, totalU - usedU);
  const maxContiguousFreeU = freeU === 0 ? 0 : usedU === 0 ? totalU : null;
  return { totalU, usedU, freeU, maxContiguousFreeU, fromIntervals: false };
}

function readLayoutHardwareTempSensor(layout?: RackLayout | null): {
  tempC: number;
  observedAt: string | null;
} | null {
  const devices = layout?.devices ?? layout?.placements;
  if (!Array.isArray(devices) || devices.length === 0) return null;
  let maxTemp = -Infinity;
  let latestObservedAt: string | null = null;
  let count = 0;
  for (let i = 0; i < devices.length; i++) {
    const profile = devices[i]?.physical_port_profile;
    const temp = profile?.hardware_sensors?.temperature_c;
    if (typeof temp === 'number' && Number.isFinite(temp)) {
      count += 1;
      if (temp > maxTemp) maxTemp = temp;
      if (profile?.sampled_at) {
        if (!latestObservedAt || profile.sampled_at > latestObservedAt) {
          latestObservedAt = profile.sampled_at;
        }
      }
    }
  }
  return count > 0 ? { tempC: round1(maxTemp), observedAt: latestObservedAt } : null;
}

/**
 * ROOM-004 & ROOM-013: Honest rack health status derivation.
 * - Never defaults unknown/unmonitored/stale to 'normal'.
 * - Empty racks without faults yield 'unknown' (neutral, NOT fault and NOT green).
 */
export function deriveHonestRackHealth(
  rack: RackSummary,
  opts?: { isStale?: boolean },
): { status: RoomHealthStatus; monitoredEvidence: boolean } {
  const st = String(rack.health_status || '').trim().toLowerCase();
  const lifecycle = String(rack.status || '').trim().toLowerCase();
  const offlineCount = Math.max(0, Number(rack.offline_device_count) || 0);
  const monitoredCount = Math.max(0, Number(rack.monitored_device_count) || 0);
  const healthyCount = Math.max(0, Number(rack.healthy_device_count) || 0);
  const deviceCount = Math.max(0, Number(rack.device_count) || 0);

  if (opts?.isStale) {
    return { status: 'unknown', monitoredEvidence: false };
  }
  if (st === 'critical' || st === 'offline' || offlineCount > 0) {
    return { status: 'critical', monitoredEvidence: true };
  }
  if (st === 'warning' || st === 'partial' || st === 'degraded') {
    return { status: 'warning', monitoredEvidence: true };
  }
  if (st === 'maintenance' || lifecycle === 'maintenance') {
    return { status: 'maintenance', monitoredEvidence: false };
  }
  if (deviceCount === 0 || st === 'empty') {
    return { status: 'unknown', monitoredEvidence: false };
  }
  // Explicitly require positive monitoring evidence before declaring 'normal'
  const hasMonitoringEvidence = monitoredCount > 0 || healthyCount > 0;
  if ((st === 'healthy' || st === 'normal') && hasMonitoringEvidence) {
    return { status: 'normal', monitoredEvidence: true };
  }
  return { status: 'unknown', monitoredEvidence: false };
}

export function aggregateRoomHealthStatus(
  statuses: readonly RoomHealthStatus[],
): RoomHealthStatus {
  if (statuses.length === 0) return 'unknown';
  let best: RoomHealthStatus = 'unknown';
  let bestRank = HEALTH_RANK.unknown;
  for (let i = 0; i < statuses.length; i++) {
    const st = statuses[i];
    const rank = HEALTH_RANK[st] ?? 0;
    if (rank > bestRank) {
      best = st;
      bestRank = rank;
    }
  }
  return best;
}

/**
 * ROOM-004, ROOM-013 & ROOM-014: Compute rack metrics with strict provenance,
 * explicit denominators, deduplicated U intervals, and honest sensor vs estimate disclosure.
 */
export function computeRackMetrics(
  rack: RackSummary,
  layout?: RackLayout | null,
  opts: ComputeRackMetricsOptions = {},
): RackMetricsSnapshot {
  const isSimulation = Boolean(opts.isSimulation || isSimulationRack(rack));
  const scope: MetricScope = isSimulation ? 'simulation' : 'rack';
  const nowMs = opts.nowMs ?? Date.now();
  const staleAfterMs = opts.staleAfterMs ?? opts.telemetry?.staleAfterMs ?? DEFAULT_TELEMETRY_STALE_MS;

  // 1. U Occupancy (deduplicated U intervals when layout is available)
  const uOcc = computeDeduplicatedUOccupancy(rack, layout);
  const uSource: MetricSource = isSimulation ? 'simulation' : 'cmdb_calc';
  const uQuality: MetricQuality = isSimulation ? 'simulated' : 'verified';

  const usedU: MetricValue<number> = {
    value: uOcc.usedU,
    unit: 'U',
    source: uSource,
    quality: uQuality,
    scope,
    formulaNote: uOcc.fromIntervals
      ? '按机柜设备 U 位区间去重计算（前/后/重叠 U 位不重复计入）'
      : '源自 CMDB 机柜摘要 used_u 字段',
  };

  const freeU: MetricValue<number> = {
    value: uOcc.freeU,
    unit: 'U',
    source: uSource,
    quality: uQuality,
    scope,
    formulaNote: `${uOcc.totalU}U - ${uOcc.usedU}U`,
  };

  const maxContiguousFreeU: MetricValue<number> =
    uOcc.maxContiguousFreeU !== null
      ? {
          value: uOcc.maxContiguousFreeU,
          unit: 'U',
          source: uSource,
          quality: uQuality,
          scope,
          formulaNote: uOcc.fromIntervals
            ? '基于去重 U 位占用的最大连续可用 U 槽段'
            : uOcc.usedU === 0
              ? '空机柜全部 U 位连续可用'
              : '机柜已满，无剩余连续 U 位',
        }
      : {
          value: null,
          unit: 'U',
          source: 'no_data',
          quality: 'missing',
          scope,
          formulaNote: '缺少设备 U 位分布明细（RackLayout），无法准确计算最大连续可用 U',
        };

  const uUtilizationPct: MetricValue<number> =
    uOcc.totalU > 0
      ? {
          value: round1((uOcc.usedU / uOcc.totalU) * 100),
          unit: '%',
          source: uSource,
          quality: uQuality,
          scope,
          formulaNote: `${uOcc.usedU}U / ${uOcc.totalU}U`,
        }
      : {
          value: null,
          unit: '%',
          source: 'no_data',
          quality: 'missing',
          scope,
          formulaNote: '机柜总 U 数未配置（total_u <= 0）',
        };

  // 2. Power: strictly separate ratedPowerW (cmdb_calc) vs measuredPowerW (realtime PDU only)
  const rawCapacityW =
    layout?.power_capacity_watts ?? rack.power_capacity_watts ?? rack.power_capacity_w;
  const capacityW = isFinitePositive(rawCapacityW) ? rawCapacityW : null;

  const powerCapacityW: MetricValue<number> =
    capacityW !== null
      ? {
          value: capacityW,
          unit: 'W',
          source: isSimulation ? 'simulation' : 'cmdb_calc',
          quality: isSimulation ? 'simulated' : 'verified',
          scope,
          formulaNote: '源自 CMDB 机柜额定配电容量 power_capacity_watts',
        }
      : {
          value: null,
          unit: 'W',
          source: 'no_data',
          quality: 'missing',
          scope,
          formulaNote: 'CMDB 未配置机柜配电容量 power_capacity_watts',
        };

  let ratedVal: number | null = null;
  let ratedNote = '';
  const layoutDevices = layout?.devices ?? layout?.placements;
  if (Array.isArray(layoutDevices) && layoutDevices.length > 0) {
    let deviceSum = 0;
    let hasRatedDevice = false;
    for (let i = 0; i < layoutDevices.length; i++) {
      const pw = layoutDevices[i]?.power_watts;
      if (isFinitePositive(pw)) {
        deviceSum += pw;
        hasRatedDevice = true;
      }
    }
    if (hasRatedDevice) {
      ratedVal = round1(deviceSum);
      ratedNote = '源自机柜内已上架设备台账额定功率之和';
    }
  }
  if (ratedVal === null) {
    if (isFinitePositive(rack.power_used_watts)) {
      ratedVal = round1(rack.power_used_watts);
      ratedNote = '源自 CMDB 机柜台账汇总额定功耗 power_used_watts';
    } else if (rack.power_used_watts === 0 && (rack.device_count ?? 0) === 0) {
      ratedVal = 0;
      ratedNote = '空机柜（0 台设备），台账额定功耗为 0W';
    }
  }

  const ratedPowerW: MetricValue<number> =
    ratedVal !== null
      ? {
          value: ratedVal,
          unit: 'W',
          source: isSimulation ? 'simulation' : 'cmdb_calc',
          quality: isSimulation ? 'simulated' : 'verified',
          scope,
          formulaNote: ratedNote,
        }
      : {
          value: null,
          unit: 'W',
          source: 'no_data',
          quality: 'missing',
          scope,
          formulaNote: '缺少设备与机柜台账额定功耗数据',
        };

  const telemetry = opts.telemetry;
  const telemetryObservedAt = telemetry?.observedAt ?? null;
  const telemetryStale = isTimestampStale(telemetryObservedAt, nowMs, staleAfterMs);

  const measuredPowerW: MetricValue<number> =
    !isSimulation && telemetry && isFiniteNonNeg(telemetry.measuredPowerW)
      ? {
          value: round1(telemetry.measuredPowerW),
          unit: 'W',
          source: 'realtime',
          observedAt: telemetryObservedAt,
          quality: telemetryStale ? 'stale' : 'verified',
          scope: 'rack',
          formulaNote: telemetryStale
            ? 'PDU 实时遥测数据已过期（超过 staleness 阈值）'
            : 'PDU 实时遥测有功功率',
        }
      : {
          value: null,
          unit: 'W',
          source: 'no_data',
          observedAt: null,
          quality: 'missing',
          scope,
          formulaNote: isSimulation
            ? '模拟模式不包含真实 PDU 实时遥测'
            : '未接入 PDU 实时功率遥测',
        };

  // Explicit denominator power load %
  const useMeasuredForLoad =
    measuredPowerW.source === 'realtime' &&
    measuredPowerW.quality === 'verified' &&
    measuredPowerW.value !== null;
  const loadNumerator = useMeasuredForLoad ? measuredPowerW.value : ratedPowerW.value;
  const loadSource: MetricSource = useMeasuredForLoad
    ? 'realtime'
    : ratedPowerW.source;
  const loadQuality: MetricQuality = useMeasuredForLoad
    ? 'verified'
    : ratedPowerW.quality;

  const powerLoadPct: MetricValue<number> =
    loadNumerator !== null && capacityW !== null && capacityW > 0
      ? {
          value: round1((loadNumerator / capacityW) * 100),
          unit: '%',
          source: loadSource,
          observedAt: useMeasuredForLoad ? measuredPowerW.observedAt : null,
          quality: loadQuality,
          scope,
          formulaNote: `${useMeasuredForLoad ? 'PDU实测' : isSimulation ? '模拟负载' : '台账额定'} ${loadNumerator}W / 机柜容量 ${capacityW}W (power_capacity_watts)`,
        }
      : {
          value: null,
          unit: '%',
          source: 'no_data',
          quality: 'missing',
          scope,
          formulaNote:
            capacityW === null
              ? '缺少分母 power_capacity_watts，无法计算电力负载率'
              : '缺少有效功耗输入，无法计算电力负载率',
        };

  // 3. Exhaust Temperature: realtime sensor > model_estimate (with formula disclosure) > no_data
  const hwSensor = !isSimulation ? readLayoutHardwareTempSensor(layout) : null;
  let exhaustTempC: MetricValue<number>;

  if (!isSimulation && telemetry && typeof telemetry.exhaustTempC === 'number' && Number.isFinite(telemetry.exhaustTempC)) {
    exhaustTempC = {
      value: round1(telemetry.exhaustTempC),
      unit: '°C',
      source: 'realtime',
      observedAt: telemetryObservedAt,
      quality: telemetryStale ? 'stale' : 'verified',
      scope: 'rack',
      formulaNote: telemetryStale
        ? '机柜热通道温度传感器读数已过期'
        : '机柜热通道实测温度传感器',
    };
  } else if (hwSensor !== null) {
    const hwStale = isTimestampStale(hwSensor.observedAt, nowMs, staleAfterMs);
    exhaustTempC = {
      value: hwSensor.tempC,
      unit: '°C',
      source: 'realtime',
      observedAt: hwSensor.observedAt,
      quality: hwStale ? 'stale' : 'verified',
      scope: 'rack',
      formulaNote: hwStale
        ? '机柜内设备硬件温度传感器采样已过期'
        : '机柜内设备硬件温度传感器实测最高值',
    };
  } else {
    const powerInputW = useMeasuredForLoad
      ? measuredPowerW.value
      : ratedPowerW.value;
    if (powerInputW !== null && powerInputW > 0) {
      const supplyC =
        telemetry && typeof telemetry.supplyTempC === 'number' && Number.isFinite(telemetry.supplyTempC)
          ? telemetry.supplyTempC
          : (opts.supplyTempDefaultC ?? 19.5);
      const coeff = opts.thermalDeltaTCPerKw ?? 6.5;
      const deltaT = Math.min(35.5, (powerInputW / 1000) * coeff);
      const estC = round1(supplyC + deltaT);
      exhaustTempC = {
        value: estC,
        unit: '°C',
        source: isSimulation ? 'simulation' : 'model_estimate',
        quality: isSimulation ? 'simulated' : 'estimated',
        scope,
        modelVersion: THERMAL_ESTIMATE_MODEL_VERSION,
        formulaNote: `模型估算（非实测传感器）: T_exhaust = ${supplyC}°C + min(35.5, (${powerInputW}W / 1000) × ${coeff}°C/kW)；假设标准送风温度 ${supplyC}°C 与典型风道风量`,
      };
    } else {
      exhaustTempC = {
        value: null,
        unit: '°C',
        source: 'no_data',
        quality: 'missing',
        scope,
        formulaNote: '暂无实测温度传感器且缺少有效功耗输入',
      };
    }
  }

  // 4. Honest 5-state Alert Health & Thermal Health
  const monitoringStale = isTimestampStale(opts.monitoringObservedAt, nowMs, staleAfterMs);
  const derivedHealth = deriveHonestRackHealth(rack, { isStale: monitoringStale });
  const healthStatus: MetricValue<RoomHealthStatus> = {
    value: derivedHealth.status,
    unit: 'status',
    source: isSimulation
      ? 'simulation'
      : derivedHealth.status === 'unknown'
        ? monitoringStale
          ? 'realtime'
          : 'no_data'
        : derivedHealth.status === 'maintenance'
          ? 'cmdb_calc'
          : 'realtime',
    observedAt: opts.monitoringObservedAt ?? null,
    quality: isSimulation
      ? 'simulated'
      : monitoringStale
        ? 'stale'
        : derivedHealth.status === 'unknown'
          ? 'missing'
          : 'verified',
    scope,
    formulaNote: monitoringStale
      ? '监控采样已过期，健康状态降级为未知（unknown）'
      : derivedHealth.status === 'unknown'
        ? '无监控数据或空机柜，状态标记为未知（不默认绿色正常）'
        : undefined,
  };

  let thermalState: RoomHealthStatus = 'unknown';
  if (exhaustTempC.value !== null && exhaustTempC.quality !== 'stale') {
    if (exhaustTempC.value >= 42) thermalState = 'critical';
    else if (exhaustTempC.value >= 34) thermalState = 'warning';
    else thermalState = 'normal';
  }
  const thermalHealth: MetricValue<RoomHealthStatus> = {
    value: thermalState,
    unit: 'status',
    source: exhaustTempC.source,
    observedAt: exhaustTempC.observedAt ?? null,
    quality: exhaustTempC.quality,
    scope,
    modelVersion: exhaustTempC.modelVersion,
    formulaNote: exhaustTempC.formulaNote,
  };

  return {
    rackId: rack.id,
    rackName: rack.name,
    isSimulation,
    totalU: uOcc.totalU,
    usedU,
    freeU,
    maxContiguousFreeU,
    uUtilizationPct,
    ratedPowerW,
    measuredPowerW,
    powerCapacityW,
    powerLoadPct,
    powerDenominatorW: capacityW,
    exhaustTempC,
    healthStatus,
    thermalHealth,
  };
}

/**
 * ROOM-004 & ROOM-014: Aggregate room-level metrics while enforcing strict
 * simulation isolation (in production mode, simulation racks are automatically
 * excluded so they can never pollute CMDB room statistics or alert health).
 */
export function computeRoomAggregateMetrics(
  racks: readonly RackSummary[],
  opts?: {
    mode?: 'production' | 'simulation';
    layoutsByRackId?: ReadonlyMap<string, RackLayout> | Record<string, RackLayout>;
    telemetryByRackId?: ReadonlyMap<string, RackTelemetrySample> | Record<string, RackTelemetrySample>;
    nowMs?: number;
  },
): RoomAggregateMetrics {
  const mode = opts?.mode ?? 'production';
  const filtered: RackSummary[] = [];
  let excludedSimulationCount = 0;

  for (let i = 0; i < racks.length; i++) {
    const r = racks[i];
    if (!r || !r.id) continue;
    if (isSyntheticPreviewRack(r)) continue;
    const isSim = isSimulationRack(r);
    if (mode === 'production' && isSim) {
      excludedSimulationCount += 1;
      continue;
    }
    filtered.push(r);
  }

  const scope: MetricScope = mode === 'simulation' ? 'simulation' : 'room';
  const getLayout = (id: string): RackLayout | null => {
    if (!opts?.layoutsByRackId) return null;
    return opts.layoutsByRackId instanceof Map
      ? (opts.layoutsByRackId.get(id) ?? null)
      : (opts.layoutsByRackId[id] ?? null);
  };
  const getTelemetry = (id: string): RackTelemetrySample | null => {
    if (!opts?.telemetryByRackId) return null;
    return opts.telemetryByRackId instanceof Map
      ? (opts.telemetryByRackId.get(id) ?? null)
      : (opts.telemetryByRackId[id] ?? null);
  };

  let totalU = 0;
  let usedUSum = 0;
  let freeUSum = 0;
  let ratedPowerSum = 0;
  let hasRatedPower = false;
  let measuredPowerSum = 0;
  let hasMeasuredPower = false;
  let capacitySum = 0;
  let hasCapacity = false;
  let hottestTemp: MetricValue<number> = {
    value: null,
    unit: '°C',
    source: 'no_data',
    quality: 'missing',
    scope,
  };
  let hottestRackName: string | null = null;
  const healthList: RoomHealthStatus[] = [];
  const healthCounts: Record<RoomHealthStatus, number> = {
    normal: 0,
    warning: 0,
    critical: 0,
    maintenance: 0,
    unknown: 0,
  };

  for (let i = 0; i < filtered.length; i++) {
    const r = filtered[i];
    const m = computeRackMetrics(r, getLayout(r.id), {
      telemetry: getTelemetry(r.id),
      isSimulation: mode === 'simulation',
      nowMs: opts?.nowMs,
    });
    totalU += m.totalU;
    usedUSum += m.usedU.value ?? 0;
    freeUSum += m.freeU.value ?? 0;

    if (m.ratedPowerW.value !== null) {
      ratedPowerSum += m.ratedPowerW.value;
      hasRatedPower = true;
    }
    if (m.measuredPowerW.source === 'realtime' && m.measuredPowerW.value !== null) {
      measuredPowerSum += m.measuredPowerW.value;
      hasMeasuredPower = true;
    }
    if (m.powerCapacityW.value !== null) {
      capacitySum += m.powerCapacityW.value;
      hasCapacity = true;
    }
    if (
      m.exhaustTempC.value !== null &&
      (hottestTemp.value === null || m.exhaustTempC.value > hottestTemp.value)
    ) {
      hottestTemp = { ...m.exhaustTempC, scope };
      hottestRackName = r.name;
    }
    const hs = m.healthStatus.value ?? 'unknown';
    healthList.push(hs);
    healthCounts[hs] += 1;
  }

  const baseSource: MetricSource = mode === 'simulation' ? 'simulation' : 'cmdb_calc';
  const baseQuality: MetricQuality = mode === 'simulation' ? 'simulated' : 'verified';
  const aggHealth = aggregateRoomHealthStatus(healthList);

  const numeratorW = hasMeasuredPower
    ? measuredPowerSum
    : hasRatedPower
      ? ratedPowerSum
      : null;

  return {
    mode,
    rackCount: filtered.length,
    excludedSimulationCount,
    simulationIsolated: true,
    totalU,
    usedU: {
      value: usedUSum,
      unit: 'U',
      source: filtered.length > 0 ? baseSource : 'no_data',
      quality: filtered.length > 0 ? baseQuality : 'missing',
      scope,
    },
    freeU: {
      value: freeUSum,
      unit: 'U',
      source: filtered.length > 0 ? baseSource : 'no_data',
      quality: filtered.length > 0 ? baseQuality : 'missing',
      scope,
    },
    uUtilizationPct:
      totalU > 0
        ? {
            value: round1((usedUSum / totalU) * 100),
            unit: '%',
            source: baseSource,
            quality: baseQuality,
            scope,
            formulaNote: `${usedUSum}U / ${totalU}U`,
          }
        : { value: null, unit: '%', source: 'no_data', quality: 'missing', scope },
    ratedPowerW: hasRatedPower
      ? {
          value: round1(ratedPowerSum),
          unit: 'W',
          source: baseSource,
          quality: baseQuality,
          scope,
        }
      : { value: null, unit: 'W', source: 'no_data', quality: 'missing', scope },
    measuredPowerW: hasMeasuredPower
      ? {
          value: round1(measuredPowerSum),
          unit: 'W',
          source: 'realtime',
          quality: 'verified',
          scope,
        }
      : { value: null, unit: 'W', source: 'no_data', quality: 'missing', scope },
    powerCapacityW: hasCapacity
      ? {
          value: round1(capacitySum),
          unit: 'W',
          source: baseSource,
          quality: baseQuality,
          scope,
        }
      : { value: null, unit: 'W', source: 'no_data', quality: 'missing', scope },
    powerLoadPct:
      numeratorW !== null && hasCapacity && capacitySum > 0
        ? {
            value: round1((numeratorW / capacitySum) * 100),
            unit: '%',
            source: hasMeasuredPower ? 'realtime' : baseSource,
            quality: hasMeasuredPower ? 'verified' : baseQuality,
            scope,
            formulaNote: `${round1(numeratorW)}W / ${round1(capacitySum)}W`,
          }
        : { value: null, unit: '%', source: 'no_data', quality: 'missing', scope },
    hottestExhaustTempC: hottestTemp,
    hottestRackName,
    healthStatus: {
      value: aggHealth,
      unit: 'status',
      source:
        mode === 'simulation'
          ? 'simulation'
          : aggHealth === 'unknown'
            ? 'no_data'
            : aggHealth === 'maintenance'
              ? 'cmdb_calc'
              : 'realtime',
      quality:
        mode === 'simulation'
          ? 'simulated'
          : aggHealth === 'unknown'
            ? 'missing'
            : 'verified',
      scope,
    },
    healthCounts,
  };
}

export function getMetricSourceLabel(source: MetricSource, zh = true): string {
  switch (source) {
    case 'realtime':
      return zh ? '实时采集' : 'Realtime';
    case 'cmdb_calc':
      return zh ? '台账额定' : 'CMDB Ledger';
    case 'model_estimate':
      return zh ? '模型估算' : 'Model Estimate';
    case 'simulation':
      return zh ? '模拟演示' : 'Simulation';
    case 'no_data':
    default:
      return zh ? '暂无数据' : 'No Data';
  }
}

export function getHealthStatusLabel(status: RoomHealthStatus, zh = true): string {
  switch (status) {
    case 'normal':
      return zh ? '正常' : 'Normal';
    case 'warning':
      return zh ? '告警' : 'Warning';
    case 'critical':
      return zh ? '严重' : 'Critical';
    case 'maintenance':
      return zh ? '维护中' : 'Maintenance';
    case 'unknown':
    default:
      return zh ? '状态未知' : 'Unknown';
  }
}
