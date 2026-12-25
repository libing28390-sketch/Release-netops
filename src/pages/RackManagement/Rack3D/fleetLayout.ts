import { RackSummary } from '../types';

/** ROOM-002 / ROOM-006: Explicit provenance tag for every 3D room scene entity. */
export type SceneEntitySource = 'cmdb_asset' | 'plan_item' | 'schematic' | 'imported_glb';
export type DataCenterZoneKind = 'core_network' | 'compute' | 'security' | 'odf' | 'power_cooling' | 'general';
export type RackCabinetArchetype = 'standard' | 'chassis_core' | 'server' | 'odf';
export type PodSide = 'center' | 'left' | 'right';
export type AutoRowFacingMode = 'cold_aisle' | 'same_direction';
export type VerticalAnchor = 'bottom' | 'center';
export type SpatialCheckItemKind =
  | 'rack' | 'odf' | 'crac' | 'pdf' | 'pdu' | 'ups' | 'battery' | 'column' | 'door' | 'wall'
  | 'fire' | 'console' | 'hotspot' | 'asset' | 'fiber_tray' | 'power_tray' | 'imported_glb';
export type SpatialIssueKind =
  | 'out_of_bounds' | 'footprint_overlap' | 'wall_collision' | 'column_collision' | 'tray_collision' | 'invalid_geometry';
export type SpatialIssueSeverity = 'error' | 'warning';

export interface RackFleetPlacement {
  rack: RackSummary; instanceIndex: number; groupKey: string; groupLabel: string;
  zoneKind: DataCenterZoneKind; archetype: RackCabinetArchetype;
  /** +1 faces +Z (front toward +Z cold aisle), -1 faces -Z (face-to-face cold aisle per GB 50174-2017) */
  facing: 1 | -1; podSide?: PodSide; inferred: boolean;
  /** Explicit entity provenance (CMDB rack vs 2D plan vs schematic vs imported GLB) */
  entitySource?: SceneEntitySource;
  /** Optional explicit Three.js Y rotation in radians (defaults to facing === -1 ? Math.PI : 0) */
  rotationY?: number; position: [number, number, number];
}

export interface DataCenterColdAisleModel { id: string; label: string; z: number; width: number; centerX: number; spanX: number; enclosed: boolean; }

export interface DataCenterRowModel {
  id: string; label: string; zoneKind: DataCenterZoneKind; z: number;
  xMin: number; xMax: number; centerX: number; spanX: number;
  rackCount: number; totalPowerW: number; usedU: number; totalU: number;
  facing: 1 | -1; podSide?: PodSide; placements: RackFleetPlacement[];
}

export interface OdfTrayRoomSummary {
  id: string; tray_no: number; tray_code: string; label?: string; port_count: number;
  fiber_mode: string; connector_type?: string; occupied_count: number; reserved_count: number; fault_count: number;
}

export interface OdfFrameRoomInput {
  id: string; frame_code: string; name: string; vendor?: string; model?: string;
  site_label?: string; room?: string; row?: string; tray_count: number; ports_per_tray: number;
  total_cores: number; occupied_cores: number; reserved_cores: number; fault_cores: number;
  idle_cores?: number; utilization_pct: number; connector_type?: string; fiber_mode?: string;
  status?: string; trays?: OdfTrayRoomSummary[];
}

export interface DataCenterEquipmentPlacement {
  id: string; label: string; sublabel: string;
  kind:
    | 'crac' | 'pdf' | 'pdu' | 'ups' | 'battery' | 'odf' | 'column' | 'door'
    | 'wall' | 'fire' | 'console' | 'hotspot' | 'asset' | 'fiber_tray';
  cracRole?: 'inrow' | 'perimeter'; position: [number, number, number]; rotationY: number;
  width: number; height: number; depth: number; loadKw?: number; supplyTempC?: number;
  fiberCores?: number; odfFrame?: OdfFrameRoomInput | null; isPlaceholder?: boolean; entitySource?: SceneEntitySource;
}

interface RoomRectBounds { minX: number; maxX: number; minZ: number; maxZ: number; centerX: number; centerZ: number; width: number; depth: number; }

export interface DataCenterZoneModel {
  id: string; kind: DataCenterZoneKind; labelZh: string; labelEn: string;
  accentColor: string; rackCount: number; bounds: RoomRectBounds;
}

export interface DataCenterTraySegment {
  id: string; kind: 'fiber' | 'power'; start: [number, number, number]; end: [number, number, number];
  width: number; entitySource?: SceneEntitySource;
}

export interface DataCenterRoomModel {
  layoutSource?: 'measured' | 'schematic'; rows: DataCenterRowModel[]; coldAisles: DataCenterColdAisleModel[];
  zones: DataCenterZoneModel[]; cracUnits: DataCenterEquipmentPlacement[]; pdfCabinets: DataCenterEquipmentPlacement[];
  upsUnits: DataCenterEquipmentPlacement[]; batteryUnits: DataCenterEquipmentPlacement[];
  odfUnits: DataCenterEquipmentPlacement[]; customFacilities?: DataCenterEquipmentPlacement[];
  trays: DataCenterTraySegment[]; bounds: RoomRectBounds & { ceilingY: number };
  totals: {
    rackCount: number; totalPowerKw: number; cracCount: number; pdfCount: number; odfCount: number;
    avgUtilizationPct: number; peakPowerRackName: string; peakPowerKw: number; hottestRackName: string; hottestTempC: number;
  };
}

export interface RackPowerMetrics {
  watts: number; kw: number; capacityWatts: number; utilizationPct: number;
  color: string; tier: 'idle' | 'low' | 'normal' | 'high' | 'critical';
}

export interface RackThermalMetrics {
  watts: number; supplyC: number; exhaustC: number; exhaustTempC: number; deltaT: number;
  plumeIntensity: number; color: string; tier: 'cold' | 'cool' | 'warm' | 'hot' | 'critical';
}

export interface RoomCoordinateOrigin { originX_m: number; originY_m: number; width_m: number; depth_m: number; ceilingY_m?: number; }
export interface PlanPose2D { x_m: number; y_m: number; z_m: number; width_m: number; depth_m: number; height_m: number; rotation_deg: number; }
export interface WorldPose3D {
  position: [number, number, number]; bottomY_m: number; centerY_m: number;
  width_m: number; depth_m: number; height_m: number; rotationY_rad: number; facing: 1 | -1; anchor: VerticalAnchor;
}

export interface RoomSpatialCheckItem {
  id: string; label: string; kind: SpatialCheckItemKind; entitySource: SceneEntitySource;
  position: [number, number, number]; width: number; height: number; depth: number; rotationY?: number;
  allowedOverlapWithIds?: readonly string[]; allowWallContact?: boolean; allowColumnContact?: boolean;
}

export interface RoomSpatialBounds { minX: number; maxX: number; minZ: number; maxZ: number; floorY?: number; ceilingY?: number; }

