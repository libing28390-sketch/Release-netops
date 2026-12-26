import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { Html, OrbitControls, useGLTF } from '@react-three/drei';
import * as THREE from 'three';
import { GLTFExporter } from 'three/examples/jsm/exporters/GLTFExporter.js';
import {
  AlertTriangle, ArrowLeft, Box, Building2, CheckCircle2, Download, HelpCircle, Info,
  Layers, LayoutGrid, Map as MapIcon, Maximize2, Minimize2, RotateCcw, Wrench,
} from 'lucide-react';
import {
  buildBuildingTwinModel, buildCampusTwinModel, canExplodeBuilding, listBuildingScopes, resolveDefaultBuildingViewMode,
  type BuildingColorLens, type BuildingFloorTwinNode, type BuildingHealthStatus,
  type BuildingLocationInput, type BuildingRackTwinNode, type BuildingRoomTwinNode,
  type BuildingTwinModel, type BuildingViewMode, type CampusBuildingNode, type CampusTwinModel,
} from '../buildingModel';
import { CurtainWall, FloorInlays, Planting, RoofDeck, SectionWalls } from './BuildingArchitecture';
import { CampusOverviewScene } from './CampusOverviewScene';
import type { RackSummary } from '../types';
import { isWebGLAvailable } from '../Rack3D/utils/webgl';

export type { BuildingColorLens, BuildingViewMode };
/** @deprecated Alias kept for backward compatibility */
export type BuildingCameraView = BuildingViewMode;

export interface BuildingDigitalTwinViewProps {
  locations: BuildingLocationInput[];
  racks: RackSummary[];
  selectedSiteId?: string;
  selectedLocationId?: string;
  siteNameById?: Map<string, string>;
  zh?: boolean;
  onSelectLocation?: (locationId: string) => void;
  onDrillToRoomOverview: (locationId: string) => void;
  onDrillToRoom2D: (locationId: string) => void;
  onDrillToRoom3D: (locationId: string) => void;
  onNewRoom?: () => void;
}

const FLOOR_PITCH_NORMAL = 3.2;
const FLOOR_PITCH_EXPLODED = 4.75;
const CUTAWAY_WALL_HEIGHT = 2.65;
const RACK_HEIGHT_M = 1.93;
const RACK_GLB_WIDTH_M = 0.601;
const RACK_GLB_HEIGHT_M = 2.0319;
const RACK_GLB_DEPTH_M = 1.014;
const RACK_GLB_OFFSET_Y = 0.108;
const INSTANCED_RACK_THRESHOLD = 24;
const CAMERA_FOV = 28;
const CAMPUS_SCOPE_ID = '__campus__';

type SceneVector = [number, number, number];
type TextureKey = 'raisedFloor' | 'rackDoor' | 'contact' | 'groundPlaza' | 'grass' | 'asphalt';
type BuildingProceduralTextures = Record<TextureKey, THREE.CanvasTexture | null>;

export interface BuildingSceneBounds {
  buildingHeight: number;
  approxFrameDist: number;
  fogNear: number;
  fogFar: number;
  cameraFar: number;
  maxDistance: number;
  groundSize: number;
  shadowHalf: number;
  shadowFar: number;
  keyLightPos: SceneVector;
  fillLightPos: SceneVector;
  rimLightPos: SceneVector;
}

export function computeBuildingSceneBounds(
  floorCount: number,
  slabWidth: number,
  slabDepth: number,
  cameraView: BuildingViewMode,
): BuildingSceneBounds {
  const safeFloors = Math.max(1, floorCount);
  const pitch = cameraView === 'exploded' ? FLOOR_PITCH_EXPLODED : FLOOR_PITCH_NORMAL;
  const buildingHeight = safeFloors * pitch + 0.6;
  const footprintSpan = Math.hypot(slabWidth, slabDepth);
  const tanV = Math.tan(THREE.MathUtils.degToRad(CAMERA_FOV / 2));
  const approxFrameDist = Math.max(26, ((buildingHeight * 0.54) / tanV) * 1.25 + footprintSpan * 0.9);
  const fogNear = Math.max(95, approxFrameDist * 2.2);
  const fogFar = Math.max(260, approxFrameDist * 5.0);
  const cameraFar = Math.max(1500, fogFar * 1.6);
  const maxDistance = Math.max(180, approxFrameDist * 2.4);
  const groundSize = Math.max(180, fogFar * 1.35);
  const shadowHalf = Math.max(26, Math.max(buildingHeight * 0.72, footprintSpan * 1.35));
  const sunScale = Math.max(1, buildingHeight / 20);
  const keyLightPos: SceneVector = [-15 * sunScale, Math.max(23, buildingHeight * 1.35), 14 * sunScale];
  const fillLightPos: SceneVector = [16 * sunScale, Math.max(18, buildingHeight * 0.95), -14 * sunScale];
  const rimLightPos: SceneVector = [0, Math.max(10, buildingHeight * 0.6), -24 * sunScale];
  const shadowFar = Math.max(95, Math.hypot(...keyLightPos) + shadowHalf * 2.2);
  return {
    buildingHeight,
    approxFrameDist,
    fogNear,
    fogFar,
    cameraFar,
    maxDistance,
    groundSize,
    shadowHalf,
    shadowFar,
    keyLightPos,
    fillLightPos,
    rimLightPos,
  };
}

export function shouldRenderFloorBadge(
  levelIndex: number,
  visibleCount: number,
  isActiveFloor: boolean,
  alerting: boolean,
  cameraView: BuildingViewMode,
): boolean {
  if (visibleCount <= 1) return false;
  if (
    visibleCount <= 12
    || cameraView === 'exploded'
    || isActiveFloor
    || alerting
    || levelIndex === 0
    || levelIndex === visibleCount - 1
  ) {
    return true;
  }
  const step = visibleCount <= 20 ? 2 : visibleCount <= 36 ? 4 : 5;
  return levelIndex % step === 0;
}

const VIEWS = {
  overview: { azimuth: 34, elevation: 25, padding: 1.2 },
  cutaway: { azimuth: 28, elevation: 33, padding: 1.025 },
  exploded: { azimuth: 34, elevation: 26, padding: 1.06 },
  top: { azimuth: 0, elevation: 89.98, padding: 1.1 },
};

const HEALTH_STYLE: Record<BuildingHealthStatus, { color: string; rackBody: string; pad: string; border: string; labelZh: string; labelEn: string }> = {
  critical: { color: '#e11d48', rackBody: '#be123c', pad: '#fff1f2', border: '#e11d48', labelZh: '严重', labelEn: 'Critical' },
  warning: { color: '#d97706', rackBody: '#b45309', pad: '#fffbeb', border: '#d97706', labelZh: '告警', labelEn: 'Warning' },
  normal: { color: '#16a34a', rackBody: '#15803d', pad: '#f0fdf4', border: '#16a34a', labelZh: '正常', labelEn: 'Normal' },
  maintenance: { color: '#2563eb', rackBody: '#1d4ed8', pad: '#eff6ff', border: '#2563eb', labelZh: '维护', labelEn: 'Maint' },
  unknown: { color: '#64748b', rackBody: '#64748b', pad: '#f8fafc', border: '#94a3b8', labelZh: '未知', labelEn: 'Unknown' },
};

const BUILDING_GLB_URLS = {
  rooftopHvac: '/assets/3d/building_rooftop_hvac.glb',
  entranceCanopy: '/assets/3d/building_entrance_canopy.glb',
  riserShaft: '/assets/3d/building_riser_shaft.glb',
  bmwX5: '/assets/campus-vehicles/bmw_x5_g05.glb?v=2',
  teslaModel3: '/assets/campus-vehicles/tesla_model_3.glb?v=2',
} as const;

const CARD_BORDER_STYLE: React.CSSProperties = { borderColor: 'var(--card-border)' };
const CARD_SURFACE_STYLE: React.CSSProperties = { borderColor: 'var(--card-border)', background: 'var(--card-bg)' };
const BODY_BORDER_STYLE: React.CSSProperties = { borderColor: 'var(--card-border)', color: 'var(--body-text)' };
const TOOLBAR_BTN_CLS = 'inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600';
const ROOM_2D_BTN_CLS = 'rounded border px-2 py-0.5 text-[10px] font-medium hover:border-blue-500/50 hover:text-blue-600';
const PILL_BTN_CLS = 'inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:border-blue-400 hover:text-blue-600';
const EMPTY_TEXTURES: BuildingProceduralTextures = { raisedFloor: null, rackDoor: null, contact: null, groundPlaza: null, grass: null, asphalt: null };

function formatPowerLabel(measuredW: number | null, ratedW: number | null, zh: boolean): string {
  if (measuredW !== null && measuredW > 0) return zh ? `实测 ${(measuredW / 1000).toFixed(1)}kW` : `Meas ${(measuredW / 1000).toFixed(1)}kW`;
  if (ratedW !== null && ratedW > 0) return zh ? `额定 ${(ratedW / 1000).toFixed(1)}kW` : `Rated ${(ratedW / 1000).toFixed(1)}kW`;
  return zh ? '功耗 暂无数据' : 'Power N/A';
}

const formatUtilLabel = (pct: number | null, zh: boolean) =>
  pct === null ? (zh ? 'U位 暂无数据' : 'U N/A') : `${pct.toFixed(1)}% ${zh ? 'U位' : 'U'}`;

const formatRoomSummaryLine = (room: BuildingRoomTwinNode, zh: boolean, includeUtilPct = false) => {
  const utilSuffix = includeUtilPct && room.uUtilizationPct !== null ? ` (${room.uUtilizationPct.toFixed(1)}%)` : '';
  return `${room.rackCount}${zh ? '柜' : 'R'} · ${room.deviceCount}${zh ? '设备' : 'dev'} · ${room.usedU}/${room.totalU}U${utilSuffix} · ${formatPowerLabel(room.measuredPowerW, room.ratedPowerW, zh)}`;
};

function resolveRackVisualColor(rack: BuildingRackTwinNode, lens: BuildingColorLens): { body: string; cap: string; bezel: string } {
  if (lens === 'alert') { const st = HEALTH_STYLE[rack.healthStatus]; return { body: st.rackBody, cap: st.color, bezel: '#1e293b' }; }
  if (lens === 'capacity') {
    if (rack.uUtilizationPct === null) return { body: '#94a3b8', cap: '#64748b', bezel: '#475569' };
    if (rack.uUtilizationPct >= 85) return { body: '#be123c', cap: '#e11d48', bezel: '#4c0519' };
    if (rack.uUtilizationPct >= 65) return { body: '#b45309', cap: '#f59e0b', bezel: '#451a03' };
    return { body: '#1d4ed8', cap: '#3b82f6', bezel: '#1e3a8a' };
  }
  if (lens === 'power') {
    if (rack.measuredPowerW !== null && rack.measuredPowerW > 0) {
      const ratio = rack.ratedPowerW && rack.ratedPowerW > 0 ? rack.measuredPowerW / rack.ratedPowerW : null;
      if ((ratio !== null && ratio >= 0.85) || rack.measuredPowerW >= 6000) return { body: '#be123c', cap: '#e11d48', bezel: '#4c0519' };
      if ((ratio !== null && ratio >= 0.65) || rack.measuredPowerW >= 3000) return { body: '#c2410c', cap: '#f97316', bezel: '#431407' };
      return { body: '#0369a1', cap: '#0ea5e9', bezel: '#0c4a6e' };
    }
    return rack.ratedPowerW !== null && rack.ratedPowerW > 0 ? { body: '#475569', cap: '#38bdf8', bezel: '#334155' } : { body: '#94a3b8', cap: '#cbd5e1', bezel: '#64748b' };
  }
  return { body: '#1e2b39', cap: rack.healthStatus === 'critical' ? '#e11d48' : rack.healthStatus === 'warning' ? '#d97706' : '#384d60', bezel: '#1e293b' };
}

function resolveRoomAccent(room: BuildingRoomTwinNode, lens: BuildingColorLens): { pad: string; border: string; aisle: string } {
  if (lens === 'alert') { const st = HEALTH_STYLE[room.healthStatus]; return { pad: st.pad, border: st.border, aisle: '#e2e8f0' }; }
  if (lens === 'capacity') {
    if (room.uUtilizationPct === null || room.rackCount === 0) return { pad: '#f8fafc', border: '#cbd5e1', aisle: '#e2e8f0' };
    if (room.uUtilizationPct >= 85) return { pad: '#fff1f2', border: '#e11d48', aisle: '#ffe4e6' };
    if (room.uUtilizationPct >= 65) return { pad: '#fffbeb', border: '#d97706', aisle: '#fef3c7' };
    return { pad: '#eff6ff', border: '#2563eb', aisle: '#dbeafe' };
  }
  if (lens === 'power') {
    if (room.measuredPowerW !== null && room.measuredPowerW > 0) {
      if (room.measuredPowerW >= 15000) return { pad: '#fff1f2', border: '#e11d48', aisle: '#ffe4e6' };
      if (room.measuredPowerW >= 6000) return { pad: '#fff7ed', border: '#ea580c', aisle: '#ffedd5' };
      return { pad: '#f0f9ff', border: '#0284c7', aisle: '#e0f2fe' };
    }
    return { pad: '#f8fafc', border: room.ratedPowerW !== null && room.ratedPowerW > 0 ? '#0ea5e9' : '#cbd5e1', aisle: '#e2e8f0' };
  }
  return { pad: room.rackCount > 0 ? '#f1f5f9' : '#f8fafc', border: room.rackCount > 0 ? '#94a3b8' : '#cbd5e1', aisle: '#e2e8f0' };
}

