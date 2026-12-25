import React, { useState, useRef, useEffect } from 'react';
import * as THREE from 'three';
import { ThreeEvent, useFrame, useThree } from '@react-three/fiber';
import { useGLTF } from '@react-three/drei';
import { RackDeviceVM, RackDisplayMode } from '../types';
import { ProceduralChassis } from './models/ProceduralChassis';
import { SwitchFaceplate } from './models/SwitchFaceplate';
import { ServerFaceplate } from './models/ServerFaceplate';
import { GenericFaceplate } from './models/GenericFaceplate';
import { PatchPanelFaceplate } from './models/PatchPanelFaceplate';
import { QsfpPortAssembly } from './models/QsfpPortAssembly';
import { SfpModuleAssembly, type SfpModuleMedia } from './models/SfpModuleAssembly';

import {
  extractPortAnchorsFromScene,
  getPortPhysicalCoordinates,
  registerDevicePortAnchors,
  TopologyLinkItem,
  unregisterDevicePortAnchors,
} from './RackCableLayer';
import {
  extractPowerInletAnchorsFromScene,
  registerDevicePowerInlets,
  registerDeviceV3Status,
  unregisterDevicePowerInlets,
  unregisterDeviceV3Status,
} from './RackInfrastructureLayer';
import { getRealisticFaceplateSilkscreenTexture } from './utils/textures';
import { useDisposeThree } from './utils/webgl';

export const STANDARD_U_HEIGHT_M = 0.04445;
export const HEIGHT_MISMATCH_TOLERANCE_U = 0.5;
export const HALF_WIDTH_OFFSET_M = 0.11;
export const HALF_WIDTH_OFFSET_DM = HALF_WIDTH_OFFSET_M * 10;
export const DUAL_FACE_CLEARANCE_MARGIN_M = 0.04;

/** Default cache-busting hashes for approved FRU modules (syncs with fru_catalog.json). */
export const DEFAULT_FRU_VERSIONS: Record<string, string> = {
  fru_cisco_nm8x: '08041697',
  fru_cisco_nm_blank: 'd48b6111',
  fru_cisco_c9400_sup: 'd243eecf',
  fru_cisco_c9400_lc48ux: 'c967157c',
  fru_cisco_c9400_lc48s: '3fe068db',
  fru_cisco_c9400_lc36cq: 'a8e463c9',
  fru_cisco_c9400_blank: '3071fed9',
  fru_cisco_c9400_psu: '1948c17a',
};

export type GlbMountReference = 'center_full_depth' | 'front_rail' | 'rear_rail' | string | null;

export interface GlbFocusZone {
  center: [number, number, number];
  face: 'front' | 'rear';
  distanceM: number;
}

export interface DeviceFocusZones {
  leds?: GlbFocusZone;
  ports?: GlbFocusZone;
  uplinks?: GlbFocusZone;
  psu?: GlbFocusZone;
}

export interface SlotAssignmentEntry {
  slot_id?: string;
  slot_number?: number;
  slot_kind?: string;
  asset_key?: string | null;
  fru_key?: string | null;
  asset_url?: string | null;
  asset_version?: string | null;
  asset_available?: boolean;
  available?: boolean;
  is_blank?: boolean;
  status?: string | null;
}

export interface GlbSlotAnchor {
  slotId: string;
  nodeName: string;
  slotKind: string;
  slotNumber?: number;
  connectionFace: 'front' | 'rear';
  defaultFruKey?: string;
  defaultFruVersion?: string;
  localPosition: [number, number, number];
  localQuaternion: [number, number, number, number];
  localScale: [number, number, number];
  localMatrix: THREE.Matrix4;
}

export interface GlbPlacementTransform {
  centerX: number;
  centerY: number;
  centerZ: number;
  localOffsetX: number;
  localOffsetZ: number;
  rotationY: number;
  scale: [number, number, number];
}

export interface ExtendedHardwareSensors {
  psu_status?: string;
  fan_status?: string;
  psu_modules?: Record<string, string>;
  fan_modules?: Record<string, string>;
  modules?: Record<string, string>;
}

const deviceFocusZonesRegistry = new Map<string, DeviceFocusZones>();

export function registerDeviceFocusZones(deviceId: string, zones: DeviceFocusZones | null): void {
  if (zones && Object.keys(zones).length > 0) {
    deviceFocusZonesRegistry.set(deviceId, zones);
  } else {
    deviceFocusZonesRegistry.delete(deviceId);
  }
}

export function getDeviceFocusZones(deviceId: string): DeviceFocusZones | null {
  return deviceFocusZonesRegistry.get(deviceId) || null;
}

export function clearDeviceFocusZonesRegistry(): void {
  deviceFocusZonesRegistry.clear();
}

export function readGlbExtras(obj: THREE.Object3D): Record<string, unknown> {
  const ud = obj.userData as Record<string, unknown> | undefined;
  if (!ud) return {};
  if (ud.extras && typeof ud.extras === 'object') {
    return { ...(ud.extras as Record<string, unknown>), ...ud };
  }
  return ud;
}

export function detectAssetSpecVersion(scene: THREE.Object3D): string | null {
  const extras = readGlbExtras(scene);
  if (extras.nexoraAssetSpec != null) {
    return String(extras.nexoraAssetSpec).trim();
  }
  for (const child of scene.children) {
    if (String(child.name || '').toUpperCase() === 'NEXORA_ASSET_ROOT') {
      const rootExtras = readGlbExtras(child);
      if (rootExtras.nexoraAssetSpec != null) {
        return String(rootExtras.nexoraAssetSpec).trim();
      }
    }
  }
  return null;
}

export function isNexoraV3Asset(scene: THREE.Object3D): boolean {
  const spec = detectAssetSpecVersion(scene);
  return Boolean(spec && spec.startsWith('3.'));
}

export function checkGlbHeightMismatch(params: {
  nativeHeightM: number;
  declaredHeightU?: number | null;
  deviceHeightU: number;
  toleranceU?: number;
}): { mismatched: boolean; nativeHeightU: number; declaredHeightU: number | null; deltaU: number } {
  const toleranceU = params.toleranceU ?? HEIGHT_MISMATCH_TOLERANCE_U;
  const nativeHeightU = params.nativeHeightM / STANDARD_U_HEIGHT_M;
  const declared = params.declaredHeightU != null && Number.isFinite(params.declaredHeightU) && params.declaredHeightU > 0
    ? params.declaredHeightU
    : null;
  const deltaNative = Math.abs(nativeHeightU - params.deviceHeightU);
  const deltaDeclared = declared != null ? Math.abs(declared - params.deviceHeightU) : 0;
  const deltaU = Math.max(deltaNative, deltaDeclared);
  return {
    mismatched: deltaU > toleranceU,
    nativeHeightU,
    declaredHeightU: declared,
    deltaU,
  };
}

export function checkDualFaceClearance(
  frontDepthM: number,
  rearDepthM: number,
  rackDepthMm = 1000,
  rackRailFaceZ?: number | null,
): { fits: boolean; clearanceM: number; maxCombinedDepthM: number } {
  const safeRackDepthMm = Number.isFinite(rackDepthMm) && rackDepthMm > 0 ? rackDepthMm : 1000;
  // Standard 1000mm rack has 0.840m rail-to-rail span; reserving 0.040m gives 0.800m (§2.3).
  // When per-rack GLB extras.railFaceZ is provided (0.420 / 0.510 / 0.360), span = 2 * railFaceZ.
  const railSpanM = rackRailFaceZ != null && Number.isFinite(rackRailFaceZ) && rackRailFaceZ > 0
    ? rackRailFaceZ * 2
    : safeRackDepthMm * 0.00084;
  const maxCombinedDepthM = Math.max(0.1, Number((railSpanM - DUAL_FACE_CLEARANCE_MARGIN_M).toFixed(4)));
  const combined = Math.max(0, frontDepthM) + Math.max(0, rearDepthM);
  const clearanceM = Number((railSpanM - combined).toFixed(4));
  return {
    fits: combined <= maxCombinedDepthM + 1e-6,
    clearanceM,
    maxCombinedDepthM,
  };
}

