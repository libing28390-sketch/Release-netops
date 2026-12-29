import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUpRight, ChevronDown, GitFork, LogIn, Network, RadioTower, Wifi, X } from 'lucide-react';
import type { Device } from '../types';
import { pickLang } from '../i18n.tsx';
import { getBuiltInTopologyIconUrl, getTopologyDeviceIconType } from '../domain/topologyDeviceIcons';
import { topologyRoleLabel, topologyRoleVisualTier } from '../domain/topologyRoles';
import { useTopologyIcons } from '../hooks/useTopologyIcons';
import type { TopologyDecoratedLink } from '../hooks/useTopology';
import { topologyDeviceRole } from '../utils/topologyRoleLayout';
import { formatTopologyLinkUtilization, getTopologyLinkLoadTier, getTopologyLinkUtilization, TOPOLOGY_LINK_LOAD_TIERS } from '../utils/topologyLinkLoad';
import { useIsMobile } from '../hooks/useIsMobile';
import { MobileBottomSheet } from './ui/MobileBottomSheet';
import './TopologyUplinkGroups.css';

type TopologyUplinkLink = Pick<TopologyDecoratedLink, 'source_device_id' | 'target_device_id'>
  & Partial<Pick<TopologyDecoratedLink,
    | 'id' | 'link_key' | 'source_port' | 'source_port_normalized' | 'target_port' | 'target_port_normalized'
    | 'relation_type' | 'semantic_relation' | 'inferred' | 'is_inferred' | 'is_unmanaged' | 'link_kind' | 'operational_state'
  >> & { source_interface_snapshot?: unknown; target_interface_snapshot?: unknown };

type TopologyUplinkParent = { device: Device; links: TopologyUplinkLink[] };
export type TopologyUplinkGroup = { id: string; parents: Device[]; devices: Device[] };
type TopologyUplinkGrouping = { distGroups: TopologyUplinkGroup[]; accessGroups: TopologyUplinkGroup[]; wirelessGroups: TopologyUplinkGroup[]; upstreams: Map<string, TopologyUplinkParent[]>; physicalLinkCount: number; inferredLinkCount: number };
type TopologyUplinkPath = { devices: Device[]; links: TopologyUplinkLink[] };
type DiagramPoint = { x: number; y: number };
type DiagramEdge = { id: string; from: DiagramPoint; to: DiagramPoint; links: TopologyUplinkLink[]; focused: boolean };
type AccessPointColumn = { id: string; accessGroupId: string | null; devices: Device[] };

const PATH_COLORS = ['#215bd6', '#8b3bd1', '#00847e', '#b45309', '#be185d', '#526819'];
const uplinkPathColor = (i: number) => PATH_COLORS[i] ?? `hsl(${Math.round(i * 137.508) % 360} 72% 36%)`;
const uplinkPathLabel = (i: number) => (i < 26 ? String.fromCharCode(65 + i) : String(i + 1));

const isTruthy = (v: unknown) => v === true || v === 1 || ['1', 'true', 'yes'].includes(String(v || '').trim().toLowerCase());
const roleOf = (d: Device) => topologyDeviceRole(d);
const isWirelessEndpoint = (d: Device) => ['wireless_ap', 'wireless_controller'].includes(roleOf(d));
const isAccessDevice = (d: Device) => ['access', 'switch'].includes(roleOf(d));

const compareText = (a: string, b: string): number => {
  const ap = String(a).normalize('NFC').toLowerCase().match(/\d+|\D+/gu) || [];
  const bp = String(b).normalize('NFC').toLowerCase().match(/\d+|\D+/gu) || [];
  for (let i = 0; i < Math.min(ap.length, bp.length); i += 1) {
    if (/^\d+$/u.test(ap[i]) && /^\d+$/u.test(bp[i])) {
      const diff = Number(ap[i]) - Number(bp[i]);
      if (diff) return diff;
      if (ap[i].length !== bp[i].length) return ap[i].length - bp[i].length;
    } else if (ap[i] !== bp[i]) {
      return ap[i] < bp[i] ? -1 : 1;
    }
  }
  return ap.length - bp.length;
};

const compareDevices = (a: Device, b: Device) => compareText(String(a.hostname || a.id), String(b.hostname || b.id)) || compareText(a.id, b.id);

const isPhysicalLinkShape = (link: TopologyUplinkLink) => {
  const rel = String(link.relation_type || link.semantic_relation || '').trim().toUpperCase();
  const kind = String(link.link_kind || '').trim().toLowerCase();
  return !isTruthy(link.is_unmanaged) && (!rel || rel === 'PHYSICAL') && (!kind || kind === 'physical' || kind === 'aggregation');
};
const isPhysicalLink = (link: TopologyUplinkLink) => isPhysicalLinkShape(link) && !isTruthy(link.inferred) && !isTruthy(link.is_inferred);

const sortParents = (parents: Device[]) => [...parents].sort((a, b) =>
  (topologyRoleVisualTier(roleOf(a)) ?? Number.MAX_SAFE_INTEGER) - (topologyRoleVisualTier(roleOf(b)) ?? Number.MAX_SAFE_INTEGER) || compareDevices(a, b),
);

const groupDevicesByParents = (devices: Device[], upstreams: Map<string, TopologyUplinkParent[]>, prefix: string): TopologyUplinkGroup[] => {
  const groups = new Map<string, TopologyUplinkGroup>();
  devices.forEach((device) => {
    const parents = upstreams.get(device.id)?.map((i) => i.device) || [];
    const ids = parents.map((p) => p.id).sort(compareText);
    const id = `${prefix}:${ids.length ? ids.join('|') : 'unconfirmed'}`;
    const g = groups.get(id) || { id, parents: sortParents(parents), devices: [] };
    g.devices.push(device);
    groups.set(id, g);
  });
  return Array.from(groups.values()) .map((g) => ({ ...g, devices: g.devices.sort(compareDevices) }))
    .sort((a, b) => {
      if ((a.parents.length === 0) !== (b.parents.length === 0)) return a.parents.length === 0 ? 1 : -1;
      if (!a.parents.length) return a.id.localeCompare(b.id);
      return compareDevices(a.parents[0], b.parents[0]) || a.parents.map((p) => p.id).join('|').localeCompare(b.parents.map((p) => p.id).join('|')) || a.id.localeCompare(b.id);
    });
};

