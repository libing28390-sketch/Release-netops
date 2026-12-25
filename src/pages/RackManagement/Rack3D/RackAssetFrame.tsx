import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { useFrame, useThree } from '@react-three/fiber';
import { useGLTF } from '@react-three/drei';
import { RackFrame, RackFrameProps } from './RackFrame';

const RACK_ASSET_URL = '/assets/3d/rack_42u_600x1000.glb';

export interface RackGlbMetadata {
  assetSpec: string | null;
  isV3: boolean;
  hasBuiltInDoors: boolean;
  floorOffsetY: number;
  railFaceZ: number;
}

export interface RackAssetFrameProps extends RackFrameProps {
  onRackGlbLoaded?: (meta: RackGlbMetadata) => void;
}

interface RackDoorNodes {
  front: THREE.Object3D | null;
  rearLeft: THREE.Object3D | null;
  rearRight: THREE.Object3D | null;
  frontBaseRotY: number;
  rearLeftBaseRotY: number;
  rearRightBaseRotY: number;
}

function readSceneExtras(scene: THREE.Object3D): Record<string, unknown> {
  const ud = scene.userData as Record<string, unknown> | undefined;
  if (!ud) return {};
  if (ud.extras && typeof ud.extras === 'object') {
    return { ...(ud.extras as Record<string, unknown>), ...ud };
  }
  return ud;
}

export function extractRackGlbMetadata(scene: THREE.Object3D): RackGlbMetadata {
  const extras = readSceneExtras(scene);
  const rawSpec = extras.nexoraAssetSpec;
  const assetSpec = rawSpec != null ? String(rawSpec).trim() : null;
  const isV3 = Boolean(assetSpec && assetSpec.startsWith('3.'));
  let hasBuiltInDoors = false;
  scene.traverse(obj => {
    const upper = String(obj.name || '').toUpperCase();
    if (upper === 'HINGE_DOOR_FRONT' || upper === 'HINGE_DOOR_REAR_L' || upper === 'HINGE_DOOR_REAR_R') {
      hasBuiltInDoors = true;
    }
  });
  const rawFloor = Number(extras.floorOffsetY);
  const floorOffsetY = Number.isFinite(rawFloor) ? rawFloor : 0;
  const rawRailZ = Number(extras.railFaceZ);
  const railFaceZ = Number.isFinite(rawRailZ) && rawRailZ > 0 ? rawRailZ : 0.42;
  return { assetSpec, isV3, hasBuiltInDoors, floorOffsetY, railFaceZ };
}

interface RackGlbAssetProps {
  widthMm: number;
  depthMm: number;
  totalU: number;
  showDoor: boolean;
  isDoorOpen: boolean;
  onRackGlbLoaded?: (meta: RackGlbMetadata) => void;
}

