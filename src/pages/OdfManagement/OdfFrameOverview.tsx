import React, { useMemo } from 'react';
import {
  AlertTriangle,
  Cable,
  ChevronRight,
  EyeOff,
  Layers,
  Pencil,
  RefreshCw,
} from 'lucide-react';
import {
  OdfFrameSummary,
  OdfPortRecord,
  OdfTraySummary,
  PortThreeDimState,
  classifyPortThreeDimState,
  formatUtilizationPct,
  getFrameAvailableCores,
  sortOdfTraysForRackView,
} from './odfUtils';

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

interface OverviewSlot {
  slotNo: number;
  port: OdfPortRecord | null;
  state: PortThreeDimState;
}

function getOverviewModuleSize(totalPorts: number): number {
  if (totalPorts <= 8) return Math.max(1, totalPorts);
  if (totalPorts % 12 === 0) return 12;
  if (totalPorts % 8 === 0) return 8;
  if (totalPorts % 6 === 0) return 6;
  return 12;
}

function buildTrayOverviewSlots(tray: OdfTraySummary): OverviewSlot[] {
  const ports = tray.ports || [];
  const byNo = new Map<number, OdfPortRecord>();
  let maxPortNo = Number(tray.port_count || 0);
  for (const p of ports) {
    byNo.set(p.port_no, p);
    if (p.port_no > maxPortNo) maxPortNo = p.port_no;
  }
  if (maxPortNo <= 0) return [];

  const slots: OverviewSlot[] = [];
  for (let n = 1; n <= maxPortNo; n += 1) {
    const port = byNo.get(n) || null;
    const state: PortThreeDimState = port
      ? classifyPortThreeDimState(port)
      : { allocation: 'free', ops: 'normal', monitor: 'unmonitored' };
    slots.push({ slotNo: n, port, state });
  }
  return slots;
}

function formatSlotTitle(
  tray: OdfTraySummary,
  slot: OverviewSlot,
  zh: boolean,
): string {
  const code =
    slot.port?.port_code || `${tray.tray_code}-${String(slot.slotNo).padStart(2, '0')}`;
  const allocLabel =
    slot.state.allocation === 'occupied'
      ? zh
        ? '已占用'
        : 'Occupied'
      : slot.state.allocation === 'reserved'
        ? zh
          ? '预留'
          : 'Reserved'
        : zh
          ? '空闲'
          : 'Free';
  const opsLabel =
    slot.state.ops === 'fault'
      ? zh
        ? `故障${slot.port?.fault_reason ? `(${slot.port.fault_reason})` : ''}`
        : `Fault${slot.port?.fault_reason ? ` (${slot.port.fault_reason})` : ''}`
      : zh
        ? '正常'
        : 'Normal';
  const monLabel =
    slot.state.monitor === 'unmonitored'
      ? zh
        ? '未接入实时监测'
        : 'Unmonitored'
      : slot.state.monitor === 'healthy'
        ? zh
          ? '监测正常'
          : 'Telemetry OK'
        : zh
          ? '监测异常'
          : 'Telemetry Abnormal';
  const peer = slot.port?.a_device_name
    ? ` · ${slot.port.a_device_name}${slot.port.a_interface_name ? ` ${slot.port.a_interface_name}` : ''}`
    : '';
  return `${code} [${allocLabel} / ${opsLabel} / ${monLabel}]${peer}`;
}

