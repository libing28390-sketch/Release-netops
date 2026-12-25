import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { Device } from '../types';
import { EMPTY_TAG_FILTER, type TagFilterConfig } from '../types/tagFilter';
import { pickLang, type Language } from '../i18n.tsx';
import { authHeaders } from '../api/http';
import { parseJsonObject } from '../components/shared';
import { normalizeTopologyPort, type TopologyOperationalState } from '../utils/topologyCore';
import { TOPOLOGY_LINK_LOAD_TIERS } from '../utils/topologyLinkLoad';
import { useTopologyVisibleDevices } from './useTopologyVisibleDevices';
import { useTopologySelectionSync } from './useTopologySelectionSync';

export type TopologyInterfaceSnapshot = {
  name: string;
  speedMbps: number | null;
  status: string;
  maxUtilizationPct: number | null;
  errorCount: number;
  discardCount: number;
  flapping: boolean;
  operationalState: TopologyOperationalState;
};

export type TopologyEvidenceStatus =
  | 'bidirectional_confirmed'
  | 'single_sided_evidence'
  | 'neighbor_mismatch'
  | 'stale'
  | 'unknown'
  | 'not_applicable';

export type TopologyCollectionEvidence = {
  state: 'complete' | 'failed' | 'collecting' | 'expired' | 'unknown';
  completed_at?: string | null;
  protocol_results?: Partial<Record<'snmp' | 'ssh', { status: string; detail?: string }>>;
};

export type TopologyEvidenceDirection = {source_device_id: string; target_device_id: string; source_port?: string; target_port?: string; collection_sources: string[];};

export type TopologyDecoratedLink = {
  id?: string;
  link_key?: string;
  source_device_id: string;
  target_device_id: string;
  source_port?: string;
  source_port_normalized?: string;
  target_port?: string;
  target_port_normalized?: string;
  source_hostname?: string;
  target_hostname?: string;
  source_hostname_resolved?: string;
  target_hostname_resolved?: string;
  discovery_source?: string;
  evidence_count?: number;
  metadata_json?: string;
  last_seen?: string;
  ttl_seconds?: number;
  inferred?: boolean;
  is_inferred?: boolean | number;
  status?: string;
  operational_state: TopologyOperationalState;
  operational_summary: string;
  evidence_sources: string[];
  reverse_confirmed: boolean;
  source_interface_snapshot: TopologyInterfaceSnapshot | null;
  target_interface_snapshot: TopologyInterfaceSnapshot | null;
  bandwidth_mbps?: number | null;
  link_kind?: 'physical' | 'aggregation' | string;
  source_aggregation_name?: string;
  target_aggregation_name?: string;
  aggregation_protocol?: string;
  member_count?: number;
  active_member_count?: number;
  aggregation_bandwidth_mbps?: number | null;
  members?: Array<Record<string, unknown>>;
  is_unmanaged?: boolean;
  relation_type?: string;
  semantic_relation?: string;
  confidence?: number;
  semantic_confidence?: number;
  manual_confirmed?: boolean | number;
  is_manual?: boolean | number;
  identity_warnings?: Array<{ code: string; reported_name: string; cmdb_hostname: string; target_device_id: string }>;
  evidence_status?: TopologyEvidenceStatus;
  evidence_directions?: TopologyEvidenceDirection[];
  source_collection_evidence?: TopologyCollectionEvidence;
  target_collection_evidence?: TopologyCollectionEvidence;
};

export type TopologySiteSummary = {
  site_id: string;
  site_code: string;
  site_name: string;
  device_count: number;
  online_devices: number;
  offline_devices: number;
  link_count: number;
  cross_site_links: number;
  stale_links: number;
  orphan_devices: number;
  last_discovery_at?: string | null;
  last_discovery_status?: string | null;
};

export type TopologyDiscoveryProgress = {
  id: string;
  status: string;
  total_devices: number;
  processed_devices: number;
  success_devices: number;
  partial_devices?: number;
  failed_devices: number;
  running_devices: number;
  pending_devices: number;
  progress_percent: number;
  started_at?: string;
  completed_at?: string | null;
};

export type TopologyLinkStatusFilter = 'all' | 'up' | 'degraded' | 'down' | 'stale' | 'unknown';
export type TopologyProtocolFilter = 'all' | 'lldp';
export type TopologyGraphView = 'all' | 'physical' | 'l2' | 'l3' | 'logical' | 'site' | 'external' | 'oob';

export type TopologyHistoryItem = {
  id: string;
  entity_type: string;
  entity_id: string;
  event_type: string;
  before?: unknown;
  after?: unknown;
  source?: string;
  actor?: string;
  created_at?: string;
};

const STALE_THRESHOLD_MS = 30 * 60 * 1000;
const EXPORT_BANDWIDTH_TIERS = [
  { label: '10M', color: '#f97316' }, { label: '100M', color: '#eab308' }, { label: '1G', color: '#22c55e' },
  { label: '10G', color: '#0ea5e9' }, { label: '40G', color: '#8b5cf6' }, { label: '80G', color: '#ec4899' },
  { label: '100G', color: '#db2777' }, { label: '200G+', color: '#4338ca' }, { label: 'Unknown', color: '#64748b' },
] as const;

const IFACE_SPEED_PATTERNS: Array<[RegExp, number]> = [
  [/^(fourhundredgigabitethernet|fourhundredgige|400g)/, 400_000],
  [/^(twohundredgigabitethernet|twohundredgige|200g)/, 200_000],
  [/^(eightygigabitethernet|eightygige|80g)/, 80_000],
  [/^(fortygigabitethernet|fo)/, 40_000],
  [/^(hundredgigabitethernet|hu)/, 100_000],
  [/^(twentyfivegige|tw)/, 25_000],
  [/^(tengigabitethernet|te)/, 10_000],
  [/^(gigabitethernet|gi|ge)/, 1_000],
  [/^(fastethernet|fa)/, 100],
  [/^(ethernet|et|e)/, 10],
];

const inferInterfaceSpeedMbps = (value?: string): number | null => {
  const name = String(value || '').trim().toLowerCase().replace(/\s+/g, '');
  if (!name) return null;
  for (const [rx, mbps] of IFACE_SPEED_PATTERNS) if (rx.test(name)) return mbps;
  return null;
};