export interface RoomSpatialIssue {
  id: string; kind: SpatialIssueKind; severity: SpatialIssueSeverity; itemId: string; itemLabel: string;
  otherItemId?: string; otherItemLabel?: string; message: string; overlapMeters?: { x: number; y: number; z: number };
}

export interface RoomSpatialIntegrityReport { valid: boolean; errorCount: number; warningCount: number; checkedItemCount: number; issues: RoomSpatialIssue[]; }

export const ZONE_META: Record<DataCenterZoneKind, { zh: string; en: string; color: string; order: number }> = {
  core_network: { zh: '核心网络区', en: 'Core Network', color: '#0ea5e9', order: 1 },
  security: { zh: '安全边界区', en: 'Security Zone', color: '#f43f5e', order: 2 },
  compute: { zh: '算力服务器区', en: 'Compute Zone', color: '#10b981', order: 3 },
  odf: { zh: 'ODF 光配区', en: 'ODF Zone', color: '#eab308', order: 4 },
  power_cooling: { zh: '供配电/制冷区', en: 'Power & Cooling', color: '#818cf8', order: 5 },
  general: { zh: '综合机柜区', en: 'General Racks', color: '#38bdf8', order: 6 },
};

const makeRectBounds = (minX: number, maxX: number, minZ: number, maxZ: number): RoomRectBounds => ({
  minX, maxX, minZ, maxZ, centerX: (minX + maxX) / 2, centerZ: (minZ + maxZ) / 2, width: maxX - minX, depth: maxZ - minZ,
});

const joinLower = (...parts: Array<string | undefined>) => parts.filter(Boolean).join(' ').toLowerCase();

export function inferRackZoneKind(rack: RackSummary): DataCenterZoneKind {
  const hay = joinLower(rack.cooling_zone, rack.room, rack.row, rack.name, rack.description, rack.remarks);
  if (/(odf|光配|配线架|光纤配线|mdf|patch)/.test(hay)) return 'odf';
  if (/(安全|防火墙|dmz|sec|firewall|waf|bastion)/.test(hay)) return 'security';
  if (/(算力|服务器|计算|存储|gpu|compute|server|storage|cloud|db|大数据)/.test(hay)) return 'compute';
  if (/(核心|路由|骨干|交换|网络|core|spine|router|switch|net|ne40|n610|s6850|ce128)/.test(hay)) return 'core_network';
  return 'core_network';
}

export function inferRackArchetype(rack: RackSummary, zoneKind: DataCenterZoneKind): RackCabinetArchetype {
  if (zoneKind === 'odf') return 'odf';
  const hay = joinLower(rack.name, rack.description, rack.remarks, rack.cooling_zone);
  if (/(odf|光配|配线架)/.test(hay)) return 'odf';
  if (/(ne40|ne5000|n610|s10500|c9407|ce128|n18000|框式|核心路由|spine|chassis)/.test(hay)) return 'chassis_core';
  if (zoneKind === 'compute' || /(srv|server|算力|计算|存储|gpu)/.test(hay)) return 'server';
  return (rack.power_used_watts || 0) >= 3500 || (rack.used_u || 0) >= 18 ? 'chassis_core' : 'standard';
}

const POWER_TIERS: ReadonlyArray<[number, string, RackPowerMetrics['tier']]> = [
  [80, '#ef4444', 'critical'], [60, '#f59e0b', 'high'], [35, '#10b981', 'normal'], [0, '#38bdf8', 'low'],
];

export function computeRackPowerMetrics(rack: RackSummary): RackPowerMetrics {
  const watts = Math.max(0, Number(rack.power_used_watts) || 0);
  const kw = Number((watts / 1000).toFixed(2));
  const configuredCap = Math.max(0, Number(rack.power_capacity_watts || rack.power_capacity_w || 0));
  const capacityWatts = configuredCap > 0 ? configuredCap : 6000;
  if (watts <= 0) return { watts, kw, capacityWatts, utilizationPct: 0, color: '#334155', tier: 'idle' };
  const utilizationPct = rack.power_utilization_pct != null && Number.isFinite(rack.power_utilization_pct)
    ? Math.max(0, Math.min(100, Math.round(rack.power_utilization_pct)))
    : Math.max(0, Math.min(100, Math.round((watts / capacityWatts) * 100)));
  const [, color, tier] = POWER_TIERS.find(([min]) => utilizationPct >= min) ?? POWER_TIERS[POWER_TIERS.length - 1];
  return { watts, kw, capacityWatts, utilizationPct, color, tier };
}

const THERMAL_TIERS: ReadonlyArray<[number, string, RackThermalMetrics['tier']]> = [
  [42, '#ef4444', 'critical'], [34, '#f97316', 'hot'], [27, '#f59e0b', 'warm'], [21, '#06b6d4', 'cool'],
];

export function computeRackThermalMetrics(rack: RackSummary): RackThermalMetrics {
  const watts = Math.max(0, Number(rack.power_used_watts) || 0);
  const supplyC = 19.5;
  const deltaT = Number(Math.min(35.5, (watts / 1000) * 6.5).toFixed(1));
  const exhaustC = Number((supplyC + deltaT).toFixed(1));
  const plumeIntensity = watts > 0 ? Number(Math.min(1, Math.max(0.25, deltaT / 22)).toFixed(2)) : 0;
  const hit = watts > 0 ? THERMAL_TIERS.find(([min]) => exhaustC >= min) : undefined;
  return { watts, supplyC, exhaustC, exhaustTempC: exhaustC, deltaT, plumeIntensity, color: hit ? hit[1] : '#1d4ed8', tier: hit ? hit[2] : 'cold' };
}

const NATURAL_COLLATOR = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
const compareText = (a = '', b = '') => (a === b ? 0 : NATURAL_COLLATOR.compare(a, b));

const CAB_W = 0.82;
const CAB_D = 0.96;
const CAB_H = 2.0;
const FLUSH_GAP = 0.02;
const CABINET_PITCH_X = 0.84;
const PDF_W = 0.82;
const INROW_CRAC_W = 0.84;
const CENTRAL_CORRIDOR_W = 1.8;
const COLD_OR_HOT_PITCH_Z = 2.16;
const ZONE_CORRIDOR_PITCH_Z = 2.76;

function splitBalancedChunks<T>(items: T[], targetCols: number, forceEvenChunks: boolean): T[][] {
  if (!items.length) return [];
  let numChunks = Math.max(1, Math.ceil(items.length / targetCols));
  if (forceEvenChunks && items.length >= 4 && numChunks % 2 !== 0) numChunks += 1;
  const base = Math.floor(items.length / numChunks);
  const rem = items.length % numChunks;
  const chunks: T[][] = [];
  for (let i = 0, offset = 0; i < numChunks; i++) {
    const size = base + (i < rem ? 1 : 0);
    if (size > 0) chunks.push(items.slice(offset, offset + size));
    offset += size;
  }
  return chunks;
}

