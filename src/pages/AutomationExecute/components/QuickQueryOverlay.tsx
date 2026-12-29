import React, { useState, useEffect, useMemo } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import { Terminal, X, Zap, RefreshCw, AlertCircle, ChevronDown, ShieldCheck, RotateCcw } from 'lucide-react';
import type { Device } from '../../../types';
import type {
  QuickOpsActionCapability,
  QuickOpsCapabilitiesData,
  QuickOpsPublishedCommand,
  QuickQueryRunOptions,
} from '../types';
import { useEscapeClose } from '../../../hooks/useEscapeClose';

interface QuickQueryOverlayProps {
  isZh: boolean;
  isOpen: boolean;
  onClose: () => void;
  targetDevices: Device[];
  handleClearSelection: () => void;
  capabilities: QuickOpsCapabilitiesData | null;
  capabilitiesLoading: boolean;
  capabilitiesError: string;
  onRefreshCapabilities: () => void;
  onReprobeCapabilities: (actionCode?: string) => void;
  reprobingActionCode?: string | null;
  savedQueries?: Array<{ icon?: string; label: string; labelEn?: string; cmds: string }>;
  quickQueryRunning: boolean;
  onRunQuickQuery: (
    label: string,
    commands: string,
    operationalCategory?: string,
    authRole?: string,
    options?: QuickQueryRunOptions,
  ) => void;
  hasTargets: boolean;
}

const GROUP_ORDER = ['net', 'route', 'sys'] as const;