export function computeGlbPlacementTransform(params: {
  isV3: boolean;
  mountReference: GlbMountReference;
  railFaceZ: number;
  rackRailFaceZ?: number | null;
  nativeHeightM: number;
  width: number;
  height: number;
  depth: number;
  centerX?: number;
  centerY: number;
  centerZ: number;
  face: 'front' | 'rear';
  widthClass?: string | null;
  horizontalSlot?: 'left' | 'right' | 'center' | string | null;
  depthM?: number | null;
}): GlbPlacementTransform {
  const rotationY = params.face === 'rear' ? Math.PI : 0;
  const centerX = Number.isFinite(Number(params.centerX)) ? Number(params.centerX) : 0;
  const isHalfWidth = String(params.widthClass || '').trim().toLowerCase() === 'half_width';
  const slotNorm = String(params.horizontalSlot || '').trim().toLowerCase();
  const localOffsetX = centerX === 0 && isHalfWidth
    ? (slotNorm === 'left' ? -HALF_WIDTH_OFFSET_DM : slotNorm === 'right' ? HALF_WIDTH_OFFSET_DM : 0)
    : 0;
  const isRailMounted = params.mountReference === 'front_rail' || params.mountReference === 'rear_rail';
  if (params.isV3 || isRailMounted) {
    const dir = params.face === 'rear' ? -1 : 1;
    const hasExplicitRackRail = params.rackRailFaceZ != null && Number.isFinite(params.rackRailFaceZ) && params.rackRailFaceZ > 0;
    const targetRackRailZ = hasExplicitRackRail
      ? dir * (params.rackRailFaceZ as number) * 10
      : params.centerZ + dir * (params.depth / 2);
    const railFaceDm = Math.max(0, params.railFaceZ) * 10;
    const localOffsetZ = (targetRackRailZ - dir * railFaceDm) - params.centerZ;
    return {
      centerX,
      centerY: params.centerY,
      centerZ: params.centerZ,
      localOffsetX,
      localOffsetZ,
      rotationY,
      scale: [10, 10, 10],
    };
  }
  const sx = 10 * Math.max(0.2, params.width / 4.786);
  const sy = Math.max(0.2, params.height / Math.max(0.02, params.nativeHeightM));
  const sz = 10 * Math.max(0.2, params.depth / 8.4);
  return {
    centerX,
    centerY: params.centerY,
    centerZ: params.centerZ,
    localOffsetX,
    localOffsetZ: 0,
    rotationY,
    scale: [sx, sy, sz],
  };
}

export function transformGlbLocalToRackSpace(
  localPos: readonly [number, number, number],
  t: GlbPlacementTransform,
): [number, number, number] {
  const sx = localPos[0] * t.scale[0];
  const sy = localPos[1] * t.scale[1];
  const sz = localPos[2] * t.scale[2];
  const cosY = Math.cos(t.rotationY);
  const sinY = Math.sin(t.rotationY);
  return [
    t.centerX + t.localOffsetX + (sx * cosY + sz * sinY),
    t.centerY + sy,
    t.centerZ + t.localOffsetZ + (-sx * sinY + sz * cosY),
  ];
}

export function extractFocusZonesFromScene(
  scene: THREE.Object3D,
  transform: GlbPlacementTransform,
  deviceFace: 'front' | 'rear',
): DeviceFocusZones | null {
  const extras = readGlbExtras(scene);
  const raw = extras.focusZones;
  if (!raw || typeof raw !== 'object') return null;
  const rawMap = raw as Record<string, unknown>;
  const out: DeviceFocusZones = {};
  for (const key of ['leds', 'ports', 'uplinks', 'psu'] as const) {
    const entry = rawMap[key];
    if (!entry || typeof entry !== 'object') continue;
    const obj = entry as Record<string, unknown>;
    const center = obj.center;
    if (!Array.isArray(center) || center.length !== 3 || !center.every(n => typeof n === 'number' && Number.isFinite(n))) {
      continue;
    }
    const rawFace = String(obj.face || 'front').toLowerCase() === 'rear' ? 'rear' : 'front';
    const effectiveFace: 'front' | 'rear' = deviceFace === 'rear'
      ? (rawFace === 'front' ? 'rear' : 'front')
      : rawFace;
    const rawDist = Number(obj.distanceM);
    const distanceM = Number.isFinite(rawDist) && rawDist > 0 ? rawDist : 0.22;
    out[key] = {
      center: transformGlbLocalToRackSpace([center[0], center[1], center[2]], transform),
      face: effectiveFace,
      distanceM,
    };
  }
  return Object.keys(out).length > 0 ? out : null;
}

export function extractSlotAnchorsFromScene(root: THREE.Object3D): GlbSlotAnchor[] {
  root.updateMatrixWorld(true);
  const invRoot = new THREE.Matrix4().copy(root.matrixWorld).invert();
  const anchors: GlbSlotAnchor[] = [];
  root.traverse(obj => {
    const meta = readGlbExtras(obj);
    const componentType = String(meta.component_type || '').toLowerCase();
    const upper = String(obj.name || '').toUpperCase();
    if (!upper.endsWith('_ANCHOR') && componentType !== 'slot_anchor') return;
    if (/^(?:PORT_ANCHOR_|POWER_INLET_|STACK_PORT_)/.test(upper)) return;
    const isSlotAnchor = componentType === 'slot_anchor'
      || /^(?:SUB)?SLOT_.+_ANCHOR$/.test(upper)
      || /^(?:PSU|FAN|MPU|LPU|SFU|DRIVE_BAY|PCIE|BLADE|CTRL|NIC_BAY|CASSETTE|ODF_TRAY|PWR_MOD|BATT_SHELF|BATT_CELL)_.+_ANCHOR$/.test(upper);
    if (!isSlotAnchor) return;
    const slotId = String(meta.slot_id || obj.name.replace(/_ANCHOR$/i, '')).trim();
    const slotKind = String(meta.slot_kind || '').trim().toLowerCase();
    const slotNumber = Number.isFinite(Number(meta.slot_number)) ? Number(meta.slot_number) : undefined;
    const connectionFace: 'front' | 'rear' = String(meta.connection_face || '').toLowerCase() === 'rear' ? 'rear' : 'front';
    const defaultFruKey = typeof meta.default_fru_key === 'string' && meta.default_fru_key.trim()
      ? meta.default_fru_key.trim()
      : undefined;
    const defaultFruVersion = typeof meta.default_fru_version === 'string' && meta.default_fru_version.trim()
      ? meta.default_fru_version.trim()
      : (defaultFruKey ? DEFAULT_FRU_VERSIONS[defaultFruKey.replace(/\.glb$/i, '')] : undefined);
    const localMatrix = new THREE.Matrix4().multiplyMatrices(invRoot, obj.matrixWorld);
    const pos = new THREE.Vector3();
    const quat = new THREE.Quaternion();
    const scale = new THREE.Vector3();
    localMatrix.decompose(pos, quat, scale);
    anchors.push({
      slotId,
      nodeName: obj.name,
      slotKind,
      slotNumber,
      connectionFace,
      defaultFruKey,
      defaultFruVersion,
      localPosition: [pos.x, pos.y, pos.z],
      localQuaternion: [quat.x, quat.y, quat.z, quat.w],
      localScale: [scale.x, scale.y, scale.z],
      localMatrix,
    });
  });
  return anchors;
}

export function normalizeSlotKey(value: string): string {
  return value.toUpperCase().replace(/[^A-Z0-9]/g, '');
}

