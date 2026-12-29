import React, { useMemo } from 'react';
import { ExternalLink, Plus, RefreshCw, Search } from 'lucide-react';
import { CrudModal } from '../../../components/ui/CrudModal';
import { VirtualDataTable, type VirtualColumnDef } from '../../../components/ui/VirtualDataTable';
import { deviceRoleLabel } from '../../../domain/deviceLabels';
import { formatStackMemberBadge } from '../adapters/rackViewModel';
import { INSTALL_ASSET_PAGE_SIZE } from '../constants';
import { formatDeviceModelLabel } from '../helpers';
import type { DeviceType, RackLayout, StackMemberItem } from '../types';
import type { InstallAssetOption } from '../index';

export interface InstallDeviceFormState {
  name: string;
  device_type_id: string;
  start_u: number;
  mount_kind: string;
  position: string;
  location_note: string;
  status: string;
  serial_number: string;
  asset_id: string;
  stack_member_id: string;
  height_u: number | null;
}

export interface NewMemberFormState { member_number: number; role: string; serial_number: string; physical_asset_tag: string; model: string; u_height: number;}

export interface InstallDeviceModalProps {
  open: boolean;
  zh: boolean;
  language: string;
  layout: RackLayout | null;
  assets: InstallAssetOption[];
  availableAssets: InstallAssetOption[];
  assetsLoading: boolean;
  assetTotal: number;
  assetPage: number;
  assetSearch: string;
  canLoadMore: boolean;
  selectedAsset: InstallAssetOption | null;
  deviceTypes: DeviceType[];
  deviceForm: InstallDeviceFormState;
  formError: string;
  assetStackMembers: StackMemberItem[];
  assetStackMembersLoading: boolean;
  assetStackMembersError: string;
  showAddMemberForm: boolean;
  addMemberSaving: boolean;
  addMemberError: string;
  newMemberForm: NewMemberFormState;
  onClose: () => void;
  onSave: () => void;
  onReselect: () => void;
  onAssetSearchChange: (val: string) => void;
  onLoadMore: () => void;
  onSelectAsset: (asset: InstallAssetOption) => void;
  onSelectStackMember: (member: StackMemberItem) => void;
  onJumpToPlacement: (rackId: string, placementId?: string | null) => void;
  onToggleAddMemberForm: () => void;
  onChangeNewMemberForm: (updater: (prev: NewMemberFormState) => NewMemberFormState) => void;
  onCancelAddMember: () => void;
  onCreateStackMember: () => void;
  onChangeDeviceForm: (next: InstallDeviceFormState) => void;
  defaultPositionForMountKind: (mk: string) => string;
  resolveStartUForInstall: (deviceTypeId: string, position: string) => number;
}

