import React, { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  ArrowUpRight,
  BarChart2,
  Bell,
  Bot,
  Building2,
  Cable,
  ClipboardList,
  Database,
  FileCode2,
  Globe,
  Layers3,
  RefreshCw,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Terminal,
  Zap,
  ArchiveX, ChevronRight, CirclePlus, FileDiff, Network, ServerOff, WifiOff, Workflow, X,
} from 'lucide-react';
import './HomePage.css';
import type { HostResourceSnapshot, SessionUser } from '../types';
import { authHeaders } from '../api/http';
import { canViewNavItem, hasAnyDcimPermission, isNavItemEntitled, navConfig, resolveDcimPermissions } from '../components/AppSidebar/navConfig';
import { resolveDefaultDcimPath } from '../domain/dcimRoutes';
import { useSystem } from '../hooks/useSystem';

interface HomePageProps {
  language: string;
  navigate: (path: string) => void;
  userRole?: string;
  currentUser?: SessionUser;
  isAuthenticated: boolean;
  autoRefreshEnabled?: boolean;
  hostResources: HostResourceSnapshot | null;
}

type LoadStatus = 'loading' | 'ready' | 'error' | 'forbidden';

interface LoadState<T> {
  status: LoadStatus;
  value: T | null;
  reason?: string;
}

interface SiteOption {
  site_id: string;
  site_name: string;
  device_count?: number;
}

interface PlatformBucket {
  platform?: string;
  count?: number;
}

interface DeviceSummary {
  total: number;
  online: number;
  offline: number;
  pending: number;
  unknown: number;
  sites: SiteOption[];
  by_platform?: PlatformBucket[];
  as_of?: string;
}

interface AlertSummary {
  open_count: number;
  critical_open: number;
  major_open: number;
  warning_open: number;
  as_of?: string;
}

interface ChangeOrderSummary {
  my_todo_count: number;
  group_todo_count: number;
}

interface DriftSummary {
  status: 'ready' | 'stale' | 'unavailable' | string;
  reason?: string;
  drifted: number | null;
  errors: number | null;
  as_of?: string | null;
}

interface BackupSummary {
  status: string;
  failed_devices: number;
  run_id: string | null;
  run_started_at?: string | null;
  as_of?: string;
}

interface AutomationSummary {
  status: string;
  failed_count: number;
  latest_failure_at?: string | null;
  window_hours: number;
  as_of?: string;
}

interface LiveAlertRow {
  id: string;
  severity?: string;
  title?: string;
  message?: string;
  hostname?: string;
  ip_address?: string;
  workflow_status?: string;
  created_at?: string;
}

interface LiveDeviceRow {
  id: string;
  hostname?: string;
  ip_address?: string;
  platform?: string;
  status?: string;
  site?: string;
  cpu_usage?: number | null;
  memory_usage?: number | null;
  health_metrics_available?: boolean;
  collection_status?: string;
  collection_last_success_at?: string | null;
}

interface AppEntry {
  id: string;
  label: string;
  labelEn: string;
  path: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
}

interface NavItemLike {
  path?: string;
  activeMatch?: string;
  requiredRole?: string;
  requiredPermission?: string;
  children?: NavItemLike[];
}

interface AssetLedgerSummary {
  total?: number;
  by_type?: { network_device?: number; server?: number; dumb_device?: number };
}

interface DcimLedgerSummary {
  counts?: { sites?: number; rooms?: number; racks?: number; mounted_devices?: number };
  u_capacity?: { used_u?: number; total_u?: number; utilization_pct?: number | null };
  odf?: { frames?: number; total_ports?: number; occupied_ports?: number };
}

const apps: AppEntry[] = [
  { id: 'access', label: '操作工作台', labelEn: 'Operation Workspace', path: '/access/workspace', icon: Terminal },
  { id: 'monitor', label: '实时监控', labelEn: 'Monitoring', path: '/monitor/overview', icon: Activity },
  { id: 'topology', label: '网络拓扑', labelEn: 'Topology', path: '/monitor/topology', icon: Network },
  { id: 'alerts', label: '告警管理', labelEn: 'Alerts', path: '/alerts/desk', icon: Bell },
  { id: 'assets', label: '资产与配置', labelEn: 'Assets', path: '/assets/dashboard', icon: Server },
  { id: 'ipam', label: 'IPAM 地址管理', labelEn: 'IPAM', path: '/ipam/ips', icon: Globe },
  { id: 'dcim', label: '基础设施管理', labelEn: 'Infrastructure', path: '/dcim/overview', icon: Building2 },
  { id: 'cmdb', label: 'CMDB 基础数据', labelEn: 'CMDB', path: '/cmdb/credentials', icon: Database },
  { id: 'config', label: '配置管理', labelEn: 'Configuration', path: '/config/backup', icon: FileCode2 },
  { id: 'automation', label: '自动化', labelEn: 'Automation', path: '/automation/quick-ops', icon: Zap },
  { id: 'tickets', label: '工单管理', labelEn: 'Change Orders', path: '/change-orders/all', icon: ClipboardList },
  { id: 'capacity', label: '容量与报表', labelEn: 'Capacity & Reports', path: '/capacity/analysis', icon: BarChart2 },
  { id: 'platform', label: '平台管理', labelEn: 'Platform Management', path: '/management/audit', icon: SlidersHorizontal },
  { id: 'ai', label: 'AI 中心', labelEn: 'AI Center', path: '/ai/center', icon: Bot },
];

const MODULE_LABELS: Record<string, { zh: string; en: string }> = {
  cmdb: { zh: 'CMDB 资产台账', en: 'CMDB Asset Ledger' },
  monitoring: { zh: '实时监控告警', en: 'Monitoring & Alerts' },
  config_basic: { zh: '配置备份与合规', en: 'Config & Compliance' },
  terminal_basic: { zh: 'WebSSH 操作台', en: 'WebSSH Terminal' },
  dcim: { zh: 'DCIM 机房空间', en: 'DCIM Infrastructure' },
  ai: { zh: 'AI 智能运维', en: 'AI Copilot' },
  ipam: { zh: 'IPAM 地址管理', en: 'IPAM' },
  topology: { zh: '网络拓扑发现', en: 'Topology' },
  automation: { zh: '自动化作业', en: 'Automation' },
  pam: { zh: 'PAM 特权审计', en: 'PAM Audit' },
  enterprise: { zh: '工单与政企业务', en: 'Change & Business' },
};

const initialSources = () => ({
  devices: { status: 'loading', value: null } as LoadState<DeviceSummary>,
  alerts: { status: 'loading', value: null } as LoadState<AlertSummary>,
  workOrders: { status: 'loading', value: null } as LoadState<{ data?: ChangeOrderSummary; as_of?: string }>,
  drift: { status: 'loading', value: null } as LoadState<DriftSummary>,
  backups: { status: 'loading', value: null } as LoadState<BackupSummary>,
  automation: { status: 'loading', value: null } as LoadState<AutomationSummary>,
  recentAlerts: { status: 'loading', value: null } as LoadState<{ items?: LiveAlertRow[]; total?: number }>,
  recentDevices: { status: 'loading', value: null } as LoadState<{ items?: LiveDeviceRow[]; total?: number }>,
});

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

async function loadSource<T>(path: string, signal: AbortSignal): Promise<LoadState<T>> {
  try {
    const response = await fetch(path, { headers: authHeaders(), signal });
    if (response.status === 401 || response.status === 403) {
      return { status: 'forbidden', value: null, reason: '当前账号无权查看' };
    }
    if (!response.ok) {
      return { status: 'error', value: null, reason: '数据源暂不可用' };
    }
    const value: unknown = await response.json();
    if (!isRecord(value)) {
      return { status: 'error', value: null, reason: '数据源返回格式无效' };
    }
    return { status: 'ready', value: value as T };
  } catch (error) {
    if (signal.aborted) return { status: 'error', value: null, reason: '请求已取消' };
    return { status: 'error', value: null, reason: error instanceof Error ? '连接数据源失败' : '数据源暂不可用' };
  }
}