export function resolveFruUrlForAnchor(
  anchor: Pick<GlbSlotAnchor, 'slotId' | 'nodeName' | 'slotNumber' | 'defaultFruKey' | 'defaultFruVersion'>,
  slotAssignments?: Record<string, string | SlotAssignmentEntry | null> | SlotAssignmentEntry[] | null,
): string | null {
  const appendVersion = (url: string, version?: string | null): string => {
    if (!version || /[?&]v=/.test(url)) return url;
    return `${url}${url.includes('?') ? '&' : '?'}v=${encodeURIComponent(version)}`;
  };
  const keyToUrl = (keyOrUrl: string, version?: string | null): string | null => {
    const trimmed = keyOrUrl.trim();
    if (!trimmed) return null;
    const lower = trimmed.toLowerCase();
    if (lower === 'empty' || lower === 'none' || lower === 'unpopulated') return null;
    if (trimmed.startsWith('/') || /^https?:\/\//i.test(trimmed)) {
      const baseName = trimmed.split('?')[0].split('/').pop()?.replace(/\.glb$/i, '') || '';
      return appendVersion(trimmed, version || DEFAULT_FRU_VERSIONS[baseName]);
    }
    const clean = trimmed.replace(/\.glb$/i, '');
    return appendVersion(`/assets/3d/${clean}.glb`, version || DEFAULT_FRU_VERSIONS[clean]);
  };
  const defaultFallback = (): string | null => (
    anchor.defaultFruKey ? keyToUrl(anchor.defaultFruKey, anchor.defaultFruVersion) : null
  );
  const targetNorm = normalizeSlotKey(anchor.slotId);
  const nodeNorm = normalizeSlotKey(anchor.nodeName.replace(/_ANCHOR$/i, ''));
  let assigned: string | SlotAssignmentEntry | null | undefined;
  if (Array.isArray(slotAssignments)) {
    assigned = slotAssignments.find(entry => {
      if (!entry?.slot_id) return false;
      const entryNorm = normalizeSlotKey(entry.slot_id);
      return entryNorm === targetNorm || entryNorm === nodeNorm;
    });
  } else if (slotAssignments && typeof slotAssignments === 'object') {
    if (Object.prototype.hasOwnProperty.call(slotAssignments, anchor.slotId)) {
      assigned = slotAssignments[anchor.slotId];
    } else {
      const matchedKey = Object.keys(slotAssignments).find(k => {
        const kn = normalizeSlotKey(k);
        return kn === targetNorm || kn === nodeNorm || (anchor.slotNumber != null && kn === `SLOT${anchor.slotNumber}`);
      });
      if (matchedKey) assigned = slotAssignments[matchedKey];
    }
  }
  if (assigned !== undefined) {
    if (assigned === null) return null;
    if (typeof assigned === 'string') return keyToUrl(assigned);
    const hasExplicitAsset = Boolean(assigned.asset_url || assigned.asset_key || assigned.fru_key);
    if (!hasExplicitAsset && assigned.status === 'default_or_unknown') {
      return defaultFallback();
    }
    if (assigned.asset_available === false || assigned.available === false) return null;
    if (assigned.asset_url) return keyToUrl(assigned.asset_url, assigned.asset_version);
    const key = assigned.asset_key || assigned.fru_key;
    return key ? keyToUrl(key, assigned.asset_version) : null;
  }
  return defaultFallback();
}

function parseStatusLedMeta(objectName: string, meta: Record<string, unknown>, fallbackModuleId?: string): {
  channel: 'power' | 'system' | 'fan' | 'alarm' | 'disk';
  moduleId?: string;
} {
  const upper = objectName.toUpperCase();
  const explicitChannel = String(meta.led_channel || '').toLowerCase();
  let channel: 'power' | 'system' | 'fan' | 'alarm' | 'disk';
  if (explicitChannel === 'power' || explicitChannel === 'system' || explicitChannel === 'fan' || explicitChannel === 'alarm' || explicitChannel === 'disk') {
    channel = explicitChannel;
  } else if (/ALARM|ALM|FAULT/.test(upper)) {
    channel = 'alarm';
  } else if (/FAN/.test(upper)) {
    channel = 'fan';
  } else if (/POWER|PWR|PSU|AC[_ -]?OK/.test(upper)) {
    channel = 'power';
  } else if (/DISK|HDD|SSD|NVME|DRIVE/.test(upper)) {
    channel = 'disk';
  } else {
    channel = 'system';
  }
  let moduleId = typeof meta.module_id === 'string' && meta.module_id.trim() ? meta.module_id.trim() : undefined;
  if (!moduleId) {
    const match = upper.match(/^STATUS_LED_(?:PWR|POWER|FAN|DISK|SYS|SYSTEM|ALM|ALARM)_(.+)$/);
    if (match?.[1]) moduleId = match[1];
  }
  if (!moduleId && fallbackModuleId) moduleId = fallbackModuleId;
  return { channel, moduleId };
}

function resolveModuleSensorStatus(
  sensors: ExtendedHardwareSensors | null | undefined,
  channel: 'power' | 'fan',
  moduleId?: string,
): string | undefined {
  if (!sensors) return undefined;
  if (moduleId) {
    const targetNorm = normalizeSlotKey(moduleId);
    const map = channel === 'power'
      ? { ...(sensors.modules || {}), ...(sensors.psu_modules || {}) }
      : { ...(sensors.modules || {}), ...(sensors.fan_modules || {}) };
    const matched = Object.keys(map).find(k => normalizeSlotKey(k) === targetNorm);
    if (matched) return map[matched];
  }
  return channel === 'power' ? sensors.psu_status : sensors.fan_status;
}

interface RackGlbDeviceProps {
  deviceId: string;
  url: string;
  label: Pick<RackDeviceVM, 'vendor' | 'model' | 'name'>;
  width: number;
  height: number;
  depth: number;
  centerX?: number;
  centerY: number;
  centerZ: number;
  deviceHeightU: number;
  face: RackDeviceVM['face'];
  widthClass?: string;
  horizontalSlot?: string;
  depthMm?: number | null;
  rackRailFaceZ?: number | null;
  healthStatus: RackDeviceVM['healthStatus'];
  connectedPortNumbers: number[];
  hardwareSensors?: ExtendedHardwareSensors | null;
  slotAssignments?: Record<string, string | SlotAssignmentEntry | null> | SlotAssignmentEntry[] | null;
  onGlbMeta?: (url: string, meta: { isV3: boolean; heightMismatch: boolean }) => void;
}

type LedMaterial = THREE.Material & {emissive?: THREE.Color; emissiveIntensity?: number; color?: THREE.Color;};

interface AnimatedGlbLed {
  key: string;
  material: LedMaterial;
  channel: 'power' | 'system' | 'fan' | 'alarm' | 'disk' | 'port';
  moduleId?: string;
  portIndex?: number;
  connectionFace?: 'front' | 'rear';
  lane: 'primary' | 'secondary';
  connected: boolean;
  baseIntensity: number;
  baseOpacity: number;
  phase: number;
}

interface RackGlbSceneState {
  scene: THREE.Object3D;
  leds: AnimatedGlbLed[];
  nativeHeightM: number;
  isV3: boolean;
  declaredHeightU: number | null;
  mountReference: GlbMountReference;
  railFaceZ: number;
  widthClass: string | null;
  depthM: number | null;
  slotAnchors: GlbSlotAnchor[];
}

