import React, { Suspense, useEffect, useMemo } from 'react';
import { lazyWithRetry as lazy } from '../utils/lazyWithRetry';
import { AlertTriangle, ShieldAlert } from 'lucide-react';
import { useSystem } from '../hooks/useSystem';
import { useInventoryStore } from '../store/inventoryStore';
import { useMonitoringStore } from '../store/monitoringStore';
import { useCoreApp, useDashboard, useInventory } from '../contexts/AppDomainContext';
import { useAutomationContext } from '../contexts/AutomationContext';
import { useConfigContext } from '../contexts/ConfigContext';
import { useManagementContext } from '../contexts/ManagementContext';
import { useTopologyContext } from '../contexts/TopologyContext';
import { useAccessFavorites } from '../hooks/useAccessFavorites';
import { getPlatformLabel as getAssetPlatformLabel, getVendorFromPlatform, PLATFORM_LABELS } from '../types';
import { sectionHeaderRowClass } from './shared';
import { hasAnyDcimPermission, resolveDcimPermissions } from './AppSidebar/navConfig';
import { buildDcimOdfPath, buildDcimOverviewPath, buildDcimRacksPath, buildDcimRoomsPath, resolveDefaultDcimPath } from '../domain/dcimRoutes';

const MonitoringCenter = lazy(() => import('./MonitoringCenter.tsx'));
const OutboundHealthPage = lazy(() => import('../pages/OutboundHealthPage'));
const WanCircuitsPage = lazy(() => import('../pages/WanCircuitsPage'));
const ServerMonitoring = lazy(() => import('./ServerMonitoring.tsx'));
const NetworkMonitoring = lazy(() => import('./NetworkMonitoring.tsx'));
const GrafanaDashboardPage = lazy(() => import('../pages/GrafanaDashboardPage'));
const MonitoringReportsPage = lazy(() => import('../pages/MonitoringReportsPage'));
const MonitoringManagementPage = lazy(() => import('./MonitoringManagementPage.tsx'));
const TelemetryManagementPage = lazy(() => import('./TelemetryManagementPage.tsx'));
const DeviceHealthTab = lazy(() => import('../pages/DeviceHealthTab'));
const DashboardTab = lazy(() => import('../pages/DashboardTab'));
const HomePage = lazy(() => import('../pages/HomePage'));
const ComplianceTab = lazy(() => import('../pages/ComplianceTab'));
const AuditTab = lazy(() => import('../pages/AuditTab'));
const UsersTab = lazy(() => import('../pages/UsersTab'));
const TopologyPage = lazy(() => import('../pages/TopologyPage'));
const InventoryDevicesTab = lazy(() => import('../pages/InventoryDevicesTab'));
const InventoryServersTab = lazy(() => import('../pages/InventoryServersTab'));
const AlertDeskTab = lazy(() => import('../pages/AlertDeskTab'));
const AlertRulesTab = lazy(() => import('../pages/AlertRulesTab'));
const AlertMaintenanceTab = lazy(() => import('../pages/AlertMaintenanceTab'));
const AlertHistoryTab = lazy(() => import('../pages/AlertHistoryTab'));
const ReportsTab = lazy(() => import('../pages/ReportsTab'));
const ConfigDriftTab = lazy(() => import('../pages/ConfigDriftTab'));
const ConfigBackupTab = lazy(() => import('../pages/ConfigBackupTab'));
const ConfigDiffViewTab = lazy(() => import('../pages/ConfigDiffViewTab'));
const ConfigSearchTab = lazy(() => import('../pages/ConfigSearchTab'));
const CapacityPlanningTab = lazy(() => import('../pages/CapacityPlanningTab'));
const IPAMManagementTab = lazy(() => import('../pages/IPAMManagementTab'));
const IPLocatorPage = lazy(() => import('../pages/IPLocatorPage'));
const AssetManagementTab = lazy(() => import('../pages/AssetManagementTab'));
const CredentialManagementTab = lazy(() => import('../components/PasswordRotationPanel'));
const ChangeOrderTab = lazy(() => import('../pages/ChangeOrderTab'));
const AutomationExecuteTab = lazy(() => import('../pages/AutomationExecuteTab'));
const AutomationPlaybooksTab = lazy(() => import('../pages/AutomationPlaybooksTab'));
const AutomationScenariosTab = lazy(() => import('../pages/AutomationScenariosTab'));
const InspectionTab = lazy(() => import('../pages/InspectionTab'));
const ExecutionScheduleTab = lazy(() => import('../pages/ExecutionScheduleTab'));
const InspectionItemsTab = lazy(() => import('../pages/InspectionItemsTab'));
const TextFSMTemplatesTab = lazy(() => import('../pages/TextFSMTemplatesTab'));
const ScheduledJobsTab = lazy(() => import('../pages/ScheduledJobsTab'));
const PlatformSettingsTab = lazy(() => import('../pages/PlatformSettingsTab'));
const PlatformRegistryTab = lazy(() => import('../pages/PlatformRegistryTab'));
const StorageManagementPage = lazy(() => import('../pages/StorageManagementPage'));
const StorageFilesPage = lazy(() => import('../pages/StorageFilesPage'));
const NotificationChannelSettingsPage = lazy(() => import('../pages/NotificationChannelSettingsPage'));
const OpenPlatformPage = lazy(() => import('../pages/OpenPlatformPage'));
const LicenseManagementPage = lazy(() => import('../pages/LicenseManagementPage'));
const SnmpWalkPage = lazy(() => import('../pages/SnmpWalkPage'));
const RackManagementTab = lazy(() => import('../pages/RackManagementTab'));
const OdfManagementTab = lazy(() => import('../pages/OdfManagement'));
const DcimOverviewPage = lazy(() => import('../pages/Dcim/DcimOverviewPage'));
const DcimRackDirectoryPage = lazy(() => import('../pages/Dcim/DcimRackDirectoryPage'));
const CmdbManagementTab = lazy(() => import('../pages/CmdbManagementTab'));
const CmdbAssetManagementTab = lazy(() => import('../pages/CmdbAssetManagementTab'));
const TagManagementTab = lazy(() => import('../pages/TagManagementTab'));
const ScriptManagementTab = lazy(() => import('../pages/ScriptManagementTab'));
const ConfigScheduleTab = lazy(() => import('../pages/ConfigScheduleTab'));
const AccessCenterTab = lazy(() => import('../pages/AccessCenterTab'));
const AccessFavoritesTab = lazy(() => import('../pages/AccessFavoritesTab'));
const PAMAuditTab = lazy(() => import('../pages/PAMAuditTab'));
const BusinessOwnershipPage = lazy(() => import('../pages/business/BusinessOwnershipPage'));
const BusinessWorkbenchPage = lazy(() => import('../pages/business/WorkbenchPage'));
const BusinessRequestListPage = lazy(() => import('../pages/business/RequestListPage'));
const BusinessCustomersPage = lazy(() => import('../pages/business/CustomersPage'));
const BusinessSettingsPage = lazy(() => import('../pages/business/BusinessSettingsPage'));
const AiCenterPage = lazy(() => import('../pages/ai/AiCenterPage'));

const lazyPanelFallback = (
  <div className="flex min-h-[240px] items-center justify-center rounded-2xl border border-black/5 bg-white/70 text-sm text-black/40"> Loading... </div>
);

const STANDALONE_SCROLL_TABS = new Set([
  'alerts', 'alert-rules', 'alert-history', 'maintenance',
  'platform-registry', 'storage', 'storage-files', 'email-settings', 'open-platform', 'license',
  'business-ownership', 'business-workbench', 'business-checks', 'business-activations', 'business-customers', 'business-settings',
  'monitoring-dashboards', 'snmp-walk', 'monitoring-reports', 'wan-circuits',
  'access', 'access-favorites', 'access-history',
]);

