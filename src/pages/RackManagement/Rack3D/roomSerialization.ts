import * as THREE from 'three';
import { GLTFExporter } from 'three/examples/jsm/exporters/GLTFExporter.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { DataCenterRoomModel, RackFleetPlacement, SceneEntitySource } from './fleetLayout';
import { isSimulationRack } from './roomMetrics';

export const MAX_GLB_FILE_BYTES = 50 * 1024 * 1024; // 50 MB
export const MAX_BLUEPRINT_JSON_BYTES = 10 * 1024 * 1024; // 10 MB
export const GLB_MAGIC_UINT32 = 0x46546c67; // ASCII 'glTF'
export const GLB_CHUNK_JSON_UINT32 = 0x4e4f534a; // ASCII 'JSON'

/**
 * ROOM-016: Metadata keys reserved for authoritative CMDB ownership.
 * Imported GLB geometry or external blueprint JSON MUST NOT inject or overwrite these keys.
 */
export const CMDB_PROTECTED_METADATA_KEYS: ReadonlySet<string> = new Set([
  'rack_id',
  'rackId',
  'asset_id',
  'assetId',
  'cmdb_id',
  'cmdbId',
  'odf_frame_id',
  'odfFrameId',
  'owner_id',
  'ownerId',
  'tenant_id',
  'tenantId',
  'is_authoritative',
  'isAuthoritative',
]);

export interface ImportedGlbAsset {
  id: string;
  name: string;
  object: THREE.Group;
  position: [number, number, number];
  rotationY: number;
  scale: number;
  /** Original normalized dimensions in meters (width, height, depth) */
  sizeMeters: [number, number, number];
  attachedRackId?: string | null;
  entitySource?: SceneEntitySource;
}

export interface RoomExportScope {
  roomId?: string | null;
  roomName?: string;
  siteId?: string | null;
  /** Restrict exported racks & inter-rack links strictly to this authoritative set */
  allowedRackIds?: ReadonlySet<string> | readonly string[];
  /** Simulation racks are stripped from export unless explicitly opted in */
  includeSimulation?: boolean;
  unit?: 'm';
}

export interface SceneExportOptions {
  /** Skip subtrees explicitly tagged with a different userData.roomId */
  allowedRoomId?: string;
  /** Skip subtrees explicitly tagged with userData.isSimulation === true */
  excludeSimulation?: boolean;
}

export interface GlbValidationResult {
  valid: boolean;
  errors: string[];
  byteLength: number;
  version?: number;
}

export interface RoomBlueprintValidationResult {
  valid: boolean;
  errors: string[];
  warnings: string[];
  payload?: RoomBlueprintPayload;
}

export interface RoomBlueprintPayload {
  schema: 'nexora.datacenter3d.blueprint/v1';
  unit?: 'm';
  exportedAt: string;
  exportScope?: {
    roomId: string | null;
    roomName: string | null;
    siteId: string | null;
    isSimulation: boolean;
    rackCount: number;
  };
  standards: string[];
  analysisMode: string;
  layers: Record<string, boolean>;
  bounds: DataCenterRoomModel['bounds'];
  totals: DataCenterRoomModel['totals'];
  zones: DataCenterRoomModel['zones'];
  coldAisles: DataCenterRoomModel['coldAisles'];
  rows: Array<{
    id: string;
    label: string;
    zoneKind: string;
    z: number;
    xMin: number;
    xMax: number;
    facing: 1 | -1;
    rackCount: number;
    totalPowerW: number;
    usedU: number;
    totalU: number;
  }>;
  infrastructure: {
    upsUnits: DataCenterRoomModel['upsUnits'];
    batteryUnits: DataCenterRoomModel['batteryUnits'];
    cracUnits: DataCenterRoomModel['cracUnits'];
    pdfCabinets: DataCenterRoomModel['pdfCabinets'];
    odfUnits: Array<Omit<DataCenterRoomModel['odfUnits'][number], 'odfFrame'> & { odfFrameId: string | null }>;
    trays: DataCenterRoomModel['trays'];
  };
  racks: Array<{
    id: string;
    name: string;
    site_label?: string;
    floor?: string;
    room?: string;
    row?: string;
    zoneKind: string;
    archetype: string;
    facing: 1 | -1;
    position: [number, number, number];
    total_u: number;
    used_u: number;
    power_used_watts: number | null;
    health_status: string;
  }>;
  interRackLinks: Array<{
    id: string;
    sourceRackId: string;
    targetRackId: string;
    linkCount: number;
    label: string;
  }>;
  customModels: Array<{
    id: string;
    name: string;
    position: [number, number, number];
    rotationY: number;
    scale: number;
    sizeMeters: [number, number, number];
    attachedRackId?: string | null;
  }>;
}

