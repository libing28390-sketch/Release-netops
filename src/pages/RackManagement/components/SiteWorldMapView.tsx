import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as d3 from 'd3';
import { feature, mesh } from 'topojson-client';
import worldCountriesTopo from 'world-atlas/countries-110m.json';
import chinaStandardGeo from '../data/china-standard-full.json';
import {
  AlertTriangle,
  Building2,
  Compass,
  Crosshair,
  Globe,
  Layers,
  Map as MapIcon,
  MapPin,
  Maximize2,
  Minimize2,
  Minus,
  Moon,
  Plus,
  RotateCcw,
  Search,
  Sun,
  X,
} from 'lucide-react';
import {
  MAP_DATA_REGISTRY,
  partitionResolvedSites,
  type ResolvedSiteGeo,
  type SiteGeoInput,
  type SiteHealthStatus,
} from '../siteGeoResolver';
import {
  buildMapClusters,
  clampViewportPan,
  computeFitViewport,
  computeSpiderfyPositions,
  layoutMapLabels,
  type LabelCandidateInput,
  type MapClusterNode,
  type RectBox,
} from '../mapLayoutEngine';
import { GEO_MAP_LABELS, type GeoMapLabel } from '../siteGeoLabels';
import type { RackSummary } from '../types';

export interface SiteWorldMapViewProps {
  sites: SiteGeoInput[];
  racks: RackSummary[];
  selectedSiteId?: string;
  zh?: boolean;
  /** Hide redundant in-map site search & quick-jump bar when parent page provides a top-level site filter. */
  hideSiteSearch?: boolean;
  onSelectSite?: (siteId: string) => void;
  onEnterSiteBuilding: (siteId: string) => void;
  onEnterSiteOverview: (siteId: string) => void;
}

type MapTheme = 'light' | 'dark';

interface ThemeTokens {
  canvasBg: string;
  bgGradStart: string;
  bgGradMid: string;
  bgGradEnd: string;
  sphereFill: string;
  sphereStroke: string;
  graticuleStroke: string;
  foreignFillChina: string;
  foreignFillWorld: string;
  foreignStrokeChina: string;
  foreignStrokeWorld: string;
  worldBorderStroke: string;
  chinaFillStart: string;
  chinaFillMid: string;
  chinaFillEnd: string;
  provinceBorder: string;
  nationalBorder: string;
  geoTextProvince: string;
  geoTextCountry: string;
  geoTextHalo: string;
  selectedRing: string;
  leaderLine: string;
  pillBg: string;
  pillBorder: string;
  pillText: string;
  pillSelectedBg: string;
  pillSelectedBorder: string;
  pillSelectedText: string;
  insetBg: string;
  insetBorder: string;
  insetLand: string;
  insetText: string;
  footerBg: string;
  footerBorder: string;
  footerText: string;
  cardBg: string;
  cardBorder: string;
  cardHeaderBorder: string;
  cardTitle: string;
  cardSubtle: string;
  itemBg: string;
  itemBorder: string;
  itemSelectedBg: string;
  itemSelectedBorder: string;
  health: Record<SiteHealthStatus, string>;
}

const LIGHT_THEME: ThemeTokens = {
  canvasBg: '#EDF3FA',
  bgGradStart: '#F3F8FD',
  bgGradMid: '#E8F0F9',
  bgGradEnd: '#DDE8F4',
  sphereFill: '#EAF2FB',
  sphereStroke: '#93C5FD',
  graticuleStroke: '#94A3B8',
  foreignFillChina: '#E5ECF4',
  foreignFillWorld: '#F1F5F9',
  foreignStrokeChina: '#CBD5E1',
  foreignStrokeWorld: '#94A3B8',
  worldBorderStroke: '#CBD5E1',
  chinaFillStart: '#DBEAFE',
  chinaFillMid: '#CFE3FC',
  chinaFillEnd: '#BFDBFE',
  provinceBorder: '#60A5FA',
  nationalBorder: '#1D4ED8',
  geoTextProvince: '#1E3A5F',
  geoTextCountry: '#475569',
  geoTextHalo: '#FFFFFF',
  selectedRing: '#2563EB',
  leaderLine: '#64748B',
  pillBg: 'rgba(255, 255, 255, 0.94)',
  pillBorder: '#CBD5E1',
  pillText: '#0F172A',
  pillSelectedBg: '#1D4ED8',
  pillSelectedBorder: '#1D4ED8',
  pillSelectedText: '#FFFFFF',
  insetBg: '#EDF4FC',
  insetBorder: '#BFDBFE',
  insetLand: '#CFE3FC',
  insetText: '#1E3A8A',
  footerBg: 'rgba(255, 255, 255, 0.90)',
  footerBorder: '#CBD5E1',
  footerText: '#475569',
  cardBg: 'rgba(255, 255, 255, 0.96)',
  cardBorder: '#E2E8F0',
  cardHeaderBorder: '#F1F5F9',
  cardTitle: '#0F172A',
  cardSubtle: '#64748B',
  itemBg: 'rgba(248, 250, 252, 0.85)',
  itemBorder: '#E2E8F0',
  itemSelectedBg: 'rgba(239, 246, 255, 0.95)',
  itemSelectedBorder: '#3B82F6',
  health: {
    normal: '#10B981',
    warning: '#F59E0B',
    critical: '#EF4444',
    maintenance: '#3B82F6',
    unknown: '#64748B',
  },
};

// MAP-005 exact Dark GIS palette
const DARK_THEME: ThemeTokens = {
  canvasBg: '#080F1C',
  bgGradStart: '#0B1526',
  bgGradMid: '#080F1C',
  bgGradEnd: '#060B14',
  sphereFill: '#0A1424',
  sphereStroke: '#36536B',
  graticuleStroke: '#36536B',
  foreignFillChina: '#101C2B',
  foreignFillWorld: '#101C2B',
  foreignStrokeChina: '#24384D',
  foreignStrokeWorld: '#36536B',
  worldBorderStroke: '#24384D',
  chinaFillStart: '#18344E',
  chinaFillMid: '#18344E',
  chinaFillEnd: '#142C44',
  provinceBorder: '#36536B',
  nationalBorder: '#5286AF',
  geoTextProvince: '#A5B8CA',
  geoTextCountry: '#A5B8CA',
  geoTextHalo: '#080F1C',
  selectedRing: '#3B82F6',
  leaderLine: '#64748B',
  pillBg: 'rgba(15, 23, 42, 0.92)',
  pillBorder: '#334155',
  pillText: '#E2E8F0',
  pillSelectedBg: '#1E3A8A',
  pillSelectedBorder: '#3B82F6',
  pillSelectedText: '#F8FAFC',
  insetBg: '#080F1C',
  insetBorder: '#36536B',
  insetLand: '#18344E',
  insetText: '#A5B8CA',
  footerBg: 'rgba(8, 15, 28, 0.88)',
  footerBorder: '#24384D',
  footerText: '#A5B8CA',
  cardBg: 'rgba(12, 22, 38, 0.95)',
  cardBorder: '#24384D',
  cardHeaderBorder: '#1E293B',
  cardTitle: '#F1F5F9',
  cardSubtle: '#94A3B8',
  itemBg: 'rgba(16, 28, 43, 0.88)',
  itemBorder: '#24384D',
  itemSelectedBg: 'rgba(30, 58, 138, 0.35)',
  itemSelectedBorder: '#3B82F6',
  health: {
    normal: '#22D3EE',
    warning: '#F59E0B',
    critical: '#EF4444',
    maintenance: '#60A5FA',
    unknown: '#64748B',
  },
};

// Rest-of-world countries (excluding 156/158 so China is rendered 100% from standard DataV/MNR geometry)
const WORLD_NON_CHINA_GEO: any = {
  type: 'FeatureCollection',
  features: (
    (feature(worldCountriesTopo as any, (worldCountriesTopo as any).objects.countries) as any).features || []
  ).filter((f: any) => {
    const id = String(f?.id || '');
    return id !== '156' && id !== '158';
  }),
};

// Standard China 34 provinces (Mainland + Aksai Chin + South Tibet + Hainan + Taiwan + Hong Kong + Macau)
const CHINA_PROVINCES_GEO: any = {
  type: 'FeatureCollection',
  features: ((chinaStandardGeo as any).features || []).filter(
    (f: any) => !String(f?.properties?.adcode || '').includes('JD'),
  ),
};

// Official South China Sea Nine/Ten-Dash Line (100000_JD)
const CHINA_NINE_DASH_GEO: any = {
  type: 'FeatureCollection',
  features: ((chinaStandardGeo as any).features || []).filter((f: any) =>
    String(f?.properties?.adcode || '').includes('JD'),
  ),
};

// Internal borders for non-China countries
const WORLD_NON_CHINA_BORDERS = mesh(
  worldCountriesTopo as any,
  (worldCountriesTopo as any).objects.countries,
  (a: any, b: any) => {
    if (a === b) return false;
    const idA = String(a?.id || '');
    const idB = String(b?.id || '');
    if (idA === '156' || idA === '158' || idB === '156' || idB === '158') return false;
    return true;
  },
);

const CHINA_SOURCE_META = MAP_DATA_REGISTRY.find((m) => m.id === 'china-standard-full');

function formatPower(watts: number | null, zh: boolean): string {
  if (watts === null || !Number.isFinite(watts)) {
    return zh ? '暂无数据' : 'No data';
  }
  if (watts >= 1000) {
    return `${(watts / 1000).toFixed(1)} kW`;
  }
  return `${Math.round(watts)} W`;
}

function formatUtilization(pct: number | null, totalU: number, zh: boolean): string {
  if (totalU <= 0 || pct === null || !Number.isFinite(pct)) {
    return zh ? '不适用' : 'N/A';
  }
  return `${pct}%`;
}

function healthStatusLabel(status: SiteHealthStatus, zh: boolean): string {
  switch (status) {
    case 'normal':
      return zh ? '正常' : 'Normal';
    case 'warning':
      return zh ? '告警' : 'Warning';
    case 'critical':
      return zh ? '严重' : 'Critical';
    case 'maintenance':
      return zh ? '维护中' : 'Maintenance';
    case 'unknown':
    default:
      return zh ? '未知' : 'Unknown';
  }
}

