import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import * as d3 from 'd3';
import { snapshotPositions, restorePositions, type TopologyPositionSnapshot } from '../utils/topologyPositionHistory';
import { authHeaders } from '../api/http';
import {
  buildTopologyExportFilename,
  downloadTopologySvgBlob,
  prepareTopologySvgExport,
  releaseTemporaryCanvas,
  renderTopologySvgToPngDataUrl,
  triggerTopologyFileDownload,
} from '../utils/topologyExport';
import { buildTopologyGraphLinks, getTopologyLinkEvidenceDash } from '../utils/topologyGraphLinks';
import { buildFoldedChainPositions, buildRingGroupPositions, repairTopologyLayout } from '../utils/topologyLayout';
import {
  buildTopologyRoleLayeredPositions,
  isTopologyWirelessController,
  topologyDeviceRole,
  TOPOLOGY_SITE_SIDE_PADDING,
  TOPOLOGY_WIRELESS_CONTROL_HALF_WIDTH,
} from '../utils/topologyRoleLayout';
import {
  estimateTopologyTextWidth,
  fitTopologyLabelText,
  topologyLabelSpacing,
  resolveTopologyDeviceLabelPlacements,
  resolveTopologyPortLabelPlacements,
  wrapTopologyLabelLines,
  type TopologyLabelRect,
} from '../utils/topologyLabelLayout';
import { canonicalTopologyRole, topologyRoleLabel } from '../domain/topologyRoles';
import {
  getBuiltInTopologyIconUrl,
  getTopologyDeviceIconType,
  getTopologyIconDimensions,
  isSafeLocalTopologyIconUrl,
  resolveTopologyIconErrorFallback,
} from '../domain/topologyDeviceIcons';
import { useTopologyIcons } from '../hooks/useTopologyIcons';
import TopologyIconLibrary from './TopologyIconLibrary';
import type { TopologyDeviceScope } from '../utils/topologyDevices';
import {
  formatTopologyLinkLoadLabel,
  formatTopologyLinkUtilization,
  getTopologyLinkLoadState,
  getTopologyLinkLoadTier,
  getTopologyLinkSemanticLegendItems,
  getTopologyLinkUtilization,
  getTopologyLinkVisualSemantics,
  TOPOLOGY_LINK_DOWN_COLOR,
  TOPOLOGY_LINK_LOAD_TIERS,
} from '../utils/topologyLinkLoad';
import {
  getTopologyLodTierLabel,
  resolveTopologyLodTier,
  shouldShowTopologyLinkPorts,
  type TopologyLodTier,
} from '../utils/topologyLod';
import { useIsMobile } from '../hooks/useIsMobile';
import { MobileBottomSheet } from './ui/MobileBottomSheet';

export const TOPOLOGY_CANVAS_EDGE_THRESHOLD = 150;
export const TOPOLOGY_SHARED_ICON_DEFS_THRESHOLD = 1000;
export const TOPOLOGY_ZOOM_SETTLE_DEBOUNCE_MS = 220;

const SVG_NS = 'http://www.w3.org/2000/svg';
let topologyIconSceneCounter = 0;
const MAX_DRAG_BACKDROP_PIXELS = 2_097_152;
const LOCAL_LABEL_SOLVE_CAP = 256;
const FOOTPRINT_GRID_CELL = 256;
const STABLE_LINK_COLLATOR = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
const SIMPLE_SORT_COLLATOR = new Intl.Collator(undefined);
const MINIMAP_PANEL = { width: 188, height: 132 } as const;

const getTopologyAccountScopeKey = (): string => {
  if (typeof window === 'undefined') return '';
  try {
    const token = localStorage.getItem('netops_token');
    if (!token) return '';
    let h = 2166136261;
    for (let i = 0; i < token.length; i += 1) {
      h ^= token.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return `.u${(h >>> 0).toString(36)}`;
  } catch {
    return '';
  }
};

const computeTopologyStructuralSignature = (devices: Device[], links: Link[]): string => {
  let h1 = 2166136261;
  let h2 = 0x811c9dc5 ^ 0x9e3779b9;
  const mix = (s: string) => {
    for (let i = 0; i < s.length; i += 1) {
      const c = s.charCodeAt(i);
      h1 ^= c; h1 = Math.imul(h1, 16777619);
      h2 = Math.imul(h2 ^ (c + i), 2246822519);
    }
    h1 ^= 0x1f; h1 = Math.imul(h1, 16777619);
  };
  mix(`D:${devices.length}`);
  for (let i = 0; i < devices.length; i += 1) {
    const d = devices[i];
    mix(`${d.id}|${d.hostname || ''}|${d.role || ''}|${d.role_identity || ''}|${d.device_category || ''}|${d.site_id || ''}|${d.site || ''}|${d.is_unmanaged ? 1 : 0}|${d.platform || ''}`);
  }
  mix(`L:${links.length}`);
  for (let i = 0; i < links.length; i += 1) {
    const l = links[i];
    mix(`${l.link_key || l.id || ''}|${l.source_device_id}|${l.target_device_id}|${l.source_port || l.source_port_normalized || ''}|${l.target_port || l.target_port_normalized || ''}|${l.link_kind || ''}|${l.relation_type || l.semantic_relation || ''}|${l.evidence_status || ''}|${l.inferred ? 1 : 0}|${l.is_unmanaged ? 1 : 0}|${l.source_aggregation_name || ''}|${l.target_aggregation_name || ''}|${l.member_count || 0}`);
  }
  return `${devices.length}:${links.length}:${(h1 >>> 0).toString(36)}:${(h2 >>> 0).toString(36)}`;
};

const computeTopologySiteScopeKey = (devices: Device[], layoutScope: string): string => {
  const siteIds = new Set<string>();
  for (let i = 0; i < devices.length; i += 1) {
    siteIds.add(String(devices[i].site_id || devices[i].site || '').trim() || 'unassigned');
    if (siteIds.size > 4) return `${layoutScope}:multi:${siteIds.size}`;
  }
  return `${layoutScope}:${Array.from(siteIds).sort().join(',')}`;
};

/**
 * Clip a 2D line segment (x1,y1)->(x2,y2) to an axis-aligned rectangle via Liang-Barsky.
 * Returns [cx1, cy1, cx2, cy2, u0, u1] with u0,u1 in [0,1] along the original segment
 * (preserving exact dash phase), or null when completely outside.
 */
export const clipSegmentToRect = (
  x1: number, y1: number, x2: number, y2: number,
  minX: number, minY: number, maxX: number, maxY: number,
): [number, number, number, number, number, number] | null => {
  const dx = x2 - x1;
  const dy = y2 - y1;
  let t0 = 0;
  let t1 = 1;
  const clip = (p: number, q: number): boolean => {
    if (p === 0) return q >= 0;
    const r = q / p;
    if (p < 0) {
      if (r > t1) return false;
      if (r > t0) t0 = r;
    } else {
      if (r < t0) return false;
      if (r < t1) t1 = r;
    }
    return true;
  };
  if (
    clip(-dx, x1 - minX)
    && clip(dx, maxX - x1)
    && clip(-dy, y1 - minY)
    && clip(dy, maxY - y1)
  ) {
    return [x1 + t0 * dx, y1 + t0 * dy, x1 + t1 * dx, y1 + t1 * dy, t0, t1];
  }
  return null;
};

interface Device {
  id: string; hostname: string; ip_address: string; status: string; role: string;
  role_identity?: string; device_category?: string; platform?: string; model?: string; vendor?: string;
  cpu_usage?: number; memory_usage?: number; uptime?: string; site?: string; site_id?: string;
  site_country?: string; site_state_province?: string; site_city?: string; site_district?: string;
  region?: string; floor?: string; rack_id?: string; rack?: string; rack_code?: string; rack_name?: string;
  rack_floor?: string; rack_room?: string; rack_row?: string; health_status?: string;
  open_alert_count?: number; critical_open_alerts?: number; is_unmanaged?: boolean; topology_node_id?: string;
  topology_collection_status?: string; topology_collection_error_code?: string;
  topology_collection_error_message?: string; topology_collection_method?: string;
  topology_collection_protocol_results?: Partial<Record<'snmp' | 'ssh', { status: string; detail?: string }>>;
}

interface TopologyCollectionEvidence {
  state?: 'complete' | 'failed' | 'collecting' | 'expired' | 'unknown' | string;
  completed_at?: string | null;
  protocol_results?: Partial<Record<'snmp' | 'ssh', { status?: string; detail?: string }>>;
}

interface Link {
  id?: string; link_key?: string; source_device_id: string; target_device_id: string;
  source?: any; target?: any; source_port?: string; target_port?: string; inferred?: boolean;
  source_hostname?: string; target_hostname?: string; source_port_normalized?: string; target_port_normalized?: string;
  discovery_source?: string; discovery_sources?: string[];
  operational_state?: 'up' | 'degraded' | 'down' | 'stale' | 'unknown';
  source_interface_snapshot?: unknown; target_interface_snapshot?: unknown; bandwidth_mbps?: number | null;
  link_kind?: 'physical' | 'aggregation' | string; source_aggregation_name?: string; target_aggregation_name?: string;
  aggregation_protocol?: string; member_count?: number; active_member_count?: number;
  aggregation_bandwidth_mbps?: number | null; members?: Array<Record<string, unknown>>;
  evidence_count?: number; is_unmanaged?: boolean; grouped_link_count?: number;
  relation_type?: string; semantic_relation?: string; existence_confidence?: number; semantic_confidence?: number;
  manual_confirmed?: boolean | number; is_manual?: boolean | number;
  evidence_status?: 'bidirectional_confirmed' | 'single_sided_evidence' | 'neighbor_mismatch' | 'stale' | 'unknown' | 'not_applicable' | string;
  evidence_directions?: Array<{ source_device_id?: string; target_device_id?: string; source_port?: string; target_port?: string; collection_sources?: string[] }>;
  source_collection_evidence?: TopologyCollectionEvidence; target_collection_evidence?: TopologyCollectionEvidence;
}

export interface TopologyContextMenuPosition {
  x: number;
  y: number;
}

export interface TopologyImpactHighlight {
  targetIds: string[];
  directAdjacentIds: string[];
  potentialImpactIds: string[];
  alternatePathIds: string[];
  insufficientEvidenceIds: string[];
  affectedEdgeKeys?: string[];
}

export interface TopologyPathHighlight {
  hopDeviceIds: string[];
  hopEdgeKeys?: string[];
  complete?: boolean;
  stopReason?: string | null;
}

interface TopologyGraphProps {
  layoutScope?: TopologyDeviceScope; onDeviceOrderChange?: (ids: string[]) => void;
  devices: Device[]; links: Link[]; language?: string; initialDevicesPerRow?: number;
  fullscreenTargetRef?: React.RefObject<HTMLDivElement | null>; topologyIcons?: ReturnType<typeof useTopologyIcons>;
  onNodeClick?: (device: Device) => void; onClearSelection?: () => void; onOpenWorkspace?: (device: Device) => void;
  selectedNodeId?: string | null; selectedLinkKey?: string | null; onLinkClick?: (link: Link) => void;
  canvasEdgeThreshold?: number;
  smartDetailMode?: boolean;
  searchFocusedNodeId?: string | null;
  onDeviceContextMenu?: (device: Device, position: TopologyContextMenuPosition) => void;
  impactHighlight?: TopologyImpactHighlight | null;
  pathHighlight?: TopologyPathHighlight | null;
}

type LinkColorMode = 'bandwidth' | 'load';
type TopologyLayoutMode = 'hierarchy' | 'horizontal' | 'force' | 'radial';
type PortLabelMode = 'auto' | 'visible' | 'hidden';
type LayoutNode = Device & { x: number; y: number; iconUrl?: string; positionedManually?: boolean };
type PersistedTopologyLayout = {
  schema?: string;
  rowLayout?: 'adaptive';
  positions?: Record<string, { x: number; y: number }>;
  manualPositions?: Record<string, { x: number; y: number }>;
  transform?: { x: number; y: number; k: number };
  layoutMode?: 'free';
  displayMode?: TopologyLayoutMode;
  routingMode?: 'straight' | 'orthogonal';
  devicesPerRow?: number;
};
type TopologyLayoutSnapshot = Pick<PersistedTopologyLayout, 'transform'> & {
  positions: TopologyPositionSnapshot;
  manualPositions: TopologyPositionSnapshot;
  devicesPerRow: number;
};
type MinimapSnapshot = {
  nodes: Array<{ id: string; x: number; y: number; fill: string; selected: boolean }>;
  links: Array<{ id: string; sourceX: number; sourceY: number; targetX: number; targetY: number; color: string; width: number }>;
  viewport: { x: number; y: number; width: number; height: number };
  bounds: { minX: number; minY: number; scale: number; offsetX: number; offsetY: number; width: number; height: number };
  panel: { width: number; height: number };
  sceneRevision: number;
};

const FONT_SANS = '"Segoe UI Variable Text", "Microsoft YaHei UI", "PingFang SC", "Noto Sans SC", sans-serif';
const GRID_SIZE = 16, DEFAULT_DEVICES_PER_ROW = 8, COMPACT_DEVICES_PER_ROW = 6, DENSE_TOPOLOGY_DEVICE_COUNT = 32;
const BACKBONE_ROLES = new Set(['core', 'distribution', 'router', 'firewall', 'wireless_controller']);
const TOPOLOGY_LAYOUT_STORAGE_KEY = 'nexora.topology.layout.v8', TOPOLOGY_LAYOUT_SCHEMA = 'topology-role-hierarchy-v8';
const TB_BTN = 'rounded-xl border border-slate-200 px-2.5 py-2 text-[10px] font-bold text-slate-600 transition-all hover:border-cyan-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50';

const BANDWIDTH_TIERS = [
  { key: '10m', label: '10M', color: '#f97316', width: 2.1, min: 0 }, { key: '100m', label: '100M', color: '#eab308', width: 2.3, min: 100 },
  { key: '1g', label: '1G', color: '#22c55e', width: 2.5, min: 1_000 }, { key: '10g', label: '10G', color: '#0ea5e9', width: 2.9, min: 10_000 },
  { key: '40g', label: '40G', color: '#8b5cf6', width: 3.4, min: 40_000 }, { key: '80g', label: '80G', color: '#ec4899', width: 3.8, min: 80_000 },
  { key: '100g', label: '100G', color: '#db2777', width: 4.2, min: 100_000 }, { key: '200g', label: '200G+', color: '#4338ca', width: 4.7, min: 200_000 },
  { key: 'unknown', label: '未知', color: '#64748b', width: 1.8, min: -1 },
] as const;

const getBandwidthTier = (bandwidthMbps?: number | null) => {
  const speed = Number(bandwidthMbps);
  if (!Number.isFinite(speed) || speed <= 0) return BANDWIDTH_TIERS[8];
  for (let i = 7; i >= 0; i -= 1) if (speed >= BANDWIDTH_TIERS[i].min) return BANDWIDTH_TIERS[i];
  return BANDWIDTH_TIERS[0];
};

const formatTopologyUptime = (v?: string) => {
  const raw = String(v || '').trim();
  if (!raw) return '-';
  const m = raw.match(/^(?:(\d+)\s*days?,?\s*)?(\d+):(\d{1,2}):(\d{1,2})(?:\.\d+)?$/i);
  if (!m) return raw.replace(/(\d{1,2}:\d{1,2}:\d{1,2})\.\d+$/, '$1');
  const units = [
    Number(m[1]) > 0 ? `${Number(m[1])}天` : '',
    Number(m[2]) > 0 ? `${Number(m[2])}小时` : '',
    Number(m[3]) > 0 ? `${Number(m[3])}分` : '',
    Number(m[4]) > 0 ? `${Number(m[4])}秒` : '',
  ].filter(Boolean);
  return units.join('') || '0秒';
};

const getFullInterfaceLabel = (v?: string) => { const label = String(v || '').replace(/\s+interface\s*$/i, '').trim(); return /^port-\d+$/i.test(label) ? '' : label; };

const clearHoverTimer = (ref: React.MutableRefObject<number | null>) => { if (ref.current !== null) { window.clearTimeout(ref.current); ref.current = null; } };
const matchPrefix = (value: string, rules: Array<[RegExp, string]>) => {
  for (const [rx, prefix] of rules) { const m = value.match(rx); if (m) return `${prefix}${value.slice(m[0].length)}`; }
  return value;
};
const IFACE_ABBREV: Array<[RegExp, string]> = [
  [/^Ten-GigabitEthernet/i, 'XGE'], [/^Forty-?Gig(?:E|abitEthernet)/i, 'FGE'], [/^Hundred-?Gig(?:E|abitEthernet)/i, 'HGE'],
  [/^TenGig(?:E|abitEthernet)/i, 'Te'], [/^XGigabitEthernet/i, 'XGE'], [/^GigabitEthernet/i, 'GE'], [/^FastEthernet/i, 'Fa'], [/^Ethernet/i, 'Et'],
  [/^Route-?Aggregation/i, 'RAGG'], [/^(?:Bridge|Link)-?Aggregation/i, 'BAGG'], [/^Eth-?Trunk/i, 'Eth-Trunk'], [/^Port-?channel/i, 'Po'],
  [/^Bundle-?Ether/i, 'BE'], [/^AggregatePort/i, 'Ag'], [/^Aggregated-Ethernet/i, 'ae'],
];
const abbreviateInterface = (v?: string) => { const c = getFullInterfaceLabel(v).replace(/\s+/g, ''); return c ? matchPrefix(c, IFACE_ABBREV) : ''; };
const IFACE_NORM: Array<[RegExp, string]> = [
  [/^et(?=\d)/, 'eth'], [/^e(?=\d)/, 'eth'], [/^ge(?=\d)/, 'gi'], [/^gigabitethernet/, 'gi'], [/^ethernet/, 'eth'],
  [/^(?:bridge|link)-?aggregation/, 'bagg'], [/^route-?aggregation/, 'ragg'], [/^eth-?trunk/, 'eth-trunk'], [/^port-?channel/, 'po'],
  [/^bundle-?ether/, 'be'], [/^aggregateport/, 'ag'], [/^aggregated-ethernet/, 'ae'],
];
const normalizeGraphInterface = (v?: string) => {
  const raw = String(v || '').trim().toLowerCase().replace(/\binterface\b/g, '').replace(/\s+/g, '').replace(/interface$/, '');
  return raw ? matchPrefix(raw, IFACE_NORM) : '';
};

const getLinkEndpointLabel = (item: any, side: 'source' | 'target') => {
  if (String(item?.link_kind || '').toLowerCase() === 'aggregation') {
    const agg = side === 'source' ? item.source_aggregation_name : item.target_aggregation_name;
    if (agg) return getFullInterfaceLabel(agg);
  }
  return getFullInterfaceLabel(side === 'source' ? item?.source_port || item?.source_port_normalized : item?.target_port || item?.target_port_normalized);
};

const isRealAggregationLink = (item: any) => String(item?.link_kind || '').toLowerCase() === 'aggregation' && Boolean(
  String(item?.source_aggregation_name || '').trim() || String(item?.target_aggregation_name || '').trim()
  || Number(item?.member_count || 0) > 0 || (Array.isArray(item?.members) && item.members.length > 0),
);

const inferInterfaceBandwidthMbps = (v?: string) => {
  const n = String(v || '').replace(/\s+/g, '').toLowerCase();
  if (/^(?:hundredgig|hundred-gigabitethernet|100ge|hu)/i.test(n)) return 100_000;
  if (/^(?:fortygig|forty-gigabitethernet|40ge|fo|fge)/i.test(n)) return 40_000;
  if (/^(?:tengig|ten-gigabitethernet|10ge|te|xge)/i.test(n)) return 10_000;
  if (/^(?:gigabitethernet|gig|ge)/i.test(n)) return 1_000;
  if (/^(?:fastethernet|fa)/i.test(n)) return 100;
  return 0;
};

const getAggregationMemberBandwidthMbps = (item: any) => {
  const members = Array.isArray(item?.members) ? item.members : [];
  const memberSpeeds = members.map((m: any) => {
    const sp = [m?.source, m?.target].map((ep: any) => Number(ep?.speed_mbps || ep?.bandwidth_mbps || 0) || inferInterfaceBandwidthMbps(ep?.name || ep?.normalized)).filter((s) => s > 0);
    return sp.length ? Math.min(...sp) : 0;
  }).filter((s: number) => s > 0);
  if (memberSpeeds.length) return Math.min(...memberSpeeds);
  const total = Number(item?.aggregation_bandwidth_mbps || item?.bandwidth_mbps || 0);
  const count = Number(item?.member_count || members.length || 0);
  return total > 0 && count > 0 ? total / count : total;
};

const getLinkDisplayBandwidthMbps = (item: any) => isRealAggregationLink(item) ? getAggregationMemberBandwidthMbps(item) : Number(item?.bandwidth_mbps || 0);
const normalizeTopologyRelationType = (item: any) => String(item?.relation_type || item?.semantic_relation || '').trim().toUpperCase() || 'PHYSICAL';

const RELATION_STYLES: Record<string, { color: string; width: number }> = {
  HIERARCHICAL: { color: '#2563eb', width: 2.8 }, PEER: { color: '#7c3aed', width: 2.6 }, HA: { color: '#dc2626', width: 2.8 }, HA_PEER: { color: '#dc2626', width: 2.8 },
  STACK: { color: '#be123c', width: 2.8 }, IRF: { color: '#be123c', width: 2.8 }, CSS: { color: '#be123c', width: 2.8 }, VC: { color: '#be123c', width: 2.8 },
  MLAG_PEER: { color: '#be123c', width: 2.8 }, VPC_PEER: { color: '#be123c', width: 2.8 }, L2_NEIGHBOR: { color: '#d97706', width: 2.5 }, STP: { color: '#d97706', width: 2.5 },
  L3_NEIGHBOR: { color: '#0891b2', width: 2.5 }, ROUTING: { color: '#0891b2', width: 2.5 }, WAN: { color: '#db2777', width: 2.8 }, INTER_SITE: { color: '#db2777', width: 2.8 },
  CONTROL: { color: '#16a34a', width: 2.5 }, TUNNEL: { color: '#9333ea', width: 2.8 }, OOB: { color: '#64748b', width: 2.5 }, UNKNOWN: { color: '#64748b', width: 2.2 },
};

const IMPACT_CATEGORY_STYLES = {
  target: { color: '#dc2626', r: 38, strokeWidth: 3.5, dashArray: '' },
  direct_adjacent: { color: '#ea580c', r: 36, strokeWidth: 3, dashArray: '' },
  potential_impact: { color: '#d97706', r: 35, strokeWidth: 2.5, dashArray: '6,3' },
  alternate_path: { color: '#059669', r: 35, strokeWidth: 2.5, dashArray: '10,3' },
  insufficient_evidence: { color: '#6366f1', r: 35, strokeWidth: 2.5, dashArray: '2,3' },
} as const;

type ImpactCategoryKey = keyof typeof IMPACT_CATEGORY_STYLES;

const getTopologyLinkStyle = (item: any, colorMode: LinkColorMode = 'bandwidth') => {
  const relationType = normalizeTopologyRelationType(item);
  const semantic = getTopologyLinkVisualSemantics(item);
  if (semantic.isDown) {
    return {
      relationType,
      color: TOPOLOGY_LINK_DOWN_COLOR,
      width: 3 + semantic.strokeWidthBonus,
      semantic,
    };
  }
  if (item?.is_unmanaged) {
    return { relationType: 'UNMANAGED', color: '#94a3b8', width: 2.2, semantic };
  }
  if (relationType === 'PHYSICAL') {
    const color = colorMode === 'load'
      ? semantic.loadState.color
      : getBandwidthTier(getLinkDisplayBandwidthMbps(item)).color;
    return { relationType, color, width: 3 + semantic.strokeWidthBonus, semantic };
  }
  const relStyle = RELATION_STYLES[relationType] || RELATION_STYLES.UNKNOWN;
  return {
    relationType,
    color: relStyle.color,
    width: relStyle.width + semantic.strokeWidthBonus,
    semantic,
  };
};

const getTopologyLinkDash = (item: any) => {
  const sem = getTopologyLinkVisualSemantics(item);
  return sem.isDown ? sem.dashArray : getTopologyLinkEvidenceDash(item);
};

const getTopologyEvidenceLabel = (item: any, language = 'zh') => {
  const zh = !String(language || '').toLowerCase().startsWith('en');
  if (String(item?.operational_state || '').trim().toLowerCase() === 'down') {
    return zh ? '链路中断' : 'Link down';
  }
  if (item?.inferred) return zh ? '推断链路' : 'Inferred';
  const s = String(item?.evidence_status || '').trim().toLowerCase();
  if (s === 'bidirectional_confirmed') return zh ? '双向确认' : 'Bidirectional confirmed';
  if (s === 'not_applicable') return zh ? '不适用' : 'N/A';
  return zh ? '单向确认' : 'One-sided confirmed';
};

const ROLE_TONES: Record<string, { color: string; soft: string; label?: string }> = {
  core: { color: '#1d4ed8', soft: '#eff6ff' }, distribution: { color: '#0f766e', soft: '#effaf8' }, access: { color: '#0369a1', soft: '#f2f8fc' },
  wireless_ap: { color: '#6d28d9', soft: '#f8f5ff' }, wireless_controller: { color: '#6d28d9', soft: '#f8f5ff' },
  firewall: { color: '#b91c1c', soft: 'rgba(185,28,28,0.14)', label: '防火墙' }, router: { color: '#c2410c', soft: 'rgba(194,65,12,0.14)', label: '路由器' },
  waf: { color: '#be123c', soft: 'rgba(190,18,60,0.14)', label: 'WAF' }, vpn_gateway: { color: '#0f766e', soft: 'rgba(15,118,110,0.14)', label: 'VPN 网关' },
  load_balancer: { color: '#7c3aed', soft: 'rgba(124,58,237,0.14)', label: '负载均衡' }, server: { color: '#15803d', soft: 'rgba(21,128,61,0.14)', label: '服务器' },
};

const getLayerTone = (d: Device) => {
  if (d.is_unmanaged) return { color: '#64748b', soft: 'rgba(100,116,139,0.14)', label: '未匹配到 CMDB' };
  const cands = [d.role_identity, d.role, d.device_category];
  const roleKey = cands.map((v) => canonicalTopologyRole(v)).find((v) => v && v !== 'unknown') || canonicalTopologyRole(cands[0]);
  const roleLabel = roleKey ? topologyRoleLabel(roleKey, 'zh') : '';
  if (roleLabel) {
    const t = ROLE_TONES[roleKey] || { color: '#475569', soft: 'rgba(71,85,105,0.12)' };
    return { color: t.color, soft: t.soft, label: roleLabel };
  }
  const kind = getTopologyDeviceIconType(d);
  const t = ROLE_TONES[kind];
  return t ? { color: t.color, soft: t.soft, label: t.label || '设备' } : { color: '#475569', soft: 'rgba(71,85,105,0.12)', label: '设备' };
};

const buildLayerSummary = (devices: Device[]) => {
  const m = new Map<string, { label: string; color: string; count: number }>();
  devices.forEach((d) => { const t = getLayerTone(d); const cur = m.get(t.label); if (cur) cur.count += 1; else m.set(t.label, { label: t.label, color: t.color, count: 1 }); });
  return Array.from(m.values()).sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
};

const getSiteKey = (site?: string) => String(site || '').trim() || '未分配站点';

const getNodeTone = (d: Device) => {
  if (d.is_unmanaged) return { fill: '#94a3b8', stroke: '#64748b' };
  if (d.status === 'offline') return { fill: '#ef4444', stroke: '#b91c1c' };
  if (d.health_status === 'critical' || (d.critical_open_alerts || 0) > 0) return { fill: '#f97316', stroke: '#c2410c' };
  if (d.health_status === 'warning' || (d.open_alert_count || 0) > 0 || d.status === 'pending') return { fill: '#f59e0b', stroke: '#b45309' };
  return { fill: '#10b981', stroke: '#047857' };
};

const getDeviceStatusColor = (d: Device) => d.status === 'unknown' ? '#94a3b8' : getNodeTone(d).fill;
const getDeviceStatusLabel = (d: Device) => {
  if (d.is_unmanaged) return '未匹配到 CMDB';
  if (d.status === 'offline') return '离线';
  if (d.health_status === 'critical' || (d.critical_open_alerts || 0) > 0) return '严重告警';
  if (d.health_status === 'warning' || (d.open_alert_count || 0) > 0 || d.status === 'pending') return '预警';
  return d.status === 'unknown' ? '状态未知' : '在线';
};

const hasTopologyCollectionAnomaly = (d: Device) => {
  const s = String(d.topology_collection_status || '').toLowerCase();
  const pr = d.topology_collection_protocol_results || {};
  return ['failed', 'partial', 'not_configured'].includes(s)
    || (['snmp', 'ssh'] as const).some((p) => ['failed', 'partial', 'error'].includes(String(pr[p]?.status || '').toLowerCase()));
};

const COLLECTION_LABELS: Record<string, string> = { failed: '失败', error: '失败', partial: '部分异常', not_configured: '未配置', no_neighbors: '无邻居', not_attempted: '未尝试', success: '成功', };
const topologyCollectionStatusLabel = (s?: string) => COLLECTION_LABELS[String(s || 'unknown').toLowerCase()] || String(s || 'unknown').toLowerCase();

const topologyCollectionTooltip = (d: Device) => {
  const details = (['snmp', 'ssh'] as const).flatMap((p) => {
    const r = d.topology_collection_protocol_results?.[p];
    return r ? [`${p.toUpperCase()} ${topologyCollectionStatusLabel(r.status)}${r.detail ? `：${r.detail}` : ''}`] : [];
  });
  return [`拓扑采集${topologyCollectionStatusLabel(d.topology_collection_status)}`, ...details, d.topology_collection_error_code, d.topology_collection_error_message].filter(Boolean).join(' · ');
};

const HOSTNAME_MEASURE_FONT = `800 12.5px ${FONT_SANS}`;
const HOSTNAME_LINE_STEP = 12.5 * 1.1;
const HOSTNAME_WIDTH_CACHE = new Map<string, number>();
const HOSTNAME_WIDTH_CACHE_MAX = 20_000;

const createHostnameMeasureContext = (): { ctx: CanvasRenderingContext2D; lineHeight: number } | null => {
  if (typeof document === 'undefined') return null;
  try {
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');
    if (ctx && typeof ctx.measureText === 'function') {
      ctx.font = HOSTNAME_MEASURE_FONT;
      const probe = ctx.measureText('SW-0');
      if (probe && Number.isFinite(probe.width) && probe.width > 0) {
        const metrics = probe as TextMetrics & { fontBoundingBoxAscent?: number; fontBoundingBoxDescent?: number };
        const ascent = metrics.fontBoundingBoxAscent ?? metrics.actualBoundingBoxAscent ?? 11;
        const descent = metrics.fontBoundingBoxDescent ?? metrics.actualBoundingBoxDescent ?? 4.5;
        const measuredH = ascent + descent;
        const lineHeight = Number.isFinite(measuredH) && measuredH >= 12 && measuredH <= 22 ? measuredH : 15.5;
        return { ctx, lineHeight };
      }
    }
  } catch { /* jsdom */ }
  return null;
};

/**
 * Deterministic Canvas 2D measurement for device hostname SVG labels matching
 * `800 12.5px FONT_SANS` and `dominant-baseline="middle"` at y=7.5.
 * Avoids synchronous 10k-node `el.getBBox()` layout thrashing on dense graphs.
 */
export const measureTopologyHostnameBox = (
  lines: string[] | undefined,
  measureEnv?: { ctx: CanvasRenderingContext2D; lineHeight: number } | null,
): { x: number; y: number; width: number; height: number } => {
  if (!lines || lines.length === 0) return { x: -24, y: -6, width: 48, height: 14 };
  const env = measureEnv === undefined ? createHostnameMeasureContext() : measureEnv;
  let maxWidth = 0;
  if (env) {
    const { ctx } = env;
    if (ctx.font !== HOSTNAME_MEASURE_FONT) ctx.font = HOSTNAME_MEASURE_FONT;
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      let w = HOSTNAME_WIDTH_CACHE.get(line);
      if (w === undefined) {
        w = ctx.measureText(line).width;
        if (HOSTNAME_WIDTH_CACHE.size >= HOSTNAME_WIDTH_CACHE_MAX) HOSTNAME_WIDTH_CACHE.clear();
        HOSTNAME_WIDTH_CACHE.set(line, w);
      }
      if (w > maxWidth) maxWidth = w;
    }
  } else {
    for (let i = 0; i < lines.length; i += 1) {
      const w = estimateTopologyTextWidth(lines[i], true);
      if (w > maxWidth) maxWidth = w;
    }
  }
  const width = Math.max(1, maxWidth);
  const lineHeight = env ? env.lineHeight : 15.5;
  const height = lineHeight + Math.max(0, lines.length - 1) * HOSTNAME_LINE_STEP;
  return { x: -width / 2, y: 7.5 - height / 2, width, height };
};

const getStableLinkSortKey = (l: any) => {
  const sId = String(l.source_device_id || '');
  const tId = String(l.target_device_id || '');
  const sPort = normalizeGraphInterface(l.source_port || l.source_port_normalized);
  const tPort = normalizeGraphInterface(l.target_port || l.target_port_normalized);
  return SIMPLE_SORT_COLLATOR.compare(sId, tId) <= 0
    ? `${sId}::${sPort}::${tId}::${tPort}`
    : `${tId}::${tPort}::${sId}::${sPort}`;
};

const snapCoord = (v: number) => Math.round(v / GRID_SIZE) * GRID_SIZE;
const snapPosMap = (p: Record<string, { x: number; y: number }>) => Object.fromEntries(Object.entries(p).map(([id, pos]) => [id, { x: snapCoord(pos.x), y: snapCoord(pos.y) }]));
const clonePositions = (p: Record<string, { x: number; y: number }>) => Object.fromEntries(Object.entries(p).map(([id, pos]) => [id, { x: pos.x, y: pos.y }]));
const cloneTransform = (t: d3.ZoomTransform | null | undefined) => (t ? { x: t.x, y: t.y, k: t.k } : undefined);
const positionsEqual = (a: Record<string, { x: number; y: number }>, b: Record<string, { x: number; y: number }>) => {
  const ak = Object.keys(a);
  return ak.length === Object.keys(b).length && ak.every((id) => a[id]?.x === b[id]?.x && a[id]?.y === b[id]?.y);
};
const appendPillText = (
  parent: d3.Selection<SVGGElement, unknown, null, undefined>,
  opts: { x: number; y: number; w: number; h: number; rx?: number; text: string; fontSize: number; fill?: string; stroke?: string; cls?: string },
) => {
  const grp = parent.append('g').attr('transform', `translate(${opts.x},${opts.y})`);
  if (opts.cls) grp.attr('class', opts.cls);
  grp.append('rect').attr('x', -opts.w / 2).attr('y', -opts.h / 2).attr('width', opts.w).attr('height', opts.h).attr('rx', opts.rx ?? 8).attr('fill', opts.fill ?? '#eef6fa').attr('stroke', opts.stroke ?? '#cbd5e1');
  grp.append('text').attr('text-anchor', 'middle').attr('dominant-baseline', 'middle').attr('fill', '#334155').attr('font-family', FONT_SANS).attr('font-size', opts.fontSize).attr('font-weight', 600).text(opts.text);
  return grp;
};
const clampPosition = (v: number, min: number, max: number) => Math.max(min, Math.min(max, v));
const readDevicesPerRow = (v: number | undefined, fb: number) => v !== undefined && Number.isSafeInteger(v) && v > 0 ? v : fb;
const estimateTextWidth = (v: string) => estimateTopologyTextWidth(v, false);

