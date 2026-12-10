import React, { Suspense, lazy, useMemo } from 'react';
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
import { getPlatformLabel as getAssetPlatformLabel, PLATFORM_LABELS } from '../types';
import { sectionHeaderRowClass } from './shared';
import { hasAnyDcimPermission, resolveDcimPermissions } from './AppSidebar/navConfig';
import {
  buildDcimOdfPath,
  buildDcimOverviewPath,
  buildDcimRacksPath,
  buildDcimRoomsPath,
  resolveDefaultDcimPath,
} from '../domain/dcimRoutes';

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
const AutomationHistoryTab = lazy(() => import('../pages/AutomationHistoryTab'));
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
const SnmpWalkPage = lazy(() => import('../pages/SnmpWalkPage'));
const SnmpMetricTemplatesTab = lazy(() => import('../pages/SnmpMetricTemplatesTab'));
const RackManagementTab = lazy(() => import('../pages/RackManagementTab'));
const OdfManagementTab = lazy(() => import('../pages/OdfManagement'));
const DcimOverviewPage = lazy(() => import('../pages/Dcim/DcimOverviewPage'));
const DcimRackDirectoryPage = lazy(() => import('../pages/Dcim/DcimRackDirectoryPage'));
const CmdbManagementTab = lazy(() => import('../pages/CmdbManagementTab'));
const CmdbAssetManagementTab = lazy(() => import('../pages/CmdbAssetManagementTab'));
const CmdbResourceSearchTab = lazy(() => import('../pages/CmdbResourceSearchTab'));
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
  <div className="flex min-h-[240px] items-center justify-center rounded-2xl border border-black/5 bg-white/70 text-sm text-black/40">
    Loading...
  </div>
);

