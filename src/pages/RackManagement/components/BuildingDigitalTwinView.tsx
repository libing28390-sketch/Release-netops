import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { Html, OrbitControls, useGLTF } from '@react-three/drei';
import * as THREE from 'three';
import { GLTFExporter } from 'three/examples/jsm/exporters/GLTFExporter.js';
import {
  AlertTriangle,
  Box,
  Building2,
  CheckCircle2,
  Download,
  HelpCircle,
  Info,
  Layers,
  LayoutGrid,
  Map as MapIcon,
  Maximize2,
  Minimize2,
  RotateCcw,
  Wrench,
} from 'lucide-react';
import {
  buildBuildingTwinModel,
  canExplodeBuilding,
  listBuildingScopes,
  resolveDefaultBuildingViewMode,
  type BuildingColorLens,
  type BuildingFloorTwinNode,
  type BuildingHealthStatus,
  type BuildingLocationInput,
  type BuildingRackTwinNode,
  type BuildingRoomTwinNode,
  type BuildingTwinModel,
  type BuildingViewMode,
} from '../buildingModel';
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
const FLOOR_PITCH_EXPLODED = 3.95;
const CUTAWAY_WALL_HEIGHT = 2.15;
const CUTAWAY_BASEBOARD_HEIGHT = 0.18;
const WALL_THICKNESS = 0.14;
const RACK_HEIGHT_M = 1.38;
const INSTANCED_RACK_THRESHOLD = 24;

const HEALTH_STYLE: Record<
  BuildingHealthStatus,
  { color: string; pad: string; border: string; labelZh: string; labelEn: string }
> = {
  critical: {
    color: '#e11d48',
    pad: '#fff1f2',
    border: '#e11d48',
    labelZh: '严重',
    labelEn: 'Critical',
  },
  warning: {
    color: '#d97706',
    pad: '#fffbeb',
    border: '#d97706',
    labelZh: '告警',
    labelEn: 'Warning',
  },
  normal: {
    color: '#16a34a',
    pad: '#f0fdf4',
    border: '#16a34a',
    labelZh: '正常',
    labelEn: 'Normal',
  },
  maintenance: {
    color: '#2563eb',
    pad: '#eff6ff',
    border: '#2563eb',
    labelZh: '维护',
    labelEn: 'Maint',
  },
  unknown: {
    color: '#64748b',
    pad: '#f8fafc',
    border: '#94a3b8',
    labelZh: '未知',
    labelEn: 'Unknown',
  },
};

function formatPowerLabel(
  measuredW: number | null,
  ratedW: number | null,
  zh: boolean,
): string {
  if (measuredW !== null && measuredW > 0) {
    const kw = (measuredW / 1000).toFixed(1);
    return zh ? `实测 ${kw}kW` : `Meas ${kw}kW`;
  }
  if (ratedW !== null && ratedW > 0) {
    const kw = (ratedW / 1000).toFixed(1);
    return zh ? `额定 ${kw}kW` : `Rated ${kw}kW`;
  }
  return zh ? '功耗 暂无数据' : 'Power N/A';
}

function formatUtilLabel(pct: number | null, zh: boolean): string {
  if (pct === null) return zh ? 'U位 暂无数据' : 'U N/A';
  return `${pct.toFixed(1)}% ${zh ? 'U位' : 'U'}`;
}

function resolveRackVisualColor(
  rack: BuildingRackTwinNode,
  lens: BuildingColorLens,
): { body: string; cap: string; bezel: string } {
  if (lens === 'alert') {
    const st = HEALTH_STYLE[rack.healthStatus];
    return {
      body:
        rack.healthStatus === 'critical'
          ? '#be123c'
          : rack.healthStatus === 'warning'
            ? '#b45309'
            : rack.healthStatus === 'normal'
              ? '#15803d'
              : rack.healthStatus === 'maintenance'
                ? '#1d4ed8'
                : '#64748b',
      cap: st.color,
      bezel: '#1e293b',
    };
  }
  if (lens === 'capacity') {
    if (rack.uUtilizationPct === null) {
      return { body: '#94a3b8', cap: '#64748b', bezel: '#475569' };
    }
    if (rack.uUtilizationPct >= 85) {
      return { body: '#be123c', cap: '#e11d48', bezel: '#4c0519' };
    }
    if (rack.uUtilizationPct >= 65) {
      return { body: '#b45309', cap: '#f59e0b', bezel: '#451a03' };
    }
    return { body: '#1d4ed8', cap: '#3b82f6', bezel: '#1e3a8a' };
  }
  if (lens === 'power') {
    if (rack.measuredPowerW !== null && rack.measuredPowerW > 0) {
      const ratio =
        rack.ratedPowerW && rack.ratedPowerW > 0
          ? rack.measuredPowerW / rack.ratedPowerW
          : null;
      if ((ratio !== null && ratio >= 0.85) || rack.measuredPowerW >= 6000) {
        return { body: '#be123c', cap: '#e11d48', bezel: '#4c0519' };
      }
      if ((ratio !== null && ratio >= 0.65) || rack.measuredPowerW >= 3000) {
        return { body: '#c2410c', cap: '#f97316', bezel: '#431407' };
      }
      return { body: '#0369a1', cap: '#0ea5e9', bezel: '#0c4a6e' };
    }
    if (rack.ratedPowerW !== null && rack.ratedPowerW > 0) {
      // Rated capacity only (no live measurement) — muted steel-indigo
      return { body: '#475569', cap: '#38bdf8', bezel: '#334155' };
    }
    return { body: '#94a3b8', cap: '#cbd5e1', bezel: '#64748b' };
  }
  // Standard architectural material: neutral slate/titanium (never green for unmonitored)
  const cap =
    rack.healthStatus === 'critical'
      ? '#e11d48'
      : rack.healthStatus === 'warning'
        ? '#d97706'
        : '#94a3b8';
  return {
    body: '#475569',
    cap,
    bezel: '#1e293b',
  };
}

function resolveRoomAccent(
  room: BuildingRoomTwinNode,
  lens: BuildingColorLens,
): { pad: string; border: string; aisle: string } {
  if (lens === 'alert') {
    const st = HEALTH_STYLE[room.healthStatus];
    return { pad: st.pad, border: st.border, aisle: '#e2e8f0' };
  }
  if (lens === 'capacity') {
    if (room.uUtilizationPct === null || room.rackCount === 0) {
      return { pad: '#f8fafc', border: '#cbd5e1', aisle: '#e2e8f0' };
    }
    if (room.uUtilizationPct >= 85) {
      return { pad: '#fff1f2', border: '#e11d48', aisle: '#ffe4e6' };
    }
    if (room.uUtilizationPct >= 65) {
      return { pad: '#fffbeb', border: '#d97706', aisle: '#fef3c7' };
    }
    return { pad: '#eff6ff', border: '#2563eb', aisle: '#dbeafe' };
  }
  if (lens === 'power') {
    if (room.measuredPowerW !== null && room.measuredPowerW > 0) {
      if (room.measuredPowerW >= 15000) {
        return { pad: '#fff1f2', border: '#e11d48', aisle: '#ffe4e6' };
      }
      if (room.measuredPowerW >= 6000) {
        return { pad: '#fff7ed', border: '#ea580c', aisle: '#ffedd5' };
      }
      return { pad: '#f0f9ff', border: '#0284c7', aisle: '#e0f2fe' };
    }
    if (room.ratedPowerW !== null && room.ratedPowerW > 0) {
      return { pad: '#f8fafc', border: '#0ea5e9', aisle: '#e2e8f0' };
    }
    return { pad: '#f8fafc', border: '#cbd5e1', aisle: '#e2e8f0' };
  }
  // Standard neutral architectural floorplate
  return {
    pad: room.rackCount > 0 ? '#f1f5f9' : '#f8fafc',
    border: room.rackCount > 0 ? '#94a3b8' : '#cbd5e1',
    aisle: '#e2e8f0',
  };
}

const HealthBadgeIcon: React.FC<{ status: BuildingHealthStatus; size?: number }> = ({
  status,
  size = 10,
}) => {
  if (status === 'critical' || status === 'warning') {
    return <AlertTriangle size={size} style={{ color: HEALTH_STYLE[status].color }} />;
  }
  if (status === 'normal') {
    return <CheckCircle2 size={size} style={{ color: HEALTH_STYLE[status].color }} />;
  }
  if (status === 'maintenance') {
    return <Wrench size={size} style={{ color: HEALTH_STYLE[status].color }} />;
  }
  return <HelpCircle size={size} style={{ color: HEALTH_STYLE[status].color }} />;
};

const BUILDING_GLB_URLS = {
  rooftopHvac: '/assets/3d/building_rooftop_hvac.glb',
  entranceCanopy: '/assets/3d/building_entrance_canopy.glb',
  riserShaft: '/assets/3d/building_riser_shaft.glb',
} as const;

interface BuildingProceduralTextures {
  raisedFloor: THREE.CanvasTexture | null;
  rackDoor: THREE.CanvasTexture | null;
  facadePanel: THREE.CanvasTexture | null;
  groundPlaza: THREE.CanvasTexture | null;
  grass: THREE.CanvasTexture | null;
  asphalt: THREE.CanvasTexture | null;
}

function createBuildingProceduralTextures(): BuildingProceduralTextures {
  if (typeof document === 'undefined') {
    return {
      raisedFloor: null,
      rackDoor: null,
      facadePanel: null,
      groundPlaza: null,
      grass: null,
      asphalt: null,
    };
  }
  const makeTex = (
    size: number,
    draw: (ctx: CanvasRenderingContext2D, s: number) => void,
    repeatX = 1,
    repeatY = 1,
  ): THREE.CanvasTexture | null => {
    const canvas = document.createElement('canvas');
    canvas.width = size;
    canvas.height = size;
    const ctx = canvas.getContext('2d');
    if (!ctx) return null;
    draw(ctx, size);
    const tex = new THREE.CanvasTexture(canvas);
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    tex.repeat.set(repeatX, repeatY);
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = 4;
    tex.needsUpdate = true;
    return tex;
  };

  // 1. 600x600mm anti-static raised floor tile grid
  const raisedFloor = makeTex(
    256,
    (ctx, s) => {
      ctx.fillStyle = '#eef2f6';
      ctx.fillRect(0, 0, s, s);
      const cell = s / 4;
      for (let y = 0; y < 4; y++) {
        for (let x = 0; x < 4; x++) {
          ctx.fillStyle = (x + y) % 2 === 0 ? '#f1f5f9' : '#e8eef5';
          ctx.fillRect(x * cell + 1, y * cell + 1, cell - 2, cell - 2);
          ctx.fillStyle = 'rgba(148, 163, 184, 0.14)';
          ctx.fillRect(x * cell + 4, y * cell + 4, 3, 3);
          ctx.fillRect((x + 1) * cell - 7, (y + 1) * cell - 7, 3, 3);
        }
      }
      ctx.strokeStyle = 'rgba(100, 116, 139, 0.28)';
      ctx.lineWidth = 1.5;
      for (let i = 0; i <= 4; i++) {
        const p = i * cell;
        ctx.beginPath();
        ctx.moveTo(p, 0);
        ctx.lineTo(p, s);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(0, p);
        ctx.lineTo(s, p);
        ctx.stroke();
      }
    },
    6,
    6,
  );

  // 2. Perforated server rack front door with metallic frame & subtle status LED bar
  const rackDoor = makeTex(
    128,
    (ctx, s) => {
      ctx.fillStyle = '#1e293b';
      ctx.fillRect(0, 0, s, s);
      // Outer metallic bezel
      ctx.strokeStyle = '#475569';
      ctx.lineWidth = 6;
      ctx.strokeRect(3, 3, s - 6, s - 6);
      // Perforated honeycomb mesh area
      ctx.fillStyle = '#0f172a';
      ctx.fillRect(14, 16, s - 28, s - 28);
      ctx.fillStyle = 'rgba(148, 163, 184, 0.22)';
      for (let y = 20; y < s - 16; y += 5) {
        for (let x = 18; x < s - 18; x += 6) {
          ctx.fillRect(x + ((y / 5) % 2) * 2, y, 2.5, 2.5);
        }
      }
      // Subtle horizontal U-bay divider accents
      ctx.fillStyle = 'rgba(56, 189, 248, 0.35)';
      ctx.fillRect(22, 10, s - 44, 3);
      // Handle accent on right bezel
      ctx.fillStyle = '#94a3b8';
      ctx.fillRect(s - 12, s * 0.42, 4, s * 0.16);
    },
    1,
    1,
  );

  // 3. Architectural aluminum/precast cladding panel joints
  const facadePanel = makeTex(
    256,
    (ctx, s) => {
      ctx.fillStyle = '#e2e8f0';
      ctx.fillRect(0, 0, s, s);
      const grad = ctx.createLinearGradient(0, 0, 0, s);
      grad.addColorStop(0, '#f1f5f9');
      grad.addColorStop(1, '#dbe3ed');
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, s, s);
      ctx.strokeStyle = 'rgba(100, 116, 139, 0.24)';
      ctx.lineWidth = 2;
      for (let i = 0; i <= 4; i++) {
        const p = (s / 4) * i;
        ctx.beginPath();
        ctx.moveTo(p, 0);
        ctx.lineTo(p, s);
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.moveTo(0, s * 0.5);
      ctx.lineTo(s, s * 0.5);
      ctx.stroke();
    },
    3,
    1,
  );

  // 4. Architectural stone plaza ground grid
  const groundPlaza = makeTex(
    256,
    (ctx, s) => {
      ctx.fillStyle = '#e2e9f1';
      ctx.fillRect(0, 0, s, s);
      ctx.strokeStyle = 'rgba(148, 163, 184, 0.22)';
      ctx.lineWidth = 1.5;
      ctx.strokeRect(0, 0, s, s);
      ctx.strokeStyle = 'rgba(148, 163, 184, 0.12)';
      ctx.beginPath();
      ctx.moveTo(s / 2, 0);
      ctx.lineTo(s / 2, s);
      ctx.moveTo(0, s / 2);
      ctx.lineTo(s, s / 2);
      ctx.stroke();
    },
    36,
    36,
  );

  // 5. Muted ArchViz sage-green manicured lawn texture
  const grass = makeTex(
    256,
    (ctx, s) => {
      ctx.fillStyle = '#8aa384';
      ctx.fillRect(0, 0, s, s);
      for (let i = 0; i < 8; i++) {
        ctx.fillStyle = i % 2 === 0 ? 'rgba(176, 198, 168, 0.16)' : 'rgba(104, 128, 98, 0.12)';
        ctx.fillRect(0, (s / 8) * i, s, s / 8);
      }
      let seed = 42;
      const rand = () => {
        seed = (seed * 1664525 + 1013904223) % 4294967296;
        return seed / 4294967296;
      };
      for (let i = 0; i < 700; i++) {
        const x = rand() * s;
        const y = rand() * s;
        ctx.fillStyle = rand() > 0.5 ? 'rgba(196, 214, 188, 0.22)' : 'rgba(92, 116, 88, 0.18)';
        ctx.fillRect(x, y, 2, 2);
      }
    },
    8,
    8,
  );

  // 6. Soft architectural cool-slate asphalt road texture
  const asphalt = makeTex(
    256,
    (ctx, s) => {
      ctx.fillStyle = '#6c7785';
      ctx.fillRect(0, 0, s, s);
      let seed = 1337;
      const rand = () => {
        seed = (seed * 1664525 + 1013904223) % 4294967296;
        return seed / 4294967296;
      };
      for (let i = 0; i < 1200; i++) {
        const x = rand() * s;
        const y = rand() * s;
        const v = Math.floor(96 + rand() * 34);
        ctx.fillStyle = `rgba(${v}, ${v + 6}, ${v + 12}, 0.35)`;
        ctx.fillRect(x, y, 2, 2);
      }
    },
    8,
    8,
  );

  return { raisedFloor, rackDoor, facadePanel, groundPlaza, grass, asphalt };
}