const buildSeedPositions = (devices: Device[], width: number, height: number) => {
  const siteMap = new Map<string, { key: string; label: string; count: number; devices: Device[] }>();
  devices.forEach((d) => {
    const key = getSiteKey(d.site_id || d.site);
    const cur = siteMap.get(key) || { key, label: String(d.site || '').trim() || '未分配站点', count: 0, devices: [] };
    cur.count += 1;
    cur.devices.push(d);
    siteMap.set(key, cur);
  });
  const sites = Array.from(siteMap.values()).sort((a, b) => a.key === '未分配站点' ? 1 : b.key === '未分配站点' ? -1 : a.label.localeCompare(b.label), );
  const margin = Math.min(110, width * 0.12);
  const usable = Math.max(width - margin * 2, 0);
  const siteAnchors = sites.map((s, i) => ({
    key: s.key, label: s.label, count: s.count,
    x: sites.length <= 1 ? width / 2 : margin + (usable * i) / Math.max(sites.length - 1, 1),
  }));
  const positions: Record<string, { x: number; y: number }> = {};
  const spacing = Math.min(82, Math.max(54, width / Math.max(devices.length, 8)));
  sites.forEach((s, i) => {
    const ax = siteAnchors[i].x;
    const cols = Math.max(1, Math.ceil(Math.sqrt(s.devices.length)));
    const rows = Math.max(1, Math.ceil(s.devices.length / cols));
    s.devices.forEach((d, idx) => {
      positions[d.id] = {x: ax + ((idx % cols) - (cols - 1) / 2) * spacing, y: height * 0.52 + (Math.floor(idx / cols) - (rows - 1) / 2) * spacing,};
    });
  });
  return { positions, siteAnchors };
};

const getLinearChainOrder = (devices: Device[], links: Link[]) => {
  if (devices.length < 2) return null;
  const byId = new Map(devices.map((d) => [d.id, d])), pairs = new Map<string, any>();
  buildTopologyGraphLinks(devices.map((d) => ({ ...d, x: 0, y: 0 })), links).filter((l: any) => l.source_device_id !== l.target_device_id)
    .forEach((l: any) => { const k = [String(l.source_device_id), String(l.target_device_id)].sort().join('::'); if (!pairs.has(k)) pairs.set(k, l); });
  if (pairs.size !== devices.length - 1) return null;
  const adj = new Map<string, Set<string>>(devices.map((d) => [d.id, new Set()]));
  pairs.forEach((l: any) => { adj.get(l.source_device_id)?.add(l.target_device_id); adj.get(l.target_device_id)?.add(l.source_device_id); });
  if ([...adj.values()].some((n) => n.size > 2)) return null;
  const sortIds = (a: string, b: string) => String(byId.get(a)?.hostname || a).localeCompare(String(byId.get(b)?.hostname || b));
  const endpoints = [...adj.entries()].filter(([, n]) => n.size === 1).map(([id]) => id).sort(sortIds);
  if (endpoints.length !== 2) return null;
  const order: string[] = [], visited = new Set<string>();
  for (let prev: string | null = null, cur: string | null = endpoints[0]; cur && !visited.has(cur);) {
    order.push(cur); visited.add(cur);
    const next = [...(adj.get(cur) || [])].filter((c) => c !== prev && !visited.has(c)).sort(sortIds)[0] || null;
    prev = cur; cur = next;
  }
  return order.length === devices.length ? order : null;
};

const buildHorizontalRowPositions = (ids: string[], width: number, height: number) => {
  const spacing = ids.length > 1 ? Math.min(Math.max(250, width * 0.28), Math.max(120, (width * 0.88) / (ids.length - 1))) : 0;
  const startX = Math.max(48, (width - spacing * Math.max(ids.length - 1, 0)) / 2);
  const y = clampPosition(height * 0.42, 56, Math.max(56, height - 56));
  return Object.fromEntries(ids.map((id, i) => [id, { x: clampPosition(startX + i * spacing, 48, Math.max(48, width - 48)), y }]));
};

const buildRadialPositions = (devices: Device[], width: number, height: number) => {
  if (!devices.length) return null;
  const r = Math.max(90, Math.min(width, height) * 0.28);
  const ordered = [...devices].sort((a, b) => a.hostname.localeCompare(b.hostname));
  return Object.fromEntries(ordered.map((d, i) => {
    const a = -Math.PI / 2 + (2 * Math.PI * i) / Math.max(ordered.length, 1);
    return [d.id, { x: clampPosition(width / 2 + Math.cos(a) * r, 72, Math.max(72, width - 72)), y: clampPosition(height / 2 + Math.sin(a) * r, 82, Math.max(82, height - 82)) }];
  }));
};

const resolveHierarchyLayoutBudget = (deviceCount: number, width: number, devicesPerRow: number) => {
  if (deviceCount <= 24) return { layoutWidth: width, rowCap: devicesPerRow };
  const rowCap = devicesPerRow < DEFAULT_DEVICES_PER_ROW
    ? devicesPerRow
    : Math.min(20, Math.max(devicesPerRow, Math.ceil(Math.sqrt(deviceCount * 1.6))));
  const layoutWidth = Math.max(width, Math.min(4400, rowCap * 150 + 260));
  return { layoutWidth, rowCap };
};

const calculateAutoLayoutPositions = (devices: Device[], links: Link[], width: number, height: number, layoutMode: TopologyLayoutMode = 'hierarchy', devicesPerRow = DEFAULT_DEVICES_PER_ROW) => {
  if (layoutMode === 'radial') return buildRadialPositions(devices, width, height) || {};
  if (layoutMode === 'horizontal') {
    const order = getLinearChainOrder(devices, links) || [...devices].sort((a, b) => a.hostname.localeCompare(b.hostname)).map((d) => d.id);
    return buildHorizontalRowPositions(order, width, height);
  }
  if (layoutMode === 'hierarchy') {
    const { layoutWidth, rowCap } = resolveHierarchyLayoutBudget(devices.length, width, devicesPerRow);
    const layered = buildTopologyRoleLayeredPositions(devices, layoutWidth, height, links, rowCap);
    if (layered) return layered;
    const chain = getLinearChainOrder(devices, links);
    if (chain) return buildFoldedChainPositions(chain, width, height);
  }
  const { positions: seeded } = buildSeedPositions(devices, width, height);
  const nodes: LayoutNode[] = devices.map((d) => ({ ...d, x: seeded[d.id]?.x ?? width / 2, y: seeded[d.id]?.y ?? height / 2 }));
  const graphLinks = buildTopologyGraphLinks(nodes, links);
  if (nodes.length > 1) {
    const sim = d3.forceSimulation(nodes as any)
      .force('link', d3.forceLink(graphLinks as any).id((n: any) => n.id).distance((l: any) => l.inferred ? 140 : 112).strength((l: any) => l.inferred ? 0.22 : 0.84))
      .force('charge', d3.forceManyBody().strength((n: any) => n.is_unmanaged ? -300 : -680))
      .force('collide', d3.forceCollide().radius((n: any) => n.is_unmanaged ? 42 : 56))
      .force('x', d3.forceX((n: any) => seeded[n.id]?.x ?? width / 2).strength(0.5))
      .force('y', d3.forceY((n: any) => seeded[n.id]?.y ?? height / 2).strength(0.76))
      .stop();
    const ticks = Math.max(140, Math.min(320, nodes.length * 22));
    for (let i = 0; i < ticks; i += 1) sim.tick();
    sim.stop();
  }
  const repaired = repairTopologyLayout(nodes, graphLinks, { minX: 48, maxX: Math.max(48, width - 48), minY: 56, maxY: Math.max(56, height - 56), nodeRadius: 44, edgeGap: 18 });
  return Object.fromEntries(nodes.map((n) => [n.id, {
    x: clampPosition(repaired[n.id]?.x ?? n.x ?? width / 2, 48, Math.max(48, width - 48)),
    y: clampPosition(repaired[n.id]?.y ?? n.y ?? height / 2, 56, Math.max(56, height - 56)),
  }]));
};

const readPersistedLayout = (key: string): PersistedTopologyLayout => {
  if (typeof window === 'undefined') return {};
  try { const p = JSON.parse(localStorage.getItem(key) || 'null'); return p && typeof p === 'object' ? p : {}; } catch { return {}; }
};
const writePersistedLayout = (key: string, layout: PersistedTopologyLayout) => {
  if (typeof window === 'undefined') return false;
  try { localStorage.setItem(key, JSON.stringify(layout)); return true; } catch { return false; }
};

const createDefaultTransform = (width: number, height: number, nodes?: { x: number; y: number }[], fitAll = false, labelBounds: TopologyLabelRect[] = []) => {
  if (!nodes?.length) return d3.zoomIdentity.translate(Math.max(width * 0.08, 44), Math.max(height * 0.08, 36)).scale(0.9);
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  nodes.forEach((n) => { minX = Math.min(minX, n.x - 64); maxX = Math.max(maxX, n.x + 64); minY = Math.min(minY, n.y - 64); maxY = Math.max(maxY, n.y + 64); });
  labelBounds.forEach((l) => { minX = Math.min(minX, l.x - l.width / 2); maxX = Math.max(maxX, l.x + l.width / 2); minY = Math.min(minY, l.y - l.height / 2); maxY = Math.max(maxY, l.y + l.height / 2); });
  const dx = Math.max(1, maxX - minX);
  const dy = Math.max(1, maxY - minY);
  const minScale = fitAll ? 0 : nodes.length <= 12 ? 0.78 : nodes.length <= 25 ? 0.62 : 0.42;
  const scale = Math.max(minScale, Math.min(Math.min((width * 0.92) / dx, Math.max(120, height * 0.92) / dy), 1.35));
  return d3.zoomIdentity.translate(width / 2 - ((minX + maxX) / 2) * scale, height / 2 - ((minY + maxY) / 2) * scale).scale(scale);
};

const clampMinimapViewportRect = (
  rawX: number, rawY: number, rawW: number, rawH: number, panelW: number, panelH: number,
) => {
  const minW = 14, minH = 12;
  const x1 = clampPosition(rawX, 1, Math.max(1, panelW - minW));
  const y1 = clampPosition(rawY, 1, Math.max(1, panelH - minH));
  const x2 = clampPosition(rawX + rawW, Math.min(panelW - 1, x1 + minW), panelW - 1);
  const y2 = clampPosition(rawY + rawH, Math.min(panelH - 1, y1 + minH), panelH - 1);
  return { x: x1, y: y1, width: Math.max(minW, x2 - x1), height: Math.max(minH, y2 - y1) };
};

export const computeRoutePoints = (
  source: { x: number; y: number; id?: string },
  target: { x: number; y: number; id?: string },
  offset: number,
  routingMode: 'straight' | 'orthogonal',
): Array<[number, number]> => {
  const dx = target.x - source.x, dy = target.y - source.y, dist = Math.max(1, Math.hypot(dx, dy));
  // Canonicalize parallel normal orientation so opposite-direction links (A->B and B->A)
  // fan cleanly apart instead of multiplying opposite offsets by opposite normals.
  const reverseNormal = source.id !== undefined && target.id !== undefined
    ? String(source.id) > String(target.id)
    : (dx < 0 || (dx === 0 && dy < 0));
  const signedOffset = reverseNormal ? -offset : offset;
  const px = (-dy / dist) * signedOffset, py = (dx / dist) * signedOffset;
  const sx = source.x + px, sy = source.y + py, tx = target.x + px, ty = target.y + py;
  if (routingMode === 'straight' || Math.abs(dy) <= 20 || Math.abs(dx) <= 20) return [[sx, sy], [tx, ty]];
  return Math.abs(dy) >= Math.abs(dx) ? [[sx, sy], [sx, (sy + ty) / 2], [tx, (sy + ty) / 2], [tx, ty]] : [[sx, sy], [(sx + tx) / 2, sy], [(sx + tx) / 2, ty], [tx, ty]];
};
const pointsToSvgPath = (pts: Array<[number, number]>) => pts.map(([x, y], i) => `${i === 0 ? 'M' : 'L'} ${x} ${y}`).join(' ');
const distToSegment = (px: number, py: number, x1: number, y1: number, x2: number, y2: number) => {
  const dx = x2 - x1, dy = y2 - y1, lenSq = dx * dx + dy * dy;
  const t = lenSq > 0 ? Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / lenSq)) : 0;
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
};

const drawCanvasRoundedRect = (ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) => {
  const rad = Math.min(r, w / 2, h / 2);
  ctx.beginPath(); ctx.moveTo(x + rad, y);
  ctx.lineTo(x + w - rad, y); ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
  ctx.lineTo(x + w, y + h - rad); ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
  ctx.lineTo(x + rad, y + h); ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
  ctx.lineTo(x, y + rad); ctx.quadraticCurveTo(x, y, x + rad, y);
  ctx.closePath();
};

const buildMinimapBounds = (nodes: any[]) => {
  const panel = MINIMAP_PANEL;
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (let i = 0; i < nodes.length; i += 1) {
    const x = Number(nodes[i].x || 0), y = Number(nodes[i].y || 0);
    if (x < minX) minX = x; if (x > maxX) maxX = x;
    if (y < minY) minY = y; if (y > maxY) maxY = y;
  }
  minX -= 70; maxX += 70; minY -= 70; maxY += 70;
  const cw = Math.max(maxX - minX, 1), ch = Math.max(maxY - minY, 1);
  const scale = Math.min((panel.width - 28) / cw, (panel.height - 28) / ch);
  const offsetX = (panel.width - cw * scale) / 2, offsetY = (panel.height - ch * scale) / 2;
  return { minX, minY, scale, offsetX, offsetY, width: cw, height: ch, panel };
};

const buildMinimapSnapshot = (
  nodes: any[], links: any[], transform: d3.ZoomTransform, vw: number, vh: number,
  selectedNodeId?: string | null, colorMode: LinkColorMode = 'bandwidth', sceneRevision = 0,
): MinimapSnapshot | null => {
  if (!nodes.length || !vw || !vh) return null;
  const { minX, minY, scale, offsetX, offsetY, width: cw, height: ch, panel } = buildMinimapBounds(nodes);
  const mx = (v: number) => offsetX + (v - minX) * scale, my = (v: number) => offsetY + (v - minY) * scale;
  const viewport = clampMinimapViewportRect(
    mx(-transform.x / transform.k),
    my(-transform.y / transform.k),
    (vw / transform.k) * scale,
    (vh / transform.k) * scale,
    panel.width,
    panel.height,
  );
  // For large graphs, render links/nodes onto the lightweight minimap <canvas> instead of 19k React SVG elements
  const useCanvasMinimap = nodes.length > 200;
  return {
    nodes: useCanvasMinimap ? [] : nodes.map((n) => ({ id: n.id, x: mx(n.x || 0), y: my(n.y || 0), fill: getNodeTone(n).fill, selected: n.id === selectedNodeId })),
    links: useCanvasMinimap ? [] : links.map((l, i) => ({ id: String(l.link_key || l.id || i), sourceX: mx(l.source.x || 0), sourceY: my(l.source.y || 0), targetX: mx(l.target.x || 0), targetY: my(l.target.y || 0), color: getTopologyLinkStyle(l, colorMode).color, width: 2.5 })),
    viewport,
    bounds: { minX, minY, scale, offsetX, offsetY, width: cw, height: ch },
    panel,
    sceneRevision,
  };
};

interface InteractiveSceneHandle {
  nodes: LayoutNode[];
  d3Links: any[];
  activeDeviceIds: Set<string>;
  neighborMap: Map<string, Set<string>>;
  useCanvasEdges: boolean;
  gridBg: d3.Selection<SVGRectElement, unknown, null, undefined>;
  node: d3.Selection<SVGGElement, LayoutNode, any, unknown>;
  linkLayer: d3.Selection<SVGGElement, unknown, null, undefined>;
  link: d3.Selection<SVGPathElement, any, SVGGElement, unknown> | null;
  linkHitArea: d3.Selection<SVGPathElement, any, SVGGElement, unknown> | null;
  crossingGuide: d3.Selection<SVGGElement, unknown, null, undefined>;
  applyInteractiveStyles: (hoverDeviceId?: string | null) => void;
  applyOverlays: () => void;
  syncSmartDetailMode: () => void;
  redrawCanvasEdges: () => void;
  refreshIcons: (getUrl: (d: Device) => string | undefined) => void;
  applyTelemetryPatch: (nextDevices: Device[], nextLinks: Link[], nextColorMode: LinkColorMode) => void;
  applyInPlaceHistoryRestore: (
    nextPositions: Record<string, { x: number; y: number }>,
    nextManualPositions: Record<string, { x: number; y: number }>,
    nextTransform: d3.ZoomTransform | null,
  ) => boolean;
  paintMinimapCanvas: (canvas: HTMLCanvasElement | null) => void;
  injectExportEdges: () => () => void;
  syncMinimap: (transform?: d3.ZoomTransform) => void;
}

