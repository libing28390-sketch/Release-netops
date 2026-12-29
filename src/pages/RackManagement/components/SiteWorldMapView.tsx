import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as d3 from 'd3';
import { feature, mesh } from 'topojson-client';
import worldCountriesTopo from 'world-atlas/countries-110m.json';
import chinaStandardGeo from '../data/china-standard-full.json';
import {
  AlertTriangle, Building2, Compass, Crosshair, Globe, Layers, Map as MapIcon, MapPin,
  Maximize2, Minimize2, Minus, Moon, Plus, RotateCcw, Search, Sun, X,
} from 'lucide-react';
import { MAP_DATA_REGISTRY, partitionResolvedSites, type ResolvedSiteGeo, type SiteGeoInput, type SiteHealthStatus } from '../siteGeoResolver';
import { buildMapClusters, clampViewportPan, computeFitViewport, computeSpiderfyPositions, layoutMapLabels, type LabelCandidateInput, type MapClusterNode, type RectBox } from '../mapLayoutEngine';
import { GEO_MAP_LABELS, type GeoMapLabel } from '../siteGeoLabels';
import type { RackSummary } from '../types';

export interface SiteWorldMapViewProps {
  sites: SiteGeoInput[];
  racks: RackSummary[];
  selectedSiteId?: string;
  zh?: boolean;
  hideSiteSearch?: boolean;
  embedded?: boolean;
  onSelectSite?: (siteId: string) => void;
  onEnterSiteBuilding: (siteId: string) => void;
  onEnterSiteOverview: (siteId: string) => void;
}

type MapTheme = 'light' | 'dark';
interface ThemeTokens {
  canvasBg: string; bgGradStart: string; bgGradMid: string; bgGradEnd: string;
  sphereFill: string; sphereStroke: string; graticuleStroke: string;
  foreignFillWorld: string; foreignStrokeWorld: string; worldBorderStroke: string;
  neighborFill: string; neighborStroke: string;
  chinaEmptyFill: string; chinaSiteZeroFill: string; chinaSiteLowFill: string; chinaSiteHighFill: string;
  emptyHoverFill: string; chinaSiteHoverFill: string;
  provinceBorder: string; nationalBorder: string; nineDashStroke: string;
  unknownAccent: string; impreciseAccent: string;
  geoTextProvince: string; geoTextCountry: string; geoTextHalo: string;
  selectedRing: string; leaderLine: string;
  pillBg: string; pillBorder: string; pillText: string; pillSelectedBg: string; pillSelectedBorder: string; pillSelectedText: string;
  insetBg: string; insetBorder: string; insetLand: string; insetText: string;
  footerBg: string; footerBorder: string; footerText: string;
  cardBg: string; cardBorder: string; cardHeaderBorder: string; cardTitle: string; cardSubtle: string;
  itemBg: string; itemBorder: string; itemSelectedBg: string; itemSelectedBorder: string;
  health: Record<SiteHealthStatus, string>;
}

const LIGHT_THEME: ThemeTokens = {
  canvasBg: '#DFE8F2', bgGradStart: '#EAF1F7', bgGradMid: '#DFE8F2', bgGradEnd: '#D3DFEC',
  sphereFill: '#EAF2FB', sphereStroke: '#93C5FD', graticuleStroke: '#94A3B8',
  foreignFillWorld: '#E8ECEF', foreignStrokeWorld: '#94A3B8', worldBorderStroke: '#CBD5E1',
  neighborFill: '#E4E7EC', neighborStroke: '#CBD5E1',
  chinaEmptyFill: '#F8FAFC', chinaSiteZeroFill: '#E3EFFC', chinaSiteLowFill: '#BBD8FB', chinaSiteHighFill: '#7CB3F5',
  emptyHoverFill: '#E8F1FC', chinaSiteHoverFill: '#60A5FA',
  provinceBorder: '#CBD5E1', nationalBorder: '#475569', nineDashStroke: '#2563EB',
  unknownAccent: '#2563EB', impreciseAccent: '#D97706',
  geoTextProvince: '#334155', geoTextCountry: '#475569', geoTextHalo: '#FFFFFF',
  selectedRing: '#1D4ED8', leaderLine: '#64748B',
  pillBg: 'rgba(255, 255, 255, 0.96)', pillBorder: '#CBD5E1', pillText: '#0F172A',
  pillSelectedBg: '#1D4ED8', pillSelectedBorder: '#1D4ED8', pillSelectedText: '#FFFFFF',
  insetBg: '#DCE6F1', insetBorder: '#94A3B8', insetLand: '#F8FAFC', insetText: '#334155',
  footerBg: 'rgba(255, 255, 255, 0.90)', footerBorder: '#CBD5E1', footerText: '#475569',
  cardBg: 'rgba(255, 255, 255, 0.97)', cardBorder: '#E2E8F0', cardHeaderBorder: '#F1F5F9', cardTitle: '#0F172A', cardSubtle: '#64748B',
  itemBg: 'rgba(248, 250, 252, 0.9)', itemBorder: '#E2E8F0', itemSelectedBg: 'rgba(239, 246, 255, 0.95)', itemSelectedBorder: '#3B82F6',
  health: { normal: '#10B981', warning: '#F59E0B', critical: '#EF4444', maintenance: '#6366F1', unknown: '#64748B' },
};

const DARK_THEME: ThemeTokens = {
  canvasBg: '#060E1A', bgGradStart: '#102642', bgGradMid: '#071222', bgGradEnd: '#040912',
  sphereFill: '#0A1424', sphereStroke: '#36536B', graticuleStroke: '#38BDF8',
  foreignFillWorld: '#111C2A', foreignStrokeWorld: '#2C4359', worldBorderStroke: '#1E3145',
  neighborFill: '#0E1A2A', neighborStroke: '#223850',
  chinaEmptyFill: '#12263C', chinaSiteZeroFill: '#183A5C', chinaSiteLowFill: '#1E4F7D', chinaSiteHighFill: '#2A6DA8',
  emptyHoverFill: '#1B3A5A', chinaSiteHoverFill: '#3480C2',
  provinceBorder: '#2A4766', nationalBorder: '#5FA0D6', nineDashStroke: '#60A5FA',
  unknownAccent: '#38BDF8', impreciseAccent: '#F59E0B',
  geoTextProvince: '#B8CADE', geoTextCountry: '#9FB3C8', geoTextHalo: '#071222',
  selectedRing: '#60A5FA', leaderLine: '#64748B',
  pillBg: 'rgba(15, 23, 42, 0.94)', pillBorder: '#334155', pillText: '#E2E8F0',
  pillSelectedBg: '#1E3A8A', pillSelectedBorder: '#3B82F6', pillSelectedText: '#F8FAFC',
  insetBg: '#0B1829', insetBorder: '#36536B', insetLand: '#14273C', insetText: '#94A3B8',
  footerBg: 'rgba(8, 15, 28, 0.88)', footerBorder: '#24384D', footerText: '#A5B8CA',
  cardBg: 'rgba(12, 22, 38, 0.95)', cardBorder: '#24384D', cardHeaderBorder: '#1E293B', cardTitle: '#F1F5F9', cardSubtle: '#94A3B8',
  itemBg: 'rgba(16, 28, 43, 0.88)', itemBorder: '#24384D', itemSelectedBg: 'rgba(30, 58, 138, 0.35)', itemSelectedBorder: '#3B82F6',
  health: { normal: '#22D3EE', warning: '#F59E0B', critical: '#EF4444', maintenance: '#818CF8', unknown: '#64748B' },
};

const WORLD_NON_CHINA_GEO: any = {
  type: 'FeatureCollection',
  features: ((feature(worldCountriesTopo as any, (worldCountriesTopo as any).objects.countries) as any).features || [])
    .filter((f: any) => !['156', '158'].includes(String(f?.id || ''))),
};
const CHINA_FEATURES: any[] = (chinaStandardGeo as any).features || [];
const CHINA_PROVINCES_GEO: any = { type: 'FeatureCollection', features: CHINA_FEATURES.filter((f) => !String(f?.properties?.adcode || '').includes('JD')) };
const CHINA_NINE_DASH_GEO: any = { type: 'FeatureCollection', features: CHINA_FEATURES.filter((f) => String(f?.properties?.adcode || '').includes('JD')) };
const WORLD_NON_CHINA_BORDERS = mesh(worldCountriesTopo as any, (worldCountriesTopo as any).objects.countries, (a: any, b: any) =>
  a !== b && !['156', '158'].includes(String(a?.id || '')) && !['156', '158'].includes(String(b?.id || '')),
);
const CHINA_SOURCE_META = MAP_DATA_REGISTRY.find((m) => m.id === 'china-standard-full');
// Frame mainland China + Hainan Island + Taiwan in the primary map while keeping all South China Sea islands
// legally rendered in the bottom zone and completely shown in the bottom-right South China Sea inset.
const CHINA_MAINLAND_FIT_GEO: any = {
  type: 'MultiPoint',
  coordinates: [[73.5, 53.6], [105.0, 53.6], [135.1, 53.6], [73.5, 17.6], [105.0, 17.6], [135.1, 17.6], [109.5, 18.2], [122.0, 25.3]],
};

const formatPower = (watts: number | null, zh: boolean) =>
  watts === null || !Number.isFinite(watts) ? (zh ? '暂无数据' : 'No data') : watts >= 1000 ? `${(watts / 1000).toFixed(1)} kW` : `${Math.round(watts)} W`;
const formatUtil = (pct: number | null, totalU: number, zh: boolean) =>
  totalU <= 0 || pct === null || !Number.isFinite(pct) ? (zh ? '不适用' : 'N/A') : `${pct}%`;

const HEALTH_LABELS: Record<SiteHealthStatus, [string, string]> = {
  normal: ['正常', 'Normal'], warning: ['告警', 'Warning'], critical: ['严重', 'Critical'],
  maintenance: ['维护中', 'Maintenance'], unknown: ['未知', 'Unknown'],
};
const healthStatusLabel = (status: SiteHealthStatus, zh: boolean) => (HEALTH_LABELS[status] || HEALTH_LABELS.unknown)[zh ? 0 : 1];
const HEALTH_PRIORITY: Record<SiteHealthStatus, number> = { critical: 4, warning: 3, maintenance: 2, normal: 1, unknown: 0 };
const isImpreciseCity = (label: string) => label === '未配置城市' || label === 'Unspecified City';
const cleanDisplayCity = (label: string) => {
  const trimmed = label.trim();
  return isImpreciseCity(trimmed) ? trimmed : trimmed.replace(/(特别行政区|市)$/, '').trim() || trimmed;
};
const truncateText = (text: string, maxLen = 10) => (text.length > maxLen ? `${text.slice(0, maxLen - 1)}…` : text);
const getHealthAccent = (status: SiteHealthStatus, theme: ThemeTokens) => (status === 'unknown' ? theme.unknownAccent : theme.health[status]);
const getSiteAccent = (status: SiteHealthStatus, imprecise: boolean, theme: ThemeTokens) => (imprecise ? theme.impreciseAccent : getHealthAccent(status, theme));
const formatClusterPillText = (c: MapClusterNode, zh: boolean) => {
  if (c.siteCount === 1 && isImpreciseCity(c.label) && c.sites[0]) {
    return `${truncateText(c.sites[0].site.site_name, 10)} · ${zh ? '待补' : 'No city'} · ${c.rackCount}${zh ? '柜' : 'R'}`;
  }
  return `${c.label} · ${c.siteCount}${zh ? '站' : ''} · ${c.rackCount}${zh ? '柜' : 'R'}`;
};
const TOOLBAR_FOCUS_CLS = 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/40';

