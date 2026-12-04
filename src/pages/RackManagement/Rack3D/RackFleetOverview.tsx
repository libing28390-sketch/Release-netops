import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Canvas } from '@react-three/fiber';
import { OrbitControls } from '@react-three/drei';
import * as THREE from 'three';
import {
  Activity,
  AlertTriangle,
  Box,
  Boxes,
  Building2,
  Cable,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Compass,
  Cpu,
  Crosshair,
  Download,
  ExternalLink,
  FileJson,
  Flame,
  Gauge,
  Hand,
  Info,
  Layers,
  MapPin,
  Maximize2,
  Minimize2,
  Moon,
  Network,
  PanelRightClose,
  PanelRightOpen,
  Rotate3d,
  RotateCcw,
  RotateCw,
  ShieldAlert,
  Snowflake,
  Sparkles,
  Sun,
  Trash2,
  Upload,
  Wind,
  Wrench,
  X,
  Zap,
} from 'lucide-react';
import { RackLayout, RackSummary } from '../types';
import { API } from '../constants';
import { authHeaders } from '../helpers';
import { buildDcimOdfRoute } from '../../../domain/dcimRoutes';
import {
  AutoRowFacingMode,
  buildDataCenterRoomModel,
  buildRackFleetLayout,
  DataCenterEquipmentPlacement,
  extractRoomSpatialCheckItems,
  OdfFrameRoomInput,
  SceneEntitySource,
  validateRoomSpatialIntegrity,
} from './fleetLayout';
import {
  computeRackMetrics,
  computeRoomAggregateMetrics,
  createSimulationRacks,
  filterProductionRacks,
  getHealthStatusLabel,
  getMetricSourceLabel,
  isSimulationRack,
  isSyntheticPreviewRack,
  MetricSource,
  RackMetricsSnapshot,
  reconcileRoomAssets,
  RoomHealthStatus,
} from './roomMetrics';
import { buildSpatial3DOverrides, type SpatialPlanLayout } from '../spatialCoordinates';
import { isWebGLAvailable } from './utils/webgl';
import {
  detectGpuProfile,
  GraphicsQualityMode,
  loadGraphicsPreference,
  resolveRoomRenderBudget,
  saveGraphicsPreference,
} from './gpuProfile';
import {
  DataCenterRoomContent,
  DEFAULT_ROOM_LAYERS,
  InterRackLink,
  RackSyncedDeviceSlot,
  resolveRoomLayers,
  ROOM_THEME_PALETTES,
  RoomAnalysisMode,
  RoomBusinessView,
  RoomCameraController,
  RoomCameraPreset,
  RoomLayerVisibility,
  RoomLightingRig,
  RoomSceneRackPlacement,
  RoomThemeMode,
} from './DataCenterRoomScene';
import {
  disposeGlbObject,
  exportRoomToBlueprintJson,
  exportRoomToGlb,
  exportRoomToThreeSceneJson,
  ImportedGlbAsset,
  parseAndValidateRoomBlueprintJson,
  parseLocalGlbFile,
  triggerBrowserDownload,
} from './roomSerialization';

export interface RackFleetOverviewProps {
  racks: RackSummary[];
  selectedRackId: string;
  onSelectRack: (rackId: string) => void;
  onOpenRack: (rackId: string) => void;
  onOpenOdfManager?: (frameId?: string) => void;
  onGoTo2DLayout?: () => void;
  spatialLayout?: SpatialPlanLayout | null;
  roomName?: string;
  /** Optional total registered rack count before client/API filters, used to display filtered ratio when narrower */
  unfilteredRegisteredCount?: number;
  /** True when parent workspace filters (keyword/floor/room/row/health) are active */
  hasActiveFilters?: boolean;
  /** Increment when user explicitly selects a rack from the external resource tree to re-focus camera */
  focusRackNonce?: number;
  /** Controlled/persisted 3D workspace context props (optional — safe uncontrolled defaults) */
  businessView?: RoomBusinessView;
  onBusinessViewChange?: (view: RoomBusinessView) => void;
  cameraPreset?: RoomCameraPreset;
  onCameraPresetChange?: (preset: RoomCameraPreset) => void;
  themeMode?: RoomThemeMode;
  onThemeModeChange?: (mode: RoomThemeMode) => void;
  inspectorOpen?: boolean;
  onInspectorOpenChange?: (open: boolean) => void;
  layers?: RoomLayerVisibility;
  onLayersChange?: (layers: RoomLayerVisibility) => void;
  zh: boolean;
}

const HEALTH_BADGE_STYLE: Record<
  RoomHealthStatus,
  { light: string; dark: string; dot: string }
> = {
  normal: {
    light: 'border-emerald-200 bg-emerald-50 text-emerald-700',
    dark: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
    dot: 'bg-emerald-500',
  },
  warning: {
    light: 'border-amber-200 bg-amber-50 text-amber-700',
    dark: 'border-amber-500/40 bg-amber-500/15 text-amber-300',
    dot: 'bg-amber-500',
  },
  critical: {
    light: 'border-rose-200 bg-rose-50 text-rose-700',
    dark: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
    dot: 'bg-rose-500',
  },
  maintenance: {
    light: 'border-blue-200 bg-blue-50 text-blue-700',
    dark: 'border-blue-500/40 bg-blue-500/15 text-blue-300',
    dot: 'bg-blue-500',
  },
  unknown: {
    light: 'border-slate-200 bg-slate-100 text-slate-600',
    dark: 'border-slate-600/70 bg-slate-800/80 text-slate-300',
    dot: 'bg-slate-400',
  },
};

function getEntitySourceBadge(
  source: SceneEntitySource | 'simulation' | undefined,
  zh: boolean,
): { label: string; tone: 'cmdb' | 'plan' | 'schematic' | 'sim' | 'glb' } {
  if (source === 'simulation') {
    return { label: zh ? '模拟演示' : 'Simulation', tone: 'sim' };
  }
  if (source === 'imported_glb') {
    return { label: zh ? '导入模型' : 'Imported GLB', tone: 'glb' };
  }
  if (source === 'plan_item') {
    return { label: zh ? '2D 规划位' : '2D Plan Item', tone: 'plan' };
  }
  if (source === 'schematic') {
    return { label: zh ? '示意布局' : 'Schematic', tone: 'schematic' };
  }
  return { label: zh ? 'CMDB 实态' : 'CMDB Live', tone: 'cmdb' };
}

function getPowerProvenanceLabel(source: MetricSource, zh: boolean): string {
  switch (source) {
    case 'realtime':
      return zh ? 'PDU实测' : 'PDU Live';
    case 'cmdb_calc':
      return zh ? '台账额定' : 'Rated Ledger';
    case 'simulation':
      return zh ? '模拟数据' : 'Simulated';
    case 'model_estimate':
      return zh ? '模型估算' : 'Estimated';
    case 'no_data':
    default:
      return zh ? '暂无数据' : 'No Data';
  }
}

