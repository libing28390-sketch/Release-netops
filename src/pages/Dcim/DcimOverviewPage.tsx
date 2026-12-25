import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Building2,
  Cable,
  Check,
  ChevronDown,
  Globe,
  HardDrive,
  Layers,
  Map as MapIcon,
  MapPin,
  Plus,
  RefreshCw,
  Search,
  Server,
  ShieldAlert,
  X,
  Zap,
} from 'lucide-react';
import PageHero from '../../components/PageHero';
import { ActionButton } from '../../components/ui/ActionIconButton';
import { API } from '../RackManagement/constants';
import { authHeaders, fetchJson } from '../RackManagement/helpers';
import type { SiteGeoInput } from '../RackManagement/siteGeoResolver';
import type { RackSummary, RackSummaryPage } from '../RackManagement/types';
import {
  buildDcimBuildingsPath,
  buildDcimOdfPath,
  buildDcimOverviewPath,
  buildDcimRackDetailPath,
  buildDcimRacksPath,
  buildDcimRoomDetailPath,
  buildDcimRoomsPath,
  type DcimOverviewSubView,
} from '../../domain/dcimRoutes';

import { QuickRoomCreateModal } from '../RackManagement/components/QuickRoomCreateModal';
import { lazyWithRetry, runBackgroundPreload } from '../../utils/lazyWithRetry';

// Lazy-loaded 2D SVG map (zero WebGL)
const SiteWorldMapView = lazyWithRetry(() => import('../RackManagement/components/SiteWorldMapView').then((m) => ({ default: m.SiteWorldMapView, })), );

// Lazy-loaded 3D Globe — ONLY mounted when user explicitly opens /dcim/overview/globe
// AND backend /api/dcim/maps/globe/status returns enabled === true.
const CompliantGlobeView = lazyWithRetry(() => import('./CompliantGlobeView').then((m) => ({ default: m.CompliantGlobeView, })), );

export interface DcimGlobeComplianceStatus {
  enabled: boolean;
  reason_code: string;
  blocked_reasons: string[];
  map_id: string;
  version: string;
  approval_display: string | null;
  coordinate_system: string | null;
  projection: string | null;
}

export interface DcimOverviewUnlocatedRackItem {
  id: string;
  name: string;
  site_id?: string | null;
  site_name?: string | null;
  room_id?: string | null;
  location_id?: string | null;
}

export interface DcimOverviewFaultyOdfPortItem { frame_id: string; frame_name: string; tray_no?: number | null; port_no?: number | null; site_id?: string | null;}

export interface DcimOverviewSiteBreakdownItem {
  site_id: string;
  site_name?: string;
  racks?: number;
  mounted_devices?: number;
  used_u?: number;
  total_u?: number;
  utilization_pct?: number | null;
}

export interface DcimOverviewSummary {
  counts: {sites: number; buildings: number; floors: number; rooms: number; racks: number; located_racks: number; unlocated_racks: number; mounted_devices: number;};
  u_capacity: {used_u: number; total_u: number; free_u: number; utilization_pct: number | null;};
  odf: {frames: number; trays: number; total_ports: number; occupied_ports: number; faulty_ports: number; occupancy_pct: number | null;};
  power: {
    rated_watts: number | null;
    measured_watts: number | null;
    capacity_watts?: number | null;
    rated_source?: string;
    measured_source?: string;
    observed_at?: string | null;
  };
  action_items: {unlocated_racks: DcimOverviewUnlocatedRackItem[]; faulty_odf_ports: DcimOverviewFaultyOdfPortItem[];};
  site_breakdown?: DcimOverviewSiteBreakdownItem[];
}

export interface DcimOverviewPageProps { language: string; initialSubView?: DcimOverviewSubView; initialSiteId?: string; onNavigateDcim?: (path: string) => void;}

const FAIL_CLOSED_GLOBE_STATUS: DcimGlobeComplianceStatus = {
  enabled: false,
  reason_code: 'GLOBE_COMPLIANCE_BLOCKED',
  blocked_reasons: ['3D 地球仪默认关闭，等待合规审图与授权数据校验通过。'],
  map_id: 'world-globe',
  version: '1.0.0',
  approval_display: null,
  coordinate_system: null,
  projection: null,
};

function navigatePath(path: string, onNavigateDcim?: (path: string) => void) {
  if (onNavigateDcim) {
    onNavigateDcim(path);
    return;
  }
  try {
    window.history.pushState({}, '', path);
    window.dispatchEvent(new PopStateEvent('popstate'));
  } catch {
    window.location.assign(path);
  }
}