/**
 * Photorealistic procedural sky-dome PMREM environment reflection for glass curtain walls & metallic finishes.
 * Zero external HDRI network fetches; cleanly disposed on unmount.
 */
const BuildingPhotorealEnvironment: React.FC = () => {
  const { gl, scene } = useThree();

  useEffect(() => {
    const pmrem = new THREE.PMREMGenerator(gl);
    pmrem.compileEquirectangularShader();

    const envScene = new THREE.Scene();
    const skyGeo = new THREE.SphereGeometry(50, 32, 16);
    const skyCanvas = document.createElement('canvas');
    skyCanvas.width = 512;
    skyCanvas.height = 256;
    const ctx = skyCanvas.getContext('2d');
    if (ctx) {
      const grad = ctx.createLinearGradient(0, 0, 0, 256);
      grad.addColorStop(0.0, '#4f86c6');
      grad.addColorStop(0.28, '#8ec5ef');
      grad.addColorStop(0.47, '#e2f0fb');
      grad.addColorStop(0.52, '#f8fafc');
      grad.addColorStop(0.62, '#cbd5e1');
      grad.addColorStop(1.0, '#64748b');
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, 512, 256);
      // Soft architectural sunlit clouds in upper hemisphere
      ctx.fillStyle = 'rgba(255, 255, 255, 0.55)';
      [
        [90, 62, 58, 16],
        [220, 48, 72, 18],
        [370, 70, 64, 15],
        [460, 54, 48, 14],
      ].forEach(([cx, cy, rx, ry]) => {
        ctx.beginPath();
        ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
        ctx.fill();
      });
      // Warm sun disk highlight for crisp glass reflections
      const sunGrad = ctx.createRadialGradient(135, 68, 2, 135, 68, 34);
      sunGrad.addColorStop(0, 'rgba(255, 252, 240, 1)');
      sunGrad.addColorStop(0.4, 'rgba(255, 248, 220, 0.55)');
      sunGrad.addColorStop(1, 'rgba(255, 248, 220, 0)');
      ctx.fillStyle = sunGrad;
      ctx.fillRect(95, 28, 80, 80);
    }
    const skyTex = new THREE.CanvasTexture(skyCanvas);
    skyTex.colorSpace = THREE.SRGBColorSpace;
    const skyMat = new THREE.MeshBasicMaterial({ map: skyTex, side: THREE.BackSide });
    const skyMesh = new THREE.Mesh(skyGeo, skyMat);
    envScene.add(skyMesh);

    const envRT = pmrem.fromScene(envScene, 0.035);
    const prevEnv = scene.environment;
    scene.environment = envRT.texture;

    skyGeo.dispose();
    skyMat.dispose();
    skyTex.dispose();
    pmrem.dispose();

    return () => {
      scene.environment = prevEnv;
      envRT.dispose();
    };
  }, [gl, scene]);

  return null;
};

/**
 * Photorealistic Data Center Campus Surroundings:
 * Landscaped lawn beds, multi-tier ornamental trees & hedges, modern street lamps,
 * asphalt access road with crosswalk & parking bays, and outdoor utility generator/chiller yard.
 */
const BuildingCampusGrounds: React.FC<{
  slabWidth: number;
  slabDepth: number;
  unitBox: THREE.BoxGeometry;
  textures: BuildingProceduralTextures;
}> = ({ slabWidth, slabDepth, unitBox, textures }) => {
  const halfW = slabWidth / 2;
  const halfD = slabDepth / 2;
  const roadZ = halfD + 4.4;
  const roadW = Math.max(slabWidth + 14, 26);
  const sideRoadX = halfW + 4.6;
  const sideRoadD = slabDepth + 9.2;

  const treePositions = useMemo((): Array<{ x: number; z: number; scale: number; rotY: number }> => {
    const pts: Array<{ x: number; z: number; scale: number; rotY: number }> = [];
    // Left landscaped park strip (soft architectural rhythm)
    const leftX = -halfW - 3.35;
    const stepZ = Math.max(4.0, slabDepth / 2.8);
    for (let z = -halfD - 0.6; z <= halfD + 1.0; z += stepZ) {
      pts.push({
        x: leftX,
        z,
        scale: 0.9 + Math.abs(Math.sin(z * 1.7)) * 0.24,
        rotY: (pts.length * 1.37) % (Math.PI * 2),
      });
    }
    // Back green belt (-Z)
    const backZ = -halfD - 3.2;
    const stepX = Math.max(4.4, slabWidth / 3.5);
    for (let x = -halfW - 1.0; x <= halfW + 1.4; x += stepX) {
      pts.push({
        x,
        z: backZ,
        scale: 0.94 + Math.abs(Math.cos(x * 1.3)) * 0.26,
        rotY: (pts.length * 2.11) % (Math.PI * 2),
      });
    }
    // Front avenue framing trees flanking the stone plaza
    pts.push({ x: -halfW - 1.5, z: halfD + 2.1, scale: 0.85, rotY: 0.5 });
    pts.push({ x: halfW + 1.5, z: halfD + 2.1, scale: 0.88, rotY: 1.9 });
    pts.push({ x: -halfW + 1.8, z: halfD + 6.9, scale: 0.98, rotY: 2.7 });
    pts.push({ x: halfW - 1.8, z: halfD + 6.9, scale: 0.96, rotY: 3.8 });
    return pts;
  }, [halfW, halfD, slabWidth, slabDepth]);

  const lampPositions = useMemo((): Array<{ x: number; z: number; rotY: number }> => {
    return [
      { x: -halfW * 0.68, z: roadZ - 1.75, rotY: 0 },
      { x: halfW * 0.68, z: roadZ - 1.75, rotY: 0 },
      { x: -halfW - 3.5, z: roadZ - 1.75, rotY: 0 },
      { x: halfW + 3.5, z: roadZ - 1.75, rotY: 0 },
      { x: sideRoadX - 1.65, z: -halfD * 0.45, rotY: Math.PI / 2 },
      { x: sideRoadX - 1.65, z: halfD * 0.35, rotY: Math.PI / 2 },
    ];
  }, [halfW, halfD, roadZ, sideRoadX]);

  return (
    <group name="CAMPUS_INFRASTRUCTURE" position={[0, -0.2, 0]}>
      {/* Warm-gray architectural stone campus base (replaces harsh green square patch) */}
      <mesh geometry={unitBox} position={[0, -0.02, 0.6]} scale={[slabWidth + 15.5, 0.06, slabDepth + 16.5]} receiveShadow>
        <meshStandardMaterial color="#d9e2ec" roughness={0.86} metalness={0.03} />
      </mesh>
      {/* Subtle stone border frame around campus site */}
      <mesh geometry={unitBox} position={[0, -0.035, 0.6]} scale={[slabWidth + 16.1, 0.04, slabDepth + 17.1]} receiveShadow>
        <meshStandardMaterial color="#cbd5e1" roughness={0.82} metalness={0.04} />
      </mesh>

      {/* Recessed Landscaped Sage-Green Garden Islands (left, back, and front boulevard strips) */}
      {/* Left garden island (-X) */}
      <group position={[-halfW - 3.35, 0.025, 0]}>
        <mesh geometry={unitBox} scale={[3.4, 0.06, slabDepth + 4.4]} receiveShadow>
          <meshStandardMaterial color="#cbd5e1" roughness={0.76} />
        </mesh>
        <mesh geometry={unitBox} position={[0, 0.02, 0]} scale={[3.05, 0.05, slabDepth + 4.0]} receiveShadow>
          <meshStandardMaterial color="#8fa889" map={textures.grass ?? undefined} roughness={0.92} />
        </mesh>
      </group>
      {/* Back garden island (-Z) */}
      <group position={[0.4, 0.025, -halfD - 3.2]}>
        <mesh geometry={unitBox} scale={[slabWidth + 6.4, 0.06, 3.0]} receiveShadow>
          <meshStandardMaterial color="#cbd5e1" roughness={0.76} />
        </mesh>
        <mesh geometry={unitBox} position={[0, 0.02, 0]} scale={[slabWidth + 6.0, 0.05, 2.65]} receiveShadow>
          <meshStandardMaterial color="#8fa889" map={textures.grass ?? undefined} roughness={0.92} />
        </mesh>
      </group>
      {/* Front boulevard green strip beyond road (+Z) */}
      <group position={[0.4, 0.025, roadZ + 2.6]}>
        <mesh geometry={unitBox} scale={[slabWidth + 11.0, 0.06, 1.75]} receiveShadow>
          <meshStandardMaterial color="#cbd5e1" roughness={0.76} />
        </mesh>
        <mesh geometry={unitBox} position={[0, 0.02, 0]} scale={[slabWidth + 10.6, 0.05, 1.45]} receiveShadow>
          <meshStandardMaterial color="#8fa889" map={textures.grass ?? undefined} roughness={0.92} />
        </mesh>
      </group>

      {/* Main Front Cool-Slate Asphalt Access Road (+Z) */}
      <mesh
        geometry={unitBox}
        position={[0.6, 0.028, roadZ]}
        scale={[roadW, 0.032, 3.1]}
        receiveShadow
      >
        <meshStandardMaterial
          color="#6b7684"
          map={textures.asphalt ?? undefined}
          roughness={0.86}
          metalness={0.04}
        />
      </mesh>
      {/* Side Service Asphalt Lane (+X) */}
      <mesh
        geometry={unitBox}
        position={[sideRoadX, 0.028, 0.5]}
        scale={[2.6, 0.032, sideRoadD]}
        receiveShadow
      >
        <meshStandardMaterial
          color="#6b7684"
          map={textures.asphalt ?? undefined}
          roughness={0.86}
          metalness={0.04}
        />
      </mesh>
      {/* Clean Light Granite Road Curbs */}
      <mesh geometry={unitBox} position={[0.6, 0.05, roadZ - 1.6]} scale={[roadW, 0.06, 0.14]} receiveShadow>
        <meshStandardMaterial color="#e2e8f0" roughness={0.72} metalness={0.04} />
      </mesh>
      <mesh geometry={unitBox} position={[0.6, 0.05, roadZ + 1.6]} scale={[roadW, 0.06, 0.14]} receiveShadow>
        <meshStandardMaterial color="#e2e8f0" roughness={0.72} metalness={0.04} />
      </mesh>

      {/* Subtle white road center markings */}
      {Array.from({ length: 9 }).map((_, idx) => {
        const x = -roadW / 2 + 2.2 + idx * ((roadW - 4.4) / 8);
        if (Math.abs(x) < 1.8) return null;
        return (
          <mesh key={`dash-${idx}`} geometry={unitBox} position={[x, 0.047, roadZ]} scale={[1.3, 0.006, 0.09]}>
            <meshStandardMaterial color="#eef2f6" roughness={0.65} />
          </mesh>
        );
      })}
      {/* Entrance Pedestrian Crosswalk Stripes */}
      {[-0.9, -0.45, 0, 0.45, 0.9].map((dz, idx) => (
        <mesh key={`cw-${idx}`} geometry={unitBox} position={[0, 0.048, roadZ + dz]} scale={[2.2, 0.006, 0.22]}>
          <meshStandardMaterial color="#f1f5f9" roughness={0.6} />
        </mesh>
      ))}

      {/* Front Stone Walkway connecting entrance apron to crosswalk */}
      <mesh geometry={unitBox} position={[0, 0.038, halfD + 1.95]} scale={[3.4, 0.04, 1.95]} receiveShadow>
        <meshStandardMaterial color="#e2e8f0" roughness={0.7} metalness={0.05} />
      </mesh>

      {/* Front Architectural Planter Beds with Sculpted Sage Hedges flanking walkway */}
      {[-1, 1].map((side) => {
        const bedW = Math.max(2.2, halfW - 1.8);
        const bedX = side * (1.85 + bedW / 2);
        return (
          <group key={`planter-${side}`} position={[bedX, 0.04, halfD + 1.85]}>
            <mesh geometry={unitBox} position={[0, 0.09, 0]} scale={[bedW, 0.2, 1.0]} castShadow receiveShadow>
              <meshStandardMaterial color="#e2e8f0" roughness={0.68} metalness={0.05} />
            </mesh>
            <mesh geometry={unitBox} position={[0, 0.19, 0]} scale={[bedW - 0.16, 0.03, 0.84]}>
              <meshStandardMaterial color="#6e6257" roughness={0.95} />
            </mesh>
            <mesh geometry={unitBox} position={[0, 0.34, 0]} scale={[bedW - 0.28, 0.28, 0.56]} castShadow receiveShadow>
              <meshStandardMaterial color="#6d8c69" roughness={0.88} />
            </mesh>
          </group>
        );
      })}

      {/* Outdoor Visitor Parking Bay Markings on +X Side */}
      {[0, 1, 2].map((slot) => {
        const pz = -halfD * 0.4 + slot * 1.9;
        return (
          <group key={`park-${slot}`} position={[sideRoadX + 2.25, 0.028, pz]}>
            <mesh geometry={unitBox} scale={[2.0, 0.028, 1.72]} receiveShadow>
              <meshStandardMaterial color="#768291" roughness={0.86} />
            </mesh>
            <mesh geometry={unitBox} position={[0, 0.019, 0.84]} scale={[1.9, 0.006, 0.055]}>
              <meshStandardMaterial color="#e2e8f0" roughness={0.6} />
            </mesh>
          </group>
        );
      })}

      {/* Outdoor Utility / Backup Generator & Chiller Compound (-X side) */}
      <group name="OUTDOOR_UTILITY_YARD" position={[-halfW - 1.55, 0.04, -halfD * 0.15]}>
        <mesh geometry={unitBox} position={[0, 0.03, 0]} scale={[1.95, 0.06, 4.2]} receiveShadow>
          <meshStandardMaterial color="#cbd5e1" roughness={0.78} metalness={0.08} />
        </mesh>
        {[-1.05, 1.05].map((dz, idx) => (
          <group key={`gen-${idx}`} position={[0, 0.52, dz]}>
            <mesh geometry={unitBox} scale={[1.2, 0.92, 1.55]} castShadow receiveShadow>
              <meshStandardMaterial color="#dce4ee" roughness={0.42} metalness={0.32} />
            </mesh>
            <mesh geometry={unitBox} position={[0, 0.48, 0]} scale={[1.24, 0.06, 1.59]}>
              <meshStandardMaterial color="#475569" roughness={0.38} metalness={0.42} />
            </mesh>
            <mesh geometry={unitBox} position={[-0.61, 0.06, 0]} scale={[0.04, 0.5, 1.1]}>
              <meshStandardMaterial color="#64748b" roughness={0.5} metalness={0.38} />
            </mesh>
          </group>
        ))}
      </group>

      {/* Entrance Campus Monument Sign */}
      <group position={[-2.5, 0.04, halfD + 2.4]}>
        <mesh geometry={unitBox} position={[0, 0.1, 0]} scale={[1.3, 0.2, 0.34]} castShadow>
          <meshStandardMaterial color="#64748b" roughness={0.5} metalness={0.25} />
        </mesh>
        <mesh geometry={unitBox} position={[0, 0.58, 0]} scale={[1.14, 0.76, 0.16]} castShadow>
          <meshStandardMaterial color="#1e293b" roughness={0.3} metalness={0.45} />
        </mesh>
        <mesh geometry={unitBox} position={[0, 0.66, 0.088]} scale={[0.88, 0.12, 0.02]}>
          <meshStandardMaterial color="#38bdf8" emissive="#38bdf8" emissiveIntensity={0.65} roughness={0.2} />
        </mesh>
      </group>

      {/* Soft ArchViz Multi-Cluster Broadleaf Landscape Trees (muted natural sage-olive palette) */}
      {treePositions.map((t, i) => (
        <group
          key={`tree-${i}`}
          position={[t.x, 0.05, t.z]}
          rotation={[0, t.rotY, 0]}
          scale={[t.scale, t.scale, t.scale]}
        >
          {/* Minimalist stone tree collar */}
          <mesh position={[0, 0.03, 0]} receiveShadow>
            <cylinderGeometry args={[0.38, 0.42, 0.06, 16]} />
            <meshStandardMaterial color="#d6dee8" roughness={0.78} />
          </mesh>
          {/* Slender natural timber trunk */}
          <mesh position={[0, 0.85, 0]} castShadow>
            <cylinderGeometry args={[0.065, 0.11, 1.65, 10]} />
            <meshStandardMaterial color="#756152" roughness={0.92} />
          </mesh>
          {/* Soft multi-sphere organic canopy cluster */}
          <mesh position={[0, 1.85, 0]} scale={[1.05, 0.88, 1.0]} castShadow receiveShadow>
            <sphereGeometry args={[0.76, 16, 12]} />
            <meshStandardMaterial color="#6f8f6b" roughness={0.88} />
          </mesh>
          <mesh position={[0.42, 2.08, 0.24]} scale={[0.96, 0.84, 0.92]} castShadow>
            <sphereGeometry args={[0.56, 14, 10]} />
            <meshStandardMaterial color="#809f7a" roughness={0.86} />
          </mesh>
          <mesh position={[-0.38, 2.02, -0.22]} scale={[0.92, 0.86, 0.96]} castShadow>
            <sphereGeometry args={[0.54, 14, 10]} />
            <meshStandardMaterial color="#8dad86" roughness={0.86} />
          </mesh>
          <mesh position={[0.08, 2.38, -0.14]} scale={[0.95, 0.82, 0.92]} castShadow>
            <sphereGeometry args={[0.48, 14, 10]} />
            <meshStandardMaterial color="#96b58f" roughness={0.85} />
          </mesh>
          <mesh position={[-0.22, 1.72, 0.36]} scale={[0.92, 0.82, 0.9]} castShadow>
            <sphereGeometry args={[0.45, 14, 10]} />
            <meshStandardMaterial color="#668562" roughness={0.88} />
          </mesh>
        </group>
      ))}

      {/* Modern Architectural Campus Street Lamps */}
      {lampPositions.map((lp, idx) => (
        <group key={`lamp-${idx}`} position={[lp.x, 0.02, lp.z]} rotation={[0, lp.rotY, 0]}>
          {/* Pole base plinth */}
          <mesh position={[0, 0.12, 0]} castShadow>
            <cylinderGeometry args={[0.1, 0.13, 0.24, 10]} />
            <meshStandardMaterial color="#334155" roughness={0.42} metalness={0.55} />
          </mesh>
          {/* Tapered dark metallic lamp pole */}
          <mesh position={[0, 1.65, 0]} castShadow>
            <cylinderGeometry args={[0.042, 0.065, 3.0, 10]} />
            <meshStandardMaterial color="#1e293b" roughness={0.34} metalness={0.68} />
          </mesh>
          {/* Cantilever arm */}
          <mesh geometry={unitBox} position={[0, 3.12, 0.34]} scale={[0.06, 0.055, 0.72]} castShadow>
            <meshStandardMaterial color="#1e293b" roughness={0.34} metalness={0.68} />
          </mesh>
          {/* Sleek LED luminaire housing */}
          <mesh geometry={unitBox} position={[0, 3.1, 0.66]} scale={[0.24, 0.06, 0.36]} castShadow>
            <meshStandardMaterial color="#334155" roughness={0.3} metalness={0.6} />
          </mesh>
          {/* Warm-white emissive LED diffuser */}
          <mesh geometry={unitBox} position={[0, 3.065, 0.66]} scale={[0.19, 0.015, 0.28]}>
            <meshStandardMaterial
              color="#fef9c3"
              emissive="#fde68a"
              emissiveIntensity={1.6}
              roughness={0.2}
            />
          </mesh>
        </group>
      ))}
    </group>
  );
};

class SilentGlbErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { hasError: boolean }
> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false };
  }
  static getDerivedStateFromError() {
    return { hasError: true };
  }
  render() {
    return this.state.hasError ? null : this.props.children;
  }
}

const GlbModelInstance: React.FC<{
  url: string;
  position?: [number, number, number];
  scale?: [number, number, number];
  rotation?: [number, number, number];
}> = ({ url, position = [0, 0, 0], scale = [1, 1, 1], rotation = [0, 0, 0] }) => {
  const { scene } = useGLTF(url);
  const cloned = useMemo(() => {
    const c = scene.clone(true);
    c.traverse((obj) => {
      if ((obj as THREE.Mesh).isMesh) {
        obj.castShadow = true;
        obj.receiveShadow = true;
      }
    });
    return c;
  }, [scene]);
  return <primitive object={cloned} position={position} scale={scale} rotation={rotation} />;
};

/**
 * Architectural exterior shell extras (roof slab, parapet, rooftop HVAC, entrance canopy, riser).
 * BLD-002/007: Completely unmounted in `cutaway` and `top` modes (or when a floor is focused)
 * so hidden elements NEVER obstruct view and NEVER intercept raycasting or pollute GLB export.
 */
const BuildingArchitecturalShellExtras: React.FC<{
  floorCount: number;
  slabWidth: number;
  slabDepth: number;
  exploded: boolean;
  unitBox: THREE.BoxGeometry;
}> = ({ floorCount, slabWidth, slabDepth, exploded, unitBox }) => {
  const floorPitch = exploded ? FLOOR_PITCH_EXPLODED : FLOOR_PITCH_NORMAL;
  // Seat the roof tightly on top of the highest floor's curtain wall (never floating with a gap)
  const roofY = (Math.max(1, floorCount) - 1) * floorPitch + FLOOR_PITCH_NORMAL;
  const hvacScale = Math.min(1.05, Math.max(0.68, slabWidth / 13.5));
  const entranceScale = Math.min(0.95, Math.max(0.65, slabWidth / 13.5));

  return (
    <SilentGlbErrorBoundary>
      <React.Suspense fallback={null}>
        {/* Ground-floor architectural granite plinth & entry steps */}
        <group name="BUILDING_PLINTH" position={[0, -0.14, 0]}>
          {/* Outer wide architectural plaza base */}
          <mesh
            geometry={unitBox}
            position={[0, -0.05, 0]}
            scale={[slabWidth + 1.9, 0.14, slabDepth + 1.9]}
            receiveShadow
          >
            <meshStandardMaterial color="#cbd5e1" roughness={0.78} metalness={0.05} />
          </mesh>
          {/* Inner dark granite podium */}
          <mesh
            geometry={unitBox}
            position={[0, 0.03, 0]}
            scale={[slabWidth + 0.72, 0.16, slabDepth + 0.72]}
            receiveShadow
            castShadow
          >
            <meshStandardMaterial color="#334155" roughness={0.62} metalness={0.18} />
          </mesh>
          {/* Front entrance walkway apron */}
          <mesh
            geometry={unitBox}
            position={[0, -0.01, slabDepth / 2 + 0.62]}
            scale={[Math.min(5.2, slabWidth * 0.42), 0.1, 0.95]}
            receiveShadow
          >
            <meshStandardMaterial color="#94a3b8" roughness={0.7} metalness={0.08} />
          </mesh>
        </group>

        {/* Ground-floor architectural glass entrance canopy (+Z front) */}
        <group
          position={[0, -0.08, slabDepth / 2 + 0.42]}
          scale={[entranceScale, entranceScale, entranceScale]}
        >
          <GlbModelInstance url={BUILDING_GLB_URLS.entranceCanopy} />
        </group>

        {/* Full-height weak-current / fiber riser core shaft */}
        <group
          position={[-slabWidth / 2 + 0.85, -0.08, -slabDepth / 2 + 0.85]}
          scale={[0.78, Math.max(FLOOR_PITCH_NORMAL, roofY), 0.78]}
        >
          <GlbModelInstance url={BUILDING_GLB_URLS.riserShaft} />
        </group>

        {/* Roof slab + architectural parapet coping + maintenance walkway + rooftop HVAC */}
        <group position={[0, roofY, 0]}>
          {/* Structural roof fascia overhang */}
          <mesh
            geometry={unitBox}
            position={[0, -0.11, 0]}
            scale={[slabWidth + 0.42, 0.18, slabDepth + 0.42]}
            receiveShadow
            castShadow
          >
            <meshStandardMaterial color="#334155" roughness={0.45} metalness={0.28} />
          </mesh>
          {/* Waterproof architectural membrane roof deck */}
          <mesh
            geometry={unitBox}
            position={[0, -0.005, 0]}
            scale={[slabWidth + 0.06, 0.04, slabDepth + 0.06]}
            receiveShadow
          >
            <meshStandardMaterial color="#64748b" roughness={0.82} metalness={0.06} />
          </mesh>
          {/* Roof safety maintenance walkway strip */}
          <mesh
            geometry={unitBox}
            position={[0, 0.02, slabDepth * 0.24]}
            scale={[slabWidth * 0.72, 0.018, 0.85]}
            receiveShadow
          >
            <meshStandardMaterial color="#cbd5e1" roughness={0.72} metalness={0.08} />
          </mesh>
          {/* Architectural parapet walls with dark metallic coping */}
          {[
            { pos: [0, 0.15, slabDepth / 2 + 0.1] as [number, number, number], scl: [slabWidth + 0.34, 0.3, 0.14] as [number, number, number] },
            { pos: [0, 0.15, -slabDepth / 2 - 0.1] as [number, number, number], scl: [slabWidth + 0.34, 0.3, 0.14] as [number, number, number] },
            { pos: [-slabWidth / 2 - 0.1, 0.15, 0] as [number, number, number], scl: [0.14, 0.3, slabDepth + 0.34] as [number, number, number] },
            { pos: [slabWidth / 2 + 0.1, 0.15, 0] as [number, number, number], scl: [0.14, 0.3, slabDepth + 0.34] as [number, number, number] },
          ].map((p, idx) => (
            <group key={`parapet-${idx}`}>
              <mesh geometry={unitBox} position={p.pos} scale={p.scl} castShadow receiveShadow>
                <meshStandardMaterial color="#e2e8f0" roughness={0.5} metalness={0.14} />
              </mesh>
              <mesh
                geometry={unitBox}
                position={[p.pos[0], p.pos[1] + 0.165, p.pos[2]]}
                scale={[p.scl[0] + 0.04, 0.04, p.scl[2] + 0.04]}
              >
                <meshStandardMaterial color="#334155" roughness={0.35} metalness={0.42} />
              </mesh>
            </group>
          ))}
          {/* Rooftop Architectural Crown Frame */}
          <group position={[0, 0.42, 0]}>
            {[
              { pos: [0, 0, slabDepth / 2 + 0.1] as [number, number, number], scl: [slabWidth + 0.38, 0.07, 0.08] as [number, number, number] },
              { pos: [0, 0, -slabDepth / 2 - 0.1] as [number, number, number], scl: [slabWidth + 0.38, 0.07, 0.08] as [number, number, number] },
              { pos: [-slabWidth / 2 - 0.1, 0, 0] as [number, number, number], scl: [0.08, 0.07, slabDepth + 0.38] as [number, number, number] },
              { pos: [slabWidth / 2 + 0.1, 0, 0] as [number, number, number], scl: [0.08, 0.07, slabDepth + 0.38] as [number, number, number] },
            ].map((bar, bIdx) => (
              <mesh key={`crown-${bIdx}`} geometry={unitBox} position={bar.pos} scale={bar.scl}>
                <meshStandardMaterial color="#94a3b8" roughness={0.28} metalness={0.65} />
              </mesh>
            ))}
          </group>
          <GlbModelInstance
            url={BUILDING_GLB_URLS.rooftopHvac}
            position={[0.4, 0.02, -0.35]}
            scale={[hvacScale, hvacScale, hvacScale]}
          />
        </group>
      </React.Suspense>
    </SilentGlbErrorBoundary>
  );
};

/**
 * BLD-002/003: Bounding-box auto-framing camera rig with ~45° azimuth and ~42° elevation
 * in cutaway/overview modes, zero auto-rotation, and smooth adaptation to container size.
 */
