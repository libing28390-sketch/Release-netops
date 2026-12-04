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
  calculateRoomCameraPose,
  layoutScreenSpaceLabels,
  resolveCutawayWallState,
  resolveRackLodTier,
  RoomCameraPresetKey,
  SmartLabelCandidate,
} from './CameraController';
import {
  configureCrispCanvasTexture,
  getPerforatedColdTileTexture,
  getRackRearDoorTextures,
  getRaisedFloorPbrTextures,
  getSoftContactShadowTexture,
  getWallPanelTexture,
} from './roomTextures';
import {
  computeRackPowerMetrics,
  computeRackThermalMetrics,
  DataCenterEquipmentPlacement,
  DataCenterRoomModel,
  DataCenterTraySegment,
  DataCenterZoneModel,
  RackFleetPlacement,
} from './fleetLayout';

export { computeRackPowerMetrics, computeRackThermalMetrics };

export type RoomAnalysisMode = 'physical' | 'power' | 'thermal';
export type RoomBusinessView = 'standard' | 'capacity' | 'power' | 'thermal' | 'alert' | 'optical';
export type RoomThemeMode = 'light' | 'dark';
export type RoomCameraPreset = RoomCameraPresetKey;

export interface SchematicRackFootprint {
  width: number;
  height: number;
  depth: number;
}

export type RoomSceneRackPlacement = RackFleetPlacement & {
  schematicFootprint?: SchematicRackFootprint;
};

const DEFAULT_RACK_FOOTPRINT: SchematicRackFootprint = { width: 0.82, height: 2, depth: 0.96 };

export function resolveRackCabinetRenderTransform(placement: RoomSceneRackPlacement): {
  rotationY: number;
  scale: [number, number, number];
  footprint: SchematicRackFootprint;
} {
  const rotationY = typeof placement.rotationY === 'number' && Number.isFinite(placement.rotationY)
    ? placement.rotationY
    : (placement.facing === -1 ? Math.PI : 0);
  const footprint = placement.schematicFootprint ?? DEFAULT_RACK_FOOTPRINT;
  return {
    rotationY,
    scale: [
      footprint.width / DEFAULT_RACK_FOOTPRINT.width,
      footprint.height / DEFAULT_RACK_FOOTPRINT.height,
      footprint.depth / DEFAULT_RACK_FOOTPRINT.depth,
    ],
    footprint,
  };
}

export function resolveRackLabelTopOffset(placement: RoomSceneRackPlacement): number {
  return placement.rack.id.startsWith('__preview__:')
    ? (placement.schematicFootprint?.height ?? DEFAULT_RACK_FOOTPRINT.height) / 2 + 0.12
    : 1.12;
}

export interface InterRackLink {
  id: string;
  sourceRackId: string;
  targetRackId: string;
  linkCount: number;
  label: string;
  /** ROOM-015: physical CMDB/ODF optical fiber (solid) vs logical LLDP / schematic (dashed) */
  linkKind?: 'physical' | 'logical' | 'schematic';
  sourceOdfId?: string;
  targetOdfId?: string;
}

export interface RoomLayerVisibility {
  racks?: boolean;
  odf: boolean;
  trays: boolean;
  coldAisle?: boolean;
  containment?: boolean;
  cooling: boolean;
  fire?: boolean;
  fireMep?: boolean;
  walls?: boolean;
  architecture?: boolean;
  airflow: boolean;
}

export interface ResolvedRoomLayers {
  racks: boolean;
  odf: boolean;
  trays: boolean;
  coldAisle: boolean;
  cooling: boolean;
  fire: boolean;
  walls: boolean;
  airflow: boolean;
}

export const DEFAULT_ROOM_LAYERS: ResolvedRoomLayers = {
  racks: true,
  odf: true,
  trays: true,
  coldAisle: true,
  cooling: true,
  fire: true,
  walls: true,
  airflow: false,
};

export function resolveRoomLayers(layers?: Partial<RoomLayerVisibility>): ResolvedRoomLayers {
  if (!layers) return { ...DEFAULT_ROOM_LAYERS };
  return {
    racks: layers.racks ?? true,
    odf: layers.odf ?? true,
    trays: layers.trays ?? true,
    coldAisle: layers.coldAisle ?? layers.containment ?? true,
    cooling: layers.cooling ?? true,
    fire: layers.fire ?? layers.fireMep ?? true,
    walls: layers.walls ?? layers.architecture ?? true,
    airflow: layers.airflow ?? false,
  };
}

export function resolveCustomFacilityVisible(
  kind: DataCenterEquipmentPlacement['kind'],
  layers: ResolvedRoomLayers,
): boolean {
  if (kind === 'wall' || kind === 'column' || kind === 'door') return layers.walls;
  if (kind === 'fire') return layers.fire;
  if (kind === 'fiber_tray') return layers.trays;
  if (kind === 'odf') return layers.odf;
  if (kind === 'crac' || kind === 'pdf' || kind === 'pdu' || kind === 'ups' || kind === 'battery') {
    return layers.cooling;
  }
  return true;
}

export function resolveEffectiveBusinessView(
  businessView?: RoomBusinessView,
  analysisMode?: RoomAnalysisMode,
): RoomBusinessView {
  if (businessView) return businessView;
  if (analysisMode === 'power') return 'power';
  if (analysisMode === 'thermal') return 'thermal';
  return 'standard';
}

export interface RackSyncedDeviceSlot {
  id: string;
  name: string;
  u_position: number;
  u_height: number;
  role?: string;
  status?: string;
}

/** Optional honest metric hints supplied by roomMetrics.ts / parent workspace */
export interface RackVisualMetricHint {
  thermalSource?: 'realtime' | 'cmdb_calc' | 'model_estimate' | 'simulation' | 'no_data' | string;
  exhaustTempC?: number | null;
  healthStatus?: 'normal' | 'warning' | 'critical' | 'maintenance' | 'unknown';
  powerSource?: 'realtime' | 'cmdb_calc' | 'model_estimate' | 'simulation' | 'no_data' | string;
  powerWatts?: number | null;
  powerUtilPct?: number | null;
  isSimulation?: boolean;
}

export type RackMetricVisualInput = RackVisualMetricHint | RackMetricsSnapshot;

export function normalizeRackMetricHint(input?: RackMetricVisualInput): RackVisualMetricHint | undefined {
  if (!input) return undefined;
  if ('exhaustTempC' in input && typeof input.exhaustTempC === 'object' && input.exhaustTempC !== null) {
    const snap = input as RackMetricsSnapshot;
    const useMeasured = snap.measuredPowerW.source !== 'no_data' && snap.measuredPowerW.value !== null;
    return {
      thermalSource: snap.exhaustTempC.source,
      exhaustTempC: snap.exhaustTempC.value,
      healthStatus: snap.healthStatus.value ?? 'unknown',
      powerSource: useMeasured ? snap.measuredPowerW.source : snap.ratedPowerW.source,
      powerWatts: useMeasured ? snap.measuredPowerW.value : snap.ratedPowerW.value,
      powerUtilPct: snap.powerLoadPct.value,
      isSimulation: snap.isSimulation,
    };
  }
  return input as RackVisualMetricHint;
}

export const ROOM_THEME_PALETTES: Record<
  RoomThemeMode,
  {
    bg: string;
    fog: string;
    plinth: string;
    wallTint: string;
    columnColor: string;
    trussColor: string;
    glassColor: string;
    hemiSky: string;
    hemiGround: string;
    hemiIntensity: number;
    ambientColor: string;
    ambientIntensity: number;
    keyColor: string;
    keyIntensity: number;
    fillColor: string;
    fillIntensity: number;
    envIntensity: number;
    rackShellDefault: string;
    rackShellSelected: string;
    rackShellMuted: string;
    neutralUnknown: string;
    selectionRing: string;
  }
> = {
  light: {
    bg: '#f1f5f9',
    fog: '#f1f5f9',
    plinth: '#cbd5e1',
    wallTint: '#f8fafc',
    columnColor: '#94a3b8',
    trussColor: '#cbd5e1',
    glassColor: '#0284c7',
    hemiSky: '#ffffff',
    hemiGround: '#cbd5e1',
    hemiIntensity: 0.95,
    ambientColor: '#ffffff',
    ambientIntensity: 0.56,
    keyColor: '#fffdf9',
    keyIntensity: 1.28,
    fillColor: '#dbeafe',
    fillIntensity: 0.52,
    envIntensity: 0.42,
    rackShellDefault: '#334155',
    rackShellSelected: '#0284c7',
    rackShellMuted: '#94a3b8',
    neutralUnknown: '#64748b',
    selectionRing: '#0284c7',
  },
  dark: {
    bg: '#0b1220',
    fog: '#0b1220',
    plinth: '#0a0f18',
    wallTint: '#cbd5e1',
    columnColor: '#334155',
    trussColor: '#1e293b',
    glassColor: '#38bdf8',
    hemiSky: '#dbeafe',
    hemiGround: '#1e293b',
    hemiIntensity: 0.8,
    ambientColor: '#dbeafe',
    ambientIntensity: 0.46,
    keyColor: '#f8fafc',
    keyIntensity: 1.32,
    fillColor: '#93c5fd',
    fillIntensity: 0.58,
    envIntensity: 0.78,
    rackShellDefault: '#1e293b',
    rackShellSelected: '#2e5a88',
    rackShellMuted: '#334155',
    neutralUnknown: '#64748b',
    selectionRing: '#22d3ee',
  },
};

const NOOP_RAYCAST: THREE.Object3D['raycast'] = () => {};

// ---------------------------------------------------------------------------
// Honest Business-View Metric Helpers (ROOM-013: Zero Fake Green / Zero Fake Heat)
// ---------------------------------------------------------------------------
export type HonestHealthState = 'normal' | 'warning' | 'critical' | 'maintenance' | 'unknown';

export function deriveHonestRackHealth(
  rack: RackSummary,
  hintInput?: RackMetricVisualInput,
): HonestHealthState {
  const hint = normalizeRackMetricHint(hintInput);
  if (hint?.healthStatus) return hint.healthStatus;
  const lifecycle = String(rack.status || '').toLowerCase();
  if (lifecycle === 'maintenance') return 'maintenance';
  if (
    rack.data_quality_status === 'invalid'
    || rack.health_status === 'offline'
    || (rack.offline_device_count || 0) > 0
  ) {
    return 'critical';
  }
  if (rack.health_status === 'partial' || (rack.invalid_device_count || 0) > 0) {
    return 'warning';
  }
  if (
    rack.health_status === 'healthy'
    && ((rack.monitored_device_count || 0) > 0 || (rack.healthy_device_count || 0) > 0)
  ) {
    return 'normal';
  }
  return 'unknown';
}

export function healthStateColor(state: HonestHealthState): string {
  switch (state) {
    case 'critical':
      return '#ef4444';
    case 'warning':
      return '#f59e0b';
    case 'maintenance':
      return '#3b82f6';
    case 'normal':
      return '#10b981';
    case 'unknown':
    default:
      return '#64748b';
  }
}

export function capacityTierColor(usedU: number, totalU: number, themeMode: RoomThemeMode): string {
  if (!Number.isFinite(totalU) || totalU <= 0) return '#64748b';
  const pct = Math.max(0, Math.min(100, (usedU / totalU) * 100));
  if (usedU <= 0) return themeMode === 'light' ? '#94a3b8' : '#475569';
  if (pct >= 85) return '#ef4444';
  if (pct >= 60) return '#f59e0b';
  return '#0ea5e9';
}

export function resolveHonestThermalVisual(
  rack: RackSummary,
  hintInput?: RackMetricVisualInput,
): {
  hasData: boolean;
  isEstimated: boolean;
  exhaustC: number | null;
  deltaT: number;
  color: string;
} {
  const hint = normalizeRackMetricHint(hintInput);
  if (hint?.thermalSource === 'no_data') {
    return { hasData: false, isEstimated: false, exhaustC: null, deltaT: 0, color: '#64748b' };
  }
  if (
    hint
    && typeof hint.exhaustTempC === 'number'
    && Number.isFinite(hint.exhaustTempC)
    && hint.thermalSource
    && hint.thermalSource !== 'no_data'
  ) {
    const temp = hint.exhaustTempC;
    const isEstimated = hint.thermalSource === 'model_estimate' || hint.thermalSource === 'simulation';
    const color =
      temp >= 42 ? '#ef4444'
        : temp >= 34 ? '#f97316'
        : temp >= 27 ? '#f59e0b'
        : temp >= 21 ? '#06b6d4'
        : '#3b82f6';
    return {
      hasData: true,
      isEstimated,
      exhaustC: Number(temp.toFixed(1)),
      deltaT: Math.max(0, temp - 19.5),
      color,
    };
  }

  const watts = Math.max(0, Number(rack.power_used_watts) || 0);
  if (watts <= 0) {
    // No sensor AND no rated power load -> honest no_data (NEVER fabricate thermal heatmap!)
    return { hasData: false, isEstimated: false, exhaustC: null, deltaT: 0, color: '#64748b' };
  }
  const est = computeRackThermalMetrics(rack);
  return {
    hasData: true,
    isEstimated: true,
    exhaustC: est.exhaustC,
    deltaT: est.deltaT,
    color: est.color,
  };
}

export function resolveHonestPowerVisual(
  rack: RackSummary,
  hintInput?: RackMetricVisualInput,
): {
  hasData: boolean;
  watts: number;
  kw: number;
  utilizationPct: number;
  color: string;
} {
  const hint = normalizeRackMetricHint(hintInput);
  if (hint?.powerSource === 'no_data') {
    return { hasData: false, watts: 0, kw: 0, utilizationPct: 0, color: '#64748b' };
  }
  const base = computeRackPowerMetrics(rack);
  const watts = hint && typeof hint.powerWatts === 'number' && Number.isFinite(hint.powerWatts)
    ? Math.max(0, hint.powerWatts)
    : base.watts;
  if (watts <= 0) {
    return { hasData: false, watts: 0, kw: 0, utilizationPct: 0, color: '#64748b' };
  }
  const utilizationPct = hint && typeof hint.powerUtilPct === 'number' && Number.isFinite(hint.powerUtilPct)
    ? Math.max(0, Math.min(100, Math.round(hint.powerUtilPct)))
    : base.utilizationPct;
  const color =
    utilizationPct >= 80 ? '#ef4444'
      : utilizationPct >= 60 ? '#f59e0b'
      : utilizationPct >= 35 ? '#10b981'
      : '#38bdf8';
  return {
    hasData: true,
    watts,
    kw: Number((watts / 1000).toFixed(2)),
    utilizationPct,
    color,
  };
}

// ---------------------------------------------------------------------------
// Procedural Facade & Stencil Textures (cached once, crisp mipmaps + sRGB)
// ---------------------------------------------------------------------------
let emptyRackFacadeCache: THREE.CanvasTexture | null = null;
let standardRackFacadeCache: THREE.CanvasTexture | null = null;
let chassisCoreFacadeCache: THREE.CanvasTexture | null = null;
let serverRackFacadeCache: THREE.CanvasTexture | null = null;
const hmiTexCache = new Map<string, THREE.CanvasTexture>();
const zoneFloorTexCache = new Map<string, THREE.CanvasTexture>();

function getEmptyRackFacadeTexture(): THREE.CanvasTexture {
  if (emptyRackFacadeCache) return emptyRackFacadeCache;
  const canvas = document.createElement('canvas');
  canvas.width = 256;
  canvas.height = 512;
  const ctx = canvas.getContext('2d')!;

  ctx.fillStyle = '#0e1623';
  ctx.fillRect(0, 0, 256, 512);

  ctx.fillStyle = '#253244';
  ctx.fillRect(0, 0, 18, 512);
  ctx.fillRect(238, 0, 18, 512);

  for (let u = 0; u < 42; u++) {
    const y = 14 + (u * 484) / 42;
    ctx.fillStyle = '#64748b';
    ctx.fillRect(6, y, 5, 3);
    ctx.fillRect(245, y, 5, 3);
    ctx.fillStyle = 'rgba(148, 163, 184, 0.08)';
    ctx.fillRect(20, y + 4, 216, 1.5);
  }

  ctx.strokeStyle = '#475569';
  ctx.lineWidth = 6;
  ctx.strokeRect(3, 3, 250, 506);

  emptyRackFacadeCache = configureCrispCanvasTexture(new THREE.CanvasTexture(canvas), { anisotropy: 8 });
  return emptyRackFacadeCache;
}

