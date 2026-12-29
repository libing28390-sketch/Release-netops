import { DataTable } from '../DataTable';
import React, { useState, useCallback } from 'react';
import { ChevronDown, ChevronUp, ChevronRight, Pencil, Trash2, Activity, WifiOff, Terminal } from 'lucide-react';
import type { Device, DeviceConnectionCheckSummary } from '../../types';
import type { TableExportData } from '../ui/TableExportMenu';
import { ActionIconButton, ActionIconGroup } from '../ui/ActionIconButton';
import { CHECK_BADGE, HEALTH_CFG, LIFECYCLE_CFG, STATUS_CFG, formatCheckTime } from './StatusBadge';
import DeviceRowExpand from './DeviceRowExpand';
import { getDevicePlatformAdaptation } from '../../utils/platformVersion';
import { deviceCategoryLabel, deviceRoleLabel } from '../../domain/deviceLabels';

import { TableActionCell, TableActionHeader } from '../ui/TableActionColumn';
import { DEFAULT_COLUMNS, rackDisplayName, type ColumnVisibility } from './deviceColumns';
import { useIsMobile } from '../../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../ui/MobileCardList';
export { DEFAULT_COLUMNS } from './deviceColumns';
export type { ColumnKey, ColumnVisibility } from './deviceColumns';
/* ─── Helpers ─── */
const vendorOf = (platform: string): string => {
  if (!platform) return 'Unknown';
  const p = platform.toLowerCase();
  if (p.includes('cisco')) return 'Cisco';
  if (p.includes('huawei') || p.includes('vrp')) return 'Huawei';
  if (p.includes('juniper') || p.includes('junos')) return 'Juniper';
  if (p.includes('arista')) return 'Arista';
  if (p.includes('fortinet')) return 'Fortinet';
  if (p.includes('h3c') || p.includes('comware')) return 'H3C';
  if (p.includes('ruijie')) return 'Ruijie';
  return platform.split('_')[0] || 'Other';
};

const platformBindingName = (device: Device, zh: boolean): string => { return getDevicePlatformAdaptation(device, zh ? 'zh' : 'en').label; };

const availabilityOf = (device: Device): 'online' | 'offline' | 'unknown' => {
  if (device.availability_status === 'online' || device.availability_status === 'offline') {
    return device.availability_status;
  }
  return device.status === 'online' || device.status === 'offline' ? device.status : 'unknown';
};

const UNKNOWN_AVAILABILITY_CFG = { dot: 'bg-slate-400', text: 'text-slate-500 dark:text-slate-400', labelZh: '未知', labelEn: 'Unknown', };

const COLLECTION_CFG: Record<string, { labelZh: string; labelEn: string; cls: string }> = {
  healthy: { labelZh: '正常', labelEn: 'Healthy', cls: 'text-emerald-700 dark:text-emerald-400' },
  partial: { labelZh: '部分完成', labelEn: 'Partial', cls: 'text-sky-700 dark:text-sky-400' },
  partial_failed: { labelZh: '部分异常', labelEn: 'Partial failure', cls: 'text-amber-700 dark:text-amber-400' },
  failed: { labelZh: '失败', labelEn: 'Failed', cls: 'text-red-600 dark:text-red-400' },
  stale: { labelZh: '已过期', labelEn: 'Stale', cls: 'text-amber-700 dark:text-amber-400' },
  not_configured: { labelZh: '未配置', labelEn: 'Not configured', cls: 'text-slate-500 dark:text-slate-400' },
  unknown: { labelZh: '未知', labelEn: 'Unknown', cls: 'text-slate-500 dark:text-slate-400' },
};

const formatCollectionTime = (value: string, language: string): string => {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return '—';
  return date.toLocaleString(language === 'zh' ? 'zh-CN' : 'en-US', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false, });
};

