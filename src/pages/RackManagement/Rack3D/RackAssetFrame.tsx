import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { useFrame, useThree } from '@react-three/fiber';
import { useGLTF } from '@react-three/drei';
import { RackFrame, RackFrameProps } from './RackFrame';

export interface RackSpecDescriptor {
  assetKey: string;
  publicPath: string;
  defaultVersion: string;
  nativeTotalU: number;
  nativeWidthMm: number;
  nativeDepthMm: number;
  defaultRailFaceZ: number;
  isOpenFrame: boolean;
  hasDoors: boolean;
}

export const RACK_ASSET_SPECS: Record<string, RackSpecDescriptor> = {
  rack_42u_600x1000: {
    assetKey: 'rack_42u_600x1000',
    publicPath: '/assets/3d/rack_42u_600x1000.glb',
    defaultVersion: 'bcc5f2d3',
    nativeTotalU: 42,
    nativeWidthMm: 600,
    nativeDepthMm: 1000,
    defaultRailFaceZ: 0.42,
    isOpenFrame: false,
    hasDoors: true,
  },
  rack_42u_600x1200: {
    assetKey: 'rack_42u_600x1200',
    publicPath: '/assets/3d/rack_42u_600x1200.glb',
    defaultVersion: 'e7aaf3bf',
    nativeTotalU: 42,
    nativeWidthMm: 600,
    nativeDepthMm: 1200,
    defaultRailFaceZ: 0.51,
    isOpenFrame: false,
    hasDoors: true,
  },
  rack_42u_800x1000: {
    assetKey: 'rack_42u_800x1000',
    publicPath: '/assets/3d/rack_42u_800x1000.glb',
    defaultVersion: 'dd63a88e',
    nativeTotalU: 42,
    nativeWidthMm: 800,
    nativeDepthMm: 1000,
    defaultRailFaceZ: 0.42,
    isOpenFrame: false,
    hasDoors: true,
  },
  rack_42u_800x1200: {
    assetKey: 'rack_42u_800x1200',
    publicPath: '/assets/3d/rack_42u_800x1200.glb',
    defaultVersion: 'bae7bdf9',
    nativeTotalU: 42,
    nativeWidthMm: 800,
    nativeDepthMm: 1200,
    defaultRailFaceZ: 0.51,
    isOpenFrame: false,
    hasDoors: true,
  },
  rack_47u_600x1200: {
    assetKey: 'rack_47u_600x1200',
    publicPath: '/assets/3d/rack_47u_600x1200.glb',
    defaultVersion: 'c61d4d32',
    nativeTotalU: 47,
    nativeWidthMm: 600,
    nativeDepthMm: 1200,
    defaultRailFaceZ: 0.51,
    isOpenFrame: false,
    hasDoors: true,
  },
  rack_47u_800x1200: {
    assetKey: 'rack_47u_800x1200',
    publicPath: '/assets/3d/rack_47u_800x1200.glb',
    defaultVersion: 'c65d4fff',
    nativeTotalU: 47,
    nativeWidthMm: 800,
    nativeDepthMm: 1200,
    defaultRailFaceZ: 0.51,
    isOpenFrame: false,
    hasDoors: true,
  },
  rack_42u_open_frame: {
    assetKey: 'rack_42u_open_frame',
    publicPath: '/assets/3d/rack_42u_open_frame.glb',
    defaultVersion: 'b2ca0d77',
    nativeTotalU: 42,
    nativeWidthMm: 600,
    nativeDepthMm: 800,
    defaultRailFaceZ: 0.36,
    isOpenFrame: true,
    hasDoors: false,
  },
};

export interface ResolvedRackAssetSpec extends RackSpecDescriptor {
  url: string;
  version: string;
}

export function appendRackAssetVersion(url: string, version?: string | null): string {
  const trimmedUrl = String(url || '').trim();
  const trimmedVersion = String(version || '').trim();
  if (!trimmedUrl || !trimmedVersion) return trimmedUrl;
  if (/[?&]v=/.test(trimmedUrl)) return trimmedUrl;
  return `${trimmedUrl}${trimmedUrl.includes('?') ? '&' : '?'}v=${encodeURIComponent(trimmedVersion)}`;
}

