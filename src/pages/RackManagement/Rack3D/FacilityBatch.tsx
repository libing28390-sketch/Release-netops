import React, { useLayoutEffect, useMemo, useRef } from 'react';
import { useGLTF } from '@react-three/drei';
import * as THREE from 'three';
import type { DataCenterEquipmentPlacement as Unit } from './fleetLayout';
import {
  FacilityGlbErrorBoundary, ROOM_FACILITY_BASE_SIZES, ROOM_FACILITY_GLB_SPECS,
  resolveCracSubtype, resolveRoomFacilityAssetKey, resolveRoomFacilityGlbUrl,
} from './RoomFacilityGlbUnit';
import { getSoftContactShadowTexture } from './roomTextures';

type Props = {
  items: Unit[];
  mode: 'physical' | 'thermal' | 'power';
  castShadow: boolean;
  onSelect?: (item: Unit) => void;
};

export function facilityMatrix(item: Unit) {
  const base = item.kind === 'crac'
    ? ROOM_FACILITY_BASE_SIZES[resolveCracSubtype(item)]
    : ROOM_FACILITY_GLB_SPECS[item.kind].baseSize;
  const { width, height, depth, position, rotationY } = item;
  return new THREE.Matrix4().makeRotationY(rotationY)
    .scale(new THREE.Vector3(width / base[0], height / base[1], depth / base[2]))
    .setPosition(position[0], position[1] - height / 2, position[2]);
}

export function groupFacilities(items: Unit[]) {
  const groups = new Map<string, Unit[]>();
  for (const item of items) {
    const key = resolveRoomFacilityGlbUrl(resolveRoomFacilityAssetKey(item));
    const group = groups.get(key);
    if (group) group.push(item);
    else groups.set(key, [item]);
  }
  return groups;
}

function FacilityInstances({ url, items, castShadow, onSelect }: Omit<Props, 'mode'> & { url: string }) {
  const { scene } = useGLTF(url);
  const meshes = useMemo(() => {
    scene.updateMatrixWorld(true);
    const parts: THREE.Mesh[] = [];
    scene.traverseVisible(node => {
      if (node instanceof THREE.Mesh) parts.push(node);
    });
    return parts;
  }, [scene]);
  const matrices = useMemo(() => items.map(facilityMatrix), [items]);
  const group = useRef<THREE.Group>(null);
  useLayoutEffect(() => {
    const matrix = new THREE.Matrix4();
    group.current?.children.forEach((child, index) => {
      const mesh = child as THREE.InstancedMesh;
      matrices.forEach((placement, i) => {
        mesh.setMatrixAt(i, matrix.multiplyMatrices(placement, meshes[index].matrixWorld));
      });
      mesh.instanceMatrix.needsUpdate = true;
      mesh.computeBoundingSphere();
    });
  }, [meshes, matrices]);
  // Only the instance buffers are owned here. Geometry and materials belong to useGLTF.
  return <group ref={group} onClick={onSelect ? e => {
    if (e.instanceId == null) return;
    e.stopPropagation();
    onSelect(items[e.instanceId]);
  } : undefined}>
    {meshes.map(mesh => <instancedMesh key={mesh.uuid} name={mesh.name}
      args={[mesh.geometry, mesh.material, items.length]} castShadow={castShadow} receiveShadow />)}
  </group>;
}

function FacilityMarks({ items, mode }: Pick<Props, 'items' | 'mode'>) {
  const shadows = useRef<THREE.InstancedMesh>(null);
  const caps = useRef<THREE.InstancedMesh>(null);
  const edges = useMemo(() => {
    const points: THREE.Vector3[] = [];
    const box = new THREE.BoxGeometry();
    const wire = new THREE.EdgesGeometry(box);
    const p = wire.attributes.position;
    for (const item of items) {
      if (!item.isPlaceholder && item.entitySource !== 'schematic') continue;
      const matrix = new THREE.Matrix4().makeRotationY(item.rotationY)
        .scale(new THREE.Vector3(item.width + .03, item.height + .02, item.depth + .03))
        .setPosition(...item.position);
      for (let i = 0; i < p.count; i++) points.push(new THREE.Vector3().fromBufferAttribute(p, i).applyMatrix4(matrix));
    }
    box.dispose();
    wire.dispose();
    return points.length ? new THREE.BufferGeometry().setFromPoints(points) : null;
  }, [items]);
  React.useEffect(() => () => edges?.dispose(), [edges]);
  useLayoutEffect(() => {
    const temp = new THREE.Object3D();
    let count = 0;
    items.forEach((item, index) => {
      const [x, y, z] = item.position;
      temp.position.set(x, .007, z);
      temp.rotation.set(-Math.PI / 2, 0, item.rotationY);
      temp.scale.set(item.width + .41, item.depth + .41, 1);
      temp.updateMatrix();
      shadows.current?.setMatrixAt(index, temp.matrix);
      if (mode === 'physical' || (item.kind === 'crac') !== (mode === 'thermal')) return;
      temp.rotation.set(0, item.rotationY, 0);
      temp.position.set(x, y + item.height / 2 + .015, z);
      temp.scale.set(item.width * .94, .024, item.depth * .94);
      temp.updateMatrix();
      caps.current?.setMatrixAt(count++, temp.matrix);
    });
    if (caps.current) caps.current.count = count;
    for (const mesh of [shadows.current, caps.current]) {
      if (!mesh) continue;
      mesh.instanceMatrix.needsUpdate = true;
      mesh.computeBoundingSphere();
    }
  }, [items, mode]);
  return <>
    {edges && <lineSegments geometry={edges} raycast={() => {}}>
      <lineBasicMaterial color="#94a3b8" transparent opacity={.46} depthWrite={false} />
    </lineSegments>}
    <instancedMesh ref={shadows} args={[undefined, undefined, items.length]} raycast={() => {}}>
      <planeGeometry /><meshBasicMaterial map={getSoftContactShadowTexture()} transparent opacity={.66} depthWrite={false} />
    </instancedMesh>
    {mode !== 'physical' && <instancedMesh ref={caps} args={[undefined, undefined, items.length]} raycast={() => {}}>
      <boxGeometry /><meshBasicMaterial color={mode === 'power' ? '#f59e0b' : '#0ea5e9'} toneMapped={false} />
    </instancedMesh>}
  </>;
}

export const FacilityBatch = React.memo(function FacilityBatch({ items, mode, onSelect, castShadow }: Props) {
  const groups = useMemo(() => groupFacilities(items), [items]);
  return <>
    {Array.from(groups, ([url, group]) => {
      const placeholder = <group>{group.map(item =>
        <mesh key={item.id} position={item.position} rotation={[0, item.rotationY, 0]}
          onClick={onSelect ? e => { e.stopPropagation(); onSelect(item); } : undefined}>
          <boxGeometry args={[item.width, item.height, item.depth]} />
          <meshStandardMaterial color={ROOM_FACILITY_GLB_SPECS[item.kind].fallbackColor} />
        </mesh>)}</group>;
      return <FacilityGlbErrorBoundary key={url} resetKey={url} fallback={placeholder}>
        <React.Suspense fallback={placeholder}>
          <FacilityInstances url={url} items={group} castShadow={castShadow} onSelect={onSelect} />
        </React.Suspense>
      </FacilityGlbErrorBoundary>;
    })}
    {items.length > 0 && <FacilityMarks items={items} mode={mode} />}
  </>;
});
