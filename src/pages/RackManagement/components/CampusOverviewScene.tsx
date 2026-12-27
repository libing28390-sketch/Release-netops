import { createRoofFan } from './roofFan';
import { ParkedVehicle } from './ParkedVehicle';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useFrame, useThree } from '@react-three/fiber';
import { Html } from '@react-three/drei';
import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { AlertTriangle, CheckCircle2, HelpCircle, Wrench } from 'lucide-react';
import type {
  BuildingColorLens,
  BuildingHealthStatus,
  CampusBuildingNode,
  CampusTwinModel,
  CampusZoneNode,
} from '../buildingModel';

export interface CampusOverviewTextures {
  contact: THREE.CanvasTexture | null;
  groundPlaza: THREE.CanvasTexture | null;
  grass: THREE.CanvasTexture | null;
  asphalt: THREE.CanvasTexture | null;
}

export interface CampusOverviewSceneProps {
  model: CampusTwinModel;
  lens: BuildingColorLens;
  zh?: boolean;
  focusNonce: number;
  containerSize: { width: number; height: number };
  controlsRef: React.RefObject<any>;
  unitBox: THREE.BoxGeometry;
  textures: CampusOverviewTextures;
  onSelectBuilding: (building: CampusBuildingNode) => void;
}

const CAMERA_FOV = 28;
const PLINTH_HEIGHT = 0.28;
const ROAD_DASH_COLOR = '#f2b824';
class CampusVehicleErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { hasError: boolean }
> {
  state = { hasError: false };
  static getDerivedStateFromError() {
    return { hasError: true };
  }
  render() {
    return this.state.hasError ? null : this.props.children;
  }
}

const HEALTH_STYLE: Record<
  BuildingHealthStatus,
  { color: string; pad: string; labelZh: string; labelEn: string }
> = {
  critical: { color: '#e11d48', pad: '#fff1f2', labelZh: '严重', labelEn: 'Critical' },
  warning: { color: '#d97706', pad: '#fffbeb', labelZh: '告警', labelEn: 'Warning' },
  normal: { color: '#16a34a', pad: '#f0fdf4', labelZh: '正常', labelEn: 'Normal' },
  maintenance: { color: '#2563eb', pad: '#eff6ff', labelZh: '维护', labelEn: 'Maint' },
  unknown: { color: '#64748b', pad: '#f8fafc', labelZh: '未知', labelEn: 'Unknown' },
};

const _dummy = new THREE.Object3D();
const _color = new THREE.Color();
const _hoverTint = new THREE.Color('#7dd3fc');

