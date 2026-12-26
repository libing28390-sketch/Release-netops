import React, { Suspense, useState, useEffect, useMemo, useCallback } from 'react';
import { lazyWithRetry as lazy } from './utils/lazyWithRetry';
import { Routes, Route, useLocation, useNavigate, Navigate } from 'react-router-dom';
import { Plus } from 'lucide-react';
import { useUiStore } from './store/uiStore';
import { useConfigStore } from './store/configStore';
import { useAutomationStore } from './store/automationStore';
import { useI18n } from './i18n.tsx';
import { useShallow } from 'zustand/react/shallow';
import type { ConfigVersion, Device, Job, AuditEvent, ComplianceFinding, ComplianceRunPoint, ComplianceOverview, ScheduledTask, Script, ConfigTemplate, ConfigSnapshot, DiffLine, User as UserType, ThemeMode, SessionUser, NotificationItem, HostResourceSnapshot } from './types';
import { PLATFORM_LABELS, getPlatformLabel, getVendorFromPlatform } from './types';
import AppLayout from './components/AppLayout';
import {
  OPEN_LICENSE_MODAL_EVENT,
  isLicenseRecoveryPath,
  isPlatformAdminPath,
  resolveFirstPermittedRoute,
  resolveRouteModule,
} from './domain/licenseModules';
import AppMainContent from './components/AppMainContent';
import { AppRuntimeBoundary } from './components/AppRuntimeBoundary';
import type { ToastState } from './components/ToastNotification';
import { buildConnectionTestMessage, buildConnectionTestHint, buildConnectionCheckStatus, connectionCheckBadgeMeta, formatConnectionCheckTime } from './utils/connectionHelpers';
import { useConfigDiff } from './hooks/useConfigDiff';
import { useTheme } from './hooks/useTheme';
import { useNotifications } from './hooks/useNotifications';
import { useAuth } from './hooks/useAuth';
import { useSystem, LICENSE_CHANGED_EVENT } from './hooks/useSystem';
import { useInventory, resetInventoryDeviceCache } from './hooks/useInventory';
import { useInventoryStore } from './store/inventoryStore';
import { useMonitoringStore } from './store/monitoringStore';
import { isNavItemEntitled, resolveDcimPermissions } from './components/AppSidebar/navConfig';
import { useInventoryDeleteActions } from './hooks/useInventoryDeleteActions';
import { useAutomation } from './hooks/useAutomation';
import { useMonitoring } from './hooks/useMonitoring';
import { useUserManagement } from './hooks/useUserManagement';
import { useAdminUsers } from './hooks/useAdminUsers';
import { useHistoryAuditCompliance } from './hooks/useHistoryAuditCompliance';
import { useTopologyVisibleDevices } from './hooks/useTopologyVisibleDevices';
import { useEscapeClose } from './hooks/useEscapeClose';
import { useTopologySelectionSync } from './hooks/useTopologySelectionSync';
import { useResourceSignals } from './hooks/useResourceSignals';
import { useConfigRollbackAction } from './hooks/useConfigRollbackAction';
import { exportInventoryToExcel } from './utils/inventoryExport';
import { copyTextWithFallback } from './utils/clipboard';
import { getTopologyOperationalTone, type TopologyOperationalState } from './utils/topologyCore';
import { formatResourcePercent, formatCompactResourcePercent } from './utils/resourceFormatters';
import {
  formatTopologyPort as formatTopologyPortValue,
  formatTopologyEvidenceLabel as formatTopologyEvidenceLabelValue,
  formatTopologyOperationalState as formatTopologyOperationalStateValue,
  formatTopologyLastSeen as formatTopologyLastSeenValue,
} from './utils/topologyFormatters';
import { getRouteContext } from './utils/routeContext';
import { preloadRouteChunk, resetRoutePreloadRegistry } from './utils/routePreload';
import { isDcimPath, parseDcimPath, resolveDefaultDcimPath, resolveLegacyDcimRedirect, type ParsedDcimRoute } from './domain/dcimRoutes';
import { avatarPresets, renderAvatarContent } from './utils/avatarPresets';
import { usePageTitle } from './hooks/usePageTitle';
import { useCommandPalette } from './hooks/useCommandPalette';
import { useUserProfile } from './hooks/useUserProfile';
import { useScenarioDraft } from './hooks/useScenarioDraft';
import { useTopology } from './hooks/useTopology';
import { useConfigWorkspace } from './hooks/useConfigWorkspace';
import { useConfigSnapshots } from './hooks/useConfigSnapshots';
import { useDeviceFormActions } from './hooks/useDeviceFormActions';
import { useDeviceConnectionAndSnmp } from './hooks/useDeviceConnectionAndSnmp';
import { useDeviceDetail } from './hooks/useDeviceDetail';
import { useInventoryImportExport } from './hooks/useInventoryImportExport';
import { AppProviders } from './contexts/AppProviders';
import { authHeaders } from './api/http';

const TerminalWindow = lazy(() => import('./components/access/TerminalWindow'));
const AppModals = lazy(() => import('./components/modals/AppModals').then(({ AppModals: Component }) => ({ default: Component })));
const TicketsPage = lazy(() => import('./pages/Tickets'));
const CustomCommandModal = lazy(() => import('./components/CustomCommandModal'));
const AddScenarioModal = lazy(() => import('./components/AddScenarioModal'));
const CommandPreviewModal = lazy(() => import('./components/CommandPreviewModal'));
const SetupWizard = lazy(() => import('./components/SetupWizard'));
const LoginScreen = lazy(() => import('./components/LoginScreen'));
const LicenseManagementPage = lazy(() => import('./pages/LicenseManagementPage'));

// Types imported from ./types — re-export User as UserType to avoid clash with lucide-react User icon

type AppSharedLookupSetters = {
  sessionIdentity: string;
  setScripts: React.Dispatch<React.SetStateAction<Script[]>>;
  setConfigTemplates: React.Dispatch<React.SetStateAction<ConfigTemplate[]>>;
  setSelectedTemplateId: React.Dispatch<React.SetStateAction<string>>;
  setGlobalVars: React.Dispatch<React.SetStateAction<Array<{ id?: string; key: string; value: string }>>>;
};

type AppSharedLookupScope = 'none' | 'automation' | 'configuration' | 'all';

type AppSharedLookupOptions = {force?: boolean;};

const APP_SHARED_LOOKUP_CACHE_TTL_MS = 120_000;

const fingerprintSessionToken = (token: string) => {
  // This fingerprint is only an in-memory change detector. The token itself
  // is never returned, persisted, or logged.
  let first = 0x811c9dc5;
  let second = 0x9e3779b9;
  for (let index = 0; index < token.length; index += 1) {
    const code = token.charCodeAt(index);
    first = Math.imul(first ^ code, 0x01000193);
    second = Math.imul(second ^ code, 0x85ebca6b);
  }
  return `${(first >>> 0).toString(36)}-${(second >>> 0).toString(36)}`;
};

type AppSharedLookupRequest = {sessionIdentity: string; scope: Exclude<AppSharedLookupScope, 'none'>; controller: AbortController; promise: Promise<void>;};

export const useAppSharedLookups = ({sessionIdentity, setScripts, setConfigTemplates, setSelectedTemplateId, setGlobalVars,}: AppSharedLookupSetters) => {
  const inFlightRef = React.useRef<AppSharedLookupRequest | null>(null);
  const loadedAtRef = React.useRef(new Map<string, number>());
  const activeSessionIdentityRef = React.useRef(sessionIdentity);
  activeSessionIdentityRef.current = sessionIdentity;
  useEffect(() => () => {
    const request = inFlightRef.current;
    if (request?.sessionIdentity === sessionIdentity) {
      request.controller.abort();
      inFlightRef.current = null;
    }
    if (activeSessionIdentityRef.current !== sessionIdentity) {
      loadedAtRef.current.clear();
    }
  }, [sessionIdentity]);
  return useCallback((scope: AppSharedLookupScope = 'all', options: AppSharedLookupOptions = {}) => {
    if (!sessionIdentity || scope === 'none') return Promise.resolve();
    const cacheKey = `${sessionIdentity}:${scope}`;
    const lastLoadedAt = loadedAtRef.current.get(cacheKey) || 0;
    if (!options.force && Date.now() - lastLoadedAt < APP_SHARED_LOOKUP_CACHE_TTL_MS) {
      return Promise.resolve();
    }
    const currentRequest = inFlightRef.current;
    if (currentRequest?.sessionIdentity === sessionIdentity && currentRequest.scope === scope) {
      return currentRequest.promise;
    }
    if (currentRequest) {
      currentRequest.controller.abort();
      inFlightRef.current = null;
    }
    const controller = new AbortController();
    const request: AppSharedLookupRequest = { sessionIdentity, scope, controller, promise: Promise.resolve(), };
    const isCurrentRequest = () => ( inFlightRef.current === request && activeSessionIdentityRef.current === sessionIdentity && !controller.signal.aborted );
    const runRequest = async () => {
      try {
        const headers = authHeaders();
        const init = { headers, signal: controller.signal };
        const resources = scope === 'automation' ? ['scripts'] as const : scope === 'configuration' ? ['templates', 'vars'] as const : ['scripts', 'templates', 'vars'] as const;
        const responses = await Promise.all(resources.map((resource) => {
          if (resource === 'scripts') return fetch('/api/scripts', init);
          if (resource === 'templates') return fetch('/api/config-templates?page=1&page_size=200&sort=updated', init);
          return fetch('/api/vars', init);
        }));
        if (!isCurrentRequest()) return;
        if (responses.some((response) => response.status === 401)) {
          window.dispatchEvent(new Event('netops:auth-expired'));
          return;
        }
        let allResourcesLoaded = true;
        for (const [index, resource] of resources.entries()) {
          const response = responses[index];
          if (!response.ok) {
            allResourcesLoaded = false;
            continue;
          }
          const payload = await response.json();
          if (!isCurrentRequest()) return;
          if (resource === 'scripts') {
            setScripts(Array.isArray(payload) ? payload : []);
          } else if (resource === 'templates') {
            const templates: ConfigTemplate[] = Array.isArray(payload) ? payload : (Array.isArray(payload?.items) ? payload.items : []);
            setConfigTemplates(templates);
            setSelectedTemplateId((current) => current || templates[0]?.id || '');
          } else {
            setGlobalVars(Array.isArray(payload) ? payload : []);
          }
        }
        if (allResourcesLoaded && isCurrentRequest()) loadedAtRef.current.set(cacheKey, Date.now());
      } catch (error) {
        if (isCurrentRequest() && !(error instanceof DOMException && error.name === 'AbortError')) {
          console.error('Failed to fetch shared lookups:', error);
        }
      }
    };
    request.promise = runRequest().finally(() => { if (inFlightRef.current === request) inFlightRef.current = null; });
    inFlightRef.current = request;
    return request.promise;
  }, [sessionIdentity, setScripts, setConfigTemplates, setSelectedTemplateId, setGlobalVars]);
};

interface AppSharedDataRefreshLifecycleArgs {
  isAuthenticated: boolean;
  pathname: string;
  activeTab: string;
  automationPage?: string;
  configPage?: string;
  changeOrderPage?: string;
  inventorySubPage: string;
  autoRefreshEnabled: boolean;
  canFetchDevices?: boolean;
  canFetchHotData?: boolean;
  canFetchAutomationLookups?: boolean;
  canFetchConfigLookups?: boolean;
  fetchSharedLookups: (scope?: AppSharedLookupScope) => Promise<void>;
  fetchHotData: () => Promise<void>;
  fetchDevicesData: () => Promise<void>;
  setIsLoading: React.Dispatch<React.SetStateAction<boolean>>;
}

