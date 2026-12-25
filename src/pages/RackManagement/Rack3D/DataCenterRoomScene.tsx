import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { useFrame, useThree } from '@react-three/fiber';
import { Html } from '@react-three/drei';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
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
  getEquipmentHmiTexture, getPerforatedColdTileTexture, getRackFacadeTexture,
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

const DataCenterFloor: React.FC<{ room: DataCenterRoomModel; businessView: RoomBusinessView; themeMode: RoomThemeMode; hasAnyThermalData: boolean }> = ({ room, businessView, themeMode, hasAnyThermalData }) => {
  const { width, depth, centerX, centerZ } = room.bounds;
  const palette = ROOM_THEME_PALETTES[themeMode], isLight = themeMode === 'light';
  const { floorMap, floorRoughness } = useMemo(() => {
    const base = getRaisedFloorPbrTextures(themeMode);
    const rx = Math.max(4, Math.round(width / 1.2)), rz = Math.max(4, Math.round(depth / 1.2));
    return { floorMap: cloneRepeatedTexture(base.map, rx, rz), floorRoughness: cloneRepeatedTexture(base.roughnessMap, rx, rz) };
  }, [width, depth, themeMode]);
  const perfTex = useMemo(() => getPerforatedColdTileTexture(themeMode), [themeMode]);
  useEffect(() => () => { floorMap.dispose(); floorRoughness.dispose(); }, [floorMap, floorRoughness]);
  const isThermalGlow = businessView === 'thermal' && hasAnyThermalData;
  const borderColor = isThermalGlow ? '#0ea5e9' : isLight ? '#38bdf8' : '#0284c7';
  return (
    <group>
      <mesh position={[centerX, 0, centerZ]} rotation={FLAT_ROTATION} receiveShadow>
        <planeGeometry args={[width, depth]} />
        <meshStandardMaterial map={floorMap} roughnessMap={floorRoughness} color={businessView === 'power' && !isLight ? '#94a3b8' : '#ffffff'} roughness={isLight ? 0.78 : 0.56} metalness={isLight ? 0.08 : 0.22} />
      </mesh>
      <StaticBox position={[centerX, -0.06, centerZ]} size={[width + 0.28, 0.12, depth + 0.28]} color={palette.plinth} roughness={0.65} metalness={isLight ? 0.12 : 0.35} />
      {room.coldAisles.map(aisle => (
        <group key={`cold-floor-${aisle.id}`} position={[aisle.centerX, 0.008, aisle.z]}>
          <StaticPlane size={[aisle.spanX, aisle.width - 0.08]} map={perfTex} roughness={isLight ? 0.58 : 0.42} metalness={isLight ? 0.22 : 0.48} emissive={isThermalGlow ? '#0ea5e9' : '#0284c7'} emissiveIntensity={isThermalGlow ? 0.45 : isLight ? 0.04 : 0.16} />
          {[aisle.width / 2 - 0.02, -aisle.width / 2 + 0.02].map(dz => (
            <StaticPlane key={dz} position={[0, 0.004, dz]} size={[aisle.spanX + 0.08, 0.032]} basic color={borderColor} transparent opacity={isLight ? 0.65 : 0.85} toneMapped={isLight} />
          ))}
        </group>
      ))}
    </group>
  );
};

const DataCenterZonesLayer: React.FC<{ zones: DataCenterZoneModel[]; activeZoneId?: string | null; themeMode: RoomThemeMode; zh: boolean }> = ({ zones, activeZoneId, themeMode, zh }) => (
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
);