function pickOptimalPodColumns(rackCount: number, useDualPod: boolean): number {
  if (!useDualPod) return 12;
  if (rackCount <= 3) return rackCount;
  let bestCols = 9;
  let bestScore = -Infinity;
  for (const cols of [10, 9, 8, 7, 11, 12]) {
    let chunks = Math.ceil(rackCount / cols);
    if (rackCount >= 4 && chunks % 2 !== 0) chunks += 1;
    const avgPerRow = rackCount / chunks;
    if (avgPerRow > 12) continue;
    const score = (Math.ceil(chunks / 2) % 2 === 0 ? 100 : 0) + (avgPerRow >= 6 ? 35 : avgPerRow >= 4 ? 15 : 0) - Math.abs(avgPerRow - 9) * 4;
    if (score > bestScore) { bestScore = score; bestCols = cols; }
  }
  return bestCols;
}

const computeRackSpanWithMidCrac = (rackCount: number) =>
  rackCount <= 0 ? 0 : rackCount * CABINET_PITCH_X - FLUSH_GAP + (rackCount >= 7 ? INROW_CRAC_W + FLUSH_GAP : 0);

const r3 = (n: number) => Number(n.toFixed(3));

export function buildRackFleetLayout(
  racks: RackSummary[],
  opts?: { entitySource?: SceneEntitySource; facingMode?: AutoRowFacingMode },
): RackFleetPlacement[] {
  type EnrichedItem = { rack: RackSummary; zoneKind: DataCenterZoneKind; archetype: RackCabinetArchetype };
  const ordered: EnrichedItem[] = racks
    .map(rack => { const zoneKind = inferRackZoneKind(rack); return { rack, zoneKind, archetype: inferRackArchetype(rack, zoneKind) }; })
    .sort((a, b) =>
      (ZONE_META[a.zoneKind].order - ZONE_META[b.zoneKind].order) ||
      compareText(a.rack.site_label, b.rack.site_label) ||
      compareText(a.rack.floor, b.rack.floor) ||
      compareText(a.rack.room, b.rack.room) ||
      compareText(a.rack.row, b.rack.row) ||
      compareText(a.rack.name, b.rack.name),
    );
  const groups = new Map<string, EnrichedItem[]>();
  for (const item of ordered) {
    const key = [item.zoneKind, item.rack.site_label, item.rack.floor, item.rack.room, item.rack.row].map(v => v || '—').join(' / ');
    (groups.get(key) ?? groups.set(key, []).get(key)!).push(item);
  }
  const useDualPod = ordered.length > 24;
  const zoneGroupsMap = new Map<DataCenterZoneKind, Array<{ groupKey: string; items: EnrichedItem[] }>>();
  groups.forEach((items, groupKey) => {
    const zk = items[0].zoneKind;
    (zoneGroupsMap.get(zk) ?? zoneGroupsMap.set(zk, []).get(zk)!).push({ groupKey, items });
  });
  interface PendingRow { groupKey: string; displayLabel: string; zoneKind: DataCenterZoneKind; podSide: PodSide; z: number; facing: 1 | -1; items: EnrichedItem[]; }
  const pendingRows: PendingRow[] = [];
  let zCursor = 0;
  let hasPlacedAnyZone = false;
  Array.from(zoneGroupsMap.entries()).sort(([a], [b]) => ZONE_META[a].order - ZONE_META[b].order).forEach(([zoneKind, zGroups]) => {
    if (hasPlacedAnyZone) zCursor += ZONE_CORRIDOR_PITCH_Z;
    hasPlacedAnyZone = true;
    const targetCols = pickOptimalPodColumns(zGroups.reduce((s, g) => s + g.items.length, 0), useDualPod);
    const zoneChunks = zGroups.flatMap(({ groupKey, items }) => {
      const r0 = items[0].rack;
      const displayLabel = [ZONE_META[zoneKind].zh, r0.site_label, r0.floor, r0.room, r0.row].filter(v => v && v !== '—').join(' / ');
      return splitBalancedChunks(items, targetCols, useDualPod && items.length >= 4).map(chunk => ({ groupKey, displayLabel, items: chunk }));
    });
    const bandFacing = (idx: number): 1 | -1 => (opts?.facingMode === 'same_direction' ? 1 : idx % 2 === 0 ? 1 : -1);
    const step = useDualPod ? 2 : 1;
    for (let i = 0, bandIdx = 0; i < zoneChunks.length; i += step, bandIdx++) {
      if (bandIdx > 0) zCursor += COLD_OR_HOT_PITCH_Z;
      const z = r3(zCursor);
      const facing = bandFacing(bandIdx);
      const first = zoneChunks[i];
      pendingRows.push({ groupKey: first.groupKey, displayLabel: first.displayLabel, zoneKind, podSide: useDualPod ? 'left' : 'center', z, facing, items: first.items });
      if (useDualPod && zoneChunks[i + 1]) {
        const second = zoneChunks[i + 1];
        pendingRows.push({ groupKey: second.groupKey, displayLabel: second.displayLabel, zoneKind, podSide: 'right', z, facing, items: second.items });
      }
    }
  });
  const maxSpan = (side: PodSide) => Math.max(0, ...pendingRows.filter(r => r.podSide === side).map(r => computeRackSpanWithMidCrac(r.items.length)));
  const maxCenterSpan = maxSpan('center');
  const maxLeftSpan = maxSpan('left');
  const placements: RackFleetPlacement[] = [];
  for (const row of pendingRows) {
    const hasMidCrac = row.items.length >= 7;
    const splitIdx = hasMidCrac ? Math.floor(row.items.length / 2) : row.items.length;
    const firstLeft = row.podSide === 'left'
      ? -(CENTRAL_CORRIDOR_W / 2) - INROW_CRAC_W - FLUSH_GAP - maxLeftSpan
      : row.podSide === 'right'
        ? CENTRAL_CORRIDOR_W / 2 + PDF_W + FLUSH_GAP
        : -maxCenterSpan / 2;
    row.items.forEach((item, col) => {
      const xCenter = firstLeft + CAB_W / 2 + col * CABINET_PITCH_X + (hasMidCrac && col >= splitIdx ? INROW_CRAC_W + FLUSH_GAP : 0);
      const isSim = /^(sim-rack-|demo-rack-|__preview__:)/.test(item.rack.id);
      placements.push({
        rack: item.rack, instanceIndex: placements.length, groupKey: row.groupKey, groupLabel: row.displayLabel || row.groupKey,
        zoneKind: item.zoneKind, archetype: item.archetype, facing: row.facing, podSide: row.podSide, inferred: true,
        entitySource: opts?.entitySource ?? (isSim ? 'schematic' : 'cmdb_asset'),
        rotationY: row.facing === -1 ? Math.PI : 0, position: [r3(xCenter), 1.0, row.z],
      });
    });
  }
  return placements;
}