const perimeterSegments = (w: number, d: number, y: number, h: number, thick: number, offsetZ: number, offsetX: number, spanPad = 0): Array<{ pos: SceneVector; scl: SceneVector }> => [
  { pos: [0, y, d / 2 + offsetZ], scl: [w + spanPad, h, thick] },
  { pos: [0, y, -d / 2 - offsetZ], scl: [w + spanPad, h, thick] },
  { pos: [-w / 2 - offsetX, y, 0], scl: [thick, h, d + spanPad] },
  { pos: [w / 2 + offsetX, y, 0], scl: [thick, h, d + spanPad] },
];

const HealthBadgeIcon: React.FC<{ status: BuildingHealthStatus; size?: number }> = ({ status, size = 10 }) => {
  const style = { color: HEALTH_STYLE[status].color };
  if (status === 'critical' || status === 'warning') return <AlertTriangle size={size} style={style} />;
  if (status === 'normal') return <CheckCircle2 size={size} style={style} />;
  return status === 'maintenance' ? <Wrench size={size} style={style} /> : <HelpCircle size={size} style={style} />;
};

const HealthStatusPill: React.FC<{ status: BuildingHealthStatus; zh: boolean; className: string }> = ({ status, zh, className }) => {
  const st = HEALTH_STYLE[status];
  return <span className={className} style={{ background: st.pad, color: st.color }}><HealthBadgeIcon status={status} size={9} />{zh ? st.labelZh : st.labelEn}</span>;
};

const RoomTag: React.FC<{ room: BuildingRoomTwinNode; lens: BuildingColorLens; zh: boolean; isSelectedRoom: boolean }> = ({ room, lens, zh, isSelectedRoom }) => (
  <div className={`pointer-events-none select-none whitespace-nowrap rounded-lg border px-2.5 py-1 text-left shadow-md backdrop-blur transition-colors ${isSelectedRoom ? 'border-blue-500 bg-white/98 ring-2 ring-blue-500/20' : 'border-slate-200/95 bg-white/94'}`}>
    <div className="flex items-center gap-1.5 text-[11px] font-bold text-slate-900">
      <span>{room.name}</span>
      {(lens === 'alert' || room.alerting) && <HealthStatusPill status={room.healthStatus} zh={zh} className="inline-flex items-center gap-0.5 rounded px-1 py-[1px] text-[9px] font-semibold" />}
    </div>
    <div className="mt-0.5 text-[10px] font-mono text-slate-600">{formatRoomSummaryLine(room, zh)}</div>
  </div>
);

interface BoxMeshProps {
  geometry: THREE.BoxGeometry; pos?: SceneVector; scale: SceneVector; color: string;
  roughness?: number; metalness?: number; map?: THREE.Texture | null;
  emissive?: string; emissiveIntensity?: number; transparent?: boolean; opacity?: number;
  depthWrite?: boolean; castShadow?: boolean; receiveShadow?: boolean; onClick?: (e: any) => void;
}
const BoxMesh: React.FC<BoxMeshProps> = ({ geometry, pos, scale, castShadow, receiveShadow, onClick, map, ...mat }) => (
  <mesh geometry={geometry} position={pos} scale={scale} castShadow={castShadow} receiveShadow={receiveShadow} onClick={onClick}>
    <meshStandardMaterial {...mat} map={map ?? undefined} />
  </mesh>
);
const CylMesh: React.FC<{ pos: SceneVector; args: [number, number, number, number]; color: string; roughness: number; metalness?: number; castShadow?: boolean; receiveShadow?: boolean }> = ({ pos, args, color, roughness, metalness, castShadow, receiveShadow }) => (
  <mesh position={pos} castShadow={castShadow} receiveShadow={receiveShadow}><cylinderGeometry args={args} /><meshStandardMaterial color={color} roughness={roughness} metalness={metalness} /></mesh>
);

const makeSeededRand = (seed: number) => { let s = seed; return () => ((s = (s * 1664525 + 1013904223) % 4294967296) / 4294967296); };

function createBuildingProceduralTextures(): BuildingProceduralTextures {
  if (typeof document === 'undefined') return EMPTY_TEXTURES;
  const makeTex = (size: number, draw: (ctx: CanvasRenderingContext2D, s: number) => void, repeatX = 1, repeatY = 1): THREE.CanvasTexture | null => {
    const canvas = document.createElement('canvas'); canvas.width = size; canvas.height = size;
    const ctx = canvas.getContext('2d'); if (!ctx) return null;
    draw(ctx, size);
    const tex = new THREE.CanvasTexture(canvas);
    tex.wrapS = tex.wrapT = THREE.RepeatWrapping; tex.repeat.set(repeatX, repeatY);
    tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 4; tex.needsUpdate = true;
    return tex;
  };
  const raisedFloor = makeTex(256, (ctx, s) => {
    ctx.fillStyle = '#aabcc9'; ctx.fillRect(0, 0, s, s);
    const cell = s / 4;
    for (let y = 0; y < 4; y++) for (let x = 0; x < 4; x++) {
      ctx.fillStyle = (x + y) % 2 === 0 ? '#eef1f0' : '#e4ebee';
      ctx.fillRect(x * cell + 1, y * cell + 1, cell - 2, cell - 2);
      ctx.fillStyle = 'rgba(148, 163, 184, 0.14)';
      ctx.fillRect(x * cell + 4, y * cell + 4, 3, 3);
      ctx.fillRect((x + 1) * cell - 7, (y + 1) * cell - 7, 3, 3);
    }
    ctx.strokeStyle = 'rgba(65, 85, 106, 0.66)'; ctx.lineWidth = 1.74; ctx.beginPath();
    for (let i = 0; i <= 4; i++) { const p = i * cell; ctx.moveTo(p, 0); ctx.lineTo(p, s); ctx.moveTo(0, p); ctx.lineTo(s, p); }
    ctx.stroke();
  }, 5, 3);
  const rackDoor = makeTex(128, (ctx, s) => {
    ctx.fillStyle = '#1e293b'; ctx.fillRect(0, 0, s, s);
    ctx.strokeStyle = '#475569'; ctx.lineWidth = 6; ctx.strokeRect(3, 3, s - 6, s - 6);
    ctx.fillStyle = '#0f172a'; ctx.fillRect(14, 16, s - 28, s - 28);
    ctx.fillStyle = 'rgba(148, 163, 184, 0.22)';
    for (let y = 20; y < s - 16; y += 5) for (let x = 18; x < s - 18; x += 6) ctx.fillRect(x + ((y / 5) % 2) * 2, y, 2.5, 2.5);
    ctx.fillStyle = 'rgba(56, 189, 248, 0.35)'; ctx.fillRect(22, 10, s - 44, 3);
    ctx.fillStyle = '#94a3b8'; ctx.fillRect(s - 12, s * 0.42, 4, s * 0.16);
  });
  const contact = makeTex(128, (ctx) => { ctx.fillStyle = '#071829'; ctx.filter = 'blur(8px)'; ctx.fillRect(22, 22, 84, 84); });
  const groundPlaza = makeTex(256, (ctx, s) => {
    ctx.fillStyle = '#e2e9f1'; ctx.fillRect(0, 0, s, s);
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.22)'; ctx.lineWidth = 1.74; ctx.strokeRect(0, 0, s, s);
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.12)'; ctx.beginPath();
    ctx.moveTo(s / 2, 0); ctx.lineTo(s / 2, s); ctx.moveTo(0, s / 2); ctx.lineTo(s, s / 2); ctx.stroke();
  }, 36, 36);
  const grass = makeTex(256, (ctx, s) => {
    ctx.fillStyle = '#6f8e5f'; ctx.fillRect(0, 0, s, s);
    const rand = makeSeededRand(42);
    for (let i = 0; i < 48; i++) {
      const gx = rand() * s, gy = rand() * s, gr = 18 + rand() * 34;
      const g = ctx.createRadialGradient(gx, gy, 2, gx, gy, gr);
      g.addColorStop(0, rand() > 0.48 ? 'rgba(138, 168, 114, 0.24)' : 'rgba(84, 110, 74, 0.2)');
      g.addColorStop(1, 'rgba(111, 142, 95, 0)');
      ctx.fillStyle = g; ctx.fillRect(0, 0, s, s);
    }
    for (let i = 0; i < 1600; i++) { ctx.fillStyle = rand() > 0.48 ? 'rgba(164, 192, 138, 0.24)' : 'rgba(72, 98, 64, 0.2)'; ctx.fillRect(rand() * s, rand() * s, 1.5, 2.5); }
  }, 10, 10);
  const asphalt = makeTex(256, (ctx, s) => {
    ctx.fillStyle = '#4e5761'; ctx.fillRect(0, 0, s, s);
    const rand = makeSeededRand(1337);
    for (const bandY of [s * 0.28, s * 0.72]) {
      const g = ctx.createLinearGradient(0, bandY - 22, 0, bandY + 22);
      g.addColorStop(0, 'rgba(38, 44, 50, 0)'); g.addColorStop(0.5, 'rgba(38, 44, 50, 0.16)'); g.addColorStop(1, 'rgba(38, 44, 50, 0)');
      ctx.fillStyle = g; ctx.fillRect(0, bandY - 22, s, 44);
    }
    for (let i = 0; i < 2400; i++) { const v = Math.floor(64 + rand() * 44); ctx.fillStyle = `rgba(${v}, ${v + 4}, ${v + 9}, 0.36)`; ctx.fillRect(rand() * s, rand() * s, 1.6, 1.6); }
  }, 12, 12);
  return { raisedFloor, rackDoor, contact, groundPlaza, grass, asphalt };
}

const BuildingPhotorealEnvironment: React.FC = () => {
  const { gl, scene } = useThree();
  useEffect(() => {
    const pmrem = new THREE.PMREMGenerator(gl); pmrem.compileEquirectangularShader();
    const envScene = new THREE.Scene();
    const skyGeo = new THREE.SphereGeometry(50, 32, 16);
    const skyCanvas = document.createElement('canvas'); skyCanvas.width = 512; skyCanvas.height = 256;
    const ctx = skyCanvas.getContext('2d');
    if (ctx) {
      const grad = ctx.createLinearGradient(0, 0, 0, 256);
      ([[0, '#4f86c6'], [0.28, '#8ec5ef'], [0.47, '#e2f0fb'], [0.52, '#f8fafc'], [0.62, '#cbd5e1'], [1, '#64748b']] as const).forEach(([stop, col]) => grad.addColorStop(stop, col));
      ctx.fillStyle = grad; ctx.fillRect(0, 0, 512, 256);
      ctx.fillStyle = 'rgba(255, 255, 255, 0.55)';
      for (const [cx, cy, rx, ry] of [[90, 62, 58, 16], [220, 48, 72, 18], [370, 70, 64, 15], [460, 54, 48, 14]]) { ctx.beginPath(); ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2); ctx.fill(); }
      const sunGrad = ctx.createRadialGradient(135, 68, 2, 135, 68, 34);
      sunGrad.addColorStop(0, 'rgba(255, 252, 240, 1)'); sunGrad.addColorStop(0.4, 'rgba(255, 248, 220, 0.55)'); sunGrad.addColorStop(1, 'rgba(255, 248, 220, 0)');
      ctx.fillStyle = sunGrad; ctx.fillRect(95, 28, 80, 80);
    }
    const skyTex = new THREE.CanvasTexture(skyCanvas); skyTex.colorSpace = THREE.SRGBColorSpace;
    const skyMat = new THREE.MeshBasicMaterial({ map: skyTex, side: THREE.BackSide });
    envScene.add(new THREE.Mesh(skyGeo, skyMat));
    const envRT = pmrem.fromScene(envScene, 0.035);
    const prevEnv = scene.environment; scene.environment = envRT.texture;
    skyGeo.dispose(); skyMat.dispose(); skyTex.dispose(); pmrem.dispose();
    return () => { scene.environment = prevEnv; envRT.dispose(); };
  }, [gl, scene]);
  return null;
};

const Contact: React.FC<{ map: THREE.CanvasTexture | null; pos: SceneVector; width: number; depth: number; strength?: number }> = ({ map, pos, width, depth, strength = 0.45 }) =>
  map ? <mesh position={pos} rotation={[-Math.PI / 2, 0, 0]} raycast={() => {}}><planeGeometry args={[width, depth]} /><meshBasicMaterial map={map} transparent opacity={strength} depthWrite={false} /></mesh> : null;

