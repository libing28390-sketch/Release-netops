import React, { useState, useMemo, useRef, useEffect, useCallback } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import { Play, AlertTriangle } from 'lucide-react';
import type { Device } from '../../types';
import type { AutomationExecuteTabProps, StepId, DeviceExecutionState, DeviceExecutionPhase, AutomationScenario, ScenarioVariable, QuickOpsCapabilitiesData, QuickQueryRunOptions } from './types';
import PageHero from '../../components/PageHero';
import { Zap } from 'lucide-react';
import { DeviceSelectionStep } from './components/DeviceSelectionStep';
import { ScenarioSelectionStep } from './components/ScenarioSelectionStep';
import { ParameterConfigStep } from './components/ParameterConfigStep';
import { ExecutionResultsStep } from './components/ExecutionResultsStep';
import { QuickQueryOverlay } from './components/QuickQueryOverlay';
import { QuickQueryResultOverlay } from './components/QuickQueryResultOverlay';
import { TextFSMDebugger } from './components/TextFSMDebugger';
import { getDeviceCategory, getVendor, classifyVarGroup, isAutomationPlatformSupported, normalizeAutomationPlatform } from './helpers';
import { DEVICE_PAGE_SIZE, VAR_GROUP_ORDER } from './constants';
import { ApiError, apiRequest } from '../../api/http';
import { fetchAllPaginatedItems } from '../../utils/pagination';
import { useFocusTrap } from '../../hooks/useFocusTrap';
import { useEscapeClose } from '../../hooks/useEscapeClose';
import { deviceRoleLabel, deviceCategoryLabel } from '../../domain/deviceLabels';

interface DeviceSelectionSiteFacet { site: string; count: number; online_count?: number;}

interface DeviceSelectionSiteRoleFacet { site: string; role: string; count: number; online_count?: number;}

interface DeviceSelectionFacets { sites?: DeviceSelectionSiteFacet[]; site_roles?: DeviceSelectionSiteRoleFacet[]; vendors?: string[];}

interface DeviceSelectionPageResponse { items: Device[]; total: number; page: number; page_size: number; status_counts?: Record<string, number>; facets?: DeviceSelectionFacets;}