function getStandardNetworkFacadeTexture(): THREE.CanvasTexture {
  if (standardRackFacadeCache) return standardRackFacadeCache;
  const canvas = document.createElement('canvas');
  canvas.width = 256;
  canvas.height = 512;
  const ctx = canvas.getContext('2d')!;

  ctx.fillStyle = '#0f1726';
  ctx.fillRect(0, 0, 256, 512);
  ctx.fillStyle = '#243245';
  ctx.fillRect(0, 0, 16, 512);
  ctx.fillRect(240, 0, 16, 512);

  ctx.fillStyle = '#64748b';
  for (let y = 14; y < 500; y += 11) {
    ctx.fillRect(5, y, 5, 3);
    ctx.fillRect(246, y, 5, 3);
  }

  for (let y = 20; y < 290; y += 14) {
    ctx.fillStyle = '#162030';
    ctx.fillRect(20, y, 216, 10);
    ctx.fillStyle = 'rgba(148,163,184,0.16)';
    for (let x = 26; x < 230; x += 12) {
      ctx.fillRect(x, y + 3, 6, 4);
    }
  }

  for (let idx = 0; idx < 7; idx++) {
    const y = 300 + idx * 20;
    const isSilver = idx < 5;
    ctx.fillStyle = isSilver ? '#cbd5e1' : '#1f2937';
    ctx.fillRect(20, y, 216, 16);
    ctx.strokeStyle = '#0f172a';
    ctx.lineWidth = 1;
    ctx.strokeRect(20, y, 216, 16);
    ctx.fillStyle = '#10b981';
    ctx.fillRect(26, y + 5, 5, 4);
    ctx.fillStyle = '#0b1120';
    for (let p = 0; p < 14; p++) {
      ctx.fillRect(44 + p * 10, y + 4, 7, 8);
    }
    ctx.fillStyle = idx % 2 === 0 ? '#f59e0b' : '#0ea5e9';
    ctx.fillRect(194, y + 4, 10, 8);
  }

  ctx.fillStyle = '#1e293b';
  ctx.fillRect(20, 444, 216, 38);
  ctx.fillStyle = '#38bdf8';
  ctx.fillRect(28, 456, 34, 14);
  ctx.fillStyle = '#0f172a';
  for (let p = 0; p < 10; p++) {
    ctx.fillRect(74 + p * 14, 452, 10, 20);
  }

  ctx.strokeStyle = '#475569';
  ctx.lineWidth = 6;
  ctx.strokeRect(3, 3, 250, 506);

  standardRackFacadeCache = configureCrispCanvasTexture(new THREE.CanvasTexture(canvas), { anisotropy: 8 });
  return standardRackFacadeCache;
}

function getChassisCoreFacadeTexture(): THREE.CanvasTexture {
  if (chassisCoreFacadeCache) return chassisCoreFacadeCache;
  const canvas = document.createElement('canvas');
  canvas.width = 256;
  canvas.height = 512;
  const ctx = canvas.getContext('2d')!;

  ctx.fillStyle = '#101826';
  ctx.fillRect(0, 0, 256, 512);

  ctx.fillStyle = '#1e293b';
  ctx.fillRect(14, 14, 228, 72);
  ctx.fillStyle = '#090e17';
  for (let x = 22; x < 234; x += 16) {
    ctx.fillRect(x, 22, 9, 56);
  }
  ctx.fillStyle = '#ef4444';
  ctx.fillRect(18, 90, 62, 5);
  ctx.fillStyle = '#cbd5e1';
  ctx.font = 'bold 14px monospace';
  ctx.fillText('CORE CHASSIS', 92, 97);

  ctx.fillStyle = '#d1d8e0';
  ctx.fillRect(18, 106, 220, 152);
  ctx.strokeStyle = '#334155';
  ctx.lineWidth = 2;
  for (let s = 0; s < 8; s++) {
    const sx = 22 + s * 27;
    ctx.fillStyle = s === 3 || s === 4 ? '#94a3b8' : '#e2e8f0';
    ctx.fillRect(sx, 110, 23, 144);
    ctx.strokeRect(sx, 110, 23, 144);
    ctx.fillStyle = '#10b981';
    ctx.fillRect(sx + 8, 116, 6, 4);
    ctx.fillStyle = '#0f172a';
    for (let py = 128; py < 240; py += 14) {
      ctx.fillRect(sx + 5, py, 13, 8);
    }
  }

  for (let row = 0; row < 6; row++) {
    const ry = 268 + row * 24;
    ctx.fillStyle = row % 2 === 0 ? '#cbd5e1' : '#b8c4d2';
    ctx.fillRect(18, ry, 220, 20);
    ctx.fillStyle = '#0f172a';
    for (let c = 0; c < 14; c++) {
      ctx.fillRect(34 + c * 13, ry + 5, 9, 10);
    }
    ctx.fillStyle = '#10b981';
    ctx.fillRect(22, ry + 7, 6, 5);
  }

  ctx.fillStyle = '#1f2937';
  ctx.fillRect(18, 418, 220, 76);
  for (let p = 0; p < 4; p++) {
    const px = 24 + p * 53;
    ctx.fillStyle = '#334155';
    ctx.fillRect(px, 424, 47, 64);
    ctx.fillStyle = '#10b981';
    ctx.fillRect(px + 6, 430, 8, 5);
    ctx.fillStyle = p < 2 ? '#dc2626' : '#2563eb';
    ctx.fillRect(px + 6, 476, 35, 5);
  }

  ctx.strokeStyle = '#475569';
  ctx.lineWidth = 6;
  ctx.strokeRect(3, 3, 250, 506);

  chassisCoreFacadeCache = configureCrispCanvasTexture(new THREE.CanvasTexture(canvas), { anisotropy: 8 });
  return chassisCoreFacadeCache;
}

function getServerRackFacadeTexture(): THREE.CanvasTexture {
  if (serverRackFacadeCache) return serverRackFacadeCache;
  const canvas = document.createElement('canvas');
  canvas.width = 256;
  canvas.height = 512;
  const ctx = canvas.getContext('2d')!;

  ctx.fillStyle = '#0f1726';
  ctx.fillRect(0, 0, 256, 512);

  for (let i = 0; i < 12; i++) {
    const y = 24 + i * 38;
    ctx.fillStyle = '#1f2b3d';
    ctx.fillRect(18, y, 220, 32);
    ctx.strokeStyle = '#475569';
    ctx.strokeRect(18, y, 220, 32);
    for (let d = 0; d < 8; d++) {
      ctx.fillStyle = '#0f172a';
      ctx.fillRect(26 + d * 24, y + 5, 20, 22);
      ctx.fillStyle = d % 3 === 0 ? '#10b981' : '#38bdf8';
      ctx.fillRect(28 + d * 24, y + 7, 3, 4);
    }
    ctx.fillStyle = '#10b981';
    ctx.fillRect(222, y + 12, 6, 6);
  }

  ctx.strokeStyle = '#475569';
  ctx.lineWidth = 6;
  ctx.strokeRect(3, 3, 250, 506);

  serverRackFacadeCache = configureCrispCanvasTexture(new THREE.CanvasTexture(canvas), { anisotropy: 8 });
  return serverRackFacadeCache;
}

function getEquipmentHmiTexture(
  kind: DataCenterEquipmentPlacement['kind'],
  title: string,
  metric: string,
): THREE.CanvasTexture {
  const key = `${kind}:${title}:${metric}`;
  if (hmiTexCache.has(key)) return hmiTexCache.get(key)!;
  const canvas = document.createElement('canvas');
  canvas.width = 320;
  canvas.height = 128;
  const ctx = canvas.getContext('2d')!;

  ctx.fillStyle = kind === 'odf' ? '#0b172a' : '#0b1320';
  ctx.fillRect(0, 0, 320, 128);
  const accent =
    kind === 'crac' ? '#0ea5e9'
      : kind === 'pdf' ? '#f59e0b'
      : kind === 'battery' ? '#fb923c'
      : kind === 'odf' ? '#eab308'
      : '#10b981';
  ctx.strokeStyle = accent;
  ctx.lineWidth = 5;
  ctx.strokeRect(4, 4, 312, 120);

  ctx.fillStyle = accent;
  ctx.font = 'bold 24px system-ui, sans-serif';
  ctx.textAlign = 'left';
  ctx.fillText(title, 18, 44);

  ctx.fillStyle = '#f8fafc';
  ctx.font = 'bold 24px monospace';
  ctx.fillText(metric, 18, 86);

  ctx.fillStyle = '#94a3b8';
  ctx.font = 'bold 14px system-ui, sans-serif';
  ctx.fillText(kind === 'odf' ? 'LC/UPC OPTICAL TRUNK' : 'FACILITY MODULE', 18, 114);

  const tex = configureCrispCanvasTexture(new THREE.CanvasTexture(canvas), { anisotropy: 8 });
  hmiTexCache.set(key, tex);
  return tex;
}

function getZoneFloorStencilTexture(
  label: string,
  sublabel: string,
  accentColor: string,
  themeMode: RoomThemeMode,
): THREE.CanvasTexture {
  const key = `${themeMode}:${label}:${sublabel}:${accentColor}`;
  if (zoneFloorTexCache.has(key)) return zoneFloorTexCache.get(key)!;
  const isLight = themeMode === 'light';
  const canvas = document.createElement('canvas');
  canvas.width = 512;
  canvas.height = 96;
  const ctx = canvas.getContext('2d')!;

  ctx.clearRect(0, 0, 512, 96);
  ctx.fillStyle = isLight ? 'rgba(255, 255, 255, 0.88)' : 'rgba(15, 23, 42, 0.84)';
  ctx.fillRect(8, 10, 496, 76);
  ctx.strokeStyle = accentColor;
  ctx.lineWidth = 4;
  ctx.strokeRect(8, 10, 496, 76);

  ctx.fillStyle = accentColor;
  ctx.fillRect(8, 10, 14, 76);

  ctx.fillStyle = isLight ? '#0f172a' : '#f8fafc';
  ctx.font = 'bold 34px system-ui, sans-serif';
  ctx.textAlign = 'left';
  ctx.fillText(label, 36, 50);

  ctx.fillStyle = isLight ? '#475569' : accentColor;
  ctx.font = 'bold 20px monospace';
  ctx.fillText(sublabel, 36, 76);

  const tex = configureCrispCanvasTexture(new THREE.CanvasTexture(canvas), { anisotropy: 8 });
  zoneFloorTexCache.set(key, tex);
  return tex;
}

// ---------------------------------------------------------------------------
// Studio IBL Environment + Complete Dual-Theme Lighting Rig (ROOM-009 & ROOM-018)
// ---------------------------------------------------------------------------
export const RoomStudioEnvironment: React.FC<{ themeMode?: RoomThemeMode }> = ({
  themeMode = 'light',
}) => {
  const { gl, scene } = useThree();
  useEffect(() => {
    const pmrem = new THREE.PMREMGenerator(gl);
    const env = new RoomEnvironment();
    const rt = pmrem.fromScene(env, 0.04);
    scene.environment = rt.texture;
    return () => {
      scene.environment = null;
      rt.dispose();
      env.dispose();
      pmrem.dispose();
    };
  }, [gl, scene]);

  useEffect(() => {
    if ('environmentIntensity' in scene) {
      (scene as THREE.Scene & { environmentIntensity: number }).environmentIntensity =
        ROOM_THEME_PALETTES[themeMode].envIntensity;
    }
  }, [scene, themeMode]);
  return null;
};

export const RoomLightingRig: React.FC<{
  themeMode?: RoomThemeMode;
  span?: number;
  shadows?: boolean;
  useIbl?: boolean;
}> = ({ themeMode = 'light', span = 16, shadows = false, useIbl = true }) => {
  const palette = ROOM_THEME_PALETTES[themeMode];
  const shadowExtent = Math.max(12, Math.min(48, span * 0.75));

  return (
    <>
      <color attach="background" args={[palette.bg]} />
      <fog attach="fog" args={[palette.fog, Math.max(40, span * 2.2), Math.max(110, span * 5.2)]} />
      {useIbl && <RoomStudioEnvironment themeMode={themeMode} />}
      <hemisphereLight
        args={[palette.hemiSky, palette.hemiGround, palette.hemiIntensity]}
      />
      <ambientLight intensity={palette.ambientIntensity} color={palette.ambientColor} />
      <directionalLight
        position={[14, 22, 16]}
        intensity={palette.keyIntensity}
        color={palette.keyColor}
        castShadow={shadows}
        shadow-mapSize-width={1024}
        shadow-mapSize-height={1024}
        shadow-camera-left={-shadowExtent}
        shadow-camera-right={shadowExtent}
        shadow-camera-top={shadowExtent}
        shadow-camera-bottom={-shadowExtent}
        shadow-bias={-0.0004}
      />
      <directionalLight
        position={[-14, 12, -10]}
        intensity={palette.fillIntensity}
        color={palette.fillColor}
      />
    </>
  );
};

// ---------------------------------------------------------------------------
// Smooth Oblique Cutaway Room Camera Controller (ROOM-005)
// ---------------------------------------------------------------------------
export const RoomCameraController: React.FC<{
  room: DataCenterRoomModel;
  preset: RoomCameraPreset;
  activeZoneId?: string | null;
  selectedOdfId?: string | null;
  presetNonce: number;
  selectedPlacement: RackFleetPlacement | null;
  controlsRef: React.RefObject<any>;
  lowFovMode?: boolean;
  viewportWidth?: number;
}> = ({
  room,
  preset = 'cutaway',
  activeZoneId,
  selectedOdfId,
  presetNonce,
  selectedPlacement,
  controlsRef,
  lowFovMode = false,
  viewportWidth,
}) => {
  const { camera, size } = useThree();
  const goalPos = useRef<THREE.Vector3 | null>(null);
  const goalTarget = useRef<THREE.Vector3 | null>(null);
  const animating = useRef(false);
  const userHasOrbitedRef = useRef(false);
  const lastPresetNonceRef = useRef<number>(-1);
  const lastFlownRackId = useRef<string | null>(selectedPlacement?.rack.id ?? null);

  // Cancel animation on manual drag and ensure autoRotate stays strictly OFF (ROOM-005)
  useEffect(() => {
    const ctrl = controlsRef.current;
    if (!ctrl) return;
    ctrl.autoRotate = false;
    const onStart = () => {
      animating.current = false;
      userHasOrbitedRef.current = true;
    };
    ctrl.addEventListener('start', onStart);
    return () => ctrl.removeEventListener('start', onStart);
  }, [controlsRef]);

  // Apply low-FOV / pseudo-orthographic toggle cleanly
  useEffect(() => {
    if (camera instanceof THREE.PerspectiveCamera) {
      const targetFov = lowFovMode ? 22 : 38;
      if (Math.abs(camera.fov - targetFov) > 0.1) {
        camera.fov = targetFov;
        camera.updateProjectionMatrix();
      }
    }
  }, [camera, lowFovMode]);

  useEffect(() => {
    const isExplicitPreset = lastPresetNonceRef.current !== presetNonce;
    if (isExplicitPreset) {
      lastPresetNonceRef.current = presetNonce;
      userHasOrbitedRef.current = false;
    } else if (userHasOrbitedRef.current) {
      // Container resized (e.g. right panel toggled) while user manually positioned camera:
      // preserve user's orbit angle instead of snapping back aggressively.
      return;
    }

    const aspect = Math.max(0.35, size.width / Math.max(1, size.height));
    const { centerX, centerZ } = room.bounds;

    if (preset === 'zone' && activeZoneId) {
      const zone = room.zones.find(z => z.id === activeZoneId);
      if (zone) {
        const zSpan = Math.max(3.6, Math.max(zone.bounds.width, zone.bounds.depth));
        if (zone.kind === 'odf') {
          goalPos.current = new THREE.Vector3(zone.bounds.centerX + 0.55, 1.55, zone.bounds.maxZ + 2.45);
          goalTarget.current = new THREE.Vector3(zone.bounds.centerX, 1.08, zone.bounds.centerZ);
        } else if (zone.kind === 'power_cooling') {
          const upsMidX = room.upsUnits.length
            ? room.upsUnits.reduce((s, u) => s + u.position[0], 0) / room.upsUnits.length
            : zone.bounds.centerX;
          goalPos.current = new THREE.Vector3(upsMidX + 0.45, 1.52, zone.bounds.maxZ + 2.95);
          goalTarget.current = new THREE.Vector3(upsMidX + 0.2, 1.06, zone.bounds.centerZ);
        } else {
          goalPos.current = new THREE.Vector3(
            zone.bounds.centerX + zSpan * 0.42,
            Math.min(7.5, Math.max(2.6, zSpan * 0.42)),
            zone.bounds.maxZ + Math.max(3.2, zSpan * 0.65),
          );
          goalTarget.current = new THREE.Vector3(zone.bounds.centerX, 1.05, zone.bounds.centerZ);
        }
        animating.current = true;
        return;
      }
    }

    if (preset === 'odf_inside' && room.odfUnits.length > 0) {
      const odf = (selectedOdfId && room.odfUnits.find(u => u.id === selectedOdfId)) || room.odfUnits[0];
      goalPos.current = new THREE.Vector3(odf.position[0] + 0.55, 1.42, odf.position[2] + 1.78);
      goalTarget.current = new THREE.Vector3(odf.position[0], 1.1, odf.position[2]);
    } else if (preset === 'aisle' && room.coldAisles.length > 0) {
      const firstAisle = room.coldAisles[0];
      goalPos.current = new THREE.Vector3(firstAisle.centerX - firstAisle.spanX / 2 - 2.2, 1.82, firstAisle.z + 0.35);
      goalTarget.current = new THREE.Vector3(firstAisle.centerX + 0.8, 1.15, firstAisle.z);
    } else if (preset === 'cooling') {
      const crac = room.cracUnits[0];
      const tx = crac ? crac.position[0] : centerX + 2.5;
      const tz = crac ? crac.position[2] : centerZ;
      goalPos.current = new THREE.Vector3(tx + 4.8, 3.4, tz + 5.6);
      goalTarget.current = new THREE.Vector3(centerX + 0.8, 1.2, centerZ);
    } else {
      const pose = calculateRoomCameraPose(room.bounds, preset, aspect, { lowFovMode });
      goalPos.current = new THREE.Vector3(...pose.position);
      goalTarget.current = new THREE.Vector3(...pose.target);
    }
    animating.current = true;
  }, [
    preset,
    activeZoneId,
    selectedOdfId,
    presetNonce,
    lowFovMode,
    size.width,
    size.height,
    viewportWidth,
    room.bounds.centerX,
    room.bounds.centerZ,
    room.bounds.width,
    room.bounds.depth,
    room.bounds.maxX,
    room.bounds.ceilingY,
  ]);

  useEffect(() => {
    const nextId = selectedPlacement?.rack.id ?? null;
    if (!nextId || nextId === lastFlownRackId.current) return;
    lastFlownRackId.current = nextId;
    const [rx, ry, rz] = selectedPlacement!.position;
    const dir = selectedPlacement!.facing ?? 1;
    goalPos.current = new THREE.Vector3(rx + 2.4, ry + 1.85, rz + dir * 3.9);
    goalTarget.current = new THREE.Vector3(rx, ry + 0.1, rz);
    animating.current = true;
  }, [selectedPlacement?.rack.id]);

  useFrame((_, delta) => {
    const ctrl = controlsRef.current;
    if (ctrl && ctrl.autoRotate) {
      ctrl.autoRotate = false;
    }
    if (!animating.current || !goalPos.current || !goalTarget.current) return;
    const step = 1 - Math.exp(-6.2 * Math.min(delta, 0.05));
    camera.position.lerp(goalPos.current, step);
    if (ctrl) {
      ctrl.target.lerp(goalTarget.current, step);
      ctrl.update();
    }
    if (
      camera.position.distanceTo(goalPos.current) < 0.03
      && (!ctrl || ctrl.target.distanceTo(goalTarget.current) < 0.03)
    ) {
      camera.position.copy(goalPos.current);
      if (ctrl) {
        ctrl.target.copy(goalTarget.current);
        ctrl.update();
      }
      animating.current = false;
    }
  });

  return null;
};

