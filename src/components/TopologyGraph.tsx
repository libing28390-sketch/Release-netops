import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import * as d3 from 'd3';
import { authHeaders } from '../api/http';
import { buildTopologyExportFilename, getTopologyExportPixelRatio, prepareTopologySvgExport } from '../utils/topologyExport';
import { buildTopologyGraphLinks, getTopologyLinkEvidenceDash } from '../utils/topologyGraphLinks';
import { buildFoldedChainPositions, buildRingGroupPositions, repairTopologyLayout } from '../utils/topologyLayout';
import {
  buildTopologyRoleLayeredPositions,
  isTopologyWirelessController,
  topologyDeviceRole,
  TOPOLOGY_SITE_SIDE_PADDING,
  TOPOLOGY_WIRELESS_CONTROL_HALF_WIDTH,
} from '../utils/topologyRoleLayout';
import { resolveTopologyDeviceLabelPlacements, resolveTopologyPortLabelPlacements, type TopologyLabelRect } from '../utils/topologyLabelLayout';
import { canonicalTopologyRole, topologyRoleLabel } from '../domain/topologyRoles';
import { getBuiltInTopologyIconUrl, getTopologyDeviceIconType, getTopologyIconDimensions } from '../domain/topologyDeviceIcons';
import { useTopologyIcons } from '../hooks/useTopologyIcons';
import TopologyIconLibrary from './TopologyIconLibrary';
import type { TopologyDeviceScope } from '../utils/topologyDevices';
import { formatTopologyLinkUtilization, getTopologyLinkLoadTier, getTopologyLinkUtilization, TOPOLOGY_LINK_LOAD_TIERS } from '../utils/topologyLinkLoad';

export const TOPOLOGY_CANVAS_EDGE_THRESHOLD = 150;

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

