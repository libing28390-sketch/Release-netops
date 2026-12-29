import React, { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, ArrowLeft, ChevronDown, ChevronUp, EyeOff, Layers, Moon, Pencil, Sun } from 'lucide-react';
import {
  ODF_STYLES, OdfFrameSummary, OdfPortRecord, OdfTraySummary, PortAllocationDim, PortMonitorDim,
  classifyPortThreeDimState, formatUtilizationPct, getPortKey, getTrayAvailableCount,
  groupTrayPortsByModule, isMultimodeFiber, resolvePortState, sortOdfTraysForRackView,
} from './odfUtils';
import { useSystem } from '../../hooks/useSystem';

export interface OdfTrayPortMatrixProps {
  frameDetail: OdfFrameSummary;
  tray: OdfTraySummary | null;
  trays?: OdfTraySummary[];
  selectedPortId?: string | null;
  matrixTheme: 'light' | 'dark';
  onToggleTheme: () => void;
  onBackToOverview: () => void;
  onSelectTray: (trayNo: number) => void;
  onSelectPort: (port: OdfPortRecord) => void;
  onEditTray?: (tray: OdfTraySummary) => void;
  zh: boolean;
}

const ALLOCATION_STYLES: Record<PortAllocationDim, { zh: string; en: string; dot: string; bar: string; lightCell: string; darkCell: string }> = {
  occupied: {
    zh: '已占用', en: 'Occupied', dot: 'bg-sky-600/85', bar: 'bg-sky-600/70',
    lightCell: 'border-sky-200/90 bg-sky-50/75 text-slate-900 hover:border-sky-400 hover:bg-sky-50',
    darkCell: 'border-sky-500/40 bg-sky-500/15 text-slate-100 hover:border-sky-400/70 hover:bg-sky-500/22',
  },
  reserved: {
    zh: '预留', en: 'Reserved', dot: 'bg-amber-400/90', bar: 'bg-amber-400/80',
    lightCell: 'border-amber-200/90 bg-amber-50/75 text-slate-900 hover:border-amber-400 hover:bg-amber-50',
    darkCell: 'border-amber-500/40 bg-amber-500/15 text-amber-100 hover:border-amber-400/70 hover:bg-amber-500/22',
  },
  free: {
    zh: '空闲', en: 'Free', dot: 'bg-slate-300 dark:bg-slate-500', bar: 'bg-slate-200 dark:bg-slate-700',
    lightCell: 'border-slate-200/90 bg-white text-slate-700 hover:border-cyan-400 hover:bg-cyan-50/25',
    darkCell: 'border-slate-700/80 bg-slate-900/90 text-slate-200 hover:border-cyan-400/60 hover:bg-slate-800',
  },
};

