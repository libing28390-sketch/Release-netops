import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { API, INSTALL_ASSET_PAGE_SIZE } from '../constants';
import { authHeaders, findFirstFreeStartU, hasConflict, matchDeviceTypeId, pickStartUForAsset, postJson } from '../helpers';
import type { DeviceType, RackDevice, RackLayout, StackMemberItem } from '../types';
import type { InstallAssetOption } from '../index';
import type { InstallDeviceFormState, NewMemberFormState } from '../components/InstallDeviceModal';

const EMPTY_DEVICE_FORM: InstallDeviceFormState = {
  name: '',
  device_type_id: '',
  start_u: 1,
  mount_kind: 'u_mount',
  position: 'front',
  location_note: '',
  status: 'active',
  serial_number: '',
  asset_id: '',
  stack_member_id: '',
  height_u: null,
};

const EMPTY_MEMBER_FORM: NewMemberFormState & { notes: string } = {
  member_number: 1,
  role: 'member',
  serial_number: '',
  physical_asset_tag: '',
  model: '',
  u_height: 1,
  notes: '',
};

export function defaultPositionForMountKind(mountKind: string): string {
  if (mountKind === 'side_mount') return 'left_side';
  if (mountKind === 'zero_u') return 'rear';
  if (mountKind === 'floor' || mountKind === 'unknown') return 'unknown';
  return 'front';
}