function isFiniteNumber(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v);
}

function isPositiveFinite(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v) && v > 0;
}

function isFiniteVec3(v: unknown): v is [number, number, number] {
  return (
    Array.isArray(v) &&
    v.length === 3 &&
    isFiniteNumber(v[0]) &&
    isFiniteNumber(v[1]) &&
    isFiniteNumber(v[2])
  );
}

function isPositiveVec3(v: unknown): v is [number, number, number] {
  return (
    Array.isArray(v) &&
    v.length === 3 &&
    isPositiveFinite(v[0]) &&
    isPositiveFinite(v[1]) &&
    isPositiveFinite(v[2])
  );
}

function validateBoundsObject(bounds: unknown, errors: string[]): void {
  if (!bounds || typeof bounds !== 'object') {
    errors.push('bounds must be an object');
    return;
  }
  const b = bounds as Record<string, unknown>;
  const numFields = ['minX', 'maxX', 'minZ', 'maxZ', 'width', 'depth', 'centerX', 'centerZ', 'ceilingY'];
  for (const field of numFields) {
    if (!isFiniteNumber(b[field])) {
      errors.push(`bounds.${field} must be a finite number`);
    }
  }
  if (isFiniteNumber(b.width) && b.width <= 0) errors.push('bounds.width must be > 0');
  if (isFiniteNumber(b.depth) && b.depth <= 0) errors.push('bounds.depth must be > 0');
  if (isFiniteNumber(b.ceilingY) && b.ceilingY <= 0) errors.push('bounds.ceilingY must be > 0');
  if (isFiniteNumber(b.minX) && isFiniteNumber(b.maxX) && b.maxX <= b.minX) {
    errors.push('bounds.maxX must be greater than bounds.minX');
  }
  if (isFiniteNumber(b.minZ) && isFiniteNumber(b.maxZ) && b.maxZ <= b.minZ) {
    errors.push('bounds.maxZ must be greater than bounds.minZ');
  }
  if (
    isFiniteNumber(b.minX) &&
    isFiniteNumber(b.maxX) &&
    isFiniteNumber(b.width) &&
    Math.abs((b.maxX - b.minX) - b.width) > 0.05
  ) {
    errors.push('bounds.width does not match maxX - minX');
  }
  if (
    isFiniteNumber(b.minZ) &&
    isFiniteNumber(b.maxZ) &&
    isFiniteNumber(b.depth) &&
    Math.abs((b.maxZ - b.minZ) - b.depth) > 0.05
  ) {
    errors.push('bounds.depth does not match maxZ - minZ');
  }
}

/**
 * ROOM-016: Validate GLB binary header (magic 'glTF', version 2, declared byte length,
 * JSON first chunk header) and enforce max file size before passing to GLTFLoader.
 */
export function validateGlbBuffer(
  buffer: ArrayBuffer,
  opts: { maxBytes?: number; fileName?: string } = {},
): GlbValidationResult {
  const maxBytes = opts.maxBytes ?? MAX_GLB_FILE_BYTES;
  const errors: string[] = [];
  const byteLength = buffer?.byteLength ?? 0;

  if (!buffer || !(buffer instanceof ArrayBuffer)) {
    return { valid: false, errors: ['Invalid GLB buffer: expected ArrayBuffer'], byteLength: 0 };
  }
  if (byteLength === 0) {
    return { valid: false, errors: ['GLB file is empty (0 bytes)'], byteLength };
  }
  if (byteLength > maxBytes) {
    return {
      valid: false,
      errors: [`GLB file size (${byteLength} bytes) exceeds maximum allowed (${maxBytes} bytes)`],
      byteLength,
    };
  }
  if (byteLength < 20) {
    return {
      valid: false,
      errors: [`GLB file is truncated (${byteLength} bytes < 20-byte minimum header + chunk header)`],
      byteLength,
    };
  }

  const view = new DataView(buffer);
  const magic = view.getUint32(0, true);
  const version = view.getUint32(4, true);
  const declaredLength = view.getUint32(8, true);

  if (magic !== GLB_MAGIC_UINT32) {
    errors.push(`Invalid GLB magic header (expected 0x46546c67 'glTF', got 0x${magic.toString(16)})`);
  }
  if (version !== 2) {
    errors.push(`Unsupported GLB version ${version} (only glTF 2.0 binary is supported)`);
  }
  if (declaredLength !== byteLength) {
    errors.push(
      `GLB header length (${declaredLength} bytes) does not match actual buffer size (${byteLength} bytes)`,
    );
  }

  const chunk0Length = view.getUint32(12, true);
  const chunk0Type = view.getUint32(16, true);
  if (chunk0Type !== GLB_CHUNK_JSON_UINT32) {
    errors.push(
      `Invalid GLB first chunk type (expected JSON 0x4e4f534a, got 0x${chunk0Type.toString(16)})`,
    );
  }
  if (chunk0Length <= 0 || 20 + chunk0Length > byteLength) {
    errors.push(`GLB JSON chunk length (${chunk0Length} bytes) exceeds file bounds`);
  }

  return {
    valid: errors.length === 0,
    errors,
    byteLength,
    version,
  };
}