const DataCenterArchitecture: React.FC<{ room: DataCenterRoomModel; cameraPreset: RoomCameraPreset; themeMode: RoomThemeMode }> = ({ room, cameraPreset, themeMode }) => {
  const { minX, maxX, minZ, maxZ, width, depth, centerX, centerZ, ceilingY } = room.bounds;
  const palette = ROOM_THEME_PALETTES[themeMode], isLight = themeMode === 'light';
  const backWallRef = useRef<THREE.Group>(null), leftWallRef = useRef<THREE.Group>(null), frontWallRef = useRef<THREE.Group>(null), rightWallRef = useRef<THREE.Group>(null), ceilingRef = useRef<THREE.Group>(null);
  const wallTexX = useMemo(() => cloneRepeatedTexture(getWallPanelTexture(themeMode), Math.max(2, Math.round(width / 2.4)), 1), [width, themeMode]);
  const wallTexZ = useMemo(() => cloneRepeatedTexture(getWallPanelTexture(themeMode), Math.max(2, Math.round(depth / 2.4)), 1), [depth, themeMode]);
  useEffect(() => () => { wallTexX.dispose(); wallTexZ.dispose(); }, [wallTexX, wallTexZ]);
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
        <StaticBox position={[centerX, ceilingY / 2, minZ - 0.08]} size={[width + 0.2, ceilingY, 0.14]} map={wallTexX} {...wallMat} />
        {columnXs.map((cx, i) => <StaticBox key={i} position={[cx, ceilingY / 2, minZ + 0.04]} size={[0.22, ceilingY, 0.22]} {...colMat} />)}
      </group>
      <group ref={leftWallRef} visible={init.showLeftWall}>
        <StaticBox position={[minX - 0.08, ceilingY / 2, centerZ]} size={[0.14, ceilingY, depth + 0.2]} map={wallTexZ} {...wallMat} />
        <StaticBox position={[minX + 0.01, 2.35, centerZ]} size={[0.04, 1.15, depth * 0.7]} color={palette.glassColor} transparent opacity={isLight ? 0.1 : 0.14} roughness={0.14} metalness={0.2} />
        {columnZs.map((cz, i) => <StaticBox key={i} position={[minX + 0.04, ceilingY / 2, cz]} size={[0.22, ceilingY, 0.22]} {...colMat} />)}
      </group>
      <group ref={frontWallRef} visible={init.showFrontWall}><StaticBox position={[centerX, ceilingY / 2, maxZ + 0.08]} size={[width + 0.2, ceilingY, 0.14]} map={wallTexX} {...wallMat} /></group>
      <group ref={rightWallRef} visible={init.showRightWall}><StaticBox position={[maxX + 0.08, ceilingY / 2, centerZ]} size={[0.14, ceilingY, depth + 0.2]} map={wallTexZ} {...wallMat} /></group>
      <group ref={ceilingRef} visible={init.showCeiling}>
        {columnXs.slice(0, -1).map((cx, i) => (
          <group key={i} position={[(cx + columnXs[i + 1]) / 2, ceilingY - 0.12, centerZ]}>
            <StaticBox size={[0.12, 0.14, depth]} color={palette.trussColor} roughness={0.45} metalness={0.5} />
            <StaticBox position={[0, -0.09, 0]} size={[0.16, 0.03, depth * 0.76]} basic color="#e0f2fe" />
          </group>
        ))}
      </group>
    </group>
  );
};

const ColdAisleContainment: React.FC<{ room: DataCenterRoomModel; themeMode: RoomThemeMode }> = ({ room, themeMode }) => {
  const isLight = themeMode === 'light', canopyY = 2.02;
  return (
    <group>
      {room.coldAisles.map(aisle => {
        const { spanX: canopyW, z: aisleZ, width: aisleW, centerX } = aisle;
        return (
          <group key={`contain-${aisle.id}`}>
            <StaticBox position={[centerX, canopyY, aisleZ]} size={[canopyW, 0.03, aisleW]} color={isLight ? '#38bdf8' : '#7dd3fc'} transparent opacity={isLight ? 0.14 : 0.18} roughness={0.12} metalness={0.2} depthWrite={false} />
            {[-aisleW / 2, aisleW / 2].map(dz => <StaticBox key={dz} position={[centerX, canopyY, aisleZ + dz]} size={[canopyW + 0.06, 0.055, 0.055]} color={isLight ? '#94a3b8' : '#64748b'} roughness={0.35} metalness={0.72} />)}
            <StaticBox position={[centerX, canopyY - 0.025, aisleZ]} size={[canopyW - 0.25, 0.02, 0.05]} basic color={isLight ? '#e0f2fe' : '#bae6fd'} />
            {[-1, 1].map(side => (
              <group key={side} position={[centerX + side * (canopyW / 2), 0, aisleZ]}>
                {[-aisleW / 2 + 0.04, aisleW / 2 - 0.04].map(dz => <StaticBox key={dz} position={[0, canopyY / 2, dz]} size={[0.055, canopyY, 0.055]} color={isLight ? '#64748b' : '#334155'} roughness={0.35} metalness={0.72} />)}
                <StaticBox position={[0, canopyY - 0.02, 0]} size={[0.075, 0.14, aisleW]} color={isLight ? '#475569' : '#1e293b'} roughness={0.4} metalness={0.68} />
                {[-0.34, 0.34].map(dz => <StaticBox key={dz} position={[0, 0.96, dz]} size={[0.024, 1.9, 0.42]} color="#38bdf8" transparent opacity={isLight ? 0.11 : 0.14} roughness={0.1} metalness={0.2} depthWrite={false} />)}
              </group>
            ))}
            <StaticPlane position={[centerX, canopyY + 0.09, aisleZ + aisleW / 2 + 0.01]} rotation={[0, 0, 0]} size={[Math.min(1.6, canopyW * 0.65), 0.15]} basic map={getEquipmentHmiTexture('crac', aisle.label, 'COLD AISLE 1.2m')} toneMapped={false} />
          </group>
        );
      })}
    </group>
  );
};

