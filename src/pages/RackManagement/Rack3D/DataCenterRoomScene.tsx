import { FacilityBatch } from './FacilityBatch';
import { aisleHardware, cabinetHardware, MAX_DETAIL_RACKS, nearbyCabinets, rackPoint, tileRepeat } from './roomDetail';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { useFrame, useThree } from '@react-three/fiber';
import { Html } from '@react-three/drei';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { RackSummary } from '../types';
import { RoomRenderBudget } from './gpuProfile';
import { OdfCabinetUnit } from './OdfCabinetUnit';
import { DataCenterMepFireLayer } from './DataCenterMepFireLayer';
import { RoomFacilityGlbUnit } from './RoomFacilityGlbUnit';
import { ImportedGlbAsset } from './roomSerialization';
import type { RackMetricsSnapshot } from './roomMetrics';
import {
  calculateRoomCameraPose, layoutScreenSpaceLabels, resolveCutawayWallState,
  resolveRackLodTier, RoomCameraPresetKey, SmartLabelCandidate,
} from './CameraController';
import {
  getAisleSignTexture, getCeilingGridTexture, getPerforatedColdTileTexture, getRackFacadeTexture,
  getRackRearDoorTextures, getRaisedFloorPbrTextures, getSoftContactShadowTexture,
  getWallPanelTexture, getZoneFloorStencilTexture,
} from './roomTextures';
import {
  computeRackPowerMetrics, computeRackThermalMetrics, DataCenterEquipmentPlacement,
  DataCenterRoomModel, DataCenterTraySegment, DataCenterZoneModel, RackFleetPlacement,
} from './fleetLayout';

export { computeRackPowerMetrics, computeRackThermalMetrics };

export type RoomAnalysisMode = 'physical' | 'power' | 'thermal';
export type RoomBusinessView = 'standard' | 'capacity' | 'power' | 'thermal' | 'alert' | 'optical';
export type RoomThemeMode = 'light' | 'dark';
export type RoomCameraPreset = RoomCameraPresetKey;
export type HonestHealthState = 'normal' | 'warning' | 'critical' | 'maintenance' | 'unknown';

export interface SchematicRackFootprint { width: number; height: number; depth: number; }
export type RoomSceneRackPlacement = RackFleetPlacement & { schematicFootprint?: SchematicRackFootprint };

export interface InterRackLink {
  id: string; sourceRackId: string; targetRackId: string; linkCount: number; label: string;
  linkKind?: 'physical' | 'logical' | 'schematic'; sourceOdfId?: string; targetOdfId?: string;
}

export interface RoomLayerVisibility {
  racks?: boolean; odf: boolean; trays: boolean; coldAisle?: boolean; containment?: boolean;
  cooling: boolean; fire?: boolean; fireMep?: boolean; walls?: boolean; architecture?: boolean; airflow: boolean;
}

export interface ResolvedRoomLayers { racks: boolean; odf: boolean; trays: boolean; coldAisle: boolean; cooling: boolean; fire: boolean; walls: boolean; airflow: boolean; }
export interface RackSyncedDeviceSlot { id: string; name: string; u_position: number; u_height: number; role?: string; status?: string; }

export interface RackVisualMetricHint {
  thermalSource?: 'realtime' | 'cmdb_calc' | 'model_estimate' | 'simulation' | 'no_data' | string;
  exhaustTempC?: number | null; healthStatus?: HonestHealthState;
  powerSource?: 'realtime' | 'cmdb_calc' | 'model_estimate' | 'simulation' | 'no_data' | string;
  powerWatts?: number | null; powerUtilPct?: number | null; isSimulation?: boolean;
}

export type RackMetricVisualInput = RackVisualMetricHint | RackMetricsSnapshot;

interface RoomThemePalette {
  bg: string; fog: string; plinth: string; wallTint: string; columnColor: string; trussColor: string; glassColor: string;
  hemiSky: string; hemiGround: string; hemiIntensity: number; ambientColor: string; ambientIntensity: number;
  keyColor: string; keyIntensity: number; fillColor: string; fillIntensity: number; envIntensity: number;
  rackShellDefault: string; rackShellSelected: string; rackShellMuted: string; neutralUnknown: string; selectionRing: string;
}

type Vec3 = [number, number, number];
type Vec2 = [number, number];

const DEFAULT_RACK_FOOTPRINT: SchematicRackFootprint = { width: 0.82, height: 2, depth: 0.96 };
const FLAT_ROTATION: Vec3 = [-Math.PI / 2, 0, 0];
const NOOP_RAYCAST: THREE.Object3D['raycast'] = () => {};
const COOLING_KINDS = new Set<DataCenterEquipmentPlacement['kind']>(['crac', 'pdf', 'pdu', 'ups', 'battery']);
const WALL_KINDS = new Set<DataCenterEquipmentPlacement['kind']>(['wall', 'column', 'door']);

export const DEFAULT_ROOM_LAYERS: ResolvedRoomLayers = { racks: true, odf: true, trays: true, coldAisle: true, cooling: true, fire: true, walls: true, airflow: false };

export const ROOM_THEME_PALETTES: Record<RoomThemeMode, RoomThemePalette> = {
  light: {
    bg: '#f1f5f9', fog: '#f1f5f9', plinth: '#cbd5e1', wallTint: '#f8fafc', columnColor: '#94a3b8', trussColor: '#cbd5e1', glassColor: '#0284c7',
    hemiSky: '#ffffff', hemiGround: '#cbd5e1', hemiIntensity: 0.95, ambientColor: '#ffffff', ambientIntensity: 0.56,
    keyColor: '#fffdf9', keyIntensity: 1.28, fillColor: '#dbeafe', fillIntensity: 0.52, envIntensity: 0.42,
    rackShellDefault: '#334155', rackShellSelected: '#0284c7', rackShellMuted: '#94a3b8', neutralUnknown: '#64748b', selectionRing: '#0284c7',
  },
  dark: {
    bg: '#0b1220', fog: '#0b1220', plinth: '#0a0f18', wallTint: '#cbd5e1', columnColor: '#334155', trussColor: '#1e293b', glassColor: '#38bdf8',
    hemiSky: '#dbeafe', hemiGround: '#1e293b', hemiIntensity: 0.8, ambientColor: '#dbeafe', ambientIntensity: 0.46,
    keyColor: '#f8fafc', keyIntensity: 1.32, fillColor: '#93c5fd', fillIntensity: 0.58, envIntensity: 0.78,
    rackShellDefault: '#1e293b', rackShellSelected: '#2e5a88', rackShellMuted: '#334155', neutralUnknown: '#64748b', selectionRing: '#22d3ee',
  },
};

const HEALTH_STATE_COLORS: Record<HonestHealthState, string> = { critical: '#ef4444', warning: '#f59e0b', maintenance: '#3b82f6', normal: '#10b981', unknown: '#64748b' };
const HEALTH_LABELS_ZH: Record<HonestHealthState, string> = { normal: '正常', warning: '告警', critical: '严重', maintenance: '维护', unknown: '未知' };
const HEALTH_LABELS_EN: Record<HonestHealthState, string> = { normal: 'OK', warning: 'Warn', critical: 'Crit', maintenance: 'Maint', unknown: 'Unknown' };
const NO_THERMAL_RESULT = { hasData: false, isEstimated: false, exhaustC: null, deltaT: 0, color: '#64748b' };
const NO_POWER_RESULT = { hasData: false, watts: 0, kw: 0, utilizationPct: 0, color: '#64748b' };

const _fleetDummy = new THREE.Object3D();
const _fleetColor = new THREE.Color();
const _fleetZeroMatrix = new THREE.Matrix4().makeScale(0, 0, 0);

// Exported Pure Helpers & Honest Business-View Metric Resolvers (ROOM-013)
export function resolveRackCabinetRenderTransform(placement: RoomSceneRackPlacement): { rotationY: number; scale: Vec3; footprint: SchematicRackFootprint } {
  const rotationY = typeof placement.rotationY === 'number' && Number.isFinite(placement.rotationY) ? placement.rotationY : (placement.facing === -1 ? Math.PI : 0);
  const footprint = placement.schematicFootprint ?? DEFAULT_RACK_FOOTPRINT;
  return {
    rotationY,
    scale: [footprint.width / DEFAULT_RACK_FOOTPRINT.width, footprint.height / DEFAULT_RACK_FOOTPRINT.height, footprint.depth / DEFAULT_RACK_FOOTPRINT.depth],
    footprint,
  };
}

export const resolveRackLabelTopOffset = (placement: RoomSceneRackPlacement): number =>
  placement.rack.id.startsWith('__preview__:') ? (placement.schematicFootprint?.height ?? DEFAULT_RACK_FOOTPRINT.height) / 2 + 0.12 : 1.12;

export function resolveRoomLayers(layers?: Partial<RoomLayerVisibility>): ResolvedRoomLayers {
  if (!layers) return { ...DEFAULT_ROOM_LAYERS };
  return {
    racks: layers.racks ?? true, odf: layers.odf ?? true, trays: layers.trays ?? true,
    coldAisle: layers.coldAisle ?? layers.containment ?? true, cooling: layers.cooling ?? true,
    fire: layers.fire ?? layers.fireMep ?? true, walls: layers.walls ?? layers.architecture ?? true, airflow: layers.airflow ?? false,
  };
}

export function resolveCustomFacilityVisible(kind: DataCenterEquipmentPlacement['kind'], layers: ResolvedRoomLayers): boolean {
  if (WALL_KINDS.has(kind)) return layers.walls;
  if (kind === 'fire') return layers.fire;
  if (kind === 'fiber_tray') return layers.trays;
  if (kind === 'odf') return layers.odf;
  return COOLING_KINDS.has(kind) ? layers.cooling : true;
}

export const resolveEffectiveBusinessView = (businessView?: RoomBusinessView, analysisMode?: RoomAnalysisMode): RoomBusinessView =>
  businessView ?? (analysisMode === 'power' || analysisMode === 'thermal' ? analysisMode : 'standard');

export function normalizeRackMetricHint(input?: RackMetricVisualInput): RackVisualMetricHint | undefined {
  if (!input) return undefined;
  if ('exhaustTempC' in input && typeof input.exhaustTempC === 'object' && input.exhaustTempC !== null) {
    const snap = input as RackMetricsSnapshot;
    const useMeasured = snap.measuredPowerW.source !== 'no_data' && snap.measuredPowerW.value !== null;
    return {
      thermalSource: snap.exhaustTempC.source, exhaustTempC: snap.exhaustTempC.value,
      healthStatus: snap.healthStatus.value ?? 'unknown',
      powerSource: useMeasured ? snap.measuredPowerW.source : snap.ratedPowerW.source,
      powerWatts: useMeasured ? snap.measuredPowerW.value : snap.ratedPowerW.value,
      powerUtilPct: snap.powerLoadPct.value, isSimulation: snap.isSimulation,
    };
  }
  return input as RackVisualMetricHint;
}

export function deriveHonestRackHealth(rack: RackSummary, hintInput?: RackMetricVisualInput): HonestHealthState {
  const hint = normalizeRackMetricHint(hintInput);
  if (hint?.healthStatus) return hint.healthStatus;
  if (String(rack.status || '').toLowerCase() === 'maintenance') return 'maintenance';
  if (rack.data_quality_status === 'invalid' || rack.health_status === 'offline' || (rack.offline_device_count || 0) > 0) return 'critical';
  if (rack.health_status === 'partial' || (rack.invalid_device_count || 0) > 0) return 'warning';
  if (rack.health_status === 'healthy' && ((rack.monitored_device_count || 0) > 0 || (rack.healthy_device_count || 0) > 0)) return 'normal';
  return 'unknown';
}

export const healthStateColor = (state: HonestHealthState): string => HEALTH_STATE_COLORS[state] ?? '#64748b';

export function capacityTierColor(usedU: number, totalU: number, themeMode: RoomThemeMode): string {
  if (!Number.isFinite(totalU) || totalU <= 0) return '#64748b';
  if (usedU <= 0) return themeMode === 'light' ? '#94a3b8' : '#475569';
  const pct = Math.max(0, Math.min(100, (usedU / totalU) * 100));
  return pct >= 85 ? '#ef4444' : pct >= 60 ? '#f59e0b' : '#0ea5e9';
}

export function resolveHonestThermalVisual(rack: RackSummary, hintInput?: RackMetricVisualInput) {
  const hint = normalizeRackMetricHint(hintInput);
  if (hint?.thermalSource === 'no_data') return { ...NO_THERMAL_RESULT };
  if (hint && typeof hint.exhaustTempC === 'number' && Number.isFinite(hint.exhaustTempC) && hint.thermalSource) {
    const temp = hint.exhaustTempC;
    const color = temp >= 42 ? '#ef4444' : temp >= 34 ? '#f97316' : temp >= 27 ? '#f59e0b' : temp >= 21 ? '#06b6d4' : '#3b82f6';
    return { hasData: true, isEstimated: hint.thermalSource === 'model_estimate' || hint.thermalSource === 'simulation', exhaustC: Number(temp.toFixed(1)), deltaT: Math.max(0, temp - 19.5), color };
  }
  if (Math.max(0, Number(rack.power_used_watts) || 0) <= 0) return { ...NO_THERMAL_RESULT };
  const est = computeRackThermalMetrics(rack);
  return { hasData: true, isEstimated: true, exhaustC: est.exhaustC, deltaT: est.deltaT, color: est.color };
}

export function resolveHonestPowerVisual(rack: RackSummary, hintInput?: RackMetricVisualInput) {
  const hint = normalizeRackMetricHint(hintInput);
  if (hint?.powerSource === 'no_data') return { ...NO_POWER_RESULT };
  const base = computeRackPowerMetrics(rack);
  const watts = hint && typeof hint.powerWatts === 'number' && Number.isFinite(hint.powerWatts) ? Math.max(0, hint.powerWatts) : base.watts;
  if (watts <= 0) return { ...NO_POWER_RESULT };
  const utilizationPct = hint && typeof hint.powerUtilPct === 'number' && Number.isFinite(hint.powerUtilPct) ? Math.max(0, Math.min(100, Math.round(hint.powerUtilPct))) : base.utilizationPct;
  const color = utilizationPct >= 80 ? '#ef4444' : utilizationPct >= 60 ? '#f59e0b' : utilizationPct >= 35 ? '#10b981' : '#38bdf8';
  return { hasData: true, watts, kw: Number((watts / 1000).toFixed(2)), utilizationPct, color };
}

