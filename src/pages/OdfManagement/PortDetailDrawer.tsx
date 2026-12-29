import React, { useEffect, useRef, useState } from 'react';
import { Activity, AlertTriangle, ArrowRight, CheckCircle2, EyeOff, Pencil, Route, ShieldAlert, Unlink, X } from 'lucide-react';
import { DeviceOption, InterfaceOption, SearchableDevicePicker, SearchableInterfacePicker } from './SearchablePickers';
import {
  ODF_ALLOCATION_META, ODF_STYLES, OdfAllocationStatus, OdfFrameSummary, OdfPortRecord, OdfTraySummary,
  classifyPortThreeDimState, getDisplaySiteName, resolvePortState,
} from './odfUtils';
import { useSystem } from '../../hooks/useSystem';
import { MobileBottomSheet } from '../../components/ui/MobileBottomSheet';
import { useIsMobile } from '../../hooks/useIsMobile';

export interface PortEditFormState {
  allocation_status: OdfAllocationStatus;
  is_fault: boolean;
  fault_reason: string;
  fiber_type: string;
  connector_type: string;
  a_device_id: string;
  a_device_name: string;
  a_interface_name: string;
  a_rack_name: string;
  z_endpoint_type: 'device' | 'odf' | 'carrier' | 'other';
  z_device_id: string;
  z_device_name: string;
  z_interface_name: string;
  z_odf_frame_id: string;
  z_odf_port_code: string;
  z_peer_label: string;
  cable_tag: string;
  circuit_id: string;
  attenuation_db: string;
  remarks: string;
  pair_next: boolean;
}

export interface PortDetailDrawerProps {
  port: OdfPortRecord | null;
  frameDetail: OdfFrameSummary;
  activeTray: OdfTraySummary | null;
  frames: OdfFrameSummary[];
  devices: DeviceOption[];
  aInterfaces: InterfaceOption[];
  zInterfaces: InterfaceOption[];
  loadingAInterfaces: boolean;
  loadingZInterfaces: boolean;
  onSearchRemoteDevices: (q: string) => Promise<DeviceOption[]>;
  mode: 'view' | 'edit';
  onModeChange: (mode: 'view' | 'edit') => void;
  form: PortEditFormState;
  onFormChange: React.Dispatch<React.SetStateAction<PortEditFormState>>;
  saving: boolean;
  onSave: () => Promise<void>;
  onRelease: () => Promise<void>;
  onToggleFault: (nextFault: boolean) => Promise<void>;
  onTracePort: (port: OdfPortRecord) => void;
  onClose: () => void;
  zh: boolean;
}

const INPUT_CLS = 'w-full rounded-lg border px-2 py-1.5 text-xs';