const PLATFORM_COLORS: Record<string, string> = {
  cisco_ios: '#0ea5e9', cisco_xe: '#0284c7', cisco_nxos: '#0369a1', cisco_iosxr: '#7c3aed',
  huawei_vrp: '#f59e0b', huawei_vrpv8: '#d97706', huawei_yunshan: '#fbbf24',
  h3c_comware: '#f97316', h3c_comware_v3: '#ea580c', arista_eos: '#6366f1',
  juniper_junos: '#10b981', ruijie_rgos: '#ec4899', ruijie_os: '#db2777',
  zte_zxros: '#14b8a6', raisecom_ros: '#84cc16', maipu: '#a855f7',
};
const FALLBACK_COLORS = ['#64748b', '#8b5cf6', '#06b6d4', '#84cc16', '#f43f5e', '#a3a3a3'];

function useAssetSummaryPolling(enabled: boolean, isAuthenticated: boolean, userKey: string) {
  const fetchAssetsTotal = useInventoryStore((s) => s.fetchAssetsTotal);
  const resetAssetsTotal = useInventoryStore((s) => s.resetAssetsTotal);
  useEffect(() => {
    if (!isAuthenticated || !enabled) {
      resetAssetsTotal();
      return;
    }
    resetAssetsTotal();
    const controller = new AbortController();
    const refresh = () => { if (typeof document === 'undefined' || !document.hidden) { void fetchAssetsTotal(controller.signal); } };
    refresh();
    const intervalId = window.setInterval(refresh, 30_000);
    const onVisibility = () => { if (!document.hidden) refresh(); };
    document.addEventListener('visibilitychange', onVisibility);
    return () => { controller.abort(); window.clearInterval(intervalId); document.removeEventListener('visibilitychange', onVisibility); };
  }, [isAuthenticated, enabled, userKey, fetchAssetsTotal, resetAssetsTotal]);
}

const HomeRouteView: React.FC = React.memo(() => {
  const { language, navigate, currentUser, isAuthenticated } = useCoreApp();
  const { autoRefreshEnabled, hostResources } = useDashboard();
  return (
    <HomePage
      language={language}
      navigate={navigate}
      userRole={currentUser?.role}
      currentUser={currentUser}
      isAuthenticated={isAuthenticated}
      autoRefreshEnabled={autoRefreshEnabled}
      hostResources={hostResources}
    />
  );
});

const OverviewRouteView: React.FC = React.memo(() => {
  const { language, t, navigate, setActiveTab, isAuthenticated, currentUser, devices } = useCoreApp();
  const d = useDashboard();
  const { selectedJob, setSelectedJob } = useAutomationContext();
  const assetsTotal = useInventoryStore((s) => s.assetsTotal);
  const assetsOnlineTotal = useInventoryStore((s) => s.assetsOnlineTotal);
  const assetsTotalError = useInventoryStore((s) => s.assetsTotalError);
  const assetsPlatformCounts = useInventoryStore((s) => s.assetsPlatformCounts);
  const assetsPlatformError = useInventoryStore((s) => s.assetsPlatformError);
  const fetchAssetsTotal = useInventoryStore((s) => s.fetchAssetsTotal);
  useAssetSummaryPolling(true, isAuthenticated, `${currentUser?.id ?? ''}:${currentUser?.username ?? ''}`);
  const managedAssetPlatformData = useMemo(() => {
    if (!assetsPlatformCounts || assetsTotal === null || assetsTotal <= 0) return [];
    const usedColors = new Set(Object.values(PLATFORM_COLORS));
    return Object.entries(assetsPlatformCounts) .filter(([, count]) => count > 0) .sort(([a, ca], [b, cb]) => cb - ca || a.localeCompare(b))
      .map(([platform, count]) => {
        let color = PLATFORM_COLORS[platform];
        if (!color) {
          let idx = Array.from(platform).reduce((h, ch) => (h * 31 + ch.charCodeAt(0)) >>> 0, 7) % FALLBACK_COLORS.length;
          for (let attempt = 0; attempt < FALLBACK_COLORS.length; attempt += 1) {
            const candidate = FALLBACK_COLORS[idx];
            if (candidate && !usedColors.has(candidate)) {
              color = candidate;
              usedColors.add(candidate);
              break;
            }
            idx = (idx + 1) % FALLBACK_COLORS.length;
          }
        }
        return {
          platform,
          name: getAssetPlatformLabel(platform),
          count,
          percentage: Math.round((count / assetsTotal) * 1000) / 10,
          color: color || '#64748b',
          canOpenDeviceInventory: Object.prototype.hasOwnProperty.call(PLATFORM_LABELS, platform),
        };
      });
  }, [assetsPlatformCounts, assetsTotal]);
  return (
    <DashboardTab
      devices={devices}
      jobs={d.jobs}
      scheduledTasks={d.scheduledTasks}
      trendDays={d.trendDays}
      setTrendDays={d.setTrendDays}
      complianceTrend={d.complianceTrend}
      managedAssetPlatformData={managedAssetPlatformData}
      dashBannerCollapsed={d.dashBannerCollapsed}
      setDashBannerCollapsed={d.setDashBannerCollapsed}
      dashLastRefresh={d.dashLastRefresh}
      autoRefreshEnabled={d.autoRefreshEnabled}
      setAutoRefreshEnabled={d.setAutoRefreshEnabled}
      fetchSharedData={d.fetchSharedData}
      fetchDevicesData={d.fetchDevicesData}
      fetchAssetsTotal={fetchAssetsTotal}
      selectedJob={selectedJob}
      setSelectedJob={setSelectedJob}
      hostResources={d.hostResources}
      unreadNotificationCount={d.unreadNotificationCount}
      notifications={d.notifications}
      language={language}
      t={t}
      setActiveTab={setActiveTab}
      navigate={navigate}
      assetsTotal={assetsTotal}
      assetsOnlineTotal={assetsOnlineTotal}
      assetsTotalError={assetsTotalError}
      assetsPlatformError={assetsPlatformError}
    />
  );
});

const DeviceHealthRouteView: React.FC = React.memo(() => {
  const { devices, language, navTo } = useCoreApp();
  const { handleShowDetails } = useInventory();
  const monitorOverview = useMonitoringStore((s) => s.monitorOverview);
  return (
    <DeviceHealthTab
      devices={devices}
      overview={monitorOverview?.device_health_summary || null}
      language={language}
      onShowDetails={handleShowDetails}
      onOpenMonitoring={() => navTo('/monitor/telemetry')}
    />
  );
});

const ServerMonitoringRouteView: React.FC = React.memo(() => {
  const { devices, language, showToast, isAuthenticated } = useCoreApp();
  const { hostResources } = useDashboard();
  return ( <ServerMonitoring devices={devices} hostResources={hostResources} language={language} showToast={showToast} isAuthenticated={isAuthenticated} /> );
});