export const InstallDeviceModal: React.FC<InstallDeviceModalProps> = ({
  open, zh, language, layout, assets, availableAssets, assetsLoading, assetTotal, assetSearch,
  canLoadMore, selectedAsset, deviceTypes, deviceForm, formError,
  assetStackMembers, assetStackMembersLoading, assetStackMembersError,
  showAddMemberForm, addMemberSaving, addMemberError, newMemberForm,
  onClose, onSave, onReselect, onAssetSearchChange, onLoadMore, onSelectAsset, onSelectStackMember,
  onJumpToPlacement, onToggleAddMemberForm, onChangeNewMemberForm, onCancelAddMember,
  onCreateStackMember, onChangeDeviceForm, defaultPositionForMountKind, resolveStartUForInstall,
}) => {
  const submitDisabled = !selectedAsset || (assetStackMembers.length > 0 && !deviceForm.stack_member_id);
  const selectedMember = deviceForm.stack_member_id
    ? assetStackMembers.find(m => m.id === deviceForm.stack_member_id) ?? null
    : null;
  const matchedDeviceType = deviceForm.device_type_id
    ? deviceTypes.find(d => d.id === deviceForm.device_type_id) ?? null
    : null;
  const syncedModelLabel = formatDeviceModelLabel(
    selectedAsset?.vendor || matchedDeviceType?.vendor,
    selectedMember?.model || selectedAsset?.model || matchedDeviceType?.model,
  );
  const syncedUHeight = (
    (deviceForm.height_u && deviceForm.height_u > 0 ? deviceForm.height_u : null)
    ?? (selectedMember?.u_height && selectedMember.u_height > 0 ? selectedMember.u_height : null)
    ?? (selectedAsset?.u_height && selectedAsset.u_height > 0 ? selectedAsset.u_height : null)
    ?? (matchedDeviceType?.u_height && matchedDeviceType.u_height > 0 ? matchedDeviceType.u_height : null)
  );
  const syncedRoleLabel = matchedDeviceType?.device_role
    ? deviceRoleLabel(matchedDeviceType.device_role, zh ? 'zh' : 'en')
    : '';
  const syncedModelSummary = syncedModelLabel
    ? `${syncedModelLabel}${syncedUHeight ? ` (${syncedUHeight}U${syncedRoleLabel ? ` - ${syncedRoleLabel}` : ''})` : (syncedRoleLabel ? ` (${syncedRoleLabel})` : '')}`
    : (syncedUHeight
      ? (zh ? `未采集型号（${syncedUHeight}U，上架时自动归档）` : `Model not synced (${syncedUHeight}U, auto-resolved)`)
      : (zh ? '未采集（由资产 SNMP 同步）' : 'Not synced (auto-synced via SNMP)'));
  const memberColumns = useMemo<VirtualColumnDef<StackMemberItem>[]>(() => [
    {
      key: 'member',
      header: zh ? '成员编号 / 角色' : 'Member / Role',
      renderCell: (member) => {
        const isPlaced = Boolean(member.is_placed || member.placement_id || member.rack_id);
        const isPicked = deviceForm.stack_member_id === member.id;
        const mBadge = formatStackMemberBadge(member.member_number, member.role) || `M${member.member_number}`;
        return (
          <label className={`inline-flex items-center gap-1.5 font-mono font-bold text-indigo-700 dark:text-indigo-300 ${isPlaced ? 'cursor-not-allowed' : 'cursor-pointer'}`}>
            <input type="radio" name="stack_member_picker" aria-label={mBadge} disabled={isPlaced} checked={isPicked} onChange={() => onSelectStackMember(member)} />
            <span>{mBadge}</span>
          </label>
        );
      },
    },
    {
      key: 'sn',
      header: zh ? '物理身份 (SN · U高)' : 'Physical ID (SN · U)',
      renderCell: (member) => (
        <div className="font-mono text-[10.5px]">
          <div>{member.serial_number || '—'} · {member.u_height ?? selectedAsset?.u_height ?? 1}U</div>
          {member.physical_asset_tag && <div className="text-[9.5px] opacity-70">Tag: {member.physical_asset_tag}</div>}
        </div>
      ),
    },
    {
      key: 'status',
      header: zh ? '当前状态' : 'Status',
      renderCell: (member) => {
        const isPlaced = Boolean(member.is_placed || member.placement_id || member.rack_id);
        return isPlaced ? (
          <span className="inline-flex items-center rounded bg-slate-500/15 px-1.5 py-0.5 font-mono text-[10px] font-medium">
            {zh ? '已上架' : 'Mounted'} {member.rack_name || member.rack_id}{member.start_u != null ? ` / U${member.start_u}` : ''}
          </span>
        ) : (
          <span className="inline-flex items-center rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700 dark:text-emerald-300">
            {zh ? '待上架' : 'Unplaced'}
          </span>
        );
      },
    },
    {
      key: 'action',
      header: zh ? '操作' : 'Action',
      align: 'right',
      isAction: true,
      renderCell: (member) => {
        const isPlaced = Boolean(member.is_placed || member.placement_id || member.rack_id);
        const isPicked = deviceForm.stack_member_id === member.id;
        if (isPlaced) {
          return member.rack_id ? (
            <button type="button" onClick={() => { onClose(); onJumpToPlacement(member.rack_id!, member.placement_id); }} className="inline-flex items-center gap-1 rounded border border-cyan-500/40 bg-cyan-500/10 px-2 py-0.5 text-[10px] font-semibold text-cyan-700 hover:bg-cyan-500/20 dark:text-cyan-300">
              <ExternalLink size={10} /> {zh ? '跳转机柜' : 'Jump to Rack'}
            </button>
          ) : <span>—</span>;
        }
        return (
          <button type="button" onClick={() => onSelectStackMember(member)} className={`rounded px-2 py-0.5 text-[10px] font-semibold ${isPicked ? 'bg-cyan-600 text-white' : 'border border-indigo-500/40 bg-indigo-500/10 text-indigo-700 hover:bg-indigo-500/20 dark:text-indigo-300'}`}>
            {isPicked ? (zh ? '已选择' : 'Selected') : (zh ? '选择成员' : 'Select')}
          </button>
        );
      },
    },
  ], [zh, deviceForm.stack_member_id, selectedAsset?.u_height, onSelectStackMember, onClose, onJumpToPlacement]);
  return (
    <CrudModal
      open={open}
      onClose={onClose}
      onSubmit={onSave}
      submitDisabled={submitDisabled}
      error={formError || null}
      size="lg"
      language={language}
      title={zh ? '设备上架到机柜' : 'Mount Device to Rack'}
      submitLabel={zh ? '确认安装' : 'Confirm Install'}
      footerExtra={selectedAsset ? (
        <button type="button" onClick={onReselect} className="px-3 py-1.5 rounded-lg text-xs font-medium" style={{ color: 'var(--muted-text)' }}>
          {zh ? '重新选择' : 'Reselect'}
        </button>
      ) : undefined}
    >
      <div className="space-y-4">
        <div>
          <label className="text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>{zh ? '搜索设备（名称或SN号）' : 'Search Device (Name or SN)'} *</label>
          <div className="relative mt-1">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2" style={{ color: 'var(--muted-text)' }} />
            <input
              value={assetSearch}
              onChange={e => onAssetSearchChange(e.target.value)}
              placeholder={zh ? '输入设备名称或SN号...' : 'Enter device name or SN...'}
              className="w-full pl-9 pr-3 py-2 text-sm rounded-lg outline-none focus:ring-2 ring-cyan-500/30"
              style={{ background: 'var(--app-hover-bg)', color: 'var(--body-text)', border: '1px solid var(--card-border)' }}
              autoComplete="off"
            />
          </div>
          {!assetSearch.trim() && assetTotal > INSTALL_ASSET_PAGE_SIZE && (
            <p className="mt-1 text-[10px]" style={{ color: 'var(--muted-text)' }}>
              {zh ? `资产库共 ${assetTotal} 台，当前每页 ${INSTALL_ASSET_PAGE_SIZE} 条；可点「加载更多」或输入关键字筛选。` : `${assetTotal} assets (${INSTALL_ASSET_PAGE_SIZE}/page). Load more or search.`}
            </p>
          )}
        </div>
        <div>
          {assetsLoading ? (
            <div className="p-3 text-center text-[11px]" style={{ color: 'var(--muted-text)' }}>{zh ? '加载中...' : 'Loading...'}</div>
          ) : availableAssets.length === 0 ? (
            <div className="p-3 text-center text-[11px]" style={{ color: 'var(--muted-text)' }}>
              {assets.length > 0 ? (zh ? '已加载的设备均已在机柜中上架' : 'All loaded devices are already installed') : (zh ? '未找到可用设备' : 'No available devices')}
            </div>
          ) : (
            <div className="max-h-52 overflow-y-auto rounded-lg border" style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}>
              {availableAssets.map(a => {
                const stackTotal = a.stack_member_count ?? 0;
                const stackPlaced = a.placed_member_count ?? 0;
                const stackUnplaced = a.unplaced_member_count ?? Math.max(0, stackTotal - stackPlaced);
                return (
                  <button
                    key={a.id}
                    type="button"
                    onClick={() => { onSelectAsset(a); onAssetSearchChange(''); }}
                    className={`w-full text-left p-2.5 border-b transition-colors hover:opacity-80 ${selectedAsset?.id === a.id ? 'bg-cyan-500/20' : ''}`}
                    style={{ borderColor: 'var(--card-border)' }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-semibold text-[11px]">{a.hostname || a.asset_tag}</span>
                      {stackTotal > 0 && (
                        <span className={`shrink-0 rounded-full border px-1.5 py-0.5 font-mono text-[9.5px] font-semibold ${stackUnplaced > 0 ? 'border-indigo-500/40 bg-indigo-500/15 text-indigo-700 dark:text-indigo-300' : 'border-slate-400/40 bg-slate-500/10 text-slate-600'}`}>
                          {zh ? `堆叠 ${stackPlaced}/${stackTotal} 已上架` : `Stack ${stackPlaced}/${stackTotal} mounted`}
                        </span>
                      )}
                    </div>
                    <div className="text-[10px] mt-0.5 flex flex-wrap gap-x-1.5" style={{ color: 'var(--muted-text)' }}>
                      <span>{formatDeviceModelLabel(a.vendor, a.model)}</span>
                      {a.management_ip && <span className="font-mono text-cyan-700 dark:text-cyan-300">• IP: {a.management_ip}</span>}
                      <span className="font-mono">• SN: {a.serial_number || '—'}</span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
          {assets.length > 0 && (
            <div className="mt-1.5 flex items-center justify-between text-[10px]" style={{ color: 'var(--muted-text)' }}>
              <span>{zh ? `未上架可用 ${availableAssets.length} 台 (已加载 ${assets.length} / ${assetTotal} 台)` : `Available ${availableAssets.length} (${assets.length}/${assetTotal})`}</span>
              {canLoadMore && (
                <button type="button" disabled={assetsLoading} onClick={onLoadMore} className="px-2.5 py-1 rounded-lg text-[11px] font-medium border" style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>
                  {assetsLoading ? (zh ? '加载中…' : 'Loading…') : (zh ? '加载更多' : 'Load more')}
                </button>
              )}
            </div>
          )}
        </div>
        {selectedAsset && (
          <div className="rounded-lg p-3.5 space-y-3" style={{ background: 'var(--app-hover-bg)', border: '1px solid var(--card-border)' }}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-sm font-bold" style={{ color: 'var(--heading-text)' }}> {zh ? '✓ 第 1 步：已选逻辑设备' : '✓ Step 1: Selected Logical Device'} </div>
              <button type="button" onClick={onToggleAddMemberForm} className="inline-flex items-center gap-1 rounded-md border border-indigo-500/40 bg-indigo-500/10 px-2 py-1 text-[11px] font-semibold text-indigo-700 hover:bg-indigo-500/20 dark:text-indigo-300">
                <Plus size={11} /> {zh ? '+ 添加物理成员' : '+ Add Physical Member'}
              </button>
            </div>
            <div className="grid grid-cols-1 gap-2 text-[11px] sm:grid-cols-2">
              <div><span style={{ color: 'var(--muted-text)' }}>{zh ? '设备名称' : 'Name'}: </span><b>{selectedAsset.hostname || selectedAsset.asset_tag}</b></div>
              <div><span style={{ color: 'var(--muted-text)' }}>IP / SN: </span><b className="font-mono">{[selectedAsset.management_ip, selectedAsset.serial_number].filter(Boolean).join(' · ') || '—'}</b></div>
            </div>
            {showAddMemberForm && (
              <div className="rounded-lg border border-indigo-500/35 bg-indigo-500/[0.05] p-3 space-y-2 text-[11px]">
                <div className="text-xs font-bold text-indigo-700 dark:text-indigo-300">{zh ? '预录入物理堆叠成员' : 'Pre-register Physical Stack Member'}</div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                  <input aria-label={zh ? '新成员编号' : 'New member number'} type="number" min={1} value={newMemberForm.member_number} onChange={e => onChangeNewMemberForm(p => ({ ...p, member_number: parseInt(e.target.value, 10) || 1 }))} className="rounded border px-2 py-1 text-xs" />
                  <select aria-label={zh ? '新成员角色' : 'New member role'} value={newMemberForm.role} onChange={e => onChangeNewMemberForm(p => ({ ...p, role: e.target.value }))} className="rounded border px-2 py-1 text-xs">
                    <option value="master">Master</option><option value="standby">Standby</option><option value="member">Member</option><option value="unknown">Unknown</option>
                  </select>
                  <input aria-label={zh ? '新成员U高' : 'New member U height'} type="number" min={1} max={20} value={newMemberForm.u_height} onChange={e => onChangeNewMemberForm(p => ({ ...p, u_height: parseInt(e.target.value, 10) || 1 }))} className="rounded border px-2 py-1 text-xs" />
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <input aria-label={zh ? '新成员物理SN' : 'New member serial number'} value={newMemberForm.serial_number} onChange={e => onChangeNewMemberForm(p => ({ ...p, serial_number: e.target.value }))} placeholder="SN-MEMBER-02" className="rounded border px-2 py-1 text-xs font-mono" />
                  <input aria-label={zh ? '新成员资产标签' : 'New member asset tag'} value={newMemberForm.physical_asset_tag} onChange={e => onChangeNewMemberForm(p => ({ ...p, physical_asset_tag: e.target.value }))} placeholder="TAG-M2" className="rounded border px-2 py-1 text-xs" />
                </div>
                {addMemberError && <p className="text-rose-500">{addMemberError}</p>}
                <div className="flex justify-end gap-1.5">
                  <button type="button" disabled={addMemberSaving} onClick={onCancelAddMember} className="rounded border px-2.5 py-1">{zh ? '取消' : 'Cancel'}</button>
                  <button type="button" disabled={addMemberSaving} onClick={onCreateStackMember} className="rounded bg-indigo-600 px-3 py-1 font-semibold text-white">{addMemberSaving ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存物理成员' : 'Save Member')}</button>
                </div>
              </div>
            )}
            {assetStackMembersLoading ? (
              <div className="flex items-center gap-2 text-[11px]" style={{ color: 'var(--muted-text)' }}><RefreshCw size={12} className="animate-spin" />{zh ? '正在加载物理堆叠成员…' : 'Loading stack members…'}</div>
            ) : assetStackMembersError ? (
              <div className="rounded-lg border border-amber-500/35 bg-amber-500/10 p-2 text-[11px] text-amber-700">{assetStackMembersError}</div>
            ) : assetStackMembers.length > 0 ? (
              <div className="space-y-1.5 pt-1 border-t" style={{ borderColor: 'var(--card-border)' }}>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-indigo-700 dark:text-indigo-300">{zh ? '第 2 步：选择要上架的物理成员' : 'Step 2: Select Physical Stack Member'} *</span>
                  <span className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
                    {zh ? `共 ${assetStackMembers.length} 个成员 · ${assetStackMembers.filter(m => !m.is_placed && !m.placement_id && !m.rack_id).length} 待上架` : `${assetStackMembers.length} total`}
                  </span>
                </div>
                <VirtualDataTable rows={assetStackMembers} columns={memberColumns} getRowKey={(m) => m.id} language={language} density="compact" virtualized={false} />
              </div>
            ) : null}
            <div className="space-y-2.5 pt-2 border-t" style={{ borderColor: 'var(--card-border)' }}>
              <div className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}>{zh ? '部署配置' : 'Deployment Configuration'}</div>
              <div className="grid grid-cols-1 gap-2.5 text-xs sm:grid-cols-2">
                <label className="block">
                  <span className="text-[10px] font-semibold">{zh ? '设备名称' : 'Device Name'} *</span>
                  <input value={deviceForm.name} onChange={e => onChangeDeviceForm({ ...deviceForm, name: e.target.value })} className="mt-1 w-full rounded-lg border px-2.5 py-1.5" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }} />
                </label>
                <div className="block">
                  <span className="text-[10px] font-semibold">{zh ? '设备型号（自动同步）' : 'Device Model (Auto-synced)'}</span>
                  <div
                    data-testid="install-device-model-display"
                    title={syncedModelSummary}
                    className="mt-1 w-full truncate rounded-lg border px-2.5 py-1.5"
                    style={{
                      background: 'var(--app-hover-bg)',
                      borderColor: 'var(--card-border)',
                      color: syncedModelLabel ? 'var(--body-text)' : 'var(--muted-text)',
                    }}
                  >
                    {syncedModelSummary}
                  </div>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
                <label className="block">
                  <span className="text-[10px] font-semibold">{zh ? '安装方式' : 'Mount'}</span>
                  <select
                    value={deviceForm.mount_kind}
                    onChange={e => {
                      const mount_kind = e.target.value;
                      const position = defaultPositionForMountKind(mount_kind);
                      const start_u = mount_kind === 'u_mount' ? resolveStartUForInstall(deviceForm.device_type_id, position) : 1;
                      onChangeDeviceForm({ ...deviceForm, mount_kind, position, start_u });
                    }}
                    className="mt-1 w-full rounded-lg border px-2 py-1.5"
                    style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                  >
                    <option value="u_mount">{zh ? '标准 U 位' : 'Standard U'}</option><option value="zero_u">0U</option><option value="side_mount">{zh ? '侧挂' : 'Side'}</option><option value="floor">{zh ? '落地' : 'Floor'}</option><option value="unknown">{zh ? '待确认' : 'Unknown'}</option>
                  </select>
                </label>
                <label className="block">
                  <span className="text-[10px] font-semibold">{zh ? '起始U位' : 'Start U'}</span>
                  <input type="number" min={1} max={layout?.total_u || 60} disabled={deviceForm.mount_kind !== 'u_mount'} value={deviceForm.start_u} onChange={e => onChangeDeviceForm({ ...deviceForm, start_u: parseInt(e.target.value) || 1 })} className="mt-1 w-full rounded-lg border px-2 py-1.5" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }} />
                </label>
                <label className="block">
                  <span className="text-[10px] font-semibold">{zh ? '位置' : 'Side'}</span>
                  <select value={deviceForm.position} onChange={e => onChangeDeviceForm({ ...deviceForm, position: e.target.value, start_u: deviceForm.mount_kind === 'u_mount' ? resolveStartUForInstall(deviceForm.device_type_id, e.target.value) : deviceForm.start_u })} className="mt-1 w-full rounded-lg border px-2 py-1.5" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>
                    <option value="front">{zh ? '前面板' : 'Front'}</option><option value="rear">{zh ? '后面板' : 'Rear'}</option><option value="full_depth">{zh ? '全深度' : 'Full'}</option><option value="left_side">{zh ? '左侧挂' : 'Left'}</option><option value="right_side">{zh ? '右侧挂' : 'Right'}</option><option value="unknown">{zh ? '待确认' : 'Unknown'}</option>
                  </select>
                </label>
                <label className="block">
                  <span className="text-[10px] font-semibold">{zh ? '状态' : 'Status'}</span>
                  <select value={deviceForm.status} onChange={e => onChangeDeviceForm({ ...deviceForm, status: e.target.value })} className="mt-1 w-full rounded-lg border px-2 py-1.5" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>
                    <option value="active">{zh ? '在线' : 'Active'}</option><option value="offline">{zh ? '离线' : 'Offline'}</option><option value="planned">{zh ? '规划中' : 'Planned'}</option>
                  </select>
                </label>
              </div>
              {deviceForm.mount_kind !== 'u_mount' && (
                <input value={deviceForm.location_note} onChange={e => onChangeDeviceForm({ ...deviceForm, location_note: e.target.value })} placeholder={zh ? '位置说明（例如：机柜底部左侧 / 后门 PDU 导轨）' : 'Location note'} className="w-full rounded-lg border px-2.5 py-1.5 text-xs" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }} />
              )}
            </div>
          </div>
        )}
      </div>
    </CrudModal>
  );
};

export default InstallDeviceModal;