const MonumentSignFace: React.FC<{ title: string }> = ({ title }) => {
  const texture = useMemo(() => {
    if (typeof document === 'undefined') return null;
    const canvas = document.createElement('canvas'); canvas.width = 512; canvas.height = 320;
    const ctx = canvas.getContext('2d'); if (!ctx) return null;
    const bg = ctx.createLinearGradient(0, 0, 512, 320); bg.addColorStop(0, '#13212f'); bg.addColorStop(1, '#1e2f40');
    ctx.fillStyle = bg; ctx.fillRect(0, 0, 512, 320);
    ctx.fillStyle = '#38bdf8';
    for (let i = 0; i < 3; i++) { const y = 78 - i * 11; ctx.fillRect(44 + i * 24, y, 16, 128 - y); }
    ctx.fillStyle = '#f1f5f9'; ctx.font = 'bold 58px Arial, sans-serif'; ctx.fillText('NEXORA', 132, 124);
    ctx.fillStyle = 'rgba(56, 189, 248, 0.72)'; ctx.fillRect(44, 156, 424, 3);
    ctx.fillStyle = '#e2e8f0'; ctx.font = '600 44px Arial, sans-serif'; ctx.fillText((title || 'DATA CENTER').slice(0, 18), 44, 224);
    ctx.fillStyle = '#94a3b8'; ctx.font = '500 22px Arial, sans-serif'; ctx.fillText('DATA CENTER CAMPUS', 44, 268);
    const tex = new THREE.CanvasTexture(canvas); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 4; return tex;
  }, [title]);
  useEffect(() => () => texture?.dispose(), [texture]);
  return texture ? <mesh position={[0, 0.59, 0.084]}><planeGeometry args={[1.04, 0.65]} /><meshStandardMaterial map={texture} roughness={0.34} metalness={0.2} /></mesh> : null;
};

const BuildingCampusGrounds: React.FC<{ slabWidth: number; slabDepth: number; title: string; unitBox: THREE.BoxGeometry; textures: BuildingProceduralTextures }> = ({ slabWidth, slabDepth, title, unitBox, textures }) => {
  const halfW = slabWidth / 2, halfD = slabDepth / 2, roadZ = halfD + 4.4, roadW = Math.max(slabWidth + 72, 84);
  const sideRoadX = halfW + 4.6, sideRoadNorthEnd = -halfD - 38;
  const sideRoadCenterZ = (sideRoadNorthEnd + (roadZ - 1.5)) / 2, sideRoadD = (roadZ - 1.5) - sideRoadNorthEnd;
  const parkCenterX = sideRoadX + 4.22, parkStartZ = -halfD + 2.4, parkPitchZ = 2.85;
  const northLeftStart = -roadW / 2, northLeftEnd = sideRoadX - 2.1, northRightStart = sideRoadX + 2.1, northRightEnd = roadW / 2;
  const filletGeo = useMemo(() => {
    const r = 0.8, s = new THREE.Shape();
    s.moveTo(0, 0); s.lineTo(r, 0); s.absarc(r, r, r, -Math.PI / 2, Math.PI, true); s.lineTo(0, 0);
    const g = new THREE.ExtrudeGeometry(s, { depth: 0.032, bevelEnabled: false, curveSegments: 10 });
    g.rotateX(Math.PI / 2); return g;
  }, []);
  useEffect(() => () => filletGeo.dispose(), [filletGeo]);
  const lampPositions = useMemo(() => [
    { x: -halfW * 0.68, z: roadZ - 1.82, rotY: 0 }, { x: halfW * 0.68, z: roadZ - 1.82, rotY: 0 }, { x: -halfW - 3.55, z: roadZ - 1.82, rotY: 0 },
    { x: sideRoadX - 1.68, z: -halfD * 0.55, rotY: Math.PI / 2 }, { x: sideRoadX - 1.68, z: halfD * 0.35, rotY: Math.PI / 2 }, { x: sideRoadX + 1.68, z: -halfD * 0.85, rotY: -Math.PI / 2 },
  ], [halfW, halfD, roadZ, sideRoadX]);
  const gardenIslands: Array<[SceneVector, SceneVector, SceneVector]> = [
    [[-halfW - 4.35, 0.025, -0.3], [3.1, 0.06, slabDepth + 5.0], [2.75, 0.05, slabDepth + 4.6]],
    [[-1.45, 0.025, -halfD - 4.55], [slabWidth + 8.9, 0.06, 3.2], [slabWidth + 8.55, 0.05, 2.85]],
    [[0.4, 0.025, roadZ + 2.6], [slabWidth + 11.0, 0.06, 1.75], [slabWidth + 10.6, 0.05, 1.45]],
  ];
  const dashCount = Math.floor(roadW / 3.4), sideDashCount = Math.floor(sideRoadD / 3.2);
  return (
    <group name="CAMPUS_INFRASTRUCTURE" position={[0, -0.2, 0]}>
      <BoxMesh geometry={unitBox} pos={[1.8, -0.02, 0.6]} scale={[slabWidth + 20.1, 0.06, slabDepth + 17.5]} color="#d4dce4" roughness={0.88} metalness={0.02} receiveShadow />
      <BoxMesh geometry={unitBox} pos={[1.8, -0.035, 0.6]} scale={[slabWidth + 20.7, 0.04, slabDepth + 18.1]} color="#c4cfd9" roughness={0.84} metalness={0.03} receiveShadow />
      <Contact map={textures.contact} pos={[0, 0.014, 0]} width={slabWidth * 1.69} depth={slabDepth * 1.68} strength={0.5} />
      {gardenIslands.map(([pos, border, lawn], i) => (
        <group key={`garden-${i}`} position={pos}>
          <BoxMesh geometry={unitBox} scale={border} color="#cbd5e1" roughness={0.78} receiveShadow />
          <BoxMesh geometry={unitBox} pos={[0, 0.02, 0]} scale={lawn} color="#e4ebe0" map={textures.grass} roughness={0.94} receiveShadow />
        </group>
      ))}
      <BoxMesh geometry={unitBox} pos={[0, 0.028, roadZ]} scale={[roadW, 0.032, 3.1]} color="#dde2e7" map={textures.asphalt} roughness={0.9} metalness={0.02} receiveShadow />
      <BoxMesh geometry={unitBox} pos={[sideRoadX, 0.028, sideRoadCenterZ]} scale={[2.6, 0.032, sideRoadD]} color="#dde2e7" map={textures.asphalt} roughness={0.9} metalness={0.02} receiveShadow />
      <mesh geometry={filletGeo} position={[sideRoadX - 1.3, 0.044, roadZ - 1.55]} rotation={[0, Math.PI, 0]} receiveShadow><meshStandardMaterial color="#4e5761" roughness={0.9} metalness={0.02} /></mesh>
      <mesh geometry={filletGeo} position={[sideRoadX + 1.3, 0.044, roadZ - 1.55]} rotation={[0, Math.PI / 2, 0]} receiveShadow><meshStandardMaterial color="#4e5761" roughness={0.9} metalness={0.02} /></mesh>
      <BoxMesh geometry={unitBox} pos={[0, 0.052, roadZ + 1.6]} scale={[roadW, 0.072, 0.12]} color="#dde2e4" roughness={0.74} receiveShadow />
      <BoxMesh geometry={unitBox} pos={[(northLeftStart + northLeftEnd) / 2, 0.052, roadZ - 1.6]} scale={[northLeftEnd - northLeftStart, 0.072, 0.12]} color="#dde2e4" roughness={0.74} receiveShadow />
      <BoxMesh geometry={unitBox} pos={[(northRightStart + northRightEnd) / 2, 0.052, roadZ - 1.6]} scale={[northRightEnd - northRightStart, 0.072, 0.12]} color="#dde2e4" roughness={0.74} receiveShadow />
      {[-1, 1].map((side) => <BoxMesh key={`scurb-${side}`} geometry={unitBox} pos={[sideRoadX + side * 1.36, 0.052, (sideRoadNorthEnd + (roadZ - 2.35)) / 2]} scale={[0.12, 0.072, (roadZ - 2.35) - sideRoadNorthEnd]} color="#dde2e4" roughness={0.74} receiveShadow />)}
      {Array.from({ length: dashCount }, (_, idx) => { const x = -roadW / 2 + 1.6 + idx * 3.4; return Math.abs(x) < 1.9 || Math.abs(x - sideRoadX) < 1.8 ? null : <BoxMesh key={`dash-${idx}`} geometry={unitBox} pos={[x, 0.047, roadZ]} scale={[1.25, 0.005, 0.075]} color="#f2b824" roughness={0.68} />; })}
      {Array.from({ length: sideDashCount }, (_, idx) => <BoxMesh key={`sdash-${idx}`} geometry={unitBox} pos={[sideRoadX, 0.047, sideRoadNorthEnd + 1.4 + idx * 3.2]} scale={[0.075, 0.005, 1.15]} color="#f2b824" roughness={0.68} />)}
      {[-1.2, -0.8, -0.4, 0, 0.4, 0.8, 1.2].map((dz, idx) => <BoxMesh key={`cw-${idx}`} geometry={unitBox} pos={[0, 0.048, roadZ + dz]} scale={[2.05, 0.005, 0.165]} color="#e9edf2" roughness={0.68} />)}
      <BoxMesh geometry={unitBox} pos={[0, 0.038, halfD + 1.95]} scale={[3.4, 0.04, 1.95]} color="#dde4ec" roughness={0.74} metalness={0.04} receiveShadow />
      {[-1, 1].map((side) => { const bedW = Math.max(2.2, halfW - 1.8); return <BoxMesh key={`planter-${side}`} geometry={unitBox} pos={[side * (1.85 + bedW / 2), 0.13, halfD + 1.85]} scale={[bedW, 0.2, 1.0]} color="#e2e7ec" roughness={0.7} metalness={0.04} castShadow receiveShadow />; })}
      {[0, 1, 2].map((slot) => (
        <group key={`park-${slot}`} position={[parkCenterX, 0.028, parkStartZ + slot * parkPitchZ]}>
          <BoxMesh geometry={unitBox} scale={[5.3, 0.028, 2.65]} color="#535d67" map={textures.asphalt} roughness={0.9} receiveShadow />
          {[-1.29, 1.29].map((lz) => <BoxMesh key={lz} geometry={unitBox} pos={[0, 0.019, lz]} scale={[5.24, 0.005, 0.09]} color="#f2b824" roughness={0.68} />)}
          <BoxMesh geometry={unitBox} pos={[2.58, 0.019, 0]} scale={[0.09, 0.005, 2.67]} color="#f2b824" roughness={0.68} />
          <BoxMesh geometry={unitBox} pos={[2.12, 0.048, 0]} scale={[0.16, 0.08, 1.85]} color="#cbd5e1" roughness={0.82} castShadow receiveShadow />
        </group>
      ))}
      <GlbErrorBoundary>
        <React.Suspense fallback={null}>
          <Contact map={textures.contact} pos={[parkCenterX, 0.043, parkStartZ]} width={5.4} depth={2.55} strength={0.52} />
          <GlbModelInstance url={BUILDING_GLB_URLS.bmwX5} position={[parkCenterX, 0.042, parkStartZ]} />
          <Contact map={textures.contact} pos={[parkCenterX + 0.14, 0.043, parkStartZ + parkPitchZ * 2]} width={5.1} depth={2.35} strength={0.50} />
          <GlbModelInstance url={BUILDING_GLB_URLS.teslaModel3} position={[parkCenterX + 0.14, 0.042, parkStartZ + parkPitchZ * 2]} />
        </React.Suspense>
      </GlbErrorBoundary>
      <group name="OUTDOOR_UTILITY_YARD" position={[-halfW - 1.55, 0.04, -halfD * 0.15]}>
        <BoxMesh geometry={unitBox} pos={[0, 0.03, 0]} scale={[1.95, 0.06, 4.2]} color="#cbd5e1" roughness={0.78} metalness={0.08} receiveShadow />
        {[-1.05, 1.05].map((dz, idx) => (
          <group key={`gen-${idx}`} position={[0, 0.52, dz]}>
            <BoxMesh geometry={unitBox} scale={[1.2, 0.92, 1.55]} color="#dce4ee" roughness={0.42} metalness={0.32} castShadow receiveShadow />
            <BoxMesh geometry={unitBox} pos={[0, 0.48, 0]} scale={[1.24, 0.06, 1.59]} color="#475569" roughness={0.38} metalness={0.42} />
            <BoxMesh geometry={unitBox} pos={[-0.61, 0.06, 0]} scale={[0.04, 0.5, 1.1]} color="#64748b" roughness={0.5} metalness={0.38} />
          </group>
        ))}
      </group>
      <group position={[-2.5, 0.04, halfD + 2.4]}>
        <BoxMesh geometry={unitBox} pos={[0, 0.1, 0]} scale={[1.3, 0.2, 0.34]} color="#64748b" roughness={0.55} metalness={0.22} castShadow />
        <BoxMesh geometry={unitBox} pos={[0, 0.58, 0]} scale={[1.14, 0.76, 0.16]} color="#1e293b" roughness={0.34} metalness={0.42} castShadow />
        <MonumentSignFace title={title} />
      </group>
      <Planting width={slabWidth} depth={slabDepth} />
      {lampPositions.map((lp, idx) => (
        <group key={`lamp-${idx}`} position={[lp.x, 0.02, lp.z]} rotation={[0, lp.rotY, 0]}>
          <BoxMesh geometry={unitBox} pos={[0, 0.03, 0]} scale={[0.26, 0.06, 0.26]} color="#334155" roughness={0.52} metalness={0.48} castShadow />
          <CylMesh pos={[0, 0.16, 0]} args={[0.085, 0.105, 0.22, 12]} color="#334155" roughness={0.42} metalness={0.55} castShadow />
          <CylMesh pos={[0, 1.56, 0]} args={[0.036, 0.062, 2.75, 12]} color="#1e293b" roughness={0.36} metalness={0.65} castShadow />
          <mesh position={[0, 2.98, 0.28]} rotation={[Math.PI / 2 - 0.14, 0, 0]} castShadow><cylinderGeometry args={[0.024, 0.032, 0.62, 10]} /><meshStandardMaterial color="#1e293b" roughness={0.36} metalness={0.65} /></mesh>
          <mesh position={[0, 2.86, 0.16]} rotation={[Math.PI / 3.2, 0, 0]}><cylinderGeometry args={[0.012, 0.012, 0.34, 8]} /><meshStandardMaterial color="#334155" roughness={0.4} metalness={0.6} /></mesh>
          <BoxMesh geometry={unitBox} pos={[0, 3.04, 0.62]} scale={[0.24, 0.048, 0.36]} color="#26323e" roughness={0.34} metalness={0.62} castShadow />
          <BoxMesh geometry={unitBox} pos={[0, 3.012, 0.62]} scale={[0.18, 0.01, 0.26]} color="#f8f2dd" emissive="#fde68a" emissiveIntensity={0.28} roughness={0.25} />
        </group>
      ))}
    </group>
  );
};

