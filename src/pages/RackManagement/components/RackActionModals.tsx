import React, { useMemo } from 'react';
import { AlertTriangle, Building2, ChevronsUpDown } from 'lucide-react';
import { CrudModal } from '../../../components/ui/CrudModal';
import { SchemaForm, type FieldSpec } from '../../../components/ui/SchemaForm';
import { getEligibleParentLocations, getLocationHierarchyRule, locationTypeLabel } from '../spatialTree';
import type { Rack, RackType } from '../types';
import type { PendingTreeRelocation, SpatialLocationItem } from './RackInfraTreePanel';

export interface SiteRefOption { id: string; site_code?: string; site_name?: string;}

export interface RoomFormState {
  site_id: string;
  parent_id: string;
  location_type: string;
  code: string;
  name: string;
  plan_kind: string;
  width_m: number;
  depth_m: number;
  [key: string]: unknown;
}

export interface RackFormState {
  name: string;
  site_id: string;
  location_id: string;
  rack_type_id: string;
  datacenter: string;
  floor: string;
  room: string;
  row: string;
  total_u: number;
  width_mm: number;
  depth_mm: number;
  max_weight_kg: number;
  power_capacity_watts: number;
  mount_form: string;
  ip_rating: string;
  allow_front_rear_mount: boolean;
  cooling_zone: string;
  placement_strategy: string;
  description: string;
  [key: string]: unknown;
}

export interface RackActionModalsProps {
  zh: boolean;
  language: string;
  sites: SiteRefOption[];
  locations: SpatialLocationItem[];
  locationById: Map<string, SpatialLocationItem>;
  rackTypes: RackType[];
  formatLocationPath: (loc: SpatialLocationItem) => string;
  // Confirmation dialogs
  blockedDeleteRack: { rackName: string; deviceCount: number } | null;
  onCloseBlockedDeleteRack: () => void;
  confirmDeleteRack: { rackId: string; rackName: string } | null;
  onCloseConfirmDeleteRack: () => void;
  onConfirmDeleteRack: () => void;
  confirmRemoveDevice: { deviceId: string; deviceName: string; isStackMember?: boolean; stackBadge?: string | null } | null;
  onCloseConfirmRemoveDevice: () => void;
  onConfirmRemoveDevice: () => void;
  confirmMoveDevice: { deviceId: string; deviceName: string; oldU: number; newU: number; uHeight: number } | null;
  onCloseConfirmMoveDevice: () => void;
  onConfirmMoveDevice: () => void;
  // Spatial relocation & location delete
  pendingRelocation: PendingTreeRelocation | null;
  relocating: boolean;
  relocationError: string;
  onCloseRelocation: () => void;
  onConfirmRelocation: () => void;
  confirmDeleteLocation: SpatialLocationItem | null;
  deletingLocation: boolean;
  deleteLocationError: string;
  onCloseDeleteLocation: () => void;
  onConfirmDeleteLocation: () => void;
  // Room/Location modal
  showRoomModal: boolean;
  editingLocation: SpatialLocationItem | null;
  editingDisallowedParentIds: Set<string>;
  roomForm: RoomFormState;
  roomFormError: string;
  roomSaving: boolean;
  onChangeRoomForm: (next: RoomFormState) => void;
  onClearRoomError: () => void;
  onCloseRoomModal: () => void;
  onSaveRoom: () => void;
  // Rack modal
  showRackModal: boolean;
  editingRack: Rack | null;
  rackForm: RackFormState;
  rackFormError: string;
  onChangeRackForm: (next: RackFormState) => void;
  onApplyRackType: (rackTypeId: string) => void;
  onCloseRackModal: () => void;
  onSaveRack: () => void;
}

const LOCATION_TYPE_OPTIONS = (zh: boolean) => [
  { value: 'building', label: zh ? '楼栋 / 车间 (building)' : 'Building' },
  { value: 'floor', label: zh ? '楼层 (floor)' : 'Floor' },
  { value: 'server_room', label: zh ? '机房 / 设备间 (server_room)' : 'Server Room' },
  { value: 'telecom_closet', label: zh ? '弱电间 (telecom_closet)' : 'Telecom Closet' },
  { value: 'workshop', label: zh ? '车间 (workshop)' : 'Workshop' },
  { value: 'zone', label: zh ? '区域 (zone)' : 'Zone' },
  { value: 'column', label: zh ? '车间立柱 (column)' : 'Workshop Column' },
  { value: 'outdoor', label: zh ? '户外点位 (outdoor)' : 'Outdoor / Campus' },
  { value: 'shaft', label: zh ? '弱电井 (shaft)' : 'Shaft' },
  { value: 'manhole', label: zh ? '人孔/手孔 (manhole)' : 'Manhole' },
];