const TraySegmentMesh: React.FC<{ segment: DataCenterTraySegment; businessView: RoomBusinessView }> = ({ segment, businessView }) => {
  const { length, midX, midY, midZ, angle, w } = computeSegmentMetrics(segment);
  const isPower = businessView === 'power', isOpt = businessView === 'optical';
  const pFade = { transparent: isPower, opacity: isPower ? 0.24 : 1 };
  return (
    <group position={[midX, midY, midZ]} rotation={[0, angle, 0]}>
      {segment.kind === 'fiber' ? (
        <>
          <StaticBox position={[0, -0.04, 0]} size={[w, 0.025, length]} color="#eab308" emissive={isOpt ? '#ca8a04' : '#000000'} emissiveIntensity={isOpt ? 0.45 : 0} roughness={0.35} metalness={0.25} {...pFade} />
          {[-w / 2, w / 2].map(sx => <StaticBox key={sx} position={[sx, 0.01, 0]} size={[0.024, 0.11, length]} color="#facc15" emissive={isOpt ? '#eab308' : '#000000'} emissiveIntensity={isOpt ? 0.35 : 0} roughness={0.32} metalness={0.28} {...pFade} />)}
          <StaticBox position={[-w * 0.18, -0.008, 0]} size={[0.055, 0.036, length - 0.08]} color="#06b6d4" emissive="#0891b2" emissiveIntensity={isOpt ? 0.75 : isPower ? 0.05 : 0.25} roughness={0.35} {...pFade} />
          <StaticBox position={[w * 0.16, -0.01, 0]} size={[0.048, 0.032, length - 0.08]} color="#fde047" emissive="#ca8a04" emissiveIntensity={isOpt ? 0.65 : isPower ? 0.04 : 0.2} roughness={0.35} {...pFade} />
        </>
      ) : (
        <>
          {[-w / 2, w / 2].map(sx => <StaticBox key={sx} position={[sx, 0, 0]} size={[0.026, 0.08, length]} color="#94a3b8" roughness={0.34} metalness={0.78} transparent={isOpt} opacity={isOpt ? 0.28 : 1} />)}
          {([[-w * 0.22, '#ef4444', '#7f1d1d'], [w * 0.22, '#3b82f6', '#1e3a8a']] as const).map(([px, col, dim]) => (
            <StaticBox key={px} position={[px, 0.006, 0]} size={[0.052, 0.044, length - 0.06]} color={col} emissive={isPower ? col : dim} emissiveIntensity={isPower ? 1.35 : 0.15} toneMapped={!isPower} roughness={0.36} metalness={0.45} transparent={isOpt} opacity={isOpt ? 0.25 : 1} />
          ))}
        </>
      )}
    </group>
  );
};

