import React, { useMemo } from 'react';
import * as THREE from 'three';
import { Html, useGLTF } from '@react-three/drei';
import { DataCenterEquipmentPlacement } from './fleetLayout';

export interface RoomFacilityGlbSpec {
  url: string;
  baseSize: [number, number, number];
  fallbackColor: string;
  accentColor: string;
  hideLabelByDefault?: boolean;
}

export type CracSubtype = 'crac_perimeter' | 'crac_inrow';
export type PowerDistSubtype = 'pdf' | 'pdu';

export const PHASE4_FACILITY_VENDORS = {
  ups: ['kebos', 'vertiv', 'schneider', 'huawei', 'eaton', 'generic'],
  battery: ['kebos', 'vertiv', 'schneider', 'huawei', 'eaton', 'generic'],
  crac_perimeter: ['vertiv', 'huawei', 'schneider', 'envicool', 'generic'],
  crac_inrow: ['vertiv', 'huawei', 'schneider', 'envicool', 'generic'],
  pdf: ['kebos', 'schneider', 'vertiv', 'huawei', 'generic'],
  pdu: ['schneider', 'vertiv', 'huawei', 'generic'],
  odf: ['huawei', 'fiberhome', 'commscope', 'generic'],
} as const;

const VENDOR_ALIASES: ReadonlyArray<[string, RegExp]> = [
  ['kebos', /\b(kebos)\b|科博思/i],
  ['vertiv', /\b(vertiv|emerson|liebert|pex|crv|apm|exm)\b|维谛|艾默生/i],
  ['schneider', /\b(schneider|apc|uniflair|symmetra|galaxy|inrow)\b|施耐德/i],
  ['huawei', /\b(huawei|netcol|ups5000)\b|华为/i],
  ['eaton', /\b(eaton|93pm)\b|伊顿/i],
  ['envicool', /\b(envicool)\b|依米康/i],
  ['fiberhome', /\b(fiberhome)\b|烽火/i],
  ['commscope', /\b(commscope)\b|康普/i],
];

export const ROOM_FACILITY_BASE_SIZES = {
  crac_perimeter: [1.2, 2.1, 0.9] as [number, number, number],
  crac_inrow: [0.6, 2.0, 1.0] as [number, number, number],
} as const;

export const ROOM_FACILITY_GLB_SPECS: Record<DataCenterEquipmentPlacement['kind'], RoomFacilityGlbSpec> = {
  crac: {url: '/assets/3d/room_crac_perimeter_generic.glb', baseSize: [1.2, 2.1, 0.9], fallbackColor: '#cbd5e1', accentColor: '#0284c7',},
  pdu: {url: '/assets/3d/room_pdu_generic.glb', baseSize: [0.8, 1.9, 0.8], fallbackColor: '#1e293b', accentColor: '#f59e0b',},
  pdf: {url: '/assets/3d/room_pdf_generic.glb', baseSize: [0.8, 1.9, 0.8], fallbackColor: '#1e293b', accentColor: '#f59e0b',},
  ups: {url: '/assets/3d/room_ups_generic.glb', baseSize: [0.8, 1.8, 1.0], fallbackColor: '#18202c', accentColor: '#f97316',},
  battery: {url: '/assets/3d/room_battery_generic.glb', baseSize: [0.8, 1.8, 0.8], fallbackColor: '#26292e', accentColor: '#ea580c',},
  odf: {url: '/assets/3d/room_odf_generic.glb', baseSize: [0.6, 2.0, 0.8], fallbackColor: '#94a3b8', accentColor: '#6366f1',},
  column: {url: '/assets/3d/room_column.glb', baseSize: [0.5, 3.0, 0.5], fallbackColor: '#94a3b8', accentColor: '#facc15',},
  door: {url: '/assets/3d/room_door.glb', baseSize: [1.0, 2.2, 0.2], fallbackColor: '#64748b', accentColor: '#10b981',},
  wall: {url: '/assets/3d/room_wall.glb', baseSize: [2.0, 3.0, 0.2], fallbackColor: '#cbd5e1', accentColor: '#475569', hideLabelByDefault: true,},
  fire: {url: '/assets/3d/room_fire.glb', baseSize: [0.8, 1.9, 0.6], fallbackColor: '#991b1b', accentColor: '#ef4444',},
  console: {url: '/assets/3d/room_console.glb', baseSize: [1.4, 1.2, 0.8], fallbackColor: '#475569', accentColor: '#0284c7',},
  hotspot: {url: '/assets/3d/room_hotspot.glb', baseSize: [0.5, 0.4, 0.5], fallbackColor: '#e2e8f0', accentColor: '#f43f5e',},
  asset: {url: '/assets/3d/room_asset.glb', baseSize: [0.6, 0.8, 0.6], fallbackColor: '#334155', accentColor: '#14b8a6',},
  fiber_tray: {url: '', baseSize: [4.0, 0.12, 0.3], fallbackColor: '#f59e0b', accentColor: '#fbbf24', hideLabelByDefault: true,},
};

