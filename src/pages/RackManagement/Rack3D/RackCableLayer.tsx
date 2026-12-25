import React, { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import * as THREE from 'three';
import { useFrame } from '@react-three/fiber';
import { Html } from '@react-three/drei';
import { RackVM, RackDeviceVM } from '../types';
import { RACK_INNER_WIDTH } from '../adapters/rackViewModel';
import { resolveHardwareFaceplateSpec, resolveSlotPortCoordinates } from './deviceSlotSpec';

export type CableMode = 'select' | 'all' | 'off';

export interface PortAnchorEntry {
  key: string;
  name: string;
  slot?: number;
  subslot?: number;
  portIndex?: number;
  stackPortId?: string;
  media?: string;
  connectionFace?: 'front' | 'rear';
  position: [number, number, number];
  isQsfp: boolean;
  isStack: boolean;
}

export interface LocalPortAnchorEntry extends Omit<PortAnchorEntry, 'position'> {
  localPosition: [number, number, number];
}

const devicePortAnchorRegistry = new Map<string, PortAnchorEntry[]>();
const portAnchorListeners = new Set<() => void>();
let portAnchorRegistryVersion = 0;

function notifyPortAnchorRegistry(): void {
  portAnchorRegistryVersion += 1;
  portAnchorListeners.forEach(listener => listener());
}

function subscribePortAnchorRegistry(listener: () => void): () => void {
  portAnchorListeners.add(listener);
  return () => { portAnchorListeners.delete(listener); };
}

function getPortAnchorRegistryVersion(): number {
  return portAnchorRegistryVersion;
}

export function registerDevicePortAnchors(deviceId: string, anchors: PortAnchorEntry[], sourceKey = 'base'): void {
  const prefix = `${sourceKey}::`;
  const existing = (devicePortAnchorRegistry.get(deviceId) || []).filter(item => !item.key.startsWith(prefix));
  const tagged = anchors.map(item => ({ ...item, key: `${prefix}${item.key}` }));
  const next = [...existing, ...tagged];
  if (next.length > 0) devicePortAnchorRegistry.set(deviceId, next);
  else devicePortAnchorRegistry.delete(deviceId);
  notifyPortAnchorRegistry();
}

export function unregisterDevicePortAnchors(deviceId: string, sourceKey?: string): void {
  if (!sourceKey) {
    if (devicePortAnchorRegistry.delete(deviceId)) notifyPortAnchorRegistry();
    return;
  }
  const prev = devicePortAnchorRegistry.get(deviceId);
  if (!prev) return;
  const prefix = `${sourceKey}::`;
  const next = prev.filter(item => !item.key.startsWith(prefix));
  if (next.length === prev.length) return;
  if (next.length > 0) devicePortAnchorRegistry.set(deviceId, next);
  else devicePortAnchorRegistry.delete(deviceId);
  notifyPortAnchorRegistry();
}

export function getDevicePortAnchors(deviceId: string): PortAnchorEntry[] {
  return devicePortAnchorRegistry.get(deviceId) || [];
}

export function clearPortAnchorRegistry(): void {
  devicePortAnchorRegistry.clear();
  notifyPortAnchorRegistry();
}

export function extractPortAnchorsFromScene(
  root: THREE.Object3D,
  options?: { defaultSlot?: number; defaultFace?: 'front' | 'rear' },
): LocalPortAnchorEntry[] {
  root.updateMatrixWorld(true);
  const invRoot = new THREE.Matrix4().copy(root.matrixWorld).invert();
  const anchors: LocalPortAnchorEntry[] = [];
  root.traverse(obj => {
    const ud = obj.userData as Record<string, unknown> | undefined;
    const meta = ud?.extras && typeof ud.extras === 'object' ? (ud.extras as Record<string, unknown>) : (ud || {});
    const componentType = String(meta.component_type || ud?.component_type || '').toLowerCase();
    const upper = String(obj.name || '').toUpperCase();
    const isStack = componentType === 'stack_port_anchor' || /^STACK_PORT_.+_ANCHOR$/.test(upper) || String(meta.media || '').toLowerCase() === 'stack_dedicated';
    const isPort = componentType === 'port_anchor' || /^PORT_ANCHOR_/.test(upper);
    if (!isStack && !isPort) return;
    const relPos = new THREE.Vector3().setFromMatrixPosition(obj.matrixWorld).applyMatrix4(invRoot);
    const rawMedia = meta.media != null ? String(meta.media).toLowerCase() : undefined;
    const rawFace = String(meta.connection_face || ud?.connection_face || '').toLowerCase();
    let connectionFace: 'front' | 'rear' | undefined = rawFace === 'rear' ? 'rear' : rawFace === 'front' ? 'front' : undefined;
    if (!connectionFace) {
      if (upper.includes('_REAR_')) connectionFace = 'rear';
      else if (upper.includes('_FRONT_')) connectionFace = 'front';
      else if (isStack) connectionFace = 'rear';
      else connectionFace = options?.defaultFace;
    }
    let slot = Number.isFinite(Number(meta.slot)) ? Number(meta.slot) : undefined;
    let subslot = Number.isFinite(Number(meta.subslot)) ? Number(meta.subslot) : undefined;
    let portIndex = Number.isFinite(Number(meta.port_index)) ? Number(meta.port_index) : undefined;
    let stackPortId: string | undefined;
    if (isStack) {
      const stackMatch = upper.match(/^STACK_PORT_(.+)_ANCHOR$/);
      stackPortId = String(meta.stack_port_id || stackMatch?.[1] || `${anchors.length + 1}`).trim();
      const numMatch = stackPortId.match(/(\d+)$/);
      if (portIndex == null && numMatch) portIndex = parseInt(numMatch[1], 10);
    } else {
      const nameMatch = upper.match(/^PORT_ANCHOR_(?:FRONT|REAR)_S?(\d+)_P?(\d+)$/);
      if (nameMatch) {
        if (slot == null) slot = parseInt(nameMatch[1], 10);
        if (portIndex == null) portIndex = parseInt(nameMatch[2], 10);
      } else {
        const trailing = upper.match(/_(\d+)$/);
        if (portIndex == null && trailing) portIndex = parseInt(trailing[1], 10);
      }
      if (slot == null) slot = options?.defaultSlot;
    }
    const isQsfp = Boolean(
      (rawMedia && /(?:qsfp|osfp)/i.test(rawMedia)) || /(?:QSFP|OSFP)/i.test(upper),
    );
    anchors.push({
      key: `${obj.name || 'anchor'}#${obj.uuid}`,
      name: obj.name || '',
      slot,
      subslot,
      portIndex,
      stackPortId,
      media: rawMedia,
      connectionFace,
      localPosition: [relPos.x, relPos.y, relPos.z],
      isQsfp,
      isStack,
    });
  });
  return anchors;
}

export function lookupPortAnchorForInterface(
  anchors: PortAnchorEntry[],
  interfaceName: string,
  face?: 'front' | 'rear',
): PortAnchorEntry | null {
  if (!anchors.length) return null;
  const raw = String(interfaceName || '').trim();
  const stackMatch = raw.match(/stack[-_ ]?(?:wise|port)?[-_ ]?(\d+)$/i);
  if (stackMatch) {
    const num = parseInt(stackMatch[1], 10);
    const byId = anchors.find(a => a.isStack && (a.stackPortId === String(num) || a.portIndex === num));
    if (byId) return byId;
  }
  const slotPortMatch = raw.match(/(\d+)\/\d+\/(\d+)$/);
  const trailingMatch = raw.match(/(\d+)$/);
  if (!trailingMatch) return null;
  const slot = slotPortMatch ? parseInt(slotPortMatch[1], 10) : undefined;
  const portNum = parseInt(trailingMatch[1], 10);
  const isHighSpeed = /(?:qsfp|fge|hge|40ge|100ge|40g|100g|fortygig|hundredgig)/i.test(raw);
  const faceMatches = (a: PortAnchorEntry) => !face || !a.connectionFace || a.connectionFace === face;
  const nonStack = anchors.filter(a => !a.isStack);
  if (slot != null) {
    const exact = nonStack.find(a => a.slot === slot && a.portIndex === portNum && faceMatches(a));
    if (exact) return exact;
  }
  const byPortFace = nonStack.find(a => a.portIndex === portNum && faceMatches(a));
  if (byPortFace) return byPortFace;
  if (isHighSpeed && portNum <= 8) {
    const shifted = 49 + portNum - 1;
    const byShifted = nonStack.find(a => a.portIndex === shifted && faceMatches(a));
    if (byShifted) return byShifted;
  }
  return null;
}

export interface TopologyLinkItem {
  id: string;
  local_device_id: string;
  local_device_name?: string;
  local_interface: string;
  remote_device_id?: string;
  remote_device_name?: string;
  remote_interface: string;
  speed_mbps?: number;
  status: 'up' | 'down' | 'degraded' | 'stale' | 'unknown';
  cable_type?: 'fiber' | 'dac' | 'copper';
  link_kind?: 'physical' | 'aggregation' | string;
  member_index?: number;
  member_count?: number;
  aggregation_name?: string;
  discovery_source?: string;
  aggregation_protocol?: string;
  /**
   * A visual-only fallback used when a rack has no topology rows yet. It is
   * deliberately marked so the UI can explain that these are not CMDB links.
   */
  is_preview?: boolean;
}

interface RackCableLayerProps { rackVM: RackVM; selectedDeviceId?: string | null; cableMode: CableMode; links?: TopologyLinkItem[]; showPreviewWhenEmpty?: boolean;}

const _cableParticlePos = new THREE.Vector3();

/** Animated Glowing Data Traffic Pulse along the cable curve (zero per-frame alloc) */
const CableTrafficParticle: React.FC<{
  curve: THREE.Curve<THREE.Vector3>;
  isFiber: boolean;
  speed?: number;
  offset?: number;
}> = React.memo(({ curve, isFiber, speed = 0.35, offset = 0 }) => {
  const meshRef = useRef<THREE.Mesh>(null);
  useFrame(({ clock }) => {
    if (!meshRef.current) return;
    const progress = ((clock.elapsedTime * speed) + offset) % 1.0;
    curve.getPointAt(progress, _cableParticlePos);
    meshRef.current.position.copy(_cableParticlePos);
  });
  return (
    <mesh ref={meshRef}>
      <sphereGeometry args={[isFiber ? 0.014 : 0.017, 8, 8]} />
      <meshStandardMaterial color={isFiber ? '#4b88bc' : '#d1a021'} emissive={isFiber ? '#2e6499' : '#8f6814'} emissiveIntensity={1.6} roughness={0.1} toneMapped={false} />
    </mesh>
  );
});

const RackCableTube: React.FC<{
  curve: THREE.Curve<THREE.Vector3>;
  radius: number;
  color: string;
  emissiveColor: string;
  emissiveIntensity: number;
  opacity?: number;
}> = React.memo(({ curve, radius, color, emissiveColor, emissiveIntensity, opacity = 1 }) => {
  const geometry = useMemo( () => new THREE.TubeGeometry(curve, 36, radius, 8, false), [curve, radius], );
  useEffect(() => () => geometry.dispose(), [geometry]);
  return (
    <mesh geometry={geometry} renderOrder={10}>
      <meshStandardMaterial
        color={color}
        roughness={0.3}
        metalness={0.5}
        emissive={emissiveColor}
        emissiveIntensity={emissiveIntensity}
        toneMapped={false}
        transparent={opacity < 1}
        opacity={opacity}
      />
    </mesh>
  );
});

/**
 * A slim horizontal cable-management finger below each populated device.
 * Real racks hide the first bend behind this lip; keeping it as a dark,
 * non-emissive piece also gives the coloured cords a clean contrast line.
 */
const RackCableManagerRail: React.FC<{width: number; y: number; z: number;}> = ({ width, y, z }) => (
  <group position={[0, y, z]} renderOrder={4}>
    <mesh position={[0, 0, -0.012]} renderOrder={4}> <boxGeometry args={[width, 0.07, 0.07]} /> <meshStandardMaterial color="#0a1118" roughness={0.48} metalness={0.72} /> </mesh>
    <mesh position={[0, 0.037, 0.018]} renderOrder={5}>
      <boxGeometry args={[Math.max(0.2, width - 0.08), 0.012, 0.018]} />
      <meshStandardMaterial color="#3b4a56" roughness={0.36} metalness={0.78} />
    </mesh>
  </group>
);

interface RackCableSideRacewayProps { sideSign: -1 | 1; x: number; yMin: number; yMax: number; z: number;}

/**
 * Narrow vertical raceway and mechanical tie points for the real cable
 * bundle.  The raceway sits behind the coloured tubes; the dark straps cross
 * the bundle at sparse intervals just like the hook-and-loop ties in the
 * reference cabinet photo.
 */
const RackCableSideRaceway: React.FC<RackCableSideRacewayProps> = ({sideSign, x, yMin, yMax, z,}) => {
  const padding = 0.22;
  const span = Math.max(0.42, yMax - yMin + padding * 2);
  const centerY = (yMin + yMax) / 2;
  const tieCount = Math.max(2, Math.min(8, Math.ceil(span / 0.8)));
  const ties = Array.from({ length: tieCount }, (_, index) => {
    const ratio = tieCount === 1 ? 0.5 : index / (tieCount - 1);
    return centerY - (span / 2 - padding) + ratio * (span - padding * 2);
  });
  return (
    <group position={[0, 0, 0]} renderOrder={4}>
      <mesh position={[x, centerY, z - 0.08]} renderOrder={4}>
        <boxGeometry args={[0.13, span, 0.13]} />
        <meshStandardMaterial color="#0a1118" roughness={0.5} metalness={0.72} />
      </mesh>
      <mesh position={[x - sideSign * 0.054, centerY, z - 0.006]} renderOrder={5}>
        <boxGeometry args={[0.014, span - 0.06, 0.018]} />
        <meshStandardMaterial color="#344754" roughness={0.34} metalness={0.76} />
      </mesh>
      {ties.map((tieY, index) => (
        <group key={`raceway-tie-${sideSign}-${index}`} position={[x, tieY, z + 0.012]} renderOrder={7}>
          <mesh> <boxGeometry args={[0.34, 0.026, 0.15]} /> <meshStandardMaterial color="#05090d" roughness={0.56} metalness={0.62} /> </mesh>
          <mesh position={[sideSign * 0.08, 0, 0.01]}>
            <boxGeometry args={[0.018, 0.034, 0.016]} />
            <meshStandardMaterial color="#677985" roughness={0.32} metalness={0.82} />
          </mesh>
        </group>
      ))}
    </group>
  );
};

// The rack assets leave a small EIA-310 seam between adjacent 1U devices.
// Keeping the visible tray run inside that seam is what lets every device
// retain a readable cable path without painting a line over the next
// faceplate.  The value is intentionally below the 20 mm nominal gap so the
// tube radius still has a little breathing room at rack-wide zoom.
const CABLE_SEAM_INSET = 0.006;

const RackCablePlug: React.FC<{
  position: THREE.Vector3;
  color: string;
  isQsfp: boolean;
  isFiber: boolean;
  opacity?: number;
  hovered?: boolean;
}> = ({ position, color, isQsfp, isFiber, opacity = 1, hovered = false }) => {
  const width = isQsfp ? 0.118 : 0.072;
  const height = isQsfp ? 0.078 : 0.048;
  return (
    <group position={position} renderOrder={12}>
      {/* Crisp neon highlight collar when hovering an individual plugged port */}
      {hovered && (
        <mesh position={[0, 0, 0.004]}> <boxGeometry args={[width + 0.042, height + 0.038, 0.022]} /> <meshBasicMaterial color="#22d3ee" wireframe toneMapped={false} /> </mesh>
      )}
      {/* Machined zinc-alloy transceiver housing with realistic pull-tab bail & duplex LC sleeves */}
      <mesh position={[0, 0, -0.014]}>
        <boxGeometry args={[width, height, isQsfp ? 0.046 : 0.036]} />
        <meshStandardMaterial color="#334155" roughness={0.26} metalness={0.82} transparent={opacity < 1} opacity={opacity} />
      </mesh>
      {/* Transceiver pull-tab bail (blue/cyan for optical SFP28, orange/gold ribbon for QSFP28) */}
      <mesh position={[0, -height * 0.36, 0.014]}>
        <boxGeometry args={[width * 0.72, isQsfp ? 0.012 : 0.008, 0.018]} />
        <meshStandardMaterial color={isQsfp ? '#f59e0b' : isFiber ? '#0ea5e9' : '#94a3b8'} roughness={0.25} metalness={0.45} transparent={opacity < 1} opacity={opacity} />
      </mesh>
      {(!isFiber || isQsfp) && (
        <mesh position={[0, 0.004, 0.010]}>
          <boxGeometry args={[width * 0.56, isQsfp ? 0.012 : 0.008, 0.008]} />
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={0.24}
            roughness={0.22}
            metalness={0.48}
            toneMapped={false}
            transparent={opacity < 1}
            opacity={opacity}
          />
        </mesh>
      )}
      {isFiber && !isQsfp ? (
        [-0.012, 0.012].map(fiberOffset => (
          <group key={fiberOffset}>
            {/* White/ivory duplex LC clip sleeve */}
            <mesh position={[fiberOffset, 0.003, 0.015]}>
              <boxGeometry args={[0.013, 0.016, 0.022]} />
              <meshStandardMaterial color="#e2e8f0" roughness={0.35} metalness={0.15} transparent={opacity < 1} opacity={opacity} />
            </mesh>
            {/* Strain-relief boot */}
            <mesh position={[fiberOffset, 0.002, 0.040]} rotation={[Math.PI / 2, 0, 0]}>
              <cylinderGeometry args={[0.0045, 0.0055, 0.056, 8]} />
              <meshStandardMaterial
                color={color}
                emissive={color}
                emissiveIntensity={0.58}
                roughness={0.24}
                metalness={0.28}
                toneMapped={false}
                transparent={opacity < 1}
                opacity={opacity}
              />
            </mesh>
          </group>
        ))
      ) : (
        <mesh position={[0, 0, 0.036]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry args={[isQsfp ? 0.015 : 0.010, isQsfp ? 0.018 : 0.013, 0.054, 8]} />
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={0.55}
            roughness={0.26}
            metalness={0.35}
            toneMapped={false}
            transparent={opacity < 1}
            opacity={opacity}
          />
        </mesh>
      )}
    </group>
  );
};

function compactInterfaceLabel(value: string): string {
  return String(value || '') .replace(/^Ten-GigabitEthernet/i, 'XGE') .replace(/^FortyGigE/i, 'FGE') .replace(/^HundredGigE/i, 'HGE') .replace(/^GigabitEthernet/i, 'GE')
    .replace(/^FastEthernet/i, 'FE')
    .slice(0, 18);
}

function getS6800PortNumber(interfaceName: string): number {
  const name = String(interfaceName || '').toLowerCase().trim();
  const trailingNumber = name.match(/(\d+)$/);
  const rawPort = trailingNumber ? parseInt(trailingNumber[1], 10) : 1;
  const isCompactHighSpeed = /(?:qsfp|fge|hge|40ge|100ge|40g|100g|fortygig|hundredgig)/i.test(name);
  const normalizedPort = isCompactHighSpeed && rawPort <= 6 ? 49 + rawPort - 1 : rawPort;
  return Math.max(1, Math.min(54, normalizedPort));
}

function isS6800QsfpInterface(interfaceName: string, isS6800: boolean): boolean {
  if (!isS6800) return /(?:qsfp|40g|100g|fge|hge|forty|hundred)/i.test(interfaceName);
  return getS6800PortNumber(interfaceName) >= 49;
}

export function getPortConnectorOffset(interfaceName: string, isS6800: boolean): number {
  if (isS6800QsfpInterface(interfaceName, isS6800)) return 0.165;
  const name = String(interfaceName || '').toLowerCase();
  if (isS6800 && getS6800PortNumber(interfaceName) <= 48) return 0.155;
  if (/(?:sfp|10ge|25ge|xge)/i.test(name)) return 0.155;
  return 0.145;
}

interface CableLaneOffset { source: number; target: number;}

/**
 * Give each endpoint a small deterministic lane. The offset is only applied
 * after the physical port lead, so the line still lands on the exact port but
 * the bundle fans out cleanly before entering the vertical raceway.
 */
function buildCableLaneOffsets(links: TopologyLinkItem[]): Map<string, CableLaneOffset> {
  const endpointGroups = new Map<string, Array<{ id: string; interfaceName: string; memberIndex?: number }>>();
  links.forEach(link => {
    const sourceKey = `source:${link.local_device_id || link.local_device_name || ''}`;
    const targetKey = `target:${link.remote_device_id || link.remote_device_name || ''}`;
    endpointGroups.set(sourceKey, [ ...(endpointGroups.get(sourceKey) || []), { id: link.id, interfaceName: link.local_interface, memberIndex: link.member_index }, ]);
    if (link.remote_device_id || link.remote_device_name) {
      endpointGroups.set(targetKey, [ ...(endpointGroups.get(targetKey) || []), { id: link.id, interfaceName: link.remote_interface, memberIndex: link.member_index }, ]);
    }
  });
  const offsets = new Map<string, CableLaneOffset>();
  // Assign each side explicitly so source and target bundles can be fanned out
  // independently even when a link connects two devices with different port
  // densities.
  endpointGroups.forEach((items, groupKey) => {
    const side = groupKey.startsWith('source:') ? 'source' : 'target';
    const sorted = [...items].sort((left, right) => {
      const memberOrder = (left.memberIndex ?? Number.MAX_SAFE_INTEGER) - (right.memberIndex ?? Number.MAX_SAFE_INTEGER);
      return memberOrder || left.interfaceName.localeCompare(right.interfaceName);
    });
    const spacing = Math.min(0.06, 0.42 / Math.max(1, sorted.length - 1));
    sorted.forEach((item, index) => {
      const current = offsets.get(item.id) || { source: 0, target: 0 };
      current[side] = (index - (sorted.length - 1) / 2) * spacing;
      offsets.set(item.id, current);
    });
  });
  return offsets;
}

/**
 * Calculate precise 3D physical port X and Y coordinates on the switch faceplate
 * based on authentic 3-module enterprise panel layout.
 */
export function getPortPhysicalCoordinates(
  interfaceName: string,
  is48Port = true,
  isS6800 = false,
  deviceRole?: string,
  deviceWidth?: number,
): { x: number; yOffset: number } {
  const name = (interfaceName || '').toLowerCase().trim();
  const trailingNumber = name.match(/(\d+)$/);
  // Passive CAT6 patch panels use a full-width 12x2 keystone field.  Keep
  // their endpoint mapping separate from a switch's compact business-port
  // bank so a future patch-panel link lands on the matching socket instead of
  // collapsing into the middle of the panel.
  const normalizedRole = String(deviceRole || '').toLowerCase();
  if (normalizedRole.includes('patch_panel') || normalizedRole.includes('patch panel') || normalizedRole.includes('配线')) {
    const rawPort = trailingNumber ? parseInt(trailingNumber[1], 10) : 1;
    const portNumber = Math.max(1, Math.min(24, rawPort));
    const columns = 12;
    const safeDeviceWidth = Math.max(0.1, Number(deviceWidth) || RACK_INNER_WIDTH - 0.04);
    const portWidth = Math.min(0.205, (safeDeviceWidth - 0.7) / (columns + 1));
    const portGap = (safeDeviceWidth - 0.66 - portWidth * columns) / (columns - 1);
    const portStartX = -(safeDeviceWidth - 0.66) / 2;
    const column = (portNumber - 1) % columns;
    const row = portNumber <= columns ? 0 : 1;
    return { x: portStartX + column * (portWidth + portGap), yOffset: row === 0 ? 0.068 : -0.068, };
  }
  // Official H3C S6850 Series front panel layout:
  // 4 x 12-port SFP28 banks (6 cols x 2 rows, odd top y=+0.044, even bottom y=-0.084)
  // + 1 x 8-port QSFP28 bank (4 cols x 2 rows, ports 49..56, odd top, even bottom).
  if (isS6800) {
    const isHighSpeedPort = /(?:qsfp|fge|hge|40ge|100ge|40g|100g|fortygig|hundredgig)/i.test(name);
    const rawPort = trailingNumber ? parseInt(trailingNumber[1], 10) : 1;
    const normalizedPort = isHighSpeedPort && rawPort <= 8 ? 49 + rawPort - 1 : rawPort;
    const portNumber = Math.max(1, Math.min(56, normalizedPort));
    const isOdd = portNumber % 2 === 1;
    const yOffset = isOdd ? 0.044 : -0.084;
    if (portNumber <= 48) {
      const bankIndex = Math.floor((portNumber - 1) / 12);
      const offsetInBank = (portNumber - 1) % 12;
      const col = Math.floor(offsetInBank / 2); // 0..5
      const bankWidth = 0.76;
      const bankGap = 0.08;
      const bankLeft = -2.08 + bankIndex * (bankWidth + bankGap);
      const x = bankLeft + col * (bankWidth / 5);
      return { x, yOffset };
    }
    const qsfpOffset = portNumber - 49; // 0..7
    const col = Math.floor(qsfpOffset / 2); // 0..3
    const qsfpLeft = 1.34;
    const qsfpWidth = 0.74;
    const x = qsfpLeft + col * (qsfpWidth / 3);
    return { x, yOffset };
  }
  // Management / Console Ports (Left Zone)
  if (name.includes('mgmt') || name.includes('m-eth')) {
    return { x: -1.15, yOffset: 0.04 };
  }
  if (name.includes('console')) {
    return { x: -1.02, yOffset: 0.04 };
  }
  if (name.includes('usb')) {
    return { x: -0.88, yOffset: -0.02 };
  }
  // 40G / 100G QSFP28 Uplink Ports (Right Zone)
  if (name.includes('100g') || name.includes('40g') || name.includes('qsfp')) {
    const match = name.match(/(\d+)$/);
    const qsfpIdx = match ? (parseInt(match[1], 10) - 1) : 0;
    const clampedIdx = Math.max(0, Math.min(5, qsfpIdx));
    const startUplinkX = is48Port ? 1.05 : 1.15;
    return { x: startUplinkX + clampedIdx * 0.12, yOffset: 0 };
  }
  // Business Ports (48 ports for S6850 or 24 ports for F1090)
  const match = name.match(/(\d+)$/);
  const portNum = match ? parseInt(match[1], 10) : 0;
  const isBottom = portNum % 2 === 1;
  const colIndex = Math.min(is48Port ? 23 : 11, Math.floor(portNum / 2));
  const startBusinessX = -0.72;
  const stepX = is48Port ? 0.065 : 0.105;
  const quadGap = Math.floor(colIndex / 4) * (is48Port ? 0.015 : 0.025);
  const x = startBusinessX + colIndex * stepX + quadGap;
  const yOffset = isBottom ? -0.04 : 0.04;
  return { x, yOffset };
}

function isS6800Device(device: RackDeviceVM): boolean {
  const identity = `${device.assetKey || ''} ${device.vendor || ''} ${device.model || ''}`.toLowerCase();
  return identity.includes('s6800') || identity.includes('s6850');
}

export const RackCableLayer: React.FC<RackCableLayerProps> = ({rackVM, selectedDeviceId, cableMode = 'select', links = [], showPreviewWhenEmpty = false,}) => {
  const portAnchorVersion = useSyncExternalStore(subscribePortAnchorRegistry, getPortAnchorRegistryVersion);
  // Build device lookup map by ID and Name
  const deviceMap = useMemo(() => {
    const map = new Map<string, RackDeviceVM>();
    rackVM.devices.forEach(d => {
      map.set(d.id, d);
      if (d.networkDeviceId) map.set(d.networkDeviceId, d);
      map.set(d.name.toLowerCase(), d);
      map.set(d.name.replace(/[^a-zA-Z0-9]/g, '').toLowerCase(), d);
    });
    return map;
  }, [rackVM.devices]);
  const previewLinks = useMemo<TopologyLinkItem[]>(() => {
    if (!showPreviewWhenEmpty || links.length > 0) return [];
    const devices = rackVM.validDevices .filter(device => device.face === 'front') .sort((left, right) => left.startU - right.startU || left.name.localeCompare(right.name));
    if (devices.length === 0) return [];
    if (devices.length === 1) {
      const device = devices[0];
      return [{
        id: `preview-cable-${device.id}-uplink`,
        local_device_id: device.id,
        local_device_name: device.name,
        local_interface: 'SFP+1',
        remote_device_name: 'UPLINK PREVIEW',
        remote_interface: 'SFP+1',
        status: 'unknown',
        cable_type: 'fiber',
        is_preview: true,
      }];
    }
    return devices.slice(0, Math.min(6, devices.length)).slice(0, -1).map((device, index) => {
      const remote = devices[index + 1];
      return {
        id: `preview-cable-${device.id}-${remote.id}`,
        local_device_id: device.id,
        local_device_name: device.name,
        local_interface: `SFP+${index + 1}`,
        remote_device_id: remote.id,
        remote_device_name: remote.name,
        remote_interface: `SFP+${index + 2}`,
        status: 'unknown',
        cable_type: index % 2 === 0 ? 'fiber' : 'copper',
        is_preview: true,
      };
    });
  }, [links.length, rackVM.validDevices, showPreviewWhenEmpty]);
  const effectiveLinks = links.length > 0 ? links : previewLinks;
  const laneOffsets = useMemo(() => buildCableLaneOffsets(effectiveLinks), [effectiveLinks]);
  const [hoveredCableId, setHoveredCableId] = useState<string | null>(null);
  // Compute cables
  const activeCables = useMemo(() => {
    return effectiveLinks
      .map(link => {
        const srcDev =
          deviceMap.get(link.local_device_id) ||
          deviceMap.get((link.local_device_name || '').toLowerCase()) ||
          deviceMap.get((link.local_device_name || '').replace(/[^a-zA-Z0-9]/g, '').toLowerCase());
        const dstName = (link.remote_device_name || '').toLowerCase();
        const dstDev = (link.remote_device_id ? deviceMap.get(link.remote_device_id) : null) || deviceMap.get(dstName) || deviceMap.get(dstName.replace(/[^a-zA-Z0-9]/g, ''));
        if (!srcDev) return null;
        // Check if attached to selected device
        const isConnectedToSelected = Boolean(selectedDeviceId) && (srcDev.id === selectedDeviceId || (dstDev && dstDev.id === selectedDeviceId));
        if (cableMode === 'select' && !isConnectedToSelected && !link.is_preview) {
          return null;
        }
        const isHighlighted = isConnectedToSelected;
        const lane = laneOffsets.get(link.id) || { source: 0, target: 0 };
        // Handle pull-out offset
        const srcPullOffset = srcDev.id === selectedDeviceId ? 0.6 : 0;
        const dstPullOffset = dstDev && dstDev.id === selectedDeviceId ? 0.6 : 0;
        // Exact Physical Port Coordinate for Source: prefer mounted v3.1 PORT_ANCHOR_* / STACK_PORT_*_ANCHOR
        const srcIsS6800 = isS6800Device(srcDev);
        const srcAnchor = lookupPortAnchorForInterface(getDevicePortAnchors(srcDev.id), link.local_interface, srcDev.face);
        const srcSpec = srcAnchor ? null : resolveHardwareFaceplateSpec({ vendor: srcDev.vendor, model: srcDev.model, role: srcDev.role, assetKey: srcDev.assetKey, heightU: srcDev.heightU, });
        const srcSlotCoords = !srcAnchor && srcSpec && !srcIsS6800 && (srcSpec.formFactor === 'chassis' || srcSpec.vendorStyle !== 'generic')
          ? resolveSlotPortCoordinates(srcSpec, link.local_interface, srcDev.coordinates.height)
          : null;
        const srcIsQsfp = srcAnchor ? srcAnchor.isQsfp : srcSlotCoords ? srcSlotCoords.isQsfp : isS6800QsfpInterface(link.local_interface, srcIsS6800);
        const srcCoords = srcAnchor ? null : (srcSlotCoords || getPortPhysicalCoordinates( link.local_interface, true, srcIsS6800, srcDev.role, srcDev.coordinates.width, ));
        const startX = srcAnchor ? srcAnchor.position[0] : srcCoords!.x;
        const startY = srcAnchor ? srcAnchor.position[1] : (srcDev.coordinates.centerY + srcCoords!.yOffset);
        const startZ = srcAnchor ? (srcAnchor.position[2] + srcPullOffset) : (srcDev.coordinates.centerZ + srcDev.coordinates.depth / 2 + getPortConnectorOffset(link.local_interface, srcIsS6800) + srcPullOffset);
        // Exact Physical Port Coordinate for Destination
        const dstIsS6800 = Boolean(dstDev && isS6800Device(dstDev));
        const dstAnchor = dstDev ? lookupPortAnchorForInterface(getDevicePortAnchors(dstDev.id), link.remote_interface, dstDev.face) : null;
        const dstSpec = dstDev && !dstAnchor
          ? resolveHardwareFaceplateSpec({ vendor: dstDev.vendor, model: dstDev.model, role: dstDev.role, assetKey: dstDev.assetKey, heightU: dstDev.heightU, })
          : null;
        const dstSlotCoords = dstDev && dstSpec && !dstIsS6800 && (dstSpec.formFactor === 'chassis' || dstSpec.vendorStyle !== 'generic')
          ? resolveSlotPortCoordinates(dstSpec, link.remote_interface, dstDev.coordinates.height)
          : null;
        const dstIsQsfp = dstAnchor ? dstAnchor.isQsfp : dstSlotCoords ? dstSlotCoords.isQsfp : isS6800QsfpInterface(link.remote_interface, dstIsS6800);
        const dstCoords = dstAnchor ? null : (dstSlotCoords || getPortPhysicalCoordinates( link.remote_interface, true, dstIsS6800, dstDev?.role, dstDev?.coordinates.width, ));
        const endX = dstDev ? (dstAnchor ? dstAnchor.position[0] : dstCoords!.x) : -1.8;
        const endY = dstDev ? (dstAnchor ? dstAnchor.position[1] : (dstDev.coordinates.centerY + dstCoords!.yOffset)) : (rackVM.totalU * 0.4445);
        const endZ = dstDev ? (dstAnchor ? (dstAnchor.position[2] + dstPullOffset) : (dstDev.coordinates.centerZ + dstDev.coordinates.depth / 2 + getPortConnectorOffset(link.remote_interface, dstIsS6800) + dstPullOffset)) : startZ;
        // Standard professional vertical cable raceway.  Choose the side
        // nearest the physical receptacles so QSFPs leave on the right and
        // SFP/RJ45 banks leave on the left.  Both ends of the current rack
        // links use matching sides; if a future cross-side link appears we
        // still keep the source side as its deterministic visual lane.
        const routeSideSign = dstDev ? (startX >= 0 && endX >= 0 ? 1 : -1) : (startX >= 0 ? 1 : -1);
        // Keep the raceway just inside the front mounting rails (the 19-inch
        // opening is about ±2.41 in the default rack).  A compact base plus a
        // restrained lane spread gives the bundle a visible home without
        // pushing the lines outside the cabinet shell.
        const routeLaneX = routeSideSign * (2.35 + lane.source * 0.68 + lane.target * 0.24);
        // Keep the endpoint drop behind the front plane, but expose the
        // shared bundle in a dedicated side cable lane. This is important for
        // links between non-adjacent devices: hiding the whole route behind
        // the chassis made the other devices' cables appear to be missing.
        const srcFaceZ = srcDev.coordinates.centerZ + srcDev.coordinates.depth / 2 + srcPullOffset;
        const dstFaceZ = dstDev ? dstDev.coordinates.centerZ + dstDev.coordinates.depth / 2 + dstPullOffset : srcFaceZ;
        const hiddenRouteZ = Math.min(srcFaceZ, dstFaceZ) - 0.18;
        // The production S6800 GLB has a shallow bezel lip in front of the
        // nominal `depth / 2` plane (roughly the same depth as its SFP/QSFP
        // connector).  A tray placed at `faceZ + 0.06` therefore ends up
        // behind the bezel and disappears except below the bottom device.
        // Lift only the shared tray/trunk above the real connector face; the
        // port lead itself still uses the exact receptacle depth below.
        const srcConnectorDepth = getPortConnectorOffset(link.local_interface, srcIsS6800);
        const dstConnectorDepth = dstDev ? getPortConnectorOffset(link.remote_interface, dstIsS6800) : srcConnectorDepth;
        const visibleTrunkZ = Math.max(srcFaceZ, dstFaceZ)
          + Math.max(0.035, srcConnectorDepth, dstConnectorDepth)
          // Stay visibly in front of the GLB bezel/latch geometry.  The
          // resulting run is still in the lower seam, so it cannot cover a
          // port, but it remains readable for every device in a rack-wide
          // front view instead of only for the bottom-most device.
          + 0.12;
        // Every front device sits on the same 0.4445 m U pitch.  Put the
        // visible horizontal run on the *lower seam* of the endpoint itself;
        // this is the only shared boundary that remains clear when switches
        // are stacked with no spare U.  Do not add the full lane offset to Y:
        // a ±0.09 m fan-out would move a line into the neighbouring face.
        const trayLane = (offset: number) => THREE.MathUtils.clamp(offset * 0.03, -0.006, 0.006);
        const getSeamY = (device: RackDeviceVM, offset: number) => device.coordinates.centerY - device.coordinates.height / 2 - CABLE_SEAM_INSET + trayLane(offset);
        const srcTrayY = getSeamY(srcDev, lane.source);
        const dstTrayY = dstDev ? getSeamY(dstDev, lane.target) : endY;
        // Construct the physical lead as an 8-point rear-depth curve.  The
        // public tray is rendered as three explicit straight runs below; this
        // split is deliberate because a smoothed spline can bow through a
        // neighbouring chassis even when its control points sit in a seam.
        const curve = new THREE.CatmullRomCurve3([
          new THREE.Vector3(startX, startY, startZ),
          new THREE.Vector3(startX, startY, startZ + 0.07),
          // Once the plug clears the receptacle, move behind the device
          // before dropping. This keeps the vertical transition from
          // painting a neighbouring port row in front-view close-ups.
          new THREE.Vector3(startX, srcTrayY, hiddenRouteZ),
          new THREE.Vector3(routeLaneX, srcTrayY, hiddenRouteZ),
          new THREE.Vector3(routeLaneX, dstTrayY, hiddenRouteZ),
          new THREE.Vector3(endX, dstTrayY, hiddenRouteZ),
          new THREE.Vector3(endX, endY, endZ + 0.07),
          new THREE.Vector3(endX, endY, endZ)
        ], false, 'centripetal', 0.08);
        // Keep the shared tray completely deterministic and planar.  These
        // segments are the only intentionally front-facing cable geometry:
        // source seam -> side raceway -> destination seam.  Since both seams
        // are below their own faceplates, a line can never cover a port row.
        const makeTrayCurve = (fromX: number, toX: number, y: number) => {
          const direction = Math.sign(toX - fromX) || 1;
          const runLength = Math.abs(toX - fromX);
          const slack = Math.min(0.12, Math.max(0.025, runLength * 0.12));
          return new THREE.CatmullRomCurve3([
            new THREE.Vector3(fromX, y, visibleTrunkZ),
            new THREE.Vector3(fromX + direction * slack, y - 0.014, visibleTrunkZ),
            new THREE.Vector3(toX - direction * slack, y - 0.014, visibleTrunkZ),
            new THREE.Vector3(toX, y, visibleTrunkZ),
          ], false, 'centripetal', 0.18);
        };
        const sourceTrayCurve = makeTrayCurve(startX, routeLaneX, srcTrayY);
        const trunkCurve = new THREE.LineCurve3( new THREE.Vector3(routeLaneX, srcTrayY, visibleTrunkZ), new THREE.Vector3(routeLaneX, dstTrayY, visibleTrunkZ), );
        const trayCurves: THREE.Curve<THREE.Vector3>[] = [sourceTrayCurve, trunkCurve];
        if (dstDev) {
          trayCurves.push(makeTrayCurve(routeLaneX, endX, dstTrayY));
        }
        const midPoint = curve.getPoint(0.5);
        return {
          link,
          curve,
          trayCurves,
          trafficCurve: trunkCurve,
          midPoint,
          isHighlighted,
          srcDev,
          dstDev,
          srcIsQsfp,
          dstIsQsfp,
          routeSideSign: routeSideSign as -1 | 1,
          routeLaneX,
          srcTrayY,
          dstTrayY,
          visibleTrunkZ,
        };
      })
      .filter(Boolean) as Array<{
        link: TopologyLinkItem;
        curve: THREE.CatmullRomCurve3;
        trayCurves: THREE.Curve<THREE.Vector3>[];
        trafficCurve: THREE.Curve<THREE.Vector3>;
        midPoint: THREE.Vector3;
        isHighlighted: boolean;
        srcDev: RackDeviceVM;
        dstDev?: RackDeviceVM;
        srcIsQsfp: boolean;
        dstIsQsfp: boolean;
        routeSideSign: -1 | 1;
        routeLaneX: number;
        srcTrayY: number;
        dstTrayY: number;
        visibleTrunkZ: number;
      }>;
  }, [effectiveLinks, laneOffsets, deviceMap, selectedDeviceId, cableMode, rackVM.totalU, portAnchorVersion]);
  // If in 'select' mode, highlight the primary connection
  const highlightedCables = activeCables.filter(c => c.isHighlighted);
  const primaryCable = highlightedCables.find(c => c.link.link_kind === 'aggregation') || highlightedCables[0] || null;
  const hoveredCable = hoveredCableId ? activeCables.find(item => item.link.id === hoveredCableId) || null : null;
  const displayCable = hoveredCable || primaryCable;
  const cableManagerDevices = useMemo(() => {
    const linkedDeviceIds = new Set<string>();
    activeCables.forEach(item => { linkedDeviceIds.add(item.srcDev.id); if (item.dstDev) linkedDeviceIds.add(item.dstDev.id); });
    return rackVM.validDevices.filter(device => device.face === 'front' && linkedDeviceIds.has(device.id), );
  }, [activeCables, rackVM.validDevices]);
  const cableSideRaceways = useMemo(() => {
    const bundles = new Map<number, { x: number; yMin: number; yMax: number; z: number; count: number; }>();
    activeCables.forEach(item => {
      const side = item.routeSideSign;
      const previous = bundles.get(side);
      const yMin = Math.min(item.srcTrayY, item.dstTrayY);
      const yMax = Math.max(item.srcTrayY, item.dstTrayY);
      if (!previous) {
        bundles.set(side, { x: item.routeLaneX, yMin, yMax, z: item.visibleTrunkZ, count: 1, });
        return;
      }
      const nextCount = previous.count + 1;
      previous.x = (previous.x * previous.count + item.routeLaneX) / nextCount;
      previous.yMin = Math.min(previous.yMin, yMin);
      previous.yMax = Math.max(previous.yMax, yMax);
      previous.z = Math.max(previous.z, item.visibleTrunkZ);
      previous.count = nextCount;
    });
    return Array.from(bundles.entries()).map(([side, bundle]) => ({ sideSign: side as -1 | 1, ...bundle, }));
  }, [activeCables]);
  useEffect(() => { if (hoveredCableId && !activeCables.some(item => item.link.id === hoveredCableId)) { setHoveredCableId(null); } }, [activeCables, hoveredCableId]);
  // Keep all hooks above unconditional; hide the rendered layer only after
  // React has completed hook evaluation for both cable modes.
  if (cableMode === 'off') return null;
  return (
    <group>
      {cableSideRaceways.map(bundle => (
        <RackCableSideRaceway
          key={`cable-raceway-${bundle.sideSign}`}
          sideSign={bundle.sideSign}
          x={bundle.x}
          yMin={bundle.yMin}
          yMax={bundle.yMax}
          z={bundle.z}
        />
      ))}
      {cableManagerDevices.map(device => {
        const faceZ = device.coordinates.centerZ + device.coordinates.depth / 2;
        const seamY = device.coordinates.centerY - device.coordinates.height / 2 - CABLE_SEAM_INSET;
        return (
          <RackCableManagerRail
            key={`cable-manager-${device.id}`}
            width={Math.max(0.2, device.coordinates.width - 0.08)}
            y={seamY}
            // The production GLB has a shallow bezel in front of the nominal
            // face plane.  Keep the tray fascia just behind the cable run but
            // in front of that bezel so it reads as a physical manager bar at
            // rack-wide zoom instead of disappearing into the chassis.
            z={faceZ + 0.135}
          />
        );
      })}
      {activeCables.map((item, idx) => {
        const { link, curve, trayCurves, trafficCurve, isHighlighted, srcIsQsfp, dstIsQsfp } = item;
        const isDimmed = Boolean(hoveredCableId && hoveredCableId !== link.id);
        const isAggregationMember = link.link_kind === 'aggregation' && (link.member_count || 0) > 1;
        const isSecondaryAggregationMember = isAggregationMember && (link.member_index || 0) > 0;
        const isFiber = link.cable_type === 'fiber';
        const cableColor = link.is_preview
          ? (isFiber ? '#2e72b8' : '#a87918')
          : link.status === 'down'
          ? '#c43b45'
          : link.status === 'degraded'
            ? '#c88924'
            : link.status === 'stale'
              ? '#64748b'
              : link.status === 'up'
                ? (isFiber ? '#06b6d4' : '#eab308')
                : (isFiber ? '#38bdf8' : '#ca8a04');
        const emissiveColor = link.status === 'down' ? '#8f2732' : isFiber ? '#0891b2' : '#a16207';
        const emissiveIntensity = link.is_preview ? 0.18 : isHighlighted ? 0.78 : link.status === 'up' ? 0.38 : link.status === 'unknown' ? 0.24 : 0.16;
        const visibleEmissiveIntensity = isDimmed ? emissiveIntensity * 0.22 : isSecondaryAggregationMember ? emissiveIntensity * 0.72 : emissiveIntensity;
        // Keep the physical cable slender, but large enough to remain legible
        // at the rack-wide camera distance.
        const radius = isAggregationMember
          ? (isHighlighted ? (isFiber ? 0.012 : 0.016) : (isFiber ? 0.009 : 0.013))
          : isHighlighted
            ? (isFiber ? 0.016 : 0.023)
            : (isFiber ? 0.011 : 0.017);
        const trayRadius = Math.max(radius * 0.68, isFiber ? 0.006 : 0.008);
        const showTraffic = !link.is_preview && (isHighlighted || link.status === 'up');
        return (
          <group
            key={link.id || idx}
            onPointerOver={event => {
              event.stopPropagation();
              setHoveredCableId(link.id);
            }}
            onPointerOut={event => {
              event.stopPropagation();
              setHoveredCableId(current => current === link.id ? null : current);
            }}
          >
            {/* Cable 3D Tube */}
            <RackCableTube
              curve={curve}
              radius={radius}
              color={cableColor}
              emissiveColor={emissiveColor}
              emissiveIntensity={visibleEmissiveIntensity}
              opacity={isDimmed ? 0.22 : 1}
            />
            {/* Front-facing tray runs are separate from the rear-depth lead so
                spline interpolation cannot drift through a port face. */}
            {trayCurves.map((trayCurve, trayIndex) => (
              <RackCableTube
                key={`tray-${link.id}-${trayIndex}`}
                curve={trayCurve}
                radius={trayRadius}
                color={cableColor}
                emissiveColor={emissiveColor}
                emissiveIntensity={visibleEmissiveIntensity}
                opacity={isDimmed ? 0.22 : 1}
              />
            ))}
            {/* A short physical boot at each verified endpoint makes the
                fiber/patch lead visibly enter the SFP or QSFP receptacle. */}
            <RackCablePlug
              position={curve.getPoint(0)}
              color={cableColor}
              isQsfp={srcIsQsfp}
              isFiber={isFiber}
              opacity={isDimmed ? 0.22 : 1}
              hovered={hoveredCableId === link.id}
            />
            {item.dstDev && (
              <RackCablePlug
                position={curve.getPoint(1)}
                color={cableColor}
                isQsfp={dstIsQsfp}
                isFiber={isFiber}
                opacity={isDimmed ? 0.22 : 1}
                hovered={hoveredCableId === link.id}
              />
            )}
            {/* Dynamic Data Traffic Flow Particles */}
            {showTraffic && (isHighlighted || cableMode === 'all') && (
              <>
                <CableTrafficParticle curve={trafficCurve} isFiber={isFiber} speed={isHighlighted ? 0.6 : 0.25} offset={0} />
                {isHighlighted && (
                  <CableTrafficParticle curve={trafficCurve} isFiber={isFiber} speed={0.6} offset={0.5} />
                )}
              </>
            )}
          </group>
        );
      })}
      {/* Floating 3D Badge Positioned just outside the left rail. Keep the
          distance scale restrained so a device close-up does not turn this
          small annotation into a giant billboard. */}
      {displayCable && (
        <Html position={[-2.45, displayCable.srcDev.coordinates.centerY, displayCable.midPoint.z + 0.1]} style={{ transform: 'translateY(-50%)' }} distanceFactor={5} >
          <div className="px-2.5 py-1.5 rounded-lg text-[10px] font-mono whitespace-nowrap shadow-2xl backdrop-blur-md bg-slate-950/95 border border-cyan-400 text-cyan-200 pointer-events-none animate-in fade-in zoom-in-95">
            <div className="font-bold text-white flex items-center gap-1.5">
              <span className={`w-2 h-2 rounded-full ${displayCable.link.is_preview ? 'bg-amber-400 shadow-[0_0_6px_#fbbf24]' : 'bg-emerald-400 shadow-[0_0_6px_#34d399]'}`} />
              <span>
                {displayCable.link.is_preview ? '示例布线 · ' : ''}
                {displayCable.srcDev.name}:{compactInterfaceLabel(displayCable.link.local_interface)} ⇄ {displayCable.dstDev?.name || displayCable.link.remote_device_name}:{compactInterfaceLabel(displayCable.link.remote_interface)}
              </span>
            </div>
            <div className="text-[9px] text-amber-300 mt-0.5">
              {displayCable.link.is_preview
                ? '仅视觉预览，不写入 CMDB'
                : displayCable.link.cable_type === 'fiber'
                ? '光纤链路'
                : displayCable.link.cable_type === 'dac'
                ? 'DAC 链路'
                : displayCable.link.cable_type === 'copper'
                ? '铜缆链路'
                : '物理链路'}
              {displayCable.link.speed_mbps ? ` · ${displayCable.link.speed_mbps} Mbps` : ''}
              {displayCable.link.discovery_source ? ` · ${displayCable.link.discovery_source.toUpperCase()}` : ''}
              {displayCable.link.link_kind === 'aggregation' && displayCable.link.member_count
                ? ` · LAG ${Number(displayCable.link.member_index || 0) + 1}/${displayCable.link.member_count}`
                : ''}
              {` · ${displayCable.link.status.toUpperCase()}`}
            </div>
          </div>
        </Html>
      )}
    </group>
  );
};