/** Derive a GB 50174-2017 & GB 50462-2015 compliant modular Data Center hall model. */
export function buildDataCenterRoomModel(
  placements: RackFleetPlacement[],
  odfFrames: OdfFrameRoomInput[] = [],
  opts?: { facingMode?: AutoRowFacingMode },
): DataCenterRoomModel {
  if (!placements.length) {
    return {
      layoutSource: 'schematic', rows: [], coldAisles: [], zones: [],
      cracUnits: [], pdfCabinets: [], upsUnits: [], batteryUnits: [], odfUnits: [], trays: [],
      bounds: { ...makeRectBounds(-6, 6, -5, 5), ceilingY: 4.25 },
      totals: {
        rackCount: 0, totalPowerKw: 0, cracCount: 0, pdfCount: 0, odfCount: 0,
        avgUtilizationPct: 0, peakPowerRackName: '—', peakPowerKw: 0, hottestRackName: '—', hottestTempC: 19.5,
      },
    };
  }
  const rowBucketMap = new Map<string, RackFleetPlacement[]>();
  for (const p of placements) {
    const key = `${p.podSide || 'center'}::${p.position[2].toFixed(2)}`;
    (rowBucketMap.get(key) ?? rowBucketMap.set(key, []).get(key)!).push(p);
  }
  const podOrder: Record<PodSide, number> = { left: 0, center: 1, right: 2 };
  const sortedRowEntries = Array.from(rowBucketMap.entries()).sort(([ka], [kb]) => {
    const [podA, zA] = ka.split('::');
    const [podB, zB] = kb.split('::');
    return (Number(zA) - Number(zB)) || ((podOrder[podA as PodSide] ?? 1) - (podOrder[podB as PodSide] ?? 1));
  });
  const rows: DataCenterRowModel[] = sortedRowEntries.map(([, list], idx) => {
    const sortedList = [...list].sort((a, b) => a.position[0] - b.position[0]);
    const z = Number(sortedList[0].position[2].toFixed(2));
    const xs = sortedList.map(it => it.position[0]);
    const xMin = Math.min(...xs) - CAB_W / 2;
    const xMax = Math.max(...xs) + CAB_W / 2;
    const { rack: sample, zoneKind, facing = 1, podSide = 'center' } = sortedList[0];
    const rowName = sample.row && sample.row !== '—' ? `ROW-${sample.row}` : `ROW-${String.fromCharCode(65 + (idx % 26))}`;
    const roomPrefix = sample.room && sample.room !== '—' ? `${sample.room} · ` : '';
    const podTag = podSide === 'left' ? 'L-' : podSide === 'right' ? 'R-' : '';
    return {
      id: `row-${idx}`, label: `${roomPrefix}${podTag}${rowName}`, zoneKind, z, xMin, xMax,
      centerX: (xMin + xMax) / 2, spanX: Math.max(CAB_W, xMax - xMin), rackCount: sortedList.length,
      totalPowerW: sortedList.reduce((s, it) => s + (Number(it.rack.power_used_watts) || 0), 0),
      usedU: sortedList.reduce((s, it) => s + (Number(it.rack.used_u) || 0), 0),
      totalU: sortedList.reduce((s, it) => s + Math.max(1, Number(it.rack.total_u) || 42), 0),
      facing, podSide, placements: sortedList,
    };
  });

  const cracUnits: DataCenterEquipmentPlacement[] = [];
  const pdfCabinets: DataCenterEquipmentPlacement[] = [];
  const upsUnits: DataCenterEquipmentPlacement[] = [];
  const batteryUnits: DataCenterEquipmentPlacement[] = [];
  const odfUnits: DataCenterEquipmentPlacement[] = [];
  const trays: DataCenterTraySegment[] = [];
  const FIBER_TRAY_Y = 2.68;
  const POWER_TRAY_Y = 2.34;
  let itModuleMinX = Infinity;
  let itModuleMaxX = -Infinity;

  rows.forEach((row, idx) => {
    const num = String(idx + 1).padStart(2, '0');
    const rotY = row.facing === -1 ? Math.PI : 0;
    const pdfX = r3(row.xMin - FLUSH_GAP - PDF_W / 2);
    const cracX = r3(row.xMax + FLUSH_GAP + INROW_CRAC_W / 2);
    const rowPowerKw = Math.max(0.8, Number((row.totalPowerW / 1000).toFixed(1)));
    itModuleMinX = Math.min(itModuleMinX, pdfX - PDF_W / 2);
    itModuleMaxX = Math.max(itModuleMaxX, cracX + INROW_CRAC_W / 2);
    pdfCabinets.push({
      id: `pdf-${idx + 1}`, label: `PDF-${num} 列头柜`, sublabel: `A/B ${rowPowerKw} kW`, kind: 'pdf',
      position: [pdfX, CAB_H / 2, row.z], rotationY: rotY, width: PDF_W, height: CAB_H, depth: CAB_D,
      loadKw: rowPowerKw, entitySource: 'schematic',
    });
    const pushInRowCrac = (id: string, label: string, sublabel: string, cx: number) =>
      cracUnits.push({
        id, label, sublabel, kind: 'crac', cracRole: 'inrow', position: [cx, CAB_H / 2, row.z],
        rotationY: rotY, width: INROW_CRAC_W, height: CAB_H, depth: CAB_D, supplyTempC: 19.5, entitySource: 'schematic',
      });
    for (let r = 1; r < row.placements.length; r++) {
      const prevX = row.placements[r - 1].position[0];
      const currX = row.placements[r].position[0];
      if (currX - prevX > 1.2) pushInRowCrac(`crac-row-${idx + 1}-mid`, `CRAC-${num}M`, '19.5°C · 行间', r3((prevX + currX) / 2));
    }
    pushInRowCrac(`crac-row-${idx + 1}`, `CRAC-${num}`, '19.5°C · 48%RH', cracX);
    row.xMin = pdfX - PDF_W / 2;
    row.xMax = cracX + INROW_CRAC_W / 2;
    row.centerX = (row.xMin + row.xMax) / 2;
    row.spanX = row.xMax - row.xMin;
  });

  const coldAisles: DataCenterColdAisleModel[] = [];
  if (opts?.facingMode !== 'same_direction') {
    const handled = new Set<number>();
    for (let i = 0; i < rows.length; i++) {
      if (handled.has(i)) continue;
      const rA = rows[i];
      const partnerIdx = rA.facing === 1 ? rows.findIndex((c, j) =>
        !handled.has(j) && j !== i && (c.podSide || 'center') === (rA.podSide || 'center') &&
        c.zoneKind === rA.zoneKind && c.facing === -1 && Math.abs((c.z - rA.z) - 2.16) < 0.35,
      ) : -1;
      handled.add(i);
      if (partnerIdx >= 0) {
        const rB = rows[partnerIdx];
        handled.add(partnerIdx);
        const minX = Math.min(rA.xMin, rB.xMin);
        const maxX = Math.max(rA.xMax, rB.xMax);
        coldAisles.push({
          id: `aisle-${rA.id}-${rB.id}`, label: `${rA.label} / ${rB.label}`,
          z: r3((rA.z + rB.z) / 2), width: 1.2, centerX: (minX + maxX) / 2, spanX: maxX - minX, enclosed: true,
        });
      } else {
        coldAisles.push({
          id: `aisle-${rA.id}`, label: rA.label, z: r3(rA.z + rA.facing * (CAB_D / 2 + 0.6)),
          width: 1.2, centerX: rA.centerX, spanX: rA.spanX, enclosed: true,
        });
      }
    }
  }

  // Dedicated parallel Infrastructure Equipment Row behind the 1.80m main service corridor
  const firstItRowZ = rows[0].z;
  const lastItRowZ = rows[rows.length - 1].z;
  const INFRA_DEPTH = 0.9;
  const infraFrontZ = firstItRowZ - CAB_D / 2 - 1.8;
  const infraCenterZ = r3(infraFrontZ - INFRA_DEPTH / 2);
  const totalPowerKw = Number((placements.reduce((s, p) => s + (Number(p.rack.power_used_watts) || 0), 0) / 1000).toFixed(2));
  const BATT_W = 0.72, UPS_W = 0.98, UPS_H = 2.08, BANK_SEAM = 0.04, SUBBANK_GAP = 0.6, EMI_GAP = 0.9;
  const CRAC_W = 1.06, CRAC_H = 2.08, ODF_W = 0.84, ODF_H = 2.06, ODF_D = 0.48;
  const upsCount = totalPowerKw <= 110 ? 2 : Math.min(6, Math.max(3, Math.ceil(totalPowerKw / 95) + 1));
  const battCount = totalPowerKw <= 110 ? 2 : Math.min(4, Math.ceil(upsCount / 2) * 2);
  const leftBattCount = Math.floor(battCount / 2);
  const rightBattCount = battCount - leftBattCount;
  const perimeterCracCount = Math.min(8, Math.max(2, Math.ceil(Math.max(rows.length * 0.6, totalPowerKw / 55))));
  const realOdfFrames = Array.isArray(odfFrames) ? odfFrames.slice(0, 6) : [];
  const odfCount = realOdfFrames.length > 0 ? realOdfFrames.length : Math.min(6, Math.max(1, Math.ceil(placements.length / 24)));
  const upsBankW = upsCount * UPS_W + battCount * BATT_W + Math.max(0, upsCount + battCount - 1) * BANK_SEAM;
  const cracBankW = perimeterCracCount * CRAC_W + (perimeterCracCount - 1) * BANK_SEAM;
  const odfBankW = odfCount * ODF_W + (odfCount - 1) * BANK_SEAM;
  let cursorX = (itModuleMinX + itModuleMaxX) / 2 - (upsBankW + SUBBANK_GAP + cracBankW + EMI_GAP + odfBankW) / 2;

  const upsBankMinX = cursorX;
  let battSeq = 0;
  const pushBatt = (addSeam: boolean) => {
    const ch = String.fromCharCode(65 + battSeq++);
    batteryUnits.push({
      id: `batt-main-${ch.toLowerCase()}`, label: `KEBOS BATT-${ch} 480V`, sublabel: 'FLOAT · 100%', kind: 'battery',
      position: [r3(cursorX + BATT_W / 2), UPS_H / 2, infraCenterZ], rotationY: 0,
      width: BATT_W, height: UPS_H, depth: INFRA_DEPTH, entitySource: 'schematic',
    });
    cursorX += BATT_W + (addSeam ? BANK_SEAM : 0);
  };
  for (let i = 0; i < leftBattCount; i++) pushBatt(true);
  const perUpsKw = Number(Math.max(18.4, totalPowerKw / Math.max(1, upsCount - 1)).toFixed(1));
  for (let i = 0; i < upsCount; i++) {
    const ch = String.fromCharCode(65 + i);
    const isStandby = i === upsCount - 1;
    upsUnits.push({
      id: `ups-main-${ch.toLowerCase()}`, label: `KEBOS UPS-${ch} 120kVA`,
      sublabel: isStandby ? 'STANDBY · 100%' : `ONLINE · ${perUpsKw}kW`, kind: 'ups',
      position: [r3(cursorX + UPS_W / 2), UPS_H / 2, infraCenterZ], rotationY: 0,
      width: UPS_W, height: UPS_H, depth: INFRA_DEPTH, loadKw: isStandby ? 0 : perUpsKw, entitySource: 'schematic',
    });
    cursorX += UPS_W + (i < upsCount - 1 || rightBattCount > 0 ? BANK_SEAM : 0);
  }
  for (let i = 0; i < rightBattCount; i++) pushBatt(i < rightBattCount - 1);
  const upsBankMaxX = cursorX;
  cursorX += SUBBANK_GAP;

  for (let i = 0; i < perimeterCracCount; i++) {
    cracUnits.push({
      id: `crac-wall-${i + 1}`, label: `CRAC-W${i + 1}`, sublabel: '18.8°C · 35kW', kind: 'crac', cracRole: 'perimeter',
      position: [r3(cursorX + CRAC_W / 2), CRAC_H / 2, infraCenterZ], rotationY: 0,
      width: CRAC_W, height: CRAC_H, depth: INFRA_DEPTH, supplyTempC: 18.8, entitySource: 'schematic',
    });
    cursorX += CRAC_W + (i < perimeterCracCount - 1 ? BANK_SEAM : 0);
  }
  const cracBankMaxX = cursorX;
  cursorX += EMI_GAP;

  const odfBankMinX = cursorX;
  const odfCenterZ = r3(infraFrontZ - ODF_D / 2);
  const odfItems: Array<OdfFrameRoomInput | null> = realOdfFrames.length > 0 ? realOdfFrames : Array(odfCount).fill(null);
  odfItems.forEach((frame, i) => {
    const cx = r3(cursorX + ODF_W / 2);
    const totalCores = frame ? Math.max(1, frame.total_cores || frame.tray_count * frame.ports_per_tray || 576) : 576;
    odfUnits.push({
      id: frame ? frame.id : `odf-main-${i + 1}`,
      label: frame ? (frame.name || frame.frame_code || `ODF-${String(i + 1).padStart(2, '0')}`) : `ODF-${String(i + 1).padStart(2, '0')} 光纤配线架`,
      sublabel: frame ? `${frame.occupied_cores || 0}/${totalCores}芯 · ${frame.connector_type || 'LC/UPC'}` : '576 芯 · 未录入 CMDB',
      kind: 'odf', position: [cx, ODF_H / 2, odfCenterZ], rotationY: 0, width: ODF_W, height: ODF_H, depth: ODF_D,
      fiberCores: totalCores, odfFrame: frame, isPlaceholder: !frame, entitySource: frame ? 'cmdb_asset' : 'schematic',
    });
    cursorX += ODF_W + (i < odfItems.length - 1 ? BANK_SEAM : 0);
  });
  const odfBankMaxX = cursorX;

  const maxColdZ = Math.max(lastItRowZ + CAB_D / 2, ...coldAisles.map(a => a.z + a.width / 2));
  const snapTile = (val: number, dir: -1 | 1) => Number(((dir < 0 ? Math.floor(val / 0.6) : Math.ceil(val / 0.6)) * 0.6).toFixed(2));
  const roomBounds = {
    ...makeRectBounds(
      snapTile(Math.min(itModuleMinX, upsBankMinX) - 1.5, -1),
      snapTile(Math.max(itModuleMaxX, odfBankMaxX) + 1.5, 1),
      snapTile(infraCenterZ - INFRA_DEPTH / 2 - 1.2, -1),
      snapTile(maxColdZ + 1.5, 1),
    ),
    ceilingY: 4.25,
  };

  // GB 50462-2015 stratified overhead cable trays (Fiber Y=2.68m above Power Y=2.34m)
  const powerSpineX = r3(Math.min(itModuleMinX, upsBankMinX) - 0.55);
  const fiberSpineX = r3(Math.max(itModuleMaxX, odfBankMaxX) + 0.55);
  const powerSpineStartZ = infraCenterZ - 0.12;
  const fiberSpineStartZ = odfCenterZ + 0.02;
  const pushTray = (id: string, kind: 'fiber' | 'power', x1: number, z1: number, x2: number, z2: number, width: number) => {
    const y = kind === 'fiber' ? FIBER_TRAY_Y : POWER_TRAY_Y;
    trays.push({ id, kind, start: [x1, y, z1], end: [x2, y, z2], width, entitySource: 'schematic' });
  };
  const rowsByZBand = new Map<string, DataCenterRowModel[]>();
  for (const row of rows) {
    const zKey = row.z.toFixed(2);
    (rowsByZBand.get(zKey) ?? rowsByZBand.set(zKey, []).get(zKey)!).push(row);
  }
  Array.from(rowsByZBand.values()).forEach((bandRows, idx) => {
    const ref = bandRows[0];
    const fiberZ = r3(ref.z + ref.facing * 0.24);
    const powerZ = r3(ref.z - ref.facing * 0.24);
    pushTray(`tray-fiber-row-${idx}`, 'fiber', Math.min(...bandRows.map(r => r.xMin)), fiberZ, fiberSpineX + 0.15, fiberZ, 0.3);
    pushTray(`tray-power-row-${idx}`, 'power', powerSpineX - 0.15, powerZ, Math.max(...bandRows.map(r => r.xMax)), powerZ, 0.34);
  });
  const lastRow = rows[rows.length - 1];
  const lastFiberZ = lastRow.z + lastRow.facing * 0.24;
  const lastPowerZ = lastRow.z - lastRow.facing * 0.24;
  pushTray('tray-fiber-odf-header', 'fiber', odfBankMinX - 0.1, fiberSpineStartZ, fiberSpineX + 0.15, fiberSpineStartZ, 0.32);
  pushTray('tray-fiber-spine', 'fiber', fiberSpineX, fiberSpineStartZ, fiberSpineX, Math.max(fiberSpineStartZ + 0.6, lastFiberZ + 0.15), 0.36);
  pushTray('tray-power-ups-feed', 'power', powerSpineX - 0.15, powerSpineStartZ, upsBankMaxX + 0.1, powerSpineStartZ, 0.36);
  pushTray('tray-power-spine', 'power', powerSpineX, powerSpineStartZ, powerSpineX, Math.max(powerSpineStartZ + 0.6, lastPowerZ + 0.15), 0.4);

  // Functional zones (IT micro-modules + power/cooling bank + ODF bank)
  const zones: DataCenterZoneModel[] = [];
  const rowsByZone = new Map<DataCenterZoneKind, DataCenterRowModel[]>();
  for (const row of rows) (rowsByZone.get(row.zoneKind) ?? rowsByZone.set(row.zoneKind, []).get(row.zoneKind)!).push(row);
  Array.from(rowsByZone.entries()).sort(([a], [b]) => ZONE_META[a].order - ZONE_META[b].order).forEach(([kind, zoneRows]) => {
    const meta = ZONE_META[kind];
    zones.push({
      id: `zone-${kind}`, kind, labelZh: meta.zh, labelEn: meta.en, accentColor: meta.color,
      rackCount: zoneRows.reduce((s, r) => s + r.rackCount, 0),
      bounds: makeRectBounds(
        Math.min(...zoneRows.map(r => r.xMin)) - 0.25, Math.max(...zoneRows.map(r => r.xMax)) + 0.25,
        Math.min(...zoneRows.map(r => r.z)) - CAB_D / 2 - 0.25,
        Math.max(...zoneRows.map(r => r.z + (r.facing === 1 ? CAB_D / 2 + 1.32 : CAB_D / 2 + 0.25))),
      ),
    });
  });
  const pushInfraZone = (id: string, kind: DataCenterZoneKind, xMin: number, xMax: number, rackCount: number) => {
    const meta = ZONE_META[kind];
    zones.push({
      id, kind, labelZh: meta.zh, labelEn: meta.en, accentColor: meta.color, rackCount,
      bounds: makeRectBounds(xMin - 0.25, xMax + 0.25, infraCenterZ - INFRA_DEPTH / 2 - 0.25, infraFrontZ + 0.35),
    });
  };
  pushInfraZone('zone-power', 'power_cooling', upsBankMinX, cracBankMaxX, upsUnits.length + batteryUnits.length + perimeterCracCount);
  if (odfUnits.length > 0 && !zones.some(z => z.kind === 'odf')) pushInfraZone('zone-odf', 'odf', odfBankMinX, odfBankMaxX, odfUnits.length);

  const totalUsedU = placements.reduce((s, p) => s + (Number(p.rack.used_u) || 0), 0);
  const totalCapU = placements.reduce((s, p) => s + Math.max(1, Number(p.rack.total_u) || 42), 0);
  let peakPowerRackName = '—', peakPowerKw = 0, hottestRackName = '—', hottestTempC = 19.5;
  for (const p of placements) {
    const pm = computeRackPowerMetrics(p.rack);
    if (pm.kw > peakPowerKw) { peakPowerKw = pm.kw; peakPowerRackName = p.rack.name; }
    const tm = computeRackThermalMetrics(p.rack);
    if (tm.exhaustC > hottestTempC) { hottestTempC = tm.exhaustC; hottestRackName = p.rack.name; }
  }
  return {
    layoutSource: 'schematic', rows, coldAisles, zones, cracUnits, pdfCabinets, upsUnits, batteryUnits, odfUnits,
    customFacilities: [], trays, bounds: roomBounds,
    totals: {
      rackCount: placements.length, totalPowerKw, cracCount: cracUnits.length, pdfCount: pdfCabinets.length,
      odfCount: odfUnits.length, avgUtilizationPct: Math.round((totalUsedU / Math.max(1, totalCapU)) * 100),
      peakPowerRackName, peakPowerKw, hottestRackName, hottestTempC,
    },
  };
}