// Local Helpers
const cloneRepeatedTexture = (base: THREE.Texture, rx: number, rz: number) => { const t = base.clone(); t.repeat.set(rx, rz); t.needsUpdate = true; return t; };
const buildAxisTicks = (min: number, span: number) => { const n = Math.min(14, Math.max(3, Math.round(span / 4.5) + 1)); return Array.from({ length: n }, (_, i) => min + (i / (n - 1)) * span); };
const computeSegmentMetrics = (s: DataCenterTraySegment) => {
  const dx = s.end[0] - s.start[0], dz = s.end[2] - s.start[2];
  return { length: Math.max(0.2, Math.hypot(dx, dz)), midX: (s.start[0] + s.end[0]) / 2, midY: (s.start[1] + s.end[1]) / 2, midZ: (s.start[2] + s.end[2]) / 2, angle: Math.atan2(dx, dz), w: s.width };
};
const setDummyMatrix = (d: THREE.Object3D, x: number, y: number, z: number, rotY: number, sx = 1, sy = 1, sz = 1) => {
  d.position.set(x, y, z); d.rotation.set(0, rotY, 0); d.scale.set(sx, sy, sz); d.updateMatrix(); return d.matrix;
};
interface InstancedTransform { x: number; y: number; z: number; rotY: number; sx: number; sy: number; sz: number; }
const applyTransformInstances = (mesh: THREE.InstancedMesh | null, items: InstancedTransform[], dummy: THREE.Object3D) => {
  if (!mesh) return;
  items.forEach((it, i) => mesh.setMatrixAt(i, setDummyMatrix(dummy, it.x, it.y, it.z, it.rotY, it.sx, it.sy, it.sz)));
  mesh.instanceMatrix.needsUpdate = true;
  mesh.computeBoundingSphere();
};

interface StaticMaterialProps {
  color?: string; map?: THREE.Texture; roughness?: number; metalness?: number; emissive?: string;
  emissiveIntensity?: number; transparent?: boolean; opacity?: number; depthWrite?: boolean; toneMapped?: boolean; wireframe?: boolean; basic?: boolean;
}
const StaticBox: React.FC<StaticMaterialProps & { position?: Vec3; rotation?: Vec3; size: Vec3 }> = ({ position, rotation, size, basic, ...mat }) => (
  <mesh position={position} rotation={rotation} raycast={NOOP_RAYCAST}><boxGeometry args={size} />{basic ? <meshBasicMaterial {...mat} /> : <meshStandardMaterial {...mat} />}</mesh>
);
const StaticPlane: React.FC<StaticMaterialProps & { position?: Vec3; rotation?: Vec3; size: Vec2 }> = ({ position, rotation = FLAT_ROTATION, size, basic, ...mat }) => (
  <mesh position={position} rotation={rotation} raycast={NOOP_RAYCAST}><planeGeometry args={size} />{basic ? <meshBasicMaterial {...mat} /> : <meshStandardMaterial {...mat} />}</mesh>
);

const resolveDeviceChassisColor = (roleRaw?: string) => {
  const r = String(roleRaw || '').toLowerCase();
  return r.includes('switch') ? '#cbd5e1' : r.includes('firewall') || r.includes('security') ? '#334155' : r.includes('router') || r.includes('core') ? '#475569' : r.includes('server') || r.includes('storage') ? '#1e293b' : '#64748b';
};
const resolveDeviceLedColor = (statusRaw?: string) => {
  const s = String(statusRaw || '').toLowerCase();
  return s === 'offline' || s === 'down' || s === 'critical' ? '#ef4444' : s === 'warning' || s === 'degraded' ? '#f59e0b' : s === 'online' || s === 'up' || s === 'healthy' ? '#10b981' : '#64748b';
};

interface RackVisualColorsCtx {
  businessView: RoomBusinessView; isPlaceholder: boolean; isLight: boolean; selected: boolean; hovered: boolean;
  palette: RoomThemePalette; themeMode: RoomThemeMode; powerColor: string; thermal: { hasData: boolean; color: string };
  health: HonestHealthState; usedU: number; totalU: number;
}
const resolveRackShellColor = (c: RackVisualColorsCtx) => {
  if (c.isPlaceholder) return c.isLight ? '#cbd5e1' : '#334155';
  if (c.businessView === 'thermal') return c.thermal.hasData ? c.thermal.color : c.palette.neutralUnknown;
  if (c.businessView === 'capacity') return capacityTierColor(c.usedU, c.totalU, c.themeMode);
  if (c.businessView === 'alert') return healthStateColor(c.health);
  if (c.businessView === 'power') return c.selected ? c.palette.rackShellSelected : c.palette.rackShellDefault;
  if (c.businessView === 'optical') return c.selected ? c.palette.rackShellSelected : c.palette.rackShellMuted;
  return c.selected ? c.palette.rackShellSelected : c.hovered ? '#475569' : c.palette.rackShellDefault;
};
const resolveRackCrownColor = (c: RackVisualColorsCtx) => {
  if (c.isPlaceholder) return '#94a3b8';
  if (c.businessView === 'power') return c.powerColor;
  if (c.businessView === 'thermal') return c.thermal.color;
  if (c.businessView === 'capacity') return capacityTierColor(c.usedU, c.totalU, c.themeMode);
  if (c.businessView === 'alert') return healthStateColor(c.health);
  if (c.businessView === 'optical') return c.selected ? '#f59e0b' : '#64748b';
  return c.selected ? c.palette.selectionRing : healthStateColor(c.health);
};

function resolveRackBadgeContent(
  rack: RackSummary, businessView: RoomBusinessView, isSchematic: boolean, isLight: boolean, zh: boolean,
  power: ReturnType<typeof resolveHonestPowerVisual>, thermal: ReturnType<typeof resolveHonestThermalVisual>, health: HonestHealthState,
) {
  const tone = (l: string, d: string) => (isLight ? l : d);
  if (isSchematic) return { badgeMetric: zh ? '规划占位' : 'Placeholder', metricColor: tone('text-slate-500', 'text-slate-400') };
  if (businessView === 'power') return { badgeMetric: power.hasData ? `${power.kw}kW · ${power.utilizationPct}%` : (zh ? '无电力数据' : 'No Power'), metricColor: power.hasData ? tone('text-amber-700', 'text-amber-300') : 'text-slate-400' };
  if (businessView === 'thermal') {
    const t = thermal.exhaustC ?? 0;
    return { badgeMetric: thermal.hasData && thermal.exhaustC !== null ? `${thermal.isEstimated ? '≈' : ''}${thermal.exhaustC}°C` : (zh ? '暂无温度' : 'No Temp'), metricColor: !thermal.hasData ? 'text-slate-400' : t >= 34 ? tone('text-rose-600', 'text-rose-300') : t >= 27 ? tone('text-amber-700', 'text-amber-300') : tone('text-sky-700', 'text-sky-300') };
  }
  if (businessView === 'alert') {
    const c = health === 'critical' ? tone('text-rose-600', 'text-rose-300') : health === 'warning' ? tone('text-amber-700', 'text-amber-300') : health === 'normal' ? tone('text-emerald-700', 'text-emerald-300') : health === 'maintenance' ? tone('text-blue-700', 'text-blue-300') : 'text-slate-400';
    return { badgeMetric: (zh ? HEALTH_LABELS_ZH : HEALTH_LABELS_EN)[health], metricColor: c };
  }
  if (businessView === 'capacity') {
    const totalU = rack.total_u || 0, pct = totalU > 0 ? Math.round(((rack.used_u || 0) / totalU) * 100) : null;
    return { badgeMetric: totalU > 0 ? `${rack.used_u}/${totalU} (${pct}%)` : (zh ? '无U位' : 'N/A'), metricColor: pct === null ? 'text-slate-400' : pct >= 85 ? tone('text-rose-600', 'text-rose-300') : pct >= 60 ? tone('text-amber-700', 'text-amber-300') : tone('text-sky-700', 'text-sky-300') };
  }
  return { badgeMetric: `${rack.used_u}/${rack.total_u}`, metricColor: tone('text-slate-500', 'text-slate-400') };
}

const resolveRackPillClass = (isSelected: boolean, isHovered: boolean, isSchematic: boolean, isLight: boolean) =>
  isSelected ? (isLight ? 'border-sky-500 bg-sky-50/95 text-sky-950 ring-1 ring-sky-400/50' : 'border-cyan-400 bg-cyan-950/95 text-cyan-100 ring-1 ring-cyan-400/50')
    : isHovered ? (isLight ? 'border-slate-400 bg-white/98 text-slate-900' : 'border-slate-400 bg-slate-900/95 text-white')
    : isSchematic ? (isLight ? 'border-dashed border-slate-400 bg-white/88 text-slate-600' : 'border-dashed border-slate-500 bg-slate-900/88 text-slate-400')
    : isLight ? 'border-slate-300/90 bg-white/92 text-slate-800' : 'border-slate-700/85 bg-slate-950/92 text-slate-200';

// Studio IBL Environment + Dual-Theme Lighting Rig
export const RoomStudioEnvironment: React.FC<{ themeMode?: RoomThemeMode }> = React.memo(({ themeMode = 'light' }) => {
  const { gl, scene } = useThree();
  useEffect(() => {
    const pmrem = new THREE.PMREMGenerator(gl), env = new RoomEnvironment(), rt = pmrem.fromScene(env, 0.04);
    scene.environment = rt.texture;
    return () => { scene.environment = null; rt.dispose(); env.dispose(); pmrem.dispose(); };
  }, [gl, scene]);
  useEffect(() => {
    if ('environmentIntensity' in scene) (scene as THREE.Scene & { environmentIntensity: number }).environmentIntensity = ROOM_THEME_PALETTES[themeMode].envIntensity;
  }, [scene, themeMode]);
  return null;
});

export const RoomLightingRig: React.FC<{ themeMode?: RoomThemeMode; span?: number; shadows?: boolean; useIbl?: boolean }> = ({ themeMode = 'light', span = 16, shadows = false, useIbl = true }) => {
  const p = ROOM_THEME_PALETTES[themeMode];
  const ext = Math.max(12, Math.min(48, span * 0.75));
  return (
    <>
      <color attach="background" args={[p.bg]} />
      <fog attach="fog" args={[p.fog, Math.max(40, span * 2.2), Math.max(110, span * 5.2)]} />
      {useIbl && <RoomStudioEnvironment themeMode={themeMode} />}
      <hemisphereLight args={[p.hemiSky, p.hemiGround, p.hemiIntensity]} />
      <ambientLight intensity={p.ambientIntensity} color={p.ambientColor} />
      <directionalLight position={[14, 22, 16]} intensity={p.keyIntensity} color={p.keyColor} castShadow={shadows} shadow-mapSize-width={1024} shadow-mapSize-height={1024} shadow-bias={-0.0004} shadow-camera-left={-ext} shadow-camera-right={ext} shadow-camera-top={ext} shadow-camera-bottom={-ext} />
      <directionalLight position={[-14, 12, -10]} intensity={p.fillIntensity} color={p.fillColor} />
    </>
  );
};

