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
  // Standard architectural lens
  if (b.healthStatus === 'critical') return { accent: '#e11d48', glass: '#2b5575' };
  if (b.healthStatus === 'warning') return { accent: '#d97706', glass: '#2b5575' };
  return { accent: '#38bdf8', glass: '#2c5a7c' };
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
        _dummy.rotation.set(0, 0, 0);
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
  const trunkGeo = useMemo(() => new THREE.CylinderGeometry(0.11, 0.17, 1.35, 6), []);
  const canopyGeo = useMemo(() => new THREE.IcosahedronGeometry(1.12, 0), []);

  useEffect(
    () => () => {
      contactPlaneGeo.dispose();
      trunkGeo.dispose();
      canopyGeo.dispose();
      if (typeof document !== 'undefined') document.body.style.cursor = 'auto';
    },
    [contactPlaneGeo, trunkGeo, canopyGeo],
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

    // Curbs & entrance crosswalk stripes
    const curbs: BoxTransform[] = [
      { x: 0, y: 0.045, z: southZ + (roadW + 0.4) / 2 + 0.08, sx: southRoadLen, sy: 0.07, sz: 0.16 },
      { x: 0, y: 0.045, z: northZ - roadW / 2 - 0.08, sx: northRoadLen + 0.3, sy: 0.07, sz: 0.16 },
      { x: westX - roadW / 2 - 0.08, y: 0.045, z: 0, sx: 0.16, sy: 0.07, sz: sideRoadLen + roadW * 2 },
      { x: eastX + roadW / 2 + 0.08, y: 0.045, z: 0, sx: 0.16, sy: 0.07, sz: sideRoadLen + roadW * 2 },
    ];
    for (let dz = -1.2; dz <= 1.21; dz += 0.48) {
      curbs.push({ x: 0, y: 0.045, z: southZ + dz, sx: 2.3, sy: 0.008, sz: 0.2 });
    }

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

    // Perimeter green lawn buffers strictly outside the ring road
    const grassW = 4.2;
    const grassBeds: BoxTransform[] = [
      { x: 0, y: 0.012, z: northZ - roadW / 2 - grassW / 2 - 0.4, sx: northRoadLen + grassW * 2, sy: 0.04, sz: grassW },
      { x: 0, y: 0.012, z: southZ + (roadW + 0.4) / 2 + grassW / 2 + 0.4, sx: southRoadLen, sy: 0.04, sz: grassW * 0.72 },
      { x: westX - roadW / 2 - grassW / 2 - 0.4, y: 0.012, z: 0, sx: grassW, sy: 0.04, sz: sideRoadLen + roadW * 2 },
      { x: eastX + roadW / 2 + grassW / 2 + 0.4, y: 0.012, z: 0, sx: grassW, sy: 0.04, sz: sideRoadLen + roadW * 2 },
    ];

    // Low-poly instanced perimeter trees (capped <= 48 trees for <2.2K tris total)
    const rand = makeSeededRand(2026);
    const treePalette = ['#597b4c', '#6a8e58', '#4d6f43', '#759862'];
    const trunks: BoxTransform[] = [];
    const canopies: BoxTransform[] = [];
    const addTree = (tx: number, tz: number) => {
      if (trunks.length >= 48) return;
      const sc = 0.85 + rand() * 0.55;
      const jitterX = (rand() - 0.5) * 0.9;
      const jitterZ = (rand() - 0.5) * 0.9;
      const x = tx + jitterX;
      const z = tz + jitterZ;
      trunks.push({ x, y: 0.68 * sc, z, sx: sc, sy: sc, sz: sc });
      canopies.push({
        x,
        y: 2.05 * sc,
        z,
        sx: sc * (0.95 + rand() * 0.25),
        sy: sc * (1.05 + rand() * 0.25),
        sz: sc * (0.95 + rand() * 0.25),
        color: treePalette[Math.floor(rand() * treePalette.length)],
      });
    };

    const treeSpacing = Math.max(9.5, (apronW + apronD) / 14);
    const northTreeZ = northZ - roadW / 2 - grassW * 0.5 - 0.4;
    const southTreeZ = southZ + (roadW + 0.4) / 2 + grassW * 0.36 + 0.4;
    const westTreeX = westX - roadW / 2 - grassW * 0.5 - 0.4;
    const eastTreeX = eastX + roadW / 2 + grassW * 0.5 + 0.4;

    for (let x = -apronW / 2 - 2; x <= apronW / 2 + 2; x += treeSpacing) {
      addTree(x, northTreeZ);
      if (Math.abs(x) > 4.5) addTree(x, southTreeZ);
    }
    for (let z = -apronD / 2 + 2; z <= apronD / 2 - 2; z += treeSpacing) {
      addTree(westTreeX, z);
      addTree(eastTreeX, z);
    }

    return { roads, dashes, curbs, zonePads, zoneBorders, grassBeds, trunks, canopies };
  }, [apronW, apronD, model.zones]);

  // Precompute static per-building instance transforms (plinths, floor slabs, corner piers, HVAC, contact shadows)
  const buildingGeometryData = useMemo(() => {
    const contactTransforms: BoxTransform[] = [];
    const plinthTransforms: BoxTransform[] = [];
    const slabTransforms: BoxTransform[] = [];
    const pierTransforms: BoxTransform[] = [];
    const hvacTransforms: BoxTransform[] = [];

    for (const b of model.buildings) {
      const floors = Math.max(1, b.floorCount);
      const bodyH = Math.max(2.4, b.height - PLINTH_HEIGHT);
      const floorH = bodyH / floors;

      contactTransforms.push({
        x: b.x,
        y: 0.038,
        z: b.z,
        sx: b.width * 1.48,
        sy: 1,
        sz: b.depth * 1.48,
      });

      plinthTransforms.push({
        x: b.x,
        y: PLINTH_HEIGHT / 2,
        z: b.z,
        sx: b.width + 0.72,
        sy: PLINTH_HEIGHT,
        sz: b.depth + 0.72,
      });

      for (let f = 0; f <= floors; f++) {
        const isRoof = f === floors;
        slabTransforms.push({
          x: b.x,
          y: PLINTH_HEIGHT + f * floorH,
          z: b.z,
          sx: b.width + (isRoof ? 0.34 : 0.2),
          sy: isRoof ? 0.28 : 0.17,
          sz: b.depth + (isRoof ? 0.34 : 0.2),
        });
      }

      const halfW = b.width / 2 - 0.04;
      const halfD = b.depth / 2 - 0.04;
      for (const sx of [-1, 1]) {
        for (const sz of [-1, 1]) {
          pierTransforms.push({
            x: b.x + sx * halfW,
            y: PLINTH_HEIGHT + bodyH / 2,
            z: b.z + sz * halfD,
            sx: 0.28,
            sy: bodyH + 0.1,
            sz: 0.28,
          });
        }
      }

      const roofY = PLINTH_HEIGHT + bodyH + 0.14;
      hvacTransforms.push(
        {
          x: b.x - b.width * 0.14,
          y: roofY + 0.36,
          z: b.z - b.depth * 0.14,
          sx: Math.max(1.8, b.width * 0.42),
          sy: 0.72,
          sz: Math.max(1.4, b.depth * 0.34),
        },
        {
          x: b.x + b.width * 0.22,
          y: roofY + 0.22,
          z: b.z - b.depth * 0.12,
          sx: Math.max(1.2, b.width * 0.24),
          sy: 0.44,
          sz: Math.max(1.0, b.depth * 0.26),
        },
      );
    }

    return { contactTransforms, plinthTransforms, slabTransforms, pierTransforms, hvacTransforms };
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

      // Crown lens accent strip (index 2*i)
      _dummy.position.set(b.x, PLINTH_HEIGHT + bodyH - 0.18, b.z);
      _dummy.scale.set(b.width + 0.38, 0.24, b.depth + 0.38);
      _dummy.updateMatrix();
      accentMesh.setMatrixAt(i * 2, _dummy.matrix);
      _color.set(isHovered ? '#38bdf8' : colors.accent);
      accentMesh.setColorAt(i * 2, _color);

      // Front entrance accent strip (index 2*i + 1)
      _dummy.position.set(b.x, PLINTH_HEIGHT + 0.2, b.z + b.depth / 2 + 0.08);
      _dummy.scale.set(Math.min(b.width * 0.52, 4.8), 0.16, 0.12);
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

  // Building name plate atlas specs (1 draw call for all buildings)
  const buildingSignSpecs = useMemo<AtlasQuadSpec[]>(() => {
    return model.buildings.map((b) => {
      const bodyH = Math.max(2.4, b.height - PLINTH_HEIGHT);
      const plateW = Math.max(4.4, Math.min(b.width * 0.94, 10.2));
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
        y: PLINTH_HEIGHT + bodyH + 0.32 + plateH * 0.5,
        z: b.z + b.depth / 2 + 0.14,
        rotX: -0.24,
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

  // Zone site plate atlas specs (1 draw call for all zones)
  const zoneSignSpecs = useMemo<AtlasQuadSpec[]>(() => {
    return model.zones.map((z: CampusZoneNode) => {
      const plateW = Math.max(5.4, Math.min(z.width * 0.62, 13.5));
      const plateH = plateW * 0.2;
      const badgeText = zh ? `${z.buildingIds.length} 栋` : `${z.buildingIds.length} Bldgs`;
      return {
        width: plateW,
        height: plateH,
        x: z.x,
        y: 0.055,
        z: z.z + z.depth / 2 - plateH * 0.52 - 0.16,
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
        args={['#dce8f5', Math.max(95, campusSpan * 1.45), Math.max(280, campusSpan * 3.9)]}
      />
      <directionalLight position={[-34, 52, 30]} intensity={2.2} color="#fff4e2" />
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
        <planeGeometry args={[Math.max(260, campusSpan * 3.2), Math.max(260, campusSpan * 3.2)]} />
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

      {/* Perimeter grass buffers & low-poly instanced trees (3 draw calls) */}
      <StaticInstancedBoxes geometry={unitBox} items={grounds.grassBeds} color="#dce5d7" map={textures.grass} roughness={0.94} metalness={0} />
      <StaticInstancedBoxes geometry={trunkGeo} items={grounds.trunks} color="#6b5344" roughness={0.9} metalness={0} />
      <StaticInstancedBoxes geometry={canopyGeo} items={grounds.canopies} roughness={0.86} metalness={0.02} useInstanceColor />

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

      {/* Building plinths, floor slab trims, corner cladding piers & roof HVAC volumes (4 draw calls) */}
      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.plinthTransforms} color="#334155" roughness={0.62} metalness={0.18} />
      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.slabTransforms} color="#e7e7df" roughness={0.54} metalness={0.1} />
      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.pierTransforms} color="#e7e7df" roughness={0.56} metalness={0.1} />
      <StaticInstancedBoxes geometry={unitBox} items={buildingGeometryData.hvacTransforms} color="#b7c3ce" roughness={0.42} metalness={0.34} />

      {/* Interactive glass curtain building cores (1 draw call) */}
      {model.buildings.length > 0 && (
        <instancedMesh
          key={`campus-cores-${model.buildings.length}`}
          ref={coreMeshRef}
          name="CAMPUS_BUILDING_CORES"
          args={[unitBox, undefined, model.buildings.length]}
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
          <meshStandardMaterial color="#ffffff" roughness={0.22} metalness={0.42} />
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
