import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import {
  Columns3,
  Box,
  LayoutGrid,
  Server,
  Layers,
  Eye,
  Zap,
  Plus,
  RefreshCw,
  Search,
  X,
  Pencil,
  Trash2,
  Download,
  PanelRightOpen,
  PanelRightClose,
  PanelLeftOpen,
  PanelLeftClose,
  FolderOpen,
  ChevronsUpDown,
  AlertTriangle,
  Maximize2,
  FileText,
  Upload,
  ZoomIn,
  ZoomOut,
  Crosshair,
  Building2,
  Map as MapIcon,
  ChevronDown,
  ChevronRight,
} from 'lucide-react';
import { apiRequest } from '../../api/http';
import { AssetReadonlyDetailInner, normalizeAssetApiRow } from '../../components/AssetReadonlyDetail';
import PageHero from '../../components/PageHero';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { Rack, RackType, DeviceType, RackDevice, RackLayout, RackStats, Props } from './types';
import { ROLE_COLORS, U_PX, RACK_W, LABEL_W, API, INSTALL_ASSET_PAGE_SIZE, STATUS_LABEL } from './constants';
import { deviceRoleLabel } from '../../domain/deviceLabels';
import {
  getNormalizedRoleColor,
  authHeaders,
  fetchJson,
  postJson,
  putJson,
  patchJson,
  deleteJson,
  matchDeviceTypeId,
  pickStartUForAsset,
  hasConflict,
  findFirstFreeStartU
} from './helpers';
import { normalizeRackToVM, HealthMap, HealthInfo } from './adapters/rackViewModel';
import { getRackSiteLabel } from './siteLabel';
const Rack3DContainer = React.lazy(() => import('./Rack3D').then(m => ({ default: m.Rack3DContainer })));
const RackFleetOverview = React.lazy(() => import('./Rack3D/RackFleetOverview').then(m => ({ default: m.RackFleetOverview })));
import { DevicePortMatrix } from './components/DevicePortMatrix';
import { RackReadonlyInspector } from './components/RackReadonlyInspector';
import RackElevation from './components/RackElevation';
import { SpatialRoom2DEditor } from './components/SpatialRoom2DEditor';
import { RoomRackOverview } from './components/RoomRackOverview';
import { useRackReadModel } from './hooks/useRackReadModel';
import type { PlanKind, SpatialPlan, SpatialPlanLayout } from './spatialCoordinates';
import {
  buildUnifiedInfraTree,
  getDescendantIds,
  locationTypeLabel,
  resolveNewRackScope,
  validateImportRackTypes,
} from './spatialTree';

import DeviceIcon from './components/DeviceIcon';
import PowerLed from './components/PowerLed';

interface Asset {
  id: string;
  asset_tag: string;
  serial_number: string;
  vendor: string;
  model: string;
  hostname: string;
  status: string;
  u_height?: number;
  planned_start_u?: number | null;
  rack_unit?: string;
  rack_id?: string | null;
  rack_position?: string | null;
  rack_mount_kind?: string | null;
  rack_height_u?: number | null;
  rack_placement_status?: string | null;
  rack_location_note?: string | null;
}

