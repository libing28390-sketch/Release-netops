import React, { useMemo, useState } from 'react';
import { AlertTriangle, Cable, ChevronRight, EyeOff, Layers, Pencil, RefreshCw } from 'lucide-react';
import {
  ODF_STYLES,
  OdfFrameSummary,
  OdfPortRecord,
  OdfTraySummary,
  PortAllocationDim,
  PortMonitorDim,
  PortThreeDimState,
  classifyPortThreeDimState,
  formatUtilizationPct,
  getFrameAvailableCores,
  getPortKey,
  inferModuleSize,
  isMultimodeFiber,
  isTrayActive,
  sortOdfTraysForRackView,
} from './odfUtils';
import { useSystem } from '../../hooks/useSystem';

export interface OdfFrameOverviewProps {
  frameDetail: OdfFrameSummary | null;
  loading?: boolean;
  selectedTrayNo?: number | null;
  selectedPortId?: string | null;
  onSelectTray: (trayNo: number) => void;
  onSelectTrayPort: (trayNo: number, port: OdfPortRecord) => void;
  onEditTray?: (tray: OdfTraySummary) => void;
  zh: boolean;
}

interface OverviewSlot { slotNo: number; port: OdfPortRecord | null; state: PortThreeDimState;}

const ALLOC_LABELS: Record<PortAllocationDim, [string, string, string]> = {
  occupied: ['已占用', 'Occupied', 'bg-sky-600/80 hover:bg-sky-600 dark:bg-sky-500/75 dark:hover:bg-sky-400'],
  reserved: ['预留', 'Reserved', 'bg-amber-400/85 hover:bg-amber-400 dark:bg-amber-400/75 dark:hover:bg-amber-400'],
  free: ['空闲', 'Free', 'bg-slate-100 ring-1 ring-inset ring-slate-200/90 hover:bg-slate-200/90 dark:bg-slate-800/80 dark:ring-slate-700/70 dark:hover:bg-slate-700'],
};

const MONITOR_LABELS: Record<PortMonitorDim, [string, string]> = {
  unmonitored: ['未接入实时监测', 'Unmonitored'],
  healthy: ['监测正常', 'Telemetry OK'],
  abnormal: ['监测异常', 'Telemetry Abnormal'],
};

const LEGEND_ITEMS: Array<[string, string, string]> = [
  ['空闲', 'Free', 'bg-slate-100 ring-1 ring-inset ring-slate-300/90 dark:bg-slate-800 dark:ring-slate-700'],
  ['已占用', 'Occupied', 'bg-sky-600/80 dark:bg-sky-500/75'],
  ['预留', 'Reserved', 'bg-amber-400/85 dark:bg-amber-400/75'],
];

const FAULT_CORNER_STYLE: React.CSSProperties = {
  clipPath: 'polygon(100% 0, 100% 56%, 44% 0)',
};

function buildTrayOverviewSlots(tray: OdfTraySummary): OverviewSlot[] {
  const byNo = new Map<number, OdfPortRecord>();
  let maxPortNo = Number(tray.port_count || 0);
  for (const p of tray.ports || []) {
    byNo.set(p.port_no, p);
    if (p.port_no > maxPortNo) maxPortNo = p.port_no;
  }
  const slots: OverviewSlot[] = [];
  for (let n = 1; n <= maxPortNo; n += 1) {
    const port = byNo.get(n) || null;
    slots.push({ slotNo: n, port, state: port ? classifyPortThreeDimState(port) : { allocation: 'free', ops: 'normal', monitor: 'unmonitored' }, });
  }
  return slots;
}

function formatSlotTitle(tray: OdfTraySummary, slot: OverviewSlot, zh: boolean): string {
  const code = slot.port?.port_code || `${tray.tray_code}-${String(slot.slotNo).padStart(2, '0')}`;
  const alloc = ALLOC_LABELS[slot.state.allocation][zh ? 0 : 1];
  const ops = slot.state.ops === 'fault'
    ? (zh ? `故障${slot.port?.fault_reason ? `(${slot.port.fault_reason})` : ''}` : `Fault${slot.port?.fault_reason ? ` (${slot.port.fault_reason})` : ''}`)
    : (zh ? '正常' : 'Normal');
  const mon = MONITOR_LABELS[slot.state.monitor][zh ? 0 : 1];
  const peer = slot.port?.a_device_name
    ? ` · ${slot.port.a_device_name}${slot.port.a_interface_name ? ` ${slot.port.a_interface_name}` : ''}`
    : '';
  return `${code} [${alloc} / ${ops} / ${mon}]${peer}`;
}