export function isOpenFrameMountForm(mountForm?: string | null): boolean {
  const norm = String(mountForm || '').trim().toLowerCase();
  if (!norm) return false;
  return norm.includes('open') || norm.includes('开放');
}

export function resolveRackAssetSpec(params: {
  totalU?: number;
  widthMm?: number;
  depthMm?: number;
  mountForm?: string | null;
  isOpenFrame?: boolean;
  rackAssetUrl?: string | null;
  rackAssetVersion?: string | null;
}): ResolvedRackAssetSpec {
  const totalU = Number.isFinite(Number(params.totalU)) && Number(params.totalU) > 0 ? Number(params.totalU) : 42;
  const widthMm = Number.isFinite(Number(params.widthMm)) && Number(params.widthMm) > 0 ? Number(params.widthMm) : 600;
  const depthMm = Number.isFinite(Number(params.depthMm)) && Number(params.depthMm) > 0 ? Number(params.depthMm) : 1000;
  const explicitOpenFrame = params.isOpenFrame === true || isOpenFrameMountForm(params.mountForm);
  const inferredOpenFrame = params.isOpenFrame !== false && depthMm <= 850;
  let spec: RackSpecDescriptor;
  if (explicitOpenFrame || inferredOpenFrame) {
    spec = RACK_ASSET_SPECS.rack_42u_open_frame;
  } else if (totalU >= 45) {
    spec = widthMm >= 700 ? RACK_ASSET_SPECS.rack_47u_800x1200 : RACK_ASSET_SPECS.rack_47u_600x1200;
  } else if (widthMm >= 700) {
    spec = depthMm >= 1100 ? RACK_ASSET_SPECS.rack_42u_800x1200 : RACK_ASSET_SPECS.rack_42u_800x1000;
  } else {
    spec = depthMm >= 1100 ? RACK_ASSET_SPECS.rack_42u_600x1200 : RACK_ASSET_SPECS.rack_42u_600x1000;
  }
  const version = String(params.rackAssetVersion || '').trim() || spec.defaultVersion;
  const baseUrl = String(params.rackAssetUrl || '').trim() || spec.publicPath;
  return {
    ...spec,
    version,
    url: appendRackAssetVersion(baseUrl, version),
  };
}

export interface RackPdu0uAnchor {
  id: string;
  feed: 'A' | 'B';
  /** Anchor position in meters in GLB local space. */
  localPositionM: [number, number, number];
}

export interface RackGlbMetadata {
  assetSpec: string | null;
  assetKey: string | null;
  isV3: boolean;
  isOpenFrame: boolean;
  hasBuiltInDoors: boolean;
  floorOffsetY: number;
  railFaceZ: number;
  pdu0uAnchors: RackPdu0uAnchor[];
  hasRoofFanAnchor: boolean;
  hasCableDuctAnchors: boolean;
}