const AppMainContent: React.FC = () => {
  // Context hooks
  const coreApp = useCoreApp();
  const dashboard = useDashboard();
  const inventory = useInventory();
  const automation = useAutomationContext();
  const config = useConfigContext();
  const management = useManagementContext();
  const topology = useTopologyContext();

  const { isFeatureEnabled } = useSystem();
  const assetsTotal = useInventoryStore(state => state.assetsTotal);
  const assetsOnlineTotal = useInventoryStore(state => state.assetsOnlineTotal);
  const assetsTotalError = useInventoryStore(state => state.assetsTotalError);
  const assetsPlatformCounts = useInventoryStore(state => state.assetsPlatformCounts);
  const assetsPlatformError = useInventoryStore(state => state.assetsPlatformError);
  const fetchAssetsTotal = useInventoryStore(state => state.fetchAssetsTotal);
  const resetAssetsTotal = useInventoryStore(state => state.resetAssetsTotal);
  const monitorOverview = useMonitoringStore(state => state.monitorOverview);
  const setMonitorSelectedDevice = useMonitoringStore(state => state.setMonitorSelectedDevice);
  
  const {
    activeTab,
    inventorySubPage,
    configPage,
    automationPage,
    changeOrderPage,
    ipamPage,
    cmdbPage,
    dcimRoute,
    language,
    t,
    navigate,
    navTo,
    showToast,
    setActiveTab,
    isAuthenticated,
    currentUser,
    devices,
  } = coreApp;
  const dcimPermissions = useMemo(
    () => resolveDcimPermissions(currentUser?.role, currentUser as any),
    [currentUser],
  );
  const dcimRoomsSubRoute = useMemo(
    () =>
      dcimRoute && dcimRoute.section === 'rooms'
        ? {
            subView: dcimRoute.subView,
            buildingId: dcimRoute.buildingId,
            floorId: dcimRoute.floorId,
            roomId: dcimRoute.roomId,
            siteId: dcimRoute.siteId,
            scope: dcimRoute.scope,
          }
        : undefined,
    [
      dcimRoute?.section,
      dcimRoute?.subView,
      dcimRoute?.buildingId,
      dcimRoute?.floorId,
      dcimRoute?.roomId,
      dcimRoute?.siteId,
      dcimRoute?.scope,
    ],
  );
  const shouldLoadAssetSummary = activeTab === 'overview' || activeTab === 'access';

  const managedAssetPlatformData = useMemo(() => {
    if (!assetsPlatformCounts || assetsTotal === null || assetsTotal <= 0) return [];

    const platformColors: Record<string, string> = {
      cisco_ios: '#0ea5e9',
      cisco_xe: '#0284c7',
      cisco_nxos: '#0369a1',
      cisco_iosxr: '#7c3aed',
      huawei_vrp: '#f59e0b',
      huawei_vrpv8: '#d97706',
      huawei_yunshan: '#fbbf24',
      h3c_comware: '#f97316',
      h3c_comware_v3: '#ea580c',
      arista_eos: '#6366f1',
      juniper_junos: '#10b981',
      ruijie_rgos: '#ec4899',
      ruijie_os: '#db2777',
      zte_zxros: '#14b8a6',
      raisecom_ros: '#84cc16',
      maipu: '#a855f7',
    };
    const fallbackColors = ['#64748b', '#8b5cf6', '#06b6d4', '#84cc16', '#f43f5e', '#a3a3a3'];
    const usedColors = new Set(Object.values(platformColors));

    return Object.entries(assetsPlatformCounts)
      .filter(([, count]) => count > 0)
      .sort(([platformA, countA], [platformB, countB]) => countB - countA || platformA.localeCompare(platformB))
      .map(([platform, count]) => {
        const fallbackColorHash = Array.from(platform).reduce(
          (hash, character) => (hash * 31 + character.charCodeAt(0)) >>> 0,
          7,
        );
        let color = platformColors[platform];
        if (!color) {
          let fallbackColorIndex = fallbackColorHash % fallbackColors.length;
          for (let attempt = 0; attempt < fallbackColors.length; attempt += 1) {
            const candidate = fallbackColors[fallbackColorIndex];
            if (candidate && !usedColors.has(candidate)) {
              color = candidate;
              usedColors.add(candidate);
              break;
            }
            fallbackColorIndex = (fallbackColorIndex + 1) % fallbackColors.length;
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

  React.useEffect(() => {
    if (!isAuthenticated || !shouldLoadAssetSummary) {
      resetAssetsTotal();
      return;
    }

    resetAssetsTotal();
    const controller = new AbortController();
    const refreshAssetsTotal = () => {
      void fetchAssetsTotal(controller.signal);
    };

    refreshAssetsTotal();
    const intervalId = window.setInterval(refreshAssetsTotal, 30_000);
    return () => {
      controller.abort();
      window.clearInterval(intervalId);
    };
  }, [isAuthenticated, shouldLoadAssetSummary, currentUser?.id, currentUser?.username, fetchAssetsTotal, resetAssetsTotal]);

  const { favoriteDeviceIds, toggleFavorite } = useAccessFavorites(currentUser?.username);
  const handleFavoriteToggle = (device: { id: string }) => toggleFavorite(device.id);
  const openAccessWorkspace = (device?: { hostname?: string }) => {
    const query = device?.hostname ? `?q=${encodeURIComponent(device.hostname)}` : '';
    navigate(`/access/workspace${query}`);
  };
  
  const {
    jobs,
    notifications,
    hostResources,
    trendDays,
    setTrendDays,
    complianceTrend,
    platformData,
    dashBannerCollapsed,
    setDashBannerCollapsed,
    dashLastRefresh,
    scheduledTasks,
    unreadNotificationCount,
  } = dashboard;
  
  const {
    handleImport,
    handleExport,
    handleShowDetails,
    handleTestConnection,
    deviceConnectionChecks,
    connectionTestingDeviceId,
    setShowEditModal,
    setEditingDevice,
    setEditForm,
    setSelectedDevice,
    selectedDevice,
  } = inventory;
  
  const {
    scenarios,
    platforms,
    selectedScenario,
    scenarioSearch,
    playbookVars,
    playbookPreview,
    playbookPlatform,
    playbookDeviceIds,
    playbookConcurrency,
    playbookDryRun,
    executionStatus,
    quickPlaybookScenario,
    quickPlaybookVars,
    quickPlaybookPlatform,
    quickPlaybookDryRun,
    quickPlaybookConcurrency,
    quickPlaybookPreview,
    quickRiskConfirmed,
    filteredScenarios,
    quickMissingRequiredFields,
    quickHasMixedPlatforms,
    quickPlatformMismatch,
    isQuickPlaybookRunning,
    quickExecutionResult,
    wsCompleteMsg,
    deviceStatusMap,
    quickQueryRunning,
    quickQueryOutput,
    quickQueryLabel,
    quickQueryStructured,
    quickQueryView,
    quickQueryMaximized,
    quickQueryCommands,
    changeTicket,
    setChangeTicket,
    quickQueryTable,
    savedQueries,
    handleAutomationSearch,
    handleScenarioSearch,
    handleToggleBatchMode,
    handleToggleBatchDevice,
    handleSelectAutomationDevice,
    batchMode,
    batchDeviceIds,
    rememberedBatchDevices,
    rememberBatchDevice,
    automationSearch,
    hasQuickTargets,
    openQuickPlaybookModal,
    handleClearQuickScenario,
    runQuickPlaybook,
    runQuickQuery,
    handleResetQuickQuery,
    setQuickQueryView,
    setQuickQueryMaximized,
    exportQuickQueryTable,
    copyTextWithFallback,
    handleResetQuickExecutionState,
    handlePlaybookPlatformChange,
    handlePlaybookVariableChange,
    handleSelectPlaybookScenario,
    openManualScenarioDraft,
    executePlaybook,
    setShowCustomCommandModal,
    setQuickPlaybookVars,
    setQuickPlaybookConcurrency,
    setQuickRiskConfirmed,
    setShowCmdPreviewModal,
    handleTogglePlaybookDevice,
    setPlaybookConcurrency,
    previewPlaybook,
    handleRerun,
    selectedJob,
    setSelectedJob,
    findMatchingPlatform,
    handleClearSelection,
  } = automation;
  
  const {
    isTakingSnapshot,
    activeBackupRunId,
    scheduleEnabled,
    setScheduleEnabled,
    scheduleCron,
    setScheduleCron,
    scheduleLoading,
    retentionDays,
    setRetentionDays,
    retentionMaxPerDevice,
    setRetentionMaxPerDevice,
    saveScheduleConfig,
    configSnapshots,
    handleRunBackupAllOnline,
    handleBackupSingleDevice,
    handleNavigateToConfigDiff,
    diffPreSelectedDeviceId,
    activeDiffLines,
    activeChangeLineIndexes,
    diffFocusChangeIdx,
    diffOnlyChanges,
    diffShowFullBoth,
    diffMode,
    renderedDiffLines,
    fullSideBySideRows,
    diffChangeBlocks,
    filteredDiffChangeBlocks,
    diffBlockQuery,
    diffLineRefs,
    focusDiffChangeAt,
    configDiffLeft,
    configDiffRight,
    handleResetDiffView,
    handleSelectSnapshotPair,
    jumpToDiff,
    setDiffOnlyChanges,
    setDiffShowFullBoth,
    setDiffMode,
    setDiffBlockQuery,
    configTemplates,
    configVariableKeys,
    configMissingVariables,
    configScopedDevices,
    configScopedOnlineCount,
    configReadinessScore,
    configValidationIssues,
    configValidationWarnings,
    configWorkspaceView,
    selectedTemplateId,
    selectedConfigTemplate,
    globalVars,
    editorContent,
    configRenderedPreview,
    configScopePlatform,
    configScopeRole,
    configScopeSite,
    configPlatformOptions,
    configRoleOptions,
    configSiteOptions,
    extractVars,
    getPlatformLabel,
    handleImportVars,
    handleNewTemplate,
    setSelectedTemplateId,
    setEditorContent,
    setConfigTemplates,
    handleAddVar,
    handleDeleteVar,
    handleDiscardChanges,
    setConfigWorkspaceView,
    setConfigScopePlatform,
    setConfigScopeRole,
    setConfigScopeSite,
    handleSaveTemplate,
    handleCreateScenarioDraftFromTemplate,
    handleOpenTemplateDeploy,
    handleValidateTemplateWorkspace,
  } = config;
  
  const {
    showAddUserModal,
    setShowAddUserModal,
    showEditUserModal,
    setShowEditUserModal,
    editingUser,
    setEditingUser,
    newUserForm,
    setNewUserForm,
    editUserForm,
    setEditUserForm,
    showNewUserPwd,
    setShowNewUserPwd,
    showEditUserPwd,
    setShowEditUserPwd,
    handleAddUser,
    handleEditUser,
    auditRows,
    auditTotal,
    auditPage,
    setAuditPage,
    auditPageSize,
    setAuditPageSize,
    auditLoading,
    auditCategoryFilter,
    setAuditCategoryFilter,
    auditSeverityFilter,
    setAuditSeverityFilter,
    auditStatusFilter,
    setAuditStatusFilter,
    auditTimeFilter,
    setAuditTimeFilter,
    complianceOverview,
    complianceFindings,
    complianceFindingTotal,
    complianceSeverityFilter,
    setComplianceSeverityFilter,
    complianceStatusFilter,
    setComplianceStatusFilter,
    complianceCategoryFilter,
    setComplianceCategoryFilter,
    compliancePage,
    setCompliancePage,
    compliancePageSize,
    setCompliancePageSize,
    complianceLoading,
    complianceRunLoading,
    runComplianceAudit,
    openComplianceFindingDetail,
    updateComplianceFinding,
    openAuditEventDetail,
  } = management;
  
  // Legacy props that need to be moved to appropriate contexts
  const {
    autoRefreshEnabled,
    setAutoRefreshEnabled,
    fetchSharedData,
    fetchDevicesData,
  } = dashboard; // These should be in dashboard context
  
  // Additional context destructuring for missing props
  const { users, devicesLastUpdatedAt } = coreApp;
  
  // Topology context destructuring
  const {
    topologyDiscoveryRunning,
    topologyDiscoveryProgress,
    topologyDiscoveryDevices,
    topologySites,
    topologyDataError,
    topologyStats,
    topologyLinkStats,
    topologySearch,
    topologySiteFilter,
    topologyGraphView,
    topologyTagFilter,
    topologyRoleFilter,
    topologyStatusFilter,
    topologyLinkStatusFilter,
    topologyProtocolFilter,
    topologySiteOptions,
    topologyTagOptions,
    topologyTagCandidateDevices,
    topologyRoleOptions,
    topologyVisibleDevices,
    topologyVisibleLinks,
    selectedTopologyDeviceId,
    selectedTopologyLinkKey,
    selectedTopologyDevice,
    selectedTopologyLink,
    topologyNeighborDevices,
    topologyDeviceLinks,
    topologyPriorityDevices,
    topologyOrphanDevices,
    topologyRef,
    hideStaleLinks,
    setHideStaleLinks,
    hideOrphanDevices,
    setHideOrphanDevices,
    handleTriggerDiscovery,
    handleCancelDiscovery,
    handleRefreshTopologyData,
    handleExportMap,
    handleConfirmTopologyRelation,
    loadTopologyHistory,
    setTopologySearch,
    setTopologySiteFilter,
    setTopologyGraphView,
    setTopologyTagFilter,
    setTopologyRoleFilter,
    setTopologyStatusFilter,
    setTopologyLinkStatusFilter,
    setTopologyProtocolFilter,
    setSelectedTopologyDeviceId,
    setSelectedTopologyLinkKey,
    formatTopologyPort,
    formatTopologyInterfaceTelemetry,
    formatTopologyLastSeen,
    formatTopologyOperationalState,
    formatTopologyEvidenceLabel,
    getTopologyOperationalTone,
  } = topology;

  const isStandaloneScrollTab = 
    activeTab === 'alerts' || 
    activeTab === 'alert-rules' || 
    activeTab === 'alert-history' || 
    activeTab === 'maintenance' || 
    activeTab === 'platform-registry' ||
    activeTab === 'storage' ||
    activeTab === 'storage-files' ||
    activeTab === 'email-settings' ||
    activeTab === 'business-ownership' ||
    activeTab === 'business-workbench' ||
    activeTab === 'business-checks' ||
    activeTab === 'business-activations' ||
    activeTab === 'business-customers' ||
    activeTab === 'business-settings' ||
    activeTab === 'monitoring-dashboards' ||
    activeTab === 'snmp-walk' ||
    activeTab === 'monitoring-reports' ||
    activeTab === 'wan-circuits' ||
    activeTab === 'access' ||
    activeTab === 'access-favorites' ||
    activeTab === 'access-history' ||
    (activeTab === 'automation' && automationPage === 'metrics');
  const isAiTab = activeTab === 'ai-center' || activeTab.startsWith('ai-');

  const getDeviceFetchMode = () => {
    if (activeTab === 'inventory') return 'full';
    if (activeTab === 'telemetry-management') return 'full';
    if (activeTab === 'automation') return 'full';
    if (activeTab === 'config') return 'full';
    if (activeTab === 'topology') return 'full';
    if (activeTab === 'access' || activeTab === 'access-favorites' || activeTab === 'access-history') return 'full';
    return 'light';
  };

  const mainClassName = `relative flex-1 min-w-0 flex flex-col min-h-0 ${isStandaloneScrollTab || isAiTab ? 'overflow-hidden' : 'overflow-y-auto'}`;

  return (
    <main className={mainClassName} data-automation-blue={activeTab === 'automation' ? 'true' : undefined}>
      {activeTab === 'dashboard' && (
        <Suspense fallback={lazyPanelFallback}>
          <HomePage
            language={language}
            navigate={navigate}
            userRole={currentUser?.role}
            currentUser={currentUser}
            isAuthenticated={isAuthenticated}
            autoRefreshEnabled={autoRefreshEnabled}
            hostResources={hostResources}
          />
        </Suspense>
      )}

      {activeTab === 'overview' && (
        <Suspense fallback={lazyPanelFallback}>
          <DashboardTab
            devices={devices}
            jobs={jobs}
            scheduledTasks={scheduledTasks}
            trendDays={trendDays}
            setTrendDays={setTrendDays}
            complianceTrend={complianceTrend}
            managedAssetPlatformData={managedAssetPlatformData}
            dashBannerCollapsed={dashBannerCollapsed}
            setDashBannerCollapsed={setDashBannerCollapsed}
            dashLastRefresh={dashLastRefresh}
            autoRefreshEnabled={autoRefreshEnabled}
            setAutoRefreshEnabled={setAutoRefreshEnabled}
            fetchSharedData={fetchSharedData}
            fetchDevicesData={fetchDevicesData}
            fetchAssetsTotal={fetchAssetsTotal}
            selectedJob={selectedJob}
            setSelectedJob={setSelectedJob}
            hostResources={hostResources}
            unreadNotificationCount={unreadNotificationCount}
            notifications={notifications}
            language={language}
            t={t}
            setActiveTab={setActiveTab}
            navigate={navigate}
            assetsTotal={assetsTotal}
            assetsOnlineTotal={assetsOnlineTotal}
            assetsTotalError={assetsTotalError}
            assetsPlatformError={assetsPlatformError}
          />
        </Suspense>
      )}

      {activeTab === 'monitoring' && (
        <Suspense fallback={lazyPanelFallback}>
          <MonitoringCenter
            devices={devices}
            language={language}
            showToast={showToast}
            isAuthenticated={isAuthenticated}
          />
        </Suspense>
      )}

      {activeTab === 'health' && (
        <Suspense fallback={lazyPanelFallback}>
          <DeviceHealthTab
            devices={devices}
            overview={monitorOverview?.device_health_summary || null}
            language={language}
            onShowDetails={handleShowDetails}
            onOpenMonitoring={() => navTo('/monitor/telemetry')}
          />
        </Suspense>
      )}

      {activeTab === 'outbound-monitoring' && (
        <Suspense fallback={lazyPanelFallback}>
          <OutboundHealthPage />
        </Suspense>
      )}

      {activeTab === 'wan-circuits' && (
        <Suspense fallback={lazyPanelFallback}>
          <WanCircuitsPage />
        </Suspense>
      )}

      {activeTab === 'server-monitoring' && (
        <Suspense fallback={lazyPanelFallback}>
          <ServerMonitoring
            devices={devices}
            hostResources={hostResources}
            language={language}
            showToast={showToast}
            isAuthenticated={isAuthenticated}
          />
        </Suspense>
      )}

      {activeTab === 'network-monitoring' && (
        <Suspense fallback={lazyPanelFallback}>
          <NetworkMonitoring
            devices={devices}
            language={language}
            showToast={showToast}
            isAuthenticated={isAuthenticated}
            currentUserRole={currentUser?.role}
            onOpenSnmpWalk={(device) => navigate(`/monitor/snmp-walk?ip=${encodeURIComponent(device.ip_address || '')}`)}
          />
        </Suspense>
      )}

      {activeTab === 'snmp-walk' && (
        <Suspense fallback={lazyPanelFallback}>
          <SnmpWalkPage
            language={language}
            currentUserRole={currentUser?.role}
            showToast={showToast}
          />
        </Suspense>
      )}

      {activeTab === 'monitoring-dashboards' && (
        <Suspense fallback={lazyPanelFallback}>
          <GrafanaDashboardPage language={language} />
        </Suspense>
      )}

      {activeTab === 'monitoring-reports' && (
        <Suspense fallback={lazyPanelFallback}>
          <MonitoringReportsPage language={language as 'zh' | 'en'} />
        </Suspense>
      )}

      {activeTab === 'access' && (
        <Suspense fallback={lazyPanelFallback}>
          <AccessCenterTab
            devices={devices}
            assetsTotal={assetsTotal}
            assetsTotalError={assetsTotalError}
            language={language}
            showToast={showToast}
            favoriteDeviceIds={favoriteDeviceIds}
            onToggleFavorite={handleFavoriteToggle}
          />
        </Suspense>
      )}

      {activeTab === 'monitoring-plans' && (
        <Suspense fallback={lazyPanelFallback}>
          <MonitoringManagementPage language={language} mode="plans" showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'monitoring-modules' && (
        <Suspense fallback={lazyPanelFallback}>
          <MonitoringManagementPage language={language} mode="modules" showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'monitoring-collectors' && (
        <Suspense fallback={lazyPanelFallback}>
          <MonitoringManagementPage language={language} mode="collectors" showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'telemetry-management' && (
        <Suspense fallback={lazyPanelFallback}>
          <TelemetryManagementPage
            devices={devices}
            canManage={['operator', 'administrator', 'admin'].includes(String(currentUser?.role || '').toLowerCase())}
          />
        </Suspense>
      )}

      {activeTab === 'monitoring-health' && (
        <Suspense fallback={lazyPanelFallback}>
          <MonitoringManagementPage language={language} mode="health" showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'access-favorites' && (
        <Suspense fallback={lazyPanelFallback}>
          <AccessFavoritesTab
            devices={devices}
            language={language}
            favoriteDeviceIds={favoriteDeviceIds}
            onToggleFavorite={handleFavoriteToggle}
            onOpenWorkspace={openAccessWorkspace}
            showToast={showToast}
          />
        </Suspense>
      )}

      {activeTab === 'access-history' && (
        <Suspense fallback={lazyPanelFallback}>
          <PAMAuditTab
            language={language}
            showToast={showToast}
            scope="mine"
            currentUsername={currentUser?.username}
          />
        </Suspense>
      )}

      {activeTab === 'pam-audit' && (
        <Suspense fallback={lazyPanelFallback}>
          <PAMAuditTab language={language} showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'alerts' && (
        <Suspense fallback={lazyPanelFallback}>
          <AlertDeskTab
            language={language}
            currentUsername={currentUser?.username}
            showToast={showToast}
            activeAlertSection="alerts"
            onNavigateAlertSection={(section: string) => setActiveTab(section)}
            onOpenMaintenanceForAlert={(alert: any) => {
              const params = new URLSearchParams({
                open: '1',
                name: alert ? `${alert.hostname || alert.ip_address || 'Alert'} Maintenance` : '',
                target_ip: alert?.ip_address || '',
              });
              navigate(`/maintenance?${params.toString()}`);
            }}
            onNavigateToDevice={(deviceId: string) => {
              const device = devices.find((d: any) => d.id === deviceId);
              if (device) handleShowDetails(device);
            }}
            onNavigateToTopology={(deviceId: string) => {
              setSelectedTopologyDeviceId(deviceId);
              setActiveTab('topology');
            }}
          />
        </Suspense>
      )}

      {activeTab === 'alert-rules' && (
        <Suspense fallback={lazyPanelFallback}>
          <AlertRulesTab
            language={language}
            currentUsername={currentUser?.username}
            showToast={showToast}
            activeAlertSection="alert-rules"
            onNavigateAlertSection={(section: string) => setActiveTab(section)}
          />
        </Suspense>
      )}

      {activeTab === 'alert-history' && (
        <Suspense fallback={lazyPanelFallback}>
          <AlertHistoryTab
            language={language}
            currentUsername={currentUser?.username}
            showToast={showToast}
            activeAlertSection="alert-history"
            onNavigateAlertSection={(section: string) => setActiveTab(section)}
            onNavigateToDevice={(deviceId: string) => {
              const device = devices.find((d: any) => d.id === deviceId);
              if (device) handleShowDetails(device);
            }}
            onNavigateToTopology={(deviceId: string) => {
              setSelectedTopologyDeviceId(deviceId);
              setActiveTab('topology');
            }}
          />
        </Suspense>
      )}

      {activeTab === 'maintenance' && (
        <Suspense fallback={lazyPanelFallback}>
          <AlertMaintenanceTab
            language={language}
            currentUsername={currentUser?.username}
            showToast={showToast}
            activeAlertSection="maintenance"
            onNavigateAlertSection={(section: string) => setActiveTab(section)}
          />
        </Suspense>
      )}

      {activeTab === 'inventory' && inventorySubPage === 'devices' && (
        <Suspense fallback={lazyPanelFallback}>
          <InventoryDevicesTab
            handleImport={handleImport}
            handleExport={handleExport}
            handleShowDetails={handleShowDetails}
            handleTestConnection={handleTestConnection}
            deviceConnectionChecks={deviceConnectionChecks}
            connectionTestingDeviceId={connectionTestingDeviceId}
            setShowEditModal={setShowEditModal}
            setEditingDevice={setEditingDevice}
            setEditForm={setEditForm}
            setSelectedDevice={setSelectedDevice}
            setActiveTab={setActiveTab}
            onRefresh={fetchDevicesData}
            language={language}
            currentUserRole={currentUser?.role}
            t={t}
          />
        </Suspense>
      )}

      {activeTab === 'inventory' && inventorySubPage === 'servers' && (
        <Suspense fallback={lazyPanelFallback}>
          <InventoryServersTab language={language} t={t} setActiveTab={setActiveTab} setSelectedDevice={setSelectedDevice} />
        </Suspense>
      )}

      {activeTab === 'dcim' && (() => {
        const zh = language === 'zh';
        const hasAnyPerm = hasAnyDcimPermission(dcimPermissions);
        const defaultDcimPath = resolveDefaultDcimPath(dcimPermissions);
        const sectionPermitted = Boolean(
          hasAnyPerm && (!dcimRoute || dcimRoute.isRoot || !dcimRoute.isValid || dcimPermissions[dcimRoute.section]),
        );

        if (!hasAnyPerm || !sectionPermitted) {
          return (
            <div className="flex flex-1 items-center justify-center p-6">
              <div
                role="alert"
                className="w-full max-w-lg rounded-2xl border border-amber-200/80 bg-white/95 p-6 shadow-sm dark:border-amber-500/30 dark:bg-slate-900/90"
              >
                <div className="flex items-start gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-50 text-amber-600 dark:bg-amber-500/15 dark:text-amber-400">
                    <ShieldAlert size={20} />
                  </div>
                  <div className="min-w-0 flex-1">
                    <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                      {zh ? '无权访问该基础设施模块' : 'Access Denied to DCIM Workspace'}
                    </h2>
                    <p className="mt-1.5 text-sm text-slate-600 dark:text-slate-300">
                      {zh
                        ? '当前账号缺少访问该基础设施（DCIM）页面的权限。请联系管理员分配相应的 DCIM 查看权限。'
                        : 'Your account does not have permission to view this DCIM section. Contact an administrator for access.'}
                    </p>
                    <div className="mt-4 flex flex-wrap gap-2">
                      {defaultDcimPath && (
                        <button
                          type="button"
                          onClick={() => navTo(defaultDcimPath)}
                          className="rounded-lg bg-[#0078d4] px-3.5 py-2 text-xs font-medium text-white hover:bg-[#106ebe] transition-colors"
                        >
                          {zh ? '前往已授权 DCIM 页面' : 'Open Permitted DCIM Page'}
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => navTo('/dashboard')}
                        className="rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-white/15 dark:bg-white/5 dark:text-slate-200 dark:hover:bg-white/10 transition-colors"
                      >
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
              <div
                role="alert"
                className="w-full max-w-lg rounded-2xl border border-rose-200/80 bg-white/95 p-6 shadow-sm dark:border-rose-500/30 dark:bg-slate-900/90"
              >
                <div className="flex items-start gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-rose-50 text-rose-600 dark:bg-rose-500/15 dark:text-rose-400">
                    <AlertTriangle size={20} />
                  </div>
                  <div className="min-w-0 flex-1">
                    <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                      {zh ? '未找到对应的 DCIM 路径' : 'Invalid DCIM Route'}
                    </h2>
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
                        <button
                          key={entry.path}
                          type="button"
                          onClick={() => navTo(entry.path)}
                          className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:border-[#0078d4] hover:text-[#0078d4] dark:border-white/15 dark:bg-white/5 dark:text-slate-200 transition-colors"
                        >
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

        if (dcimRoute.isRoot) {
          return lazyPanelFallback;
        }

        return (
          <Suspense fallback={lazyPanelFallback}>
            {dcimRoute.section === 'overview' && (
              <DcimOverviewPage
                language={language}
                initialSubView={
                  dcimRoute.subView === 'map' || dcimRoute.subView === 'globe'
                    ? dcimRoute.subView
                    : 'default'
                }
                initialSiteId={dcimRoute.siteId}
                onNavigateDcim={navTo}
              />
            )}
            {dcimRoute.section === 'rooms' && (
              <RackManagementTab
                language={language}
                t={t}
                dcimSection="rooms"
                initialSubRoute={dcimRoomsSubRoute}
                onNavigateDcim={navTo}
              />
            )}
            {dcimRoute.section === 'racks' && (
              <DcimRackDirectoryPage
                language={language}
                t={t}
                initialSubView={
                  dcimRoute.subView === 'rack-detail'
                  || dcimRoute.subView === 'rack-elevation'
                  || dcimRoute.subView === 'rack-scene'
                    ? dcimRoute.subView
                    : 'directory'
                }
                initialRackId={dcimRoute.rackId}
                initialSiteId={dcimRoute.siteId}
                initialRoomId={dcimRoute.roomId}
                onNavigateDcim={navTo}
              />
            )}
            {dcimRoute.section === 'odf' && (
              <OdfManagementTab
                language={language}
                initialFrameId={dcimRoute.frameId}
                initialPanelId={dcimRoute.panelId}
                initialTab={
                  dcimRoute.subView === 'cables'
                  || dcimRoute.subView === 'jumpers'
                  || dcimRoute.subView === 'trace'
                    ? dcimRoute.subView
                    : 'frames'
                }
                initialSiteId={dcimRoute.siteId}
                onNavigateDcim={navTo}
              />
            )}
          </Suspense>
        );
      })()}

      {activeTab === 'cmdb' && (
        <Suspense fallback={lazyPanelFallback}>
          {cmdbPage === 'assets' ? (
            <CmdbAssetManagementTab language={language} currentUser={currentUser} />
          ) : cmdbPage === 'resources' ? (
            <CmdbResourceSearchTab language={language} />
          ) : (
            <CmdbManagementTab language={language} cmdbPage={cmdbPage} currentUser={currentUser} />
          )}
        </Suspense>
      )}

      {activeTab === 'topology' && (
        <Suspense fallback={lazyPanelFallback}>
          <TopologyPage
            language={language}
            topologyDiscoveryRunning={topologyDiscoveryRunning}
            topologyDiscoveryProgress={topologyDiscoveryProgress}
            topologyDiscoveryDevices={topologyDiscoveryDevices}
            topologySites={topologySites}
            topologyDataError={topologyDataError}
            topologyStats={topologyStats}
            topologyLinkStats={topologyLinkStats}
            topologySearch={topologySearch}
            topologySiteFilter={topologySiteFilter}
            topologyGraphView={topologyGraphView}
            topologyTagFilter={topologyTagFilter}
            topologyRoleFilter={topologyRoleFilter}
            topologyStatusFilter={topologyStatusFilter}
            topologyLinkStatusFilter={topologyLinkStatusFilter}
            topologyProtocolFilter={topologyProtocolFilter}
            topologySiteOptions={topologySiteOptions}
            topologyTagOptions={topologyTagOptions}
            topologyTagCandidateDevices={topologyTagCandidateDevices}
            topologyRoleOptions={topologyRoleOptions}
            topologyVisibleDevices={topologyVisibleDevices}
            topologyVisibleLinks={topologyVisibleLinks}
            selectedTopologyDeviceId={selectedTopologyDeviceId}
            selectedTopologyLinkKey={selectedTopologyLinkKey}
            selectedTopologyDevice={selectedTopologyDevice}
            selectedTopologyLink={selectedTopologyLink}
            topologyNeighborDevices={topologyNeighborDevices}
            topologyDeviceLinks={topologyDeviceLinks}
            topologyPriorityDevices={topologyPriorityDevices}
            topologyOrphanDevices={topologyOrphanDevices}
            topologyCanvasRef={topologyRef}
            hideStaleLinks={hideStaleLinks}
            onHideStaleLinksChange={setHideStaleLinks}
            hideOrphanDevices={hideOrphanDevices}
            onHideOrphanDevicesChange={setHideOrphanDevices}
            onRefreshTopologyData={handleRefreshTopologyData}
            onTriggerDiscovery={handleTriggerDiscovery}
            onCancelDiscovery={handleCancelDiscovery}
            onExportMap={handleExportMap}
            onTopologySearchChange={setTopologySearch}
            onTopologySiteFilterChange={setTopologySiteFilter}
            onTopologyGraphViewChange={setTopologyGraphView}
            onTopologyTagFilterChange={setTopologyTagFilter}
            onTopologyRoleFilterChange={setTopologyRoleFilter}
            onTopologyStatusFilterChange={setTopologyStatusFilter}
            onTopologyLinkStatusFilterChange={setTopologyLinkStatusFilter}
            onTopologyProtocolFilterChange={setTopologyProtocolFilter}
             onSelectTopologyDevice={setSelectedTopologyDeviceId}
            onSelectTopologyLink={setSelectedTopologyLinkKey}
            onConfirmTopologyRelation={handleConfirmTopologyRelation}
            loadTopologyHistory={loadTopologyHistory}
             onOpenWorkspace={(device) => {
               const workspaceUrl = `/access/workspace?device_id=${encodeURIComponent(device.id)}&auto=normal`;
               const workspaceWindow = window.open(workspaceUrl, '_blank', 'noopener,noreferrer');
               if (workspaceWindow) {
                 workspaceWindow.focus();
               } else {
                 if (String(language) === 'zh') {
                   showToast('浏览器阻止了新窗口，请允许本站弹出窗口后重试', 'info');
                   return;
                 }
                 // Never replace the topology page when a popup is blocked.
                 // Reusing the current tab made the topology view itself start
                 // the terminal session and could result in two sessions.
                 showToast(
                   language === 'zh' ? '浏览器阻止了新窗口，请允许本站弹出窗口后重试' : 'The browser blocked the new window. Allow pop-ups for this site and retry.',
                   'info',
                 );
               }
             }}
             onOpenDeviceDetail={handleShowDetails}
             onOpenMonitoring={() => {
              if (selectedTopologyDevice) {
                setMonitorSelectedDevice(selectedTopologyDevice);
                const p = (selectedTopologyDevice.platform || '').toLowerCase();
                const serverKeywords = ['linux', 'ubuntu', 'centos', 'debian', 'redhat', 'rocky', 'alma', 'windows', 'winrm', 'server'];
                const isServer = serverKeywords.some((kw) => p.includes(kw)) ||
                                 (selectedTopologyDevice.device_category || '').toLowerCase().includes('server') ||
                                 (selectedTopologyDevice.role || '').toLowerCase().includes('server') ||
                                 ((selectedTopologyDevice as any).asset_type || '').toLowerCase().includes('server');
                if (isServer) {
                  navTo('/monitor/servers');
                } else {
                  navTo('/assets/network-devices');
                }
              } else {
                navTo('/assets/network-devices');
              }
            }}
            formatTopologyPort={formatTopologyPort}
            formatTopologyInterfaceTelemetry={formatTopologyInterfaceTelemetry}
            formatTopologyLastSeen={formatTopologyLastSeen}
            formatTopologyOperationalState={formatTopologyOperationalState}
            formatTopologyEvidenceLabel={formatTopologyEvidenceLabel}
            getTopologyOperationalTone={getTopologyOperationalTone}
          />
        </Suspense>
      )}

      {activeTab === 'automation' && automationPage === 'execute' && (
        <Suspense fallback={lazyPanelFallback}>
          <AutomationExecuteTab
            t={t}
            language={language}
            sectionHeaderRowClass={sectionHeaderRowClass}
            devices={devices}
            rememberedBatchDevices={rememberedBatchDevices}
            selectedDevice={selectedDevice}
            batchMode={batchMode}
            batchDeviceIds={batchDeviceIds}
            automationSearch={automationSearch}
            scenarioSearch={scenarioSearch}
            changeTicket={changeTicket}
            setChangeTicket={setChangeTicket}
            filteredScenarios={filteredScenarios}
            quickPlaybookScenario={quickPlaybookScenario}
            quickPlaybookVars={quickPlaybookVars}
            quickPlaybookPlatform={quickPlaybookPlatform}
            quickPlaybookDryRun={quickPlaybookDryRun}
            quickPlaybookConcurrency={quickPlaybookConcurrency}
            quickPlaybookPreview={quickPlaybookPreview}
            quickRiskConfirmed={quickRiskConfirmed}
            hasQuickTargets={hasQuickTargets}
            quickMissingRequiredFields={quickMissingRequiredFields}
            quickHasMixedPlatforms={quickHasMixedPlatforms}
            quickPlatformMismatch={quickPlatformMismatch}
            isQuickPlaybookRunning={isQuickPlaybookRunning}
            quickExecutionResult={quickExecutionResult}
            executionStatus={executionStatus}
            wsCompleteMsg={wsCompleteMsg}
            deviceStatusMap={deviceStatusMap}
            quickQueryRunning={quickQueryRunning}
            quickQueryOutput={quickQueryOutput}
            quickQueryLabel={quickQueryLabel}
            quickQueryStructured={quickQueryStructured}
            quickQueryView={quickQueryView}
            quickQueryMaximized={quickQueryMaximized}
            quickQueryCommands={quickQueryCommands}
            quickQueryTable={quickQueryTable}
            savedQueries={savedQueries}
            onNavigate={navigate}
            onAutomationSearchChange={handleAutomationSearch}
            onScenarioSearchChange={handleScenarioSearch}
            onToggleBatchMode={handleToggleBatchMode}
            onToggleBatchDevice={handleToggleBatchDevice}
            onRememberDevice={rememberBatchDevice}
            onSelectDevice={handleSelectAutomationDevice}
            handleClearSelection={handleClearSelection}
            onOpenCustomCommandModal={() => setShowCustomCommandModal(true)}
            onOpenScenario={openQuickPlaybookModal}
            onClearScenario={handleClearQuickScenario}
            onQuickPlaybookVarChange={(key: string, value: any) => setQuickPlaybookVars((current: any) => ({ ...current, [key]: value }))}
            onQuickPlaybookConcurrencyChange={setQuickPlaybookConcurrency}
            onQuickRiskConfirmedChange={setQuickRiskConfirmed}
            onRunValidation={(changeTicket?: string) => runQuickPlaybook(true, changeTicket)}
            onRunApply={(changeTicket?: string) => runQuickPlaybook(false, changeTicket)}
            onRunQuickQuery={runQuickQuery}
            onResetQuickQuery={handleResetQuickQuery}
            onQuickQueryViewChange={setQuickQueryView}
            onQuickQueryMaximizedChange={setQuickQueryMaximized}
            onOpenCommandPreview={() => setShowCmdPreviewModal(true)}
            onExportQuickQueryTable={exportQuickQueryTable}
            copyTextWithFallback={copyTextWithFallback}
            showToast={showToast}
            onResetExecutionState={handleResetQuickExecutionState}
            getPlatformLabel={getPlatformLabel}
          />
        </Suspense>
      )}

      {activeTab === 'automation' && automationPage === 'scripts' && (
        <Suspense fallback={lazyPanelFallback}>
          <ScriptManagementTab language={language} showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'automation' && automationPage === 'playbooks' && (
        <Suspense fallback={lazyPanelFallback}>
          <AutomationPlaybooksTab
            t={t}
            language={language}
            scenarioSearch={scenarioSearch}
            filteredScenarios={filteredScenarios}
            selectedScenario={selectedScenario}
            playbookVars={playbookVars}
            playbookPreview={playbookPreview}
            playbookPlatform={playbookPlatform}
            playbookDeviceIds={playbookDeviceIds}
            playbookConcurrency={playbookConcurrency}
            executionStatus={executionStatus}
            playbookDryRun={playbookDryRun}
            devices={devices}
            platforms={platforms}
            onScenarioSearchChange={handleScenarioSearch}
            onSelectScenario={handleSelectPlaybookScenario}
            onPlatformChange={handlePlaybookPlatformChange}
            onVariableChange={handlePlaybookVariableChange}
            onToggleDevice={handleTogglePlaybookDevice}
            onConcurrencyChange={setPlaybookConcurrency}
            onPreview={() => previewPlaybook(selectedScenario, playbookPlatform, playbookVars)}
            onExecuteValidation={() => executePlaybook(true)}
            onExecuteApply={() => executePlaybook(false)}
            currentUser={currentUser}
          />
        </Suspense>
      )}

      {activeTab === 'automation' && automationPage === 'scenarios' && (
        <Suspense fallback={lazyPanelFallback}>
          <AutomationScenariosTab
            t={t}
            language={language}
            scenarioSearch={scenarioSearch}
            filteredScenarios={filteredScenarios}
            platforms={platforms}
            onScenarioSearchChange={handleScenarioSearch}
            onOpenManualScenarioDraft={openManualScenarioDraft}
            onUseScenario={(scenario: any) => {
              // Redirect to Change Order creation with the scenario pre-selected
              navigate('/change-orders/new', { state: { scenarioId: scenario.id } });
            }}
          />
        </Suspense>
      )}

      {activeTab === 'automation' && (automationPage === 'history' || automationPage === 'schedule-history' || automationPage === 'queries') && (
        <Suspense fallback={lazyPanelFallback}>
          <ExecutionScheduleTab 
            t={t} 
            language={language} 
            showToast={showToast} 
            initialTab="history" 
            devices={devices}
            onRerun={handleRerun}
          />
        </Suspense>
      )}

      {activeTab === 'automation' && automationPage === 'inspection' && (
        <Suspense fallback={lazyPanelFallback}>
          <InspectionTab
            t={t}
            language={language}
            devices={devices}
            overview={monitorOverview?.device_health_summary || null}
            onShowDetails={handleShowDetails}
            initialView="overview"
          />
        </Suspense>
      )}

      {activeTab === 'automation' && automationPage === 'inspection-records' && (
        <Suspense fallback={lazyPanelFallback}>
          <InspectionTab
            t={t}
            language={language}
            devices={devices}
            overview={monitorOverview?.device_health_summary || null}
            onShowDetails={handleShowDetails}
            initialView="records"
          />
        </Suspense>
      )}

      {activeTab === 'automation' && automationPage === 'schedule' && (
        <Suspense fallback={lazyPanelFallback}>
          <ExecutionScheduleTab 
            t={t} 
            language={language} 
            showToast={showToast} 
            initialTab="schedules" 
            devices={devices}
            onRerun={handleRerun}
          />
        </Suspense>
      )}

      {/* Consolidated with automationPage === 'history' above */}

      {activeTab === 'automation' && automationPage === 'scheduled-jobs' && (
        <Suspense fallback={lazyPanelFallback}>
          <ScheduledJobsTab t={t} language={language} showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'automation' && automationPage === 'metrics' && (
        <Suspense fallback={lazyPanelFallback}>
          <InspectionItemsTab t={t} language={language} showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'automation' && automationPage === 'textfsm-templates' && (
        <Suspense fallback={lazyPanelFallback}>
          <TextFSMTemplatesTab t={t} language={language} />
        </Suspense>
      )}

      {activeTab === 'compliance' && isFeatureEnabled('compliance') && (
        <Suspense fallback={lazyPanelFallback}>
          <ComplianceTab
            complianceOverview={complianceOverview}
            complianceFindings={complianceFindings}
            complianceFindingTotal={complianceFindingTotal}
            complianceSeverityFilter={complianceSeverityFilter}
            setComplianceSeverityFilter={setComplianceSeverityFilter}
            complianceStatusFilter={complianceStatusFilter}
            setComplianceStatusFilter={setComplianceStatusFilter}
            complianceCategoryFilter={complianceCategoryFilter}
            setComplianceCategoryFilter={setComplianceCategoryFilter}
            compliancePage={compliancePage}
            setCompliancePage={setCompliancePage}
            compliancePageSize={compliancePageSize}
            setCompliancePageSize={setCompliancePageSize}
            complianceLoading={complianceLoading}
            complianceRunLoading={complianceRunLoading}
            runComplianceAudit={runComplianceAudit}
            openComplianceFindingDetail={openComplianceFindingDetail}
            updateComplianceFinding={updateComplianceFinding}
            language={language}
            t={t}
          />
        </Suspense>
      )}

      {activeTab === 'config' && configPage === 'backup' && (
        <Suspense fallback={lazyPanelFallback}>
          <ConfigBackupTab
            t={t}
            language={language}
            isTakingSnapshot={isTakingSnapshot}
            onBackupAllOnline={handleRunBackupAllOnline}
            activeRunId={activeBackupRunId}
            onBackupDevice={handleBackupSingleDevice}
            onNavigateToDiff={handleNavigateToConfigDiff}
            showToast={showToast}
          />
        </Suspense>
      )}

      {activeTab === 'config' && configPage === 'schedule' && (
        <Suspense fallback={lazyPanelFallback}>
          <ConfigScheduleTab
            t={t}
            language={language}
            devices={devices}
            configSnapshots={configSnapshots || []}
            isTakingSnapshot={isTakingSnapshot}
            scheduleEnabled={scheduleEnabled}
            scheduleCron={scheduleCron}
            scheduleLoading={scheduleLoading}
            retentionDays={retentionDays}
            retentionMaxPerDevice={retentionMaxPerDevice}
            getVendorFromPlatform={(platform?: string) => {
              const p = (platform || '').toLowerCase();
              if (p.includes('cisco')) return 'Cisco';
              if (p.includes('juniper') || p.includes('junos')) return 'Juniper';
              if (p.includes('huawei')) return 'Huawei';
              if (p.includes('h3c')) return 'H3C';
              if (p.includes('arista')) return 'Arista';
              return 'Other';
            }}
            onToggleScheduleEnabled={() => setScheduleEnabled((v: boolean) => !v)}
            onCronChange={setScheduleCron}
            onRetentionDaysChange={setRetentionDays}
            onRetentionMaxPerDeviceChange={setRetentionMaxPerDevice}
            onSaveSchedule={saveScheduleConfig}
            onRunBackupNow={handleRunBackupAllOnline}
            showToast={showToast}
          />
        </Suspense>
      )}

      {activeTab === 'config' && configPage === 'diff' && (
        <Suspense fallback={lazyPanelFallback}>
          <ConfigDiffViewTab
            t={t}
            language={language}
            activeDiffLines={activeDiffLines}
            activeChangeLineIndexes={activeChangeLineIndexes}
            diffFocusChangeIdx={diffFocusChangeIdx}
            diffOnlyChanges={diffOnlyChanges}
            diffShowFullBoth={diffShowFullBoth}
            diffMode={diffMode}
            renderedDiffLines={renderedDiffLines}
            fullSideBySideRows={fullSideBySideRows}
            diffChangeBlocks={diffChangeBlocks}
            filteredDiffChangeBlocks={filteredDiffChangeBlocks}
            diffBlockQuery={diffBlockQuery}
            diffLineRefs={diffLineRefs}
            configDiffLeft={configDiffLeft}
            configDiffRight={configDiffRight}
            onToggleOnlyChanges={() => setDiffOnlyChanges((prev: boolean) => !prev)}
            onToggleFullBoth={() => setDiffShowFullBoth((prev: boolean) => !prev)}
            onDiffModeChange={setDiffMode}
            onDiffBlockQueryChange={setDiffBlockQuery}
            onReset={handleResetDiffView}
            onSelectSnapshotPair={handleSelectSnapshotPair}
            onJumpToDiff={jumpToDiff}
            onToggleQuickKeyword={(keyword: string) => setDiffBlockQuery((prev: string) => (prev.toLowerCase() === keyword ? '' : keyword))}
            onFocusDiffChangeAt={focusDiffChangeAt}
            preSelectedDeviceId={diffPreSelectedDeviceId}
          />
        </Suspense>
      )}

      {activeTab === 'config' && configPage === 'search' && (
        <Suspense fallback={lazyPanelFallback}>
          <ConfigSearchTab t={t} language={language} />
        </Suspense>
      )}
      {activeTab === 'config' && configPage === 'templates' && (
        <Suspense fallback={lazyPanelFallback}>
          <PlatformSettingsTab
            t={t}
            language={language}
            sectionHeaderRowClass={sectionHeaderRowClass}
            configTemplates={configTemplates}
            configVariableKeys={configVariableKeys}
            configMissingVariables={configMissingVariables}
            configScopedDevices={configScopedDevices}
            configScopedOnlineCount={configScopedOnlineCount}
            configReadinessScore={configReadinessScore}
            configValidationIssues={configValidationIssues}
            configValidationWarnings={configValidationWarnings}
            configWorkspaceView={configWorkspaceView}
            selectedTemplateId={selectedTemplateId}
            selectedConfigTemplate={selectedConfigTemplate}
            globalVars={globalVars}
            editorContent={editorContent}
            configRenderedPreview={configRenderedPreview}
            configScopePlatform={configScopePlatform}
            configScopeRole={configScopeRole}
            configScopeSite={configScopeSite}
            configPlatformOptions={configPlatformOptions}
            configRoleOptions={configRoleOptions}
            configSiteOptions={configSiteOptions}
            extractVars={extractVars}
            getPlatformLabel={getPlatformLabel}
            onImportVars={handleImportVars}
            onCreateTemplate={handleNewTemplate}
            onSelectTemplateIdChange={(templateId: string) => {
              setSelectedTemplateId(templateId);
              const template = configTemplates.find((item: any) => item.id === templateId);
              setEditorContent(template?.content || '');
            }}
            onAddVar={handleAddVar}
            onDeleteVar={handleDeleteVar}
            onSelectedTemplateNameChange={(value: string) => {
              setConfigTemplates((prev: any) => prev.map((template: any) => (
                template.id === selectedTemplateId ? { ...template, name: value } : template
              )));
            }}
            onSelectedTemplateVendorChange={(value: string) => {
              setConfigTemplates((prev: any) => prev.map((template: any) => (
                template.id === selectedTemplateId ? { ...template, vendor: value } : template
              )));
            }}
            onSelectedTemplateTypeChange={(value: string) => {
              setConfigTemplates((prev: any) => prev.map((template: any) => (
                template.id === selectedTemplateId ? { ...template, type: value } : template
              )));
            }}
            onDiscardChanges={handleDiscardChanges}
            onConfigWorkspaceViewChange={setConfigWorkspaceView}
            onValidate={handleValidateTemplateWorkspace}
            onSaveTemplate={handleSaveTemplate}
            onCreateScenarioDraft={handleCreateScenarioDraftFromTemplate}
            onSendToAutomation={handleOpenTemplateDeploy}
            onEditorContentChange={setEditorContent}
            onConfigScopePlatformChange={setConfigScopePlatform}
            onConfigScopeRoleChange={setConfigScopeRole}
            onConfigScopeSiteChange={setConfigScopeSite}
            showToast={showToast}
          />
        </Suspense>
      )}

      {activeTab === 'platform-registry' && (
        <Suspense fallback={lazyPanelFallback}>
          <PlatformRegistryTab language={language} currentUser={currentUser} />
        </Suspense>
      )}

      {activeTab === 'storage' && (
        <Suspense fallback={lazyPanelFallback}>
          <StorageManagementPage language={language} currentUser={currentUser} />
        </Suspense>
      )}

      {activeTab === 'storage-files' && (
        <Suspense fallback={lazyPanelFallback}>
          <StorageFilesPage language={language} currentUser={currentUser} />
        </Suspense>
      )}

      {activeTab === 'email-settings' && (
        <Suspense fallback={lazyPanelFallback}>
          <NotificationChannelSettingsPage language={language} showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'business-workbench' && (
        <Suspense fallback={lazyPanelFallback}>
          <BusinessWorkbenchPage language={language} onNavigate={(target) => navigate(target === 'activations' ? '/business/activations' : '/business/resource-checks')} />
        </Suspense>
      )}

      {activeTab === 'business-checks' && (
        <Suspense fallback={lazyPanelFallback}>
          <BusinessRequestListPage key="business-checks" language={language} kind="resource_check" canCreate={currentUser?.role === 'Administrator'} onToast={(message) => showToast(message, 'success')} />
        </Suspense>
      )}

      {activeTab === 'business-activations' && (
        <Suspense fallback={lazyPanelFallback}>
          <BusinessRequestListPage key="business-activations" language={language} kind="activation" onToast={(message) => showToast(message, 'success')} />
        </Suspense>
      )}

      {activeTab === 'business-customers' && currentUser?.role === 'Administrator' && (
        <Suspense fallback={lazyPanelFallback}>
          <BusinessCustomersPage language={language} showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'business-settings' && currentUser?.role === 'Administrator' && (
        <Suspense fallback={lazyPanelFallback}>
          <BusinessSettingsPage language={language} showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'business-ownership' && currentUser?.role === 'Administrator' && (
        <Suspense fallback={lazyPanelFallback}>
          <BusinessOwnershipPage language={language} showToast={showToast} />
        </Suspense>
      )}

      {activeTab === 'users' && currentUser?.role === 'Administrator' && isFeatureEnabled('user_management') && (
        <Suspense fallback={lazyPanelFallback}>
          <UsersTab
            users={users}
            showAddUserModal={showAddUserModal}
            setShowAddUserModal={setShowAddUserModal}
            showEditUserModal={showEditUserModal}
            setShowEditUserModal={setShowEditUserModal}
            editingUser={editingUser}
            setEditingUser={setEditingUser}
            newUserForm={newUserForm}
            setNewUserForm={setNewUserForm}
            editUserForm={editUserForm}
            setEditUserForm={setEditUserForm}
            showNewUserPwd={showNewUserPwd}
            setShowNewUserPwd={setShowNewUserPwd}
            showEditUserPwd={showEditUserPwd}
            setShowEditUserPwd={setShowEditUserPwd}
            handleAddUser={handleAddUser}
            handleEditUser={handleEditUser}
            language={language}
            t={t}
          />
        </Suspense>
      )}

      {activeTab === 'audit' && isFeatureEnabled('audit_logs') && (
        <Suspense fallback={lazyPanelFallback}>
          <AuditTab
            auditRows={auditRows}
            auditTotal={auditTotal}
            auditPage={auditPage}
            setAuditPage={setAuditPage}
            auditPageSize={auditPageSize}
            setAuditPageSize={setAuditPageSize}
            auditLoading={auditLoading}
            auditCategoryFilter={auditCategoryFilter}
            setAuditCategoryFilter={setAuditCategoryFilter}
            auditSeverityFilter={auditSeverityFilter}
            setAuditSeverityFilter={setAuditSeverityFilter}
            auditStatusFilter={auditStatusFilter}
            setAuditStatusFilter={setAuditStatusFilter}
            auditTimeFilter={auditTimeFilter}
            setAuditTimeFilter={setAuditTimeFilter}
            openAuditEventDetail={openAuditEventDetail}
            language={language}
            t={t}
          />
        </Suspense>
      )}

      {activeTab === 'reports' && (
        <Suspense fallback={lazyPanelFallback}>
          <ReportsTab
            devices={devices}
            jobs={jobs}
            complianceOverview={complianceOverview}
            platformData={platformData}
            language={language}
            t={t}
          />
        </Suspense>
      )}

      {activeTab === 'config' && configPage === 'drift' && (
        <Suspense fallback={lazyPanelFallback}>
          <ConfigDriftTab language={language} t={t} />
        </Suspense>
      )}

      {activeTab === 'capacity' && (
        <Suspense fallback={lazyPanelFallback}>
          <CapacityPlanningTab language={language} t={t} />
        </Suspense>
      )}

      {activeTab === 'ipam' && (
        <Suspense fallback={lazyPanelFallback}>
          <IPAMManagementTab language={language} t={t} ipamPage={ipamPage} />
        </Suspense>
      )}

      {activeTab === 'path-diagnose' && (
        <Suspense fallback={lazyPanelFallback}>
          <IPLocatorPage language={language} t={t} mode="diagnose-only" />
        </Suspense>
      )}

      {activeTab === 'nsot' && (
        <Suspense fallback={lazyPanelFallback}>
          <IPLocatorPage language={language} t={t} mode="nsot-only" />
        </Suspense>
      )}

      {activeTab === 'ip-locator' && (
        <Suspense fallback={lazyPanelFallback}>
          <IPLocatorPage language={language} t={t} mode="toolbox" />
        </Suspense>
      )}

      {activeTab === 'assets' && isFeatureEnabled('assets') && (
        <Suspense fallback={lazyPanelFallback}>
          <AssetManagementTab language={language} t={t} setActiveTab={setActiveTab} currentUser={currentUser} />
        </Suspense>
      )}

      {activeTab === 'tags' && (
        <Suspense fallback={lazyPanelFallback}>
          <TagManagementTab language={language} t={t} currentUser={currentUser} />
        </Suspense>
      )}

      {activeTab === 'credentials' && (
        <Suspense fallback={lazyPanelFallback}>
          <CredentialManagementTab language={language} currentUser={currentUser} />
        </Suspense>
      )}

      {activeTab === 'change-orders' && (
        <Suspense fallback={lazyPanelFallback}>
          <ChangeOrderTab
            language={language}
            t={t}
            users={users}
            scenarios={scenarios}
            configTemplates={configTemplates}
            platforms={platforms}
            currentUser={currentUser}
            findMatchingPlatform={findMatchingPlatform}
            initialView={changeOrderPage === 'my-todo' ? 'my_todo' : changeOrderPage === 'group-todo' ? 'group_todo' : changeOrderPage === 'participated' ? 'my_participated' : changeOrderPage === 'focus' ? 'my_focus' : changeOrderPage === 'drafts' ? 'my_drafts' : changeOrderPage === 'new' ? 'create' : 'all'}
          />
        </Suspense>
      )}

      {(activeTab === 'ai-center' || activeTab.startsWith('ai-')) && (
        <Suspense fallback={lazyPanelFallback}>
          <AiCenterPage activeSubTab={activeTab.startsWith('ai-') && activeTab !== 'ai-center' ? activeTab.replace('ai-', '') : 'providers'} />
        </Suspense>
      )}



    </main>
  );
};

export default React.memo(AppMainContent);
