import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, ArrowRight, ChevronRight, Download, Layers, Link2, List, MapPin, MoreHorizontal, Pencil, Plus, Route, Search, Trash2, Upload, X } from 'lucide-react';
import Pagination from '../../components/Pagination';
import { useSystem } from '../../hooks/useSystem';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { useIsMobile } from '../../hooks/useIsMobile';
import { API } from '../RackManagement/constants';
import { ApiError, apiRequest } from '../../api/http';
import { OpticalPathTracePanel } from './OpticalPathTracePanel';
import { DeviceOption, InterfaceOption } from './SearchablePickers';
import { StaticPortImportModal } from './StaticPortImportModal';
import {
  ODF_ALLOCATION_META, ODF_STYLES, OdfApiError, OdfFrameSummary, OdfPortRecord, OdfStats, OdfTraySummary,
  aggregateFramesStats, extractOdfApiError, getDisplaySiteName, getFrameAvailableCores, getPortKey,
  groupTraceHits, isTrayActive, resolvePortState, sortOdfTraysForRackView,
} from './odfUtils';
import { OdfResourceTree, type OdfWorkspaceView } from './OdfResourceTree';
import { OdfFrameOverview } from './OdfFrameOverview';
import { OdfTrayPortMatrix } from './OdfTrayPortMatrix';
import { PortDetailDrawer, PortEditFormState } from './PortDetailDrawer';
import { SafeDeleteFrameModal } from './SafeDeleteFrameModal';
import { buildDcimOdfPath, type DcimOdfTab } from '../../domain/dcimRoutes';

export type { OdfTraySummary, OdfPortRecord, OdfFrameSummary };
export interface OdfManagementProps {
  language: 'zh' | 'en'; initialFrameId?: string; initialPanelId?: string;
  initialTab?: DcimOdfTab; initialSiteId?: string; onNavigateDcim?: (path: string) => void;
  canEdit?: boolean;
}
interface SiteOption { id: string; site_code: string; site_name: string }
interface PathTracePayload {
  start?: { frame_id: string; frame_name: string; frame_code: string; port_code: string };
  direction?: string; path_status?: 'complete' | 'incomplete' | 'disconnected' | 'loop' | 'limit';
  hop_count?: number; total_attenuation_db?: number | null;
  hops?: Array<Record<string, any>>; warnings?: Array<{ code?: string; message?: string; frame_id?: string; port_code?: string }>;
}

async function apiJson<T>(url: string, init?: RequestInit): Promise<T> {
  try {
    const payload = await apiRequest<any>(url, init);
    if (payload?.success === false) throw extractOdfApiError(200, payload);
    return (payload?.data !== undefined ? payload.data : payload) as T;
  } catch (err) {
    if (err instanceof OdfApiError) throw err;
    if (err instanceof ApiError) throw extractOdfApiError(err.status, { detail: err.detail, message: err.message });
    throw err;
  }
}