class GlbErrorBoundary extends React.Component<{ children: React.ReactNode; fallback?: React.ReactNode }, { hasError: boolean }> {
  state = { hasError: false };
  static getDerivedStateFromError() { return { hasError: true }; }
  componentDidCatch(error: Error) { console.error('[BuildingTwin] GLB load failed', error); }
  render() { return this.state.hasError ? this.props.fallback ?? null : this.props.children; }
}

const GlbModelInstance: React.FC<{ url: string; position?: SceneVector; scale?: SceneVector; rotation?: SceneVector }> = ({ url, position = [0, 0, 0], scale = [1, 1, 1], rotation = [0, 0, 0] }) => {
  const { scene } = useGLTF(url);
  const cloned = useMemo(() => { const c = scene.clone(true); c.traverse((o) => { if ((o as THREE.Mesh).isMesh) { o.castShadow = true; o.receiveShadow = true; } }); return c; }, [scene]);
  return <primitive object={cloned} position={position} scale={scale} rotation={rotation} />;
};

const BuildingArchitecturalShellExtras: React.FC<{ floorCount: number; slabWidth: number; slabDepth: number; unitBox: THREE.BoxGeometry; contact: THREE.CanvasTexture | null }> = ({ floorCount, slabWidth, slabDepth, unitBox, contact }) => {
  const roofY = Math.max(1, floorCount) * FLOOR_PITCH_NORMAL;
  return (
    <>
      <group name="BUILDING_PLINTH" position={[0, -0.14, 0]}>
        <BoxMesh geometry={unitBox} pos={[0, -0.05, 0]} scale={[slabWidth + 1.9, 0.14, slabDepth + 1.9]} color="#cbd5e1" roughness={0.78} metalness={0.05} receiveShadow />
        <BoxMesh geometry={unitBox} pos={[0, 0.03, 0]} scale={[slabWidth + 0.72, 0.16, slabDepth + 0.72]} color="#334155" roughness={0.62} metalness={0.18} receiveShadow castShadow />
        <BoxMesh geometry={unitBox} pos={[0, -0.01, slabDepth / 2 + 0.62]} scale={[Math.min(5.2, slabWidth * 0.42), 0.1, 0.95]} color="#94a3b8" roughness={0.7} metalness={0.08} receiveShadow />
      </group>
      <group position={[0, roofY, 0]}>
        <RoofDeck width={slabWidth} depth={slabDepth} />
        <Contact map={contact} pos={[0, 0.111, -1.45]} width={8.8} depth={4.88} strength={0.63} />
        {[-1, 1].map((s) => <Contact key={s} map={contact} pos={[s * (slabWidth / 4 - 0.095), 0.112, slabDepth * 0.21]} width={slabWidth * 0.6} depth={3.49} />)}
      </group>
      <GlbErrorBoundary>
        <React.Suspense fallback={null}>
          <GlbModelInstance url={BUILDING_GLB_URLS.entranceCanopy} position={[0, -0.113, slabDepth / 2 + 0.905]} scale={[1.08, 1.14, 1.34]} />
          <GlbModelInstance url={BUILDING_GLB_URLS.riserShaft} position={[-slabWidth / 2 + 0.62, 0, -slabDepth / 2 + 0.58]} scale={[0.78, roofY, 0.78]} />
          <GlbModelInstance url={BUILDING_GLB_URLS.rooftopHvac} position={[0, roofY + 0.112, -1.45]} />
        </React.Suspense>
      </GlbErrorBoundary>
    </>
  );
};

const BuildingCameraRig: React.FC<{
  cameraView: BuildingViewMode; floorCount: number; activeFloorIndex: number | null; slabWidth: number; slabDepth: number;
  focusNonce: number; containerSize: { width: number; height: number }; controlsRef: React.RefObject<any>;
}> = ({ cameraView, floorCount, activeFloorIndex, slabWidth, slabDepth, focusNonce, containerSize, controlsRef }) => {
  const { camera, size, invalidate } = useThree();
  const targetPosRef = useRef<THREE.Vector3 | null>(null);
  const targetLookRef = useRef<THREE.Vector3 | null>(null);
  const initializedRef = useRef(false);
  const snapToTarget = useCallback((pos: THREE.Vector3, look: THREE.Vector3) => {
    camera.position.copy(pos);
    if (controlsRef.current) { controlsRef.current.target.copy(look); controlsRef.current.update(); } else camera.lookAt(look);
    targetPosRef.current = null; targetLookRef.current = null;
  }, [camera, controlsRef]);
  useEffect(() => {
    const viewW = Math.max(1, containerSize.width || size.width), viewH = Math.max(1, containerSize.height || size.height);
    const view = VIEWS[cameraView === 'overview' && activeFloorIndex !== null ? 'cutaway' : cameraView];
    const pitch = cameraView === 'exploded' ? FLOOR_PITCH_EXPLODED : FLOOR_PITCH_NORMAL;
    const levels = activeFloorIndex ?? Math.max(0, floorCount - 1);
    const exterior = cameraView === 'overview' && activeFloorIndex === null;
    const height = levels * pitch + (exterior ? FLOOR_PITCH_NORMAL + 0.38 : CUTAWAY_WALL_HEIGHT);
    const focusY = cameraView === 'top' ? levels * pitch : Math.max(0.28, height * 0.5 - 0.85);
    const az = THREE.MathUtils.degToRad(view.azimuth), el = THREE.MathUtils.degToRad(view.elevation);
    const outward = new THREE.Vector3(Math.cos(el) * Math.sin(az), Math.sin(el), Math.cos(el) * Math.cos(az));
    const right = new THREE.Vector3(Math.cos(az), 0, -Math.sin(az));
    const up = outward.clone().cross(right);
    const tanV = Math.tan(THREE.MathUtils.degToRad(CAMERA_FOV / 2)), tanH = tanV * (viewW / viewH);
    let dist = 0;
    for (const x of [-1, 1]) for (const z of [-1, 1]) for (const y of [-0.2, height]) {
      const pt = new THREE.Vector3(x * (slabWidth / 2 + 0.31), y - focusY, z * (slabDepth / 2 + 0.31));
      dist = Math.max(dist, Math.max(Math.abs(pt.dot(right)) / tanH, Math.abs(pt.dot(up)) / tanV) * view.padding + pt.dot(outward));
    }
    const look = new THREE.Vector3(0, focusY, 0);
    if ((camera as THREE.PerspectiveCamera).isPerspectiveCamera) {
      const persp = camera as THREE.PerspectiveCamera;
      const neededFar = Math.max(1500, dist * 6);
      if (persp.far < neededFar) {
        persp.far = neededFar;
        persp.updateProjectionMatrix();
      }
    }
    targetPosRef.current = look.clone().addScaledVector(outward, dist);
    targetLookRef.current = look;
    if (!initializedRef.current) { snapToTarget(targetPosRef.current, targetLookRef.current); initializedRef.current = true; }
    invalidate();
  }, [cameraView, floorCount, activeFloorIndex, slabWidth, slabDepth, focusNonce, containerSize.width, containerSize.height, size.width, size.height, snapToTarget, invalidate]);
  useFrame((state, delta) => {
    if (!targetPosRef.current || !targetLookRef.current) return;
    const t = 1 - Math.exp(-Math.min(delta, 0.064) * 7.8);
    camera.position.lerp(targetPosRef.current, t);
    if (controlsRef.current) { controlsRef.current.target.lerp(targetLookRef.current, t); controlsRef.current.update(); }
    if (camera.position.distanceTo(targetPosRef.current) < 0.06) snapToTarget(targetPosRef.current, targetLookRef.current);
    state.invalidate();
  });
  return null;
};

const _instRoomRackDummy = new THREE.Object3D();
const _instRoomRackColor = new THREE.Color();

const InstancedRoomRacks: React.FC<{ racks: BuildingRackTwinNode[]; lens: BuildingColorLens; dimmed: boolean; unitBox: THREE.BoxGeometry }> = React.memo(({ racks, lens, dimmed, unitBox }) => {
  const bodyRef = useRef<THREE.InstancedMesh>(null), capRef = useRef<THREE.InstancedMesh>(null);
  useEffect(() => {
    const body = bodyRef.current, cap = capRef.current;
    if (!body || !cap) return;
    racks.forEach((rk, i) => {
      const v = resolveRackVisualColor(rk, lens);
      _instRoomRackDummy.position.set(rk.x, 0.05 + RACK_HEIGHT_M / 2, rk.z);
      _instRoomRackDummy.rotation.set(0, rk.rotationY, 0);
      _instRoomRackDummy.scale.set(rk.width, RACK_HEIGHT_M, rk.depth);
      _instRoomRackDummy.updateMatrix();
      body.setMatrixAt(i, _instRoomRackDummy.matrix);
      body.setColorAt(i, _instRoomRackColor.set(v.body));
      _instRoomRackDummy.position.set(rk.x, 0.05 + RACK_HEIGHT_M + 0.025, rk.z);
      _instRoomRackDummy.scale.set(rk.width * 0.92, 0.045, rk.depth * 0.92);
      _instRoomRackDummy.updateMatrix();
      cap.setMatrixAt(i, _instRoomRackDummy.matrix);
      cap.setColorAt(i, _instRoomRackColor.set(v.cap));
    });
    for (const m of [body, cap]) { m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true; }
  }, [racks, lens]);
  return (
    <group>
      <instancedMesh ref={bodyRef} args={[unitBox, undefined, racks.length]} castShadow={!dimmed} receiveShadow><meshStandardMaterial roughness={0.38} metalness={0.32} transparent={dimmed} opacity={dimmed ? 0.25 : 0.98} /></instancedMesh>
      <instancedMesh ref={capRef} args={[unitBox, undefined, racks.length]}><meshStandardMaterial roughness={0.32} metalness={0.18} transparent={dimmed} opacity={dimmed ? 0.22 : 1} /></instancedMesh>
    </group>
  );
});