function collectAndCloneLeds(
  clonedScene: THREE.Object3D,
  face: RackDeviceVM['face'],
  connectedPorts: Set<number>,
  isV3: boolean,
  fallbackModuleId?: string,
): AnimatedGlbLed[] {
  const leds: AnimatedGlbLed[] = [];
  const seenNames = new Set<string>();
  let ledIndex = 0;
  clonedScene.traverse(object => {
    if (!(object instanceof THREE.Mesh)) return;
    const metadata = readGlbExtras(object);
    if (metadata.raycastSkip === true) {
      object.raycast = () => undefined;
    }
    const componentType = String(metadata?.component_type || '').toLowerCase();
    const objectName = String(object.name || '').toUpperCase();
    const isQsfpAssemblyPart = !isV3 && face === 'front' && /^PORT_QSFP_\d+(?:_|$)/.test(objectName) && componentType !== 'port_label';
    if (isQsfpAssemblyPart) {
      // Keep legacy v2 source labels/anchors, replacing solid cage with overlay.
      object.visible = false;
    }
    const sourceMaterials = Array.isArray(object.material) ? object.material : [object.material];
    const isStatusLed = componentType === 'status_led'
      || /^STATUS_LED_/.test(objectName)
      || /STATUS|POWER|SYSTEM|ALARM/.test(objectName)
      || sourceMaterials.some(material => /MAT_LED_(GREEN|BLUE|AMBER)/.test(String(material.name || '').toUpperCase()));
    const isPortLed = componentType === 'port_led'
      || /^PORT_LED_/.test(objectName)
      || (objectName.includes('LED') && !isStatusLed)
      || sourceMaterials.some(material => String(material.name || '').toUpperCase().includes('MAT_LED_PORT'));
    const rawPortIndex = Number(metadata?.port_index);
    const portIndex = Number.isFinite(rawPortIndex) ? rawPortIndex : undefined;
    const connectionFace = metadata?.connection_face === 'rear' ? 'rear' : metadata?.connection_face === 'front' ? 'front' : undefined;
    const statusMeta = parseStatusLedMeta(objectName, metadata, fallbackModuleId);
    const lane: AnimatedGlbLed['lane'] = /(?:^|[_-])B(?:$|[_-])/.test(objectName) ? 'secondary' : 'primary';
    const clonedMaterials = sourceMaterials.map((sourceMaterial, matIdx) => {
      const materialName = String(sourceMaterial.name || '').toUpperCase();
      const materialIsStatusLed = isStatusLed && (componentType === 'status_led' || /^STATUS_LED_/.test(objectName) || /MAT_LED_(GREEN|BLUE|AMBER)/.test(materialName) || !materialName);
      const materialIsPortLed = isPortLed && (componentType === 'port_led' || /^PORT_LED_/.test(objectName) || materialName.includes('MAT_LED_PORT') || !materialName);
      if (!materialIsStatusLed && !materialIsPortLed) return sourceMaterial;
      const material = sourceMaterial.clone() as LedMaterial;
      material.toneMapped = false;
      const uniqueKey = object.name && !seenNames.has(`${object.name}#${matIdx}`)
        ? `${object.name}#${matIdx}`
        : `${object.name || 'LED'}#${object.uuid}#${matIdx}`;
      seenNames.add(uniqueKey);
      leds.push({
        key: uniqueKey,
        material,
        channel: materialIsPortLed ? 'port' : statusMeta.channel,
        moduleId: materialIsPortLed ? undefined : statusMeta.moduleId,
        portIndex,
        connectionFace,
        lane,
        connected: materialIsPortLed
          && portIndex != null
          && connectedPorts.has(portIndex)
          && (!connectionFace || connectionFace === face),
        baseIntensity: material.emissive && typeof material.emissiveIntensity === 'number'
          ? Math.max(0.8, material.emissiveIntensity)
          : 1,
        baseOpacity: material.opacity,
        phase: ledIndex * 0.37,
      });
      ledIndex += 1;
      return material;
    });
    object.material = Array.isArray(object.material) ? clonedMaterials : clonedMaterials[0];
  });
  return leds;
}

function animateLedList(
  leds: AnimatedGlbLed[],
  time: number,
  healthStatus: RackDeviceVM['healthStatus'],
  hardwareSensors?: ExtendedHardwareSensors | null,
): void {
  leds.forEach(led => {
    let color = '#1f2937';
    let emissive = '#000000';
    let intensity = 0;
    if (led.channel === 'port') {
      if (led.connected) {
        const fastWave = Math.sin(time * 13.5 + led.phase * 3.1);
        const burstGate = Math.sin(time * 3.7 + led.phase * 1.9);
        const isPacketBurst = fastWave > -0.15 && burstGate > -0.35;
        if (led.lane === 'secondary') {
          color = isPacketBurst ? '#f59e0b' : '#3b2406';
          emissive = isPacketBurst ? '#d97706' : '#1f1203';
          intensity = isPacketBurst ? 1.35 : 0.15;
        } else {
          color = isPacketBurst ? '#00e632' : '#0a3a14';
          emissive = isPacketBurst ? '#00c428' : '#041f09';
          intensity = isPacketBurst ? 1.65 : 0.22;
        }
      }
    } else if (healthStatus !== 'offline') {
      if (led.channel === 'power') {
        const psuStatus = resolveModuleSensorStatus(hardwareSensors, 'power', led.moduleId);
        if (psuStatus === 'fault') {
          color = '#ff2424';
          emissive = '#dc2626';
          intensity = Math.sin(time * 9 + led.phase) > 0 ? 1.85 : 0.1;
        } else {
          const pulse = 0.5 + 0.5 * Math.sin(time * 2.4 + led.phase);
          color = '#00dc30';
          emissive = '#00b824';
          intensity = 1.25 + pulse * 0.45;
        }
      } else if (led.channel === 'fan') {
        const fanStatus = resolveModuleSensorStatus(hardwareSensors, 'fan', led.moduleId);
        if (fanStatus === 'fault' || healthStatus === 'critical') {
          color = '#ff2424';
          emissive = '#dc2626';
          intensity = Math.sin(time * 10 + led.phase) > 0 ? 1.85 : 0.1;
        } else if (healthStatus === 'warning') {
          color = '#ff9900';
          emissive = '#ea580c';
          intensity = Math.sin(time * 5 + led.phase) > 0 ? 1.65 : 0.1;
        } else {
          color = '#00cf2c';
          emissive = '#00a820';
          intensity = 1.3;
        }
      } else if (led.channel === 'disk') {
        if (healthStatus === 'critical') {
          color = '#ff2424';
          emissive = '#dc2626';
          intensity = Math.sin(time * 9 + led.phase) > 0 ? 1.75 : 0.1;
        } else {
          const activity = Math.sin(time * 7.5 + led.phase * 2.3) > 0.25;
          color = activity ? '#00e632' : '#0a3a14';
          emissive = activity ? '#00c428' : '#041f09';
          intensity = activity ? 1.4 : 0.2;
        }
      } else if (led.channel === 'system') {
        if (healthStatus === 'critical') {
          color = '#ff2424';
          emissive = '#dc2626';
          intensity = Math.sin(time * 9 + led.phase) > 0 ? 1.85 : 0.12;
        } else if (healthStatus === 'warning') {
          color = '#00dc30';
          emissive = '#00b824';
          intensity = Math.sin(time * 4.5 + led.phase) > 0 ? 1.6 : 0.18;
        } else if (healthStatus === 'healthy') {
          const heartbeatOn = Math.sin(time * 5.2 + led.phase) > -0.1;
          color = heartbeatOn ? '#00e632' : '#092e11';
          emissive = heartbeatOn ? '#00c428' : '#031807';
          intensity = heartbeatOn ? 1.7 : 0.12;
        } else {
          color = '#64748b';
          emissive = '#334155';
          intensity = 0.35 + Math.sin(time * 1.4 + led.phase) * 0.08;
        }
      } else if (healthStatus === 'critical') {
        color = '#ff1e1e';
        emissive = '#dc2626';
        intensity = Math.sin(time * 11 + led.phase) > 0 ? 1.95 : 0.08;
      } else if (healthStatus === 'warning') {
        color = '#ff9800';
        emissive = '#ea580c';
        intensity = Math.sin(time * 5.5 + led.phase) > 0 ? 1.75 : 0.08;
      }
    }
    if (led.material.color) led.material.color.set(color);
    if (led.material.emissive) led.material.emissive.set(emissive);
    if (typeof led.material.emissiveIntensity === 'number') {
      led.material.emissiveIntensity = intensity;
    } else if (led.material.color) {
      led.material.color.set(color);
      led.material.opacity = led.baseOpacity * (intensity > 0 ? 0.95 : 0.45);
    }
  });
}

