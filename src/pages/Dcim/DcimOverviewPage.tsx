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

// Lazy-loaded 2D SVG map (zero WebGL)
const SiteWorldMapView = React.lazy(() =>
  import('../RackManagement/components/SiteWorldMapView').then((m) => ({
    default: m.SiteWorldMapView,
  })),
);

// Lazy-loaded 3D Globe — ONLY mounted when user explicitly opens /dcim/overview/globe
// AND backend /api/dcim/maps/globe/status returns enabled === true.
const CompliantGlobeView = React.lazy(() =>
  import('./CompliantGlobeView').then((m) => ({
    default: m.CompliantGlobeView,
  })),
);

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

export interface DcimOverviewFaultyOdfPortItem {
  frame_id: string;
  frame_name: string;
  tray_no?: number | null;
  port_no?: number | null;
  site_id?: string | null;
}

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
  counts: {
    sites: number;
    buildings: number;
    floors: number;
    rooms: number;
    racks: number;
    located_racks: number;
    unlocated_racks: number;
    mounted_devices: number;
  };
  u_capacity: {
    used_u: number;
    total_u: number;
    free_u: number;
    utilization_pct: number | null;
  };
  odf: {
    frames: number;
    trays: number;
    total_ports: number;
    occupied_ports: number;
    faulty_ports: number;
    occupancy_pct: number | null;
  };
  power: {
    rated_watts: number | null;
    measured_watts: number | null;
    capacity_watts?: number | null;
    rated_source?: string;
    measured_source?: string;
    observed_at?: string | null;
  };
  action_items: {
    unlocated_racks: DcimOverviewUnlocatedRackItem[];
    faulty_odf_ports: DcimOverviewFaultyOdfPortItem[];
  };
  site_breakdown?: DcimOverviewSiteBreakdownItem[];
}

export interface DcimOverviewPageProps {
  language: string;
  initialSubView?: DcimOverviewSubView;
  initialSiteId?: string;
  onNavigateDcim?: (path: string) => void;
}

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