const BuildingCameraRig: React.FC<{
  cameraView: BuildingViewMode;
  floorCount: number;
  activeFloorIndex: number | null;
  slabWidth: number;
  slabDepth: number;
  focusNonce: number;
  containerSize: { width: number; height: number };
  controlsRef: React.RefObject<any>;
}> = ({
  cameraView,
  floorCount,
  activeFloorIndex,
  slabWidth,
  slabDepth,
  focusNonce,
  containerSize,
  controlsRef,
}) => {
  const { camera, size } = useThree();
  const targetPosRef = useRef<THREE.Vector3 | null>(null);
  const targetLookRef = useRef<THREE.Vector3 | null>(null);
  const initializedRef = useRef(false);

  useEffect(() => {
    const viewW = Math.max(1, containerSize.width || size.width);
    const viewH = Math.max(1, containerSize.height || size.height);
    const aspect = viewW / viewH;
    const fovRad = THREE.MathUtils.degToRad(38);
    const halfFovV = fovRad / 2;
    const halfFovH = Math.atan(Math.tan(halfFovV) * aspect);
    const limitingHalfFov = Math.min(halfFovV, halfFovH);

    const floorPitch = cameraView === 'exploded' ? FLOOR_PITCH_EXPLODED : FLOOR_PITCH_NORMAL;
    const visibleFloors =
      cameraView === 'cutaway' && activeFloorIndex !== null
        ? activeFloorIndex + 1
        : Math.max(1, floorCount);

    const contentH =
      cameraView === 'cutaway' || cameraView === 'top'
        ? Math.max(2.4, (visibleFloors - 1) * floorPitch + CUTAWAY_WALL_HEIGHT)
        : Math.max(FLOOR_PITCH_NORMAL, visibleFloors * floorPitch) + 1.2;

    const focusY =
      cameraView === 'cutaway' && activeFloorIndex !== null
        ? activeFloorIndex * floorPitch + 0.85
        : cameraView === 'cutaway' && floorCount <= 1
          ? 0.75
          : contentH * 0.44;

    const halfW = slabWidth * 0.5;
    const halfD = slabDepth * 0.5;
    const halfH = (cameraView === 'cutaway' && floorCount <= 1 ? 2.4 : contentH) * 0.5;
    const boundingRadius = Math.sqrt(halfW * halfW + halfD * halfD + halfH * halfH);
    const baseDist = (boundingRadius / Math.max(0.2, Math.sin(limitingHalfFov))) * 0.94;

    if (cameraView === 'top') {
      const topDist = Math.max(baseDist * 0.92, Math.max(slabWidth, slabDepth) * 1.18);
      targetPosRef.current = new THREE.Vector3(0.01, focusY + topDist, 0.01);
      targetLookRef.current = new THREE.Vector3(0, focusY * 0.5, 0);
    } else if (cameraView === 'exploded') {
      const az = THREE.MathUtils.degToRad(45);
      const el = THREE.MathUtils.degToRad(36);
      const dist = baseDist * 1.12;
      targetPosRef.current = new THREE.Vector3(
        dist * Math.cos(el) * Math.sin(az),
        focusY + dist * Math.sin(el),
        dist * Math.cos(el) * Math.cos(az),
      );
      targetLookRef.current = new THREE.Vector3(0, focusY, 0);
    } else if (cameraView === 'cutaway') {
      // Oblique top-down ~45° azimuth, ~42° elevation
      const az = THREE.MathUtils.degToRad(45);
      const el = THREE.MathUtils.degToRad(42);
      const dist = baseDist * 0.96;
      targetPosRef.current = new THREE.Vector3(
        dist * Math.cos(el) * Math.sin(az),
        focusY + dist * Math.sin(el),
        dist * Math.cos(el) * Math.cos(az),
      );
      targetLookRef.current = new THREE.Vector3(0, focusY, 0);
    } else {
      // Overview: oblique ~45° azimuth, ~38° elevation
      const az = THREE.MathUtils.degToRad(45);
      const el = THREE.MathUtils.degToRad(38);
      const dist = baseDist * 1.04;
      targetPosRef.current = new THREE.Vector3(
        dist * Math.cos(el) * Math.sin(az),
        focusY + dist * Math.sin(el),
        dist * Math.cos(el) * Math.cos(az),
      );
      targetLookRef.current = new THREE.Vector3(0, focusY, 0);
    }

    // Snap immediately on first mount so there's no disorienting initial swoop
    if (!initializedRef.current && targetPosRef.current && targetLookRef.current) {
      camera.position.copy(targetPosRef.current);
      if (controlsRef.current) {
        controlsRef.current.target.copy(targetLookRef.current);
        controlsRef.current.update();
      } else {
        camera.lookAt(targetLookRef.current);
      }
      targetPosRef.current = null;
      targetLookRef.current = null;
      initializedRef.current = true;
    }
  }, [
    camera,
    cameraView,
    floorCount,
    activeFloorIndex,
    slabWidth,
    slabDepth,
    focusNonce,
    containerSize.width,
    containerSize.height,
    size.width,
    size.height,
    controlsRef,
  ]);

  useFrame((state, delta) => {
    if (!targetPosRef.current || !targetLookRef.current) return;
    const t = Math.min(1, delta * 5.8);
    camera.position.lerp(targetPosRef.current, t);
    if (controlsRef.current) {
      controlsRef.current.target.lerp(targetLookRef.current, t);
      controlsRef.current.update();
    }
    if (camera.position.distanceTo(targetPosRef.current) < 0.06) {
      camera.position.copy(targetPosRef.current);
      if (controlsRef.current) {
        controlsRef.current.target.copy(targetLookRef.current);
        controlsRef.current.update();
      }
      targetPosRef.current = null;
      targetLookRef.current = null;
    }
    state.invalidate();
  });

  return null;
};

/**
 * BLD-012: High-density InstancedMesh rack renderer when a room exceeds INSTANCED_RACK_THRESHOLD racks.
 */
const InstancedRoomRacks: React.FC<{
  racks: BuildingRackTwinNode[];
  lens: BuildingColorLens;
  dimmed: boolean;
  unitBox: THREE.BoxGeometry;
}> = ({ racks, lens, dimmed, unitBox }) => {
  const bodyRef = useRef<THREE.InstancedMesh>(null);
  const capRef = useRef<THREE.InstancedMesh>(null);

  useEffect(() => {
    const bodyMesh = bodyRef.current;
    const capMesh = capRef.current;
    if (!bodyMesh || !capMesh) return;

    const dummy = new THREE.Object3D();
    const color = new THREE.Color();

    for (let i = 0; i < racks.length; i++) {
      const rk = racks[i];
      const visual = resolveRackVisualColor(rk, lens);

      dummy.position.set(rk.x, 0.05 + RACK_HEIGHT_M / 2, rk.z);
      dummy.rotation.set(0, rk.rotationY, 0);
      dummy.scale.set(rk.width, RACK_HEIGHT_M, rk.depth);
      dummy.updateMatrix();
      bodyMesh.setMatrixAt(i, dummy.matrix);
      color.set(visual.body);
      bodyMesh.setColorAt(i, color);

      dummy.position.set(rk.x, 0.05 + RACK_HEIGHT_M + 0.025, rk.z);
      dummy.scale.set(rk.width * 0.92, 0.045, rk.depth * 0.92);
      dummy.updateMatrix();
      capMesh.setMatrixAt(i, dummy.matrix);
      color.set(visual.cap);
      capMesh.setColorAt(i, color);
    }

    bodyMesh.instanceMatrix.needsUpdate = true;
    if (bodyMesh.instanceColor) bodyMesh.instanceColor.needsUpdate = true;
    capMesh.instanceMatrix.needsUpdate = true;
    if (capMesh.instanceColor) capMesh.instanceColor.needsUpdate = true;
  }, [racks, lens]);

  return (
    <group>
      <instancedMesh
        ref={bodyRef}
        args={[unitBox, undefined, racks.length]}
        castShadow={!dimmed}
        receiveShadow
      >
        <meshStandardMaterial
          roughness={0.38}
          metalness={0.32}
          transparent={dimmed}
          opacity={dimmed ? 0.25 : 0.98}
        />
      </instancedMesh>
      <instancedMesh ref={capRef} args={[unitBox, undefined, racks.length]}>
        <meshStandardMaterial
          roughness={0.32}
          metalness={0.18}
          transparent={dimmed}
          opacity={dimmed ? 0.22 : 1}
        />
      </instancedMesh>
    </group>
  );
};