const TopologyGraph: React.FC<TopologyGraphProps> = ({
  devices, links, language, initialDevicesPerRow, fullscreenTargetRef, topologyIcons,
  onNodeClick, onClearSelection, onOpenWorkspace, selectedNodeId, selectedLinkKey,
  onLinkClick, onDeviceOrderChange, layoutScope = 'all', canvasEdgeThreshold = TOPOLOGY_CANVAS_EDGE_THRESHOLD,
  smartDetailMode = false, searchFocusedNodeId = null, onDeviceContextMenu,
  impactHighlight = null, pathHighlight = null,
}) => {
  const syncFullLayout = layoutScope === 'all';
  const isMobile = useIsMobile();
  const baseLayoutStorageKey = syncFullLayout ? TOPOLOGY_LAYOUT_STORAGE_KEY : `${TOPOLOGY_LAYOUT_STORAGE_KEY}.${layoutScope}`;
  const accountScopeSuffix = getTopologyAccountScopeKey();
  const layoutStorageKey = accountScopeSuffix ? `${baseLayoutStorageKey}${accountScopeSuffix}` : baseLayoutStorageKey;
  const graphLanguage = language || (typeof document !== 'undefined' ? document.documentElement.lang : 'zh');
  const graphZh = !String(graphLanguage || '').toLowerCase().startsWith('en');
  const svgRef = useRef<SVGSVGElement>(null);
  const motionRef = useRef<HTMLDivElement>(null);
  const edgeCanvasRef = useRef<HTMLCanvasElement>(null);
  const minimapCanvasRef = useRef<HTMLCanvasElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const graphViewportRef = useRef<HTMLDivElement>(null);
  const sceneRef = useRef<InteractiveSceneHandle | null>(null);
  const devicesRef = useRef(devices); devicesRef.current = devices;
  const linksRef = useRef(links); linksRef.current = links;
  const structuralSignature = useMemo(() => computeTopologyStructuralSignature(devices, links), [devices, links]);
  const siteScopeKey = useMemo(() => computeTopologySiteScopeKey(devices, layoutScope), [devices, layoutScope]);
  const prevSiteScopeKeyRef = useRef(siteScopeKey);
  const exportAbortRef = useRef<AbortController | null>(null);
  // Stable callback refs so parent re-renders NEVER trigger structural SVG rebuilds
  const onNodeClickRef = useRef(onNodeClick); onNodeClickRef.current = onNodeClick;
  const onClearSelectionRef = useRef(onClearSelection); onClearSelectionRef.current = onClearSelection;
  const onLinkClickRef = useRef(onLinkClick); onLinkClickRef.current = onLinkClick;
  const onDeviceOrderChangeRef = useRef(onDeviceOrderChange); onDeviceOrderChangeRef.current = onDeviceOrderChange;
  const onDeviceContextMenuRef = useRef(onDeviceContextMenu); onDeviceContextMenuRef.current = onDeviceContextMenu;
  const persistedPositionsRef = useRef<Record<string, { x: number; y: number }>>({});
  const manualPositionsRef = useRef<Record<string, { x: number; y: number }>>({});
  const deviceLabelBoundsRef = useRef<TopologyLabelRect[]>([]), siteFrameBoundsRef = useRef<TopologyLabelRect[]>([]);
  const zoomBehaviorRef = useRef<d3.ZoomBehavior<HTMLDivElement, unknown> | null>(null);
  const zoomHostRef = useRef<d3.Selection<HTMLDivElement, unknown, null, undefined> | null>(null);
  const zoomTransformRef = useRef<d3.ZoomTransform | null>(null), refitOnRenderRef = useRef(false), userInteractedZoomRef = useRef(false);
  const persistTimerRef = useRef<number | null>(null), localPersistTimerRef = useRef<number | null>(null), suppressPersistRef = useRef(false);
  const pendingLocalLayoutRef = useRef<{ key: string; layout: PersistedTopologyLayout } | null>(null);
  const dragStateRef = useRef<{ id: string | null; moved: boolean }>({ id: null, moved: false });
  const spacePressedRef = useRef(false), shiftPressedRef = useRef(false), boxSelectModeRef = useRef(false), gridSnapRef = useRef(true);
  const dragBeforePositionsRef = useRef<Record<string, { x: number; y: number }> | null>(null);
  const dragGroupRef = useRef<{ primaryId: string; ids: string[]; initialPositions: Record<string, { x: number; y: number }> } | null>(null);
  const layoutHistoryRef = useRef<TopologyLayoutSnapshot[]>([]), layoutHistoryIndexRef = useRef(-1);
  const hydrationCompleteRef = useRef(false);
  const [viewport, setViewport] = useState({ width: 0, height: 0 });
  const [zoomPercent, setZoomPercent] = useState(90);
  const [layoutVersion, setLayoutVersion] = useState(0);
  const [minimapSnapshot, setMinimapSnapshot] = useState<MinimapSnapshot | null>(null);
  const minimapSceneRevRef = useRef(0);
  const [minimapOpen, setMinimapOpen] = useState(false);
  const minimapOpenRef = useRef(minimapOpen);
  minimapOpenRef.current = minimapOpen;
  const [selectedNodeIds, setSelectedNodeIds] = useState<string[]>(selectedNodeId ? [selectedNodeId] : []);
  const [gridSnapEnabled, setGridSnapEnabled] = useState(true);
  const [spacePanActive, setSpacePanActive] = useState(false);
  const [boxSelectMode, setBoxSelectMode] = useState(false);
  const [layoutEditMode, setLayoutEditMode] = useState(false);
  const [layoutMode, setLayoutMode] = useState<TopologyLayoutMode>('hierarchy');
  const denseTopology = devices.length > DENSE_TOPOLOGY_DEVICE_COUNT;
  const useCanvasEdges = devices.length > canvasEdgeThreshold;
  const defaultDevicesPerRow = readDevicesPerRow(initialDevicesPerRow, DEFAULT_DEVICES_PER_ROW);
  const [devicesPerRow, setDevicesPerRow] = useState(defaultDevicesPerRow);
  const [showAllLinksOverride, setShowAllLinksOverride] = useState<boolean | null>(null);
  const [linkColorMode, setLinkColorMode] = useState<LinkColorMode>('bandwidth');
  const showAllLinks = showAllLinksOverride ?? !denseTopology;
  const [layoutHydrating, setLayoutHydrating] = useState(true);
  const [layoutSaveStatus, setLayoutSaveStatus] = useState<'saving' | 'saved' | 'browser' | 'sync-failed' | 'failed' | null>(null);
  const [routingMode] = useState<'straight' | 'orthogonal'>('straight');
  const [portLabelMode, setPortLabelMode] = useState<PortLabelMode>('auto');
  const [historyState, setHistoryState] = useState({ canUndo: false, canRedo: false });
  const [hoveredDeviceId, setHoveredDeviceId] = useState<string | null>(null);
  const [iconLibraryTarget, setIconLibraryTarget] = useState<'catalog' | Device | null>(null);
  const [hoveredLinkId, setHoveredLinkId] = useState<string | null>(null);
  const [linkLoadTooltip, setLinkLoadTooltip] = useState<{ x: number; y: number; load: number | null; detail?: string; title?: string; members?: string[]; isDown?: boolean } | null>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [activeLodTier, setActiveLodTier] = useState<TopologyLodTier>('mid');
  const lodTierRef = useRef<TopologyLodTier>('mid');
  const hoverHideTimerRef = useRef<number | null>(null);
  const hoverFocusIdRef = useRef<string | null>(null);
  const selectedNodeIdsKey = selectedNodeIds.join('|');
  // Refs synced for O(1) imperative access without structural rebuilds
  const interactiveStateRef = useRef({
    selectedNodeIds, selectedNodeId: selectedNodeId ?? null, selectedLinkKey: selectedLinkKey ?? null,
    hoveredLinkId, portLabelMode, showAllLinks, linkColorMode,
    smartDetailMode, searchFocusedNodeId: searchFocusedNodeId ?? null,
    impactHighlight, pathHighlight,
  });
  interactiveStateRef.current = {
    selectedNodeIds, selectedNodeId: selectedNodeId ?? null, selectedLinkKey: selectedLinkKey ?? null,
    hoveredLinkId, portLabelMode, showAllLinks, linkColorMode,
    smartDetailMode, searchFocusedNodeId: searchFocusedNodeId ?? null,
    impactHighlight, pathHighlight,
  };
  const localTopologyIcons = useTopologyIcons(devices, !topologyIcons);
  const { catalog: iconCatalog, reload: reloadIcons, iconUrl } = topologyIcons ?? localTopologyIcons;
  const iconUrlRef = useRef(iconUrl);
  useLayoutEffect(() => {
    iconUrlRef.current = iconUrl;
    sceneRef.current?.refreshIcons(iconUrl);
  }, [iconUrl]);
  const hoveredDevice = useMemo(() => devices.find((d) => d.id === hoveredDeviceId) || null, [devices, hoveredDeviceId]);
  const hiddenBackboneLinkCount = useMemo(() => {
    const devById = new Map(devices.map((d) => [d.id, d]));
    return links.reduce((count, l) => {
      const s = devById.get(l.source_device_id);
      const t = devById.get(l.target_device_id);
      if (!s || !t) return count;
      return BACKBONE_ROLES.has(topologyDeviceRole(s)) && BACKBONE_ROLES.has(topologyDeviceRole(t)) ? count : count + 1;
    }, 0);
  }, [devices, links]);
  const hoveredDeviceNeighborCount = useMemo(() => {
    if (!hoveredDeviceId) return 0;
    const neighbors = new Set<string>();
    links.forEach((l) => {
      if (l.source_device_id === hoveredDeviceId && l.target_device_id && l.target_device_id !== hoveredDeviceId) neighbors.add(l.target_device_id);
      if (l.target_device_id === hoveredDeviceId && l.source_device_id && l.source_device_id !== hoveredDeviceId) neighbors.add(l.source_device_id);
    });
    return neighbors.size;
  }, [hoveredDeviceId, links]);
  const clearHoverHideTimer = () => clearHoverTimer(hoverHideTimerRef);
  const scheduleHoverCardHide = () => {
    clearHoverHideTimer();
    hoverHideTimerRef.current = window.setTimeout(() => {
      hoverFocusIdRef.current = null;
      sceneRef.current?.applyInteractiveStyles(null);
      setHoveredLinkId(null);
      setLinkLoadTooltip(null);
      hoverHideTimerRef.current = null;
    }, 180);
  };
  const clearDeviceHoverFocus = () => { if (!hoverFocusIdRef.current) return; hoverFocusIdRef.current = null; sceneRef.current?.applyInteractiveStyles(null); };
  const closeDeviceDetailAndClear = (clearSelection = true) => {
    clearHoverHideTimer();
    clearDeviceHoverFocus();
    setHoveredDeviceId(null);
    if (clearSelection) {
      setSelectedNodeIds([]);
      onClearSelectionRef.current?.();
    }
  };
  const updateDeviceHoverFocus = (device: Device) => {
    if (dragStateRef.current.id) return;
    clearHoverHideTimer();
    if (hoverFocusIdRef.current !== device.id) { hoverFocusIdRef.current = device.id; sceneRef.current?.applyInteractiveStyles(device.id); }
    setHoveredLinkId(null); setLinkLoadTooltip(null);
  };
  const updateHoverCard = (_event: any, device: Device) => {
    if (!graphViewportRef.current) return;
    clearHoverHideTimer();
    hoverFocusIdRef.current = device.id; sceneRef.current?.applyInteractiveStyles(device.id); setHoveredDeviceId(device.id); setHoveredLinkId(null); setLinkLoadTooltip(null);
  };
  const updateLinkHoverFocus = (event: PointerEvent | MouseEvent, link: Link) => {
    if (dragStateRef.current.id) return;
    clearHoverHideTimer();
    clearDeviceHoverFocus();
    const nextKey = link.link_key || link.id || '';
    setHoveredLinkId((cur) => (cur === nextKey ? cur : nextKey));
    const vp = graphViewportRef.current;
    if (!vp) { setLinkLoadTooltip(null); return; }
    const bounds = vp.getBoundingClientRect();
    const px = event.clientX - bounds.left, py = event.clientY - bounds.top;
    const isLoadPhysical = interactiveStateRef.current.linkColorMode === 'load' && normalizeTopologyRelationType(link) === 'PHYSICAL';
    const showCanvasInfo = useCanvasEdges && !isLoadPhysical;
    if (!isLoadPhysical && !showCanvasInfo) {
      setLinkLoadTooltip(null);
      return;
    }
    const loadState = getTopologyLinkLoadState(link);
    const load = isLoadPhysical ? loadState.utilization : null;
    const isDown = loadState.kind === 'down';
    const detail = isLoadPhysical && load === null
      ? (loadState.kind === 'down'
        ? (graphZh ? '链路中断（非 0% 负载）' : 'Link down (not 0% load)')
        : loadState.kind === 'stale'
          ? (graphZh ? '链路陈旧（无有效采样）' : 'Link stale (no fresh sample)')
          : (!link.source_interface_snapshot && !link.target_interface_snapshot
            ? (graphZh ? '两端均无端口遥测（未知，非 0%）' : 'No port telemetry (unknown, not 0%)')
            : (graphZh ? '端口无有效利用率（未知，非 0%）' : 'No valid utilization (unknown, not 0%)')))
      : undefined;
    let title: string | undefined;
    let members: string[] | undefined;
    if (useCanvasEdges) {
      const src = getLinkEndpointLabel(link, 'source') || '-';
      const tgt = getLinkEndpointLabel(link, 'target') || '-';
      const bw = getBandwidthTier(getLinkDisplayBandwidthMbps(link)).label;
      const ev = getTopologyEvidenceLabel(link, graphLanguage);
      if (isRealAggregationLink(link)) {
        const rawMembers = Array.isArray(link.members) ? link.members : [];
        const proto = String(link.aggregation_protocol || 'LAG').trim() || 'LAG';
        const activeCount = Number(link.active_member_count || 0);
        const totalCount = Number(link.member_count || rawMembers.length);
        title = `${src} ↔ ${tgt} · ${proto} · ${bw} · ${activeCount}/${totalCount} ${graphZh ? '个成员' : 'members'} · ${ev}`;
        members = rawMembers.slice(0, 6).map((m: any) =>
          `${getFullInterfaceLabel(m?.source?.name || m?.source?.normalized) || '-'} ↔ ${getFullInterfaceLabel(m?.target?.name || m?.target?.normalized) || '-'}`,
        );
      } else {
        title = `${src} ↔ ${tgt} · ${bw} · ${ev}`;
      }
    }
    setLinkLoadTooltip({
      x: Math.max(8, Math.min(px + 12, bounds.width - 220)),
      y: Math.max(8, py >= 56 ? py - 48 : py + 14),
      load,
      detail,
      title,
      members,
      isDown,
    });
  };
  useEffect(() => { setLinkLoadTooltip(null); }, [links, linkColorMode]);
  const prevSelectedNodeIdRef = useRef(selectedNodeId);
  useEffect(() => {
    const prev = prevSelectedNodeIdRef.current;
    prevSelectedNodeIdRef.current = selectedNodeId;
    if (prev === selectedNodeId) return;
    setSelectedNodeIds(selectedNodeId ? [selectedNodeId] : []);
    if (!selectedNodeId) setHoveredDeviceId(null);
  }, [selectedNodeId]);
  useEffect(() => { gridSnapRef.current = gridSnapEnabled; }, [gridSnapEnabled]);
  useEffect(() => { boxSelectModeRef.current = boxSelectMode; }, [boxSelectMode]);
  const refreshHistoryState = () => setHistoryState({
    canUndo: layoutHistoryIndexRef.current > 0,
    canRedo: layoutHistoryIndexRef.current >= 0 && layoutHistoryIndexRef.current < layoutHistoryRef.current.length - 1,
  });
  const recordLayoutHistory = (
    before: NonNullable<PersistedTopologyLayout['positions']>, after: NonNullable<PersistedTopologyLayout['positions']>,
    opts: { nextDevicesPerRow?: number; nextTransform?: d3.ZoomTransform | null; nextManualPositions?: NonNullable<PersistedTopologyLayout['manualPositions']>; changedIds?: string[] } = {},
  ) => {
    const nextDpr = opts.nextDevicesPerRow ?? devicesPerRow, nextManual = opts.nextManualPositions ?? manualPositionsRef.current;
    const hasPosChange = opts.changedIds?.length
      ? opts.changedIds.some((id) =>
        before[id]?.x !== after[id]?.x || before[id]?.y !== after[id]?.y
        || manualPositionsRef.current[id]?.x !== nextManual[id]?.x || manualPositionsRef.current[id]?.y !== nextManual[id]?.y)
      : (!positionsEqual(before, after) || !positionsEqual(manualPositionsRef.current, nextManual));
    if (devicesPerRow === nextDpr && !hasPosChange) return;
    if (layoutHistoryIndexRef.current < 0) {
      layoutHistoryRef.current = [{ positions: snapshotPositions(before), manualPositions: snapshotPositions(manualPositionsRef.current), transform: cloneTransform(zoomTransformRef.current), devicesPerRow }];
      layoutHistoryIndexRef.current = 0;
    }
    const history = layoutHistoryRef.current;
    history.length = layoutHistoryIndexRef.current + 1;
    const prior = history[layoutHistoryIndexRef.current];
    history.push({
      positions: snapshotPositions(after, prior.positions),
      manualPositions: snapshotPositions(nextManual, prior.manualPositions),
      transform: cloneTransform(opts.nextTransform ?? zoomTransformRef.current),
      devicesPerRow: nextDpr,
    });
    layoutHistoryIndexRef.current += 1; refreshHistoryState();
  };
  const syncLayoutToBackend = async (layout: PersistedTopologyLayout): Promise<boolean | null> => {
    try {
      const headers = authHeaders(true) as Record<string, string>;
      return headers.Authorization ? (await fetch('/api/topology/layout', { method: 'PUT', headers, body: JSON.stringify({ layout }) })).ok : null;
    } catch { return false; }
  };
  const flushPendingLocalLayout = () => {
    if (localPersistTimerRef.current !== null) {
      window.clearTimeout(localPersistTimerRef.current);
      localPersistTimerRef.current = null;
    }
    const pending = pendingLocalLayoutRef.current;
    if (pending) {
      pendingLocalLayoutRef.current = null;
      writePersistedLayout(pending.key, pending.layout);
    }
  };
  const persistCurrentLayout = (displayMode: TopologyLayoutMode = layoutMode, nextRouting = routingMode, nextDpr = devicesPerRow, immediate = false) => {
    if (!hydrationCompleteRef.current) return;
    const layout: PersistedTopologyLayout = {
      schema: TOPOLOGY_LAYOUT_SCHEMA, rowLayout: 'adaptive', positions: persistedPositionsRef.current, manualPositions: manualPositionsRef.current,
      transform: cloneTransform(zoomTransformRef.current), layoutMode: 'free', displayMode, routingMode: nextRouting, devicesPerRow: nextDpr,
    };
    let localSaved = true;
    if (immediate || devices.length < 1000) {
      if (localPersistTimerRef.current !== null) { window.clearTimeout(localPersistTimerRef.current); localPersistTimerRef.current = null; }
      pendingLocalLayoutRef.current = null;
      localSaved = writePersistedLayout(layoutStorageKey, layout);
    } else {
      pendingLocalLayoutRef.current = { key: layoutStorageKey, layout };
      if (localPersistTimerRef.current !== null) window.clearTimeout(localPersistTimerRef.current);
      localPersistTimerRef.current = window.setTimeout(() => {
        localPersistTimerRef.current = null;
        const p = pendingLocalLayoutRef.current;
        if (p) { pendingLocalLayoutRef.current = null; writePersistedLayout(p.key, p.layout); }
      }, 0);
    }
    if (!syncFullLayout) return { localSaved };
    if (persistTimerRef.current) window.clearTimeout(persistTimerRef.current);
    if (immediate) return { localSaved, remoteSave: syncLayoutToBackend(layout) };
    persistTimerRef.current = window.setTimeout(() => { void syncLayoutToBackend(layout); }, 240);
  };
  const stepLayoutHistory = (delta: -1 | 1) => {
    const nextIdx = layoutHistoryIndexRef.current + delta;
    if (nextIdx < 0 || nextIdx >= layoutHistoryRef.current.length || (delta === 1 && layoutHistoryIndexRef.current < 0)) return;
    layoutHistoryIndexRef.current = nextIdx;
    const s = layoutHistoryRef.current[nextIdx];
    if (!s) return;
    const nextPositions = restorePositions(s.positions);
    const nextManual = restorePositions(s.manualPositions);
    const nextTransform = s.transform ? d3.zoomIdentity.translate(s.transform.x, s.transform.y).scale(s.transform.k) : null;
    persistedPositionsRef.current = nextPositions;
    manualPositionsRef.current = nextManual;
    zoomTransformRef.current = nextTransform;
    const sameDpr = s.devicesPerRow === devicesPerRow;
    if (!sameDpr) setDevicesPerRow(s.devicesPerRow);
    persistCurrentLayout(layoutMode, routingMode, s.devicesPerRow);
    refreshHistoryState();
    if (sameDpr && sceneRef.current?.applyInPlaceHistoryRestore(nextPositions, nextManual, nextTransform)) {
      return;
    }
    setLayoutVersion((v) => v + 1);
  };
  const undoLayout = () => stepLayoutHistory(-1), redoLayout = () => stepLayoutHistory(1);
  const undoRedoRef = useRef({ undoLayout, redoLayout }); undoRedoRef.current = { undoLayout, redoLayout };
  const closeOnEscRef = useRef(() => {});
  closeOnEscRef.current = () => {
    if (boxSelectModeRef.current) setBoxSelectMode(false);
    closeDeviceDetailAndClear(true);
  };
  const openKeyboardContextMenuRef = useRef(() => false as boolean);
  openKeyboardContextMenuRef.current = () => {
    const handler = onDeviceContextMenuRef.current;
    if (!handler) return false;
    const st = interactiveStateRef.current;
    const targetId = st.selectedNodeIds[0] || st.selectedNodeId || hoverFocusIdRef.current || st.searchFocusedNodeId;
    if (!targetId) return false;
    const sceneNode = sceneRef.current?.nodes.find((n) => n.id === targetId);
    const device = sceneNode || devicesRef.current.find((d) => d.id === targetId);
    if (!device) return false;
    const vp = graphViewportRef.current;
    const rect = vp?.getBoundingClientRect();
    const t = zoomTransformRef.current || d3.zoomIdentity;
    const baseLeft = rect ? rect.left : 0;
    const baseTop = rect ? rect.top : 0;
    const wx = sceneNode ? sceneNode.x : (viewport.width || 600) / 2;
    const wy = sceneNode ? sceneNode.y : (viewport.height || 400) / 2;
    const screenX = Math.round(baseLeft + wx * t.k + t.x);
    const screenY = Math.round(baseTop + wy * t.k + t.y);
    handler(device, { x: screenX, y: screenY });
    return true;
  };
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (containerRef.current?.closest('[inert]') || (e.target as HTMLElement | null)?.closest?.('input, textarea, select, button, a[href], [contenteditable="true"]')) return;
      if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
        if (openKeyboardContextMenuRef.current()) {
          e.preventDefault();
          return;
        }
      }
      if (e.code === 'Escape' || e.key === 'Escape') { closeOnEscRef.current(); return; }
      if (e.code === 'ShiftLeft' || e.code === 'ShiftRight') { shiftPressedRef.current = true; return; }
      if ((e.metaKey || e.ctrlKey) && e.code === 'KeyZ') { e.preventDefault(); e.shiftKey ? undoRedoRef.current.redoLayout() : undoRedoRef.current.undoLayout(); return; }
      if ((e.metaKey || e.ctrlKey) && e.code === 'KeyY') { e.preventDefault(); undoRedoRef.current.redoLayout(); return; }
      if (e.code === 'Space') { e.preventDefault(); if (!spacePressedRef.current) { spacePressedRef.current = true; setSpacePanActive(true); } }
    };
    const onKeyUp = (e: KeyboardEvent) => { if (e.code === 'ShiftLeft' || e.code === 'ShiftRight') shiftPressedRef.current = false; if (e.code === 'Space') { spacePressedRef.current = false; setSpacePanActive(false); } };
    const onBlur = () => { spacePressedRef.current = false; shiftPressedRef.current = false; setSpacePanActive(false); };
    window.addEventListener('keydown', onKeyDown); window.addEventListener('keyup', onKeyUp); window.addEventListener('blur', onBlur);
    return () => { window.removeEventListener('keydown', onKeyDown); window.removeEventListener('keyup', onKeyUp); window.removeEventListener('blur', onBlur); };
  }, []);
  useEffect(() => {
    if (!layoutSaveStatus || layoutSaveStatus === 'saving') return;
    const t = window.setTimeout(() => setLayoutSaveStatus(null), 3500);
    return () => window.clearTimeout(t);
  }, [layoutSaveStatus]);
  useEffect(() => {
    if (!graphViewportRef.current) return;
    let prev: typeof viewport | undefined;
    const update = () => {
      if (!graphViewportRef.current) return;
      const next = { width: graphViewportRef.current.clientWidth, height: graphViewportRef.current.clientHeight };
      if (prev?.width === next.width && prev.height === next.height) return;
      if (prev) refitOnRenderRef.current = true;
      prev = next;
      setViewport(next);
    };
    update();
    const obs = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(update) : null;
    obs?.observe(graphViewportRef.current);
    window.addEventListener('resize', update);
    return () => { obs?.disconnect(); window.removeEventListener('resize', update); };
  }, []);
  // Reset undo history & zoom state cleanly on site/scope switch without leaking across sites
  useEffect(() => {
    if (prevSiteScopeKeyRef.current === siteScopeKey) return;
    prevSiteScopeKeyRef.current = siteScopeKey;
    layoutHistoryRef.current = [];
    layoutHistoryIndexRef.current = -1;
    setHistoryState({ canUndo: false, canRedo: false });
    userInteractedZoomRef.current = false;
    refitOnRenderRef.current = true;
    setHoveredDeviceId(null);
    setHoveredLinkId(null);
    setLinkLoadTooltip(null);
  }, [siteScopeKey]);
  useEffect(() => {
    // Read account-scoped key first; keep backward-compatible fallback to legacy v8 key only when unauthenticated
    // or when no account-scoped layout exists yet (preventing cross-account leakage once scoped key is written).
    const scopedPersisted = readPersistedLayout(layoutStorageKey);
    const persisted = Object.keys(scopedPersisted).length > 0
      ? scopedPersisted
      : (!accountScopeSuffix ? readPersistedLayout(baseLayoutStorageKey) : {});
    hydrationCompleteRef.current = false; setLayoutHydrating(true); setLayoutMode('hierarchy');
    layoutHistoryRef.current = [];
    layoutHistoryIndexRef.current = -1;
    setHistoryState({ canUndo: false, canRedo: false });
    userInteractedZoomRef.current = false;
    const applyLoaded = (raw: PersistedTopologyLayout, bumpVersion: boolean) => {
      const devCount = devicesRef.current.length;
      const compatible = raw.schema === TOPOLOGY_LAYOUT_SCHEMA && raw.layoutMode === 'free' && String(raw.displayMode || '') === 'hierarchy';
      const dpr = readDevicesPerRow(compatible && Object.keys(raw.positions || {}).length > 0 ? raw.devicesPerRow : undefined, defaultDevicesPerRow);
      setDevicesPerRow(dpr);
      persistedPositionsRef.current = compatible ? (raw.positions || {}) : {};
      manualPositionsRef.current = compatible ? (raw.manualPositions || {}) : {};
      const k = Number(raw.transform?.k || 1);
      const pathological = Math.min(dpr, devCount) <= COMPACT_DEVICES_PER_ROW && k <= 0.5 && devCount <= 25;
      zoomTransformRef.current = compatible && raw.rowLayout === 'adaptive' && raw.transform && !pathological ? d3.zoomIdentity.translate(Number(raw.transform.x || 0), Number(raw.transform.y || 0)).scale(k) : null;
      setZoomPercent(zoomTransformRef.current ? Math.round(k * 100) : 90);
      writePersistedLayout(layoutStorageKey, {
        ...raw, schema: TOPOLOGY_LAYOUT_SCHEMA, layoutMode: 'free', displayMode: 'hierarchy', routingMode: 'straight',
        devicesPerRow: dpr, positions: persistedPositionsRef.current, manualPositions: manualPositionsRef.current,
      });
      if (bumpVersion) setLayoutVersion((v) => v + 1);
    };
    applyLoaded(persisted, false);
    const headers = authHeaders() as Record<string, string>;
    if (!syncFullLayout || !headers.Authorization) {
      hydrationCompleteRef.current = true;
      setLayoutHydrating(false);
      return;
    }
    const controller = new AbortController();
    void fetch('/api/topology/layout', { headers, signal: controller.signal }) .then((res) => (res.ok ? res.json() : null))
      .then((payload) => {
        const layout = payload?.layout;
        if (!controller.signal.aborted && layout && typeof layout === 'object' && Object.keys(layout).length > 0) applyLoaded(layout, true);
      })
      .catch(() => {})
      .finally(() => {
        if (!controller.signal.aborted) { hydrationCompleteRef.current = true; setLayoutHydrating(false); }
      });
    return () => controller.abort();
  }, [accountScopeSuffix, baseLayoutStorageKey, defaultDevicesPerRow, layoutStorageKey, syncFullLayout]);
  useEffect(() => {
    const onFs = () => { refitOnRenderRef.current = true; setIsFullscreen(!!document.fullscreenElement); };
    document.addEventListener('fullscreenchange', onFs);
    return () => document.removeEventListener('fullscreenchange', onFs);
  }, []);
  useEffect(() => () => {
    if (persistTimerRef.current) window.clearTimeout(persistTimerRef.current);
    exportAbortRef.current?.abort();
    flushPendingLocalLayout();
    clearHoverHideTimer();
    releaseTemporaryCanvas(edgeCanvasRef.current);
    releaseTemporaryCanvas(minimapCanvasRef.current);
  }, []);
  const applyTransform = (t: d3.ZoomTransform) => { if (zoomHostRef.current && zoomBehaviorRef.current) zoomHostRef.current.call(zoomBehaviorRef.current.transform as any, t); };
  const zoomAroundViewportCenter = (targetScale: number) => {
    if (!viewport.width || !viewport.height) return;
    const pts = devices.map((d) => persistedPositionsRef.current[d.id] || { x: viewport.width / 2, y: viewport.height / 2 });
    const base = zoomTransformRef.current || createDefaultTransform(viewport.width, viewport.height, pts);
    const [minS, maxS] = zoomBehaviorRef.current?.scaleExtent() ?? [0.35, 3.2], nextS = clampPosition(targetScale, minS, maxS);
    const cx = viewport.width / 2, cy = viewport.height / 2;
    applyTransform(d3.zoomIdentity.translate(cx - ((cx - base.x) / base.k) * nextS, cy - ((cy - base.y) / base.k) * nextS).scale(nextS));
  };
  const fitViewport = () => {
    if (!viewport.width || !viewport.height) return;
    const pts = devices.map((d) => persistedPositionsRef.current[d.id] || { x: viewport.width / 2, y: viewport.height / 2 });
    const fitAll = siteFrameBoundsRef.current.length > 0 || denseTopology || Math.min(devicesPerRow, devices.length) > COMPACT_DEVICES_PER_ROW || Object.keys(manualPositionsRef.current).length > 0;
    const next = createDefaultTransform(viewport.width, viewport.height, pts, fitAll, [...deviceLabelBoundsRef.current, ...siteFrameBoundsRef.current]);
    applyTransform(next); setZoomPercent(Math.round(next.k * 100));
  };
  const resetLayout = () => {
    recordLayoutHistory(clonePositions(persistedPositionsRef.current), {}, { nextDevicesPerRow: defaultDevicesPerRow, nextTransform: null, nextManualPositions: {} });
    persistedPositionsRef.current = {}; manualPositionsRef.current = {}; zoomTransformRef.current = null;
    setDevicesPerRow(defaultDevicesPerRow);
    if (persistTimerRef.current) window.clearTimeout(persistTimerRef.current);
    writePersistedLayout(layoutStorageKey, {}); if (syncFullLayout) void syncLayoutToBackend({});
    setLayoutVersion((v) => v + 1);
  };
  const applyAutoLayout = (nextMode: TopologyLayoutMode = layoutMode, nextDpr = devicesPerRow) => {
    if (!viewport.width || !viewport.height || !devices.length) return;
    const before = clonePositions(persistedPositionsRef.current);
    const calculated = calculateAutoLayoutPositions(devices, links, viewport.width, viewport.height, nextMode, nextDpr);
    const next = gridSnapRef.current ? snapPosMap(calculated) : calculated;
    const nextManual = nextDpr !== devicesPerRow ? manualPositionsRef.current : {};
    Object.assign(next, nextManual);
    const fitT = createDefaultTransform(viewport.width, viewport.height, Object.values(next), denseTopology || Math.min(nextDpr, devices.length) > COMPACT_DEVICES_PER_ROW);
    recordLayoutHistory(before, next, { nextDevicesPerRow: nextDpr, nextTransform: fitT, nextManualPositions: nextManual });
    persistedPositionsRef.current = next; manualPositionsRef.current = nextManual; zoomTransformRef.current = fitT;
    refitOnRenderRef.current = true; setDevicesPerRow(nextDpr); persistCurrentLayout(nextMode, routingMode, nextDpr); setLayoutVersion((v) => v + 1);
  };
  const toggleGridSnap = () => {
    const next = !gridSnapEnabled;
    gridSnapRef.current = next; setGridSnapEnabled(next);
    if (!next) return;
    const before = clonePositions(persistedPositionsRef.current), snapped = snapPosMap(before), snappedManual = snapPosMap(manualPositionsRef.current);
    recordLayoutHistory(before, snapped, { nextManualPositions: snappedManual });
    persistedPositionsRef.current = snapped; manualPositionsRef.current = snappedManual; persistCurrentLayout(); setLayoutVersion((v) => v + 1);
  };
  const handleSaveLayout = async () => {
    if (layoutSaveStatus === 'saving' || !hydrationCompleteRef.current) return;
    setLayoutSaveStatus('saving');
    const res = persistCurrentLayout(layoutMode, routingMode, devicesPerRow, true);
    const remote = await res?.remoteSave;
    setLayoutSaveStatus(remote ? 'saved' : !res?.localSaved ? 'failed' : remote === false ? 'sync-failed' : 'browser');
  };
  const syncGraphNodeLayoutOverrides = (nodeIds: string[], positions: Record<string, { x: number; y: number }>) => {
    const headers = authHeaders(true) as Record<string, string>;
    if (!headers.Authorization) return;
    void Promise.all(nodeIds.map((nodeId) => {
      const pos = positions[nodeId];
      if (!pos) return Promise.resolve();
      const dev = devices.find((d) => String(d.id) === String(nodeId));
      const graphNodeId = String(dev?.topology_node_id || (/^(device|unknown|site):/.test(nodeId) ? nodeId : `device:${nodeId}`));
      return fetch(`/api/topology/graph/nodes/${encodeURIComponent(graphNodeId)}/layout`, {
        method: 'PUT', headers, body: JSON.stringify({ x: pos.x, y: pos.y, tenant_id: 'tenant-default' }),
      }).catch(() => undefined);
    }));
  };
  const handleMinimapClick = (e: React.MouseEvent<SVGSVGElement>) => {
    if (!minimapSnapshot || !viewport.width || !viewport.height) return;
    const b = e.currentTarget.getBoundingClientRect();
    const wx = minimapSnapshot.bounds.minX + (e.clientX - b.left - minimapSnapshot.bounds.offsetX) / minimapSnapshot.bounds.scale;
    const wy = minimapSnapshot.bounds.minY + (e.clientY - b.top - minimapSnapshot.bounds.offsetY) / minimapSnapshot.bounds.scale;
    const cur = zoomTransformRef.current || d3.zoomIdentity;
    applyTransform(d3.zoomIdentity.translate(viewport.width / 2 - wx * cur.k, viewport.height / 2 - wy * cur.k).scale(cur.k));
  };
  const getExportSiteLabel = () => {
    const labels = Array.from(new Set(devices.map((d) => String(d.site || d.site_id || '').trim()).filter(Boolean)));
    return labels.length === 1 ? labels[0] : 'all-sites';
  };
  const exportTopology = async (fmt: 'svg' | 'png') => {
    if (!svgRef.current) return;
    exportAbortRef.current?.abort();
    const controller = new AbortController();
    exportAbortRef.current = controller;
    const cleanup = sceneRef.current?.injectExportEdges?.();
    const exportLegend = linkColorMode === 'load'
      ? {
        title: graphZh ? '负载' : 'Load',
        tiers: TOPOLOGY_LINK_LOAD_TIERS.map((t) => ({ label: graphZh ? t.labelZh : t.label, color: t.color })),
      }
      : undefined;
    const topo = await prepareTopologySvgExport(svgRef.current, exportLegend ? { legend: exportLegend } : undefined).finally(() => cleanup?.());
    if (!topo || controller.signal.aborted) return;
    const filename = buildTopologyExportFilename(getExportSiteLabel(), fmt);
    if (fmt === 'svg') {
      downloadTopologySvgBlob(topo.source, filename);
      return;
    }
    try {
      const dataUrl = await renderTopologySvgToPngDataUrl(topo.source, topo.width, topo.height, {
        backgroundColor: '#ffffff',
        signal: controller.signal,
      });
      if (!controller.signal.aborted) triggerTopologyFileDownload(dataUrl, filename);
    } catch { /* aborted or decode failure cleanly ignored */ }
  };
  const toggleFullscreen = () => {
    const el = fullscreenTargetRef?.current ?? containerRef.current;
    if (!el) return;
    if (!document.fullscreenElement) el.requestFullscreen().then(() => setIsFullscreen(true)).catch(() => {});
    else document.exitFullscreen().then(() => setIsFullscreen(false)).catch(() => {});
  };
  // =========================================================================
  // EFFECT 1: STRUCTURAL GRAPH MOUNT / LAYOUT (NEVER runs on hover/select!)
  // =========================================================================
  /* eslint-disable react-hooks/exhaustive-deps */
  useLayoutEffect(() => {
    if (!svgRef.current || !graphViewportRef.current || devices.length === 0 || viewport.width === 0 || viewport.height === 0) {
      sceneRef.current = null;
      return;
    }
    const width = viewport.width;
    const height = viewport.height;
    const svgEl = svgRef.current;
    const svg = d3.select(svgEl);
    const host = d3.select(graphViewportRef.current);
    const motion = d3.select(motionRef.current!);
    zoomHostRef.current = host;
    svg.selectAll('*').remove();
    svg.attr('viewBox', `0 0 ${width} ${height}`);
    const defs = svg.append('defs');
    const filter = defs.append('filter').attr('id', 'shadow').attr('x', '-10%').attr('y', '-10%').attr('width', '120%').attr('height', '120%');
    filter.append('feDropShadow').attr('dx', '0').attr('dy', '4').attr('stdDeviation', '6').attr('flood-color', '#0f172a').attr('flood-opacity', '0.06');
    const gridPattern = defs.append('pattern').attr('id', 'topology-grid').attr('width', GRID_SIZE).attr('height', GRID_SIZE).attr('patternUnits', 'userSpaceOnUse');
    gridPattern.append('path').attr('d', `M ${GRID_SIZE} 0 L 0 0 0 ${GRID_SIZE}`).attr('fill', 'none').attr('stroke', '#cbd5e1').attr('stroke-opacity', 0.22).attr('stroke-width', 0.7);
    svg.append('rect').attr('class', 'topology-canvas-background').attr('x', 0).attr('y', 0).attr('width', width).attr('height', height).attr('fill', useCanvasEdges ? 'transparent' : '#ffffff').attr('pointer-events', 'none');
    const g = svg.append('g').attr('class', 'topology-world');
    const gridBg = g.append('rect').attr('class', 'topology-grid-background').attr('x', -width).attr('y', -height).attr('width', width * 3).attr('height', height * 3)
      .attr('fill', 'url(#topology-grid)').attr('pointer-events', 'none').style('display', gridSnapRef.current ? null : 'none');
    let redrawCanvasEdges = () => {};
    let syncMinimap = (_transform?: d3.ZoomTransform) => {};
    let syncLodForScale = (_scale: number, _force?: boolean) => {};
    let sceneMinimapRevision = ++minimapSceneRevRef.current;
    // Keep input coordinates on the stationary viewport. Composite the SVG
    // during wheel gestures and commit exact vector coordinates on settle.
    let previewBase: d3.ZoomTransform | null = null;
    let paintedTransform: d3.ZoomTransform | null = null;
    let settleTimer: number | null = null;
    let settleRaf: number | null = null;
    const edgeCanvas = edgeCanvasRef.current;
    let disposed = false;
    const clearSettleTimer = () => {
      if (settleTimer !== null) { window.clearTimeout(settleTimer); settleTimer = null; }
      if (settleRaf !== null) { window.cancelAnimationFrame(settleRaf); settleRaf = null; }
    };
    const finishZoomEnd = () => {
      svg.style('cursor', 'grab');
      if (suppressPersistRef.current) { suppressPersistRef.current = false; return; }
      userInteractedZoomRef.current = true;
      persistCurrentLayout();
    };
    const settleZoom = () => {
      clearSettleTimer();
      if (!previewBase) {
        svg.style('pointer-events', null);
        motion.style('will-change', null);
        return;
      }
      previewBase = null;
      motion.style('transform', null).style('will-change', null);
      svg.style('pointer-events', null);
      if (!disposed && edgeCanvas?.style.transform) redrawCanvasEdges();
      g.attr('transform', (zoomTransformRef.current || d3.zoomIdentity).toString());
    };
    const scheduleSettleZoom = () => {
      clearSettleTimer();
      // Start debounce countdown after the current frame paints so a slow layer-promotion
      // frame (>220ms) cannot fire settleZoom() mid-gesture before the next wheel tick.
      const armTimer = () => {
        settleRaf = null;
        if (disposed || !previewBase) return;
        settleTimer = window.setTimeout(() => {
          settleTimer = null;
          if (disposed) return;
          settleZoom();
          finishZoomEnd();
        }, TOPOLOGY_ZOOM_SETTLE_DEBOUNCE_MS);
      };
      if (typeof window.requestAnimationFrame === 'function') {
        settleRaf = window.requestAnimationFrame(armTimer);
      } else {
        armTimer();
      }
    };
    const zoom = d3.zoom<HTMLDivElement, unknown>().extent([[0, 0], [width, height]]).scaleExtent([0.35, 3.2])
      .filter((event: any) => {
        if (dragStateRef.current.id || (event.target !== host.node() && !motion.node()?.contains(event.target))) return false;
        if (event.type === 'wheel') return true;
        if (spacePressedRef.current) return !event.ctrlKey && (!event.button || event.button === 0);
        if (event.shiftKey || shiftPressedRef.current || boxSelectModeRef.current) return false;
        if ((event.target as Element | null)?.closest?.('.topology-node') && ['mousedown', 'pointerdown', 'touchstart'].includes(event.type)) return false;
        return !event.ctrlKey && (!event.button || event.button === 0);
      })
      .on('start', (e) => { if (e.sourceEvent?.type !== 'wheel') svg.style('cursor', 'grabbing'); })
      .on('zoom', (e) => {
        if (disposed) return;
        const previous = zoomTransformRef.current;
        zoomTransformRef.current = e.transform;
        setZoomPercent(Math.round(e.transform.k * 100));
        if (devices.length >= 1000 && previous && e.sourceEvent && ['wheel', 'mousemove', 'touchmove'].includes(e.sourceEvent.type)) {
          if (!previewBase) {
            previewBase = previous;
            motion.style('will-change', 'transform');
            svg.style('pointer-events', 'none');
          }
          const ratio = e.transform.k / previewBase.k;
          const x = e.transform.x - previewBase.x * ratio, y = e.transform.y - previewBase.y * ratio;
          motion.style('transform', `translate3d(${x}px,${y}px,0) scale(${ratio})`);
          if (e.sourceEvent.type === 'wheel') scheduleSettleZoom();
        } else {
          settleZoom();
          g.attr('transform', e.transform.toString());
        }
        if (useCanvasEdges) {
          // Reuse a painted viewport only when it covers every destination
          // pixel. Zoom-out and pans exposing new content require repainting.
          if (edgeCanvas && previewBase && paintedTransform) {
            const k = e.transform.k / paintedTransform.k;
            const dx = e.transform.x - paintedTransform.x * k;
            const dy = e.transform.y - paintedTransform.y * k;
            if (dx <= 0 && dy <= 0 && dx + width * k >= width && dy + height * k >= height && k <= 3) {
              edgeCanvas.style.transformOrigin = '0 0';
              edgeCanvas.style.transform = `translate3d(${dx}px,${dy}px,0) scale(${k})`;
            } else redrawCanvasEdges();
          } else redrawCanvasEdges();
        }
        syncLodForScale(e.transform.k);
        syncMinimap(e.transform);
      })
      .on('end', (e) => {
        if (disposed) return;
        if (previewBase) {
          const endType = e.sourceEvent?.type;
          if (endType && ['mouseup', 'pointerup', 'touchend', 'touchcancel'].includes(endType)) {
            settleZoom();
            finishZoomEnd();
          } else if (settleTimer === null && settleRaf === null) {
            scheduleSettleZoom();
          }
          return;
        }
        finishZoomEnd();
      });
    zoomBehaviorRef.current = zoom;
    svg.style('cursor', 'grab').style('touch-action', 'none').style('user-select', 'none');
    host.call(zoom).on('pointerdown.settle', settleZoom, true);
    const activeDeviceIds = new Set(devices.map((d) => d.id));
    Object.keys(persistedPositionsRef.current).forEach((id) => { if (!activeDeviceIds.has(id)) delete persistedPositionsRef.current[id]; });
    const { positions: seededPositions, siteAnchors } = buildSeedPositions(devices, width, height);
    const { layoutWidth, rowCap } = resolveHierarchyLayoutBudget(devices.length, width, devicesPerRow);
    const layeredPositions = layoutMode === 'hierarchy' ? buildTopologyRoleLayeredPositions(devices, layoutWidth, height, links, rowCap) : null;
    const linearPositions = layoutMode === 'horizontal' ? (() => { const o = getLinearChainOrder(devices, links); return o ? buildHorizontalRowPositions(o, width, height) : null; })() : null;
    const radialPositions = layoutMode === 'radial' ? buildRadialPositions(devices, width, height) : null;
    const structuredPositions = layeredPositions || linearPositions || radialPositions;
    const hasCompletePersisted = devices.every((d) => Number.isFinite(persistedPositionsRef.current[d.id]?.x) && Number.isFinite(persistedPositionsRef.current[d.id]?.y));
    const autoPositions = !hasCompletePersisted ? (structuredPositions || calculateAutoLayoutPositions(devices, links, width, height, layoutMode, devicesPerRow)) : null;
    const ringPositions = !hasCompletePersisted ? buildRingGroupPositions(devices, links, layoutMode === 'hierarchy' ? Math.max(width, layoutWidth) : width, height, autoPositions || structuredPositions || seededPositions) : {};
    const nodes: LayoutNode[] = devices.map((d) => {
      const manual = manualPositionsRef.current[d.id];
      const resolvedIconUrl = iconUrlRef.current(d);
      if (Number.isFinite(manual?.x) && Number.isFinite(manual?.y)) return { ...d, iconUrl: resolvedIconUrl, x: manual.x, y: manual.y, positionedManually: true };
      let x = ringPositions[d.id]?.x ?? autoPositions?.[d.id]?.x ?? persistedPositionsRef.current[d.id]?.x ?? structuredPositions?.[d.id]?.x ?? seededPositions[d.id]?.x ?? width / 2;
      let y = ringPositions[d.id]?.y ?? autoPositions?.[d.id]?.y ?? persistedPositionsRef.current[d.id]?.y ?? structuredPositions?.[d.id]?.y ?? seededPositions[d.id]?.y ?? height / 2;
      if (ringPositions[d.id]) { x = ringPositions[d.id].x; y = ringPositions[d.id].y; }
      else if ((layoutMode === 'hierarchy' || layoutMode === 'radial') && structuredPositions?.[d.id]) { x = structuredPositions[d.id].x; y = structuredPositions[d.id].y; }
      else if (layoutMode === 'horizontal' && structuredPositions?.[d.id]) { x = structuredPositions[d.id].x; }
      return { ...d, iconUrl: resolvedIconUrl, x, y, positionedManually: false };
    });
    const keyedLinks = buildTopologyGraphLinks(nodes, links).map((l) => ({ link: l, key: getStableLinkSortKey(l) }));
    keyedLinks.sort((a, b) => STABLE_LINK_COLLATOR.compare(a.key, b.key));
    const d3Links = keyedLinks.map((entry) => entry.link);
    nodes.forEach((n) => {
      if (!n.positionedManually) {
        const virtualHierarchy = layoutMode === 'hierarchy' && Boolean(structuredPositions?.[n.id]) && !ringPositions[n.id];
        n.x = clampPosition(n.x || width / 2, 48, (virtualHierarchy ? Math.max(width, layoutWidth) : width) - 48);
        n.y = virtualHierarchy ? Math.max(56, Number(n.y) || height / 2) : clampPosition(n.y || height / 2, 56, height - 56);
      }
      persistedPositionsRef.current[n.id] = { x: n.x, y: n.y };
    });
    if (onDeviceOrderChangeRef.current) {
      onDeviceOrderChangeRef.current([...nodes].sort((a, b) => a.x - b.x || a.y - b.y).map(({ id }) => id));
    }
    const layoutById = new Map(nodes.map(n => [n.id, n]));
    const apUplinks = new Map<string, Set<string>>();
    if (nodes.some(n => topologyDeviceRole(n) === 'wireless_ap')) {
      const addParent = (id: string, parentId: string) => {
        const endpoint = layoutById.get(id);
        if (!endpoint || topologyDeviceRole(endpoint) !== 'wireless_ap') return;
        const parent = layoutById.get(parentId);
        if (!parent || !['access', 'switch', 'distribution', 'core'].includes(topologyDeviceRole(parent))) return;
        const names = apUplinks.get(id) ?? new Set<string>();
        names.add(parent.hostname);
        apUplinks.set(id, names);
      };
      for (const link of links) {
        const sources = [...(link.discovery_sources || []), link.discovery_source || ''].join(' ').toLowerCase();
        if (link.inferred || (String(link.relation_type || '').toUpperCase() !== 'PHYSICAL' && !sources.includes('lldp'))) continue;
        addParent(link.source_device_id, link.target_device_id);
        addParent(link.target_device_id, link.source_device_id);
      }
    }
    const neighborMap = new Map<string, Set<string>>();
    d3Links.forEach((l: any) => {
      const s = l.source.id, t = l.target.id;
      if (!neighborMap.has(s)) neighborMap.set(s, new Set());
      if (!neighborMap.has(t)) neighborMap.set(t, new Set());
      neighborMap.get(s)!.add(t);
      neighborMap.get(t)!.add(s);
    });
    const layerSummary = buildLayerSummary(devices);
    const showNodeRoleLabels = !structuredPositions && layerSummary.length > 1 && devices.length <= 20;
    const siteGuide = g.append('g').attr('pointer-events', 'none');
    const drawLinkColorLegend = (x: number, y: number, siteLinks: Link[]) => {
      const activeMode = interactiveStateRef.current.linkColorMode;
      const tiers = activeMode === 'load'
        ? TOPOLOGY_LINK_LOAD_TIERS.map((t) => ({ color: t.color, label: graphZh ? t.labelZh : t.label }))
        : BANDWIDTH_TIERS.filter((t) => t.key !== 'unknown' && siteLinks.some((l: any) => getBandwidthTier(getLinkDisplayBandwidthMbps(l)).key === t.key));
      if (activeMode === 'bandwidth' && tiers.length === 0) return;
      const lg = siteGuide.append('g').attr('class', 'topology-link-color-legend').attr('transform', `translate(${x}, ${y})`);
      lg.append('text').attr('x', 0).attr('y', 0).attr('dominant-baseline', 'middle').attr('fill', '#64748b')
        .attr('font-family', FONT_SANS).attr('font-size', '10px').attr('font-weight', 600)
        .text(activeMode === 'load' ? (graphZh ? '负载' : 'Load') : (graphZh ? '带宽' : 'Bandwidth'));
      let cx = 72;
      tiers.forEach((tier) => {
        lg.append('line').attr('x1', cx).attr('y1', 0).attr('x2', cx + 24).attr('y2', 0).attr('stroke', tier.color).attr('stroke-width', 2.5);
        lg.append('text').attr('x', cx + 30).attr('y', 0).attr('dominant-baseline', 'middle').attr('fill', '#475569')
          .attr('font-family', FONT_SANS).attr('font-size', '9px').attr('font-weight', 700).text(tier.label);
        cx += 48 + tier.label.length * 5.8;
      });
      const hasDistinctSemantics = interactiveStateRef.current.smartDetailMode
        || siteLinks.some((l: any) => {
          const sem = getTopologyLinkVisualSemantics(l);
          return sem.isDown || sem.isAggregate || sem.semanticKind === 'inferred';
        });
      if (siteLinks.length > 0 && hasDistinctSemantics) {
        const semItems = getTopologyLinkSemanticLegendItems(graphLanguage);
        const sg = lg.append('g').attr('class', 'topology-link-semantic-legend').attr('transform', `translate(${cx + 12}, 0)`);
        let sx = 0;
        semItems.forEach((item) => {
          const ln = sg.append('line')
            .attr('x1', sx).attr('y1', 0).attr('x2', sx + 22).attr('y2', 0)
            .attr('stroke', item.color).attr('stroke-width', item.strokeWidth);
          if (item.dashArray) ln.attr('stroke-dasharray', item.dashArray);
          if (item.isAggregate) {
            sg.append('line')
              .attr('x1', sx).attr('y1', 0).attr('x2', sx + 22).attr('y2', 0)
              .attr('stroke', '#ffffff').attr('stroke-width', 1.1).attr('stroke-opacity', 0.85);
          }
          if (item.badgeSymbol === '×') {
            sg.append('circle').attr('cx', sx + 11).attr('cy', 0).attr('r', 4.5).attr('fill', '#ffffff').attr('stroke', item.color).attr('stroke-width', 1.2);
            sg.append('text').attr('x', sx + 11).attr('y', 0.3).attr('text-anchor', 'middle').attr('dominant-baseline', 'central')
              .attr('fill', item.color).attr('font-size', '8px').attr('font-weight', 900).text('×');
          }
          sg.append('text').attr('x', sx + 27).attr('y', 0).attr('dominant-baseline', 'middle').attr('fill', '#475569')
            .attr('font-family', FONT_SANS).attr('font-size', '9px').attr('font-weight', 700).text(item.label);
          sx += 40 + item.label.length * 6.5;
        });
      }
    };
    const siteFrameBounds: TopologyLabelRect[] = [];
    siteFrameBoundsRef.current = siteFrameBounds;
    const canvasBackdrops: Array<{ x: number; y: number; width: number; height: number; rx: number; fill: string; el: SVGRectElement | null }> = [];
    const registerBackdrop = (rectSel: d3.Selection<SVGRectElement, unknown, null, undefined>, x: number, y: number, w: number, h: number, rx: number, fill: string) => {
      if (useCanvasEdges) {
        canvasBackdrops.push({ x, y, width: w, height: h, rx, fill, el: rectSel.node() });
        rectSel.attr('fill', 'none');
      } else {
        rectSel.attr('fill', fill);
      }
      return rectSel;
    };
    const roleBandTopInset = 70, roleHeadingColW = 156, siteHeaderH = 60, summaryH = 26, summaryScale = 13 / 11;
    // Precompute immutable per-site link counts, role bands & wireless groups once per scene.
    const structuredSiteMeta = structuredPositions ? (() => {
      const groupedSites = new Map<string, { label: string; nodes: LayoutNode[] }>();
      const nodeSiteKey = new Map<string, string>();
      for (let i = 0; i < nodes.length; i += 1) {
        const n = nodes[i];
        const key = getSiteKey(n.site_id || n.site);
        nodeSiteKey.set(n.id, key);
        let cur = groupedSites.get(key);
        if (!cur) { cur = { label: String(n.site || '').trim() || '未分配站点', nodes: [] }; groupedSites.set(key, cur); }
        cur.nodes.push(n);
      }
      const linksBySite = new Map<string, any[]>();
      const pairsBySite = new Map<string, Set<string>>();
      const hasAggBySite = new Map<string, boolean>();
      for (let i = 0; i < d3Links.length; i += 1) {
        const l = d3Links[i];
        const sKey = nodeSiteKey.get(l.source_device_id);
        if (!sKey || sKey !== nodeSiteKey.get(l.target_device_id)) continue;
        let list = linksBySite.get(sKey);
        if (!list) { list = []; linksBySite.set(sKey, list); }
        list.push(l);
        let pairs = pairsBySite.get(sKey);
        if (!pairs) { pairs = new Set(); pairsBySite.set(sKey, pairs); }
        const a = String(l.source_device_id), b = String(l.target_device_id);
        pairs.add(a <= b ? `${a}::${b}` : `${b}::${a}`);
        if (String(l.link_kind || '').toLowerCase() === 'aggregation') hasAggBySite.set(sKey, true);
      }
      return Array.from(groupedSites.entries()).map(([key, site]) => {
        const siteLinks = linksBySite.get(key) || [];
        const logicalCount = pairsBySite.get(key)?.size || 0;
        const hasAgg = Boolean(hasAggBySite.get(key));
        const label = hasAgg ? `▣ ${site.label} · ${site.nodes.length} 台设备 · ${logicalCount} 条逻辑链路 · ${siteLinks.length} 条设备链路` : `▣ ${site.label} · ${site.nodes.length} 台设备 · ${siteLinks.length} 条链路`;
        const controllers: LayoutNode[] = [];
        const wired: LayoutNode[] = [];
        const rowGroups = new Map<number, LayoutNode[]>();
        for (let i = 0; i < site.nodes.length; i += 1) {
          const n = site.nodes[i];
          if (isTopologyWirelessController(n)) {
            controllers.push(n);
          } else {
            wired.push(n);
            const y = structuredPositions[n.id]?.y ?? n.y;
            const row = rowGroups.get(y);
            if (row) row.push(n);
            else rowGroups.set(y, [n]);
          }
        }
        const roleBands: Array<{ label: string; tone: ReturnType<typeof getLayerTone>; rows: number[]; count: number }> = [];
        [...rowGroups.entries()].sort(([a], [b]) => a - b).forEach(([y, row]) => {
          const rLabel = [...new Set(row.map((n) => getLayerTone(n).label))].sort().join(' / ');
          const prev = roleBands.at(-1);
          if (prev?.label === rLabel) { prev.rows.push(y); prev.count += row.length; }
          else roleBands.push({ label: rLabel, tone: getLayerTone(row[0]), rows: [y], count: row.length });
        });
        return { site, siteLinks, label, controllers, wired, rowGroups, roleBands };
      });
    })() : null;
    let lastSiteGuideSignature = '';
    const computeStructuredSiteFrames = () => {
      if (!structuredSiteMeta || !structuredPositions) return { frames: [], signature: '' };
      const sigParts: string[] = [];
      const frames = structuredSiteMeta.map((meta) => {
        const sNodes = meta.site.nodes;
        let minX = Infinity, maxX = -Infinity, bodyTop = Infinity, maxBottomY = -Infinity;
        let hasManual = false, minWiredX = Infinity, minCtrlX = Infinity, minCtrlY = Infinity, maxCtrlY = -Infinity;
        for (let i = 0; i < sNodes.length; i += 1) {
          const n = sNodes[i];
          if (n.x < minX) minX = n.x;
          if (n.x > maxX) maxX = n.x;
          if (n.positionedManually) hasManual = true;
          const baseY = structuredPositions[n.id]?.y ?? n.y;
          const botY = n.y > baseY ? n.y : baseY;
          if (botY > maxBottomY) maxBottomY = botY;
          if (isTopologyWirelessController(n)) {
            const topCand = n.y - 72;
            if (topCand < bodyTop) bodyTop = topCand;
            if (n.x < minCtrlX) minCtrlX = n.x;
            if (n.y < minCtrlY) minCtrlY = n.y;
            if (n.y > maxCtrlY) maxCtrlY = n.y;
          } else {
            if (n.x < minWiredX) minWiredX = n.x;
            const topCand = (n.y < baseY ? n.y : baseY) - roleBandTopInset;
            if (topCand < bodyTop) bodyTop = topCand;
          }
        }
        let left = minX - TOPOLOGY_SITE_SIDE_PADDING;
        let right = maxX + TOPOLOGY_SITE_SIDE_PADDING;
        if (right - left < 680) { const d = (680 - (right - left)) / 2; left -= d; right += d; }
        if (!hasManual) { left = Math.max(8, left); right = Math.min(Math.max(width, layoutWidth) - 8, right); }
        if (meta.wired.length) left = Math.min(left, minWiredX - roleHeadingColW - TOPOLOGY_SITE_SIDE_PADDING);
        const top = bodyTop - siteHeaderH;
        const bottom = maxBottomY + 118;
        const controlLeft = meta.controllers.length ? Math.max(left + 24, minCtrlX - TOPOLOGY_WIRELESS_CONTROL_HALF_WIDTH) : right;
        const ct = meta.controllers.length ? minCtrlY - 72 : 0;
        const cb = meta.controllers.length ? maxCtrlY + 90 : 0;
        sigParts.push(`${left},${right},${top},${bottom},${controlLeft},${ct},${cb}`);
        return { meta, left, right, top, bottom, controlLeft, ct, cb };
      });
      return { frames, signature: sigParts.join('|') };
    };
    const drawSiteGuide = (skipIfUnchanged = false): boolean => {
      if (structuredPositions && structuredSiteMeta) {
        const { frames, signature } = computeStructuredSiteFrames();
        if (skipIfUnchanged && signature === lastSiteGuideSignature) return false;
        lastSiteGuideSignature = signature;
        siteGuide.selectAll('*').remove();
        siteFrameBounds.length = 0;
        canvasBackdrops.length = 0;
        for (let fIdx = 0; fIdx < frames.length; fIdx += 1) {
          const { meta, left, right, top, bottom, controlLeft, ct, cb } = frames[fIdx];
          siteFrameBounds.push({ x: (left + right) / 2, y: (top + bottom) / 2, width: right - left, height: bottom - top });
          const frameW = Math.max(right - left, 1), frameH = Math.max(bottom - top, 1);
          registerBackdrop(
            siteGuide.append('rect').attr('class', 'topology-site-frame').attr('x', left).attr('y', top).attr('width', frameW).attr('height', frameH)
              .attr('rx', 16).attr('stroke', '#e2e8f0').attr('stroke-width', 1.5).attr('filter', useCanvasEdges ? null : 'url(#shadow)'),
            left, top, frameW, frameH, 16, '#f8fafc',
          );
          const lw = Math.min(Math.max(120, estimateTextWidth(meta.label) * summaryScale + 28), Math.max(72, right - left - 20));
          const lc = clampPosition((left + right) / 2, left + lw / 2 + 8, right - lw / 2 - 8);
          appendPillText(siteGuide, { x: lc, y: top + siteHeaderH / 2, w: lw, h: summaryH, text: fitTopologyLabelText(meta.label, (lw - 28) / summaryScale), fontSize: 13, cls: 'topology-site-summary' });
          if (interactiveStateRef.current.smartDetailMode) {
            const siteAnomalyCount = meta.site.nodes.reduce((acc, n) => {
              const isAnom = n.status === 'offline' || Number(n.open_alert_count || 0) > 0 || hasTopologyCollectionAnomaly(n);
              return isAnom ? acc + 1 : acc;
            }, 0) + meta.siteLinks.reduce((acc, l: any) => (String(l.operational_state || '').toLowerCase() === 'down' ? acc + 1 : acc), 0);
            if (siteAnomalyCount > 0) {
              const anomLabel = graphZh ? `⚠ ${siteAnomalyCount} 异常` : `⚠ ${siteAnomalyCount} issue${siteAnomalyCount > 1 ? 's' : ''}`;
              const aw = Math.max(76, estimateTextWidth(anomLabel) + 22);
              const ax = Math.min(right - aw / 2 - 12, lc + lw / 2 + aw / 2 + 10);
              const ab = siteGuide.append('g').attr('class', 'topology-site-anomaly-badge').attr('transform', `translate(${ax},${top + siteHeaderH / 2})`);
              ab.append('rect').attr('x', -aw / 2).attr('y', -12).attr('width', aw).attr('height', 24).attr('rx', 12)
                .attr('fill', '#fef2f2').attr('stroke', '#dc2626').attr('stroke-width', 1.4);
              ab.append('text').attr('text-anchor', 'middle').attr('dominant-baseline', 'middle').attr('fill', '#b91c1c')
                .attr('font-family', FONT_SANS).attr('font-size', 11).attr('font-weight', 800).text(anomLabel);
            }
          }
          if (meta.controllers.length) {
            const cw = Math.max(1, right - controlLeft - 12), ch = cb - ct;
            registerBackdrop(
              siteGuide.append('rect').attr('class', 'topology-wireless-control-frame').attr('x', controlLeft).attr('y', ct).attr('width', cw).attr('height', ch).attr('rx', 12).attr('stroke', '#ddd6fe'),
              controlLeft, ct, cw, ch, 12, '#f5f3ff',
            );
            siteGuide.append('text').attr('x', controlLeft + 12).attr('y', ct + 22).attr('font-size', 18).attr('font-weight', 800).attr('fill', '#6d28d9')
              .text(language === 'zh' ? `无线控制区 · ${meta.controllers.length}` : `Wireless control · ${meta.controllers.length}`);
          }
          const bandW = Math.max(1, Math.min(right - 12, controlLeft - (meta.controllers.length ? 12 : 0)) - left - 12);
          const headingW = Math.min(roleHeadingColW - 16, bandW - 28);
          meta.roleBands.forEach(({ label: rLabel, tone, rows, count }) => {
            const bt = rows[0] - roleBandTopInset, bb = rows[rows.length - 1] + 82;
            const title = `${rLabel} · ${count} 台`;
            const band = siteGuide.append('g').attr('class', 'topology-role-band');
            registerBackdrop(
              band.append('rect').attr('class', 'topology-role-band-bg').attr('x', left + 12).attr('y', bt).attr('width', bandW).attr('height', bb - bt).attr('rx', 12).attr('stroke', tone.color).attr('stroke-opacity', 0.2),
              left + 12, bt, bandW, bb - bt, 12, tone.soft,
            );
            band.append('rect').attr('x', left + 12).attr('y', bt + 10).attr('width', 5).attr('height', 26).attr('rx', 2).attr('fill', tone.color);
            band.append('line').attr('x1', left + 12 + roleHeadingColW).attr('x2', left + 12 + roleHeadingColW).attr('y1', bt + 12).attr('y2', bb - 12).attr('stroke', tone.color).attr('stroke-opacity', 0.16);
            band.append('text').attr('class', 'topology-role-band-heading').attr('x', left + 28).attr('y', bt + 23).attr('dominant-baseline', 'middle')
              .attr('fill', tone.color).attr('font-family', FONT_SANS).attr('font-size', 18).attr('font-weight', 800)
              .text(fitTopologyLabelText(title, (headingW * 11) / 18)).append('title').text(title);
          });
          meta.rowGroups.forEach((row, y) => {
            if (!row.every((n) => topologyDeviceRole(n) === 'wireless_ap')) return;
            const parents = new Set<string>();
            row.forEach(n => apUplinks.get(n.id)?.forEach(name => parents.add(name)));
            const uplink = parents.size === 1 ? [...parents][0] : parents.size > 1 ? '多上联' : '上联待确认';
            siteGuide.append('text').attr('class', 'topology-wireless-uplink').attr('x', left + 28).attr('y', y - 25)
              .attr('fill', '#6d28d9').attr('font-family', FONT_SANS).attr('font-size', 13).attr('font-weight', 650)
              .text(fitTopologyLabelText(`${uplink} · ${row.length} 台 AP`, (headingW * 11) / 13));
          });
          drawLinkColorLegend(left + 24, bottom - 24, meta.siteLinks);
        }
        return true;
      }
      siteGuide.selectAll('*').remove();
      siteFrameBounds.length = 0;
      canvasBackdrops.length = 0;
      if (interactiveStateRef.current.linkColorMode === 'load') {
        let minNodeX = Infinity, maxNodeY = -Infinity;
        for (let i = 0; i < nodes.length; i += 1) {
          if (nodes[i].x < minNodeX) minNodeX = nodes[i].x;
          if (nodes[i].y > maxNodeY) maxNodeY = nodes[i].y;
        }
        drawLinkColorLegend(minNodeX - 30, maxNodeY + 76, d3Links);
      }
      if (layerSummary.length > 1) {
        const ll = siteGuide.append('g').attr('transform', 'translate(16,48)');
        const lw = Math.max(116, layerSummary.reduce((t, item) => t + (`${item.label} ${item.count}`.length * 5.8) + 18, 12));
        ll.append('rect').attr('width', lw).attr('height', 22).attr('rx', 11).attr('fill', 'rgba(255,255,255,0.94)').attr('stroke', 'rgba(148,163,184,0.38)');
        let cur = 10;
        layerSummary.forEach((item) => {
          ll.append('circle').attr('cx', cur).attr('cy', 11).attr('r', 2.5).attr('fill', item.color);
          const lbl = `${item.label} ${item.count}`;
          ll.append('text').attr('x', cur + 6).attr('y', 14).attr('fill', '#334155').attr('font-family', FONT_SANS).attr('font-size', '9px').attr('font-weight', 700).text(lbl);
          cur += lbl.length * 5.8 + 18;
        });
      }
      const bySite = new Map<string, Device[]>();
      devices.forEach((d) => {
        const k = getSiteKey(d.site_id || d.site);
        const members = bySite.get(k);
        if (members) members.push(d);
        else bySite.set(k, [d]);
      });
      siteAnchors.forEach((site, idx) => {
        const prev = siteAnchors[idx - 1], next = siteAnchors[idx + 1];
        const l = prev ? (prev.x + site.x) / 2 + 4 : 8, r = next ? (site.x + next.x) / 2 - 4 : width - 8;
        const swRect = Math.max(r - l, 1), shRect = Math.max(height - 14, 1);
        registerBackdrop(
          siteGuide.append('rect').attr('class', 'topology-site-frame').attr('x', l).attr('y', 6).attr('width', swRect).attr('height', shRect)
            .attr('rx', 18).attr('stroke', 'rgba(148,163,184,0.16)').attr('stroke-dasharray', '4,6'),
          l, 6, swRect, shRect, 18, idx % 2 === 0 ? 'rgba(56,189,248,0.025)' : 'rgba(129,140,248,0.025)',
        );
        siteGuide.append('line').attr('x1', site.x).attr('y1', 34).attr('x2', site.x).attr('y2', height - 28).attr('stroke', 'rgba(148,163,184,0.16)').attr('stroke-dasharray', '2,8');
        const siteSummary = buildLayerSummary(bySite.get(site.key) || []).map((i) => `${i.label} ${i.count}`).join(' / ');
        const sLabel = `${site.label} · ${site.count} 台设备${siteSummary ? ` · ${siteSummary}` : ''}`;
        const sw = Math.min(Math.max(96, estimateTextWidth(sLabel) + 20), Math.max(72, width - 16));
        appendPillText(siteGuide, { x: clampPosition(site.x, sw / 2 + 8, width - sw / 2 - 8), y: 18, w: sw, h: 22, text: fitTopologyLabelText(sLabel, sw - 20), fontSize: 11 });
      });
      return true;
    };
    drawSiteGuide();
    // Parallel link offsets (keyed by link object identity to avoid collisions & d3Links/labelledLinks index mismatch)
    const getLinkIdentity = (l: any, i = 0) => String(l.link_key || l.id || `link-${i}`);
    const pairCount = new Map<string, number>();
    const pairIndex = new Map<string, number>();
    const parallelOffsetByLink = new Map<any, number>();
    const linkIndexByItem = new Map<any, number>();
    d3Links.forEach((l: any, i: number) => {
      linkIndexByItem.set(l, i);
      const a = String(l.source_device_id || l.source?.id || ''), b = String(l.target_device_id || l.target?.id || '');
      const pair = a <= b ? `${a}::${b}` : `${b}::${a}`;
      pairCount.set(pair, (pairCount.get(pair) || 0) + 1);
    });
    d3Links.forEach((l: any) => {
      const a = String(l.source_device_id || l.source?.id || ''), b = String(l.target_device_id || l.target?.id || '');
      const pair = a <= b ? `${a}::${b}` : `${b}::${a}`;
      const count = pairCount.get(pair) || 1;
      const idx = pairIndex.get(pair) || 0;
      pairIndex.set(pair, idx + 1);
      parallelOffsetByLink.set(l, count <= 1 ? 0 : (idx - (count - 1) / 2) * 24);
    });
    const getOffset = (l: any, _i = 0) => parallelOffsetByLink.get(l) || 0;
    const getAggregationLinkTitle = (item: any) => {
      const src = getLinkEndpointLabel(item, 'source') || '-', tgt = getLinkEndpointLabel(item, 'target') || '-';
      const bw = getBandwidthTier(getLinkDisplayBandwidthMbps(item)).label;
      const ev = getTopologyEvidenceLabel(item, graphLanguage);
      const util = getTopologyLinkUtilization(item);
      const load = interactiveStateRef.current.linkColorMode === 'load' && normalizeTopologyRelationType(item) === 'PHYSICAL'
        ? (util === null
          ? ` · ${formatTopologyLinkLoadLabel(null, graphLanguage)}`
          : ` · ${graphZh ? '负载' : 'Load'} ${formatTopologyLinkUtilization(util)}`)
        : '';
      if (!isRealAggregationLink(item)) return `${src} ↔ ${tgt} · ${bw} · ${ev}${load}`;
      const members = (Array.isArray(item.members) ? item.members : []).map((m: any) =>
        `${getFullInterfaceLabel(m?.source?.name || m?.source?.normalized) || '-'} ↔ ${getFullInterfaceLabel(m?.target?.name || m?.target?.normalized) || '-'}`,
      );
      return [`${src} ↔ ${tgt} · ${String(item.aggregation_protocol || 'LAG').trim() || 'LAG'} · ${bw} · ${Number(item.active_member_count || 0)}/${Number(item.member_count || members.length)} ${graphZh ? '个成员' : 'members'} · ${ev}${load}`, ...members].join('\n');
    };
    const linkLayer = g.append('g').attr('stroke-linecap', 'round');
    const linkSemanticBadgeLayer = g.append('g').attr('class', 'topology-link-semantic-badges').attr('pointer-events', 'none');
    const crossingGuide = g.append('g').attr('class', 'topology-crossing-guides').attr('pointer-events', 'none');
    let linkHitArea: d3.Selection<SVGPathElement, any, SVGGElement, unknown> | null = null;
    let link: d3.Selection<SVGPathElement, any, SVGGElement, unknown> | null = null;
    if (!useCanvasEdges) {
      linkHitArea = linkLayer.selectAll<SVGPathElement, any>('path.link-hit').data(d3Links).join('path')
        .attr('class', 'link-hit').attr('fill', 'none').attr('stroke', 'transparent').attr('pointer-events', 'stroke').attr('stroke-width', 18)
        .style('cursor', 'pointer')
        .on('click', (_e, item: any) => onLinkClickRef.current?.(item as Link))
        .on('pointerenter', (e, item: any) => updateLinkHoverFocus(e, item as Link))
        .on('pointermove', (e, item: any) => updateLinkHoverFocus(e, item as Link))
        .on('pointerleave', () => { setLinkLoadTooltip(null); scheduleHoverCardHide(); });
      linkHitArea.append('title').text(getAggregationLinkTitle);
      link = linkLayer.selectAll<SVGPathElement, any>('path.link-visible').data(d3Links).join('path')
        .attr('class', 'link-visible').attr('pointer-events', 'none').attr('fill', 'none')
        .attr('stroke', (item: any) => getTopologyLinkStyle(item, interactiveStateRef.current.linkColorMode).color)
        .attr('stroke-dasharray', (item: any) => getTopologyLinkDash(item))
        .attr('data-link-semantic', (item: any) => getTopologyLinkVisualSemantics(item).semanticKind)
        .attr('data-load-state', (item: any) => getTopologyLinkLoadState(item).kind)
        .attr('stroke-linejoin', 'round');
      link.append('title').text(getAggregationLinkTitle);
    }
    const syncSvgLinkSemanticOverlays = (isVisibleFn: (item: any) => boolean) => {
      linkSemanticBadgeLayer.selectAll('*').remove();
      if (useCanvasEdges) return;
      for (let i = 0; i < d3Links.length; i += 1) {
        const item = d3Links[i];
        if (!isVisibleFn(item)) continue;
        const sem = getTopologyLinkVisualSemantics(item);
        if (!sem.isDown && !sem.isAggregate) continue;
        const pts = computeRoutePoints(item.source, item.target, getOffset(item, i), routingMode);
        if (sem.isAggregate) {
          linkSemanticBadgeLayer.append('path')
            .attr('class', 'topology-link-aggregate-track')
            .attr('fill', 'none')
            .attr('stroke', '#ffffff')
            .attr('stroke-width', 1.2)
            .attr('stroke-opacity', 0.72)
            .attr('d', pointsToSvgPath(pts));
        }
        if (sem.isDown) {
          const midA = pts[Math.floor((pts.length - 1) / 2)];
          const midB = pts[Math.min(pts.length - 1, Math.floor((pts.length - 1) / 2) + 1)];
          const mx = (midA[0] + midB[0]) / 2;
          const my = (midA[1] + midB[1]) / 2;
          const badge = linkSemanticBadgeLayer.append('g')
            .attr('class', 'topology-link-down-badge')
            .attr('transform', `translate(${mx},${my})`);
          badge.append('circle').attr('r', 6).attr('fill', '#ffffff').attr('stroke', TOPOLOGY_LINK_DOWN_COLOR).attr('stroke-width', 1.6);
          badge.append('text').attr('text-anchor', 'middle').attr('dominant-baseline', 'central').attr('y', 0.3)
            .attr('fill', TOPOLOGY_LINK_DOWN_COLOR).attr('font-size', '9px').attr('font-weight', 900).text('×');
          badge.append('title').text(graphZh ? '链路中断' : 'Link down');
        }
      }
    };
    // Port labels
    const labelledLinks = d3Links.filter((item: any) => item.source_device_id && item.target_device_id && item.source_device_id !== item.target_device_id && (item.source_port || item.target_port || item.source_port_normalized || item.target_port_normalized));
    const getPortDisplayLabel = (item: any, ep: 'source' | 'target') => {
      const base = abbreviateInterface(getLinkEndpointLabel(item, ep));
      if (!isRealAggregationLink(item)) return base;
      const agg = String(ep === 'source' ? item.source_aggregation_name || '' : item.target_aggregation_name || '').trim();
      const count = Number(item.member_count || (Array.isArray(item.members) ? item.members.length : 0));
      const bw = getBandwidthTier(getAggregationMemberBandwidthMbps(item)).label;
      const parent = agg ? abbreviateInterface(getFullInterfaceLabel(agg)) : base;
      return count > 0 && bw !== '未知' ? `${parent} · ${count}×${bw}` : parent;
    };
    const portLayer = g.append('g');
    const buildPortLabels = (items: typeof labelledLinks) => {
      const portLabelGroup = portLayer.selectAll<SVGGElement, any>('g.topology-port-label-group').data(items).join('g') .attr('class', 'topology-port-label-group')
        .classed('topology-aggregate-port-label', (item: any) => isRealAggregationLink(item))
        .style('pointer-events', 'all').style('cursor', 'help')
        .on('pointerenter', (e, item: any) => updateLinkHoverFocus(e, item as Link))
        .on('pointermove', (e, item: any) => updateLinkHoverFocus(e, item as Link))
        .on('pointerleave', () => scheduleHoverCardHide());
      const makeEndpointPortLabel = (ep: 'source' | 'target') => {
        const grp = portLabelGroup.append('g').attr('class', 'topology-port-endpoint-label');
        const txt = grp.append('text') .attr('font-size', (item: any) => isRealAggregationLink(item) ? 9 : 10).attr('font-family', FONT_SANS)
          .attr('fill', '#64748b').attr('font-weight', 500).attr('text-anchor', 'middle').attr('dominant-baseline', 'middle')
          .text((item: any) => getPortDisplayLabel(item, ep));
        txt.append('title').text((item: any) => getLinkEndpointLabel(item, ep));
        grp.insert('rect', 'text').attr('rx', 4) .attr('fill', (item: any) => isRealAggregationLink(item) ? 'rgba(255,255,255,0.72)' : 'rgba(255,255,255,0.90)')
          .attr('stroke', '#d8e0ea').attr('stroke-width', 1).attr('pointer-events', 'none');
        return { grp, txt };
      };
      const { grp: sourcePortLabelGroup, txt: sourcePortLabel } = makeEndpointPortLabel('source');
      const { grp: targetPortLabelGroup, txt: targetPortLabel } = makeEndpointPortLabel('target');
      portLabelGroup.append('title').text((item: any) => {
        if (!isRealAggregationLink(item)) return `${getFullInterfaceLabel(item.source_port || item.source_port_normalized) || '-'} ↔ ${getFullInterfaceLabel(item.target_port || item.target_port_normalized) || '-'}`;
        const lines = (Array.isArray(item.members) ? item.members : []).map((m: any) => `${getFullInterfaceLabel(m?.source?.name || m?.source?.normalized) || '-'} ↔ ${getFullInterfaceLabel(m?.target?.name || m?.target?.normalized) || '-'}`);
        return `${getPortDisplayLabel(item, 'source')} / ${getPortDisplayLabel(item, 'target')}\n${lines.join('\n')}`;
      });
      return { sourcePortLabelGroup, targetPortLabelGroup, sourcePortLabel, targetPortLabel };
    };
    let activePorts: typeof labelledLinks = [];
    let portElements: ReturnType<typeof buildPortLabels> | undefined;
    const originalIndex = new Map<typeof labelledLinks[number], number>();
    labelledLinks.forEach((item) => {
      if (!item.link_key && !item.id) {
        const d3Idx = linkIndexByItem.get(item);
        if (d3Idx !== undefined) originalIndex.set(item, d3Idx);
      }
    });
    const selectionBoxRect = g.append('g').attr('pointer-events', 'none').append('rect').attr('class', 'topology-selection-box').style('display', 'none');
    let selectionBoxStart: { x: number; y: number; pointerId: number; additive: boolean } | null = null;
    let dragFrame: number | null = null;
    // Nodes (DOM-diet + direct <image> with zero Shadow DOM overhead + flattened labels + delegated drag)
    const nodeLayer = g.append('g');
    const labelWidth = (spacing?: number) => Math.max(56, Math.min(220, (spacing ?? 220) - 18));
    const labelSpacing = topologyLabelSpacing(nodes);
    const labelLinesById = new Map<string, string[]>();
    for (let i = 0; i < nodes.length; i += 1) {
      const d = nodes[i];
      const host = String(d.hostname || '').toUpperCase();
      if (!host) continue;
      labelLinesById.set(d.id, wrapTopologyLabelLines(host, labelWidth(labelSpacing.get(d.id))));
    }
    const measureEnv = useCanvasEdges ? createHostnameMeasureContext() : null;
    const nodeElements: SVGGElement[] = new Array(nodes.length);
    const statusDotElements: SVGCircleElement[] = new Array(nodes.length);
    const statusDotTitleElements: SVGTitleElement[] = new Array(nodes.length);
    const nodeTitleElements: SVGTitleElement[] = new Array(nodes.length);
    const labelRectElements: SVGRectElement[] = new Array(nodes.length);
    const labelTextElements: SVGTextElement[] = new Array(nodes.length);
    const roleLabelElements: Array<SVGTextElement | null> = new Array(nodes.length).fill(null);
    const leaderElements: Array<SVGLineElement | null> = new Array(nodes.length).fill(null);
    const labelBaseRectY = new Float64Array(nodes.length);
    const roleBaseY = new Float64Array(nodes.length);
    const labelOffsets = new Float64Array(nodes.length).fill(39);
    const nodeIndex = new Map<string, number>();
    const deviceLabelBounds = new Map<string, TopologyLabelRect>();
    const selectionRingMap = new Map<string, SVGCircleElement>();
    const iconFallbackMap = new Map<string, SVGCircleElement>();
    const formatNodeTitleText = (d: Device) => {
      const addr = String(d.ip_address || '').trim();
      return d.is_unmanaged
        ? `${d.hostname} | LLDP 邻居 | 未通过管理 IP、序列号或主机名匹配到 CMDB 设备${addr ? ` | ${addr}` : ''}`
        : [d.hostname, getLayerTone(d).label, String(d.platform || '').trim(), addr].filter(Boolean).join(' | ');
    };
    const syncAnomalyBadge = (gEl: SVGGElement, d: Device, insertBeforeEl: ChildNode | null) => {
      const existing = gEl.querySelector<SVGGElement>('.node-collection-anomaly-badge');
      if (!hasTopologyCollectionAnomaly(d)) {
        existing?.remove();
        return;
      }
      const anomalyState = String(d.topology_collection_status || 'partial').toLowerCase();
      const badgeColor = anomalyState === 'failed' ? '#e11d48' : '#d97706';
      const tipText = topologyCollectionTooltip(d);
      if (existing) {
        existing.setAttribute('data-anomaly-status', anomalyState);
        existing.querySelector('polygon')?.setAttribute('fill', badgeColor);
        const titleEl = existing.querySelector('title');
        if (titleEl) titleEl.textContent = tipText;
        return;
      }
      const badge = document.createElementNS(SVG_NS, 'g');
      badge.setAttribute('class', 'node-collection-anomaly-badge');
      badge.setAttribute('data-anomaly-status', anomalyState);
      badge.setAttribute('transform', 'translate(18,18)');
      // Distinct diamond shape at bottom-right separates collection quality from status circle (top-right) & alert pill (top-left)
      const diamond = document.createElementNS(SVG_NS, 'polygon');
      diamond.setAttribute('points', '0,-7.5 7.5,0 0,7.5 -7.5,0');
      diamond.setAttribute('fill', badgeColor);
      diamond.setAttribute('stroke', '#ffffff');
      diamond.setAttribute('stroke-width', '1.4');
      const bt = document.createElementNS(SVG_NS, 'text');
      bt.setAttribute('text-anchor', 'middle');
      bt.setAttribute('dominant-baseline', 'central');
      bt.setAttribute('y', '-0.2');
      bt.setAttribute('fill', '#ffffff');
      bt.setAttribute('font-size', '8.5px');
      bt.setAttribute('font-weight', '900');
      bt.setAttribute('pointer-events', 'none');
      bt.textContent = '!';
      const bTitle = document.createElementNS(SVG_NS, 'title');
      bTitle.textContent = tipText;
      badge.append(diamond, bt, bTitle);
      if (insertBeforeEl) gEl.insertBefore(badge, insertBeforeEl);
      else gEl.appendChild(badge);
    };
    const syncAlertBadge = (gEl: SVGGElement, d: Device, insertBeforeEl: ChildNode | null) => {
      const existing = gEl.querySelector<SVGGElement>('.node-alert-count-badge');
      const count = Math.max(0, Math.floor(Number(d.open_alert_count || 0)));
      if (count <= 0) {
        existing?.remove();
        return;
      }
      const criticalCount = Math.max(0, Math.floor(Number(d.critical_open_alerts || 0)));
      const textValue = count > 99 ? '99+' : String(count);
      const pillW = Math.max(16, textValue.length * 6 + 8);
      const fill = criticalCount > 0 ? '#dc2626' : '#ea580c';
      const tipText = graphZh
        ? `未处理告警：${count} 条${criticalCount > 0 ? `（含严重 ${criticalCount} 条）` : ''}`
        : `Open alerts: ${count}${criticalCount > 0 ? ` (${criticalCount} critical)` : ''}`;
      if (existing) {
        existing.setAttribute('data-alert-count', String(count));
        const rectEl = existing.querySelector('rect');
        if (rectEl) {
          rectEl.setAttribute('x', String(-pillW / 2));
          rectEl.setAttribute('width', String(pillW));
          rectEl.setAttribute('fill', fill);
        }
        const txtEl = existing.querySelector('text');
        if (txtEl) txtEl.textContent = textValue;
        const titleEl = existing.querySelector('title');
        if (titleEl) titleEl.textContent = tipText;
        return;
      }
      // Distinct rounded pill at top-left separates open alert count from status dot (top-right) & collection diamond (bottom-right)
      const badge = document.createElementNS(SVG_NS, 'g');
      badge.setAttribute('class', 'node-alert-count-badge');
      badge.setAttribute('data-alert-count', String(count));
      badge.setAttribute('transform', 'translate(-18,-18)');
      const rectEl = document.createElementNS(SVG_NS, 'rect');
      rectEl.setAttribute('x', String(-pillW / 2));
      rectEl.setAttribute('y', '-7');
      rectEl.setAttribute('width', String(pillW));
      rectEl.setAttribute('height', '14');
      rectEl.setAttribute('rx', '6.5');
      rectEl.setAttribute('fill', fill);
      rectEl.setAttribute('stroke', '#ffffff');
      rectEl.setAttribute('stroke-width', '1.4');
      const txtEl = document.createElementNS(SVG_NS, 'text');
      txtEl.setAttribute('text-anchor', 'middle');
      txtEl.setAttribute('dominant-baseline', 'central');
      txtEl.setAttribute('y', '0.2');
      txtEl.setAttribute('fill', '#ffffff');
      txtEl.setAttribute('font-family', FONT_SANS);
      txtEl.setAttribute('font-size', '8.5px');
      txtEl.setAttribute('font-weight', '800');
      txtEl.setAttribute('pointer-events', 'none');
      txtEl.textContent = textValue;
      const bTitle = document.createElementNS(SVG_NS, 'title');
      bTitle.textContent = tipText;
      badge.append(rectEl, txtEl, bTitle);
      if (insertBeforeEl) gEl.insertBefore(badge, insertBeforeEl);
      else gEl.appendChild(badge);
    };
    const useSharedIconDefs = devices.length >= TOPOLOGY_SHARED_ICON_DEFS_THRESHOLD;
    const defsEl = defs.node()!;
    const iconScenePrefix = useSharedIconDefs ? `topo-icon-${++topologyIconSceneCounter}-` : '';
    const sharedIconIds = new Map<string, string>();
    let sharedIconSeq = 0;
    const resolveSafeRenderIconUrl = (device: LayoutNode): string | undefined => {
      if (!device.iconUrl) return undefined;
      if (isSafeLocalTopologyIconUrl(device.iconUrl)) return device.iconUrl;
      return getBuiltInTopologyIconUrl(getTopologyDeviceIconType(device));
    };
    const ensureSharedIconId = (device: LayoutNode): string | null => {
      const safeUrl = resolveSafeRenderIconUrl(device);
      if (!safeUrl) return null;
      const iconType = getTopologyDeviceIconType(device);
      const size = getTopologyIconDimensions(iconType);
      const cacheKey = `${safeUrl}|${size.width}x${size.height}`;
      let id = sharedIconIds.get(cacheKey);
      if (!id) {
        id = `${iconScenePrefix}${sharedIconSeq++}`;
        sharedIconIds.set(cacheKey, id);
        const img = document.createElementNS(SVG_NS, 'image');
        img.setAttribute('id', id);
        img.setAttribute('href', safeUrl);
        img.setAttribute('x', String(-size.width / 2));
        img.setAttribute('y', String(-size.height / 2));
        img.setAttribute('width', String(size.width));
        img.setAttribute('height', String(size.height));
        img.setAttribute('preserveAspectRatio', 'xMidYMid meet');
        img.setAttribute('pointer-events', 'all');
        img.addEventListener('error', () => {
          const fb = resolveTopologyIconErrorFallback(device, img.getAttribute('href'));
          if (fb && fb !== img.getAttribute('href')) img.setAttribute('href', fb);
        });
        defsEl.appendChild(img);
      }
      return id;
    };
    const mountIconIntoNode = (gEl: SVGGElement, d: LayoutNode, insertBeforeEl: ChildNode | null) => {
      // Remove any previous fallback circle, icon <image>/<use>, or unmanaged '?' text
      const prevFallback = iconFallbackMap.get(d.id);
      if (prevFallback) { prevFallback.remove(); iconFallbackMap.delete(d.id); }
      gEl.querySelector('.topology-device-icon')?.remove();
      gEl.querySelector('.topology-device-unmanaged-mark')?.remove();
      const safeUrl = resolveSafeRenderIconUrl(d);
      if (d.is_unmanaged || !safeUrl) {
        const fb = document.createElementNS(SVG_NS, 'circle');
        fb.setAttribute('class', 'topology-device-icon-fallback');
        fb.setAttribute('r', '20');
        fb.setAttribute('fill', d.is_unmanaged ? 'rgba(241,245,249,0.96)' : getNodeTone(d).fill);
        fb.setAttribute('stroke', d.is_unmanaged ? '#94a3b8' : getNodeTone(d).stroke);
        fb.setAttribute('stroke-width', d.is_unmanaged ? '1.5' : '2');
        if (d.is_unmanaged) fb.setAttribute('stroke-dasharray', '3,2');
        fb.style.cursor = 'pointer';
        gEl.insertBefore(fb, insertBeforeEl);
        iconFallbackMap.set(d.id, fb);
      }
      if (safeUrl) {
        if (useSharedIconDefs) {
          const iconId = ensureSharedIconId(d);
          if (iconId) {
            const useEl = document.createElementNS(SVG_NS, 'use');
            useEl.setAttribute('class', 'topology-device-icon');
            useEl.setAttribute('href', `#${iconId}`);
            useEl.setAttribute('shape-rendering', 'geometricPrecision');
            useEl.setAttribute('pointer-events', 'all');
            useEl.style.cursor = 'pointer';
            if (d.is_unmanaged) {
              useEl.style.filter = 'grayscale(1)';
              useEl.style.opacity = '0.72';
            }
            gEl.insertBefore(useEl, insertBeforeEl);
          }
        } else {
          const iconType = getTopologyDeviceIconType(d);
          const size = getTopologyIconDimensions(iconType);
          const img = document.createElementNS(SVG_NS, 'image');
          img.setAttribute('class', 'topology-device-icon');
          img.setAttribute('href', safeUrl);
          img.setAttribute('x', String(-size.width / 2));
          img.setAttribute('y', String(-size.height / 2));
          img.setAttribute('width', String(size.width));
          img.setAttribute('height', String(size.height));
          img.setAttribute('preserveAspectRatio', 'xMidYMid meet');
          img.setAttribute('shape-rendering', 'geometricPrecision');
          img.setAttribute('pointer-events', 'all');
          img.style.cursor = 'pointer';
          if (d.is_unmanaged) {
            img.style.filter = 'grayscale(1)';
            img.style.opacity = '0.72';
          }
          gEl.insertBefore(img, insertBeforeEl);
        }
      } else if (d.is_unmanaged) {
        const qText = document.createElementNS(SVG_NS, 'text');
        qText.setAttribute('class', 'topology-device-unmanaged-mark');
        qText.setAttribute('text-anchor', 'middle');
        qText.setAttribute('dominant-baseline', 'central');
        qText.setAttribute('fill', '#64748b');
        qText.setAttribute('font-family', FONT_SANS);
        qText.setAttribute('font-size', '18px');
        qText.setAttribute('font-weight', '700');
        qText.setAttribute('pointer-events', 'none');
        qText.textContent = '?';
        gEl.insertBefore(qText, insertBeforeEl);
      }
    };
    const nodeFragment = document.createDocumentFragment();
    for (let i = 0; i < nodes.length; i += 1) {
      const d = nodes[i];
      nodeIndex.set(d.id, i);
      const gEl = document.createElementNS(SVG_NS, 'g');
      gEl.setAttribute('class', 'topology-node');
      gEl.setAttribute('transform', `translate(${d.x},${d.y})`);
      gEl.style.cursor = 'grab';
      (gEl as unknown as { __data__: LayoutNode }).__data__ = d;
      // Status dot (+ static <title>)
      const statusDot = document.createElementNS(SVG_NS, 'circle');
      statusDot.setAttribute('class', 'node-status-dot');
      statusDot.setAttribute('data-status', String(d.status || 'unknown'));
      statusDot.setAttribute('r', '4.5');
      statusDot.setAttribute('cx', '13');
      statusDot.setAttribute('cy', '-17');
      statusDot.setAttribute('fill', getDeviceStatusColor(d));
      statusDot.setAttribute('stroke', '#ffffff');
      statusDot.setAttribute('stroke-width', '1.5');
      const dotTitle = document.createElementNS(SVG_NS, 'title');
      dotTitle.textContent = `设备状态：${getDeviceStatusLabel(d)} · 未处理告警：${Number(d.open_alert_count || 0)} 条`;
      statusDot.appendChild(dotTitle);
      gEl.appendChild(statusDot);
      statusDotElements[i] = statusDot;
      statusDotTitleElements[i] = dotTitle;
      // Direct <image> icon (zero Shadow DOM overhead, shared URL string, delegated error fallback on nodeLayer)
      mountIconIntoNode(gEl, d, statusDot);
      syncAlertBadge(gEl, d, null);
      syncAnomalyBadge(gEl, d, null);
      // Flattened label elements (directly inside g.topology-node, avoiding 10k nested transform groups)
      const lines = labelLinesById.get(d.id);
      const labelRect = document.createElementNS(SVG_NS, 'rect');
      labelRect.setAttribute('class', 'topology-device-label-bg');
      labelRect.setAttribute('rx', '4');
      labelRect.setAttribute('fill', '#ffffff');
      labelRect.setAttribute('stroke', '#e2e8f0');
      labelRect.setAttribute('stroke-width', '1');
      const labelText = document.createElementNS(SVG_NS, 'text');
      labelText.setAttribute('class', 'topology-device-label-text');
      labelText.setAttribute('y', useCanvasEdges ? String(39 + 7.5) : '7.5');
      labelText.setAttribute('text-anchor', 'middle');
      labelText.setAttribute('dominant-baseline', 'middle');
      labelText.setAttribute('fill', d.is_unmanaged ? '#64748b' : '#0f172a');
      labelText.setAttribute('font-family', FONT_SANS);
      labelText.setAttribute('font-size', '12.5px');
      labelText.setAttribute('font-weight', '800');
      if (lines?.length === 1) {
        labelText.textContent = lines[0];
      } else if (lines && lines.length > 1) {
        for (let li = 0; li < lines.length; li += 1) {
          const ts = document.createElementNS(SVG_NS, 'tspan');
          ts.setAttribute('x', '0');
          ts.setAttribute('dy', li === 0 ? `${-((lines.length - 1) * 0.55)}em` : '1.1em');
          ts.textContent = lines[li];
          labelText.appendChild(ts);
        }
      }
      const rY = 31 + Math.max(0, (lines?.length ?? 1) - 1) * 14;
      roleBaseY[i] = rY;
      if (useCanvasEdges) {
        const bbox = measureTopologyHostnameBox(lines, measureEnv);
        const bw = Math.max(56, Math.ceil(bbox.width + 16)), bh = Math.max(20, Math.ceil(bbox.height + 8));
        labelBaseRectY[i] = bbox.y - 4;
        labelRect.setAttribute('x', String(-bw / 2));
        labelRect.setAttribute('y', String(39 + bbox.y - 4));
        labelRect.setAttribute('width', String(bw));
        labelRect.setAttribute('height', String(bh));
        if (String(d.hostname || '').trim()) {
          const top = Math.min(bbox.y - 4, showNodeRoleLabels ? rY - 10 : bbox.y - 4);
          const bot = Math.max(bbox.y + bbox.height + 4, showNodeRoleLabels ? rY + 7 : bbox.y + bbox.height + 4);
          deviceLabelBounds.set(String(d.id), { x: 0, width: bw, y: (top + bot) / 2, height: bot - top });
        }
      } else {
        labelRect.setAttribute('x', '-30');
        labelRect.setAttribute('y', String(39 - 3));
        labelRect.setAttribute('width', '60');
        labelRect.setAttribute('height', '20');
      }
      gEl.append(labelRect, labelText);
      if (showNodeRoleLabels) {
        const tone = getLayerTone(d);
        const roleTxt = document.createElementNS(SVG_NS, 'text');
        roleTxt.setAttribute('class', 'topology-device-role-label');
        roleTxt.setAttribute('y', String(39 + rY));
        roleTxt.setAttribute('text-anchor', 'middle');
        roleTxt.setAttribute('fill', tone.color);
        roleTxt.setAttribute('font-family', FONT_SANS);
        roleTxt.setAttribute('font-size', '9px');
        roleTxt.setAttribute('font-weight', '800');
        roleTxt.setAttribute('letter-spacing', '0.12em');
        roleTxt.setAttribute('paint-order', 'stroke');
        roleTxt.setAttribute('stroke', '#ffffff');
        roleTxt.setAttribute('stroke-width', '2.5');
        roleTxt.textContent = tone.label;
        gEl.appendChild(roleTxt);
        roleLabelElements[i] = roleTxt;
      }
      const nodeTitle = document.createElementNS(SVG_NS, 'title');
      nodeTitle.textContent = formatNodeTitleText(d);
      gEl.appendChild(nodeTitle);
      nodeTitleElements[i] = nodeTitle;
      nodeElements[i] = gEl;
      labelRectElements[i] = labelRect;
      labelTextElements[i] = labelText;
      nodeFragment.appendChild(gEl);
    }
    nodeLayer.node()!.appendChild(nodeFragment);
    // Small SVG graphs (<=150 nodes): keep exact getBBox measurement in a batched read/write pass
    if (!useCanvasEdges) {
      const nameBoxes = labelTextElements.map((el) => {
        let bbox = { x: -24, y: -6, width: 48, height: 14 };
        try { const b = el.getBBox(); if (b && (b.width > 0 || b.height > 0)) bbox = b; } catch { /* jsdom */ }
        return bbox;
      });
      for (let i = 0; i < nodes.length; i += 1) {
        const d = nodes[i], bbox = nameBoxes[i];
        const bw = Math.max(56, Math.ceil(bbox.width + 16)), bh = Math.max(20, Math.ceil(bbox.height + 8));
        labelBaseRectY[i] = bbox.y - 4;
        const rectEl = labelRectElements[i];
        rectEl.setAttribute('x', String(-bw / 2));
        rectEl.setAttribute('y', String(39 + bbox.y - 4));
        rectEl.setAttribute('width', String(bw));
        rectEl.setAttribute('height', String(bh));
        labelTextElements[i].setAttribute('y', String(39 + 7.5));
        if (!String(d.hostname || '').trim()) continue;
        const rY = roleBaseY[i];
        const top = Math.min(bbox.y - 4, showNodeRoleLabels ? rY - 10 : bbox.y - 4);
        const bot = Math.max(bbox.y + bbox.height + 4, showNodeRoleLabels ? rY + 7 : bbox.y + bbox.height + 4);
        deviceLabelBounds.set(String(d.id), { x: 0, width: bw, y: (top + bot) / 2, height: bot - top });
      }
    }
    const node = d3.selectAll<SVGGElement, LayoutNode>(nodeElements);
    const closestNodeEl = (target: EventTarget | null): SVGGElement | null => {
      const raw = target as Node | null;
      if (!raw) return null;
      const el = raw.nodeType === 1 ? (raw as Element) : raw.parentElement;
      return el?.closest?.<SVGGElement>('.topology-node') ?? null;
    };
    const eventNode = (event: Event) => {
      const el = closestNodeEl(event.target);
      return el ? d3.select<SVGGElement, LayoutNode>(el).datum() : undefined;
    };
    // Delegate D3 drag onto nodeLayer (2 listeners total instead of 20k per-node listeners)
    const delegatedDrag = d3.drag<SVGGElement, unknown, LayoutNode | undefined>()
      .container(g.node()!)
      .clickDistance(3)
      .filter((e: any) => {
        if (e.ctrlKey || e.shiftKey || shiftPressedRef.current || spacePressedRef.current) return false;
        if (e.button && e.button !== 0) return false;
        const t = e.changedTouches?.[0]?.target ?? e.target;
        return Boolean(closestNodeEl(t));
      })
      .subject((event: any) => {
        const src = event.sourceEvent;
        const t = src?.changedTouches?.[0]?.target ?? src?.target;
        const el = closestNodeEl(t);
        return el ? d3.select<SVGGElement, LayoutNode>(el).datum() : undefined;
      })
      .on('start', dragstarted)
      .on('drag', dragged)
      .on('end', dragended);
    nodeLayer.call(delegatedDrag as any);
    // Use native addEventListener on nodeLayer to avoid D3 .on('click') overriding or mis-typing
    const onNodeLayerClick = (event: MouseEvent) => {
      const d = eventNode(event);
      if (!d) return;
      if (event.shiftKey || event.ctrlKey || event.metaKey) {
        setSelectedNodeIds(cur => cur.includes(d.id) ? cur.filter(id => id !== d.id) : [...cur, d.id]);
        return;
      }
      setSelectedNodeIds([d.id]);
      updateHoverCard(event, d);
      onNodeClickRef.current?.(d);
    };
    const onNodeLayerPointerEnterLeave = (event: PointerEvent) => {
      if (!(event.target as Element)?.classList?.contains('topology-node')) return;
      const d = eventNode(event);
      if (event.type === 'pointerleave') clearDeviceHoverFocus();
      else if (d) updateDeviceHoverFocus(d);
    };
    const onNodeLayerPointerMove = (event: PointerEvent) => {
      const d = eventNode(event);
      if (d) updateDeviceHoverFocus(d);
    };
    const onNodeLayerContextMenu = (event: MouseEvent) => {
      const handler = onDeviceContextMenuRef.current;
      if (!handler) return;
      const d = eventNode(event);
      if (!d) return;
      event.preventDefault();
      event.stopPropagation();
      handler(d, { x: event.clientX, y: event.clientY });
    };
    const nodeLayerEl = nodeLayer.node()!;
    nodeLayerEl.addEventListener('click', onNodeLayerClick);
    nodeLayerEl.addEventListener('contextmenu', onNodeLayerContextMenu);
    nodeLayerEl.addEventListener('pointerenter', onNodeLayerPointerEnterLeave, true);
    nodeLayerEl.addEventListener('pointerleave', onNodeLayerPointerEnterLeave, true);
    nodeLayerEl.addEventListener('pointermove', onNodeLayerPointerMove);
    // Delegated icon image error fallback (1 capture listener instead of 10k per-image listeners)
    const onIconImageError = (event: Event) => {
      const img = event.target as SVGImageElement | null;
      if (!img || img.tagName?.toLowerCase() !== 'image' || !img.classList?.contains('topology-device-icon')) return;
      const gEl = closestNodeEl(img);
      const d = gEl ? d3.select<SVGGElement, LayoutNode>(gEl).datum() : undefined;
      if (!d) return;
      const fb = resolveTopologyIconErrorFallback(d, img.getAttribute('href'));
      if (fb && fb !== img.getAttribute('href')) img.setAttribute('href', fb);
    };
    nodeLayer.node()!.addEventListener('error', onIconImageError, true);
    const refreshIcons = (getUrl: (d: Device) => string | undefined) => {
      for (let i = 0; i < nodes.length; i += 1) {
        const d = nodes[i];
        const url = getUrl(d);
        if (url === d.iconUrl) continue;
        d.iconUrl = url;
        const gEl = nodeElements[i];
        const statusDot = statusDotElements[i] || gEl.querySelector('.node-status-dot');
        mountIconIntoNode(gEl, d, statusDot);
      }
    };
    portLayer.raise();
    // Interactive state helpers (shared by O(1) effect, hover, drag, and Canvas edge layer)
    const getEndpointId = (ep: any) => String(ep?.id || ep || '');
    const backboneIds = new Set(nodes.filter(n => BACKBONE_ROLES.has(topologyDeviceRole(n))).map(n => n.id));
    const buildOverlayMatchers = () => {
      const st = interactiveStateRef.current;
      const impact = st.impactHighlight;
      const path = st.pathHighlight;
      const impactCategoryById = new Map<string, ImpactCategoryKey>();
      if (impact) {
        const assign = (ids: string[] | undefined, cat: ImpactCategoryKey) => {
          if (!ids) return;
          for (let i = 0; i < ids.length; i += 1) {
            if (!impactCategoryById.has(ids[i])) impactCategoryById.set(ids[i], cat);
          }
        };
        assign(impact.targetIds, 'target');
        assign(impact.directAdjacentIds, 'direct_adjacent');
        assign(impact.potentialImpactIds, 'potential_impact');
        assign(impact.alternatePathIds, 'alternate_path');
        assign(impact.insufficientEvidenceIds, 'insufficient_evidence');
      }
      const impactEdgeKeys = new Set<string>(impact?.affectedEdgeKeys || []);
      const pathHopById = new Map<string, number>();
      const pathHopPairs = new Set<string>();
      if (path?.hopDeviceIds?.length) {
        for (let i = 0; i < path.hopDeviceIds.length; i += 1) {
          const id = path.hopDeviceIds[i];
          if (!pathHopById.has(id)) pathHopById.set(id, i + 1);
          if (i + 1 < path.hopDeviceIds.length) {
            const a = path.hopDeviceIds[i], b = path.hopDeviceIds[i + 1];
            pathHopPairs.add(a <= b ? `${a}::${b}` : `${b}::${a}`);
          }
        }
      }
      const pathEdgeKeys = new Set<string>(path?.hopEdgeKeys || []);
      const isImpactEdge = (item: any) => {
        if (!impact || impactCategoryById.size === 0) return false;
        const key = String(item.link_key || item.id || '');
        if (impactEdgeKeys.size > 0) return Boolean(key && impactEdgeKeys.has(key));
        const sId = getEndpointId(item.source), tId = getEndpointId(item.target);
        return impactCategoryById.has(sId) && impactCategoryById.has(tId);
      };
      const isPathEdge = (item: any) => {
        if (!path || pathHopById.size === 0) return false;
        const key = String(item.link_key || item.id || '');
        if (pathEdgeKeys.size > 0) return Boolean(key && pathEdgeKeys.has(key));
        const sId = getEndpointId(item.source), tId = getEndpointId(item.target);
        const pair = sId <= tId ? `${sId}::${tId}` : `${tId}::${sId}`;
        return pathHopPairs.has(pair);
      };
      return {
        impact, path, impactCategoryById, pathHopById,
        hasImpact: impactCategoryById.size > 0 || impactEdgeKeys.size > 0,
        hasPath: pathHopById.size > 0 || pathEdgeKeys.size > 0,
        isImpactEdge, isPathEdge,
      };
    };
    const evaluateFocusState = (hoverDevId: string | null) => {
      const st = interactiveStateRef.current;
      const overlays = buildOverlayMatchers();
      const selSet = new Set(st.selectedNodeIds.filter((id) => activeDeviceIds.has(id)));
      const selNeighbors = new Set([...selSet].flatMap((id) => [...(neighborMap.get(id) ?? [])]));
      const hasFocus = selSet.size > 0;
      const isSelLink = (item: any) => Boolean(st.selectedLinkKey && (item.link_key === st.selectedLinkKey || item.id === st.selectedLinkKey));
      const isFocused = (item: any) => isSelLink(item) || selSet.has(getEndpointId(item.source)) || selSet.has(getEndpointId(item.target));
      const focusActive = (hasFocus || Boolean(st.selectedLinkKey)) && d3Links.some(isFocused);
      const isVisible = (item: any) => {
        const sId = getEndpointId(item.source), tId = getEndpointId(item.target);
        const touchesHover = hoverDevId === sId || hoverDevId === tId;
        if (isFocused(item) || overlays.isImpactEdge(item) || overlays.isPathEdge(item)) return true;
        if (st.showAllLinks) return focusActive || !hoverDevId || touchesHover;
        return touchesHover || (backboneIds.has(sId) && backboneIds.has(tId));
      };
      const showPortFor = (item: any) => {
        const isHov = Boolean(st.hoveredLinkId && (item.link_key === st.hoveredLinkId || item.id === st.hoveredLinkId));
        const sId = getEndpointId(item.source), tId = getEndpointId(item.target);
        const touchesSearch = Boolean(st.searchFocusedNodeId && (sId === st.searchFocusedNodeId || tId === st.searchFocusedNodeId));
        const touchesOverlay = overlays.isPathEdge(item) || overlays.isImpactEdge(item);
        return shouldShowTopologyLinkPorts({
          smartDetailMode: st.smartDetailMode,
          tier: lodTierRef.current,
          portLabelMode: st.portLabelMode,
          isSelectedOrFocused: isFocused(item),
          isHovered: isHov,
          touchesSearchFocused: touchesSearch,
          touchesOverlayHighlight: touchesOverlay,
        });
      };
      return { selSet, selNeighbors, hasFocus, isFocused, focusActive, isVisible, showPortFor, overlays };
    };
    const getPortLabelAnchor = (item: any, ep: 'source' | 'target', offset: number) => {
      const s = item.source, t = item.target;
      const dx = t.x - s.x, dy = t.y - s.y, rawDist = Math.hypot(dx, dy);
      const pt = ep === 'source' ? s : t, dir = ep === 'source' ? 1 : -1;
      if (rawDist < 1) {
        // Zero-length edge fallback: emit orthogonal unit vectors so fan placement works cleanly
        return { x: pt.x + dir * 28, y: pt.y + (offset || -14 * dir), normal: { x: 0, y: dir }, tangent: { x: dir, y: 0 } };
      }
      const reverseNormal = s.id !== undefined && t.id !== undefined ? String(s.id) > String(t.id) : (dx < 0 || (dx === 0 && dy < 0));
      const signedOffset = reverseNormal ? -offset : offset;
      const uX = dx / rawDist, uY = dy / rawDist, pX = -uY, pY = uX;
      if (isRealAggregationLink(item)) {
        const po = getPortDisplayLabel(item, 'source') === getPortDisplayLabel(item, 'target') ? 0 : 13 * dir;
        return { x: (s.x + t.x) / 2 + pX * po, y: (s.y + t.y) / 2 + pY * po, normal: { x: pX, y: pY }, tangent: { x: uX * dir, y: uY * dir } };
      }
      if (Math.abs(uY) < 0.4) return { x: pt.x + uX * 58 * dir + pX * signedOffset, y: pt.y + pY * signedOffset + (signedOffset > 0 ? 10 : -10), normal: { x: pX, y: pY }, tangent: { x: uX * dir, y: uY * dir } };
      if (Math.abs(dx) < 12) {
        const out = pt.x < width / 2 ? -1 : 1;
        return { x: pt.x + out * 62, y: pt.y + dir * (uY > 0 ? 18 : -18) + pY * signedOffset, normal: { x: out, y: 0 }, tangent: { x: 0, y: uY * dir } };
      }
      return { x: pt.x + uX * 68 * dir + pX * signedOffset, y: pt.y + uY * 68 * dir + pY * signedOffset, normal: { x: pX, y: pY }, tangent: { x: uX * dir, y: uY * dir } };
    };
    const readTextBox = (el: SVGTextElement, fallback: string) => {
      try { const b = el.getBBox(); if (b && (b.width > 0 || b.height > 0)) return b; } catch { /* jsdom */ }
      return { x: -estimateTextWidth(fallback) / 2, y: -6, width: Math.max(1, estimateTextWidth(fallback)), height: 12 };
    };
    const updatePortLabelPositions = (hoverDevId: string | null) => {
      if (!portElements) return;
      const { sourcePortLabelGroup, targetPortLabelGroup, sourcePortLabel, targetPortLabel } = portElements;
      const { isVisible, showPortFor } = evaluateFocusState(hoverDevId);
      const st = interactiveStateRef.current;
      const glyphBounds = nodes.map((n) => ({ x: n.x, y: n.y, width: 52, height: 52 }));
      const srcSizes = new Map<string, { width: number; height: number }>();
      const tgtSizes = new Map<string, { width: number; height: number }>();
      const backgrounds: Array<{ group: SVGGElement; box: TopologyLabelRect }> = [];
      const measurePortLabels = (sel: d3.Selection<SVGTextElement, any, SVGGElement, unknown>, out: Map<string, { width: number; height: number }>) => {
        sel.each(function (item: any, i: number) {
          const t = String(this.textContent || '').trim();
          if (!t) return;
          const b = readTextBox(this, t);
          out.set(getLinkIdentity(item, originalIndex.get(item) ?? i), { width: b.width, height: b.height });
          backgrounds.push({ group: this.parentNode as SVGGElement, box: b });
        });
      };
      measurePortLabels(sourcePortLabel, srcSizes);
      measurePortLabels(targetPortLabel, tgtSizes);
      for (const { group, box } of backgrounds) {
        d3.select(group).select('rect').attr('x', box.x - 5).attr('y', box.y - 2).attr('width', box.width + 10).attr('height', box.height + 4);
      }
      const cands = activePorts.flatMap((item: any, i: number) => {
        if (dragStateRef.current.moved || !showPortFor(item) || !isVisible(item)) return [];
        const key = getLinkIdentity(item, originalIndex.get(item) ?? i), off = getOffset(item, originalIndex.get(item) ?? i);
        const prio = (item.link_key === st.selectedLinkKey || item.id === st.selectedLinkKey) ? 200 : (item.link_key === st.hoveredLinkId || item.id === st.hoveredLinkId) ? 150 : 10;
        const sText = getPortDisplayLabel(item, 'source'), tText = getPortDisplayLabel(item, 'target');
        const out: any[] = [];
        const ss = srcSizes.get(key), ts = tgtSizes.get(key);
        if (sText && ss) out.push({ id: `${key}:source`, ...getPortLabelAnchor(item, 'source', off), ...ss, priority: prio });
        if (tText && ts && !(isRealAggregationLink(item) && sText === tText)) out.push({ id: `${key}:target`, ...getPortLabelAnchor(item, 'target', off), ...ts, priority: prio });
        return out;
      });
      const placements = cands.length
        ? resolveTopologyPortLabelPlacements(cands, [...glyphBounds, ...deviceLabelBoundsRef.current], {
          bounds: { minX: Math.min(8, ...nodes.map((n) => n.x - 96)), maxX: Math.max(width - 8, ...nodes.map((n) => n.x + 96)), minY: Math.min(18, ...nodes.map((n) => n.y - 64)), maxY: Math.max(height - 18, ...nodes.map((n) => n.y + 64)) },
          gap: 5, hideOnCollision: true,
        })
        : {};
      sourcePortLabelGroup
        .attr('transform', (d: any, i: number) => { const p = placements[`${getLinkIdentity(d, originalIndex.get(d) ?? i)}:source`] ?? getPortLabelAnchor(d, 'source', getOffset(d, originalIndex.get(d) ?? i)); return `translate(${p.x},${p.y})`; })
        .style('display', (d: any, i: number) => placements[`${getLinkIdentity(d, originalIndex.get(d) ?? i)}:source`]?.hidden ? 'none' : null);
      targetPortLabelGroup
        .attr('transform', (d: any, i: number) => { const p = placements[`${getLinkIdentity(d, originalIndex.get(d) ?? i)}:target`] ?? getPortLabelAnchor(d, 'target', getOffset(d, originalIndex.get(d) ?? i)); return `translate(${p.x},${p.y})`; })
        .style('display', (d: any, i: number) => (isRealAggregationLink(d) && getPortDisplayLabel(d, 'source') === getPortDisplayLabel(d, 'target')) || placements[`${getLinkIdentity(d, originalIndex.get(d) ?? i)}:target`]?.hidden ? 'none' : null);
    };
    // Hardware-accelerated 2D Canvas edge pass for >150 nodes (eliminates thousands of SVG path DOM nodes)
    // Link colour, band and evidence style are refreshed in-place on telemetry/colorMode changes.
    const dashPatterns = new Map<string, number[]>([['', []]]);
    const nodeLinkIndices = new Map<string, number[]>();
    const edgePaint = useCanvasEdges ? d3Links.map((item, i) => {
      const sId = item.source.id, tId = item.target.id;
      let sl = nodeLinkIndices.get(sId); if (!sl) { sl = []; nodeLinkIndices.set(sId, sl); } sl.push(i);
      if (tId !== sId) { let tl = nodeLinkIndices.get(tId); if (!tl) { tl = []; nodeLinkIndices.set(tId, tl); } tl.push(i); }
      const { color, width, semantic } = getTopologyLinkStyle(item, interactiveStateRef.current.linkColorMode);
      const dash = getTopologyLinkDash(item);
      if (!dashPatterns.has(dash)) dashPatterns.set(dash, dash.split(/[,\s]+/).map(Number).filter(Number.isFinite));
      const dashArr = dashPatterns.get(dash)!;
      const dashPeriod = dashArr.reduce((sum, v) => sum + v, 0);
      return {
        color, width, offset: getOffset(item, i), dash: dashArr, dashPeriod,
        isDown: semantic.isDown, isAggregate: semantic.isAggregate,
      };
    }) : [];
    const EMPTY_DASH: number[] = [];
    // During a single-node drag, same-colour strokes commute. Keep a
    // temporary viewport (bounded to <=8 MiB even at DPR=2) for all non-incident edges.
    // Mixed colours keep the original stacking order and full redraw.
    let cacheableEdges = edgePaint.length >= 1000 && edgePaint.every(p => p.color === edgePaint[0].color && !p.isDown && !p.isAggregate);
    let dragBackdrop: HTMLCanvasElement | undefined;
    let dragBackdropTargetW = 0;
    let dragBackdropTargetH = 0;
    const clearDragBackdrop = () => {
      if (dragBackdrop) dragBackdrop.width = dragBackdrop.height = 0;
      dragBackdrop = undefined;
      dragBackdropTargetW = 0;
      dragBackdropTargetH = 0;
    };
    const refreshEdgePaintStyles = (mode: LinkColorMode) => {
      if (useCanvasEdges) {
        let sameColor = edgePaint.length >= 1000;
        const firstColor = edgePaint.length > 0 ? getTopologyLinkStyle(d3Links[0], mode).color : '';
        for (let i = 0; i < d3Links.length; i += 1) {
          const item = d3Links[i];
          const st = getTopologyLinkStyle(item, mode);
          const dash = getTopologyLinkDash(item);
          if (!dashPatterns.has(dash)) dashPatterns.set(dash, dash.split(/[,\s]+/).map(Number).filter(Number.isFinite));
          const dashArr = dashPatterns.get(dash)!;
          edgePaint[i].color = st.color;
          edgePaint[i].width = st.width;
          edgePaint[i].dash = dashArr;
          edgePaint[i].dashPeriod = dashArr.reduce((sum, v) => sum + v, 0);
          edgePaint[i].isDown = st.semantic.isDown;
          edgePaint[i].isAggregate = st.semantic.isAggregate;
          if (sameColor && (st.color !== firstColor || st.semantic.isDown || st.semantic.isAggregate)) sameColor = false;
        }
        cacheableEdges = sameColor;
        clearDragBackdrop();
      } else if (link && linkHitArea) {
        link
          .attr('stroke', (item: any) => getTopologyLinkStyle(item, mode).color)
          .attr('stroke-dasharray', (item: any) => getTopologyLinkDash(item))
          .attr('data-link-semantic', (item: any) => getTopologyLinkVisualSemantics(item).semanticKind)
          .attr('data-load-state', (item: any) => getTopologyLinkLoadState(item).kind);
        link.select('title').text(getAggregationLinkTitle);
        linkHitArea.select('title').text(getAggregationLinkTitle);
      }
    };
    redrawCanvasEdges = () => {
      const canvas = edgeCanvasRef.current;
      if (!useCanvasEdges || !canvas) return;
      const dpr = typeof window !== 'undefined' ? Math.min(window.devicePixelRatio || 1, 2) : 1;
      const tw = Math.max(1, Math.round(width * dpr)), th = Math.max(1, Math.round(height * dpr));
      if (canvas.width !== tw || canvas.height !== th) { canvas.width = tw; canvas.height = th; }
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      if (dragBackdrop && (paintedTransform !== zoomTransformRef.current || dragBackdropTargetW !== tw || dragBackdropTargetH !== th)) clearDragBackdrop();
      canvas.style.transform = '';
      paintedTransform = zoomTransformRef.current;
      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, width, height);
      const t = zoomTransformRef.current || d3.zoomIdentity;
      ctx.translate(t.x, t.y);
      ctx.scale(t.k, t.k);
      const dragId = dragGroupRef.current?.ids.length === 1 ? dragGroupRef.current.primaryId : null;
      const cacheDrag = Boolean(dragId && cacheableEdges && interactiveStateRef.current.showAllLinks && !hoverFocusIdRef.current && typeof ctx.drawImage === 'function');
      if (!cacheDrag) clearDragBackdrop();
      if (!dragBackdrop) {
        // Paint site/control/role backdrop fills BEFORE edges so edges stay visible above backdrops
        for (let i = 0; i < canvasBackdrops.length; i += 1) {
          const b = canvasBackdrops[i];
          drawCanvasRoundedRect(ctx, b.x, b.y, b.width, b.height, b.rx);
          ctx.fillStyle = b.fill;
          ctx.fill();
        }
      }
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      const invK = 1 / Math.max(t.k, 1e-6);
      const clipPad = 16 * invK;
      const clipMinX = -t.x * invK - clipPad;
      const clipMaxX = (width - t.x) * invK + clipPad;
      const clipMinY = -t.y * invK - clipPad;
      const clipMaxY = (height - t.y) * invK + clipPad;
      const { isFocused, focusActive, isVisible, overlays } = evaluateFocusState(hoverFocusIdRef.current);
      const overlayActive = overlays.hasImpact || overlays.hasPath;
      const dragging = Boolean(dragStateRef.current.id);
      let lastStroke = '';
      let lastWidth = -1;
      let lastAlpha = -1;
      let lastDash: number[] | null = null;
      let lastDashOffset = 0;
      let lastCap: CanvasLineCap = 'round';
      const applyStrokeStyle = (
        color: string, stroke: number, alpha: number, dash: number[], dashOffset: number, cap: CanvasLineCap,
      ) => {
        if (color !== lastStroke) { ctx.strokeStyle = color; lastStroke = color; }
        if (stroke !== lastWidth) { ctx.lineWidth = stroke; lastWidth = stroke; }
        if (alpha !== lastAlpha) { ctx.globalAlpha = alpha; lastAlpha = alpha; }
        if (dash !== lastDash) { ctx.setLineDash(dash); lastDash = dash; }
        if (dashOffset !== lastDashOffset) { ctx.lineDashOffset = dashOffset; lastDashOffset = dashOffset; }
        if (cap !== lastCap) { ctx.lineCap = cap; lastCap = cap; }
      };
      const drawCanvasDownMarker = (mx: number, my: number) => {
        if (typeof ctx.arc !== 'function') return;
        ctx.save();
        ctx.setLineDash(EMPTY_DASH);
        ctx.globalAlpha = 0.96;
        ctx.fillStyle = '#ffffff';
        ctx.strokeStyle = TOPOLOGY_LINK_DOWN_COLOR;
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.arc(mx, my, 5.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(mx - 2.6, my - 2.6);
        ctx.lineTo(mx + 2.6, my + 2.6);
        ctx.moveTo(mx + 2.6, my - 2.6);
        ctx.lineTo(mx - 2.6, my + 2.6);
        ctx.stroke();
        ctx.restore();
        lastStroke = ''; lastWidth = -1; lastAlpha = -1; lastDash = null;
      };
      const paintEdge = (i: number) => {
        const item = d3Links[i];
        if (!isVisible(item)) return;
        const st = edgePaint[i];
        const focused = isFocused(item);
        const onPath = overlays.isPathEdge(item);
        const onImpact = overlays.isImpactEdge(item);
        const overlayHighlighted = onPath || onImpact;
        const strokeColor = onPath
          ? (overlays.path?.complete === false ? '#d97706' : '#0284c7')
          : onImpact
            ? '#dc2626'
            : st.color;
        const stroke = st.width * (overlayHighlighted ? 1.6 : focused ? 1.45 : 1);
        const dashLen = st.dash.length;
        const [ink, gap] = st.dash;
        const period = st.dashPeriod;
        // Integrate subpixel/below-Nyquist dashes over their period instead of
        // tessellating millions of invisible round caps. Resolvable dashes and
        // exported vectors always retain the exact original evidence pattern.
        const subpixel = dashLen === 2 && stroke <= gap && period * t.k * dpr < 2.0;
        const coverage = subpixel ? Math.min(1, (ink + Math.PI * stroke / 4) / period) : 1;
        const baseAlpha = overlayActive
          ? (overlayHighlighted ? 0.98 : 0.22)
          : (!focusActive || focused ? 0.96 : 0.4);
        const alpha = coverage * (dragging ? 0.38 : baseAlpha);
        const activeDash = subpixel ? EMPTY_DASH : st.dash;
        const cap: CanvasLineCap = activeDash.length > 0 && stroke * t.k * dpr < 1.5 ? 'butt' : 'round';
        if (routingMode === 'straight') {
          let sx = item.source.x, sy = item.source.y, tx = item.target.x, ty = item.target.y;
          if (st.offset !== 0) {
            const dx = tx - sx, dy = ty - sy, dist = Math.max(1, Math.hypot(dx, dy));
            const reverseNormal = String(item.source.id) > String(item.target.id);
            const signedOff = reverseNormal ? -st.offset : st.offset;
            const px = (-dy / dist) * signedOff, py = (dx / dist) * signedOff;
            sx += px; sy += py; tx += px; ty += py;
          }
          // Fast AABB reject before Liang-Barsky
          if ((sx < clipMinX && tx < clipMinX) || (sx > clipMaxX && tx > clipMaxX)
            || (sy < clipMinY && ty < clipMinY) || (sy > clipMaxY && ty > clipMaxY)) return;
          const clipped = clipSegmentToRect(sx, sy, tx, ty, clipMinX, clipMinY, clipMaxX, clipMaxY);
          if (!clipped) return;
          const [cx1, cy1, cx2, cy2, u0] = clipped;
          const dashOffset = activeDash.length > 0 && u0 > 0 && period > 0
            ? (u0 * Math.hypot(tx - sx, ty - sy)) % period
            : 0;
          applyStrokeStyle(strokeColor, stroke, alpha, activeDash, dashOffset, cap);
          ctx.beginPath();
          ctx.moveTo(cx1, cy1);
          ctx.lineTo(cx2, cy2);
          ctx.stroke();
          if (st.isAggregate && !dragging) {
            applyStrokeStyle('#ffffff', Math.max(1, stroke * 0.28), alpha * 0.72, EMPTY_DASH, 0, 'round');
            ctx.beginPath();
            ctx.moveTo(cx1, cy1);
            ctx.lineTo(cx2, cy2);
            ctx.stroke();
          }
          if (st.isDown && !dragging && Math.hypot(tx - sx, ty - sy) * t.k >= 20) {
            const mx = (sx + tx) / 2, my = (sy + ty) / 2;
            if (mx >= clipMinX && mx <= clipMaxX && my >= clipMinY && my <= clipMaxY) drawCanvasDownMarker(mx, my);
          }
          return;
        }
        const pts = computeRoutePoints(item.source, item.target, st.offset, routingMode);
        let segDist = 0;
        for (let p = 1; p < pts.length; p += 1) {
          const x1 = pts[p - 1][0], y1 = pts[p - 1][1], x2 = pts[p][0], y2 = pts[p][1];
          const segLen = activeDash.length > 0 ? Math.hypot(x2 - x1, y2 - y1) : 0;
          const clipped = clipSegmentToRect(x1, y1, x2, y2, clipMinX, clipMinY, clipMaxX, clipMaxY);
          if (clipped) {
            const [cx1, cy1, cx2, cy2, u0] = clipped;
            const dashOffset = activeDash.length > 0 && period > 0 ? (segDist + u0 * segLen) % period : 0;
            applyStrokeStyle(strokeColor, stroke, alpha, activeDash, dashOffset, cap);
            ctx.beginPath();
            ctx.moveTo(cx1, cy1);
            ctx.lineTo(cx2, cy2);
            ctx.stroke();
          }
          segDist += segLen;
        }
      };
      if (cacheDrag && dragId) {
        const incident = nodeLinkIndices.get(dragId) || [];
        if (!dragBackdrop) {
          const movingSet = incident.length ? new Set(incident) : null;
          for (let i = 0; i < d3Links.length; i += 1) if (!movingSet?.has(i)) paintEdge(i);
          const bdScale = tw * th <= MAX_DRAG_BACKDROP_PIXELS
            ? dpr
            : Math.min(dpr, Math.sqrt(MAX_DRAG_BACKDROP_PIXELS / Math.max(1, width * height)));
          const bw = Math.max(1, Math.floor(width * bdScale));
          const bh = Math.max(1, Math.floor(height * bdScale));
          const snapshot = document.createElement('canvas');
          snapshot.width = bw;
          snapshot.height = bh;
          const copy = snapshot.getContext('2d');
          if (copy) {
            copy.drawImage(canvas, 0, 0, tw, th, 0, 0, bw, bh);
            dragBackdrop = snapshot;
            dragBackdropTargetW = tw;
            dragBackdropTargetH = th;
          }
        } else {
          ctx.save();
          ctx.setTransform(1, 0, 0, 1, 0, 0);
          ctx.drawImage(dragBackdrop, 0, 0, dragBackdrop.width, dragBackdrop.height, 0, 0, tw, th);
          ctx.restore();
        }
        for (let k = 0; k < incident.length; k += 1) paintEdge(incident[k]);
      } else {
        for (let i = 0; i < d3Links.length; i += 1) paintEdge(i);
      }
      ctx.restore();
    };
    // Temporarily inject world-space backdrop fills & vector <path> edges into SVG during export in Canvas mode
    const injectExportEdges = () => {
      settleZoom();
      if (!useCanvasEdges) return () => {};
      const canvasBg = svgEl.querySelector<SVGRectElement>('.topology-canvas-background');
      const prevBgFill = canvasBg?.getAttribute('fill') ?? null;
      canvasBg?.setAttribute('fill', '#ffffff');
      canvasBackdrops.forEach((b) => b.el?.setAttribute('fill', b.fill));
      const { isFocused, focusActive, isVisible, overlays } = evaluateFocusState(hoverFocusIdRef.current);
      const overlayActive = overlays.hasImpact || overlays.hasPath;
      const mode = interactiveStateRef.current.linkColorMode;
      const injected = linkLayer.append('g').attr('class', 'topology-export-canvas-edges').attr('pointer-events', 'none');
      d3Links.forEach((item: any, i: number) => {
        if (!isVisible(item)) return;
        const focused = isFocused(item);
        const onPath = overlays.isPathEdge(item);
        const onImpact = overlays.isImpactEdge(item);
        const st = getTopologyLinkStyle(item, mode);
        const dash = getTopologyLinkDash(item);
        const pts = computeRoutePoints(item.source, item.target, getOffset(item, i), routingMode);
        const strokeColor = onPath ? (overlays.path?.complete === false ? '#d97706' : '#0284c7') : onImpact ? '#dc2626' : st.color;
        const strokeWidth = st.width * (onPath || onImpact ? 1.6 : focused ? 1.45 : 1);
        const opacity = overlayActive ? (onPath || onImpact ? 0.98 : 0.22) : (!focusActive || focused ? 0.96 : 0.4);
        const p = injected.append('path')
          .attr('class', focused ? 'link-visible topology-link-focused' : 'link-visible')
          .attr('data-link-semantic', st.semantic.semanticKind)
          .attr('data-load-state', st.semantic.loadState.kind)
          .attr('fill', 'none')
          .attr('stroke', strokeColor)
          .attr('stroke-width', strokeWidth)
          .attr('stroke-linejoin', 'round')
          .attr('opacity', opacity)
          .attr('d', pointsToSvgPath(pts));
        if (dash) p.attr('stroke-dasharray', dash);
        if (st.semantic.isAggregate) {
          injected.append('path')
            .attr('class', 'topology-link-aggregate-track')
            .attr('fill', 'none')
            .attr('stroke', '#ffffff')
            .attr('stroke-width', 1.2)
            .attr('stroke-opacity', 0.72)
            .attr('d', pointsToSvgPath(pts));
        }
        if (st.semantic.isDown) {
          const midA = pts[Math.floor((pts.length - 1) / 2)];
          const midB = pts[Math.min(pts.length - 1, Math.floor((pts.length - 1) / 2) + 1)];
          const mx = (midA[0] + midB[0]) / 2, my = (midA[1] + midB[1]) / 2;
          const mb = injected.append('g').attr('class', 'topology-link-down-badge').attr('transform', `translate(${mx},${my})`);
          mb.append('circle').attr('r', 6).attr('fill', '#ffffff').attr('stroke', TOPOLOGY_LINK_DOWN_COLOR).attr('stroke-width', 1.6);
          mb.append('text').attr('text-anchor', 'middle').attr('dominant-baseline', 'central').attr('y', 0.3)
            .attr('fill', TOPOLOGY_LINK_DOWN_COLOR).attr('font-size', '9px').attr('font-weight', 900).text('×');
        }
      });
      return () => {
        injected.remove();
        canvasBackdrops.forEach((b) => b.el?.setAttribute('fill', 'none'));
        if (canvasBg) {
          if (prevBgFill !== null) canvasBg.setAttribute('fill', prevBgFill);
          else canvasBg.removeAttribute('fill');
        }
      };
    };
    let paintedSelection: string[] | undefined;
    let prevSelectedIds = new Set<string>();
    let prevRingIds = new Set<string>();
    let prevImpactNodeIds = new Set<string>();
    const impactRingMap = new Map<string, SVGCircleElement>();
    let prevPathNodeIds = new Set<string>();
    const pathRingMap = new Map<string, SVGCircleElement>();
    const pathBadgeMap = new Map<string, SVGGElement>();
    let prevLodOverrideIds = new Set<string>();
    const nearDetailMap = new Map<string, SVGGElement>();
    let lastAppliedLodTier: TopologyLodTier | 'off' = 'off';
    const formatNodeNearDetailText = (d: Device): string => {
      const parts: string[] = [];
      const ip = String(d.ip_address || '').trim();
      if (ip) parts.push(ip);
      let maxBw = 0;
      let maxLoad: number | null = null;
      let hasDownLink = false;
      for (let i = 0; i < d3Links.length; i += 1) {
        const l = d3Links[i];
        if (l.source_device_id !== d.id && l.target_device_id !== d.id) continue;
        if (String(l.operational_state || '').toLowerCase() === 'down') hasDownLink = true;
        const bw = getLinkDisplayBandwidthMbps(l);
        if (bw > maxBw) maxBw = bw;
        const u = getTopologyLinkUtilization(l);
        if (u !== null && (maxLoad === null || u > maxLoad)) maxLoad = u;
      }
      if (maxBw > 0) parts.push(getBandwidthTier(maxBw).label);
      if (interactiveStateRef.current.linkColorMode === 'load') {
        parts.push(hasDownLink && maxLoad === null
          ? (graphZh ? '中断' : 'Down')
          : formatTopologyLinkLoadLabel(maxLoad, graphLanguage));
      } else if (maxLoad !== null) {
        parts.push(formatTopologyLinkUtilization(maxLoad));
      }
      return parts.join(' · ');
    };
    const syncNearDetailForNode = (idx: number, show: boolean) => {
      const n = nodes[idx];
      const existing = nearDetailMap.get(n.id);
      if (!show) {
        if (existing) { existing.remove(); nearDetailMap.delete(n.id); }
        return;
      }
      const detailText = formatNodeNearDetailText(n);
      if (!detailText) {
        if (existing) { existing.remove(); nearDetailMap.delete(n.id); }
        return;
      }
      const yPos = labelOffsets[idx] + (showNodeRoleLabels ? roleBaseY[idx] + 15 : 27);
      if (existing) {
        existing.setAttribute('transform', `translate(0,${yPos})`);
        const txt = existing.querySelector('text');
        if (txt && txt.textContent !== detailText) {
          txt.textContent = detailText;
          const bw = Math.max(54, Math.ceil(estimateTextWidth(detailText) * 0.85 + 14));
          const rect = existing.querySelector('rect');
          if (rect) { rect.setAttribute('x', String(-bw / 2)); rect.setAttribute('width', String(bw)); }
        }
        return;
      }
      const grp = document.createElementNS(SVG_NS, 'g');
      grp.setAttribute('class', 'topology-node-near-detail');
      grp.setAttribute('transform', `translate(0,${yPos})`);
      grp.setAttribute('pointer-events', 'none');
      const bw = Math.max(54, Math.ceil(estimateTextWidth(detailText) * 0.85 + 14));
      const rect = document.createElementNS(SVG_NS, 'rect');
      rect.setAttribute('x', String(-bw / 2));
      rect.setAttribute('y', '-8');
      rect.setAttribute('width', String(bw));
      rect.setAttribute('height', '16');
      rect.setAttribute('rx', '4');
      rect.setAttribute('fill', '#f8fafc');
      rect.setAttribute('stroke', '#cbd5e1');
      rect.setAttribute('stroke-width', '0.9');
      const txt = document.createElementNS(SVG_NS, 'text');
      txt.setAttribute('text-anchor', 'middle');
      txt.setAttribute('dominant-baseline', 'central');
      txt.setAttribute('fill', '#475569');
      txt.setAttribute('font-family', FONT_SANS);
      txt.setAttribute('font-size', '9.5px');
      txt.setAttribute('font-weight', '600');
      txt.textContent = detailText;
      grp.append(rect, txt);
      nodeElements[idx].appendChild(grp);
      nearDetailMap.set(n.id, grp);
    };
    const syncNearDetails = () => {
      const smart = interactiveStateRef.current.smartDetailMode;
      const tier = lodTierRef.current;
      const showAllNear = smart && (tier === 'near' || tier === 'fine');
      if (!smart) {
        if (nearDetailMap.size > 0) {
          nearDetailMap.forEach((el) => el.remove());
          nearDetailMap.clear();
        }
        return;
      }
      if (showAllNear) {
        for (let i = 0; i < nodes.length; i += 1) syncNearDetailForNode(i, true);
      } else {
        // Only keep near-detail badges on overridden nodes (selected/hovered/search/overlay)
        const keep = prevLodOverrideIds;
        for (const [id, el] of Array.from(nearDetailMap.entries())) {
          if (!keep.has(id)) { el.remove(); nearDetailMap.delete(id); }
        }
        for (const id of keep) {
          const idx = nodeIndex.get(id);
          if (idx !== undefined) syncNearDetailForNode(idx, true);
        }
      }
    };
    const applyOverlays = () => {
      const { impact, path, impactCategoryById, pathHopById, hasImpact, hasPath, isImpactEdge, isPathEdge } = buildOverlayMatchers();
      if (hasImpact) svgEl.setAttribute('data-impact-active', 'true');
      else svgEl.removeAttribute('data-impact-active');
      if (hasPath) svgEl.setAttribute('data-path-active', 'true');
      else svgEl.removeAttribute('data-path-active');
      // O(|prevImpact| + |nextImpact|) diff for impact rings & node categories
      for (const id of prevImpactNodeIds) {
        if (!impactCategoryById.has(id)) {
          const idx = nodeIndex.get(id);
          if (idx !== undefined) nodeElements[idx].removeAttribute('data-impact-category');
          const ring = impactRingMap.get(id);
          if (ring) { ring.remove(); impactRingMap.delete(id); }
        }
      }
      impactCategoryById.forEach((cat, id) => {
        const idx = nodeIndex.get(id);
        if (idx === undefined) return;
        const gEl = nodeElements[idx];
        gEl.setAttribute('data-impact-category', cat);
        const spec = IMPACT_CATEGORY_STYLES[cat];
        let ring = impactRingMap.get(id);
        if (!ring) {
          ring = document.createElementNS(SVG_NS, 'circle');
          ring.setAttribute('class', 'topology-impact-ring');
          ring.setAttribute('fill', 'none');
          ring.setAttribute('pointer-events', 'none');
          gEl.insertBefore(ring, gEl.firstChild);
          impactRingMap.set(id, ring);
        }
        ring.setAttribute('data-impact-category', cat);
        ring.setAttribute('r', String(spec.r));
        ring.setAttribute('stroke', spec.color);
        ring.setAttribute('stroke-width', String(spec.strokeWidth));
        if (spec.dashArray) ring.setAttribute('stroke-dasharray', spec.dashArray);
        else ring.removeAttribute('stroke-dasharray');
      });
      prevImpactNodeIds = new Set(impactCategoryById.keys());
      // O(|prevPath| + |nextPath|) diff for path hop rings & ordered badges
      for (const id of prevPathNodeIds) {
        if (!pathHopById.has(id)) {
          const idx = nodeIndex.get(id);
          if (idx !== undefined) {
            nodeElements[idx].removeAttribute('data-path-hop');
            nodeElements[idx].removeAttribute('data-path-incomplete');
          }
          const ring = pathRingMap.get(id);
          if (ring) { ring.remove(); pathRingMap.delete(id); }
          const badge = pathBadgeMap.get(id);
          if (badge) { badge.remove(); pathBadgeMap.delete(id); }
        }
      }
      const totalHops = path?.hopDeviceIds?.length || 0;
      pathHopById.forEach((hopNum, id) => {
        const idx = nodeIndex.get(id);
        if (idx === undefined) return;
        const gEl = nodeElements[idx];
        const isStoppedLast = path?.complete === false && hopNum === totalHops;
        const color = isStoppedLast ? '#d97706' : '#0284c7';
        gEl.setAttribute('data-path-hop', String(hopNum));
        if (isStoppedLast) gEl.setAttribute('data-path-incomplete', 'true');
        else gEl.removeAttribute('data-path-incomplete');
        let ring = pathRingMap.get(id);
        if (!ring) {
          ring = document.createElementNS(SVG_NS, 'circle');
          ring.setAttribute('class', 'topology-path-ring');
          ring.setAttribute('fill', 'none');
          ring.setAttribute('pointer-events', 'none');
          gEl.insertBefore(ring, gEl.firstChild);
          pathRingMap.set(id, ring);
        }
        ring.setAttribute('r', '36');
        ring.setAttribute('stroke', color);
        ring.setAttribute('stroke-width', '3');
        if (isStoppedLast) ring.setAttribute('stroke-dasharray', '5,3');
        else ring.removeAttribute('stroke-dasharray');
        let badge = pathBadgeMap.get(id);
        if (!badge) {
          badge = document.createElementNS(SVG_NS, 'g');
          badge.setAttribute('class', 'topology-path-hop-badge');
          badge.setAttribute('transform', 'translate(0,-30)');
          badge.setAttribute('pointer-events', 'none');
          const bg = document.createElementNS(SVG_NS, 'rect');
          bg.setAttribute('x', '-11');
          bg.setAttribute('y', '-8');
          bg.setAttribute('width', '22');
          bg.setAttribute('height', '16');
          bg.setAttribute('rx', '8');
          bg.setAttribute('stroke', '#ffffff');
          bg.setAttribute('stroke-width', '1.4');
          const txt = document.createElementNS(SVG_NS, 'text');
          txt.setAttribute('text-anchor', 'middle');
          txt.setAttribute('dominant-baseline', 'central');
          txt.setAttribute('fill', '#ffffff');
          txt.setAttribute('font-family', FONT_SANS);
          txt.setAttribute('font-size', '9px');
          txt.setAttribute('font-weight', '800');
          const titleEl = document.createElementNS(SVG_NS, 'title');
          badge.append(bg, txt, titleEl);
          gEl.appendChild(badge);
          pathBadgeMap.set(id, badge);
        }
        badge.classList.toggle('topology-path-hop-stopped', isStoppedLast);
        badge.querySelector('rect')?.setAttribute('fill', color);
        const txtEl = badge.querySelector('text');
        if (txtEl) txtEl.textContent = isStoppedLast ? `${hopNum}!` : String(hopNum);
        const titleEl = badge.querySelector('title');
        if (titleEl) {
          titleEl.textContent = isStoppedLast && path?.stopReason
            ? `${graphZh ? '路径中止' : 'Path stopped'}: ${path.stopReason}`
            : `${graphZh ? '第' : 'Hop '} ${hopNum}${graphZh ? ' 跳' : ''}`;
        }
      });
      prevPathNodeIds = new Set(pathHopById.keys());
      if (link && !useCanvasEdges) {
        const overlayActive = hasImpact || hasPath;
        link
          .classed('topology-link-impact-affected', (item: any) => isImpactEdge(item))
          .classed('topology-link-path-hop', (item: any) => isPathEdge(item))
          .classed('topology-link-overlay-dimmed', (item: any) => overlayActive && !isImpactEdge(item) && !isPathEdge(item));
      }
    };
    const applyInteractiveStyles = (hoverDevId: string | null = hoverFocusIdRef.current) => {
      clearDragBackdrop();
      const { selSet, selNeighbors, hasFocus, isFocused, focusActive, isVisible, showPortFor, overlays } = evaluateFocusState(hoverDevId);
      const mode = interactiveStateRef.current.linkColorMode;
      applyOverlays();
      if (paintedSelection !== interactiveStateRef.current.selectedNodeIds) {
        paintedSelection = interactiveStateRef.current.selectedNodeIds;
        // O(|selected| + |neighbors|) class & lazy selection-ring updates instead of O(10k)
        for (const id of prevSelectedIds) {
          if (!selSet.has(id)) {
            const idx = nodeIndex.get(id);
            if (idx !== undefined) nodeElements[idx].classList.remove('topology-node-selected');
          }
        }
        for (const id of selSet) {
          if (!prevSelectedIds.has(id)) {
            const idx = nodeIndex.get(id);
            if (idx !== undefined) nodeElements[idx].classList.add('topology-node-selected');
          }
        }
        prevSelectedIds = new Set(selSet);
        const nextRingIds = new Set<string>(selSet);
        for (const id of selNeighbors) nextRingIds.add(id);
        for (const id of prevRingIds) {
          if (!nextRingIds.has(id)) {
            const ring = selectionRingMap.get(id);
            if (ring) { ring.remove(); selectionRingMap.delete(id); }
          }
        }
        for (const id of nextRingIds) {
          const idx = nodeIndex.get(id);
          if (idx === undefined) continue;
          let ring = selectionRingMap.get(id);
          if (!ring) {
            ring = document.createElementNS(SVG_NS, 'circle');
            ring.setAttribute('class', 'topology-selection-ring');
            ring.setAttribute('fill', 'none');
            ring.setAttribute('pointer-events', 'none');
            const gEl = nodeElements[idx];
            gEl.insertBefore(ring, gEl.firstChild);
            selectionRingMap.set(id, ring);
          }
          const isSel = selSet.has(id);
          ring.setAttribute('r', isSel ? '34' : '32');
          ring.setAttribute('stroke', isSel ? '#0369a1' : '#7dd3fc');
          ring.setAttribute('stroke-width', isSel ? '2.5' : '1.5');
        }
        prevRingIds = nextRingIds;
        if (iconFallbackMap.size > 0) {
          iconFallbackMap.forEach((fb, id) => {
            const idx = nodeIndex.get(id);
            const d = idx !== undefined ? nodes[idx] : undefined;
            if (!d) return;
            fb.setAttribute('stroke-width', d.is_unmanaged ? '1.5' : selSet.has(id) ? '3' : '2');
            fb.setAttribute('opacity', !hasFocus || selSet.has(id) || selNeighbors.has(id) ? '1' : '0.35');
          });
        }
      }
      // O(|overrides|) LOD override class sync: selected, hovered, search-focused & overlay nodes ALWAYS override LOD hiding
      const nextLodOverrideIds = new Set<string>();
      if (interactiveStateRef.current.smartDetailMode) {
        for (const id of selSet) nextLodOverrideIds.add(id);
        if (hoverDevId && activeDeviceIds.has(hoverDevId)) nextLodOverrideIds.add(hoverDevId);
        const sf = interactiveStateRef.current.searchFocusedNodeId;
        if (sf && activeDeviceIds.has(sf)) nextLodOverrideIds.add(sf);
        overlays.impactCategoryById.forEach((_c, id) => nextLodOverrideIds.add(id));
        overlays.pathHopById.forEach((_h, id) => nextLodOverrideIds.add(id));
      }
      for (const id of prevLodOverrideIds) {
        if (!nextLodOverrideIds.has(id)) {
          const idx = nodeIndex.get(id);
          if (idx !== undefined) nodeElements[idx].classList.remove('topology-lod-override');
        }
      }
      for (const id of nextLodOverrideIds) {
        if (!prevLodOverrideIds.has(id)) {
          const idx = nodeIndex.get(id);
          if (idx !== undefined) nodeElements[idx].classList.add('topology-lod-override');
        }
      }
      prevLodOverrideIds = nextLodOverrideIds;
      if (interactiveStateRef.current.smartDetailMode) syncNearDetails();
      if (useCanvasEdges) {
        redrawCanvasEdges();
      } else if (link && linkHitArea) {
        const overlayActive = overlays.hasImpact || overlays.hasPath;
        linkHitArea.style('display', (item: any) => isVisible(item) ? null : 'none');
        link.style('display', (item: any) => isVisible(item) ? null : 'none').classed('topology-link-focused', isFocused)
          .attr('stroke-width', (item: any) => {
            const onOverlay = overlays.isPathEdge(item) || overlays.isImpactEdge(item);
            return getTopologyLinkStyle(item, mode).width * (onOverlay ? 1.6 : isFocused(item) ? 1.45 : 1);
          })
          .attr('opacity', (item: any) => {
            if (overlayActive) return (overlays.isPathEdge(item) || overlays.isImpactEdge(item)) ? 0.98 : 0.22;
            return !focusActive || isFocused(item) ? 0.96 : 0.4;
          });
        syncSvgLinkSemanticOverlays(isVisible);
        crossingGuide.style('display', hoverDevId || focusActive || overlayActive ? 'none' : null);
      }
      // Hidden ports have no hit target or exported content. Mount only the
      // visible set, retaining its DOM while the same links remain focused.
      const visible = labelledLinks.filter(item => showPortFor(item) && isVisible(item));
      if (activePorts.length !== visible.length || visible.some((item, i) => activePorts[i] !== item)) {
        portLayer.selectAll('.topology-port-label-group').remove();
        activePorts = visible;
        portElements = visible.length ? buildPortLabels(visible) : undefined;
      }
      if (portElements && !dragStateRef.current.moved) updatePortLabelPositions(hoverDevId);
      syncMinimap();
    };
    syncLodForScale = (scale: number, force = false) => {
      if (!interactiveStateRef.current.smartDetailMode) {
        if (lastAppliedLodTier !== 'off') {
          lastAppliedLodTier = 'off';
          svgEl.setAttribute('data-smart-detail', 'false');
          svgEl.setAttribute('data-lod-tier', 'off');
          syncNearDetails();
        }
        return;
      }
      const dpr = typeof window !== 'undefined' ? Math.max(1, Math.min(window.devicePixelRatio || 1, 3)) : 1;
      const nextTier = resolveTopologyLodTier({ scale, dpr }, force ? null : lodTierRef.current);
      lodTierRef.current = nextTier;
      svgEl.setAttribute('data-smart-detail', 'true');
      svgEl.setAttribute('data-lod-tier', nextTier);
      if (nextTier !== lastAppliedLodTier) {
        lastAppliedLodTier = nextTier;
        setActiveLodTier(nextTier);
        syncNearDetails();
        // Refresh ports when crossing into/out of 'fine' tier
        applyInteractiveStyles(hoverFocusIdRef.current);
      }
    };
    const syncSmartDetailMode = () => {
      lastSiteGuideSignature = '';
      drawSiteGuide(false);
      const curScale = zoomTransformRef.current?.k ?? 1;
      syncLodForScale(curScale, true);
      applyInteractiveStyles(hoverFocusIdRef.current);
    };
    const applyNodeLabelOffset = (i: number, p: { x: number; y: number } | undefined) => {
      const n = nodes[i], b = deviceLabelBounds.get(n.id);
      const offset = p && b ? p.y - n.y - b.y : 39;
      if (offset === labelOffsets[i]) return;
      labelOffsets[i] = offset;
      labelRectElements[i].setAttribute('y', String(offset + labelBaseRectY[i]));
      labelTextElements[i].setAttribute('y', String(offset + 7.5));
      const roleEl = roleLabelElements[i];
      if (roleEl) roleEl.setAttribute('y', String(offset + roleBaseY[i]));
      const top = p && b ? p.y - b.height / 2 : n.y;
      const needLeader = top - n.y > 56;
      let leaderEl = leaderElements[i];
      if (needLeader) {
        if (!leaderEl) {
          leaderEl = document.createElementNS(SVG_NS, 'line');
          leaderEl.setAttribute('class', 'topology-device-label-leader');
          leaderEl.setAttribute('stroke', '#94a3b8');
          leaderEl.setAttribute('stroke-width', '1');
          leaderEl.setAttribute('pointer-events', 'none');
          nodeElements[i].insertBefore(leaderEl, labelRectElements[i]);
          leaderElements[i] = leaderEl;
        }
        leaderEl.setAttribute('y1', '27');
        leaderEl.setAttribute('y2', String(top - n.y));
      } else if (leaderEl) {
        leaderEl.remove();
        leaderElements[i] = null;
      }
    };
    // Spatial grid index over footprints for O(1) isolation & local collision neighborhood resolution
    type Footprint = { left: number; right: number; top: number; bottom: number; label?: TopologyLabelRect; minCx: number; maxCx: number; minCy: number; maxCy: number };
    const footprints: Footprint[] = [];
    const footprintGrid = new Map<number, number[]>();
    const fpCellKey = (cx: number, cy: number) => (cx + 1_000_000) * 2_000_000 + (cy + 1_000_000);
    const fpGridInsert = (i: number, box: Footprint) => {
      const minCx = Math.floor(box.left / FOOTPRINT_GRID_CELL);
      const maxCx = Math.floor(box.right / FOOTPRINT_GRID_CELL);
      const minCy = Math.floor(box.top / FOOTPRINT_GRID_CELL);
      const maxCy = Math.floor(box.bottom / FOOTPRINT_GRID_CELL);
      box.minCx = minCx; box.maxCx = maxCx; box.minCy = minCy; box.maxCy = maxCy;
      for (let cy = minCy; cy <= maxCy; cy += 1) {
        for (let cx = minCx; cx <= maxCx; cx += 1) {
          const k = fpCellKey(cx, cy);
          let list = footprintGrid.get(k);
          if (!list) { list = []; footprintGrid.set(k, list); }
          list.push(i);
        }
      }
    };
    const fpGridRemove = (i: number, box: Footprint) => {
      for (let cy = box.minCy; cy <= box.maxCy; cy += 1) {
        for (let cx = box.minCx; cx <= box.maxCx; cx += 1) {
          const k = fpCellKey(cx, cy);
          const list = footprintGrid.get(k);
          if (!list) continue;
          const pos = list.indexOf(i);
          if (pos !== -1) {
            list[pos] = list[list.length - 1];
            list.pop();
            if (list.length === 0) footprintGrid.delete(k);
          }
        }
      }
    };
    const fpGridHasOverlap = (
      left: number, right: number, top: number, bottom: number, pad: number, excludeIndex: number,
    ): boolean => {
      const minCx = Math.floor((left - pad) / FOOTPRINT_GRID_CELL);
      const maxCx = Math.floor((right + pad) / FOOTPRINT_GRID_CELL);
      const minCy = Math.floor((top - pad) / FOOTPRINT_GRID_CELL);
      const maxCy = Math.floor((bottom + pad) / FOOTPRINT_GRID_CELL);
      for (let cy = minCy; cy <= maxCy; cy += 1) {
        for (let cx = minCx; cx <= maxCx; cx += 1) {
          const list = footprintGrid.get(fpCellKey(cx, cy));
          if (!list) continue;
          for (let li = 0; li < list.length; li += 1) {
            const j = list[li];
            if (j === excludeIndex) continue;
            const o = footprints[j];
            if (left - pad <= o.right && right + pad >= o.left && top - pad <= o.bottom && bottom + pad >= o.top) return true;
          }
        }
      }
      return false;
    };
    const fpGridCollectOverlaps = (
      left: number, right: number, top: number, bottom: number, pad: number, out: Set<number>,
    ) => {
      const minCx = Math.floor((left - pad) / FOOTPRINT_GRID_CELL);
      const maxCx = Math.floor((right + pad) / FOOTPRINT_GRID_CELL);
      const minCy = Math.floor((top - pad) / FOOTPRINT_GRID_CELL);
      const maxCy = Math.floor((bottom + pad) / FOOTPRINT_GRID_CELL);
      for (let cy = minCy; cy <= maxCy; cy += 1) {
        for (let cx = minCx; cx <= maxCx; cx += 1) {
          const list = footprintGrid.get(fpCellKey(cx, cy));
          if (!list) continue;
          for (let li = 0; li < list.length; li += 1) {
            const j = list[li];
            if (out.has(j)) continue;
            const o = footprints[j];
            if (left - pad <= o.right && right + pad >= o.left && top - pad <= o.bottom && bottom + pad >= o.top) out.add(j);
          }
        }
      }
    };
    const translateIsolated = (id: string) => {
      const i = nodeIndex.get(id);
      if (i === undefined || !footprints[i]) return false;
      const box = footprints[i], n = nodes[i];
      const dx = n.x - (box.left + box.right) / 2, dy = n.y - (box.top + 26);
      if (fpGridHasOverlap(box.left, box.right, box.top, box.bottom, 5, i)) return false;
      if (fpGridHasOverlap(box.left + dx, box.right + dx, box.top + dy, box.bottom + dy, 5, i)) return false;
      fpGridRemove(i, box);
      box.left += dx; box.right += dx; box.top += dy; box.bottom += dy;
      if (box.label) { box.label.x += dx; box.label.y += dy; }
      fpGridInsert(i, box);
      return true;
    };
    // Exact local-neighborhood label collision solver for colliding drag/drop; falls back to full solve if >256 nodes.
    const resolveLocalLabels = (movedIds: string[]): boolean => {
      if (!useCanvasEdges || footprints.length !== nodes.length || movedIds.length === 0 || movedIds.length > 32) return false;
      const localSet = new Set<number>();
      const queue: number[] = [];
      const enqueue = (idx: number): boolean => {
        if (localSet.has(idx)) return true;
        if (localSet.size >= LOCAL_LABEL_SOLVE_CAP) return false;
        localSet.add(idx);
        queue.push(idx);
        return true;
      };
      for (let m = 0; m < movedIds.length; m += 1) {
        const idx = nodeIndex.get(movedIds[m]);
        if (idx === undefined) continue;
        if (!enqueue(idx)) return false;
        const box = footprints[idx], n = nodes[idx], b = deviceLabelBounds.get(n.id);
        const half = Math.max(26, (b?.width ?? 0) / 2);
        const prefLabelY = b ? n.y + Math.max(39 + b.y, 30 + b.height / 2) : n.y;
        const newBottom = b ? Math.max(n.y + 26, prefLabelY + b.height / 2) : n.y + 26;
        const hits = new Set<number>();
        fpGridCollectOverlaps(box.left, box.right, box.top, box.bottom, 5, hits);
        fpGridCollectOverlaps(n.x - half, n.x + half, n.y - 26, newBottom, 5, hits);
        for (const h of hits) if (!enqueue(h)) return false;
      }
      let queueHead = 0;
      const drainQueue = (): boolean => {
        while (queueHead < queue.length) {
          const idx = queue[queueHead++];
          const box = footprints[idx];
          const hits = new Set<number>();
          fpGridCollectOverlaps(box.left, box.right, box.top, box.bottom, 5, hits);
          for (const h of hits) if (!enqueue(h)) return false;
        }
        return true;
      };
      if (!drainQueue()) return false;
      for (let pass = 0; pass < 3; pass += 1) {
        const indices = Array.from(localSet);
        const localGlyphs: TopologyLabelRect[] = new Array(indices.length);
        const localCands: Array<TopologyLabelRect & { id: string }> = [];
        for (let k = 0; k < indices.length; k += 1) {
          const n = nodes[indices[k]];
          localGlyphs[k] = { x: n.x, y: n.y, width: 52, height: 52 };
          const b = deviceLabelBounds.get(n.id);
          if (b) localCands.push({ ...b, id: n.id, x: n.x, y: n.y + Math.max(39 + b.y, 30 + b.height / 2) });
        }
        const placements = resolveTopologyDeviceLabelPlacements(localCands, localGlyphs);
        // Verify no newly placed local footprint touches any node outside localSet
        const outsideHits = new Set<number>();
        for (let k = 0; k < indices.length; k += 1) {
          const idx = indices[k], n = nodes[idx], b = deviceLabelBounds.get(n.id), p = placements[n.id];
          const half = Math.max(26, (b?.width ?? 0) / 2);
          const bot = p && b ? Math.max(n.y + 26, p.y + b.height / 2) : n.y + 26;
          fpGridCollectOverlaps(n.x - half, n.x + half, n.y - 26, bot, 5, outsideHits);
        }
        let expanded = false;
        for (const h of outsideHits) {
          if (localSet.has(h)) continue;
          if (!enqueue(h)) return false;
          expanded = true;
        }
        if (expanded) {
          if (!drainQueue()) return false;
          continue;
        }
        // Converged: apply only local DOM & spatial-grid updates
        for (let k = 0; k < indices.length; k += 1) {
          const idx = indices[k], n = nodes[idx], b = deviceLabelBounds.get(n.id), p = placements[n.id];
          applyNodeLabelOffset(idx, p);
          const box = footprints[idx];
          fpGridRemove(idx, box);
          const half = Math.max(26, (b?.width ?? 0) / 2);
          box.left = n.x - half;
          box.right = n.x + half;
          box.top = n.y - 26;
          box.bottom = p && b ? Math.max(n.y + 26, p.y + b.height / 2) : n.y + 26;
          if (box.label && p) { box.label.x = p.x; box.label.y = p.y; }
          fpGridInsert(idx, box);
        }
        return true;
      }
      return false;
    };
    const solveAllLabelsAndFootprints = () => {
      const glyphBounds = nodes.map((n) => ({ x: n.x, y: n.y, width: 52, height: 52 }));
      const nameCands = nodes.flatMap((n) => {
        const b = deviceLabelBounds.get(n.id);
        return b ? [{ ...b, id: n.id, x: n.x, y: n.y + Math.max(39 + b.y, 30 + b.height / 2) }] : [];
      });
      const placements = resolveTopologyDeviceLabelPlacements(nameCands, glyphBounds);
      for (let i = 0; i < nodes.length; i += 1) applyNodeLabelOffset(i, placements[nodes[i].id]);
      const placedNames = nameCands.map((c) => ({ ...c, ...placements[c.id] }));
      deviceLabelBoundsRef.current = placedNames;
      if (useCanvasEdges) {
        footprintGrid.clear();
        let nextLabel = 0;
        for (let i = 0; i < nodes.length; i += 1) {
          const n = nodes[i];
          const label = placedNames[nextLabel]?.id === n.id ? placedNames[nextLabel++] : undefined;
          const half = Math.max(26, (label?.width ?? 0) / 2);
          const box: Footprint = {
            left: n.x - half, right: n.x + half, top: n.y - 26,
            bottom: label ? Math.max(n.y + 26, label.y + label.height / 2) : n.y + 26,
            label, minCx: 0, maxCx: 0, minCy: 0, maxCy: 0,
          };
          footprints[i] = box;
          fpGridInsert(i, box);
        }
      }
    };
    const refreshCrossingGuide = () => {
      crossingGuide.selectAll('*').remove();
      const { focusActive } = evaluateFocusState(hoverFocusIdRef.current);
      if (routingMode === 'straight' && interactiveStateRef.current.showAllLinks && !focusActive && !dragStateRef.current.moved && d3Links.length <= 220) {
        for (let i = 0; i < d3Links.length; i += 1) {
          const a = d3Links[i];
          const adx = a.target.x - a.source.x, ady = a.target.y - a.source.y;
          if (Math.abs(adx) < 20 || Math.abs(ady) < 20) continue;
          for (let j = i + 1; j < d3Links.length; j += 1) {
            const b = d3Links[j];
            if (a.source_device_id === b.source_device_id || a.source_device_id === b.target_device_id || a.target_device_id === b.source_device_id || a.target_device_id === b.target_device_id) continue;
            const bdx = b.target.x - b.source.x, bdy = b.target.y - b.source.y;
            if (Math.abs(bdx) < 20 || Math.abs(bdy) < 20) continue;
            const den = adx * bdy - ady * bdx;
            if (Math.abs(den) < 0.001) continue;
            const acx = b.source.x - a.source.x, acy = b.source.y - a.source.y;
            const r1 = (acx * bdy - acy * bdx) / den, r2 = (acx * ady - acy * adx) / den;
            if (r1 <= 0.08 || r1 >= 0.92 || r2 <= 0.08 || r2 >= 0.92) continue;
            const px = a.source.x + r1 * adx, py = a.source.y + r1 * ady;
            const len = Math.max(1, Math.hypot(adx, ady));
            const ux = (adx / len) * 4.5, uy = (ady / len) * 4.5;
            crossingGuide.append('line').attr('x1', px - ux).attr('y1', py - uy).attr('x2', px + ux).attr('y2', py + uy)
              .attr('stroke', '#f8fafc').attr('stroke-width', 8).attr('stroke-linecap', 'round');
          }
        }
      }
    };
    let initialGeometryRendered = false;
    const renderGeometry = () => {
      const group = dragGroupRef.current;
      if (useCanvasEdges && dragStateRef.current.moved && group) {
        if (group.ids.length === 1 && translateIsolated(group.primaryId)) {
          const i = nodeIndex.get(group.primaryId)!;
          nodeElements[i].setAttribute('transform', `translate(${nodes[i].x},${nodes[i].y})`);
          redrawCanvasEdges();
          syncMinimap();
          return;
        }
        if (resolveLocalLabels(group.ids)) {
          for (const id of group.ids) {
            const i = nodeIndex.get(id);
            if (i !== undefined) nodeElements[i].setAttribute('transform', `translate(${nodes[i].x},${nodes[i].y})`);
          }
          redrawCanvasEdges();
          syncMinimap();
          return;
        }
      }
      solveAllLabelsAndFootprints();
      if (!useCanvasEdges && link && linkHitArea) {
        const routeD = (d: any, i: number) => pointsToSvgPath(computeRoutePoints(d.source, d.target, getOffset(d, i), routingMode));
        link.attr('d', routeD);
        linkHitArea.attr('d', routeD);
        refreshCrossingGuide();
      }
      if (useCanvasEdges && dragStateRef.current.moved && dragGroupRef.current) {
        for (const id of dragGroupRef.current.ids) {
          const i = nodeIndex.get(id);
          if (i !== undefined) nodeElements[i].setAttribute('transform', `translate(${nodes[i].x},${nodes[i].y})`);
        }
        redrawCanvasEdges();
        syncMinimap();
        return;
      }
      if (initialGeometryRendered) {
        for (let i = 0; i < nodes.length; i += 1) {
          nodeElements[i].setAttribute('transform', `translate(${nodes[i].x},${nodes[i].y})`);
        }
      } else {
        initialGeometryRendered = true;
      }
      applyInteractiveStyles(hoverFocusIdRef.current);
    };
    const paintMinimapCanvas = (canvas: HTMLCanvasElement | null) => {
      if (!canvas || nodes.length <= 200) return;
      const { minX, minY, scale, offsetX, offsetY, panel } = buildMinimapBounds(nodes);
      const dpr = typeof window !== 'undefined' ? Math.min(window.devicePixelRatio || 1, 2) : 1;
      const tw = Math.round(panel.width * dpr), th = Math.round(panel.height * dpr);
      if (canvas.width !== tw || canvas.height !== th) { canvas.width = tw; canvas.height = th; }
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, panel.width, panel.height);
      const { isVisible } = evaluateFocusState(hoverFocusIdRef.current);
      const colorModeCur = interactiveStateRef.current.linkColorMode;
      ctx.lineWidth = 1;
      ctx.globalAlpha = 0.55;
      let lastStroke = '';
      for (let i = 0; i < d3Links.length; i += 1) {
        const l = d3Links[i];
        if (!isVisible(l)) continue;
        const c = useCanvasEdges && edgePaint[i] ? edgePaint[i].color : getTopologyLinkStyle(l, colorModeCur).color;
        if (c !== lastStroke) { ctx.strokeStyle = c; lastStroke = c; }
        ctx.beginPath();
        ctx.moveTo(offsetX + (l.source.x - minX) * scale, offsetY + (l.source.y - minY) * scale);
        ctx.lineTo(offsetX + (l.target.x - minX) * scale, offsetY + (l.target.y - minY) * scale);
        ctx.stroke();
      }
      ctx.globalAlpha = 0.92;
      const selId = interactiveStateRef.current.selectedNodeId;
      for (let i = 0; i < nodes.length; i += 1) {
        const n = nodes[i];
        ctx.fillStyle = getNodeTone(n).fill;
        const x = offsetX + (n.x - minX) * scale;
        const y = offsetY + (n.y - minY) * scale;
        const sz = n.id === selId ? 4 : 2;
        ctx.fillRect(x - sz / 2, y - sz / 2, sz, sz);
      }
      ctx.restore();
    };
    syncMinimap = (transform = zoomTransformRef.current || createDefaultTransform(width, height)) => {
      if (!minimapOpenRef.current) return;
      const { isVisible } = evaluateFocusState(hoverFocusIdRef.current);
      const visLinks = nodes.length > 200 ? [] : d3Links.filter(isVisible);
      setMinimapSnapshot(buildMinimapSnapshot(nodes, visLinks, transform, width, height, interactiveStateRef.current.selectedNodeId, interactiveStateRef.current.linkColorMode, sceneMinimapRevision));
    };
    // Canvas edge hit-testing when >150 nodes
    const hitTestCanvasLink = (event: MouseEvent | PointerEvent): Link | null => {
      if (!useCanvasEdges || (event.target as Element | null)?.closest?.('.topology-node')) return null;
      const rect = graphViewportRef.current?.getBoundingClientRect();
      if (!rect) return null;
      const t = zoomTransformRef.current || d3.zoomIdentity;
      const wx = (event.clientX - rect.left - t.x) / t.k;
      const wy = (event.clientY - rect.top - t.y) / t.k;
      // Preserve ~10 CSS px hit tolerance even at low overview zoom scales (down to k = 0.02)
      const threshold = Math.min(500, 10 / Math.max(t.k, 0.02));
      const { isVisible } = evaluateFocusState(hoverFocusIdRef.current);
      let best: Link | null = null;
      let bestDist = threshold;
      for (let i = 0; i < d3Links.length; i += 1) {
        const item = d3Links[i];
        if (!isVisible(item)) continue;
        const pts = computeRoutePoints(item.source, item.target, getOffset(item, i), routingMode);
        for (let p = 1; p < pts.length; p += 1) {
          const dist = distToSegment(wx, wy, pts[p - 1][0], pts[p - 1][1], pts[p][0], pts[p][1]);
          if (dist < bestDist) { bestDist = dist; best = item; }
        }
      }
      return best;
    };
    // Box selection + Canvas link pointer listeners
    const evId = (e: MouseEvent | PointerEvent) => ('pointerId' in e ? e.pointerId : 0);
    const getBox = (e: MouseEvent | PointerEvent) => {
      if (!selectionBoxStart) return null;
      const [x, y] = d3.pointer(e, g.node() || svgEl);
      return { x: Math.min(selectionBoxStart.x, x), y: Math.min(selectionBoxStart.y, y), width: Math.abs(x - selectionBoxStart.x), height: Math.abs(y - selectionBoxStart.y) };
    };
    const onDown = (e: MouseEvent | PointerEvent) => {
      if (e.button !== 0 || (!e.shiftKey && !shiftPressedRef.current && !boxSelectModeRef.current) || spacePressedRef.current) return;
      if ((e.target as Element | null)?.closest?.('.topology-node')) return;
      e.preventDefault(); e.stopImmediatePropagation();
      const [x, y] = d3.pointer(e, g.node() || svgEl);
      selectionBoxStart = { x, y, pointerId: evId(e), additive: e.ctrlKey || e.metaKey };
      selectionBoxRect.style('display', null).attr('x', x).attr('y', y).attr('width', 0).attr('height', 0);
      if ('pointerId' in e) svgEl?.setPointerCapture?.(e.pointerId);
    };
    const onMove = (e: MouseEvent | PointerEvent) => {
      if (!selectionBoxStart || evId(e) !== selectionBoxStart.pointerId) return;
      e.preventDefault();
      const box = getBox(e);
      if (box) selectionBoxRect.attr('x', box.x).attr('y', box.y).attr('width', box.width).attr('height', box.height);
    };
    const onCanvasPointerMove = (e: PointerEvent) => {
      if (selectionBoxStart || dragStateRef.current.id) return;
      const hit = hitTestCanvasLink(e);
      if (hit) updateLinkHoverFocus(e, hit);
      else if (interactiveStateRef.current.hoveredLinkId) { setLinkLoadTooltip(null); scheduleHoverCardHide(); }
    };
    const onCanvasPointerLeave = () => {
      clearHoverHideTimer();
      clearDeviceHoverFocus();
      setHoveredLinkId(null);
      setLinkLoadTooltip(null);
    };
    let canvasDownPos: { x: number; y: number } | null = null;
    const onCanvasBackgroundDown = (e: MouseEvent) => {
      if (e.button !== 0 || (e.target as Element | null)?.closest?.('.topology-node, .link-hit, .topology-port-label-group')) {
        canvasDownPos = null;
        return;
      }
      canvasDownPos = { x: e.clientX, y: e.clientY };
    };
    const onUp = (e: MouseEvent | PointerEvent) => {
      if (!selectionBoxStart || evId(e) !== selectionBoxStart.pointerId) return;
      e.preventDefault(); e.stopImmediatePropagation();
      const box = getBox(e);
      if (box && (box.width > 6 || box.height > 6)) {
        const picked = nodes.filter((n) => n.x >= box.x && n.x <= box.x + box.width && n.y >= box.y && n.y <= box.y + box.height).map((n) => n.id);
        setSelectedNodeIds((cur) => selectionBoxStart?.additive ? Array.from(new Set([...cur, ...picked])) : picked);
      }
      selectionBoxRect.style('display', 'none');
      if ('pointerId' in e) svgEl?.releasePointerCapture?.(e.pointerId);
      selectionBoxStart = null;
    };
    const onSvgClick = (e: MouseEvent) => {
      if ((e.target as Element | null)?.closest?.('.topology-node, .link-hit, .topology-port-label-group')) return;
      if (useCanvasEdges) {
        const hit = hitTestCanvasLink(e);
        if (hit) { onLinkClickRef.current?.(hit); return; }
      }
      if (canvasDownPos && Math.hypot(e.clientX - canvasDownPos.x, e.clientY - canvasDownPos.y) <= 4) {
        closeDeviceDetailAndClear(true);
      }
      canvasDownPos = null;
    };
    const svgListeners: Array<[EventTarget, string, EventListener, boolean]> = [
      [svgEl, 'pointerdown', onDown as EventListener, true], [svgEl, 'pointermove', onMove as EventListener, true], [svgEl, 'pointerup', onUp as EventListener, true], [svgEl, 'pointercancel', onUp as EventListener, true],
      [svgEl, 'mousedown', onDown as EventListener, true], [svgEl, 'mousedown', onCanvasBackgroundDown as EventListener, false], [svgEl, 'mousemove', onMove as EventListener, true], [svgEl, 'mouseup', onUp as EventListener, true],
      [svgEl, 'click', onSvgClick as EventListener, false],
      ...(useCanvasEdges ? [[svgEl, 'pointermove', onCanvasPointerMove as EventListener, false], [svgEl, 'pointerleave', onCanvasPointerLeave as EventListener, false]] as Array<[EventTarget, string, EventListener, boolean]> : []),
      [window, 'mousemove', onMove as EventListener, true], [window, 'mouseup', onUp as EventListener, true],
    ];
    svgListeners.forEach(([target, ev, fn, cap]) => target.addEventListener(ev, fn, cap));
    // Incremental telemetry / status / linkColorMode patcher (zero SVG teardown or role relayout!)
    let paintedColorMode: LinkColorMode = interactiveStateRef.current.linkColorMode;
    const applyTelemetryPatch = (nextDevices: Device[], nextLinks: Link[], nextColorMode: LinkColorMode) => {
      const devById = new Map<string, Device>();
      for (let i = 0; i < nextDevices.length; i += 1) devById.set(nextDevices[i].id, nextDevices[i]);
      let statusChanged = false;
      for (let i = 0; i < nodes.length; i += 1) {
        const n = nodes[i];
        const fresh = devById.get(n.id);
        if (!fresh) continue;
        const prevColor = getDeviceStatusColor(n);
        const prevStatus = String(n.status || 'unknown');
        const prevAlertCount = Number(n.open_alert_count || 0);
        const prevCriticalAlerts = Number(n.critical_open_alerts || 0);
        const prevDotTitle = statusDotTitleElements[i].textContent;
        const prevAnomaly = hasTopologyCollectionAnomaly(n);
        const prevAnomalyTip = prevAnomaly ? topologyCollectionTooltip(n) : '';
        const prevAnomalyStatus = n.topology_collection_status;
        const prevNodeTitle = nodeTitleElements[i].textContent;
        Object.assign(n, fresh);
        const nextColor = getDeviceStatusColor(n);
        const nextStatus = String(n.status || 'unknown');
        if (nextStatus !== prevStatus) statusDotElements[i].setAttribute('data-status', nextStatus);
        if (nextColor !== prevColor) {
          statusDotElements[i].setAttribute('fill', nextColor);
          statusChanged = true;
        }
        const nextDotTitle = `设备状态：${getDeviceStatusLabel(n)} · 未处理告警：${Number(n.open_alert_count || 0)} 条`;
        if (nextDotTitle !== prevDotTitle) statusDotTitleElements[i].textContent = nextDotTitle;
        if (Number(n.open_alert_count || 0) !== prevAlertCount || Number(n.critical_open_alerts || 0) !== prevCriticalAlerts) {
          syncAlertBadge(nodeElements[i], n, labelRectElements[i]);
          statusChanged = true;
        }
        const nextAnomaly = hasTopologyCollectionAnomaly(n);
        if (nextAnomaly !== prevAnomaly || (nextAnomaly && (prevAnomalyStatus !== n.topology_collection_status || prevAnomalyTip !== topologyCollectionTooltip(n)))) {
          syncAnomalyBadge(nodeElements[i], n, labelRectElements[i]);
          statusChanged = true;
        }
        const nextNodeTitle = formatNodeTitleText(n);
        if (nextNodeTitle !== prevNodeTitle) nodeTitleElements[i].textContent = nextNodeTitle;
        const fb = iconFallbackMap.get(n.id);
        if (fb && !n.is_unmanaged) {
          const tone = getNodeTone(n);
          fb.setAttribute('fill', tone.fill);
          fb.setAttribute('stroke', tone.stroke);
        }
      }
      // Patch live link telemetry (bandwidth, operational_state, utilization, members) on existing d3Links
      const freshByIdentity = new Map<string, Link>();
      for (let i = 0; i < nextLinks.length; i += 1) {
        const l = nextLinks[i];
        const key = String(l.link_key || l.id || '');
        if (key) freshByIdentity.set(key, l);
      }
      for (let i = 0; i < d3Links.length; i += 1) {
        const dl = d3Links[i];
        const key = String(dl.link_key || dl.id || '');
        const fresh = key ? freshByIdentity.get(key) : undefined;
        if (!fresh) continue;
        const srcNode = dl.source, tgtNode = dl.target;
        Object.assign(dl, fresh, { source: srcNode, target: tgtNode });
      }
      const modeChanged = nextColorMode !== paintedColorMode;
      paintedColorMode = nextColorMode;
      refreshEdgePaintStyles(nextColorMode);
      if (modeChanged || (statusChanged && interactiveStateRef.current.smartDetailMode)) {
        lastSiteGuideSignature = '';
        drawSiteGuide(false);
      }
      if (interactiveStateRef.current.smartDetailMode) syncNearDetails();
      if (useCanvasEdges) redrawCanvasEdges();
      else if (link && linkHitArea) applyInteractiveStyles(hoverFocusIdRef.current);
      if (statusChanged || modeChanged) {
        sceneMinimapRevision = ++minimapSceneRevRef.current;
        syncMinimap();
      }
    };
    const applyInPlaceHistoryRestore = (
      nextPositions: Record<string, { x: number; y: number }>,
      nextManualPositions: Record<string, { x: number; y: number }>,
      nextTransform: d3.ZoomTransform | null,
    ): boolean => {
      if (layoutMode !== 'hierarchy' || !structuredPositions || Object.keys(ringPositions).length) return false;
      const changedIds: string[] = [];
      const oldPosMap: Record<string, { x: number; y: number }> = {};
      for (let i = 0; i < nodes.length; i += 1) {
        const n = nodes[i];
        const nextPos = nextPositions[n.id];
        if (!nextPos || !Number.isFinite(nextPos.x) || !Number.isFinite(nextPos.y)) return false;
        const isManual = Boolean(nextManualPositions[n.id]);
        if (n.x !== nextPos.x || n.y !== nextPos.y || Boolean(n.positionedManually) !== isManual) {
          oldPosMap[n.id] = { x: n.x, y: n.y };
          n.x = nextPos.x;
          n.y = nextPos.y;
          n.positionedManually = isManual;
          changedIds.push(n.id);
        }
      }
      if (changedIds.length > 0) {
        const targetYs: number[] = [];
        for (let k = 0; k < changedIds.length; k += 1) {
          const id = changedIds[k];
          if (oldPosMap[id]) targetYs.push(oldPosMap[id].y);
          const cur = layoutById.get(id);
          if (cur) targetYs.push(cur.y);
        }
        let checkNodes: LayoutNode[] = nodes;
        let spacing: Map<string, number>;
        if (changedIds.length <= 50 && targetYs.length > 0) {
          const bandNodes: LayoutNode[] = [];
          const affectedNodes: LayoutNode[] = [];
          for (let i = 0; i < nodes.length; i += 1) {
            const n = nodes[i];
            let inAffected = false, inBand = false;
            for (let ti = 0; ti < targetYs.length; ti += 1) {
              const dy = Math.abs(n.y - targetYs[ti]);
              if (dy <= 4) { inAffected = true; inBand = true; break; }
              if (dy <= 8) inBand = true;
            }
            if (inBand) bandNodes.push(n);
            if (inAffected) affectedNodes.push(n);
          }
          if (bandNodes.length < nodes.length * 0.5) {
            checkNodes = affectedNodes;
            spacing = topologyLabelSpacing(bandNodes);
          } else {
            spacing = topologyLabelSpacing(nodes);
          }
        } else {
          spacing = topologyLabelSpacing(nodes);
        }
        for (let i = 0; i < checkNodes.length; i += 1) {
          const n = checkNodes[i];
          if (labelWidth(spacing.get(n.id)) === labelWidth(labelSpacing.get(n.id))) continue;
          const hostname = String(n.hostname || '').toUpperCase();
          if (!hostname) continue;
          const lines = wrapTopologyLabelLines(hostname, labelWidth(spacing.get(n.id)));
          const before = labelLinesById.get(n.id);
          if (!before || before.length !== lines.length || lines.some((line, li) => line !== before[li])) return false;
        }
        for (let i = 0; i < checkNodes.length; i += 1) {
          const n = checkNodes[i];
          const nextSp = spacing.get(n.id);
          if (nextSp === undefined) labelSpacing.delete(n.id);
          else labelSpacing.set(n.id, nextSp);
        }
        if (onDeviceOrderChangeRef.current) {
          onDeviceOrderChangeRef.current([...nodes].sort((a, b) => a.x - b.x || a.y - b.y).map((n) => n.id));
        }
        for (let k = 0; k < changedIds.length; k += 1) {
          const idx = nodeIndex.get(changedIds[k]);
          if (idx !== undefined) nodeElements[idx].setAttribute('transform', `translate(${nodes[idx].x},${nodes[idx].y})`);
        }
        drawSiteGuide(true);
        const isolatedOk = useCanvasEdges && changedIds.length === 1 && translateIsolated(changedIds[0]);
        if (!isolatedOk && !(useCanvasEdges && resolveLocalLabels(changedIds))) {
          solveAllLabelsAndFootprints();
        }
        if (!useCanvasEdges && link && linkHitArea) {
          const routeD = (d: any, i: number) => pointsToSvgPath(computeRoutePoints(d.source, d.target, getOffset(d, i), routingMode));
          link.attr('d', routeD);
          linkHitArea.attr('d', routeD);
          syncSvgLinkSemanticOverlays(evaluateFocusState(hoverFocusIdRef.current).isVisible);
          refreshCrossingGuide();
        }
        clearDragBackdrop();
        if (useCanvasEdges) redrawCanvasEdges();
        if (portElements) updatePortLabelPositions(hoverFocusIdRef.current);
        sceneMinimapRevision = ++minimapSceneRevRef.current;
      }
      if (nextTransform) {
        const cur = zoomTransformRef.current;
        if (!cur || cur.x !== nextTransform.x || cur.y !== nextTransform.y || cur.k !== nextTransform.k) {
          suppressPersistRef.current = true;
          host.call(zoom.transform, nextTransform);
        }
      }
      syncMinimap();
      return true;
    };
    (svgEl as SVGSVGElement & { __injectTopologyExportEdges?: () => () => void }).__injectTopologyExportEdges = injectExportEdges;
    sceneRef.current = {
      nodes, d3Links, activeDeviceIds, neighborMap, useCanvasEdges, gridBg, node, linkLayer, link, linkHitArea, crossingGuide,
      applyInteractiveStyles, applyOverlays, syncSmartDetailMode, redrawCanvasEdges, refreshIcons, applyTelemetryPatch, applyInPlaceHistoryRestore, paintMinimapCanvas, injectExportEdges, syncMinimap,
    };
    renderGeometry();
    const fitScene = (skipIfUnchanged = false) => {
      const fitAll = Boolean(structuredPositions) || denseTopology || Math.min(devicesPerRow, devices.length) > COMPACT_DEVICES_PER_ROW || nodes.some((n) => n.positionedManually);
      const fitTransform = createDefaultTransform(width, height, nodes, fitAll, [...deviceLabelBoundsRef.current, ...siteFrameBounds]);
      zoom.scaleExtent([Math.min(0.35, fitTransform.k), 3.2]);
      const savedClipsSiteFrame = (() => {
        const saved = zoomTransformRef.current;
        if (!saved || userInteractedZoomRef.current || !siteFrameBounds.length) return false;
        return siteFrameBounds.some((b) => {
          const l = (b.x - b.width / 2) * saved.k + saved.x;
          const r = (b.x + b.width / 2) * saved.k + saved.x;
          const t = (b.y - b.height / 2) * saved.k + saved.y;
          const bt = (b.y + b.height / 2) * saved.k + saved.y;
          return l < -4 || r > width + 4 || t < -4 || bt > height + 4;
        });
      })();
      const current = zoomTransformRef.current;
      const initialTransform = refitOnRenderRef.current || savedClipsSiteFrame ? fitTransform : current || fitTransform;
      refitOnRenderRef.current = false;
      if (skipIfUnchanged && current && current.x === initialTransform.x && current.y === initialTransform.y && current.k === initialTransform.k) return;
      suppressPersistRef.current = true;
      host.call(zoom.transform, initialTransform);
      syncLodForScale(initialTransform.k, true);
    };
    fitScene();

    // A drop does not normally change the graph. Reuse the SVG unless
    // label wrapping, ring seeding or a non-hierarchical layout needs rebuilding.
    const refreshDroppedNodes = (ids: string[], initialPositions?: Record<string, { x: number; y: number }>) => {
      if (!useCanvasEdges || layoutMode !== 'hierarchy' || !structuredPositions || Object.keys(ringPositions).length) return false;
      // Exact local +-8px Y-band spacing check for moved nodes' old & new rows
      const targetYs: number[] = [];
      for (let k = 0; k < ids.length; k += 1) {
        const id = ids[k];
        const oy = initialPositions?.[id]?.y;
        const ny = layoutById.get(id)?.y;
        if (oy !== undefined && Number.isFinite(oy)) targetYs.push(oy);
        if (ny !== undefined && Number.isFinite(ny)) targetYs.push(ny);
      }
      let checkNodes: LayoutNode[] = nodes;
      let spacing: Map<string, number>;
      if (ids.length <= 50 && targetYs.length > 0) {
        const bandNodes: LayoutNode[] = [];
        const affectedNodes: LayoutNode[] = [];
        for (let i = 0; i < nodes.length; i += 1) {
          const n = nodes[i];
          let inAffected = false;
          let inBand = false;
          for (let ti = 0; ti < targetYs.length; ti += 1) {
            const dy = Math.abs(n.y - targetYs[ti]);
            if (dy <= 4) { inAffected = true; inBand = true; break; }
            if (dy <= 8) inBand = true;
          }
          if (inBand) bandNodes.push(n);
          if (inAffected) affectedNodes.push(n);
        }
        if (bandNodes.length < nodes.length * 0.5) {
          checkNodes = affectedNodes;
          spacing = topologyLabelSpacing(bandNodes);
        } else {
          spacing = topologyLabelSpacing(nodes);
        }
      } else {
        spacing = topologyLabelSpacing(nodes);
      }
      for (let i = 0; i < checkNodes.length; i += 1) {
        const n = checkNodes[i];
        if (labelWidth(spacing.get(n.id)) === labelWidth(labelSpacing.get(n.id))) continue;
        const hostname = String(n.hostname || '').toUpperCase();
        if (!hostname) continue;
        const lines = wrapTopologyLabelLines(hostname, labelWidth(spacing.get(n.id)));
        const before = labelLinesById.get(n.id);
        if (!before || before.length !== lines.length || lines.some((line, li) => line !== before[li])) return false;
      }
      for (let i = 0; i < checkNodes.length; i += 1) {
        const n = checkNodes[i];
        const nextSp = spacing.get(n.id);
        if (nextSp === undefined) labelSpacing.delete(n.id);
        else labelSpacing.set(n.id, nextSp);
      }
      for (let k = 0; k < ids.length; k += 1) {
        const moved = layoutById.get(ids[k]);
        if (moved) moved.positionedManually = true;
      }
      if (onDeviceOrderChangeRef.current) {
        onDeviceOrderChangeRef.current([...nodes].sort((a, b) => a.x - b.x || a.y - b.y).map(n => n.id));
      }
      const guideChanged = drawSiteGuide(true);
      for (let k = 0; k < ids.length; k += 1) {
        const idx = nodeIndex.get(ids[k]);
        if (idx !== undefined) nodeElements[idx].setAttribute('transform', `translate(${nodes[idx].x},${nodes[idx].y})`);
      }
      const isolatedOk = ids.length === 1 && translateIsolated(ids[0]);
      if (!isolatedOk && !resolveLocalLabels(ids)) {
        solveAllLabelsAndFootprints();
      }
      clearDragBackdrop();
      redrawCanvasEdges();
      if (portElements) updatePortLabelPositions(hoverFocusIdRef.current);
      sceneMinimapRevision = ++minimapSceneRevRef.current;
      syncMinimap();
      if (guideChanged || refitOnRenderRef.current || !zoomTransformRef.current) fitScene(true);
      return true;
    };
    let dimmedPortsOnDrag = false;
    function dragstarted(event: any) {
      clearHoverHideTimer(); setHoveredDeviceId(null);
      const selSet = new Set(interactiveStateRef.current.selectedNodeIds.filter((id) => activeDeviceIds.has(id)));
      const dragIds = selSet.has(event.subject.id) && selSet.size > 1 ? Array.from(selSet) : [event.subject.id];
      dragStateRef.current = { id: event.subject.id, moved: false };
      dragBeforePositionsRef.current = { ...persistedPositionsRef.current };
      dragGroupRef.current = { primaryId: event.subject.id, ids: dragIds, initialPositions: Object.fromEntries(dragIds.map(id => {
        const n = layoutById.get(id)!;
        return [id, { x: n.x, y: n.y }];
      })) };
      event.sourceEvent?.stopPropagation?.(); event.sourceEvent?.preventDefault?.();
      event.subject.fx = event.subject.x; event.subject.fy = event.subject.y;
      nodeElements[nodeIndex.get(event.subject.id)!]?.classList.add('topology-node-dragging');
      if (!useCanvasEdges) linkLayer.style('opacity', 0.38);
      dimmedPortsOnDrag = activePorts.length > 0;
      if (dimmedPortsOnDrag) portLayer.style('opacity', 0.12);
      svg.style('cursor', 'grabbing');
    }
    function dragged(event: any) {
      const grp = dragGroupRef.current, start = grp?.initialPositions[grp.primaryId] || { x: event.subject.x, y: event.subject.y };
      const dx = event.x - start.x, dy = event.y - start.y;
      if (!dragStateRef.current.moved && Math.hypot(dx, dy) <= 3) return;
      dragStateRef.current.moved = true;
      const ids = grp?.ids || [event.subject.id], snap = (v: number) => (gridSnapRef.current ? snapCoord(v) : v);
      ids.forEach((id) => {
        const item = layoutById.get(id) as any;
        if (!item) return;
        const init = grp?.initialPositions[item.id] || { x: item.x, y: item.y };
        item.x = snap(init.x + dx); item.y = snap(init.y + dy); item.fx = item.x; item.fy = item.y;
        persistedPositionsRef.current[item.id] = { x: item.x, y: item.y };
      });
      if (dragFrame === null) dragFrame = window.requestAnimationFrame(() => { dragFrame = null; renderGeometry(); });
    }
    function dragended(event: any) {
      const dropped = dragStateRef.current.moved ? dragGroupRef.current?.ids : undefined;
      const droppedInitialPositions = dragStateRef.current.moved ? dragGroupRef.current?.initialPositions : undefined;
      if (dragStateRef.current.moved) dragged(event);
      if (dragFrame !== null) { window.cancelAnimationFrame(dragFrame); dragFrame = null; }
      event.subject.fx = null; event.subject.fy = null;
      dragGroupRef.current?.ids.forEach((id) => { const item = layoutById.get(id) as any; if (item) { item.fx = null; item.fy = null; persistedPositionsRef.current[id] = { x: item.x, y: item.y }; } });
      if (dragStateRef.current.moved) {
        const ids = dragGroupRef.current?.ids || [event.subject.id];
        const nextManual = { ...manualPositionsRef.current, ...Object.fromEntries(ids.map((id) => [id, persistedPositionsRef.current[id]])) };
        if (dragBeforePositionsRef.current) recordLayoutHistory(dragBeforePositionsRef.current, persistedPositionsRef.current, { nextManualPositions: nextManual, changedIds: ids });
        manualPositionsRef.current = nextManual; syncGraphNodeLayoutOverrides(ids, persistedPositionsRef.current); persistCurrentLayout();
      }
      dragStateRef.current = { id: null, moved: false }; dragBeforePositionsRef.current = null; dragGroupRef.current = null;
      nodeElements[nodeIndex.get(event.subject.id)!]?.classList.remove('topology-node-dragging');
      if (!useCanvasEdges) linkLayer.style('opacity', null);
      if (dimmedPortsOnDrag) { portLayer.style('opacity', null); dimmedPortsOnDrag = false; }
      svg.style('cursor', 'grab');
      if (dropped) {
        if (!refreshDroppedNodes(dropped, droppedInitialPositions)) setLayoutVersion(v => v + 1);
      } else if (useCanvasEdges) redrawCanvasEdges();
    }
    return () => {
      if (dragFrame !== null) window.cancelAnimationFrame(dragFrame);
      disposed = true;
      clearSettleTimer();
      clearDragBackdrop();
      if (edgeCanvas) edgeCanvas.style.transform = '';
      settleZoom();
      nodeLayerEl.removeEventListener('click', onNodeLayerClick);
      nodeLayerEl.removeEventListener('contextmenu', onNodeLayerContextMenu);
      nodeLayerEl.removeEventListener('pointerenter', onNodeLayerPointerEnterLeave, true);
      nodeLayerEl.removeEventListener('pointerleave', onNodeLayerPointerEnterLeave, true);
      nodeLayerEl.removeEventListener('pointermove', onNodeLayerPointerMove);
      nodeLayerEl.removeEventListener('error', onIconImageError, true);
      nodeLayer.on('.drag', null);
      host.on('.zoom', null).on('.settle', null);
      zoomHostRef.current = null;
      zoomBehaviorRef.current = null;
      sceneRef.current = null;
      delete (svgEl as SVGSVGElement & { __injectTopologyExportEdges?: () => () => void }).__injectTopologyExportEdges;
      svgListeners.forEach(([target, ev, fn, cap]) => target.removeEventListener(ev, fn, cap));
    };
  }, [structuralSignature, layoutMode, devicesPerRow, routingMode, useCanvasEdges, viewport.height, viewport.width, layoutVersion]);
  /* eslint-enable react-hooks/exhaustive-deps */
  // =========================================================================
  // EFFECT 1b: INCREMENTAL TELEMETRY / STATUS / LINK-COLOR-MODE PATCH
  // Updates dots, badges, titles & link colors in-place (ZERO SVG teardown!)
  // =========================================================================
  const mountedStructSigRef = useRef<string | null>(null);
  useLayoutEffect(() => {
    const prevSig = mountedStructSigRef.current;
    mountedStructSigRef.current = structuralSignature;
    if (prevSig === structuralSignature) {
      sceneRef.current?.applyTelemetryPatch(devices, links, linkColorMode);
    }
  }, [devices, links, linkColorMode, structuralSignature]);
  // =========================================================================
  // EFFECT 2: O(1) GRID DISPLAY MUTATION (Zero SVG rebuild)
  // =========================================================================
  useLayoutEffect(() => { sceneRef.current?.gridBg.style('display', gridSnapEnabled ? null : 'none'); }, [gridSnapEnabled]);
  // =========================================================================
  // EFFECT 3: O(1) HOVER / SELECTION / PORT-LABEL / LINK-VISIBILITY MUTATION
  // Mutates existing SVG classes & attributes in-place — NEVER destroys DOM!
  // =========================================================================
  useLayoutEffect(() => {
    sceneRef.current?.applyInteractiveStyles(hoverFocusIdRef.current);
  }, [selectedNodeId, selectedNodeIdsKey, selectedLinkKey, hoveredLinkId, portLabelMode, showAllLinks, linkColorMode, searchFocusedNodeId, impactHighlight, pathHighlight]);
  useLayoutEffect(() => {
    sceneRef.current?.syncSmartDetailMode();
  }, [smartDetailMode]);
  useEffect(() => { if (minimapOpen) sceneRef.current?.syncMinimap(); }, [minimapOpen]);
  useLayoutEffect(() => {
    if (!minimapOpen || !minimapSnapshot) return;
    sceneRef.current?.paintMinimapCanvas(minimapCanvasRef.current);
  }, [minimapOpen, minimapSnapshot?.sceneRevision, showAllLinks, linkColorMode, selectedNodeId]);
  const saveStatusLabels = language === 'en'
    ? { saving: 'Saving layout…', saved: 'Layout saved', browser: 'Layout saved in this browser', 'sync-failed': 'Saved in this browser. Server sync failed.', failed: 'Failed to save layout' }
    : { saving: '正在保存布局…', saved: '布局保存成功', browser: '布局已保存到当前浏览器', 'sync-failed': '布局已保存在当前浏览器，服务器同步失败', failed: '布局保存失败' };
  const formatMetricPct = (v?: number) => (v !== undefined && v !== null ? `${Number(v).toFixed(1)}%` : '0.0%');
  return (
    <div ref={containerRef} className={`relative flex h-full w-full flex-col overflow-hidden rounded-[24px] border border-slate-200 bg-white shadow-inner ${spacePanActive ? 'topology-space-pan' : ''}`}>
      <div role="status" className="pointer-events-none absolute right-4 top-14 z-30">
        {layoutSaveStatus && <span className={`inline-block rounded-lg border px-3 py-2 text-xs font-semibold shadow-sm ${layoutSaveStatus === 'failed' || layoutSaveStatus === 'sync-failed' ? 'border-amber-200 bg-amber-50 text-amber-900' : 'border-emerald-200 bg-emerald-50 text-emerald-900'}`}>{saveStatusLabels[layoutSaveStatus]}</span>}
      </div>
      <div className="z-10 w-full shrink-0 border-b border-slate-200 bg-white/95 shadow-sm">
        <div className="flex flex-wrap items-center gap-1 px-2.5 py-1">
          <button type="button" onClick={() => setShowAllLinksOverride(!showAllLinks)} aria-label="显示全部链路" aria-pressed={showAllLinks} title={showAllLinks ? '切换到主干视图' : '当前仅显示主干链路，悬停或点击节点可查看该设备下联。点击显示全部链路。'} className={TB_BTN}>{showAllLinks ? '链路 · 全部' : hiddenBackboneLinkCount > 0 ? '链路 · 仅主干' : '链路 · 主干'}</button>
          {!showAllLinks && hiddenBackboneLinkCount > 0 && (
            <span className="hidden lg:inline-flex items-center rounded-lg border border-amber-200/80 bg-amber-50 px-2 py-1 text-[10px] font-medium text-amber-800 whitespace-nowrap" title={graphZh ? '点击或悬停节点可高亮该设备的全部关联链路；点击左侧按钮可显示全部链路（节点过多时较密集）。' : 'Click or hover a node to highlight its links, or toggle the button to show all links.'}>
              {graphZh ? `已隐藏 ${hiddenBackboneLinkCount} 条下联，点节点查看` : `${hiddenBackboneLinkCount} non-backbone links hidden`}
            </span>
          )}
          <button type="button" onClick={() => setPortLabelMode((m) => m === 'auto' ? 'hidden' : m === 'hidden' ? 'visible' : 'auto')} className={`rounded-xl border px-2.5 py-2 text-[10px] font-bold transition-all ${portLabelMode === 'visible' ? 'border-sky-200 bg-sky-50 text-sky-700' : portLabelMode === 'hidden' ? 'border-slate-200 bg-slate-50 text-slate-500' : 'border-cyan-200 bg-cyan-50 text-cyan-700'}`} aria-pressed={portLabelMode === 'visible'} title="切换端口标签：自动、隐藏、显示">{portLabelMode === 'visible' ? '隐藏端口' : portLabelMode === 'hidden' ? '显示端口' : '端口 · 自动'}</button>
          <label className="inline-flex h-8 items-center gap-1.5 rounded-xl border border-slate-200 px-2.5 text-[10px] font-bold leading-none text-slate-600">
            <span className="leading-none">{graphZh ? '着色' : 'Color'}</span>
            <select className="h-6 rounded-md bg-transparent px-0.5 py-0 text-[11px] font-semibold leading-none text-slate-800 outline-none" value={linkColorMode} onChange={(e) => setLinkColorMode(e.target.value === 'load' ? 'load' : 'bandwidth')}><option value="bandwidth">{graphZh ? '带宽' : 'Bandwidth'}</option><option value="load">{graphZh ? '负载' : 'Load'}</option></select>
          </label>
          <button type="button" onClick={() => setLayoutEditMode((v) => !v)} aria-pressed={layoutEditMode} className={`rounded-xl border px-2.5 py-2 text-[10px] font-bold transition-all cursor-pointer ${layoutEditMode ? 'border-blue-300 bg-blue-50 text-blue-700' : 'border-slate-200 text-slate-600 hover:bg-slate-50'}`}>{graphZh ? (layoutEditMode ? '完成编辑' : '编辑布局') : (layoutEditMode ? 'Done' : 'Edit layout')}</button>
          {smartDetailMode && (
            <span className="inline-flex items-center gap-1 rounded-xl border border-indigo-200 bg-indigo-50/80 px-2 py-1 text-[10px] font-bold text-indigo-700" data-testid="topology-lod-badge">
              <span>{graphZh ? '智能细节' : 'Smart Detail'}</span>
              <span>·</span>
              <span>{getTopologyLodTierLabel(activeLodTier, graphLanguage)}</span>
            </span>
          )}
          {selectedNodeIds.length > 0 && (
            <div className="inline-flex items-center gap-1.5 rounded-xl border border-sky-200 bg-sky-50/70 px-2 py-1 text-[10px] font-semibold text-sky-700">
              <span>已选 {selectedNodeIds.length}</span>
              <button type="button" aria-label="清除选择" onClick={() => closeDeviceDetailAndClear(true)} className="rounded px-1 text-sky-700 hover:bg-sky-100 cursor-pointer">清除</button>
            </div>
          )}
          <div className="ml-auto flex items-center gap-1.5">
            <div role="group" aria-label="缩放" className="inline-flex h-11 md:h-8 items-stretch overflow-hidden rounded-xl border border-slate-200 text-slate-600">
              <button type="button" onClick={() => zoomAroundViewportCenter((zoomTransformRef.current?.k ?? 1) / 1.14)} className="min-w-[44px] md:min-w-0 w-11 md:w-8 text-sm font-bold hover:bg-slate-50" aria-label="缩小">−</button>
              <button type="button" onClick={() => zoomAroundViewportCenter(1)} className="min-w-[48px] border-x border-slate-200 px-1.5 text-[11px] font-bold tabular-nums hover:bg-slate-50" aria-label={`当前缩放 ${zoomPercent}%，恢复到 100%`} title="恢复到 100%">{zoomPercent}%</button>
              <button type="button" onClick={() => zoomAroundViewportCenter((zoomTransformRef.current?.k ?? 1) * 1.14)} className="min-w-[44px] md:min-w-0 w-11 md:w-8 text-sm font-bold hover:bg-slate-50" aria-label="放大">+</button>
            </div>
            <button type="button" onClick={fitViewport} className={`${TB_BTN} min-h-[44px] md:min-h-0`} aria-label="适应全图">适应全图</button>
            {isMobile && (
              <button type="button" onClick={resetLayout} className={`${TB_BTN} min-h-[44px]`} aria-label="重置视图">重置</button>
            )}
            <button type="button" onClick={toggleFullscreen} className={`${TB_BTN} min-h-[44px] md:min-h-0`} aria-label="切换全屏">{isFullscreen ? '窗口' : '全屏'}</button>
          </div>
        </div>
        {layoutEditMode && (
          <div className="flex flex-nowrap items-center gap-1.5 overflow-x-auto whitespace-nowrap border-t border-slate-100 bg-slate-50/70 px-3 py-1.5">
            <button type="button" onClick={() => applyAutoLayout()} aria-label="自动布局" className="shrink-0 rounded-xl border border-cyan-200 bg-cyan-50 px-2 py-1.5 text-[10px] font-bold text-cyan-700 transition-all hover:border-cyan-300 hover:bg-cyan-100">自动布局</button>
            <label className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-2 text-[10px] font-bold text-slate-600">
              每行上限
              <input key={devicesPerRow} type="number" min={1} step={1} title="输入每行最多显示的设备数，画布较窄时会提前换行。按回车应用。" className="w-12 rounded border border-slate-200 bg-white px-1 py-0.5 text-right text-[11px] font-semibold text-slate-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-cyan-600 disabled:opacity-50" defaultValue={devicesPerRow} disabled={layoutHydrating || !devices.length || !viewport.width || !viewport.height} onBlur={({ currentTarget }) => { const next = currentTarget.valueAsNumber; if (!Number.isSafeInteger(next) || next < 1) currentTarget.value = String(devicesPerRow); else if (next !== devicesPerRow) applyAutoLayout('hierarchy', next); }} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur(); } }} />
            </label>
            <button type="button" onClick={toggleGridSnap} aria-label="网格吸附" aria-pressed={gridSnapEnabled} className={`shrink-0 rounded-xl border px-2 py-1.5 text-[10px] font-bold transition-all ${gridSnapEnabled ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-slate-200 bg-white text-slate-500 hover:bg-slate-50'}`}>网格吸附</button>
            <button type="button" onClick={() => setBoxSelectMode((v) => !v)} aria-label="框选模式" aria-pressed={boxSelectMode} className={`shrink-0 rounded-xl border px-2 py-1.5 text-[10px] font-bold transition-all ${boxSelectMode ? 'border-violet-200 bg-violet-50 text-violet-700' : 'border-slate-200 bg-white text-slate-500 hover:bg-slate-50'}`}>框选</button>
            <button type="button" onClick={undoLayout} disabled={!historyState.canUndo} aria-label="撤销布局" className="h-7 w-7 shrink-0 rounded-xl border border-slate-200 bg-white text-sm font-bold text-slate-600 transition-all hover:border-cyan-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-30">↶</button>
            <button type="button" onClick={redoLayout} disabled={!historyState.canRedo} aria-label="恢复布局" className="h-7 w-7 shrink-0 rounded-xl border border-slate-200 bg-white text-sm font-bold text-slate-600 transition-all hover:border-cyan-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-30">↷</button>
            <button type="button" onClick={resetLayout} className="shrink-0 rounded-xl border border-slate-200 bg-white px-2 py-1.5 text-[10px] font-bold text-slate-600 transition-all hover:border-cyan-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50" aria-label="重置视图">重置</button>
            <button type="button" onClick={() => void handleSaveLayout()} disabled={layoutHydrating || layoutSaveStatus === 'saving'} aria-label="保存布局" title={syncFullLayout ? undefined : (language === 'zh' ? '将当前视图的布局保存到此浏览器' : 'Save this view’s layout in this browser')} className="shrink-0 rounded-xl border border-blue-200 bg-blue-600 px-2 py-1.5 text-[10px] font-bold text-white transition-all hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50">保存</button>
            {iconCatalog?.can_manage && <button type="button" onClick={() => setIconLibraryTarget('catalog')} className="shrink-0 rounded-xl border border-slate-200 bg-white px-2 py-1.5 text-[10px] font-bold text-slate-600 transition-all hover:border-cyan-300 hover:bg-slate-50">{language === 'en' ? 'Icon library' : '图标库'}</button>}
            <div className="ml-auto flex shrink-0 items-center gap-1.5">
              <button type="button" onClick={() => void exportTopology('svg')} className="shrink-0 rounded-xl border border-slate-200 bg-white px-2 py-1.5 text-[10px] font-bold text-slate-600 transition-all hover:border-cyan-300 hover:bg-slate-50" aria-label="导出 SVG">SVG</button>
              <button type="button" onClick={() => void exportTopology('png')} className="shrink-0 rounded-xl border border-slate-200 bg-white px-2 py-1.5 text-[10px] font-bold text-slate-600 transition-all hover:border-cyan-300 hover:bg-slate-50" aria-label="导出 PNG">PNG</button>
            </div>
          </div>
        )}
      </div>
      <div ref={graphViewportRef} className="relative min-h-0 flex-1 overflow-hidden touch-none" style={{ touchAction: 'none' }}>
        {!devices.length && <div className="absolute inset-0 flex items-center justify-center text-sm text-slate-500">暂无拓扑数据</div>}
        {useCanvasEdges && <canvas ref={edgeCanvasRef} data-edge-renderer="canvas" className="topology-edge-canvas pointer-events-none absolute inset-0 h-full w-full" />}
        {devices.length > 0 && viewport.width > 0 && viewport.height > 0 && (
          <div className="absolute bottom-3 right-3 z-10">
            {!minimapOpen || !minimapSnapshot ? (
              <button type="button" onClick={() => setMinimapOpen(true)} aria-label="打开拓扑导航器" className="rounded-xl border border-slate-200 bg-white/95 px-3 py-1.5 text-[10px] font-bold tracking-[0.12em] text-slate-700 shadow-md backdrop-blur-sm transition hover:border-sky-300 hover:bg-white hover:text-sky-700 cursor-pointer">导航器</button>
            ) : (
              <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white/95 p-2.5 shadow-lg backdrop-blur-sm">
                <div className="mb-1.5 flex items-center justify-between gap-3"><span className="text-[10px] font-bold tracking-[0.14em] text-slate-600">导航器</span><button type="button" onClick={() => setMinimapOpen(false)} aria-label="隐藏拓扑导航器" className="text-[10px] font-semibold text-slate-600 transition hover:text-slate-900 cursor-pointer">隐藏</button></div>
                <div className="relative rounded-xl border border-slate-100 bg-slate-50" style={{ width: minimapSnapshot.panel.width, height: minimapSnapshot.panel.height }}>
                  {devices.length > 200 && (
                    <canvas ref={minimapCanvasRef} className="pointer-events-none absolute inset-0 h-full w-full rounded-xl" />
                  )}
                  <svg width={minimapSnapshot.panel.width} height={minimapSnapshot.panel.height} viewBox={`0 0 ${minimapSnapshot.panel.width} ${minimapSnapshot.panel.height}`} className="relative cursor-pointer rounded-xl" onClick={handleMinimapClick}>
                    <rect x="0" y="0" width={minimapSnapshot.panel.width} height={minimapSnapshot.panel.height} rx="12" fill="transparent" />
                    {minimapSnapshot.links.map((l) => <line key={l.id} x1={l.sourceX} y1={l.sourceY} x2={l.targetX} y2={l.targetY} stroke={l.color} strokeOpacity="0.8" strokeWidth={l.width} />)}
                    {minimapSnapshot.nodes.map((n) => <circle key={n.id} cx={n.x} cy={n.y} r={n.selected ? 4.6 : 3.3} fill={n.fill} stroke={n.selected ? '#0f172a' : '#ffffff'} strokeWidth={n.selected ? 1.5 : 1} />)}
                    <rect x={minimapSnapshot.viewport.x} y={minimapSnapshot.viewport.y} width={minimapSnapshot.viewport.width} height={minimapSnapshot.viewport.height} rx="6" fill="rgba(14,165,233,0.12)" stroke="rgba(2,132,199,0.9)" strokeWidth="1.5" />
                  </svg>
                </div>
              </div>
            )}
          </div>
        )}
        {hoveredDevice && isMobile && (
          <MobileBottomSheet
            open={Boolean(hoveredDevice)}
            onClose={() => closeDeviceDetailAndClear(true)}
            closeLabel="关闭设备浮层"
            title={hoveredDevice.hostname}
            subtitle={getLayerTone(hoveredDevice).label}
            footer={
              <div className="flex flex-col gap-2">
                {layoutEditMode && iconCatalog?.can_manage && !hoveredDevice.is_unmanaged && (
                  <button type="button" onClick={() => setIconLibraryTarget(hoveredDevice)} className="min-h-[44px] w-full rounded-xl border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50">
                    {language === 'en' ? 'Change icon' : '更换图标'}
                  </button>
                )}
                <button type="button" disabled={!onOpenWorkspace} onClick={(e) => { e.stopPropagation(); if (!onOpenWorkspace) return; clearHoverHideTimer(); setHoveredDeviceId(null); onOpenWorkspace(hoveredDevice); }} className="flex min-h-[44px] w-full items-center justify-center gap-1.5 rounded-xl bg-sky-600 px-3 py-2 text-xs font-extrabold text-white shadow-sm transition-colors hover:bg-sky-700 disabled:cursor-not-allowed disabled:opacity-50">
                  {graphZh ? '登录' : 'Login'}
                </button>
              </div>
            }
          >
            {hoveredDeviceNeighborCount > 0 && (
              <div className="mb-2.5 rounded-lg border border-cyan-100 bg-cyan-50 px-2.5 py-1.5 text-xs font-semibold text-cyan-700">
                已突出显示直接邻居与关联链路（{hoveredDeviceNeighborCount}）
              </div>
            )}
            {hasTopologyCollectionAnomaly(hoveredDevice) && (
              <div className="mb-2.5 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-2 text-xs leading-5 text-amber-900">
                <div className="font-extrabold">拓扑采集异常{hoveredDevice.topology_collection_method ? ` · ${hoveredDevice.topology_collection_method.toUpperCase()}` : ''}</div>
                {(['snmp', 'ssh'] as const).map((p) => { const r = hoveredDevice.topology_collection_protocol_results?.[p]; return r ? <div key={p} className="mt-1 break-words"><span className="font-bold">{p.toUpperCase()} {topologyCollectionStatusLabel(r.status)}</span>{r.detail ? ` · ${r.detail}` : ''}</div> : null; })}
                {hoveredDevice.topology_collection_error_code && <div className="mt-1 break-words font-mono">{hoveredDevice.topology_collection_error_code}</div>}
                {hoveredDevice.topology_collection_error_message && <div className="mt-1 break-words">{hoveredDevice.topology_collection_error_message}</div>}
              </div>
            )}
            <dl className="grid grid-cols-2 gap-x-3 gap-y-2.5 text-xs">
              <div className="col-span-2">
                <dt className="font-semibold text-slate-400">品牌 / 型号</dt>
                <dd className="mt-0.5 break-all font-semibold text-slate-700">{`${String(hoveredDevice.vendor || hoveredDevice.platform || '—').toUpperCase()} / ${hoveredDevice.model || '待核验'}`}</dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-400">管理地址</dt>
                <dd className="mt-0.5 break-all font-mono font-bold text-slate-700">{hoveredDevice.ip_address || '-'}</dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-400">运行时间</dt>
                <dd className="mt-0.5 font-semibold text-slate-700">{formatTopologyUptime(hoveredDevice.uptime)}</dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-400">CPU</dt>
                <dd className="mt-0.5 font-bold text-slate-700">{formatMetricPct(hoveredDevice.cpu_usage)}</dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-400">内存</dt>
                <dd className="mt-0.5 font-bold text-slate-700">{formatMetricPct(hoveredDevice.memory_usage)}</dd>
              </div>
            </dl>
          </MobileBottomSheet>
        )}
        {hoveredDevice && !isMobile && (
          <aside aria-label={graphZh ? '设备详情' : 'Device details'} className="pointer-events-auto absolute right-3 top-3 z-30 max-h-[calc(100%-64px)] w-[280px] overflow-y-auto rounded-2xl border border-slate-200 bg-white/97 p-3.5 shadow-[0_14px_34px_rgba(15,23,42,0.14)] backdrop-blur-sm">
            <div className="border-b border-slate-100 pb-2.5">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="truncate text-sm font-extrabold text-slate-900" title={hoveredDevice.hostname}>{hoveredDevice.hostname}</div>
                  <div className="mt-0.5 flex items-center gap-1.5 text-[10px] font-bold tracking-[0.06em] text-sky-700"><span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: getLayerTone(hoveredDevice).color }} />{getLayerTone(hoveredDevice).label}</div>
                </div>
                <button type="button" aria-label="关闭设备浮层" onClick={() => closeDeviceDetailAndClear(true)} className="shrink-0 rounded-md px-1.5 py-0.5 text-base leading-none text-slate-400 hover:bg-slate-100 hover:text-slate-700 cursor-pointer">×</button>
              </div>
              {hoveredDeviceNeighborCount > 0 && (
                <div className="mt-2 rounded-lg border border-cyan-100 bg-cyan-50 px-2 py-1 text-[10px] font-semibold text-cyan-700">已突出显示直接邻居与关联链路（{hoveredDeviceNeighborCount}）</div>
              )}
              {hasTopologyCollectionAnomaly(hoveredDevice) && (
                <div className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-2 py-1.5 text-[10px] leading-4 text-amber-900">
                  <div className="font-extrabold">拓扑采集异常{hoveredDevice.topology_collection_method ? ` · ${hoveredDevice.topology_collection_method.toUpperCase()}` : ''}</div>
                  {(['snmp', 'ssh'] as const).map((p) => { const r = hoveredDevice.topology_collection_protocol_results?.[p]; return r ? <div key={p} className="mt-1 break-words"><span className="font-bold">{p.toUpperCase()} {topologyCollectionStatusLabel(r.status)}</span>{r.detail ? ` · ${r.detail}` : ''}</div> : null; })}
                  {hoveredDevice.topology_collection_error_code && <div className="mt-1 break-words font-mono">{hoveredDevice.topology_collection_error_code}</div>}
                  {hoveredDevice.topology_collection_error_message && <div className="mt-1 break-words">{hoveredDevice.topology_collection_error_message}</div>}
                </div>
              )}
            </div>
            <dl className="mt-2.5 grid grid-cols-2 gap-x-3 gap-y-2 text-[10px]">
              <div className="col-span-2">
                <dt className="font-semibold text-slate-400">品牌 / 型号</dt>
                <dd className="mt-0.5 break-all font-semibold text-slate-700">{`${String(hoveredDevice.vendor || hoveredDevice.platform || '—').toUpperCase()} / ${hoveredDevice.model || '待核验'}`}</dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-400">管理地址</dt>
                <dd className="mt-0.5 break-all font-mono font-bold text-slate-700">{hoveredDevice.ip_address || '-'}</dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-400">运行时间</dt>
                <dd className="mt-0.5 font-semibold text-slate-700">{formatTopologyUptime(hoveredDevice.uptime)}</dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-400">CPU</dt>
                <dd className="mt-0.5 font-bold text-slate-700">{formatMetricPct(hoveredDevice.cpu_usage)}</dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-400">内存</dt>
                <dd className="mt-0.5 font-bold text-slate-700">{formatMetricPct(hoveredDevice.memory_usage)}</dd>
              </div>
            </dl>
            {layoutEditMode && iconCatalog?.can_manage && !hoveredDevice.is_unmanaged && <button type="button" onClick={() => setIconLibraryTarget(hoveredDevice)} className="mt-3 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-[11px] font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer">{language === 'en' ? 'Change icon' : '更换图标'}</button>}
            <button type="button" disabled={!onOpenWorkspace} onClick={(e) => { e.stopPropagation(); if (!onOpenWorkspace) return; clearHoverHideTimer(); setHoveredDeviceId(null); onOpenWorkspace(hoveredDevice); }} className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-xl bg-sky-600 px-3 py-2 text-[11px] font-extrabold text-white shadow-sm transition-colors hover:bg-sky-700 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer">登录</button>
          </aside>
        )}
        {linkLoadTooltip && (linkColorMode === 'load' || Boolean(linkLoadTooltip.title)) && (
          <div role="tooltip" className="pointer-events-none absolute z-30 flex max-w-[calc(100%-16px)] flex-col gap-1 rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white shadow-lg" style={{ left: linkLoadTooltip.x, top: linkLoadTooltip.y }}>
            {linkColorMode === 'load' ? (
              <div className="flex items-center gap-2">
                <span className="size-2 shrink-0 rounded-full" style={{ backgroundColor: linkLoadTooltip.isDown ? TOPOLOGY_LINK_DOWN_COLOR : getTopologyLinkLoadTier(linkLoadTooltip.load).color }} />
                <span>{linkLoadTooltip.isDown ? (graphZh ? '链路中断' : 'Link down') : linkLoadTooltip.load === null ? formatTopologyLinkLoadLabel(null, graphLanguage) : `${graphZh ? '链路负载' : 'Link load'} ${formatTopologyLinkUtilization(linkLoadTooltip.load)}`}{linkLoadTooltip.detail && <span className="block text-[10px] font-normal text-slate-300">{linkLoadTooltip.detail}</span>}</span>
              </div>
            ) : null}
            {linkLoadTooltip.title && (
              <div className="text-[11px] font-medium text-slate-100">{linkLoadTooltip.title}</div>
            )}
            {linkLoadTooltip.members && linkLoadTooltip.members.length > 0 && (
              <div className="border-t border-slate-700/80 pt-1 text-[10px] font-normal text-slate-300">
                {linkLoadTooltip.members.map((m, idx) => <div key={idx}>{m}</div>)}
              </div>
            )}
          </div>
        )}
        <div ref={motionRef} className="topology-motion-layer relative z-[1] h-full w-full origin-top-left">
          <svg ref={svgRef} className="topology-graph-svg relative z-[1] h-full w-full" style={{ overflow: devices.length >= 1000 ? 'visible' : undefined }} data-link-color-mode={linkColorMode} data-edge-mode={useCanvasEdges ? 'canvas' : 'svg'} data-smart-detail={smartDetailMode ? 'true' : 'false'} data-lod-tier={smartDetailMode ? activeLodTier : 'off'} />
        </div>
      </div>
      {iconLibraryTarget && iconCatalog?.can_manage && (
        <TopologyIconLibrary catalog={iconCatalog} device={iconLibraryTarget === 'catalog' ? undefined : { id: iconLibraryTarget.id, hostname: iconLibraryTarget.hostname, deviceType: getTopologyDeviceIconType(iconLibraryTarget) }} language={language} builtinIconUrl={getBuiltInTopologyIconUrl} onChanged={reloadIcons} onClose={() => setIconLibraryTarget(null)} />
      )}
    </div>
  );
};

export default TopologyGraph;