const SiteMetricsGrid: React.FC<{
  rackCount: number; deviceCount: number; usedU: number; totalU: number; uUtilizationPct: number | null;
  ratedPowerW: number | null; measuredPowerW: number | null; zh: boolean; subtleColor: string; compact?: boolean;
}> = ({ rackCount, deviceCount, usedU, totalU, uUtilizationPct, ratedPowerW, measuredPowerW, zh, subtleColor, compact }) => (
  <div className={`${compact ? 'mt-2 gap-x-2 gap-y-1 text-[10px]' : 'mt-2.5 gap-x-3 gap-y-1.5 text-[10.5px]'} grid grid-cols-2`}>
    {[
      [compact ? (zh ? '机柜/设备' : 'Racks/Dev') : (zh ? '机柜 / 设备' : 'Racks / Dev'), compact ? `${rackCount}/${deviceCount}` : `${rackCount} / ${deviceCount}`],
      [compact ? (zh ? 'U利用率' : 'U Util') : (zh ? 'U位利用率' : 'U Util'), totalU > 0 ? `${usedU}/${totalU} (${formatUtil(uUtilizationPct, totalU, zh)})` : formatUtil(null, 0, zh)],
      [zh ? '额定功率' : (compact ? 'Rated' : 'Rated Power'), formatPower(ratedPowerW, zh)],
      [zh ? '实测功率' : 'Measured', formatPower(measuredPowerW, zh)],
    ].map(([k, v]) => (
      <div key={k} className="flex items-center justify-between"> <span style={{ color: subtleColor }}>{k}</span> <span className="font-mono font-semibold">{v}</span> </div>
    ))}
  </div>
);

// Regional atlas uses softer surrounding land and a continuous elevation tint.
const CHINA_THEMES: Record<MapTheme, ThemeTokens> = {
  light: {
    ...LIGHT_THEME,
    bgGradStart: '#F3FBFF', bgGradMid: '#E1F3FC', bgGradEnd: '#CDE8F8',
    neighborFill: '#EFF6FA', neighborStroke: '#CFDFE9', graticuleStroke: '#6098BB',
    chinaEmptyFill: '#C7E1F6', chinaSiteZeroFill: '#93CEF9', chinaSiteLowFill: '#54ADF5', chinaSiteHighFill: '#2779DE',
    provinceBorder: '#FAFDFF', nationalBorder: '#669CC8', emptyHoverFill: '#A4D4F6', chinaSiteHoverFill: '#1468CA',
    geoTextProvince: '#426381', geoTextHalo: '#E1F0FE', leaderLine: '#5489AF',
    pillText: '#102F4B', pillBorder: '#D5E6F2', pillSelectedBg: '#115AC7',
    insetBg: '#DDF1FC', insetLand: '#BADBF4', insetBorder: '#AACDE7',
    footerBg: 'rgba(255,255,255,0.94)', footerBorder: '#D6E5F1',
  },
  dark: {
    ...DARK_THEME,
    bgGradStart: '#123958', bgGradMid: '#092039', bgGradEnd: '#061428',
    neighborFill: '#0D243B', neighborStroke: '#1A3851',
    chinaEmptyFill: '#174569', chinaSiteZeroFill: '#1C638D', chinaSiteLowFill: '#1388B8', chinaSiteHighFill: '#0EACD4',
    provinceBorder: '#4481A7', nationalBorder: '#66DBFF', emptyHoverFill: '#215F8A', chinaSiteHoverFill: '#168ABA',
    geoTextProvince: '#BBDDF4', geoTextHalo: '#153C5A', leaderLine: '#76C5E8',
    pillBg: '#102C47', pillBorder: '#34719A', insetBg: '#0C233C', insetLand: '#19486A',
    health: { ...DARK_THEME.health, normal: '#34E8AF' },
  },
};