// ---------------------------------------------------------------------------
// 1. Anti-Aliased Raised Floor + Cold-Aisle Grilles (Light & Dark Themes)
// ---------------------------------------------------------------------------
const DataCenterFloor: React.FC<{
  room: DataCenterRoomModel;
  businessView: RoomBusinessView;
  themeMode: RoomThemeMode;
  hasAnyThermalData: boolean;
}> = ({ room, businessView, themeMode, hasAnyThermalData }) => {
  const { width, depth, centerX, centerZ } = room.bounds;
  const palette = ROOM_THEME_PALETTES[themeMode];

  const { floorMap, floorRoughness } = useMemo(() => {
    const base = getRaisedFloorPbrTextures(themeMode);
    const repeatX = Math.max(4, Math.round(width / 1.2));
    const repeatZ = Math.max(4, Math.round(depth / 1.2));

    const map = base.map.clone();
    map.repeat.set(repeatX, repeatZ);
    map.needsUpdate = true;

    const roughnessMap = base.roughnessMap.clone();
    roughnessMap.repeat.set(repeatX, repeatZ);
    roughnessMap.needsUpdate = true;

    return { floorMap: map, floorRoughness: roughnessMap };
  }, [width, depth, themeMode]);

  const perfTex = useMemo(() => getPerforatedColdTileTexture(themeMode), [themeMode]);

  useEffect(() => () => {
    floorMap.dispose();
    floorRoughness.dispose();
  }, [floorMap, floorRoughness]);

  const isThermalGlow = businessView === 'thermal' && hasAnyThermalData;
  const isPower = businessView === 'power';
  const isLight = themeMode === 'light';

  return (
    <group>
      {/* Main 600x600mm anti-static raised floor */}
      <mesh position={[centerX, 0, centerZ]} rotation={[-Math.PI / 2, 0, 0]} receiveShadow>
        <planeGeometry args={[width, depth]} />
        <meshStandardMaterial
          map={floorMap}
          roughnessMap={floorRoughness}
          color={isPower && !isLight ? '#94a3b8' : '#ffffff'}
          roughness={isLight ? 0.78 : 0.56}
          metalness={isLight ? 0.08 : 0.22}
        />
      </mesh>

      {/* Outer perimeter floor plinth lip */}
      <mesh position={[centerX, -0.06, centerZ]} raycast={NOOP_RAYCAST}>
        <boxGeometry args={[width + 0.28, 0.12, depth + 0.28]} />
        <meshStandardMaterial
          color={palette.plinth}
          roughness={0.65}
          metalness={isLight ? 0.12 : 0.35}
        />
      </mesh>

      {/* Cold-aisle perforated air supply floor tiles */}
      {room.coldAisles.map(aisle => {
        const stripW = aisle.spanX;
        return (
          <group key={`cold-floor-${aisle.id}`} position={[aisle.centerX, 0.008, aisle.z]}>
            <mesh rotation={[-Math.PI / 2, 0, 0]} raycast={NOOP_RAYCAST}>
              <planeGeometry args={[stripW, aisle.width - 0.08]} />
              <meshStandardMaterial
                map={perfTex}
                roughness={isLight ? 0.58 : 0.42}
                metalness={isLight ? 0.22 : 0.48}
                emissive={isThermalGlow ? '#0ea5e9' : '#0284c7'}
                emissiveIntensity={isThermalGlow ? 0.45 : isLight ? 0.04 : 0.16}
              />
            </mesh>
            {/* Subtle cold-aisle floor guide borders */}
            <mesh position={[0, 0.004, aisle.width / 2 - 0.02]} rotation={[-Math.PI / 2, 0, 0]} raycast={NOOP_RAYCAST}>
              <planeGeometry args={[stripW + 0.08, 0.032]} />
              <meshBasicMaterial
                color={isThermalGlow ? '#0ea5e9' : isLight ? '#38bdf8' : '#0284c7'}
                transparent
                opacity={isLight ? 0.65 : 0.85}
                toneMapped={isLight}
              />
            </mesh>
            <mesh position={[0, 0.004, -aisle.width / 2 + 0.02]} rotation={[-Math.PI / 2, 0, 0]} raycast={NOOP_RAYCAST}>
              <planeGeometry args={[stripW + 0.08, 0.032]} />
              <meshBasicMaterial
                color={isThermalGlow ? '#0ea5e9' : isLight ? '#38bdf8' : '#0284c7'}
                transparent
                opacity={isLight ? 0.65 : 0.85}
                toneMapped={isLight}
              />
            </mesh>
          </group>
        );
      })}
    </group>
  );
};

// ---------------------------------------------------------------------------
// 1b. Functional Zone Floor Demarcation & Stencil Signage
// ---------------------------------------------------------------------------
const DataCenterZonesLayer: React.FC<{
  zones: DataCenterZoneModel[];
  activeZoneId?: string | null;
  themeMode: RoomThemeMode;
  zh: boolean;
}> = ({ zones, activeZoneId, themeMode, zh }) => (
  <group>
    {zones.map(zone => {
      const { centerX, centerZ, width, depth, maxZ } = zone.bounds;
      const isFocused = activeZoneId === zone.id;
      const label = zh ? zone.labelZh : zone.labelEn;
      const sub = `${zone.labelEn.toUpperCase()} · ${zone.rackCount}${zh ? '柜/架' : ' UNITS'}`;
      const stencilTex = getZoneFloorStencilTexture(label, sub, zone.accentColor, themeMode);
      const borderT = isFocused ? 0.05 : 0.028;
      const stencilW = Math.min(2.2, Math.max(1.25, width * 0.52));

      return (
        <group key={zone.id}>
          <mesh position={[centerX, 0.004, centerZ]} rotation={[-Math.PI / 2, 0, 0]} raycast={NOOP_RAYCAST}>
            <planeGeometry args={[width, depth]} />
            <meshBasicMaterial
              color={zone.accentColor}
              transparent
              opacity={isFocused ? 0.12 : themeMode === 'light' ? 0.045 : 0.055}
              depthWrite={false}
            />
          </mesh>

          <mesh position={[centerX, 0.011, zone.bounds.minZ]} rotation={[-Math.PI / 2, 0, 0]} raycast={NOOP_RAYCAST}>
            <planeGeometry args={[width, borderT]} />
            <meshBasicMaterial color={zone.accentColor} transparent opacity={isFocused ? 0.9 : 0.48} />
          </mesh>
          <mesh position={[centerX, 0.011, maxZ]} rotation={[-Math.PI / 2, 0, 0]} raycast={NOOP_RAYCAST}>
            <planeGeometry args={[width, borderT]} />
            <meshBasicMaterial color={zone.accentColor} transparent opacity={isFocused ? 0.9 : 0.48} />
          </mesh>
          <mesh position={[zone.bounds.minX, 0.011, centerZ]} rotation={[-Math.PI / 2, 0, 0]} raycast={NOOP_RAYCAST}>
            <planeGeometry args={[borderT, depth]} />
            <meshBasicMaterial color={zone.accentColor} transparent opacity={isFocused ? 0.9 : 0.48} />
          </mesh>
          <mesh position={[zone.bounds.maxX, 0.011, centerZ]} rotation={[-Math.PI / 2, 0, 0]} raycast={NOOP_RAYCAST}>
            <planeGeometry args={[borderT, depth]} />
            <meshBasicMaterial color={zone.accentColor} transparent opacity={isFocused ? 0.9 : 0.48} />
          </mesh>

          <mesh position={[centerX, 0.014, maxZ + 0.24]} rotation={[-Math.PI / 2, 0, 0]} raycast={NOOP_RAYCAST}>
            <planeGeometry args={[stencilW, stencilW * (96 / 512)]} />
            <meshBasicMaterial map={stencilTex} transparent depthWrite={false} />
          </mesh>
        </group>
      );
    })}
  </group>
);

// ---------------------------------------------------------------------------
// 2. Dynamic Cutaway Architectural Hall Shell (ROOM-005 & ROOM-008 & ROOM-018)
//    - Near-side walls & roof dynamically cut away in cutaway/top/overview modes
//    - ALL wall/column/truss meshes use NOOP_RAYCAST so clicks always reach racks
// ---------------------------------------------------------------------------
const DataCenterArchitecture: React.FC<{
  room: DataCenterRoomModel;
  cameraPreset: RoomCameraPreset;
  themeMode: RoomThemeMode;
}> = ({ room, cameraPreset, themeMode }) => {
  const { minX, maxX, minZ, maxZ, width, depth, centerX, centerZ, ceilingY } = room.bounds;
  const palette = ROOM_THEME_PALETTES[themeMode];
  const isLight = themeMode === 'light';

  const backWallRef = useRef<THREE.Group>(null);
  const leftWallRef = useRef<THREE.Group>(null);
  const frontWallRef = useRef<THREE.Group>(null);
  const rightWallRef = useRef<THREE.Group>(null);
  const ceilingRef = useRef<THREE.Group>(null);

  const wallTexX = useMemo(() => {
    const tex = getWallPanelTexture(themeMode).clone();
    tex.repeat.set(Math.max(2, Math.round(width / 2.4)), 1);
    tex.needsUpdate = true;
    return tex;
  }, [width, themeMode]);

  const wallTexZ = useMemo(() => {
    const tex = getWallPanelTexture(themeMode).clone();
    tex.repeat.set(Math.max(2, Math.round(depth / 2.4)), 1);
    tex.needsUpdate = true;
    return tex;
  }, [depth, themeMode]);

  useEffect(() => () => {
    wallTexX.dispose();
    wallTexZ.dispose();
  }, [wallTexX, wallTexZ]);

  const columnXs = useMemo(() => {
    const count = Math.min(14, Math.max(3, Math.round(width / 4.5) + 1));
    return Array.from({ length: count }, (_, i) => minX + (i / (count - 1)) * width);
  }, [minX, width]);

  const columnZs = useMemo(() => {
    const count = Math.min(14, Math.max(3, Math.round(depth / 4.5) + 1));
    return Array.from({ length: count }, (_, i) => minZ + (i / (count - 1)) * depth);
  }, [minZ, depth]);

  useFrame(({ camera }) => {
    const state = resolveCutawayWallState(
      cameraPreset,
      [camera.position.x, camera.position.y, camera.position.z],
      [centerX, 1, centerZ],
    );
    if (backWallRef.current) backWallRef.current.visible = state.showBackWall;
    if (leftWallRef.current) leftWallRef.current.visible = state.showLeftWall;
    if (frontWallRef.current) frontWallRef.current.visible = state.showFrontWall;
    if (rightWallRef.current) rightWallRef.current.visible = state.showRightWall;
    if (ceilingRef.current) ceilingRef.current.visible = state.showCeiling;
  });

  const initialCutaway = resolveCutawayWallState(cameraPreset, undefined, [centerX, 1, centerZ]);

  return (
    <group>
      {/* Low 0.14m perimeter architectural curb (stays visible as spatial boundary even when tall walls cut away) */}
      <mesh position={[centerX, 0.07, minZ - 0.07]} raycast={NOOP_RAYCAST}>
        <boxGeometry args={[width + 0.18, 0.14, 0.12]} />
        <meshStandardMaterial color={palette.columnColor} roughness={0.55} metalness={0.25} />
      </mesh>
      <mesh position={[centerX, 0.07, maxZ + 0.07]} raycast={NOOP_RAYCAST}>
        <boxGeometry args={[width + 0.18, 0.14, 0.12]} />
        <meshStandardMaterial color={palette.columnColor} roughness={0.55} metalness={0.25} />
      </mesh>
      <mesh position={[minX - 0.07, 0.07, centerZ]} raycast={NOOP_RAYCAST}>
        <boxGeometry args={[0.12, 0.14, depth + 0.18]} />
        <meshStandardMaterial color={palette.columnColor} roughness={0.55} metalness={0.25} />
      </mesh>
      <mesh position={[maxX + 0.07, 0.07, centerZ]} raycast={NOOP_RAYCAST}>
        <boxGeometry args={[0.12, 0.14, depth + 0.18]} />
        <meshStandardMaterial color={palette.columnColor} roughness={0.55} metalness={0.25} />
      </mesh>

      {/* Back wall (-Z) */}
      <group ref={backWallRef} visible={initialCutaway.showBackWall}>
        <mesh position={[centerX, ceilingY / 2, minZ - 0.08]} raycast={NOOP_RAYCAST}>
          <boxGeometry args={[width + 0.2, ceilingY, 0.14]} />
          <meshStandardMaterial
            map={wallTexX}
            color={palette.wallTint}
            roughness={isLight ? 0.7 : 0.55}
            metalness={isLight ? 0.12 : 0.35}
          />
        </mesh>
        {columnXs.map((cx, i) => (
          <mesh key={`col-b-${i}`} position={[cx, ceilingY / 2, minZ + 0.04]} raycast={NOOP_RAYCAST}>
            <boxGeometry args={[0.22, ceilingY, 0.22]} />
            <meshStandardMaterial color={palette.columnColor} roughness={0.45} metalness={isLight ? 0.28 : 0.65} />
          </mesh>
        ))}
      </group>

      {/* Left wall (-X) */}
      <group ref={leftWallRef} visible={initialCutaway.showLeftWall}>
        <mesh position={[minX - 0.08, ceilingY / 2, centerZ]} raycast={NOOP_RAYCAST}>
          <boxGeometry args={[0.14, ceilingY, depth + 0.2]} />
          <meshStandardMaterial
            map={wallTexZ}
            color={palette.wallTint}
            roughness={isLight ? 0.7 : 0.55}
            metalness={isLight ? 0.12 : 0.35}
          />
        </mesh>
        <mesh position={[minX + 0.01, 2.35, centerZ]} raycast={NOOP_RAYCAST}>
          <boxGeometry args={[0.04, 1.15, depth * 0.7]} />
          <meshStandardMaterial
            color={palette.glassColor}
            transparent
            opacity={isLight ? 0.1 : 0.14}
            roughness={0.14}
            metalness={0.2}
          />
        </mesh>
        {columnZs.map((cz, i) => (
          <mesh key={`col-l-${i}`} position={[minX + 0.04, ceilingY / 2, cz]} raycast={NOOP_RAYCAST}>
            <boxGeometry args={[0.22, ceilingY, 0.22]} />
            <meshStandardMaterial color={palette.columnColor} roughness={0.45} metalness={isLight ? 0.28 : 0.65} />
          </mesh>
        ))}
      </group>

      {/* Front wall (+Z, shown ONLY when user orbits behind the hall) */}
      <group ref={frontWallRef} visible={initialCutaway.showFrontWall}>
        <mesh position={[centerX, ceilingY / 2, maxZ + 0.08]} raycast={NOOP_RAYCAST}>
          <boxGeometry args={[width + 0.2, ceilingY, 0.14]} />
          <meshStandardMaterial
            map={wallTexX}
            color={palette.wallTint}
            roughness={isLight ? 0.7 : 0.55}
            metalness={isLight ? 0.12 : 0.35}
          />
        </mesh>
      </group>

      {/* Right wall (+X, shown ONLY when user orbits to the -X side) */}
      <group ref={rightWallRef} visible={initialCutaway.showRightWall}>
        <mesh position={[maxX + 0.08, ceilingY / 2, centerZ]} raycast={NOOP_RAYCAST}>
          <boxGeometry args={[0.14, ceilingY, depth + 0.2]} />
          <meshStandardMaterial
            map={wallTexZ}
            color={palette.wallTint}
            roughness={isLight ? 0.7 : 0.55}
            metalness={isLight ? 0.12 : 0.35}
          />
        </mesh>
      </group>

      {/* Overhead steel ceiling trusses (hidden in cutaway/top/overview so zero occlusion!) */}
      <group ref={ceilingRef} visible={initialCutaway.showCeiling}>
        {columnXs.slice(0, -1).map((cx, i) => {
          const nextX = columnXs[i + 1];
          const midX = (cx + nextX) / 2;
          return (
            <group key={`truss-${i}`} position={[midX, ceilingY - 0.12, centerZ]}>
              <mesh raycast={NOOP_RAYCAST}>
                <boxGeometry args={[0.12, 0.14, depth]} />
                <meshStandardMaterial color={palette.trussColor} roughness={0.45} metalness={0.5} />
              </mesh>
              <mesh position={[0, -0.09, 0]} raycast={NOOP_RAYCAST}>
                <boxGeometry args={[0.16, 0.03, depth * 0.76]} />
                <meshBasicMaterial color="#e0f2fe" />
              </mesh>
            </group>
          );
        })}
      </group>
    </group>
  );
};