/* ─── SortHeader ─── */
const SortHeader: React.FC<{
  col: string;
  sortConfig: { key: string; direction: 'asc' | 'desc' } | null;
  onSort: (key: string) => void;
  children: React.ReactNode;
  className?: string;
}> = ({ col, sortConfig, onSort, children, className = '' }) => {
  const active = sortConfig?.key === col;
  return (
    <th
      className={`px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider cursor-pointer select-none transition-colors
        ${active ? 'text-blue-600 dark:text-blue-400' : 'text-gray-400 dark:text-zinc-400 hover:text-gray-600 dark:hover:text-zinc-200'} ${className}`}
      onClick={() => onSort(col)}
    >
      <span className="inline-flex items-center gap-0.5"> {children} {active && (sortConfig?.direction === 'asc' ? <ChevronUp size={10} /> : <ChevronDown size={10} /> )} </span>
    </th>
  );
};

/* ─── DeviceTable Props ─── */
interface DeviceTableProps {
  rows: Device[];
  loading: boolean;
  language: string;
  sortConfig: { key: string; direction: 'asc' | 'desc' } | null;
  onSort: (key: string) => void;
  selectedIds: string[];
  onSelectChange: React.Dispatch<React.SetStateAction<string[]>>;
  onShowDetails: (device: Device) => void;
  onEdit?: (device: Device) => void;
  onDelete?: (id: string) => void;
  onManage: (device: Device) => void;
  onTestConnection: (device: Device, mode?: 'quick' | 'deep') => void;
  deviceConnectionChecks: Record<string, DeviceConnectionCheckSummary>;
  connectionTestingDeviceId: string | null;
  columns: ColumnVisibility;
  exportData?: () => Promise<TableExportData>;
  exportDisabled?: boolean;
  hideHeaderExport?: boolean;
}