// Smooth Oblique Cutaway Room Camera Controller (ROOM-005)
export const RoomCameraController: React.FC<{
  room: DataCenterRoomModel; preset: RoomCameraPreset; activeZoneId?: string | null; selectedOdfId?: string | null;
  presetNonce: number; selectedPlacement: RackFleetPlacement | null; controlsRef: React.RefObject<any>; lowFovMode?: boolean; viewportWidth?: number;
}> = ({ room, preset = 'cutaway', activeZoneId, selectedOdfId, presetNonce, selectedPlacement, controlsRef, lowFovMode = false, viewportWidth }) => {
  const { camera, size, invalidate } = useThree();
  const goalPos = useRef<THREE.Vector3 | null>(null), goalTarget = useRef<THREE.Vector3 | null>(null);
  const animating = useRef(false), userHasOrbitedRef = useRef(false);
  const lastPresetNonceRef = useRef(-1), lastFlownRackId = useRef<string | null>(selectedPlacement?.rack.id ?? null);
  const setGoal = (pos: Vec3, target: Vec3) => {
    (goalPos.current ??= new THREE.Vector3()).set(...pos);
    (goalTarget.current ??= new THREE.Vector3()).set(...target);
    animating.current = true; invalidate();
  };
  useEffect(() => {
    const ctrl = controlsRef.current; if (!ctrl) return;
    ctrl.autoRotate = false;
    const onStart = () => { animating.current = false; userHasOrbitedRef.current = true; };
    ctrl.addEventListener('start', onStart);
    return () => ctrl.removeEventListener('start', onStart);
  }, [controlsRef]);
  useEffect(() => {
    if (camera instanceof THREE.PerspectiveCamera) {
      const targetFov = lowFovMode ? 22 : 38;
      if (Math.abs(camera.fov - targetFov) > 0.1) { camera.fov = targetFov; camera.updateProjectionMatrix(); }
    }
  }, [camera, lowFovMode]);
  useEffect(() => {
    if (lastPresetNonceRef.current !== presetNonce) { lastPresetNonceRef.current = presetNonce; userHasOrbitedRef.current = false; }
    else if (userHasOrbitedRef.current) return;
    const aspect = Math.max(0.35, size.width / Math.max(1, size.height));
    const { centerX, centerZ } = room.bounds;
    if (preset === 'zone' && activeZoneId) {
      const zone = room.zones.find(z => z.id === activeZoneId);
      if (zone) {
        const zSpan = Math.max(3.6, Math.max(zone.bounds.width, zone.bounds.depth));
        if (zone.kind === 'odf') setGoal([zone.bounds.centerX + 0.55, 1.55, zone.bounds.maxZ + 2.45], [zone.bounds.centerX, 1.08, zone.bounds.centerZ]);
        else if (zone.kind === 'power_cooling') {
          const upsMidX = room.upsUnits.length ? room.upsUnits.reduce((s, u) => s + u.position[0], 0) / room.upsUnits.length : zone.bounds.centerX;
          setGoal([upsMidX + 0.45, 1.52, zone.bounds.maxZ + 2.95], [upsMidX + 0.2, 1.06, zone.bounds.centerZ]);
        } else setGoal([zone.bounds.centerX + zSpan * 0.42, Math.min(7.5, Math.max(2.6, zSpan * 0.42)), zone.bounds.maxZ + Math.max(3.2, zSpan * 0.65)], [zone.bounds.centerX, 1.05, zone.bounds.centerZ]);
        return;
      }
    }
    if (preset === 'odf_inside' && room.odfUnits.length > 0) {
      const odf = (selectedOdfId && room.odfUnits.find(u => u.id === selectedOdfId)) || room.odfUnits[0];
      setGoal([odf.position[0] + 0.55, 1.42, odf.position[2] + 1.78], [odf.position[0], 1.1, odf.position[2]]);
    } else if (preset === 'aisle' && room.coldAisles.length > 0) {
      const a = room.coldAisles[0];
      setGoal([a.centerX - a.spanX / 2 - 2.2, 1.82, a.z + 0.35], [a.centerX + 0.8, 1.15, a.z]);
    } else if (preset === 'cooling') {
      const crac = room.cracUnits[0];
      setGoal([(crac ? crac.position[0] : centerX + 2.5) + 4.8, 3.4, (crac ? crac.position[2] : centerZ) + 5.6], [centerX + 0.8, 1.2, centerZ]);
    } else { const pose = calculateRoomCameraPose(room.bounds, preset, aspect, { lowFovMode }); setGoal(pose.position, pose.target); }
  }, [preset, activeZoneId, selectedOdfId, presetNonce, lowFovMode, size.width, size.height, viewportWidth, room.bounds.centerX, room.bounds.centerZ, room.bounds.width, room.bounds.depth, room.bounds.maxX, room.bounds.ceilingY, invalidate]);
  useEffect(() => {
    const nextId = selectedPlacement?.rack.id ?? null;
    if (!nextId || nextId === lastFlownRackId.current) return;
    lastFlownRackId.current = nextId;
    const [rx, ry, rz] = selectedPlacement!.position;
    setGoal([rx + 2.4, ry + 1.85, rz + (selectedPlacement!.facing ?? 1) * 3.9], [rx, ry + 0.1, rz]);
  }, [selectedPlacement?.rack.id, invalidate]);
  useFrame((state, delta) => {
    // A full-room preset must not disappear into the distance fog on a tall viewport.
    if (state.scene.fog instanceof THREE.Fog && controlsRef.current?.target) {
      const span = Math.max(room.bounds.width, room.bounds.depth, 10);
      const distance = camera.position.distanceTo(controlsRef.current.target);
      state.scene.fog.near = Math.max(40, span * 2.2, distance);
      state.scene.fog.far = Math.max(110, span * 5.2, distance + 2 * span);
    }
    const ctrl = controlsRef.current; if (ctrl?.autoRotate) ctrl.autoRotate = false;
    if (!animating.current || !goalPos.current || !goalTarget.current) return;
    const step = 1 - Math.exp(-6.2 * Math.min(delta, 0.05));
    camera.position.lerp(goalPos.current, step);
    if (ctrl) { ctrl.target.lerp(goalTarget.current, step); ctrl.update(); }
    if (camera.position.distanceTo(goalPos.current) < 0.03 && (!ctrl || ctrl.target.distanceTo(goalTarget.current) < 0.03)) {
      camera.position.copy(goalPos.current); if (ctrl) { ctrl.target.copy(goalTarget.current); ctrl.update(); }
      animating.current = false;
    } else state.invalidate();
  });
  return null;
};

function PerforatedFloor({ span, width, theme, glow }: {
  span: number; width: number; theme: RoomThemeMode; glow: boolean;
}) {
  const map = useMemo(() => cloneRepeatedTexture(getPerforatedColdTileTexture(theme),
    tileRepeat(span), tileRepeat(width)), [theme, span, width]);
  useEffect(() => () => map.dispose(), [map]);
  return <StaticPlane size={[span, Math.max(.01, width - .08)]} map={map} roughness={.52} metalness={.27}
    emissive="#0ea5e9" emissiveIntensity={glow ? .33 : .025} />;
}

const DataCenterFloor: React.FC<{ room: DataCenterRoomModel; showAisle: boolean; businessView: RoomBusinessView; themeMode: RoomThemeMode; hasAnyThermalData: boolean }> = React.memo(({ room, showAisle, businessView, themeMode, hasAnyThermalData }) => {
  const { width, depth, centerX, centerZ } = room.bounds;
  const palette = ROOM_THEME_PALETTES[themeMode], isLight = themeMode === 'light';
  const { floorMap, floorRoughness } = useMemo(() => {
    const base = getRaisedFloorPbrTextures(themeMode);
    const rx = tileRepeat(width), rz = tileRepeat(depth);
    return { floorMap: cloneRepeatedTexture(base.map, rx, rz), floorRoughness: cloneRepeatedTexture(base.roughnessMap, rx, rz) };
  }, [width, depth, themeMode]);

  useEffect(() => () => { floorMap.dispose(); floorRoughness.dispose(); }, [floorMap, floorRoughness]);
  const isThermalGlow = businessView === 'thermal' && hasAnyThermalData;
  const borderColor = isThermalGlow ? '#0ea5e9' : isLight ? '#38bdf8' : '#0284c7';
  return (
    <group>
      <mesh position={[centerX, 0, centerZ]} rotation={FLAT_ROTATION} receiveShadow>
        <planeGeometry args={[width, depth]} />
        <meshStandardMaterial map={floorMap} roughnessMap={floorRoughness} color={businessView === 'power' && !isLight ? '#94a3b8' : '#ffffff'} roughness={isLight ? 0.78 : 0.56} metalness={isLight ? 0.08 : 0.22} />
      </mesh>
      {showAisle && room.coldAisles.map(aisle => (
        <group key={aisle.id} position={[aisle.centerX, .008, aisle.z]}>
          <PerforatedFloor span={aisle.spanX} width={aisle.width} theme={themeMode} glow={isThermalGlow} />
          {[-1, 1].map(side => <StaticPlane key={side} position={[0, .004, side * (aisle.width / 2 - .02)]}
            size={[aisle.spanX, .028]} basic color={borderColor} transparent opacity={.78} />)}
        </group>
      ))}
      <StaticBox position={[centerX, -0.062, centerZ]} size={[width + 0.28, 0.12, depth + 0.28]} color={palette.plinth} roughness={0.65} metalness={isLight ? 0.12 : 0.35} />
    </group>
  );
});

const DataCenterZonesLayer: React.FC<{ zones: DataCenterZoneModel[]; activeZoneId?: string | null; themeMode: RoomThemeMode; zh: boolean }> = React.memo(({ zones, activeZoneId, themeMode, zh }) => (
  <group>
    {zones.map(zone => {
      const { centerX, centerZ, width, depth, minX, maxX, minZ, maxZ } = zone.bounds;
      const isFocused = activeZoneId === zone.id;
      const stencilTex = getZoneFloorStencilTexture(zh ? zone.labelZh : zone.labelEn, `${zone.labelEn.toUpperCase()} · ${zone.rackCount}${zh ? '柜/架' : ' UNITS'}`, zone.accentColor, themeMode);
      const borderT = isFocused ? 0.05 : 0.028, opacity = isFocused ? 0.9 : 0.48;
      const stencilW = Math.min(2.2, Math.max(1.25, width * 0.52));
      return (
        <group key={zone.id}>
          <StaticPlane position={[centerX, 0.004, centerZ]} size={[width, depth]} basic color={zone.accentColor} transparent opacity={isFocused ? 0.12 : themeMode === 'light' ? 0.045 : 0.055} depthWrite={false} />
          {([['n', [centerX, 0.011, minZ], [width, borderT]], ['s', [centerX, 0.011, maxZ], [width, borderT]], ['w', [minX, 0.011, centerZ], [borderT, depth]], ['e', [maxX, 0.011, centerZ], [borderT, depth]]] as Array<[string, Vec3, Vec2]>).map(([k, pos, size]) => (
            <StaticPlane key={k} position={pos} size={size} basic color={zone.accentColor} transparent opacity={opacity} />
          ))}
          <StaticPlane position={[centerX, 0.014, maxZ + 0.24]} size={[stencilW, stencilW * (96 / 512)]} basic map={stencilTex} transparent depthWrite={false} />
        </group>
      );
    })}
  </group>
));

const DataCenterArchitecture: React.FC<{ room: DataCenterRoomModel; cameraPreset: RoomCameraPreset; themeMode: RoomThemeMode }> = React.memo(({ room, cameraPreset, themeMode }) => {
  const { minX, maxX, minZ, maxZ, width, depth, centerX, centerZ, ceilingY } = room.bounds;
  const palette = ROOM_THEME_PALETTES[themeMode], isLight = themeMode === 'light';
  const backWallRef = useRef<THREE.Group>(null), leftWallRef = useRef<THREE.Group>(null), frontWallRef = useRef<THREE.Group>(null), rightWallRef = useRef<THREE.Group>(null), ceilingRef = useRef<THREE.Group>(null);
  const wallTexX = useMemo(() => cloneRepeatedTexture(getWallPanelTexture(themeMode), Math.max(2, Math.round(width / 2.4)), 1), [width, themeMode]);
  const wallTexZ = useMemo(() => cloneRepeatedTexture(getWallPanelTexture(themeMode), Math.max(2, Math.round(depth / 2.4)), 1), [depth, themeMode]);
  useEffect(() => () => { wallTexX.dispose(); wallTexZ.dispose(); }, [wallTexX, wallTexZ]);
  const ceiling = useMemo(() => cloneRepeatedTexture(getCeilingGridTexture(), width / 2.4, depth / 2.4), [width, depth]);
  useEffect(() => () => ceiling.dispose(), [ceiling]);
  const columnXs = useMemo(() => buildAxisTicks(minX, width), [minX, width]);
  const columnZs = useMemo(() => buildAxisTicks(minZ, depth), [minZ, depth]);
  useFrame(({ camera }) => {
    const s = resolveCutawayWallState(cameraPreset, [camera.position.x, camera.position.y, camera.position.z], [centerX, 1, centerZ]);
    if (backWallRef.current) backWallRef.current.visible = s.showBackWall;
    if (leftWallRef.current) leftWallRef.current.visible = s.showLeftWall;
    if (frontWallRef.current) frontWallRef.current.visible = s.showFrontWall;
    if (rightWallRef.current) rightWallRef.current.visible = s.showRightWall;
    if (ceilingRef.current) ceilingRef.current.visible = s.showCeiling;
  });
  const init = resolveCutawayWallState(cameraPreset, undefined, [centerX, 1, centerZ]);
  const wallMat = { color: palette.wallTint, roughness: isLight ? 0.7 : 0.55, metalness: isLight ? 0.12 : 0.35 };
  const colMat = { color: palette.columnColor, roughness: 0.45, metalness: isLight ? 0.28 : 0.65 };
  return (
    <group>
      {([['n', [centerX, 0.07, minZ - 0.07], [width + 0.18, 0.14, 0.12]], ['s', [centerX, 0.07, maxZ + 0.07], [width + 0.18, 0.14, 0.12]], ['w', [minX - 0.07, 0.07, centerZ], [0.12, 0.14, depth + 0.18]], ['e', [maxX + 0.07, 0.07, centerZ], [0.12, 0.14, depth + 0.18]]] as Array<[string, Vec3, Vec3]>).map(([k, pos, size]) => (
        <StaticBox key={k} position={pos} size={size} color={palette.columnColor} roughness={0.55} metalness={0.25} />
      ))}
      <group ref={backWallRef} visible={init.showBackWall}>
        <StaticBox position={[centerX, ceilingY - .26, minZ + .099]} size={[width, .236, .23]} color={palette.columnColor} metalness={.33} />
        <StaticBox position={[centerX, ceilingY - .32, minZ + .219]} size={[width - .22, .051, .02]} color={isLight ? '#f6fcff' : '#abe0fa'} basic />
        <StaticBox position={[centerX, .27, minZ + .019]} size={[width, .36, .047]} color={palette.columnColor} />
        <StaticBox position={[centerX, ceilingY / 2, minZ - 0.08]} size={[width + 0.2, ceilingY, 0.14]} map={wallTexX} {...wallMat} />
        {columnXs.map((cx, i) => <StaticBox key={i} position={[cx, ceilingY / 2, minZ + 0.04]} size={[0.22, ceilingY, 0.22]} {...colMat} />)}
      </group>
      <group ref={leftWallRef} visible={init.showLeftWall}>
        <StaticBox position={[minX + .099, ceilingY - .26, centerZ]} size={[.23, .236, depth]} color={palette.columnColor} metalness={.33} />
        <StaticBox position={[minX + .219, ceilingY - .32, centerZ]} size={[.02, .051, depth - .22]} color={isLight ? '#f6fcff' : '#abe0fa'} basic />
        <StaticBox position={[minX + .019, .27, centerZ]} size={[.047, .36, depth]} color={palette.columnColor} />
        <StaticBox position={[minX - 0.08, ceilingY / 2, centerZ]} size={[0.14, ceilingY, depth + 0.2]} map={wallTexZ} {...wallMat} />
        <StaticBox position={[minX + 0.01, 2.35, centerZ]} size={[0.04, 1.15, depth * 0.7]} color={palette.glassColor} transparent opacity={isLight ? 0.1 : 0.14} roughness={0.14} metalness={0.2} />
        {columnZs.map((cz, i) => <StaticBox key={i} position={[minX + 0.04, ceilingY / 2, cz]} size={[0.22, ceilingY, 0.22]} {...colMat} />)}
      </group>
      <group ref={frontWallRef} visible={init.showFrontWall}><StaticBox position={[centerX, ceilingY / 2, maxZ + 0.08]} size={[width + 0.2, ceilingY, 0.14]} map={wallTexX} {...wallMat} /></group>
      <group ref={rightWallRef} visible={init.showRightWall}><StaticBox position={[maxX + 0.08, ceilingY / 2, centerZ]} size={[0.14, ceilingY, depth + 0.2]} map={wallTexZ} {...wallMat} /></group>
      <group ref={ceilingRef} visible={init.showCeiling}>
        <StaticPlane position={[centerX, ceilingY, centerZ]} rotation={[Math.PI / 2, 0, 0]}
          size={[width, depth]} map={ceiling} roughness={.83} color={isLight ? '#f8fafc' : '#475569'} />
        {columnXs.slice(0, -1).map((cx, i) => (
          <group key={i} position={[(cx + columnXs[i + 1]) / 2, ceilingY - 0.12, centerZ]}>
            <StaticBox size={[0.23, 0.14, depth]} color={palette.trussColor} roughness={0.45} metalness={0.5} />
            <StaticBox position={[0, -0.09, 0]} size={[0.16, 0.03, depth * 0.76]} basic color="#e0f2fe" />
          </group>
        ))}
      </group>
    </group>
  );
});

