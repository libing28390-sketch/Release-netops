import React from 'react';
import { AlertTriangle, ArrowRight, CheckCircle2, Download, EyeOff, GitBranch, GitMerge, Globe, LayoutGrid, List, MapPin, Network, RefreshCw, RotateCcw, Route, Search, SlidersHorizontal, Sparkles, Tag, X } from 'lucide-react';
import type { Device, TagDefinition } from '../types';
import { pickLang } from '../i18n.tsx';
import { ActionButton } from '../components/ui/ActionIconButton';
import { MobileBottomSheet } from '../components/ui/MobileBottomSheet';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import { useIsMobile } from '../hooks/useIsMobile';
import TagConditionPicker, { countTagFilterConditions, EMPTY_TAG_FILTER, hasTagFilterConditions, type TagFilterConfig } from '../components/TagConditionPicker';
import TopologyGraph, { type TopologyImpactHighlight, type TopologyPathHighlight } from '../components/TopologyGraph';
import TopologyUplinkGroups from '../components/TopologyUplinkGroups';
import TopologyDeviceContextMenu from '../components/TopologyDeviceContextMenu';
import TopologyImpactPanel from '../components/TopologyImpactPanel';
import TopologyPathPanel from '../components/TopologyPathPanel';
import PageHero from '../components/PageHero';
import { useTopologyGenerationStatus } from '../hooks/useTopologyGenerationStatus';
import { matchesTopologyTagConditions } from '../hooks/useTopologyVisibleDevices';
import { topologyRoleLabel } from '../domain/topologyRoles';
import {
  consumeTopologyReturnContext,
  saveTopologyReturnContext,
  validateTopologyReturnSelection,
  type TopologyQuickOpResolvedAction,
  type TopologyReturnContext,
  type TopologyReturnTagFilter,
} from '../domain/topologyQuickOps';
import type { TagExpressionGroup } from '../types/tagFilter';
import { buildTopologySiteOverview } from '../utils/topologySiteOverview';
import { excludeServerTopologyDevices, projectManagedTopologyCanvas, type TopologyDeviceScope } from '../utils/topologyDevices';
import { topologyDeviceRole } from '../utils/topologyRoleLayout';

type TopologyStatusFilter = 'all' | 'online' | 'offline' | 'pending';
type TopologyLinkStatusFilter = 'all' | 'up' | 'degraded' | 'down' | 'stale' | 'unknown';
type TopologyProtocolFilter = 'all' | 'lldp';
type TopologyGraphView = 'all' | 'physical' | 'l2' | 'l3' | 'logical' | 'site' | 'external' | 'oob';

interface TopologyStats { nodeCount: number; linkCount: number; siteCount: number; atRiskCount: number; orphanCount: number; }
interface TopologyLinkStats { up: number; degraded: number; down: number; stale: number; }
interface TopologyOperationalTone { badge: string; panel: string; }

const UNMATCHED_REASONS: Record<string, [string, string]> = {
  cli_system_name_not_found_in_cmdb: ['CLI 邻居名称未匹配 CMDB，请核对主机名', 'CLI neighbor name does not match CMDB; check the hostname'],
  cli_system_name_missing: ['CLI 未返回邻居名称，请检查解析模板', 'CLI returned no neighbor name; check the parsing template'],
  reported_management_ip_not_found_in_cmdb: ['上报 IP 尚未确认归属，可能是设备接口地址', 'Reported IP ownership is unverified; it may be an interface address'],
  reported_ip_serial_conflict: ['IP 与序列号冲突', 'IP and serial conflict'],
  conflicting_cmdb_identity_evidence: ['名称与序列号冲突', 'Hostname and serial conflict'],
  multiple_cmdb_identity_candidates: ['匹配到多个 CMDB 设备', 'Multiple CMDB matches'],
};

type CollectionIssueReason = 'auth_failed' | 'timeout' | 'not_configured' | 'unreachable' | 'partial' | 'failed';

const classifyCollectionIssue = (status: string, errCode: string, detail: string): CollectionIssueReason => {
  const token = `${errCode} ${detail}`.toLowerCase();
  if (/authentication|auth(?:entication)?[_ -]?failed/.test(token)) return 'auth_failed';
  if (/timeout|timed[ _-]?out/.test(token)) return 'timeout';
  if (status === 'not_configured' || /not[_ -]?configured|credentials[_ -]?incomplete|credential/.test(token)) return 'not_configured';
  if (/unreachable|connection[_ -]?(?:refused|failed|reset)|closed/.test(token)) return 'unreachable';
  if (status === 'partial') return 'partial';
  return 'failed';
};

const formatCollectionIssueLabel = (protocol: 'snmp' | 'ssh' | 'topology', reason: CollectionIssueReason, lang: string) => {
  const L = <T,>(zh: T, en: T) => pickLang(lang, zh, en);
  const name = protocol === 'snmp' ? 'SNMP' : protocol === 'ssh' ? 'SSH' : L('拓扑采集', 'Topology collection');
  switch (reason) {
    case 'auth_failed': return `${name} ${L('认证失败', 'authentication failed')}`;
    case 'timeout': return `${name} ${L('超时', 'timed out')}`;
    case 'not_configured': return `${name} ${L('未配置', 'not configured')}`;
    case 'unreachable': return `${name} ${L('连接失败', 'connection failed')}`;
    case 'partial': return `${name} ${L('部分失败', 'partially failed')}`;
    default: return `${name} ${L('采集失败', 'collection failed')}`;
  }
};

const getCollectionIssues = (device: Device, lang: string) => {
  const pr = device.topology_collection_protocol_results || {};
  const devStatus = String(device.topology_collection_status || '').toLowerCase();
  const code = String(device.topology_collection_error_code || '');
  const msg = String(device.topology_collection_error_message || '');
  const issues: Array<{
    protocol: 'snmp' | 'ssh' | 'topology';
    status: string;
    reason: CollectionIssueReason;
    errorCode: string;
    label: string;
  }> = [];
  (['snmp', 'ssh'] as const).forEach((p) => {
    const r = pr[p] as ({ status?: string; detail?: string; error_code?: string } | undefined);
    const s = String(r?.status || '').toLowerCase();
    if (['failed', 'partial', 'error', 'not_configured'].includes(s)) {
      const protocolErrorCode = String(r?.error_code || '');
      const protocolDetail = String(r?.detail || '');
      const hasProtocolSpecificInfo = Boolean(protocolErrorCode || protocolDetail);
      const reason = classifyCollectionIssue(
        s,
        hasProtocolSpecificInfo ? protocolErrorCode : code,
        hasProtocolSpecificInfo ? protocolDetail : msg,
      );
      issues.push({
        protocol: p,
        status: s,
        reason,
        errorCode: protocolErrorCode,
        label: formatCollectionIssueLabel(p, reason, lang),
      });
    }
  });
  if (!issues.length && ['failed', 'partial', 'not_configured'].includes(devStatus)) {
    const reason = classifyCollectionIssue(devStatus, code, msg);
    issues.push({
      protocol: 'topology',
      status: devStatus,
      reason,
      errorCode: code,
      label: formatCollectionIssueLabel('topology', reason, lang),
    });
  }
  return issues;
};

interface TopologyDecoratedLinkLike {
  id?: string; link_key?: string; source_device_id: string; target_device_id: string;
  source_port?: string; target_port?: string; source_hostname?: string; source_hostname_resolved?: string;
  target_hostname?: string; target_hostname_resolved?: string; source_interface_snapshot?: unknown; target_interface_snapshot?: unknown;
  inferred?: boolean; operational_state?: 'up' | 'degraded' | 'down' | 'stale' | 'unknown'; operational_summary?: string;
  last_seen?: string; evidence_sources: string[]; evidence_count?: number; relation_type?: string; semantic_relation?: string;
  confidence?: number; semantic_confidence?: number; is_manual?: number | boolean; manual_confirmed?: number | boolean; reverse_confirmed?: boolean;
  identity_warnings?: Array<{ code: string; reported_name: string; cmdb_hostname: string; target_device_id: string }>;
  link_kind?: string; aggregation_protocol?: string; member_count?: number; active_member_count?: number; aggregation_bandwidth_mbps?: number | null;
  members?: Array<{ source?: { name?: string; speed_mbps?: number; up?: boolean }; target?: { name?: string; speed_mbps?: number; up?: boolean } }>;
}

const SELECT_CLS = 'h-9 py-0 leading-normal rounded-xl border border-gray-200/80 dark:border-zinc-700 bg-gray-50 dark:bg-zinc-800 px-2.5 text-xs outline-none text-gray-700 dark:text-zinc-200 cursor-pointer';

const serializeTagFilterForReturn = (filter: TagFilterConfig): TopologyReturnTagFilter | null => {
  const groups: TopologyReturnTagFilter['groups'] = [];
  const collectExpr = (expr: TagExpressionGroup | undefined, depth = 0) => {
    if (!expr || depth > 8) return;
    const op = expr.negated ? 'not' : (expr.operator === 'or' ? 'or' : 'and');
    if (Array.isArray(expr.tag_ids) && expr.tag_ids.length > 0) {
      groups.push({
        operator: op,
        conditions: expr.tag_ids.map((id) => ({ key: 'tag_id', operator: op, value: String(id) })),
      });
    }
    if (Array.isArray(expr.groups)) {
      expr.groups.forEach((child) => collectExpr(child, depth + 1));
    }
  };
  collectExpr(filter?.expression);
  if (groups.length === 0 && Array.isArray(filter?.groups) && filter.groups.length > 0) {
    filter.groups.forEach((g) => {
      if (Array.isArray(g.tag_ids) && g.tag_ids.length > 0) {
        const op = g.operator || 'and';
        groups.push({
          operator: op,
          conditions: g.tag_ids.map((id) => ({ key: 'tag_id', operator: op, value: String(id) })),
        });
      }
    });
  }
  if (Array.isArray(filter?.exclude_tag_ids) && filter.exclude_tag_ids.length > 0) {
    groups.push({
      id: 'exclude',
      operator: 'not',
      conditions: filter.exclude_tag_ids.map((id) => ({ key: 'tag_id', operator: 'not', value: String(id) })),
    });
  }
  return groups.length > 0 ? { groups } : null;
};

const deserializeTagFilterFromReturn = (saved: TopologyReturnTagFilter | null | undefined): TagFilterConfig | null => {
  if (!saved || !Array.isArray(saved.groups) || saved.groups.length === 0) return null;
  const childGroups: TagExpressionGroup[] = [];
  const legacyGroups: TagFilterConfig['groups'] = [];
  const excludeTagIds: string[] = [];
  for (const group of saved.groups) {
    const tagIds = (group.conditions || [])
      .map((c) => String(c.value || '').trim())
      .filter(Boolean);
    if (tagIds.length === 0) continue;
    const rawOp = String(group.operator || 'and').toLowerCase();
    if (group.id === 'exclude') {
      excludeTagIds.push(...tagIds);
      continue;
    }
    const negated = rawOp === 'not';
    const op: 'and' | 'or' = rawOp === 'or' ? 'or' : 'and';
    childGroups.push({ operator: op, negated, tag_ids: tagIds, groups: [] });
    legacyGroups.push({ operator: negated ? 'not' : op, tag_ids: tagIds });
  }
  if (childGroups.length === 0 && excludeTagIds.length === 0) return null;
  const expression: TagExpressionGroup =
    childGroups.length === 1 && excludeTagIds.length === 0
      ? childGroups[0]
      : { operator: 'and', negated: false, tag_ids: [], groups: childGroups };
  return {
    expression,
    groups: legacyGroups,
    exclude_tag_ids: Array.from(new Set(excludeTagIds)),
  };
};