export const OdfFrameOverview: React.FC<OdfFrameOverviewProps> = ({
  frameDetail, loading = false, selectedTrayNo = null, selectedPortId = null,
  onSelectTray, onSelectTrayPort, onEditTray, zh,
}) => {
  const { hasModule } = useSystem();
  const monitoringAllowed = hasModule('monitoring');
  const [sortMode, setSortMode] = useState<'usage' | 'position'>('usage');
  const [onlyActiveTrays, setOnlyActiveTrays] = useState(true);
  const physicalTrays = useMemo(() => sortOdfTraysForRackView(frameDetail?.trays), [frameDetail?.trays]);
  const activeTrayCount = useMemo(() => physicalTrays.filter(isTrayActive).length, [physicalTrays]);
  const emptyTrayCount = physicalTrays.length - activeTrayCount;
  const effectiveOnlyActive = onlyActiveTrays && activeTrayCount > 0;
  const sortedTrays = useMemo(() => {
    const base = effectiveOnlyActive ? physicalTrays.filter(isTrayActive) : physicalTrays;
    if (sortMode === 'position') return base;
    return [...base].sort((a, b) => {
      const rateA = a.port_count > 0 ? ((a.occupied_count || 0) + (a.reserved_count || 0)) / a.port_count : 0;
      const rateB = b.port_count > 0 ? ((b.occupied_count || 0) + (b.reserved_count || 0)) / b.port_count : 0;
      if (Math.abs(rateB - rateA) > 1e-6) return rateB - rateA;
      return ((b.occupied_count || 0) - (a.occupied_count || 0)) || ((b.fault_count || 0) - (a.fault_count || 0)) || (a.tray_no - b.tray_no);
    });
  }, [physicalTrays, effectiveOnlyActive, sortMode]);
  if (loading && !frameDetail) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-2 py-16 text-xs" style={ODF_STYLES.muted}>
        <RefreshCw size={18} className="animate-spin text-cyan-500" />
        <span>{zh ? '正在加载 ODF 整架熔配盘…' : 'Loading ODF rack overview…'}</span>
      </div>
    );
  }
  if (!frameDetail) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-2 px-4 py-16 text-center" style={ODF_STYLES.muted}>
        <Cable size={28} className="opacity-45" />
        <div className="text-sm font-semibold" style={ODF_STYLES.heading}> {zh ? '尚未选择 ODF 配线架' : 'No ODF frame selected'} </div>
        <p className="max-w-sm text-xs">
          {zh
            ? '请在左侧资源树中选择一台 ODF 配线架，或点击右上角“新建 ODF”开始纳管熔配盘与跳纤。'
            : 'Select an ODF frame from the left resource tree, or create a new ODF frame to begin.'}
        </p>
      </div>
    );
  }
  const actualTrayCount = physicalTrays.length;
  const availableCores = getFrameAvailableCores(frameDetail);
  const utilPct = formatUtilizationPct(frameDetail.occupied_cores, frameDetail.total_cores);
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-3 p-3 sm:p-4" data-odf-view="frame-overview">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <h2 className="truncate text-sm font-bold" style={ODF_STYLES.heading}> {frameDetail.name} · {zh ? '整架熔配盘总览' : 'Full-Rack Tray Overview'} </h2>
          <span className="rounded-md border border-cyan-500/30 bg-cyan-500/10 px-2 py-0.5 font-mono text-[11px] font-semibold text-cyan-700 dark:text-cyan-300">
            {actualTrayCount} {zh ? '盘' : 'Trays'} · {frameDetail.total_cores} {zh ? '芯' : 'F'} · {utilPct}
          </span>
          <span className="text-[11px]" style={ODF_STYLES.muted}>
            {zh
              ? `已占用 ${frameDetail.occupied_cores} · 预留 ${frameDetail.reserved_cores} · 可分配 ${availableCores}`
              : `Occupied ${frameDetail.occupied_cores} · Reserved ${frameDetail.reserved_cores} · Free ${availableCores}`}
          </span>
          {frameDetail.fault_cores > 0 && (
            <span className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/10 px-1.5 py-0.5 text-[11px] font-semibold text-rose-600 dark:text-rose-300">
              <AlertTriangle size={11} />
              {frameDetail.fault_cores} {zh ? '故障' : 'Fault'}
            </span>
          )}
        </div>
        {actualTrayCount > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            {activeTrayCount > 0 && emptyTrayCount > 0 && (
              <button
                type="button"
                onClick={() => setOnlyActiveTrays(v => !v)}
                className={`rounded-md border px-2 py-1 font-medium transition-colors ${
                  effectiveOnlyActive ? 'border-cyan-500/50 bg-cyan-500/15 text-cyan-700 dark:text-cyan-300' : 'hover:bg-slate-500/10'
                }`}
                style={effectiveOnlyActive ? undefined : ODF_STYLES.borderedBody}
              >
                {effectiveOnlyActive
                  ? (zh ? `仅看已用 (${activeTrayCount}/${actualTrayCount})` : `Used Only (${activeTrayCount}/${actualTrayCount})`)
                  : (zh ? `显示全部 (${actualTrayCount})` : `All Trays (${actualTrayCount})`)}
              </button>
            )}
            <div className="inline-flex overflow-hidden rounded-md border" style={ODF_STYLES.border}>
              {([['usage', zh ? '按使用率' : 'By Usage'], ['position', zh ? '按盘位序' : 'By Slot']] as const).map(([mode, label], i) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setSortMode(mode)}
                  className={`${i > 0 ? 'border-l ' : ''}px-2 py-1 font-medium transition-colors ${
                    sortMode === mode ? 'bg-cyan-600 text-white' : 'hover:bg-slate-500/10'
                  }`}
                  style={sortMode !== mode ? (i > 0 ? ODF_STYLES.borderedBody : ODF_STYLES.body) : i > 0 ? { borderColor: 'transparent' } : undefined}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
      {physicalTrays.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-2 rounded-xl border border-dashed px-4 py-14 text-center" style={ODF_STYLES.borderedMuted}>
          <Layers size={26} className="opacity-45" />
          <div className="text-xs font-semibold" style={ODF_STYLES.heading}> {zh ? '当前 ODF 暂无已配置的熔配盘' : 'No splice trays configured on this ODF'} </div>
          <p className="max-w-sm text-[11px]">
            {zh
              ? '该配线架目前为 0 盘空架，完成熔配盘配置后将在此按机架自上而下展示每盘端口分布。'
              : 'This ODF currently has 0 trays. Once trays are added, they will appear stacked here.'}
          </p>
        </div>
      ) : (
        <div className="rounded-xl border p-2.5 sm:p-3" style={ODF_STYLES.hover}>
          <div className="space-y-1.5">
            {sortedTrays.map(tray => {
              const slots = buildTrayOverviewSlots(tray);
              const moduleSize = inferModuleSize(slots.length);
              const isHighlightedTray = selectedTrayNo === tray.tray_no;
              return (
                <div
                  key={tray.id}
                  data-overview-tray={tray.tray_code}
                  data-tray-no={tray.tray_no}
                  role="button"
                  tabIndex={0}
                  onClick={() => onSelectTray(tray.tray_no)}
                  onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelectTray(tray.tray_no); } }}
                  className={`group flex w-full cursor-pointer items-center gap-2 rounded-lg border px-2.5 py-2 transition-all ${
                    isHighlightedTray
                      ? 'border-cyan-500/80 bg-cyan-50/50 shadow-xs dark:bg-cyan-500/10'
                      : 'border-slate-200/90 bg-white hover:border-cyan-500/60 hover:shadow-xs dark:border-slate-700/80 dark:bg-slate-900/75'
                  }`}
                >
                  <div className="flex w-20 shrink-0 items-center gap-1.5 sm:w-24">
                    <span className="font-mono text-xs font-bold" style={ODF_STYLES.heading} title={tray.label || tray.tray_code}> {tray.tray_code} </span>
                    <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold leading-none ${
                      isMultimodeFiber(tray.fiber_mode)
                        ? 'bg-teal-500/15 text-teal-700 dark:text-teal-300'
                        : 'bg-blue-500/12 text-blue-700 dark:text-blue-300'
                    }`}>
                      {tray.fiber_mode || 'OS2'}
                    </span>
                  </div>
                  <div className="flex min-w-0 flex-1 items-center gap-[2.5px] overflow-x-auto py-1">
                    {slots.length === 0 ? (
                      <span className="text-[11px]" style={ODF_STYLES.muted}>{zh ? '0 芯' : '0 ports'}</span>
                    ) : (
                      slots.map((slot, idx) => {
                        const effectiveSlot = monitoringAllowed ? slot : { ...slot, state: { ...slot.state, monitor: 'unmonitored' as const } };
                        const slotKey = getPortKey(effectiveSlot.port, frameDetail.id, tray.tray_no, idx + 1);
                        const isSelectedPort = Boolean(selectedPortId && ((effectiveSlot.port?.id && effectiveSlot.port.id === selectedPortId) || slotKey === selectedPortId));
                        const slotTitle = formatSlotTitle(tray, effectiveSlot, zh);
                        const isFault = effectiveSlot.state.ops === 'fault';
                        return (
                          <button
                            key={`${tray.id}-s-${effectiveSlot.slotNo}`}
                            type="button"
                            data-overview-port={effectiveSlot.port?.port_code || `${tray.tray_code}-${String(effectiveSlot.slotNo).padStart(2, '0')}`}
                            data-allocation={effectiveSlot.state.allocation}
                            data-ops={effectiveSlot.state.ops}
                            data-monitor={effectiveSlot.state.monitor}
                            title={slotTitle}
                            aria-label={slotTitle}
                            onClick={e => {
                              e.stopPropagation();
                              if (effectiveSlot.port) onSelectTrayPort(tray.tray_no, effectiveSlot.port);
                              else onSelectTray(tray.tray_no);
                            }}
                            className={`relative h-[18px] min-w-[4px] flex-1 overflow-hidden rounded-[3px] transition-all hover:brightness-95 focus:outline-none focus:ring-2 focus:ring-cyan-500/70 ${ALLOC_LABELS[effectiveSlot.state.allocation][2]} ${
                              isFault ? 'ring-1 ring-inset ring-rose-500/65 dark:ring-rose-400/70' : ''
                            } ${isSelectedPort ? 'ring-2 ring-cyan-500 ring-offset-1 z-20' : ''} ${idx > 0 && idx % moduleSize === 0 ? 'ml-1.5' : ''}`}
                          >
                            {isFault && (
                              <span
                                aria-hidden="true"
                                className="pointer-events-none absolute inset-0 bg-rose-500 dark:bg-rose-400"
                                style={FAULT_CORNER_STYLE}
                              />
                            )}
                          </button>
                        );
                      })
                    )}
                  </div>
                  <div className="flex shrink-0 items-center justify-end gap-1.5 pl-1">
                    {tray.fault_count > 0 && (
                      <span
                        className="inline-flex items-center gap-0.5 rounded bg-rose-500/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-rose-600 dark:text-rose-300"
                        title={zh ? `${tray.fault_count} 个故障端子` : `${tray.fault_count} fault port(s)`}
                      >
                        <AlertTriangle size={10} />
                        {tray.fault_count}
                      </span>
                    )}
                    <span className="w-11 text-right font-mono text-xs font-semibold tabular-nums" style={ODF_STYLES.body}> {tray.occupied_count}/{tray.port_count} </span>
                    {onEditTray && (
                      <button
                        type="button"
                        onClick={e => { e.stopPropagation(); onEditTray(tray); }}
                        className="rounded p-1 opacity-0 transition-opacity hover:bg-slate-500/15 group-hover:opacity-75 hover:!opacity-100 focus:opacity-100"
                        style={ODF_STYLES.muted}
                        title={zh ? `编辑熔配盘 ${tray.tray_code}` : `Edit tray ${tray.tray_code}`}
                        aria-label={zh ? `编辑熔配盘 ${tray.tray_code}` : `Edit tray ${tray.tray_code}`}
                      >
                        <Pencil size={11} />
                      </button>
                    )}
                    <ChevronRight size={14} className="text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:text-cyan-500" />
                  </div>
                </div>
              );
            })}
          </div>
          {effectiveOnlyActive && emptyTrayCount > 0 && (
            <button
              type="button"
              onClick={() => setOnlyActiveTrays(false)}
              className="mt-1 flex w-full items-center justify-center gap-1.5 rounded-lg border border-dashed px-3 py-2 text-xs font-medium transition-colors hover:border-cyan-500/60 hover:bg-cyan-500/5 hover:text-cyan-700 dark:hover:text-cyan-300"
              style={ODF_STYLES.borderedMuted}
            >
              {zh ? `展开其余 ${emptyTrayCount} 个未使用的空熔配盘` : `Show ${emptyTrayCount} empty tray(s)`}
            </button>
          )}
        </div>
      )}
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 rounded-lg border px-3 py-2 text-[11px]" style={ODF_STYLES.cardMuted}>
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-semibold" style={ODF_STYLES.heading}>{zh ? '分配：' : 'Allocation:'}</span>
          {LEGEND_ITEMS.map(([zhLbl, enLbl, cls]) => (
            <span key={enLbl} className="inline-flex items-center gap-1.5">
              <span className={`h-2.5 w-2.5 rounded-[2px] ${cls}`} />
              {zh ? zhLbl : enLbl}
            </span>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5 font-medium text-rose-600 dark:text-rose-400">
            <span className="relative inline-flex h-2.5 w-2.5 overflow-hidden rounded-[2px] bg-sky-600/20 ring-1 ring-inset ring-rose-500/60">
              <span aria-hidden="true" className="absolute inset-0 bg-rose-500 dark:bg-rose-400" style={FAULT_CORNER_STYLE} />
            </span>
            {zh ? '故障标记（可叠加）' : 'Fault Marker (Overlay)'}
          </span>
          <span className="inline-flex items-center gap-1"> <EyeOff size={12} className="text-slate-400" /> {zh ? '未接入实时监测' : 'Unmonitored Passive Fiber'} </span>
        </div>
      </div>
    </div>
  );
};