const ArchitecturalFloorSlab: React.FC<{
  floor: BuildingFloorTwinNode;
  slabWidth: number;
  slabDepth: number;
  cameraView: BuildingViewMode;
  isSingleFloor: boolean;
  isActiveFloor: boolean;
  anyFloorSelected: boolean;
  lens: BuildingColorLens;
  selectedRoomId: string | null;
  hoveredRoomId: string | null;
  zh: boolean;
  unitBox: THREE.BoxGeometry;
  textures: BuildingProceduralTextures;
  onSelectFloor: (floorId: string) => void;
  onSelectRoom: (room: BuildingRoomTwinNode, floorId: string) => void;
  onHoverRoom: (roomId: string | null) => void;
  onDoubleClickRoom: (room: BuildingRoomTwinNode) => void;
}> = ({
  floor,
  slabWidth,
  slabDepth,
  cameraView,
  isSingleFloor,
  isActiveFloor,
  anyFloorSelected,
  lens,
  selectedRoomId,
  hoveredRoomId,
  zh,
  unitBox,
  textures,
  onSelectFloor,
  onSelectRoom,
  onHoverRoom,
  onDoubleClickRoom,
}) => {
  const groupRef = useRef<THREE.Group>(null);
  const exploded = cameraView === 'exploded';
  const isCutawayStyle = cameraView === 'cutaway' || cameraView === 'top' || isActiveFloor;
  const floorPitch = exploded ? FLOOR_PITCH_EXPLODED : FLOOR_PITCH_NORMAL;
  const targetY = floor.levelIndex * floorPitch;
  const dimmed = anyFloorSelected && !isActiveFloor;

  useFrame((state, delta) => {
    if (!groupRef.current) return;
    const diff = Math.abs(groupRef.current.position.y - targetY);
    if (diff < 0.002) {
      if (diff !== 0) groupRef.current.position.y = targetY;
      return;
    }
    const k = Math.min(1, delta * 7.2);
    groupRef.current.position.y = THREE.MathUtils.lerp(groupRef.current.position.y, targetY, k);
    state.invalidate();
  });

  const slabOpacity = dimmed ? 0.3 : 1;
  const trimColor = isActiveFloor
    ? '#0ea5e9'
    : floor.healthStatus === 'critical'
      ? '#e11d48'
      : floor.healthStatus === 'warning'
        ? '#f59e0b'
        : '#64748b';
  const mullionCountX = Math.max(2, Math.min(8, Math.round(slabWidth / 2.6)));
  const mullionCountZ = Math.max(2, Math.min(6, Math.round(slabDepth / 2.6)));
  // Exact floor-to-floor structural clear height so adjacent stories lock tightly with zero gap
  const glassWallHeight = FLOOR_PITCH_NORMAL - 0.21;
  const spandrelHeight = 0.34;

  return (
    <group ref={groupRef} position={[0, targetY, 0]} name={`FLOOR_${floor.label}`}>
      {/* Lower dark structural concrete slab with architectural fascia overhang */}
      <mesh
        geometry={unitBox}
        position={[0, -0.045, 0]}
        scale={[slabWidth + 0.24, 0.14, slabDepth + 0.24]}
        receiveShadow
        castShadow={!dimmed}
        onClick={(e) => {
          e.stopPropagation();
          onSelectFloor(floor.id);
        }}
      >
        <meshStandardMaterial
          color={isActiveFloor ? '#1e293b' : '#334155'}
          roughness={0.48}
          metalness={0.28}
          transparent={dimmed}
          opacity={slabOpacity}
        />
      </mesh>

      {/* Upper raised anti-static architectural floor deck */}
      <mesh
        geometry={unitBox}
        position={[0, 0.07, 0]}
        scale={[slabWidth, 0.09, slabDepth]}
        receiveShadow
        onClick={(e) => {
          e.stopPropagation();
          onSelectFloor(floor.id);
        }}
      >
        <meshStandardMaterial
          color={isActiveFloor ? '#f8fafc' : '#eef2f6'}
          map={textures.raisedFloor ?? undefined}
          roughness={0.56}
          metalness={0.08}
          transparent={dimmed}
          opacity={slabOpacity}
        />
      </mesh>

      {/* Crisp front perimeter LED/anodized accent strip */}
      <mesh
        geometry={unitBox}
        position={[0, 0.015, slabDepth / 2 + 0.125]}
        scale={[slabWidth + 0.24, 0.045, 0.03]}
      >
        <meshStandardMaterial
          color={trimColor}
          emissive={isActiveFloor || floor.healthStatus === 'critical' ? trimColor : '#000000'}
          emissiveIntensity={isActiveFloor ? 0.55 : floor.healthStatus === 'critical' ? 0.45 : 0}
          roughness={0.32}
          metalness={0.35}
          transparent={dimmed}
          opacity={dimmed ? 0.25 : 1}
        />
      </mesh>

      {/* BLD-002/007: Cutaway architectural walls with glazing band & anodized mullions */}
      {isCutawayStyle ? (
        <group name="CUTAWAY_WALLS">
          {/* Far Back Wall (-Z): lower solid cladding + upper architectural glazing strip */}
          <mesh
            geometry={unitBox}
            position={[0, 0.115 + 0.52, -slabDepth / 2 + WALL_THICKNESS / 2]}
            scale={[slabWidth, 1.04, WALL_THICKNESS]}
            castShadow={!dimmed}
            receiveShadow
          >
            <meshStandardMaterial
              color="#dce4ee"
              map={textures.facadePanel ?? undefined}
              roughness={0.58}
              metalness={0.1}
              transparent={dimmed}
              opacity={dimmed ? 0.2 : 0.98}
            />
          </mesh>
          {/* Back wall lower dark scuff baseboard */}
          <mesh
            geometry={unitBox}
            position={[0, 0.115 + 0.06, -slabDepth / 2 + WALL_THICKNESS + 0.012]}
            scale={[slabWidth - 0.16, 0.12, 0.025]}
          >
            <meshStandardMaterial color="#334155" roughness={0.45} metalness={0.3} />
          </mesh>
          {/* Back wall upper panoramic glazing band */}
          <mesh
            geometry={unitBox}
            position={[0, 0.115 + 1.04 + (CUTAWAY_WALL_HEIGHT - 1.04) / 2, -slabDepth / 2 + WALL_THICKNESS / 2]}
            scale={[slabWidth - 0.2, CUTAWAY_WALL_HEIGHT - 1.04, 0.05]}
          >
            <meshStandardMaterial
              color="#bae6fd"
              roughness={0.14}
              metalness={0.38}
              transparent
              opacity={dimmed ? 0.08 : 0.34}
              depthWrite={false}
            />
          </mesh>
          {/* Back wall vertical mullions */}
          {Array.from({ length: mullionCountX + 1 }).map((_, idx) => {
            const x = -slabWidth / 2 + (slabWidth / mullionCountX) * idx;
            return (
              <mesh
                key={`bm-${idx}`}
                geometry={unitBox}
                position={[x, 0.115 + CUTAWAY_WALL_HEIGHT / 2, -slabDepth / 2 + WALL_THICKNESS / 2]}
                scale={[0.07, CUTAWAY_WALL_HEIGHT, WALL_THICKNESS + 0.03]}
              >
                <meshStandardMaterial color="#475569" roughness={0.38} metalness={0.42} />
              </mesh>
            );
          })}
          {/* Far Back Wall Dark Metallic Top Coping */}
          <mesh
            geometry={unitBox}
            position={[0, 0.115 + CUTAWAY_WALL_HEIGHT + 0.03, -slabDepth / 2 + WALL_THICKNESS / 2]}
            scale={[slabWidth + 0.06, 0.06, WALL_THICKNESS + 0.06]}
          >
            <meshStandardMaterial color="#334155" roughness={0.35} metalness={0.45} />
          </mesh>

          {/* Far Left Wall (-X): lower solid cladding + upper glazing band */}
          <mesh
            geometry={unitBox}
            position={[-slabWidth / 2 + WALL_THICKNESS / 2, 0.115 + 0.52, 0]}
            scale={[WALL_THICKNESS, 1.04, slabDepth]}
            castShadow={!dimmed}
            receiveShadow
          >
            <meshStandardMaterial
              color="#e2e8f0"
              map={textures.facadePanel ?? undefined}
              roughness={0.58}
              metalness={0.1}
              transparent={dimmed}
              opacity={dimmed ? 0.2 : 0.98}
            />
          </mesh>
          <mesh
            geometry={unitBox}
            position={[-slabWidth / 2 + WALL_THICKNESS + 0.012, 0.115 + 0.06, 0]}
            scale={[0.025, 0.12, slabDepth - 0.16]}
          >
            <meshStandardMaterial color="#334155" roughness={0.45} metalness={0.3} />
          </mesh>
          <mesh
            geometry={unitBox}
            position={[-slabWidth / 2 + WALL_THICKNESS / 2, 0.115 + 1.04 + (CUTAWAY_WALL_HEIGHT - 1.04) / 2, 0]}
            scale={[0.05, CUTAWAY_WALL_HEIGHT - 1.04, slabDepth - 0.2]}
          >
            <meshStandardMaterial
              color="#bae6fd"
              roughness={0.14}
              metalness={0.38}
              transparent
              opacity={dimmed ? 0.08 : 0.34}
              depthWrite={false}
            />
          </mesh>
          {Array.from({ length: mullionCountZ + 1 }).map((_, idx) => {
            const z = -slabDepth / 2 + (slabDepth / mullionCountZ) * idx;
            return (
              <mesh
                key={`lm-${idx}`}
                geometry={unitBox}
                position={[-slabWidth / 2 + WALL_THICKNESS / 2, 0.115 + CUTAWAY_WALL_HEIGHT / 2, z]}
                scale={[WALL_THICKNESS + 0.03, CUTAWAY_WALL_HEIGHT, 0.07]}
              >
                <meshStandardMaterial color="#475569" roughness={0.38} metalness={0.42} />
              </mesh>
            );
          })}
          {/* Far Left Wall Dark Metallic Top Coping */}
          <mesh
            geometry={unitBox}
            position={[-slabWidth / 2 + WALL_THICKNESS / 2, 0.115 + CUTAWAY_WALL_HEIGHT + 0.03, 0]}
            scale={[WALL_THICKNESS + 0.06, 0.06, slabDepth + 0.06]}
          >
            <meshStandardMaterial color="#334155" roughness={0.35} metalness={0.45} />
          </mesh>

          {/* Near Front (+Z) & Right (+X) sleek low glass parapet with dark aluminum rail */}
          <mesh
            geometry={unitBox}
            position={[0, 0.115 + 0.12, slabDepth / 2 - 0.04]}
            scale={[slabWidth, 0.24, 0.035]}
          >
            <meshStandardMaterial
              color="#93c5fd"
              roughness={0.15}
              metalness={0.3}
              transparent
              opacity={dimmed ? 0.1 : 0.32}
              depthWrite={false}
            />
          </mesh>
          <mesh
            geometry={unitBox}
            position={[0, 0.115 + 0.25, slabDepth / 2 - 0.04]}
            scale={[slabWidth + 0.04, 0.035, 0.06]}
          >
            <meshStandardMaterial color="#475569" roughness={0.35} metalness={0.45} />
          </mesh>
          <mesh
            geometry={unitBox}
            position={[slabWidth / 2 - 0.04, 0.115 + 0.12, 0]}
            scale={[0.035, 0.24, slabDepth]}
          >
            <meshStandardMaterial
              color="#93c5fd"
              roughness={0.15}
              metalness={0.3}
              transparent
              opacity={dimmed ? 0.1 : 0.32}
              depthWrite={false}
            />
          </mesh>
          <mesh
            geometry={unitBox}
            position={[slabWidth / 2 - 0.04, 0.115 + 0.25, 0]}
            scale={[0.06, 0.035, slabDepth + 0.04]}
          >
            <meshStandardMaterial color="#475569" roughness={0.35} metalness={0.45} />
          </mesh>
        </group>
      ) : (
        /* Overview / Exploded multi-floor: modern IDC glass curtain-wall tower with anodized mullions */
        <group name="OVERVIEW_CURTAIN_WALL">
          {/* 4 Structural Corner Columns */}
          {[
            [-slabWidth / 2 + 0.18, -slabDepth / 2 + 0.18],
            [slabWidth / 2 - 0.18, -slabDepth / 2 + 0.18],
            [-slabWidth / 2 + 0.18, slabDepth / 2 - 0.18],
            [slabWidth / 2 - 0.18, slabDepth / 2 - 0.18],
          ].map(([cx, cz], i) => (
            <mesh
              key={`col-${i}`}
              geometry={unitBox}
              position={[cx, 0.115 + glassWallHeight / 2, cz]}
              scale={[0.28, glassWallHeight, 0.28]}
              castShadow={!dimmed}
            >
              <meshStandardMaterial
                color="#334155"
                roughness={0.36}
                metalness={0.42}
                transparent={dimmed}
                opacity={dimmed ? 0.22 : 0.96}
              />
            </mesh>
          ))}

          {/* 4 Photorealistic Reflective Glass Curtain Wall Planes */}
          <mesh
            geometry={unitBox}
            position={[0, 0.115 + glassWallHeight / 2, slabDepth / 2 - 0.03]}
            scale={[slabWidth - 0.36, glassWallHeight, 0.03]}
          >
            <meshPhysicalMaterial
              color="#7dd3fc"
              roughness={0.07}
              metalness={0.14}
              reflectivity={0.95}
              clearcoat={1}
              clearcoatRoughness={0.06}
              envMapIntensity={1.85}
              transparent
              opacity={dimmed ? 0.06 : 0.24}
              depthWrite={false}
            />
          </mesh>
          <mesh
            geometry={unitBox}
            position={[0, 0.115 + glassWallHeight / 2, -slabDepth / 2 + 0.03]}
            scale={[slabWidth - 0.36, glassWallHeight, 0.03]}
          >
            <meshPhysicalMaterial
              color="#7dd3fc"
              roughness={0.07}
              metalness={0.14}
              reflectivity={0.95}
              clearcoat={1}
              clearcoatRoughness={0.06}
              envMapIntensity={1.85}
              transparent
              opacity={dimmed ? 0.06 : 0.3}
              depthWrite={false}
            />
          </mesh>
          <mesh
            geometry={unitBox}
            position={[slabWidth / 2 - 0.03, 0.115 + glassWallHeight / 2, 0]}
            scale={[0.03, glassWallHeight, slabDepth - 0.36]}
          >
            <meshPhysicalMaterial
              color="#7dd3fc"
              roughness={0.07}
              metalness={0.14}
              reflectivity={0.95}
              clearcoat={1}
              clearcoatRoughness={0.06}
              envMapIntensity={1.85}
              transparent
              opacity={dimmed ? 0.06 : 0.24}
              depthWrite={false}
            />
          </mesh>
          <mesh
            geometry={unitBox}
            position={[-slabWidth / 2 + 0.03, 0.115 + glassWallHeight / 2, 0]}
            scale={[0.03, glassWallHeight, slabDepth - 0.36]}
          >
            <meshPhysicalMaterial
              color="#7dd3fc"
              roughness={0.07}
              metalness={0.14}
              reflectivity={0.95}
              clearcoat={1}
              clearcoatRoughness={0.06}
              envMapIntensity={1.85}
              transparent
              opacity={dimmed ? 0.06 : 0.3}
              depthWrite={false}
            />
          </mesh>

          {/* Solid Aluminum Spandrel Band at top of each story (gives real architectural massing & crisp floor closure) */}
          {[
            { pos: [0, 0.115 + glassWallHeight - spandrelHeight / 2, slabDepth / 2 - 0.025] as [number, number, number], scl: [slabWidth + 0.04, spandrelHeight, 0.07] as [number, number, number] },
            { pos: [0, 0.115 + glassWallHeight - spandrelHeight / 2, -slabDepth / 2 + 0.025] as [number, number, number], scl: [slabWidth + 0.04, spandrelHeight, 0.07] as [number, number, number] },
            { pos: [slabWidth / 2 - 0.025, 0.115 + glassWallHeight - spandrelHeight / 2, 0] as [number, number, number], scl: [0.07, spandrelHeight, slabDepth + 0.04] as [number, number, number] },
            { pos: [-slabWidth / 2 + 0.025, 0.115 + glassWallHeight - spandrelHeight / 2, 0] as [number, number, number], scl: [0.07, spandrelHeight, slabDepth + 0.04] as [number, number, number] },
          ].map((sp, spIdx) => (
            <mesh key={`spandrel-${spIdx}`} geometry={unitBox} position={sp.pos} scale={sp.scl} castShadow={!dimmed}>
              <meshStandardMaterial color="#334155" roughness={0.38} metalness={0.46} transparent={dimmed} opacity={dimmed ? 0.2 : 0.96} />
            </mesh>
          ))}

          {/* Horizontal Aluminum Sunshade Louver Fin around floor crown */}
          {[
            { pos: [0, 0.115 + glassWallHeight - spandrelHeight, slabDepth / 2 + 0.07] as [number, number, number], scl: [slabWidth + 0.18, 0.045, 0.18] as [number, number, number] },
            { pos: [0, 0.115 + glassWallHeight - spandrelHeight, -slabDepth / 2 - 0.07] as [number, number, number], scl: [slabWidth + 0.18, 0.045, 0.18] as [number, number, number] },
            { pos: [slabWidth / 2 + 0.07, 0.115 + glassWallHeight - spandrelHeight, 0] as [number, number, number], scl: [0.18, 0.045, slabDepth + 0.18] as [number, number, number] },
            { pos: [-slabWidth / 2 - 0.07, 0.115 + glassWallHeight - spandrelHeight, 0] as [number, number, number], scl: [0.18, 0.045, slabDepth + 0.18] as [number, number, number] },
          ].map((fin, fIdx) => (
            <mesh key={`louver-${fIdx}`} geometry={unitBox} position={fin.pos} scale={fin.scl} castShadow={!dimmed}>
              <meshStandardMaterial color="#64748b" roughness={0.32} metalness={0.55} transparent={dimmed} opacity={dimmed ? 0.16 : 0.92} />
            </mesh>
          ))}

          {/* Architectural vertical aluminum mullions on front/back and left/right facades */}
          {Array.from({ length: mullionCountX - 1 }).map((_, idx) => {
            const x = -slabWidth / 2 + (slabWidth / mullionCountX) * (idx + 1);
            return (
              <React.Fragment key={`mx-${idx}`}>
                <mesh
                  geometry={unitBox}
                  position={[x, 0.115 + glassWallHeight / 2, slabDepth / 2 - 0.025]}
                  scale={[0.055, glassWallHeight, 0.06]}
                >
                  <meshStandardMaterial color="#475569" roughness={0.35} metalness={0.48} transparent={dimmed} opacity={dimmed ? 0.14 : 0.78} />
                </mesh>
                <mesh
                  geometry={unitBox}
                  position={[x, 0.115 + glassWallHeight / 2, -slabDepth / 2 + 0.025]}
                  scale={[0.055, glassWallHeight, 0.06]}
                >
                  <meshStandardMaterial color="#475569" roughness={0.35} metalness={0.48} transparent={dimmed} opacity={dimmed ? 0.14 : 0.78} />
                </mesh>
              </React.Fragment>
            );
          })}
          {Array.from({ length: mullionCountZ - 1 }).map((_, idx) => {
            const z = -slabDepth / 2 + (slabDepth / mullionCountZ) * (idx + 1);
            return (
              <React.Fragment key={`mz-${idx}`}>
                <mesh
                  geometry={unitBox}
                  position={[slabWidth / 2 - 0.025, 0.115 + glassWallHeight / 2, z]}
                  scale={[0.06, glassWallHeight, 0.055]}
                >
                  <meshStandardMaterial color="#475569" roughness={0.35} metalness={0.48} transparent={dimmed} opacity={dimmed ? 0.14 : 0.78} />
                </mesh>
                <mesh
                  geometry={unitBox}
                  position={[-slabWidth / 2 + 0.025, 0.115 + glassWallHeight / 2, z]}
                  scale={[0.06, glassWallHeight, 0.055]}
                >
                  <meshStandardMaterial color="#475569" roughness={0.35} metalness={0.48} transparent={dimmed} opacity={dimmed ? 0.14 : 0.78} />
                </mesh>
              </React.Fragment>
            );
          })}
        </group>
      )}

      {/* Left-edge minimalist floor badge */}
      {!isSingleFloor && (
        <Html position={[-slabWidth / 2 - 0.55, 0.25, slabDepth / 2 + 0.15]} center zIndexRange={[10, 0]}>
          <button
            type="button"
            onClick={() => onSelectFloor(floor.id)}
            className={`pointer-events-auto flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-bold shadow-sm transition-all ${
              isActiveFloor
                ? 'border-blue-600 bg-blue-600 text-white'
                : 'border-slate-300 bg-white/95 text-slate-700 hover:border-blue-400 hover:text-blue-600'
            }`}
          >
            <span>{floor.label}</span>
            {floor.alerting && <span className="h-2 w-2 rounded-full bg-rose-500" />}
          </button>
        </Html>
      )}

      {/* Room bays inside this floor slab */}
      {floor.rooms.map((room) => {
        const accent = resolveRoomAccent(room, lens);
        const isSelectedRoom = selectedRoomId === room.id;
        const isHoveredRoom = hoveredRoomId === room.id;
        const useInstanced = room.rackNodes.length > INSTANCED_RACK_THRESHOLD;
        const showRackLabels =
          isCutawayStyle && !dimmed && room.rackNodes.length > 0 && room.rackNodes.length <= 16;
        const showRoomTag =
          !dimmed &&
          (isCutawayStyle || isHoveredRoom || isSelectedRoom || isActiveFloor);

        // Compute subtle aisle contrast strip positions between rows
        const rowZCenters = Array.from(
          new Set(room.rackNodes.map((rn) => Number(rn.z.toFixed(2)))),
        ).sort((a, b) => a - b);

        return (
          <group
            key={room.id}
            name={`ROOM_${room.name}`}
            position={[room.x, 0.12, room.z]}
            onPointerOver={(e) => {
              e.stopPropagation();
              onHoverRoom(room.id);
            }}
            onPointerOut={(e) => {
              e.stopPropagation();
              onHoverRoom(null);
            }}
            onClick={(e) => {
              e.stopPropagation();
              onSelectRoom(room, floor.id);
            }}
            onDoubleClick={(e) => {
              e.stopPropagation();
              onDoubleClickRoom(room);
            }}
          >
            {/* Clean room raised floorplate */}
            <mesh
              geometry={unitBox}
              position={[0, 0.025, 0]}
              scale={[room.width, 0.05, room.depth]}
              receiveShadow
            >
              <meshStandardMaterial
                color={isSelectedRoom ? '#dbeafe' : accent.pad}
                map={textures.raisedFloor ?? undefined}
                roughness={0.58}
                metalness={0.08}
                transparent={dimmed}
                opacity={dimmed ? 0.25 : 0.98}
              />
            </mesh>

            {/* Cold-aisle containment glass canopy & subtle floor bands between rack rows */}
            {rowZCenters.length > 1 &&
              rowZCenters.slice(0, -1).map((zA, idx) => {
                const midZ = (zA + rowZCenters[idx + 1]) / 2;
                const aisleDepth = Math.max(0.28, Math.min(0.65, (rowZCenters[idx + 1] - zA) * 0.42));
                const aisleW = Math.max(0.5, room.width - 0.5);
                return (
                  <group key={`aisle-${idx}`}>
                    <mesh
                      geometry={unitBox}
                      position={[0, 0.052, midZ]}
                      scale={[aisleW, 0.008, aisleDepth]}
                      receiveShadow
                    >
                      <meshStandardMaterial
                        color={lens === 'standard' ? '#dbeafe' : accent.aisle}
                        roughness={0.68}
                        metalness={0.08}
                        transparent={dimmed}
                        opacity={dimmed ? 0.2 : 0.9}
                      />
                    </mesh>
                    {!dimmed && (
                      <mesh
                        geometry={unitBox}
                        position={[0, RACK_HEIGHT_M + 0.05, midZ]}
                        scale={[aisleW * 0.88, 0.02, aisleDepth]}
                      >
                        <meshPhysicalMaterial
                          color="#bae6fd"
                          roughness={0.12}
                          metalness={0.15}
                          clearcoat={0.8}
                          transparent
                          opacity={0.28}
                          depthWrite={false}
                        />
                      </mesh>
                    )}
                  </group>
                );
              })}

            {/* Crisp low room perimeter frame (never obstructs racks) */}
            <mesh
              geometry={unitBox}
              position={[0, 0.06, room.depth / 2 - 0.025]}
              scale={[room.width, 0.06, 0.05]}
            >
              <meshStandardMaterial
                color={isSelectedRoom || isHoveredRoom ? '#2563eb' : accent.border}
                roughness={0.4}
                transparent={dimmed}
                opacity={dimmed ? 0.25 : 1}
              />
            </mesh>
            <mesh
              geometry={unitBox}
              position={[0, 0.06, -room.depth / 2 + 0.025]}
              scale={[room.width, 0.06, 0.05]}
            >
              <meshStandardMaterial
                color={isSelectedRoom || isHoveredRoom ? '#2563eb' : accent.border}
                roughness={0.4}
                transparent={dimmed}
                opacity={dimmed ? 0.25 : 0.75}
              />
            </mesh>
            <mesh
              geometry={unitBox}
              position={[-room.width / 2 + 0.025, 0.06, 0]}
              scale={[0.05, 0.06, room.depth]}
            >
              <meshStandardMaterial
                color={isSelectedRoom || isHoveredRoom ? '#2563eb' : accent.border}
                roughness={0.4}
                transparent={dimmed}
                opacity={dimmed ? 0.25 : 0.75}
              />
            </mesh>
            <mesh
              geometry={unitBox}
              position={[room.width / 2 - 0.025, 0.06, 0]}
              scale={[0.05, 0.06, room.depth]}
            >
              <meshStandardMaterial
                color={isSelectedRoom || isHoveredRoom ? '#2563eb' : accent.border}
                roughness={0.4}
                transparent={dimmed}
                opacity={dimmed ? 0.25 : 0.75}
              />
            </mesh>

            {/* Racks inside the room (deterministic coordinates from buildingModel) */}
            {useInstanced ? (
              <InstancedRoomRacks
                racks={room.rackNodes}
                lens={lens}
                dimmed={dimmed}
                unitBox={unitBox}
              />
            ) : (
              room.rackNodes.map((rk) => {
                const visual = resolveRackVisualColor(rk, lens);
                const frontOffset = rk.depth / 2 + 0.008;
                return (
                  <group
                    key={rk.id}
                    name={`RACK_${rk.name}`}
                    position={[rk.x, 0.05, rk.z]}
                    rotation={[0, rk.rotationY, 0]}
                  >
                    {/* Cabinet body */}
                    <mesh
                      geometry={unitBox}
                      position={[0, RACK_HEIGHT_M / 2, 0]}
                      scale={[rk.width, RACK_HEIGHT_M, rk.depth]}
                      castShadow={!dimmed}
                      receiveShadow
                    >
                      <meshStandardMaterial
                        color={visual.body}
                        roughness={0.38}
                        metalness={0.32}
                        transparent={dimmed}
                        opacity={dimmed ? 0.24 : 0.98}
                      />
                    </mesh>
                    {/* Front perforated door bezel accent */}
                    <mesh
                      geometry={unitBox}
                      position={[0, RACK_HEIGHT_M / 2, frontOffset]}
                      scale={[rk.width * 0.88, RACK_HEIGHT_M * 0.92, 0.016]}
                    >
                      <meshStandardMaterial
                        color={lens === 'standard' ? '#e2e8f0' : visual.bezel}
                        map={textures.rackDoor ?? undefined}
                        roughness={0.42}
                        metalness={0.35}
                        transparent={dimmed}
                        opacity={dimmed ? 0.2 : 0.98}
                      />
                    </mesh>
                    {/* Top status indicator bar */}
                    <mesh
                      geometry={unitBox}
                      position={[0, RACK_HEIGHT_M + 0.025, 0]}
                      scale={[rk.width * 0.92, 0.045, rk.depth * 0.92]}
                    >
                      <meshStandardMaterial
                        color={visual.cap}
                        emissive={rk.healthStatus === 'critical' || rk.healthStatus === 'warning' ? visual.cap : '#000000'}
                        emissiveIntensity={rk.healthStatus === 'critical' ? 0.55 : rk.healthStatus === 'warning' ? 0.35 : 0}
                        roughness={0.28}
                        metalness={0.25}
                        transparent={dimmed}
                        opacity={dimmed ? 0.2 : 1}
                      />
                    </mesh>

                    {/* Clean rack name label in cutaway/focused floor */}
                    {showRackLabels && (
                      <Html
                        position={[0, RACK_HEIGHT_M + 0.22, 0]}
                        center
                        zIndexRange={[8, 0]}
                      >
                        <div className="pointer-events-none select-none whitespace-nowrap rounded border border-slate-300/90 bg-white/92 px-1.5 py-[1px] text-[9px] font-semibold tracking-tight text-slate-700 shadow-sm">
                          {rk.name}
                        </div>
                      </Html>
                    )}
                  </group>
                );
              })
            )}

            {/* BLD-009: Always-clear camera-facing room summary tag */}
            {showRoomTag && (
              <Html
                position={[0, RACK_HEIGHT_M + 0.95, -room.depth / 2 + 0.25]}
                center
                zIndexRange={[14, 0]}
              >
                <div
                  className={`pointer-events-none select-none whitespace-nowrap rounded-lg border px-2.5 py-1 text-left shadow-md backdrop-blur transition-colors ${
                    isSelectedRoom
                      ? 'border-blue-500 bg-white/98 ring-2 ring-blue-500/20'
                      : 'border-slate-200/95 bg-white/94'
                  }`}
                >
                  <div className="flex items-center gap-1.5 text-[11px] font-bold text-slate-900">
                    <span>{room.name}</span>
                    {(lens === 'alert' || room.alerting) && (
                      <span
                        className="inline-flex items-center gap-0.5 rounded px-1 py-[1px] text-[9px] font-semibold"
                        style={{
                          background: HEALTH_STYLE[room.healthStatus].pad,
                          color: HEALTH_STYLE[room.healthStatus].color,
                        }}
                      >
                        <HealthBadgeIcon status={room.healthStatus} size={9} />
                        {zh
                          ? HEALTH_STYLE[room.healthStatus].labelZh
                          : HEALTH_STYLE[room.healthStatus].labelEn}
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 text-[10px] font-mono text-slate-600">
                    {room.rackCount}
                    {zh ? '柜' : 'R'} · {room.deviceCount}
                    {zh ? '设备' : 'dev'} · {room.usedU}/{room.totalU}U ·{' '}
                    {formatPowerLabel(room.measuredPowerW, room.ratedPowerW, zh)}
                  </div>
                </div>
              </Html>
            )}
          </group>
        );
      })}
    </group>
  );
};

const Building2DCrossSection: React.FC<{
  model: BuildingTwinModel;
  activeFloorId: string | null;
  selectedRoomId: string | null;
  zh: boolean;
  onSelectFloor: (floorId: string | null) => void;
  onSelectRoom: (room: BuildingRoomTwinNode, floorId: string) => void;
  onFocusFloor3D: (floorId: string, room?: BuildingRoomTwinNode) => void;
  onDrillToRoomOverview: (locationId: string) => void;
  onDrillToRoom2D: (locationId: string) => void;
  onDrillToRoom3D: (locationId: string) => void;
}> = ({
  model,
  activeFloorId,
  selectedRoomId,
  zh,
  onSelectFloor,
  onSelectRoom,
  onFocusFloor3D,
  onDrillToRoomOverview,
  onDrillToRoom2D,
  onDrillToRoom3D,
}) => {
  const topDownFloors = useMemo(() => [...model.floors].reverse(), [model.floors]);

  return (
    <div className="flex-1 overflow-auto p-4">
      <div className="mx-auto max-w-5xl space-y-2.5">
        {model.layoutSource === 'schematic' && (
          <div className="flex items-center gap-1.5 text-[11px] text-slate-500">
            <Info size={12} />
            <span>
              {zh
                ? '示意布局：按 CMDB 空间层级与机柜归属自动生成，非实测建筑图纸。'
                : 'Schematic layout auto-generated from CMDB topology (not surveyed CAD/BIM).'}
            </span>
          </div>
        )}
        {topDownFloors.map((floor) => {
          const isFocused = activeFloorId === floor.id;
          return (
            <div
              key={floor.id}
              onClick={() => onSelectFloor(isFocused ? null : floor.id)}
              className={`grid cursor-pointer grid-cols-[104px_minmax(0,1fr)] overflow-hidden rounded-xl border transition-all ${
                isFocused
                  ? 'border-blue-500 ring-2 ring-blue-500/20 shadow-sm'
                  : 'border-slate-200 dark:border-slate-800 hover:border-blue-400/60'
              }`}
              style={{ background: 'var(--card-bg)' }}
            >
              <div
                className={`flex flex-col items-center justify-center border-r px-2 py-3 text-center ${
                  isFocused
                    ? 'bg-blue-600 text-white'
                    : 'bg-slate-50 text-slate-700 dark:bg-slate-900/70 dark:text-slate-200'
                }`}
                style={{ borderColor: 'var(--card-border)' }}
              >
                <div className="flex items-center gap-1 text-sm font-bold">
                  <span>{floor.label}</span>
                  {floor.alerting && <span className="h-2 w-2 rounded-full bg-rose-500" />}
                </div>
                <div className={`mt-0.5 text-[10px] font-mono ${isFocused ? 'text-blue-100' : 'text-slate-400'}`}>
                  {floor.rackCount}
                  {zh ? '柜' : 'R'} ·{' '}
                  {floor.uUtilizationPct !== null ? `${floor.uUtilizationPct.toFixed(1)}%` : 'N/A'}
                </div>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onFocusFloor3D(floor.id);
                  }}
                  className={`mt-1.5 rounded px-1.5 py-0.5 text-[9px] font-semibold transition-colors ${
                    isFocused
                      ? 'bg-white/20 text-white hover:bg-white/30'
                      : 'bg-blue-500/10 text-blue-600 hover:bg-blue-500/20 dark:text-blue-300'
                  }`}
                >
                  {zh ? '3D 定位' : '3D Focus'}
                </button>
              </div>

              <div className="flex flex-wrap items-stretch gap-2.5 p-3">
                {floor.rooms.map((room) => {
                  const isSelected = selectedRoomId === room.id;
                  const utilPct = room.uUtilizationPct ?? 0;
                  return (
                    <div
                      key={room.id}
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectRoom(room, floor.id);
                      }}
                      className={`flex min-w-[220px] flex-1 flex-col justify-between rounded-lg border p-2.5 transition-all hover:border-blue-400/80 hover:shadow-sm ${
                        isSelected
                          ? 'border-blue-500 bg-blue-50/50 ring-2 ring-blue-500/20 dark:bg-blue-950/30'
                          : room.alerting
                            ? 'border-rose-300 bg-rose-50/40 dark:border-rose-500/40 dark:bg-rose-950/20'
                            : 'border-slate-200/90 bg-slate-50/60 dark:border-slate-800 dark:bg-slate-900/40'
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span className="truncate text-xs font-bold text-slate-800 dark:text-slate-100">
                              {room.name}
                            </span>
                            <span className="shrink-0 rounded bg-blue-500/10 px-1.5 py-0.5 text-[9px] font-semibold text-blue-700 dark:text-blue-300">
                              {room.typeLabel}
                            </span>
                          </div>
                          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px] font-mono text-slate-500">
                            <span>
                              {room.rackCount}
                              {zh ? '柜' : 'R'}
                            </span>
                            <span>·</span>
                            <span>
                              {room.deviceCount}
                              {zh ? '设备' : 'dev'}
                            </span>
                            <span>·</span>
                            <span>
                              {room.usedU}/{room.totalU}U
                            </span>
                            <span>·</span>
                            <span>{formatPowerLabel(room.measuredPowerW, room.ratedPowerW, zh)}</span>
                          </div>
                        </div>
                        <span
                          className="inline-flex shrink-0 items-center gap-1 rounded-full px-1.5 py-0.5 text-[9px] font-semibold"
                          style={{
                            background: HEALTH_STYLE[room.healthStatus].pad,
                            color: HEALTH_STYLE[room.healthStatus].color,
                          }}
                        >
                          <HealthBadgeIcon status={room.healthStatus} size={9} />
                          {zh
                            ? HEALTH_STYLE[room.healthStatus].labelZh
                            : HEALTH_STYLE[room.healthStatus].labelEn}
                        </span>
                      </div>

                      <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                        <div
                          className={`h-full rounded-full ${
                            room.uUtilizationPct === null
                              ? 'bg-slate-400'
                              : utilPct >= 85
                                ? 'bg-rose-500'
                                : utilPct >= 65
                                  ? 'bg-amber-500'
                                  : 'bg-blue-600'
                          }`}
                          style={{ width: `${utilPct}%` }}
                        />
                      </div>

                      <div className="mt-2.5 flex flex-wrap items-center justify-end gap-1.5">
                        {floor.locationId && room.locationId === floor.locationId && room.rackCount === 0 ? (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onFocusFloor3D(floor.id, room);
                            }}
                            className="rounded bg-blue-600 px-2 py-0.5 text-[10px] font-semibold text-white hover:bg-blue-700"
                          >
                            {zh ? '3D 楼层定位' : '3D Floor'}
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onFocusFloor3D(floor.id, room);
                              }}
                              className="rounded border px-2 py-0.5 text-[10px] font-medium hover:border-blue-500/50 hover:text-blue-600"
                              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                            >
                              {zh ? '3D 定位' : '3D Locate'}
                            </button>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onDrillToRoomOverview(room.locationId);
                              }}
                              className="rounded border px-2 py-0.5 text-[10px] font-medium hover:border-blue-500/50 hover:text-blue-600"
                              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                            >
                              {zh ? '立面' : 'Elev'}
                            </button>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onDrillToRoom2D(room.locationId);
                              }}
                              className="rounded border px-2 py-0.5 text-[10px] font-medium hover:border-blue-500/50 hover:text-blue-600"
                              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                            >
                              {zh ? '机房 2D' : 'Room 2D'}
                            </button>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onDrillToRoom3D(room.locationId);
                              }}
                              className="rounded bg-blue-600 px-2 py-0.5 text-[10px] font-semibold text-white hover:bg-blue-700"
                            >
                              {zh ? '机房 3D' : 'Room 3D'}
                            </button>
                          </>
                        )}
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

const BuildingColorLegend: React.FC<{
  lens: BuildingColorLens;
  layoutSource: BuildingTwinModel['layoutSource'];
  zh: boolean;
}> = ({ lens, layoutSource, zh }) => {
  const items = useMemo(() => {
    if (lens === 'alert') {
      return (['critical', 'warning', 'normal', 'maintenance', 'unknown'] as const).map((st) => ({
        key: st,
        color: HEALTH_STYLE[st].color,
        label: zh ? HEALTH_STYLE[st].labelZh : HEALTH_STYLE[st].labelEn,
        status: st,
      }));
    }
    if (lens === 'capacity') {
      return [
        { key: 'high', color: '#e11d48', label: '≥85%' },
        { key: 'mid', color: '#f59e0b', label: '65-84%' },
        { key: 'low', color: '#2563eb', label: '<65%' },
        { key: 'na', color: '#94a3b8', label: zh ? '暂无数据' : 'N/A' },
      ];
    }
    if (lens === 'power') {
      return [
        { key: 'p-high', color: '#e11d48', label: zh ? '高负载(实测)' : 'High (Meas)' },
        { key: 'p-mid', color: '#f97316', label: zh ? '中负载(实测)' : 'Mid (Meas)' },
        { key: 'p-low', color: '#0ea5e9', label: zh ? '低负载(实测)' : 'Low (Meas)' },
        { key: 'p-rated', color: '#475569', label: zh ? '仅额定功率' : 'Rated only' },
        { key: 'p-na', color: '#94a3b8', label: zh ? '暂无数据' : 'N/A' },
      ];
    }
    return [
      { key: 'std', color: '#475569', label: zh ? '标准机柜(中性)' : 'Standard rack' },
      { key: 'warn', color: '#d97706', label: zh ? '告警提示' : 'Warning' },
      { key: 'crit', color: '#e11d48', label: zh ? '严重告警' : 'Critical' },
    ];
  }, [lens, zh]);

  return (
    <div className="pointer-events-auto absolute bottom-3 left-3 z-20 flex flex-wrap items-center gap-2 rounded-lg border border-slate-200/90 bg-white/92 px-2.5 py-1.5 text-[10px] text-slate-600 shadow-sm backdrop-blur">
      {layoutSource === 'schematic' && (
        <span
          title={
            zh
              ? '当前布局由 CMDB 空间拓扑与机柜归属自动生成，非实测建筑图纸'
              : 'Auto-generated schematic layout from CMDB topology'
          }
          className="inline-flex items-center gap-1 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700"
        >
          <Info size={10} className="text-slate-500" />
          {zh ? '示意布局' : 'Schematic'}
        </span>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {items.map((item) => (
          <span key={item.key} className="inline-flex items-center gap-1 whitespace-nowrap">
            {'status' in item && item.status ? (
              <HealthBadgeIcon status={item.status} size={10} />
            ) : (
              <span
                className="inline-block h-2 w-2 rounded-sm"
                style={{ backgroundColor: item.color }}
              />
            )}
            <span>{item.label}</span>
          </span>
        ))}
      </div>
    </div>
  );
};

export const BuildingDigitalTwinView: React.FC<BuildingDigitalTwinViewProps> = ({
  locations,
  racks,
  selectedSiteId,
  selectedLocationId,
  siteNameById,
  zh = true,
  onSelectLocation,
  onDrillToRoomOverview,
  onDrillToRoom2D,
  onDrillToRoom3D,
  onNewRoom,
}) => {
  const scopes = useMemo(
    () =>
      listBuildingScopes({
        locations,
        racks,
        selectedSiteId,
        siteNameById,
        zh,
      }),
    [locations, racks, selectedSiteId, siteNameById, zh],
  );

  const [manualScopeId, setManualScopeId] = useState<string>('');

  const activeScope = useMemo(() => {
    if (selectedLocationId) {
      const loc = locations.find((l) => l.id === selectedLocationId);
      if (loc) {
        const directBldg = scopes.find(
          (s) => s.buildingId === loc.id || s.buildingId === loc.parent_id,
        );
        if (directBldg) return directBldg;
        // Walk up parent chain to find enclosing building if any
        let parentId = loc.parent_id;
        let guard = 0;
        while (parentId && guard < 8) {
          guard++;
          const hit = scopes.find((s) => s.buildingId === parentId);
          if (hit) return hit;
          const parentLoc = locations.find((l) => l.id === parentId);
          parentId = parentLoc?.parent_id ?? null;
        }
        const siteMatch = scopes.find((s) => s.siteId === loc.site_id);
        if (siteMatch) return siteMatch;
      }
    }
    if (manualScopeId) {
      const hit = scopes.find((s) => s.id === manualScopeId);
      if (hit) return hit;
    }
    return scopes[0] || null;
  }, [scopes, manualScopeId, selectedLocationId, locations]);

  const model = useMemo(
    () =>
      buildBuildingTwinModel({
        locations,
        racks,
        selectedSiteId: activeScope?.siteId ?? selectedSiteId,
        selectedLocationId: activeScope?.buildingId ?? selectedLocationId,
        siteNameById,
        zh,
      }),
    [locations, racks, activeScope, selectedSiteId, selectedLocationId, siteNameById, zh],
  );

  const webglSupported = useMemo(() => isWebGLAvailable(), []);
  const [subView, setSubView] = useState<'3d' | '2d'>(webglSupported ? '3d' : '2d');
  const [cameraView, setCameraView] = useState<BuildingViewMode>(() =>
    resolveDefaultBuildingViewMode(model.floors.length),
  );
  const [lens, setLens] = useState<BuildingColorLens>('standard');
  const [activeFloorId, setActiveFloorId] = useState<string | null>(null);
  const [selectedRoomId, setSelectedRoomId] = useState<string | null>(null);
  const [hoveredRoomId, setHoveredRoomId] = useState<string | null>(null);
  const [focusNonce, setFocusNonce] = useState(0);
  const [exportingGlb, setExportingGlb] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [containerSize, setContainerSize] = useState<{ width: number; height: number }>({
    width: 0,
    height: 0,
  });

  const rootContainerRef = useRef<HTMLDivElement>(null);
  const canvasHostRef = useRef<HTMLDivElement>(null);
  const controlsRef = useRef<any>(null);
  const buildingGroupRef = useRef<THREE.Group>(null);
  const lastSyncedLocIdRef = useRef<string | undefined>(selectedLocationId);
  const prevScopeKeyRef = useRef<string>(`${activeScope?.id ?? ''}:${model.floors.length}`);

  // BLD-012: Shared reusable unit BoxGeometry & procedural architectural textures disposed cleanly on unmount
  const unitBox = useMemo(() => new THREE.BoxGeometry(1, 1, 1), []);
  const proceduralTextures = useMemo(() => createBuildingProceduralTextures(), []);
  useEffect(() => {
    return () => {
      unitBox.dispose();
      proceduralTextures.raisedFloor?.dispose();
      proceduralTextures.rackDoor?.dispose();
      proceduralTextures.facadePanel?.dispose();
      proceduralTextures.groundPlaza?.dispose();
      proceduralTextures.grass?.dispose();
      proceduralTextures.asphalt?.dispose();
    };
  }, [unitBox, proceduralTextures]);

  // BLD-006: Default view mode adapts when building scope or floor count changes
  useEffect(() => {
    const scopeKey = `${activeScope?.id ?? ''}:${model.floors.length}`;
    if (prevScopeKeyRef.current !== scopeKey) {
      prevScopeKeyRef.current = scopeKey;
      setCameraView(resolveDefaultBuildingViewMode(model.floors.length));
      setFocusNonce((n) => n + 1);
    } else if (cameraView === 'exploded' && !canExplodeBuilding(model.floors.length)) {
      setCameraView(resolveDefaultBuildingViewMode(model.floors.length));
    }
  }, [activeScope?.id, model.floors.length, cameraView]);

  // BLD-010: Sync incoming selectedLocationId from left resource tree -> 3D/2D without loops
  useEffect(() => {
    if (selectedLocationId === lastSyncedLocIdRef.current) return;
    lastSyncedLocIdRef.current = selectedLocationId;
    if (!selectedLocationId) {
      setSelectedRoomId(null);
      setActiveFloorId(null);
      return;
    }
    for (const floor of model.floors) {
      if (floor.locationId === selectedLocationId) {
        setActiveFloorId(floor.id);
        setSelectedRoomId(null);
        setFocusNonce((n) => n + 1);
        return;
      }
      const matchedRoom = floor.rooms.find((r) => r.locationId === selectedLocationId);
      if (matchedRoom) {
        setActiveFloorId(floor.id);
        setSelectedRoomId(matchedRoom.id);
        setFocusNonce((n) => n + 1);
        return;
      }
    }
  }, [selectedLocationId, model.floors]);

  // Resolve current selectedRoom object from model so it stays fresh across data reloads
  const selectedRoom = useMemo(() => {
    if (!selectedRoomId) return null;
    for (const fl of model.floors) {
      const hit = fl.rooms.find((r) => r.id === selectedRoomId);
      if (hit) return hit;
    }
    return null;
  }, [model.floors, selectedRoomId]);

  const emitLocationSync = useCallback(
    (locId: string | null) => {
      if (!onSelectLocation || !locId) return;
      if (locId === selectedLocationId) return;
      lastSyncedLocIdRef.current = locId;
      onSelectLocation(locId);
    },
    [onSelectLocation, selectedLocationId],
  );

  const handleSelectFloor = useCallback(
    (floorId: string | null) => {
      setActiveFloorId(floorId);
      setSelectedRoomId(null);
      setFocusNonce((n) => n + 1);
      if (floorId) {
        const floor = model.floors.find((f) => f.id === floorId);
        if (floor?.locationId) {
          emitLocationSync(floor.locationId);
        }
      } else if (model.buildingId) {
        emitLocationSync(model.buildingId);
      }
    },
    [model.floors, model.buildingId, emitLocationSync],
  );

  const handleSelectRoom = useCallback(
    (room: BuildingRoomTwinNode, floorId: string) => {
      setActiveFloorId(floorId);
      setSelectedRoomId(room.id);
      emitLocationSync(room.locationId);
    },
    [emitLocationSync],
  );

  // BLD-002/003: ResizeObserver for responsive canvas framing
  useEffect(() => {
    const el = canvasHostRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (!rect) return;
      const w = Math.round(rect.width);
      const h = Math.round(rect.height);
      setContainerSize((prev) => (prev.width === w && prev.height === h ? prev : { width: w, height: h }));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [subView]);

  // BLD-003: Fullscreen toggle (native Fullscreen API + safe CSS fallback)
  useEffect(() => {
    const onFsChange = () => {
      const active = document.fullscreenElement === rootContainerRef.current;
      if (!active && isFullscreen) {
        setIsFullscreen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isFullscreen) {
        setIsFullscreen(false);
      }
    };
    document.addEventListener('fullscreenchange', onFsChange);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('fullscreenchange', onFsChange);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [isFullscreen]);

  const toggleFullscreen = useCallback(() => {
    const el = rootContainerRef.current;
    if (!isFullscreen) {
      setIsFullscreen(true);
      if (el && typeof el.requestFullscreen === 'function') {
        el.requestFullscreen().catch(() => {
          // CSS fixed inset fallback remains active
        });
      }
    } else {
      setIsFullscreen(false);
      if (document.fullscreenElement === el && typeof document.exitFullscreen === 'function') {
        document.exitFullscreen().catch(() => {});
      }
    }
    setFocusNonce((n) => n + 1);
  }, [isFullscreen]);

  const handleExportBuildingGlb = () => {
    const target = buildingGroupRef.current;
    if (!target || exportingGlb) return;
    setExportingGlb(true);
    try {
      const exporter = new GLTFExporter();
      exporter.parse(
        target,
        (result) => {
          const blob =
            result instanceof ArrayBuffer
              ? new Blob([result], { type: 'model/gltf-binary' })
              : new Blob([JSON.stringify(result)], { type: 'application/json' });
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          const safeName = (model.title || 'building').replace(/[\\/:*?"<>|\s]+/g, '_');
          a.href = url;
          a.download = `${safeName}_3d_twin.glb`;
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
          URL.revokeObjectURL(url);
          setExportingGlb(false);
        },
        () => {
          setExportingGlb(false);
        },
        { binary: true },
      );
    } catch {
      setExportingGlb(false);
    }
  };

  const elevatorFloors = useMemo(() => [...model.floors].reverse(), [model.floors]);
  const explodeAllowed = canExplodeBuilding(model.floors.length);
  const activeFloorIndex = useMemo(
    () =>
      activeFloorId
        ? model.floors.find((f) => f.id === activeFloorId)?.levelIndex ?? null
        : null,
    [activeFloorId, model.floors],
  );
  const isSingleFloor = model.floors.length <= 1;
  const hideExteriorShell =
    cameraView === 'cutaway' || cameraView === 'top' || Boolean(activeFloorId);

  // In cutaway/top mode with an active floor, unmount upper floors completely so they never intercept raycasting
  const visibleFloors = useMemo(() => {
    if (activeFloorIndex !== null && (cameraView === 'cutaway' || cameraView === 'top')) {
      return model.floors.filter((f) => f.levelIndex <= activeFloorIndex);
    }
    return model.floors;
  }, [model.floors, activeFloorIndex, cameraView]);

  if (model.floors.length === 0) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 py-16 text-center">
        <Building2 size={36} className="text-slate-400" />
        <div className="text-sm font-semibold" style={{ color: 'var(--heading-text)' }}>
          {zh ? '当前范围暂未建立楼栋 / 楼层 / 机房空间' : 'No building or floor spaces yet'}
        </div>
        <p className="max-w-md text-xs" style={{ color: 'var(--muted-text)' }}>
          {zh
            ? '新建楼栋、楼层和机房后，系统将自动生成建筑白模 3D 分层孪生与 2D 剖面视图，无需手工画图。'
            : 'Create buildings, floors, and rooms to auto-generate the 3D architectural twin and 2D cross-section.'}
        </p>
        {onNewRoom && (
          <button
            type="button"
            onClick={onNewRoom}
            className="rounded-lg bg-blue-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
          >
            {zh ? '+ 新增空间 / 楼栋' : '+ New Space'}
          </button>
        )}
      </div>
    );
  }

  return (
    <div
      ref={rootContainerRef}
      className={`relative flex flex-1 flex-col overflow-hidden border ${
        isFullscreen ? 'fixed inset-0 z-50 rounded-none' : 'min-h-[520px] rounded-xl'
      }`}
      style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}
    >
      {/* Clean single-row minimalist header */}
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-b px-3.5 py-2 shrink-0"
        style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}
      >
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="inline-flex overflow-hidden rounded-lg border" style={{ borderColor: 'var(--card-border)' }}>
            <button
              type="button"
              onClick={() => setSubView('3d')}
              disabled={!webglSupported}
              className={`inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-semibold transition-colors disabled:opacity-40 ${
                subView === '3d' ? 'bg-blue-600 text-white' : 'hover:bg-slate-500/10'
              }`}
              style={subView !== '3d' ? { color: 'var(--body-text)' } : undefined}
            >
              <Box size={12} />
              {zh ? '3D 建筑' : '3D Building'}
            </button>
            <button
              type="button"
              onClick={() => setSubView('2d')}
              className={`inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                subView === '2d' ? 'bg-blue-600 text-white' : 'hover:bg-slate-500/10'
              }`}
              style={subView !== '2d' ? { color: 'var(--body-text)' } : undefined}
            >
              <Layers size={12} />
              {zh ? '2D 剖面' : '2D Section'}
            </button>
          </div>

          <div className="flex items-center gap-2 truncate">
            {scopes.length > 1 ? (
              <select
                aria-label={zh ? '切换楼栋或站点' : 'Switch building or site'}
                value={activeScope?.id || ''}
                onChange={(e) => {
                  setManualScopeId(e.target.value);
                  setActiveFloorId(null);
                  setSelectedRoomId(null);
                  setFocusNonce((n) => n + 1);
                }}
                className="rounded-md border px-2 py-0.5 text-xs font-bold outline-none focus:border-blue-500"
                style={{
                  borderColor: 'var(--card-border)',
                  background: 'var(--input-bg)',
                  color: 'var(--heading-text)',
                }}
              >
                {scopes.map((sc) => (
                  <option key={sc.id} value={sc.id}>
                    {sc.label} ({sc.rackCount}
                    {zh ? '柜' : 'R'})
                  </option>
                ))}
              </select>
            ) : (
              <span className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}>
                {model.title}
              </span>
            )}
            <span className="text-[11px] font-mono" style={{ color: 'var(--muted-text)' }}>
              {model.floors.length}
              {zh ? '层' : 'F'} · {model.totalRacks}
              {zh ? '柜' : 'R'} · {formatUtilLabel(model.uUtilizationPct, zh)}
            </span>
            {model.alertRoomCount > 0 && (
              <span className="rounded-full bg-rose-500/15 px-2 py-0.5 text-[10px] font-semibold text-rose-600">
                {model.alertRoomCount} {zh ? '处告警' : 'alerts'}
              </span>
            )}
          </div>
        </div>

        {/* 3D Space Modes + 4 Business Layers + GLB + Reset + Fullscreen */}
        <div className="flex flex-wrap items-center gap-2">
          {subView === '3d' && (
            <>
              <div className="inline-flex overflow-hidden rounded-lg border" style={{ borderColor: 'var(--card-border)' }}>
                {(
                  [
                    ['overview', zh ? '整体' : 'Overview'],
                    ['cutaway', zh ? '剖切' : 'Cutaway'],
                    ['exploded', zh ? '分层展开' : 'Explode'],
                    ['top', zh ? '顶视' : 'Top'],
                  ] as const
                ).map(([key, label]) => {
                  const isDisabled = key === 'exploded' && !explodeAllowed;
                  return (
                    <button
                      key={key}
                      type="button"
                      disabled={isDisabled}
                      title={
                        isDisabled
                          ? zh
                            ? '单层楼栋无需分层展开'
                            : 'Single-floor building does not need exploded view'
                          : undefined
                      }
                      onClick={() => {
                        if (isDisabled) return;
                        setCameraView(key);
                        setFocusNonce((n) => n + 1);
                      }}
                      className={`px-2 py-1 text-[11px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                        cameraView === key
                          ? 'bg-slate-800 text-white dark:bg-blue-600'
                          : 'hover:bg-slate-500/10'
                      }`}
                      style={cameraView !== key ? { color: 'var(--body-text)' } : undefined}
                    >
                      {label}
                    </button>
                  );
                })}
              </div>

              <div className="inline-flex overflow-hidden rounded-lg border" style={{ borderColor: 'var(--card-border)' }}>
                {(
                  [
                    ['standard', zh ? '标准' : 'Standard'],
                    ['capacity', zh ? '容量' : 'Capacity'],
                    ['power', zh ? '功耗' : 'Power'],
                    ['alert', zh ? '告警' : 'Alert'],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setLens(key)}
                    className={`px-2 py-1 text-[11px] font-medium transition-colors ${
                      lens === key ? 'bg-blue-600 text-white' : 'hover:bg-slate-500/10'
                    }`}
                    style={lens !== key ? { color: 'var(--body-text)' } : undefined}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <button
                type="button"
                title={zh ? '导出当前可见楼栋 3D 模型 (.glb)' : 'Export Visible Building 3D (.glb)'}
                onClick={handleExportBuildingGlb}
                disabled={exportingGlb}
                className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600 disabled:opacity-50"
                style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              >
                <Download size={11} />
                <span>{exportingGlb ? (zh ? '导出中' : 'Exporting') : 'GLB'}</span>
              </button>

              <button
                type="button"
                title={zh ? '复位视角与楼层' : 'Reset view'}
                onClick={() => {
                  setActiveFloorId(null);
                  setSelectedRoomId(null);
                  setCameraView(resolveDefaultBuildingViewMode(model.floors.length));
                  setFocusNonce((n) => n + 1);
                }}
                className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600"
                style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              >
                <RotateCcw size={11} />
              </button>
            </>
          )}

          <button
            type="button"
            title={isFullscreen ? (zh ? '退出全屏' : 'Exit fullscreen') : zh ? '全屏查看' : 'Fullscreen'}
            onClick={toggleFullscreen}
            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600"
            style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            {isFullscreen ? <Minimize2 size={11} /> : <Maximize2 size={11} />}
          </button>
        </div>
      </div>

      {/* Main Content: 3D Architectural Twin OR 2D Cross-Section */}
      {subView === '2d' ? (
        <Building2DCrossSection
          model={model}
          activeFloorId={activeFloorId}
          selectedRoomId={selectedRoomId}
          zh={zh}
          onSelectFloor={handleSelectFloor}
          onSelectRoom={handleSelectRoom}
          onFocusFloor3D={(floorId, room) => {
            setSubView('3d');
            setActiveFloorId(floorId);
            setSelectedRoomId(room?.id ?? null);
            setCameraView('cutaway');
            setFocusNonce((n) => n + 1);
            if (room?.locationId) {
              onSelectLocation?.(room.locationId);
            } else {
              const fl = model.floors.find((f) => f.id === floorId);
              if (fl?.locationId) onSelectLocation?.(fl.locationId);
            }
          }}
          onDrillToRoomOverview={onDrillToRoomOverview}
          onDrillToRoom2D={onDrillToRoom2D}
          onDrillToRoom3D={onDrillToRoom3D}
        />
      ) : (
        <div
          ref={canvasHostRef}
          className="relative flex-1 min-h-[460px] bg-gradient-to-b from-[#f4f7fb] to-[#e7edf4]"
        >
          <Canvas
            frameloop="demand"
            shadows
            dpr={[1, 2]}
            gl={{
              antialias: true,
              toneMapping: THREE.ACESFilmicToneMapping,
              toneMappingExposure: 1.08,
            }}
            camera={{ position: [14, 13, 14], fov: 38, near: 0.2, far: 260 }}
            onPointerMissed={() => {
              setSelectedRoomId(null);
            }}
          >
            <color attach="background" args={['#dce8f5']} />
            <fog attach="fog" args={['#dce8f5', 62, 185]} />
            <BuildingPhotorealEnvironment />

            {/* Architectural studio 3-point lighting */}
            <ambientLight intensity={0.56} />
            <hemisphereLight args={['#f8fafc', '#94a3b8', 0.65]} />
            <directionalLight
              position={[18, 28, 16]}
              intensity={1.22}
              color="#fffdf8"
              castShadow
              shadow-mapSize-width={2048}
              shadow-mapSize-height={2048}
              shadow-camera-left={-32}
              shadow-camera-right={32}
              shadow-camera-top={32}
              shadow-camera-bottom={-32}
              shadow-camera-near={2}
              shadow-camera-far={95}
              shadow-bias={-0.0003}
            />
            <directionalLight position={[-16, 18, -14]} intensity={0.44} color="#bae6fd" />
            <directionalLight position={[0, 10, -24]} intensity={0.26} color="#e0f2fe" />

            {/* Subtle architectural stone plaza ground plane */}
            <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.22, 0]} receiveShadow>
              <planeGeometry args={[180, 180]} />
              <meshStandardMaterial
                color="#e5ecf4"
                map={proceduralTextures.groundPlaza ?? undefined}
                roughness={0.92}
                metalness={0.02}
              />
            </mesh>

            <BuildingCameraRig
              cameraView={cameraView}
              floorCount={model.floors.length}
              activeFloorIndex={activeFloorIndex}
              slabWidth={model.slabWidth}
              slabDepth={model.slabDepth}
              focusNonce={focusNonce}
              containerSize={containerSize}
              controlsRef={controlsRef}
            />

            <group ref={buildingGroupRef} name="NEXORA_BUILDING_TWIN">
              {visibleFloors.map((floor) => (
                <ArchitecturalFloorSlab
                  key={floor.id}
                  floor={floor}
                  slabWidth={model.slabWidth}
                  slabDepth={model.slabDepth}
                  cameraView={cameraView}
                  isSingleFloor={isSingleFloor}
                  isActiveFloor={activeFloorId === floor.id}
                  anyFloorSelected={Boolean(activeFloorId)}
                  lens={lens}
                  selectedRoomId={selectedRoom?.id ?? null}
                  hoveredRoomId={hoveredRoomId}
                  zh={zh}
                  unitBox={unitBox}
                  textures={proceduralTextures}
                  onSelectFloor={(fId) => {
                    handleSelectFloor(activeFloorId === fId ? null : fId);
                  }}
                  onSelectRoom={handleSelectRoom}
                  onHoverRoom={setHoveredRoomId}
                  onDoubleClickRoom={(rm) => onDrillToRoom3D(rm.locationId)}
                />
              ))}

              {/* Unmount exterior roof/entrance/riser in cutaway & top modes so zero obstruction or hidden raycast */}
              {!hideExteriorShell && (
                <BuildingArchitecturalShellExtras
                  floorCount={model.floors.length}
                  slabWidth={model.slabWidth}
                  slabDepth={model.slabDepth}
                  exploded={cameraView === 'exploded'}
                  unitBox={unitBox}
                />
              )}

              {/* Photorealistic Campus Grounds: Landscaping, Trees, Street Lamps, Roads & Utility Yard */}
              {cameraView !== 'top' && (
                <BuildingCampusGrounds
                  slabWidth={model.slabWidth}
                  slabDepth={model.slabDepth}
                  unitBox={unitBox}
                  textures={proceduralTextures}
                />
              )}
            </group>

            <OrbitControls
              ref={controlsRef}
              makeDefault
              autoRotate={false}
              enableDamping
              dampingFactor={0.08}
              maxPolarAngle={Math.PI / 2 - 0.04}
              minDistance={4}
              maxDistance={95}
            />
          </Canvas>

          {/* BLD-010: Right Vertical Floor Elevator Strip + Selected Scope Summary Card */}
          <div className="pointer-events-auto absolute right-3 top-3 z-20 flex w-[148px] flex-col gap-1.5 rounded-xl border border-slate-200/90 bg-white/92 p-2 shadow-lg backdrop-blur">
            <div className="border-b border-slate-200/80 pb-1.5">
              <div className="truncate text-[11px] font-bold text-slate-900" title={model.title}>
                {model.title}
              </div>
              <div className="mt-0.5 text-[10px] font-mono text-slate-500">
                {model.floors.length}
                {zh ? '层' : 'F'} · {model.totalRacks}
                {zh ? '柜' : 'R'} ·{' '}
                {model.uUtilizationPct !== null ? `${model.uUtilizationPct.toFixed(1)}%` : 'N/A'}{' '}
                {zh ? 'U位' : 'U'}
              </div>
              <div className="mt-0.5 text-[10px] font-mono text-slate-400">
                {formatPowerLabel(model.totalMeasuredPowerW, model.totalRatedPowerW, zh)}
              </div>
            </div>

            <div className="flex max-h-[260px] flex-col gap-1 overflow-y-auto">
              <button
                type="button"
                onClick={() => handleSelectFloor(null)}
                className={`rounded-lg px-2 py-1 text-left text-[10px] font-semibold transition-colors ${
                  !activeFloorId ? 'bg-slate-800 text-white' : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                {zh ? '整栋视图' : 'All Floors'}
              </button>
              {elevatorFloors.map((fl) => {
                const active = activeFloorId === fl.id;
                return (
                  <button
                    key={fl.id}
                    type="button"
                    onClick={() => handleSelectFloor(active ? null : fl.id)}
                    className={`flex items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-[11px] font-bold transition-colors ${
                      active
                        ? 'bg-blue-600 text-white shadow-sm'
                        : 'text-slate-700 hover:bg-blue-50 hover:text-blue-600'
                    }`}
                  >
                    <span>{fl.label}</span>
                    <span className="flex items-center gap-1 text-[9px] font-mono opacity-80">
                      {fl.rackCount}
                      {zh ? '柜' : 'R'}
                      {fl.alerting && <span className="h-1.5 w-1.5 rounded-full bg-rose-500" />}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* BLD-011: Bottom-left Color Legend + Schematic Layout Badge */}
          <BuildingColorLegend lens={lens} layoutSource={model.layoutSource} zh={zh} />

          {/* Bottom-center Selected Room Drill-Down Pill */}
          {selectedRoom && (
            <div className="pointer-events-auto absolute bottom-3 left-1/2 z-20 flex -translate-x-1/2 items-center gap-3 rounded-xl border border-slate-200 bg-white/96 px-3.5 py-2 shadow-xl backdrop-blur">
              <div>
                <div className="flex items-center gap-1.5 text-xs font-bold text-slate-900">
                  <span>{selectedRoom.name}</span>
                  <span className="rounded bg-blue-500/10 px-1.5 py-0.5 text-[9px] font-semibold text-blue-700">
                    {selectedRoom.typeLabel}
                  </span>
                </div>
                <div className="text-[10px] font-mono text-slate-500">
                  {selectedRoom.rackCount}
                  {zh ? '柜' : 'R'} · {selectedRoom.deviceCount}
                  {zh ? '设备' : 'dev'} · {selectedRoom.usedU}/{selectedRoom.totalU}U
                  {selectedRoom.uUtilizationPct !== null
                    ? ` (${selectedRoom.uUtilizationPct.toFixed(1)}%)`
                    : ''}{' '}
                  · {formatPowerLabel(selectedRoom.measuredPowerW, selectedRoom.ratedPowerW, zh)}
                </div>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => onDrillToRoomOverview(selectedRoom.locationId)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:border-blue-400 hover:text-blue-600"
                >
                  <LayoutGrid size={12} /> {zh ? '立面' : 'Elev'}
                </button>
                <button
                  type="button"
                  onClick={() => onDrillToRoom2D(selectedRoom.locationId)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:border-blue-400 hover:text-blue-600"
                >
                  <MapIcon size={12} /> {zh ? '2D 平面' : '2D'}
                </button>
                <button
                  type="button"
                  onClick={() => onDrillToRoom3D(selectedRoom.locationId)}
                  className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-blue-700"
                >
                  <Maximize2 size={12} /> {zh ? '进入 3D 机房' : 'Open 3D Room'}
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default BuildingDigitalTwinView;