// ---------------------------------------------------------------------------
// 3. Cold-Aisle Containment Canopy & Glass End-Doors (Non-Raycasting!)
// ---------------------------------------------------------------------------
const ColdAisleContainment: React.FC<{
  room: DataCenterRoomModel;
  themeMode: RoomThemeMode;
}> = ({ room, themeMode }) => {
  const isLight = themeMode === 'light';
  return (
    <group>
      {room.coldAisles.map(aisle => {
        const canopyW = aisle.spanX;
        const aisleZ = aisle.z;
        const aisleW = aisle.width;
        const canopyY = 2.02;
        return (
          <group key={`contain-${aisle.id}`}>
            <mesh position={[aisle.centerX, canopyY, aisleZ]} raycast={NOOP_RAYCAST}>
              <boxGeometry args={[canopyW, 0.03, aisleW]} />
              <meshStandardMaterial
                color={isLight ? '#38bdf8' : '#7dd3fc'}
                transparent
                opacity={isLight ? 0.14 : 0.18}
                roughness={0.12}
                metalness={0.2}
                depthWrite={false}
              />
            </mesh>
            {[-aisleW / 2, aisleW / 2].map(dz => (
              <mesh key={dz} position={[aisle.centerX, canopyY, aisleZ + dz]} raycast={NOOP_RAYCAST}>
                <boxGeometry args={[canopyW + 0.06, 0.055, 0.055]} />
                <meshStandardMaterial color={isLight ? '#94a3b8' : '#64748b'} roughness={0.35} metalness={0.72} />
              </mesh>
            ))}
            <mesh position={[aisle.centerX, canopyY - 0.025, aisleZ]} raycast={NOOP_RAYCAST}>
              <boxGeometry args={[canopyW - 0.25, 0.02, 0.05]} />
              <meshBasicMaterial color={isLight ? '#e0f2fe' : '#bae6fd'} />
            </mesh>

            {[-1, 1].map(side => {
              const endX = aisle.centerX + side * (canopyW / 2);
              return (
                <group key={side} position={[endX, 0, aisleZ]}>
                  {[-aisleW / 2 + 0.04, aisleW / 2 - 0.04].map(dz => (
                    <mesh key={dz} position={[0, canopyY / 2, dz]} raycast={NOOP_RAYCAST}>
                      <boxGeometry args={[0.055, canopyY, 0.055]} />
                      <meshStandardMaterial color={isLight ? '#64748b' : '#334155'} roughness={0.35} metalness={0.72} />
                    </mesh>
                  ))}
                  <mesh position={[0, canopyY - 0.02, 0]} raycast={NOOP_RAYCAST}>
                    <boxGeometry args={[0.075, 0.14, aisleW]} />
                    <meshStandardMaterial color={isLight ? '#475569' : '#1e293b'} roughness={0.4} metalness={0.68} />
                  </mesh>
                  {[-0.34, 0.34].map(dz => (
                    <mesh key={dz} position={[0, 0.96, dz]} raycast={NOOP_RAYCAST}>
                      <boxGeometry args={[0.024, 1.9, 0.42]} />
                      <meshStandardMaterial
                        color="#38bdf8"
                        transparent
                        opacity={isLight ? 0.11 : 0.14}
                        roughness={0.1}
                        metalness={0.2}
                        depthWrite={false}
                      />
                    </mesh>
                  ))}
                </group>
              );
            })}

            <mesh position={[aisle.centerX, canopyY + 0.09, aisleZ + aisleW / 2 + 0.01]} raycast={NOOP_RAYCAST}>
              <planeGeometry args={[Math.min(1.6, canopyW * 0.65), 0.15]} />
              <meshBasicMaterial
                map={getEquipmentHmiTexture('crac', aisle.label, 'COLD AISLE 1.2m')}
                toneMapped={false}
              />
            </mesh>
          </group>
        );
      })}
    </group>
  );
};

// ---------------------------------------------------------------------------
// 4. Dual-Layer Overhead Cable Trays + Instanced Drops (Non-Raycasting!)
// ---------------------------------------------------------------------------
const TraySegmentMesh: React.FC<{
  segment: DataCenterTraySegment;
  businessView: RoomBusinessView;
}> = ({ segment, businessView }) => {
  const dx = segment.end[0] - segment.start[0];
  const dz = segment.end[2] - segment.start[2];
  const length = Math.max(0.2, Math.hypot(dx, dz));
  const midX = (segment.start[0] + segment.end[0]) / 2;
  const midY = (segment.start[1] + segment.end[1]) / 2;
  const midZ = (segment.start[2] + segment.end[2]) / 2;
  const angle = Math.atan2(dx, dz);
  const isFiber = segment.kind === 'fiber';
  const w = segment.width;
  const isPowerMode = businessView === 'power';
  const isOpticalMode = businessView === 'optical';

  return (
    <group position={[midX, midY, midZ]} rotation={[0, angle, 0]}>
      {isFiber ? (
        <>
          <mesh position={[0, -0.04, 0]} raycast={NOOP_RAYCAST}>
            <boxGeometry args={[w, 0.025, length]} />
            <meshStandardMaterial
              color="#eab308"
              emissive={isOpticalMode ? '#ca8a04' : '#000000'}
              emissiveIntensity={isOpticalMode ? 0.45 : 0}
              roughness={0.35}
              metalness={0.25}
              transparent={isPowerMode}
              opacity={isPowerMode ? 0.24 : 1}
            />
          </mesh>
          {[-w / 2, w / 2].map(sx => (
            <mesh key={sx} position={[sx, 0.01, 0]} raycast={NOOP_RAYCAST}>
              <boxGeometry args={[0.024, 0.11, length]} />
              <meshStandardMaterial
                color="#facc15"
                emissive={isOpticalMode ? '#eab308' : '#000000'}
                emissiveIntensity={isOpticalMode ? 0.35 : 0}
                roughness={0.32}
                metalness={0.28}
                transparent={isPowerMode}
                opacity={isPowerMode ? 0.24 : 1}
              />
            </mesh>
          ))}
          <mesh position={[-w * 0.18, -0.008, 0]} raycast={NOOP_RAYCAST}>
            <boxGeometry args={[0.055, 0.036, length - 0.08]} />
            <meshStandardMaterial
              color="#06b6d4"
              emissive="#0891b2"
              emissiveIntensity={isOpticalMode ? 0.75 : isPowerMode ? 0.05 : 0.25}
              roughness={0.35}
              transparent={isPowerMode}
              opacity={isPowerMode ? 0.24 : 1}
            />
          </mesh>
          <mesh position={[w * 0.16, -0.01, 0]} raycast={NOOP_RAYCAST}>
            <boxGeometry args={[0.048, 0.032, length - 0.08]} />
            <meshStandardMaterial
              color="#fde047"
              emissive="#ca8a04"
              emissiveIntensity={isOpticalMode ? 0.65 : isPowerMode ? 0.04 : 0.2}
              roughness={0.35}
              transparent={isPowerMode}
              opacity={isPowerMode ? 0.24 : 1}
            />
          </mesh>
        </>
      ) : (
        <>
          {[-w / 2, w / 2].map(sx => (
            <mesh key={sx} position={[sx, 0, 0]} raycast={NOOP_RAYCAST}>
              <boxGeometry args={[0.026, 0.08, length]} />
              <meshStandardMaterial
                color="#94a3b8"
                roughness={0.34}
                metalness={0.78}
                transparent={isOpticalMode}
                opacity={isOpticalMode ? 0.28 : 1}
              />
            </mesh>
          ))}
          <mesh position={[-w * 0.22, 0.006, 0]} raycast={NOOP_RAYCAST}>
            <boxGeometry args={[0.052, 0.044, length - 0.06]} />
            <meshStandardMaterial
              color="#ef4444"
              emissive={isPowerMode ? '#ef4444' : '#7f1d1d'}
              emissiveIntensity={isPowerMode ? 1.35 : 0.15}
              toneMapped={!isPowerMode}
              roughness={0.36}
              metalness={0.45}
              transparent={isOpticalMode}
              opacity={isOpticalMode ? 0.25 : 1}
            />
          </mesh>
          <mesh position={[w * 0.22, 0.006, 0]} raycast={NOOP_RAYCAST}>
            <boxGeometry args={[0.052, 0.044, length - 0.06]} />
            <meshStandardMaterial
              color="#3b82f6"
              emissive={isPowerMode ? '#3b82f6' : '#1e3a8a'}
              emissiveIntensity={isPowerMode ? 1.35 : 0.15}
              toneMapped={!isPowerMode}
              roughness={0.36}
              metalness={0.45}
              transparent={isOpticalMode}
              opacity={isOpticalMode ? 0.25 : 1}
            />
          </mesh>
        </>
      )}
    </group>
  );
};

interface InstancedTransform {
  x: number;
  y: number;
  z: number;
  rotY: number;
  sx: number;
  sy: number;
  sz: number;
}

const OverheadCableTrays: React.FC<{
  room: DataCenterRoomModel;
  placements: RackFleetPlacement[];
  businessView: RoomBusinessView;
}> = ({ room, placements, businessView }) => {
  const fiberDropRef = useRef<THREE.InstancedMesh>(null);
  const curvedBundleRef = useRef<THREE.InstancedMesh>(null);
  const powerDropRef = useRef<THREE.InstancedMesh>(null);
  const rungRef = useRef<THREE.InstancedMesh>(null);
  const hangerRef = useRef<THREE.InstancedMesh>(null);

  const curvedDropGeo = useMemo(() => {
    const curve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(0.0, 0.74, 0.0),
      new THREE.Vector3(0.06, 0.56, 0.06),
      new THREE.Vector3(0.04, 0.28, 0.03),
      new THREE.Vector3(0.0, 0.0, 0.0),
    ]);
    return new THREE.TubeGeometry(curve, 12, 0.022, 6, false);
  }, []);

  useEffect(() => () => curvedDropGeo.dispose(), [curvedDropGeo]);

  const { rungs, hangers } = useMemo(() => {
    const rungItems: InstancedTransform[] = [];
    const hangerItems: InstancedTransform[] = [];
    const ceilingY = room.bounds.ceilingY;

    room.trays.forEach(segment => {
      const dx = segment.end[0] - segment.start[0];
      const dz = segment.end[2] - segment.start[2];
      const length = Math.max(0.2, Math.hypot(dx, dz));
      const midX = (segment.start[0] + segment.end[0]) / 2;
      const midY = (segment.start[1] + segment.end[1]) / 2;
      const midZ = (segment.start[2] + segment.end[2]) / 2;
      const angle = Math.atan2(dx, dz);
      const sinA = Math.sin(angle);
      const cosA = Math.cos(angle);
      const w = segment.width;

      if (segment.kind !== 'fiber') {
        const rungCount = Math.min(36, Math.max(3, Math.floor(length / 0.48)));
        for (let i = 0; i < rungCount; i++) {
          const localZ = -length / 2 + ((i + 0.5) / rungCount) * length;
          rungItems.push({
            x: midX + localZ * sinA,
            y: midY - 0.028,
            z: midZ + localZ * cosA,
            rotY: angle,
            sx: w,
            sy: 0.016,
            sz: 0.025,
          });
        }
      }

      const hangerCount = Math.min(6, Math.max(2, Math.floor(length / 2.8) + 1));
      const rodH = Math.max(0.2, ceilingY - midY);
      for (let i = 0; i < hangerCount; i++) {
        const localZ = -length / 2 + (hangerCount === 1 ? 0.5 : i / (hangerCount - 1)) * length;
        for (const side of [-1, 1]) {
          const localX = side * (w / 2 + 0.01);
          hangerItems.push({
            x: midX + localX * cosA + localZ * sinA,
            y: midY + rodH / 2,
            z: midZ - localX * sinA + localZ * cosA,
            rotY: 0,
            sx: 0.016,
            sy: rodH,
            sz: 0.016,
          });
        }
      }
    });
    return { rungs: rungItems, hangers: hangerItems };
  }, [room.trays, room.bounds.ceilingY]);

  useEffect(() => {
    const fd = fiberDropRef.current;
    const cb = curvedBundleRef.current;
    const pd = powerDropRef.current;
    const dummy = new THREE.Object3D();

    if (fd && cb && pd) {
      placements.forEach((p, i) => {
        const [x, , z] = p.position;
        const dir = p.facing ?? 1;
        dummy.position.set(x + dir * 0.14, 2.55, z + dir * 0.24);
        dummy.rotation.set(0, dir === -1 ? Math.PI : 0, 0);
        dummy.scale.set(1, 1, 1);
        dummy.updateMatrix();
        fd.setMatrixAt(i, dummy.matrix);

        dummy.position.set(x + dir * 0.14, 1.98, z + dir * 0.24);
        dummy.updateMatrix();
        cb.setMatrixAt(i, dummy.matrix);

        dummy.position.set(x - dir * 0.18, 2.16, z - dir * 0.24);
        dummy.updateMatrix();
        pd.setMatrixAt(i, dummy.matrix);
      });
      fd.instanceMatrix.needsUpdate = true;
      cb.instanceMatrix.needsUpdate = true;
      pd.instanceMatrix.needsUpdate = true;
    }

    const rm = rungRef.current;
    if (rm) {
      rungs.forEach((item, i) => {
        dummy.position.set(item.x, item.y, item.z);
        dummy.rotation.set(0, item.rotY, 0);
        dummy.scale.set(item.sx, item.sy, item.sz);
        dummy.updateMatrix();
        rm.setMatrixAt(i, dummy.matrix);
      });
      rm.instanceMatrix.needsUpdate = true;
    }

    const hm = hangerRef.current;
    if (hm) {
      hangers.forEach((item, i) => {
        dummy.position.set(item.x, item.y, item.z);
        dummy.rotation.set(0, item.rotY, 0);
        dummy.scale.set(item.sx, item.sy, item.sz);
        dummy.updateMatrix();
        hm.setMatrixAt(i, dummy.matrix);
      });
      hm.instanceMatrix.needsUpdate = true;
    }
  }, [placements, rungs, hangers]);

  const isPowerMode = businessView === 'power';
  const isOpticalMode = businessView === 'optical';

  return (
    <group>
      {room.trays.map(seg => (
        <TraySegmentMesh key={seg.id} segment={seg} businessView={businessView} />
      ))}

      {placements.length > 0 && (
        <>
          <instancedMesh ref={fiberDropRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, placements.length]}>
            <boxGeometry args={[0.18, 0.22, 0.12]} />
            <meshStandardMaterial
              color="#facc15"
              roughness={0.32}
              metalness={0.28}
              transparent={isPowerMode}
              opacity={isPowerMode ? 0.26 : 1}
            />
          </instancedMesh>

          <instancedMesh ref={curvedBundleRef} raycast={NOOP_RAYCAST} args={[curvedDropGeo, undefined, placements.length]}>
            <meshStandardMaterial
              color="#06b6d4"
              emissive="#0891b2"
              emissiveIntensity={isOpticalMode ? 0.65 : isPowerMode ? 0.05 : 0.26}
              roughness={0.38}
              transparent={isPowerMode}
              opacity={isPowerMode ? 0.24 : 1}
            />
          </instancedMesh>

          <instancedMesh ref={powerDropRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, placements.length]}>
            <boxGeometry args={[0.14, 0.44, 0.1]} />
            <meshStandardMaterial
              color={isPowerMode ? '#f59e0b' : '#475569'}
              emissive={isPowerMode ? '#d97706' : '#000000'}
              emissiveIntensity={isPowerMode ? 1.0 : 0}
              roughness={0.35}
              metalness={0.75}
              transparent={isOpticalMode}
              opacity={isOpticalMode ? 0.25 : 1}
            />
          </instancedMesh>
        </>
      )}

      {rungs.length > 0 && (
        <instancedMesh ref={rungRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, rungs.length]}>
          <boxGeometry args={[1, 1, 1]} />
          <meshStandardMaterial color="#64748b" roughness={0.35} metalness={0.82} />
        </instancedMesh>
      )}

      {hangers.length > 0 && (
        <instancedMesh ref={hangerRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, hangers.length]}>
          <boxGeometry args={[1, 1, 1]} />
          <meshStandardMaterial color="#64748b" roughness={0.35} metalness={0.85} />
        </instancedMesh>
      )}

      {room.pdfCabinets.map(pdf => {
        const dir = Math.abs(pdf.rotationY) > Math.PI / 2 ? -1 : 1;
        const riserZ = pdf.position[2] - dir * 0.24;
        return (
          <group key={`pdf-riser-${pdf.id}`} position={[pdf.position[0], 2.17, riserZ]}>
            <mesh raycast={NOOP_RAYCAST}>
              <boxGeometry args={[0.3, 0.34, 0.14]} />
              <meshStandardMaterial color="#475569" roughness={0.35} metalness={0.78} />
            </mesh>
            <mesh position={[-0.07, 0, 0.072]} raycast={NOOP_RAYCAST}>
              <boxGeometry args={[0.05, 0.34, 0.025]} />
              <meshBasicMaterial color={isPowerMode ? '#ef4444' : '#dc2626'} toneMapped={!isPowerMode} />
            </mesh>
            <mesh position={[0.07, 0, 0.072]} raycast={NOOP_RAYCAST}>
              <boxGeometry args={[0.05, 0.34, 0.025]} />
              <meshBasicMaterial color={isPowerMode ? '#3b82f6' : '#2563eb'} toneMapped={!isPowerMode} />
            </mesh>
          </group>
        );
      })}

      {room.batteryUnits.map(batt => {
        if (!room.upsUnits.length) return null;
        const pairedUps = room.upsUnits.reduce((best, cand) =>
          Math.abs(cand.position[0] - batt.position[0]) < Math.abs(best.position[0] - batt.position[0])
            ? cand
            : best,
        );
        const midX = (batt.position[0] + pairedUps.position[0]) / 2;
        const spanX = Math.max(0.4, Math.abs(pairedUps.position[0] - batt.position[0]));
        const bridgeZ = batt.position[2] - 0.12;
        return (
          <group key={`dc-bridge-${batt.id}`} position={[midX, 2.18, bridgeZ]}>
            <mesh raycast={NOOP_RAYCAST}>
              <boxGeometry args={[spanX, 0.07, 0.14]} />
              <meshStandardMaterial color="#334155" roughness={0.38} metalness={0.76} />
            </mesh>
            <mesh position={[0, 0.04, 0]} raycast={NOOP_RAYCAST}>
              <boxGeometry args={[spanX - 0.06, 0.018, 0.05]} />
              <meshBasicMaterial color="#fb923c" toneMapped={!isPowerMode} />
            </mesh>
          </group>
        );
      })}
    </group>
  );
};

