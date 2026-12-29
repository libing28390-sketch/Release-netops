import { DataTable } from '../../../components/DataTable';
import React, { useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import { Search, CheckCircle2, LayoutGrid, List, Server, Terminal, Cpu, X, ChevronDown, ChevronRight, Filter, LoaderCircle, RefreshCw, Zap, Play } from 'lucide-react';
import type { Device } from '../../../types';
import Pagination from '../../../components/Pagination';
import { DEVICE_PAGE_SIZE } from '../constants';
import { getDeviceCategory, getVendor } from '../helpers';
import { useEscapeClose } from '../../../hooks/useEscapeClose';
import { deviceCategoryLabel, deviceRoleLabel } from '../../../domain/deviceLabels';
import { useIsMobile } from '../../../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../../../components/ui/MobileCardList';

interface DeviceSelectionStepProps {
  isZh: boolean;
  language: string;
  automationSearch: string;
  onAutomationSearchChange: (val: string) => void;
  deviceTree: Array<{ site: string; count: number; onlineCount: number; roles: Array<{ role: string; count: number; onlineCount: number }> }>;
  treeFilterSite: string | null;
  treeFilterRole: string | null;
  handleTreeFilter: (site: string | null, role: string | null) => void;
  setTreeFilterSite: (site: string | null) => void;
  setTreeFilterRole: (role: string | null) => void;
  deviceTypeFilter: 'all' | 'network' | 'server';
  setDeviceTypeFilter: (val: 'all' | 'network' | 'server') => void;
  statusFilter: string;
  setStatusFilter: (val: 'all' | 'online' | 'offline') => void;
  deviceItems: Device[];
  totalDevices: number;
  onlineDeviceCount: number;
  devicePageLoading: boolean;
  devicePageError: string;
  onRetryDevicePage: () => void;
  exportAllMatchingDevices: () => Promise<{ headers: string[]; rows: unknown[][] }>;
  vendors: string[];
  vendorFilter: string;
  setVendorFilter: (val: string) => void;
  devicePageSize: number;
  setDevicePageSize: (val: number) => void;
  deviceViewMode: 'grid' | 'list';
  setDeviceViewMode: (val: 'grid' | 'list') => void;
  batchMode: boolean;
  onToggleBatchMode: () => void;
  batchDeviceIds: string[];
  onToggleBatchDevice: (deviceId: string) => void;
  onRememberDevice: (device: Device) => void;
  selectedDevice: Device | null;
  devicePage: number;
  setDevicePage: (val: number) => void;
  targetCount: number;
  showSelectedDrawer: boolean;
  setShowSelectedDrawer: (val: boolean) => void;
  handleClearSelection: () => void;
  devices: Device[];
  onOpenQuickOps?: () => void;
  onEnterScenarioStep?: () => void;
  scenarioCount?: number;
}

export const DeviceSelectionStep: React.FC<DeviceSelectionStepProps> = ({
  isZh,
  language,
  automationSearch,
  onAutomationSearchChange,
  deviceTree,
  treeFilterSite,
  treeFilterRole,
  handleTreeFilter,
  setTreeFilterSite,
  setTreeFilterRole,
  deviceTypeFilter,
  setDeviceTypeFilter,
  statusFilter,
  setStatusFilter,
  deviceItems,
  totalDevices,
  onlineDeviceCount,
  devicePageLoading,
  devicePageError,
  onRetryDevicePage,
  exportAllMatchingDevices,
  vendors,
  vendorFilter,
  setVendorFilter,
  devicePageSize,
  setDevicePageSize,
  deviceViewMode,
  setDeviceViewMode,
  batchMode,
  onToggleBatchMode,
  batchDeviceIds,
  onToggleBatchDevice,
  onRememberDevice,
  selectedDevice,
  devicePage,
  setDevicePage,
  targetCount,
  showSelectedDrawer,
  setShowSelectedDrawer,
  handleClearSelection,
  devices,
  onOpenQuickOps,
  onEnterScenarioStep,
  scenarioCount = 0,
}) => {
  const isMobile = useIsMobile();
  const [filterCollapsed, setFilterCollapsed] = useState(false);
  const [expandedSites, setExpandedSites] = useState<Set<string>>(new Set());
  const selectedDevicesTriggerRef = useRef<HTMLButtonElement>(null);
  const closeSelectedDrawer = () => { setShowSelectedDrawer(false); selectedDevicesTriggerRef.current?.focus(); };
  useEscapeClose(showSelectedDrawer && targetCount > 0, closeSelectedDrawer);
  useEffect(() => { if (targetCount === 0 && showSelectedDrawer) setShowSelectedDrawer(false); }, [setShowSelectedDrawer, showSelectedDrawer, targetCount]);
  const toggleDeviceSelection = (device: Device) => {
    const isAlreadySelected = batchDeviceIds.includes(device.id);
    if (!isAlreadySelected) onRememberDevice(device);
    if (!batchMode) onToggleBatchMode();
    onToggleBatchDevice(device.id);
  };
  const fillDeviceTableHeight = deviceItems.length === devicePageSize;
  return (
    <motion.div
      initial={{ opacity: 0, x: -20 }}
      animate={{ opacity: 1, x: 0 }}
      exit={{ opacity: 0, x: 20 }}
      transition={{ duration: 0.2 }}
      className="h-full flex flex-col gap-2"
    >
      <div className="flex-1 min-h-0 flex flex-col lg:flex-row gap-3 overflow-y-auto lg:overflow-hidden">
        {/* Left: Quick Filter Panel */}
        <div className={`${filterCollapsed ? 'w-full lg:w-[42px]' : 'w-full lg:w-[200px] max-h-[36dvh] lg:max-h-none'} flex-shrink-0 bg-white rounded-xl border border-gray-100 overflow-hidden flex flex-col transition-[width] duration-200`}>
          {filterCollapsed && (
            <button type="button" onClick={() => setFilterCollapsed(false)} className="flex h-10 w-full items-center justify-center text-gray-400 hover:bg-cyan-50 hover:text-cyan-600" title={isZh ? '展开快速筛选' : 'Expand quick filters'} aria-label={isZh ? '展开快速筛选' : 'Expand quick filters'}>
              <Filter size={13} />
            </button>
          )}
          {!filterCollapsed && <div className="px-3 py-2.5 border-b border-gray-100 flex items-center justify-between">
            <span className="text-[10px] font-bold uppercase tracking-widest text-gray-400"> {isZh ? '快速筛选' : 'Quick Filter'} </span>
            <button type="button" onClick={() => setFilterCollapsed(true)} className="rounded-md p-1 text-gray-400 hover:bg-cyan-50 hover:text-cyan-600" title={isZh ? '折叠快速筛选' : 'Collapse quick filters'} aria-label={isZh ? '折叠快速筛选' : 'Collapse quick filters'}>
              <ChevronRight size={14} className="rotate-180" />
            </button>
            {(treeFilterSite || treeFilterRole) && (
              <button
                onClick={() => {
                  setTreeFilterSite(null);
                  setTreeFilterRole(null);
                }}
                className="min-h-9 rounded-lg px-2 text-xs font-semibold text-cyan-600 hover:bg-cyan-50 hover:text-cyan-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500"
              >
                {isZh ? '清除' : 'Clear'}
              </button>
            )}
          </div>}
          {!filterCollapsed && <div className="flex-1 min-h-0 overflow-auto p-3 space-y-4">
            {/* Search */}
            <div>
              <label className="text-xs font-semibold text-gray-500 block mb-1.5">{isZh ? '搜索设备' : 'Search'}</label>
              <div className="relative">
                <Search className="absolute left-2 top-1/2 -translate-y-1/2 text-gray-300" size={12} />
                <input
                  type="text"
                  aria-label={isZh ? '搜索设备 IP 或主机名' : 'Search devices by IP or hostname'}
                  placeholder={isZh ? 'IP / 主机名...' : 'IP / Hostname...'}
                  value={automationSearch}
                  onChange={(e) => onAutomationSearchChange(e.target.value)}
                  className="min-h-10 w-full rounded-lg border border-gray-200 bg-gray-50 py-2 pl-8 pr-3 text-sm outline-none transition-all placeholder:text-gray-400 focus:border-cyan-400 focus:bg-white focus-visible:ring-2 focus-visible:ring-cyan-500/30"
                />
              </div>
            </div>
            {/* Site chips */}
            <div>
              <label className="text-xs font-semibold text-gray-500 block mb-1.5">{isZh ? '站点' : 'Site'}</label>
              <div role="group" aria-label={isZh ? '站点筛选' : 'Site filters'} className="flex flex-wrap gap-1">
                {deviceTree.map((node) => (
                  <div key={node.site} className="w-full">
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => handleTreeFilter(node.site, null)}
                        aria-pressed={treeFilterSite === node.site && !treeFilterRole}
                        className={`min-h-9 flex-1 rounded-md px-2.5 py-1.5 text-left text-xs font-medium transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500 ${
                          treeFilterSite === node.site && !treeFilterRole
                            ? 'bg-cyan-50 text-cyan-700 ring-1 ring-cyan-200'
                            : 'bg-gray-50 text-gray-500 hover:bg-gray-100'
                        }`}
                      >
                        {node.site}
                        <span className="ml-1 text-[9px] opacity-60"> {node.onlineCount}/{node.count} </span>
                      </button>
                      {node.roles.length > 0 && (
                        <button
                          type="button"
                          title={isZh ? '按设备角色筛选' : 'Filter by device role'}
                          aria-label={`${isZh ? '展开' : 'Expand'} ${node.site} ${isZh ? '设备角色' : 'device roles'}`}
                          aria-expanded={expandedSites.has(node.site)}
                          onClick={() => setExpandedSites((current) => {
                            const next = new Set(current);
                            if (next.has(node.site)) next.delete(node.site);
                            else next.add(node.site);
                            return next;
                          })}
                          className="min-h-9 min-w-9 rounded-md p-1 text-gray-500 hover:bg-cyan-50 hover:text-cyan-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500"
                        >
                          <ChevronRight size={12} className={`transition-transform ${expandedSites.has(node.site) ? 'rotate-90' : ''}`} />
                        </button>
                      )}
                    </div>
                    {expandedSites.has(node.site) && node.roles.length > 0 && (
                      <div className="ml-2 mt-1 flex flex-wrap gap-1 border-l border-gray-100 pl-2">
                        {node.roles.map((role) => (
                          <button
                            type="button"
                            key={`${node.site}-${role.role}`}
                            onClick={() => handleTreeFilter(node.site, role.role)}
                            aria-pressed={treeFilterSite === node.site && treeFilterRole === role.role}
                            className={`min-h-8 rounded-md px-2.5 py-1 text-[11px] font-medium transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500 ${
                              treeFilterSite === node.site && treeFilterRole === role.role
                                ? 'bg-cyan-50 text-cyan-700 ring-1 ring-cyan-200'
                                : 'bg-gray-50 text-gray-500 hover:bg-gray-100'
                            }`}
                          >
                            {deviceRoleLabel(role.role, isZh ? 'zh' : 'en')} <span className="opacity-60">{role.onlineCount}/{role.count}</span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
            {/* Device Type chips */}
            <div>
              <label className="text-xs font-semibold text-gray-500 block mb-1.5">{isZh ? '设备类别' : 'Device category'}</label>
              <div role="group" aria-label={isZh ? '设备类别筛选' : 'Device category filters'} className="flex flex-wrap gap-1">
                {(['all', 'network', 'server'] as const).map((t) => (
                  <button
                    type="button"
                    key={t}
                    onClick={() => setDeviceTypeFilter(t)}
                    aria-pressed={deviceTypeFilter === t}
                    className={`min-h-9 rounded-md px-2.5 py-1.5 text-xs font-medium transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500 ${
                      deviceTypeFilter === t
                        ? 'bg-cyan-50 text-cyan-700 ring-1 ring-cyan-200'
                        : 'bg-gray-50 text-gray-500 hover:bg-gray-100'
                    }`}
                  >
                    {t === 'all' ? (isZh ? '全部' : 'All') : deviceCategoryLabel(t, isZh ? 'zh' : 'en')}
                  </button>
                ))}
              </div>
            </div>
            {/* Status chips */}
            <div>
              <label className="text-xs font-semibold text-gray-500 block mb-1.5">{isZh ? '状态' : 'Status'}</label>
              <div role="group" aria-label={isZh ? '设备状态筛选' : 'Device status filters'} className="flex flex-wrap gap-1">
                {(['all', 'online', 'offline'] as const).map((s) => (
                  <button
                    type="button"
                    key={s}
                    onClick={() => setStatusFilter(s)}
                    aria-pressed={statusFilter === s}
                    className={`min-h-9 rounded-md px-2.5 py-1.5 text-xs font-medium transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500 ${
                      statusFilter === s
                        ? 'bg-cyan-50 text-cyan-700 ring-1 ring-cyan-200'
                        : 'bg-gray-50 text-gray-500 hover:bg-gray-100'
                    }`}
                  >
                    {s === 'all' ? (isZh ? '全部' : 'All') : s === 'online' ? (isZh ? '在线' : 'Online') : (isZh ? '离线' : 'Offline')}
                  </button>
                ))}
              </div>
            </div>
            {/* Summary */}
            <div className="pt-2 border-t border-gray-100 text-xs text-gray-500">
              {isZh ? '匹配' : 'Found'} <span className="font-semibold text-gray-600">{totalDevices}</span> {isZh ? '台设备' : 'devices'}
            </div>
          </div>}
        </div>
        {/* Right Area: Table/Grid list */}
        <div className="flex-1 min-w-0 flex flex-col gap-2">
          {/* Filter bar */}
          <div className="flex-shrink-0 flex flex-wrap items-center gap-2 bg-white rounded-xl border border-gray-100 px-3 py-2">
            {vendors.length > 1 && (
              <select
                value={vendorFilter}
                onChange={(e) => setVendorFilter(e.target.value)}
                aria-label={isZh ? '按厂商筛选设备' : 'Filter devices by vendor'}
                className="min-h-9 max-w-full rounded-lg border border-gray-200 bg-gray-50 px-2.5 py-1.5 text-sm outline-none focus:border-cyan-400 focus-visible:ring-2 focus-visible:ring-cyan-500/30"
              >
                <option value="all">{isZh ? '全部厂商' : 'All Vendors'}</option>
                {vendors.map((v) => ( <option key={v} value={v}> {v} </option> ))}
              </select>
            )}
            <div className="flex-1" />
            <div className="flex flex-wrap items-center gap-2">
              <div role="group" aria-label={isZh ? '设备列表视图' : 'Device list view'} className="flex items-center bg-gray-100 rounded-lg p-0.5">
                <button
                  type="button"
                  onClick={() => setDeviceViewMode('grid')}
                  title={isZh ? '卡片视图' : 'Grid view'}
                  aria-label={isZh ? '卡片视图' : 'Grid view'}
                  aria-pressed={deviceViewMode === 'grid'}
                  className={`p-1.5 rounded-md transition-all ${
                    deviceViewMode === 'grid' ? 'bg-white text-gray-700 shadow-sm' : 'text-gray-400 hover:text-gray-500'
                  }`}
                >
                  <LayoutGrid size={13} />
                </button>
                <button
                  type="button"
                  onClick={() => setDeviceViewMode('list')}
                  title={isZh ? '列表视图' : 'List view'}
                  aria-label={isZh ? '列表视图' : 'List view'}
                  aria-pressed={deviceViewMode === 'list'}
                  className={`p-1.5 rounded-md transition-all ${
                    deviceViewMode === 'list' ? 'bg-white text-gray-700 shadow-sm' : 'text-gray-400 hover:text-gray-500'
                  }`}
                >
                  <List size={13} />
                </button>
              </div>
            </div>
          </div>
          {/* List display */}
          <div className="flex-1 min-h-0 overflow-auto">
            {devicePageError ? (
              <div role="alert" className="m-3 rounded-xl border border-rose-100 bg-rose-50 px-5 py-8 text-center text-sm text-rose-700">
                <p>{devicePageError}</p>
                <button type="button" onClick={onRetryDevicePage} className="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100">
                  <RefreshCw size={12} /> {isZh ? '重试' : 'Retry'}
                </button>
              </div>
            ) : devicePageLoading ? (
              <div role="status" className="flex h-full min-h-40 items-center justify-center gap-2 text-sm text-gray-400">
                <LoaderCircle size={16} className="animate-spin text-cyan-500" />
                {isZh ? '正在加载当前页设备…' : 'Loading this device page…'}
              </div>
            ) : deviceItems.length === 0 ? (
              <div className="flex h-full min-h-40 flex-col items-center justify-center text-gray-300">
                <Server size={32} strokeWidth={1} className="mb-3 opacity-50" />
                <p className="text-sm">{totalDevices === 0 ? (isZh ? '没有匹配的设备' : 'No matching devices') : (isZh ? '当前页暂无设备' : 'No devices on this page')}</p>
              </div>
            ) : deviceViewMode === 'grid' ? (
              <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-2.5">
                {deviceItems.map((device) => {
                  const isSelected = batchMode ? batchDeviceIds.includes(device.id) : selectedDevice?.id === device.id;
                  const vendor = getVendor(device);
                  const isOffline = device.status !== 'online';
                  return (
                    <motion.button
                      key={device.id}
                      initial={{ opacity: 0, scale: 0.95 }}
                      animate={{ opacity: 1, scale: 1 }}
                      disabled={isOffline}
                      aria-pressed={isSelected}
                      aria-label={isZh
                        ? `${isSelected ? '取消选择' : '选择'} ${device.hostname}，${device.ip_address}${isOffline ? '，离线设备不可选' : ''}`
                        : `${isSelected ? 'Deselect' : 'Select'} ${device.hostname}, ${device.ip_address}${isOffline ? ', offline device unavailable' : ''}`}
                      onClick={() => {
                        if (isOffline) return;
                        toggleDeviceSelection(device);
                      }}
                      className={`relative p-3 rounded-xl border-2 text-left transition-all group ${
                        isOffline
                          ? 'border-gray-100 bg-gray-50/60 opacity-50 cursor-not-allowed'
                          : isSelected
                          ? 'border-cyan-400 bg-cyan-50/60 shadow-md shadow-cyan-500/10 ring-1 ring-cyan-200'
                          : 'border-gray-100 bg-white hover:border-cyan-200 hover:shadow-md hover:-translate-y-0.5'
                      }`}
                    >
                      <div
                        className={`absolute top-2 right-2 w-4 h-4 rounded border-2 flex items-center justify-center transition-all ${
                          isOffline ? 'border-gray-200 bg-gray-100' : isSelected ? 'bg-cyan-500 border-cyan-500' : 'border-gray-200 bg-white'
                        }`}
                      >
                        {isSelected && <CheckCircle2 size={10} className="text-white" />}
                      </div>
                      <div className="flex items-center gap-2 mb-1.5">
                        <span
                          className={`w-2 h-2 rounded-full flex-shrink-0 ${
                            device.status === 'online' ? 'bg-emerald-500 shadow-sm shadow-emerald-500/50' : 'bg-gray-300'
                          }`}
                        />
                        <div className="flex-1 flex items-center justify-between min-w-0">
                          <span className="text-xs font-bold text-gray-800 truncate">{device.hostname}</span>
                          {getDeviceCategory(device) === 'server' ? (
                            <Terminal size={10} className="text-gray-400 ml-1" />
                          ) : (
                            <Cpu size={10} className="text-gray-400 ml-1" />
                          )}
                        </div>
                      </div>
                      <p className="text-[11px] font-mono text-gray-400 mb-1.5">{device.ip_address}</p>
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="text-[9px] font-bold px-1.5 py-0.5 rounded bg-gray-100 text-gray-500">{vendor}</span>
                        {device.role && <span className="text-[9px] px-1.5 py-0.5 rounded bg-gray-50 text-gray-400">{deviceRoleLabel(device.role, isZh ? 'zh' : 'en')}</span>}
                      </div>
                    </motion.button>
                  );
                })}
              </div>
            ) : isMobile ? (
              <MobileCardList className="px-0.5 pb-2">
                {deviceItems.map((device) => {
                  const isSelected = batchMode ? batchDeviceIds.includes(device.id) : selectedDevice?.id === device.id;
                  const vendor = getVendor(device);
                  const isOffline = device.status !== 'online';
                  return (
                    <MobileCard
                      key={device.id}
                      onClick={isOffline ? undefined : () => toggleDeviceSelection(device)}
                      className={isOffline ? 'opacity-50' : isSelected ? 'ring-2 ring-cyan-400 border-cyan-300' : ''}
                      title={
                        <span className="inline-flex items-center gap-2">
                          <input
                            type="checkbox"
                            disabled={isOffline}
                            checked={isSelected}
                            aria-label={isZh ? `选择 ${device.hostname}` : `Select ${device.hostname}`}
                            onChange={(e) => {
                              e.stopPropagation();
                              if (isOffline) return;
                              toggleDeviceSelection(device);
                            }}
                            onClick={(e) => e.stopPropagation()}
                            className="h-4 w-4 rounded accent-cyan-500 disabled:opacity-30"
                          />
                          <span>{device.hostname}</span>
                        </span>
                      }
                      subtitle={<span className="font-mono">{device.ip_address}</span>}
                      badge={
                        <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${device.status === 'online' ? 'bg-emerald-50 text-emerald-700' : 'bg-gray-100 text-gray-500'}`}>
                          <span className={`h-1.5 w-1.5 rounded-full ${device.status === 'online' ? 'bg-emerald-500' : 'bg-gray-300'}`} />
                          {device.status === 'online' ? (isZh ? '在线' : 'Online') : (isZh ? '离线' : 'Offline')}
                        </span>
                      }
                    >
                      <MobileCardField label={isZh ? '厂商' : 'Vendor'} value={vendor} />
                      <MobileCardField label={isZh ? '设备类别' : 'Device category'} value={deviceCategoryLabel(getDeviceCategory(device), isZh ? 'zh' : 'en')} />
                      <MobileCardField label={isZh ? '设备角色' : 'Device role'} value={device.role ? deviceRoleLabel(device.role, isZh ? 'zh' : 'en') : '—'} />
                      <MobileCardField label={isZh ? '站点' : 'Site'} value={device.site || '—'} />
                    </MobileCard>
                  );
                })}
              </MobileCardList>
            ) : (
              <div className={`${fillDeviceTableHeight ? 'quick-ops-device-table h-full' : ''} rounded-xl border border-gray-100 bg-white overflow-hidden`}>
                <DataTable unstyled exportConfig={{ filename: 'automation-device-selection', language: isZh ? 'zh' : 'en', disabled: totalDevices === 0, exportData: exportAllMatchingDevices }} className={`nx-data-table nx-data-table--compact text-left ${fillDeviceTableHeight ? 'h-full' : ''}`}>
                  <thead>
                    <tr className="border-b border-gray-100 bg-gray-50/60">
                      <th className="w-10 px-3 py-2">
                        <input
                          type="checkbox"
                          aria-label={isZh ? '选择本页所有在线设备' : 'Select all online devices on this page'}
                          checked={
                            deviceItems.filter((d) => d.status === 'online').length > 0 &&
                            deviceItems.filter((d) => d.status === 'online').every((d) => batchDeviceIds.includes(d.id))
                          }
                          onChange={() => {
                            if (!batchMode) onToggleBatchMode();
                            const onlineOnPage = deviceItems.filter((d) => d.status === 'online');
                            const allSelected = onlineOnPage.every((d) => batchDeviceIds.includes(d.id));
                            onlineOnPage.forEach((d) => {
                              if (allSelected) {
                                if (batchDeviceIds.includes(d.id)) onToggleBatchDevice(d.id);
                              } else {
                                if (!batchDeviceIds.includes(d.id)) {
                                  onRememberDevice(d);
                                  onToggleBatchDevice(d.id);
                                }
                              }
                            });
                          }}
                          title="Select all"
                          className="w-3.5 h-3.5 rounded accent-cyan-500"
                        />
                      </th>
                      <th className="px-3 py-2.5 text-xs font-semibold text-gray-500">{isZh ? '状态' : 'Status'}</th>
                      <th className="px-3 py-2.5 text-xs font-semibold text-gray-500">{isZh ? '主机名' : 'Hostname'}</th>
                      <th className="px-3 py-2.5 text-xs font-semibold text-gray-500">IP</th>
                      <th className="px-3 py-2.5 text-xs font-semibold text-gray-500">{isZh ? '厂商' : 'Vendor'}</th>
                      <th className="px-3 py-2.5 text-xs font-semibold text-gray-500">{isZh ? '设备类别' : 'Device category'}</th>
                      <th className="px-3 py-2.5 text-xs font-semibold text-gray-500">{isZh ? '设备角色' : 'Device role'}</th>
                      <th className="px-3 py-2.5 text-xs font-semibold text-gray-500">{isZh ? '站点' : 'Site'}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {deviceItems.map((device) => {
                      const isSelected = batchMode ? batchDeviceIds.includes(device.id) : selectedDevice?.id === device.id;
                      const vendor = getVendor(device);
                      const isOffline = device.status !== 'online';
                      return (
                        <tr
                          key={device.id}
                          onClick={() => {
                            if (isOffline) return;
                            toggleDeviceSelection(device);
                          }}
                          className={`border-b border-gray-50 transition-colors ${
                            isOffline ? 'opacity-40 cursor-not-allowed' : isSelected ? 'bg-cyan-50/70 hover:bg-cyan-50 cursor-pointer' : 'hover:bg-gray-50/80 cursor-pointer'
                          }`}
                        >
                          <td className="px-3 py-1.5">
                            <input
                              title="Select device"
                              aria-label={isZh ? `选择 ${device.hostname}` : `Select ${device.hostname}`}
                              type="checkbox"
                              disabled={isOffline}
                              checked={isSelected}
                              onChange={(e) => {
                                e.stopPropagation();
                                if (isOffline) return;
                                toggleDeviceSelection(device);
                              }}
                              onClick={(e) => e.stopPropagation()}
                              className="w-3.5 h-3.5 rounded accent-cyan-500 disabled:opacity-30"
                            />
                          </td>
                          <td className="px-3 py-1.5">
                            <span className={`flex items-center gap-1 text-xs font-medium ${device.status === 'online' ? 'text-emerald-700' : 'text-gray-500'}`}>
                              <span className={`w-1.5 h-1.5 rounded-full ${device.status === 'online' ? 'bg-emerald-500' : 'bg-gray-300'}`} />
                              {device.status === 'online' ? (isZh ? '在线' : 'Online') : (isZh ? '离线' : 'Offline')}
                            </span>
                          </td>
                          <td className="px-3 py-1.5 text-[13px] font-semibold text-gray-800">{device.hostname}</td>
                          <td className="px-3 py-1.5 text-xs font-mono text-gray-500">{device.ip_address}</td>
                          <td className="px-3 py-1.5"> <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-gray-100 text-gray-600">{vendor}</span> </td>
                          <td className="px-3 py-1.5">
                            <div className="flex items-center gap-1.5 text-[11px] text-gray-500">
                              {getDeviceCategory(device) === 'server' ? <Terminal size={12} /> : <Cpu size={12} />}
                              {deviceCategoryLabel(getDeviceCategory(device), isZh ? 'zh' : 'en')}
                            </div>
                          </td>
                          <td className="px-3 py-1.5 text-xs text-gray-600">{device.role ? deviceRoleLabel(device.role, isZh ? 'zh' : 'en') : '—'}</td>
                          <td className="px-3 py-1.5 text-xs font-medium text-cyan-700">{device.site || '—'}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </DataTable>
              </div>
            )}
          </div>
          {/* Pagination */}
          {totalDevices > DEVICE_PAGE_SIZE && (
            <div className="flex-shrink-0 px-1">
              <Pagination
                currentPage={devicePage}
                totalItems={totalDevices}
                onPageChange={setDevicePage}
                itemsPerPage={devicePageSize}
                onItemsPerPageChange={(size) => {
                  setDevicePageSize(size);
                  setDevicePage(1);
                }}
                language={language}
              />
            </div>
          )}
        </div>
      </div>
      {/* Bottom Sticky Action Bar */}
      <div className="flex-shrink-0 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-100 bg-white px-3 sm:px-4 pt-2.5 pb-[calc(0.625rem+var(--safe-bottom))] sm:py-2.5 shadow-sm">
        <div className="flex items-center gap-3">
          <span className="text-xs text-gray-500">
            {isZh ? `共 ${totalDevices} 台` : `${totalDevices} devices`}
            {statusFilter === 'all' && (
              <span className="ml-1.5 text-emerald-600 font-medium font-sans"> ({onlineDeviceCount} {isZh ? '在线' : 'online'}) </span>
            )}
          </span>
          {targetCount > 0 && (
            <>
              <button
                ref={selectedDevicesTriggerRef}
                type="button"
                onClick={() => showSelectedDrawer ? closeSelectedDrawer() : setShowSelectedDrawer(true)}
                aria-expanded={showSelectedDrawer}
                aria-controls="automation-selected-devices"
                className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-cyan-50 text-cyan-700 text-xs font-bold border border-cyan-100 shadow-sm hover:bg-cyan-100 transition-all cursor-pointer"
              >
                <CheckCircle2 size={12} />
                {isZh ? `已选 ${targetCount} 台` : `${targetCount} selected`}
                <ChevronDown size={10} className={`transition-transform ${showSelectedDrawer ? 'rotate-180' : ''}`} />
              </button>
              <button type="button" onClick={handleClearSelection} className="text-[11px] text-gray-400 hover:text-red-500 transition-colors font-semibold">
                {isZh ? '清空已选' : 'Clear All'}
              </button>
            </>
          )}
        </div>
        <div className="flex items-center gap-2">
          {targetCount > 0 ? (
            <>
              {onEnterScenarioStep && scenarioCount > 0 && (
                <button
                  type="button"
                  onClick={onEnterScenarioStep}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-1.5 text-xs font-bold text-slate-700 shadow-sm transition-all hover:border-cyan-300 hover:bg-cyan-50/50 hover:text-cyan-700"
                >
                  <Play size={12} />
                  {isZh ? '场景编排' : 'Playbook Scenarios'}
                </button>
              )}
              {onOpenQuickOps && (
                <button
                  type="button"
                  onClick={onOpenQuickOps}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-cyan-500 to-teal-500 px-4 py-1.5 text-xs font-bold text-white shadow-md shadow-cyan-500/20 transition-all hover:from-cyan-600 hover:to-teal-600 active:scale-[0.98]"
                >
                  <Zap size={13} />
                  {isZh ? `打开快捷操作 (${targetCount} 台)` : `Open Quick Ops (${targetCount})`}
                </button>
              )}
            </>
          ) : (
            <span className="text-[11px] text-gray-400 font-medium">
              {isZh ? '勾选 1 台或多台在线设备后即可批量快捷查询' : 'Select one or more online devices to run quick queries'}
            </span>
          )}
        </div>
      </div>
      {/* Selected Devices Drawer Overlay */}
      <AnimatePresence>
        {showSelectedDrawer && targetCount > 0 && (
          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 10 }}
            className="absolute bottom-16 left-4 right-4 z-40 bg-white rounded-xl border border-gray-200 shadow-xl max-h-[240px] overflow-hidden"
            id="automation-selected-devices"
            role="region"
            aria-labelledby="automation-selected-devices-title"
          >
            <div className="px-4 py-2.5 border-b border-gray-100 flex items-center justify-between bg-gray-50/50">
              <span id="automation-selected-devices-title" className="text-xs font-bold text-gray-600">{isZh ? `已选设备 (${targetCount})` : `Selected Devices (${targetCount})`}</span>
              <button type="button" title={isZh ? '关闭已选设备' : 'Close selected devices'} aria-label={isZh ? '关闭已选设备' : 'Close selected devices'} onClick={closeSelectedDrawer} className="p-1 rounded-lg hover:bg-gray-100 text-gray-400">
                <X size={12} />
              </button>
            </div>
            <div className="overflow-auto max-h-[190px] p-2">
              <div className="flex flex-wrap gap-1.5">
                {(batchMode ? batchDeviceIds : selectedDevice ? [selectedDevice.id] : []).map((deviceId) => {
                  const dev = devices.find((d) => d.id === deviceId);
                  if (!dev) return null;
                  return (
                    <span key={deviceId} className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-gray-50 border border-gray-100 text-xs group">
                      <span className={`w-1.5 h-1.5 rounded-full ${dev.status === 'online' ? 'bg-emerald-500' : 'bg-gray-300'}`} />
                      <span className="font-semibold text-gray-700">{dev.hostname}</span>
                      <span className="text-gray-400 font-mono text-[10px]">{dev.ip_address}</span>
                      <button type="button" title={isZh ? '移除设备' : 'Remove device'} aria-label={isZh ? `移除 ${dev.hostname}` : `Remove ${dev.hostname}`} onClick={() => { if (batchMode) onToggleBatchDevice(deviceId); else handleClearSelection(); }} className="text-gray-300 hover:text-red-500 transition-colors ml-0.5">
                        <X size={10} />
                      </button>
                    </span>
                  );
                })}
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
};