const AccessRouteView: React.FC = React.memo(() => {
  const { activeTab, devices, devicesError, fetchDevicesData, language, showToast, navigate, isAuthenticated, currentUser } = useCoreApp();
  const { favoriteDeviceIds, toggleFavorite } = useAccessFavorites(currentUser?.username);
  const assetsTotal = useInventoryStore((s) => s.assetsTotal);
  const assetsTotalError = useInventoryStore((s) => s.assetsTotalError);
  useAssetSummaryPolling(activeTab === 'access', isAuthenticated, `${currentUser?.id ?? ''}:${currentUser?.username ?? ''}`);
  const handleFavoriteToggle = (device: { id: string }) => toggleFavorite(device.id);
  const openAccessWorkspace = (device?: { hostname?: string }) => {
    const query = device?.hostname ? `?q=${encodeURIComponent(device.hostname)}` : '';
    navigate(`/access/workspace${query}`);
  };
  if (activeTab === 'access') {
    return (
      <AccessCenterTab
        key={currentUser?.id || currentUser?.username}
        username={currentUser?.username}
        devicesError={devicesError}
        onRetryDevices={() => void fetchDevicesData('all', { force: true })}
        devices={devices}
        assetsTotal={assetsTotal}
        assetsTotalError={assetsTotalError}
        language={language}
        showToast={showToast}
        favoriteDeviceIds={favoriteDeviceIds}
        onToggleFavorite={handleFavoriteToggle}
      />
    );
  }
  if (activeTab === 'access-favorites') {
    return (
      <AccessFavoritesTab
        devices={devices}
        language={language}
        favoriteDeviceIds={favoriteDeviceIds}
        onToggleFavorite={handleFavoriteToggle}
        onOpenWorkspace={openAccessWorkspace}
        showToast={showToast}
      />
    );
  }
  if (activeTab === 'access-history') {
    return <PAMAuditTab language={language} showToast={showToast} scope="mine" currentUsername={currentUser?.username} />;
  }
  return <PAMAuditTab language={language} showToast={showToast} />;
});

const AlertsRouteView: React.FC = React.memo(() => {
  const { activeTab, language, currentUser, showToast, setActiveTab, navigate, devices } = useCoreApp();
  const { handleShowDetails } = useInventory();
  const { setSelectedTopologyDeviceId } = useTopologyContext();
  const onNavigateToDevice = (deviceId: string) => { const device = devices.find((d: any) => d.id === deviceId); if (device) handleShowDetails(device); };
  const onNavigateToTopology = (deviceId: string) => { setSelectedTopologyDeviceId(deviceId); setActiveTab('topology'); };
  if (activeTab === 'alerts') {
    return (
      <AlertDeskTab
        currentRole={currentUser?.role}
        language={language}
        currentUsername={currentUser?.username}
        showToast={showToast}
        activeAlertSection="alerts"
        onNavigateAlertSection={setActiveTab}
        onOpenMaintenanceForAlert={(alert: any) => {
          const params = new URLSearchParams({
            open: '1',
            name: alert ? `${alert.hostname || alert.ip_address || 'Alert'} Maintenance` : '',
            target_ip: alert?.ip_address || '',
          });
          navigate(`/maintenance?${params.toString()}`);
        }}
        onNavigateToDevice={onNavigateToDevice}
        onNavigateToTopology={onNavigateToTopology}
      />
    );
  }
  if (activeTab === 'alert-rules') {
    return (
      <AlertRulesTab language={language} currentUsername={currentUser?.username} currentRole={currentUser?.role} showToast={showToast} activeAlertSection="alert-rules" onNavigateAlertSection={setActiveTab} />
    );
  }
  if (activeTab === 'alert-history') {
    return (
      <AlertHistoryTab
        language={language}
        currentUsername={currentUser?.username}
        showToast={showToast}
        activeAlertSection="alert-history"
        onNavigateAlertSection={setActiveTab}
        onNavigateToDevice={onNavigateToDevice}
        onNavigateToTopology={onNavigateToTopology}
      />
    );
  }
  return (
    <AlertMaintenanceTab
      currentRole={currentUser?.role}
      language={language}
      currentUsername={currentUser?.username}
      showToast={showToast}
      activeAlertSection="maintenance"
      onNavigateAlertSection={setActiveTab}
    />
  );
});

const InventoryRouteView: React.FC = React.memo(() => {
  const { inventorySubPage, language, t, setActiveTab, currentUser, fetchDevicesData } = useCoreApp();
  const inv = useInventory();
  if (inventorySubPage === 'servers' || inventorySubPage === 'dumb-devices') {
    return ( <InventoryServersTab language={language} t={t} setActiveTab={setActiveTab} setSelectedDevice={inv.setSelectedDevice} assetType={inventorySubPage === 'dumb-devices' ? 'dumb_device' : 'server'} currentUserRole={currentUser?.role} /> );
  }
  return (
    <InventoryDevicesTab
      handleImport={inv.handleImport}
      handleExport={inv.handleExport}
      handleShowDetails={inv.handleShowDetails}
      handleTestConnection={inv.handleTestConnection}
      deviceConnectionChecks={inv.deviceConnectionChecks}
      connectionTestingDeviceId={inv.connectionTestingDeviceId}
      setShowEditModal={inv.setShowEditModal}
      setEditingDevice={inv.setEditingDevice}
      setEditForm={inv.setEditForm}
      setSelectedDevice={inv.setSelectedDevice}
      setActiveTab={setActiveTab}
      onRefresh={fetchDevicesData}
      language={language}
      currentUserRole={currentUser?.role}
      t={t}
    />
  );
});