// ---------------------------------------------------------------------------
// 5. Animated Cold Supply / Hot Exhaust Airflow Particles (Throttled for iGPU)
// ---------------------------------------------------------------------------
interface AirflowParticle {
  origin: THREE.Vector3;
  dir: THREE.Vector3;
  travel: number;
  speed: number;
  phase: number;
  isHot: boolean;
}

const DataCenterAirflowStreams: React.FC<{
  room: DataCenterRoomModel;
  placements: RackFleetPlacement[];
  budget?: RoomRenderBudget;
}> = ({ room, placements, budget }) => {
  const coldMeshRef = useRef<THREE.InstancedMesh>(null);
  const hotMeshRef = useRef<THREE.InstancedMesh>(null);
  const lastTickRef = useRef(0);
  const minInterval = 1 / Math.max(10, budget?.airflowFps ?? 24);
  const maxRacks = budget?.maxAirflowRacks ?? 24;
  const particlesPerRack = budget?.airflowParticlesPerRack ?? 2;

  const { coldParticles, hotParticles } = useMemo(() => {
    const cold: AirflowParticle[] = [];
    const hot: AirflowParticle[] = [];

    const sampledRacks = placements.slice(0, maxRacks);
    sampledRacks.forEach((p, idx) => {
      const [rx, , rz] = p.position;
      const dir = p.facing ?? 1;
      const isPowered = (p.rack.power_used_watts || 0) > 0;
      for (let k = 0; k < particlesPerRack; k++) {
        const offsetX = particlesPerRack === 1 ? 0 : (k - (particlesPerRack - 1) / 2) * 0.26;
        cold.push({
          origin: new THREE.Vector3(rx + offsetX, 0.12, rz + dir * 1.08),
          dir: new THREE.Vector3(0, 0.62, -dir * 0.58).normalize(),
          travel: 1.45,
          speed: 0.72 + (idx % 3) * 0.12,
          phase: (idx * 0.31 + k * 0.33) % 1,
          isHot: false,
        });
        if (isPowered) {
          hot.push({
            origin: new THREE.Vector3(rx + offsetX, 0.55 + k * 0.35, rz - dir * 0.55),
            dir: new THREE.Vector3(0, 0.85, -dir * 0.45).normalize(),
            travel: 1.65,
            speed: 0.68 + (idx % 4) * 0.1,
            phase: (idx * 0.27 + k * 0.37) % 1,
            isHot: true,
          });
        }
      }
    });

    room.cracUnits.slice(0, budget?.mode === 'eco' ? 6 : 10).forEach((crac, idx) => {
      const cracStreams = budget?.mode === 'eco' ? 2 : 4;
      if (crac.cracRole === 'inrow') {
        const cracDir = Math.abs(crac.rotationY) > Math.PI / 2 ? -1 : 1;
        for (let k = 0; k < cracStreams; k++) {
          const yOff = 0.62 + (k / Math.max(1, cracStreams - 1)) * 0.95;
          cold.push({
            origin: new THREE.Vector3(
              crac.position[0] - cracDir * (crac.width * 0.22),
              yOff,
              crac.position[2] + cracDir * (crac.depth / 2 + 0.08),
            ),
            dir: new THREE.Vector3(-cracDir * 0.12, -0.05, cracDir * 0.99).normalize(),
            travel: 1.2,
            speed: 0.92,
            phase: (idx * 0.2 + k * 0.25) % 1,
            isHot: false,
          });
        }
      } else {
        for (let k = 0; k < cracStreams; k++) {
          const xOff = (k - (cracStreams - 1) / 2) * 0.24;
          cold.push({
            origin: new THREE.Vector3(crac.position[0] + xOff, 0.12, crac.position[2] + crac.depth / 2 + 0.08),
            dir: new THREE.Vector3(0, 0.02, 1).normalize(),
            travel: 1.85,
            speed: 0.95,
            phase: (idx * 0.2 + k * 0.25) % 1,
            isHot: false,
          });
          hot.push({
            origin: new THREE.Vector3(crac.position[0] + xOff, 2.78, crac.position[2] + 0.35),
            dir: new THREE.Vector3(0, -0.92, -0.38).normalize(),
            travel: 0.65,
            speed: 0.72,
            phase: (idx * 0.17 + k * 0.25) % 1,
            isHot: true,
          });
        }
      }
    });

    return { coldParticles: cold, hotParticles: hot };
  }, [room.cracUnits, placements, maxRacks, particlesPerRack, budget?.mode]);

  const dummy = useMemo(() => new THREE.Object3D(), []);
  const pos = useMemo(() => new THREE.Vector3(), []);

  useFrame(({ clock }) => {
    const t = clock.getElapsedTime();
    if (t - lastTickRef.current < minInterval) return;
    lastTickRef.current = t;
    const updateBatch = (mesh: THREE.InstancedMesh | null, list: AirflowParticle[]) => {
      if (!mesh) return;
      for (let i = 0; i < list.length; i++) {
        const pt = list[i];
        const frac = (t * pt.speed * 0.45 + pt.phase) % 1;
        pos.copy(pt.origin).addScaledVector(pt.dir, frac * pt.travel);
        const fade = Math.sin(frac * Math.PI);
        dummy.position.copy(pos);
        dummy.scale.set(0.06 * fade + 0.015, 0.06 * fade + 0.015, 0.28 * fade + 0.05);
        dummy.lookAt(pos.x + pt.dir.x, pos.y + pt.dir.y, pos.z + pt.dir.z);
        dummy.updateMatrix();
        mesh.setMatrixAt(i, dummy.matrix);
      }
      mesh.instanceMatrix.needsUpdate = true;
    };
    updateBatch(coldMeshRef.current, coldParticles);
    updateBatch(hotMeshRef.current, hotParticles);
  });

  return (
    <group userData={{ excludeFromExport: true }}>
      {coldParticles.length > 0 && (
        <instancedMesh ref={coldMeshRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, coldParticles.length]}>
          <boxGeometry args={[1, 1, 1]} />
          <meshBasicMaterial color="#0ea5e9" transparent opacity={0.72} />
        </instancedMesh>
      )}
      {hotParticles.length > 0 && (
        <instancedMesh ref={hotMeshRef} raycast={NOOP_RAYCAST} args={[undefined, undefined, hotParticles.length]}>
          <boxGeometry args={[1, 1, 1]} />
          <meshBasicMaterial color="#f43f5e" transparent opacity={0.68} />
        </instancedMesh>
      )}
    </group>
  );
};

// ---------------------------------------------------------------------------
// 6. ROOM-015 Optical & Inter-Rack Links Layer
//    - Verified physical ODF / optical fiber: SOLID glowing amber/cyan tube + ferrules
//    - Logical LLDP / schematic links: DASHED line (LineDashedMaterial)
// ---------------------------------------------------------------------------
const InterRackTrunkCables: React.FC<{
  links: InterRackLink[];
  placements: RackFleetPlacement[];
  odfUnits: DataCenterEquipmentPlacement[];
  selectedRackId: string;
  selectedOdfId?: string | null;
  businessView: RoomBusinessView;
}> = ({ links, placements, odfUnits, selectedRackId, selectedOdfId, businessView }) => {
  const placementMap = useMemo(() => {
    const m = new Map<string, RackFleetPlacement>();
    placements.forEach(p => m.set(p.rack.id, p));
    return m;
  }, [placements]);

  const odfMap = useMemo(() => {
    const m = new Map<string, DataCenterEquipmentPlacement>();
    odfUnits.forEach(u => {
      m.set(u.id, u);
      if (u.odfFrame?.id) m.set(u.odfFrame.id, u);
    });
    return m;
  }, [odfUnits]);

  const builtLinks = useMemo(() => {
    const physical: Array<{
      id: string;
      geo: THREE.TubeGeometry;
      start: [number, number, number];
      end: [number, number, number];
      highlighted: boolean;
      isOdfAnchored: boolean;
    }> = [];
    const dashed: Array<{
      id: string;
      lineObj: THREE.Line;
      geo: THREE.BufferGeometry;
      mat: THREE.LineDashedMaterial;
    }> = [];

    const isOpticalView = businessView === 'optical';

    for (const link of links) {
      const srcOdf = link.sourceOdfId ? odfMap.get(link.sourceOdfId) : undefined;
      const dstOdf = link.targetOdfId ? odfMap.get(link.targetOdfId) : undefined;
      const srcRack = placementMap.get(link.sourceRackId);
      const dstRack = placementMap.get(link.targetRackId);

      const srcPos = srcOdf?.position ?? srcRack?.position;
      const dstPos = dstOdf?.position ?? dstRack?.position;
      if (!srcPos || !dstPos) continue;

      const isOdfAnchored = Boolean(srcOdf || dstOdf);
      // Explicit physical linkKind OR ODF-terminated physical link -> solid; LLDP/logical/schematic -> dashed!
      const isPhysical = link.linkKind === 'physical' || (link.linkKind == null && isOdfAnchored);
      const highlighted =
        link.sourceRackId === selectedRackId
        || link.targetRackId === selectedRackId
        || Boolean(selectedOdfId && (link.sourceOdfId === selectedOdfId || link.targetOdfId === selectedOdfId));

      const [sx, , sz] = srcPos;
      const [dx, , dz] = dstPos;
      const trayY = isPhysical ? 2.72 : 2.86;
      const pts = [
        new THREE.Vector3(sx + 0.12, 1.98, sz + 0.18),
        new THREE.Vector3(sx + 0.12, trayY, sz + 0.18),
        new THREE.Vector3((sx + dx) / 2, trayY + (isPhysical ? 0.06 : 0.14), (sz + dz) / 2 + 0.18),
        new THREE.Vector3(dx + 0.12, trayY, dz + 0.18),
        new THREE.Vector3(dx + 0.12, 1.98, dz + 0.18),
      ];
      const curve = new THREE.CatmullRomCurve3(pts);

      if (isPhysical) {
        const radius = highlighted || isOpticalView ? 0.032 : 0.024;
        const geo = new THREE.TubeGeometry(curve, 32, radius, 8, false);
        physical.push({
          id: link.id,
          geo,
          start: [sx + 0.12, 2.02, sz + 0.18],
          end: [dx + 0.12, 2.02, dz + 0.18],
          highlighted: highlighted || isOpticalView,
          isOdfAnchored,
        });
      } else {
        const sampled = curve.getPoints(36);
        const geo = new THREE.BufferGeometry().setFromPoints(sampled);
        const mat = new THREE.LineDashedMaterial({
          color: highlighted ? '#0284c7' : isOpticalView ? '#6366f1' : '#38bdf8',
          dashSize: 0.22,
          gapSize: 0.14,
          transparent: true,
          opacity: highlighted || isOpticalView ? 0.95 : 0.65,
        });
        const lineObj = new THREE.Line(geo, mat);
        lineObj.computeLineDistances();
        lineObj.raycast = NOOP_RAYCAST;
        dashed.push({ id: link.id, lineObj, geo, mat });
      }
    }

    return { physical, dashed };
  }, [links, placementMap, odfMap, selectedRackId, selectedOdfId, businessView]);

  useEffect(() => () => {
    builtLinks.physical.forEach(c => c.geo.dispose());
    builtLinks.dashed.forEach(d => {
      d.geo.dispose();
      d.mat.dispose();
    });
  }, [builtLinks]);

  return (
    <group>
      {/* Solid verified physical optical fiber links */}
      {builtLinks.physical.map(({ id, geo, start, end, highlighted, isOdfAnchored }) => (
        <group key={`phys-${id}`}>
          <mesh geometry={geo} raycast={NOOP_RAYCAST}>
            <meshStandardMaterial
              color={isOdfAnchored ? '#f59e0b' : highlighted ? '#06b6d4' : '#0891b2'}
              emissive={isOdfAnchored ? '#d97706' : '#06b6d4'}
              emissiveIntensity={highlighted ? 0.85 : 0.35}
              roughness={0.3}
              metalness={0.25}
            />
          </mesh>
          <mesh position={start} raycast={NOOP_RAYCAST}>
            <sphereGeometry args={[0.05, 10, 10]} />
            <meshBasicMaterial color={isOdfAnchored ? '#f59e0b' : '#22d3ee'} />
          </mesh>
          <mesh position={end} raycast={NOOP_RAYCAST}>
            <sphereGeometry args={[0.05, 10, 10]} />
            <meshBasicMaterial color={isOdfAnchored ? '#f59e0b' : '#22d3ee'} />
          </mesh>
        </group>
      ))}

      {/* Dashed logical LLDP / schematic links (visibly distinct from verified physical ODF fibers!) */}
      {builtLinks.dashed.map(({ id, lineObj }) => (
        <primitive key={`dash-${id}`} object={lineObj} />
      ))}
    </group>
  );
};