interface SiteOption {
  id: string;
  site_code: string;
  site_name: string;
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

export const RackManagementTab: React.FC<Props> = ({ language }) => {
  const zh = language === 'zh';

  const [rackTypes, setRackTypes] = useState<RackType[]>([]);
  const [sites, setSites] = useState<SiteOption[]>([]);
  const [deviceTypes, setDeviceTypes] = useState<DeviceType[]>([]);
  const [stats, setStats] = useState<RackStats | null>(null);
  const [selectedRackId, setSelectedRackId] = useState('');
  const [viewSide, setViewSide] = useState<'front' | 'rear' | 'both'>('front');
  const [viewMode, setViewMode] = useState<'room-overview' | 'room-layout' | '2d' | '3d' | 'overview'>('room-overview');
  const [locations, setLocations] = useState<SpatialLocationOption[]>([]);
  const [selectedLocationId, setSelectedLocationId] = useState('');
  const [spatialPlans, setSpatialPlans] = useState<SpatialPlan[]>([]);
  const [selectedPlanId, setSelectedPlanId] = useState('');
  const [activeSpatialLayout, setActiveSpatialLayout] = useState<SpatialPlanLayout | null>(null);
  const [activeSpatialLoading, setActiveSpatialLoading] = useState(false);
  const [activeSpatialError, setActiveSpatialError] = useState('');
  const [activeSpatialRetryKey, setActiveSpatialRetryKey] = useState(0);
  const [showRoomModal, setShowRoomModal] = useState(false);
  const [roomForm, setRoomForm] = useState({
    site_id: '',
    parent_id: '',
    location_type: 'server_room',
    plan_kind: 'room' as PlanKind,
    name: '',
    width_m: 16,
    depth_m: 12,
  });
  const [roomFormError, setRoomFormError] = useState('');
  const [roomSaving, setRoomSaving] = useState(false);
  const [editingLocation, setEditingLocation] = useState<SpatialLocationOption | null>(null);
  const [confirmDeleteLocation, setConfirmDeleteLocation] = useState<SpatialLocationOption | null>(null);
  const [deleteLocationError, setDeleteLocationError] = useState('');
  const [deletingLocation, setDeletingLocation] = useState(false);
  const [healthMap, setHealthMap] = useState<HealthMap>({});
  const [error, setError] = useState('');

  const [selectedSiteId, setSelectedSiteId] = useState('');
  const [unassignedOnlySiteId, setUnassignedOnlySiteId] = useState('');
  const [overviewKeyword, setOverviewKeyword] = useState('');
  const [treeSearch, setTreeSearch] = useState('');
  const [treeCollapsed, setTreeCollapsed] = useState(false);
  const [collapsedTreeKeys, setCollapsedTreeKeys] = useState<Set<string>>(() => new Set());
  const [rackPage, setRackPage] = useState(1);
  const [overviewFilterDraft, setOverviewFilterDraft] = useState({ floor: '', room: '', row: '', health: '' });
  const [overviewFilters, setOverviewFilters] = useState({ floor: '', room: '', row: '', health: '' });
  const [rackPageSize, setRackPageSize] = useState(200);

  const handleOverviewKeywordChange = useCallback((nextKeyword: string) => {
    setOverviewKeyword(prev => {
      if (prev === nextKeyword) return prev;
      setRackPage(1);
      return nextKeyword;
    });
  }, []);

  const {
    racks,
    total: rackTotal,
    summaryLoading,
    summaryError,
    reloadSummaries,
    layout,
    layoutLoading,
    layoutError,
    loadLayout,
    invalidateLayout,
  } = useRackReadModel({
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
  const [showDeviceList, setShowDeviceList] = useState(true);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string | null>(null);
  const [drawerVisible, setDrawerVisible] = useState(false);
  const [drawerAssetDetail, setDrawerAssetDetail] = useState<ReturnType<typeof normalizeAssetApiRow> | null>(null);
  const [drawerAssetLoading, setDrawerAssetLoading] = useState(false);
  const rackScrollRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const rackWorkspaceRef = useRef<HTMLDivElement>(null);
  const installAssetsAbortRef = useRef<AbortController | null>(null);
  const installAssetsRequestSeqRef = useRef(0);
  const healthCacheRef = useRef<Map<string, { data: HealthMap; expiresAt: number }>>(new Map());
  const healthAbortRef = useRef<AbortController | null>(null);
  const healthRequestSeqRef = useRef(0);
  const deviceTypesLoadedRef = useRef(false);
  const rackTypesLoadedRef = useRef(false);
  const [isRackFullscreen, setIsRackFullscreen] = useState(false);

  const [confirmDeleteRack, setConfirmDeleteRack] = useState<{ rackId: string; rackName: string } | null>(null);
  const [blockedDeleteRack, setBlockedDeleteRack] = useState<{ rackName: string; deviceCount: number } | null>(null);
  const [confirmRemoveDevice, setConfirmRemoveDevice] = useState<{ deviceId: string; deviceName: string } | null>(null);
  const [confirmMoveDevice, setConfirmMoveDevice] = useState<{ deviceId: string; deviceName: string; oldU: number; newU: number; uHeight: number } | null>(null);

  const [showRackModal, setShowRackModal] = useState(false);
  const [editingRack, setEditingRack] = useState<Rack | null>(null);
  const [showDeviceModal, setShowDeviceModal] = useState(false);

  const [rackForm, setRackForm] = useState({
    name: '',
    site_id: '',
    location_id: '',
    mount_form: 'floor_standing',
    ip_rating: '',
    floor: '',
    room: '',
    row: '',
    rack_type_id: '',
    total_u: 42,
    width_mm: 600,
    depth_mm: 1000,
    max_weight_kg: 0,
    description: '',
    power_capacity_watts: 0,
    allow_front_rear_mount: true,
    placement_strategy: 'bottom_first'
  });
  const [deviceForm, setDeviceForm] = useState({
    name: '',
    device_type_id: '',
    start_u: 1,
    mount_kind: 'u_mount' as string,
    position: 'front' as string,
    location_note: '',
    status: 'active',
    serial_number: '',
    asset_id: '',
  });
  const [formError, setFormError] = useState('');

  // Asset selection for device installation
  const [assets, setAssets] = useState<Asset[]>([]);
  const [assetsLoading, setAssetsLoading] = useState(false);
  const [assetTotal, setAssetTotal] = useState(0);
  const [assetPage, setAssetPage] = useState(1);
  const [assetSearch, setAssetSearch] = useState('');
  const [selectedAsset, setSelectedAsset] = useState<Asset | null>(null);

  // Fast local hint for the selected rack. Cross-rack duplicate installation
  // is enforced transactionally by the backend and no longer requires loading
  // every rack layout into the browser.
  const installedAssetSet = useMemo(() => {
    const ids = new Set<string>();
    const snSet = new Set<string>();
    const nameSet = new Set<string>();

    if (layout) {
      layout.devices.forEach(d => {
        if (d.asset_id) ids.add(d.asset_id);
        if (d.serial_number) snSet.add(d.serial_number.trim().toLowerCase());
        if (d.name) nameSet.add(d.name.trim().toLowerCase());
      });
    }

    return { ids, snSet, nameSet };
  }, [layout]);

  // Filter available assets
  const availableAssets = useMemo(() => {
    return assets.filter(a => {
      if (a.id && installedAssetSet.ids.has(a.id)) return false;
      const snNorm = (a.serial_number || '').trim().toLowerCase();
      if (snNorm && snNorm !== '—' && installedAssetSet.snSet.has(snNorm)) return false;
      const nameNorm = (a.hostname || a.asset_tag || '').trim().toLowerCase();
      if (nameNorm && installedAssetSet.nameSet.has(nameNorm)) return false;
      return true;
    });
  }, [assets, installedAssetSet]);

  const siteById = useMemo(() => new Map(sites.map(site => [site.id, site])), [sites]);
  const siteLabel = useCallback((rack?: Pick<Rack, 'site_id' | 'site_code' | 'site_name' | 'datacenter'>) => {
    return getRackSiteLabel(rack, siteById);
  }, [siteById]);
  const siteOptions = useMemo(
    () => sites.slice().sort((a, b) => (a.site_name || a.site_code).localeCompare(b.site_name || b.site_code)),
    [sites],
  );
  const siteNameById = useMemo(
    () => new Map(sites.map(site => [site.id, site.site_name || site.site_code])),
    [sites],
  );
  const planByLocationId = useMemo(
    () => new Map(spatialPlans.filter(sp => sp.location_id).map(sp => [sp.location_id, sp])),
    [spatialPlans],
  );
  const selectRoomLocation = useCallback((locId: string) => {
    setSelectedLocationId(locId);
    if (!locId) {
      setSelectedPlanId('');
      return;
    }
    const matchedPlan = spatialPlans.find(sp => sp.location_id === locId);
    setSelectedPlanId(matchedPlan?.id || '');
  }, [spatialPlans]);

  const locationById = useMemo(
    () => new Map(locations.map(loc => [loc.id, loc])),
    [locations],
  );
  const unifiedTreeRows = useMemo(
    () => buildUnifiedInfraTree(siteOptions, locations, racks, collapsedTreeKeys, treeSearch),
    [siteOptions, locations, racks, collapsedTreeKeys, treeSearch],
  );
  const selectedLocationDescendantIds = useMemo(
    () => (selectedLocationId ? getDescendantIds(locations, selectedLocationId) : null),
    [locations, selectedLocationId],
  );
  const editingDisallowedParentIds = useMemo(
    () => (editingLocation ? getDescendantIds(locations, editingLocation.id) : new Set<string>()),
    [locations, editingLocation],
  );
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
    setCollapsedTreeKeys(prev => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);
  const workspaceFilteredRacks = useMemo(() => {
    if (unassignedOnlySiteId) {
      return racks.filter(
        r => (r.site_id || r.datacenter || 'default') === unassignedOnlySiteId && (!r.location_id || !locationById.has(r.location_id)),
      );
    }
    if (selectedLocationDescendantIds && selectedLocationDescendantIds.size > 0) {
      return racks.filter(r => r.location_id && selectedLocationDescendantIds.has(r.location_id));
    }
    if (selectedSiteId) {
      return racks.filter(r => (r.site_id || r.datacenter || 'default') === selectedSiteId);
    }
    return racks;
  }, [locationById, racks, selectedLocationDescendantIds, selectedSiteId, unassignedOnlySiteId]);

  const rackTypeById = useMemo(() => {
    const map = new Map<string, RackType>();
    rackTypes.forEach(rt => map.set(rt.id, rt));
    return map;
  }, [rackTypes]);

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
    if (!rackId) {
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
      const resp = await fetch(`${API}/device-health/overview?${params.toString()}`, {
        headers: authHeaders(),
        signal: controller.signal,
      });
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
  }, []);

  const rackVM = useMemo(() => {
    if (!layout) return null;
    return normalizeRackToVM(layout, healthMap, siteLabel);
  }, [layout, healthMap, siteLabel]);


  const fetchInstallAssets = useCallback(async (q: string, page: number, append: boolean) => {
    const requestSeq = ++installAssetsRequestSeqRef.current;
    installAssetsAbortRef.current?.abort();
    const controller = new AbortController();
    installAssetsAbortRef.current = controller;
    try {
      setAssetsLoading(true);
      const params = new URLSearchParams({
        page_size: String(INSTALL_ASSET_PAGE_SIZE),
        page: String(page),
      });
      const t = q.trim();
      if (t) params.set('q', t);
      const res = await fetch(`${API}/assets?${params.toString()}`, {
        headers: authHeaders(),
        signal: controller.signal,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json = await res.json();
      if (controller.signal.aborted || requestSeq !== installAssetsRequestSeqRef.current) return;
      const items = json.items || [];
      const total = typeof json.total === 'number' ? json.total : items.length;
      if (append) {
        setAssets(prev => [...prev, ...items]);
      } else {
        setAssets(items);
      }
      setAssetTotal(total);
      setAssetPage(page);
    } catch (e: any) {
      if (controller.signal.aborted || requestSeq !== installAssetsRequestSeqRef.current || e?.name === 'AbortError') return;
      console.error('Failed to load assets:', e.message);
      if (!append) {
        setAssets([]);
        setAssetTotal(0);
      }
    } finally {
      if (!controller.signal.aborted && requestSeq === installAssetsRequestSeqRef.current) {
        setAssetsLoading(false);
      }
    }
  }, []);

  useEffect(() => () => {
    installAssetsRequestSeqRef.current += 1;
    installAssetsAbortRef.current?.abort();
    healthRequestSeqRef.current += 1;
    healthAbortRef.current?.abort();
  }, []);

  // Only fetch core stats & sites on initial mount; lazy-load deviceTypes / rackTypes on demand.
  useEffect(() => { loadStats(); loadSites(); void loadSpatialCatalog(); }, [loadStats, loadSites, loadSpatialCatalog]);
  // Reset page to 1 when tree selection scope changes
  useEffect(() => {
    setRackPage(1);
  }, [selectedSiteId, selectedLocationId, unassignedOnlySiteId]);

  useEffect(() => {
    if (!selectedPlanId) {
      setActiveSpatialLayout(null);
      setActiveSpatialLoading(false);
      setActiveSpatialError('');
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
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [selectedPlanId, activeSpatialRetryKey, zh]);
  useEffect(() => {
    if (showDeviceModal && !deviceTypesLoadedRef.current) {
      void loadDeviceTypes();
    }
  }, [showDeviceModal, loadDeviceTypes]);
  useEffect(() => {
    if ((showRackModal || racks.some(r => Boolean(r.rack_type_id))) && !rackTypesLoadedRef.current) {
      void loadRackTypes().catch(() => {});
    }
  }, [showRackModal, racks, loadRackTypes]);
  useEffect(() => {
    if (viewMode === 'overview' && rackTotal > 50 && rackPageSize < 500) {
      setRackPageSize(500);
    }
  }, [viewMode, rackTotal, rackPageSize]);
  useEffect(() => {
    if ((viewMode === '2d' || viewMode === '3d') && selectedRackId) {
      void loadLayout(selectedRackId);
      void loadHealthOverview(selectedRackId);
    }
  }, [selectedRackId, loadHealthOverview, loadLayout, viewMode]);

  useEffect(() => {
    const nextError = summaryError || layoutError;
    if (nextError) setError(nextError);
  }, [summaryError, layoutError]);

  useEffect(() => {
    if (summaryLoading) return;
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
  }, [loadLayout, racks, selectedRackId, summaryLoading]);

  useEffect(() => {
    setSelectedDeviceId(null);
    setDrawerVisible(false);
    setDrawerAssetDetail(null);
  }, [selectedRackId]);

  useEffect(() => {
    if (!showDeviceModal) return;
    const delay = assetSearch.trim().length === 0 ? 0 : 280;
    const id = window.setTimeout(() => { fetchInstallAssets(assetSearch, 1, false); }, delay);
    return () => clearTimeout(id);
  }, [showDeviceModal, assetSearch, fetchInstallAssets]);

  const installAssetsCanLoadMore = assetTotal > 0 && assets.length < assetTotal;

  const refresh = () => {
    invalidateLayout();
    healthCacheRef.current.clear();
    reloadSummaries();
    if (selectedRackId) void loadLayout(selectedRackId, true);
    if (rackTypesLoadedRef.current) void loadRackTypes();
    void loadStats();
    if (selectedRackId) void loadHealthOverview(selectedRackId, true);
  };

  const applyRackTypeToForm = (rackTypeId: string) => {
    const rt = rackTypeById.get(rackTypeId);
    setRackForm(prev => ({
      ...prev,
      rack_type_id: rackTypeId,
      ...(rt ? {
        total_u: rt.total_u || prev.total_u,
        width_mm: rt.width_mm || prev.width_mm,
        depth_mm: rt.depth_mm || prev.depth_mm,
        max_weight_kg: rt.max_weight_kg || prev.max_weight_kg,
        power_capacity_watts: rt.power_capacity_watts || prev.power_capacity_watts,
        allow_front_rear_mount: rt.allow_front_rear_mount === false || rt.allow_front_rear_mount === 0 ? false : true,
      } : {})
    }));
  };

  const handleDeviceSelect = (deviceId: string) => {
    setSelectedDeviceId(deviceId);
    setDrawerVisible(true);
  };

  const handleDrawerClose = () => {
    setDrawerVisible(false);
    setSelectedDeviceId(null);
    setDrawerAssetDetail(null);
    setDrawerAssetLoading(false);
  };

  useEffect(() => {
    const handleFullscreenChange = () => {
      setIsRackFullscreen(document.fullscreenElement === rackWorkspaceRef.current);
    };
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
    if (!drawerVisible || !selectedDeviceId || !layout) {
      setDrawerAssetDetail(null);
      setDrawerAssetLoading(false);
      return;
    }
    const device = layout.devices.find(d => d.id === selectedDeviceId);
    if (!device?.asset_id) {
      setDrawerAssetDetail(null);
      setDrawerAssetLoading(false);
      return;
    }
    let cancelled = false;
    setDrawerAssetLoading(true);
    (async () => {
      try {
        const res = await fetch(`${API}/assets/${device.asset_id}`, { headers: authHeaders() });
        if (!res.ok) throw new Error('asset fetch failed');
        const row = await res.json();
        const normalized = normalizeAssetApiRow(row as Record<string, unknown>);
        if (!normalized.site_name) {
          const matchedSite = normalized.site_id
            ? sites.find(item => item.id === normalized.site_id || item.site_code === normalized.site_id)
            : undefined;
          if (matchedSite) {
            normalized.site_name = matchedSite.site_name || matchedSite.site_code;
            if (!normalized.site_code && matchedSite.site_code) normalized.site_code = matchedSite.site_code;
          } else if (selectedRack) {
            const fallbackLabel = siteLabel(selectedRack);
            if (fallbackLabel) normalized.site_name = fallbackLabel;
          }
        }
        if (!cancelled) setDrawerAssetDetail(normalized);
      } catch {
        if (!cancelled) setDrawerAssetDetail(null);
      } finally {
        if (!cancelled) setDrawerAssetLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [drawerVisible, selectedDeviceId, layout]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && drawerVisible) {
        handleDrawerClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [drawerVisible]);

  const COL_MAP: Record<string, string> = {
    '机柜名称*': 'name',
    '站点': 'site_id',
    '数据中心': 'site_id',
    '楼层': 'floor',
    '机房': 'room',
    '列': 'row',
    '总U位': 'total_u',
    '最大功率(W)': 'power_capacity_watts',
    '最大功率': 'power_capacity_watts',
    '散热区域': 'cooling_zone',
    '备注': 'remarks',
    'Name*': 'name',
    'Name': 'name',
    '机柜名称': 'name',
    '机柜类型': 'rack_type_name',
    '宽度(mm)': 'width_mm',
    '深度(mm)': 'depth_mm',
    '最大承重(kg)': 'max_weight_kg',
    '允许正反面': 'allow_front_rear_mount',
    'Rack Type': 'rack_type_name',
    'Rack Type Name': 'rack_type_name',
    'rack_type': 'rack_type_name',
    'rack_type_name': 'rack_type_name',
    'Site': 'site_id',
    'Datacenter': 'site_id',
    'Floor': 'floor',
    'Room': 'room',
    'Row': 'row',
    'Total U': 'total_u',
    'Width(mm)': 'width_mm',
    'Width MM': 'width_mm',
    'Depth(mm)': 'depth_mm',
    'Depth MM': 'depth_mm',
    'Max Weight(kg)': 'max_weight_kg',
    'Max Weight KG': 'max_weight_kg',
    'Max Power(W)': 'power_capacity_watts',
    'Max Power': 'power_capacity_watts',
    'Allow Front/Rear': 'allow_front_rear_mount',
    'Cooling Zone': 'cooling_zone',
    'Notes': 'remarks',
    'Description': 'remarks',
    'Remarks': 'remarks'
  };

  const handleDownloadTemplate = async () => {
    const XLSX = await import('xlsx');
    const wb = XLSX.utils.book_new();
    const headers = zh
      ? ['机柜名称*', '站点', '机房', '列', '总U位', '最大功率(W)', '散热区域', '备注']
      : ['Name*', 'Site', 'Floor', 'Room', 'Row', 'Total U', 'Max Power(W)', 'Cooling Zone', 'Notes'];
    const example = zh
      ? ['A-01', '北京第一数据中心', '302机房', 'A列', 42, 6000, '冷通道A区', '测试机柜']
      : ['A-01', 'Beijing DC 1', '3F', 'Room 302', 'Row A', 42, 6000, 'Zone A', 'Test rack'];
    void headers;
    void example;
    const templateHeaders = zh
      ? ['机柜名称*', '机柜类型', '站点', '机房', '列', '总U位', '宽度(mm)', '深度(mm)', '最大承重(kg)', '最大功率(W)', '允许正反面', '散热区域', '备注']
      : ['Name*', 'Rack Type', 'Site', 'Floor', 'Room', 'Row', 'Total U', 'Width(mm)', 'Depth(mm)', 'Max Weight(kg)', 'Max Power(W)', 'Allow Front/Rear', 'Cooling Zone', 'Notes'];
    const templateExample = zh
      ? ['A-01', '48U Network Cabinet', '北京第一数据中心', '302机房', 'A列', 48, 600, 1000, 1200, 12000, '是', '冷通道A区', '核心网络机柜']
      : ['A-01', '48U Network Cabinet', 'Beijing DC 1', '3F', 'Room 302', 'Row A', 48, 600, 1000, 1200, 'yes', 'Zone A', 'Core network rack'];

    const ws = XLSX.utils.aoa_to_sheet([templateHeaders, templateExample]);
    ws['!cols'] = templateHeaders.map(() => ({ wch: 15 }));
    XLSX.utils.book_append_sheet(wb, ws, zh ? '机柜模板' : 'Rack Template');
    XLSX.writeFile(wb, zh ? '机柜导入模板.xlsx' : 'rack_import_template.xlsx');
  };

  const handleImport = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = async (ev) => {
      try {
        const XLSX = await import('xlsx');
        const data = new Uint8Array(ev.target?.result as ArrayBuffer);
        const wb = XLSX.read(data, { type: 'array' });
        const mapped: any[] = [];
        const wsname = wb.SheetNames[0];
        const ws = wb.Sheets[wsname];
        const raw = XLSX.utils.sheet_to_json<Record<string, any>>(ws, { defval: '' });

        const parsedRows: Array<{ excelRow: number; obj: any }> = [];
        for (let idx = 0; idx < raw.length; idx += 1) {
          const row = raw[idx];
          const obj: any = {};
          for (const [col, val] of Object.entries(row)) {
            const key = COL_MAP[col.trim()];
            if (key) {
              let mappedVal: any = String(val).trim();
              if (key === 'total_u') {
                mappedVal = parseInt(mappedVal) || 42;
              } else if (key === 'power_capacity_watts' || key === 'width_mm' || key === 'depth_mm' || key === 'max_weight_kg') {
                mappedVal = parseInt(mappedVal) || 0;
              } else if (key === 'allow_front_rear_mount') {
                mappedVal = !['false', '0', 'no', '否', '不允许'].includes(String(mappedVal).trim().toLowerCase());
              }
              obj[key] = mappedVal;
            }
          }
          if (obj.name) {
            parsedRows.push({ excelRow: idx + 2, obj });
          }
        }

        if (!parsedRows.length) {
          setError(zh ? '未找到有效的机柜数据' : 'No valid rack data found');
          return;
        }

        // Item 06: Ensure rack type dictionary is loaded and validate every non-empty rack_type_name.
        const hasAnyRackTypeName = parsedRows.some(({ obj }) => Boolean((obj.rack_type_name || '').trim()));
        let effectiveRackTypes = rackTypes;
        if (!rackTypesLoadedRef.current || effectiveRackTypes.length === 0) {
          try {
            effectiveRackTypes = await loadRackTypes();
          } catch (dictErr: any) {
            if (hasAnyRackTypeName) {
              setError(
                zh
                  ? `机柜类型字典加载失败，无法校验模板中的机柜类型：${dictErr?.message || '请求失败'}`
                  : `Failed to load rack type catalog; cannot validate rack types in import: ${dictErr?.message || 'request failed'}`,
              );
              return;
            }
          }
        }

        const validation = validateImportRackTypes(
          parsedRows.map(({ excelRow, obj }) => ({ excelRow, rackTypeName: obj.rack_type_name })),
          effectiveRackTypes,
          zh,
        );
        if (!validation.valid) {
          setError(
            zh
              ? `导入已中止，请修正机柜类型后重试：${validation.errors.join('；')}`
              : `Import aborted due to unknown rack type(s): ${validation.errors.join('; ')}`,
          );
          return;
        }

        for (const { excelRow, obj } of parsedRows) {
          const rackType = validation.matchedByExcelRow.get(excelRow);
          if (rackType) {
            obj.rack_type_id = rackType.id;
            if (!obj.total_u) obj.total_u = rackType.total_u;
            if (!obj.width_mm) obj.width_mm = rackType.width_mm || 600;
            if (!obj.depth_mm) obj.depth_mm = rackType.depth_mm || 1000;
            if (!obj.max_weight_kg) obj.max_weight_kg = rackType.max_weight_kg || 0;
            if (!obj.power_capacity_watts) obj.power_capacity_watts = rackType.power_capacity_watts || 0;
            if (obj.allow_front_rear_mount === undefined) {
              obj.allow_front_rear_mount = rackType.allow_front_rear_mount === false || rackType.allow_front_rear_mount === 0 ? false : true;
            }
          }
          delete obj.rack_type_name;
          if (!obj.total_u) obj.total_u = 42;
          if (!obj.power_capacity_watts) obj.power_capacity_watts = 0;
          if (!obj.width_mm) obj.width_mm = 600;
          if (!obj.depth_mm) obj.depth_mm = 1000;
          mapped.push(obj);
        }

        const r = await fetch(`${API}/racks/batch`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            ...authHeaders()
          },
          body: JSON.stringify(mapped)
        });

        if (r.ok) {
          refresh();
          alert(zh ? `导入完成：成功导入 ${mapped.length} 个机柜` : `Import done: ${mapped.length} racks successfully imported`);
        } else {
          const errData = await r.json();
          setError(zh ? `导入失败: ${errData.detail || ''}` : `Import failed: ${errData.detail || ''}`);
        }
      } catch (err: any) {
        setError(zh ? `文件解析失败: ${err.message}` : `Failed to parse file: ${err.message}`);
      }
    };
    reader.readAsArrayBuffer(file);
    e.target.value = '';
  };

  /* -- Rack CRUD -- */

  const openNewRoomModal = (presetSiteId?: string | React.MouseEvent, presetParentId?: string) => {
    const resolvedSiteId =
      typeof presetSiteId === 'string' && presetSiteId
        ? presetSiteId
        : (selectedSiteId || siteOptions[0]?.id || '');
    const resolvedParentId =
      typeof presetParentId === 'string' && presetParentId
        ? presetParentId
        : (selectedLocationId && (!resolvedSiteId || locationById.get(selectedLocationId)?.site_id === resolvedSiteId)
          ? selectedLocationId
          : '');
    setEditingLocation(null);
    setRoomForm({
      site_id: resolvedSiteId,
      parent_id: resolvedParentId,
      location_type: 'server_room',
      plan_kind: 'room',
      name: '',
      width_m: 16,
      depth_m: 12,
    });
    setRoomFormError('');
    setShowRoomModal(true);
  };

  const openEditRoomModal = (loc: SpatialLocationOption) => {
    setEditingLocation(loc);
    setRoomForm({
      site_id: loc.site_id,
      parent_id: loc.parent_id || '',
      location_type: loc.location_type || 'server_room',
      plan_kind: 'room',
      name: loc.name,
      width_m: 16,
      depth_m: 12,
    });
    setRoomFormError('');
    setShowRoomModal(true);
  };

  const formatLocationDeleteError = (err: any) => {
    const raw = err?.message || String(err || '');
    if (/child locations still exist/i.test(raw)) {
      return zh ? '该节点下仍有下级空间节点，请先移除或删除子节点后再试。' : raw;
    }
    if (/racks are assigned to it/i.test(raw)) {
      return zh ? '该机房内仍有已绑定的机柜，请先通过「移至机房」迁出后再删除。' : raw;
    }
    if (/2d floorplan still has layout items|referenced by floorplan items/i.test(raw)) {
      return zh ? '该机房的 2D 平面图仍包含图元，请先清空平面图布局后再删除。' : raw;
    }
    return raw;
  };

  const confirmDeleteLocationAction = async () => {
    if (!confirmDeleteLocation || deletingLocation) return;
    const targetId = confirmDeleteLocation.id;
    setDeletingLocation(true);
    setDeleteLocationError('');
    try {
      await apiRequest(`${API}/locations/${encodeURIComponent(targetId)}`, { method: 'DELETE' });
      if (selectedLocationId === targetId) {
        selectRoomLocation('');
      }
      setConfirmDeleteLocation(null);
      await Promise.all([loadSpatialCatalog(), reloadSummaries(), loadStats()]);
    } catch (e: any) {
      setDeleteLocationError(formatLocationDeleteError(e));
    } finally {
      setDeletingLocation(false);
    }
  };

  const saveRoomOrLocation = async () => {
    if (roomSaving) return;
    const siteId = editingLocation?.site_id || roomForm.site_id || siteOptions[0]?.id || '';
    const cleanName = roomForm.name.trim();
    if (!siteId || !cleanName) {
      setRoomFormError(zh ? '请选择站点并输入机房/空间名称' : 'Select site and enter room/space name');
      return;
    }
    setRoomSaving(true);
    setRoomFormError('');
    try {
      if (editingLocation) {
        // Item 03: Atomic field update + optional parent move in a single backend transaction.
        const nextParentId = roomForm.parent_id || null;
        const prevParentId = editingLocation.parent_id || null;
        await apiRequest<{ data: SpatialLocationOption }>(
          `${API}/locations/${encodeURIComponent(editingLocation.id)}`,
          {
            method: 'PUT',
            body: JSON.stringify({
              name: cleanName,
              location_type: roomForm.location_type,
              parent_id: nextParentId,
              move_parent: nextParentId !== prevParentId,
              ...(editingLocation.revision != null ? { expected_revision: editingLocation.revision } : {}),
            }),
          },
        );
        setShowRoomModal(false);
        setEditingLocation(null);
        await Promise.all([loadSpatialCatalog(), reloadSummaries(), loadStats()]);
        return;
      }

      // Item 03: Atomic location + initial spatial plan creation in one backend transaction.
      const locResp = await apiRequest<{ data: SpatialLocationOption & { plan?: SpatialPlan } }>(`${API}/locations`, {
        method: 'POST',
        body: JSON.stringify({
          site_id: siteId,
          location_type: roomForm.location_type,
          name: cleanName,
          parent_id: roomForm.parent_id || null,
          initial_plan: {
            plan_kind: roomForm.plan_kind,
            name: cleanName,
            width_m: Number(roomForm.width_m) || 16,
            depth_m: Number(roomForm.depth_m) || 12,
          },
        }),
      });
      const createdLoc = locResp.data;
      await loadSpatialCatalog();
      setSelectedSiteId(siteId);
      setUnassignedOnlySiteId('');
      setSelectedLocationId(createdLoc.id);
      if (createdLoc.plan?.id) {
        setSelectedPlanId(createdLoc.plan.id);
      }
      setShowRoomModal(false);
      setViewMode('room-layout');
    } catch (e: any) {
      setRoomFormError(e?.message || String(e));
    } finally {
      setRoomSaving(false);
    }
  };

  const openNewRackFor = (presetLocationId?: string, presetSiteId?: string) => {
    // Item 07: Resolve default site & location strictly from explicit preset or current tree scope (never stale spatial plan).
    const resolved = resolveNewRackScope({
      presetLocationId: typeof presetLocationId === 'string' ? presetLocationId : undefined,
      presetSiteId: typeof presetSiteId === 'string' ? presetSiteId : undefined,
      selectedSiteId,
      selectedLocationId,
      unassignedOnlySiteId,
      locations,
      fallbackSiteId: siteOptions[0]?.id || '',
    });
    setEditingRack(null);
    setRackForm({
      name: '',
      site_id: resolved.siteId,
      location_id: resolved.locationId,
      mount_form: 'floor_standing',
      ip_rating: '',
      floor: '',
      room: resolved.locationName,
      row: '',
      rack_type_id: '',
      total_u: 42,
      width_mm: 600,
      depth_mm: 1000,
      max_weight_kg: 0,
      description: '',
      power_capacity_watts: 0,
      allow_front_rear_mount: true,
      placement_strategy: 'bottom_first'
    });
    setFormError(''); setShowRackModal(true);
  };

  const openNewRack = () => openNewRackFor();

  const openEditRack = (rack: Rack) => {
    setEditingRack(rack);
    setRackForm({
      name: rack.name,
      site_id: rack.site_id || '',
      location_id: String((rack as any).location_id || ''),
      mount_form: String((rack as any).mount_form || 'floor_standing'),
      ip_rating: String((rack as any).ip_rating || ''),
      floor: rack.floor || '',
      room: rack.room,
      row: rack.row,
      rack_type_id: rack.rack_type_id || '',
      total_u: rack.total_u,
      width_mm: rack.width_mm || 600,
      depth_mm: rack.depth_mm || 1000,
      max_weight_kg: rack.max_weight_kg || 0,
      description: rack.description,
      power_capacity_watts: (rack as any).power_capacity_watts ?? 0,
      allow_front_rear_mount: rack.allow_front_rear_mount === false || rack.allow_front_rear_mount === 0 ? false : true,
      placement_strategy: rack.placement_strategy || 'bottom_first'
    });
    setFormError(''); setShowRackModal(true);
  };

  const saveRack = async () => {
    setFormError('');
    const payload: Record<string, any> = {
      ...rackForm,
      total_u: parseInt(String(rackForm.total_u)) || 42,
      power_capacity_watts: parseInt(String(rackForm.power_capacity_watts)) || 0,
      width_mm: parseInt(String(rackForm.width_mm)) || 600,
      depth_mm: parseInt(String(rackForm.depth_mm)) || 1000,
      max_weight_kg: parseInt(String(rackForm.max_weight_kg)) || 0,
      allow_front_rear_mount: !!rackForm.allow_front_rear_mount,
    };
    if (!payload.location_id && !editingRack) {
      delete payload.location_id;
    }
    try {
      if (editingRack) {
        await putJson(`${API}/racks/${editingRack.id}`, payload);
      } else {
        const created = await postJson<Rack>(`${API}/racks`, payload);
        setSelectedRackId(created.id);
      }
      setShowRackModal(false); refresh();
    } catch (e: any) { setFormError(e.message); }
  };

  const handleDeleteRack = async (rackId: string) => {
    setError('');
    try {
      const lay = await fetchJson<RackLayout>(`${API}/racks/${rackId}/layout`);
      if (lay.devices.length > 0) {
        const rack = racks.find(r => r.id === rackId);
        setBlockedDeleteRack({ rackName: rack?.name || '', deviceCount: lay.devices.length });
        return;
      }
      const rack = racks.find(r => r.id === rackId);
      setConfirmDeleteRack({ rackId, rackName: rack?.name || '' });
    } catch (e: any) {
      setError(e.message);
      return;
    }
  };

  const confirmDeleteRackAction = async () => {
    if (!confirmDeleteRack) return;
    const { rackId } = confirmDeleteRack;
    setConfirmDeleteRack(null);
    setError('');
    try {
      await deleteJson(`${API}/racks/${rackId}`);
      if (selectedRackId === rackId) {
        setSelectedRackId('');
        await loadLayout('');
      }
      invalidateLayout(rackId);
      reloadSummaries();
      loadStats();
    } catch (e: any) {
      setError(e.message);
    }
  };

  /* -- Device Install -- */

  const closeInstallModal = () => {
    setFormError('');
    setShowDeviceModal(false);
  };

  const openInstallDevice = () => {
    setSelectedAsset(null);
    setAssetSearch('');
    setAssetTotal(0);
    setAssetPage(1);
    setDeviceForm({ name: '', device_type_id: '', start_u: 1, mount_kind: 'u_mount', position: 'front', location_note: '', status: 'active', serial_number: '', asset_id: '' });
    setFormError('');
    setShowDeviceModal(true);
  };

  const openInstallDeviceAtU = (uNumber: number) => {
    setSelectedAsset(null);
    setAssetSearch('');
    setAssetTotal(0);
    setAssetPage(1);
    setDeviceForm({
      name: '',
      device_type_id: '',
      start_u: uNumber,
      mount_kind: 'u_mount',
      position: viewSide,
      location_note: '',
      status: 'active',
      serial_number: '',
      asset_id: ''
    });
    setFormError('');
    setShowDeviceModal(true);
  };

  const defaultPositionForMountKind = (mountKind: string): string => {
    switch (mountKind) {
      case 'side_mount': return 'left_side';
      case 'zero_u': return 'rear';
      case 'floor':
      case 'unknown': return 'unknown';
      default: return 'front';
    }
  };

  const devicesForPosition = (position: string): RackDevice[] => {
    if (position === 'full_depth') {
      return layout?.devices.filter(d => ['front', 'rear', 'full_depth'].includes(d.position)) || [];
    }
    return layout?.devices.filter(d => d.position === position || d.position === 'full_depth') || [];
  };

  const resolveStartUForInstall = (deviceTypeId: string, position: string): number => {
    const uH = deviceTypes.find(dt => dt.id === deviceTypeId)?.u_height ?? 0;
    if (uH < 1) return 1;
    if (!layout || !selectedRackId) return 1;
    if (selectedAsset) {
      return pickStartUForAsset(layout, position, uH, selectedAsset);
    }
    const sideDevices = devicesForPosition(position);
    return findFirstFreeStartU(layout.total_u, uH, sideDevices, layout.placement_strategy) ?? 1;
  };

  const handleAssetSelect = (asset: Asset) => {
    setSelectedAsset(asset);
    const matchedId = matchDeviceTypeId(asset, deviceTypes);
    const matchedType = matchedId ? deviceTypes.find(dt => dt.id === matchedId) : undefined;
    const mount_kind = asset.rack_mount_kind || matchedType?.default_mount_kind || 'u_mount';
    const position = asset.rack_position || defaultPositionForMountKind(mount_kind);
    const uH = matchedType
      ? (matchedType.u_height ?? 0)
      : (asset.u_height != null && asset.u_height > 0 ? asset.u_height : 0);
    const startU =
      mount_kind === 'u_mount'
        ? (asset.planned_start_u ?? (layout && selectedRackId ? pickStartUForAsset(layout, position, uH, asset) : 1))
        : 1;
    setDeviceForm({
      name: asset.hostname || asset.asset_tag || '',
      device_type_id: matchedId,
      start_u: startU,
      mount_kind,
      position,
      location_note: asset.rack_location_note || '',
      status: asset.status === 'in_storage' ? 'offline' : asset.status === 'active' ? 'active' : 'planned',
      serial_number: asset.serial_number || '',
      asset_id: asset.id || '',
    });
  };

  const saveDevice = async () => {
    setFormError('');
    if (!deviceForm.name.trim()) {
      setFormError(zh ? '设备名称不能为空' : 'Device name is required');
      return;
    }
    if (!deviceForm.device_type_id) {
      setFormError(zh ? '请选择设备型号' : 'Please select a device type');
      return;
    }
    if (!selectedRackId) {
      setFormError(zh ? '请先选择机柜' : 'Please select a rack first');
      return;
    }
    const dt = deviceTypes.find(x => x.id === deviceForm.device_type_id);
    const uH = dt?.u_height ?? 0;
    const isUMount = deviceForm.mount_kind === 'u_mount';
    if (isUMount && uH < 1) {
      setFormError(zh ? '该设备类型未提供有效 U 高度，不能按标准 U 位安装；请先补齐型号尺寸或选择非标准安装方式。' : 'This device type has no valid U height. Add the verified height or choose a non-U mount kind.');
      return;
    }
    if (isUMount && layout) {
      const sideDevices = devicesForPosition(deviceForm.position);
      if (hasConflict(deviceForm.start_u, uH, layout.total_u, sideDevices)) {
        const sugg = findFirstFreeStartU(layout.total_u, uH, sideDevices, layout.placement_strategy);
        setFormError(
          zh
            ? `当前${deviceForm.position === 'front' ? '前' : '后'}面板 U${deviceForm.start_u} 已被占用或与现有设备重叠。${sugg != null ? `可尝试起始 U${sugg}。` : '无足够连续空位。'}`
            : `${deviceForm.position} side: U${deviceForm.start_u} overlaps existing gear.${sugg != null ? ` Try start U${sugg}.` : ' No contiguous space.'}`,
        );
        return;
      }
    }
    if (deviceForm.mount_kind === 'side_mount' && !['left_side', 'right_side'].includes(deviceForm.position)) {
      setFormError(zh ? '侧挂设备必须选择左侧或右侧' : 'Side-mounted equipment must use the left or right side');
      return;
    }
    if (isUMount && !['front', 'rear', 'full_depth'].includes(deviceForm.position)) {
      setFormError(zh ? '标准 U 位设备必须选择前面板、后面板或全深度' : 'Standard U equipment must use front, rear, or full-depth position');
      return;
    }
    if (deviceForm.mount_kind === 'zero_u' && !['rear', 'left_side', 'right_side', 'unknown'].includes(deviceForm.position)) {
      setFormError(zh ? '0U 设备只能放在后部、左右侧或待确认位置' : '0U equipment must use rear, left/right side, or unknown position');
      return;
    }
    if (deviceForm.mount_kind === 'floor' && !deviceForm.location_note.trim()) {
      setFormError(zh ? '落地设备必须填写位置说明' : 'Floor-standing equipment requires a location note');
      return;
    }
    try {
      await postJson(`${API}/racks/${encodeURIComponent(selectedRackId)}/placements`, {
        name: deviceForm.name,
        rack_id: selectedRackId,
        device_type_id: deviceForm.device_type_id,
        start_u: isUMount ? deviceForm.start_u : null,
        mount_kind: deviceForm.mount_kind,
        height_u: isUMount ? uH : null,
        position: deviceForm.position,
        placement_status: isUMount ? 'confirmed' : 'estimated',
        placement_source: 'manual',
        location_note: deviceForm.location_note || '',
        status: deviceForm.status,
        serial_number: deviceForm.serial_number || '',
        asset_id: deviceForm.asset_id || '',
      });
      closeInstallModal();
      invalidateLayout(selectedRackId);
      await loadLayout(selectedRackId, true);
      reloadSummaries();
      loadStats();
    } catch (e: any) { setFormError(e.message); }
  };

  const handleRemoveDevice = async (deviceId: string, deviceName: string) => {
    setConfirmRemoveDevice({ deviceId, deviceName });
  };

  const confirmRemoveDeviceAction = async () => {
    if (!confirmRemoveDevice) return;
    const { deviceId } = confirmRemoveDevice;
    setConfirmRemoveDevice(null);
    setError('');
    try {
      await deleteJson(`${API}/rack-placements/${deviceId}`);
      if (selectedDeviceId === deviceId) {
        setSelectedDeviceId(null);
        setDrawerVisible(false);
        setDrawerAssetDetail(null);
        setDrawerAssetLoading(false);
      }
      invalidateLayout(selectedRackId);
      await loadLayout(selectedRackId, true);
      reloadSummaries();
      loadStats();
    } catch (e: any) {
      setError(e.message);
    }
  };

  /* -- Drag-to-move -- */

  const handleDeviceMove = useCallback(async (deviceId: string, newStartU: number) => {
    // Find the device info from layout to show in confirmation
    const dev = layout?.devices.find(d => d.id === deviceId);
    if (!dev) return;
    if (dev.start_u === newStartU) return; // no change
    setConfirmMoveDevice({
      deviceId,
      deviceName: dev.name || deviceId,
      oldU: dev.start_u,
      newU: newStartU,
      uHeight: dev.u_height || 1,
    });
  }, [layout]);

  const confirmMoveDeviceAction = useCallback(async () => {
    if (!confirmMoveDevice) return;
    const { deviceId, newU } = confirmMoveDevice;
    try {
      await patchJson(`${API}/rack-placements/${deviceId}`, { start_u: newU });
      invalidateLayout(selectedRackId);
      await loadLayout(selectedRackId, true);
      reloadSummaries();
    } catch (e: any) {
      setError(e.message);
      invalidateLayout(selectedRackId);
      await loadLayout(selectedRackId, true);
    }
    setConfirmMoveDevice(null);
  }, [confirmMoveDevice, selectedRackId, loadLayout]);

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
    container.scrollTo({
      top: Math.max(0, targetY - container.clientHeight * 0.42),
      behavior: 'smooth',
    });
  }, [layout, rackScale]);

  // Auto-scroll 2D rack to installed equipment when switching racks so bottom-mounted devices are immediately visible
  useEffect(() => {
    if (viewMode !== '2d' || !layout || collapseEmpty) return;
    const timer = window.setTimeout(() => {
      handleScrollToDevices();
    }, 120);
    return () => window.clearTimeout(timer);
  }, [layout?.id, viewMode]);

  /* -- Download PNG -- */

  const handleDownloadRack = useCallback(() => {
    if (!layout) return;
    const totalU = layout.total_u;
    const side: 'front' | 'rear' = viewSide === 'rear' ? 'rear' : 'front';
    const devices = layout.devices.filter(d =>
      (d.position === side || d.position === 'full_depth')
      && (d.mount_kind || 'u_mount') === 'u_mount'
      && d.start_u != null
      && (d.height_u ?? d.u_height ?? 0) >= 1
    );

    const scale = 4;
    const uH = 32;
    const lw = 44;
    const rw = 520;
    const totalW = lw + rw + lw;
    const headerH = 64;
    const footerH = 80;
    const totalH = headerH + totalU * uH + footerH;

    const canvas = document.createElement('canvas');
    canvas.width = totalW * scale;
    canvas.height = totalH * scale;
    const ctx = canvas.getContext('2d')!;
    ctx.scale(scale, scale);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = 'high';

    const bgGrad = ctx.createLinearGradient(0, 0, 0, totalH);
    bgGrad.addColorStop(0, '#0f172a');
    bgGrad.addColorStop(1, '#020617');
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, totalW, totalH);

    ctx.textBaseline = 'middle';
    ctx.textAlign = 'center';
    ctx.fillStyle = '#f8fafc';
    ctx.font = 'bold 20px system-ui, sans-serif';
    ctx.fillText(`${layout.name} - ${side === 'front' ? (zh ? '前视图' : 'Front') : (zh ? '后视图' : 'Rear')}`, totalW / 2, 24);

    ctx.fillStyle = '#94a3b8';
    ctx.font = '12px system-ui, sans-serif';
    ctx.fillText(`${layout.datacenter}${layout.room ? ' / ' + layout.room : ''} | ${layout.total_used}U / ${totalU}U`, totalW / 2, 44);

    ctx.fillStyle = '#1e293b';
    ctx.fillRect(lw - 6, headerH - 6, rw + 12, totalU * uH + 12);

    ctx.fillStyle = '#020617';
    ctx.fillRect(lw, headerH, rw, totalU * uH);

    ctx.fillStyle = '#0f172a';
    ctx.fillRect(lw, headerH, 18, totalU * uH);
    ctx.fillRect(lw + rw - 18, headerH, 18, totalU * uH);

    const devMap = new Map<number, (typeof devices)[0]>();
    const spanned = new Set<number>();
    for (const d of devices) {
      const startU = d.start_u ?? 1;
      const heightU = d.height_u ?? d.u_height ?? 1;
      devMap.set(startU, d);
      for (let u = startU + 1; u < startU + heightU; u++) spanned.add(u);
    }

    for (let i = 0; i < totalU; i++) {
      const uNumber = totalU - i;
      const y = headerH + i * uH;

      ctx.strokeStyle = '#1e293b';
      ctx.lineWidth = 0.5;
      ctx.beginPath();
      ctx.moveTo(lw, y);
      ctx.lineTo(lw + rw, y);
      ctx.stroke();

      ctx.fillStyle = '#334155';
      [lw + 9, lw + rw - 9].forEach(hx => {
        [y + uH*0.25, y + uH*0.75].forEach(hy => {
          ctx.beginPath();
          ctx.arc(hx, hy, 1.2, 0, Math.PI * 2);
          ctx.fill();
        });
      });

      ctx.textAlign = 'center';
      ctx.font = 'bold 10px monospace';
      ctx.fillStyle = '#475569';
      ctx.fillText(String(uNumber), lw / 2, y + uH / 2);
      ctx.fillText(String(uNumber), lw + rw + lw / 2, y + uH / 2);

      const device = devMap.get(uNumber);
      if (device) {
        const h = device.u_height * uH;
        const rc = getNormalizedRoleColor(device.device_role, device.name, device.model);

        const devGrad = ctx.createLinearGradient(lw + 2, y + 1, lw + 2, y + h - 1);
        devGrad.addColorStop(0, rc.bg);
        devGrad.addColorStop(1, rc.border);
        ctx.fillStyle = devGrad;

        ctx.beginPath();
        ctx.roundRect(lw + 2, y + 1, rw - 4, h - 2, 2);
        ctx.fill();

        ctx.strokeStyle = 'rgba(255,255,255,0.15)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(lw + 4, y + 2);
        ctx.lineTo(lw + rw - 4, y + 2);
        ctx.stroke();

        const ledX = lw + 32;
        const ledY = y + h / 2;
        const ledColor = device.status === 'active' ? '#4ade80' : device.status === 'planned' ? '#fbbf24' : '#ef4444';

        ctx.shadowBlur = device.status === 'active' ? 8 : 0;
        ctx.shadowColor = ledColor;
        ctx.beginPath();
        ctx.arc(ledX, ledY, 4, 0, Math.PI * 2);
        ctx.fillStyle = ledColor;
        ctx.fill();
        ctx.shadowBlur = 0;

        ctx.fillStyle = '#ffffff';
        ctx.textAlign = 'left';

        ctx.font = 'bold 13px system-ui, sans-serif';
        ctx.fillText(device.name, lw + 48, y + h / 2);
        const nameW = ctx.measureText(device.name).width;

        ctx.font = '11px system-ui, sans-serif';
        ctx.globalAlpha = 0.7;
        const modelStr = `${device.vendor} ${device.model}`;
        ctx.fillText(modelStr, lw + 48 + nameW + 24, y + h / 2);
        const modelW = ctx.measureText(modelStr).width;

        const sn = device.serial_number || device.asset_id;
        if (sn && (lw + 48 + nameW + 24 + modelW + 40 < lw + rw - 60)) {
          ctx.font = 'italic 10px monospace';
          ctx.globalAlpha = 0.5;
          ctx.fillText(`[${sn}]`, lw + 48 + nameW + 24 + modelW + 16, y + h / 2);
        }

        ctx.globalAlpha = 1;
        ctx.textAlign = 'right';
        ctx.font = 'bold 10px monospace';
        ctx.fillStyle = 'rgba(255,255,255,0.6)';
        ctx.fillText(`${device.u_height}U`, lw + rw - 24, y + h / 2);
      } else {
        ctx.strokeStyle = '#0f172a';
        ctx.lineWidth = 1;
        ctx.setLineDash([2, 4]);
        ctx.strokeRect(lw + 20, y + 4, rw - 40, uH - 8);
        ctx.setLineDash([]);
      }
    }

    const legendY = headerH + totalU * uH + 28;
    ctx.textAlign = 'left';
    ctx.globalAlpha = 1;
    let lx = 20;

    ctx.font = 'bold 10px system-ui, sans-serif';
    ctx.fillStyle = '#64748b';
    ctx.fillText(zh ? '状态:' : 'Status:', lx, legendY);
    lx += 40;

    [
      [zh ? '通电' : 'ON', '#4ade80'],
      [zh ? '断电' : 'OFF', '#ef4444'],
      [zh ? '规划' : 'Plan', '#fbbf24'],
    ].forEach(([label, color]) => {
      ctx.beginPath();
      ctx.arc(lx + 4, legendY, 3.5, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.fillStyle = '#94a3b8';
      ctx.font = '10px system-ui, sans-serif';
      ctx.fillText(label, lx + 12, legendY);
      lx += ctx.measureText(label).width + 32;
    });

    lx += 20;
    ctx.fillStyle = '#64748b';
    ctx.font = 'bold 10px system-ui, sans-serif';
    ctx.fillText(zh ? '设备角色:' : 'Device role:', lx, legendY);
    lx += 40;

    const visibleRoles = Object.entries(ROLE_COLORS).slice(0, 7);
    visibleRoles.forEach(([, rc]) => {
      ctx.fillStyle = rc.bg;
      ctx.beginPath();
      ctx.roundRect(lx, legendY - 5, 10, 10, 2);
      ctx.fill();
      ctx.fillStyle = '#94a3b8';
      ctx.font = '10px system-ui, sans-serif';
      const rLabel = zh ? rc.labelZh : rc.label;
      ctx.fillText(rLabel, lx + 14, legendY);
      lx += ctx.measureText(rLabel).width + 28;
    });

    const nowStr = new Date().toLocaleString(zh ? 'zh-CN' : 'en-US');
    ctx.textAlign = 'right';
    ctx.font = '9px system-ui, sans-serif';
    ctx.fillStyle = '#475569';
    ctx.fillText(`${zh ? '生成于' : 'Generated at'}: ${nowStr}`, totalW - 20, totalH - 16);

    const link = document.createElement('a');
    link.download = `rack-${layout.name}-${side}-${new Date().toISOString().slice(0, 10)}.png`;
    link.href = canvas.toDataURL('image/png');
    link.click();
  }, [layout, viewSide, zh]);

  const selectedRack = racks.find(r => r.id === selectedRackId);

  return (
    <div className="flex flex-col h-full overflow-hidden">
      <input ref={fileInputRef} type="file" accept=".xlsx,.xls,.csv" className="hidden" onChange={handleImport} />
      <PageHero
        compact
        icon={Building2}
        title={zh ? '机房管理' : 'Room Management'}
        subtitle={zh ? '物理资源树 · 2D/3D 空间布局 · 单机柜 U 位编排' : 'Infrastructure tree · 2D/3D layout · U-slot mounting'}
        actions={(
          <div className="flex items-center gap-2">
            {stats && (
              <div className="hidden items-center gap-1.5 lg:flex">
                {[
                  { label: zh ? '机柜' : 'Racks', value: stats.total_racks, color: '#06b6d4', icon: <LayoutGrid size={13} /> },
                  { label: zh ? '设备' : 'Devices', value: stats.total_devices, color: '#6366f1', icon: <Server size={13} /> },
                  { label: zh ? 'U位' : 'U', value: `${stats.used_u}/${stats.total_u}`, color: '#10b981', icon: <Layers size={13} /> },
                  { label: zh ? '利用率' : 'Util', value: `${stats.utilization}%`, color: stats.utilization > 80 ? '#ef4444' : stats.utilization > 60 ? '#f59e0b' : '#10b981', icon: <Eye size={13} /> },
                  ...(stats.total_power_used_watts != null ? [{
                    label: zh ? '总功耗' : 'Power',
                    value: stats.total_power_capacity_watts
                      ? `${stats.total_power_used_watts}/${stats.total_power_capacity_watts}W`
                      : `${stats.total_power_used_watts}W`,
                    color: stats.total_power_capacity_watts && (stats.power_utilization_pct ?? 0) > 80 ? '#ef4444' : stats.total_power_capacity_watts && (stats.power_utilization_pct ?? 0) > 60 ? '#f59e0b' : '#10b981',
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
              <ActionIconButton icon={FileText} label={zh ? '下载导入模板' : 'Download import template'} variant="accent" onClick={handleDownloadTemplate} />
              <ActionIconButton icon={Upload} label={zh ? '导入机柜' : 'Import racks'} variant="accent" onClick={() => fileInputRef.current?.click()} />
            </ActionIconGroup>
          </div>
        )}
      />

      <div className="flex-1 flex flex-col gap-2.5 overflow-hidden px-4 py-2.5 min-h-0">

      {/* -- Main: Unified Left Tree + Context Workspace -- */}
      <div
        ref={rackWorkspaceRef}
        className={`flex gap-3 flex-1 min-h-0 ${isRackFullscreen ? 'p-3 bg-[#090d16]' : ''}`}
      >
        {/* Left: Unified Infrastructure Tree (Site -> Unassigned / Location -> Rack) */}
        {!treeCollapsed && (
        <div className={`${viewMode === '3d' ? 'hidden md:flex' : 'flex'} w-64 flex-shrink-0 rounded-xl overflow-hidden flex-col`} style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }}>
          <div className="p-2.5 space-y-2 border-b" style={{ borderColor: 'var(--card-border)' }}>
            <div className="flex items-center justify-between gap-1">
              <span className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}>
                {zh ? '物理资源树' : 'Infrastructure Tree'}
              </span>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => openNewRoomModal()}
                  className="inline-flex items-center gap-0.5 rounded-md bg-blue-600/15 px-1.5 py-0.5 text-[11px] font-semibold text-blue-600 hover:bg-blue-600/25 dark:text-blue-400"
                >
                  <Plus size={11} /> {zh ? '机房' : 'Room'}
                </button>
                <button
                  type="button"
                  onClick={() => setTreeCollapsed(true)}
                  title={zh ? '收起资源树' : 'Collapse tree'}
                  className="rounded p-1 hover:bg-slate-500/15"
                  style={{ color: 'var(--muted-text)' }}
                >
                  <PanelLeftClose size={13} />
                </button>
              </div>
            </div>
            <div className="flex items-center gap-1.5 rounded-lg border px-2 py-1" style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)' }}>
              <Search size={12} style={{ color: 'var(--muted-text)' }} />
              <input
                value={treeSearch}
                onChange={e => setTreeSearch(e.target.value)}
                placeholder={zh ? '过滤站点 / 机房 / 机柜…' : 'Filter site, room, rack…'}
                className="min-w-0 flex-1 bg-transparent text-[11px] outline-none"
                style={{ color: 'var(--body-text)' }}
              />
              {treeSearch && (
                <button
                  type="button"
                  onClick={() => setTreeSearch('')}
                  title={zh ? '清空' : 'Clear'}
                  className="rounded p-0.5 hover:bg-slate-500/15"
                >
                  <X size={11} style={{ color: 'var(--muted-text)' }} />
                </button>
              )}
            </div>
          </div>

          <div className="flex-1 overflow-auto p-1.5 space-y-0.5">
            <button
              type="button"
              onClick={() => {
                setSelectedSiteId('');
                setUnassignedOnlySiteId('');
                selectRoomLocation('');
                if (viewMode === '2d' || viewMode === '3d') {
                  setViewMode('room-overview');
                }
              }}
              className={`w-full rounded-lg px-2.5 py-1.5 text-left transition-all ${
                !selectedSiteId && !selectedLocationId && !unassignedOnlySiteId && viewMode !== '2d' && viewMode !== '3d'
                  ? 'ring-1 ring-cyan-500/60'
                  : 'hover:bg-slate-500/5'
              }`}
              style={{
                background: !selectedSiteId && !selectedLocationId && !unassignedOnlySiteId && viewMode !== '2d' && viewMode !== '3d'
                  ? 'var(--app-hover-bg)'
                  : 'transparent',
                color: 'var(--body-text)',
              }}
            >
              <div className="flex items-center justify-between text-xs font-semibold">
                <span>{zh ? '全部资源' : 'All Resources'}</span>
                <span className="rounded-full bg-cyan-500/15 px-1.5 py-0.5 text-[10px] text-cyan-600 dark:text-cyan-400">
                  {rackTotal} {zh ? '柜' : ''}
                </span>
              </div>
            </button>

            {unifiedTreeRows.map((row) => {
              const isRackScope = viewMode === '2d' || viewMode === '3d';
              const isSelected =
                (row.kind === 'site' && !isRackScope && selectedSiteId === row.siteId && !selectedLocationId && !unassignedOnlySiteId) ||
                (row.kind === 'unassigned' && !isRackScope && unassignedOnlySiteId === row.siteId) ||
                (row.kind === 'location' && !isRackScope && selectedLocationId === row.loc?.id) ||
                (row.kind === 'rack' && isRackScope && selectedRackId === row.rack?.id);
              const isCollapsed = !treeSearch.trim() && collapsedTreeKeys.has(row.key);

              return (
                <div
                  key={row.key}
                  style={{
                    paddingLeft: `${6 + row.depth * 12}px`,
                    background: isSelected ? 'var(--app-hover-bg)' : 'transparent',
                    color: 'var(--body-text)',
                  }}
                  className={`group relative w-full rounded-lg pr-1.5 py-1.5 transition-all ${
                    isSelected ? 'ring-1 ring-cyan-500/60' : 'hover:bg-slate-500/5'
                  }`}
                >
                  <div className="flex items-center gap-1">
                    {row.hasChildren ? (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          toggleTreeKey(row.key);
                        }}
                        title={isCollapsed ? (zh ? '展开' : 'Expand') : (zh ? '折叠' : 'Collapse')}
                        className="flex h-4 w-4 shrink-0 items-center justify-center rounded hover:bg-slate-500/15"
                      >
                        {isCollapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
                      </button>
                    ) : (
                      <span className="inline-block h-4 w-4 shrink-0" />
                    )}

                    {row.kind === 'site' && row.site && (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedSiteId(row.siteId);
                            setUnassignedOnlySiteId('');
                            selectRoomLocation('');
                            if (viewMode === '2d' || viewMode === '3d') setViewMode('room-overview');
                          }}
                          className="min-w-0 flex-1 text-left focus:outline-none"
                        >
                          <div className="flex items-center justify-between gap-1">
                            <span className="flex min-w-0 items-center gap-1 text-xs font-bold">
                              <Building2 size={12} className="shrink-0 text-cyan-600 dark:text-cyan-400" />
                              <span className="truncate">{row.site.site_name || row.site.site_code}</span>
                            </span>
                            <span className="shrink-0 text-[10px] font-mono group-hover:hidden" style={{ color: 'var(--muted-text)' }}>
                              {row.rackCount} {zh ? '柜' : ''}
                            </span>
                          </div>
                        </button>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            openNewRoomModal(row.siteId, '');
                          }}
                          title={zh ? '在此站点新建机房' : 'New room in site'}
                          className="hidden shrink-0 rounded p-1 group-hover:inline-flex hover:bg-slate-500/15 hover:text-cyan-600"
                        >
                          <Plus size={11} />
                        </button>
                      </>
                    )}

                    {row.kind === 'unassigned' && (
                      <button
                        type="button"
                        onClick={() => {
                          setSelectedSiteId(row.siteId);
                          setUnassignedOnlySiteId(row.siteId);
                          selectRoomLocation('');
                          setViewMode('room-overview');
                        }}
                        className="min-w-0 flex-1 text-left focus:outline-none"
                      >
                        <div className="flex items-center justify-between gap-1">
                          <span className="flex min-w-0 items-center gap-1 text-[11px] font-medium text-amber-700 dark:text-amber-300">
                            <FolderOpen size={11} className="shrink-0" />
                            <span className="truncate">{zh ? '未归属机柜' : 'Unassigned'}</span>
                          </span>
                          <span className="shrink-0 text-[10px] font-mono text-amber-600 dark:text-amber-400">
                            {row.rackCount} {zh ? '柜' : ''}
                          </span>
                        </div>
                      </button>
                    )}

                    {row.kind === 'location' && row.loc && (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedSiteId(row.siteId);
                            setUnassignedOnlySiteId('');
                            selectRoomLocation(row.loc!.id);
                            if (viewMode === '2d' || viewMode === '3d') {
                              setViewMode('room-overview');
                            }
                          }}
                          className="min-w-0 flex-1 text-left focus:outline-none"
                        >
                          <div className="flex items-center justify-between gap-1">
                            <span className="truncate text-xs font-semibold">{row.loc.name}</span>
                            <span className="shrink-0 text-[10px] font-mono group-hover:hidden" style={{ color: 'var(--muted-text)' }}>
                              {row.rackCount} {zh ? '柜' : ''}
                            </span>
                          </div>
                          <div className="mt-0.5 flex flex-wrap items-center gap-1 text-[9.5px]">
                            <span className="rounded bg-slate-500/10 px-1" style={{ color: 'var(--muted-text)' }}>
                              {locationTypeLabel(row.loc.location_type, zh)}
                            </span>
                            {planByLocationId.has(row.loc.id) && (
                              <span className="rounded bg-emerald-500/15 px-1 font-semibold text-emerald-600 dark:text-emerald-400">
                                2D
                              </span>
                            )}
                          </div>
                        </button>
                        <div className="hidden shrink-0 items-center gap-0.5 group-hover:flex group-focus-within:flex">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              openNewRackFor(row.loc!.id, row.loc!.site_id);
                            }}
                            title={zh ? `在 ${row.loc.name} 新建机柜` : `New rack in ${row.loc.name}`}
                            className="rounded p-0.5 hover:bg-slate-500/15 hover:text-cyan-600"
                          >
                            <Plus size={11} />
                          </button>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              openEditRoomModal(row.loc!);
                            }}
                            title={zh ? `编辑 ${row.loc.name}` : `Edit ${row.loc.name}`}
                            aria-label={zh ? `编辑 ${row.loc.name}` : `Edit ${row.loc.name}`}
                            className="rounded p-0.5 hover:bg-slate-500/15 hover:text-cyan-600"
                          >
                            <Pencil size={11} />
                          </button>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setDeleteLocationError('');
                              setConfirmDeleteLocation(row.loc!);
                            }}
                            title={zh ? `删除 ${row.loc.name}` : `Delete ${row.loc.name}`}
                            aria-label={zh ? `删除 ${row.loc.name}` : `Delete ${row.loc.name}`}
                            className="rounded p-0.5 hover:bg-rose-500/15 hover:text-rose-600"
                          >
                            <Trash2 size={11} />
                          </button>
                        </div>
                      </>
                    )}

                    {row.kind === 'rack' && row.rack && (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedRackId(row.rack!.id);
                            setSelectedSiteId(row.rack!.site_id || row.siteId);
                            setUnassignedOnlySiteId('');
                            if (row.rack!.location_id) {
                              selectRoomLocation(row.rack!.location_id);
                            } else {
                              selectRoomLocation('');
                            }
                            if (viewMode !== '3d') {
                              setViewMode('2d');
                            }
                          }}
                          className="min-w-0 flex-1 text-left focus:outline-none"
                        >
                          <div className="flex items-center justify-between gap-1">
                            <span className="flex min-w-0 items-center gap-1.5 text-[11px] font-medium">
                              <span
                                className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                                  row.rack.health_status === 'offline' || (row.rack.offline_device_count ?? 0) > 0
                                    ? 'bg-rose-500'
                                    : row.rack.health_status === 'partial'
                                      ? 'bg-amber-500'
                                      : row.rack.used_u > 0
                                        ? 'bg-sky-500'
                                        : 'bg-slate-400'
                                }`}
                              />
                              <span className="truncate">{row.rack.name}</span>
                            </span>
                            <span className="shrink-0 font-mono text-[9.5px] group-hover:hidden" style={{ color: 'var(--muted-text)' }}>
                              {row.rack.used_u}/{row.rack.total_u}U
                            </span>
                          </div>
                        </button>
                        <div className="hidden shrink-0 items-center gap-0.5 group-hover:flex group-focus-within:flex">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              openEditRack(row.rack!);
                            }}
                            title={zh ? `编辑 ${row.rack.name}` : `Edit ${row.rack.name}`}
                            aria-label={zh ? `编辑 ${row.rack.name}` : `Edit ${row.rack.name}`}
                            className="rounded p-0.5 hover:bg-slate-500/15 hover:text-cyan-600"
                          >
                            <Pencil size={10.5} />
                          </button>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleDeleteRack(row.rack!.id);
                            }}
                            title={zh ? `删除 ${row.rack.name}` : `Delete ${row.rack.name}`}
                            aria-label={zh ? `删除 ${row.rack.name}` : `Delete ${row.rack.name}`}
                            className="rounded p-0.5 hover:bg-rose-500/15 hover:text-rose-600"
                          >
                            <Trash2 size={10.5} />
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                </div>
              );
            })}

            {unifiedTreeRows.length === 0 && (
              <p className="px-2 py-4 text-center text-[11px]" style={{ color: 'var(--muted-text)' }}>
                {treeSearch ? (zh ? '无匹配站点、机房或机柜' : 'No matching tree items') : (zh ? '暂无站点与空间数据' : 'No sites or rooms yet')}
              </p>
            )}
          </div>
          <div className="flex items-center justify-between border-t px-2.5 py-1.5 text-[10px]" style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}>
            <span>{zh ? `${locations.length} 空间 · ${rackTotal} 机柜` : `${locations.length} spaces · ${rackTotal} racks`}</span>
          </div>
        </div>
        )}

        {/* Center: Context-Aware Workspace (Breadcrumb + Scope Tabs + View) */}
        <div className="flex-1 rounded-xl overflow-hidden flex flex-col relative min-w-0" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }}>
          {/* Context Header Bar: Breadcrumb + Level-Aware Tabs + Contextual Create Actions */}
          <div
            className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2"
            style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}
          >
            <div className="flex min-w-0 flex-wrap items-center gap-1 text-xs">
              {treeCollapsed && (
                <button
                  type="button"
                  onClick={() => setTreeCollapsed(false)}
                  title={zh ? '展开物理资源树' : 'Expand tree'}
                  className="mr-1 inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium hover:border-cyan-500/50 hover:text-cyan-600"
                  style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)', color: 'var(--body-text)' }}
                >
                  <PanelLeftOpen size={12} /> {zh ? '目录树' : 'Tree'}
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  setSelectedSiteId('');
                  setUnassignedOnlySiteId('');
                  selectRoomLocation('');
                  setViewMode('room-overview');
                }}
                className="rounded px-1.5 py-0.5 font-semibold hover:bg-slate-500/10"
                style={{ color: 'var(--heading-text)' }}
              >
                {zh ? '全部资源' : 'All'}
              </button>
              {(selectedSiteId || ((viewMode === '2d' || viewMode === '3d') && selectedRack?.site_id)) && (() => {
                const effSiteId = selectedSiteId || selectedRack?.site_id || '';
                const siteObj = siteById.get(effSiteId);
                const label = siteObj?.site_name || siteObj?.site_code || effSiteId;
                return (
                  <>
                    <span style={{ color: 'var(--muted-text)' }}>/</span>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedSiteId(effSiteId);
                        setUnassignedOnlySiteId('');
                        selectRoomLocation('');
                        setViewMode('room-overview');
                      }}
                      className="rounded px-1.5 py-0.5 font-medium hover:bg-slate-500/10"
                      style={{ color: 'var(--body-text)' }}
                    >
                      {label}
                    </button>
                  </>
                );
              })()}
              {(unassignedOnlySiteId || ((viewMode === '2d' || viewMode === '3d') && selectedRack && !selectedRack.location_id)) && (
                <>
                  <span style={{ color: 'var(--muted-text)' }}>/</span>
                  <button
                    type="button"
                    onClick={() => {
                      const sid = unassignedOnlySiteId || selectedRack?.site_id || selectedSiteId;
                      setSelectedSiteId(sid);
                      setUnassignedOnlySiteId(sid);
                      selectRoomLocation('');
                      setViewMode('room-overview');
                    }}
                    className="rounded px-1.5 py-0.5 font-medium text-amber-700 hover:bg-amber-500/10 dark:text-amber-300"
                  >
                    {zh ? '未归属机柜' : 'Unassigned'}
                  </button>
                </>
              )}
              {selectedLocationChain.map((loc) => (
                <React.Fragment key={loc.id}>
                  <span style={{ color: 'var(--muted-text)' }}>/</span>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedSiteId(loc.site_id);
                      setUnassignedOnlySiteId('');
                      selectRoomLocation(loc.id);
                      if (viewMode === '2d' || viewMode === '3d') {
                        setViewMode('room-overview');
                      }
                    }}
                    className="rounded px-1.5 py-0.5 font-medium hover:bg-slate-500/10"
                    style={{ color: 'var(--body-text)' }}
                  >
                    {loc.name}
                  </button>
                </React.Fragment>
              ))}
              {(viewMode === '2d' || viewMode === '3d') && selectedRack && (
                <>
                  <span style={{ color: 'var(--muted-text)' }}>/</span>
                  <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 font-bold text-cyan-700 dark:text-cyan-300">
                    {selectedRack.name}
                  </span>
                </>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {viewMode === '2d' || viewMode === '3d' ? (
                <>
                  <div className="flex items-center rounded-lg p-0.5" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }}>
                    {([
                      { id: '2d', label: zh ? 'U位编排 (2D)' : 'Rack 2D', icon: Columns3 },
                      { id: '3d', label: zh ? '单机柜 3D' : 'Rack 3D', icon: Box },
                    ] as const).map(({ id, label, icon: Icon }) => (
                      <button
                        key={id}
                        type="button"
                        onClick={() => setViewMode(id)}
                        className={`flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-semibold transition-all ${
                          viewMode === id ? 'bg-cyan-600 text-white shadow-sm' : ''
                        }`}
                        style={viewMode !== id ? { color: 'var(--muted-text)' } : {}}
                      >
                        <Icon size={12} />
                        {label}
                      </button>
                    ))}
                  </div>
                  <button
                    type="button"
                    onClick={() => setViewMode('room-overview')}
                    className="inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-[11px] font-medium hover:border-cyan-500/50 hover:text-cyan-600"
                    style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                  >
                    {zh ? '返回机房' : 'Back to Room'}
                  </button>
                </>
              ) : (
                <>
                  <div className="flex items-center rounded-lg p-0.5" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }}>
                    {([
                      { id: 'room-overview', label: zh ? '立面总览' : 'Overview', icon: Building2 },
                      { id: 'room-layout', label: zh ? '2D 平面图' : '2D Plan', icon: MapIcon },
                      { id: 'overview', label: zh ? '3D 机房' : '3D Hall', icon: LayoutGrid },
                    ] as const).map(({ id, label, icon: Icon }) => (
                      <button
                        key={id}
                        type="button"
                        onClick={() => {
                          if (id === 'overview') setRackPage(1);
                          setViewMode(id);
                        }}
                        className={`flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-semibold transition-all ${
                          viewMode === id ? 'bg-cyan-600 text-white shadow-sm' : ''
                        }`}
                        style={viewMode !== id ? { color: 'var(--muted-text)' } : {}}
                      >
                        <Icon size={12} />
                        {label}
                      </button>
                    ))}
                  </div>
                  <button
                    type="button"
                    onClick={() => openNewRoomModal()}
                    className="inline-flex shrink-0 items-center gap-1 rounded-md bg-blue-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-blue-700"
                  >
                    <Plus size={12} /> {zh ? '新增机房' : 'New Room'}
                  </button>
                  <button
                    type="button"
                    onClick={openNewRack}
                    className="inline-flex shrink-0 items-center gap-1 rounded-md border px-2.5 py-1 text-[11px] font-medium hover:border-cyan-500/50 hover:text-cyan-600"
                    style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                  >
                    <Plus size={12} /> {zh ? '新增机柜' : 'New Rack'}
                  </button>
                </>
              )}
            </div>
          </div>

          {viewMode === 'room-overview' ? (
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
              onNewRoom={openNewRoomModal}
              onOpenFloorplan={(locId) => {
                if (locId) {
                  const matchedLoc = locationById.get(locId);
                  if (matchedLoc) setSelectedSiteId(matchedLoc.site_id);
                  setUnassignedOnlySiteId('');
                  selectRoomLocation(locId);
                }
                setViewMode('room-layout');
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
              }}
              onMoveRackToLocation={async (rack, targetLocationId) => {
                await putJson(`${API}/racks/${rack.id}`, { location_id: targetLocationId });
                invalidateLayout(rack.id);
                await Promise.all([reloadSummaries(), loadSpatialCatalog(), loadStats()]);
              }}
            />
          ) : viewMode === 'room-layout' ? (
            <div className="flex flex-1 flex-col min-h-0 overflow-hidden p-3 gap-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-2" style={{ borderColor: 'var(--card-border)' }}>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}>
                    {zh ? '机房平面图' : 'Room Plan'}
                  </span>
                  <select
                    aria-label={zh ? '选择机房/空间布局' : 'Select spatial plan'}
                    value={selectedPlanId}
                    onChange={(e) => {
                      const nextId = e.target.value;
                      setSelectedPlanId(nextId);
                      const matched = spatialPlans.find(sp => sp.id === nextId);
                      if (matched?.location_id) setSelectedLocationId(matched.location_id);
                      if (matched?.site_id) setSelectedSiteId(matched.site_id);
                      setUnassignedOnlySiteId('');
                    }}
                    className="rounded-lg border px-2.5 py-1 text-xs outline-none"
                    style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                  >
                    <option value="">{zh ? '请选择机房或空间平面…' : 'Select room/space plan…'}</option>
                    {spatialPlans.map((sp) => (
                      <option key={sp.id} value={sp.id}>
                        {sp.name} ({zh ? (sp.plan_kind === 'room' ? '机房平面' : sp.plan_kind === 'floor' ? '楼层平面' : sp.plan_kind === 'campus' ? '园区底图' : sp.plan_kind) : sp.plan_kind} · {sp.width_m}×{sp.depth_m}{zh ? '米' : 'm'})
                      </option>
                    ))}
                  </select>
                </div>
                <button
                  type="button"
                  onClick={() => { setRackPage(1); setViewMode('overview'); }}
                  className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-semibold hover:bg-cyan-500/10"
                  style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)' }}
                >
                  <LayoutGrid size={12} className="text-cyan-500" />
                  {zh ? '按此布局查看 3D 机房' : 'View in 3D Hall'}
                </button>
              </div>
              {selectedPlanId ? (
                <SpatialRoom2DEditor
                  planId={selectedPlanId}
                  zh={zh}
                  availableRacks={racks}
                  onOpenRack={(rackId) => {
                    const target = racks.find(r => r.id === rackId);
                    setSelectedRackId(rackId);
                    if (target?.site_id) setSelectedSiteId(target.site_id);
                    setUnassignedOnlySiteId('');
                    if (target?.location_id) selectRoomLocation(target.location_id);
                    setViewMode('2d');
                  }}
                  onLayoutSaved={(saved) => setActiveSpatialLayout(saved)}
                  className="flex-1 min-h-0"
                />
              ) : (
                <div className="flex flex-1 flex-col items-center justify-center gap-3 py-16 text-center">
                  <Building2 size={32} className="text-cyan-500/70" />
                  <p className="text-sm font-medium" style={{ color: 'var(--heading-text)' }}>
                    {zh ? '尚未创建机房 / 楼层 / 车间或园区平面布局' : 'No room, floor, workshop, or campus spatial plan yet'}
                  </p>
                  <button
                    type="button"
                    onClick={openNewRoomModal}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-700"
                  >
                    <Plus size={14} /> {zh ? '新增机房并进入 2D 布局' : 'Create Room & Open 2D Layout'}
                  </button>
                </div>
              )}
            </div>
          ) : viewMode === 'overview' ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5" style={{ borderColor: 'var(--card-border)' }}>
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-sm font-bold" style={{ color: 'var(--heading-text)' }}>
                    {zh ? '3D 机房总览' : '3D Data Center Hall'}
                  </h3>
                  <select
                    aria-label={zh ? '选择 3D 机房场景' : 'Select 3D room plan'}
                    value={selectedPlanId}
                    onChange={(e) => {
                      const nextId = e.target.value;
                      setSelectedPlanId(nextId);
                      const matched = spatialPlans.find(sp => sp.id === nextId);
                      setSelectedLocationId(matched?.location_id || '');
                      if (matched?.site_id) setSelectedSiteId(matched.site_id);
                      setUnassignedOnlySiteId('');
                    }}
                    className="rounded-lg border px-2 py-1 text-[11px] font-medium outline-none"
                    style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                  >
                    <option value="">{zh ? '全部机柜（自动排布总览）' : 'All Racks (Auto Layout)'}</option>
                    {spatialPlans.map(sp => (
                      <option key={sp.id} value={sp.id}>
                        {zh ? `自定义机房：${sp.name} (${sp.width_m}×${sp.depth_m}米)` : `Room: ${sp.name} (${sp.width_m}x${sp.depth_m}m)`}
                      </option>
                    ))}
                  </select>
                  <span className={`rounded-full border px-2 py-1 text-[10px] font-semibold ${
                    selectedPlanId && activeSpatialError
                      ? 'border-rose-500/35 bg-rose-500/10 text-rose-500'
                      : selectedPlanId && activeSpatialLayout?.plan?.id === selectedPlanId
                        ? 'border-cyan-500/35 bg-cyan-500/10 text-cyan-500'
                        : 'border-amber-500/30 bg-amber-500/10 text-amber-600'
                  }`}>
                    {selectedPlanId
                      ? activeSpatialLoading
                        ? (zh ? '正在加载 2D 布局…' : 'Loading 2D plan…')
                        : activeSpatialError
                          ? (zh ? '2D 布局加载失败' : '2D plan load failed')
                          : activeSpatialLayout?.plan?.id === selectedPlanId
                            ? (zh
                              ? `同步自 2D 布局: ${activeSpatialLayout.plan.name} (${activeSpatialLayout.items.length} 图元)`
                              : `Synced from 2D: ${activeSpatialLayout.plan.name} (${activeSpatialLayout.items.length} items)`)
                            : (zh ? '等待布局同步…' : 'Waiting for layout…')
                      : (zh ? '自动排布 · 只读巡检' : 'Auto layout · read-only inspection')}
                  </span>
                </div>
                <div className="flex flex-wrap items-center justify-end gap-1.5">
                  {(['floor', 'room', 'row'] as const).map(field => (
                    <input
                      key={field}
                      value={overviewFilterDraft[field]}
                      onChange={event => setOverviewFilterDraft(current => ({ ...current, [field]: event.target.value }))}
                      placeholder={field === 'floor' ? (zh ? '楼层' : 'Floor') : field === 'room' ? (zh ? '机房' : 'Room') : (zh ? '行/列' : 'Row')}
                      className="w-20 rounded-lg border px-2 py-1 text-[10px] outline-none"
                      style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                    />
                  ))}
                  <select
                    value={overviewFilterDraft.health}
                    onChange={event => setOverviewFilterDraft(current => ({ ...current, health: event.target.value }))}
                    className="rounded-lg border px-2 py-1 text-[10px] outline-none"
                    style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                  >
                    <option value="">{zh ? '全部健康状态' : 'All health'}</option>
                    <option value="healthy">{zh ? '健康' : 'Healthy'}</option>
                    <option value="offline">{zh ? '离线' : 'Offline'}</option>
                    <option value="partial">{zh ? '部分监控' : 'Partial'}</option>
                    <option value="unknown">{zh ? '未知' : 'Unknown'}</option>
                    <option value="empty">{zh ? '空机柜' : 'Empty'}</option>
                  </select>
                  <button
                    type="button"
                    onClick={() => {
                      setOverviewFilters({ ...overviewFilterDraft });
                      setRackPage(1);
                    }}
                    className="rounded-lg bg-cyan-600 px-2.5 py-1 text-[10px] font-semibold text-white hover:bg-cyan-700"
                  >
                    {zh ? '应用' : 'Apply'}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      const emptyFilters = { floor: '', room: '', row: '', health: '' };
                      setOverviewFilterDraft(emptyFilters);
                      setOverviewFilters(emptyFilters);
                      setRackPage(1);
                    }}
                    className="rounded-lg border px-2.5 py-1 text-[10px]"
                    style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
                  >
                    {zh ? '重置' : 'Reset'}
                  </button>
                  <span className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
                    {selectedPlanId && activeSpatialLayout?.plan
                      ? (zh
                        ? `${activeSpatialLayout.items.filter(i => i.item_type === 'rack').length} 个机柜`
                        : `${activeSpatialLayout.items.filter(i => i.item_type === 'rack').length} racks`)
                      : `${rackTotal} ${zh ? '个结果' : 'results'}`}
                  </span>
                </div>
              </div>
              <div className="min-h-[460px] flex-1">
                {summaryLoading || (selectedPlanId && activeSpatialLoading) ? (
                  <div className="flex h-full items-center justify-center gap-2 text-xs" style={{ color: 'var(--muted-text)' }}>
                    <RefreshCw size={14} className="animate-spin" />
                    {selectedPlanId && activeSpatialLoading
                      ? (zh ? '正在加载当前机房 3D 布局…' : 'Loading selected 3D hall layout…')
                      : (zh ? '正在加载机房总览…' : 'Loading data center hall…')}
                  </div>
                ) : selectedPlanId && activeSpatialError ? (
                  <div className="flex h-full flex-col items-center justify-center gap-2.5 text-xs text-rose-500">
                    <AlertTriangle size={20} />
                    <span>{zh ? `当前机房 3D 布局加载失败：${activeSpatialError}` : `Failed to load 3D layout: ${activeSpatialError}`}</span>
                    <button
                      type="button"
                      onClick={() => setActiveSpatialRetryKey(k => k + 1)}
                      className="rounded border border-rose-500/40 px-3 py-1 text-xs font-medium hover:bg-rose-500/10"
                    >
                      {zh ? '重试加载' : 'Retry'}
                    </button>
                  </div>
                ) : summaryError ? (
                  <div className="flex h-full flex-col items-center justify-center gap-2 text-xs text-amber-600">
                    <AlertTriangle size={18} />
                    <span>{zh ? '机房机柜摘要加载失败' : 'Data center rack summaries failed to load'}</span>
                    <button type="button" onClick={reloadSummaries} className="rounded border border-amber-500/40 px-2 py-1">{zh ? '重试' : 'Retry'}</button>
                  </div>
                ) : (
                  <React.Suspense fallback={
                    <div className="flex h-full items-center justify-center gap-2 text-xs" style={{ color: 'var(--muted-text)' }}>
                      <RefreshCw size={14} className="animate-spin" /> {zh ? '正在加载 3D 引擎…' : 'Loading 3D engine…'}
                    </div>
                  }>
                    <RackFleetOverview
                      racks={selectedPlanId ? racks : workspaceFilteredRacks}
                      selectedRackId={selectedRackId}
                      onSelectRack={(rackId) => {
                        setSelectedRackId(rackId);
                      }}
                      onOpenRack={rackId => {
                        const target = racks.find(r => r.id === rackId);
                        setSelectedRackId(rackId);
                        if (target?.site_id) setSelectedSiteId(target.site_id);
                        setUnassignedOnlySiteId('');
                        if (target?.location_id) selectRoomLocation(target.location_id);
                        setViewMode('3d');
                      }}
                      spatialLayout={
                        selectedPlanId && activeSpatialLayout?.plan?.id === selectedPlanId
                          ? activeSpatialLayout
                          : null
                      }
                      zh={zh}
                    />
                  </React.Suspense>
                )}
              </div>
            </>
          ) : selectedRack && layout ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 border-b" style={{ borderColor: 'var(--card-border)' }}>
                <div className="flex min-w-0 flex-wrap items-center gap-3">
                  <h3 className="text-sm font-bold" style={{ color: 'var(--heading-text)' }}>
                    {selectedRack.name}
                    <span className="text-[11px] font-normal ml-2" style={{ color: 'var(--muted-text)' }}>
                      {siteLabel(selectedRack)}{selectedRack.floor ? ` / ${selectedRack.floor}` : ''}{selectedRack.room ? ` / ${selectedRack.room}` : ''}
                    </span>
                  </h3>



                  {viewMode === '2d' && (
                    <>
                      <div className="flex items-center rounded-lg p-0.5" style={{ background: 'var(--app-hover-bg)' }}>
                        <button onClick={() => setViewSide('front')} className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition-all ${viewSide === 'front' ? 'bg-cyan-600 text-white shadow-sm' : ''}`} style={viewSide !== 'front' ? { color: 'var(--muted-text)' } : {}}>
                          {zh ? '前面板' : 'Front'}
                        </button>
                        <button onClick={() => setViewSide('rear')} className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition-all ${viewSide === 'rear' ? 'bg-cyan-600 text-white shadow-sm' : ''}`} style={viewSide !== 'rear' ? { color: 'var(--muted-text)' } : {}}>
                          {zh ? '后面板' : 'Rear'}
                        </button>
                        <button onClick={() => setViewSide('both')} className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition-all ${viewSide === 'both' ? 'bg-cyan-600 text-white shadow-sm' : ''}`} style={viewSide !== 'both' ? { color: 'var(--muted-text)' } : {}} title={zh ? '前后面板并排对照查看' : 'Front & Rear side by side'}>
                          {zh ? '双面' : 'Dual'}
                        </button>
                      </div>
                      <div className="flex items-center gap-0.5 rounded-lg p-0.5" style={{ background: 'var(--app-hover-bg)' }}>
                        <button onClick={handleZoomOut} className="p-1 rounded-md transition-colors hover:bg-cyan-500/15" style={{ color: 'var(--muted-text)' }} title={zh ? '缩小' : 'Zoom out'}>
                          <ZoomOut size={12} />
                        </button>
                        <button onClick={handleResetZoom} className="px-1.5 py-0.5 rounded-md text-[10.5px] font-mono font-medium transition-colors hover:bg-cyan-500/15" style={{ color: 'var(--muted-text)' }} title={zh ? '重置为 100%' : 'Reset 100%'}>
                          {Math.round(rackScale * 100)}%
                        </button>
                        <button onClick={handleZoomIn} className="p-1 rounded-md transition-colors hover:bg-cyan-500/15" style={{ color: 'var(--muted-text)' }} title={zh ? '放大' : 'Zoom in'}>
                          <ZoomIn size={12} />
                        </button>
                        <button onClick={handleFitToScreen} className="p-1 rounded-md transition-colors hover:bg-cyan-500/15" style={{ color: 'var(--muted-text)' }} title={zh ? '适应屏幕高度' : 'Fit height'}>
                          <Maximize2 size={12} />
                        </button>
                        <button onClick={handleScrollToDevices} className="flex items-center gap-1 px-1.5 py-0.5 rounded-md text-[10.5px] font-medium text-cyan-600 hover:bg-cyan-500/15 transition-colors" title={zh ? '自动滚动定位到已上架设备区域' : 'Scroll to mounted devices'}>
                          <Crosshair size={11} />
                          <span className="hidden xl:inline">{zh ? '定位设备' : 'Locate'}</span>
                        </button>
                      </div>

                      <div className="hidden items-center gap-1 ml-3 pl-3 border-l md:flex" style={{ borderColor: 'var(--card-border)' }}>
                        <button
                          onClick={() => setCollapseEmpty(!collapseEmpty)}
                          className={`flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-medium transition-all ${collapseEmpty ? 'bg-cyan-600/20 text-cyan-600' : 'hover:bg-cyan-50'}`}
                          style={!collapseEmpty ? { color: 'var(--muted-text)' } : {}}
                          title={zh ? '折叠空U位' : 'Collapse empty'}
                        >
                          {collapseEmpty ? <ChevronsUpDown size={12} /> : <Layers size={12} />}
                          {collapseEmpty ? (zh ? '展开空 U 位' : 'Expand empty U') : (zh ? '折叠空 U 位' : 'Collapse empty U')}
                        </button>
                        <button
                          onClick={() => setShowDeviceList(!showDeviceList)}
                          className={`flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-medium transition-all ${showDeviceList ? 'bg-cyan-600/20 text-cyan-600' : 'hover:bg-cyan-50'}`}
                          style={!showDeviceList ? { color: 'var(--muted-text)' } : {}}
                          title={zh ? (showDeviceList ? '隐藏右侧设备清单' : '显示右侧设备清单') : 'Toggle device list'}
                        >
                          {showDeviceList ? <PanelRightOpen size={12} /> : <PanelRightClose size={12} />}
                          {zh ? '设备清单' : 'Devices'}
                        </button>
                      </div>
                    </>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>
                    {layout.total_used}U / {layout.total_u}U ({layout.available_u}U {zh ? '可用' : 'free'})
                  </span>
                  {(layout as any).power_capacity_watts > 0 && (
                    <span className={`text-[11px] font-medium flex items-center gap-1 ${
                      ((layout as any).power_utilization_pct ?? 0) > 80 ? 'text-red-500' :
                      ((layout as any).power_utilization_pct ?? 0) > 60 ? 'text-amber-500' : 'text-emerald-500'
                    }`}>
                      <Zap size={11} />
                      {(layout as any).power_used_watts ?? 0} / {(layout as any).power_capacity_watts} W
                      {(layout as any).power_utilization_pct != null && (
                        <span className="text-[10px]">({(layout as any).power_utilization_pct}%)</span>
                      )}
                    </span>
                  )}
                  {viewMode === '2d' && (
                    <>
                      <ActionButton icon={Download} variant="accent" size="sm" onClick={handleDownloadRack}>{zh ? '导出机柜图' : 'Export PNG'}</ActionButton>
                      <button onClick={openInstallDevice} className="flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-semibold text-white bg-cyan-600 hover:bg-cyan-700 transition-colors">
                        <Plus size={12} /> {zh ? '设备上架' : 'Mount'}
                      </button>
                    </>
                  )}
                </div>
              </div>

              {viewMode === '3d' && rackVM ? (
                <div className="flex-1 min-h-0 relative" style={{ paddingRight: drawerVisible ? 396 : undefined }}>
                  <React.Suspense fallback={
                    <div className="flex items-center justify-center h-full" style={{ background: 'var(--card-bg)' }}>
                      <div className="text-center space-y-2">
                        <div className="animate-spin w-8 h-8 border-2 border-cyan-500 border-t-transparent rounded-full mx-auto" />
                        <p className="text-xs" style={{ color: 'var(--muted-text)' }}>{zh ? '正在加载 3D 引擎...' : 'Loading 3D Engine...'}</p>
                      </div>
                    </div>
                  }>
                    <Rack3DContainer
                      rackVM={rackVM}
                      selectedDeviceId={selectedDeviceId}
                      onSelectDevice={handleDeviceSelect}
                      onFallbackTo2D={() => setViewMode('2d')}
                      isFullscreen={isRackFullscreen}
                      onToggleFullscreen={handleToggleRackFullscreen}
                      zh={zh}
                    />
                  </React.Suspense>
                </div>

              ) : (
                <div className="flex-1 min-h-0 overflow-auto p-3" ref={rackScrollRef} style={{ paddingRight: drawerVisible ? 396 : undefined }}>
                  <div className="text-[10px] font-semibold text-center mb-2 sticky top-0 z-10 pb-1" style={{ color: 'var(--muted-text)', background: 'var(--card-bg)' }}>
                    {viewSide === 'both'
                      ? (zh ? '双面并排对照视图 · 左侧前面板（端口）/ 右侧后面板（双路电源）· 支持拖拽调 U 位' : 'Front & Rear side-by-side view · Drag to reposition')
                      : viewSide === 'front'
                        ? (zh ? '前面板视图 · 拖拽设备可调 U 位，点击空 U 位可快速上架' : 'Front view · Drag devices to adjust U-slot, click empty U to mount')
                        : (zh ? '后面板视图 · 拖拽设备可调 U 位，点击空 U 位可快速上架' : 'Rear view · Drag devices to adjust U-slot, click empty U to mount')}
                  </div>
                  <div style={{ transform: `scale(${rackScale})`, transformOrigin: 'top center' }}>
                    {viewSide === 'both' ? (
                      <div className="mx-auto flex w-fit flex-wrap items-start justify-center gap-6">
                        <RackElevation
                          layout={layout}
                          viewSide="front"
                          selectedDeviceId={selectedDeviceId}
                          zh={zh}
                          collapseEmpty={collapseEmpty}
                          rackScale={rackScale}
                          scrollContainerRef={rackScrollRef}
                          onDeviceMove={handleDeviceMove}
                          onDeviceSelect={handleDeviceSelect}
                          onEmptySlotClick={openInstallDeviceAtU}
                        />
                        <RackElevation
                          layout={layout}
                          viewSide="rear"
                          selectedDeviceId={selectedDeviceId}
                          zh={zh}
                          collapseEmpty={collapseEmpty}
                          rackScale={rackScale}
                          scrollContainerRef={rackScrollRef}
                          onDeviceMove={handleDeviceMove}
                          onDeviceSelect={handleDeviceSelect}
                          onEmptySlotClick={openInstallDeviceAtU}
                        />
                      </div>
                    ) : (
                      <RackElevation
                        layout={layout}
                        viewSide={viewSide}
                        selectedDeviceId={selectedDeviceId}
                        zh={zh}
                        collapseEmpty={collapseEmpty}
                        rackScale={rackScale}
                        scrollContainerRef={rackScrollRef}
                        onDeviceMove={handleDeviceMove}
                        onDeviceSelect={handleDeviceSelect}
                        onEmptySlotClick={openInstallDeviceAtU}
                      />
                    )}
                  </div>
                </div>
              )}

              {/* Device Detail Drawer Overlay */}
              {drawerVisible && selectedDeviceId && (() => {
                const device = layout.devices.find(d => d.id === selectedDeviceId);
                if (!device) return null;
                const rackDeviceVM = rackVM?.devices.find(item => item.id === selectedDeviceId);
                const rc = getNormalizedRoleColor(device.device_role, device.name, device.model);
                const statusInfo = STATUS_LABEL[device.status] || { zh: device.status, en: device.status };
                const isUMount = (device.mount_kind || 'u_mount') === 'u_mount';
                const startU = device.start_u ?? 1;
                const heightU = device.height_u ?? device.u_height ?? 1;
                const endU = startU + heightU - 1;
                const placementLabel = isUMount
                  ? `U${startU}${endU !== startU ? `–U${endU}` : ''}`
                  : `${device.mount_kind || 'unknown'} / ${device.position || 'unknown'}`;
                return (
                  <AnimatePresence>
                    <motion.div
                      initial={{ opacity: 0 }}
                      animate={{ opacity: 1 }}
                      exit={{ opacity: 0 }}
                      transition={{ duration: 0.2 }}
                      onClick={handleDrawerClose}
                      className="absolute inset-0 z-40 bg-black/20"
                      style={{ borderRadius: 'inherit' }}
                    />
                    <motion.div
                      initial={{ x: '100%' }}
                      animate={{ x: 0 }}
                      exit={{ x: '100%' }}
                      transition={{ duration: 0.3, ease: 'easeOut' }}
                      className="absolute right-0 top-0 bottom-0 z-50 flex flex-col w-96 rounded-xl overflow-hidden"
                      style={{ background: 'var(--card-bg)', boxShadow: '-2px 0 12px rgba(0,0,0,0.15)' }}
                    >
                      <div className="flex items-center justify-between px-4 py-3 border-b" style={{ borderColor: 'var(--card-border)' }}>
                        <h3 className="text-sm font-bold" style={{ color: 'var(--heading-text)' }}>{device.name}</h3>
                        <button onClick={handleDrawerClose} className="p-1 rounded-lg hover:bg-black/5">
                          <X size={18} style={{ color: 'var(--muted-text)' }} />
                        </button>
                      </div>
                      <div className="flex-1 overflow-y-auto p-4 space-y-3">
                        {drawerAssetLoading && (
                          <div className="text-xs flex items-center gap-2 mb-3" style={{ color: 'var(--muted-text)' }}>
                            <RefreshCw size={12} className="animate-spin" />
                            {zh ? '正在加载资产详情…' : 'Loading asset details...'}
                          </div>
                        )}
                        {viewMode === '3d' ? (
                          rackDeviceVM ? (
                            <RackReadonlyInspector
                              device={rackDeviceVM}
                              rackUpdatedAt={selectedRack?.updated_at}
                              zh={zh}
                            />
                          ) : (
                            <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3 text-xs text-amber-600">
                              {zh ? '当前设备无法生成只读视图模型，请返回 2D 检查布局数据。' : 'A read-only view model could not be built for this device. Check the layout in 2D.'}
                            </div>
                          )
                        ) : (
                          <>
                            {/* Always-available Quick U-Position Relocation + 3D Macro Jump */}
                            <div className="p-3 rounded-xl border space-y-2" style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)' }}>
                              <div className="flex items-center justify-between">
                                <label className="text-[11px] font-bold" style={{ color: 'var(--heading-text)' }}>
                                  {zh ? '调整安装 U 位' : 'Adjust U Position'}
                                </label>
                                <button
                                  type="button"
                                  onClick={() => setViewMode('3d')}
                                  className="inline-flex items-center gap-1 rounded-md bg-cyan-600/15 border border-cyan-500/35 px-2 py-0.5 text-[10px] font-semibold text-cyan-600 hover:bg-cyan-600/25 transition-colors"
                                >
                                  <Box size={10} /> {zh ? '在 3D 中微距查看' : 'Inspect in 3D'}
                                </button>
                              </div>
                              <div className="flex items-center gap-2">
                                <button
                                  type="button"
                                  onClick={() => {
                                    if (isUMount && startU > 1) {
                                      handleDeviceMove(device.id, startU - 1);
                                    }
                                  }}
                                  disabled={!isUMount || startU <= 1}
                                  className="px-2.5 py-1.5 rounded-lg text-xs font-bold border disabled:opacity-35 hover:bg-cyan-500/10 transition-colors"
                                  style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                                  title={zh ? '下移 1U (向 U1 方向)' : 'Move Down 1U'}
                                >
                                  -1U (下移)
                                </button>
                                <div className="flex-1 text-center py-1 rounded-lg font-mono font-bold text-xs bg-black/5" style={{ color: 'var(--heading-text)' }}>
                                  {placementLabel} · {heightU}U
                                </div>
                                <button
                                  type="button"
                                  onClick={() => {
                                    if (isUMount && layout && endU < layout.total_u) {
                                      handleDeviceMove(device.id, startU + 1);
                                    }
                                  }}
                                  disabled={!isUMount || !layout || endU >= layout.total_u}
                                  className="px-2.5 py-1.5 rounded-lg text-xs font-bold border disabled:opacity-35 hover:bg-cyan-500/10 transition-colors"
                                  style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                                  title={zh ? '上移 1U (向顶部方向)' : 'Move Up 1U'}
                                >
                                  +1U (上移)
                                </button>
                              </div>
                            </div>

                            {/* Live Physical Port Matrix (synced with real CMDB+SNMP profile) */}
                            <DevicePortMatrix
                              deviceId={rackDeviceVM?.networkDeviceId || device.asset_id || device.id}
                              deviceName={device.name}
                              deviceRole={device.device_role}
                              fallbackPortProfile={rackDeviceVM?.physicalPortProfile || device.physical_port_profile}
                              zh={zh}
                            />

                            {drawerAssetDetail ? (
                              <div className="rounded-xl border border-black/10 bg-white p-3">
                                <AssetReadonlyDetailInner asset={drawerAssetDetail} zh={zh} />
                              </div>
                            ) : (
                              <>
                                <div className="flex gap-2 flex-wrap">
                                  <span className="text-xs px-2.5 py-1 rounded-lg font-semibold" style={{ background: rc.bg + '20', color: rc.bg }}>
                                    {deviceRoleLabel(device.device_role, zh ? 'zh' : 'en')}
                                  </span>
                                  <span className="text-xs px-2.5 py-1 rounded-lg font-semibold flex items-center gap-1" style={{ background: device.status === 'active' ? '#4ade80' + '20' : device.status === 'planned' ? '#fbbf24' + '20' : '#ef4444' + '20', color: device.status === 'active' ? '#4ade80' : device.status === 'planned' ? '#fbbf24' : '#ef4444' }}>
                                    <span className="w-2 h-2 rounded-full" style={{ background: 'currentColor' }} />
                                    {zh ? statusInfo.zh : statusInfo.en}
                                  </span>
                                  <span className="text-xs px-2.5 py-1 rounded-lg font-semibold flex items-center gap-1" style={{ background: '#f59e0b20', color: '#f59e0b' }}>
                                    <Zap size={13} />
                                    {device.power_watts ?? 0} W
                                  </span>
                                </div>
                                <div className="grid grid-cols-2 gap-x-2.5 gap-y-2 text-[11px]">
                                  <div>
                                    <label className="block text-[10px] font-semibold mb-0.5" style={{ color: 'var(--muted-text)' }}>{zh ? '厂商' : 'Vendor'}</label>
                                    <div className="px-2.5 py-1.5 rounded border" style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>{device.vendor || '—'}</div>
                                  </div>
                                  <div>
                                    <label className="block text-[10px] font-semibold mb-0.5" style={{ color: 'var(--muted-text)' }}>{zh ? '型号' : 'Model'}</label>
                                    <div className="px-2.5 py-1.5 rounded border" style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>{device.model || '—'}</div>
                                  </div>
                                  <div>
                                    <label className="block text-[10px] font-semibold mb-0.5 text-amber-500 font-medium">{zh ? '额定功率' : 'Rated Power'}</label>
                                    <div className="px-2.5 py-1.5 rounded border font-mono font-bold text-amber-500 flex items-center gap-1" style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)' }}>
                                      <Zap size={12} /> {device.power_watts ?? 0} W
                                    </div>
                                  </div>
                                  <div>
                                    <label className="block text-[10px] font-semibold mb-0.5" style={{ color: 'var(--muted-text)' }}>{zh ? '安装方式' : 'Mount kind'}</label>
                                    <div className="px-2.5 py-1.5 rounded border" style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>{({ u_mount: zh ? '标准 U 位' : 'Standard U', zero_u: zh ? '0U 竖装' : '0U Vertical', side_mount: zh ? '侧挂安装' : 'Side Mount', floor: zh ? '落地安装' : 'Floor' } as Record<string, string>)[device.mount_kind || 'u_mount'] || device.mount_kind || '—'}</div>
                                  </div>
                                  <div>
                                    <label className="block text-[10px] font-semibold mb-0.5" style={{ color: 'var(--muted-text)' }}>{zh ? '序列号' : 'Serial No.'}</label>
                                    <div className="px-2.5 py-1.5 rounded border font-mono text-[10px]" style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>{device.serial_number || '—'}</div>
                                  </div>
                                  <div>
                                    <label className="block text-[10px] font-semibold mb-0.5" style={{ color: 'var(--muted-text)' }}>{zh ? '位置说明' : 'Location note'}</label>
                                    <div className="px-2.5 py-1.5 rounded border" style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>{device.location_note || '—'}</div>
                                  </div>
                                </div>
                              </>
                            )}
                          </>
                        )}
                      </div>

                      <div className="p-4 border-t" style={{ borderColor: 'var(--card-border)' }}>
                        {viewMode === '2d' ? (
                          <button onClick={() => handleRemoveDevice(device.id, device.name)} className="w-full px-3 py-2 rounded-lg text-[12px] font-medium text-red-500 hover:bg-red-50/80">{zh ? '设备下架' : 'Unmount Device'}</button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => setViewMode('2d')}
                            className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-2 text-[11px] font-semibold text-white hover:bg-cyan-700"
                          >
                            <Columns3 size={12} /> {zh ? '切回 2D 编辑当前设备' : 'Edit current device in 2D'}
                          </button>
                        )}
                      </div>
                    </motion.div>
                  </AnimatePresence>
                );
              })()}
            </>
          ) : (
            <div className="flex-1 flex items-center justify-center" style={{ color: 'var(--muted-text)' }}>
              {loading ? <RefreshCw size={20} className="animate-spin" /> : (zh ? '请选择机柜' : 'Select a rack')}
            </div>
          )}
        </div>

        {/* Right: installed device list (only in single-rack 2D/3D views) */}
        {(viewMode === '2d' || viewMode === '3d') && showDeviceList && (
          <div className="hidden w-64 flex-shrink-0 rounded-xl overflow-hidden md:flex md:flex-col" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }}>
            {!layout ? (
              <div className="flex-1 flex items-center justify-center" style={{ color: 'var(--muted-text)' }}>
                {zh ? '请选择机柜' : 'Select a rack'}
              </div>
            ) : (
              <>
                <div className="p-3 border-b" style={{ borderColor: 'var(--card-border)' }}>
                  <h4 className="text-[12px] font-semibold" style={{ color: 'var(--heading-text)' }}>
                    {zh ? '机柜设备清单' : 'Rack Devices'} ({layout?.devices.length || 0})
                  </h4>
                  <p className="text-[10px] mt-1" style={{ color: 'var(--muted-text)' }}>
                    {zh ? '点击设备定位并查看监控与资产详情' : 'Click a device to inspect status & assets'}
                  </p>
                </div>
                <div className="flex-1 overflow-y-auto p-2.5 space-y-1.5">
                  {layout.devices.length === 0 ? (
                    <p className="text-xs py-6 text-center" style={{ color: 'var(--muted-text)' }}>
                      {zh ? '暂无设备' : 'No devices'}
                    </p>
                  ) : layout.devices.map(d => {
                    const rc = getNormalizedRoleColor(d.device_role, d.name, d.model);
                    const rackDevice = rackVM?.devices.find(item => item.id === d.id);
                    const isSelected = selectedDeviceId === d.id;
                    const isUMount = (d.mount_kind || 'u_mount') === 'u_mount';
                    const placement = isUMount
                      ? `U${d.start_u ?? '—'}${(d.height_u ?? d.u_height ?? 1) > 1 && d.start_u != null ? `–U${d.start_u + (d.height_u ?? d.u_height ?? 1) - 1}` : ''}`
                      : `${d.mount_kind || 'unknown'} / ${d.position || 'unknown'}`;
                    return (
                      <button
                        key={d.id}
                        onClick={() => handleDeviceSelect(d.id)}
                        className={`w-full flex items-center gap-2 rounded-lg px-2.5 py-2 text-left transition-all text-[12px] ${isSelected ? 'ring-1 ring-cyan-500 bg-cyan-50' : 'hover:bg-black/5 border border-transparent'}`}
                      >
                        <div className="w-6 h-6 rounded flex items-center justify-center flex-shrink-0" style={{ background: rc.bg + '20', color: rc.bg }}>
                          <DeviceIcon role={d.device_role} name={d.name} model={d.model} size={12} />
                        </div>
                        <div className="flex-1 min-w-0">
                          <p className="font-semibold truncate" style={{ color: 'var(--heading-text)' }}>{d.name}</p>
                          <div className="flex items-center gap-2 text-[10px]" style={{ color: 'var(--muted-text)' }}>
                            <span className={!isUMount ? 'text-amber-600 font-semibold' : undefined}>{placement}</span>
                            <span>•</span>
                            <span className="font-mono text-amber-500 flex items-center gap-0.5 font-semibold">
                              <Zap size={10} /> {d.power_watts ?? 0}W
                            </span>
                          </div>
                        </div>
                        <span
                          className="relative flex h-3.5 w-3.5 flex-shrink-0 items-center justify-center"
                          title={rackDevice
                            ? `${d.status === 'active' ? (zh ? '电源：通电' : 'Power: on') : d.status === 'planned' ? (zh ? '电源：规划' : 'Power: planned') : (zh ? '电源：断电' : 'Power: off')} · ${rackDevice.healthStatus === 'healthy' ? (zh ? '健康：正常' : 'Health: normal') : rackDevice.healthStatus === 'warning' ? (zh ? '健康：警告' : 'Health: warning') : rackDevice.healthStatus === 'critical' ? (zh ? '健康：严重' : 'Health: critical') : rackDevice.healthStatus === 'offline' ? (zh ? '健康：离线' : 'Health: offline') : (zh ? '健康：无遥测' : 'Health: unknown')}`
                            : undefined}
                        >
                          <span
                            className="h-2 w-2 rounded-full"
                            style={{
                              background: d.status === 'active' ? '#4ade80' : d.status === 'planned' ? '#fbbf24' : '#ef4444',
                              boxShadow: d.status === 'active' ? '0 0 5px rgba(74, 222, 128, 0.75)' : undefined,
                            }}
                          />
                          {rackDevice && (
                            <span
                              className="absolute bottom-0 right-0 h-1.5 w-1.5 rounded-full border border-white/80"
                              style={{
                                background: rackDevice.healthStatus === 'healthy'
                                  ? '#34d399'
                                  : rackDevice.healthStatus === 'warning'
                                    ? '#fbbf24'
                                    : rackDevice.healthStatus === 'critical'
                                      ? '#f87171'
                                      : rackDevice.healthStatus === 'offline'
                                        ? '#64748b'
                                        : '#94a3b8',
                              }}
                            />
                          )}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </>
            )}
            {layout && layout.devices.length > 0 && (
              <div className="p-3 border-t space-y-1.5" style={{ borderColor: 'var(--card-border)' }}>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="text-[10px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '设备状态' : 'Status'}:</span>
                  {[
                    { color: '#4ade80', glow: true,  label: zh ? '运行中' : 'Active' },
                    { color: '#ef4444', glow: false, label: zh ? '已断电' : 'Offline' },
                    { color: '#fbbf24', glow: false, label: zh ? '规划中' : 'Planned' },
                  ].map((item, i) => (
                    <div key={i} className="flex items-center gap-1">
                      <span
                        className="w-2 h-2 rounded-full"
                        style={{
                          background: item.color,
                          boxShadow: item.glow ? `0 0 4px ${item.color}` : 'none',
                        }}
                      />
                      <span className="text-[9px]" style={{ color: 'var(--muted-text)' }}>{item.label}</span>
                    </div>
                  ))}
                </div>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span className="text-[10px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '设备角色' : 'Device Roles'}:</span>
                  {Object.entries(ROLE_COLORS).map(([role, rc]) => (
                    <div key={role} className="flex items-center gap-1">
                      <span className="w-2 h-2 rounded" style={{ background: rc.bg }} />
                      <span className="text-[9px]" style={{ color: 'var(--muted-text)' }}>{zh ? rc.labelZh : rc.label}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {error && (
        <div className="fixed bottom-6 right-6 z-50 flex items-center gap-2 px-4 py-2.5 rounded-xl bg-red-600 text-white text-sm shadow-lg">
          <AlertTriangle size={16} />
          <span className="max-w-xs truncate">{error}</span>
          <button onClick={() => setError('')}><X size={14} /></button>
        </div>
      )}

      <AnimatePresence>
        {blockedDeleteRack && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm" onClick={() => setBlockedDeleteRack(null)}>
            <motion.div initial={{ scale: 0.97, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} exit={{ scale: 0.97, opacity: 0 }} transition={{ duration: 0.15 }} className="w-full max-w-lg rounded-3xl bg-white shadow-2xl border border-black/5 overflow-hidden" onClick={(e) => e.stopPropagation()}>
              <div className="flex items-start gap-3 p-5 border-b border-black/5 bg-red-50">
                <div className="rounded-2xl bg-red-100 p-3 text-red-700"><AlertTriangle size={22} /></div>
                <div>
                  <h3 className="text-lg font-semibold text-red-900">{zh ? '无法删除机柜' : 'Cannot Delete Rack'}</h3>
                  <p className="mt-2 text-sm text-black/70">
                    {zh
                      ? `机柜 ${blockedDeleteRack.rackName || ''} 当前还有 ${blockedDeleteRack.deviceCount} 台已安装设备。请先移除机柜中的设备，然后再删除机柜。`
                      : `Rack ${blockedDeleteRack.rackName || ''} still contains ${blockedDeleteRack.deviceCount} installed devices. Remove those devices before deleting the rack.`}
                  </p>
                </div>
              </div>
              <div className="flex justify-end gap-3 p-5 bg-black/[0.02]">
                <button onClick={() => setBlockedDeleteRack(null)} className="px-4 py-2 rounded-xl border border-black/10 text-sm font-medium text-black/70 hover:bg-black/5 transition-all">
                  {zh ? '知道了' : 'Got it'}
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}

        {confirmDeleteRack && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm" onClick={() => setConfirmDeleteRack(null)}>
            <motion.div initial={{ scale: 0.97, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} exit={{ scale: 0.97, opacity: 0 }} transition={{ duration: 0.15 }} className="w-full max-w-lg rounded-3xl bg-white shadow-2xl border border-black/5 overflow-hidden" onClick={(e) => e.stopPropagation()}>
              <div className="flex items-start gap-3 p-5 border-b border-black/5 bg-red-50">
                <div className="rounded-2xl bg-red-100 p-3 text-red-700"><AlertTriangle size={22} /></div>
                <div>
                  <h3 className="text-lg font-semibold text-red-900">{zh ? '确认删除机柜' : 'Confirm Delete Rack'}</h3>
                  <p className="mt-2 text-sm text-black/70">
                    {zh
                      ? `确认要删除机柜 ${confirmDeleteRack.rackName || ''} 吗？此操作会永久删除该空机柜，无法撤销。`
                      : `Are you sure you want to delete rack ${confirmDeleteRack.rackName || ''}? This will permanently remove the empty rack.`}
                  </p>
                </div>
              </div>
              <div className="flex justify-end gap-3 p-5 bg-black/[0.02]">
                <button onClick={() => setConfirmDeleteRack(null)} className="px-4 py-2 rounded-xl border border-black/10 text-sm font-medium text-black/70 hover:bg-black/5 transition-all">
                  {zh ? '取消' : 'Cancel'}
                </button>
                <button onClick={confirmDeleteRackAction} className="px-4 py-2 rounded-xl bg-red-600 text-white text-sm font-semibold hover:bg-red-700 transition-all">
                  {zh ? '删除机柜' : 'Delete Rack'}
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}

        {confirmRemoveDevice && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm" onClick={() => setConfirmRemoveDevice(null)}>
            <motion.div initial={{ scale: 0.97, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} exit={{ scale: 0.97, opacity: 0 }} transition={{ duration: 0.15 }} className="w-full max-w-lg rounded-3xl bg-white shadow-2xl border border-black/5 overflow-hidden" onClick={(e) => e.stopPropagation()}>
              <div className="flex items-start gap-3 p-5 border-b border-black/5 bg-amber-50">
                <div className="rounded-2xl bg-amber-100 p-3 text-amber-700"><AlertTriangle size={22} /></div>
                <div>
                  <h3 className="text-lg font-semibold text-amber-900">{zh ? '确认设备下架' : 'Confirm Unmount Device'}</h3>
                  <p className="mt-2 text-sm text-black/70">
                    {zh
                      ? `确认要将设备 ${confirmRemoveDevice.deviceName} 从机柜中移除吗？该设备记录将保留。`
                      : `Remove ${confirmRemoveDevice.deviceName} from the rack? The asset record will remain intact.`}
                  </p>
                </div>
              </div>
              <div className="flex justify-end gap-3 p-5 bg-black/[0.02]">
                <button onClick={() => setConfirmRemoveDevice(null)} className="px-4 py-2 rounded-xl border border-black/10 text-sm font-medium text-black/70 hover:bg-black/5 transition-all">
                  {zh ? '取消' : 'Cancel'}
                </button>
                <button onClick={confirmRemoveDeviceAction} className="px-4 py-2 rounded-xl bg-red-600 text-white text-sm font-semibold hover:bg-red-700 transition-all">
                  {zh ? '确认下架' : 'Confirm Unmount'}
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}

        {confirmMoveDevice && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm" onClick={() => setConfirmMoveDevice(null)}>
            <motion.div initial={{ scale: 0.97, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} exit={{ scale: 0.97, opacity: 0 }} transition={{ duration: 0.15 }} className="w-full max-w-lg rounded-3xl bg-white shadow-2xl border border-black/5 overflow-hidden" onClick={(e) => e.stopPropagation()}>
              <div className="flex items-start gap-3 p-5 border-b border-black/5 bg-blue-50">
                <div className="rounded-2xl bg-blue-100 p-3 text-blue-700"><ChevronsUpDown size={22} /></div>
                <div>
                  <h3 className="text-lg font-semibold text-blue-900">{zh ? '确认调整U位' : 'Confirm U-Position Move'}</h3>
                  <p className="mt-2 text-sm text-black/70">
                    {zh
                      ? `确认将设备 "${confirmMoveDevice.deviceName}" 从 U${confirmMoveDevice.oldU}-U${confirmMoveDevice.oldU + confirmMoveDevice.uHeight - 1} 移动至 U${confirmMoveDevice.newU}-U${confirmMoveDevice.newU + confirmMoveDevice.uHeight - 1}？调整后将自动同步更新资产管理中的起始U位信息。`
                      : `Move "${confirmMoveDevice.deviceName}" from U${confirmMoveDevice.oldU}-U${confirmMoveDevice.oldU + confirmMoveDevice.uHeight - 1} to U${confirmMoveDevice.newU}-U${confirmMoveDevice.newU + confirmMoveDevice.uHeight - 1}? The asset record will be updated automatically.`}
                  </p>
                </div>
              </div>
              <div className="flex justify-end gap-3 p-5 bg-black/[0.02]">
                <button onClick={() => setConfirmMoveDevice(null)} className="px-4 py-2 rounded-xl border border-black/10 text-sm font-medium text-black/70 hover:bg-black/5 transition-all">
                  {zh ? '取消' : 'Cancel'}
                </button>
                <button onClick={confirmMoveDeviceAction} className="px-4 py-2 rounded-xl bg-[#00bceb] text-white text-sm font-semibold hover:bg-[#00a5d0] transition-all shadow-sm">
                  {zh ? '确认调整' : 'Confirm Move'}
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* ========== MODAL: Create/Edit Room / Space Plan ========== */}
      <AnimatePresence>
        {showRoomModal && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/30 p-4" onClick={() => setShowRoomModal(false)}>
            <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="nx-form-dialog-surface max-h-[90vh] w-full max-w-md overflow-y-auto rounded-lg border p-5 shadow-lg" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }} onClick={e => e.stopPropagation()}>
              <h3 className="text-base font-bold mb-4" style={{ color: 'var(--heading-text)' }}>
                {editingLocation
                  ? (zh ? '编辑机房 / 空间节点' : 'Edit Room / Space')
                  : (zh ? '新增机房 / 空间平面布局' : 'Create Room / Spatial Plan')}
              </h3>
              <div className="space-y-3 text-sm">
                <div>
                  <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '所属站点' : 'Site'} *</label>
                  <select
                    disabled={Boolean(editingLocation)}
                    value={roomForm.site_id}
                    onChange={e => setRoomForm({ ...roomForm, site_id: e.target.value, parent_id: '' })}
                    className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none disabled:opacity-60"
                    style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                  >
                    <option value="">{zh ? '请选择站点' : 'Select site'}</option>
                    {siteOptions.map(site => <option key={site.id} value={site.id}>{site.site_name || site.site_code}</option>)}
                  </select>
                </div>
                <div className={editingLocation ? '' : 'grid grid-cols-2 gap-3'}>
                  <div>
                    <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '空间类型' : 'Location Type'}</label>
                    <select value={roomForm.location_type} onChange={e => setRoomForm({ ...roomForm, location_type: e.target.value })} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}>
                      <option value="server_room">{zh ? '机房 / 设备间 (server_room)' : 'Server Room'}</option>
                      <option value="building">{zh ? '建筑物 / 车间 (building)' : 'Building'}</option>
                      <option value="floor">{zh ? '楼层 (floor)' : 'Floor'}</option>
                      <option value="telecom_closet">{zh ? '弱电间 (telecom_closet)' : 'Telecom Closet'}</option>
                      <option value="workshop">{zh ? '车间 (workshop)' : 'Workshop'}</option>
                      <option value="zone">{zh ? '区域 (zone)' : 'Zone'}</option>
                      <option value="column">{zh ? '车间立柱 (column)' : 'Workshop Column'}</option>
                      <option value="outdoor">{zh ? '户外点位 (outdoor)' : 'Outdoor / Campus'}</option>
                      <option value="shaft">{zh ? '弱电井 (shaft)' : 'Shaft'}</option>
                      <option value="manhole">{zh ? '人孔/手孔 (manhole)' : 'Manhole'}</option>
                    </select>
                  </div>
                  {!editingLocation && (
                    <div>
                      <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '平面图级别' : 'Plan Kind'}</label>
                      <select value={roomForm.plan_kind} onChange={e => setRoomForm({ ...roomForm, plan_kind: e.target.value as PlanKind })} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}>
                        <option value="room">{zh ? '机房平面 (room)' : 'Room'}</option>
                        <option value="floor">{zh ? '楼层平面 (floor)' : 'Floor'}</option>
                        <option value="campus">{zh ? '园区总图 (campus)' : 'Campus'}</option>
                      </select>
                    </div>
                  )}
                </div>
                <div>
                  <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '上级空间(可选)' : 'Parent Location (optional)'}</label>
                  <select value={roomForm.parent_id} onChange={e => setRoomForm({ ...roomForm, parent_id: e.target.value })} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}>
                    <option value="">{zh ? '无上级(站点根级)' : 'None (site root)'}</option>
                    {locations
                      .filter(loc => (!roomForm.site_id || loc.site_id === roomForm.site_id) && !editingDisallowedParentIds.has(loc.id))
                      .map(loc => (
                        <option key={loc.id} value={loc.id}>{loc.name} ({locationTypeLabel(loc.location_type, zh)})</option>
                      ))}
                  </select>
                </div>
                <div>
                  <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '机房/空间名称' : 'Name'} *</label>
                  <input value={roomForm.name} onChange={e => setRoomForm({ ...roomForm, name: e.target.value })} placeholder={zh ? '如 A1核心机房 / 2号车间' : 'e.g. Hall A1'} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                </div>
                {!editingLocation && (
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '平面宽度 (m)' : 'Width (m)'}</label>
                      <input type="number" min={1} step="0.5" value={roomForm.width_m} onChange={e => setRoomForm({ ...roomForm, width_m: Number(e.target.value) || 1 })} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                    </div>
                    <div>
                      <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '平面纵深 (m)' : 'Depth (m)'}</label>
                      <input type="number" min={1} step="0.5" value={roomForm.depth_m} onChange={e => setRoomForm({ ...roomForm, depth_m: Number(e.target.value) || 1 })} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                    </div>
                  </div>
                )}
                {roomFormError && <p className="text-xs text-red-500">{roomFormError}</p>}
              </div>
              <div className="flex justify-end gap-2 mt-5">
                <button type="button" onClick={() => { setShowRoomModal(false); setEditingLocation(null); }} className="px-4 py-1.5 rounded-lg text-xs font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '取消' : 'Cancel'}</button>
                <button type="button" disabled={roomSaving} onClick={() => void saveRoomOrLocation()} className="nx-dialog-action-primary rounded-md border px-4 py-2 text-sm font-medium transition-colors disabled:opacity-50">
                  {roomSaving
                    ? (zh ? '保存中…' : 'Saving…')
                    : editingLocation
                      ? (zh ? '保存修改' : 'Save Changes')
                      : (zh ? '创建并进入 2D 布局' : 'Create & Open 2D Layout')}
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}

        {confirmDeleteLocation && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/30 p-4" onClick={() => { if (!deletingLocation) setConfirmDeleteLocation(null); }}>
            <motion.div initial={{ scale: 0.97, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} exit={{ scale: 0.97, opacity: 0 }} transition={{ duration: 0.15 }} className="w-full max-w-md overflow-hidden rounded-2xl border shadow-2xl" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }} onClick={(e) => e.stopPropagation()}>
              <div className="flex items-start gap-3 border-b p-5" style={{ borderColor: 'var(--card-border)' }}>
                <div className="rounded-xl bg-rose-500/15 p-2.5 text-rose-600"><AlertTriangle size={20} /></div>
                <div>
                  <h3 className="text-base font-semibold" style={{ color: 'var(--heading-text)' }}>
                    {zh ? '确认删除空间节点' : 'Confirm Delete Space'}
                  </h3>
                  <p className="mt-1.5 text-xs leading-relaxed" style={{ color: 'var(--body-text)' }}>
                    {zh
                      ? `确认删除「${confirmDeleteLocation.name}」吗？仅支持删除不含下级节点、已绑定机柜及非空 2D 平面图元的空机房。`
                      : `Delete "${confirmDeleteLocation.name}"? Only empty rooms without child locations, racks, or 2D items can be deleted.`}
                  </p>
                  {deleteLocationError && (
                    <p className="mt-2 rounded-lg bg-rose-500/10 px-2.5 py-1.5 text-xs font-medium text-rose-600 dark:text-rose-400">
                      {deleteLocationError}
                    </p>
                  )}
                </div>
              </div>
              <div className="flex justify-end gap-2 px-5 py-3.5" style={{ background: 'var(--app-hover-bg)' }}>
                <button
                  type="button"
                  disabled={deletingLocation}
                  onClick={() => setConfirmDeleteLocation(null)}
                  className="rounded-lg border px-3.5 py-1.5 text-xs font-medium"
                  style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                >
                  {zh ? '取消' : 'Cancel'}
                </button>
                <button
                  type="button"
                  disabled={deletingLocation}
                  onClick={() => void confirmDeleteLocationAction()}
                  className="rounded-lg bg-rose-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                >
                  {deletingLocation ? (zh ? '删除中…' : 'Deleting…') : (zh ? '确认删除' : 'Delete')}
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* ========== MODAL: Create/Edit Rack ========== */}
      <AnimatePresence>
        {showRackModal && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/30 p-4" onClick={() => setShowRackModal(false)}>
            <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="nx-form-dialog-surface max-h-[90vh] w-full max-w-md overflow-y-auto rounded-lg border p-5 shadow-lg" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }} onClick={e => e.stopPropagation()}>
              <h3 className="text-base font-bold mb-4" style={{ color: 'var(--heading-text)' }}>
                {editingRack ? (zh ? '编辑机柜' : 'Edit Rack') : (zh ? '新建机柜' : 'New Rack')}
              </h3>
              <div className="space-y-3">
                <div>
                  <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '机柜名称' : 'Name'} *</label>
                  <input value={rackForm.name} onChange={e => setRackForm({ ...rackForm, name: e.target.value })} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} placeholder="A-01" />
                </div>
                <div>
                  <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '机柜类型模板' : 'Rack Type Template'}</label>
                  <select
                    value={rackForm.rack_type_id}
                    onChange={e => applyRackTypeToForm(e.target.value)}
                    className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30"
                    style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                  >
                    <option value="">{zh ? '不使用模板 / 自定义' : 'Custom / No template'}</option>
                    {rackTypes.map(rt => (
                      <option key={rt.id} value={rt.id}>
                        {rt.name} · {rt.total_u}U{rt.width_mm || rt.depth_mm ? ` · ${rt.width_mm || '-'}x${rt.depth_mm || '-'}mm` : ''}
                      </option>
                    ))}
                  </select>
                  <p className="text-[10px] mt-0.5" style={{ color: 'var(--muted-text)' }}>
                    {zh ? '选择模板会自动填充规格，保存前仍可覆盖。' : 'Selecting a template pre-fills specs; you can still override them.'}
                  </p>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '站点' : 'Site'} *</label>
                    <select
                      value={rackForm.site_id}
                      onChange={e => {
                        const nextSiteId = e.target.value;
                        const currentLoc = rackForm.location_id ? locationById.get(rackForm.location_id) : undefined;
                        const keepLoc = Boolean(currentLoc && (!nextSiteId || currentLoc.site_id === nextSiteId));
                        setRackForm({
                          ...rackForm,
                          site_id: nextSiteId,
                          location_id: keepLoc ? rackForm.location_id : '',
                          ...(keepLoc ? {} : { room: '', floor: '' }),
                        });
                      }}
                      className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30"
                      style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                    >
                      <option value="">{zh ? '请选择站点' : 'Select site'}</option>
                      {siteOptions.map(site => <option key={site.id} value={site.id}>{site.site_name || site.site_code}</option>)}
                    </select>
                  </div>
                  <div>
                    <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '所属空间/立柱/设备间' : 'Spatial Location'}</label>
                    <select value={rackForm.location_id} onChange={e => setRackForm({ ...rackForm, location_id: e.target.value })} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}>
                      <option value="">{zh ? '不指定(沿用传统楼层/机房)' : 'None (legacy floor/room)'}</option>
                      {locations
                        .filter(loc => !rackForm.site_id || loc.site_id === rackForm.site_id)
                        .map(loc => <option key={loc.id} value={loc.id}>{loc.name} ({loc.location_type})</option>)}
                    </select>
                  </div>
                  <div>
                    <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '机柜安装形态' : 'Mount Form'}</label>
                    <select value={rackForm.mount_form} onChange={e => setRackForm({ ...rackForm, mount_form: e.target.value })} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}>
                      <option value="floor_standing">{zh ? '落地机柜' : 'Floor standing'}</option>
                      <option value="wall_mount">{zh ? '壁挂机柜' : 'Wall mount'}</option>
                      <option value="pillar_mount">{zh ? '车间抱柱机柜' : 'Pillar mount'}</option>
                      <option value="outdoor_cabinet">{zh ? '户外机柜' : 'Outdoor cabinet'}</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '防护等级 (IP)' : 'IP Rating'}</label>
                    <input value={rackForm.ip_rating} onChange={e => setRackForm({ ...rackForm, ip_rating: e.target.value })} placeholder="IP54 / IP65" className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                  </div>
                  <div>
                    <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '楼层' : 'Floor'}</label>
                    <input value={rackForm.floor} onChange={e => setRackForm({ ...rackForm, floor: e.target.value })} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} placeholder={zh ? '例如 3F' : 'e.g. 3F'} />
                  </div>
                  <div>
                    <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '机房' : 'Room'}</label>
                    <input value={rackForm.room} onChange={e => setRackForm({ ...rackForm, room: e.target.value })} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '列' : 'Row'}</label>
                    <input value={rackForm.row} onChange={e => setRackForm({ ...rackForm, row: e.target.value })} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                  </div>
                  <div>
                    <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '总U位' : 'Total U'}</label>
                    <input type="number" min={1} max={60} value={rackForm.total_u ?? ''} onChange={e => {
                      const val = e.target.value;
                      setRackForm({ ...rackForm, total_u: val === '' ? '' as any : (parseInt(val) || 0) });
                    }} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                  </div>
                  <div>
                    <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '最大功率 (W)' : 'Max Power (W)'}</label>
                    <input type="number" min={0} value={rackForm.power_capacity_watts ?? ''} onChange={e => {
                      const val = e.target.value;
                      setRackForm({ ...rackForm, power_capacity_watts: val === '' ? '' as any : (parseInt(val) || 0) });
                    }} placeholder="e.g. 6000" className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                    <p className="text-[10px] mt-0.5" style={{ color: 'var(--muted-text)' }}>{zh ? '机柜 PDU 最大承载功率，0 表示不限制' : 'PDU capacity, 0 = unlimited'}</p>
                  </div>
                  <div>
                    <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '上架安装策略' : 'Placement Strategy'}</label>
                    <select
                      value={rackForm.placement_strategy || 'bottom_first'}
                      onChange={e => setRackForm({ ...rackForm, placement_strategy: e.target.value })}
                      className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30"
                      style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                    >
                      <option value="bottom_first">{zh ? '底部优先 (Bottom First)' : 'Bottom First'}</option>
                      <option value="top_first">{zh ? '顶部优先 (Top First)' : 'Top First'}</option>
                    </select>
                    <p className="text-[10px] mt-0.5" style={{ color: 'var(--muted-text)' }}>{zh ? '推荐空闲U位时的搜索方向' : 'Recommendation search direction'}</p>
                  </div>
                </div>
                <div>
                  <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '备注' : 'Description'}</label>
                  <div className="mb-3 grid grid-cols-2 gap-3">
                    <input aria-label="rack width mm" type="number" min={0} value={rackForm.width_mm ?? ''} onChange={e => {
                      const val = e.target.value;
                      setRackForm({ ...rackForm, width_mm: val === '' ? '' as any : (parseInt(val) || 0) });
                    }} placeholder={zh ? '宽度(mm)' : 'Width (mm)'} className="w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                    <input aria-label="rack depth mm" type="number" min={0} value={rackForm.depth_mm ?? ''} onChange={e => {
                      const val = e.target.value;
                      setRackForm({ ...rackForm, depth_mm: val === '' ? '' as any : (parseInt(val) || 0) });
                    }} placeholder={zh ? '深度(mm)' : 'Depth (mm)'} className="w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                    <input aria-label="rack max weight kg" type="number" min={0} value={rackForm.max_weight_kg ?? ''} onChange={e => {
                      const val = e.target.value;
                      setRackForm({ ...rackForm, max_weight_kg: val === '' ? '' as any : (parseInt(val) || 0) });
                    }} placeholder={zh ? '最大承重(kg)' : 'Max Weight (kg)'} className="w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                    <select
                      aria-label="rack front rear mount"
                      value={rackForm.allow_front_rear_mount ? 'true' : 'false'}
                      onChange={e => setRackForm({ ...rackForm, allow_front_rear_mount: e.target.value === 'true' })}
                      className="w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30"
                      style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                    >
                      <option value="true">{zh ? '允许正反面' : 'Front/Rear allowed'}</option>
                      <option value="false">{zh ? '仅单面' : 'Single side only'}</option>
                    </select>
                  </div>
                  <textarea value={rackForm.description} onChange={e => setRackForm({ ...rackForm, description: e.target.value })} rows={2} className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none resize-none focus:ring-2 ring-cyan-500/30" style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }} />
                </div>
              </div>
              {formError && <p className="text-xs text-red-500 mt-2">{formError}</p>}
              <div className="flex justify-end gap-2 mt-5">
                <button onClick={() => setShowRackModal(false)} className="px-4 py-1.5 rounded-lg text-xs font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '取消' : 'Cancel'}</button>
                <button onClick={saveRack} className="nx-dialog-action-primary rounded-md border px-4 py-2 text-sm font-medium transition-colors">{zh ? '保存' : 'Save'}</button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* ========== MODAL: Install Device ========== */}
      <AnimatePresence>
        {showDeviceModal && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/30 p-4" onClick={closeInstallModal}>
            <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="nx-form-dialog-surface max-h-[90vh] w-full max-w-xl overflow-y-auto rounded-lg border p-5 shadow-lg" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }} onClick={e => e.stopPropagation()}>
              <h3 className="text-base font-bold mb-4" style={{ color: 'var(--heading-text)' }}>
                {zh ? '设备上架到机柜' : 'Mount Device to Rack'}
              </h3>

              <div className="space-y-4 max-h-[70vh] overflow-y-auto">
                <div>
                  <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '搜索设备（名称或SN号）' : 'Search Device (Name or SN)'} *</label>
                  <div className="relative mt-1">
                    <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2" style={{ color: 'var(--muted-text)' }} />
                    <input
                      value={assetSearch}
                      onChange={e => setAssetSearch(e.target.value)}
                      placeholder={zh ? '输入设备名称或SN号...' : 'Enter device name or SN...'}
                      className="w-full pl-9 pr-3 py-2 text-sm rounded-lg outline-none focus:ring-2 ring-cyan-500/30"
                      style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                      autoComplete="off"
                    />
                  </div>
                  {!assetSearch.trim() && assetTotal > INSTALL_ASSET_PAGE_SIZE && (
                    <p className="mt-1.5 text-[10px] leading-snug" style={{ color: 'var(--muted-text)' }}>
                      {zh
                        ? `资产库共 ${assetTotal} 台，当前每页 ${INSTALL_ASSET_PAGE_SIZE} 条；可点「加载更多」或输入关键字筛选。`
                        : `${assetTotal} assets; listing ${INSTALL_ASSET_PAGE_SIZE} per page. Use “Load more” or type to filter.`}
                    </p>
                  )}
                </div>

                <div>
                  {assetsLoading ? (
                    <div className="p-3 text-center text-[11px]" style={{ color: 'var(--muted-text)' }}>{zh ? '加载中...' : 'Loading...'}</div>
                  ) : availableAssets.length === 0 ? (
                    <div className="p-3 text-center text-[11px]" style={{ color: 'var(--muted-text)' }}>
                      {assets.length > 0
                        ? (zh ? '已加载的设备均已在机柜中上架' : 'All loaded devices are already installed in racks')
                        : assetSearch.trim()
                          ? (zh ? '未找到匹配的设备' : 'No devices match your search')
                          : (zh ? '资产库中无可用设备' : 'No devices available in asset library')}
                    </div>
                  ) : (
                    <div className="max-h-56 overflow-y-auto rounded-lg border" style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}>
                      {availableAssets.map(a => (
                        <button
                          key={a.id}
                          onClick={() => {
                            handleAssetSelect(a);
                            setAssetSearch('');
                          }}
                          className={`w-full text-left p-3 border-b transition-colors hover:opacity-80 ${
                            selectedAsset?.id === a.id ? 'bg-cyan-500/20' : ''
                          }`}
                          style={{ borderColor: 'var(--card-border)' }}
                        >
                          <div className="font-semibold text-[11px]">{a.hostname || a.asset_tag}</div>
                          <div className="text-[10px] mt-0.5" style={{ color: 'var(--muted-text)' }}>
                            {a.vendor} {a.model} • SN: {a.serial_number || '—'}
                          </div>
                        </button>
                      ))}
                    </div>
                  )}
                  {assets.length > 0 && (
                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[10px]" style={{ color: 'var(--muted-text)' }}>
                      <span>
                        {zh
                          ? `未上架可用 ${availableAssets.length} 台 (共已加载 ${assets.length} / ${assetTotal} 台)`
                          : `Available ${availableAssets.length} (Loaded ${assets.length} / ${assetTotal})`}
                      </span>
                      {installAssetsCanLoadMore && (
                        <button
                          type="button"
                          disabled={assetsLoading}
                          onClick={() => fetchInstallAssets(assetSearch, assetPage + 1, true)}
                          className="px-2.5 py-1 rounded-lg text-[11px] font-medium border transition-opacity disabled:opacity-50"
                          style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                        >
                          {assetsLoading ? (zh ? '加载中…' : 'Loading…') : (zh ? '加载更多' : 'Load more')}
                        </button>
                      )}
                    </div>
                  )}
                </div>

                {selectedAsset && (
                  <div className="rounded-lg p-4" style={{ background: 'var(--app-hover-bg)', border: '2px solid var(--card-border)' }}>
                    <div className="text-sm font-bold mb-3" style={{ color: 'var(--heading-text)' }}>
                      {zh ? '✓ 已选择设备信息' : '✓ Selected Device Information'}
                    </div>
                    <div className="space-y-2">
                      <div className="grid grid-cols-2 gap-3 text-[11px]">
                        <div>
                          <span style={{ color: 'var(--muted-text)' }}>{zh ? '设备名称' : 'Device Name'}:</span>
                          <div style={{ color: 'var(--body-text)', fontWeight: 600 }}>{selectedAsset.hostname || selectedAsset.asset_tag}</div>
                        </div>
                        <div>
                          <span style={{ color: 'var(--muted-text)' }}>{zh ? '序列号' : 'Serial No'}:</span>
                          <div style={{ color: 'var(--body-text)', fontWeight: 600, fontFamily: 'monospace' }}>{selectedAsset.serial_number || '—'}</div>
                        </div>
                        <div>
                          <span style={{ color: 'var(--muted-text)' }}>{zh ? '制造商' : 'Vendor'}:</span>
                          <div style={{ color: 'var(--body-text)', fontWeight: 600 }}>{selectedAsset.vendor}</div>
                        </div>
                        <div>
                          <span style={{ color: 'var(--muted-text)' }}>{zh ? '型号' : 'Model'}:</span>
                          <div style={{ color: 'var(--body-text)', fontWeight: 600 }}>{selectedAsset.model}</div>
                        </div>
                        <div>
                          <span style={{ color: 'var(--muted-text)' }}>{zh ? '状态' : 'Status'}:</span>
                          <div style={{ color: 'var(--body-text)', fontWeight: 600 }}>
                            {selectedAsset.status === 'active' ? (zh ? '在用' : 'In Use') :
                             selectedAsset.status === 'in_storage' ? (zh ? '库存中' : 'In Storage') :
                             selectedAsset.status === 'maintenance' ? (zh ? '维护中' : 'Maintenance') :
                             selectedAsset.status === 'inactive' ? (zh ? '闲置' : 'Idle') : selectedAsset.status}
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                )}

                {selectedAsset && (
                  <div className="space-y-3 pt-2 border-t" style={{ borderColor: 'var(--card-border)' }}>
                    <div className="text-sm font-bold" style={{ color: 'var(--heading-text)' }}>
                      {zh ? '部署配置' : 'Deployment Configuration'}
                    </div>

                    <div>
                      <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '设备名称' : 'Device Name'} *</label>
                      <input
                        value={deviceForm.name}
                        onChange={e => setDeviceForm({ ...deviceForm, name: e.target.value })}
                        className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30"
                        style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                      />
                    </div>

                    <div>
                      <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '设备型号' : 'Device Type'} *</label>
                      <select
                        value={deviceForm.device_type_id}
                        onChange={e => {
                          const device_type_id = e.target.value;
                          const selectedType = deviceTypes.find(dt => dt.id === device_type_id);
                          const mount_kind = selectedType?.default_mount_kind || 'u_mount';
                          const position = defaultPositionForMountKind(mount_kind);
                          const start_u = mount_kind === 'u_mount'
                            ? resolveStartUForInstall(device_type_id, position)
                            : 1;
                          setDeviceForm({ ...deviceForm, device_type_id, mount_kind, position, start_u });
                        }}
                        className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30"
                        style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                      >
                        <option value="" disabled>{zh ? '选择设备型号' : 'Select device type'}</option>
                        {deviceTypes.map(dt => (
                          <option key={dt.id} value={dt.id}>{dt.vendor} {dt.model} ({dt.u_height}U - {deviceRoleLabel(dt.device_role, zh ? 'zh' : 'en')})</option>
                        ))}
                      </select>
                      {selectedAsset && !deviceForm.device_type_id && deviceTypes.length > 0 && (
                        <p className="mt-1.5 text-[10px] leading-snug text-amber-600 dark:text-amber-400">
                          {zh
                            ? '未根据厂商/型号自动匹配机柜设备类型，请手动选择；若列表中无对应型号，请先在「设备型号」中新增。'
                            : 'No device type matched this asset’s vendor/model — pick one manually, or add a device type first.'}
                        </p>
                      )}
                    </div>

                    <div className="grid grid-cols-4 gap-3">
                      <div>
                        <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '安装方式' : 'Mount kind'}</label>
                        <select
                          value={deviceForm.mount_kind}
                          onChange={e => {
                            const mount_kind = e.target.value;
                            const position = defaultPositionForMountKind(mount_kind);
                            const start_u = mount_kind === 'u_mount'
                              ? resolveStartUForInstall(deviceForm.device_type_id, position)
                              : 1;
                            setDeviceForm({ ...deviceForm, mount_kind, position, start_u });
                          }}
                          className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30"
                          style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                        >
                          <option value="u_mount">{zh ? '标准 U 位' : 'Standard U'}</option>
                          <option value="zero_u">0U</option>
                          <option value="side_mount">{zh ? '侧挂' : 'Side mount'}</option>
                          <option value="floor">{zh ? '落地' : 'Floor-standing'}</option>
                          <option value="unknown">{zh ? '待确认' : 'Unknown'}</option>
                        </select>
                      </div>
                      <div>
                        <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '起始U位' : 'Start U'}{deviceForm.mount_kind === 'u_mount' ? ' *' : ''}</label>
                        <input
                          type="number"
                          min={1}
                          max={layout?.total_u || 60}
                          value={deviceForm.start_u}
                          onChange={e => setDeviceForm({ ...deviceForm, start_u: parseInt(e.target.value) || 1 })}
                          disabled={deviceForm.mount_kind !== 'u_mount'}
                          className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30"
                          style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                        />
                      </div>
                      <div>
                        <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '位置' : 'Position'}</label>
                        <select
                          value={deviceForm.position}
                          onChange={e => {
                            const position = e.target.value;
                            const start_u = deviceForm.mount_kind === 'u_mount'
                              ? resolveStartUForInstall(deviceForm.device_type_id, position)
                              : deviceForm.start_u;
                            setDeviceForm({ ...deviceForm, position, start_u });
                          }}
                          className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30"
                          style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                        >
                          <option value="front">{zh ? '前面板' : 'Front'}</option>
                          <option value="rear">{zh ? '后面板' : 'Rear'}</option>
                          <option value="full_depth">{zh ? '全深度' : 'Full depth'}</option>
                          <option value="left_side">{zh ? '左侧挂' : 'Left side'}</option>
                          <option value="right_side">{zh ? '右侧挂' : 'Right side'}</option>
                          <option value="unknown">{zh ? '待确认' : 'Unknown'}</option>
                        </select>
                      </div>
                      <div>
                        <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '状态' : 'Status'}</label>
                        <select
                          value={deviceForm.status}
                          onChange={e => setDeviceForm({ ...deviceForm, status: e.target.value })}
                          className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30"
                          style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                        >
                          <option value="active">{zh ? '在线' : 'Active'}</option>
                          <option value="offline">{zh ? '离线' : 'Offline'}</option>
                          <option value="planned">{zh ? '规划中' : 'Planned'}</option>
                        </select>
                      </div>
                    </div>
                    {deviceForm.mount_kind !== 'u_mount' && (
                      <div>
                        <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>
                          {zh ? '位置说明' : 'Location note'}{deviceForm.mount_kind === 'floor' ? ' *' : ''}
                        </label>
                        <input
                          value={deviceForm.location_note}
                          onChange={e => setDeviceForm({ ...deviceForm, location_note: e.target.value })}
                          placeholder={zh ? '例如：机柜底部左侧 / 后门 PDU 导轨' : 'e.g. lower-left floor area / rear-door PDU rail'}
                          className="mt-1 w-full rounded-lg px-3 py-2 text-sm outline-none focus:ring-2 ring-cyan-500/30"
                          style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
                        />
                        <p className="mt-1 text-[10px] text-amber-600 dark:text-amber-400">
                          {zh ? '非标准 U 位不会占用 U 容量，也不会被强行绘制到 U1。' : 'Non-U equipment does not consume U capacity or get coerced into U1.'}
                        </p>
                      </div>
                    )}
                  </div>
                )}

                {formError && <p className="text-xs text-red-500 mt-2">{formError}</p>}
              </div>

              <div className="flex justify-end gap-2 mt-6 pt-4 border-t" style={{ borderColor: 'var(--card-border)' }}>
                {selectedAsset && (
                  <button
                    onClick={() => {
                      setFormError('');
                      setSelectedAsset(null);
                      setAssetSearch('');
                      setDeviceForm({ name: '', device_type_id: '', start_u: 1, mount_kind: 'u_mount', position: 'front', location_note: '', status: 'active', serial_number: '', asset_id: '' });
                    }}
                    className="px-4 py-1.5 rounded-lg text-xs font-medium"
                    style={{ color: 'var(--muted-text)' }}
                  >
                    {zh ? '重新选择' : 'Reselect'}
                  </button>
                )}
                <button
                  onClick={closeInstallModal}
                  className="px-4 py-1.5 rounded-lg text-xs font-medium"
                  style={{ color: 'var(--muted-text)' }}
                >
                  {zh ? '取消' : 'Cancel'}
                </button>
                <button
                  onClick={saveDevice}
                  disabled={!selectedAsset}
                  className="nx-dialog-action-primary rounded-md border px-4 py-2 text-sm font-medium transition-colors disabled:opacity-50"
                  style={{
                    background: selectedAsset ? 'rgb(37, 99, 235)' : 'rgb(156, 163, 175)',
                    cursor: selectedAsset ? 'pointer' : 'not-allowed',
                  }}
                >
                  {zh ? '确认安装' : 'Confirm Install'}
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
      </div>
    </div>
  );
};

export default RackManagementTab;