const ArchitecturalFloorSlab: React.FC<{
  floor: BuildingFloorTwinNode; slabWidth: number; slabDepth: number; cameraView: BuildingViewMode;
  isSingleFloor: boolean; showFloorBadge: boolean; isActiveFloor: boolean; anyFloorSelected: boolean; lens: BuildingColorLens;
  selectedRoomId: string | null; hoveredRoomId: string | null; zh: boolean; unitBox: THREE.BoxGeometry;
  textures: BuildingProceduralTextures; onSelectFloor: (floorId: string) => void;
  onSelectRoom: (room: BuildingRoomTwinNode, floorId: string) => void;
  onHoverRoom: (roomId: string | null) => void; onDoubleClickRoom: (room: BuildingRoomTwinNode) => void;
}> = React.memo(({ floor, slabWidth, slabDepth, cameraView, isSingleFloor, showFloorBadge, isActiveFloor, anyFloorSelected, lens, selectedRoomId, hoveredRoomId, zh, unitBox, textures, onSelectFloor, onSelectRoom, onHoverRoom, onDoubleClickRoom }) => {
  const groupRef = useRef<THREE.Group>(null);
  const isCutawayStyle = cameraView !== 'overview' || isActiveFloor;
  const targetY = floor.levelIndex * (cameraView === 'exploded' ? FLOOR_PITCH_EXPLODED : FLOOR_PITCH_NORMAL);
  const initialHeight = useRef(targetY);
  const dimmed = anyFloorSelected && !isActiveFloor;
  useFrame((state, delta) => {
    if (!groupRef.current) return;
    const diff = Math.abs(groupRef.current.position.y - targetY);
    if (diff < 0.002) { if (diff !== 0) groupRef.current.position.y = targetY; return; }
    groupRef.current.position.y = THREE.MathUtils.lerp(groupRef.current.position.y, targetY, 1 - Math.exp(-Math.min(delta, 0.064) * 9.2));
    state.invalidate();
  });
  const slabOpacity = dimmed ? 0.3 : 1;
  const trimColor = isActiveFloor ? '#0ea5e9' : floor.healthStatus === 'critical' ? '#e11d48' : floor.healthStatus === 'warning' ? '#f59e0b' : '#64748b';
  const handleFloorClick = (e: any) => { e.stopPropagation(); onSelectFloor(floor.id); };
  return (
    <group ref={groupRef} position={[0, initialHeight.current, 0]} name={`FLOOR_${floor.label}`}>
      <BoxMesh geometry={unitBox} pos={[0, -0.045, 0]} scale={[slabWidth + 0.24, 0.14, slabDepth + 0.24]} color={isActiveFloor ? '#1e293b' : '#334155'} roughness={0.48} metalness={0.28} transparent={dimmed} opacity={slabOpacity} receiveShadow castShadow={!dimmed} onClick={handleFloorClick} />
      <BoxMesh geometry={unitBox} pos={[0, 0.07, 0]} scale={[slabWidth, 0.09, slabDepth]} color={isActiveFloor ? '#f8fafc' : '#eef2f6'} map={textures.raisedFloor} roughness={0.56} metalness={0.08} transparent={dimmed} opacity={slabOpacity} receiveShadow onClick={handleFloorClick} />
      <BoxMesh geometry={unitBox} pos={[0, 0.015, slabDepth / 2 + 0.125]} scale={[slabWidth + 0.24, 0.045, 0.03]} color={trimColor} emissive={isActiveFloor || floor.healthStatus === 'critical' ? trimColor : '#000000'} emissiveIntensity={isActiveFloor ? 0.55 : floor.healthStatus === 'critical' ? 0.45 : 0} roughness={0.32} metalness={0.35} transparent={dimmed} opacity={dimmed ? 0.25 : 1} />
      {isCutawayStyle ? <SectionWalls width={slabWidth} depth={slabDepth} faded={dimmed} /> : <CurtainWall width={slabWidth} depth={slabDepth} ground={floor.levelIndex === 0} faded={dimmed} analysis={lens !== 'standard'} />}
      {showFloorBadge && (
        <Html position={[-slabWidth / 2 - 0.55, 0.25, slabDepth / 2 + 0.15]} center zIndexRange={[10, 0]}>
          <button type="button" onClick={() => onSelectFloor(floor.id)} className={`pointer-events-auto flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-bold shadow-sm transition-all ${isActiveFloor ? 'border-blue-600 bg-blue-600 text-white' : 'border-slate-300 bg-white/95 text-slate-700 hover:border-blue-400 hover:text-blue-600'}`}>
            <span>{floor.label}</span>{floor.alerting && <span className="h-2 w-2 rounded-full bg-rose-500" />}
          </button>
        </Html>
      )}
      {floor.rooms.map((room) => {
        const accent = resolveRoomAccent(room, lens);
        const isSelectedRoom = selectedRoomId === room.id, isHoveredRoom = hoveredRoomId === room.id;
        const showRackLabels = isCutawayStyle && !dimmed && (isSingleFloor || isActiveFloor || isHoveredRoom || cameraView === 'top') && room.rackNodes.length > 0 && room.rackNodes.length <= 16;
        const showRoomTag = !dimmed && isCutawayStyle && !(isSingleFloor && floor.rooms.length === 1) && (isSelectedRoom || isHoveredRoom || ((isActiveFloor || isSingleFloor) && floor.rooms.length <= 3));
        const edgeColor = isSelectedRoom || isHoveredRoom ? '#2563eb' : accent.border;
        const rowZCenters = Array.from(new Set(room.rackNodes.map((rn) => Number(rn.z.toFixed(2))))).sort((a, b) => a - b);
        return (
          <group key={room.id} name={`ROOM_${room.name}`} position={[room.x, 0.12, room.z]}
            onPointerOver={(e) => { e.stopPropagation(); onHoverRoom(room.id); }} onPointerOut={(e) => { e.stopPropagation(); onHoverRoom(null); }}
            onClick={(e) => { e.stopPropagation(); onSelectRoom(room, floor.id); }} onDoubleClick={(e) => { e.stopPropagation(); onDoubleClickRoom(room); }}>
            <BoxMesh geometry={unitBox} pos={[0, 0.025, 0]} scale={[room.width, 0.05, room.depth]} color={isSelectedRoom ? '#dbeafe' : accent.pad} map={textures.raisedFloor} roughness={0.58} metalness={0.08} transparent={dimmed} opacity={dimmed ? 0.25 : 0.98} receiveShadow />
            {isCutawayStyle && !dimmed && <FloorInlays width={room.width} depth={room.depth} />}
            {rowZCenters.length > 1 && rowZCenters.slice(0, -1).map((zA, idx) => {
              const midZ = (zA + rowZCenters[idx + 1]) / 2;
              const aisleDepth = Math.max(0.28, Math.min(0.65, (rowZCenters[idx + 1] - zA) * 0.42));
              const aisleW = Math.max(0.5, room.width - 0.5);
              return (
                <group key={`aisle-${idx}`}>
                  <BoxMesh geometry={unitBox} pos={[0, 0.052, midZ]} scale={[aisleW, 0.008, aisleDepth]} color={lens === 'standard' ? '#dbeafe' : accent.aisle} roughness={0.68} metalness={0.08} transparent={dimmed} opacity={dimmed ? 0.2 : 0.9} receiveShadow />
                  {!dimmed && <mesh geometry={unitBox} position={[0, RACK_HEIGHT_M + 0.05, midZ]} scale={[aisleW * 0.88, 0.02, aisleDepth]}><meshPhysicalMaterial color="#bae6fd" roughness={0.12} metalness={0.15} clearcoat={0.8} transparent opacity={0.28} depthWrite={false} /></mesh>}
                </group>
              );
            })}
            {perimeterSegments(room.width, room.depth, 0.06, 0.06, 0.05, -0.025, -0.025).map((edge, ei) => (
              <BoxMesh key={`edge-${ei}`} geometry={unitBox} pos={edge.pos} scale={edge.scl} color={edgeColor} roughness={0.4} transparent={dimmed} opacity={dimmed ? 0.25 : ei === 0 ? 1 : 0.75} />
            ))}
            {room.rackNodes.length > INSTANCED_RACK_THRESHOLD ? (
              <InstancedRoomRacks racks={room.rackNodes} lens={lens} dimmed={dimmed} unitBox={unitBox} />
            ) : room.rackNodes.map((rk) => {
              const v = resolveRackVisualColor(rk, lens);
              const body = <BoxMesh geometry={unitBox} pos={[0, RACK_HEIGHT_M / 2, 0]} scale={[rk.width, RACK_HEIGHT_M, rk.depth]} color={v.body} roughness={0.38} metalness={0.32} transparent={dimmed} opacity={dimmed ? 0.24 : 0.98} castShadow={!dimmed} receiveShadow />;
              const detailed = isCutawayStyle && !dimmed && lens === 'standard' && rk.totalU === 42 && room.rackNodes.length <= 8 && (isActiveFloor || isSingleFloor);
              const isAlerting = rk.healthStatus === 'critical' || rk.healthStatus === 'warning';
              return (
                <group key={rk.id} name={`RACK_${rk.name}`} position={[rk.x, 0.05, rk.z]} rotation={[0, rk.rotationY, 0]}>
                  {isCutawayStyle && !dimmed && <Contact map={textures.contact} pos={[0, 0.002, 0]} width={rk.width * 2.14} depth={rk.depth * 1.84} strength={0.74} />}
                  {detailed ? (
                    <GlbErrorBoundary fallback={body}><React.Suspense fallback={body}><GlbModelInstance url="/assets/3d/rack_42u_600x1000.glb" position={[0, RACK_GLB_OFFSET_Y, 0]} scale={[rk.width / RACK_GLB_WIDTH_M, 1, rk.depth / RACK_GLB_DEPTH_M]} /></React.Suspense></GlbErrorBoundary>
                  ) : body}
                  {!detailed && <BoxMesh geometry={unitBox} pos={[0, RACK_HEIGHT_M / 2, rk.depth / 2 + 0.008]} scale={[rk.width * 0.88, RACK_HEIGHT_M * 0.92, 0.016]} color={lens === 'standard' ? '#e2e8f0' : v.bezel} map={textures.rackDoor} roughness={0.42} metalness={0.35} transparent={dimmed} opacity={dimmed ? 0.2 : 0.98} />}
                  {(!detailed || isAlerting) && <BoxMesh geometry={unitBox} pos={[0, (detailed ? RACK_GLB_HEIGHT_M : RACK_HEIGHT_M) + 0.025, 0]} scale={[rk.width * 0.92, 0.045, rk.depth * 0.92]} color={v.cap} emissive={isAlerting ? v.cap : '#000000'} emissiveIntensity={rk.healthStatus === 'critical' ? 0.55 : rk.healthStatus === 'warning' ? 0.35 : 0} roughness={0.28} metalness={0.25} transparent={dimmed} opacity={dimmed ? 0.2 : 1} />}
                  {!dimmed && isCutawayStyle && !detailed && <>
                    <BoxMesh geometry={unitBox} pos={[0, RACK_HEIGHT_M - 0.078, rk.depth / 2 + 0.017]} scale={[rk.width * 0.82, 0.036, 0.018]} color={v.cap} emissive={lens === 'standard' && !isAlerting ? '#35d6fa' : v.cap} emissiveIntensity={1.1} />
                    <BoxMesh geometry={unitBox} pos={[rk.width * 0.37, 0.97, rk.depth / 2 + 0.028]} scale={[0.029, 0.28, 0.034]} color="#acbcc7" metalness={0.63} />
                  </>}
                  {showRackLabels && (
                    <Html position={[0, (detailed ? RACK_GLB_HEIGHT_M : RACK_HEIGHT_M) + 0.45 + (rk.colIndex % 2) * 0.87, 0]} center zIndexRange={[8, 0]}>
                      <div className="pointer-events-none select-none whitespace-nowrap max-w-[82px] truncate rounded border border-slate-300/90 bg-white/95 px-1 py-[1px] text-[9px] font-semibold tracking-tight text-slate-700 shadow-sm">{rk.name}</div>
                    </Html>
                  )}
                </group>
              );
            })}
            {showRoomTag && <Html position={[0, cameraView === 'top' ? 0.34 : RACK_HEIGHT_M + 1.18, -room.depth / 2 + 0.45]} center zIndexRange={[14, 0]}><RoomTag room={room} lens={lens} zh={zh} isSelectedRoom={isSelectedRoom} /></Html>}
          </group>
        );
      })}
    </group>
  );
});