function normalizeFacilityVendor(raw: string | null | undefined, allowed: readonly string[]): string {
  const hay = (raw ?? '').trim();
  if (!hay) return 'generic';
  for (const [canonical, pattern] of VENDOR_ALIASES) {
    if (allowed.includes(canonical) && pattern.test(hay)) return canonical;
  }
  return 'generic';
}

export function resolveCracSubtype(
  item: Pick<DataCenterEquipmentPlacement, 'cracRole' | 'label' | 'sublabel' | 'width' | 'depth'>,
): CracSubtype {
  if (item.cracRole === 'inrow') return 'crac_inrow';
  if (item.cracRole === 'perimeter') return 'crac_perimeter';
  const hay = `${item.label || ''} ${item.sublabel || ''}`;
  if (/\b(in[\s_-]?row|crv|netcol5000)\b|列间/i.test(hay)) return 'crac_inrow';
  if (/\b(perimeter|pex|netcol8000|uniflair)\b|靠墙|房间级/i.test(hay)) return 'crac_perimeter';
  if (item.width > 0 && item.width <= 0.85 && item.depth >= item.width) return 'crac_inrow';
  return 'crac_perimeter';
}

export function resolvePowerDistSubtype(
  item: Pick<DataCenterEquipmentPlacement, 'kind' | 'label' | 'sublabel'>,
): PowerDistSubtype {
  if (item.kind === 'pdf') return 'pdf';
  if (item.kind === 'pdu') return 'pdu';
  const hay = `${item.label || ''} ${item.sublabel || ''}`;
  return /\b(pdf)\b|列头柜/i.test(hay) ? 'pdf' : 'pdu';
}

export function appendAssetVersion(url: string, version?: string | null): string {
  if (!url) return '';
  const v = (version ?? '').trim();
  if (!v || /[?&]v=/.test(url)) return url;
  return `${url}${url.includes('?') ? '&' : '?'}v=${encodeURIComponent(v)}`;
}

export function resolveRoomFacilityAssetKey(
  item: Pick<DataCenterEquipmentPlacement, 'kind' | 'cracRole' | 'label' | 'sublabel' | 'width' | 'depth' | 'odfFrame'>,
  vendorOverride?: string | null,
): string {
  const vendorSource = vendorOverride ?? item.odfFrame?.vendor ?? `${item.label || ''} ${item.sublabel || ''}`;
  switch (item.kind) {
    case 'ups':
      return `room_ups_${normalizeFacilityVendor(vendorSource, PHASE4_FACILITY_VENDORS.ups)}`;
    case 'battery':
      return `room_battery_${normalizeFacilityVendor(vendorSource, PHASE4_FACILITY_VENDORS.battery)}`;
    case 'crac': {
      const subtype = resolveCracSubtype(item);
      const allowed = subtype === 'crac_inrow' ? PHASE4_FACILITY_VENDORS.crac_inrow : PHASE4_FACILITY_VENDORS.crac_perimeter;
      return `room_${subtype}_${normalizeFacilityVendor(vendorSource, allowed)}`;
    }
    case 'pdf':
      return `room_pdf_${normalizeFacilityVendor(vendorSource, PHASE4_FACILITY_VENDORS.pdf)}`;
    case 'pdu':
      return `room_pdu_${normalizeFacilityVendor(vendorSource, PHASE4_FACILITY_VENDORS.pdu)}`;
    case 'odf':
      return `room_odf_${normalizeFacilityVendor(vendorSource, PHASE4_FACILITY_VENDORS.odf)}`;
    case 'column':
      return 'room_column';
    case 'door':
      return 'room_door';
    case 'wall':
      return 'room_wall';
    case 'fire':
      return 'room_fire';
    case 'console':
      return 'room_console';
    case 'hotspot':
      return 'room_hotspot';
    case 'asset':
      return 'room_asset';
    case 'fiber_tray':
      return '';
    default:
      return 'room_asset';
  }
}

export function resolveRoomFacilityGlbUrl(assetKey: string, assetVersion?: string | null): string {
  const cleanKey = (assetKey ?? '').trim().replace(/^\/assets\/3d\//, '').replace(/\.glb(\?.*)?$/i, '');
  if (!cleanKey) return '';
  return appendAssetVersion(`/assets/3d/${cleanKey}.glb`, assetVersion);
}

export class FacilityGlbErrorBoundary extends React.Component<
  { fallback: React.ReactNode; resetKey?: string; children: React.ReactNode },
  { hasError: boolean }
> {
  state = { hasError: false };
  static getDerivedStateFromError(): { hasError: boolean } {
    return { hasError: true };
  }
  componentDidUpdate(prevProps: { resetKey?: string }) {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false });
    }
  }
  render() {
    return this.state.hasError ? this.props.fallback : this.props.children;
  }
}

const FacilityGlbMesh: React.FC<{url: string; scale: [number, number, number]; height: number; castShadow: boolean;}> = ({ url, scale, height, castShadow }) => {
  const { scene } = useGLTF(url);
  const cloned = useMemo(() => {
    const copy = scene.clone(true);
    copy.traverse((obj) => { if ((obj as THREE.Mesh).isMesh) { obj.castShadow = castShadow; obj.receiveShadow = true; } });
    return copy;
  }, [scene, castShadow]);
  return ( <primitive object={cloned} position={[0, -height / 2, 0]} rotation={[0, 0, 0]} scale={scale} /> );
};