export const buildTopologyUplinkGrouping = (devices: Device[], links: TopologyUplinkLink[]): TopologyUplinkGrouping => {
  const byId = new Map(devices.map((d) => [d.id, d]));
  const physicalLinks = links.filter(isPhysicalLink);
  const inferredLinkCount = links.filter((l) => isPhysicalLinkShape(l) && (isTruthy(l.inferred) || isTruthy(l.is_inferred))).length;
  const adj = new Map<string, Map<string, TopologyUplinkLink[]>>();
  physicalLinks.forEach((link) => {
    if (!byId.has(link.source_device_id) || !byId.has(link.target_device_id) || link.source_device_id === link.target_device_id) return;
    const add = (a: string, b: string) => { const m = adj.get(a) || new Map(); m.set(b, [...(m.get(b) || []), link]); adj.set(a, m); };
    add(link.source_device_id, link.target_device_id);
    add(link.target_device_id, link.source_device_id);
  });
  const upstreams = new Map<string, TopologyUplinkParent[]>();
  devices.forEach((device) => {
    const role = roleOf(device);
    const dTier = topologyRoleVisualTier(role);
    const cands = Array.from(adj.get(device.id)?.entries() || []) .map(([pid, pLinks]) => ({ device: byId.get(pid)!, links: pLinks }))
      .filter((p) => !isWirelessEndpoint(p.device) && (role === 'wireless_ap' || role === 'wireless_controller' || (dTier !== null && (topologyRoleVisualTier(roleOf(p.device)) ?? Number.MAX_SAFE_INTEGER) < dTier)))
      .sort((a, b) => compareDevices(a.device, b.device));
    if (cands.length) upstreams.set(device.id, cands);
  });
  return {
    distGroups: groupDevicesByParents(devices.filter((d) => roleOf(d) === 'distribution'), upstreams, 'distribution'),
    accessGroups: groupDevicesByParents(devices.filter(isAccessDevice), upstreams, 'access'),
    wirelessGroups: groupDevicesByParents(devices.filter((d) => roleOf(d) === 'wireless_ap'), upstreams, 'wireless'),
    upstreams, physicalLinkCount: physicalLinks.length, inferredLinkCount,
  };
};

const getPortLabel = (v?: string) => { const s = String(v || '').trim(); return /^port-\d+$/i.test(s) ? '' : s; };
const getLinkPorts = (l: TopologyUplinkLink, childId: string) => {
  const sp = getPortLabel(l.source_port || l.source_port_normalized);
  const tp = getPortLabel(l.target_port || l.target_port_normalized);
  return l.source_device_id === childId ? { child: sp, parent: tp } : { child: tp, parent: sp };
};

const traceUplinkPaths = (selected: Device | null, upstreams: Map<string, TopologyUplinkParent[]>): TopologyUplinkPath[] => {
  if (!selected) return [];
  const paths: TopologyUplinkPath[] = [];
  const visit = (cur: Device, devs: Device[], lnks: TopologyUplinkLink[], seen: Set<string>) => {
    const parents = (upstreams.get(cur.id) || []).filter((p) => !seen.has(p.device.id));
    if (!parents.length) {
      if (lnks.length) paths.push({ devices: [...devs].reverse(), links: [...lnks].reverse() });
      return;
    }
    parents.forEach((p) => p.links.forEach((l) => visit(p.device, [...devs, p.device], [...lnks, l], new Set([...seen, p.device.id]))));
  };
  visit(selected, [selected], [], new Set([selected.id]));
  return paths.sort((a, b) => compareText(a.devices.map((d) => d.hostname).join(' > '), b.devices.map((d) => d.hostname).join(' > ')));
};

const getLinkKey = (l: TopologyUplinkLink) => l.link_key || l.id || [l.source_device_id, l.source_port_normalized || l.source_port || '', l.target_device_id, l.target_port_normalized || l.target_port || ''].join('::');
const getCurvePath = (from: DiagramPoint, to: DiagramPoint) => {
  const dy = to.y - from.y;
  if (Math.abs(dy) < 4) {
    const b = Math.max(22, Math.abs(to.x - from.x) * 0.09);
    return `M ${from.x} ${from.y} C ${from.x} ${from.y - b} ${to.x} ${to.y - b} ${to.x} ${to.y}`;
  }
  const by = from.y + dy * 0.48;
  return `M ${from.x} ${from.y} C ${from.x} ${by} ${to.x} ${by} ${to.x} ${to.y}`;
};

const formatUptime = (v?: string) => {
  const raw = String(v || '').trim();
  if (!raw) return '-';
  return raw.replace(/(\d{1,2}:\d{1,2}:\d{1,2})\.\d+$/, '$1');
};
const formatMetricPct = (v?: number) => (typeof v === 'number' && Number.isFinite(v) ? `${v.toFixed(1)}%` : '-');

interface TopologyUplinkGroupsProps {
  devices: Device[]; links: TopologyUplinkLink[]; deviceOrder?: readonly string[];
  language: string; deviceScopeFiltered?: boolean; selectedNodeId?: string | null; onNodeClick: (device: Device) => void;
  onCloseDetail?: () => void; onOpenWorkspace?: (device: Device) => void;
  onDeviceContextMenu?: (device: Device, position: { x: number; y: number }) => void;
}