// ---------------------------------------------------------------------------
// ROOM-002: Unified 2D Meter <-> 3D World Coordinate Model
// ---------------------------------------------------------------------------
const normZero = (v: number) => (Object.is(v, -0) || Math.abs(v) < 1e-12 ? 0 : v);
const assertFinite = (val: number, name: string) => {
  if (typeof val !== 'number' || !Number.isFinite(val)) throw new RangeError(`${name} must be a finite number`);
  return val;
};
const assertPositive = (val: number, name: string) => {
  assertFinite(val, name);
  if (val <= 0) throw new RangeError(`${name} must be > 0`);
  return val;
};
const validateRoomOrigin = (o: RoomCoordinateOrigin) => ({
  centerX: assertFinite(o.originX_m, 'originX_m') + assertPositive(o.width_m, 'width_m') / 2,
  centerY: assertFinite(o.originY_m, 'originY_m') + assertPositive(o.depth_m, 'depth_m') / 2,
});

export function plan2DToWorld3D(pose2D: PlanPose2D, roomOrigin: RoomCoordinateOrigin, anchor: VerticalAnchor = 'center'): WorldPose3D {
  const { centerX, centerY } = validateRoomOrigin(roomOrigin);
  const x_m = assertFinite(pose2D.x_m, 'x_m'), y_m = assertFinite(pose2D.y_m, 'y_m'), z_m = assertFinite(pose2D.z_m, 'z_m');
  const width_m = assertPositive(pose2D.width_m, 'width_m'), depth_m = assertPositive(pose2D.depth_m, 'depth_m'), height_m = assertPositive(pose2D.height_m, 'height_m');
  const rotationY_rad = normZero(-(assertFinite(pose2D.rotation_deg, 'rotation_deg') * Math.PI) / 180);
  const bottomY_m = normZero(z_m), centerY_m = normZero(z_m + height_m / 2);
  return {
    position: [normZero(x_m - centerX), anchor === 'bottom' ? bottomY_m : centerY_m, normZero(y_m - centerY)],
    bottomY_m, centerY_m, width_m, depth_m, height_m, rotationY_rad, facing: Math.cos(rotationY_rad) >= -1e-9 ? 1 : -1, anchor,
  };
}