/**
 * ROOM-016: Recursively strip reserved CMDB ownership keys from an imported 3D scene
 * so external GLB metadata can never overwrite or hijack CMDB rack/asset ownership.
 */
export function stripProtectedCmdbMetadata(root: THREE.Object3D): number {
  let strippedCount = 0;
  root.traverse((node) => {
    if (!node.userData || typeof node.userData !== 'object') {
      node.userData = { entitySource: 'imported_glb' };
      return;
    }
    for (const key of Object.keys(node.userData)) {
      if (CMDB_PROTECTED_METADATA_KEYS.has(key)) {
        delete node.userData[key];
        strippedCount += 1;
      }
    }
    node.userData.entitySource = 'imported_glb';
  });
  return strippedCount;
}

/**
 * ROOM-016: Strictly parse and validate a Room Blueprint JSON payload.
 * - Rejects malformed/corrupt JSON, oversized payloads, invalid schema, non-meter units,
 *   and non-finite / non-positive dimensions.
 * - Ensures imported customModels cannot hijack CMDB rack IDs or overwrite CMDB ownership.
 */
export function parseAndValidateRoomBlueprintJson(
  raw: string | unknown,
  opts: {
    maxBytes?: number;
    existingCmdbRackIds?: ReadonlySet<string> | readonly string[];
  } = {},
): RoomBlueprintValidationResult {
  const maxBytes = opts.maxBytes ?? MAX_BLUEPRINT_JSON_BYTES;
  const errors: string[] = [];
  const warnings: string[] = [];

  let parsed: unknown;
  if (typeof raw === 'string') {
    const byteLen = new TextEncoder().encode(raw).byteLength;
    if (byteLen === 0) {
      return { valid: false, errors: ['Blueprint JSON is empty'], warnings };
    }
    if (byteLen > maxBytes) {
      return {
        valid: false,
        errors: [`Blueprint JSON size (${byteLen} bytes) exceeds maximum allowed (${maxBytes} bytes)`],
        warnings,
      };
    }
    try {
      parsed = JSON.parse(raw);
    } catch (err) {
      return {
        valid: false,
        errors: [`Malformed JSON: ${err instanceof Error ? err.message : String(err)}`],
        warnings,
      };
    }
  } else if (raw && typeof raw === 'object') {
    parsed = raw;
  } else {
    return { valid: false, errors: ['Blueprint payload must be a JSON string or object'], warnings };
  }

  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return { valid: false, errors: ['Blueprint JSON root must be an object'], warnings };
  }

  const obj = parsed as Record<string, unknown>;
  if (obj.schema !== 'nexora.datacenter3d.blueprint/v1') {
    errors.push(`Unsupported blueprint schema: ${String(obj.schema ?? 'missing')}`);
  }
  if (obj.unit !== undefined && obj.unit !== 'm') {
    errors.push(`Unsupported spatial unit "${String(obj.unit)}" (only meters "m" is supported)`);
  }

  validateBoundsObject(obj.bounds, errors);

  if (!Array.isArray(obj.racks)) {
    errors.push('racks must be an array');
  }

  const existingCmdbSet =
    opts.existingCmdbRackIds instanceof Set
      ? opts.existingCmdbRackIds
      : Array.isArray(opts.existingCmdbRackIds)
        ? new Set(opts.existingCmdbRackIds)
        : new Set<string>();

  const blueprintRackIds = new Set<string>();
  if (Array.isArray(obj.racks)) {
    obj.racks.forEach((rk, idx) => {
      if (!rk || typeof rk !== 'object') {
        errors.push(`racks[${idx}] must be an object`);
        return;
      }
      const r = rk as Record<string, unknown>;
      if (typeof r.id !== 'string' || !r.id.trim()) {
        errors.push(`racks[${idx}].id must be a non-empty string`);
      } else {
        blueprintRackIds.add(r.id.trim());
        if (existingCmdbSet.has(r.id.trim())) {
          warnings.push(
            `Imported rack "${r.id.trim()}" matches authoritative CMDB rack ID; CMDB ownership remains read-only`,
          );
        }
      }
      if (typeof r.name !== 'string' || !r.name.trim()) {
        errors.push(`racks[${idx}].name must be a non-empty string`);
      }
      if (!isFiniteVec3(r.position)) {
        errors.push(`racks[${idx}].position must be a finite [x, y, z] tuple`);
      }
      if (r.facing !== 1 && r.facing !== -1) {
        errors.push(`racks[${idx}].facing must be 1 or -1`);
      }
      if (!isPositiveFinite(r.total_u)) {
        errors.push(`racks[${idx}].total_u must be a positive finite number`);
      }
      if (!isFiniteNumber(r.used_u) || r.used_u < 0) {
        errors.push(`racks[${idx}].used_u must be a non-negative finite number`);
      } else if (isPositiveFinite(r.total_u) && r.used_u > r.total_u) {
        errors.push(`racks[${idx}].used_u (${r.used_u}) exceeds total_u (${r.total_u})`);
      }
    });
  }

  // Validate infrastructure items have positive finite dimensions and finite coordinates
  const infra = obj.infrastructure as Record<string, unknown> | undefined;
  if (!infra || typeof infra !== 'object') {
    errors.push('infrastructure must be an object');
  } else {
    const unitKeys = ['upsUnits', 'batteryUnits', 'cracUnits', 'pdfCabinets', 'odfUnits'] as const;
    for (const key of unitKeys) {
      const list = infra[key];
      if (!Array.isArray(list)) {
        errors.push(`infrastructure.${key} must be an array`);
        continue;
      }
      list.forEach((item, idx) => {
        if (!item || typeof item !== 'object') {
          errors.push(`infrastructure.${key}[${idx}] must be an object`);
          return;
        }
        const u = item as Record<string, unknown>;
        if (!isFiniteVec3(u.position)) {
          errors.push(`infrastructure.${key}[${idx}].position must be finite [x, y, z]`);
        }
        if (!isPositiveFinite(u.width) || !isPositiveFinite(u.height) || !isPositiveFinite(u.depth)) {
          errors.push(`infrastructure.${key}[${idx}] must have positive finite width, height, depth`);
        }
      });
    }
    if (!Array.isArray(infra.trays)) {
      errors.push('infrastructure.trays must be an array');
    } else {
      infra.trays.forEach((t, idx) => {
        if (!t || typeof t !== 'object') {
          errors.push(`infrastructure.trays[${idx}] must be an object`);
          return;
        }
        const tray = t as Record<string, unknown>;
        if (!isFiniteVec3(tray.start) || !isFiniteVec3(tray.end) || !isPositiveFinite(tray.width)) {
          errors.push(`infrastructure.trays[${idx}] must have finite start/end and positive width`);
        }
      });
    }
  }

  // Validate customModels and block CMDB rack ID hijacking
  if (obj.customModels !== undefined) {
    if (!Array.isArray(obj.customModels)) {
      errors.push('customModels must be an array');
    } else {
      obj.customModels.forEach((m, idx) => {
        if (!m || typeof m !== 'object') {
          errors.push(`customModels[${idx}] must be an object`);
          return;
        }
        const cm = m as Record<string, unknown>;
        if (typeof cm.id !== 'string' || !cm.id.trim()) {
          errors.push(`customModels[${idx}].id must be a non-empty string`);
        } else if (existingCmdbSet.has(cm.id.trim()) || blueprintRackIds.has(cm.id.trim())) {
          errors.push(
            `customModels[${idx}].id "${cm.id.trim()}" collides with a CMDB rack ID and cannot overwrite CMDB ownership`,
          );
        }
        if (!isFiniteVec3(cm.position)) {
          errors.push(`customModels[${idx}].position must be finite [x, y, z]`);
        }
        if (!isFiniteNumber(cm.rotationY)) {
          errors.push(`customModels[${idx}].rotationY must be a finite number`);
        }
        if (!isPositiveFinite(cm.scale)) {
          errors.push(`customModels[${idx}].scale must be a positive finite number`);
        }
        if (!isPositiveVec3(cm.sizeMeters)) {
          errors.push(`customModels[${idx}].sizeMeters must be positive finite [w, h, d] in meters`);
        }
      });
    }
  }

  if (errors.length > 0) {
    return { valid: false, errors, warnings };
  }

  return {
    valid: true,
    errors: [],
    warnings,
    payload: obj as unknown as RoomBlueprintPayload,
  };
}