export const PortDetailDrawer: React.FC<PortDetailDrawerProps> = ({
  port, frameDetail, activeTray, frames, devices, aInterfaces, zInterfaces,
  loadingAInterfaces, loadingZInterfaces, onSearchRemoteDevices, mode, onModeChange,
  form, onFormChange, saving, onSave, onRelease, onToggleFault, onTracePort, onClose, zh,
}) => {
  const { hasModule } = useSystem();
  const isMobile = useIsMobile();
  const monitoringAllowed = hasModule('monitoring');
  const [confirmRelease, setConfirmRelease] = useState(false);
  const drawerRef = useRef<HTMLDivElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const isOpen = Boolean(port);
  useEffect(() => { setConfirmRelease(false); }, [port?.id]);
  useEffect(() => {
    if (!isOpen) return;
    previousFocusRef.current = document.activeElement as HTMLElement | null;
    if (drawerRef.current && !drawerRef.current.contains(document.activeElement)) {
      drawerRef.current.focus({ preventScroll: true });
    }
    return () => {
      const prev = previousFocusRef.current;
      previousFocusRef.current = null;
      if (prev && prev.isConnected && typeof prev.focus === 'function') prev.focus({ preventScroll: true });
    };
  }, [isOpen]);
  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (document.querySelector('[role="dialog"][aria-modal="true"]')) return;
      e.stopPropagation();
      onCloseRef.current();
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [isOpen]);
  if (!port) return null;
  const patch = (next: Partial<PortEditFormState>) => onFormChange(p => ({ ...p, ...next }));
  const resolved = resolvePortState(port);
  const rawThreeDim = classifyPortThreeDimState(port);
  const threeDim = monitoringAllowed ? rawThreeDim : { ...rawThreeDim, monitor: 'unmonitored' as const };
  const allocBadge = ODF_ALLOCATION_META[resolved.allocation];
  const allocationLabel = zh ? allocBadge.zh : allocBadge.freeEn ?? allocBadge.en;
  const trayCode = activeTray?.tray_code || `A${String(port.tray_no).padStart(2, '0')}`;
  const positionPath = [getDisplaySiteName(frameDetail), frameDetail.room || '', frameDetail.name, trayCode, port.port_code].filter(Boolean).join(' / ');
  const zPeerDisplay = (port.z_endpoint_type === 'device' ? [port.z_device_name, port.z_interface_name] : [port.z_peer_label, port.z_odf_port_code] ).filter(Boolean).join(' · ');
  const maxTrayPortNo = activeTray?.port_count || (activeTray?.ports?.length ? Math.max(...activeTray.ports.map(p => p.port_no)) : 0);
  const faultStyle = threeDim.ops === 'fault' ? { borderColor: 'rgba(244,63,94,0.45)', background: 'rgba(244,63,94,0.08)' } : ODF_STYLES.hover;
  const peerFrames = frames.filter(f => f.id !== frameDetail.id);
  const specItems: Array<[string, string]> = [
    [zh ? '适配器/端面：' : 'Adapter: ', port.connector_type || activeTray?.connector_type || '—'],
    [zh ? '光纤模式：' : 'Fiber: ', port.fiber_type || activeTray?.fiber_mode || '—'],
    [zh ? '实测衰耗：' : 'Loss: ', port.attenuation_db != null ? `${port.attenuation_db} dB` : (zh ? '未实测' : 'Unmeasured')],
    [zh ? '所属盘位：' : 'Tray: ', `${trayCode} #${String(port.port_no).padStart(2, '0')}`],
  ];
  const ledgerRows: Array<[string, string, boolean]> = [
    [zh ? '光缆 / 跳纤标签' : 'Cable Tag', port.cable_tag || '—', true],
    [zh ? '电路 / 专线号' : 'Circuit ID', port.circuit_id || '—', true],
    [zh ? '备注' : 'Remarks', port.remarks || '—', false],
  ];
  const drawerBodyContent = (
    <>
        <div className="flex shrink-0 items-center justify-between border-b px-3.5 py-1.5 text-[11px]" style={ODF_STYLES.hover}>
          <span className="font-medium" style={ODF_STYLES.muted}>
            {mode === 'view' ? (zh ? '只读详情视图（按 Esc 关闭）' : 'Read-only inspection (Esc to close)') : (zh ? '编辑跳纤与端子状态' : 'Editing port cross-connect')}
          </span>
          {mode === 'edit' && (
            <button type="button" onClick={() => onModeChange('view')} className="text-cyan-600 hover:underline dark:text-cyan-400"> {zh ? '返回详情' : 'Back to view'} </button>
          )}
        </div>
        {mode === 'view' ? (
          <>
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3.5 text-xs">
              <div className="rounded-xl border p-2.5" style={ODF_STYLES.border}>
                <div className="mb-2 text-[11px] font-bold" style={ODF_STYLES.heading}>{zh ? '三维度独立状态' : 'Three-Dimensional Status'}</div>
                <div className="grid grid-cols-1 gap-1.5 text-[11px] sm:grid-cols-3">
                  <div className="rounded-lg border px-2 py-1.5" style={ODF_STYLES.hover}>
                    <div className="text-[10px]" style={ODF_STYLES.muted}>{zh ? '分配状态' : 'Allocation'}</div>
                    <div className="mt-0.5 flex items-center gap-1 font-semibold" style={ODF_STYLES.heading}>
                      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${allocBadge.dot}`} />
                      <span className="truncate">{allocationLabel}</span>
                    </div>
                  </div>
                  <div className="rounded-lg border px-2 py-1.5" style={faultStyle}>
                    <div className="text-[10px]" style={ODF_STYLES.muted}>{zh ? '运维状态' : 'Operational'}</div>
                    <div className={`mt-0.5 flex items-center gap-1 font-semibold ${threeDim.ops === 'fault' ? 'text-rose-600 dark:text-rose-300' : ''}`} style={threeDim.ops === 'fault' ? undefined : ODF_STYLES.heading}>
                      {threeDim.ops === 'fault' && <AlertTriangle size={10} className="shrink-0" />}
                      <span className="truncate">{threeDim.ops === 'fault' ? (zh ? '故障' : 'Fault') : (zh ? '正常' : 'Normal')}</span>
                    </div>
                  </div>
                  <div className="rounded-lg border px-2 py-1.5" style={ODF_STYLES.hover}>
                    <div className="text-[10px]" style={ODF_STYLES.muted}>{zh ? '监测状态' : 'Monitoring'}</div>
                    <div
                      className={`mt-0.5 flex items-center gap-1 font-semibold ${
                        threeDim.monitor === 'healthy' ? 'text-emerald-600 dark:text-emerald-400' : threeDim.monitor === 'abnormal' ? 'text-amber-600 dark:text-amber-400' : ''
                      }`}
                      style={threeDim.monitor === 'unmonitored' ? ODF_STYLES.muted : undefined}
                    >
                      {threeDim.monitor === 'unmonitored' ? <EyeOff size={10} className="shrink-0 text-slate-400" /> : <Activity size={10} className="shrink-0" />}
                      <span className="truncate">
                        {threeDim.monitor === 'unmonitored' ? (zh ? '未监测' : 'Unmonitored') : threeDim.monitor === 'healthy' ? (zh ? '监测正常' : 'Healthy') : (zh ? '监测异常' : 'Abnormal')}
                      </span>
                    </div>
                  </div>
                </div>
              </div>
              <div className="flex items-start gap-2 rounded-lg border px-2.5 py-2 text-[11px]" style={faultStyle}>
                {threeDim.ops === 'fault' ? <ShieldAlert size={14} className="mt-0.5 shrink-0 text-rose-500" /> : <EyeOff size={14} className="mt-0.5 shrink-0 text-slate-400" />}
                <div className="min-w-0 flex-1">
                  <div className="font-semibold" style={ODF_STYLES.heading}>
                    {threeDim.ops === 'fault'
                      ? (zh ? '存在故障标记（与占用状态独立）' : 'Fault flagged (independent of allocation)')
                      : threeDim.monitor !== 'unmonitored'
                        ? (zh ? `光路监测状态：${({ healthy: '正常', degraded: '劣化', los: '光丢失 (LOS)' } as Record<string, string>)[resolved.monitoringStatus] || resolved.monitoringStatus}` : `Optical telemetry: ${resolved.monitoringStatus}`)
                        : (zh ? '无源光纤 · 未接入实时光功率监测' : 'Passive fiber · No active optical telemetry')}
                  </div>
                  <div className="mt-0.5 text-[11px]" style={ODF_STYLES.muted}>
                    {threeDim.ops === 'fault'
                      ? resolved.faultReason || (zh ? '已保留当前跳纤关系；清除故障后不会丢失已有连接记录。' : 'Existing connection is preserved; clearing fault retains binding.')
                      : (zh ? '仅展示 CMDB 端子分配与跳纤台账，不将未监测无源链路标记为“已确认健康”。' : 'Displays CMDB allocation only; unmonitored passive links are never asserted as healthy.')}
                  </div>
                </div>
              </div>
              <div className="rounded-xl border p-2.5" style={ODF_STYLES.border}>
                <div className="mb-1.5 text-[11px] font-bold" style={ODF_STYLES.heading}>{zh ? '物理规格与通道上下文' : 'Physical Specs & Channel Context'}</div>
                <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px]">
                  {specItems.map(([k, v]) => (
                    <div key={k}> <span style={ODF_STYLES.muted}>{k}</span> <span className="font-mono font-semibold" style={ODF_STYLES.body}>{v}</span> </div>
                  ))}
                </div>
              </div>
              <div className="space-y-2 rounded-xl border p-2.5" style={ODF_STYLES.border}>
                <div className="text-[11px] font-bold" style={ODF_STYLES.heading}> {zh ? '前后侧连接关系（A 端跳纤 / Z 端成端）' : 'Front (A-End) & Rear (Z-End) Connections'} </div>
                <div className="rounded-lg border p-2" style={ODF_STYLES.hover}>
                  <div className="text-[10px] font-semibold text-blue-600 dark:text-blue-400"> {zh ? '前侧 / A 端（本端设备与接口）' : 'Front / A-End (Local Device & Interface)'} </div>
                  <div className="mt-0.5 break-all font-medium" style={ODF_STYLES.heading}> {port.a_device_name || (zh ? '未绑定本端设备' : 'No A-end device')} </div>
                  <div className="break-all font-mono text-[11px]" style={ODF_STYLES.muted}>
                    {port.a_interface_name || '—'}{port.a_rack_name ? ` · ${zh ? '机柜' : 'Rack'} ${port.a_rack_name}` : ''}
                  </div>
                </div>
                <div className="flex justify-center text-cyan-500"><ArrowRight size={14} className="rotate-90" /></div>
                <div className="rounded-lg border p-2" style={ODF_STYLES.hover}>
                  <div className="flex items-center justify-between text-[10px] font-semibold text-amber-600 dark:text-amber-400">
                    <span>{zh ? '后侧 / Z 端（对端去向）' : 'Rear / Z-End (Peer Destination)'}</span>
                    <span className="uppercase">{port.z_endpoint_type || 'device'}</span>
                  </div>
                  <div className="mt-0.5 break-all font-medium" style={ODF_STYLES.heading}> {zPeerDisplay || (zh ? '未绑定对端去向' : 'No Z-end peer')} </div>
                </div>
              </div>
              <div className="rounded-xl border p-2.5" style={ODF_STYLES.border}>
                <div className="mb-1.5 text-[11px] font-bold" style={ODF_STYLES.heading}>{zh ? '业务电路与台账信息' : 'Business Circuit & Ledger Info'}</div>
                <div className="space-y-1 text-[11px]">
                  {ledgerRows.map(([k, v, mono]) => (
                    <div key={k} className="flex justify-between gap-2">
                      <span style={ODF_STYLES.muted}>{k}</span>
                      <span className={mono ? 'font-mono font-medium' : 'truncate text-right'} style={ODF_STYLES.body}>{v}</span>
                    </div>
                  ))}
                  {port.updated_at && (
                    <div className="flex justify-between gap-2 pt-1 text-[10px]" style={ODF_STYLES.muted}>
                      <span>{zh ? '最近更新' : 'Updated'}</span>
                      <span className="font-mono">{port.updated_by ? `${port.updated_by} · ` : ''}{port.updated_at}</span>
                    </div>
                  )}
                </div>
              </div>
              {confirmRelease && (
                <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-2.5 text-[11px]">
                  <div className="font-semibold text-rose-600 dark:text-rose-300">
                    {zh ? `确认释放端子 ${port.port_code}？` : `Release port ${port.port_code}?`}
                  </div>
                  <div className="mt-0.5 text-rose-600/80 dark:text-rose-300/80">
                    {zh ? '释放后将清空 A/Z 端跳纤关系并恢复为空闲状态。' : 'This clears A/Z bindings and resets the port to free.'}
                  </div>
                  <div className="mt-2 flex justify-end gap-1.5">
                    <button type="button" onClick={() => setConfirmRelease(false)} className="rounded border px-2 py-1 text-[11px]" style={ODF_STYLES.borderedBody}>
                      {zh ? '取消' : 'Cancel'}
                    </button>
                    <button
                      type="button"
                      disabled={saving}
                      onClick={async () => { await onRelease(); setConfirmRelease(false); }}
                      className="rounded bg-rose-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                    >
                      {zh ? '确认释放' : 'Confirm Release'}
                    </button>
                  </div>
                </div>
              )}
            </div>
            <div className="grid shrink-0 grid-cols-2 gap-2 border-t p-3" style={ODF_STYLES.border}>
              <button type="button" onClick={() => onModeChange('edit')} className="flex items-center justify-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-700">
                <Pencil size={12} />
                {resolved.allocation === 'idle' ? (zh ? '配置跳纤' : 'Bind Port') : (zh ? '编辑跳纤' : 'Edit Binding')}
              </button>
              <button type="button" onClick={() => onTracePort(port)} className="flex items-center justify-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-cyan-500/10" style={ODF_STYLES.borderedBody}>
                <Route size={12} className="text-cyan-500" />{zh ? '光路追踪' : 'Trace Path'}
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => void onToggleFault(!resolved.hasFault)}
                className={`flex items-center justify-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium disabled:opacity-50 ${
                  resolved.hasFault ? 'border-emerald-500/40 text-emerald-600 hover:bg-emerald-500/10 dark:text-emerald-300' : 'border-rose-500/40 text-rose-600 hover:bg-rose-500/10 dark:text-rose-300'
                }`}
              >
                <AlertTriangle size={12} />
                {resolved.hasFault ? (zh ? '清除故障' : 'Clear Fault') : (zh ? '标记故障' : 'Mark Fault')}
              </button>
              {resolved.allocation !== 'idle' ? (
                <button type="button" disabled={saving} onClick={() => setConfirmRelease(true)} className="flex items-center justify-center gap-1.5 rounded-lg border border-rose-500/40 px-3 py-1.5 text-xs font-medium text-rose-600 hover:bg-rose-500/10 disabled:opacity-50 dark:text-rose-300">
                  <Unlink size={12} />{zh ? '释放端子' : 'Release'}
                </button>
              ) : (
                <button type="button" onClick={onClose} className="flex items-center justify-center rounded-lg border px-3 py-1.5 text-xs" style={ODF_STYLES.borderedMuted}>
                  {zh ? '关闭' : 'Close'}
                </button>
              )}
            </div>
          </>
        ) : (
          <>
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3.5 text-xs">
              <div className="rounded-xl border border-cyan-500/35 px-2.5 py-2 text-[11px]" style={{ background: 'var(--app-hover-bg)' }}>
                <div className="flex items-center justify-between gap-1 font-mono">
                  <span className="truncate font-semibold text-blue-600 dark:text-blue-400">{form.a_device_name || (zh ? 'A 端设备' : 'A-End')}</span>
                  <ArrowRight size={12} className="shrink-0 text-slate-400" />
                  <span className="shrink-0 font-bold text-cyan-600 dark:text-cyan-400">{port.port_code}</span>
                  <ArrowRight size={12} className="shrink-0 text-slate-400" />
                  <span className="truncate font-semibold text-amber-600 dark:text-amber-400">
                    {form.z_endpoint_type === 'device' ? (form.z_device_name || (zh ? 'Z 端设备' : 'Z-End')) : (form.z_peer_label || (zh ? '对端目标' : 'Peer'))}
                  </span>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <label className="block">
                  <span className="text-[11px] font-semibold" style={ODF_STYLES.muted}>{zh ? '分配 / 占用状态' : 'Allocation State'}</span>
                  <select value={form.allocation_status} onChange={e => patch({ allocation_status: e.target.value as OdfAllocationStatus })} className={`mt-1 ${INPUT_CLS}`} style={ODF_STYLES.input}>
                    <option value="occupied">{zh ? '已占用' : 'Occupied'}</option>
                    <option value="reserved">{zh ? '预留' : 'Reserved'}</option>
                    <option value="idle">{zh ? '空闲' : 'Free'}</option>
                  </select>
                </label>
                <label className="block">
                  <span className="text-[11px] font-semibold" style={ODF_STYLES.muted}>{zh ? '光纤模式' : 'Fiber Type'}</span>
                  <select value={form.fiber_type} onChange={e => patch({ fiber_type: e.target.value })} className={`mt-1 ${INPUT_CLS}`} style={ODF_STYLES.input}>
                    <option value="OS2">{zh ? 'OS2 单模' : 'OS2 Single-mode'}</option>
                    <option value="OM4">{zh ? 'OM4 多模' : 'OM4 Multi-mode'}</option>
                    <option value="OM3">{zh ? 'OM3 多模' : 'OM3 Multi-mode'}</option>
                  </select>
                </label>
              </div>
              <div className="space-y-1.5 rounded-xl border border-rose-500/30 bg-rose-500/5 p-2.5">
                <label className="flex cursor-pointer items-center gap-2 text-xs font-semibold text-rose-600 dark:text-rose-300">
                  <input type="checkbox" checked={form.is_fault} onChange={e => patch({ is_fault: e.target.checked })} />
                  <span>{zh ? '叠加故障告警（不覆盖占用/连接关系）' : 'Flag fault (preserves allocation & binding)'}</span>
                </label>
                {form.is_fault && (
                  <input value={form.fault_reason} onChange={e => patch({ fault_reason: e.target.value })} aria-label={zh ? '故障说明' : 'Fault reason'} placeholder={zh ? '故障说明（如断纤、衰耗过高、端面污染）' : 'Fault reason (break, high loss, dirty endface)'} className={INPUT_CLS} style={ODF_STYLES.input} />
                )}
              </div>
              <div className="space-y-1.5 rounded-xl border p-2.5" style={ODF_STYLES.border}>
                <div className="text-[11px] font-bold text-blue-600 dark:text-blue-400">{zh ? '前侧 / A 端（本端 CMDB 设备）' : 'Front / A-End (Local Device)'}</div>
                <SearchableDevicePicker
                  valueId={form.a_device_id}
                  valueName={form.a_device_name}
                  initialDevices={devices}
                  onSearchRemote={onSearchRemoteDevices}
                  onSelect={dev => patch(dev ? { a_device_id: dev.id, a_device_name: dev.hostname, a_rack_name: dev.rack_name || '', a_interface_name: '' } : { a_device_id: '', a_device_name: '', a_rack_name: '', a_interface_name: '' })}
                  placeholder={zh ? '搜索 A 端设备名 / IP / 型号 / 机柜…' : 'Search A-end device, IP, rack…'}
                  zh={zh}
                />
                <input value={form.a_device_name} onChange={e => patch({ a_device_name: e.target.value, a_device_id: '', a_rack_name: '' })} aria-label={zh ? 'A 端设备名' : 'A-end hostname'} placeholder={zh ? 'A 端设备名（可手动覆写）' : 'A-end hostname'} className={INPUT_CLS} style={ODF_STYLES.input} />
                <SearchableInterfacePicker value={form.a_interface_name} options={aInterfaces} loading={loadingAInterfaces} onChange={v => patch({ a_interface_name: v })} placeholder={zh ? '搜索或手填 A 端物理接口（如 GE1/0/49）' : 'Search or type A-end interface…'} zh={zh} />
              </div>
              <div className="space-y-1.5 rounded-xl border p-2.5" style={ODF_STYLES.border}>
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-bold text-amber-600 dark:text-amber-400">{zh ? '后侧 / Z 端（对端目标）' : 'Rear / Z-End (Peer)'}</span>
                  <select
                    value={form.z_endpoint_type}
                    onChange={e => {
                      const nextType = e.target.value as PortEditFormState['z_endpoint_type'];
                      patch({
                        z_endpoint_type: nextType,
                        ...(nextType !== 'device' ? { z_device_id: '', z_device_name: '', z_interface_name: '' } : {}),
                        ...(nextType !== 'odf' ? { z_odf_frame_id: '', z_odf_port_code: '' } : {}),
                        ...(nextType === 'device' ? { z_peer_label: '' } : {}),
                      });
                    }}
                    aria-label={zh ? 'Z 端类型' : 'Z-end type'}
                    className="rounded border px-1.5 py-0.5 text-[11px]"
                    style={ODF_STYLES.input}
                  >
                    <option value="device">{zh ? '网络设备' : 'Device'}</option>
                    <option value="odf">{zh ? '对端 ODF' : 'Peer ODF'}</option>
                    <option value="carrier">{zh ? '运营商专线' : 'Carrier'}</option>
                    <option value="other">{zh ? '其他' : 'Other'}</option>
                  </select>
                </div>
                {form.z_endpoint_type === 'device' ? (
                  <>
                    <SearchableDevicePicker
                      valueId={form.z_device_id}
                      valueName={form.z_device_name}
                      initialDevices={devices}
                      onSearchRemote={onSearchRemoteDevices}
                      onSelect={dev => patch(dev ? { z_device_id: dev.id, z_device_name: dev.hostname, z_interface_name: '' } : { z_device_id: '', z_device_name: '', z_interface_name: '' })}
                      placeholder={zh ? '搜索 Z 端设备名 / IP / 型号 / 机柜…' : 'Search Z-end device, IP, rack…'}
                      zh={zh}
                    />
                    <input value={form.z_device_name} onChange={e => patch({ z_device_name: e.target.value, z_device_id: '' })} aria-label={zh ? 'Z 端设备名' : 'Z-end hostname'} placeholder={zh ? 'Z 端设备名（可手动覆写）' : 'Z-end hostname'} className={INPUT_CLS} style={ODF_STYLES.input} />
                    <SearchableInterfacePicker value={form.z_interface_name} options={zInterfaces} loading={loadingZInterfaces} onChange={v => patch({ z_interface_name: v })} placeholder={zh ? '搜索或手填 Z 端物理接口' : 'Search or type Z-end interface…'} zh={zh} />
                  </>
                ) : (
                  <>
                    {form.z_endpoint_type === 'odf' && peerFrames.length > 0 && (
                      <select
                        value={form.z_odf_frame_id}
                        onChange={e => {
                          const targetOdf = frames.find(f => f.id === e.target.value);
                          onFormChange(p => ({
                            ...p,
                            z_odf_frame_id: e.target.value,
                            z_peer_label: targetOdf ? `${targetOdf.name}${targetOdf.room ? ` (${targetOdf.room})` : ''}` : p.z_peer_label,
                          }));
                        }}
                        className={INPUT_CLS}
                        style={ODF_STYLES.input}
                      >
                        <option value="">{zh ? '选择 CMDB 对端 ODF（或下方手填）' : 'Select peer ODF frame…'}</option>
                        {peerFrames.map(f => {
                          const peerSite = getDisplaySiteName(f);
                          return (
                            <option key={f.id} value={f.id}>
                              {f.name}{peerSite ? ` · ${peerSite}` : ''}{f.room ? ` / ${f.room}` : ''}
                            </option>
                          );
                        })}
                      </select>
                    )}
                    <input value={form.z_peer_label} onChange={e => patch({ z_peer_label: e.target.value })} aria-label={zh ? '对端名称' : 'Peer name'} placeholder={zh ? '对端机房 / 运营商局端 / 对端 ODF 名称' : 'Peer room / carrier / ODF name'} className={INPUT_CLS} style={ODF_STYLES.input} />
                    <input value={form.z_odf_port_code} onChange={e => patch({ z_odf_port_code: e.target.value })} aria-label={zh ? '对端端子号' : 'Peer port code'} placeholder={zh ? '对端端子号（如 A01-01）' : 'Peer port code'} className={`${INPUT_CLS} font-mono`} style={ODF_STYLES.input} />
                  </>
                )}
              </div>
              <div className="grid grid-cols-2 gap-2">
                <input value={form.cable_tag} onChange={e => patch({ cable_tag: e.target.value })} aria-label={zh ? '光缆/跳纤标签号' : 'Cable tag'} placeholder={zh ? '光缆/跳纤标签号' : 'Cable tag'} className="rounded-lg border px-2 py-1.5 font-mono text-xs" style={ODF_STYLES.input} />
                <input value={form.circuit_id} onChange={e => patch({ circuit_id: e.target.value })} aria-label={zh ? '专线/电路编号' : 'Circuit ID'} placeholder={zh ? '专线/电路编号' : 'Circuit ID'} className="rounded-lg border px-2 py-1.5 font-mono text-xs" style={ODF_STYLES.input} />
                <input type="number" min="0" step="0.01" value={form.attenuation_db} onChange={e => patch({ attenuation_db: e.target.value })} aria-label={zh ? '衰耗 (dB)' : 'Loss (dB)'} placeholder={zh ? '衰耗 (dB)' : 'Loss (dB)'} className="rounded-lg border px-2 py-1.5 font-mono text-xs" style={ODF_STYLES.input} />
                <input value={form.remarks} onChange={e => patch({ remarks: e.target.value })} aria-label={zh ? '备注' : 'Remarks'} placeholder={zh ? '备注' : 'Remarks'} className="rounded-lg border px-2 py-1.5 text-xs" style={ODF_STYLES.input} />
              </div>
              {port.port_no % 2 === 1 && port.port_no < maxTrayPortNo && (
                <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-cyan-500/30 bg-cyan-500/8 px-2.5 py-2 text-[11px]">
                  <input type="checkbox" checked={form.pair_next} onChange={e => patch({ pair_next: e.target.checked })} />
                  <span>
                    {zh ? `同时绑定双工对端（${String(port.port_no).padStart(2, '0')} & ${String(port.port_no + 1).padStart(2, '0')} TX/RX）` : `Bind duplex pair (${port.port_no} & ${port.port_no + 1})`}
                  </span>
                </label>
              )}
            </div>
            <div className="flex shrink-0 items-center justify-between gap-2 border-t p-3" style={ODF_STYLES.border}>
              <button type="button" onClick={() => onModeChange('view')} className="min-h-[44px] flex-1 rounded-lg border px-3 py-1.5 text-xs sm:min-h-0 sm:flex-initial" style={ODF_STYLES.borderedMuted}>
                {zh ? '取消' : 'Cancel'}
              </button>
              <button type="button" disabled={saving} onClick={() => void onSave()} className="flex min-h-[44px] flex-1 items-center justify-center gap-1.5 rounded-lg bg-cyan-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-cyan-700 disabled:opacity-50 sm:min-h-0 sm:flex-initial">
                <CheckCircle2 size={13} />
                {saving ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存跳纤' : 'Save Binding')}
              </button>
            </div>
          </>
        )}
    </>
  );
  const drawerHeaderTitle = (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="font-mono text-sm font-bold text-cyan-600 dark:text-cyan-400">{port.port_code}</span>
      <span className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[11px] font-semibold ${allocBadge.badge}`}>
        <span className={`h-1.5 w-1.5 rounded-full ${allocBadge.dot}`} />{allocationLabel}
      </span>
      {threeDim.ops === 'fault' && (
        <span className="inline-flex items-center gap-1 rounded border border-rose-500/50 bg-rose-500/15 px-1.5 py-0.5 text-[11px] font-semibold text-rose-600 dark:text-rose-300">
          <AlertTriangle size={11} />{zh ? '故障' : 'Fault'}
        </span>
      )}
    </div>
  );
  if (isMobile) {
    return (
      <MobileBottomSheet
        open={isOpen}
        onClose={onClose}
        title={drawerHeaderTitle}
        subtitle={positionPath}
        closeLabel={zh ? '关闭端子详情' : 'Close port drawer'}
      >
        <div data-port-drawer="true" className="-mx-4 -my-3 flex flex-col">
          {drawerBodyContent}
        </div>
      </MobileBottomSheet>
    );
  }
  return (
    <>
      <div aria-hidden="true" data-drawer-backdrop="true" onClick={onClose} className="fixed inset-0 z-30 bg-slate-950/25 backdrop-blur-[1px] xl:hidden" />
      <div
        ref={drawerRef}
        tabIndex={-1}
        role="region"
        data-port-drawer="true"
        aria-label={zh ? '端子详情抽屉' : 'Port Detail Drawer'}
        className="fixed inset-y-0 right-0 z-40 flex w-[360px] max-w-[92vw] flex-col overflow-hidden border-l shadow-2xl outline-none xl:static xl:z-auto xl:h-full xl:w-[340px] xl:shrink-0 xl:rounded-xl xl:border xl:shadow-lg 2xl:w-[376px]"
        style={ODF_STYLES.card}
      >
        <div className="flex shrink-0 items-start justify-between gap-2 border-b px-3.5 py-3" style={ODF_STYLES.border}>
          <div className="min-w-0">
            {drawerHeaderTitle}
            <div className="mt-1 truncate text-[11px]" style={ODF_STYLES.muted} title={positionPath}>{positionPath}</div>
          </div>
          <button type="button" onClick={onClose} className="rounded p-1 transition-colors hover:bg-slate-500/15" aria-label={zh ? '关闭端子详情' : 'Close port drawer'} title={zh ? '关闭 (Esc)' : 'Close (Esc)'}>
            <X size={15} />
          </button>
        </div>
        {drawerBodyContent}
      </div>
    </>
  );
};