const RackGlbAsset: React.FC<RackGlbAssetProps> = ({ widthMm, depthMm, totalU, showDoor, isDoorOpen, onRackGlbLoaded }) => {
  const { scene } = useGLTF(RACK_ASSET_URL);
  const { invalidate } = useThree();
  const { clonedScene, meta, doors } = useMemo(() => {
    const clone = scene.clone(true);
    const extracted = extractRackGlbMetadata(clone);
    const found: RackDoorNodes = {
      front: null,
      rearLeft: null,
      rearRight: null,
      frontBaseRotY: 0,
      rearLeftBaseRotY: 0,
      rearRightBaseRotY: 0,
    };
    clone.traverse(obj => {
      const upper = String(obj.name || '').toUpperCase();
      if (upper === 'HINGE_DOOR_FRONT') {
        found.front = obj;
        found.frontBaseRotY = obj.rotation.y;
      } else if (upper === 'HINGE_DOOR_REAR_L') {
        found.rearLeft = obj;
        found.rearLeftBaseRotY = obj.rotation.y;
      } else if (upper === 'HINGE_DOOR_REAR_R') {
        found.rearRight = obj;
        found.rearRightBaseRotY = obj.rotation.y;
      }
    });
    return { clonedScene: clone, meta: extracted, doors: found };
  }, [scene]);
  const onLoadedRef = useRef(onRackGlbLoaded);
  onLoadedRef.current = onRackGlbLoaded;
  useEffect(() => {
    onLoadedRef.current?.(meta);
  }, [meta]);
  useEffect(() => {
    if (!meta.hasBuiltInDoors) return;
    if (doors.front) doors.front.visible = showDoor;
    if (doors.rearLeft) doors.rearLeft.visible = showDoor;
    if (doors.rearRight) doors.rearRight.visible = showDoor;
    invalidate();
  }, [meta.hasBuiltInDoors, doors, showDoor, isDoorOpen, invalidate]);
  useFrame((state, delta) => {
    if (!meta.hasBuiltInDoors || !showDoor) return;
    const dt = Math.min(delta, 0.05);
    let moving = false;
    if (doors.front) {
      const target = doors.frontBaseRotY + (isDoorOpen ? -Math.PI * 0.58 : 0);
      if (Math.abs(doors.front.rotation.y - target) > 0.002) {
        doors.front.rotation.y = THREE.MathUtils.damp(doors.front.rotation.y, target, 7, dt);
        moving = true;
      }
    }
    if (doors.rearLeft) {
      const target = doors.rearLeftBaseRotY + (isDoorOpen ? Math.PI * 0.52 : 0);
      if (Math.abs(doors.rearLeft.rotation.y - target) > 0.002) {
        doors.rearLeft.rotation.y = THREE.MathUtils.damp(doors.rearLeft.rotation.y, target, 7, dt);
        moving = true;
      }
    }
    if (doors.rearRight) {
      const target = doors.rearRightBaseRotY + (isDoorOpen ? -Math.PI * 0.52 : 0);
      if (Math.abs(doors.rearRight.rotation.y - target) > 0.002) {
        doors.rearRight.rotation.y = THREE.MathUtils.damp(doors.rearRight.rotation.y, target, 7, dt);
        moving = true;
      }
    }
    if (moving) state.invalidate();
  });
  const widthScale = Math.max(0.1, widthMm / 600);
  const depthScale = Math.max(0.1, depthMm / 1000);
  const heightScale = Math.max(0.1, totalU / 42);
  // RackVision v2/v3.1 GLB is native glTF 2.0 Y-up, centered on X=0/Z=0, U1 bottom at Y=0.
  // Pure positive scale preserves outward normals and eliminates all depth/winding hacks.
  return ( <primitive object={clonedScene} position={[0, 0, 0]} rotation={[0, 0, 0]} scale={[10 * widthScale, 10 * heightScale, 10 * depthScale]} /> );
};

class RackGlbErrorBoundary extends React.Component<
  { fallback: React.ReactNode; children: React.ReactNode },
  { hasError: boolean }
> {
  state: { hasError: boolean } = { hasError: false };
  static getDerivedStateFromError(): { hasError: boolean } {
    return { hasError: true };
  }
  render() {
    return this.state.hasError ? this.props.fallback : this.props.children;
  }
}

/** Load the native Y-up RackVision v2/v3.1 cabinet GLB with procedural frame fallback. */
export const RackAssetFrame: React.FC<RackAssetFrameProps> = ({ onRackGlbLoaded, ...props }) => {
  const widthMm = props.widthMm ?? 600;
  const depthMm = props.depthMm ?? 1000;
  const totalU = props.totalU;
  const showDoor = props.showDoor ?? true;
  const isDoorOpen = props.isDoorOpen ?? true;
  const [hasBuiltInDoors, setHasBuiltInDoors] = useState(false);
  const handleLoaded = React.useCallback((meta: RackGlbMetadata) => {
    setHasBuiltInDoors(meta.hasBuiltInDoors);
    onRackGlbLoaded?.(meta);
  }, [onRackGlbLoaded]);
  const fallback = <RackFrame {...props} />;
  return (
    <RackGlbErrorBoundary fallback={fallback}>
      <React.Suspense fallback={fallback}>
        <RackGlbAsset
          widthMm={widthMm}
          depthMm={depthMm}
          totalU={totalU}
          showDoor={showDoor}
          isDoorOpen={isDoorOpen}
          onRackGlbLoaded={handleLoaded}
        />
        <RackFrame {...props} renderStructure={false} showDoor={showDoor && !hasBuiltInDoors} />
      </React.Suspense>
    </RackGlbErrorBoundary>
  );
};

useGLTF.preload(RACK_ASSET_URL);