export function buildRoomBlueprintJson(params: {
  room: DataCenterRoomModel;
  placements: RackFleetPlacement[];
  analysisMode: string;
  layers: Record<string, boolean>;
  interRackLinks?: Array<{
    id: string;
    sourceRackId: string;
    targetRackId: string;
    linkCount: number;
    label: string;
  }>;
  customModels?: ImportedGlbAsset[];
  scope?: RoomExportScope;
}): RoomBlueprintPayload {
  const {
    room,
    placements,
    analysisMode,
    layers,
    interRackLinks = [],
    customModels = [],
    scope,
  } = params;

  // Validate room bounds dimensions before export
  const boundErrors: string[] = [];
  validateBoundsObject(room.bounds, boundErrors);
  if (boundErrors.length > 0) {
    throw new RangeError(`Cannot export blueprint with invalid room bounds: ${boundErrors.join('; ')}`);
  }
  if (scope?.unit && scope.unit !== 'm') {
    throw new RangeError(`Unsupported export unit "${scope.unit}" (only "m" is supported)`);
  }

  // Enforce export scope (ROOM-016): filter by allowedRackIds & simulation isolation
  const includeSimulation = scope?.includeSimulation ?? (scope ? false : true);
  const allowedRackIdSet: Set<string> | null = scope?.allowedRackIds
    ? scope.allowedRackIds instanceof Set
      ? new Set(scope.allowedRackIds)
      : new Set(scope.allowedRackIds)
    : null;

  const scopedPlacements = placements.filter((p) => {
    if (!includeSimulation && isSimulationRack(p.rack)) {
      return false;
    }
    if (allowedRackIdSet && !allowedRackIdSet.has(p.rack.id)) {
      return false;
    }
    return true;
  });

  const exportedRackIdSet = new Set(scopedPlacements.map((p) => p.rack.id));
  const scopedLinks = scope
    ? interRackLinks.filter(
        (l) => exportedRackIdSet.has(l.sourceRackId) && exportedRackIdSet.has(l.targetRackId),
      )
    : interRackLinks;

  const scopedCustomModels = customModels.map((m) => ({
    id: m.id,
    name: m.name,
    position: [...m.position] as [number, number, number],
    rotationY: m.rotationY,
    scale: m.scale,
    sizeMeters: [...m.sizeMeters] as [number, number, number],
    attachedRackId:
      m.attachedRackId && (!scope || exportedRackIdSet.has(m.attachedRackId))
        ? m.attachedRackId
        : null,
  }));

  const payload: RoomBlueprintPayload = {
    schema: 'nexora.datacenter3d.blueprint/v1',
    unit: 'm',
    exportedAt: new Date().toISOString(),
    standards: ['GB 50174-2017', 'GB 50462-2015', 'GB 50370-2005'],
    analysisMode,
    layers: { ...layers },
    bounds: { ...room.bounds },
    totals: {
      ...room.totals,
      rackCount: scope ? scopedPlacements.length : room.totals.rackCount,
    },
    zones: room.zones.map(z => ({ ...z, bounds: { ...z.bounds } })),
    coldAisles: room.coldAisles.map(a => ({ ...a })),
    rows: room.rows.map(r => ({
      id: r.id,
      label: r.label,
      zoneKind: r.zoneKind,
      z: r.z,
      xMin: r.xMin,
      xMax: r.xMax,
      facing: r.facing,
      rackCount: r.rackCount,
      totalPowerW: r.totalPowerW,
      usedU: r.usedU,
      totalU: r.totalU,
    })),
    infrastructure: {
      upsUnits: room.upsUnits.map(u => ({ ...u })),
      batteryUnits: room.batteryUnits.map(b => ({ ...b })),
      cracUnits: room.cracUnits.map(c => ({ ...c })),
      pdfCabinets: room.pdfCabinets.map(p => ({ ...p })),
      odfUnits: room.odfUnits.map(({ odfFrame, ...rest }) => ({
        ...rest,
        odfFrameId: odfFrame?.id ?? null,
      })),
      trays: room.trays.map(t => ({ ...t })),
    },
    racks: scopedPlacements.map(p => ({
      id: p.rack.id,
      name: p.rack.name,
      site_label: p.rack.site_label,
      floor: p.rack.floor,
      room: p.rack.room,
      row: p.rack.row,
      zoneKind: p.zoneKind,
      archetype: p.archetype,
      facing: p.facing,
      position: [...p.position] as [number, number, number],
      total_u: p.rack.total_u,
      used_u: p.rack.used_u,
      power_used_watts: p.rack.power_used_watts,
      health_status: p.rack.health_status,
    })),
    interRackLinks: scopedLinks.map(l => ({ ...l })),
    customModels: scopedCustomModels,
  };

  if (scope) {
    payload.exportScope = {
      roomId: scope.roomId ?? null,
      roomName: scope.roomName ?? null,
      siteId: scope.siteId ?? null,
      isSimulation: Boolean(scope.includeSimulation && scopedPlacements.some((p) => isSimulationRack(p.rack))),
      rackCount: scopedPlacements.length,
    };
  }

  return payload;
}