export const SiteWorldMapView: React.FC<SiteWorldMapViewProps> = ({
  sites,
  racks,
  selectedSiteId,
  zh = true,
  hideSiteSearch = false,
  onSelectSite,
  onEnterSiteBuilding,
  onEnterSiteOverview,
}) => {
  const [mapScope, setMapScope] = useState<'china' | 'world'>('china');
  const [mapTheme, setMapTheme] = useState<MapTheme>('light');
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
  // Use a direct DOM ref for cursor lon/lat readout to avoid re-rendering 25k-vertex SVG on every mousemove.
  const cursorCoordsElRef = useRef<HTMLDivElement | null>(null);
  const panRafRef = useRef<number | null>(null);
  const pendingPanRef = useRef<{ x: number; y: number } | null>(null);

  const rootContainerRef = useRef<HTMLDivElement | null>(null);
  const canvasContainerRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const justDraggedRef = useRef(false);

  // Dynamic viewport dimensions driven by ResizeObserver (MAP-003)
  const [viewportSize, setViewportSize] = useState<{ width: number; height: number }>({
    width: 960,
    height: 520,
  });

  // Smooth transition HUD when clicking "进入楼栋"
  const [flyingTarget, setFlyingTarget] = useState<{
    siteName: string;
    regionLabel: string;
  } | null>(null);
  const flyTimerRef = useRef<number | null>(null);

  // 2D bounded pan/zoom state (0.5x .. 8.0x)
  const [zoom2D, setZoom2D] = useState(1);
  const [pan2D, setPan2D] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const zoomRef = useRef(zoom2D);
  zoomRef.current = zoom2D;
  const panRef = useRef(pan2D);
  panRef.current = pan2D;

  // Event-loop guard for bidirectional tree <-> map sync (MAP-008)
  const lastMapSelectedSiteRef = useRef<string | null>(null);
  const prevExternalSiteIdRef = useRef<string | undefined>(selectedSiteId);

  const dragRef = useRef<{
    startX: number;
    startY: number;
    origX: number;
    origY: number;
    scaleX: number;
    scaleY: number;
    moved: boolean;
  } | null>(null);

  const theme = mapTheme === 'dark' ? DARK_THEME : LIGHT_THEME;
  const viewW = viewportSize.width;
  const viewH = viewportSize.height;
  const hasSites = sites.length > 0;

  // MAP-003: ResizeObserver keeps viewport crisp across 1366x768, 1920x1080, 2560x1440, fullscreen & tree collapse
  useEffect(() => {
    if (!hasSites) return;
    const el = canvasContainerRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;

    const updateSize = (width: number, height: number) => {
      const nextW = Math.max(320, Math.round(width));
      const nextH = Math.max(240, Math.round(height));
      setViewportSize((prev) => {
        if (Math.abs(prev.width - nextW) < 1 && Math.abs(prev.height - nextH) < 1) {
          return prev;
        }
        return { width: nextW, height: nextH };
      });
      setPan2D((prev) => {
        const clamped = clampViewportPan(prev.x, prev.y, zoomRef.current, nextW, nextH);
        if (Math.abs(clamped.panX - prev.x) < 0.5 && Math.abs(clamped.panY - prev.y) < 0.5) {
          return prev;
        }
        return { x: clamped.panX, y: clamped.panY };
      });
    };

    const rect = el.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      updateSize(rect.width, rect.height);
    }

    let resizeRafId: number | null = null;
    const observer = new ResizeObserver((entries) => {
      const entry = entries[entries.length - 1];
      if (!entry) return;
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) {
        if (resizeRafId !== null) window.cancelAnimationFrame(resizeRafId);
        resizeRafId = window.requestAnimationFrame(() => {
          resizeRafId = null;
          updateSize(width, height);
        });
      }
    });
    observer.observe(el);
    return () => {
      if (resizeRafId !== null) window.cancelAnimationFrame(resizeRafId);
      if (panRafRef.current !== null) window.cancelAnimationFrame(panRafRef.current);
      observer.disconnect();
    };
  }, [hasSites]);

  useEffect(() => {
    const onFsChange = () => {
      setIsFullscreen(Boolean(document.fullscreenElement && document.fullscreenElement === rootContainerRef.current));
    };
    document.addEventListener('fullscreenchange', onFsChange);
    return () => {
      document.removeEventListener('fullscreenchange', onFsChange);
      if (flyTimerRef.current) window.clearTimeout(flyTimerRef.current);
    };
  }, []);

  const toggleFullscreen = async () => {
    const el = rootContainerRef.current;
    if (!el) return;
    try {
      if (document.fullscreenElement === el) {
        await document.exitFullscreen();
      } else {
        await el.requestFullscreen();
      }
    } catch {
      // Ignore fullscreen denial
    }
  };

  // Partition resolved sites strictly into located vs unlocated (MAP-004)
  const partitioned = useMemo(() => partitionResolvedSites(sites, racks, zh), [sites, racks, zh]);

  const alertingSiteCount = useMemo(
    () => partitioned.located.filter((s) => s.alerting).length,
    [partitioned.located],
  );

  const visibleLocatedSites = useMemo(
    () => (onlyAlerting ? partitioned.located.filter((s) => s.alerting) : partitioned.located),
    [partitioned.located, onlyAlerting],
  );

  // Quick search results across all sites (located + unlocated)
  const searchMatches = useMemo(() => {
    const q = siteSearchQuery.trim().toLowerCase();
    if (!q) return [];
    const all = [...partitioned.located, ...partitioned.unlocated];
    return all
      .filter((item) => {
        const hay = [
          item.site.site_name,
          item.site.site_code,
          item.cityLabel,
          item.regionLabel,
          item.fullAddress,
        ]
          .filter(Boolean)
          .join(' ')
          .toLowerCase();
        return hay.includes(q);
      })
      .slice(0, 8);
  }, [siteSearchQuery, partitioned.located, partitioned.unlocated]);

  // Quick city/region chips for 1-click fly-to across active regions
  const quickRegionChips = useMemo(() => {
    const groups = new Map<
      string,
      { label: string; sites: ResolvedSiteGeo[]; rackCount: number; alerting: boolean }
    >();
    for (const s of visibleLocatedSites) {
      const label = s.cityLabel || s.regionLabel || s.site.site_name;
      const key = label.trim();
      if (!key) continue;
      const existing = groups.get(key);
      if (existing) {
        existing.sites.push(s);
        existing.rackCount += s.rackCount;
        existing.alerting = existing.alerting || s.alerting;
      } else {
        groups.set(key, { label: key, sites: [s], rackCount: s.rackCount, alerting: s.alerting });
      }
    }
    return Array.from(groups.values())
      .sort((a, b) => b.rackCount - a.rackCount || b.sites.length - a.sites.length)
      .slice(0, 10);
  }, [visibleLocatedSites]);

  // Dedicated optimal projections scaled dynamically to current ResizeObserver viewport
  const {
    projection,
    spherePath,
    worldNonChinaPath,
    chinaProvinceItems,
    chinaNineDashPath,
    bordersPath,
    graticulePath,
  } = useMemo(() => {
    const rightMargin = mapScope === 'china' ? Math.max(114, Math.min(136, viewW * 0.12)) : 18;
    const leftMargin = mapScope === 'china' ? Math.max(24, Math.min(54, viewW * 0.05)) : 18;
    const proj =
      mapScope === 'china'
        ? d3
            .geoConicEqualArea()
            .parallels([25, 47])
            .rotate([-105, 0])
            .fitExtent(
              [
                [leftMargin, 16],
                [Math.max(leftMargin + 120, viewW - rightMargin), Math.max(140, viewH - 28)],
              ],
              CHINA_PROVINCES_GEO as any,
            )
        : d3
            .geoNaturalEarth1()
            .rotate([-150, 0])
            .fitExtent(
              [
                [16, 16],
                [Math.max(160, viewW - 16), Math.max(140, viewH - 28)],
              ],
              { type: 'Sphere' } as any,
            );

    const pathGen = d3.geoPath(proj);
    const provinceItems: Array<{
      id: string;
      name: string;
      d: string;
      bounds: [[number, number], [number, number]];
    }> = [];
    for (const feat of (CHINA_PROVINCES_GEO.features || []) as any[]) {
      const d = pathGen(feat);
      if (!d) continue;
      const name = String(feat?.properties?.name || feat?.properties?.adcode || '');
      const adcode = String(feat?.properties?.adcode || name);
      provinceItems.push({
        id: adcode,
        name,
        d,
        bounds: pathGen.bounds(feat),
      });
    }

    const isWorld = mapScope === 'world';
    return {
      projection: proj,
      spherePath: isWorld ? pathGen({ type: 'Sphere' } as any) || '' : '',
      worldNonChinaPath: isWorld ? pathGen(WORLD_NON_CHINA_GEO as any) || '' : '',
      chinaProvinceItems: provinceItems,
      chinaNineDashPath: pathGen(CHINA_NINE_DASH_GEO as any) || '',
      bordersPath: isWorld ? pathGen(WORLD_NON_CHINA_BORDERS as any) || '' : '',
      graticulePath: isWorld ? pathGen(d3.geoGraticule10()) || '' : '',
    };
  }, [mapScope, viewW, viewH]);

  // Dedicated South China Sea Islands Inset (南海诸岛附图 — only project southern coastal features)
  const southSeaInset = useMemo(() => {
    const insetW = 104;
    const insetH = 136;
    const proj = d3
      .geoMercator()
      .center([113.8, 13.8])
      .scale(310)
      .translate([insetW / 2, insetH / 2]);
    const pathGen = d3.geoPath(proj);
    const southAdcodes = new Set(['440000', '450000', '460000', '710000', '810000', '820000', '350000']);
    const southFeatures = ((CHINA_PROVINCES_GEO.features || []) as any[]).filter((f) => {
      const code = String(f?.properties?.adcode || '');
      return southAdcodes.has(code);
    });
    const southGeo = southFeatures.length > 0
      ? { type: 'FeatureCollection', features: southFeatures }
      : CHINA_PROVINCES_GEO;
    return {
      w: insetW,
      h: insetH,
      provincesPath: pathGen(southGeo as any) || '',
      nineDashPath: pathGen(CHINA_NINE_DASH_GEO as any) || '',
    };
  }, []);

  // Build clusters via pure mapLayoutEngine (MAP-001)
  const clusterResult = useMemo(
    () =>
      buildMapClusters({
        sites: visibleLocatedSites,
        mapScope,
        zoom: zoom2D,
        panX: pan2D.x,
        panY: pan2D.y,
        projection,
        selectedSiteId: selectedSiteId || null,
        hoveredSiteId: null,
        zh,
      }),
    [visibleLocatedSites, mapScope, zoom2D, pan2D.x, pan2D.y, projection, selectedSiteId, zh],
  );

  // Deduplicated list of all unlocated sites (invalid/missing coords + projection-clipped)
  const allUnlocatedSites = useMemo<ResolvedSiteGeo[]>(() => {
    const map = new Map<string, ResolvedSiteGeo>();
    for (const s of partitioned.unlocated) {
      map.set(s.site.id, s);
    }
    for (const s of clusterResult.unlocatedSites) {
      if (!map.has(s.site.id)) map.set(s.site.id, s);
    }
    return Array.from(map.values());
  }, [partitioned.unlocated, clusterResult.unlocatedSites]);

  // Obstacles for label layout and fit viewport (South China Sea inset, footer, open right card)
  const viewportObstacles = useMemo<RectBox[]>(() => {
    const list: RectBox[] = [];
    if (mapScope === 'china') {
      list.push({
        x1: Math.max(0, viewW - southSeaInset.w - 18),
        y1: Math.max(0, viewH - southSeaInset.h - 18),
        x2: viewW - 6,
        y2: viewH - 6,
      });
    }
    // Bottom-left traceability footer
    list.push({
      x1: 6,
      y1: Math.max(0, viewH - 36),
      x2: Math.min(viewW * 0.55, 340),
      y2: viewH - 4,
    });
    // Right-side floating detail / picker card when open
    if (selectedClusterId || showUnlocatedDrawer) {
      list.push({
        x1: Math.max(0, viewW - 316),
        y1: 8,
        x2: viewW - 6,
        y2: Math.min(viewH - 160, 360),
      });
    }
    return list;
  }, [mapScope, viewW, viewH, southSeaInset.w, southSeaInset.h, selectedClusterId, showUnlocatedDrawer]);

  // MAP-002: 8-direction collision-free label placement via layoutMapLabels
  const { placedSiteLabels, placedGeoLabels } = useMemo(() => {
    const candidates: LabelCandidateInput[] = [];

    for (const c of clusterResult.clusters) {
      const isSelected = c.containsSelectedSite || selectedClusterId === c.id;
      const isHovered = hoveredClusterId === c.id;
      candidates.push({
        id: `site:${c.id}`,
        text: c.shortLabel,
        anchorX: c.sx,
        anchorY: c.sy,
        markerRadius: isSelected ? 12 : 9,
        kind: 'site',
        healthStatus: c.healthStatus,
        isSelected,
        isHovered,
        height: 22,
        weight: c.rackCount * 10 + c.siteCount,
      });
    }

    const geoCandidates: GeoMapLabel[] =
      mapScope === 'china'
        ? [
            ...GEO_MAP_LABELS.filter((l) => l.alwaysShow),
            ...GEO_MAP_LABELS.filter((l) => !l.alwaysShow && l.tier === 'province'),
          ]
        : [
            ...GEO_MAP_LABELS.filter((l) => l.tier === 'country'),
            ...(zoom2D >= 2.2 ? GEO_MAP_LABELS.filter((l) => l.alwaysShow) : []),
          ];

    const geoMetaById = new Map<string, GeoMapLabel>();
    for (const item of geoCandidates) {
      const pt = projection([item.lon, item.lat]);
      if (!pt) continue;
      const sx = pt[0] * zoom2D + pan2D.x;
      const sy = pt[1] * zoom2D + pan2D.y;
      if (sx < 14 || sx > viewW - 14 || sy < 12 || sy > viewH - 12) continue;
      const id = `geo:${item.tier}:${item.zh}`;
      geoMetaById.set(id, item);
      candidates.push({
        id,
        text: zh ? item.zh : item.en,
        anchorX: sx,
        anchorY: sy,
        kind: 'geo',
        prominent: Boolean(item.alwaysShow),
        height: 15,
      });
    }

    const layout = layoutMapLabels({
      candidates,
      viewportWidth: viewW,
      viewportHeight: viewH,
      obstacles: viewportObstacles,
      edgePadding: 8,
      labelGap: 8,
      diagonalOffset: 10,
    });

    const siteMap = new Map<string, MapClusterNode>();
    for (const c of clusterResult.clusters) {
      siteMap.set(`site:${c.id}`, c);
    }

    const sitePlaced: Array<{ placed: (typeof layout.placed)[number]; cluster: MapClusterNode }> = [];
    const geoPlaced: Array<{ placed: (typeof layout.placed)[number]; meta: GeoMapLabel }> = [];

    for (const p of layout.placed) {
      if (p.kind === 'site') {
        const cluster = siteMap.get(p.id);
        if (cluster) sitePlaced.push({ placed: p, cluster });
      } else {
        const meta = geoMetaById.get(p.id);
        if (meta) geoPlaced.push({ placed: p, meta });
      }
    }

    return { placedSiteLabels: sitePlaced, placedGeoLabels: geoPlaced };
  }, [
    clusterResult.clusters,
    selectedClusterId,
    hoveredClusterId,
    mapScope,
    zoom2D,
    pan2D.x,
    pan2D.y,
    projection,
    viewW,
    viewH,
    viewportObstacles,
    zh,
  ]);

  const resetScopeView = useCallback((nextScope: 'china' | 'world') => {
    setMapScope(nextScope);
    setSpiderfiedClusterId(null);
    setSmoothTransform(true);
    setZoom2D(1);
    setPan2D({ x: 0, y: 0 });
  }, []);

  const resetZoom = useCallback(() => {
    setSpiderfiedClusterId(null);
    setSmoothTransform(true);
    setZoom2D(1);
    setPan2D({ x: 0, y: 0 });
  }, []);

  const zoomAtPoint = useCallback(
    (mx: number, my: number, factor: number, smooth = true) => {
      const prevZoom = zoomRef.current;
      const prevPan = panRef.current;
      const nextZoom = Math.min(8.0, Math.max(0.5, +(prevZoom * factor).toFixed(3)));
      if (Math.abs(nextZoom - prevZoom) < 0.0005) return;
      const ratio = nextZoom / prevZoom;
      const clamped = clampViewportPan(
        mx - (mx - prevPan.x) * ratio,
        my - (my - prevPan.y) * ratio,
        nextZoom,
        viewW,
        viewH,
      );
      const nextPan = { x: clamped.panX, y: clamped.panY };
      zoomRef.current = nextZoom;
      panRef.current = nextPan;
      setSmoothTransform(smooth);
      setZoom2D(nextZoom);
      setPan2D(nextPan);
    },
    [viewW, viewH],
  );

  // Smoothly fly & zoom to a specific site (used by quick search, region chips, and card locate button)
  const flyToSiteItem = useCallback(
    (item: ResolvedSiteGeo) => {
      setSearchOpen(false);
      if (item.lon === null || item.lat === null) {
        setShowUnlocatedDrawer(true);
        setSelectedClusterId(null);
        return;
      }
      setShowUnlocatedDrawer(false);
      const fit = computeFitViewport({
        points: [{ lon: item.lon, lat: item.lat }],
        projection,
        width: viewW,
        height: viewH,
        mapScope,
        obstacles: viewportObstacles,
        singlePointMaxZoom: Math.max(zoomRef.current, 3.2),
        maxZoom: 5.0,
      });
      setSmoothTransform(true);
      setZoom2D(fit.zoom);
      setPan2D({ x: fit.panX, y: fit.panY });
      const matchingCluster = clusterResult.clusters.find((c) =>
        c.sites.some((s) => s.site.id === item.site.id),
      );
      if (matchingCluster) {
        setSelectedClusterId(matchingCluster.id);
      }
      if (onSelectSite && item.site.id !== selectedSiteId) {
        lastMapSelectedSiteRef.current = item.site.id;
        onSelectSite(item.site.id);
      }
    },
    [projection, viewW, viewH, mapScope, viewportObstacles, clusterResult.clusters, onSelectSite, selectedSiteId],
  );

  // Smoothly fly & zoom to a group of sites (used by quick city/region chips)
  const flyToSiteGroup = useCallback(
    (groupSites: ResolvedSiteGeo[]) => {
      if (groupSites.length === 1) {
        flyToSiteItem(groupSites[0]);
        return;
      }
      const pts = groupSites
        .filter((s) => s.lon !== null && s.lat !== null)
        .map((s) => ({ lon: s.lon as number, lat: s.lat as number }));
      if (pts.length === 0) return;
      setShowUnlocatedDrawer(false);
      const fit = computeFitViewport({
        points: pts,
        projection,
        width: viewW,
        height: viewH,
        mapScope,
        obstacles: viewportObstacles,
        maxZoom: 4.5,
        singlePointMaxZoom: 3.2,
      });
      setSmoothTransform(true);
      setZoom2D(fit.zoom);
      setPan2D({ x: fit.panX, y: fit.panY });
      const firstId = groupSites[0]?.site.id;
      const matchingCluster = firstId
        ? clusterResult.clusters.find((c) => c.sites.some((s) => s.site.id === firstId))
        : undefined;
      if (matchingCluster) {
        setSelectedClusterId(matchingCluster.id);
      }
    },
    [flyToSiteItem, projection, viewW, viewH, mapScope, viewportObstacles, clusterResult.clusters],
  );

  // Smoothly zoom into a clicked province bounding box
  const flyToProvince = useCallback(
    (prov: { name: string; bounds: [[number, number], [number, number]] }) => {
      const [[x0, y0], [x1, y1]] = prov.bounds;
      if (!Number.isFinite(x0) || !Number.isFinite(x1) || !Number.isFinite(y0) || !Number.isFinite(y1)) return;
      const bw = Math.max(18, x1 - x0);
      const bh = Math.max(18, y1 - y0);
      const nextZoom = Math.min(5.2, Math.max(1.8, Math.min((viewW * 0.56) / bw, (viewH * 0.58) / bh)));
      const cx = (x0 + x1) / 2;
      const cy = (y0 + y1) / 2;
      const clamped = clampViewportPan(
        viewW * 0.48 - cx * nextZoom,
        viewH * 0.5 - cy * nextZoom,
        nextZoom,
        viewW,
        viewH,
      );
      setSmoothTransform(true);
      setZoom2D(nextZoom);
      setPan2D({ x: clamped.panX, y: clamped.panY });
    },
    [viewW, viewH],
  );

  // Province site statistics for instant hover feedback
  const provinceSiteStats = useMemo(() => {
    const map = new Map<string, { siteCount: number; rackCount: number }>();
    for (const s of visibleLocatedSites) {
      const region = (s.regionLabel || s.fullAddress || '').trim();
      if (!region) continue;
      for (const prov of chinaProvinceItems) {
        if (!prov.name) continue;
        const shortProv = prov.name.replace(/(省|市|自治区|特别行政区|回族|维吾尔|壮族)/g, '');
        if (region.includes(prov.name) || (shortProv.length >= 2 && region.includes(shortProv))) {
          const prev = map.get(prov.name) || { siteCount: 0, rackCount: 0 };
          map.set(prov.name, { siteCount: prev.siteCount + 1, rackCount: prev.rackCount + s.rackCount });
          break;
        }
      }
    }
    return map;
  }, [visibleLocatedSites, chinaProvinceItems]);

  // Smart focus on active site clusters via pure computeFitViewport (MAP-003)
  const focusOnSites = useCallback(() => {
    const pts = partitioned.located
      .filter((s) => s.lon !== null && s.lat !== null)
      .map((s) => ({ lon: s.lon as number, lat: s.lat as number }));
    if (pts.length === 0) {
      setSmoothTransform(true);
      setZoom2D(1);
      setPan2D({ x: 0, y: 0 });
      return;
    }
    const fit = computeFitViewport({
      points: pts,
      projection,
      width: viewW,
      height: viewH,
      mapScope,
      obstacles: viewportObstacles,
      maxZoom: 3.6,
      singlePointMaxZoom: 2.4,
    });
    setSmoothTransform(true);
    setZoom2D(fit.zoom);
    setPan2D({ x: fit.panX, y: fit.panY });
  }, [partitioned.located, projection, viewW, viewH, mapScope, viewportObstacles]);

  // MAP-008: External left-tree -> Map sync without event loops or data-refresh pan resets
  useEffect(() => {
    if (selectedSiteId === prevExternalSiteIdRef.current) return;
    prevExternalSiteIdRef.current = selectedSiteId;

    if (!selectedSiteId) {
      lastMapSelectedSiteRef.current = null;
      return;
    }

    // If this selection originated from a click on the map itself, do not loop or hijack viewport
    if (lastMapSelectedSiteRef.current === selectedSiteId) {
      lastMapSelectedSiteRef.current = null;
      return;
    }

    const hit = partitioned.located.find((s) => s.site.id === selectedSiteId);
    if (!hit || hit.lon === null || hit.lat === null) {
      // Unlocated site selected in tree -> open unlocated drawer to give honest feedback
      if (partitioned.unlocated.some((s) => s.site.id === selectedSiteId)) {
        setShowUnlocatedDrawer(true);
      }
      return;
    }

    const matchingCluster = clusterResult.clusters.find((c) =>
      c.sites.some((s) => s.site.id === selectedSiteId),
    );
    if (matchingCluster) {
      setSelectedClusterId(matchingCluster.id);
    }

    const fit = computeFitViewport({
      points: [{ lon: hit.lon, lat: hit.lat }],
      projection,
      width: viewW,
      height: viewH,
      mapScope,
      obstacles: viewportObstacles,
      singlePointMaxZoom: Math.max(zoomRef.current, 2.4),
      maxZoom: 4.0,
    });
    setSmoothTransform(true);
    setZoom2D(fit.zoom);
    setPan2D({ x: fit.panX, y: fit.panY });
  }, [
    selectedSiteId,
    partitioned.located,
    partitioned.unlocated,
    clusterResult.clusters,
    projection,
    viewW,
    viewH,
    mapScope,
    viewportObstacles,
  ]);

  // Non-passive wheel handler: smooth cursor-anchored bounded zoom (0.5x .. 8.0x)
  useEffect(() => {
    if (!hasSites) return;
    const svg = svgRef.current;
    if (!svg) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = svg.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const mx = ((e.clientX - rect.left) / rect.width) * viewW;
      const my = ((e.clientY - rect.top) / rect.height) * viewH;
      const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
      zoomAtPoint(mx, my, factor, false);
    };
    svg.addEventListener('wheel', onWheel, { passive: false });
    return () => svg.removeEventListener('wheel', onWheel);
  }, [viewW, viewH, hasSites, zoomAtPoint]);

  const selectedCluster = useMemo(
    () => clusterResult.clusters.find((c) => c.id === selectedClusterId) || null,
    [clusterResult.clusters, selectedClusterId],
  );

  const hoveredCluster = useMemo(
    () => clusterResult.clusters.find((c) => c.id === hoveredClusterId) || null,
    [clusterResult.clusters, hoveredClusterId],
  );

  const spiderfiedCluster = useMemo(() => {
    if (!spiderfiedClusterId) return null;
    const hit = clusterResult.clusters.find((c) => c.id === spiderfiedClusterId);
    if (!hit || hit.siteCount <= 1) return null;
    return hit;
  }, [clusterResult.clusters, spiderfiedClusterId]);

  const spiderfyPoints = useMemo(() => {
    if (!spiderfiedCluster) return [];
    return computeSpiderfyPositions(
      spiderfiedCluster.sites.length,
      spiderfiedCluster.sx,
      spiderfiedCluster.sy,
      30,
    );
  }, [spiderfiedCluster]);

  // Select a single site from the map and sync cleanly to the left tree (MAP-008)
  const syncSiteSelectionToTree = useCallback(
    (siteId: string) => {
      if (!onSelectSite) return;
      if (siteId === selectedSiteId) return;
      lastMapSelectedSiteRef.current = siteId;
      onSelectSite(siteId);
    },
    [onSelectSite, selectedSiteId],
  );

  // Clicking a cluster node (MAP-006):
  // - Multi-city cluster at low zoom -> smoothly zoom to decluster; if already zoomed, open picker list
  // - Multi-site cluster -> open multi-site picker list (and spiderfy if coincident coords), NEVER arbitrarily enter one site
  // - Single-site cluster -> select site (syncing to left tree) and open detail card with drill-down actions
  const handleClusterActivate = useCallback(
    (node: MapClusterNode) => {
      setShowUnlocatedDrawer(false);
      if (node.isMultiCity && zoomRef.current < 2.5) {
        const pts = node.sites
          .filter((s) => s.lon !== null && s.lat !== null)
          .map((s) => ({ lon: s.lon as number, lat: s.lat as number }));
        const fit = computeFitViewport({
          points: pts,
          projection,
          width: viewW,
          height: viewH,
          mapScope,
          obstacles: viewportObstacles,
          maxZoom: 4.5,
          singlePointMaxZoom: 3.0,
        });
        const nextZoom = Math.max(2.6, fit.zoom);
        const clamped = clampViewportPan(
          viewW * 0.45 - node.x * nextZoom,
          viewH / 2 - node.y * nextZoom,
          nextZoom,
          viewW,
          viewH,
        );
        setSmoothTransform(true);
        setZoom2D(nextZoom);
        setPan2D({ x: clamped.panX, y: clamped.panY });
        setSelectedClusterId(node.id);
        return;
      }

      setSelectedClusterId(node.id);
      if (node.siteCount > 1) {
        if (node.hasCoincidentCoords) {
          setSpiderfiedClusterId((prev) => (prev === node.id ? null : node.id));
        } else {
          setSpiderfiedClusterId(null);
        }
        return;
      }

      // Single-site cluster
      setSpiderfiedClusterId(null);
      const onlySite = node.sites[0];
      if (onlySite) {
        syncSiteSelectionToTree(onlySite.site.id);
      }
    },
    [projection, viewW, viewH, mapScope, viewportObstacles, syncSiteSelectionToTree],
  );

  // Explicit click on "进入楼栋 3D/2D" zooms smoothly into the site and switches to Building 3D/2D
  const handleEnterBuilding = (item: ResolvedSiteGeo) => {
    if (flyingTarget) return;
    setFlyingTarget({
      siteName: item.site.site_name,
      regionLabel: item.regionLabel || item.cityLabel,
    });

    if (item.lon !== null && item.lat !== null) {
      const pt = projection([item.lon, item.lat]);
      if (pt) {
        const diveZoom = Math.min(8.0, Math.max(zoom2D * 1.8, 4.5));
        const clamped = clampViewportPan(
          viewW / 2 - pt[0] * diveZoom,
          viewH / 2 - pt[1] * diveZoom,
          diveZoom,
          viewW,
          viewH,
        );
        setSmoothTransform(true);
        setZoom2D(diveZoom);
        setPan2D({ x: clamped.panX, y: clamped.panY });
      }
    }

    flyTimerRef.current = window.setTimeout(() => {
      if (document.fullscreenElement === rootContainerRef.current) {
        document.exitFullscreen().catch(() => {});
      }
      setFlyingTarget(null);
      onEnterSiteBuilding(item.site.id);
    }, 420);
  };

  if (sites.length === 0) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-2 py-16 text-center">
        <MapIcon size={34} className="text-slate-400" />
        <div className="text-sm font-semibold" style={{ color: 'var(--heading-text)' }}>
          {zh ? '暂无站点数据' : 'No sites yet'}
        </div>
        <p className="text-xs" style={{ color: 'var(--muted-text)' }}>
          {zh ? '请先在「站点管理」中添加站点及国家/省市地址。' : 'Create sites with address metadata in Site Management.'}
        </p>
      </div>
    );
  }

  return (
    <div
      ref={rootContainerRef}
      tabIndex={0}
      onKeyDown={(e) => {
        if ((e.target as HTMLElement)?.tagName === 'INPUT') return;
        if (e.key === '+' || e.key === '=') {
          e.preventDefault();
          zoomAtPoint(viewW / 2, viewH / 2, 1.35, true);
        } else if (e.key === '-' || e.key === '_') {
          e.preventDefault();
          zoomAtPoint(viewW / 2, viewH / 2, 1 / 1.35, true);
        } else if (e.key === '0') {
          e.preventDefault();
          resetZoom();
        } else if (e.key === 'Escape') {
          setSelectedClusterId(null);
          setSpiderfiedClusterId(null);
          setShowUnlocatedDrawer(false);
          setSearchOpen(false);
        }
      }}
      className="relative flex h-full w-full flex-1 flex-col min-h-[380px] overflow-hidden rounded-xl border outline-none"
      style={{ borderColor: 'var(--card-border)', background: theme.canvasBg }}
    >
      <style>{`
        @keyframes nexoraNodePulse {
          0%   { r: 5; opacity: 0.8; }
          100% { r: 20; opacity: 0; }
        }
      `}</style>

      {/* Enhanced GIS Toolbar: Scope, Quick Site Search, Focus/Filter, Zoom Readout + Reset, Theme, Fullscreen */}
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5 shrink-0"
        style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex overflow-hidden rounded-lg border" style={{ borderColor: 'var(--card-border)' }}>
            <button
              type="button"
              onClick={() => resetScopeView('china')}
              className={`inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                mapScope === 'china' ? 'bg-blue-600 text-white' : 'hover:bg-slate-500/10'
              }`}
              style={mapScope !== 'china' ? { color: 'var(--body-text)' } : undefined}
            >
              <MapIcon size={12} />
              {zh ? '中国地图' : 'China'}
            </button>
            <button
              type="button"
              onClick={() => resetScopeView('world')}
              className={`inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                mapScope === 'world' ? 'bg-blue-600 text-white' : 'hover:bg-slate-500/10'
              }`}
              style={mapScope !== 'world' ? { color: 'var(--body-text)' } : undefined}
            >
              <Globe size={12} />
              {zh ? '世界地图' : 'World'}
            </button>
          </div>

          {/* Quick Site Search & Fly-To (hidden when parent page already renders a top-level site filter) */}
          {!hideSiteSearch && (
          <div className="relative">
            <div
              className="flex items-center gap-1.5 rounded-lg border px-2 py-1"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}
            >
              <Search size={11} style={{ color: 'var(--muted-text)' }} />
              <input
                type="text"
                value={siteSearchQuery}
                onFocus={() => setSearchOpen(true)}
                onBlur={() => window.setTimeout(() => setSearchOpen(false), 160)}
                onChange={(e) => {
                  setSiteSearchQuery(e.target.value);
                  setSearchOpen(true);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && searchMatches.length > 0) {
                    e.preventDefault();
                    flyToSiteItem(searchMatches[0]);
                  } else if (e.key === 'Escape') {
                    setSearchOpen(false);
                  }
                }}
                placeholder={zh ? '搜索站点 / 城市直达…' : 'Search site / city…'}
                className="w-36 sm:w-44 bg-transparent text-[11px] outline-none"
                style={{ color: 'var(--body-text)' }}
              />
              {siteSearchQuery && (
                <button
                  type="button"
                  onClick={() => {
                    setSiteSearchQuery('');
                    setSearchOpen(false);
                  }}
                  className="rounded p-0.5 hover:bg-slate-500/15"
                >
                  <X size={10} style={{ color: 'var(--muted-text)' }} />
                </button>
              )}
            </div>
            {searchOpen && siteSearchQuery.trim() && (
              <div
                className="absolute left-0 top-full mt-1 z-40 w-64 max-h-60 overflow-y-auto rounded-xl border p-1 shadow-xl"
                style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
              >
                {searchMatches.length === 0 ? (
                  <div className="px-2.5 py-2 text-[11px]" style={{ color: 'var(--muted-text)' }}>
                    {zh ? '未找到匹配站点' : 'No matching sites'}
                  </div>
                ) : (
                  searchMatches.map((item) => (
                    <button
                      key={item.site.id}
                      type="button"
                      onMouseDown={(e) => {
                        e.preventDefault();
                        flyToSiteItem(item);
                      }}
                      className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-[11px] hover:bg-blue-500/10"
                    >
                      <div className="min-w-0">
                        <div className="font-semibold truncate" style={{ color: 'var(--heading-text)' }}>
                          {item.site.site_name}
                        </div>
                        <div className="text-[10px] truncate" style={{ color: 'var(--muted-text)' }}>
                          {item.cityLabel || item.regionLabel || (zh ? '待补充坐标' : 'No coord')} · {item.rackCount} {zh ? '柜' : 'racks'}
                        </div>
                      </div>
                      <Crosshair size={12} className="shrink-0 text-blue-500" />
                    </button>
                  ))
                )}
              </div>
            )}
          </div>
          )}

          <button
            type="button"
            onClick={focusOnSites}
            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600"
            style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            <Compass size={11} />
            {zh ? '聚焦站点' : 'Focus Sites'}
          </button>

          {alertingSiteCount > 0 && (
            <button
              type="button"
              onClick={() => setOnlyAlerting((prev) => !prev)}
              className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-semibold transition-colors ${
                onlyAlerting
                  ? 'border-rose-500 bg-rose-500/15 text-rose-600 dark:text-rose-300'
                  : 'border-rose-400/50 text-rose-600 hover:bg-rose-500/10 dark:text-rose-400'
              }`}
            >
              <span className="h-1.5 w-1.5 rounded-full bg-rose-500" />
              {zh ? `仅看告警 (${alertingSiteCount})` : `Alerting (${alertingSiteCount})`}
            </button>
          )}

          {/* MAP-006: Unlocated sites pill (sites with missing/invalid coordinates) */}
          {allUnlocatedSites.length > 0 && (
            <button
              type="button"
              onClick={() => {
                setShowUnlocatedDrawer((prev) => !prev);
                setSelectedClusterId(null);
              }}
              className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-semibold transition-colors ${
                showUnlocatedDrawer
                  ? 'border-amber-500 bg-amber-500/15 text-amber-700 dark:text-amber-300'
                  : 'border-amber-400/60 bg-amber-50/80 text-amber-700 hover:bg-amber-100/80 dark:bg-amber-950/40 dark:text-amber-300'
              }`}
            >
              <AlertTriangle size={11} />
              <span>
                {zh ? `待补充位置 (${allUnlocatedSites.length})` : `Unlocated (${allUnlocatedSites.length})`}
              </span>
            </button>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          {/* MAP-010: Dual Light / Dark GIS theme toggle */}
          <button
            type="button"
            onClick={() => setMapTheme((prev) => (prev === 'light' ? 'dark' : 'light'))}
            title={zh ? '切换地图深色 / 浅色主题' : 'Toggle Dark / Light Map Theme'}
            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600"
            style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            {mapTheme === 'light' ? <Moon size={11} /> : <Sun size={11} />}
            <span>{mapTheme === 'light' ? (zh ? '深色' : 'Dark') : zh ? '浅色' : 'Light'}</span>
          </button>

          <div className="inline-flex items-center overflow-hidden rounded-lg border" style={{ borderColor: 'var(--card-border)' }}>
            <button
              type="button"
              title={zh ? '放大 (+)' : 'Zoom in (+)'}
              onClick={() => zoomAtPoint(viewW / 2, viewH / 2, 1.35, true)}
              className="px-1.5 py-1 hover:bg-slate-500/10"
              style={{ color: 'var(--body-text)' }}
            >
              <Plus size={12} />
            </button>
            <span
              className="border-x px-1.5 py-0.5 text-[10px] font-mono tabular-nums select-none"
              style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
            >
              {Math.round(zoom2D * 100)}%
            </span>
            <button
              type="button"
              title={zh ? '缩小 (-)' : 'Zoom out (-)'}
              onClick={() => zoomAtPoint(viewW / 2, viewH / 2, 1 / 1.35, true)}
              className="px-1.5 py-1 hover:bg-slate-500/10"
              style={{ color: 'var(--body-text)' }}
            >
              <Minus size={12} />
            </button>
            <button
              type="button"
              title={zh ? '复位视角 (0)' : 'Reset view (0)'}
              onClick={resetZoom}
              className="border-l px-1.5 py-1 hover:bg-slate-500/10"
              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
            >
              <RotateCcw size={11} />
            </button>
          </div>

          <button
            type="button"
            title={isFullscreen ? (zh ? '退出全屏 (ESC)' : 'Exit Fullscreen') : zh ? '全屏查看' : 'Fullscreen'}
            onClick={toggleFullscreen}
            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600"
            style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            {isFullscreen ? <Minimize2 size={11} /> : <Maximize2 size={11} />}
            <span>{isFullscreen ? (zh ? '退出全屏' : 'Exit') : zh ? '全屏' : 'Full'}</span>
          </button>
        </div>
      </div>

      {/* Slim 1-Click Quick City / Region Jump Bar (hidden when parent provides site selector) */}
      {!hideSiteSearch && quickRegionChips.length > 0 && (
        <div
          className="flex items-center gap-1.5 overflow-x-auto border-b px-3 py-1 text-[11px] shrink-0"
          style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}
        >
          <span className="shrink-0 text-[10px] font-semibold" style={{ color: 'var(--muted-text)' }}>
            {zh ? '快速定位：' : 'Jump to:'}
          </span>
          {quickRegionChips.map((chip) => {
            const isChipActive = chip.sites.some((s) => s.site.id === selectedSiteId);
            return (
              <button
                key={chip.label}
                type="button"
                onClick={() => flyToSiteGroup(chip.sites)}
                className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-[10.5px] font-medium transition-colors ${
                  isChipActive
                    ? 'border-blue-500 bg-blue-600 text-white'
                    : 'hover:border-blue-500/50 hover:text-blue-600'
                }`}
                style={
                  !isChipActive
                    ? { background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }
                    : undefined
                }
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    chip.alerting ? 'bg-rose-500' : isChipActive ? 'bg-white' : 'bg-emerald-500'
                  }`}
                />
                <span>{chip.label}</span>
                <span className="font-mono text-[9.5px] opacity-80">
                  {chip.sites.length}{zh ? '站' : ''}·{chip.rackCount}{zh ? '柜' : ''}
                </span>
              </button>
            );
          })}
          <span className="ml-auto hidden lg:inline text-[10px] shrink-0" style={{ color: 'var(--muted-text)' }}>
            {zh ? '滚轮/双击缩放 · 单击省份聚焦 · 双击站点直达机房' : 'Wheel/dbl-click zoom · Click province · Dbl-click site to enter'}
          </span>
        </div>
      )}

      {/* Main Enterprise 2D Professional GIS Canvas (ResizeObserver-driven) */}
      <div
        ref={canvasContainerRef}
        className="relative flex-1 min-h-0 overflow-hidden"
        style={{ background: theme.canvasBg }}
      >
        <svg
          ref={svgRef}
          viewBox={`0 0 ${viewW} ${viewH}`}
          className="h-full w-full select-none cursor-grab active:cursor-grabbing"
          onMouseDown={(e) => {
            if (e.button !== 0) return;
            const rect = svgRef.current?.getBoundingClientRect();
            const scaleX = rect && rect.width > 0 ? viewW / rect.width : 1;
            const scaleY = rect && rect.height > 0 ? viewH / rect.height : 1;
            setSmoothTransform(false);
            justDraggedRef.current = false;
            dragRef.current = {
              startX: e.clientX,
              startY: e.clientY,
              origX: pan2D.x,
              origY: pan2D.y,
              scaleX,
              scaleY,
              moved: false,
            };
          }}
          onMouseMove={(e) => {
            if (cursorCoordsElRef.current && typeof projection.invert === 'function') {
              const rect = svgRef.current?.getBoundingClientRect();
              if (rect && rect.width > 0 && rect.height > 0) {
                const mx = ((e.clientX - rect.left) / rect.width) * viewW;
                const my = ((e.clientY - rect.top) / rect.height) * viewH;
                const baseX = (mx - panRef.current.x) / zoomRef.current;
                const baseY = (my - panRef.current.y) / zoomRef.current;
                const inv = projection.invert([baseX, baseY]);
                if (inv && Number.isFinite(inv[0]) && Number.isFinite(inv[1]) && Math.abs(inv[0]) <= 180 && Math.abs(inv[1]) <= 90) {
                  cursorCoordsElRef.current.textContent =
                    `${Math.abs(inv[0]).toFixed(2)}°${inv[0] >= 0 ? 'E' : 'W'}, ${Math.abs(inv[1]).toFixed(2)}°${inv[1] >= 0 ? 'N' : 'S'}`;
                  cursorCoordsElRef.current.style.opacity = '1';
                }
              }
            }
            if (!dragRef.current) return;
            const dxRaw = e.clientX - dragRef.current.startX;
            const dyRaw = e.clientY - dragRef.current.startY;
            if (Math.hypot(dxRaw, dyRaw) > 3) {
              dragRef.current.moved = true;
              justDraggedRef.current = true;
            }
            const clamped = clampViewportPan(
              dragRef.current.origX + dxRaw * dragRef.current.scaleX,
              dragRef.current.origY + dyRaw * dragRef.current.scaleY,
              zoomRef.current,
              viewW,
              viewH,
            );
            pendingPanRef.current = { x: clamped.panX, y: clamped.panY };
            if (panRafRef.current === null) {
              panRafRef.current = window.requestAnimationFrame(() => {
                panRafRef.current = null;
                if (pendingPanRef.current) {
                  setPan2D(pendingPanRef.current);
                  pendingPanRef.current = null;
                }
              });
            }
          }}
          onMouseUp={() => {
            dragRef.current = null;
          }}
          onMouseLeave={() => {
            dragRef.current = null;
            setHoveredProvinceName(null);
            if (cursorCoordsElRef.current) {
              cursorCoordsElRef.current.style.opacity = '0';
            }
          }}
          onDoubleClick={(e) => {
            const rect = svgRef.current?.getBoundingClientRect();
            if (!rect || rect.width <= 0 || rect.height <= 0) return;
            const mx = ((e.clientX - rect.left) / rect.width) * viewW;
            const my = ((e.clientY - rect.top) / rect.height) * viewH;
            zoomAtPoint(mx, my, 1.6, true);
          }}
          onClick={() => {
            if (justDraggedRef.current) {
              justDraggedRef.current = false;
              return;
            }
            setSelectedClusterId(null);
            setSpiderfiedClusterId(null);
          }}
        >
          <defs>
            <radialGradient id="nexoraMapBgGrad" cx="46%" cy="50%" r="68%">
              <stop offset="0%" stopColor={theme.bgGradStart} />
              <stop offset="70%" stopColor={theme.bgGradMid} />
              <stop offset="100%" stopColor={theme.bgGradEnd} />
            </radialGradient>
            <linearGradient id="nexoraChinaTerrGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor={theme.chinaFillStart} />
              <stop offset="55%" stopColor={theme.chinaFillMid} />
              <stop offset="100%" stopColor={theme.chinaFillEnd} />
            </linearGradient>
            <filter id="nexoraChinaEdgeGlow" x="-4%" y="-4%" width="108%" height="108%">
              <feDropShadow
                dx="0"
                dy="1.5"
                stdDeviation="2.2"
                floodColor={mapTheme === 'dark' ? '#0EA5E9' : '#1D4ED8'}
                floodOpacity={mapTheme === 'dark' ? 0.14 : 0.15}
              />
            </filter>
          </defs>

          <rect width={viewW} height={viewH} fill="url(#nexoraMapBgGrad)" />

          {/* Layer 1: Zoomable / Pannable Geographic Base Map */}
          <g
            transform={`translate(${pan2D.x}, ${pan2D.y}) scale(${zoom2D})`}
            style={
              smoothTransform || flyingTarget
                ? { transition: 'transform 380ms cubic-bezier(0.22, 1, 0.36, 1)' }
                : undefined
            }
          >
            {spherePath && (
              <path
                d={spherePath}
                fill={theme.sphereFill}
                stroke={theme.sphereStroke}
                strokeOpacity={0.75}
                strokeWidth={0.9 / zoom2D}
              />
            )}

            {mapScope === 'world' && (
              <>
                <path
                  d={graticulePath}
                  fill="none"
                  stroke={theme.graticuleStroke}
                  strokeWidth={0.35 / zoom2D}
                  strokeOpacity={0.22}
                />
                <path
                  d={worldNonChinaPath}
                  fill={theme.foreignFillWorld}
                  stroke={theme.foreignStrokeWorld}
                  strokeOpacity={0.85}
                  strokeWidth={0.6 / zoom2D}
                  strokeLinejoin="round"
                />
                <path
                  d={bordersPath}
                  fill="none"
                  stroke={theme.worldBorderStroke}
                  strokeOpacity={0.75}
                  strokeWidth={0.45 / zoom2D}
                  strokeLinejoin="round"
                />
              </>
            )}

            {/* Standard China 34 Provinces (no SVG Gaussian blur filter to keep 60fps interaction) */}
            <g>
              {chinaProvinceItems.map((prov) => {
                const isProvHover = hoveredProvinceName === prov.name;
                const provStats = provinceSiteStats.get(prov.name);
                const hasSites = Boolean(provStats && provStats.siteCount > 0);
                const hoverFill =
                  mapTheme === 'dark'
                    ? hasSites
                      ? '#24527A'
                      : '#1E4160'
                    : hasSites
                      ? '#93C5FD'
                      : '#BFDBFE';
                return (
                  <path
                    key={prov.id}
                    d={prov.d}
                    fill={isProvHover ? hoverFill : 'url(#nexoraChinaTerrGrad)'}
                    stroke={isProvHover ? theme.selectedRing : theme.provinceBorder}
                    strokeOpacity={isProvHover ? 0.95 : mapTheme === 'dark' ? 0.85 : 0.55}
                    strokeWidth={(isProvHover ? 1.25 : 0.7) / zoom2D}
                    strokeLinejoin="round"
                    className="cursor-pointer"
                    onMouseEnter={() => setHoveredProvinceName(prov.name)}
                    onMouseLeave={() => setHoveredProvinceName((prev) => (prev === prov.name ? null : prev))}
                    onClick={(e) => {
                      if (justDraggedRef.current) return;
                      e.stopPropagation();
                      flyToProvince(prov);
                    }}
                  />
                );
              })}
            </g>

            {/* Official South China Sea Nine/Ten-Dash Line */}
            <path
              d={chinaNineDashPath}
              fill={theme.nationalBorder}
              stroke={theme.nationalBorder}
              strokeOpacity={0.92}
              strokeWidth={1.35 / zoom2D}
              strokeLinejoin="round"
            />
          </g>

          {/* Layer 2: Crisp Screen-Space Geographic Labels (collision-free via layoutMapLabels) */}
          <g className="pointer-events-none">
            {placedGeoLabels.map(({ placed, meta }) => {
              const isCountry = meta.tier === 'country';
              return (
                <text
                  key={placed.id}
                  x={placed.x}
                  y={placed.y + 3.5}
                  textAnchor="middle"
                  fontSize={isCountry ? 11 : 10.5}
                  fontWeight={isCountry ? 700 : 600}
                  fill={isCountry ? theme.geoTextCountry : theme.geoTextProvince}
                  fillOpacity={0.88}
                  stroke={theme.geoTextHalo}
                  strokeWidth={2.6}
                  paintOrder="stroke"
                >
                  {placed.text}
                </text>
              );
            })}
          </g>

          {/* Layer 3: Screen-Space Leader Lines for Offset Site Labels (MAP-002) */}
          <g className="pointer-events-none">
            {placedSiteLabels.map(({ placed }) => {
              if (!placed.leaderLine || !placed.leaderFrom || !placed.leaderTo) return null;
              return (
                <line
                  key={`leader-${placed.id}`}
                  x1={placed.leaderFrom.x}
                  y1={placed.leaderFrom.y}
                  x2={placed.leaderTo.x}
                  y2={placed.leaderTo.y}
                  stroke={theme.leaderLine}
                  strokeWidth={1}
                  strokeOpacity={0.6}
                  strokeDasharray="2 2"
                />
              );
            })}
          </g>

          {/* Layer 4: Screen-Space Spiderfy Arms for Coincident Multi-Site Clusters (MAP-001) */}
          {spiderfiedCluster && spiderfyPoints.length > 0 && (
            <g>
              {spiderfyPoints.map((sp) => {
                const siteItem = spiderfiedCluster.sites[sp.index];
                if (!siteItem) return null;
                const fill = theme.health[siteItem.healthStatus];
                const isSiteSelected = selectedSiteId === siteItem.site.id;
                return (
                  <g key={`spider-${siteItem.site.id}`}>
                    <line
                      x1={spiderfiedCluster.sx}
                      y1={spiderfiedCluster.sy}
                      x2={sp.x}
                      y2={sp.y}
                      stroke={theme.leaderLine}
                      strokeWidth={1.2}
                      strokeOpacity={0.75}
                    />
                    <g
                      transform={`translate(${sp.x}, ${sp.y})`}
                      className="cursor-pointer outline-none"
                      tabIndex={0}
                      role="button"
                      aria-label={siteItem.site.site_name}
                      onClick={(e) => {
                        e.stopPropagation();
                        syncSiteSelectionToTree(siteItem.site.id);
                        setSelectedClusterId(spiderfiedCluster.id);
                      }}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          e.stopPropagation();
                          syncSiteSelectionToTree(siteItem.site.id);
                          setSelectedClusterId(spiderfiedCluster.id);
                        }
                      }}
                    >
                      {isSiteSelected && (
                        <circle
                          r={8.5}
                          fill="none"
                          stroke={theme.selectedRing}
                          strokeWidth={2}
                        />
                      )}
                      <circle r={5.2} fill={fill} stroke="#FFFFFF" strokeWidth={1.4} />
                    </g>
                  </g>
                );
              })}
            </g>
          )}

          {/* Layer 5: Screen-Space Site Markers (separate channels: fill=health, outer ring=selected) */}
          <g>
            {clusterResult.clusters.map((node, nodeIdx) => {
              if (node.sx < -24 || node.sx > viewW + 24 || node.sy < -24 || node.sy > viewH + 24) {
                return null;
              }
              const isSelected = node.containsSelectedSite || selectedClusterId === node.id;
              const isHovered = hoveredClusterId === node.id;
              const healthColor = theme.health[node.healthStatus];
              const coreRadius = node.siteCount > 1 ? 6 : 4.8;

              return (
                <g
                  key={node.id}
                  transform={`translate(${node.sx}, ${node.sy})`}
                  className="cursor-pointer outline-none"
                  tabIndex={0}
                  role="button"
                  aria-label={`${node.shortLabel} (${healthStatusLabel(node.healthStatus, zh)})`}
                  onMouseEnter={() => setHoveredClusterId(node.id)}
                  onMouseLeave={() => setHoveredClusterId((prev) => (prev === node.id ? null : prev))}
                  onFocus={() => setHoveredClusterId(node.id)}
                  onBlur={() => setHoveredClusterId((prev) => (prev === node.id ? null : prev))}
                  onClick={(e) => {
                    e.stopPropagation();
                    handleClusterActivate(node);
                  }}
                  onDoubleClick={(e) => {
                    e.stopPropagation();
                    if (node.siteCount === 1 && node.sites[0]) {
                      onEnterSiteOverview(node.sites[0].site.id);
                    } else {
                      handleClusterActivate(node);
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      e.stopPropagation();
                      handleClusterActivate(node);
                    } else if (e.key === 'Escape') {
                      setSelectedClusterId(null);
                      setHoveredClusterId(null);
                      setSpiderfiedClusterId(null);
                    }
                  }}
                >
                  {/* Subtle pulse only for alerting or selected nodes */}
                  {(node.alerting || isSelected) && (
                    <circle
                      r={5}
                      fill="none"
                      stroke={node.alerting ? healthColor : theme.selectedRing}
                      strokeWidth={1.6}
                      style={{
                        animation: `nexoraNodePulse ${node.alerting ? '1.3s' : '2.0s'} ease-out ${(nodeIdx % 6) * 0.25}s infinite`,
                      }}
                    />
                  )}

                  {/* Dedicated selection / hover outer ring (visual channel independent of health fill) */}
                  {(isSelected || isHovered) && (
                    <circle
                      r={coreRadius + 5.5}
                      fill={theme.selectedRing}
                      fillOpacity={isSelected ? 0.18 : 0.1}
                      stroke={theme.selectedRing}
                      strokeWidth={isSelected ? 2.2 : 1.4}
                    />
                  )}

                  {/* Health-colored halo + core marker */}
                  <circle r={coreRadius + 2.6} fill={healthColor} fillOpacity={0.22} />
                  <circle
                    r={coreRadius}
                    fill={healthColor}
                    stroke={mapTheme === 'dark' ? '#080F1C' : '#FFFFFF'}
                    strokeWidth={1.6}
                  />

                  {/* Multi-site badge count inside larger marker when siteCount > 1 */}
                  {node.siteCount > 1 && (
                    <text
                      y={2.8}
                      textAnchor="middle"
                      fontSize={7.5}
                      fontWeight={700}
                      fill="#FFFFFF"
                      className="pointer-events-none"
                    >
                      {node.siteCount > 99 ? '99+' : node.siteCount}
                    </text>
                  )}
                </g>
              );
            })}
          </g>

          {/* Layer 6: Screen-Space Collision-Free Concise Site Labels (e.g. "北京 · 1站") */}
          <g>
            {placedSiteLabels.map(({ placed, cluster }) => {
              const isSelected = cluster.containsSelectedSite || selectedClusterId === cluster.id;
              const healthColor = theme.health[cluster.healthStatus];
              const w = placed.box.x2 - placed.box.x1;
              const h = placed.box.y2 - placed.box.y1;

              return (
                <g
                  key={placed.id}
                  transform={`translate(${placed.box.x1}, ${placed.box.y1})`}
                  className="cursor-pointer"
                  onMouseEnter={() => setHoveredClusterId(cluster.id)}
                  onMouseLeave={() => setHoveredClusterId((prev) => (prev === cluster.id ? null : prev))}
                  onClick={(e) => {
                    e.stopPropagation();
                    handleClusterActivate(cluster);
                  }}
                  onDoubleClick={(e) => {
                    e.stopPropagation();
                    if (cluster.siteCount === 1 && cluster.sites[0]) {
                      onEnterSiteOverview(cluster.sites[0].site.id);
                    } else {
                      handleClusterActivate(cluster);
                    }
                  }}
                >
                  <rect
                    width={w}
                    height={h}
                    rx={h / 2}
                    fill={isSelected ? theme.pillSelectedBg : theme.pillBg}
                    stroke={isSelected ? theme.pillSelectedBorder : theme.pillBorder}
                    strokeWidth={isSelected ? 1.5 : 1}
                  />
                  <circle
                    cx={9}
                    cy={h / 2}
                    r={3.1}
                    fill={healthColor}
                  />
                  <text
                    x={16}
                    y={h / 2 + 3.6}
                    textAnchor="start"
                    fontSize={10.5}
                    fontWeight={600}
                    fill={isSelected ? theme.pillSelectedText : theme.pillText}
                  >
                    {placed.text}
                  </text>
                </g>
              );
            })}
          </g>
        </svg>

        {/* MAP-006: Lightweight Hover / Keyboard-Focus Detail Card */}
        {hoveredCluster && !flyingTarget && (
          <div
            className="pointer-events-none absolute left-3 top-3 z-25 w-68 rounded-xl border p-3 shadow-lg backdrop-blur-md"
            style={{
              background: theme.cardBg,
              borderColor: theme.cardBorder,
              color: theme.cardTitle,
            }}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 text-xs font-bold truncate">
                  <span
                    className="h-2.5 w-2.5 shrink-0 rounded-full"
                    style={{ background: theme.health[hoveredCluster.healthStatus] }}
                  />
                  <span className="truncate">{hoveredCluster.label}</span>
                </div>
                <div className="mt-0.5 text-[10px] truncate" style={{ color: theme.cardSubtle }}>
                  {hoveredCluster.siteCount === 1
                    ? hoveredCluster.sites[0].site.site_name
                    : zh
                      ? `包含 ${hoveredCluster.siteCount} 个站点 · 点击查看列表`
                      : `${hoveredCluster.siteCount} sites · Click to pick`}
                </div>
              </div>
              <span
                className="shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-semibold"
                style={{
                  background: `${theme.health[hoveredCluster.healthStatus]}22`,
                  color: theme.health[hoveredCluster.healthStatus],
                }}
              >
                {healthStatusLabel(hoveredCluster.healthStatus, zh)}
              </span>
            </div>

            <div className="mt-2.5 grid grid-cols-2 gap-x-3 gap-y-1.5 text-[10.5px]">
              <div className="flex items-center justify-between">
                <span style={{ color: theme.cardSubtle }}>{zh ? '机柜 / 设备' : 'Racks / Dev'}</span>
                <span className="font-mono font-semibold">
                  {hoveredCluster.rackCount} / {hoveredCluster.deviceCount}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span style={{ color: theme.cardSubtle }}>{zh ? 'U位利用率' : 'U Util'}</span>
                <span className="font-mono font-semibold">
                  {hoveredCluster.totalU > 0
                    ? `${hoveredCluster.usedU}/${hoveredCluster.totalU}U (${formatUtilization(hoveredCluster.uUtilizationPct, hoveredCluster.totalU, zh)})`
                    : formatUtilization(null, 0, zh)}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span style={{ color: theme.cardSubtle }}>{zh ? '额定功率' : 'Rated Power'}</span>
                <span className="font-mono font-semibold">
                  {formatPower(hoveredCluster.ratedPowerW, zh)}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span style={{ color: theme.cardSubtle }}>{zh ? '实测功率' : 'Measured'}</span>
                <span className="font-mono font-semibold">
                  {formatPower(hoveredCluster.measuredPowerW, zh)}
                </span>
              </div>
            </div>
          </div>
        )}

        {/* Official South China Sea Islands Inset Box (南海诸岛附图) */}
        {mapScope === 'china' && (
          <div
            className="pointer-events-none absolute bottom-3 right-3 z-20 overflow-hidden rounded-lg border shadow-md backdrop-blur-sm"
            style={{
              borderColor: theme.insetBorder,
              background: theme.insetBg,
            }}
          >
            <svg
              width={southSeaInset.w}
              height={southSeaInset.h}
              viewBox={`0 0 ${southSeaInset.w} ${southSeaInset.h}`}
            >
              <rect width={southSeaInset.w} height={southSeaInset.h} fill={theme.insetBg} />
              <path
                d={southSeaInset.provincesPath}
                fill={theme.insetLand}
                stroke={theme.provinceBorder}
                strokeWidth={0.7}
              />
              <path
                d={southSeaInset.nineDashPath}
                fill={theme.nationalBorder}
                stroke={theme.nationalBorder}
                strokeWidth={1.2}
              />
              <text
                x={southSeaInset.w - 6}
                y={southSeaInset.h - 7}
                textAnchor="end"
                fontSize={9}
                fontWeight={600}
                fill={theme.insetText}
              >
                {zh ? '南海诸岛' : 'South China Sea'}
              </text>
            </svg>
          </div>
        )}

        {/* Official Map Review Notice + Live Province Hover & Cursor Coordinates */}
        <div className="pointer-events-none absolute bottom-2.5 left-3 z-20 flex flex-wrap items-center gap-1.5">
          <div
            className="rounded-md border px-2.5 py-1 text-[10px] shadow-sm backdrop-blur-sm"
            style={{
              background: theme.footerBg,
              borderColor: theme.footerBorder,
              color: theme.footerText,
            }}
          >
            {zh
              ? `底图来源：DataV.GeoAtlas 标准底图 · 审图号：${CHINA_SOURCE_META?.reviewNumber || 'GS(2024)0650'}号`
              : `Basemap: DataV.GeoAtlas Standard · ${CHINA_SOURCE_META?.reviewNumber || 'GS(2024)0650'}`}
          </div>
          {hoveredProvinceName && mapScope === 'china' && (
            <div
              className="rounded-md border px-2 py-1 text-[10px] font-semibold shadow-sm backdrop-blur-sm"
              style={{
                background: theme.footerBg,
                borderColor: theme.selectedRing,
                color: theme.cardTitle,
              }}
            >
              {hoveredProvinceName}
              {(() => {
                const st = provinceSiteStats.get(hoveredProvinceName);
                if (!st || st.siteCount === 0) return zh ? ' · 暂无站点（单击聚焦）' : ' · No sites (click to zoom)';
                return zh
                  ? ` · ${st.siteCount} 站 / ${st.rackCount} 柜（单击聚焦）`
                  : ` · ${st.siteCount} sites / ${st.rackCount} racks`;
              })()}
            </div>
          )}
          <div
            ref={cursorCoordsElRef}
            className="hidden sm:block rounded-md border px-2 py-1 font-mono text-[10px] tabular-nums shadow-sm backdrop-blur-sm transition-opacity duration-150"
            style={{
              opacity: 0,
              background: theme.footerBg,
              borderColor: theme.footerBorder,
              color: theme.footerText,
            }}
          />
        </div>

        {/* Smooth Transition HUD when explicitly clicking "进入楼栋" */}
        {flyingTarget && (
          <div className="pointer-events-none absolute inset-0 z-40 flex items-center justify-center bg-slate-900/20 backdrop-blur-[2px]">
            <div
              className="flex items-center gap-2.5 rounded-full border px-4 py-2 shadow-xl"
              style={{
                background: theme.cardBg,
                borderColor: theme.selectedRing,
                color: theme.cardTitle,
              }}
            >
              <span className="h-2.5 w-2.5 animate-ping rounded-full bg-blue-600" />
              <span className="text-xs font-bold">
                {zh ? `正在进入 ${flyingTarget.siteName}` : `Entering ${flyingTarget.siteName}`}
              </span>
              <span className="text-[11px] text-blue-500">{flyingTarget.regionLabel}</span>
            </div>
          </div>
        )}

        {/* MAP-006: Floating Single-Site Detail / Multi-Site Picker Card */}
        {selectedCluster && !showUnlocatedDrawer && !flyingTarget && (
          <div
            className="absolute right-3 top-3 z-30 w-76 max-h-[calc(100%-164px)] flex flex-col overflow-hidden rounded-xl border shadow-xl backdrop-blur-md"
            style={{
              background: theme.cardBg,
              borderColor: theme.cardBorder,
              color: theme.cardTitle,
            }}
          >
            <div
              className="flex items-center justify-between border-b px-3 py-2.5"
              style={{ borderColor: theme.cardHeaderBorder }}
            >
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 text-xs font-bold">
                  <MapPin size={13} className="text-blue-500 shrink-0" />
                  <span className="truncate">{selectedCluster.label}</span>
                  <span className="rounded-full bg-blue-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-blue-500">
                    {selectedCluster.siteCount}
                    {zh ? ' 站点' : ' sites'}
                  </span>
                </div>
                <div className="mt-0.5 text-[10px] truncate" style={{ color: theme.cardSubtle }}>
                  {zh
                    ? `${selectedCluster.rackCount} 机柜 · ${selectedCluster.deviceCount} 设备 · 实测 ${formatPower(selectedCluster.measuredPowerW, zh)}`
                    : `${selectedCluster.rackCount} racks · ${selectedCluster.deviceCount} devices · ${formatPower(selectedCluster.measuredPowerW, zh)}`}
                </div>
              </div>
              <button
                type="button"
                aria-label={zh ? '关闭' : 'Close'}
                onClick={() => {
                  setSelectedClusterId(null);
                  setSpiderfiedClusterId(null);
                }}
                className="rounded p-1 hover:bg-slate-500/15"
                style={{ color: theme.cardSubtle }}
              >
                <X size={13} />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-2 space-y-2">
              {selectedCluster.sites.map((item) => {
                const isTreeSelected = selectedSiteId === item.site.id;
                const statusColor = theme.health[item.healthStatus];
                return (
                  <div
                    key={item.site.id}
                    onClick={() => syncSiteSelectionToTree(item.site.id)}
                    className="cursor-pointer rounded-lg border p-2.5 transition-colors"
                    style={{
                      background: isTreeSelected ? theme.itemSelectedBg : theme.itemBg,
                      borderColor: isTreeSelected ? theme.itemSelectedBorder : theme.itemBorder,
                    }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span
                          className="h-2 w-2 rounded-full shrink-0"
                          style={{ background: statusColor }}
                        />
                        <span className="truncate text-xs font-bold">{item.site.site_name}</span>
                      </div>
                      <span
                        className="shrink-0 rounded-full px-1.5 py-0.5 text-[9.5px] font-semibold"
                        style={{ background: `${statusColor}22`, color: statusColor }}
                      >
                        {healthStatusLabel(item.healthStatus, zh)}
                      </span>
                    </div>

                    {item.fullAddress && (
                      <div className="mt-1 text-[10px] truncate" style={{ color: theme.cardSubtle }} title={item.fullAddress}>
                        {item.fullAddress}
                      </div>
                    )}

                    <div className="mt-2 grid grid-cols-2 gap-x-2 gap-y-1 text-[10px]">
                      <div className="flex justify-between">
                        <span style={{ color: theme.cardSubtle }}>{zh ? '机柜/设备' : 'Racks/Dev'}</span>
                        <span className="font-mono font-semibold">
                          {item.rackCount}/{item.deviceCount}
                        </span>
                      </div>
                      <div className="flex justify-between">
                        <span style={{ color: theme.cardSubtle }}>{zh ? 'U利用率' : 'U Util'}</span>
                        <span className="font-mono font-semibold">
                          {item.totalU > 0
                            ? `${item.usedU}/${item.totalU}U (${formatUtilization(item.uUtilizationPct, item.totalU, zh)})`
                            : formatUtilization(null, 0, zh)}
                        </span>
                      </div>
                      <div className="flex justify-between">
                        <span style={{ color: theme.cardSubtle }}>{zh ? '额定功率' : 'Rated'}</span>
                        <span className="font-mono font-semibold">{formatPower(item.ratedPowerW, zh)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span style={{ color: theme.cardSubtle }}>{zh ? '实测功率' : 'Measured'}</span>
                        <span className="font-mono font-semibold">{formatPower(item.measuredPowerW, zh)}</span>
                      </div>
                    </div>

                    <div className="mt-2.5 flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleEnterBuilding(item);
                        }}
                        className="inline-flex flex-1 items-center justify-center gap-1 rounded-md bg-blue-600 px-2 py-1 text-[10px] font-semibold text-white hover:bg-blue-700 transition-colors"
                      >
                        <Layers size={11} />
                        {zh ? '进入楼栋 3D/2D' : 'Enter Building'}
                      </button>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onEnterSiteOverview(item.site.id);
                        }}
                        className="inline-flex items-center justify-center gap-1 rounded-md border px-2 py-1 text-[10px] font-medium hover:border-blue-400 hover:text-blue-500 transition-colors"
                        style={{ borderColor: theme.itemBorder, color: theme.cardTitle }}
                      >
                        <Building2 size={11} />
                        {zh ? '进入机房' : 'Rooms'}
                      </button>
                      <button
                        type="button"
                        title={zh ? '在地图居中放大该站点' : 'Center & zoom to site'}
                        onClick={(e) => {
                          e.stopPropagation();
                          flyToSiteItem(item);
                        }}
                        className="inline-flex items-center justify-center rounded-md border p-1 hover:border-blue-400 hover:text-blue-500 transition-colors"
                        style={{ borderColor: theme.itemBorder, color: theme.cardTitle }}
                      >
                        <Crosshair size={11} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* MAP-006: Unlocated Sites Drawer ("待补充位置 (N)") */}
        {showUnlocatedDrawer && allUnlocatedSites.length > 0 && !flyingTarget && (
          <div
            className="absolute right-3 top-3 z-30 w-76 max-h-[calc(100%-164px)] flex flex-col overflow-hidden rounded-xl border shadow-xl backdrop-blur-md"
            style={{
              background: theme.cardBg,
              borderColor: theme.cardBorder,
              color: theme.cardTitle,
            }}
          >
            <div
              className="flex items-center justify-between border-b px-3 py-2.5"
              style={{ borderColor: theme.cardHeaderBorder }}
            >
              <div className="flex items-center gap-1.5 text-xs font-bold">
                <AlertTriangle size={13} className="text-amber-500 shrink-0" />
                <span>
                  {zh ? `待补充位置 (${allUnlocatedSites.length})` : `Unlocated Sites (${allUnlocatedSites.length})`}
                </span>
              </div>
              <button
                type="button"
                aria-label={zh ? '关闭' : 'Close'}
                onClick={() => setShowUnlocatedDrawer(false)}
                className="rounded p-1 hover:bg-slate-500/15"
                style={{ color: theme.cardSubtle }}
              >
                <X size={13} />
              </button>
            </div>
            <div className="px-3 py-1.5 text-[10px] border-b" style={{ borderColor: theme.cardHeaderBorder, color: theme.cardSubtle }}>
              {zh
                ? '以下站点缺少有效经纬度或地址，未在地图上虚构定位，请在站点管理中补充坐标。'
                : 'These sites lack valid coordinates and are intentionally excluded from map pins.'}
            </div>
            <div className="flex-1 overflow-y-auto p-2 space-y-2">
              {allUnlocatedSites.map((item) => {
                const isTreeSelected = selectedSiteId === item.site.id;
                const statusColor = theme.health[item.healthStatus];
                return (
                  <div
                    key={item.site.id}
                    onClick={() => syncSiteSelectionToTree(item.site.id)}
                    className="cursor-pointer rounded-lg border p-2.5 transition-colors"
                    style={{
                      background: isTreeSelected ? theme.itemSelectedBg : theme.itemBg,
                      borderColor: isTreeSelected ? theme.itemSelectedBorder : theme.itemBorder,
                    }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="h-2 w-2 rounded-full shrink-0" style={{ background: statusColor }} />
                        <span className="truncate text-xs font-bold">{item.site.site_name}</span>
                      </div>
                      <span className="shrink-0 rounded bg-amber-500/15 px-1.5 py-0.5 text-[9.5px] font-semibold text-amber-600 dark:text-amber-400">
                        {item.invalidExplicitCoord
                          ? zh
                            ? '坐标越界'
                            : 'Invalid Coord'
                          : zh
                            ? '缺少位置'
                            : 'No Location'}
                      </span>
                    </div>
                    <div className="mt-1 text-[10px]" style={{ color: theme.cardSubtle }}>
                      {item.rackCount} {zh ? '柜' : 'racks'} · {item.deviceCount} {zh ? '设备' : 'dev'}
                    </div>
                    <div className="mt-2 flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onEnterSiteBuilding(item.site.id);
                        }}
                        className="inline-flex flex-1 items-center justify-center gap-1 rounded-md bg-blue-600 px-2 py-1 text-[10px] font-semibold text-white hover:bg-blue-700"
                      >
                        <Layers size={11} />
                        {zh ? '进入楼栋 3D/2D' : 'Enter Building'}
                      </button>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onEnterSiteOverview(item.site.id);
                        }}
                        className="inline-flex items-center justify-center gap-1 rounded-md border px-2 py-1 text-[10px] font-medium hover:border-blue-400 hover:text-blue-500"
                        style={{ borderColor: theme.itemBorder, color: theme.cardTitle }}
                      >
                        <Building2 size={11} />
                        {zh ? '立面总览' : 'Overview'}
                      </button>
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