interface RackFruGlbProps {
  deviceId: string;
  url: string;
  anchor: GlbSlotAnchor;
  hostTransform: GlbPlacementTransform;
  face: RackDeviceVM['face'];
  healthStatus: RackDeviceVM['healthStatus'];
  connectedPortsKey: string;
  hardwareSensors?: ExtendedHardwareSensors | null;
}

const RackFruGlb: React.FC<RackFruGlbProps> = ({
  deviceId,
  url,
  anchor,
  hostTransform,
  face,
  healthStatus,
  connectedPortsKey,
  hardwareSensors,
}) => {
  const { scene } = useGLTF(url);
  const lastLedTickRef = useRef(0);
  const fruState = React.useMemo(() => {
    const cloned = scene.clone(true);
    const connectedPorts = new Set(connectedPortsKey ? connectedPortsKey.split(',').map(Number).filter(Number.isFinite) : []);
    const leds = collectAndCloneLeds(cloned, face, connectedPorts, true, anchor.slotId);
    const portAnchors = extractPortAnchorsFromScene(cloned, { defaultSlot: anchor.slotNumber, defaultFace: anchor.connectionFace });
    const powerInlets = extractPowerInletAnchorsFromScene(cloned, { defaultPsuId: anchor.slotId });
    return { cloned, leds, portAnchors, powerInlets };
  }, [scene, face, connectedPortsKey, anchor.slotId, anchor.slotNumber, anchor.connectionFace]);
  useEffect(() => () => { fruState.leds.forEach(led => led.material.dispose()); }, [fruState]);
  useEffect(() => {
    const sourceKey = `fru:${anchor.slotId}`;
    const toHostLocal = (pt: [number, number, number]): [number, number, number] => {
      const v = new THREE.Vector3(...pt).applyMatrix4(anchor.localMatrix);
      return [v.x, v.y, v.z];
    };
    if (fruState.portAnchors.length > 0) {
      registerDevicePortAnchors(
        deviceId,
        fruState.portAnchors.map(a => ({
          key: a.key,
          name: a.name,
          slot: a.slot,
          subslot: a.subslot,
          portIndex: a.portIndex,
          stackPortId: a.stackPortId,
          media: a.media,
          connectionFace: a.connectionFace,
          position: transformGlbLocalToRackSpace(toHostLocal(a.localPosition), hostTransform),
          isQsfp: a.isQsfp,
          isStack: a.isStack,
        })),
        sourceKey,
      );
    }
    if (fruState.powerInlets.length > 0) {
      registerDevicePowerInlets(
        deviceId,
        fruState.powerInlets.map(a => ({
          psuId: a.psuId,
          feedPreference: a.feedPreference,
          position: transformGlbLocalToRackSpace(toHostLocal(a.localPosition), hostTransform),
        })),
        sourceKey,
      );
    }
    return () => {
      unregisterDevicePortAnchors(deviceId, sourceKey);
      unregisterDevicePowerInlets(deviceId, sourceKey);
    };
  }, [deviceId, anchor.slotId, anchor.localMatrix, hostTransform, fruState.portAnchors, fruState.powerInlets]);
  useFrame(({ clock }) => {
    const time = clock.getElapsedTime();
    if (time - lastLedTickRef.current < 0.065) return;
    lastLedTickRef.current = time;
    animateLedList(fruState.leds, time, healthStatus, hardwareSensors);
  });
  return (
    <primitive
      object={fruState.cloned}
      position={anchor.localPosition}
      quaternion={anchor.localQuaternion}
      scale={anchor.localScale}
    />
  );
};