function sanitizeUserData(raw: Record<string, unknown> | undefined): Record<string, unknown> {
  if (!raw) return {};
  const out: Record<string, unknown> = {};
  for (const [key, val] of Object.entries(raw)) {
    if (
      typeof val === 'string' ||
      typeof val === 'number' ||
      typeof val === 'boolean' ||
      val === null
    ) {
      out[key] = val;
    }
  }
  return out;
}

function isDegenerateMatrix(m: THREE.Matrix4): boolean {
  const te = m.elements;
  const sxSq = te[0] * te[0] + te[1] * te[1] + te[2] * te[2];
  const sySq = te[4] * te[4] + te[5] * te[5] + te[6] * te[6];
  const szSq = te[8] * te[8] + te[9] * te[9] + te[10] * te[10];
  return sxSq < 1e-10 || sySq < 1e-10 || szSq < 1e-10;
}

/**
 * Flatten a live Three.js scene subtree into a clean, exportable Group:
 * - Skips hidden nodes and nodes tagged with `userData.excludeFromExport === true`
 * - Enforces optional room scope (`allowedRoomId`) and simulation exclusion (`excludeSimulation`)
 * - Expands active `THREE.InstancedMesh` instances (preserving `instanceColor`) into standard `THREE.Mesh` nodes
 */