export function world3DToPlan2D(
  pose3D: Pick<WorldPose3D, 'position' | 'width_m' | 'depth_m' | 'height_m' | 'rotationY_rad'> & { anchor?: VerticalAnchor },
  roomOrigin: RoomCoordinateOrigin,
): PlanPose2D {
  const { centerX, centerY } = validateRoomOrigin(roomOrigin);
  const anchor: VerticalAnchor = pose3D.anchor ?? 'center';
  const wx = assertFinite(pose3D.position[0], 'position[0]'), wy = assertFinite(pose3D.position[1], 'position[1]'), wz = assertFinite(pose3D.position[2], 'position[2]');
  const width_m = assertPositive(pose3D.width_m, 'width_m'), depth_m = assertPositive(pose3D.depth_m, 'depth_m'), height_m = assertPositive(pose3D.height_m, 'height_m');
  return {
    x_m: normZero(wx + centerX), y_m: normZero(wz + centerY),
    z_m: normZero(anchor === 'bottom' ? wy : wy - height_m / 2),
    width_m, depth_m, height_m, rotation_deg: normZero((-assertFinite(pose3D.rotationY_rad, 'rotationY_rad') * 180) / Math.PI),
  };
}

// ---------------------------------------------------------------------------
// ROOM-006: Spatial Integrity & Collision Validation
// ---------------------------------------------------------------------------
interface PreparedSpatialBox {
  item: RoomSpatialCheckItem; cx: number; cz: number; hw: number; hd: number;
  ux: number; uz: number; vx: number; vz: number;
  minX: number; maxX: number; minZ: number; maxZ: number; minY: number; maxY: number;
  allowedSet: Set<string> | null;
}

