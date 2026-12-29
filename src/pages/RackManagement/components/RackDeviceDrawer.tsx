import React from 'react';
import { ArrowRightLeft, Box, Columns3, ExternalLink, Layers, RefreshCw, X, Zap } from 'lucide-react';
import { AssetReadonlyDetailInner, normalizeAssetApiRow } from '../../../components/AssetReadonlyDetail';
import { deviceRoleLabel } from '../../../domain/deviceLabels';
import { formatStackMemberBadge } from '../adapters/rackViewModel';
import { ROLE_COLORS, STATUS_LABEL } from '../constants';
import { getNormalizedRoleColor } from '../helpers';
import type { RackDevice, RackLayout, RackSummary, RackVM, StackMemberItem } from '../types';
import DeviceIcon from './DeviceIcon';
import { DevicePortMatrix } from './DevicePortMatrix';
import { RackReadonlyInspector } from './RackReadonlyInspector';
import { useSystem } from '../../../hooks/useSystem';
import { MobileBottomSheet } from '../../../components/ui/MobileBottomSheet';
import { useIsMobile } from '../../../hooks/useIsMobile';

export interface RackDeviceDrawerProps {
  zh: boolean;
  viewMode: '2d' | '3d';
  layout: RackLayout;
  rackVM: RackVM | null;
  selectedRack?: RackSummary;
  selectedRackId: string;
  selectedDeviceId: string;
  racks: RackSummary[];
  drawerAssetDetail: ReturnType<typeof normalizeAssetApiRow> | null;
  drawerAssetLoading: boolean;
  drawerStackMembers: StackMemberItem[];
  drawerStackMembersLoading: boolean;
  showRelocatePanel: boolean;
  relocateForm: { rack_id: string; start_u: number; position: string };
  relocateSaving: boolean;
  relocateError: string;
  onClose: () => void;
  onSetViewMode: (mode: '2d' | '3d') => void;
  onDeviceMove: (deviceId: string, newStartU: number) => void;
  onJumpToPlacement: (rackId: string, placementId?: string | null) => void;
  onToggleRelocatePanel: (device: RackDevice) => void;
  onChangeRelocateForm: (updater: (prev: { rack_id: string; start_u: number; position: string }) => { rack_id: string; start_u: number; position: string }) => void;
  onClearRelocateError: () => void;
  onCancelRelocate: () => void;
  onSaveRelocation: (device: RackDevice) => void;
  onRemoveDevice: (deviceId: string, deviceName: string, opts?: { isStackMember?: boolean; stackBadge?: string | null }) => void;
}