const TopologyUplinkGroups: React.FC<TopologyUplinkGroupsProps> = ({devices, links, deviceOrder, language, deviceScopeFiltered = false, selectedNodeId, onNodeClick, onCloseDetail, onOpenWorkspace, onDeviceContextMenu,}) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const L = <T,>(zhVal: T, enVal: T) => pickLang(language, zhVal, enVal);
  const topologyIcons = useTopologyIcons(devices);
  const deviceRank = useMemo(() => new Map(deviceOrder?.map((id, i) => [id, i])), [deviceOrder]);
  const rankOf = (id: string) => deviceRank.get(id) ?? Number.MAX_SAFE_INTEGER;
  const grouping = useMemo(() => {
    const res = buildTopologyUplinkGrouping(devices, links);
    if (!deviceRank.size) return res;
    const sortGroups = (groups: TopologyUplinkGroup[]) => groups
      .map((g) => ({ ...g, devices: [...g.devices].sort((a, b) => rankOf(a.id) - rankOf(b.id)) }))
      .sort((a, b) => rankOf(a.devices[0].id) - rankOf(b.devices[0].id));
    return { ...res, distGroups: sortGroups(res.distGroups), accessGroups: sortGroups(res.accessGroups) };
  }, [deviceRank, devices, links]);
  const physicalLinks = useMemo(() => links.filter(isPhysicalLink), [links]);
  const [expandedGroups, setExpandedGroups] = useState<Set<string>>(() => new Set());
  const [expandedWireless, setExpandedWireless] = useState<Set<string>>(() => new Set());
  const [showLinkLoad, setShowLinkLoad] = useState(false);
  const [linkTooltip, setLinkTooltip] = useState<{ edgeId: string; x: number; y: number } | null>(null);
  const canvasRef = useRef<HTMLElement | null>(null);
  const clearLinkTooltip = useCallback(() => setLinkTooltip(null), []);
  const edgeDevices = useMemo(() => devices.filter((d) => topologyRoleVisualTier(roleOf(d)) === 0).sort(compareDevices), [devices]);
  const coreDevices = useMemo(() => devices.filter((d) => roleOf(d) === 'core').sort(compareDevices), [devices]);
  const distDevices = useMemo(() => devices.filter((d) => roleOf(d) === 'distribution').sort(compareDevices), [devices]);
  const apDevices = useMemo(() => devices.filter((d) => roleOf(d) === 'wireless_ap').sort(compareDevices), [devices]);
  const controllers = useMemo(() => devices.filter((d) => roleOf(d) === 'wireless_controller').sort(compareDevices), [devices]);
  const useDistGroups = useMemo(
    () => distDevices.length > 6 && distDevices.some((d) => (grouping.upstreams.get(d.id)?.length ?? 0) > 0),
    [distDevices, grouping.upstreams],
  );
  const edgeBandTitle = useMemo(() => {
    const labels: string[] = [];
    const seen = new Set<string>();
    edgeDevices.forEach((d) => {
      const label = topologyRoleLabel(roleOf(d), language);
      if (label && !seen.has(label)) {
        seen.add(label);
        labels.push(label);
      }
    });
    return labels.length ? labels.join(' / ') : L('边缘设备', 'Edge');
  }, [edgeDevices, language]);
  const deviceById = useMemo(() => new Map(devices.map((d) => [d.id, d])), [devices]);
  const distGroupByDevice = useMemo(() => {
    const m = new Map<string, TopologyUplinkGroup>();
    grouping.distGroups.forEach((g) => g.devices.forEach((d) => m.set(d.id, g)));
    return m;
  }, [grouping.distGroups]);
  const accessGroupByDevice = useMemo(() => {
    const m = new Map<string, TopologyUplinkGroup>();
    grouping.accessGroups.forEach((g) => g.devices.forEach((d) => m.set(d.id, g)));
    return m;
  }, [grouping.accessGroups]);
  const { accessPointColumns, apParentIds } = useMemo(() => {
    const byAccessGroup = new Map<string, Device[]>();
    const parentIds = new Map<string, string[]>();
    apDevices.forEach((ap) => {
      const parents = (grouping.upstreams.get(ap.id) || []).map((i) => i.device).filter(isAccessDevice).sort(compareDevices);
      parentIds.set(ap.id, parents.map((p) => p.id));
      const gid = parents.map((p) => accessGroupByDevice.get(p.id)?.id).find(Boolean) || 'wireless:unconfirmed';
      byAccessGroup.set(gid, [...(byAccessGroup.get(gid) || []), ap]);
    });
    const cols: AccessPointColumn[] = grouping.accessGroups
      .map((g) => ({ id: `wireless:${g.id}`, accessGroupId: g.id, devices: (byAccessGroup.get(g.id) || []).sort(compareDevices) }))
      .filter((c) => c.devices.length > 0);
    const unassigned = (byAccessGroup.get('wireless:unconfirmed') || []).sort(compareDevices);
    if (unassigned.length) cols.push({ id: 'wireless:unconfirmed', accessGroupId: null, devices: unassigned });
    return { accessPointColumns: cols, apParentIds: parentIds };
  }, [accessGroupByDevice, apDevices, grouping.accessGroups, grouping.upstreams]);
  const validWirelessKey = accessPointColumns.map((c) => c.id).join('\u0000');
  const selectedDevice = selectedNodeId ? devices.find((d) => d.id === selectedNodeId) || null : null;
  const selectedPaths = useMemo(() => traceUplinkPaths(selectedDevice, grouping.upstreams), [selectedDevice, grouping.upstreams]);
  const tracedLinks = useMemo(() => new Set(selectedPaths.flatMap((p) => p.links)), [selectedPaths]);
  const pathIndexesByLink = useMemo(() => {
    const m = new Map<TopologyUplinkLink, number[]>();
    selectedPaths.forEach((p, i) => p.links.forEach((l) => m.set(l, [...(m.get(l) || []), i])));
    return m;
  }, [selectedPaths]);
  const tracedDevices = useMemo(() => new Set(selectedPaths.flatMap((p) => p.devices.map((d) => d.id))), [selectedPaths]);
  const selectedParentIds = useMemo(() => new Set((selectedDevice ? grouping.upstreams.get(selectedDevice.id) || [] : []).map((i) => i.device.id)), [grouping.upstreams, selectedDevice]);
  const otherDevices = useMemo(() => {
    const known = new Set([
      ...grouping.accessGroups.flatMap((g) => g.devices.map((d) => d.id)),
      ...grouping.wirelessGroups.flatMap((g) => g.devices.map((d) => d.id)),
      ...edgeDevices.map((d) => d.id), ...coreDevices.map((d) => d.id), ...distDevices.map((d) => d.id), ...controllers.map((d) => d.id),
    ]);
    return devices.filter((d) => !known.has(d.id)).sort((a, b) => topologyRoleLabel(roleOf(a), language).localeCompare(topologyRoleLabel(roleOf(b), language)) || compareDevices(a, b));
  }, [controllers, coreDevices, devices, distDevices, edgeDevices, grouping.accessGroups, grouping.wirelessGroups, language]);
  const selectedDistDevice = selectedDevice && roleOf(selectedDevice) === 'distribution'
    ? selectedDevice
    : selectedPaths.flatMap((p) => p.devices).find((d) => roleOf(d) === 'distribution') || null;
  const selectedDistGroup = useDistGroups && selectedDistDevice ? distGroupByDevice.get(selectedDistDevice.id) || null : null;
  const selectedDistExpandableId = selectedDistGroup && selectedDistGroup.devices.length > 1 ? selectedDistGroup.id : null;
  const selectedAccessDevice = selectedDevice && isAccessDevice(selectedDevice)
    ? selectedDevice
    : selectedDevice && roleOf(selectedDevice) === 'wireless_ap'
      ? deviceById.get(apParentIds.get(selectedDevice.id)?.[0] || '') || null
      : selectedPaths.flatMap((p) => p.devices).find(isAccessDevice) || null;
  const selectedAccessGroup = selectedAccessDevice ? accessGroupByDevice.get(selectedAccessDevice.id) || null : null;
  const selectedExpandableId = selectedAccessGroup && selectedAccessGroup.devices.length > 1 ? selectedAccessGroup.id : null;
  useEffect(() => {
    const toExpand = [selectedDistExpandableId, selectedExpandableId].filter(Boolean) as string[];
    if (!toExpand.length) return;
    setExpandedGroups((cur) => {
      if (toExpand.every((id) => cur.has(id))) return cur;
      return new Set([...cur, ...toExpand]);
    });
  }, [selectedDistExpandableId, selectedExpandableId]);
  useEffect(() => {
    const valid = new Set([...grouping.distGroups, ...grouping.accessGroups, ...grouping.wirelessGroups].map((g) => g.id));
    setExpandedGroups((cur) => new Set(Array.from(cur).filter((id) => valid.has(id))));
  }, [grouping.distGroups, grouping.accessGroups, grouping.wirelessGroups]);
  useEffect(() => {
    const valid = new Set(validWirelessKey ? validWirelessKey.split('\u0000') : []);
    setExpandedWireless((cur) => {
      const kept = Array.from(cur).filter((id) => valid.has(id));
      return apDevices.length > 6 ? new Set(kept) : new Set([...kept, ...valid]);
    });
  }, [apDevices.length, validWirelessKey]);
  // Diagram geometry
  const maxPerRow = 6, leftGutter = 96, ctrlColW = controllers.length ? 198 : 22, layerGap = 10;
  const cols = Math.min(maxPerRow, Math.max(grouping.accessGroups.length, accessPointColumns.length, coreDevices.length, useDistGroups ? grouping.distGroups.length : distDevices.length, edgeDevices.length, 1));
  const laneW = Math.max(840, cols * 168);
  const diagramW = leftGutter + laneW + ctrlColW;
  const rowCap = Math.max(1, Math.floor(laneW / 150));
  const distGrpCols = Math.min(maxPerRow, Math.max(1, grouping.distGroups.length));
  const distGrpRows = Math.ceil(grouping.distGroups.length / distGrpCols);
  const grpCols = Math.min(maxPerRow, Math.max(1, grouping.accessGroups.length));
  const grpRows = Math.ceil(grouping.accessGroups.length / grpCols);
  const layoutRow = (items: Device[], top: number, desiredX = new Map<string, number>()) => {
    const ordered = [...items].sort((a, b) => rankOf(a.id) - rankOf(b.id) || (desiredX.get(a.id) ?? 1e9) - (desiredX.get(b.id) ?? 1e9) || compareDevices(a, b));
    const c = Math.max(1, Math.min(rowCap, ordered.length || 1));
    const positions = new Map<string, DiagramPoint>();
    ordered.forEach((d, i) => positions.set(d.id, { x: leftGutter + ((i % c) + 0.5) * laneW / c, y: top + 42 + Math.floor(i / c) * 51 }));
    return { positions, height: ordered.length ? 34 + Math.ceil(ordered.length / c) * 51 : 0 };
  };
  let curY = 14;
  const edgeTop = edgeDevices.length ? curY : -1;
  const edgeLayout = layoutRow(edgeDevices, curY); if (edgeLayout.height) curY += edgeLayout.height + layerGap;
  const coreTop = coreDevices.length ? curY : -1;
  const coreLayout = layoutRow(coreDevices, curY); if (coreLayout.height) curY += coreLayout.height + layerGap;
  const distDesiredX = new Map<string, number>();
  if (!useDistGroups) {
    distDevices.forEach((d) => {
      const idxs = grouping.accessGroups.map((g, i) => g.parents.some((p) => p.id === d.id) ? i : -1).filter((i) => i >= 0);
      if (idxs.length) distDesiredX.set(d.id, idxs.reduce((s, i) => s + leftGutter + (((i % grpCols) + 0.5) * laneW) / grpCols, 0) / idxs.length);
    });
  }
  const distTop = distDevices.length ? curY : -1;
  const distRowTops: number[] = [];
  const distLayout = useDistGroups ? { positions: new Map<string, DiagramPoint>(), height: 0 } : layoutRow(distDevices, curY, distDesiredX);
  let distH = 0;
  if (useDistGroups) {
    curY += 32;
    for (let r = 0; r < distGrpRows; r += 1) {
      distRowTops.push(curY);
      const rg = grouping.distGroups.slice(r * distGrpCols, (r + 1) * distGrpCols);
      curY += (rg.some((g) => g.devices.length > 1 && expandedGroups.has(g.id)) ? 190 : 70) + 8;
    }
    curY += 1;
    distH = curY - distTop;
    curY += layerGap;
  } else if (distLayout.height) {
    distH = distLayout.height;
    curY += distLayout.height + layerGap;
  }
  const accessTop = grouping.accessGroups.length ? curY : -1;
  const accessRowTops: number[] = [];
  if (grouping.accessGroups.length) {
    curY += 32;
    for (let r = 0; r < grpRows; r += 1) {
      accessRowTops.push(curY);
      const rg = grouping.accessGroups.slice(r * grpCols, (r + 1) * grpCols);
      curY += (rg.some((g) => g.devices.length > 1 && expandedGroups.has(g.id)) ? 190 : 70) + 8;
    }
    curY += 1;
  }
  const accessH = grouping.accessGroups.length ? curY - accessTop : 0;
  const wirelessTop = apDevices.length || controllers.length ? curY : -1;
  const wColCount = Math.min(maxPerRow, Math.max(1, accessPointColumns.length));
  const wRows = Math.ceil(accessPointColumns.length / wColCount);
  const wRowTops: number[] = [];
  if (wirelessTop >= 0) {
    curY += 32;
    for (let r = 0; r < wRows; r += 1) {
      wRowTops.push(curY);
      const rg = accessPointColumns.slice(r * wColCount, (r + 1) * wColCount);
      curY += (rg.some((c) => expandedWireless.has(c.id)) ? 244 : 54) + 8;
    }
    curY = Math.max(curY, wirelessTop + 86) + 2;
  }
  const wirelessH = wirelessTop >= 0 ? curY - wirelessTop : 0;
  const otherTop = otherDevices.length ? curY : -1;
  const otherLayout = layoutRow(otherDevices, curY); if (otherLayout.height) curY += otherLayout.height + layerGap;
  const contentH = Math.max(360, curY + 16);
  const diagramH = contentH;
  useEffect(() => {
    setLinkTooltip(null);
  }, [devices, links, showLinkLoad, expandedGroups, expandedWireless, selectedNodeId, diagramW, diagramH]);
  useEffect(() => {
    if (!linkTooltip) return;
    const canvas = canvasRef.current;
    const onDismiss = () => setLinkTooltip(null);
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setLinkTooltip(null);
    };
    canvas?.addEventListener('scroll', onDismiss, { passive: true });
    window.addEventListener('scroll', onDismiss, { capture: true, passive: true });
    window.addEventListener('resize', onDismiss, { passive: true });
    window.addEventListener('blur', onDismiss);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      canvas?.removeEventListener('scroll', onDismiss);
      window.removeEventListener('scroll', onDismiss, true);
      window.removeEventListener('resize', onDismiss);
      window.removeEventListener('blur', onDismiss);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [linkTooltip]);
  useEffect(() => {
    if (!selectedDevice || !onCloseDetail) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'SELECT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) return;
      onCloseDetail();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onCloseDetail, selectedDevice]);
  const vScale = 1;
  const scaleY = (v: number) => v * vScale;
  const distCenter = new Map<string, DiagramPoint>();
  if (useDistGroups) {
    grouping.distGroups.forEach((g, i) => {
      const pt = { x: leftGutter + (((i % distGrpCols) + 0.5) * laneW) / distGrpCols, y: distRowTops[Math.floor(i / distGrpCols)] + 32 };
      g.devices.forEach((d) => distCenter.set(d.id, pt));
    });
  }
  const accessCenter = new Map<string, DiagramPoint>();
  grouping.accessGroups.forEach((g, i) => {
    const pt = { x: leftGutter + (((i % grpCols) + 0.5) * laneW) / grpCols, y: accessRowTops[Math.floor(i / grpCols)] + 32 };
    g.devices.forEach((d) => accessCenter.set(d.id, pt));
  });
  const apCenter = new Map<string, DiagramPoint>();
  const apColByDev = new Map<string, string>();
  accessPointColumns.forEach((col, i) => {
    const pt = { x: leftGutter + (((i % wColCount) + 0.5) * laneW) / wColCount, y: wRowTops[Math.floor(i / wColCount)] + 25 };
    col.devices.forEach((d) => { apCenter.set(d.id, pt); apColByDev.set(d.id, col.id); });
  });
  const devicePoints = new Map<string, DiagramPoint>();
  [edgeLayout, coreLayout, distLayout, otherLayout].forEach((l) => l.positions.forEach((p, id) => devicePoints.set(id, p)));
  controllers.forEach((c, i) => devicePoints.set(c.id, { x: leftGutter + laneW + ctrlColW / 2, y: wirelessTop + 50 + i * 48 }));
  const focusedIds = new Set([...(selectedDevice ? [selectedDevice.id] : []), ...tracedDevices]);
  const edgeMap = new Map<string, DiagramEdge>();
  const anchorOf = (id: string) => {
    const dp = devicePoints.get(id); if (dp) return { key: `device:${id}`, point: dp };
    const dgp = distCenter.get(id); if (dgp) return { key: `distribution:${distGroupByDevice.get(id)?.id || id}`, point: dgp };
    const ap = accessCenter.get(id); if (ap) return { key: `access:${accessGroupByDevice.get(id)?.id || id}`, point: ap };
    const wp = apCenter.get(id); if (wp) return { key: `wireless:${apColByDev.get(id) || id}`, point: wp };
    return undefined;
  };
  physicalLinks.forEach((link) => {
    const s = anchorOf(link.source_device_id), t = anchorOf(link.target_device_id);
    if (!s || !t || s.key === t.key) return;
    const edgeId = [s.key, t.key].sort(compareText).join('::');
    const focused = tracedLinks.has(link) || focusedIds.has(link.source_device_id) || focusedIds.has(link.target_device_id);
    const cur = edgeMap.get(edgeId);
    if (cur) { cur.links.push(link); cur.focused = cur.focused || focused; }
    else edgeMap.set(edgeId, { id: edgeId, from: s.point, to: t.point, links: [link], focused });
  });
  const diagramEdges = Array.from(edgeMap.values());
  const getEdgeLoad = (edge: DiagramEdge) => edge.links.reduce<number | null>((hi, l) => { const u = getTopologyLinkUtilization(l); return u === null ? hi : hi === null ? u : Math.max(hi, u); }, null);
  const getEdgePathIdxs = (edge: DiagramEdge) => [...new Set(edge.links.flatMap((l) => pathIndexesByLink.get(l) ?? []))].sort((a, b) => a - b);
  const hoveredEdge = linkTooltip ? edgeMap.get(linkTooltip.edgeId) : undefined;
  const hoveredLoad = hoveredEdge ? getEdgeLoad(hoveredEdge) : null;
  const updateLinkTooltip = (edgeId: string, e: React.PointerEvent<SVGPathElement>) => {
    const svgEl = e.currentTarget.ownerSVGElement || e.currentTarget.closest('svg');
    const b = svgEl?.getBoundingClientRect();
    if (!b || (b.width === 0 && b.height === 0)) return;
    const maxX = Math.max(8, b.width - 210);
    const maxY = Math.max(8, b.height - 64);
    setLinkTooltip({
      edgeId,
      x: Math.max(8, Math.min(e.clientX - b.left + 12, maxX)),
      y: Math.max(8, Math.min(e.clientY - b.top - 52, maxY)),
    });
  };
  const renderDeviceBtn = (device: Device) => {
    const selected = device.id === selectedDevice?.id;
    const isParent = !selected && selectedParentIds.has(device.id);
    const url = topologyIcons.customIconUrl(device) || getBuiltInTopologyIconUrl(getTopologyDeviceIconType(device));
    const role = roleOf(device);
    const fallback = role === 'wireless_ap' ? <Wifi size={17} aria-hidden="true" /> : role === 'wireless_controller' ? <RadioTower size={17} aria-hidden="true" /> : <Network size={17} aria-hidden="true" />;
    const handleContextMenu = (e: React.MouseEvent<HTMLButtonElement>) => {
      if (!onDeviceContextMenu) return;
      e.preventDefault();
      e.stopPropagation();
      onDeviceContextMenu(device, { x: e.clientX, y: e.clientY });
    };
    const handleKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
      if (!onDeviceContextMenu) return;
      if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
        e.preventDefault();
        e.stopPropagation();
        const rect = e.currentTarget.getBoundingClientRect();
        onDeviceContextMenu(device, {
          x: Math.round(rect.left + rect.width / 2),
          y: Math.round(rect.bottom),
        });
      }
    };
    return (
      <button key={device.id} type="button" id={`topology-uplink-device-${device.id}`} onClick={() => onNodeClick(device)}
        onContextMenu={handleContextMenu} onKeyDown={handleKeyDown}
        aria-haspopup={onDeviceContextMenu ? 'menu' : undefined}
        aria-pressed={selected} data-selected={selected || undefined} data-uplink-parent={isParent || undefined}
        className="topology-uplink-device" title={`${device.hostname} · ${device.ip_address}`}>
        <span className="topology-uplink-device-icon">{url ? <img src={url} alt="" aria-hidden="true" /> : fallback}</span>
        <span className="min-w-0 flex-1"><span className="topology-uplink-device-name">{device.hostname || device.ip_address || device.id}</span></span>
      </button>
    );
  };
  if (!devices.length) {
    return (
      <div className="flex min-h-64 flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white px-5 py-10 text-center dark:border-zinc-700 dark:bg-zinc-900/70" role="status">
        <Network size={24} className="mb-3 text-slate-400" aria-hidden="true" />
        <p className="text-sm font-semibold text-slate-700 dark:text-zinc-200">{L('当前筛选条件下没有可展示的设备', 'No devices match the current filters')}</p>
        <p className="mt-1 text-xs text-slate-500 dark:text-zinc-400">{L('清空搜索或放宽站点、角色、状态筛选后重试。', 'Clear the search or relax the site, role, or status filters.')}</p>
      </div>
    );
  }
  const formatUplinkParents = (parents: Device[]) => {
    const names = parents.map((p) => p.hostname || p.ip_address || p.id).filter(Boolean);
    if (!names.length) return '';
    if (names.length <= 2) return names.join(' / ');
    return `${names[0]} +${names.length - 1}`;
  };
  const toggleSet = (setter: React.Dispatch<React.SetStateAction<Set<string>>>, id: string) =>
    setter((cur) => { const next = new Set(cur); next.has(id) ? next.delete(id) : next.add(id); return next; });
  const bands = [
    edgeDevices.length && { key: 'edge', title: edgeBandTitle, count: edgeDevices.length, top: edgeTop, h: edgeLayout.height },
    coreDevices.length && { key: 'core', title: L('核心层', 'Core layer'), count: coreDevices.length, top: coreTop, h: coreLayout.height },
    distDevices.length && { key: 'distribution', title: L('汇聚层', 'Distribution'), count: distDevices.length, top: distTop, h: distH },
    grouping.accessGroups.length && { key: 'access', title: L('接入层', 'Access layer'), count: grouping.accessGroups.reduce((s, g) => s + g.devices.length, 0), top: accessTop, h: accessH },
    (apDevices.length || controllers.length) && { key: 'wireless', title: L('无线', 'Wireless'), count: apDevices.length + controllers.length, top: wirelessTop, h: wirelessH },
    otherDevices.length && { key: 'other', title: L('其他设备', 'Other devices'), count: otherDevices.length, top: otherTop, h: otherLayout.height },
  ].filter(Boolean) as Array<{ key: string; title: string; count: number; top: number; h: number }>;
  const roleLabelOf = (d: Device) => { const r = roleOf(d); return r && r !== 'unknown' ? topologyRoleLabel(r, language) : L('未知角色', 'Unknown role'); };
  const selectedVendor = selectedDevice
    ? (selectedDevice as Device & { vendor?: string }).vendor || selectedDevice.platform_binding?.vendor || selectedDevice.platform || '—'
    : '—';
  return (
    <div className="topology-uplink-workspace" data-topology-view="uplink-groups">
      <section ref={canvasRef} className="topology-uplink-canvas" onPointerLeave={clearLinkTooltip} aria-label={L('上联分组拓扑画布', 'Uplink grouped topology canvas')}>
        <div className="sticky left-0 top-0 z-20 flex h-[42px] min-w-full items-center gap-3 border-b border-slate-200 bg-white px-3 text-xs text-slate-600 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300">
          <label className="flex shrink-0 items-center gap-2 font-semibold">
            {L('链路着色', 'Link color')}
            <select className="rounded-md border border-slate-200 bg-white px-2 py-1 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-100" value={showLinkLoad ? 'load' : 'path'} onChange={(e) => setShowLinkLoad(e.target.value === 'load')}>
              <option value="path">{L('路径', 'Path')}</option>
              <option value="load">{L('负载', 'Load')}</option>
            </select>
          </label>
          {showLinkLoad && (
            <span className="flex min-w-0 items-center gap-2 overflow-x-auto whitespace-nowrap text-[10px]">
              {TOPOLOGY_LINK_LOAD_TIERS.map((tier) => (
                <span key={tier.label} className="inline-flex shrink-0 items-center gap-1">
                  <span className="h-0.5 w-3 rounded" style={{ backgroundColor: tier.color }} />{zh ? tier.labelZh : tier.label}
                </span>
              ))}
            </span>
          )}
        </div>
        {grouping.physicalLinkCount === 0 && (
          <div className="mx-3 mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/35 dark:text-amber-200" role="status">
            {deviceScopeFiltered
              ? L('当前视图内没有物理链路。选择「有线 + 无线」可查看跨类型连接。', 'No physical links in this view. Choose Wired + Wireless to see connections between device types.')
              : L('尚无可确认的物理链路。分组只显示设备，不会用推断关系补出连线。', 'No confirmed physical links are available. Inferred relations do not create diagram connections.')}
          </div>
        )}
        <div className="topology-uplink-diagram" style={{ width: diagramW, height: diagramH }}>
          {bands.map((b) => (
            <div key={b.key} className={`topology-uplink-band topology-uplink-layer-${b.key}`} data-topology-layer={b.key} style={{ top: scaleY(b.top), height: scaleY(b.h) }}>
              <div className="topology-uplink-band-heading"><span>{b.title} · {b.count} {L('台', 'devices')}</span></div>
            </div>
          ))}
          <div className="absolute right-5 top-2 z-10 rounded-md border border-slate-200 bg-white/95 px-2 py-1 text-[10px] font-semibold text-slate-600 shadow-sm dark:border-zinc-700 dark:bg-zinc-900/95 dark:text-zinc-300">
            {devices.length} {L('台设备', 'devices')} · {grouping.physicalLinkCount} {L('条物理链路', 'physical links')}
            {grouping.inferredLinkCount ? ` · ${grouping.inferredLinkCount}${L(' 条推断待确认', ' inferred')}` : ''}
          </div>
          <svg className="topology-uplink-wires" viewBox={`0 0 ${diagramW} ${diagramH}`} preserveAspectRatio="none" aria-hidden="true" onPointerLeave={clearLinkTooltip}>
            {diagramEdges.map((edge) => {
              const path = getCurvePath({ x: edge.from.x, y: scaleY(edge.from.y) }, { x: edge.to.x, y: scaleY(edge.to.y) });
              const pIdxs = showLinkLoad ? [] : getEdgePathIdxs(edge);
              const dx = edge.to.x - edge.from.x, dy = scaleY(edge.to.y - edge.from.y), len = Math.hypot(dx, dy) || 1;
              return (
                <g key={edge.id}>
                  <path className="topology-uplink-wire-hit" d={path}
                    onPointerEnter={(e) => updateLinkTooltip(edge.id, e)}
                    onPointerMove={(e) => updateLinkTooltip(edge.id, e)}
                    onPointerLeave={clearLinkTooltip}
                    onPointerCancel={clearLinkTooltip} />
                  {pIdxs.length > 0 ? pIdxs.map((idx, lane) => {
                    const off = (lane - (pIdxs.length - 1) / 2) * Math.min(4, 12 / Math.max(1, pIdxs.length - 1));
                    return <path key={idx} className="topology-uplink-wire" d={path} data-focused="true" data-uplink-path={uplinkPathLabel(idx)}
                      transform={`translate(${(-dy / len) * off},${(dx / len) * off})`} style={{ stroke: uplinkPathColor(idx) }} />;
                  }) : (
                    <path className="topology-uplink-wire" d={path}
                      data-focused={((showLinkLoad || !selectedPaths.length) && edge.focused) || undefined}
                      style={showLinkLoad ? { stroke: getTopologyLinkLoadTier(getEdgeLoad(edge)).color } : undefined} />
                  )}
                </g>
              );
            })}
          </svg>
          {linkTooltip && hoveredEdge && (
            <div role="tooltip" className="pointer-events-none absolute z-20 rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white shadow-lg" style={{ left: linkTooltip.x, top: linkTooltip.y }}>
              {hoveredLoad === null ? L('负载无数据', 'No load data') : `${hoveredEdge.links.length > 1 ? L('最高负载', 'Peak load') : L('链路负载', 'Link load')} ${formatTopologyLinkUtilization(hoveredLoad)}`}
              {!showLinkLoad && getEdgePathIdxs(hoveredEdge).length > 0 && (
                <div className="mt-0.5 max-w-48 text-[10px] font-normal text-slate-300">{L('路径 ', 'Paths ')}{getEdgePathIdxs(hoveredEdge).map(uplinkPathLabel).join(' · ')}</div>
              )}
              {hoveredEdge.links.length > 1 && <div className="mt-0.5 text-[10px] font-normal text-slate-300">{hoveredEdge.links.length} {L('条物理链路', 'physical links')}</div>}
            </div>
          )}
          {[...edgeDevices, ...coreDevices, ...(useDistGroups ? [] : distDevices), ...otherDevices].map((d) => {
            const pt = devicePoints.get(d.id)!;
            return <div className="topology-uplink-device-wrap" style={{ left: pt.x, top: scaleY(pt.y) }} key={`pos:${d.id}`}>{renderDeviceBtn(d)}</div>;
          })}
          {useDistGroups && grouping.distGroups.map((g, i) => {
            const single = g.devices.length === 1 ? g.devices[0] : null;
            const expanded = expandedGroups.has(g.id);
            const uplinkStatus = g.parents.length === 0 ? L('上联待确认', 'Uplink pending') : g.parents.length > 1 ? `${g.parents.length}${L(' 路上联', ' uplinks')}` : '';
            return (
              <article key={g.id} className="topology-uplink-group-card topology-uplink-dist-group-card"
                style={{ left: leftGutter + ((i % distGrpCols) * laneW) / distGrpCols + 6, top: scaleY(distRowTops[Math.floor(i / distGrpCols)]), width: laneW / distGrpCols - 12 }}
                data-uplink-group={g.id} data-selected={selectedDistGroup?.id === g.id ? 'true' : 'false'}>
                {single ? (
                  <div className="topology-uplink-single-access">
                    {renderDeviceBtn(single)}
                    {uplinkStatus && <span className="topology-uplink-group-status">{uplinkStatus}</span>}
                  </div>
                ) : (
                  <button type="button" className="topology-uplink-group-toggle" aria-expanded={expanded} onClick={() => toggleSet(setExpandedGroups, g.id)}
                    title={g.parents.length ? g.parents.map((p) => p.hostname || p.ip_address).join(' / ') : undefined}>
                    <span className="min-w-0 flex-1">
                      <strong className="block truncate">{g.devices.length}{L(' 台汇聚设备', ' distribution devices')}</strong>
                      {g.parents.length > 0 && <span aria-hidden="true" className="block truncate text-[10px] font-medium text-slate-500">{formatUplinkParents(g.parents)}</span>}
                      {uplinkStatus && <span className="topology-uplink-group-status">{uplinkStatus}</span>}
                    </span>
                    <ChevronDown size={13} className={expanded ? 'rotate-180 transition-transform' : 'transition-transform'} aria-hidden="true" />
                  </button>
                )}
                {!single && expanded && <div className="topology-uplink-group-members" aria-label={L('组内汇聚设备', 'Distribution group members')}>{g.devices.map(renderDeviceBtn)}</div>}
              </article>
            );
          })}
          {grouping.accessGroups.map((g, i) => {
            const single = g.devices.length === 1 ? g.devices[0] : null;
            const expanded = expandedGroups.has(g.id);
            const uplinkStatus = g.parents.length === 0 ? L('上联待确认', 'Uplink pending') : g.parents.length > 1 ? `${g.parents.length}${L(' 路上联', ' uplinks')}` : '';
            return (
              <article key={g.id} className="topology-uplink-group-card"
                style={{ left: leftGutter + ((i % grpCols) * laneW) / grpCols + 6, top: scaleY(accessRowTops[Math.floor(i / grpCols)]), width: laneW / grpCols - 12 }}
                data-uplink-group={g.id} data-selected={selectedAccessGroup?.id === g.id ? 'true' : 'false'}>
                {single ? (
                  <div className="topology-uplink-single-access">
                    {renderDeviceBtn(single)}
                    {uplinkStatus && <span className="topology-uplink-group-status">{uplinkStatus}</span>}
                  </div>
                ) : (
                  <button type="button" className="topology-uplink-group-toggle" aria-expanded={expanded} onClick={() => toggleSet(setExpandedGroups, g.id)}
                    title={g.parents.length ? g.parents.map((p) => p.hostname || p.ip_address).join(' / ') : undefined}>
                    <span className="min-w-0 flex-1">
                      <strong className="block truncate">{g.devices.length}{L(' 台接入设备', ' access devices')}</strong>
                      {g.parents.length > 0 && <span aria-hidden="true" className="block truncate text-[10px] font-medium text-slate-500">{formatUplinkParents(g.parents)}</span>}
                      {uplinkStatus && <span className="topology-uplink-group-status">{uplinkStatus}</span>}
                    </span>
                    <ChevronDown size={13} className={expanded ? 'rotate-180 transition-transform' : 'transition-transform'} aria-hidden="true" />
                  </button>
                )}
                {!single && expanded && <div className="topology-uplink-group-members" aria-label={L('组内接入设备', 'Access group members')}>{g.devices.map(renderDeviceBtn)}</div>}
              </article>
            );
          })}
          {accessPointColumns.map((col, i) => {
            if (!col.devices.length) return null;
            const expanded = expandedWireless.has(col.id);
            return (
              <article key={col.id} className="topology-uplink-ap-card"
                style={{ left: leftGutter + ((i % wColCount) * laneW) / wColCount + 6, top: scaleY(wRowTops[Math.floor(i / wColCount)]), width: laneW / wColCount - 12 }}
                data-selected={col.devices.some((d) => d.id === selectedDevice?.id) ? 'true' : 'false'}>
                <button type="button" className="topology-uplink-ap-toggle" aria-expanded={expanded}
                  aria-label={`${L('接入组无线 AP', 'Access group wireless APs')} · ${col.devices.length} AP`}
                  onClick={() => toggleSet(setExpandedWireless, col.id)}>
                  <span className="flex min-w-0 items-center gap-1.5"><Wifi size={14} aria-hidden="true" /><strong>{col.devices.length} {L('台 AP', 'APs')}</strong></span>
                  {col.accessGroupId && <ChevronDown size={13} className={expanded ? 'rotate-180 transition-transform' : 'transition-transform'} aria-hidden="true" />}
                </button>
                {expanded && <div className="topology-uplink-ap-members">{col.devices.map(renderDeviceBtn)}</div>}
              </article>
            );
          })}
          {controllers.length > 0 && (
            <section className="topology-uplink-controller-panel" style={{ top: scaleY(wirelessTop + 18), height: scaleY(Math.max(62, controllers.length * 48 + 40)) }} aria-label={L('无线控制器', 'Wireless controllers')}>
              <strong>{L('无线控制器', 'Wireless controllers')} · {controllers.length}</strong>
              <div className="topology-uplink-controller-list">{controllers.map(renderDeviceBtn)}</div>
            </section>
          )}
        </div>
      </section>
      {selectedDevice && isMobile && (
        <MobileBottomSheet
          open={Boolean(selectedDevice)}
          onClose={() => onCloseDetail?.()}
          closeLabel={L('关闭设备详情', 'Close device details')}
          title={selectedDevice.hostname}
          subtitle={`${roleLabelOf(selectedDevice)} · ${selectedDevice.ip_address || selectedDevice.id}`}
          footer={
            <div className="flex items-center gap-2">
              <button
                type="button"
                className="flex min-h-[44px] flex-1 items-center justify-center gap-1.5 rounded-xl border border-blue-200 bg-blue-50 px-3 text-xs font-bold text-blue-700"
                onClick={() => document.getElementById(`topology-uplink-device-${selectedDevice.id}`)?.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'smooth' })}
              >
                <ArrowUpRight size={15} aria-hidden="true" />{L('定位设备', 'Locate device')}
              </button>
              {onOpenWorkspace && (
                <button
                  type="button"
                  className="flex min-h-[44px] flex-1 items-center justify-center gap-1.5 rounded-xl bg-sky-600 px-3 text-xs font-bold text-white"
                  onClick={() => onOpenWorkspace(selectedDevice)}
                >
                  <LogIn size={14} aria-hidden="true" />{L('登录', 'Login')}
                </button>
              )}
            </div>
          }
        >
          <dl className="grid grid-cols-2 gap-x-3 gap-y-2.5 text-xs">
            <div className="col-span-2">
              <dt className="text-slate-400 font-semibold">{L('品牌 / 型号', 'Vendor / Model')}</dt>
              <dd className="mt-0.5 font-semibold text-slate-700">{`${String(selectedVendor).toUpperCase()} / ${selectedDevice.model || L('待核验', 'Pending')}`}</dd>
            </div>
            <div>
              <dt className="text-slate-400 font-semibold">{L('管理地址', 'Management IP')}</dt>
              <dd className="mt-0.5 font-mono font-bold text-slate-700 break-all">{selectedDevice.ip_address || '-'}</dd>
            </div>
            <div>
              <dt className="text-slate-400 font-semibold">{L('运行时间', 'Uptime')}</dt>
              <dd className="mt-0.5 font-semibold text-slate-700">{formatUptime(selectedDevice.uptime)}</dd>
            </div>
            <div>
              <dt className="text-slate-400 font-semibold">CPU</dt>
              <dd className="mt-0.5 font-bold text-slate-700">{formatMetricPct(selectedDevice.cpu_usage)}</dd>
            </div>
            <div>
              <dt className="text-slate-400 font-semibold">{L('内存', 'Memory')}</dt>
              <dd className="mt-0.5 font-bold text-slate-700">{formatMetricPct(selectedDevice.memory_usage)}</dd>
            </div>
          </dl>
          <div className="mt-4 mb-2 flex items-center justify-between">
            <h3 className="text-xs font-bold text-slate-800">{L('物理上联路径', 'Physical uplink paths')}</h3>
            <span className="rounded bg-blue-50 px-2 py-0.5 text-[10px] font-bold text-blue-700">{selectedPaths.length}</span>
          </div>
          {selectedPaths.length ? selectedPaths.map((p, idx) => (
            <section className="topology-uplink-selected-path mx-0!" key={p.links.map(getLinkKey).join('|') || String(idx)}>
              <h4 className="flex items-center gap-1.5" style={{ color: uplinkPathColor(idx) }}><GitFork size={13} aria-hidden="true" />{L('路径 ', 'Path ')}{uplinkPathLabel(idx)}</h4>
              <ol>
                {p.devices.map((d, di) => {
                  const next = p.devices[di + 1];
                  const ports = p.links[di] && next ? getLinkPorts(p.links[di], next.id) : null;
                  return (
                    <li key={d.id}>
                      <strong>{d.hostname || d.ip_address || d.id}</strong>
                      {ports && <span>{ports.parent || L('端口未提供', 'Port unavailable')} ↔ {ports.child || L('端口未提供', 'Port unavailable')}</span>}
                    </li>
                  );
                })}
              </ol>
            </section>
          )) : (
            <p className="text-xs text-slate-500">
              {deviceScopeFiltered
                ? L('当前视图内没有可展示的上联路径。', 'No uplink paths are visible in this view.')
                : grouping.inferredLinkCount
                  ? L('尚无可确认的物理上联。推断关系不会作为物理链路展示。', 'No confirmed physical uplink is available. Inferred links are not shown as physical paths.')
                  : L('没有发现更上一级的物理链路。', 'No higher-level physical uplink was found.')}
            </p>
          )}
        </MobileBottomSheet>
      )}
      {selectedDevice && !isMobile && (
        <aside className="topology-uplink-detail" aria-label={L('设备详情', 'Device details')}>
          <div className="topology-uplink-detail-header">
            <span className="grid size-9 shrink-0 place-items-center rounded-xl border border-blue-100 bg-blue-50 text-blue-700 dark:border-blue-900/60 dark:bg-blue-950/40 dark:text-blue-300">
              {roleOf(selectedDevice) === 'wireless_ap' ? <Wifi size={18} aria-hidden="true" /> : roleOf(selectedDevice) === 'wireless_controller' ? <RadioTower size={18} aria-hidden="true" /> : <Network size={18} aria-hidden="true" />}
            </span>
            <div className="min-w-0 flex-1">
              <p>{roleLabelOf(selectedDevice)}</p>
              <h2 className="truncate" title={selectedDevice.hostname}>{selectedDevice.hostname}</h2>
              <code>{selectedDevice.ip_address || selectedDevice.id}</code>
            </div>
            {onCloseDetail && (
              <button type="button" onClick={onCloseDetail} aria-label={L('关闭设备详情', 'Close device details')}
                className="shrink-0 rounded-lg p-1 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100 cursor-pointer">
                <X size={16} />
              </button>
            )}
          </div>
          <div className="topology-uplink-detail-content">
            <dl className="topology-uplink-detail-meta">
              <div className="col-span-2">
                <dt>{L('品牌 / 型号', 'Vendor / Model')}</dt>
                <dd>{`${String(selectedVendor).toUpperCase()} / ${selectedDevice.model || L('待核验', 'Pending')}`}</dd>
              </div>
              <div>
                <dt>{L('管理地址', 'Management IP')}</dt>
                <dd className="font-mono">{selectedDevice.ip_address || '-'}</dd>
              </div>
              <div>
                <dt>{L('运行时间', 'Uptime')}</dt>
                <dd>{formatUptime(selectedDevice.uptime)}</dd>
              </div>
              <div>
                <dt>CPU</dt>
                <dd>{formatMetricPct(selectedDevice.cpu_usage)}</dd>
              </div>
              <div>
                <dt>{L('内存', 'Memory')}</dt>
                <dd>{formatMetricPct(selectedDevice.memory_usage)}</dd>
              </div>
            </dl>
            <div className="topology-uplink-detail-section flex items-center justify-between">
              <h3>{L('物理上联路径', 'Physical uplink paths')}</h3>
              <span className="rounded bg-blue-50 px-2 py-0.5 text-[10px] text-blue-700 dark:bg-blue-950/50 dark:text-blue-300">{selectedPaths.length}</span>
            </div>
            {selectedPaths.length ? selectedPaths.map((p, idx) => (
              <section className="topology-uplink-selected-path" key={p.links.map(getLinkKey).join('|') || String(idx)}>
                <h4 className="flex items-center gap-1.5" style={{ color: uplinkPathColor(idx) }}><GitFork size={13} aria-hidden="true" />{L('路径 ', 'Path ')}{uplinkPathLabel(idx)}</h4>
                <ol>
                  {p.devices.map((d, di) => {
                    const next = p.devices[di + 1];
                    const ports = p.links[di] && next ? getLinkPorts(p.links[di], next.id) : null;
                    return (
                      <li key={d.id}>
                        <strong>{d.hostname || d.ip_address || d.id}</strong>
                        {ports && <span>{ports.parent || L('端口未提供', 'Port unavailable')} ↔ {ports.child || L('端口未提供', 'Port unavailable')}</span>}
                      </li>
                    );
                  })}
                </ol>
              </section>
            )) : (
              <p className="topology-uplink-detail-note">
                {deviceScopeFiltered
                  ? L('当前视图内没有可展示的上联路径。', 'No uplink paths are visible in this view.')
                  : grouping.inferredLinkCount
                    ? L('尚无可确认的物理上联。推断关系不会作为物理链路展示。', 'No confirmed physical uplink is available. Inferred links are not shown as physical paths.')
                    : L('没有发现更上一级的物理链路。', 'No higher-level physical uplink was found.')}
              </p>
            )}
          </div>
          <div className="topology-uplink-detail-footer">
            <button type="button" className="topology-uplink-locate"
              onClick={() => document.getElementById(`topology-uplink-device-${selectedDevice.id}`)?.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'smooth' })}>
              <ArrowUpRight size={15} aria-hidden="true" />{L('定位设备', 'Locate device')}
            </button>
            {onOpenWorkspace && (
              <button type="button" className="topology-uplink-login" onClick={() => onOpenWorkspace(selectedDevice)}>
                <LogIn size={14} aria-hidden="true" />{L('登录', 'Login')}
              </button>
            )}
          </div>
        </aside>
      )}
    </div>
  );
};

export default TopologyUplinkGroups;