const createIdempotencyKey = () =>
  typeof globalThis.crypto?.randomUUID === 'function'
    ? globalThis.crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;

const apiErrorMessage = (payload: unknown, fallback: string): string => {
  if (!payload || typeof payload !== 'object') return fallback;
  const detail = (payload as { detail?: unknown }).detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (detail && typeof detail === 'object') {
    const msg = (detail as { message?: unknown }).message;
    const code = (detail as { code?: unknown }).code;
    if (typeof msg === 'string' && msg.trim()) return msg;
    if (typeof code === 'string' && code.trim()) return code;
  }
  return fallback;
};

const toUnmanagedDevice = (node: any): Device => ({
  id: String(node?.id || '').trim(),
  hostname: String(node?.hostname || 'Unknown neighbor'),
  ip_address: String(node?.ip_address || ''),
  platform: 'unmanaged', status: 'pending', compliance: 'unknown', sn: '', model: '', version: '', role: 'external',
  site: String(node?.site || node?.site_name || 'Unassigned'),
  site_id: String(node?.site_id || ''),
  site_name: String(node?.site_name || node?.site || 'Unassigned'),
  uptime: '', connection_method: 'none', config_history: [], is_unmanaged: true,
  observation_count: Number(node?.observation_count || 0),
  protocols: Array.isArray(node?.protocols) ? node.protocols : [],
  connected_device_ids: Array.isArray(node?.connected_device_ids) ? node.connected_device_ids : [],
  topology_match_status: String(node?.match_status || 'unmatched'),
  topology_match_method: String(node?.match_method || ''),
  topology_match_reason_code: String(node?.match_reason_code || ''),
} as Device);

const normalizeUnmanagedLink = (link: any) => ({
  ...link,
  id: String(link?.link_key || ''), link_key: String(link?.link_key || ''),
  relation_type: 'PHYSICAL', semantic_relation: 'PHYSICAL',
  discovery_source: String(link?.discovery_source || 'lldp'),
  status: 'unknown', is_unmanaged: true, is_inferred: false, inferred: false,
  evidence_count: Number(link?.evidence_count || 1), operational_state: 'unknown',
});

interface UseTopologyArgs {
  devices: Device[];
  language: Language;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
  isAuthenticated: boolean;
  enabled: boolean;
  refreshDevices?: () => Promise<unknown>;
}

