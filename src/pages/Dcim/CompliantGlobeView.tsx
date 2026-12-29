import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { AlertTriangle, ArrowRight, Building2, Compass, Globe, Map as MapIcon, MapPin, Maximize2, Minimize2, RotateCcw, ShieldAlert, X, ZoomIn, ZoomOut } from 'lucide-react';
import { isWebGLAvailable } from '../RackManagement/Rack3D/utils/webgl';
import { MobileBottomSheet } from '../../components/ui/MobileBottomSheet';
import { useIsMobile } from '../../hooks/useIsMobile';
import {
  DEFAULT_GLOBE_RADIUS,
  GLOBE_CRS,
  clusterGlobeSites,
  computeFitGlobeDistance,
  computePerspectiveHorizonDot,
  isPointVisibleOnGlobe,
  layoutGlobeLabels,
  lonLatToSphereVec3,
  partitionGlobeSites,
  projectSpherePointToScreen,
  sphereVec3ToLonLat,
  type GlobeClusterNode,
  type GlobeLabelCandidate,
  type GlobeSiteHealthStatus,
  type GlobeSiteInput,
  type PlacedGlobeLabel,
} from './globeProjection';

export type { GlobeSiteHealthStatus, GlobeSiteInput };

export interface GlobeComplianceStatus {
  enabled: boolean;
  reason_code?: string | null;
  blocked_reasons?: string[] | null;
  map_id?: string | null;
  version?: string | null;
  approval_display?: string | null;
  coordinate_system?: string | null;
  projection?: string | null;
}

export interface GlobeViewState { cameraLon: number; cameraLat: number; cameraDistance: number; selectedClusterId: string | null;}

export interface CompliantGlobeViewProps {
  sites: GlobeSiteInput[];
  selectedSiteId?: string | null;
  complianceStatus: GlobeComplianceStatus | null | undefined;
  zh?: boolean;
  onSelectSite: (siteId: string) => void;
  onDrillToRooms: (siteId: string) => void;
  onFallbackTo2D: () => void;
  onRestoreState?: (state: GlobeViewState) => void;
  /**
   * Isolated dev/testing opt-in ONLY for rendering the boundary-free abstract matte sphere
   * without backend compliance release clearance. Production UI must leave this undefined/false.
   */
  allowAbstractPreview?: boolean;
  className?: string;
}

const DEFAULT_CAMERA_LON = 108;
const DEFAULT_CAMERA_LAT = 26;
const CAMERA_FOV = 38;
const MIN_CAMERA_DIST = 1.32;
const MAX_CAMERA_DIST = 5.8;
const MARKER_ALTITUDE = 1.012;
const NOOP_RAYCAST = () => {};

const HEALTH_META: Readonly<
  Record<
    GlobeSiteHealthStatus,
    { hex: number; css: string; badgeBg: string; badgeText: string; labelZh: string; labelEn: string }
  >
> = {
  critical: {hex: 0xf43f5e, css: '#f43f5e', badgeBg: 'bg-rose-500/15 border-rose-400/40', badgeText: 'text-rose-200', labelZh: '严重', labelEn: 'Critical',},
  warning: {hex: 0xf59e0b, css: '#f59e0b', badgeBg: 'bg-amber-500/15 border-amber-400/40', badgeText: 'text-amber-200', labelZh: '告警', labelEn: 'Warning',},
  normal: {hex: 0x22c55e, css: '#22c55e', badgeBg: 'bg-emerald-500/15 border-emerald-400/40', badgeText: 'text-emerald-200', labelZh: '正常', labelEn: 'Normal',},
  maintenance: {hex: 0x38bdf8, css: '#38bdf8', badgeBg: 'bg-sky-500/15 border-sky-400/40', badgeText: 'text-sky-200', labelZh: '维护', labelEn: 'Maint',},
  unknown: {hex: 0x94a3b8, css: '#94a3b8', badgeBg: 'bg-slate-500/20 border-slate-400/30', badgeText: 'text-slate-300', labelZh: '未知', labelEn: 'Unknown',},
};

interface CameraTransition { startTime: number; durationMs: number; fromLon: number; fromLat: number; fromDist: number; toLon: number; toLat: number; toDist: number;}

interface ProjectedLabelVisual extends PlacedGlobeLabel { healthStatus: GlobeSiteHealthStatus; siteCount: number; isCluster: boolean;}

function buildGraticuleGeometry(
  radius: number,
  majorOnly: boolean,
): THREE.BufferGeometry {
  const positions: number[] = [];
  const pushSegment = (lon1: number, lat1: number, lon2: number, lat2: number) => {
    const a = lonLatToSphereVec3(lon1, lat1, radius);
    const b = lonLatToSphereVec3(lon2, lat2, radius);
    positions.push(a.x, a.y, a.z, b.x, b.y, b.z);
  };
  const latLines = majorOnly ? [0] : [-60, -30, 30, 60];
  for (const lat of latLines) {
    for (let lon = -180; lon < 180; lon += 4) {
      pushSegment(lon, lat, lon + 4, lat);
    }
  }
  const lonLines = majorOnly ? [0] : [-150, -120, -90, -60, -30, 30, 60, 90, 120, 150, 180];
  for (const lon of lonLines) {
    for (let lat = -84; lat < 84; lat += 4) {
      pushSegment(lon, lat, lon, lat + 4);
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  return geometry;
}

function createRimAtmosphereMaterial(): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    side: THREE.BackSide,
    blending: THREE.AdditiveBlending,
    uniforms: {uColor: { value: new THREE.Color('#38bdf8') }, uIntensity: { value: 0.34 },},
    vertexShader: `
      varying vec3 vNormalWorld;
      varying vec3 vWorldPos;
      void main() {
        vec4 worldPos = modelMatrix * vec4(position, 1.0);
        vWorldPos = worldPos.xyz;
        vNormalWorld = normalize(mat3(modelMatrix) * normal);
        gl_Position = projectionMatrix * viewMatrix * worldPos;
      }
    `,
    fragmentShader: `
      uniform vec3 uColor;
      uniform float uIntensity;
      varying vec3 vNormalWorld;
      varying vec3 vWorldPos;
      void main() {
        vec3 viewDir = normalize(cameraPosition - vWorldPos);
        float ndotv = abs(dot(normalize(vNormalWorld), viewDir));
        float fresnel = pow(clamp(1.0 - ndotv, 0.0, 1.0), 3.1);
        gl_FragColor = vec4(uColor, fresnel * uIntensity);
      }
    `,
  });
}