// ---------------------------------------------------------------------------
// 7. Instanced 42U Cabinet Fleet with LOD, Front/Rear Orientation, Honest 6 Views
//    & Collision-Free Smart Billboard Labels (ROOM-008, ROOM-011, ROOM-013, ROOM-017)
// ---------------------------------------------------------------------------
export const DataCenterRackFleet: React.FC<{
  placements: RoomSceneRackPlacement[];
  rackDeviceSlots?: Record<string, RackSyncedDeviceSlot[]>;
  selectedRackId: string;
  hoveredRackId?: string | null;
  analysisMode?: RoomAnalysisMode;
  businessView?: RoomBusinessView;
  themeMode?: RoomThemeMode;
  rackMetricsById?: Record<string, RackMetricVisualInput>;
  visibleLabels?: Map<string, number>;
  showLabels?: boolean;
  maxHtmlLabels?: number;
  castShadow?: boolean;
  zh: boolean;
  onSelectRack: (rackId: string) => void;
  onOpenRack: (rackId: string) => void;
  onHoverRack?: (rackId: string | null) => void;
}> = ({
  placements,
  rackDeviceSlots,
  selectedRackId,
  hoveredRackId: externalHoveredRackId,
  analysisMode,
  businessView: explicitBusinessView,
  themeMode = 'light',
  rackMetricsById,
  visibleLabels,
  showLabels = true,
  maxHtmlLabels = 16,
  castShadow = false,
  zh,
  onSelectRack,
  onOpenRack,
  onHoverRack,
}) => {
  const businessView = resolveEffectiveBusinessView(explicitBusinessView, analysisMode);
  const lodTier = resolveRackLodTier(placements.length);
  const palette = ROOM_THEME_PALETTES[themeMode];
  const isLight = themeMode === 'light';

  const shellRef = useRef<THREE.InstancedMesh>(null);
  const emptyDoorRef = useRef<THREE.InstancedMesh>(null);
  const standardDoorRef = useRef<THREE.InstancedMesh>(null);
  const coreDoorRef = useRef<THREE.InstancedMesh>(null);
  const serverDoorRef = useRef<THREE.InstancedMesh>(null);
  const rearDoorRef = useRef<THREE.InstancedMesh>(null);
  const frontCueRef = useRef<THREE.InstancedMesh>(null);
  const shadowRef = useRef<THREE.InstancedMesh>(null);
  const syncedDeviceRef = useRef<THREE.InstancedMesh>(null);
  const syncedLedRef = useRef<THREE.InstancedMesh>(null);
  const fillRef = useRef<THREE.InstancedMesh>(null);
  const stripRef = useRef<THREE.InstancedMesh>(null);
  const heatPlumeRef = useRef<THREE.InstancedMesh>(null);

  const [internalHoveredRackId, setInternalHoveredRackId] = useState<string | null>(null);
  const hoveredRackId = externalHoveredRackId !== undefined ? externalHoveredRackId : internalHoveredRackId;

  const setHovered = (id: string | null) => {
    setInternalHoveredRackId(id);
    onHoverRack?.(id);
  };

  // Shared GPU geometries disposed cleanly on unmount (ROOM-017)
  const sharedGeos = useMemo(() => ({
    shell: new THREE.BoxGeometry(0.82, 2.0, 0.96),
    door: new THREE.PlaneGeometry(0.74, 1.86),
    unitBox: new THREE.BoxGeometry(1, 1, 1),
    crown: new THREE.BoxGeometry(0.76, 0.055, 0.042),
    frontCue: new THREE.BoxGeometry(0.74, 0.026, 0.024),
    shadowPlane: new THREE.PlaneGeometry(1.12, 1.24),
    selectionRing: new THREE.RingGeometry(0.64, 0.76, 32),
  }), []);

  useEffect(() => () => {
    Object.values(sharedGeos).forEach(g => g.dispose());
  }, [sharedGeos]);

  const emptyTex = useMemo(() => getEmptyRackFacadeTexture(), []);
  const standardTex = useMemo(() => getStandardNetworkFacadeTexture(), []);
  const coreTex = useMemo(() => getChassisCoreFacadeTexture(), []);
  const serverTex = useMemo(() => getServerRackFacadeTexture(), []);
  const rearDoorTex = useMemo(() => getRackRearDoorTextures(), []);
  const contactShadowTex = useMemo(() => getSoftContactShadowTexture(), []);

  // Only build per-U synced device instances at 'high' LOD (<=30 racks) for crisp close-up fidelity + zero lag at 100+
  const syncedDeviceInstances = useMemo(() => {
    if (lodTier !== 'high' || !rackDeviceSlots) return [];
    const list: Array<{
      x: number;
      y: number;
      z: number;
      dir: 1 | -1;
      height: number;
      chassisColor: string;
      ledColor: string;
    }> = [];
    for (const placement of placements) {
      const devices = rackDeviceSlots[placement.rack.id];
      if (!devices || devices.length === 0) continue;
      const [rx, ry, rz] = placement.position;
      const dir = placement.facing ?? 1;
      const totalU = Math.max(1, placement.rack.total_u || 42);
      const slotH = 1.84 / totalU;
      for (const dev of devices) {
        const uPos = Math.max(1, Math.min(totalU, Number(dev.u_position) || 1));
        const uHeight = Math.max(1, Math.min(totalU - uPos + 1, Number(dev.u_height) || 1));
        const h = Math.max(0.032, uHeight * slotH - 0.005);
        const centerY = ry - 0.92 + (uPos - 1 + uHeight / 2) * slotH;
        const role = String(dev.role || '').toLowerCase();
        const chassisColor = role.includes('switch')
          ? '#cbd5e1'
          : role.includes('firewall') || role.includes('security')
            ? '#334155'
            : role.includes('router') || role.includes('core')
              ? '#475569'
              : role.includes('server') || role.includes('storage')
                ? '#1e293b'
                : '#64748b';
        const st = String(dev.status || '').toLowerCase();
        const ledColor =
          st === 'offline' || st === 'down' || st === 'critical'
            ? '#ef4444'
            : st === 'warning' || st === 'degraded'
              ? '#f59e0b'
              : st === 'online' || st === 'up' || st === 'healthy'
                ? '#10b981'
                : '#64748b'; // unknown stays neutral slate!
        list.push({
          x: rx,
          y: centerY,
          z: rz + dir * 0.494,
          dir,
          height: h,
          chassisColor,
          ledColor,
        });
      }
    }
    return list;
  }, [lodTier, placements, rackDeviceSlots]);

  useEffect(() => {
    const shell = shellRef.current;
    const strip = stripRef.current;
    if (!shell || !strip) return;

    const emptyDoor = emptyDoorRef.current;
    const stdDoor = standardDoorRef.current;
    const coreDoor = coreDoorRef.current;
    const srvDoor = serverDoorRef.current;
    const rearDoor = rearDoorRef.current;
    const frontCue = frontCueRef.current;
    const shadow = shadowRef.current;
    const fill = fillRef.current;
    const plume = heatPlumeRef.current;

    const dummy = new THREE.Object3D();
    const color = new THREE.Color();
    const zeroMatrix = new THREE.Matrix4().makeScale(0, 0, 0);

    placements.forEach((placement, index) => {
      const [x, y, z] = placement.position;
      const dir = placement.facing ?? 1;
      const rackTransform = resolveRackCabinetRenderTransform(placement);
      const rotY = rackTransform.rotationY;
      const footprint = rackTransform.footprint;
      const isUnboundPlaceholder = placement.rack.id.startsWith('__preview__:');
      const [rackScaleX, rackScaleY, rackScaleZ] = rackTransform.scale;
      const rearRotY = rotY + Math.PI;
      const fx = Math.sin(rotY);
      const fz = Math.cos(rotY);
      const rx = Math.cos(rotY);
      const rz = -Math.sin(rotY);
      const selected = placement.rack.id === selectedRackId;
      const hovered = placement.rack.id === hoveredRackId;
      // Only unbound 2D floorplan placeholders (`__preview__:`) use the blank frosted-shell override;
      // simulation racks (`sim-rack-*`) keep full facades & respond to all 6 business views cleanly.
      const hint = rackMetricsById?.[placement.rack.id];

      const health = deriveHonestRackHealth(placement.rack, hint);
      const power = resolveHonestPowerVisual(placement.rack, hint);
      const thermal = resolveHonestThermalVisual(placement.rack, hint);
      const usedU = Math.max(0, placement.rack.used_u || 0);
      const totalU = Math.max(0, placement.rack.total_u || 0);
      const deviceCount = placement.rack.device_count || 0;
      const isEmptyRack = usedU <= 0 && deviceCount <= 0;
      const hasSyncedDevices = Boolean(lodTier === 'high' && rackDeviceSlots && rackDeviceSlots[placement.rack.id]?.length);
      const uUtil = totalU > 0 ? Math.max(0.05, Math.min(1, usedU / totalU)) : 0;

      // 1. Cabinet outer shell
      dummy.position.set(x, y, z);
      dummy.rotation.set(0, rotY, 0);
      const highlightScale = selected ? 1.025 : hovered ? 1.012 : 1;
      dummy.scale.set(rackScaleX * highlightScale, rackScaleY, rackScaleZ * highlightScale);
      dummy.updateMatrix();
      shell.setMatrixAt(index, dummy.matrix);

      let shellColor: string;
      if (isUnboundPlaceholder) {
        shellColor = isLight ? '#cbd5e1' : '#334155';
      } else if (businessView === 'thermal') {
        shellColor = thermal.hasData ? thermal.color : palette.neutralUnknown;
      } else if (businessView === 'capacity') {
        shellColor = capacityTierColor(usedU, totalU, themeMode);
      } else if (businessView === 'alert') {
        shellColor = healthStateColor(health);
      } else if (businessView === 'power') {
        shellColor = selected ? palette.rackShellSelected : palette.rackShellDefault;
      } else if (businessView === 'optical') {
        shellColor = selected ? palette.rackShellSelected : palette.rackShellMuted;
      } else {
        // 'standard' BIM/DCIM neutral titanium/graphite
        shellColor = selected ? palette.rackShellSelected : hovered ? '#475569' : palette.rackShellDefault;
      }
      shell.setColorAt(index, color.set(shellColor));

      // 2. Front door facades (rendered at 'high' & 'medium' LOD, supports arbitrary 2D/3D rotationY!)
      if (emptyDoor && stdDoor && coreDoor && srvDoor) {
        const doorOffset = isUnboundPlaceholder ? footprint.depth / 2 + 0.006 : 0.486;
        dummy.position.set(x + fx * doorOffset, y, z + fz * doorOffset);
        dummy.rotation.set(0, rotY, 0);
        const doorHighlightScale = selected ? 1.025 : 1;
        dummy.scale.set(rackScaleX * doorHighlightScale, rackScaleY * doorHighlightScale, 1);
        dummy.updateMatrix();
        const useEmptyInterior = isEmptyRack || hasSyncedDevices || isUnboundPlaceholder;
        emptyDoor.setMatrixAt(index, useEmptyInterior ? dummy.matrix : zeroMatrix);
        stdDoor.setMatrixAt(index, !useEmptyInterior && (placement.archetype === 'standard' || placement.archetype === 'odf') ? dummy.matrix : zeroMatrix);
        coreDoor.setMatrixAt(index, !useEmptyInterior && placement.archetype === 'chassis_core' ? dummy.matrix : zeroMatrix);
        srvDoor.setMatrixAt(index, !useEmptyInterior && placement.archetype === 'server' ? dummy.matrix : zeroMatrix);
      }

      // 2b. Distinct rear split double-door (ROOM-008 front vs rear distinguishability, 'high' LOD)
      if (rearDoor) {
        const rearDoorOffset = isUnboundPlaceholder ? footprint.depth / 2 + 0.006 : 0.486;
        dummy.position.set(x - fx * rearDoorOffset, y, z - fz * rearDoorOffset);
        dummy.rotation.set(0, rearRotY, 0);
        const rearDoorHighlightScale = selected ? 1.025 : 1;
        dummy.scale.set(rackScaleX * rearDoorHighlightScale, rackScaleY * rearDoorHighlightScale, 1);
        dummy.updateMatrix();
        rearDoor.setMatrixAt(index, dummy.matrix);
      }

      // 2c. Crisp front-intake orientation bar at lower front edge (+front, 'high' & 'medium' LOD)
      if (frontCue) {
        const frontCueOffset = isUnboundPlaceholder ? footprint.depth / 2 + 0.012 : 0.494;
        const frontCueY = isUnboundPlaceholder ? y - footprint.height / 2 + 0.055 : y - 0.945;
        dummy.position.set(x + fx * frontCueOffset, frontCueY, z + fz * frontCueOffset);
        dummy.rotation.set(0, rotY, 0);
        dummy.scale.set(rackScaleX, 1, 1);
        dummy.updateMatrix();
        frontCue.setMatrixAt(index, dummy.matrix);
        frontCue.setColorAt(index, color.set(isUnboundPlaceholder ? '#94a3b8' : '#38bdf8'));
      }

      // 2d. Soft ambient contact shadow beneath each cabinet ('high' & 'medium' LOD)
      if (shadow) {
        dummy.position.set(x, 0.006, z);
        dummy.rotation.set(-Math.PI / 2, 0, rotY);
        dummy.scale.set(
          isUnboundPlaceholder ? (footprint.width + 0.3) / 1.12 : 1,
          isUnboundPlaceholder ? (footprint.depth + 0.28) / 1.24 : 1,
          1,
        );
        dummy.updateMatrix();
        shadow.setMatrixAt(index, dummy.matrix);
      }

      // 3. Mode-aware Fill Column (Power / Capacity / Standard U-bar)
      if (fill) {
        if (businessView === 'power') {
          if (power.hasData) {
            const loadFrac = Math.max(0.14, power.utilizationPct / 100);
            const barH = 1.8 * loadFrac;
            dummy.position.set(x, y - 0.92 + barH / 2, z);
            dummy.rotation.set(0, rotY, 0);
            dummy.scale.set(0.66, barH, 0.74);
            dummy.updateMatrix();
            fill.setMatrixAt(index, dummy.matrix);
            fill.setColorAt(index, color.set(power.color));
          } else {
            fill.setMatrixAt(index, zeroMatrix);
            fill.setColorAt(index, color.set('#64748b'));
          }
        } else if ((businessView === 'standard' || businessView === 'capacity') && !isEmptyRack && totalU > 0) {
          const barH = 1.74 * uUtil;
          dummy.position.set(x + rx * 0.355 + fx * 0.494, y - 0.88 + barH / 2, z + rz * 0.355 + fz * 0.494);
          dummy.rotation.set(0, rotY, 0);
          dummy.scale.set(0.052, barH, 0.024);
          dummy.updateMatrix();
          fill.setMatrixAt(index, dummy.matrix);
          const barColor =
            businessView === 'capacity'
              ? capacityTierColor(usedU, totalU, themeMode)
              : selected
                ? palette.selectionRing
                : healthStateColor(health);
          fill.setColorAt(index, color.set(barColor));
        } else {
          fill.setMatrixAt(index, zeroMatrix);
          fill.setColorAt(index, color.set('#000000'));
        }
      }

      // 4. Top Crown Status Bar (always rendered across ALL LODs!)
      const crownColor =
        isUnboundPlaceholder
          ? '#94a3b8'
          : businessView === 'power'
            ? power.color
            : businessView === 'thermal'
              ? thermal.color
              : businessView === 'capacity'
                ? capacityTierColor(usedU, totalU, themeMode)
                : businessView === 'alert'
                  ? healthStateColor(health)
                  : businessView === 'optical'
                    ? (selected ? '#f59e0b' : '#64748b')
                    : selected
                      ? palette.selectionRing
                      : healthStateColor(health);
      const crownOffset = isUnboundPlaceholder ? footprint.depth / 2 + 0.016 : 0.496;
      const crownY = isUnboundPlaceholder ? y + footprint.height / 2 - 0.045 : y + 0.955;
      dummy.position.set(x + fx * crownOffset, crownY, z + fz * crownOffset);
      dummy.rotation.set(0, rotY, 0);
      dummy.scale.set(rackScaleX * (selected ? 1.025 : 1), 1, 1);
      dummy.updateMatrix();
      strip.setMatrixAt(index, dummy.matrix);
      strip.setColorAt(index, color.set(crownColor));

      // 5. Rear Hot-Aisle Volumetric Plume (ONLY in thermal mode AND ONLY when real/valid thermal data exists!)
      if (plume) {
        if (businessView === 'thermal' && thermal.hasData && thermal.deltaT > 0.5) {
          const plumeH = Math.min(2.0, 0.78 + (thermal.deltaT / 20) * 1.1);
          dummy.position.set(x - fx * 0.66, 0.25 + plumeH / 2, z - fz * 0.66);
          dummy.rotation.set(0, rotY, 0);
          dummy.scale.set(0.74, plumeH, 0.42);
          dummy.updateMatrix();
          plume.setMatrixAt(index, dummy.matrix);
          plume.setColorAt(index, color.set(thermal.color));
        } else {
          plume.setMatrixAt(index, zeroMatrix);
          plume.setColorAt(index, color.set('#000000'));
        }
      }
    });

    const meshes = [shell, emptyDoor, stdDoor, coreDoor, srvDoor, rearDoor, frontCue, shadow, fill, strip, plume];
    for (const mesh of meshes) {
      if (!mesh) continue;
      mesh.instanceMatrix.needsUpdate = true;
      if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    }
  }, [placements, rackDeviceSlots, selectedRackId, hoveredRackId, businessView, themeMode, lodTier, rackMetricsById, palette, isLight]);

  useEffect(() => {
    const devMesh = syncedDeviceRef.current;
    const ledMesh = syncedLedRef.current;
    if (!devMesh || !ledMesh || syncedDeviceInstances.length === 0) return;
    const dummy = new THREE.Object3D();
    const color = new THREE.Color();
    syncedDeviceInstances.forEach((inst, idx) => {
      const rotY = inst.dir === -1 ? Math.PI : 0;
      dummy.position.set(inst.x, inst.y, inst.z);
      dummy.rotation.set(0, rotY, 0);
      dummy.scale.set(0.66, inst.height, 0.032);
      dummy.updateMatrix();
      devMesh.setMatrixAt(idx, dummy.matrix);
      devMesh.setColorAt(idx, color.set(inst.chassisColor));

      dummy.position.set(inst.x - inst.dir * 0.27, inst.y, inst.z + inst.dir * 0.018);
      dummy.rotation.set(0, rotY, 0);
      dummy.scale.set(0.022, Math.min(0.016, inst.height * 0.45), 0.006);
      dummy.updateMatrix();
      ledMesh.setMatrixAt(idx, dummy.matrix);
      ledMesh.setColorAt(idx, color.set(inst.ledColor));
    });
    devMesh.instanceMatrix.needsUpdate = true;
    if (devMesh.instanceColor) devMesh.instanceColor.needsUpdate = true;
    ledMesh.instanceMatrix.needsUpdate = true;
    if (ledMesh.instanceColor) ledMesh.instanceColor.needsUpdate = true;
  }, [syncedDeviceInstances]);

  const selectedPlacement = placements.find(p => p.rack.id === selectedRackId) || null;
  const schematicPlacements = useMemo(
    () => placements.filter(p => p.rack.id.startsWith('__preview__:')),
    [placements],
  );

  // Use collision-free smart label set if provided; fallback cleanly to priority cap
  const labeledPlacements = useMemo(() => {
    if (!showLabels) return [];
    if (visibleLabels) {
      return placements.filter(
        p =>
          p.rack.id === selectedRackId
          || p.rack.id === hoveredRackId
          || visibleLabels.has(`rack:${p.rack.id}`),
      );
    }
    if (placements.length <= maxHtmlLabels) return placements;
    return placements.filter(p => p.rack.id === selectedRackId || p.rack.id === hoveredRackId);
  }, [placements, showLabels, visibleLabels, maxHtmlLabels, selectedRackId, hoveredRackId]);

  const isPower = businessView === 'power';
  const isThermal = businessView === 'thermal';
  const isCapacity = businessView === 'capacity';
  const isAlert = businessView === 'alert';
  const isOptical = businessView === 'optical';
  const fadeDoors = isPower || isThermal || isCapacity || isAlert;

  if (placements.length === 0) return null;

  return (
    <group>
      {/* 1. Instanced Cabinet Chassis Shells (shared geometry, works at all LODs incl. 1000+ racks!) */}
      <instancedMesh
        ref={shellRef}
        args={[sharedGeos.shell, undefined, placements.length]}
        castShadow={castShadow && lodTier === 'high' && !isPower}
        receiveShadow={castShadow && lodTier === 'high' && !isPower}
        onPointerMove={(e: any) => {
          e.stopPropagation();
          const nextId = e.instanceId != null && placements[e.instanceId] ? placements[e.instanceId].rack.id : null;
          if (nextId !== hoveredRackId) setHovered(nextId);
        }}
        onPointerOut={() => {
          if (hoveredRackId !== null) setHovered(null);
        }}
        onClick={(e: any) => {
          e.stopPropagation();
          if (e.instanceId != null && placements[e.instanceId]) {
            onSelectRack(placements[e.instanceId].rack.id);
          }
        }}
        onDoubleClick={(e: any) => {
          e.stopPropagation();
          if (e.instanceId != null && placements[e.instanceId]) {
            onOpenRack(placements[e.instanceId].rack.id);
          }
        }}
      >
        {isThermal || isCapacity || isAlert ? (
          <meshStandardMaterial
            color="#ffffff"
            roughness={0.45}
            metalness={0.18}
            transparent={isThermal}
            opacity={isThermal ? 0.92 : 1}
          />
        ) : (
          <meshStandardMaterial
            color="#ffffff"
            roughness={isLight ? 0.44 : 0.36}
            metalness={isLight ? 0.38 : 0.62}
            transparent={isPower || isOptical}
            opacity={isPower ? 0.22 : isOptical ? 0.48 : 1}
            depthWrite={!isPower}
          />
        )}
      </instancedMesh>

      {/* 2. Front Perforated Mesh Facades & Orientation Cues ('high' & 'medium' LOD) */}
      {lodTier !== 'low' && (
        <>
          <instancedMesh ref={emptyDoorRef} name="RackEmptyInterior" raycast={NOOP_RAYCAST} args={[sharedGeos.door, undefined, placements.length]}>
            <meshStandardMaterial
              map={emptyTex}
              roughness={0.48}
              metalness={0.35}
              transparent={fadeDoors || isOptical}
              opacity={isPower ? 0.14 : fadeDoors ? 0.28 : isOptical ? 0.45 : 1}
              depthWrite={!fadeDoors}
            />
          </instancedMesh>
          <instancedMesh ref={standardDoorRef} name="RackStandardFacade" raycast={NOOP_RAYCAST} args={[sharedGeos.door, undefined, placements.length]}>
            <meshStandardMaterial
              map={standardTex}
              roughness={0.4}
              metalness={0.42}
              transparent={fadeDoors || isOptical}
              opacity={isPower ? 0.14 : fadeDoors ? 0.28 : isOptical ? 0.45 : 1}
              depthWrite={!fadeDoors}
            />
          </instancedMesh>
          <instancedMesh ref={coreDoorRef} name="RackCoreFacade" raycast={NOOP_RAYCAST} args={[sharedGeos.door, undefined, placements.length]}>
            <meshStandardMaterial
              map={coreTex}
              roughness={0.36}
              metalness={0.48}
              transparent={fadeDoors || isOptical}
              opacity={isPower ? 0.14 : fadeDoors ? 0.28 : isOptical ? 0.45 : 1}
              depthWrite={!fadeDoors}
            />
          </instancedMesh>
          <instancedMesh ref={serverDoorRef} name="RackServerFacade" raycast={NOOP_RAYCAST} args={[sharedGeos.door, undefined, placements.length]}>
            <meshStandardMaterial
              map={serverTex}
              roughness={0.42}
              metalness={0.44}
              transparent={fadeDoors || isOptical}
              opacity={isPower ? 0.14 : fadeDoors ? 0.28 : isOptical ? 0.45 : 1}
              depthWrite={!fadeDoors}
            />
          </instancedMesh>

          {/* Front intake orientation bar so front vs rear is instantly readable */}
          <instancedMesh ref={frontCueRef} raycast={NOOP_RAYCAST} args={[sharedGeos.frontCue, undefined, placements.length]}>
            <meshBasicMaterial color="#ffffff" />
          </instancedMesh>

          {/* Subtle ambient contact shadow grounding every cabinet onto the raised floor */}
          <instancedMesh ref={shadowRef} raycast={NOOP_RAYCAST} args={[sharedGeos.shadowPlane, undefined, placements.length]}>
            <meshBasicMaterial
              map={contactShadowTex}
              transparent
              opacity={isLight ? 0.28 : 0.48}
              depthWrite={false}
            />
          </instancedMesh>
        </>
      )}

      {/* 2b. Distinct Rear Double-Door Frame ('high' LOD <=30 racks) */}
      {lodTier === 'high' && (
        <instancedMesh ref={rearDoorRef} name="RackRearDoor" raycast={NOOP_RAYCAST} args={[sharedGeos.door, undefined, placements.length]}>
          <meshStandardMaterial
            map={rearDoorTex.map}
            roughness={0.5}
            metalness={0.45}
            transparent={fadeDoors || isOptical}
            opacity={isPower ? 0.14 : fadeDoors ? 0.26 : isOptical ? 0.45 : 1}
            depthWrite={!fadeDoors}
          />
        </instancedMesh>
      )}

      {/* 2c. Real Asset-Synced Devices Mounted at Exact U Positions ('high' LOD) */}
      {lodTier === 'high' && syncedDeviceInstances.length > 0 && (
        <>
          <instancedMesh
            key={`synced-dev-${syncedDeviceInstances.length}`}
            ref={syncedDeviceRef}
            name="RackSyncedDevices"
            raycast={NOOP_RAYCAST}
            args={[sharedGeos.unitBox, undefined, syncedDeviceInstances.length]}
          >
            <meshStandardMaterial
              color="#ffffff"
              roughness={0.38}
              metalness={0.55}
              transparent={fadeDoors || isOptical}
              opacity={isPower ? 0.2 : fadeDoors ? 0.35 : isOptical ? 0.5 : 1}
              depthWrite={!fadeDoors}
            />
          </instancedMesh>
          <instancedMesh
            key={`synced-led-${syncedDeviceInstances.length}`}
            ref={syncedLedRef}
            name="RackSyncedDeviceLeds"
            raycast={NOOP_RAYCAST}
            args={[sharedGeos.unitBox, undefined, syncedDeviceInstances.length]}
          >
            <meshBasicMaterial color="#ffffff" toneMapped={false} />
          </instancedMesh>
        </>
      )}

      {/* 3. Mode-aware Fill Column (Power / Capacity / Standard U-meter, 'high' & 'medium' LOD) */}
      {lodTier !== 'low' && (
        <instancedMesh ref={fillRef} raycast={NOOP_RAYCAST} args={[sharedGeos.unitBox, undefined, placements.length]}>
          <meshBasicMaterial
            color="#ffffff"
            transparent
            opacity={isPower ? 0.9 : 0.85}
            toneMapped={isLight}
          />
        </instancedMesh>
      )}

      {/* 4. Top Crown Status Bar (all LODs) */}
      <instancedMesh ref={stripRef} raycast={NOOP_RAYCAST} args={[sharedGeos.crown, undefined, placements.length]}>
        <meshBasicMaterial color="#ffffff" toneMapped={isLight} />
      </instancedMesh>

      {/* 5. Honest Rear Heat Plume (Thermal mode only, populated ONLY for racks with valid thermal data) */}
      {lodTier !== 'low' && (
        <instancedMesh ref={heatPlumeRef} raycast={NOOP_RAYCAST} args={[sharedGeos.unitBox, undefined, placements.length]}>
          <meshBasicMaterial
            color="#ffffff"
            transparent
            opacity={0.32}
            depthWrite={false}
          />
        </instancedMesh>
      )}

      {/* Distinct Wireframe Cue for Schematic/2D-Placeholder Unbound Racks (ROOM-008) */}
      {schematicPlacements.map(p => (
        <mesh
          key={`wire-${p.rack.id}`}
          position={p.position}
          rotation={[0, resolveRackCabinetRenderTransform(p).rotationY, 0]}
          raycast={NOOP_RAYCAST}
        >
          <boxGeometry args={[
            p.schematicFootprint?.width ?? DEFAULT_RACK_FOOTPRINT.width,
            (p.schematicFootprint?.height ?? DEFAULT_RACK_FOOTPRINT.height) + 0.02,
            (p.schematicFootprint?.depth ?? DEFAULT_RACK_FOOTPRINT.depth) + 0.02,
          ]} />
          <meshBasicMaterial color="#64748b" wireframe transparent opacity={0.45} depthWrite={false} />
        </mesh>
      ))}

      {/* Floor Selection Beacon around selected rack */}
      {selectedPlacement && (
        <mesh
          geometry={sharedGeos.selectionRing}
          position={[selectedPlacement.position[0], 0.02, selectedPlacement.position[2]]}
          rotation={[-Math.PI / 2, 0, 0]}
          raycast={NOOP_RAYCAST}
        >
          <meshBasicMaterial color={palette.selectionRing} side={THREE.DoubleSide} />
        </mesh>
      )}

      {/* Collision-Free Smart Billboard Badges (ROOM-011 & ROOM-013 & ROOM-018) */}
      {labeledPlacements.map(p => {
        const hint = rackMetricsById?.[p.rack.id];
        const power = resolveHonestPowerVisual(p.rack, hint);
        const thermal = resolveHonestThermalVisual(p.rack, hint);
        const health = deriveHonestRackHealth(p.rack, hint);
        const isSelected = p.rack.id === selectedRackId;
        const isHovered = p.rack.id === hoveredRackId;
        const isSchematic = p.rack.id.startsWith('__preview__:');
        const labelTopOffset = resolveRackLabelTopOffset(p);
        const offsetY = visibleLabels?.get(`rack:${p.rack.id}`) ?? 0;

        let badgeMetric: string;
        let metricColor: string;
        if (isSchematic) {
          badgeMetric = zh ? '规划占位' : 'Placeholder';
          metricColor = isLight ? 'text-slate-500' : 'text-slate-400';
        } else if (isPower) {
          badgeMetric = power.hasData
            ? `${power.kw}kW · ${power.utilizationPct}%`
            : (zh ? '无电力数据' : 'No Power');
          metricColor = power.hasData
            ? (isLight ? 'text-amber-700' : 'text-amber-300')
            : 'text-slate-400';
        } else if (isThermal) {
          badgeMetric = thermal.hasData && thermal.exhaustC !== null
            ? `${thermal.isEstimated ? '≈' : ''}${thermal.exhaustC}°C`
            : (zh ? '暂无温度' : 'No Temp');
          metricColor = !thermal.hasData
            ? 'text-slate-400'
            : (thermal.exhaustC ?? 0) >= 34
              ? (isLight ? 'text-rose-600' : 'text-rose-300')
              : (thermal.exhaustC ?? 0) >= 27
                ? (isLight ? 'text-amber-700' : 'text-amber-300')
                : (isLight ? 'text-sky-700' : 'text-sky-300');
        } else if (isAlert) {
          const labels: Record<HonestHealthState, string> = zh
            ? { normal: '正常', warning: '告警', critical: '严重', maintenance: '维护', unknown: '未知' }
            : { normal: 'OK', warning: 'Warn', critical: 'Crit', maintenance: 'Maint', unknown: 'Unknown' };
          badgeMetric = labels[health];
          metricColor =
            health === 'critical' ? (isLight ? 'text-rose-600' : 'text-rose-300')
              : health === 'warning' ? (isLight ? 'text-amber-700' : 'text-amber-300')
              : health === 'normal' ? (isLight ? 'text-emerald-700' : 'text-emerald-300')
              : health === 'maintenance' ? (isLight ? 'text-blue-700' : 'text-blue-300')
              : 'text-slate-400';
        } else if (isCapacity) {
          const totalU = p.rack.total_u || 0;
          const pct = totalU > 0 ? Math.round(((p.rack.used_u || 0) / totalU) * 100) : null;
          badgeMetric = totalU > 0 ? `${p.rack.used_u}/${totalU}U (${pct}%)` : (zh ? '无U位' : 'N/A');
          metricColor = pct === null
            ? 'text-slate-400'
            : pct >= 85 ? (isLight ? 'text-rose-600' : 'text-rose-300')
              : pct >= 60 ? (isLight ? 'text-amber-700' : 'text-amber-300')
              : (isLight ? 'text-sky-700' : 'text-sky-300');
        } else {
          badgeMetric = `${p.rack.used_u}/${p.rack.total_u}U`;
          metricColor = isLight ? 'text-slate-500' : 'text-slate-400';
        }

        const pillStyle = isSelected
          ? isLight
            ? 'border-sky-500 bg-sky-50/95 text-sky-950 ring-1 ring-sky-400/50'
            : 'border-cyan-400 bg-cyan-950/95 text-cyan-100 ring-1 ring-cyan-400/50'
          : isHovered
            ? isLight
              ? 'border-slate-400 bg-white/98 text-slate-900'
              : 'border-slate-400 bg-slate-900/95 text-white'
            : isSchematic
              ? isLight
                ? 'border-dashed border-slate-400 bg-white/88 text-slate-600'
                : 'border-dashed border-slate-500 bg-slate-900/88 text-slate-400'
              : isLight
                ? 'border-slate-300/90 bg-white/92 text-slate-800'
                : 'border-slate-700/85 bg-slate-950/92 text-slate-200';

        return (
          <Html
            key={`lbl-${p.rack.id}`}
            position={[p.position[0], p.position[1] + labelTopOffset, p.position[2]]}
            center
            zIndexRange={isSelected || isHovered ? [40, 20] : [10, 0]}
          >
            <div
              style={offsetY ? { transform: `translateY(${offsetY}px)` } : undefined}
              className={`pointer-events-none whitespace-nowrap rounded border px-1.5 py-0.5 text-[9px] font-bold shadow-sm ${pillStyle}`}
            >
              <span>{p.rack.name}</span>
              <span className={`ml-1 text-[8px] font-semibold ${metricColor}`}>
                {badgeMetric}
              </span>
            </div>
          </Html>
        );
      })}
    </group>
  );
};