export function useRackInstallWorkflow(deps: {
  zh: boolean;
  layout: RackLayout | null;
  selectedRackId: string;
  viewSide: 'front' | 'rear' | 'both';
  deviceTypes: DeviceType[];
  isAssetAvailable: (asset: InstallAssetOption, installed: { ids: Set<string>; snSet: Set<string>; nameSet: Set<string> }) => boolean;
  installedAssetKeys: { ids: Set<string>; snSet: Set<string>; nameSet: Set<string> };
  invalidateLayout: (id: string) => void;
  loadLayout: (id: string, force?: boolean) => Promise<any>;
  reloadSummaries: () => void;
  loadStats: () => void;
}) {
  const [showDeviceModal, setShowDeviceModal] = useState(false);
  const [deviceForm, setDeviceForm] = useState<InstallDeviceFormState>(EMPTY_DEVICE_FORM);
  const [formError, setFormError] = useState('');
  const [assets, setAssets] = useState<InstallAssetOption[]>([]);
  const [assetsLoading, setAssetsLoading] = useState(false);
  const [assetTotal, setAssetTotal] = useState(0);
  const [assetPage, setAssetPage] = useState(1);
  const [assetSearch, setAssetSearch] = useState('');
  const [selectedAsset, setSelectedAsset] = useState<InstallAssetOption | null>(null);
  const [assetStackMembers, setAssetStackMembers] = useState<StackMemberItem[]>([]);
  const [assetStackMembersLoading, setAssetStackMembersLoading] = useState(false);
  const [assetStackMembersError, setAssetStackMembersError] = useState('');
  const [showAddMemberForm, setShowAddMemberForm] = useState(false);
  const [addMemberSaving, setAddMemberSaving] = useState(false);
  const [addMemberError, setAddMemberError] = useState('');
  const [newMemberForm, setNewMemberForm] = useState<NewMemberFormState & { notes: string }>(EMPTY_MEMBER_FORM);
  const presetInstallStartURef = useRef<number | null>(null);
  const assetsReqSeqRef = useRef(0);
  const assetMembersReqSeqRef = useRef(0);
  const assetsAbortRef = useRef<AbortController | null>(null);
  const fetchInstallAssets = useCallback(async (q: string, page: number, append: boolean) => {
    const seq = ++assetsReqSeqRef.current;
    assetsAbortRef.current?.abort();
    const controller = new AbortController();
    assetsAbortRef.current = controller;
    setAssetsLoading(true);
    try {
      const params = new URLSearchParams({ page_size: String(INSTALL_ASSET_PAGE_SIZE), page: String(page), });
      if (q.trim()) params.set('q', q.trim());
      const res = await fetch(`${API}/assets?${params.toString()}`, { headers: authHeaders(), signal: controller.signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json = await res.json();
      if (controller.signal.aborted || seq !== assetsReqSeqRef.current) return;
      const items: InstallAssetOption[] = Array.isArray(json?.items) ? json.items : (Array.isArray(json?.data) ? json.data : []);
      const total = typeof json?.total === 'number' ? json.total : items.length;
      setAssetTotal(total);
      setAssetPage(page);
      setAssets(prev => (append ? [...prev, ...items] : items));
    } catch {
      if (!controller.signal.aborted && seq === assetsReqSeqRef.current && !append) {
        setAssets([]);
        setAssetTotal(0);
      }
    } finally {
      if (!controller.signal.aborted && seq === assetsReqSeqRef.current) setAssetsLoading(false);
    }
  }, []);
  useEffect(() => () => { assetsReqSeqRef.current += 1; assetsAbortRef.current?.abort(); }, []);
  useEffect(() => {
    if (!showDeviceModal) return;
    const timer = window.setTimeout(() => void fetchInstallAssets(assetSearch, 1, false), assetSearch ? 220 : 0);
    return () => window.clearTimeout(timer);
  }, [showDeviceModal, assetSearch, fetchInstallAssets]);
  const availableAssets = useMemo( () => assets.filter(a => deps.isAssetAvailable(a, deps.installedAssetKeys)), [assets, deps.installedAssetKeys, deps.isAssetAvailable], );
  const installAssetsCanLoadMore = assets.length < assetTotal;
  const resetInstallMemberState = () => {
    assetMembersReqSeqRef.current += 1;
    setAssetStackMembers([]);
    setAssetStackMembersLoading(false);
    setAssetStackMembersError('');
    setShowAddMemberForm(false);
    setAddMemberSaving(false);
    setAddMemberError('');
  };
  const closeInstallModal = () => { presetInstallStartURef.current = null; resetInstallMemberState(); setFormError(''); setShowDeviceModal(false); };
  const openInstallModalBase = (startU: number | null, position: string) => {
    presetInstallStartURef.current = startU;
    resetInstallMemberState();
    setSelectedAsset(null);
    setAssetSearch('');
    setAssetTotal(0);
    setAssetPage(1);
    setDeviceForm({ ...EMPTY_DEVICE_FORM, start_u: startU ?? 1, position });
    setFormError('');
    setShowDeviceModal(true);
  };
  const openInstallDevice = () => openInstallModalBase(null, 'front');
  const openInstallDeviceAtU = (uNumber: number) => openInstallModalBase(uNumber, deps.viewSide === 'rear' ? 'rear' : 'front');
  const devicesForPosition = (position: string): RackDevice[] => {
    if (position === 'full_depth') return deps.layout?.devices.filter(d => ['front', 'rear', 'full_depth'].includes(d.position)) || [];
    return deps.layout?.devices.filter(d => d.position === position || d.position === 'full_depth') || [];
  };
  const resolveStartUForInstall = (deviceTypeId: string, position: string): number => {
    const uH = deps.deviceTypes.find(dt => dt.id === deviceTypeId)?.u_height ?? 0;
    if (uH < 1 || !deps.layout || !deps.selectedRackId) return 1;
    if (selectedAsset) return pickStartUForAsset(deps.layout, position, uH, selectedAsset);
    return findFirstFreeStartU(deps.layout.total_u, uH, devicesForPosition(position), deps.layout.placement_strategy) ?? 1;
  };
  const fetchAssetStackMembers = useCallback(async (assetId: string): Promise<StackMemberItem[]> => {
    const seq = ++assetMembersReqSeqRef.current;
    setAssetStackMembersLoading(true);
    setAssetStackMembersError('');
    try {
      const res = await fetch(`${API}/assets/${encodeURIComponent(assetId)}/stack-members`, { headers: authHeaders() });
      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(errJson?.detail?.message || errJson?.detail || `HTTP ${res.status}`);
      }
      const json = await res.json();
      if (seq !== assetMembersReqSeqRef.current) return [];
      const items: StackMemberItem[] = Array.isArray(json) ? json
        : Array.isArray(json?.items) ? json.items
          : Array.isArray(json?.data?.items) ? json.data.items
            : Array.isArray(json?.data) ? json.data : [];
      setAssetStackMembers(items);
      return items;
    } catch (e: any) {
      if (seq !== assetMembersReqSeqRef.current) return [];
      setAssetStackMembers([]);
      setAssetStackMembersError(e?.message || (deps.zh ? '获取堆叠物理成员失败' : 'Failed to load stack members'));
      return [];
    } finally {
      if (seq === assetMembersReqSeqRef.current) setAssetStackMembersLoading(false);
    }
  }, [deps.zh]);
  const handleSelectStackMember = (member: StackMemberItem, assetOverride?: InstallAssetOption | null) => {
    const targetAsset = assetOverride ?? selectedAsset;
    if (member.is_placed || member.placement_id || member.rack_id) return;
    const baseName = targetAsset?.hostname || targetAsset?.asset_tag || deviceForm.name || 'Device';
    const memberHeight = member.u_height && member.u_height > 0 ? member.u_height : null;
    setFormError('');
    setDeviceForm(prev => ({
      ...prev,
      stack_member_id: member.id,
      name: `${baseName} / Member ${member.member_number}`,
      serial_number: member.serial_number || targetAsset?.serial_number || prev.serial_number,
      device_type_id: member.model && targetAsset
        ? matchDeviceTypeId({ vendor: targetAsset.vendor, model: member.model, u_height: memberHeight ?? targetAsset.u_height }, deps.deviceTypes) || prev.device_type_id
        : prev.device_type_id,
      height_u: memberHeight,
    }));
  };
  const handleAssetSelect = (asset: InstallAssetOption) => {
    setSelectedAsset(asset);
    setFormError('');
    setShowAddMemberForm(false);
    setAddMemberError('');
    setAssetStackMembers([]);
    const matchedId = matchDeviceTypeId(asset, deps.deviceTypes);
    const matchedType = matchedId ? deps.deviceTypes.find(dt => dt.id === matchedId) : undefined;
    const mount_kind = asset.rack_mount_kind || matchedType?.default_mount_kind || 'u_mount';
    const position = asset.rack_position || defaultPositionForMountKind(mount_kind);
    const uH = matchedType ? (matchedType.u_height ?? 0) : (asset.u_height && asset.u_height > 0 ? asset.u_height : 0);
    const presetU = presetInstallStartURef.current;
    const startU = mount_kind === 'u_mount'
      ? (presetU ?? asset.planned_start_u ?? (deps.layout && deps.selectedRackId ? pickStartUForAsset(deps.layout, position, uH, asset) : 1))
      : 1;
    setDeviceForm({
      name: asset.hostname || asset.asset_tag || '',
      device_type_id: matchedId,
      start_u: startU,
      mount_kind,
      position,
      location_note: asset.rack_location_note || '',
      status: asset.status === 'in_storage' ? 'offline' : asset.status === 'active' ? 'active' : 'planned',
      serial_number: asset.serial_number || '',
      asset_id: asset.id || '',
      stack_member_id: '',
      height_u: asset.u_height && asset.u_height > 0 ? asset.u_height : null,
    });
    setNewMemberForm({ ...EMPTY_MEMBER_FORM, model: asset.model || '', u_height: asset.u_height && asset.u_height > 0 ? asset.u_height : 1 });
    void fetchAssetStackMembers(asset.id).then(items => {
      const nextNum = items.reduce((maxN, m) => Math.max(maxN, m.member_number || 0), 0) + 1;
      setNewMemberForm(prev => ({ ...prev, member_number: nextNum }));
    });
  };
  const handleCreateStackMember = async () => {
    if (!selectedAsset || addMemberSaving) return;
    const memberNumber = Math.max(1, parseInt(String(newMemberForm.member_number), 10) || 1);
    setAddMemberSaving(true);
    setAddMemberError('');
    try {
      const res = await fetch(`${API}/assets/${encodeURIComponent(selectedAsset.id)}/stack-members`, {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify({
          member_number: memberNumber,
          role: newMemberForm.role || 'member',
          serial_number: newMemberForm.serial_number.trim(),
          physical_asset_tag: newMemberForm.physical_asset_tag.trim(),
          model: newMemberForm.model.trim() || selectedAsset.model || '',
          u_height: Math.max(1, parseInt(String(newMemberForm.u_height), 10) || 1),
          notes: newMemberForm.notes.trim(),
        }),
      });
      const json = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof json?.detail === 'string' ? json.detail : json?.detail?.message || json?.message || `HTTP ${res.status}`);
      const created: StackMemberItem | null = json?.item || json?.data || (json?.id ? json : null);
      const updatedItems = await fetchAssetStackMembers(selectedAsset.id);
      const nextNum = updatedItems.reduce((maxN, m) => Math.max(maxN, m.member_number || 0), 0) + 1;
      setNewMemberForm({ ...EMPTY_MEMBER_FORM, member_number: nextNum, model: selectedAsset.model || '', u_height: selectedAsset.u_height && selectedAsset.u_height > 0 ? selectedAsset.u_height : 1 });
      setShowAddMemberForm(false);
      const target = (created?.id && updatedItems.find(m => m.id === created.id))
        || updatedItems.find(m => m.member_number === memberNumber && !m.is_placed && !m.placement_id && !m.rack_id);
      if (target) handleSelectStackMember(target, selectedAsset);
    } catch (e: any) {
      setAddMemberError(e?.message || (deps.zh ? '新增物理成员失败' : 'Failed to create physical member'));
    } finally {
      setAddMemberSaving(false);
    }
  };
  const saveDevice = async () => {
    setFormError('');
    const zh = deps.zh;
    if (!deviceForm.name.trim()) return setFormError(zh ? '设备名称不能为空' : 'Device name is required');
    if (assetStackMembers.length > 0 && !deviceForm.stack_member_id) {
      return setFormError(zh ? '该逻辑设备包含物理堆叠成员，请先在第二步选择要上架的待上架物理成员。' : 'Select an unplaced physical stack member in Step 2 first.');
    }
    if (!deviceForm.device_type_id && !deviceForm.asset_id) {
      return setFormError(zh ? '请先选择要上架的设备' : 'Please select an asset to mount');
    }
    if (!deps.selectedRackId) return setFormError(zh ? '请先选择机柜' : 'Please select a rack first');
    const dt = deviceForm.device_type_id ? deps.deviceTypes.find(x => x.id === deviceForm.device_type_id) : undefined;
    const uH = deviceForm.height_u && deviceForm.height_u > 0
      ? deviceForm.height_u
      : (dt?.u_height ?? (selectedAsset?.u_height && selectedAsset.u_height > 0 ? selectedAsset.u_height : 0));
    const isUMount = deviceForm.mount_kind === 'u_mount';
    if (isUMount && uH < 1) return setFormError(zh ? '该设备类型未提供有效 U 高度。' : 'This device type has no valid U height.');
    if (isUMount && deps.layout) {
      const sideDevices = devicesForPosition(deviceForm.position);
      if (hasConflict(deviceForm.start_u, uH, deps.layout.total_u, sideDevices)) {
        const sugg = findFirstFreeStartU(deps.layout.total_u, uH, sideDevices, deps.layout.placement_strategy);
        return setFormError(zh
          ? `当前${deviceForm.position === 'front' ? '前' : '后'}面板 U${deviceForm.start_u} 已被占用。${sugg != null ? `可尝试起始 U${sugg}。` : '无足够连续空位。'}`
          : `U${deviceForm.start_u} overlaps existing gear.${sugg != null ? ` Try start U${sugg}.` : ''}`);
      }
    }
    if (deviceForm.mount_kind === 'side_mount' && !['left_side', 'right_side'].includes(deviceForm.position)) {
      return setFormError(zh ? '侧挂设备必须选择左侧或右侧' : 'Side-mounted equipment must use left or right side');
    }
    if (isUMount && !['front', 'rear', 'full_depth'].includes(deviceForm.position)) {
      return setFormError(zh ? '标准 U 位设备必须选择前面板、后面板或全深度' : 'Standard U equipment must use front, rear, or full-depth');
    }
    if (deviceForm.mount_kind === 'zero_u' && !['rear', 'left_side', 'right_side', 'unknown'].includes(deviceForm.position)) {
      return setFormError(zh ? '0U 设备只能放在后部、左右侧或待确认位置' : '0U equipment must use rear, side, or unknown position');
    }
    if (deviceForm.mount_kind === 'floor' && !deviceForm.location_note.trim()) {
      return setFormError(zh ? '落地设备必须填写位置说明' : 'Floor-standing equipment requires a location note');
    }
    try {
      await postJson(`${API}/racks/${encodeURIComponent(deps.selectedRackId)}/placements`, {
        name: deviceForm.name,
        rack_id: deps.selectedRackId,
        device_type_id: deviceForm.device_type_id,
        start_u: isUMount ? deviceForm.start_u : null,
        mount_kind: deviceForm.mount_kind,
        height_u: isUMount ? uH : null,
        position: deviceForm.position,
        placement_status: isUMount ? 'confirmed' : 'estimated',
        placement_source: 'manual',
        location_note: deviceForm.location_note || '',
        status: deviceForm.status,
        serial_number: deviceForm.serial_number || '',
        asset_id: deviceForm.asset_id || '',
        ...(deviceForm.stack_member_id ? { stack_member_id: deviceForm.stack_member_id } : {}),
      });
      closeInstallModal();
      deps.invalidateLayout(deps.selectedRackId);
      await deps.loadLayout(deps.selectedRackId, true);
      deps.reloadSummaries();
      deps.loadStats();
    } catch (e: any) {
      setFormError(e.message);
    }
  };
  const handleReselect = () => { resetInstallMemberState(); setFormError(''); setSelectedAsset(null); setAssetSearch(''); setDeviceForm(EMPTY_DEVICE_FORM); };
  return {
    showDeviceModal, deviceForm, setDeviceForm, formError, setFormError,
    assets, availableAssets, assetsLoading, assetTotal, assetPage, assetSearch, setAssetSearch,
    installAssetsCanLoadMore, selectedAsset, assetStackMembers, assetStackMembersLoading,
    assetStackMembersError, showAddMemberForm, setShowAddMemberForm, addMemberSaving,
    addMemberError, setAddMemberError, newMemberForm, setNewMemberForm,
    fetchInstallAssets, closeInstallModal, openInstallDevice, openInstallDeviceAtU,
    resolveStartUForInstall, handleAssetSelect, handleSelectStackMember,
    handleCreateStackMember, saveDevice, handleReselect,
  };
}