type Instance = { position: Vec3; size: Vec3; yaw?: number; color?: string };

// Static batches are rebuilt only when the layout changes, never per frame.
function DetailInstances({ items, geometry, children, name }: {
  items: Instance[]; geometry?: THREE.BufferGeometry; children: React.ReactNode; name: string;
}) {
  const ref = useRef<THREE.InstancedMesh>(null);
  React.useLayoutEffect(() => {
    if (!ref.current) return;
    const mesh = ref.current, dummy = new THREE.Object3D(), tint = new THREE.Color();
    items.forEach(({ position, size, yaw, color }, i) => {
      mesh.setMatrixAt(i, setDummyMatrix(dummy, ...position, yaw ?? 0, ...size));
      if (color) mesh.setColorAt(i, tint.set(color));
    });
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    mesh.computeBoundingSphere();
  }, [items, geometry]);
  if (!items.length) return null;
  return <instancedMesh name={name} raycast={NOOP_RAYCAST} ref={ref} args={[geometry, undefined, items.length]}>
    {!geometry && <boxGeometry />}
    {children}
  </instancedMesh>;
}

const ColdAisleContainment = React.memo(function ColdAisleContainment({ room, themeMode }: {
  room: DataCenterRoomModel; themeMode: RoomThemeMode;
}) {
  const light = themeMode === 'light', height = 2.02;
  const layout = useMemo(() => {
    const metal: Instance[] = [], glass: Instance[] = [], lights: Instance[] = [];
    const frames = new Map<string, { geometry: THREE.BufferGeometry; items: Instance[] }>();
    for (const { spanX: span, width, centerX: x, z } of room.coldAisles) {
      const key = `${span}/${width}`;
      if (!frames.has(key)) frames.set(key, { geometry: aisleHardware(span, width, height), items: [] });
      frames.get(key)!.items.push({ position: [x, 0, z], size: [1, 1, 1] });
      glass.push({ position: [x, height, z], size: [span, .03, width] });
      lights.push({ position: [x, height - .025, z], size: [Math.max(.01, span - .25), .02, .05] });
      for (const side of [-1, 1]) {
        const edge = x + side * span / 2;
        metal.push(
          { position: [x, height, z + side * width / 2], size: [span + .06, .055, .055], color: light ? '#94a3b8' : '#64748b' },
          { position: [edge, height - .02, z], size: [.075, .19, width], color: light ? '#475569' : '#1e293b' },
        );
        for (const dir of [-1, 1]) {
          metal.push({ position: [edge, height / 2, z + dir * (width / 2 - .04)], size: [.055, height, .055], color: light ? '#64748b' : '#334155' });
          glass.push({ position: [edge, .96, z + dir * width / 4], size: [.024, 1.9, Math.max(.01, width / 2 - .055)] });
        }
      }
    }
    return { metal, glass, lights, frames };
  }, [room.coldAisles, light]);
  useEffect(() => () => layout.frames.forEach(f => f.geometry.dispose()), [layout]);
  return <>
    {Array.from(layout.frames, ([key, frame]) =>
      <DetailInstances name="AisleFrames" key={key} {...frame}>
        <meshStandardMaterial vertexColors roughness={.37} metalness={.52} />
      </DetailInstances>)}
    <DetailInstances name="AislePosts" items={layout.metal}>
      <meshStandardMaterial roughness={.36} metalness={.68} />
    </DetailInstances>
    <DetailInstances name="AisleGlass" items={layout.glass}>
      <meshStandardMaterial color={light ? '#38bdf8' : '#7dd3fc'} transparent opacity={light ? .13 : .16}
        roughness={.12} metalness={.2} depthWrite={false} />
    </DetailInstances>
    <DetailInstances name="AisleLights" items={layout.lights}>
      <meshBasicMaterial color={light ? '#e0f2fe' : '#bae6fd'} />
    </DetailInstances>
    {room.coldAisles.map(a => [-1, 1].map(side =>
      <StaticPlane key={a.id + ':' + side} position={[a.centerX + side * (a.spanX / 2 + .043), height - .015, a.z]}
        rotation={[0, side * Math.PI / 2, 0]} size={[Math.min(.96, a.width * .86), .159]}
        basic map={getAisleSignTexture(a.label, a.width)} toneMapped={false} />))}
  </>;
});

export function buildTrayInstances(trays: DataCenterTraySegment[]) {
  const fiber: Instance[] = [], rails: Instance[] = [], bundles: Instance[] = [], feeds: Instance[] = [];
  for (const seg of trays) {
    const { length, midX, midY, midZ, angle, w } = computeSegmentMetrics(seg);
    const add = (dest: Instance[], offset: number, y: number, size: Vec3, color: string) => {
      dest.push({ position: [midX + offset * Math.cos(angle), midY + y, midZ - offset * Math.sin(angle)], yaw: angle, size, color });
    };
    if (seg.kind === 'fiber') {
      add(fiber, 0, -.04, [w, .025, length], '#eab308');
      for (const side of [-1, 1]) add(fiber, side * w / 2, .01, [.024, .11, length], '#facc15');
      add(bundles, -.18 * w, -.008, [.055, .036, length - .08], '#06b6d4');
      add(bundles, .16 * w, -.01, [.048, .032, length - .08], '#fde047');
    } else {
      for (const side of [-1, 1]) {
        add(rails, side * w / 2, 0, [.026, .08, length], '#94a3b8');
        add(feeds, side * w * .22, .006, [.052, .044, length - .06], side < 0 ? '#ef4444' : '#3b82f6');
      }
    }
  }
  return { fiber, rails, bundles, feeds };
}

const OverheadCableTrays: React.FC<{ room: DataCenterRoomModel; placements: RoomSceneRackPlacement[]; businessView: RoomBusinessView }> = React.memo(({ room, placements, businessView }) => {
  const fiberDropRef = useRef<THREE.InstancedMesh>(null), curvedBundleRef = useRef<THREE.InstancedMesh>(null), powerDropRef = useRef<THREE.InstancedMesh>(null), rungRef = useRef<THREE.InstancedMesh>(null), hangerRef = useRef<THREE.InstancedMesh>(null);
  const curvedDropGeo = useMemo(() => new THREE.TubeGeometry(new THREE.CatmullRomCurve3([new THREE.Vector3(0, 0.74, 0), new THREE.Vector3(0.06, 0.56, 0.06), new THREE.Vector3(0.04, 0.28, 0.03), new THREE.Vector3(0, 0, 0)]), 12, 0.022, 6, false), []);
  useEffect(() => () => curvedDropGeo.dispose(), [curvedDropGeo]);
  const { rungs, hangers } = useMemo(() => {
    const rList: InstancedTransform[] = [], hList: InstancedTransform[] = [], ceilingY = room.bounds.ceilingY;
    room.trays.forEach(segment => {
      const { length, midX, midY, midZ, angle, w } = computeSegmentMetrics(segment);
      const sinA = Math.sin(angle), cosA = Math.cos(angle);
      if (segment.kind !== 'fiber') {
        const n = Math.min(36, Math.max(3, Math.floor(length / 0.48)));
        for (let i = 0; i < n; i++) { const lz = -length / 2 + ((i + 0.5) / n) * length; rList.push({ x: midX + lz * sinA, y: midY - 0.028, z: midZ + lz * cosA, rotY: angle, sx: w, sy: 0.016, sz: 0.025 }); }
      }
      const nH = Math.min(6, Math.max(2, Math.floor(length / 2.8) + 1)), rodH = Math.max(0.2, ceilingY - midY);
      for (let i = 0; i < nH; i++) {
        const lz = -length / 2 + (nH === 1 ? 0.5 : i / (nH - 1)) * length;
        const cx = midX + lz * sinA, cz = midZ + lz * cosA;
        // The crossbar carries the tray and both suspension rods terminate at a ceiling saddle.
        hList.push({ x: cx, y: midY - .063, z: cz, rotY: angle, sx: w + .145, sy: .032, sz: .048 });
        for (const side of [-1, 1]) {
          const lx = side * (w / 2 + .041);
          const x = cx + lx * cosA, z = cz - lx * sinA;
          hList.push(
            { x, y: midY + rodH / 2 - .035, z, rotY: angle, sx: .014, sy: rodH + .07, sz: .014 },
            { x, y: midY - .088, z, rotY: angle, sx: .032, sy: .021, sz: .035 },
            { x, y: ceilingY - .019, z, rotY: angle, sx: .064, sy: .038, sz: .113 },
          );
        }
      }
    });
    return { rungs: rList, hangers: hList };
  }, [room.trays, room.bounds.ceilingY]);
  useEffect(() => {
    const fd = fiberDropRef.current, cb = curvedBundleRef.current, pd = powerDropRef.current;
    if (fd && cb && pd) {
      placements.forEach((p, i) => {
        const { rotationY, scale } = resolveRackCabinetRenderTransform(p);
        const top = p.position[1] + scale[1];
        const fiber = rackPoint(p.position, rotationY, scale, [.14, 1, .24]);
        const power = rackPoint(p.position, rotationY, scale, [-.18, 1, -.24]);
        // Do not draw inverted drops through tall cabinets.
        fd.setMatrixAt(i, top < 2.44 ? setDummyMatrix(_fleetDummy, fiber[0], 2.55, fiber[2], rotationY) : _fleetZeroMatrix);
        cb.setMatrixAt(i, top < 2.44 ? setDummyMatrix(_fleetDummy, fiber[0], top, fiber[2], rotationY, 1, (2.66 - top) / .74, 1) : _fleetZeroMatrix);
        pd.setMatrixAt(i, top < 2.34 ? setDummyMatrix(_fleetDummy, power[0], (top + 2.34) / 2, power[2], rotationY, 1, (2.34 - top) / .44, 1) : _fleetZeroMatrix);
      });
      for (const mesh of [fd, cb, pd]) {
        mesh.instanceMatrix.needsUpdate = true;
        mesh.computeBoundingSphere();
      }
    }
    applyTransformInstances(rungRef.current, rungs, _fleetDummy);
    applyTransformInstances(hangerRef.current, hangers, _fleetDummy);
  }, [placements, rungs, hangers]);
  const isPower = businessView === 'power', isOpt = businessView === 'optical';
  const trays = useMemo(() => buildTrayInstances(room.trays), [room.trays]);
  const risers = useMemo(() => {
    const metal: Instance[] = [], strips: Instance[] = [];
    for (const pdf of room.pdfCabinets) {
      const x = pdf.position[0], z = pdf.position[2] - (Math.abs(pdf.rotationY) > Math.PI / 2 ? -1 : 1) * .24;
      metal.push({ position: [x, 2.17, z], size: [.3, .34, .14] });
      for (const side of [-1, 1]) strips.push({
        position: [x + side * .07, 2.17, z + .072], size: [.05, .34, .025],
        color: side < 0 ? (isPower ? '#ef4444' : '#dc2626') : (isPower ? '#3b82f6' : '#2563eb'),
      });
    }
    return { metal, strips };
  }, [room.pdfCabinets, isPower]);
  return (
    <group>
      <DetailInstances name="FiberTrays" items={trays.fiber}>
        <meshStandardMaterial roughness={.33} metalness={.26} transparent={isPower} opacity={isPower ? .24 : 1}
          emissive="#ca8a04" emissiveIntensity={isOpt ? .4 : 0} />
      </DetailInstances>
      <DetailInstances name="FiberBundle" items={trays.bundles}>
        <meshStandardMaterial roughness={.35} transparent={isPower} opacity={isPower ? .24 : 1} toneMapped={!isOpt} />
      </DetailInstances>
      <DetailInstances name="PowerRails" items={trays.rails}>
        <meshStandardMaterial roughness={.34} metalness={.78} transparent={isOpt} opacity={isOpt ? .28 : 1} />
      </DetailInstances>
      <DetailInstances name="PowerFeeds" items={trays.feeds}>
        <meshBasicMaterial transparent={isOpt} opacity={isOpt ? .25 : 1} toneMapped={!isPower} />
      </DetailInstances>
      <DetailInstances name="RiserCovers" items={risers.metal}>
        <meshStandardMaterial color="#475569" roughness={.35} metalness={.78} />
      </DetailInstances>
      <DetailInstances name="RiserFeeds" items={risers.strips}>
        <meshBasicMaterial toneMapped={!isPower} />
      </DetailInstances>
      {placements.length > 0 && <>
        <instancedMesh ref={fiberDropRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, placements.length]}><boxGeometry args={[0.18, 0.22, 0.12]} /><meshStandardMaterial color="#facc15" roughness={0.32} metalness={0.28} transparent={isPower} opacity={isPower ? 0.26 : 1} /></instancedMesh>
        <instancedMesh ref={curvedBundleRef} raycast={NOOP_RAYCAST} args={[curvedDropGeo, undefined, placements.length]}><meshStandardMaterial color="#06b6d4" emissive="#0891b2" emissiveIntensity={isOpt ? 0.65 : isPower ? 0.05 : 0.26} roughness={0.38} transparent={isPower} opacity={isPower ? 0.24 : 1} /></instancedMesh>
        <instancedMesh ref={powerDropRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, placements.length]}><boxGeometry args={[0.14, 0.44, 0.1]} /><meshStandardMaterial color={isPower ? '#f59e0b' : '#475569'} emissive={isPower ? '#d97706' : '#000000'} emissiveIntensity={isPower ? 1.0 : 0} roughness={0.35} metalness={0.75} transparent={isOpt} opacity={isOpt ? 0.25 : 1} /></instancedMesh>
      </>}
      {rungs.length > 0 && <instancedMesh ref={rungRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, rungs.length]}><boxGeometry args={[1, 1, 1]} /><meshStandardMaterial color="#64748b" roughness={0.35} metalness={0.82} /></instancedMesh>}
      {hangers.length > 0 && <instancedMesh ref={hangerRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, hangers.length]}><boxGeometry args={[1, 1, 1]} /><meshStandardMaterial color="#64748b" roughness={0.35} metalness={0.85} /></instancedMesh>}
      {room.batteryUnits.map(batt => {
        if (!room.upsUnits.length) return null;
        const paired = room.upsUnits.reduce((best, c) => (Math.abs(c.position[0] - batt.position[0]) < Math.abs(best.position[0] - batt.position[0]) ? c : best));
        const spanX = Math.max(0.4, Math.abs(paired.position[0] - batt.position[0]));
        return (
          <group key={`dc-bridge-${batt.id}`} position={[(batt.position[0] + paired.position[0]) / 2, 2.18, batt.position[2] - 0.12]}>
            <StaticBox size={[spanX, 0.07, 0.14]} color="#334155" roughness={0.38} metalness={0.76} />
            <StaticBox position={[0, 0.04, 0]} size={[spanX - 0.06, 0.018, 0.05]} basic color="#fb923c" toneMapped={!isPower} />
          </group>
        );
      })}
    </group>
  );
});