const DeviceTable: React.FC<DeviceTableProps> = ({
  rows, loading, language, sortConfig, onSort,
  selectedIds, onSelectChange,
  onShowDetails, onEdit, onDelete, onManage, onTestConnection,
  deviceConnectionChecks, connectionTestingDeviceId,
  columns, exportData, exportDisabled = false, hideHeaderExport = false,
}) => {
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const toggleExpand = useCallback((id: string) => { setExpandedIds(prev => { const next = new Set(prev); next.has(id) ? next.delete(id) : next.add(id); return next; }); }, []);
  const allChecked = rows.length > 0 && rows.every(d => selectedIds.includes(d.id));
  const someChecked = selectedIds.length > 0 && !allChecked;
  const handleSelectAll = (checked: boolean) => {
    if (checked) {
      const ids = rows.map(d => d.id);
      onSelectChange(prev => Array.from(new Set([...prev, ...ids])));
    } else {
      const ids = new Set(rows.map(d => d.id));
      onSelectChange(prev => prev.filter(id => !ids.has(id)));
    }
  };
  /* Calculate visible column count for colSpan */
  const visibleCount = 2 /* checkbox + expand */ + Object.values(columns).filter(Boolean).length;
  const hasExportableColumns = Object.entries(columns).some(([key, visible]) => key !== 'actions' && visible);
  const compactActions = hideHeaderExport && !onEdit && !onDelete;
  const actionMinWidth = compactActions ? 'min-w-[104px]' : hideHeaderExport ? 'min-w-[144px]' : 'min-w-[172px]';
  if (isMobile) {
    return (
      <div className="p-3 space-y-2.5">
        {loading && rows.length === 0 ? (
          <div className="py-12 text-center">
            <div className="mb-2 inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#00bceb]/30 border-t-[#00bceb]" />
            <p className="text-sm text-gray-400 dark:text-zinc-500">{zh ? '加载中…' : 'Loading devices...'}</p>
          </div>
        ) : rows.length === 0 ? (
          <div className="py-12 text-center">
            <WifiOff size={28} className="mx-auto mb-2 text-gray-300 dark:text-zinc-600" />
            <p className="text-sm text-gray-400 dark:text-zinc-500">{zh ? '没有匹配的设备' : 'No devices found for current filters.'}</p>
          </div>
        ) : (
          <>
            <div className="flex items-center justify-between px-1 text-xs text-gray-500 dark:text-zinc-400">
              <label className="flex min-h-9 cursor-pointer items-center gap-2">
                <input
                  type="checkbox"
                  title={zh ? '选择全部' : 'Select all'}
                  className="h-4 w-4 rounded border-black/20 text-[#00bceb] focus:ring-[#00bceb] dark:border-white/20"
                  checked={allChecked}
                  ref={(el) => { if (el) el.indeterminate = someChecked; }}
                  onChange={e => handleSelectAll(e.target.checked)}
                />
                <span>{zh ? '全选本页' : 'Select page'}</span>
              </label>
              <span className="font-mono tabular-nums">{rows.length}</span>
            </div>
            <MobileCardList>
              {rows.map(device => {
                const selected = selectedIds.includes(device.id);
                const expanded = expandedIds.has(device.id);
                const testing = connectionTestingDeviceId === device.id;
                const assetMetadata = device as Device & { asset_vendor?: string; asset_model?: string };
                const hardwareModel = String(device.model || assetMetadata.asset_model || '').trim();
                const vendorName = device.vendor || assetMetadata.asset_vendor || vendorOf(device.platform);
                const availability = availabilityOf(device);
                const statusConfig = availability === 'unknown' ? UNKNOWN_AVAILABILITY_CFG : STATUS_CFG[availability];
                const healthConfig = HEALTH_CFG[device.health_status || 'unknown'] || HEALTH_CFG.unknown;
                const lifecycleConfig = LIFECYCLE_CFG[device.lifecycle_status || 'staging'] || LIFECYCLE_CFG.staging;
                const siteLabel = device.site_name || device.site_code || device.datacenter || device.site || '—';
                const rackLabel = [rackDisplayName(device), device.rack_unit].filter(v => v && v !== '—').join(' · ');
                const alertCount = device.open_alert_count === undefined || device.open_alert_count === null ? null : Number(device.open_alert_count);
                const safeAlertCount = alertCount !== null && Number.isFinite(alertCount) ? Math.max(0, alertCount) : null;
                const connectionCheck = deviceConnectionChecks[device.id];
                const checkConfig = connectionCheck ? (CHECK_BADGE[connectionCheck.status] || CHECK_BADGE.fail) : null;
                return (
                  <MobileCard
                    key={device.id}
                    onClick={() => onShowDetails(device)}
                    className={selected ? 'border-[#00bceb]/50 ring-2 ring-[#00bceb]/20' : ''}
                    title={
                      <div className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          title={`Select ${device.hostname || device.ip_address}`}
                          className="h-4 w-4 shrink-0 rounded border-black/20 text-[#00bceb] focus:ring-[#00bceb] dark:border-white/20"
                          checked={selected}
                          onClick={e => e.stopPropagation()}
                          onChange={e => {
                            if (e.target.checked) onSelectChange(prev => [...prev, device.id]);
                            else onSelectChange(prev => prev.filter(id => id !== device.id));
                          }}
                        />
                        <span className="min-w-0 truncate">{device.hostname || (zh ? '未知' : 'Unknown')}</span>
                      </div>
                    }
                    subtitle={<span className="font-mono">{device.ip_address || '—'}</span>}
                    badge={
                      <span className={`inline-flex items-center gap-1.5 text-[11px] font-semibold ${statusConfig.text}`}>
                        <span className={`h-1.5 w-1.5 rounded-full ${statusConfig.dot}`} />
                        {zh ? statusConfig.labelZh : statusConfig.labelEn}
                      </span>
                    }
                    actions={
                      <div className="flex w-full items-center justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => toggleExpand(device.id)}
                          aria-expanded={expanded}
                          className="inline-flex min-h-9 items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium text-gray-500 hover:bg-black/5 dark:text-zinc-400 dark:hover:bg-white/5"
                        >
                          <ChevronRight size={13} className={`transition-transform duration-200 ${expanded ? 'rotate-90' : ''}`} />
                          {expanded ? (zh ? '收起' : 'Hide') : (zh ? '详情' : 'More')}
                        </button>
                        <ActionIconGroup label={zh ? '设备操作' : 'Device actions'}>
                          <ActionIconButton icon={Terminal} label={zh ? '管理 / 配置' : 'Manage / Config'} variant="accent" onClick={() => onManage(device)} />
                          <ActionIconButton
                            icon={Activity}
                            label={zh ? '连通性检测' : 'Check connectivity'}
                            variant="accent"
                            onClick={() => onTestConnection(device, 'quick')}
                            iconClassName={testing ? 'animate-pulse' : undefined}
                          />
                          {onEdit && <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => onEdit(device)} />}
                          {onDelete && <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => onDelete(device.id)} />}
                        </ActionIconGroup>
                      </div>
                    }
                  >
                    {device.asset_tag && <MobileCardField label={zh ? '资产编号' : 'Asset tag'} value={<span className="font-mono">{device.asset_tag}</span>} />}
                    <MobileCardField label={zh ? '角色' : 'Role'} value={deviceRoleLabel(device.role, zh ? 'zh' : 'en')} />
                    <MobileCardField label={zh ? '厂商 / 型号' : 'Vendor / Model'} value={`${vendorName} · ${hardwareModel || (zh ? '待核验' : 'Unverified')}`} />
                    <MobileCardField label={zh ? '站点' : 'Site'} value={rackLabel ? `${siteLabel} (${rackLabel})` : siteLabel} />
                    <MobileCardField
                      label={zh ? '健康 / 告警' : 'Health / Alerts'}
                      value={
                        <span className="inline-flex flex-wrap items-center justify-end gap-1.5">
                          <span className={healthConfig.text}>{zh ? healthConfig.labelZh : healthConfig.labelEn}</span>
                          {safeAlertCount !== null && <span>· {safeAlertCount}{zh ? ' 告警' : ' alerts'}</span>}
                        </span>
                      }
                    />
                    <MobileCardField label={zh ? '生命周期' : 'Lifecycle'} value={<span className={lifecycleConfig.text}>{zh ? lifecycleConfig.labelZh : lifecycleConfig.labelEn}</span>} />
                    {checkConfig && (
                      <MobileCardField
                        label={zh ? '连通性检查' : 'Connectivity'}
                        value={<span className={`inline-flex rounded border px-1.5 py-0.5 text-[10px] font-bold ${checkConfig.cls}`}>{zh ? checkConfig.zh : checkConfig.en}</span>}
                      />
                    )}
                    {(device.tags || []).length > 0 && (
                      <MobileCardField
                        label={zh ? '标签' : 'Tags'}
                        value={
                          <span className="inline-flex flex-wrap justify-end gap-1">
                            {(device.tags || []).slice(0, 3).map(tag => (
                              <span
                                key={tag.id}
                                className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold"
                                style={{ color: tag.color || '#2563eb', backgroundColor: `${tag.color || '#2563eb'}15` }}
                              >
                                {zh ? (tag.label_zh || tag.label) : tag.label}
                              </span>
                            ))}
                          </span>
                        }
                      />
                    )}
                    {expanded && (
                      <div className="mt-2 -mx-1 overflow-hidden rounded-lg border border-black/5 dark:border-white/10" onClick={e => e.stopPropagation()}>
                        <DeviceRowExpand device={device} language={language} deviceConnectionChecks={deviceConnectionChecks} />
                      </div>
                    )}
                  </MobileCard>
                );
              })}
            </MobileCardList>
          </>
        )}
      </div>
    );
  }
  return (
    <div className="overflow-x-auto">
      <DataTable unstyled exportConfig={hideHeaderExport || !exportData ? undefined : { filename: 'devices', language: zh ? 'zh' : 'en', disabled: exportDisabled || loading || !hasExportableColumns, exportData }} className="nx-data-table w-full min-w-[1260px] text-left">
        <thead>
          <tr className="bg-black/[.02] dark:bg-white/[.02] border-b border-black/5 dark:border-white/6">
            <th className="px-3 py-2.5 w-9">
              <input
                type="checkbox"
                title={zh ? '选择全部' : 'Select all'}
                className="rounded border-black/20 dark:border-white/20 text-[#00bceb] focus:ring-[#00bceb] focus:ring-offset-0"
                checked={allChecked}
                ref={(el) => { if (el) el.indeterminate = someChecked; }}
                onChange={e => handleSelectAll(e.target.checked)}
              />
            </th>
            <th className="px-1 py-2.5 w-6" />
            {columns.hostname && (
              <SortHeader col="hostname" sortConfig={sortConfig} onSort={onSort}> {zh ? '设备名称' : 'Device name'} </SortHeader>
            )}
            {columns.assetTag && <th className="px-3 py-3 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? '资产编号' : 'Asset tag'}</th>}
            {columns.managementIp && (
              <SortHeader col="ip_address" sortConfig={sortConfig} onSort={onSort}> {zh ? '管理 IP' : 'Management IP'} </SortHeader>
            )}
            {columns.category && <th className="px-3 py-3 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? '设备类别' : 'Device category'}</th>}
            {columns.role && (
              <SortHeader col="role" sortConfig={sortConfig} onSort={onSort}> {zh ? '设备角色' : 'Device role'} </SortHeader>
            )}
            {columns.connectionMethod && <th className="px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? '连接方式' : 'Connection method'}</th>}
            {columns.vendor && <th className="px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? '厂商' : 'Vendor'}</th>}
            {columns.model && (
              <SortHeader col="model" sortConfig={sortConfig} onSort={onSort}> {zh ? '型号' : 'Model'} </SortHeader>
            )}
            {columns.version && <th className="px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? '软件版本' : 'Software version'}</th>}
            {columns.adaptation && <th className="px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? '命令/解析适配' : 'Command/parser adaptation'}</th>}
            {columns.site && (
              <SortHeader col="site" sortConfig={sortConfig} onSort={onSort}> {zh ? '站点' : 'Site'} </SortHeader>
            )}
            {columns.rack && <th className="px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? '机柜' : 'Rack'}</th>}
            {columns.rackUnit && <th className="px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? 'U 位' : 'Rack unit'}</th>}
            {columns.tags && (
              <th className="px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400"> {zh ? '标签' : 'Tags'} </th>
            )}
            {columns.status && (
              <SortHeader col="status" sortConfig={sortConfig} onSort={onSort}>{zh ? '设备状态' : 'Device status'}</SortHeader>
            )}
            {columns.health && <th className="px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? '健康 / 告警 / 采集' : 'Health / alerts / collection'}</th>}
            {columns.lifecycle && <th className="px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? '生命周期' : 'Lifecycle'}</th>}
            {columns.checkStatus && <th className="px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? '连通性检查' : 'Connectivity check'}</th>}
            {columns.checkTime && <th className="px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400">{zh ? '检查时间' : 'Check time'}</th>}
            {columns.actions && (
              <TableActionHeader className={`sticky right-0 z-20 ${actionMinWidth} bg-gray-50 dark:bg-zinc-900 px-3 py-2.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 dark:text-zinc-400 text-right pr-4`}>
                {zh ? '操作' : 'Actions'}
              </TableActionHeader>
            )}
          </tr>
        </thead>
        <tbody>
          {rows.map(device => {
            const selected = selectedIds.includes(device.id);
            const expanded = expandedIds.has(device.id);
            const testing = connectionTestingDeviceId === device.id;
            const assetMetadata = device as Device & { asset_vendor?: string; asset_model?: string };
            const adaptationName = platformBindingName(device, zh) || (zh ? '待自动识别' : 'Awaiting detection');
            const hardwareModel = String(device.model || assetMetadata.asset_model || '').trim();
            const availability = availabilityOf(device);
            const statusConfig = availability === 'unknown' ? UNKNOWN_AVAILABILITY_CFG : STATUS_CFG[availability];
            const healthConfig = HEALTH_CFG[device.health_status || 'unknown'] || HEALTH_CFG.unknown;
            const lifecycleConfig = LIFECYCLE_CFG[device.lifecycle_status || 'staging'] || LIFECYCLE_CFG.staging;
            const collectionStatus = String(device.collection_status || 'unknown').toLowerCase();
            const collectionConfig = COLLECTION_CFG[collectionStatus] || COLLECTION_CFG.unknown;
            const alertCount = device.open_alert_count === undefined || device.open_alert_count === null ? null : Number(device.open_alert_count);
            const safeAlertCount = alertCount !== null && Number.isFinite(alertCount) ? Math.max(0, alertCount) : null;
            const collectionTime = device.collection_last_success_at ? formatCollectionTime(device.collection_last_success_at, language) : null;
            const siteLabel = device.site_name || device.site_code || device.datacenter || device.site || '—';
            const connectionCheck = deviceConnectionChecks[device.id];
            const checkConfig = connectionCheck ? (CHECK_BADGE[connectionCheck.status] || CHECK_BADGE.fail) : null;
            return (
              <React.Fragment key={device.id}>
                <tr
                  data-selected={selected || expanded || undefined}
                  aria-selected={selected || expanded}
                  onClick={() => onShowDetails(device)}
                  className={`border-b border-black/[.04] dark:border-white/[.04] transition-colors cursor-pointer group
                  hover:bg-black/[.02] dark:hover:bg-white/[.025]
                  ${selected ? 'bg-[#00bceb]/[.04] dark:bg-[#00bceb]/[.06]' : ''}
                  ${expanded ? 'bg-black/[.015] dark:bg-white/[.02]' : ''}`}>
                  {/* Checkbox */}
                  <td className="px-3 py-1.5" onClick={e => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      title={`Select ${device.hostname || device.ip_address}`}
                      className="rounded border-black/20 dark:border-white/20 text-[#00bceb] focus:ring-[#00bceb] focus:ring-offset-0"
                      checked={selected}
                      onChange={e => {
                        if (e.target.checked) onSelectChange(prev => [...prev, device.id]);
                        else onSelectChange(prev => prev.filter(id => id !== device.id));
                      }}
                    />
                  </td>
                  {/* Expand */}
                  <td className="px-1 py-1.5" onClick={e => e.stopPropagation()}>
                    <button onClick={() => toggleExpand(device.id)}
                      className="p-0.5 rounded text-gray-400 dark:text-zinc-500 hover:text-gray-700 dark:hover:text-zinc-200 transition-colors"
                      title={zh ? '展开详情' : 'Expand details'}>
                      <ChevronRight size={13} className={`transition-transform duration-200 ${expanded ? 'rotate-90' : ''}`} />
                    </button>
                  </td>
                  {columns.hostname && (
                    <td className="max-w-[220px] px-3 py-1.5 text-xs font-bold text-gray-900 dark:text-white group-hover:text-blue-600 dark:group-hover:text-blue-400">
                      <span className="block truncate" title={device.hostname || (zh ? '未知' : 'Unknown')}>{device.hostname || (zh ? '未知' : 'Unknown')}</span>
                      {!columns.managementIp && device.ip_address && device.hostname && device.hostname !== device.ip_address && (
                        <span className="block truncate font-mono text-[10px] font-normal text-gray-400 dark:text-zinc-500">{device.ip_address}</span>
                      )}
                    </td>
                  )}
                  {columns.assetTag && <td className="px-3 py-1.5 text-xs font-mono text-gray-700 dark:text-zinc-300">{device.asset_tag || '—'}</td>}
                  {columns.managementIp && <td className="whitespace-nowrap px-3 py-1.5 text-xs font-mono text-gray-700 dark:text-zinc-300">{device.ip_address || '—'}</td>}
                  {columns.category && <td className="px-3 py-1.5 text-xs text-gray-700 dark:text-zinc-300">{deviceCategoryLabel(device.device_category, zh ? 'zh' : 'en')}</td>}
                  {columns.role && <td className="max-w-[140px] px-3 py-1.5 text-xs text-gray-700 dark:text-zinc-300"><span className="block truncate" title={deviceRoleLabel(device.role, zh ? 'zh' : 'en')}>{deviceRoleLabel(device.role, zh ? 'zh' : 'en')}</span></td>}
                  {columns.connectionMethod && <td className="px-3 py-1.5 text-xs font-semibold uppercase text-gray-600 dark:text-zinc-300">{device.connection_method || '—'}</td>}
                  {columns.vendor && <td className="whitespace-nowrap px-3 py-1.5 text-xs text-gray-700 dark:text-zinc-300">{device.vendor || assetMetadata.asset_vendor || vendorOf(device.platform)}</td>}
                  {columns.model && <td className="max-w-[180px] px-3 py-1.5 text-xs text-gray-700 dark:text-zinc-300"><span className="block truncate" title={hardwareModel || (zh ? '硬件型号尚未核验' : 'Hardware model is unverified')}>{hardwareModel || (zh ? '待核验' : 'Unverified')}</span></td>}
                  {columns.version && <td className="px-3 py-1.5 text-xs font-mono text-gray-700 dark:text-zinc-300">{device.version || '—'}</td>}
                  {columns.adaptation && <td className="px-3 py-1.5 text-xs text-gray-700 dark:text-zinc-300" title={adaptationName}>{adaptationName}</td>}
                  {columns.site && (
                    <td className="max-w-[160px] px-3 py-1.5 text-xs font-medium text-gray-800 dark:text-zinc-200"><span className="block truncate" title={siteLabel}>{siteLabel}</span></td>
                  )}
                  {columns.rack && <td className="px-3 py-1.5 text-xs text-gray-700 dark:text-zinc-300">{rackDisplayName(device)}</td>}
                  {columns.rackUnit && <td className="px-3 py-1.5 text-xs text-gray-700 dark:text-zinc-300">{device.rack_unit || '—'}</td>}
                  {/* Tags */}
                  {columns.tags && (
                    <td className="px-3 py-1.5">
                      <div className="flex flex-wrap gap-1 max-w-[200px]">
                        {(device.tags || []).slice(0, 3).map(tag => (
                          <span
                            key={tag.id}
                            className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[9px] font-semibold whitespace-nowrap"
                            style={{ color: tag.color || '#2563eb', backgroundColor: `${tag.color || '#2563eb'}15` }}
                            title={tag.description || tag.code}
                          >
                            <span className="h-1 w-1 rounded-full flex-shrink-0" style={{ backgroundColor: tag.color || '#2563eb' }} />
                            <span className="truncate max-w-[60px]">{zh ? (tag.label_zh || tag.label) : tag.label}</span>
                          </span>
                        ))}
                        {(device.tags || []).length > 3 && (
                          <span className="text-[9px] font-mono text-gray-400 px-1"> +{(device.tags || []).length - 3} </span>
                        )}
                        {(device.tags || []).length === 0 && <span className="text-xs text-gray-400 dark:text-zinc-500">—</span>}
                      </div>
                    </td>
                  )}
                  {columns.status && <td className="whitespace-nowrap px-3 py-1.5 text-xs font-semibold"><span className={`inline-flex items-center gap-1.5 ${statusConfig.text}`}><span className={`h-1.5 w-1.5 rounded-full ${statusConfig.dot}`} />{zh ? statusConfig.labelZh : statusConfig.labelEn}</span></td>}
                  {columns.health && (
                    <td className="min-w-[190px] px-3 py-1.5 text-xs">
                      <div className="flex min-h-4 items-center gap-1.5 whitespace-nowrap">
                        <span className={`font-semibold ${healthConfig.text}`}>{zh ? healthConfig.labelZh : healthConfig.labelEn}</span>
                        {safeAlertCount !== null && (
                          <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${Number(device.critical_open_alerts || 0) > 0 ? 'bg-red-50 text-red-700 dark:bg-red-950/40 dark:text-red-300' : safeAlertCount > 0 ? 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300' : 'text-gray-400 dark:text-zinc-500'}`} title={Number(device.critical_open_alerts || 0) > 0 ? (zh ? `严重告警 ${device.critical_open_alerts} 条` : `${device.critical_open_alerts} critical alerts`) : undefined}>
                            {safeAlertCount}{zh ? ' 告警' : ' alerts'}
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 flex items-center gap-1.5 whitespace-nowrap text-[10px]" title={`${zh ? '最近成功采集' : 'Last successful collection'}: ${device.collection_last_success_at || (zh ? '暂无记录' : 'No record')}`}>
                        <span className={`font-medium ${collectionConfig.cls}`}>{zh ? `采集 ${collectionConfig.labelZh}` : `Collection ${collectionConfig.labelEn}`}</span>
                        <span className="text-gray-400 dark:text-zinc-500">{collectionTime || (zh ? '暂无成功时间' : 'No success time')}</span>
                      </div>
                    </td>
                  )}
                  {columns.lifecycle && <td className={`px-3 py-1.5 text-xs font-semibold ${lifecycleConfig.text}`}>{zh ? lifecycleConfig.labelZh : lifecycleConfig.labelEn}</td>}
                  {columns.checkStatus && <td className="px-3 py-1.5 text-xs">{checkConfig ? <span className={`inline-flex rounded border px-1.5 py-0.5 font-bold ${checkConfig.cls}`}>{zh ? checkConfig.zh : checkConfig.en}</span> : <span className="text-gray-400 dark:text-zinc-500">—</span>}</td>}
                  {columns.checkTime && <td className="px-3 py-1.5 text-xs text-gray-600 dark:text-zinc-400">{connectionCheck?.checked_at ? formatCheckTime(connectionCheck.checked_at, language) : '—'}</td>}
                  {/* Actions */}
                  {columns.actions && (
                    <td className={`sticky right-0 z-10 ${actionMinWidth} whitespace-nowrap bg-white px-2 py-1.5 text-right group-hover:bg-gray-50 group-data-[selected=true]:bg-cyan-50 dark:bg-zinc-900 dark:group-hover:bg-zinc-800 dark:group-data-[selected=true]:bg-cyan-950/30`} onClick={e => e.stopPropagation()}>
                      <ActionIconGroup label={zh ? '设备操作' : 'Device actions'}>
                        <ActionIconButton icon={Terminal} label={zh ? '管理 / 配置' : 'Manage / Config'} variant="accent" onClick={() => onManage(device)} />
                        <ActionIconButton
                          icon={Activity}
                          label={zh ? '连通性检测' : 'Check connectivity'}
                          variant="accent"
                          onClick={() => onTestConnection(device, 'quick')}
                          iconClassName={testing ? 'animate-pulse' : undefined}
                        />
                        {onEdit && (
                        <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => onEdit(device)} />
                        )}
                        {onDelete && (
                        <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => onDelete(device.id)} />
                        )}
                      </ActionIconGroup>
                    </td>
                  )}
                </tr>
                {expanded && (
                  <tr>
                    <td colSpan={visibleCount} className="p-0"> <DeviceRowExpand device={device} language={language} deviceConnectionChecks={deviceConnectionChecks} /> </td>
                  </tr>
                )}
              </React.Fragment>
            );
          })}
          {/* Empty state */}
          {!loading && rows.length === 0 && (
            <tr>
              <td colSpan={visibleCount} className="px-6 py-12 text-center">
                <WifiOff size={28} className="mx-auto mb-2 text-gray-300 dark:text-zinc-600" />
                <p className="text-sm text-gray-400 dark:text-zinc-500"> {zh ? '没有匹配的设备' : 'No devices found for current filters.'} </p>
              </td>
            </tr>
          )}
          {/* Loading state */}
          {loading && rows.length === 0 && (
            <tr>
              <td colSpan={visibleCount} className="px-6 py-12 text-center">
                <div className="inline-block w-5 h-5 border-2 border-[#00bceb]/30 border-t-[#00bceb] rounded-full animate-spin mb-2" />
                <p className="text-sm text-gray-400 dark:text-zinc-500"> {zh ? '加载中…' : 'Loading devices...'} </p>
              </td>
            </tr>
          )}
        </tbody>
      </DataTable>
    </div>
  );
};

export default DeviceTable;

