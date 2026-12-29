import React, { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  BarChart2,
  Bell,
  Building2,
  Cable,
  CheckCircle2,
  ClipboardList,
  Database,
  FileCode2,
  Globe,
  Layers3,
  Plus,
  RefreshCw,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Terminal,
  Zap,
  Bot,
} from 'lucide-react';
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

interface LoadState<T> { status: LoadStatus; value: T | null; reason?: string;}

interface SiteOption { site_id: string; site_name: string; device_count?: number;}

interface DeviceSummary { total: number; online: number; offline: number; pending: number; unknown: number; sites: SiteOption[]; as_of?: string;}

interface AlertSummary { open_count: number; critical_open: number; major_open: number; warning_open: number; as_of?: string;}

interface ChangeOrderSummary { my_todo_count: number; group_todo_count: number;}

interface DriftSummary { status: 'ready' | 'stale' | 'unavailable' | string; reason?: string; drifted: number | null; errors: number | null; as_of?: string | null;}

interface BackupSummary { status: string; failed_devices: number; run_id: string | null; run_started_at?: string | null; as_of?: string;}

interface AutomationSummary { status: string; failed_count: number; latest_failure_at?: string | null; window_hours: number; as_of?: string;}

interface AppEntry { id: string; label: string; labelEn: string; path: string; icon: React.ComponentType<{ size?: number; className?: string }>;}

interface NavItemLike { path?: string; activeMatch?: string; requiredRole?: string; requiredPermission?: string; children?: NavItemLike[];}