const OverheadCableTrays: React.FC<{ room: DataCenterRoomModel; placements: RackFleetPlacement[]; businessView: RoomBusinessView }> = ({ room, placements, businessView }) => {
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
        for (const side of [-1, 1]) { const lx = side * (w / 2 + 0.01); hList.push({ x: midX + lx * cosA + lz * sinA, y: midY + rodH / 2, z: midZ - lx * sinA + lz * cosA, rotY: 0, sx: 0.016, sy: rodH, sz: 0.016 }); }
      }
    });
    return { rungs: rList, hangers: hList };
  }, [room.trays, room.bounds.ceilingY]);
  useEffect(() => {
    const fd = fiberDropRef.current, cb = curvedBundleRef.current, pd = powerDropRef.current;
    if (fd && cb && pd) {
      placements.forEach((p, i) => {
        const [x, , z] = p.position, dir = p.facing ?? 1, rotY = dir === -1 ? Math.PI : 0;
        fd.setMatrixAt(i, setDummyMatrix(_fleetDummy, x + dir * 0.14, 2.55, z + dir * 0.24, rotY));
        cb.setMatrixAt(i, setDummyMatrix(_fleetDummy, x + dir * 0.14, 1.98, z + dir * 0.24, rotY));
        pd.setMatrixAt(i, setDummyMatrix(_fleetDummy, x - dir * 0.18, 2.16, z - dir * 0.24, rotY));
      });
      fd.instanceMatrix.needsUpdate = cb.instanceMatrix.needsUpdate = pd.instanceMatrix.needsUpdate = true;
    }
    applyTransformInstances(rungRef.current, rungs, _fleetDummy);
    applyTransformInstances(hangerRef.current, hangers, _fleetDummy);
  }, [placements, rungs, hangers]);
  const isPower = businessView === 'power', isOpt = businessView === 'optical';
  return (
    <group>
      {room.trays.map(seg => <TraySegmentMesh key={seg.id} segment={seg} businessView={businessView} />)}
      {placements.length > 0 && <>
        <instancedMesh ref={fiberDropRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, placements.length]}><boxGeometry args={[0.18, 0.22, 0.12]} /><meshStandardMaterial color="#facc15" roughness={0.32} metalness={0.28} transparent={isPower} opacity={isPower ? 0.26 : 1} /></instancedMesh>
        <instancedMesh ref={curvedBundleRef} raycast={NOOP_RAYCAST} args={[curvedDropGeo, undefined, placements.length]}><meshStandardMaterial color="#06b6d4" emissive="#0891b2" emissiveIntensity={isOpt ? 0.65 : isPower ? 0.05 : 0.26} roughness={0.38} transparent={isPower} opacity={isPower ? 0.24 : 1} /></instancedMesh>
        <instancedMesh ref={powerDropRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, placements.length]}><boxGeometry args={[0.14, 0.44, 0.1]} /><meshStandardMaterial color={isPower ? '#f59e0b' : '#475569'} emissive={isPower ? '#d97706' : '#000000'} emissiveIntensity={isPower ? 1.0 : 0} roughness={0.35} metalness={0.75} transparent={isOpt} opacity={isOpt ? 0.25 : 1} /></instancedMesh>
      </>}
      {rungs.length > 0 && <instancedMesh ref={rungRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, rungs.length]}><boxGeometry args={[1, 1, 1]} /><meshStandardMaterial color="#64748b" roughness={0.35} metalness={0.82} /></instancedMesh>}
      {hangers.length > 0 && <instancedMesh ref={hangerRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, hangers.length]}><boxGeometry args={[1, 1, 1]} /><meshStandardMaterial color="#64748b" roughness={0.35} metalness={0.85} /></instancedMesh>}
      {room.pdfCabinets.map(pdf => (
        <group key={`pdf-riser-${pdf.id}`} position={[pdf.position[0], 2.17, pdf.position[2] - (Math.abs(pdf.rotationY) > Math.PI / 2 ? -1 : 1) * 0.24]}>
          <StaticBox size={[0.3, 0.34, 0.14]} color="#475569" roughness={0.35} metalness={0.78} />
          <StaticBox position={[-0.07, 0, 0.072]} size={[0.05, 0.34, 0.025]} basic color={isPower ? '#ef4444' : '#dc2626'} toneMapped={!isPower} />
          <StaticBox position={[0.07, 0, 0.072]} size={[0.05, 0.34, 0.025]} basic color={isPower ? '#3b82f6' : '#2563eb'} toneMapped={!isPower} />
        </group>
      ))}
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
};

interface AirflowParticle { origin: THREE.Vector3; dir: THREE.Vector3; travel: number; speed: number; phase: number; isHot: boolean; }

const DataCenterAirflowStreams: React.FC<{ room: DataCenterRoomModel; placements: RackFleetPlacement[]; budget?: RoomRenderBudget }> = ({ room, placements, budget }) => {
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
};