export const SiteWorldMapView: React.FC<SiteWorldMapViewProps> = ({
  sites, racks, selectedSiteId, zh = true, hideSiteSearch = false, embedded = false, onSelectSite, onEnterSiteBuilding, onEnterSiteOverview,
}) => {
  const L = useCallback((a: string, b: string) => (zh ? a : b), [zh]);
  const [mapScope, setMapScope] = useState<'china' | 'world'>('china');
  const [mapTheme, setMapTheme] = useState<MapTheme>(() => typeof document !== 'undefined' && document.documentElement.classList.contains('dark') ? 'dark' : 'light');
  const [selectedClusterId, setSelectedClusterId] = useState<string | null>(null);
  const [hoveredClusterId, setHoveredClusterId] = useState<string | null>(null);
  const [hoveredProvinceName, setHoveredProvinceName] = useState<string | null>(null);
  const [spiderfiedClusterId, setSpiderfiedClusterId] = useState<string | null>(null);
  const [showUnlocatedDrawer, setShowUnlocatedDrawer] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [smoothTransform, setSmoothTransform] = useState(false);
  const [siteSearchQuery, setSiteSearchQuery] = useState('');
  const [searchOpen, setSearchOpen] = useState(false);
  const [onlyAlerting, setOnlyAlerting] = useState(false);
  const [viewportSize, setViewportSize] = useState({ width: 960, height: 520 });
  const [flyingTarget, setFlyingTarget] = useState<{ siteName: string; regionLabel: string } | null>(null);
  const [zoom2D, setZoom2D] = useState(1);
  const [pan2D, setPan2D] = useState({ x: 0, y: 0 });
  const cursorCoordsElRef = useRef<HTMLDivElement | null>(null);
  const panRafRef = useRef<number | null>(null);
  const pendingPanRef = useRef<{ x: number; y: number } | null>(null);
  const rootContainerRef = useRef<HTMLDivElement | null>(null);
  const canvasContainerRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const justDraggedRef = useRef(false);
  const flyTimerRef = useRef<number | null>(null);
  const zoomRef = useRef(zoom2D); zoomRef.current = zoom2D;
  const panRef = useRef(pan2D); panRef.current = pan2D;
  const pendingFocus = useRef(false);
  const activatedSite = useRef<string | null>(null);
  const prevExternalSiteIdRef = useRef<string | undefined>(undefined);
  const dragRef = useRef<{ startX: number; startY: number; origX: number; origY: number; scaleX: number; scaleY: number; moved: boolean } | null>(null);
  const atlas = mapScope === 'china';
  const theme = atlas ? CHINA_THEMES[mapTheme] : mapTheme === 'dark' ? DARK_THEME : LIGHT_THEME;
  const { width: viewW, height: viewH } = viewportSize;
  const hasSites = sites.length > 0;
  useEffect(() => {
    if (!hasSites) return;
    const el = canvasContainerRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const updateSize = (w: number, h: number) => {
      const nextW = Math.max(320, Math.round(w));
      const nextH = Math.max(240, Math.round(h));
      setViewportSize((p) => Math.abs(p.width - nextW) < 1 && Math.abs(p.height - nextH) < 1 ? p : { width: nextW, height: nextH });
      setPan2D((p) => {
        const c = clampViewportPan(p.x, p.y, zoomRef.current, nextW, nextH);
        return Math.abs(c.panX - p.x) < 0.5 && Math.abs(c.panY - p.y) < 0.5 ? p : { x: c.panX, y: c.panY };
      });
    };
    const rect = el.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) updateSize(rect.width, rect.height);
    let resizeRafId: number | null = null;
    const observer = new ResizeObserver((entries) => {
      const entry = entries[entries.length - 1];
      if (!entry || entry.contentRect.width <= 0 || entry.contentRect.height <= 0) return;
      if (resizeRafId !== null) window.cancelAnimationFrame(resizeRafId);
      resizeRafId = window.requestAnimationFrame(() => { resizeRafId = null; updateSize(entry.contentRect.width, entry.contentRect.height); });
    });
    observer.observe(el);
    return () => {
      if (resizeRafId !== null) window.cancelAnimationFrame(resizeRafId);
      if (panRafRef.current !== null) window.cancelAnimationFrame(panRafRef.current);
      observer.disconnect();
    };
  }, [hasSites]);
  useEffect(() => {
    const onFs = () => setIsFullscreen(Boolean(document.fullscreenElement && document.fullscreenElement === rootContainerRef.current));
    document.addEventListener('fullscreenchange', onFs);
    return () => { document.removeEventListener('fullscreenchange', onFs); if (flyTimerRef.current) window.clearTimeout(flyTimerRef.current); if (panRafRef.current !== null) window.cancelAnimationFrame(panRafRef.current); };
  }, []);
  const toggleFullscreen = async () => {
    const el = rootContainerRef.current;
    if (!el) return;
    try { if (document.fullscreenElement === el) await document.exitFullscreen(); else await el.requestFullscreen(); } catch { /* ignore */ }
  };
  const partitioned = useMemo(() => partitionResolvedSites(sites, racks, zh), [sites, racks, zh]);
  const alertingSiteCount = useMemo(() => partitioned.located.filter((s) => s.alerting).length, [partitioned.located]);
  useEffect(() => {
    if (!alertingSiteCount) setOnlyAlerting(false);
  }, [alertingSiteCount]);
  const visibleLocatedSites = useMemo(() => onlyAlerting ? partitioned.located.filter((s) => s.alerting) : partitioned.located, [partitioned.located, onlyAlerting]);
  const needsWorld = visibleLocatedSites.some(({ lon, lat }) =>
    lon !== null && lat !== null && (lon < 73 || lon > 136 || lat < 17 || lat > 54));
  const searchMatches = useMemo(() => {
    const q = siteSearchQuery.trim().toLowerCase();
    if (!q) return [];
    return [...partitioned.located, ...partitioned.unlocated]
      .filter((i) => [i.site.site_name, i.site.site_code, i.cityLabel, i.regionLabel, i.fullAddress].filter(Boolean).join(' ').toLowerCase().includes(q))
      .slice(0, 8);
  }, [siteSearchQuery, partitioned.located, partitioned.unlocated]);
  const quickRegionChips = useMemo(() => {
    const groups = new Map<string, { key: string; label: string; sites: ResolvedSiteGeo[]; rackCount: number; healthStatus: SiteHealthStatus; isImprecise: boolean }>();
    for (const s of visibleLocatedSites) {
      const rawCity = (s.cityLabel || '').trim();
      const imprecise = isImpreciseCity(rawCity);
      const key = imprecise ? `__imprecise__:${s.site.id}` : cleanDisplayCity(rawCity || s.regionLabel || s.site.site_name);
      if (!key) continue;
      const label = imprecise ? `${truncateText(s.site.site_name, 10)} · ${zh ? '待补' : 'No city'}` : key;
      const ex = groups.get(key);
      if (ex) {
        ex.sites.push(s);
        ex.rackCount += s.rackCount;
        if (HEALTH_PRIORITY[s.healthStatus] > HEALTH_PRIORITY[ex.healthStatus]) ex.healthStatus = s.healthStatus;
      } else {
        groups.set(key, { key, label, sites: [s], rackCount: s.rackCount, healthStatus: s.healthStatus, isImprecise: imprecise });
      }
    }
    return Array.from(groups.values()).sort((a, b) => Number(a.isImprecise) - Number(b.isImprecise) || b.rackCount - a.rackCount || b.sites.length - a.sites.length).slice(0, 10);
  }, [visibleLocatedSites, zh]);
  const { projection, spherePath, worldNonChinaPath, neighborLandPath, chinaProvinceItems, chinaNineDashPath, bordersPath, graticulePath } = useMemo(() => {
    const isWorld = mapScope === 'world';
    const rightM = isWorld ? 18 : Math.max(48, Math.min(88, viewW * 0.08));
    const leftM = isWorld ? 18 : Math.max(20, Math.min(40, viewW * 0.03));
    const proj = isWorld
      ? d3.geoNaturalEarth1().rotate([-150, 0]).fitExtent([[16, 16], [Math.max(160, viewW - 16), Math.max(140, viewH - 36)]], { type: 'Sphere' } as any)
      : d3.geoConicEqualArea().parallels([25, 47]).rotate([-105, 0]).fitExtent([[leftM, 18], [Math.max(leftM + 120, viewW - rightM), Math.max(140, viewH - 58)]], CHINA_MAINLAND_FIT_GEO);
    const pathGen = d3.geoPath(proj);
    const provinceItems: Array<{ id: string; name: string; d: string; bounds: [[number, number], [number, number]] }> = [];
    for (const feat of CHINA_PROVINCES_GEO.features as any[]) {
      const d = pathGen(feat);
      if (!d) continue;
      const name = String(feat?.properties?.name || feat?.properties?.adcode || '');
      provinceItems.push({ id: String(feat?.properties?.adcode || name), name, d, bounds: pathGen.bounds(feat) });
    }
    return {
      projection: proj,
      spherePath: isWorld ? pathGen({ type: 'Sphere' } as any) || '' : '',
      worldNonChinaPath: isWorld ? pathGen(WORLD_NON_CHINA_GEO as any) || '' : '',
      neighborLandPath: !isWorld ? pathGen(WORLD_NON_CHINA_GEO as any) || '' : '',
      chinaProvinceItems: provinceItems,
      chinaNineDashPath: pathGen(CHINA_NINE_DASH_GEO as any) || '',
      bordersPath: isWorld ? pathGen(WORLD_NON_CHINA_BORDERS as any) || '' : '',
      graticulePath: pathGen(d3.geoGraticule10()) || '',
    };
  }, [mapScope, viewW, viewH]);
  const southSeaInset = useMemo(() => {
    const w = 96, h = 118;
    const pathGen = d3.geoPath(d3.geoMercator().center([113.5, 13.5]).scale(280).translate([w / 2, h / 2]));
    const southAdcodes = new Set(['440000', '450000', '460000', '710000', '810000', '820000', '350000']);
    const southFeats = (CHINA_PROVINCES_GEO.features as any[]).filter((f) => southAdcodes.has(String(f?.properties?.adcode || '')));
    const southGeo = southFeats.length > 0 ? { type: 'FeatureCollection', features: southFeats } : CHINA_PROVINCES_GEO;
    return { w, h, provincesPath: pathGen(southGeo as any) || '', nineDashPath: pathGen(CHINA_NINE_DASH_GEO as any) || '' };
  }, []);
  const clusterResult = useMemo(() => buildMapClusters({
    sites: visibleLocatedSites, mapScope, zoom: zoom2D, panX: pan2D.x, panY: pan2D.y, projection, selectedSiteId: selectedSiteId || null, hoveredSiteId: null, zh,
  }), [visibleLocatedSites, mapScope, zoom2D, pan2D.x, pan2D.y, projection, selectedSiteId, zh]);
  const allUnlocatedSites = useMemo<ResolvedSiteGeo[]>(() => {
    const map = new Map<string, ResolvedSiteGeo>();
    partitioned.unlocated.forEach((s) => map.set(s.site.id, s));
    clusterResult.unlocatedSites.forEach((s) => { if (!map.has(s.site.id)) map.set(s.site.id, s); });
    return Array.from(map.values());
  }, [partitioned.unlocated, clusterResult.unlocatedSites]);
  const viewportObstacles = useMemo<RectBox[]>(() => {
    const list: RectBox[] = [
      { x1: 6, y1: Math.max(0, viewH - 64), x2: Math.min(viewW * 0.65, 420), y2: viewH - 4 },
    ];
    if (mapScope === 'china') list.push({ x1: Math.max(0, viewW - southSeaInset.w - 18), y1: Math.max(0, viewH - southSeaInset.h - 18), x2: viewW - 6, y2: viewH - 6 });
    if (selectedClusterId || showUnlocatedDrawer) list.push({ x1: Math.max(0, viewW - 316), y1: 8, x2: viewW - 6, y2: Math.min(viewH - 8, 400) });
    return list;
  }, [mapScope, viewW, viewH, southSeaInset.w, southSeaInset.h, selectedClusterId, showUnlocatedDrawer]);
  const { placedSiteLabels, placedGeoLabels } = useMemo(() => {
    const candidates: LabelCandidateInput[] = clusterResult.clusters.map((c) => {
      const isSelected = c.containsSelectedSite || selectedClusterId === c.id;
      const displayLabel = mapScope === 'china' && c.siteCount === 1 && !isImpreciseCity(c.label)
        ? `${c.label} · ${c.rackCount}${zh ? ' 柜' : ' racks'}`
        : formatClusterPillText(c, zh);
      return { id: `site:${c.id}`, text: displayLabel, anchorX: c.sx, anchorY: c.sy, markerRadius: isSelected ? 12 : 9, kind: 'site', healthStatus: c.healthStatus, isSelected, isHovered: false, height: mapScope === 'china' ? 26 : 22, weight: c.rackCount * 10 + c.siteCount };
    });
    const geoCandidates: GeoMapLabel[] = mapScope === 'china'
      ? [...GEO_MAP_LABELS.filter((l) => l.alwaysShow), ...GEO_MAP_LABELS.filter((l) => !l.alwaysShow && l.tier === 'province')]
      : [...GEO_MAP_LABELS.filter((l) => l.tier === 'country'), ...(zoom2D >= 2.2 ? GEO_MAP_LABELS.filter((l) => l.alwaysShow) : [])];
    const geoMetaById = new Map<string, GeoMapLabel>();
    for (const item of geoCandidates) {
      const pt = projection([item.lon, item.lat]);
      if (!pt) continue;
      const sx = pt[0] * zoom2D + pan2D.x, sy = pt[1] * zoom2D + pan2D.y;
      if (sx < 14 || sx > viewW - 14 || sy < 12 || sy > viewH - 12) continue;
      const id = `geo:${item.tier}:${item.zh}`;
      geoMetaById.set(id, item);
      candidates.push({ id, text: zh ? item.zh : item.en, anchorX: sx, anchorY: sy, kind: 'geo', prominent: Boolean(item.alwaysShow), height: 15 });
    }
    const layout = layoutMapLabels({ candidates, viewportWidth: viewW, viewportHeight: viewH, obstacles: viewportObstacles, edgePadding: 8, labelGap: 5, diagonalOffset: 9 });
    const siteMap = new Map(clusterResult.clusters.map((c) => [`site:${c.id}`, c]));
    const sitePlaced: Array<{ placed: (typeof layout.placed)[number]; cluster: MapClusterNode }> = [];
    const geoPlaced: Array<{ placed: (typeof layout.placed)[number]; meta: GeoMapLabel }> = [];
    for (const p of layout.placed) {
      if (p.kind === 'site') { const c = siteMap.get(p.id); if (c) sitePlaced.push({ placed: p, cluster: c }); }
      else { const m = geoMetaById.get(p.id); if (m) geoPlaced.push({ placed: p, meta: m }); }
    }
    return { placedSiteLabels: sitePlaced, placedGeoLabels: geoPlaced };
  }, [clusterResult.clusters, selectedClusterId, mapScope, zoom2D, pan2D.x, pan2D.y, projection, viewW, viewH, viewportObstacles, zh]);
  const applyView = useCallback((z: number, x: number, y: number, smooth = true) => { setSmoothTransform(smooth); setZoom2D(z); setPan2D({ x, y }); }, []);
  const fitPoints = useCallback((points: Array<{ lon: number; lat: number }>, maxZoom: number, singlePointMaxZoom: number) => {
    const fit = computeFitViewport({ points, projection, width: viewW, height: viewH, mapScope, obstacles: viewportObstacles, maxZoom, singlePointMaxZoom });
    applyView(fit.zoom, fit.panX, fit.panY, true);
    return fit;
  }, [applyView, mapScope, projection, viewH, viewW, viewportObstacles]);
  const resetZoom = useCallback(() => { setSpiderfiedClusterId(null); applyView(1, 0, 0, true); }, [applyView]);
  const resetScopeView = useCallback((nextScope: 'china' | 'world') => {
    setMapScope(nextScope);
    setSelectedClusterId(null);
    setShowUnlocatedDrawer(false);
    resetZoom();
  }, [resetZoom]);
  const zoomAtPoint = useCallback((mx: number, my: number, factor: number, smooth = true) => {
    const prevZ = zoomRef.current, prevP = panRef.current;
    const nextZ = Math.min(8.0, Math.max(1.0, +(prevZ * factor).toFixed(3)));
    if (Math.abs(nextZ - prevZ) < 0.0005) return;
    const ratio = nextZ / prevZ;
    const c = clampViewportPan(mx - (mx - prevP.x) * ratio, my - (my - prevP.y) * ratio, nextZ, viewW, viewH);
    zoomRef.current = nextZ; panRef.current = { x: c.panX, y: c.panY };
    applyView(nextZ, c.panX, c.panY, smooth);
  }, [applyView, viewW, viewH]);
  const flyToSiteItem = useCallback((item: ResolvedSiteGeo) => {
    setSearchOpen(false);
    if (item.lon === null || item.lat === null) { setShowUnlocatedDrawer(true); setSelectedClusterId(null); return; }
    setShowUnlocatedDrawer(false);
    fitPoints([{ lon: item.lon, lat: item.lat }], 5.0, Math.max(zoomRef.current, 3.2));
    const match = clusterResult.clusters.find((c) => c.sites.some((s) => s.site.id === item.site.id));
    if (match) setSelectedClusterId(match.id);
    if (onSelectSite && item.site.id !== selectedSiteId) { onSelectSite(item.site.id); }
  }, [clusterResult.clusters, fitPoints, onSelectSite, selectedSiteId]);
  const flyToSiteGroup = useCallback((groupSites: ResolvedSiteGeo[]) => {
    if (groupSites.length === 1) { flyToSiteItem(groupSites[0]); return; }
    const pts = groupSites.filter((s) => s.lon !== null && s.lat !== null).map((s) => ({ lon: s.lon as number, lat: s.lat as number }));
    if (pts.length === 0) return;
    setShowUnlocatedDrawer(false);
    fitPoints(pts, 4.5, 3.2);
    const firstId = groupSites[0]?.site.id;
    const match = firstId ? clusterResult.clusters.find((c) => c.sites.some((s) => s.site.id === firstId)) : undefined;
    if (match) setSelectedClusterId(match.id);
  }, [clusterResult.clusters, fitPoints, flyToSiteItem]);
  const flyToProvince = useCallback((prov: { name: string; bounds: [[number, number], [number, number]] }) => {
    const [[x0, y0], [x1, y1]] = prov.bounds;
    if (![x0, y0, x1, y1].every(Number.isFinite)) return;
    const nextZ = Math.min(5.2, Math.max(1.8, Math.min((viewW * 0.56) / Math.max(18, x1 - x0), (viewH * 0.58) / Math.max(18, y1 - y0))));
    const c = clampViewportPan(viewW * 0.48 - ((x0 + x1) / 2) * nextZ, viewH * 0.5 - ((y0 + y1) / 2) * nextZ, nextZ, viewW, viewH);
    applyView(nextZ, c.panX, c.panY, true);
  }, [applyView, viewW, viewH]);
  const provinceSiteStats = useMemo(() => {
    const map = new Map<string, { siteCount: number; rackCount: number; preciseRackCount: number; impreciseCount: number }>();
    for (const s of visibleLocatedSites) {
      const region = (s.regionLabel || s.fullAddress || '').trim();
      if (!region) continue;
      const imprecise = isImpreciseCity(s.cityLabel);
      for (const prov of chinaProvinceItems) {
        if (!prov.name) continue;
        const short = prov.name.replace(/(省|市|自治区|特别行政区|回族|维吾尔|壮族)/g, '');
        if (region.includes(prov.name) || (short.length >= 2 && region.includes(short))) {
          const prev = map.get(prov.name) || { siteCount: 0, rackCount: 0, preciseRackCount: 0, impreciseCount: 0 };
          map.set(prov.name, {
            siteCount: prev.siteCount + 1,
            rackCount: prev.rackCount + s.rackCount,
            preciseRackCount: prev.preciseRackCount + (imprecise ? 0 : s.rackCount),
            impreciseCount: prev.impreciseCount + (imprecise ? 1 : 0),
          });
          break;
        }
      }
    }
    return map;
  }, [visibleLocatedSites, chinaProvinceItems]);
  const focusOnSites = useCallback(() => {
    if (mapScope === 'china' && needsWorld) {
      pendingFocus.current = true;
      setMapScope('world');
      return;
    }
    const pts = visibleLocatedSites.filter((s) => s.lon !== null && s.lat !== null).map((s) => ({ lon: s.lon as number, lat: s.lat as number }));
    if (pts.length === 0) applyView(1, 0, 0, true);
    else fitPoints(pts, 3.6, 2.4);
  }, [applyView, fitPoints, visibleLocatedSites, mapScope, needsWorld]);
  useEffect(() => {
    if (pendingFocus.current && mapScope === 'world') {
      pendingFocus.current = false;
      focusOnSites();
    }
  }, [mapScope, focusOnSites]);
  // Wait for the selected site's coordinates and the actual canvas size before focusing.
  useEffect(() => {
    const canvas = canvasContainerRef.current;
    if (canvas && canvas.clientWidth && (Math.abs(Math.max(320, canvas.clientWidth) - viewW) > 1 ||
        Math.abs(Math.max(240, canvas.clientHeight) - viewH) > 1)) return;
    if (!selectedSiteId) {
      if (!hasSites || prevExternalSiteIdRef.current === '') return;
      prevExternalSiteIdRef.current = '';
      setSelectedClusterId(null);
      setShowUnlocatedDrawer(false);
      setMapScope(needsWorld ? 'world' : 'china');
      resetZoom();
      return;
    }
    const item = partitioned.located.find((s) => s.site.id === selectedSiteId);
    if (!item && !partitioned.unlocated.some((s) => s.site.id === selectedSiteId)) return;
    const key = JSON.stringify([selectedSiteId, item?.lon, item?.lat]);
    if (prevExternalSiteIdRef.current === key) return;
    if (item && onlyAlerting && !item.alerting) { setOnlyAlerting(false); return; }
    if (item && needsWorld && mapScope === 'china') { setMapScope('world'); return; }
    prevExternalSiteIdRef.current = key;
    setSpiderfiedClusterId(null);
    setShowUnlocatedDrawer(!item);
    const showDetails = viewW >= 720 || activatedSite.current === selectedSiteId;
    activatedSite.current = null;
    setSelectedClusterId(showDetails ? clusterResult.clusters.find((c) => c.containsSelectedSite)?.id ?? null : null);
    if (item && item.lon !== null && item.lat !== null) {
      fitPoints([{ lon: item.lon, lat: item.lat }], 4, 2.4);
    }
  }, [selectedSiteId, hasSites, partitioned, clusterResult.clusters, fitPoints, mapScope, needsWorld, onlyAlerting, resetZoom, viewW, viewH]);
  useEffect(() => {
    if (!hasSites || !svgRef.current) return;
    const svg = svgRef.current;
    const onWheel = (e: WheelEvent) => {
      if (!e.deltaY || e.ctrlKey || (zoomRef.current <= 1 && e.deltaY > 0)) return;
      e.preventDefault();
      const rect = svg.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      zoomAtPoint(((e.clientX - rect.left) / rect.width) * viewW, ((e.clientY - rect.top) / rect.height) * viewH, Math.exp(-Math.sign(e.deltaY) * Math.min(0.18, Math.abs(e.deltaY) * (e.deltaMode ? 0.05 : 0.002))), false);
    };
    svg.addEventListener('wheel', onWheel, { passive: false });
    return () => svg.removeEventListener('wheel', onWheel);
  }, [viewW, viewH, hasSites, zoomAtPoint]);
  const selectedCluster = useMemo(() => clusterResult.clusters.find((c) => c.id === selectedClusterId) || null, [clusterResult.clusters, selectedClusterId]);
  const hoveredCluster = useMemo(() => clusterResult.clusters.find((c) => c.id === hoveredClusterId) || null, [clusterResult.clusters, hoveredClusterId]);
  const spiderfiedCluster = useMemo(() => {
    if (!spiderfiedClusterId) return null;
    const hit = clusterResult.clusters.find((c) => c.id === spiderfiedClusterId);
    return hit && hit.siteCount > 1 ? hit : null;
  }, [clusterResult.clusters, spiderfiedClusterId]);
  const spiderfyPoints = useMemo(() => spiderfiedCluster ? computeSpiderfyPositions(spiderfiedCluster.sites.length, spiderfiedCluster.sx, spiderfiedCluster.sy, 30) : [], [spiderfiedCluster]);
  const syncSiteSelectionToTree = useCallback((siteId: string) => {
    if (!onSelectSite || siteId === selectedSiteId) return;
    activatedSite.current = siteId;
    onSelectSite(siteId);
  }, [onSelectSite, selectedSiteId]);
  const handleClusterActivate = useCallback((node: MapClusterNode) => {
    setShowUnlocatedDrawer(false);
    if (node.isMultiCity && zoomRef.current < 2.5) {
      const pts = node.sites.filter((s) => s.lon !== null && s.lat !== null).map((s) => ({ lon: s.lon as number, lat: s.lat as number }));
      const fit = computeFitViewport({ points: pts, projection, width: viewW, height: viewH, mapScope, obstacles: viewportObstacles, maxZoom: 4.5, singlePointMaxZoom: 3.0 });
      const nextZ = Math.max(2.6, fit.zoom);
      const c = clampViewportPan(viewW * 0.45 - node.x * nextZ, viewH / 2 - node.y * nextZ, nextZ, viewW, viewH);
      applyView(nextZ, c.panX, c.panY, true);
      setSelectedClusterId(node.id);
      return;
    }
    setSelectedClusterId(node.id);
    if (node.siteCount > 1) { setSpiderfiedClusterId((p) => node.hasCoincidentCoords ? (p === node.id ? null : node.id) : null); return; }
    setSpiderfiedClusterId(null);
    if (node.sites[0]) syncSiteSelectionToTree(node.sites[0].site.id);
  }, [applyView, mapScope, projection, syncSiteSelectionToTree, viewH, viewW, viewportObstacles]);
  const handleEnterBuilding = (item: ResolvedSiteGeo) => {
    if (flyingTarget) return;
    setFlyingTarget({ siteName: item.site.site_name, regionLabel: item.regionLabel || item.cityLabel });
    if (item.lon !== null && item.lat !== null) {
      const pt = projection([item.lon, item.lat]);
      if (pt) {
        const diveZ = Math.min(8.0, Math.max(zoom2D * 1.8, 4.5));
        const c = clampViewportPan(viewW / 2 - pt[0] * diveZ, viewH / 2 - pt[1] * diveZ, diveZ, viewW, viewH);
        applyView(diveZ, c.panX, c.panY, true);
      }
    }
    flyTimerRef.current = window.setTimeout(() => {
      if (document.fullscreenElement === rootContainerRef.current) document.exitFullscreen().catch(() => {});
      setFlyingTarget(null);
      onEnterSiteBuilding(item.site.id);
    }, 420);
  };
  if (sites.length === 0) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-2 py-16 text-center">
        <MapIcon size={34} className="text-slate-400" />
        <div className="text-sm font-semibold" style={{ color: 'var(--heading-text)' }}>{L('暂无站点数据', 'No sites yet')}</div>
        <p className="text-xs" style={{ color: 'var(--muted-text)' }}>{L('请先在「站点管理」中添加站点及国家/省市地址。', 'Create sites with address metadata in Site Management.')}</p>
      </div>
    );
  }
  return (
    <div
      ref={rootContainerRef} tabIndex={0}
      onKeyDown={(e) => {
        if ((e.target as HTMLElement)?.tagName === 'INPUT') return;
        if (e.key === '+' || e.key === '=') { e.preventDefault(); zoomAtPoint(viewW / 2, viewH / 2, 1.35, true); }
        else if (e.key === '-' || e.key === '_') { e.preventDefault(); zoomAtPoint(viewW / 2, viewH / 2, 1 / 1.35, true); }
        else if (e.key === '0') { e.preventDefault(); resetZoom(); }
        else if (e.key === 'Escape') { setSelectedClusterId(null); setSpiderfiedClusterId(null); setShowUnlocatedDrawer(false); setSearchOpen(false); }
      }}
      className={`relative isolate flex h-full w-full flex-1 flex-col overflow-hidden outline-none ${embedded ? 'min-h-0' : 'min-h-[380px] rounded-xl border'}`}
      style={{ borderColor: embedded ? undefined : 'var(--card-border)', background: theme.canvasBg }}
    >
      <style>{`@keyframes nexoraNodePulse { 0% { r: 5; opacity: 0.8; } 100% { r: 20; opacity: 0; } }`}</style>

        {(() => {
          const isDark = mapTheme === 'dark';
          const glassStyle: React.CSSProperties = {
            background: isDark ? 'rgba(10, 22, 38, 0.78)' : 'rgba(255, 255, 255, 0.82)',
            borderColor: isDark ? 'rgba(82, 134, 175, 0.36)' : 'rgba(148, 163, 184, 0.42)',
            color: isDark ? '#E2E8F0' : '#1E293B',
          };
          const glassHover = isDark ? 'hover:bg-white/10' : 'hover:bg-slate-900/5';
          const mutedCol = isDark ? '#94A3B8' : '#64748B';
          return (
            <div className="relative z-30 flex shrink-0 flex-wrap items-start justify-between gap-2 border-b px-3 py-2" style={{ background: theme.footerBg, borderColor: theme.footerBorder }}>
              <div className="flex min-w-0 max-w-full flex-1 basis-80 flex-col items-start gap-1.5">
                <div className="pointer-events-auto flex flex-wrap items-center gap-1.5">
                  <div className="inline-flex overflow-hidden rounded-lg border shadow-sm backdrop-blur-md" style={glassStyle}>
                    {([['china', MapIcon, L('中国', 'China')], ['world', Globe, L('世界', 'World')]] as const).map(([scope, Icon, label]) => (
                      <button key={scope} type="button" onClick={() => resetScopeView(scope)} className={`inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-semibold transition-colors ${TOOLBAR_FOCUS_CLS} ${mapScope === scope ? 'bg-blue-600 text-white' : glassHover}`}><Icon size={12} />{label}</button>
                    ))}
                  </div>
                  {!hideSiteSearch && (
                    <div className="relative">
                      <div className="flex items-center gap-1.5 rounded-lg border px-2 py-1 shadow-sm backdrop-blur-md" style={glassStyle}>
                        <Search size={11} style={{ color: mutedCol }} />
                        <input
                          type="text" value={siteSearchQuery} onFocus={() => setSearchOpen(true)} onBlur={() => window.setTimeout(() => setSearchOpen(false), 160)}
                          onChange={(e) => { setSiteSearchQuery(e.target.value); setSearchOpen(true); }}
                          onKeyDown={(e) => { if (e.key === 'Enter' && searchMatches.length > 0) { e.preventDefault(); flyToSiteItem(searchMatches[0]); } else if (e.key === 'Escape') setSearchOpen(false); }}
                          placeholder={L('搜索站点 / 城市…', 'Search site / city…')} className="w-32 sm:w-40 bg-transparent text-[11px] outline-none placeholder:opacity-60"
                        />
                        {siteSearchQuery && <button type="button" onClick={() => { setSiteSearchQuery(''); setSearchOpen(false); }} className={`rounded p-0.5 ${glassHover}`}><X size={10} style={{ color: mutedCol }} /></button>}
                      </div>
                      {searchOpen && siteSearchQuery.trim() && (
                        <div className="absolute left-0 top-full mt-1 z-40 w-64 max-h-60 overflow-y-auto rounded-xl border p-1 shadow-xl backdrop-blur-md" style={{ background: theme.cardBg, borderColor: theme.cardBorder, color: theme.cardTitle }}>
                          {searchMatches.length === 0 ? <div className="px-2.5 py-2 text-[11px]" style={{ color: theme.cardSubtle }}>{L('未找到匹配站点', 'No matching sites')}</div>
                            : searchMatches.map((item) => (
                              <button key={item.site.id} type="button" onMouseDown={(e) => { e.preventDefault(); flyToSiteItem(item); }} className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-[11px] hover:bg-blue-500/15">
                                <div className="min-w-0">
                                  <div className="font-semibold truncate">{item.site.site_name}</div>
                                  <div className="text-[10px] truncate" style={{ color: theme.cardSubtle }}>{item.cityLabel || item.regionLabel || L('待补充坐标', 'No coord')} · {item.rackCount} {L('柜', 'racks')}</div>
                                </div>
                                <Crosshair size={12} className="shrink-0 text-blue-500" />
                              </button>
                            ))}
                        </div>
                      )}
                    </div>
                  )}
                  <button type="button" onClick={focusOnSites} className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium shadow-sm backdrop-blur-md transition-colors ${glassHover} ${TOOLBAR_FOCUS_CLS}`} style={glassStyle}><Compass size={11} />{L('聚焦站点', 'Focus Sites')}</button>
                  {alertingSiteCount > 0 && (
                    <button type="button" aria-pressed={onlyAlerting} onClick={() => { setOnlyAlerting((p) => !p); setSelectedClusterId(null); setSpiderfiedClusterId(null); resetZoom(); }} className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-semibold shadow-sm backdrop-blur-md transition-colors ${TOOLBAR_FOCUS_CLS} ${onlyAlerting ? 'border-rose-500 bg-rose-500/20 text-rose-600' : 'border-rose-400/60 bg-rose-500/10 text-rose-500 hover:bg-rose-500/20'}`}>
                      <span className="h-1.5 w-1.5 rounded-full bg-rose-500" />{L(`仅看告警 (${alertingSiteCount})`, `Alerting (${alertingSiteCount})`)}
                    </button>
                  )}
                  {allUnlocatedSites.length > 0 && (
                    <button type="button" onClick={() => { setShowUnlocatedDrawer((p) => !p); setSelectedClusterId(null); }} className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-semibold shadow-sm backdrop-blur-md transition-colors ${TOOLBAR_FOCUS_CLS} ${showUnlocatedDrawer ? 'border-amber-500 bg-amber-500/25 text-amber-600' : 'border-amber-400/60 bg-amber-500/15 text-amber-600 dark:text-amber-300 hover:bg-amber-500/25'}`}>
                      <AlertTriangle size={11} /><span>{L(`待补位置 (${allUnlocatedSites.length})`, `Unlocated (${allUnlocatedSites.length})`)}</span>
                    </button>
                  )}
                </div>
                {quickRegionChips.length > 1 && viewW >= 620 && (!atlas || quickRegionChips.length > 5) && (
                  <div className="pointer-events-auto flex max-w-full items-center gap-1 overflow-x-auto pb-0.5">
                    {quickRegionChips.map((chip) => {
                      const active = chip.sites.some((s) => s.site.id === selectedSiteId);
                      const dotColor = active ? '#FFFFFF' : getSiteAccent(chip.healthStatus, chip.isImprecise, theme);
                      return (
                        <button key={chip.key} type="button" onClick={() => flyToSiteGroup(chip.sites)} className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium shadow-sm backdrop-blur-md transition-colors ${TOOLBAR_FOCUS_CLS} ${active ? 'border-blue-500 bg-blue-600 text-white' : chip.isImprecise ? 'border-dashed' : glassHover}`} style={!active ? { ...glassStyle, borderColor: chip.isImprecise ? theme.impreciseAccent : glassStyle.borderColor } : undefined}>
                          <span className="h-1.5 w-1.5 rounded-full" style={{ background: dotColor }} />
                          <span>{chip.label}</span>
                          <span className="font-mono text-[9.5px] opacity-75">{chip.sites.length}{zh ? '站' : ''}·{chip.rackCount}{zh ? '柜' : 'R'}</span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
              <div className="flex max-w-full flex-wrap items-center gap-1.5">
                <button type="button" onClick={() => setMapTheme((p) => p === 'light' ? 'dark' : 'light')} title={mapTheme === 'light' ? L('点击切换至深色地图', 'Switch to Dark Map') : L('点击切换至浅色地图', 'Switch to Light Map')} className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium shadow-sm backdrop-blur-md transition-colors ${glassHover} ${TOOLBAR_FOCUS_CLS}`} style={glassStyle}>
                  {mapTheme === 'light' ? <Sun size={11} /> : <Moon size={11} />}<span>{mapTheme === 'light' ? L('浅色', 'Light') : L('深色', 'Dark')}</span>
                </button>
                <div className="inline-flex items-center overflow-hidden rounded-lg border shadow-sm backdrop-blur-md" style={glassStyle}>
                  <button type="button" title={L('放大 (+)', 'Zoom in (+)')} onClick={() => zoomAtPoint(viewW / 2, viewH / 2, 1.35, true)} className={`px-1.5 py-1 ${glassHover} ${TOOLBAR_FOCUS_CLS}`}><Plus size={12} /></button>
                  <span className="border-x px-1.5 py-0.5 text-[10px] font-mono tabular-nums select-none" style={{ borderColor: glassStyle.borderColor, color: mutedCol }}>{Math.round(zoom2D * 100)}%</span>
                  <button type="button" title={L('缩小 (-)', 'Zoom out (-)')} onClick={() => zoomAtPoint(viewW / 2, viewH / 2, 1 / 1.35, true)} className={`px-1.5 py-1 ${glassHover} ${TOOLBAR_FOCUS_CLS}`}><Minus size={12} /></button>
                  <button type="button" title={L('复位视角 (0)', 'Reset view (0)')} onClick={resetZoom} className={`border-l px-1.5 py-1 ${glassHover} ${TOOLBAR_FOCUS_CLS}`} style={{ borderColor: glassStyle.borderColor }}><RotateCcw size={11} /></button>
                </div>
                <button type="button" title={isFullscreen ? L('退出全屏 (ESC)', 'Exit Fullscreen') : L('全屏查看', 'Fullscreen')} onClick={toggleFullscreen} className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium shadow-sm backdrop-blur-md transition-colors ${glassHover} ${TOOLBAR_FOCUS_CLS}`} style={glassStyle}>
                  {isFullscreen ? <Minimize2 size={11} /> : <Maximize2 size={11} />}<span>{isFullscreen ? L('退出', 'Exit') : L('全屏', 'Full')}</span>
                </button>
              </div>
            </div>
          );
        })()}
      <div ref={canvasContainerRef} className="relative flex-1 min-h-0 overflow-hidden" style={{ background: theme.canvasBg }}>
        <svg
          ref={svgRef} viewBox={`0 0 ${viewW} ${viewH}`} className="h-full w-full select-none touch-pinch-zoom cursor-grab active:cursor-grabbing"
          onClickCapture={(e) => {
            if (justDraggedRef.current && e.detail) {
              justDraggedRef.current = false;
              e.stopPropagation();
            }
          }}
          onPointerDown={(e) => {
            if (e.button !== 0 || !e.isPrimary) return;
            const rect = svgRef.current?.getBoundingClientRect();
            setSmoothTransform(false); justDraggedRef.current = false;
            dragRef.current = { startX: e.clientX, startY: e.clientY, origX: pan2D.x, origY: pan2D.y, scaleX: rect && rect.width > 0 ? viewW / rect.width : 1, scaleY: rect && rect.height > 0 ? viewH / rect.height : 1, moved: false };
          }}
          onPointerMove={(e) => {
            if (!e.isPrimary) return;
            if (cursorCoordsElRef.current && typeof projection.invert === 'function') {
              const rect = svgRef.current?.getBoundingClientRect();
              if (rect && rect.width > 0 && rect.height > 0) {
                const inv = projection.invert([((((e.clientX - rect.left) / rect.width) * viewW) - panRef.current.x) / zoomRef.current, ((((e.clientY - rect.top) / rect.height) * viewH) - panRef.current.y) / zoomRef.current]);
                if (inv && Number.isFinite(inv[0]) && Number.isFinite(inv[1]) && Math.abs(inv[0]) <= 180 && Math.abs(inv[1]) <= 90) {
                  cursorCoordsElRef.current.textContent = `${Math.abs(inv[0]).toFixed(2)}°${inv[0] >= 0 ? 'E' : 'W'}, ${Math.abs(inv[1]).toFixed(2)}°${inv[1] >= 0 ? 'N' : 'S'}`;
                  cursorCoordsElRef.current.style.opacity = '1';
                }
              }
            }
            if (!dragRef.current) return;
            const dx = e.clientX - dragRef.current.startX, dy = e.clientY - dragRef.current.startY;
            if (!dragRef.current.moved) {
              if (Math.hypot(dx, dy) <= 4) return;
              dragRef.current.moved = true;
              justDraggedRef.current = true;
              e.currentTarget.setPointerCapture(e.pointerId);
            }
            const c = clampViewportPan(dragRef.current.origX + dx * dragRef.current.scaleX, dragRef.current.origY + dy * dragRef.current.scaleY, zoomRef.current, viewW, viewH);
            pendingPanRef.current = { x: c.panX, y: c.panY };
            if (panRafRef.current === null) {
              panRafRef.current = window.requestAnimationFrame(() => { panRafRef.current = null; if (pendingPanRef.current) { setPan2D(pendingPanRef.current); pendingPanRef.current = null; } });
            }
          }}
          onPointerUp={() => { dragRef.current = null; }}
          onPointerCancel={() => { dragRef.current = null; }}
          onPointerLeave={() => { dragRef.current = null; setHoveredProvinceName(null); if (cursorCoordsElRef.current) cursorCoordsElRef.current.style.opacity = '0'; }}
          onDoubleClick={(e) => {
            const rect = svgRef.current?.getBoundingClientRect();
            if (rect && rect.width > 0 && rect.height > 0) zoomAtPoint(((e.clientX - rect.left) / rect.width) * viewW, ((e.clientY - rect.top) / rect.height) * viewH, 1.6, true);
          }}
          onClick={() => { if (justDraggedRef.current) { justDraggedRef.current = false; return; } setSelectedClusterId(null); setSpiderfiedClusterId(null); }}
        >
          <defs>
            <radialGradient id="nexoraMapBgGrad" cx="54%" cy="48%" r="64%">
              <stop offset="0%" stopColor={theme.bgGradStart} /><stop offset="68%" stopColor={theme.bgGradMid} /><stop offset="100%" stopColor={theme.bgGradEnd} />
            </radialGradient>
            <linearGradient id="nexoraLandTint" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2={viewW * 0.28} y2={viewH}>
              <stop stopColor={mapTheme === 'dark' ? '#225B81' : '#E7F4FE'} />
              <stop offset="0.55" stopColor={theme.chinaEmptyFill} />
              <stop offset="1" stopColor={mapTheme === 'dark' ? '#103154' : '#9EC8EF'} />
            </linearGradient>
            <filter id="nexoraPillShadow" x="-15%" y="-25%" width="130%" height="165%">
              <feDropShadow dx="0" dy="1.5" stdDeviation="1.8" floodColor={mapTheme === 'dark' ? '#020617' : '#0F172A'} floodOpacity={mapTheme === 'dark' ? 0.45 : 0.12} />
            </filter>
          </defs>
          <rect width={viewW} height={viewH} fill="url(#nexoraMapBgGrad)" />
          <g transform={`translate(${pan2D.x}, ${pan2D.y}) scale(${zoom2D})`} style={smoothTransform || flyingTarget ? { transition: 'transform 380ms cubic-bezier(0.22, 1, 0.36, 1)' } : undefined}>
            {spherePath && <path d={spherePath} fill={theme.sphereFill} stroke={theme.sphereStroke} strokeOpacity={0.75} strokeWidth={0.9 / zoom2D} />}
            <path d={graticulePath} fill="none" stroke={theme.graticuleStroke} strokeWidth={0.35 / zoom2D} strokeOpacity={mapTheme === 'dark' ? (mapScope === 'world' ? 0.16 : 0.10) : (mapScope === 'world' ? 0.24 : 0.16)} />
            {mapScope === 'world' ? (
              <>
                <path d={worldNonChinaPath} fill={theme.foreignFillWorld} stroke={theme.foreignStrokeWorld} strokeOpacity={0.85} strokeWidth={0.6 / zoom2D} strokeLinejoin="round" />
                <path d={bordersPath} fill="none" stroke={theme.worldBorderStroke} strokeOpacity={0.75} strokeWidth={0.45 / zoom2D} strokeLinejoin="round" />
              </>
            ) : (
              neighborLandPath && (
                <path d={neighborLandPath} fill={theme.neighborFill} fillOpacity={0.82} stroke={theme.neighborStroke} strokeOpacity={0.52} strokeWidth={0.55 / zoom2D} strokeLinejoin="round" />
              )
            )}
            <g aria-hidden="true" className="pointer-events-none">
              {atlas && (
                <g transform={`translate(0 ${3 / zoom2D})`} opacity={0.48}>
                  {chinaProvinceItems.map((prov) => (
                    <path key={prov.id} d={prov.d} fill={theme.nationalBorder} stroke={theme.nationalBorder} strokeWidth={1.4 / zoom2D} strokeLinejoin="round" />
                  ))}
                </g>
              )}
              {mapTheme === 'dark' && chinaProvinceItems.map((prov) => (
                <path key={`glow-${prov.id}`} d={prov.d} fill="none" stroke="#38BDF8" strokeWidth={5.2 / zoom2D} strokeLinejoin="round" strokeLinecap="round" strokeOpacity={0.12} />
              ))}
              {chinaProvinceItems.map((prov) => (
                <path key={`outline-${prov.id}`} d={prov.d} fill="none" stroke={theme.nationalBorder} strokeWidth={2.4 / zoom2D} strokeLinejoin="round" strokeLinecap="round" strokeOpacity={mapTheme === 'dark' ? 0.94 : 0.78} />
              ))}
            </g>
            <g>
              {chinaProvinceItems.map((prov) => {
                const hover = hoveredProvinceName === prov.name;
                const provStats = provinceSiteStats.get(prov.name);
                const hasProvSites = Boolean(provStats?.siteCount);
                const preciseRacks = provStats?.preciseRackCount ?? 0;
                const baseFill = !hasProvSites
                  ? (atlas ? 'url(#nexoraLandTint)' : theme.chinaEmptyFill)
                  : preciseRacks >= 3
                    ? theme.chinaSiteHighFill
                    : preciseRacks > 0
                      ? theme.chinaSiteLowFill
                      : theme.chinaSiteZeroFill;
                const hoverFill = hasProvSites ? theme.chinaSiteHoverFill : theme.emptyHoverFill;
                const borderColor = hover
                  ? theme.selectedRing
                  : hasProvSites && !atlas
                    ? (mapTheme === 'dark' ? '#60A5FA' : preciseRacks >= 3 ? '#2563EB' : '#60A5FA')
                    : theme.provinceBorder;
                return (
                  <path
                    key={prov.id} d={prov.d} fill={hover ? hoverFill : baseFill}
                    stroke={borderColor}
                    strokeOpacity={hover ? 0.95 : hasProvSites ? 0.9 : 0.95}
                    strokeWidth={(hover ? 1.3 : atlas ? 1.05 : hasProvSites ? 0.95 : 0.65) / zoom2D} strokeLinejoin="round" className="cursor-pointer transition-colors duration-150"
                    onMouseEnter={() => setHoveredProvinceName(prov.name)}
                    onMouseLeave={() => setHoveredProvinceName((p) => p === prov.name ? null : p)}
                    onClick={(e) => { if (justDraggedRef.current) return; e.stopPropagation(); flyToProvince(prov); }}
                  />
                );
              })}
            </g>
            <path d={chinaNineDashPath} fill={theme.nineDashStroke} stroke={theme.nineDashStroke} strokeOpacity={0.85} strokeWidth={1.3 / zoom2D} strokeLinejoin="round" />
          </g>
          <g className="pointer-events-none">
            {placedGeoLabels.map(({ placed, meta }) => {
              const isCountry = meta.tier === 'country';
              const hasSiteProv = !isCountry && Boolean(provinceSiteStats.get(meta.zh)?.siteCount || Array.from(provinceSiteStats.keys()).some((k) => k.startsWith(meta.zh)));
              return <text key={placed.id} x={placed.x} y={placed.y + 3.5} textAnchor="middle" fontSize={isCountry ? 11 : atlas && viewW > 680 ? 12 : 10.5} fontWeight={isCountry || hasSiteProv ? 700 : 500} fill={isCountry ? theme.geoTextCountry : theme.geoTextProvince} fillOpacity={atlas ? 0.92 : hasSiteProv ? 0.96 : mapTheme === 'dark' ? 0.62 : 0.7} stroke={theme.geoTextHalo} strokeWidth={atlas ? 1.3 : 2.4} paintOrder="stroke">{placed.text}</text>;
            })}
          </g>
          <g className="pointer-events-none">
            {placedSiteLabels.map(({ placed }) => placed.leaderLine && placed.leaderFrom && placed.leaderTo ? (
              <line key={`leader-${placed.id}`} x1={placed.leaderFrom.x} y1={placed.leaderFrom.y} x2={placed.leaderTo.x} y2={placed.leaderTo.y} stroke={theme.leaderLine} strokeWidth={1} strokeOpacity={0.6} strokeDasharray="2 2" />
            ) : null)}
          </g>
          {spiderfiedCluster && spiderfyPoints.length > 0 && (
            <g>
              {spiderfyPoints.map((sp) => {
                const siteItem = spiderfiedCluster.sites[sp.index];
                if (!siteItem) return null;
                const activate = (e: React.SyntheticEvent) => { e.stopPropagation(); syncSiteSelectionToTree(siteItem.site.id); setSelectedClusterId(spiderfiedCluster.id); };
                return (
                  <g key={`spider-${siteItem.site.id}`}>
                    <line x1={spiderfiedCluster.sx} y1={spiderfiedCluster.sy} x2={sp.x} y2={sp.y} stroke={theme.leaderLine} strokeWidth={1.2} strokeOpacity={0.75} />
                    <g transform={`translate(${sp.x}, ${sp.y})`} className="cursor-pointer outline-none" tabIndex={0} role="button" aria-label={siteItem.site.site_name} onClick={activate} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); activate(e); } }}>
                      {selectedSiteId === siteItem.site.id && <circle r={8.5} fill="none" stroke={theme.selectedRing} strokeWidth={2} />}
                      <circle r={5.2} fill={getSiteAccent(siteItem.healthStatus, isImpreciseCity(siteItem.cityLabel), theme)} stroke="#FFFFFF" strokeWidth={1.4} />
                    </g>
                  </g>
                );
              })}
            </g>
          )}
          <g>
            {clusterResult.clusters.map((node, idx) => {
              if (node.sx < -24 || node.sx > viewW + 24 || node.sy < -24 || node.sy > viewH + 24) return null;
              const isSelected = node.containsSelectedSite || selectedClusterId === node.id;
              const isHovered = hoveredClusterId === node.id;
              const isImprecise = isImpreciseCity(node.label);
              const healthColor = getSiteAccent(node.healthStatus, isImprecise, theme);
              const coreR = Math.min(8.2, (node.siteCount > 1 ? 5.8 : 4.8) + Math.sqrt(Math.max(0, node.rackCount)) * 0.45);
              return (
                <g
                  key={node.id} transform={`translate(${node.sx}, ${node.sy})`} className="cursor-pointer outline-none" tabIndex={0} role="button"
                  aria-label={`${node.shortLabel} (${healthStatusLabel(node.healthStatus, zh)})`}
                  onMouseEnter={() => setHoveredClusterId(node.id)} onMouseLeave={() => setHoveredClusterId((p) => p === node.id ? null : p)}
                  onFocus={() => setHoveredClusterId(node.id)} onBlur={() => setHoveredClusterId((p) => p === node.id ? null : p)}
                  onClick={(e) => { e.stopPropagation(); handleClusterActivate(node); }}
                  onDoubleClick={(e) => { e.stopPropagation(); if (node.siteCount === 1 && node.sites[0]) onEnterSiteOverview(node.sites[0].site.id); else handleClusterActivate(node); }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); handleClusterActivate(node); }
                    else if (e.key === 'Escape') { setSelectedClusterId(null); setHoveredClusterId(null); setSpiderfiedClusterId(null); }
                  }}
                >
                  <circle r={Math.max(12, coreR + 5)} fill="transparent" />
                  {(node.alerting || isSelected) && <circle className="pointer-events-none" r={5} fill="none" stroke={node.alerting ? healthColor : theme.selectedRing} strokeWidth={1.6} style={{ animation: `nexoraNodePulse ${node.alerting ? '1.3s' : '2.0s'} ease-out ${(idx % 6) * 0.25}s infinite` }} />}
                  {(isSelected || isHovered) && <circle className="pointer-events-none" r={coreR + 5.5} fill={theme.selectedRing} fillOpacity={isSelected ? 0.18 : 0.1} stroke={theme.selectedRing} strokeWidth={isSelected ? 2.2 : 1.4} />}
                  {atlas && <circle className="pointer-events-none" r={coreR + 5} fill={healthColor} fillOpacity={0.15} stroke={healthColor} strokeOpacity={0.42} />}
                  <circle className="pointer-events-none" r={coreR + 2.6} fill={healthColor} fillOpacity={isImprecise ? 0.16 : 0.22} stroke={isImprecise ? theme.impreciseAccent : 'none'} strokeDasharray={isImprecise ? '2.5 2' : undefined} strokeWidth={isImprecise ? 1.1 : 0} />
                  <circle r={coreR} fill={healthColor} stroke={mapTheme === 'dark' ? '#080F1C' : '#FFFFFF'} strokeWidth={1.6} />
                  {node.siteCount > 1 && <text y={2.8} textAnchor="middle" fontSize={7.5} fontWeight={700} fill="#FFFFFF" className="pointer-events-none">{node.siteCount > 99 ? '99+' : node.siteCount}</text>}
                </g>
              );
            })}
          </g>
          <g>
            {placedSiteLabels.map(({ placed, cluster }) => {
              const isSelected = cluster.containsSelectedSite || selectedClusterId === cluster.id;
              const isHovered = hoveredClusterId === cluster.id;
              const isImprecise = isImpreciseCity(cluster.label);
              const dotColor = getSiteAccent(cluster.healthStatus, isImprecise, theme);
              const w = placed.box.x2 - placed.box.x1, h = placed.box.y2 - placed.box.y1;
              return (
                <g
                  key={placed.id} transform={`translate(${placed.box.x1}, ${placed.box.y1})`} className="cursor-pointer" filter="url(#nexoraPillShadow)"
                  onMouseEnter={() => setHoveredClusterId(cluster.id)} onMouseLeave={() => setHoveredClusterId((p) => p === cluster.id ? null : p)}
                  onClick={(e) => { e.stopPropagation(); handleClusterActivate(cluster); }}
                  onDoubleClick={(e) => { e.stopPropagation(); if (cluster.siteCount === 1 && cluster.sites[0]) onEnterSiteOverview(cluster.sites[0].site.id); else handleClusterActivate(cluster); }}
                >
                  <rect width={w} height={h} rx={atlas ? 7 : h / 2} fill={isSelected ? theme.pillSelectedBg : theme.pillBg} stroke={isSelected ? theme.pillSelectedBorder : isHovered ? theme.selectedRing : isImprecise ? theme.impreciseAccent : theme.pillBorder} strokeDasharray={isImprecise && !isSelected && !isHovered ? '3 2' : undefined} strokeWidth={isSelected || isHovered ? 1.5 : 1} />
                  {!atlas && <circle cx={9} cy={h / 2} r={3.1} fill={dotColor} />}
                  <text x={atlas ? w / 2 : 16} y={h / 2 + 4} textAnchor={atlas ? 'middle' : 'start'} fontSize={atlas ? 12 : 10.5} fontWeight={600} fill={isSelected ? theme.pillSelectedText : theme.pillText}>{placed.text}</text>
                </g>
              );
            })}
          </g>
        </svg>
        {hoveredCluster && !flyingTarget && (() => {
          const isImp = isImpreciseCity(hoveredCluster.label);
          const dotColor = getSiteAccent(hoveredCluster.healthStatus, isImp, theme);
          const badgeColor = getHealthAccent(hoveredCluster.healthStatus, theme);
          return (
            <div className="pointer-events-none absolute left-3 top-[76px] z-25 w-68 max-w-[calc(100%-24px)] rounded-xl border p-3 shadow-lg backdrop-blur-md" style={{ background: theme.cardBg, borderColor: theme.cardBorder, color: theme.cardTitle }}>
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5 text-xs font-bold truncate"><span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: dotColor }} /><span className="truncate">{isImp && hoveredCluster.siteCount === 1 && hoveredCluster.sites[0] ? hoveredCluster.sites[0].site.site_name : hoveredCluster.label}</span></div>
                  <div className="mt-0.5 flex items-center gap-1.5 text-[10px] truncate" style={{ color: theme.cardSubtle }}>
                    <span className="truncate">{hoveredCluster.siteCount === 1 ? (isImp ? L('城市字段缺失 · 暂按坐标显示', 'City missing · plotted by coord') : hoveredCluster.sites[0].site.site_name) : L(`包含 ${hoveredCluster.siteCount} 个站点 · 点击查看列表`, `${hoveredCluster.siteCount} sites · Click to pick`)}</span>
                  </div>
                </div>
                <span className="shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-semibold" style={{ background: `${badgeColor}22`, color: badgeColor }}>{healthStatusLabel(hoveredCluster.healthStatus, zh)}</span>
              </div>
              <SiteMetricsGrid rackCount={hoveredCluster.rackCount} deviceCount={hoveredCluster.deviceCount} usedU={hoveredCluster.usedU} totalU={hoveredCluster.totalU} uUtilizationPct={hoveredCluster.uUtilizationPct} ratedPowerW={hoveredCluster.ratedPowerW} measuredPowerW={hoveredCluster.measuredPowerW} zh={zh} subtleColor={theme.cardSubtle} />
            </div>
          );
        })()}
        {atlas && viewW >= 840 && viewH >= 420 && zoom2D === 1 && (
          <div className="pointer-events-none absolute left-6 top-5" style={{ color: theme.cardTitle }}>
            <div className="flex items-center gap-2 text-base font-semibold tracking-wide">
              <span className="h-4 w-1 rounded-full" style={{ background: theme.unknownAccent }} />
              {L('站点分布', 'Site distribution')}
            </div>
            <div className="mt-1.5 text-xs tabular-nums" style={{ color: theme.geoTextProvince }}>
              {onlyAlerting ? L('告警站点', 'Alerting') : L('全部已定位', 'All located')} · {visibleLocatedSites.length} {L('站', 'sites')} · {visibleLocatedSites.reduce((sum, item) => sum + item.rackCount, 0)} {L('机柜', 'racks')}
            </div>
          </div>
        )}
        {mapScope === 'china' && (
          <div className="pointer-events-none absolute bottom-3 right-3 z-20 overflow-hidden rounded-lg border shadow-md backdrop-blur-sm" style={{ borderColor: theme.insetBorder, background: theme.insetBg }}>
            <svg width={southSeaInset.w} height={southSeaInset.h} viewBox={`0 0 ${southSeaInset.w} ${southSeaInset.h}`}>
              <rect width={southSeaInset.w} height={southSeaInset.h} fill={theme.insetBg} />
              <path d={southSeaInset.provincesPath} fill={theme.insetLand} stroke={theme.provinceBorder} strokeWidth={0.75} />
              <path d={southSeaInset.nineDashPath} fill={theme.nineDashStroke} stroke={theme.nineDashStroke} strokeWidth={1.25} />
              <text x={southSeaInset.w - 6} y={southSeaInset.h - 7} textAnchor="end" fontSize={9} fontWeight={600} fill={theme.insetText}>{L('南海诸岛', 'South China Sea')}</text>
            </svg>
          </div>
        )}
        <div className="pointer-events-none absolute bottom-2.5 left-3 z-20 max-w-[calc(100%-126px)] flex flex-col items-start gap-1.5">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border px-2.5 py-1.5 text-[11px] shadow-sm backdrop-blur-sm" style={{ background: theme.footerBg, borderColor: theme.footerBorder, color: theme.footerText }}>
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full" style={{ background: theme.unknownAccent }} />{L('未知', 'Unknown')}</span>
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full" style={{ background: theme.health.normal }} />{L('正常', 'Normal')}</span>
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full" style={{ background: theme.health.warning }} />{L('告警', 'Warning')}</span>
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full" style={{ background: theme.health.critical }} />{L('严重', 'Critical')}</span>
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full border border-dashed" style={{ borderColor: theme.impreciseAccent, background: `${theme.impreciseAccent}33` }} />{L('待补', 'No city')}</span>
            {mapScope === 'china' && viewW > 700 && (
              <>
                <span className="opacity-40">|</span>
                <span className="inline-flex items-center gap-1"><span className="h-2 w-2.5 rounded-[2px] border" style={{ background: theme.chinaEmptyFill, borderColor: theme.provinceBorder }} />{L('无站点', 'None')}</span>
                <span className="inline-flex items-center gap-1"><span className="h-2 w-2.5 rounded-[2px] border" style={{ background: theme.chinaSiteZeroFill, borderColor: theme.nationalBorder }} />{L('0柜', '0R')}</span>
                <span className="inline-flex items-center gap-1"><span className="h-2 w-2.5 rounded-[2px] border" style={{ background: theme.chinaSiteLowFill, borderColor: theme.nationalBorder }} />{L('1-2柜', '1-2R')}</span>
                <span className="inline-flex items-center gap-1"><span className="h-2 w-2.5 rounded-[2px] border" style={{ background: theme.chinaSiteHighFill, borderColor: theme.nationalBorder }} />{L('≥3柜', '≥3R')}</span>
              </>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <div className="whitespace-nowrap rounded-md border px-2 py-1 text-[9.5px] leading-tight shadow-sm backdrop-blur-sm" style={{ background: theme.footerBg, borderColor: theme.footerBorder, color: theme.footerText }}>
              {`DataV.GeoAtlas · ${CHINA_SOURCE_META?.reviewNumber || 'GS(2024)0650'}${zh ? '号' : ''}`}
            </div>
            {viewW > 600 && hoveredProvinceName && mapScope === 'china' && (() => {
              const st = provinceSiteStats.get(hoveredProvinceName);
              return (
                <div className="rounded-md border px-2 py-1 text-[10px] font-semibold shadow-sm backdrop-blur-sm" style={{ background: theme.footerBg, borderColor: theme.selectedRing, color: theme.cardTitle }}>
                  {hoveredProvinceName}{!st || st.siteCount === 0
                    ? L(' · 暂无站点（单击聚焦）', ' · No sites (click to zoom)')
                    : st.impreciseCount > 0
                      ? L(` · ${st.siteCount} 站 / ${st.rackCount} 柜（含 ${st.impreciseCount} 站待补城市）`, ` · ${st.siteCount} sites / ${st.rackCount} racks (${st.impreciseCount} missing city)`)
                      : L(` · ${st.siteCount} 站 / ${st.rackCount} 柜（单击聚焦）`, ` · ${st.siteCount} sites / ${st.rackCount} racks`)}
                </div>
              );
            })()}
            <div ref={cursorCoordsElRef} className="hidden sm:block rounded-md border px-2 py-1 font-mono text-[10px] tabular-nums shadow-sm backdrop-blur-sm transition-opacity duration-150" style={{ opacity: 0, background: theme.footerBg, borderColor: theme.footerBorder, color: theme.footerText }} />
          </div>
        </div>
        {flyingTarget && (
          <div className="pointer-events-none absolute inset-0 z-40 flex items-center justify-center bg-slate-900/20 backdrop-blur-[2px]">
            <div className="flex items-center gap-2.5 rounded-full border px-4 py-2 shadow-xl" style={{ background: theme.cardBg, borderColor: theme.selectedRing, color: theme.cardTitle }}>
              <span className="h-2.5 w-2.5 animate-ping rounded-full bg-blue-600" />
              <span className="text-xs font-bold">{L(`正在进入 ${flyingTarget.siteName}`, `Entering ${flyingTarget.siteName}`)}</span>
              <span className="text-[11px] text-blue-500">{flyingTarget.regionLabel}</span>
            </div>
          </div>
        )}
        {selectedCluster && !showUnlocatedDrawer && !flyingTarget && (
          <div className="absolute right-2 top-2 z-30 w-76 max-w-[calc(100%-16px)] max-h-[calc(100%-16px)] flex flex-col overflow-hidden rounded-xl border shadow-xl backdrop-blur-md" style={{ background: theme.cardBg, borderColor: theme.cardBorder, color: theme.cardTitle }}>
            <div className="flex items-center justify-between border-b px-3 py-2.5" style={{ borderColor: theme.cardHeaderBorder }}>
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 text-xs font-bold">
                  <MapPin size={13} className="text-blue-500 shrink-0" /><span className="truncate">{selectedCluster.label}</span>
                  <span className="rounded-full bg-blue-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-blue-500">{selectedCluster.siteCount}{L(' 站点', ' sites')}</span>
                </div>
                <div className="mt-0.5 text-[10px] truncate" style={{ color: theme.cardSubtle }}>
                  {L(`${selectedCluster.rackCount} 机柜 · ${selectedCluster.deviceCount} 设备 · 实测 ${formatPower(selectedCluster.measuredPowerW, zh)}`, `${selectedCluster.rackCount} racks · ${selectedCluster.deviceCount} devices · ${formatPower(selectedCluster.measuredPowerW, zh)}`)}
                </div>
              </div>
              <button type="button" aria-label={L('关闭', 'Close')} onClick={() => { setSelectedClusterId(null); setSpiderfiedClusterId(null); }} className="rounded p-1 hover:bg-slate-500/15" style={{ color: theme.cardSubtle }}><X size={13} /></button>
            </div>
            <div className="flex-1 overflow-y-auto p-2 space-y-2">
              {selectedCluster.sites.map((item) => {
                const isTreeSel = selectedSiteId === item.site.id;
                const itemImprecise = isImpreciseCity(item.cityLabel);
                const dotColor = getSiteAccent(item.healthStatus, itemImprecise, theme);
                const badgeColor = getHealthAccent(item.healthStatus, theme);
                return (
                  <div key={item.site.id} onClick={() => syncSiteSelectionToTree(item.site.id)} className="cursor-pointer rounded-lg border p-2.5 transition-colors" style={{ background: isTreeSel ? theme.itemSelectedBg : theme.itemBg, borderColor: isTreeSel ? theme.itemSelectedBorder : theme.itemBorder }}>
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 min-w-0"><span className="h-2 w-2 rounded-full shrink-0" style={{ background: dotColor }} /><span className="truncate text-xs font-bold">{item.site.site_name}</span>{itemImprecise && <span className="shrink-0 rounded bg-amber-500/15 px-1 py-0.5 text-[9px] font-semibold text-amber-700 dark:text-amber-300">{L('待补城市', 'No city')}</span>}</div>
                      <span className="shrink-0 rounded-full px-1.5 py-0.5 text-[9.5px] font-semibold" style={{ background: `${badgeColor}22`, color: badgeColor }}>{healthStatusLabel(item.healthStatus, zh)}</span>
                    </div>
                    {item.precision !== 'exact' && item.precision !== 'unmatched' && (
                      <div className="mt-1 text-[11px]" style={{ color: theme.cardSubtle }}>
                        {L('估算位置', 'Approximate location')} · {zh ? ({ city: '城市', province: '省区', country: '国家', timezone: '时区' })[item.precision] : item.precision}
                      </div>
                    )}
                    {item.fullAddress && <div className="mt-1 text-[10px] truncate" style={{ color: theme.cardSubtle }} title={item.fullAddress}>{item.fullAddress}</div>}
                    <SiteMetricsGrid rackCount={item.rackCount} deviceCount={item.deviceCount} usedU={item.usedU} totalU={item.totalU} uUtilizationPct={item.uUtilizationPct} ratedPowerW={item.ratedPowerW} measuredPowerW={item.measuredPowerW} zh={zh} subtleColor={theme.cardSubtle} compact />
                    <div className="mt-2.5 flex items-center gap-1.5">
                      <button type="button" onClick={(e) => { e.stopPropagation(); handleEnterBuilding(item); }} className="inline-flex flex-1 items-center justify-center gap-1 rounded-md bg-blue-600 px-2 py-1 text-[10px] font-semibold text-white hover:bg-blue-700 transition-colors"><Layers size={11} />{L('进入楼栋 3D/2D', 'Enter Building')}</button>
                      <button type="button" onClick={(e) => { e.stopPropagation(); onEnterSiteOverview(item.site.id); }} className="inline-flex items-center justify-center gap-1 rounded-md border px-2 py-1 text-[10px] font-medium hover:border-blue-400 hover:text-blue-500 transition-colors" style={{ borderColor: theme.itemBorder, color: theme.cardTitle }}><Building2 size={11} />{L('进入机房', 'Rooms')}</button>
                      <button type="button" title={L('在地图居中放大该站点', 'Center & zoom to site')} onClick={(e) => { e.stopPropagation(); flyToSiteItem(item); }} className="inline-flex items-center justify-center rounded-md border p-1 hover:border-blue-400 hover:text-blue-500 transition-colors" style={{ borderColor: theme.itemBorder, color: theme.cardTitle }}><Crosshair size={11} /></button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
        {showUnlocatedDrawer && allUnlocatedSites.length > 0 && !flyingTarget && (
          <div className="absolute right-2 top-2 z-30 w-76 max-w-[calc(100%-16px)] max-h-[calc(100%-16px)] flex flex-col overflow-hidden rounded-xl border shadow-xl backdrop-blur-md" style={{ background: theme.cardBg, borderColor: theme.cardBorder, color: theme.cardTitle }}>
            <div className="flex items-center justify-between border-b px-3 py-2.5" style={{ borderColor: theme.cardHeaderBorder }}>
              <div className="flex items-center gap-1.5 text-xs font-bold"><AlertTriangle size={13} className="text-amber-500 shrink-0" /><span>{L(`待补充位置 (${allUnlocatedSites.length})`, `Unlocated Sites (${allUnlocatedSites.length})`)}</span></div>
              <button type="button" aria-label={L('关闭', 'Close')} onClick={() => setShowUnlocatedDrawer(false)} className="rounded p-1 hover:bg-slate-500/15" style={{ color: theme.cardSubtle }}><X size={13} /></button>
            </div>
            <div className="px-3 py-1.5 text-[10px] border-b" style={{ borderColor: theme.cardHeaderBorder, color: theme.cardSubtle }}>{L('以下站点缺少有效经纬度或地址，未在地图上虚构定位，请在站点管理中补充坐标。', 'These sites lack valid coordinates and are intentionally excluded from map pins.')}</div>
            <div className="flex-1 overflow-y-auto p-2 space-y-2">
              {allUnlocatedSites.map((item) => {
                const isTreeSel = selectedSiteId === item.site.id;
                return (
                  <div key={item.site.id} onClick={() => syncSiteSelectionToTree(item.site.id)} className="cursor-pointer rounded-lg border p-2.5 transition-colors" style={{ background: isTreeSel ? theme.itemSelectedBg : theme.itemBg, borderColor: isTreeSel ? theme.itemSelectedBorder : theme.itemBorder }}>
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 min-w-0"><span className="h-2 w-2 rounded-full shrink-0" style={{ background: getHealthAccent(item.healthStatus, theme) }} /><span className="truncate text-xs font-bold">{item.site.site_name}</span></div>
                      <span className="shrink-0 rounded bg-amber-500/15 px-1.5 py-0.5 text-[9.5px] font-semibold text-amber-600 dark:text-amber-400">{item.invalidExplicitCoord ? L('坐标越界', 'Invalid Coord') : L('缺少位置', 'No Location')}</span>
                    </div>
                    <div className="mt-1 text-[10px]" style={{ color: theme.cardSubtle }}>{item.rackCount} {L('柜', 'racks')} · {item.deviceCount} {L('设备', 'dev')}</div>
                    <div className="mt-2 flex items-center gap-1.5">
                      <button type="button" onClick={(e) => { e.stopPropagation(); onEnterSiteBuilding(item.site.id); }} className="inline-flex flex-1 items-center justify-center gap-1 rounded-md bg-blue-600 px-2 py-1 text-[10px] font-semibold text-white hover:bg-blue-700"><Layers size={11} />{L('进入楼栋 3D/2D', 'Enter Building')}</button>
                      <button type="button" onClick={(e) => { e.stopPropagation(); onEnterSiteOverview(item.site.id); }} className="inline-flex items-center justify-center gap-1 rounded-md border px-2 py-1 text-[10px] font-medium hover:border-blue-400 hover:text-blue-500" style={{ borderColor: theme.itemBorder, color: theme.cardTitle }}><Building2 size={11} />{L('立面总览', 'Overview')}</button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