export function buildExportableSceneGroup(
  root: THREE.Object3D,
  opts: SceneExportOptions = {},
): {
  group: THREE.Group;
  dispose: () => void;
} {
  root.updateMatrixWorld(true);
  const exportGroup = new THREE.Group();
  exportGroup.name = root.name || 'DataCenterHall3D';

  const tempMaterials: THREE.Material[] = [];
  const tmpMatrix = new THREE.Matrix4();
  const worldMatrix = new THREE.Matrix4();
  const pos = new THREE.Vector3();
  const quat = new THREE.Quaternion();
  const scale = new THREE.Vector3();
  const instColor = new THREE.Color();

  const walk = (node: THREE.Object3D) => {
    if (!node.visible || node.userData?.excludeFromExport === true) {
      return;
    }
    if (opts.excludeSimulation && node.userData?.isSimulation === true) {
      return;
    }
    if (
      opts.allowedRoomId &&
      typeof node.userData?.roomId === 'string' &&
      node.userData.roomId !== opts.allowedRoomId
    ) {
      return;
    }

    if ((node as THREE.InstancedMesh).isInstancedMesh) {
      const instMesh = node as THREE.InstancedMesh;
      const baseMat = Array.isArray(instMesh.material) ? instMesh.material[0] : instMesh.material;
      const colorMatCache = new Map<number, THREE.Material>();

      for (let i = 0; i < instMesh.count; i++) {
        instMesh.getMatrixAt(i, tmpMatrix);
        worldMatrix.multiplyMatrices(instMesh.matrixWorld, tmpMatrix);

        // Skip hidden / uninitialized zero-scale instances before decompose()
        if (isDegenerateMatrix(worldMatrix)) continue;
        worldMatrix.decompose(pos, quat, scale);

        let matForInstance: THREE.Material | THREE.Material[] = instMesh.material;
        if (instMesh.instanceColor && baseMat) {
          instMesh.getColorAt(i, instColor);
          const hex = instColor.getHex();
          let cached = colorMatCache.get(hex);
          if (!cached) {
            const cloned = baseMat.clone();
            if ('color' in cloned && (cloned as THREE.MeshStandardMaterial).color instanceof THREE.Color) {
              (cloned as THREE.MeshStandardMaterial).color.multiply(instColor);
            }
            colorMatCache.set(hex, cloned);
            tempMaterials.push(cloned);
            cached = cloned;
          }
          matForInstance = cached;
        }

        const singleMesh = new THREE.Mesh(instMesh.geometry, matForInstance);
        singleMesh.name = `${instMesh.name || 'instance'}_${i}`;
        singleMesh.position.copy(pos);
        singleMesh.quaternion.copy(quat);
        singleMesh.scale.copy(scale);
        singleMesh.userData = sanitizeUserData(instMesh.userData);
        exportGroup.add(singleMesh);
      }
      return;
    }

    if ((node as THREE.Mesh).isMesh) {
      const mesh = node as THREE.Mesh;
      if (!isDegenerateMatrix(mesh.matrixWorld)) {
        mesh.matrixWorld.decompose(pos, quat, scale);
        const cloned = new THREE.Mesh(mesh.geometry, mesh.material);
        cloned.name = mesh.name || 'mesh';
        cloned.position.copy(pos);
        cloned.quaternion.copy(quat);
        cloned.scale.copy(scale);
        cloned.userData = sanitizeUserData(mesh.userData);
        exportGroup.add(cloned);
      }
      return;
    }

    for (const child of node.children) {
      walk(child);
    }
  };

  walk(root);

  return {
    group: exportGroup,
    dispose: () => {
      for (const m of tempMaterials) {
        m.dispose();
      }
    },
  };
}