const isTrayKind = (kind: SpatialCheckItemKind) => kind === 'fiber_tray' || kind === 'power_tray';

function satOverlapXZ(a: PreparedSpatialBox, b: PreparedSpatialBox, eps: number): boolean {
  const dx = b.cx - a.cx, dz = b.cz - a.cz;
  for (const [ax, az] of [[a.ux, a.uz], [a.vx, a.vz], [b.ux, b.uz], [b.vx, b.vz]] as const) {
    const projA = a.hw * Math.abs(a.ux * ax + a.uz * az) + a.hd * Math.abs(a.vx * ax + a.vz * az);
    const projB = b.hw * Math.abs(b.ux * ax + b.uz * az) + b.hd * Math.abs(b.vx * ax + b.vz * az);
    if (projA + projB - Math.abs(dx * ax + dz * az) <= eps) return false;
  }
  return true;
}

export function validateRoomSpatialIntegrity(
  items: readonly RoomSpatialCheckItem[],
  roomBounds: RoomSpatialBounds,
  opts: { epsilon?: number } = {},
): RoomSpatialIntegrityReport {
  const eps = opts.epsilon ?? 0.005;
  const floorY = roomBounds.floorY ?? 0;
  const ceilingY = roomBounds.ceilingY ?? Infinity;
  const issues: RoomSpatialIssue[] = [];
  const prepared: PreparedSpatialBox[] = [];
  for (const item of items) {
    if (!item) continue;
    const [px, py, pz] = item.position || [NaN, NaN, NaN];
    const rotY = item.rotationY ?? 0;
    const label = item.label || item.id;
    const valid = Number.isFinite(px) && Number.isFinite(py) && Number.isFinite(pz) &&
      Number.isFinite(item.width) && item.width > 0 && Number.isFinite(item.height) && item.height > 0 &&
      Number.isFinite(item.depth) && item.depth > 0 && Number.isFinite(rotY);
    if (!valid) {
      issues.push({ id: `invalid-geom::${item.id}`, kind: 'invalid_geometry', severity: 'error', itemId: item.id, itemLabel: label, message: `对象「${label}」存在非法坐标或非正尺寸` });
      continue;
    }
    const hw = item.width / 2, hd = item.depth / 2, hh = item.height / 2;
    const cos = Math.cos(rotY), sin = Math.sin(rotY);
    const halfX = hw * Math.abs(cos) + hd * Math.abs(sin), halfZ = hw * Math.abs(sin) + hd * Math.abs(cos);
    const minX = px - halfX, maxX = px + halfX, minZ = pz - halfZ, maxZ = pz + halfZ, minY = py - hh, maxY = py + hh;
    const oob: string[] = [];
    if (minX < roomBounds.minX - eps) oob.push(`minX(${minX.toFixed(2)}) < ${roomBounds.minX.toFixed(2)}`);
    if (maxX > roomBounds.maxX + eps) oob.push(`maxX(${maxX.toFixed(2)}) > ${roomBounds.maxX.toFixed(2)}`);
    if (minZ < roomBounds.minZ - eps) oob.push(`minZ(${minZ.toFixed(2)}) < ${roomBounds.minZ.toFixed(2)}`);
    if (maxZ > roomBounds.maxZ + eps) oob.push(`maxZ(${maxZ.toFixed(2)}) > ${roomBounds.maxZ.toFixed(2)}`);
    if (minY < floorY - eps) oob.push(`minY(${minY.toFixed(2)}) < floor(${floorY.toFixed(2)})`);
    if (Number.isFinite(ceilingY) && maxY > ceilingY + eps) oob.push(`maxY(${maxY.toFixed(2)}) > ceiling(${ceilingY.toFixed(2)})`);
    if (oob.length) {
      issues.push({ id: `oob::${item.id}`, kind: 'out_of_bounds', severity: 'error', itemId: item.id, itemLabel: label, message: `对象「${label}」超出机房边界: ${oob.join(', ')}` });
    }
    prepared.push({
      item, cx: px, cz: pz, hw, hd, ux: cos, uz: -sin, vx: sin, vz: cos, minX, maxX, minZ, maxZ, minY, maxY,
      allowedSet: item.allowedOverlapWithIds?.length ? new Set(item.allowedOverlapWithIds) : null,
    });
  }
  prepared.sort((a, b) => a.minX - b.minX);
  for (let i = 0; i < prepared.length; i++) {
    const a = prepared[i];
    for (let j = i + 1; j < prepared.length; j++) {
      const b = prepared[j];
      if (b.minX >= a.maxX - eps) break;
      if (a.allowedSet?.has(b.item.id) || b.allowedSet?.has(a.item.id)) continue;
      if (isTrayKind(a.item.kind) && a.item.kind === b.item.kind) continue;
      if ((a.item.kind === 'wall' && b.item.allowWallContact) || (b.item.kind === 'wall' && a.item.allowWallContact) ||
          (a.item.kind === 'column' && b.item.allowColumnContact) || (b.item.kind === 'column' && a.item.allowColumnContact)) continue;
      const overlapY = Math.min(a.maxY, b.maxY) - Math.max(a.minY, b.minY);
      const overlapZ = Math.min(a.maxZ, b.maxZ) - Math.max(a.minZ, b.minZ);
      if (overlapY <= eps || overlapZ <= eps || !satOverlapXZ(a, b, eps)) continue;
      const overlapX = Math.min(a.maxX, b.maxX) - Math.max(a.minX, b.minX);
      const kind: SpatialIssueKind = isTrayKind(a.item.kind) || isTrayKind(b.item.kind) ? 'tray_collision'
        : a.item.kind === 'wall' || b.item.kind === 'wall' ? 'wall_collision'
        : a.item.kind === 'column' || b.item.kind === 'column' ? 'column_collision' : 'footprint_overlap';
      const labelA = a.item.label || a.item.id, labelB = b.item.label || b.item.id;
      const pairKey = a.item.id < b.item.id ? `${a.item.id}::${b.item.id}` : `${b.item.id}::${a.item.id}`;
      issues.push({
        id: `${kind}::${pairKey}`, kind, severity: 'error', itemId: a.item.id, itemLabel: labelA,
        otherItemId: b.item.id, otherItemLabel: labelB, message: `「${labelA}」与「${labelB}」发生空间碰撞 (${kind})`,
        overlapMeters: { x: r3(overlapX), y: r3(overlapY), z: r3(overlapZ) },
      });
    }
  }
  const errorCount = issues.filter(it => it.severity === 'error').length;
  return { valid: errorCount === 0, errorCount, warningCount: issues.length - errorCount, checkedItemCount: items.length, issues };
}