export interface RoomFacilityGlbUnitProps {
  item: DataCenterEquipmentPlacement;
  showLabel?: boolean;
  analysisMode?: 'physical' | 'power' | 'thermal';
  castShadow?: boolean;
  vendor?: string | null;
  assetVersion?: string | null;
  onSelect?: (item: DataCenterEquipmentPlacement) => void;
}

export const RoomFacilityGlbUnit: React.FC<RoomFacilityGlbUnitProps> = ({
  item,
  showLabel = true,
  analysisMode = 'physical',
  castShadow = true,
  vendor,
  assetVersion,
  onSelect,
}) => {
  const spec = ROOM_FACILITY_GLB_SPECS[item.kind] ?? ROOM_FACILITY_GLB_SPECS.asset;
  const assetKey = useMemo(() => resolveRoomFacilityAssetKey(item, vendor), [item, vendor]);
  const glbUrl = useMemo(() => resolveRoomFacilityGlbUrl(assetKey, assetVersion), [assetKey, assetVersion]);
  const baseSize = item.kind === 'crac'
    ? ROOM_FACILITY_BASE_SIZES[resolveCracSubtype(item)]
    : spec.baseSize;
  const [baseW, baseH, baseD] = baseSize;
  const w = Math.max(0.05, item.width || baseW);
  const h = Math.max(0.05, item.height || baseH);
  const d = Math.max(0.05, item.depth || baseD);
  const scale: [number, number, number] = [w / baseW, h / baseH, d / baseD];
  const highlightPower = analysisMode === 'power' && (item.kind === 'pdf' || item.kind === 'pdu' || item.kind === 'ups' || item.kind === 'battery');
  const highlightCooling = analysisMode === 'thermal' && item.kind === 'crac';
  const fallback =
    item.kind === 'fiber_tray' ? (
      <group name={`FiberTray_${item.id}`}>
        {/* Bottom tray plate */}
        <mesh position={[0, -h * 0.35, 0]} castShadow={castShadow} receiveShadow>
          <boxGeometry args={[w, h * 0.28, d]} />
          <meshStandardMaterial color="#f59e0b" roughness={0.35} metalness={0.45} />
        </mesh>
        {/* Left & right U-channel side walls along the tray's longer axis */}
        {w >= d ? (
          <>
            <mesh position={[0, 0.01, -d / 2 + 0.014]}> <boxGeometry args={[w, h, 0.028]} /> <meshStandardMaterial color="#fbbf24" roughness={0.32} metalness={0.45} /> </mesh>
            <mesh position={[0, 0.01, d / 2 - 0.014]}> <boxGeometry args={[w, h, 0.028]} /> <meshStandardMaterial color="#fbbf24" roughness={0.32} metalness={0.45} /> </mesh>
          </>
        ) : (
          <>
            <mesh position={[-w / 2 + 0.014, 0.01, 0]}> <boxGeometry args={[0.028, h, d]} /> <meshStandardMaterial color="#fbbf24" roughness={0.32} metalness={0.45} /> </mesh>
            <mesh position={[w / 2 - 0.014, 0.01, 0]}> <boxGeometry args={[0.028, h, d]} /> <meshStandardMaterial color="#fbbf24" roughness={0.32} metalness={0.45} /> </mesh>
          </>
        )}
      </group>
    ) : (
      <mesh castShadow={castShadow} receiveShadow> <boxGeometry args={[w, h, d]} /> <meshStandardMaterial color={spec.fallbackColor} roughness={0.45} metalness={0.5} /> </mesh>
    );
  return (
    <group position={item.position} rotation={[0, item.rotationY, 0]} onClick={onSelect ? (e) => { e.stopPropagation(); onSelect(item); } : undefined} >
      {glbUrl ? (
        <FacilityGlbErrorBoundary resetKey={glbUrl} fallback={fallback}>
          <React.Suspense fallback={fallback}> <FacilityGlbMesh url={glbUrl} scale={scale} height={h} castShadow={castShadow} /> </React.Suspense>
        </FacilityGlbErrorBoundary>
      ) : (
        fallback
      )}
      {(highlightPower || highlightCooling) && (
        <mesh position={[0, h / 2 + 0.015, 0]}>
          <boxGeometry args={[w * 0.94, 0.024, d * 0.94]} />
          <meshBasicMaterial color={highlightPower ? '#f59e0b' : '#0ea5e9'} toneMapped={false} />
        </mesh>
      )}
      {showLabel && !spec.hideLabelByDefault && item.label && (
        <Html position={[0, h / 2 + 0.18, 0]} center>
          <div className="pointer-events-none whitespace-nowrap rounded border border-slate-600/80 bg-slate-950/90 px-1.5 py-0.5 text-[9px] font-semibold tracking-tight text-slate-100 shadow">
            <span style={{ color: spec.accentColor }}>●</span> {item.label}
          </div>
        </Html>
      )}
    </group>
  );
};

// Facility GLBs are loaded on-demand via useGLTF(glbUrl) only for facilities present in the room.