export const useTopology = ({ devices, language, showToast, isAuthenticated, enabled, refreshDevices }: UseTopologyArgs) => {
  const L = useCallback(<T,>(zh: T, en: T): T => pickLang(language, zh, en), [language]);
  const [topologyLinks, setTopologyLinks] = useState<any[]>([]);
  const [topologyUnmanagedNodes, setTopologyUnmanagedNodes] = useState<Device[]>([]);
  const [topologySearch, setTopologySearch] = useState('');
  const [topologyStatusFilter, setTopologyStatusFilter] = useState<'all' | 'online' | 'offline' | 'pending'>('all');
  const [topologyRoleFilter, setTopologyRoleFilter] = useState('all');
  const [topologySiteFilter, setTopologySiteFilter] = useState('all');
  const [topologyTagFilter, setTopologyTagFilter] = useState<TagFilterConfig>(() => ({
    expression: { ...EMPTY_TAG_FILTER.expression, tag_ids: [], groups: [] },
    groups: [],
    exclude_tag_ids: [],
  }));
  const [topologyLinkStatusFilter, setTopologyLinkStatusFilter] = useState<TopologyLinkStatusFilter>('all');
  const [topologyGraphView, setTopologyGraphView] = useState<TopologyGraphView>('physical');
  const [topologyProtocolFilter, setTopologyProtocolFilter] = useState<TopologyProtocolFilter>('all');
  const [selectedTopologyDeviceId, setSelectedTopologyDeviceId] = useState<string | null>(null);
  const [selectedTopologyLinkKey, setSelectedTopologyLinkKey] = useState<string | null>(null);
  const [topologyDiscoveryRunning, setTopologyDiscoveryRunning] = useState(false);
  const [topologyDiscoveryRunId, setTopologyDiscoveryRunId] = useState<string | null>(null);
  const [topologyDiscoveryProgress, setTopologyDiscoveryProgress] = useState<TopologyDiscoveryProgress | null>(null);
  const [topologyDiscoveryDevices, setTopologyDiscoveryDevices] = useState<any[]>([]);
  const [topologySites, setTopologySites] = useState<TopologySiteSummary[]>([]);
  const [topologyNodeMetadata, setTopologyNodeMetadata] = useState<Record<string, Partial<Device>>>({});
  const [topologyCollectionStatuses, setTopologyCollectionStatuses] = useState<Record<string, Partial<Device>>>({});
  const [topologyDataError, setTopologyDataError] = useState('');
  const [hideStaleLinks, setHideStaleLinks] = useState(true);
  const [hideOrphanDevices, setHideOrphanDevices] = useState(false);
  const topologyRef = useRef<HTMLDivElement>(null);
  const authExpiredSignaledRef = useRef(false);
  const lastUnknownEndpointRefreshRef = useRef('');
  const topologyFetchAbortRef = useRef<AbortController | null>(null);
  const topologyFetchSeqRef = useRef(0);
  const devicesRef = useRef(devices);
  devicesRef.current = devices;
  const refreshTopologyData = useCallback(async (signal?: AbortSignal) => {
    const headers = authHeaders() as Record<string, string>;
    if (!enabled || !isAuthenticated || !headers.Authorization) return;
    topologyFetchAbortRef.current?.abort();
    const controller = new AbortController();
    topologyFetchAbortRef.current = controller;
    const reqSeq = ++topologyFetchSeqRef.current;
    const onExternalAbort = () => controller.abort();
    if (signal) {
      if (signal.aborted) {
        controller.abort();
        return;
      }
      signal.addEventListener('abort', onExternalAbort, { once: true });
    }
    const isStale = () => controller.signal.aborted || reqSeq !== topologyFetchSeqRef.current;
    const params = new URLSearchParams({ include_stale: hideStaleLinks ? 'false' : 'true' });
    if (topologySiteFilter !== 'all') params.set('site_id', topologySiteFilter);
    const graphParams = new URLSearchParams({ view: topologyGraphView, include_stale: hideStaleLinks ? 'false' : 'true' });
    if (topologySiteFilter !== 'all') graphParams.set('site_id', topologySiteFilter);
    const needsGraph = topologySiteFilter !== 'all' || topologyGraphView !== 'physical';
    try {
      const init: RequestInit = { headers, signal: controller.signal };
      const [linksResponse, sitesResponse, graphResponse] = await Promise.all([
        fetch(`/api/topology/links?${params.toString()}`, init),
        fetch('/api/topology/sites', init),
        needsGraph ? fetch(`/api/topology/graph?${graphParams.toString()}`, init) : Promise.resolve(null),
      ]);
      if (isStale()) return;
      if ([linksResponse, sitesResponse, graphResponse].some((r) => r?.status === 401)) {
        if (!authExpiredSignaledRef.current) {
          authExpiredSignaledRef.current = true;
          window.dispatchEvent(new Event('netops:auth-expired'));
        }
        return;
      }
      authExpiredSignaledRef.current = false;
      if (!linksResponse.ok) throw new Error(`topology_links_${linksResponse.status}`);
      const linksPayload = await linksResponse.json();
      if (isStale()) return;
      const cs = linksPayload?.device_collection_status;
      setTopologyCollectionStatuses(cs && typeof cs === 'object' && !Array.isArray(cs) ? cs : {});
      const legacyLinks = Array.isArray(linksPayload?.links) ? linksPayload.links : [];
      const unmanagedNodes = (Array.isArray(linksPayload?.unmanaged_nodes) ? linksPayload.unmanaged_nodes : []) .map(toUnmanagedDevice).filter((n: Device) => Boolean(n.id));
      const unmanagedLinks = (Array.isArray(linksPayload?.unmanaged_links) ? linksPayload.unmanaged_links : [])
        .map(normalizeUnmanagedLink).filter((l: any) => Boolean(l.source_device_id && l.target_device_id));
      setTopologyUnmanagedNodes(unmanagedNodes);
      const externalForView = ['external', 'physical', 'all'].includes(topologyGraphView) ? unmanagedLinks : [];
      const physicalLinks = legacyLinks.filter((l: any) => { const r = String(l.relation_type || '').toUpperCase(); return !r || r === 'PHYSICAL'; });
      let nextLinks = [...legacyLinks, ...externalForView];
      const graphNodeMetadata: Record<string, Partial<Device>> = {};
      if (graphResponse?.ok) {
        const gp = await graphResponse.json();
        if (isStale()) return;
        const graphNodes = Array.isArray(gp?.nodes) ? gp.nodes : [];
        const graphEdges = Array.isArray(gp?.edges) ? gp.edges : [];
        const nodeMap = new Map<string, any>(graphNodes.map((n: any) => [String(n.id), n]));
        graphNodes.forEach((n: any) => {
          const deviceId = String(n.device_id || '').trim();
          if (!deviceId) return;
          graphNodeMetadata[deviceId] = {
            topology_node_id: String(n.id || '').trim(),
            role_identity: n.role_identity,
            topology_node_type: n.node_type,
            function: n.function || '',
            zone: n.zone || 'Unknown',
            layout_override: n.layout_override || {},
          };
        });
        const graphLinks = graphEdges.map((edge: any) => {
          const src = nodeMap.get(String(edge.source_node_id));
          const tgt = nodeMap.get(String(edge.target_node_id));
          const sId = String(src?.device_id || src?.id || '').trim();
          const tId = String(tgt?.device_id || tgt?.id || '').trim();
          if (!sId || !tId) return null;
          const meta = edge.metadata && typeof edge.metadata === 'object' ? edge.metadata : {};
          const sources = Array.isArray(meta.source_types) ? meta.source_types.map(String) : [];
          return {
            id: edge.id, link_key: edge.id, source_device_id: sId, target_device_id: tId,
            source_hostname: src.display_name || src.canonical_key || sId,
            target_hostname: tgt.display_name || tgt.canonical_key || tId,
            source_port: edge.source_interface || '', target_port: edge.target_interface || '',
            source_port_normalized: edge.source_interface || '', target_port_normalized: edge.target_interface || '',
            source_site_id: src.site_id || '', target_site_id: tgt.site_id || '',
            discovery_source: sources.join('+') || String(edge.relation_type || '').toLowerCase(),
            discovery_sources: sources, metadata_json: JSON.stringify(meta),
            evidence_count: Number(edge.evidence_count || 0),
            confidence: Number(edge.existence_confidence || 0), semantic_confidence: Number(edge.semantic_confidence || 0),
            relation_type: edge.relation_type, semantic_relation: edge.semantic_relation || '',
            status: edge.status || 'active',
            evidence_status: edge.evidence_status || (meta.reverse_seen ? 'bidirectional_confirmed' : 'unknown'),
            evidence_directions: Array.isArray(meta.evidence_directions) ? meta.evidence_directions : [],
            last_seen: edge.last_seen, is_manual: Number(edge.is_manual || 0), manual_confirmed: Number(edge.manual_confirmed || 0),
            inferred: String(edge.relation_type || '').toUpperCase() !== 'PHYSICAL',
            operational_state: edge.status === 'stale' ? 'stale' : 'unknown',
          };
        }).filter(Boolean);
        if (topologyGraphView === 'physical') nextLinks = [...(physicalLinks.length > 0 ? physicalLinks : graphLinks), ...externalForView];
        else if (topologyGraphView === 'all') nextLinks = [...physicalLinks, ...graphLinks.filter((l: any) => String(l.relation_type || '').toUpperCase() !== 'PHYSICAL'), ...externalForView];
        else if (topologyGraphView === 'external') nextLinks = externalForView;
        else nextLinks = graphLinks.filter((l: any) => String(l.relation_type || '').toUpperCase() !== 'PHYSICAL');
      } else if (topologyGraphView === 'physical') {
        nextLinks = [...physicalLinks, ...externalForView];
      }
      const nextNodeMetadata = { ...(linksPayload?.node_metadata && typeof linksPayload.node_metadata === 'object' ? linksPayload.node_metadata : {}), ...graphNodeMetadata, };
      if (refreshDevices) {
        const currentIds = new Set(devicesRef.current.map((d) => String(d.id)));
        const unknownSig = [...new Set(nextLinks.flatMap((l: any) => [String(l.source_device_id || ''), String(l.target_device_id || '')]).filter((id) => id && !currentIds.has(id)))].sort().join('|');
        if (unknownSig && unknownSig !== lastUnknownEndpointRefreshRef.current) {
          lastUnknownEndpointRefreshRef.current = unknownSig;
          await refreshDevices();
          if (isStale()) return;
        } else if (!unknownSig) {
          lastUnknownEndpointRefreshRef.current = '';
        }
      }
      if (isStale()) return;
      setTopologyLinks(nextLinks);
      setTopologyNodeMetadata(nextNodeMetadata);
      if (sitesResponse.ok) {
        const sp = await sitesResponse.json();
        if (isStale()) return;
        setTopologySites(Array.isArray(sp?.items) ? sp.items : []);
      }
      if (isStale()) return;
      setTopologyDataError(sitesResponse.ok && (!needsGraph || graphResponse?.ok) ? '' : `topology_${!sitesResponse.ok ? 'sites' : 'graph'}_fetch_failed`);
    } catch (err) {
      if (isStale()) return;
      throw err;
    } finally {
      signal?.removeEventListener('abort', onExternalAbort);
      if (topologyFetchAbortRef.current === controller) {
        topologyFetchAbortRef.current = null;
      }
    }
  }, [enabled, hideStaleLinks, isAuthenticated, refreshDevices, topologyGraphView, topologySiteFilter]);
  useEffect(() => {
    if (!enabled || !isAuthenticated || !(authHeaders() as Record<string, string>).Authorization) {
      topologyFetchAbortRef.current?.abort();
      topologyFetchAbortRef.current = null;
      topologyFetchSeqRef.current += 1;
      setTopologyLinks([]); setTopologyUnmanagedNodes([]); setTopologySites([]);
      setTopologyNodeMetadata({}); setTopologyCollectionStatuses({}); setTopologyDataError('');
      return;
    }
    const controller = new AbortController();
    void refreshTopologyData(controller.signal).catch((err) => {
      if (!controller.signal.aborted) setTopologyDataError(err instanceof Error ? err.message : 'topology_fetch_failed');
    });
    return () => { controller.abort(); topologyFetchAbortRef.current?.abort(); topologyFetchAbortRef.current = null; topologyFetchSeqRef.current += 1; };
  }, [enabled, isAuthenticated, refreshTopologyData]);
  const evaluateInterfaceSnapshot = useCallback((device: Device | null | undefined, port?: string): TopologyInterfaceSnapshot | null => {
    if (!device || !port) return null;
    const norm = normalizeTopologyPort(port);
    if (!norm) return null;
    const match = (device.interface_data || []).find((i) => [i?.name, i?.description].map(normalizeTopologyPort).includes(norm));
    if (!match) return null;
    const maxUtil = [match.bw_in_pct, match.bw_out_pct].filter((v): v is number => typeof v === 'number' && Number.isFinite(v))
      .reduce<number | null>((a, b) => (a == null ? b : Math.max(a, b)), null);
    const err = Number(match.in_errors || 0) + Number(match.out_errors || 0);
    const drop = Number(match.in_discards || 0) + Number(match.out_discards || 0);
    const spd = Number(match.speed_mbps);
    const status = String(match.status || 'unknown').toLowerCase();
    const opState: TopologyOperationalState = status === 'down' ? 'down'
      : (match.flapping || err > 0 || drop > 0 || (maxUtil != null && maxUtil >= 85)) ? 'degraded'
        : status === 'up' ? 'up' : 'unknown';
    return {
      name: String(match.name || port),
      speedMbps: Number.isFinite(spd) && spd > 0 ? spd : inferInterfaceSpeedMbps(match.name || port),
      status, maxUtilizationPct: maxUtil, errorCount: err, discardCount: drop, flapping: Boolean(match.flapping), operationalState: opState,
    };
  }, []);
  const describeTopologyLink = useCallback((link: any, srcDev?: Device, tgtDev?: Device): TopologyDecoratedLink => {
    const meta = parseJsonObject(link.metadata_json);
    const identityWarnings = Array.isArray(meta.identity_warnings)
      ? meta.identity_warnings.filter((i: any) => i?.code === 'lldp_hostname_mismatch').map((i: any) => {
        const tid = String(i.target_device_id || '');
        const wd = tid === String(link.source_device_id || '') ? srcDev : tgtDev;
        return { code: String(i.code), reported_name: String(i.reported_name || meta.target_identity || ''), cmdb_hostname: String(wd?.hostname || i.cmdb_hostname || ''), target_device_id: tid };
      })
      : [];
    const evidenceSources = Array.from(new Set([
      ...(Array.isArray(meta.protocols) ? meta.protocols : []),
      ...String(link.discovery_source || '').split('+').map((s) => s.trim().toLowerCase()).filter(Boolean),
    ]));
    const srcSnap = evaluateInterfaceSnapshot(srcDev, link.source_port_normalized || link.source_port);
    const tgtSnap = evaluateInterfaceSnapshot(tgtDev, link.target_port_normalized || link.target_port);
    const speeds = [srcSnap?.speedMbps ?? inferInterfaceSpeedMbps(link.source_port || link.source_port_normalized), tgtSnap?.speedMbps ?? inferInterfaceSpeedMbps(link.target_port || link.target_port_normalized)]
      .filter((s): s is number => typeof s === 'number' && Number.isFinite(s) && s > 0);
    const backendBw = Number(link.aggregation_bandwidth_mbps || link.bandwidth_mbps);
    const bwMbps = Number.isFinite(backendBw) && backendBw > 0 ? backendBw : (speeds.length ? Math.min(...speeds) : null);
    let members: Array<Record<string, unknown>> = Array.isArray(link.members) ? link.members : [];
    if (!members.length && typeof link.members_json === 'string') {
      try { const p = JSON.parse(link.members_json); members = Array.isArray(p) ? p : []; } catch { members = []; }
    }
    const sStat = String(srcDev?.status || 'unknown').toLowerCase();
    const tStat = String(tgtDev?.status || 'unknown').toLowerCase();
    const lastSeen = link.last_seen ? new Date(link.last_seen).getTime() : NaN;
    const ttlMs = Number.isFinite(Number(link.ttl_seconds)) ? Math.max(60_000, Number(link.ttl_seconds) * 1000) : STALE_THRESHOLD_MS;
    const isStale = Number.isFinite(lastSeen) && Date.now() - lastSeen > ttlMs;
    const srvState = String(link.operational_state || link.status || '').toLowerCase();
    const inferred = Boolean(link.inferred || link.is_inferred);
    const isUnmanaged = Boolean(link.is_unmanaged || srcDev?.is_unmanaged || tgtDev?.is_unmanaged);
    let opState: TopologyOperationalState = 'unknown';
    let opSummary = L('缺少接口遥测，链路状态未知。', 'Link state is unknown because interface telemetry is unavailable.');
    if (isUnmanaged) {
      opSummary = L('LLDP 已发现该邻居，但系统未能通过管理 IP、序列号或主机名将其唯一匹配到 CMDB 设备。', 'LLDP discovered this neighbor, but its management IP, serial number, or hostname did not uniquely match a CMDB device.');
    } else if (inferred) {
      opSummary = L('这是推断链路，需要等待真实邻居证据确认。', 'This is an inferred adjacency and needs direct neighbor evidence.');
    } else if (sStat === 'offline' || tStat === 'offline') {
      opState = 'down'; opSummary = L('至少一端设备离线，链路视为中断。', 'At least one endpoint device is offline, so the link is treated as down.');
    } else if (srcSnap?.operationalState === 'down' || tgtSnap?.operationalState === 'down') {
      opState = 'down'; opSummary = L('本端或对端接口处于 down。', 'One side of the adjacency reports the interface as down.');
    } else if (srvState === 'stale' || isStale) {
      opState = 'stale'; opSummary = L('这条链路在最近 30 分钟内没有被新的邻居发现刷新，建议重新触发发现确认当前连通性。', 'This adjacency has not been refreshed by recent discovery within the last 30 minutes. Run discovery again to confirm current connectivity.');
    } else if (srvState === 'down') {
      opState = 'down'; opSummary = L('服务端链路状态为 down。', 'The server reports this link as down.');
    } else if (srcSnap?.operationalState === 'up' && tgtSnap?.operationalState === 'up' && sStat === 'online' && tStat === 'online') {
      opState = 'up'; opSummary = L('双端接口均为 up，且未发现明显退化信号。', 'Both interfaces are up and no degradation signals were detected.');
    } else if (srvState === 'up') {
      opState = 'up'; opSummary = L('服务端链路状态为 up。', 'The server reports this link as up.');
    } else if (srvState === 'degraded' || sStat === 'pending' || tStat === 'pending' || srcSnap?.operationalState === 'degraded' || tgtSnap?.operationalState === 'degraded') {
      opState = 'degraded'; opSummary = L('链路可达，但接口存在高利用率、抖动或错误计数。', 'The link is reachable but shows utilization, flapping, or error signals.');
    }
    return {
      ...link,
      source_hostname: link.source_hostname_resolved || srcDev?.hostname || link.source_hostname || '',
      target_hostname: link.target_hostname_resolved || tgtDev?.hostname || link.target_hostname || '',
      inferred, operational_state: opState, operational_summary: opSummary,
      evidence_sources: evidenceSources, reverse_confirmed: Boolean(meta.reverse_seen),
      evidence_status: (link.evidence_status || (meta.reverse_seen ? 'bidirectional_confirmed' : 'unknown')) as TopologyEvidenceStatus,
      evidence_directions: Array.isArray(link.evidence_directions) ? link.evidence_directions : (Array.isArray(meta.evidence_directions) ? meta.evidence_directions : []),
      source_collection_evidence: link.source_collection_evidence || { state: 'unknown' },
      target_collection_evidence: link.target_collection_evidence || { state: 'unknown' },
      identity_warnings: identityWarnings,
      source_interface_snapshot: srcSnap, target_interface_snapshot: tgtSnap,
      bandwidth_mbps: bwMbps, link_kind: String(link.link_kind || 'physical'),
      source_aggregation_name: String(link.source_aggregation_name || ''),
      target_aggregation_name: String(link.target_aggregation_name || ''),
      aggregation_protocol: String(link.aggregation_protocol || ''),
      member_count: Number(link.member_count || 0), active_member_count: Number(link.active_member_count || 0),
      aggregation_bandwidth_mbps: Number(link.aggregation_bandwidth_mbps || 0) || null, members,
    };
  }, [L, evaluateInterfaceSnapshot]);
  const formatTopologyInterfaceTelemetry = useCallback((snap: TopologyInterfaceSnapshot | null) => {
    if (!snap) return L('暂无接口遥测', 'No interface telemetry');
    const parts = [
      snap.status ? snap.status.toUpperCase() : '',
      snap.maxUtilizationPct != null ? `${L('利用率', 'Util')} ${Math.round(snap.maxUtilizationPct)}%` : '',
      snap.errorCount > 0 ? `${L('错误', 'Err')} ${snap.errorCount}` : '',
      snap.discardCount > 0 ? `${L('丢弃', 'Drop')} ${snap.discardCount}` : '',
      snap.flapping ? L('抖动', 'Flap') : '',
    ].filter(Boolean);
    return parts.join(' · ') || L('暂无接口遥测', 'No interface telemetry');
  }, [L]);
  const graphInventory = useMemo(() => {
    if (!enabled) return [] as Device[];
    const ids = new Set(devices.map((d) => String(d.id)));
    return [...devices, ...topologyUnmanagedNodes.filter((n) => !ids.has(String(n.id)))] .map((d) => ({ ...d, ...(topologyCollectionStatuses[String(d.id)] || {}) }));
  }, [devices, enabled, topologyCollectionStatuses, topologyUnmanagedNodes]);
  const { topologySiteOptions, topologyRoleOptions, topologyTagOptions, topologyTagCandidateDevices, topologyVisibleDevices } = useTopologyVisibleDevices({
    devices: graphInventory, topologySearch, topologyStatusFilter, topologyRoleFilter, topologySiteFilter, topologyTagFilter,
  });
  const topologyAllDecoratedLinks = useMemo<TopologyDecoratedLink[]>(() => {
    if (!enabled || !topologyLinks.length) return [];
    const deviceMap = new Map(topologyVisibleDevices.map((d) => [d.id, d]));
    return topologyLinks .filter((l) => deviceMap.has(l.source_device_id) && deviceMap.has(l.target_device_id))
      .map((l) => describeTopologyLink(l, deviceMap.get(l.source_device_id), deviceMap.get(l.target_device_id)));
  }, [describeTopologyLink, enabled, topologyLinks, topologyVisibleDevices]);
  const topologyVisibleLinks = useMemo(() => topologyAllDecoratedLinks.filter((l) => {
    if (hideStaleLinks && l.operational_state === 'stale') return false;
    if (topologyLinkStatusFilter !== 'all' && l.operational_state !== topologyLinkStatusFilter) return false;
    if (topologyProtocolFilter !== 'all' && !String(l.discovery_source || '').toLowerCase().split('+').includes(topologyProtocolFilter)) return false;
    return true;
  }), [hideStaleLinks, topologyAllDecoratedLinks, topologyLinkStatusFilter, topologyProtocolFilter]);
  const connectedIds = useMemo(() => {
    const s = new Set<string>();
    topologyVisibleLinks.forEach((l) => { if (l.source_device_id) s.add(l.source_device_id); if (l.target_device_id) s.add(l.target_device_id); });
    return s;
  }, [topologyVisibleLinks]);
  const filteredDevices = useMemo(() => (
    hideOrphanDevices ? topologyVisibleDevices.filter((d) => connectedIds.has(d.id)) : topologyVisibleDevices
  ), [topologyVisibleDevices, hideOrphanDevices, connectedIds]);
  const topologyDisplayDevices = useMemo( () => filteredDevices.map((d) => ({ ...d, ...(topologyNodeMetadata[String(d.id)] || {}) })), [filteredDevices, topologyNodeMetadata], );
  const topologyDeviceLinks = useMemo(() => {
    if (!selectedTopologyDeviceId) return [] as TopologyDecoratedLink[];
    return topologyVisibleLinks .filter((l) => l.source_device_id === selectedTopologyDeviceId || l.target_device_id === selectedTopologyDeviceId)
      .sort((a, b) => String(a.source_device_id === selectedTopologyDeviceId ? a.target_hostname || '' : a.source_hostname || '')
        .localeCompare(String(b.source_device_id === selectedTopologyDeviceId ? b.target_hostname || '' : b.source_hostname || '')));
  }, [selectedTopologyDeviceId, topologyVisibleLinks]);
  const topologyStats = useMemo(() => ({
    nodeCount: filteredDevices.length,
    linkCount: topologyVisibleLinks.length,
    siteCount: new Set(filteredDevices.map((d) => String(d.site_id || d.site || '').trim()).filter(Boolean)).size,
    atRiskCount: filteredDevices.filter((d) => d.status !== 'online' || d.health_status === 'critical' || (d.open_alert_count || 0) > 0).length,
    orphanCount: filteredDevices.filter((d) => !connectedIds.has(d.id)).length,
  }), [connectedIds, filteredDevices, topologyVisibleLinks]);
  const topologyLinkStats = useMemo(() => ({
    up: topologyVisibleLinks.filter((l) => l.operational_state === 'up').length,
    degraded: topologyVisibleLinks.filter((l) => l.operational_state === 'degraded').length,
    down: topologyVisibleLinks.filter((l) => l.operational_state === 'down').length,
    stale: topologyVisibleLinks.filter((l) => l.operational_state === 'stale').length,
  }), [topologyVisibleLinks]);
  const selectedTopologyDevice = useMemo(() => filteredDevices.find((d) => d.id === selectedTopologyDeviceId) || null, [selectedTopologyDeviceId, filteredDevices]);
  const selectedTopologyLink = useMemo(() => topologyVisibleLinks.find((l) => (l.link_key || l.id) === selectedTopologyLinkKey) || null, [selectedTopologyLinkKey, topologyVisibleLinks]);
  const topologyNeighborDevices = useMemo(() => {
    if (!selectedTopologyDeviceId) return [] as Device[];
    const ids = new Set<string>();
    topologyVisibleLinks.forEach((l) => {
      if (l.source_device_id === selectedTopologyDeviceId && l.target_device_id) ids.add(l.target_device_id);
      if (l.target_device_id === selectedTopologyDeviceId && l.source_device_id) ids.add(l.source_device_id);
    });
    return filteredDevices.filter((d) => ids.has(d.id)).sort((a, b) => a.hostname.localeCompare(b.hostname));
  }, [selectedTopologyDeviceId, topologyVisibleLinks, filteredDevices]);
  const topologyOrphanDevices = useMemo(() => filteredDevices.filter((d) => !connectedIds.has(d.id)).sort((a, b) => a.hostname.localeCompare(b.hostname)), [connectedIds, filteredDevices]);
  const topologyPriorityDevices = useMemo(() => [...filteredDevices].sort((a, b) => {
    const score = (d: Device) => (d.status !== 'online' ? 100 : 0) + (d.critical_open_alerts || 0) * 10 + (d.open_alert_count || 0);
    return score(b) - score(a);
  }).slice(0, 5), [filteredDevices]);
  useTopologySelectionSync({
    selectedTopologyDeviceId, setSelectedTopologyDeviceId,
    selectedTopologyLinkKey, setSelectedTopologyLinkKey,
    topologyVisibleDevices, topologyDeviceLinks,
  });
  const handleExportMap = useCallback(async () => {
    const svg = topologyRef.current?.querySelector('svg.topology-graph-svg') as SVGSVGElement | null;
    if (!svg) { showToast('Topology canvas is not ready for export', 'error'); return; }
    showToast('Preparing topology map for export...', 'info');
    let graphRoot: SVGGElement | undefined;
    let exportOverlay: SVGGElement | null = null;
    let cleanupExportEdges: (() => void) | undefined;
    let origTransform: string | null = null;
    const origViewBox = svg.getAttribute('viewBox');
    try {
      await new Promise((r) => setTimeout(r, 500));
      cleanupExportEdges = (svg as SVGSVGElement & { __injectTopologyExportEdges?: () => () => void }).__injectTopologyExportEdges?.();
      const vb = svg.viewBox.baseVal;
      let ex = 0, ey = 0, w = Math.max(1, Math.round(vb.width || svg.clientWidth || 1)), h = Math.max(1, Math.round(vb.height || svg.clientHeight || 1));
      graphRoot = Array.from(svg.children).find((c) => c.tagName.toLowerCase() === 'g') as SVGGElement | undefined;
      origTransform = graphRoot?.getAttribute('transform') || null;
      graphRoot?.removeAttribute('transform');
      try {
        const b = graphRoot?.getBBox?.();
        if (b && b.width > 0 && b.height > 0) {
          ex = Math.floor(b.x - 36); ey = Math.floor(b.y - 36); w = Math.ceil(b.width + 72); h = Math.ceil(b.height + 72);
          svg.setAttribute('viewBox', `${ex} ${ey} ${w} ${h}`);
        }
      } catch { /* fallback */ }
      if (!svg.querySelector('.topology-link-color-legend')) {
        const loadMode = svg.dataset.linkColorMode === 'load';
        const tiers = loadMode ? TOPOLOGY_LINK_LOAD_TIERS : EXPORT_BANDWIDTH_TIERS;
        const makeSvg = (tag: string, attrs: Record<string, string>, text?: string) => {
          const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
          Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
          if (text != null) el.textContent = text;
          return el;
        };
        exportOverlay = makeSvg('g', { class: 'topology-export-overlay', 'pointer-events': 'none' }) as SVGGElement;
        const lg = makeSvg('g', { transform: `translate(${ex + 16}, ${ey + Math.max(16, h - 50)})` });
        lg.appendChild(makeSvg('rect', { x: '0', y: '0', width: String(Math.min(Math.max(390, 76 + tiers.length * 61), w - 32)), height: '34', rx: '10', fill: '#ffffff', 'fill-opacity': '0.94', stroke: '#cbd5e1', 'stroke-opacity': '0.9' }));
        lg.appendChild(makeSvg('text', { x: '12', y: '21', fill: '#475569', 'font-family': 'Segoe UI, Microsoft YaHei, sans-serif', 'font-size': '10', 'font-weight': '700' }, loadMode ? 'Load' : 'Bandwidth'));
        tiers.forEach((tier, i) => {
          const x = 76 + i * 61;
          if (x > w - 50) return;
          lg.appendChild(makeSvg('line', { x1: String(x), y1: '17', x2: String(x + 18), y2: '17', stroke: tier.color, 'stroke-width': tier.label === 'Unknown' ? '2' : '3', 'stroke-linecap': 'round' }));
          lg.appendChild(makeSvg('text', { x: String(x + 23), y: '21', fill: '#475569', 'font-family': 'Segoe UI, Microsoft YaHei, sans-serif', 'font-size': '9', 'font-weight': '600' }, tier.label));
        });
        exportOverlay.appendChild(lg);
        svg.appendChild(exportOverlay);
      }
      const [{ buildTopologyExportFilename, getTopologyExportPixelRatio }, { toPng }] = await Promise.all([ import('../utils/topologyExport'), import('html-to-image'), ]);
      const dataUrl = await toPng(svg as unknown as HTMLElement, {
        backgroundColor: '#ffffff', cacheBust: true, width: w, height: h, canvasWidth: w, canvasHeight: h,
        pixelRatio: getTopologyExportPixelRatio(w, h),
        style: { backgroundColor: '#ffffff', transform: 'scale(1)', transformOrigin: 'top left' },
      });
      const selSite = topologySites.find((s) => s.site_id === topologySiteFilter);
      const siteLabel = topologySiteFilter === 'all' ? (topologySites.length === 1 ? topologySites[0].site_name : 'all-sites') : (selSite?.site_name || topologySiteFilter);
      const a = document.createElement('a');
      a.download = buildTopologyExportFilename(siteLabel, 'png');
      a.href = dataUrl;
      a.click();
      showToast('Topology map exported successfully', 'success');
    } catch (error) {
      console.error('Export error:', error);
      showToast('Failed to export map. Please try again.', 'error');
    } finally {
      exportOverlay?.remove();
      cleanupExportEdges?.();
      if (graphRoot) { origTransform ? graphRoot.setAttribute('transform', origTransform) : graphRoot.removeAttribute('transform'); }
      if (origViewBox) svg.setAttribute('viewBox', origViewBox);
    }
  }, [showToast, topologySiteFilter, topologySites]);
  const handleTriggerDiscovery = useCallback(async () => {
    if (topologyDiscoveryRunning) return;
    setTopologyDiscoveryRunning(true);
    setTopologyDiscoveryDevices([]);
    try {
      const body = topologySiteFilter === 'all' ? { scope: 'full', site_id: '', device_ids: [] } : { scope: 'site', site_id: topologySiteFilter, device_ids: [] };
      const res = await fetch('/api/topology/discover', {
        method: 'POST',
        headers: { ...(authHeaders(true) as Record<string, string>), 'Idempotency-Key': `topology-discovery-${createIdempotencyKey()}` },
        body: JSON.stringify(body),
      });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok || !payload?.run_id) throw new Error(apiErrorMessage(payload, 'topology_discovery_start_failed'));
      const count = Number(payload.device_count || 0);
      setTopologyDiscoveryRunId(String(payload.run_id));
      setTopologyDiscoveryProgress({
        id: String(payload.run_id), status: 'pending', total_devices: count, processed_devices: 0,
        success_devices: 0, failed_devices: 0, running_devices: 0, pending_devices: count, progress_percent: 0,
      });
      showToast(L('拓扑发现任务已启动，将优先按管理 IP 匹配邻居，再使用序列号或主机名。', 'Topology discovery started; neighbors are matched by management IP first, then serial number or hostname.'), 'success');
    } catch (error) {
      setTopologyDiscoveryRunning(false);
      showToast(`${L('拓扑发现启动失败：', 'Failed to start topology discovery: ')}${error instanceof Error ? error.message : L('连接错误', 'connection error')}`, 'error');
    }
  }, [L, showToast, topologyDiscoveryRunning, topologySiteFilter]);
  // Visibility-aware discovery progress polling (pauses when tab is hidden, aborts on unmount)
  useEffect(() => {
    if (!topologyDiscoveryRunId) return;
    let active = true;
    let timer: number | null = null;
    const controller = new AbortController();
    const terminal = new Set(['completed', 'partial', 'failed', 'cancelled']);
    const scheduleNext = () => { if (!active || (typeof document !== 'undefined' && document.hidden)) return; timer = window.setTimeout(poll, 1500); };
    const poll = async () => {
      try {
        const res = await fetch(`/api/topology/discovery-runs/${topologyDiscoveryRunId}?device_limit=500`, { headers: authHeaders(), signal: controller.signal });
        if (!res.ok) throw new Error(`discovery_progress_${res.status}`);
        const payload = await res.json();
        if (!active) return;
        const run = payload?.run as TopologyDiscoveryProgress;
        setTopologyDataError('');
        setTopologyDiscoveryProgress(run);
        setTopologyDiscoveryDevices(Array.isArray(payload?.devices) ? payload.devices : []);
        if (run && terminal.has(run.status)) {
          setTopologyDiscoveryRunning(false);
          setTopologyDiscoveryRunId(null);
          await refreshDevices?.();
          await refreshTopologyData();
          showToast(
            L(
              `拓扑发现${run.status === 'completed' ? '完成' : '结束'}：成功 ${run.success_devices || 0}，部分 ${run.partial_devices || 0}，失败 ${run.failed_devices || 0}`,
              `Topology discovery ${run.status}: ${run.success_devices || 0} succeeded, ${run.partial_devices || 0} partial, ${run.failed_devices || 0} failed`,
            ),
            run.status === 'failed' ? 'error' : (run.status === 'partial' || run.status === 'cancelled' ? 'info' : 'success'),
          );
          return;
        }
      } catch (err) {
        if (active && !controller.signal.aborted) setTopologyDataError(err instanceof Error ? err.message : 'discovery_progress_failed');
      }
      scheduleNext();
    };
    const onVisibility = () => { if (document.hidden) { if (timer != null) { window.clearTimeout(timer); timer = null; } } else if (active && timer === null) void poll(); };
    document.addEventListener('visibilitychange', onVisibility);
    void poll();
    return () => { active = false; controller.abort(); if (timer != null) window.clearTimeout(timer); document.removeEventListener('visibilitychange', onVisibility); };
  }, [L, refreshDevices, refreshTopologyData, showToast, topologyDiscoveryRunId]);
  const handleCancelDiscovery = useCallback(async () => {
    const runId = topologyDiscoveryRunId || topologyDiscoveryProgress?.id;
    if (!runId || !topologyDiscoveryRunning) return;
    const res = await fetch(`/api/topology/discovery-runs/${runId}/cancel`, { method: 'POST', headers: authHeaders() });
    if (!res.ok) showToast(L('取消拓扑发现失败', 'Failed to cancel topology discovery'), 'error');
  }, [L, showToast, topologyDiscoveryProgress?.id, topologyDiscoveryRunId, topologyDiscoveryRunning]);
  const handleRefreshTopologyData = useCallback(async () => {
    try { await refreshTopologyData(); } catch (err) {
      setTopologyDataError(err instanceof Error ? err.message : 'topology_fetch_failed');
      showToast(L('刷新拓扑数据失败', 'Failed to refresh topology data'), 'error');
    }
  }, [L, refreshTopologyData, showToast]);
  const handleConfirmTopologyRelation = useCallback(async (edgeId: string, relationType: string) => {
    const res = await fetch(`/api/topology/graph/edges/${encodeURIComponent(edgeId)}/relation`, {
      method: 'PUT', headers: authHeaders(true), body: JSON.stringify({ relation_type: relationType, tenant_id: 'tenant-default' }),
    });
    const payload = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(apiErrorMessage(payload, 'topology_relation_override_failed'));
    await refreshTopologyData();
    showToast(L('关系已人工确认，自动发现不会覆盖该判断。', 'Relation confirmed; automatic discovery will preserve this decision.'), 'success');
  }, [L, refreshTopologyData, showToast]);
  const loadTopologyHistory = useCallback(async (edgeId: string): Promise<TopologyHistoryItem[]> => {
    const res = await fetch(`/api/topology/graph/history?edge_id=${encodeURIComponent(edgeId)}&limit=50`, { headers: authHeaders() });
    const payload = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(apiErrorMessage(payload, 'topology_history_fetch_failed'));
    return Array.isArray(payload?.items) ? payload.items as TopologyHistoryItem[] : [];
  }, []);
  return {
    topologySearch, setTopologySearch, topologyStatusFilter, setTopologyStatusFilter,
    topologyRoleFilter, setTopologyRoleFilter, topologySiteFilter, setTopologySiteFilter,
    topologyGraphView, setTopologyGraphView, topologyTagFilter, setTopologyTagFilter,
    topologyLinkStatusFilter, setTopologyLinkStatusFilter, topologyProtocolFilter, setTopologyProtocolFilter,
    selectedTopologyDeviceId, setSelectedTopologyDeviceId, selectedTopologyLinkKey, setSelectedTopologyLinkKey,
    topologyDiscoveryRunning, topologyDiscoveryProgress, topologyDiscoveryDevices, topologySites, topologyDataError, topologyRef,
    hideStaleLinks, setHideStaleLinks, hideOrphanDevices, setHideOrphanDevices,
    topologySiteOptions, topologyRoleOptions, topologyTagOptions, topologyTagCandidateDevices,
    topologyVisibleDevices: topologyDisplayDevices, topologyVisibleLinks, topologyDeviceLinks,
    topologyStats, topologyLinkStats, selectedTopologyDevice, selectedTopologyLink,
    topologyNeighborDevices, topologyOrphanDevices, topologyPriorityDevices,
    formatTopologyInterfaceTelemetry,
    handleExportMap, handleTriggerDiscovery, handleCancelDiscovery, handleRefreshTopologyData,
    handleConfirmTopologyRelation, loadTopologyHistory, refreshTopologyData,
  };
};

