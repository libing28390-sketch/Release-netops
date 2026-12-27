import React, { useEffect, useMemo } from 'react';
import { useGLTF } from '@react-three/drei';
import { useThree } from '@react-three/fiber';
import * as THREE from 'three';

const models = {
  bmwX5: { url: '/assets/campus-vehicles/bmw_x5_g05.glb?v=5', axles: [-1.4075, 1.5675], track: 0.83, length: 4.92 },
  teslaModel3: { url: '/assets/campus-vehicles/tesla_model_3.glb?v=5', axles: [-1.39, 1.485], track: 0.7825, length: 4.72 },
};

// Static sky and facade highlights for the cars only. No additional scene passes.
function reflectionMap() {
  const canvas = document.createElement('canvas');
  canvas.width = 512;
  canvas.height = 256;
  const ctx = canvas.getContext('2d')!;
  const sky = ctx.createLinearGradient(0, 0, 0, 256);
  ['#598ac3', '#a8cff4', '#f6fafc', '#454d56', '#272d35'].forEach((color, i) =>
    sky.addColorStop([0, .32, .495, .54, 1][i], color));
  ctx.fillStyle = sky;
  ctx.fillRect(0, 0, 512, 256);
  for (const x of [22, 87, 168, 230, 298, 375, 454]) {
    const height = 14 + x % 31;
    ctx.fillStyle = '#394859';
    ctx.fillRect(x, 132 - height, 46, height);
    ctx.fillStyle = '#b5c6d6';
    for (let j = 0; j < 6; j++) ctx.fillRect(x + 2 + j * 7, 134 - height, 5, height * .6);
  }
  ctx.fillStyle = '#fffdf3';
  ctx.fillRect(47, 60, 140, 10);
  ctx.fillRect(270, 74, 106, 6);
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.mapping = THREE.EquirectangularReflectionMapping;
  return tex;
}

// In model space +X points forward. Rotate the entire footprint with the car.
function contactMap(model: typeof models[keyof typeof models]) {
  const canvas = document.createElement('canvas');
  canvas.width = 256;
  canvas.height = 128;
  const ctx = canvas.getContext('2d')!;
  ctx.translate(128, 64);
  ctx.scale(256 / 6, 128 / 3);
  function shade(x: number, y: number, rx: number, ry: number, opacity: number) {
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(rx, ry);
    const gradient = ctx.createRadialGradient(0, 0, 0, 0, 0, 1);
    gradient.addColorStop(0, `rgba(5,10,18,${opacity})`);
    gradient.addColorStop(.6, `rgba(5,10,18,${opacity * .75})`);
    gradient.addColorStop(1, 'rgba(5,10,18,0)');
    ctx.fillStyle = gradient;
    ctx.fillRect(-1, -1, 2, 2);
    ctx.restore();
  }
  for (const x of [-.98, 0, .98]) shade(x, 0, model.length * .36, 1.24, .54);
  for (const x of model.axles) for (const side of [-1, 1]) shade(x, side * model.track, .33, .21, .94);
  return new THREE.CanvasTexture(canvas);
}

export function ParkedVehicle({ kind, position, yaw = 0 }: {
  kind: keyof typeof models;
  position: [number, number, number];
  yaw?: number;
}) {
  const model = models[kind];
  const { scene } = useGLTF(model.url);
  const invalidate = useThree(state => state.invalidate);
  const { car, reflection, contact, paints } = useMemo(() => {
    const car = scene.clone(true);
    const reflection = reflectionMap();
    const paints = new Map<THREE.MeshStandardMaterial, THREE.MeshStandardMaterial>();
    function finish(mat: THREE.Material) {
      if (!(mat instanceof THREE.MeshStandardMaterial) || mat.roughness > .5) return mat;
      if (!paints.has(mat)) {
        const paint = mat.clone();
        paint.envMap = reflection;
        paint.envMapIntensity = mat.name.includes('glass') ? .72 : .98;
        paints.set(mat, paint);
      }
      return paints.get(mat)!;
    }
    car.traverse(node => {
      if (!(node instanceof THREE.Mesh)) return;
      node.material = Array.isArray(node.material) ? node.material.map(finish) : finish(node.material);
      node.castShadow = node.receiveShadow = true;
    });
    return { car, reflection, paints, contact: contactMap(model) };
  }, [model, scene]);
  useEffect(() => {
    invalidate();
    return () => {
      paints.forEach(mat => mat.dispose());
      reflection.dispose();
      contact.dispose();
    };
  }, [paints, reflection, contact, invalidate]);
  return (
    <group position={position} rotation={[0, yaw, 0]}>
      <primitive object={car} />
      <mesh position={[0, .001, 0]} rotation={[-Math.PI / 2, 0, 0]} raycast={() => {}}>
        <planeGeometry args={[6, 3]} />
        <meshBasicMaterial map={contact} transparent depthWrite={false} toneMapped={false} />
      </mesh>
    </group>
  );
}