export const RackDeviceDrawer: React.FC<RackDeviceDrawerProps> = React.memo(({
  zh, viewMode, layout, rackVM, selectedRack, selectedDeviceId, racks,
  drawerAssetDetail, drawerAssetLoading, drawerStackMembers, drawerStackMembersLoading,
  showRelocatePanel, relocateForm, relocateSaving, relocateError,
  onClose, onSetViewMode, onDeviceMove, onJumpToPlacement, onToggleRelocatePanel,
  onChangeRelocateForm, onClearRelocateError, onCancelRelocate, onSaveRelocation, onRemoveDevice,
}) => {
  const { hasModule } = useSystem();
  const isMobile = useIsMobile();
  const monitoringAllowed = hasModule('monitoring');
  const device = layout.devices.find(d => d.id === selectedDeviceId);
  if (!device) return null;
  const rackDeviceVM = rackVM?.devices.find(item => item.id === selectedDeviceId);
  const rc = getNormalizedRoleColor(device.device_role, device.name, device.model);
  const statusInfo = STATUS_LABEL[device.status] || { zh: device.status, en: device.status };
  const isUMount = (device.mount_kind || 'u_mount') === 'u_mount';
  const startU = device.start_u ?? 1;
  const heightU = device.height_u ?? device.u_height ?? 1;
  const endU = startU + heightU - 1;
  const placementLabel = isUMount ? `U${startU}${endU !== startU ? `–U${endU}` : ''}` : `${device.mount_kind || 'unknown'} / ${device.position || 'unknown'}`;
  const deviceStackBadge = formatStackMemberBadge(device.stack_member_number, device.stack_member_role);
  const sharedMgmtIp = device.network_ip || drawerAssetDetail?.management_ip || '';
  const placedPeersCount = drawerStackMembers.filter(m => m.is_placed || Boolean(m.placement_id || m.rack_id)).length;
  const mountKindLabels: Record<string, string> = {
    u_mount: zh ? '标准 U 位' : 'Standard U', zero_u: zh ? '0U 竖装' : '0U Vertical',
    side_mount: zh ? '侧挂安装' : 'Side Mount', floor: zh ? '落地安装' : 'Floor',
  };
  const drawerBody = (
        <div className="flex-1 overflow-y-auto p-4 space-y-3">
          {drawerAssetLoading && (
            <div className="text-xs flex items-center gap-2" style={{ color: 'var(--muted-text)' }}>
              <RefreshCw size={12} className="animate-spin" />
              {zh ? '正在加载资产详情…' : 'Loading asset details...'}
            </div>
          )}
          {(drawerStackMembers.length > 0 || device.stack_member_id) && (
            <section className="rounded-xl border border-indigo-500/30 bg-indigo-500/[0.06] p-3 space-y-2" aria-label={zh ? '同组堆叠成员' : 'Stack Group Members'}>
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-[11px] font-bold text-indigo-700 dark:text-indigo-300">
                  <Layers size={12} />
                  <span>{zh ? '同组堆叠成员' : 'Stack Group Members'}</span>
                </div>
                <span className="rounded-full bg-indigo-500/15 px-2 py-0.5 font-mono text-[10px] font-semibold text-indigo-700 dark:text-indigo-300">
                  {drawerStackMembers.length > 0
                    ? (zh ? `${placedPeersCount}/${drawerStackMembers.length} 已上架` : `${placedPeersCount}/${drawerStackMembers.length} mounted`)
                    : (deviceStackBadge || 'Stack')}
                </span>
              </div>
              {sharedMgmtIp && (
                <div className="flex items-center justify-between text-[10px] font-mono" style={{ color: 'var(--muted-text)' }}>
                  <span>{zh ? '共享管理入口' : 'Shared Mgmt IP'}</span>
                  <span className="font-semibold text-cyan-700 dark:text-cyan-300">{sharedMgmtIp}</span>
                </div>
              )}
              {drawerStackMembersLoading ? (
                <div className="text-[10px]" style={{ color: 'var(--muted-text)' }}>{zh ? '正在加载同组成员…' : 'Loading peers…'}</div>
              ) : (
                <div className="space-y-1">
                  {drawerStackMembers.map(member => {
                    const mBadge = formatStackMemberBadge(member.member_number, member.role) || `M${member.member_number}`;
                    const isCurrent = member.id === device.stack_member_id || member.placement_id === device.id;
                    const isPlaced = Boolean(member.is_placed || member.placement_id || member.rack_id);
                    const locText = isPlaced ? `${member.rack_name || member.rack_id}${member.start_u != null ? ` / U${member.start_u}` : ''}` : (zh ? '待上架' : 'Unplaced');
                    return (
                      <div key={member.id} className={`flex items-center justify-between gap-2 rounded-lg border px-2 py-1.5 text-[10.5px] ${isCurrent ? 'border-indigo-500/50 bg-indigo-500/10' : 'border-slate-500/20 bg-white/60 dark:bg-slate-900/40'}`}>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <span className="font-mono font-bold text-indigo-700 dark:text-indigo-300">{mBadge}</span>
                            {isCurrent && <span className="rounded bg-cyan-500/20 px-1 text-[9px] font-semibold text-cyan-700 dark:text-cyan-300">{zh ? '当前' : 'Current'}</span>}
                            {member.presence_status === 'offline' && <span className="rounded bg-rose-500/15 px-1 text-[9px] font-semibold text-rose-600 dark:text-rose-300">{zh ? '离线' : 'Offline'}</span>}
                          </div>
                          <div className="truncate font-mono text-[9.5px]" style={{ color: 'var(--muted-text)' }}>
                            {member.serial_number ? `SN: ${member.serial_number}` : 'SN: —'} · {locText}
                          </div>
                        </div>
                        {isPlaced && !isCurrent && member.rack_id && (
                          <button type="button" onClick={() => onJumpToPlacement(member.rack_id!, member.placement_id)} className="inline-flex shrink-0 items-center gap-0.5 rounded border border-cyan-500/40 bg-cyan-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-700 hover:bg-cyan-500/20 dark:text-cyan-300">
                            <ExternalLink size={9} />{zh ? '跳转' : 'Jump'}
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          )}
          {viewMode === '3d' ? (
            rackDeviceVM ? (
              <RackReadonlyInspector device={rackDeviceVM} rackUpdatedAt={selectedRack?.updated_at} zh={zh} />
            ) : (
              <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3 text-xs text-amber-600">
                {zh ? '当前设备无法生成只读视图模型，请返回 2D 检查布局数据。' : 'Unable to build read-only view model. Check layout in 2D.'}
              </div>
            )
          ) : (
            <>
              <div className="p-3 rounded-xl border space-y-2" style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)' }}>
                <div className="flex items-center justify-between gap-1.5">
                  <label className="text-[11px] font-bold" style={{ color: 'var(--heading-text)' }}> {zh ? '调整安装 U 位 / 跨柜迁移' : 'Adjust U / Cross-Rack Move'} </label>
                  <div className="flex items-center gap-1">
                    <button type="button" onClick={() => onToggleRelocatePanel(device)} className="inline-flex items-center gap-1 rounded-md border border-indigo-500/35 bg-indigo-500/10 px-2 py-0.5 text-[10px] font-semibold text-indigo-600 hover:bg-indigo-500/20 dark:text-indigo-300">
                      <ArrowRightLeft size={10} /> {zh ? '跨柜迁移' : 'Migrate'}
                    </button>
                    <button type="button" onClick={() => onSetViewMode('3d')} className="inline-flex items-center gap-1 rounded-md bg-cyan-600/15 border border-cyan-500/35 px-2 py-0.5 text-[10px] font-semibold text-cyan-600 hover:bg-cyan-600/25">
                      <Box size={10} /> {zh ? '3D 查看' : '3D'}
                    </button>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button type="button" onClick={() => isUMount && startU > 1 && onDeviceMove(device.id, startU - 1)} disabled={!isUMount || startU <= 1} className="px-2.5 py-1.5 rounded-lg text-xs font-bold border disabled:opacity-35 hover:bg-cyan-500/10" style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>
                    -1U (下移)
                  </button>
                  <div className="flex-1 text-center py-1 rounded-lg font-mono font-bold text-xs bg-black/5" style={{ color: 'var(--heading-text)' }}>
                    {placementLabel} · {heightU}U
                  </div>
                  <button type="button" onClick={() => isUMount && endU < layout.total_u && onDeviceMove(device.id, startU + 1)} disabled={!isUMount || endU >= layout.total_u} className="px-2.5 py-1.5 rounded-lg text-xs font-bold border disabled:opacity-35 hover:bg-cyan-500/10" style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>
                    +1U (上移)
                  </button>
                </div>
                {showRelocatePanel && (
                  <div className="mt-2 space-y-2 border-t pt-2.5" style={{ borderColor: 'var(--card-border)' }}>
                    <div>
                      <label className="text-[10px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '目标机柜' : 'Target Rack'}</label>
                      <select
                        aria-label={zh ? '目标机柜' : 'Target Rack'}
                        value={relocateForm.rack_id}
                        onChange={e => { onChangeRelocateForm(p => ({ ...p, rack_id: e.target.value })); onClearRelocateError(); }}
                        className="mt-0.5 w-full rounded-lg border px-2 py-1.5 text-xs outline-none"
                        style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                      >
                        {racks.map(r => <option key={r.id} value={r.id}>{r.name} ({r.total_u}U{r.room ? ` · ${r.room}` : ''})</option>)}
                      </select>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="text-[10px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '目标起始 U 位' : 'Target Start U'}</label>
                        <input
                          aria-label={zh ? '目标起始 U 位' : 'Target Start U'}
                          type="number"
                          min={1}
                          max={racks.find(r => r.id === relocateForm.rack_id)?.total_u || layout.total_u || 60}
                          disabled={!isUMount}
                          value={relocateForm.start_u}
                          onChange={e => { onChangeRelocateForm(p => ({ ...p, start_u: parseInt(e.target.value, 10) || 1 })); onClearRelocateError(); }}
                          className="mt-0.5 w-full rounded-lg border px-2 py-1.5 text-xs outline-none"
                          style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                        />
                      </div>
                      <div>
                        <label className="text-[10px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '安装面' : 'Position'}</label>
                        <select
                          aria-label={zh ? '目标安装面' : 'Target Position'}
                          value={relocateForm.position}
                          onChange={e => { onChangeRelocateForm(p => ({ ...p, position: e.target.value })); onClearRelocateError(); }}
                          className="mt-0.5 w-full rounded-lg border px-2 py-1.5 text-xs outline-none"
                          style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                        >
                          <option value="front">{zh ? '前面板' : 'Front'}</option>
                          <option value="rear">{zh ? '后面板' : 'Rear'}</option>
                          <option value="full_depth">{zh ? '全深度' : 'Full depth'}</option>
                          <option value="left_side">{zh ? '左侧挂' : 'Left side'}</option>
                          <option value="right_side">{zh ? '右侧挂' : 'Right side'}</option>
                        </select>
                      </div>
                    </div>
                    {relocateError && <p className="rounded-lg bg-rose-500/10 px-2.5 py-1.5 text-[11px] font-medium text-rose-600 dark:text-rose-400">{relocateError}</p>}
                    <div className="flex justify-end gap-1.5">
                      <button type="button" disabled={relocateSaving} onClick={onCancelRelocate} className="rounded-lg border px-2.5 py-1 text-[11px]" style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}>
                        {zh ? '取消' : 'Cancel'}
                      </button>
                      <button type="button" disabled={relocateSaving} onClick={() => onSaveRelocation(device)} className="rounded-lg bg-indigo-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-indigo-700 disabled:opacity-50">
                        {relocateSaving ? (zh ? '提交中…' : 'Saving…') : (zh ? '确认迁移' : 'Confirm Move')}
                      </button>
                    </div>
                  </div>
                )}
              </div>
              <DevicePortMatrix
                deviceId={rackDeviceVM?.networkDeviceId || device.asset_id || device.id}
                deviceName={device.name}
                deviceRole={device.device_role}
                fallbackPortProfile={rackDeviceVM?.physicalPortProfile || device.physical_port_profile}
                zh={zh}
              />
              {drawerAssetDetail ? (
                <div className="rounded-xl border border-black/10 bg-white p-3">
                  <AssetReadonlyDetailInner asset={drawerAssetDetail} zh={zh} onJumpToRack={onJumpToPlacement} />
                </div>
              ) : (
                <>
                  <div className="flex gap-2 flex-wrap">
                    <span className="text-xs px-2.5 py-1 rounded-lg font-semibold" style={{ background: rc.bg + '20', color: rc.bg }}>{deviceRoleLabel(device.device_role, zh ? 'zh' : 'en')}</span>
                    <span className="text-xs px-2.5 py-1 rounded-lg font-semibold flex items-center gap-1" style={{ background: (!monitoringAllowed ? '#94a3b8' : device.status === 'active' ? '#4ade80' : device.status === 'planned' ? '#fbbf24' : '#ef4444') + '20', color: !monitoringAllowed ? '#64748b' : device.status === 'active' ? '#4ade80' : device.status === 'planned' ? '#fbbf24' : '#ef4444' }}>
                      <span className="w-2 h-2 rounded-full" style={{ background: 'currentColor' }} />{!monitoringAllowed ? (zh ? '未监控' : 'Unmonitored') : (zh ? statusInfo.zh : statusInfo.en)}
                    </span>
                    <span className="text-xs px-2.5 py-1 rounded-lg font-semibold flex items-center gap-1" style={{ background: '#f59e0b20', color: '#f59e0b' }}><Zap size={13} />{device.power_watts ?? 0} W</span>
                  </div>
                  <div className="grid grid-cols-2 gap-x-2.5 gap-y-2 text-[11px]">
                    {[
                      [zh ? '厂商' : 'Vendor', device.vendor || '—'],
                      [zh ? '型号' : 'Model', device.model || '—'],
                      [zh ? '额定功率' : 'Rated Power', `${device.power_watts ?? 0} W`],
                      [zh ? '安装方式' : 'Mount kind', mountKindLabels[device.mount_kind || 'u_mount'] || device.mount_kind || '—'],
                      [zh ? '序列号' : 'Serial No.', device.serial_number || '—'],
                      [zh ? '位置说明' : 'Location note', device.location_note || '—'],
                    ].map(([lbl, val]) => (
                      <div key={lbl}>
                        <label className="block text-[10px] font-semibold mb-0.5" style={{ color: 'var(--muted-text)' }}>{lbl}</label>
                        <div className="px-2.5 py-1.5 rounded border truncate" style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>{val}</div>
                      </div>
                    ))}
                  </div>
                </>
              )}
            </>
          )}
        </div>
  );
  const drawerFooter = (
    viewMode === '2d' ? (
      <button
        onClick={() => onRemoveDevice(device.id, device.name, { isStackMember: Boolean(device.stack_member_id || drawerStackMembers.length > 0), stackBadge: deviceStackBadge })}
        className="min-h-[44px] w-full px-3 py-2 rounded-lg text-[12px] font-medium text-red-500 hover:bg-red-50/80 md:min-h-0"
      >
        {zh ? '设备下架' : 'Unmount Device'}
      </button>
    ) : (
      <button type="button" onClick={() => onSetViewMode('2d')} className="flex min-h-[44px] w-full items-center justify-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-2 text-[11px] font-semibold text-white hover:bg-cyan-700 md:min-h-0">
        <Columns3 size={12} /> {zh ? '切回 2D 编辑当前设备' : 'Edit current device in 2D'}
      </button>
    )
  );
  if (isMobile) {
    return (
      <MobileBottomSheet
        open
        onClose={onClose}
        title={
          <span className="inline-flex min-w-0 items-center gap-2">
            <span className="truncate">{device.name}</span>
            {deviceStackBadge && (
              <span className="shrink-0 rounded border border-indigo-500/40 bg-indigo-500/15 px-1.5 py-0.5 font-mono text-[10px] font-bold text-indigo-600 dark:text-indigo-300">
                {deviceStackBadge}
              </span>
            )}
          </span>
        }
        footer={drawerFooter}
        closeLabel={zh ? '关闭设备详情' : 'Close device details'}
      >
        <div className="-mx-4 -my-3" data-testid="rack-device-drawer-mobile-sheet">
          {drawerBody}
        </div>
      </MobileBottomSheet>
    );
  }
  return (
    <>
      <div onClick={onClose} className="absolute inset-0 z-40 bg-black/20" style={{ borderRadius: 'inherit' }} />
      <div
        className="absolute right-0 top-0 bottom-0 z-50 flex flex-col w-96 rounded-xl overflow-hidden transition-transform"
        style={{ background: 'var(--card-bg)', boxShadow: '-2px 0 12px rgba(0,0,0,0.15)' }}
      >
        <div className="flex items-center justify-between gap-2 px-4 py-3 border-b" style={{ borderColor: 'var(--card-border)' }}>
          <div className="flex min-w-0 items-center gap-2">
            <h3 className="truncate text-sm font-bold" style={{ color: 'var(--heading-text)' }}>{device.name}</h3>
            {deviceStackBadge && (
              <span className="shrink-0 rounded border border-indigo-500/40 bg-indigo-500/15 px-1.5 py-0.5 font-mono text-[10px] font-bold text-indigo-600 dark:text-indigo-300">
                {deviceStackBadge}
              </span>
            )}
          </div>
          <button onClick={onClose} className="p-1 rounded-lg hover:bg-black/5"> <X size={18} style={{ color: 'var(--muted-text)' }} /> </button>
        </div>
        {drawerBody}
        <div className="p-4 border-t" style={{ borderColor: 'var(--card-border)' }}>
          {drawerFooter}
        </div>
      </div>
    </>
  );
});

export const RackDeviceListSidebar: React.FC<{
  zh: boolean;
  layout: RackLayout | null;
  rackVM: RackVM | null;
  selectedDeviceId: string | null;
  onSelectDevice: (id: string) => void;
  onClose?: () => void;
}> = React.memo(({ zh, layout, rackVM, selectedDeviceId, onSelectDevice, onClose }) => {
  const { hasModule } = useSystem();
  const isMobile = useIsMobile();
  const monitoringAllowed = hasModule('monitoring');
  const listContent = (
    !layout ? (
      <div className="flex-1 flex items-center justify-center py-8" style={{ color: 'var(--muted-text)' }}>{zh ? '请选择机柜' : 'Select a rack'}</div>
    ) : (
      <>
        {!isMobile && (
        <div className="flex items-start justify-between gap-2 p-3 border-b" style={{ borderColor: 'var(--card-border)' }}>
          <div className="min-w-0">
            <h4 className="text-[12px] font-semibold" style={{ color: 'var(--heading-text)' }}> {zh ? '机柜设备清单' : 'Rack Devices'} ({layout.devices.length}) </h4>
            {layout.devices.length > 0 && (
              <p className="text-[10px] mt-1" style={{ color: 'var(--muted-text)' }}> {zh ? '点击设备定位并查看监控与资产详情' : 'Click a device to inspect status & assets'} </p>
            )}
          </div>
          {onClose && (
            <button type="button" onClick={onClose} aria-label={zh ? '收起设备清单' : 'Close device list'} className="shrink-0 rounded p-0.5 hover:bg-slate-500/15 xl:hidden">
              <X size={14} style={{ color: 'var(--muted-text)' }} />
            </button>
          )}
        </div>
        )}
        <div className="flex-1 overflow-y-auto p-2.5 space-y-1.5">
          {layout.devices.length === 0 ? (
            <p className="text-xs py-6 text-center" style={{ color: 'var(--muted-text)' }}>{zh ? '暂无设备' : 'No devices'}</p>
          ) : layout.devices.map(d => {
            const rc = getNormalizedRoleColor(d.device_role, d.name, d.model);
            const rackDevice = rackVM?.devices.find(item => item.id === d.id);
            const isUMount = (d.mount_kind || 'u_mount') === 'u_mount';
            const hU = d.height_u ?? d.u_height ?? 1;
            const placement = isUMount ? `U${d.start_u ?? '—'}${hU > 1 && d.start_u != null ? `–U${d.start_u + hU - 1}` : ''}` : `${d.mount_kind || 'unknown'} / ${d.position || 'unknown'}`;
            const badge = formatStackMemberBadge(d.stack_member_number, d.stack_member_role);
            return (
              <button
                key={d.id}
                onClick={() => onSelectDevice(d.id)}
                className={`w-full flex items-center gap-2 rounded-lg px-2.5 py-2 text-left transition-all text-[12px] ${selectedDeviceId === d.id ? 'ring-1 ring-cyan-500 bg-cyan-50' : 'hover:bg-black/5 border border-transparent'}`}
              >
                <div className="w-6 h-6 rounded flex items-center justify-center flex-shrink-0" style={{ background: rc.bg + '20', color: rc.bg }}>
                  <DeviceIcon role={d.device_role} name={d.name} model={d.model} size={12} />
                </div>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-1.5">
                    <p className="font-semibold truncate" style={{ color: 'var(--heading-text)' }}>{d.name}</p>
                    {badge && <span className="shrink-0 rounded bg-indigo-500/15 px-1 font-mono text-[8.5px] font-bold text-indigo-600 dark:text-indigo-300">{badge}</span>}
                  </div>
                  <div className="flex items-center gap-2 text-[10px]" style={{ color: 'var(--muted-text)' }}>
                    <span className={!isUMount ? 'text-amber-600 font-semibold' : undefined}>{placement}</span>
                    <span>•</span>
                    <span className="font-mono text-amber-500 flex items-center gap-0.5 font-semibold"><Zap size={10} /> {d.power_watts ?? 0}W</span>
                  </div>
                </div>
                <span className="relative flex h-3.5 w-3.5 flex-shrink-0 items-center justify-center">
                  <span className="h-2 w-2 rounded-full" style={{ background: !monitoringAllowed ? '#94a3b8' : d.status === 'active' ? '#4ade80' : d.status === 'planned' ? '#fbbf24' : '#ef4444' }} />
                  {monitoringAllowed && rackDevice && (
                    <span className="absolute bottom-0 right-0 h-1.5 w-1.5 rounded-full border border-white/80" style={{ background: rackDevice.healthStatus === 'healthy' ? '#34d399' : rackDevice.healthStatus === 'warning' ? '#fbbf24' : rackDevice.healthStatus === 'critical' ? '#f87171' : '#94a3b8' }} />
                  )}
                </span>
              </button>
            );
          })}
        </div>
        {layout.devices.length > 0 && (
          <div className="p-3 border-t space-y-1.5" style={{ borderColor: 'var(--card-border)' }}>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-[10px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '设备角色' : 'Roles'}:</span>
              {Object.entries(ROLE_COLORS).map(([role, rc]) => (
                <div key={role} className="flex items-center gap-1">
                  <span className="w-2 h-2 rounded" style={{ background: rc.bg }} />
                  <span className="text-[9px]" style={{ color: 'var(--muted-text)' }}>{zh ? rc.labelZh : rc.label}</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </>
    )
  );
  if (isMobile) {
    return (
      <MobileBottomSheet
        open
        onClose={() => onClose?.()}
        title={zh ? `机柜设备清单 (${layout?.devices.length ?? 0})` : `Rack Devices (${layout?.devices.length ?? 0})`}
        subtitle={zh ? '点击设备定位并查看监控与资产详情' : 'Click a device to inspect status & assets'}
        closeLabel={zh ? '收起设备清单' : 'Close device list'}
      >
        <div className="-mx-4 -my-3 flex flex-col" data-testid="rack-device-list-mobile-sheet">
          {listContent}
        </div>
      </MobileBottomSheet>
    );
  }
  return (
    <div className="absolute right-0 top-0 bottom-0 z-30 flex w-64 flex-col overflow-hidden rounded-xl shadow-xl xl:static xl:z-auto xl:flex-shrink-0 xl:shadow-none" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }}>
      {listContent}
    </div>
  );
});