export const AutomationExecuteTab: React.FC<AutomationExecuteTabProps> = (props) => {
  const {
    t,
    language,
    devices,
    rememberedBatchDevices,
    selectedDevice,
    batchMode,
    batchDeviceIds,
    automationSearch,
    scenarioSearch,
    changeTicket: propChangeTicket,
    setChangeTicket: propSetChangeTicket,
    savedQueries,
    filteredScenarios,
    quickPlaybookScenario,
    quickPlaybookVars,
    quickPlaybookPlatform,
    quickPlaybookDryRun,
    quickPlaybookConcurrency,
    quickPlaybookPreview,
    quickRiskConfirmed,
    hasQuickTargets,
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
    quickQueryTable,
    onNavigate,
    onAutomationSearchChange,
    onScenarioSearchChange,
    onToggleBatchMode,
    onToggleBatchDevice,
    onRememberDevice,
    onSelectDevice,
    onOpenCustomCommandModal,
    onOpenScenario,
    onClearScenario,
    onQuickPlaybookVarChange,
    onQuickPlaybookConcurrencyChange,
    onQuickRiskConfirmedChange,
    onRunValidation,
    onRunApply,
    onRunQuickQuery,
    onResetQuickQuery,
    onQuickQueryViewChange,
    onQuickQueryMaximizedChange,
    onOpenCommandPreview,
    onExportQuickQueryTable,
    copyTextWithFallback,
    showToast,
    onResetExecutionState,
    getPlatformLabel,
    handleClearSelection,
  } = props;
  const isZh = language === 'zh';
  /* -- Local state -- */
  const [currentStep, setCurrentStep] = useState<StepId>(1);
  const [vendorFilter, setVendorFilter] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [categoryFilter, setCategoryFilter] = useState<string>('all');
  const [deviceTypeFilter, setDeviceTypeFilter] = useState<'all' | 'network' | 'server'>('all');
  const [riskFilter, setRiskFilter] = useState<string>('all');
  const [deviceViewMode, setDeviceViewMode] = useState<'grid' | 'list'>('list');
  const [devicePage, setDevicePage] = useState(1);
  const [devicePageSize, setDevicePageSize] = useState(DEVICE_PAGE_SIZE);
  const [devicePageItems, setDevicePageItems] = useState<Device[]>([]);
  const [deviceTotal, setDeviceTotal] = useState(0);
  const [deviceStatusCounts, setDeviceStatusCounts] = useState<Record<string, number>>({});
  const [deviceFacets, setDeviceFacets] = useState<DeviceSelectionFacets>({});
  const [devicePageLoading, setDevicePageLoading] = useState(false);
  const [devicePageError, setDevicePageError] = useState('');
  const [debouncedDeviceSearch, setDebouncedDeviceSearch] = useState(automationSearch);
  const [deviceRequestVersion, setDeviceRequestVersion] = useState(0);
  const devicePageAbortRef = useRef<AbortController | null>(null);
  const [localChangeTicket, localSetChangeTicket] = useState('');
  const changeTicket = propChangeTicket !== undefined ? propChangeTicket : localChangeTicket;
  const setChangeTicket = propSetChangeTicket || localSetChangeTicket;
  const [confirmModalOpen, setConfirmModalOpen] = useState(false);
  const [confirmAction, setConfirmAction] = useState<'validate' | 'apply'>('validate');
  const confirmDialogRef = useRef<HTMLDivElement>(null);
  const logEndRef = useRef<HTMLDivElement>(null);
  const [expandedTreeNodes, setExpandedTreeNodes] = useState<Set<string>>(new Set());
  const [treeFilterSite, setTreeFilterSite] = useState<string | null>(null);
  const [treeFilterRole, setTreeFilterRole] = useState<string | null>(null);
  const [showSelectedDrawer, setShowSelectedDrawer] = useState(false);
  const [quickOpsOpen, setQuickOpsOpen] = useState(false);
  const [capabilities, setCapabilities] = useState<QuickOpsCapabilitiesData | null>(null);
  const [capabilitiesLoading, setCapabilitiesLoading] = useState(false);
  const [capabilitiesError, setCapabilitiesError] = useState('');
  const [capabilitiesVersion, setCapabilitiesVersion] = useState(0);
  const [reprobingActionCode, setReprobingActionCode] = useState<string | null>(null);
  const [quickQuerySearch, setQuickQuerySearch] = useState('');
  const [debuggerOpen, setDebuggerOpen] = useState(false);
  const [debuggerPlatform, setDebuggerPlatform] = useState('cisco_ios');
  const [debuggerCommand, setDebuggerCommand] = useState('');
  const [debuggerSampleOutput, setDebuggerSampleOutput] = useState('');
  const [debuggerActionCode, setDebuggerActionCode] = useState<string | undefined>(undefined);
  const [ticketValidation, setTicketValidation] = useState<{
    loading: boolean;
    found?: boolean;
    valid?: boolean;
    reason?: string;
    message?: string;
    title?: string;
    status?: string;
    scheduled_start?: string;
    scheduled_end?: string;
  }>({ loading: false });
  const lastQuickQueryRef = useRef<{
    label: string;
    commands: string;
    operationalCategory?: string;
    authRole?: string;
    options?: QuickQueryRunOptions;
  } | null>(null);
  const ticketValidateTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const ticketValidateAbortRef = useRef<AbortController | null>(null);
  /* Debounced ticket validation */
  useEffect(() => {
    if (ticketValidateTimer.current) clearTimeout(ticketValidateTimer.current);
    ticketValidateAbortRef.current?.abort();
    ticketValidateAbortRef.current = null;
    const trimmed = changeTicket.trim();
    if (!trimmed || trimmed.length < 4) {
      setTicketValidation({ loading: false });
      return;
    }
    setTicketValidation({ loading: true });
    ticketValidateTimer.current = setTimeout(async () => {
      const controller = new AbortController();
      ticketValidateAbortRef.current = controller;
      try {
        const token = localStorage.getItem('netops_token') || '';
        const resp = await fetch(`/api/change-orders/validate-ticket/${encodeURIComponent(trimmed)}`, {
          headers: { Authorization: `Bearer ${token}` },
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (resp.ok) {
          const json = await resp.json();
          if (controller.signal.aborted) return;
          if (json.success) setTicketValidation({ loading: false, ...json.data });
          else setTicketValidation({ loading: false });
        } else {
          setTicketValidation({ loading: false });
        }
      } catch (err: unknown) {
        if (controller.signal.aborted || (err instanceof Error && err.name === 'AbortError')) return;
        setTicketValidation({ loading: false });
      }
    }, 600);
    return () => {
      if (ticketValidateTimer.current) clearTimeout(ticketValidateTimer.current);
      ticketValidateAbortRef.current?.abort();
      ticketValidateAbortRef.current = null;
    };
  }, [changeTicket]);
  /* -- Derived -- */
  const targetCount = batchMode ? batchDeviceIds.length : selectedDevice ? 1 : 0;
  const riskNeedsConfirm = quickPlaybookScenario?.risk === 'high' && !quickRiskConfirmed;
  const hasMissingRequired = quickMissingRequiredFields.length > 0;
  const previewLineCount = (['pre_check', 'execute', 'post_check', 'rollback'] as const).reduce( (acc, phase) => acc + (quickPlaybookPreview?.[phase]?.length || 0), 0 );
  const canExecute =
    quickPlaybookScenario &&
    hasQuickTargets &&
    !isQuickPlaybookRunning &&
    !quickHasMixedPlatforms &&
    !quickPlatformMismatch &&
    !hasMissingRequired &&
    !(quickPlaybookScenario?.risk === 'high' && !quickRiskConfirmed) &&
    !(changeTicket.trim().length >= 4 && ticketValidation.found === true && !ticketValidation.valid) &&
    !(changeTicket.trim().length >= 4 && ticketValidation.found === false);
  /* Auto-advance to execution step when running starts */
  useEffect(() => { if (isQuickPlaybookRunning || quickExecutionResult) setCurrentStep(4); }, [isQuickPlaybookRunning, quickExecutionResult]);
  /* Auto-advance when scenario selected */
  useEffect(() => { if (quickPlaybookScenario && currentStep < 3) setCurrentStep(3); }, [quickPlaybookScenario]);
  /* Auto scroll execution log */
  useEffect(() => { logEndRef.current?.scrollIntoView({ behavior: 'smooth' }); }, [deviceStatusMap]);
  const buildDeviceRequestParams = useCallback((page: number, searchTerm = debouncedDeviceSearch) => {
    const params = new URLSearchParams({ mode: 'light', asset_type: 'all', include_facets: 'true', page: String(page), page_size: String(devicePageSize), });
    if (searchTerm.trim()) params.set('search', searchTerm.trim());
    if (statusFilter !== 'all') params.set('status', statusFilter === 'offline' ? 'not_online' : statusFilter);
    if (vendorFilter !== 'all') params.set('vendor', vendorFilter);
    if (treeFilterSite) params.set('site', treeFilterSite);
    if (treeFilterRole) {
      params.set('role', treeFilterRole);
      params.set('role_exact', 'true');
    }
    if (deviceTypeFilter !== 'all') params.set('device_category', deviceTypeFilter);
    return params;
  }, [debouncedDeviceSearch, statusFilter, vendorFilter, treeFilterSite, treeFilterRole, deviceTypeFilter, devicePageSize]);
  useEffect(() => {
    const timer = window.setTimeout(() => { setDebouncedDeviceSearch(automationSearch.trim()); setDevicePage(1); }, 250);
    return () => window.clearTimeout(timer);
  }, [automationSearch]);
  useEffect(() => {
    if (currentStep !== 1) {
      devicePageAbortRef.current?.abort();
      setDevicePageLoading(false);
      return;
    }
    const controller = new AbortController();
    devicePageAbortRef.current?.abort();
    devicePageAbortRef.current = controller;
    setDevicePageLoading(true);
    setDevicePageError('');
    setDevicePageItems([]);
    setDeviceTotal(0);
    setDeviceStatusCounts({});
    setDeviceFacets({});
    apiRequest<DeviceSelectionPageResponse>(`/api/devices?${buildDeviceRequestParams(devicePage).toString()}`, {signal: controller.signal,}).then((response) => {
      if (controller.signal.aborted) return;
      setDevicePageItems(Array.isArray(response.items) ? response.items : []);
      const total = Number.isFinite(response.total) ? Math.max(0, response.total) : 0;
      setDeviceTotal(total);
      setDeviceStatusCounts(response.status_counts || {});
      setDeviceFacets(response.facets || {});
      const lastPage = Math.max(1, Math.ceil(total / devicePageSize));
      if (devicePage > lastPage) setDevicePage(lastPage);
    }).catch((error: unknown) => {
      if (controller.signal.aborted || (error instanceof Error && error.name === 'AbortError')) return;
      setDevicePageError(error instanceof ApiError && error.status === 403
        ? (isZh ? '你没有查看设备列表的权限。' : 'You do not have permission to view the device list.')
        : (error instanceof Error ? error.message : String(error)));
    }).finally(() => {
      if (!controller.signal.aborted) setDevicePageLoading(false);
    });
    return () => { controller.abort(); if (devicePageAbortRef.current === controller) devicePageAbortRef.current = null; };
  }, [currentStep, devicePage, devicePageSize, buildDeviceRequestParams, deviceRequestVersion, isZh]);
  const deviceTree = useMemo(() => {
    const rolesBySite = new Map<string, Array<{ role: string; count: number; onlineCount: number }>>();
    (deviceFacets.site_roles || []).forEach((facet) => {
      if (!facet.site || !facet.role) return;
      const roles = rolesBySite.get(facet.site) || [];
      roles.push({ role: facet.role, count: Number(facet.count || 0), onlineCount: Number(facet.online_count || 0), });
      rolesBySite.set(facet.site, roles);
    });
    return (deviceFacets.sites || []).map((facet) => ({
      site: isZh && facet.site === 'Unassigned' ? '未分组' : facet.site,
      count: Number(facet.count || 0),
      onlineCount: Number(facet.online_count || 0),
      roles: rolesBySite.get(facet.site) || [],
    }));
  }, [deviceFacets, isZh]);
  const vendors = useMemo(() => [...new Set(deviceFacets.vendors || [])].sort(), [deviceFacets.vendors]);
  const knownDevices = useMemo(() => {
    const byId = new Map<string, Device>();
    [...devices, ...rememberedBatchDevices, ...devicePageItems].forEach((device) => byId.set(device.id, device));
    return Array.from(byId.values());
  }, [devices, rememberedBatchDevices, devicePageItems]);
  const knownDevicesById = useMemo( () => new Map<string, Device>(knownDevices.map((device) => [device.id, device] as const)), [knownDevices], );
  const selectedBatchDevices = useMemo(
    () => batchDeviceIds.map((deviceId) => knownDevicesById.get(deviceId)).filter((device): device is Device => Boolean(device)),
    [batchDeviceIds, knownDevicesById],
  );
  const exportAllMatchingDevices = useCallback(async () => {
    const params = buildDeviceRequestParams(1);
    params.delete('page');
    params.delete('page_size');
    params.delete('include_facets');
    const allDevices = await fetchAllPaginatedItems<Device>('/api/devices', params, 1000);
    return {
      headers: [
        isZh ? '状态' : 'Status',
        isZh ? '主机名' : 'Hostname',
        'IP',
        isZh ? '厂商' : 'Vendor',
        isZh ? '设备类别' : 'Device category',
        isZh ? '设备角色' : 'Device role',
        isZh ? '站点' : 'Site',
      ],
      rows: allDevices.map((device) => [
        device.status === 'online' ? (isZh ? '在线' : 'Online') : (isZh ? '离线' : 'Offline'),
        device.hostname,
        device.ip_address,
        getVendor(device),
        deviceCategoryLabel(getDeviceCategory(device), isZh ? 'zh' : 'en'),
        device.role ? deviceRoleLabel(device.role, isZh ? 'zh' : 'en') : '—',
        device.site || '—',
      ]),
    };
  }, [buildDeviceRequestParams, isZh]);
  const resetDevicePage = () => setDevicePage(1);
  const handleDeviceSearchChange = (value: string) => { onAutomationSearchChange(value); };
  const handleStatusFilterChange = (value: string) => { setStatusFilter(value); resetDevicePage(); };
  const handleVendorFilterChange = (value: string) => { setVendorFilter(value); resetDevicePage(); };
  const handleDeviceTypeFilterChange = (value: 'all' | 'network' | 'server') => { setDeviceTypeFilter(value); resetDevicePage(); };
  const handleTreeSiteChange = (value: string | null) => { setTreeFilterSite(value); resetDevicePage(); };
  const handleTreeRoleChange = (value: string | null) => { setTreeFilterRole(value); resetDevicePage(); };
  /* Filtered scenarios */
  const displayScenarios = useMemo(() => {
    const selectedDevices = batchMode ? selectedBatchDevices : selectedDevice ? [selectedDevice] : [];
    const selectedPlatforms = new Set(selectedDevices.map((d) => normalizeAutomationPlatform(d.platform)));
    const selectedCategories = new Set(selectedDevices.map((d) => getDeviceCategory(d)));
    return filteredScenarios.filter((s) => {
      if (categoryFilter !== 'all' && (s.category || 'Custom') !== categoryFilter) return false;
      if (riskFilter !== 'all' && s.risk !== riskFilter) return false;
      if (selectedDevices.length > 0) {
        if (s.supported_platforms && s.supported_platforms.length > 0) {
          const hasMatch = Array.from(selectedPlatforms).some((selectedPlatform) => isAutomationPlatformSupported(selectedPlatform, s.supported_platforms) );
          if (!hasMatch) return false;
        }
        const isNetScenario = s.category === 'L2' || s.category === 'L3' || /vlan|bgp|ospf|route|switch/i.test(s.name + (s.description || ''));
        if (isNetScenario && selectedCategories.has('server') && !selectedCategories.has('network')) return false;
      }
      return true;
    });
  }, [filteredScenarios, categoryFilter, riskFilter, batchMode, selectedBatchDevices, selectedDevice]);
  const scenarioCategories = useMemo(() => {
    const cats = new Set(filteredScenarios.map((s) => s.category || 'Custom'));
    return ['all', ...Array.from(cats)];
  }, [filteredScenarios]);
  /* Variable groups */
  const groupedVariables = useMemo(() => {
    return (quickPlaybookScenario?.variables || []).reduce((acc: Record<string, ScenarioVariable[]>, v) => {
      const group = classifyVarGroup(v);
      if (!acc[group]) acc[group] = [];
      acc[group].push(v);
      return acc;
    }, {});
  }, [quickPlaybookScenario]);
  /* Blocking issues */
  const needsChangeTicket = quickPlaybookScenario?.risk !== 'low';
  const blockingIssues = useMemo(() => {
    const items: Array<{ message: string; severity: 'critical' | 'high' | 'medium' }> = [];
    if (!hasQuickTargets) items.push({ message: isZh ? '请先选择目标设备' : 'Select target device(s)', severity: 'critical' });
    if (quickHasMixedPlatforms) items.push({ message: isZh ? '检测到多平台设备，请按平台分批执行' : 'Mixed platforms detected', severity: 'critical' });
    if (quickPlatformMismatch) items.push({ message: isZh ? '该场景不支持当前设备平台' : 'Scenario unsupported on platform', severity: 'high' });
    if (hasMissingRequired) items.push({ message: isZh ? `缺少必填字段：${quickMissingRequiredFields.join('、')}` : `Missing: ${quickMissingRequiredFields.join(', ')}`, severity: 'high' });
    if (needsChangeTicket && changeTicket.trim() && ticketValidation.found === true && !ticketValidation.valid) {
      items.push({ message: ticketValidation.message || (isZh ? '变更工单不可用' : 'Change ticket invalid'), severity: 'critical' });
    }
    if (needsChangeTicket && changeTicket.trim().length >= 4 && ticketValidation.found === false) {
      items.push({ message: isZh ? '未找到该工单号，请检查输入' : 'Change ticket not found', severity: 'high' });
    }
    if (riskNeedsConfirm) items.push({ message: isZh ? '请确认高风险执行' : 'Confirm high-risk execution', severity: 'medium' });
    return items;
  }, [
    hasQuickTargets,
    quickHasMixedPlatforms,
    quickPlatformMismatch,
    hasMissingRequired,
    riskNeedsConfirm,
    isZh,
    quickMissingRequiredFields,
    needsChangeTicket,
    changeTicket,
    ticketValidation,
  ]);
  /* Quick Query helpers */
  const targetDevices = batchMode ? selectedBatchDevices : selectedDevice ? [selectedDevice] : [];
  const hasTargets = targetDevices.length > 0;
  const targetDeviceIdsKey = targetDevices.map((d) => d.id).join(',');

  useEffect(() => {
    if (!hasTargets && quickOpsOpen) {
      setQuickOpsOpen(false);
    }
  }, [hasTargets, quickOpsOpen]);

  useEffect(() => {
    if (!quickOpsOpen || !hasTargets) {
      setCapabilities(null);
      setCapabilitiesError('');
      setCapabilitiesLoading(false);
      return;
    }
    const ids = targetDeviceIdsKey.split(',').filter(Boolean);
    if (ids.length === 0) return;
    const controller = new AbortController();
    setCapabilities(null);
    setCapabilitiesLoading(true);
    setCapabilitiesError('');
    apiRequest<{ success: boolean; data: QuickOpsCapabilitiesData }>('/api/devices/quick-ops-capabilities', {
      method: 'POST',
      body: JSON.stringify({ device_ids: ids }),
      signal: controller.signal,
    })
      .then((resp) => {
        if (controller.signal.aborted) return;
        setCapabilities(resp?.data || null);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || (error instanceof Error && error.name === 'AbortError')) return;
        setCapabilities(null);
        setCapabilitiesError(
          error instanceof Error
            ? error.message
            : (isZh ? '加载设备支持能力失败' : 'Failed to load device capabilities'),
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) setCapabilitiesLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [quickOpsOpen, hasTargets, targetDeviceIdsKey, capabilitiesVersion, isZh]);

  const handleRunQuickQuery = useCallback((
    label: string,
    commands: string,
    operationalCategory?: string,
    authRole?: string,
    options?: QuickQueryRunOptions,
  ) => {
    lastQuickQueryRef.current = { label, commands, operationalCategory, authRole, options };
    onRunQuickQuery(label, commands, operationalCategory, authRole, options);
  }, [onRunQuickQuery]);

  const handleRefreshCapabilities = useCallback(() => {
    setCapabilitiesVersion((v) => v + 1);
  }, []);

  const handleReprobeCapabilities = useCallback(async (actionCode?: string) => {
    const ids = targetDeviceIdsKey.split(',').filter(Boolean);
    if (ids.length === 0) return;
    setReprobingActionCode(actionCode || '__all__');
    try {
      const resp = await apiRequest<{ success: boolean; cleared: number; data: QuickOpsCapabilitiesData }>(
        '/api/devices/quick-ops-capabilities/reprobe',
        {
          method: 'POST',
          body: JSON.stringify({ device_ids: ids, action_code: actionCode || undefined }),
        },
      );
      if (resp?.data) {
        setCapabilities(resp.data);
      } else {
        setCapabilitiesVersion((v) => v + 1);
      }
      showToast(
        isZh
          ? `已清除 ${resp?.cleared ?? 0} 条运行时不支持缓存，可重新执行检测`
          : `Cleared ${resp?.cleared ?? 0} cached runtime capability entries`,
        'success',
      );
    } catch (error: unknown) {
      showToast(
        error instanceof Error ? error.message : (isZh ? '重置能力缓存失败' : 'Failed to reset capability cache'),
        'error',
      );
    } finally {
      setReprobingActionCode(null);
    }
  }, [targetDeviceIdsKey, isZh, showToast]);

  const filteredQuickQueryRecords = useMemo(() => {
    if (!quickQueryTable.records) return [];
    if (!quickQuerySearch.trim()) return quickQueryTable.records;
    const q = quickQuerySearch.trim().toLocaleLowerCase();
    const searchableValue = (value: unknown): string => {
      if (value === null || value === undefined) return '';
      if (typeof value === 'object') {
        try {
          return JSON.stringify(value);
        } catch {
          return String(value);
        }
      }
      return String(value);
    };
    return quickQueryTable.records.filter((rec) => { return Object.values(rec).some((val) => searchableValue(val).toLocaleLowerCase().includes(q)); });
  }, [quickQueryTable.records, quickQuerySearch]);
  const handleNewTask = () => { onResetExecutionState(); onClearScenario(); setCurrentStep(1); };
  const handleConfirmExecute = () => { setConfirmModalOpen(false); if (confirmAction === 'validate') onRunValidation(changeTicket.trim()); else onRunApply(changeTicket.trim()); };
  const openConfirmationModal = (open: boolean) => { setConfirmModalOpen(open); };
  useFocusTrap(confirmDialogRef, confirmModalOpen, '[data-confirm-cancel]');
  useEscapeClose(confirmModalOpen, () => setConfirmModalOpen(false));
  const handleTreeFilter = (site: string | null, role: string | null) => {
    if (treeFilterSite === site && treeFilterRole === role) {
      setTreeFilterSite(null);
      setTreeFilterRole(null);
    } else {
      setTreeFilterSite(site);
      setTreeFilterRole(role);
    }
    resetDevicePage();
  };
  const varGroupLabel = (group: string) => {
    if (group === 'address') return isZh ? '🌐 地址与邻居' : '🌐 Address & Neighbors';
    if (group === 'interface') return isZh ? '📡 接口与二层' : '📡 Interfaces & L2';
    if (group === 'routing') return isZh ? '🗺️ 路由与策略' : '🗺️ Routing & Policy';
    return isZh ? '⚙️ 通用参数' : '⚙️ General';
  };
  /* ESC key handling (layered; overlays own their own Esc via useEscapeClose) */
  useEffect(() => {
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        if (confirmModalOpen || debuggerOpen) {
          return;
        }
        if (quickQueryRunning || quickQueryOutput) {
          onResetQuickQuery();
          return;
        }
        if (quickOpsOpen) {
          setQuickOpsOpen(false);
          return;
        }
        if (showSelectedDrawer) {
          setShowSelectedDrawer(false);
          return;
        }
        if (currentStep > 1) {
          if (currentStep === 2) setCurrentStep(1);
          else if (currentStep === 3) setCurrentStep(2);
          return;
        }
        if (hasTargets) {
          handleClearSelection();
          return;
        }
      }
    };
    window.addEventListener('keydown', handleEsc);
    return () => window.removeEventListener('keydown', handleEsc);
  }, [confirmModalOpen, debuggerOpen, quickQueryRunning, quickQueryOutput, quickOpsOpen, hasTargets, showSelectedDrawer, currentStep, onResetQuickQuery, handleClearSelection]);
  return (
    <div className="h-full min-h-0 flex flex-col relative">
      <PageHero icon={Zap} title={isZh ? '自动化快捷操作' : 'Quick Operations'} subtitle={isZh ? '选择设备进行快捷查询或执行自定义命令' : 'Select devices for quick query or custom commands'} />
      <div className="flex-1 min-h-0 flex flex-col px-3 sm:px-6 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:py-5 overflow-hidden">
        <div className="flex-1 min-h-0 overflow-hidden">
          <AnimatePresence mode="wait">
            {currentStep === 1 && (
              <DeviceSelectionStep
                isZh={isZh}
                language={language}
                automationSearch={automationSearch}
                onAutomationSearchChange={handleDeviceSearchChange}
                deviceTree={deviceTree}
                treeFilterSite={treeFilterSite}
                treeFilterRole={treeFilterRole}
                handleTreeFilter={handleTreeFilter}
                setTreeFilterSite={handleTreeSiteChange}
                setTreeFilterRole={handleTreeRoleChange}
                deviceTypeFilter={deviceTypeFilter}
                setDeviceTypeFilter={handleDeviceTypeFilterChange}
                statusFilter={statusFilter}
                setStatusFilter={handleStatusFilterChange}
                deviceItems={devicePageItems}
                totalDevices={deviceTotal}
                onlineDeviceCount={Number(deviceStatusCounts.online || 0)}
                devicePageLoading={devicePageLoading}
                devicePageError={devicePageError}
                onRetryDevicePage={() => setDeviceRequestVersion((version) => version + 1)}
                exportAllMatchingDevices={exportAllMatchingDevices}
                vendors={vendors}
                vendorFilter={vendorFilter}
                setVendorFilter={handleVendorFilterChange}
                devicePageSize={devicePageSize}
                setDevicePageSize={setDevicePageSize}
                deviceViewMode={deviceViewMode}
                setDeviceViewMode={setDeviceViewMode}
                batchMode={batchMode}
                onToggleBatchMode={onToggleBatchMode}
                batchDeviceIds={batchDeviceIds}
                onToggleBatchDevice={onToggleBatchDevice}
                onRememberDevice={onRememberDevice}
                selectedDevice={selectedDevice}
                devicePage={devicePage}
                setDevicePage={setDevicePage}
                targetCount={targetCount}
                showSelectedDrawer={showSelectedDrawer}
                setShowSelectedDrawer={setShowSelectedDrawer}
                handleClearSelection={handleClearSelection}
                devices={knownDevices}
                onOpenQuickOps={() => setQuickOpsOpen(true)}
                onEnterScenarioStep={() => setCurrentStep(2)}
                scenarioCount={displayScenarios.length}
              />
            )}
            {currentStep === 2 && (
              <ScenarioSelectionStep
                isZh={isZh}
                scenarioCategories={scenarioCategories}
                categoryFilter={categoryFilter}
                setCategoryFilter={setCategoryFilter}
                scenarioSearch={scenarioSearch}
                onScenarioSearchChange={onScenarioSearchChange}
                riskFilter={riskFilter}
                setRiskFilter={setRiskFilter}
                targetCount={targetCount}
                batchMode={batchMode}
                selectedDevice={selectedDevice}
                displayScenarios={displayScenarios}
                onOpenScenario={onOpenScenario}
                setCurrentStep={setCurrentStep}
                filteredScenarios={filteredScenarios}
              />
            )}
            {currentStep === 3 && quickPlaybookScenario && (
              <ParameterConfigStep
                isZh={isZh}
                quickPlaybookScenario={quickPlaybookScenario}
                groupedVariables={groupedVariables}
                VAR_GROUP_ORDER={VAR_GROUP_ORDER}
                varGroupLabel={varGroupLabel}
                quickPlaybookVars={quickPlaybookVars}
                onQuickPlaybookVarChange={onQuickPlaybookVarChange}
                quickPlaybookPlatform={quickPlaybookPlatform}
                quickPlaybookConcurrency={quickPlaybookConcurrency}
                onQuickPlaybookConcurrencyChange={onQuickPlaybookConcurrencyChange}
                changeTicket={changeTicket}
                setChangeTicket={setChangeTicket}
                ticketValidation={ticketValidation}
                blockingIssues={blockingIssues}
                quickRiskConfirmed={quickRiskConfirmed}
                onQuickRiskConfirmedChange={onQuickRiskConfirmedChange}
                previewLineCount={previewLineCount}
                quickPlaybookPreview={quickPlaybookPreview}
                onOpenCommandPreview={onOpenCommandPreview}
                canExecute={canExecute}
                setConfirmAction={setConfirmAction}
                setConfirmModalOpen={openConfirmationModal}
                onRunValidation={onRunValidation}
                setCurrentStep={setCurrentStep}
                targetCount={targetCount}
                getPlatformLabel={getPlatformLabel}
              />
            )}
            {currentStep === 4 && (
              <ExecutionResultsStep
                isZh={isZh}
                wsCompleteMsg={wsCompleteMsg}
                deviceStatusMap={deviceStatusMap}
                targetCount={targetCount}
                isQuickPlaybookRunning={isQuickPlaybookRunning}
                quickExecutionResult={quickExecutionResult}
                quickPlaybookScenario={quickPlaybookScenario}
                logEndRef={logEndRef}
                onNavigate={onNavigate}
                handleNewTask={handleNewTask}
              />
            )}
          </AnimatePresence>
        </div>
        {/* Quick Query Area */}
        <QuickQueryOverlay
          isZh={isZh}
          isOpen={quickOpsOpen}
          onClose={() => setQuickOpsOpen(false)}
          targetDevices={targetDevices}
          handleClearSelection={handleClearSelection}
          capabilities={capabilities}
          capabilitiesLoading={capabilitiesLoading}
          capabilitiesError={capabilitiesError}
          onRefreshCapabilities={handleRefreshCapabilities}
          onReprobeCapabilities={handleReprobeCapabilities}
          reprobingActionCode={reprobingActionCode}
          savedQueries={savedQueries}
          quickQueryRunning={quickQueryRunning}
          onRunQuickQuery={handleRunQuickQuery}
          hasTargets={hasTargets}
        />
        {/* Quick Query Result Terminal Overlay */}
        <QuickQueryResultOverlay
          isZh={isZh}
          quickQueryRunning={quickQueryRunning}
          quickQueryOutput={quickQueryOutput}
          quickQueryMaximized={quickQueryMaximized}
          quickQueryLabel={quickQueryLabel}
          targetDevices={targetDevices}
          onQuickQueryMaximizedChange={onQuickQueryMaximizedChange}
          onResetQuickQuery={onResetQuickQuery}
          quickQueryCommands={quickQueryCommands}
          copyTextWithFallback={copyTextWithFallback}
          showToast={showToast}
          quickQueryStructured={quickQueryStructured}
          quickQueryView={quickQueryView}
          quickQueryTable={quickQueryTable}
          quickQuerySearch={quickQuerySearch}
          setQuickQuerySearch={setQuickQuerySearch}
          filteredQuickQueryRecords={filteredQuickQueryRecords}
          onQuickQueryViewChange={onQuickQueryViewChange}
          onOpenDebugger={(platform, command, output, actionCode) => {
            setDebuggerPlatform(platform);
            setDebuggerCommand(command);
            setDebuggerSampleOutput(output);
            setDebuggerActionCode(actionCode);
            setDebuggerOpen(true);
          }}
        />
        {/* Execution Confirmation Modal */}
        <AnimatePresence>
          {confirmModalOpen && (
            <>
              <motion.div
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                className="fixed inset-0 z-[70] bg-black/50 backdrop-blur-sm"
                onClick={() => setConfirmModalOpen(false)}
              />
              <motion.div
                ref={confirmDialogRef}
                initial={{ opacity: 0, scale: 0.95 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.95 }}
                className="fixed left-1/2 top-1/2 z-[80] -translate-x-1/2 -translate-y-1/2 w-[calc(100vw-2rem)] max-w-[440px] max-h-[92dvh] overflow-y-auto bg-white rounded-2xl shadow-2xl border border-gray-200"
                role="dialog"
                aria-modal="true"
                aria-labelledby="automation-confirm-title"
                aria-describedby="automation-confirm-description"
                tabIndex={-1}
              >
                <div
                  className={`px-6 py-4 ${confirmAction === 'apply'
                      ? quickPlaybookScenario?.risk === 'high'
                        ? 'bg-gradient-to-r from-red-50 to-rose-50'
                        : 'bg-gradient-to-r from-cyan-50 to-teal-50'
                      : 'bg-gradient-to-r from-cyan-50 to-cyan-100/50'
                    }`}
                >
                  <div className="flex items-center gap-3">
                    {confirmAction === 'apply' && quickPlaybookScenario?.risk === 'high' ? (
                      <div className="w-10 h-10 rounded-xl bg-red-500 flex items-center justify-center"> <AlertTriangle size={20} className="text-white" /> </div>
                    ) : (
                      <div className="w-10 h-10 rounded-xl bg-cyan-500 flex items-center justify-center"> <Play size={20} className="text-white" /> </div>
                    )}
                    <div>
                      <p id="automation-confirm-title" className="text-base font-bold text-gray-800">
                        {confirmAction === 'validate'
                          ? isZh
                            ? '确认运行校验'
                            : 'Confirm Validation'
                          : isZh
                            ? '确认应用变更'
                            : 'Confirm Apply'}
                      </p>
                      <p id="automation-confirm-description" className="text-xs text-gray-500">
                        {isZh
                          ? `将对 ${targetCount} 台设备执行${confirmAction === 'validate' ? '校验' : '配置变更'}`
                          : `Will ${confirmAction === 'validate' ? 'validate' : 'apply changes to'} ${targetCount} device(s)`}
                      </p>
                    </div>
                  </div>
                </div>
                <div className="px-6 py-4 space-y-3">
                  <div className="flex items-center gap-3 text-xs text-gray-600">
                    <span className="font-bold text-gray-400 w-16">{isZh ? '场景' : 'Scenario'}</span>
                    <span> {quickPlaybookScenario?.icon} {isZh ? quickPlaybookScenario?.name_zh : quickPlaybookScenario?.name} </span>
                  </div>
                  <div className="flex items-center gap-3 text-xs text-gray-600">
                    <span className="font-bold text-gray-400 w-16">{isZh ? '目标' : 'Target'}</span>
                    <span> {targetCount} {isZh ? '台设备' : 'device(s)'} </span>
                  </div>
                  <div className="flex items-center gap-3 text-xs text-gray-600">
                    <span className="font-bold text-gray-400 w-16">{isZh ? '平台' : 'Platform'}</span>
                    <span>{getPlatformLabel(quickPlaybookPlatform)}</span>
                  </div>
                  <div className="flex items-center gap-3 text-xs text-gray-600">
                    <span className="font-bold text-gray-400 w-16">{isZh ? '并发' : 'Concurrency'}</span>
                    <span>×{quickPlaybookConcurrency}</span>
                  </div>
                  {changeTicket.trim() && (
                    <div className="flex items-center gap-3 text-xs text-gray-600">
                      <span className="font-bold text-gray-400 w-16">{isZh ? '工单号' : 'Ticket'}</span>
                      <span className="font-mono text-cyan-700">{changeTicket.trim()}</span>
                    </div>
                  )}
                  {confirmAction === 'validate' && (
                    <div className="flex items-center gap-2 rounded-lg bg-cyan-50 border border-cyan-100 px-3 py-2 text-xs text-cyan-700">
                      <span>ℹ</span>
                      {isZh ? '校验模式：仅检查，不下发实际配置' : 'Validation mode: check only, no actual config push'}
                    </div>
                  )}
                  {confirmAction === 'apply' && quickPlaybookScenario?.risk === 'high' && (
                    <div className="flex items-center gap-2 rounded-lg bg-red-50 border border-red-100 px-3 py-2 text-xs text-red-700">
                      <AlertTriangle size={12} />
                      {isZh ? '⚠ 高风险操作！配置将立即生效，可能影响网络连通性。' : '⚠ High-risk! Config will take effect immediately.'}
                    </div>
                  )}
                </div>
                <div className="px-4 sm:px-6 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:py-4 border-t border-gray-100 flex flex-wrap justify-end gap-2">
                  <button
                    type="button"
                    data-confirm-cancel
                    onClick={() => setConfirmModalOpen(false)}
                    className="px-4 py-2 rounded-xl text-xs font-bold text-gray-500 border border-gray-200 hover:bg-gray-50 transition-all"
                  >
                    {isZh ? '取消' : 'Cancel'}
                  </button>
                  <button
                    type="button"
                    onClick={handleConfirmExecute}
                    className={`px-5 py-2 rounded-xl text-xs font-bold text-white transition-all ${confirmAction === 'apply' && quickPlaybookScenario?.risk === 'high'
                        ? 'bg-red-500 hover:bg-red-600 shadow-lg shadow-red-500/25'
                        : 'bg-gradient-to-r from-cyan-500 to-teal-500 shadow-lg shadow-cyan-500/25 hover:shadow-cyan-500/40'
                      }`}
                  >
                    {confirmAction === 'validate'
                      ? isZh
                        ? '确认校验'
                        : 'Confirm Validate'
                      : isZh
                        ? '确认执行'
                        : 'Confirm Apply'}
                  </button>
                </div>
              </motion.div>
            </>
          )}
        </AnimatePresence>
        <TextFSMDebugger
          isOpen={debuggerOpen}
          onClose={() => setDebuggerOpen(false)}
          platform={debuggerPlatform}
          command={debuggerCommand}
          sampleOutput={debuggerSampleOutput}
          actionCode={debuggerActionCode}
          onSaveSuccess={() => {
            const last = lastQuickQueryRef.current;
            if (last) {
              onRunQuickQuery(last.label, last.commands, last.operationalCategory, last.authRole, last.options);
            } else {
              onRunQuickQuery(quickQueryLabel, quickQueryCommands.join('\n'));
            }
          }}
        />
      </div>
    </div>
  );
};

export default AutomationExecuteTab;