const RackGlbDevice: React.FC<RackGlbDeviceProps> = ({
  deviceId,
  url,
  label,
  width,
  height,
  depth,
  centerX,
  centerY,
  centerZ,
  deviceHeightU,
  face,
  widthClass,
  horizontalSlot,
  depthMm,
  rackRailFaceZ,
  healthStatus,
  connectedPortNumbers,
  hardwareSensors,
  slotAssignments,
  onGlbMeta,
}) => {
  const { scene } = useGLTF(url);
  const lastLedTickRef = useRef(0);
  const connectedPortsKey = connectedPortNumbers.join(',');
  const sceneState = React.useMemo<RackGlbSceneState>(() => {
    const clonedScene = scene.clone(true);
    const extras = readGlbExtras(clonedScene);
    const isV3 = isNexoraV3Asset(clonedScene);
    const rawDeclaredU = Number(extras.heightU);
    const declaredHeightU = Number.isFinite(rawDeclaredU) && rawDeclaredU > 0 ? rawDeclaredU : null;
    const mountReference = typeof extras.mountReference === 'string' ? extras.mountReference.trim().toLowerCase() : null;
    const rawRailZ = Number(extras.railFaceZ);
    const railFaceZ = Number.isFinite(rawRailZ) && rawRailZ >= 0 ? rawRailZ : 0.42;
    const glbWidthClass = typeof extras.widthClass === 'string' && extras.widthClass.trim()
      ? extras.widthClass.trim().toLowerCase()
      : null;
    const dims = Array.isArray(extras.dimensionsM) && extras.dimensionsM.length === 3 ? extras.dimensionsM : null;
    const rawDepthM = dims ? Number(dims[2]) : Number.NaN;
    const depthM = Number.isFinite(rawDepthM) && rawDepthM > 0 ? rawDepthM : null;
    const connectedPorts = new Set(connectedPortsKey ? connectedPortsKey.split(',').map(Number).filter(Number.isFinite) : []);
    const leds = collectAndCloneLeds(clonedScene, face, connectedPorts, isV3);
    const slotAnchors = isV3 ? extractSlotAnchorsFromScene(clonedScene) : [];
    clonedScene.updateMatrixWorld(true);
    const nativeBox = new THREE.Box3().setFromObject(clonedScene);
    const nativeSize = new THREE.Vector3();
    nativeBox.getSize(nativeSize);
    const nativeHeightM = Number.isFinite(nativeSize.y) && nativeSize.y > 0.01 ? nativeSize.y : 0.04355;
    return { scene: clonedScene, leds, nativeHeightM, isV3, declaredHeightU, mountReference, railFaceZ, widthClass: glbWidthClass, depthM, slotAnchors };
  }, [scene, face, connectedPortsKey]);
  const heightCheck = React.useMemo(
    () => checkGlbHeightMismatch({
      nativeHeightM: sceneState.nativeHeightM,
      declaredHeightU: sceneState.declaredHeightU,
      deviceHeightU,
    }),
    [sceneState.nativeHeightM, sceneState.declaredHeightU, deviceHeightU],
  );
  const placement = React.useMemo(
    () => computeGlbPlacementTransform({
      isV3: sceneState.isV3,
      mountReference: sceneState.mountReference,
      railFaceZ: sceneState.railFaceZ,
      rackRailFaceZ,
      nativeHeightM: sceneState.nativeHeightM,
      width,
      height,
      depth,
      centerX,
      centerY,
      centerZ,
      face,
      widthClass: widthClass || sceneState.widthClass,
      horizontalSlot,
      depthM: sceneState.depthM ?? (depthMm != null && depthMm > 0 ? depthMm / 1000 : null),
    }),
    [sceneState.isV3, sceneState.mountReference, sceneState.railFaceZ, sceneState.nativeHeightM, sceneState.widthClass, sceneState.depthM, width, height, depth, centerX, centerY, centerZ, face, widthClass, horizontalSlot, depthMm, rackRailFaceZ],
  );
  const onGlbMetaRef = useRef(onGlbMeta);
  onGlbMetaRef.current = onGlbMeta;
  useEffect(() => {
    onGlbMetaRef.current?.(url, { isV3: sceneState.isV3, heightMismatch: heightCheck.mismatched });
  }, [url, sceneState.isV3, heightCheck.mismatched]);
  useEffect(() => () => {
    // Only dispose per-instance cloned LED materials; never dispose geometries or
    // non-LED materials that are shallow-shared with useGLTF's global cache.
    sceneState.leds.forEach((led) => { led.material.dispose(); });
  }, [sceneState]);
  useEffect(() => {
    if (heightCheck.mismatched) {
      unregisterDeviceV3Status(deviceId);
      unregisterDevicePortAnchors(deviceId, 'base');
      unregisterDevicePowerInlets(deviceId, 'base');
      registerDeviceFocusZones(deviceId, null);
      return;
    }
    registerDeviceV3Status(deviceId, sceneState.isV3);
    if (sceneState.isV3) {
      const portAnchors = extractPortAnchorsFromScene(sceneState.scene);
      if (portAnchors.length > 0) {
        registerDevicePortAnchors(
          deviceId,
          portAnchors.map(a => ({
            key: a.key,
            name: a.name,
            slot: a.slot,
            subslot: a.subslot,
            portIndex: a.portIndex,
            stackPortId: a.stackPortId,
            media: a.media,
            connectionFace: a.connectionFace,
            position: transformGlbLocalToRackSpace(a.localPosition, placement),
            isQsfp: a.isQsfp,
            isStack: a.isStack,
          })),
          'base',
        );
      } else {
        unregisterDevicePortAnchors(deviceId, 'base');
      }
      const powerInlets = extractPowerInletAnchorsFromScene(sceneState.scene);
      if (powerInlets.length > 0) {
        registerDevicePowerInlets(
          deviceId,
          powerInlets.map(a => ({
            psuId: a.psuId,
            feedPreference: a.feedPreference,
            position: transformGlbLocalToRackSpace(a.localPosition, placement),
          })),
          'base',
        );
      } else {
        unregisterDevicePowerInlets(deviceId, 'base');
      }
      registerDeviceFocusZones(deviceId, extractFocusZonesFromScene(sceneState.scene, placement, face));
    } else {
      unregisterDevicePortAnchors(deviceId, 'base');
      unregisterDevicePowerInlets(deviceId, 'base');
      registerDeviceFocusZones(deviceId, null);
    }
    return () => {
      unregisterDeviceV3Status(deviceId);
      unregisterDevicePortAnchors(deviceId, 'base');
      unregisterDevicePowerInlets(deviceId, 'base');
      registerDeviceFocusZones(deviceId, null);
    };
  }, [deviceId, sceneState, placement, face, heightCheck.mismatched]);
  useFrame(({ clock }) => {
    if (heightCheck.mismatched) return;
    const time = clock.getElapsedTime();
    // Throttle LED updates to ~15Hz to keep frame budget lean across dense racks
    if (time - lastLedTickRef.current < 0.065) return;
    lastLedTickRef.current = time;
    animateLedList(sceneState.leds, time, healthStatus, hardwareSensors);
  });
  // Model-local [x, y, z, width, height] in metres. Leave legacy GLBs
  // without a reserved nameplate untouched, including their existing labels.
  const plate: unknown = readGlbExtras(scene).rackvisionSilkscreen;
  const showLabel = face === 'front' && Array.isArray(plate) && plate.length === 5
    && plate.every(Number.isFinite) && plate[3] > 0 && plate[4] > 0;
  const ink = React.useMemo(() => showLabel
    ? getRealisticFaceplateSilkscreenTexture(label.vendor, label.model, label.name)
    : null, [showLabel, label.vendor, label.model, label.name]);
  if (heightCheck.mismatched) return null;
  return (
    <group position={[placement.localOffsetX, 0, placement.localOffsetZ]} rotation={[0, placement.rotationY, 0]} scale={placement.scale}>
      <primitive object={sceneState.scene} />
      {sceneState.slotAnchors.map(anchor => {
        const fruUrl = resolveFruUrlForAnchor(anchor, slotAssignments);
        if (!fruUrl) return null;
        return (
          <RackGlbErrorBoundary key={`${anchor.slotId}:${fruUrl}`} resetKey={fruUrl} fallback={null}>
            <React.Suspense fallback={null}>
              <RackFruGlb
                deviceId={deviceId}
                url={fruUrl}
                anchor={anchor}
                hostTransform={placement}
                face={face}
                healthStatus={healthStatus}
                connectedPortsKey={connectedPortsKey}
                hardwareSensors={hardwareSensors}
              />
            </React.Suspense>
          </RackGlbErrorBoundary>
        );
      })}
      {showLabel && ink && (
        <mesh position={[plate[0], plate[1], plate[2]]}>
          <planeGeometry args={[plate[3], plate[4]]} />
          <meshStandardMaterial map={ink} transparent depthWrite={false} roughness={0.68} />
        </mesh>
      )}
    </group>
  );
};

interface RackGlbErrorBoundaryProps { resetKey: string; fallback: React.ReactNode; children: React.ReactNode;}

interface RackGlbErrorBoundaryState { hasError: boolean;}

/** A bad optional GLB must not take down the complete rack scene. */
class RackGlbErrorBoundary extends React.Component<RackGlbErrorBoundaryProps, RackGlbErrorBoundaryState> {
  state: RackGlbErrorBoundaryState = { hasError: false };
  static getDerivedStateFromError(): RackGlbErrorBoundaryState {
    return { hasError: true };
  }
  componentDidUpdate(previousProps: RackGlbErrorBoundaryProps) {
    if (previousProps.resetKey !== this.props.resetKey && this.state.hasError) {
      this.setState({ hasError: false });
    }
  }
  render() {
    return this.state.hasError ? this.props.fallback : this.props.children;
  }
}

interface RackDeviceItemProps {
  device: RackDeviceVM;
  rackRailFaceZ?: number | null;
  isSelected: boolean;
  isPulledOut?: boolean;
  isAnySelected?: boolean;
  displayMode?: RackDisplayMode;
  links?: TopologyLinkItem[];
  onSelect: (deviceId: string) => void;
  onDoubleClick?: (device: RackDeviceVM, hitPoint?: { x: number; y: number; z: number }) => void;
  onHover?: (device: RackDeviceVM | null) => void;
}

const S6800_QSFP_PORTS = [49, 50, 51, 52, 53, 54] as const;

function isS6800Identity(device: RackDeviceVM): boolean {
  const identity = `${device.assetKey || ''} ${device.vendor || ''} ${device.model || ''}`.toLowerCase();
  return identity.includes('s6800') || identity.includes('s6850');
}