export function extractRoomSpatialCheckItems(
  room: DataCenterRoomModel,
  placements: readonly RackFleetPlacement[],
  customModels: ReadonlyArray<{
    id: string; name: string; position: [number, number, number]; rotationY: number;
    scale: number; sizeMeters: [number, number, number]; entitySource?: SceneEntitySource;
  }> = [],
): RoomSpatialCheckItem[] {
  const out: RoomSpatialCheckItem[] = placements.map(p => {
    const width = p.rack.width_mm && p.rack.width_mm > 0 ? p.rack.width_mm / 1000 : CAB_W;
    const depth = p.rack.depth_mm && p.rack.depth_mm > 0 ? p.rack.depth_mm / 1000 : CAB_D;
    const mountForm = String(p.rack.mount_form || '');
    return {
      id: p.rack.id, label: p.rack.name || p.rack.id, kind: 'rack', entitySource: p.entitySource ?? 'cmdb_asset',
      position: p.position, width: Math.min(width, CAB_W), height: CAB_H, depth: Math.min(depth, CAB_D),
      rotationY: p.rotationY ?? (p.facing === -1 ? Math.PI : 0),
      allowWallContact: mountForm === 'wall_mount', allowColumnContact: mountForm === 'pillar_mount',
    };
  });
  for (const list of [room.cracUnits, room.pdfCabinets, room.upsUnits, room.batteryUnits, room.odfUnits, room.customFacilities]) {
    if (!list) continue;
    for (const u of list) {
      out.push({
        id: u.id, label: u.label || u.id, kind: u.kind, entitySource: u.entitySource ?? (u.isPlaceholder === false ? 'cmdb_asset' : 'schematic'),
        position: u.position, width: u.width, height: u.height, depth: u.depth, rotationY: u.rotationY,
      });
    }
  }
  for (const t of room.trays) {
    const dx = t.end[0] - t.start[0], dz = t.end[2] - t.start[2], len = Math.hypot(dx, dz);
    if (len <= 1e-4) continue;
    out.push({
      id: t.id, label: t.id, kind: t.kind === 'fiber' ? 'fiber_tray' : 'power_tray', entitySource: t.entitySource ?? 'schematic',
      position: [(t.start[0] + t.end[0]) / 2, (t.start[1] + t.end[1]) / 2, (t.start[2] + t.end[2]) / 2],
      width: len, height: 0.08, depth: Math.max(0.05, t.width), rotationY: -Math.atan2(dz, dx),
    });
  }
  for (const m of customModels) {
    const s = Number.isFinite(m.scale) && m.scale > 0 ? m.scale : 1;
    const h = m.sizeMeters[1] * s;
    out.push({
      id: m.id, label: m.name || m.id, kind: 'imported_glb', entitySource: m.entitySource ?? 'imported_glb',
      position: [m.position[0], m.position[1] + h / 2, m.position[2]],
      width: m.sizeMeters[0] * s, height: h, depth: m.sizeMeters[2] * s, rotationY: m.rotationY,
    });
  }
  return out;
}
