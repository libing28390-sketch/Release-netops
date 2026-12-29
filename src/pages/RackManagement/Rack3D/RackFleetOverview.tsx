import { roomCameraRange } from './CameraController';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Canvas } from '@react-three/fiber';
import { OrbitControls } from '@react-three/drei';
import * as THREE from 'three';
import {
  Activity, AlertTriangle, Box, Boxes, Building2, Cable, CheckCircle2, ChevronDown, ChevronRight,
  Compass, Cpu, Crosshair, Download, ExternalLink, FileJson, Flame, Gauge, Hand, Info, Layers, List,
  MapPin, Maximize2, Minimize2, Moon, Network, PanelRightClose, PanelRightOpen, Rotate3d,
  RotateCcw, RotateCw, ShieldAlert, Snowflake, Sparkles, Sun, Trash2, Upload, Wind, Wrench, X, Zap,
} from 'lucide-react';
import { RackLayout, RackSummary } from '../types';
import { API } from '../constants';
import { authHeaders } from '../helpers';
import { buildDcimOdfRoute } from '../../../domain/dcimRoutes';
import { useSystem } from '../../../hooks/useSystem';
import { useIsMobile } from '../../../hooks/useIsMobile';
import { MobileBottomSheet } from '../../../components/ui/MobileBottomSheet';
import { MobileCard, MobileCardField, MobileCardList } from '../../../components/ui/MobileCardList';
import {
  AutoRowFacingMode, buildDataCenterRoomModel, buildRackFleetLayout, DataCenterEquipmentPlacement,
  extractRoomSpatialCheckItems, OdfFrameRoomInput, SceneEntitySource, validateRoomSpatialIntegrity,
} from './fleetLayout';
import {
  computeRackMetrics, computeRoomAggregateMetrics, createSimulationRacks, filterProductionRacks,
  getHealthStatusLabel, getMetricSourceLabel, isSimulationRack, isSyntheticPreviewRack,
  MetricSource, RackMetricsSnapshot, reconcileRoomAssets, RoomHealthStatus,
} from './roomMetrics';
import { buildSpatial3DOverrides, type SpatialPlanLayout } from '../spatialCoordinates';
import { isWebGLAvailable } from './utils/webgl';
import { detectGpuProfile, GraphicsQualityMode, loadGraphicsPreference, resolveEffectiveDpr, resolveRoomRenderBudget, saveGraphicsPreference } from './gpuProfile';
import {
  DataCenterRoomContent, DEFAULT_ROOM_LAYERS, InterRackLink, RackSyncedDeviceSlot,
  resolveRoomLayers, ROOM_THEME_PALETTES, RoomAnalysisMode, RoomBusinessView, RoomCameraController,
  RoomCameraPreset, RoomLayerVisibility, RoomLightingRig, RoomSceneRackPlacement, RoomThemeMode,
} from './DataCenterRoomScene';
import {
  disposeGlbObject, exportRoomToBlueprintJson, exportRoomToGlb, exportRoomToThreeSceneJson,
  ImportedGlbAsset, parseAndValidateRoomBlueprintJson, parseLocalGlbFile, triggerBrowserDownload,
} from './roomSerialization';

export interface RackFleetOverviewProps {
  racks: RackSummary[]; selectedRackId: string;
  onSelectRack: (rackId: string) => void; onOpenRack: (rackId: string) => void;
  onOpenOdfManager?: (frameId?: string) => void; onGoTo2DLayout?: () => void;
  spatialLayout?: SpatialPlanLayout | null; roomName?: string;
  unfilteredRegisteredCount?: number; hasActiveFilters?: boolean; focusRackNonce?: number;
  businessView?: RoomBusinessView; onBusinessViewChange?: (view: RoomBusinessView) => void;
  cameraPreset?: RoomCameraPreset; onCameraPresetChange?: (preset: RoomCameraPreset) => void;
  themeMode?: RoomThemeMode; onThemeModeChange?: (mode: RoomThemeMode) => void;
  inspectorOpen?: boolean; onInspectorOpenChange?: (open: boolean) => void;
  layers?: RoomLayerVisibility; onLayersChange?: (layers: RoomLayerVisibility) => void;
  zh: boolean;
}

type EntitySourceKey = SceneEntitySource | 'simulation';
type EntitySourceTone = 'cmdb' | 'plan' | 'schematic' | 'sim' | 'glb';
type ResolvedLayers = ReturnType<typeof resolveRoomLayers>;
type IconComp = React.ComponentType<{ size?: number; className?: string }>;

const HEALTH_BADGE_STYLE: Record<RoomHealthStatus, { light: string; dark: string; dot: string }> = {
  normal: { light: 'border-emerald-200 bg-emerald-50 text-emerald-700', dark: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300', dot: 'bg-emerald-500' },
  warning: { light: 'border-amber-200 bg-amber-50 text-amber-700', dark: 'border-amber-500/40 bg-amber-500/15 text-amber-300', dot: 'bg-amber-500' },
  critical: { light: 'border-rose-200 bg-rose-50 text-rose-700', dark: 'border-rose-500/40 bg-rose-500/15 text-rose-300', dot: 'bg-rose-500' },
  maintenance: { light: 'border-blue-200 bg-blue-50 text-blue-700', dark: 'border-blue-500/40 bg-blue-500/15 text-blue-300', dot: 'bg-blue-500' },
  unknown: { light: 'border-slate-200 bg-slate-100 text-slate-600', dark: 'border-slate-600/70 bg-slate-800/80 text-slate-300', dot: 'bg-slate-400' },
};
const ENTITY_SOURCE_META: Record<EntitySourceKey, { zh: string; en: string; tone: EntitySourceTone }> = {
  simulation: { zh: '模拟演示', en: 'Simulation', tone: 'sim' },
  imported_glb: { zh: '导入模型', en: 'Imported GLB', tone: 'glb' },
  plan_item: { zh: '2D 规划位', en: '2D Plan Item', tone: 'plan' },
  schematic: { zh: '示意布局', en: 'Schematic', tone: 'schematic' },
  cmdb_asset: { zh: 'CMDB 实态', en: 'CMDB Live', tone: 'cmdb' },
};
const POWER_PROVENANCE_LABELS: Record<MetricSource, [string, string]> = {
  realtime: ['PDU实测', 'PDU Live'], cmdb_calc: ['台账额定', 'Rated Ledger'],
  simulation: ['模拟数据', 'Simulated'], model_estimate: ['模型估算', 'Estimated'], no_data: ['暂无数据', 'No Data'],
};
const DEVICE_INDEX_KEYS = ['id', 'network_device_id', 'name', 'network_hostname', 'hostname', 'physical_hostname'] as const;
const NUDGE_STEPS = [{ label: '←', dx: -0.3, dz: 0 }, { label: '→', dx: 0.3, dz: 0 }, { label: '↑', dx: 0, dz: -0.3 }, { label: '↓', dx: 0, dz: 0.3 }] as const;
const FACILITY_LAYER_DEFS: ReadonlyArray<{ key: keyof ResolvedLayers; zh: string; en: string; icon: IconComp; accent: string }> = [
  { key: 'racks', zh: '机柜', en: 'Racks', icon: Box, accent: 'text-cyan-500' },
  { key: 'odf', zh: 'ODF', en: 'ODF', icon: Network, accent: 'text-amber-500' },
  { key: 'trays', zh: '桥架', en: 'Trays', icon: Cable, accent: 'text-yellow-500' },
  { key: 'coldAisle', zh: '冷通道', en: 'Cold Aisle', icon: Compass, accent: 'text-sky-500' },
  { key: 'cooling', zh: '制冷', en: 'Cooling', icon: Snowflake, accent: 'text-blue-500' },
  { key: 'fire', zh: '消防', en: 'Fire', icon: ShieldAlert, accent: 'text-rose-500' },
  { key: 'walls', zh: '墙体', en: 'Walls', icon: Building2, accent: 'text-slate-500' },
  { key: 'airflow', zh: '气流', en: 'Airflow', icon: Wind, accent: 'text-emerald-500' },
];
const BUSINESS_VIEW_DEFS: ReadonlyArray<{ id: RoomBusinessView; zh: string; en: string; icon: IconComp; activeCls: string }> = [
  { id: 'standard', zh: '标准', en: 'Standard', icon: Activity, activeCls: 'bg-cyan-600 text-white shadow-sm' },
  { id: 'capacity', zh: '容量', en: 'Capacity', icon: Gauge, activeCls: 'bg-indigo-600 text-white shadow-sm' },
  { id: 'power', zh: '电力', en: 'Power', icon: Zap, activeCls: 'bg-amber-600 text-white shadow-sm' },
  { id: 'thermal', zh: '热力', en: 'Thermal', icon: Flame, activeCls: 'bg-rose-600 text-white shadow-sm' },
  { id: 'alert', zh: '告警', en: 'Alert', icon: AlertTriangle, activeCls: 'bg-red-600 text-white shadow-sm' },
  { id: 'optical', zh: '光路', en: 'Optical', icon: Network, activeCls: 'bg-teal-600 text-white shadow-sm' },
];
const CAMERA_TAB_DEFS = [{ id: 'overview', zh: '全景', en: 'Overview' }, { id: 'top', zh: '俯视', en: 'Top' }, { id: 'cutaway', zh: '剖切', en: 'Cutaway' }] as const;
const THERMAL_TITLE_MAP = {
  realtime: ['排风温度 (传感器实测):', 'Exhaust (Live Sensor):'],
  model_estimate: ['排风温度 (模型估算):', 'Exhaust (Model Est.):'],
  simulation: ['排风温度 (模拟演示):', 'Exhaust (Simulation):'],
  no_data: ['排风温度:', 'Exhaust:'],
} as const;

const getEntitySourceBadge = (source: EntitySourceKey | undefined, zh: boolean) => {
  const m = ENTITY_SOURCE_META[source ?? 'cmdb_asset'] ?? ENTITY_SOURCE_META.cmdb_asset;
  return { label: zh ? m.zh : m.en, tone: m.tone };
};
const getPowerProvenanceLabel = (s: MetricSource, zh: boolean) => (POWER_PROVENANCE_LABELS[s] ?? POWER_PROVENANCE_LABELS.no_data)[zh ? 0 : 1];
const getMetricPillCls = (source: MetricSource, isDark: boolean) =>
  source === 'realtime' ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
    : source === 'cmdb_calc' ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
    : source === 'model_estimate' ? 'bg-sky-500/15 text-sky-700 dark:text-sky-300'
    : source === 'simulation' ? 'bg-amber-500/20 text-amber-700 dark:text-amber-300'
    : isDark ? 'bg-slate-800 text-slate-400' : 'bg-slate-200 text-slate-600';
const syncLayerAliases = (next: ResolvedLayers): RoomLayerVisibility => ({
  racks: next.racks, odf: next.odf, trays: next.trays, coldAisle: next.coldAisle, containment: next.coldAisle,
  cooling: next.cooling, fire: next.fire, fireMep: next.fire, walls: next.walls, architecture: next.walls, airflow: next.airflow,
});
function useControlledState<T>(controlled: T | undefined, defaultValue: T, onChange?: (next: T) => void): [T, (next: T) => void] {
  const [internal, setInternal] = useState<T>(defaultValue);
  const setValue = useCallback((next: T) => { setInternal(next); onChange?.(next); }, [onChange]);
  return [controlled ?? internal, setValue];
}
const createSyntheticPreviewRack = (item: { id: string; label: string; mountSurface?: string }, planName: string): RackSummary => ({
  id: `__preview__:${item.id}`, name: item.label, datacenter: planName || 'PLAN', room: planName || '', row: '2D',
  total_u: 42, description: '', status: 'active', created_at: '', updated_at: '', site_label: planName || '',
  device_count: 0, front_used: 0, rear_used: 0, used_u: 0, available_u: 42, u_utilization_pct: 0,
  power_used_watts: 0, power_utilization_pct: 0, monitored_device_count: 0, healthy_device_count: 0,
  offline_device_count: 0, unknown_monitoring_device_count: 0, unlinked_asset_count: 0,
  unmonitored_device_count: 0, invalid_device_count: 0, health_status: 'unknown', data_quality_status: 'empty',
  mount_form: item.mountSurface === 'pillar' ? 'pillar_mount' : item.mountSurface === 'wall' ? 'wall_mount' : 'floor_standing',
});
const indexDeviceKeys = (entry: Record<string, any>, rackId: string, map: Map<string, string>) => {
  for (const field of DEVICE_INDEX_KEYS) { if (entry[field]) map.set(String(entry[field]).trim().toLowerCase(), rackId); }
};
const getFileStamp = () => new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);

const LegendChip: React.FC<{ swatchCls: string; label: string; className?: string }> = ({ swatchCls, label, className }) => (
  <span className={`inline-flex items-center gap-1 ${className ?? ''}`}><span className={swatchCls} />{label}</span>
);
const MetricTile: React.FC<{
  cardCls: string; mutedTextCls: string; label: string; badge?: React.ReactNode; value: string; valueCls?: string; footer: React.ReactNode;
}> = ({ cardCls, mutedTextCls, label, badge, value, valueCls = '', footer }) => (
  <div className={`rounded-lg border p-2 ${cardCls}`}>
    <div className="flex items-center justify-between gap-1 text-[9.5px]"><span className={mutedTextCls}>{label}</span>{badge}</div>
    <div className={`mt-0.5 font-mono text-sm font-bold ${valueCls}`}>{value}</div>
    <div className={`mt-0.5 truncate text-[9.5px] ${mutedTextCls}`}>{footer}</div>
  </div>
);