export const RackDeviceItem: React.FC<RackDeviceItemProps> = ({
  device,
  rackRailFaceZ,
  isSelected,
  isPulledOut = false,
  isAnySelected = false,
  displayMode = 'physical',
  links = [],
  onSelect,
  onDoubleClick,
  onHover
}) => {
  const [hovered, setHovered] = useState(false);
  const [glbMeta, setGlbMeta] = useState<{ url: string; isV3: boolean; heightMismatch: boolean } | null>(null);
  const groupRef = useRef<THREE.Group>(null);
  const { coordinates, role, vendor, model, face, healthStatus, metrics } = device;
  const rawUseGlb = Boolean(device.assetAvailable && device.assetUrl && (device.face === 'front' || device.face === 'rear'));
  const heightMismatched = Boolean(rawUseGlb && glbMeta && glbMeta.url === device.assetUrl && glbMeta.heightMismatch);
  const isLoadedV3 = Boolean(rawUseGlb && glbMeta && glbMeta.url === device.assetUrl && glbMeta.isV3);
  const isConfirmedLegacyV2 = Boolean(rawUseGlb && glbMeta && glbMeta.url === device.assetUrl && !glbMeta.isV3 && !glbMeta.heightMismatch);
  // The production GLB contains both front and rear assemblies. Disable it and
  // revert to the height-accurate procedural shell/faceplate when mismatched.
  const useGlbAsset = rawUseGlb && !heightMismatched;
  const handleGlbMeta = React.useCallback((url: string, meta: { isV3: boolean; heightMismatch: boolean }) => {
    setGlbMeta(prev => (prev && prev.url === url && prev.isV3 === meta.isV3 && prev.heightMismatch === meta.heightMismatch)
      ? prev
      : { url, ...meta });
  }, []);
  const deviceExtras = device as RackDeviceVM & {
    modularAssembly?: { slot_assignments?: Record<string, string | SlotAssignmentEntry | null> | SlotAssignmentEntry[] | null };
    modular_assembly?: { slot_assignments?: Record<string, string | SlotAssignmentEntry | null> | SlotAssignmentEntry[] | null };
  };
  const slotAssignments = deviceExtras.modularAssembly?.slot_assignments ?? deviceExtras.modular_assembly?.slot_assignments ?? null;
  const selectionBorderGeo = React.useMemo(() => {
    const box = new THREE.BoxGeometry(coordinates.width + 0.08, coordinates.height + 0.04, 0.04);
    const edges = new THREE.EdgesGeometry(box);
    box.dispose();
    return edges;
  }, [coordinates.width, coordinates.height]);
  useDisposeThree([selectionBorderGeo]);
  // RackVision v2 GLBs include native 3D QSFP28 & SFP+ cages with per-port LEDs;
  // disable the legacy procedural QSFP overlay that caused z-fighting/clipping.
  const showQsfpOverlay = false;
  const showSfpModules = useGlbAsset && face === 'front' && isS6800Identity(device);
  // Derive which ports physically have active cable connections
  const connectedPortNumbers = React.useMemo(() => {
    const ports: number[] = [];
    const devName = device.name.toUpperCase();
    const deviceIdentity = `${device.assetKey || ''} ${device.vendor || ''} ${device.model || ''}`.toLowerCase();
    const isS6800 = deviceIdentity.includes('s6800') || deviceIdentity.includes('s6850');
    const normalizePortNumber = (interfaceName: string) => {
      const match = interfaceName.match(/(\d+)$/);
      if (!match) return null;
      const rawPort = parseInt(match[1], 10);
      const isHighSpeedPort = /(?:qsfp|fge|hge|40ge|100ge|40g|100g|fortygig|hundredgig)/i.test(interfaceName);
      const normalizedPort = isHighSpeedPort && rawPort <= 8 ? 49 + rawPort - 1 : rawPort;
      return isS6800 ? Math.max(1, Math.min(56, normalizedPort)) : rawPort;
    };
    (links || []).forEach(l => {
      const isLocal = l.local_device_id === device.id || (l.local_device_name && l.local_device_name.toUpperCase() === devName);
      const isRemote = l.remote_device_id === device.id || (l.remote_device_name && l.remote_device_name.toUpperCase() === devName);
      if (isLocal) {
        const portNumber = normalizePortNumber(l.local_interface || '');
        if (portNumber != null) ports.push(portNumber);
      }
      if (isRemote) {
        const portNumber = normalizePortNumber(l.remote_interface || '');
        if (portNumber != null) ports.push(portNumber);
      }
    });
    // Also illuminate every real physical port with oper_status === 'up' from synced CMDB+SNMP profile
    const profilePorts = device.physicalPortProfile?.ports || [];
    const minPort = device.physicalPortProfile?.slots?.[0]?.min_port ?? 1;
    const isFirewallZeroBased = /(firewall|f10\d\d|secpath|usg)/.test(deviceIdentity) && minPort === 0;
    profilePorts.forEach(p => { if (p.oper_status === 'up') { const mapped = isFirewallZeroBased ? p.port + 1 : p.port; ports.push(mapped); } });
    return Array.from(new Set(ports));
  }, [device.assetKey, device.id, device.model, device.name, device.vendor, device.physicalPortProfile, links]);
  const connectedSfpModules = React.useMemo<Array<{ portNumber: number; media: SfpModuleMedia }>>(() => {
    if (!isS6800Identity(device)) return [];
    const modulePriority: Record<SfpModuleMedia, number> = { unknown: 0, copper: 1, dac: 2, fiber: 3, };
    const modules = new Map<number, SfpModuleMedia>();
    const normalizePortNumber = (interfaceName: string) => {
      const match = interfaceName.match(/(\d+)$/);
      if (!match) return null;
      const rawPort = parseInt(match[1], 10);
      const isCompactHighSpeed = /(?:qsfp|fge|hge|40ge|100ge|40g|100g|fortygig|hundredgig)/i.test(interfaceName);
      const normalizedPort = isCompactHighSpeed && rawPort <= 6 ? 49 + rawPort - 1 : rawPort;
      return Math.max(1, Math.min(54, normalizedPort));
    };
    const inferMedia = (link: TopologyLinkItem, interfaceName: string): SfpModuleMedia => {
      if (link.cable_type === 'fiber' || link.cable_type === 'dac' || link.cable_type === 'copper') {
        return link.cable_type;
      }
      if (/(sfp|xge|10ge|fge|hge|qsfp|40ge|100ge|forty|hundred)/i.test(interfaceName)) return 'fiber';
      if (/(dac)/i.test(interfaceName)) return 'dac';
      if (/(^|[^a-z])(ge|gigabit|ethernet)/i.test(interfaceName)) return 'copper';
      return 'unknown';
    };
    (links || []).forEach(link => {
      const endpoints: Array<{ interfaceName: string; belongsToDevice: boolean }> = [
        {
          interfaceName: link.local_interface || '',
          belongsToDevice: link.local_device_id === device.id
            || Boolean(link.local_device_name && link.local_device_name.toUpperCase() === device.name.toUpperCase()),
        },
        {
          interfaceName: link.remote_interface || '',
          belongsToDevice: link.remote_device_id === device.id
            || Boolean(link.remote_device_name && link.remote_device_name.toUpperCase() === device.name.toUpperCase()),
        },
      ];
      endpoints.forEach(({ interfaceName, belongsToDevice }) => {
        if (!belongsToDevice) return;
        const portNumber = normalizePortNumber(interfaceName);
        if (portNumber == null || portNumber > 48) return;
        const media = inferMedia(link, interfaceName);
        const previous = modules.get(portNumber);
        if (!previous || modulePriority[media] > modulePriority[previous]) modules.set(portNumber, media);
      });
    });
    return Array.from(modules.entries()) .sort(([left], [right]) => left - right) .map(([portNumber, media]) => ({ portNumber, media }));
  }, [device.id, device.name, device.assetKey, device.model, device.vendor, links]);
  const { invalidate } = useThree();
  useEffect(() => { invalidate(); }, [isPulledOut, invalidate]);
  // Smooth pull-out animation on selection / service maintenance mode (demand-safe)
  useFrame((state, delta) => {
    if (!groupRef.current) return;
    const targetZ = isPulledOut ? 3.2 : 0;
    if (Math.abs(groupRef.current.position.z - targetZ) < 0.002) {
      groupRef.current.position.z = targetZ;
      return;
    }
    groupRef.current.position.z = THREE.MathUtils.damp( groupRef.current.position.z, targetZ, 12, delta);
    state.invalidate();
  });
  const handleClick = (e: ThreeEvent<MouseEvent>) => { e.stopPropagation(); onSelect(device.id); };
  const handleDoubleClick = (e: ThreeEvent<MouseEvent>) => {
    e.stopPropagation();
    onSelect(device.id);
    if (onDoubleClick) {
      onDoubleClick(device, e.point ? { x: e.point.x, y: e.point.y, z: e.point.z } : undefined);
    }
  };
  const handlePointerOver = (e: ThreeEvent<PointerEvent>) => { e.stopPropagation(); setHovered(true); if (onHover) onHover(device); document.body.style.cursor = 'pointer'; };
  const handlePointerOut = (e: ThreeEvent<PointerEvent>) => { e.stopPropagation(); setHovered(false); if (onHover) onHover(null); document.body.style.cursor = 'auto'; };
  const renderProceduralFaceplate = () => {
    const normRole = (role || '').toLowerCase();
    if (normRole === 'switch') {
      return (
        <SwitchFaceplate
          width={coordinates.width}
          height={coordinates.height}
          depth={coordinates.depth}
          face={face}
          deviceName={device.name}
          vendor={vendor}
          model={model}
          heightU={device.heightU}
          healthStatus={healthStatus}
          connectedPortNumbers={connectedPortNumbers}
        />
      );
    }
    if (normRole === 'server' || normRole === 'storage') {
      return (
        <ServerFaceplate
          width={coordinates.width}
          height={coordinates.height}
          depth={coordinates.depth}
          face={face}
          deviceName={device.name}
          vendor={vendor}
          model={model}
          heightU={device.heightU}
          healthStatus={healthStatus}
        />
      );
    }
    if (normRole === 'patch_panel' || normRole === 'patch panel' || normRole === '配线架') {
      return (
        <PatchPanelFaceplate
          width={coordinates.width}
          height={coordinates.height}
          depth={coordinates.depth}
          face={face}
          deviceName={device.name}
          vendor={vendor}
          model={model}
          heightU={device.heightU}
          healthStatus={healthStatus}
          connectedPortNumbers={connectedPortNumbers}
        />
      );
    }
    return (
      <GenericFaceplate
        width={coordinates.width}
        height={coordinates.height}
        depth={coordinates.depth}
        face={face}
        deviceName={device.name}
        role={normRole}
        vendor={vendor}
        model={model}
        heightU={device.heightU}
        healthStatus={healthStatus}
      />
    );
  };
  const renderFaceplate = () => {
    if (useGlbAsset && device.assetUrl) {
      const fallback = renderProceduralFaceplate();
      return (
        <RackGlbErrorBoundary resetKey={device.assetUrl} fallback={fallback}>
          <React.Suspense fallback={fallback}>
            <group>
              <RackGlbDevice
                deviceId={device.id}
                url={device.assetUrl}
                label={device}
                width={coordinates.width}
                height={coordinates.height}
                depth={coordinates.depth}
                centerX={coordinates.centerX}
                centerY={coordinates.centerY}
                centerZ={coordinates.centerZ}
                deviceHeightU={device.heightU}
                face={face}
                widthClass={device.widthClass}
                horizontalSlot={device.horizontalSlot}
                depthMm={device.depthMm}
                rackRailFaceZ={rackRailFaceZ}
                healthStatus={healthStatus}
                connectedPortNumbers={connectedPortNumbers}
                hardwareSensors={device.physicalPortProfile?.hardware_sensors as ExtendedHardwareSensors | null | undefined}
                slotAssignments={slotAssignments}
                onGlbMeta={handleGlbMeta}
              />
              {/* Mask unused 4th QSFP column (ports 55-56) on legacy v2 54-port H3C S6850 only */}
              {face === 'front' && isS6800Identity(device) && isConfirmedLegacyV2 && !isLoadedV3 && (device.physicalPortProfile?.slots?.[0]?.max_port ?? 56) <= 54 && (
                <mesh position={[1.98, -0.02, coordinates.depth / 2 + 0.166]}>
                  <boxGeometry args={[0.34, 0.28, 0.022]} />
                  <meshStandardMaterial color="#cfd6df" roughness={0.32} metalness={0.72} />
                </mesh>
              )}
              {showSfpModules && connectedSfpModules.map(({ portNumber, media }) => {
                const port = getPortPhysicalCoordinates(`GE1/0/${portNumber}`, true, true);
                return (
                  <SfpModuleAssembly
                    key={`sfp-module-${portNumber}`}
                    x={port.x}
                    yOffset={port.yOffset}
                    frontZ={coordinates.depth / 2}
                    media={media}
                  />
                );
              })}
              {showQsfpOverlay && S6800_QSFP_PORTS.map(portNumber => (
                <QsfpPortAssembly
                  key={portNumber}
                  portNumber={portNumber}
                  x={getPortPhysicalCoordinates(`XGE1/0/${portNumber}`, true, true).x}
                  frontZ={coordinates.depth / 2}
                  connected={connectedPortNumbers.includes(portNumber)}
                />
              ))}
            </group>
          </React.Suspense>
        </RackGlbErrorBoundary>
      );
    }
    return renderProceduralFaceplate();
  };
  return (
    <group
      position={[coordinates.centerX ?? 0, coordinates.centerY, coordinates.centerZ]}
      onClick={handleClick}
      onDoubleClick={handleDoubleClick}
      onPointerOver={handlePointerOver}
      onPointerOut={handlePointerOut}
    >
      <group ref={groupRef}>
        {/* Expanded Invisible Hitbox for Instant Click Responsiveness */}
        <mesh position={[0, 0, 0]} onClick={handleClick} onDoubleClick={handleDoubleClick} onPointerOver={handlePointerOver} onPointerOut={handlePointerOut} >
          <boxGeometry args={[coordinates.width + 0.2, coordinates.height + 0.05, coordinates.depth + 0.3]} />
          <meshBasicMaterial transparent opacity={0} depthWrite={false} />
        </mesh>
        {!useGlbAsset && (
          <ProceduralChassis
            width={coordinates.width}
            height={coordinates.height}
            depth={coordinates.depth}
            healthStatus={healthStatus}
            role={role}
            ratedPowerWatts={metrics.ratedPowerWatts}
            displayMode={displayMode}
            selected={isSelected}
            isPulledOut={isPulledOut}
            isAnySelected={isAnySelected}
          />
        )}
        {renderFaceplate()}
        {(isSelected || hovered) && (
          <lineSegments geometry={selectionBorderGeo} position={[0, 0, (face === 'rear' ? -1 : 1) * (coordinates.depth / 2 + 0.16)]} >
            <lineBasicMaterial color={isSelected ? '#22d3ee' : '#38bdf8'} transparent opacity={isSelected ? 0.95 : 0.55} />
          </lineSegments>
        )}
        {useGlbAsset && displayMode !== 'physical' && (() => {
          let tint = '#22c55e';
          if (displayMode === 'health') {
            tint = healthStatus === 'critical' ? '#ef4444'
              : healthStatus === 'warning' ? '#f59e0b'
              : healthStatus === 'offline' ? '#64748b'
              : healthStatus === 'unknown' ? '#94a3b8'
              : '#10b981';
          } else if (displayMode === 'role') {
            const r = (role || '').toLowerCase();
            tint = r.includes('firewall') ? '#f43f5e'
              : r.includes('wireless') || r === 'ac' ? '#22d3ee'
              : r.includes('core') || r.includes('spine') ? '#a855f7'
              : r.includes('server') || r.includes('storage') ? '#10b981'
              : '#3b82f6';
          } else if (displayMode === 'power') {
            const w = metrics.ratedPowerWatts || 0;
            tint = w >= 600 ? '#ef4444' : w >= 250 ? '#f59e0b' : w > 0 ? '#10b981' : '#64748b';
          }
          const faceDir = face === 'rear' ? -1 : 1;
          return (
            <group>
              <mesh position={[0, 0, 0]}>
                <boxGeometry args={[coordinates.width + 0.04, coordinates.height + 0.015, coordinates.depth + 0.18]} />
                <meshBasicMaterial color={tint} transparent opacity={0.22} depthWrite={false} />
              </mesh>
              <mesh position={[0, coordinates.height / 2 - 0.018, faceDir * (coordinates.depth / 2 + 0.158)]}>
                <boxGeometry args={[coordinates.width - 0.36, 0.026, 0.016]} />
                <meshBasicMaterial color={tint} toneMapped={false} />
              </mesh>
            </group>
          );
        })()}
      </group>
    </group>
  );
};