export async function exportRoomToGlb(
  root: THREE.Object3D,
  opts?: SceneExportOptions,
): Promise<Blob> {
  const { group, dispose } = buildExportableSceneGroup(root, opts);
  const exporter = new GLTFExporter();
  try {
    const result = await new Promise<ArrayBuffer>((resolve, reject) => {
      exporter.parse(
        group,
        output => {
          if (output instanceof ArrayBuffer) {
            resolve(output);
          } else {
            const text = JSON.stringify(output);
            resolve(new TextEncoder().encode(text).buffer);
          }
        },
        err => reject(err instanceof Error ? err : new Error(String(err))),
        { binary: true, onlyVisible: true },
      );
    });
    return new Blob([result], { type: 'model/gltf-binary' });
  } finally {
    dispose();
  }
}

export function exportRoomToThreeSceneJson(
  root: THREE.Object3D,
  opts?: SceneExportOptions,
): Blob {
  const { group, dispose } = buildExportableSceneGroup(root, opts);
  try {
    const json = JSON.stringify(group.toJSON(), null, 2);
    return new Blob([json], { type: 'application/json' });
  } finally {
    dispose();
  }
}

export function exportRoomToBlueprintJson(
  params: Parameters<typeof buildRoomBlueprintJson>[0],
): Blob {
  const payload = buildRoomBlueprintJson(params);
  return new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
}