const apps: AppEntry[] = [
  { id: 'access', label: '操作工作台', labelEn: 'Operation Workspace', path: '/access/workspace', icon: Terminal },
  { id: 'monitor', label: '实时监控', labelEn: 'Monitoring', path: '/monitor/overview', icon: Activity },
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

interface AssetLedgerSummary {
  total?: number;
  by_type?: { network_device?: number; server?: number; dumb_device?: number };
}

interface DcimLedgerSummary {
  counts?: { sites?: number; rooms?: number; racks?: number; mounted_devices?: number };
  u_capacity?: { used_u?: number; total_u?: number; utilization_pct?: number | null };
  odf?: { frames?: number; total_ports?: number; occupied_ports?: number };
}

const initialSources = () => ({
  devices: { status: 'loading', value: null } as LoadState<DeviceSummary>,
  alerts: { status: 'loading', value: null } as LoadState<AlertSummary>,
  workOrders: { status: 'loading', value: null } as LoadState<{ data?: ChangeOrderSummary; as_of?: string }>,
  drift: { status: 'loading', value: null } as LoadState<DriftSummary>,
  backups: { status: 'loading', value: null } as LoadState<BackupSummary>,
  automation: { status: 'loading', value: null } as LoadState<AutomationSummary>,
});

const isRecord = (value: unknown): value is Record<string, unknown> => ( typeof value === 'object' && value !== null && !Array.isArray(value) );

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
    return { status: 'error', value: null, reason: error instanceof Error ? '连接数据源失败' : '数据源暂不可用', };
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

const HomePage: React.FC<HomePageProps> = ({language, navigate, userRole, currentUser, isAuthenticated, autoRefreshEnabled = true, hostResources,}) => {
  const zh = language === 'zh';
  const role = userRole || currentUser?.role || '';
  const isAdministrator = role === 'Administrator';
  const { hasModule, isReadOnlyModule, isMinimalRecovery, isExpiredReadonly, loading: systemLoading } = useSystem();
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
  const [sources, setSources] = useState(initialSources);
  const [assetSummaryState, setAssetSummaryState] = useState<LoadState<AssetLedgerSummary>>({ status: 'loading', value: null });
  const [dcimSummaryState, setDcimSummaryState] = useState<LoadState<DcimLedgerSummary>>({ status: 'loading', value: null });
  const [pageUpdatedAt, setPageUpdatedAt] = useState<string | null>(null);
  const dcimPermissions = useMemo( () => resolveDcimPermissions(userRole, currentUser as any), [userRole, currentUser], );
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
    const refreshSource = async <K extends keyof typeof sources>(
      key: K,
      request: Promise<(typeof sources)[K]>,
    ) => {
      const result = await request;
      if (!controller.signal.aborted) {
        setSources((previous) => ({ ...previous, [key]: result }));
      }
    };
    const refresh = async () => {
      if (requestInFlight || controller.signal.aborted) return;
      requestInFlight = true;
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
        }
        requestInFlight = false;
        return;
      }
      const tasks: Promise<void>[] = [
        refreshSource('devices', loadSource<DeviceSummary>('/api/devices/summary?asset_type=all&site_id=' + siteQuery, controller.signal)),
        refreshSource('alerts', loadSource<AlertSummary>('/api/alerts/summary?site_id=' + siteQuery, controller.signal)),
      ];
      if (enterpriseAllowed) {
        tasks.push(refreshSource('workOrders', loadSource<{ data?: ChangeOrderSummary; as_of?: string }>('/api/change-orders/summary', controller.signal)));
      }
      if (configAllowed) {
        tasks.push(refreshSource('drift', loadSource<DriftSummary>('/api/config-drift/summary?site_id=' + siteQuery, controller.signal)));
        tasks.push(refreshSource('backups', loadSource<BackupSummary>('/api/configs/backup-failures-summary?site_id=' + siteQuery, controller.signal)));
      }
      if (automationAllowed) {
        // Automation is tenant/permission scoped and remains global when a site is selected.
        tasks.push(refreshSource('automation', loadSource<AutomationSummary>('/api/playbooks/summary?site_id=all', controller.signal)));
      }
      await Promise.all(tasks);
      if (!controller.signal.aborted) {
        setPageUpdatedAt(new Date().toISOString());
      }
      requestInFlight = false;
    };
    setSources(initialSources());
    setAssetSummaryState({ status: 'loading', value: null });
    setDcimSummaryState({ status: 'loading', value: null });
    void refresh();
    const timer = autoRefreshEnabled ? window.setInterval(() => { if (typeof document === 'undefined' || !document.hidden) void refresh(); }, 30000) : undefined;
    const onVisibility = () => { if (autoRefreshEnabled && !document.hidden) void refresh(); };
    document.addEventListener('visibilitychange', onVisibility);
    return () => { controller.abort(); if (timer !== undefined) window.clearInterval(timer); document.removeEventListener('visibilitychange', onVisibility); };
  }, [isAuthenticated, systemLoading, isMinimalRecovery, monitoringAllowed, cmdbAllowed, dcimAllowed, configAllowed, automationAllowed, enterpriseAllowed, autoRefreshEnabled, selectedSiteId]);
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
  const backupValue = sources.backups.status === 'ready' ? countValue(sources.backups.value?.failed_devices) : null;
  const automationValue = sources.automation.status === 'ready' ? countValue(sources.automation.value?.failed_count) : null;
  const platformData = hostResources;
  const platformState = !isAdministrator ? 'forbidden' : hostResources ? 'ready' : pageUpdatedAt ? 'error' : 'loading';
  const platformUpdatedAt = platformData?.updated_at || '';
  const platformAgeMs = platformUpdatedAt ? Date.now() - new Date(platformUpdatedAt).getTime() : Number.POSITIVE_INFINITY;
  const platformFresh = Number.isFinite(platformAgeMs) && platformAgeMs >= 0 && platformAgeMs <= 5 * 60 * 1000;
  const platformMetricsValid = Boolean(
    platformData?.metrics_available
      && [platformData.cpu_percent, platformData.memory_percent, platformData.disk_percent] .every((value) => typeof value === 'number' && Number.isFinite(value)),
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
    { id: 'network', label: zh ? '网络运维' : 'Network Operations', appIds: ['access', 'monitor', 'alerts', 'automation'] },
    { id: 'assets', label: zh ? '资源与资产' : 'Resources & Assets', appIds: ['assets', 'cmdb', 'ipam'] },
    { id: 'infrastructure', label: zh ? '基础设施' : 'Infrastructure', appIds: [] },
    { id: 'management', label: zh ? '管理与智能' : 'Management & Intelligence', appIds: ['config', 'tickets', 'capacity', 'ai', 'platform'] },
  ];
  const quickActions = [
    { label: zh ? '快速登录' : 'Quick login', path: appById.get('access')?.path, icon: Terminal },
    { label: zh ? '添加设备' : 'Add device', path: appById.get('assets')?.path, icon: Plus },
    { label: zh ? '实时监控' : 'Live monitoring', path: appById.get('monitor')?.path, icon: Activity },
    { label: zh ? '查看告警' : 'View alerts', path: appById.get('alerts')?.path, icon: Bell },
    { label: zh ? '配置差异' : 'Config diff', path: appById.has('config') ? '/config/diff' : undefined, icon: FileCode2 },
    { label: zh ? '智能排障' : 'AI troubleshooting', path: appById.get('ai')?.path, icon: Bot },
  ].filter((action) => Boolean(action.path));
  const displayCount = (value: number | null, state: LoadState<unknown>) => {
    if (value !== null) return value.toLocaleString(zh ? 'zh-CN' : 'en-US');
    if (state.status === 'loading') return zh ? '读取中' : 'Loading';
    return '—';
  };
  const valueReason = (state: LoadState<unknown>, detail?: string) => { if (state.status !== 'ready') return sourceMessage(state, zh); if (detail) return detail; return ''; };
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
  const statCards = [
    {
      id: 'devices',
      label: zh ? '纳管设备' : 'Managed Devices',
      icon: Server,
      value: displayCount(deviceCounts?.total ?? null, sources.devices),
      detail: deviceCounts
        ? (zh ? '在线 ' + deviceCounts.online + ' · 离线 ' + deviceCounts.offline + ' · 未知 ' + deviceCounts.unknown
          : 'Online ' + deviceCounts.online + ' · Offline ' + deviceCounts.offline + ' · Unknown ' + deviceCounts.unknown)
        : valueReason(sources.devices, zh ? '设备状态统计不完整' : 'Device counts are incomplete'),
      updated: sourceUpdated(sources.devices, sources.devices.value?.as_of),
      tone: 'blue',
    },
    {
      id: 'alerts',
      label: zh ? '活动告警' : 'Active Alerts',
      icon: AlertTriangle,
      value: displayCount(alertCounts?.total ?? null, sources.alerts),
      detail: alertCounts
        ? (zh ? '严重 ' + alertCounts.critical + ' · 重要 ' + alertCounts.major + ' · 提醒 ' + alertCounts.warning
          : 'Critical ' + alertCounts.critical + ' · Major ' + alertCounts.major + ' · Warning ' + alertCounts.warning)
        : valueReason(sources.alerts, zh ? '告警统计不完整' : 'Alert summary incomplete'),
      updated: sourceUpdated(sources.alerts, sources.alerts.value?.as_of),
      tone: 'red',
      path: alertPath,
    },
    ...(enterpriseAllowed ? [{
      id: 'work-orders',
      label: zh ? '待处理工单' : 'Pending Work Orders',
      icon: ClipboardList,
      value: orderCounts
        ? (zh ? '个人 ' + orderCounts.personal : 'Mine ' + orderCounts.personal)
        : displayCount(null, sources.workOrders),
      detail: orderCounts
        ? (zh ? '团队待办 ' + orderCounts.team : 'Team todo ' + orderCounts.team)
        : valueReason(sources.workOrders, zh ? '工单统计不完整' : 'Work-order summary incomplete'),
      updated: sourceUpdated(sources.workOrders, sources.workOrders.value?.as_of),
      tone: 'amber',
      path: '/change-orders/my-todo',
    }] : []),
    ...(isAdministrator ? [{
      id: 'platform',
      label: zh ? '平台状态' : 'Platform Status',
      icon: CheckCircle2,
      value: platformLabel || '—',
      detail: platformReason,
      updated: platformUpdatedAt && platformFresh
        ? (zh ? '采样 ' : 'Sampled ') + formatTime(platformUpdatedAt, zh)
        : (zh ? '健康检查' : 'Health check'),
      tone: platformValue === 'healthy' ? 'green' : platformValue ? 'red' : 'slate',
      path: '/management/audit',
    }] : []),
  ];
  const todoItems = [
    ...(monitoringAllowed ? [{
      id: 'availability',
      title: zh ? '设备离线与活动告警' : 'Offline Devices & Active Alerts',
      description: zh
        ? '离线 ' + displayCount(deviceCounts?.offline ?? null, sources.devices) + ' 台 · 告警 ' + displayCount(alertCounts?.total ?? null, sources.alerts) + ' 条'
        : 'Offline ' + displayCount(deviceCounts?.offline ?? null, sources.devices) + ' devices · Alerts ' + displayCount(alertCounts?.total ?? null, sources.alerts),
      detail: deviceCounts && alertCounts
        ? ''
        : [
          valueReason(sources.devices, deviceCounts ? undefined : (zh ? '设备状态统计不完整' : 'Device status summary incomplete')),
          valueReason(sources.alerts, alertCounts ? undefined : (zh ? '告警统计不完整' : 'Alert summary incomplete')),
        ].filter(Boolean).join(' · '),
      actions: [
        { label: zh ? '查看离线设备' : 'View offline devices', path: offlinePath, disabled: sources.devices.status !== 'ready' },
        { label: zh ? '查看活动告警' : 'View active alerts', path: alertPath, disabled: sources.alerts.status !== 'ready' },
      ],
      tone: 'red',
    }] : []),
    ...(configAllowed ? [{
      id: 'configuration',
      title: zh ? '配置异常与备份失败' : 'Config Drift & Backup Failures',
      description: zh
        ? '漂移 ' + displayCount(driftValue, sources.drift) + ' 台 · 备份失败 ' + displayCount(backupValue, sources.backups) + ' 台'
        : 'Drifted ' + displayCount(driftValue, sources.drift) + ' devices · Backup failures ' + displayCount(backupValue, sources.backups) + ' devices',
      detail: [
        valueReason(
          sources.drift,
          driftSummary?.status === 'stale'
            ? (driftSummary.reason || (zh ? '配置检查数据已过期' : 'Configuration check data is stale'))
            : driftSummary?.status === 'unavailable'
              ? (driftSummary.reason || (zh ? '配置检查数据不可用' : 'Configuration check data is unavailable'))
              : driftValue === null
                ? (zh ? '配置漂移统计不完整' : 'Config-drift summary incomplete')
                : undefined,
        ),
        valueReason(sources.backups, backupValue === null ? (zh ? '备份统计不完整' : 'Backup summary incomplete') : undefined),
      ].filter(Boolean).join(' · '),
      actions: [
        { label: zh ? '查看配置漂移' : 'View config drift', path: driftPath, disabled: sources.drift.status !== 'ready' },
        { label: zh ? '查看备份失败' : 'View backup failures', path: backupPath, disabled: sources.backups.status !== 'ready' || !sources.backups.value?.run_id },
      ],
      tone: 'amber',
    }] : []),
    ...(automationAllowed ? [{
      id: 'automation',
      title: zh ? '自动化任务失败' : 'Failed Automation Tasks',
      description: automationValue === null
        ? displayCount(null, sources.automation)
        : (zh ? '近 24 小时失败 ' + automationValue + ' 个' : automationValue + ' failures in 24 hours'),
      detail: sources.automation.status === 'ready'
        ? (automationValue === null
          ? (zh ? '自动化统计不完整' : 'Automation summary incomplete')
          : (zh ? '全部授权范围' : 'All authorized scope'))
        : valueReason(sources.automation),
      actions: [{
        label: zh ? '查看失败作业' : 'View failed playbooks',
        path: '/automation/history?source=playbook&status=failed&window_hours=24',
        disabled: sources.automation.status !== 'ready',
      }],
      tone: 'violet',
    }] : []),
    ...(enterpriseAllowed ? [{
      id: 'change-orders',
      title: zh ? '待审批变更工单' : 'Change Orders Awaiting Review',
      description: orderCounts
        ? (zh ? '个人待办 ' + orderCounts.personal + ' · 团队待办 ' + orderCounts.team
          : 'Mine ' + orderCounts.personal + ' · Team ' + orderCounts.team)
        : displayCount(null, sources.workOrders),
      detail: sources.workOrders.status === 'ready'
        ? (zh ? '全部授权工单范围' : 'All authorized change-order scope')
        : valueReason(sources.workOrders),
      actions: [
        { label: zh ? '个人待办' : 'My todo', path: '/change-orders/my-todo', disabled: sources.workOrders.status !== 'ready' },
        { label: zh ? '团队待办' : 'Group todo', path: '/change-orders/group-todo', disabled: sources.workOrders.status !== 'ready' },
      ],
      tone: 'blue',
    }] : []),
  ];
  if (!monitoringAllowed) {
    const assetData = assetSummaryState.status === 'ready' ? assetSummaryState.value : null;
    const networkCount = countValue(assetData?.by_type?.network_device) ?? 0;
    const serverCount = countValue(assetData?.by_type?.server) ?? 0;
    const dumbCount = countValue(assetData?.by_type?.dumb_device) ?? 0;
    const assetTotal = assetData ? (countValue(assetData.total) ?? (networkCount + serverCount + dumbCount)) : null;
    const dcimData = dcimSummaryState.status === 'ready' ? dcimSummaryState.value : null;
    const pilotCards: Array<{ id: string; label: string; value: string; detail: string; icon: React.ComponentType<{ size?: number; className?: string }>; path?: string }> = [
      ...(cmdbAllowed ? [
        {
          id: 'assets-total',
          label: zh ? '纳管资产' : 'Managed Assets',
          value: displayCount(assetTotal, assetSummaryState),
          detail: assetData
            ? (zh ? `网络设备 ${networkCount} · 服务器 ${serverCount}${dumbCount > 0 ? ` · 哑设备 ${dumbCount}` : ''}` : `Network ${networkCount} · Servers ${serverCount}${dumbCount > 0 ? ` · Dumb ${dumbCount}` : ''}`)
            : valueReason(assetSummaryState),
          icon: Server,
          path: '/assets/dashboard',
        },
      ] : []),
      ...(dcimAllowed ? [
        {
          id: 'dcim-racks',
          label: zh ? '机柜与空间' : 'Racks & Space',
          value: displayCount(countValue(dcimData?.counts?.racks), dcimSummaryState),
          detail: dcimData
            ? (zh ? `站点 ${countValue(dcimData.counts?.sites) ?? 0} · 机房 ${countValue(dcimData.counts?.rooms) ?? 0} · U 位利用率 ${dcimData.u_capacity?.utilization_pct != null ? `${dcimData.u_capacity.utilization_pct.toFixed(1)}%` : '—'}` : `Sites ${countValue(dcimData.counts?.sites) ?? 0} · Rooms ${countValue(dcimData.counts?.rooms) ?? 0} · U ${dcimData.u_capacity?.utilization_pct != null ? `${dcimData.u_capacity.utilization_pct.toFixed(1)}%` : '—'}`)
            : valueReason(dcimSummaryState),
          icon: Building2,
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
          path: '/dcim/odf',
        },
      ] : []),
      {
        id: 'license',
        label: zh ? '授权状态' : 'License Status',
        value: isMinimalRecovery ? (zh ? '待激活' : 'Recovery') : isExpiredReadonly ? (zh ? '只读保护' : 'Read-only') : (zh ? '已授权' : 'Licensed'),
        detail: isExpiredReadonly ? (zh ? 'CMDB 资产仅限只读查询' : 'CMDB read-only access') : (zh ? '查看模块与配额' : 'View modules & quotas'),
        icon: ShieldCheck,
        path: '/management/license',
      },
    ];
    const pilotQuickActions = [
      ...(cmdbAllowed ? [{ label: zh ? '资产台账' : 'Asset Ledger', path: '/assets/dashboard', icon: Server }] : []),
      ...(dcimAllowed ? dcimLinks.map((l) => ({ label: l.label, path: l.path, icon: Building2 })) : []),
      { label: zh ? '授权管理' : 'License Management', path: '/management/license', icon: ShieldCheck },
    ];
    return (
      <div className="mx-auto w-full max-w-[1600px] min-w-0 space-y-4 px-3.5 py-4 sm:px-6 sm:py-5">
        <header className="flex flex-col gap-3 border-b border-[var(--card-border)] pb-4 sm:flex-row sm:items-end sm:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-bold tracking-tight text-[var(--heading-text)] sm:text-2xl">
                {zh ? '资产与基础设施工作台' : 'Assets & Infrastructure Hub'}
              </h1>
              {isExpiredReadonly && (
                <span className="rounded-full border border-amber-300 bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-200">
                  {zh ? 'CMDB 只读模式' : 'CMDB Read-Only'}
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-[var(--muted-text)]">
              {dcimAllowed
                ? (zh ? '当前授权涵盖资产台账与基础设施空间管理（DCIM），未启用实时监控采集。' : 'Active license covers CMDB assets and DCIM; real-time monitoring is disabled.')
                : (zh ? '当前授权仅涵盖资产台账（CMDB），未启用实时监控与外部采集。' : 'Active license covers CMDB assets only; real-time monitoring is disabled.')}
            </p>
          </div>
          <span className="inline-flex h-9 items-center gap-1.5 px-1 text-xs text-[var(--dim-text)]" title={pageUpdatedAt || ''}>
            <RefreshCw size={12} aria-hidden="true" />
            {pageUpdatedAt ? (zh ? '更新于 ' : 'Updated ') + formatTime(pageUpdatedAt, zh) : (zh ? '等待数据' : 'Waiting for data')}
          </span>
        </header>
        <section aria-label={zh ? '资产与空间指标' : 'Asset and space metrics'} className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {pilotCards.map((card) => {
            const Icon = card.icon;
            const classes = 'min-h-[122px] min-w-0 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3.5 text-left shadow-sm';
            const inner = (
              <>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-[var(--muted-text)]">{card.label}</span>
                  <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--ui-surface-muted)] text-[var(--accent-color)]">
                    <Icon size={16} aria-hidden="true" />
                  </span>
                </div>
                <div className="mt-2 text-2xl font-bold tracking-tight text-[var(--heading-text)]">{card.value}</div>
                <div className="mt-1 min-h-4 text-[11px] leading-4 text-[var(--muted-text)]">{card.detail || '—'}</div>
              </>
            );
            return card.path ? (
              <button key={card.id} type="button" onClick={() => navigate(card.path!)} className={classes + ' w-full transition hover:border-blue-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500'}>
                {inner}
              </button>
            ) : (
              <div key={card.id} className={classes}>{inner}</div>
            );
          })}
        </section>
        <section className="grid grid-cols-1 gap-3 lg:grid-cols-2" aria-label={zh ? '常用入口' : 'Quick actions'}>
          <div className="min-w-0 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3.5 sm:p-4">
            <h2 className="mb-3 text-sm font-bold text-[var(--heading-text)]">{zh ? '常用快捷入口' : 'Quick Actions'}</h2>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {pilotQuickActions.map((action) => {
                const Icon = action.icon;
                return (
                  <button
                    key={action.path}
                    type="button"
                    onClick={() => navigate(action.path)}
                    className="flex min-h-11 min-w-0 items-center gap-2 rounded-lg border border-[var(--card-border)] px-2.5 text-left text-xs font-medium text-[var(--heading-text)] transition hover:border-blue-300 hover:bg-[var(--ui-surface-muted)]"
                  >
                    <Icon size={15} className="shrink-0 text-[var(--accent-color)]" aria-hidden="true" />
                    <span className="truncate">{action.label}</span>
                  </button>
                );
              })}
            </div>
          </div>
          <div className="min-w-0 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3.5 sm:p-4">
            <h2 className="mb-3 text-sm font-bold text-[var(--heading-text)]">{zh ? '已授权功能' : 'Authorized Modules'}</h2>
            <div className="grid grid-cols-1 gap-1 sm:grid-cols-2">
              {visibleApps.map((entry) => {
                const Icon = entry.icon;
                return (
                  <button
                    key={entry.id}
                    type="button"
                    onClick={() => navigate(entry.path)}
                    className="group flex min-h-11 sm:min-h-8 min-w-0 items-center justify-between gap-2 rounded-md px-2 text-left text-xs text-[var(--heading-text)] transition hover:bg-[var(--ui-surface-muted)]"
                  >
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
  return (
    <div className="mx-auto w-full max-w-[1600px] min-w-0 space-y-4 px-3.5 py-4 sm:px-6 sm:py-5">
      <header className="flex flex-col gap-3 border-b border-[var(--card-border)] pb-4 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-xl font-bold tracking-tight text-[var(--heading-text)] sm:text-2xl"> {zh ? '网络运行总览' : 'Network Operations Overview'} </h1>
          <p className="mt-1 text-xs text-[var(--muted-text)]"> {zh ? '快速掌握运行状态，处理日常运维任务' : 'Review service status and handle daily operations'} </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 sm:justify-end">
          <label className="flex min-h-11 sm:min-h-0 sm:h-9 max-w-full min-w-0 items-center gap-2 rounded-lg border border-[var(--card-border)] bg-[var(--card-bg)] px-3 text-xs text-[var(--muted-text)]">
            <Layers3 size={14} className="shrink-0" aria-hidden="true" />
            <span className="shrink-0">{zh ? '站点' : 'Site'}</span>
            <select
              aria-label={zh ? '站点范围' : 'Site scope'}
              value={selectedSiteId}
              onChange={(event) => setSelectedSiteId(event.target.value)}
              className="min-w-0 max-w-[180px] flex-1 bg-transparent font-medium text-[var(--heading-text)] outline-none"
            >
              <option value="all">{zh ? '全部授权站点' : 'All authorized sites'}</option>
              {sites.map((site) => ( <option key={site.site_id} value={site.site_id}>{site.site_name}</option> ))}
            </select>
          </label>
          <span className="inline-flex h-9 items-center gap-1.5 px-1 text-xs text-[var(--dim-text)]" title={pageUpdatedAt || ''}>
            <RefreshCw size={12} aria-hidden="true" />
            {pageUpdatedAt
              ? (zh ? '更新于 ' : 'Updated ') + formatTime(pageUpdatedAt, zh)
              : (zh ? '等待数据' : 'Waiting for data')}
          </span>
        </div>
      </header>
      <section aria-label={zh ? '运行指标' : 'Operations metrics'} className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {statCards.map((card) => {
          const Icon = card.icon;
          const content = (
            <>
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-[var(--muted-text)]">{card.label}</span>
                <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--ui-surface-muted)] text-[var(--accent-color)]">
                  <Icon size={16} aria-hidden="true" />
                </span>
              </div>
              <div className="mt-2 text-2xl font-bold tracking-tight text-[var(--heading-text)]">{card.value}</div>
              <div className="mt-1 min-h-4 text-[11px] leading-4 text-[var(--muted-text)]">{card.detail || (zh ? '—' : '—')}</div>
              <div className="mt-2 text-[10px] text-[var(--dim-text)]">{card.updated}</div>
            </>
          );
          const classes = 'min-h-[122px] min-w-0 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3.5 text-left shadow-sm';
          return card.path ? (
            <button key={card.id} type="button" onClick={() => navigate(card.path)} className={classes + ' w-full transition hover:border-blue-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500'}>
              {content}
            </button>
          ) : (
            <div key={card.id} className={classes}>{content}</div>
          );
        })}
      </section>
      <section className="grid grid-cols-1 gap-3 lg:grid-cols-2" aria-label={zh ? '待处理与快捷入口' : 'Todos and quick actions'}>
        <div className="min-w-0 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3.5 sm:p-4">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '待处理事项' : 'Needs Attention'}</h2>
            <span className="text-[10px] text-[var(--dim-text)]"> {selectedSiteId === 'all' ? (zh ? '站点级 + 授权工单范围' : 'Site + authorized order scopes') : selectedSiteName} </span>
          </div>
          <ul className="divide-y divide-[var(--card-border)]">
            {todoItems.map((item) => (
              <li key={item.id} className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="min-w-0">
                  <h3 className="text-xs font-semibold text-[var(--heading-text)]">{item.title}</h3>
                  <p className="mt-1 text-xs text-[var(--muted-text)]">{item.description}</p>
                  {item.detail && <p className="mt-1 text-[10px] text-[var(--dim-text)]">{item.detail}</p>}
                </div>
                <div className="flex min-w-0 flex-wrap gap-1.5 sm:shrink-0">
                  {item.actions.map((action) => (
                    <button
                      key={action.label}
                      type="button"
                      disabled={action.disabled}
                      onClick={() => navigate(action.path)}
                      className="inline-flex min-h-11 sm:min-h-0 sm:h-7 items-center gap-1 rounded-md border border-[var(--card-border)] px-3 sm:px-2 text-[11px] sm:text-[10px] font-semibold text-[var(--accent-color)] transition hover:bg-[var(--ui-surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 disabled:cursor-not-allowed disabled:text-[var(--dim-text)]"
                    >
                      {action.label}<ArrowUpRight size={11} aria-hidden="true" />
                    </button>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        </div>
        <div className="min-w-0 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3.5 sm:p-4">
          <h2 className="mb-3 text-sm font-bold text-[var(--heading-text)]">{zh ? '常用快捷入口' : 'Quick Actions'}</h2>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {quickActions.map((action) => {
              const Icon = action.icon;
              return (
                <button
                  key={action.label}
                  type="button"
                  onClick={() => navigate(action.path)}
                  className="flex min-h-11 min-w-0 items-center gap-2 rounded-lg border border-[var(--card-border)] px-2.5 text-left text-xs font-medium text-[var(--heading-text)] transition hover:border-blue-300 hover:bg-[var(--ui-surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
                >
                  <Icon size={15} className="shrink-0 text-[var(--accent-color)]" aria-hidden="true" />
                  <span className="truncate">{action.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      </section>
      <section aria-label={zh ? '全部功能' : 'All modules'}>
        <h2 className="mb-2 text-sm font-bold text-[var(--heading-text)]">{zh ? '全部功能' : 'All Modules'}</h2>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {groups.map((group) => {
            const entries = group.id === 'infrastructure'
              ? (dcimAllowed ? dcimLinks.map((link) => ({ ...link, icon: Building2 })) : [])
              : group.appIds.flatMap((id) => {
                const app = appById.get(id);
                return app ? [{ id: app.id, label: zh ? app.label : app.labelEn, path: app.path, icon: app.icon }] : [];
              });
            if (entries.length === 0) return null;
            return (
              <div key={group.id} className="min-w-0 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3.5">
                <h3 className="mb-2 text-xs font-bold text-[var(--muted-text)]">{group.label}</h3>
                <div className="grid grid-cols-1 gap-1">
                  {entries.map((entry) => {
                    const Icon = entry.icon;
                    return (
                      <button
                        key={entry.id}
                        type="button"
                        onClick={() => navigate(entry.path)}
                        className="group flex min-h-11 sm:min-h-8 min-w-0 items-center justify-between gap-2 rounded-md px-2 text-left text-xs text-[var(--heading-text)] transition hover:bg-[var(--ui-surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
                      >
                        <span className="flex min-w-0 items-center gap-2">
                          <Icon size={13} className="shrink-0 text-[var(--dim-text)]" aria-hidden="true" />
                          <span className="truncate">{entry.label}</span>
                        </span>
                        <ArrowUpRight size={11} className="shrink-0 text-[var(--dim-text)] opacity-0 transition group-hover:opacity-100 group-focus-visible:opacity-100" aria-hidden="true" />
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
};

export default HomePage;

