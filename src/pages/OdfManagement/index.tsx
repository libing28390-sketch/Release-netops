import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  ChevronRight,
  Download,
  Grid2x2,
  Layers,
  Link2,
  List,
  MapPin,
  MoreHorizontal,
  Pencil,
  Plus,
  Route,
  Search,
  Trash2,
  X,
} from 'lucide-react';
import Pagination from '../../components/Pagination';
import { API } from '../RackManagement/constants';
import { authHeaders } from '../RackManagement/helpers';
import { OpticalPathTracePanel } from './OpticalPathTracePanel';
import {
  DeviceOption,
  InterfaceOption,
} from './SearchablePickers';
import {
  OdfAllocationStatus,
  OdfApiError,
  OdfFrameSummary,
  OdfPortRecord,
  OdfStats,
  OdfTraySummary,
  aggregateFramesStats,
  extractOdfApiError,
  getDisplaySiteName,
  getFrameAvailableCores,
  groupTraceHits,
  resolvePortState,
  sortOdfTraysForRackView,
} from './odfUtils';
import { OdfResourceTree, type OdfWorkspaceView } from './OdfResourceTree';
import { OdfFrameOverview } from './OdfFrameOverview';
import { OdfTrayPortMatrix } from './OdfTrayPortMatrix';
import { PortDetailDrawer, PortEditFormState } from './PortDetailDrawer';
import { SafeDeleteFrameModal } from './SafeDeleteFrameModal';
import { buildDcimOdfPath, type DcimOdfTab } from '../../domain/dcimRoutes';

export type { OdfTraySummary, OdfPortRecord, OdfFrameSummary };

export interface OdfManagementProps {
  language: 'zh' | 'en';
  initialFrameId?: string;
  initialPanelId?: string;
  initialTab?: DcimOdfTab;
  initialSiteId?: string;
  onNavigateDcim?: (path: string) => void;
}

interface SiteOption {
  id: string;
  site_code: string;
  site_name: string;
}

async function apiJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...authHeaders(), ...(init?.headers || {}) },
  });
  const payload = await res.json().catch(() => ({}));
  if (!res.ok || payload?.success === false) {
    throw extractOdfApiError(res.status, payload);
  }
  return (payload?.data !== undefined ? payload.data : payload) as T;
}

const CAPACITY_PRESETS = [
  { label: '144 芯 (6×24)', trays: 6, perTray: 24, model: 'GPX147-144F' },
  { label: '288 芯 (12×24)', trays: 12, perTray: 24, model: 'GPX147-288F' },
  { label: '576 芯 (12×48)', trays: 12, perTray: 48, model: 'GPX147-576F' },
  { label: '720 芯 (15×48)', trays: 15, perTray: 48, model: 'GPX147-720F' },
];

const ALLOCATION_META: Record<
  OdfAllocationStatus,
  {
    zh: string;
    en: string;
    dot: string;
    badge: string;
  }
> = {
  occupied: {
    zh: '已占用',
    en: 'Occupied',
    dot: 'bg-blue-500',
    badge: 'border-blue-500/40 bg-blue-500/10 text-blue-700 dark:text-blue-300',
  },
  reserved: {
    zh: '预留',
    en: 'Reserved',
    dot: 'bg-amber-500',
    badge: 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300',
  },
  idle: {
    zh: '空闲',
    en: 'Idle',
    dot: 'bg-slate-400',
    badge: 'border-slate-300 dark:border-slate-600 bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300',
  },
};

function buildPortForm(port: OdfPortRecord, activeTray: OdfTraySummary | null): PortEditFormState {
  const resolved = resolvePortState(port);
  return {
    allocation_status: resolved.allocation === 'idle' ? 'occupied' : resolved.allocation,
    is_fault: resolved.hasFault,
    fault_reason: resolved.faultReason,
    fiber_type: port.fiber_type || activeTray?.fiber_mode || 'OS2',
    connector_type: port.connector_type || activeTray?.connector_type || 'LC/UPC',
    a_device_id: port.a_device_id || '',
    a_device_name: port.a_device_name || '',
    a_interface_name: port.a_interface_name || '',
    a_rack_name: port.a_rack_name || '',
    z_endpoint_type: port.z_endpoint_type || 'device',
    z_device_id: port.z_device_id || '',
    z_device_name: port.z_device_name || '',
    z_interface_name: port.z_interface_name || '',
    z_odf_frame_id: port.z_odf_frame_id || '',
    z_odf_port_code: port.z_odf_port_code || '',
    z_peer_label: port.z_peer_label || '',
    cable_tag: port.cable_tag || '',
    circuit_id: port.circuit_id || '',
    attenuation_db: port.attenuation_db != null ? String(port.attenuation_db) : '',
    remarks: port.remarks || '',
    pair_next: resolved.allocation === 'idle' && port.port_no % 2 === 1,
  };
}

function resolveInitialWorkspaceView(
  initialTab?: DcimOdfTab,
  initialPanelId?: string,
): OdfWorkspaceView {
  if (initialTab === 'cables' || initialTab === 'trace') return 'trace';
  if (initialTab === 'jumpers') return 'ledger';
  if (initialPanelId) return 'tray-matrix';
  return 'frame-overview';
}