interface AirflowParticle { origin: THREE.Vector3; dir: THREE.Vector3; travel: number; speed: number; phase: number; isHot: boolean; }

const DataCenterAirflowStreams: React.FC<{ room: DataCenterRoomModel; placements: RackFleetPlacement[]; budget?: RoomRenderBudget }> = React.memo(({ room, placements, budget }) => {
  const coldRef = useRef<THREE.InstancedMesh>(null), hotRef = useRef<THREE.InstancedMesh>(null), lastTick = useRef(0);
  const minInterval = 1 / Math.max(10, budget?.airflowFps ?? 24), maxRacks = budget?.maxAirflowRacks ?? 24, perRack = budget?.airflowParticlesPerRack ?? 2;
  const { coldParticles, hotParticles } = useMemo(() => {
    const cold: AirflowParticle[] = [], hot: AirflowParticle[] = [];
    const add = (list: AirflowParticle[], o: Vec3, d: Vec3, travel: number, speed: number, phase: number, isHot: boolean) =>
      list.push({ origin: new THREE.Vector3(...o), dir: new THREE.Vector3(...d).normalize(), travel, speed, phase: phase % 1, isHot });
    placements.slice(0, maxRacks).forEach((p, idx) => {
      const [rx, , rz] = p.position, dir = p.facing ?? 1, powered = (p.rack.power_used_watts || 0) > 0;
      for (let k = 0; k < perRack; k++) {
        const ox = perRack === 1 ? 0 : (k - (perRack - 1) / 2) * 0.26;
        add(cold, [rx + ox, 0.12, rz + dir * 1.08], [0, 0.62, -dir * 0.58], 1.45, 0.72 + (idx % 3) * 0.12, idx * 0.31 + k * 0.33, false);
        if (powered) add(hot, [rx + ox, 0.55 + k * 0.35, rz - dir * 0.55], [0, 0.85, -dir * 0.45], 1.65, 0.68 + (idx % 4) * 0.1, idx * 0.27 + k * 0.37, true);
      }
    });
    const cracStreams = budget?.mode === 'eco' ? 2 : 4;
    room.cracUnits.slice(0, budget?.mode === 'eco' ? 6 : 10).forEach((crac, idx) => {
      if (crac.cracRole === 'inrow') {
        const d = Math.abs(crac.rotationY) > Math.PI / 2 ? -1 : 1;
        for (let k = 0; k < cracStreams; k++) add(cold, [crac.position[0] - d * crac.width * 0.22, 0.62 + (k / Math.max(1, cracStreams - 1)) * 0.95, crac.position[2] + d * (crac.depth / 2 + 0.08)], [-d * 0.12, -0.05, d * 0.99], 1.2, 0.92, idx * 0.2 + k * 0.25, false);
      } else {
        for (let k = 0; k < cracStreams; k++) {
          const xOff = (k - (cracStreams - 1) / 2) * 0.24;
          add(cold, [crac.position[0] + xOff, 0.12, crac.position[2] + crac.depth / 2 + 0.08], [0, 0.02, 1], 1.85, 0.95, idx * 0.2 + k * 0.25, false);
          add(hot, [crac.position[0] + xOff, 2.78, crac.position[2] + 0.35], [0, -0.92, -0.38], 0.65, 0.72, idx * 0.17 + k * 0.25, true);
        }
      }
    });
    return { coldParticles: cold, hotParticles: hot };
  }, [room.cracUnits, placements, maxRacks, perRack, budget?.mode]);
  const dummy = useMemo(() => new THREE.Object3D(), []), pos = useMemo(() => new THREE.Vector3(), []);
  useFrame(({ clock }) => {
    const t = clock.getElapsedTime();
    if (t - lastTick.current < minInterval) return;
    lastTick.current = t;
    for (const [mesh, list] of [[coldRef.current, coldParticles], [hotRef.current, hotParticles]] as const) {
      if (!mesh) continue;
      list.forEach((pt, i) => {
        const frac = (t * pt.speed * 0.45 + pt.phase) % 1, fade = Math.sin(frac * Math.PI);
        pos.copy(pt.origin).addScaledVector(pt.dir, frac * pt.travel);
        dummy.position.copy(pos); dummy.scale.set(0.06 * fade + 0.015, 0.06 * fade + 0.015, 0.28 * fade + 0.05);
        dummy.lookAt(pos.x + pt.dir.x, pos.y + pt.dir.y, pos.z + pt.dir.z); dummy.updateMatrix();
        mesh.setMatrixAt(i, dummy.matrix);
      });
      mesh.instanceMatrix.needsUpdate = true;
    }
  });
  return (
    <group userData={{ excludeFromExport: true }}>
      {coldParticles.length > 0 && <instancedMesh ref={coldRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, coldParticles.length]}><boxGeometry args={[1, 1, 1]} /><meshBasicMaterial color="#0ea5e9" transparent opacity={0.72} /></instancedMesh>}
      {hotParticles.length > 0 && <instancedMesh ref={hotRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, hotParticles.length]}><boxGeometry args={[1, 1, 1]} /><meshBasicMaterial color="#f43f5e" transparent opacity={0.68} /></instancedMesh>}
    </group>
  );
});

function mergeBufferBatch(parts: THREE.BufferGeometry[]): THREE.BufferGeometry | null {
  if (!parts.length) return null;
  const merged = mergeGeometries(parts, false);
  parts.forEach(g => g.dispose());
  return merged;
}