const Building2DCrossSection: React.FC<{
  model: BuildingTwinModel; activeFloorId: string | null; selectedRoomId: string | null; zh: boolean;
  onSelectFloor: (floorId: string | null) => void; onSelectRoom: (room: BuildingRoomTwinNode, floorId: string) => void;
  onFocusFloor3D: (floorId: string, room?: BuildingRoomTwinNode) => void;
  onDrillToRoomOverview: (locationId: string) => void; onDrillToRoom2D: (locationId: string) => void; onDrillToRoom3D: (locationId: string) => void;
}> = ({ model, activeFloorId, selectedRoomId, zh, onSelectFloor, onSelectRoom, onFocusFloor3D, onDrillToRoomOverview, onDrillToRoom2D, onDrillToRoom3D }) => {
  const topDownFloors = useMemo(() => [...model.floors].reverse(), [model.floors]);
  return (
    <div className="flex-1 overflow-auto p-4">
      <div className="mx-auto max-w-5xl space-y-2.5">
        {model.layoutSource === 'schematic' && (
          <div className="flex items-center gap-1.5 text-[11px] text-slate-500">
            <Info size={12} /><span>{zh ? '示意布局：按 CMDB 空间层级与机柜归属自动生成，非实测建筑图纸。' : 'Schematic layout auto-generated from CMDB topology (not surveyed CAD/BIM).'}</span>
          </div>
        )}
        {topDownFloors.map((floor) => {
          const isFocused = activeFloorId === floor.id;
          return (
            <div key={floor.id} onClick={() => onSelectFloor(isFocused ? null : floor.id)} className={`grid cursor-pointer grid-cols-[104px_minmax(0,1fr)] overflow-hidden rounded-xl border transition-all ${isFocused ? 'border-blue-500 ring-2 ring-blue-500/20 shadow-sm' : 'border-slate-200 dark:border-slate-800 hover:border-blue-400/60'}`} style={{ background: 'var(--card-bg)' }}>
              <div className={`flex flex-col items-center justify-center border-r px-2 py-3 text-center ${isFocused ? 'bg-blue-600 text-white' : 'bg-slate-50 text-slate-700 dark:bg-slate-900/70 dark:text-slate-200'}`} style={CARD_BORDER_STYLE}>
                <div className="flex items-center gap-1 text-sm font-bold"><span>{floor.label}</span>{floor.alerting && <span className="h-2 w-2 rounded-full bg-rose-500" />}</div>
                <div className={`mt-0.5 text-[10px] font-mono ${isFocused ? 'text-blue-100' : 'text-slate-400'}`}>{floor.rackCount}{zh ? '柜' : 'R'} · {floor.uUtilizationPct !== null ? `${floor.uUtilizationPct.toFixed(1)}%` : 'N/A'}</div>
                <button type="button" onClick={(e) => { e.stopPropagation(); onFocusFloor3D(floor.id); }} className={`mt-1.5 rounded px-1.5 py-0.5 text-[9px] font-semibold transition-colors ${isFocused ? 'bg-white/20 text-white hover:bg-white/30' : 'bg-blue-500/10 text-blue-600 hover:bg-blue-500/20 dark:text-blue-300'}`}>{zh ? '3D 定位' : '3D Focus'}</button>
              </div>
              <div className="flex flex-wrap items-stretch gap-2.5 p-3">
                {floor.rooms.map((room) => {
                  const isSelected = selectedRoomId === room.id;
                  const utilPct = room.uUtilizationPct ?? 0;
                  const barCls = room.uUtilizationPct === null ? 'bg-slate-400' : utilPct >= 85 ? 'bg-rose-500' : utilPct >= 65 ? 'bg-amber-500' : 'bg-blue-600';
                  const isFloorPlaceholder = Boolean(floor.locationId) && room.locationId === floor.locationId && room.rackCount === 0;
                  const actions = [
                    { label: zh ? '3D 定位' : '3D Locate', fn: () => onFocusFloor3D(floor.id, room), primary: false },
                    { label: zh ? '立面' : 'Elev', fn: () => onDrillToRoomOverview(room.locationId), primary: false },
                    { label: zh ? '机房 2D' : 'Room 2D', fn: () => onDrillToRoom2D(room.locationId), primary: false },
                    { label: zh ? '机房 3D' : 'Room 3D', fn: () => onDrillToRoom3D(room.locationId), primary: true },
                  ];
                  return (
                    <div key={room.id} onClick={(e) => { e.stopPropagation(); onSelectRoom(room, floor.id); }} className={`flex min-w-[220px] flex-1 flex-col justify-between rounded-lg border p-2.5 transition-all hover:border-blue-400/80 hover:shadow-sm ${isSelected ? 'border-blue-500 bg-blue-50/50 ring-2 ring-blue-500/20 dark:bg-blue-950/30' : room.alerting ? 'border-rose-300 bg-rose-50/40 dark:border-rose-500/40 dark:bg-rose-950/20' : 'border-slate-200/90 bg-slate-50/60 dark:border-slate-800 dark:bg-slate-900/40'}`}>
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5"><span className="truncate text-xs font-bold text-slate-800 dark:text-slate-100">{room.name}</span><span className="shrink-0 rounded bg-blue-500/10 px-1.5 py-0.5 text-[9px] font-semibold text-blue-700 dark:text-blue-300">{room.typeLabel}</span></div>
                          <div className="mt-1 text-[10px] font-mono text-slate-500">{formatRoomSummaryLine(room, zh)}</div>
                        </div>
                        <HealthStatusPill status={room.healthStatus} zh={zh} className="inline-flex shrink-0 items-center gap-1 rounded-full px-1.5 py-0.5 text-[9px] font-semibold" />
                      </div>
                      <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800"><div className={`h-full rounded-full ${barCls}`} style={{ width: `${utilPct}%` }} /></div>
                      <div className="mt-2.5 flex flex-wrap items-center justify-end gap-1.5">
                        {isFloorPlaceholder ? (
                          <button type="button" onClick={(e) => { e.stopPropagation(); onFocusFloor3D(floor.id, room); }} className="rounded bg-blue-600 px-2 py-0.5 text-[10px] font-semibold text-white hover:bg-blue-700">{zh ? '3D 楼层定位' : '3D Floor'}</button>
                        ) : actions.map((a) => (
                          <button key={a.label} type="button" onClick={(e) => { e.stopPropagation(); a.fn(); }} className={a.primary ? 'rounded bg-blue-600 px-2 py-0.5 text-[10px] font-semibold text-white hover:bg-blue-700' : ROOM_2D_BTN_CLS} style={a.primary ? undefined : BODY_BORDER_STYLE}>{a.label}</button>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};

const STATIC_LEGEND_ITEMS: Record<Exclude<BuildingColorLens, 'alert'>, ReadonlyArray<[string, string, string, string]>> = {
  capacity: [['high', '#e11d48', '≥85%', '≥85%'], ['mid', '#f59e0b', '65-84%', '65-84%'], ['low', '#2563eb', '<65%', '<65%'], ['na', '#94a3b8', '暂无数据', 'N/A']],
  power: [['p-high', '#e11d48', '高负载(实测)', 'High (Meas)'], ['p-mid', '#f97316', '中负载(实测)', 'Mid (Meas)'], ['p-low', '#0ea5e9', '低负载(实测)', 'Low (Meas)'], ['p-rated', '#475569', '仅额定功率', 'Rated only'], ['p-na', '#94a3b8', '暂无数据', 'N/A']],
  standard: [['std', '#475569', '标准机柜(中性)', 'Standard rack'], ['warn', '#d97706', '告警提示', 'Warning'], ['crit', '#e11d48', '严重告警', 'Critical']],
};

const BuildingColorLegend: React.FC<{ lens: BuildingColorLens; layoutSource: BuildingTwinModel['layoutSource']; zh: boolean }> = ({ lens, layoutSource, zh }) => {
  const items = useMemo<Array<{ key: string; color: string; label: string; status?: BuildingHealthStatus }>>(
    () => lens === 'alert'
      ? (['critical', 'warning', 'normal', 'maintenance', 'unknown'] as const).map((st) => ({ key: st, color: HEALTH_STYLE[st].color, label: zh ? HEALTH_STYLE[st].labelZh : HEALTH_STYLE[st].labelEn, status: st }))
      : STATIC_LEGEND_ITEMS[lens].map(([key, color, lZh, lEn]) => ({ key, color, label: zh ? lZh : lEn })),
    [lens, zh],
  );
  return (
    <div className="pointer-events-auto absolute bottom-3 left-3 z-20 flex flex-wrap items-center gap-2 rounded-lg border border-slate-200/90 bg-white/92 px-2.5 py-1.5 text-[10px] text-slate-600 shadow-sm backdrop-blur">
      {layoutSource === 'schematic' && (
        <span title={zh ? '当前布局由 CMDB 空间拓扑与机柜归属自动生成，非实测建筑图纸' : 'Auto-generated schematic layout from CMDB topology'} className="inline-flex items-center gap-1 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700">
          <Info size={10} className="text-slate-500" />{zh ? '示意布局' : 'Schematic'}
        </span>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {items.map((item) => (
          <span key={item.key} className="inline-flex items-center gap-1 whitespace-nowrap">
            {item.status ? <HealthBadgeIcon status={item.status} size={10} /> : <span className="inline-block h-2 w-2 rounded-sm" style={{ backgroundColor: item.color }} />}
            <span>{item.label}</span>
          </span>
        ))}
      </div>
    </div>
  );
};

function SegmentedGroup<T extends string>({ options, value, onChange, activeCls = 'bg-blue-600 text-white', btnCls = 'px-2 py-1 text-[11px] font-medium transition-colors' }: {
  options: ReadonlyArray<{ key: T; label: string; icon?: React.ReactNode; disabled?: boolean; title?: string }>;
  value: T; onChange: (next: T) => void; activeCls?: string; btnCls?: string;
}) {
  return (
    <div className="inline-flex overflow-hidden rounded-lg border" style={CARD_BORDER_STYLE}>
      {options.map((opt) => (
        <button key={opt.key} type="button" disabled={opt.disabled} title={opt.title} onClick={() => !opt.disabled && onChange(opt.key)} className={`${btnCls} ${value === opt.key ? activeCls : 'hover:bg-slate-500/10'}`} style={value !== opt.key ? { color: 'var(--body-text)' } : undefined}>
          {opt.icon}{opt.label}
        </button>
      ))}
    </div>
  );
}

const Campus2DOverview: React.FC<{
  campusModel: CampusTwinModel;
  zh: boolean;
  onSelectBuilding: (building: CampusBuildingNode) => void;
}> = ({ campusModel, zh, onSelectBuilding }) => {
  const buildingById = useMemo(
    () => new Map(campusModel.buildings.map((b) => [b.id, b])),
    [campusModel.buildings],
  );
  return (
    <div className="flex-1 overflow-auto p-4">
      <div className="mx-auto max-w-6xl space-y-4">
        <div className="flex items-center gap-1.5 text-[11px] text-slate-500">
          <Info size={12} />
          <span>
            {zh
              ? '园区示意总览：按站点与楼栋自动聚合，点击任意楼栋进入单栋 3D/2D 孪生视图。'
              : 'Schematic campus overview grouped by site and building. Click any building to enter its 3D/2D twin.'}
          </span>
        </div>
        {campusModel.zones.map((zone) => {
          const zoneBuildings = zone.buildingIds
            .map((id) => buildingById.get(id))
            .filter((b): b is CampusBuildingNode => Boolean(b));
          return (
            <div key={zone.id} className="overflow-hidden rounded-xl border" style={CARD_SURFACE_STYLE}>
              <div className="flex items-center justify-between border-b px-3.5 py-2" style={CARD_BORDER_STYLE}>
                <span className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}>{zone.siteName}</span>
                <span className="text-[11px] font-mono" style={{ color: 'var(--muted-text)' }}>
                  {zoneBuildings.length}{zh ? '栋' : ' Bldgs'}
                </span>
              </div>
              <div className="grid grid-cols-1 gap-2.5 p-3 sm:grid-cols-2 lg:grid-cols-3">
                {zoneBuildings.map((b) => {
                  const utilPct = b.uUtilizationPct ?? 0;
                  const barCls = b.uUtilizationPct === null ? 'bg-slate-400' : utilPct >= 85 ? 'bg-rose-500' : utilPct >= 65 ? 'bg-amber-500' : 'bg-blue-600';
                  return (
                    <button
                      key={b.id}
                      type="button"
                      onClick={() => onSelectBuilding(b)}
                      className={`flex flex-col justify-between rounded-lg border p-3 text-left transition-all hover:border-blue-500 hover:shadow-sm ${b.alerting ? 'border-rose-300 bg-rose-50/35 dark:border-rose-500/40 dark:bg-rose-950/20' : 'border-slate-200/90 bg-slate-50/50 dark:border-slate-800 dark:bg-slate-900/40'}`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="truncate text-xs font-bold text-slate-900 dark:text-slate-100">{b.name}</div>
                          <div className="mt-1 text-[10px] font-mono text-slate-500">
                            {b.floorCount}{zh ? '层' : 'F'} · {b.roomCount}{zh ? '间' : 'Rm'} · {b.rackCount}{zh ? '柜' : 'R'} · {b.deviceCount}{zh ? '设备' : 'dev'}
                          </div>
                        </div>
                        <HealthStatusPill status={b.healthStatus} zh={zh} className="inline-flex shrink-0 items-center gap-1 rounded-full px-1.5 py-0.5 text-[9px] font-semibold" />
                      </div>
                      <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                        <div className={`h-full rounded-full ${barCls}`} style={{ width: `${utilPct}%` }} />
                      </div>
                      <div className="mt-2 flex items-center justify-between text-[10px] font-mono text-slate-500">
                        <span>{formatUtilLabel(b.uUtilizationPct, zh)} · {formatPowerLabel(b.measuredPowerW, b.ratedPowerW, zh)}</span>
                        <span className="font-sans font-semibold text-blue-600">{zh ? '进入 →' : 'Open →'}</span>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};

export const BuildingDigitalTwinView: React.FC<BuildingDigitalTwinViewProps> = ({
  locations, racks, selectedSiteId, selectedLocationId, siteNameById, zh = true,
  onSelectLocation, onDrillToRoomOverview, onDrillToRoom2D, onDrillToRoom3D, onNewRoom,
}) => {
  const scopes = useMemo(() => listBuildingScopes({ locations, racks, selectedSiteId, siteNameById, zh }), [locations, racks, selectedSiteId, siteNameById, zh]);
  const [manualScopeId, setManualScopeId] = useState('');
  const canShowCampus = scopes.length >= 2;
  const isCampusMode = canShowCampus && (
    manualScopeId === CAMPUS_SCOPE_ID
    || (!selectedLocationId && (!manualScopeId || !scopes.some((s) => s.id === manualScopeId)))
  );
  const activeScope = useMemo(() => {
    if (selectedLocationId) {
      const loc = locations.find((l) => l.id === selectedLocationId);
      if (loc) {
        const direct = scopes.find((s) => s.buildingId === loc.id || s.buildingId === loc.parent_id);
        if (direct) return direct;
        let parentId = loc.parent_id;
        for (let guard = 0; parentId && guard < 8; guard++) {
          const hit = scopes.find((s) => s.buildingId === parentId);
          if (hit) return hit;
          parentId = locations.find((l) => l.id === parentId)?.parent_id ?? null;
        }
        const siteMatch = scopes.find((s) => s.siteId === loc.site_id);
        if (siteMatch) return siteMatch;
      }
    }
    return (manualScopeId && manualScopeId !== CAMPUS_SCOPE_ID && scopes.find((s) => s.id === manualScopeId)) || scopes[0] || null;
  }, [scopes, manualScopeId, selectedLocationId, locations]);
  const campusModel = useMemo(
    () => (canShowCampus ? buildCampusTwinModel({ locations, racks, selectedSiteId, siteNameById, zh }) : null),
    [canShowCampus, locations, racks, selectedSiteId, siteNameById, zh],
  );
  const model = useMemo(
    () => (isCampusMode ? null : buildBuildingTwinModel({ locations, racks, selectedSiteId: activeScope?.siteId ?? selectedSiteId, selectedLocationId: activeScope?.buildingId ?? selectedLocationId, siteNameById, zh })),
    [isCampusMode, locations, racks, activeScope, selectedSiteId, selectedLocationId, siteNameById, zh],
  );
  const floorCount = model?.floors.length ?? 0;

  const webglSupported = useMemo(() => isWebGLAvailable(), []);
  const [subView, setSubView] = useState<'3d' | '2d'>(webglSupported ? '3d' : '2d');
  const [cameraView, setCameraView] = useState<BuildingViewMode>(() => resolveDefaultBuildingViewMode(floorCount));
  const [lens, setLens] = useState<BuildingColorLens>('standard');
  const [activeFloorId, setActiveFloorId] = useState<string | null>(null);
  const [selectedRoomId, setSelectedRoomId] = useState<string | null>(null);
  const [hoveredRoomId, setHoveredRoomId] = useState<string | null>(null);
  const [focusNonce, setFocusNonce] = useState(0);
  const [exportingGlb, setExportingGlb] = useState(false);
  const [exportError, setExportError] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [containerSize, setContainerSize] = useState({ width: 0, height: 0 });
  const rootContainerRef = useRef<HTMLDivElement>(null), canvasHostRef = useRef<HTMLDivElement>(null);
  const controlsRef = useRef<any>(null), buildingGroupRef = useRef<THREE.Group>(null);
  const lastSyncedLocIdRef = useRef<string | undefined>(selectedLocationId);
  const prevScopeKeyRef = useRef<string>(`${activeScope?.id ?? ''}:${floorCount}`);

  const unitBox = useMemo(() => new THREE.BoxGeometry(1, 1, 1), []);
  const proceduralTextures = useMemo(() => createBuildingProceduralTextures(), []);
  useEffect(() => () => { unitBox.dispose(); Object.values(proceduralTextures).forEach((tex) => tex?.dispose()); }, [unitBox, proceduralTextures]);

  useEffect(() => {
    if (isCampusMode) return;
    const scopeKey = `${activeScope?.id ?? ''}:${floorCount}`;
    if (prevScopeKeyRef.current !== scopeKey) {
      prevScopeKeyRef.current = scopeKey;
      setCameraView(resolveDefaultBuildingViewMode(floorCount));
      setFocusNonce((n) => n + 1);
    } else if (cameraView === 'exploded' && !canExplodeBuilding(floorCount)) {
      setCameraView(resolveDefaultBuildingViewMode(floorCount));
    }
  }, [isCampusMode, activeScope?.id, floorCount, cameraView]);

  useEffect(() => {
    if (selectedLocationId === lastSyncedLocIdRef.current) return;
    if (selectedLocationId && isCampusMode) {
      setManualScopeId('');
      return;
    }
    lastSyncedLocIdRef.current = selectedLocationId;
    if (!model) return;
    if (!selectedLocationId || selectedLocationId === model.buildingId) { setSelectedRoomId(null); setActiveFloorId(null); return; }
    for (const floor of model.floors) {
      if (floor.locationId === selectedLocationId) { setActiveFloorId(floor.id); setSelectedRoomId(null); setFocusNonce((n) => n + 1); return; }
      const hit = floor.rooms.find((r) => r.locationId === selectedLocationId);
      if (hit) { setActiveFloorId(floor.id); setSelectedRoomId(hit.id); setFocusNonce((n) => n + 1); return; }
    }
  }, [selectedLocationId, isCampusMode, model]);

  const selectedRoom = useMemo(() => {
    if (!selectedRoomId || !model) return null;
    for (const fl of model.floors) { const hit = fl.rooms.find((r) => r.id === selectedRoomId); if (hit) return hit; }
    return null;
  }, [model, selectedRoomId]);
  const emitLocationSync = useCallback((locId: string | null) => {
    if (!onSelectLocation || locId === null || locId === selectedLocationId) return;
    lastSyncedLocIdRef.current = locId; onSelectLocation(locId);
  }, [onSelectLocation, selectedLocationId]);
  const handleReturnToCampus = useCallback(() => {
    if (!canShowCampus) return;
    setManualScopeId(CAMPUS_SCOPE_ID);
    setActiveFloorId(null); setSelectedRoomId(null); setHoveredRoomId(null);
    setFocusNonce((n) => n + 1);
    if (selectedLocationId) emitLocationSync('');
  }, [canShowCampus, selectedLocationId, emitLocationSync]);
  const handleDrillToBuilding = useCallback((b: CampusBuildingNode) => {
    setManualScopeId(b.id);
    setActiveFloorId(null); setSelectedRoomId(null); setHoveredRoomId(null);
    setFocusNonce((n) => n + 1);
  }, []);
  const handleSelectFloor = useCallback((floorId: string | null) => {
    setActiveFloorId(floorId); setSelectedRoomId(null); setFocusNonce((n) => n + 1);
    if (!model) return;
    if (floorId) {
      setCameraView((prev) => (prev === 'overview' ? 'cutaway' : prev));
      const fl = model.floors.find((f) => f.id === floorId); if (fl?.locationId) emitLocationSync(fl.locationId);
    }
    else if (selectedLocationId) emitLocationSync(model.buildingId ?? '');
  }, [model, selectedLocationId, emitLocationSync]);
  const handleSelectRoom = useCallback((room: BuildingRoomTwinNode, floorId: string) => {
    setActiveFloorId(floorId); setSelectedRoomId(room.id); emitLocationSync(room.locationId);
  }, [emitLocationSync]);

  useEffect(() => {
    const el = canvasHostRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect; if (!rect) return;
      const width = Math.round(rect.width), height = Math.round(rect.height);
      setContainerSize((prev) => (prev.width === width && prev.height === height ? prev : { width, height }));
    });
    ro.observe(el); return () => ro.disconnect();
  }, [subView]);

  useEffect(() => {
    const onFs = () => { if (document.fullscreenElement !== rootContainerRef.current && isFullscreen) setIsFullscreen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && isFullscreen) setIsFullscreen(false); };
    document.addEventListener('fullscreenchange', onFs); window.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('fullscreenchange', onFs); window.removeEventListener('keydown', onKey); };
  }, [isFullscreen]);
  const toggleFullscreen = useCallback(() => {
    const el = rootContainerRef.current;
    setIsFullscreen(!isFullscreen);
    if (!isFullscreen) { if (el && typeof el.requestFullscreen === 'function') el.requestFullscreen().catch(() => {}); }
    else if (document.fullscreenElement === el && typeof document.exitFullscreen === 'function') document.exitFullscreen().catch(() => {});
    setFocusNonce((n) => n + 1);
  }, [isFullscreen]);

  const handleExportBuildingGlb = async () => {
    const target = buildingGroupRef.current;
    if (!target || exportingGlb || !model) return;
    setExportingGlb(true); setExportError(false);
    try {
      target.updateMatrixWorld(true);
      const data = await new GLTFExporter().parseAsync(target, { binary: true });
      if (!(data instanceof ArrayBuffer)) throw new Error('Expected a binary glTF scene');
      const url = URL.createObjectURL(new Blob([data], { type: 'model/gltf-binary' }));
      const a = document.createElement('a'); a.href = url;
      a.download = `${(model.title || 'building').replace(/[\\/:*?"<>|\s]+/g, '_')}_3d_twin.glb`;
      document.body.appendChild(a);
      try { a.click(); } finally { a.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
    } catch (error) { console.error('[BuildingTwin] GLB export failed', error); setExportError(true); }
    finally { setExportingGlb(false); }
  };

  const elevatorFloors = useMemo(() => (model ? [...model.floors].reverse() : []), [model]);
  const explodeAllowed = canExplodeBuilding(floorCount);
  const activeFloorIndex = useMemo(() => (activeFloorId && model ? model.floors.find((f) => f.id === activeFloorId)?.levelIndex ?? null : null), [activeFloorId, model]);
  const isSingleFloor = floorCount <= 1;
  const hideExteriorShell = cameraView !== 'overview' || Boolean(activeFloorId);
  const cornerRoom = model && isSingleFloor && hideExteriorShell && model.floors[0]?.rooms.length === 1 ? model.floors[0].rooms[0] : null;
  const visibleFloors = useMemo(() => (!model ? [] : activeFloorIndex !== null ? model.floors.filter((f) => f.levelIndex <= activeFloorIndex) : model.floors), [model, activeFloorIndex]);
  const sceneBounds = useMemo(
    () => (model ? computeBuildingSceneBounds(model.floors.length, model.slabWidth, model.slabDepth, cameraView) : null),
    [model, cameraView],
  );
  const campusUtilPct = useMemo(() => (campusModel && campusModel.totalTotalU > 0 ? Math.min(100, Math.round((campusModel.totalUsedU / campusModel.totalTotalU) * 1000) / 10) : null), [campusModel]);
  const campusAlertBuildingCount = useMemo(() => (campusModel ? campusModel.buildings.filter((b) => b.alerting).length : 0), [campusModel]);

  if (isCampusMode ? (!campusModel || campusModel.buildings.length === 0) : (!model || model.floors.length === 0)) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 py-16 text-center">
        <Building2 size={36} className="text-slate-400" />
        <div className="text-sm font-semibold" style={{ color: 'var(--heading-text)' }}>{zh ? '当前范围暂未建立楼栋 / 楼层 / 机房空间' : 'No building or floor spaces yet'}</div>
        <p className="max-w-md text-xs" style={{ color: 'var(--muted-text)' }}>{zh ? '新建楼栋、楼层和机房后，系统将自动生成建筑白模 3D 分层孪生与 2D 剖面视图，无需手工画图。' : 'Create buildings, floors, and rooms to auto-generate the 3D architectural twin and 2D cross-section.'}</p>
        {onNewRoom && <button type="button" onClick={onNewRoom} className="rounded-lg bg-blue-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-700">{zh ? '+ 新增空间 / 楼栋' : '+ New Space'}</button>}
      </div>
    );
  }

  return (
    <div ref={rootContainerRef} className={`relative flex flex-1 flex-col overflow-hidden border ${isFullscreen ? 'fixed inset-0 z-50 rounded-none' : 'min-h-[520px] rounded-xl'}`} style={CARD_SURFACE_STYLE}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b px-3.5 py-2 shrink-0" style={CARD_SURFACE_STYLE}>
        <div className="flex items-center gap-2.5 min-w-0">
          <SegmentedGroup<'3d' | '2d'> value={subView} onChange={setSubView} btnCls="inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-semibold transition-colors disabled:opacity-40" options={[
            { key: '3d', label: isCampusMode ? (zh ? '3D 园区' : '3D Campus') : (zh ? '3D 建筑' : '3D Building'), icon: <Box size={12} />, disabled: !webglSupported },
            { key: '2d', label: isCampusMode ? (zh ? '2D 园区' : '2D Campus') : (zh ? '2D 剖面' : '2D Section'), icon: <Layers size={12} /> },
          ]} />
          <div className="flex items-center gap-2 truncate">
            {scopes.length > 1 ? (
              <select aria-label={zh ? '切换楼栋或站点' : 'Switch building or site'} value={isCampusMode ? CAMPUS_SCOPE_ID : activeScope?.id || ''} onChange={(e) => {
                if (e.target.value === CAMPUS_SCOPE_ID) { handleReturnToCampus(); return; }
                const next = scopes.find((sc) => sc.id === e.target.value); if (!next) return;
                setManualScopeId(next.id); if (selectedLocationId) emitLocationSync(next.buildingId ?? '');
                setActiveFloorId(null); setSelectedRoomId(null); setHoveredRoomId(null); setFocusNonce((n) => n + 1);
              }} className="rounded-md border px-2 py-0.5 text-xs font-bold outline-none focus:border-blue-500" style={{ borderColor: 'var(--card-border)', background: 'var(--input-bg)', color: 'var(--heading-text)' }}>
                {canShowCampus && (
                  <option value={CAMPUS_SCOPE_ID}>
                    {zh ? `园区总览 (${scopes.length}栋)` : `Campus Overview (${scopes.length})`}
                  </option>
                )}
                {scopes.map((sc) => <option key={sc.id} value={sc.id}>{sc.label} ({sc.rackCount}{zh ? '柜' : 'R'})</option>)}
              </select>
            ) : <span className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}>{model?.title}</span>}
            {!isCampusMode && canShowCampus && (
              <button type="button" onClick={handleReturnToCampus} title={zh ? '返回多楼栋园区总览' : 'Back to campus overview'} className={TOOLBAR_BTN_CLS} style={BODY_BORDER_STYLE}>
                <ArrowLeft size={11} />
                <span>{zh ? '返回园区' : 'Campus'}</span>
              </button>
            )}
            {isCampusMode && campusModel ? (
              <>
                <span className="text-[11px] font-mono" style={{ color: 'var(--muted-text)' }}>
                  {campusModel.totalBuildings}{zh ? '栋' : 'B'} · {campusModel.totalFloors}{zh ? '层' : 'F'} · {campusModel.totalRacks}{zh ? '柜' : 'R'} · {formatUtilLabel(campusUtilPct, zh)}
                </span>
                {campusAlertBuildingCount > 0 && <span className="rounded-full bg-rose-500/15 px-2 py-0.5 text-[10px] font-semibold text-rose-600">{campusAlertBuildingCount} {zh ? '栋告警' : 'alerting'}</span>}
              </>
            ) : model && (
              <>
                <span className="text-[11px] font-mono" style={{ color: 'var(--muted-text)' }}>{model.floors.length}{zh ? '层' : 'F'} · {model.totalRacks}{zh ? '柜' : 'R'} · {formatUtilLabel(model.uUtilizationPct, zh)}</span>
                {activeScope && activeScope.rackCount > model.totalRacks && <span className="text-[11px] text-amber-600">{activeScope.rackCount - model.totalRacks}{zh ? ' 柜未在模型中定位' : ' racks not placed'}</span>}
                {model.alertRoomCount > 0 && <span className="rounded-full bg-rose-500/15 px-2 py-0.5 text-[10px] font-semibold text-rose-600">{model.alertRoomCount} {zh ? '处告警' : 'alerts'}</span>}
              </>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {subView === '3d' && (
            <>
              {!isCampusMode && (
                <SegmentedGroup<BuildingViewMode> value={cameraView} onChange={(mode) => { if ((mode === 'overview' || mode === 'exploded') && activeFloorId) handleSelectFloor(null); setCameraView(mode); setFocusNonce((n) => n + 1); }} activeCls="bg-slate-800 text-white dark:bg-blue-600" btnCls="px-2 py-1 text-[11px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40" options={[
                  { key: 'overview', label: zh ? '整体' : 'Overview' }, { key: 'cutaway', label: zh ? '剖切' : 'Cutaway' },
                  { key: 'exploded', label: zh ? '分层展开' : 'Explode', disabled: !explodeAllowed, title: !explodeAllowed ? (zh ? '单层楼栋无需分层展开' : 'Single-floor building does not need exploded view') : undefined },
                  { key: 'top', label: zh ? '顶视' : 'Top' },
                ]} />
              )}
              <SegmentedGroup<BuildingColorLens> value={lens} onChange={setLens} options={[{ key: 'standard', label: zh ? '标准' : 'Standard' }, { key: 'capacity', label: zh ? '容量' : 'Capacity' }, { key: 'power', label: zh ? '功耗' : 'Power' }, { key: 'alert', label: zh ? '告警' : 'Alert' }]} />
              {!isCampusMode && exportError && <span role="alert" className="text-xs text-rose-600">{zh ? '模型导出失败' : 'Model export failed'}</span>}
              {!isCampusMode && <button type="button" title={zh ? '导出当前可见楼栋 3D 模型 (.glb)' : 'Export Visible Building 3D (.glb)'} onClick={handleExportBuildingGlb} disabled={exportingGlb} className={`${TOOLBAR_BTN_CLS} disabled:opacity-50`} style={BODY_BORDER_STYLE}><Download size={11} /><span>{exportingGlb ? (zh ? '导出中' : 'Exporting') : 'GLB'}</span></button>}
              <button type="button" title={isCampusMode ? (zh ? '复位园区视角' : 'Reset campus view') : (zh ? '复位视角与楼层' : 'Reset view')} onClick={() => { if (isCampusMode) { setFocusNonce((n) => n + 1); } else { handleSelectFloor(null); setCameraView(resolveDefaultBuildingViewMode(floorCount)); } }} className={TOOLBAR_BTN_CLS} style={BODY_BORDER_STYLE}><RotateCcw size={11} /></button>
            </>
          )}
          <button type="button" title={isFullscreen ? (zh ? '退出全屏' : 'Exit fullscreen') : zh ? '全屏查看' : 'Fullscreen'} onClick={toggleFullscreen} className={TOOLBAR_BTN_CLS} style={BODY_BORDER_STYLE}>{isFullscreen ? <Minimize2 size={11} /> : <Maximize2 size={11} />}</button>
        </div>
      </div>

      {subView === '2d' ? (
        isCampusMode && campusModel ? (
          <Campus2DOverview campusModel={campusModel} zh={zh} onSelectBuilding={handleDrillToBuilding} />
        ) : model && (
          <Building2DCrossSection model={model} activeFloorId={activeFloorId} selectedRoomId={selectedRoomId} zh={zh} onSelectFloor={handleSelectFloor} onSelectRoom={handleSelectRoom}
            onFocusFloor3D={(floorId, room) => {
              setSubView('3d'); setActiveFloorId(floorId); setSelectedRoomId(room?.id ?? null); setCameraView('cutaway'); setFocusNonce((n) => n + 1);
              const locId = room?.locationId ?? model.floors.find((f) => f.id === floorId)?.locationId; if (locId) onSelectLocation?.(locId);
            }}
            onDrillToRoomOverview={onDrillToRoomOverview} onDrillToRoom2D={onDrillToRoom2D} onDrillToRoom3D={onDrillToRoom3D} />
        )
      ) : (
        <div ref={canvasHostRef} className="relative flex-1 min-h-[460px] bg-gradient-to-b from-[#f4f7fb] to-[#e7edf4]">
          <Canvas frameloop="demand" shadows="percentage" dpr={[1.35, 2]} gl={{ antialias: true, toneMapping: THREE.ACESFilmicToneMapping, toneMappingExposure: 0.94 }} camera={{ position: [14, 13, 14], fov: CAMERA_FOV, near: 0.2, far: 1500 }} onPointerMissed={() => { if (!isCampusMode) setSelectedRoomId(null); }}>
            <color attach="background" args={['#dce8f5']} />
            <BuildingPhotorealEnvironment />
            <ambientLight intensity={0.14} />
            <hemisphereLight args={['#f3f7fa', '#8f9ea8', 0.44]} />
            {isCampusMode && campusModel ? (
              <>
                <CampusOverviewScene model={campusModel} lens={lens} zh={zh} focusNonce={focusNonce} containerSize={containerSize} controlsRef={controlsRef} unitBox={unitBox} textures={proceduralTextures} onSelectBuilding={handleDrillToBuilding} />
                <OrbitControls ref={controlsRef} makeDefault autoRotate={false} enableDamping dampingFactor={0.08} maxPolarAngle={Math.PI / 2 - 0.06} minDistance={12} maxDistance={Math.max(260, Math.max(campusModel.campusWidth, campusModel.campusDepth, campusModel.maxHeight * 2.5) * 4.5)} />
              </>
            ) : model && sceneBounds && (
              <>
                <fog attach="fog" args={['#dce8f5', sceneBounds.fogNear, sceneBounds.fogFar]} />
                <directionalLight position={sceneBounds.keyLightPos} intensity={2.45} color="#fff4e2" castShadow shadow-mapSize-width={2048} shadow-mapSize-height={2048} shadow-camera-left={-sceneBounds.shadowHalf} shadow-camera-right={sceneBounds.shadowHalf} shadow-camera-top={sceneBounds.shadowHalf} shadow-camera-bottom={-sceneBounds.shadowHalf} shadow-camera-near={2} shadow-camera-far={sceneBounds.shadowFar} shadow-bias={-0.00016} shadow-normalBias={0.017} shadow-radius={3} />
                <directionalLight position={sceneBounds.fillLightPos} intensity={0.82} color="#bae6fd" />
                <directionalLight position={sceneBounds.rimLightPos} intensity={0.26} color="#e0f2fe" />
                <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.22, 0]} receiveShadow><planeGeometry args={[sceneBounds.groundSize, sceneBounds.groundSize]} /><meshStandardMaterial color="#e5ecf4" map={proceduralTextures.groundPlaza ?? undefined} roughness={0.92} metalness={0.02} /></mesh>
                <BuildingCameraRig cameraView={cameraView} floorCount={model.floors.length} activeFloorIndex={activeFloorIndex} slabWidth={model.slabWidth} slabDepth={model.slabDepth} focusNonce={focusNonce} containerSize={containerSize} controlsRef={controlsRef} />
                <group ref={buildingGroupRef} name="NEXORA_BUILDING_TWIN">
                  {visibleFloors.map((floor, idx) => (
                    <ArchitecturalFloorSlab key={floor.id} floor={floor} slabWidth={model.slabWidth} slabDepth={model.slabDepth} cameraView={cameraView} isSingleFloor={isSingleFloor} showFloorBadge={shouldRenderFloorBadge(idx, visibleFloors.length, activeFloorId === floor.id, floor.alerting, cameraView)} isActiveFloor={activeFloorId === floor.id} anyFloorSelected={Boolean(activeFloorId)} lens={lens} selectedRoomId={selectedRoom?.id ?? null} hoveredRoomId={hoveredRoomId} zh={zh} unitBox={unitBox} textures={proceduralTextures} onSelectFloor={(fId) => handleSelectFloor(activeFloorId === fId ? null : fId)} onSelectRoom={handleSelectRoom} onHoverRoom={setHoveredRoomId} onDoubleClickRoom={(rm) => onDrillToRoom3D(rm.locationId)} />
                  ))}
                  {!hideExteriorShell && <BuildingArchitecturalShellExtras floorCount={model.floors.length} slabWidth={model.slabWidth} slabDepth={model.slabDepth} unitBox={unitBox} contact={proceduralTextures.contact} />}
                  {cameraView !== 'top' && <BuildingCampusGrounds slabWidth={model.slabWidth} slabDepth={model.slabDepth} title={model.title} unitBox={unitBox} textures={proceduralTextures} />}
                </group>
                <OrbitControls ref={controlsRef} makeDefault autoRotate={false} enableDamping dampingFactor={0.08} maxPolarAngle={Math.PI / 2 - 0.04} minDistance={4} maxDistance={sceneBounds.maxDistance} />
              </>
            )}
          </Canvas>
          {!isCampusMode && cornerRoom && <div className="pointer-events-none absolute left-3 top-3 z-10 max-w-[calc(100%-185px)] overflow-hidden rounded-lg"><RoomTag room={cornerRoom} lens={lens} zh={zh} isSelectedRoom={selectedRoomId === cornerRoom.id} /></div>}
          {!isCampusMode && model && (
            <div className="pointer-events-auto absolute right-3 top-3 z-20 flex w-[148px] flex-col gap-1.5 rounded-xl border border-slate-200/90 bg-white/92 p-2 shadow-lg backdrop-blur">
              <div className="border-b border-slate-200/80 pb-1.5">
                <div className="truncate text-[11px] font-bold text-slate-900" title={model.title}>{model.title}</div>
                <div className="mt-0.5 text-[10px] font-mono text-slate-500">{model.floors.length}{zh ? '层' : 'F'} · {model.totalRacks}{zh ? '柜' : 'R'} · {model.uUtilizationPct !== null ? `${model.uUtilizationPct.toFixed(1)}%` : 'N/A'} {zh ? 'U位' : 'U'}</div>
                <div className="mt-0.5 text-[10px] font-mono text-slate-400">{formatPowerLabel(model.totalMeasuredPowerW, model.totalRatedPowerW, zh)}</div>
              </div>
              <div className="flex max-h-[260px] flex-col gap-1 overflow-y-auto">
                <button type="button" onClick={() => handleSelectFloor(null)} className={`rounded-lg px-2 py-1 text-left text-[10px] font-semibold transition-colors ${!activeFloorId ? 'bg-slate-800 text-white' : 'text-slate-600 hover:bg-slate-100'}`}>{zh ? '整栋视图' : 'All Floors'}</button>
                {elevatorFloors.map((fl) => {
                  const active = activeFloorId === fl.id;
                  return (
                    <button key={fl.id} type="button" onClick={() => handleSelectFloor(active ? null : fl.id)} className={`flex items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-[11px] font-bold transition-colors ${active ? 'bg-blue-600 text-white shadow-sm' : 'text-slate-700 hover:bg-blue-50 hover:text-blue-600'}`}>
                      <span>{fl.label}</span>
                      <span className="flex items-center gap-1 text-[9px] font-mono opacity-80">{fl.rackCount}{zh ? '柜' : 'R'}{fl.alerting && <span className="h-1.5 w-1.5 rounded-full bg-rose-500" />}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
          <BuildingColorLegend lens={lens} layoutSource={isCampusMode && campusModel ? campusModel.layoutSource : model?.layoutSource ?? 'schematic'} zh={zh} />
          {!isCampusMode && selectedRoom && (
            <div className="pointer-events-auto absolute bottom-3 left-1/2 z-20 flex -translate-x-1/2 items-center gap-3 rounded-xl border border-slate-200 bg-white/96 px-3.5 py-2 shadow-xl backdrop-blur">
              <div>
                <div className="flex items-center gap-1.5 text-xs font-bold text-slate-900"><span>{selectedRoom.name}</span><span className="rounded bg-blue-500/10 px-1.5 py-0.5 text-[9px] font-semibold text-blue-700">{selectedRoom.typeLabel}</span></div>
                <div className="text-[10px] font-mono text-slate-500">{formatRoomSummaryLine(selectedRoom, zh, true)}</div>
              </div>
              <div className="flex items-center gap-1.5">
                <button type="button" onClick={() => onDrillToRoomOverview(selectedRoom.locationId)} className={PILL_BTN_CLS}><LayoutGrid size={12} /> {zh ? '立面' : 'Elev'}</button>
                <button type="button" onClick={() => onDrillToRoom2D(selectedRoom.locationId)} className={PILL_BTN_CLS}><MapIcon size={12} /> {zh ? '2D 平面' : '2D'}</button>
                <button type="button" onClick={() => onDrillToRoom3D(selectedRoom.locationId)} className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-blue-700"><Maximize2 size={12} /> {zh ? '进入 3D 机房' : 'Open 3D Room'}</button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default BuildingDigitalTwinView;