function makeSeededRand(seed: number): () => number {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

function formatCampusPower(measuredW: number | null, ratedW: number | null, zh: boolean): string {
  if (measuredW !== null && measuredW > 0) {
    return zh ? `实测 ${(measuredW / 1000).toFixed(1)}kW` : `Meas ${(measuredW / 1000).toFixed(1)}kW`;
  }
  if (ratedW !== null && ratedW > 0) {
    return zh ? `额定 ${(ratedW / 1000).toFixed(1)}kW` : `Rated ${(ratedW / 1000).toFixed(1)}kW`;
  }
  return zh ? '功耗 暂无数据' : 'Power N/A';
}

function resolveBuildingLensColors(
  b: CampusBuildingNode,
  lens: BuildingColorLens,
): { accent: string; glass: string } {
  if (lens === 'alert') {
    switch (b.healthStatus) {
      case 'critical':
        return { accent: '#e11d48', glass: '#7f1d3a' };
      case 'warning':
        return { accent: '#d97706', glass: '#784915' };
      case 'normal':
        return { accent: '#16a34a', glass: '#1c5c40' };
      case 'maintenance':
        return { accent: '#2563eb', glass: '#1e4480' };
      default:
        return { accent: '#64748b', glass: '#3f5266' };
    }
  }
  if (lens === 'capacity') {
    if (b.uUtilizationPct === null || b.rackCount === 0) {
      return { accent: '#94a3b8', glass: '#4a5c70' };
    }
    if (b.uUtilizationPct >= 85) return { accent: '#e11d48', glass: '#7f1d3a' };
    if (b.uUtilizationPct >= 65) return { accent: '#f59e0b', glass: '#784b18' };
    return { accent: '#2563eb', glass: '#1f4b85' };
  }
  if (lens === 'power') {
    if (b.measuredPowerW !== null && b.measuredPowerW > 0) {
      const ratio = b.ratedPowerW && b.ratedPowerW > 0 ? b.measuredPowerW / b.ratedPowerW : null;
      if ((ratio !== null && ratio >= 0.85) || b.measuredPowerW >= 40000) {
        return { accent: '#e11d48', glass: '#7f1d3a' };
      }
      if ((ratio !== null && ratio >= 0.65) || b.measuredPowerW >= 15000) {
        return { accent: '#f97316', glass: '#7c3e18' };
      }
      return { accent: '#0ea5e9', glass: '#1a5778' };
    }
    if (b.ratedPowerW !== null && b.ratedPowerW > 0) {
      return { accent: '#38bdf8', glass: '#334f66' };
    }
    return { accent: '#94a3b8', glass: '#4a5c70' };
  }
  // Standard architectural lens (aligned with BuildingArchitecture.tsx curtain wall glass)
  if (b.healthStatus === 'critical') return { accent: '#e11d48', glass: '#244d63' };
  if (b.healthStatus === 'warning') return { accent: '#d97706', glass: '#244d63' };
  return { accent: '#38bdf8', glass: '#255068' };
}

function fitText(ctx: CanvasRenderingContext2D, text: string, maxWidth: number): string {
  if (ctx.measureText(text).width <= maxWidth) return text;
  let s = text;
  while (s.length > 1 && ctx.measureText(`${s}…`).width > maxWidth) {
    s = s.slice(0, -1);
  }
  return `${s}…`;
}

interface BoxTransform {
  x: number;
  y: number;
  z: number;
  sx: number;
  sy: number;
  sz: number;
  rx?: number;
  ry?: number;
  color?: string;
}

const StaticInstancedBoxes: React.FC<{
  geometry: THREE.BufferGeometry;
  items: BoxTransform[];
  color?: string;
  map?: THREE.Texture | null;
  roughness?: number;
  metalness?: number;
  transparent?: boolean;
  opacity?: number;
  depthWrite?: boolean;
  useInstanceColor?: boolean;
}> = React.memo(
  ({
    geometry,
    items,
    color = '#ffffff',
    map,
    roughness = 0.8,
    metalness = 0.05,
    transparent = false,
    opacity = 1,
    depthWrite = true,
    useInstanceColor = false,
  }) => {
    const meshRef = useRef<THREE.InstancedMesh>(null);
    const { invalidate } = useThree();

    useEffect(() => {
      const mesh = meshRef.current;
      if (!mesh || items.length === 0) return;
      for (let i = 0; i < items.length; i++) {
        const it = items[i];
        _dummy.position.set(it.x, it.y, it.z);
        _dummy.rotation.set(it.rx ?? 0, it.ry ?? 0, 0);
        _dummy.scale.set(it.sx, it.sy, it.sz);
        _dummy.updateMatrix();
        mesh.setMatrixAt(i, _dummy.matrix);
        if (useInstanceColor && it.color) {
          mesh.setColorAt(i, _color.set(it.color));
        }
      }
      mesh.instanceMatrix.needsUpdate = true;
      if (useInstanceColor && mesh.instanceColor) {
        mesh.instanceColor.needsUpdate = true;
      }
      mesh.computeBoundingSphere();
      invalidate();
    }, [items, useInstanceColor, invalidate]);

    if (items.length === 0) return null;

    return (
      <instancedMesh key={items.length} ref={meshRef} args={[geometry, undefined, items.length]} raycast={() => {}}>
        <meshStandardMaterial
          vertexColors={geometry.hasAttribute('color')}
          color={useInstanceColor ? '#ffffff' : color}
          map={map ?? undefined}
          roughness={roughness}
          metalness={metalness}
          transparent={transparent}
          opacity={opacity}
          depthWrite={depthWrite}
        />
      </instancedMesh>
    );
  },
);

/**
 * Single-draw-call CanvasTexture atlas + merged PlaneGeometry quads for either
 * building name plates or zone site plates. Zero per-building <Html> nodes.
 */
interface AtlasQuadSpec {
  width: number;
  height: number;
  x: number;
  y: number;
  z: number;
  rotX: number;
  draw: (ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number) => void;
}

const CampusAtlasSignMesh: React.FC<{
  specs: AtlasQuadSpec[];
  aspect: number;
  name: string;
}> = React.memo(({ specs, aspect, name }) => {
  const { invalidate } = useThree();

  const bundle = useMemo(() => {
    if (typeof document === 'undefined' || specs.length === 0) return null;
    const count = specs.length;
    const cols = count <= 64 ? Math.min(4, count) : Math.ceil(Math.sqrt(count * aspect));
    const rows = Math.max(1, Math.ceil(count / cols));
    const maxDim = 2048;
    const cellW = Math.min(512, Math.floor(maxDim / cols));
    const cellH = Math.min(Math.round(cellW / aspect), Math.floor(maxDim / rows));
    const canvasW = Math.max(64, cols * cellW);
    const canvasH = Math.max(32, rows * cellH);

    const canvas = document.createElement('canvas');
    canvas.width = canvasW;
    canvas.height = canvasH;
    const ctx = canvas.getContext('2d');
    if (!ctx) return null;
    ctx.clearRect(0, 0, canvasW, canvasH);

    const quads: THREE.BufferGeometry[] = [];
    const padU = 1 / canvasW;
    const padV = 1 / canvasH;

    for (let i = 0; i < count; i++) {
      const spec = specs[i];
      const col = i % cols;
      const row = Math.floor(i / cols);
      const px = col * cellW;
      const py = row * cellH;
      ctx.save();
      ctx.beginPath();
      ctx.rect(px, py, cellW, cellH);
      ctx.clip();
      spec.draw(ctx, px, py, cellW, cellH);
      ctx.restore();

      const u0 = px / canvasW + padU;
      const u1 = (px + cellW) / canvasW - padU;
      const vTop = 1 - py / canvasH - padV;
      const vBot = 1 - (py + cellH) / canvasH + padV;

      const plane = new THREE.PlaneGeometry(spec.width, spec.height, 1, 1);
      const uv = plane.getAttribute('uv');
      for (let k = 0; k < uv.count; k++) {
        const u = uv.getX(k);
        const v = uv.getY(k);
        uv.setXY(k, u0 + u * (u1 - u0), vBot + v * (vTop - vBot));
      }
      uv.needsUpdate = true;
      if (spec.rotX !== 0) plane.rotateX(spec.rotX);
      plane.translate(spec.x, spec.y, spec.z);
      quads.push(plane);
    }

    const geometry = mergeGeometries(quads, false);
    for (const q of quads) q.dispose();
    if (!geometry) return null;

    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    texture.anisotropy = 4;
    texture.needsUpdate = true;
    return { geometry, texture };
  }, [specs, aspect]);

  useEffect(() => {
    invalidate();
    return () => {
      bundle?.geometry.dispose();
      bundle?.texture.dispose();
    };
  }, [bundle, invalidate]);

  if (!bundle) return null;
  return (
    <mesh name={name} geometry={bundle.geometry} raycast={() => {}}>
      <meshBasicMaterial map={bundle.texture} transparent depthWrite={false} toneMapped={false} />
    </mesh>
  );
});

const CampusCameraRig: React.FC<{
  campusWidth: number;
  campusDepth: number;
  maxHeight: number;
  focusNonce: number;
  containerSize: { width: number; height: number };
  controlsRef: React.RefObject<any>;
}> = ({ campusWidth, campusDepth, maxHeight, focusNonce, containerSize, controlsRef }) => {
  const { camera, size, invalidate } = useThree();
  const targetPosRef = useRef<THREE.Vector3 | null>(null);
  const targetLookRef = useRef<THREE.Vector3 | null>(null);
  const initializedRef = useRef(false);

  const snapToTarget = useCallback(
    (pos: THREE.Vector3, look: THREE.Vector3) => {
      camera.position.copy(pos);
      if (controlsRef.current) {
        controlsRef.current.target.copy(look);
        controlsRef.current.update();
      } else {
        camera.lookAt(look);
      }
      targetPosRef.current = null;
      targetLookRef.current = null;
    },
    [camera, controlsRef],
  );

  useEffect(() => {
    const viewW = Math.max(1, containerSize.width || size.width);
    const viewH = Math.max(1, containerSize.height || size.height);
    const spanW = Math.max(20, campusWidth) + 12;
    const spanD = Math.max(16, campusDepth) + 12;
    const topH = Math.max(6, maxHeight + 2.5);
    const focusY = Math.max(1.2, topH * 0.22);

    const az = THREE.MathUtils.degToRad(32);
    const el = THREE.MathUtils.degToRad(31);
    const outward = new THREE.Vector3(
      Math.cos(el) * Math.sin(az),
      Math.sin(el),
      Math.cos(el) * Math.cos(az),
    );
    const right = new THREE.Vector3(Math.cos(az), 0, -Math.sin(az));
    const up = outward.clone().cross(right);
    const tanV = Math.tan(THREE.MathUtils.degToRad(CAMERA_FOV / 2));
    const tanH = tanV * (viewW / viewH);

    let dist = 24;
    for (const sx of [-1, 1]) {
      for (const sz of [-1, 1]) {
        for (const y of [0, topH]) {
          const pt = new THREE.Vector3(sx * (spanW / 2), y - focusY, sz * (spanD / 2));
          const req =
            Math.max(Math.abs(pt.dot(right)) / tanH, Math.abs(pt.dot(up)) / tanV) * 1.14 +
            pt.dot(outward);
          if (req > dist) dist = req;
        }
      }
    }

    const persp = camera as THREE.PerspectiveCamera;
    if (persp.isPerspectiveCamera) {
      const neededFar = Math.max(750, dist * 5);
      if (persp.far < neededFar) {
        persp.far = neededFar;
        persp.updateProjectionMatrix();
      }
    }

    const look = new THREE.Vector3(0, focusY, 0);
    targetPosRef.current = look.clone().addScaledVector(outward, dist);
    targetLookRef.current = look;

    if (!initializedRef.current) {
      snapToTarget(targetPosRef.current, targetLookRef.current);
      initializedRef.current = true;
    }
    invalidate();
  }, [
    campusWidth,
    campusDepth,
    maxHeight,
    focusNonce,
    containerSize.width,
    containerSize.height,
    size.width,
    size.height,
    camera,
    snapToTarget,
    invalidate,
  ]);

  useFrame((state, delta) => {
    if (!targetPosRef.current || !targetLookRef.current) return;
    const t = 1 - Math.exp(-Math.min(delta, 0.064) * 7.6);
    camera.position.lerp(targetPosRef.current, t);
    if (controlsRef.current) {
      controlsRef.current.target.lerp(targetLookRef.current, t);
      controlsRef.current.update();
    }
    if (camera.position.distanceTo(targetPosRef.current) < 0.08) {
      snapToTarget(targetPosRef.current, targetLookRef.current);
    }
    state.invalidate();
  });

  return null;
};

const CampusTooltipIcon: React.FC<{ status: BuildingHealthStatus }> = ({ status }) => {
  const style = { color: HEALTH_STYLE[status].color };
  if (status === 'critical' || status === 'warning') return <AlertTriangle size={10} style={style} />;
  if (status === 'normal') return <CheckCircle2 size={10} style={style} />;
  return status === 'maintenance' ? <Wrench size={10} style={style} /> : <HelpCircle size={10} style={style} />;
};

export const CampusOverviewScene: React.FC<CampusOverviewSceneProps> = ({
  model,
  lens,
  zh = true,
  focusNonce,
  containerSize,
  controlsRef,
  unitBox,
  textures,
  onSelectBuilding,
}) => {
  const { invalidate } = useThree();
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);

  const contactPlaneGeo = useMemo(() => {
    const g = new THREE.PlaneGeometry(1, 1);
    g.rotateX(-Math.PI / 2);
    return g;
  }, []);
  const fanGeo = useMemo(createRoofFan, []);
  const glazing = useMemo(() => {
    const geometry = unitBox.clone();
    const positions = geometry.getAttribute('position');
    const colors = new THREE.BufferAttribute(new Float32Array(positions.count * 3), 3);
    for (let i = 0; i < positions.count; i++) {
      const upper = positions.getY(i) > 0;
      colors.setXYZ(i, upper ? 2.45 : .48, upper ? 2.1 : .54, upper ? 1.85 : .67);
    }
    geometry.setAttribute('color', colors);
    return geometry;
  }, [unitBox]);
  useEffect(() => () => glazing.dispose(), [glazing]);
  const trunkGeo = useMemo(() => new THREE.CylinderGeometry(0.11, 0.17, 1.35, 6), []);
  const canopyGeo = useMemo(() => new THREE.IcosahedronGeometry(1.12, 0), []);

  useEffect(
    () => () => {
      contactPlaneGeo.dispose();
      fanGeo.dispose();
      trunkGeo.dispose();
      canopyGeo.dispose();
      if (typeof document !== 'undefined') document.body.style.cursor = 'auto';
    },
    [contactPlaneGeo, fanGeo, trunkGeo, canopyGeo],
  );

  // Reset hover if building list changes
  useEffect(() => {
    setHoveredIndex((prev) => (prev !== null && prev < model.buildings.length ? prev : null));
  }, [model.buildings.length]);

  useEffect(() => {
    if (typeof document !== 'undefined') {
      document.body.style.cursor = hoveredIndex !== null ? 'pointer' : 'auto';
    }
    invalidate();
  }, [hoveredIndex, invalidate]);

  const campusW = Math.max(24, model.campusWidth);
  const campusD = Math.max(18, model.campusDepth);
  const apronW = campusW + 4;
  const apronD = campusD + 4;
  const campusSpan = Math.max(apronW, apronD, 40);
  const effectiveCampusSpan = Math.max(campusSpan, model.maxHeight * 2.8);

  // Build unified campus roads, yellow-dashed markings, curbs, zone pads, grass beds & perimeter greenery
  const grounds = useMemo(() => {
    const roadW = 3.2;
    const southZ = apronD / 2 + roadW / 2 + 0.6;
    const northZ = -apronD / 2 - roadW / 2 - 0.6;
    const westX = -apronW / 2 - roadW / 2 - 0.6;
    const eastX = apronW / 2 + roadW / 2 + 0.6;
    const southRoadLen = apronW + roadW * 2 + 18;
    const northRoadLen = apronW + roadW * 2 + 1.2;
    const sideRoadLen = apronD + 1.2;

    const roads: BoxTransform[] = [
      { x: 0, y: 0.02, z: southZ, sx: southRoadLen, sy: 0.036, sz: roadW + 0.4 },
      { x: 0, y: 0.02, z: northZ, sx: northRoadLen, sy: 0.036, sz: roadW },
      { x: westX, y: 0.02, z: 0, sx: roadW, sy: 0.036, sz: sideRoadLen },
      { x: eastX, y: 0.02, z: 0, sx: roadW, sy: 0.036, sz: sideRoadLen },
    ];

    const dashes: BoxTransform[] = [];
    const dashStep = 3.6;
    // South avenue yellow dashes (leave entrance crosswalk clear)
    for (let x = -southRoadLen / 2 + 1.8; x <= southRoadLen / 2 - 1.8; x += dashStep) {
      if (Math.abs(x) < 2.4 || Math.abs(x - westX) < 2.2 || Math.abs(x - eastX) < 2.2) continue;
      dashes.push({ x, y: 0.044, z: southZ, sx: 1.45, sy: 0.008, sz: 0.1 });
    }
    // North perimeter road yellow dashes
    for (let x = westX + 2.2; x <= eastX - 2.2; x += dashStep) {
      dashes.push({ x, y: 0.044, z: northZ, sx: 1.35, sy: 0.008, sz: 0.095 });
    }
    // West & East perimeter road yellow dashes
    for (let z = northZ + 2.2; z <= southZ - 2.4; z += dashStep) {
      dashes.push({ x: westX, y: 0.044, z, sx: 0.095, sy: 0.008, sz: 1.35 });
      dashes.push({ x: eastX, y: 0.044, z, sx: 0.095, sy: 0.008, sz: 1.35 });
    }

    // Unified campus visitor parking lot along the south-east main entrance road (6 yellow-lined stalls)
    const parkSlotCount = 6;
    const parkPitchX = 2.85;
    const parkDepthZ = 5.3;
    const parkTotalW = parkSlotCount * parkPitchX;
    const parkCenterX = Math.min(apronW / 2 - parkTotalW / 2, Math.max(4.2 + parkTotalW / 2, 12.6));
    const parkStartX = parkCenterX - parkTotalW / 2;
    const parkCenterZ = southZ + (roadW + 0.4) / 2 + parkDepthZ / 2 + 0.22;
    const parkMinX = parkStartX - 0.8;
    const parkMaxX = parkStartX + parkTotalW + 0.8;

    roads.push({
      x: parkCenterX,
      y: 0.022,
      z: parkCenterZ,
      sx: parkTotalW + 0.7,
      sy: 0.032,
      sz: parkDepthZ + 0.44,
    });
    // Yellow #f2b824 stall divider lines + rear boundary line
    for (let s = 0; s <= parkSlotCount; s++) {
      dashes.push({
        x: parkStartX + s * parkPitchX,
        y: 0.044,
        z: parkCenterZ,
        sx: 0.095,
        sy: 0.008,
        sz: parkDepthZ,
      });
    }
    dashes.push({
      x: parkCenterX,
      y: 0.044,
      z: parkCenterZ + parkDepthZ / 2,
      sx: parkTotalW + 0.1,
      sy: 0.008,
      sz: 0.095,
    });

    // Curbs, entrance crosswalk stripes & parking wheel stops
    const southRoadHalf = southRoadLen / 2;
    const curbs: BoxTransform[] = [
      { x: (-southRoadHalf + parkMinX) / 2, y: 0.045, z: southZ + (roadW + 0.4) / 2 + 0.08, sx: Math.max(0.4, parkMinX - (-southRoadHalf)), sy: 0.07, sz: 0.16 },
      { x: (parkMaxX + southRoadHalf) / 2, y: 0.045, z: southZ + (roadW + 0.4) / 2 + 0.08, sx: Math.max(0.4, southRoadHalf - parkMaxX), sy: 0.07, sz: 0.16 },
      { x: parkCenterX, y: 0.055, z: parkCenterZ + parkDepthZ / 2 + 0.24, sx: parkTotalW + 0.9, sy: 0.08, sz: 0.16 },
      { x: parkStartX - 0.38, y: 0.055, z: parkCenterZ + 0.1, sx: 0.16, sy: 0.08, sz: parkDepthZ + 0.5 },
      { x: parkStartX + parkTotalW + 0.38, y: 0.055, z: parkCenterZ + 0.1, sx: 0.16, sy: 0.08, sz: parkDepthZ + 0.5 },
      { x: 0, y: 0.045, z: northZ - roadW / 2 - 0.08, sx: northRoadLen + 0.3, sy: 0.07, sz: 0.16 },
      { x: westX - roadW / 2 - 0.08, y: 0.045, z: 0, sx: 0.16, sy: 0.07, sz: sideRoadLen + roadW * 2 },
      { x: eastX + roadW / 2 + 0.08, y: 0.045, z: 0, sx: 0.16, sy: 0.07, sz: sideRoadLen + roadW * 2 },
    ];
    for (let s = 0; s < parkSlotCount; s++) {
      curbs.push({
        x: parkStartX + (s + 0.5) * parkPitchX,
        y: 0.068,
        z: parkCenterZ + parkDepthZ / 2 - 0.52,
        sx: 1.85,
        sy: 0.08,
        sz: 0.16,
      });
    }
    for (let dz = -1.2; dz <= 1.21; dz += 0.48) {
      curbs.push({ x: 0, y: 0.045, z: southZ + dz, sx: 2.3, sy: 0.008, sz: 0.2 });
    }

    const parkedVehicles = {
      bmwPos: [parkStartX + 1.5 * parkPitchX, 0.042, parkCenterZ] as [number, number, number],
      teslaPos: [parkStartX + 3.5 * parkPitchX, 0.042, parkCenterZ + 0.12] as [number, number, number],
    };

    // Zone pads & thin architectural outlines
    const zonePads: BoxTransform[] = [];
    const zoneBorders: BoxTransform[] = [];
    for (const z of model.zones) {
      zonePads.push({ x: z.x, y: 0.014, z: z.z, sx: z.width, sy: 0.036, sz: z.depth });
      const borderT = 0.12;
      zoneBorders.push(
        { x: z.x, y: 0.036, z: z.z + z.depth / 2, sx: z.width + borderT, sy: 0.03, sz: borderT },
        { x: z.x, y: 0.036, z: z.z - z.depth / 2, sx: z.width + borderT, sy: 0.03, sz: borderT },
        { x: z.x - z.width / 2, y: 0.036, z: z.z, sx: borderT, sy: 0.03, sz: z.depth },
        { x: z.x + z.width / 2, y: 0.036, z: z.z, sx: borderT, sy: 0.03, sz: z.depth },
      );
    }

    // Perimeter green lawn buffers strictly outside the ring road (split cleanly around the south parking lot)
    const grassW = 4.2;
    const southGrassZ = southZ + (roadW + 0.4) / 2 + grassW / 2 + 0.4;
    const grassBeds: BoxTransform[] = [
      { x: 0, y: 0.012, z: northZ - roadW / 2 - grassW / 2 - 0.4, sx: northRoadLen + grassW * 2, sy: 0.04, sz: grassW },
      { x: westX - roadW / 2 - grassW / 2 - 0.4, y: 0.012, z: 0, sx: grassW, sy: 0.04, sz: sideRoadLen + roadW * 2 },
      { x: eastX + roadW / 2 + grassW / 2 + 0.4, y: 0.012, z: 0, sx: grassW, sy: 0.04, sz: sideRoadLen + roadW * 2 },
    ];
    if (parkMinX - (-southRoadHalf) > 1.5) {
      grassBeds.push({
        x: (-southRoadHalf + parkMinX - 0.3) / 2,
        y: 0.012,
        z: southGrassZ,
        sx: parkMinX - 0.3 - (-southRoadHalf),
        sy: 0.04,
        sz: grassW * 0.72,
      });
    }
    if (southRoadHalf - parkMaxX > 1.5) {
      grassBeds.push({
        x: (parkMaxX + 0.3 + southRoadHalf) / 2,
        y: 0.012,
        z: southGrassZ,
        sx: southRoadHalf - (parkMaxX + 0.3),
        sy: 0.04,
        sz: grassW * 0.72,
      });
    }

    // Low-poly instanced perimeter trees & manicured roadside hedges (capped <= 72 trees for low polycount)
    const rand = makeSeededRand(2026);
    const treePalette = ['#597b4c', '#6a8e58', '#4d6f43', '#759862'];
    const hedgePalette = ['#4b7044', '#587f4e', '#44683e'];
    const trunks: BoxTransform[] = [];
    const canopies: BoxTransform[] = [];
    const hedges: BoxTransform[] = [];
    const lampPoles: BoxTransform[] = [];
    const lampHeads: BoxTransform[] = [];
    const addTree = (tx: number, tz: number) => {
      if (trunks.length >= 72) return;
      const sc = 0.9 + rand() * 0.55;
      const jitterX = (rand() - 0.5) * 0.7;
      const jitterZ = (rand() - 0.5) * 0.7;
      const x = tx + jitterX;
      const z = tz + jitterZ;
      trunks.push({ x, y: 0.68 * sc, z, sx: sc, sy: sc, sz: sc });
      canopies.push({
        x,
        y: 2.05 * sc,
        z,
        sx: sc * (1.0 + rand() * 0.25),
        sy: sc * (1.08 + rand() * 0.22),
        sz: sc * (1.0 + rand() * 0.25),
        color: treePalette[Math.floor(rand() * treePalette.length)],
      });
    };

    // Roadside manicured shrub hedges flanking the main road and parking lot
    const addHedge = (x: number, z: number, sx: number, sz: number) => {
      hedges.push({
        x,
        y: 0.34,
        z,
        sx,
        sy: 0.56,
        sz,
        color: hedgePalette[hedges.length % hedgePalette.length],
      });
    };
    const southHedgeZ = southZ + (roadW + 0.4) / 2 + 0.78;
    const northHedgeZ = northZ - roadW / 2 - 0.78;
    for (let x = -apronW / 2 - 1; x <= apronW / 2 + 1; x += 6.2) {
      addHedge(x, northHedgeZ, 3.8, 0.72);
      if (Math.abs(x) > 3.6 && (x < parkMinX - 1.6 || x > parkMaxX + 1.6)) {
        addHedge(x, southHedgeZ, 3.8, 0.72);
      }
    }
    // Flanking hedges along left/right edges of the parking lot
    addHedge(parkStartX - 0.9, parkCenterZ, 0.72, parkDepthZ - 0.4);
    addHedge(parkStartX + parkTotalW + 0.9, parkCenterZ, 0.72, parkDepthZ - 0.4);

    // Instanced campus streetlights along south avenue & perimeter roads
    const addLamp = (x: number, z: number, dirX: number, dirZ: number) => {
      // Base + pole + cantilevered arm + housing
      lampPoles.push(
        { x, y: 0.14, z, sx: 0.24, sy: 0.28, sz: 0.24 },
        { x, y: 1.65, z, sx: 0.11, sy: 3.1, sz: 0.11 },
        {
          x: x + dirX * 0.42,
          y: 3.16,
          z: z + dirZ * 0.42,
          sx: dirX !== 0 ? 0.92 : 0.12,
          sy: 0.08,
          sz: dirZ !== 0 ? 0.92 : 0.12,
        },
        {
          x: x + dirX * 0.78,
          y: 3.14,
          z: z + dirZ * 0.78,
          sx: dirX !== 0 ? 0.42 : 0.28,
          sy: 0.07,
          sz: dirZ !== 0 ? 0.42 : 0.28,
        },
      );
      lampHeads.push({
        x: x + dirX * 0.78,
        y: 3.095,
        z: z + dirZ * 0.78,
        sx: dirX !== 0 ? 0.32 : 0.22,
        sy: 0.025,
        sz: dirZ !== 0 ? 0.32 : 0.22,
      });
    };

    const lampStep = Math.max(10.5, apronW / 7);
    const southInnerLampZ = southZ - (roadW + 0.4) / 2 - 0.35;
    const northOuterLampZ = northZ - roadW / 2 - 0.45;
    for (let x = -apronW / 2 + 2; x <= apronW / 2 - 2; x += lampStep) {
      if (Math.abs(x) > 2.8) addLamp(x, southInnerLampZ, 0, 1);
      addLamp(x, northOuterLampZ, 0, 1);
    }
    const sideLampStep = Math.max(11, apronD / 4);
    for (let z = -apronD / 2 + 3; z <= apronD / 2 - 3; z += sideLampStep) {
      addLamp(westX - roadW / 2 - 0.45, z, 1, 0);
      addLamp(eastX + roadW / 2 + 0.45, z, -1, 0);
    }

    const treeSpacing = Math.max(7.2, (apronW + apronD) / 20);
    const northTreeZ = northZ - roadW / 2 - grassW * 0.56 - 0.4;
    const southTreeZ = southZ + (roadW + 0.4) / 2 + grassW * 0.42 + 0.4;
    const westTreeX = westX - roadW / 2 - grassW * 0.52 - 0.4;
    const eastTreeX = eastX + roadW / 2 + grassW * 0.52 + 0.4;

    for (let x = -apronW / 2 - 2; x <= apronW / 2 + 2; x += treeSpacing) {
      addTree(x, northTreeZ);
      if (Math.abs(x) > 4.2 && (x < parkMinX - 1.2 || x > parkMaxX + 1.2)) addTree(x, southTreeZ);
    }
    for (let z = -apronD / 2 + 2; z <= apronD / 2 - 2; z += treeSpacing) {
      addTree(westTreeX, z);
      addTree(eastTreeX, z);
    }

    return {
      roads,
      dashes,
      curbs,
      zonePads,
      zoneBorders,
      grassBeds,
      trunks,
      canopies,
      hedges,
      lampPoles,
      lampHeads,
      parkedVehicles,
    };
  }, [apronW, apronD, model.zones]);

  // Precompute static per-building instance transforms aligned with BuildingArchitecture.tsx
  const buildingGeometryData = useMemo(() => {
    const contactTransforms: BoxTransform[] = [];
    const plinthTransforms: BoxTransform[] = [];
    const slabTransforms: BoxTransform[] = [];
    const pierTransforms: BoxTransform[] = [];
    const graphiteTransforms: BoxTransform[] = [];
    const timberTransforms: BoxTransform[] = [];
    const solarTransforms: BoxTransform[] = [];
    const hvacTransforms: BoxTransform[] = [];
    const trim: BoxTransform[] = [];
    const fans: BoxTransform[] = [];

    for (const b of model.buildings) {
      const floors = Math.max(1, b.floorCount);
      const bodyH = Math.max(2.4, b.height - PLINTH_HEIGHT);
      const floorH = bodyH / floors;
      const halfW = b.width / 2;
      const halfD = b.depth / 2;
      const roofTopY = PLINTH_HEIGHT + bodyH;

      const detail = (x: number, y: number, z: number, sx: number, sy: number, sz: number, color: string, rx = 0) =>
        trim.push({ x: b.x + x, y, z: b.z + z, sx, sy, sz, color, rx });
      const steel = '#9bafbb', frame = '#203545';
      const doorW = Math.min(2.54, b.width * .21);
      const lintel = PLINTH_HEIGHT + Math.min(2.3, floorH * .78);
      const opening = lintel - PLINTH_HEIGHT;
      const canopyW = Math.min(3.4, b.width * .32);
      // The glazed doorway sits forward of the structural core, under the canopy.
      detail(0, lintel - opening / 2, halfD + .141, doorW, opening, .09, '#23495b');
      detail(0, lintel - .1, halfD + .218, doorW + .17, .16, .19, steel);
      detail(0, lintel, halfD + 1.35, canopyW, .13, .055, steel);
      detail(0, PLINTH_HEIGHT + 1.17, halfD + .202, doorW, .038, .022, '#cfebea');
      detail(0, PLINTH_HEIGHT + opening / 2, halfD + .221, .042, opening, .062, frame);
      for (const sign of [-1, 1]) {
        detail(sign * doorW / 2, lintel - opening / 2, halfD + .219, .094, opening, .105, steel);
        detail(sign * .136, PLINTH_HEIGHT + 1, halfD + .253, .042, .72, .08, steel);
        detail(sign * (canopyW / 2 - .125), (lintel + .15) / 2, halfD + 1.06, .102, lintel - .15, .102, frame);
        detail(sign * (canopyW / 2 - .125), .17, halfD + 1.06, .205, .13, .205, steel);
        detail(0, roofTopY + .51, sign * (halfD + .12), b.width + .47, .048, .24, frame);
        detail(sign * (halfW + .12), roofTopY + .51, 0, .24, .048, b.depth, frame);
      }
      // Back-of-house service elevation and paired equipment doors.
      const rearBays = 2 * Math.max(4, Math.round(b.width / 3));
      const moduleW = (b.width - .38) / rearBays;
      for (let level = 0; level < floors; level++) {
        const y = PLINTH_HEIGHT + level * floorH;
        for (let col = 0; col < rearBays; col++) {
          const x = (col + .5 - rearBays / 2) * moduleW;
          if (level === 0 && Math.abs(x) < moduleW) {
            detail(x, y + 1.19, -halfD - .122, moduleW - .035, 2.38, .088, '#526473');
            detail(Math.sign(x) * .11, y + 1.04, -halfD - .191, .049, .44, .07, steel);
            detail(x, y + 2.42, -halfD - .41, moduleW, .096, .88, frame);
          } else {
            detail(x, y + floorH * .48, -halfD - .103, moduleW - .033, floorH - .41, .096, '#afbec5');
          }
        }
        for (const side of [-1, 1]) {
          detail(side * (halfW + .016), y + floorH * .48, -b.depth * .29,
            .095, floorH - .42, b.depth * .4, '#a9bac3');
        }
      }
      // Ventilation grilles and service risers on the rear side elevations.
      const equipmentBay = Math.min(2.4, b.depth * .23);
      for (const side of [-1, 1]) {
        const pipeX = side * (halfW + .292);
        detail(pipeX, PLINTH_HEIGHT + bodyH / 2, -halfD + .42, .105, bodyH, .105, steel);
        for (let level = 0; level < floors; level++) {
          const y = PLINTH_HEIGHT + (level + .5) * floorH;
          detail(pipeX, y, -halfD + .42, .15, .086, .16, frame);
          detail(side * (halfW + .073), y, -halfD + 1 + equipmentBay / 2, .095, floorH * .66, equipmentBay, frame);
          for (let slat = -4; slat <= 4; slat++) {
            detail(side * (halfW + .136), y + slat * floorH * .069, -halfD + 1 + equipmentBay / 2,
              .083, .048, equipmentBay - .092, '#617789');
          }
        }
      }
      // Tread and sill lead up to the actual top of the plinth.
      detail(0, .212, halfD + .45, canopyW, .133, .78, '#98a9b5');
      detail(0, .272, halfD + .814, canopyW, .025, .065, '#cfdbdf');
      contactTransforms.push({
        x: b.x,
        y: 0.038,
        z: b.z,
        sx: b.width * 1.48,
        sy: 1,
        sz: b.depth * 1.48,
      });

      // Plinth + entrance steps (matches BuildingDigitalTwinView BUILDING_PLINTH)
      plinthTransforms.push(
        {
          x: b.x,
          y: PLINTH_HEIGHT / 2,
          z: b.z,
          sx: b.width + 0.72,
          sy: PLINTH_HEIGHT,
          sz: b.depth + 0.72,
        },
        {
          x: b.x,
          y: 0.09,
          z: b.z + halfD + 0.52,
          sx: Math.min(4.6, b.width * 0.4),
          sy: 0.14,
          sz: 0.85,
        },
      );

      // Pearl folded floor fascias & dark graphite thermal-break bands
      for (let f = 0; f <= floors; f++) {
        const isRoof = f === floors;
        const y = PLINTH_HEIGHT + f * floorH;
        slabTransforms.push({
          x: b.x,
          y: isRoof ? y + 0.04 : y,
          z: b.z,
          sx: b.width + (isRoof ? 0.62 : 0.48),
          sy: isRoof ? 0.34 : 0.28,
          sz: b.depth + (isRoof ? 0.62 : 0.48),
        });
        if (f > 0) {
          for (const side of [-1, 1]) {
            const transom = y - floorH * .28;
            detail(0, transom, side * (halfD - .014), b.width, .056, .122, frame);
            detail(side * (halfW - .014), transom, 0, .122, .056, b.depth, frame);
            detail(0, y - .278, side * (halfD + .061), b.width, .042, .152, steel);
          }
          graphiteTransforms.push({
            x: b.x,
            y: y - 0.19,
            z: b.z,
            sx: b.width + 0.26,
            sy: 0.14,
            sz: b.depth + 0.26,
          });
        }
      }

      // Rooftop parapet rim (4 pearl walls) + graphite coping
      const parapetY = roofTopY + 0.34;
      const parapetT = 0.2;
      slabTransforms.push(
        { x: b.x, y: parapetY, z: b.z + halfD + 0.12, sx: b.width + 0.44, sy: 0.3, sz: parapetT },
        { x: b.x, y: parapetY, z: b.z - halfD - 0.12, sx: b.width + 0.44, sy: 0.3, sz: parapetT },
        { x: b.x - halfW - 0.12, y: parapetY, z: b.z, sx: parapetT, sy: 0.3, sz: b.depth + 0.06 },
        { x: b.x + halfW + 0.12, y: parapetY, z: b.z, sx: parapetT, sy: 0.3, sz: b.depth + 0.06 },
      );

      // Corner pearl cladding piers
      for (const sx of [-1, 1]) {
        for (const sz of [-1, 1]) {
          pierTransforms.push({
            x: b.x + sx * (halfW - 0.02),
            y: PLINTH_HEIGHT + bodyH / 2,
            z: b.z + sz * (halfD - 0.02),
            sx: 0.34,
            sy: bodyH + 0.14,
            sz: 0.34,
          });
        }
      }

      // Vertical curtain-wall mullions (front/back & left/right)
      const frontCols = Math.max(3, Math.min(16, Math.round(b.width / 1.38)));
      for (let c = 1; c < frontCols; c++) {
        const mx = b.x - halfW + (c / frontCols) * b.width;
        graphiteTransforms.push(
          { x: mx, y: PLINTH_HEIGHT + bodyH / 2, z: b.z + halfD - 0.02, sx: 0.11, sy: bodyH - 0.12, sz: 0.14 },
          { x: mx, y: PLINTH_HEIGHT + bodyH / 2, z: b.z - halfD + 0.02, sx: 0.11, sy: bodyH - 0.12, sz: 0.14 },
        );
      }
      const sideCols = Math.max(2, Math.min(12, Math.round(b.depth / 1.48)));
      for (let c = 1; c < sideCols; c++) {
        const mz = b.z - halfD + (c / sideCols) * b.depth;
        graphiteTransforms.push(
          { x: b.x - halfW + 0.02, y: PLINTH_HEIGHT + bodyH / 2, z: mz, sx: 0.14, sy: bodyH - 0.12, sz: 0.11 },
          { x: b.x + halfW - 0.02, y: PLINTH_HEIGHT + bodyH / 2, z: mz, sx: 0.14, sy: bodyH - 0.12, sz: 0.11 },
        );
      }

      // 1F front-left dark NEXORA fascia bay + front-center entrance canopy (matches single building)
      graphiteTransforms.push(
        {
          x: b.x - halfW * 0.59,
          y: PLINTH_HEIGHT + floorH * 0.48,
          z: b.z + halfD + 0.03,
          sx: Math.max(1.8, b.width * 0.3),
          sy: Math.max(1.4, floorH * 0.72),
          sz: 0.14,
        },
        {
          x: b.x,
          y: PLINTH_HEIGHT + Math.min(2.3, floorH * 0.78),
          z: b.z + halfD + 0.68,
          sx: Math.min(3.4, b.width * 0.32),
          sy: 0.12,
          sz: 1.32,
        },
      );

      for (let i = -2; i <= 2; i++) {
        detail(-b.width * .295 + i * b.width * .05, PLINTH_HEIGHT + floorH * .48,
          halfD + .111, .023, floorH * .7, .023, '#516777');
      }
      // Signature champagne/timber vertical louver screen wrapping front-right corner on all floors (matches BuildingArchitecture.tsx)
      const louverStartY = PLINTH_HEIGHT + 0.24;
      const louverH = Math.max(1.6, roofTopY - louverStartY - 0.18);
      const louverCenterY = louverStartY + louverH / 2;
      const louverSpanW = b.width * 0.28;
      const louverStartX = b.x + halfW - 0.42 - louverSpanW;
      const bladeCount = Math.max(6, Math.round(louverSpanW / .4));
      for (let k = 0; k < bladeCount; k++) {
        const lx = louverStartX + ((k + 0.5) / bladeCount) * louverSpanW;
        timberTransforms.push({
          x: lx,
          y: louverCenterY,
          z: b.z + halfD + 0.11,
          sx: 0.13,
          sy: louverH,
          sz: 0.24,
          ry: -0.32,
        });
      }
      // 2 wrap-around louver blades on right side near front corner
      for (let k = 0; k < 2; k++) {
        timberTransforms.push({
          x: b.x + halfW + 0.11,
          y: louverCenterY,
          z: b.z + halfD - 0.65 - k * 0.48,
          sx: 0.24,
          sy: louverH,
          sz: 0.13,
          ry: -0.32,
        });
      }

      // Rooftop tilted solar panel arrays on front half (matches RoofDeck)
      const tilt = .182;
      const solarZ = b.z + b.depth * 0.19;
      const arrayW = Math.max(1.6, b.width * 0.34);
      const arrayD = Math.max(1.3, b.depth * 0.28);
      const solarY = roofTopY + .36 + Math.sin(tilt) * arrayD / 2;
      const deckZ = b.depth * .19;
      detail(0, roofTopY + .217, 0, b.width - .06, .012, b.depth - .06, '#99a8af');
      detail(0, roofTopY + .245, deckZ, .71, .045, arrayD + .7, '#e1dfd7');
      for (const side of [-1, 1]) {
        const center = side * (arrayW * .58 + .35);
        const rail = (x: number, z: number, width: number, depth: number) =>
          detail(center + x, solarY + .071 * Math.cos(tilt) - z * Math.sin(tilt),
            deckZ + .071 * Math.sin(tilt) + z * Math.cos(tilt), width, .019, depth, steel, tilt);
        for (let i = -3; i <= 3; i++) rail(i * arrayW / 6, 0, .034, arrayD);
        for (let i = -2; i <= 2; i++) rail(0, i * arrayD / 4, arrayW, .027);
        for (const z of [-arrayD * .37, arrayD * .37]) {
          const height = solarY - z * Math.tan(tilt) - roofTopY - .225;
          detail(center, roofTopY + .224 + height / 2, deckZ + z, arrayW * .88, height, .095, frame);
        }
        solarTransforms.push({
          x: b.x + side * (arrayW * 0.58 + 0.35),
          y: solarY,
          z: solarZ,
          sx: arrayW,
          sy: 0.12,
          sz: arrayD,
          rx: tilt,
        });
      }

      // Rooftop HVAC chiller bank on rear half (matches RoofDeck + rooftop_hvac)
      const hvacBaseY = roofTopY + 0.22;
      const fanD = Math.min(b.width * .114, b.depth * .218);
      for (const i of [-1, 0, 1]) {
        const x = b.x + b.width * (i * .136 - .04);
        fans.push({ x, y: hvacBaseY + .91, z: b.z - b.depth * .2, sx: fanD, sy: fanD, sz: fanD });
        detail(x - b.x, hvacBaseY + .458, -b.depth * .06, b.width * .12, .59, .046, frame);
      }
      for (let j = 0; j < 5; j++) {
        detail(-b.width * .04, hvacBaseY + .24 + j * .107, -b.depth * .06 + .031, b.width * .405, .022, .022, steel);
        for (const factor of [-.34, .32]) {
          detail(b.width * factor, hvacBaseY + .552, -b.depth * (.268 - j * .034), b.width * .124, .029, .066, frame);
        }
      }
      hvacTransforms.push(
        {
          x: b.x - b.width * 0.04,
          y: hvacBaseY + 0.44,
          z: b.z - b.depth * 0.2,
          sx: Math.max(2.0, b.width * 0.42),
          sy: 0.84,
          sz: Math.max(1.3, b.depth * 0.28),
        },
        {
          x: b.x + b.width * 0.32,
          y: hvacBaseY + 0.28,
          z: b.z - b.depth * 0.2,
          sx: Math.max(1.0, b.width * 0.16),
          sy: 0.52,
          sz: Math.max(1.0, b.depth * 0.22),
        },
        {
          x: b.x - b.width * 0.34,
          y: hvacBaseY + 0.28,
          z: b.z - b.depth * 0.2,
          sx: Math.max(1.0, b.width * 0.16),
          sy: 0.52,
          sz: Math.max(1.0, b.depth * 0.22),
        },
      );
    }

    return {
      contactTransforms,
      plinthTransforms,
      slabTransforms,
      pierTransforms,
      graphiteTransforms,
      timberTransforms,
      solarTransforms,
      hvacTransforms, trim, fans,
    };
  }, [model.buildings]);

  // Interactive glass core & lens accent strip InstancedMeshes (updated on model / lens / hover)
  const coreMeshRef = useRef<THREE.InstancedMesh>(null);
  const accentMeshRef = useRef<THREE.InstancedMesh>(null);

  useEffect(() => {
    const coreMesh = coreMeshRef.current;
    const accentMesh = accentMeshRef.current;
    const buildings = model.buildings;
    if (!coreMesh || !accentMesh || buildings.length === 0) return;

    for (let i = 0; i < buildings.length; i++) {
      const b = buildings[i];
      const bodyH = Math.max(2.4, b.height - PLINTH_HEIGHT);
      const colors = resolveBuildingLensColors(b, lens);
      const isHovered = hoveredIndex === i;

      _dummy.position.set(b.x, PLINTH_HEIGHT + bodyH / 2, b.z);
      _dummy.rotation.set(0, 0, 0);
      _dummy.scale.set(b.width - 0.12, bodyH, b.depth - 0.12);
      _dummy.updateMatrix();
      coreMesh.setMatrixAt(i, _dummy.matrix);
      _color.set(colors.glass);
      if (isHovered) _color.lerp(_hoverTint, 0.38);
      coreMesh.setColorAt(i, _color);

      // Crown lens accent strip (index 2*i) — subtle cyan hairline in standard mode, bolder in lens modes
      const accentH = lens === 'standard' && !b.alerting && !isHovered ? 0.1 : 0.22;
      _dummy.position.set(b.x, PLINTH_HEIGHT + bodyH - 0.16, b.z);
      _dummy.scale.set(b.width + 0.66, accentH, b.depth + 0.66);
      _dummy.updateMatrix();
      accentMesh.setMatrixAt(i * 2, _dummy.matrix);
      _color.set(isHovered ? '#38bdf8' : colors.accent);
      accentMesh.setColorAt(i * 2, _color);

      // 1F entrance cyan accent bar (index 2*i + 1)
      _dummy.position.set(b.x - b.width * 0.295, PLINTH_HEIGHT + 0.22, b.z + b.depth / 2 + 0.12);
      _dummy.scale.set(Math.max(1.6, b.width * 0.28), 0.1, 0.08);
      _dummy.updateMatrix();
      accentMesh.setMatrixAt(i * 2 + 1, _dummy.matrix);
      accentMesh.setColorAt(i * 2 + 1, _color);
    }

    coreMesh.instanceMatrix.needsUpdate = true;
    if (coreMesh.instanceColor) coreMesh.instanceColor.needsUpdate = true;
    coreMesh.computeBoundingSphere();

    accentMesh.instanceMatrix.needsUpdate = true;
    if (accentMesh.instanceColor) accentMesh.instanceColor.needsUpdate = true;
    accentMesh.computeBoundingSphere();

    invalidate();
  }, [model.buildings, lens, hoveredIndex, invalidate]);

  // Building name plate atlas specs placed cleanly on the front plaza so the rooftop solar/HVAC silhouette stays unobstructed
  const buildingSignSpecs = useMemo<AtlasQuadSpec[]>(() => {
    return model.buildings.map((b) => {
      const plateW = Math.max(4.4, Math.min(b.width * 0.82, 8.8));
      const plateH = plateW * 0.25;
      const accentColor = resolveBuildingLensColors(b, lens).accent;
      const statusColor = HEALTH_STYLE[b.healthStatus].color;
      const uText = b.uUtilizationPct !== null ? `${b.uUtilizationPct.toFixed(0)}%U` : 'N/A';
      const subline = zh
        ? `${b.floorCount}层 · ${b.rackCount}柜 · ${uText}`
        : `${b.floorCount}F · ${b.rackCount}R · ${uText}`;
      return {
        width: plateW,
        height: plateH,
        x: b.x,
        y: 0.085,
        z: b.z + b.depth / 2 + plateH * 0.52 + 1.27,
        rotX: -Math.PI / 2,
        draw: (ctx, x, y, w, h) => {
          const grad = ctx.createLinearGradient(x, y, x + w, y + h);
          grad.addColorStop(0, 'rgba(15, 29, 44, 0.94)');
          grad.addColorStop(1, 'rgba(28, 46, 66, 0.94)');
          ctx.fillStyle = grad;
          ctx.fillRect(x, y, w, h);

          // Left status / lens indicator bar
          ctx.fillStyle = b.alerting ? statusColor : accentColor;
          ctx.fillRect(x, y, Math.max(10, w * 0.026), h);

          // Subtle top cyan hairline
          ctx.fillStyle = 'rgba(56, 189, 248, 0.65)';
          ctx.fillRect(x, y, w, Math.max(2, h * 0.03));

          // Title
          const padLeft = Math.max(22, w * 0.055);
          ctx.fillStyle = '#f8fafc';
          ctx.font = `700 ${Math.round(h * 0.38)}px "Segoe UI", Arial, sans-serif`;
          ctx.textBaseline = 'middle';
          ctx.fillText(fitText(ctx, b.name || b.code || 'Building', w - padLeft - 16), x + padLeft, y + h * 0.38);

          // Metrics subline
          ctx.fillStyle = '#cbd5e1';
          ctx.font = `600 ${Math.round(h * 0.24)}px "Consolas", "Segoe UI", monospace`;
          ctx.fillText(fitText(ctx, subline, w - padLeft - 16), x + padLeft, y + h * 0.74);
        },
      };
    });
  }, [model.buildings, lens, zh]);

  // Zone site plate atlas specs (1 draw call for all zones) placed on the front apron strip outside the zone pad
  const zoneSignSpecs = useMemo<AtlasQuadSpec[]>(() => {
    return model.zones.map((z: CampusZoneNode) => {
      const plateW = Math.max(5.4, Math.min(z.width * 0.56, 12.6));
      const plateH = plateW * 0.2;
      const badgeText = zh ? `${z.buildingIds.length} 栋` : `${z.buildingIds.length} Bldgs`;
      return {
        width: plateW,
        height: plateH,
        x: z.x,
        y: 0.06,
        z: z.z + z.depth / 2 + plateH * 0.52 + 0.52,
        rotX: -Math.PI / 2,
        draw: (ctx, x, y, w, h) => {
          ctx.fillStyle = 'rgba(20, 35, 52, 0.88)';
          ctx.fillRect(x, y, w, h);
          ctx.fillStyle = '#38bdf8';
          ctx.fillRect(x, y, Math.max(10, w * 0.024), h);
          const padLeft = Math.max(20, w * 0.05);
          ctx.fillStyle = '#f1f5f9';
          ctx.font = `700 ${Math.round(h * 0.48)}px "Segoe UI", Arial, sans-serif`;
          ctx.textBaseline = 'middle';
          const label = `${z.siteName}  ·  ${badgeText}`;
          ctx.fillText(fitText(ctx, label, w - padLeft - 14), x + padLeft, y + h * 0.52);
        },
      };
    });
  }, [model.zones, zh]);

  const hoveredBuilding =
    hoveredIndex !== null && hoveredIndex >= 0 && hoveredIndex < model.buildings.length
      ? model.buildings[hoveredIndex]
      : null;

  return (
    <group name="NEXORA_CAMPUS_OVERVIEW">
      <fog
        attach="fog"
        args={['#dce8f5', Math.max(95, effectiveCampusSpan * 1.8), Math.max(280, effectiveCampusSpan * 4.5)]}
      />
      <directionalLight position={[-34, Math.max(52, model.maxHeight * 1.4), 30]} intensity={2.2} color="#fff4e2" />
      <directionalLight position={[28, 26, -24]} intensity={0.85} color="#bae6fd" />
      <directionalLight position={[0, 16, -38]} intensity={0.28} color="#e0f2fe" />

      <CampusCameraRig
        campusWidth={campusW}
        campusDepth={campusD}
        maxHeight={model.maxHeight}
        focusNonce={focusNonce}
        containerSize={containerSize}
        controlsRef={controlsRef}
      />

      {/* Wide campus ground horizon plane */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.04, 0]} raycast={() => {}}>
        <planeGeometry args={[Math.max(260, effectiveCampusSpan * 3.6), Math.max(260, effectiveCampusSpan * 3.6)]} />
        <meshStandardMaterial
          color="#e5ecf4"
          map={textures.groundPlaza ?? undefined}
          roughness={0.92}
          metalness={0.02}
        />
      </mesh>

      {/* Unified campus concrete apron */}
      <mesh position={[0, -0.015, 0]} scale={[apronW, 0.04, apronD]} geometry={unitBox} raycast={() => {}}>
        <meshStandardMaterial color="#d4dce4" roughness={0.88} metalness={0.02} />
      </mesh>

      {/* Zone pads & outlines (2 draw calls) */}
      <StaticInstancedBoxes geometry={unitBox} items={grounds.zonePads} color="#edf2f7" roughness={0.84} metalness={0.03} />
      <StaticInstancedBoxes geometry={unitBox} items={grounds.zoneBorders} color="#94a3b8" roughness={0.62} metalness={0.12} />

      {/* Unified perimeter + avenue roads, yellow #f2b824 dashes & curbs (3 draw calls) */}
      <StaticInstancedBoxes geometry={unitBox} items={grounds.roads} color="#c8cfd6" map={textures.asphalt} roughness={0.9} metalness={0.02} />
      <StaticInstancedBoxes geometry={unitBox} items={grounds.dashes} color={ROAD_DASH_COLOR} roughness={0.68} metalness={0.02} />
      <StaticInstancedBoxes geometry={unitBox} items={grounds.curbs} color="#dde3ea" roughness={0.76} metalness={0.04} />

      {/* Perimeter grass buffers, roadside hedges, low-poly instanced trees & streetlights (6 draw calls) */}
      <StaticInstancedBoxes geometry={unitBox} items={grounds.grassBeds} color="#dce5d7" map={textures.grass} roughness={0.94} metalness={0} />
      <StaticInstancedBoxes geometry={unitBox} items={grounds.hedges} roughness={0.9} metalness={0.01} useInstanceColor />
      <StaticInstancedBoxes geometry={trunkGeo} items={grounds.trunks} color="#6b5344" roughness={0.9} metalness={0} />
      <StaticInstancedBoxes geometry={canopyGeo} items={grounds.canopies} roughness={0.86} metalness={0.02} useInstanceColor />
      <StaticInstancedBoxes geometry={unitBox} items={grounds.lampPoles} color="#1e293b" roughness={0.38} metalness={0.62} />
      <StaticInstancedBoxes geometry={unitBox} items={grounds.lampHeads} color="#fef3c7" roughness={0.25} metalness={0.05} />

      {/* Contact shadow planes beneath all buildings (1 draw call) */}
      {textures.contact && (
        <StaticInstancedBoxes
          geometry={contactPlaneGeo}
          items={buildingGeometryData.contactTransforms}
          color="#ffffff"
          map={textures.contact}
          roughness={1}
          metalness={0}
          transparent
          opacity={0.44}
          depthWrite={false}
        />
      )}

      {/* Building plinths, pearl slabs/parapets, corner piers, graphite mullions/canopy, timber louvers, rooftop solar & HVAC (7 draw calls) */}
      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.plinthTransforms} color="#334155" roughness={0.62} metalness={0.18} />
      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.slabTransforms} color="#e7e7df" roughness={0.56} metalness={0.09} />
      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.pierTransforms} color="#e7e7df" roughness={0.56} metalness={0.09} />
      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.graphiteTransforms} color="#273846" roughness={0.38} metalness={0.45} />
      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.timberTransforms} color="#cf975d" roughness={0.44} metalness={0.28} />
      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.solarTransforms} color="#173c5c" roughness={0.24} metalness={0.52} />
      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.hvacTransforms} color="#c2cdd6" roughness={0.42} metalness={0.34} />

      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.trim} useInstanceColor roughness={.43} metalness={.25} />
      <StaticInstancedBoxes geometry={fanGeo} items={buildingGeometryData.fans} roughness={.46} metalness={.29} />

      {/* Interactive glass curtain building cores (1 draw call) */}
      {model.buildings.length > 0 && (
        <instancedMesh
          key={`campus-cores-${model.buildings.length}`}
          ref={coreMeshRef}
          name="CAMPUS_BUILDING_CORES"
          args={[glazing, undefined, model.buildings.length]}
          onPointerMove={(e) => {
            e.stopPropagation();
            if (typeof e.instanceId === 'number' && e.instanceId !== hoveredIndex) {
              setHoveredIndex(e.instanceId);
            }
          }}
          onPointerOut={(e) => {
            e.stopPropagation();
            setHoveredIndex(null);
          }}
          onClick={(e) => {
            e.stopPropagation();
            if (typeof e.instanceId === 'number') {
              const b = model.buildings[e.instanceId];
              if (b) onSelectBuilding(b);
            }
          }}
        >
          <meshStandardMaterial vertexColors color="#ffffff" roughness={0.22} metalness={0.29} envMapIntensity={0.55} />
        </instancedMesh>
      )}

      {/* Lens-colored crown & entrance accent strips (1 draw call) */}
      {model.buildings.length > 0 && (
        <instancedMesh
          key={`campus-accents-${model.buildings.length}`}
          ref={accentMeshRef}
          name="CAMPUS_LENS_ACCENTS"
          args={[unitBox, undefined, model.buildings.length * 2]}
          raycast={() => {}}
        >
          <meshStandardMaterial color="#ffffff" roughness={0.28} metalness={0.2} />
        </instancedMesh>
      )}

      {/* Atlas CanvasTexture building name plates & zone site plates (2 draw calls) */}
      <CampusAtlasSignMesh specs={buildingSignSpecs} aspect={4} name="CAMPUS_BUILDING_SIGNS" />
      <CampusAtlasSignMesh specs={zoneSignSpecs} aspect={5} name="CAMPUS_ZONE_SIGNS" />

      {/* Unified campus visitor parking lot vehicles (1 BMW X5 + 1 Tesla Model 3 total for the entire campus) */}
      <CampusVehicleErrorBoundary>
        <React.Suspense fallback={null}>
          <ParkedVehicle kind="bmwX5" position={grounds.parkedVehicles.bmwPos} yaw={-Math.PI / 2} />
          <ParkedVehicle kind="teslaModel3" position={grounds.parkedVehicles.teslaPos} yaw={-Math.PI / 2} />
        </React.Suspense>
      </CampusVehicleErrorBoundary>

      {/* Single hover highlight halo & single shared <Html> tooltip ONLY while hovered */}
      {hoveredBuilding && (
        <group name="CAMPUS_HOVER_HIGHLIGHT">
          <mesh
            geometry={unitBox}
            position={[hoveredBuilding.x, 0.07, hoveredBuilding.z]}
            scale={[hoveredBuilding.width + 1.35, 0.08, hoveredBuilding.depth + 1.35]}
            raycast={() => {}}
          >
            <meshBasicMaterial color="#0ea5e9" transparent opacity={0.34} depthWrite={false} />
          </mesh>
          <Html
            position={[
              hoveredBuilding.x,
              Math.max(2.68, hoveredBuilding.height) + 2.35,
              hoveredBuilding.z,
            ]}
            center
            zIndexRange={[20, 0]}
          >
            <div className="pointer-events-none select-none whitespace-nowrap rounded-xl border border-blue-400/90 bg-white/96 px-3 py-2 text-left shadow-xl backdrop-blur">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-bold text-slate-900">{hoveredBuilding.name}</span>
                <span
                  className="inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[9px] font-semibold"
                  style={{
                    background: HEALTH_STYLE[hoveredBuilding.healthStatus].pad,
                    color: HEALTH_STYLE[hoveredBuilding.healthStatus].color,
                  }}
                >
                  <CampusTooltipIcon status={hoveredBuilding.healthStatus} />
                  {zh
                    ? HEALTH_STYLE[hoveredBuilding.healthStatus].labelZh
                    : HEALTH_STYLE[hoveredBuilding.healthStatus].labelEn}
                </span>
              </div>
              <div className="mt-0.5 text-[10px] font-medium text-slate-500">
                {hoveredBuilding.siteName}
                {hoveredBuilding.code && hoveredBuilding.code !== hoveredBuilding.name
                  ? ` · ${hoveredBuilding.code}`
                  : ''}
              </div>
              <div className="mt-1.5 flex items-center gap-2 font-mono text-[10px] text-slate-700">
                <span>
                  {hoveredBuilding.floorCount}
                  {zh ? '层' : 'F'} · {hoveredBuilding.roomCount}
                  {zh ? '间' : 'Rm'} · {hoveredBuilding.rackCount}
                  {zh ? '柜' : 'R'}
                </span>
                <span className="text-slate-300">|</span>
                <span>
                  {hoveredBuilding.uUtilizationPct !== null
                    ? `${hoveredBuilding.uUtilizationPct.toFixed(1)}% U`
                    : zh
                      ? 'U位 N/A'
                      : 'U N/A'}
                </span>
              </div>
              <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                {formatCampusPower(hoveredBuilding.measuredPowerW, hoveredBuilding.ratedPowerW, zh)}
                {hoveredBuilding.offlineCount > 0 && (
                  <span className="ml-2 font-semibold text-rose-600">
                    {hoveredBuilding.offlineCount} {zh ? '离线' : 'offline'}
                  </span>
                )}
              </div>
              <div className="mt-1.5 border-t border-slate-100 pt-1 text-[10px] font-semibold text-blue-600">
                {zh ? '点击进入楼栋 3D 视图 →' : 'Click to enter 3D building →'}
              </div>
            </div>
          </Html>
        </group>
      )}
    </group>
  );
};

export default CampusOverviewScene;