// ---------------------------------------------------------------------------
// 8. Smart Screen-Space Label Collision Controller (ROOM-011)
//    Throttled projection in useFrame -> updates visible label set ONLY on change
// ---------------------------------------------------------------------------
const SmartRoomLabelLayoutEngine: React.FC<{
  placements: RackFleetPlacement[];
  odfUnits: DataCenterEquipmentPlacement[];
  showRacks: boolean;
  showOdf: boolean;
  selectedRackId: string;
  hoveredRackId: string | null;
  selectedOdfId?: string | null;
  hoveredOdfId: string | null;
  businessView: RoomBusinessView;
  rackMetricsById?: Record<string, RackMetricVisualInput>;
  maxLabels: number;
  onLayoutChange: (next: Map<string, number>) => void;
}> = ({
  placements,
  odfUnits,
  showRacks,
  showOdf,
  selectedRackId,
  hoveredRackId,
  selectedOdfId,
  hoveredOdfId,
  businessView,
  rackMetricsById,
  maxLabels,
  onLayoutChange,
}) => {
  const { camera, size } = useThree();
  const lastCamKeyRef = useRef('');
  const lastResultKeyRef = useRef('');
  const lastRunMsRef = useRef(0);
  const scratchVec = useMemo(() => new THREE.Vector3(), []);

  useFrame(() => {
    const now = performance.now();
    if (now - lastRunMsRef.current < 110) return;

    const camKey = [
      camera.position.x.toFixed(2),
      camera.position.y.toFixed(2),
      camera.position.z.toFixed(2),
      camera.quaternion.x.toFixed(3),
      camera.quaternion.y.toFixed(3),
      camera.quaternion.z.toFixed(3),
      size.width,
      size.height,
      placements.length,
      odfUnits.length,
      showRacks ? 1 : 0,
      showOdf ? 1 : 0,
      selectedRackId,
      hoveredRackId ?? '',
      selectedOdfId ?? '',
      hoveredOdfId ?? '',
      businessView,
      maxLabels,
    ].join('|');

    if (camKey === lastCamKeyRef.current) return;
    lastCamKeyRef.current = camKey;
    lastRunMsRef.current = now;

    const candidates: SmartLabelCandidate[] = [];
    const lodTier = resolveRackLodTier(placements.length);
    const effectiveMax = lodTier === 'low' ? Math.min(8, maxLabels) : maxLabels;

    if (showRacks) {
      for (const p of placements) {
        const isSelected = p.rack.id === selectedRackId;
        const isHovered = p.rack.id === hoveredRackId;
        // At 'low' LOD (>100 racks), only project pinned or alert racks to keep frame time < 0.2ms
        if (lodTier === 'low' && !isSelected && !isHovered && businessView !== 'alert') continue;

        scratchVec.set(p.position[0], p.position[1] + 1.12, p.position[2]);
        const dist = camera.position.distanceTo(scratchVec);
        scratchVec.project(camera);
        if (!isSelected && !isHovered && (scratchVec.z < -1 || scratchVec.z > 1)) continue;

        const sx = (scratchVec.x * 0.5 + 0.5) * size.width;
        const sy = (-scratchVec.y * 0.5 + 0.5) * size.height;
        const health = deriveHonestRackHealth(p.rack, rackMetricsById?.[p.rack.id]);
        const priority = isSelected
          ? 1000
          : isHovered
            ? 950
            : health === 'critical'
              ? 600
              : health === 'warning'
                ? 480
                : 200;

        candidates.push({
          id: `rack:${p.rack.id}`,
          screenX: sx,
          screenY: sy,
          width: Math.min(148, Math.max(76, p.rack.name.length * 7 + 44)),
          height: 20,
          priority,
          distance: dist,
        });
      }
    }

    if (showOdf) {
      for (const odf of odfUnits) {
        const isSelected = odf.id === selectedOdfId;
        const isHovered = odf.id === hoveredOdfId;
        scratchVec.set(odf.position[0], odf.position[1] + odf.height / 2 + 0.24, odf.position[2]);
        const dist = camera.position.distanceTo(scratchVec);
        scratchVec.project(camera);
        if (!isSelected && !isHovered && (scratchVec.z < -1 || scratchVec.z > 1)) continue;

        const sx = (scratchVec.x * 0.5 + 0.5) * size.width;
        const sy = (-scratchVec.y * 0.5 + 0.5) * size.height;
        const priority = isSelected
          ? 1000
          : isHovered
            ? 950
            : businessView === 'optical'
              ? 550
              : odf.isPlaceholder
                ? 260
                : 340;

        candidates.push({
          id: `odf:${odf.id}`,
          screenX: sx,
          screenY: sy,
          width: Math.min(156, Math.max(88, odf.label.length * 7 + 48)),
          height: 20,
          priority,
          distance: dist,
        });
      }
    }

    const placed = layoutScreenSpaceLabels(candidates, size.width, size.height, effectiveMax, 6);
    const resultKey = placed.map(item => `${item.id}:${item.offsetY}`).join(',');
    if (resultKey !== lastResultKeyRef.current) {
      lastResultKeyRef.current = resultKey;
      const map = new Map<string, number>();
      for (const item of placed) {
        map.set(item.id, item.offsetY);
      }
      onLayoutChange(map);
    }
  });

  return null;
};