export const RackFleetOverview: React.FC<RackFleetOverviewProps> = ({
  racks, selectedRackId, onSelectRack, onOpenRack, onOpenOdfManager, onGoTo2DLayout,
  spatialLayout = null, roomName, unfilteredRegisteredCount, hasActiveFilters = false, focusRackNonce = 0,
  businessView: controlledBusinessView, onBusinessViewChange, cameraPreset: controlledCameraPreset, onCameraPresetChange,
  themeMode: controlledThemeMode, onThemeModeChange, inspectorOpen: controlledInspectorOpen, onInspectorOpenChange,
  layers: controlledLayers, onLayersChange, zh,
}) => {
  const { hasModule } = useSystem();
  const isMobile = useIsMobile();
  const [mobileView, setMobileView] = useState<'list' | 'canvas'>('canvas');
  const topologyAllowed = hasModule('topology');
  const workspaceRootRef = useRef<HTMLDivElement | null>(null);
  const canvasHostRef = useRef<HTMLDivElement | null>(null);
  const controlsRef = useRef<any>(null);
  const roomRootRef = useRef<THREE.Group | null>(null);
  const glbFileInputRef = useRef<HTMLInputElement | null>(null);
  const jsonFileInputRef = useRef<HTMLInputElement | null>(null);

  const [themeMode, setThemeMode] = useControlledState<RoomThemeMode>(controlledThemeMode, 'light', onThemeModeChange);
  const [businessView, setBusinessView] = useControlledState<RoomBusinessView>(controlledBusinessView, 'standard', onBusinessViewChange);
  const [cameraPreset, setCameraPreset] = useControlledState<RoomCameraPreset>(controlledCameraPreset, 'cutaway', onCameraPresetChange);
  const [inspectorOpen, setInspectorOpen] = useControlledState<boolean>(
    controlledInspectorOpen,
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? !window.matchMedia('(max-width: 767px)').matches
      : true,
    onInspectorOpenChange,
  );
  const isDark = themeMode === 'dark';

  const [internalLayers, setInternalLayers] = useState<RoomLayerVisibility>(() => {
    const pref = loadGraphicsPreference();
    const budget = resolveRoomRenderBudget(pref === 'auto' ? detectGpuProfile(racks.length).recommendedMode : pref, racks.length);
    return syncLayerAliases({ ...DEFAULT_ROOM_LAYERS, airflow: budget.airflowDefault });
  });
  const resolvedLayers = useMemo(() => resolveRoomLayers(controlledLayers ?? internalLayers), [controlledLayers, internalLayers]);
  const updateLayers = useCallback((updater: (prev: ResolvedLayers) => ResolvedLayers) => {
    const synced = syncLayerAliases(updater(resolvedLayers));
    setInternalLayers(synced);
    onLayersChange?.(synced);
  }, [onLayersChange, resolvedLayers]);

  const [viewportSize, setViewportSize] = useState<{ width: number; height: number }>({ width: 960, height: 600 });
  const viewportWidth = viewportSize.width;
  useEffect(() => {
    const el = canvasHostRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const update = () => {
      const w = Math.round(el.clientWidth);
      const h = Math.round(el.clientHeight);
      if (w > 0 && h > 0) setViewportSize(prev => (prev.width === w && prev.height === h ? prev : { width: w, height: h }));
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const [isFullscreen, setIsFullscreen] = useState(false);
  useEffect(() => {
    const onFs = () => setIsFullscreen(Boolean(document.fullscreenElement && document.fullscreenElement === workspaceRootRef.current));
    document.addEventListener('fullscreenchange', onFs);
    return () => document.removeEventListener('fullscreenchange', onFs);
  }, []);
  const handleToggleFullscreen = useCallback(async () => {
    const el = workspaceRootRef.current;
    if (!el) return;
    try {
      if (isFullscreen) { if (document.fullscreenElement) await document.exitFullscreen(); else setIsFullscreen(false); }
      else if (typeof el.requestFullscreen === 'function') await el.requestFullscreen();
      else setIsFullscreen(true);
    } catch { setIsFullscreen(prev => !prev); }
  }, [isFullscreen]);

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
  const [customModels, setCustomModels] = useState<ImportedGlbAsset[]>([]);
  const customModelsRef = useRef<ImportedGlbAsset[]>([]);
  customModelsRef.current = customModels;
  const [activeCustomModelId, setActiveCustomModelId] = useState<string | null>(null);
  const [exportBusy, setExportBusy] = useState<string | null>(null);
  const [ioNotice, setIoNotice] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);
  const [rackDeviceSlots, setRackDeviceSlots] = useState<Record<string, RackSyncedDeviceSlot[]>>({});
  const [rackLayoutsById, setRackLayoutsById] = useState<Record<string, RackLayout>>({});
  const [interRackLinks, setInterRackLinks] = useState<InterRackLink[]>([]);

  // ROOM-014: Isolated simulation vs authoritative production racks
  const productionRacks = useMemo(() => filterProductionRacks(racks), [racks]);
  const simulationRacks = useMemo(() => (demo100Mode ? createSimulationRacks(100, 'room-sim-100') : []), [demo100Mode]);
  const effectiveRacks: RackSummary[] = demo100Mode ? simulationRacks : productionRacks;
  const activeSelectedRackId = demo100Mode ? simSelectedRackId : selectedRackId;
  const spatialOverrides = useMemo(() => (demo100Mode || !spatialLayout?.plan ? null : buildSpatial3DOverrides(spatialLayout)), [demo100Mode, spatialLayout]);

  const placements: RoomSceneRackPlacement[] = useMemo(() => {
    if (!spatialOverrides) {
      return buildRackFleetLayout(effectiveRacks, { facingMode: autoFacingMode }).map(p => ({ ...p, entitySource: demo100Mode ? 'schematic' : (p.entitySource ?? 'schematic') }));
    }
    const realPlacements = buildRackFleetLayout(effectiveRacks.filter(r => Boolean(spatialOverrides.rackPosById[r.id]))).map(p => {
      const ov = spatialOverrides.rackPosById[p.rack.id];
      return ov ? { ...p, position: [ov.position[0], Number((ov.position[1] + 1.0).toFixed(3)), ov.position[2]] as [number, number, number], facing: ov.facing, rotationY: ov.rotationY, entitySource: 'cmdb_asset' as SceneEntitySource, inferred: false } : p;
    });
    const previewPlacements: RoomSceneRackPlacement[] = spatialOverrides.unboundRackItems.map((item, idx) => ({
      rack: createSyntheticPreviewRack(item, spatialOverrides.planName || ''), instanceIndex: realPlacements.length + idx,
      groupKey: 'custom-2d', groupLabel: spatialOverrides.planName || '2D Plan', zoneKind: 'general', archetype: 'standard',
      facing: item.facing, rotationY: item.rotationY, podSide: 'center', inferred: true, entitySource: 'plan_item',
      schematicFootprint: { width: item.width, height: item.height, depth: item.depth },
      position: [item.position[0], Number((item.position[1] + item.height / 2).toFixed(3)), item.position[2]],
    }));
    return [...realPlacements, ...previewPlacements];
  }, [autoFacingMode, demo100Mode, effectiveRacks, spatialOverrides]);

  // Keep room architectural/aisle/tray geometry reference stable across live monitoring refreshes
  // when rack positions, dimensions, ODFs, and spatial layout have not changed.
  const roomGeometryKey = useMemo(() => {
    const rackSig = placements.map(p => `${p.rack.id}:${p.position[0]},${p.position[1]},${p.position[2]}:${p.facing}:${p.rotationY ?? 0}:${p.groupKey}`).join('|');
    const odfSig = demo100Mode ? '' : odfFrames.map(o => `${o.id}:${o.name ?? ''}:${o.row ?? ''}`).join('|');
    return `${autoFacingMode}#${demo100Mode ? 1 : 0}#${spatialOverrides ? spatialOverrides.planName : ''}#${rackSig}#${odfSig}`;
  }, [autoFacingMode, demo100Mode, placements, odfFrames, spatialOverrides]);
  const cachedRoomRef = useRef<{ key: string; model: ReturnType<typeof buildDataCenterRoomModel> } | null>(null);

  const room = useMemo(() => {
    if (cachedRoomRef.current && cachedRoomRef.current.key === roomGeometryKey) {
      return cachedRoomRef.current.model;
    }
    let nextModel: ReturnType<typeof buildDataCenterRoomModel>;
    if (!spatialOverrides) {
      nextModel = buildDataCenterRoomModel(placements, demo100Mode ? [] : odfFrames, { facingMode: autoFacingMode });
    } else {
      const baseRoom = buildDataCenterRoomModel(placements, []);
      const buckets: Record<'crac' | 'pdu' | 'ups' | 'battery' | 'odf' | 'other', DataCenterEquipmentPlacement[]> = { crac: [], pdu: [], ups: [], battery: [], odf: [], other: [] };
      const halfW = Math.max(4, spatialOverrides.planWidthM / 2), halfD = Math.max(4, spatialOverrides.planDepthM / 2);
      const xs = [-halfW, halfW], zs = [-halfD, halfD];
      for (const eq of spatialOverrides.equipmentItems) {
        (buckets[eq.kind as keyof typeof buckets] ?? buckets.other).push({
          id: eq.id, label: eq.label, sublabel: eq.kind.toUpperCase(), kind: eq.kind === 'pdu' ? 'pdf' : eq.kind,
          position: [eq.position[0], eq.position[1] + eq.height / 2, eq.position[2]],
          rotationY: eq.rotationY, width: eq.width, height: eq.height, depth: eq.depth, entitySource: 'plan_item',
        });
        xs.push(eq.position[0] - eq.width, eq.position[0] + eq.width);
        zs.push(eq.position[2] - eq.depth, eq.position[2] + eq.depth);
      }
      for (const p of placements) { xs.push(p.position[0] - 1, p.position[0] + 1); zs.push(p.position[2] - 1, p.position[2] + 1); }
      const minX = Math.min(...xs), maxX = Math.max(...xs), minZ = Math.min(...zs), maxZ = Math.max(...zs);
      nextModel = {
        ...baseRoom, layoutSource: 'measured' as const, cracUnits: buckets.crac, pdfCabinets: buckets.pdu,
        upsUnits: buckets.ups, batteryUnits: buckets.battery, odfUnits: buckets.odf, customFacilities: buckets.other,
        bounds: { ...baseRoom.bounds, minX, maxX, minZ, maxZ, width: maxX - minX, depth: maxZ - minZ, centerX: (minX + maxX) / 2, centerZ: (minZ + maxZ) / 2 },
        totals: { ...baseRoom.totals, rackCount: placements.length, cracCount: buckets.crac.length, pdfCount: buckets.pdu.length, odfCount: buckets.odf.length },
      };
    }
    cachedRoomRef.current = { key: roomGeometryKey, model: nextModel };
    return nextModel;
  }, [roomGeometryKey, autoFacingMode, demo100Mode, placements, odfFrames, spatialOverrides]);

  const visibleProductionRackIds = useMemo(() => placements.map(p => p.rack).filter(r => !isSimulationRack(r) && !isSyntheticPreviewRack(r)).map(r => r.id), [placements]);
  const reconciliation = useMemo(() => (demo100Mode ? null : reconcileRoomAssets(productionRacks, spatialLayout?.plan ? spatialLayout.items : null, visibleProductionRackIds, { zh })), [demo100Mode, productionRacks, spatialLayout, visibleProductionRackIds, zh]);
  const rackMetricsById = useMemo(() => {
    const map: Record<string, RackMetricsSnapshot> = {};
    for (const { rack } of placements) map[rack.id] = computeRackMetrics(rack, rackLayoutsById[rack.id] ?? null, { isSimulation: demo100Mode || isSimulationRack(rack) });
    return map;
  }, [demo100Mode, placements, rackLayoutsById]);
  const roomAggregateMetrics = useMemo(() => computeRoomAggregateMetrics(effectiveRacks, { mode: demo100Mode ? 'simulation' : 'production', layoutsByRackId: demo100Mode ? undefined : rackLayoutsById }), [demo100Mode, effectiveRacks, rackLayoutsById]);
  const spatialIntegrityReport = useMemo(() => validateRoomSpatialIntegrity(extractRoomSpatialCheckItems(room, placements, customModels), { minX: room.bounds.minX, maxX: room.bounds.maxX, minZ: room.bounds.minZ, maxZ: room.bounds.maxZ, floorY: 0, ceilingY: room.bounds.ceilingY }), [room, placements, customModels]);

  const visibleRacks = useMemo(() => (spatialOverrides ? placements.map(p => p.rack) : effectiveRacks), [spatialOverrides, placements, effectiveRacks]);
  const selected = useMemo(() => visibleRacks.find(r => r.id === activeSelectedRackId) || null, [visibleRacks, activeSelectedRackId]);
  const selectedPlacement = useMemo(() => placements.find(p => p.rack.id === activeSelectedRackId) || null, [placements, activeSelectedRackId]);
  const selectedMetrics: RackMetricsSnapshot | null = selected ? (rackMetricsById[selected.id] ?? computeRackMetrics(selected, rackLayoutsById[selected.id] ?? null, { isSimulation: demo100Mode || isSimulationRack(selected) })) : null;
  const selectedOdfUnit = useMemo(() => (selectedOdfId ? room.odfUnits.find(u => u.id === selectedOdfId) || null : null), [selectedOdfId, room.odfUnits]);
  const focusCameraTarget = useCallback((x: number, y: number, z: number) => {
    const ctrl = controlsRef.current;
    if (ctrl?.target && typeof ctrl.target.set === 'function') { ctrl.target.set(x, y, z); ctrl.update?.(); }
  }, []);
  useEffect(() => { setFormulaExpanded(false); }, [activeSelectedRackId]);
  const lastFocusNonceRef = useRef<number>(focusRackNonce);
  useEffect(() => {
    if (focusRackNonce === lastFocusNonceRef.current) return;
    lastFocusNonceRef.current = focusRackNonce;
    setSelectedOdfId(null); setSelectedFacility(null); setOdfDoorOpen(false);
    if (selectedPlacement) focusCameraTarget(selectedPlacement.position[0], selectedPlacement.position[1] + 0.1, selectedPlacement.position[2]);
  }, [focusRackNonce, selectedPlacement, focusCameraTarget]);
  const webglSupported = useMemo(() => isWebGLAvailable(), []);

  // Sync real CMDB asset-mounted devices (skipped in simulation mode — ROOM-014)
  const populatedRealRackIdsKey = useMemo(() => demo100Mode ? '' : placements.map(p => p.rack).filter(r => !isSimulationRack(r) && !isSyntheticPreviewRack(r) && ((r.device_count ?? 0) > 0 || (r.used_u ?? 0) > 0)).slice(0, 24).map(r => r.id).join(','), [demo100Mode, placements]);
  useEffect(() => {
    if (!populatedRealRackIdsKey) { setRackDeviceSlots({}); setRackLayoutsById({}); return; }
    const ids = populatedRealRackIdsKey.split(',').filter(Boolean);
    const controller = new AbortController();
    (async () => {
      const nextSlots: Record<string, RackSyncedDeviceSlot[]> = {}, nextLayouts: Record<string, RackLayout> = {};
      try {
        const res = await fetch(`${API}/racks/layouts/batch`, { method: 'POST', headers: { ...authHeaders(), 'Content-Type': 'application/json' }, body: JSON.stringify({ rack_ids: ids, include_ports: false }), signal: controller.signal });
        if (!res.ok || controller.signal.aborted) return;
        const json = await res.json();
        const batchMap: Record<string, any> = json?.data && typeof json.data === 'object' ? json.data : {};
        for (const rackId of ids) {
          const layoutObj = batchMap[rackId];
          if (!layoutObj) continue;
          const rawDevices = Array.isArray(layoutObj.devices) ? layoutObj.devices : [];
          if (Array.isArray(layoutObj.devices)) nextLayouts[rackId] = layoutObj as RackLayout;
          const mapped: RackSyncedDeviceSlot[] = rawDevices.flatMap((d: any) => {
            const uPos = Number(d?.u_position ?? d?.start_u ?? 0);
            return uPos > 0 ? [{ id: String(d.id || `${rackId}-${uPos}`), name: String(d.hostname || d.name || d.asset_name || 'Device'), u_position: uPos, u_height: Math.max(1, Number(d?.u_height ?? d?.height_u ?? 1)), role: String(d.device_role || d.role || d.device_type || ''), status: String(d.monitoring_status || d.status || '') }] : [];
          });
          if (mapped.length > 0) nextSlots[rackId] = mapped;
        }
      } catch { if (controller.signal.aborted) return; }
      if (!controller.signal.aborted) { setRackDeviceSlots(nextSlots); setRackLayoutsById(nextLayouts); }
    })();
    return () => controller.abort();
  }, [populatedRealRackIdsKey]);

  useEffect(() => { if (!ioNotice) return; const t = window.setTimeout(() => setIoNotice(null), 5000); return () => window.clearTimeout(t); }, [ioNotice]);
  useEffect(() => () => { customModelsRef.current.forEach(m => disposeGlbObject(m.object)); }, []);
  useEffect(() => {
    if (demo100Mode) return;
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch(`${API}/odf/frames`, { headers: authHeaders() });
        if (!res.ok || cancelled) return;
        const json = await res.json();
        if (!cancelled) setOdfFrames(Array.isArray(json?.data) ? json.data : Array.isArray(json) ? json : []);
      } catch { if (!cancelled) setOdfFrames([]); }
    })();
    return () => { cancelled = true; };
  }, [demo100Mode]);

  // Derive cross-rack optical/logical trunk links (skipped in simulation mode — ROOM-014).
  // Keyed on sorted rack IDs so live telemetry refreshes never re-fetch 800 topology links.
  const productionRackIdsKey = useMemo(() => productionRacks.map(r => r.id).sort().join(','), [productionRacks]);
  useEffect(() => {
    const rackIds = productionRackIdsKey ? productionRackIdsKey.split(',') : [];
    if (demo100Mode || !topologyAllowed || rackIds.length < 2 || rackIds.length > 200) { setInterRackLinks([]); return; }
    let cancelled = false;
    (async () => {
      try {
        const [topoRes, indexRes] = await Promise.all([
          fetch(`${API}/topology/links?limit=800`, { headers: authHeaders() }),
          fetch(`${API}/racks/device-index?rack_ids=${encodeURIComponent(rackIds.join(','))}`, { headers: authHeaders() }),
        ]);
        if (!topoRes.ok || !indexRes.ok || cancelled) return;
        const [topoData, indexData] = await Promise.all([topoRes.json(), indexRes.json()]);
        const rawLinks: any[] = Array.isArray(topoData) ? topoData : topoData?.links || [];
        const rawIndex = indexData?.data ?? indexData ?? {};
        const deviceToRack = new Map<string, string>();
        if (Array.isArray(rawIndex)) {
          for (const d of rawIndex) { const rid = String(d.rack_id || '').trim(); if (rid) indexDeviceKeys(d, rid, deviceToRack); }
        } else if (rawIndex && typeof rawIndex === 'object') {
          for (const [rid, entries] of Object.entries(rawIndex as Record<string, any[]>)) {
            if (Array.isArray(entries)) entries.forEach(d => indexDeviceKeys(d, rid, deviceToRack));
          }
        }
        const lookup = (id: any, host: any) => deviceToRack.get(String(id || '').trim().toLowerCase()) || deviceToRack.get(String(host || '').trim().toLowerCase());
        const pairs = new Map<string, { a: string; b: string; count: number; physical: boolean }>();
        for (const l of rawLinks) {
          const s = lookup(l.source_device_id, l.source_hostname_resolved || l.source_hostname);
          const d = lookup(l.target_device_id, l.target_hostname_resolved || l.target_hostname);
          if (!s || !d || s === d) continue;
          const [a, b] = s < d ? [s, d] : [d, s];
          const k = `${a}::${b}`;
          const isPhys = l.link_kind === 'physical' || l.source === 'odf' || Boolean(l.odf_patch_id || l.fiber_path_id);
          const prev = pairs.get(k);
          if (prev) { prev.count += 1; if (isPhys) prev.physical = true; } else pairs.set(k, { a, b, count: 1, physical: isPhys });
        }
        if (!cancelled) setInterRackLinks(Array.from(pairs.entries()).map(([k, v]) => ({ id: k, sourceRackId: v.a, targetRackId: v.b, linkCount: v.count, linkKind: v.physical ? 'physical' : 'logical', label: v.physical ? `${v.count} 物理光路` : `${v.count} LLDP` })));
      } catch { if (!cancelled) setInterRackLinks([]); }
    })();
    return () => { cancelled = true; };
  }, [demo100Mode, productionRackIdsKey, topologyAllowed]);

  const gpuProfile = useMemo(() => detectGpuProfile(effectiveRacks.length), [effectiveRacks.length]);
  const [graphicsMode, setGraphicsMode] = useState<GraphicsQualityMode>(() => {
    const pref = loadGraphicsPreference();
    return pref === 'auto' ? detectGpuProfile(effectiveRacks.length).recommendedMode : pref;
  });
  const renderBudget = useMemo(() => resolveRoomRenderBudget(graphicsMode, effectiveRacks.length), [graphicsMode, effectiveRacks.length]);
  const effectiveDpr = useMemo(
    () => resolveEffectiveDpr(renderBudget.dpr, viewportSize.width, viewportSize.height, graphicsMode === 'eco' ? 4.2 : 8.35),
    [renderBudget.dpr, viewportSize.width, viewportSize.height, graphicsMode],
  );
  const webglContextCleanupRef = useRef<(() => void) | null>(null);
  useEffect(() => () => { webglContextCleanupRef.current?.(); webglContextCleanupRef.current = null; }, []);
  const toggleGraphicsMode = () => setGraphicsMode(prev => { const next: GraphicsQualityMode = prev === 'eco' ? 'high' : 'eco'; saveGraphicsPreference(next); return next; });

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.code !== 'Space') return;
      const tag = (document.activeElement?.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || tag === 'button') return;
      e.preventDefault(); setSpacePanning(true);
    };
    const resetPan = () => setSpacePanning(false);
    const onKeyUp = (e: KeyboardEvent) => { if (e.code === 'Space') resetPan(); };
    window.addEventListener('keydown', onKeyDown); window.addEventListener('keyup', onKeyUp); window.addEventListener('blur', resetPan);
    return () => { window.removeEventListener('keydown', onKeyDown); window.removeEventListener('keyup', onKeyUp); window.removeEventListener('blur', resetPan); };
  }, []);
  const isPanActive = interactionMode === 'pan' || spacePanning;
  const mouseButtons = useMemo(() => isPanActive ? { LEFT: THREE.MOUSE.PAN, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.ROTATE } : { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN }, [isPanActive]);
  useEffect(() => {
    const ctrl = controlsRef.current;
    if (!ctrl) return;
    ctrl.mouseButtons = mouseButtons;
    if ('zoomToCursor' in ctrl) ctrl.zoomToCursor = true;
  }, [mouseButtons]);

  const toggleDemo100Mode = () => {
    setDemo100Mode(prev => { if (!prev) setSimSelectedRackId(''); return !prev; });
    setSelectedOdfId(null); setSelectedFacility(null); setCameraPreset('cutaway'); setActiveZoneId(null); setOdfDoorOpen(false); setPresetNonce(n => n + 1);
  };
  const applyPreset = (preset: RoomCameraPreset, zoneId: string | null = null) => {
    setCameraPreset(preset); setActiveZoneId(zoneId);
    if (preset === 'odf_inside') { const tgt = selectedOdfUnit || room.odfUnits[0] || null; if (tgt) setSelectedOdfId(tgt.id); setOdfDoorOpen(true); }
    else if (preset === 'overview' || preset === 'cutaway' || preset === 'top' || preset === 'reset') setOdfDoorOpen(false);
    setPresetNonce(n => n + 1);
  };
  const handleInspectOdf = (unit?: DataCenterEquipmentPlacement) => {
    const target = unit || selectedOdfUnit || room.odfUnits[0] || null;
    if (target) { setSelectedOdfId(target.id); setSelectedFacility(null); }
    setOdfDoorOpen(true); setCameraPreset('odf_inside'); setActiveZoneId('zone-odf'); setPresetNonce(n => n + 1);
  };
  const handleSelectFacility = (unit: DataCenterEquipmentPlacement) => {
    setSelectedOdfId(null); setOdfDoorOpen(false); setSelectedFacility(unit);
    if (!inspectorOpen) setInspectorOpen(true);
  };
  const handleOpenRackSafe = (rackId: string) => {
    if (demo100Mode || rackId.startsWith('sim-rack-') || rackId.startsWith('demo-rack-')) { setSimSelectedRackId(rackId); return; }
    if (rackId.startsWith('__preview__:')) { onSelectRack(rackId); return; }
    onOpenRack(rackId);
  };
  const handleSelectRackFromScene = (rackId: string) => {
    setSelectedOdfId(null); setSelectedFacility(null); setOdfDoorOpen(false);
    if (demo100Mode) setSimSelectedRackId(rackId); else onSelectRack(rackId);
  };
  const handleJumpToSpatialItem = (itemId: string) => {
    const p = placements.find(it => it.rack.id === itemId);
    if (p) { handleSelectRackFromScene(p.rack.id); focusCameraTarget(p.position[0], p.position[1] + 0.1, p.position[2]); return; }
    const odf = room.odfUnits.find(u => u.id === itemId);
    if (odf) { handleInspectOdf(odf); return; }
    const glb = customModels.find(m => m.id === itemId);
    if (glb) { setActiveCustomModelId(glb.id); focusCameraTarget(glb.position[0], 1.0, glb.position[2]); return; }
    const fac = [...room.cracUnits, ...room.pdfCabinets, ...room.upsUnits, ...room.batteryUnits, ...(room.customFacilities ?? [])].find(u => u.id === itemId);
    if (fac) { handleSelectFacility(fac); focusCameraTarget(fac.position[0], fac.position[1], fac.position[2]); }
  };
  const navigateToOdfCmdb = (frameId?: string) => {
    if (onOpenOdfManager) { onOpenOdfManager(frameId); return; }
    const path = buildDcimOdfRoute(frameId);
    try { window.history.pushState({}, '', path); window.dispatchEvent(new PopStateEvent('popstate')); } catch { window.location.assign(path); }
  };

  // GLB & JSON Import / Export (ROOM-016 hardened)
  const activeCustomModel = useMemo(() => customModels.find(m => m.id === activeCustomModelId) || customModels[customModels.length - 1] || null, [customModels, activeCustomModelId]);
  const existingCmdbRackIdSet = useMemo(() => new Set(productionRacks.map(r => r.id)), [productionRacks]);
  const runIoTask = async (busyKey: string, task: () => Promise<void> | void, onError: (msg: string) => string) => {
    setExportBusy(busyKey);
    try { await task(); } catch (err) { setIoNotice({ tone: 'err', text: onError(err instanceof Error ? err.message : String(err)) }); } finally { setExportBusy(null); }
  };
  const handleImportGlbFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]; e.target.value = ''; if (!file) return;
    await runIoTask('import', async () => {
      const corridorZ = room.upsUnits[0] ? room.upsUnits[0].position[2] + room.upsUnits[0].depth / 2 + 0.9 : room.bounds.centerZ;
      const imported = await parseLocalGlbFile(file, [room.bounds.centerX + customModels.length * 0.9, 0, corridorZ], { existingCmdbRackIds: existingCmdbRackIdSet });
      setCustomModels(prev => [...prev, imported]); setActiveCustomModelId(imported.id); setAdvancedSectionOpen(true);
      setIoNotice({ tone: 'ok', text: zh ? `已导入模型 ${imported.name}（${imported.sizeMeters.join('×')}m），已校验尺寸并剥离受保护 CMDB 元数据` : `Imported ${imported.name} (${imported.sizeMeters.join('×')}m) with validated geometry` });
    }, msg => (zh ? `GLB 校验/解析失败: ${msg}` : `GLB validation/parse failed: ${msg}`));
  };
  const handleImportBlueprintJson = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]; e.target.value = ''; if (!file) return;
    await runIoTask('import-json', async () => {
      const result = parseAndValidateRoomBlueprintJson(await file.text(), { existingCmdbRackIds: existingCmdbRackIdSet });
      if (!result.valid || !result.payload) { setIoNotice({ tone: 'err', text: zh ? `蓝图 JSON 校验未通过: ${result.errors.slice(0, 2).join('；')}` : `Blueprint JSON invalid: ${result.errors.slice(0, 2).join('; ')}` }); return; }
      const warnSuffix = result.warnings.length > 0 ? (zh ? `（${result.warnings.length} 条安全提示：已保护现有 CMDB 归属）` : ` (${result.warnings.length} warnings; CMDB ownership protected)`) : '';
      setIoNotice({ tone: 'ok', text: zh ? `蓝图 JSON 校验通过：${result.payload.racks.length} 个机柜条目${warnSuffix}` : `Blueprint JSON validated: ${result.payload.racks.length} rack entries${warnSuffix}` });
    }, msg => (zh ? `JSON 读取失败: ${msg}` : `Failed to read JSON: ${msg}`));
  };
  const updateActiveCustomModel = (updater: (prev: ImportedGlbAsset) => ImportedGlbAsset) => {
    if (activeCustomModel) setCustomModels(prev => prev.map(m => (m.id === activeCustomModel.id ? updater(m) : m)));
  };
  const removeCustomModel = (id: string) => setCustomModels(prev => {
    const target = prev.find(m => m.id === id);
    if (target) disposeGlbObject(target.object);
    const next = prev.filter(m => m.id !== id);
    setActiveCustomModelId(curr => (curr === id ? (next[next.length - 1]?.id ?? null) : curr));
    return next;
  });
  const exportSceneArtifact = (busyKey: string, filename: string, build: (root: THREE.Group) => Promise<Blob> | Blob, okMsg: (mb: string) => string, errMsg: string) => {
    const root = roomRootRef.current;
    if (!root) { setIoNotice({ tone: 'err', text: zh ? '3D 场景尚未就绪，请稍后重试' : '3D scene not ready yet' }); return; }
    void runIoTask(busyKey, async () => {
      const blob = await build(root);
      triggerBrowserDownload(blob, filename);
      setIoNotice({ tone: 'ok', text: okMsg((blob.size / (1024 * 1024)).toFixed(2)) });
    }, () => errMsg);
  };
  const handleExportGlb = () => exportSceneArtifact('glb', `datacenter-hall-${getFileStamp()}.glb`, r => exportRoomToGlb(r, { excludeSimulation: !demo100Mode }), mb => (zh ? `已导出整机房 3D 模型 (.glb · ${mb} MB)` : `Exported 3D Hall GLB (${mb} MB)`), zh ? 'GLB 导出失败' : 'GLB export failed');
  const handleExportThreeSceneJson = () => exportSceneArtifact('scene-json', `datacenter-scene-${getFileStamp()}.scene.json`, r => exportRoomToThreeSceneJson(r, { excludeSimulation: !demo100Mode }), mb => (zh ? `已导出 Three.js 完整场景 JSON (${mb} MB)` : `Exported Three.js Scene JSON (${mb} MB)`), zh ? '场景 JSON 导出失败' : 'Scene JSON export failed');
  const handleExportBlueprintJson = () => void runIoTask('blueprint', () => {
    const blob = exportRoomToBlueprintJson({
      room, placements, analysisMode: businessView, layers: resolvedLayers as unknown as Record<string, boolean>, interRackLinks, customModels,
      scope: { roomId: spatialLayout?.plan?.location_id ?? spatialLayout?.plan?.id ?? null, roomName: spatialLayout?.plan?.name ?? roomName ?? undefined, siteId: spatialLayout?.plan?.site_id ?? null, allowedRackIds: demo100Mode ? undefined : existingCmdbRackIdSet, includeSimulation: demo100Mode, unit: 'm' },
    });
    triggerBrowserDownload(blob, `datacenter-blueprint-${getFileStamp()}.json`);
    const kb = (blob.size / 1024).toFixed(1);
    setIoNotice({ tone: 'ok', text: zh ? `已导出机房蓝图配置 JSON (${kb} KB)` : `Exported Blueprint JSON (${kb} KB)` });
  }, () => (zh ? '蓝图 JSON 导出失败' : 'Blueprint JSON export failed'));

  const displayRoomName = demo100Mode ? (zh ? '模拟 100 柜机房' : '100-Rack Simulation Hall') : spatialLayout?.plan?.name || roomName || (zh ? '3D 机房空间' : '3D Room Hall');
  const displayWidthM = Number((spatialLayout?.plan && !demo100Mode ? spatialLayout.plan.width_m : room.bounds.width).toFixed(1));
  const displayDepthM = Number((spatialLayout?.plan && !demo100Mode ? spatialLayout.plan.depth_m : room.bounds.depth).toFixed(1));
  const thermalLegendKind = useMemo<'realtime' | 'model_estimate' | 'simulation' | 'no_data'>(() => {
    if (demo100Mode) return 'simulation';
    let hasEst = false;
    for (const m of Object.values(rackMetricsById)) {
      if (m.exhaustTempC.source === 'realtime' && m.exhaustTempC.value !== null) return 'realtime';
      if (m.exhaustTempC.source === 'model_estimate' && m.exhaustTempC.value !== null) hasEst = true;
    }
    return hasEst ? 'model_estimate' : 'no_data';
  }, [demo100Mode, rackMetricsById]);
  const totalBoundPlanRacks = useMemo(() => {
    if (!spatialLayout?.plan || !Array.isArray(spatialLayout.items)) return 0;
    const ids = new Set<string>();
    for (const it of spatialLayout.items) { const id = it.item_type === 'rack' ? String(it.rack_id || it.asset_id || '').trim() : ''; if (id) ids.add(id); }
    return ids.size;
  }, [spatialLayout]);
  const legacyAnalysisMode: RoomAnalysisMode = businessView === 'power' ? 'power' : businessView === 'thermal' ? 'thermal' : 'physical';
  const span = Math.max(10, Math.max(room.bounds.width, room.bounds.depth));
  const range = roomCameraRange(span);
  const canvasBgHex = ROOM_THEME_PALETTES[themeMode].bg;
  const t = (dark: string, light: string) => (isDark ? dark : light);

  if (!effectiveRacks.length && !spatialOverrides) {
    return (
      <div className={`flex h-full flex-col items-center justify-center gap-3 p-6 text-sm ${t('bg-[#080d16] text-slate-300', 'bg-slate-50 text-slate-600')}`}>
        <Building2 size={28} className="opacity-40" />
        <div>{zh ? '当前范围没有可展示的已登记机柜' : 'No registered racks match the current scope.'}</div>
        {onGoTo2DLayout && (
          <button type="button" onClick={onGoTo2DLayout} className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-700">
            <MapPin size={13} />{zh ? '去 2D 定位' : 'Go to 2D Plan'}
          </button>
        )}
      </div>
    );
  }

  const shellCls = t('bg-[#080d16] text-slate-200', 'bg-slate-50 text-slate-800');
  const headerBarCls = t('border-slate-800 bg-slate-950/95', 'border-slate-200 bg-white');
  const subBarCls = t('border-slate-800/90 bg-slate-900/80', 'border-slate-200 bg-slate-50/90');
  const segWrapCls = t('border-slate-800 bg-slate-900', 'border-slate-200 bg-slate-100/90');
  const segInactiveCls = t('text-slate-400 hover:text-slate-200', 'text-slate-600 hover:text-slate-900');
  const btnOutlineCls = t('border-slate-700 bg-slate-900 text-slate-200 hover:bg-slate-800', 'border-slate-200 bg-white text-slate-700 hover:bg-slate-100');
  const panelCls = t('border-slate-800 bg-slate-950 text-slate-200', 'border-slate-200 bg-white text-slate-800');
  const cardCls = t('border-slate-800 bg-slate-900/75', 'border-slate-200/90 bg-slate-50/80');
  const mutedTextCls = t('text-slate-400', 'text-slate-500');
  const subtleDividerCls = t('border-slate-800', 'border-slate-200');
  const headerBtnCls = `inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[10px] font-medium transition-colors ${btnOutlineCls}`;
  const activeCameraTab = cameraPreset === 'overview' ? 'overview' : cameraPreset === 'top' || cameraPreset === 'trays' ? 'top' : cameraPreset === 'cutaway' ? 'cutaway' : null;
  const isFilteredView = !demo100Mode && (hasActiveFilters || (reconciliation && reconciliation.filteredOutCount > 0) || (typeof unfilteredRegisteredCount === 'number' && unfilteredRegisteredCount > productionRacks.length));
  const effectiveLocatedDenominator = Math.max(reconciliation?.locatedCount ?? 0, totalBoundPlanRacks);
  const physicalLinkCount = interRackLinks.filter(l => l.linkKind === 'physical').length;
  const logicalLinkCount = interRackLinks.length - physicalLinkCount;

  const renderOdfInspector = (unit: DataCenterEquipmentPlacement) => {
    const frame = unit.odfFrame;
    const hasFault = (frame?.fault_cores || 0) > 0;
    const odfKpis = [
      { value: frame ? `${frame.occupied_cores}/${frame.total_cores}` : `0/${unit.fiberCores || 576}`, label: zh ? '在用/总芯' : 'Cores', cls: 'text-amber-600 dark:text-amber-300' },
      { value: frame ? `${frame.utilization_pct}%` : '—', label: zh ? '利用率' : 'Util', cls: '' },
      { value: frame ? (hasFault ? `${frame.fault_cores}${zh ? '故障' : 'Flt'}` : `${frame.tray_count}${zh ? '盘' : 'T'}`) : '12盘', label: hasFault ? (zh ? '异常告警' : 'Faults') : (zh ? '熔配单元' : 'Trays'), cls: hasFault ? 'text-rose-600 dark:text-rose-400' : 'text-emerald-600 dark:text-emerald-300' },
    ];
    return (
      <div className="space-y-2.5">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex items-center gap-1.5"><Network size={13} className="shrink-0 text-amber-500" /><span className="truncate font-bold">{unit.label}</span></div>
            <div className={`mt-0.5 truncate text-[10px] ${mutedTextCls}`}>
              {frame ? `${frame.vendor || 'ODF'} ${frame.model || ''} · ${frame.site_label || ''}${frame.room ? ` / ${frame.room}` : ''}` : (zh ? '规划示意位（尚未在 CMDB 中建档）' : 'Schematic placeholder (unregistered in CMDB)')}
            </div>
          </div>
          <span className={`shrink-0 rounded border px-1.5 py-0.5 text-[9.5px] font-semibold ${unit.isPlaceholder ? t('border-slate-600 bg-slate-800 text-slate-300', 'border-slate-300 bg-slate-100 text-slate-600') : t('border-emerald-500/40 bg-emerald-500/15 text-emerald-300', 'border-emerald-200 bg-emerald-50 text-emerald-700')}`}>
            {unit.isPlaceholder ? (zh ? '未建档' : 'Placeholder') : (zh ? 'CMDB 实态' : 'CMDB Live')}
          </span>
        </div>
        <div className="grid grid-cols-1 gap-1.5 text-center text-[10px] sm:grid-cols-3">
          {odfKpis.map(k => (<div key={k.label} className={`rounded-lg border p-1.5 ${cardCls}`}><strong className={`block font-mono ${k.cls}`}>{k.value}</strong><span className={mutedTextCls}>{k.label}</span></div>))}
        </div>
        {frame?.trays && frame.trays.length > 0 && (
          <div className={`max-h-24 space-y-1 overflow-auto rounded-lg border p-1.5 text-[10px] ${cardCls}`}>
            {frame.trays.slice(0, 6).map(tray => {
              const pct = Math.min(100, Math.round((tray.occupied_count / Math.max(1, tray.port_count)) * 100));
              const barCls = tray.fault_count > 0 ? 'bg-rose-500' : tray.fiber_mode.includes('OM') ? 'bg-cyan-500' : 'bg-amber-400';
              return (
                <div key={tray.id} className="flex items-center gap-2">
                  <span className="w-8 shrink-0 font-mono font-bold">{tray.tray_code}</span>
                  <div className={`h-1.5 flex-1 overflow-hidden rounded-full ${t('bg-slate-800', 'bg-slate-200')}`}><div className={`h-full rounded-full ${barCls}`} style={{ width: `${pct}%` }} /></div>
                  <span className={`w-12 shrink-0 text-right font-mono text-[9.5px] ${mutedTextCls}`}>{tray.occupied_count}/{tray.port_count}F</span>
                </div>
              );
            })}
          </div>
        )}
        <div className="flex items-center gap-1.5">
          <button type="button" onClick={() => setOdfDoorOpen(prev => !prev)} className={`rounded-lg border px-2.5 py-1.5 text-[11px] font-medium ${btnOutlineCls}`}>{odfDoorOpen ? (zh ? '关门' : 'Close') : (zh ? '开门检视' : 'Open Door')}</button>
          <button type="button" onClick={() => navigateToOdfCmdb(frame?.id)} className="flex flex-1 items-center justify-center gap-1 rounded-lg bg-amber-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-amber-700">
            <ExternalLink size={12} />{unit.isPlaceholder ? (zh ? '去 CMDB 建档' : 'Register ODF') : (zh ? '进入 ODF 管理' : 'Open ODF')}
          </button>
        </div>
        <button type="button" onClick={() => { setSelectedOdfId(null); setOdfDoorOpen(false); }} className={`w-full text-center text-[10px] hover:underline ${mutedTextCls}`}>{zh ? '关闭 ODF 检视' : 'Dismiss ODF'}</button>
      </div>
    );
  };

  const renderFacilityCard = (fac: DataCenterEquipmentPlacement) => (
    <div className="space-y-2">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0"><div className="truncate font-bold">{fac.label}</div><div className={`mt-0.5 text-[10px] ${mutedTextCls}`}>{fac.sublabel || fac.kind.toUpperCase()}</div></div>
        <span className={`shrink-0 rounded border px-1.5 py-0.5 text-[9.5px] font-semibold ${cardCls}`}>{getEntitySourceBadge(fac.entitySource, zh).label}</span>
      </div>
      <div className={`rounded-lg border p-2 text-[10px] ${cardCls}`}>
        <div className="flex justify-between"><span className={mutedTextCls}>{zh ? '尺寸 (W×H×D)' : 'Size (W×H×D)'}</span><span className="font-mono">{fac.width.toFixed(2)} × {fac.height.toFixed(2)} × {fac.depth.toFixed(2)} m</span></div>
        <div className="mt-1 flex justify-between"><span className={mutedTextCls}>{zh ? '坐标 (X, Z)' : 'Pos (X, Z)'}</span><span className="font-mono">{fac.position[0].toFixed(2)}, {fac.position[2].toFixed(2)} m</span></div>
      </div>
      <button type="button" onClick={() => setSelectedFacility(null)} className={`w-full rounded-lg border py-1 text-[10px] font-medium ${btnOutlineCls}`}>{zh ? '返回机柜详情' : 'Back to Rack Details'}</button>
    </div>
  );

  const renderSelectedRackCard = (rack: RackSummary, metrics: RackMetricsSnapshot) => {
    const healthStatus: RoomHealthStatus = metrics.healthStatus.value ?? 'unknown';
    const healthStyle = HEALTH_BADGE_STYLE[healthStatus];
    const sourceBadge = getEntitySourceBadge(demo100Mode ? 'simulation' : selectedPlacement?.entitySource, zh);
    const activePowerW = metrics.measuredPowerW.value !== null ? metrics.measuredPowerW.value : metrics.ratedPowerW.value;
    const activePowerSource: MetricSource = metrics.measuredPowerW.value !== null ? metrics.measuredPowerW.source : metrics.ratedPowerW.source;
    const capacityKw = metrics.powerDenominatorW !== null && metrics.powerDenominatorW > 0 ? (metrics.powerDenominatorW / 1000).toFixed(1) : null;
    const tempMetric = metrics.exhaustTempC;
    const breadcrumb = [rack.site_label || rack.datacenter, rack.floor, rack.room, rack.row ? `${rack.row}${zh ? '列' : ''}` : ''].filter(Boolean).join(' / ');
    const sourceBadgeCls = sourceBadge.tone === 'sim' ? 'border-amber-400/50 bg-amber-500/15 text-amber-700 dark:text-amber-300' : sourceBadge.tone === 'cmdb' ? t('border-cyan-500/35 bg-cyan-500/10 text-cyan-300', 'border-cyan-200 bg-cyan-50 text-cyan-700') : t('border-slate-700 bg-slate-800 text-slate-300', 'border-slate-200 bg-slate-100 text-slate-600');
    const tempValCls = tempMetric.value === null ? mutedTextCls : tempMetric.value >= 34 ? 'text-rose-600 dark:text-rose-400' : tempMetric.value >= 27 ? 'text-amber-600 dark:text-amber-300' : 'text-sky-600 dark:text-sky-300';
    const tempSourceLabel = tempMetric.source === 'realtime' ? (zh ? '传感器实测' : 'Live') : tempMetric.source === 'model_estimate' ? (zh ? '模型估算' : 'Model Est.') : getMetricSourceLabel(tempMetric.source, zh);
    return (
      <div className="space-y-2.5" data-testid="room-selected-asset-card">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="truncate text-sm font-bold" title={rack.name}>{rack.name}</div>
            <div className={`mt-0.5 truncate text-[10px] ${mutedTextCls}`} title={breadcrumb}>{breadcrumb || '—'}</div>
          </div>
          <div className="flex shrink-0 flex-col items-end gap-1">
            <span className={`inline-flex items-center gap-1 rounded-full border px-1.5 py-0.5 text-[9.5px] font-semibold ${t(healthStyle.dark, healthStyle.light)}`}>
              <span className={`h-1.5 w-1.5 rounded-full ${healthStyle.dot}`} />{getHealthStatusLabel(healthStatus, zh)}
            </span>
            <span className={`rounded border px-1.5 py-0.25 text-[9px] font-medium ${sourceBadgeCls}`}>{sourceBadge.label}</span>
          </div>
        </div>
        <div className="grid grid-cols-2 gap-1.5">
          <MetricTile cardCls={cardCls} mutedTextCls={mutedTextCls} label={zh ? 'U位占用' : 'U-Slots'} badge={<span className="font-mono font-semibold text-indigo-600 dark:text-indigo-300">{metrics.uUtilizationPct.value ?? 0}%</span>} value={`${metrics.usedU.value ?? 0}/${metrics.totalU}`} footer={metrics.maxContiguousFreeU.value !== null ? (zh ? `最大连续空闲 ${metrics.maxContiguousFreeU.value}` : `Max contig free ${metrics.maxContiguousFreeU.value}`) : (zh ? `空闲 ${metrics.freeU.value ?? '—'}（待加载明细）` : `Free ${metrics.freeU.value ?? '—'} (layout pending)`)} />
          <MetricTile cardCls={cardCls} mutedTextCls={mutedTextCls} label={zh ? '功率' : 'Power'} badge={<span className={`rounded px-1 py-0.25 text-[8.5px] font-semibold ${getMetricPillCls(activePowerSource, isDark)}`}>{getPowerProvenanceLabel(activePowerSource, zh)}</span>} value={activePowerW !== null ? `${(activePowerW / 1000).toFixed(2)} kW` : '—'} valueCls="text-amber-600 dark:text-amber-300" footer={metrics.measuredPowerW.value !== null ? (zh ? '实时 PDU 遥测' : 'Live PDU telemetry') : metrics.ratedPowerW.value !== null ? (zh ? '基于设备/机柜台账' : 'From CMDB ledger') : (zh ? '暂无功耗口径' : 'No power data')} />
          <MetricTile cardCls={cardCls} mutedTextCls={mutedTextCls} label={zh ? '电力负载' : 'Power Load'} value={metrics.powerLoadPct.value !== null ? `${metrics.powerLoadPct.value}%` : '—'} footer={capacityKw ? (zh ? `分母 ${capacityKw} kW 额定容量` : `of ${capacityKw} kW cap`) : (zh ? '未配置额定容量' : 'Capacity unconfigured')} />
          <MetricTile cardCls={cardCls} mutedTextCls={mutedTextCls} label={zh ? '排风温度' : 'Exhaust'} badge={<span className={`rounded px-1 py-0.25 text-[8.5px] font-semibold ${getMetricPillCls(tempMetric.source, isDark)}`}>{tempSourceLabel}</span>} value={tempMetric.value !== null ? `${tempMetric.value}°C` : (zh ? '暂无传感器数据' : 'No Sensor')} valueCls={tempValCls} footer={tempMetric.source === 'model_estimate' && tempMetric.formulaNote ? (
            <button type="button" onClick={() => setFormulaExpanded(v => !v)} className="inline-flex items-center gap-0.5 text-[9.5px] font-medium text-cyan-600 hover:underline dark:text-cyan-400">
              <Info size={9.5} />{formulaExpanded ? (zh ? '收起估算说明' : 'Hide formula') : (zh ? '查看估算公式' : 'Formula')}
            </button>
          ) : tempMetric.source === 'no_data' ? (zh ? '未接入温度传感器' : 'No thermal sensor') : tempMetric.source === 'realtime' ? (zh ? '实测遥测值' : 'Sensor telemetry') : (zh ? '沙箱仿真值' : 'Sandbox value')} />
        </div>
        {formulaExpanded && tempMetric.formulaNote && (
          <div className={`rounded-lg border px-2.5 py-2 text-[10px] leading-relaxed ${t('border-sky-500/30 bg-sky-950/40 text-sky-200', 'border-sky-200 bg-sky-50 text-sky-900')}`}>
            <div className="font-semibold">{zh ? '温度模型估算说明（非真实传感器）' : 'Thermal Model Disclosure (Not Live Sensor)'}</div>
            <div className="mt-0.5 font-mono text-[9.5px] opacity-90">{tempMetric.formulaNote}</div>
            {tempMetric.modelVersion && <div className="mt-0.5 text-[9px] opacity-70">Model: {tempMetric.modelVersion}</div>}
          </div>
        )}
        {demo100Mode ? (
          <div className="rounded-lg border border-amber-400/40 bg-amber-500/10 px-2.5 py-1.5 text-[10px] text-amber-800 dark:text-amber-200">
            {zh ? '模拟沙箱机柜仅用于性能与视图演示，不可写入或打开生产单机柜 CMDB。' : 'Simulation rack is sandbox-only and cannot open production CMDB.'}
          </div>
        ) : isSyntheticPreviewRack(rack) ? (
          <div className="space-y-1.5">
            <div className="rounded-lg border border-amber-400/40 bg-amber-500/10 px-2.5 py-1.5 text-[10px] text-amber-800 dark:text-amber-200">
              {zh ? '此机柜为 2D 平面图未绑定占位，前往 2D 平面图绑定实体 CMDB 机柜后即可下钻。' : 'Unbound 2D plan placeholder — bind a CMDB rack in 2D plan to inspect.'}
            </div>
            {onGoTo2DLayout && (
              <button type="button" onClick={onGoTo2DLayout} className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-cyan-700">
                <MapPin size={12} />{zh ? '去 2D 绑定实体机柜' : 'Bind in 2D Plan'}
              </button>
            )}
          </div>
        ) : (
          <button type="button" data-testid="room-enter-single-rack-btn" onClick={() => handleOpenRackSafe(rack.id)} className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-2 text-[11px] font-semibold text-white shadow-sm transition-colors hover:bg-cyan-700">
            <ExternalLink size={12} />{zh ? '进入单机柜 3D' : 'Open Single-Rack 3D'}
          </button>
        )}
      </div>
    );
  };

  return (
    <div ref={workspaceRootRef} data-testid="room-3d-workspace" data-theme-mode={themeMode} className={`relative flex h-full min-h-0 flex-col overflow-hidden ${shellCls}`}>
      <input ref={glbFileInputRef} type="file" accept=".glb,.gltf" onChange={handleImportGlbFile} className="hidden" />
      <input ref={jsonFileInputRef} type="file" accept=".json,application/json" onChange={handleImportBlueprintJson} className="hidden" />

      {/* ROW 1: Enterprise Room Header */}
      <div className={`z-20 flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5 text-[11px] ${headerBarCls}`}>
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 font-semibold">
            <Building2 size={14} className="shrink-0 text-cyan-600 dark:text-cyan-400" />
            <span className="max-w-[200px] truncate text-xs font-bold" title={displayRoomName}>{displayRoomName}</span>
          </div>
          <span className={`rounded-md border px-1.5 py-0.5 font-mono text-[10px] font-medium ${t('border-slate-700 bg-slate-900 text-slate-300', 'border-slate-200 bg-slate-100 text-slate-600')}`}>{displayWidthM} × {displayDepthM} m</span>
          {demo100Mode ? (
            <span className="inline-flex items-center gap-1 rounded-md border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-700 dark:text-amber-300">
              <Boxes size={11} />{zh ? `模拟沙箱 · ${simulationRacks.length} 柜（未计入 CMDB）` : `Sandbox · ${simulationRacks.length} racks (isolated)`}
            </span>
          ) : reconciliation ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <span data-testid="room-reconciliation-badge" title={reconciliation.missingReasons.length > 0 ? reconciliation.missingReasons.map(r => r.detail).join('\n') : reconciliation.summaryLabel} className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[10px] font-medium ${reconciliation.unlocatedRacks.length > 0 ? t('border-amber-500/45 bg-amber-500/10 text-amber-200', 'border-amber-300 bg-amber-50 text-amber-800') : t('border-emerald-500/35 bg-emerald-500/10 text-emerald-300', 'border-emerald-200 bg-emerald-50 text-emerald-800')}`}>
                {spatialLayout?.plan ? (
                  isFilteredView ? (
                    <><span>{zh ? `当前可见 ${reconciliation.visibleCount} / 已定位 ${effectiveLocatedDenominator}` : `Visible ${reconciliation.visibleCount} / Located ${effectiveLocatedDenominator}`}</span><span className="opacity-50">·</span><span>{zh ? `已登记 ${reconciliation.registeredCount}` : `Reg ${reconciliation.registeredCount}`}</span></>
                  ) : (
                    <><span>{zh ? `已登记 ${reconciliation.registeredCount} · 已定位 ${reconciliation.locatedCount}` : `Registered ${reconciliation.registeredCount} · Located ${reconciliation.locatedCount}`}</span>{reconciliation.unlocatedRacks.length > 0 && (<><span className="opacity-50">·</span><strong className="font-semibold">{zh ? `待定位 ${reconciliation.unlocatedRacks.length}` : `Unlocated ${reconciliation.unlocatedRacks.length}`}</strong></>)}</>
                  )
                ) : (<span>{zh ? `已登记 ${reconciliation.registeredCount} · 示意排布（未建 2D 平面图）` : `Registered ${reconciliation.registeredCount} · Schematic (no 2D plan)`}</span>)}
              </span>
              {(reconciliation.unlocatedRacks.length > 0 || !spatialLayout?.plan) && onGoTo2DLayout && (
                <button type="button" data-testid="room-go-to-2d-btn" onClick={onGoTo2DLayout} className="inline-flex items-center gap-1 rounded-md bg-cyan-600 px-2 py-0.5 text-[10px] font-semibold text-white transition-colors hover:bg-cyan-700" title={zh ? '前往 2D 机房平面图为未定位机柜设置实测坐标' : 'Open 2D plan to locate unplaced racks'}>
                  <MapPin size={10} />{zh ? '去 2D 定位' : 'Locate in 2D'}
                </button>
              )}
            </div>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <div className={`flex items-center rounded-lg border p-0.5 ${segWrapCls}`}>
            {CAMERA_TAB_DEFS.map(btn => (
              <button key={btn.id} type="button" data-testid={`room-camera-${btn.id}`} onClick={() => applyPreset(btn.id, null)} className={`rounded-md px-2 py-0.5 text-[10px] font-semibold transition-colors ${activeCameraTab === btn.id ? 'bg-cyan-600 text-white shadow-sm' : segInactiveCls}`}>
                {zh ? btn.zh : btn.en}
              </button>
            ))}
          </div>
          <button type="button" data-testid="room-camera-reset" onClick={() => applyPreset('reset', null)} className={headerBtnCls} title={zh ? '复位至默认斜视剖切视角' : 'Reset to default cutaway view'}><RotateCcw size={11} /><span>{zh ? '复位' : 'Reset'}</span></button>
          <button type="button" data-testid="room-theme-toggle" onClick={() => setThemeMode(isDark ? 'light' : 'dark')} className={headerBtnCls} title={isDark ? (zh ? '切换浅色工作台主题' : 'Switch to Light theme') : (zh ? '切换深色暗场主题' : 'Switch to Dark theme')}>
            {isDark ? <Sun size={11} className="text-amber-400" /> : <Moon size={11} className="text-slate-600" />}<span>{isDark ? (zh ? '浅色' : 'Light') : (zh ? '深色' : 'Dark')}</span>
          </button>
          <button type="button" data-testid="room-fullscreen-toggle" onClick={handleToggleFullscreen} className={headerBtnCls} title={isFullscreen ? (zh ? '退出全屏' : 'Exit Fullscreen') : (zh ? '全屏查看' : 'Fullscreen')}>
            {isFullscreen ? <Minimize2 size={11} /> : <Maximize2 size={11} />}<span className="hidden sm:inline">{isFullscreen ? (zh ? '退出' : 'Exit') : (zh ? '全屏' : 'Full')}</span>
          </button>
          <button type="button" data-testid="room-inspector-toggle" onClick={() => setInspectorOpen(!inspectorOpen)} className={`inline-flex min-h-[44px] items-center gap-1 rounded-lg border px-2.5 py-1 text-[10px] font-medium transition-colors md:min-h-0 md:px-2 ${inspectorOpen ? t('border-cyan-500/45 bg-cyan-500/15 text-cyan-300', 'border-cyan-300 bg-cyan-50 text-cyan-700') : btnOutlineCls}`} title={inspectorOpen ? (zh ? '收起右侧属性与工具栏' : 'Collapse Inspector') : (zh ? '展开右侧属性与工具栏' : 'Expand Inspector')}>
            {inspectorOpen ? <PanelRightClose size={11} /> : <PanelRightOpen size={11} />}<span>{inspectorOpen ? (zh ? '收起侧栏' : 'Hide Panel') : (zh ? '展开侧栏' : 'Inspector')}</span>
          </button>
          {isMobile && (
            <div className={`flex items-center rounded-lg border p-0.5 ${segWrapCls}`} role="group" aria-label={zh ? '3D 机房视图切换' : '3D room view toggle'}>
              <button type="button" data-testid="room-mobile-list-btn" onClick={() => setMobileView('list')} className={`inline-flex min-h-[44px] items-center gap-1 rounded-md px-2.5 text-xs font-semibold ${mobileView === 'list' ? 'bg-cyan-600 text-white shadow-sm' : segInactiveCls}`}><List size={13} />{zh ? '列表' : 'List'}</button>
              <button type="button" data-testid="room-mobile-canvas-btn" onClick={() => setMobileView('canvas')} className={`inline-flex min-h-[44px] items-center gap-1 rounded-md px-2.5 text-xs font-semibold ${mobileView === 'canvas' ? 'bg-cyan-600 text-white shadow-sm' : segInactiveCls}`}><Box size={13} />{zh ? '画布' : 'Canvas'}</button>
            </div>
          )}
        </div>
      </div>

      {/* ROW 2: 6-Business-View Strip + Honest Legend */}
      <div className={`z-20 flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5 text-[10px] ${subBarCls}`}>
        <div role="tablist" aria-label={zh ? '3D 机房业务视图' : '3D Room Business Views'} className={`flex flex-wrap items-center rounded-lg border p-0.5 ${segWrapCls}`}>
          {BUSINESS_VIEW_DEFS.map(({ id, zh: zl, en: el, icon: Icon, activeCls }) => (
            <button key={id} type="button" role="tab" aria-selected={businessView === id} data-testid={`room-view-${id}`} onClick={() => setBusinessView(id)} className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[10px] font-semibold transition-colors ${businessView === id ? activeCls : segInactiveCls}`}>
              <Icon size={10} /><span>{zh ? zl : el}</span>
            </button>
          ))}
        </div>
        <div className={`flex flex-wrap items-center gap-2.5 ${mutedTextCls}`}>
          {businessView === 'standard' && (<><LegendChip swatchCls="h-2 w-2 rounded-sm bg-slate-500" label={zh ? '标准机柜' : 'Rack'} /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-amber-400" label={zh ? 'ODF / 光纤槽' : 'ODF / Fiber'} /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-sky-400" label={zh ? '冷通道 / 制冷' : 'Cold / CRAC'} />{!spatialLayout?.plan && !demo100Mode && <span className="inline-flex items-center gap-1 rounded border border-dashed border-slate-400/70 px-1.5 py-0.25 text-[9.5px]">{zh ? '示意布局' : 'Schematic'}</span>}</>)}
          {businessView === 'capacity' && (<><span className="font-semibold text-indigo-600 dark:text-indigo-300">{zh ? 'U位占用:' : 'U-Slot:'}</span><LegendChip swatchCls="h-2 w-2 rounded-sm bg-slate-400" label="0%" /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-sky-500" label="<60%" /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-amber-500" label="60–85%" /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-red-500" label="≥85%" /><span className="font-mono font-medium">{roomAggregateMetrics.usedU.value ?? 0}/{roomAggregateMetrics.totalU}U</span></>)}
          {businessView === 'power' && (<><span className="font-semibold text-amber-600 dark:text-amber-300">{zh ? '电力负载:' : 'Power:'}</span><LegendChip swatchCls="h-2 w-2 rounded-sm bg-sky-500" label="<35%" /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-emerald-500" label="35–60%" /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-amber-500" label="60–80%" /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-rose-500" label="≥80%" /><LegendChip swatchCls="h-2 w-2 rounded-sm border border-slate-400 bg-slate-300 dark:bg-slate-600" label={zh ? '暂无数据' : 'No Data'} /><span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[9.5px] font-semibold text-amber-700 dark:text-amber-300">{roomAggregateMetrics.measuredPowerW.value !== null ? `${(roomAggregateMetrics.measuredPowerW.value / 1000).toFixed(1)} kW (${zh ? 'PDU实测' : 'PDU'})` : roomAggregateMetrics.ratedPowerW.value !== null ? `${(roomAggregateMetrics.ratedPowerW.value / 1000).toFixed(1)} kW (${zh ? '台账额定' : 'Rated'})` : (zh ? '暂无功耗数据' : 'Power N/A')}</span></>)}
          {businessView === 'thermal' && (<><span className="font-semibold text-rose-600 dark:text-rose-300">{THERMAL_TITLE_MAP[thermalLegendKind][zh ? 0 : 1]}</span>{thermalLegendKind !== 'no_data' && (<><LegendChip swatchCls="h-2 w-2 rounded-sm bg-sky-400" label="<27°C" /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-amber-400" label="27–34°C" /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-orange-500" label="34–42°C" /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-rose-600" label="≥42°C" /></>)}<LegendChip swatchCls="h-2 w-2 rounded-sm border border-slate-400 bg-slate-300 dark:bg-slate-600" label={zh ? '暂无传感器数据' : 'No Sensor Data'} className="font-medium" /></>)}
          {businessView === 'alert' && (<><LegendChip swatchCls="h-2 w-2 rounded-full bg-emerald-500" label={zh ? '正常' : 'Normal'} /><LegendChip swatchCls="h-2 w-2 rounded-full bg-amber-500" label={zh ? '告警' : 'Warning'} /><LegendChip swatchCls="h-2 w-2 rounded-full bg-rose-500" label={zh ? '严重' : 'Critical'} /><LegendChip swatchCls="h-2 w-2 rounded-full bg-blue-500" label={zh ? '维护' : 'Maint'} /><LegendChip swatchCls="h-2 w-2 rounded-full bg-slate-400" label={zh ? '状态未知' : 'Unknown'} className="font-medium" /></>)}
          {businessView === 'optical' && (<><LegendChip swatchCls="inline-block h-0.5 w-3.5 bg-teal-500" label={zh ? `物理光路 (${physicalLinkCount})` : `Physical (${physicalLinkCount})`} /><LegendChip swatchCls="inline-block h-0.5 w-3.5 border-t-2 border-dashed border-cyan-500" label={zh ? `逻辑/LLDP (${logicalLinkCount})` : `Logical (${logicalLinkCount})`} /><LegendChip swatchCls="h-2 w-2 rounded-sm bg-amber-400" label={`ODF ${room.odfUnits.length}`} /></>)}
        </div>
      </div>

      {demo100Mode && (
        <div data-testid="room-simulation-banner" className="z-20 flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-amber-400/60 bg-amber-500/15 px-3 py-1.5 text-[11px] font-semibold text-amber-900 dark:border-amber-500/50 dark:bg-amber-950/70 dark:text-amber-200">
          <div className="flex items-center gap-2"><AlertTriangle size={14} className="shrink-0 text-amber-600 dark:text-amber-400" /><span>{zh ? '演示/性能测试模式 · 不写入生产 CMDB · 不参与正式统计与告警' : 'Demo / Performance Sandbox · Read-only · Excluded from CMDB stats & alerts'}</span></div>
          <div className="flex items-center gap-2">
            <div className="inline-flex items-center rounded-md border border-amber-500/40 bg-white/70 p-0.5 text-[10px] dark:bg-slate-900/70" role="group" aria-label={zh ? '自动排布朝向' : 'Auto row facing'}>
              {([{ mode: 'cold_aisle', testId: 'room-facing-cold-aisle', label: zh ? '面对面冷热通道' : 'Cold/Hot Aisle' }, { mode: 'same_direction', testId: 'room-facing-same-direction', label: zh ? '同向排列' : 'Same Direction' }] as const).map(opt => (
                <button key={opt.mode} type="button" data-testid={opt.testId} onClick={() => setAutoFacingMode(opt.mode)} className={`rounded px-2 py-0.5 font-semibold transition-colors ${autoFacingMode === opt.mode ? 'bg-amber-600 text-white' : 'text-amber-900 hover:bg-amber-500/15 dark:text-amber-200'}`}>{opt.label}</button>
              ))}
            </div>
            <button type="button" data-testid="room-exit-simulation-btn" onClick={toggleDemo100Mode} className="rounded-md bg-amber-600 px-2.5 py-0.5 text-[10px] font-bold text-white shadow-sm transition-colors hover:bg-amber-700">{zh ? '退出模拟' : 'Exit Simulation'}</button>
          </div>
        </div>
      )}

      {/* MAIN BODY */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {isMobile && mobileView === 'list' ? (
          <div className="min-h-0 flex-1 overflow-y-auto p-3" data-testid="room-mobile-rack-list">
            {visibleRacks.length === 0 ? (
              <div className={`py-12 text-center text-xs ${mutedTextCls}`}>{zh ? '当前机房暂无可见机柜' : 'No visible racks'}</div>
            ) : (
              <MobileCardList>
                {visibleRacks.map((rack) => {
                  const snap = rackMetricsById[rack.id];
                  return (
                    <MobileCard
                      key={rack.id}
                      title={rack.name}
                      subtitle={[rack.site_label, rack.floor, rack.room, rack.row].filter(Boolean).join(' / ') || '—'}
                      onClick={() => handleSelectRackFromScene(rack.id)}
                      actions={
                        <button type="button" onClick={() => handleOpenRackSafe(rack.id)} className="inline-flex min-h-[44px] w-full items-center justify-center gap-1 rounded-lg bg-cyan-600 px-3 text-xs font-semibold text-white hover:bg-cyan-700">
                          <ExternalLink size={13} />{zh ? '进入单机柜 3D' : 'Open Single-Rack 3D'}
                        </button>
                      }
                    >
                      <MobileCardField label={zh ? 'U位占用' : 'U-Slots'} value={`${snap?.usedU.value ?? rack.used_u ?? 0} / ${snap?.totalU ?? rack.total_u ?? 42}U`} />
                      <MobileCardField label={zh ? '设备数' : 'Devices'} value={rack.device_count ?? 0} />
                    </MobileCard>
                  );
                })}
              </MobileCardList>
            )}
          </div>
        ) : (
        <div ref={canvasHostRef} className={`relative min-h-[340px] min-w-0 flex-1 overflow-hidden touch-none ${isPanActive ? 'cursor-grab active:cursor-grabbing' : ''}`} style={{ backgroundColor: canvasBgHex }}>
          {webglSupported ? (
            <Canvas
              frameloop={resolvedLayers.airflow ? 'always' : 'demand'} shadows={renderBudget.shadows}
              camera={{ position: [room.bounds.centerX + Math.min(28, Math.max(7.2, span * 0.56)), Math.min(22, Math.max(5.8, span * 0.44)), room.bounds.centerZ + Math.min(34, Math.max(8.4, span * 0.68))], fov: lowFovMode ? 22 : 38, near: 0.05, far: range.far }}
              dpr={effectiveDpr}
              gl={{ antialias: true, alpha: false, powerPreference: graphicsMode === 'eco' ? 'default' : 'high-performance', toneMapping: THREE.ACESFilmicToneMapping, toneMappingExposure: isDark ? 1.06 : 1.02, preserveDrawingBuffer: false }}
              onCreated={({ gl }) => {
                webglContextCleanupRef.current?.();
                const onLost = (e: Event) => e.preventDefault();
                gl.domElement.addEventListener('webglcontextlost', onLost);
                webglContextCleanupRef.current = () => gl.domElement.removeEventListener('webglcontextlost', onLost);
              }}
            >
              <RoomLightingRig themeMode={themeMode} span={span} shadows={renderBudget.shadows} useIbl={renderBudget.useIbl} />
              <RoomCameraController room={room} preset={cameraPreset} activeZoneId={activeZoneId} selectedOdfId={selectedOdfId} presetNonce={presetNonce} selectedPlacement={selectedPlacement} controlsRef={controlsRef} lowFovMode={lowFovMode} viewportWidth={viewportWidth} />
              <DataCenterRoomContent
                room={room} placements={placements} rackDeviceSlots={rackDeviceSlots} selectedRackId={activeSelectedRackId}
                selectedOdfId={selectedOdfId} odfDoorOpen={odfDoorOpen} activeZoneId={activeZoneId}
                analysisMode={legacyAnalysisMode} businessView={businessView} themeMode={themeMode}
                cameraPreset={cameraPreset} layers={resolvedLayers} interRackLinks={interRackLinks}
                renderBudget={renderBudget} roomRootRef={roomRootRef} customModels={customModels}
                hoveredRackId={hoveredRackId} rackMetricsById={rackMetricsById} zh={zh}
                onSelectRack={handleSelectRackFromScene} onOpenRack={handleOpenRackSafe}
                onInspectOdf={handleInspectOdf} onHoverRack={setHoveredRackId} onSelectFacility={handleSelectFacility}
              />
              <OrbitControls ref={controlsRef} makeDefault autoRotate={false} target={[room.bounds.centerX, 1.15, room.bounds.centerZ]} enableDamping dampingFactor={0.08} screenSpacePanning zoomToCursor mouseButtons={mouseButtons} panSpeed={1.15} zoomSpeed={1.2} minDistance={1.4} maxDistance={range.maxDistance} maxPolarAngle={Math.PI / 2 - 0.04} />
            </Canvas>
          ) : (
            <div className="grid h-full content-start grid-cols-[repeat(auto-fill,minmax(140px,1fr))] gap-2 overflow-auto p-4">
              {visibleRacks.map(rack => (
                <button key={rack.id} type="button" onClick={() => handleSelectRackFromScene(rack.id)} onDoubleClick={() => handleOpenRackSafe(rack.id)} className={`rounded-lg border p-3 text-left transition-colors ${rack.id === activeSelectedRackId ? 'border-cyan-500 bg-cyan-500/10' : cardCls}`}>
                  <div className="truncate font-semibold">{rack.name}</div>
                  <div className={`mt-1 truncate text-[10px] ${mutedTextCls}`}>{rack.site_label} / {rack.floor || '—'} / {rack.room || '—'} / {rack.row || '—'}</div>
                </button>
              ))}
            </div>
          )}
          {ioNotice && (
            <div className={`absolute left-1/2 top-3 z-30 flex -translate-x-1/2 items-center gap-2 rounded-lg border px-3 py-1.5 text-[11px] font-medium shadow-lg ${ioNotice.tone === 'err' ? t('border-rose-500/50 bg-rose-950/95 text-rose-200', 'border-rose-300 bg-rose-50 text-rose-800') : t('border-teal-500/50 bg-slate-950/95 text-teal-200', 'border-teal-300 bg-white text-teal-800')}`}>
              <span>{ioNotice.text}</span><button type="button" onClick={() => setIoNotice(null)} className="opacity-70 hover:opacity-100"><X size={12} /></button>
            </div>
          )}
        </div>
        )}

        {inspectorOpen && !isMobile && (
          <aside data-testid="room-right-inspector" className={`flex w-72 shrink-0 flex-col overflow-y-auto border-l text-xs xl:w-80 ${panelCls}`}>
            <div className={`border-b p-3 ${subtleDividerCls}`}>
              {selectedOdfUnit ? renderOdfInspector(selectedOdfUnit) : selectedFacility ? renderFacilityCard(selectedFacility) : selected && selectedMetrics ? renderSelectedRackCard(selected, selectedMetrics) : (
                <div className="space-y-2">
                  <div className="text-[11px] font-bold">{zh ? '机房资产概览' : 'Room Asset Summary'}</div>
                  <div className="grid grid-cols-2 gap-1.5 text-[10px]">
                    <div className={`rounded-lg border p-2 ${cardCls}`}><span className={mutedTextCls}>{zh ? '可见机柜' : 'Visible Racks'}</span><strong className="mt-0.5 block font-mono text-sm">{effectiveRacks.length}</strong></div>
                    <div className={`rounded-lg border p-2 ${cardCls}`}><span className={mutedTextCls}>{zh ? 'U位总占用' : 'Total U Used'}</span><strong className="mt-0.5 block font-mono text-sm">{roomAggregateMetrics.usedU.value ?? 0}/{roomAggregateMetrics.totalU}U</strong></div>
                  </div>
                  <p className={`text-[10px] ${mutedTextCls}`}>{zh ? '单击场景中的机柜、ODF 或设施即可查看真实台账与遥测口径；双击机柜直接进入单机柜 3D。' : 'Click any rack, ODF, or facility in 3D to inspect; double-click a rack to open single-rack 3D.'}</p>
                </div>
              )}
              {!demo100Mode && reconciliation && reconciliation.unlocatedRacks.length > 0 && (
                <div className={`mt-2.5 rounded-lg border px-2.5 py-2 text-[10px] ${t('border-amber-500/35 bg-amber-950/35 text-amber-200', 'border-amber-200 bg-amber-50 text-amber-900')}`}>
                  <button type="button" onClick={() => setUnlocatedExpanded(v => !v)} className="flex w-full items-center justify-between font-semibold">
                    <span className="flex items-center gap-1"><AlertTriangle size={11} className="shrink-0 text-amber-500" />{zh ? `${reconciliation.unlocatedRacks.length} 个已登记机柜待 2D 定位` : `${reconciliation.unlocatedRacks.length} registered rack(s) unlocated`}</span>
                    {unlocatedExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                  </button>
                  {unlocatedExpanded && (
                    <div className="mt-1.5 space-y-1">
                      <ul className="max-h-24 list-disc space-y-0.5 overflow-auto pl-3 text-[9.5px] opacity-90">
                        {reconciliation.unlocatedRacks.slice(0, 12).map(r => <li key={r.id} className="truncate">{r.name}</li>)}
                        {reconciliation.unlocatedRacks.length > 12 && <li>{zh ? `… 等共 ${reconciliation.unlocatedRacks.length} 个` : `… and ${reconciliation.unlocatedRacks.length - 12} more`}</li>}
                      </ul>
                      {onGoTo2DLayout && <button type="button" onClick={onGoTo2DLayout} className="mt-1 inline-flex items-center gap-1 rounded bg-amber-600 px-2 py-0.5 text-[9.5px] font-semibold text-white hover:bg-amber-700"><MapPin size={10} />{zh ? '去 2D 定位' : 'Locate in 2D'}</button>}
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className={`border-b ${subtleDividerCls}`}>
              <button type="button" data-testid="room-section-layers" onClick={() => setLayersSectionOpen(v => !v)} className="flex w-full items-center justify-between px-3 py-2.5 text-left text-[11px] font-bold hover:bg-slate-500/5">
                <span className="flex items-center gap-1.5"><Layers size={13} className="text-cyan-600 dark:text-cyan-400" />{zh ? '设施图层' : 'Facility Layers'}</span>
                {layersSectionOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              </button>
              {layersSectionOpen && (
                <div className="grid grid-cols-2 gap-1.5 px-3 pb-3">
                  {FACILITY_LAYER_DEFS.map(({ key, zh: zl, en: el, icon: Icon, accent }) => {
                    const active = resolvedLayers[key];
                    return (
                      <button key={key} type="button" role="switch" aria-checked={active} data-testid={`room-layer-${key}`} onClick={() => updateLayers(prev => ({ ...prev, [key]: !prev[key] }))} className={`flex items-center justify-between rounded-lg border px-2 py-1.5 text-[10.5px] font-medium transition-colors ${active ? t('border-cyan-500/40 bg-cyan-500/12 text-slate-100', 'border-cyan-300 bg-cyan-50/70 text-slate-900') : t('border-slate-800 bg-slate-900/50 text-slate-500 hover:text-slate-300', 'border-slate-200 bg-slate-50 text-slate-400 hover:text-slate-600')}`}>
                        <span className="flex items-center gap-1.5 truncate"><Icon size={11} className={active ? accent : 'opacity-50'} /><span className="truncate">{zh ? zl : el}</span></span>
                        <span className={`inline-block h-2 w-2 shrink-0 rounded-full ${active ? 'bg-cyan-500' : t('bg-slate-700', 'bg-slate-300')}`} />
                      </button>
                    );
                  })}
                  {!spatialOverrides && (
                    <div className="col-span-2 mt-1 flex items-center justify-between gap-2 rounded-lg border px-2 py-1.5 text-[10.5px]" style={{ borderColor: isDark ? 'rgb(30 41 59)' : 'rgb(226 232 240)' }}>
                      <span className="shrink-0 font-medium" style={{ color: isDark ? '#94a3b8' : '#64748b' }}>{zh ? '自动排布朝向' : 'Row Facing'}</span>
                      <div className="inline-flex rounded-md p-0.5" style={{ background: isDark ? 'rgba(15,23,42,0.85)' : '#f1f5f9' }}>
                        {([{ mode: 'cold_aisle', label: zh ? '面对面' : 'Aisle' }, { mode: 'same_direction', label: zh ? '同向' : 'Unified' }] as const).map(opt => (
                          <button key={opt.mode} type="button" onClick={() => setAutoFacingMode(opt.mode)} className={`rounded px-1.5 py-0.5 text-[10px] font-semibold transition-colors ${autoFacingMode === opt.mode ? 'bg-cyan-600 text-white' : segInactiveCls}`}>{opt.label}</button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="flex-1">
              <button type="button" data-testid="room-section-advanced" onClick={() => setAdvancedSectionOpen(v => !v)} className="flex w-full items-center justify-between px-3 py-2.5 text-left text-[11px] font-bold hover:bg-slate-500/5">
                <span className="flex items-center gap-1.5">
                  <Wrench size={13} className="text-slate-500 dark:text-slate-400" />{zh ? '高级与诊断工具' : 'Advanced & Diagnostics'}
                  {spatialIntegrityReport.issues.length > 0 && <span className="rounded-full bg-amber-500/20 px-1.5 py-0.25 text-[9px] font-semibold text-amber-700 dark:text-amber-300">{spatialIntegrityReport.issues.length}</span>}
                </span>
                {advancedSectionOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              </button>
              {advancedSectionOpen && (
                <div className="space-y-3 px-3 pb-4 text-[10.5px]">
                  <div className={`rounded-lg border p-2.5 ${cardCls}`}>
                    <div className="flex items-center justify-between">
                      <span className="font-semibold">{zh ? '空间碰撞检查' : 'Spatial Collision Check'}</span>
                      {spatialIntegrityReport.valid ? (
                        <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[9.5px] font-semibold text-emerald-700 dark:text-emerald-300"><CheckCircle2 size={10} />{zh ? '0 冲突' : 'Clean'}</span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded bg-rose-500/15 px-1.5 py-0.5 text-[9.5px] font-semibold text-rose-700 dark:text-rose-300"><AlertTriangle size={10} />{zh ? `${spatialIntegrityReport.errorCount} 冲突 / ${spatialIntegrityReport.warningCount} 警告` : `${spatialIntegrityReport.errorCount} err / ${spatialIntegrityReport.warningCount} warn`}</span>
                      )}
                    </div>
                    <div className={`mt-1 text-[9.5px] ${mutedTextCls}`}>{zh ? `已检查 ${spatialIntegrityReport.checkedItemCount} 个空间对象（越界 / 占地面重叠 / 墙柱与桥架冲突）` : `Checked ${spatialIntegrityReport.checkedItemCount} objects (bounds, overlaps, walls/trays)`}</div>
                    {spatialIntegrityReport.issues.length > 0 && (
                      <div className="mt-2 max-h-36 space-y-1.5 overflow-auto">
                        {spatialIntegrityReport.issues.slice(0, 15).map(issue => (
                          <div key={issue.id} className={`flex items-start justify-between gap-1.5 rounded border p-1.5 text-[9.5px] ${issue.severity === 'error' ? t('border-rose-500/35 bg-rose-950/30 text-rose-200', 'border-rose-200 bg-rose-50 text-rose-800') : t('border-amber-500/35 bg-amber-950/30 text-amber-200', 'border-amber-200 bg-amber-50 text-amber-800')}`}>
                            <div className="min-w-0 flex-1"><div className="truncate font-semibold">{issue.itemLabel}</div><div className="line-clamp-2 opacity-90">{issue.message}</div></div>
                            <button type="button" onClick={() => handleJumpToSpatialItem(issue.itemId)} className="inline-flex shrink-0 items-center gap-0.5 rounded bg-cyan-600 px-1.5 py-0.5 text-[9px] font-semibold text-white hover:bg-cyan-700"><Crosshair size={9} />{zh ? '定位' : 'Focus'}</button>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className={`space-y-2 rounded-lg border p-2.5 ${cardCls}`}>
                    <div className="font-semibold">{zh ? 'GLB 3D 模型导入 / 导出' : 'GLB Import / Export'}</div>
                    <div className="grid grid-cols-2 gap-1.5">
                      <button type="button" disabled={exportBusy !== null} data-testid="room-import-glb-btn" onClick={() => glbFileInputRef.current?.click()} className={`inline-flex items-center justify-center gap-1 rounded-lg border px-2 py-1.5 text-[10px] font-semibold disabled:opacity-50 ${btnOutlineCls}`}><Upload size={11} />{zh ? '导入 GLB' : 'Import GLB'}</button>
                      <button type="button" disabled={exportBusy !== null} data-testid="room-export-menu-btn" onClick={handleExportGlb} className={`inline-flex items-center justify-center gap-1 rounded-lg border px-2 py-1.5 text-[10px] font-semibold disabled:opacity-50 ${btnOutlineCls}`}><Download size={11} />{exportBusy === 'glb' ? (zh ? '导出中…' : 'Exporting…') : (zh ? '导出 GLB' : 'Export GLB')}</button>
                    </div>
                    {activeCustomModel && (
                      <div className={`space-y-1.5 rounded-lg border p-2 text-[10px] ${panelCls}`}>
                        <div className="flex items-center justify-between gap-1">
                          <span className="truncate font-semibold" title={activeCustomModel.name}>{activeCustomModel.name}</span>
                          <button type="button" onClick={() => removeCustomModel(activeCustomModel.id)} className="rounded p-0.5 text-rose-500 hover:bg-rose-500/10" title={zh ? '移除该导入模型' : 'Remove imported GLB'}><Trash2 size={11} /></button>
                        </div>
                        {customModels.length > 1 && (
                          <select value={activeCustomModel.id} onChange={e => setActiveCustomModelId(e.target.value)} className={`w-full rounded border px-1.5 py-0.5 text-[10px] ${btnOutlineCls}`}>
                            {customModels.map((m, idx) => <option key={m.id} value={m.id}>#{idx + 1} {m.name}</option>)}
                          </select>
                        )}
                        <div className="flex flex-wrap items-center gap-1">
                          <button type="button" onClick={() => updateActiveCustomModel(m => ({ ...m, rotationY: m.rotationY + Math.PI / 2 }))} className={`inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 ${btnOutlineCls}`}><RotateCw size={10} /> 90°</button>
                          <button type="button" onClick={() => updateActiveCustomModel(m => ({ ...m, scale: Number(Math.max(0.25, m.scale * 0.85).toFixed(2)) }))} className={`rounded border px-1.5 py-0.5 ${btnOutlineCls}`}>-</button>
                          <span className="font-mono text-[9.5px]">{activeCustomModel.scale}×</span>
                          <button type="button" onClick={() => updateActiveCustomModel(m => ({ ...m, scale: Number(Math.min(4, m.scale * 1.15).toFixed(2)) }))} className={`rounded border px-1.5 py-0.5 ${btnOutlineCls}`}>+</button>
                          {NUDGE_STEPS.map(n => (
                            <button key={n.label} type="button" onClick={() => updateActiveCustomModel(m => ({ ...m, position: [Number((m.position[0] + n.dx).toFixed(2)), m.position[1], Number((m.position[2] + n.dz).toFixed(2))] }))} className={`rounded border px-1 py-0.5 ${btnOutlineCls}`}>{n.label}</button>
                          ))}
                        </div>
                        {selectedPlacement && (
                          <button type="button" onClick={() => updateActiveCustomModel(m => ({ ...m, position: [selectedPlacement.position[0], 0, Number((selectedPlacement.position[2] + selectedPlacement.facing * 1.05).toFixed(2))], attachedRackId: selectedPlacement.rack.id }))} className="w-full rounded border border-cyan-500/40 bg-cyan-500/10 py-1 text-[10px] font-medium text-cyan-700 hover:bg-cyan-500/20 dark:text-cyan-300">
                            {zh ? '移至当前选中机柜前方' : 'Snap in front of selected rack'}
                          </button>
                        )}
                      </div>
                    )}
                  </div>

                  <div className={`space-y-1.5 rounded-lg border p-2.5 ${cardCls}`}>
                    <div className="font-semibold">{zh ? 'JSON 蓝图导出 / 校验导入' : 'JSON Export / Validate'}</div>
                    <div className="grid grid-cols-2 gap-1.5">
                      <button type="button" disabled={exportBusy !== null} onClick={handleExportBlueprintJson} className={`inline-flex items-center justify-center gap-1 rounded-lg border px-2 py-1.5 text-[10px] font-medium disabled:opacity-50 ${btnOutlineCls}`}><FileJson size={11} />{zh ? '导出蓝图' : 'Blueprint'}</button>
                      <button type="button" disabled={exportBusy !== null} onClick={() => jsonFileInputRef.current?.click()} className={`inline-flex items-center justify-center gap-1 rounded-lg border px-2 py-1.5 text-[10px] font-medium disabled:opacity-50 ${btnOutlineCls}`}><Upload size={11} />{zh ? '导入校验' : 'Validate JSON'}</button>
                    </div>
                    <button type="button" disabled={exportBusy !== null} onClick={handleExportThreeSceneJson} className={`flex w-full items-center justify-center gap-1 rounded-lg border px-2 py-1 text-[10px] font-medium disabled:opacity-50 ${btnOutlineCls}`}><FileJson size={11} />{zh ? '导出 Three.js 场景 (.scene.json)' : 'Export Three.js Scene JSON'}</button>
                  </div>

                  <div className={`space-y-2 rounded-lg border p-2.5 ${cardCls}`}>
                    <div className="font-semibold">{zh ? '视图与性能偏好' : 'Viewport & Performance'}</div>
                    <div className="flex items-center justify-between gap-2">
                      <span className={mutedTextCls}>{zh ? '渲染画质' : 'Graphics'}</span>
                      <button type="button" data-testid="room-graphics-toggle" onClick={toggleGraphicsMode} title={gpuProfile.renderer ? `GPU: ${gpuProfile.renderer}` : undefined} className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-semibold ${btnOutlineCls}`}>
                        {graphicsMode === 'eco' ? <Cpu size={10} /> : <Sparkles size={10} />}{graphicsMode === 'eco' ? (zh ? '核显流畅' : 'iGPU Eco') : (zh ? '高清画质' : 'High')}
                      </button>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className={mutedTextCls}>{zh ? '鼠标左键' : 'Left Drag'}</span>
                      <div className={`flex items-center rounded-md border p-0.5 ${segWrapCls}`}>
                        {([{ mode: 'orbit', icon: Rotate3d, activeCls: 'bg-cyan-600 text-white', label: zh ? '旋转' : 'Orbit' }, { mode: 'pan', icon: Hand, activeCls: 'bg-amber-600 text-white', label: zh ? '平移' : 'Pan' }] as const).map(({ mode, icon: Icon, activeCls, label }) => (
                          <button key={mode} type="button" onClick={() => setInteractionMode(mode)} className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[9.5px] font-medium ${interactionMode === mode ? activeCls : segInactiveCls}`}><Icon size={9.5} />{label}</button>
                        ))}
                      </div>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className={mutedTextCls}>{zh ? '投影镜头' : 'Lens'}</span>
                      <button type="button" onClick={() => setLowFovMode(v => !v)} className={`rounded-md border px-2 py-0.5 text-[10px] font-medium ${btnOutlineCls}`}>{lowFovMode ? (zh ? '低透视 (工程)' : 'Low-FOV') : (zh ? '标准透视' : 'Perspective')}</button>
                    </div>
                    <div className="flex flex-wrap gap-1 pt-0.5">
                      <button type="button" onClick={() => applyPreset('aisle', null)} className={`rounded border px-1.5 py-0.5 text-[9.5px] ${btnOutlineCls}`}>{zh ? '冷通道视角' : 'Aisle'}</button>
                      <button type="button" onClick={() => applyPreset('section', null)} className={`rounded border px-1.5 py-0.5 text-[9.5px] ${btnOutlineCls}`}>{zh ? '侧视剖面' : 'Section'}</button>
                      {room.odfUnits.length > 0 && <button type="button" onClick={() => applyPreset('odf_inside', 'zone-odf')} className={`rounded border px-1.5 py-0.5 text-[9.5px] ${btnOutlineCls}`}>{zh ? 'ODF 内部' : 'ODF Inside'}</button>}
                    </div>
                  </div>

                  <div className={`space-y-1.5 rounded-lg border p-2.5 ${cardCls}`}>
                    <div className="font-semibold">{zh ? '性能压测沙箱' : 'Performance Sandbox'}</div>
                    <p className={`text-[9.5px] ${mutedTextCls}`}>{zh ? '加载 100 柜隔离仿真数据验证渲染流畅度，绝不写入生产 CMDB 或污染告警。' : 'Load 100 isolated synthetic racks for performance testing (never touches CMDB).'}</p>
                    <button type="button" data-testid="room-demo-100-btn" onClick={toggleDemo100Mode} className={`flex w-full items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[10.5px] font-semibold transition-colors ${demo100Mode ? 'border-amber-500 bg-amber-600 text-white hover:bg-amber-700' : t('border-amber-500/40 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25', 'border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100')}`}>
                      <Boxes size={12} />{demo100Mode ? (zh ? '退出模拟 100 柜' : 'Exit 100-Rack Sandbox') : (zh ? '模拟 100 柜性能测试' : 'Simulate 100 Racks')}
                    </button>
                  </div>
                </div>
              )}
            </div>
          </aside>
        )}
        {inspectorOpen && isMobile && (
          <MobileBottomSheet
            open
            onClose={() => setInspectorOpen(false)}
            title={selectedOdfUnit?.label || selectedFacility?.label || selected?.name || (zh ? '机房资产概览' : 'Room Asset Summary')}
            closeLabel={zh ? '收起侧栏' : 'Close inspector'}
          >
            <div className="space-y-3 text-xs" data-testid="room-inspector-mobile-sheet">
              {selectedOdfUnit ? renderOdfInspector(selectedOdfUnit) : selectedFacility ? renderFacilityCard(selectedFacility) : selected && selectedMetrics ? renderSelectedRackCard(selected, selectedMetrics) : (
                <div className="space-y-2">
                  <div className="grid grid-cols-2 gap-1.5 text-[10px]">
                    <div className="rounded-lg border border-slate-200 p-2 dark:border-slate-800"><span className="text-slate-500">{zh ? '可见机柜' : 'Visible Racks'}</span><strong className="mt-0.5 block font-mono text-sm">{effectiveRacks.length}</strong></div>
                    <div className="rounded-lg border border-slate-200 p-2 dark:border-slate-800"><span className="text-slate-500">{zh ? 'U位总占用' : 'Total U Used'}</span><strong className="mt-0.5 block font-mono text-sm">{roomAggregateMetrics.usedU.value ?? 0}/{roomAggregateMetrics.totalU}U</strong></div>
                  </div>
                  <p className="text-[11px] text-slate-500">{zh ? '切换到「列表」或点击 3D 场景中的机柜、ODF、设施即可查看真实台账与遥测口径。' : 'Switch to List or tap any rack, ODF, or facility in 3D to inspect.'}</p>
                </div>
              )}
            </div>
          </MobileBottomSheet>
        )}
      </div>
    </div>
  );
};