async function fetchApiUnwrapped<T>(url: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(url, { headers: authHeaders(), signal });
  const payload = await res.json().catch(() => ({}));
  if (!res.ok || payload?.success === false) {
    const detail = payload?.detail || payload?.message || `HTTP ${res.status}`;
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return (payload?.data !== undefined ? payload.data : payload) as T;
}

function formatWatts(watts: number | null | undefined): string {
  if (watts == null || !Number.isFinite(watts)) return '—';
  if (watts >= 1000) return `${(watts / 1000).toFixed(1)} kW`;
  return `${Math.round(watts)} W`;
}

function formatPct(pct: number | null | undefined): string {
  if (pct == null || !Number.isFinite(pct)) return '—';
  return `${pct.toFixed(1)}%`;
}

export const DcimOverviewPage: React.FC<DcimOverviewPageProps> = ({language, initialSubView = 'default', initialSiteId = '', onNavigateDcim,}) => {
  const zh = language === 'zh';
  const [selectedSiteId, setSelectedSiteId] = useState(initialSiteId);
  const [sitePickerOpen, setSitePickerOpen] = useState(false);
  const [sitePickerQuery, setSitePickerQuery] = useState('');
  const [showQuickRoomModal, setShowQuickRoomModal] = useState(false);
  const sitePickerRef = useRef<HTMLDivElement | null>(null);
  const [requestedSubView, setRequestedSubView] = useState<DcimOverviewSubView>(initialSubView);
  const [summary, setSummary] = useState<DcimOverviewSummary | null>(null);
  const [summaryLoading, setSummaryLoading] = useState(true);
  const [summaryError, setSummaryError] = useState('');
  const [globeStatus, setGlobeStatus] = useState<DcimGlobeComplianceStatus>(FAIL_CLOSED_GLOBE_STATUS);
  const [globeStatusLoaded, setGlobeStatusLoaded] = useState(false);
  const [sites, setSites] = useState<SiteGeoInput[]>([]);
  const [racks, setRacks] = useState<RackSummary[]>([]);
  const [mapLoading, setMapLoading] = useState(true);
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [backlogTab, setBacklogTab] = useState<'unlocated' | 'odf'>('unlocated');
  useEffect(() => { setSelectedSiteId(initialSiteId); }, [initialSiteId]);
  useEffect(() => {
    if (!sitePickerOpen) return;
    const onDocClick = (e: MouseEvent) => { if (sitePickerRef.current && !sitePickerRef.current.contains(e.target as Node)) { setSitePickerOpen(false); } };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [sitePickerOpen]);
  const selectedSiteObj = useMemo( () => sites.find((s) => s.id === selectedSiteId) || null, [sites, selectedSiteId], );
  const filteredSiteOptions = useMemo(() => {
    const q = sitePickerQuery.trim().toLowerCase();
    if (!q) return sites;
    return sites.filter((s) => { const hay = [s.site_name, s.city, s.state_province, s.country, s.address] .filter(Boolean) .join(' ') .toLowerCase(); return hay.includes(q); });
  }, [sites, sitePickerQuery]);
  useEffect(() => { setRequestedSubView(initialSubView); }, [initialSubView]);
  // Fetch authoritative backend summary
  useEffect(() => {
    const controller = new AbortController();
    setSummaryLoading(true);
    setSummaryError('');
    const qs = selectedSiteId ? `?site_id=${encodeURIComponent(selectedSiteId)}` : '';
    fetchApiUnwrapped<DcimOverviewSummary>(`${API}/dcim/overview/summary${qs}`, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setSummary(data);
        }
      })
      .catch((err) => {
        if (controller.signal.aborted || err?.name === 'AbortError') return;
        setSummary(null);
        setSummaryError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setSummaryLoading(false);
      });
    return () => controller.abort();
  }, [selectedSiteId, refreshNonce]);
  // Fetch globe compliance status (strictly fail-closed on error)
  useEffect(() => {
    const controller = new AbortController();
    fetchApiUnwrapped<DcimGlobeComplianceStatus>(`${API}/dcim/maps/globe/status`, controller.signal)
      .then((status) => {
        if (!controller.signal.aborted && status && typeof status.enabled === 'boolean') {
          setGlobeStatus(status);
        } else if (!controller.signal.aborted) {
          setGlobeStatus(FAIL_CLOSED_GLOBE_STATUS);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setGlobeStatus(FAIL_CLOSED_GLOBE_STATUS);
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setGlobeStatusLoaded(true);
      });
    return () => controller.abort();
  }, [refreshNonce]);
  // Preload 2D map chunk in parallel with initial API requests to eliminate waterfall.
  useEffect(() => { void runBackgroundPreload(() => import('../RackManagement/components/SiteWorldMapView')).catch(() => {}); }, []);
  // Fetch sites once (or on manual refresh) without re-fetching on every site filter change.
  useEffect(() => {
    const controller = new AbortController();
    fetchJson<SiteGeoInput[]>(`${API}/cmdb/sites`, controller.signal)
      .then((siteRows) => {
        if (!controller.signal.aborted) {
          setSites(Array.isArray(siteRows) ? siteRows : []);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setSites([]);
      });
    return () => controller.abort();
  }, [refreshNonce]);
  // Fetch rack summaries for the 2D map & fallback metrics (abortable on filter change).
  useEffect(() => {
    const controller = new AbortController();
    setMapLoading(true);
    const params = new URLSearchParams({ page: '1', page_size: '200' });
    if (selectedSiteId) params.set('site_id', selectedSiteId);
    fetchApiUnwrapped<RackSummaryPage>(`${API}/racks/summary?${params.toString()}`, controller.signal)
      .then((page) => {
        if (!controller.signal.aborted) {
          setRacks(Array.isArray(page.items) ? page.items : []);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setRacks([]);
      })
      .finally(() => {
        if (!controller.signal.aborted) setMapLoading(false);
      });
    return () => controller.abort();
  }, [selectedSiteId, refreshNonce]);
  // Compute graceful fallback KPIs from existing racks/sites if summary API is unavailable
  const effectiveSummary = useMemo<DcimOverviewSummary>(() => {
    if (summary) return summary;
    const filteredSites = selectedSiteId ? sites.filter((s) => s.id === selectedSiteId) : sites;
    const locatedRacks = racks.filter((r) => Boolean(r.location_id)).length;
    const unlocatedRackRows = racks.filter((r) => !r.location_id);
    const usedU = racks.reduce((acc, r) => acc + (Number(r.used_u) || 0), 0);
    const totalU = racks.reduce((acc, r) => acc + (Number(r.total_u) || 0), 0);
    const mountedDevices = racks.reduce((acc, r) => acc + (Number(r.device_count) || 0), 0);
    const ratedWattsSum = racks.reduce((acc, r) => acc + (Number(r.power_capacity_watts || r.power_capacity_w) || 0), 0);
    return {
      counts: {
        sites: filteredSites.length,
        buildings: 0,
        floors: 0,
        rooms: 0,
        racks: racks.length,
        located_racks: locatedRacks,
        unlocated_racks: unlocatedRackRows.length,
        mounted_devices: mountedDevices,
      },
      u_capacity: {used_u: usedU, total_u: totalU, free_u: Math.max(0, totalU - usedU), utilization_pct: totalU > 0 ? (usedU / totalU) * 100 : null,},
      odf: {frames: 0, trays: 0, total_ports: 0, occupied_ports: 0, faulty_ports: 0, occupancy_pct: null,},
      power: {rated_watts: ratedWattsSum > 0 ? ratedWattsSum : null, measured_watts: null, rated_source: 'cmdb_calc', measured_source: 'no_data',},
      action_items: {
        unlocated_racks: unlocatedRackRows.slice(0, 20).map((r) => ({
          id: r.id,
          name: r.name,
          site_id: r.site_id || null,
          site_name: r.site_name || r.site_label || null,
          location_id: r.location_id || null,
        })),
        faulty_odf_ports: [],
      },
    };
  }, [summary, sites, racks, selectedSiteId]);
  const globeEnabled = globeStatusLoaded && globeStatus.enabled === true;
  const isGlobeRequested = requestedSubView === 'globe';
  const showGlobeBlockedNotice = isGlobeRequested && !globeEnabled;
  const shouldMountGlobe = isGlobeRequested && globeEnabled;
  const handleSiteFilterChange = useCallback(
    (nextSiteId: string) => {
      setSelectedSiteId(nextSiteId);
      const nextSubView: DcimOverviewSubView = requestedSubView === 'globe' && globeEnabled ? 'globe' : requestedSubView === 'map' ? 'map' : 'default';
      navigatePath( buildDcimOverviewPath(nextSubView, nextSiteId ? { siteId: nextSiteId } : undefined), onNavigateDcim,);
    },
    [globeEnabled, onNavigateDcim, requestedSubView],
  );
  const handleSwitchMapTab = useCallback(
    (tab: 'map' | 'globe') => {
      if (tab === 'globe' && !globeEnabled) return;
      setRequestedSubView(tab);
      navigatePath( buildDcimOverviewPath(tab, selectedSiteId ? { siteId: selectedSiteId } : undefined), onNavigateDcim,);
    },
    [globeEnabled, onNavigateDcim, selectedSiteId],
  );
  const handleFallbackTo2D = useCallback(() => {
    setRequestedSubView('map');
    navigatePath( buildDcimOverviewPath('map', selectedSiteId ? { siteId: selectedSiteId } : undefined), onNavigateDcim,);
  }, [onNavigateDcim, selectedSiteId]);
  const handleDrillToRooms = useCallback( (siteId: string) => { navigatePath(buildDcimRoomsPath(siteId ? { siteId } : undefined), onNavigateDcim); }, [onNavigateDcim], );
  const handleDrillToBuildings = useCallback( (siteId: string) => { navigatePath(buildDcimBuildingsPath(siteId ? { siteId } : undefined), onNavigateDcim); }, [onNavigateDcim], );
  const siteQuery = useMemo( () => (selectedSiteId ? { siteId: selectedSiteId } : undefined), [selectedSiteId], );
  const mapSites = useMemo(() => {
    if (!selectedSiteId) return sites;
    const match = sites.filter((s) => s.id === selectedSiteId);
    return match.length > 0 ? match : sites;
  }, [sites, selectedSiteId]);
  const globeSites = useMemo(
    () =>
      mapSites.map((s) => ({
        id: s.id,
        site_code: s.site_code,
        site_name: s.site_name,
        city: s.city ?? undefined,
        country: s.country ?? undefined,
        state_province: s.state_province ?? undefined,
        latitude: s.latitude ?? null,
        longitude: s.longitude ?? null,
        rack_count: racks.filter((r) => r.site_id === s.id).length,
      })),
    [mapSites, racks],
  );
  const { counts, u_capacity, odf, power, action_items } = effectiveSummary;
  return (
    <div className="flex flex-col gap-3 p-3.5 md:px-4 md:py-3 xl:h-full xl:min-h-0 xl:overflow-hidden">
      <PageHero
        icon={Globe}
        compact
        className="shrink-0"
        title={zh ? 'DCIM 资源总览' : 'DCIM Resource Overview'}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <div ref={sitePickerRef} className="relative">
              <button
                type="button"
                aria-label={zh ? '搜索或筛选站点' : 'Search or filter site'}
                onClick={() => {
                  setSitePickerOpen((prev) => !prev);
                  setSitePickerQuery('');
                }}
                className="inline-flex min-w-[168px] items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors hover:border-cyan-500/60"
                style={{background: 'var(--card-bg)', borderColor: sitePickerOpen ? '#06b6d4' : 'var(--card-border)', color: 'var(--body-text)',}}
              >
                <span className="flex items-center gap-1.5 truncate">
                  <MapPin size={12} className="shrink-0 text-cyan-600 dark:text-cyan-400" />
                  <span className="truncate"> {selectedSiteObj ? selectedSiteObj.site_name : (zh ? '全部站点' : 'All Sites')} </span>
                </span>
                <ChevronDown size={13} className="shrink-0 opacity-70" />
              </button>
              {sitePickerOpen && (
                <div
                  className="absolute right-0 top-full z-40 mt-1.5 w-64 overflow-hidden rounded-xl border shadow-xl"
                  style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
                >
                  <div className="flex items-center gap-1.5 border-b px-2.5 py-2" style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }} >
                    <Search size={12} style={{ color: 'var(--muted-text)' }} />
                    <input
                      autoFocus
                      type="text"
                      value={sitePickerQuery}
                      onChange={(e) => setSitePickerQuery(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && filteredSiteOptions.length > 0) {
                          e.preventDefault();
                          handleSiteFilterChange(filteredSiteOptions[0].id);
                          setSitePickerOpen(false);
                        } else if (e.key === 'Escape') {
                          setSitePickerOpen(false);
                        }
                      }}
                      placeholder={zh ? '输入站点名称 / 城市搜索…' : 'Search site or city…'}
                      className="min-w-0 flex-1 bg-transparent text-xs outline-none"
                      style={{ color: 'var(--body-text)' }}
                    />
                    {sitePickerQuery && (
                      <button type="button" onClick={() => setSitePickerQuery('')} className="rounded p-0.5 hover:bg-slate-500/15" >
                        <X size={11} style={{ color: 'var(--muted-text)' }} />
                      </button>
                    )}
                  </div>
                  <div className="max-h-60 overflow-y-auto p-1 text-xs">
                    {!sitePickerQuery.trim() && (
                      <button
                        type="button"
                        onClick={() => {
                          handleSiteFilterChange('');
                          setSitePickerOpen(false);
                        }}
                        className="flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left hover:bg-cyan-500/10"
                        style={{ color: 'var(--body-text)' }}
                      >
                        <span className="font-medium">{zh ? '全部站点' : 'All Sites'}</span>
                        {!selectedSiteId && <Check size={13} className="text-cyan-600 dark:text-cyan-400" />}
                      </button>
                    )}
                    {filteredSiteOptions.length === 0 ? (
                      <div className="px-2.5 py-3 text-center text-[11px]" style={{ color: 'var(--muted-text)' }}> {zh ? '无匹配站点' : 'No matching sites'} </div>
                    ) : (
                      filteredSiteOptions.map((site) => {
                        const active = selectedSiteId === site.id;
                        const locHint = [site.state_province, site.city].filter(Boolean).join(' · ');
                        return (
                          <button
                            key={site.id}
                            type="button"
                            onClick={() => {
                              handleSiteFilterChange(site.id);
                              setSitePickerOpen(false);
                            }}
                            className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors ${
                              active ? 'bg-cyan-500/15' : 'hover:bg-cyan-500/10'
                            }`}
                          >
                            <div className="min-w-0">
                              <div className="truncate font-medium" style={{ color: 'var(--heading-text)' }}> {site.site_name} </div>
                              {locHint && (
                                <div className="truncate text-[10px]" style={{ color: 'var(--muted-text)' }}> {locHint} </div>
                              )}
                            </div>
                            {active && <Check size={13} className="shrink-0 text-cyan-600 dark:text-cyan-400" />}
                          </button>
                        );
                      })
                    )}
                  </div>
                </div>
              )}
            </div>
            <ActionButton variant="primary" size="sm" onClick={() => setShowQuickRoomModal(true)} > <Plus size={13} /> {zh ? '一键建机房' : 'New Room'} </ActionButton>
            <ActionButton variant="default" size="sm" onClick={() => setRefreshNonce((n) => n + 1)} disabled={summaryLoading} >
              <RefreshCw size={13} className={summaryLoading ? 'animate-spin' : ''} />
              {zh ? '刷新' : 'Refresh'}
            </ActionButton>
          </div>
        }
      />
      {summaryError && (
        <div
          className="flex shrink-0 items-center justify-between gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-700 dark:text-amber-300"
          role="status"
        >
          <span className="flex items-center gap-2">
            <AlertTriangle size={14} />
            {zh
              ? `汇总接口暂不可用（${summaryError}），已回退至基础机柜清单估算视图。`
              : `Summary API unavailable (${summaryError}); showing fallback estimates from rack summaries.`}
          </span>
        </div>
      )}
      {/* Main 1-screen Zero-Scroll Split: Full-Height Map + Compact KPI/Backlog Right Rail */}
      <div className="grid grid-cols-1 items-stretch gap-3 xl:min-h-0 xl:flex-1 xl:grid-cols-[minmax(0,1fr)_340px]">
      {/* Center Map / Optional Compliance-Gated 3D Globe */}
      <div className="flex flex-col overflow-hidden rounded-xl border shadow-sm xl:min-h-0" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }} >
        {globeEnabled && (
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-4 py-2" style={{ borderColor: 'var(--card-border)' }} >
            <span className="text-sm font-semibold" style={{ color: 'var(--heading-text)' }}> {zh ? '站点空间地理分布' : 'Site Topology'} </span>
            <div className="flex items-center gap-1 rounded-lg border p-0.5" style={{ borderColor: 'var(--card-border)' }}>
              <button
                type="button"
                onClick={() => handleSwitchMapTab('map')}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-semibold transition-colors ${
                  !shouldMountGlobe ? 'bg-cyan-600 text-white' : ''
                }`}
                style={shouldMountGlobe ? { color: 'var(--muted-text)' } : undefined}
              >
                <MapIcon size={13} />
                {zh ? '2D 地图' : '2D Map'}
              </button>
              <button
                type="button"
                onClick={() => handleSwitchMapTab('globe')}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-semibold transition-colors ${
                  shouldMountGlobe ? 'bg-cyan-600 text-white' : ''
                }`}
                style={!shouldMountGlobe ? { color: 'var(--muted-text)' } : undefined}
              >
                <Globe size={13} />
                {zh ? '3D 地球仪' : '3D Globe'}
              </button>
            </div>
          </div>
        )}
        {/* T40: Compliance-blocked notice when user directly navigates to /dcim/overview/globe while disabled */}
        {showGlobeBlockedNotice && (
          <div className="border-b border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex items-start gap-2.5">
                <ShieldAlert size={16} className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" />
                <div>
                  <div className="font-semibold text-amber-800 dark:text-amber-200">
                    {zh
                      ? '3D 地球仪当前因地图合规门禁处于关闭状态，已为您保留合规 2D 地图视图。'
                      : '3D Globe is currently disabled by the map compliance release gate. Showing compliant 2D Map.'}
                  </div>
                  <div className="mt-1 text-[11px] text-amber-700/90 dark:text-amber-300/90">
                    <span>{zh ? '阻断原因：' : 'Reason: '}</span>
                    {(globeStatus.blocked_reasons && globeStatus.blocked_reasons.length > 0
                      ? globeStatus.blocked_reasons
                      : [globeStatus.reason_code || 'GLOBE_COMPLIANCE_BLOCKED']
                    ).join('；')}
                  </div>
                </div>
              </div>
              <button type="button" onClick={handleFallbackTo2D} className="shrink-0 rounded-md bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-700" >
                {zh ? '切换到合规 2D 地图' : 'Switch to Compliant 2D Map'}
              </button>
            </div>
          </div>
        )}
        <div className="relative flex min-h-[460px] w-full flex-1 flex-col xl:min-h-0">
          {shouldMountGlobe ? (
            <React.Suspense
              fallback={
                <div className="flex h-full items-center justify-center text-xs" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '正在按需加载 3D 地球仪模块...' : 'Lazy-loading 3D Globe module...'}
                </div>
              }
            >
              <CompliantGlobeView
                sites={globeSites}
                selectedSiteId={selectedSiteId}
                complianceStatus={globeStatus}
                zh={zh}
                onSelectSite={handleSiteFilterChange}
                onDrillToRooms={handleDrillToRooms}
                onFallbackTo2D={handleFallbackTo2D}
              />
            </React.Suspense>
          ) : (
            <React.Suspense
              fallback={
                <div className="flex h-full items-center justify-center text-xs" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '正在加载合规 2D 站点地图...' : 'Loading compliant 2D site map...'}
                </div>
              }
            >
              {mapLoading && sites.length === 0 ? (
                <div className="flex h-full items-center justify-center text-xs" style={{ color: 'var(--muted-text)' }}> {zh ? '正在加载站点数据...' : 'Loading site topology...'} </div>
              ) : (
                <SiteWorldMapView
                  sites={mapSites}
                  racks={racks}
                  selectedSiteId={selectedSiteId}
                  zh={zh}
                  hideSiteSearch
                  embedded
                  onSelectSite={handleSiteFilterChange}
                  onEnterSiteBuilding={handleDrillToBuildings}
                  onEnterSiteOverview={handleDrillToRooms}
                />
              )}
            </React.Suspense>
          )}
        </div>
      </div>
      {/* Right Rail: Unified KPI Panel + Clean Hairline Backlog + Quick Workspaces */}
      <div className="flex flex-col gap-2.5 xl:min-h-0 xl:overflow-hidden">
        {/* Unified 5-KPI Summary Card */}
        <div className="shrink-0 overflow-hidden rounded-xl border shadow-sm" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}>
          <div className="grid grid-cols-2">
            <div className="border-b border-r p-3" style={{ borderColor: 'var(--card-border)' }}>
              <div className="flex items-center justify-between text-[11px]" style={{ color: 'var(--muted-text)' }}>
                <span>{zh ? '空间与机柜' : 'Spatial & Racks'}</span>
                <span className="rounded-md bg-cyan-500/10 p-1 text-cyan-500"><Building2 size={12} /></span>
              </div>
              <div className="mt-1 flex items-baseline gap-1">
                <span className="text-[22px] font-bold leading-none tabular-nums" style={{ color: 'var(--heading-text)' }}>{counts.racks}</span>
                <span className="text-[10.5px]" style={{ color: 'var(--muted-text)' }}>{zh ? '台' : 'racks'}</span>
              </div>
              <div className="mt-1.5 flex flex-wrap items-center justify-between gap-x-1.5 text-[10px]" style={{ color: 'var(--muted-text)' }}>
                <span>{zh ? `${counts.sites}站·${counts.buildings}楼·${counts.rooms}房` : `${counts.sites}S·${counts.buildings}B·${counts.rooms}R`}</span>
                <span>{zh ? `已定位 ${counts.located_racks}/${counts.racks}` : `Located ${counts.located_racks}/${counts.racks}`}</span>
              </div>
              <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-slate-500/15">
                <div className="h-full rounded-full bg-cyan-500 transition-all" style={{ width: `${counts.racks > 0 ? Math.min(100, (counts.located_racks / counts.racks) * 100) : 0}%` }} />
              </div>
              {counts.unlocated_racks > 0 && (
                <button
                  type="button"
                  onClick={() => navigatePath(buildDcimRacksPath(siteQuery), onNavigateDcim)}
                  className="mt-1 text-[10px] font-semibold text-amber-600 hover:underline dark:text-amber-400"
                >
                  {zh ? `待定位 ${counts.unlocated_racks} 台` : `${counts.unlocated_racks} unlocated`}
                </button>
              )}
            </div>
            <div className="border-b p-3" style={{ borderColor: 'var(--card-border)' }}>
              <div className="flex items-center justify-between text-[11px]" style={{ color: 'var(--muted-text)' }}>
                <span>{zh ? '已上架设备' : 'Mounted Dev'}</span>
                <span className="rounded-md bg-indigo-500/10 p-1 text-indigo-500"><Server size={12} /></span>
              </div>
              <div className="mt-1 flex items-baseline gap-1">
                <span className="text-[22px] font-bold leading-none tabular-nums" style={{ color: 'var(--heading-text)' }}>{counts.mounted_devices}</span>
                <span className="text-[10.5px]" style={{ color: 'var(--muted-text)' }}>{zh ? '台' : 'units'}</span>
              </div>
              <div className="mt-1.5 flex items-center justify-between gap-1.5 text-[10px] tabular-nums" style={{ color: 'var(--muted-text)' }}>
                <span>
                  {counts.racks > 0
                    ? (zh ? `分布于 ${counts.racks} 台机柜` : `Across ${counts.racks} rack(s)`)
                    : (zh ? '暂无机柜' : 'No racks yet')}
                </span>
              </div>
              <div className="mt-1 text-[10px] tabular-nums" style={{ color: 'var(--muted-text)' }}>
                {counts.racks > 0
                  ? (zh ? `柜均 ${(counts.mounted_devices / counts.racks).toFixed(1)} 台` : `Avg ${(counts.mounted_devices / counts.racks).toFixed(1)} / rack`)
                  : '—'}
              </div>
            </div>
            <div className="border-r p-3" style={{ borderColor: 'var(--card-border)' }}>
              <div className="flex items-center justify-between text-[11px]" style={{ color: 'var(--muted-text)' }}>
                <span>{zh ? 'U 位利用率' : 'U Utilization'}</span>
                <span className="rounded-md bg-emerald-500/10 p-1 text-emerald-500"><Layers size={12} /></span>
              </div>
              <div className="mt-1 text-[22px] font-bold leading-none tabular-nums" style={{ color: 'var(--heading-text)' }}>{formatPct(u_capacity.utilization_pct)}</div>
              <div className="mt-1.5 truncate text-[10px] tabular-nums" style={{ color: 'var(--muted-text)' }}>
                {`${u_capacity.used_u} / ${u_capacity.total_u}`}
              </div>
              <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-slate-500/15">
                <div className="h-full rounded-full bg-emerald-500 transition-all" style={{ width: `${u_capacity.total_u > 0 ? Math.min(100, (u_capacity.used_u / u_capacity.total_u) * 100) : 0}%` }} />
              </div>
            </div>
            <div className="p-3" style={{ borderColor: 'var(--card-border)' }}>
              <div className="flex items-center justify-between text-[11px]" style={{ color: 'var(--muted-text)' }}>
                <span>{zh ? '光纤端子' : 'Optical Ports'}</span>
                <span className="rounded-md bg-sky-500/10 p-1 text-sky-500"><Cable size={12} /></span>
              </div>
              <div className="mt-1 text-[22px] font-bold leading-none tabular-nums" style={{ color: 'var(--heading-text)' }}>{formatPct(odf.occupancy_pct)}</div>
              <div className="mt-1.5 flex flex-wrap items-center gap-x-1.5 text-[10px] tabular-nums" style={{ color: 'var(--muted-text)' }}>
                <span>{odf.occupied_ports}/{odf.total_ports}{zh ? '芯' : 'p'}</span>
                {odf.faulty_ports > 0 && (
                  <button
                    type="button"
                    onClick={() => navigatePath(buildDcimOdfPath({ query: siteQuery }), onNavigateDcim)}
                    className="font-semibold text-rose-600 hover:underline dark:text-rose-400"
                  >
                    {zh ? `故障 ${odf.faulty_ports}` : `${odf.faulty_ports} fault`}
                  </button>
                )}
              </div>
              <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-slate-500/15">
                <div className="h-full rounded-full bg-sky-500 transition-all" style={{ width: `${odf.total_ports > 0 ? Math.min(100, (odf.occupied_ports / odf.total_ports) * 100) : 0}%` }} />
              </div>
            </div>
          </div>
          <div className="flex items-center justify-between gap-2 border-t px-3 py-2" style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}>
            <div className="flex items-center gap-1.5 text-[11px]" style={{ color: 'var(--muted-text)' }}>
              <span className="rounded-md bg-amber-500/10 p-1 text-amber-500"><Zap size={12} /></span>
              <span>{zh ? '功耗概览' : 'Power'}</span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="text-sm font-bold tabular-nums" style={{ color: 'var(--heading-text)' }}>
                {power.rated_watts != null && power.rated_watts > 0 ? formatWatts(power.rated_watts) : '—'}
              </span>
              <span className="rounded bg-slate-500/10 px-1.5 py-0.5 text-[9.5px] font-medium" style={{ color: 'var(--muted-text)' }}>
                {power.rated_watts != null && power.rated_watts > 0 ? (zh ? '额定估算' : 'Rated') : (zh ? '未配置' : 'Unset')}
              </span>
            </div>
            {power.measured_watts != null && (
              <span className="truncate text-[10px] tabular-nums" style={{ color: 'var(--muted-text)' }}>
                {zh ? `实时 ${formatWatts(power.measured_watts)}` : `Live ${formatWatts(power.measured_watts)}`}
              </span>
            )}
          </div>
        </div>
        {/* Tabbed Actionable Backlog (clean hairline rows, internal scroll prevents page overflow) */}
        <div className="flex min-h-[180px] flex-1 flex-col overflow-hidden rounded-xl border shadow-sm xl:min-h-0" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}>
          <div className="flex shrink-0 items-center justify-between gap-2 border-b px-3 py-2" style={{ borderColor: 'var(--card-border)' }}>
            <div className="inline-flex rounded-lg border p-0.5 text-[11px]" style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}>
              <button
                type="button"
                onClick={() => setBacklogTab('unlocated')}
                className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-semibold transition-colors ${backlogTab === 'unlocated' ? 'bg-white shadow-sm dark:bg-slate-800' : 'opacity-70 hover:opacity-100'}`}
                style={{ color: 'var(--heading-text)' }}
              >
                <MapPin size={11} className="text-amber-500" />
                <span>{zh ? '待定位' : 'Unlocated'}</span>
                <span className="rounded-full bg-amber-500/15 px-1.5 text-[10px] font-semibold tabular-nums text-amber-700 dark:text-amber-300">{counts.unlocated_racks}</span>
              </button>
              <button
                type="button"
                onClick={() => setBacklogTab('odf')}
                className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-semibold transition-colors ${backlogTab === 'odf' ? 'bg-white shadow-sm dark:bg-slate-800' : 'opacity-70 hover:opacity-100'}`}
                style={{ color: 'var(--heading-text)' }}
              >
                <AlertTriangle size={11} className="text-rose-500" />
                <span>{zh ? '故障 ODF' : 'ODF Fault'}</span>
                <span className="rounded-full bg-rose-500/15 px-1.5 text-[10px] font-semibold tabular-nums text-rose-700 dark:text-rose-300">{odf.faulty_ports}</span>
              </button>
            </div>
            <button
              type="button"
              onClick={() => navigatePath(backlogTab === 'unlocated' ? buildDcimRacksPath(siteQuery) : buildDcimOdfPath({ query: siteQuery }), onNavigateDcim)}
              className="shrink-0 text-[11px] font-medium text-cyan-600 hover:underline dark:text-cyan-400"
            >
              {backlogTab === 'unlocated' ? (zh ? '查看全部' : 'View all') : (zh ? '进入光配' : 'Open ODF')}
            </button>
          </div>
          <div className="flex-1 divide-y overflow-y-auto xl:min-h-0" style={{ borderColor: 'var(--card-border)' }}>
            {backlogTab === 'unlocated' ? (
              action_items.unlocated_racks.length === 0 ? (
                <div className="px-3 py-6 text-center text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '当前筛选范围内没有待定位机柜' : 'No unlocated racks in current scope'}
                </div>
              ) : (
                action_items.unlocated_racks.slice(0, 20).map((rack) => {
                  const roomTarget = rack.room_id || rack.location_id;
                  const targetPath = roomTarget
                    ? buildDcimRoomDetailPath(roomTarget, 'layout', rack.site_id ? { siteId: rack.site_id } : undefined)
                    : buildDcimRackDetailPath(rack.id, 'elevation', rack.site_id ? { siteId: rack.site_id } : undefined);
                  return (
                    <button
                      key={rack.id}
                      type="button"
                      onClick={() => navigatePath(targetPath, onNavigateDcim)}
                      className="group flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs transition-colors hover:bg-cyan-500/[0.06]"
                      style={{ color: 'var(--body-text)', borderColor: 'var(--card-border)' }}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500/80" />
                        <div className="min-w-0 truncate">
                          <span className="font-mono text-[11.5px] font-semibold" style={{ color: 'var(--heading-text)' }}>{rack.name}</span>
                          {rack.site_name && (
                            <span className="ml-2 text-[10px]" style={{ color: 'var(--muted-text)' }}>{rack.site_name}</span>
                          )}
                        </div>
                      </div>
                      <ArrowRight size={12} className="shrink-0 text-cyan-500 opacity-50 transition-all group-hover:translate-x-0.5 group-hover:opacity-100" />
                    </button>
                  );
                })
              )
            ) : action_items.faulty_odf_ports.length === 0 ? (
              <div className="px-3 py-6 text-center text-[11px]" style={{ color: 'var(--muted-text)' }}>
                {zh ? '当前筛选范围内无故障光纤端子' : 'No faulty optical ports in current scope'}
              </div>
            ) : (
              action_items.faulty_odf_ports.slice(0, 20).map((item, idx) => (
                <button
                  key={`${item.frame_id}-${item.tray_no ?? ''}-${item.port_no ?? idx}`}
                  type="button"
                  onClick={() =>
                    navigatePath(buildDcimOdfPath({ frameId: item.frame_id, query: item.site_id ? { siteId: item.site_id } : siteQuery }), onNavigateDcim)
                  }
                  className="group flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs transition-colors hover:bg-rose-500/[0.06]"
                  style={{ color: 'var(--body-text)', borderColor: 'var(--card-border)' }}
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-rose-500/85" />
                    <div className="min-w-0 truncate">
                      <span className="font-mono text-[11.5px] font-semibold" style={{ color: 'var(--heading-text)' }}>{item.frame_name}</span>
                      {item.tray_no != null && item.port_no != null && (
                        <span className="ml-2 text-[10px]" style={{ color: 'var(--muted-text)' }}>
                          {zh ? `盘 ${item.tray_no} · 端口 ${item.port_no}` : `Tray ${item.tray_no} · Port ${item.port_no}`}
                        </span>
                      )}
                    </div>
                  </div>
                  <ArrowRight size={12} className="shrink-0 text-rose-500 opacity-50 transition-all group-hover:translate-x-0.5 group-hover:opacity-100" />
                </button>
              ))
            )}
          </div>
        </div>
        {/* Compact Quick Workspace Strip */}
        <div className="grid shrink-0 grid-cols-3 gap-2">
          {[
            { title: zh ? '机房管理' : 'Rooms', icon: Building2, color: 'text-cyan-500', bg: 'bg-cyan-500/10', path: buildDcimRoomsPath(siteQuery) },
            { title: zh ? '机柜管理' : 'Racks', icon: HardDrive, color: 'text-indigo-500', bg: 'bg-indigo-500/10', path: buildDcimRacksPath(siteQuery) },
            { title: zh ? '光配管理' : 'ODF', icon: Cable, color: 'text-sky-500', bg: 'bg-sky-500/10', path: buildDcimOdfPath({ query: siteQuery }) },
          ].map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.path}
                type="button"
                onClick={() => navigatePath(item.path, onNavigateDcim)}
                className="flex flex-col items-center justify-center gap-1.5 rounded-xl border px-2 py-2.5 text-center shadow-sm transition-all hover:-translate-y-px hover:border-cyan-500/50"
                style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
              >
                <span className={`rounded-lg p-1.5 ${item.bg} ${item.color}`}><Icon size={14} /></span>
                <span className="text-[11px] font-semibold" style={{ color: 'var(--heading-text)' }}>{item.title}</span>
              </button>
            );
          })}
        </div>
      </div>
      </div>
      <QuickRoomCreateModal
        open={showQuickRoomModal}
        zh={zh}
        sites={sites}
        defaultSiteId={selectedSiteId}
        onClose={() => setShowQuickRoomModal(false)}
        onCreated={(res) => {
          setRefreshNonce((n) => n + 1);
          if (res?.room?.id) {
            navigatePath( buildDcimRoomDetailPath(res.room.id, 'layout', res.site?.id ? { siteId: res.site.id } : undefined), onNavigateDcim,);
          }
        }}
      />
    </div>
  );
};

export default DcimOverviewPage;