interface TopologyGraphProps {
  layoutScope?: TopologyDeviceScope; onDeviceOrderChange?: (ids: string[]) => void;
  devices: Device[]; links: Link[]; language?: string; initialDevicesPerRow?: number;
  fullscreenTargetRef?: React.RefObject<HTMLDivElement | null>; topologyIcons?: ReturnType<typeof useTopologyIcons>;
  onNodeClick?: (device: Device) => void; onClearSelection?: () => void; onOpenWorkspace?: (device: Device) => void;
  selectedNodeId?: string | null; selectedLinkKey?: string | null; onLinkClick?: (link: Link) => void;
  canvasEdgeThreshold?: number;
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
  positions: NonNullable<PersistedTopologyLayout['positions']>;
  manualPositions: NonNullable<PersistedTopologyLayout['manualPositions']>;
  devicesPerRow: number;
};
type MinimapSnapshot = {
  nodes: Array<{ id: string; x: number; y: number; fill: string; selected: boolean }>;
  links: Array<{ id: string; sourceX: number; sourceY: number; targetX: number; targetY: number; color: string; width: number }>;
  viewport: { x: number; y: number; width: number; height: number };
  bounds: { minX: number; minY: number; scale: number; offsetX: number; offsetY: number; width: number; height: number };
  panel: { width: number; height: number };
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

const getTopologyLinkStyle = (item: any, colorMode: LinkColorMode = 'bandwidth') => {
  const relationType = normalizeTopologyRelationType(item);
  if (item?.is_unmanaged) return { relationType: 'UNMANAGED', color: '#94a3b8', width: 2.2 };
  if (relationType === 'PHYSICAL') {
    const color = colorMode === 'load' ? getTopologyLinkLoadTier(getTopologyLinkUtilization(item)).color : getBandwidthTier(getLinkDisplayBandwidthMbps(item)).color;
    return { relationType, color, width: 3 };
  }
  return { relationType, ...(RELATION_STYLES[relationType] || RELATION_STYLES.UNKNOWN) };
};

const getTopologyEvidenceLabel = (item: any, language = 'zh') => {
  const zh = !String(language || '').toLowerCase().startsWith('en');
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

const paintDeviceIcon = (node: d3.Selection<SVGGElement, any, any, any>, device: Device & { iconUrl?: string }) => {
  node.select('.topology-device-icon-hit').attr('r', device.iconUrl ? 20 : 0);
  node.select('.topology-device-icon-fallback') .attr('r', device.is_unmanaged || !device.iconUrl ? 20 : 0)
    .attr('fill', device.is_unmanaged ? 'rgba(241,245,249,0.96)' : getNodeTone(device).fill);
  const glyph = node.select<SVGGElement>('.topology-device-glyph');
  glyph.selectAll('*').remove();
  if (device.iconUrl) {
    const size = getTopologyIconDimensions(getTopologyDeviceIconType(device));
    glyph.attr('shape-rendering', 'geometricPrecision').attr('pointer-events', 'none') .append('image')
      .attr('href', device.iconUrl).attr('x', -size.width / 2).attr('y', -size.height / 2)
      .attr('width', size.width).attr('height', size.height).attr('preserveAspectRatio', 'xMidYMid meet')
      .style('filter', device.is_unmanaged ? 'grayscale(1)' : null).style('opacity', device.is_unmanaged ? 0.72 : 1)
      .attr('pointer-events', 'none')
      .on('error', function () {
        const fb = getBuiltInTopologyIconUrl(getTopologyDeviceIconType(device));
        if (fb && fb !== this.getAttribute('href')) this.setAttribute('href', fb);
      });
  } else if (device.is_unmanaged) {
    glyph.append('text').attr('text-anchor', 'middle').attr('dominant-baseline', 'central')
      .attr('fill', '#64748b').attr('font-family', FONT_SANS).attr('font-size', '18px').attr('font-weight', '700')
      .attr('pointer-events', 'none').text('?');
  }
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
const isWideChar = (c: string) => /[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]/u.test(c);
const estimateTextWidth = (v: string) => Array.from(v).reduce((w, c) => w + (isWideChar(c) ? 11 : 5.8), 0);

const fitTopologyLabelText = (label: string, maxWidth: number) => {
  if (estimateTextWidth(label) <= maxWidth) return label;
  let result = '';
  for (const ch of Array.from(label)) {
    if (estimateTextWidth(`${result}${ch}...`) > maxWidth) break;
    result += ch;
  }
  return `${result || Array.from(label)[0] || ''}...`;
};

const wrapTopologyLabelLines = (label: string, maxWidth: number) => {
  const lines: string[] = [];
  let line = '';
  for (const ch of Array.from(label)) {
    if (line && estimateTextWidth(line + ch) > maxWidth) {
      const hyphen = line.lastIndexOf('-');
      if (hyphen >= Math.ceil(line.length * 0.55)) {
        lines.push(line.slice(0, hyphen + 1));
        line = line.slice(hyphen + 1);
      } else {
        lines.push(line);
        line = '';
      }
    }
    line += ch;
  }
  if (line) lines.push(line);
  return lines;
};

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

const computeRoutePoints = (source: { x: number; y: number }, target: { x: number; y: number }, offset: number, routingMode: 'straight' | 'orthogonal'): Array<[number, number]> => {
  const dx = target.x - source.x, dy = target.y - source.y, dist = Math.max(1, Math.hypot(dx, dy));
  const px = (-dy / dist) * offset, py = (dx / dist) * offset;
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

const buildMinimapSnapshot = (nodes: any[], links: any[], transform: d3.ZoomTransform, vw: number, vh: number, selectedNodeId?: string | null, colorMode: LinkColorMode = 'bandwidth'): MinimapSnapshot | null => {
  if (!nodes.length || !vw || !vh) return null;
  const panel = { width: 188, height: 132 };
  const xs = nodes.map((n) => Number(n.x || 0)), ys = nodes.map((n) => Number(n.y || 0));
  const minX = Math.min(...xs) - 70, maxX = Math.max(...xs) + 70, minY = Math.min(...ys) - 70, maxY = Math.max(...ys) + 70;
  const cw = Math.max(maxX - minX, 1), ch = Math.max(maxY - minY, 1);
  const scale = Math.min((panel.width - 28) / cw, (panel.height - 28) / ch);
  const offsetX = (panel.width - cw * scale) / 2, offsetY = (panel.height - ch * scale) / 2;
  const mx = (v: number) => offsetX + (v - minX) * scale, my = (v: number) => offsetY + (v - minY) * scale;
  return {
    nodes: nodes.map((n) => ({ id: n.id, x: mx(n.x || 0), y: my(n.y || 0), fill: getNodeTone(n).fill, selected: n.id === selectedNodeId })),
    links: links.map((l, i) => ({ id: String(l.link_key || l.id || i), sourceX: mx(l.source.x || 0), sourceY: my(l.source.y || 0), targetX: mx(l.target.x || 0), targetY: my(l.target.y || 0), color: getTopologyLinkStyle(l, colorMode).color, width: 2.5 })),
    viewport: { x: mx(-transform.x / transform.k), y: my(-transform.y / transform.k), width: Math.max((vw / transform.k) * scale, 18), height: Math.max((vh / transform.k) * scale, 14) },
    bounds: { minX, minY, scale, offsetX, offsetY, width: cw, height: ch }, panel,
  };
};

interface InteractiveSceneHandle {
  nodes: LayoutNode[];
  d3Links: any[];
  activeDeviceIds: Set<string>;
  neighborMap: Map<string, Set<string>>;
  useCanvasEdges: boolean;
  gridBg: d3.Selection<SVGRectElement, unknown, null, undefined>;
  node: d3.Selection<SVGGElement, LayoutNode, SVGGElement, unknown>;
  selectionRing: d3.Selection<SVGCircleElement, LayoutNode, SVGGElement, unknown>;
  iconFallback: d3.Selection<SVGCircleElement, LayoutNode, SVGGElement, unknown>;
  linkLayer: d3.Selection<SVGGElement, unknown, null, undefined>;
  link: d3.Selection<SVGPathElement, any, SVGGElement, unknown> | null;
  linkHitArea: d3.Selection<SVGPathElement, any, SVGGElement, unknown> | null;
  crossingGuide: d3.Selection<SVGGElement, unknown, null, undefined>;
  portLabelGroup: d3.Selection<SVGGElement, any, SVGGElement, unknown>;
  applyInteractiveStyles: (hoverDeviceId?: string | null) => void;
  redrawCanvasEdges: () => void;
  injectExportEdges: () => () => void;
  syncMinimap: (transform?: d3.ZoomTransform) => void;
}

const TopologyGraph: React.FC<TopologyGraphProps> = ({
  devices, links, language, initialDevicesPerRow, fullscreenTargetRef, topologyIcons,
  onNodeClick, onClearSelection, onOpenWorkspace, selectedNodeId, selectedLinkKey,
  onLinkClick, onDeviceOrderChange, layoutScope = 'all', canvasEdgeThreshold = TOPOLOGY_CANVAS_EDGE_THRESHOLD,
}) => {
  const syncFullLayout = layoutScope === 'all';
  const layoutStorageKey = syncFullLayout ? TOPOLOGY_LAYOUT_STORAGE_KEY : `${TOPOLOGY_LAYOUT_STORAGE_KEY}.${layoutScope}`;
  const graphLanguage = language || (typeof document !== 'undefined' ? document.documentElement.lang : 'zh');
  const graphZh = !String(graphLanguage || '').toLowerCase().startsWith('en');
  const svgRef = useRef<SVGSVGElement>(null);
  const edgeCanvasRef = useRef<HTMLCanvasElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const graphViewportRef = useRef<HTMLDivElement>(null);
  const sceneRef = useRef<InteractiveSceneHandle | null>(null);
  // Stable callback refs so parent re-renders NEVER trigger structural SVG rebuilds
  const onNodeClickRef = useRef(onNodeClick); onNodeClickRef.current = onNodeClick;
  const onLinkClickRef = useRef(onLinkClick); onLinkClickRef.current = onLinkClick;
  const onDeviceOrderChangeRef = useRef(onDeviceOrderChange); onDeviceOrderChangeRef.current = onDeviceOrderChange;
  const persistedPositionsRef = useRef<Record<string, { x: number; y: number }>>({});
  const manualPositionsRef = useRef<Record<string, { x: number; y: number }>>({});
  const deviceLabelBoundsRef = useRef<TopologyLabelRect[]>([]), siteFrameBoundsRef = useRef<TopologyLabelRect[]>([]);
  const zoomBehaviorRef = useRef<d3.ZoomBehavior<SVGSVGElement, unknown> | null>(null);
  const svgSelectionRef = useRef<d3.Selection<SVGSVGElement, unknown, null, undefined> | null>(null);
  const zoomTransformRef = useRef<d3.ZoomTransform | null>(null), refitOnRenderRef = useRef(false), userInteractedZoomRef = useRef(false);
  const persistTimerRef = useRef<number | null>(null), suppressPersistRef = useRef(false);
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
  const [linkLoadTooltip, setLinkLoadTooltip] = useState<{ x: number; y: number; load: number | null; detail?: string } | null>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const hoverHideTimerRef = useRef<number | null>(null);
  const hoverFocusIdRef = useRef<string | null>(null);
  const selectedNodeIdsKey = selectedNodeIds.join('|');
  // Refs synced for O(1) imperative access without structural rebuilds
  const interactiveStateRef = useRef({
    selectedNodeIds, selectedNodeId: selectedNodeId ?? null, selectedLinkKey: selectedLinkKey ?? null,
    hoveredLinkId, portLabelMode, showAllLinks, linkColorMode,
  });
  interactiveStateRef.current = {
    selectedNodeIds, selectedNodeId: selectedNodeId ?? null, selectedLinkKey: selectedLinkKey ?? null,
    hoveredLinkId, portLabelMode, showAllLinks, linkColorMode,
  };
  const localTopologyIcons = useTopologyIcons(devices, !topologyIcons);
  const { catalog: iconCatalog, reload: reloadIcons, iconUrl } = topologyIcons ?? localTopologyIcons;
  const iconUrlRef = useRef(iconUrl);
  useLayoutEffect(() => {
    iconUrlRef.current = iconUrl;
    if (!svgRef.current) return;
    d3.select(svgRef.current).selectAll<SVGGElement, LayoutNode>('.topology-node').each(function (d) {
      const url = iconUrl(d);
      if (url === d.iconUrl) return;
      d.iconUrl = url;
      paintDeviceIcon(d3.select(this), d);
    });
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
    hoverHideTimerRef.current = window.setTimeout(() => { hoverFocusIdRef.current = null; sceneRef.current?.applyInteractiveStyles(null); setHoveredDeviceId(null); setHoveredLinkId(null); setLinkLoadTooltip(null); hoverHideTimerRef.current = null; }, 180);
  };
  const clearDeviceHoverFocus = () => { hoverFocusIdRef.current = null; sceneRef.current?.applyInteractiveStyles(null); };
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
    setHoveredDeviceId(null);
    const vp = graphViewportRef.current;
    if (interactiveStateRef.current.linkColorMode !== 'load' || normalizeTopologyRelationType(link) !== 'PHYSICAL' || !vp) {
      setLinkLoadTooltip(null);
      return;
    }
    const bounds = vp.getBoundingClientRect();
    const px = event.clientX - bounds.left, py = event.clientY - bounds.top;
    const load = getTopologyLinkUtilization(link);
    const detail = load === null
      ? (link.operational_state === 'down' || link.operational_state === 'stale'
        ? (graphZh ? '链路中断或陈旧' : 'Link down or stale')
        : (!link.source_interface_snapshot && !link.target_interface_snapshot
          ? (graphZh ? '两端均无端口遥测' : 'No port telemetry at either end')
          : (graphZh ? '端口无有效利用率' : 'No valid port utilization')))
      : undefined;
    setLinkLoadTooltip({ x: Math.max(8, Math.min(px + 12, bounds.width - 188)), y: Math.max(8, py >= 52 ? py - 44 : py + 14), load, detail });
  };
  useEffect(() => { setLinkLoadTooltip(null); }, [links, linkColorMode]);
  useEffect(() => {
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
    before: TopologyLayoutSnapshot['positions'], after: TopologyLayoutSnapshot['positions'],
    opts: { nextDevicesPerRow?: number; nextTransform?: d3.ZoomTransform | null; nextManualPositions?: TopologyLayoutSnapshot['manualPositions'] } = {},
  ) => {
    const nextDpr = opts.nextDevicesPerRow ?? devicesPerRow, nextManual = opts.nextManualPositions ?? manualPositionsRef.current;
    if (devicesPerRow === nextDpr && positionsEqual(before, after) && positionsEqual(manualPositionsRef.current, nextManual)) return;
    if (layoutHistoryIndexRef.current < 0) {
      layoutHistoryRef.current = [{ positions: clonePositions(before), manualPositions: manualPositionsRef.current, transform: cloneTransform(zoomTransformRef.current), devicesPerRow }];
      layoutHistoryIndexRef.current = 0;
    }
    layoutHistoryRef.current = [...layoutHistoryRef.current.slice(0, layoutHistoryIndexRef.current + 1), { positions: clonePositions(after), manualPositions: nextManual, transform: cloneTransform(opts.nextTransform ?? zoomTransformRef.current), devicesPerRow: nextDpr }];
    layoutHistoryIndexRef.current += 1; refreshHistoryState();
  };
  const syncLayoutToBackend = async (layout: PersistedTopologyLayout): Promise<boolean | null> => {
    try {
      const headers = authHeaders(true) as Record<string, string>;
      return headers.Authorization ? (await fetch('/api/topology/layout', { method: 'PUT', headers, body: JSON.stringify({ layout }) })).ok : null;
    } catch { return false; }
  };
  const persistCurrentLayout = (displayMode: TopologyLayoutMode = layoutMode, nextRouting = routingMode, nextDpr = devicesPerRow, immediate = false) => {
    if (!hydrationCompleteRef.current) return;
    const layout: PersistedTopologyLayout = {
      schema: TOPOLOGY_LAYOUT_SCHEMA, rowLayout: 'adaptive', positions: persistedPositionsRef.current, manualPositions: manualPositionsRef.current,
      transform: cloneTransform(zoomTransformRef.current), layoutMode: 'free', displayMode, routingMode: nextRouting, devicesPerRow: nextDpr,
    };
    const localSaved = writePersistedLayout(layoutStorageKey, layout);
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
    persistedPositionsRef.current = clonePositions(s.positions); manualPositionsRef.current = s.manualPositions;
    zoomTransformRef.current = s.transform ? d3.zoomIdentity.translate(s.transform.x, s.transform.y).scale(s.transform.k) : null;
    setDevicesPerRow(s.devicesPerRow); persistCurrentLayout(layoutMode, routingMode, s.devicesPerRow); setLayoutVersion((v) => v + 1); refreshHistoryState();
  };
  const undoLayout = () => stepLayoutHistory(-1), redoLayout = () => stepLayoutHistory(1);
  const undoRedoRef = useRef({ undoLayout, redoLayout }); undoRedoRef.current = { undoLayout, redoLayout };
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (containerRef.current?.closest('[inert]') || (e.target as HTMLElement | null)?.closest?.('input, textarea, select, button, a[href], [contenteditable="true"]')) return;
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
  useEffect(() => {
    const persisted = readPersistedLayout(layoutStorageKey);
    hydrationCompleteRef.current = false; setLayoutHydrating(true); setLayoutMode('hierarchy');
    const applyLoaded = (raw: PersistedTopologyLayout, bumpVersion: boolean) => {
      const compatible = raw.schema === TOPOLOGY_LAYOUT_SCHEMA && raw.layoutMode === 'free' && String(raw.displayMode || '') === 'hierarchy';
      const dpr = readDevicesPerRow(compatible && Object.keys(raw.positions || {}).length > 0 ? raw.devicesPerRow : undefined, defaultDevicesPerRow);
      setDevicesPerRow(dpr);
      persistedPositionsRef.current = compatible ? (raw.positions || {}) : {};
      manualPositionsRef.current = compatible ? (raw.manualPositions || {}) : {};
      const k = Number(raw.transform?.k || 1);
      const pathological = Math.min(dpr, devices.length) <= COMPACT_DEVICES_PER_ROW && k <= 0.5 && devices.length <= 25;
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
  }, [defaultDevicesPerRow, devices.length, layoutStorageKey, syncFullLayout]);
  useEffect(() => {
    const onFs = () => { refitOnRenderRef.current = true; setIsFullscreen(!!document.fullscreenElement); };
    document.addEventListener('fullscreenchange', onFs);
    return () => document.removeEventListener('fullscreenchange', onFs);
  }, []);
  useEffect(() => () => { if (persistTimerRef.current) window.clearTimeout(persistTimerRef.current); clearHoverHideTimer(); }, []);
  const applyTransform = (t: d3.ZoomTransform) => { if (svgSelectionRef.current && zoomBehaviorRef.current) svgSelectionRef.current.call(zoomBehaviorRef.current.transform as any, t); };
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
    const cleanup = sceneRef.current?.injectExportEdges?.();
    const topo = await prepareTopologySvgExport(svgRef.current).finally(() => cleanup?.());
    if (!topo) return;
    const url = URL.createObjectURL(new Blob([topo.source], { type: 'image/svg+xml;charset=utf-8' }));
    const filename = buildTopologyExportFilename(getExportSiteLabel(), fmt);
    const dl = (href: string) => { const a = Object.assign(document.createElement('a'), { href, download: filename }); document.body.appendChild(a); a.click(); a.remove(); };
    if (fmt === 'svg') { dl(url); setTimeout(() => URL.revokeObjectURL(url), 0); return; }
    const img = new Image();
    img.onload = () => {
      const scale = getTopologyExportPixelRatio(topo.width, topo.height);
      const canvas = Object.assign(document.createElement('canvas'), { width: Math.max(1, Math.floor(topo.width * scale)), height: Math.max(1, Math.floor(topo.height * scale)) });
      const ctx = canvas.getContext('2d');
      if (ctx) { ctx.fillStyle = '#ffffff'; ctx.fillRect(0, 0, canvas.width, canvas.height); ctx.drawImage(img, 0, 0, canvas.width, canvas.height); dl(canvas.toDataURL('image/png')); }
      URL.revokeObjectURL(url);
    };
    img.onerror = () => URL.revokeObjectURL(url);
    img.src = url;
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
    const svg = d3.select(svgRef.current);
    svgSelectionRef.current = svg;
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
    const zoom = d3.zoom<SVGSVGElement, unknown>() .scaleExtent([0.35, 3.2])
      .filter((event: any) => {
        if (dragStateRef.current.id) return false;
        if (event.type === 'wheel') return true;
        if (spacePressedRef.current) return !event.ctrlKey && (!event.button || event.button === 0);
        if (event.shiftKey || shiftPressedRef.current || boxSelectModeRef.current) return false;
        if ((event.target as Element | null)?.closest?.('.topology-node') && ['mousedown', 'pointerdown', 'touchstart'].includes(event.type)) return false;
        return !event.ctrlKey && (!event.button || event.button === 0);
      })
      .on('start', (e) => { if (e.sourceEvent?.type !== 'wheel') svg.style('cursor', 'grabbing'); })
      .on('zoom', (e) => {
        zoomTransformRef.current = e.transform;
        setZoomPercent(Math.round(e.transform.k * 100));
        g.attr('transform', e.transform.toString());
        if (useCanvasEdges) redrawCanvasEdges();
        syncMinimap(e.transform);
      })
      .on('end', () => {
        svg.style('cursor', 'grab');
        if (suppressPersistRef.current) { suppressPersistRef.current = false; return; }
        userInteractedZoomRef.current = true;
        persistCurrentLayout();
      });
    zoomBehaviorRef.current = zoom;
    svg.style('cursor', 'grab').style('touch-action', 'none').style('user-select', 'none').call(zoom as any);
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
    const ringPositions = !hasCompletePersisted ? buildRingGroupPositions(devices, links, width, height, autoPositions || structuredPositions || seededPositions) : {};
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
    const getStableLinkSortKey = (l: any) => [
      [String(l.source_device_id || ''), normalizeGraphInterface(l.source_port || l.source_port_normalized)],
      [String(l.target_device_id || ''), normalizeGraphInterface(l.target_port || l.target_port_normalized)],
    ].sort((a, b) => a[0].localeCompare(b[0])).flat().join('::');
    const d3Links = buildTopologyGraphLinks(nodes, links)
      .sort((a, b) => getStableLinkSortKey(a).localeCompare(getStableLinkSortKey(b), undefined, { numeric: true, sensitivity: 'base' }));
    nodes.forEach((n) => {
      if (!n.positionedManually) {
        const virtualHierarchy = layoutMode === 'hierarchy' && Boolean(structuredPositions?.[n.id]) && !ringPositions[n.id];
        n.x = clampPosition(n.x || width / 2, 48, (virtualHierarchy ? Math.max(width, layoutWidth) : width) - 48);
        n.y = virtualHierarchy ? Math.max(56, Number(n.y) || height / 2) : clampPosition(n.y || height / 2, 56, height - 56);
      }
      persistedPositionsRef.current[n.id] = { x: n.x, y: n.y };
    });
    onDeviceOrderChangeRef.current?.([...nodes].sort((a, b) => a.x - b.x || a.y - b.y).map(({ id }) => id));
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
      const tiers = linkColorMode === 'load'
        ? TOPOLOGY_LINK_LOAD_TIERS.map((t) => ({ color: t.color, label: graphZh ? t.labelZh : t.label }))
        : BANDWIDTH_TIERS.filter((t) => t.key !== 'unknown' && siteLinks.some((l: any) => getBandwidthTier(getLinkDisplayBandwidthMbps(l)).key === t.key));
      if (linkColorMode === 'bandwidth' && tiers.length === 0) return;
      const lg = siteGuide.append('g').attr('class', 'topology-link-color-legend').attr('transform', `translate(${x}, ${y})`);
      lg.append('text').attr('x', 0).attr('y', 0).attr('dominant-baseline', 'middle').attr('fill', '#64748b')
        .attr('font-family', FONT_SANS).attr('font-size', '10px').attr('font-weight', 600)
        .text(linkColorMode === 'load' ? (graphZh ? '负载' : 'Load') : (graphZh ? '带宽' : 'Bandwidth'));
      let cx = 72;
      tiers.forEach((tier) => {
        lg.append('line').attr('x1', cx).attr('y1', 0).attr('x2', cx + 24).attr('y2', 0).attr('stroke', tier.color).attr('stroke-width', 2.5);
        lg.append('text').attr('x', cx + 30).attr('y', 0).attr('dominant-baseline', 'middle').attr('fill', '#475569')
          .attr('font-family', FONT_SANS).attr('font-size', '9px').attr('font-weight', 700).text(tier.label);
        cx += 48 + tier.label.length * 5.8;
      });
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
    if (structuredPositions) {
      const roleBandTopInset = 70, roleHeadingColW = 156, siteHeaderH = 60, summaryH = 26, summaryScale = 13 / 11;
      const groupedSites = new Map<string, { label: string; nodes: LayoutNode[] }>();
      nodes.forEach((n) => {
        const key = getSiteKey(n.site_id || n.site);
        const cur = groupedSites.get(key) || { label: String(n.site || '').trim() || '未分配站点', nodes: [] };
        cur.nodes.push(n);
        groupedSites.set(key, cur);
      });
      Array.from(groupedSites.values()).forEach((site) => {
        let left = Math.min(...site.nodes.map((n) => n.x)) - TOPOLOGY_SITE_SIDE_PADDING;
        let right = Math.max(...site.nodes.map((n) => n.x)) + TOPOLOGY_SITE_SIDE_PADDING;
        if (right - left < 680) { const d = (680 - (right - left)) / 2; left -= d; right += d; }
        if (!site.nodes.some((n) => n.positionedManually)) { left = Math.max(8, left); right = Math.min(Math.max(width, layoutWidth) - 8, right); }
        const wired = site.nodes.filter((n) => !isTopologyWirelessController(n));
        if (wired.length) left = Math.min(left, Math.min(...wired.map((n) => n.x)) - roleHeadingColW - TOPOLOGY_SITE_SIDE_PADDING);
        const bodyTop = Math.min(...site.nodes.map((n) => isTopologyWirelessController(n) ? n.y - 72 : Math.min(n.y, structuredPositions[n.id]?.y ?? n.y) - roleBandTopInset));
        const top = bodyTop - siteHeaderH;
        const bottom = Math.max(...site.nodes.map((n) => Math.max(n.y, structuredPositions[n.id]?.y ?? n.y))) + 118;
        siteFrameBounds.push({ x: (left + right) / 2, y: (top + bottom) / 2, width: right - left, height: bottom - top });
        const frameW = Math.max(right - left, 1), frameH = Math.max(bottom - top, 1);
        registerBackdrop(
          siteGuide.append('rect').attr('class', 'topology-site-frame').attr('x', left).attr('y', top).attr('width', frameW).attr('height', frameH)
            .attr('rx', 16).attr('stroke', '#e2e8f0').attr('stroke-width', 1.5).attr('filter', useCanvasEdges ? null : 'url(#shadow)'),
          left, top, frameW, frameH, 16, '#f8fafc',
        );
        const siteIds = new Set(site.nodes.map((n) => n.id));
        const siteLinks = d3Links.filter((l: any) => siteIds.has(l.source_device_id) && siteIds.has(l.target_device_id));
        const logicalCount = new Set(siteLinks.map((l: any) => [l.source_device_id, l.target_device_id].sort().join('::'))).size;
        const hasAgg = siteLinks.some((l: any) => String(l.link_kind || '').toLowerCase() === 'aggregation');
        const siteName = site.label.length > 18 ? `${site.label.slice(0, 18)}...` : site.label;
        const label = hasAgg ? `▣ ${siteName} · ${site.nodes.length} 台设备 · ${logicalCount} 条逻辑链路 · ${siteLinks.length} 条设备链路` : `▣ ${siteName} · ${site.nodes.length} 台设备 · ${siteLinks.length} 条链路`;
        const lw = Math.min(Math.max(120, estimateTextWidth(label) * summaryScale + 28), Math.max(72, right - left - 20));
        const lc = clampPosition((left + right) / 2, left + lw / 2 + 8, right - lw / 2 - 8);
        appendPillText(siteGuide, { x: lc, y: top + siteHeaderH / 2, w: lw, h: summaryH, text: fitTopologyLabelText(label, (lw - 28) / summaryScale), fontSize: 13, cls: 'topology-site-summary' });
        const controllers = site.nodes.filter((n) => isTopologyWirelessController(n));
        const controlLeft = controllers.length ? Math.max(left + 24, Math.min(...controllers.map((n) => n.x)) - TOPOLOGY_WIRELESS_CONTROL_HALF_WIDTH) : right;
        if (controllers.length) {
          const ct = Math.min(...controllers.map((n) => n.y)) - 72;
          const cb = Math.max(...controllers.map((n) => n.y)) + 90;
          const cw = Math.max(1, right - controlLeft - 12), ch = cb - ct;
          registerBackdrop(
            siteGuide.append('rect').attr('class', 'topology-wireless-control-frame').attr('x', controlLeft).attr('y', ct).attr('width', cw).attr('height', ch).attr('rx', 12).attr('stroke', '#ddd6fe'),
            controlLeft, ct, cw, ch, 12, '#f5f3ff',
          );
          siteGuide.append('text').attr('x', controlLeft + 12).attr('y', ct + 22).attr('font-size', 18).attr('font-weight', 800).attr('fill', '#6d28d9')
            .text(language === 'zh' ? `无线控制区 · ${controllers.length}` : `Wireless control · ${controllers.length}`);
        }
        const rowGroups = new Map<number, LayoutNode[]>();
        site.nodes.forEach((n) => {
          if (isTopologyWirelessController(n)) return;
          const y = structuredPositions[n.id]?.y ?? n.y;
          rowGroups.set(y, [...(rowGroups.get(y) || []), n]);
        });
        const roleBands: Array<{ label: string; tone: ReturnType<typeof getLayerTone>; rows: number[]; count: number }> = [];
        [...rowGroups.entries()].sort(([a], [b]) => a - b).forEach(([y, row]) => {
          const rLabel = [...new Set(row.map((n) => getLayerTone(n).label))].sort().join(' / ');
          const prev = roleBands.at(-1);
          if (prev?.label === rLabel) { prev.rows.push(y); prev.count += row.length; }
          else roleBands.push({ label: rLabel, tone: getLayerTone(row[0]), rows: [y], count: row.length });
        });
        const bandW = Math.max(1, Math.min(right - 12, controlLeft - (controllers.length ? 12 : 0)) - left - 12);
        const headingW = Math.min(roleHeadingColW - 16, bandW - 28);
        roleBands.forEach(({ label: rLabel, tone, rows, count }) => {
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
        rowGroups.forEach((row, y) => {
          if (!row.every((n) => topologyDeviceRole(n) === 'wireless_ap')) return;
          const ids = new Set(row.map((n) => n.id));
          const parents = new Set<string>();
          links.forEach((l) => {
            const srcs = [...(l.discovery_sources || []), l.discovery_source || ''].join(' ').toLowerCase();
            if (l.inferred || (String(l.relation_type || '').toUpperCase() !== 'PHYSICAL' && !srcs.includes('lldp'))) return;
            const pid = ids.has(l.source_device_id) ? l.target_device_id : ids.has(l.target_device_id) ? l.source_device_id : '';
            const p = devices.find((d) => d.id === pid);
            if (p && ['access', 'switch', 'distribution', 'core'].includes(topologyDeviceRole(p))) parents.add(p.hostname);
          });
          const uplink = parents.size === 1 ? [...parents][0] : parents.size > 1 ? '多上联' : '上联待确认';
          siteGuide.append('text').attr('class', 'topology-wireless-uplink').attr('x', left + 28).attr('y', y - 25)
            .attr('fill', '#6d28d9').attr('font-family', FONT_SANS).attr('font-size', 13).attr('font-weight', 650)
            .text(fitTopologyLabelText(`${uplink} · ${row.length} 台 AP`, (headingW * 11) / 13));
        });
        drawLinkColorLegend(left + 24, bottom - 24, siteLinks);
      });
    } else {
      if (linkColorMode === 'load') drawLinkColorLegend(Math.min(...nodes.map((n) => n.x)) - 30, Math.max(...nodes.map((n) => n.y)) + 76, d3Links);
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
      devices.forEach((d) => { const k = getSiteKey(d.site_id || d.site); bySite.set(k, [...(bySite.get(k) || []), d]); });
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
        const sLabel = `${site.label.length > 12 ? `${site.label.slice(0, 12)}...` : site.label} · ${site.count} 台设备${siteSummary ? ` · ${siteSummary}` : ''}`;
        const sw = Math.min(Math.max(96, estimateTextWidth(sLabel) + 20), Math.max(72, width - 16));
        appendPillText(siteGuide, { x: clampPosition(site.x, sw / 2 + 8, width - sw / 2 - 8), y: 18, w: sw, h: 22, text: fitTopologyLabelText(sLabel, sw - 20), fontSize: 11 });
      });
    }
    // Parallel link offsets
    const getLinkIdentity = (l: any, i = 0) => String(l.link_key || l.id || `link-${i}`);
    const pairCount = new Map<string, number>();
    const pairIndex = new Map<string, number>();
    const parallelOffset = new Map<string, number>();
    d3Links.forEach((l: any) => {
      const pair = [String(l.source_device_id || l.source?.id || ''), String(l.target_device_id || l.target?.id || '')].sort().join('::');
      pairCount.set(pair, (pairCount.get(pair) || 0) + 1);
    });
    d3Links.forEach((l: any, i: number) => {
      const pair = [String(l.source_device_id || l.source?.id || ''), String(l.target_device_id || l.target?.id || '')].sort().join('::');
      const count = pairCount.get(pair) || 1;
      const idx = pairIndex.get(pair) || 0;
      pairIndex.set(pair, idx + 1);
      parallelOffset.set(getLinkIdentity(l, i), count <= 1 ? 0 : (idx - (count - 1) / 2) * 24);
    });
    const getOffset = (l: any, i = 0) => parallelOffset.get(getLinkIdentity(l, i)) || 0;
    const getAggregationLinkTitle = (item: any) => {
      const src = getLinkEndpointLabel(item, 'source') || '-', tgt = getLinkEndpointLabel(item, 'target') || '-';
      const bw = getBandwidthTier(getLinkDisplayBandwidthMbps(item)).label;
      const ev = getTopologyEvidenceLabel(item, graphLanguage);
      const util = getTopologyLinkUtilization(item);
      const load = linkColorMode === 'load' && normalizeTopologyRelationType(item) === 'PHYSICAL'
        ? (util === null ? (graphZh ? ' · 负载无数据' : ' · No load data') : ` · ${graphZh ? '负载' : 'Load'} ${formatTopologyLinkUtilization(util)}`)
        : '';
      if (!isRealAggregationLink(item)) return `${src} ↔ ${tgt} · ${bw} · ${ev}${load}`;
      const members = (Array.isArray(item.members) ? item.members : []).map((m: any) =>
        `${getFullInterfaceLabel(m?.source?.name || m?.source?.normalized) || '-'} ↔ ${getFullInterfaceLabel(m?.target?.name || m?.target?.normalized) || '-'}`,
      );
      return [`${src} ↔ ${tgt} · ${String(item.aggregation_protocol || 'LAG').trim() || 'LAG'} · ${bw} · ${Number(item.active_member_count || 0)}/${Number(item.member_count || members.length)} ${graphZh ? '个成员' : 'members'} · ${ev}${load}`, ...members].join('\n');
    };
    const linkLayer = g.append('g').attr('stroke-linecap', 'round');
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
        .attr('stroke', (item: any) => getTopologyLinkStyle(item, linkColorMode).color)
        .attr('stroke-dasharray', (item: any) => getTopologyLinkEvidenceDash(item))
        .attr('stroke-linejoin', 'round');
      link.append('title').text(getAggregationLinkTitle);
    }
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
    const portLabelGroup = g.append('g').selectAll<SVGGElement, any>('g').data(labelledLinks).join('g') .attr('class', 'topology-port-label-group')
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
    const selectionBoxRect = g.append('g').attr('pointer-events', 'none').append('rect').attr('class', 'topology-selection-box').style('display', 'none');
    let selectionBoxStart: { x: number; y: number; pointerId: number; additive: boolean } | null = null;
    let dragFrame: number | null = null;
    // Nodes
    const node = g.append('g').selectAll<SVGGElement, LayoutNode>('g').data(nodes).join('g').attr('class', 'topology-node').style('cursor', 'grab')
      .call(d3.drag<any, any>().container(g.node()!).clickDistance(3).filter((e: any) => !e.ctrlKey && !e.shiftKey && !shiftPressedRef.current && !spacePressedRef.current && (!e.button || e.button === 0)).on('start', dragstarted).on('drag', dragged).on('end', dragended))
      .on('click', (event, d) => { if (event.shiftKey || event.ctrlKey || event.metaKey) { setSelectedNodeIds((cur) => cur.includes(d.id) ? cur.filter((id) => id !== d.id) : [...cur, d.id]); return; } setSelectedNodeIds([d.id]); updateHoverCard(event, d); onNodeClickRef.current?.(d); })
      .on('pointerenter', (_e, d) => updateDeviceHoverFocus(d)).on('pointermove', (_e, d) => updateDeviceHoverFocus(d)).on('pointerleave', () => clearDeviceHoverFocus());
    const selectionRing = node.append('circle').attr('class', 'topology-selection-ring').attr('fill', 'none').attr('pointer-events', 'none');
    node.append('circle').attr('class', 'topology-device-icon-hit').attr('fill', 'transparent').attr('stroke', 'none').style('cursor', 'pointer');
    const iconFallback = node.append('circle').attr('class', 'topology-device-icon-fallback').attr('stroke', (d) => d.is_unmanaged ? '#94a3b8' : getNodeTone(d).stroke).attr('stroke-dasharray', (d) => d.is_unmanaged ? '3,2' : 'none').style('cursor', 'pointer');
    node.append('circle').attr('class', 'node-status-dot').attr('r', 4.5).attr('cx', 13).attr('cy', -17).attr('fill', getDeviceStatusColor).attr('stroke', '#ffffff').attr('stroke-width', 1.5)
      .append('title').text((d) => `设备状态：${getDeviceStatusLabel(d)} · 未处理告警：${Number(d.open_alert_count || 0)} 条`);
    node.append('g').attr('class', 'topology-device-glyph').attr('opacity', 1);
    node.each(function (d) { paintDeviceIcon(d3.select(this), d); });
    const anomalyBadge = node.append('g').attr('class', 'node-collection-anomaly-badge').attr('transform', 'translate(18,18)').style('display', (d) => hasTopologyCollectionAnomaly(d) ? null : 'none');
    anomalyBadge.append('circle').attr('r', 6.5).attr('fill', (d) => String(d.topology_collection_status || '').toLowerCase() === 'failed' ? '#e11d48' : '#d97706').attr('stroke', '#ffffff').attr('stroke-width', 1.5);
    anomalyBadge.append('text').attr('text-anchor', 'middle').attr('dominant-baseline', 'central').attr('y', -0.3).attr('fill', '#ffffff').attr('font-size', '9px').attr('font-weight', '900').attr('pointer-events', 'none').text('!');
    anomalyBadge.append('title').text(topologyCollectionTooltip);
    const nodeLabelGroup = node.append('g').attr('class', 'topology-device-label').attr('transform', 'translate(0,39)').attr('opacity', 1);
    const deviceLabelBounds = new Map<string, TopologyLabelRect>();
    const nodeLabelLeader = nodeLabelGroup.append('line').attr('stroke', '#94a3b8').attr('stroke-width', 1).attr('pointer-events', 'none');
    nodeLabelGroup.append('rect').attr('x', -30).attr('y', -3).attr('width', 60).attr('height', 20).attr('rx', 4).attr('fill', '#ffffff').attr('stroke', '#e2e8f0').attr('stroke-width', 1);
    // Precompute label wrapping ONCE per node
    const labelLinesById = new Map<string, string[]>();
    nodes.forEach((d) => {
      const host = String(d.hostname || '').toUpperCase(); if (!host) return;
      const dists = nodes.filter((o) => o.id !== d.id && Math.abs(o.y - d.y) <= 4).map((o) => Math.abs(o.x - d.x)).filter((v) => v > 0);
      labelLinesById.set(d.id, wrapTopologyLabelLines(host, Math.max(56, Math.min(220, (dists.length ? Math.min(...dists) : 220) - 18))));
    });
    const nodeHostnameText = nodeLabelGroup.append('text').attr('y', 7.5).attr('text-anchor', 'middle').attr('dominant-baseline', 'middle')
      .attr('fill', (d) => d.is_unmanaged ? '#64748b' : '#0f172a').attr('font-family', FONT_SANS).attr('font-size', '12.5px').attr('font-weight', '800')
      .each(function (d) { const lines = labelLinesById.get(d.id); if (lines?.length) d3.select(this).selectAll('tspan').data(lines).enter().append('tspan').attr('x', 0).attr('dy', (_l, idx) => idx === 0 ? `${-((lines.length - 1) * 0.55)}em` : '1.1em').text((l) => l); });
    nodeHostnameText.each(function (d) {
      let bbox = { x: -24, y: -6, width: 48, height: 14 };
      try { const b = this.getBBox(); if (b && (b.width > 0 || b.height > 0)) bbox = b; } catch { /* jsdom */ }
      const bw = Math.max(56, Math.ceil(bbox.width + 16)), bh = Math.max(20, Math.ceil(bbox.height + 8));
      d3.select(this.parentNode as SVGGElement).select('rect').attr('x', -bw / 2).attr('y', bbox.y - 4).attr('width', bw).attr('height', bh);
      if (!String(d.hostname || '').trim()) return;
      const roleY = 31 + Math.max(0, (labelLinesById.get(d.id)?.length ?? 1) - 1) * 14;
      const top = Math.min(bbox.y - 4, showNodeRoleLabels ? roleY - 10 : bbox.y - 4), bot = Math.max(bbox.y + bbox.height + 4, showNodeRoleLabels ? roleY + 7 : bbox.y + bbox.height + 4);
      deviceLabelBounds.set(String(d.id), { x: 0, width: bw, y: (top + bot) / 2, height: bot - top });
    });
    nodeLabelGroup.append('text').attr('y', (d) => 31 + Math.max(0, (labelLinesById.get(d.id)?.length ?? 1) - 1) * 14).attr('text-anchor', 'middle').attr('fill', (d) => getLayerTone(d).color).attr('font-family', FONT_SANS).attr('font-size', '9px').attr('font-weight', '800').attr('letter-spacing', '0.12em').style('display', showNodeRoleLabels ? null : 'none').attr('paint-order', 'stroke').attr('stroke', '#ffffff').attr('stroke-width', 2.5).text((d) => getLayerTone(d).label);
    node.append('title').text((d) => { const addr = String(d.ip_address || '').trim(); return d.is_unmanaged ? `${d.hostname} | LLDP 邻居 | 未通过管理 IP、序列号或主机名匹配到 CMDB 设备${addr ? ` | ${addr}` : ''}` : [d.hostname, getLayerTone(d).label, String(d.platform || '').trim(), addr].filter(Boolean).join(' | '); });
    portLabelGroup.raise();
    // Interactive state helpers (shared by O(1) effect, hover, drag, and Canvas edge layer)
    const getEndpointId = (ep: any) => String(ep?.id || ep || '');
    const evaluateFocusState = (hoverDevId: string | null) => {
      const st = interactiveStateRef.current;
      const selSet = new Set(st.selectedNodeIds.filter((id) => activeDeviceIds.has(id)));
      const selNeighbors = new Set([...selSet].flatMap((id) => [...(neighborMap.get(id) ?? [])]));
      const hasFocus = selSet.size > 0;
      const isSelLink = (item: any) => Boolean(st.selectedLinkKey && (item.link_key === st.selectedLinkKey || item.id === st.selectedLinkKey));
      const isFocused = (item: any) => isSelLink(item) || selSet.has(getEndpointId(item.source)) || selSet.has(getEndpointId(item.target));
      const focusActive = d3Links.some(isFocused);
      const isVisible = (item: any) => {
        const sId = getEndpointId(item.source), tId = getEndpointId(item.target);
        const touchesHover = hoverDevId === sId || hoverDevId === tId;
        if (isFocused(item)) return true;
        if (st.showAllLinks) return focusActive || !hoverDevId || touchesHover;
        return touchesHover || (BACKBONE_ROLES.has(topologyDeviceRole(item.source)) && BACKBONE_ROLES.has(topologyDeviceRole(item.target)));
      };
      const showPortFor = (item: any) => {
        if (st.portLabelMode === 'hidden') return false;
        const isHov = Boolean(st.hoveredLinkId && (item.link_key === st.hoveredLinkId || item.id === st.hoveredLinkId));
        return st.portLabelMode === 'visible' || isFocused(item) || isHov;
      };
      return { selSet, selNeighbors, hasFocus, isFocused, focusActive, isVisible, showPortFor };
    };
    const getPortLabelAnchor = (item: any, ep: 'source' | 'target', offset: number) => {
      const s = item.source, t = item.target;
      const dx = t.x - s.x, dy = t.y - s.y, dist = Math.max(1, Math.hypot(dx, dy));
      const uX = dx / dist, uY = dy / dist, pX = -uY, pY = uX;
      const pt = ep === 'source' ? s : t, dir = ep === 'source' ? 1 : -1;
      if (isRealAggregationLink(item)) {
        const po = getPortDisplayLabel(item, 'source') === getPortDisplayLabel(item, 'target') ? 0 : 13 * dir;
        return { x: (s.x + t.x) / 2 + pX * po, y: (s.y + t.y) / 2 + pY * po, normal: { x: pX, y: pY }, tangent: { x: uX * dir, y: uY * dir } };
      }
      if (Math.abs(uY) < 0.4) return { x: pt.x + uX * 58 * dir + pX * offset, y: pt.y + pY * offset + (offset > 0 ? 10 : -10), normal: { x: pX, y: pY }, tangent: { x: uX * dir, y: uY * dir } };
      if (Math.abs(dx) < 12) {
        const out = pt.x < width / 2 ? -1 : 1;
        return { x: pt.x + out * 62, y: pt.y + dir * (uY > 0 ? 18 : -18) + pY * offset, normal: { x: out, y: 0 }, tangent: { x: 0, y: uY * dir } };
      }
      return { x: pt.x + uX * 68 * dir + pX * offset, y: pt.y + uY * 68 * dir + pY * offset, normal: { x: pX, y: pY }, tangent: { x: uX * dir, y: uY * dir } };
    };
    const readTextBox = (el: SVGTextElement, fallback: string) => {
      try { const b = el.getBBox(); if (b && (b.width > 0 || b.height > 0)) return b; } catch { /* jsdom */ }
      return { x: -estimateTextWidth(fallback) / 2, y: -6, width: Math.max(1, estimateTextWidth(fallback)), height: 12 };
    };
    const updatePortLabelPositions = (hoverDevId: string | null) => {
      const { isVisible, showPortFor } = evaluateFocusState(hoverDevId);
      const st = interactiveStateRef.current;
      const glyphBounds = nodes.map((n) => ({ x: n.x, y: n.y, width: 52, height: 52 }));
      const srcSizes = new Map<string, { width: number; height: number }>();
      const tgtSizes = new Map<string, { width: number; height: number }>();
      const measurePortLabels = (sel: d3.Selection<SVGTextElement, any, SVGGElement, unknown>, out: Map<string, { width: number; height: number }>) => {
        sel.each(function (item: any, i: number) {
          const t = String(this.textContent || '').trim();
          if (!t) return;
          const b = readTextBox(this, t);
          out.set(getLinkIdentity(item, i), { width: b.width, height: b.height });
          d3.select(this.parentNode as SVGGElement).select('rect').attr('x', b.x - 5).attr('y', b.y - 2).attr('width', b.width + 10).attr('height', b.height + 4);
        });
      };
      measurePortLabels(sourcePortLabel, srcSizes);
      measurePortLabels(targetPortLabel, tgtSizes);
      const cands = labelledLinks.flatMap((item: any, i: number) => {
        if (dragStateRef.current.moved || !showPortFor(item) || !isVisible(item)) return [];
        const key = getLinkIdentity(item, i), off = getOffset(item, i);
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
        .attr('transform', (d: any, i: number) => { const p = placements[`${getLinkIdentity(d, i)}:source`] ?? getPortLabelAnchor(d, 'source', getOffset(d, i)); return `translate(${p.x},${p.y})`; })
        .style('display', (d: any, i: number) => placements[`${getLinkIdentity(d, i)}:source`]?.hidden ? 'none' : null);
      targetPortLabelGroup
        .attr('transform', (d: any, i: number) => { const p = placements[`${getLinkIdentity(d, i)}:target`] ?? getPortLabelAnchor(d, 'target', getOffset(d, i)); return `translate(${p.x},${p.y})`; })
        .style('display', (d: any, i: number) => (isRealAggregationLink(d) && getPortDisplayLabel(d, 'source') === getPortDisplayLabel(d, 'target')) || placements[`${getLinkIdentity(d, i)}:target`]?.hidden ? 'none' : null);
    };
    // Hardware-accelerated 2D Canvas edge pass for >150 nodes (eliminates thousands of SVG path DOM nodes)
    redrawCanvasEdges = () => {
      const canvas = edgeCanvasRef.current;
      if (!useCanvasEdges || !canvas) return;
      const dpr = typeof window !== 'undefined' ? Math.min(window.devicePixelRatio || 1, 2) : 1;
      const tw = Math.max(1, Math.round(width * dpr)), th = Math.max(1, Math.round(height * dpr));
      if (canvas.width !== tw || canvas.height !== th) { canvas.width = tw; canvas.height = th; }
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, width, height);
      const t = zoomTransformRef.current || d3.zoomIdentity;
      ctx.translate(t.x, t.y);
      ctx.scale(t.k, t.k);
      // Paint site/control/role backdrop fills BEFORE edges so edges stay visible above backdrops
      for (let i = 0; i < canvasBackdrops.length; i += 1) {
        const b = canvasBackdrops[i];
        drawCanvasRoundedRect(ctx, b.x, b.y, b.width, b.height, b.rx);
        ctx.fillStyle = b.fill;
        ctx.fill();
      }
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      const { isFocused, focusActive, isVisible } = evaluateFocusState(hoverFocusIdRef.current);
      const dragging = Boolean(dragStateRef.current.id);
      const mode = interactiveStateRef.current.linkColorMode;
      for (let i = 0; i < d3Links.length; i += 1) {
        const item = d3Links[i];
        if (!isVisible(item)) continue;
        const focused = isFocused(item);
        const st = getTopologyLinkStyle(item, mode);
        const pts = computeRoutePoints(item.source, item.target, getOffset(item, i), routingMode);
        const dashStr = getTopologyLinkEvidenceDash(item);
        ctx.beginPath();
        ctx.moveTo(pts[0][0], pts[0][1]);
        for (let p = 1; p < pts.length; p += 1) ctx.lineTo(pts[p][0], pts[p][1]);
        ctx.strokeStyle = st.color;
        ctx.lineWidth = st.width * (focused ? 1.45 : 1);
        ctx.globalAlpha = dragging ? 0.38 : (!focusActive || focused ? 0.96 : 0.4);
        ctx.setLineDash(dashStr ? dashStr.split(/[,\s]+/).map(Number).filter(Number.isFinite) : []);
        ctx.stroke();
      }
      ctx.restore();
    };
    // Temporarily inject world-space backdrop fills & vector <path> edges into SVG during export in Canvas mode
    const injectExportEdges = () => {
      if (!useCanvasEdges) return () => {};
      canvasBackdrops.forEach((b) => b.el?.setAttribute('fill', b.fill));
      const { isFocused, focusActive, isVisible } = evaluateFocusState(hoverFocusIdRef.current);
      const mode = interactiveStateRef.current.linkColorMode;
      const injected = linkLayer.append('g').attr('class', 'topology-export-canvas-edges').attr('pointer-events', 'none');
      d3Links.forEach((item: any, i: number) => {
        if (!isVisible(item)) return;
        const focused = isFocused(item);
        const st = getTopologyLinkStyle(item, mode);
        const dash = getTopologyLinkEvidenceDash(item);
        const p = injected.append('path') .attr('class', focused ? 'link-visible topology-link-focused' : 'link-visible') .attr('fill', 'none') .attr('stroke', st.color)
          .attr('stroke-width', st.width * (focused ? 1.45 : 1))
          .attr('stroke-linejoin', 'round')
          .attr('opacity', !focusActive || focused ? 0.96 : 0.4)
          .attr('d', pointsToSvgPath(computeRoutePoints(item.source, item.target, getOffset(item, i), routingMode)));
        if (dash) p.attr('stroke-dasharray', dash);
      });
      return () => { injected.remove(); canvasBackdrops.forEach((b) => b.el?.setAttribute('fill', 'none')); };
    };
    // O(1) DOM class/attribute mutation handler (ZERO SVG teardown!)
    const applyInteractiveStyles = (hoverDevId: string | null = hoverFocusIdRef.current) => {
      const { selSet, selNeighbors, hasFocus, isFocused, focusActive, isVisible, showPortFor } = evaluateFocusState(hoverDevId);
      const mode = interactiveStateRef.current.linkColorMode;
      node.classed('topology-node-selected', (d) => selSet.has(d.id));
      selectionRing .attr('r', (d) => selSet.has(d.id) ? 34 : selNeighbors.has(d.id) ? 32 : 0) .attr('stroke', (d) => selSet.has(d.id) ? '#0369a1' : '#7dd3fc')
        .attr('stroke-width', (d) => selSet.has(d.id) ? 2.5 : 1.5);
      iconFallback .attr('stroke-width', (d) => d.is_unmanaged ? 1.5 : selSet.has(d.id) ? 3 : 2)
        .attr('opacity', (d) => !hasFocus || selSet.has(d.id) || selNeighbors.has(d.id) ? 1 : 0.35);
      if (useCanvasEdges) {
        redrawCanvasEdges();
      } else if (link && linkHitArea) {
        linkHitArea.style('display', (item: any) => isVisible(item) ? null : 'none');
        link .style('display', (item: any) => isVisible(item) ? null : 'none') .classed('topology-link-focused', isFocused)
          .attr('stroke-width', (item: any) => getTopologyLinkStyle(item, mode).width * (isFocused(item) ? 1.45 : 1))
          .attr('opacity', (item: any) => !focusActive || isFocused(item) ? 0.96 : 0.4);
        crossingGuide.style('display', hoverDevId || focusActive ? 'none' : null);
      }
      let anyPortVisible = false;
      portLabelGroup.style('display', function (item: any) {
        const show = isVisible(item) && showPortFor(item);
        if (show) {
          anyPortVisible = true;
          return null;
        }
        d3.select(this).selectAll('g').attr('transform', null).attr('style', null);
        return 'none';
      });
      if (anyPortVisible && !dragStateRef.current.moved) updatePortLabelPositions(hoverDevId);
      syncMinimap();
    };
    const renderGeometry = () => {
      const glyphBounds = nodes.map((n) => ({ x: n.x, y: n.y, width: 52, height: 52 }));
      const nameCands = nodes.flatMap((n) => {
        const b = deviceLabelBounds.get(n.id);
        return b ? [{ ...b, id: n.id, x: n.x, y: n.y + Math.max(39 + b.y, 30 + b.height / 2) }] : [];
      });
      const placements = resolveTopologyDeviceLabelPlacements(nameCands, glyphBounds);
      nodeLabelGroup.attr('transform', (n) => {
        const p = placements[n.id], b = deviceLabelBounds.get(n.id);
        return `translate(0,${p && b ? p.y - n.y - b.y : 39})`;
      });
      nodeLabelLeader.each(function (n) {
        const p = placements[n.id], b = deviceLabelBounds.get(n.id);
        const top = p && b ? p.y - b.height / 2 : n.y;
        d3.select(this).style('display', top - n.y > 56 ? null : 'none') .attr('y1', b && p ? n.y + 27 - p.y + b.y : 0).attr('y2', b ? b.y - b.height / 2 : 0);
      });
      deviceLabelBoundsRef.current = nameCands.map((c) => ({ ...c, ...placements[c.id] }));
      if (useCanvasEdges) {
        redrawCanvasEdges();
      } else if (link && linkHitArea) {
        const routeD = (d: any, i: number) => pointsToSvgPath(computeRoutePoints(d.source, d.target, getOffset(d, i), routingMode));
        link.attr('d', routeD);
        linkHitArea.attr('d', routeD);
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
      }
      node.attr('transform', (d) => `translate(${d.x},${d.y})`);
      applyInteractiveStyles(hoverFocusIdRef.current);
    };
    syncMinimap = (transform = zoomTransformRef.current || createDefaultTransform(width, height)) => {
      if (!minimapOpenRef.current) return;
      setMinimapSnapshot(buildMinimapSnapshot(nodes, d3Links, transform, width, height, interactiveStateRef.current.selectedNodeId, interactiveStateRef.current.linkColorMode));
    };
    // Canvas edge hit-testing when >150 nodes
    const hitTestCanvasLink = (event: MouseEvent | PointerEvent): Link | null => {
      if (!useCanvasEdges || (event.target as Element | null)?.closest?.('.topology-node')) return null;
      const rect = svgRef.current?.getBoundingClientRect();
      if (!rect) return null;
      const t = zoomTransformRef.current || d3.zoomIdentity;
      const wx = (event.clientX - rect.left - t.x) / t.k;
      const wy = (event.clientY - rect.top - t.y) / t.k;
      const threshold = 10 / Math.max(t.k, 0.35);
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
    const svgEl = svgRef.current;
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
    const onCanvasClick = (e: MouseEvent) => { const hit = hitTestCanvasLink(e); if (hit) onLinkClickRef.current?.(hit); };
    const svgListeners: Array<[EventTarget, string, EventListener, boolean]> = [
      [svgEl, 'pointerdown', onDown as EventListener, true], [svgEl, 'pointermove', onMove as EventListener, true], [svgEl, 'pointerup', onUp as EventListener, true], [svgEl, 'pointercancel', onUp as EventListener, true],
      [svgEl, 'mousedown', onDown as EventListener, true], [svgEl, 'mousemove', onMove as EventListener, true], [svgEl, 'mouseup', onUp as EventListener, true],
      ...(useCanvasEdges ? [[svgEl, 'pointermove', onCanvasPointerMove as EventListener, false], [svgEl, 'click', onCanvasClick as EventListener, false]] as Array<[EventTarget, string, EventListener, boolean]> : []),
      [window, 'mousemove', onMove as EventListener, true], [window, 'mouseup', onUp as EventListener, true],
    ];
    svgListeners.forEach(([target, ev, fn, cap]) => target.addEventListener(ev, fn, cap));
    (svgEl as SVGSVGElement & { __injectTopologyExportEdges?: () => () => void }).__injectTopologyExportEdges = injectExportEdges;
    sceneRef.current = { nodes, d3Links, activeDeviceIds, neighborMap, useCanvasEdges, gridBg, node, selectionRing, iconFallback, linkLayer, link, linkHitArea, crossingGuide, portLabelGroup, applyInteractiveStyles, redrawCanvasEdges, injectExportEdges, syncMinimap };
    renderGeometry();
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
    const initialTransform = refitOnRenderRef.current || savedClipsSiteFrame ? fitTransform : zoomTransformRef.current || fitTransform;
    refitOnRenderRef.current = false; suppressPersistRef.current = true;
    svg.call(zoom.transform as any, initialTransform);
    function dragstarted(event: any) {
      clearHoverHideTimer(); setHoveredDeviceId(null);
      const selSet = new Set(interactiveStateRef.current.selectedNodeIds.filter((id) => activeDeviceIds.has(id)));
      const dragIds = selSet.has(event.subject.id) && selSet.size > 1 ? Array.from(selSet) : [event.subject.id];
      dragStateRef.current = { id: event.subject.id, moved: false };
      dragBeforePositionsRef.current = clonePositions(persistedPositionsRef.current);
      dragGroupRef.current = { primaryId: event.subject.id, ids: dragIds, initialPositions: Object.fromEntries(nodes.filter((n) => dragIds.includes(n.id)).map((n) => [n.id, { x: n.x, y: n.y }])) };
      event.sourceEvent?.stopPropagation?.(); event.sourceEvent?.preventDefault?.();
      event.subject.fx = event.subject.x; event.subject.fy = event.subject.y;
      node.classed('topology-node-dragging', (item) => item.id === event.subject.id);
      linkLayer.style('opacity', 0.38); portLabelGroup.style('opacity', 0.12); svg.style('cursor', 'grabbing');
    }
    function dragged(event: any) {
      const grp = dragGroupRef.current, start = grp?.initialPositions[grp.primaryId] || { x: event.subject.x, y: event.subject.y };
      const dx = event.x - start.x, dy = event.y - start.y;
      if (!dragStateRef.current.moved && Math.hypot(dx, dy) <= 3) return;
      dragStateRef.current.moved = true;
      const ids = grp?.ids || [event.subject.id], snap = (v: number) => (gridSnapRef.current ? snapCoord(v) : v);
      nodes.forEach((item: any) => {
        if (!ids.includes(item.id)) return;
        const init = grp?.initialPositions[item.id] || { x: item.x, y: item.y };
        item.x = snap(init.x + dx); item.y = snap(init.y + dy); item.fx = item.x; item.fy = item.y;
        persistedPositionsRef.current[item.id] = { x: item.x, y: item.y };
      });
      if (dragFrame === null) dragFrame = window.requestAnimationFrame(() => { dragFrame = null; renderGeometry(); });
    }
    function dragended(event: any) {
      if (dragStateRef.current.moved) dragged(event);
      if (dragFrame !== null) { window.cancelAnimationFrame(dragFrame); dragFrame = null; }
      event.subject.fx = null; event.subject.fy = null;
      dragGroupRef.current?.ids.forEach((id) => { const item = nodes.find((n) => n.id === id) as any; if (item) { item.fx = null; item.fy = null; persistedPositionsRef.current[id] = { x: item.x, y: item.y }; } });
      if (dragStateRef.current.moved) {
        const ids = dragGroupRef.current?.ids || [event.subject.id];
        const nextManual = { ...manualPositionsRef.current, ...Object.fromEntries(ids.map((id) => [id, persistedPositionsRef.current[id]])) };
        if (dragBeforePositionsRef.current) recordLayoutHistory(dragBeforePositionsRef.current, persistedPositionsRef.current, { nextManualPositions: nextManual });
        manualPositionsRef.current = nextManual; syncGraphNodeLayoutOverrides(ids, persistedPositionsRef.current); persistCurrentLayout(); setLayoutVersion((v) => v + 1);
      }
      dragStateRef.current = { id: null, moved: false }; dragBeforePositionsRef.current = null; dragGroupRef.current = null;
      node.classed('topology-node-dragging', false); linkLayer.style('opacity', null); portLabelGroup.style('opacity', null); svg.style('cursor', 'grab');
      if (useCanvasEdges) redrawCanvasEdges();
    }
    return () => {
      if (dragFrame !== null) window.cancelAnimationFrame(dragFrame);
      delete (svgEl as SVGSVGElement & { __injectTopologyExportEdges?: () => () => void }).__injectTopologyExportEdges;
      svgListeners.forEach(([target, ev, fn, cap]) => target.removeEventListener(ev, fn, cap));
    };
  }, [devices, links, layoutMode, devicesPerRow, routingMode, linkColorMode, useCanvasEdges, viewport.height, viewport.width, layoutVersion]);
  /* eslint-enable react-hooks/exhaustive-deps */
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
  }, [selectedNodeId, selectedNodeIdsKey, selectedLinkKey, hoveredLinkId, portLabelMode, showAllLinks, linkColorMode]);
  useEffect(() => { if (minimapOpen) sceneRef.current?.syncMinimap(); }, [minimapOpen]);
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
          {selectedNodeIds.length > 0 && (
            <div className="inline-flex items-center gap-1.5 rounded-xl border border-sky-200 bg-sky-50/70 px-2 py-1 text-[10px] font-semibold text-sky-700">
              <span>已选 {selectedNodeIds.length}</span>
              <button type="button" aria-label="清除选择" onClick={() => { setSelectedNodeIds([]); setHoveredDeviceId(null); onClearSelection?.(); }} className="rounded px-1 text-sky-700 hover:bg-sky-100 cursor-pointer">清除</button>
            </div>
          )}
          <div className="ml-auto flex items-center gap-1.5">
            <div role="group" aria-label="缩放" className="inline-flex h-8 items-stretch overflow-hidden rounded-xl border border-slate-200 text-slate-600">
              <button type="button" onClick={() => zoomAroundViewportCenter((zoomTransformRef.current?.k ?? 1) / 1.14)} className="w-8 text-sm font-bold hover:bg-slate-50" aria-label="缩小">−</button>
              <button type="button" onClick={() => zoomAroundViewportCenter(1)} className="min-w-[48px] border-x border-slate-200 px-1.5 text-[11px] font-bold tabular-nums hover:bg-slate-50" aria-label={`当前缩放 ${zoomPercent}%，恢复到 100%`} title="恢复到 100%">{zoomPercent}%</button>
              <button type="button" onClick={() => zoomAroundViewportCenter((zoomTransformRef.current?.k ?? 1) * 1.14)} className="w-8 text-sm font-bold hover:bg-slate-50" aria-label="放大">+</button>
            </div>
            <button type="button" onClick={fitViewport} className={TB_BTN} aria-label="适应全图">适应全图</button>
            <button type="button" onClick={toggleFullscreen} className={TB_BTN} aria-label="切换全屏">{isFullscreen ? '窗口' : '全屏'}</button>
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
      <div ref={graphViewportRef} className="relative min-h-0 flex-1 overflow-hidden">
        {!devices.length && <div className="absolute inset-0 flex items-center justify-center text-sm text-slate-500">暂无拓扑数据</div>}
        {useCanvasEdges && <canvas ref={edgeCanvasRef} data-edge-renderer="canvas" className="topology-edge-canvas pointer-events-none absolute inset-0 h-full w-full" />}
        {devices.length > 0 && viewport.width > 0 && viewport.height > 0 && (
          <div className="absolute bottom-3 right-3 z-10">
            {!minimapOpen || !minimapSnapshot ? (
              <button type="button" onClick={() => setMinimapOpen(true)} aria-label="打开拓扑导航器" className="rounded-xl border border-slate-200 bg-white/95 px-3 py-1.5 text-[10px] font-bold tracking-[0.12em] text-slate-700 shadow-md backdrop-blur-sm transition hover:border-sky-300 hover:bg-white hover:text-sky-700 cursor-pointer">导航器</button>
            ) : (
              <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white/95 p-2.5 shadow-lg backdrop-blur-sm">
                <div className="mb-1.5 flex items-center justify-between gap-3"><span className="text-[10px] font-bold tracking-[0.14em] text-slate-600">导航器</span><button type="button" onClick={() => setMinimapOpen(false)} aria-label="隐藏拓扑导航器" className="text-[10px] font-semibold text-slate-600 transition hover:text-slate-900 cursor-pointer">隐藏</button></div>
                <svg width={minimapSnapshot.panel.width} height={minimapSnapshot.panel.height} viewBox={`0 0 ${minimapSnapshot.panel.width} ${minimapSnapshot.panel.height}`} className="cursor-pointer rounded-xl border border-slate-100 bg-slate-50" onClick={handleMinimapClick}>
                  <rect x="0" y="0" width={minimapSnapshot.panel.width} height={minimapSnapshot.panel.height} rx="12" fill="transparent" />
                  {minimapSnapshot.links.map((l) => <line key={l.id} x1={l.sourceX} y1={l.sourceY} x2={l.targetX} y2={l.targetY} stroke={l.color} strokeOpacity="0.8" strokeWidth={l.width} />)}
                  {minimapSnapshot.nodes.map((n) => <circle key={n.id} cx={n.x} cy={n.y} r={n.selected ? 4.6 : 3.3} fill={n.fill} stroke={n.selected ? '#0f172a' : '#ffffff'} strokeWidth={n.selected ? 1.5 : 1} />)}
                  <rect x={minimapSnapshot.viewport.x} y={minimapSnapshot.viewport.y} width={Math.min(minimapSnapshot.viewport.width, minimapSnapshot.panel.width)} height={Math.min(minimapSnapshot.viewport.height, minimapSnapshot.panel.height)} rx="6" fill="rgba(14,165,233,0.12)" stroke="rgba(2,132,199,0.9)" strokeWidth="1.5" />
                </svg>
              </div>
            )}
          </div>
        )}
        {hoveredDevice && (
          <aside aria-label={graphZh ? '设备详情' : 'Device details'} className="pointer-events-auto absolute right-3 top-3 z-30 max-h-[calc(100%-64px)] w-[280px] overflow-y-auto rounded-2xl border border-slate-200 bg-white/97 p-3.5 shadow-[0_14px_34px_rgba(15,23,42,0.14)] backdrop-blur-sm">
            <div className="border-b border-slate-100 pb-2.5">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="truncate text-sm font-extrabold text-slate-900" title={hoveredDevice.hostname}>{hoveredDevice.hostname}</div>
                  <div className="mt-0.5 flex items-center gap-1.5 text-[10px] font-bold tracking-[0.06em] text-sky-700"><span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: getLayerTone(hoveredDevice).color }} />{getLayerTone(hoveredDevice).label}</div>
                </div>
                <button type="button" aria-label="关闭设备浮层" onClick={() => { setHoveredDeviceId(null); onClearSelection?.(); }} className="shrink-0 rounded-md px-1.5 py-0.5 text-base leading-none text-slate-400 hover:bg-slate-100 hover:text-slate-700 cursor-pointer">×</button>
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
        {linkColorMode === 'load' && linkLoadTooltip && (
          <div role="tooltip" className="pointer-events-none absolute z-30 flex max-w-[calc(100%-16px)] items-center gap-2 rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white shadow-lg" style={{ left: linkLoadTooltip.x, top: linkLoadTooltip.y }}>
            <span className="size-2 shrink-0 rounded-full" style={{ backgroundColor: getTopologyLinkLoadTier(linkLoadTooltip.load).color }} />
            <span>{linkLoadTooltip.load === null ? (graphZh ? '负载无数据' : 'No load data') : `${graphZh ? '链路负载' : 'Link load'} ${formatTopologyLinkUtilization(linkLoadTooltip.load)}`}{linkLoadTooltip.detail && <span className="block text-[10px] font-normal text-slate-300">{linkLoadTooltip.detail}</span>}</span>
          </div>
        )}
        <svg ref={svgRef} className="topology-graph-svg relative z-[1] h-full w-full" data-link-color-mode={linkColorMode} data-edge-mode={useCanvasEdges ? 'canvas' : 'svg'} />
      </div>
      {iconLibraryTarget && iconCatalog?.can_manage && (
        <TopologyIconLibrary catalog={iconCatalog} device={iconLibraryTarget === 'catalog' ? undefined : { id: iconLibraryTarget.id, hostname: iconLibraryTarget.hostname, deviceType: getTopologyDeviceIconType(iconLibraryTarget) }} language={language} builtinIconUrl={getBuiltInTopologyIconUrl} onChanged={reloadIcons} onClose={() => setIconLibraryTarget(null)} />
      )}
    </div>
  );
};

export default TopologyGraph;