export const useAppSharedDataRefreshLifecycle = ({
  isAuthenticated,
  pathname,
  activeTab,
  automationPage,
  configPage,
  changeOrderPage,
  inventorySubPage,
  autoRefreshEnabled,
  canFetchDevices = true,
  canFetchHotData = true,
  canFetchAutomationLookups = true,
  canFetchConfigLookups = true,
  fetchSharedLookups,
  fetchHotData,
  fetchDevicesData,
  setIsLoading,
}: AppSharedDataRefreshLifecycleArgs) => {
  const skipNextRouteRefreshRef = React.useRef(false);
  const deviceDependentAutomationPages = new Set([ 'playbooks', 'inspection', 'inspection-records', 'schedule', 'history', 'schedule-history', 'queries', ]);
  const shouldFetchSharedDevices = canFetchDevices
    && activeTab !== 'dashboard'
    && activeTab !== 'assets'
    && activeTab !== 'change-orders'
    && activeTab !== 'ipam'
    && activeTab !== 'dcim'
    && activeTab !== 'license'
    && !(activeTab === 'inventory' && inventorySubPage === 'devices');
  const shouldFetchRouteDevices = shouldFetchSharedDevices && (activeTab !== 'automation' || deviceDependentAutomationPages.has(automationPage || ''));
  const sharedLookupScope: AppSharedLookupScope = activeTab === 'automation' && canFetchAutomationLookups
    ? 'automation'
    : ((activeTab === 'config' && configPage === 'templates')
      || (activeTab === 'change-orders' && changeOrderPage === 'new')) && canFetchConfigLookups
      ? 'configuration'
      : 'none';
  const shouldFetchHotData = canFetchHotData && activeTab === 'overview';
  useEffect(() => {
    if (!isAuthenticated) {
      skipNextRouteRefreshRef.current = false;
      setIsLoading(false);
      return;
    }
    // The initial-load effect and route-change effect run together on the
    // first authenticated render. Let the initial load own that refresh.
    skipNextRouteRefreshRef.current = true;
    setIsLoading(true);
    const sharedDevicesLoad = shouldFetchRouteDevices ? fetchDevicesData() : Promise.resolve();
    Promise.all([ fetchSharedLookups(sharedLookupScope), shouldFetchHotData ? fetchHotData() : Promise.resolve(), sharedDevicesLoad, ]) .finally(() => setIsLoading(false));
    let hotInterval: ReturnType<typeof setInterval> | undefined;
    let lookupsInterval: ReturnType<typeof setInterval> | undefined;
    if (autoRefreshEnabled && shouldFetchHotData) {
      hotInterval = setInterval(() => { if (typeof document === 'undefined' || !document.hidden) fetchHotData(); }, 30000);
    }
    if (autoRefreshEnabled && sharedLookupScope !== 'none') {
      lookupsInterval = setInterval(() => { if (typeof document === 'undefined' || !document.hidden) fetchSharedLookups(sharedLookupScope); }, 120000);
    }
    const handleVisibilityChange = () => {
      if (document.hidden || !autoRefreshEnabled) return;
      if (shouldFetchHotData) fetchHotData();
      if (sharedLookupScope !== 'none') fetchSharedLookups(sharedLookupScope);
    };
    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      if (hotInterval) clearInterval(hotInterval);
      if (lookupsInterval) clearInterval(lookupsInterval);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, [isAuthenticated, fetchSharedLookups, fetchHotData, fetchDevicesData, activeTab, automationPage, configPage, changeOrderPage, inventorySubPage, shouldFetchRouteDevices, shouldFetchHotData, sharedLookupScope, autoRefreshEnabled, setIsLoading]);
  useEffect(() => {
    if (!isAuthenticated) return;
    if (skipNextRouteRefreshRef.current) {
      skipNextRouteRefreshRef.current = false;
      return;
    }
    fetchSharedLookups(sharedLookupScope);
    if (shouldFetchHotData) fetchHotData();
    if (shouldFetchRouteDevices && activeTab !== 'network-monitoring') {
      fetchDevicesData();
    }
  }, [isAuthenticated, pathname, fetchSharedLookups, fetchHotData, fetchDevicesData, activeTab, automationPage, configPage, changeOrderPage, inventorySubPage, shouldFetchRouteDevices, shouldFetchHotData, sharedLookupScope]);
};

// Sparkline imported from ./components/Sparkline

const App: React.FC = () => {
  const {
    sidebarCollapsed, setSidebarCollapsed,
    showSetupWizard, setShowSetupWizard,
    showUserMenu, setShowUserMenu,
    showNotifications, setShowNotifications,
    cmdPaletteOpen, setCmdPaletteOpen,
    isMobile, setIsMobile,
    showAddScenarioModal, setShowAddScenarioModal
  } = useUiStore(useShallow((s) => ({
    sidebarCollapsed: s.sidebarCollapsed, setSidebarCollapsed: s.setSidebarCollapsed,
    showSetupWizard: s.showSetupWizard, setShowSetupWizard: s.setShowSetupWizard,
    showUserMenu: s.showUserMenu, setShowUserMenu: s.setShowUserMenu,
    showNotifications: s.showNotifications, setShowNotifications: s.setShowNotifications,
    cmdPaletteOpen: s.cmdPaletteOpen, setCmdPaletteOpen: s.setCmdPaletteOpen,
    isMobile: s.isMobile, setIsMobile: s.setIsMobile,
    showAddScenarioModal: s.showAddScenarioModal, setShowAddScenarioModal: s.setShowAddScenarioModal,
  })));
  const {
    retentionDays, setRetentionDays,
    retentionMaxPerDevice, setRetentionMaxPerDevice,
    configSnapshots, setConfigSnapshots,
    configSnapshotsLoading, setConfigSnapshotsLoading,
    configCenterDevice, setConfigCenterDevice,
    configViewContent, setConfigViewContent,
    configViewSnapshot, setConfigViewSnapshot,
    configSnapshotKeyword, setConfigSnapshotKeyword,
    configSearchQuery, setConfigSearchQuery,
    configSearchResults, setConfigSearchResults,
    configSearchLoading, setConfigSearchLoading,
    isTakingSnapshot, setIsTakingSnapshot,
    activeBackupRunId, setActiveBackupRunId,
    scheduleEnabled, setScheduleEnabled,
    scheduleCron, setScheduleCron,
    scheduleLoading, setScheduleLoading
  } = useConfigStore(useShallow((s) => ({
    retentionDays: s.retentionDays, setRetentionDays: s.setRetentionDays,
    retentionMaxPerDevice: s.retentionMaxPerDevice, setRetentionMaxPerDevice: s.setRetentionMaxPerDevice,
    configSnapshots: s.configSnapshots, setConfigSnapshots: s.setConfigSnapshots,
    configSnapshotsLoading: s.configSnapshotsLoading, setConfigSnapshotsLoading: s.setConfigSnapshotsLoading,
    configCenterDevice: s.configCenterDevice, setConfigCenterDevice: s.setConfigCenterDevice,
    configViewContent: s.configViewContent, setConfigViewContent: s.setConfigViewContent,
    configViewSnapshot: s.configViewSnapshot, setConfigViewSnapshot: s.setConfigViewSnapshot,
    configSnapshotKeyword: s.configSnapshotKeyword, setConfigSnapshotKeyword: s.setConfigSnapshotKeyword,
    configSearchQuery: s.configSearchQuery, setConfigSearchQuery: s.setConfigSearchQuery,
    configSearchResults: s.configSearchResults, setConfigSearchResults: s.setConfigSearchResults,
    configSearchLoading: s.configSearchLoading, setConfigSearchLoading: s.setConfigSearchLoading,
    isTakingSnapshot: s.isTakingSnapshot, setIsTakingSnapshot: s.setIsTakingSnapshot,
    activeBackupRunId: s.activeBackupRunId, setActiveBackupRunId: s.setActiveBackupRunId,
    scheduleEnabled: s.scheduleEnabled, setScheduleEnabled: s.setScheduleEnabled,
    scheduleCron: s.scheduleCron, setScheduleCron: s.setScheduleCron,
    scheduleLoading: s.scheduleLoading, setScheduleLoading: s.setScheduleLoading,
  })));
  const {
    playbookHistoryPage, setPlaybookHistoryPage,
    playbookHistoryTotal, setPlaybookHistoryTotal,
    playbookHistoryStatusFilter, setPlaybookHistoryStatusFilter,
    playbookHistoryScenarioSearch, setPlaybookHistoryScenarioSearch,
    selectedExecDevices, setSelectedExecDevices,
    selectedExecDevicesTotal, setSelectedExecDevicesTotal,
    selectedExecDevicesPage, setSelectedExecDevicesPage,
    selectedExecDevicesStatusFilter, setSelectedExecDevicesStatusFilter,
    selectedExecDevicesLoading, setSelectedExecDevicesLoading,
    selectedExecutionDetail, setSelectedExecutionDetail,
    selectedExecutionLoading, setSelectedExecutionLoading,
    selectedDeviceDetail, setSelectedDeviceDetail,
    selectedDeviceDetailLoading, setSelectedDeviceDetailLoading,
    newScenarioForm, setNewScenarioForm,
    newScenarioVariables, setNewScenarioVariables,
    scenarioDraftOrigin, setScenarioDraftOrigin,
    isSavingScenario, setIsSavingScenario
  } = useAutomationStore(useShallow((s) => ({
    playbookHistoryPage: s.playbookHistoryPage, setPlaybookHistoryPage: s.setPlaybookHistoryPage,
    playbookHistoryTotal: s.playbookHistoryTotal, setPlaybookHistoryTotal: s.setPlaybookHistoryTotal,
    playbookHistoryStatusFilter: s.playbookHistoryStatusFilter, setPlaybookHistoryStatusFilter: s.setPlaybookHistoryStatusFilter,
    playbookHistoryScenarioSearch: s.playbookHistoryScenarioSearch, setPlaybookHistoryScenarioSearch: s.setPlaybookHistoryScenarioSearch,
    selectedExecDevices: s.selectedExecDevices, setSelectedExecDevices: s.setSelectedExecDevices,
    selectedExecDevicesTotal: s.selectedExecDevicesTotal, setSelectedExecDevicesTotal: s.setSelectedExecDevicesTotal,
    selectedExecDevicesPage: s.selectedExecDevicesPage, setSelectedExecDevicesPage: s.setSelectedExecDevicesPage,
    selectedExecDevicesStatusFilter: s.selectedExecDevicesStatusFilter, setSelectedExecDevicesStatusFilter: s.setSelectedExecDevicesStatusFilter,
    selectedExecDevicesLoading: s.selectedExecDevicesLoading, setSelectedExecDevicesLoading: s.setSelectedExecDevicesLoading,
    selectedExecutionDetail: s.selectedExecutionDetail, setSelectedExecutionDetail: s.setSelectedExecutionDetail,
    selectedExecutionLoading: s.selectedExecutionLoading, setSelectedExecutionLoading: s.setSelectedExecutionLoading,
    selectedDeviceDetail: s.selectedDeviceDetail, setSelectedDeviceDetail: s.setSelectedDeviceDetail,
    selectedDeviceDetailLoading: s.selectedDeviceDetailLoading, setSelectedDeviceDetailLoading: s.setSelectedDeviceDetailLoading,
    newScenarioForm: s.newScenarioForm, setNewScenarioForm: s.setNewScenarioForm,
    newScenarioVariables: s.newScenarioVariables, setNewScenarioVariables: s.setNewScenarioVariables,
    scenarioDraftOrigin: s.scenarioDraftOrigin, setScenarioDraftOrigin: s.setScenarioDraftOrigin,
    isSavingScenario: s.isSavingScenario, setIsSavingScenario: s.setIsSavingScenario,
  })));
  const { t, language, setLanguage } = useI18n();
  const location = useLocation();
  const navigate = useNavigate();
  const { themeMode, setThemeMode, resolvedTheme } = useTheme();
  const [toast, setToast] = useState<ToastState | null>(null);
  const showToast = useCallback((message: string, type: 'success' | 'error' | 'info' = 'info') => {
    setToast({ message, type });
    // 自动清除
    setTimeout(() => { setToast(null); }, 5000);
  }, []);
  const userMenuRef = React.useRef<HTMLDivElement | null>(null);
  const {
    isAuthenticated,
    setIsAuthenticated,
    authChecking,
    currentUser,
    setCurrentUser,
    isAuthenticating,
    loginError,
    setLoginError,
    loginForm,
    setLoginForm,
    handleLogin,
    handleLogout,
    handleLanguagePreferenceChange,
    handleSwitchUser,
    rememberMe,
    setRememberMe,
    showLoginPwd,
    setShowLoginPwd,
    mfaRequired,
    setMfaRequired,
    handleMfaVerify,
    captchaRequired,
    captchaImage,
    captchaCode,
    setCaptchaCode,
    loadingCaptcha,
    refreshCaptcha,
  } = useAuth({ language, setLanguage, showToast, setShowSetupWizard, setShowUserMenu, setShowNotifications, });
  const {
    systemInfo,
    loading: systemInfoLoading,
    error: systemInfoError,
    fetchSystemInfo,
    hasModule,
    isReadOnlyModule,
    isMinimalRecovery,
    isExpiredReadonly,
  } = useSystem();
  const entitlementsReady = isAuthenticated && Boolean(systemInfo?.license) && !systemInfoLoading;
  const monitoringAllowed = entitlementsReady && hasModule('monitoring');
  const cmdbAllowed = entitlementsReady && (hasModule('cmdb') || isReadOnlyModule('cmdb'));
  const dcimAllowed = entitlementsReady && hasModule('dcim');
  const topologyAllowed = entitlementsReady && hasModule('topology');
  const automationAllowed = entitlementsReady && hasModule('automation');
  const configAllowed = entitlementsReady && hasModule('config_basic');
  const enterpriseAllowed = entitlementsReady && hasModule('enterprise');
  const terminalAllowed = entitlementsReady && hasModule('terminal_basic');
  const [showRecoveryLicensePage, setShowRecoveryLicensePage] = useState(false);
  const dcimPermissions = useMemo( () => resolveDcimPermissions(currentUser?.role, currentUser as any), [currentUser], );
  const defaultDcimPath = useMemo(() => resolveDefaultDcimPath(dcimPermissions), [dcimPermissions]);
  const firstPermittedRoute = useMemo(
    () => resolveFirstPermittedRoute({
      hasModule,
      isReadOnlyModule,
      isMinimalRecovery,
      isExpiredReadonly,
      defaultDcimPath,
    }),
    [hasModule, isReadOnlyModule, isMinimalRecovery, isExpiredReadonly, defaultDcimPath],
  );
  const canAccessCommandPath = useCallback(
    (path: string) => {
      if (!entitlementsReady) return false;
      return isNavItemEntitled({ path }, { hasModule, isReadOnlyModule, isMinimalRecovery });
    },
    [entitlementsReady, hasModule, isReadOnlyModule, isMinimalRecovery],
  );
  const routeContext = useMemo(() => {
    const base = getRouteContext(location.pathname);
    if (isDcimPath(location.pathname)) {
      const parsedDcim = parseDcimPath(location.pathname, location.search);
      return { ...base, activeTab: 'dcim', subPage: parsedDcim.subView, dcimPage: parsedDcim.section, dcimRoute: parsedDcim as ParsedDcimRoute | null, };
    }
    return { ...base, dcimPage: '', dcimRoute: null as ParsedDcimRoute | null, };
  }, [location.pathname, location.search]);
  const { activeTab, configPage, automationPage, inventorySubPage, changeOrderPage, ipamPage, cmdbPage, dcimPage, dcimRoute } = routeContext;
  const sessionIdentity = isAuthenticated
    ? `${currentUser.id || currentUser.username}:${fingerprintSessionToken(localStorage.getItem('netops_token') || '')}`
    : '';
  // Refresh entitlements immediately on same-tab login or account switch (storage events do not fire in the same tab).
  useEffect(() => {
    if (isAuthenticated && sessionIdentity) {
      void fetchSystemInfo(false);
    }
  }, [isAuthenticated, sessionIdentity, fetchSystemInfo]);
  // Preload active route chunk only after entitlements resolve and route is permitted
  useEffect(() => {
    if (localStorage.getItem('netops_token') && entitlementsReady && !isMinimalRecovery && canAccessCommandPath(location.pathname)) {
      preloadRouteChunk(location.pathname);
    }
  }, [location.pathname, entitlementsReady, isMinimalRecovery, canAccessCommandPath]);
  const deviceFetchMode = useMemo<
    'light' | 'full' | 'paged-light' | 'all-light' | 'all-network-light' | 'all-network-topology'
  >(() => {
    if (activeTab === 'network-monitoring') return 'paged-light';
    if (activeTab === 'inventory') return 'full';
    if (activeTab === 'automation' && automationPage === 'execute') return 'all-network-light';
    if (activeTab === 'automation' && ['inspection', 'inspection-records'].includes(automationPage)) return 'all-light';
    if (activeTab === 'automation') return 'full';
    // Topology needs interface telemetry as well as device identity, while
    // config histories are not used by the graph.
    if (activeTab === 'topology') return 'all-network-topology';
    if (activeTab === 'config') return 'full';
    if (activeTab === 'access' || activeTab === 'access-favorites' || activeTab === 'access-history') return 'all-light';
    return 'light';
  }, [activeTab, automationPage]);
  const { devices, setDevices, selectedDevice, setSelectedDevice, devicesLastUpdatedAt, fetchDevicesData, normalizeDeviceRecord } = useInventory(deviceFetchMode);
  const {
    notifications,
    setNotifications,
    notificationReadMap,
    setNotificationReadMap,
    unreadNotifications,
    unreadCount: unreadNotificationCount,
    markNotificationsAsRead,
    markAllNotificationsRead
  } = useNotifications({ currentUser, language, isAuthenticated: isAuthenticated && monitoringAllowed });
  const {
    jobs, setJobs, scheduledTasks, setScheduledTasks, scenarios, platforms, playbookExecutions,
    scripts, setScripts, selectedScript, setSelectedScript, selectedAutomationTemplate, setSelectedAutomationTemplate, editedScriptContent, setEditedScriptContent,
    customCommand, setCustomCommand, onCustomCommandChange,
    scriptParams, setScriptParams, commandFavorites, setCommandFavorites, showFavorites, setShowFavorites,
    commandHistory,
    scriptVars, setScriptVars, batchMode, setBatchMode, batchDeviceIds, setBatchDeviceIds,
    batchResults, setBatchResults, isBatchRunning, setIsBatchRunning, dryRun, setDryRun,
    quickQueryOutput, setQuickQueryOutput, quickQueryRunning, setQuickQueryRunning, quickQueryLabel, setQuickQueryLabel,
    quickQueryStructured, setQuickQueryStructured, quickQueryView, setQuickQueryView, quickQueryMaximized, setQuickQueryMaximized,
    quickQueryCommands, setQuickQueryCommands, changeTicket, setChangeTicket,
    selectedJob, setSelectedJob, showCustomCommandModal, setShowCustomCommandModal, showCmdPreviewModal, setShowCmdPreviewModal,
    isAutomationTaskRunning, setIsAutomationTaskRunning, showDiff, setShowDiff, currentDiff, setCurrentDiff, customCommandVars,
    applyScriptVars, formatQuickQueryRawOutput, getQuickQueryCommands, runTask, runParsedCustomCommand, rollback, runBatchTask,
    saveFavorite, isFavorited, closeCustomCommandModal, submitCustomCommand,
    handleSelectPlaybookScenario, handlePlaybookPlatformChange, handlePlaybookVariableChange, handleTogglePlaybookDevice,
    selectedScenario, setSelectedScenario, playbookVars, setPlaybookVars, playbookDeviceIds, setPlaybookDeviceIds,
    playbookPlatform, setPlaybookPlatform, playbookDryRun, setPlaybookDryRun, playbookConcurrency, setPlaybookConcurrency,
    playbookPreview, setPlaybookPreview, quickPlaybookScenario, setQuickPlaybookScenario, quickPlaybookVars, setQuickPlaybookVars,
    quickPlaybookPlatform, setQuickPlaybookPlatform, quickPlaybookDryRun, setQuickPlaybookDryRun, quickPlaybookConcurrency, setQuickPlaybookConcurrency,
    quickPlaybookPreview, setQuickPlaybookPreview, quickRiskConfirmed, setQuickRiskConfirmed, isQuickPlaybookRunning, setIsQuickPlaybookRunning,
    quickExecutionResult, setQuickExecutionResult, wsMessages, setWsMessages, deviceStatusMap, setDeviceStatusMap,
    wsCompleteMsg, setWsCompleteMsg, activeExecutionId, setActiveExecutionId, quickQueryTable, executionStatus, setExecutionStatus,
    quickTargetDevices, quickDetectedPlatforms, quickHasMixedPlatforms, quickDetectedPlatform, quickScenarioSupportsDetectedPlatform,
    quickAutoPlatform, quickPlatformMismatch, hasQuickTargets, quickMissingRequiredFields,
    automationSearch, setAutomationSearch, handleAutomationSearch, scenarioSearch, setScenarioSearch, handleScenarioSearch, filteredScenarios,
    loadScenarios, loadPlaybookHistory, loadJobs, loadUpcomingTasks, runPlaybook, openQuickPlaybookModal, loadQuickPlaybookPreview, previewPlaybook, executePlaybook, resetAutomationSubmenuState,
    runQuickPlaybook, runQuickQuery, handleResetQuickQuery, handleToggleBatchMode, handleToggleBatchDevice, handleSelectAutomationDevice, handleClearQuickScenario, handleResetQuickExecutionState, exportQuickQueryTable,
    extractVars, splitLines,
    saveQuickQueryModalOpen, setSaveQuickQueryModalOpen, quickQuerySaveLabel, setQuickQuerySaveLabel,
    handleSaveQuickQuery,
    savedQueries,
    handleRerun,
    handleClearSelection,
    rememberedBatchDevices,
    rememberBatchDevice,
  } = useAutomation({ currentUser, isAuthenticated: isAuthenticated && entitlementsReady && (automationAllowed || enterpriseAllowed || monitoringAllowed), language, showToast, navigate, setSelectedDevice, devices, selectedDevice, activeTab, automationPage });
  useEscapeClose(saveQuickQueryModalOpen, () => setSaveQuickQueryModalOpen(false));
  const {
    globalVars,
    setGlobalVars,
    configTemplates,
    setConfigTemplates,
    selectedTemplateId,
    setSelectedTemplateId,
    editorContent,
    setEditorContent,
    configWorkspaceView,
    setConfigWorkspaceView,
    configScopePlatform,
    setConfigScopePlatform,
    configScopeRole,
    setConfigScopeRole,
    configScopeSite,
    setConfigScopeSite,
    selectedConfigTemplate,
    configVariableKeys,
    configVariableMap,
    configMissingVariables,
    configRenderedPreview,
    configPlatformOptions,
    configRoleOptions,
    configSiteOptions,
    configScopedDevices,
    configScopedOnlineCount,
    configValidationIssues,
    configValidationWarnings,
    configReadinessScore,
    refreshConfigWorkspace,
    handleImportVars,
    handleNewTemplate,
    handleAddVar,
    handleDeleteVar,
    handleDiscardChanges,
    handleValidateTemplateWorkspace,
    handleSaveTemplate,
  } = useConfigWorkspace({ devices, language, showToast, currentUser, extractVars, enabled: entitlementsReady && ((activeTab === 'config' && configAllowed) || (activeTab === 'change-orders' && enterpriseAllowed)) });
  const findMatchingPlatform = useCallback((devicePlatform: string, platforms: string[] | Record<string, any>) => {
    if (!devicePlatform) return undefined;
    const pList = Array.isArray(platforms) ? platforms : Object.keys(platforms);
    const dp = devicePlatform.toLowerCase();
    return pList.find(p => { const target = p.toLowerCase(); return dp === target || dp.includes(target) || target.includes(dp); });
  }, []);
  const [authMode, setAuthMode] = useState<'login' | 'register'>('login');
  useEffect(() => {
    const onClickOutside = (e: MouseEvent) => {
      if (userMenuRef.current && !userMenuRef.current.contains(e.target as Node)) {
        setShowUserMenu(false);
        setShowNotifications(false);
      }
    };
    document.addEventListener('mousedown', onClickOutside);
    return () => document.removeEventListener('mousedown', onClickOutside);
  }, []);
  // getVendorFromPlatform, PLATFORM_LABELS, getPlatformLabel imported from ./types
  // Quick Query (read-only commands, no history saved)
  // ---------- Config Center ----------
  // Schedule state
  const { pinnedPaths, togglePin, cmdPaletteQuery, setCmdPaletteQuery, cmdPaletteFiltered, } = useCommandPalette({ language, t, canAccessPath: canAccessCommandPath });
  // showCustomCommandModal moved to useAutomation
  // showCmdPreviewModal moved to useAutomation
  // History pagination & lazy device loading
  const handleRefreshHistory = useCallback(async (
    page = playbookHistoryPage,
    statusFilter = playbookHistoryStatusFilter,
    scenarioFilter = playbookHistoryScenarioSearch,
  ) => {
    const total = await loadPlaybookHistory(page, statusFilter, scenarioFilter);
    setPlaybookHistoryTotal(total);
  }, [playbookHistoryPage, playbookHistoryStatusFilter, playbookHistoryScenarioSearch, loadPlaybookHistory, setPlaybookHistoryTotal]);
  useEffect(() => {
    if (isAuthenticated && automationAllowed && activeTab === 'automation' && automationPage === 'queries') {
      handleRefreshHistory(playbookHistoryPage, playbookHistoryStatusFilter, playbookHistoryScenarioSearch);
    }
  }, [isAuthenticated, automationAllowed, activeTab, automationPage, playbookHistoryPage, playbookHistoryStatusFilter, playbookHistoryScenarioSearch, handleRefreshHistory]);
  const loadExecDevices = useCallback(async (executionId: string, page = 1, statusFilter = 'all', search = '') => {
    setSelectedExecDevicesLoading(true);
    try {
      const params = new URLSearchParams({ page: String(page), page_size: '10', status: statusFilter, ...(search ? { search } : {}), });
      const resp = await fetch(`/api/playbooks/${executionId}/devices?${params}`, { headers: authHeaders() });
      if (resp.ok) {
        const data = await resp.json();
        setSelectedExecDevices(data.items || []);
        setSelectedExecDevicesTotal(data.total || 0);
      }
    } catch (e) {
      console.error('Failed to load exec devices:', e);
    } finally {
      setSelectedExecDevicesLoading(false);
    }
  }, []);
  const wsRef = React.useRef<WebSocket | null>(null);
  // selectedJob moved to useAutomation
  const {
    topologySearch,
    setTopologySearch,
    topologyStatusFilter,
    setTopologyStatusFilter,
    topologyRoleFilter,
    setTopologyRoleFilter,
    topologySiteFilter,
    setTopologySiteFilter,
    topologyGraphView,
    setTopologyGraphView,
    topologyTagFilter,
    setTopologyTagFilter,
    topologyLinkStatusFilter,
    setTopologyLinkStatusFilter,
    topologyProtocolFilter,
    setTopologyProtocolFilter,
    selectedTopologyDeviceId,
    setSelectedTopologyDeviceId,
    selectedTopologyLinkKey,
    setSelectedTopologyLinkKey,
    topologyDiscoveryRunning,
    topologyDiscoveryProgress,
    topologyDiscoveryDevices,
    topologySites,
    topologyDataError,
    topologyRef,
    hideStaleLinks,
    setHideStaleLinks,
    hideOrphanDevices,
    setHideOrphanDevices,
    topologySiteOptions,
    topologyTagOptions,
    topologyTagCandidateDevices,
    topologyRoleOptions,
    topologyVisibleDevices,
    topologyVisibleLinks,
    topologyDeviceLinks,
    topologyStats,
    topologyLinkStats,
    selectedTopologyDevice,
    selectedTopologyLink,
    topologyNeighborDevices,
    topologyOrphanDevices,
    topologyPriorityDevices,
    formatTopologyInterfaceTelemetry,
    handleExportMap,
    handleTriggerDiscovery,
    handleCancelDiscovery,
    handleRefreshTopologyData,
    handleConfirmTopologyRelation,
    loadTopologyHistory,
  } = useTopology({ devices, language, showToast, isAuthenticated, enabled: isAuthenticated && topologyAllowed && activeTab === 'topology', refreshDevices: fetchDevicesData, });
  // Redirect bare paths and legacy paths to standardized hierarchical paths
  React.useEffect(() => {
    const p = location.pathname;
    const legacyDcimTarget = resolveLegacyDcimRedirect(p, location.search, location.hash);
    if (legacyDcimTarget) {
      navigate(legacyDcimTarget, { replace: true });
      return;
    }
    if (p === '/dcim' || p === '/dcim/') {
      const parsedRoot = parseDcimPath(p, location.search);
      const defaultDcimPath = resolveDefaultDcimPath(dcimPermissions, {
        siteId: parsedRoot.siteId,
        buildingId: parsedRoot.buildingId,
        floorId: parsedRoot.floorId,
        roomId: parsedRoot.roomId,
        scope: parsedRoot.scope,
      });
      if (defaultDcimPath) {
        navigate(`${defaultDcimPath}${location.hash || ''}`, { replace: true });
      }
      return;
    }
    const redirects: Record<string, string> = {
      '/monitor': '/monitor/overview',
      '/access': '/access/workspace',
      '/alerts': '/alerts/desk',
      '/assets': '/assets/dashboard',
      '/config': '/config/backup',
      '/automation': '/automation/quick-ops',
      '/automation/tasks': '/automation/quick-ops',
      '/automation/execute': '/automation/quick-ops',
      '/change-orders': '/change-orders/all',
      '/capacity': '/capacity/analysis',
      '/management': '/management/audit',
      '/overview': '/monitor/overview',
      '/monitoring': '/monitor/telemetry',
      '/topology': '/monitor/topology',
      '/pam-audit': '/access/pam-audit',
      '/alert-history': '/alerts/history',
      '/alert-rules': '/alerts/rules',
      '/maintenance': '/alerts/maintenance',
      '/inventory/devices': '/assets/network-devices',
      '/assets/devices': '/assets/network-devices',
      '/inventory/servers': '/assets/servers',
      '/ip-locator': '/ipam/locate',
      '/assets/toolbox': '/ipam/locate',
      '/path-diagnose': '/assets/diagnose',
      '/nsot': '/assets/nsot',
      '/tags': '/assets/tags',
      '/audit': '/management/audit',
      '/users': '/management/users',
      '/credentials': '/management/credentials',
      '/settings/license': '/management/license',
    };
    if (p === '/ipam') {
      navigate('/ipam/ips', { replace: true });
    } else if (p === '/cmdb') {
      navigate('/cmdb/credentials', { replace: true });
    } else if (p === '/cmdb/devices') {
      navigate(`/cmdb/assets?view=devices${location.hash || ''}`, { replace: true });
    } else if (p === '/cmdb/resources') {
      navigate(`/cmdb/assets?advanced=1${location.hash || ''}`, { replace: true });
    } else if (p === '/cmdb/vlan-business') {
      navigate(`/cmdb/vlans?tab=business${location.hash || ''}`, { replace: true });
    } else if (p === '/cmdb/vrfs') {
      navigate(`/cmdb/interfaces?tab=vrfs${location.hash || ''}`, { replace: true });
    } else if (redirects[p]) {
      navigate(redirects[p], { replace: true });
    }
  }, [location.pathname, location.search, location.hash, navigate, dcimPermissions]);
  // Load playbook scenarios & platforms once when entering change-orders tab
  React.useEffect(() => {
    if (activeTab === 'change-orders' && enterpriseAllowed && automationAllowed) {
      loadScenarios();
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, enterpriseAllowed, automationAllowed]);
  const setActiveTab = (tab: string) => {
    navigate(`/${tab}`);
    if (isMobile) setSidebarCollapsed(true);
  };
  const navTo = (path: string) => { navigate(path); if (isMobile) setSidebarCollapsed(true); };
  const pageTitle = usePageTitle({
    activeTab,
    automationPage,
    configPage,
    inventorySubPage,
    changeOrderPage,
    ipamPage,
    cmdbPage,
    dcimPage,
    dcimSubView: dcimRoute?.subView,
    language,
    t,
  });
  useEffect(() => {
    const onResize = () => { const mobile = window.innerWidth < 768; setIsMobile(mobile); if (mobile) setSidebarCollapsed(true); };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  useEffect(() => {
    if (!isAuthenticated || !entitlementsReady) return;
    if (location.pathname === '/') {
      navigate(firstPermittedRoute, { replace: true });
      return;
    }
    if (isMinimalRecovery && !isLicenseRecoveryPath(location.pathname)) {
      navigate('/management/license', { replace: true });
      return;
    }
    if (!isLicenseRecoveryPath(location.pathname) && !isPlatformAdminPath(location.pathname)) {
      const requiredModule = resolveRouteModule(location.pathname);
      if (requiredModule && !hasModule(requiredModule) && !isReadOnlyModule(requiredModule)) {
        navigate(firstPermittedRoute, { replace: true });
      }
    }
  }, [isAuthenticated, entitlementsReady, location.pathname, firstPermittedRoute, isMinimalRecovery, hasModule, isReadOnlyModule, navigate]);
  useEffect(() => {
    if (isAuthenticated && entitlementsReady && activeTab === 'users' && currentUser.role !== 'Administrator') {
      navigate(firstPermittedRoute, { replace: true });
    }
  }, [activeTab, currentUser.role, isAuthenticated, entitlementsReady, firstPermittedRoute, navigate]);
  useEffect(() => {
    const onLicenseChanged = () => {
      useMonitoringStore.getState().resetMonitoringState();
      useInventoryStore.getState().resetAssetsTotal();
      resetInventoryDeviceCache();
      resetRoutePreloadRegistry();
      setDevices([]);
      setSelectedDevice(null);
      if (!hasModule('monitoring')) {
        setNotifications([]);
      }
    };
    window.addEventListener(LICENSE_CHANGED_EVENT, onLicenseChanged);
    return () => window.removeEventListener(LICENSE_CHANGED_EVENT, onLicenseChanged);
  }, [hasModule, setDevices, setSelectedDevice, setNotifications]);
  const {resetScenarioDraft, openManualScenarioDraft, createScenario, inferScenarioVariableType, formatScenarioVariableLabel,} = useScenarioDraft({ showToast, splitLines, loadScenarios, openQuickPlaybookModal, navigate, });
  const handleCreateScenarioDraftFromTemplate = () => {
    if (!selectedConfigTemplate) {
      showToast(language === 'zh' ? '请先选择模板资产' : 'Select a template asset first', 'error');
      return;
    }
    if (!editorContent.trim()) {
      showToast(language === 'zh' ? '模板内容为空，无法转换为场景草稿。' : 'Template content is empty and cannot be converted into a scenario draft', 'error');
      return;
    }
    const platformFromScope = configScopePlatform !== 'all'
      ? configScopePlatform
      : (configPlatformOptions[0]
        || ({
          Cisco: 'cisco_ios',
          Juniper: 'juniper_junos',
          Huawei: 'huawei_vrp',
          H3C: 'h3c_comware',
          Arista: 'arista_eos',
        } as Record<string, string>)[selectedConfigTemplate.vendor || '']
        || 'cisco_ios');
    const detectedVariables = extractVars(editorContent);
    const variableDrafts = detectedVariables.map((key) => ({
      key,
      label: formatScenarioVariableLabel(key),
      type: inferScenarioVariableType(key),
      required: true,
      placeholder: configVariableMap[key] || key,
    }));
    setNewScenarioForm({
      name: `${selectedConfigTemplate.name} Draft`,
      name_zh: `${selectedConfigTemplate.name} 草稿`,
      description: `Imported from configuration template ${selectedConfigTemplate.name}`,
      description_zh: `从配置模板 ${selectedConfigTemplate.name} 导入`,
      category: 'Config Template',
      icon: '🧩',
      risk: configScopedDevices.length > 10 ? 'high' : configScopedDevices.length > 1 ? 'medium' : 'low',
      platform: platformFromScope,
      pre_check: '',
      execute: editorContent,
      post_check: '',
      rollback: '',
    });
    setNewScenarioVariables(variableDrafts);
    setScenarioDraftOrigin({ kind: 'template', templateName: selectedConfigTemplate.name, variableKeys: detectedVariables, });
    setShowAddScenarioModal(true);
  };
  const resetConfigSubmenuState = useCallback((page: string) => {
    if (page === 'backup') {
      setConfigCenterDevice(null);
      setConfigViewSnapshot(null);
      setConfigViewContent('');
      setConfigSnapshots([]);
      setConfigSnapshotsLoading(false);
      setIsTakingSnapshot(false);
      return;
    }
    if (page === 'diff') {
      handleResetDiffView();
      return;
    }
    if (page === 'search') {
      setConfigSearchQuery('');
      setConfigSearchResults([]);
      setConfigSearchLoading(false);
      return;
    }
    if (page === 'schedule') {
      setShowScheduleModal(false);
      setSchedulingTask(null);
      setScheduleForm({ type: 'once', interval: 'daily', time: '', timezone: 'UTC', });
    }
  }, []);
  const resetInventorySubmenuState = useCallback((page: string) => {
    if (page === 'devices') {
      setInventorySearch('');
      setInventoryPlatformFilter('all');
      setInventoryRoleFilter('all');
      setInventoryStatusFilter('all');
      setInventorySortConfig(null);
      setSelectedDeviceIds([]);
      setInventoryPage(1);
      return;
    }
  }, []);
  type SubmenuTab = 'automation' | 'config' | 'inventory';
  const submenuPageByTab = useMemo<Record<SubmenuTab, string>>(() => ({
    automation: automationPage,
    config: configPage,
    inventory: inventorySubPage,
  }), [automationPage, configPage, inventorySubPage]);
  const submenuResetByTab = useMemo<Record<SubmenuTab, (page: string) => void>>(() => ({
    automation: resetAutomationSubmenuState,
    config: resetConfigSubmenuState,
    inventory: resetInventorySubmenuState,
  }), [resetAutomationSubmenuState, resetConfigSubmenuState, resetInventorySubmenuState]);
  const prevSubmenuPageRef = React.useRef<Record<SubmenuTab, string>>({ automation: automationPage, config: configPage, inventory: inventorySubPage, });
  useEffect(() => {
    if (!(activeTab === 'automation' || activeTab === 'config' || activeTab === 'inventory')) return;
    const tab = activeTab as SubmenuTab;
    const currentPage = submenuPageByTab[tab];
    const prevPage = prevSubmenuPageRef.current[tab];
    if (prevPage === currentPage) return;
    submenuResetByTab[tab](prevPage);
    prevSubmenuPageRef.current[tab] = currentPage;
  }, [activeTab, submenuPageByTab, submenuResetByTab]);
  // When entering config_center tab, refresh snapshots + schedule (handled by useConfigSnapshots)
  const {
    users, setUsers,
    showAddUserModal, setShowAddUserModal,
    showEditUserModal, setShowEditUserModal,
    showNewUserPwd, setShowNewUserPwd,
    showEditUserPwd, setShowEditUserPwd,
    editingUser, setEditingUser,
    editUserForm, setEditUserForm,
    newUserForm, setNewUserForm,
    createEmptyUserForm,
    handleAddUser, handleEditUser,
    handleToggleUserStatus, handleResetUserPassword, handleDeleteUser,
  } = useUserManagement({ currentUser, sessionIdentity, setCurrentUser, language, showToast });
  useAdminUsers({
    isAuthenticated: isAuthenticated && entitlementsReady && !isMinimalRecovery,
    role: currentUser.role,
    token: localStorage.getItem('netops_token'),
    needsUsersList: activeTab === 'users' || activeTab === 'tickets' || showUserMenu,
    setUsers,
  });
  const [trendDays, setTrendDays] = useState<7 | 30>(7);
  const [dashBannerCollapsed, setDashBannerCollapsed] = useState(false);
  const [dashLastRefresh, setDashLastRefresh] = useState<Date>(new Date());
  const [autoRefreshEnabled, setAutoRefreshEnabled] = useState(true);
  const [isLoading, setIsLoading] = useState(true);
  const currentUserRecord = users.find(u => u.username === currentUser.username);
  const currentUserLastLogin = currentUserRecord?.lastLogin || 'Never';
  const currentAvatar = currentUser.avatar_url || currentUserRecord?.avatar_url || '';
  const {
    showProfileModal, setShowProfileModal,
    showProfilePwd, setShowProfilePwd,
    profileForm, setProfileForm,
    profileAvatarPreview, setProfileAvatarPreview,
    notificationChannels, setNotificationChannels,
    notifyTestLoading, setNotifyTestLoading,
    openProfileModal,
    handleProfileAvatarChange,
    handleSaveProfile,
  } = useUserProfile({ currentUser, currentUserRecord, currentAvatar, language, t, showToast, setCurrentUser, setUsers, setShowNotifications, setShowUserMenu, });
  const [profileInitialTab, setProfileInitialTab] = useState(0);
  const handleOpenProfileDefault = useCallback(() => {
    setProfileInitialTab(0);
    openProfileModal();
  }, [openProfileModal]);
  useEffect(() => {
    const onOpenLicense = () => {
      setProfileInitialTab(4);
      openProfileModal();
    };
    window.addEventListener(OPEN_LICENSE_MODAL_EVENT, onOpenLicense);
    return () => window.removeEventListener(OPEN_LICENSE_MODAL_EVENT, onOpenLicense);
  }, [openProfileModal]);
  const {
    loadConfigSnapshots,
    loadSnapshotContent,
    saveScheduleConfig,
    handleSearchConfigSnapshots,
    handleClearConfigSnapshotSearch,
    handleRunBackupAllOnline,
    handleBackupSingleDevice,
    handleCopyConfigContent,
    handleFetchLiveConfig,
    handleOpenConfigSnapshot,
    handleCopyConfigSnapshot,
    handleRunScheduledBackupNow,
  } = useConfigSnapshots({ devices, language, t, showToast, currentUser, currentUserRecord, copyTextWithFallback, isAuthenticated: isAuthenticated && entitlementsReady && (configAllowed || automationAllowed), activeTab, configPage, });
  const automationBridgeState = (location.state as { configAutomationBridge?: {
    source?: string;
    mode?: 'query' | 'config';
    command?: string;
    templateName?: string;
    targetDeviceIds?: string[];
    primaryTargetId?: string;
    variableValues?: Record<string, string>;
  } } | null)?.configAutomationBridge;
  // customCommandVars moved to useAutomation
  useEffect(() => {
    if (activeTab !== 'automation' || automationPage !== 'execute' || !automationBridgeState) return;
    const targetDeviceIds = Array.isArray(automationBridgeState.targetDeviceIds) ? automationBridgeState.targetDeviceIds : [];
    const primaryTargetId = automationBridgeState.primaryTargetId;
    const primaryDevice = devices.find((device) => device.id === primaryTargetId) || devices.find((device) => targetDeviceIds.includes(device.id)) || null;
    setAutomationSearch('');
    setQuickPlaybookScenario(null);
    setQuickPlaybookPreview(null);
    setQuickPlaybookVars({});
    setQuickRiskConfirmed(false);
    setQuickQueryOutput('');
    setQuickQueryLabel('');
    setQuickQueryStructured(null);
    setQuickQueryView('terminal');
    setQuickQueryMaximized(false);
    setQuickQueryCommands([]);
    setCustomCommand(automationBridgeState.command || '');
    // customCommandMode is no longer used as the modal is now strictly query-only
    setScriptVars(automationBridgeState.variableValues || {});
    if (targetDeviceIds.length > 1) {
      setBatchMode(true);
      setBatchDeviceIds(targetDeviceIds);
      setSelectedDevice(primaryDevice);
    } else {
      setBatchMode(false);
      setBatchDeviceIds([]);
      setSelectedDevice(primaryDevice);
    }
    setShowCustomCommandModal(true);
    navigate('/automation/execute', { replace: true, state: null });
  }, [activeTab, automationPage, automationBridgeState, devices, navigate]);
  // handleAddUser and handleEditUser moved to useUserManagement hook
  /**
   * Fetch the rarely-changing shared lookup tables. These power dropdowns
   * and page-level metadata; they don't need to be polled aggressively.
   * Was previously fired every 15 s along with the other shared data,
   * which amplified backend load proportional to the user count, script
   * count and topology link count.
   */
  const fetchSharedLookups = useAppSharedLookups({ sessionIdentity, setScripts, setConfigTemplates, setSelectedTemplateId, setGlobalVars, });
  /**
   * Fetch only the data that genuinely changes often (recent jobs, upcoming
   * tasks). Used by the short-cadence interval and the Dashboard refresh
   * button; shared lookups refresh only on routes that consume them.
   */
  const fetchHotData = useCallback(async () => {
    try {
      loadJobs();
      loadUpcomingTasks();
      setDashLastRefresh(new Date());
    } catch (error) {
      console.error('Failed to fetch hot data:', error);
    }
  }, [loadUpcomingTasks, loadJobs]);
  /**
   * Refresh the Dashboard's short-lived data without reloading unrelated
   * automation/configuration lookup tables.
   */
  const fetchSharedData = useCallback(async () => { await fetchHotData(); }, [fetchHotData]);
  const handleOpenTemplateDeploy = () => {
    setConfigWorkspaceView('checks');
    if (configValidationIssues.length > 0) {
      showToast(configValidationIssues[0], 'error');
      return;
    }
    const targetDevices = configScopedDevices.map((device) => ({ id: device.id, hostname: device.hostname, ip_address: device.ip_address, platform: device.platform, }));
    const scenarioId = selectedTemplateId ? `cfgtpl:${selectedTemplateId}` : '';
    const platform = configScopePlatform !== 'all' ? configScopePlatform : '';
    navigate('/change-orders/new', { state: { scenarioId, platform, variables: configVariableMap, targetDevices, }, });
  };
  useAppSharedDataRefreshLifecycle({
    isAuthenticated: isAuthenticated && entitlementsReady && !isMinimalRecovery,
    pathname: location.pathname,
    activeTab,
    automationPage,
    configPage,
    changeOrderPage,
    inventorySubPage,
    autoRefreshEnabled,
    canFetchDevices: cmdbAllowed || monitoringAllowed || automationAllowed || configAllowed || enterpriseAllowed || terminalAllowed || topologyAllowed,
    canFetchHotData: monitoringAllowed,
    canFetchAutomationLookups: automationAllowed,
    canFetchConfigLookups: configAllowed || enterpriseAllowed,
    fetchSharedLookups,
    fetchHotData,
    fetchDevicesData,
    setIsLoading,
  });
  // 合规趋势：基于过去N天任务执行成功率
  const complianceTrend = useMemo(() => {
    const daysEn = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
    const daysZh = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
    const monthsEn = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    return Array.from({ length: trendDays }, (_, i) => {
      const d = new Date();
      d.setDate(d.getDate() - (trendDays - 1 - i));
      const dateStr = d.toISOString().slice(0, 10);
      const dayJobs = jobs.filter(j => j.created_at && j.created_at.startsWith(dateStr));
      let rate: number;
      if (dayJobs.length === 0) {
        const total = devices.length;
        rate = total > 0 ? Math.round((devices.filter(dv => dv.compliance === 'compliant').length / total) * 100) : 100;
      } else {
        const success = dayJobs.filter(j => j.status === 'success').length;
        rate = Math.round((success / dayJobs.length) * 100);
      }
      const label = trendDays <= 7
        ? (language === 'zh' ? daysZh[d.getDay()] : daysEn[d.getDay()])
        : (language === 'zh' ? `${d.getMonth() + 1}月${d.getDate()}日` : `${monthsEn[d.getMonth()]} ${d.getDate()}`);
      return { name: label, rate };
    });
  }, [jobs, devices, trendDays, language]);
  // 平台分布：基于真实设备数据
  const platformData = useMemo(() => {
    const PLATFORM_COLORS: Record<string, string> = {
      cisco_ios: '#0ea5e9',
      cisco_nxos: '#0369a1',
      cisco_iosxr: '#7c3aed',
      huawei_vrp: '#f59e0b',
      huawei_yunshan: '#f59e0b',
      h3c_comware: '#f97316',
      h3c_comware_v3: '#f97316',
      arista_eos: '#6366f1',
      juniper_junos: '#10b981',
    };
    const total = devices.length;
    if (total === 0) return [];
    const counts: Record<string, number> = {};
    devices.forEach(d => { counts[d.platform] = (counts[d.platform] || 0) + 1; });
    return Object.entries(counts).map(([platform, count]) => ({
      name: PLATFORM_LABELS[platform] || platform,
      value: Math.round((count / total) * 100),
      color: PLATFORM_COLORS[platform] || '#94a3b8',
      platform,
    }));
  }, [devices]);
  // showDiff and currentDiff moved to useAutomation
  const [showImportModal, setShowImportModal] = useState(false);
  // Pagination State
  const [automationListPage, setAutomationListPage] = useState(1);
  // Monitoring Center hook
  const {
    monitorSearch, setMonitorSearch,
    monitorSearchResults, monitorSearching,
    monitorSelectedDevice, setMonitorSelectedDevice,
    monitorOverview,
    monitorRealtime, setMonitorRealtime,
    monitorTrend,
    monitorTrendInterface, setMonitorTrendInterface,
    monitorTrendResolution, setMonitorTrendResolution,
    monitorTrendStartInput, setMonitorTrendStartInput,
    monitorTrendEndInput, setMonitorTrendEndInput,
    monitorTrendRange, setMonitorTrendRange,
    monitorTrendZoom, setMonitorTrendZoom,
    monitorTrendDragStart, setMonitorTrendDragStart,
    monitorTrendDragEnd, setMonitorTrendDragEnd,
    monitorTrendMetrics, setMonitorTrendMetrics,
    monitorTrendUiMode, setMonitorTrendUiMode,
    monitorAlerts, monitorAlertTotal,
    monitorAlertsPage, setMonitorAlertsPage,
    monitorAlertsPageSize,
    monitorAlertsSeverity, setMonitorAlertsSeverity,
    monitorAlertsPhase, setMonitorAlertsPhase,
    monitorLoading, monitorPageVisible,
    monitorDashboardSiteFilter, setMonitorDashboardSiteFilter,
    monitorDashboardAlertFilter, setMonitorDashboardAlertFilter,
    hostResources,
    outboundHealth, outboundLoading, outboundTargetHistory, outboundTargetHistoryLoading, outboundHistoryHours, setOutboundHistoryHours,
    fetchOutboundHealth, fetchOutboundTargetHistory, triggerOutboundProbe, saveOutboundTarget, deleteOutboundTarget,
    fetchMonitoringOverview, fetchMonitoringAlerts,
    fetchMonitoringRealtime, fetchHostResources,
  } = useMonitoring({ isAuthenticated: isAuthenticated && monitoringAllowed, activeTab, language });
  const {
    historyRows, historyTotal, historyPage, setHistoryPage, historyPageSize, setHistoryPageSize,
    historyStatusFilter, setHistoryStatusFilter, historyTimeFilter, setHistoryTimeFilter, historyLoading,
    auditRows, auditTotal, auditPage, setAuditPage, auditPageSize, setAuditPageSize,
    auditCategoryFilter, setAuditCategoryFilter, auditSeverityFilter, setAuditSeverityFilter,
    auditStatusFilter, setAuditStatusFilter, auditTimeFilter, setAuditTimeFilter, auditLoading,
    selectedAuditEvent, setSelectedAuditEvent,
    complianceOverview, complianceFindings, complianceFindingTotal,
    compliancePage, setCompliancePage, compliancePageSize, setCompliancePageSize,
    complianceSeverityFilter, setComplianceSeverityFilter, complianceStatusFilter, setComplianceStatusFilter,
    complianceCategoryFilter, setComplianceCategoryFilter, complianceLoading, complianceRunLoading,
    selectedFinding, setSelectedFinding,
    runComplianceAudit, updateComplianceFinding, openAuditEventDetail, openComplianceFindingDetail,
  } = useHistoryAuditCompliance({
    isAuthenticated: isAuthenticated && entitlementsReady && !isMinimalRecovery && (activeTab !== 'compliance' || automationAllowed) && (activeTab !== 'history' || automationAllowed || monitoringAllowed),
    activeTab,
    language,
    currentUser,
    showToast,
  });
  // Inventory Filters & Sorting
  // State pulled from inventory store
  const {
    inventoryTotal, inventoryPage, inventoryPageSize, setInventoryPage,
    setInventorySearch, setInventoryPlatformFilter, setInventoryRoleFilter, setInventoryStatusFilter,
    setInventorySortConfig, selectedDeviceIds, setSelectedDeviceIds, setInventoryRefreshTick
  } = useInventoryStore();
  const { confirmDeleteDevice } = useInventoryDeleteActions(showToast);
  // 全局快捷键处理 (ESC / Ctrl+K)
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
        e.preventDefault();
        setCmdPaletteOpen((v) => !v);
        setCmdPaletteQuery('');
        return;
      }
      if (e.key === 'Escape') {
        // Order of precedence for closing global modals
        if (cmdPaletteOpen) {
          setCmdPaletteOpen(false);
          return;
        }
        if (showCustomCommandModal) {
          setShowCustomCommandModal(false);
          return;
        }
        if (showCmdPreviewModal) {
          setShowCmdPreviewModal(false);
          return;
        }
        if (showAddScenarioModal) {
          setShowAddScenarioModal(false);
          return;
        }
        if (saveQuickQueryModalOpen) {
          setSaveQuickQueryModalOpen(false);
          return;
        }
        if (showProfileModal) {
          setShowProfileModal(false);
          return;
        }
        if (showNotifications) {
          setShowNotifications(false);
          return;
        }
        if (showUserMenu) {
          setShowUserMenu(false);
          return;
        }
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [
    cmdPaletteOpen, showCustomCommandModal, showCmdPreviewModal, showAddScenarioModal,
    saveQuickQueryModalOpen, showProfileModal, showNotifications, showUserMenu,
    setShowCustomCommandModal, setShowCmdPreviewModal, setSaveQuickQueryModalOpen,
    setShowAddScenarioModal, setShowProfileModal, setShowNotifications, setShowUserMenu
  ]);
  useEffect(() => {
    const totalInventoryPages = Math.max(1, Math.ceil(inventoryTotal / inventoryPageSize));
    if (inventoryPage > totalInventoryPages) {
      setInventoryPage(totalInventoryPages);
    }
  }, [inventoryTotal, inventoryPage, inventoryPageSize]);
  // Monitoring functions/effects moved to useMonitoring hook
  const { hostResourceTone, hostResourceSummary, alertNavTone, } = useResourceSignals({ hostResources, unreadNotificationCount, language, });
  const formatTopologyPort = (value?: string) => formatTopologyPortValue(value, language);
  const formatTopologyEvidenceLabel = (value: string) => formatTopologyEvidenceLabelValue(value, language);
  const formatTopologyOperationalState = (state?: TopologyOperationalState) => formatTopologyOperationalStateValue(state, language);
  const formatTopologyLastSeen = (value?: string) => formatTopologyLastSeenValue(value, language);
  // History, Audit, Compliance effects/handlers moved to useHistoryAuditCompliance hook
  const { showDeleteModal, setShowDeleteModal, deviceToDelete, setDeviceToDelete, isDeletingSelected, setIsDeletingSelected, } = useInventoryStore();
  const {
    isTestingConnection,
    connectionTestDevice,
    connectionTestMode,
    connectionTestingDeviceId,
    deviceConnectionChecks,
    snmpSyncingId,
    showTestResult, setShowTestResult,
    testResult,
    handleTestConnection,
    handleSnmpSyncNow,
  } = useDeviceConnectionAndSnmp({ language, showToast, selectedDevice, fetchDevicesData, });
  const { showDetailsModal, setShowDetailsModal, viewingDevice, setViewingDevice, handleShowDetails, } = useDeviceDetail({ language, showToast, normalizeDeviceRecord });
  const [showConfigModal, setShowConfigModal] = useState(false);
  const [viewingConfig, setViewingConfig] = useState<ConfigVersion | null>(null);
  const [showScheduleModal, setShowScheduleModal] = useState(false);
  const [schedulingTask, setSchedulingTask] = useState<string | null>(null);
  const [scheduleForm, setScheduleForm] = useState({ type: 'once' as 'once' | 'recurring', interval: 'daily' as 'daily' | 'weekly' | 'monthly', time: '', timezone: 'UTC' });
  const [showRemediationModal, setShowRemediationModal] = useState(false);
  const [remediatingDevice, setRemediatingDevice] = useState<Device | null>(null);
  const {
    showEditModal, setShowEditModal,
    editingDevice, setEditingDevice,
    editForm, setEditForm,
    showEditDevicePwd, setShowEditDevicePwd,
    showLifecycleConfirm, setShowLifecycleConfirm,
    lifecycleConfirmChecked, setLifecycleConfirmChecked,
    handleSaveEdit,
  } = useDeviceFormActions({ setDevices, showToast });
  const handleRemediate = (device: Device) => { setRemediatingDevice(device); setShowRemediationModal(true); };
  const confirmRemediation = () => {
    if (!remediatingDevice) return;
    // Create a remediation job
    const newJob: Job = {
      id: String(Date.now()),
      device_id: remediatingDevice.id,
      task_name: 'Auto-Remediation: Golden Config',
      status: 'running',
      created_at: new Date().toISOString(),
    };
    setJobs([newJob, ...jobs]);
    setShowRemediationModal(false);
    setActiveTab('automation');
    setSelectedDevice(remediatingDevice);
    // Simulate task completion and compliance update
    setTimeout(() => {
      setJobs(prev => prev.map(j => j.id === newJob.id ? { ...j, status: 'success' } : j));
      setDevices(prev => prev.map(d => d.id === remediatingDevice.id ? { ...d, compliance: 'compliant' } : d));
      // Add new config version
      const newVersion: ConfigVersion = {
        id: `v${Date.now()}`,
        timestamp: new Date().toISOString().replace('T', ' ').substring(0, 16),
        content: remediatingDevice.current_config + '\n! Remediated to Golden Config',
        author: 'system',
        description: 'Auto-Remediation'
      };
      setDevices(prev => prev.map(d => {
        if (d.id === remediatingDevice.id) {
          return { ...d, current_config: newVersion.content, config_history: [newVersion, ...d.config_history] };
        }
        return d;
      }));
    }, 3000);
  };
  const handleScheduleTask = () => {
    if (!selectedDevice || !schedulingTask) return;
    const newTask: ScheduledTask = {
      id: Date.now(),
      device_id: selectedDevice.id,
      task_name: schedulingTask,
      schedule_type: scheduleForm.type,
      interval: scheduleForm.type === 'recurring' ? scheduleForm.interval : undefined,
      scheduled_time: scheduleForm.time,
      timezone: scheduleForm.timezone,
      status: 'active'
    };
    setScheduledTasks([...scheduledTasks, newTask]);
    setShowScheduleModal(false);
    setSchedulingTask(null);
    alert(`Task "${schedulingTask}" scheduled successfully.`);
  };
  const handleExportConfig = (device: Device) => {
    if (!device.current_config) return;
    const blob = new Blob([device.current_config], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const ts = new Date().toISOString().replace(/[-:]/g, '').replace('T', '_').slice(0, 15);
    a.download = `${device.hostname}_config_${ts}.txt`;
    a.click();
    URL.revokeObjectURL(url);
  };
  const handleImportConfig = (e: React.ChangeEvent<HTMLInputElement>, device: Device) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (event) => {
      const content = event.target?.result as string;
      const newVersion: ConfigVersion = {
        id: `v${Date.now()}`,
        timestamp: new Date().toISOString().replace('T', ' ').substring(0, 16),
        content: device.current_config || '',
        author: 'admin',
        description: 'Backup before import'
      };
      const updatedDevices = devices.map(d => {
        if (d.id === device.id) {
          return { ...d, current_config: content, config_history: [newVersion, ...d.config_history] };
        }
        return d;
      });
      setDevices(updatedDevices);
      if (selectedDevice?.id === device.id) {
        setSelectedDevice(updatedDevices.find(d => d.id === device.id) || null);
      }
      alert('Configuration imported successfully.');
    };
    reader.readAsText(file);
  };
  const { handleRollbackConfig } = useConfigRollbackAction({ selectedDevice, setSelectedDevice, setDevices, setViewingConfig, setShowConfigModal, showToast, });
  // Deleted hook for delete actions
  // handleSaveEdit moved to useDeviceFormActions
  // Connection and SNMP sync actions moved to useDeviceConnectionAndSnmp
  const { handleImport, handleExport } = useInventoryImportExport({ devices, setDevices, showToast, t });
  // ── Config Diff (hook) ──
  const configDiff = useConfigDiff({ language, configSnapshots, loadSnapshotContent, showToast, });
  const {
    configDiffLeft, configDiffRight, diffPreSelectedDeviceId,
    diffOnlyChanges, setDiffOnlyChanges, diffShowFullBoth, setDiffShowFullBoth,
    diffMode, setDiffMode,
    diffFocusChangeIdx, diffBlockQuery, setDiffBlockQuery,
    diffLineRefs, activeDiffLines, activeChangeLineIndexes,
    renderedDiffLines, fullSideBySideRows, diffChangeBlocks, filteredDiffChangeBlocks,
    handleResetDiffView, handleNavigateToConfigDiff, handleSelectSnapshotPair,
    focusDiffChangeAt, jumpToDiff,
  } = configDiff;
  const handleSelectExecution = useCallback(async (execution: any) => {
    setActiveExecutionId(execution.id);
    setSelectedExecutionDetail(null);
    setSelectedExecDevices([]);
    setSelectedExecDevicesTotal(0);
    setSelectedExecDevicesPage(1);
    setSelectedExecDevicesStatusFilter('all');
    setSelectedDeviceDetail(null);
    if (executionStatus === 'running') return;
    if (execution._type === 'job') {
      setSelectedExecutionDetail(execution);
      return;
    }
    setSelectedExecutionLoading(true);
    try {
      const response = await fetch(`/api/playbooks/${execution.id}/summary`, { headers: authHeaders() });
      if (response.ok) {
        setSelectedExecutionDetail(await response.json());
      }
      await loadExecDevices(execution.id, 1, 'all', '');
    } finally {
      setSelectedExecutionLoading(false);
    }
  }, [
    executionStatus,
    loadExecDevices,
    setActiveExecutionId,
    setSelectedDeviceDetail,
    setSelectedExecDevices,
    setSelectedExecDevicesPage,
    setSelectedExecDevicesStatusFilter,
    setSelectedExecDevicesTotal,
    setSelectedExecutionDetail,
    setSelectedExecutionLoading,
  ]);
  const handleDeleteExecution = useCallback(async (execution: any) => {
    const confirmed = confirm(
      language === 'zh'
        ? `确定删除「${execution.scenario_name}」的执行记录？`
        : `Delete execution "${execution.scenario_name}"?`
    );
    if (!confirmed) return;
    try {
      const response = await fetch(`/api/playbooks/${execution.id}`, { method: 'DELETE', headers: authHeaders() });
      if (!response.ok) {
        showToast(language === 'zh' ? '删除失败' : 'Delete failed', 'error');
        return;
      }
      showToast(language === 'zh' ? '已删除' : 'Deleted', 'success');
      if (activeExecutionId === execution.id) {
        setActiveExecutionId(null);
        setSelectedExecutionDetail(null);
      }
      await loadPlaybookHistory();
    } catch {
      showToast(language === 'zh' ? '删除失败' : 'Delete failed', 'error');
    }
  }, [activeExecutionId, language, loadPlaybookHistory, setActiveExecutionId, setSelectedExecutionDetail, showToast]);
  const handleExecDevicesStatusFilterChange = useCallback(async (value: string) => {
    setSelectedExecDevicesStatusFilter(value);
    setSelectedExecDevicesPage(1);
    if (!activeExecutionId) return;
    await loadExecDevices(activeExecutionId, 1, value, '');
  }, [activeExecutionId, loadExecDevices, setSelectedExecDevicesPage, setSelectedExecDevicesStatusFilter]);
  const handleExecDevicesPageChange = useCallback(async (page: number) => {
    setSelectedExecDevicesPage(page);
    if (!activeExecutionId) return;
    await loadExecDevices(activeExecutionId, page, selectedExecDevicesStatusFilter, '');
  }, [activeExecutionId, loadExecDevices, selectedExecDevicesStatusFilter, setSelectedExecDevicesPage]);
  const handleSelectExecDevice = useCallback(async (deviceId: string) => {
    if (!activeExecutionId) return;
    setSelectedDeviceDetailLoading(true);
    setSelectedDeviceDetail(null);
    try {
      const response = await fetch(`/api/playbooks/${activeExecutionId}/devices/${deviceId}`, { headers: authHeaders() });
      if (response.ok) {
        setSelectedDeviceDetail(await response.json());
      }
    } finally {
      setSelectedDeviceDetailLoading(false);
    }
  }, [activeExecutionId, setSelectedDeviceDetail, setSelectedDeviceDetailLoading]);
  // Memoized AppLayout callbacks to prevent needless shell re-renders
  const handleToggleSidebar = useCallback(() => setSidebarCollapsed((value) => !value), [setSidebarCollapsed]);
  const handleToggleNotifications = useCallback(() => { setShowUserMenu(false); setShowNotifications((value) => !value); }, [setShowNotifications, setShowUserMenu]);
  const handleToggleUserMenu = useCallback(() => { setShowNotifications(false); setShowUserMenu((value) => !value); }, [setShowNotifications, setShowUserMenu]);
  const handleOpenDashboard = useCallback(() => { setActiveTab('dashboard'); setShowUserMenu(false); }, [setActiveTab, setShowUserMenu]);
  const handleOpenMonitoring = useCallback(() => { setActiveTab('monitoring'); setShowUserMenu(false); }, [setActiveTab, setShowUserMenu]);
  const handleOpenHealth = useCallback(() => { setActiveTab('health'); setShowUserMenu(false); }, [setActiveTab, setShowUserMenu]);
  const handleOpenHistory = useCallback(() => { setActiveTab('audit'); setShowUserMenu(false); }, [setActiveTab, setShowUserMenu]);
  const handleMarkNotificationRead = useCallback((id: string) => {
    setNotificationReadMap((prev) => ({ ...prev, [id]: true }));
    setNotifications((prev) => prev.map((item) => item.id === id ? { ...item, read: true } : item));
    markNotificationsAsRead([id]);
  }, [markNotificationsAsRead, setNotificationReadMap, setNotifications]);
  const handleNotificationClick = useCallback((item: NotificationItem) => {
    setShowNotifications(false);
    if (item.id.startsWith('alert-')) {
      navigate('/alerts');
    } else if (item.id.startsWith('job-') || item.id.startsWith('playbook-')) {
      navigate('/automation/execute');
    }
  }, [navigate, setShowNotifications]);
  const handleLayoutNavigate = useCallback((path: string) => navigate(path), [navigate]);
  const handleCloseToast = useCallback(() => setToast(null), [setToast]);
  // Memoized Context values — prevents unrelated domain consumers from re-rendering
  const coreAppValue = useMemo(() => ({
    activeTab, inventorySubPage, configPage, automationPage, changeOrderPage, ipamPage, cmdbPage, dcimPage, dcimRoute, language, t, navigate, navTo, showToast, setActiveTab, isAuthenticated,
    currentUser, users,
    devices, fetchDevicesData, devicesLastUpdatedAt,
    outboundHealth, outboundLoading, outboundTargetHistory, outboundTargetHistoryLoading, outboundHistoryHours, setOutboundHistoryHours,
    fetchOutboundHealth, fetchOutboundTargetHistory, triggerOutboundProbe, saveOutboundTarget, deleteOutboundTarget,
  }), [
    activeTab, inventorySubPage, configPage, automationPage, changeOrderPage, ipamPage, cmdbPage, dcimPage, dcimRoute, language, t, navigate, navTo, showToast, setActiveTab, isAuthenticated,
    currentUser, users,
    devices, fetchDevicesData, devicesLastUpdatedAt,
    outboundHealth, outboundLoading, outboundTargetHistory, outboundTargetHistoryLoading, outboundHistoryHours, setOutboundHistoryHours,
    fetchOutboundHealth, fetchOutboundTargetHistory, triggerOutboundProbe, saveOutboundTarget, deleteOutboundTarget,
  ]);
  const dashboardValue = useMemo(() => ({
    jobs, notifications, hostResources, trendDays, setTrendDays, complianceTrend, platformData,
    dashBannerCollapsed, setDashBannerCollapsed, dashLastRefresh, autoRefreshEnabled, setAutoRefreshEnabled, fetchSharedData, fetchDevicesData,
    scheduledTasks, unreadNotificationCount,
  }), [
    jobs, notifications, hostResources, trendDays, setTrendDays, complianceTrend, platformData,
    dashBannerCollapsed, setDashBannerCollapsed, dashLastRefresh, autoRefreshEnabled, setAutoRefreshEnabled, fetchSharedData, fetchDevicesData,
    scheduledTasks, unreadNotificationCount,
  ]);
  const inventoryValue = useMemo(() => ({
    handleImport, handleExport, handleShowDetails, handleTestConnection, deviceConnectionChecks, connectionTestingDeviceId,
    setShowEditModal, setEditingDevice, setEditForm, setSelectedDevice, selectedDevice,
  }), [
    handleImport, handleExport, handleShowDetails, handleTestConnection, deviceConnectionChecks, connectionTestingDeviceId,
    setShowEditModal, setEditingDevice, setEditForm, setSelectedDevice, selectedDevice,
  ]);
  const automationValue = useMemo(() => ({
    scenarios, platforms, selectedScenario, scenarioSearch, playbookVars, playbookPreview, playbookPlatform, playbookDeviceIds,
    playbookConcurrency, playbookDryRun, executionStatus,
    quickPlaybookScenario, quickPlaybookVars, quickPlaybookPlatform, quickPlaybookDryRun, quickPlaybookConcurrency, quickPlaybookPreview, quickRiskConfirmed,
    filteredScenarios, quickMissingRequiredFields, quickHasMixedPlatforms, quickPlatformMismatch, isQuickPlaybookRunning,
    quickExecutionResult, wsCompleteMsg, deviceStatusMap,
    quickQueryRunning, quickQueryOutput, quickQueryLabel, quickQueryStructured, quickQueryView, quickQueryMaximized, quickQueryCommands,
    changeTicket, setChangeTicket, quickQueryTable, savedQueries,
    handleAutomationSearch, handleScenarioSearch, handleToggleBatchMode, handleToggleBatchDevice, handleSelectAutomationDevice,
    batchMode, batchDeviceIds, automationSearch, hasQuickTargets, openQuickPlaybookModal, handleClearQuickScenario,
    runQuickPlaybook, runQuickQuery, handleResetQuickQuery, setQuickQueryView, setQuickQueryMaximized, exportQuickQueryTable,
    copyTextWithFallback, handleResetQuickExecutionState, handlePlaybookPlatformChange, handlePlaybookVariableChange,
    handleSelectPlaybookScenario, openManualScenarioDraft, executePlaybook,
    setShowCustomCommandModal, setQuickPlaybookVars, setQuickPlaybookConcurrency, setQuickRiskConfirmed, setShowCmdPreviewModal,
    handleTogglePlaybookDevice, setPlaybookConcurrency, previewPlaybook,
    playbookExecutions, playbookHistoryTotal, playbookHistoryPage, playbookHistoryStatusFilter, playbookHistoryScenarioSearch,
    activeExecutionId, wsMessages,
    selectedExecutionLoading, selectedExecutionDetail, selectedDeviceDetail, selectedDeviceDetailLoading,
    selectedExecDevices, selectedExecDevicesTotal, selectedExecDevicesPage, selectedExecDevicesStatusFilter, selectedExecDevicesLoading,
    handleRefreshHistory, setPlaybookHistoryScenarioSearch, setPlaybookHistoryPage, setPlaybookHistoryStatusFilter,
    handleSelectExecution, handleDeleteExecution, handleExecDevicesStatusFilterChange, handleExecDevicesPageChange, handleSelectExecDevice,
    findMatchingPlatform, handleRerun, selectedJob, setSelectedJob,
    selectedDevice, handleClearSelection,
    rememberedBatchDevices, rememberBatchDevice,
  }), [
    scenarios, platforms, selectedScenario, scenarioSearch, playbookVars, playbookPreview, playbookPlatform, playbookDeviceIds,
    playbookConcurrency, playbookDryRun, executionStatus,
    quickPlaybookScenario, quickPlaybookVars, quickPlaybookPlatform, quickPlaybookDryRun, quickPlaybookConcurrency, quickPlaybookPreview, quickRiskConfirmed,
    filteredScenarios, quickMissingRequiredFields, quickHasMixedPlatforms, quickPlatformMismatch, isQuickPlaybookRunning,
    quickExecutionResult, wsCompleteMsg, deviceStatusMap,
    quickQueryRunning, quickQueryOutput, quickQueryLabel, quickQueryStructured, quickQueryView, quickQueryMaximized, quickQueryCommands,
    changeTicket, setChangeTicket, quickQueryTable, savedQueries,
    handleAutomationSearch, handleScenarioSearch, handleToggleBatchMode, handleToggleBatchDevice, handleSelectAutomationDevice,
    batchMode, batchDeviceIds, automationSearch, hasQuickTargets, openQuickPlaybookModal, handleClearQuickScenario,
    runQuickPlaybook, runQuickQuery, handleResetQuickQuery, setQuickQueryView, setQuickQueryMaximized, exportQuickQueryTable,
    handleResetQuickExecutionState, handlePlaybookPlatformChange, handlePlaybookVariableChange,
    handleSelectPlaybookScenario, openManualScenarioDraft, executePlaybook,
    setShowCustomCommandModal, setQuickPlaybookVars, setQuickPlaybookConcurrency, setQuickRiskConfirmed, setShowCmdPreviewModal,
    handleTogglePlaybookDevice, setPlaybookConcurrency, previewPlaybook,
    playbookExecutions, playbookHistoryTotal, playbookHistoryPage, playbookHistoryStatusFilter, playbookHistoryScenarioSearch,
    activeExecutionId, wsMessages,
    selectedExecutionLoading, selectedExecutionDetail, selectedDeviceDetail, selectedDeviceDetailLoading,
    selectedExecDevices, selectedExecDevicesTotal, selectedExecDevicesPage, selectedExecDevicesStatusFilter, selectedExecDevicesLoading,
    handleRefreshHistory, setPlaybookHistoryScenarioSearch, setPlaybookHistoryPage, setPlaybookHistoryStatusFilter,
    handleSelectExecution, handleDeleteExecution, handleExecDevicesStatusFilterChange, handleExecDevicesPageChange, handleSelectExecDevice,
    findMatchingPlatform, handleRerun, selectedJob, setSelectedJob,
    selectedDevice, handleClearSelection,
    rememberedBatchDevices, rememberBatchDevice,
  ]);
  const configValue = useMemo(() => ({
    isTakingSnapshot, activeBackupRunId,
    scheduleEnabled, setScheduleEnabled, scheduleCron, setScheduleCron, scheduleLoading,
    retentionDays, setRetentionDays, retentionMaxPerDevice, setRetentionMaxPerDevice,
    saveScheduleConfig, configSnapshots,
    handleRunBackupAllOnline, handleBackupSingleDevice,
    handleNavigateToConfigDiff, diffPreSelectedDeviceId, activeDiffLines, activeChangeLineIndexes, diffFocusChangeIdx,
    diffOnlyChanges, diffShowFullBoth, diffMode, renderedDiffLines, fullSideBySideRows, diffChangeBlocks, filteredDiffChangeBlocks,
    diffBlockQuery, diffLineRefs, focusDiffChangeAt, configDiffLeft, configDiffRight,
    handleResetDiffView, handleSelectSnapshotPair, jumpToDiff,
    setDiffOnlyChanges, setDiffShowFullBoth, setDiffMode, setDiffBlockQuery,
    configTemplates, configVariableKeys, configMissingVariables, configScopedDevices, configScopedOnlineCount, configReadinessScore,
    configValidationIssues, configValidationWarnings, configWorkspaceView,
    selectedTemplateId, selectedConfigTemplate, globalVars, editorContent, configRenderedPreview,
    configScopePlatform, configScopeRole, configScopeSite, configPlatformOptions, configRoleOptions, configSiteOptions,
    extractVars, getPlatformLabel,
    handleImportVars, handleNewTemplate, handleAddVar, handleDeleteVar, handleDiscardChanges, handleValidateTemplateWorkspace,
    handleSaveTemplate, handleCreateScenarioDraftFromTemplate, handleOpenTemplateDeploy,
    setConfigWorkspaceView, setSelectedTemplateId, setEditorContent, setConfigTemplates,
    setConfigScopePlatform, setConfigScopeRole, setConfigScopeSite,
  }), [
    isTakingSnapshot, activeBackupRunId,
    scheduleEnabled, setScheduleEnabled, scheduleCron, setScheduleCron, scheduleLoading,
    retentionDays, setRetentionDays, retentionMaxPerDevice, setRetentionMaxPerDevice,
    saveScheduleConfig, configSnapshots,
    handleRunBackupAllOnline, handleBackupSingleDevice,
    handleNavigateToConfigDiff, diffPreSelectedDeviceId, activeDiffLines, activeChangeLineIndexes, diffFocusChangeIdx,
    diffOnlyChanges, diffShowFullBoth, diffMode, renderedDiffLines, fullSideBySideRows, diffChangeBlocks, filteredDiffChangeBlocks,
    diffBlockQuery, diffLineRefs, focusDiffChangeAt, configDiffLeft, configDiffRight,
    handleResetDiffView, handleSelectSnapshotPair, jumpToDiff,
    setDiffOnlyChanges, setDiffShowFullBoth, setDiffMode, setDiffBlockQuery,
    configTemplates, configVariableKeys, configMissingVariables, configScopedDevices, configScopedOnlineCount, configReadinessScore,
    configValidationIssues, configValidationWarnings, configWorkspaceView,
    selectedTemplateId, selectedConfigTemplate, globalVars, editorContent, configRenderedPreview,
    configScopePlatform, configScopeRole, configScopeSite, configPlatformOptions, configRoleOptions, configSiteOptions,
    extractVars,
    handleImportVars, handleNewTemplate, handleAddVar, handleDeleteVar, handleDiscardChanges, handleValidateTemplateWorkspace,
    handleSaveTemplate, handleCreateScenarioDraftFromTemplate, handleOpenTemplateDeploy,
    setConfigWorkspaceView, setSelectedTemplateId, setEditorContent, setConfigTemplates,
    setConfigScopePlatform, setConfigScopeRole, setConfigScopeSite,
  ]);
  const managementValue = useMemo(() => ({
    showAddUserModal, setShowAddUserModal, showEditUserModal, setShowEditUserModal, editingUser, setEditingUser,
    newUserForm, setNewUserForm, editUserForm, setEditUserForm,
    showNewUserPwd, setShowNewUserPwd, showEditUserPwd, setShowEditUserPwd,
    handleAddUser, handleEditUser,
    handleToggleUserStatus, handleResetUserPassword, handleDeleteUser,
    auditRows, auditTotal, auditPage, setAuditPage, auditPageSize, setAuditPageSize, auditLoading,
    auditCategoryFilter, setAuditCategoryFilter, auditSeverityFilter, setAuditSeverityFilter,
    auditStatusFilter, setAuditStatusFilter, auditTimeFilter, setAuditTimeFilter,
    openAuditEventDetail,
    complianceOverview, complianceFindings, complianceFindingTotal,
    complianceSeverityFilter, setComplianceSeverityFilter, complianceStatusFilter, setComplianceStatusFilter,
    complianceCategoryFilter, setComplianceCategoryFilter,
    compliancePage, setCompliancePage, compliancePageSize, setCompliancePageSize, complianceLoading, complianceRunLoading,
    runComplianceAudit, openComplianceFindingDetail, updateComplianceFinding,
  }), [
    showAddUserModal, setShowAddUserModal, showEditUserModal, setShowEditUserModal, editingUser, setEditingUser,
    newUserForm, setNewUserForm, editUserForm, setEditUserForm,
    showNewUserPwd, setShowNewUserPwd, showEditUserPwd, setShowEditUserPwd,
    handleAddUser, handleEditUser,
    handleToggleUserStatus, handleResetUserPassword, handleDeleteUser,
    auditRows, auditTotal, auditPage, setAuditPage, auditPageSize, setAuditPageSize, auditLoading,
    auditCategoryFilter, setAuditCategoryFilter, auditSeverityFilter, setAuditSeverityFilter,
    auditStatusFilter, setAuditStatusFilter, auditTimeFilter, setAuditTimeFilter,
    openAuditEventDetail,
    complianceOverview, complianceFindings, complianceFindingTotal,
    complianceSeverityFilter, setComplianceSeverityFilter, complianceStatusFilter, setComplianceStatusFilter,
    complianceCategoryFilter, setComplianceCategoryFilter,
    compliancePage, setCompliancePage, compliancePageSize, setCompliancePageSize, complianceLoading, complianceRunLoading,
    runComplianceAudit, openComplianceFindingDetail, updateComplianceFinding,
  ]);
  const topologyValue = useMemo(() => ({
    setSelectedTopologyDeviceId, setSelectedTopologyLinkKey, topologyDiscoveryRunning,
    topologyDiscoveryProgress, topologyDiscoveryDevices, topologySites, topologyDataError,
    topologyStats, topologyLinkStats,
    topologySearch, topologySiteFilter, topologyGraphView, topologyTagFilter, topologyRoleFilter, topologyStatusFilter,
    topologyLinkStatusFilter, topologyProtocolFilter,
    topologySiteOptions, topologyTagOptions, topologyTagCandidateDevices, topologyRoleOptions, topologyVisibleDevices, topologyVisibleLinks,
    selectedTopologyDeviceId, selectedTopologyLinkKey, selectedTopologyDevice, selectedTopologyLink,
    topologyNeighborDevices, topologyDeviceLinks, topologyPriorityDevices, topologyOrphanDevices, topologyRef,
    hideStaleLinks, setHideStaleLinks, hideOrphanDevices, setHideOrphanDevices,
    handleTriggerDiscovery, handleCancelDiscovery, handleRefreshTopologyData, handleExportMap,
    handleConfirmTopologyRelation, loadTopologyHistory,
    setTopologySearch, setTopologySiteFilter, setTopologyGraphView, setTopologyTagFilter, setTopologyRoleFilter, setTopologyStatusFilter,
    setTopologyLinkStatusFilter, setTopologyProtocolFilter,
    formatTopologyPort, formatTopologyInterfaceTelemetry, formatTopologyLastSeen, formatTopologyOperationalState, formatTopologyEvidenceLabel,
    getTopologyOperationalTone,
  }), [
    setSelectedTopologyDeviceId, setSelectedTopologyLinkKey, topologyDiscoveryRunning,
    topologyDiscoveryProgress, topologyDiscoveryDevices, topologySites, topologyDataError,
    topologyStats, topologyLinkStats,
    topologySearch, topologySiteFilter, topologyGraphView, topologyTagFilter, topologyRoleFilter, topologyStatusFilter,
    topologyLinkStatusFilter, topologyProtocolFilter,
    topologySiteOptions, topologyTagOptions, topologyTagCandidateDevices, topologyRoleOptions, topologyVisibleDevices, topologyVisibleLinks,
    selectedTopologyDeviceId, selectedTopologyLinkKey, selectedTopologyDevice, selectedTopologyLink,
    topologyNeighborDevices, topologyDeviceLinks, topologyPriorityDevices, topologyOrphanDevices, topologyRef,
    hideStaleLinks, setHideStaleLinks, hideOrphanDevices, setHideOrphanDevices,
    handleTriggerDiscovery, handleCancelDiscovery, handleRefreshTopologyData, handleExportMap,
    handleConfirmTopologyRelation, loadTopologyHistory,
    setTopologySearch, setTopologySiteFilter, setTopologyGraphView, setTopologyTagFilter, setTopologyRoleFilter, setTopologyStatusFilter,
    setTopologyLinkStatusFilter, setTopologyProtocolFilter,
    formatTopologyPort, formatTopologyInterfaceTelemetry, formatTopologyLastSeen, formatTopologyOperationalState, formatTopologyEvidenceLabel,
  ]);
  if (authChecking) {
    return (
      <div role="status" className="min-h-screen bg-[#00172D] flex flex-col items-center justify-center gap-4 text-sm text-white">
        <div aria-hidden="true" className="w-8 h-8 border-2 border-[#00bceb] border-t-transparent rounded-full animate-spin" />
        <p>{language === 'zh' ? '正在验证登录状态。连接中断时会自动重试。' : 'Verifying your session. We’ll retry if the connection is interrupted.'}</p>
      </div>
    );
  }
  if (!isAuthenticated) {
    const isDark = resolvedTheme === 'dark';
    return (
      <Suspense fallback={<div className="min-h-screen bg-[#00172D] flex items-center justify-center"><div className="w-8 h-8 border-2 border-[#00bceb] border-t-transparent rounded-full animate-spin" /></div>}>
      <LoginScreen
        isDark={isDark}
        t={t}
        loginForm={loginForm}
        loginError={loginError}
        showLoginPwd={showLoginPwd}
        rememberMe={rememberMe}
        isAuthenticating={isAuthenticating}
        mfaRequired={mfaRequired}
        onMfaSubmit={handleMfaVerify}
        onCancelMfa={() => {
          setMfaRequired(false);
          setLoginError(null);
        }}
        onUsernameChange={(value) => {
          setLoginForm({ ...loginForm, username: value });
          setLoginError(null);
        }}
        onPasswordChange={(value) => {
          setLoginForm({ ...loginForm, password: value });
          setLoginError(null);
        }}
        onTogglePassword={() => setShowLoginPwd((value) => !value)}
        onRememberMeChange={setRememberMe}
        captchaRequired={captchaRequired}
        captchaImage={captchaImage}
        captchaCode={captchaCode}
        onCaptchaChange={setCaptchaCode}
        loadingCaptcha={loadingCaptcha}
        onRefreshCaptcha={refreshCaptcha}
        onSubmit={handleLogin}
      />
      </Suspense>
    );
  }
  if (!systemInfo && !systemInfoError) {
    return (
      <div role="status" className="min-h-screen bg-[var(--app-bg)] flex flex-col items-center justify-center gap-3 p-6">
        <div className="w-full max-w-md space-y-3 rounded-2xl border border-[var(--header-border)] bg-[var(--card-bg)] p-6 shadow-sm">
          <div className="h-5 w-40 rounded bg-slate-200 dark:bg-white/10 animate-pulse" />
          <div className="h-3 w-full rounded bg-slate-200/80 dark:bg-white/10 animate-pulse" />
          <div className="h-3 w-3/4 rounded bg-slate-200/80 dark:bg-white/10 animate-pulse" />
        </div>
        <p className="text-xs text-[var(--muted-text)]">
          {language === 'zh' ? '正在加载系统授权与模块配置…' : 'Loading license and module entitlements…'}
        </p>
      </div>
    );
  }
  if (!systemInfo && systemInfoError) {
    if (showRecoveryLicensePage || isLicenseRecoveryPath(location.pathname)) {
      return (
        <Suspense fallback={<div className="min-h-screen flex items-center justify-center text-sm text-[var(--muted-text)]">Loading…</div>}>
          <div className="min-h-screen bg-[var(--app-bg)] flex flex-col">
            <div className="flex items-center justify-between border-b border-[var(--header-border)] bg-[var(--card-bg)] px-6 py-3 text-xs">
              <span className="text-amber-700 dark:text-amber-300">
                {language === 'zh' ? `系统信息读取失败（${systemInfoError}），已进入授权恢复页` : `System info unavailable (${systemInfoError}); opened license recovery.`}
              </span>
              <button type="button" onClick={() => void fetchSystemInfo(true)} className="rounded-lg border border-[var(--header-border)] px-3 py-1 font-semibold hover:bg-[var(--app-hover-bg)]">
                {language === 'zh' ? '重试连接' : 'Retry'}
              </button>
            </div>
            <div className="flex-1 min-h-0">
              <LicenseManagementPage language={language} currentUser={currentUser} />
            </div>
          </div>
        </Suspense>
      );
    }
    return (
      <div role="alert" className="min-h-screen bg-[var(--app-bg)] flex items-center justify-center p-6">
        <div className="w-full max-w-md rounded-2xl border border-[var(--header-border)] bg-[var(--card-bg)] p-6 shadow-sm text-center space-y-4">
          <h2 className="text-base font-bold text-[var(--heading-text)]">
            {language === 'zh' ? '无法读取系统授权状态' : 'Unable to load license status'}
          </h2>
          <p className="text-xs text-[var(--muted-text)]">
            {language === 'zh'
              ? `系统未能加载授权策略（${systemInfoError}），为保障安全已暂停业务模块加载。`
              : `License policy could not be loaded (${systemInfoError}). Business modules remain paused.`}
          </p>
          <div className="flex flex-wrap items-center justify-center gap-2.5">
            <button
              type="button"
              onClick={() => void fetchSystemInfo(true)}
              className="rounded-xl bg-blue-600 px-4 py-2 text-xs font-bold text-white hover:bg-blue-700"
            >
              {language === 'zh' ? '重试' : 'Retry'}
            </button>
            <button
              type="button"
              onClick={() => {
                setShowRecoveryLicensePage(true);
                navigate('/management/license');
              }}
              className="rounded-xl border border-[var(--header-border)] px-4 py-2 text-xs font-semibold text-[var(--text-primary)] hover:bg-[var(--app-hover-bg)]"
            >
              {language === 'zh' ? '进入授权恢复' : 'License Recovery'}
            </button>
          </div>
        </div>
      </div>
    );
  }
  if (showSetupWizard && entitlementsReady && !isMinimalRecovery) {
    return (
      <Suspense fallback={<div className="min-h-screen bg-[#00172D] flex items-center justify-center"><div className="w-8 h-8 border-2 border-[#00bceb] border-t-transparent rounded-full animate-spin" /></div>}>
        <SetupWizard language={language} onComplete={() => setShowSetupWizard(false)} onLanguageChange={handleLanguagePreferenceChange} showToast={showToast} />
      </Suspense>
    );
  }
  if (activeTab === 'terminal' && terminalAllowed) {
    const params = new URLSearchParams(location.search);
    const sessionToken = params.get('session') || '';
    const hostname = params.get('hostname') || 'Terminal';
    return (
      <Suspense fallback={<div className="flex h-screen w-screen items-center justify-center bg-black text-sm text-white/60">Loading terminal…</div>}>
        <div className="w-screen h-screen bg-black overflow-hidden"> <TerminalWindow sessionToken={sessionToken} hostname={hostname} language={language} /> </div>
      </Suspense>
    );
  }
  return (
    <AppRuntimeBoundary language={language} resetKey={location.pathname}>
      <AppProviders
        coreApp={coreAppValue}
        dashboard={dashboardValue}
        inventory={inventoryValue}
        automation={automationValue}
        config={configValue}
        management={managementValue}
        topology={topologyValue}
      >
        <AppLayout
          language={language}
          resolvedTheme={resolvedTheme}
          themeMode={themeMode}
          sidebarCollapsed={sidebarCollapsed}
          activeTab={activeTab}
          pageTitle={pageTitle}
          currentUser={currentUser as any}
          currentUserRole={currentUser.role || currentUserRecord?.role || 'Viewer'}
          currentAvatar={currentAvatar}
          currentUserLastLogin={currentUserLastLogin}
          unreadNotificationCount={unreadNotificationCount}
          unreadNotifications={unreadNotifications}
          showNotifications={showNotifications}
          showUserMenu={showUserMenu}
          userMenuRef={userMenuRef}
          renderAvatarContent={renderAvatarContent}
          onToggleSidebar={handleToggleSidebar}
          onToggleNotifications={handleToggleNotifications}
          onToggleUserMenu={handleToggleUserMenu}
          onOpenProfile={handleOpenProfileDefault}
          onOpenDashboard={handleOpenDashboard}
          onOpenMonitoring={handleOpenMonitoring}
          onOpenHealth={handleOpenHealth}
          onOpenHistory={handleOpenHistory}
          onThemeModeChange={setThemeMode}
          onLanguageChange={handleLanguagePreferenceChange}
          onSwitchUser={handleSwitchUser}
          availableUsers={users}
          onLogout={handleLogout}
          onMarkAllNotificationsRead={markAllNotificationsRead}
          onMarkNotificationRead={handleMarkNotificationRead}
          onNotificationClick={handleNotificationClick}
          onNavigate={handleLayoutNavigate}
          cmdPaletteOpen={cmdPaletteOpen}
          cmdPaletteQuery={cmdPaletteQuery}
          cmdPaletteFiltered={cmdPaletteFiltered}
          pinnedPaths={pinnedPaths}
          setCmdPaletteOpen={setCmdPaletteOpen}
          setCmdPaletteQuery={setCmdPaletteQuery}
          togglePin={togglePin}
          toast={toast}
          onCloseToast={handleCloseToast}
        >
        {activeTab === 'tickets' ? (
          <Suspense fallback={<div role="status" className="flex min-h-[240px] items-center justify-center text-sm text-[var(--ui-fg-muted)]">{language === 'zh' ? '正在加载故障工单…' : 'Loading incident tickets…'}</div>}>
            <TicketsPage language={language} currentUser={currentUser} users={users} showToast={showToast} />
          </Suspense>
        ) : <AppMainContent />}
      {/* ── Command Preview Modal ── */}
      {showCustomCommandModal && (
        <Suspense fallback={null}>
        <CustomCommandModal
          language={language}
          t={t}
          customCommand={customCommand}
          customCommandVars={customCommandVars}
          scriptVars={scriptVars}
          batchMode={batchMode}
          batchDeviceIds={batchDeviceIds}
          selectedDevice={selectedDevice}
          isBatchRunning={isBatchRunning}
          isTestingConnection={isAutomationTaskRunning}
          showFavorites={showFavorites}
          commandFavorites={commandFavorites}
          commandHistory={commandHistory}
          onClose={closeCustomCommandModal}
          onSubmit={submitCustomCommand}
          onCustomCommandChange={onCustomCommandChange}
          onScriptVarChange={(key, value) => setScriptVars((prev) => ({ ...prev, [key]: value }))}
          onToggleFavorite={saveFavorite}
          isFavorited={isFavorited}
          onSaveQuickQuery={() => setSaveQuickQueryModalOpen(true)}
          onToggleFavorites={() => setShowFavorites((prev) => !prev)}
          onUseFavorite={setCustomCommand}
        />
        </Suspense>
      )}
      {/* ── Save Quick Query Modal ── */}
      {saveQuickQueryModalOpen && (
        <div className="fixed inset-0 bg-black/60 backdrop-blur-md flex items-center justify-center z-[100] p-4" onClick={() => setSaveQuickQueryModalOpen(false)}>
          <div className="w-full max-w-md bg-white rounded-3xl shadow-2xl border border-black/5 overflow-hidden transition-all duration-150" onClick={(e) => e.stopPropagation()} >
            <div className="p-6">
              <div className="flex items-center gap-3 mb-6">
                <div className="w-10 h-10 rounded-2xl bg-cyan-500 flex items-center justify-center shadow-lg shadow-cyan-500/30"> <Plus size={20} className="text-white" /> </div>
                <div>
                  <h3 className="text-lg font-bold text-gray-900">{language === 'zh' ? '保存到快捷查询' : 'Save to Quick Query'}</h3>
                  <p className="text-xs text-gray-500 mt-0.5">{language === 'zh' ? '为您的命令起一个易于识别的名称' : 'Give your command a recognizable name'}</p>
                </div>
              </div>
              <div className="space-y-4">
                <div className="space-y-1.5">
                  <label className="text-[11px] font-bold uppercase tracking-wider text-gray-400 ml-1"> {language === 'zh' ? '查询名称' : 'Query Name'} </label>
                  <input
                    autoFocus
                    type="text"
                    value={quickQuerySaveLabel}
                    onChange={(e) => setQuickQuerySaveLabel(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && handleSaveQuickQuery()}
                    placeholder={language === 'zh' ? '例如：核心交换机版本检查' : 'e.g. Core Switch Version Check'}
                    className="w-full px-4 py-3 rounded-xl border border-gray-100 bg-gray-50/50 outline-none focus:border-cyan-400 focus:bg-white transition-all text-sm font-medium"
                  />
                </div>
                <div className="p-3.5 rounded-2xl bg-gray-50 border border-gray-100">
                  <p className="text-[10px] font-bold uppercase tracking-wider text-gray-400 mb-2">{language === 'zh' ? '命令预览' : 'Command Preview'}</p>
                  <code className="text-xs font-mono text-cyan-700 break-all line-clamp-3 leading-relaxed"> {customCommand} </code>
                </div>
              </div>
              <div className="flex items-center gap-3 mt-8">
                <button
                  onClick={() => setSaveQuickQueryModalOpen(false)}
                  className="flex-1 px-4 py-2.5 rounded-xl text-sm font-bold text-gray-500 hover:bg-gray-50 transition-all border border-transparent"
                >
                  {language === 'zh' ? '取消' : 'Cancel'}
                </button>
                <button
                  onClick={handleSaveQuickQuery}
                  disabled={!quickQuerySaveLabel.trim()}
                  className={`flex-[2] px-4 py-2.5 rounded-xl text-sm font-extrabold text-white shadow-lg transition-all ${
                    quickQuerySaveLabel.trim() 
                      ? 'bg-cyan-500 hover:bg-cyan-600 shadow-cyan-500/30' 
                      : 'bg-gray-200 cursor-not-allowed shadow-none'
                  }`}
                >
                  {language === 'zh' ? '确认保存' : 'Save Query'}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
      {showCmdPreviewModal && (
      <Suspense fallback={null}>
      <CommandPreviewModal
        open={showCmdPreviewModal}
        language={language}
        scenarioName={quickPlaybookScenario?.name}
        scenarioNameZh={quickPlaybookScenario?.name_zh}
        platform={quickPlaybookPlatform}
        preview={quickPlaybookPreview}
        onClose={() => setShowCmdPreviewModal(false)}
        onCopyAll={async () => {
          const phases = ['pre_check', 'execute', 'post_check', 'rollback'] as const;
          const content = phases
            .map((phase) => {
              const commands = quickPlaybookPreview?.[phase] || [];
              if (!commands.length) return '';
              return `[${phase.toUpperCase()}]\n${commands.join('\n')}`;
            })
            .filter(Boolean)
            .join('\n\n');
          const copied = await copyTextWithFallback(content);
          showToast(copied ? (language === 'zh' ? '命令已复制' : 'Copied') : (language === 'zh' ? '复制失败' : 'Copy failed'), copied ? 'success' : 'error');
        }}
      />
      </Suspense>
      )}
      {showAddScenarioModal && (
        <Suspense fallback={null}>
        <AddScenarioModal
          open={showAddScenarioModal}
          language={language}
          resolvedTheme={resolvedTheme}
          platforms={platforms}
          form={newScenarioForm}
          variables={newScenarioVariables}
          draftOrigin={scenarioDraftOrigin}
          isSaving={isSavingScenario}
          onClose={resetScenarioDraft}
          onSubmit={createScenario}
          onFormChange={setNewScenarioForm}
        />
        </Suspense>
      )}
      {(showProfileModal || showTestResult || showImportModal || showDiff || showConfigModal || showScheduleModal || showRemediationModal || showDeleteModal || showEditModal || showLifecycleConfirm || showDetailsModal || Boolean(selectedAuditEvent) || Boolean(selectedFinding) || Boolean(selectedJob)) && (
      <Suspense fallback={null}>
        <AppModals
          {...{
          showProfileModal, profileInitialTab, language, resolvedTheme, currentUser, currentUserRecord,
          currentUserLastLogin, profileAvatarPreview, avatarPresets, profileForm,
          showProfilePwd, notificationChannels, notifyTestLoading, renderAvatarContent,
          setShowProfileModal, handleSaveProfile, handleProfileAvatarChange,
          setProfileAvatarPreview, setProfileForm, setShowProfilePwd, setNotificationChannels,
          setNotifyTestLoading, showToast, setCurrentUser,
          showTestResult, isTestingConnection, connectionTestMode, connectionTestDevice,
          selectedDevice, testResult, setShowTestResult, handleTestConnection,
          showImportModal, t, setShowImportModal,
          showDiff, currentDiff, setShowDiff, runTask,
          showConfigModal, viewingConfig, setShowConfigModal, handleRollbackConfig,
          showScheduleModal, schedulingTask, scheduleForm, setScheduleForm, setShowScheduleModal, handleScheduleTask,
          showRemediationModal, remediatingDevice, setShowRemediationModal, confirmRemediation,
          showDeleteModal, isDeletingSelected, selectedDeviceIds, setShowDeleteModal,
          setDeviceToDelete, setIsDeletingSelected, confirmDeleteDevice,
          showEditModal, editingDevice, editForm, showEditDevicePwd, setEditForm, setShowEditDevicePwd, setShowEditModal, handleSaveEdit,
          showLifecycleConfirm, lifecycleConfirmChecked, setLifecycleConfirmChecked, setShowLifecycleConfirm,
          showDetailsModal, viewingDevice, deviceConnectionChecks,
          connectionTestingDeviceId, handleSnmpSyncNow, snmpSyncingId,
          setSelectedDevice, setViewingDevice, setShowDetailsModal,
          selectedAuditEvent, setSelectedAuditEvent,
          selectedFinding, setSelectedFinding, updateComplianceFinding,
          selectedJob, setSelectedJob, copyTextWithFallback,
          navigate,
          }}
        />
      </Suspense>
      )}
      {/* Toast Notification */}
        </AppLayout>
      </AppProviders>
    </AppRuntimeBoundary>
  );
};

export default App;