export async function parseLocalGlbFile(
  file: File,
  defaultPosition: [number, number, number],
  opts: {
    maxBytes?: number;
    existingCmdbRackIds?: ReadonlySet<string> | readonly string[];
  } = {},
): Promise<ImportedGlbAsset> {
  if (!isFiniteVec3(defaultPosition)) {
    throw new RangeError('defaultPosition must be a finite [x, y, z] tuple');
  }
  const maxBytes = opts.maxBytes ?? MAX_GLB_FILE_BYTES;
  if (file.size <= 0) {
    throw new Error('GLB file is empty');
  }
  if (file.size > maxBytes) {
    throw new Error(`GLB file size (${file.size} bytes) exceeds limit (${maxBytes} bytes)`);
  }

  const buffer = await file.arrayBuffer();
  const headerCheck = validateGlbBuffer(buffer, { maxBytes, fileName: file.name });
  if (!headerCheck.valid) {
    throw new Error(`Invalid GLB file: ${headerCheck.errors.join('; ')}`);
  }

  const loader = new GLTFLoader();
  const gltf = await new Promise<Awaited<ReturnType<GLTFLoader['parseAsync']>>>((resolve, reject) => {
    loader.parse(
      buffer,
      '',
      parsed => resolve(parsed),
      err => reject(err instanceof Error ? err : new Error(String(err))),
    );
  });

  const wrapper = new THREE.Group();
  const scene = gltf.scene;
  wrapper.name = `imported_${file.name}`;

  // ROOM-016: Strip any CMDB ownership metadata injected in external GLB extras/userData
  stripProtectedCmdbMetadata(scene);

  const rawBox = new THREE.Box3().setFromObject(scene);
  if (rawBox.isEmpty()) {
    disposeGlbObject(scene);
    throw new Error('GLB model contains no valid renderable geometry');
  }

  const rawSize = new THREE.Vector3();
  rawBox.getSize(rawSize);
  const maxDim = Math.max(rawSize.x, rawSize.y, rawSize.z);
  if (!Number.isFinite(maxDim) || maxDim <= 0) {
    disposeGlbObject(scene);
    throw new Error('GLB model has non-positive or non-finite dimensions');
  }

  let autoScale = 1;
  // Auto-normalize models exported in millimeters/centimeters or microscopic scale
  if (maxDim > 8 || (maxDim > 0 && maxDim < 0.08)) {
    const targetHeight = 2.0;
    const refHeight = rawSize.y > 0.001 ? rawSize.y : maxDim;
    autoScale = refHeight > 0 ? targetHeight / refHeight : 1;
  }
  scene.scale.multiplyScalar(autoScale);
  scene.updateMatrixWorld(true);

  const scaledBox = new THREE.Box3().setFromObject(scene);
  const center = new THREE.Vector3();
  const finalSize = new THREE.Vector3();
  scaledBox.getCenter(center);
  scaledBox.getSize(finalSize);

  const sizeMeters: [number, number, number] = [
    Number(finalSize.x.toFixed(2)),
    Number(finalSize.y.toFixed(2)),
    Number(finalSize.z.toFixed(2)),
  ];
  if (
    !isPositiveFinite(sizeMeters[0]) ||
    !isPositiveFinite(sizeMeters[1]) ||
    !isPositiveFinite(sizeMeters[2])
  ) {
    disposeGlbObject(scene);
    throw new Error(`GLB normalized dimensions are invalid (${sizeMeters.join('x')} m)`);
  }

  // Center X/Z around local origin and seat bottom flush on the raised floor (Y = 0)
  scene.position.x -= center.x;
  scene.position.z -= center.z;
  scene.position.y -= scaledBox.min.y;
  wrapper.userData = { entitySource: 'imported_glb', importedOnly: true };
  wrapper.add(scene);

  const existingIds =
    opts.existingCmdbRackIds instanceof Set
      ? opts.existingCmdbRackIds
      : Array.isArray(opts.existingCmdbRackIds)
        ? new Set(opts.existingCmdbRackIds)
        : null;
  let generatedId = `glb-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  while (existingIds?.has(generatedId)) {
    generatedId = `glb-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
  }

  return {
    id: generatedId,
    name: file.name,
    object: wrapper,
    position: [
      Number(defaultPosition[0].toFixed(2)),
      0,
      Number(defaultPosition[2].toFixed(2)),
    ],
    rotationY: 0,
    scale: 1,
    sizeMeters,
    attachedRackId: null,
    entitySource: 'imported_glb',
  };
}

export function disposeGlbObject(obj: THREE.Object3D): void {
  obj.traverse(child => {
    if ((child as THREE.Mesh).isMesh) {
      const mesh = child as THREE.Mesh;
      mesh.geometry?.dispose();
      const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      for (const mat of mats) {
        if (!mat) continue;
        const std = mat as THREE.MeshStandardMaterial;
        std.map?.dispose();
        std.normalMap?.dispose();
        std.roughnessMap?.dispose();
        std.metalnessMap?.dispose();
        std.emissiveMap?.dispose();
        mat.dispose();
      }
    }
  });
}

export function triggerBrowserDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