const shouldDefaultGroupedPresentation = (devices: Device[]): boolean => {
  let wiredCount = 0;
  let accessCount = 0;
  for (const device of devices) {
    const role = topologyDeviceRole(device);
    if (role !== 'wireless_ap' && role !== 'wireless_controller' && role !== 'wireless') {
      wiredCount += 1;
    }
    if (role === 'access' || role === 'switch') {
      accessCount += 1;
    }
  }
  return wiredCount > 20 || accessCount > 12;
};

const TopologySiteOverview: React.FC<{
  language: string; sites: any[]; devices: Device[]; links: TopologyDecoratedLinkLike[]; onSelectSite: (siteId: string) => void;
}> = ({ language, sites, devices, links, onSelectSite }) => {
  const L = <T,>(zh: T, en: T) => pickLang(language, zh, en);
  const overview = React.useMemo(() => buildTopologySiteOverview(sites, devices, links, L('未分配站点', 'Unassigned site')), [devices, language, links, sites]);
  const gridCols = overview.sites.length === 1 ? 'mx-auto max-w-2xl' : overview.sites.length === 2 ? 'md:grid-cols-2' : 'md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4';
  return (
    <div className="h-full overflow-auto bg-slate-50/70 p-4 sm:p-5 dark:bg-zinc-950/60">
      <div className="mx-auto w-full max-w-[1800px]">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-bold text-slate-800 dark:text-zinc-100"><LayoutGrid size={14} className="text-sky-600 dark:text-sky-400" />{L('站点总览', 'Site overview')}</div>
          <span className="rounded-full border border-sky-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-sky-700 dark:border-sky-900/60 dark:bg-zinc-900 dark:text-sky-300">
            {overview.sites.length} {L('个站点', 'sites')} · {overview.connections.length} {L('组跨站连接', 'cross-site paths')}
          </span>
        </div>
        {overview.sites.length === 0 ? (
          <div className="mt-6 rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center text-sm text-slate-500 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-400">
            {L('暂无可用站点数据，请先刷新拓扑发现。', 'No site data is available. Run topology discovery first.')}
          </div>
        ) : (
          <div className={`mt-4 grid w-full grid-cols-1 gap-4 ${gridCols}`}>
            {overview.sites.map((site) => {
              const attention = site.offlineCount + site.staleCount + site.orphanCount;
              const healthy = attention === 0;
              return (
                <button key={site.id} type="button" onClick={() => onSelectSite(site.id === 'unassigned' ? 'all' : site.id)}
                  className="group rounded-2xl border border-slate-200 bg-white p-4 text-left shadow-sm transition-all hover:-translate-y-0.5 hover:border-sky-300 hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2 cursor-pointer dark:border-zinc-800 dark:bg-zinc-900 dark:hover:border-sky-500/60">
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${healthy ? 'bg-emerald-50 text-emerald-600 dark:bg-emerald-950/40 dark:text-emerald-400' : 'bg-amber-50 text-amber-600 dark:bg-amber-950/40 dark:text-amber-400'}`}><MapPin size={16} /></span>
                      <div className="min-w-0 truncate text-sm font-extrabold text-slate-900 dark:text-zinc-100">{site.name}</div>
                    </div>
                    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-[10px] font-bold ${healthy ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300' : 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300'}`}>
                      <span className={`h-1.5 w-1.5 rounded-full ${healthy ? 'bg-emerald-500' : 'bg-amber-500'}`} />
                      {healthy ? L('运行正常', 'Healthy') : `${attention} ${L('项需关注', 'need attention')}`}
                    </span>
                  </div>
                  <div className="mt-4 grid grid-cols-2 divide-x divide-slate-100 border-t border-slate-100 pt-3 dark:divide-zinc-800 dark:border-zinc-800">
                    <span className="pr-3"><b className="block text-xl font-extrabold tabular-nums text-slate-900 dark:text-zinc-100">{site.deviceCount}</b><small className="text-[11px] font-semibold text-slate-400 dark:text-zinc-400">{L('设备', 'Devices')}</small></span>
                    <span className="pl-3"><b className="block text-xl font-extrabold tabular-nums text-slate-900 dark:text-zinc-100">{site.linkCount}</b><small className="text-[11px] font-semibold text-slate-400 dark:text-zinc-400">{L('链路', 'Links')}</small></span>
                  </div>
                  <div className="mt-3 flex items-center justify-between border-t border-slate-100 pt-2.5 text-xs font-bold text-sky-700 dark:border-zinc-800 dark:text-sky-400">
                    <span>{L('查看站点拓扑', 'View site topology')}</span>
                    <ArrowRight size={14} className="transition-transform group-hover:translate-x-1" />
                  </div>
                </button>
              );
            })}
          </div>
        )}
        {overview.connections.length > 0 && (
          <div className="mt-6 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
            <div className="flex items-center gap-2 text-sm font-extrabold text-slate-900 dark:text-zinc-100"><GitMerge size={16} className="text-sky-600 dark:text-sky-400" />{L('跨站连接摘要', 'Cross-site connections')}</div>
            <div className="mt-3 grid gap-2 md:grid-cols-2 xl:grid-cols-3">
              {overview.connections.map((c) => (
                <div key={`${c.source}:${c.target}`} className="flex items-center gap-2 rounded-xl border border-slate-100 bg-slate-50/80 px-3 py-2.5 text-xs dark:border-zinc-800 dark:bg-zinc-800/60">
                  <span className="min-w-0 flex-1 truncate font-bold text-slate-700 dark:text-zinc-200">{overview.siteName(c.source)}</span>
                  <span className="shrink-0 rounded-full bg-sky-100 px-2 py-0.5 text-[10px] font-extrabold text-sky-700 dark:bg-sky-950/60 dark:text-sky-300">{c.count} {L('条', 'links')}</span>
                  <ArrowRight size={13} className={c.down ? 'text-amber-500' : 'text-slate-300 dark:text-zinc-600'} />
                  <span className="min-w-0 flex-1 truncate text-right font-bold text-slate-700 dark:text-zinc-200">{overview.siteName(c.target)}</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

interface TopologyPageProps {
  language: string;
  userRole?: string | null;
  userIdentity?: string | null;
  authRevisionKey?: string;
  hasModule?: (moduleKey: string) => boolean;
  onNavigateQuickOp?: (path: string, options?: { openInNewTab?: boolean; state?: unknown }) => void;
  onShowToast?: (message: string, type?: 'success' | 'error' | 'info') => void;
  topologyDiscoveryRunning: boolean;
  topologyDiscoveryProgress: {
    id: string; status: string; total_devices: number; processed_devices: number; success_devices: number;
    partial_devices?: number; failed_devices: number; skipped_devices?: number; cancelled_devices?: number;
    running_devices?: number; pending_devices?: number;
    progress_percent: number; completed_at?: string | null; last_error_code?: string;
    summary?: { skipped_devices?: number; cancelled_devices?: number; partial_devices?: number; [key: string]: unknown };
  } | null;
  topologyDiscoveryDevices: any[];
  topologyDiscoveryDevicePagination?: {
    limit: number;
    offset: number;
    total: number;
    has_more: boolean;
    loaded?: number;
  } | null;
  topologyDiscoveryHasMoreDevices?: boolean;
  topologyDiscoveryLoadingMore?: boolean;
  topologyDiscoveryLoadMoreError?: string;
  loadMoreTopologyDiscoveryDevices?: () => Promise<boolean> | Promise<void> | void;
  topologyDataTruncated?: boolean;
  topologyTruncationInfo?: {
    linksTruncated: boolean;
    linksLimit: number | null;
    graphTruncated: boolean;
    graphLimit: number | null;
  } | null;
  topologySites: any[];
  topologyDataError: string;
  topologyStats: TopologyStats;
  topologyLinkStats: TopologyLinkStats;
  topologySearch: string;
  topologySiteFilter: string;
  topologyGraphView: TopologyGraphView;
  topologyTagFilter: TagFilterConfig;
  topologyRoleFilter: string;
  topologyStatusFilter: TopologyStatusFilter;
  topologyLinkStatusFilter: TopologyLinkStatusFilter;
  topologyProtocolFilter: TopologyProtocolFilter;
  topologySiteOptions: Array<{ id: string; name: string }>;
  topologyTagOptions: TagDefinition[];
  topologyTagCandidateDevices: Device[];
  topologyRoleOptions: string[];
  topologyVisibleDevices: Device[];
  topologyVisibleLinks: TopologyDecoratedLinkLike[];
  selectedTopologyDeviceId: string | null;
  selectedTopologyLinkKey: string | null;
  selectedTopologyDevice: Device | null;
  selectedTopologyLink: TopologyDecoratedLinkLike | null;
  topologyNeighborDevices: Device[];
  topologyDeviceLinks: TopologyDecoratedLinkLike[];
  topologyPriorityDevices: Device[];
  topologyOrphanDevices: Device[];
  topologyCanvasRef: React.RefObject<HTMLDivElement | null>;
  onRefreshTopologyData: () => void;
  onTriggerDiscovery: () => void;
  onCancelDiscovery: () => void;
  onExportMap: () => void;
  onTopologySearchChange: (value: string) => void;
  onTopologySiteFilterChange: (value: string) => void;
  onTopologyGraphViewChange: (value: TopologyGraphView) => void;
  onTopologyTagFilterChange: (value: TagFilterConfig) => void;
  onTopologyRoleFilterChange: (value: string) => void;
  onTopologyStatusFilterChange: (value: TopologyStatusFilter) => void;
  onTopologyLinkStatusFilterChange: (value: TopologyLinkStatusFilter) => void;
  onTopologyProtocolFilterChange: (value: TopologyProtocolFilter) => void;
  onSelectTopologyDevice: (deviceId: string | null) => void;
  onSelectTopologyLink: (linkKey: string | null) => void;
  onConfirmTopologyRelation: (edgeId: string, relationType: string) => Promise<void>;
  loadTopologyHistory: (edgeId: string) => Promise<Array<{ id: string; entity_type: string; entity_id: string; event_type: string; before?: unknown; after?: unknown; source?: string; actor?: string; created_at?: string }>>;
  onOpenWorkspace: (device: Device) => void;
  onOpenDeviceDetail: (device: Device) => void;
  onOpenMonitoring: () => void;
  hideStaleLinks: boolean;
  onHideStaleLinksChange: (value: boolean) => void;
  hideOrphanDevices: boolean;
  onHideOrphanDevicesChange: (value: boolean) => void;
  formatTopologyPort: (value?: string) => string;
  formatTopologyInterfaceTelemetry: (snapshot: unknown) => string;
  formatTopologyLastSeen: (value?: string) => string;
  formatTopologyOperationalState: (value?: string) => string;
  formatTopologyEvidenceLabel: (value?: string) => string;
  getTopologyOperationalTone: (value?: string) => TopologyOperationalTone;
}

const DEFAULT_STANDALONE_HAS_MODULE = (moduleKey: string): boolean => moduleKey === 'cmdb' || moduleKey === 'topology';

const TopologyPage: React.FC<TopologyPageProps> = ({
  language, userRole = 'Viewer', userIdentity, authRevisionKey, hasModule, onNavigateQuickOp, onShowToast,
  topologyDiscoveryRunning, topologyDiscoveryProgress, topologyDiscoveryDevices,
  topologyDiscoveryDevicePagination, topologyDiscoveryHasMoreDevices, topologyDiscoveryLoadingMore, topologyDiscoveryLoadMoreError, loadMoreTopologyDiscoveryDevices,
  topologyDataTruncated, topologyTruncationInfo,
  topologySites, topologyDataError,
  topologyStats, topologyLinkStats, topologySearch, topologySiteFilter, topologyTagFilter, topologyRoleFilter,
  topologyStatusFilter, topologyLinkStatusFilter, topologySiteOptions, topologyTagOptions, topologyTagCandidateDevices,
  topologyRoleOptions, topologyVisibleDevices, topologyVisibleLinks, selectedTopologyDeviceId, selectedTopologyLinkKey,
  selectedTopologyDevice, selectedTopologyLink,
  topologyCanvasRef, onRefreshTopologyData, onTriggerDiscovery, onCancelDiscovery, onExportMap, onTopologySearchChange,
  onTopologySiteFilterChange, onTopologyTagFilterChange, onTopologyRoleFilterChange, onTopologyStatusFilterChange,
  onTopologyLinkStatusFilterChange, onSelectTopologyDevice, onSelectTopologyLink, onOpenWorkspace, onOpenDeviceDetail,
  hideStaleLinks, onHideStaleLinksChange, hideOrphanDevices, onHideOrphanDevicesChange,
}) => {
  const L = <T,>(zh: T, en: T) => pickLang(language, zh, en);
  const isMobile = useIsMobile();
  const effectiveHasModule = hasModule ?? DEFAULT_STANDALONE_HAS_MODULE;
  const hasIpamModule = Boolean(effectiveHasModule('ipam'));
  const [canvasView, setCanvasView] = React.useState<'overview' | 'site'>('overview');
  const [mobileViewMode, setMobileViewMode] = React.useState<'list' | 'canvas'>('list');
  const [mobileDetailDevice, setMobileDetailDevice] = React.useState<Device | null>(null);
  const [sitePresentation, setSitePresentation] = React.useState<'full' | 'grouped'>('full');
  const userSelectedPresentationRef = React.useRef(false);
  const lastAutoSiteKeyRef = React.useRef<string | null>(null);
  const [deviceScope, setDeviceScope] = React.useState<TopologyDeviceScope>('all');
  const [deviceOrder, setDeviceOrder] = React.useState<string[]>([]);
  const [smartDetailMode, setSmartDetailMode] = React.useState(false);
  const [contextMenuState, setContextMenuState] = React.useState<{ device: Device; position: { x: number; y: number } } | null>(null);
  const [returnContextNotice, setReturnContextNotice] = React.useState<string | null>(null);
  const pendingReturnContextRef = React.useRef<TopologyReturnContext | null>(null);
  const [impactPanelOpen, setImpactPanelOpen] = React.useState(false);
  const [impactHighlight, setImpactHighlight] = React.useState<TopologyImpactHighlight | null>(null);
  const [pathPanelOpen, setPathPanelOpen] = React.useState(false);
  const [pathHighlight, setPathHighlight] = React.useState<TopologyPathHighlight | null>(null);
  const [tagPickerOpen, setTagPickerOpen] = React.useState(false);
  const [moreFiltersOpen, setMoreFiltersOpen] = React.useState(false);
  const [dismissedDiscoveryKey, setDismissedDiscoveryKey] = React.useState<string | null>(null);
  const [isCanvasFullscreen, setIsCanvasFullscreen] = React.useState(false);
  const tagPickerRef = React.useRef<HTMLDivElement>(null);
  const moreFiltersRef = React.useRef<HTMLDivElement>(null);
  const [draftTagFilter, setDraftTagFilter] = React.useState<TagFilterConfig>(topologyTagFilter);
  React.useEffect(() => {
    const syncFullscreen = () => {
      setIsCanvasFullscreen(Boolean(document.fullscreenElement && (!topologyCanvasRef.current || document.fullscreenElement === topologyCanvasRef.current)));
    };
    syncFullscreen();
    document.addEventListener('fullscreenchange', syncFullscreen);
    return () => document.removeEventListener('fullscreenchange', syncFullscreen);
  }, [topologyCanvasRef]);
  const handleToggleFullscreen = React.useCallback(() => {
    if (document.fullscreenElement) {
      if (typeof document.exitFullscreen === 'function') {
        void Promise.resolve(document.exitFullscreen()).catch(() => {});
      }
      return;
    }
    const target = topologyCanvasRef.current;
    if (target && typeof target.requestFullscreen === 'function') {
      void Promise.resolve(target.requestFullscreen()).catch(() => {});
    }
  }, [topologyCanvasRef]);
  React.useEffect(() => {
    if (!tagPickerOpen) return;
    const closeTagPicker = () => {
      setDraftTagFilter(topologyTagFilter);
      setTagPickerOpen(false);
    };
    const onDown = (e: MouseEvent) => { if (tagPickerRef.current && !tagPickerRef.current.contains(e.target as Node)) closeTagPicker(); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); closeTagPicker(); } };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey); };
  }, [tagPickerOpen, topologyTagFilter]);
  React.useEffect(() => {
    if (!moreFiltersOpen) return;
    const onDown = (e: MouseEvent) => { if (moreFiltersRef.current && !moreFiltersRef.current.contains(e.target as Node)) setMoreFiltersOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setMoreFiltersOpen(false); } };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey); };
  }, [moreFiltersOpen]);
  const moreFilterCount = (deviceScope !== 'all' ? 1 : 0) + (topologyRoleFilter !== 'all' ? 1 : 0) + (topologyStatusFilter !== 'all' ? 1 : 0) + (topologyLinkStatusFilter !== 'all' ? 1 : 0) + (hideStaleLinks ? 0 : 1) + (hideOrphanDevices ? 1 : 0);
  const handleDeviceOrderChange = React.useCallback((ids: string[]) => {
    setDeviceOrder((cur) => cur.length === ids.length && cur.every((id, i) => id === ids[i]) ? cur : ids);
  }, []);
  const handleNodeClick = React.useCallback((device: Device) => { onSelectTopologyDevice(device.id); onSelectTopologyLink(null); }, [onSelectTopologyDevice, onSelectTopologyLink]);
  const handleClearSelection = React.useCallback(() => { onSelectTopologyDevice(null); onSelectTopologyLink(null); }, [onSelectTopologyDevice, onSelectTopologyLink]);
  const handleLinkClick = React.useCallback((link: TopologyDecoratedLinkLike) => { onSelectTopologyDevice(link.source_device_id); onSelectTopologyLink(link.link_key || link.id || null); }, [onSelectTopologyDevice, onSelectTopologyLink]);
  React.useEffect(() => { setDraftTagFilter(topologyTagFilter); }, [topologyTagFilter]);
  const showUplinkGroups = canvasView === 'site' && sitePresentation === 'grouped';
  const networkScope = React.useMemo(() => excludeServerTopologyDevices(topologyVisibleDevices), [topologyVisibleDevices]);
  const eligibleLinks = React.useMemo(() => topologyVisibleLinks.filter((l) => !networkScope.excludedIds.has(l.source_device_id) && !networkScope.excludedIds.has(l.target_device_id)), [networkScope.excludedIds, topologyVisibleLinks]);
  const { devices: canvasDevices, links: mapLinks } = React.useMemo(() => projectManagedTopologyCanvas(networkScope.devices, eligibleLinks, deviceScope), [deviceScope, eligibleLinks, networkScope.devices]);
  const allowedDeviceIds = React.useMemo(() => new Set(canvasDevices.map((d) => d.id)), [canvasDevices]);
  const handleDeviceContextMenu = React.useCallback((device: Device, position: { x: number; y: number }) => {
    setContextMenuState({ device, position });
  }, []);
  const handleSelectQuickOpAction = React.useCallback((action: TopologyQuickOpResolvedAction, device: Device) => {
    setContextMenuState(null);
    if (action.id === 'neighbors') {
      onSelectTopologyDevice(device.id);
      onSelectTopologyLink(null);
      if (canvasView !== 'site') setCanvasView('site');
      return;
    }
    saveTopologyReturnContext({
      siteFilter: topologySiteFilter,
      searchTerm: topologySearch,
      tagFilter: serializeTagFilterForReturn(topologyTagFilter),
      viewMode: canvasView,
      sitePresentation,
      zoomTransform: null,
      selectedDeviceId: selectedTopologyDeviceId || device.id,
      selectedLinkKey: selectedTopologyLinkKey,
      sourceActionId: action.id,
    }, userIdentity);
    if (onNavigateQuickOp) {
      onNavigateQuickOp(action.target.path, {
        openInNewTab: action.target.openInNewTab,
        state: action.target.navState,
      });
      return;
    }
    if (action.id === 'ssh_terminal') {
      onOpenWorkspace(device);
    } else if (action.id === 'asset_details') {
      onOpenDeviceDetail(device);
    }
  }, [
    canvasView,
    onNavigateQuickOp,
    onOpenDeviceDetail,
    onOpenWorkspace,
    onSelectTopologyDevice,
    onSelectTopologyLink,
    selectedTopologyDeviceId,
    selectedTopologyLinkKey,
    sitePresentation,
    topologySearch,
    topologySiteFilter,
    topologyTagFilter,
    userIdentity,
  ]);
  // PR06: Restore saved return context on mount / user switch
  React.useEffect(() => {
    const restored = consumeTopologyReturnContext(userIdentity);
    if (!restored) return;
    if (restored.siteFilter && restored.siteFilter !== topologySiteFilter) {
      onTopologySiteFilterChange(restored.siteFilter);
    }
    if (restored.searchTerm && restored.searchTerm !== topologySearch) {
      onTopologySearchChange(restored.searchTerm);
    }
    const restoredTagFilter = deserializeTagFilterFromReturn(restored.tagFilter);
    if (restoredTagFilter) {
      onTopologyTagFilterChange(restoredTagFilter);
    }
    if (restored.viewMode === 'site' || restored.siteFilter !== 'all') {
      setCanvasView('site');
    }
    if (restored.sitePresentation === 'grouped' || restored.sitePresentation === 'full') {
      lastAutoSiteKeyRef.current = restored.siteFilter || topologySiteFilter;
      userSelectedPresentationRef.current = true;
      setSitePresentation(restored.sitePresentation);
    }
    pendingReturnContextRef.current = restored;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userIdentity]);
  // PR06: Validate restored target selection against current authorized devices/links
  React.useEffect(() => {
    const pending = pendingReturnContextRef.current;
    if (!pending) return;
    if (!pending.selectedDeviceId && !pending.selectedLinkKey) {
      pendingReturnContextRef.current = null;
      return;
    }
    // Wait until the requested site filter has been applied before validating selection against canvasDevices
    if (pending.siteFilter && topologySiteFilter !== pending.siteFilter) {
      return;
    }
    const availableDeviceIds = canvasDevices.map((d) => d.id);
    const availableLinkKeys = mapLinks.map((l) => l.link_key || l.id || '').filter(Boolean);
    const validated = validateTopologyReturnSelection({
      context: pending,
      availableDeviceIds,
      availableLinkKeys,
      language,
    });
    pendingReturnContextRef.current = null;
    onSelectTopologyDevice(validated.selectedDeviceId);
    onSelectTopologyLink(validated.selectedLinkKey);
    if (validated.notice) {
      setReturnContextNotice(validated.notice.message);
      onShowToast?.(validated.notice.message, 'info');
    }
  }, [canvasDevices, language, mapLinks, onSelectTopologyDevice, onSelectTopologyLink, onShowToast, topologySiteFilter]);
  // PR07/PR08: Clear highlights, overlays, and context menu on site change, auth/license change, or leaving site view
  React.useEffect(() => {
    setContextMenuState(null);
    setImpactPanelOpen(false);
    setImpactHighlight(null);
    setPathPanelOpen(false);
    setPathHighlight(null);
  }, [topologySiteFilter, authRevisionKey, userIdentity]);
  React.useEffect(() => {
    if (canvasView !== 'site') {
      setContextMenuState(null);
      setImpactPanelOpen(false);
      setImpactHighlight(null);
      setPathPanelOpen(false);
      setPathHighlight(null);
    }
  }, [canvasView]);
  const resolvedSelectedDevice = React.useMemo(
    () => selectedTopologyDevice || canvasDevices.find((d) => d.id === selectedTopologyDeviceId) || null,
    [canvasDevices, selectedTopologyDevice, selectedTopologyDeviceId],
  );
  const resolvedSelectedEdgeId = React.useMemo(
    () => selectedTopologyLink?.id || selectedTopologyLinkKey || null,
    [selectedTopologyLink, selectedTopologyLinkKey],
  );
  const handleToggleImpactPanel = React.useCallback(() => {
    setImpactPanelOpen((prev) => {
      const next = !prev;
      if (next) {
        setPathPanelOpen(false);
        setPathHighlight(null);
      } else {
        setImpactHighlight(null);
      }
      return next;
    });
  }, []);
  const handleTogglePathPanel = React.useCallback(() => {
    setPathPanelOpen((prev) => {
      const next = !prev;
      if (next) {
        setImpactPanelOpen(false);
        setImpactHighlight(null);
      } else {
        setPathHighlight(null);
      }
      return next;
    });
  }, []);
  const handleOpenIpLocatorFromPath = React.useCallback(
    (params: { source: string; destination: string; vrf?: string }) => {
      if (!hasIpamModule) return;
      saveTopologyReturnContext({
        siteFilter: topologySiteFilter,
        searchTerm: topologySearch,
        tagFilter: serializeTagFilterForReturn(topologyTagFilter),
        viewMode: canvasView,
        sitePresentation,
        zoomTransform: null,
        selectedDeviceId: selectedTopologyDeviceId,
        selectedLinkKey: selectedTopologyLinkKey,
      }, userIdentity);
      const q = new URLSearchParams();
      if (params.source) q.set('source', params.source);
      if (params.destination) q.set('destination', params.destination);
      if (params.vrf) q.set('vrf', params.vrf);
      const targetPath = q.toString() ? `/assets/diagnose?${q.toString()}` : '/assets/diagnose';
      onNavigateQuickOp?.(targetPath, { openInNewTab: false, state: { source: 'topology' } });
    },
    [
      canvasView,
      hasIpamModule,
      onNavigateQuickOp,
      selectedTopologyDeviceId,
      selectedTopologyLinkKey,
      sitePresentation,
      topologySearch,
      topologySiteFilter,
      topologyTagFilter,
      userIdentity,
    ],
  );
  React.useEffect(() => {
    if (canvasView !== 'site') {
      if (pendingReturnContextRef.current) return;
      lastAutoSiteKeyRef.current = null;
      userSelectedPresentationRef.current = false;
      return;
    }
    const siteKey = topologySiteFilter;
    const pending = pendingReturnContextRef.current;
    if (pending?.sitePresentation && pending.siteFilter && siteKey !== pending.siteFilter) {
      return;
    }
    if (lastAutoSiteKeyRef.current !== siteKey) {
      lastAutoSiteKeyRef.current = siteKey;
      userSelectedPresentationRef.current = false;
      setSitePresentation(shouldDefaultGroupedPresentation(canvasDevices) ? 'grouped' : 'full');
      return;
    }
    if (!userSelectedPresentationRef.current && shouldDefaultGroupedPresentation(canvasDevices)) {
      setSitePresentation('grouped');
    }
  }, [canvasDevices, canvasView, topologySiteFilter]);
  const diagnostics = React.useMemo(() => ({
    collectionFailures: networkScope.devices.map((device) => ({ device, issues: getCollectionIssues(device, language) })).filter((i) => i.issues.length > 0),
    unmatchedNeighbors: networkScope.devices.filter((d) => Boolean(d.is_unmanaged)),
  }), [language, networkScope.devices]);
  // Dismiss only this exact language-invariant set of issues. Polling can reorder the same devices.
  const [dismissedDiagnostics, setDismissedDiagnostics] = React.useState<string | null>(null);
  const diagnosticsKey = React.useMemo(() => {
    const { collectionFailures, unmatchedNeighbors } = diagnostics;
    if (!collectionFailures.length && !unmatchedNeighbors.length) return null;
    const keys = [
      ...collectionFailures.map(({ device, issues }) => JSON.stringify([
        'collection',
        device.id,
        String(device.topology_collection_status || '').toLowerCase(),
        String(device.topology_collection_error_code || ''),
        issues.map(({ protocol, status, reason, errorCode }) => [protocol, status, reason, errorCode]),
      ])),
      ...unmatchedNeighbors.map((device) => JSON.stringify([
        'unmatched',
        device.id,
        String(device.topology_match_reason_code || ''),
      ])),
    ];
    return JSON.stringify([topologyDiscoveryProgress?.id ?? null, keys.sort()]);
  }, [diagnostics, topologyDiscoveryProgress?.id]);
  React.useEffect(() => {
    if (dismissedDiagnostics !== null && dismissedDiagnostics !== diagnosticsKey) setDismissedDiagnostics(null);
  }, [diagnosticsKey, dismissedDiagnostics]);
  const canvasStats = React.useMemo(() => {
    const connected = new Set<string>();
    mapLinks.forEach((l) => { if (l.source_device_id) connected.add(l.source_device_id); if (l.target_device_id) connected.add(l.target_device_id); });
    const physicalCount = mapLinks.filter((l) => { const r = String(l.relation_type || '').toUpperCase(); return !r || r === 'PHYSICAL'; }).length;
    return {
      ...topologyStats,
      nodeCount: canvasDevices.length, linkCount: physicalCount,
      siteCount: new Set(canvasDevices.map((d) => String(d.site_id || d.site || '').trim()).filter(Boolean)).size,
      atRiskCount: canvasDevices.filter((d) => d.status !== 'online' || d.health_status === 'critical' || (d.open_alert_count || 0) > 0).length,
      orphanCount: canvasDevices.filter((d) => !connected.has(d.id)).length,
    };
  }, [canvasDevices, mapLinks, topologyStats]);
  const canvasLinkStats = React.useMemo(() => ({
    up: mapLinks.filter((l) => l.operational_state === 'up').length,
    degraded: mapLinks.filter((l) => l.operational_state === 'degraded').length,
    down: mapLinks.filter((l) => l.operational_state === 'down').length,
    stale: mapLinks.filter((l) => l.operational_state === 'stale').length,
  }), [mapLinks]);
  const displayedLinkStats = deviceScope === 'all' ? topologyLinkStats : canvasLinkStats;
  const terminalStatus = topologyDiscoveryProgress && ['completed', 'partial', 'failed', 'cancelled'].includes(topologyDiscoveryProgress.status)
    ? `${topologyDiscoveryProgress.id}:${topologyDiscoveryProgress.status}` : undefined;
  const discoveryIsTerminal = Boolean(terminalStatus);
  const discoveryPct = Math.max(0, Math.min(discoveryIsTerminal ? 100 : 99, Number(topologyDiscoveryProgress?.progress_percent || 0)));
  const discoveryFailedCount = Number(topologyDiscoveryProgress?.failed_devices || 0);
  const discoveryPartialCount = Number(topologyDiscoveryProgress?.partial_devices || 0);
  const discoverySkippedCount = Number(
    topologyDiscoveryProgress?.skipped_devices ?? topologyDiscoveryProgress?.summary?.skipped_devices ?? 0,
  );
  const discoveryCancelledCount = Number(
    topologyDiscoveryProgress?.cancelled_devices ?? topologyDiscoveryProgress?.summary?.cancelled_devices ?? 0,
  );
  const taskAnomalyCount = discoveryFailedCount + discoveryPartialCount + discoverySkippedCount + discoveryCancelledCount;
  const discoveryAnomalies = React.useMemo(
    () => topologyDiscoveryDevices.filter((i: any) =>
      ['failed', 'partial', 'cancelled', 'skipped'].includes(String(i?.status || '').toLowerCase())
      || Boolean(i?.error_code || i?.error_message),
    ),
    [topologyDiscoveryDevices],
  );
  const hasDiscoveryAnomalies = taskAnomalyCount > 0 || discoveryAnomalies.length > 0;
  const hasMoreDiscoveryDevices = Boolean(topologyDiscoveryHasMoreDevices || topologyDiscoveryDevicePagination?.has_more);
  const loadedDiscoveryDeviceCount = topologyDiscoveryDevicePagination?.loaded ?? topologyDiscoveryDevices.length;
  const totalReportedAnomalies = Math.max(taskAnomalyCount, discoveryAnomalies.length);
  const isDataTruncated = Boolean(
    topologyDataTruncated || topologyTruncationInfo?.linksTruncated || topologyTruncationInfo?.graphTruncated,
  );
  const truncationDetails = React.useMemo(() => {
    const parts: string[] = [];
    if (topologyTruncationInfo?.linksTruncated) {
      parts.push(
        topologyTruncationInfo.linksLimit
          ? L(`链路上限 ${topologyTruncationInfo.linksLimit}`, `links limit ${topologyTruncationInfo.linksLimit}`)
          : L('链路已截断', 'links truncated'),
      );
    }
    if (topologyTruncationInfo?.graphTruncated) {
      parts.push(
        topologyTruncationInfo.graphLimit
          ? L(`拓扑图上限 ${topologyTruncationInfo.graphLimit}`, `graph limit ${topologyTruncationInfo.graphLimit}`)
          : L('拓扑图已截断', 'graph truncated'),
      );
    }
    return parts.join(L('、', ', '));
  }, [language, topologyTruncationInfo]);
  const discoveryDeviceStatusLabel = (status: unknown) => {
    switch (String(status || '').toLowerCase()) {
      case 'failed': return L('失败', 'Failed');
      case 'partial': return L('部分失败', 'Partial');
      case 'skipped': return L('跳过', 'Skipped');
      case 'cancelled': return L('已取消', 'Cancelled');
      default: return L('异常', 'Anomaly');
    }
  };
  const { refresh: refreshGenerationStatus } = useTopologyGenerationStatus(terminalStatus);
  const tagPreviewCount = React.useMemo(() => hasTagFilterConditions(draftTagFilter) ? topologyTagCandidateDevices.filter((d) => matchesTopologyTagConditions(d, draftTagFilter)).length : 0, [draftTagFilter, topologyTagCandidateDevices]);
  const tagCount = countTagFilterConditions(topologyTagFilter);
  const discoveryTitle = topologyDiscoveryProgress
    ? (!discoveryIsTerminal ? L('拓扑发现任务执行中', 'Topology discovery in progress')
      : topologyDiscoveryProgress.status === 'completed' ? L('拓扑发现已完成', 'Topology discovery completed')
        : topologyDiscoveryProgress.status === 'partial' ? L('拓扑发现完成，有异常', 'Topology discovery completed with anomalies')
          : topologyDiscoveryProgress.status === 'cancelled' ? L('拓扑发现已取消', 'Topology discovery cancelled')
            : L('拓扑发现失败', 'Topology discovery failed'))
    : '';
  return (
    <div className="topology-page-shell h-full flex flex-col overflow-hidden">
      <PageHero
        icon={Network}
        title={L('网络拓扑', 'Network Topology')}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={() => { void onRefreshTopologyData(); void refreshGenerationStatus(); }}
              title={L('手动重新加载当前拓扑数据', 'Reload the current topology data')}
              className="flex h-9 items-center gap-1.5 px-3 rounded-xl text-xs font-semibold border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200 dark:hover:bg-zinc-700 transition-all cursor-pointer">
              <RefreshCw size={13} />{L('刷新拓扑', 'Refresh Map')}
            </button>
            <button type="button" onClick={onTriggerDiscovery} disabled={topologyDiscoveryRunning}
              className="flex h-9 items-center gap-1.5 px-3 rounded-xl text-xs font-semibold bg-blue-600 text-white hover:bg-blue-700 shadow-2xs transition-all cursor-pointer disabled:opacity-60">
              <RotateCcw size={13} className={topologyDiscoveryRunning ? 'animate-spin' : ''} />
              {topologyDiscoveryRunning ? L('发现中...', 'Discovering...') : L('刷新发现', 'Refresh Discovery')}
            </button>
            {topologyDiscoveryRunning && (
              <button type="button" onClick={onCancelDiscovery} className="flex h-9 items-center gap-1.5 px-3 rounded-xl text-xs font-semibold border border-rose-200 bg-rose-50 text-rose-700 hover:bg-rose-100 dark:border-rose-900/60 dark:bg-rose-950/40 dark:text-rose-300 dark:hover:bg-rose-950/60 transition-all cursor-pointer">
                {L('取消任务', 'Cancel Run')}
              </button>
            )}
            <ActionButton type="button" icon={Download} variant="accent" onClick={onExportMap}>
              {showUplinkGroups ? L('导出完整拓扑图', 'Export Full Map') : L('导出拓扑图', 'Export Map')}
            </ActionButton>
          </div>
        }
      />
      <div className="ops-page-scroll flex-1 min-h-0 overflow-hidden flex flex-col gap-2 p-2.5">
        {topologyDataError && (
          <div className="shrink-0 rounded-2xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/40 dark:text-amber-300">
            {L('拓扑数据刷新异常：', 'Topology data refresh warning: ')}{topologyDataError}
          </div>
        )}
        {returnContextNotice && (
          <div
            data-testid="topology-return-context-notice"
            role="status"
            className="shrink-0 flex items-center justify-between gap-2 rounded-2xl border border-sky-200 bg-sky-50/90 px-3.5 py-2 text-xs text-sky-900 dark:border-sky-900/60 dark:bg-sky-950/40 dark:text-sky-200"
          >
            <span>{returnContextNotice}</span>
            <button
              type="button"
              onClick={() => setReturnContextNotice(null)}
              aria-label={L('关闭返回状态提示', 'Dismiss return context notice')}
              className="rounded-md p-0.5 text-sky-600 hover:bg-sky-100 dark:text-sky-300 dark:hover:bg-sky-900/50 cursor-pointer"
            >
              <X size={14} />
            </button>
          </div>
        )}
        {isDataTruncated && (
          <div
            data-testid="topology-truncation-banner"
            role="status"
            className="shrink-0 flex items-start gap-2 rounded-2xl border border-amber-300/90 bg-amber-50/90 px-3.5 py-2.5 text-xs text-amber-900 dark:border-amber-800/80 dark:bg-amber-950/40 dark:text-amber-200"
          >
            <AlertTriangle size={15} className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <span className="font-bold">{L('拓扑数据已截断（非完整结果）：', 'Topology data truncated (incomplete result): ')}</span>
              <span>
                {L(
                  '当前返回结果已触及接口上限，画面仅展示部分设备或链路，请按站点或条件缩小筛选范围以查看完整拓扑。',
                  'The query reached the API limit, so only partial devices or links are shown. Filter by site or narrow the scope to view the complete topology.',
                )}
              </span>
              {truncationDetails && (
                <span className="ml-1 font-mono text-[11px] opacity-80">({truncationDetails})</span>
              )}
            </div>
          </div>
        )}
        {topologyDiscoveryProgress && dismissedDiscoveryKey !== terminalStatus && (
          discoveryIsTerminal && !hasDiscoveryAnomalies && topologyDiscoveryProgress.status === 'completed' ? (
            <div data-testid="topology-discovery-compact-banner" className="shrink-0 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-200/80 border-l-4 border-l-emerald-500 bg-emerald-50/70 px-3 py-1.5 text-xs shadow-2xs dark:border-emerald-900/60 dark:border-l-emerald-500 dark:bg-emerald-950/30">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 min-w-0">
                <CheckCircle2 size={14} className="shrink-0 text-emerald-600 dark:text-emerald-400" />
                <span className="font-bold text-gray-900 dark:text-white">{discoveryTitle}</span>
                <span className="font-mono text-[11px] text-gray-500 dark:text-zinc-400">
                  {topologyDiscoveryProgress.processed_devices}/{topologyDiscoveryProgress.total_devices}
                  {' · '}{L('成功', 'Succeeded')} {topologyDiscoveryProgress.success_devices || 0}
                  {' · '}{L('部分', 'Partial')} {discoveryPartialCount}
                  {' · '}{L('失败', 'Failed')} {discoveryFailedCount}
                </span>
                <span className="text-[11px] text-emerald-700 dark:text-emerald-400">{L('本轮没有采集异常。', 'No collection anomalies in this run.')}</span>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <span className="font-mono text-xs font-extrabold tabular-nums text-emerald-700 dark:text-emerald-400">{discoveryPct}%</span>
                <button type="button" onClick={() => setDismissedDiscoveryKey(terminalStatus ?? null)} aria-label={L('收起发现完成提示', 'Dismiss discovery summary')} className="rounded-md p-0.5 text-gray-400 hover:bg-emerald-100 hover:text-gray-700 dark:hover:bg-emerald-900/50 dark:hover:text-zinc-200 cursor-pointer">
                  <X size={14} />
                </button>
              </div>
            </div>
          ) : (
            <div className={`shrink-0 bg-white dark:bg-zinc-900/90 border border-gray-200/70 dark:border-zinc-800/80 rounded-2xl p-4 shadow-2xs border-l-4 ${topologyDiscoveryProgress.status === 'failed' ? 'border-l-rose-500' : (topologyDiscoveryProgress.status === 'partial' || hasDiscoveryAnomalies) ? 'border-l-amber-500' : 'border-l-blue-500'}`}>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h3 className="text-sm font-bold text-gray-900 dark:text-white">{discoveryTitle}</h3>
                  <p className="mt-0.5 text-xs text-gray-500 dark:text-zinc-400 font-mono">
                    {topologyDiscoveryProgress.status} · {topologyDiscoveryProgress.processed_devices}/{topologyDiscoveryProgress.total_devices}
                    {' · '}{L('成功', 'Succeeded')} {topologyDiscoveryProgress.success_devices || 0}
                    {' · '}{L('部分', 'Partial')} {discoveryPartialCount}
                    {' · '}{L('失败', 'Failed')} {discoveryFailedCount}
                    {discoverySkippedCount > 0 && <>{' · '}{L('跳过', 'Skipped')} {discoverySkippedCount}</>}
                    {discoveryCancelledCount > 0 && <>{' · '}{L('取消', 'Cancelled')} {discoveryCancelledCount}</>}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-lg font-extrabold tabular-nums text-blue-600 dark:text-blue-400 font-mono">{discoveryPct}%</span>
                  {terminalStatus && (
                    <button type="button" onClick={() => setDismissedDiscoveryKey(terminalStatus)}
                      aria-label={L('关闭发现结果提示', 'Dismiss discovery result')}
                      className="rounded-md p-1 text-gray-500 hover:bg-gray-100 dark:text-zinc-400 dark:hover:bg-zinc-800 cursor-pointer">
                      <X size={16} />
                    </button>
                  )}
                </div>
              </div>
              <div className="mt-2.5 h-1.5 overflow-hidden rounded-full bg-gray-100 dark:bg-zinc-800">
                <div className="h-full rounded-full bg-blue-600 transition-all duration-300" style={{ width: `${discoveryPct}%` }} />
              </div>
              {(hasDiscoveryAnomalies || hasMoreDiscoveryDevices || Boolean(topologyDiscoveryLoadMoreError)) && (
                <details data-testid="topology-discovery-anomalies-details" className="mt-2.5 text-[11px] text-slate-600 dark:text-zinc-300">
                  <summary className="w-fit cursor-pointer font-semibold hover:text-slate-900 dark:hover:text-white">
                    {hasMoreDiscoveryDevices || totalReportedAnomalies > discoveryAnomalies.length
                      ? L(
                          `查看发现异常明细（已加载 ${discoveryAnomalies.length} / 任务异常 ${totalReportedAnomalies}）`,
                          `Show discovery anomalies (loaded ${discoveryAnomalies.length} of ${totalReportedAnomalies})`,
                        )
                      : L(`查看发现异常明细 (${totalReportedAnomalies})`, `Show discovery anomalies (${totalReportedAnomalies})`)}
                  </summary>
                  <div className="mt-2 space-y-2">
                    {discoveryAnomalies.length > 0 ? (
                      <ul className="max-h-48 space-y-1 overflow-y-auto pr-1">
                        {discoveryAnomalies.map((item: any, idx: number) => (
                          <li key={String(item.device_id || item.id || idx)} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px]">
                            <span className="font-semibold text-slate-800 dark:text-zinc-100">{item.hostname || item.ip_address || item.device_id}</span>
                            {item.ip_address && item.ip_address !== item.hostname && <span className="font-mono text-slate-400 dark:text-zinc-400">({item.ip_address})</span>}
                            <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800 dark:bg-amber-950/60 dark:text-amber-300">{discoveryDeviceStatusLabel(item.status)}</span>
                            {(item.error_message || item.error_code) && <span className="text-slate-500 dark:text-zinc-400">{item.error_message || item.error_code}</span>}
                          </li>
                        ))}
                      </ul>
                    ) : taskAnomalyCount > 0 ? (
                      <p className="text-slate-500 dark:text-zinc-400">
                        {L(
                          `本轮任务共报告 ${taskAnomalyCount} 台异常设备，当前尚未加载设备明细。`,
                          `This run reported ${taskAnomalyCount} anomalous devices; per-device details are not loaded yet.`,
                        )}
                      </p>
                    ) : null}
                    {topologyDiscoveryLoadMoreError && (
                      <p role="alert" className="text-rose-600 dark:text-rose-400">
                        {L('异常明细加载失败：', 'Failed to load anomaly details: ')}{topologyDiscoveryLoadMoreError}
                      </p>
                    )}
                    {(hasMoreDiscoveryDevices || (taskAnomalyCount > discoveryAnomalies.length && Boolean(loadMoreTopologyDiscoveryDevices))) && (
                      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-gray-100 pt-2 dark:border-zinc-800">
                        <span className="text-[11px] text-amber-700 dark:text-amber-300">
                          {L(
                            `已加载 ${loadedDiscoveryDeviceCount} / ${topologyDiscoveryDevicePagination?.total ?? topologyDiscoveryProgress.total_devices} 条设备记录，仍有更多结果未加载。`,
                            `Loaded ${loadedDiscoveryDeviceCount} of ${topologyDiscoveryDevicePagination?.total ?? topologyDiscoveryProgress.total_devices} device records; more results remain.`,
                          )}
                        </span>
                        {loadMoreTopologyDiscoveryDevices && (
                          <button
                            type="button"
                            disabled={Boolean(topologyDiscoveryLoadingMore)}
                            onClick={() => { void loadMoreTopologyDiscoveryDevices(); }}
                            className="rounded-lg border border-blue-200 bg-blue-50 px-2.5 py-1 text-[11px] font-semibold text-blue-700 hover:bg-blue-100 disabled:opacity-60 dark:border-blue-800 dark:bg-blue-950/40 dark:text-blue-300 dark:hover:bg-blue-950/60 cursor-pointer"
                          >
                            {topologyDiscoveryLoadingMore ? L('加载中...', 'Loading...') : L('加载更多异常明细', 'Load more details')}
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                </details>
              )}
            </div>
          )
        )}
        {/* Filters Toolbar (single fixed h-9 row) */}
        <div className="shrink-0 flex flex-wrap items-center gap-2 rounded-2xl border border-gray-200/70 dark:border-zinc-800/80 bg-white dark:bg-zinc-900/90 px-3 py-2 shadow-2xs">
          <label className="flex h-9 w-full min-w-0 sm:min-w-[200px] flex-1 sm:max-w-[340px] items-center gap-2 rounded-xl border border-gray-200/80 dark:border-zinc-700 bg-gray-50 dark:bg-zinc-800 px-3">
            <Search size={14} className="shrink-0 text-gray-400" />
            <input type="search" value={topologySearch} onChange={(e) => onTopologySearchChange(e.target.value)}
              placeholder={L('搜索主机名、IP、站点、角色', 'Search hostname, IP, site, role')}
              className="w-full bg-transparent text-xs outline-none text-gray-800 dark:text-zinc-100 placeholder:text-gray-400" />
          </label>
          <select value={topologySiteFilter} onChange={(e) => { onTopologySiteFilterChange(e.target.value); setCanvasView(e.target.value === 'all' ? 'overview' : 'site'); }}
            title={L('按站点筛选拓扑', 'Filter topology by site')} className={`${SELECT_CLS} shrink-0 max-w-[220px]`}>
            <option value="all">{L('全部站点', 'All Sites')}</option>
            {topologySiteOptions.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
          <div ref={tagPickerRef} className="relative shrink-0">
            <button type="button" aria-expanded={tagPickerOpen} onClick={() => { setMoreFiltersOpen(false); if (!tagPickerOpen) setDraftTagFilter(topologyTagFilter); setTagPickerOpen((o) => !o); }}
              title={L('按标签筛选拓扑设备和链路', 'Filter topology devices and links by tags')}
              className={`flex h-9 items-center gap-1.5 whitespace-nowrap rounded-xl border px-3 text-xs cursor-pointer ${tagCount ? 'text-blue-600 font-bold border-blue-200 bg-blue-50 dark:border-blue-800 dark:bg-blue-950/40 dark:text-blue-300' : 'border-gray-200/80 dark:border-zinc-700 bg-gray-50 dark:bg-zinc-800 text-gray-600 dark:text-zinc-300'}`}>
              <Tag size={12} />{L('标签', 'Tags')}{tagCount ? ` (${tagCount})` : ''}<span className="text-[10px]">▾</span>
            </button>
            {tagPickerOpen && (
              <div className="absolute left-0 top-full z-40 mt-1.5 w-[min(560px,calc(100vw-2rem))] rounded-2xl border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 p-4 shadow-xl">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-xs font-bold text-gray-800 dark:text-zinc-200">{L('标签条件（支持嵌套与 / 或 / 非）', 'Nested tag conditions (AND / OR / NOT)')}</span>
                  <button type="button" onClick={() => setDraftTagFilter({ expression: { ...EMPTY_TAG_FILTER.expression, tag_ids: [], groups: [] }, groups: [], exclude_tag_ids: [] })}
                    className="text-[11px] text-gray-400 hover:text-gray-700 dark:hover:text-zinc-200 cursor-pointer">{L('清空', 'Clear')}</button>
                </div>
                <TagConditionPicker value={draftTagFilter} onChange={setDraftTagFilter} language={language} tagDefinitions={topologyTagOptions} />
                {hasTagFilterConditions(draftTagFilter) && (
                  <div className="mt-2 rounded-xl bg-blue-50 dark:bg-blue-950/40 p-2.5 text-xs text-blue-700 dark:text-blue-300">
                    {L(`预览：${tagPreviewCount} 台设备，确认后仅显示这些设备及其内部链路`, `Preview: ${tagPreviewCount} devices`)}
                  </div>
                )}
                <div className="mt-3 flex justify-end gap-2">
                  <button type="button" onClick={() => { setDraftTagFilter(topologyTagFilter); setTagPickerOpen(false); }} className="rounded-xl border border-gray-200 px-3 py-1 text-xs text-gray-600 hover:bg-gray-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800 cursor-pointer">{L('取消', 'Cancel')}</button>
                  <button type="button" onClick={() => { onTopologyTagFilterChange(draftTagFilter); setTagPickerOpen(false); }} className="rounded-xl bg-blue-600 px-3 py-1 text-xs font-bold text-white hover:bg-blue-700 cursor-pointer">{L('确认筛选', 'Apply')}</button>
                </div>
              </div>
            )}
          </div>
          <div ref={moreFiltersRef} className="relative shrink-0">
            <button type="button" onClick={() => { if (tagPickerOpen) { setDraftTagFilter(topologyTagFilter); setTagPickerOpen(false); } setMoreFiltersOpen((o) => !o); }} aria-expanded={moreFiltersOpen}
              className={`flex h-9 items-center gap-1.5 whitespace-nowrap rounded-xl border px-3 text-xs font-semibold cursor-pointer ${moreFilterCount > 0 ? 'border-blue-200 bg-blue-50 text-blue-700 dark:border-blue-800 dark:bg-blue-950/40 dark:text-blue-300' : 'border-gray-200/80 dark:border-zinc-700 bg-gray-50 dark:bg-zinc-800 text-gray-600 dark:text-zinc-300'}`}>
              <SlidersHorizontal size={13} />{L('更多筛选', 'More filters')}{moreFilterCount > 0 ? ` (${moreFilterCount})` : ''}<span className="text-[10px]">▾</span>
            </button>
            {moreFiltersOpen && (
              <div className="absolute right-0 sm:left-0 sm:right-auto top-full z-40 mt-1.5 w-[280px] max-w-[calc(100vw-2rem)] rounded-2xl border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 p-3.5 shadow-xl space-y-2.5">
                <div className="grid grid-cols-1 gap-2">
                  <select value={deviceScope} onChange={(e) => { setDeviceScope(e.target.value as TopologyDeviceScope); handleClearSelection(); }}
                    aria-label={L('有线与无线设备', 'Wired and wireless devices')} className={`${SELECT_CLS} w-full`}>
                    <option value="all">{L('有线 + 无线', 'Wired + Wireless')}</option>
                    <option value="wired">{L('仅有线', 'Wired only')}</option>
                    <option value="wireless">{L('仅无线', 'Wireless only')}</option>
                  </select>
                  <select value={topologyRoleFilter} onChange={(e) => onTopologyRoleFilterChange(e.target.value)} title={L('按角色筛选拓扑', 'Filter topology by role')} className={`${SELECT_CLS} w-full`}>
                    <option value="all">{L('全部角色', 'All Roles')}</option>
                    {topologyRoleOptions.map((r) => <option key={r} value={r}>{topologyRoleLabel(r, language)}</option>)}
                  </select>
                  <select value={topologyStatusFilter} onChange={(e) => onTopologyStatusFilterChange(e.target.value as TopologyStatusFilter)} title={L('按状态筛选拓扑', 'Filter topology by status')} className={`${SELECT_CLS} w-full`}>
                    <option value="all">{L('全部状态', 'All Status')}</option>
                    <option value="online">{L('在线', 'Online')}</option>
                    <option value="offline">{L('离线', 'Offline')}</option>
                    <option value="pending">{L('待确认', 'Pending')}</option>
                  </select>
                  <select value={topologyLinkStatusFilter} onChange={(e) => onTopologyLinkStatusFilterChange(e.target.value as TopologyLinkStatusFilter)} title={L('按链路状态筛选拓扑', 'Filter topology by link state')} className={`${SELECT_CLS} w-full`}>
                    <option value="all">{L('全部链路状态', 'All Link States')}</option>
                    <option value="up">{L('链路正常', 'Link Up')}</option>
                    <option value="degraded">{L('链路退化', 'Link Degraded')}</option>
                    <option value="down">{L('链路中断', 'Link Down')}</option>
                    <option value="stale">{L('链路陈旧', 'Link Stale')}</option>
                    <option value="unknown">{L('链路未知', 'Link Unknown')}</option>
                  </select>
                </div>
                <div className="space-y-1.5 border-t border-gray-100 dark:border-zinc-800 pt-2.5">
                  {[
                    { checked: hideStaleLinks, onChange: onHideStaleLinksChange, label: L('隐藏陈旧链路', 'Hide Stale Links') },
                    { checked: hideOrphanDevices, onChange: onHideOrphanDevicesChange, label: L('隐藏孤立设备', 'Hide Orphan Devices') },
                  ].map((t) => (
                    <label key={t.label} className="flex items-center gap-2 cursor-pointer select-none px-1 py-0.5 text-xs font-medium text-gray-700 dark:text-zinc-300">
                      <input type="checkbox" checked={t.checked} onChange={(e) => t.onChange(e.target.checked)} className="h-3.5 w-3.5 rounded accent-blue-600 cursor-pointer" />
                      <EyeOff size={12} className="text-gray-400" />
                      <span>{t.label}</span>
                    </label>
                  ))}
                </div>
                {moreFilterCount > 0 && (
                  <button type="button" onClick={() => { setDeviceScope('all'); onTopologyRoleFilterChange('all'); onTopologyStatusFilterChange('all'); onTopologyLinkStatusFilterChange('all'); onHideStaleLinksChange(true); onHideOrphanDevicesChange(false); handleClearSelection(); }}
                    className="w-full rounded-xl border border-gray-200 py-1.5 text-xs font-semibold text-blue-600 hover:bg-blue-50 dark:border-zinc-700 dark:text-blue-400 dark:hover:bg-blue-950/40 cursor-pointer">
                    {L('重置高级筛选', 'Reset filters')}
                  </button>
                )}
              </div>
            )}
          </div>
          {canvasView === 'site' && canvasDevices.length > 0 && (
            <div role="group" aria-label={L('拓扑展示方式', 'Topology presentation')} className="ml-auto inline-flex h-9 shrink-0 items-center gap-0.5 rounded-xl bg-slate-100 p-0.5 dark:bg-zinc-800">
              {[
                { mode: 'full' as const, label: L('完整拓扑', 'Full topology'), Icon: Network },
                { mode: 'grouped' as const, label: L('上联分组', 'Uplink groups'), Icon: LayoutGrid },
              ].map(({ mode, label, Icon }) => (
                <button key={mode} type="button" aria-pressed={sitePresentation === mode} onClick={() => { userSelectedPresentationRef.current = true; setSitePresentation(mode); }}
                  className={`inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs font-semibold cursor-pointer ${sitePresentation === mode ? 'bg-white text-blue-700 shadow-sm dark:bg-zinc-700 dark:text-blue-300' : 'text-slate-600 hover:text-slate-900 dark:text-zinc-300 dark:hover:text-white'}`}>
                  <Icon size={13} aria-hidden="true" />{label}
                </button>
              ))}
            </div>
          )}
        </div>
        {diagnosticsKey && dismissedDiagnostics !== diagnosticsKey && (
          <section aria-live="polite" className="shrink-0 rounded-xl border border-amber-200/80 bg-amber-50/70 px-3.5 py-3 shadow-2xs dark:border-amber-900/60 dark:bg-amber-950/20">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
              <AlertTriangle size={14} className="shrink-0 text-amber-700 dark:text-amber-300" />
              <h3 className="font-bold text-amber-950 dark:text-amber-100">{L('需要关注', 'Needs attention')}</h3>
              {diagnostics.collectionFailures.length > 0 && <span className="text-rose-700 dark:text-rose-300">{diagnostics.collectionFailures.length} {L('台采集异常', 'collection issues')}</span>}
              {diagnostics.collectionFailures.length > 0 && diagnostics.unmatchedNeighbors.length > 0 && <span className="text-amber-700/60 dark:text-amber-300/60">·</span>}
              {diagnostics.unmatchedNeighbors.length > 0 && <span className="text-slate-700 dark:text-zinc-300">{diagnostics.unmatchedNeighbors.length} {L('个邻居身份待确认', 'neighbor identities to verify')}</span>}
              <button type="button" onClick={() => setDismissedDiagnostics(diagnosticsKey)}
                aria-label={L('关闭采集异常与邻居提示', 'Dismiss collection and neighbor issues')}
                className="ml-auto rounded-md p-1 text-amber-700 hover:bg-amber-100 dark:text-amber-300 dark:hover:bg-amber-900/50 cursor-pointer">
                <X size={16} />
              </button>
            </div>
            <p className="mt-2 text-[11px] leading-5 text-slate-700 dark:text-zinc-300">{L('请检查 SNMP Community 和 CLI 解析模板，并核对 CMDB 主机名。', 'Check the SNMP community, CLI parsing template, and CMDB hostname.')}</p>
            <details className="mt-2 text-[10px] text-slate-600 dark:text-zinc-400">
              <summary className="w-fit cursor-pointer font-semibold hover:text-slate-900 dark:hover:text-zinc-200">{L('查看异常与待确认邻居', 'Show issues and identities to verify')}</summary>
              <div className="mt-2 grid gap-2 md:grid-cols-2">
                {diagnostics.collectionFailures.length > 0 && (
                  <ul className="space-y-1">
                    {diagnostics.collectionFailures.map(({ device, issues }) => (
                      <li key={device.id}>
                        <span className="font-semibold">{device.hostname || device.ip_address}</span>
                        {device.ip_address && device.ip_address !== device.hostname ? ` (${device.ip_address})` : ''}
                        {' · '}{issues.map((i) => i.label).join(L('、', ', '))}
                      </li>
                    ))}
                  </ul>
                )}
                {diagnostics.unmatchedNeighbors.length > 0 && (
                  <ul className="space-y-1">
                    {diagnostics.unmatchedNeighbors.map((device) => {
                      const pair = UNMATCHED_REASONS[device.topology_match_reason_code || ''];
                      return (
                        <li key={device.id}>
                          <span className="font-semibold">{device.hostname || L('未知邻居', 'Unknown neighbor')}</span>
                          {device.ip_address ? ` (${device.ip_address})` : ''}
                          {' · '}{pair ? L(pair[0], pair[1]) : L('未找到唯一 CMDB 设备', 'No unique CMDB match')}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            </details>
          </section>
        )}
        {/* Full-width Canvas */}
        <div className="flex min-h-0 flex-1 flex-col">
          <div ref={topologyCanvasRef}
            className="group bg-white dark:bg-zinc-900/90 border border-gray-200/70 dark:border-zinc-800/80 relative flex flex-1 min-h-0 flex-col overflow-hidden rounded-2xl shadow-2xs [&:fullscreen]:h-full [&:fullscreen]:w-full [&:fullscreen]:min-h-0 [&:fullscreen]:rounded-none">
            <div className="relative flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 dark:border-zinc-800 px-3 py-1.5 text-[11px]">
              <div className="flex flex-wrap items-center gap-2 font-mono text-gray-500 dark:text-zinc-400">
                <span className="font-sans text-xs font-bold text-gray-900 dark:text-white">{L('拓扑画布', 'Topology Canvas')}</span>
                <span className="h-3 w-px bg-gray-200 dark:bg-zinc-700" />
                <span>{L('节点', 'Nodes')} <b className="text-blue-600">{canvasStats.nodeCount}</b></span>
                <span>{L('链路', 'Links')} <b className="text-gray-800 dark:text-zinc-200">{canvasStats.linkCount}</b></span>
                <span>{L('站点', 'Sites')} <b className="text-emerald-600">{canvasStats.siteCount}</b></span>
                <span>{L('风险', 'Risk')} <b className={canvasStats.atRiskCount > 0 ? 'text-amber-600' : 'text-gray-400'}>{canvasStats.atRiskCount}</b></span>
                <span>{L('孤立', 'Orphans')} <b className={canvasStats.orphanCount > 0 ? 'text-rose-600' : 'text-gray-400'}>{canvasStats.orphanCount}</b></span>
                <span className="h-3 w-px bg-gray-200 dark:bg-zinc-700" />
                {[
                  { key: 'up', dot: 'bg-emerald-500', label: L('正常', 'Up'), count: displayedLinkStats.up },
                  { key: 'degraded', dot: 'bg-amber-500', label: L('退化', 'Degraded'), count: displayedLinkStats.degraded },
                  { key: 'down', dot: 'bg-rose-500', label: L('中断', 'Down'), count: displayedLinkStats.down },
                  { key: 'stale', dot: 'bg-gray-300 dark:bg-zinc-600', label: L('陈旧', 'Stale'), count: displayedLinkStats.stale },
                ].map((item) => {
                  const text = `${item.label} ${item.count}`;
                  return (
                    <span key={item.key} title={text} aria-label={text} className="inline-flex items-center gap-1">
                      <i aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${item.dot}`} />
                      <span className="font-sans text-gray-500 dark:text-zinc-400">{item.label}</span>
                      <b className="font-semibold text-gray-700 dark:text-zinc-200">{item.count}</b>
                    </span>
                  );
                })}
              </div>
              <div className="flex items-center gap-2 text-[11px] text-gray-400">
                {isMobile && canvasView === 'site' && canvasDevices.length > 0 && (
                  <div role="group" aria-label={L('移动端视图切换', 'Mobile view mode')} className="inline-flex items-center gap-0.5 rounded-xl bg-slate-100 p-0.5 dark:bg-zinc-800">
                    <button
                      type="button"
                      aria-pressed={mobileViewMode === 'list'}
                      onClick={() => setMobileViewMode('list')}
                      className={`inline-flex min-h-[44px] items-center gap-1.5 rounded-lg px-3 text-xs font-semibold ${mobileViewMode === 'list' ? 'bg-white text-blue-700 shadow-sm dark:bg-zinc-700 dark:text-blue-300' : 'text-slate-600 dark:text-zinc-300'}`}
                    >
                      <List size={14} aria-hidden="true" />{L('列表', 'List')}
                    </button>
                    <button
                      type="button"
                      aria-pressed={mobileViewMode === 'canvas'}
                      onClick={() => setMobileViewMode('canvas')}
                      className={`inline-flex min-h-[44px] items-center gap-1.5 rounded-lg px-3 text-xs font-semibold ${mobileViewMode === 'canvas' ? 'bg-white text-blue-700 shadow-sm dark:bg-zinc-700 dark:text-blue-300' : 'text-slate-600 dark:text-zinc-300'}`}
                    >
                      <Network size={14} aria-hidden="true" />{L('画布', 'Canvas')}
                    </button>
                  </div>
                )}
                {canvasView === 'site' && !showUplinkGroups && canvasDevices.length > 0 && (
                  <>
                    <button
                      type="button"
                      data-testid="topology-smart-detail-toggle"
                      aria-pressed={smartDetailMode}
                      onClick={() => setSmartDetailMode((v) => !v)}
                      title={L('按缩放比例分级显示设备与链路细节', 'Toggle zoom-aware Smart Detail LOD display')}
                      className={`inline-flex items-center gap-1 rounded-lg border px-2 py-0.5 text-[11px] font-semibold transition-colors cursor-pointer ${
                        smartDetailMode
                          ? 'border-indigo-300 bg-indigo-50 text-indigo-700 dark:border-indigo-700 dark:bg-indigo-950/50 dark:text-indigo-300'
                          : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300 dark:hover:bg-zinc-700'
                      }`}
                    >
                      <Sparkles size={11} aria-hidden="true" />
                      {L('智能细节', 'Smart Detail')}
                    </button>
                    <button
                      type="button"
                      data-testid="topology-impact-toggle"
                      aria-pressed={impactPanelOpen}
                      onClick={handleToggleImpactPanel}
                      title={L('分析所选设备或链路失效的可能影响范围（只读）', 'Analyze possible failure impact scope (read-only)')}
                      className={`inline-flex items-center gap-1 rounded-lg border px-2 py-0.5 text-[11px] font-semibold transition-colors cursor-pointer ${
                        impactPanelOpen
                          ? 'border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-700 dark:bg-amber-950/50 dark:text-amber-300'
                          : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300 dark:hover:bg-zinc-700'
                      }`}
                    >
                      <GitBranch size={11} aria-hidden="true" />
                      {L('影响分析', 'Impact')}
                    </button>
                    <button
                      type="button"
                      data-testid="topology-path-toggle"
                      aria-pressed={pathPanelOpen}
                      onClick={handleTogglePathPanel}
                      title={L('基于现有快照逐跳验证路径（只读）', 'Verify forwarding path from existing snapshots (read-only)')}
                      className={`inline-flex items-center gap-1 rounded-lg border px-2 py-0.5 text-[11px] font-semibold transition-colors cursor-pointer ${
                        pathPanelOpen
                          ? 'border-sky-300 bg-sky-50 text-sky-700 dark:border-sky-700 dark:bg-sky-950/50 dark:text-sky-300'
                          : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300 dark:hover:bg-zinc-700'
                      }`}
                    >
                      <Route size={11} aria-hidden="true" />
                      {L('路径验证', 'Path Verify')}
                    </button>
                    <span className="hidden sm:inline-flex items-center gap-1.5"><span className="inline-block w-4 border-t border-solid border-slate-500" />{L('双向确认', 'Bidirectional')}</span>
                    <span className="hidden sm:inline-flex items-center gap-1.5"><span className="inline-block w-4 border-t border-dashed border-slate-500" />{L('单向确认', 'One-sided')}</span>
                  </>
                )}
                {showUplinkGroups && (canvasDevices.length > 0 || isCanvasFullscreen) && (
                  <button
                    type="button"
                    onClick={handleToggleFullscreen}
                    aria-label={isCanvasFullscreen ? L('退出全屏', 'Exit full screen') : L('全屏显示', 'Enter full screen')}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200 dark:hover:bg-zinc-700 cursor-pointer"
                  >
                    {isCanvasFullscreen ? L('退出全屏', 'Exit full screen') : L('全屏', 'Full screen')}
                  </button>
                )}
              </div>
            </div>
            <div className="relative flex-1 min-h-0">
              {canvasView === 'overview' ? (
                <TopologySiteOverview language={language} sites={topologySites} devices={canvasDevices} links={mapLinks}
                  onSelectSite={(v) => { onTopologySiteFilterChange(v); setCanvasView('site'); }} />
              ) : canvasDevices.length === 0 ? (
                <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 text-center">
                  <div className="rounded-full border border-gray-200 dark:border-zinc-800 bg-gray-50 dark:bg-zinc-800 p-4 text-gray-400"><Globe size={26} /></div>
                  <div>
                    <p className="text-sm font-semibold text-gray-700 dark:text-zinc-200">{L('当前筛选条件下没有可展示的设备', 'No devices match the current topology filter')}</p>
                    <p className="mt-1 text-xs text-gray-400">{L('清空搜索或放宽筛选条件后重试。', 'Clear the search or broaden the filters.')}</p>
                  </div>
                </div>
              ) : isMobile && mobileViewMode === 'list' ? (
                <div data-testid="topology-mobile-list" className="h-full overflow-y-auto bg-slate-50/70 p-3 pb-[calc(0.75rem+var(--safe-bottom))] dark:bg-zinc-950/60">
                  <MobileCardList>
                    {canvasDevices.map((device) => {
                      const relatedLinks = mapLinks.filter((l) => l.source_device_id === device.id || l.target_device_id === device.id);
                      const statusOnline = device.status === 'online';
                      return (
                        <MobileCard
                          key={device.id}
                          title={device.hostname || device.ip_address || device.id}
                          subtitle={device.ip_address || '—'}
                          badge={
                            <span className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${statusOnline ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300' : 'bg-slate-100 text-slate-600 dark:bg-zinc-800 dark:text-zinc-300'}`}>
                              {statusOnline ? L('在线', 'Online') : device.status === 'offline' ? L('离线', 'Offline') : L('待确认', 'Pending')}
                            </span>
                          }
                          onClick={() => {
                            setMobileDetailDevice(device);
                            onSelectTopologyDevice(device.id);
                            onSelectTopologyLink(null);
                          }}
                          actions={
                            <button
                              type="button"
                              onClick={() => onOpenWorkspace(device)}
                              className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg bg-sky-600 px-3 text-xs font-bold text-white"
                            >
                              {L('登录', 'Login')}
                            </button>
                          }
                        >
                          <MobileCardField label={L('角色', 'Role')} value={topologyRoleLabel(topologyDeviceRole(device), language)} />
                          <MobileCardField label={L('站点', 'Site')} value={device.site_name || device.site || L('未分配站点', 'Unassigned')} />
                          <MobileCardField label={L('关联链路', 'Links')} value={`${relatedLinks.length} ${L('条', 'links')}`} />
                        </MobileCard>
                      );
                    })}
                  </MobileCardList>
                </div>
              ) : (
                <>
                  <div className={`absolute inset-0 transition-opacity duration-200 ${showUplinkGroups ? 'pointer-events-none opacity-0' : 'opacity-100'}`} inert={showUplinkGroups}>
                    <TopologyGraph
                      key={deviceScope} layoutScope={deviceScope} onDeviceOrderChange={handleDeviceOrderChange}
                      devices={canvasDevices} links={mapLinks} language={language} fullscreenTargetRef={topologyCanvasRef}
                      selectedNodeId={selectedTopologyDeviceId} selectedLinkKey={selectedTopologyLinkKey}
                      smartDetailMode={smartDetailMode}
                      onDeviceContextMenu={handleDeviceContextMenu}
                      impactHighlight={impactHighlight}
                      pathHighlight={pathHighlight}
                      onNodeClick={handleNodeClick} onClearSelection={handleClearSelection} onOpenWorkspace={onOpenWorkspace} onLinkClick={handleLinkClick}
                    />
                  </div>
                  {showUplinkGroups && (
                    <div className="absolute inset-0 overflow-auto">
                      <TopologyUplinkGroups devices={canvasDevices} links={mapLinks} language={language} deviceOrder={deviceOrder}
                        deviceScopeFiltered={deviceScope !== 'all'} selectedNodeId={selectedTopologyDeviceId} onNodeClick={handleNodeClick} onCloseDetail={handleClearSelection} onOpenWorkspace={onOpenWorkspace} onDeviceContextMenu={handleDeviceContextMenu} />
                    </div>
                  )}
                  {!showUplinkGroups && impactPanelOpen && (
                    <div className="pointer-events-auto absolute right-3 top-3 z-30 max-h-[calc(100%-1.5rem)] w-[min(28rem,calc(100%-1.5rem))]">
                      <TopologyImpactPanel
                        open={impactPanelOpen}
                        language={language}
                        targetDeviceId={resolvedSelectedEdgeId ? null : (resolvedSelectedDevice?.id ?? selectedTopologyDeviceId ?? null)}
                        targetEdgeId={resolvedSelectedEdgeId}
                        targetLabel={
                          resolvedSelectedEdgeId
                            ? (selectedTopologyLinkKey || resolvedSelectedEdgeId)
                            : (resolvedSelectedDevice?.hostname || resolvedSelectedDevice?.ip_address || null)
                        }
                        siteId={topologySiteFilter !== 'all' ? topologySiteFilter : null}
                        includeStale={!hideStaleLinks}
                        onSelectDevice={(devId) => { onSelectTopologyDevice(devId); onSelectTopologyLink(null); }}
                        onHighlightChange={setImpactHighlight}
                        onClose={() => { setImpactPanelOpen(false); setImpactHighlight(null); }}
                      />
                    </div>
                  )}
                  {!showUplinkGroups && pathPanelOpen && (
                    <div className="pointer-events-auto absolute right-3 top-3 z-30 max-h-[calc(100%-1.5rem)] w-[min(28rem,calc(100%-1.5rem))] overflow-y-auto">
                      <TopologyPathPanel
                        open={pathPanelOpen}
                        language={language}
                        hasIpamModule={hasIpamModule}
                        initialSource={resolvedSelectedDevice?.ip_address || resolvedSelectedDevice?.hostname || ''}
                        siteId={topologySiteFilter !== 'all' ? topologySiteFilter : undefined}
                        onHighlightChange={setPathHighlight}
                        onClose={() => { setPathPanelOpen(false); setPathHighlight(null); }}
                        onOpenIpLocator={hasIpamModule ? handleOpenIpLocatorFromPath : undefined}
                      />
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
        </div>
      </div>
      <TopologyDeviceContextMenu
        device={contextMenuState?.device ?? null}
        position={contextMenuState?.position ?? null}
        userRole={userRole}
        hasModule={effectiveHasModule}
        allowedDeviceIds={allowedDeviceIds}
        language={language}
        onSelectAction={handleSelectQuickOpAction}
        onClose={() => setContextMenuState(null)}
      />
      {isMobile && mobileDetailDevice && (
        <MobileBottomSheet
          open={Boolean(mobileDetailDevice)}
          onClose={() => setMobileDetailDevice(null)}
          closeLabel={L('关闭设备详情', 'Close device details')}
          title={mobileDetailDevice.hostname || mobileDetailDevice.ip_address}
          subtitle={`${topologyRoleLabel(topologyDeviceRole(mobileDetailDevice), language)} · ${mobileDetailDevice.ip_address || '—'}`}
          footer={
            <button
              type="button"
              onClick={() => {
                const target = mobileDetailDevice;
                setMobileDetailDevice(null);
                onOpenWorkspace(target);
              }}
              className="flex min-h-[44px] w-full items-center justify-center rounded-xl bg-sky-600 px-3 text-sm font-bold text-white"
            >
              {L('登录设备', 'Login to device')}
            </button>
          }
        >
          <dl className="grid grid-cols-2 gap-x-3 gap-y-2.5 text-xs">
            <div>
              <dt className="font-semibold text-slate-400">{L('站点', 'Site')}</dt>
              <dd className="mt-0.5 font-semibold text-slate-700">{mobileDetailDevice.site_name || mobileDetailDevice.site || L('未分配站点', 'Unassigned')}</dd>
            </div>
            <div>
              <dt className="font-semibold text-slate-400">{L('状态', 'Status')}</dt>
              <dd className="mt-0.5 font-semibold text-slate-700">{mobileDetailDevice.status === 'online' ? L('在线', 'Online') : mobileDetailDevice.status === 'offline' ? L('离线', 'Offline') : L('待确认', 'Pending')}</dd>
            </div>
            <div className="col-span-2">
              <dt className="font-semibold text-slate-400">{L('型号 / 平台', 'Model / Platform')}</dt>
              <dd className="mt-0.5 font-semibold text-slate-700">{[mobileDetailDevice.vendor || mobileDetailDevice.platform, mobileDetailDevice.model].filter(Boolean).join(' / ') || '—'}</dd>
            </div>
          </dl>
          <div className="mt-4">
            <h3 className="mb-2 text-xs font-bold text-slate-800">{L('关联链路', 'Connected links')}</h3>
            {(() => {
              const related = mapLinks.filter((l) => l.source_device_id === mobileDetailDevice.id || l.target_device_id === mobileDetailDevice.id);
              if (!related.length) return <p className="text-xs text-slate-400">{L('暂无关联链路', 'No connected links')}</p>;
              return (
                <ul className="space-y-1.5 text-xs">
                  {related.map((link, i) => {
                    const isSrc = link.source_device_id === mobileDetailDevice.id;
                    const peer = isSrc ? (link.target_hostname_resolved || link.target_hostname || link.target_device_id) : (link.source_hostname_resolved || link.source_hostname || link.source_device_id);
                    const localPort = isSrc ? (link.source_port || '—') : (link.target_port || '—');
                    const peerPort = isSrc ? (link.target_port || '—') : (link.source_port || '—');
                    return (
                      <li key={link.link_key || link.id || i} className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2">
                        <div className="font-semibold text-slate-800">{peer}</div>
                        <div className="mt-0.5 font-mono text-[11px] text-slate-500">{localPort} ↔ {peerPort}</div>
                      </li>
                    );
                  })}
                </ul>
              );
            })()}
          </div>
        </MobileBottomSheet>
      )}
    </div>
  );
};

export default TopologyPage;