const OdfManagementTab: React.FC<OdfManagementProps> = ({
  language,
  initialFrameId,
  initialPanelId,
  initialTab,
  initialSiteId,
  onNavigateDcim,
}) => {
  const zh = language === 'zh';

  const [frames, setFrames] = useState<OdfFrameSummary[]>([]);
  const [stats, setStats] = useState<OdfStats | null>(null);
  const [sites, setSites] = useState<SiteOption[]>([]);
  const [devices, setDevices] = useState<DeviceOption[]>([]);
  const [siteFilter, setSiteFilter] = useState(initialSiteId || '');
  const [keyword, setKeyword] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  // P0-01 / P0-03: Collapsible unified resource tree & light-default port matrix theme
  const [treeCollapsed, setTreeCollapsed] = useState(false);
  const [matrixTheme, setMatrixTheme] = useState<'light' | 'dark'>('light');

  // Header More menu & Safe Delete confirmation modal
  const [headerMenuOpen, setHeaderMenuOpen] = useState(false);
  const [deletingFrame, setDeletingFrame] = useState<OdfFrameSummary | null>(null);
  const [deleteInFlight, setDeleteInFlight] = useState(false);
  const [deleteError, setDeleteError] = useState<OdfApiError | Error | null>(null);

  const [selectedFrameId, setSelectedFrameId] = useState(() => {
    if (initialFrameId) return initialFrameId;
    try {
      return new URLSearchParams(window.location.search).get('frameId') || '';
    } catch {
      return '';
    }
  });
  const [frameDetail, setFrameDetail] = useState<OdfFrameSummary | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  // P0-02: Default workspace view is 'frame-overview' (整架视图)
  const [activeView, setActiveView] = useState<OdfWorkspaceView>(() =>
    resolveInitialWorkspaceView(initialTab, initialPanelId),
  );
  const [selectedTrayNo, setSelectedTrayNo] = useState<number | null>(null);

  // Ledger state
  const [ledgerQuery, setLedgerQuery] = useState('');
  const [ledgerStatusFilter, setLedgerStatusFilter] = useState<'all' | 'occupied' | 'reserved' | 'fault'>('all');
  const [ledgerPage, setLedgerPage] = useState(1);
  const [ledgerPageSize, setLedgerPageSize] = useState(20);

  // Context-preserving scroll & async race guards
  const workspaceScrollRef = useRef<HTMLDivElement | null>(null);
  const overviewScrollTopRef = useRef<number>(0);
  const detailRequestIdRef = useRef<number>(0);
  const pendingTraceTargetRef = useRef<OdfPortRecord | null>(null);
  const lastAppliedPanelIdRef = useRef<string | undefined>(undefined);
  const traceBoxRef = useRef<HTMLDivElement | null>(null);

  // Global optical trace search & multi-match disambiguation popover
  const [traceQuery, setTraceQuery] = useState('');
  const [traceResults, setTraceResults] = useState<OdfPortRecord[]>([]);
  const [traceSearched, setTraceSearched] = useState(false);
  const [tracing, setTracing] = useState(false);
  const [tracePopoverOpen, setTracePopoverOpen] = useState(false);

  // Bidirectional ODF optical path-trace modal state (GET /api/odf/path-trace)
  const [pathTraceOpen, setPathTraceOpen] = useState(false);
  const [pathTraceLoading, setPathTraceLoading] = useState(false);
  const [pathTraceError, setPathTraceError] = useState('');
  const [pathTraceDirection, setPathTraceDirection] = useState<'both' | 'a_to_z' | 'z_to_a'>('both');
  const [pathTraceTarget, setPathTraceTarget] = useState<{ frameId: string; portCode: string } | null>(null);
  const [pathTraceData, setPathTraceData] = useState<{
    start?: { frame_id: string; frame_name: string; frame_code: string; port_code: string };
    direction?: string;
    path_status?: 'complete' | 'incomplete' | 'disconnected' | 'loop' | 'limit';
    hop_count?: number;
    total_attenuation_db?: number | null;
    hops?: Array<Record<string, any>>;
    warnings?: Array<{ code?: string; message?: string; frame_id?: string; port_code?: string }>;
  } | null>(null);

  // P0-04: On-demand Port Detail Drawer — closed (null) by default
  const [selectedPort, setSelectedPort] = useState<OdfPortRecord | null>(null);
  const [drawerMode, setDrawerMode] = useState<'view' | 'edit'>('view');
  const [portForm, setPortForm] = useState<PortEditFormState>({
    allocation_status: 'occupied',
    is_fault: false,
    fault_reason: '',
    fiber_type: 'OS2',
    connector_type: 'LC/UPC',
    a_device_id: '',
    a_device_name: '',
    a_interface_name: '',
    a_rack_name: '',
    z_endpoint_type: 'device',
    z_device_id: '',
    z_device_name: '',
    z_interface_name: '',
    z_odf_frame_id: '',
    z_odf_port_code: '',
    z_peer_label: '',
    cable_tag: '',
    circuit_id: '',
    attenuation_db: '',
    remarks: '',
    pair_next: true,
  });
  const [aInterfaces, setAInterfaces] = useState<InterfaceOption[]>([]);
  const [zInterfaces, setZInterfaces] = useState<InterfaceOption[]>([]);
  const [loadingAInterfaces, setLoadingAInterfaces] = useState(false);
  const [loadingZInterfaces, setLoadingZInterfaces] = useState(false);
  const [savingPort, setSavingPort] = useState(false);

  // Create / Edit ODF Frame modal
  const [showFrameModal, setShowFrameModal] = useState(false);
  const [editingFrame, setEditingFrame] = useState<OdfFrameSummary | null>(null);
  const [frameForm, setFrameForm] = useState({
    name: '',
    frame_code: '',
    site_id: '',
    vendor: 'Huawei',
    model: 'GPX147-576F',
    floor: '',
    room: '',
    row: '',
    tray_count: 12,
    ports_per_tray: 48,
    connector_type: 'LC/UPC',
    fiber_mode: 'mixed',
    remarks: '',
  });
  const [savingFrame, setSavingFrame] = useState(false);

  // Tray inline editor modal
  const [editingTray, setEditingTray] = useState<OdfTraySummary | null>(null);
  const [trayForm, setTrayForm] = useState({ label: '', fiber_mode: 'OS2', connector_type: 'LC/UPC' });

  // Close header More menu on outside click or Escape
  useEffect(() => {
    if (!headerMenuOpen) return;
    const onDocClick = () => setHeaderMenuOpen(false);
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setHeaderMenuOpen(false);
    };
    document.addEventListener('click', onDocClick);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('click', onDocClick);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [headerMenuOpen]);

  // Close global trace popover on outside click or Escape (when drawer isn't handling Escape)
  useEffect(() => {
    if (!tracePopoverOpen) return;
    const onMouseDown = (e: MouseEvent) => {
      if (traceBoxRef.current && !traceBoxRef.current.contains(e.target as Node)) {
        setTracePopoverOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !selectedPort) {
        setTracePopoverOpen(false);
      }
    };
    document.addEventListener('mousedown', onMouseDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onMouseDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [tracePopoverOpen, selectedPort]);

  const loadListAndStats = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const qs = new URLSearchParams();
      if (siteFilter) qs.set('site_id', siteFilter);
      if (keyword.trim()) qs.set('keyword', keyword.trim());
      const [listData, statsData] = await Promise.all([
        apiJson<OdfFrameSummary[]>(`${API}/odf/frames${qs.toString() ? `?${qs.toString()}` : ''}`),
        apiJson<OdfStats>(`${API}/odf/stats`),
      ]);
      const nextList = listData || [];
      setFrames(nextList);
      setStats(statsData || null);
      setSelectedFrameId(prev => {
        if (prev && nextList.some(f => f.id === prev)) return prev;
        return nextList[0]?.id || '';
      });
    } catch (e: any) {
      setError(e?.message || 'Failed to load ODF CMDB');
    } finally {
      setLoading(false);
    }
  }, [siteFilter, keyword]);

  const loadFrameDetail = useCallback(async (frameId: string) => {
    const reqId = ++detailRequestIdRef.current;
    if (!frameId) {
      setFrameDetail(null);
      setDetailLoading(false);
      return;
    }
    setDetailLoading(true);
    try {
      const detail = await apiJson<OdfFrameSummary>(
        `${API}/odf/frames/${encodeURIComponent(frameId)}/detail`,
      );
      if (reqId !== detailRequestIdRef.current) return;
      setFrameDetail(detail);

      // Apply pending cross-frame trace jump once target frame detail arrives
      const pending = pendingTraceTargetRef.current;
      if (pending && pending.frame_id === detail.id) {
        pendingTraceTargetRef.current = null;
        const matchedTray = detail.trays?.find(t => t.tray_no === pending.tray_no) || null;
        const freshPort =
          matchedTray?.ports?.find(
            p => p.port_no === pending.port_no || p.port_code === pending.port_code,
          ) || pending;
        setSelectedTrayNo(pending.tray_no);
        setActiveView('tray-matrix');
        setSelectedPort(freshPort);
        setDrawerMode('view');
        setPortForm(buildPortForm(freshPort, matchedTray));
        return;
      }

      setSelectedTrayNo(prev => {
        if (initialPanelId && lastAppliedPanelIdRef.current !== initialPanelId) {
          const panelMatch = detail.trays?.find(
            t =>
              t.id === initialPanelId ||
              String(t.tray_no) === initialPanelId ||
              `tray-${t.tray_no}` === initialPanelId ||
              t.tray_code === initialPanelId,
          );
          if (panelMatch) {
            lastAppliedPanelIdRef.current = initialPanelId;
            setActiveView('tray-matrix');
            return panelMatch.tray_no;
          }
        }
        if (prev != null && detail.trays?.some(t => t.tray_no === prev)) return prev;
        const ordered = sortOdfTraysForRackView(detail.trays);
        const busiest = [...ordered]
          .filter(t => (t.occupied_count || 0) > 0 || (t.reserved_count || 0) > 0 || (t.fault_count || 0) > 0)
          .sort((a, b) => {
            const rateA = a.port_count > 0 ? ((a.occupied_count || 0) + (a.reserved_count || 0)) / a.port_count : 0;
            const rateB = b.port_count > 0 ? ((b.occupied_count || 0) + (b.reserved_count || 0)) / b.port_count : 0;
            if (Math.abs(rateB - rateA) > 1e-6) return rateB - rateA;
            return a.tray_no - b.tray_no;
          })[0];
        return busiest?.tray_no ?? ordered[0]?.tray_no ?? detail.trays?.[0]?.tray_no ?? null;
      });
    } catch (e: any) {
      if (reqId !== detailRequestIdRef.current) return;
      setError(e?.message || 'Failed to load ODF detail');
    } finally {
      if (reqId === detailRequestIdRef.current) {
        setDetailLoading(false);
      }
    }
  }, [initialPanelId]);

  // Sync DCIM URL sub-route props on refresh / back / forward navigation
  useEffect(() => {
    if (initialSiteId !== undefined) {
      setSiteFilter(initialSiteId);
    }
  }, [initialSiteId]);

  useEffect(() => {
    if (initialFrameId) {
      setSelectedFrameId(prev => {
        if (prev !== initialFrameId) {
          setSelectedPort(null);
          setSelectedTrayNo(null);
          setFrameDetail(null);
        }
        return initialFrameId;
      });
      if (!initialPanelId && initialTab !== 'jumpers' && initialTab !== 'cables' && initialTab !== 'trace') {
        setActiveView('frame-overview');
      }
    }
  }, [initialFrameId, initialPanelId, initialTab]);

  useEffect(() => {
    if (!initialTab) return;
    if (initialTab === 'cables' || initialTab === 'trace') {
      setActiveView('trace');
    } else if (initialTab === 'jumpers') {
      setActiveView('ledger');
    } else if (!initialPanelId) {
      setActiveView('frame-overview');
    }
  }, [initialTab, initialPanelId]);

  useEffect(() => {
    if (!initialPanelId) {
      lastAppliedPanelIdRef.current = undefined;
      return;
    }
    if (!frameDetail?.trays?.length) return;
    if (lastAppliedPanelIdRef.current === initialPanelId) return;
    const matchedTray = frameDetail.trays.find(
      t =>
        t.id === initialPanelId ||
        String(t.tray_no) === initialPanelId ||
        `tray-${t.tray_no}` === initialPanelId ||
        t.tray_code === initialPanelId,
    );
    if (matchedTray) {
      lastAppliedPanelIdRef.current = initialPanelId;
      setSelectedTrayNo(matchedTray.tray_no);
      setActiveView('tray-matrix');
    }
  }, [initialPanelId, frameDetail]);

  const syncDcimOdfUrl = useCallback(
    (opts: { frameId?: string; panelId?: string; tab?: DcimOdfTab }) => {
      if (!onNavigateDcim) return;
      const query = siteFilter ? { siteId: siteFilter } : undefined;
      onNavigateDcim(buildDcimOdfPath({ ...opts, query }));
    },
    [onNavigateDcim, siteFilter],
  );

  useEffect(() => {
    void loadListAndStats();
  }, [loadListAndStats]);

  useEffect(() => {
    void loadFrameDetail(selectedFrameId);
  }, [selectedFrameId, loadFrameDetail]);

  useEffect(() => {
    apiJson<SiteOption[]>(`${API}/cmdb/sites`).then(setSites).catch(() => {});
    apiJson<DeviceOption[]>(`${API}/odf/lookup/devices?limit=150`).then(setDevices).catch(() => {});
  }, []);

  // Clear stale port/tray state whenever selectedFrameId switches (including filter-triggered auto-switch)
  const prevSelectedFrameIdRef = useRef<string>(selectedFrameId);
  useEffect(() => {
    const prevId = prevSelectedFrameIdRef.current;
    prevSelectedFrameIdRef.current = selectedFrameId;
    if (prevId && prevId !== selectedFrameId) {
      setSelectedPort(null);
      setDrawerMode('view');
      setEditingTray(null);
      const pending = pendingTraceTargetRef.current;
      if (!pending || pending.frame_id !== selectedFrameId) {
        setSelectedTrayNo(null);
        setActiveView(prev => (prev === 'tray-matrix' ? 'frame-overview' : prev));
      }
    }
  }, [selectedFrameId]);

  useEffect(() => {
    if (selectedPort && selectedPort.frame_id !== selectedFrameId) {
      setSelectedPort(null);
      setDrawerMode('view');
    }
  }, [selectedFrameId, selectedPort]);

  // Keep selectedPort synchronized with refreshed frameDetail; clear if frame changed
  useEffect(() => {
    if (!selectedPort || !frameDetail) return;
    if (selectedPort.frame_id !== frameDetail.id) {
      setSelectedPort(null);
      setDrawerMode('view');
      return;
    }
    const tray = frameDetail.trays?.find(t => t.tray_no === selectedPort.tray_no);
    const fresh = tray?.ports?.find(p => p.port_no === selectedPort.port_no);
    if (fresh) {
      setSelectedPort(fresh);
    }
  }, [frameDetail]);

  // Restore full-rack overview scroll position when returning from single-tray drill-down
  useEffect(() => {
    if (activeView !== 'frame-overview') return;
    const targetTop = overviewScrollTopRef.current;
    if (!workspaceScrollRef.current) return;
    const apply = () => {
      if (workspaceScrollRef.current) {
        workspaceScrollRef.current.scrollTop = targetTop;
      }
    };
    if (typeof requestAnimationFrame === 'function') {
      const id = requestAnimationFrame(apply);
      return () => cancelAnimationFrame(id);
    }
    apply();
  }, [activeView]);

  const searchRemoteDevices = useCallback(async (q: string): Promise<DeviceOption[]> => {
    return apiJson<DeviceOption[]>(
      `${API}/odf/lookup/devices?q=${encodeURIComponent(q)}&limit=60`,
    );
  }, []);

  useEffect(() => {
    if (!portForm.a_device_id) {
      setAInterfaces([]);
      setLoadingAInterfaces(false);
      return;
    }
    let cancelled = false;
    setLoadingAInterfaces(true);
    apiJson<InterfaceOption[]>(`${API}/odf/lookup/devices/${encodeURIComponent(portForm.a_device_id)}/interfaces`)
      .then(list => { if (!cancelled) setAInterfaces(list); })
      .catch(() => { if (!cancelled) setAInterfaces([]); })
      .finally(() => { if (!cancelled) setLoadingAInterfaces(false); });
    return () => { cancelled = true; };
  }, [portForm.a_device_id]);

  useEffect(() => {
    if (portForm.z_endpoint_type !== 'device' || !portForm.z_device_id) {
      setZInterfaces([]);
      setLoadingZInterfaces(false);
      return;
    }
    let cancelled = false;
    setLoadingZInterfaces(true);
    apiJson<InterfaceOption[]>(`${API}/odf/lookup/devices/${encodeURIComponent(portForm.z_device_id)}/interfaces`)
      .then(list => { if (!cancelled) setZInterfaces(list); })
      .catch(() => { if (!cancelled) setZInterfaces([]); })
      .finally(() => { if (!cancelled) setLoadingZInterfaces(false); });
    return () => { cancelled = true; };
  }, [portForm.z_endpoint_type, portForm.z_device_id]);

  // Only treat frameDetail as valid when it matches selectedFrameId (prevents cross-ODF stale bleed)
  const currentFrameDetail = useMemo(
    () => (frameDetail && frameDetail.id === selectedFrameId ? frameDetail : null),
    [frameDetail, selectedFrameId],
  );

  const sitesById = useMemo(
    () => new Map(sites.map(s => [s.id, s])),
    [sites],
  );

  const framesById = useMemo(
    () => new Map(frames.map(f => [f.id, f])),
    [frames],
  );

  const activeFrameSummary = useMemo(
    () => currentFrameDetail || framesById.get(selectedFrameId) || null,
    [currentFrameDetail, framesById, selectedFrameId],
  );

  const activeTray = useMemo(() => {
    if (!currentFrameDetail?.trays?.length) return null;
    if (selectedTrayNo != null) {
      const matched = currentFrameDetail.trays.find(t => t.tray_no === selectedTrayNo);
      if (matched) return matched;
    }
    const ordered = sortOdfTraysForRackView(currentFrameDetail.trays);
    return ordered[0] || currentFrameDetail.trays[0] || null;
  }, [currentFrameDetail, selectedTrayNo]);

  const selectedPortTray = useMemo(() => {
    if (selectedPort && currentFrameDetail?.trays?.length) {
      const matched = currentFrameDetail.trays.find(t => t.tray_no === selectedPort.tray_no);
      if (matched) return matched;
    }
    return activeTray;
  }, [selectedPort, currentFrameDetail, activeTray]);

  // Top summary strip: explicitly scoped to current ODF (or global/filtered when no ODF selected)
  const isFiltered = Boolean(siteFilter || keyword.trim());
  const globalStats = useMemo(
    () => (isFiltered ? aggregateFramesStats(frames) : stats),
    [isFiltered, frames, stats],
  );

  const headerScopeSummary = useMemo(() => {
    if (activeFrameSummary) {
      const total = Math.max(0, Number(activeFrameSummary.total_cores || 0));
      const occupied = Math.max(0, Number(activeFrameSummary.occupied_cores || 0));
      const reserved = Math.max(0, Number(activeFrameSummary.reserved_cores || 0));
      const fault = Math.max(0, Number(activeFrameSummary.fault_cores || 0));
      const available = getFrameAvailableCores(activeFrameSummary);
      return {
        scopeLabel: zh ? '当前 ODF' : 'Current ODF',
        total,
        occupied,
        reserved,
        available,
        fault,
      };
    }
    if (globalStats) {
      const total = Math.max(0, Number(globalStats.total_cores || 0));
      const occupied = Math.max(0, Number(globalStats.occupied_cores || 0));
      const reserved = Math.max(0, Number(globalStats.reserved_cores || 0));
      const fault = Math.max(0, Number(globalStats.fault_cores || 0));
      const available = Math.max(0, total - occupied - reserved);
      return {
        scopeLabel: isFiltered ? (zh ? '当前筛选' : 'Filtered') : zh ? '全局' : 'Global',
        total,
        occupied,
        reserved,
        available,
        fault,
      };
    }
    return null;
  }, [activeFrameSummary, globalStats, isFiltered, zh]);

  const breadcrumbSegments = useMemo(() => {
    const segs: string[] = [zh ? '光配管理' : 'ODF'];
    if (activeFrameSummary) {
      const siteName = getDisplaySiteName(activeFrameSummary, sitesById);
      if (siteName) segs.push(siteName);
      if (activeFrameSummary.room?.trim()) segs.push(activeFrameSummary.room.trim());
      segs.push(activeFrameSummary.name);
      if (activeView === 'tray-matrix' && activeTray) {
        segs.push(activeTray.tray_code);
      }
    } else if (siteFilter) {
      const site = sitesById.get(siteFilter);
      const siteName = site ? getDisplaySiteName(site) : '';
      if (siteName) segs.push(siteName);
    }
    return segs;
  }, [zh, activeFrameSummary, sitesById, activeView, activeTray, siteFilter]);

  const saveOverviewScrollIfNeeded = useCallback(() => {
    if (activeView === 'frame-overview' && workspaceScrollRef.current) {
      overviewScrollTopRef.current = workspaceScrollRef.current.scrollTop;
    }
  }, [activeView]);

  // Clean ODF selection: clears stale tray/port state so data never bleeds across ODFs
  const handleSelectFrame = useCallback(
    (nextFrameId: string) => {
      if (nextFrameId === selectedFrameId) {
        if (activeView === 'trace') {
          setActiveView('frame-overview');
          syncDcimOdfUrl({ frameId: nextFrameId });
        }
        return;
      }
      pendingTraceTargetRef.current = null;
      overviewScrollTopRef.current = 0;
      setSelectedPort(null);
      setDrawerMode('view');
      setEditingTray(null);
      setSelectedTrayNo(null);
      setFrameDetail(null);
      setHeaderMenuOpen(false);
      setSelectedFrameId(nextFrameId);
      setActiveView(prev => (prev === 'ledger' ? 'ledger' : 'frame-overview'));
      syncDcimOdfUrl({ frameId: nextFrameId });
    },
    [selectedFrameId, activeView, syncDcimOdfUrl],
  );

  // Drill down to single tray view (preserving overview scroll position)
  const handleSelectTray = useCallback(
    (trayNo: number) => {
      saveOverviewScrollIfNeeded();
      if (selectedPort && selectedPort.tray_no !== trayNo) {
        setSelectedPort(null);
        setDrawerMode('view');
      }
      setSelectedTrayNo(trayNo);
      setActiveView('tray-matrix');
      if (workspaceScrollRef.current) {
        workspaceScrollRef.current.scrollTop = 0;
      }
      const matchedTray = currentFrameDetail?.trays?.find(t => t.tray_no === trayNo);
      syncDcimOdfUrl(
        matchedTray?.id
          ? { panelId: matchedTray.id }
          : selectedFrameId
            ? { frameId: selectedFrameId }
            : { tab: 'frames' },
      );
    },
    [saveOverviewScrollIfNeeded, selectedPort, currentFrameDetail, selectedFrameId, syncDcimOdfUrl],
  );

  // Return to full-rack overview (scroll position & filters preserved)
  const handleBackToOverview = useCallback(() => {
    setActiveView('frame-overview');
    syncDcimOdfUrl(selectedFrameId ? { frameId: selectedFrameId } : { tab: 'frames' });
  }, [selectedFrameId, syncDcimOdfUrl]);

  // On-demand non-destructive port inspection
  const inspectPort = useCallback(
    (port: OdfPortRecord, initialMode: 'view' | 'edit' = 'view', trayOverride?: OdfTraySummary | null) => {
      const targetTray =
        trayOverride ||
        currentFrameDetail?.trays?.find(t => t.tray_no === port.tray_no) ||
        activeTray;
      setSelectedTrayNo(port.tray_no);
      setSelectedPort(port);
      setDrawerMode(initialMode);
      setPortForm(buildPortForm(port, targetTray));
    },
    [currentFrameDetail, activeTray],
  );

  // Clicking a specific mini-port slot in Full-Rack Overview drills into that tray AND opens drawer
  const handleSelectOverviewTrayPort = useCallback(
    (trayNo: number, port: OdfPortRecord) => {
      saveOverviewScrollIfNeeded();
      const targetTray = currentFrameDetail?.trays?.find(t => t.tray_no === trayNo) || null;
      setSelectedTrayNo(trayNo);
      setActiveView('tray-matrix');
      setSelectedPort(port);
      setDrawerMode('view');
      setPortForm(buildPortForm(port, targetTray));
      if (workspaceScrollRef.current) {
        workspaceScrollRef.current.scrollTop = 0;
      }
      syncDcimOdfUrl(
        targetTray?.id
          ? { panelId: targetTray.id }
          : selectedFrameId
            ? { frameId: selectedFrameId }
            : { tab: 'frames' },
      );
    },
    [saveOverviewScrollIfNeeded, currentFrameDetail, selectedFrameId, syncDcimOdfUrl],
  );

  const handleSwitchWorkspaceTab = useCallback(
    (nextView: OdfWorkspaceView) => {
      if (nextView === activeView) return;
      saveOverviewScrollIfNeeded();
      if (nextView === 'tray-matrix') {
        const fallbackTray = activeTray || currentFrameDetail?.trays?.[0] || null;
        if (fallbackTray && selectedTrayNo == null) {
          setSelectedTrayNo(fallbackTray.tray_no);
        }
        setActiveView('tray-matrix');
        if (workspaceScrollRef.current) {
          workspaceScrollRef.current.scrollTop = 0;
        }
        syncDcimOdfUrl(
          fallbackTray?.id
            ? { panelId: fallbackTray.id }
            : selectedFrameId
              ? { frameId: selectedFrameId }
              : { tab: 'frames' },
        );
        return;
      }
      setActiveView(nextView);
      if (nextView === 'frame-overview') {
        syncDcimOdfUrl(selectedFrameId ? { frameId: selectedFrameId } : { tab: 'frames' });
      } else if (nextView === 'ledger') {
        syncDcimOdfUrl({ tab: 'jumpers' });
      } else if (nextView === 'trace') {
        setSelectedPort(null);
        syncDcimOdfUrl({ tab: 'trace' });
      }
    },
    [activeView, saveOverviewScrollIfNeeded, activeTray, currentFrameDetail, selectedTrayNo, selectedFrameId, syncDcimOdfUrl],
  );

  const handleDrawerModeChange = (mode: 'view' | 'edit') => {
    if (mode === 'edit' && selectedPort) {
      setPortForm(buildPortForm(selectedPort, selectedPortTray));
    }
    setDrawerMode(mode);
  };

  const handleSavePort = async () => {
    if (!selectedPort || !currentFrameDetail || selectedPort.frame_id !== currentFrameDetail.id) return;
    setSavingPort(true);
    setError('');
    try {
      const legacyStatus = portForm.is_fault ? 'fault' : portForm.allocation_status;
      const body = {
        status: legacyStatus,
        allocation_state: portForm.allocation_status,
        fault_flag: portForm.is_fault,
        fault_reason: portForm.is_fault ? portForm.fault_reason.trim() : '',
        fiber_type: portForm.fiber_type,
        connector_type: portForm.connector_type,
        a_device_id: portForm.a_device_id,
        a_device_name: portForm.a_device_name,
        a_interface_name: portForm.a_interface_name,
        a_rack_name: portForm.a_rack_name,
        z_endpoint_type: portForm.z_endpoint_type,
        z_device_id: portForm.z_device_id,
        z_device_name: portForm.z_device_name,
        z_interface_name: portForm.z_interface_name,
        z_odf_frame_id: portForm.z_odf_frame_id,
        z_odf_port_code: portForm.z_odf_port_code,
        z_peer_label: portForm.z_peer_label,
        cable_tag: portForm.cable_tag,
        circuit_id: portForm.circuit_id,
        attenuation_db: portForm.attenuation_db.trim() === '' ? null : Number(portForm.attenuation_db),
        remarks: portForm.remarks,
        pair_next: portForm.pair_next,
      };
      await apiJson(
        `${API}/odf/frames/${encodeURIComponent(currentFrameDetail.id)}/ports/${selectedPort.tray_no}/${selectedPort.port_no}`,
        { method: 'PUT', body: JSON.stringify(body) },
      );
      setDrawerMode('view');
      await Promise.all([loadFrameDetail(currentFrameDetail.id), loadListAndStats()]);
    } catch (e: any) {
      setError(e?.message || 'Failed to save port binding');
    } finally {
      setSavingPort(false);
    }
  };

  const handleReleasePort = async () => {
    if (!selectedPort || !currentFrameDetail || selectedPort.frame_id !== currentFrameDetail.id) return;
    setSavingPort(true);
    setError('');
    try {
      await apiJson(
        `${API}/odf/frames/${encodeURIComponent(currentFrameDetail.id)}/ports/${selectedPort.tray_no}/${selectedPort.port_no}`,
        {
          method: 'PUT',
          body: JSON.stringify({
            status: 'idle',
            allocation_state: 'idle',
            fault_flag: false,
            fault_reason: '',
            pair_next: false,
          }),
        },
      );
      setDrawerMode('view');
      await Promise.all([loadFrameDetail(currentFrameDetail.id), loadListAndStats()]);
    } catch (e: any) {
      setError(e?.message || 'Failed to release port');
    } finally {
      setSavingPort(false);
    }
  };

  const handleTogglePortFault = async (nextFault: boolean) => {
    if (!selectedPort || !currentFrameDetail || selectedPort.frame_id !== currentFrameDetail.id) return;
    setSavingPort(true);
    setError('');
    try {
      await apiJson(
        `${API}/odf/frames/${encodeURIComponent(currentFrameDetail.id)}/ports/${selectedPort.tray_no}/${selectedPort.port_no}/fault`,
        {
          method: 'PATCH',
          body: JSON.stringify({
            fault_flag: nextFault,
            fault_reason: nextFault ? (selectedPort.fault_reason || (zh ? '人工标记故障' : 'Manual fault flag')) : '',
          }),
        },
      );
      await Promise.all([loadFrameDetail(currentFrameDetail.id), loadListAndStats()]);
    } catch (e: any) {
      setError(e?.message || 'Failed to toggle port fault');
    } finally {
      setSavingPort(false);
    }
  };

  const openCreateFrameModal = () => {
    setEditingFrame(null);
    setFrameForm({
      name: `ODF-${String(frames.length + 1).padStart(2, '0')}`,
      frame_code: `ODF-${String(frames.length + 1).padStart(2, '0')}`,
      site_id: siteFilter || sites[0]?.id || '',
      vendor: 'Huawei',
      model: 'GPX147-576F',
      floor: '1F',
      room: '核心机房',
      row: 'ODF-A',
      tray_count: 12,
      ports_per_tray: 48,
      connector_type: 'LC/UPC',
      fiber_mode: 'mixed',
      remarks: '',
    });
    setShowFrameModal(true);
  };

  const openEditFrameModal = (frame: OdfFrameSummary) => {
    setHeaderMenuOpen(false);
    setEditingFrame(frame);
    setFrameForm({
      name: frame.name,
      frame_code: frame.frame_code,
      site_id: frame.site_id,
      vendor: frame.vendor || '',
      model: frame.model || '',
      floor: frame.floor || '',
      room: frame.room || '',
      row: frame.row || '',
      tray_count: frame.tray_count,
      ports_per_tray: frame.ports_per_tray,
      connector_type: frame.connector_type || 'LC/UPC',
      fiber_mode: frame.fiber_mode || 'OS2',
      remarks: frame.remarks || '',
    });
    setShowFrameModal(true);
  };

  const handleSaveFrame = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingFrame(true);
    setError('');
    try {
      if (editingFrame) {
        const updated = await apiJson<OdfFrameSummary>(`${API}/odf/frames/${encodeURIComponent(editingFrame.id)}`, {
          method: 'PUT',
          body: JSON.stringify({
            name: frameForm.name,
            frame_code: frameForm.frame_code,
            site_id: frameForm.site_id,
            vendor: frameForm.vendor,
            model: frameForm.model,
            floor: frameForm.floor,
            room: frameForm.room,
            row: frameForm.row,
            connector_type: frameForm.connector_type,
            fiber_mode: frameForm.fiber_mode,
            remarks: frameForm.remarks,
          }),
        });
        if (updated.id === selectedFrameId) {
          setFrameDetail(updated);
        }
      } else {
        const created = await apiJson<OdfFrameSummary>(`${API}/odf/frames`, {
          method: 'POST',
          body: JSON.stringify(frameForm),
        });
        setSelectedPort(null);
        setSelectedTrayNo(null);
        setSelectedFrameId(created.id);
        setFrameDetail(created);
        setActiveView('frame-overview');
        syncDcimOdfUrl({ frameId: created.id });
      }
      setShowFrameModal(false);
      await loadListAndStats();
    } catch (err: any) {
      setError(err?.message || 'Save ODF failed');
    } finally {
      setSavingFrame(false);
    }
  };

  const openDeleteFrameModal = (frame: OdfFrameSummary) => {
    setHeaderMenuOpen(false);
    setDeleteError(null);
    setDeletingFrame(frame);
  };

  const handleConfirmDeleteFrame = async () => {
    if (!deletingFrame) return;
    setDeleteInFlight(true);
    setDeleteError(null);
    try {
      await apiJson(`${API}/odf/frames/${encodeURIComponent(deletingFrame.id)}`, { method: 'DELETE' });
      if (selectedFrameId === deletingFrame.id) {
        setSelectedPort(null);
        setSelectedTrayNo(null);
        setFrameDetail(null);
      }
      setDeletingFrame(null);
      await loadListAndStats();
    } catch (err: any) {
      setDeleteError(err instanceof Error ? err : new Error(String(err)));
    } finally {
      setDeleteInFlight(false);
    }
  };

  const openEditTrayModal = useCallback((tray: OdfTraySummary) => {
    setEditingTray(tray);
    setTrayForm({
      label: tray.label || '',
      fiber_mode: tray.fiber_mode || 'OS2',
      connector_type: tray.connector_type || 'LC/UPC',
    });
  }, []);

  const handleSaveTray = async () => {
    if (!editingTray || !currentFrameDetail) return;
    try {
      await apiJson(`${API}/odf/trays/${encodeURIComponent(editingTray.id)}`, {
        method: 'PUT',
        body: JSON.stringify(trayForm),
      });
      setEditingTray(null);
      await Promise.all([loadFrameDetail(currentFrameDetail.id), loadListAndStats()]);
    } catch (err: any) {
      setError(err?.message || 'Failed to update tray');
    }
  };

  const executeGlobalTrace = useCallback(async (rawQuery: string) => {
    const q = rawQuery.trim();
    if (!q) {
      setTraceResults([]);
      setTraceSearched(false);
      setTracePopoverOpen(false);
      return;
    }
    setTracing(true);
    setTraceSearched(true);
    setTracePopoverOpen(true);
    try {
      const items = await apiJson<OdfPortRecord[]>(`${API}/odf/trace?q=${encodeURIComponent(q)}`);
      setTraceResults(items || []);
    } catch {
      setTraceResults([]);
    } finally {
      setTracing(false);
    }
  }, []);

  const handleRunTrace = async (e?: React.FormEvent) => {
    e?.preventDefault();
    await executeGlobalTrace(traceQuery);
  };

  const runBidirectionalPathTrace = useCallback(
    async (frameId: string, portCode: string, direction: 'both' | 'a_to_z' | 'z_to_a' = 'both') => {
      setPathTraceOpen(true);
      setPathTraceLoading(true);
      setPathTraceError('');
      setPathTraceDirection(direction);
      setPathTraceTarget({ frameId, portCode });
      try {
        const res = await apiJson<any>(
          `${API}/odf/path-trace?frame_id=${encodeURIComponent(frameId)}&port_code=${encodeURIComponent(portCode)}&direction=${encodeURIComponent(direction)}`,
        );
        setPathTraceData(res || null);
      } catch (err: any) {
        setPathTraceError(err?.message || (zh ? '光路追溯请求失败' : 'Optical path trace failed'));
        setPathTraceData(null);
      } finally {
        setPathTraceLoading(false);
      }
    },
    [zh],
  );

  const handleTraceFromDrawer = (port: OdfPortRecord) => {
    if (port.frame_id && port.port_code) {
      void runBidirectionalPathTrace(port.frame_id, port.port_code, 'both');
      return;
    }
    const q = port.circuit_id || port.cable_tag || port.port_code;
    setTraceQuery(q);
    void executeGlobalTrace(q);
  };

  const handleSelectTraceHit = (hit: OdfPortRecord) => {
    setTracePopoverOpen(false);
    saveOverviewScrollIfNeeded();
    if (hit.frame_id !== selectedFrameId) {
      pendingTraceTargetRef.current = hit;
      setSelectedPort(null);
      setSelectedTrayNo(hit.tray_no);
      setFrameDetail(null);
      setSelectedFrameId(hit.frame_id);
      setActiveView('tray-matrix');
      syncDcimOdfUrl({ frameId: hit.frame_id });
      return;
    }
    const targetTray = currentFrameDetail?.trays?.find(t => t.tray_no === hit.tray_no) || null;
    const freshPort =
      targetTray?.ports?.find(p => p.port_no === hit.port_no || p.port_code === hit.port_code) ||
      hit;
    setSelectedTrayNo(hit.tray_no);
    setActiveView('tray-matrix');
    inspectPort(freshPort, 'view', targetTray);
  };

  const groupedTrace = useMemo(
    () => groupTraceHits(traceResults, framesById),
    [traceResults, framesById],
  );

  const handleExportCsv = () => {
    if (!currentFrameDetail) return;
    const links = currentFrameDetail.active_links || [];
    const header = [
      'ODF配线架',
      '端子编号',
      '占用状态',
      '故障标记',
      '光纤类型',
      'A端设备',
      'A端接口',
      'Z端类型',
      'Z端设备/对端',
      'Z端接口/端子',
      '光缆标签',
      '电路号',
      '衰耗(dB)',
      '备注',
    ];
    const rows = links.map(l => {
      const st = resolvePortState(l);
      return [
        currentFrameDetail.name,
        l.port_code,
        ALLOCATION_META[st.allocation].zh,
        st.hasFault ? '故障' : '无',
        l.fiber_type,
        l.a_device_name,
        l.a_interface_name,
        l.z_endpoint_type,
        l.z_endpoint_type === 'device' ? l.z_device_name : l.z_peer_label,
        l.z_endpoint_type === 'device' ? l.z_interface_name : l.z_odf_port_code,
        l.cable_tag,
        l.circuit_id,
        l.attenuation_db ?? '',
        l.remarks,
      ];
    });
    const csv =
      '\uFEFF' +
      [header, ...rows]
        .map(r => r.map(v => `"${String(v ?? '').replace(/"/g, '""')}"`).join(','))
        .join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${currentFrameDetail.name}-ODF-cross-connects.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const filteredLedgerLinks = useMemo(() => {
    const links = currentFrameDetail?.active_links || [];
    const q = ledgerQuery.trim().toLowerCase();
    return links.filter(link => {
      const st = resolvePortState(link);
      if (ledgerStatusFilter === 'fault' && !st.hasFault) return false;
      if (ledgerStatusFilter === 'occupied' && st.allocation !== 'occupied') return false;
      if (ledgerStatusFilter === 'reserved' && st.allocation !== 'reserved') return false;
      if (!q) return true;
      const hay = [
        link.port_code,
        link.a_device_name,
        link.a_interface_name,
        link.z_device_name,
        link.z_interface_name,
        link.z_peer_label,
        link.z_odf_port_code,
        link.cable_tag,
        link.circuit_id,
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return hay.includes(q);
    });
  }, [currentFrameDetail?.active_links, ledgerQuery, ledgerStatusFilter]);

  useEffect(() => {
    setLedgerPage(1);
  }, [selectedFrameId, ledgerQuery, ledgerStatusFilter, ledgerPageSize]);

  const ledgerTotalPages = Math.max(1, Math.ceil(filteredLedgerLinks.length / ledgerPageSize));
  const effectiveLedgerPage = Math.min(ledgerPage, ledgerTotalPages);
  const paginatedLedgerLinks = useMemo(() => {
    const start = (effectiveLedgerPage - 1) * ledgerPageSize;
    return filteredLedgerLinks.slice(start, start + ledgerPageSize);
  }, [filteredLedgerLinks, effectiveLedgerPage, ledgerPageSize]);

  const activeLinksCount = currentFrameDetail?.active_links?.length ?? 0;

  return (
    <div
      className="flex h-full min-h-0 flex-col gap-2.5 overflow-hidden p-3"
      data-odf-workbench="p0"
    >
      {/* P0-01 Compact 2-Row Workspace Header */}
      <header
        className="relative shrink-0 rounded-xl border"
        style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
      >
        {/* Row 1: Breadcrumb + Scoped Summary Strip + Create ODF & More Menu */}
        <div
          className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5"
          style={{ borderColor: 'var(--card-border)' }}
        >
          {/* Breadcrumb */}
          <nav
            aria-label={zh ? '光配管理路径' : 'ODF Breadcrumb'}
            className="flex min-w-0 items-center gap-1 text-xs"
          >
            {breadcrumbSegments.map((seg, idx) => {
              const isLast = idx === breadcrumbSegments.length - 1;
              return (
                <React.Fragment key={`${seg}-${idx}`}>
                  {idx > 0 && <ChevronRight size={12} className="shrink-0 opacity-45" />}
                  <span
                    className={`truncate ${isLast ? 'font-bold' : 'font-medium'}`}
                    style={{ color: isLast ? 'var(--heading-text)' : 'var(--muted-text)' }}
                    title={seg}
                  >
                    {seg}
                  </span>
                </React.Fragment>
              );
            })}
          </nav>

          {/* Scoped Summary Strip + Primary Actions */}
          <div className="flex flex-wrap items-center gap-2">
            {headerScopeSummary && (
              <div
                data-odf-summary-strip="true"
                className="flex flex-wrap items-center gap-1.5 text-[11px]"
              >
                <span
                  className="rounded border px-1.5 py-0.5 text-[10px] font-semibold"
                  style={{
                    borderColor: 'var(--card-border)',
                    background: 'var(--app-hover-bg)',
                    color: 'var(--muted-text)',
                  }}
                >
                  {headerScopeSummary.scopeLabel}
                </span>
                <span className="font-mono tabular-nums" style={{ color: 'var(--body-text)' }}>
                  {zh ? (
                    <>
                      容量 <strong>{headerScopeSummary.total}</strong> 芯 · 已占用{' '}
                      <strong className="text-blue-600 dark:text-blue-400">
                        {headerScopeSummary.occupied}
                      </strong>{' '}
                      · 预留{' '}
                      <strong className="text-amber-600 dark:text-amber-400">
                        {headerScopeSummary.reserved}
                      </strong>{' '}
                      · 可分配 <strong>{headerScopeSummary.available}</strong> · 故障{' '}
                      <strong
                        className={
                          headerScopeSummary.fault > 0
                            ? 'text-rose-600 dark:text-rose-400'
                            : ''
                        }
                      >
                        {headerScopeSummary.fault}
                      </strong>
                    </>
                  ) : (
                    <>
                      Cap <strong>{headerScopeSummary.total}</strong>F · Used{' '}
                      <strong className="text-blue-600 dark:text-blue-400">
                        {headerScopeSummary.occupied}
                      </strong>{' '}
                      · Res{' '}
                      <strong className="text-amber-600 dark:text-amber-400">
                        {headerScopeSummary.reserved}
                      </strong>{' '}
                      · Free <strong>{headerScopeSummary.available}</strong> · Fault{' '}
                      <strong
                        className={
                          headerScopeSummary.fault > 0
                            ? 'text-rose-600 dark:text-rose-400'
                            : ''
                        }
                      >
                        {headerScopeSummary.fault}
                      </strong>
                    </>
                  )}
                </span>
              </div>
            )}

            <button
              type="button"
              onClick={openCreateFrameModal}
              className="inline-flex items-center gap-1 rounded-lg bg-cyan-600 px-2.5 py-1 text-xs font-semibold text-white transition-colors hover:bg-cyan-700"
            >
              <Plus size={13} />
              {zh ? '新建 ODF' : 'New ODF'}
            </button>

            {activeFrameSummary && (
              <div className="relative">
                <button
                  type="button"
                  onClick={e => {
                    e.stopPropagation();
                    setHeaderMenuOpen(prev => !prev);
                  }}
                  className="inline-flex items-center justify-center rounded-lg border p-1 transition-colors hover:bg-slate-500/10"
                  style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                  aria-label={zh ? `当前 ODF 操作 ${activeFrameSummary.name}` : `Frame actions for ${activeFrameSummary.name}`}
                  aria-haspopup="menu"
                  aria-expanded={headerMenuOpen}
                  title={zh ? '更多配线架操作' : 'Frame actions'}
                >
                  <MoreHorizontal size={14} />
                </button>
                {headerMenuOpen && (
                  <div
                    role="menu"
                    onClick={e => e.stopPropagation()}
                    className="absolute right-0 top-8 z-40 w-36 rounded-lg border py-1 text-xs shadow-lg"
                    style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
                  >
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => openEditFrameModal(activeFrameSummary)}
                      className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-slate-500/10"
                      style={{ color: 'var(--body-text)' }}
                    >
                      <Pencil size={12} />
                      {zh ? '编辑配线架' : 'Edit Frame'}
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => openDeleteFrameModal(activeFrameSummary)}
                      className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-rose-600 hover:bg-rose-500/10 dark:text-rose-400"
                    >
                      <Trash2 size={12} />
                      {zh ? '安全删除' : 'Safe Delete'}
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Row 2: 4-Tab View Switcher + Inline Global Optical Path Search + CSV Export */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-1.5">
          {/* 4-Tab View Switcher */}
          <div
            role="tablist"
            aria-label={zh ? '光配视图切换' : 'ODF Workspace Views'}
            className="inline-flex items-center rounded-lg p-0.5 text-xs"
            style={{ background: 'var(--app-hover-bg)', border: '1px solid var(--card-border)' }}
          >
            {([
              { id: 'frame-overview', label: zh ? '整架视图' : 'Rack Overview', icon: Layers },
              { id: 'tray-matrix', label: zh ? '单盘视图' : 'Tray Matrix', icon: Grid2x2 },
              {
                id: 'ledger',
                label: zh
                  ? `跳纤台账${activeLinksCount > 0 ? ` (${activeLinksCount})` : ''}`
                  : `Ledger${activeLinksCount > 0 ? ` (${activeLinksCount})` : ''}`,
                icon: List,
              },
              { id: 'trace', label: zh ? '光路追溯' : 'Path Trace', icon: Route },
            ] as const).map(({ id, label, icon: Icon }) => {
              const active = activeView === id;
              return (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => handleSwitchWorkspaceTab(id)}
                  className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 font-semibold transition-all ${
                    active ? 'bg-cyan-600 text-white shadow-xs' : 'hover:bg-slate-500/10'
                  }`}
                  style={active ? undefined : { color: 'var(--muted-text)' }}
                >
                  <Icon size={12} />
                  <span>{label}</span>
                </button>
              );
            })}
          </div>

          {/* Inline Compact Global Optical Path Search + CSV Export */}
          <div className="flex min-w-0 flex-1 items-center justify-end gap-2 sm:flex-initial">
            <div ref={traceBoxRef} className="relative min-w-0 flex-1 sm:w-72 md:w-80 lg:w-96 sm:flex-initial">
              <form
                onSubmit={handleRunTrace}
                className="flex items-center gap-1 rounded-lg border px-2 py-1"
                style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)' }}
              >
                <Search size={13} className="shrink-0 text-cyan-600 dark:text-cyan-400" />
                <input
                  value={traceQuery}
                  onChange={e => setTraceQuery(e.target.value)}
                  onFocus={() => {
                    if (traceSearched || traceResults.length > 0) {
                      setTracePopoverOpen(true);
                    }
                  }}
                  placeholder={
                    zh ? '搜索设备 / 接口 / 端子…' : 'Search device / interface / port…'
                  }
                  aria-label={zh ? '全局光路搜索' : 'Global optical path search'}
                  className="min-w-0 flex-1 bg-transparent text-xs outline-none"
                  style={{ color: 'var(--body-text)' }}
                />
                {(traceQuery || traceSearched) && (
                  <button
                    type="button"
                    onClick={() => {
                      setTraceQuery('');
                      setTraceResults([]);
                      setTraceSearched(false);
                      setTracePopoverOpen(false);
                    }}
                    className="rounded p-0.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
                    aria-label={zh ? '清空光路搜索' : 'Clear trace search'}
                  >
                    <X size={12} />
                  </button>
                )}
                <button
                  type="submit"
                  disabled={tracing}
                  className="shrink-0 rounded bg-cyan-600 px-2 py-0.5 text-[11px] font-semibold text-white hover:bg-cyan-700 disabled:opacity-50"
                >
                  {tracing ? (zh ? '追溯中…' : 'Tracing…') : zh ? '追溯' : 'Trace'}
                </button>
              </form>

              {/* Multi-Match Disambiguation Dropdown Popover */}
              {tracePopoverOpen && (traceSearched || traceResults.length > 0) && (
                <div
                  data-trace-popover="true"
                  className="absolute right-0 top-full z-40 mt-1.5 w-[min(680px,92vw)] rounded-xl border p-3 text-xs shadow-2xl"
                  style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
                >
                  {!tracing && traceResults.length === 0 ? (
                    <div className="flex items-center justify-between gap-2" style={{ color: 'var(--muted-text)' }}>
                      <span>
                        {zh
                          ? `未找到与「${traceQuery.trim()}」匹配的 ODF 端子或跳纤记录。`
                          : `No ODF ports or cross-connects matched "${traceQuery.trim()}".`}
                      </span>
                      <button
                        type="button"
                        onClick={() => setTracePopoverOpen(false)}
                        className="rounded p-1 hover:bg-slate-500/10"
                        aria-label={zh ? '关闭搜索结果' : 'Close search results'}
                      >
                        <X size={13} />
                      </button>
                    </div>
                  ) : (
                    <>
                      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold" style={{ color: 'var(--heading-text)' }}>
                            {groupedTrace.needsDisambiguation
                              ? zh
                                ? `检测到 ${traceResults.length} 个匹配目标（分布于 ${groupedTrace.groups.length} 台 ODF）— 请选择精确目标`
                                : `${traceResults.length} matching targets across ${groupedTrace.groups.length} ODF(s)`
                              : zh
                                ? '命中 1 条端到端光路（点击定位并查看详情）'
                                : '1 optical path match — click to inspect'}
                          </span>
                          {groupedTrace.needsDisambiguation && (
                            <span className="rounded-md border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700 dark:text-amber-300">
                              {zh ? '多目标消歧' : 'Disambiguation'}
                            </span>
                          )}
                        </div>
                        <button
                          type="button"
                          onClick={() => setTracePopoverOpen(false)}
                          className="rounded p-1 hover:bg-slate-500/10"
                          style={{ color: 'var(--muted-text)' }}
                          aria-label={zh ? '关闭搜索结果' : 'Close search results'}
                        >
                          <X size={13} />
                        </button>
                      </div>

                      <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
                        {groupedTrace.groups.map(group => {
                          const matchedFrame = framesById.get(group.frameId);
                          const displaySite = getDisplaySiteName(
                            {
                              site_id: matchedFrame?.site_id,
                              site_name: matchedFrame?.site_name,
                              site_label: group.siteLabel,
                            },
                            sitesById,
                          );
                          return (
                            <div
                              key={group.groupKey}
                              className="space-y-1.5 rounded-xl border p-2"
                              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}
                            >
                              <div className="flex items-center justify-between gap-2 px-1 text-[11px]">
                                <div
                                  className="flex items-center gap-1.5 font-semibold"
                                  style={{ color: 'var(--heading-text)' }}
                                >
                                  <MapPin size={12} className="shrink-0 text-cyan-500" />
                                  <span>
                                    {[displaySite, group.room, group.frameName]
                                      .filter(Boolean)
                                      .join(' / ')}
                                  </span>
                                </div>
                                <span className="font-mono text-[10px]" style={{ color: 'var(--muted-text)' }}>
                                  {group.hits.length} {zh ? '项命中' : 'match(es)'}
                                </span>
                              </div>

                              {group.hits.map(hit => {
                                const zPeer = hit.z_device_name
                                  ? `${hit.z_device_name}${hit.z_interface_name ? ` : ${hit.z_interface_name}` : ''}`
                                  : hit.z_peer_label ||
                                    hit.z_odf_port_code ||
                                    (zh ? '未端接/未知对端' : 'Unbound Peer');
                                const resolved = resolvePortState(hit);
                                const allocMeta = ALLOCATION_META[resolved.allocation];
                                return (
                                  <button
                                    key={`${hit.frame_id}-${hit.port_code}`}
                                    type="button"
                                    onClick={() => handleSelectTraceHit(hit)}
                                    className="flex w-full flex-wrap items-center gap-2 rounded-lg border bg-white/95 p-2 text-left transition-all hover:border-cyan-500/70 hover:bg-cyan-50/50 dark:bg-slate-900/85 dark:hover:bg-cyan-500/10"
                                    style={{ borderColor: 'var(--card-border)' }}
                                  >
                                    <div
                                      className="min-w-[120px] rounded border px-2 py-1"
                                      style={{ borderColor: 'var(--card-border)' }}
                                    >
                                      <div className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
                                        {zh ? 'A 端设备 / 接口' : 'A-End Device'}
                                      </div>
                                      <div
                                        className="truncate font-semibold"
                                        style={{ color: 'var(--heading-text)' }}
                                      >
                                        {hit.a_device_name || '—'} {hit.a_interface_name || ''}
                                      </div>
                                    </div>
                                    <ArrowRight size={12} className="shrink-0 text-cyan-500" />
                                    <div className="min-w-[120px] rounded border border-cyan-500/40 bg-cyan-500/10 px-2 py-1">
                                      <div className="text-[10px] text-cyan-700 dark:text-cyan-300">
                                        {zh ? 'ODF 端子位置' : 'ODF Port'}
                                      </div>
                                      <div className="font-mono font-bold text-cyan-700 dark:text-cyan-300">
                                        {group.frameName} · {hit.port_code}
                                      </div>
                                    </div>
                                    <ArrowRight size={12} className="shrink-0 text-cyan-500" />
                                    <div
                                      className="min-w-[120px] flex-1 rounded border px-2 py-1"
                                      style={{ borderColor: 'var(--card-border)' }}
                                    >
                                      <div className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
                                        {zh ? 'Z 端对端 / 去向' : 'Z-End Peer'}
                                      </div>
                                      <div
                                        className="truncate font-semibold"
                                        style={{ color: 'var(--heading-text)' }}
                                      >
                                        {zPeer}
                                      </div>
                                    </div>
                                    <div className="flex shrink-0 flex-col items-end gap-1">
                                      <div className="flex items-center gap-1">
                                        <span
                                          className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${allocMeta.badge}`}
                                        >
                                          {zh ? allocMeta.zh : allocMeta.en}
                                        </span>
                                        {resolved.hasFault && (
                                          <span className="inline-flex items-center gap-0.5 rounded border border-rose-500/50 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-600 dark:text-rose-300">
                                            <AlertTriangle size={10} />
                                            {zh ? '故障' : 'Fault'}
                                          </span>
                                        )}
                                      </div>
                                      {hit.cable_tag && (
                                        <span className="font-mono text-[10px] text-amber-600 dark:text-amber-400">
                                          {hit.cable_tag}
                                        </span>
                                      )}
                                    </div>
                                  </button>
                                );
                              })}
                            </div>
                          );
                        })}
                      </div>
                    </>
                  )}
                </div>
              )}
            </div>

            <button
              type="button"
              onClick={handleExportCsv}
              disabled={!currentFrameDetail}
              className="inline-flex shrink-0 items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors hover:bg-slate-500/10 disabled:cursor-not-allowed disabled:opacity-45"
              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              title={zh ? '导出当前 ODF 跳纤台账 CSV' : 'Export current ODF cross-connects CSV'}
            >
              <Download size={12} />
              CSV
            </button>
          </div>
        </div>
      </header>

      {error && (
        <div className="flex shrink-0 items-center justify-between rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-600 dark:text-rose-300">
          <span>{error}</span>
          <button type="button" onClick={() => setError('')} aria-label={zh ? '关闭错误提示' : 'Dismiss error'}>
            <X size={14} />
          </button>
        </div>
      )}

      {/* Main Workbench: Unified Resource Tree + Single-Scroll Workspace + On-Demand Detail Drawer */}
      <div className="flex min-h-0 flex-1 gap-2.5 overflow-hidden">
        {/* Left: Single Collapsible ODF Resource Tree */}
        <OdfResourceTree
          sites={sites}
          frames={frames}
          selectedFrameId={selectedFrameId}
          selectedFrameDetail={currentFrameDetail}
          activeView={activeView}
          selectedTrayNo={selectedTrayNo}
          siteFilter={siteFilter}
          onSiteFilterChange={setSiteFilter}
          searchQuery={keyword}
          onSearchQueryChange={setKeyword}
          collapsed={treeCollapsed}
          onToggleCollapse={() => setTreeCollapsed(c => !c)}
          loading={loading}
          detailLoading={detailLoading}
          onSelectFrame={handleSelectFrame}
          onSelectOverview={handleBackToOverview}
          onSelectTray={handleSelectTray}
          onEditTray={openEditTrayModal}
          onEditFrame={openEditFrameModal}
          onDeleteFrame={openDeleteFrameModal}
          onCreateFrame={openCreateFrameModal}
          zh={zh}
        />

        {/* Center: Primary Workspace (>= 70% content width, single primary vertical scroll) */}
        <main
          className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-xl border"
          style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
        >
          {activeView === 'trace' ? (
            <div
              ref={workspaceScrollRef}
              className="min-h-0 min-w-0 flex-1 overflow-y-auto overflow-x-hidden p-3"
              data-odf-view="trace"
            >
              <OpticalPathTracePanel sites={sites} zh={zh} />
            </div>
          ) : activeView === 'ledger' ? (
            <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" data-odf-view="ledger">
              {!currentFrameDetail ? (
                <div
                  className="flex flex-1 flex-col items-center justify-center gap-2 text-xs"
                  style={{ color: 'var(--muted-text)' }}
                >
                  <span>
                    {detailLoading
                      ? zh
                        ? '正在加载 ODF 跳纤台账…'
                        : 'Loading ODF ledger…'
                      : zh
                        ? '请在左侧资源树中选择一台 ODF 配线架'
                        : 'Select an ODF frame from the resource tree'}
                  </span>
                </div>
              ) : (
                <>
                  <div
                    className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5 text-[11px]"
                    style={{
                      borderColor: 'var(--card-border)',
                      background: 'var(--app-hover-bg)',
                      color: 'var(--muted-text)',
                    }}
                  >
                    <span>
                      {zh
                        ? `当前 ODF 跳纤台账：${currentFrameDetail.active_links?.length || 0} 条活跃端子记录（已占用 ${currentFrameDetail.occupied_cores} 芯 · 预留 ${currentFrameDetail.reserved_cores} 芯 · 故障 ${currentFrameDetail.fault_cores} 芯）`
                        : `Current ODF Ledger: ${currentFrameDetail.active_links?.length || 0} active port records (${currentFrameDetail.occupied_cores} occupied · ${currentFrameDetail.reserved_cores} reserved · ${currentFrameDetail.fault_cores} fault)`}
                    </span>
                    {currentFrameDetail.metrics_scope?.note && (
                      <span className="truncate font-mono text-[10px]">
                        {currentFrameDetail.metrics_scope.note}
                      </span>
                    )}
                  </div>

                  <div
                    className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3 py-2"
                    style={{ borderColor: 'var(--card-border)' }}
                  >
                    <div
                      className="flex min-w-[200px] flex-1 items-center gap-1.5 rounded-lg border px-2.5 py-1"
                      style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)' }}
                    >
                      <Search size={12} className="shrink-0 text-slate-400" />
                      <input
                        value={ledgerQuery}
                        onChange={e => setLedgerQuery(e.target.value)}
                        placeholder={
                          zh
                            ? '筛选端子、A/Z 端设备、接口、光缆或电路号…'
                            : 'Filter by port, device, interface, cable, or circuit…'
                        }
                        className="min-w-0 flex-1 bg-transparent text-xs outline-none"
                        style={{ color: 'var(--body-text)' }}
                      />
                      {ledgerQuery && (
                        <button
                          type="button"
                          onClick={() => setLedgerQuery('')}
                          className="text-slate-400 hover:text-slate-600"
                        >
                          <X size={12} />
                        </button>
                      )}
                    </div>
                    <div className="flex items-center gap-1 text-xs">
                      {(['all', 'occupied', 'reserved', 'fault'] as const).map(st => {
                        const active = ledgerStatusFilter === st;
                        const label =
                          st === 'all'
                            ? zh
                              ? '全部'
                              : 'All'
                            : st === 'fault'
                              ? zh
                                ? '故障'
                                : 'Fault'
                              : zh
                                ? ALLOCATION_META[st].zh
                                : ALLOCATION_META[st].en;
                        return (
                          <button
                            key={st}
                            type="button"
                            onClick={() => setLedgerStatusFilter(st)}
                            className={`rounded-md border px-2 py-0.5 font-medium transition-colors ${
                              active
                                ? 'border-cyan-500 bg-cyan-500/15 text-cyan-600 dark:text-cyan-400'
                                : 'border-transparent hover:bg-slate-500/10'
                            }`}
                            style={{ color: active ? undefined : 'var(--muted-text)' }}
                          >
                            {label}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div className="min-h-0 flex-1 overflow-y-auto overflow-x-auto p-3">
                    {filteredLedgerLinks.length === 0 ? (
                      <div
                        className="flex h-full flex-col items-center justify-center gap-2 py-12 text-xs"
                        style={{ color: 'var(--muted-text)' }}
                      >
                        <Link2 size={24} className="opacity-40" />
                        <span>
                          {(currentFrameDetail.active_links || []).length === 0
                            ? zh
                              ? '当前 ODF 暂无已登记跳纤，切回整架或单盘视图点击任意端子即可配置。'
                              : 'No cross-connects recorded yet.'
                            : zh
                              ? '没有符合筛选条件的跳纤记录。'
                              : 'No cross-connects match the filter.'}
                        </span>
                      </div>
                    ) : (
                      <table className="w-full table-auto border-collapse text-left text-xs">
                        <thead>
                          <tr
                            className="border-b text-[11px]"
                            style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
                          >
                            <th className="whitespace-nowrap px-1.5 py-2">{zh ? '端子号' : 'Port'}</th>
                            <th className="whitespace-nowrap px-1.5 py-2">{zh ? '状态' : 'Status'}</th>
                            <th className="px-1.5 py-2">{zh ? 'A 端设备 / 接口' : 'A-End Device / Port'}</th>
                            <th className="px-1.5 py-2">{zh ? 'Z 端对端' : 'Z-End Peer'}</th>
                            <th className="px-1.5 py-2">{zh ? '光缆 / 电路号' : 'Cable / Circuit'}</th>
                            <th className="whitespace-nowrap px-1.5 py-2">{zh ? '衰耗' : 'Loss'}</th>
                            <th className="whitespace-nowrap px-1.5 py-2 text-right">{zh ? '操作' : 'Action'}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {paginatedLedgerLinks.map(link => {
                            const resolved = resolvePortState(link);
                            const allocMeta = ALLOCATION_META[resolved.allocation];
                            return (
                              <tr
                                key={link.id || link.port_code}
                                className="border-b hover:bg-slate-500/5"
                                style={{ borderColor: 'var(--card-border)' }}
                              >
                                <td className="whitespace-nowrap px-1.5 py-1.5 font-mono font-bold text-cyan-600 dark:text-cyan-400">
                                  {link.port_code}
                                </td>
                                <td className="whitespace-nowrap px-1.5 py-1.5">
                                  <div className="flex items-center gap-1">
                                    <span
                                      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium ${allocMeta.badge}`}
                                    >
                                      <span className={`h-1.5 w-1.5 rounded-full ${allocMeta.dot}`} />
                                      {zh ? allocMeta.zh : allocMeta.en}
                                    </span>
                                    {resolved.hasFault && (
                                      <span className="inline-flex items-center gap-0.5 rounded border border-rose-500/45 bg-rose-500/15 px-1 py-0.5 text-[10px] font-semibold text-rose-600 dark:text-rose-300">
                                        <AlertTriangle size={10} />
                                        {zh ? '故障' : 'Fault'}
                                      </span>
                                    )}
                                  </div>
                                </td>
                                <td className="max-w-[170px] px-1.5 py-1.5">
                                  <div className="truncate font-medium" style={{ color: 'var(--heading-text)' }}>
                                    {link.a_device_name || '—'}
                                  </div>
                                  <div className="truncate font-mono text-[11px]" style={{ color: 'var(--muted-text)' }}>
                                    {link.a_interface_name || '—'}
                                  </div>
                                </td>
                                <td className="max-w-[170px] px-1.5 py-1.5">
                                  <div className="truncate font-medium" style={{ color: 'var(--heading-text)' }}>
                                    {link.z_endpoint_type === 'device'
                                      ? link.z_device_name || '—'
                                      : link.z_peer_label || '—'}
                                  </div>
                                  <div className="truncate font-mono text-[11px]" style={{ color: 'var(--muted-text)' }}>
                                    {link.z_endpoint_type === 'device'
                                      ? link.z_interface_name || '—'
                                      : link.z_odf_port_code || link.z_endpoint_type}
                                  </div>
                                </td>
                                <td className="max-w-[130px] px-1.5 py-1.5 font-mono text-[11px]">
                                  <div className="truncate">{link.cable_tag || '—'}</div>
                                  {link.circuit_id && (
                                    <div className="truncate text-[10px] text-amber-600 dark:text-amber-400">
                                      {link.circuit_id}
                                    </div>
                                  )}
                                </td>
                                <td className="whitespace-nowrap px-1.5 py-1.5 font-mono text-[11px]">
                                  {link.attenuation_db != null ? `${link.attenuation_db} dB` : '—'}
                                </td>
                                <td className="whitespace-nowrap px-1.5 py-1.5 text-right">
                                  <button
                                    type="button"
                                    onClick={() => inspectPort(link, 'view')}
                                    className="rounded-md border border-cyan-500/40 px-2 py-0.5 text-[11px] text-cyan-600 hover:bg-cyan-500/10 dark:text-cyan-400"
                                  >
                                    {zh ? '详情' : 'Inspect'}
                                  </button>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    )}
                  </div>
                  <div className="shrink-0">
                    <Pagination
                      currentPage={effectiveLedgerPage}
                      totalItems={filteredLedgerLinks.length}
                      itemsPerPage={ledgerPageSize}
                      onPageChange={setLedgerPage}
                      onItemsPerPageChange={size => {
                        setLedgerPageSize(size);
                        setLedgerPage(1);
                      }}
                      language={language}
                      itemLabel={zh ? '条跳纤' : 'links'}
                    />
                  </div>
                </>
              )}
            </div>
          ) : (
            /* Single primary vertical scroll container for Full-Rack Overview & Single-Tray Port Matrix */
            <div
              ref={workspaceScrollRef}
              className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto overflow-x-hidden"
              data-odf-primary-scroll="true"
            >
              {activeView === 'tray-matrix' && currentFrameDetail ? (
                <OdfTrayPortMatrix
                  frameDetail={currentFrameDetail}
                  tray={activeTray}
                  trays={currentFrameDetail.trays}
                  selectedPortId={
                    selectedPort
                      ? (selectedPort.id && String(selectedPort.id).trim()) ||
                        `${selectedPort.frame_id}:${selectedPort.tray_no}:${selectedPort.port_no}`
                      : null
                  }
                  matrixTheme={matrixTheme}
                  onToggleTheme={() => setMatrixTheme(t => (t === 'light' ? 'dark' : 'light'))}
                  onBackToOverview={handleBackToOverview}
                  onSelectTray={handleSelectTray}
                  onSelectPort={port => inspectPort(port, 'view')}
                  onEditTray={openEditTrayModal}
                  zh={zh}
                />
              ) : (
                <OdfFrameOverview
                  frameDetail={currentFrameDetail}
                  loading={detailLoading || loading}
                  selectedTrayNo={selectedTrayNo}
                  selectedPortId={
                    selectedPort
                      ? (selectedPort.id && String(selectedPort.id).trim()) ||
                        `${selectedPort.frame_id}:${selectedPort.tray_no}:${selectedPort.port_no}`
                      : null
                  }
                  onSelectTray={handleSelectTray}
                  onSelectTrayPort={handleSelectOverviewTrayPort}
                  onEditTray={openEditTrayModal}
                  zh={zh}
                />
              )}
            </div>
          )}
        </main>

        {/* Right: On-Demand Port Detail Drawer (closed by default; overlay on < 1280px, side drawer on >= 1280px) */}
        {currentFrameDetail && (
          <PortDetailDrawer
            port={selectedPort && selectedPort.frame_id === currentFrameDetail.id ? selectedPort : null}
            frameDetail={currentFrameDetail}
            activeTray={selectedPortTray}
            frames={frames}
            devices={devices}
            aInterfaces={aInterfaces}
            zInterfaces={zInterfaces}
            loadingAInterfaces={loadingAInterfaces}
            loadingZInterfaces={loadingZInterfaces}
            onSearchRemoteDevices={searchRemoteDevices}
            mode={drawerMode}
            onModeChange={handleDrawerModeChange}
            form={portForm}
            onFormChange={setPortForm}
            saving={savingPort}
            onSave={handleSavePort}
            onRelease={handleReleasePort}
            onToggleFault={handleTogglePortFault}
            onTracePort={handleTraceFromDrawer}
            onClose={() => {
              setSelectedPort(null);
              setDrawerMode('view');
            }}
            zh={zh}
          />
        )}
      </div>

      {/* Safe Delete Confirmation Modal */}
      {deletingFrame && (
        <SafeDeleteFrameModal
          frame={deletingFrame}
          deleting={deleteInFlight}
          deleteError={deleteError}
          onConfirm={handleConfirmDeleteFrame}
          onClose={() => {
            setDeletingFrame(null);
            setDeleteError(null);
          }}
          zh={zh}
        />
      )}

      {/* Create / Edit ODF Frame Modal */}
      {showFrameModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4">
          <form
            onSubmit={handleSaveFrame}
            className="w-full max-w-lg space-y-3 rounded-2xl border p-5 shadow-2xl"
            style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold" style={{ color: 'var(--heading-text)' }}>
                {editingFrame
                  ? zh
                    ? '编辑 ODF 配线架'
                    : 'Edit ODF Frame'
                  : zh
                    ? '新建 ODF 光纤配线架'
                    : 'New ODF Frame'}
              </h3>
              <button type="button" onClick={() => setShowFrameModal(false)}>
                <X size={16} />
              </button>
            </div>

            {!editingFrame && (
              <div>
                <div className="mb-1 text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '快速容量规格预设' : 'Capacity Preset'}
                </div>
                <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                  {CAPACITY_PRESETS.map(p => (
                    <button
                      key={p.label}
                      type="button"
                      onClick={() =>
                        setFrameForm(f => ({
                          ...f,
                          tray_count: p.trays,
                          ports_per_tray: p.perTray,
                          model: p.model,
                        }))
                      }
                      className={`rounded-lg border px-2 py-1.5 text-[11px] font-medium ${
                        frameForm.tray_count === p.trays && frameForm.ports_per_tray === p.perTray
                          ? 'border-cyan-500 bg-cyan-500/15 text-cyan-600 dark:text-cyan-400'
                          : 'border-slate-500/30'
                      }`}
                    >
                      {p.label}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="grid grid-cols-2 gap-2.5 text-xs">
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '名称 *' : 'Name *'}
                </span>
                <input
                  required
                  value={frameForm.name}
                  onChange={e => setFrameForm(f => ({ ...f, name: e.target.value }))}
                  className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                />
              </label>
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '资产编号' : 'Frame Code'}
                </span>
                <input
                  value={frameForm.frame_code}
                  onChange={e => setFrameForm(f => ({ ...f, frame_code: e.target.value }))}
                  className="mt-1 w-full rounded-lg border px-2.5 py-1.5 font-mono"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                />
              </label>
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '所属站点' : 'Site'}
                </span>
                <select
                  value={frameForm.site_id}
                  onChange={e => setFrameForm(f => ({ ...f, site_id: e.target.value }))}
                  className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                >
                  {sites.map(s => (
                    <option key={s.id} value={s.id}>
                      {getDisplaySiteName(s) || s.site_code}
                    </option>
                  ))}
                </select>
              </label>
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '厂商' : 'Vendor'}
                </span>
                <input
                  value={frameForm.vendor}
                  onChange={e => setFrameForm(f => ({ ...f, vendor: e.target.value }))}
                  className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                />
              </label>
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '型号' : 'Model'}
                </span>
                <input
                  value={frameForm.model}
                  onChange={e => setFrameForm(f => ({ ...f, model: e.target.value }))}
                  className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                />
              </label>
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '接口类型' : 'Connector'}
                </span>
                <select
                  value={frameForm.connector_type}
                  onChange={e => setFrameForm(f => ({ ...f, connector_type: e.target.value }))}
                  className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                >
                  {['LC/UPC', 'LC/APC', 'SC/UPC', 'SC/APC', 'MPO-12', 'MPO-24'].map(c => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '光纤模式' : 'Fiber Mode'}
                </span>
                <select
                  value={frameForm.fiber_mode}
                  onChange={e => setFrameForm(f => ({ ...f, fiber_mode: e.target.value }))}
                  className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                >
                  <option value="mixed">
                    {zh ? '混合（下 2/3 OS2 单模 + 上 1/3 OM4 多模）' : 'Mixed (OS2 + OM4)'}
                  </option>
                  <option value="OS2">OS2 单模</option>
                  <option value="OM4">OM4 多模</option>
                  <option value="OM3">OM3 多模</option>
                </select>
              </label>
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '机房 / 区域' : 'Room'}
                </span>
                <input
                  value={frameForm.room}
                  onChange={e => setFrameForm(f => ({ ...f, room: e.target.value }))}
                  className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                />
              </label>
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '楼层' : 'Floor'}
                </span>
                <input
                  value={frameForm.floor}
                  onChange={e => setFrameForm(f => ({ ...f, floor: e.target.value }))}
                  placeholder="1F"
                  className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                />
              </label>
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '列号' : 'Row'}
                </span>
                <input
                  value={frameForm.row}
                  onChange={e => setFrameForm(f => ({ ...f, row: e.target.value }))}
                  placeholder="ODF-A"
                  className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                />
              </label>
            </div>
            <label className="block text-xs">
              <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                {zh ? '备注' : 'Remarks'}
              </span>
              <input
                value={frameForm.remarks}
                onChange={e => setFrameForm(f => ({ ...f, remarks: e.target.value }))}
                placeholder={zh ? '补充机位说明、光缆路由等备注' : 'Optional remarks…'}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                style={{
                  background: 'var(--input-bg)',
                  borderColor: 'var(--card-border)',
                  color: 'var(--body-text)',
                }}
              />
            </label>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowFrameModal(false)}
                className="rounded-lg border px-3 py-1.5 text-xs"
                style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
              >
                {zh ? '取消' : 'Cancel'}
              </button>
              <button
                type="submit"
                disabled={savingFrame}
                className="rounded-lg bg-cyan-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-cyan-700 disabled:opacity-50"
              >
                {savingFrame ? (zh ? '提交中…' : 'Saving…') : zh ? '保存' : 'Save'}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Edit Tray Modal */}
      {editingTray && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4">
          <div
            className="w-full max-w-sm space-y-3 rounded-2xl border p-4 text-xs shadow-2xl"
            style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
          >
            <div className="flex items-center justify-between">
              <h4 className="font-bold" style={{ color: 'var(--heading-text)' }}>
                {zh ? `编辑熔配盘 ${editingTray.tray_code}` : `Edit Tray ${editingTray.tray_code}`}
              </h4>
              <button type="button" onClick={() => setEditingTray(null)}>
                <X size={15} />
              </button>
            </div>
            <label className="block">
              <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                {zh ? '盘位用途标签' : 'Tray Label'}
              </span>
              <input
                value={trayForm.label}
                onChange={e => setTrayForm(t => ({ ...t, label: e.target.value }))}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                style={{
                  background: 'var(--input-bg)',
                  borderColor: 'var(--card-border)',
                  color: 'var(--body-text)',
                }}
              />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '光纤类型' : 'Fiber Mode'}
                </span>
                <select
                  value={trayForm.fiber_mode}
                  onChange={e => setTrayForm(t => ({ ...t, fiber_mode: e.target.value }))}
                  className="mt-1 w-full rounded-lg border px-2 py-1.5"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                >
                  <option value="OS2">OS2</option>
                  <option value="OM4">OM4</option>
                  <option value="OM3">OM3</option>
                </select>
              </label>
              <label className="block">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '接口类型' : 'Connector'}
                </span>
                <select
                  value={trayForm.connector_type}
                  onChange={e => setTrayForm(t => ({ ...t, connector_type: e.target.value }))}
                  className="mt-1 w-full rounded-lg border px-2 py-1.5"
                  style={{
                    background: 'var(--input-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--body-text)',
                  }}
                >
                  {['LC/UPC', 'LC/APC', 'SC/UPC', 'SC/APC', 'MPO-12'].map(c => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setEditingTray(null)}
                className="rounded-lg border px-3 py-1"
                style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
              >
                {zh ? '取消' : 'Cancel'}
              </button>
              <button
                type="button"
                onClick={() => void handleSaveTray()}
                className="rounded-lg bg-cyan-600 px-3 py-1 font-semibold text-white hover:bg-cyan-700"
              >
                {zh ? '保存' : 'Save'}
              </button>
            </div>
          </div>
        </div>
      )}
      {/* Bidirectional ODF Optical Path Trace Modal (GET /api/odf/path-trace) */}
      {pathTraceOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 p-4"
          onClick={() => setPathTraceOpen(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={zh ? '端到端双向光路追溯' : 'Bidirectional Optical Path Trace'}
            className="flex max-h-[85vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
            style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
            onClick={e => e.stopPropagation()}
          >
            <div
              className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3"
              style={{ borderColor: 'var(--card-border)' }}
            >
              <div className="min-w-0">
                <h3 className="text-sm font-bold" style={{ color: 'var(--heading-text)' }}>
                  {zh ? '端到端双向光路追溯' : 'Bidirectional Optical Path Trace'}
                  {pathTraceTarget ? ` · ${pathTraceTarget.portCode}` : ''}
                </h3>
                <p className="mt-0.5 text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh
                    ? '严格沿 CMDB 显式物理成端与 ODF 级联关系正反向追踪，绝不按名称猜测连接。'
                    : 'Traces strictly along explicit CMDB physical bindings without guessing.'}
                </p>
              </div>
              <div className="flex items-center gap-1.5">
                {(['both', 'a_to_z', 'z_to_a'] as const).map(dir => (
                  <button
                    key={dir}
                    type="button"
                    disabled={!pathTraceTarget || pathTraceLoading}
                    onClick={() =>
                      pathTraceTarget &&
                      void runBidirectionalPathTrace(pathTraceTarget.frameId, pathTraceTarget.portCode, dir)
                    }
                    className={`rounded-md px-2 py-1 text-[11px] font-semibold transition-colors ${
                      pathTraceDirection === dir
                        ? 'bg-cyan-600 text-white'
                        : 'border hover:bg-slate-500/10'
                    }`}
                    style={
                      pathTraceDirection !== dir
                        ? { borderColor: 'var(--card-border)', color: 'var(--body-text)' }
                        : undefined
                    }
                  >
                    {dir === 'both'
                      ? zh
                        ? '双向'
                        : 'Both'
                      : dir === 'a_to_z'
                        ? zh
                          ? '正向 A→Z'
                          : 'A→Z'
                        : zh
                          ? '反向 Z→A'
                          : 'Z→A'}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => setPathTraceOpen(false)}
                  aria-label={zh ? '关闭光路追溯' : 'Close trace'}
                  className="rounded-md p-1 hover:bg-slate-500/10"
                  style={{ color: 'var(--muted-text)' }}
                >
                  <X size={15} />
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto p-4 space-y-3 text-xs">
              {pathTraceLoading ? (
                <div className="py-10 text-center text-xs" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '正在沿物理成端关系追踪光路…' : 'Tracing optical path…'}
                </div>
              ) : pathTraceError ? (
                <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-rose-600 dark:text-rose-300">
                  {pathTraceError}
                </div>
              ) : pathTraceData ? (
                <>
                  {/* Status Banner */}
                  <div
                    className={`flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2 ${
                      pathTraceData.path_status === 'complete'
                        ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                        : pathTraceData.path_status === 'loop' || pathTraceData.path_status === 'disconnected'
                          ? 'border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300'
                          : 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300'
                    }`}
                  >
                    <span className="font-semibold">
                      {zh ? '链路状态：' : 'Path Status: '}
                      {pathTraceData.path_status === 'complete'
                        ? zh
                          ? '完整端到端链路'
                          : 'Complete'
                        : pathTraceData.path_status === 'disconnected'
                          ? zh
                            ? '未连接 / 断链'
                            : 'Disconnected'
                          : pathTraceData.path_status === 'loop'
                            ? zh
                              ? '检测到环路（已中止）'
                              : 'Loop Detected'
                            : pathTraceData.path_status === 'limit'
                              ? zh
                                ? '达到最大跳数上限'
                                : 'Hop Limit Reached'
                              : zh
                                ? '链路不完整（缺少端点或上游映射）'
                                : 'Incomplete'}
                    </span>
                    <span className="font-mono text-[11px]">
                      {zh ? `共 ${pathTraceData.hop_count ?? 0} 跳` : `${pathTraceData.hop_count ?? 0} hops`}
                      {pathTraceData.total_attenuation_db != null
                        ? ` · ${zh ? '累计衰耗' : 'Loss'} ${pathTraceData.total_attenuation_db} dB`
                        : ''}
                    </span>
                  </div>

                  {/* Hop Chain */}
                  {(!pathTraceData.hops || pathTraceData.hops.length === 0) ? (
                    <div className="rounded-lg border p-4 text-center" style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}>
                      {zh ? '当前端口尚无已登记的物理连接记录。' : 'No registered physical connections for this port.'}
                    </div>
                  ) : (
                    <div className="space-y-2">
                      {pathTraceData.hops.map((hop, idx) => (
                        <div
                          key={`${hop.frame_id}-${hop.port_code}-${idx}`}
                          className={`rounded-xl border p-3 ${
                            hop.fault_flag ? 'border-rose-500/50 bg-rose-500/5' : ''
                          }`}
                          style={!hop.fault_flag ? { borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' } : undefined}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-cyan-600/15 font-mono text-[10px] font-bold text-cyan-700 dark:text-cyan-300">
                                {idx + 1}
                              </span>
                              <span className="font-bold" style={{ color: 'var(--heading-text)' }}>
                                {hop.frame_name || hop.frame_code} · <span className="font-mono text-cyan-600 dark:text-cyan-400">{hop.port_code}</span>
                              </span>
                              {hop.fault_flag && (
                                <span className="rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-600 dark:text-rose-300">
                                  {zh ? '故障标记' : 'Fault'}
                                </span>
                              )}
                            </div>
                            <span className="font-mono text-[10px]" style={{ color: 'var(--muted-text)' }}>
                              {hop.fiber_type || 'OS2'} · {hop.connector_type || 'LC/UPC'}
                              {hop.attenuation_db != null ? ` · ${hop.attenuation_db} dB` : ''}
                            </span>
                          </div>
                          <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2 text-[11px]">
                            <div>
                              <span style={{ color: 'var(--muted-text)' }}>{zh ? 'A 端：' : 'A-End: '}</span>
                              <span style={{ color: 'var(--body-text)' }}>
                                {[
                                  hop.a_endpoint?.device_name || hop.a_device_name,
                                  hop.a_endpoint?.interface_name || hop.a_interface_name,
                                  hop.a_endpoint?.rack_name || hop.a_rack_name,
                                ]
                                  .filter(Boolean)
                                  .join(' · ') || (zh ? '未登记' : 'Unassigned')}
                              </span>
                            </div>
                            <div>
                              <span style={{ color: 'var(--muted-text)' }}>{zh ? 'Z 端：' : 'Z-End: '}</span>
                              <span style={{ color: 'var(--body-text)' }}>
                                {[
                                  hop.z_endpoint?.device_name || hop.z_device_name,
                                  hop.z_endpoint?.interface_name || hop.z_interface_name,
                                  hop.z_endpoint?.odf_port_code || hop.z_odf_port_code,
                                  hop.z_endpoint?.peer_label || hop.z_peer_label,
                                ]
                                  .filter((v, i, arr) => Boolean(v) && arr.indexOf(v) === i)
                                  .join(' · ') || (zh ? '未登记' : 'Unassigned')}
                              </span>
                            </div>
                          </div>
                          {(hop.cable_tag || hop.circuit_id) && (
                            <div className="mt-1 text-[10px] font-mono" style={{ color: 'var(--muted-text)' }}>
                              {hop.cable_tag ? `${zh ? '光缆' : 'Cable'}: ${hop.cable_tag}` : ''}
                              {hop.cable_tag && hop.circuit_id ? ' · ' : ''}
                              {hop.circuit_id ? `${zh ? '电路' : 'Circuit'}: ${hop.circuit_id}` : ''}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Diagnostic Warnings */}
                  {pathTraceData.warnings && pathTraceData.warnings.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-semibold" style={{ color: 'var(--heading-text)' }}>
                        {zh ? '诊断提示' : 'Diagnostics'}
                      </div>
                      {pathTraceData.warnings.map((w, i) => (
                        <div
                          key={`${w.code}-${i}`}
                          className="rounded-lg border border-amber-500/35 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-800 dark:text-amber-300"
                        >
                          {w.message || w.code}
                        </div>
                      ))}
                    </div>
                  )}
                </>
              ) : null}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default OdfManagementTab;