function countValue(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function formatTime(value: string | null | undefined, zh: boolean): string {
  if (!value) return '—';
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return '—';
  return date.toLocaleTimeString(zh ? 'zh-CN' : 'en-US', { hour: '2-digit', minute: '2-digit' });
}

function flattenNavItems(items: NavItemLike[]): NavItemLike[] {
  return items.flatMap((item) => [item, ...flattenNavItems(item.children || [])]);
}

function sourceMessage<T>(source: LoadState<T>, zh: boolean): string {
  if (source.status === 'loading') return zh ? '正在读取…' : 'Loading…';
  if (source.status === 'forbidden') return zh ? '无权限' : 'No permission';
  if (source.status === 'error') return zh ? (source.reason || '数据暂不可用') : 'Data unavailable';
  return '';
}

function formatPlatformShort(raw?: string): string {
  const key = String(raw || '').trim().toLowerCase();
  const map: Record<string, string> = {
    h3c_comware: 'H3C Comware',
    huawei_vrp: 'Huawei VRP',
    huawei_vrpv8: 'Huawei VRPv8',
    cisco_iosxe: 'Cisco IOS-XE',
    cisco_ios: 'Cisco IOS',
    cisco_nxos: 'Cisco NX-OS',
    ruijie_rgos: 'Ruijie RGOS',
    f5_tmsh: 'F5 BIG-IP',
    linux: 'Linux',
  };
  return map[key] || raw || 'Other';
}

const HomePage: React.FC<HomePageProps> = ({
  language,
  navigate,
  userRole,
  currentUser,
  isAuthenticated,
  autoRefreshEnabled = true,
  hostResources,
}) => {
  const zh = language === 'zh';
  const role = userRole || currentUser?.role || '';
  const isAdministrator = role === 'Administrator';
  const { systemInfo, hasModule, isReadOnlyModule, isMinimalRecovery, isExpiredReadonly, loading: systemLoading } = useSystem();
  const monitoringAllowed = hasModule('monitoring');
  const cmdbAllowed = hasModule('cmdb') || isReadOnlyModule('cmdb');
  const dcimAllowed = hasModule('dcim');
  const configAllowed = hasModule('config_basic');
  const automationAllowed = hasModule('automation');
  const enterpriseAllowed = hasModule('enterprise');
  const entitlements = useMemo(
    () => ({ hasModule, isReadOnlyModule, isMinimalRecovery }),
    [hasModule, isReadOnlyModule, isMinimalRecovery],
  );

  const [selectedSiteId, setSelectedSiteId] = useState('all');
  const [refreshIntervalSec, setRefreshIntervalSec] = useState<number>(autoRefreshEnabled ? 30 : 0);
  const [refreshTick, setRefreshTick] = useState(0);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [panel, setPanel] = useState<'apps' | 'overview' | 'device' | 'alert' | null>(null);
  const [selectedDevice, setSelectedDevice] = useState<LiveDeviceRow | null>(null);
  const [selectedAlert, setSelectedAlert] = useState<LiveAlertRow | null>(null);
  const [sources, setSources] = useState(initialSources);
  const [assetSummaryState, setAssetSummaryState] = useState<LoadState<AssetLedgerSummary>>({ status: 'loading', value: null });
  const [dcimSummaryState, setDcimSummaryState] = useState<LoadState<DcimLedgerSummary>>({ status: 'loading', value: null });
  const [pageUpdatedAt, setPageUpdatedAt] = useState<string | null>(null);

  const dcimPermissions = useMemo(() => resolveDcimPermissions(userRole, currentUser as any), [userRole, currentUser]);

  const visibleApps = useMemo(() => {
    const navItems = flattenNavItems(navConfig as unknown as NavItemLike[]);
    return apps.flatMap((app) => {
      if (app.id === 'dcim') {
        if (!dcimAllowed || !hasAnyDcimPermission(dcimPermissions)) return [];
        return [{ ...app, path: resolveDefaultDcimPath(dcimPermissions) || '/dcim/overview' }];
      }
      if (!isNavItemEntitled({ path: app.path }, entitlements)) return [];
      if (app.id === 'ai' && role !== 'Administrator') {
        const copilot = navItems.find((item) => item.path === '/ai/copilot');
        return copilot && canViewNavItem(copilot, role, currentUser as any, entitlements) ? [{ ...app, path: '/ai/copilot' }] : [];
      }
      const navItem = navItems.find((item) => item.path === app.path);
      return !navItem || canViewNavItem(navItem, role, currentUser as any, entitlements) ? [app] : [];
    });
  }, [dcimAllowed, dcimPermissions, role, currentUser, entitlements]);

  useEffect(() => {
    if (!isAuthenticated || systemLoading || isMinimalRecovery) {
      setSources(initialSources());
      setAssetSummaryState({ status: 'loading', value: null });
      setDcimSummaryState({ status: 'loading', value: null });
      setPageUpdatedAt(null);
      return;
    }
    let requestInFlight = false;
    const controller = new AbortController();
    const siteQuery = encodeURIComponent(selectedSiteId);
    const refreshSource = async <K extends keyof typeof sources>(key: K, request: Promise<(typeof sources)[K]>) => {
      const result = await request;
      if (!controller.signal.aborted) {
        setSources((previous) => ({ ...previous, [key]: result }));
      }
    };
    const refresh = async () => {
      if (requestInFlight || controller.signal.aborted) return;
      requestInFlight = true;
      setIsRefreshing(true);
      if (!monitoringAllowed) {
        const tasks: Promise<void>[] = [];
        if (cmdbAllowed) {
          tasks.push(
            loadSource<AssetLedgerSummary>('/api/assets/summary', controller.signal).then((result) => {
              if (!controller.signal.aborted) setAssetSummaryState(result);
            }),
          );
        }
        if (dcimAllowed) {
          tasks.push(
            loadSource<{ data?: DcimLedgerSummary } & DcimLedgerSummary>('/api/dcim/overview/summary', controller.signal).then((result) => {
              if (controller.signal.aborted) return;
              if (result.status === 'ready' && result.value) {
                const unwrapped = (result.value.data && isRecord(result.value.data) ? result.value.data : result.value) as DcimLedgerSummary;
                setDcimSummaryState({ status: 'ready', value: unwrapped });
              } else {
                setDcimSummaryState({ status: result.status, value: null, reason: result.reason });
              }
            }),
          );
        }
        await Promise.all(tasks);
        if (!controller.signal.aborted) {
          setPageUpdatedAt(new Date().toISOString());
          setIsRefreshing(false);
        }
        requestInFlight = false;
        return;
      }
      const tasks: Promise<void>[] = [
        refreshSource('devices', loadSource<DeviceSummary>('/api/devices/summary?asset_type=all&site_id=' + siteQuery, controller.signal)),
        refreshSource('alerts', loadSource<AlertSummary>('/api/alerts/summary?site_id=' + siteQuery, controller.signal)),
        refreshSource('recentAlerts', loadSource<{ items?: LiveAlertRow[]; total?: number }>('/api/alerts?status=unresolved&page=1&page_size=5&include_filters=false&site_id=' + siteQuery, controller.signal)),
        refreshSource('recentDevices', loadSource<{ items?: LiveDeviceRow[]; total?: number }>('/api/devices?mode=light&page=1&page_size=5&sort_key=offline_first&sort_direction=asc&include_counts=false&site_id=' + siteQuery, controller.signal)),
      ];
      if (enterpriseAllowed) {
        tasks.push(refreshSource('workOrders', loadSource<{ data?: ChangeOrderSummary; as_of?: string }>('/api/change-orders/summary', controller.signal)));
      }
      if (configAllowed) {
        tasks.push(refreshSource('drift', loadSource<DriftSummary>('/api/config-drift/summary?site_id=' + siteQuery, controller.signal)));
        tasks.push(refreshSource('backups', loadSource<BackupSummary>('/api/configs/backup-failures-summary?site_id=' + siteQuery, controller.signal)));
      }
      if (automationAllowed) {
        tasks.push(refreshSource('automation', loadSource<AutomationSummary>('/api/playbooks/summary?site_id=all', controller.signal)));
      }
      await Promise.all(tasks);
      if (!controller.signal.aborted) {
        setPageUpdatedAt(new Date().toISOString());
        setIsRefreshing(false);
      }
      requestInFlight = false;
    };
    setSources(initialSources());
    setAssetSummaryState({ status: 'loading', value: null });
    setDcimSummaryState({ status: 'loading', value: null });
    void refresh();
    const effectiveIntervalMs = autoRefreshEnabled && refreshIntervalSec > 0 ? refreshIntervalSec * 1000 : 0;
    const timer = effectiveIntervalMs > 0
      ? window.setInterval(() => { if (typeof document === 'undefined' || !document.hidden) void refresh(); }, effectiveIntervalMs)
      : undefined;
    const onVisibility = () => { if (effectiveIntervalMs > 0 && !document.hidden) void refresh(); };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      controller.abort();
      setIsRefreshing(false);
      if (timer !== undefined) window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [isAuthenticated, systemLoading, isMinimalRecovery, monitoringAllowed, cmdbAllowed, dcimAllowed, configAllowed, automationAllowed, enterpriseAllowed, autoRefreshEnabled, refreshIntervalSec, refreshTick, selectedSiteId]);

  const sites = Array.isArray(sources.devices.value?.sites) ? sources.devices.value.sites : [];
  const selectedSite = sites.find((site) => site.site_id === selectedSiteId);
  const selectedSiteName = selectedSite?.site_name || '';

  const deviceCounts = useMemo(() => {
    const value = sources.devices.value;
    if (sources.devices.status !== 'ready' || !value) return null;
    const total = countValue(value.total);
    const online = countValue(value.online);
    const offline = countValue(value.offline);
    const pending = countValue(value.pending);
    const unknown = countValue(value.unknown);
    if (total === null || online === null || offline === null || pending === null || unknown === null) return null;
    if (online + offline + pending + unknown !== total) return null;
    return { total, online, offline, unknown: total - online - offline };
  }, [sources.devices]);

  const alertCounts = useMemo(() => {
    const value = sources.alerts.value;
    if (sources.alerts.status !== 'ready' || !value) return null;
    const total = countValue(value.open_count);
    const critical = countValue(value.critical_open);
    const major = countValue(value.major_open);
    const warning = countValue(value.warning_open);
    if (total === null || critical === null || major === null || warning === null) return null;
    return { total, critical, major, warning };
  }, [sources.alerts]);

  const orderCounts = useMemo(() => {
    const value = sources.workOrders.value?.data;
    if (sources.workOrders.status !== 'ready' || !value) return null;
    const personal = countValue(value.my_todo_count);
    const team = countValue(value.group_todo_count);
    return personal === null || team === null ? null : { personal, team };
  }, [sources.workOrders]);

  const driftSummary = sources.drift.value;
  const driftValue = sources.drift.status === 'ready' && driftSummary?.status === 'ready' ? countValue(driftSummary.drifted) : null;
  const backupValue = sources.backups.status === 'ready' && sources.backups.value?.status === 'ready' ? countValue(sources.backups.value?.failed_devices) : null;
  const automationValue = sources.automation.status === 'ready' && sources.automation.value?.status === 'ready' ? countValue(sources.automation.value?.failed_count) : null;

  const platformData = hostResources;
  const platformState = !isAdministrator ? 'forbidden' : hostResources ? 'ready' : pageUpdatedAt ? 'error' : 'loading';
  const platformUpdatedAt = platformData?.updated_at || '';
  const platformAgeMs = platformUpdatedAt ? Date.now() - new Date(platformUpdatedAt).getTime() : Number.POSITIVE_INFINITY;
  const platformFresh = Number.isFinite(platformAgeMs) && platformAgeMs >= 0 && platformAgeMs <= 5 * 60 * 1000;
  const platformMetricsValid = Boolean(
    platformData?.metrics_available
      && [platformData.cpu_percent, platformData.memory_percent, platformData.disk_percent].every(
        (value) => typeof value === 'number' && Number.isFinite(value),
      ),
  );
  const platformStatusKnown = Boolean(platformData && ['healthy', 'degraded', 'critical'].includes(platformData.status));
  const platformValue = platformState === 'ready' && platformFresh && platformMetricsValid && platformStatusKnown ? platformData.status : null;

  const siteQueryString = selectedSiteId === 'all' ? '' : '&site_id=' + encodeURIComponent(selectedSiteId);
  const alertPath = '/alerts/desk?status=unresolved' + siteQueryString;
  const offlinePath = '/assets/network-devices?status=offline&site_id=' + encodeURIComponent(selectedSiteId)
    + (selectedSiteName ? '&site_name=' + encodeURIComponent(selectedSiteName) : '');
  const driftPath = '/config/drift?site_id=' + encodeURIComponent(selectedSiteId);
  const backupPath = sources.backups.value?.run_id
    ? '/config/backup?run_id=' + encodeURIComponent(sources.backups.value.run_id)
      + '&status=failed'
      + (selectedSiteName ? '&site=' + encodeURIComponent(selectedSiteName) : '')
    : '/config/backup';

  const dcimLinks = [
    { id: 'overview', label: zh ? '资源总览' : 'Resource overview', path: '/dcim/overview', allowed: dcimPermissions.overview },
    { id: 'rooms', label: zh ? '机房管理' : 'Rooms', path: '/dcim/rooms', allowed: dcimPermissions.rooms },
    { id: 'racks', label: zh ? '机柜管理' : 'Racks', path: '/dcim/racks', allowed: dcimPermissions.racks },
    { id: 'odf', label: zh ? '光配管理' : 'ODF', path: '/dcim/odf', allowed: dcimPermissions.odf },
  ].filter((item) => item.allowed);

  const appById = new Map(visibleApps.map((app) => [app.id, app]));
  const groups = [
    { id: 'network', label: zh ? '网络运维' : 'Network Operations', appIds: ['monitor', 'alerts', 'topology', 'access'] },
    { id: 'assets', label: zh ? '资源与资产' : 'Resources & Assets', appIds: ['assets', 'cmdb', 'ipam'] },
    { id: 'infrastructure', label: zh ? '基础设施' : 'Infrastructure', appIds: [] },
    { id: 'management', label: zh ? '管理与智能' : 'Management & Intelligence', appIds: ['config', 'automation', 'tickets', 'capacity', 'ai', 'platform'] },
  ];

  const quickActions = [
    { label: zh ? '快速登录' : 'Quick login', path: appById.get('access')?.path, icon: Terminal, tone: 'blue' },
    { label: zh ? '添加设备' : 'Add device', path: appById.get('assets')?.path, icon: CirclePlus, tone: 'emerald' },
    { label: zh ? '实时监控' : 'Live monitoring', path: appById.get('monitor')?.path, icon: Activity, tone: 'cyan' },
    { label: zh ? '查看告警' : 'View alerts', path: appById.get('alerts')?.path, icon: Bell, tone: 'rose' },
    { label: zh ? '配置差异' : 'Config diff', path: appById.has('config') ? '/config/diff' : undefined, icon: FileCode2, tone: 'amber' },
    { label: zh ? '智能排障' : 'AI troubleshooting', path: appById.get('ai')?.path, icon: Bot, tone: 'violet' },
  ].filter(action => !!action.path);

  const displayCount = (value: number | null, state: LoadState<unknown>) => {
    if (value !== null) return value.toLocaleString(zh ? 'zh-CN' : 'en-US');
    if (state.status === 'loading') return zh ? '读取中' : 'Loading';
    return '—';
  };
  const valueReason = (state: LoadState<unknown>, detail?: string) => {
    if (state.status !== 'ready') return sourceMessage(state, zh);
    if (detail) return detail;
    return '';
  };
  const sourceUpdated = (state: LoadState<unknown>, asOf?: string | null) => {
    if (state.status !== 'ready') return valueReason(state);
    const updatedAt = formatTime(asOf, zh);
    return updatedAt === '—' ? (zh ? '更新时间未知' : 'Update time unknown') : (zh ? '数据截至 ' : 'Updated ') + updatedAt;
  };

  const platformLabel = platformValue === 'healthy'
    ? (zh ? '正常' : 'Healthy')
    : platformValue === 'degraded'
      ? (zh ? '有异常' : 'Degraded')
      : platformValue === 'critical'
        ? (zh ? '严重异常' : 'Critical')
        : null;

  const platformReason = platformState === 'loading'
    ? (zh ? '正在读取健康采样' : 'Loading health sample')
    : platformState === 'forbidden'
      ? (zh ? '无权查看平台健康' : 'No permission to view platform health')
      : platformState === 'error'
        ? (zh ? '健康采样暂不可用' : 'Health sample unavailable')
        : !platformData?.updated_at
          ? (zh ? '尚无健康采样' : 'No health sample yet')
          : !platformFresh
            ? (zh ? '健康采样已过期' : 'Health sample is stale')
            : !platformMetricsValid
              ? (zh ? '健康指标不可用' : 'Health metrics unavailable')
              : !platformStatusKnown
                ? (zh ? '平台健康状态未知' : 'Platform health status is unknown')
                : (zh ? '健康检查状态' : 'Health check status');

  // Asset-only and DCIM workspace card styles.
  const kpiPalette: Record<string, { bg: string; icon: string; link: string; border: string }> = {
    blue: {
      bg: 'bg-gradient-to-br from-[#eef5ff] via-[#f6faff] to-white dark:from-blue-950/45 dark:via-slate-900/90 dark:to-slate-900',
      border: 'border-blue-200/75 dark:border-blue-500/25',
      icon: 'bg-[#2563eb] text-white shadow-sm shadow-blue-500/30',
      link: 'text-blue-600 dark:text-blue-400',
    },
    purple: {
      bg: 'bg-gradient-to-br from-[#f3f0ff] via-[#f9f7ff] to-white dark:from-violet-950/45 dark:via-slate-900/90 dark:to-slate-900',
      border: 'border-violet-200/75 dark:border-violet-500/25',
      icon: 'bg-[#7c3aed] text-white shadow-sm shadow-violet-500/30',
      link: 'text-violet-600 dark:text-violet-400',
    },
    rose: {
      bg: 'bg-gradient-to-br from-[#fff1f2] via-[#fff7f7] to-white dark:from-rose-950/45 dark:via-slate-900/90 dark:to-slate-900',
      border: 'border-rose-200/75 dark:border-rose-500/25',
      icon: 'bg-[#e11d48] text-white shadow-sm shadow-rose-500/30',
      link: 'text-rose-600 dark:text-rose-400',
    },
    teal: {
      bg: 'bg-gradient-to-br from-[#ecfdf5] via-[#f4fdf9] to-white dark:from-emerald-950/45 dark:via-slate-900/90 dark:to-slate-900',
      border: 'border-emerald-200/75 dark:border-emerald-500/25',
      icon: 'bg-[#10b981] text-white shadow-sm shadow-emerald-500/30',
      link: 'text-emerald-600 dark:text-emerald-400',
    },
    sky: {
      bg: 'bg-gradient-to-br from-[#ecfeff] via-[#f5feff] to-white dark:from-cyan-950/45 dark:via-slate-900/90 dark:to-slate-900',
      border: 'border-cyan-200/75 dark:border-cyan-500/25',
      icon: 'bg-[#0891b2] text-white shadow-sm shadow-cyan-500/30',
      link: 'text-cyan-600 dark:text-cyan-400',
    },
    slate: {
      bg: 'bg-gradient-to-br from-slate-100/80 via-slate-50/50 to-white dark:from-slate-800/60 dark:via-slate-900 dark:to-slate-900',
      border: 'border-slate-200/80 dark:border-slate-700',
      icon: 'bg-slate-500 text-white shadow-sm',
      link: 'text-slate-600 dark:text-slate-400',
    },
  };

  const shortcutChipTone: Record<string, string> = {
    blue: 'bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-300',
    emerald: 'bg-emerald-50 text-emerald-600 dark:bg-emerald-500/15 dark:text-emerald-300',
    cyan: 'bg-cyan-50 text-cyan-600 dark:bg-cyan-500/15 dark:text-cyan-300',
    rose: 'bg-rose-50 text-rose-600 dark:bg-rose-500/15 dark:text-rose-300',
    amber: 'bg-amber-50 text-amber-600 dark:bg-amber-500/15 dark:text-amber-300',
    violet: 'bg-violet-50 text-violet-600 dark:bg-violet-500/15 dark:text-violet-300',
  };

  // Pilot / CMDB + DCIM only mode (zero monitoring/alert/config/playbook calls)
  if (!monitoringAllowed) {
    const assetData = assetSummaryState.status === 'ready' ? assetSummaryState.value : null;
    const networkCount = countValue(assetData?.by_type?.network_device) ?? 0;
    const serverCount = countValue(assetData?.by_type?.server) ?? 0;
    const dumbCount = countValue(assetData?.by_type?.dumb_device) ?? 0;
    const assetTotal = assetData ? (countValue(assetData.total) ?? (networkCount + serverCount + dumbCount)) : null;
    const dcimData = dcimSummaryState.status === 'ready' ? dcimSummaryState.value : null;
    const pilotCards: Array<{
      id: string;
      label: string;
      value: string;
      detail: string;
      icon: React.ComponentType<{ size?: number; className?: string }>;
      tone: string;
      path?: string;
    }> = [
      ...(cmdbAllowed ? [{
        id: 'assets-total',
        label: zh ? '纳管资产' : 'Managed Assets',
        value: displayCount(assetTotal, assetSummaryState),
        detail: assetData
          ? (zh ? `网络设备 ${networkCount} · 服务器 ${serverCount}${dumbCount > 0 ? ` · 哑设备 ${dumbCount}` : ''}` : `Network ${networkCount} · Servers ${serverCount}${dumbCount > 0 ? ` · Dumb ${dumbCount}` : ''}`)
          : valueReason(assetSummaryState),
        icon: Server,
        tone: 'blue',
        path: '/assets/dashboard',
      }] : []),
      ...(dcimAllowed ? [
        {
          id: 'dcim-racks',
          label: zh ? '机柜与空间' : 'Racks & Space',
          value: displayCount(countValue(dcimData?.counts?.racks), dcimSummaryState),
          detail: dcimData
            ? (zh ? `站点 ${countValue(dcimData.counts?.sites) ?? 0} · 机房 ${countValue(dcimData.counts?.rooms) ?? 0} · U 位利用率 ${dcimData.u_capacity?.utilization_pct != null ? `${dcimData.u_capacity.utilization_pct.toFixed(1)}%` : '—'}` : `Sites ${countValue(dcimData.counts?.sites) ?? 0} · Rooms ${countValue(dcimData.counts?.rooms) ?? 0} · U ${dcimData.u_capacity?.utilization_pct != null ? `${dcimData.u_capacity.utilization_pct.toFixed(1)}%` : '—'}`)
            : valueReason(dcimSummaryState),
          icon: Building2,
          tone: 'sky',
          path: resolveDefaultDcimPath(dcimPermissions) || '/dcim/overview',
        },
        {
          id: 'dcim-odf',
          label: zh ? 'ODF 配线架' : 'ODF Frames',
          value: displayCount(countValue(dcimData?.odf?.frames), dcimSummaryState),
          detail: dcimData
            ? (zh ? `已占纤芯 ${countValue(dcimData.odf?.occupied_ports) ?? 0} / ${countValue(dcimData.odf?.total_ports) ?? 0}` : `Ports ${countValue(dcimData.odf?.occupied_ports) ?? 0} / ${countValue(dcimData.odf?.total_ports) ?? 0}`)
            : valueReason(dcimSummaryState),
          icon: Cable,
          tone: 'teal',
          path: '/dcim/odf',
        },
      ] : []),
      {
        id: 'license',
        label: zh ? '授权状态' : 'License Status',
        value: isMinimalRecovery ? (zh ? '待激活' : 'Recovery') : isExpiredReadonly ? (zh ? '只读保护' : 'Read-only') : (zh ? '已授权' : 'Licensed'),
        detail: isExpiredReadonly ? (zh ? 'CMDB 资产仅限只读查询' : 'CMDB read-only access') : (zh ? '查看模块与配额' : 'View modules & quotas'),
        icon: ShieldCheck,
        tone: isMinimalRecovery || isExpiredReadonly ? 'rose' : 'purple',
        path: '/management/license',
      },
    ];
    const pilotQuickActions = [
      ...(cmdbAllowed ? [{ label: zh ? '资产台账' : 'Asset Ledger', path: '/assets/dashboard', icon: Server, tone: 'blue' }] : []),
      ...(dcimAllowed ? dcimLinks.map((l) => ({ label: l.label, path: l.path, icon: Building2, tone: 'cyan' })) : []),
      { label: zh ? '授权管理' : 'License Management', path: '/management/license', icon: ShieldCheck, tone: 'violet' },
    ];
    return (
      <div className="mx-auto w-full max-w-[1640px] min-w-0 space-y-3.5 px-3.5 py-3.5 sm:px-5 sm:py-4">
        <header className="flex flex-col gap-2 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] px-4 py-2.5 shadow-xs sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 flex flex-wrap items-center gap-2">
            <h1 className="text-base font-bold tracking-tight text-[var(--heading-text)] sm:text-lg">
              {zh ? '资产与基础设施工作台' : 'Assets & Infrastructure Hub'}
            </h1>
            {isExpiredReadonly && (
              <span className="rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-800 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-200">
                {zh ? 'CMDB 只读模式' : 'CMDB Read-Only'}
              </span>
            )}
            <span className="text-xs text-[var(--muted-text)]">
              {dcimAllowed
                ? (zh ? '资产台账与 DCIM 空间管理' : 'CMDB assets & DCIM space management')
                : (zh ? '资产台账（CMDB）' : 'CMDB asset ledger')}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <span className="inline-flex h-7 items-center gap-1.5 rounded-lg bg-[var(--ui-surface-muted)] px-2.5 text-xs text-[var(--dim-text)]" title={pageUpdatedAt || ''}>
              <RefreshCw size={11} className={isRefreshing ? 'animate-spin' : ''} aria-hidden="true" />
              {pageUpdatedAt ? (zh ? '更新于 ' : 'Updated ') + formatTime(pageUpdatedAt, zh) : (zh ? '等待数据' : 'Waiting for data')}
            </span>
            <button
              type="button"
              onClick={() => setRefreshTick((v) => v + 1)}
              aria-label={zh ? '手动刷新' : 'Refresh'}
              className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--card-border)] bg-[var(--card-bg)] text-[var(--muted-text)] transition hover:border-blue-300 hover:text-blue-600"
            >
              <RefreshCw size={12} className={isRefreshing ? 'animate-spin' : ''} aria-hidden="true" />
            </button>
          </div>
        </header>
        <section aria-label={zh ? '资产与空间指标' : 'Asset and space metrics'} className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {pilotCards.map((card) => {
            const Icon = card.icon;
            const pal = kpiPalette[card.tone] || kpiPalette.blue;
            const classes = `group min-w-0 rounded-xl border p-4 text-left shadow-xs transition-all ${pal.bg} ${pal.border}`;
            const inner = (
              <>
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${pal.icon}`}>
                      <Icon size={16} aria-hidden="true" />
                    </span>
                    <span className="truncate text-sm font-bold text-[var(--heading-text)]">{card.label}</span>
                  </div>
                  {card.path && <span className={`shrink-0 text-xs font-medium ${pal.link}`}>{zh ? '详情' : 'Details'}</span>}
                </div>
                <div className="mt-3 text-2xl font-bold tracking-tight tabular-nums text-[var(--heading-text)]">{card.value}</div>
                <div className="mt-1.5 text-xs text-[var(--muted-text)]">{card.detail || '—'}</div>
              </>
            );
            return card.path ? (
              <button key={card.id} type="button" onClick={() => navigate(card.path!)} className={classes + ' w-full hover:-translate-y-0.5 hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500'}>
                {inner}
              </button>
            ) : (
              <div key={card.id} className={classes}>{inner}</div>
            );
          })}
        </section>
        <section className="grid grid-cols-1 gap-3 lg:grid-cols-2" aria-label={zh ? '常用入口' : 'Quick actions'}>
          <div className="min-w-0 overflow-hidden rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] shadow-xs">
            <div className="border-b border-[var(--card-border)] px-4 py-2.5">
              <h2 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '常用快捷入口' : 'Quick Actions'}</h2>
            </div>
            <div className="grid grid-cols-2 gap-2 p-3.5 sm:grid-cols-3">
              {pilotQuickActions.map((action) => {
                const Icon = action.icon;
                return (
                  <button key={action.path} type="button" onClick={() => navigate(action.path)} className="flex min-h-10 min-w-0 items-center gap-2 rounded-lg border border-[var(--card-border)] px-2.5 text-left text-xs font-medium text-[var(--heading-text)] transition hover:border-blue-300 hover:bg-blue-50/40 dark:hover:bg-blue-500/10">
                    <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-md ${shortcutChipTone[action.tone] || shortcutChipTone.blue}`}>
                      <Icon size={13} aria-hidden="true" />
                    </span>
                    <span className="truncate">{action.label}</span>
                  </button>
                );
              })}
            </div>
          </div>
          <div className="min-w-0 overflow-hidden rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] shadow-xs">
            <div className="border-b border-[var(--card-border)] px-4 py-2.5">
              <h2 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '已授权功能' : 'Authorized Modules'}</h2>
            </div>
            <div className="grid grid-cols-1 gap-1 p-3 sm:grid-cols-2">
              {visibleApps.map((entry) => {
                const Icon = entry.icon;
                return (
                  <button key={entry.id} type="button" onClick={() => navigate(entry.path)} className="group flex min-h-9 min-w-0 items-center justify-between gap-2 rounded-md px-2 text-left text-xs text-[var(--heading-text)] transition hover:bg-blue-50/60 hover:text-blue-700 dark:hover:bg-blue-500/10 dark:hover:text-blue-300">
                    <span className="flex min-w-0 items-center gap-2">
                      <Icon size={13} className="shrink-0 text-[var(--dim-text)]" aria-hidden="true" />
                      <span className="truncate">{zh ? entry.label : entry.labelEn}</span>
                    </span>
                    <ArrowUpRight size={11} className="shrink-0 text-[var(--dim-text)] opacity-0 transition group-hover:opacity-100" aria-hidden="true" />
                  </button>
                );
              })}
            </div>
          </div>
        </section>
      </div>
    );
  }

  const liveAlerts = Array.isArray(sources.recentAlerts.value?.items) ? sources.recentAlerts.value.items.slice(0, 5) : [];
  const liveDevices = Array.isArray(sources.recentDevices.value?.items)
    ? [...sources.recentDevices.value.items].sort((a, b) => {
      const rank = (s?: string) => {
        const v = String(s || '').toLowerCase();
        return v === 'offline' ? 0 : v === 'warning' ? 1 : v === 'unknown' ? 2 : v === 'pending' ? 3 : v === 'online' ? 4 : 5;
      };
      return rank(a.status) - rank(b.status);
    }).slice(0, 5)
    : [];
  const platformBuckets = (Array.isArray(sources.devices.value?.by_platform) ? sources.devices.value.by_platform : [])
    .filter((b) => typeof b.count === 'number' && b.count > 0)
    .sort((a, b) => (b.count || 0) - (a.count || 0));
  const maxPlatformCount = Math.max(1, ...platformBuckets.map((b) => b.count || 0));

  const licensedModules = Array.isArray(systemInfo?.license?.modules) ? systemInfo.license.modules : [];
  const sortedSites = [...sites].sort((a, b) => (b.device_count || 0) - (a.device_count || 0));
  const maxSiteCount = sortedSites[0]?.device_count || 1;

  const L = (cn: string, en: string) => zh ? cn : en;
  const format = (n: number) => n.toLocaleString(zh ? 'zh-CN' : 'en-US');
  const devicePath = '/assets/network-devices?site_id=' + encodeURIComponent(selectedSiteId)
    + (selectedSiteName ? '&site_name=' + encodeURIComponent(selectedSiteName) : '');
  const automationPath = '/automation/history?source=playbook&status=failed&window_hours=24';
  const openApps = () => setPanel('apps');
  const closePanel = () => setPanel(null);
  const go = (path: string) => { closePanel(); navigate(path); };
  const showDevice = (device: LiveDeviceRow) => {
    setSelectedDevice(device);
    setPanel('device');
  };
  const countsError = valueReason(sources.devices, deviceCounts ? undefined : L('设备状态统计不完整', 'Incomplete device summary'));
  const alertsError = valueReason(sources.alerts, alertCounts ? undefined : L('告警统计不完整', 'Incomplete alert summary'));
  const driftError = valueReason(sources.drift, driftValue === null ? driftSummary?.reason || L('配置统计不可用', 'Config unavailable') : undefined);
  const backupError = valueReason(sources.backups, backupValue === null ? L('备份统计不可用', 'Backup unavailable') : undefined);
  const orderError = valueReason(sources.workOrders, orderCounts ? undefined : L('工单统计不完整', 'Incomplete order summary'));
  const deviceDetails = deviceCounts
    ? L('在线 ' + format(deviceCounts.online) + ' · 离线 ' + format(deviceCounts.offline) + ' · 未知 ' + format(deviceCounts.unknown),
        format(deviceCounts.online) + ' online · ' + format(deviceCounts.offline) + ' offline · ' + format(deviceCounts.unknown) + ' unknown')
    : countsError;
  const alertDetails = alertCounts
    ? L('严重 ' + alertCounts.critical + ' · 重要 ' + alertCounts.major + ' · 提醒 ' + alertCounts.warning,
        alertCounts.critical + ' critical · ' + alertCounts.major + ' major · ' + alertCounts.warning + ' warning')
    : alertsError;
  const driftShortNote = driftSummary?.status === 'unavailable'
    ? L('未扫描', 'Not scanned')
    : driftSummary?.status === 'stale'
      ? L('结果已过期', 'Stale')
      : driftError;
  const configDetails = [
    driftValue === null ? driftShortNote : L('漂移 ' + driftValue + ' 台', driftValue + ' drifted'),
    backupValue === null ? backupError : L('备份失败 ' + backupValue + ' 台', backupValue + ' failed backups'),
  ].join(' · ');
  const configTooltip = [
    driftValue === null ? driftError : L('漂移 ' + driftValue + ' 台', driftValue + ' drifted'),
    backupValue === null ? backupError : L('备份失败 ' + backupValue + ' 台', backupValue + ' failed backups'),
  ].join(' · ');
  const deviceTime = sourceUpdated(sources.devices, sources.devices.value?.as_of);
  const alertsTime = sourceUpdated(sources.alerts, sources.alerts.value?.as_of);
  const driftTime = sources.drift.status === 'ready' && driftSummary?.status === 'unavailable'
    ? L('暂无扫描结果', 'No scan yet')
    : sourceUpdated(sources.drift, driftSummary?.as_of);
  const settings = [
    [L('纳管设备', 'Managed devices'), deviceTime],
    [L('活动告警', 'Active alerts'), alertsTime],
    ...(configAllowed ? [[L('配置漂移', 'Drift'), driftTime],
      [L('备份失败', 'Backups'), sourceUpdated(sources.backups, sources.backups.value?.as_of)]] : []),
    ...(enterpriseAllowed ? [[L('待处理工单', 'Orders'), sourceUpdated(sources.workOrders, sources.workOrders.value?.as_of)]] : []),
    ...(automationAllowed ? [[L('自动化', 'Automation'), sourceUpdated(sources.automation, sources.automation.value?.as_of)]] : []),
  ];
  const outdated = settings.some(([, time]) => time === L('更新时间未知', 'Update time unknown'));
  const metrics = [
    { icon: Server, title: L('设备在线率', 'Online rate'), path: devicePath,
      value: deviceCounts?.total ? (100 * deviceCounts.online / deviceCounts.total).toFixed(2) : '—',
      unit: deviceCounts?.total ? '%' : '', note: deviceCounts
        ? L(format(deviceCounts.online) + ' 在线 / ' + format(deviceCounts.total) + ' 纳管', format(deviceCounts.online) + ' of ' + format(deviceCounts.total) + ' online') : countsError,
      tooltip: deviceDetails + ' · ' + deviceTime },
    { icon: WifiOff, title: L('离线设备', 'Offline devices'), path: offlinePath,
      value: displayCount(deviceCounts?.offline ?? null, sources.devices), danger: !!deviceCounts?.offline,
      note: deviceCounts ? L('另有 ' + deviceCounts.unknown + ' 台状态未知', deviceCounts.unknown + ' unknown') : countsError, tooltip: deviceTime },
    { icon: Bell, title: L('活动告警', 'Active alerts'), path: alertPath,
      value: displayCount(alertCounts?.total ?? null, sources.alerts), danger: !!alertCounts?.critical,
      note: alertDetails, tooltip: alertsTime },
    ...(configAllowed ? [{ icon: FileDiff, title: L('配置漂移', 'Config drift'), path: driftPath,
      value: displayCount(driftValue, sources.drift), note: configDetails, tooltip: configTooltip }] : []),
    ...(enterpriseAllowed ? [{ icon: ClipboardList, title: L('我的待办', 'My approvals'), path: '/change-orders/my-todo',
      value: displayCount(orderCounts?.personal ?? null, sources.workOrders), note: orderCounts
        ? L('团队待办 ' + orderCounts.team, orderCounts.team + ' team approvals') : orderError, tooltip: L('全部授权工单范围', 'All permitted orders') }] : []),
  ];
  const jobs = [
    { icon: ServerOff, title: L('离线设备', 'Offline devices'), label: L('查看离线设备', 'View offline devices'),
      value: deviceCounts?.offline, ready: sources.devices.status === 'ready', path: offlinePath, reason: countsError, tone: 'red' },
    ...(configAllowed ? [
      { icon: FileDiff, title: L('配置漂移', 'Configuration drift'), label: L('查看配置漂移', 'View config drift'),
        value: driftValue, ready: sources.drift.status === 'ready', path: driftPath, reason: driftError, tone: 'amber' },
      { icon: ArchiveX, title: L('备份失败', 'Failed backups'), label: L('查看备份失败', 'View backup failures'),
        value: backupValue, ready: sources.backups.status === 'ready', path: backupPath, reason: backupError, tone: 'amber' },
    ] : []),
    ...(automationAllowed ? [{ icon: Workflow, title: L('自动化任务失败', 'Failed playbooks'), label: L('查看失败作业', 'View failed playbooks'),
      value: automationValue, ready: sources.automation.status === 'ready', path: automationPath, reason: valueReason(sources.automation), tone: 'amber' }] : []),
    ...(enterpriseAllowed ? [{ icon: ClipboardList, title: L('待审批变更工单', 'My approvals'), label: L('个人待办', 'My todo'),
      value: orderCounts?.personal, ready: sources.workOrders.status === 'ready', path: '/change-orders/my-todo', reason: orderError, tone: 'blue' }] : []),
  ];
  const navGroups = groups.flatMap(group => {
    const entries: Pick<AppEntry, 'id' | 'path' | 'label' | 'icon'>[] = group.id === 'infrastructure'
      ? (appById.has('dcim') ? dcimLinks.map(item => ({ ...item, icon: Building2 })) : [])
      : group.appIds.flatMap(id => {
        const app = appById.get(id);
        return app ? [{ ...app, label: L(app.label, app.labelEn) }] : [];
      });
    return entries.length ? [{ ...group, entries }] : [];
  });
  const alertCount = alertCounts?.total;
  const countText = (value?: number | null) => value == null ? '—' : format(value);
  return (
    <>
      <div className="nxh-page">
        <div className="nxh-heading">
          <h1>{L('网络运行总览', 'Network overview')}</h1>
          <button onClick={() => setPanel('overview')} className="nxh-updated" title={L('查看各数据源时间与分布', 'Source timestamps and distribution')}>
            {outdated ? L('更新时间未知', 'Update time unknown') : pageUpdatedAt ? L('刷新于 ', 'Refreshed ') + formatTime(pageUpdatedAt, zh) : L('同步中', 'Syncing')}
          </button>
          {isAdministrator && (
            <button type="button" className={'nxh-health ' + (platformValue || '')} title={platformReason} onClick={() => setPanel('overview')}>
              <span>{L('平台状态', 'Platform')}</span><b>{platformLabel || '—'}</b>
              {!platformLabel && <small>{platformReason}</small>}
            </button>
          )}
          <div className="nxh-filters">
            <label><Layers3 size={15} /><select aria-label={L('站点范围', 'Site scope')} value={selectedSiteId} onChange={e => setSelectedSiteId(e.target.value)}>
              <option value="all">{L('全部授权站点', 'All authorized sites')}</option>
              {selectedSiteId !== 'all' && !selectedSite && <option value={selectedSiteId}>{selectedSiteId}</option>}
              {sites.map(site => <option key={site.site_id} value={site.site_id}>{site.site_name || site.site_id}</option>)}
            </select></label>
            {autoRefreshEnabled && <label><select aria-label={L('刷新间隔', 'Refresh interval')} value={refreshIntervalSec} onChange={e => setRefreshIntervalSec(Number(e.target.value))}>
              {[30, 60, 300, 0].map(seconds => <option key={seconds} value={seconds}>{seconds === 0 ? L('手动', 'Manual') : seconds === 30 ? L('30 秒', '30 s') : seconds / 60 + L(' 分钟', ' min')}</option>)}
            </select></label>}
            <button disabled={isRefreshing} aria-label={L('刷新数据', 'Refresh data')} onClick={() => setRefreshTick(n => n + 1)}><RefreshCw size={15} className={isRefreshing ? 'animate-spin' : ''} /></button>
          </div>
        </div>
        <section className="nxh-metrics" aria-label={L('核心指标', 'Key metrics')}>
          {metrics.map(({icon: Icon, title, path, value, note, tooltip, ...rest}) => (
            <button key={path} onClick={() => go(path)} title={tooltip}>
              <span><Icon size={16} />{title}</span>
              <strong className={'danger' in rest && rest.danger ? 'nxh-red' : ''}>{value}<em>{'unit' in rest ? rest.unit : ''}</em></strong>
              <small title={note}>{note}</small>
            </button>
          ))}
        </section>
        <section className="nxh-card nxh-alerts">
          <div className="nxh-title"><h2>{L('活动告警', 'Active alerts')}{alertCount != null && <small className={alertCount ? 'nxh-red' : ''}>{alertCount}</small>}</h2>
            <button aria-label={L('查看活动告警', 'View active alerts')} onClick={() => go(alertPath)}>{L('进入告警台', 'Alert desk')}<ArrowUpRight size={14} /></button>
          </div>
          <div className="nxh-alert-row nxh-labels"><span>{L('级别', 'Level')}</span><span>{L('告警内容', 'Alert')}</span><span>{L('设备名称', 'Device')}</span><span>{L('发生时间', 'Time')}</span></div>
          <div className="nxh-list">
            {liveAlerts.map(item => {
              const severity = String(item.severity || '').toLowerCase();
              const level = severity === 'critical' ? L('严重', 'Critical') : severity === 'major' ? L('重要', 'Major') :
                severity === 'warning' ? L('提醒', 'Warning') : L('其他', 'Other');
              return <button key={item.id} className="nxh-alert-row" onClick={() => { setSelectedAlert(item); setPanel('alert'); }}>
                <span className={'nxh-badge ' + severity}>{level}</span>
                <b title={item.title}>{item.title || '—'}</b>
                <span>{item.hostname || item.ip_address || L('平台事件', 'Platform')}</span>
                <time title={item.created_at}>{formatTime(item.created_at, zh)}</time>
                <ChevronRight size={14} />
              </button>;
            })}
            {!liveAlerts.length && <p className="nxh-empty">{sourceMessage(sources.recentAlerts, zh) ||
              (Array.isArray(sources.recentAlerts.value?.items) ? L('暂无活动告警', 'No active alerts') : L('告警列表不可用', 'Alerts unavailable'))}</p>}
          </div>
        </section>
        <section className="nxh-card nxh-jobs">
          <div className="nxh-title"><h2>{L('待处理事项', 'Needs attention')}</h2>
            {enterpriseAllowed && <button aria-label={L('团队待办', 'Team todo')} onClick={() => go('/change-orders/group-todo')}>{L('团队待办', 'Team tasks')}<ArrowUpRight size={14}/></button>}
          </div>
          <div className="nxh-list">
            {jobs.map(({ title, label, value, ready, icon: Icon, tone, path, reason }) => (
              <button key={label} className="nxh-job" aria-label={label} title={reason || title} disabled={!path || !ready} onClick={() => go(path)}>
                <span className={value ? 'nxh-' + tone : 'nxh-blue'}><Icon size={16}/></span>
                <b>{title}{(Icon === Workflow || Icon === ClipboardList) && <small>{Icon === Workflow ? L('24h · 全部', '24h · All') : L('个人', 'Mine')}</small>}</b>
                <strong>{countText(value)}</strong><ChevronRight size={14}/>
              </button>
            ))}
          </div>
        </section>
        <section className="nxh-card nxh-devices">
          <div className="nxh-title"><h2>{L('重点设备', 'Device status')}<small>{L('离线优先', 'Offline first')}</small></h2>
            <button onClick={() => go(devicePath)}>{L('全部设备', 'All devices')}<ArrowUpRight size={14}/></button>
          </div>
          <div className="nxh-device-row nxh-labels"><span>{L('设备名称', 'Device')}</span><span>{L('管理 IP', 'IP address')}</span><span>{L('CPU 使用率', 'CPU')}</span><span>{L('运行状态', 'Status')}</span></div>
          <div className="nxh-list">
            {liveDevices.map(dev => <DeviceRow key={dev.id} dev={dev} zh={zh} open={() => showDevice(dev)} />)}
            {!liveDevices.length && <p className="nxh-empty">{sourceMessage(sources.recentDevices, zh) ||
              (Array.isArray(sources.recentDevices.value?.items) ? L('暂无设备', 'No devices') : L('设备列表不可用', 'Devices unavailable'))}</p>}
          </div>
        </section>
        <section className="nxh-card nxh-shortcuts" aria-label={L('待处理与快捷入口', 'Tasks and shortcuts')}>
          <div className="nxh-title"><h2>{L('常用操作', 'Quick actions')}</h2>
            <button onClick={openApps}>{L('全部应用', 'All apps')}<ArrowUpRight size={14}/></button>
          </div>
          <div className="nxh-links">
            {quickActions.map(({ icon: Icon, label, path }) => <button key={path} onClick={() => go(path)}>
              <Icon size={20}/>{label}
            </button>)}
          </div>
        </section>
      </div>
      {panel && <HomeDialog onClose={closePanel} zh={zh} title={{
        apps: L('全部功能', 'All apps'), overview: L('运行详情', 'Overview details'),
        device: L('设备详情', 'Device details'), alert: L('告警详情', 'Alert details'),
      }[panel]}>
        {panel === 'apps' && <section aria-label={L('全部功能', 'All apps')}>
          {navGroups.map(group => <div key={group.id}><h3>{group.label}</h3><div className="nxh-apps">
            {group.entries.map(({ path, icon: Icon, label }) => <button key={path} onClick={() => go(path)}><Icon size={17}/>{label}</button>)}
          </div></div>)}
        </section>}
        {panel === 'device' && selectedDevice && <>
          <h3>{selectedDevice.hostname || selectedDevice.id}</h3>
          <DeviceRow dev={selectedDevice} zh={zh}/>
          <p>{formatPlatformShort(selectedDevice.platform)} · {selectedDevice.site || '—'}</p>
          <button className="nxh-go" onClick={() => go(devicePath)}>{L('查看设备清单', 'Open device inventory')}<ArrowUpRight size={15}/></button>
        </>}
        {panel === 'alert' && selectedAlert && <>
          <h3>{selectedAlert.title || '—'}</h3><p>{selectedAlert.hostname} {selectedAlert.ip_address}</p>
          <p>{selectedAlert.created_at ? new Date(selectedAlert.created_at).toLocaleString(zh ? 'zh-CN' : 'en-US') : '—'}</p>
          <p>{selectedAlert.message}</p>
          <button className="nxh-go" onClick={() => go(alertPath)}>{L('进入告警台', 'Open alert desk')}<ArrowUpRight size={15}/></button>
        </>}
        {panel === 'overview' && <>
          <h3>{L('数据更新时间', 'Data timestamps')}</h3>
          {settings.map(([label, value]) => <div className="nxh-pair" key={label}><span>{label}</span><span>{value}</span></div>)}
          <h3>{L('纳管设备', 'Managed devices')}</h3><p>{deviceDetails}</p>
          <h3>{L('站点分布', 'Sites')}</h3>
          {sortedSites.map(site => <div className="nxh-pair" key={site.site_id}><span>{site.site_name}</span>
            <meter min={0} max={maxSiteCount} value={site.device_count || 0}/>{countText(site.device_count)}</div>)}
          <h3>{L('平台分布', 'Device platforms')}</h3>
          {platformBuckets.map(b => <div className="nxh-pair" key={b.platform}><span>{formatPlatformShort(b.platform)}</span>
            <meter min={0} max={maxPlatformCount} value={b.count || 0}/>{countText(b.count)}</div>)}
          <h3>{L('告警级别占比', 'Alert severity')}</h3><p>{alertDetails}</p>
          {alertCounts && alertCounts.total > 0 && <div className="nxh-severity">
            {[alertCounts.critical, alertCounts.major, alertCounts.warning].map((value, index) =>
              <span key={index} style={{ width: (value / alertCounts.total * 100) + '%' }} />)}
          </div>}
          <h3>{L('平台信息', 'Platform information')}</h3>
          <p>{systemInfo?.system_name} {systemInfo?.version} · {systemInfo?.license?.edition || systemInfo?.edition}</p>
          {isAdministrator && <p>{platformReason} · {formatTime(platformUpdatedAt, zh)}</p>}
          <p>{licensedModules.map((key: string) => MODULE_LABELS[key]?.[zh ? 'zh' : 'en'] || key).join(' · ')}</p>
          {isAdministrator && <button className="nxh-go" onClick={() => go('/management/license')}>{L('授权详情', 'License details')}<ArrowUpRight size={15}/></button>}
        </>}
      </HomeDialog>}
    </>
  );
};