export interface RackAssetFrameProps extends RackFrameProps {
  mountForm?: string | null;
  isOpenFrame?: boolean;
  rackAssetUrl?: string | null;
  rackAssetVersion?: string | null;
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

export function extractRackGlbMetadata(
  scene: THREE.Object3D,
  fallbackSpec?: Pick<RackSpecDescriptor, 'assetKey' | 'isOpenFrame' | 'defaultRailFaceZ'>,
): RackGlbMetadata {
  const extras = readSceneExtras(scene);
  const rawSpec = extras.nexoraAssetSpec;
  const assetSpec = rawSpec != null ? String(rawSpec).trim() : null;
  const assetKey = typeof extras.assetKey === 'string' && extras.assetKey.trim()
    ? extras.assetKey.trim()
    : (fallbackSpec?.assetKey ?? null);
  const isV3 = Boolean(assetSpec && assetSpec.startsWith('3.'));
  let hasBuiltInDoors = false;
  let hasRoofFanAnchor = false;
  let hasCableDuctAnchors = false;
  const pdu0uAnchors: RackPdu0uAnchor[] = [];
  scene.updateMatrixWorld(true);
  const invRoot = new THREE.Matrix4().copy(scene.matrixWorld).invert();
  scene.traverse(obj => {
    const upper = String(obj.name || '').toUpperCase();
    const objExtras = readSceneExtras(obj);
    const slotKind = String(objExtras.slot_kind || '').trim().toLowerCase();
    if (upper === 'HINGE_DOOR_FRONT' || upper === 'HINGE_DOOR_REAR_L' || upper === 'HINGE_DOOR_REAR_R') {
      hasBuiltInDoors = true;
    } else if (slotKind === 'pdu_0u' || /^PDU_0U(?:_[A-Z0-9]+)?(?:_ANCHOR)?$/.test(upper) || /^SLOT_PDU_0U/.test(upper)) {
      const rel = new THREE.Vector3().setFromMatrixPosition(obj.matrixWorld).applyMatrix4(invRoot);
      const rawFeed = String(objExtras.feed_preference || objExtras.feed || '').toUpperCase();
      const feed: 'A' | 'B' = rawFeed === 'B' || /_B(?:_ANCHOR)?$/.test(upper) || (rawFeed !== 'A' && !/_A(?:_ANCHOR)?$/.test(upper) && rel.x > 0)
        ? 'B'
        : 'A';
      pdu0uAnchors.push({
        id: String(objExtras.slot_id || obj.name || `PDU_0U_${feed}`),
        feed,
        localPositionM: [rel.x, rel.y, rel.z],
      });
    } else if (slotKind === 'roof_fan' || upper.includes('ROOF_FAN')) {
      hasRoofFanAnchor = true;
    } else if (slotKind === 'cable_duct' || upper.includes('CABLE_DUCT')) {
      hasCableDuctAnchors = true;
    }
  });
  const isOpenFrame = extras.isOpenFrame === true
    || isOpenFrameMountForm(typeof extras.mountForm === 'string' ? extras.mountForm : null)
    || Boolean(assetKey && assetKey.includes('open_frame'))
    || Boolean(fallbackSpec?.isOpenFrame);
  const rawFloor = Number(extras.floorOffsetY);
  const floorOffsetY = Number.isFinite(rawFloor) ? rawFloor : 0;
  const rawRailZ = Number(extras.railFaceZ);
  const railFaceZ = Number.isFinite(rawRailZ) && rawRailZ > 0 ? rawRailZ : (fallbackSpec?.defaultRailFaceZ ?? 0.42);
  return {
    assetSpec,
    assetKey,
    isV3,
    isOpenFrame,
    hasBuiltInDoors: hasBuiltInDoors && !isOpenFrame,
    floorOffsetY,
    railFaceZ,
    pdu0uAnchors,
    hasRoofFanAnchor,
    hasCableDuctAnchors,
  };
}

interface RackGlbAssetProps {
  spec: ResolvedRackAssetSpec;
  widthMm: number;
  depthMm: number;
  totalU: number;
  showDoor: boolean;
  isDoorOpen: boolean;
  onRackGlbLoaded?: (meta: RackGlbMetadata) => void;
}

const RackGlbAsset: React.FC<RackGlbAssetProps> = ({ spec, widthMm, depthMm, totalU, showDoor, isDoorOpen, onRackGlbLoaded }) => {
  const { scene } = useGLTF(spec.url);
  const { invalidate } = useThree();
  const { clonedScene, meta, doors } = useMemo(() => {
    const clone = scene.clone(true);
    const extracted = extractRackGlbMetadata(clone, spec);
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
  }, [scene, spec]);
  const effectiveShowDoor = showDoor && !meta.isOpenFrame && spec.hasDoors;
  const onLoadedRef = useRef(onRackGlbLoaded);
  onLoadedRef.current = onRackGlbLoaded;
  useEffect(() => {
    onLoadedRef.current?.(meta);
  }, [meta]);
  useEffect(() => {
    if (doors.front) doors.front.visible = effectiveShowDoor;
    if (doors.rearLeft) doors.rearLeft.visible = effectiveShowDoor;
    if (doors.rearRight) doors.rearRight.visible = effectiveShowDoor;
    if (meta.hasBuiltInDoors || meta.isOpenFrame) invalidate();
  }, [meta.hasBuiltInDoors, meta.isOpenFrame, doors, effectiveShowDoor, isDoorOpen, invalidate]);
  useFrame((state, delta) => {
    if (!meta.hasBuiltInDoors || !effectiveShowDoor) return;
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
  const widthScale = Math.max(0.1, widthMm / spec.nativeWidthMm);
  const depthScale = Math.max(0.1, depthMm / spec.nativeDepthMm);
  const heightScale = Math.max(0.1, totalU / spec.nativeTotalU);
  // RackVision v2/v3.1 GLB is native glTF 2.0 Y-up, centered on X=0/Z=0, U1 bottom at Y=0.
  // Scaling relative to native spec dimensions keeps all 7 native specs at uniform [10, 10, 10].
  return ( <primitive object={clonedScene} position={[0, 0, 0]} rotation={[0, 0, 0]} scale={[10 * widthScale, 10 * heightScale, 10 * depthScale]} /> );
};

class RackGlbErrorBoundary extends React.Component<
  { resetKey: string; fallback: React.ReactNode; children: React.ReactNode },
  { hasError: boolean }
> {
  state: { hasError: boolean } = { hasError: false };
  static getDerivedStateFromError(): { hasError: boolean } {
    return { hasError: true };
  }
  componentDidUpdate(previousProps: { resetKey: string }) {
    if (previousProps.resetKey !== this.props.resetKey && this.state.hasError) {
      this.setState({ hasError: false });
    }
  }
  render() {
    return this.state.hasError ? this.props.fallback : this.props.children;
  }
}

/** Load the spec-matched native Y-up RackVision v3.1 cabinet GLB with procedural frame fallback. */
export const RackAssetFrame: React.FC<RackAssetFrameProps> = ({
  mountForm,
  isOpenFrame,
  rackAssetUrl,
  rackAssetVersion,
  onRackGlbLoaded,
  ...props
}) => {
  const widthMm = props.widthMm ?? 600;
  const depthMm = props.depthMm ?? 1000;
  const totalU = props.totalU;
  const showDoor = props.showDoor ?? true;
  const isDoorOpen = props.isDoorOpen ?? true;
  const spec = useMemo(
    () => resolveRackAssetSpec({ totalU, widthMm, depthMm, mountForm, isOpenFrame, rackAssetUrl, rackAssetVersion }),
    [totalU, widthMm, depthMm, mountForm, isOpenFrame, rackAssetUrl, rackAssetVersion],
  );
  const [hasBuiltInDoors, setHasBuiltInDoors] = useState(false);
  const handleLoaded = React.useCallback((meta: RackGlbMetadata) => {
    setHasBuiltInDoors(meta.hasBuiltInDoors);
    onRackGlbLoaded?.(meta);
  }, [onRackGlbLoaded]);
  const effectiveShowDoor = showDoor && spec.hasDoors;
  const fallback = <RackFrame {...props} showDoor={effectiveShowDoor} />;
  return (
    <RackGlbErrorBoundary resetKey={spec.url} fallback={fallback}>
      <React.Suspense fallback={fallback}>
        <RackGlbAsset
          spec={spec}
          widthMm={widthMm}
          depthMm={depthMm}
          totalU={totalU}
          showDoor={effectiveShowDoor}
          isDoorOpen={isDoorOpen}
          onRackGlbLoaded={handleLoaded}
        />
        <RackFrame {...props} renderStructure={false} showDoor={effectiveShowDoor && !hasBuiltInDoors} />
      </React.Suspense>
    </RackGlbErrorBoundary>
  );
};

useGLTF.preload(resolveRackAssetSpec({ totalU: 42, widthMm: 600, depthMm: 1000 }).url);