const MONITOR_META: Record<PortMonitorDim, { zh: string; en: string; badge: string }> = {
  healthy: { zh: '实时监测正常', en: 'Telemetry Normal', badge: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300' },
  abnormal: { zh: '实时监测异常', en: 'Telemetry Abnormal', badge: 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300' },
  unmonitored: { zh: '未接入实时监测', en: 'Unmonitored', badge: 'border-slate-300/70 text-slate-500 dark:border-slate-700 dark:text-slate-400' },
};

const getPeerLine = (port: OdfPortRecord, zh: boolean) =>
  (port.z_endpoint_type === 'device'
    ? [port.z_device_name, port.z_interface_name]
    : [port.z_peer_label, port.z_odf_port_code]
  ).filter(Boolean).join(' · ') || (zh ? '未绑定对端' : 'No Z-end');

export const OdfTrayPortMatrix: React.FC<OdfTrayPortMatrixProps> = ({
  frameDetail, tray, trays, selectedPortId = null, matrixTheme,
  onToggleTheme, onBackToOverview, onSelectTray, onSelectPort, onEditTray, zh,
}) => {
  const { hasModule } = useSystem();
  const monitoringAllowed = hasModule('monitoring');
  const [activeTooltipPortKey, setActiveTooltipPortKey] = useState<string | null>(null);
  useEffect(() => { setActiveTooltipPortKey(null); }, [tray?.tray_no, frameDetail.id]);
  const isLight = matrixTheme === 'light';
  const orderedTrays = useMemo(() => sortOdfTraysForRackView(trays || frameDetail.trays), [trays, frameDetail.trays]);
  const currentTrayIndex = useMemo(() => (tray ? orderedTrays.findIndex(t => t.tray_no === tray.tray_no) : -1), [orderedTrays, tray]);
  const prevTray = currentTrayIndex > 0 ? orderedTrays[currentTrayIndex - 1] : null;
  const nextTray = currentTrayIndex >= 0 && currentTrayIndex < orderedTrays.length - 1 ? orderedTrays[currentTrayIndex + 1] : null;
  const moduleGroups = useMemo(() => groupTrayPortsByModule(tray?.ports || []), [tray?.ports]);
  if (!tray) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center text-xs" style={ODF_STYLES.muted}>
        <Layers size={26} className="opacity-45" />
        <div className="font-semibold" style={ODF_STYLES.heading}> {zh ? '当前配线架暂无可展示的熔配盘' : 'No splice tray selected'} </div>
        <button
          type="button"
          onClick={onBackToOverview}
          className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-slate-500/10"
          style={ODF_STYLES.borderedBody}
        >
          <ArrowLeft size={13} />
          {zh ? '返回整架总览' : 'Back to Overview'}
        </button>
      </div>
    );
  }
  const utilPct = formatUtilizationPct(tray.occupied_count, tray.port_count);
  const availableCount = getTrayAvailableCount(tray);
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-3 p-3 sm:p-4" data-odf-view="tray-matrix">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onBackToOverview}
            className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors hover:border-cyan-500/60 hover:bg-cyan-500/10"
            style={ODF_STYLES.borderedBody}
          >
            <ArrowLeft size={13} />
            {zh ? '返回整架总览' : 'Back to Overview'}
          </button>
          <h2 className="truncate text-sm font-bold" style={ODF_STYLES.heading}>
            {tray.tray_code}{tray.label ? ` · ${tray.label}` : ''}
          </h2>
          <span className={`rounded px-1.5 py-0.5 font-mono text-[11px] font-semibold ${
            isMultimodeFiber(tray.fiber_mode) ? 'bg-teal-500/15 text-teal-700 dark:text-teal-300' : 'bg-blue-500/12 text-blue-700 dark:text-blue-300'
          }`}>
            {tray.fiber_mode || 'OS2'} · {tray.connector_type || frameDetail.connector_type || 'LC/UPC'}
          </span>
          <span className="rounded-md border border-slate-300/70 bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
            {tray.occupied_count}/{tray.port_count} {zh ? '已用' : 'Used'} ({utilPct})
          </span>
          {tray.reserved_count > 0 && (
            <span className="rounded-md border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 font-mono text-[11px] font-semibold text-amber-700 dark:text-amber-300">
              {tray.reserved_count} {zh ? '预留' : 'Res'}
            </span>
          )}
          <span className="text-[11px]" style={ODF_STYLES.muted}>
            {zh ? `可分配 ${availableCount}` : `Free ${availableCount}`}
          </span>
          {tray.fault_count > 0 && (
            <span className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/10 px-2 py-0.5 text-[11px] font-semibold text-rose-600 dark:text-rose-300">
              <AlertTriangle size={11} />
              {tray.fault_count} {zh ? '故障' : 'Fault'}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {orderedTrays.length > 1 && (
            <div className="inline-flex items-center overflow-hidden rounded-lg border text-xs" style={ODF_STYLES.border}>
              <button
                type="button"
                disabled={!prevTray}
                onClick={() => prevTray && onSelectTray(prevTray.tray_no)}
                className="inline-flex items-center gap-0.5 px-2 py-1 transition-colors hover:bg-slate-500/10 disabled:cursor-not-allowed disabled:opacity-35"
                style={ODF_STYLES.body}
                title={prevTray ? (zh ? `切换至上一盘 ${prevTray.tray_code}` : `Previous tray ${prevTray.tray_code}`) : (zh ? '已是顶部盘位' : 'Top tray')}
                aria-label={zh ? '上一盘' : 'Previous tray'}
              >
                <ChevronUp size={13} />
                <span className="hidden sm:inline">{prevTray?.tray_code || '—'}</span>
              </button>
              <span className="border-x px-2 py-1 font-mono text-[11px] font-bold" style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)' }}>
                {tray.tray_code}
              </span>
              <button
                type="button"
                disabled={!nextTray}
                onClick={() => nextTray && onSelectTray(nextTray.tray_no)}
                className="inline-flex items-center gap-0.5 px-2 py-1 transition-colors hover:bg-slate-500/10 disabled:cursor-not-allowed disabled:opacity-35"
                style={ODF_STYLES.body}
                title={nextTray ? (zh ? `切换至下一盘 ${nextTray.tray_code}` : `Next tray ${nextTray.tray_code}`) : (zh ? '已是底部盘位' : 'Bottom tray')}
                aria-label={zh ? '下一盘' : 'Next tray'}
              >
                <span className="hidden sm:inline">{nextTray?.tray_code || '—'}</span>
                <ChevronDown size={13} />
              </button>
            </div>
          )}
          {onEditTray && (
            <button
              type="button"
              onClick={() => onEditTray(tray)}
              className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium hover:bg-slate-500/10"
              style={ODF_STYLES.borderedBody}
              title={zh ? '编辑熔配盘属性' : 'Edit tray metadata'}
            >
              <Pencil size={12} />
              <span className="hidden sm:inline">{zh ? '编辑盘位' : 'Edit'}</span>
            </button>
          )}
          <button
            type="button"
            onClick={onToggleTheme}
            className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors hover:bg-slate-500/10"
            style={ODF_STYLES.borderedBody}
            title={zh ? '切换浅色/深色配线面板' : 'Toggle Light/Dark panel theme'}
          >
            {isLight ? <Moon size={12} /> : <Sun size={12} />}
            {isLight ? (zh ? '深色面板' : 'Dark') : (zh ? '浅色面板' : 'Light')}
          </button>
        </div>
      </div>
      <div
        data-matrix-theme={matrixTheme}
        className={`rounded-2xl border p-3 sm:p-4 ${
          isLight ? 'border-slate-200 bg-slate-50/90 shadow-xs' : 'border-slate-700 bg-slate-950 shadow-inner'
        }`}
      >
        {moduleGroups.length === 0 ? (
          <div className={`flex flex-col items-center justify-center gap-1.5 py-10 text-xs ${isLight ? 'text-slate-500' : 'text-slate-400'}`}>
            <span>{zh ? '当前熔配盘暂无端口明细数据。' : 'No port records available for this tray.'}</span>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {moduleGroups.map(group => {
              const groupOccupied = group.ports.filter(p => classifyPortThreeDimState(p).allocation === 'occupied').length;
              const groupFaults = group.ports.filter(p => classifyPortThreeDimState(p).ops === 'fault').length;
              return (
                <div
                  key={`mod-${group.moduleIndex}`}
                  className={`rounded-xl border p-2.5 sm:p-3 ${isLight ? 'border-slate-200 bg-white' : 'border-slate-800 bg-slate-900/90'}`}
                >
                  <div className={`mb-2 flex items-center justify-between gap-2 font-mono text-[11px] ${isLight ? 'text-slate-600' : 'text-slate-300'}`}>
                    <span className="font-semibold">
                      {zh ? `模块盒 #${group.moduleIndex}` : `Cassette #${group.moduleIndex}`} ({String(group.startPortNo).padStart(2, '0')}–{String(group.endPortNo).padStart(2, '0')})
                    </span>
                    <div className="flex items-center gap-2 text-[10px]">
                      <span>{groupOccupied}/{group.ports.length} {zh ? '已用' : 'used'}</span>
                      {groupFaults > 0 && (
                        <span className="inline-flex items-center gap-0.5 font-semibold text-rose-500"> <AlertTriangle size={10} />{groupFaults} </span>
                      )}
                    </div>
                  </div>
                  <div className="grid grid-cols-3 gap-1.5 sm:grid-cols-6">
                    {group.ports.map((port, idx) => {
                      const rawState = classifyPortThreeDimState(port);
                      const state = monitoringAllowed ? rawState : { ...rawState, monitor: 'unmonitored' as const };
                      const resolved = resolvePortState(port);
                      const allocStyle = ALLOCATION_STYLES[state.allocation];
                      const monMeta = MONITOR_META[state.monitor];
                      const portKey = getPortKey(port, frameDetail.id, tray.tray_no);
                      const isSelected = Boolean(selectedPortId && (port.id === selectedPortId || portKey === selectedPortId));
                      const showTooltip = activeTooltipPortKey === portKey;
                      const colInRow = idx % 6;
                      const tipPos = `${group.moduleIndex <= 2 && idx < 6 ? 'top-full mt-2' : 'bottom-full mb-2'} ${
                        colInRow <= 1 ? 'left-0' : colInRow >= 4 ? 'right-0' : 'left-1/2 -translate-x-1/2'
                      }`;
                      const ariaSummary = [
                        port.port_code,
                        zh ? allocStyle.zh : allocStyle.en,
                        state.ops === 'fault' ? (zh ? '故障' : 'Fault') : (zh ? '正常' : 'Normal'),
                        zh ? monMeta.zh : monMeta.en,
                        port.a_device_name || '',
                        port.a_interface_name || '',
                      ].filter(Boolean).join(' · ');
                      return (
                        <div key={portKey} className="relative">
                          <button
                            type="button"
                            data-port-code={port.port_code}
                            data-port-no={port.port_no}
                            data-allocation={state.allocation}
                            data-ops={state.ops}
                            data-monitor={state.monitor}
                            aria-label={ariaSummary}
                            aria-pressed={isSelected}
                            onClick={() => onSelectPort(port)}
                            onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelectPort(port); } }}
                            onMouseEnter={() => setActiveTooltipPortKey(portKey)}
                            onMouseLeave={() => setActiveTooltipPortKey(prev => (prev === portKey ? null : prev))}
                            onFocus={() => setActiveTooltipPortKey(portKey)}
                            onBlur={() => setActiveTooltipPortKey(prev => (prev === portKey ? null : prev))}
                            className={`relative flex h-11 w-full flex-col items-center justify-between rounded-lg border px-1 py-1.5 transition-all focus:outline-none focus:ring-2 focus:ring-cyan-500/70 ${
                              isLight ? allocStyle.lightCell : allocStyle.darkCell
                            } ${state.ops === 'fault' ? 'border-rose-400/90 ring-1 ring-inset ring-rose-400/50 dark:border-rose-500/75 dark:ring-rose-500/40' : ''} ${
                              isSelected ? 'ring-2 ring-cyan-500 ring-offset-1 dark:ring-offset-slate-900' : ''
                            }`}
                          >
                            <div className="flex w-full items-center justify-between px-0.5">
                              <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${allocStyle.dot}`} />
                              {state.ops === 'fault' ? (
                                <span aria-hidden="true" className="inline-flex h-2.5 w-2.5 items-center justify-center rounded-full bg-rose-500/90 text-[8px] font-bold leading-none text-white">!</span>
                              ) : state.monitor === 'healthy' ? (
                                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                              ) : state.monitor === 'abnormal' ? (
                                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-amber-500" />
                              ) : (
                                <span className="h-1.5 w-1.5" aria-hidden="true" />
                              )}
                            </div>
                            <span className="whitespace-nowrap font-mono text-xs font-bold leading-none tracking-tight"> {String(port.port_no).padStart(2, '0')} </span>
                            <span aria-hidden="true" className={`h-0.5 w-4 rounded-full ${allocStyle.bar}`} />
                          </button>
                          {showTooltip && (
                            <div
                              role="tooltip"
                              className={`pointer-events-none absolute z-30 hidden w-64 max-w-[calc(100vw-2rem)] rounded-xl border p-2.5 text-left text-[11px] shadow-xl md:block ${tipPos}`}
                              style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="font-mono text-xs font-bold text-cyan-600 dark:text-cyan-400">{port.port_code}</span>
                                <span className="font-mono text-[10px]" style={ODF_STYLES.muted}>
                                  {port.fiber_type || tray.fiber_mode} · {port.connector_type || tray.connector_type}
                                </span>
                              </div>
                              <div className="mt-1.5 flex flex-wrap items-center gap-1">
                                <span className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-semibold" style={ODF_STYLES.border}>
                                  <span className={`h-1.5 w-1.5 rounded-full ${allocStyle.dot}`} />
                                  {zh ? allocStyle.zh : allocStyle.en}
                                </span>
                                <span className={`inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-[10px] font-semibold ${
                                  state.ops === 'fault'
                                    ? 'border-rose-500/50 bg-rose-500/15 text-rose-600 dark:text-rose-300'
                                    : 'border-slate-300/70 text-slate-500 dark:border-slate-700 dark:text-slate-400'
                                }`}>
                                  {state.ops === 'fault' && <AlertTriangle size={9} />}
                                  {state.ops === 'fault' ? (zh ? '运维：故障' : 'Ops: Fault') : (zh ? '运维：正常' : 'Ops: Normal')}
                                </span>
                                <span className={`inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-[10px] ${monMeta.badge}`}>
                                  {state.monitor === 'unmonitored' && <EyeOff size={9} />}
                                  {zh ? monMeta.zh : monMeta.en}
                                </span>
                              </div>
                              {state.ops === 'fault' && resolved.faultReason && (
                                <div className="mt-1.5 rounded bg-rose-500/10 px-1.5 py-1 text-[10px] text-rose-600 dark:text-rose-300">
                                  {zh ? '故障说明：' : 'Fault: '}{resolved.faultReason}
                                </div>
                              )}
                              <div className="mt-2 space-y-1 border-t pt-1.5 text-[11px]" style={ODF_STYLES.border}>
                                <div className="flex items-start justify-between gap-2">
                                  <span className="shrink-0 text-[10px]" style={ODF_STYLES.muted}>{zh ? 'A 端：' : 'A-End:'}</span>
                                  <span className="break-all text-right font-medium" style={ODF_STYLES.heading}>
                                    {port.a_device_name
                                      ? `${port.a_device_name}${port.a_interface_name ? ` · ${port.a_interface_name}` : ''}`
                                      : (zh ? '未绑定' : 'Unbound')}
                                  </span>
                                </div>
                                <div className="flex items-start justify-between gap-2">
                                  <span className="shrink-0 text-[10px]" style={ODF_STYLES.muted}>{zh ? 'Z 端：' : 'Z-End:'}</span>
                                  <span className="break-all text-right font-medium" style={ODF_STYLES.body}>{getPeerLine(port, zh)}</span>
                                </div>
                                {(port.cable_tag || port.circuit_id) && (
                                  <div className="flex items-center justify-between gap-2 font-mono text-[10px]" style={ODF_STYLES.muted}>
                                    <span>{port.cable_tag || '—'}</span>
                                    <span>{port.circuit_id || ''}</span>
                                  </div>
                                )}
                              </div>
                              <div className="mt-1.5 text-[10px]" style={ODF_STYLES.muted}> {zh ? '点击或按 Enter 打开详情抽屉' : 'Click or press Enter for details'} </div>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 rounded-lg border px-3 py-2 text-[11px]" style={ODF_STYLES.cardMuted}>
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-semibold" style={ODF_STYLES.heading}>{zh ? '分配：' : 'Allocation:'}</span>
          {(['free', 'occupied', 'reserved'] as const).map(dim => (
            <span key={dim} className="inline-flex items-center gap-1.5">
              <span className={`h-2 w-2 rounded-full ${ALLOCATION_STYLES[dim].dot}`} />
              {zh ? ALLOCATION_STYLES[dim].zh : ALLOCATION_STYLES[dim].en}
            </span>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5 font-medium text-rose-600 dark:text-rose-400">
            <span className="inline-flex h-3 w-3 items-center justify-center rounded-full bg-rose-500 text-[8px] font-bold text-white">!</span>
            {zh ? '故障标记（红框叠加，不覆盖占用）' : 'Fault Overlay (Independent)'}
          </span>
          <span className="inline-flex items-center gap-1"> <EyeOff size={12} className="text-slate-400" /> {zh ? '未接入实时监测（无源光纤）' : 'Unmonitored Passive Fiber'} </span>
        </div>
      </div>
    </div>
  );
};