function buildDashedSegmentsLine(
  curves: THREE.CatmullRomCurve3[],
  color: string,
  opacity: number,
): { lineObj: THREE.LineSegments; geo: THREE.BufferGeometry; mat: THREE.LineDashedMaterial } | null {
  if (!curves.length) return null;
  const positions: number[] = [];
  for (const curve of curves) {
    const pts = curve.getPoints(36);
    for (let i = 0; i < pts.length - 1; i++) {
      const a = pts[i], b = pts[i + 1];
      positions.push(a.x, a.y, a.z, b.x, b.y, b.z);
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  const mat = new THREE.LineDashedMaterial({ color, dashSize: 0.22, gapSize: 0.14, transparent: true, opacity });
  const lineObj = new THREE.LineSegments(geo, mat);
  lineObj.computeLineDistances();
  lineObj.raycast = NOOP_RAYCAST;
  return { lineObj, geo, mat };
}

const InterRackTrunkCables: React.FC<{
  links: InterRackLink[]; placements: RackFleetPlacement[]; odfUnits: DataCenterEquipmentPlacement[];
  selectedRackId: string; selectedOdfId?: string | null; businessView: RoomBusinessView;
}> = React.memo(({ links, placements, odfUnits, selectedRackId, selectedOdfId, businessView }) => {
  const endpointMeshRef = useRef<THREE.InstancedMesh>(null);
  const endpointGeo = useMemo(() => new THREE.SphereGeometry(0.05, 10, 10), []);
  useEffect(() => () => endpointGeo.dispose(), [endpointGeo]);

  // Fingerprint rack/ODF coordinates so monitoring metric refreshes (new placements array with unchanged coordinates)
  // never tear down and rebuild hundreds of TubeGeometry curves.
  const geometryFingerprint = useMemo(() => {
    const rackSig = placements.map(p => `${p.rack.id}:${p.position[0]},${p.position[2]}`).join('|');
    const odfSig = odfUnits.map(u => `${u.id}:${u.odfFrame?.id ?? ''}:${u.position[0]},${u.position[2]}`).join('|');
    return `${rackSig}#${odfSig}`;
  }, [placements, odfUnits]);
  const placementsRef = useRef(placements);
  const odfUnitsRef = useRef(odfUnits);
  placementsRef.current = placements;
  odfUnitsRef.current = odfUnits;

  // Decouple static topology geometry from selection/view state so clicking a rack never rebuilds hundreds of curves.
  const baseBundle = useMemo(() => {
    const placementMap = new Map(placementsRef.current.map(p => [p.rack.id, p]));
    const odfMap = new Map<string, DataCenterEquipmentPlacement>();
    odfUnitsRef.current.forEach(u => { mSet(odfMap, u); });
    const physNormalParts: THREE.BufferGeometry[] = [];
    const physOdfParts: THREE.BufferGeometry[] = [];
    const physEntries: Array<{
      id: string; sourceRackId: string; targetRackId: string; sourceOdfId?: string | null; targetOdfId?: string | null;
      curve: THREE.CatmullRomCurve3; isOdfAnchored: boolean;
    }> = [];
    const endpoints: Array<{ pos: Vec3; color: string }> = [];
    const dashedEntries: Array<{
      id: string; sourceRackId: string; targetRackId: string; sourceOdfId?: string | null; targetOdfId?: string | null;
      curve: THREE.CatmullRomCurve3;
    }> = [];
    for (const link of links) {
      const srcOdf = link.sourceOdfId ? odfMap.get(link.sourceOdfId) : undefined;
      const dstOdf = link.targetOdfId ? odfMap.get(link.targetOdfId) : undefined;
      const srcPos = srcOdf?.position ?? placementMap.get(link.sourceRackId)?.position;
      const dstPos = dstOdf?.position ?? placementMap.get(link.targetRackId)?.position;
      if (!srcPos || !dstPos) continue;
      const isOdfAnchored = Boolean(srcOdf || dstOdf);
      const isPhysical = link.linkKind === 'physical' || (link.linkKind == null && isOdfAnchored);
      const [sx, , sz] = srcPos, [dx, , dz] = dstPos, trayY = isPhysical ? 2.72 : 2.86;
      const curve = new THREE.CatmullRomCurve3([
        new THREE.Vector3(sx + 0.12, 1.98, sz + 0.18),
        new THREE.Vector3(sx + 0.12, trayY, sz + 0.18),
        new THREE.Vector3((sx + dx) / 2, trayY + (isPhysical ? 0.06 : 0.14), (sz + dz) / 2 + 0.18),
        new THREE.Vector3(dx + 0.12, trayY, dz + 0.18),
        new THREE.Vector3(dx + 0.12, 1.98, dz + 0.18),
      ]);
      if (isPhysical) {
        const tube = new THREE.TubeGeometry(curve, 28, 0.024, 8, false);
        (isOdfAnchored ? physOdfParts : physNormalParts).push(tube);
        physEntries.push({ id: link.id, sourceRackId: link.sourceRackId, targetRackId: link.targetRackId, sourceOdfId: link.sourceOdfId, targetOdfId: link.targetOdfId, curve, isOdfAnchored });
        const ptColor = isOdfAnchored ? '#f59e0b' : '#22d3ee';
        endpoints.push({ pos: [sx + 0.12, 2.02, sz + 0.18], color: ptColor }, { pos: [dx + 0.12, 2.02, dz + 0.18], color: ptColor });
      } else {
        dashedEntries.push({ id: link.id, sourceRackId: link.sourceRackId, targetRackId: link.targetRackId, sourceOdfId: link.sourceOdfId, targetOdfId: link.targetOdfId, curve });
      }
    }
    return {
      physNormalGeo: mergeBufferBatch(physNormalParts),
      physOdfGeo: mergeBufferBatch(physOdfParts),
      physEntries,
      endpoints,
      dashedEntries,
      baseDashed: buildDashedSegmentsLine(dashedEntries.map(d => d.curve), '#38bdf8', 0.65),
      opticalDashed: buildDashedSegmentsLine(dashedEntries.map(d => d.curve), '#6366f1', 0.95),
    };
  }, [links, geometryFingerprint]);

  useEffect(() => () => {
    baseBundle.physNormalGeo?.dispose();
    baseBundle.physOdfGeo?.dispose();
    if (baseBundle.baseDashed) { baseBundle.baseDashed.geo.dispose(); baseBundle.baseDashed.mat.dispose(); }
    if (baseBundle.opticalDashed) { baseBundle.opticalDashed.geo.dispose(); baseBundle.opticalDashed.mat.dispose(); }
  }, [baseBundle]);

  // Only build lightweight overlay geometry for the handful of links touching the selected rack/ODF.
  const highlightOverlay = useMemo(() => {
    if (!selectedRackId && !selectedOdfId) return null;
    const isHit = (e: { sourceRackId: string; targetRackId: string; sourceOdfId?: string | null; targetOdfId?: string | null }) =>
      Boolean((selectedRackId && (e.sourceRackId === selectedRackId || e.targetRackId === selectedRackId))
        || (selectedOdfId && (e.sourceOdfId === selectedOdfId || e.targetOdfId === selectedOdfId)));
    const hiNormalParts: THREE.BufferGeometry[] = [];
    const hiOdfParts: THREE.BufferGeometry[] = [];
    for (const e of baseBundle.physEntries) {
      if (!isHit(e)) continue;
      const tube = new THREE.TubeGeometry(e.curve, 28, 0.032, 8, false);
      (e.isOdfAnchored ? hiOdfParts : hiNormalParts).push(tube);
    }
    const hiDashedCurves = baseBundle.dashedEntries.filter(isHit).map(d => d.curve);
    return {
      hiNormalGeo: mergeBufferBatch(hiNormalParts),
      hiOdfGeo: mergeBufferBatch(hiOdfParts),
      hiDashed: buildDashedSegmentsLine(hiDashedCurves, '#0284c7', 0.95),
    };
  }, [baseBundle, selectedRackId, selectedOdfId]);

  useEffect(() => () => {
    if (!highlightOverlay) return;
    highlightOverlay.hiNormalGeo?.dispose();
    highlightOverlay.hiOdfGeo?.dispose();
    if (highlightOverlay.hiDashed) { highlightOverlay.hiDashed.geo.dispose(); highlightOverlay.hiDashed.mat.dispose(); }
  }, [highlightOverlay]);

  React.useLayoutEffect(() => {
    const mesh = endpointMeshRef.current;
    if (!mesh || !baseBundle.endpoints.length) return;
    baseBundle.endpoints.forEach((ep, i) => {
      mesh.setMatrixAt(i, setDummyMatrix(_fleetDummy, ep.pos[0], ep.pos[1], ep.pos[2], 0));
      mesh.setColorAt(i, _fleetColor.set(ep.color));
    });
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    mesh.computeBoundingSphere();
  }, [baseBundle.endpoints]);

  const isOpt = businessView === 'optical';
  const activeDashed = isOpt ? baseBundle.opticalDashed : baseBundle.baseDashed;
  return (
    <group name="LayerInterRackCables">
      {baseBundle.physNormalGeo && (
        <mesh geometry={baseBundle.physNormalGeo} raycast={NOOP_RAYCAST}>
          <meshStandardMaterial color={isOpt ? '#06b6d4' : '#0891b2'} emissive="#06b6d4" emissiveIntensity={isOpt ? 0.85 : 0.35} roughness={0.3} metalness={0.25} />
        </mesh>
      )}
      {baseBundle.physOdfGeo && (
        <mesh geometry={baseBundle.physOdfGeo} raycast={NOOP_RAYCAST}>
          <meshStandardMaterial color="#f59e0b" emissive="#d97706" emissiveIntensity={isOpt ? 0.85 : 0.35} roughness={0.3} metalness={0.25} />
        </mesh>
      )}
      {highlightOverlay?.hiNormalGeo && (
        <mesh geometry={highlightOverlay.hiNormalGeo} raycast={NOOP_RAYCAST}>
          <meshStandardMaterial color="#06b6d4" emissive="#06b6d4" emissiveIntensity={0.85} roughness={0.3} metalness={0.25} />
        </mesh>
      )}
      {highlightOverlay?.hiOdfGeo && (
        <mesh geometry={highlightOverlay.hiOdfGeo} raycast={NOOP_RAYCAST}>
          <meshStandardMaterial color="#f59e0b" emissive="#d97706" emissiveIntensity={0.85} roughness={0.3} metalness={0.25} />
        </mesh>
      )}
      {baseBundle.endpoints.length > 0 && (
        <instancedMesh key={`ep-${baseBundle.endpoints.length}`} ref={endpointMeshRef} raycast={NOOP_RAYCAST} args={[endpointGeo, undefined, baseBundle.endpoints.length]}>
          <meshBasicMaterial color="#ffffff" />
        </instancedMesh>
      )}
      {activeDashed && <primitive object={activeDashed.lineObj} />}
      {highlightOverlay?.hiDashed && <primitive object={highlightOverlay.hiDashed.lineObj} />}
    </group>
  );
});

function mSet(m: Map<string, DataCenterEquipmentPlacement>, u: DataCenterEquipmentPlacement) {
  m.set(u.id, u);
  if (u.odfFrame?.id) m.set(u.odfFrame.id, u);
}

// Only spend triangles on latches and vents that are visible at inspection distance.
function CabinetDetails({ placements, geometry }: {
  placements: RoomSceneRackPlacement[]; geometry: THREE.BufferGeometry;
}) {
  const ref = useRef<THREE.InstancedMesh>(null);
  const previous = useRef(new THREE.Vector3(Infinity, Infinity, Infinity));
  const transforms = useMemo(() => placements.map(p => {
    const { rotationY, scale } = resolveRackCabinetRenderTransform(p);
    return new THREE.Matrix4().makeRotationY(rotationY).scale(new THREE.Vector3(...scale)).setPosition(...p.position);
  }), [placements]);
  React.useLayoutEffect(() => { previous.current.setScalar(Infinity); }, [transforms]);
  useFrame(({ camera }) => {
    const mesh = ref.current;
    if (!mesh || camera.position.distanceToSquared(previous.current) < .04) return;
    previous.current.copy(camera.position);
    const indices = nearbyCabinets(placements, camera.position);
    mesh.count = indices.length;
    for (let i = 0; i < indices.length; i++) mesh.setMatrixAt(i, transforms[indices[i]]);
    mesh.instanceMatrix.needsUpdate = true;
    mesh.computeBoundingSphere();
  });
  return <instancedMesh ref={ref} name="CabinetHardware" raycast={NOOP_RAYCAST}
    args={[geometry, undefined, Math.min(placements.length, MAX_DETAIL_RACKS)]}>
    <meshStandardMaterial vertexColors roughness={.4} metalness={.45} />
  </instancedMesh>;
}

export const DataCenterRackFleet: React.FC<{
  placements: RoomSceneRackPlacement[]; rackDeviceSlots?: Record<string, RackSyncedDeviceSlot[]>;
  selectedRackId: string; hoveredRackId?: string | null; analysisMode?: RoomAnalysisMode;
  businessView?: RoomBusinessView; themeMode?: RoomThemeMode; rackMetricsById?: Record<string, RackMetricVisualInput>;
  visibleLabels?: Map<string, number>; showLabels?: boolean; maxHtmlLabels?: number; castShadow?: boolean; zh: boolean;
  onSelectRack: (rackId: string) => void; onOpenRack: (rackId: string) => void; onHoverRack?: (rackId: string | null) => void;
}> = React.memo(({
  placements, rackDeviceSlots, selectedRackId, hoveredRackId: extHover, analysisMode, businessView: explicitView,
  themeMode = 'light', rackMetricsById, visibleLabels, showLabels = true, maxHtmlLabels = 16, castShadow = false, zh,
  onSelectRack, onOpenRack, onHoverRack,
}) => {
  const businessView = resolveEffectiveBusinessView(explicitView, analysisMode);
  const lodTier = resolveRackLodTier(placements.length), palette = ROOM_THEME_PALETTES[themeMode], isLight = themeMode === 'light';
  const shellRef = useRef<THREE.InstancedMesh>(null), emptyDoorRef = useRef<THREE.InstancedMesh>(null), standardDoorRef = useRef<THREE.InstancedMesh>(null);
  const coreDoorRef = useRef<THREE.InstancedMesh>(null), serverDoorRef = useRef<THREE.InstancedMesh>(null), rearDoorRef = useRef<THREE.InstancedMesh>(null);
  const frontCueRef = useRef<THREE.InstancedMesh>(null), shadowRef = useRef<THREE.InstancedMesh>(null), syncedDeviceRef = useRef<THREE.InstancedMesh>(null);
  const syncedLedRef = useRef<THREE.InstancedMesh>(null), fillRef = useRef<THREE.InstancedMesh>(null), stripRef = useRef<THREE.InstancedMesh>(null), heatPlumeRef = useRef<THREE.InstancedMesh>(null);
  const [internalHover, setInternalHover] = useState<string | null>(null);
  const hoveredRackId = extHover !== undefined ? extHover : internalHover;
  const setHovered = (id: string | null) => { setInternalHover(id); onHoverRack?.(id); };
  const sharedGeos = useMemo(() => ({
    hardware: cabinetHardware(),
    shell: new THREE.BoxGeometry(0.82, 2.0, 0.96), door: new THREE.PlaneGeometry(0.74, 1.86), unitBox: new THREE.BoxGeometry(1, 1, 1),
    crown: new THREE.BoxGeometry(0.76, 0.055, 0.042), frontCue: new THREE.BoxGeometry(0.74, 0.026, 0.024),
    shadowPlane: new THREE.PlaneGeometry(1.12, 1.24), selectionRing: new THREE.RingGeometry(0.64, 0.76, 32),
  }), []);
  useEffect(() => () => Object.values(sharedGeos).forEach(g => g.dispose()), [sharedGeos]);
  const textures = useMemo(() => ({
    empty: getRackFacadeTexture('empty'), standard: getRackFacadeTexture('network'), core: getRackFacadeTexture('chassis'),
    server: getRackFacadeTexture('server'), rearDoor: getRackRearDoorTextures(), contactShadow: getSoftContactShadowTexture(),
  }), []);
  const syncedDeviceInstances = useMemo(() => {
    if (lodTier !== 'high' || !rackDeviceSlots) return [];
    const list: Array<{ position: Vec3; led: Vec3; rotationY: number; scale: Vec3; height: number; chassisColor: string; ledColor: string }> = [];
    for (const p of placements) {
      const devices = rackDeviceSlots[p.rack.id]; if (!devices?.length) continue;
      const { rotationY, scale } = resolveRackCabinetRenderTransform(p);
      const totalU = Math.max(1, p.rack.total_u || 42), slotH = 1.84 / totalU;
      for (const dev of devices) {
        const uPos = Math.max(1, Math.min(totalU, Number(dev.u_position) || 1));
        const uH = Math.max(1, Math.min(totalU - uPos + 1, Number(dev.u_height) || 1));
        const y = -.92 + (uPos - 1 + uH / 2) * slotH;
        list.push({ position: rackPoint(p.position, rotationY, scale, [0, y, .494]),
          led: rackPoint(p.position, rotationY, scale, [-.27, y, .512]), rotationY, scale, height: Math.max(0.032, uH * slotH - 0.005), chassisColor: resolveDeviceChassisColor(dev.role), ledColor: resolveDeviceLedColor(dev.status) });
      }
    }
    return list;
  }, [lodTier, placements, rackDeviceSlots]);
  // Split static cabinet geometry transforms from dynamic monitoring visuals so live metric refreshes
  // only update colors and power/thermal bars instead of recomputing all 11 InstancedMesh bounding spheres.
  React.useLayoutEffect(() => {
    const shell = shellRef.current, strip = stripRef.current; if (!shell || !strip) return;
    const emptyDoor = emptyDoorRef.current, stdDoor = standardDoorRef.current, coreDoor = coreDoorRef.current, srvDoor = serverDoorRef.current;
    const rearDoor = rearDoorRef.current, frontCue = frontCueRef.current, shadow = shadowRef.current;
    placements.forEach((p, i) => {
      const [x, y, z] = p.position, { rotationY: rotY, footprint, scale: [sx, sy, sz] } = resolveRackCabinetRenderTransform(p);
      const isPh = p.rack.id.startsWith('__preview__:'), fx = Math.sin(rotY), fz = Math.cos(rotY);
      const usedU = Math.max(0, p.rack.used_u || 0);
      const isEmpty = usedU <= 0 && (p.rack.device_count || 0) <= 0, hasSynced = Boolean(lodTier === 'high' && rackDeviceSlots?.[p.rack.id]?.length);
      shell.setMatrixAt(i, setDummyMatrix(_fleetDummy, x, y, z, rotY, sx, sy, sz));
      const dOff = .486 * sz;
      if (emptyDoor && stdDoor && coreDoor && srvDoor) {
        const m = setDummyMatrix(_fleetDummy, x + fx * dOff, y, z + fz * dOff, rotY, sx, sy, 1);
        const useEmpty = isEmpty || hasSynced || isPh;
        emptyDoor.setMatrixAt(i, useEmpty ? m : _fleetZeroMatrix);
        stdDoor.setMatrixAt(i, !useEmpty && (p.archetype === 'standard' || p.archetype === 'odf') ? m : _fleetZeroMatrix);
        coreDoor.setMatrixAt(i, !useEmpty && p.archetype === 'chassis_core' ? m : _fleetZeroMatrix);
        srvDoor.setMatrixAt(i, !useEmpty && p.archetype === 'server' ? m : _fleetZeroMatrix);
      }
      if (rearDoor) rearDoor.setMatrixAt(i, setDummyMatrix(_fleetDummy, x - fx * dOff, y, z - fz * dOff, rotY + Math.PI, sx, sy, 1));
      if (frontCue) {
        frontCue.setMatrixAt(i, setDummyMatrix(_fleetDummy, x + fx * .494 * sz, y - .945 * sy, z + fz * .494 * sz, rotY, sx, sy, sz));
        frontCue.setColorAt(i, _fleetColor.set(isPh ? '#94a3b8' : '#38bdf8'));
      }
      if (shadow) {
        _fleetDummy.position.set(x, .009, z); _fleetDummy.rotation.set(-Math.PI / 2, 0, rotY);
        _fleetDummy.scale.set((footprint.width + 0.3) / 1.12, (footprint.depth + 0.28) / 1.24, 1);
        _fleetDummy.updateMatrix(); shadow.setMatrixAt(i, _fleetDummy.matrix);
      }
      const cOff = .496 * sz;
      strip.setMatrixAt(i, setDummyMatrix(_fleetDummy, x + fx * cOff, y + .955 * sy, z + fz * cOff, rotY, sx, sy, sz));
    });
    for (const m of [shell, emptyDoor, stdDoor, coreDoor, srvDoor, rearDoor, frontCue, shadow, strip]) {
      if (m) { m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true; m.computeBoundingSphere(); }
    }
  }, [placements, rackDeviceSlots, lodTier]);
  React.useLayoutEffect(() => {
    const shell = shellRef.current, strip = stripRef.current; if (!shell || !strip) return;
    const fill = fillRef.current, plume = heatPlumeRef.current;
    placements.forEach((p, i) => {
      const [x, y, z] = p.position, { rotationY: rotY, scale: [sx, sy, sz] } = resolveRackCabinetRenderTransform(p);
      const isPh = p.rack.id.startsWith('__preview__:'), fx = Math.sin(rotY), fz = Math.cos(rotY), rx = Math.cos(rotY), rz = -Math.sin(rotY);
      const selected = p.rack.id === selectedRackId, hovered = p.rack.id === hoveredRackId, hint = rackMetricsById?.[p.rack.id];
      const health = deriveHonestRackHealth(p.rack, hint), power = resolveHonestPowerVisual(p.rack, hint), thermal = resolveHonestThermalVisual(p.rack, hint);
      const usedU = Math.max(0, p.rack.used_u || 0), totalU = Math.max(0, p.rack.total_u || 0);
      const isEmpty = usedU <= 0 && (p.rack.device_count || 0) <= 0;
      const colorCtx: RackVisualColorsCtx = { businessView, isPlaceholder: isPh, isLight, selected, hovered, palette, themeMode, powerColor: power.color, thermal, health, usedU, totalU };
      shell.setColorAt(i, _fleetColor.set(resolveRackShellColor(colorCtx)));
      strip.setColorAt(i, _fleetColor.set(resolveRackCrownColor(colorCtx)));
      if (fill) {
        if (businessView === 'power' && power.hasData) {
          const barH = sy * 1.8 * Math.max(0.14, power.utilizationPct / 100);
          fill.setMatrixAt(i, setDummyMatrix(_fleetDummy, x, y - .92 * sy + barH / 2, z, rotY, .66 * sx, barH, .74 * sz));
          fill.setColorAt(i, _fleetColor.set(power.color));
        } else if ((businessView === 'standard' || businessView === 'capacity') && !isEmpty && totalU > 0) {
          const barH = sy * 1.74 * Math.max(0.05, Math.min(1, usedU / totalU));
          fill.setMatrixAt(i, setDummyMatrix(_fleetDummy, x + rx * .355 * sx + fx * .494 * sz, y - .88 * sy + barH / 2, z + rz * .355 * sx + fz * .494 * sz, rotY, .052 * sx, barH, .024 * sz));
          fill.setColorAt(i, _fleetColor.set(businessView === 'capacity' ? capacityTierColor(usedU, totalU, themeMode) : selected ? palette.selectionRing : healthStateColor(health)));
        } else { fill.setMatrixAt(i, _fleetZeroMatrix); fill.setColorAt(i, _fleetColor.set(businessView === 'power' ? '#64748b' : '#000000')); }
      }
      if (plume) {
        if (businessView === 'thermal' && thermal.hasData && thermal.deltaT > 0.5) {
          const h = Math.min(2.0, 0.78 + (thermal.deltaT / 20) * 1.1);
          plume.setMatrixAt(i, setDummyMatrix(_fleetDummy, x - fx * 0.66, 0.25 + h / 2, z - fz * 0.66, rotY, 0.74, h, 0.42));
          plume.setColorAt(i, _fleetColor.set(thermal.color));
        } else { plume.setMatrixAt(i, _fleetZeroMatrix); plume.setColorAt(i, _fleetColor.set('#000000')); }
      }
    });
    if (shell.instanceColor) shell.instanceColor.needsUpdate = true;
    if (strip.instanceColor) strip.instanceColor.needsUpdate = true;
    for (const m of [fill, plume]) {
      if (m) { m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true; m.computeBoundingSphere(); }
    }
  }, [placements, selectedRackId, hoveredRackId, businessView, themeMode, lodTier, rackMetricsById, palette, isLight]);
  React.useLayoutEffect(() => {
    const dev = syncedDeviceRef.current, led = syncedLedRef.current;
    if (!dev || !led || !syncedDeviceInstances.length) return;
    syncedDeviceInstances.forEach((inst, i) => {
      const [sx, sy, sz] = inst.scale;
      dev.setMatrixAt(i, setDummyMatrix(_fleetDummy, ...inst.position, inst.rotationY, .66 * sx, inst.height * sy, .032 * sz));
      dev.setColorAt(i, _fleetColor.set(inst.chassisColor));
      led.setMatrixAt(i, setDummyMatrix(_fleetDummy, ...inst.led, inst.rotationY, .022 * sx, Math.min(.016, inst.height * .45) * sy, .006 * sz));
      led.setColorAt(i, _fleetColor.set(inst.ledColor));
    });
    for (const m of [dev, led]) { m.computeBoundingSphere(); m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true; }
  }, [syncedDeviceInstances]);
  const selectedPlacement = placements.find(p => p.rack.id === selectedRackId) || null;
  const schematicPlacements = useMemo(() => placements.filter(p => p.rack.id.startsWith('__preview__:')), [placements]);
  const labeledPlacements = useMemo(() => {
    if (!showLabels) return [];
    if (visibleLabels) return placements.filter(p => p.rack.id === selectedRackId || p.rack.id === hoveredRackId || visibleLabels.has(`rack:${p.rack.id}`));
    return placements.length <= maxHtmlLabels ? placements : placements.filter(p => p.rack.id === selectedRackId || p.rack.id === hoveredRackId);
  }, [placements, showLabels, visibleLabels, maxHtmlLabels, selectedRackId, hoveredRackId]);
  const isPower = businessView === 'power', isThermal = businessView === 'thermal', isOptical = businessView === 'optical';
  const fadeDoors = isPower || isThermal || businessView === 'capacity' || businessView === 'alert';
  const doorOpacity = isPower ? 0.14 : fadeDoors ? 0.28 : isOptical ? 0.45 : 1;
  if (!placements.length) return null;
  return (
    <group>
      <instancedMesh ref={shellRef} args={[sharedGeos.shell, undefined, placements.length]} castShadow={castShadow && lodTier === 'high' && !isPower} receiveShadow={castShadow && lodTier === 'high' && !isPower}
        onPointerMove={(e: any) => { e.stopPropagation(); const id = e.instanceId != null && placements[e.instanceId] ? placements[e.instanceId].rack.id : null; if (id !== hoveredRackId) setHovered(id); }}
        onPointerOut={() => { if (hoveredRackId !== null) setHovered(null); }}
        onClick={(e: any) => { e.stopPropagation(); if (e.instanceId != null && placements[e.instanceId]) onSelectRack(placements[e.instanceId].rack.id); }}
        onDoubleClick={(e: any) => { e.stopPropagation(); if (e.instanceId != null && placements[e.instanceId]) onOpenRack(placements[e.instanceId].rack.id); }}>
        {isThermal || businessView === 'capacity' || businessView === 'alert'
          ? <meshStandardMaterial color="#ffffff" roughness={0.45} metalness={0.18} transparent={isThermal} opacity={isThermal ? 0.92 : 1} />
          : <meshStandardMaterial color="#ffffff" roughness={isLight ? 0.44 : 0.36} metalness={isLight ? 0.38 : 0.62} transparent={isPower || isOptical} opacity={isPower ? 0.22 : isOptical ? 0.48 : 1} depthWrite={!isPower} />}
      </instancedMesh>
      {businessView === 'standard' && <CabinetDetails placements={placements} geometry={sharedGeos.hardware} />}
      {(lodTier !== 'low' || businessView === 'standard') && <>
        {([
          { ref: emptyDoorRef, name: 'RackEmptyInterior', map: textures.empty, r: 0.48, m: 0.35 },
          { ref: standardDoorRef, name: 'RackStandardFacade', map: textures.standard, r: 0.4, m: 0.42 },
          { ref: coreDoorRef, name: 'RackCoreFacade', map: textures.core, r: 0.36, m: 0.48 },
          { ref: serverDoorRef, name: 'RackServerFacade', map: textures.server, r: 0.42, m: 0.44 },
        ] as const).map(({ ref, name, map, r, m }) => (
          <instancedMesh key={name} ref={ref} name={name} raycast={NOOP_RAYCAST} args={[sharedGeos.door, undefined, placements.length]}>
            <meshStandardMaterial map={map} roughness={r} metalness={m} transparent={fadeDoors || isOptical} opacity={doorOpacity} depthWrite={!fadeDoors} />
          </instancedMesh>
        ))}
        <instancedMesh ref={frontCueRef} raycast={NOOP_RAYCAST} args={[sharedGeos.frontCue, undefined, placements.length]}><meshBasicMaterial color="#ffffff" /></instancedMesh>
        <instancedMesh ref={shadowRef} raycast={NOOP_RAYCAST} args={[sharedGeos.shadowPlane, undefined, placements.length]}><meshBasicMaterial map={textures.contactShadow} transparent opacity={isLight ? .62 : .78} depthWrite={false} /></instancedMesh>
      </>}
      {(lodTier === 'high' || businessView === 'standard') && <instancedMesh ref={rearDoorRef} name="RackRearDoor" raycast={NOOP_RAYCAST} args={[sharedGeos.door, undefined, placements.length]}><meshStandardMaterial map={textures.rearDoor.map} roughness={0.5} metalness={0.45} transparent={fadeDoors || isOptical} opacity={isPower ? 0.14 : fadeDoors ? 0.26 : isOptical ? 0.45 : 1} depthWrite={!fadeDoors} /></instancedMesh>}
      {lodTier === 'high' && syncedDeviceInstances.length > 0 && <>
        <instancedMesh key={`synced-dev-${syncedDeviceInstances.length}`} ref={syncedDeviceRef} name="RackSyncedDevices" raycast={NOOP_RAYCAST} args={[sharedGeos.unitBox, undefined, syncedDeviceInstances.length]}><meshStandardMaterial color="#ffffff" roughness={0.38} metalness={0.55} transparent={fadeDoors || isOptical} opacity={isPower ? 0.2 : fadeDoors ? 0.35 : isOptical ? 0.5 : 1} depthWrite={!fadeDoors} /></instancedMesh>
        <instancedMesh key={`synced-led-${syncedDeviceInstances.length}`} ref={syncedLedRef} name="RackSyncedDeviceLeds" raycast={NOOP_RAYCAST} args={[sharedGeos.unitBox, undefined, syncedDeviceInstances.length]}><meshBasicMaterial color="#ffffff" toneMapped={false} /></instancedMesh>
      </>}
      {lodTier !== 'low' && <instancedMesh ref={fillRef} raycast={NOOP_RAYCAST} args={[sharedGeos.unitBox, undefined, placements.length]}><meshBasicMaterial color="#ffffff" transparent opacity={isPower ? 0.9 : 0.85} toneMapped={isLight} /></instancedMesh>}
      <instancedMesh ref={stripRef} raycast={NOOP_RAYCAST} args={[sharedGeos.crown, undefined, placements.length]}><meshBasicMaterial color="#ffffff" toneMapped={isLight} /></instancedMesh>
      {lodTier !== 'low' && <instancedMesh ref={heatPlumeRef} raycast={NOOP_RAYCAST} args={[sharedGeos.unitBox, undefined, placements.length]}><meshBasicMaterial color="#ffffff" transparent opacity={0.32} depthWrite={false} /></instancedMesh>}
      {schematicPlacements.map(p => <StaticBox key={`wire-${p.rack.id}`} position={p.position} rotation={[0, resolveRackCabinetRenderTransform(p).rotationY, 0]} size={[p.schematicFootprint?.width ?? DEFAULT_RACK_FOOTPRINT.width, (p.schematicFootprint?.height ?? DEFAULT_RACK_FOOTPRINT.height) + 0.02, (p.schematicFootprint?.depth ?? DEFAULT_RACK_FOOTPRINT.depth) + 0.02]} basic color="#64748b" wireframe transparent opacity={0.45} depthWrite={false} />)}
      {selectedPlacement && <mesh geometry={sharedGeos.selectionRing} position={[selectedPlacement.position[0], 0.02, selectedPlacement.position[2]]} rotation={FLAT_ROTATION} raycast={NOOP_RAYCAST}><meshBasicMaterial color={palette.selectionRing} side={THREE.DoubleSide} /></mesh>}
      {labeledPlacements.map(p => {
        const hint = rackMetricsById?.[p.rack.id], isSel = p.rack.id === selectedRackId, isHov = p.rack.id === hoveredRackId, isSch = p.rack.id.startsWith('__preview__:');
        const offsetY = visibleLabels?.get(`rack:${p.rack.id}`) ?? 0;
        const { badgeMetric, metricColor } = resolveRackBadgeContent(p.rack, businessView, isSch, isLight, zh, resolveHonestPowerVisual(p.rack, hint), resolveHonestThermalVisual(p.rack, hint), deriveHonestRackHealth(p.rack, hint));
        return (
          <Html key={`lbl-${p.rack.id}`} position={[p.position[0], p.position[1] + resolveRackLabelTopOffset(p), p.position[2]]} center zIndexRange={isSel || isHov ? [40, 20] : [10, 0]}>
            <div style={offsetY ? { transform: `translateY(${offsetY}px)` } : undefined} className={`pointer-events-none whitespace-nowrap rounded border px-1.5 py-0.5 text-[9px] font-bold shadow-sm ${resolveRackPillClass(isSel, isHov, isSch, isLight)}`}>
              <span>{p.rack.name}</span><span className={`ml-1 text-[8px] font-semibold ${metricColor}`}>{badgeMetric}</span>
            </div>
          </Html>
        );
      })}
    </group>
  );
});

const SmartRoomLabelLayoutEngine: React.FC<{
  placements: RackFleetPlacement[]; odfUnits: DataCenterEquipmentPlacement[]; showRacks: boolean; showOdf: boolean;
  selectedRackId: string; hoveredRackId: string | null; selectedOdfId?: string | null; hoveredOdfId: string | null;
  businessView: RoomBusinessView; rackMetricsById?: Record<string, RackMetricVisualInput>; maxLabels: number;
  onLayoutChange: (next: Map<string, number>) => void;
}> = ({ placements, odfUnits, showRacks, showOdf, selectedRackId, hoveredRackId, selectedOdfId, hoveredOdfId, businessView, rackMetricsById, maxLabels, onLayoutChange }) => {
  const { camera, size } = useThree();
  const lastCamKeyRef = useRef(''), lastResultKeyRef = useRef(''), lastRunMsRef = useRef(0), scratchVec = useMemo(() => new THREE.Vector3(), []);
  useFrame(() => {
    const now = performance.now(); if (now - lastRunMsRef.current < 110) return;
    const camKey = [camera.position.x.toFixed(2), camera.position.y.toFixed(2), camera.position.z.toFixed(2), camera.quaternion.x.toFixed(3), camera.quaternion.y.toFixed(3), camera.quaternion.z.toFixed(3), size.width, size.height, placements.length, odfUnits.length, showRacks ? 1 : 0, showOdf ? 1 : 0, selectedRackId, hoveredRackId ?? '', selectedOdfId ?? '', hoveredOdfId ?? '', businessView, maxLabels].join('|');
    if (camKey === lastCamKeyRef.current) return;
    lastCamKeyRef.current = camKey; lastRunMsRef.current = now;
    const candidates: SmartLabelCandidate[] = [], lodTier = resolveRackLodTier(placements.length);
    const pushProjected = (id: string, x: number, y: number, z: number, width: number, priority: number, force: boolean) => {
      scratchVec.set(x, y, z); const distance = camera.position.distanceTo(scratchVec); scratchVec.project(camera);
      if (!force && (scratchVec.z < -1 || scratchVec.z > 1)) return;
      candidates.push({ id, screenX: (scratchVec.x * 0.5 + 0.5) * size.width, screenY: (-scratchVec.y * 0.5 + 0.5) * size.height, width, height: 20, priority, distance });
    };
    if (showRacks) for (const p of placements) {
      const sel = p.rack.id === selectedRackId, hov = p.rack.id === hoveredRackId;
      if (lodTier === 'low' && !sel && !hov && businessView !== 'alert') continue;
      const health = deriveHonestRackHealth(p.rack, rackMetricsById?.[p.rack.id]);
      pushProjected(`rack:${p.rack.id}`, p.position[0], p.position[1] + 1.12, p.position[2], Math.min(148, Math.max(76, p.rack.name.length * 7 + 44)), sel ? 1000 : hov ? 950 : health === 'critical' ? 600 : health === 'warning' ? 480 : 200, sel || hov);
    }
    if (showOdf) for (const odf of odfUnits) {
      const sel = odf.id === selectedOdfId, hov = odf.id === hoveredOdfId;
      pushProjected(`odf:${odf.id}`, odf.position[0], odf.position[1] + odf.height / 2 + 0.24, odf.position[2], Math.min(156, Math.max(88, odf.label.length * 7 + 48)), sel ? 1000 : hov ? 950 : businessView === 'optical' ? 550 : odf.isPlaceholder ? 260 : 340, sel || hov);
    }
    const placed = layoutScreenSpaceLabels(candidates, size.width, size.height, lodTier === 'low' ? Math.min(8, maxLabels) : maxLabels, 6);
    const resultKey = placed.map(item => `${item.id}:${item.offsetY}`).join(',');
    if (resultKey !== lastResultKeyRef.current) { lastResultKeyRef.current = resultKey; onLayoutChange(new Map(placed.map(item => [item.id, item.offsetY]))); }
  });
  return null;
};

// Trace only the outer edges of inferred placements. Triangle diagonals obscure facility panels.
function SchematicOutline({ unit }: { unit: DataCenterEquipmentPlacement }) {
  const geometry = useMemo(() => {
    const box = new THREE.BoxGeometry(1, 1, 1);
    const edges = new THREE.EdgesGeometry(box);
    box.dispose();
    return edges;
  }, []);
  useEffect(() => () => geometry.dispose(), [geometry]);
  return <lineSegments geometry={geometry} position={unit.position} rotation={[0, unit.rotationY, 0]}
    scale={[unit.width + .03, unit.height + .02, unit.depth + .03]} raycast={NOOP_RAYCAST}>
    <lineBasicMaterial color="#94a3b8" transparent opacity={.46} depthWrite={false} />
  </lineSegments>;
}

const FacilityUnitWithCue: React.FC<{
  unit: DataCenterEquipmentPlacement; visible?: boolean; showLabel: boolean; analysisMode: RoomAnalysisMode;
  castShadow: boolean; onSelect?: (unit: DataCenterEquipmentPlacement) => void;
}> = ({ unit, visible, showLabel, analysisMode, castShadow, onSelect }) => (
  <group visible={visible}>
    <RoomFacilityGlbUnit item={unit} showLabel={showLabel} analysisMode={analysisMode} castShadow={castShadow} onSelect={onSelect} />
    {(unit.kind === 'crac' || unit.kind === 'pdf' || unit.kind === 'ups' || unit.kind === 'battery') && (
      <StaticPlane position={[unit.position[0], .007, unit.position[2]]} rotation={[-Math.PI / 2, 0, unit.rotationY]}
        size={[unit.width + .41, unit.depth + .41]} map={getSoftContactShadowTexture()} basic transparent opacity={.66} depthWrite={false} />
    )}
    {(unit.isPlaceholder || unit.entitySource === 'schematic') && <SchematicOutline unit={unit} />}
  </group>
);

export const DataCenterRoomContent: React.FC<{
  room: DataCenterRoomModel; placements: RoomSceneRackPlacement[]; rackDeviceSlots?: Record<string, RackSyncedDeviceSlot[]>;
  selectedRackId: string; selectedOdfId?: string | null; odfDoorOpen?: boolean; activeZoneId?: string | null;
  analysisMode?: RoomAnalysisMode; businessView?: RoomBusinessView; themeMode?: RoomThemeMode;
  cameraPreset?: RoomCameraPreset; layers: RoomLayerVisibility; interRackLinks: InterRackLink[];
  renderBudget?: RoomRenderBudget; roomRootRef?: React.RefObject<THREE.Group | null>; customModels?: ImportedGlbAsset[];
  hoveredRackId?: string | null; rackMetricsById?: Record<string, RackMetricVisualInput>; zh: boolean;
  onSelectRack: (rackId: string) => void; onOpenRack: (rackId: string) => void;
  onInspectOdf?: (unit?: DataCenterEquipmentPlacement) => void; onHoverRack?: (rackId: string | null) => void;
  onSelectFacility?: (unit: DataCenterEquipmentPlacement) => void;
}> = React.memo(({
  room, placements, rackDeviceSlots, selectedRackId, selectedOdfId, odfDoorOpen = false, activeZoneId,
  analysisMode, businessView: explicitView, themeMode = 'light', cameraPreset = 'cutaway', layers,
  interRackLinks, renderBudget, roomRootRef, customModels, hoveredRackId: extHover, rackMetricsById, zh,
  onSelectRack, onOpenRack, onInspectOdf, onHoverRack, onSelectFacility,
}) => {
  const effectiveLayers = useMemo(() => resolveRoomLayers(layers), [layers]);
  const businessView = resolveEffectiveBusinessView(explicitView, analysisMode);
  const legacyAnalysisMode: RoomAnalysisMode = businessView === 'power' ? 'power' : businessView === 'thermal' ? 'thermal' : 'physical';
  const maxHtmlLabels = renderBudget?.maxHtmlLabels ?? 16, castShadow = Boolean(renderBudget?.shadows);
  const [internalHover, setInternalHover] = useState<string | null>(null), [hoveredOdfId, setHoveredOdfId] = useState<string | null>(null);
  const updateRackHover = React.useCallback((id: string | null) => {
    setInternalHover(id);
    onHoverRack?.(id);
  }, [onHoverRack]);
  const [visibleLabels, setVisibleLabels] = useState<Map<string, number>>(() => new Map());
  const hoveredRackId = extHover !== undefined ? extHover : internalHover;
  const hasAnyThermalData = useMemo(() => placements.some(p => resolveHonestThermalVisual(p.rack, rackMetricsById?.[p.rack.id]).hasData), [placements, rackMetricsById]);
  const equipment = useMemo(() => [...room.cracUnits, ...room.pdfCabinets, ...room.batteryUnits, ...room.upsUnits],
    [room.cracUnits, room.pdfCabinets, room.batteryUnits, room.upsUnits]);
  const showFacilityLabels = effectiveLayers.cooling && placements.length <= Math.min(12, maxHtmlLabels);
  return (
    <group ref={roomRootRef} name="DataCenterHall3D">
      <SmartRoomLabelLayoutEngine placements={placements} odfUnits={room.odfUnits} showRacks={effectiveLayers.racks} showOdf={effectiveLayers.odf} selectedRackId={selectedRackId} hoveredRackId={hoveredRackId} selectedOdfId={selectedOdfId} hoveredOdfId={hoveredOdfId} businessView={businessView} rackMetricsById={rackMetricsById} maxLabels={maxHtmlLabels} onLayoutChange={setVisibleLabels} />
      <DataCenterFloor room={room} showAisle={effectiveLayers.coldAisle} businessView={businessView} themeMode={themeMode} hasAnyThermalData={hasAnyThermalData} />
      <group name="LayerWallsArchitecture" visible={effectiveLayers.walls}>
        <DataCenterZonesLayer zones={room.zones} activeZoneId={activeZoneId} themeMode={themeMode} zh={zh} />
        <DataCenterArchitecture room={room} cameraPreset={cameraPreset} themeMode={themeMode} />
      </group>
      <group name="LayerColdAisle" visible={effectiveLayers.coldAisle}><ColdAisleContainment room={room} themeMode={themeMode} /></group>
      <group name="LayerOverheadTrays" visible={effectiveLayers.trays}><OverheadCableTrays room={room} placements={placements} businessView={businessView} /></group>
      {interRackLinks.length > 0 && (effectiveLayers.trays || businessView === 'optical') && (
        <InterRackTrunkCables links={interRackLinks} placements={placements} odfUnits={room.odfUnits} selectedRackId={selectedRackId} selectedOdfId={selectedOdfId} businessView={businessView} />
      )}
      <group name="LayerOdfFrames" visible={effectiveLayers.odf}>
        {room.odfUnits.map((unit, idx) => {
          const isSel = selectedOdfId === unit.id, showLbl = effectiveLayers.odf && (isSel || hoveredOdfId === unit.id || visibleLabels.has(`odf:${unit.id}`));
          return !unit.odfFrame ? (
            <FacilityUnitWithCue key={unit.id} unit={unit} showLabel={showLbl} analysisMode={legacyAnalysisMode} castShadow={castShadow} onSelect={() => onInspectOdf?.(unit)} />
          ) : (
            <OdfCabinetUnit key={unit.id} item={unit} showLabel={showLbl} isSelected={isSel} isDoorOpen={Boolean(odfDoorOpen && (selectedOdfId ? isSel : idx === 0))} themeMode={themeMode} opticalHighlight={businessView === 'optical'} labelOffsetY={visibleLabels.get(`odf:${unit.id}`) ?? 0} onHoverChange={hov => setHoveredOdfId(hov ? unit.id : (prev => (prev === unit.id ? null : prev)))} onInspectOdf={() => onInspectOdf?.(unit)} />
          );
        })}
      </group>
      <group name="LayerCoolingPower" visible={effectiveLayers.cooling}>
        {!showFacilityLabels && equipment.length >= 8
          ? <FacilityBatch items={equipment} mode={legacyAnalysisMode} castShadow={castShadow} onSelect={onSelectFacility} />
          : equipment.map(unit => (
          <FacilityUnitWithCue key={unit.id} unit={unit} showLabel={showFacilityLabels} analysisMode={legacyAnalysisMode} castShadow={castShadow} onSelect={onSelectFacility} />
        ))}
      </group>
      {room.customFacilities && room.customFacilities.length > 0 && (
        <group name="SpatialCustomFacilities">
          {room.customFacilities.map(unit => {
            const vis = resolveCustomFacilityVisible(unit.kind, effectiveLayers);
            return <FacilityUnitWithCue key={unit.id} unit={unit} visible={vis} showLabel={showFacilityLabels && vis} analysisMode={legacyAnalysisMode} castShadow={castShadow} onSelect={onSelectFacility} />;
          })}
        </group>
      )}
      <group name="LayerFireMep" visible={effectiveLayers.fire}><DataCenterMepFireLayer room={room} zh={zh} hideOverhead={cameraPreset === 'top'} showWalls={effectiveLayers.walls} cameraPreset={cameraPreset} /></group>
      {effectiveLayers.airflow && <DataCenterAirflowStreams room={room} placements={placements} budget={renderBudget} />}
      <group name="LayerRackFleet" visible={effectiveLayers.racks}>
        <DataCenterRackFleet placements={placements} rackDeviceSlots={rackDeviceSlots} selectedRackId={selectedRackId} hoveredRackId={hoveredRackId} businessView={businessView} themeMode={themeMode} rackMetricsById={rackMetricsById} visibleLabels={visibleLabels} showLabels={effectiveLayers.racks} maxHtmlLabels={effectiveLayers.racks ? maxHtmlLabels : 0} castShadow={castShadow} zh={zh} onSelectRack={onSelectRack} onOpenRack={onOpenRack} onHoverRack={updateRackHover} />
      </group>
      {customModels && customModels.length > 0 && (
        <group name="ImportedGlbModels">{customModels.map(m => <primitive key={m.id} object={m.object} position={m.position} rotation={[0, m.rotationY, 0]} scale={m.scale} />)}</group>
      )}
    </group>
  );
});