const CAPACITY_PRESETS = [
  { label: '144 芯 (6×24)', trays: 6, perTray: 24, model: 'GPX147-144F' },
  { label: '288 芯 (12×24)', trays: 12, perTray: 24, model: 'GPX147-288F' },
  { label: '576 芯 (12×48)', trays: 12, perTray: 48, model: 'GPX147-576F' },
  { label: '720 芯 (15×48)', trays: 15, perTray: 48, model: 'GPX147-720F' },
];
const DEFAULT_FRAME_FORM = {
  name: '', frame_code: '', site_id: '', vendor: '', model: '',
  floor: '', room: '', row: '', tray_count: 12, ports_per_tray: 48,
  connector_type: 'LC/UPC', fiber_mode: 'mixed', remarks: '',
};
const DEFAULT_PORT_FORM: PortEditFormState = {
  allocation_status: 'occupied', is_fault: false, fault_reason: '', fiber_type: 'OS2', connector_type: 'LC/UPC',
  a_device_id: '', a_device_name: '', a_interface_name: '', a_rack_name: '',
  z_endpoint_type: 'device', z_device_id: '', z_device_name: '', z_interface_name: '',
  z_odf_frame_id: '', z_odf_port_code: '', z_peer_label: '',
  cable_tag: '', circuit_id: '', attenuation_db: '', remarks: '', pair_next: true,
};
const CONNECTORS = ['LC/UPC', 'LC/APC', 'SC/UPC', 'SC/APC', 'FC/UPC', 'MPO-12', 'MPO-24'];
const PATH_STATUS_META: Record<string, { zh: string; en: string; cls: string }> = {
  complete: { zh: '完整端到端链路', en: 'Complete', cls: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300' },
  disconnected: { zh: '未连接 / 断链', en: 'Disconnected', cls: 'border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300' },
  loop: { zh: '检测到环路（已中止）', en: 'Loop Detected', cls: 'border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300' },
  limit: { zh: '达到最大跳数上限', en: 'Hop Limit Reached', cls: 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300' },
  incomplete: { zh: '链路不完整（缺少端点或上游映射）', en: 'Incomplete', cls: 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300' },
};

const matchTrayByPanelId = (trays: OdfTraySummary[] | undefined, panelId: string) =>
  trays?.find(t => t.id === panelId || String(t.tray_no) === panelId || `tray-${t.tray_no}` === panelId || t.tray_code === panelId);

function buildPortForm(port: OdfPortRecord, activeTray: OdfTraySummary | null): PortEditFormState {
  const resolved = resolvePortState(port);
  const maxTrayPortNo = activeTray?.port_count || (activeTray?.ports?.length ? Math.max(...activeTray.ports.map(p => p.port_no)) : 0);
  return {
    allocation_status: resolved.allocation === 'idle' ? 'occupied' : resolved.allocation,
    is_fault: resolved.hasFault, fault_reason: resolved.faultReason,
    fiber_type: port.fiber_type || activeTray?.fiber_mode || 'OS2',
    connector_type: port.connector_type || activeTray?.connector_type || 'LC/UPC',
    a_device_id: port.a_device_id || '', a_device_name: port.a_device_name || '',
    a_interface_name: port.a_interface_name || '', a_rack_name: port.a_rack_name || '',
    z_endpoint_type: port.z_endpoint_type || 'device', z_device_id: port.z_device_id || '',
    z_device_name: port.z_device_name || '', z_interface_name: port.z_interface_name || '',
    z_odf_frame_id: port.z_odf_frame_id || '', z_odf_port_code: port.z_odf_port_code || '',
    z_peer_label: port.z_peer_label || '', cable_tag: port.cable_tag || '', circuit_id: port.circuit_id || '',
    attenuation_db: port.attenuation_db != null ? String(port.attenuation_db) : '', remarks: port.remarks || '',
    pair_next: resolved.allocation === 'idle' && port.port_no % 2 === 1 && port.port_no < maxTrayPortNo,
  };
}

const resolveInitialWorkspaceView = (initialTab?: DcimOdfTab, initialPanelId?: string): OdfWorkspaceView =>
  initialTab === 'cables' || initialTab === 'trace' ? 'trace' : initialTab === 'jumpers' ? 'ledger' : initialPanelId ? 'tray-matrix' : 'frame-overview';

function useDeviceInterfaces(deviceId: string, endpointType: PortEditFormState['z_endpoint_type'], reloadVersion = 0) {
  const [interfaces, setInterfaces] = useState<InterfaceOption[]>([]);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (endpointType !== 'device' || !deviceId) { setInterfaces([]); setLoading(false); return; }
    let cancelled = false;
    setLoading(true);
    apiJson<InterfaceOption[]>(`${API}/odf/lookup/devices/${encodeURIComponent(deviceId)}/interfaces`)
      .then(list => { if (!cancelled) setInterfaces(list); })
      .catch(() => { if (!cancelled) setInterfaces([]); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [endpointType, deviceId, reloadVersion]);
  return [interfaces, loading] as const;
}

const OdfManagementTab: React.FC<OdfManagementProps> = ({ language, initialFrameId, initialPanelId, initialTab, initialSiteId, onNavigateDcim, canEdit }) => {
  const zh = language === 'zh';
  const { hasModule, isExpiredReadonly } = useSystem();
  const isMobile = useIsMobile();
  const canEditOdf = canEdit ?? (hasModule('dcim') && !isExpiredReadonly);
  const [showStaticPortModal, setShowStaticPortModal] = useState(false);
  const [staticPortsVersion, setStaticPortsVersion] = useState(0);
  const [frames, setFrames] = useState<OdfFrameSummary[]>([]);
  const [allFrames, setAllFrames] = useState<OdfFrameSummary[]>([]);
  const [stats, setStats] = useState<OdfStats | null>(null);
  const [sites, setSites] = useState<SiteOption[]>([]);
  const [devices, setDevices] = useState<DeviceOption[]>([]);
  const [siteFilter, setSiteFilter] = useState(initialSiteId || '');
  const [keyword, setKeyword] = useState('');
  const [debouncedKeyword, setDebouncedKeyword] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [treeCollapsed, setTreeCollapsed] = useState(() =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(max-width: 767px)').matches
      : false,
  );
  const [matrixTheme, setMatrixTheme] = useState<'light' | 'dark'>('light');
  const [headerMenuOpen, setHeaderMenuOpen] = useState(false);
  const [deletingFrame, setDeletingFrame] = useState<OdfFrameSummary | null>(null);
  const [deleteInFlight, setDeleteInFlight] = useState(false);
  const [deleteError, setDeleteError] = useState<OdfApiError | Error | null>(null);
  const [selectedFrameId, setSelectedFrameId] = useState(() => {
    if (initialFrameId) return initialFrameId;
    try { return new URLSearchParams(window.location.search).get('frameId') || ''; } catch { return ''; }
  });
  const [frameDetail, setFrameDetail] = useState<OdfFrameSummary | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [activeView, setActiveView] = useState<OdfWorkspaceView>(() => resolveInitialWorkspaceView(initialTab, initialPanelId));
  const [selectedTrayNo, setSelectedTrayNo] = useState<number | null>(null);
  const [ledgerQuery, setLedgerQuery] = useState('');
  const [ledgerStatusFilter, setLedgerStatusFilter] = useState<'all' | 'occupied' | 'reserved' | 'fault'>('all');
  const [ledgerPage, setLedgerPage] = useState(1);
  const [ledgerPageSize, setLedgerPageSize] = useState(20);
  const workspaceScrollRef = useRef<HTMLDivElement | null>(null);
  const overviewScrollTopRef = useRef(0);
  const listRequestIdRef = useRef(0);
  const detailRequestIdRef = useRef(0);
  const traceReqIdRef = useRef(0);
  const pathTraceReqIdRef = useRef(0);
  const preserveLedgerFrameIdRef = useRef<string | null>(null);
  const pendingTraceTargetRef = useRef<OdfPortRecord | null>(null);
  const lastAppliedPanelIdRef = useRef<string | undefined>(undefined);
  const traceBoxRef = useRef<HTMLDivElement | null>(null);
  const [traceQuery, setTraceQuery] = useState('');
  const [traceResults, setTraceResults] = useState<OdfPortRecord[]>([]);
  const [traceError, setTraceError] = useState('');
  const [traceSearched, setTraceSearched] = useState(false);
  const [tracing, setTracing] = useState(false);
  const [tracePopoverOpen, setTracePopoverOpen] = useState(false);
  const [pathTraceOpen, setPathTraceOpen] = useState(false);
  const [pathTraceLoading, setPathTraceLoading] = useState(false);
  const [pathTraceError, setPathTraceError] = useState('');
  const [pathTraceDirection, setPathTraceDirection] = useState<'both' | 'a_to_z' | 'z_to_a'>('both');
  const [pathTraceTarget, setPathTraceTarget] = useState<{ frameId: string; portCode: string } | null>(null);
  const [pathTraceData, setPathTraceData] = useState<PathTracePayload | null>(null);
  const [selectedPort, setSelectedPort] = useState<OdfPortRecord | null>(null);
  const [drawerMode, setDrawerMode] = useState<'view' | 'edit'>('view');
  const [portForm, setPortForm] = useState<PortEditFormState>(() => ({ ...DEFAULT_PORT_FORM }));
  const [savingPort, setSavingPort] = useState(false);
  const [showFrameModal, setShowFrameModal] = useState(false);
  const [editingFrame, setEditingFrame] = useState<OdfFrameSummary | null>(null);
  const [frameForm, setFrameForm] = useState(() => ({ ...DEFAULT_FRAME_FORM }));
  const [savingFrame, setSavingFrame] = useState(false);
  const [frameModalError, setFrameModalError] = useState('');
  const [editingTray, setEditingTray] = useState<OdfTraySummary | null>(null);
  const [trayForm, setTrayForm] = useState({ label: '', fiber_mode: 'OS2', connector_type: 'LC/UPC' });
  const [savingTray, setSavingTray] = useState(false);
  const [trayModalError, setTrayModalError] = useState('');

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedKeyword(keyword.trim()), keyword.trim() ? 200 : 0);
    return () => window.clearTimeout(timer);
  }, [keyword]);
  useEffect(() => {
    if (!showFrameModal && !editingTray && !pathTraceOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (pathTraceOpen) setPathTraceOpen(false);
      else if (editingTray && !savingTray) { setEditingTray(null); setTrayModalError(''); }
      else if (showFrameModal && !savingFrame) { setShowFrameModal(false); setFrameModalError(''); }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [showFrameModal, editingTray, pathTraceOpen, savingFrame, savingTray]);
  useEffect(() => {
    if (!headerMenuOpen) return;
    const close = () => setHeaderMenuOpen(false);
    const onKeyDown = (e: KeyboardEvent) => { if (e.key === 'Escape') close(); };
    document.addEventListener('click', close);
    document.addEventListener('keydown', onKeyDown);
    return () => { document.removeEventListener('click', close); document.removeEventListener('keydown', onKeyDown); };
  }, [headerMenuOpen]);
  useEffect(() => {
    if (!tracePopoverOpen) return;
    const onMouseDown = (e: MouseEvent) => { if (traceBoxRef.current && !traceBoxRef.current.contains(e.target as Node)) setTracePopoverOpen(false); };
    const onKeyDown = (e: KeyboardEvent) => { if (e.key === 'Escape' && !selectedPort) setTracePopoverOpen(false); };
    document.addEventListener('mousedown', onMouseDown);
    document.addEventListener('keydown', onKeyDown);
    return () => { document.removeEventListener('mousedown', onMouseDown); document.removeEventListener('keydown', onKeyDown); };
  }, [tracePopoverOpen, selectedPort]);

  const loadStats = useCallback(async () => {
    try { setStats((await apiJson<OdfStats>(`${API}/odf/stats`)) || null); } catch { /* list load reports top-level errors */ }
  }, []);
  const loadListAndStats = useCallback(async (opts?: { refreshStats?: boolean }) => {
    const reqId = ++listRequestIdRef.current;
    setLoading(true); setError('');
    try {
      const qs = new URLSearchParams();
      if (siteFilter) qs.set('site_id', siteFilter);
      if (debouncedKeyword) qs.set('keyword', debouncedKeyword);
      const [listData, statsData] = await Promise.all([
        apiJson<OdfFrameSummary[]>(`${API}/odf/frames${qs.toString() ? `?${qs}` : ''}`),
        opts?.refreshStats ? apiJson<OdfStats>(`${API}/odf/stats`) : Promise.resolve(null),
      ]);
      if (reqId !== listRequestIdRef.current) return;
      const nextList = listData || [];
      setFrames(nextList);
      if (!siteFilter && !debouncedKeyword) setAllFrames(nextList);
      if (statsData) setStats(statsData);
      const panelOwner = initialPanelId && lastAppliedPanelIdRef.current !== initialPanelId
        ? nextList.find(f => Boolean(matchTrayByPanelId(f.trays, initialPanelId)))?.id : undefined;
      setSelectedFrameId(prev => (panelOwner || (prev && nextList.some(f => f.id === prev) ? prev : (nextList[0]?.id || ''))));
    } catch (e: any) {
      if (reqId === listRequestIdRef.current) setError(e?.message || (zh ? '加载 ODF 资源失败' : 'Failed to load ODF CMDB'));
    } finally { if (reqId === listRequestIdRef.current) setLoading(false); }
  }, [siteFilter, debouncedKeyword, initialPanelId, zh]);

  const loadFrameDetail = useCallback(async (frameId: string) => {
    const reqId = ++detailRequestIdRef.current;
    if (!frameId) { setFrameDetail(null); setDetailLoading(false); return; }
    setDetailLoading(true);
    try {
      const detail = await apiJson<OdfFrameSummary>(`${API}/odf/frames/${encodeURIComponent(frameId)}/detail`);
      if (reqId !== detailRequestIdRef.current) return;
      setFrameDetail(detail);
      const pending = pendingTraceTargetRef.current;
      if (pending && pending.frame_id === detail.id) {
        pendingTraceTargetRef.current = null;
        const matchedTray = detail.trays?.find(t => t.tray_no === pending.tray_no) || null;
        const freshPort = matchedTray?.ports?.find(p => p.port_no === pending.port_no || p.port_code === pending.port_code) || pending;
        setSelectedTrayNo(pending.tray_no); setActiveView('tray-matrix');
        setSelectedPort(freshPort); setDrawerMode('view'); setPortForm(buildPortForm(freshPort, matchedTray));
        return;
      }
      if (initialPanelId && lastAppliedPanelIdRef.current !== initialPanelId) {
        const panelMatch = matchTrayByPanelId(detail.trays, initialPanelId);
        if (panelMatch) { lastAppliedPanelIdRef.current = initialPanelId; setSelectedTrayNo(panelMatch.tray_no); setActiveView('tray-matrix'); return; }
      }
      setSelectedTrayNo(prev => {
        if (prev != null && detail.trays?.some(t => t.tray_no === prev)) return prev;
        const ordered = sortOdfTraysForRackView(detail.trays);
        const busiest = [...ordered].filter(isTrayActive).sort((a, b) => {
          const rA = a.port_count > 0 ? ((a.occupied_count || 0) + (a.reserved_count || 0)) / a.port_count : 0;
          const rB = b.port_count > 0 ? ((b.occupied_count || 0) + (b.reserved_count || 0)) / b.port_count : 0;
          return Math.abs(rB - rA) > 1e-6 ? rB - rA : a.tray_no - b.tray_no;
        })[0];
        return busiest?.tray_no ?? ordered[0]?.tray_no ?? detail.trays?.[0]?.tray_no ?? null;
      });
    } catch (e: any) {
      if (reqId !== detailRequestIdRef.current) return;
      pendingTraceTargetRef.current = null;
      setError(e?.message || (zh ? '加载 ODF 详情失败' : 'Failed to load ODF detail'));
    } finally { if (reqId === detailRequestIdRef.current) setDetailLoading(false); }
  }, [initialPanelId, zh]);

  useEffect(() => { setSiteFilter(initialSiteId || ''); }, [initialSiteId]);
  useEffect(() => {
    if (!initialFrameId) return;
    if (selectedFrameId !== initialFrameId) { setSelectedFrameId(initialFrameId); setSelectedPort(null); setSelectedTrayNo(null); setFrameDetail(null); }
    const skipReset = preserveLedgerFrameIdRef.current === initialFrameId || pendingTraceTargetRef.current?.frame_id === initialFrameId;
    if (preserveLedgerFrameIdRef.current === initialFrameId) preserveLedgerFrameIdRef.current = null;
    if (!skipReset && !initialPanelId && initialTab !== 'jumpers' && initialTab !== 'cables' && initialTab !== 'trace') setActiveView('frame-overview');
  }, [initialFrameId, initialPanelId, initialTab, selectedFrameId]);
  useEffect(() => {
    if (!initialTab) return;
    if (initialTab === 'cables' || initialTab === 'trace') setActiveView('trace');
    else if (initialTab === 'jumpers') setActiveView('ledger');
    else if (!initialPanelId) setActiveView('frame-overview');
  }, [initialTab, initialPanelId]);
  useEffect(() => {
    if (!initialPanelId) { lastAppliedPanelIdRef.current = undefined; return; }
    if (!frameDetail?.trays?.length || lastAppliedPanelIdRef.current === initialPanelId) return;
    const matchedTray = matchTrayByPanelId(frameDetail.trays, initialPanelId);
    if (matchedTray) { lastAppliedPanelIdRef.current = initialPanelId; setSelectedTrayNo(matchedTray.tray_no); setActiveView('tray-matrix'); }
  }, [initialPanelId, frameDetail]);

  const syncDcimOdfUrl = useCallback((opts: { frameId?: string; panelId?: string; tab?: DcimOdfTab }) => {
    onNavigateDcim?.(buildDcimOdfPath({ ...opts, query: siteFilter ? { siteId: siteFilter } : undefined }));
  }, [onNavigateDcim, siteFilter]);
  const syncTrayUrl = useCallback((tray?: OdfTraySummary | null) =>
    syncDcimOdfUrl(tray?.id ? { panelId: tray.id } : selectedFrameId ? { frameId: selectedFrameId } : { tab: 'frames' }), [syncDcimOdfUrl, selectedFrameId]);

  useEffect(() => { void loadStats(); }, [loadStats]);
  useEffect(() => { void loadListAndStats(); }, [loadListAndStats]);
  useEffect(() => { void loadFrameDetail(selectedFrameId); }, [selectedFrameId, loadFrameDetail]);
  const reloadDevices = useCallback(() => {
    apiJson<DeviceOption[]>(`${API}/odf/lookup/devices?limit=150`).then(setDevices).catch(() => {});
  }, []);
  useEffect(() => {
    apiJson<SiteOption[]>(`${API}/cmdb/sites`).then(setSites).catch(() => setError(prev => prev || (zh ? '站点列表加载失败' : 'Failed to load site list')));
    reloadDevices();
  }, [zh, reloadDevices]);
  useEffect(() => { if (siteFilter) apiJson<OdfFrameSummary[]>(`${API}/odf/frames`).then(list => setAllFrames(list || [])).catch(() => {}); }, [siteFilter]);

  const prevSelectedFrameIdRef = useRef(selectedFrameId);
  useEffect(() => {
    const prevId = prevSelectedFrameIdRef.current;
    prevSelectedFrameIdRef.current = selectedFrameId;
    if (prevId && prevId !== selectedFrameId) {
      setSelectedPort(null); setDrawerMode('view'); setEditingTray(null);
      const pending = pendingTraceTargetRef.current;
      if (!pending || pending.frame_id !== selectedFrameId) { setSelectedTrayNo(null); setActiveView(prev => (prev === 'tray-matrix' ? 'frame-overview' : prev)); }
    }
  }, [selectedFrameId]);
  useEffect(() => { if (selectedPort && selectedPort.frame_id !== selectedFrameId) { setSelectedPort(null); setDrawerMode('view'); } }, [selectedFrameId, selectedPort]);
  useEffect(() => {
    if (!selectedPort || !frameDetail) return;
    if (selectedPort.frame_id !== frameDetail.id) { setSelectedPort(null); setDrawerMode('view'); return; }
    const fresh = frameDetail.trays?.find(t => t.tray_no === selectedPort.tray_no)?.ports?.find(p => p.port_no === selectedPort.port_no);
    if (fresh && fresh !== selectedPort && fresh.updated_at !== selectedPort.updated_at) setSelectedPort(fresh);
  }, [frameDetail, selectedPort]);
  useEffect(() => {
    if (activeView !== 'frame-overview' || !workspaceScrollRef.current) return;
    const apply = () => { if (workspaceScrollRef.current) workspaceScrollRef.current.scrollTop = overviewScrollTopRef.current; };
    if (typeof requestAnimationFrame === 'function') { const id = requestAnimationFrame(apply); return () => cancelAnimationFrame(id); }
    apply();
  }, [activeView]);

  const searchRemoteDevices = useCallback((q: string) => apiJson<DeviceOption[]>(`${API}/odf/lookup/devices?q=${encodeURIComponent(q)}&limit=60`), []);
  const [aInterfaces, loadingAInterfaces] = useDeviceInterfaces(portForm.a_device_id, 'device', staticPortsVersion);
  const [zInterfaces, loadingZInterfaces] = useDeviceInterfaces(portForm.z_device_id, portForm.z_endpoint_type, staticPortsVersion);
  const handleStaticPortsUpdated = useCallback(() => {
    reloadDevices();
    setStaticPortsVersion(v => v + 1);
  }, [reloadDevices]);
  const currentFrameDetail = useMemo(() => (frameDetail?.id === selectedFrameId ? frameDetail : null), [frameDetail, selectedFrameId]);
  const sitesById = useMemo(() => new Map(sites.map(s => [s.id, s])), [sites]);
  const framesById = useMemo(() => new Map(frames.map(f => [f.id, f])), [frames]);
  const activeFrameSummary = useMemo(() => currentFrameDetail || framesById.get(selectedFrameId) || null, [currentFrameDetail, framesById, selectedFrameId]);
  const activeTray = useMemo(() => {
    if (!currentFrameDetail?.trays?.length) return null;
    if (selectedTrayNo != null) { const m = currentFrameDetail.trays.find(t => t.tray_no === selectedTrayNo); if (m) return m; }
    return sortOdfTraysForRackView(currentFrameDetail.trays)[0] || currentFrameDetail.trays[0] || null;
  }, [currentFrameDetail, selectedTrayNo]);
  const selectedPortTray = useMemo(() => (selectedPort && currentFrameDetail?.trays?.find(t => t.tray_no === selectedPort.tray_no)) || activeTray, [selectedPort, currentFrameDetail, activeTray]);
  const isFiltered = Boolean(siteFilter || keyword.trim());
  const globalStats = useMemo(() => (isFiltered ? aggregateFramesStats(frames) : stats), [isFiltered, frames, stats]);
  const headerScopeSummary = useMemo(() => {
    const src = activeView === 'trace' ? null : (activeFrameSummary || globalStats);
    if (!src) return null;
    const total = Math.max(0, Number(src.total_cores || 0)), occupied = Math.max(0, Number(src.occupied_cores || 0));
    const reserved = Math.max(0, Number(src.reserved_cores || 0)), fault = Math.max(0, Number(src.fault_cores || 0));
    return {
      scopeLabel: activeFrameSummary ? (zh ? '当前 ODF' : 'Current ODF') : isFiltered ? (zh ? '当前筛选' : 'Filtered') : (zh ? '全局' : 'Global'),
      total, occupied, reserved, fault,
      available: activeFrameSummary ? getFrameAvailableCores(activeFrameSummary) : Math.max(0, total - occupied - reserved),
    };
  }, [activeView, activeFrameSummary, globalStats, isFiltered, zh]);

  const breadcrumbItems = useMemo<Array<{ label: string; onClick?: () => void }>>(() => {
    const goRoot = () => { setSiteFilter(''); setKeyword(''); setSelectedPort(null); setActiveView('frame-overview'); onNavigateDcim?.(buildDcimOdfPath({ tab: 'frames' })); };
    const goCurrentFrame = () => { setActiveView('frame-overview'); onNavigateDcim?.(buildDcimOdfPath(selectedFrameId ? { frameId: selectedFrameId } : { tab: 'frames' })); };
    if (activeView === 'trace') return [{ label: zh ? '光配管理' : 'ODF', onClick: goCurrentFrame }, { label: zh ? '光缆与光路' : 'Cables & Paths' }];
    const items: Array<{ label: string; onClick?: () => void }> = [
      { label: zh ? '光配管理' : 'ODF', onClick: activeFrameSummary || siteFilter || keyword.trim() || activeView !== 'frame-overview' ? goRoot : undefined },
    ];
    if (activeFrameSummary) {
      const siteId = activeFrameSummary.site_id || '', siteName = getDisplaySiteName(activeFrameSummary, sitesById);
      if (siteName) items.push({ label: siteName, onClick: () => { setSiteFilter(siteId); setKeyword(''); setSelectedPort(null); setActiveView('frame-overview'); onNavigateDcim?.(buildDcimOdfPath({ tab: 'frames', query: siteId ? { siteId } : undefined })); } });
      const roomName = activeFrameSummary.room?.trim();
      if (roomName) items.push({ label: roomName, onClick: () => { if (siteId) setSiteFilter(siteId); setKeyword(roomName); setSelectedPort(null); setActiveView('frame-overview'); onNavigateDcim?.(buildDcimOdfPath({ tab: 'frames', query: siteId ? { siteId } : undefined })); } });
      items.push({ label: activeFrameSummary.name, onClick: activeView === 'tray-matrix' || activeView === 'ledger' ? goCurrentFrame : undefined });
      if (activeView === 'tray-matrix' && activeTray) items.push({ label: activeTray.tray_code });
    } else if (siteFilter) {
      const siteName = getDisplaySiteName(sitesById.get(siteFilter));
      if (siteName) items.push({ label: siteName });
    }
    return items;
  }, [zh, activeFrameSummary, sitesById, activeView, activeTray, siteFilter, keyword, selectedFrameId, onNavigateDcim]);

  const saveOverviewScrollIfNeeded = useCallback(() => {
    if (activeView === 'frame-overview' && workspaceScrollRef.current) overviewScrollTopRef.current = workspaceScrollRef.current.scrollTop;
  }, [activeView]);
  const handleSelectFrame = useCallback((nextFrameId: string) => {
    if (nextFrameId === selectedFrameId) { if (activeView === 'trace') { setActiveView('frame-overview'); syncDcimOdfUrl({ frameId: nextFrameId }); } return; }
    pendingTraceTargetRef.current = null; overviewScrollTopRef.current = 0;
    setSelectedPort(null); setDrawerMode('view'); setEditingTray(null); setSelectedTrayNo(null); setFrameDetail(null); setHeaderMenuOpen(false);
    setSelectedFrameId(nextFrameId);
    if (activeView === 'ledger') { preserveLedgerFrameIdRef.current = nextFrameId; setActiveView('ledger'); } else setActiveView('frame-overview');
    syncDcimOdfUrl({ frameId: nextFrameId });
  }, [selectedFrameId, activeView, syncDcimOdfUrl]);
  const handleSelectTray = useCallback((trayNo: number) => {
    saveOverviewScrollIfNeeded();
    if (selectedPort && selectedPort.tray_no !== trayNo) { setSelectedPort(null); setDrawerMode('view'); }
    setSelectedTrayNo(trayNo); setActiveView('tray-matrix');
    if (workspaceScrollRef.current) workspaceScrollRef.current.scrollTop = 0;
    syncTrayUrl(currentFrameDetail?.trays?.find(t => t.tray_no === trayNo));
  }, [saveOverviewScrollIfNeeded, selectedPort, currentFrameDetail, syncTrayUrl]);
  const handleBackToOverview = useCallback(() => { setActiveView('frame-overview'); syncDcimOdfUrl(selectedFrameId ? { frameId: selectedFrameId } : { tab: 'frames' }); }, [selectedFrameId, syncDcimOdfUrl]);
  const inspectPort = useCallback((port: OdfPortRecord, initialMode: 'view' | 'edit' = 'view', trayOverride?: OdfTraySummary | null) => {
    const targetTray = trayOverride || currentFrameDetail?.trays?.find(t => t.tray_no === port.tray_no) || activeTray;
    setSelectedTrayNo(port.tray_no); setSelectedPort(port); setDrawerMode(initialMode); setPortForm(buildPortForm(port, targetTray));
  }, [currentFrameDetail, activeTray]);
  const handleSelectOverviewTrayPort = useCallback((trayNo: number, port: OdfPortRecord) => {
    saveOverviewScrollIfNeeded();
    const targetTray = currentFrameDetail?.trays?.find(t => t.tray_no === trayNo) || null;
    setSelectedTrayNo(trayNo); setActiveView('tray-matrix'); setSelectedPort(port); setDrawerMode('view'); setPortForm(buildPortForm(port, targetTray));
    if (workspaceScrollRef.current) workspaceScrollRef.current.scrollTop = 0;
    syncTrayUrl(targetTray);
  }, [saveOverviewScrollIfNeeded, currentFrameDetail, syncTrayUrl]);
  const handleSwitchWorkspaceTab = useCallback((nextView: OdfWorkspaceView) => {
    if (nextView === activeView) return;
    saveOverviewScrollIfNeeded();
    if (nextView === 'tray-matrix') {
      const fb = activeTray || currentFrameDetail?.trays?.[0] || null;
      if (fb && selectedTrayNo == null) setSelectedTrayNo(fb.tray_no);
      setActiveView('tray-matrix');
      if (workspaceScrollRef.current) workspaceScrollRef.current.scrollTop = 0;
      syncTrayUrl(fb); return;
    }
    setActiveView(nextView);
    if (nextView === 'frame-overview') syncDcimOdfUrl(selectedFrameId ? { frameId: selectedFrameId } : { tab: 'frames' });
    else if (nextView === 'ledger') syncDcimOdfUrl({ tab: 'jumpers' });
    else if (nextView === 'trace') { setSelectedPort(null); syncDcimOdfUrl({ tab: 'trace' }); }
  }, [activeView, saveOverviewScrollIfNeeded, activeTray, currentFrameDetail, selectedTrayNo, selectedFrameId, syncDcimOdfUrl, syncTrayUrl]);

  const mutatePort = async (operation: 'save' | 'release' | 'fault', buildBody: (port: OdfPortRecord) => Record<string, unknown>) => {
    if (!selectedPort || !currentFrameDetail || selectedPort.frame_id !== currentFrameDetail.id) return;
    setSavingPort(true); setError('');
    try {
      const path = `${API}/odf/frames/${encodeURIComponent(currentFrameDetail.id)}/ports/${selectedPort.tray_no}/${selectedPort.port_no}`;
      const faultOnly = operation === 'fault';
      await apiJson(faultOnly ? `${path}/fault` : path, { method: faultOnly ? 'PATCH' : 'PUT', body: JSON.stringify(buildBody(selectedPort)) });
      if (!faultOnly) setDrawerMode('view');
      await Promise.all([loadFrameDetail(currentFrameDetail.id), loadListAndStats({ refreshStats: true })]);
    } catch (e: any) {
      const fb = { save: zh ? '保存端口绑定失败' : 'Failed to save port binding', release: zh ? '释放端口失败' : 'Failed to release port', fault: zh ? '更新故障标记失败' : 'Failed to toggle port fault' };
      setError(e?.message || fb[operation]);
    } finally { setSavingPort(false); }
  };
  const handleSavePort = () => {
    const rawAtt = portForm.attenuation_db.trim();
    let attenuation_db: number | null = null;
    if (rawAtt !== '') {
      const parsed = Number(rawAtt);
      if (!Number.isFinite(parsed) || parsed < 0) { setError(zh ? '衰耗值必须为非负有效数字' : 'Attenuation must be a non-negative finite number'); return; }
      attenuation_db = parsed;
    }
    if (portForm.allocation_status === 'idle') {
      return mutatePort('save', () => ({
        status: portForm.is_fault ? 'fault' : 'idle', allocation_state: 'idle', fault_flag: portForm.is_fault,
        fault_reason: portForm.is_fault ? portForm.fault_reason.trim() : '', fiber_type: portForm.fiber_type,
        connector_type: portForm.connector_type, remarks: portForm.remarks, pair_next: false,
      }));
    }
    const { allocation_status, is_fault, attenuation_db: _rawAtt, ...rest } = portForm;
    return mutatePort('save', () => ({
      ...rest, status: is_fault ? 'fault' : allocation_status, allocation_state: allocation_status,
      fault_flag: is_fault, fault_reason: is_fault ? portForm.fault_reason.trim() : '', attenuation_db,
    }));
  };
  const handleReleasePort = () => mutatePort('release', () => ({ status: 'idle', allocation_state: 'idle', fault_flag: false, fault_reason: '', pair_next: false }));
  const handleTogglePortFault = (nextFault: boolean) => mutatePort('fault', port => ({
    fault_flag: nextFault, fault_reason: nextFault ? (port.fault_reason || (zh ? '人工标记故障' : 'Manual fault flag')) : '',
  }));

  const openCreateFrameModal = () => {
    setEditingFrame(null); setFrameModalError('');
    setFrameForm({ ...DEFAULT_FRAME_FORM, name: '', frame_code: '', site_id: siteFilter || sites[0]?.id || '', floor: '', room: '', row: '' });
    setShowFrameModal(true);
  };
  const openEditFrameModal = (frame: OdfFrameSummary) => {
    setHeaderMenuOpen(false); setFrameModalError(''); setEditingFrame(frame);
    setFrameForm({
      name: frame.name, frame_code: frame.frame_code, site_id: frame.site_id, vendor: frame.vendor || '', model: frame.model || '',
      floor: frame.floor || '', room: frame.room || '', row: frame.row || '', tray_count: frame.tray_count, ports_per_tray: frame.ports_per_tray,
      connector_type: frame.connector_type || 'LC/UPC', fiber_mode: frame.fiber_mode || 'OS2', remarks: frame.remarks || '',
    });
    setShowFrameModal(true);
  };
  const handleSaveFrame = async (e: React.FormEvent) => {
    e.preventDefault(); setSavingFrame(true); setFrameModalError(''); setError('');
    try {
      if (editingFrame) {
        const { tray_count: _tc, ports_per_tray: _ppt, ...updateBody } = frameForm;
        const updated = await apiJson<OdfFrameSummary>(`${API}/odf/frames/${encodeURIComponent(editingFrame.id)}`, { method: 'PUT', body: JSON.stringify(updateBody) });
        if (updated.id === selectedFrameId) setFrameDetail(updated);
      } else {
        const created = await apiJson<OdfFrameSummary>(`${API}/odf/frames`, { method: 'POST', body: JSON.stringify(frameForm) });
        setSelectedPort(null); setSelectedTrayNo(null); setSelectedFrameId(created.id); setFrameDetail(created); setActiveView('frame-overview');
        syncDcimOdfUrl({ frameId: created.id });
      }
      setShowFrameModal(false); await loadListAndStats({ refreshStats: true });
    } catch (err: any) { setFrameModalError(err?.message || (zh ? '保存 ODF 配线架失败' : 'Save ODF failed')); }
    finally { setSavingFrame(false); }
  };
  const openDeleteFrameModal = (frame: OdfFrameSummary) => { setHeaderMenuOpen(false); setDeleteError(null); setDeletingFrame(frame); };
  const handleConfirmDeleteFrame = async () => {
    if (!deletingFrame) return;
    setDeleteInFlight(true); setDeleteError(null);
    try {
      await apiJson(`${API}/odf/frames/${encodeURIComponent(deletingFrame.id)}`, { method: 'DELETE' });
      if (selectedFrameId === deletingFrame.id) { setSelectedPort(null); setSelectedTrayNo(null); setFrameDetail(null); }
      setDeletingFrame(null); await loadListAndStats({ refreshStats: true });
    } catch (err: any) { setDeleteError(err instanceof Error ? err : new Error(String(err))); }
    finally { setDeleteInFlight(false); }
  };
  const openEditTrayModal = useCallback((tray: OdfTraySummary) => {
    setTrayModalError(''); setEditingTray(tray);
    setTrayForm({ label: tray.label || '', fiber_mode: tray.fiber_mode || 'OS2', connector_type: tray.connector_type || 'LC/UPC' });
  }, []);
  const handleSaveTray = async () => {
    if (!editingTray || !currentFrameDetail || savingTray) return;
    setSavingTray(true); setTrayModalError('');
    try {
      await apiJson(`${API}/odf/trays/${encodeURIComponent(editingTray.id)}`, { method: 'PUT', body: JSON.stringify(trayForm) });
      setEditingTray(null); await Promise.all([loadFrameDetail(currentFrameDetail.id), loadListAndStats({ refreshStats: true })]);
    } catch (err: any) { setTrayModalError(err?.message || (zh ? '更新熔配盘失败' : 'Failed to update tray')); }
    finally { setSavingTray(false); }
  };

  const executeGlobalTrace = useCallback(async (rawQuery: string) => {
    const q = rawQuery.trim();
    if (!q) { setTraceResults([]); setTraceError(''); setTraceSearched(false); setTracePopoverOpen(false); return; }
    const reqId = ++traceReqIdRef.current;
    setTracing(true); setTraceError(''); setTraceSearched(true); setTracePopoverOpen(true);
    try {
      const hits = (await apiJson<OdfPortRecord[]>(`${API}/odf/trace?q=${encodeURIComponent(q)}`)) || [];
      if (reqId === traceReqIdRef.current) setTraceResults(hits);
    } catch (err: any) {
      if (reqId === traceReqIdRef.current) { setTraceResults([]); setTraceError(err?.message || (zh ? '光路检索失败' : 'Trace query failed')); }
    } finally { if (reqId === traceReqIdRef.current) setTracing(false); }
  }, [zh]);
  const runBidirectionalPathTrace = useCallback(async (frameId: string, portCode: string, direction: 'both' | 'a_to_z' | 'z_to_a' = 'both') => {
    const reqId = ++pathTraceReqIdRef.current;
    setPathTraceOpen(true); setPathTraceLoading(true); setPathTraceError(''); setPathTraceDirection(direction); setPathTraceTarget({ frameId, portCode });
    try {
      const res = await apiJson<PathTracePayload>(`${API}/odf/path-trace?frame_id=${encodeURIComponent(frameId)}&port_code=${encodeURIComponent(portCode)}&direction=${encodeURIComponent(direction)}`);
      if (reqId === pathTraceReqIdRef.current) setPathTraceData(res || null);
    } catch (err: any) {
      if (reqId === pathTraceReqIdRef.current) { setPathTraceError(err?.message || (zh ? '光路追溯请求失败' : 'Optical path trace failed')); setPathTraceData(null); }
    } finally { if (reqId === pathTraceReqIdRef.current) setPathTraceLoading(false); }
  }, [zh]);
  const handleTraceFromDrawer = (port: OdfPortRecord) => {
    if (port.frame_id && port.port_code) { void runBidirectionalPathTrace(port.frame_id, port.port_code, 'both'); return; }
    const q = port.circuit_id || port.cable_tag || port.port_code;
    setTraceQuery(q); void executeGlobalTrace(q);
  };
  const handleSelectTraceHit = (hit: OdfPortRecord) => {
    setTracePopoverOpen(false); saveOverviewScrollIfNeeded();
    if (hit.frame_id !== selectedFrameId) {
      pendingTraceTargetRef.current = hit; setSelectedPort(null); setSelectedTrayNo(hit.tray_no);
      setFrameDetail(null); setSelectedFrameId(hit.frame_id); setActiveView('tray-matrix');
      syncDcimOdfUrl({ frameId: hit.frame_id }); return;
    }
    const targetTray = currentFrameDetail?.trays?.find(t => t.tray_no === hit.tray_no) || null;
    const freshPort = targetTray?.ports?.find(p => p.port_no === hit.port_no || p.port_code === hit.port_code) || hit;
    setSelectedTrayNo(hit.tray_no); setActiveView('tray-matrix'); inspectPort(freshPort, 'view', targetTray);
  };
  const groupedTrace = useMemo(() => groupTraceHits(traceResults, framesById), [traceResults, framesById]);

  const handleExportCsv = () => {
    if (!currentFrameDetail) return;
    const header = zh
      ? ['ODF配线架', '端子编号', '占用状态', '故障标记', '光纤类型', 'A端设备', 'A端接口', 'Z端类型', 'Z端设备/对端', 'Z端接口/端子', '光缆标签', '电路号', '衰耗(dB)', '备注']
      : ['ODF Frame', 'Port Code', 'Allocation', 'Fault Flag', 'Fiber Type', 'A-End Device', 'A-End Interface', 'Z-End Type', 'Z-End Peer', 'Z-End Interface/Port', 'Cable Tag', 'Circuit ID', 'Attenuation (dB)', 'Remarks'];
    const csvCell = (v: unknown) => { const s = String(v ?? ''); return `"${(/^[=+\-@\t\r]/.test(s) ? `'${s}` : s).replace(/"/g, '""')}"`; };
    const rows = (currentFrameDetail.active_links || []).map(l => {
      const st = resolvePortState(l);
      return [
        currentFrameDetail.name, l.port_code, zh ? ODF_ALLOCATION_META[st.allocation].zh : (ODF_ALLOCATION_META[st.allocation].freeEn ?? ODF_ALLOCATION_META[st.allocation].en),
        st.hasFault ? (zh ? '故障' : 'Fault') : (zh ? '无' : 'None'), l.fiber_type, l.a_device_name, l.a_interface_name, l.z_endpoint_type,
        l.z_endpoint_type === 'device' ? l.z_device_name : l.z_peer_label, l.z_endpoint_type === 'device' ? l.z_interface_name : l.z_odf_port_code,
        l.cable_tag, l.circuit_id, l.attenuation_db ?? '', l.remarks,
      ];
    });
    const url = URL.createObjectURL(new Blob(['\uFEFF' + [header, ...rows].map(r => r.map(csvCell).join(',')).join('\n')], { type: 'text/csv;charset=utf-8;' }));
    Object.assign(document.createElement('a'), { href: url, download: `${currentFrameDetail.name}-ODF-cross-connects.csv` }).click();
    URL.revokeObjectURL(url);
  };

  const filteredLedgerLinks = useMemo(() => {
    const q = ledgerQuery.trim().toLowerCase();
    return (currentFrameDetail?.active_links || []).filter(link => {
      const st = resolvePortState(link);
      if (ledgerStatusFilter === 'fault' && !st.hasFault) return false;
      if ((ledgerStatusFilter === 'occupied' || ledgerStatusFilter === 'reserved') && st.allocation !== ledgerStatusFilter) return false;
      if (!q) return true;
      return [link.port_code, link.a_device_name, link.a_interface_name, link.z_device_name, link.z_interface_name, link.z_peer_label, link.z_odf_port_code, link.cable_tag, link.circuit_id]
        .filter(Boolean).join(' ').toLowerCase().includes(q);
    });
  }, [currentFrameDetail?.active_links, ledgerQuery, ledgerStatusFilter]);
  useEffect(() => { setLedgerPage(1); }, [selectedFrameId, ledgerQuery, ledgerStatusFilter, ledgerPageSize]);
  const effectiveLedgerPage = Math.min(ledgerPage, Math.max(1, Math.ceil(filteredLedgerLinks.length / ledgerPageSize)));
  const paginatedLedgerLinks = useMemo(() => filteredLedgerLinks.slice((effectiveLedgerPage - 1) * ledgerPageSize, effectiveLedgerPage * ledgerPageSize), [filteredLedgerLinks, effectiveLedgerPage, ledgerPageSize]);
  const activeLinksCount = currentFrameDetail?.active_links?.length ?? 0;
  const selectedPortId = selectedPort ? getPortKey(selectedPort, selectedPort.frame_id, selectedPort.tray_no) : null;
  const pathStatusMeta = PATH_STATUS_META[pathTraceData?.path_status || 'incomplete'] || PATH_STATUS_META.incomplete;
  const closePopoverBtn = (
    <button type="button" onClick={() => setTracePopoverOpen(false)} className="rounded p-1 hover:bg-slate-500/10" style={ODF_STYLES.muted} aria-label={zh ? '关闭搜索结果' : 'Close search results'}>
      <X size={13} />
    </button>
  );
  const renderFrameInput = (key: 'name' | 'frame_code' | 'vendor' | 'model' | 'room' | 'floor' | 'row', label: string, placeholder?: string) => (
    <label className="block">
      <span className="text-[11px]" style={ODF_STYLES.muted}>{label}</span>
      <input required={key === 'name'} value={frameForm[key]} onChange={e => setFrameForm(f => ({ ...f, [key]: e.target.value }))} placeholder={placeholder}
        className={`mt-1 w-full rounded-lg border px-2.5 py-1.5${key === 'frame_code' ? ' font-mono' : ''}`} style={ODF_STYLES.input} />
    </label>
  );

  return (
    <div className="flex h-full min-h-0 flex-col gap-2.5 overflow-hidden p-3" data-odf-workbench="p0">
      <header className="relative shrink-0 rounded-xl border" style={ODF_STYLES.card}>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5" style={ODF_STYLES.border}>
          <nav aria-label={zh ? '光配管理路径' : 'ODF Breadcrumb'} className="flex min-w-0 items-center gap-1 text-xs">
            {breadcrumbItems.map((item, idx) => {
              const isLast = idx === breadcrumbItems.length - 1;
              return (
                <React.Fragment key={`${item.label}-${idx}`}>
                  {idx > 0 && <ChevronRight size={12} className="shrink-0 opacity-45" />}
                  {!isLast && item.onClick ? (
                    <button type="button" onClick={item.onClick} className="truncate rounded px-1 py-0.5 font-medium transition-colors hover:bg-slate-500/10 hover:text-cyan-600 dark:hover:text-cyan-400" style={ODF_STYLES.muted} title={item.label}>{item.label}</button>
                  ) : (
                    <span className={`truncate px-0.5 ${isLast ? 'font-bold' : 'font-medium'}`} style={isLast ? ODF_STYLES.heading : ODF_STYLES.muted} title={item.label}>{item.label}</span>
                  )}
                </React.Fragment>
              );
            })}
          </nav>
          <div className="flex flex-wrap items-center gap-2">
            {headerScopeSummary && (
              <div data-odf-summary-strip="true" className="flex flex-wrap items-center gap-1.5 text-[11px]">
                <span className="rounded border px-1.5 py-0.5 text-[10px] font-semibold" style={ODF_STYLES.hoverMuted}>{headerScopeSummary.scopeLabel}</span>
                <span className="font-mono tabular-nums" style={ODF_STYLES.body}>
                  {zh ? '容量 ' : 'Cap '}<strong>{headerScopeSummary.total}</strong>{zh ? ' 芯 · 已占用 ' : 'F · Used '}
                  <strong className="text-blue-600 dark:text-blue-400">{headerScopeSummary.occupied}</strong>{zh ? ' · 预留 ' : ' · Res '}
                  <strong className="text-amber-600 dark:text-amber-400">{headerScopeSummary.reserved}</strong>{zh ? ' · 可分配 ' : ' · Free '}
                  <strong>{headerScopeSummary.available}</strong>{zh ? ' · 故障 ' : ' · Fault '}
                  <strong className={headerScopeSummary.fault > 0 ? 'text-rose-600 dark:text-rose-400' : ''}>{headerScopeSummary.fault}</strong>
                </span>
              </div>
            )}
            {canEditOdf && (
              <button
                type="button"
                onClick={() => setShowStaticPortModal(true)}
                className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-semibold transition-colors hover:bg-slate-500/10"
                style={ODF_STYLES.borderedBody}
                title={zh ? '登记静态端口或批量 CSV 导入（支持无 IP 设备）' : 'Register static ports or bulk import CSV (supports no-IP devices)'}
              >
                <Upload size={12} />{zh ? '静态端口' : 'Static Ports'}
              </button>
            )}
            <button type="button" onClick={openCreateFrameModal} className="inline-flex items-center gap-1 rounded-lg bg-cyan-600 px-2.5 py-1 text-xs font-semibold text-white transition-colors hover:bg-cyan-700">
              <Plus size={13} />{zh ? '新建 ODF' : 'New ODF'}
            </button>
            {activeFrameSummary && activeView !== 'trace' && (
              <div className="relative">
                <button type="button" onClick={e => { e.stopPropagation(); setHeaderMenuOpen(p => !p); }}
                  className="inline-flex items-center justify-center rounded-lg border p-1 transition-colors hover:bg-slate-500/10" style={ODF_STYLES.borderedBody}
                  aria-label={zh ? `当前 ODF 操作 ${activeFrameSummary.name}` : `Frame actions for ${activeFrameSummary.name}`}
                  aria-haspopup="menu" aria-expanded={headerMenuOpen} title={zh ? '更多配线架操作' : 'Frame actions'}>
                  <MoreHorizontal size={14} />
                </button>
                {headerMenuOpen && (
                  <div role="menu" onClick={e => e.stopPropagation()} className="absolute right-0 top-8 z-40 w-36 rounded-lg border py-1 text-xs shadow-lg" style={ODF_STYLES.card}>
                    <button type="button" role="menuitem" onClick={() => openEditFrameModal(activeFrameSummary)} className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-slate-500/10" style={ODF_STYLES.body}><Pencil size={12} />{zh ? '编辑配线架' : 'Edit Frame'}</button>
                    <button type="button" role="menuitem" onClick={() => openDeleteFrameModal(activeFrameSummary)} className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-rose-600 hover:bg-rose-500/10 dark:text-rose-400"><Trash2 size={12} />{zh ? '安全删除' : 'Safe Delete'}</button>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-1.5">
          <div role="tablist" aria-label={zh ? '光配视图切换' : 'ODF Workspace Views'} className="inline-flex max-md:max-w-full max-md:overflow-x-auto items-center rounded-lg p-0.5 text-xs" style={{ background: 'var(--app-hover-bg)', border: '1px solid var(--card-border)' }}>
            {([
              { id: 'frame-overview', label: zh ? '配线架' : 'Frame', icon: Layers },
              { id: 'ledger', label: `${zh ? '跳纤台账' : 'Ledger'}${activeLinksCount > 0 ? ` (${activeLinksCount})` : ''}`, icon: List },
              { id: 'trace', label: zh ? '光缆与光路' : 'Cables & Paths', icon: Route },
            ] as const).map(({ id, label, icon: Icon }) => {
              const active = id === 'frame-overview' ? (activeView === 'frame-overview' || activeView === 'tray-matrix') : activeView === id;
              return (
                <button key={id} type="button" role="tab" aria-selected={active} onClick={() => handleSwitchWorkspaceTab(id)}
                  className={`inline-flex shrink-0 whitespace-nowrap items-center gap-1.5 rounded-md px-2.5 py-1 font-semibold transition-all ${active ? 'bg-cyan-600 text-white shadow-xs' : 'hover:bg-slate-500/10'}`}
                  style={active ? undefined : ODF_STYLES.muted}>
                  <Icon size={12} /><span>{label}</span>
                </button>
              );
            })}
          </div>
          <div className="flex min-w-0 flex-1 max-md:!basis-full items-center justify-end gap-2 sm:flex-initial">
            <div ref={traceBoxRef} className="relative min-w-0 flex-1 sm:w-72 md:w-80 lg:w-96 sm:flex-initial">
              <form onSubmit={e => { e.preventDefault(); void executeGlobalTrace(traceQuery); }} className="flex items-center gap-1 rounded-lg border px-2 py-1" style={ODF_STYLES.inputShell}>
                <Search size={13} className="shrink-0 text-cyan-600 dark:text-cyan-400" />
                <input value={traceQuery} onChange={e => setTraceQuery(e.target.value)}
                  onFocus={() => { if (traceSearched || traceResults.length > 0) setTracePopoverOpen(true); }}
                  placeholder={zh ? '搜索设备 / 接口 / 端子…' : 'Search device / interface / port…'}
                  aria-label={zh ? '全局光路搜索' : 'Global optical path search'}
                  className="min-w-0 flex-1 bg-transparent text-xs outline-none" style={ODF_STYLES.body} />
                {(traceQuery || traceSearched) && (
                  <button type="button" onClick={() => { setTraceQuery(''); setTraceResults([]); setTraceSearched(false); setTracePopoverOpen(false); }}
                    className="rounded p-0.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200" aria-label={zh ? '清空光路搜索' : 'Clear trace search'}>
                    <X size={12} />
                  </button>
                )}
                <button type="submit" disabled={tracing} className="shrink-0 rounded bg-cyan-600 px-2 py-0.5 text-[11px] font-semibold text-white hover:bg-cyan-700 disabled:opacity-50">
                  {tracing ? (zh ? '追溯中…' : 'Tracing…') : (zh ? '追溯' : 'Trace')}
                </button>
              </form>
              {tracePopoverOpen && (traceSearched || traceResults.length > 0 || Boolean(traceError)) && (
                <div data-trace-popover="true" className="absolute right-0 top-full z-40 mt-1.5 w-[min(680px,92vw)] rounded-xl border p-3 text-xs shadow-2xl" style={ODF_STYLES.card}>
                  {tracing ? (
                    <div className="flex items-center justify-between gap-2" style={ODF_STYLES.muted}><span>{zh ? `正在追溯「${traceQuery.trim()}」…` : `Tracing "${traceQuery.trim()}"…`}</span>{closePopoverBtn}</div>
                  ) : traceError ? (
                    <div className="flex items-center justify-between gap-2 text-rose-600 dark:text-rose-300"><span>{traceError}</span>{closePopoverBtn}</div>
                  ) : !traceResults.length ? (
                    <div className="flex items-center justify-between gap-2" style={ODF_STYLES.muted}><span>{zh ? `未找到与「${traceQuery.trim()}」匹配的 ODF 端子或跳纤记录。` : `No ODF ports or cross-connects matched "${traceQuery.trim()}".`}</span>{closePopoverBtn}</div>
                  ) : (
                    <>
                      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold" style={ODF_STYLES.heading}>
                            {groupedTrace.needsDisambiguation
                              ? (zh ? `检测到 ${traceResults.length} 个匹配目标（分布于 ${groupedTrace.groups.length} 台 ODF）— 请选择精确目标` : `${traceResults.length} matching targets across ${groupedTrace.groups.length} ODF(s)`)
                              : (zh ? '命中 1 条端到端光路（点击定位并查看详情）' : '1 optical path match — click to inspect')}
                          </span>
                          {groupedTrace.needsDisambiguation && <span className="rounded-md border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700 dark:text-amber-300">{zh ? '多目标消歧' : 'Disambiguation'}</span>}
                        </div>
                        {closePopoverBtn}
                      </div>
                      <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
                        {groupedTrace.groups.map(group => {
                          const matchedFrame = framesById.get(group.frameId);
                          const displaySite = getDisplaySiteName({ site_id: matchedFrame?.site_id, site_name: matchedFrame?.site_name, site_label: group.siteLabel }, sitesById);
                          return (
                            <div key={group.groupKey} className="space-y-1.5 rounded-xl border p-2" style={ODF_STYLES.hover}>
                              <div className="flex items-center justify-between gap-2 px-1 text-[11px]">
                                <div className="flex items-center gap-1.5 font-semibold" style={ODF_STYLES.heading}><MapPin size={12} className="shrink-0 text-cyan-500" /><span>{[displaySite, group.room, group.frameName].filter(Boolean).join(' / ')}</span></div>
                                <span className="font-mono text-[10px]" style={ODF_STYLES.muted}>{group.hits.length} {zh ? '项命中' : 'match(es)'}</span>
                              </div>
                              {group.hits.map(hit => {
                                const zPeer = hit.z_device_name ? `${hit.z_device_name}${hit.z_interface_name ? ` : ${hit.z_interface_name}` : ''}` : hit.z_peer_label || hit.z_odf_port_code || (zh ? '未端接/未知对端' : 'Unbound Peer');
                                const resolved = resolvePortState(hit), allocMeta = ODF_ALLOCATION_META[resolved.allocation];
                                return (
                                  <button key={hit.id || `${hit.frame_id}-${hit.port_code}`} type="button" onClick={() => handleSelectTraceHit(hit)}
                                    className="flex w-full flex-wrap items-center gap-2 rounded-lg border bg-white/95 p-2 text-left transition-all hover:border-cyan-500/70 hover:bg-cyan-50/50 dark:bg-slate-900/85 dark:hover:bg-cyan-500/10" style={ODF_STYLES.border}>
                                    <div className="min-w-[120px] rounded border px-2 py-1" style={ODF_STYLES.border}>
                                      <div className="text-[10px]" style={ODF_STYLES.muted}>{zh ? 'A 端设备 / 接口' : 'A-End Device'}</div>
                                      <div className="truncate font-semibold" style={ODF_STYLES.heading}>{hit.a_device_name || '—'} {hit.a_interface_name || ''}</div>
                                    </div>
                                    <ArrowRight size={12} className="shrink-0 text-cyan-500" />
                                    <div className="min-w-[120px] rounded border border-cyan-500/40 bg-cyan-500/10 px-2 py-1">
                                      <div className="text-[10px] text-cyan-700 dark:text-cyan-300">{zh ? 'ODF 端子位置' : 'ODF Port'}</div>
                                      <div className="font-mono font-bold text-cyan-700 dark:text-cyan-300">{group.frameName} · {hit.port_code}</div>
                                    </div>
                                    <ArrowRight size={12} className="shrink-0 text-cyan-500" />
                                    <div className="min-w-[120px] flex-1 rounded border px-2 py-1" style={ODF_STYLES.border}>
                                      <div className="text-[10px]" style={ODF_STYLES.muted}>{zh ? 'Z 端对端 / 去向' : 'Z-End Peer'}</div>
                                      <div className="truncate font-semibold" style={ODF_STYLES.heading}>{zPeer}</div>
                                    </div>
                                    <div className="flex shrink-0 flex-col items-end gap-1">
                                      <div className="flex items-center gap-1">
                                        <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${allocMeta.badge}`}>{zh ? allocMeta.zh : allocMeta.en}</span>
                                        {resolved.hasFault && <span className="inline-flex items-center gap-0.5 rounded border border-rose-500/50 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-600 dark:text-rose-300"><AlertTriangle size={10} />{zh ? '故障' : 'Fault'}</span>}
                                      </div>
                                      {hit.cable_tag && <span className="font-mono text-[10px] text-amber-600 dark:text-amber-400">{hit.cable_tag}</span>}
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
            {activeView !== 'trace' && (
              <button type="button" onClick={handleExportCsv} disabled={!currentFrameDetail}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors hover:bg-slate-500/10 disabled:cursor-not-allowed disabled:opacity-45"
                style={ODF_STYLES.borderedBody} title={!currentFrameDetail ? (zh ? '请先在左侧选择一台 ODF 配线架后再导出 CSV' : 'Select an ODF frame first to export CSV') : (zh ? '导出当前 ODF 跳纤台账 CSV' : 'Export current ODF cross-connects CSV')}>
                <Download size={12} />CSV
              </button>
            )}
          </div>
        </div>
      </header>
      {error && (
        <div className="flex shrink-0 items-center justify-between rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-600 dark:text-rose-300">
          <span>{error}</span><button type="button" onClick={() => setError('')} aria-label={zh ? '关闭错误提示' : 'Dismiss error'}><X size={14} /></button>
        </div>
      )}
      <div className="flex min-h-0 flex-1 gap-2.5 overflow-hidden">
        {activeView !== 'trace' && (
          <OdfResourceTree
            sites={sites} frames={frames} selectedFrameId={selectedFrameId} selectedFrameDetail={currentFrameDetail}
            activeView={activeView} selectedTrayNo={selectedTrayNo} siteFilter={siteFilter}
            onSiteFilterChange={nextSite => { setSiteFilter(nextSite); onNavigateDcim?.(buildDcimOdfPath({ ...(selectedFrameId ? { frameId: selectedFrameId } : { tab: 'frames' }), query: nextSite ? { siteId: nextSite } : undefined })); }}
            searchQuery={keyword} onSearchQueryChange={setKeyword} collapsed={treeCollapsed} onToggleCollapse={() => setTreeCollapsed(c => !c)}
            loading={loading} detailLoading={detailLoading} onSelectFrame={handleSelectFrame} onSelectOverview={handleBackToOverview}
            onSelectTray={handleSelectTray} onEditTray={openEditTrayModal} onEditFrame={openEditFrameModal} onDeleteFrame={openDeleteFrameModal}
            onCreateFrame={openCreateFrameModal} hideFrameFooter={false} zh={zh}
          />
        )}
        <section aria-label={zh ? 'ODF 工作区' : 'ODF Workspace'} className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-xl border" style={ODF_STYLES.card}>
          {activeView === 'trace' ? (
            <div ref={workspaceScrollRef} className="min-h-0 min-w-0 flex-1 overflow-y-auto overflow-x-hidden p-3" data-odf-view="trace"><OpticalPathTracePanel sites={sites} zh={zh} /></div>
          ) : activeView === 'ledger' ? (
            <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" data-odf-view="ledger">
              {!currentFrameDetail ? (
                <div className="flex flex-1 flex-col items-center justify-center gap-2 text-xs" style={ODF_STYLES.muted}>
                  <span>{detailLoading ? (zh ? '正在加载 ODF 跳纤台账…' : 'Loading ODF ledger…') : (zh ? '请在左侧资源树中选择一台 ODF 配线架' : 'Select an ODF frame from the resource tree')}</span>
                </div>
              ) : (
                <>
                  <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5 text-[11px]" style={ODF_STYLES.hoverMuted}>
                    <span>{zh ? `当前 ODF 跳纤台账：${activeLinksCount} 条活跃端子记录（已占用 ${currentFrameDetail.occupied_cores} 芯 · 预留 ${currentFrameDetail.reserved_cores} 芯 · 故障 ${currentFrameDetail.fault_cores} 芯）` : `Current ODF Ledger: ${activeLinksCount} active port records (${currentFrameDetail.occupied_cores} occupied · ${currentFrameDetail.reserved_cores} reserved · ${currentFrameDetail.fault_cores} fault)`}</span>
                    {currentFrameDetail.metrics_scope?.note && <span className="truncate font-mono text-[10px]">{currentFrameDetail.metrics_scope.note}</span>}
                  </div>
                  <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3 py-2" style={ODF_STYLES.border}>
                    <div className="flex min-w-[200px] flex-1 items-center gap-1.5 rounded-lg border px-2.5 py-1" style={ODF_STYLES.inputShell}>
                      <Search size={12} className="shrink-0 text-slate-400" />
                      <input value={ledgerQuery} onChange={e => setLedgerQuery(e.target.value)} placeholder={zh ? '筛选端子、A/Z 端设备、接口、光缆或电路号…' : 'Filter by port, device, interface, cable, or circuit…'} className="min-w-0 flex-1 bg-transparent text-xs outline-none" style={ODF_STYLES.body} />
                      {ledgerQuery && <button type="button" onClick={() => setLedgerQuery('')} className="text-slate-400 hover:text-slate-600"><X size={12} /></button>}
                    </div>
                    <div className="flex items-center gap-1 text-xs">
                      {(['all', 'occupied', 'reserved', 'fault'] as const).map(st => {
                        const active = ledgerStatusFilter === st;
                        const label = st === 'all' ? (zh ? '全部' : 'All') : st === 'fault' ? (zh ? '故障' : 'Fault') : (zh ? ODF_ALLOCATION_META[st].zh : ODF_ALLOCATION_META[st].en);
                        return (
                          <button key={st} type="button" onClick={() => setLedgerStatusFilter(st)}
                            className={`rounded-md border px-2 py-0.5 font-medium transition-colors ${active ? 'border-cyan-500 bg-cyan-500/15 text-cyan-600 dark:text-cyan-400' : 'border-transparent hover:bg-slate-500/10'}`}
                            style={active ? undefined : ODF_STYLES.muted}>{label}</button>
                        );
                      })}
                    </div>
                  </div>
                  <div className="min-h-0 flex-1 overflow-x-auto overflow-y-auto p-3">
                    {!filteredLedgerLinks.length ? (
                      <div className="flex h-full flex-col items-center justify-center gap-2 py-12 text-xs" style={ODF_STYLES.muted}>
                        <Link2 size={24} className="opacity-40" />
                        <span>{!activeLinksCount ? (zh ? '当前 ODF 暂无已登记跳纤，切回配线架点击任意盘与端子即可配置。' : 'No cross-connects recorded yet.') : (zh ? '没有符合筛选条件的跳纤记录。' : 'No cross-connects match the filter.')}</span>
                      </div>
                    ) : isMobile ? (
                      <div data-testid="odf-ledger-mobile-list">
                        <MobileCardList>
                          {paginatedLedgerLinks.map(link => {
                            const resolved = resolvePortState(link), allocMeta = ODF_ALLOCATION_META[resolved.allocation];
                            const zName = link.z_endpoint_type === 'device'
                              ? [link.z_device_name, link.z_interface_name].filter(Boolean).join(' · ')
                              : [link.z_peer_label, link.z_odf_port_code || link.z_endpoint_type].filter(Boolean).join(' · ');
                            return (
                              <MobileCard
                                key={link.id || link.port_code}
                                title={<span className="font-mono text-cyan-600 dark:text-cyan-400">{link.port_code}</span>}
                                badge={
                                  <div className="flex items-center gap-1">
                                    <span className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium ${allocMeta.badge}`}><span className={`h-1.5 w-1.5 rounded-full ${allocMeta.dot}`} />{zh ? allocMeta.zh : allocMeta.en}</span>
                                    {resolved.hasFault && <span className="inline-flex items-center gap-0.5 rounded border border-rose-500/45 bg-rose-500/15 px-1 py-0.5 text-[10px] font-semibold text-rose-600 dark:text-rose-300"><AlertTriangle size={10} />{zh ? '故障' : 'Fault'}</span>}
                                  </div>
                                }
                                actions={
                                  <button type="button" onClick={() => inspectPort(link, 'view')} className="min-h-[44px] w-full rounded-lg border border-cyan-500/40 px-3 text-xs font-semibold text-cyan-600 hover:bg-cyan-500/10 dark:text-cyan-400">
                                    {zh ? '详情' : 'Inspect'}
                                  </button>
                                }
                              >
                                <MobileCardField label={zh ? 'A 端' : 'A-End'} value={[link.a_device_name, link.a_interface_name].filter(Boolean).join(' · ') || '—'} />
                                <MobileCardField label={zh ? 'Z 端' : 'Z-End'} value={zName || '—'} />
                                <MobileCardField label={zh ? '光缆 / 电路' : 'Cable / Circuit'} value={[link.cable_tag, link.circuit_id].filter(Boolean).join(' · ') || '—'} />
                                <MobileCardField label={zh ? '衰耗' : 'Loss'} value={link.attenuation_db != null ? `${link.attenuation_db} dB` : '—'} />
                              </MobileCard>
                            );
                          })}
                        </MobileCardList>
                      </div>
                    ) : (
                      <table className="w-full table-auto border-collapse text-left text-xs">
                        <thead>
                          <tr className="border-b text-[11px]" style={ODF_STYLES.borderedMuted}>
                            {[[zh ? '端子号' : 'Port', 'whitespace-nowrap'], [zh ? '状态' : 'Status', 'whitespace-nowrap'], [zh ? 'A 端设备 / 接口' : 'A-End Device / Port', ''], [zh ? 'Z 端对端' : 'Z-End Peer', ''], [zh ? '光缆 / 电路号' : 'Cable / Circuit', ''], [zh ? '衰耗' : 'Loss', 'whitespace-nowrap'], [zh ? '操作' : 'Action', 'whitespace-nowrap text-right']].map(([h, c]) => <th key={h} className={`${c} px-1.5 py-2`}>{h}</th>)}
                          </tr>
                        </thead>
                        <tbody>
                          {paginatedLedgerLinks.map(link => {
                            const resolved = resolvePortState(link), allocMeta = ODF_ALLOCATION_META[resolved.allocation];
                            return (
                              <tr key={link.id || link.port_code} className="border-b hover:bg-slate-500/5" style={ODF_STYLES.border}>
                                <td className="whitespace-nowrap px-1.5 py-1.5 font-mono font-bold text-cyan-600 dark:text-cyan-400">{link.port_code}</td>
                                <td className="whitespace-nowrap px-1.5 py-1.5">
                                  <div className="flex items-center gap-1">
                                    <span className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium ${allocMeta.badge}`}><span className={`h-1.5 w-1.5 rounded-full ${allocMeta.dot}`} />{zh ? allocMeta.zh : allocMeta.en}</span>
                                    {resolved.hasFault && <span className="inline-flex items-center gap-0.5 rounded border border-rose-500/45 bg-rose-500/15 px-1 py-0.5 text-[10px] font-semibold text-rose-600 dark:text-rose-300"><AlertTriangle size={10} />{zh ? '故障' : 'Fault'}</span>}
                                  </div>
                                </td>
                                <td className="max-w-[170px] px-1.5 py-1.5"><div className="truncate font-medium" style={ODF_STYLES.heading}>{link.a_device_name || '—'}</div><div className="truncate font-mono text-[11px]" style={ODF_STYLES.muted}>{link.a_interface_name || '—'}</div></td>
                                <td className="max-w-[170px] px-1.5 py-1.5"><div className="truncate font-medium" style={ODF_STYLES.heading}>{link.z_endpoint_type === 'device' ? (link.z_device_name || '—') : (link.z_peer_label || '—')}</div><div className="truncate font-mono text-[11px]" style={ODF_STYLES.muted}>{link.z_endpoint_type === 'device' ? (link.z_interface_name || '—') : (link.z_odf_port_code || link.z_endpoint_type)}</div></td>
                                <td className="max-w-[130px] px-1.5 py-1.5 font-mono text-[11px]"><div className="truncate">{link.cable_tag || '—'}</div>{link.circuit_id && <div className="truncate text-[10px] text-amber-600 dark:text-amber-400">{link.circuit_id}</div>}</td>
                                <td className="whitespace-nowrap px-1.5 py-1.5 font-mono text-[11px]">{link.attenuation_db != null ? `${link.attenuation_db} dB` : '—'}</td>
                                <td className="whitespace-nowrap px-1.5 py-1.5 text-right"><button type="button" onClick={() => inspectPort(link, 'view')} className="rounded-md border border-cyan-500/40 px-2 py-0.5 text-[11px] text-cyan-600 hover:bg-cyan-500/10 dark:text-cyan-400">{zh ? '详情' : 'Inspect'}</button></td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    )}
                  </div>
                  <div className="shrink-0">
                    <Pagination currentPage={effectiveLedgerPage} totalItems={filteredLedgerLinks.length} itemsPerPage={ledgerPageSize} onPageChange={setLedgerPage} onItemsPerPageChange={s => { setLedgerPageSize(s); setLedgerPage(1); }} language={language} itemLabel={zh ? '条跳纤' : 'links'} />
                  </div>
                </>
              )}
            </div>
          ) : (
            <div ref={workspaceScrollRef} className="flex min-h-0 min-w-0 flex-1 flex-col overflow-x-hidden overflow-y-auto" data-odf-primary-scroll="true">
              {activeView === 'tray-matrix' && currentFrameDetail ? (
                <OdfTrayPortMatrix frameDetail={currentFrameDetail} tray={activeTray} trays={currentFrameDetail.trays} selectedPortId={selectedPortId} matrixTheme={matrixTheme} onToggleTheme={() => setMatrixTheme(t => (t === 'light' ? 'dark' : 'light'))} onBackToOverview={handleBackToOverview} onSelectTray={handleSelectTray} onSelectPort={port => inspectPort(port, 'view')} onEditTray={openEditTrayModal} zh={zh} />
              ) : (
                <OdfFrameOverview frameDetail={currentFrameDetail} loading={detailLoading || loading} selectedTrayNo={selectedTrayNo} selectedPortId={selectedPortId} onSelectTray={handleSelectTray} onSelectTrayPort={handleSelectOverviewTrayPort} onEditTray={openEditTrayModal} zh={zh} />
              )}
            </div>
          )}
        </section>
        {currentFrameDetail && (
          <PortDetailDrawer
            port={selectedPort?.frame_id === currentFrameDetail.id ? selectedPort : null} frameDetail={currentFrameDetail} activeTray={selectedPortTray}
            frames={allFrames.length > 0 ? allFrames : frames} devices={devices} aInterfaces={aInterfaces} zInterfaces={zInterfaces}
            loadingAInterfaces={loadingAInterfaces} loadingZInterfaces={loadingZInterfaces} onSearchRemoteDevices={searchRemoteDevices}
            mode={drawerMode} onModeChange={m => { if (m === 'edit' && selectedPort) setPortForm(buildPortForm(selectedPort, selectedPortTray)); setDrawerMode(m); }}
            form={portForm} onFormChange={setPortForm} saving={savingPort} onSave={handleSavePort} onRelease={handleReleasePort}
            onToggleFault={handleTogglePortFault} onTracePort={handleTraceFromDrawer} onClose={() => { setSelectedPort(null); setDrawerMode('view'); }} zh={zh}
          />
        )}
      </div>
      <StaticPortImportModal
        open={showStaticPortModal}
        devices={devices}
        onSearchRemoteDevices={searchRemoteDevices}
        onClose={() => setShowStaticPortModal(false)}
        onSuccess={handleStaticPortsUpdated}
        zh={zh}
      />
      {deletingFrame && <SafeDeleteFrameModal frame={deletingFrame} deleting={deleteInFlight} deleteError={deleteError} onConfirm={handleConfirmDeleteFrame} onClose={() => { setDeletingFrame(null); setDeleteError(null); }} zh={zh} />}
      {showFrameModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4" role="dialog" aria-modal="true" aria-label={editingFrame ? (zh ? '编辑 ODF 配线架' : 'Edit ODF Frame') : (zh ? '新建 ODF 光纤配线架' : 'New ODF Frame')} onClick={() => { if (!savingFrame) { setShowFrameModal(false); setFrameModalError(''); } }}>
          <form onSubmit={handleSaveFrame} onClick={e => e.stopPropagation()} className="flex max-h-[92dvh] w-full max-w-lg flex-col overflow-hidden rounded-2xl border shadow-2xl" style={ODF_STYLES.card}>
            <div className="flex shrink-0 items-center justify-between border-b px-5 py-3.5" style={ODF_STYLES.border}>
              <h3 className="text-base font-bold" style={ODF_STYLES.heading}>{editingFrame ? (zh ? '编辑 ODF 配线架' : 'Edit ODF Frame') : (zh ? '新建 ODF 光纤配线架' : 'New ODF Frame')}</h3>
              <button type="button" disabled={savingFrame} onClick={() => { setShowFrameModal(false); setFrameModalError(''); }} aria-label={zh ? '关闭弹窗' : 'Close dialog'}><X size={16} /></button>
            </div>
            <div className="flex-1 space-y-3 overflow-y-auto px-5 py-4">
            {frameModalError && <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-600 dark:text-rose-300">{frameModalError}</div>}
            {!editingFrame && (
              <div>
                <div className="mb-1 text-[11px] font-semibold" style={ODF_STYLES.muted}>{zh ? '快速容量规格预设' : 'Capacity Preset'}</div>
                <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                  {CAPACITY_PRESETS.map(p => (
                    <button key={p.label} type="button" onClick={() => setFrameForm(f => ({ ...f, tray_count: p.trays, ports_per_tray: p.perTray, model: p.model }))}
                      className={`rounded-lg border px-2 py-1.5 text-[11px] font-medium ${frameForm.tray_count === p.trays && frameForm.ports_per_tray === p.perTray ? 'border-cyan-500 bg-cyan-500/15 text-cyan-600 dark:text-cyan-400' : 'border-slate-500/30'}`}>{p.label}</button>
                  ))}
                </div>
              </div>
            )}
            <div className="grid grid-cols-1 gap-2.5 text-xs sm:grid-cols-2">
              {renderFrameInput('name', zh ? '名称 *' : 'Name *', zh ? '例如 ODF-01' : 'e.g. ODF-01')}
              {renderFrameInput('frame_code', zh ? '资产编号' : 'Frame Code', 'ODF-01')}
              <label className="block"><span className="text-[11px]" style={ODF_STYLES.muted}>{zh ? '所属站点' : 'Site'}</span><select value={frameForm.site_id} onChange={e => setFrameForm(f => ({ ...f, site_id: e.target.value }))} className="mt-1 w-full rounded-lg border px-2.5 py-1.5" style={ODF_STYLES.input}>{sites.map(s => <option key={s.id} value={s.id}>{getDisplaySiteName(s) || s.site_code}</option>)}</select></label>
              {renderFrameInput('vendor', zh ? '厂商' : 'Vendor', zh ? '例如 Huawei' : 'e.g. Huawei')}
              {renderFrameInput('model', zh ? '型号' : 'Model', 'GPX147-576F')}
              <label className="block"><span className="text-[11px]" style={ODF_STYLES.muted}>{zh ? '接口类型' : 'Connector'}</span><select value={frameForm.connector_type} onChange={e => setFrameForm(f => ({ ...f, connector_type: e.target.value }))} className="mt-1 w-full rounded-lg border px-2.5 py-1.5" style={ODF_STYLES.input}>{CONNECTORS.map(c => <option key={c} value={c}>{c}</option>)}</select></label>
              <label className="block"><span className="text-[11px]" style={ODF_STYLES.muted}>{zh ? '光纤模式' : 'Fiber Mode'}</span><select value={frameForm.fiber_mode} onChange={e => setFrameForm(f => ({ ...f, fiber_mode: e.target.value }))} className="mt-1 w-full rounded-lg border px-2.5 py-1.5" style={ODF_STYLES.input}><option value="mixed">{zh ? '混合（OS2 + OM4）' : 'Mixed (OS2 + OM4)'}</option><option value="OS2">{zh ? 'OS2 单模' : 'OS2 Single-mode'}</option><option value="OM4">{zh ? 'OM4 多模' : 'OM4 Multi-mode'}</option><option value="OM3">{zh ? 'OM3 多模' : 'OM3 Multi-mode'}</option></select></label>
              {renderFrameInput('room', zh ? '机房 / 区域' : 'Room', zh ? '例如 核心机房' : 'e.g. Core Room')}
              {renderFrameInput('floor', zh ? '楼层' : 'Floor', '1F')}
              {renderFrameInput('row', zh ? '列号' : 'Row', 'ODF-A')}
            </div>
            <label className="block text-xs"><span className="text-[11px]" style={ODF_STYLES.muted}>{zh ? '备注' : 'Remarks'}</span><input value={frameForm.remarks} onChange={e => setFrameForm(f => ({ ...f, remarks: e.target.value }))} placeholder={zh ? '补充机位说明、光缆路由等备注' : 'Optional remarks…'} className="mt-1 w-full rounded-lg border px-2.5 py-1.5" style={ODF_STYLES.input} /></label>
            </div>
            <div className="flex shrink-0 justify-end gap-2 border-t px-5 pt-3 pb-[calc(0.75rem+env(safe-area-inset-bottom,0px))]" style={ODF_STYLES.border}>
              <button type="button" onClick={() => setShowFrameModal(false)} className="min-h-[44px] rounded-lg border px-3 py-1.5 text-xs sm:min-h-0" style={ODF_STYLES.borderedMuted}>{zh ? '取消' : 'Cancel'}</button>
              <button type="submit" disabled={savingFrame} className="min-h-[44px] rounded-lg bg-cyan-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-cyan-700 disabled:opacity-50 sm:min-h-0">{savingFrame ? (zh ? '提交中…' : 'Saving…') : (zh ? '保存' : 'Save')}</button>
            </div>
          </form>
        </div>
      )}
      {editingTray && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4" role="dialog" aria-modal="true" aria-label={zh ? `编辑熔配盘 ${editingTray.tray_code}` : `Edit Tray ${editingTray.tray_code}`} onClick={() => { if (!savingTray) { setEditingTray(null); setTrayModalError(''); } }}>
          <div onClick={e => e.stopPropagation()} className="max-h-[92dvh] w-full max-w-sm space-y-3 overflow-y-auto rounded-2xl border p-4 pb-[calc(1rem+env(safe-area-inset-bottom,0px))] text-xs shadow-2xl" style={ODF_STYLES.card}>
            <div className="flex items-center justify-between">
              <h4 className="font-bold" style={ODF_STYLES.heading}>{zh ? `编辑熔配盘 ${editingTray.tray_code}` : `Edit Tray ${editingTray.tray_code}`}</h4>
              <button type="button" disabled={savingTray} onClick={() => { setEditingTray(null); setTrayModalError(''); }} aria-label={zh ? '关闭弹窗' : 'Close dialog'}><X size={15} /></button>
            </div>
            {trayModalError && <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-2.5 py-1.5 text-[11px] text-rose-600 dark:text-rose-300">{trayModalError}</div>}
            <label className="block"><span className="text-[11px]" style={ODF_STYLES.muted}>{zh ? '盘位用途标签' : 'Tray Label'}</span><input value={trayForm.label} onChange={e => setTrayForm(t => ({ ...t, label: e.target.value }))} className="mt-1 w-full rounded-lg border px-2.5 py-1.5" style={ODF_STYLES.input} /></label>
            <div className="grid grid-cols-2 gap-2">
              <label className="block"><span className="text-[11px]" style={ODF_STYLES.muted}>{zh ? '光纤类型' : 'Fiber Mode'}</span><select value={trayForm.fiber_mode} onChange={e => setTrayForm(t => ({ ...t, fiber_mode: e.target.value }))} className="mt-1 w-full rounded-lg border px-2 py-1.5" style={ODF_STYLES.input}>{['OS2', 'OM4', 'OM3'].map(m => <option key={m} value={m}>{m}</option>)}</select></label>
              <label className="block"><span className="text-[11px]" style={ODF_STYLES.muted}>{zh ? '接口类型' : 'Connector'}</span><select value={trayForm.connector_type} onChange={e => setTrayForm(t => ({ ...t, connector_type: e.target.value }))} className="mt-1 w-full rounded-lg border px-2 py-1.5" style={ODF_STYLES.input}>{CONNECTORS.map(c => <option key={c} value={c}>{c}</option>)}</select></label>
            </div>
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" disabled={savingTray} onClick={() => { setEditingTray(null); setTrayModalError(''); }} className="rounded-lg border px-3 py-1 disabled:opacity-50" style={ODF_STYLES.borderedMuted}>{zh ? '取消' : 'Cancel'}</button>
              <button type="button" disabled={savingTray} onClick={() => void handleSaveTray()} className="rounded-lg bg-cyan-600 px-3 py-1 font-semibold text-white hover:bg-cyan-700 disabled:opacity-50">{savingTray ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存' : 'Save')}</button>
            </div>
          </div>
        </div>
      )}
      {pathTraceOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 p-4" onClick={() => setPathTraceOpen(false)}>
          <div role="dialog" aria-modal="true" aria-label={zh ? '端到端双向光路追溯' : 'Bidirectional Optical Path Trace'} className="flex max-h-[92dvh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border pb-[env(safe-area-inset-bottom,0px)] shadow-2xl" style={ODF_STYLES.card} onClick={e => e.stopPropagation()}>
            <div className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3" style={ODF_STYLES.border}>
              <div className="min-w-0">
                <h3 className="text-sm font-bold" style={ODF_STYLES.heading}>{zh ? '端到端双向光路追溯' : 'Bidirectional Optical Path Trace'}{pathTraceTarget ? ` · ${pathTraceTarget.portCode}` : ''}</h3>
                <p className="mt-0.5 text-[11px]" style={ODF_STYLES.muted}>{zh ? '严格沿 CMDB 显式物理成端与 ODF 级联关系正反向追踪，绝不按名称猜测连接。' : 'Traces strictly along explicit CMDB physical bindings without guessing.'}</p>
              </div>
              <div className="flex items-center gap-1.5">
                {([['both', zh ? '双向' : 'Both'], ['a_to_z', zh ? '正向 A→Z' : 'A→Z'], ['z_to_a', zh ? '反向 Z→A' : 'Z→A']] as const).map(([dir, lbl]) => (
                  <button key={dir} type="button" disabled={!pathTraceTarget || pathTraceLoading} onClick={() => pathTraceTarget && void runBidirectionalPathTrace(pathTraceTarget.frameId, pathTraceTarget.portCode, dir)}
                    className={`rounded-md px-2 py-1 text-[11px] font-semibold transition-colors ${pathTraceDirection === dir ? 'bg-cyan-600 text-white' : 'border hover:bg-slate-500/10'}`}
                    style={pathTraceDirection !== dir ? ODF_STYLES.borderedBody : undefined}>{lbl}</button>
                ))}
                <button type="button" onClick={() => setPathTraceOpen(false)} aria-label={zh ? '关闭光路追溯' : 'Close trace'} className="rounded-md p-1 hover:bg-slate-500/10" style={ODF_STYLES.muted}><X size={15} /></button>
              </div>
            </div>
            <div className="flex-1 space-y-3 overflow-y-auto p-4 text-xs">
              {pathTraceLoading ? (
                <div className="py-10 text-center text-xs" style={ODF_STYLES.muted}>{zh ? '正在沿物理成端关系追踪光路…' : 'Tracing optical path…'}</div>
              ) : pathTraceError ? (
                <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-rose-600 dark:text-rose-300">{pathTraceError}</div>
              ) : pathTraceData ? (
                <>
                  <div className={`flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2 ${pathStatusMeta.cls}`}>
                    <span className="font-semibold">{zh ? '链路状态：' : 'Path Status: '}{zh ? pathStatusMeta.zh : pathStatusMeta.en}</span>
                    <span className="font-mono text-[11px]">{zh ? `共 ${pathTraceData.hop_count ?? 0} 跳` : `${pathTraceData.hop_count ?? 0} hops`}{pathTraceData.total_attenuation_db != null ? ` · ${zh ? '累计衰耗' : 'Loss'} ${pathTraceData.total_attenuation_db} dB` : ''}</span>
                  </div>
                  {!pathTraceData.hops?.length ? (
                    <div className="rounded-lg border p-4 text-center" style={ODF_STYLES.borderedMuted}>{zh ? '当前端口尚无已登记的物理连接记录。' : 'No registered physical connections for this port.'}</div>
                  ) : (
                    <div className="space-y-2">
                      {pathTraceData.hops.map((hop, idx) => (
                        <div key={`${hop.frame_id}-${hop.port_code}-${idx}`} className={`rounded-xl border p-3 ${hop.fault_flag ? 'border-rose-500/50 bg-rose-500/5' : ''}`} style={hop.fault_flag ? undefined : ODF_STYLES.hover}>
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-cyan-600/15 font-mono text-[10px] font-bold text-cyan-700 dark:text-cyan-300">{idx + 1}</span>
                              <span className="font-bold" style={ODF_STYLES.heading}>{hop.frame_name || hop.frame_code} · <span className="font-mono text-cyan-600 dark:text-cyan-400">{hop.port_code}</span></span>
                              {hop.fault_flag && <span className="rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-600 dark:text-rose-300">{zh ? '故障标记' : 'Fault'}</span>}
                            </div>
                            <span className="font-mono text-[10px]" style={ODF_STYLES.muted}>{hop.fiber_type || 'OS2'} · {hop.connector_type || 'LC/UPC'}{hop.attenuation_db != null ? ` · ${hop.attenuation_db} dB` : ''}</span>
                          </div>
                          <div className="mt-2 grid grid-cols-1 gap-1.5 text-[11px] sm:grid-cols-2">
                            <div><span style={ODF_STYLES.muted}>{zh ? 'A 端：' : 'A-End: '}</span><span style={ODF_STYLES.body}>{[hop.a_endpoint?.device_name || hop.a_device_name, hop.a_endpoint?.interface_name || hop.a_interface_name, hop.a_endpoint?.rack_name || hop.a_rack_name].filter(Boolean).join(' · ') || (zh ? '未登记' : 'Unassigned')}</span></div>
                            <div><span style={ODF_STYLES.muted}>{zh ? 'Z 端：' : 'Z-End: '}</span><span style={ODF_STYLES.body}>{[hop.z_endpoint?.device_name || hop.z_device_name, hop.z_endpoint?.interface_name || hop.z_interface_name, hop.z_endpoint?.odf_port_code || hop.z_odf_port_code, hop.z_endpoint?.peer_label || hop.z_peer_label].filter((v, i, arr) => Boolean(v) && arr.indexOf(v) === i).join(' · ') || (zh ? '未登记' : 'Unassigned')}</span></div>
                          </div>
                          {(hop.cable_tag || hop.circuit_id) && <div className="mt-1 font-mono text-[10px]" style={ODF_STYLES.muted}>{[hop.cable_tag && `${zh ? '光缆' : 'Cable'}: ${hop.cable_tag}`, hop.circuit_id && `${zh ? '电路' : 'Circuit'}: ${hop.circuit_id}`].filter(Boolean).join(' · ')}</div>}
                        </div>
                      ))}
                    </div>
                  )}
                  {Boolean(pathTraceData.warnings?.length) && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-semibold" style={ODF_STYLES.heading}>{zh ? '诊断提示' : 'Diagnostics'}</div>
                      {pathTraceData.warnings!.map((w, i) => <div key={`${w.code}-${i}`} className="rounded-lg border border-amber-500/35 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-800 dark:text-amber-300">{w.message || w.code}</div>)}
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