const SchematicFacilityCue: React.FC<{ unit: DataCenterEquipmentPlacement }> = ({ unit }) => {
  if (!unit.isPlaceholder && unit.entitySource !== 'schematic') return null;
  return (
    <mesh
      position={unit.position}
      rotation={[0, unit.rotationY, 0]}
      raycast={NOOP_RAYCAST}
    >
      <boxGeometry args={[unit.width + 0.03, unit.height + 0.02, unit.depth + 0.03]} />
      <meshBasicMaterial color="#94a3b8" wireframe transparent opacity={0.34} />
    </mesh>
  );
};

// ---------------------------------------------------------------------------
// 9. Complete Data Center Room Composite Scene
// ---------------------------------------------------------------------------
export const DataCenterRoomContent: React.FC<{
  room: DataCenterRoomModel;
  placements: RoomSceneRackPlacement[];
  rackDeviceSlots?: Record<string, RackSyncedDeviceSlot[]>;
  selectedRackId: string;
  selectedOdfId?: string | null;
  odfDoorOpen?: boolean;
  activeZoneId?: string | null;
  analysisMode?: RoomAnalysisMode;
  businessView?: RoomBusinessView;
  themeMode?: RoomThemeMode;
  cameraPreset?: RoomCameraPreset;
  layers: RoomLayerVisibility;
  interRackLinks: InterRackLink[];
  renderBudget?: RoomRenderBudget;
  roomRootRef?: React.RefObject<THREE.Group | null>;
  customModels?: ImportedGlbAsset[];
  hoveredRackId?: string | null;
  rackMetricsById?: Record<string, RackMetricVisualInput>;
  zh: boolean;
  onSelectRack: (rackId: string) => void;
  onOpenRack: (rackId: string) => void;
  onInspectOdf?: (unit?: DataCenterEquipmentPlacement) => void;
  onHoverRack?: (rackId: string | null) => void;
  onSelectFacility?: (unit: DataCenterEquipmentPlacement) => void;
}> = ({
  room,
  placements,
  rackDeviceSlots,
  selectedRackId,
  selectedOdfId,
  odfDoorOpen = false,
  activeZoneId,
  analysisMode,
  businessView: explicitBusinessView,
  themeMode = 'light',
  cameraPreset = 'cutaway',
  layers,
  interRackLinks,
  renderBudget,
  roomRootRef,
  customModels,
  hoveredRackId: externalHoveredRackId,
  rackMetricsById,
  zh,
  onSelectRack,
  onOpenRack,
  onInspectOdf,
  onHoverRack,
  onSelectFacility,
}) => {
  const effectiveLayers = useMemo(() => resolveRoomLayers(layers), [layers]);
  const businessView = resolveEffectiveBusinessView(explicitBusinessView, analysisMode);
  const legacyAnalysisMode: RoomAnalysisMode =
    businessView === 'power' ? 'power' : businessView === 'thermal' ? 'thermal' : 'physical';

  const maxHtmlLabels = renderBudget?.maxHtmlLabels ?? 16;
  const [internalHoveredRackId, setInternalHoveredRackId] = useState<string | null>(null);
  const [hoveredOdfId, setHoveredOdfId] = useState<string | null>(null);
  const [visibleLabels, setVisibleLabels] = useState<Map<string, number>>(() => new Map());

  const hoveredRackId = externalHoveredRackId !== undefined ? externalHoveredRackId : internalHoveredRackId;
  const handleHoverRack = (id: string | null) => {
    setInternalHoveredRackId(id);
    onHoverRack?.(id);
  };

  const hasAnyThermalData = useMemo(
    () => placements.some(p => resolveHonestThermalVisual(p.rack, rackMetricsById?.[p.rack.id]).hasData),
    [placements, rackMetricsById],
  );

  // Only show facility GLB labels when fleet is compact and cooling layer is visible
  const showFacilityLabels = effectiveLayers.cooling && placements.length <= Math.min(12, maxHtmlLabels);
  const showAirflowEffective = effectiveLayers.airflow;
  const showOpticalLinks =
    interRackLinks.length > 0 && (effectiveLayers.trays || businessView === 'optical');

  return (
    <group ref={roomRootRef} name="DataCenterHall3D">
      {/* Screen-space collision-free label engine (ROOM-011) */}
      <SmartRoomLabelLayoutEngine
        placements={placements}
        odfUnits={room.odfUnits}
        showRacks={effectiveLayers.racks}
        showOdf={effectiveLayers.odf}
        selectedRackId={selectedRackId}
        hoveredRackId={hoveredRackId}
        selectedOdfId={selectedOdfId}
        hoveredOdfId={hoveredOdfId}
        businessView={businessView}
        rackMetricsById={rackMetricsById}
        maxLabels={maxHtmlLabels}
        onLayoutChange={setVisibleLabels}
      />

      {/* Base Anti-Static Raised Floor */}
      <DataCenterFloor
        room={room}
        businessView={businessView}
        themeMode={themeMode}
        hasAnyThermalData={hasAnyThermalData}
      />

      {/* Independent Layer: Architectural Walls & Zones (toggle via visible — zero remount!) */}
      <group name="LayerWallsArchitecture" visible={effectiveLayers.walls}>
        <DataCenterZonesLayer
          zones={room.zones}
          activeZoneId={activeZoneId}
          themeMode={themeMode}
          zh={zh}
        />
        <DataCenterArchitecture
          room={room}
          cameraPreset={cameraPreset}
          themeMode={themeMode}
        />
      </group>

      {/* Independent Layer: Cold Aisle Containment */}
      <group name="LayerColdAisle" visible={effectiveLayers.coldAisle}>
        <ColdAisleContainment room={room} themeMode={themeMode} />
      </group>

      {/* Independent Layer: Overhead Cable Trays */}
      <group name="LayerOverheadTrays" visible={effectiveLayers.trays}>
        <OverheadCableTrays
          room={room}
          placements={placements}
          businessView={businessView}
        />
      </group>

      {/* ROOM-015 Physical vs Logical Inter-Rack / ODF Optical Links */}
      {showOpticalLinks && (
        <InterRackTrunkCables
          links={interRackLinks}
          placements={placements}
          odfUnits={room.odfUnits}
          selectedRackId={selectedRackId}
          selectedOdfId={selectedOdfId}
          businessView={businessView}
        />
      )}

      {/* Independent Layer: ODF Optical Distribution Frames */}
      <group name="LayerOdfFrames" visible={effectiveLayers.odf}>
        {room.odfUnits.length > 0 && room.odfUnits.map((unit, idx) => {
          const isSelectedOdf = selectedOdfId === unit.id;
          const isHoveredOdf = hoveredOdfId === unit.id;
          const openThisDoor = Boolean(
            odfDoorOpen && (selectedOdfId ? isSelectedOdf : idx === 0),
          );
          const showThisOdfLabel =
            effectiveLayers.odf
            && (isSelectedOdf || isHoveredOdf || visibleLabels.has(`odf:${unit.id}`));
          const labelOffsetY = visibleLabels.get(`odf:${unit.id}`) ?? 0;

          if (!unit.odfFrame) {
            return (
              <group key={unit.id}>
                <RoomFacilityGlbUnit
                  item={unit}
                  showLabel={showThisOdfLabel}
                  analysisMode={legacyAnalysisMode}
                  castShadow={Boolean(renderBudget?.shadows)}
                  onSelect={() => onInspectOdf?.(unit)}
                />
                <SchematicFacilityCue unit={unit} />
              </group>
            );
          }
          return (
            <OdfCabinetUnit
              key={unit.id}
              item={unit}
              showLabel={showThisOdfLabel}
              isSelected={isSelectedOdf}
              isDoorOpen={openThisDoor}
              themeMode={themeMode}
              opticalHighlight={businessView === 'optical'}
              labelOffsetY={labelOffsetY}
              onHoverChange={hov => setHoveredOdfId(hov ? unit.id : (prev => (prev === unit.id ? null : prev)))}
              onInspectOdf={() => onInspectOdf?.(unit)}
            />
          );
        })}
      </group>

      {/* Independent Layer: Cooling & Power Facilities (CRAC / PDF / Battery / UPS) */}
      <group name="LayerCoolingPower" visible={effectiveLayers.cooling}>
        {[...room.cracUnits, ...room.pdfCabinets, ...room.batteryUnits, ...room.upsUnits].map(unit => (
          <group key={unit.id}>
            <RoomFacilityGlbUnit
              item={unit}
              showLabel={showFacilityLabels}
              analysisMode={legacyAnalysisMode}
              castShadow={Boolean(renderBudget?.shadows)}
              onSelect={onSelectFacility}
            />
            <SchematicFacilityCue unit={unit} />
          </group>
        ))}
      </group>

      {/* Spatial Custom Facilities (2D-plan placed columns/doors/walls/fire/trays gated by independent layers, zero remount) */}
      {room.customFacilities && room.customFacilities.length > 0 && (
        <group name="SpatialCustomFacilities">
          {room.customFacilities.map(unit => {
            const unitVisible = resolveCustomFacilityVisible(unit.kind, effectiveLayers);
            return (
              <group key={unit.id} visible={unitVisible}>
                <RoomFacilityGlbUnit
                  item={unit}
                  showLabel={showFacilityLabels && unitVisible}
                  analysisMode={legacyAnalysisMode}
                  castShadow={Boolean(renderBudget?.shadows)}
                  onSelect={onSelectFacility}
                />
                <SchematicFacilityCue unit={unit} />
              </group>
            );
          })}
        </group>
      )}

      {/* Independent Layer: Fire Suppression & MEP */}
      <group name="LayerFireMep" visible={effectiveLayers.fire}>
        <DataCenterMepFireLayer
          room={room}
          zh={zh}
          hideOverhead={cameraPreset === 'top'}
        />
      </group>

      {/* Independent Layer: Animated Airflow (mounted only when active so zero idle CPU cost) */}
      {showAirflowEffective && (
        <DataCenterAirflowStreams room={room} placements={placements} budget={renderBudget} />
      )}

      {/* Independent Layer: IT Rack Cabinet Fleet (toggle via visible + label gate) */}
      <group name="LayerRackFleet" visible={effectiveLayers.racks}>
        <DataCenterRackFleet
          placements={placements}
          rackDeviceSlots={rackDeviceSlots}
          selectedRackId={selectedRackId}
          hoveredRackId={hoveredRackId}
          businessView={businessView}
          themeMode={themeMode}
          rackMetricsById={rackMetricsById}
          visibleLabels={visibleLabels}
          showLabels={effectiveLayers.racks}
          maxHtmlLabels={effectiveLayers.racks ? maxHtmlLabels : 0}
          castShadow={Boolean(renderBudget?.shadows)}
          zh={zh}
          onSelectRack={onSelectRack}
          onOpenRack={onOpenRack}
          onHoverRack={handleHoverRack}
        />
      </group>

      {/* Imported External GLB Models */}
      {customModels && customModels.length > 0 && (
        <group name="ImportedGlbModels">
          {customModels.map(model => (
            <primitive
              key={model.id}
              object={model.object}
              position={model.position}
              rotation={[0, model.rotationY, 0]}
              scale={model.scale}
            />
          ))}
        </group>
      )}
    </group>
  );
};