const InterRackTrunkCables: React.FC<{
  links: InterRackLink[]; placements: RackFleetPlacement[]; odfUnits: DataCenterEquipmentPlacement[];
  selectedRackId: string; selectedOdfId?: string | null; businessView: RoomBusinessView;
}> = ({ links, placements, odfUnits, selectedRackId, selectedOdfId, businessView }) => {
  const placementMap = useMemo(() => new Map(placements.map(p => [p.rack.id, p])), [placements]);
  const odfMap = useMemo(() => { const m = new Map<string, DataCenterEquipmentPlacement>(); odfUnits.forEach(u => { m.set(u.id, u); if (u.odfFrame?.id) m.set(u.odfFrame.id, u); }); return m; }, [odfUnits]);
  const builtLinks = useMemo(() => {
    const physical: Array<{ id: string; geo: THREE.TubeGeometry; endpoints: [Vec3, Vec3]; highlighted: boolean; isOdfAnchored: boolean }> = [];
    const dashed: Array<{ id: string; lineObj: THREE.Line; geo: THREE.BufferGeometry; mat: THREE.LineDashedMaterial }> = [];
    const isOpt = businessView === 'optical';
    for (const link of links) {
      const srcOdf = link.sourceOdfId ? odfMap.get(link.sourceOdfId) : undefined;
      const dstOdf = link.targetOdfId ? odfMap.get(link.targetOdfId) : undefined;
      const srcPos = srcOdf?.position ?? placementMap.get(link.sourceRackId)?.position;
      const dstPos = dstOdf?.position ?? placementMap.get(link.targetRackId)?.position;
      if (!srcPos || !dstPos) continue;
      const isOdfAnchored = Boolean(srcOdf || dstOdf), isPhysical = link.linkKind === 'physical' || (link.linkKind == null && isOdfAnchored);
      const highlighted = link.sourceRackId === selectedRackId || link.targetRackId === selectedRackId || Boolean(selectedOdfId && (link.sourceOdfId === selectedOdfId || link.targetOdfId === selectedOdfId));
      const [sx, , sz] = srcPos, [dx, , dz] = dstPos, trayY = isPhysical ? 2.72 : 2.86;
      const curve = new THREE.CatmullRomCurve3([new THREE.Vector3(sx + 0.12, 1.98, sz + 0.18), new THREE.Vector3(sx + 0.12, trayY, sz + 0.18), new THREE.Vector3((sx + dx) / 2, trayY + (isPhysical ? 0.06 : 0.14), (sz + dz) / 2 + 0.18), new THREE.Vector3(dx + 0.12, trayY, dz + 0.18), new THREE.Vector3(dx + 0.12, 1.98, dz + 0.18)]);
      if (isPhysical) {
        physical.push({ id: link.id, geo: new THREE.TubeGeometry(curve, 32, highlighted || isOpt ? 0.032 : 0.024, 8, false), endpoints: [[sx + 0.12, 2.02, sz + 0.18], [dx + 0.12, 2.02, dz + 0.18]], highlighted: highlighted || isOpt, isOdfAnchored });
      } else {
        const geo = new THREE.BufferGeometry().setFromPoints(curve.getPoints(36));
        const mat = new THREE.LineDashedMaterial({ color: highlighted ? '#0284c7' : isOpt ? '#6366f1' : '#38bdf8', dashSize: 0.22, gapSize: 0.14, transparent: true, opacity: highlighted || isOpt ? 0.95 : 0.65 });
        const lineObj = new THREE.Line(geo, mat); lineObj.computeLineDistances(); lineObj.raycast = NOOP_RAYCAST;
        dashed.push({ id: link.id, lineObj, geo, mat });
      }
    }
    return { physical, dashed };
  }, [links, placementMap, odfMap, selectedRackId, selectedOdfId, businessView]);
  useEffect(() => () => { builtLinks.physical.forEach(c => c.geo.dispose()); builtLinks.dashed.forEach(d => { d.geo.dispose(); d.mat.dispose(); }); }, [builtLinks]);
  return (
    <group>
      {builtLinks.physical.map(({ id, geo, endpoints, highlighted, isOdfAnchored }) => (
        <group key={`phys-${id}`}>
          <mesh geometry={geo} raycast={NOOP_RAYCAST}><meshStandardMaterial color={isOdfAnchored ? '#f59e0b' : highlighted ? '#06b6d4' : '#0891b2'} emissive={isOdfAnchored ? '#d97706' : '#06b6d4'} emissiveIntensity={highlighted ? 0.85 : 0.35} roughness={0.3} metalness={0.25} /></mesh>
          {endpoints.map((pt, i) => <mesh key={i} position={pt} raycast={NOOP_RAYCAST}><sphereGeometry args={[0.05, 10, 10]} /><meshBasicMaterial color={isOdfAnchored ? '#f59e0b' : '#22d3ee'} /></mesh>)}
        </group>
      ))}
      {builtLinks.dashed.map(({ id, lineObj }) => <primitive key={`dash-${id}`} object={lineObj} />)}
    </group>
  );
};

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
    const list: Array<{ x: number; y: number; z: number; dir: 1 | -1; height: number; chassisColor: string; ledColor: string }> = [];
    for (const p of placements) {
      const devices = rackDeviceSlots[p.rack.id]; if (!devices?.length) continue;
      const [rx, ry, rz] = p.position, dir = p.facing ?? 1, totalU = Math.max(1, p.rack.total_u || 42), slotH = 1.84 / totalU;
      for (const dev of devices) {
        const uPos = Math.max(1, Math.min(totalU, Number(dev.u_position) || 1));
        const uH = Math.max(1, Math.min(totalU - uPos + 1, Number(dev.u_height) || 1));
        list.push({ x: rx, y: ry - 0.92 + (uPos - 1 + uH / 2) * slotH, z: rz + dir * 0.494, dir, height: Math.max(0.032, uH * slotH - 0.005), chassisColor: resolveDeviceChassisColor(dev.role), ledColor: resolveDeviceLedColor(dev.status) });
      }
    }
    return list;
  }, [lodTier, placements, rackDeviceSlots]);
  useEffect(() => {
    const shell = shellRef.current, strip = stripRef.current; if (!shell || !strip) return;
    const emptyDoor = emptyDoorRef.current, stdDoor = standardDoorRef.current, coreDoor = coreDoorRef.current, srvDoor = serverDoorRef.current;
    const rearDoor = rearDoorRef.current, frontCue = frontCueRef.current, shadow = shadowRef.current, fill = fillRef.current, plume = heatPlumeRef.current;
    placements.forEach((p, i) => {
      const [x, y, z] = p.position, { rotationY: rotY, footprint, scale: [sx, sy, sz] } = resolveRackCabinetRenderTransform(p);
      const isPh = p.rack.id.startsWith('__preview__:'), fx = Math.sin(rotY), fz = Math.cos(rotY), rx = Math.cos(rotY), rz = -Math.sin(rotY);
      const selected = p.rack.id === selectedRackId, hovered = p.rack.id === hoveredRackId, hint = rackMetricsById?.[p.rack.id];
      const health = deriveHonestRackHealth(p.rack, hint), power = resolveHonestPowerVisual(p.rack, hint), thermal = resolveHonestThermalVisual(p.rack, hint);
      const usedU = Math.max(0, p.rack.used_u || 0), totalU = Math.max(0, p.rack.total_u || 0);
      const isEmpty = usedU <= 0 && (p.rack.device_count || 0) <= 0, hasSynced = Boolean(lodTier === 'high' && rackDeviceSlots?.[p.rack.id]?.length);
      const colorCtx: RackVisualColorsCtx = { businessView, isPlaceholder: isPh, isLight, selected, hovered, palette, themeMode, powerColor: power.color, thermal, health, usedU, totalU };
      const hl = selected ? 1.025 : hovered ? 1.012 : 1;
      shell.setMatrixAt(i, setDummyMatrix(_fleetDummy, x, y, z, rotY, sx * hl, sy, sz * hl));
      shell.setColorAt(i, _fleetColor.set(resolveRackShellColor(colorCtx)));
      const dOff = isPh ? footprint.depth / 2 + 0.006 : 0.486, dS = selected ? 1.025 : 1;
      if (emptyDoor && stdDoor && coreDoor && srvDoor) {
        const m = setDummyMatrix(_fleetDummy, x + fx * dOff, y, z + fz * dOff, rotY, sx * dS, sy * dS, 1);
        const useEmpty = isEmpty || hasSynced || isPh;
        emptyDoor.setMatrixAt(i, useEmpty ? m : _fleetZeroMatrix);
        stdDoor.setMatrixAt(i, !useEmpty && (p.archetype === 'standard' || p.archetype === 'odf') ? m : _fleetZeroMatrix);
        coreDoor.setMatrixAt(i, !useEmpty && p.archetype === 'chassis_core' ? m : _fleetZeroMatrix);
        srvDoor.setMatrixAt(i, !useEmpty && p.archetype === 'server' ? m : _fleetZeroMatrix);
      }
      if (rearDoor) rearDoor.setMatrixAt(i, setDummyMatrix(_fleetDummy, x - fx * dOff, y, z - fz * dOff, rotY + Math.PI, sx * dS, sy * dS, 1));
      if (frontCue) {
        frontCue.setMatrixAt(i, setDummyMatrix(_fleetDummy, x + fx * (isPh ? footprint.depth / 2 + 0.012 : 0.494), isPh ? y - footprint.height / 2 + 0.055 : y - 0.945, z + fz * (isPh ? footprint.depth / 2 + 0.012 : 0.494), rotY, sx, 1, 1));
        frontCue.setColorAt(i, _fleetColor.set(isPh ? '#94a3b8' : '#38bdf8'));
      }
      if (shadow) {
        _fleetDummy.position.set(x, 0.006, z); _fleetDummy.rotation.set(-Math.PI / 2, 0, rotY);
        _fleetDummy.scale.set(isPh ? (footprint.width + 0.3) / 1.12 : 1, isPh ? (footprint.depth + 0.28) / 1.24 : 1, 1);
        _fleetDummy.updateMatrix(); shadow.setMatrixAt(i, _fleetDummy.matrix);
      }
      if (fill) {
        if (businessView === 'power' && power.hasData) {
          const barH = 1.8 * Math.max(0.14, power.utilizationPct / 100);
          fill.setMatrixAt(i, setDummyMatrix(_fleetDummy, x, y - 0.92 + barH / 2, z, rotY, 0.66, barH, 0.74));
          fill.setColorAt(i, _fleetColor.set(power.color));
        } else if ((businessView === 'standard' || businessView === 'capacity') && !isEmpty && totalU > 0) {
          const barH = 1.74 * Math.max(0.05, Math.min(1, usedU / totalU));
          fill.setMatrixAt(i, setDummyMatrix(_fleetDummy, x + rx * 0.355 + fx * 0.494, y - 0.88 + barH / 2, z + rz * 0.355 + fz * 0.494, rotY, 0.052, barH, 0.024));
          fill.setColorAt(i, _fleetColor.set(businessView === 'capacity' ? capacityTierColor(usedU, totalU, themeMode) : selected ? palette.selectionRing : healthStateColor(health)));
        } else { fill.setMatrixAt(i, _fleetZeroMatrix); fill.setColorAt(i, _fleetColor.set(businessView === 'power' ? '#64748b' : '#000000')); }
      }
      const cOff = isPh ? footprint.depth / 2 + 0.016 : 0.496;
      strip.setMatrixAt(i, setDummyMatrix(_fleetDummy, x + fx * cOff, isPh ? y + footprint.height / 2 - 0.045 : y + 0.955, z + fz * cOff, rotY, sx * dS, 1, 1));
      strip.setColorAt(i, _fleetColor.set(resolveRackCrownColor(colorCtx)));
      if (plume) {
        if (businessView === 'thermal' && thermal.hasData && thermal.deltaT > 0.5) {
          const h = Math.min(2.0, 0.78 + (thermal.deltaT / 20) * 1.1);
          plume.setMatrixAt(i, setDummyMatrix(_fleetDummy, x - fx * 0.66, 0.25 + h / 2, z - fz * 0.66, rotY, 0.74, h, 0.42));
          plume.setColorAt(i, _fleetColor.set(thermal.color));
        } else { plume.setMatrixAt(i, _fleetZeroMatrix); plume.setColorAt(i, _fleetColor.set('#000000')); }
      }
    });
    for (const m of [shell, emptyDoor, stdDoor, coreDoor, srvDoor, rearDoor, frontCue, shadow, fill, strip, plume]) { if (m) { m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true; } }
  }, [placements, rackDeviceSlots, selectedRackId, hoveredRackId, businessView, themeMode, lodTier, rackMetricsById, palette, isLight]);
  useEffect(() => {
    const dev = syncedDeviceRef.current, led = syncedLedRef.current;
    if (!dev || !led || !syncedDeviceInstances.length) return;
    syncedDeviceInstances.forEach((inst, i) => {
      const rotY = inst.dir === -1 ? Math.PI : 0;
      dev.setMatrixAt(i, setDummyMatrix(_fleetDummy, inst.x, inst.y, inst.z, rotY, 0.66, inst.height, 0.032));
      dev.setColorAt(i, _fleetColor.set(inst.chassisColor));
      led.setMatrixAt(i, setDummyMatrix(_fleetDummy, inst.x - inst.dir * 0.27, inst.y, inst.z + inst.dir * 0.018, rotY, 0.022, Math.min(0.016, inst.height * 0.45), 0.006));
      led.setColorAt(i, _fleetColor.set(inst.ledColor));
    });
    for (const m of [dev, led]) { m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true; }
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
      {lodTier !== 'low' && <>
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
        <instancedMesh ref={shadowRef} raycast={NOOP_RAYCAST} args={[sharedGeos.shadowPlane, undefined, placements.length]}><meshBasicMaterial map={textures.contactShadow} transparent opacity={isLight ? 0.28 : 0.48} depthWrite={false} /></instancedMesh>
      </>}
      {lodTier === 'high' && <instancedMesh ref={rearDoorRef} name="RackRearDoor" raycast={NOOP_RAYCAST} args={[sharedGeos.door, undefined, placements.length]}><meshStandardMaterial map={textures.rearDoor.map} roughness={0.5} metalness={0.45} transparent={fadeDoors || isOptical} opacity={isPower ? 0.14 : fadeDoors ? 0.26 : isOptical ? 0.45 : 1} depthWrite={!fadeDoors} /></instancedMesh>}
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

const FacilityUnitWithCue: React.FC<{
  unit: DataCenterEquipmentPlacement; visible?: boolean; showLabel: boolean; analysisMode: RoomAnalysisMode;
  castShadow: boolean; onSelect?: (unit: DataCenterEquipmentPlacement) => void;
}> = ({ unit, visible, showLabel, analysisMode, castShadow, onSelect }) => (
  <group visible={visible}>
    <RoomFacilityGlbUnit item={unit} showLabel={showLabel} analysisMode={analysisMode} castShadow={castShadow} onSelect={onSelect} />
    {(unit.isPlaceholder || unit.entitySource === 'schematic') && <StaticBox position={unit.position} rotation={[0, unit.rotationY, 0]} size={[unit.width + 0.03, unit.height + 0.02, unit.depth + 0.03]} basic color="#94a3b8" wireframe transparent opacity={0.34} />}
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
}> = ({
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
  const [visibleLabels, setVisibleLabels] = useState<Map<string, number>>(() => new Map());
  const hoveredRackId = extHover !== undefined ? extHover : internalHover;
  const hasAnyThermalData = useMemo(() => placements.some(p => resolveHonestThermalVisual(p.rack, rackMetricsById?.[p.rack.id]).hasData), [placements, rackMetricsById]);
  const showFacilityLabels = effectiveLayers.cooling && placements.length <= Math.min(12, maxHtmlLabels);
  return (
    <group ref={roomRootRef} name="DataCenterHall3D">
      <SmartRoomLabelLayoutEngine placements={placements} odfUnits={room.odfUnits} showRacks={effectiveLayers.racks} showOdf={effectiveLayers.odf} selectedRackId={selectedRackId} hoveredRackId={hoveredRackId} selectedOdfId={selectedOdfId} hoveredOdfId={hoveredOdfId} businessView={businessView} rackMetricsById={rackMetricsById} maxLabels={maxHtmlLabels} onLayoutChange={setVisibleLabels} />
      <DataCenterFloor room={room} businessView={businessView} themeMode={themeMode} hasAnyThermalData={hasAnyThermalData} />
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
        {[...room.cracUnits, ...room.pdfCabinets, ...room.batteryUnits, ...room.upsUnits].map(unit => (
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
        <DataCenterRackFleet placements={placements} rackDeviceSlots={rackDeviceSlots} selectedRackId={selectedRackId} hoveredRackId={hoveredRackId} businessView={businessView} themeMode={themeMode} rackMetricsById={rackMetricsById} visibleLabels={visibleLabels} showLabels={effectiveLayers.racks} maxHtmlLabels={effectiveLayers.racks ? maxHtmlLabels : 0} castShadow={castShadow} zh={zh} onSelectRack={onSelectRack} onOpenRack={onOpenRack} onHoverRack={(id) => { setInternalHover(id); onHoverRack?.(id); }} />
      </group>
      {customModels && customModels.length > 0 && (
        <group name="ImportedGlbModels">{customModels.map(m => <primitive key={m.id} object={m.object} position={m.position} rotation={[0, m.rotationY, 0]} scale={m.scale} />)}</group>
      )}
    </group>
  );
};