function DeviceRow({ dev, zh, open }: { dev: LiveDeviceRow; zh: boolean; open?: () => void }) {
  const status = String(dev.status || '').toLowerCase();
  const online = status === 'online';
  const offline = status === 'offline';
  const warning = status === 'warning';
  const value = dev.cpu_usage;
  const colStatus = String(dev.collection_status || '').toLowerCase();
  const telemetryConfirmed = dev.health_metrics_available === true
    || (dev.health_metrics_available === undefined && (
      colStatus === 'healthy'
      || colStatus === 'partial'
      || (colStatus === '' && typeof value === 'number' && value > 0)
    ));
  const cpu = !offline && telemetryConfirmed && typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100 ? value : null;
  const fields = <>
    <b title={dev.hostname}>{dev.hostname || dev.id}</b>
    <span title={dev.ip_address}>{dev.ip_address || '—'}</span>
    <span>{cpu === null ? '—' : <><span className="nxh-track"><i style={{width: cpu + '%'}}/></span>{Math.round(cpu)}%</>}</span>
    <span className={'nxh-status ' + (online ? 'nxh-green' : offline ? 'nxh-red' : warning ? 'nxh-amber' : '')}>
      {online ? (zh ? '在线' : 'Online') : offline ? (zh ? '离线' : 'Offline') : warning ? (zh ? '告警' : 'Warning') : (zh ? '未知' : 'Unknown')}
    </span>
  </>;
  return open ? <button className="nxh-device-row" onClick={open}>{fields}</button> : <div className="nxh-device-row">{fields}</div>;
}

function HomeDialog({ title, zh, onClose, children }: React.PropsWithChildren<{title: string; zh: boolean; onClose: () => void}>) {
  const ref = React.useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (dialog.showModal) {
      if (!dialog.open) dialog.showModal();
    } else {
      dialog.setAttribute('open', '');
    }
    dialog.querySelector<HTMLInputElement>('input[type="search"]')?.focus();
    return () => {
      if (dialog.open) dialog.close?.();
    };
  }, []);
  return <dialog className="nxh-dialog" ref={ref} aria-label={title} onCancel={onClose} onClick={e => {
    if (e.target === e.currentTarget) onClose();
  }}>
    <div><div className="nxh-title"><h2>{title}</h2><button onClick={onClose} aria-label={zh ? '关闭' : 'Close'}><X size={19}/></button></div>
      <div className="nxh-body">{children}</div>
    </div>
  </dialog>;
}

export default HomePage;