export const QuickQueryOverlay: React.FC<QuickQueryOverlayProps> = ({
  isZh,
  isOpen,
  onClose,
  targetDevices,
  handleClearSelection,
  capabilities,
  capabilitiesLoading,
  capabilitiesError,
  onRefreshCapabilities,
  onReprobeCapabilities,
  reprobingActionCode,
  savedQueries = [],
  quickQueryRunning,
  onRunQuickQuery,
  hasTargets,
}) => {
  const visible = isOpen && hasTargets;
  useEscapeClose(visible, onClose);
  const [customCommand, setCustomCommand] = useState('');
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const [selectedPublished, setSelectedPublished] = useState<QuickOpsPublishedCommand | null>(null);
  const [unsupportedOpen, setUnsupportedOpen] = useState(false);

  const targetSignature = targetDevices.map((d) => `${d.id}:${d.platform || ''}`).join('|');

  useEffect(() => {
    if (visible) {
      setCustomCommand('');
      setSelectedPublished(null);
      setDropdownOpen(false);
      setUnsupportedOpen(false);
    }
  }, [visible, targetSignature]);

  const publishedCommands = useMemo(
    () => capabilities?.published_commands || [],
    [capabilities],
  );

  const filteredPublishedCommands = useMemo(() => {
    const q = customCommand.trim().toLowerCase();
    if (!q) return publishedCommands.slice(0, 12);
    return publishedCommands
      .filter(
        (item) =>
          item.command.toLowerCase().includes(q)
          || item.action_code.toLowerCase().includes(q)
          || item.name_zh.toLowerCase().includes(q)
          || item.name_en.toLowerCase().includes(q),
      )
      .slice(0, 12);
  }, [publishedCommands, customCommand]);

  const exactPublishedMatch = useMemo(() => {
    const q = customCommand.trim().toLowerCase();
    if (!q) return null;
    return publishedCommands.find((item) => item.command.trim().toLowerCase() === q) || null;
  }, [publishedCommands, customCommand]);

  const anyBoundDevice = useMemo(
    () => Boolean(capabilities?.devices?.some((d) => d.registry_bound)),
    [capabilities],
  );
  const customCommandBlocked = !customCommand.trim() || !exactPublishedMatch || capabilitiesLoading;

  const { groupedSupported, unsupportedActions } = useMemo(() => {
    const actions = capabilities?.actions || [];
    const grouped: Record<string, QuickOpsActionCapability[]> = { net: [], route: [], sys: [] };
    const unsupported: QuickOpsActionCapability[] = [];
    for (const action of actions) {
      if (action.support_status === 'none') {
        unsupported.push(action);
      } else {
        const g = grouped[action.group] ? action.group : 'sys';
        grouped[g].push(action);
      }
    }
    return { groupedSupported: grouped, unsupportedActions: unsupported };
  }, [capabilities]);

  const publishedByLowerCmd = useMemo(() => {
    const map = new Map<string, QuickOpsPublishedCommand>();
    publishedCommands.forEach((item) => {
      map.set(item.command.trim().toLowerCase(), item);
    });
    return map;
  }, [publishedCommands]);

  const compatibleSavedQueries = useMemo(() => {
    if (!Array.isArray(savedQueries) || savedQueries.length === 0) return [];
    return savedQueries
      .map((item) => {
        const matched = publishedByLowerCmd.get(String(item.cmds || '').trim().toLowerCase());
        return { ...item, matched };
      })
      .filter((item) => Boolean(item.matched));
  }, [savedQueries, publishedByLowerCmd]);

  const handleRunAction = (action: QuickOpsActionCapability) => {
    if (action.supported_device_ids.length === 0) return;
    const label = isZh ? action.label_zh : action.label_en;
    onRunQuickQuery(label, action.sample_command || '', action.operational_category, 'normal', {
      targetDeviceIds: action.supported_device_ids,
      skippedDevices: action.unsupported_devices.map((u) => ({
        device_id: u.device_id,
        hostname: u.hostname,
        reason: u.reason,
        source: u.source,
        runtime_detected: u.runtime_detected,
      })),
      actionCode: action.action_code,
      onComplete: ({ hasDeviceError }) => {
        if (hasDeviceError) {
          onRefreshCapabilities();
        }
      },
    });
  };

  const handleRunCustom = () => {
    if (capabilitiesLoading || quickQueryRunning) return;
    const cmd = customCommand.trim();
    if (!cmd) return;
    const matched = selectedPublished && selectedPublished.command.trim().toLowerCase() === cmd.toLowerCase()
      ? selectedPublished
      : exactPublishedMatch;
    if (!matched) {
      return;
    }
    const supportedSet = new Set(matched.supported_device_ids);
    const skipped = targetDevices
      .filter((d) => !supportedSet.has(d.id))
      .map((d) => ({
        device_id: d.id,
        hostname: d.hostname,
        ip_address: d.ip_address,
        platform: d.platform,
        reason: isZh ? '当前设备已发布版本未包含该命令' : 'Command not in device published release',
      }));
    onRunQuickQuery(
      isZh ? matched.name_zh : matched.name_en,
      matched.command,
      'custom_command',
      'normal',
      {
        targetDeviceIds: matched.supported_device_ids,
        skippedDevices: skipped,
        actionCode: matched.action_code,
        onComplete: ({ hasDeviceError }) => {
          if (hasDeviceError) onRefreshCapabilities();
        },
      },
    );
  };

  const getGroupMeta = (groupId: string) => {
    if (groupId === 'net') {
      return { label: isZh ? '基础网络查询' : 'Network', icon: '🌐', bg: 'bg-cyan-50', text: 'text-cyan-600', border: 'border-cyan-100' };
    }
    if (groupId === 'route') {
      return { label: isZh ? '路由协议分析' : 'Routing', icon: '🗺️', bg: 'bg-indigo-50', text: 'text-indigo-600', border: 'border-indigo-100' };
    }
    return { label: isZh ? '系统状态监控' : 'System', icon: '⚙️', bg: 'bg-slate-50', text: 'text-slate-600', border: 'border-slate-100' };
  };

  const formatUnsupportedTooltip = (action: QuickOpsActionCapability): string => {
    if (!action.unsupported_devices.length) return '';
    return action.unsupported_devices
      .map((u) => `${u.hostname}: ${u.reason}${u.error_snippet ? ` (${u.error_snippet})` : ''}`)
      .join('\n');
  };

  const runtimeCapCount = capabilities?.runtime_capability_count || 0;

  return (
    <AnimatePresence>
      {visible && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          className="fixed inset-0 z-[60] flex flex-col bg-slate-900/45 backdrop-blur-md p-0 sm:p-5"
        >
          <div className="flex-1 min-h-0 flex flex-col max-w-7xl mx-auto w-full h-[100dvh] sm:h-auto bg-slate-50 rounded-none sm:rounded-[1.75rem] shadow-[0_24px_80px_rgba(15,23,42,0.24)] border border-white/80 overflow-hidden">
            {/* Header */}
            <div className="flex-shrink-0 px-4 sm:px-6 pt-[calc(0.75rem+var(--safe-top))] pb-3 sm:py-4 bg-white border-b border-slate-200/80 flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-cyan-500 flex items-center justify-center shadow-md shadow-cyan-500/20">
                  <Terminal size={20} className="text-white" />
                </div>
                <div>
                  <h3 className="text-lg font-black text-slate-800 tracking-tight">
                    {isZh ? '确认目标并选择操作' : 'Confirm Targets & Execute'}
                  </h3>
                  <div className="flex flex-wrap items-center gap-2 mt-1">
                    <span className="flex h-2 w-2 rounded-full bg-emerald-500 animate-pulse" />
                    <p className="text-xs text-slate-500 font-medium">
                      {isZh
                        ? `已选中 ${targetDevices.length} 台设备 · 仅展示当前设备真实支持的动作`
                        : `${targetDevices.length} device(s) selected · Showing verified supported actions`}
                    </p>
                    {runtimeCapCount > 0 && (
                      <button
                        type="button"
                        disabled={Boolean(reprobingActionCode)}
                        onClick={() => onReprobeCapabilities()}
                        className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-[10px] font-bold text-amber-700 hover:bg-amber-100 disabled:opacity-50"
                      >
                        <RotateCcw size={10} className={reprobingActionCode === '__all__' ? 'animate-spin' : ''} />
                        {isZh
                          ? `已记忆 ${runtimeCapCount} 项运行时不支持 · 重新检测全部`
                          : `${runtimeCapCount} runtime-blocked · Re-probe all`}
                      </button>
                    )}
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={onRefreshCapabilities}
                  disabled={capabilitiesLoading}
                  title={isZh ? '刷新设备能力矩阵' : 'Refresh device capabilities'}
                  className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-white border border-slate-200 text-slate-500 hover:text-cyan-600 hover:border-cyan-200 transition-all font-bold text-xs shadow-sm disabled:opacity-40"
                >
                  <RefreshCw size={14} className={capabilitiesLoading ? 'animate-spin' : ''} />
                  {isZh ? '刷新能力' : 'Refresh'}
                </button>
                <button
                  type="button"
                  onClick={onClose}
                  className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white border border-slate-200 text-slate-600 hover:text-cyan-700 hover:border-cyan-200 hover:bg-cyan-50/40 transition-all font-bold text-xs shadow-sm"
                >
                  {isZh ? '返回选设备' : 'Back to Devices'}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    onClose();
                    handleClearSelection();
                  }}
                  className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-white border border-slate-200 text-slate-500 hover:text-red-500 hover:border-red-100 hover:bg-red-50 transition-all font-bold text-xs shadow-sm"
                >
                  <X size={15} />
                  {isZh ? '清空重选' : 'Clear'}
                </button>
              </div>
            </div>

            {/* Selected Devices Recap Bar */}
            <div className="flex-shrink-0 px-4 sm:px-6 py-3 bg-slate-50 border-b border-slate-200/80 overflow-hidden">
              <div className="flex gap-2 overflow-x-auto pb-0.5">
                {targetDevices.map((dev) => (
                  <div key={dev.id} className="flex shrink-0 items-center gap-2 px-3 py-1.5 rounded-lg bg-white border border-slate-200 shadow-sm">
                    <span className={`w-1.5 h-1.5 rounded-full ${dev.status === 'online' ? 'bg-emerald-500' : 'bg-slate-300'}`} />
                    <span className="text-xs font-bold text-slate-700">{dev.hostname}</span>
                    <span className="text-[10px] font-mono text-slate-400">{dev.ip_address}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* Published Read-Only Command Selector */}
            <div className="flex-shrink-0 px-4 sm:px-6 py-3 sm:py-4 bg-white border-b border-slate-200/80 flex flex-col sm:flex-row sm:items-end gap-3">
              <div className="flex-1">
                <div className="mb-2 flex flex-wrap items-end justify-between gap-2">
                  <div>
                    <label className="block text-xs font-bold uppercase tracking-wider text-slate-500">
                      {isZh ? '✏️ 已发布只读命令查询' : '✏️ Published Read-Only Command'}
                    </label>
                    <p className="mt-1 text-[10px] font-medium text-slate-400">
                      {isZh
                        ? '从当前设备已发布平台动作中选择或搜索只读指令；无 TextFSM 模板时自动启用通用表格解析（仅展示）'
                        : 'Pick from published read-only actions on selected devices; auto-table display fallback enabled'}
                    </p>
                  </div>
                  <span className="inline-flex items-center gap-1 rounded-full border border-cyan-100 bg-cyan-50 px-2.5 py-1 text-[10px] font-bold text-cyan-700">
                    <ShieldCheck size={11} />
                    {isZh ? `已发布只读命令：${publishedCommands.length} 条` : `Published actions: ${publishedCommands.length}`}
                  </span>
                </div>
                <div className="relative">
                  <input
                    type="text"
                    value={customCommand}
                    onFocus={() => setDropdownOpen(true)}
                    onBlur={() => window.setTimeout(() => setDropdownOpen(false), 160)}
                    onChange={(e) => {
                      setCustomCommand(e.target.value);
                      setSelectedPublished(null);
                      setDropdownOpen(true);
                    }}
                    placeholder={
                      publishedCommands[0]
                        ? (isZh ? `例如: ${publishedCommands[0].command}` : `e.g. ${publishedCommands[0].command}`)
                        : (isZh ? '搜索或选择当前设备已发布的只读命令…' : 'Search published read-only commands…')
                    }
                    className="netops-terminal-font w-full rounded-xl border border-slate-200 bg-slate-50 py-2.5 pl-4 pr-20 text-sm font-semibold text-slate-800 shadow-inner transition-all focus:border-cyan-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-cyan-500/20"
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        setDropdownOpen(false);
                        handleRunCustom();
                      }
                    }}
                  />
                  {customCommand && (
                    <button
                      type="button"
                      aria-label={isZh ? '清除命令' : 'Clear command'}
                      onClick={() => {
                        setSelectedPublished(null);
                        setCustomCommand('');
                      }}
                      className="absolute right-8 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-md text-slate-400 transition-colors hover:bg-slate-200 hover:text-slate-700"
                    >
                      <X size={13} />
                    </button>
                  )}
                  <div className="absolute right-3 top-1/2 -translate-y-1/2 text-xs font-bold text-slate-400 font-mono select-none">↵</div>
                  {dropdownOpen && filteredPublishedCommands.length > 0 && (
                    <div className="absolute left-0 right-0 top-full z-50 mt-2 overflow-hidden rounded-xl border border-cyan-100 bg-white shadow-2xl shadow-slate-900/15">
                      <div className="max-h-64 overflow-auto py-1">
                        {filteredPublishedCommands.map((item) => (
                          <button
                            key={`${item.action_code}:${item.command}`}
                            type="button"
                            onMouseDown={(event) => event.preventDefault()}
                            onClick={() => {
                              setCustomCommand(item.command);
                              setSelectedPublished(item);
                              setDropdownOpen(false);
                            }}
                            className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left hover:bg-cyan-50"
                          >
                            <span className="min-w-0">
                              <span className="netops-terminal-font block truncate text-xs font-bold text-slate-700">{item.command}</span>
                              <span className="mt-0.5 block truncate text-[10px] text-slate-400">
                                {isZh ? item.name_zh : item.name_en} · {item.action_code}
                              </span>
                            </span>
                            <span
                              className={`flex-shrink-0 rounded-md px-1.5 py-0.5 text-[10px] font-bold ${
                                item.supported_count === item.total_count
                                  ? 'bg-emerald-50 text-emerald-700'
                                  : 'bg-amber-50 text-amber-700'
                              }`}
                            >
                              {item.supported_count}/{item.total_count}
                            </span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
                {customCommand.trim() && !exactPublishedMatch && !capabilitiesLoading && (
                  <p className="mt-1.5 flex items-center gap-1.5 text-[11px] font-medium text-amber-600">
                    <AlertCircle size={12} />
                    {!anyBoundDevice
                      ? (isZh
                          ? '当前设备尚未绑定已发布平台 Profile，后端仅允许执行已发布只读动作（直接运行将返回 403）。'
                          : 'Selected devices are not bound to a published platform Profile; /parsed-command requires a published read-only action (403).')
                      : publishedCommands.length === 0
                      ? (isZh
                          ? '当前设备已发布版本暂无可用只读命令，无法通过自定义命令执行（403）。'
                          : 'No published read-only commands are available on the selected devices (403).')
                      : (isZh
                          ? '该命令不在当前设备已发布平台动作白名单中，绑定设备将拒绝执行（403）。请从下拉列表选择已发布命令。'
                          : 'This command is not in the published platform release allowlist and will be rejected (403).')}
                  </p>
                )}
              </div>
              <div className="flex-shrink-0 sm:self-end">
                <button
                  type="button"
                  disabled={quickQueryRunning || customCommandBlocked}
                  onClick={handleRunCustom}
                  className="w-full sm:w-auto px-5 py-2.5 rounded-xl bg-gradient-to-r from-cyan-500 to-blue-500 hover:from-cyan-600 hover:to-blue-600 text-white font-bold text-sm shadow-md shadow-cyan-500/10 hover:shadow-cyan-500/20 active:scale-[0.98] transition-all disabled:opacity-40 flex items-center justify-center gap-2"
                >
                  <Zap size={15} />
                  {isZh ? '执行查询' : 'Run Query'}
                </button>
              </div>
            </div>

            {/* Dynamic Capability Action Grid */}
            <div className="flex-1 min-h-0 overflow-auto p-4 sm:p-6 custom-scrollbar">
              {capabilitiesLoading ? (
                <div className="flex h-48 items-center justify-center gap-2 text-sm text-slate-400">
                  <RefreshCw size={16} className="animate-spin text-cyan-500" />
                  {isZh ? '正在检测所选设备的真实支持能力…' : 'Evaluating device capabilities…'}
                </div>
              ) : capabilitiesError && !capabilities ? (
                <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-5 py-6 text-center text-sm text-rose-700">
                  <p>{capabilitiesError}</p>
                  <button
                    type="button"
                    onClick={onRefreshCapabilities}
                    className="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-xs font-bold text-rose-700 hover:bg-rose-100"
                  >
                    <RefreshCw size={12} /> {isZh ? '重试加载能力' : 'Retry'}
                  </button>
                </div>
              ) : (
                <div className="space-y-6">
                  {GROUP_ORDER.map((groupId) => {
                    const items = groupedSupported[groupId] || [];
                    if (items.length === 0) return null;
                    const groupMeta = getGroupMeta(groupId);
                    return (
                      <div key={groupId} className="space-y-3">
                        <div className="flex items-center gap-3">
                          <span className={`text-sm font-black uppercase tracking-[0.2em] ${groupMeta.text}`}>
                            {groupMeta.icon} {groupMeta.label}
                          </span>
                          <div className="h-px flex-1 bg-slate-200/70" />
                        </div>
                        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3">
                          {items.map((action) => {
                            const isPartial = action.support_status === 'partial';
                            const tooltip = isPartial
                              ? (isZh
                                  ? `部分支持 (${action.supported_count}/${action.total_count})，点击仅对支持设备下发。\n不支持设备：\n${formatUnsupportedTooltip(action)}`
                                  : `Partial (${action.supported_count}/${action.total_count}); unsupported devices will be skipped.\n${formatUnsupportedTooltip(action)}`)
                              : (action.sample_command || action.action_code);
                            return (
                              <button
                                key={action.operational_category}
                                type="button"
                                disabled={quickQueryRunning}
                                title={tooltip}
                                onClick={() => handleRunAction(action)}
                                className={`group relative flex items-center gap-3 p-3 rounded-xl border bg-white hover:shadow-lg hover:-translate-y-0.5 transition-all duration-200 disabled:opacity-40 ${
                                  isPartial
                                    ? 'border-amber-200/90 hover:border-amber-400 hover:shadow-amber-500/10'
                                    : 'border-slate-200/80 hover:border-cyan-400 hover:shadow-cyan-500/10'
                                }`}
                              >
                                <div
                                  className={`w-10 h-10 rounded-lg ${groupMeta.bg} ${groupMeta.border} border flex items-center justify-center text-xl group-hover:scale-105 transition-transform flex-shrink-0`}
                                >
                                  {action.icon}
                                </div>
                                <div className="min-w-0 flex-1 text-left">
                                  <div className="flex items-center justify-between gap-1">
                                    <p className="truncate text-[13px] font-black text-slate-700 group-hover:text-cyan-700 transition-colors">
                                      {isZh ? action.label_zh : action.label_en}
                                    </p>
                                  </div>
                                  <div className="mt-1 flex items-center gap-1.5 flex-wrap">
                                    <span className="text-[10px] text-slate-400 font-bold font-mono uppercase tracking-wider">
                                      {action.channel === 'snmp' ? 'SNMP' : action.operational_category}
                                    </span>
                                    {isPartial && (
                                      <span className="rounded-full bg-amber-50 border border-amber-200 px-1.5 py-0.5 text-[9px] font-bold text-amber-700">
                                        {isZh
                                          ? `${action.supported_count}/${action.total_count} 台支持`
                                          : `${action.supported_count}/${action.total_count}`}
                                      </span>
                                    )}
                                  </div>
                                </div>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })}

                  {/* Compatible user favorites */}
                  {compatibleSavedQueries.length > 0 && (
                    <div className="space-y-3">
                      <div className="flex items-center gap-3">
                        <span className="text-sm font-black uppercase tracking-[0.2em] text-amber-600">
                          ⭐ {isZh ? '个人常用收藏' : 'Favorites'}
                        </span>
                        <div className="h-px flex-1 bg-slate-200/70" />
                      </div>
                      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3">
                        {compatibleSavedQueries.map((fav, idx) => (
                          <button
                            key={`${fav.label}-${idx}`}
                            type="button"
                            disabled={quickQueryRunning}
                            onClick={() => {
                              const matched = fav.matched!;
                              const supportedSet = new Set(matched.supported_device_ids);
                              const skipped = targetDevices
                                .filter((d) => !supportedSet.has(d.id))
                                .map((d) => ({
                                  device_id: d.id,
                                  hostname: d.hostname,
                                  ip_address: d.ip_address,
                                  platform: d.platform,
                                  reason: isZh ? '当前设备已发布版本未包含该命令' : 'Command not in device published release',
                                }));
                              onRunQuickQuery(isZh ? fav.label : (fav.labelEn || fav.label), matched.command, 'custom_command', 'normal', {
                                targetDeviceIds: matched.supported_device_ids,
                                skippedDevices: skipped,
                                actionCode: matched.action_code,
                                onComplete: ({ hasDeviceError }) => {
                                  if (hasDeviceError) onRefreshCapabilities();
                                },
                              });
                            }}
                            className="group relative flex items-center gap-3 p-3 rounded-xl border border-amber-200/70 bg-white hover:border-amber-400 hover:shadow-md transition-all disabled:opacity-40"
                          >
                            <div className="w-10 h-10 rounded-lg bg-amber-50 border border-amber-100 flex items-center justify-center text-xl flex-shrink-0">
                              {fav.icon || '⭐'}
                            </div>
                            <div className="min-w-0 text-left">
                              <p className="truncate text-[13px] font-black text-slate-700">{isZh ? fav.label : (fav.labelEn || fav.label)}</p>
                              <p className="truncate text-[10px] text-slate-400 font-mono">{fav.cmds}</p>
                            </div>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Empty state when all actions unsupported (e.g. only servers selected) */}
                  {GROUP_ORDER.every((g) => (groupedSupported[g] || []).length === 0) && (
                    <div className="rounded-2xl border border-dashed border-slate-200 bg-white px-6 py-10 text-center">
                      <p className="text-sm font-bold text-slate-600">
                        {isZh ? '当前所选设备没有可用的网络快捷操作' : 'No supported network quick operations for the selected devices'}
                      </p>
                      <p className="mt-1 text-xs text-slate-400">
                        {isZh ? '可展开下方列表查看具体不支持原因，或返回重新选择在线网络设备。' : 'Expand the unsupported list below for exact reasons, or return to select network devices.'}
                      </p>
                    </div>
                  )}

                  {/* Collapsed Unsupported Section */}
                  {unsupportedActions.length > 0 && (
                    <div className="rounded-2xl border border-slate-200/80 bg-white/80 overflow-hidden">
                      <button
                        type="button"
                        onClick={() => setUnsupportedOpen((v) => !v)}
                        aria-expanded={unsupportedOpen}
                        className="flex w-full items-center justify-between px-4 py-3 text-left text-xs font-bold text-slate-500 hover:bg-slate-50"
                      >
                        <span>
                          {isZh
                            ? `当前设备不支持（${unsupportedActions.length} 项）`
                            : `Unsupported on selected devices (${unsupportedActions.length})`}
                        </span>
                        <ChevronDown size={14} className={`transition-transform ${unsupportedOpen ? 'rotate-180' : ''}`} />
                      </button>
                      {unsupportedOpen && (
                        <div className="border-t border-slate-100 p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                          {unsupportedActions.map((action) => {
                            const uniqueReasons = Array.from(new Set(action.unsupported_devices.map((u) => u.reason)));
                            return (
                              <div
                                key={action.operational_category}
                                title={formatUnsupportedTooltip(action)}
                                className="flex items-start justify-between gap-2 rounded-xl border border-slate-100 bg-slate-50/70 px-3 py-2.5"
                              >
                                <div className="min-w-0">
                                  <div className="flex items-center gap-1.5">
                                    <span className="text-sm opacity-60">{action.icon}</span>
                                    <span className="text-xs font-bold text-slate-600 truncate">
                                      {isZh ? action.label_zh : action.label_en}
                                    </span>
                                    {action.runtime_detected && (
                                      <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[9px] font-bold text-amber-700">
                                        {isZh ? '运行时学习' : 'Runtime'}
                                      </span>
                                    )}
                                  </div>
                                  <p className="mt-1 text-[11px] text-slate-400 break-words">
                                    {uniqueReasons.join('；') || (isZh ? '当前设备不支持' : 'Unsupported')}
                                  </p>
                                </div>
                                {action.runtime_detected && (
                                  <button
                                    type="button"
                                    disabled={reprobingActionCode === action.action_code}
                                    onClick={() => onReprobeCapabilities(action.action_code)}
                                    className="shrink-0 rounded-lg border border-cyan-200 bg-white px-2 py-1 text-[10px] font-bold text-cyan-700 hover:bg-cyan-50 disabled:opacity-40"
                                  >
                                    {reprobingActionCode === action.action_code
                                      ? (isZh ? '重置中…' : 'Resetting…')
                                      : (isZh ? '重新检测' : 'Re-probe')}
                                  </button>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Footer */}
            <div className="flex-shrink-0 px-4 sm:px-6 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:py-3 bg-white text-[11px] text-slate-400 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200/80">
              <div className="flex items-center gap-2">
                <Zap size={12} className="text-amber-400" />
                {isZh
                  ? '部分支持的动作会自动跳过不支持的设备，批量并发上限为 5 台。'
                  : 'Partially supported actions automatically skip unsupported devices (max concurrency: 5).'}
              </div>
              <span className="text-[10px] text-slate-300 font-mono">ESC {isZh ? '返回设备列表' : 'to return'}</span>
            </div>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
};
