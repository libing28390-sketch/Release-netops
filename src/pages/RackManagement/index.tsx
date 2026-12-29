import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { LayoutGrid, Server, Layers, Eye, Zap, RefreshCw, X, AlertTriangle, FileText, Upload, Download, Building2 } from 'lucide-react';
import { apiRequest } from '../../api/http';
import { useSystem } from '../../hooks/useSystem';
import PageHero from '../../components/PageHero';
import { ActionIconButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { Rack, RackType, DeviceType, RackSummary, RackStats, Props } from './types';
import { API, U_PX } from './constants';
import { authHeaders, fetchJson, putJson } from './helpers';
import { normalizeRackToVM, HealthMap, HealthInfo } from './adapters/rackViewModel';
import { getRackSiteLabel } from './siteLabel';
import { lazyWithRetry } from '../../utils/lazyWithRetry';
const BuildingDigitalTwinView = lazyWithRetry(() => import('./components/BuildingDigitalTwinView').then(m => ({ default: m.BuildingDigitalTwinView })) );
const RoomRackOverview = lazyWithRetry(() => import('./components/RoomRackOverview').then(m => ({ default: m.RoomRackOverview })));
const QuickRoomCreateModal = lazyWithRetry(() => import('./components/QuickRoomCreateModal').then(m => ({ default: m.QuickRoomCreateModal })));
const RackImportPreviewDialog = lazyWithRetry(() => import('./components/RackImportPreviewDialog'));
import type { RackImportPreviewRow } from './components/RackImportPreviewDialog';
import { InstallDeviceModal } from './components/InstallDeviceModal';
import { RackInfraTreePanel } from './components/RackInfraTreePanel';
import { RackWorkspaceHeader } from './components/RackWorkspaceHeader';
import { RackDeviceDrawer, RackDeviceListSidebar } from './components/RackDeviceDrawer';
import { RackActionModals, type RackFormState, type RoomFormState } from './components/RackActionModals';
import { RackSingleViewPanel } from './components/RackSingleViewPanel';
import { Rack3DOverviewPanel, RackRoomLayoutPanel } from './components/RackPlanOverviewPanels';
import { useRackSpatialCrud } from './hooks/useRackSpatialCrud';
import { defaultPositionForMountKind, useRackInstallWorkflow } from './hooks/useRackInstallWorkflow';
import { useRackPlacementOps } from './hooks/useRackPlacementOps';
import { downloadRackImportTemplate, exportRacksWorkbook, exportRackElevationPng, parseAndPreviewRackImport, requestRackImport, type RackImportPayload } from './rackWorkbookIO';
import { useRackReadModel } from './hooks/useRackReadModel';
import type { SpatialPlan, SpatialPlanLayout } from './spatialCoordinates';
import type { RoomBusinessView, RoomCameraPreset, RoomLayerVisibility, RoomThemeMode } from './Rack3D/DataCenterRoomScene';
import { buildUnifiedInfraTree, getDescendantIds, type TreeDragSource } from './spatialTree';
import {
  buildDcimBuildingPath,
  buildDcimBuildingsPath,
  buildDcimRackDetailPath,
  buildDcimRoomDetailPath,
  buildDcimRoomsPath,
  type DcimParsedSubView,
} from '../../domain/dcimRoutes';

export interface InstallAssetOption {
  id: string;
  asset_tag: string;
  serial_number: string;
  vendor: string;
  model: string;
  hostname: string;
  status: string;
  management_ip?: string;
  u_height?: number;
  planned_start_u?: number | null;
  rack_unit?: string;
  rack_id?: string | null;
  rack_position?: string | null;
  rack_mount_kind?: string | null;
  rack_height_u?: number | null;
  rack_placement_status?: string | null;
  rack_location_note?: string | null;
  stack_member_count?: number;
  placed_member_count?: number;
  unplaced_member_count?: number;
}

type Asset = InstallAssetOption;

export function isAssetAvailableForMount(
  asset: Pick<
    InstallAssetOption,
    'id' | 'serial_number' | 'hostname' | 'asset_tag' | 'stack_member_count' | 'unplaced_member_count'
  >,
  installedSet: { ids: Set<string>; snSet: Set<string>; nameSet: Set<string> },
): boolean {
  // Never hide a multi-member stack asset or an asset with unplaced physical members,
  // even if another physical member sharing the same logical asset/IP is already in this rack.
  if ((asset.unplaced_member_count ?? 0) > 0 || (asset.stack_member_count ?? 0) > 1) {
    return true;
  }
  if (asset.id && installedSet.ids.has(asset.id)) return false;
  const snNorm = (asset.serial_number || '').trim().toLowerCase();
  if (snNorm && snNorm !== '—' && installedSet.snSet.has(snNorm)) return false;
  const nameNorm = (asset.hostname || asset.asset_tag || '').trim().toLowerCase();
  if (nameNorm && installedSet.nameSet.has(nameNorm)) return false;
  return true;
}

interface SiteOption {
  id: string;
  site_code: string;
  site_name: string;
  country?: string | null;
  state_province?: string | null;
  city?: string | null;
  adcode?: string | null;
  district?: string | null;
  address?: string | null;
  timezone?: string | null;
  status?: string | null;
  latitude?: number | null;
  longitude?: number | null;
}

interface SpatialLocationOption {
  id: string;
  site_id: string;
  parent_id?: string | null;
  location_type: string;
  code: string;
  name: string;
  revision?: number;
  rack_count?: number;
}

export interface RackManagementDcimSubRoute {
  subView?: DcimParsedSubView;
  buildingId?: string;
  floorId?: string;
  roomId?: string;
  rackId?: string;
  siteId?: string;
  scope?: string;
}

export interface RackManagementTabProps extends Props { dcimSection?: 'rooms' | 'racks'; initialSubRoute?: RackManagementDcimSubRoute; onNavigateDcim?: (path: string) => void;}

type RackWorkspaceViewMode = 'room-overview' | 'building' | 'room-layout' | '2d' | '3d' | 'overview';

interface RackImportPending { racks: RackImportPayload[]; rows: RackImportPreviewRow[];}

function resolveDcimInitialViewMode(
  dcimSection?: 'rooms' | 'racks',
  subRoute?: RackManagementDcimSubRoute,
): RackWorkspaceViewMode {
  const sv = subRoute?.subView;
  if (sv === 'rack-scene') return '3d';
  if (sv === 'rack-elevation' || sv === 'rack-detail') return '2d';
  if (dcimSection === 'racks' && subRoute?.rackId) return '2d';
  if (sv === 'buildings' || sv === 'building-detail') return 'building';
  if (sv === 'room-layout') return 'room-layout';
  if (sv === 'room-scene') return 'overview';
  if (sv === 'room-detail' || sv === 'list') return 'room-overview';
  return 'room-overview';
}

export const RackManagementTab: React.FC<RackManagementTabProps> = ({language, dcimSection, initialSubRoute, onNavigateDcim,}) => {
  const zh = language === 'zh';
  const { hasModule } = useSystem();
  const monitoringAllowed = hasModule('monitoring');
  const [rackTypes, setRackTypes] = useState<RackType[]>([]);
  const [sites, setSites] = useState<SiteOption[]>([]);
  const [deviceTypes, setDeviceTypes] = useState<DeviceType[]>([]);
  const [stats, setStats] = useState<RackStats | null>(null);
  const [selectedRackId, setSelectedRackId] = useState(() => initialSubRoute?.rackId || '');
  const [selectedRackSummary, setSelectedRackSummary] = useState<RackSummary | null>(null);
  const [viewSide, setViewSide] = useState<'front' | 'rear' | 'both'>('front');
  const [viewMode, setViewMode] = useState<RackWorkspaceViewMode>(() => resolveDcimInitialViewMode(dcimSection, initialSubRoute), );
  const [locations, setLocations] = useState<SpatialLocationOption[]>([]);
  const [selectedLocationId, setSelectedLocationId] = useState( () => initialSubRoute?.roomId || initialSubRoute?.buildingId || '', );
  const [spatialPlans, setSpatialPlans] = useState<SpatialPlan[]>([]);
  const [selectedPlanId, setSelectedPlanId] = useState('');
  const [activeSpatialLayout, setActiveSpatialLayout] = useState<SpatialPlanLayout | null>(null);
  const [activeSpatialLoading, setActiveSpatialLoading] = useState(false);
  const [activeSpatialError, setActiveSpatialError] = useState('');
  const [activeSpatialRetryKey, setActiveSpatialRetryKey] = useState(0);
  const [showQuickRoomModal, setShowQuickRoomModal] = useState(false);
  const [healthMap, setHealthMap] = useState<HealthMap>({});
  const [error, setError] = useState('');
  const [rackImportPending, setRackImportPending] = useState<RackImportPending | null>(null);
  const [rackImportStage, setRackImportStage] = useState<'reading' | 'previewing' | 'importing' | null>(null);
  const [rackImportError, setRackImportError] = useState('');
  const [rackImportNotice, setRackImportNotice] = useState('');
  const [selectedSiteId, setSelectedSiteId] = useState(() => initialSubRoute?.siteId || '');
  const [unassignedOnlySiteId, setUnassignedOnlySiteId] = useState('');
  const [overviewKeyword, setOverviewKeyword] = useState('');
  const [treeSearch, setTreeSearch] = useState('');
  const [treeCollapsed, setTreeCollapsed] = useState(() =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(max-width: 767px)').matches
      : false,
  );
  const [expandedTreeKeys, setExpandedTreeKeys] = useState<Set<string>>(() => new Set());
  const [rackPage, setRackPage] = useState(1);
  const [overviewFilterDraft, setOverviewFilterDraft] = useState({ floor: '', room: '', row: '', health: '' });
  const [overviewFilters, setOverviewFilters] = useState({ floor: '', room: '', row: '', health: '' });
  const [rackPageSize, setRackPageSize] = useState(48);
  // ROOM-012 / ROOM-018: Preserve 3D Room context across single-rack drill-down & return
  const [rackReturnViewMode, setRackReturnViewMode] = useState<'room-overview' | 'overview' | 'room-layout'>('room-overview');
  const [room3dFocusNonce, setRoom3dFocusNonce] = useState(0);
  const [room3dBusinessView, setRoom3dBusinessView] = useState<RoomBusinessView>('standard');
  const [room3dCameraPreset, setRoom3dCameraPreset] = useState<RoomCameraPreset>('cutaway');
  const [room3dThemeMode, setRoom3dThemeMode] = useState<RoomThemeMode>('light');
  const [room3dInspectorOpen, setRoom3dInspectorOpen] = useState(true);
  const [room3dLayers, setRoom3dLayers] = useState<RoomLayerVisibility | undefined>(undefined);
  useEffect(() => { if (viewMode === 'overview' || viewMode === 'room-overview' || viewMode === 'room-layout') { setRackReturnViewMode(viewMode); } }, [viewMode]);
  const handleOverviewKeywordChange = useCallback((nextKeyword: string) => {
    setOverviewKeyword(prev => { if (prev === nextKeyword) return prev; setRackPage(1); return nextKeyword; });
  }, []);
  const {racks, total: rackTotal, summaryLoading, summaryError, reloadSummaries, layout, layoutLoading, layoutError, loadLayout, invalidateLayout,} = useRackReadModel({
    page: rackPage,
    pageSize: rackPageSize,
    keyword: overviewKeyword,
    siteId: selectedSiteId,
    locationId: unassignedOnlySiteId ? '' : selectedLocationId,
    unassignedOnly: Boolean(unassignedOnlySiteId),
    floor: overviewFilters.floor,
    room: overviewFilters.room,
    row: overviewFilters.row,
    health: overviewFilters.health,
  });
  const loading = summaryLoading || layoutLoading;
  /* -- Zoom / Collapse / Sidebar states -- */
  const [rackScale, setRackScale] = useState(1);
  const [collapseEmpty, setCollapseEmpty] = useState(false);
  const [showDeviceList, setShowDeviceList] = useState(false);
  const lastAutoDeviceListRackIdRef = useRef<string>('');
  const [selectedDeviceId, setSelectedDeviceId] = useState<string | null>(null);
  const [drawerVisible, setDrawerVisible] = useState(false);
  const rackScrollRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const rackImportButtonRef = useRef<HTMLButtonElement>(null);
  const rackWorkspaceRef = useRef<HTMLDivElement>(null);
  const healthCacheRef = useRef<Map<string, { data: HealthMap; expiresAt: number }>>(new Map());
  const healthAbortRef = useRef<AbortController | null>(null);
  const healthRequestSeqRef = useRef(0);
  const deviceTypesLoadedRef = useRef(false);
  const rackTypesLoadedRef = useRef(false);
  const [isRackFullscreen, setIsRackFullscreen] = useState(false);
  const [treeDragSource, setTreeDragSource] = useState<TreeDragSource | null>(null);
  const [treeDropHoverKey, setTreeDropHoverKey] = useState<string>('');
  const pendingFocusPlacementRef = useRef<{ rackId: string; placementId?: string | null } | null>(null);
  const pinnedJumpRackIdRef = useRef<string | null>(null);
  const installedAssetSet = useMemo(() => {
    const ids = new Set<string>();
    const snSet = new Set<string>();
    const nameSet = new Set<string>();
    layout?.devices.forEach(d => {
      if (d.asset_id) ids.add(d.asset_id);
      if (d.serial_number) snSet.add(d.serial_number.trim().toLowerCase());
      if (d.name) nameSet.add(d.name.trim().toLowerCase());
    });
    return { ids, snSet, nameSet };
  }, [layout]);
  const siteById = useMemo(() => new Map(sites.map(site => [site.id, site])), [sites]);
  const siteLabel = useCallback((rack?: Pick<Rack, 'site_id' | 'site_code' | 'site_name' | 'datacenter'>) => { return getRackSiteLabel(rack, siteById); }, [siteById]);
  const siteOptions = useMemo( () => sites.slice().sort((a, b) => (a.site_name || a.site_code).localeCompare(b.site_name || b.site_code)), [sites], );
  const siteNameById = useMemo( () => new Map(sites.map(site => [site.id, site.site_name || site.site_code])), [sites], );
  const planByLocationId = useMemo( () => new Map(spatialPlans.filter(sp => sp.location_id).map(sp => [sp.location_id, sp])), [spatialPlans], );
  const selectRoomLocation = useCallback((locId: string) => {
    setSelectedLocationId(locId);
    if (!locId) {
      setSelectedPlanId('');
      return;
    }
    const matchedPlan = spatialPlans.find(sp => sp.location_id === locId);
    setSelectedPlanId(matchedPlan?.id || '');
  }, [spatialPlans]);
  const locationById = useMemo( () => new Map(locations.map(loc => [loc.id, loc])), [locations], );
  const collapsedTreeKeys = useMemo(() => {
    const collapsed = new Set<string>();
    const addIfNotExpanded = (key: string) => { if (!expandedTreeKeys.has(key)) collapsed.add(key); };
    for (const site of siteOptions) {
      if (!site.id) continue;
      addIfNotExpanded(`site:${site.id}`);
      addIfNotExpanded(`unassigned:${site.id}`);
    }
    for (const loc of locations) {
      const sid = loc.site_id || 'default';
      addIfNotExpanded(`site:${sid}`);
      addIfNotExpanded(`unassigned:${sid}`);
      addIfNotExpanded(`loc:${loc.id}`);
    }
    for (const rack of racks) {
      const sid = rack.site_id || rack.datacenter || 'default';
      addIfNotExpanded(`site:${sid}`);
      addIfNotExpanded(`unassigned:${sid}`);
    }
    return collapsed;
  }, [siteOptions, locations, racks, expandedTreeKeys]);
  const unifiedTreeRows = useMemo(
    () => buildUnifiedInfraTree(siteOptions, locations, racks, collapsedTreeKeys, treeSearch),
    [siteOptions, locations, racks, collapsedTreeKeys, treeSearch],
  );
  const selectedLocationDescendantIds = useMemo( () => (selectedLocationId ? getDescendantIds(locations, selectedLocationId) : null), [locations, selectedLocationId], );
  const selectedLocationChain = useMemo(() => {
    const chain: SpatialLocationOption[] = [];
    const seen = new Set<string>();
    let curId = selectedLocationId;
    while (curId && !seen.has(curId)) {
      seen.add(curId);
      const loc = locationById.get(curId);
      if (!loc) break;
      chain.unshift(loc);
      curId = loc.parent_id || '';
    }
    return chain;
  }, [locationById, selectedLocationId]);
  const toggleTreeKey = useCallback((key: string) => {
    setExpandedTreeKeys(prev => { const next = new Set(prev); if (next.has(key)) next.delete(key); else next.add(key); return next; });
  }, []);
  const workspaceFilteredRacks = useMemo(() => {
    if (unassignedOnlySiteId) {
      return racks.filter( r => (r.site_id || r.datacenter || 'default') === unassignedOnlySiteId && (!r.location_id || !locationById.has(r.location_id)), );
    }
    if (selectedLocationDescendantIds && selectedLocationDescendantIds.size > 0) {
      return racks.filter(r => r.location_id && selectedLocationDescendantIds.has(r.location_id));
    }
    if (selectedSiteId) {
      return racks.filter(r => (r.site_id || r.datacenter || 'default') === selectedSiteId);
    }
    return racks;
  }, [locationById, racks, selectedLocationDescendantIds, selectedSiteId, unassignedOnlySiteId]);
  const room3dScopedRacks = useMemo(() => {
    if (!selectedPlanId || !activeSpatialLayout?.plan || activeSpatialLayout.plan.id !== selectedPlanId) {
      return workspaceFilteredRacks;
    }
    const boundRackIds = new Set<string>();
    for (const item of activeSpatialLayout.items) {
      if (item.item_type !== 'rack') continue;
      const rid = String(item.rack_id || '').trim();
      if (rid) boundRackIds.add(rid);
    }
    const planLocId = activeSpatialLayout.plan.location_id || '';
    const planDescendantIds = planLocId ? getDescendantIds(locations, planLocId) : null;
    const seen = new Set<string>();
    const scoped: typeof racks = [];
    const push = (r: (typeof racks)[number]) => { if (!seen.has(r.id)) { seen.add(r.id); scoped.push(r); } };
    if (planDescendantIds && planDescendantIds.size > 0) {
      for (const r of racks) {
        if ((r.location_id && planDescendantIds.has(r.location_id)) || boundRackIds.has(r.id)) {
          push(r);
        }
      }
    } else {
      for (const r of workspaceFilteredRacks) push(r);
      for (const r of racks) {
        if (boundRackIds.has(r.id)) push(r);
      }
    }
    return scoped;
  }, [activeSpatialLayout, locations, racks, selectedPlanId, workspaceFilteredRacks]);
  const rackTypeById = useMemo(() => { const map = new Map<string, RackType>(); rackTypes.forEach(rt => map.set(rt.id, rt)); return map; }, [rackTypes]);
  /* -- Data Fetchers -- */
  const loadSites = useCallback(async () => {
    try {
      setSites(await fetchJson<SiteOption[]>(`${API}/cmdb/sites`));
    } catch (e: any) {
      setError(e.message);
    }
  }, []);
  const loadDeviceTypes = useCallback(async () => {
    try {
      setDeviceTypes(await fetchJson<DeviceType[]>(`${API}/device-types`));
      deviceTypesLoadedRef.current = true;
    } catch {}
  }, []);
  const loadRackTypes = useCallback(async (): Promise<RackType[]> => {
    const list = await fetchJson<RackType[]>(`${API}/rack-types`);
    setRackTypes(list);
    rackTypesLoadedRef.current = true;
    return list;
  }, []);
  const loadStats = useCallback(async () => {
    try { setStats(await fetchJson<RackStats>(`${API}/racks/stats`)); } catch {}
  }, []);
  const loadSpatialCatalog = useCallback(async () => {
    try {
      const [locResp, planResp] = await Promise.all([
        apiRequest<{ data?: SpatialLocationOption[] } | SpatialLocationOption[]>(`${API}/locations`),
        apiRequest<{ data?: SpatialPlan[] } | SpatialPlan[]>(`${API}/spatial/plans`),
      ]);
      const locList = Array.isArray(locResp) ? locResp : (locResp?.data || []);
      const planList = Array.isArray(planResp) ? planResp : (planResp?.data || []);
      setLocations(locList);
      setSpatialPlans(planList);
      setSelectedPlanId((prev) => (prev && planList.some((p) => p.id === prev) ? prev : (planList[0]?.id || '')));
    } catch {
      // Spatial catalog load failures should not break core rack operations.
    }
  }, []);
  const loadHealthOverview = useCallback(async (rackId: string, force = false) => {
    const requestSeq = ++healthRequestSeqRef.current;
    healthAbortRef.current?.abort();
    if (!monitoringAllowed || !rackId) {
      healthCacheRef.current.clear();
      setHealthMap({});
      return;
    }
    const cached = healthCacheRef.current.get(rackId);
    if (!force && cached && cached.expiresAt > Date.now()) {
      setHealthMap(cached.data);
      return;
    }
    const controller = new AbortController();
    healthAbortRef.current = controller;
    try {
      const params = new URLSearchParams({ rack_id: rackId });
      const resp = await fetch(`${API}/device-health/overview?${params.toString()}`, {headers: authHeaders(), signal: controller.signal,});
      if (!resp.ok) return;
      const payload = await resp.json();
      if (controller.signal.aborted || requestSeq !== healthRequestSeqRef.current) return;
      const res = payload?.data ?? payload;
      const list = Array.isArray(res) ? res : (res?.items || res?.overview || []);
      const map: HealthMap = {};
      list.forEach((item: any) => {
        const info: HealthInfo = {
          status: item.health_status || item.status,
          cpu_usage: item.cpu_usage,
          memory_usage: item.memory_usage,
          temp: item.temp,
          open_alert_count: item.open_alert_count,
          critical_open_alerts: item.critical_open_alerts,
          warning_open_alerts: item.warning_open_alerts,
          network_device_id: item.id || item.device_id,
          network_hostname: item.hostname,
          network_ip: item.ip_address || item.mgmt_ip,
        };
        if (item.asset_id) map[item.asset_id] = info;
        if (item.id) map[item.id] = info;
        if (item.sn) map[item.sn.toLowerCase()] = info;
        if (item.hostname) map[item.hostname.toLowerCase()] = info;
      });
      healthCacheRef.current.set(rackId, { data: map, expiresAt: Date.now() + 60_000 });
      setHealthMap(map);
    } catch {
      // Telemetry lookup is optional enhancement
    }
  }, [monitoringAllowed]);
  const rackVM = useMemo(() => { if (!layout) return null; return normalizeRackToVM(layout, healthMap, siteLabel); }, [layout, healthMap, siteLabel]);
  useEffect(() => () => { healthRequestSeqRef.current += 1; healthAbortRef.current?.abort(); }, []);
  // Only fetch core stats & sites on initial mount; lazy-load deviceTypes / rackTypes on demand.
  useEffect(() => { loadStats(); loadSites(); void loadSpatialCatalog(); }, [loadStats, loadSites, loadSpatialCatalog]);
  // Reset page to 1 when tree selection scope changes
  useEffect(() => { setRackPage(1); }, [selectedSiteId, selectedLocationId, unassignedOnlySiteId]);
  useEffect(() => {
    // Only fetch activeSpatialLayout in 3D hall ('overview') mode; 2D editor ('room-layout') manages its own layout fetch.
    if (viewMode !== 'overview' || !selectedPlanId) {
      if (!selectedPlanId) {
        setActiveSpatialLayout(null);
        setActiveSpatialLoading(false);
        setActiveSpatialError('');
      }
      return;
    }
    const targetPlanId = selectedPlanId;
    const controller = new AbortController();
    let cancelled = false;
    // Item 04: Immediately clear previous 3D plan so plan A is never displayed while plan B is loading or failed.
    setActiveSpatialLayout(null);
    setActiveSpatialError('');
    setActiveSpatialLoading(true);
    apiRequest<{ data?: SpatialPlanLayout } | SpatialPlanLayout>(
      `${API}/spatial/plans/${encodeURIComponent(targetPlanId)}/layout`,
      { signal: controller.signal },
    )
      .then((resp) => {
        if (cancelled || controller.signal.aborted) return;
        const data = (resp && typeof resp === 'object' && 'data' in resp && resp.data) ? resp.data : (resp as SpatialPlanLayout);
        if (data?.plan && data.plan.id === targetPlanId) {
          setActiveSpatialLayout(data);
        } else {
          setActiveSpatialError(zh ? '返回的平面图数据与当前选择不一致' : 'Loaded layout does not match selected plan');
        }
      })
      .catch((err: any) => {
        if (cancelled || controller.signal.aborted || err?.name === 'AbortError') return;
        setActiveSpatialLayout(null);
        setActiveSpatialError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled && !controller.signal.aborted) {
          setActiveSpatialLoading(false);
        }
      });
    return () => { cancelled = true; controller.abort(); };
  }, [viewMode, selectedPlanId, activeSpatialRetryKey, zh]);
  useEffect(() => { if (viewMode === 'overview' && rackTotal > 50 && rackPageSize < 500) { setRackPageSize(500); } }, [viewMode, rackTotal, rackPageSize]);
  useEffect(() => {
    if ((viewMode === '2d' || viewMode === '3d') && selectedRackId) {
      void loadLayout(selectedRackId);
      void loadHealthOverview(selectedRackId);
    }
  }, [selectedRackId, loadHealthOverview, loadLayout, viewMode]);
  useEffect(() => { const nextError = summaryError || layoutError; if (nextError) setError(nextError); }, [summaryError, layoutError]);
  // Sync DCIM URL sub-route props on refresh / back / forward navigation
  const dcimSubRouteKey = useMemo(
    () =>
      JSON.stringify({
        dcimSection: dcimSection || '',
        subView: initialSubRoute?.subView || '',
        buildingId: initialSubRoute?.buildingId || '',
        roomId: initialSubRoute?.roomId || '',
        rackId: initialSubRoute?.rackId || '',
        siteId: initialSubRoute?.siteId || '',
      }),
    [dcimSection, initialSubRoute?.subView, initialSubRoute?.buildingId, initialSubRoute?.roomId, initialSubRoute?.rackId, initialSubRoute?.siteId,],
  );
  const lastSyncedSubRouteKeyRef = useRef<string>('');
  const selectRoomLocationRef = useRef(selectRoomLocation);
  selectRoomLocationRef.current = selectRoomLocation;
  const initialSubRouteRef = useRef(initialSubRoute);
  initialSubRouteRef.current = initialSubRoute;
  useEffect(() => {
    if (!dcimSection && !initialSubRouteRef.current) return;
    // Guard against parent re-renders or spatialPlans refreshes resetting active 2D/3D canvas state.
    if (lastSyncedSubRouteKeyRef.current === dcimSubRouteKey) return;
    lastSyncedSubRouteKeyRef.current = dcimSubRouteKey;
    const subRoute = initialSubRouteRef.current;
    const nextViewMode = resolveDcimInitialViewMode(dcimSection, subRoute);
    setViewMode(nextViewMode);
    if (subRoute?.siteId !== undefined) {
      setSelectedSiteId(subRoute.siteId);
      setUnassignedOnlySiteId('');
    }
    if (subRoute?.roomId) {
      selectRoomLocationRef.current(subRoute.roomId);
    } else if (subRoute?.buildingId) {
      selectRoomLocationRef.current(subRoute.buildingId);
    }
    if (subRoute?.rackId) {
      setSelectedRackId(subRoute.rackId);
    }
  }, [dcimSubRouteKey, dcimSection]);
  // Ensure spatial plan binds once catalog finishes loading for deep-linked room routes
  useEffect(() => {
    if (!selectedLocationId || selectedPlanId || spatialPlans.length === 0) return;
    const matchedPlan = spatialPlans.find(sp => sp.location_id === selectedLocationId);
    if (matchedPlan) {
      setSelectedPlanId(matchedPlan.id);
    }
  }, [selectedLocationId, selectedPlanId, spatialPlans]);
  const syncDcimRoomUrl = useCallback(
    (nextMode: RackWorkspaceViewMode, locId?: string) => {
      if (!onNavigateDcim || dcimSection !== 'rooms') return;
      const effLocId = locId ?? selectedLocationId;
      const query = selectedSiteId ? { siteId: selectedSiteId } : undefined;
      if (nextMode === 'building') {
        onNavigateDcim(effLocId ? buildDcimBuildingPath(effLocId, query) : buildDcimBuildingsPath(query));
        return;
      }
      if (nextMode === 'room-layout') {
        onNavigateDcim(effLocId ? buildDcimRoomDetailPath(effLocId, 'layout', query) : buildDcimRoomsPath(query));
        return;
      }
      if (nextMode === 'overview') {
        onNavigateDcim(effLocId ? buildDcimRoomDetailPath(effLocId, 'scene', query) : buildDcimRoomsPath(query));
        return;
      }
      if (nextMode === 'room-overview') {
        onNavigateDcim(effLocId ? buildDcimRoomDetailPath(effLocId, 'overview', query) : buildDcimRoomsPath(query));
      }
    },
    [dcimSection, onNavigateDcim, selectedLocationId, selectedSiteId],
  );
  const jumpToRackPlacement = useCallback((rackId: string, placementId?: string | null) => {
    if (!rackId) return;
    pinnedJumpRackIdRef.current = rackId;
    pendingFocusPlacementRef.current = placementId ? { rackId, placementId } : null;
    const targetRack = racks.find(r => r.id === rackId);
    if (targetRack) {
      if (targetRack.site_id) setSelectedSiteId(targetRack.site_id);
      setUnassignedOnlySiteId('');
      if (targetRack.location_id) selectRoomLocation(targetRack.location_id);
    } else {
      setSelectedSiteId('');
      setUnassignedOnlySiteId('');
      selectRoomLocation('');
    }
    setSelectedRackId(rackId);
    setViewMode(prev => (prev === '3d' ? '3d' : '2d'));
    if (selectedRackId === rackId && layout?.id === rackId && placementId) {
      setSelectedDeviceId(placementId);
      setDrawerVisible(true);
      pendingFocusPlacementRef.current = null;
      pinnedJumpRackIdRef.current = null;
    }
  }, [layout?.id, racks, selectRoomLocation, selectedRackId]);
  useEffect(() => {
    if (summaryLoading) return;
    if (pinnedJumpRackIdRef.current && selectedRackId === pinnedJumpRackIdRef.current) {
      return;
    }
    // Preserve deep-linked rackId in DCIM single-rack mode even if not in current summary page,
    // without overriding an explicit user jump to another rack.
    if (dcimSection === 'racks' && initialSubRoute?.rackId) {
      if (!selectedRackId) {
        setSelectedRackId(initialSubRoute.rackId);
      }
      return;
    }
    // A rack detail is an explicit selection; the summary page may change while opening it.
    if (viewMode === '2d' || viewMode === '3d') return;
    if (racks.length === 0) {
      if (selectedRackId) {
        setSelectedRackId('');
        void loadLayout('');
      }
      return;
    }
    if (!selectedRackId || !racks.some(r => r.id === selectedRackId)) {
      setSelectedRackId(racks[0].id);
    }
  }, [dcimSection, initialSubRoute?.rackId, loadLayout, racks, selectedRackId, summaryLoading, viewMode]);
  useEffect(() => {
    if (!selectedRackId) {
      setSelectedRackSummary(null);
      return;
    }
    const currentSummary = racks.find(r => r.id === selectedRackId);
    if (currentSummary) setSelectedRackSummary(currentSummary);
  }, [racks, selectedRackId]);
  useEffect(() => {
    const pending = pendingFocusPlacementRef.current;
    if (!pending || !layout || layout.id !== pending.rackId) return;
    const targetId = pending.placementId;
    pendingFocusPlacementRef.current = null;
    pinnedJumpRackIdRef.current = null;
    if (targetId && layout.devices.some(d => d.id === targetId)) {
      setSelectedDeviceId(targetId);
      setDrawerVisible(true);
    }
  }, [layout]);
  useEffect(() => {
    if (!layout || !selectedRackId || layout.id !== selectedRackId) return;
    if (lastAutoDeviceListRackIdRef.current === layout.id) return;
    lastAutoDeviceListRackIdRef.current = layout.id;
    const isWide = typeof window !== 'undefined' ? window.innerWidth >= 1280 : true;
    setShowDeviceList(layout.devices.length > 0 && isWide);
  }, [layout, selectedRackId]);
  const selectedRack = racks.find(r => r.id === selectedRackId) || (selectedRackSummary?.id === selectedRackId ? selectedRackSummary : undefined);
  const placementOps = useRackPlacementOps({
    zh,
    selectedSiteId,
    selectedRackId,
    selectedRack,
    layout,
    sites,
    siteLabel,
    drawerVisible,
    selectedDeviceId,
    setSelectedDeviceId,
    setDrawerVisible,
    invalidateLayout,
    loadLayout,
    reloadSummaries,
    loadStats,
    jumpToRackPlacement,
    setError,
  });
  const {
    placementSearchQuery, setPlacementSearchQuery, placementSearchResults, setPlacementSearchResults,
    placementSearchLoading, placementSearchOpen, setPlacementSearchOpen, placementSearchBoxRef,
    drawerAssetDetail, setDrawerAssetDetail, drawerAssetLoading, setDrawerAssetLoading,
    drawerStackMembers, drawerStackMembersLoading, showRelocatePanel, setShowRelocatePanel,
    relocateForm, setRelocateForm, relocateSaving, relocateError, setRelocateError,
    confirmRemoveDevice, setConfirmRemoveDevice, confirmMoveDevice, setConfirmMoveDevice,
    handleSaveDeviceRelocation, handleRemoveDevice, confirmRemoveDeviceAction,
    handleDeviceMove, confirmMoveDeviceAction,
  } = placementOps;
  const refresh = () => {
    invalidateLayout();
    healthCacheRef.current.clear();
    reloadSummaries();
    if (selectedRackId) void loadLayout(selectedRackId, true);
    if (rackTypesLoadedRef.current) void loadRackTypes();
    void loadStats();
    if (selectedRackId) void loadHealthOverview(selectedRackId, true);
  };
  const handleDeviceSelect = (deviceId: string) => { setSelectedDeviceId(deviceId); setDrawerVisible(true); };
  const handleDrawerClose = () => { setDrawerVisible(false); setSelectedDeviceId(null); setDrawerAssetDetail(null); setDrawerAssetLoading(false); };
  useEffect(() => {
    const handleFullscreenChange = () => { setIsRackFullscreen(document.fullscreenElement === rackWorkspaceRef.current); };
    document.addEventListener('fullscreenchange', handleFullscreenChange);
    return () => document.removeEventListener('fullscreenchange', handleFullscreenChange);
  }, []);
  const handleToggleRackFullscreen = useCallback(async () => {
    const target = rackWorkspaceRef.current;
    if (!target) return;
    try {
      if (isRackFullscreen) {
        if (document.fullscreenElement) {
          await document.exitFullscreen();
        } else {
          // Some embedded browser surfaces resize the page without exposing a
          // document.fullscreenElement. Keep the shell toggle reversible there.
          setIsRackFullscreen(false);
        }
        return;
      }
      await target.requestFullscreen();
    } catch (fullscreenError) {
      console.error('Rack workspace fullscreen toggle failed:', fullscreenError);
      setError(zh ? '无法切换全屏，请检查浏览器权限' : 'Unable to toggle fullscreen. Check browser permissions.');
    }
  }, [isRackFullscreen, zh]);
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => { if (e.key === 'Escape' && drawerVisible) { handleDrawerClose(); } };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [drawerVisible]);
  const handleDownloadTemplate = async () => {
    setError('');
    try {
      const effectiveRackTypes = rackTypesLoadedRef.current ? rackTypes : await loadRackTypes().catch(() => rackTypes);
      await downloadRackImportTemplate({ zh, locations, locationById, siteOptions, siteById, rackTypes: effectiveRackTypes });
    } catch (err: any) {
      setError(zh ? `下载导入模板失败：${err?.message || '未知错误'}` : `Template download failed: ${err?.message || 'unknown error'}`);
    }
  };
  const handleExportRacks = async () => {
    setError('');
    setRackImportNotice('');
    try {
      if (!racks.length) {
        setError(zh ? '当前没有可导出的机柜。' : 'No racks available to export.');
        return;
      }
      const effectiveRackTypes = rackTypesLoadedRef.current ? rackTypes : await loadRackTypes().catch(() => rackTypes);
      const count = await exportRacksWorkbook({ zh, racks, locationById, siteById, rackTypes: effectiveRackTypes });
      setRackImportNotice(zh ? `已导出 ${count} 台机柜清单 (.xlsx)。` : `Exported ${count} racks (.xlsx).`);
    } catch (err: any) {
      setError(zh ? `导出机柜失败：${err?.message || '未知错误'}` : `Rack export failed: ${err?.message || 'unknown error'}`);
    }
  };
  const handleImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file || rackImportStage) return;
    setError('');
    setRackImportError('');
    setRackImportNotice('');
    setRackImportStage('reading');
    try {
      const pending = await parseAndPreviewRackImport({
        file,
        zh,
        rackTypes,
        rackTypesLoaded: rackTypesLoadedRef.current,
        loadRackTypes,
        onPreviewStage: () => setRackImportStage('previewing'),
      });
      setRackImportPending(pending);
    } catch (err: any) {
      setError(zh ? `导入预览失败：${err?.message || '请求失败'}` : `Import preview failed: ${err?.message || 'request failed'}`);
    } finally {
      setRackImportStage(null);
    }
  };
  const confirmRackImport = async () => {
    if (!rackImportPending || rackImportStage) return;
    setRackImportError('');
    setRackImportStage('importing');
    try {
      const result = await requestRackImport(false, rackImportPending.racks, zh);
      const count = Array.isArray(result.data) ? result.data.length : rackImportPending.racks.length;
      setRackImportPending(null);
      setRackImportNotice(zh ? `导入完成：成功导入 ${count} 个机柜。` : `Import complete: ${count} racks imported.`);
      refresh();
    } catch (err: any) {
      setRackImportError(err?.message || (zh ? '导入失败，请重试。' : 'Import failed. Try again.'));
    } finally {
      setRackImportStage(null);
    }
  };
  const formatLocationHierarchyPath = (loc: SpatialLocationOption): string => {
    const parts: string[] = [loc.name];
    const visited = new Set<string>([loc.id]);
    let currParentId = loc.parent_id;
    while (currParentId && !visited.has(currParentId)) {
      visited.add(currParentId);
      const parent = locationById.get(currParentId);
      if (!parent) break;
      parts.unshift(parent.name);
      currParentId = parent.parent_id;
    }
    return parts.join(' / ');
  };
  const spatialCrud = useRackSpatialCrud({
    zh,
    locations,
    locationById,
    siteOptions,
    rackTypes,
    racks,
    selectedSiteId,
    selectedLocationId,
    unassignedOnlySiteId,
    selectedRackId,
    setSelectedSiteId,
    setSelectedLocationId,
    setSelectedPlanId,
    setUnassignedOnlySiteId,
    setSelectedRackId,
    setViewMode,
    selectRoomLocation,
    syncDcimRoomUrl,
    loadSpatialCatalog,
    reloadSummaries,
    loadStats,
    loadLayout,
    invalidateLayout,
    refresh,
    setError,
  });
  const installWorkflow = useRackInstallWorkflow({
    zh,
    layout,
    selectedRackId,
    viewSide,
    deviceTypes,
    isAssetAvailable: isAssetAvailableForMount,
    installedAssetKeys: installedAssetSet,
    invalidateLayout,
    loadLayout,
    reloadSummaries,
    loadStats,
  });
  const {
    showRoomModal, setShowRoomModal, roomForm, setRoomForm, roomFormError, setRoomFormError, roomSaving,
    editingLocation, setEditingLocation, editingDisallowedParentIds, confirmDeleteLocation, setConfirmDeleteLocation,
    deleteLocationError, setDeleteLocationError, deletingLocation,
    pendingRelocation, setPendingRelocation, relocating, relocationError, setRelocationError,
    showRackModal, setShowRackModal, editingRack, rackForm, setRackForm, rackFormError,
    blockedDeleteRack, setBlockedDeleteRack, confirmDeleteRack, setConfirmDeleteRack,
    applyRackTypeToForm, openNewRoomModal, openEditRoomModal, confirmDeleteLocationAction,
    saveRoomOrLocation, confirmRelocationAction, openNewRackFor, openNewRack,
    openEditRack, saveRack, handleDeleteRack, confirmDeleteRackAction,
  } = spatialCrud;
  const {
    showDeviceModal, deviceForm, setDeviceForm, formError,
    assets, availableAssets, assetsLoading, assetTotal, assetPage, assetSearch, setAssetSearch,
    installAssetsCanLoadMore, selectedAsset, assetStackMembers, assetStackMembersLoading,
    assetStackMembersError, showAddMemberForm, setShowAddMemberForm, addMemberSaving,
    addMemberError, setAddMemberError, newMemberForm, setNewMemberForm,
    fetchInstallAssets, closeInstallModal, openInstallDevice, openInstallDeviceAtU,
    resolveStartUForInstall, handleAssetSelect, handleSelectStackMember,
    handleCreateStackMember, saveDevice, handleReselect,
  } = installWorkflow;
  useEffect(() => { if (showDeviceModal && !deviceTypesLoadedRef.current) { void loadDeviceTypes(); } }, [showDeviceModal, loadDeviceTypes]);
  useEffect(() => { if (showRackModal && !rackTypesLoadedRef.current) { void loadRackTypes().catch(() => {}); } }, [showRackModal, loadRackTypes]);
  /* -- Fit-to-screen zoom -- */
  const handleFitToScreen = useCallback(() => {
    if (!rackScrollRef.current || !layout) return;
    const containerH = rackScrollRef.current.clientHeight - 40;
    const rackH = layout.total_u * U_PX + 8;
    if (rackH <= 0) return;
    const fit = Math.min(1, containerH / rackH);
    setRackScale(Math.max(0.3, Math.round(fit * 100) / 100));
  }, [layout]);
  const handleResetZoom = useCallback(() => setRackScale(1), []);
  const handleZoomIn = useCallback(() => setRackScale(v => Math.min(1.5, Number((v + 0.12).toFixed(2)))), []);
  const handleZoomOut = useCallback(() => setRackScale(v => Math.max(0.55, Number((v - 0.12).toFixed(2)))), []);
  const handleScrollToDevices = useCallback(() => {
    const container = rackScrollRef.current;
    if (!container || !layout) return;
    const mounted = layout.devices.filter(d => (d.mount_kind || 'u_mount') === 'u_mount' && d.start_u != null);
    if (!mounted.length) return;
    const maxEndU = Math.max(...mounted.map(d => (d.start_u ?? 1) + (d.height_u ?? d.u_height ?? 1) - 1));
    const minStartU = Math.min(...mounted.map(d => d.start_u ?? 1));
    const midU = (maxEndU + minStartU) / 2;
    const targetY = (layout.total_u - midU) * U_PX * rackScale;
    if (typeof container.scrollTo === 'function') {
      container.scrollTo({ top: Math.max(0, targetY - container.clientHeight * 0.42), behavior: 'smooth', });
    }
  }, [layout, rackScale]);
  // Auto-scroll 2D rack to installed equipment when switching racks so bottom-mounted devices are immediately visible
  useEffect(() => {
    if (viewMode !== '2d' || !layout || collapseEmpty) return;
    const timer = window.setTimeout(() => { handleScrollToDevices(); }, 120);
    return () => window.clearTimeout(timer);
  }, [layout?.id, viewMode]);
  /* -- Download PNG -- */
  const handleDownloadRack = useCallback(() => { if (layout) exportRackElevationPng(layout, viewSide, zh); }, [layout, viewSide, zh]);
  // Sync top PageHero KPI badges with currently selected left-tree scope (Site / Room / Floor)
  const heroStats = useMemo(() => {
    const isFilteredScope = Boolean(selectedSiteId || selectedLocationId || unassignedOnlySiteId);
    if (!isFilteredScope) return stats;
    const scoped = racks.filter((r) => {
      if (unassignedOnlySiteId) return r.site_id === unassignedOnlySiteId && !r.location_id;
      if (selectedLocationDescendantIds) return Boolean(r.location_id && selectedLocationDescendantIds.has(r.location_id));
      if (selectedSiteId) return r.site_id === selectedSiteId;
      return true;
    });
    const totalRacks = scoped.length;
    const totalDevices = scoped.reduce((s, r) => s + (r.device_count || 0), 0);
    const usedU = scoped.reduce((s, r) => s + (r.used_u || 0), 0);
    const totalU = scoped.reduce((s, r) => s + Math.max(1, r.total_u || 42), 0);
    const utilization = totalU > 0 ? Number(((usedU / totalU) * 100).toFixed(1)) : 0;
    const powerUsed = scoped.reduce((s, r) => s + (r.power_used_watts || 0), 0);
    const powerCap = scoped.reduce((s, r) => s + (r.power_capacity_watts || 0), 0);
    return {
      total_racks: totalRacks,
      total_devices: totalDevices,
      used_u: usedU,
      total_u: totalU,
      utilization,
      total_power_used_watts: powerUsed,
      total_power_capacity_watts: powerCap,
      power_utilization_pct: powerCap > 0 ? Math.round((powerUsed / powerCap) * 100) : 0,
    };
  }, [stats, racks, selectedSiteId, selectedLocationId, selectedLocationDescendantIds, unassignedOnlySiteId]);
  return (
    <div className="flex flex-col h-full overflow-hidden">
      <input ref={fileInputRef} type="file" accept=".xlsx,.xls,.csv" className="hidden" disabled={Boolean(rackImportStage || rackImportPending)} onChange={handleImport} />
      <PageHero
        compact
        icon={Building2}
        title={
          dcimSection === 'racks'
            ? (zh ? '机柜管理' : 'Rack Management')
            : (zh ? '机房管理' : 'Room Management')
        }
        subtitle={
          viewMode === '2d' || viewMode === '3d'
            ? undefined
            : dcimSection === 'racks'
              ? (zh ? '单机柜 2D 正反面板 · 3D 视图 · U 位上下架编排' : '2D front/rear elevation · Single-rack 3D · U-slot mounting')
              : (zh ? '物理资源树 · 2D/3D 空间布局 · 单机柜 U 位编排' : 'Infrastructure tree · 2D/3D layout · U-slot mounting')
        }
        actions={(
          <div className="flex items-center gap-2">
            {rackImportStage && rackImportStage !== 'importing' && (
              <span role="status" aria-live="polite" className="text-xs font-medium" style={{ color: 'var(--muted-text)' }}>
                {rackImportStage === 'reading'
                  ? (zh ? '正在读取工作簿…' : 'Reading workbook…')
                  : (zh ? '正在校验并生成预览…' : 'Validating and preparing preview…')}
              </span>
            )}
            {rackImportNotice && (
              <span role="status" aria-live="polite" className="max-w-60 rounded-lg bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-700 dark:text-emerald-300">
                {rackImportNotice}
              </span>
            )}
            {heroStats && viewMode !== '2d' && viewMode !== '3d' && (
              <div className="hidden items-center gap-1.5 lg:flex">
                {[
                  { label: zh ? '机柜' : 'Racks', value: heroStats.total_racks, color: '#06b6d4', icon: <LayoutGrid size={13} /> },
                  { label: zh ? '设备' : 'Devices', value: heroStats.total_devices, color: '#6366f1', icon: <Server size={13} /> },
                  { label: zh ? 'U位' : 'U', value: `${heroStats.used_u}/${heroStats.total_u}`, color: '#10b981', icon: <Layers size={13} /> },
                  { label: zh ? '利用率' : 'Util', value: `${heroStats.utilization}%`, color: heroStats.utilization > 80 ? '#ef4444' : heroStats.utilization > 60 ? '#f59e0b' : '#10b981', icon: <Eye size={13} /> },
                  ...(monitoringAllowed && heroStats.total_power_used_watts != null ? [{
                    label: zh ? '总功耗' : 'Power',
                    value: heroStats.total_power_capacity_watts
                      ? `${heroStats.total_power_used_watts}/${heroStats.total_power_capacity_watts}W`
                      : `${heroStats.total_power_used_watts}W`,
                    color: heroStats.total_power_capacity_watts && (heroStats.power_utilization_pct ?? 0) > 80 ? '#ef4444' : heroStats.total_power_capacity_watts && (heroStats.power_utilization_pct ?? 0) > 60 ? '#f59e0b' : '#10b981',
                    icon: <Zap size={13} />,
                  }] : []),
                ].map((s, i) => (
                  <div key={i} className="flex items-center gap-1.5 rounded-lg px-2 py-1" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }}>
                    <span style={{ color: s.color }}>{s.icon}</span>
                    <span className="text-[11px] font-bold" style={{ color: s.color }}>{s.value}</span>
                    <span className="text-[10px]" style={{ color: 'var(--muted-text)' }}>{s.label}</span>
                  </div>
                ))}
              </div>
            )}
            <ActionIconGroup label={zh ? '机柜工具' : 'Rack tools'}>
              <ActionIconButton icon={FileText} label={zh ? '下载导入模板' : 'Download import template'} variant="accent" onClick={() => void handleDownloadTemplate()} />
              <ActionIconButton
                ref={rackImportButtonRef}
                icon={Upload}
                label={rackImportStage ? (zh ? '正在处理机柜导入' : 'Rack import in progress') : (zh ? '导入机柜' : 'Import racks')}
                variant="accent"
                disabled={Boolean(rackImportStage || rackImportPending)}
                onClick={() => fileInputRef.current?.click()}
              />
              <ActionIconButton icon={Download} label={zh ? '导出机柜清单' : 'Export racks'} variant="accent" onClick={() => void handleExportRacks()} />
            </ActionIconGroup>
          </div>
        )}
      />
      <div className="flex-1 flex flex-col gap-2.5 overflow-hidden px-4 py-2.5 min-h-0">
      {/* -- Main: Unified Left Tree + Context Workspace -- */}
      <div
        ref={rackWorkspaceRef}
        className={`relative flex gap-3 flex-1 min-h-0 ${isRackFullscreen ? 'p-3 bg-[#090d16]' : ''}`}
      >
        {/* Left: Unified Infrastructure Tree */}
        {!treeCollapsed && (
          <RackInfraTreePanel
            zh={zh}
            viewMode={viewMode}
            treeSearch={treeSearch}
            onTreeSearchChange={setTreeSearch}
            onCollapse={() => setTreeCollapsed(true)}
            selectedSiteId={selectedSiteId}
            selectedLocationId={selectedLocationId}
            unassignedOnlySiteId={unassignedOnlySiteId}
            selectedRackId={selectedRackId}
            totalRacksCount={stats?.total_racks ?? rackTotal}
            locations={locations}
            locationById={locationById}
            siteNameById={siteNameById}
            planByLocationId={planByLocationId}
            racks={racks}
            unifiedTreeRows={unifiedTreeRows}
            collapsedTreeKeys={collapsedTreeKeys}
            treeDragSource={treeDragSource}
            treeDropHoverKey={treeDropHoverKey}
            onToggleTreeKey={toggleTreeKey}
            onSetDragSource={setTreeDragSource}
            onSetDropHoverKey={setTreeDropHoverKey}
            onRequestRelocation={(req) => { setRelocationError(''); setPendingRelocation(req); }}
            onSelectAll={() => {
              setSelectedSiteId('');
              setUnassignedOnlySiteId('');
              selectRoomLocation('');
              if (viewMode === '2d' || viewMode === '3d') setViewMode('room-overview');
            }}
            onSelectSite={(siteId) => {
              setSelectedSiteId(siteId);
              setUnassignedOnlySiteId('');
              selectRoomLocation('');
              if (viewMode === '2d' || viewMode === '3d') setViewMode('room-overview');
            }}
            onSelectUnassigned={(siteId) => {
              setSelectedSiteId(siteId);
              setUnassignedOnlySiteId(siteId);
              selectRoomLocation('');
              setViewMode('room-overview');
            }}
            onSelectLocation={(siteId, locationId) => {
              setSelectedSiteId(siteId);
              setUnassignedOnlySiteId('');
              selectRoomLocation(locationId);
              if (viewMode === '2d' || viewMode === '3d') setViewMode('room-overview');
            }}
            onSelectRack={(rack, siteId) => {
              setSelectedRackId(rack.id);
              setSelectedSiteId(rack.site_id || siteId);
              setUnassignedOnlySiteId('');
              selectRoomLocation(rack.location_id || '');
              if (viewMode === 'overview') setRoom3dFocusNonce(n => n + 1);
              else if (viewMode !== '3d') setViewMode('2d');
            }}
            onOpenNewRoomModal={openNewRoomModal}
            onOpenNewRackFor={openNewRackFor}
            onOpenEditLocation={openEditRoomModal}
            onRequestDeleteLocation={(loc) => { setDeleteLocationError(''); setConfirmDeleteLocation(loc); }}
            onOpenEditRack={openEditRack}
            onDeleteRack={(id) => void handleDeleteRack(id)}
            formatLocationPath={formatLocationHierarchyPath}
          />
        )}
        {/* Center: Context-Aware Workspace */}
        <div className="flex-1 rounded-xl overflow-hidden flex flex-col relative min-w-0" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }}>
          <RackWorkspaceHeader
            zh={zh}
            dcimSection={dcimSection}
            viewMode={viewMode}
            rackReturnViewMode={rackReturnViewMode}
            treeCollapsed={treeCollapsed}
            selectedSiteId={selectedSiteId}
            selectedLocationId={selectedLocationId}
            unassignedOnlySiteId={unassignedOnlySiteId}
            selectedRackId={selectedRackId}
            selectedRack={selectedRack}
            initialRoomId={initialSubRoute?.roomId}
            siteLabel={siteById.get(selectedSiteId || selectedRack?.site_id || '')?.site_name || siteById.get(selectedSiteId || selectedRack?.site_id || '')?.site_code || selectedSiteId || selectedRack?.site_id || ''}
            selectedLocationChain={selectedLocationChain}
            locationById={locationById}
            placementSearchBoxRef={placementSearchBoxRef}
            placementSearchQuery={placementSearchQuery}
            placementSearchOpen={placementSearchOpen}
            placementSearchLoading={placementSearchLoading}
            placementSearchResults={placementSearchResults}
            onExpandTree={() => setTreeCollapsed(false)}
            onSelectAll={() => {
              setSelectedSiteId('');
              setUnassignedOnlySiteId('');
              selectRoomLocation('');
              setViewMode('room-overview');
            }}
            onSelectSite={(siteId) => {
              setSelectedSiteId(siteId);
              setUnassignedOnlySiteId('');
              selectRoomLocation('');
              setViewMode('room-overview');
            }}
            onSelectUnassigned={(siteId) => {
              setSelectedSiteId(siteId);
              setUnassignedOnlySiteId(siteId);
              selectRoomLocation('');
              setViewMode('room-overview');
            }}
            onSelectLocation={(loc) => {
              setSelectedSiteId(loc.site_id);
              setUnassignedOnlySiteId('');
              selectRoomLocation(loc.id);
              if (viewMode === '2d' || viewMode === '3d') setViewMode('room-overview');
            }}
            onPlacementSearchQueryChange={setPlacementSearchQuery}
            onPlacementSearchOpenChange={setPlacementSearchOpen}
            onClearPlacementSearch={() => {
              setPlacementSearchQuery('');
              setPlacementSearchResults([]);
              setPlacementSearchOpen(false);
            }}
            onJumpToPlacement={jumpToRackPlacement}
            onSetViewMode={setViewMode}
            onResetRackPage={() => setRackPage(1)}
            onSyncDcimRoomUrl={syncDcimRoomUrl}
            onNavigateDcim={onNavigateDcim}
            onOpenQuickRoomModal={() => setShowQuickRoomModal(true)}
            onOpenNewRoomModal={() => openNewRoomModal()}
            onOpenNewRack={openNewRack}
          />
          {viewMode === 'room-overview' ? (
            <React.Suspense fallback={<div className="flex flex-1 items-center justify-center text-xs" style={{ color: 'var(--muted-text)' }}>{zh ? '正在加载机房总览...' : 'Loading room overview...'}</div>}>
            <RoomRackOverview
              racks={racks}
              locations={locations}
              selectedLocationId={selectedLocationId}
              selectedLocationIds={selectedLocationDescendantIds}
              selectedSiteId={selectedSiteId}
              unassignedOnlySiteId={unassignedOnlySiteId}
              siteNameById={siteNameById}
              zh={zh}
              loading={summaryLoading}
              serverTotal={rackTotal}
              page={rackPage}
              pageSize={rackPageSize}
              onPageChange={setRackPage}
              onPageSizeChange={(nextSize) => {
                setRackPageSize(nextSize);
                setRackPage(1);
              }}
              onServerKeywordChange={handleOverviewKeywordChange}
              onOpenRack={(rackId) => {
                const target = racks.find(r => r.id === rackId);
                setSelectedRackId(rackId);
                if (target?.site_id) setSelectedSiteId(target.site_id);
                setUnassignedOnlySiteId('');
                if (target?.location_id) selectRoomLocation(target.location_id);
                setViewMode('2d');
              }}
              onNewRackInLocation={(locId, siteId) => openNewRackFor(locId, siteId)}
              onNewRoom={() => setShowQuickRoomModal(true)}
              onOpenFloorplan={(locId) => {
                if (locId) {
                  const matchedLoc = locationById.get(locId);
                  if (matchedLoc) setSelectedSiteId(matchedLoc.site_id);
                  setUnassignedOnlySiteId('');
                  selectRoomLocation(locId);
                }
                setViewMode('room-layout');
                syncDcimRoomUrl('room-layout', locId);
              }}
              onOpen3DRoom={(locId) => {
                if (locId) {
                  const matchedLoc = locationById.get(locId);
                  if (matchedLoc) setSelectedSiteId(matchedLoc.site_id);
                }
                setUnassignedOnlySiteId('');
                selectRoomLocation(locId || '');
                setRackPage(1);
                setViewMode('overview');
                syncDcimRoomUrl('overview', locId || '');
              }}
              onMoveRackToLocation={async (rack, targetLocationId) => {
                await putJson(`${API}/racks/${rack.id}`, { location_id: targetLocationId });
                invalidateLayout(rack.id);
                await Promise.all([reloadSummaries(), loadSpatialCatalog(), loadStats()]);
              }}
            />
            </React.Suspense>
          ) : viewMode === 'building' ? (
            <React.Suspense
              fallback={
                <div className="flex flex-1 items-center justify-center text-xs" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '正在加载楼栋 3D/2D 视图...' : 'Loading building 3D/2D view...'}
                </div>
              }
            >
              <BuildingDigitalTwinView
                locations={locations}
                racks={racks}
                selectedSiteId={selectedSiteId}
                selectedLocationId={selectedLocationId}
                siteNameById={siteNameById}
                zh={zh}
                onSelectLocation={(locId) => {
                  if (locId === selectedLocationId) return;
                  const matchedLoc = locId ? locationById.get(locId) : undefined;
                  if (matchedLoc) setSelectedSiteId(matchedLoc.site_id);
                  setUnassignedOnlySiteId('');
                  selectRoomLocation(locId);
                }}
                onDrillToRoomOverview={(locId) => {
                  const matchedLoc = locationById.get(locId);
                  if (matchedLoc) setSelectedSiteId(matchedLoc.site_id);
                  setUnassignedOnlySiteId('');
                  selectRoomLocation(locId);
                  setViewMode('room-overview');
                }}
                onDrillToRoom2D={(locId) => {
                  const matchedLoc = locationById.get(locId);
                  if (matchedLoc) setSelectedSiteId(matchedLoc.site_id);
                  setUnassignedOnlySiteId('');
                  selectRoomLocation(locId);
                  setViewMode('room-layout');
                }}
                onDrillToRoom3D={(locId) => {
                  const matchedLoc = locationById.get(locId);
                  if (matchedLoc) setSelectedSiteId(matchedLoc.site_id);
                  setUnassignedOnlySiteId('');
                  selectRoomLocation(locId);
                  setRackPage(1);
                  setViewMode('overview');
                }}
                onNewRoom={() => openNewRoomModal()}
              />
            </React.Suspense>
          ) : viewMode === 'room-layout' ? (
            <RackRoomLayoutPanel
              zh={zh}
              spatialPlans={spatialPlans}
              selectedPlanId={selectedPlanId}
              racks={racks}
              onSelectPlan={(nextId) => {
                setSelectedPlanId(nextId);
                const matched = spatialPlans.find(sp => sp.id === nextId);
                if (matched?.location_id) setSelectedLocationId(matched.location_id);
                if (matched?.site_id) setSelectedSiteId(matched.site_id);
                setUnassignedOnlySiteId('');
              }}
              onOpen3DOverview={() => { setRackPage(1); setViewMode('overview'); }}
              onOpenRack={(rackId) => {
                const target = racks.find(r => r.id === rackId);
                setSelectedRackId(rackId);
                if (target?.site_id) setSelectedSiteId(target.site_id);
                setUnassignedOnlySiteId('');
                if (target?.location_id) selectRoomLocation(target.location_id);
                setViewMode('2d');
              }}
              onLayoutSaved={(saved) => setActiveSpatialLayout(saved)}
              onOpenQuickRoomModal={() => setShowQuickRoomModal(true)}
            />
          ) : viewMode === 'overview' ? (
            <Rack3DOverviewPanel
              zh={zh}
              spatialPlans={spatialPlans}
              selectedPlanId={selectedPlanId}
              activeSpatialLayout={activeSpatialLayout}
              activeSpatialLoading={activeSpatialLoading}
              activeSpatialError={activeSpatialError}
              summaryLoading={summaryLoading}
              summaryError={summaryError}
              rackTotal={rackTotal}
              room3dScopedRacks={room3dScopedRacks}
              selectedRackId={selectedRackId}
              roomName={
                (selectedPlanId && activeSpatialLayout?.plan?.id === selectedPlanId
                  ? activeSpatialLayout.plan.name
                  : selectedLocationChain[selectedLocationChain.length - 1]?.name) ||
                (selectedSiteId ? siteNameById.get(selectedSiteId) : undefined)
              }
              focusRackNonce={room3dFocusNonce}
              overviewKeyword={overviewKeyword}
              overviewFilterDraft={overviewFilterDraft}
              overviewFilters={overviewFilters}
              businessView={room3dBusinessView}
              cameraPreset={room3dCameraPreset}
              themeMode={room3dThemeMode}
              inspectorOpen={room3dInspectorOpen}
              layers={room3dLayers}
              onSelectPlan={(nextId) => {
                setSelectedPlanId(nextId);
                const matched = spatialPlans.find(sp => sp.id === nextId);
                setSelectedLocationId(matched?.location_id || '');
                if (matched?.site_id) setSelectedSiteId(matched.site_id);
                setUnassignedOnlySiteId('');
              }}
              onChangeFilterDraft={setOverviewFilterDraft}
              onApplyFilters={() => { setOverviewFilters({ ...overviewFilterDraft }); setRackPage(1); }}
              onResetFilters={() => {
                const emptyFilters = { floor: '', room: '', row: '', health: '' };
                setOverviewFilterDraft(emptyFilters);
                setOverviewFilters(emptyFilters);
                setRackPage(1);
              }}
              onRetrySpatial={() => setActiveSpatialRetryKey(k => k + 1)}
              onReloadSummaries={reloadSummaries}
              onSelectRack={setSelectedRackId}
              onOpenRack={(rackId) => {
                setSelectedRackId(rackId);
                setRackReturnViewMode('overview');
                setViewMode('3d');
              }}
              onGoTo2DLayout={() => setViewMode('room-layout')}
              onBusinessViewChange={setRoom3dBusinessView}
              onCameraPresetChange={setRoom3dCameraPreset}
              onThemeModeChange={setRoom3dThemeMode}
              onInspectorOpenChange={setRoom3dInspectorOpen}
              onLayersChange={setRoom3dLayers}
            />
          ) : selectedRack && layout ? (
            <>
              <RackSingleViewPanel
                zh={zh}
                viewMode={viewMode === '3d' ? '3d' : '2d'}
                viewSide={viewSide}
                selectedRack={selectedRack}
                siteLabelText={siteLabel(selectedRack)}
                layout={layout}
                rackVM={rackVM}
                selectedDeviceId={selectedDeviceId}
                drawerVisible={drawerVisible}
                rackScale={rackScale}
                collapseEmpty={collapseEmpty}
                showDeviceList={showDeviceList}
                isRackFullscreen={isRackFullscreen}
                rackScrollRef={rackScrollRef}
                onSetViewSide={setViewSide}
                onZoomIn={handleZoomIn}
                onZoomOut={handleZoomOut}
                onResetZoom={handleResetZoom}
                onFitToScreen={handleFitToScreen}
                onScrollToDevices={handleScrollToDevices}
                onToggleCollapseEmpty={() => setCollapseEmpty(v => !v)}
                onToggleDeviceList={() => setShowDeviceList(v => !v)}
                onDownloadRack={handleDownloadRack}
                onOpenInstallDevice={openInstallDevice}
                onOpenInstallDeviceAtU={openInstallDeviceAtU}
                onDeviceMove={handleDeviceMove}
                onDeviceSelect={handleDeviceSelect}
                onFallbackTo2D={() => setViewMode('2d')}
                onToggleFullscreen={handleToggleRackFullscreen}
              />
              {drawerVisible && selectedDeviceId && (
                <RackDeviceDrawer
                  zh={zh}
                  viewMode={viewMode === '3d' ? '3d' : '2d'}
                  layout={layout}
                  rackVM={rackVM}
                  selectedRack={selectedRack}
                  selectedRackId={selectedRackId}
                  selectedDeviceId={selectedDeviceId}
                  racks={racks}
                  drawerAssetDetail={drawerAssetDetail}
                  drawerAssetLoading={drawerAssetLoading}
                  drawerStackMembers={drawerStackMembers}
                  drawerStackMembersLoading={drawerStackMembersLoading}
                  showRelocatePanel={showRelocatePanel}
                  relocateForm={relocateForm}
                  relocateSaving={relocateSaving}
                  relocateError={relocateError}
                  onClose={handleDrawerClose}
                  onSetViewMode={(m) => setViewMode(m)}
                  onDeviceMove={handleDeviceMove}
                  onJumpToPlacement={jumpToRackPlacement}
                  onToggleRelocatePanel={(dev) => {
                    setRelocateError('');
                    setRelocateForm({ rack_id: dev.rack_id || selectedRackId || '', start_u: dev.start_u ?? 1, position: dev.position || 'front' });
                    setShowRelocatePanel(prev => !prev);
                  }}
                  onChangeRelocateForm={setRelocateForm}
                  onClearRelocateError={() => setRelocateError('')}
                  onCancelRelocate={() => { setShowRelocatePanel(false); setRelocateError(''); }}
                  onSaveRelocation={(dev) => void handleSaveDeviceRelocation(dev)}
                  onRemoveDevice={(id, name, opts) => void handleRemoveDevice(id, name, opts)}
                />
              )}
            </>
          ) : (
            <div className="flex-1 flex items-center justify-center" style={{ color: 'var(--muted-text)' }}>
              {loading ? <RefreshCw size={20} className="animate-spin" /> : (zh ? '请选择机柜' : 'Select a rack')}
            </div>
          )}
        </div>
        {(viewMode === '2d' || viewMode === '3d') && showDeviceList && (
          <RackDeviceListSidebar zh={zh} layout={layout} rackVM={rackVM} selectedDeviceId={selectedDeviceId} onSelectDevice={handleDeviceSelect} onClose={() => setShowDeviceList(false)} />
        )}
      </div>
      {error && (
        <div role="alert" aria-live="assertive" className="fixed bottom-6 right-6 z-50 flex max-w-[min(40rem,calc(100vw-3rem))] items-start gap-2 rounded-xl bg-red-600 px-4 py-2.5 text-sm text-white shadow-lg">
          <AlertTriangle size={16} />
          <span className="min-w-0 flex-1 whitespace-normal break-words">{error}</span>
          <button type="button" aria-label={zh ? '关闭错误提示' : 'Dismiss error'} onClick={() => setError('')}><X size={14} /></button>
        </div>
      )}
      {rackImportPending && (
        <React.Suspense fallback={null}>
          <RackImportPreviewDialog
            isOpen={Boolean(rackImportPending)}
            rows={rackImportPending.rows}
            language={zh ? 'zh' : 'en'}
            saving={rackImportStage === 'importing'}
            error={rackImportError}
            returnFocusRef={rackImportButtonRef}
            onClose={() => { if (rackImportStage !== 'importing') { setRackImportPending(null); setRackImportError(''); } }}
            onConfirm={() => void confirmRackImport()}
          />
        </React.Suspense>
      )}
      <RackActionModals
        zh={zh}
        language={zh ? 'zh' : 'en'}
        sites={siteOptions}
        locations={locations}
        locationById={locationById}
        rackTypes={rackTypes}
        formatLocationPath={formatLocationHierarchyPath}
        blockedDeleteRack={blockedDeleteRack}
        onCloseBlockedDeleteRack={() => setBlockedDeleteRack(null)}
        confirmDeleteRack={confirmDeleteRack}
        onCloseConfirmDeleteRack={() => setConfirmDeleteRack(null)}
        onConfirmDeleteRack={() => void confirmDeleteRackAction()}
        confirmRemoveDevice={confirmRemoveDevice}
        onCloseConfirmRemoveDevice={() => setConfirmRemoveDevice(null)}
        onConfirmRemoveDevice={() => void confirmRemoveDeviceAction()}
        confirmMoveDevice={confirmMoveDevice}
        onCloseConfirmMoveDevice={() => setConfirmMoveDevice(null)}
        onConfirmMoveDevice={() => void confirmMoveDeviceAction()}
        pendingRelocation={pendingRelocation}
        relocating={relocating}
        relocationError={relocationError}
        onCloseRelocation={() => { if (!relocating) setPendingRelocation(null); }}
        onConfirmRelocation={() => void confirmRelocationAction()}
        confirmDeleteLocation={confirmDeleteLocation}
        deletingLocation={deletingLocation}
        deleteLocationError={deleteLocationError}
        onCloseDeleteLocation={() => { if (!deletingLocation) setConfirmDeleteLocation(null); }}
        onConfirmDeleteLocation={() => void confirmDeleteLocationAction()}
        showRoomModal={showRoomModal}
        editingLocation={editingLocation}
        editingDisallowedParentIds={editingDisallowedParentIds}
        roomForm={roomForm as RoomFormState}
        roomFormError={roomFormError}
        roomSaving={roomSaving}
        onChangeRoomForm={(next) => setRoomForm(next as any)}
        onClearRoomError={() => setRoomFormError('')}
        onCloseRoomModal={() => { setShowRoomModal(false); setEditingLocation(null); }}
        onSaveRoom={() => void saveRoomOrLocation()}
        showRackModal={showRackModal}
        editingRack={editingRack}
        rackForm={rackForm as RackFormState}
        rackFormError={rackFormError}
        onChangeRackForm={(next) => setRackForm(next)}
        onApplyRackType={applyRackTypeToForm}
        onCloseRackModal={() => setShowRackModal(false)}
        onSaveRack={() => void saveRack()}
      />
      {showDeviceModal && (
        <InstallDeviceModal
          open={showDeviceModal}
          zh={zh}
          language={zh ? 'zh' : 'en'}
          layout={layout}
          assets={assets}
          availableAssets={availableAssets}
          assetsLoading={assetsLoading}
          assetTotal={assetTotal}
          assetPage={assetPage}
          assetSearch={assetSearch}
          canLoadMore={installAssetsCanLoadMore}
          selectedAsset={selectedAsset}
          deviceTypes={deviceTypes}
          deviceForm={deviceForm}
          formError={formError}
          assetStackMembers={assetStackMembers}
          assetStackMembersLoading={assetStackMembersLoading}
          assetStackMembersError={assetStackMembersError}
          showAddMemberForm={showAddMemberForm}
          addMemberSaving={addMemberSaving}
          addMemberError={addMemberError}
          newMemberForm={newMemberForm}
          onClose={closeInstallModal}
          onSave={() => void saveDevice()}
          onReselect={handleReselect}
          onAssetSearchChange={setAssetSearch}
          onLoadMore={() => void fetchInstallAssets(assetSearch, assetPage + 1, true)}
          onSelectAsset={handleAssetSelect}
          onSelectStackMember={(member) => handleSelectStackMember(member)}
          onJumpToPlacement={jumpToRackPlacement}
          onToggleAddMemberForm={() => { setAddMemberError(''); setShowAddMemberForm(p => !p); }}
          onChangeNewMemberForm={(updater) => setNewMemberForm(prev => ({ ...prev, ...updater(prev) }))}
          onCancelAddMember={() => { setShowAddMemberForm(false); setAddMemberError(''); }}
          onCreateStackMember={() => void handleCreateStackMember()}
          onChangeDeviceForm={setDeviceForm}
          defaultPositionForMountKind={defaultPositionForMountKind}
          resolveStartUForInstall={resolveStartUForInstall}
        />
      )}
      {showQuickRoomModal && (
        <React.Suspense fallback={null}>
          <QuickRoomCreateModal
            open={showQuickRoomModal}
            zh={zh}
            sites={sites}
            locations={locations}
            defaultSiteId={selectedSiteId}
            onClose={() => setShowQuickRoomModal(false)}
            onCreated={async (res) => {
              setTreeSearch('');
              setExpandedTreeKeys((prev) => {
                const next = new Set(prev);
                if (res?.site?.id) next.add(`site:${res.site.id}`);
                if (res?.building?.id) next.add(`loc:${res.building.id}`);
                if (res?.floor?.id) next.add(`loc:${res.floor.id}`);
                if (res?.room?.id) next.add(`loc:${res.room.id}`);
                return next;
              });
              await Promise.all([loadSites(), loadSpatialCatalog(), reloadSummaries(), loadStats()]);
              if (res?.site?.id) setSelectedSiteId(res.site.id);
              setUnassignedOnlySiteId('');
              if (res?.room?.id) setSelectedLocationId(res.room.id);
              if (res?.plan?.id) setSelectedPlanId(res.plan.id);
              setViewMode('room-layout');
              if (res?.room?.id) syncDcimRoomUrl('room-layout', res.room.id);
            }}
          />
        </React.Suspense>
      )}
      </div>
    </div>
  );
};

export default RackManagementTab;