export const DcimOverviewPage: React.FC<DcimOverviewPageProps> = ({
  language,
  initialSubView = 'default',
  initialSiteId = '',
  onNavigateDcim,
}) => {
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

  useEffect(() => {
    setSelectedSiteId(initialSiteId);
  }, [initialSiteId]);

  useEffect(() => {
    if (!sitePickerOpen) return;
    const onDocClick = (e: MouseEvent) => {
      if (sitePickerRef.current && !sitePickerRef.current.contains(e.target as Node)) {
        setSitePickerOpen(false);
      }
    };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [sitePickerOpen]);

  const selectedSiteObj = useMemo(
    () => sites.find((s) => s.id === selectedSiteId) || null,
    [sites, selectedSiteId],
  );

  const filteredSiteOptions = useMemo(() => {
    const q = sitePickerQuery.trim().toLowerCase();
    if (!q) return sites;
    return sites.filter((s) => {
      const hay = [s.site_name, s.city, s.state_province, s.country, s.address]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return hay.includes(q);
    });
  }, [sites, sitePickerQuery]);

  useEffect(() => {
    setRequestedSubView(initialSubView);
  }, [initialSubView]);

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
  useEffect(() => {
    void import('../RackManagement/components/SiteWorldMapView').catch(() => {});
  }, []);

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
      u_capacity: {
        used_u: usedU,
        total_u: totalU,
        free_u: Math.max(0, totalU - usedU),
        utilization_pct: totalU > 0 ? (usedU / totalU) * 100 : null,
      },
      odf: {
        frames: 0,
        trays: 0,
        total_ports: 0,
        occupied_ports: 0,
        faulty_ports: 0,
        occupancy_pct: null,
      },
      power: {
        rated_watts: ratedWattsSum > 0 ? ratedWattsSum : null,
        measured_watts: null,
        rated_source: 'cmdb_calc',
        measured_source: 'no_data',
      },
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
      const nextSubView: DcimOverviewSubView =
        requestedSubView === 'globe' && globeEnabled
          ? 'globe'
          : requestedSubView === 'map'
            ? 'map'
            : 'default';
      navigatePath(
        buildDcimOverviewPath(nextSubView, nextSiteId ? { siteId: nextSiteId } : undefined),
        onNavigateDcim,
      );
    },
    [globeEnabled, onNavigateDcim, requestedSubView],
  );

  const handleSwitchMapTab = useCallback(
    (tab: 'map' | 'globe') => {
      if (tab === 'globe' && !globeEnabled) return;
      setRequestedSubView(tab);
      navigatePath(
        buildDcimOverviewPath(tab, selectedSiteId ? { siteId: selectedSiteId } : undefined),
        onNavigateDcim,
      );
    },
    [globeEnabled, onNavigateDcim, selectedSiteId],
  );

  const handleFallbackTo2D = useCallback(() => {
    setRequestedSubView('map');
    navigatePath(
      buildDcimOverviewPath('map', selectedSiteId ? { siteId: selectedSiteId } : undefined),
      onNavigateDcim,
    );
  }, [onNavigateDcim, selectedSiteId]);

  const handleDrillToRooms = useCallback(
    (siteId: string) => {
      navigatePath(buildDcimRoomsPath(siteId ? { siteId } : undefined), onNavigateDcim);
    },
    [onNavigateDcim],
  );

  const handleDrillToBuildings = useCallback(
    (siteId: string) => {
      navigatePath(buildDcimBuildingsPath(siteId ? { siteId } : undefined), onNavigateDcim);
    },
    [onNavigateDcim],
  );

  const siteQuery = useMemo(
    () => (selectedSiteId ? { siteId: selectedSiteId } : undefined),
    [selectedSiteId],
  );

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
    <div className="flex flex-col gap-4 p-4 md:p-5">
      <PageHero
        icon={Globe}
        title={zh ? 'DCIM 资源总览' : 'DCIM Resource Overview'}
        subtitle={
          zh
            ? '跨站点空间规模、U 位容量、光纤端子与实时待办一屏掌控'
            : 'Cross-site spatial scale, U-slot capacity, optical ports, and actionable backlog'
        }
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
                style={{
                  background: 'var(--card-bg)',
                  borderColor: sitePickerOpen ? '#06b6d4' : 'var(--card-border)',
                  color: 'var(--body-text)',
                }}
              >
                <span className="flex items-center gap-1.5 truncate">
                  <MapPin size={12} className="shrink-0 text-cyan-600 dark:text-cyan-400" />
                  <span className="truncate">
                    {selectedSiteObj ? selectedSiteObj.site_name : (zh ? '全部站点' : 'All Sites')}
                  </span>
                </span>
                <ChevronDown size={13} className="shrink-0 opacity-70" />
              </button>

              {sitePickerOpen && (
                <div
                  className="absolute right-0 top-full z-40 mt-1.5 w-64 overflow-hidden rounded-xl border shadow-xl"
                  style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
                >
                  <div
                    className="flex items-center gap-1.5 border-b px-2.5 py-2"
                    style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}
                  >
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
                      <button
                        type="button"
                        onClick={() => setSitePickerQuery('')}
                        className="rounded p-0.5 hover:bg-slate-500/15"
                      >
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
                      <div className="px-2.5 py-3 text-center text-[11px]" style={{ color: 'var(--muted-text)' }}>
                        {zh ? '无匹配站点' : 'No matching sites'}
                      </div>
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
                              <div className="truncate font-medium" style={{ color: 'var(--heading-text)' }}>
                                {site.site_name}
                              </div>
                              {locHint && (
                                <div className="truncate text-[10px]" style={{ color: 'var(--muted-text)' }}>
                                  {locHint}
                                </div>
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
            <ActionButton
              variant="primary"
              size="sm"
              onClick={() => setShowQuickRoomModal(true)}
            >
              <Plus size={13} />
              {zh ? '一键建机房' : 'New Room'}
            </ActionButton>
            <ActionButton
              variant="default"
              size="sm"
              onClick={() => setRefreshNonce((n) => n + 1)}
              disabled={summaryLoading}
            >
              <RefreshCw size={13} className={summaryLoading ? 'animate-spin' : ''} />
              {zh ? '刷新' : 'Refresh'}
            </ActionButton>
          </div>
        }
      />

      {summaryError && (
        <div
          className="flex items-center justify-between gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-700 dark:text-amber-300"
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

      {/* KPI Cards */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-5">
        <div
          className="rounded-xl border p-3.5 shadow-sm"
          style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
        >
          <div className="flex items-center justify-between text-xs" style={{ color: 'var(--muted-text)' }}>
            <span>{zh ? '空间与机柜规模' : 'Spatial & Racks'}</span>
            <Building2 size={15} className="text-cyan-500" />
          </div>
          <div className="mt-2 text-2xl font-bold" style={{ color: 'var(--heading-text)' }}>
            {counts.racks}
            <span className="ml-1 text-xs font-normal" style={{ color: 'var(--muted-text)' }}>
              {zh ? '台机柜' : 'racks'}
            </span>
          </div>
          <div className="mt-1.5 flex flex-wrap gap-x-2.5 gap-y-0.5 text-[11px]" style={{ color: 'var(--muted-text)' }}>
            <span>{zh ? `站点 ${counts.sites}` : `${counts.sites} sites`}</span>
            <span>{zh ? `楼栋 ${counts.buildings}` : `${counts.buildings} bldgs`}</span>
            <span>{zh ? `机房 ${counts.rooms}` : `${counts.rooms} rooms`}</span>
            {counts.unlocated_racks > 0 && (
              <span className="font-semibold text-amber-600 dark:text-amber-400">
                {zh ? `待定位 ${counts.unlocated_racks}` : `${counts.unlocated_racks} unlocated`}
              </span>
            )}
          </div>
        </div>

        <div
          className="rounded-xl border p-3.5 shadow-sm"
          style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
        >
          <div className="flex items-center justify-between text-xs" style={{ color: 'var(--muted-text)' }}>
            <span>{zh ? '已上架设备' : 'Mounted Devices'}</span>
            <Server size={15} className="text-indigo-500" />
          </div>
          <div className="mt-2 text-2xl font-bold" style={{ color: 'var(--heading-text)' }}>
            {counts.mounted_devices}
          </div>
          <div className="mt-1.5 text-[11px]" style={{ color: 'var(--muted-text)' }}>
            {zh
              ? `已定位机柜 ${counts.located_racks} / ${counts.racks}`
              : `Located racks ${counts.located_racks} / ${counts.racks}`}
          </div>
        </div>

        <div
          className="rounded-xl border p-3.5 shadow-sm"
          style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
        >
          <div className="flex items-center justify-between text-xs" style={{ color: 'var(--muted-text)' }}>
            <span>{zh ? '加权 U 位使用率' : 'Weighted U Utilization'}</span>
            <Layers size={15} className="text-emerald-500" />
          </div>
          <div className="mt-2 text-2xl font-bold" style={{ color: 'var(--heading-text)' }}>
            {formatPct(u_capacity.utilization_pct)}
          </div>
          <div className="mt-1.5 text-[11px]" style={{ color: 'var(--muted-text)' }}>
            {zh
              ? `已用 ${u_capacity.used_u}U / 总计 ${u_capacity.total_u}U（剩余 ${u_capacity.free_u}U）`
              : `${u_capacity.used_u}U / ${u_capacity.total_u}U (${u_capacity.free_u}U free)`}
          </div>
        </div>

        <div
          className="rounded-xl border p-3.5 shadow-sm"
          style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
        >
          <div className="flex items-center justify-between text-xs" style={{ color: 'var(--muted-text)' }}>
            <span>{zh ? '光纤端子容量' : 'Optical Port Capacity'}</span>
            <Cable size={15} className="text-sky-500" />
          </div>
          <div className="mt-2 text-2xl font-bold" style={{ color: 'var(--heading-text)' }}>
            {formatPct(odf.occupancy_pct)}
          </div>
          <div className="mt-1.5 flex flex-wrap gap-x-2 text-[11px]" style={{ color: 'var(--muted-text)' }}>
            <span>
              {odf.occupied_ports} / {odf.total_ports} {zh ? '芯' : 'ports'}
            </span>
            <span>{zh ? `${odf.frames} 架 ODF` : `${odf.frames} frames`}</span>
            {odf.faulty_ports > 0 && (
              <span className="font-semibold text-rose-600 dark:text-rose-400">
                {zh ? `故障 ${odf.faulty_ports}` : `${odf.faulty_ports} fault`}
              </span>
            )}
          </div>
        </div>

        <div
          className="rounded-xl border p-3.5 shadow-sm"
          style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
        >
          <div className="flex items-center justify-between text-xs" style={{ color: 'var(--muted-text)' }}>
            <span>{zh ? '功耗概览' : 'Power Overview'}</span>
            <Zap size={15} className="text-amber-500" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold" style={{ color: 'var(--heading-text)' }}>
              {formatWatts(power.rated_watts)}
            </span>
            <span className="rounded bg-slate-500/10 px-1.5 py-0.5 text-[10px] font-medium" style={{ color: 'var(--muted-text)' }}>
              {zh ? '额定估算' : 'Rated (CMDB)'}
            </span>
          </div>
          <div className="mt-1.5 text-[11px]" style={{ color: 'var(--muted-text)' }}>
            {power.measured_watts != null
              ? zh
                ? `实时功耗：${formatWatts(power.measured_watts)}`
                : `Measured: ${formatWatts(power.measured_watts)}`
              : zh
                ? '实时功耗：未采集（无实时遥测）'
                : 'Measured power: Not collected'}
          </div>
        </div>
      </div>

      {/* Center Map / Optional Compliance-Gated 3D Globe */}
      <div
        className="overflow-hidden rounded-xl border shadow-sm"
        style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
      >
        <div
          className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5"
          style={{ borderColor: 'var(--card-border)' }}
        >
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold" style={{ color: 'var(--heading-text)' }}>
              {zh ? '站点空间地理分布' : 'Global & Regional Site Topology'}
            </span>
            <span className="text-xs" style={{ color: 'var(--muted-text)' }}>
              {zh ? '点击城市展开站点列表，选中站点钻取至机房管理' : 'Click a city to inspect sites and drill into rooms'}
            </span>
          </div>

          {globeEnabled && (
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
                {zh ? '中国 / 世界 2D 地图' : 'China / World 2D Map'}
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
          )}
        </div>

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
              <button
                type="button"
                onClick={handleFallbackTo2D}
                className="shrink-0 rounded-md bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-700"
              >
                {zh ? '切换到合规 2D 地图' : 'Switch to Compliant 2D Map'}
              </button>
            </div>
          </div>
        )}

        <div className="relative flex h-[560px] lg:h-[620px] w-full flex-col">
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
                <div className="flex h-full items-center justify-center text-xs" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '正在加载站点数据...' : 'Loading site topology...'}
                </div>
              ) : (
                <SiteWorldMapView
                  sites={mapSites}
                  racks={racks}
                  selectedSiteId={selectedSiteId}
                  zh={zh}
                  hideSiteSearch
                  onSelectSite={handleSiteFilterChange}
                  onEnterSiteBuilding={handleDrillToBuildings}
                  onEnterSiteOverview={handleDrillToRooms}
                />
              )}
            </React.Suspense>
          )}
        </div>
      </div>

      {/* Bottom: Actionable Items + Quick Links to 3 Workspaces */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* Unlocated Racks */}
        <div
          className="rounded-xl border p-4 shadow-sm"
          style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
        >
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold" style={{ color: 'var(--heading-text)' }}>
              <MapPin size={15} className="text-amber-500" />
              <span>{zh ? '待定位机柜' : 'Unlocated Racks'}</span>
              <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-700 dark:text-amber-300">
                {counts.unlocated_racks}
              </span>
            </div>
            <button
              type="button"
              onClick={() => navigatePath(buildDcimRacksPath(siteQuery), onNavigateDcim)}
              className="text-xs font-medium text-cyan-600 hover:underline dark:text-cyan-400"
            >
              {zh ? '查看全部' : 'View all'}
            </button>
          </div>

          <div className="mt-3 space-y-1.5">
            {action_items.unlocated_racks.length === 0 ? (
              <div className="rounded-lg border border-dashed px-3 py-4 text-center text-xs" style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}>
                {zh ? '当前筛选范围内没有待定位机柜' : 'No unlocated racks in current scope'}
              </div>
            ) : (
              action_items.unlocated_racks.slice(0, 6).map((rack) => {
                const roomTarget = rack.room_id || rack.location_id;
                const targetPath = roomTarget
                  ? buildDcimRoomDetailPath(roomTarget, 'layout', rack.site_id ? { siteId: rack.site_id } : undefined)
                  : buildDcimRackDetailPath(rack.id, 'elevation', rack.site_id ? { siteId: rack.site_id } : undefined);
                return (
                  <button
                    key={rack.id}
                    type="button"
                    onClick={() => navigatePath(targetPath, onNavigateDcim)}
                    className="flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-xs transition-colors hover:border-cyan-500/60"
                    style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                  >
                    <div className="min-w-0 truncate">
                      <span className="font-semibold">{rack.name}</span>
                      {rack.site_name && (
                        <span className="ml-2 text-[11px]" style={{ color: 'var(--muted-text)' }}>
                          {rack.site_name}
                        </span>
                      )}
                    </div>
                    <ArrowRight size={13} className="shrink-0 text-cyan-500" />
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Faulty ODF Ports */}
        <div
          className="rounded-xl border p-4 shadow-sm"
          style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
        >
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold" style={{ color: 'var(--heading-text)' }}>
              <AlertTriangle size={15} className="text-rose-500" />
              <span>{zh ? '故障 ODF 端子' : 'Faulty ODF Ports'}</span>
              <span className="rounded-full bg-rose-500/15 px-2 py-0.5 text-[11px] font-semibold text-rose-700 dark:text-rose-300">
                {odf.faulty_ports}
              </span>
            </div>
            <button
              type="button"
              onClick={() => navigatePath(buildDcimOdfPath({ query: siteQuery }), onNavigateDcim)}
              className="text-xs font-medium text-cyan-600 hover:underline dark:text-cyan-400"
            >
              {zh ? '进入光配' : 'Open ODF'}
            </button>
          </div>

          <div className="mt-3 space-y-1.5">
            {action_items.faulty_odf_ports.length === 0 ? (
              <div className="rounded-lg border border-dashed px-3 py-4 text-center text-xs" style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}>
                {zh ? '当前筛选范围内无故障光纤端子' : 'No faulty optical ports in current scope'}
              </div>
            ) : (
              action_items.faulty_odf_ports.slice(0, 6).map((item, idx) => (
                <button
                  key={`${item.frame_id}-${item.tray_no ?? ''}-${item.port_no ?? idx}`}
                  type="button"
                  onClick={() =>
                    navigatePath(
                      buildDcimOdfPath({
                        frameId: item.frame_id,
                        query: item.site_id ? { siteId: item.site_id } : siteQuery,
                      }),
                      onNavigateDcim,
                    )
                  }
                  className="flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-xs transition-colors hover:border-rose-500/60"
                  style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                >
                  <div className="min-w-0 truncate">
                    <span className="font-semibold">{item.frame_name}</span>
                    {item.tray_no != null && item.port_no != null && (
                      <span className="ml-2 text-[11px]" style={{ color: 'var(--muted-text)' }}>
                        {zh ? `盘 ${item.tray_no} · 端口 ${item.port_no}` : `Tray ${item.tray_no} · Port ${item.port_no}`}
                      </span>
                    )}
                  </div>
                  <ArrowRight size={13} className="shrink-0 text-rose-500" />
                </button>
              ))
            )}
          </div>
        </div>

        {/* Quick Workspace Entry Cards */}
        <div
          className="rounded-xl border p-4 shadow-sm"
          style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
        >
          <div className="text-sm font-semibold" style={{ color: 'var(--heading-text)' }}>
            {zh ? '快捷工作区入口' : 'DCIM Workspaces'}
          </div>
          <div className="mt-3 space-y-2">
            {[
              {
                title: zh ? '机房管理' : 'Room Management',
                desc: zh ? '楼栋 3D/2D、机房平面布局与 3D 实景巡检' : 'Buildings, 2D floorplans & 3D room scenes',
                icon: Building2,
                color: 'text-cyan-500',
                path: buildDcimRoomsPath(siteQuery),
              },
              {
                title: zh ? '机柜管理' : 'Rack Directory',
                desc: zh ? '跨站点机柜目录、2D 正反面 U 位与单柜 3D' : 'Cross-site rack directory, 2D elevation & single-rack 3D',
                icon: HardDrive,
                color: 'text-indigo-500',
                path: buildDcimRacksPath(siteQuery),
              },
              {
                title: zh ? '光配管理' : 'ODF Management',
                desc: zh ? 'ODF 配线架矩阵、跳纤台账与端到端光路追踪' : 'ODF port matrix, jumpers & end-to-end optical trace',
                icon: Cable,
                color: 'text-sky-500',
                path: buildDcimOdfPath({ query: siteQuery }),
              },
            ].map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.path}
                  type="button"
                  onClick={() => navigatePath(item.path, onNavigateDcim)}
                  className="flex w-full items-center justify-between gap-3 rounded-lg border p-2.5 text-left transition-colors hover:border-cyan-500/60"
                  style={{ borderColor: 'var(--card-border)' }}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <Icon size={16} className={`shrink-0 ${item.color}`} />
                    <div className="min-w-0">
                      <div className="text-xs font-semibold" style={{ color: 'var(--heading-text)' }}>
                        {item.title}
                      </div>
                      <div className="truncate text-[11px]" style={{ color: 'var(--muted-text)' }}>
                        {item.desc}
                      </div>
                    </div>
                  </div>
                  <ArrowRight size={14} className="shrink-0 text-cyan-500" />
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
            navigatePath(
              buildDcimRoomDetailPath(res.room.id, 'layout', res.site?.id ? { siteId: res.site.id } : undefined),
              onNavigateDcim,
            );
          }
        }}
      />
    </div>
  );
};

export default DcimOverviewPage;