export const OdfFrameOverview: React.FC<OdfFrameOverviewProps> = ({
  frameDetail,
  loading = false,
  selectedTrayNo = null,
  selectedPortId = null,
  onSelectTray,
  onSelectTrayPort,
  onEditTray,
  zh,
}) => {
  const [sortMode, setSortMode] = React.useState<'usage' | 'position'>('usage');
  const [onlyActiveTrays, setOnlyActiveTrays] = React.useState(true);

  const physicalTrays = useMemo(
    () => sortOdfTraysForRackView(frameDetail?.trays),
    [frameDetail?.trays],
  );

  const isTrayActive = (t: OdfTraySummary) =>
    (t.occupied_count || 0) > 0 || (t.reserved_count || 0) > 0 || (t.fault_count || 0) > 0;

  const activeTrayCount = useMemo(
    () => physicalTrays.filter(isTrayActive).length,
    [physicalTrays],
  );
  const emptyTrayCount = physicalTrays.length - activeTrayCount;
  const effectiveOnlyActive = onlyActiveTrays && activeTrayCount > 0;

  const sortedTrays = useMemo(() => {
    const base = effectiveOnlyActive ? physicalTrays.filter(isTrayActive) : physicalTrays;
    if (sortMode === 'position') return base;
    return [...base].sort((a, b) => {
      const rateA = a.port_count > 0 ? ((a.occupied_count || 0) + (a.reserved_count || 0)) / a.port_count : 0;
      const rateB = b.port_count > 0 ? ((b.occupied_count || 0) + (b.reserved_count || 0)) / b.port_count : 0;
      if (Math.abs(rateB - rateA) > 1e-6) return rateB - rateA;
      const usedDiff = (b.occupied_count || 0) - (a.occupied_count || 0);
      if (usedDiff !== 0) return usedDiff;
      const faultDiff = (b.fault_count || 0) - (a.fault_count || 0);
      if (faultDiff !== 0) return faultDiff;
      return a.tray_no - b.tray_no;
    });
  }, [physicalTrays, effectiveOnlyActive, sortMode]);

  if (loading && !frameDetail) {
    return (
      <div
        className="flex flex-1 flex-col items-center justify-center gap-2 py-16 text-xs"
        style={{ color: 'var(--muted-text)' }}
      >
        <RefreshCw size={18} className="animate-spin text-cyan-500" />
        <span>{zh ? '正在加载 ODF 整架熔配盘…' : 'Loading ODF rack overview…'}</span>
      </div>
    );
  }

  if (!frameDetail) {
    return (
      <div
        className="flex flex-1 flex-col items-center justify-center gap-2 px-4 py-16 text-center"
        style={{ color: 'var(--muted-text)' }}
      >
        <Cable size={28} className="opacity-45" />
        <div className="text-sm font-semibold" style={{ color: 'var(--heading-text)' }}>
          {zh ? '尚未选择 ODF 配线架' : 'No ODF frame selected'}
        </div>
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
      {/* Overview Header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <h2 className="truncate text-sm font-bold" style={{ color: 'var(--heading-text)' }}>
            {frameDetail.name} · {zh ? '整架熔配盘总览' : 'Full-Rack Tray Overview'}
          </h2>
          <span className="rounded-md border border-cyan-500/30 bg-cyan-500/10 px-2 py-0.5 font-mono text-[11px] font-semibold text-cyan-700 dark:text-cyan-300">
            {actualTrayCount} {zh ? '盘' : 'Trays'} · {frameDetail.total_cores} {zh ? '芯' : 'F'} ·{' '}
            {utilPct}
          </span>
          <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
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
                  effectiveOnlyActive
                    ? 'border-cyan-500/50 bg-cyan-500/15 text-cyan-700 dark:text-cyan-300'
                    : 'hover:bg-slate-500/10'
                }`}
                style={
                  !effectiveOnlyActive
                    ? { borderColor: 'var(--card-border)', color: 'var(--body-text)' }
                    : undefined
                }
              >
                {effectiveOnlyActive
                  ? zh
                    ? `仅看已用 (${activeTrayCount}/${actualTrayCount})`
                    : `Used Only (${activeTrayCount}/${actualTrayCount})`
                  : zh
                    ? `显示全部 (${actualTrayCount})`
                    : `All Trays (${actualTrayCount})`}
              </button>
            )}
            <div
              className="inline-flex overflow-hidden rounded-md border"
              style={{ borderColor: 'var(--card-border)' }}
            >
              <button
                type="button"
                onClick={() => setSortMode('usage')}
                className={`px-2 py-1 font-medium transition-colors ${
                  sortMode === 'usage' ? 'bg-cyan-600 text-white' : 'hover:bg-slate-500/10'
                }`}
                style={sortMode !== 'usage' ? { color: 'var(--body-text)' } : undefined}
              >
                {zh ? '按使用率' : 'By Usage'}
              </button>
              <button
                type="button"
                onClick={() => setSortMode('position')}
                className={`border-l px-2 py-1 font-medium transition-colors ${
                  sortMode === 'position' ? 'bg-cyan-600 text-white' : 'hover:bg-slate-500/10'
                }`}
                style={
                  sortMode !== 'position'
                    ? { borderColor: 'var(--card-border)', color: 'var(--body-text)' }
                    : { borderColor: 'transparent' }
                }
              >
                {zh ? '按盘位序' : 'By Slot'}
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Physical Rack Elevation Stack (Top-to-Bottom, dynamic tray count) */}
      {physicalTrays.length === 0 ? (
        <div
          className="flex flex-1 flex-col items-center justify-center gap-2 rounded-xl border border-dashed px-4 py-14 text-center"
          style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
        >
          <Layers size={26} className="opacity-45" />
          <div className="text-xs font-semibold" style={{ color: 'var(--heading-text)' }}>
            {zh ? '当前 ODF 暂无已配置的熔配盘' : 'No splice trays configured on this ODF'}
          </div>
          <p className="max-w-sm text-[11px]">
            {zh
              ? '该配线架目前为 0 盘空架，完成熔配盘配置后将在此按机架自上而下展示每盘端口分布。'
              : 'This ODF currently has 0 trays. Once trays are added, they will appear stacked here.'}
          </p>
        </div>
      ) : (
        <div
          className="rounded-xl border p-2.5 sm:p-3"
          style={{
            borderColor: 'var(--card-border)',
            background: 'var(--app-hover-bg)',
          }}
        >
          <div className="space-y-1.5">
            {sortedTrays.map(tray => {
              const slots = buildTrayOverviewSlots(tray);
              const moduleSize = getOverviewModuleSize(slots.length);
              const isMultimode = tray.fiber_mode === 'OM4' || tray.fiber_mode === 'OM3';
              const isHighlightedTray = selectedTrayNo === tray.tray_no;

              return (
                <div
                  key={tray.id}
                  data-overview-tray={tray.tray_code}
                  data-tray-no={tray.tray_no}
                  role="button"
                  tabIndex={0}
                  onClick={() => onSelectTray(tray.tray_no)}
                  onKeyDown={e => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onSelectTray(tray.tray_no);
                    }
                  }}
                  className={`group flex w-full cursor-pointer items-center gap-2 rounded-lg border px-2.5 py-2 transition-all ${
                    isHighlightedTray
                      ? 'border-cyan-500/80 bg-cyan-50/50 shadow-xs dark:bg-cyan-500/10'
                      : 'border-slate-200/90 bg-white hover:border-cyan-500/60 hover:shadow-xs dark:border-slate-700/80 dark:bg-slate-900/75'
                  }`}
                >
                  {/* Left: Tray Code + Fiber Mode Badge */}
                  <div className="flex w-20 shrink-0 items-center gap-1.5 sm:w-24">
                    <span
                      className="font-mono text-xs font-bold"
                      style={{ color: 'var(--heading-text)' }}
                      title={tray.label || tray.tray_code}
                    >
                      {tray.tray_code}
                    </span>
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-bold leading-none ${
                        isMultimode
                          ? 'bg-teal-500/15 text-teal-700 dark:text-teal-300'
                          : 'bg-blue-500/12 text-blue-700 dark:text-blue-300'
                      }`}
                    >
                      {tray.fiber_mode || 'OS2'}
                    </span>
                  </div>

                  {/* Center: Full Horizontal Row of Clickable Mini Port Slots */}
                  <div className="flex min-w-0 flex-1 items-center gap-[2px] py-0.5">
                    {slots.length === 0 ? (
                      <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                        {zh ? '0 芯' : '0 ports'}
                      </span>
                    ) : (
                      slots.map((slot, idx) => {
                        const isModuleGap = idx > 0 && idx % moduleSize === 0;
                        const slotKey =
                          (slot.port?.id && String(slot.port.id).trim()) ||
                          `${frameDetail.id}:${tray.tray_no}:${slot.port?.port_no ?? idx + 1}`;
                        const isSelectedPort = Boolean(
                          selectedPortId &&
                            ((slot.port?.id && slot.port.id === selectedPortId) || slotKey === selectedPortId),
                        );

                        const fillClass =
                          slot.state.allocation === 'occupied'
                            ? 'bg-blue-500 hover:bg-blue-600'
                            : slot.state.allocation === 'reserved'
                              ? 'bg-amber-400 hover:bg-amber-500'
                              : 'bg-slate-200 hover:bg-slate-300 dark:bg-slate-700 dark:hover:bg-slate-600';

                        const faultOverlayClass =
                          slot.state.ops === 'fault'
                            ? 'ring-2 ring-rose-500 z-10'
                            : '';

                        const selectedClass = isSelectedPort
                          ? 'ring-2 ring-cyan-500 ring-offset-1 z-20'
                          : '';

                        const slotTitle = formatSlotTitle(tray, slot, zh);

                        return (
                          <button
                            key={`${tray.id}-s-${slot.slotNo}`}
                            type="button"
                            data-overview-port={slot.port?.port_code || `${tray.tray_code}-${String(slot.slotNo).padStart(2, '0')}`}
                            data-allocation={slot.state.allocation}
                            data-ops={slot.state.ops}
                            data-monitor={slot.state.monitor}
                            title={slotTitle}
                            aria-label={slotTitle}
                            onClick={e => {
                              e.stopPropagation();
                              if (slot.port) {
                                onSelectTrayPort(tray.tray_no, slot.port);
                              } else {
                                onSelectTray(tray.tray_no);
                              }
                            }}
                            className={`relative h-4 min-w-[3px] flex-1 rounded-[2px] transition-transform hover:scale-y-125 focus:outline-none focus:ring-2 focus:ring-cyan-500 ${fillClass} ${faultOverlayClass} ${selectedClass} ${
                              isModuleGap ? 'ml-1.5' : ''
                            }`}
                          >
                            {slot.state.ops === 'fault' && (
                              <span
                                aria-hidden="true"
                                className="pointer-events-none absolute -top-1 left-1/2 h-1.5 w-1.5 -translate-x-1/2 rounded-full bg-rose-500 ring-1 ring-white dark:ring-slate-900"
                              />
                            )}
                          </button>
                        );
                      })
                    )}
                  </div>

                  {/* Right: Usage Count + Independent Fault Pill + Actions */}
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
                    <span
                      className="w-11 text-right font-mono text-xs font-semibold tabular-nums"
                      style={{ color: 'var(--body-text)' }}
                    >
                      {tray.occupied_count}/{tray.port_count}
                    </span>
                    {onEditTray && (
                      <button
                        type="button"
                        onClick={e => {
                          e.stopPropagation();
                          onEditTray(tray);
                        }}
                        className="rounded p-1 opacity-0 transition-opacity hover:bg-slate-500/15 group-hover:opacity-75 hover:!opacity-100 focus:opacity-100"
                        style={{ color: 'var(--muted-text)' }}
                        title={zh ? `编辑熔配盘 ${tray.tray_code}` : `Edit tray ${tray.tray_code}`}
                        aria-label={zh ? `编辑熔配盘 ${tray.tray_code}` : `Edit tray ${tray.tray_code}`}
                      >
                        <Pencil size={11} />
                      </button>
                    )}
                    <ChevronRight
                      size={14}
                      className="text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:text-cyan-500"
                    />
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
              style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
            >
              {zh
                ? `展开其余 ${emptyTrayCount} 个未使用的空熔配盘`
                : `Show ${emptyTrayCount} empty tray(s)`}
            </button>
          )}
        </div>
      )}

      {/* P0-05: 3-Dimensional Status Legend Strip */}
      <div
        className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 rounded-lg border px-3 py-2 text-[11px]"
        style={{
          borderColor: 'var(--card-border)',
          background: 'var(--card-bg)',
          color: 'var(--muted-text)',
        }}
      >
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-semibold" style={{ color: 'var(--heading-text)' }}>
            {zh ? '分配：' : 'Allocation:'}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-[2px] bg-slate-200 ring-1 ring-slate-300 dark:bg-slate-700 dark:ring-slate-600" />
            {zh ? '空闲' : 'Free'}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-[2px] bg-blue-500" />
            {zh ? '已占用' : 'Occupied'}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-[2px] bg-amber-400" />
            {zh ? '预留' : 'Reserved'}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5 font-medium text-rose-600 dark:text-rose-400">
            <span className="relative inline-flex h-2.5 w-2.5 rounded-[2px] bg-blue-500/25 ring-2 ring-rose-500">
              <span className="absolute -top-0.5 left-1/2 h-1 w-1 -translate-x-1/2 rounded-full bg-rose-500" />
            </span>
            {zh ? '故障标记（可叠加）' : 'Fault Marker (Overlay)'}
          </span>
          <span className="inline-flex items-center gap-1">
            <EyeOff size={12} className="text-slate-400" />
            {zh ? '未接入实时监测' : 'Unmonitored Passive Fiber'}
          </span>
        </div>
      </div>
    </div>
  );
};