const DcimRouteView: React.FC = React.memo(() => {
  const { dcimRoute, language, t, navTo, currentUser } = useCoreApp();
  const dcimPermissions = useMemo( () => resolveDcimPermissions(currentUser?.role, currentUser as any), [currentUser], );
  const dcimRoomsSubRoute = useMemo(
    () => (dcimRoute && dcimRoute.section === 'rooms'
      ? {subView: dcimRoute.subView, buildingId: dcimRoute.buildingId, floorId: dcimRoute.floorId, roomId: dcimRoute.roomId, siteId: dcimRoute.siteId, scope: dcimRoute.scope,}
      : undefined),
    [dcimRoute?.section, dcimRoute?.subView, dcimRoute?.buildingId, dcimRoute?.floorId, dcimRoute?.roomId, dcimRoute?.siteId, dcimRoute?.scope],
  );
  const zh = language === 'zh';
  const hasAnyPerm = hasAnyDcimPermission(dcimPermissions);
  const defaultDcimPath = resolveDefaultDcimPath(dcimPermissions);
  const sectionPermitted = Boolean( hasAnyPerm && (!dcimRoute || dcimRoute.isRoot || !dcimRoute.isValid || dcimPermissions[dcimRoute.section]), );
  if (!hasAnyPerm || !sectionPermitted) {
    return (
      <div className="flex flex-1 items-center justify-center p-6">
        <div role="alert" className="w-full max-w-lg rounded-2xl border border-amber-200/80 bg-white/95 p-6 shadow-sm dark:border-amber-500/30 dark:bg-slate-900/90">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-50 text-amber-600 dark:bg-amber-500/15 dark:text-amber-400">
              <ShieldAlert size={20} />
            </div>
            <div className="min-w-0 flex-1">
              <h2 className="text-base font-semibold text-slate-900 dark:text-white"> {zh ? '无权访问该基础设施模块' : 'Access Denied to DCIM Workspace'} </h2>
              <p className="mt-1.5 text-sm text-slate-600 dark:text-slate-300">
                {zh
                  ? '当前账号缺少访问该基础设施（DCIM）页面的权限。请联系管理员分配相应的 DCIM 查看权限。'
                  : 'Your account does not have permission to view this DCIM section. Contact an administrator for access.'}
              </p>
              <div className="mt-4 flex flex-wrap gap-2">
                {defaultDcimPath && (
                  <button type="button" onClick={() => navTo(defaultDcimPath)} className="rounded-lg bg-[#0078d4] px-3.5 py-2 text-xs font-medium text-white hover:bg-[#106ebe] transition-colors">
                    {zh ? '前往已授权 DCIM 页面' : 'Open Permitted DCIM Page'}
                  </button>
                )}
                <button type="button" onClick={() => navTo('/dashboard')} className="rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-white/15 dark:bg-white/5 dark:text-slate-200 dark:hover:bg-white/10 transition-colors">
                  {zh ? '返回首页' : 'Back to Home'}
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  }
  if (!dcimRoute || !dcimRoute.isValid) {
    const permittedEntries = [
      dcimPermissions.overview ? { label: zh ? '资源总览' : 'Overview', path: buildDcimOverviewPath() } : null,
      dcimPermissions.rooms ? { label: zh ? '机房管理' : 'Rooms', path: buildDcimRoomsPath() } : null,
      dcimPermissions.racks ? { label: zh ? '机柜管理' : 'Racks', path: buildDcimRacksPath() } : null,
      dcimPermissions.odf ? { label: zh ? '光配管理' : 'ODF', path: buildDcimOdfPath() } : null,
    ].filter(Boolean) as Array<{ label: string; path: string }>;
    return (
      <div className="flex flex-1 items-center justify-center p-6">
        <div role="alert" className="w-full max-w-lg rounded-2xl border border-rose-200/80 bg-white/95 p-6 shadow-sm dark:border-rose-500/30 dark:bg-slate-900/90">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-rose-50 text-rose-600 dark:bg-rose-500/15 dark:text-rose-400">
              <AlertTriangle size={20} />
            </div>
            <div className="min-w-0 flex-1">
              <h2 className="text-base font-semibold text-slate-900 dark:text-white"> {zh ? '未找到对应的 DCIM 路径' : 'Invalid DCIM Route'} </h2>
              <p className="mt-1.5 text-sm text-slate-600 dark:text-slate-300">
                {zh
                  ? '请求的基础设施路径无效或不受支持，系统不会自动跳转到无关资源。请选择下方入口返回有效工作台：'
                  : 'The requested DCIM path is invalid or unsupported. Select a valid DCIM workspace below:'}
              </p>
              {dcimRoute?.invalidPath && (
                <p className="mt-2 rounded-lg bg-slate-100 px-3 py-1.5 font-mono text-xs text-slate-700 break-all dark:bg-white/10 dark:text-slate-200">
                  {dcimRoute.invalidPath}
                </p>
              )}
              <div className="mt-4 flex flex-wrap gap-2">
                {permittedEntries.map((entry) => (
                  <button key={entry.path} type="button" onClick={() => navTo(entry.path)} className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:border-[#0078d4] hover:text-[#0078d4] dark:border-white/15 dark:bg-white/5 dark:text-slate-200 transition-colors">
                    {entry.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  }
  if (dcimRoute.isRoot) return lazyPanelFallback;
  if (dcimRoute.section === 'overview') {
    return (
      <DcimOverviewPage
        language={language}
        initialSubView={dcimRoute.subView === 'map' || dcimRoute.subView === 'globe' ? dcimRoute.subView : 'default'}
        initialSiteId={dcimRoute.siteId}
        onNavigateDcim={navTo}
      />
    );
  }
  if (dcimRoute.section === 'rooms') {
    return ( <RackManagementTab language={language} t={t} dcimSection="rooms" initialSubRoute={dcimRoomsSubRoute} onNavigateDcim={navTo} /> );
  }
  if (dcimRoute.section === 'racks') {
    return (
      <DcimRackDirectoryPage
        language={language}
        t={t}
        initialSubView={
          dcimRoute.subView === 'rack-detail' || dcimRoute.subView === 'rack-elevation' || dcimRoute.subView === 'rack-scene'
            ? dcimRoute.subView
            : 'directory'
        }
        initialRackId={dcimRoute.rackId}
        initialSiteId={dcimRoute.siteId}
        initialRoomId={dcimRoute.roomId}
        onNavigateDcim={navTo}
      />
    );
  }
  return (
    <OdfManagementTab
      language={language}
      initialFrameId={dcimRoute.frameId}
      initialPanelId={dcimRoute.panelId}
      initialTab={
        dcimRoute.subView === 'cables' || dcimRoute.subView === 'jumpers' || dcimRoute.subView === 'trace'
          ? dcimRoute.subView
          : 'frames'
      }
      initialSiteId={dcimRoute.siteId}
      onNavigateDcim={navTo}
    />
  );
});

const TopologyRouteView: React.FC = React.memo(() => {
  const { language, showToast, navTo, navigate, currentUser } = useCoreApp();
  const { hasModule, systemInfo } = useSystem();
  const topo = useTopologyContext();
  const { handleShowDetails } = useInventory();
  const setMonitorSelectedDevice = useMonitoringStore((s) => s.setMonitorSelectedDevice);
  const userIdentity = currentUser?.id || currentUser?.username || '';
  const authRevisionKey = `${userIdentity}:${currentUser?.role || ''}:${systemInfo?.license?.policy_revision ?? 0}:${(systemInfo?.license?.modules || []).join(',')}`;
  return (
    <TopologyPage
      language={language}
      userRole={currentUser?.role}
      userIdentity={userIdentity}
      authRevisionKey={authRevisionKey}
      hasModule={hasModule}
      onShowToast={showToast}
      onNavigateQuickOp={(path, options) => {
        if (options?.openInNewTab) {
          const popup = window.open(path, '_blank', 'noopener,noreferrer');
          if (popup) {
            popup.focus();
          } else {
            showToast(
              language === 'zh'
                ? '浏览器阻止了新窗口，请允许本站弹出窗口后重试'
                : 'The browser blocked the new window. Allow pop-ups for this site and retry.',
              'info',
            );
          }
          return;
        }
        navigate(path, options?.state ? { state: options.state } : undefined);
      }}
      topologyDiscoveryRunning={topo.topologyDiscoveryRunning}
      topologyDiscoveryProgress={topo.topologyDiscoveryProgress}
      topologyDiscoveryDevices={topo.topologyDiscoveryDevices}
      topologyDiscoveryDevicePagination={topo.topologyDiscoveryDevicePagination}
      topologyDiscoveryHasMoreDevices={topo.topologyDiscoveryHasMoreDevices}
      topologyDiscoveryLoadingMore={topo.topologyDiscoveryLoadingMore}
      topologyDiscoveryLoadMoreError={topo.topologyDiscoveryLoadMoreError}
      loadMoreTopologyDiscoveryDevices={topo.loadMoreTopologyDiscoveryDevices}
      topologySites={topo.topologySites}
      topologyDataError={topo.topologyDataError}
      topologyDataTruncated={topo.topologyDataTruncated}
      topologyTruncationInfo={topo.topologyTruncationInfo}
      topologyStats={topo.topologyStats}
      topologyLinkStats={topo.topologyLinkStats}
      topologySearch={topo.topologySearch}
      topologySiteFilter={topo.topologySiteFilter}
      topologyGraphView={topo.topologyGraphView}
      topologyTagFilter={topo.topologyTagFilter}
      topologyRoleFilter={topo.topologyRoleFilter}
      topologyStatusFilter={topo.topologyStatusFilter}
      topologyLinkStatusFilter={topo.topologyLinkStatusFilter}
      topologyProtocolFilter={topo.topologyProtocolFilter}
      topologySiteOptions={topo.topologySiteOptions}
      topologyTagOptions={topo.topologyTagOptions}
      topologyTagCandidateDevices={topo.topologyTagCandidateDevices}
      topologyRoleOptions={topo.topologyRoleOptions}
      topologyVisibleDevices={topo.topologyVisibleDevices}
      topologyVisibleLinks={topo.topologyVisibleLinks}
      selectedTopologyDeviceId={topo.selectedTopologyDeviceId}
      selectedTopologyLinkKey={topo.selectedTopologyLinkKey}
      selectedTopologyDevice={topo.selectedTopologyDevice}
      selectedTopologyLink={topo.selectedTopologyLink}
      topologyNeighborDevices={topo.topologyNeighborDevices}
      topologyDeviceLinks={topo.topologyDeviceLinks}
      topologyPriorityDevices={topo.topologyPriorityDevices}
      topologyOrphanDevices={topo.topologyOrphanDevices}
      topologyCanvasRef={topo.topologyRef}
      hideStaleLinks={topo.hideStaleLinks}
      onHideStaleLinksChange={topo.setHideStaleLinks}
      hideOrphanDevices={topo.hideOrphanDevices}
      onHideOrphanDevicesChange={topo.setHideOrphanDevices}
      onRefreshTopologyData={topo.handleRefreshTopologyData}
      onTriggerDiscovery={topo.handleTriggerDiscovery}
      onCancelDiscovery={topo.handleCancelDiscovery}
      onExportMap={topo.handleExportMap}
      onTopologySearchChange={topo.setTopologySearch}
      onTopologySiteFilterChange={topo.setTopologySiteFilter}
      onTopologyGraphViewChange={topo.setTopologyGraphView}
      onTopologyTagFilterChange={topo.setTopologyTagFilter}
      onTopologyRoleFilterChange={topo.setTopologyRoleFilter}
      onTopologyStatusFilterChange={topo.setTopologyStatusFilter}
      onTopologyLinkStatusFilterChange={topo.setTopologyLinkStatusFilter}
      onTopologyProtocolFilterChange={topo.setTopologyProtocolFilter}
      onSelectTopologyDevice={topo.setSelectedTopologyDeviceId}
      onSelectTopologyLink={topo.setSelectedTopologyLinkKey}
      onConfirmTopologyRelation={topo.handleConfirmTopologyRelation}
      loadTopologyHistory={topo.loadTopologyHistory}
      onOpenWorkspace={(device) => {
        const workspaceUrl = `/access/workspace?device_id=${encodeURIComponent(device.id)}&auto=normal`;
        const workspaceWindow = window.open(workspaceUrl, '_blank', 'noopener,noreferrer');
        if (workspaceWindow) {
          workspaceWindow.focus();
        } else {
          showToast( language === 'zh' ? '浏览器阻止了新窗口，请允许本站弹出窗口后重试' : 'The browser blocked the new window. Allow pop-ups for this site and retry.', 'info',);
        }
      }}
      onOpenDeviceDetail={handleShowDetails}
      onOpenMonitoring={() => {
        const dev = topo.selectedTopologyDevice;
        if (dev) {
          setMonitorSelectedDevice(dev);
          const p = (dev.platform || '').toLowerCase();
          const serverKeywords = ['linux', 'ubuntu', 'centos', 'debian', 'redhat', 'rocky', 'alma', 'windows', 'winrm', 'server'];
          const isServer = serverKeywords.some((kw) => p.includes(kw))
            || (dev.device_category || '').toLowerCase().includes('server')
            || (dev.role || '').toLowerCase().includes('server')
            || ((dev as any).asset_type || '').toLowerCase().includes('server');
          navTo(isServer ? '/monitor/servers' : '/assets/network-devices');
        } else {
          navTo('/assets/network-devices');
        }
      }}
      formatTopologyPort={topo.formatTopologyPort}
      formatTopologyInterfaceTelemetry={topo.formatTopologyInterfaceTelemetry}
      formatTopologyLastSeen={topo.formatTopologyLastSeen}
      formatTopologyOperationalState={topo.formatTopologyOperationalState}
      formatTopologyEvidenceLabel={topo.formatTopologyEvidenceLabel}
      getTopologyOperationalTone={topo.getTopologyOperationalTone}
    />
  );
});

const AutomationRouteView: React.FC = React.memo(() => {
  const { automationPage, t, language, devices, navigate, showToast, currentUser } = useCoreApp();
  const auto = useAutomationContext();
  const { getPlatformLabel } = useConfigContext();
  const { handleShowDetails, selectedDevice } = useInventory();
  const monitorOverview = useMonitoringStore((s) => s.monitorOverview);
  switch (automationPage) {
    case 'execute':
      return (
        <AutomationExecuteTab
          t={t}
          language={language}
          sectionHeaderRowClass={sectionHeaderRowClass}
          devices={devices}
          rememberedBatchDevices={auto.rememberedBatchDevices}
          selectedDevice={selectedDevice}
          batchMode={auto.batchMode}
          batchDeviceIds={auto.batchDeviceIds}
          automationSearch={auto.automationSearch}
          scenarioSearch={auto.scenarioSearch}
          changeTicket={auto.changeTicket}
          setChangeTicket={auto.setChangeTicket}
          filteredScenarios={auto.filteredScenarios}
          quickPlaybookScenario={auto.quickPlaybookScenario}
          quickPlaybookVars={auto.quickPlaybookVars}
          quickPlaybookPlatform={auto.quickPlaybookPlatform}
          quickPlaybookDryRun={auto.quickPlaybookDryRun}
          quickPlaybookConcurrency={auto.quickPlaybookConcurrency}
          quickPlaybookPreview={auto.quickPlaybookPreview}
          quickRiskConfirmed={auto.quickRiskConfirmed}
          hasQuickTargets={auto.hasQuickTargets}
          quickMissingRequiredFields={auto.quickMissingRequiredFields}
          quickHasMixedPlatforms={auto.quickHasMixedPlatforms}
          quickPlatformMismatch={auto.quickPlatformMismatch}
          isQuickPlaybookRunning={auto.isQuickPlaybookRunning}
          quickExecutionResult={auto.quickExecutionResult}
          executionStatus={auto.executionStatus}
          wsCompleteMsg={auto.wsCompleteMsg}
          deviceStatusMap={auto.deviceStatusMap}
          quickQueryRunning={auto.quickQueryRunning}
          quickQueryOutput={auto.quickQueryOutput}
          quickQueryLabel={auto.quickQueryLabel}
          quickQueryStructured={auto.quickQueryStructured}
          quickQueryView={auto.quickQueryView}
          quickQueryMaximized={auto.quickQueryMaximized}
          quickQueryCommands={auto.quickQueryCommands}
          quickQueryTable={auto.quickQueryTable}
          savedQueries={auto.savedQueries}
          onNavigate={navigate}
          onAutomationSearchChange={auto.handleAutomationSearch}
          onScenarioSearchChange={auto.handleScenarioSearch}
          onToggleBatchMode={auto.handleToggleBatchMode}
          onToggleBatchDevice={auto.handleToggleBatchDevice}
          onRememberDevice={auto.rememberBatchDevice}
          onSelectDevice={auto.handleSelectAutomationDevice}
          handleClearSelection={auto.handleClearSelection}
          onOpenCustomCommandModal={() => auto.setShowCustomCommandModal(true)}
          onOpenScenario={auto.openQuickPlaybookModal}
          onClearScenario={auto.handleClearQuickScenario}
          onQuickPlaybookVarChange={(key: string, value: any) => auto.setQuickPlaybookVars((current: any) => ({ ...current, [key]: value }))}
          onQuickPlaybookConcurrencyChange={auto.setQuickPlaybookConcurrency}
          onQuickRiskConfirmedChange={auto.setQuickRiskConfirmed}
          onRunValidation={(changeTicket?: string) => auto.runQuickPlaybook(true, changeTicket)}
          onRunApply={(changeTicket?: string) => auto.runQuickPlaybook(false, changeTicket)}
          onRunQuickQuery={auto.runQuickQuery}
          onResetQuickQuery={auto.handleResetQuickQuery}
          onQuickQueryViewChange={auto.setQuickQueryView}
          onQuickQueryMaximizedChange={auto.setQuickQueryMaximized}
          onOpenCommandPreview={() => auto.setShowCmdPreviewModal(true)}
          onExportQuickQueryTable={auto.exportQuickQueryTable}
          copyTextWithFallback={auto.copyTextWithFallback}
          showToast={showToast}
          onResetExecutionState={auto.handleResetQuickExecutionState}
          getPlatformLabel={getPlatformLabel}
        />
      );
    case 'scripts':
      return <ScriptManagementTab language={language} showToast={showToast} />;
    case 'playbooks':
      return (
        <AutomationPlaybooksTab
          t={t}
          language={language}
          scenarioSearch={auto.scenarioSearch}
          filteredScenarios={auto.filteredScenarios}
          selectedScenario={auto.selectedScenario}
          playbookVars={auto.playbookVars}
          playbookPreview={auto.playbookPreview}
          playbookPlatform={auto.playbookPlatform}
          playbookDeviceIds={auto.playbookDeviceIds}
          playbookConcurrency={auto.playbookConcurrency}
          executionStatus={auto.executionStatus}
          playbookDryRun={auto.playbookDryRun}
          devices={devices}
          platforms={auto.platforms}
          onScenarioSearchChange={auto.handleScenarioSearch}
          onSelectScenario={auto.handleSelectPlaybookScenario}
          onPlatformChange={auto.handlePlaybookPlatformChange}
          onVariableChange={auto.handlePlaybookVariableChange}
          onToggleDevice={auto.handleTogglePlaybookDevice}
          onConcurrencyChange={auto.setPlaybookConcurrency}
          onPreview={() => auto.previewPlaybook(auto.selectedScenario, auto.playbookPlatform, auto.playbookVars)}
          onExecuteValidation={() => auto.executePlaybook(true)}
          onExecuteApply={() => auto.executePlaybook(false)}
          currentUser={currentUser}
        />
      );
    case 'scenarios':
      return (
        <AutomationScenariosTab
          t={t}
          language={language}
          scenarioSearch={auto.scenarioSearch}
          filteredScenarios={auto.filteredScenarios}
          platforms={auto.platforms}
          onScenarioSearchChange={auto.handleScenarioSearch}
          onOpenManualScenarioDraft={auto.openManualScenarioDraft}
          onUseScenario={(scenario: any) => navigate('/change-orders/new', { state: { scenarioId: scenario.id } })}
        />
      );
    case 'history':
    case 'schedule-history':
    case 'queries':
      return <ExecutionScheduleTab t={t} language={language} showToast={showToast} initialTab="history" devices={devices} onRerun={auto.handleRerun} />;
    case 'schedule':
      return <ExecutionScheduleTab t={t} language={language} showToast={showToast} initialTab="schedules" devices={devices} onRerun={auto.handleRerun} />;
    case 'inspection':
      return <InspectionTab t={t} language={language} devices={devices} overview={monitorOverview?.device_health_summary || null} onShowDetails={handleShowDetails} initialView="overview" />;
    case 'inspection-records':
      return <InspectionTab t={t} language={language} devices={devices} overview={monitorOverview?.device_health_summary || null} onShowDetails={handleShowDetails} initialView="records" />;
    case 'scheduled-jobs':
      return <ScheduledJobsTab t={t} language={language} showToast={showToast} />;
    case 'metrics':
      return <InspectionItemsTab t={t} language={language} showToast={showToast} />;
    case 'textfsm-templates':
      return <TextFSMTemplatesTab t={t} language={language} />;
    default:
      return null;
  }
});

const ConfigRouteView: React.FC = React.memo(() => {
  const { configPage, t, language, devices, showToast } = useCoreApp();
  const cfg = useConfigContext();
  switch (configPage) {
    case 'backup':
      return (
        <ConfigBackupTab
          t={t}
          language={language}
          isTakingSnapshot={cfg.isTakingSnapshot}
          onBackupAllOnline={cfg.handleRunBackupAllOnline}
          activeRunId={cfg.activeBackupRunId}
          onBackupDevice={cfg.handleBackupSingleDevice}
          onNavigateToDiff={cfg.handleNavigateToConfigDiff}
          showToast={showToast}
        />
      );
    case 'schedule':
      return (
        <ConfigScheduleTab
          t={t}
          language={language}
          devices={devices}
          configSnapshots={cfg.configSnapshots || []}
          isTakingSnapshot={cfg.isTakingSnapshot}
          scheduleEnabled={cfg.scheduleEnabled}
          scheduleCron={cfg.scheduleCron}
          scheduleLoading={cfg.scheduleLoading}
          retentionDays={cfg.retentionDays}
          retentionMaxPerDevice={cfg.retentionMaxPerDevice}
          getVendorFromPlatform={getVendorFromPlatform}
          onToggleScheduleEnabled={() => cfg.setScheduleEnabled((v: boolean) => !v)}
          onCronChange={cfg.setScheduleCron}
          onRetentionDaysChange={cfg.setRetentionDays}
          onRetentionMaxPerDeviceChange={cfg.setRetentionMaxPerDevice}
          onSaveSchedule={cfg.saveScheduleConfig}
          onRunBackupNow={cfg.handleRunBackupAllOnline}
          showToast={showToast}
        />
      );
    case 'diff':
      return (
        <ConfigDiffViewTab
          t={t}
          language={language}
          activeDiffLines={cfg.activeDiffLines}
          activeChangeLineIndexes={cfg.activeChangeLineIndexes}
          diffFocusChangeIdx={cfg.diffFocusChangeIdx}
          diffOnlyChanges={cfg.diffOnlyChanges}
          diffShowFullBoth={cfg.diffShowFullBoth}
          diffMode={cfg.diffMode}
          renderedDiffLines={cfg.renderedDiffLines}
          fullSideBySideRows={cfg.fullSideBySideRows}
          diffChangeBlocks={cfg.diffChangeBlocks}
          filteredDiffChangeBlocks={cfg.filteredDiffChangeBlocks}
          diffBlockQuery={cfg.diffBlockQuery}
          diffLineRefs={cfg.diffLineRefs}
          configDiffLeft={cfg.configDiffLeft}
          configDiffRight={cfg.configDiffRight}
          onToggleOnlyChanges={() => cfg.setDiffOnlyChanges((prev: boolean) => !prev)}
          onToggleFullBoth={() => cfg.setDiffShowFullBoth((prev: boolean) => !prev)}
          onDiffModeChange={cfg.setDiffMode}
          onDiffBlockQueryChange={cfg.setDiffBlockQuery}
          onReset={cfg.handleResetDiffView}
          onSelectSnapshotPair={cfg.handleSelectSnapshotPair}
          onJumpToDiff={cfg.jumpToDiff}
          onToggleQuickKeyword={(keyword: string) => cfg.setDiffBlockQuery((prev: string) => (prev.toLowerCase() === keyword ? '' : keyword))}
          onFocusDiffChangeAt={cfg.focusDiffChangeAt}
          preSelectedDeviceId={cfg.diffPreSelectedDeviceId}
        />
      );
    case 'search':
      return <ConfigSearchTab t={t} language={language} />;
    case 'drift':
      return <ConfigDriftTab language={language} t={t} />;
    case 'templates':
      return (
        <PlatformSettingsTab
          t={t}
          language={language}
          sectionHeaderRowClass={sectionHeaderRowClass}
          configTemplates={cfg.configTemplates}
          configVariableKeys={cfg.configVariableKeys}
          configMissingVariables={cfg.configMissingVariables}
          configScopedDevices={cfg.configScopedDevices}
          configScopedOnlineCount={cfg.configScopedOnlineCount}
          configReadinessScore={cfg.configReadinessScore}
          configValidationIssues={cfg.configValidationIssues}
          configValidationWarnings={cfg.configValidationWarnings}
          configWorkspaceView={cfg.configWorkspaceView}
          selectedTemplateId={cfg.selectedTemplateId}
          selectedConfigTemplate={cfg.selectedConfigTemplate}
          globalVars={cfg.globalVars}
          editorContent={cfg.editorContent}
          configRenderedPreview={cfg.configRenderedPreview}
          configScopePlatform={cfg.configScopePlatform}
          configScopeRole={cfg.configScopeRole}
          configScopeSite={cfg.configScopeSite}
          configPlatformOptions={cfg.configPlatformOptions}
          configRoleOptions={cfg.configRoleOptions}
          configSiteOptions={cfg.configSiteOptions}
          extractVars={cfg.extractVars}
          getPlatformLabel={cfg.getPlatformLabel}
          onImportVars={cfg.handleImportVars}
          onCreateTemplate={cfg.handleNewTemplate}
          onSelectTemplateIdChange={(templateId: string) => {
            cfg.setSelectedTemplateId(templateId);
            const template = cfg.configTemplates.find((item: any) => item.id === templateId);
            cfg.setEditorContent(template?.content || '');
          }}
          onAddVar={cfg.handleAddVar}
          onDeleteVar={cfg.handleDeleteVar}
          onSelectedTemplateNameChange={(value: string) => {
            cfg.setConfigTemplates((prev: any) => prev.map((template: any) => ( template.id === cfg.selectedTemplateId ? { ...template, name: value } : template )));
          }}
          onSelectedTemplateVendorChange={(value: string) => {
            cfg.setConfigTemplates((prev: any) => prev.map((template: any) => ( template.id === cfg.selectedTemplateId ? { ...template, vendor: value } : template )));
          }}
          onSelectedTemplateTypeChange={(value: string) => {
            cfg.setConfigTemplates((prev: any) => prev.map((template: any) => ( template.id === cfg.selectedTemplateId ? { ...template, type: value } : template )));
          }}
          onDiscardChanges={cfg.handleDiscardChanges}
          onConfigWorkspaceViewChange={cfg.setConfigWorkspaceView}
          onValidate={cfg.handleValidateTemplateWorkspace}
          onSaveTemplate={cfg.handleSaveTemplate}
          onCreateScenarioDraft={cfg.handleCreateScenarioDraftFromTemplate}
          onSendToAutomation={cfg.handleOpenTemplateDeploy}
          onEditorContentChange={cfg.setEditorContent}
          onConfigScopePlatformChange={cfg.setConfigScopePlatform}
          onConfigScopeRoleChange={cfg.setConfigScopeRole}
          onConfigScopeSiteChange={cfg.setConfigScopeSite}
          showToast={showToast}
        />
      );
    default:
      return null;
  }
});

const ManagementRouteView: React.FC = React.memo(() => {
  const { activeTab, language, t, users, devices, currentUser } = useCoreApp();
  const { isFeatureEnabled } = useSystem();
  const mgmt = useManagementContext();
  if (activeTab === 'compliance' && isFeatureEnabled('compliance')) {
    return (
      <ComplianceTab
        complianceOverview={mgmt.complianceOverview}
        complianceFindings={mgmt.complianceFindings}
        complianceFindingTotal={mgmt.complianceFindingTotal}
        complianceSeverityFilter={mgmt.complianceSeverityFilter}
        setComplianceSeverityFilter={mgmt.setComplianceSeverityFilter}
        complianceStatusFilter={mgmt.complianceStatusFilter}
        setComplianceStatusFilter={mgmt.setComplianceStatusFilter}
        complianceCategoryFilter={mgmt.complianceCategoryFilter}
        setComplianceCategoryFilter={mgmt.setComplianceCategoryFilter}
        compliancePage={mgmt.compliancePage}
        setCompliancePage={mgmt.setCompliancePage}
        compliancePageSize={mgmt.compliancePageSize}
        setCompliancePageSize={mgmt.setCompliancePageSize}
        complianceLoading={mgmt.complianceLoading}
        complianceRunLoading={mgmt.complianceRunLoading}
        runComplianceAudit={mgmt.runComplianceAudit}
        openComplianceFindingDetail={mgmt.openComplianceFindingDetail}
        updateComplianceFinding={mgmt.updateComplianceFinding}
        language={language}
        t={t}
      />
    );
  }
  if (activeTab === 'users' && currentUser?.role === 'Administrator' && isFeatureEnabled('user_management')) {
    return (
      <UsersTab
        users={users}
        showAddUserModal={mgmt.showAddUserModal}
        setShowAddUserModal={mgmt.setShowAddUserModal}
        showEditUserModal={mgmt.showEditUserModal}
        setShowEditUserModal={mgmt.setShowEditUserModal}
        editingUser={mgmt.editingUser}
        setEditingUser={mgmt.setEditingUser}
        newUserForm={mgmt.newUserForm}
        setNewUserForm={mgmt.setNewUserForm}
        editUserForm={mgmt.editUserForm}
        setEditUserForm={mgmt.setEditUserForm}
        showNewUserPwd={mgmt.showNewUserPwd}
        setShowNewUserPwd={mgmt.setShowNewUserPwd}
        showEditUserPwd={mgmt.showEditUserPwd}
        setShowEditUserPwd={mgmt.setShowEditUserPwd}
        handleAddUser={mgmt.handleAddUser}
        handleEditUser={mgmt.handleEditUser}
        handleToggleUserStatus={mgmt.handleToggleUserStatus}
        handleResetUserPassword={mgmt.handleResetUserPassword}
        handleDeleteUser={mgmt.handleDeleteUser}
        currentUser={currentUser}
        language={language}
        t={t}
      />
    );
  }
  if (activeTab === 'audit' && isFeatureEnabled('audit_logs')) {
    return (
      <AuditTab
        auditRows={mgmt.auditRows}
        auditTotal={mgmt.auditTotal}
        auditPage={mgmt.auditPage}
        setAuditPage={mgmt.setAuditPage}
        auditPageSize={mgmt.auditPageSize}
        setAuditPageSize={mgmt.setAuditPageSize}
        auditLoading={mgmt.auditLoading}
        auditCategoryFilter={mgmt.auditCategoryFilter}
        setAuditCategoryFilter={mgmt.setAuditCategoryFilter}
        auditSeverityFilter={mgmt.auditSeverityFilter}
        setAuditSeverityFilter={mgmt.setAuditSeverityFilter}
        auditStatusFilter={mgmt.auditStatusFilter}
        setAuditStatusFilter={mgmt.setAuditStatusFilter}
        auditTimeFilter={mgmt.auditTimeFilter}
        setAuditTimeFilter={mgmt.setAuditTimeFilter}
        openAuditEventDetail={mgmt.openAuditEventDetail}
        language={language}
        t={t}
      />
    );
  }
  if (activeTab === 'reports') {
    return <ReportsRouteView devices={devices} complianceOverview={mgmt.complianceOverview} language={language} t={t} />;
  }
  return null;
});

const ReportsRouteView: React.FC<{ devices: any[]; complianceOverview: any; language: string; t: any }> = React.memo(
  ({ devices, complianceOverview, language, t }) => {
    const { jobs, platformData } = useDashboard();
    return ( <ReportsTab devices={devices} jobs={jobs} complianceOverview={complianceOverview} platformData={platformData} language={language} t={t} /> );
  },
);

const ChangeOrderRouteView: React.FC = React.memo(() => {
  const { language, t, users, currentUser, changeOrderPage } = useCoreApp();
  const { scenarios, platforms, findMatchingPlatform } = useAutomationContext();
  const { configTemplates } = useConfigContext();
  const viewMap: Record<string, 'my_todo' | 'group_todo' | 'my_participated' | 'my_focus' | 'my_drafts' | 'create' | 'all'> = {
    'my-todo': 'my_todo',
    'group-todo': 'group_todo',
    participated: 'my_participated',
    focus: 'my_focus',
    drafts: 'my_drafts',
    new: 'create',
  };
  return (
    <ChangeOrderTab
      language={language}
      t={t}
      users={users}
      scenarios={scenarios}
      configTemplates={configTemplates}
      platforms={platforms}
      currentUser={currentUser}
      findMatchingPlatform={findMatchingPlatform}
      initialView={viewMap[changeOrderPage] ?? 'all'}
    />
  );
});

const AppMainContent: React.FC = () => {
  const { activeTab, automationPage, ipamPage, cmdbPage, language, t, navigate, showToast, setActiveTab, isAuthenticated, currentUser, devices, } = useCoreApp();
  const { isFeatureEnabled } = useSystem();
  const isStandaloneScrollTab = STANDALONE_SCROLL_TABS.has(activeTab) || (activeTab === 'automation' && automationPage === 'metrics');
  const isAiTab = activeTab === 'ai-center' || activeTab.startsWith('ai-');
  const mainClassName = `relative flex-1 min-w-0 flex flex-col min-h-0 ${isStandaloneScrollTab || isAiTab ? 'overflow-hidden' : 'overflow-y-auto'}`;
  const renderActiveRoute = () => {
    if (isAiTab) {
      return ( <AiCenterPage activeSubTab={activeTab.startsWith('ai-') && activeTab !== 'ai-center' ? activeTab.replace('ai-', '') : 'providers'} /> );
    }
    switch (activeTab) {
      case 'dashboard': return <HomeRouteView />;
      case 'overview': return <OverviewRouteView />;
      case 'monitoring': return <MonitoringCenter devices={devices} language={language} showToast={showToast} isAuthenticated={isAuthenticated} />;
      case 'health': return <DeviceHealthRouteView />;
      case 'outbound-monitoring': return <OutboundHealthPage />;
      case 'wan-circuits': return <WanCircuitsPage />;
      case 'server-monitoring': return <ServerMonitoringRouteView />;
      case 'network-monitoring':
        return (
          <NetworkMonitoring
            devices={devices}
            language={language}
            showToast={showToast}
            isAuthenticated={isAuthenticated}
            currentUserRole={currentUser?.role}
            onOpenSnmpWalk={(device) => navigate(`/monitor/snmp-walk?ip=${encodeURIComponent(device.ip_address || '')}`)}
          />
        );
      case 'snmp-walk': return <SnmpWalkPage language={language} currentUserRole={currentUser?.role} showToast={showToast} />;
      case 'monitoring-dashboards': return <GrafanaDashboardPage language={language} />;
      case 'monitoring-reports': return <MonitoringReportsPage language={language as 'zh' | 'en'} />;
      case 'monitoring-plans': return <MonitoringManagementPage language={language} mode="plans" showToast={showToast} />;
      case 'monitoring-modules': return <MonitoringManagementPage language={language} mode="modules" showToast={showToast} />;
      case 'monitoring-collectors': return <MonitoringManagementPage language={language} mode="collectors" showToast={showToast} />;
      case 'monitoring-health': return <MonitoringManagementPage language={language} mode="health" showToast={showToast} />;
      case 'telemetry-management':
        return ( <TelemetryManagementPage devices={devices} canManage={['operator', 'administrator', 'admin'].includes(String(currentUser?.role || '').toLowerCase())} /> );
      case 'access':
      case 'access-favorites':
      case 'access-history':
      case 'pam-audit':
        return <AccessRouteView />;
      case 'alerts':
      case 'alert-rules':
      case 'alert-history':
      case 'maintenance':
        return <AlertsRouteView />;
      case 'inventory': return <InventoryRouteView />;
      case 'dcim': return <DcimRouteView />;
      case 'cmdb':
        return cmdbPage === 'assets' || cmdbPage === 'devices' || cmdbPage === 'resources'
          ? <CmdbAssetManagementTab language={language} currentUser={currentUser} defaultView={cmdbPage === 'devices' ? 'devices' : undefined} defaultAdvanced={cmdbPage === 'resources'} />
          : <CmdbManagementTab language={language} cmdbPage={cmdbPage} currentUser={currentUser} />;
      case 'topology': return <TopologyRouteView />;
      case 'automation': return <AutomationRouteView />;
      case 'config': return <ConfigRouteView />;
      case 'compliance':
      case 'users':
      case 'audit':
      case 'reports':
        return <ManagementRouteView />;
      case 'platform-registry': return <PlatformRegistryTab language={language} currentUser={currentUser} />;
      case 'storage': return <StorageManagementPage language={language} currentUser={currentUser} />;
      case 'storage-files': return <StorageFilesPage language={language} currentUser={currentUser} />;
      case 'email-settings': return <NotificationChannelSettingsPage language={language} showToast={showToast} />;
      case 'open-platform': return <OpenPlatformPage language={language} showToast={showToast} />;
      case 'license': return <LicenseManagementPage language={language} currentUser={currentUser} />;
      case 'business-workbench':
        return <BusinessWorkbenchPage language={language}
          onNavigate={(target) => navigate(target === 'activations' ? '/business/activations' : '/business/resource-checks')}
          onOpenSettings={currentUser?.role === 'Administrator' ? () => navigate('/business/settings') : undefined} />;
      case 'business-checks':
        return <BusinessRequestListPage key="business-checks" language={language} kind="resource_check" canCreate={currentUser?.role === 'Administrator'} onToast={(message) => showToast(message, 'success')} />;
      case 'business-activations':
        return <BusinessRequestListPage key="business-activations" language={language} kind="activation" onOpenChecks={() => navigate('/business/resource-checks')} onToast={(message) => showToast(message, 'success')} />;
      case 'business-customers':
        return currentUser?.role === 'Administrator' ? <BusinessCustomersPage language={language} showToast={showToast} /> : null;
      case 'business-settings':
        return currentUser?.role === 'Administrator' ? <BusinessSettingsPage language={language} showToast={showToast} /> : null;
      case 'business-ownership':
        return currentUser?.role === 'Administrator' ? <BusinessOwnershipPage language={language} showToast={showToast} /> : null;
      case 'capacity': return <CapacityPlanningTab language={language} t={t} />;
      case 'ipam': return <IPAMManagementTab language={language} t={t} ipamPage={ipamPage} currentUser={currentUser} />;
      case 'path-diagnose': {
        const session = currentUser as (typeof currentUser & { tenant_id?: string });
        const historyOwner = JSON.stringify([session?.tenant_id, session?.id, session?.username,
          session?.role, session?.role_profile, session?.group_name]);
        return <IPLocatorPage key={historyOwner} language={language} t={t} mode="diagnose-only" />;
      }
      case 'nsot': return <IPLocatorPage language={language} t={t} mode="nsot-only" />;
      case 'ip-locator': return <IPLocatorPage language={language} t={t} mode="toolbox" />;
      case 'assets': return isFeatureEnabled('assets') ? <AssetManagementTab language={language} t={t} setActiveTab={setActiveTab} currentUser={currentUser} /> : null;
      case 'tags': return <TagManagementTab language={language} t={t} currentUser={currentUser} />;
      case 'credentials': return <CredentialManagementTab language={language} currentUser={currentUser} />;
      case 'change-orders': return <ChangeOrderRouteView />;
      default: return null;
    }
  };
  return (
    <main className={mainClassName} data-automation-blue={activeTab === 'automation' ? 'true' : undefined}>
      <Suspense fallback={lazyPanelFallback}> {renderActiveRoute()} </Suspense>
    </main>
  );
};

export default React.memo(AppMainContent);