function shortestLonDelta(fromLon: number, toLon: number): number {
  let delta = toLon - fromLon;
  while (delta > 180) delta -= 360;
  while (delta < -180) delta += 360;
  return delta;
}

function formatCoord(lon: number, lat: number): string {
  const ns = lat >= 0 ? 'N' : 'S';
  const ew = lon >= 0 ? 'E' : 'W';
  return `${Math.abs(lat).toFixed(2)}°${ns}, ${Math.abs(lon).toFixed(2)}°${ew}`;
}

export const CompliantGlobeView: React.FC<CompliantGlobeViewProps> = ({
  sites,
  selectedSiteId = null,
  complianceStatus,
  zh = true,
  onSelectSite,
  onDrillToRooms,
  onFallbackTo2D,
  onRestoreState,
  allowAbstractPreview = false,
  className = '',
}) => {
  const isMobile = useIsMobile();
  const isGateAllowed = Boolean(complianceStatus?.enabled) || Boolean(allowAbstractPreview);
  const webglSupported = useMemo(() => { if (!isGateAllowed) return false; return isWebGLAvailable(); }, [isGateAllowed]);
  const [contextLost, setContextLost] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [cameraDistanceBucket, setCameraDistanceBucket] = useState<number>(3.4);
  const [activeClusterId, setActiveClusterId] = useState<string | null>(null);
  const [hoveredClusterId, setHoveredClusterId] = useState<string | null>(null);
  const [placedLabels, setPlacedLabels] = useState<ProjectedLabelVisual[]>([]);
  const [viewportSize, setViewportSize] = useState<{ width: number; height: number }>({ width: 0, height: 0, });
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const mountRef = useRef<HTMLDivElement | null>(null);
  // Mutable Three.js scene state held outside React render cycle for 60fps performance
  const threeRef = useRef<{
    renderer: THREE.WebGLRenderer;
    scene: THREE.Scene;
    camera: THREE.PerspectiveCamera;
    controls: OrbitControls;
    globeMesh: THREE.Mesh;
    markerMesh: THREE.InstancedMesh;
    markerCapacity: number;
    selectionRing: THREE.Mesh;
    visibleFlags: Uint8Array;
    transition: CameraTransition | null;
    defaultFitDist: number;
    labelSignature: string;
    lastDistBucket: number;
  } | null>(null);
  const partitioned = useMemo(() => partitionGlobeSites(sites), [sites]);
  const clusterResult = useMemo( () => clusterGlobeSites(sites, cameraDistanceBucket, { selectedSiteId, zh, }), [sites, cameraDistanceBucket, selectedSiteId, zh], );
  const clustersRef = useRef<GlobeClusterNode[]>(clusterResult.clusters);
  clustersRef.current = clusterResult.clusters;
  const activeClusterIdRef = useRef<string | null>(activeClusterId);
  activeClusterIdRef.current = activeClusterId;
  const hoveredClusterIdRef = useRef<string | null>(hoveredClusterId);
  hoveredClusterIdRef.current = hoveredClusterId;
  const onSelectSiteRef = useRef(onSelectSite);
  onSelectSiteRef.current = onSelectSite;
  const onRestoreStateRef = useRef(onRestoreState);
  onRestoreStateRef.current = onRestoreState;
  const activeCluster = useMemo(() => {
    if (activeClusterId) {
      const exact = clusterResult.clusters.find((c) => c.id === activeClusterId);
      if (exact) return exact;
    }
    if (selectedSiteId) {
      return clusterResult.clusters.find((c) => c.containsSelectedSite) ?? null;
    }
    return null;
  }, [activeClusterId, clusterResult.clusters, selectedSiteId]);
  const startCameraFocus = useCallback((lon: number, lat: number, targetDist?: number) => {
    const state = threeRef.current;
    if (!state) return;
    const curPos = state.camera.position;
    const curDist = curPos.length();
    const curGeo = sphereVec3ToLonLat({ x: curPos.x, y: curPos.y, z: curPos.z });
    state.transition = {
      startTime: performance.now(),
      durationMs: 520,
      fromLon: curGeo.lon,
      fromLat: curGeo.lat,
      fromDist: curDist,
      toLon: lon,
      toLat: Math.max(-82, Math.min(82, lat)),
      toDist: Math.max( MIN_CAMERA_DIST, Math.min(MAX_CAMERA_DIST, targetDist ?? Math.min(curDist, 2.35)),),
    };
  }, []);
  const handleResetView = useCallback(() => {
    const state = threeRef.current;
    if (!state) return;
    setActiveClusterId(null);
    startCameraFocus(DEFAULT_CAMERA_LON, DEFAULT_CAMERA_LAT, state.defaultFitDist);
    onRestoreStateRef.current?.({ cameraLon: DEFAULT_CAMERA_LON, cameraLat: DEFAULT_CAMERA_LAT, cameraDistance: state.defaultFitDist, selectedClusterId: null, });
  }, [startCameraFocus]);
  const handleStepZoom = useCallback((factor: number) => {
    const state = threeRef.current;
    if (!state) return;
    const curPos = state.camera.position;
    const curDist = curPos.length();
    const curGeo = sphereVec3ToLonLat({ x: curPos.x, y: curPos.y, z: curPos.z });
    const nextDist = Math.max(MIN_CAMERA_DIST, Math.min(MAX_CAMERA_DIST, curDist * factor));
    startCameraFocus(curGeo.lon, curGeo.lat, nextDist);
  }, [startCameraFocus]);
  const handleToggleFullscreen = useCallback(async () => {
    const el = wrapperRef.current;
    if (!el) return;
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen();
      } else if (el.requestFullscreen) {
        await el.requestFullscreen();
      } else {
        setIsFullscreen((prev) => !prev);
      }
    } catch {
      setIsFullscreen((prev) => !prev);
    }
  }, []);
  useEffect(() => {
    const onFsChange = () => { setIsFullscreen(Boolean(document.fullscreenElement)); };
    document.addEventListener('fullscreenchange', onFsChange);
    return () => document.removeEventListener('fullscreenchange', onFsChange);
  }, []);
  // Focus smoothly when external selectedSiteId changes
  useEffect(() => {
    if (!selectedSiteId || !isGateAllowed || !webglSupported) return;
    const match = partitioned.located.find((s) => s.id === selectedSiteId);
    if (!match) return;
    startCameraFocus(match.lon, match.lat, 2.25);
  }, [selectedSiteId, partitioned.located, isGateAllowed, webglSupported, startCameraFocus]);
  // Mount Three.js scene strictly after compliance gate & WebGL capability checks pass
  useEffect(() => {
    if (!isGateAllowed || !webglSupported || contextLost) return;
    const container = mountRef.current;
    if (!container) return;
    const initWidth = Math.max(container.clientWidth, 320);
    const initHeight = Math.max(container.clientHeight, 260);
    setViewportSize({ width: initWidth, height: initHeight });
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(CAMERA_FOV, initWidth / initHeight, 0.08, 40);
    const defaultFitDist = computeFitGlobeDistance( CAMERA_FOV, initWidth / initHeight, DEFAULT_GLOBE_RADIUS, 1.24, );
    const initPos = lonLatToSphereVec3(DEFAULT_CAMERA_LON, DEFAULT_CAMERA_LAT, defaultFitDist);
    camera.position.set(initPos.x, initPos.y, initPos.z);
    camera.lookAt(0, 0, 0);
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance', });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(initWidth, initHeight, false);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.0;
    renderer.domElement.style.width = '100%';
    renderer.domElement.style.height = '100%';
    renderer.domElement.style.display = 'block';
    container.appendChild(renderer.domElement);
    // Balanced low-glare studio lights (DCIM-013)
    const ambient = new THREE.AmbientLight(0xbcd6f6, 1.15);
    const hemi = new THREE.HemisphereLight(0xcbe2fc, 0x071326, 0.85);
    const keyLight = new THREE.DirectionalLight(0xe4f0ff, 0.55);
    keyLight.position.set(3.5, 4.2, 3.0);
    const fillLight = new THREE.DirectionalLight(0x60a5fa, 0.22);
    fillLight.position.set(-4.0, -2.0, -3.0);
    scene.add(ambient, hemi, keyLight, fillLight);
    // Boundary-free matte deep-blue abstract sphere (roughness >= 0.85, zero unverified map textures)
    const globeGeo = new THREE.SphereGeometry(DEFAULT_GLOBE_RADIUS, 72, 48);
    const globeMat = new THREE.MeshStandardMaterial({ color: 0x0f2544, roughness: 0.9, metalness: 0.04, emissive: 0x071528, emissiveIntensity: 0.35, });
    const globeMesh = new THREE.Mesh(globeGeo, globeMat);
    scene.add(globeMesh);
    // Subtle procedural WGS84 latitude/longitude graticule (non-raycasting)
    const minorGratGeo = buildGraticuleGeometry(DEFAULT_GLOBE_RADIUS * 1.0025, false);
    const minorGratMat = new THREE.LineBasicMaterial({ color: 0x60a5fa, transparent: true, opacity: 0.16, depthWrite: false, });
    const minorGrat = new THREE.LineSegments(minorGratGeo, minorGratMat);
    minorGrat.raycast = NOOP_RAYCAST;
    scene.add(minorGrat);
    const majorGratGeo = buildGraticuleGeometry(DEFAULT_GLOBE_RADIUS * 1.003, true);
    const majorGratMat = new THREE.LineBasicMaterial({ color: 0x93c5fd, transparent: true, opacity: 0.3, depthWrite: false, });
    const majorGrat = new THREE.LineSegments(majorGratGeo, majorGratMat);
    majorGrat.raycast = NOOP_RAYCAST;
    scene.add(majorGrat);
    // Subtle rim Fresnel / atmosphere glow without glare (non-raycasting)
    const rimGeo = new THREE.SphereGeometry(DEFAULT_GLOBE_RADIUS * 1.045, 56, 40);
    const rimMat = createRimAtmosphereMaterial();
    const rimMesh = new THREE.Mesh(rimGeo, rimMat);
    rimMesh.raycast = NOOP_RAYCAST;
    scene.add(rimMesh);
    // InstancedMesh for up to 3,000+ site/cluster markers
    const initialCapacity = Math.max(64, clustersRef.current.length);
    const markerGeo = new THREE.SphereGeometry(0.0155, 12, 10);
    const markerMat = new THREE.MeshBasicMaterial({ color: 0xffffff });
    const markerMesh = new THREE.InstancedMesh(markerGeo, markerMat, initialCapacity);
    markerMesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    markerMesh.frustumCulled = false;
    scene.add(markerMesh);
    // Tangent selection / hover highlight ring
    const ringGeo = new THREE.RingGeometry(0.022, 0.031, 24);
    const ringMat = new THREE.MeshBasicMaterial({ color: 0x38bdf8, side: THREE.DoubleSide, transparent: true, opacity: 0.92, depthWrite: false, });
    const selectionRing = new THREE.Mesh(ringGeo, ringMat);
    selectionRing.visible = false;
    selectionRing.raycast = NOOP_RAYCAST;
    scene.add(selectionRing);
    // OrbitControls — autoRotate OFF by default (DCIM-013)
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.enablePan = false;
    controls.autoRotate = false;
    controls.minDistance = MIN_CAMERA_DIST;
    controls.maxDistance = MAX_CAMERA_DIST;
    controls.rotateSpeed = 0.62;
    controls.zoomSpeed = 0.85;
    const state = {
      renderer,
      scene,
      camera,
      controls,
      globeMesh,
      markerMesh,
      markerCapacity: initialCapacity,
      selectionRing,
      visibleFlags: new Uint8Array(initialCapacity),
      transition: null as CameraTransition | null,
      defaultFitDist,
      labelSignature: '',
      lastDistBucket: Math.round(defaultFitDist * 10) / 10,
    };
    threeRef.current = state;
    setCameraDistanceBucket(state.lastDistBucket);
    const onControlStart = () => {
      // User drag/zoom immediately cancels programmatic focus animation
      state.transition = null;
    };
    const onControlEnd = () => {
      const p = camera.position;
      const dist = p.length();
      const geo = sphereVec3ToLonLat({ x: p.x, y: p.y, z: p.z });
      onRestoreStateRef.current?.({
        cameraLon: Number(geo.lon.toFixed(3)),
        cameraLat: Number(geo.lat.toFixed(3)),
        cameraDistance: Number(dist.toFixed(3)),
        selectedClusterId: activeClusterIdRef.current,
      });
    };
    controls.addEventListener('start', onControlStart);
    controls.addEventListener('end', onControlEnd);
    // WebGL context loss fails closed cleanly
    const onContextLost = (ev: Event) => { ev.preventDefault(); setContextLost(true); };
    renderer.domElement.addEventListener('webglcontextlost', onContextLost, false);
    // Raycasting helpers (strict backface culling + globe occlusion guard — T47)
    const raycaster = new THREE.Raycaster();
    const pointerNdc = new THREE.Vector2();
    let pointerDownX = 0;
    let pointerDownY = 0;
    const pickVisibleCluster = (clientX: number, clientY: number): GlobeClusterNode | null => {
      const rect = renderer.domElement.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return null;
      pointerNdc.x = ((clientX - rect.left) / rect.width) * 2 - 1;
      pointerNdc.y = -((clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointerNdc, camera);
      const markerHits = raycaster.intersectObject(state.markerMesh, false);
      if (markerHits.length === 0) return null;
      const globeHits = raycaster.intersectObject(globeMesh, false);
      const globeHitDist = globeHits.length > 0 ? globeHits[0].distance : Infinity;
      const camPos = camera.position;
      const horizonDot = computePerspectiveHorizonDot(camPos.length(), DEFAULT_GLOBE_RADIUS, 0.03);
      const currentClusters = clustersRef.current;
      for (let i = 0; i < markerHits.length; i += 1) {
        const hit = markerHits[i];
        const idx = hit.instanceId;
        if (idx === undefined || idx < 0 || idx >= currentClusters.length) continue;
        if (state.visibleFlags[idx] !== 1) continue;
        // Reject any marker behind the opaque globe surface
        if (hit.distance > globeHitDist + 0.03) continue;
        const cluster = currentClusters[idx];
        if (!isPointVisibleOnGlobe(cluster.normal, camPos, horizonDot)) continue;
        return cluster;
      }
      return null;
    };
    const onPointerDown = (ev: PointerEvent) => { pointerDownX = ev.clientX; pointerDownY = ev.clientY; };
    const onPointerUp = (ev: PointerEvent) => {
      const moveDist = Math.hypot(ev.clientX - pointerDownX, ev.clientY - pointerDownY);
      if (moveDist > 6) return; // Dragging globe, not clicking
      const hitCluster = pickVisibleCluster(ev.clientX, ev.clientY);
      if (!hitCluster) return;
      setActiveClusterId(hitCluster.id);
      if (hitCluster.siteCount === 1) {
        onSelectSiteRef.current(hitCluster.sites[0].id);
      }
      const curDist = camera.position.length();
      const targetDist = hitCluster.isCluster ? Math.max(1.62, Math.min(curDist * 0.72, 2.15)) : Math.min(curDist, 2.2);
      const curGeo = sphereVec3ToLonLat({ x: camera.position.x, y: camera.position.y, z: camera.position.z, });
      state.transition = {
        startTime: performance.now(),
        durationMs: 480,
        fromLon: curGeo.lon,
        fromLat: curGeo.lat,
        fromDist: curDist,
        toLon: hitCluster.lon,
        toLat: Math.max(-82, Math.min(82, hitCluster.lat)),
        toDist: targetDist,
      };
    };
    let lastHoverCheck = 0;
    const onPointerMove = (ev: PointerEvent) => {
      const now = performance.now();
      if (now - lastHoverCheck < 45) return;
      lastHoverCheck = now;
      const hitCluster = pickVisibleCluster(ev.clientX, ev.clientY);
      const nextId = hitCluster ? hitCluster.id : null;
      renderer.domElement.style.cursor = nextId ? 'pointer' : 'grab';
      if (nextId !== hoveredClusterIdRef.current) {
        setHoveredClusterId(nextId);
      }
    };
    renderer.domElement.addEventListener('pointerdown', onPointerDown);
    renderer.domElement.addEventListener('pointerup', onPointerUp);
    renderer.domElement.addEventListener('pointermove', onPointerMove);
    // Responsive ResizeObserver
    const resizeObserver = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      const w = Math.max(Math.floor(entry.contentRect.width), 240);
      const h = Math.max(Math.floor(entry.contentRect.height), 220);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h, false);
      state.defaultFitDist = computeFitGlobeDistance(CAMERA_FOV, w / h, DEFAULT_GLOBE_RADIUS, 1.24);
      setViewportSize({ width: w, height: h });
    });
    resizeObserver.observe(container);
    // Pre-allocated scratch objects to guarantee zero GC pressure in the render loop
    const dummyMatrix = new THREE.Matrix4();
    const zeroMatrix = new THREE.Matrix4().makeScale(0, 0, 0);
    const scratchPos = new THREE.Vector3();
    const scratchScale = new THREE.Vector3();
    const scratchQuat = new THREE.Quaternion();
    const scratchColor = new THREE.Color();
    const vpMatrix = new THREE.Matrix4();
    const zAxis = new THREE.Vector3(0, 0, 1);
    const scratchNormal = new THREE.Vector3();
    let rafId = 0;
    let disposed = false;
    const ensureMarkerCapacity = (needed: number) => {
      if (needed <= state.markerCapacity) return;
      const nextCap = Math.max(needed, state.markerCapacity * 2);
      scene.remove(state.markerMesh);
      state.markerMesh.dispose();
      const nextMesh = new THREE.InstancedMesh(markerGeo, markerMat, nextCap);
      nextMesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      nextMesh.frustumCulled = false;
      scene.add(nextMesh);
      state.markerMesh = nextMesh;
      state.markerCapacity = nextCap;
      state.visibleFlags = new Uint8Array(nextCap);
    };
    let lastFrameSig = '';
    const animate = () => {
      if (disposed) return;
      rafId = window.requestAnimationFrame(animate);
      // Smooth cubic-out spherical camera transition
      let isTransitioning = false;
      if (state.transition) {
        isTransitioning = true;
        const tr = state.transition;
        const rawT = (performance.now() - tr.startTime) / tr.durationMs;
        const t = Math.min(1, Math.max(0, rawT));
        const eased = 1 - Math.pow(1 - t, 3);
        const lon = tr.fromLon + shortestLonDelta(tr.fromLon, tr.toLon) * eased;
        const lat = tr.fromLat + (tr.toLat - tr.fromLat) * eased;
        const dist = tr.fromDist + (tr.toDist - tr.fromDist) * eased;
        const pos = lonLatToSphereVec3(lon, lat, dist);
        camera.position.set(pos.x, pos.y, pos.z);
        camera.lookAt(0, 0, 0);
        if (t >= 1) {
          state.transition = null;
        }
      }
      controls.update();
      camera.updateMatrixWorld();
      const clusters = clustersRef.current;
      const frameSig = [
        camera.position.x.toFixed(4),
        camera.position.y.toFixed(4),
        camera.position.z.toFixed(4),
        clusters.length,
        activeClusterIdRef.current || '',
        hoveredClusterIdRef.current || '',
        renderer.domElement.clientWidth,
        renderer.domElement.clientHeight,
      ].join('|');
      if (!isTransitioning && !controls.autoRotate && frameSig === lastFrameSig) {
        return;
      }
      lastFrameSig = frameSig;
      const camDist = camera.position.length();
      const quantDist = Math.round(camDist * 5) / 5; // 0.2-unit bucket prevents clustering thrash
      if (Math.abs(quantDist - state.lastDistBucket) >= 0.2) {
        state.lastDistBucket = quantDist;
        setCameraDistanceBucket(quantDist);
      }
      ensureMarkerCapacity(clusters.length);
      state.markerMesh.count = clusters.length;
      const horizonDot = computePerspectiveHorizonDot(camDist, DEFAULT_GLOBE_RADIUS, 0.03);
      vpMatrix.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
      const vpWidth = renderer.domElement.clientWidth || initWidth;
      const vpHeight = renderer.domElement.clientHeight || initHeight;
      const labelCandidates: GlobeLabelCandidate[] = [];
      const clusterById = new Map<string, GlobeClusterNode>();
      let highlightedCluster: GlobeClusterNode | null = null;
      for (let i = 0; i < clusters.length; i += 1) {
        const c = clusters[i];
        const visible = isPointVisibleOnGlobe(c.normal, camera.position, horizonDot);
        state.visibleFlags[i] = visible ? 1 : 0;
        if (!visible) {
          state.markerMesh.setMatrixAt(i, zeroMatrix);
          continue;
        }
        const isSelected = c.containsSelectedSite || c.id === activeClusterIdRef.current;
        const isHovered = c.id === hoveredClusterIdRef.current;
        if (isSelected || (!highlightedCluster && isHovered)) {
          highlightedCluster = c;
        }
        const baseScale = c.isCluster ? Math.min(1.65, 1.08 + Math.log10(c.siteCount + 1) * 0.42) : 0.96;
        const finalScale = baseScale * (isSelected ? 1.35 : isHovered ? 1.2 : 1.0);
        scratchPos.set( c.normal.x * MARKER_ALTITUDE, c.normal.y * MARKER_ALTITUDE, c.normal.z * MARKER_ALTITUDE,);
        scratchScale.setScalar(finalScale);
        dummyMatrix.compose(scratchPos, scratchQuat, scratchScale);
        state.markerMesh.setMatrixAt(i, dummyMatrix);
        const healthHex = (HEALTH_META[c.healthStatus] ?? HEALTH_META.unknown).hex;
        scratchColor.setHex(healthHex);
        state.markerMesh.setColorAt(i, scratchColor);
        const sp = projectSpherePointToScreen(
          {x: c.normal.x * MARKER_ALTITUDE, y: c.normal.y * MARKER_ALTITUDE, z: c.normal.z * MARKER_ALTITUDE,},
          vpMatrix.elements,
          vpWidth,
          vpHeight,
        );
        if (sp.inFrustum) {
          clusterById.set(c.id, c);
          labelCandidates.push({
            id: c.id,
            text: c.shortLabel,
            anchorX: sp.x,
            anchorY: sp.y,
            markerRadius: c.isCluster ? 10 : 7,
            siteCount: c.siteCount,
            healthStatus: c.healthStatus,
            isSelected,
            isHovered,
          });
        }
      }
      state.markerMesh.instanceMatrix.needsUpdate = true;
      if (state.markerMesh.instanceColor) {
        state.markerMesh.instanceColor.needsUpdate = true;
      }
      // Orient tangent selection/hover highlight ring
      if (highlightedCluster) {
        scratchNormal.set( highlightedCluster.normal.x, highlightedCluster.normal.y, highlightedCluster.normal.z,);
        selectionRing.position.copy(scratchNormal).multiplyScalar(DEFAULT_GLOBE_RADIUS * 1.007);
        selectionRing.quaternion.setFromUnitVectors(zAxis, scratchNormal);
        selectionRing.visible = true;
      } else {
        selectionRing.visible = false;
      }
      renderer.render(scene, camera);
      // Update collision-avoided labels only when screen positions change meaningfully
      const nextPlaced = layoutGlobeLabels(labelCandidates, { viewportWidth: vpWidth, viewportHeight: vpHeight, maxLabels: 24, gap: 6, });
      let sig = `${nextPlaced.length}`;
      for (let i = 0; i < nextPlaced.length; i += 1) {
        const l = nextPlaced[i];
        sig += `|${l.id}:${Math.round(l.x / 2)},${Math.round(l.y / 2)},${l.isSelected ? 1 : 0}${l.isHovered ? 1 : 0}`;
      }
      if (sig !== state.labelSignature) {
        state.labelSignature = sig;
        const visuals: ProjectedLabelVisual[] = nextPlaced.map((l) => {
          const cluster = clusterById.get(l.id);
          return { ...l, healthStatus: cluster?.healthStatus ?? 'unknown', siteCount: cluster?.siteCount ?? 1, isCluster: cluster?.isCluster ?? false, };
        });
        setPlacedLabels(visuals);
      }
    };
    rafId = window.requestAnimationFrame(animate);
    // Full deterministic GPU / DOM / listener cleanup on unmount (T55)
    return () => {
      disposed = true;
      window.cancelAnimationFrame(rafId);
      resizeObserver.disconnect();
      controls.removeEventListener('start', onControlStart);
      controls.removeEventListener('end', onControlEnd);
      controls.dispose();
      renderer.domElement.removeEventListener('webglcontextlost', onContextLost, false);
      renderer.domElement.removeEventListener('pointerdown', onPointerDown);
      renderer.domElement.removeEventListener('pointerup', onPointerUp);
      renderer.domElement.removeEventListener('pointermove', onPointerMove);
      scene.traverse((obj) => {
        if (obj instanceof THREE.Mesh || obj instanceof THREE.LineSegments || obj instanceof THREE.InstancedMesh) {
          obj.geometry?.dispose();
          const mat = obj.material;
          if (Array.isArray(mat)) {
            mat.forEach((m) => m.dispose());
          } else if (mat) {
            mat.dispose();
          }
        }
      });
      state.markerMesh.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement);
      }
      threeRef.current = null;
    };
  }, [isGateAllowed, webglSupported, contextLost]);
  // Compliance Gate Fail-Closed Panel (never bypassed!)
  if (!isGateAllowed) {
    const blockedReasons =
      complianceStatus?.blocked_reasons && complianceStatus.blocked_reasons.length > 0
        ? complianceStatus.blocked_reasons
        : [zh ? '未获取到已审批通过且在有效期内的全球 3D 地球仪合规发布凭证' : 'No approved and active global 3D globe compliance release record is available',];
    return (
      <div
        className={`flex min-h-[420px] flex-col items-center justify-center rounded-xl border border-amber-200/80 bg-gradient-to-b from-slate-50 to-slate-100/80 p-8 text-center dark:border-amber-900/50 dark:from-slate-900 dark:to-slate-950 ${className}`}
        data-testid="globe-compliance-blocked"
      >
        <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-amber-100 text-amber-700 dark:bg-amber-950/70 dark:text-amber-400">
          <ShieldAlert className="h-6 w-6" />
        </div>
        <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100"> {zh ? '3D 地球仪视图已按合规门禁停用' : '3D Globe View Disabled by Compliance Gate'} </h3>
        <p className="mt-1.5 max-w-lg text-xs text-slate-600 dark:text-slate-400">
          {zh
            ? '依据地图合规发布策略，3D 地球仪仅在后端合规注册中心校验通过（含审批依据、授权证明、完整性校验与有效期）后启用。'
            : 'Per map compliance release policy, the 3D Globe activates only after server-side compliance registry verification succeeds.'}
        </p>
        {complianceStatus?.reason_code && (
          <span className="mt-3 inline-flex items-center rounded-md border border-amber-300/80 bg-amber-50 px-2.5 py-0.5 font-mono text-[11px] font-medium text-amber-800 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-300">
            {complianceStatus.reason_code}
          </span>
        )}
        <ul className="mt-4 max-w-lg space-y-1.5 rounded-lg border border-slate-200/90 bg-white/85 px-4 py-3 text-left text-xs text-slate-700 dark:border-slate-800 dark:bg-slate-900/80 dark:text-slate-300">
          {blockedReasons.map((reason, idx) => (
            <li key={`${idx}-${reason}`} className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-500" />
              <span>{reason}</span>
            </li>
          ))}
        </ul>
        <button
          type="button"
          onClick={onFallbackTo2D}
          className="mt-5 inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-xs font-medium text-white shadow-sm transition hover:bg-blue-700"
        >
          <MapIcon className="h-4 w-4" />
          <span>{zh ? '切换至合规 2D 地图' : 'Switch to Compliant 2D Map'}</span>
        </button>
      </div>
    );
  }
  // WebGL Unavailable / Context Lost Fail-Closed Panel
  if (!webglSupported || contextLost) {
    return (
      <div
        className={`flex min-h-[420px] flex-col items-center justify-center rounded-xl border border-slate-200 bg-slate-50 p-8 text-center dark:border-slate-800 dark:bg-slate-900 ${className}`}
        data-testid="globe-webgl-fallback"
      >
        <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
          <Globe className="h-6 w-6" />
        </div>
        <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
          {contextLost
            ? zh
              ? 'WebGL 渲染上下文已中断'
              : 'WebGL Rendering Context Lost'
            : zh
              ? '当前浏览器环境不支持 WebGL 3D 渲染'
              : 'WebGL 3D Rendering Is Unavailable'}
        </h3>
        <p className="mt-1.5 max-w-md text-xs text-slate-600 dark:text-slate-400">
          {zh
            ? '系统已自动安全回退，您可以立即切换至 2D 站点地图继续查看全球/区域机房分布。'
            : 'The globe failed closed safely. Switch to the 2D site map to continue browsing sites.'}
        </p>
        <button
          type="button"
          onClick={onFallbackTo2D}
          className="mt-5 inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-xs font-medium text-white shadow-sm transition hover:bg-blue-700"
        >
          <MapIcon className="h-4 w-4" />
          <span>{zh ? '切换至 2D 地图' : 'Switch to 2D Map'}</span>
        </button>
      </div>
    );
  }
  const approvalDisplay = complianceStatus?.approval_display?.trim() || null;
  const crsLabel = complianceStatus?.coordinate_system?.trim() || GLOBE_CRS;
  return (
    <div
      ref={wrapperRef}
      className={`relative flex flex-col overflow-hidden rounded-xl border border-slate-800/80 bg-[#071324] text-slate-100 shadow-sm ${
        isFullscreen ? 'fixed inset-0 z-50 h-[100dvh] w-screen rounded-none' : 'h-[420px] sm:h-[560px] w-full'
      } ${className}`}
      data-testid="compliant-globe-view"
    >
      {/* Top Compact Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/90 bg-slate-950/80 px-3.5 py-2 backdrop-blur">
        <div className="flex items-center gap-2.5 text-xs">
          <span className="inline-flex items-center gap-1.5 font-medium text-slate-100">
            <Globe className="h-4 w-4 text-sky-400" />
            {zh ? '3D 合规地球仪' : 'Compliant 3D Globe'}
          </span>
          <span className="rounded border border-slate-700/80 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300"> {crsLabel} </span>
          <span className="text-[11px] text-slate-400">
            {zh
              ? `已定位 ${clusterResult.locatedSiteCount} 站点 · 聚合节点 ${clusterResult.clusters.length}`
              : `${clusterResult.locatedSiteCount} located · ${clusterResult.clusters.length} nodes`}
          </span>
          {partitioned.unlocated.length > 0 && (
            <span className="inline-flex items-center gap-1 rounded border border-amber-500/35 bg-amber-500/10 px-1.5 py-0.5 text-[11px] text-amber-300">
              <AlertTriangle className="h-3 w-3" />
              {zh ? `未定位 ${partitioned.unlocated.length}` : `${partitioned.unlocated.length} unlocated`}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => handleStepZoom(0.78)}
            title={zh ? '放大' : 'Zoom In'}
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-slate-700/80 bg-slate-900/90 text-slate-200 transition hover:border-sky-500/60 hover:text-white md:h-7 md:w-7 md:min-h-0 md:min-w-0"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => handleStepZoom(1.28)}
            title={zh ? '缩小' : 'Zoom Out'}
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-slate-700/80 bg-slate-900/90 text-slate-200 transition hover:border-sky-500/60 hover:text-white md:h-7 md:w-7 md:min-h-0 md:min-w-0"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={handleResetView}
            title={zh ? '重置视角' : 'Reset View'}
            className="inline-flex min-h-[44px] items-center gap-1 rounded-md border border-slate-700/80 bg-slate-900/90 px-2.5 text-[11px] text-slate-200 transition hover:border-sky-500/60 hover:text-white md:h-7 md:min-h-0 md:px-2"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            <span>{zh ? '重置' : 'Reset'}</span>
          </button>
          <button
            type="button"
            onClick={handleToggleFullscreen}
            title={isFullscreen ? (zh ? '退出全屏' : 'Exit Fullscreen') : zh ? '全屏' : 'Fullscreen'}
            className="inline-flex min-h-[44px] items-center gap-1 rounded-md border border-slate-700/80 bg-slate-900/90 px-2.5 text-[11px] text-slate-200 transition hover:border-sky-500/60 hover:text-white md:h-7 md:min-h-0 md:px-2"
          >
            {isFullscreen ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
            <span>{isFullscreen ? (zh ? '退出全屏' : 'Exit') : zh ? '全屏' : 'Fullscreen'}</span>
          </button>
          <button
            type="button"
            onClick={onFallbackTo2D}
            className="inline-flex min-h-[44px] items-center gap-1 rounded-md border border-slate-700/80 bg-slate-900/90 px-2.5 text-[11px] text-sky-300 transition hover:border-sky-500/60 hover:text-sky-200 md:h-7 md:min-h-0 md:px-2"
          >
            <MapIcon className="h-3.5 w-3.5" />
            <span>{zh ? '2D 地图' : '2D Map'}</span>
          </button>
        </div>
      </div>
      {/* Main Viewport: 3D Canvas + Screen-Space Label Overlay + Non-Obstructive Side Panel */}
      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        <div className="relative min-w-0 flex-1 bg-[radial-gradient(ellipse_at_center,_#0f2442_0%,_#081529_55%,_#040b17_100%)]">
          {/* WebGL Canvas Mount */}
          <div ref={mountRef} className="h-full w-full touch-none" />
          {/* Screen-Space Leader Lines + Collision-Avoided Label Pills */}
          {viewportSize.width > 0 && viewportSize.height > 0 && (
            <div className="pointer-events-none absolute inset-0 overflow-hidden">
              <svg
                className="h-full w-full"
                viewBox={`0 0 ${viewportSize.width} ${viewportSize.height}`}
                preserveAspectRatio="none"
              >
                {placedLabels.map((lbl) =>
                  lbl.needsLeaderLine ? (
                    <line
                      key={`line-${lbl.id}`}
                      x1={lbl.anchorX}
                      y1={lbl.anchorY}
                      x2={lbl.x}
                      y2={lbl.y}
                      stroke={lbl.isSelected ? '#38bdf8' : 'rgba(148, 163, 184, 0.5)'}
                      strokeWidth={lbl.isSelected ? 1.25 : 1}
                    />
                  ) : null,
                )}
              </svg>
              {placedLabels.map((lbl) => {
                const health = HEALTH_META[lbl.healthStatus] ?? HEALTH_META.unknown;
                return (
                  <button
                    key={lbl.id}
                    type="button"
                    onClick={() => {
                      const matched = clusterResult.clusters.find((c) => c.id === lbl.id);
                      if (!matched) return;
                      setActiveClusterId(matched.id);
                      if (matched.siteCount === 1) {
                        onSelectSite(matched.sites[0].id);
                      }
                      startCameraFocus( matched.lon, matched.lat, matched.isCluster ? 1.95 : 2.15,);
                    }}
                    style={{
                      left: `${lbl.x}px`,
                      top: `${lbl.y}px`,
                      transform: 'translate(-50%, -50%)',
                    }}
                    className={`pointer-events-auto absolute inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-medium shadow-md backdrop-blur-sm transition ${
                      lbl.isSelected
                        ? 'z-20 border-sky-400 bg-sky-950/90 text-sky-100 ring-1 ring-sky-400/50'
                        : lbl.isHovered
                          ? 'z-10 border-slate-400 bg-slate-900/95 text-white'
                          : 'border-slate-700/80 bg-slate-950/80 text-slate-200 hover:border-sky-400/70'
                    }`}
                  >
                    <span className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: health.css }} />
                    <span>{lbl.text}</span>
                  </button>
                );
              })}
            </div>
          )}
          {/* Bottom-Left Strict Compliance / Source Watermark (ONLY backend approval_display) */}
          <div className="pointer-events-none absolute bottom-2.5 left-3 flex flex-wrap items-center gap-2 text-[10px] text-slate-400">
            <span className="inline-flex items-center gap-1 rounded border border-slate-800/90 bg-slate-950/75 px-2 py-0.5 backdrop-blur">
              <Compass className="h-3 w-3 text-sky-400/80" />
              {approvalDisplay
                ? approvalDisplay
                : zh
                  ? '抽象合规预览球体（无底图/无国界数据）'
                  : 'Abstract Compliance Preview Sphere (No Map Data)'}
              {complianceStatus?.version ? ` · v${complianceStatus.version}` : ''}
            </span>
          </div>
        </div>
        {/* Non-Obstructive Right Cluster / Site List Card (bottom sheet on mobile) */}
        {activeCluster && isMobile && (
          <MobileBottomSheet
            open={Boolean(activeCluster)}
            onClose={() => setActiveClusterId(null)}
            title={activeCluster.shortLabel}
            subtitle={formatCoord(activeCluster.lon, activeCluster.lat)}
            closeLabel={zh ? '关闭站点卡片' : 'Close site panel'}
          >
            <div className="space-y-3">
              <div className="grid grid-cols-3 gap-1.5 text-center">
                <div className="min-w-0 rounded border border-slate-200/80 bg-slate-50 px-2 py-1.5 dark:border-slate-800 dark:bg-slate-900/90">
                  <div className="text-[10px] text-slate-500 dark:text-slate-400">{zh ? '站点' : 'Sites'}</div>
                  <div className="text-xs font-semibold tabular-nums">{activeCluster.siteCount}</div>
                </div>
                <div className="min-w-0 rounded border border-slate-200/80 bg-slate-50 px-2 py-1.5 dark:border-slate-800 dark:bg-slate-900/90">
                  <div className="text-[10px] text-slate-500 dark:text-slate-400">{zh ? '机柜' : 'Racks'}</div>
                  <div className="text-xs font-semibold tabular-nums">{activeCluster.rackCount}</div>
                </div>
                <div className="min-w-0 rounded border border-slate-200/80 bg-slate-50 px-2 py-1.5 dark:border-slate-800 dark:bg-slate-900/90">
                  <div className="text-[10px] text-slate-500 dark:text-slate-400">{zh ? 'U位占用' : 'U Util'}</div>
                  <div className="text-xs font-semibold tabular-nums">
                    {activeCluster.uUtilizationPct !== null ? `${activeCluster.uUtilizationPct}%` : '—'}
                  </div>
                </div>
              </div>
              <div className="space-y-2">
                {activeCluster.sites.map((item) => {
                  const hMeta = HEALTH_META[item.healthStatus] ?? HEALTH_META.unknown;
                  const isSelected = selectedSiteId === item.id;
                  const uPct =
                    item.totalU > 0 ? `${Math.round((item.usedU / item.totalU) * 1000) / 10}%` : '—';
                  return (
                    <div
                      key={item.id}
                      onClick={() => onSelectSite(item.id)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onSelectSite(item.id);
                        }
                      }}
                      className={`cursor-pointer rounded-lg border p-2.5 transition ${
                        isSelected
                          ? 'border-sky-500/80 bg-sky-50 dark:bg-sky-950/50'
                          : 'border-slate-200 dark:border-slate-800'
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="truncate text-xs font-medium">{item.name}</div>
                          <div className="mt-0.5 font-mono text-[10px] text-slate-500">{formatCoord(item.lon, item.lat)}</div>
                        </div>
                        <span className={`shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-medium ${hMeta.badgeBg} ${hMeta.badgeText}`}>
                          {zh ? hMeta.labelZh : hMeta.labelEn}
                        </span>
                      </div>
                      <div className="mt-2 flex items-center justify-between gap-2 text-[11px] text-slate-500">
                        <span className="inline-flex min-w-0 items-center gap-1 truncate">
                          <Building2 className="h-3 w-3 shrink-0" />
                          {zh ? `${item.rackCount} 柜 · U占用 ${uPct}` : `${item.rackCount} racks · U ${uPct}`}
                        </span>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onSelectSite(item.id);
                            onDrillToRooms(item.id);
                          }}
                          className="inline-flex min-h-[44px] shrink-0 items-center gap-1 rounded-lg bg-sky-600 px-3 text-xs font-medium text-white hover:bg-sky-500"
                        >
                          <span>{zh ? '进入机房' : 'Rooms'}</span>
                          <ArrowRight className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </MobileBottomSheet>
        )}
        {activeCluster && !isMobile && (
          <aside className="flex w-72 shrink-0 flex-col border-l border-slate-800/90 bg-slate-950/95 text-slate-100 xl:w-80">
            <div className="flex items-start justify-between gap-2 border-b border-slate-800 px-3.5 py-3">
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <MapPin className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                  <h4 className="truncate text-xs font-semibold text-white"> {activeCluster.shortLabel} </h4>
                </div>
                <p className="mt-0.5 font-mono text-[10px] text-slate-400"> {formatCoord(activeCluster.lon, activeCluster.lat)} </p>
              </div>
              <button
                type="button"
                onClick={() => setActiveClusterId(null)}
                aria-label={zh ? '关闭站点卡片' : 'Close site panel'}
                className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="grid grid-cols-3 gap-1.5 border-b border-slate-800/80 px-3.5 py-2.5 text-center">
              <div className="rounded bg-slate-900/90 px-2 py-1.5">
                <div className="text-[10px] text-slate-400">{zh ? '站点' : 'Sites'}</div>
                <div className="text-xs font-semibold text-white">{activeCluster.siteCount}</div>
              </div>
              <div className="rounded bg-slate-900/90 px-2 py-1.5">
                <div className="text-[10px] text-slate-400">{zh ? '机柜' : 'Racks'}</div>
                <div className="text-xs font-semibold text-white">{activeCluster.rackCount}</div>
              </div>
              <div className="rounded bg-slate-900/90 px-2 py-1.5">
                <div className="text-[10px] text-slate-400">{zh ? 'U位占用' : 'U Util'}</div>
                <div className="text-xs font-semibold text-white">
                  {activeCluster.uUtilizationPct !== null ? `${activeCluster.uUtilizationPct}%` : '—'}
                </div>
              </div>
            </div>
            <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3">
              {activeCluster.sites.map((item) => {
                const hMeta = HEALTH_META[item.healthStatus] ?? HEALTH_META.unknown;
                const isSelected = selectedSiteId === item.id;
                const uPct =
                  item.totalU > 0 ? `${Math.round((item.usedU / item.totalU) * 1000) / 10}%` : '—';
                return (
                  <div
                    key={item.id}
                    onClick={() => onSelectSite(item.id)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onSelectSite(item.id);
                      }
                    }}
                    className={`cursor-pointer rounded-lg border p-2.5 transition ${
                      isSelected
                        ? 'border-sky-500/80 bg-sky-950/50'
                        : 'border-slate-800 bg-slate-900/70 hover:border-slate-700'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="truncate text-xs font-medium text-slate-100"> {item.name} </div>
                        <div className="mt-0.5 font-mono text-[10px] text-slate-400"> {formatCoord(item.lon, item.lat)} </div>
                      </div>
                      <span
                        className={`shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-medium ${hMeta.badgeBg} ${hMeta.badgeText}`}
                      >
                        {zh ? hMeta.labelZh : hMeta.labelEn}
                      </span>
                    </div>
                    <div className="mt-2 flex items-center justify-between text-[11px] text-slate-400">
                      <span className="inline-flex items-center gap-1">
                        <Building2 className="h-3 w-3 text-slate-500" />
                        {zh ? `${item.rackCount} 柜 · U占用 ${uPct}` : `${item.rackCount} racks · U ${uPct}`}
                      </span>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectSite(item.id);
                          onDrillToRooms(item.id);
                        }}
                        className="inline-flex items-center gap-1 rounded bg-sky-600/90 px-2 py-0.5 text-[11px] font-medium text-white transition hover:bg-sky-500"
                      >
                        <span>{zh ? '进入机房' : 'Rooms'}</span>
                        <ArrowRight className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </aside>
        )}
      </div>
    </div>
  );
};

export default CompliantGlobeView;