export const RackFleetOverview: React.FC<RackFleetOverviewProps> = ({
  racks,
  selectedRackId,
  onSelectRack,
  onOpenRack,
  onOpenOdfManager,
  onGoTo2DLayout,
  spatialLayout = null,
  roomName,
  unfilteredRegisteredCount,
  hasActiveFilters = false,
  focusRackNonce = 0,
  businessView: controlledBusinessView,
  onBusinessViewChange,
  cameraPreset: controlledCameraPreset,
  onCameraPresetChange,
  themeMode: controlledThemeMode,
  onThemeModeChange,
  inspectorOpen: controlledInspectorOpen,
  onInspectorOpenChange,
  layers: controlledLayers,
  onLayersChange,
  zh,
}) => {
  const workspaceRootRef = useRef<HTMLDivElement | null>(null);
  const canvasHostRef = useRef<HTMLDivElement | null>(null);
  const controlsRef = useRef<any>(null);
  const roomRootRef = useRef<THREE.Group | null>(null);
  const glbFileInputRef = useRef<HTMLInputElement | null>(null);
  const jsonFileInputRef = useRef<HTMLInputElement | null>(null);

  // --- Theme (ROOM-018: default light) ---
  const [internalThemeMode, setInternalThemeMode] = useState<RoomThemeMode>('light');
  const themeMode: RoomThemeMode = controlledThemeMode ?? internalThemeMode;
  const setThemeMode = useCallback(
    (next: RoomThemeMode) => {
      setInternalThemeMode(next);
      onThemeModeChange?.(next);
    },
    [onThemeModeChange],
  );
  const isDark = themeMode === 'dark';

  // --- Business View (ROOM-013: 6 views, default 'standard') ---
  const [internalBusinessView, setInternalBusinessView] = useState<RoomBusinessView>('standard');
  const businessView: RoomBusinessView = controlledBusinessView ?? internalBusinessView;
  const setBusinessView = useCallback(
    (next: RoomBusinessView) => {
      setInternalBusinessView(next);
      onBusinessViewChange?.(next);
    },
    [onBusinessViewChange],
  );

  // --- Camera Preset (ROOM-005: default 'cutaway') ---
  const [internalCameraPreset, setInternalCameraPreset] = useState<RoomCameraPreset>('cutaway');
  const cameraPreset: RoomCameraPreset = controlledCameraPreset ?? internalCameraPreset;
  const setCameraPreset = useCallback(
    (next: RoomCameraPreset) => {
      setInternalCameraPreset(next);
      onCameraPresetChange?.(next);
    },
    [onCameraPresetChange],
  );

  // --- Collapsible Right Side Panel (ROOM-012: flex sibling, zero canvas occlusion) ---
  const [internalInspectorOpen, setInternalInspectorOpen] = useState<boolean>(true);
  const inspectorOpen: boolean = controlledInspectorOpen ?? internalInspectorOpen;
  const setInspectorOpen = useCallback(
    (next: boolean) => {
      setInternalInspectorOpen(next);
      onInspectorOpenChange?.(next);
    },
    [onInspectorOpenChange],
  );

  // --- Independent Facility Layers (ROOM-010) ---
  const [internalLayers, setInternalLayers] = useState<RoomLayerVisibility>(() => {
    const pref = loadGraphicsPreference();
    const initialMode = pref === 'auto' ? detectGpuProfile(racks.length).recommendedMode : pref;
    const budget = resolveRoomRenderBudget(initialMode, racks.length);
    return {
      ...DEFAULT_ROOM_LAYERS,
      containment: DEFAULT_ROOM_LAYERS.coldAisle,
      fireMep: DEFAULT_ROOM_LAYERS.fire,
      architecture: DEFAULT_ROOM_LAYERS.walls,
      airflow: budget.airflowDefault,
    };
  });
  const rawLayers = controlledLayers ?? internalLayers;
  const resolvedLayers = useMemo(() => resolveRoomLayers(rawLayers), [rawLayers]);
  const updateLayers = useCallback(
    (updater: (prev: ReturnType<typeof resolveRoomLayers>) => ReturnType<typeof resolveRoomLayers>) => {
      const next = updater(resolvedLayers);
      const synced: RoomLayerVisibility = {
        racks: next.racks,
        odf: next.odf,
        trays: next.trays,
        coldAisle: next.coldAisle,
        containment: next.coldAisle,
        cooling: next.cooling,
        fire: next.fire,
        fireMep: next.fire,
        walls: next.walls,
        architecture: next.walls,
        airflow: next.airflow,
      };
      setInternalLayers(synced);
      onLayersChange?.(synced);
    },
    [onLayersChange, resolvedLayers],
  );

  // --- Viewport ResizeObserver (ROOM-005 + ROOM-012) ---
  const [viewportWidth, setViewportWidth] = useState<number>(960);
  useEffect(() => {
    const el = canvasHostRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const update = () => {
      const w = Math.round(el.clientWidth);
      if (w > 0) setViewportWidth(w);
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // --- Fullscreen state ---
  const [isFullscreen, setIsFullscreen] = useState(false);
  useEffect(() => {
    const onFsChange = () => {
      setIsFullscreen(Boolean(document.fullscreenElement && document.fullscreenElement === workspaceRootRef.current));
    };
    document.addEventListener('fullscreenchange', onFsChange);
    return () => document.removeEventListener('fullscreenchange', onFsChange);
  }, []);

  const handleToggleFullscreen = useCallback(async () => {
    const el = workspaceRootRef.current;
    if (!el) return;
    try {
      if (isFullscreen) {
        if (document.fullscreenElement) {
          await document.exitFullscreen();
        } else {
          setIsFullscreen(false);
        }
        return;
      }
      if (typeof el.requestFullscreen === 'function') {
        await el.requestFullscreen();
      } else {
        setIsFullscreen(true);
      }
    } catch {
      setIsFullscreen(prev => !prev);
    }
  }, [isFullscreen]);

  // --- Local UI States ---
  const [odfFrames, setOdfFrames] = useState<OdfFrameRoomInput[]>([]);
  const [selectedOdfId, setSelectedOdfId] = useState<string | null>(null);
  const [selectedFacility, setSelectedFacility] = useState<DataCenterEquipmentPlacement | null>(null);
  const [odfDoorOpen, setOdfDoorOpen] = useState(false);
  const [hoveredRackId, setHoveredRackId] = useState<string | null>(null);
  const [demo100Mode, setDemo100Mode] = useState(false);
  const [autoFacingMode, setAutoFacingMode] = useState<AutoRowFacingMode>('cold_aisle');
  const [simSelectedRackId, setSimSelectedRackId] = useState<string>('');
  const [activeZoneId, setActiveZoneId] = useState<string | null>(null);
  const [presetNonce, setPresetNonce] = useState(0);
  const [lowFovMode, setLowFovMode] = useState(false);
  const [interactionMode, setInteractionMode] = useState<'orbit' | 'pan'>('orbit');
  const [spacePanning, setSpacePanning] = useState(false);
  const [formulaExpanded, setFormulaExpanded] = useState(false);
  const [unlocatedExpanded, setUnlocatedExpanded] = useState(false);
  const [layersSectionOpen, setLayersSectionOpen] = useState(true);
  const [advancedSectionOpen, setAdvancedSectionOpen] = useState(false);

  // --- Imported GLB & Export/Import Notice ---
  const [customModels, setCustomModels] = useState<ImportedGlbAsset[]>([]);
  const customModelsRef = useRef<ImportedGlbAsset[]>([]);
  customModelsRef.current = customModels;
  const [activeCustomModelId, setActiveCustomModelId] = useState<string | null>(null);
  const [exportBusy, setExportBusy] = useState<string | null>(null);
  const [ioNotice, setIoNotice] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);
  const [rackDeviceSlots, setRackDeviceSlots] = useState<Record<string, RackSyncedDeviceSlot[]>>({});
  const [rackLayoutsById, setRackLayoutsById] = useState<Record<string, RackLayout>>({});
  const [interRackLinks, setInterRackLinks] = useState<InterRackLink[]>([]);

  // --- ROOM-014: Isolated Simulation Dataset vs Authoritative Production Racks ---
  const productionRacks = useMemo(() => filterProductionRacks(racks), [racks]);
  const simulationRacks = useMemo(
    () => (demo100Mode ? createSimulationRacks(100, 'room-sim-100') : []),
    [demo100Mode],
  );
  const effectiveRacks: RackSummary[] = demo100Mode ? simulationRacks : productionRacks;
  const activeSelectedRackId = demo100Mode ? simSelectedRackId : selectedRackId;

  const spatialOverrides = useMemo(
    () => (demo100Mode || !spatialLayout?.plan ? null : buildSpatial3DOverrides(spatialLayout)),
    [demo100Mode, spatialLayout],
  );

  // --- Build Placements with Explicit Entity Source Tagging (ROOM-002 / ROOM-006) ---
  const placements: RoomSceneRackPlacement[] = useMemo(() => {
    if (!spatialOverrides) {
      return buildRackFleetLayout(effectiveRacks, { facingMode: autoFacingMode }).map(p => ({
        ...p,
        entitySource: demo100Mode ? 'schematic' : (p.entitySource ?? 'schematic'),
      }));
    }

    const realMatched = effectiveRacks.filter(r => Boolean(spatialOverrides.rackPosById[r.id]));
    const realPlacements = buildRackFleetLayout(realMatched).map(p => {
      const override = spatialOverrides.rackPosById[p.rack.id];
      if (!override) return p;
      return {
        ...p,
        position: [
          override.position[0],
          Number((override.position[1] + 1.0).toFixed(3)),
          override.position[2],
        ] as [number, number, number],
        facing: override.facing,
        rotationY: override.rotationY,
        entitySource: 'cmdb_asset' as SceneEntitySource,
        inferred: false,
      };
    });

    const previewPlacements: RoomSceneRackPlacement[] = spatialOverrides.unboundRackItems.map((item, idx) => {
      const syntheticRack: RackSummary = {
        id: `__preview__:${item.id}`,
        name: item.label,
        datacenter: spatialOverrides.planName || 'PLAN',
        room: spatialOverrides.planName || '',
        row: '2D',
        total_u: 42,
        description: '',
        status: 'active',
        created_at: '',
        updated_at: '',
        site_label: spatialOverrides.planName || '',
        device_count: 0,
        front_used: 0,
        rear_used: 0,
        used_u: 0,
        available_u: 42,
        u_utilization_pct: 0,
        power_used_watts: 0,
        power_utilization_pct: 0,
        monitored_device_count: 0,
        healthy_device_count: 0,
        offline_device_count: 0,
        unknown_monitoring_device_count: 0,
        unlinked_asset_count: 0,
        unmonitored_device_count: 0,
        invalid_device_count: 0,
        health_status: 'unknown',
        data_quality_status: 'empty',
        mount_form:
          item.mountSurface === 'pillar'
            ? 'pillar_mount'
            : item.mountSurface === 'wall'
              ? 'wall_mount'
              : 'floor_standing',
      };
      return {
        rack: syntheticRack,
        instanceIndex: realPlacements.length + idx,
        groupKey: 'custom-2d',
        groupLabel: spatialOverrides.planName || '2D Plan',
        zoneKind: 'general',
        archetype: 'standard',
        facing: item.facing,
        rotationY: item.rotationY,
        podSide: 'center',
        inferred: true,
        entitySource: 'plan_item' as SceneEntitySource,
        schematicFootprint: {
          width: item.width,
          height: item.height,
          depth: item.depth,
        },
        position: [
          item.position[0],
          Number((item.position[1] + item.height / 2).toFixed(3)),
          item.position[2],
        ],
      };
    });

    return [...realPlacements, ...previewPlacements];
  }, [autoFacingMode, demo100Mode, effectiveRacks, spatialOverrides]);

  // --- Room Model ---
  const room = useMemo(() => {
    if (!spatialOverrides) {
      return buildDataCenterRoomModel(placements, demo100Mode ? [] : odfFrames, {
        facingMode: autoFacingMode,
      });
    }

    const baseRoom = buildDataCenterRoomModel(placements, []);
    const customCracs: DataCenterEquipmentPlacement[] = [];
    const customPdfs: DataCenterEquipmentPlacement[] = [];
    const customUps: DataCenterEquipmentPlacement[] = [];
    const customBatteries: DataCenterEquipmentPlacement[] = [];
    const customOdfs: DataCenterEquipmentPlacement[] = [];
    const customFacilities: DataCenterEquipmentPlacement[] = [];

    for (const eq of spatialOverrides.equipmentItems) {
      const centerY = eq.position[1] + eq.height / 2;
      const mapped: DataCenterEquipmentPlacement = {
        id: eq.id,
        label: eq.label,
        sublabel: eq.kind.toUpperCase(),
        kind: eq.kind === 'pdu' ? 'pdf' : eq.kind,
        position: [eq.position[0], centerY, eq.position[2]],
        rotationY: eq.rotationY,
        width: eq.width,
        height: eq.height,
        depth: eq.depth,
        entitySource: 'plan_item',
      };
      if (eq.kind === 'crac') customCracs.push(mapped);
      else if (eq.kind === 'pdu') customPdfs.push(mapped);
      else if (eq.kind === 'ups') customUps.push(mapped);
      else if (eq.kind === 'battery') customBatteries.push(mapped);
      else if (eq.kind === 'odf') customOdfs.push(mapped);
      else customFacilities.push(mapped);
    }

    const halfW = Math.max(4, spatialOverrides.planWidthM / 2);
    const halfD = Math.max(4, spatialOverrides.planDepthM / 2);
    const xs = [-halfW, halfW];
    const zs = [-halfD, halfD];
    for (const p of placements) {
      xs.push(p.position[0] - 1, p.position[0] + 1);
      zs.push(p.position[2] - 1, p.position[2] + 1);
    }
    for (const eq of spatialOverrides.equipmentItems) {
      xs.push(eq.position[0] - eq.width, eq.position[0] + eq.width);
      zs.push(eq.position[2] - eq.depth, eq.position[2] + eq.depth);
    }
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minZ = Math.min(...zs);
    const maxZ = Math.max(...zs);

    return {
      ...baseRoom,
      layoutSource: 'measured' as const,
      cracUnits: customCracs,
      pdfCabinets: customPdfs,
      upsUnits: customUps,
      batteryUnits: customBatteries,
      odfUnits: customOdfs,
      customFacilities,
      bounds: {
        ...baseRoom.bounds,
        minX,
        maxX,
        minZ,
        maxZ,
        width: maxX - minX,
        depth: maxZ - minZ,
        centerX: (minX + maxX) / 2,
        centerZ: (minZ + maxZ) / 2,
      },
      totals: {
        ...baseRoom.totals,
        rackCount: placements.length,
        cracCount: customCracs.length,
        pdfCount: customPdfs.length,
        odfCount: customOdfs.length,
      },
    };
  }, [autoFacingMode, demo100Mode, placements, odfFrames, spatialOverrides]);

  // --- ROOM-001 & ROOM-003: Honest CMDB <-> 2D Plan <-> 3D Viewport Reconciliation ---
  const visibleProductionRackIds = useMemo(
    () =>
      placements
        .map(p => p.rack)
        .filter(r => !isSimulationRack(r) && !isSyntheticPreviewRack(r))
        .map(r => r.id),
    [placements],
  );

  const reconciliation = useMemo(() => {
    if (demo100Mode) return null;
    return reconcileRoomAssets(
      productionRacks,
      spatialLayout?.plan ? spatialLayout.items : null,
      visibleProductionRackIds,
      { zh },
    );
  }, [demo100Mode, productionRacks, spatialLayout, visibleProductionRackIds, zh]);

  // --- ROOM-004 / ROOM-013 / ROOM-014: Per-Rack & Room Aggregate Provenance Metrics ---
  const rackMetricsById = useMemo(() => {
    const map: Record<string, RackMetricsSnapshot> = {};
    for (let i = 0; i < placements.length; i++) {
      const rack = placements[i].rack;
      map[rack.id] = computeRackMetrics(rack, rackLayoutsById[rack.id] ?? null, {
        isSimulation: demo100Mode || isSimulationRack(rack),
      });
    }
    return map;
  }, [demo100Mode, placements, rackLayoutsById]);

  const roomAggregateMetrics = useMemo(
    () =>
      computeRoomAggregateMetrics(effectiveRacks, {
        mode: demo100Mode ? 'simulation' : 'production',
        layoutsByRackId: demo100Mode ? undefined : rackLayoutsById,
      }),
    [demo100Mode, effectiveRacks, rackLayoutsById],
  );

  // --- ROOM-006: Spatial Collision & Integrity Validation ---
  const spatialIntegrityReport = useMemo(() => {
    const checkItems = extractRoomSpatialCheckItems(room, placements, customModels);
    return validateRoomSpatialIntegrity(checkItems, {
      minX: room.bounds.minX,
      maxX: room.bounds.maxX,
      minZ: room.bounds.minZ,
      maxZ: room.bounds.maxZ,
      floorY: 0,
      ceilingY: room.bounds.ceilingY,
    });
  }, [room, placements, customModels]);

  // --- Selected Entities ---
  const visibleRacks = useMemo(
    () => (spatialOverrides ? placements.map(p => p.rack) : effectiveRacks),
    [spatialOverrides, placements, effectiveRacks],
  );
  const selected = useMemo(
    () => visibleRacks.find(rack => rack.id === activeSelectedRackId) || null,
    [visibleRacks, activeSelectedRackId],
  );
  const selectedPlacement = useMemo(
    () => placements.find(p => p.rack.id === activeSelectedRackId) || null,
    [placements, activeSelectedRackId],
  );
  const selectedMetrics: RackMetricsSnapshot | null = selected
    ? rackMetricsById[selected.id] ??
      computeRackMetrics(selected, rackLayoutsById[selected.id] ?? null, {
        isSimulation: demo100Mode || isSimulationRack(selected),
      })
    : null;
  const selectedOdfUnit = useMemo(
    () => (selectedOdfId ? room.odfUnits.find(u => u.id === selectedOdfId) || null : null),
    [selectedOdfId, room.odfUnits],
  );

  // Reset formula tooltip disclosure when switching selected rack
  useEffect(() => {
    setFormulaExpanded(false);
  }, [activeSelectedRackId]);

  // Re-focus camera smoothly when tree explicitly clicks a rack (even if already selected)
  const lastFocusNonceRef = useRef<number>(focusRackNonce);
  useEffect(() => {
    if (focusRackNonce === lastFocusNonceRef.current) return;
    lastFocusNonceRef.current = focusRackNonce;
    setSelectedOdfId(null);
    setSelectedFacility(null);
    setOdfDoorOpen(false);
    if (selectedPlacement && controlsRef.current) {
      const [rx, ry, rz] = selectedPlacement.position;
      const ctrl = controlsRef.current;
      if (ctrl.target && typeof ctrl.target.set === 'function') {
        ctrl.target.set(rx, ry + 0.1, rz);
        ctrl.update?.();
      }
    }
  }, [focusRackNonce, selectedPlacement]);

  const webglSupported = useMemo(() => isWebGLAvailable(), []);

  // --- Sync real CMDB asset-mounted devices (strictly skipped in simulation mode — ROOM-014) ---
  const populatedRealRackIdsKey = useMemo(() => {
    if (demo100Mode) return '';
    const ids = placements
      .map(p => p.rack)
      .filter(
        r =>
          !isSimulationRack(r) &&
          !isSyntheticPreviewRack(r) &&
          ((r.device_count ?? 0) > 0 || (r.used_u ?? 0) > 0),
      )
      .slice(0, 24)
      .map(r => r.id);
    return ids.join(',');
  }, [demo100Mode, placements]);

  useEffect(() => {
    if (!populatedRealRackIdsKey) {
      setRackDeviceSlots({});
      setRackLayoutsById({});
      return;
    }
    const ids = populatedRealRackIdsKey.split(',').filter(Boolean);
    const controller = new AbortController();
    async function loadSyncedDevices() {
      const nextSlots: Record<string, RackSyncedDeviceSlot[]> = {};
      const nextLayouts: Record<string, RackLayout> = {};
      try {
        const res = await fetch(`${API}/racks/layouts/batch`, {
          method: 'POST',
          headers: { ...authHeaders(), 'Content-Type': 'application/json' },
          body: JSON.stringify({ rack_ids: ids, include_ports: false }),
          signal: controller.signal,
        });
        if (!res.ok || controller.signal.aborted) return;
        const json = await res.json();
        const batchMap: Record<string, any> = json?.data && typeof json.data === 'object' ? json.data : {};
        for (const rackId of ids) {
          const layoutObj = batchMap[rackId];
          if (!layoutObj) continue;
          if (Array.isArray(layoutObj.devices)) {
            nextLayouts[rackId] = layoutObj as RackLayout;
          }
          const rawDevices = Array.isArray(layoutObj.devices) ? layoutObj.devices : [];
          const mapped: RackSyncedDeviceSlot[] = [];
          for (const d of rawDevices) {
            const uPos = Number(d?.u_position ?? d?.start_u ?? 0);
            const uH = Number(d?.u_height ?? d?.height_u ?? 1);
            if (uPos > 0) {
              mapped.push({
                id: String(d.id || `${rackId}-${uPos}`),
                name: String(d.hostname || d.name || d.asset_name || 'Device'),
                u_position: uPos,
                u_height: Math.max(1, uH),
                role: String(d.device_role || d.role || d.device_type || ''),
                status: String(d.monitoring_status || d.status || ''),
              });
            }
          }
          if (mapped.length > 0) {
            nextSlots[rackId] = mapped;
          }
        }
      } catch {
        if (controller.signal.aborted) return;
      }
      if (!controller.signal.aborted) {
        setRackDeviceSlots(nextSlots);
        setRackLayoutsById(nextLayouts);
      }
    }
    void loadSyncedDevices();
    return () => {
      controller.abort();
    };
  }, [populatedRealRackIdsKey]);

  useEffect(() => {
    if (!ioNotice) return;
    const timer = window.setTimeout(() => setIoNotice(null), 5000);
    return () => window.clearTimeout(timer);
  }, [ioNotice]);

  useEffect(() => {
    return () => {
      for (const m of customModelsRef.current) {
        disposeGlbObject(m.object);
      }
    };
  }, []);

  // Load authoritative CMDB ODF frames (skipped in simulation mode)
  useEffect(() => {
    if (demo100Mode) return;
    let cancelled = false;
    async function loadOdfFrames() {
      try {
        const res = await fetch(`${API}/odf/frames`, { headers: authHeaders() });
        if (!res.ok || cancelled) return;
        const json = await res.json();
        const items: OdfFrameRoomInput[] = Array.isArray(json?.data)
          ? json.data
          : Array.isArray(json)
            ? json
            : [];
        if (!cancelled) setOdfFrames(items);
      } catch {
        if (!cancelled) setOdfFrames([]);
      }
    }
    void loadOdfFrames();
    return () => {
      cancelled = true;
    };
  }, [demo100Mode]);

  // Derive cross-rack optical/logical trunk links (skipped in simulation mode — ROOM-014)
  useEffect(() => {
    if (demo100Mode || productionRacks.length < 2 || productionRacks.length > 200) {
      setInterRackLinks([]);
      return;
    }
    let cancelled = false;
    async function loadInterRackTrunks() {
      try {
        const rackIdsParam = productionRacks.map(r => r.id).join(',');
        const [topoRes, indexRes] = await Promise.all([
          fetch(`${API}/topology/links?limit=800`, { headers: authHeaders() }),
          fetch(`${API}/racks/device-index?rack_ids=${encodeURIComponent(rackIdsParam)}`, {
            headers: authHeaders(),
          }),
        ]);
        if (!topoRes.ok || !indexRes.ok || cancelled) return;
        const [topoData, indexData] = await Promise.all([topoRes.json(), indexRes.json()]);
        const rawLinks: any[] = Array.isArray(topoData) ? topoData : topoData?.links || [];
        const rawIndex = indexData?.data ?? indexData ?? {};
        const deviceToRack = new Map<string, string>();
        if (Array.isArray(rawIndex)) {
          for (const d of rawIndex) {
            const rackId = String(d.rack_id || '').trim();
            if (!rackId) continue;
            for (const key of [
              d.id,
              d.network_device_id,
              d.name,
              d.network_hostname,
              d.hostname,
              d.physical_hostname,
            ]) {
              if (key) deviceToRack.set(String(key).trim().toLowerCase(), rackId);
            }
          }
        } else if (rawIndex && typeof rawIndex === 'object') {
          for (const [rackId, entries] of Object.entries(rawIndex as Record<string, any[]>)) {
            if (!Array.isArray(entries)) continue;
            for (const d of entries) {
              for (const key of [
                d.id,
                d.network_device_id,
                d.name,
                d.network_hostname,
                d.hostname,
                d.physical_hostname,
              ]) {
                if (key) deviceToRack.set(String(key).trim().toLowerCase(), rackId);
              }
            }
          }
        }

        const pairCounts = new Map<
          string,
          { a: string; b: string; count: number; physical: boolean }
        >();
        for (const l of rawLinks) {
          const srcRack =
            deviceToRack.get(String(l.source_device_id || '').trim().toLowerCase()) ||
            deviceToRack.get(
              String(l.source_hostname_resolved || l.source_hostname || '').trim().toLowerCase(),
            );
          const dstRack =
            deviceToRack.get(String(l.target_device_id || '').trim().toLowerCase()) ||
            deviceToRack.get(
              String(l.target_hostname_resolved || l.target_hostname || '').trim().toLowerCase(),
            );
          if (!srcRack || !dstRack || srcRack === dstRack) continue;
          const [a, b] = srcRack < dstRack ? [srcRack, dstRack] : [dstRack, srcRack];
          const k = `${a}::${b}`;
          const isPhysical =
            l.link_kind === 'physical' ||
            l.source === 'odf' ||
            Boolean(l.odf_patch_id || l.fiber_path_id);
          const prev = pairCounts.get(k);
          if (prev) {
            prev.count += 1;
            if (isPhysical) prev.physical = true;
          } else {
            pairCounts.set(k, { a, b, count: 1, physical: isPhysical });
          }
        }

        if (!cancelled) {
          setInterRackLinks(
            Array.from(pairCounts.entries()).map(([k, v]) => ({
              id: k,
              sourceRackId: v.a,
              targetRackId: v.b,
              linkCount: v.count,
              linkKind: v.physical ? 'physical' : 'logical',
              label: v.physical ? `${v.count} 物理光路` : `${v.count} LLDP`,
            })),
          );
        }
      } catch {
        if (!cancelled) setInterRackLinks([]);
      }
    }
    void loadInterRackTrunks();
    return () => {
      cancelled = true;
    };
  }, [demo100Mode, productionRacks]);

  // --- GPU & Render Budget ---
  const gpuProfile = useMemo(() => detectGpuProfile(effectiveRacks.length), [effectiveRacks.length]);
  const [graphicsMode, setGraphicsMode] = useState<GraphicsQualityMode>(() => {
    const pref = loadGraphicsPreference();
    return pref === 'auto' ? detectGpuProfile(effectiveRacks.length).recommendedMode : pref;
  });
  const renderBudget = useMemo(
    () => resolveRoomRenderBudget(graphicsMode, effectiveRacks.length),
    [graphicsMode, effectiveRacks.length],
  );

  const toggleGraphicsMode = () => {
    setGraphicsMode(prev => {
      const next: GraphicsQualityMode = prev === 'eco' ? 'high' : 'eco';
      saveGraphicsPreference(next);
      return next;
    });
  };

  // --- Spacebar Panning ---
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.code !== 'Space') return;
      const tag = (document.activeElement?.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || tag === 'button') return;
      e.preventDefault();
      setSpacePanning(true);
    };
    const onKeyUp = (e: KeyboardEvent) => {
      if (e.code === 'Space') setSpacePanning(false);
    };
    const onBlur = () => setSpacePanning(false);
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    window.addEventListener('blur', onBlur);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
      window.removeEventListener('blur', onBlur);
    };
  }, []);

  const isPanActive = interactionMode === 'pan' || spacePanning;
  const mouseButtons = useMemo(
    () =>
      isPanActive
        ? { LEFT: THREE.MOUSE.PAN, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.ROTATE }
        : { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN },
    [isPanActive],
  );

  useEffect(() => {
    const ctrl = controlsRef.current;
    if (!ctrl) return;
    ctrl.mouseButtons = mouseButtons;
    if ('zoomToCursor' in ctrl) {
      ctrl.zoomToCursor = true;
    }
  }, [mouseButtons]);

  // --- Handlers ---
  const toggleDemo100Mode = () => {
    setDemo100Mode(prev => {
      const next = !prev;
      if (next) {
        setSimSelectedRackId('');
      }
      return next;
    });
    setSelectedOdfId(null);
    setSelectedFacility(null);
    setCameraPreset('cutaway');
    setActiveZoneId(null);
    setOdfDoorOpen(false);
    setPresetNonce(n => n + 1);
  };

  const applyPreset = (preset: RoomCameraPreset, zoneId: string | null = null) => {
    setCameraPreset(preset);
    setActiveZoneId(zoneId);
    if (preset === 'odf_inside') {
      const targetOdf = selectedOdfUnit || room.odfUnits[0] || null;
      if (targetOdf) setSelectedOdfId(targetOdf.id);
      setOdfDoorOpen(true);
    } else if (preset === 'overview' || preset === 'cutaway' || preset === 'top' || preset === 'reset') {
      setOdfDoorOpen(false);
    }
    setPresetNonce(n => n + 1);
  };

  const handleInspectOdf = (unit?: DataCenterEquipmentPlacement) => {
    const target = unit || selectedOdfUnit || room.odfUnits[0] || null;
    if (target) {
      setSelectedOdfId(target.id);
      setSelectedFacility(null);
    }
    setOdfDoorOpen(true);
    setCameraPreset('odf_inside');
    setActiveZoneId('zone-odf');
    setPresetNonce(n => n + 1);
  };

  const handleSelectFacility = (unit: DataCenterEquipmentPlacement) => {
    setSelectedOdfId(null);
    setOdfDoorOpen(false);
    setSelectedFacility(unit);
    if (!inspectorOpen) setInspectorOpen(true);
  };

  const handleOpenRackSafe = (rackId: string) => {
    if (demo100Mode || rackId.startsWith('sim-rack-') || rackId.startsWith('demo-rack-')) {
      setSimSelectedRackId(rackId);
      return;
    }
    if (rackId.startsWith('__preview__:')) {
      onSelectRack(rackId);
      return;
    }
    onOpenRack(rackId);
  };

  const handleSelectRackFromScene = (rackId: string) => {
    setSelectedOdfId(null);
    setSelectedFacility(null);
    setOdfDoorOpen(false);
    if (demo100Mode) {
      setSimSelectedRackId(rackId);
    } else {
      onSelectRack(rackId);
    }
  };

  const handleJumpToSpatialItem = (itemId: string) => {
    const matchedPlacement = placements.find(p => p.rack.id === itemId);
    if (matchedPlacement) {
      handleSelectRackFromScene(matchedPlacement.rack.id);
      if (controlsRef.current?.target?.set) {
        const [rx, ry, rz] = matchedPlacement.position;
        controlsRef.current.target.set(rx, ry + 0.1, rz);
        controlsRef.current.update?.();
      }
      return;
    }
    const matchedOdf = room.odfUnits.find(u => u.id === itemId);
    if (matchedOdf) {
      handleInspectOdf(matchedOdf);
      return;
    }
    const matchedGlb = customModels.find(m => m.id === itemId);
    if (matchedGlb) {
      setActiveCustomModelId(matchedGlb.id);
      if (controlsRef.current?.target?.set) {
        controlsRef.current.target.set(matchedGlb.position[0], 1.0, matchedGlb.position[2]);
        controlsRef.current.update?.();
      }
      return;
    }
    const allFacilities = [
      ...room.cracUnits,
      ...room.pdfCabinets,
      ...room.upsUnits,
      ...room.batteryUnits,
      ...(room.customFacilities ?? []),
    ];
    const matchedFac = allFacilities.find(u => u.id === itemId);
    if (matchedFac) {
      handleSelectFacility(matchedFac);
      if (controlsRef.current?.target?.set) {
        controlsRef.current.target.set(matchedFac.position[0], matchedFac.position[1], matchedFac.position[2]);
        controlsRef.current.update?.();
      }
    }
  };

  const navigateToOdfCmdb = (frameId?: string) => {
    if (onOpenOdfManager) {
      onOpenOdfManager(frameId);
      return;
    }
    const targetPath = buildDcimOdfRoute(frameId);
    try {
      window.history.pushState({}, '', targetPath);
      window.dispatchEvent(new PopStateEvent('popstate'));
    } catch {
      window.location.assign(targetPath);
    }
  };

  // --- GLB & JSON Import / Export (ROOM-016 hardened) ---
  const activeCustomModel = useMemo(
    () =>
      customModels.find(m => m.id === activeCustomModelId) ||
      customModels[customModels.length - 1] ||
      null,
    [customModels, activeCustomModelId],
  );

  const existingCmdbRackIdSet = useMemo(
    () => new Set(productionRacks.map(r => r.id)),
    [productionRacks],
  );

  const handleImportGlbFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setExportBusy('import');
    try {
      const corridorZ = room.upsUnits[0]
        ? room.upsUnits[0].position[2] + room.upsUnits[0].depth / 2 + 0.9
        : room.bounds.centerZ;
      const defaultPos: [number, number, number] = [
        room.bounds.centerX + customModels.length * 0.9,
        0,
        corridorZ,
      ];
      const imported = await parseLocalGlbFile(file, defaultPos, {
        existingCmdbRackIds: existingCmdbRackIdSet,
      });
      setCustomModels(prev => [...prev, imported]);
      setActiveCustomModelId(imported.id);
      setAdvancedSectionOpen(true);
      setIoNotice({
        tone: 'ok',
        text: zh
          ? `已导入模型 ${imported.name}（${imported.sizeMeters.join('×')}m），已校验尺寸并剥离受保护 CMDB 元数据`
          : `Imported ${imported.name} (${imported.sizeMeters.join('×')}m) with validated geometry`,
      });
    } catch (err) {
      setIoNotice({
        tone: 'err',
        text: zh
          ? `GLB 校验/解析失败: ${err instanceof Error ? err.message : String(err)}`
          : `GLB validation/parse failed: ${err instanceof Error ? err.message : String(err)}`,
      });
    } finally {
      setExportBusy(null);
    }
  };

  const handleImportBlueprintJson = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setExportBusy('import-json');
    try {
      const text = await file.text();
      const result = parseAndValidateRoomBlueprintJson(text, {
        existingCmdbRackIds: existingCmdbRackIdSet,
      });
      if (!result.valid || !result.payload) {
        setIoNotice({
          tone: 'err',
          text: zh
            ? `蓝图 JSON 校验未通过: ${result.errors.slice(0, 2).join('；')}`
            : `Blueprint JSON invalid: ${result.errors.slice(0, 2).join('; ')}`,
        });
        return;
      }
      const warnSuffix =
        result.warnings.length > 0
          ? zh
            ? `（${result.warnings.length} 条安全提示：已保护现有 CMDB 归属）`
            : ` (${result.warnings.length} warnings; CMDB ownership protected)`
          : '';
      setIoNotice({
        tone: 'ok',
        text: zh
          ? `蓝图 JSON 校验通过：${result.payload.racks.length} 个机柜条目${warnSuffix}`
          : `Blueprint JSON validated: ${result.payload.racks.length} rack entries${warnSuffix}`,
      });
    } catch (err) {
      setIoNotice({
        tone: 'err',
        text: zh
          ? `JSON 读取失败: ${err instanceof Error ? err.message : String(err)}`
          : `Failed to read JSON: ${err instanceof Error ? err.message : String(err)}`,
      });
    } finally {
      setExportBusy(null);
    }
  };

  const updateActiveCustomModel = (updater: (prev: ImportedGlbAsset) => ImportedGlbAsset) => {
    if (!activeCustomModel) return;
    setCustomModels(prev => prev.map(m => (m.id === activeCustomModel.id ? updater(m) : m)));
  };

  const removeCustomModel = (id: string) => {
    setCustomModels(prev => {
      const target = prev.find(m => m.id === id);
      if (target) disposeGlbObject(target.object);
      const next = prev.filter(m => m.id !== id);
      setActiveCustomModelId(curr => (curr === id ? (next[next.length - 1]?.id ?? null) : curr));
      return next;
    });
  };

  const getFileStamp = () => new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);

  const handleExportGlb = async () => {
    if (!roomRootRef.current) {
      setIoNotice({
        tone: 'err',
        text: zh ? '3D 场景尚未就绪，请稍后重试' : '3D scene not ready yet',
      });
      return;
    }
    setExportBusy('glb');
    try {
      const blob = await exportRoomToGlb(roomRootRef.current, {
        excludeSimulation: !demo100Mode,
      });
      triggerBrowserDownload(blob, `datacenter-hall-${getFileStamp()}.glb`);
      const sizeMb = (blob.size / (1024 * 1024)).toFixed(2);
      setIoNotice({
        tone: 'ok',
        text: zh ? `已导出整机房 3D 模型 (.glb · ${sizeMb} MB)` : `Exported 3D Hall GLB (${sizeMb} MB)`,
      });
    } catch (err) {
      setIoNotice({
        tone: 'err',
        text: zh
          ? `GLB 导出失败: ${err instanceof Error ? err.message : String(err)}`
          : `GLB export failed`,
      });
    } finally {
      setExportBusy(null);
    }
  };

  const handleExportBlueprintJson = () => {
    setExportBusy('blueprint');
    try {
      const blob = exportRoomToBlueprintJson({
        room,
        placements,
        analysisMode: businessView,
        layers: resolvedLayers as unknown as Record<string, boolean>,
        interRackLinks,
        customModels,
        scope: {
          roomId: spatialLayout?.plan?.location_id ?? spatialLayout?.plan?.id ?? null,
          roomName: spatialLayout?.plan?.name ?? roomName ?? undefined,
          siteId: spatialLayout?.plan?.site_id ?? null,
          allowedRackIds: demo100Mode ? undefined : existingCmdbRackIdSet,
          includeSimulation: demo100Mode,
          unit: 'm',
        },
      });
      triggerBrowserDownload(blob, `datacenter-blueprint-${getFileStamp()}.json`);
      const sizeKb = (blob.size / 1024).toFixed(1);
      setIoNotice({
        tone: 'ok',
        text: zh ? `已导出机房蓝图配置 JSON (${sizeKb} KB)` : `Exported Blueprint JSON (${sizeKb} KB)`,
      });
    } catch (err) {
      setIoNotice({
        tone: 'err',
        text: zh
          ? `蓝图 JSON 导出失败: ${err instanceof Error ? err.message : String(err)}`
          : `Blueprint JSON export failed`,
      });
    } finally {
      setExportBusy(null);
    }
  };

  const handleExportThreeSceneJson = () => {
    if (!roomRootRef.current) {
      setIoNotice({
        tone: 'err',
        text: zh ? '3D 场景尚未就绪，请稍后重试' : '3D scene not ready yet',
      });
      return;
    }
    setExportBusy('scene-json');
    try {
      const blob = exportRoomToThreeSceneJson(roomRootRef.current, {
        excludeSimulation: !demo100Mode,
      });
      triggerBrowserDownload(blob, `datacenter-scene-${getFileStamp()}.scene.json`);
      const sizeMb = (blob.size / (1024 * 1024)).toFixed(2);
      setIoNotice({
        tone: 'ok',
        text: zh ? `已导出 Three.js 完整场景 JSON (${sizeMb} MB)` : `Exported Three.js Scene JSON (${sizeMb} MB)`,
      });
    } catch (err) {
      setIoNotice({
        tone: 'err',
        text: zh
          ? `场景 JSON 导出失败: ${err instanceof Error ? err.message : String(err)}`
          : `Scene JSON export failed`,
      });
    } finally {
      setExportBusy(null);
    }
  };

  // --- Display Metadata ---
  const displayRoomName = demo100Mode
    ? zh
      ? '模拟 100 柜机房'
      : '100-Rack Simulation Hall'
    : spatialLayout?.plan?.name || roomName || (zh ? '3D 机房空间' : '3D Room Hall');

  const displayWidthM = Number(
    (spatialLayout?.plan && !demo100Mode ? spatialLayout.plan.width_m : room.bounds.width).toFixed(1),
  );
  const displayDepthM = Number(
    (spatialLayout?.plan && !demo100Mode ? spatialLayout.plan.depth_m : room.bounds.depth).toFixed(1),
  );

  // Honest thermal legend source check
  const thermalLegendKind = useMemo<'realtime' | 'model_estimate' | 'simulation' | 'no_data'>(() => {
    if (demo100Mode) return 'simulation';
    let hasModelEstimate = false;
    for (const m of Object.values(rackMetricsById)) {
      if (m.exhaustTempC.source === 'realtime' && m.exhaustTempC.value !== null) return 'realtime';
      if (m.exhaustTempC.source === 'model_estimate' && m.exhaustTempC.value !== null) {
        hasModelEstimate = true;
      }
    }
    return hasModelEstimate ? 'model_estimate' : 'no_data';
  }, [demo100Mode, rackMetricsById]);

  const totalBoundPlanRacks = useMemo(() => {
    if (!spatialLayout?.plan || !Array.isArray(spatialLayout.items)) return 0;
    const ids = new Set<string>();
    for (const item of spatialLayout.items) {
      if (item.item_type !== 'rack') continue;
      const boundId = String(item.rack_id || item.asset_id || '').trim();
      if (boundId) ids.add(boundId);
    }
    return ids.size;
  }, [spatialLayout]);

  const legacyAnalysisMode: RoomAnalysisMode =
    businessView === 'power' ? 'power' : businessView === 'thermal' ? 'thermal' : 'physical';

  const span = Math.max(10, Math.max(room.bounds.width, room.bounds.depth));
  const canvasBgHex = ROOM_THEME_PALETTES[themeMode].bg;

  if (!effectiveRacks.length && !spatialOverrides) {
    return (
      <div
        className={`flex h-full flex-col items-center justify-center gap-3 p-6 text-sm ${
          isDark ? 'bg-[#080d16] text-slate-300' : 'bg-slate-50 text-slate-600'
        }`}
      >
        <Building2 size={28} className="opacity-40" />
        <div>{zh ? '当前范围没有可展示的已登记机柜' : 'No registered racks match the current scope.'}</div>
        {onGoTo2DLayout && (
          <button
            type="button"
            onClick={onGoTo2DLayout}
            className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-700"
          >
            <MapPin size={13} />
            {zh ? '去 2D 定位' : 'Go to 2D Plan'}
          </button>
        )}
      </div>
    );
  }

  // --- Theme-aware utility classes ---
  const shellCls = isDark
    ? 'bg-[#080d16] text-slate-200'
    : 'bg-slate-50 text-slate-800';
  const headerBarCls = isDark
    ? 'border-slate-800 bg-slate-950/95'
    : 'border-slate-200 bg-white';
  const subBarCls = isDark
    ? 'border-slate-800/90 bg-slate-900/80'
    : 'border-slate-200 bg-slate-50/90';
  const segWrapCls = isDark
    ? 'border-slate-800 bg-slate-900'
    : 'border-slate-200 bg-slate-100/90';
  const segInactiveCls = isDark
    ? 'text-slate-400 hover:text-slate-200'
    : 'text-slate-600 hover:text-slate-900';
  const btnOutlineCls = isDark
    ? 'border-slate-700 bg-slate-900 text-slate-200 hover:bg-slate-800'
    : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-100';
  const panelCls = isDark
    ? 'border-slate-800 bg-slate-950 text-slate-200'
    : 'border-slate-200 bg-white text-slate-800';
  const cardCls = isDark
    ? 'border-slate-800 bg-slate-900/75'
    : 'border-slate-200/90 bg-slate-50/80';
  const mutedTextCls = isDark ? 'text-slate-400' : 'text-slate-500';
  const subtleDividerCls = isDark ? 'border-slate-800' : 'border-slate-200';

  const activeCameraTab: 'overview' | 'top' | 'cutaway' | null =
    cameraPreset === 'overview'
      ? 'overview'
      : cameraPreset === 'top' || cameraPreset === 'trays'
        ? 'top'
        : cameraPreset === 'cutaway'
          ? 'cutaway'
          : null;

  const isFilteredView =
    !demo100Mode &&
    (hasActiveFilters ||
      (reconciliation && reconciliation.filteredOutCount > 0) ||
      (typeof unfilteredRegisteredCount === 'number' &&
        unfilteredRegisteredCount > productionRacks.length));

  const effectiveLocatedDenominator = Math.max(
    reconciliation?.locatedCount ?? 0,
    totalBoundPlanRacks,
  );

  const physicalLinkCount = interRackLinks.filter(l => l.linkKind === 'physical').length;
  const logicalLinkCount = interRackLinks.length - physicalLinkCount;

  const facilityLayerItems: Array<{
    key: keyof typeof resolvedLayers;
    label: string;
    icon: React.ComponentType<{ size?: number; className?: string }>;
    accent: string;
  }> = [
    { key: 'racks', label: zh ? '机柜' : 'Racks', icon: Box, accent: 'text-cyan-500' },
    { key: 'odf', label: 'ODF', icon: Network, accent: 'text-amber-500' },
    { key: 'trays', label: zh ? '桥架' : 'Trays', icon: Cable, accent: 'text-yellow-500' },
    { key: 'coldAisle', label: zh ? '冷通道' : 'Cold Aisle', icon: Compass, accent: 'text-sky-500' },
    { key: 'cooling', label: zh ? '制冷' : 'Cooling', icon: Snowflake, accent: 'text-blue-500' },
    { key: 'fire', label: zh ? '消防' : 'Fire', icon: ShieldAlert, accent: 'text-rose-500' },
    { key: 'walls', label: zh ? '墙体' : 'Walls', icon: Building2, accent: 'text-slate-500' },
    { key: 'airflow', label: zh ? '气流' : 'Airflow', icon: Wind, accent: 'text-emerald-500' },
  ];

  const businessViewTabs: Array<{
    id: RoomBusinessView;
    label: string;
    icon: React.ComponentType<{ size?: number }>;
    activeCls: string;
  }> = [
    { id: 'standard', label: zh ? '标准' : 'Standard', icon: Activity, activeCls: 'bg-cyan-600 text-white shadow-sm' },
    { id: 'capacity', label: zh ? '容量' : 'Capacity', icon: Gauge, activeCls: 'bg-indigo-600 text-white shadow-sm' },
    { id: 'power', label: zh ? '电力' : 'Power', icon: Zap, activeCls: 'bg-amber-600 text-white shadow-sm' },
    { id: 'thermal', label: zh ? '热力' : 'Thermal', icon: Flame, activeCls: 'bg-rose-600 text-white shadow-sm' },
    { id: 'alert', label: zh ? '告警' : 'Alert', icon: AlertTriangle, activeCls: 'bg-red-600 text-white shadow-sm' },
    { id: 'optical', label: zh ? '光路' : 'Optical', icon: Network, activeCls: 'bg-teal-600 text-white shadow-sm' },
  ];

  return (
    <div
      ref={workspaceRootRef}
      data-testid="room-3d-workspace"
      data-theme-mode={themeMode}
      className={`relative flex h-full min-h-0 flex-col overflow-hidden ${shellCls}`}
    >
      {/* Hidden file inputs for GLB & Blueprint JSON (ROOM-016) */}
      <input
        ref={glbFileInputRef}
        type="file"
        accept=".glb,.gltf"
        onChange={handleImportGlbFile}
        className="hidden"
      />
      <input
        ref={jsonFileInputRef}
        type="file"
        accept=".json,application/json"
        onChange={handleImportBlueprintJson}
        className="hidden"
      />

      {/* ====================================================================
          ROW 1: Crisp Enterprise Room Header (ROOM-007 + ROOM-001/003 + ROOM-018)
         ==================================================================== */}
      <div
        className={`z-20 flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5 text-[11px] ${headerBarCls}`}
      >
        {/* Left: Room Name + Dimensions + Honest Reconciliation Badge */}
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 font-semibold">
            <Building2 size={14} className="shrink-0 text-cyan-600 dark:text-cyan-400" />
            <span className="max-w-[200px] truncate text-xs font-bold" title={displayRoomName}>
              {displayRoomName}
            </span>
          </div>

          <span
            className={`rounded-md border px-1.5 py-0.5 font-mono text-[10px] font-medium ${
              isDark
                ? 'border-slate-700 bg-slate-900 text-slate-300'
                : 'border-slate-200 bg-slate-100 text-slate-600'
            }`}
          >
            {displayWidthM} × {displayDepthM} m
          </span>

          {/* Honest Asset Reconciliation Badge (ROOM-001 & ROOM-003) */}
          {demo100Mode ? (
            <span className="inline-flex items-center gap-1 rounded-md border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-700 dark:text-amber-300">
              <Boxes size={11} />
              {zh
                ? `模拟沙箱 · ${simulationRacks.length} 柜（未计入 CMDB）`
                : `Sandbox · ${simulationRacks.length} racks (isolated)`}
            </span>
          ) : reconciliation ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                data-testid="room-reconciliation-badge"
                title={
                  reconciliation.missingReasons.length > 0
                    ? reconciliation.missingReasons.map(r => r.detail).join('\n')
                    : reconciliation.summaryLabel
                }
                className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[10px] font-medium ${
                  reconciliation.unlocatedRacks.length > 0
                    ? isDark
                      ? 'border-amber-500/45 bg-amber-500/10 text-amber-200'
                      : 'border-amber-300 bg-amber-50 text-amber-800'
                    : isDark
                      ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                      : 'border-emerald-200 bg-emerald-50 text-emerald-800'
                }`}
              >
                {spatialLayout?.plan ? (
                  isFilteredView ? (
                    <>
                      <span>
                        {zh
                          ? `当前可见 ${reconciliation.visibleCount} / 已定位 ${effectiveLocatedDenominator}`
                          : `Visible ${reconciliation.visibleCount} / Located ${effectiveLocatedDenominator}`}
                      </span>
                      <span className="opacity-50">·</span>
                      <span>
                        {zh ? `已登记 ${reconciliation.registeredCount}` : `Reg ${reconciliation.registeredCount}`}
                      </span>
                    </>
                  ) : (
                    <>
                      <span>
                        {zh
                          ? `已登记 ${reconciliation.registeredCount} · 已定位 ${reconciliation.locatedCount}`
                          : `Registered ${reconciliation.registeredCount} · Located ${reconciliation.locatedCount}`}
                      </span>
                      {reconciliation.unlocatedRacks.length > 0 && (
                        <>
                          <span className="opacity-50">·</span>
                          <strong className="font-semibold">
                            {zh
                              ? `待定位 ${reconciliation.unlocatedRacks.length}`
                              : `Unlocated ${reconciliation.unlocatedRacks.length}`}
                          </strong>
                        </>
                      )}
                    </>
                  )
                ) : (
                  <span>
                    {zh
                      ? `已登记 ${reconciliation.registeredCount} · 示意排布（未建 2D 平面图）`
                      : `Registered ${reconciliation.registeredCount} · Schematic (no 2D plan)`}
                  </span>
                )}
              </span>

              {(reconciliation.unlocatedRacks.length > 0 || !spatialLayout?.plan) && onGoTo2DLayout && (
                <button
                  type="button"
                  data-testid="room-go-to-2d-btn"
                  onClick={onGoTo2DLayout}
                  className="inline-flex items-center gap-1 rounded-md bg-cyan-600 px-2 py-0.5 text-[10px] font-semibold text-white transition-colors hover:bg-cyan-700"
                  title={zh ? '前往 2D 机房平面图为未定位机柜设置实测坐标' : 'Open 2D plan to locate unplaced racks'}
                >
                  <MapPin size={10} />
                  {zh ? '去 2D 定位' : 'Locate in 2D'}
                </button>
              )}
            </div>
          ) : null}
        </div>

        {/* Right: Compact Controls (全景 | 俯视 | 剖切 | 复位 | 浅色/深色 | 全屏 | 展开/收起侧栏) */}
        <div className="flex flex-wrap items-center gap-1.5">
          {/* Camera Mode Segmented Bar */}
          <div className={`flex items-center rounded-lg border p-0.5 ${segWrapCls}`}>
            {(
              [
                { id: 'overview', label: zh ? '全景' : 'Overview' },
                { id: 'top', label: zh ? '俯视' : 'Top' },
                { id: 'cutaway', label: zh ? '剖切' : 'Cutaway' },
              ] as const
            ).map(btn => (
              <button
                key={btn.id}
                type="button"
                data-testid={`room-camera-${btn.id}`}
                onClick={() => applyPreset(btn.id, null)}
                className={`rounded-md px-2 py-0.5 text-[10px] font-semibold transition-colors ${
                  activeCameraTab === btn.id
                    ? 'bg-cyan-600 text-white shadow-sm'
                    : segInactiveCls
                }`}
              >
                {btn.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            data-testid="room-camera-reset"
            onClick={() => applyPreset('reset', null)}
            className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[10px] font-medium transition-colors ${btnOutlineCls}`}
            title={zh ? '复位至默认斜视剖切视角' : 'Reset to default cutaway view'}
          >
            <RotateCcw size={11} />
            <span>{zh ? '复位' : 'Reset'}</span>
          </button>

          <button
            type="button"
            data-testid="room-theme-toggle"
            onClick={() => setThemeMode(isDark ? 'light' : 'dark')}
            className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[10px] font-medium transition-colors ${btnOutlineCls}`}
            title={isDark ? (zh ? '切换浅色工作台主题' : 'Switch to Light theme') : (zh ? '切换深色暗场主题' : 'Switch to Dark theme')}
          >
            {isDark ? <Sun size={11} className="text-amber-400" /> : <Moon size={11} className="text-slate-600" />}
            <span>{isDark ? (zh ? '浅色' : 'Light') : (zh ? '深色' : 'Dark')}</span>
          </button>

          <button
            type="button"
            data-testid="room-fullscreen-toggle"
            onClick={handleToggleFullscreen}
            className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[10px] font-medium transition-colors ${btnOutlineCls}`}
            title={isFullscreen ? (zh ? '退出全屏' : 'Exit Fullscreen') : (zh ? '全屏查看' : 'Fullscreen')}
          >
            {isFullscreen ? <Minimize2 size={11} /> : <Maximize2 size={11} />}
            <span className="hidden sm:inline">{isFullscreen ? (zh ? '退出' : 'Exit') : (zh ? '全屏' : 'Full')}</span>
          </button>

          <button
            type="button"
            data-testid="room-inspector-toggle"
            onClick={() => setInspectorOpen(!inspectorOpen)}
            className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[10px] font-medium transition-colors ${
              inspectorOpen
                ? isDark
                  ? 'border-cyan-500/45 bg-cyan-500/15 text-cyan-300'
                  : 'border-cyan-300 bg-cyan-50 text-cyan-700'
                : btnOutlineCls
            }`}
            title={inspectorOpen ? (zh ? '收起右侧属性与工具栏' : 'Collapse Inspector') : (zh ? '展开右侧属性与工具栏' : 'Expand Inspector')}
          >
            {inspectorOpen ? <PanelRightClose size={11} /> : <PanelRightOpen size={11} />}
            <span>{inspectorOpen ? (zh ? '收起侧栏' : 'Hide Panel') : (zh ? '展开侧栏' : 'Inspector')}</span>
          </button>
        </div>
      </div>

      {/* ====================================================================
          ROW 2: 6-Business-View Strip + Concise Honest Legend (ROOM-007 + ROOM-013)
         ==================================================================== */}
      <div
        className={`z-20 flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5 text-[10px] ${subBarCls}`}
      >
        {/* 6 Business Views */}
        <div
          role="tablist"
          aria-label={zh ? '3D 机房业务视图' : '3D Room Business Views'}
          className={`flex flex-wrap items-center rounded-lg border p-0.5 ${segWrapCls}`}
        >
          {businessViewTabs.map(({ id, label, icon: Icon, activeCls }) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={businessView === id}
              data-testid={`room-view-${id}`}
              onClick={() => setBusinessView(id)}
              className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[10px] font-semibold transition-colors ${
                businessView === id ? activeCls : segInactiveCls
              }`}
            >
              <Icon size={10} />
              <span>{label}</span>
            </button>
          ))}
        </div>

        {/* Concise Active-View Honest Legend (Zero Canvas Occlusion) */}
        <div className={`flex flex-wrap items-center gap-2.5 ${mutedTextCls}`}>
          {businessView === 'standard' && (
            <>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-slate-500" />
                {zh ? '标准机柜' : 'Rack'}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-amber-400" />
                {zh ? 'ODF / 光纤槽' : 'ODF / Fiber'}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-sky-400" />
                {zh ? '冷通道 / 制冷' : 'Cold / CRAC'}
              </span>
              {!spatialLayout?.plan && !demo100Mode && (
                <span className="inline-flex items-center gap-1 rounded border border-dashed border-slate-400/70 px-1.5 py-0.25 text-[9.5px]">
                  {zh ? '示意布局' : 'Schematic'}
                </span>
              )}
            </>
          )}

          {businessView === 'capacity' && (
            <>
              <span className="font-semibold text-indigo-600 dark:text-indigo-300">
                {zh ? 'U位占用:' : 'U-Slot:'}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-slate-400" />
                0%
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-sky-500" />
                &lt;60%
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-amber-500" />
                60–85%
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-red-500" />
                ≥85%
              </span>
              <span className="font-mono font-medium">
                {roomAggregateMetrics.usedU.value ?? 0}/{roomAggregateMetrics.totalU}U
              </span>
            </>
          )}

          {businessView === 'power' && (
            <>
              <span className="font-semibold text-amber-600 dark:text-amber-300">
                {zh ? '电力负载:' : 'Power:'}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-sky-500" />
                &lt;35%
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-emerald-500" />
                35–60%
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-amber-500" />
                60–80%
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-rose-500" />
                ≥80%
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm border border-slate-400 bg-slate-300 dark:bg-slate-600" />
                {zh ? '暂无数据' : 'No Data'}
              </span>
              <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[9.5px] font-semibold text-amber-700 dark:text-amber-300">
                {roomAggregateMetrics.measuredPowerW.value !== null
                  ? `${(roomAggregateMetrics.measuredPowerW.value / 1000).toFixed(1)} kW (${zh ? 'PDU实测' : 'PDU'})`
                  : roomAggregateMetrics.ratedPowerW.value !== null
                    ? `${(roomAggregateMetrics.ratedPowerW.value / 1000).toFixed(1)} kW (${zh ? '台账额定' : 'Rated'})`
                    : zh
                      ? '暂无功耗数据'
                      : 'Power N/A'}
              </span>
            </>
          )}

          {businessView === 'thermal' && (
            <>
              <span className="font-semibold text-rose-600 dark:text-rose-300">
                {thermalLegendKind === 'realtime'
                  ? zh
                    ? '排风温度 (传感器实测):'
                    : 'Exhaust (Live Sensor):'
                  : thermalLegendKind === 'model_estimate'
                    ? zh
                      ? '排风温度 (模型估算):'
                      : 'Exhaust (Model Est.):'
                    : thermalLegendKind === 'simulation'
                      ? zh
                        ? '排风温度 (模拟演示):'
                        : 'Exhaust (Simulation):'
                      : zh
                        ? '排风温度:'
                        : 'Exhaust:'}
              </span>
              {thermalLegendKind !== 'no_data' && (
                <>
                  <span className="inline-flex items-center gap-1">
                    <span className="h-2 w-2 rounded-sm bg-sky-400" />
                    &lt;27°C
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <span className="h-2 w-2 rounded-sm bg-amber-400" />
                    27–34°C
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <span className="h-2 w-2 rounded-sm bg-orange-500" />
                    34–42°C
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <span className="h-2 w-2 rounded-sm bg-rose-600" />
                    ≥42°C
                  </span>
                </>
              )}
              <span className="inline-flex items-center gap-1 font-medium">
                <span className="h-2 w-2 rounded-sm border border-slate-400 bg-slate-300 dark:bg-slate-600" />
                {zh ? '暂无传感器数据' : 'No Sensor Data'}
              </span>
            </>
          )}

          {businessView === 'alert' && (
            <>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-full bg-emerald-500" />
                {zh ? '正常' : 'Normal'}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-full bg-amber-500" />
                {zh ? '告警' : 'Warning'}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-full bg-rose-500" />
                {zh ? '严重' : 'Critical'}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-full bg-blue-500" />
                {zh ? '维护' : 'Maint'}
              </span>
              <span className="inline-flex items-center gap-1 font-medium">
                <span className="h-2 w-2 rounded-full bg-slate-400" />
                {zh ? '状态未知' : 'Unknown'}
              </span>
            </>
          )}

          {businessView === 'optical' && (
            <>
              <span className="inline-flex items-center gap-1">
                <span className="inline-block h-0.5 w-3.5 bg-teal-500" />
                {zh ? `物理光路 (${physicalLinkCount})` : `Physical (${physicalLinkCount})`}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="inline-block h-0.5 w-3.5 border-t-2 border-dashed border-cyan-500" />
                {zh ? `逻辑/LLDP (${logicalLinkCount})` : `Logical (${logicalLinkCount})`}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-sm bg-amber-400" />
                {zh ? `ODF ${room.odfUnits.length}` : `ODF ${room.odfUnits.length}`}
              </span>
            </>
          )}
        </div>
      </div>

      {/* ====================================================================
          ROOM-014: Isolated Simulation Mode Prominent Amber Banner
         ==================================================================== */}
      {demo100Mode && (
        <div
          data-testid="room-simulation-banner"
          className="z-20 flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-amber-400/60 bg-amber-500/15 px-3 py-1.5 text-[11px] font-semibold text-amber-900 dark:border-amber-500/50 dark:bg-amber-950/70 dark:text-amber-200"
        >
          <div className="flex items-center gap-2">
            <AlertTriangle size={14} className="shrink-0 text-amber-600 dark:text-amber-400" />
            <span>
              {zh
                ? '演示/性能测试模式 · 不写入生产 CMDB · 不参与正式统计与告警'
                : 'Demo / Performance Sandbox · Read-only · Excluded from CMDB stats & alerts'}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <div
              className="inline-flex items-center rounded-md border border-amber-500/40 bg-white/70 p-0.5 text-[10px] dark:bg-slate-900/70"
              role="group"
              aria-label={zh ? '自动排布朝向' : 'Auto row facing'}
            >
              <button
                type="button"
                data-testid="room-facing-cold-aisle"
                onClick={() => setAutoFacingMode('cold_aisle')}
                className={`rounded px-2 py-0.5 font-semibold transition-colors ${
                  autoFacingMode === 'cold_aisle'
                    ? 'bg-amber-600 text-white'
                    : 'text-amber-900 hover:bg-amber-500/15 dark:text-amber-200'
                }`}
              >
                {zh ? '面对面冷热通道' : 'Cold/Hot Aisle'}
              </button>
              <button
                type="button"
                data-testid="room-facing-same-direction"
                onClick={() => setAutoFacingMode('same_direction')}
                className={`rounded px-2 py-0.5 font-semibold transition-colors ${
                  autoFacingMode === 'same_direction'
                    ? 'bg-amber-600 text-white'
                    : 'text-amber-900 hover:bg-amber-500/15 dark:text-amber-200'
                }`}
              >
                {zh ? '同向排列' : 'Same Direction'}
              </button>
            </div>
            <button
              type="button"
              data-testid="room-exit-simulation-btn"
              onClick={toggleDemo100Mode}
              className="rounded-md bg-amber-600 px-2.5 py-0.5 text-[10px] font-bold text-white shadow-sm transition-colors hover:bg-amber-700"
            >
              {zh ? '退出模拟' : 'Exit Simulation'}
            </button>
          </div>
        </div>
      )}

      {/* ====================================================================
          MAIN BODY: Flex Sibling 3D Canvas + Collapsible Right Inspector Panel
          (ROOM-012: Zero Canvas Occlusion!)
         ==================================================================== */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left/Center: 3D Canvas Viewport */}
        <div
          ref={canvasHostRef}
          className={`relative min-h-0 min-w-0 flex-1 overflow-hidden ${
            isPanActive ? 'cursor-grab active:cursor-grabbing' : ''
          }`}
          style={{ backgroundColor: canvasBgHex }}
        >
          {webglSupported ? (
            <Canvas
              frameloop={resolvedLayers.airflow ? 'always' : 'demand'}
              shadows={renderBudget.shadows}
              camera={{
                position: [
                  room.bounds.centerX + Math.min(28, Math.max(7.2, span * 0.56)),
                  Math.min(22, Math.max(5.8, span * 0.44)),
                  room.bounds.centerZ + Math.min(34, Math.max(8.4, span * 0.68)),
                ],
                fov: lowFovMode ? 22 : 38,
                near: 0.05,
                far: 320,
              }}
              dpr={renderBudget.dpr}
              gl={{
                antialias: true,
                alpha: false,
                powerPreference: graphicsMode === 'eco' ? 'default' : 'high-performance',
                toneMapping: THREE.ACESFilmicToneMapping,
                toneMappingExposure: isDark ? 1.06 : 1.02,
                preserveDrawingBuffer: false,
              }}
              onCreated={({ gl }) => {
                gl.domElement.addEventListener('webglcontextlost', (e) => {
                  e.preventDefault();
                });
              }}
            >
              <RoomLightingRig
                themeMode={themeMode}
                span={span}
                shadows={renderBudget.shadows}
                useIbl={renderBudget.useIbl}
              />

              <RoomCameraController
                room={room}
                preset={cameraPreset}
                activeZoneId={activeZoneId}
                selectedOdfId={selectedOdfId}
                presetNonce={presetNonce}
                selectedPlacement={selectedPlacement}
                controlsRef={controlsRef}
                lowFovMode={lowFovMode}
                viewportWidth={viewportWidth}
              />

              <DataCenterRoomContent
                room={room}
                placements={placements}
                rackDeviceSlots={rackDeviceSlots}
                selectedRackId={activeSelectedRackId}
                selectedOdfId={selectedOdfId}
                odfDoorOpen={odfDoorOpen}
                activeZoneId={activeZoneId}
                analysisMode={legacyAnalysisMode}
                businessView={businessView}
                themeMode={themeMode}
                cameraPreset={cameraPreset}
                layers={resolvedLayers}
                interRackLinks={interRackLinks}
                renderBudget={renderBudget}
                roomRootRef={roomRootRef}
                customModels={customModels}
                hoveredRackId={hoveredRackId}
                rackMetricsById={rackMetricsById}
                zh={zh}
                onSelectRack={handleSelectRackFromScene}
                onOpenRack={handleOpenRackSafe}
                onInspectOdf={handleInspectOdf}
                onHoverRack={setHoveredRackId}
                onSelectFacility={handleSelectFacility}
              />

              <OrbitControls
                ref={controlsRef}
                makeDefault
                autoRotate={false}
                target={[room.bounds.centerX, 1.15, room.bounds.centerZ]}
                enableDamping
                dampingFactor={0.08}
                screenSpacePanning
                zoomToCursor
                mouseButtons={mouseButtons}
                panSpeed={1.15}
                zoomSpeed={1.2}
                minDistance={1.4}
                maxDistance={150}
                maxPolarAngle={Math.PI / 2 - 0.04}
              />
            </Canvas>
          ) : (
            <div className="grid h-full content-start grid-cols-[repeat(auto-fill,minmax(140px,1fr))] gap-2 overflow-auto p-4">
              {visibleRacks.map(rack => (
                <button
                  key={rack.id}
                  type="button"
                  onClick={() => handleSelectRackFromScene(rack.id)}
                  onDoubleClick={() => handleOpenRackSafe(rack.id)}
                  className={`rounded-lg border p-3 text-left transition-colors ${
                    rack.id === activeSelectedRackId
                      ? 'border-cyan-500 bg-cyan-500/10'
                      : cardCls
                  }`}
                >
                  <div className="truncate font-semibold">{rack.name}</div>
                  <div className={`mt-1 truncate text-[10px] ${mutedTextCls}`}>
                    {rack.site_label} / {rack.floor || '—'} / {rack.room || '—'} / {rack.row || '—'}
                  </div>
                </button>
              ))}
            </div>
          )}

          {/* Non-intrusive Import / Export Status Toast (auto-dismissing) */}
          {ioNotice && (
            <div
              className={`absolute left-1/2 top-3 z-30 flex -translate-x-1/2 items-center gap-2 rounded-lg border px-3 py-1.5 text-[11px] font-medium shadow-lg ${
                ioNotice.tone === 'err'
                  ? isDark
                    ? 'border-rose-500/50 bg-rose-950/95 text-rose-200'
                    : 'border-rose-300 bg-rose-50 text-rose-800'
                  : isDark
                    ? 'border-teal-500/50 bg-slate-950/95 text-teal-200'
                    : 'border-teal-300 bg-white text-teal-800'
              }`}
            >
              <span>{ioNotice.text}</span>
              <button
                type="button"
                onClick={() => setIoNotice(null)}
                className="opacity-70 hover:opacity-100"
              >
                <X size={12} />
              </button>
            </div>
          )}
        </div>

        {/* ====================================================================
            COLLAPSIBLE RIGHT INSPECTOR SIDE PANEL (Flex Sibling — Zero Occlusion!)
           ==================================================================== */}
        {inspectorOpen && (
          <aside
            data-testid="room-right-inspector"
            className={`flex w-72 shrink-0 flex-col overflow-y-auto border-l text-xs xl:w-80 ${panelCls}`}
          >
            {/* 1. SELECTED ASSET CARD */}
            <div className={`border-b p-3 ${subtleDividerCls}`}>
              {selectedOdfUnit ? (
                /* --- Selected ODF Inspector --- */
                <div className="space-y-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <Network size={13} className="shrink-0 text-amber-500" />
                        <span className="truncate font-bold">{selectedOdfUnit.label}</span>
                      </div>
                      <div className={`mt-0.5 truncate text-[10px] ${mutedTextCls}`}>
                        {selectedOdfUnit.odfFrame
                          ? `${selectedOdfUnit.odfFrame.vendor || 'ODF'} ${selectedOdfUnit.odfFrame.model || ''} · ${selectedOdfUnit.odfFrame.site_label || ''}${selectedOdfUnit.odfFrame.room ? ` / ${selectedOdfUnit.odfFrame.room}` : ''}`
                          : zh
                            ? '规划示意位（尚未在 CMDB 中建档）'
                            : 'Schematic placeholder (unregistered in CMDB)'}
                      </div>
                    </div>
                    <span
                      className={`shrink-0 rounded border px-1.5 py-0.5 text-[9.5px] font-semibold ${
                        selectedOdfUnit.isPlaceholder
                          ? isDark
                            ? 'border-slate-600 bg-slate-800 text-slate-300'
                            : 'border-slate-300 bg-slate-100 text-slate-600'
                          : isDark
                            ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                            : 'border-emerald-200 bg-emerald-50 text-emerald-700'
                      }`}
                    >
                      {selectedOdfUnit.isPlaceholder
                        ? zh
                          ? '未建档'
                          : 'Placeholder'
                        : zh
                          ? 'CMDB 实态'
                          : 'CMDB Live'}
                    </span>
                  </div>

                  <div className="grid grid-cols-3 gap-1.5 text-center text-[10px]">
                    <div className={`rounded-lg border p-1.5 ${cardCls}`}>
                      <strong className="block font-mono text-amber-600 dark:text-amber-300">
                        {selectedOdfUnit.odfFrame
                          ? `${selectedOdfUnit.odfFrame.occupied_cores}/${selectedOdfUnit.odfFrame.total_cores}`
                          : `0/${selectedOdfUnit.fiberCores || 576}`}
                      </strong>
                      <span className={mutedTextCls}>{zh ? '在用/总芯' : 'Cores'}</span>
                    </div>
                    <div className={`rounded-lg border p-1.5 ${cardCls}`}>
                      <strong className="block font-mono">
                        {selectedOdfUnit.odfFrame ? `${selectedOdfUnit.odfFrame.utilization_pct}%` : '—'}
                      </strong>
                      <span className={mutedTextCls}>{zh ? '利用率' : 'Util'}</span>
                    </div>
                    <div className={`rounded-lg border p-1.5 ${cardCls}`}>
                      <strong
                        className={`block font-mono ${
                          (selectedOdfUnit.odfFrame?.fault_cores || 0) > 0
                            ? 'text-rose-600 dark:text-rose-400'
                            : 'text-emerald-600 dark:text-emerald-300'
                        }`}
                      >
                        {selectedOdfUnit.odfFrame
                          ? selectedOdfUnit.odfFrame.fault_cores > 0
                            ? `${selectedOdfUnit.odfFrame.fault_cores}${zh ? '故障' : 'Flt'}`
                            : `${selectedOdfUnit.odfFrame.tray_count}${zh ? '盘' : 'T'}`
                          : '12盘'}
                      </strong>
                      <span className={mutedTextCls}>
                        {(selectedOdfUnit.odfFrame?.fault_cores || 0) > 0
                          ? zh
                            ? '异常告警'
                            : 'Faults'
                          : zh
                            ? '熔配单元'
                            : 'Trays'}
                      </span>
                    </div>
                  </div>

                  {selectedOdfUnit.odfFrame?.trays && selectedOdfUnit.odfFrame.trays.length > 0 && (
                    <div className={`max-h-24 space-y-1 overflow-auto rounded-lg border p-1.5 text-[10px] ${cardCls}`}>
                      {selectedOdfUnit.odfFrame.trays.slice(0, 6).map(tray => {
                        const pct = Math.min(
                          100,
                          Math.round((tray.occupied_count / Math.max(1, tray.port_count)) * 100),
                        );
                        return (
                          <div key={tray.id} className="flex items-center gap-2">
                            <span className="w-8 shrink-0 font-mono font-bold">{tray.tray_code}</span>
                            <div
                              className={`h-1.5 flex-1 overflow-hidden rounded-full ${
                                isDark ? 'bg-slate-800' : 'bg-slate-200'
                              }`}
                            >
                              <div
                                className={`h-full rounded-full ${
                                  tray.fault_count > 0
                                    ? 'bg-rose-500'
                                    : tray.fiber_mode.includes('OM')
                                      ? 'bg-cyan-500'
                                      : 'bg-amber-400'
                                }`}
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                            <span className={`w-12 shrink-0 text-right font-mono text-[9.5px] ${mutedTextCls}`}>
                              {tray.occupied_count}/{tray.port_count}F
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setOdfDoorOpen(prev => !prev)}
                      className={`rounded-lg border px-2.5 py-1.5 text-[11px] font-medium ${btnOutlineCls}`}
                    >
                      {odfDoorOpen ? (zh ? '关门' : 'Close') : (zh ? '开门检视' : 'Open Door')}
                    </button>
                    <button
                      type="button"
                      onClick={() => navigateToOdfCmdb(selectedOdfUnit.odfFrame?.id)}
                      className="flex flex-1 items-center justify-center gap-1 rounded-lg bg-amber-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-amber-700"
                    >
                      <ExternalLink size={12} />
                      {selectedOdfUnit.isPlaceholder
                        ? zh
                          ? '去 CMDB 建档'
                          : 'Register ODF'
                        : zh
                          ? '进入 ODF 管理'
                          : 'Open ODF'}
                    </button>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedOdfId(null);
                      setOdfDoorOpen(false);
                    }}
                    className={`w-full text-center text-[10px] hover:underline ${mutedTextCls}`}
                  >
                    {zh ? '关闭 ODF 检视' : 'Dismiss ODF'}
                  </button>
                </div>
              ) : selectedFacility ? (
                /* --- Selected Infrastructure Facility Card --- */
                <div className="space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="truncate font-bold">{selectedFacility.label}</div>
                      <div className={`mt-0.5 text-[10px] ${mutedTextCls}`}>
                        {selectedFacility.sublabel || selectedFacility.kind.toUpperCase()}
                      </div>
                    </div>
                    <span className={`shrink-0 rounded border px-1.5 py-0.5 text-[9.5px] font-semibold ${cardCls}`}>
                      {getEntitySourceBadge(selectedFacility.entitySource, zh).label}
                    </span>
                  </div>
                  <div className={`rounded-lg border p-2 text-[10px] ${cardCls}`}>
                    <div className="flex justify-between">
                      <span className={mutedTextCls}>{zh ? '尺寸 (W×H×D)' : 'Size (W×H×D)'}</span>
                      <span className="font-mono">
                        {selectedFacility.width.toFixed(2)} × {selectedFacility.height.toFixed(2)} ×{' '}
                        {selectedFacility.depth.toFixed(2)} m
                      </span>
                    </div>
                    <div className="mt-1 flex justify-between">
                      <span className={mutedTextCls}>{zh ? '坐标 (X, Z)' : 'Pos (X, Z)'}</span>
                      <span className="font-mono">
                        {selectedFacility.position[0].toFixed(2)}, {selectedFacility.position[2].toFixed(2)} m
                      </span>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setSelectedFacility(null)}
                    className={`w-full rounded-lg border py-1 text-[10px] font-medium ${btnOutlineCls}`}
                  >
                    {zh ? '返回机柜详情' : 'Back to Rack Details'}
                  </button>
                </div>
              ) : selected && selectedMetrics ? (
                /* --- Selected Rack Asset Card (ROOM-012 + ROOM-004) --- */
                (() => {
                  const healthStatus: RoomHealthStatus = selectedMetrics.healthStatus.value ?? 'unknown';
                  const healthStyle = HEALTH_BADGE_STYLE[healthStatus];
                  const sourceBadge = getEntitySourceBadge(
                    demo100Mode ? 'simulation' : selectedPlacement?.entitySource,
                    zh,
                  );

                  const activePowerW =
                    selectedMetrics.measuredPowerW.value !== null
                      ? selectedMetrics.measuredPowerW.value
                      : selectedMetrics.ratedPowerW.value;
                  const activePowerSource: MetricSource =
                    selectedMetrics.measuredPowerW.value !== null
                      ? selectedMetrics.measuredPowerW.source
                      : selectedMetrics.ratedPowerW.source;
                  const activePowerKw =
                    activePowerW !== null ? (activePowerW / 1000).toFixed(2) : null;

                  const capacityKw =
                    selectedMetrics.powerDenominatorW !== null && selectedMetrics.powerDenominatorW > 0
                      ? (selectedMetrics.powerDenominatorW / 1000).toFixed(1)
                      : null;

                  const tempMetric = selectedMetrics.exhaustTempC;

                  const breadcrumbParts = [
                    selected.site_label || selected.datacenter,
                    selected.floor,
                    selected.room,
                    selected.row ? `${selected.row}${zh ? '列' : ''}` : '',
                  ].filter(Boolean);

                  return (
                    <div className="space-y-2.5" data-testid="room-selected-asset-card">
                      {/* Title + Health + Source Badges */}
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="truncate text-sm font-bold" title={selected.name}>
                            {selected.name}
                          </div>
                          <div
                            className={`mt-0.5 truncate text-[10px] ${mutedTextCls}`}
                            title={breadcrumbParts.join(' / ')}
                          >
                            {breadcrumbParts.length > 0 ? breadcrumbParts.join(' / ') : '—'}
                          </div>
                        </div>
                        <div className="flex shrink-0 flex-col items-end gap-1">
                          <span
                            className={`inline-flex items-center gap-1 rounded-full border px-1.5 py-0.5 text-[9.5px] font-semibold ${
                              isDark ? healthStyle.dark : healthStyle.light
                            }`}
                          >
                            <span className={`h-1.5 w-1.5 rounded-full ${healthStyle.dot}`} />
                            {getHealthStatusLabel(healthStatus, zh)}
                          </span>
                          <span
                            className={`rounded border px-1.5 py-0.25 text-[9px] font-medium ${
                              sourceBadge.tone === 'sim'
                                ? 'border-amber-400/50 bg-amber-500/15 text-amber-700 dark:text-amber-300'
                                : sourceBadge.tone === 'cmdb'
                                  ? isDark
                                    ? 'border-cyan-500/35 bg-cyan-500/10 text-cyan-300'
                                    : 'border-cyan-200 bg-cyan-50 text-cyan-700'
                                  : isDark
                                    ? 'border-slate-700 bg-slate-800 text-slate-300'
                                    : 'border-slate-200 bg-slate-100 text-slate-600'
                            }`}
                          >
                            {sourceBadge.label}
                          </span>
                        </div>
                      </div>

                      {/* 2x2 Honest Provenance Metrics Grid */}
                      <div className="grid grid-cols-2 gap-1.5">
                        {/* U-Slot Occupancy + Max Contiguous Free U */}
                        <div className={`rounded-lg border p-2 ${cardCls}`}>
                          <div className="flex items-center justify-between text-[9.5px]">
                            <span className={mutedTextCls}>{zh ? 'U位占用' : 'U-Slots'}</span>
                            <span className="font-mono font-semibold text-indigo-600 dark:text-indigo-300">
                              {selectedMetrics.uUtilizationPct.value ?? 0}%
                            </span>
                          </div>
                          <div className="mt-0.5 font-mono text-sm font-bold">
                            {selectedMetrics.usedU.value ?? 0}/{selectedMetrics.totalU}U
                          </div>
                          <div className={`mt-0.5 text-[9.5px] ${mutedTextCls}`}>
                            {selectedMetrics.maxContiguousFreeU.value !== null
                              ? zh
                                ? `最大连续空闲 ${selectedMetrics.maxContiguousFreeU.value}U`
                                : `Max contig free ${selectedMetrics.maxContiguousFreeU.value}U`
                              : zh
                                ? `空闲 ${selectedMetrics.freeU.value ?? '—'}U（待加载明细）`
                                : `Free ${selectedMetrics.freeU.value ?? '—'}U (layout pending)`}
                          </div>
                        </div>

                        {/* Power with Provenance Pill */}
                        <div className={`rounded-lg border p-2 ${cardCls}`}>
                          <div className="flex items-center justify-between gap-1 text-[9.5px]">
                            <span className={mutedTextCls}>{zh ? '功率' : 'Power'}</span>
                            <span
                              className={`rounded px-1 py-0.25 text-[8.5px] font-semibold ${
                                activePowerSource === 'realtime'
                                  ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                                  : activePowerSource === 'cmdb_calc'
                                    ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                                    : activePowerSource === 'simulation'
                                      ? 'bg-amber-500/20 text-amber-700 dark:text-amber-300'
                                      : isDark
                                        ? 'bg-slate-800 text-slate-400'
                                        : 'bg-slate-200 text-slate-600'
                              }`}
                            >
                              {getPowerProvenanceLabel(activePowerSource, zh)}
                            </span>
                          </div>
                          <div className="mt-0.5 font-mono text-sm font-bold text-amber-600 dark:text-amber-300">
                            {activePowerKw !== null ? `${activePowerKw} kW` : '—'}
                          </div>
                          <div className={`mt-0.5 text-[9.5px] ${mutedTextCls}`}>
                            {selectedMetrics.measuredPowerW.value !== null
                              ? zh
                                ? '实时 PDU 遥测'
                                : 'Live PDU telemetry'
                              : selectedMetrics.ratedPowerW.value !== null
                                ? zh
                                  ? '基于设备/机柜台账'
                                  : 'From CMDB ledger'
                                : zh
                                  ? '暂无功耗口径'
                                  : 'No power data'}
                          </div>
                        </div>

                        {/* Power Load % with Explicit Denominator */}
                        <div className={`rounded-lg border p-2 ${cardCls}`}>
                          <div className="flex items-center justify-between text-[9.5px]">
                            <span className={mutedTextCls}>{zh ? '电力负载' : 'Power Load'}</span>
                          </div>
                          <div className="mt-0.5 font-mono text-sm font-bold">
                            {selectedMetrics.powerLoadPct.value !== null
                              ? `${selectedMetrics.powerLoadPct.value}%`
                              : '—'}
                          </div>
                          <div className={`mt-0.5 truncate text-[9.5px] ${mutedTextCls}`}>
                            {capacityKw
                              ? zh
                                ? `分母 ${capacityKw} kW 额定容量`
                                : `of ${capacityKw} kW cap`
                              : zh
                                ? '未配置额定容量'
                                : 'Capacity unconfigured'}
                          </div>
                        </div>

                        {/* Exhaust Temperature (Honest Sensor vs Model Estimate vs No Data) */}
                        <div className={`rounded-lg border p-2 ${cardCls}`}>
                          <div className="flex items-center justify-between gap-1 text-[9.5px]">
                            <span className={mutedTextCls}>{zh ? '排风温度' : 'Exhaust'}</span>
                            <span
                              className={`rounded px-1 py-0.25 text-[8.5px] font-semibold ${
                                tempMetric.source === 'realtime'
                                  ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                                  : tempMetric.source === 'model_estimate'
                                    ? 'bg-sky-500/15 text-sky-700 dark:text-sky-300'
                                    : tempMetric.source === 'simulation'
                                      ? 'bg-amber-500/20 text-amber-700 dark:text-amber-300'
                                      : isDark
                                        ? 'bg-slate-800 text-slate-400'
                                        : 'bg-slate-200 text-slate-600'
                              }`}
                            >
                              {tempMetric.source === 'realtime'
                                ? zh
                                  ? '传感器实测'
                                  : 'Live'
                                : tempMetric.source === 'model_estimate'
                                  ? zh
                                    ? '模型估算'
                                    : 'Model Est.'
                                  : getMetricSourceLabel(tempMetric.source, zh)}
                            </span>
                          </div>
                          <div
                            className={`mt-0.5 font-mono text-sm font-bold ${
                              tempMetric.value === null
                                ? mutedTextCls
                                : tempMetric.value >= 34
                                  ? 'text-rose-600 dark:text-rose-400'
                                  : tempMetric.value >= 27
                                    ? 'text-amber-600 dark:text-amber-300'
                                    : 'text-sky-600 dark:text-sky-300'
                            }`}
                          >
                            {tempMetric.value !== null
                              ? `${tempMetric.value}°C`
                              : zh
                                ? '暂无传感器数据'
                                : 'No Sensor'}
                          </div>
                          {tempMetric.source === 'model_estimate' && tempMetric.formulaNote ? (
                            <button
                              type="button"
                              onClick={() => setFormulaExpanded(v => !v)}
                              className="mt-0.5 inline-flex items-center gap-0.5 text-[9.5px] font-medium text-cyan-600 hover:underline dark:text-cyan-400"
                            >
                              <Info size={9.5} />
                              {formulaExpanded
                                ? zh
                                  ? '收起估算说明'
                                  : 'Hide formula'
                                : zh
                                  ? '查看估算公式'
                                  : 'Formula'}
                            </button>
                          ) : (
                            <div className={`mt-0.5 truncate text-[9.5px] ${mutedTextCls}`}>
                              {tempMetric.source === 'no_data'
                                ? zh
                                  ? '未接入温度传感器'
                                  : 'No thermal sensor'
                                : tempMetric.source === 'realtime'
                                  ? zh
                                    ? '实测遥测值'
                                    : 'Sensor telemetry'
                                  : zh
                                    ? '沙箱仿真值'
                                    : 'Sandbox value'}
                            </div>
                          )}
                        </div>
                      </div>

                      {/* Expandable Formula Disclosure for Model-Estimated Temperature */}
                      {formulaExpanded && tempMetric.formulaNote && (
                        <div
                          className={`rounded-lg border px-2.5 py-2 text-[10px] leading-relaxed ${
                            isDark
                              ? 'border-sky-500/30 bg-sky-950/40 text-sky-200'
                              : 'border-sky-200 bg-sky-50 text-sky-900'
                          }`}
                        >
                          <div className="font-semibold">
                            {zh ? '温度模型估算说明（非真实传感器）' : 'Thermal Model Disclosure (Not Live Sensor)'}
                          </div>
                          <div className="mt-0.5 font-mono text-[9.5px] opacity-90">
                            {tempMetric.formulaNote}
                          </div>
                          {tempMetric.modelVersion && (
                            <div className="mt-0.5 text-[9px] opacity-70">
                              Model: {tempMetric.modelVersion}
                            </div>
                          )}
                        </div>
                      )}

                      {/* Primary Action CTA */}
                      {demo100Mode ? (
                        <div
                          className={`rounded-lg border border-amber-400/40 bg-amber-500/10 px-2.5 py-1.5 text-[10px] text-amber-800 dark:text-amber-200`}
                        >
                          {zh
                            ? '模拟沙箱机柜仅用于性能与视图演示，不可写入或打开生产单机柜 CMDB。'
                            : 'Simulation rack is sandbox-only and cannot open production CMDB.'}
                        </div>
                      ) : isSyntheticPreviewRack(selected) ? (
                        <div className="space-y-1.5">
                          <div className="rounded-lg border border-amber-400/40 bg-amber-500/10 px-2.5 py-1.5 text-[10px] text-amber-800 dark:text-amber-200">
                            {zh
                              ? '此机柜为 2D 平面图未绑定占位，前往 2D 平面图绑定实体 CMDB 机柜后即可下钻。'
                              : 'Unbound 2D plan placeholder — bind a CMDB rack in 2D plan to inspect.'}
                          </div>
                          {onGoTo2DLayout && (
                            <button
                              type="button"
                              onClick={onGoTo2DLayout}
                              className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-cyan-700"
                            >
                              <MapPin size={12} />
                              {zh ? '去 2D 绑定实体机柜' : 'Bind in 2D Plan'}
                            </button>
                          )}
                        </div>
                      ) : (
                        <button
                          type="button"
                          data-testid="room-enter-single-rack-btn"
                          onClick={() => handleOpenRackSafe(selected.id)}
                          className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-2 text-[11px] font-semibold text-white shadow-sm transition-colors hover:bg-cyan-700"
                        >
                          <ExternalLink size={12} />
                          {zh ? '进入单机柜 3D' : 'Open Single-Rack 3D'}
                        </button>
                      )}
                    </div>
                  );
                })()
              ) : (
                /* --- No Asset Selected: Room Overview Summary --- */
                <div className="space-y-2">
                  <div className="text-[11px] font-bold">
                    {zh ? '机房资产概览' : 'Room Asset Summary'}
                  </div>
                  <div className="grid grid-cols-2 gap-1.5 text-[10px]">
                    <div className={`rounded-lg border p-2 ${cardCls}`}>
                      <span className={mutedTextCls}>{zh ? '可见机柜' : 'Visible Racks'}</span>
                      <strong className="mt-0.5 block font-mono text-sm">
                        {effectiveRacks.length}
                      </strong>
                    </div>
                    <div className={`rounded-lg border p-2 ${cardCls}`}>
                      <span className={mutedTextCls}>{zh ? 'U位总占用' : 'Total U Used'}</span>
                      <strong className="mt-0.5 block font-mono text-sm">
                        {roomAggregateMetrics.usedU.value ?? 0}/{roomAggregateMetrics.totalU}U
                      </strong>
                    </div>
                  </div>
                  <p className={`text-[10px] ${mutedTextCls}`}>
                    {zh
                      ? '单击场景中的机柜、ODF 或设施即可查看真实台账与遥测口径；双击机柜直接进入单机柜 3D。'
                      : 'Click any rack, ODF, or facility in 3D to inspect; double-click a rack to open single-rack 3D.'}
                  </p>
                </div>
              )}

              {/* Unlocated Racks Expandable Disclosure (ROOM-001/003) */}
              {!demo100Mode && reconciliation && reconciliation.unlocatedRacks.length > 0 && (
                <div
                  className={`mt-2.5 rounded-lg border px-2.5 py-2 text-[10px] ${
                    isDark
                      ? 'border-amber-500/35 bg-amber-950/35 text-amber-200'
                      : 'border-amber-200 bg-amber-50 text-amber-900'
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => setUnlocatedExpanded(v => !v)}
                    className="flex w-full items-center justify-between font-semibold"
                  >
                    <span className="flex items-center gap-1">
                      <AlertTriangle size={11} className="shrink-0 text-amber-500" />
                      {zh
                        ? `${reconciliation.unlocatedRacks.length} 个已登记机柜待 2D 定位`
                        : `${reconciliation.unlocatedRacks.length} registered rack(s) unlocated`}
                    </span>
                    {unlocatedExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                  </button>
                  {unlocatedExpanded && (
                    <div className="mt-1.5 space-y-1">
                      <ul className="max-h-24 space-y-0.5 overflow-auto pl-3 text-[9.5px] opacity-90 list-disc">
                        {reconciliation.unlocatedRacks.slice(0, 12).map(r => (
                          <li key={r.id} className="truncate">
                            {r.name}
                          </li>
                        ))}
                        {reconciliation.unlocatedRacks.length > 12 && (
                          <li>
                            {zh
                              ? `… 等共 ${reconciliation.unlocatedRacks.length} 个`
                              : `… and ${reconciliation.unlocatedRacks.length - 12} more`}
                          </li>
                        )}
                      </ul>
                      {onGoTo2DLayout && (
                        <button
                          type="button"
                          onClick={onGoTo2DLayout}
                          className="mt-1 inline-flex items-center gap-1 rounded bg-amber-600 px-2 py-0.5 text-[9.5px] font-semibold text-white hover:bg-amber-700"
                        >
                          <MapPin size={10} />
                          {zh ? '去 2D 定位' : 'Locate in 2D'}
                        </button>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* 2. COLLAPSIBLE "设施图层" SECTION (ROOM-010 + ROOM-012) */}
            <div className={`border-b ${subtleDividerCls}`}>
              <button
                type="button"
                data-testid="room-section-layers"
                onClick={() => setLayersSectionOpen(v => !v)}
                className="flex w-full items-center justify-between px-3 py-2.5 text-left text-[11px] font-bold hover:bg-slate-500/5"
              >
                <span className="flex items-center gap-1.5">
                  <Layers size={13} className="text-cyan-600 dark:text-cyan-400" />
                  {zh ? '设施图层' : 'Facility Layers'}
                </span>
                {layersSectionOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              </button>
              {layersSectionOpen && (
                <div className="grid grid-cols-2 gap-1.5 px-3 pb-3">
                  {facilityLayerItems.map(({ key, label, icon: Icon, accent }) => {
                    const active = resolvedLayers[key];
                    return (
                      <button
                        key={key}
                        type="button"
                        role="switch"
                        aria-checked={active}
                        data-testid={`room-layer-${key}`}
                        onClick={() => updateLayers(prev => ({ ...prev, [key]: !prev[key] }))}
                        className={`flex items-center justify-between rounded-lg border px-2 py-1.5 text-[10.5px] font-medium transition-colors ${
                          active
                            ? isDark
                              ? 'border-cyan-500/40 bg-cyan-500/12 text-slate-100'
                              : 'border-cyan-300 bg-cyan-50/70 text-slate-900'
                            : isDark
                              ? 'border-slate-800 bg-slate-900/50 text-slate-500 hover:text-slate-300'
                              : 'border-slate-200 bg-slate-50 text-slate-400 hover:text-slate-600'
                        }`}
                      >
                        <span className="flex items-center gap-1.5 truncate">
                          <Icon size={11} className={active ? accent : 'opacity-50'} />
                          <span className="truncate">{label}</span>
                        </span>
                        <span
                          className={`inline-block h-2 w-2 shrink-0 rounded-full ${
                            active ? 'bg-cyan-500' : isDark ? 'bg-slate-700' : 'bg-slate-300'
                          }`}
                        />
                      </button>
                    );
                  })}
                  {!spatialOverrides && (
                    <div className="col-span-2 mt-1 flex items-center justify-between gap-2 rounded-lg border px-2 py-1.5 text-[10.5px]" style={{ borderColor: isDark ? 'rgb(30 41 59)' : 'rgb(226 232 240)' }}>
                      <span className="shrink-0 font-medium" style={{ color: isDark ? '#94a3b8' : '#64748b' }}>
                        {zh ? '自动排布朝向' : 'Row Facing'}
                      </span>
                      <div className="inline-flex rounded-md p-0.5" style={{ background: isDark ? 'rgba(15,23,42,0.85)' : '#f1f5f9' }}>
                        <button
                          type="button"
                          onClick={() => setAutoFacingMode('cold_aisle')}
                          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold transition-colors ${
                            autoFacingMode === 'cold_aisle'
                              ? 'bg-cyan-600 text-white'
                              : isDark
                                ? 'text-slate-400 hover:text-slate-200'
                                : 'text-slate-600 hover:text-slate-900'
                          }`}
                        >
                          {zh ? '面对面' : 'Aisle'}
                        </button>
                        <button
                          type="button"
                          onClick={() => setAutoFacingMode('same_direction')}
                          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold transition-colors ${
                            autoFacingMode === 'same_direction'
                              ? 'bg-cyan-600 text-white'
                              : isDark
                                ? 'text-slate-400 hover:text-slate-200'
                                : 'text-slate-600 hover:text-slate-900'
                          }`}
                        >
                          {zh ? '同向' : 'Unified'}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* 3. COLLAPSIBLE "高级与诊断工具" SECTION (ROOM-012 + ROOM-006 + ROOM-016 + ROOM-014) */}
            <div className="flex-1">
              <button
                type="button"
                data-testid="room-section-advanced"
                onClick={() => setAdvancedSectionOpen(v => !v)}
                className="flex w-full items-center justify-between px-3 py-2.5 text-left text-[11px] font-bold hover:bg-slate-500/5"
              >
                <span className="flex items-center gap-1.5">
                  <Wrench size={13} className="text-slate-500 dark:text-slate-400" />
                  {zh ? '高级与诊断工具' : 'Advanced & Diagnostics'}
                  {spatialIntegrityReport.issues.length > 0 && (
                    <span className="rounded-full bg-amber-500/20 px-1.5 py-0.25 text-[9px] font-semibold text-amber-700 dark:text-amber-300">
                      {spatialIntegrityReport.issues.length}
                    </span>
                  )}
                </span>
                {advancedSectionOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              </button>

              {advancedSectionOpen && (
                <div className="space-y-3 px-3 pb-4 text-[10.5px]">
                  {/* A. Spatial Collision & Integrity Inspection (ROOM-006) */}
                  <div className={`rounded-lg border p-2.5 ${cardCls}`}>
                    <div className="flex items-center justify-between">
                      <span className="font-semibold">
                        {zh ? '空间碰撞检查' : 'Spatial Collision Check'}
                      </span>
                      {spatialIntegrityReport.valid ? (
                        <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[9.5px] font-semibold text-emerald-700 dark:text-emerald-300">
                          <CheckCircle2 size={10} />
                          {zh ? '0 冲突' : 'Clean'}
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded bg-rose-500/15 px-1.5 py-0.5 text-[9.5px] font-semibold text-rose-700 dark:text-rose-300">
                          <AlertTriangle size={10} />
                          {zh
                            ? `${spatialIntegrityReport.errorCount} 冲突 / ${spatialIntegrityReport.warningCount} 警告`
                            : `${spatialIntegrityReport.errorCount} err / ${spatialIntegrityReport.warningCount} warn`}
                        </span>
                      )}
                    </div>
                    <div className={`mt-1 text-[9.5px] ${mutedTextCls}`}>
                      {zh
                        ? `已检查 ${spatialIntegrityReport.checkedItemCount} 个空间对象（越界 / 占地面重叠 / 墙柱与桥架冲突）`
                        : `Checked ${spatialIntegrityReport.checkedItemCount} objects (bounds, overlaps, walls/trays)`}
                    </div>
                    {spatialIntegrityReport.issues.length > 0 && (
                      <div className="mt-2 max-h-36 space-y-1.5 overflow-auto">
                        {spatialIntegrityReport.issues.slice(0, 15).map(issue => (
                          <div
                            key={issue.id}
                            className={`flex items-start justify-between gap-1.5 rounded border p-1.5 text-[9.5px] ${
                              issue.severity === 'error'
                                ? isDark
                                  ? 'border-rose-500/35 bg-rose-950/30 text-rose-200'
                                  : 'border-rose-200 bg-rose-50 text-rose-800'
                                : isDark
                                  ? 'border-amber-500/35 bg-amber-950/30 text-amber-200'
                                  : 'border-amber-200 bg-amber-50 text-amber-800'
                            }`}
                          >
                            <div className="min-w-0 flex-1">
                              <div className="truncate font-semibold">{issue.itemLabel}</div>
                              <div className="line-clamp-2 opacity-90">{issue.message}</div>
                            </div>
                            <button
                              type="button"
                              onClick={() => handleJumpToSpatialItem(issue.itemId)}
                              className="inline-flex shrink-0 items-center gap-0.5 rounded bg-cyan-600 px-1.5 py-0.5 text-[9px] font-semibold text-white hover:bg-cyan-700"
                            >
                              <Crosshair size={9} />
                              {zh ? '定位' : 'Focus'}
                            </button>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* B. GLB Import / Export + Active GLB Transform Controls (ROOM-016) */}
                  <div className={`space-y-2 rounded-lg border p-2.5 ${cardCls}`}>
                    <div className="font-semibold">{zh ? 'GLB 3D 模型导入 / 导出' : 'GLB Import / Export'}</div>
                    <div className="grid grid-cols-2 gap-1.5">
                      <button
                        type="button"
                        disabled={exportBusy !== null}
                        data-testid="room-import-glb-btn"
                        onClick={() => glbFileInputRef.current?.click()}
                        className={`inline-flex items-center justify-center gap-1 rounded-lg border px-2 py-1.5 text-[10px] font-semibold disabled:opacity-50 ${btnOutlineCls}`}
                      >
                        <Upload size={11} />
                        {zh ? '导入 GLB' : 'Import GLB'}
                      </button>
                      <button
                        type="button"
                        disabled={exportBusy !== null}
                        data-testid="room-export-menu-btn"
                        onClick={handleExportGlb}
                        className={`inline-flex items-center justify-center gap-1 rounded-lg border px-2 py-1.5 text-[10px] font-semibold disabled:opacity-50 ${btnOutlineCls}`}
                      >
                        <Download size={11} />
                        {exportBusy === 'glb' ? (zh ? '导出中…' : 'Exporting…') : (zh ? '导出 GLB' : 'Export GLB')}
                      </button>
                    </div>

                    {activeCustomModel && (
                      <div className={`space-y-1.5 rounded-lg border p-2 text-[10px] ${panelCls}`}>
                        <div className="flex items-center justify-between gap-1">
                          <span className="truncate font-semibold" title={activeCustomModel.name}>
                            {activeCustomModel.name}
                          </span>
                          <button
                            type="button"
                            onClick={() => removeCustomModel(activeCustomModel.id)}
                            className="rounded p-0.5 text-rose-500 hover:bg-rose-500/10"
                            title={zh ? '移除该导入模型' : 'Remove imported GLB'}
                          >
                            <Trash2 size={11} />
                          </button>
                        </div>
                        {customModels.length > 1 && (
                          <select
                            value={activeCustomModel.id}
                            onChange={e => setActiveCustomModelId(e.target.value)}
                            className={`w-full rounded border px-1.5 py-0.5 text-[10px] ${btnOutlineCls}`}
                          >
                            {customModels.map((m, idx) => (
                              <option key={m.id} value={m.id}>
                                #{idx + 1} {m.name}
                              </option>
                            ))}
                          </select>
                        )}
                        <div className="flex flex-wrap items-center gap-1">
                          <button
                            type="button"
                            onClick={() =>
                              updateActiveCustomModel(m => ({ ...m, rotationY: m.rotationY + Math.PI / 2 }))
                            }
                            className={`inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 ${btnOutlineCls}`}
                          >
                            <RotateCw size={10} /> 90°
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              updateActiveCustomModel(m => ({
                                ...m,
                                scale: Number(Math.max(0.25, m.scale * 0.85).toFixed(2)),
                              }))
                            }
                            className={`rounded border px-1.5 py-0.5 ${btnOutlineCls}`}
                          >
                            -
                          </button>
                          <span className="font-mono text-[9.5px]">{activeCustomModel.scale}×</span>
                          <button
                            type="button"
                            onClick={() =>
                              updateActiveCustomModel(m => ({
                                ...m,
                                scale: Number(Math.min(4, m.scale * 1.15).toFixed(2)),
                              }))
                            }
                            className={`rounded border px-1.5 py-0.5 ${btnOutlineCls}`}
                          >
                            +
                          </button>
                          {(
                            [
                              { label: '←', dx: -0.3, dz: 0 },
                              { label: '→', dx: 0.3, dz: 0 },
                              { label: '↑', dx: 0, dz: -0.3 },
                              { label: '↓', dx: 0, dz: 0.3 },
                            ] as const
                          ).map(nudge => (
                            <button
                              key={nudge.label}
                              type="button"
                              onClick={() =>
                                updateActiveCustomModel(m => ({
                                  ...m,
                                  position: [
                                    Number((m.position[0] + nudge.dx).toFixed(2)),
                                    m.position[1],
                                    Number((m.position[2] + nudge.dz).toFixed(2)),
                                  ],
                                }))
                              }
                              className={`rounded border px-1 py-0.5 ${btnOutlineCls}`}
                            >
                              {nudge.label}
                            </button>
                          ))}
                        </div>
                        {selectedPlacement && (
                          <button
                            type="button"
                            onClick={() =>
                              updateActiveCustomModel(m => ({
                                ...m,
                                position: [
                                  selectedPlacement.position[0],
                                  0,
                                  Number((selectedPlacement.position[2] + selectedPlacement.facing * 1.05).toFixed(2)),
                                ],
                                attachedRackId: selectedPlacement.rack.id,
                              }))
                            }
                            className="w-full rounded border border-cyan-500/40 bg-cyan-500/10 py-1 text-[10px] font-medium text-cyan-700 hover:bg-cyan-500/20 dark:text-cyan-300"
                          >
                            {zh ? '移至当前选中机柜前方' : 'Snap in front of selected rack'}
                          </button>
                        )}
                      </div>
                    )}
                  </div>

                  {/* C. Blueprint & Scene JSON Export / Import (ROOM-016) */}
                  <div className={`space-y-1.5 rounded-lg border p-2.5 ${cardCls}`}>
                    <div className="font-semibold">{zh ? 'JSON 蓝图导出 / 校验导入' : 'JSON Export / Validate'}</div>
                    <div className="grid grid-cols-2 gap-1.5">
                      <button
                        type="button"
                        disabled={exportBusy !== null}
                        onClick={handleExportBlueprintJson}
                        className={`inline-flex items-center justify-center gap-1 rounded-lg border px-2 py-1.5 text-[10px] font-medium disabled:opacity-50 ${btnOutlineCls}`}
                      >
                        <FileJson size={11} />
                        {zh ? '导出蓝图' : 'Blueprint'}
                      </button>
                      <button
                        type="button"
                        disabled={exportBusy !== null}
                        onClick={() => jsonFileInputRef.current?.click()}
                        className={`inline-flex items-center justify-center gap-1 rounded-lg border px-2 py-1.5 text-[10px] font-medium disabled:opacity-50 ${btnOutlineCls}`}
                      >
                        <Upload size={11} />
                        {zh ? '导入校验' : 'Validate JSON'}
                      </button>
                    </div>
                    <button
                      type="button"
                      disabled={exportBusy !== null}
                      onClick={handleExportThreeSceneJson}
                      className={`flex w-full items-center justify-center gap-1 rounded-lg border px-2 py-1 text-[10px] font-medium disabled:opacity-50 ${btnOutlineCls}`}
                    >
                      <FileJson size={11} />
                      {zh ? '导出 Three.js 场景 (.scene.json)' : 'Export Three.js Scene JSON'}
                    </button>
                  </div>

                  {/* D. Rendering, Camera & Interaction Controls */}
                  <div className={`space-y-2 rounded-lg border p-2.5 ${cardCls}`}>
                    <div className="font-semibold">{zh ? '视图与性能偏好' : 'Viewport & Performance'}</div>
                    <div className="flex items-center justify-between gap-2">
                      <span className={mutedTextCls}>{zh ? '渲染画质' : 'Graphics'}</span>
                      <button
                        type="button"
                        data-testid="room-graphics-toggle"
                        onClick={toggleGraphicsMode}
                        title={gpuProfile.renderer ? `GPU: ${gpuProfile.renderer}` : undefined}
                        className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-semibold ${btnOutlineCls}`}
                      >
                        {graphicsMode === 'eco' ? <Cpu size={10} /> : <Sparkles size={10} />}
                        {graphicsMode === 'eco' ? (zh ? '核显流畅' : 'iGPU Eco') : (zh ? '高清画质' : 'High')}
                      </button>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className={mutedTextCls}>{zh ? '鼠标左键' : 'Left Drag'}</span>
                      <div className={`flex items-center rounded-md border p-0.5 ${segWrapCls}`}>
                        <button
                          type="button"
                          onClick={() => setInteractionMode('orbit')}
                          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[9.5px] font-medium ${
                            interactionMode === 'orbit' ? 'bg-cyan-600 text-white' : segInactiveCls
                          }`}
                        >
                          <Rotate3d size={9.5} />
                          {zh ? '旋转' : 'Orbit'}
                        </button>
                        <button
                          type="button"
                          onClick={() => setInteractionMode('pan')}
                          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[9.5px] font-medium ${
                            interactionMode === 'pan' ? 'bg-amber-600 text-white' : segInactiveCls
                          }`}
                        >
                          <Hand size={9.5} />
                          {zh ? '平移' : 'Pan'}
                        </button>
                      </div>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className={mutedTextCls}>{zh ? '投影镜头' : 'Lens'}</span>
                      <button
                        type="button"
                        onClick={() => setLowFovMode(v => !v)}
                        className={`rounded-md border px-2 py-0.5 text-[10px] font-medium ${btnOutlineCls}`}
                      >
                        {lowFovMode ? (zh ? '低透视 (工程)' : 'Low-FOV') : (zh ? '标准透视' : 'Perspective')}
                      </button>
                    </div>
                    <div className="flex flex-wrap gap-1 pt-0.5">
                      <button
                        type="button"
                        onClick={() => applyPreset('aisle', null)}
                        className={`rounded border px-1.5 py-0.5 text-[9.5px] ${btnOutlineCls}`}
                      >
                        {zh ? '冷通道视角' : 'Aisle'}
                      </button>
                      <button
                        type="button"
                        onClick={() => applyPreset('section', null)}
                        className={`rounded border px-1.5 py-0.5 text-[9.5px] ${btnOutlineCls}`}
                      >
                        {zh ? '侧视剖面' : 'Section'}
                      </button>
                      {room.odfUnits.length > 0 && (
                        <button
                          type="button"
                          onClick={() => applyPreset('odf_inside', 'zone-odf')}
                          className={`rounded border px-1.5 py-0.5 text-[9.5px] ${btnOutlineCls}`}
                        >
                          {zh ? 'ODF 内部' : 'ODF Inside'}
                        </button>
                      )}
                    </div>
                  </div>

                  {/* E. Isolated 100-Rack Performance Test Sandbox (ROOM-014) */}
                  <div className={`space-y-1.5 rounded-lg border p-2.5 ${cardCls}`}>
                    <div className="font-semibold">{zh ? '性能压测沙箱' : 'Performance Sandbox'}</div>
                    <p className={`text-[9.5px] ${mutedTextCls}`}>
                      {zh
                        ? '加载 100 柜隔离仿真数据验证渲染流畅度，绝不写入生产 CMDB 或污染告警。'
                        : 'Load 100 isolated synthetic racks for performance testing (never touches CMDB).'}
                    </p>
                    <button
                      type="button"
                      data-testid="room-demo-100-btn"
                      onClick={toggleDemo100Mode}
                      className={`flex w-full items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[10.5px] font-semibold transition-colors ${
                        demo100Mode
                          ? 'border-amber-500 bg-amber-600 text-white hover:bg-amber-700'
                          : isDark
                            ? 'border-amber-500/40 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25'
                            : 'border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100'
                      }`}
                    >
                      <Boxes size={12} />
                      {demo100Mode
                        ? zh
                          ? '退出模拟 100 柜'
                          : 'Exit 100-Rack Sandbox'
                        : zh
                          ? '模拟 100 柜性能测试'
                          : 'Simulate 100 Racks'}
                    </button>
                  </div>
                </div>
              )}
            </div>
          </aside>
        )}
      </div>
    </div>
  );
};