export const RackActionModals: React.FC<RackActionModalsProps> = ({
  zh, language, sites, locations, locationById, rackTypes, formatLocationPath,
  blockedDeleteRack, onCloseBlockedDeleteRack,
  confirmDeleteRack, onCloseConfirmDeleteRack, onConfirmDeleteRack,
  confirmRemoveDevice, onCloseConfirmRemoveDevice, onConfirmRemoveDevice,
  confirmMoveDevice, onCloseConfirmMoveDevice, onConfirmMoveDevice,
  pendingRelocation, relocating, relocationError, onCloseRelocation, onConfirmRelocation,
  confirmDeleteLocation, deletingLocation, deleteLocationError, onCloseDeleteLocation, onConfirmDeleteLocation,
  showRoomModal, editingLocation, editingDisallowedParentIds, roomForm, roomFormError, roomSaving,
  onChangeRoomForm, onClearRoomError, onCloseRoomModal, onSaveRoom,
  showRackModal, editingRack, rackForm, rackFormError, onChangeRackForm, onApplyRackType, onCloseRackModal, onSaveRack,
}) => {
  const hierarchyRule = getLocationHierarchyRule(roomForm.location_type);
  const eligibleParents = useMemo(
    () => getEligibleParentLocations(locations, roomForm.site_id, roomForm.location_type, editingDisallowedParentIds),
    [locations, roomForm.site_id, roomForm.location_type, editingDisallowedParentIds],
  );
  const isParentBlocked = hierarchyRule.requireParent && eligibleParents.length === 0 && !editingLocation;
  const roomFields = useMemo<FieldSpec<RoomFormState>[]>(() => {
    const fields: FieldSpec<RoomFormState>[] = [
      {
        name: 'site_id',
        label: { zh: '所属站点', en: 'Site' },
        type: 'select',
        required: true,
        disabled: Boolean(editingLocation),
        colSpan: 2,
        placeholder: { zh: '请选择站点', en: 'Select site' },
        options: sites.map(s => ({ value: s.id, label: s.site_name || s.site_code || s.id })),
      },
      {name: 'location_type', label: { zh: '空间类型', en: 'Location Type' }, type: 'select', required: true, colSpan: 2, options: LOCATION_TYPE_OPTIONS(zh),},
    ];
    if (hierarchyRule.allowedParentTypes.length > 0) {
      fields.push({
        name: 'parent_id',
        label: { zh: hierarchyRule.parentLabelZh, en: hierarchyRule.parentLabelEn },
        type: 'select',
        required: hierarchyRule.requireParent,
        disabled: eligibleParents.length === 0,
        colSpan: 2,
        placeholder: hierarchyRule.requireParent
          ? { zh: `请选择${hierarchyRule.parentLabelZh}`, en: `Select ${hierarchyRule.parentLabelEn}` }
          : { zh: '无上级（直接挂接在站点下）', en: 'None (site root)' },
        helperText: hierarchyRule.requireParent && eligibleParents.length === 0
          ? { zh: hierarchyRule.missingParentHintZh, en: hierarchyRule.missingParentHintEn }
          : undefined,
        options: eligibleParents.map(loc => ({
          value: loc.id,
          label: `${formatLocationPath(loc)} (${locationTypeLabel(loc.location_type, zh)})`,
        })),
      });
    }
    fields.push({
      name: 'name',
      label: roomForm.location_type === 'building'
        ? { zh: '楼栋名称', en: 'Building Name' }
        : roomForm.location_type === 'floor'
          ? { zh: '楼层名称', en: 'Floor Name' }
          : { zh: '机房 / 空间名称', en: 'Room / Space Name' },
      type: 'text',
      required: true,
      colSpan: 2,
      placeholder: roomForm.location_type === 'building'
        ? { zh: '如 1号数据中心楼', en: 'e.g. Building A' }
        : roomForm.location_type === 'floor'
          ? { zh: '如 1楼 / F2', en: 'e.g. 1F / Floor 2' }
          : { zh: '如 A1核心机房', en: 'e.g. Hall A1' },
    });
    if (!editingLocation) {
      fields.push(
        { name: 'width_m', label: { zh: '平面宽度 (m)', en: 'Width (m)' }, type: 'number', min: 1, step: 0.5 },
        { name: 'depth_m', label: { zh: '平面纵深 (m)', en: 'Depth (m)' }, type: 'number', min: 1, step: 0.5 },
      );
    }
    return fields;
  }, [editingLocation, sites, zh, hierarchyRule, eligibleParents, formatLocationPath, roomForm.location_type]);
  const rackFields = useMemo<FieldSpec<RackFormState>[]>(() => [
    { name: 'name', label: { zh: '机柜名称', en: 'Name' }, type: 'text', required: true, placeholder: 'A-01' },
    {
      name: 'rack_type_id',
      label: { zh: '机柜类型模板', en: 'Rack Type Template' },
      type: 'select',
      placeholder: { zh: '不使用模板 / 自定义', en: 'Custom / No template' },
      options: rackTypes.map(rt => ({ value: rt.id, label: `${rt.name} · ${rt.total_u}U` })),
    },
    {
      name: 'site_id',
      label: { zh: '站点', en: 'Site' },
      type: 'select',
      required: true,
      placeholder: { zh: '请选择站点', en: 'Select site' },
      options: sites.map(s => ({ value: s.id, label: s.site_name || s.site_code || s.id })),
    },
    {
      name: 'location_id',
      label: { zh: '所属空间 / 机房', en: 'Room / Space' },
      type: 'select',
      placeholder: { zh: '未归属空间（仅挂站点）', en: 'Unassigned to room' },
      options: (vals) => locations .filter(loc => !vals.site_id || loc.site_id === vals.site_id)
        .map(loc => ({ value: loc.id, label: `${loc.name}（${locationTypeLabel(loc.location_type, zh)}）` })),
    },
    {
      name: 'mount_form',
      label: { zh: '安装形态', en: 'Mount Form' },
      type: 'select',
      options: [
        { value: 'floor_standing', label: zh ? '落地机柜' : 'Floor standing' },
        { value: 'wall_mount', label: zh ? '壁挂机柜' : 'Wall mount' },
        { value: 'pillar_mount', label: zh ? '抱柱机柜' : 'Pillar mount' },
        { value: 'outdoor_cabinet', label: zh ? '户外机柜' : 'Outdoor cabinet' },
      ],
    },
    { name: 'row', label: { zh: '列 / 区域', en: 'Row / Zone' }, type: 'text', placeholder: { zh: '如 A列', en: 'e.g. Row A' } },
    { name: 'total_u', label: { zh: '总U位', en: 'Total U' }, type: 'number', min: 1, max: 60 },
    { name: 'floor', label: { zh: '楼层', en: 'Floor' }, type: 'text', placeholder: { zh: '如 3F', en: 'e.g. 3F' } },
    { name: 'power_capacity_watts', label: { zh: '最大功率 (W)', en: 'Max Power (W)' }, type: 'number', min: 0 },
    { name: 'ip_rating', label: { zh: '防护等级 (IP)', en: 'IP Rating' }, type: 'text', placeholder: 'IP20 / IP65' },
    { name: 'description', label: { zh: '备注', en: 'Notes' }, type: 'textarea', rows: 2, colSpan: 2 },
  ], [rackTypes, sites, locations, zh]);
  const handleRoomFormChange = (next: RoomFormState) => {
    onClearRoomError();
    if (next.site_id !== roomForm.site_id || next.location_type !== roomForm.location_type) {
      const rule = getLocationHierarchyRule(next.location_type);
      const nextEligible = getEligibleParentLocations(locations, next.site_id, next.location_type, editingDisallowedParentIds);
      const keepParent = next.parent_id && nextEligible.some(l => l.id === next.parent_id);
      onChangeRoomForm({ ...next, parent_id: keepParent ? next.parent_id : (rule.requireParent && nextEligible.length > 0 ? nextEligible[0].id : ''), plan_kind: rule.planKind, });
      return;
    }
    onChangeRoomForm(next);
  };
  const handleRackFormChange = (next: RackFormState) => {
    if (next.rack_type_id !== rackForm.rack_type_id) {
      onApplyRackType(next.rack_type_id);
      return;
    }
    if (next.site_id !== rackForm.site_id) {
      const curLoc = next.location_id ? locationById.get(next.location_id) : undefined;
      const keepLoc = Boolean(curLoc && (!next.site_id || curLoc.site_id === next.site_id));
      onChangeRackForm({ ...next, location_id: keepLoc ? next.location_id : '', ...(keepLoc ? {} : { room: '', floor: '' }) });
      return;
    }
    if (next.location_id !== rackForm.location_id) {
      const matched = locations.find(l => l.id === next.location_id);
      onChangeRackForm({ ...next, ...(matched ? { room: matched.name } : {}) });
      return;
    }
    onChangeRackForm(next);
  };
  return (
    <>
      <CrudModal open={Boolean(blockedDeleteRack)} onClose={onCloseBlockedDeleteRack} title={zh ? '无法删除机柜' : 'Cannot Delete Rack'} size="sm" language={language} hideSubmit cancelLabel={zh ? '知道了' : 'Got it'}>
        <div className="flex items-start gap-3 text-sm">
          <AlertTriangle size={20} className="shrink-0 text-red-600 mt-0.5" />
          <p>{zh ? `机柜 ${blockedDeleteRack?.rackName || ''} 当前还有 ${blockedDeleteRack?.deviceCount ?? 0} 台已安装设备。请先移除机柜中的设备，然后再删除机柜。` : `Rack ${blockedDeleteRack?.rackName || ''} still contains ${blockedDeleteRack?.deviceCount ?? 0} installed devices. Remove them first.`}</p>
        </div>
      </CrudModal>
      <CrudModal open={Boolean(confirmDeleteRack)} onClose={onCloseConfirmDeleteRack} onSubmit={onConfirmDeleteRack} title={zh ? '确认删除机柜' : 'Confirm Delete Rack'} size="sm" language={language} submitLabel={zh ? '删除机柜' : 'Delete Rack'}>
        <div className="flex items-start gap-3 text-sm">
          <AlertTriangle size={20} className="shrink-0 text-red-600 mt-0.5" />
          <p>{zh ? `确认要删除机柜 ${confirmDeleteRack?.rackName || ''} 吗？此操作会永久删除该空机柜，无法撤销。` : `Permanently delete empty rack ${confirmDeleteRack?.rackName || ''}?`}</p>
        </div>
      </CrudModal>
      <CrudModal open={Boolean(confirmRemoveDevice)} onClose={onCloseConfirmRemoveDevice} onSubmit={onConfirmRemoveDevice} title={zh ? '确认设备下架' : 'Confirm Unmount Device'} size="sm" language={language} submitLabel={zh ? '确认下架' : 'Confirm Unmount'}>
        <div className="flex items-start gap-3 text-sm">
          <AlertTriangle size={20} className="shrink-0 text-amber-600 mt-0.5" />
          <p>{zh
            ? `确认要将「${confirmRemoveDevice?.deviceName || ''}${confirmRemoveDevice?.stackBadge ? ` (${confirmRemoveDevice.stackBadge})` : ''}」从当前机柜下架吗？此操作仅解除该物理成员的机柜安装位置，不会删除逻辑设备、其他堆叠成员或已配置的采集监控任务。`
            : `Unmount "${confirmRemoveDevice?.deviceName || ''}${confirmRemoveDevice?.stackBadge ? ` (${confirmRemoveDevice.stackBadge})` : ''}" from this rack? This only removes this physical member's rack placement and will NOT delete the logical device, other stack members, or polling tasks.`}</p>
        </div>
      </CrudModal>
      <CrudModal open={Boolean(confirmMoveDevice)} onClose={onCloseConfirmMoveDevice} onSubmit={onConfirmMoveDevice} title={zh ? '确认调整U位' : 'Confirm U-Position Move'} size="sm" language={language} submitLabel={zh ? '确认调整' : 'Confirm Move'}>
        <div className="flex items-start gap-3 text-sm">
          <ChevronsUpDown size={20} className="shrink-0 text-cyan-600 mt-0.5" />
          <p>{confirmMoveDevice ? (zh
            ? `确认将设备 "${confirmMoveDevice.deviceName}" 从 U${confirmMoveDevice.oldU}-U${confirmMoveDevice.oldU + confirmMoveDevice.uHeight - 1} 移动至 U${confirmMoveDevice.newU}-U${confirmMoveDevice.newU + confirmMoveDevice.uHeight - 1}？`
            : `Move "${confirmMoveDevice.deviceName}" from U${confirmMoveDevice.oldU}-U${confirmMoveDevice.oldU + confirmMoveDevice.uHeight - 1} to U${confirmMoveDevice.newU}-U${confirmMoveDevice.newU + confirmMoveDevice.uHeight - 1}?`) : ''}</p>
        </div>
      </CrudModal>
      <CrudModal open={Boolean(pendingRelocation)} onClose={onCloseRelocation} onSubmit={onConfirmRelocation} submitting={relocating} error={relocationError || null} size="sm" language={language} title={pendingRelocation?.evaluation.isCrossSite ? (zh ? '确认跨数据中心整体搬迁' : 'Confirm Cross-Site Relocation') : (zh ? '确认物理位置调整' : 'Confirm Physical Move')} submitLabel={zh ? '确认执行搬迁' : 'Confirm Relocation'}>
        {pendingRelocation && (
          <div className="space-y-3 text-xs">
            <div className="flex items-center gap-2 text-cyan-600"><Building2 size={16} /><span>{zh ? '请核对源路径、目标路径及受影响资产数量后再执行。' : 'Verify source, target, and impacted assets before proceeding.'}</span></div>
            <div className="rounded-lg border p-3 space-y-1.5" style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}>
              <div><span className="font-semibold">{zh ? '原位置：' : 'From: '}</span>{pendingRelocation.sourcePath}</div>
              <div><span className="font-semibold text-emerald-600">{zh ? '目标位置：' : 'To: '}</span>{pendingRelocation.targetPath}</div>
            </div>
            <div className="grid grid-cols-1 gap-2 text-center sm:grid-cols-3">
              <div className="rounded-lg border p-2" style={{ borderColor: 'var(--card-border)' }}><div className="text-base font-bold">{pendingRelocation.subspaceCount}</div><div className="text-[10px]">{zh ? '联动子空间' : 'Sub-spaces'}</div></div>
              <div className="rounded-lg border p-2" style={{ borderColor: 'var(--card-border)' }}><div className="text-base font-bold text-cyan-600">{pendingRelocation.rackCount}</div><div className="text-[10px]">{zh ? '受影响机柜' : 'Racks'}</div></div>
              <div className="rounded-lg border p-2" style={{ borderColor: 'var(--card-border)' }}><div className="text-base font-bold">{pendingRelocation.deviceCount}</div><div className="text-[10px]">{zh ? '机柜内设备' : 'Devices'}</div></div>
            </div>
          </div>
        )}
      </CrudModal>
      <CrudModal open={Boolean(confirmDeleteLocation)} onClose={onCloseDeleteLocation} onSubmit={onConfirmDeleteLocation} submitting={deletingLocation} error={deleteLocationError || null} size="sm" language={language} title={zh ? '确认删除空间节点' : 'Confirm Delete Space'} submitLabel={zh ? '确认删除' : 'Delete'}>
        <div className="flex items-start gap-3 text-xs leading-relaxed">
          <AlertTriangle size={18} className="shrink-0 text-rose-600 mt-0.5" />
          <p>{zh ? `确认删除「${confirmDeleteLocation?.name || ''}」吗？将自动清理其下属空子节点、空机柜及 2D 平面图元；若机柜内仍有已上架设备，系统将拦截删除。` : `Delete "${confirmDeleteLocation?.name || ''}"? Empty child spaces, empty racks, and 2D floorplan items will be cleaned up; deletion is blocked if any rack holds installed devices.`}</p>
        </div>
      </CrudModal>
      <CrudModal
        open={showRoomModal}
        onClose={onCloseRoomModal}
        onSubmit={onSaveRoom}
        submitting={roomSaving}
        submitDisabled={isParentBlocked}
        error={roomFormError || null}
        size="md"
        language={language}
        title={editingLocation ? (zh ? '编辑空间节点' : 'Edit Space Node') : (zh ? '新增楼栋 / 楼层 / 机房空间' : 'Create Building / Floor / Room')}
        description={zh ? '层级约束：站点 → 楼栋 → 楼层 → 机房/设备间 → 机柜' : 'Hierarchy: Site → Building → Floor → Room → Rack'}
        submitLabel={editingLocation ? (zh ? '保存修改' : 'Save Changes') : (zh ? '创建并进入 2D 布局' : 'Create & Open 2D Layout')}
      >
        <SchemaForm fields={roomFields} values={roomForm} onChange={handleRoomFormChange} language={language} />
      </CrudModal>
      <CrudModal
        open={showRackModal}
        onClose={onCloseRackModal}
        onSubmit={onSaveRack}
        error={rackFormError || null}
        size="lg"
        language={language}
        title={editingRack ? (zh ? '编辑机柜' : 'Edit Rack') : (zh ? '新建机柜' : 'New Rack')}
        submitLabel={editingRack ? (zh ? '保存修改' : 'Save') : (zh ? '确认创建' : 'Create')}
      >
        <div className="space-y-4">
          <SchemaForm fields={rackFields} values={rackForm} onChange={handleRackFormChange} language={language} />
          <details className="rounded-lg border px-3 py-2" style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}>
            <summary className="cursor-pointer select-none text-[11px] font-semibold" style={{ color: 'var(--muted-text)' }}>
              {zh ? `高级规格（${rackForm.width_mm || 600}×${rackForm.depth_mm || 1000}mm · ${rackForm.allow_front_rear_mount ? '正反面' : '单面'} · 上架策略）` : `Advanced Specs (${rackForm.width_mm || 600}×${rackForm.depth_mm || 1000}mm)`}
            </summary>
            <div className="mt-3 grid grid-cols-1 gap-2.5 text-xs sm:grid-cols-3">
              <label className="block"><span className="text-[10px] font-semibold">{zh ? '宽度 (mm)' : 'Width (mm)'}</span><input aria-label="rack width mm" type="number" min={0} value={rackForm.width_mm ?? ''} onChange={e => onChangeRackForm({ ...rackForm, width_mm: Number(e.target.value) || 0 })} className="mt-0.5 w-full rounded border px-2 py-1" /></label>
              <label className="block"><span className="text-[10px] font-semibold">{zh ? '深度 (mm)' : 'Depth (mm)'}</span><input aria-label="rack depth mm" type="number" min={0} value={rackForm.depth_mm ?? ''} onChange={e => onChangeRackForm({ ...rackForm, depth_mm: Number(e.target.value) || 0 })} className="mt-0.5 w-full rounded border px-2 py-1" /></label>
              <label className="block"><span className="text-[10px] font-semibold">{zh ? '最大承重 (kg)' : 'Max Weight (kg)'}</span><input aria-label="rack max weight kg" type="number" min={0} value={rackForm.max_weight_kg ?? ''} onChange={e => onChangeRackForm({ ...rackForm, max_weight_kg: Number(e.target.value) || 0 })} className="mt-0.5 w-full rounded border px-2 py-1" /></label>
              <label className="block"><span className="text-[10px] font-semibold">{zh ? '正反面安装' : 'Front/Rear'}</span><select aria-label="rack front rear mount" value={rackForm.allow_front_rear_mount ? 'true' : 'false'} onChange={e => onChangeRackForm({ ...rackForm, allow_front_rear_mount: e.target.value === 'true' })} className="mt-0.5 w-full rounded border px-2 py-1"><option value="true">{zh ? '允许正反面' : 'Front/Rear'}</option><option value="false">{zh ? '仅单面' : 'Single side'}</option></select></label>
              <label className="block"><span className="text-[10px] font-semibold">{zh ? '上架策略' : 'Strategy'}</span><select value={rackForm.placement_strategy || 'bottom_first'} onChange={e => onChangeRackForm({ ...rackForm, placement_strategy: e.target.value })} className="mt-0.5 w-full rounded border px-2 py-1"><option value="bottom_first">{zh ? '底部优先' : 'Bottom First'}</option><option value="top_first">{zh ? '顶部优先' : 'Top First'}</option></select></label>
              <label className="block"><span className="text-[10px] font-semibold">{zh ? '传统机房名' : 'Legacy Room'}</span><input value={rackForm.room} onChange={e => onChangeRackForm({ ...rackForm, room: e.target.value })} className="mt-0.5 w-full rounded border px-2 py-1" /></label>
            </div>
          </details>
        </div>
      </CrudModal>
    </>
  );
};

export default RackActionModals;

